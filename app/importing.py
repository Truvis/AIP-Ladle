"""The addresses for importing: turns a link, page, text, photo or file into a recipe to check.

Nothing here saves a recipe, except import_file() with a file of many. The steps are

    download.py    gets the page and its pictures
    importer.py    finds the recipe in it
    ai.py          helps, if it is switched on
    preview()      adds standard tags and local copies of the pictures

and the interface then shows the result in the recipe form.
"""

import io
import json
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, wait

from . import ai, dishes, download, duplicates, images, importer
from .ingredients import parse_block
from .recipes import rows_from, safe_url, store_image, write
from .vocab import Vocab
from .web import Fail, as_number, route


def _ai_reader(ctx, vocab):
    """A function that lets AI read some text, for the importer. It may only choose from the existing tags."""
    names = [tag["name"] for tag in vocab.tags.values() if tag["kind"] != "ingredient"]
    return lambda text: ai.extract(ctx.settings, text, names)


def _dish_tags(vocab, keywords):
    """The labels from a site that match a standard tag for the dish. Ingredient tags come from the
    ingredients instead, because sites often list "chicken" on a page of side dishes."""
    found = (vocab.tag_for(word)[0] for word in keywords)
    return list(dict.fromkeys(tag["name"] for tag in found if tag and tag["kind"] != "ingredient"))


def _all_dish_tags(vocab, recipe, keywords):
    """The site's own labels in standard form, and what the dish itself tells about the ones that are missing.

    recipe: needs "title", "auto_tags" and "total_min"
    """
    given = _dish_tags(vocab, keywords)
    kinds = {tag["name"]: tag["kind"] for tag in vocab.tags.values()}
    guessed = dishes.suggest(
        recipe["title"], {name: kinds[name] for name in given}, recipe["auto_tags"], recipe["total_min"]
    )
    return given + [name for name in guessed if name in kinds]  # an admin may have removed or renamed one


def preview(ctx, vocab, recipe):
    """Turn what the importer found into what the check-before-saving page shows.

    Adds standard tags, copies the photos to this server, and says if the recipe is already here. "images" gets
    the main photo and "more_images" the others, for the person to choose from.
    """
    recipe["duplicate"] = duplicates.find(
        ctx, recipe["title"], recipe["ingredients"], recipe["source_url"], vocab
    )
    recipe["details"] = {**recipe["details"], "read_by": recipe["methods"]}
    keywords = list(dict.fromkeys(recipe.pop("keywords")))[:60]
    found = parse_block(recipe["ingredients"], vocab)
    recipe["auto_tags"] = list(dict.fromkeys(item["tag"] for item in found if item["tag"]))
    recipe["tags"] = _all_dish_tags(vocab, recipe, keywords)
    recipe["ignored_keywords"] = [word for word in keywords if not vocab.tag_for(word)[0]][:20]

    offered = recipe["images"]
    found_images = _copy_pictures(ctx, offered, recipe["source_url"], 1 if ctx.data.get("one_picture") else 8)
    recipe["images"], recipe["more_images"] = found_images[:1], found_images[1:]
    if offered and not found_images:
        recipe["warnings"].append("The picture couldn't be copied. You can add one yourself.")
    return recipe


# Smaller than this is a thumbnail or decoration, not a photo of the dish.
PHOTO_WIDTH, PHOTO_HEIGHT = 300, 200
PICTURE_SECONDS = 25  # for all pictures of a page together


def _copy_pictures(ctx, addresses, page, most):
    """Copy the photos of a page to this server. Returns their ids, the best one first.

    addresses: where they are, best first
    page:      the page they are on
    most:      how many to keep. The person chooses from these; the nightly job removes the rest.

    Small pictures and second copies of the same photo are left out. If only small ones exist, one is kept,
    because a small photo is better than none.
    """
    if not addresses:
        return []

    def get(address):
        """The bytes of one picture, or None."""
        try:
            kinds = "image/webp,image/jpeg,image/png,image/*;q=0.8"
            return download.fetch(address, download.MAX_IMAGE, kinds, page or None)[0]
        except download.ImportProblem:
            return None

    # Several at once, because one after another could take minutes. Nothing here touches the database.
    pool = ThreadPoolExecutor(max_workers=4)
    downloads = [pool.submit(get, address) for address in addresses[: most + 4]]
    wait(downloads, timeout=PICTURE_SECONDS)
    pool.shutdown(wait=False, cancel_futures=True)

    ids: list[str] = []
    prints: list[int] = []
    small = None
    for data in (task.result() for task in downloads if task.done() and not task.cancelled()):
        size = images.measure(data) if data else None
        if not size:
            continue
        width, height, fingerprint = size
        if width < PHOTO_WIDTH or height < PHOTO_HEIGHT:
            small = small or data
        elif len(ids) < most and not any(images.looks_like(fingerprint, other) for other in prints):
            prints.append(fingerprint)
            ids.append(store_image(ctx, data))
    if not ids and small:
        try:
            ids.append(store_image(ctx, small))
        except Fail:  # smaller than images.save() accepts
            pass
    return ids


def _explain(problem, ai_is_on):
    """Turn a problem from the importer or AI into an answer the import page can act on."""
    if isinstance(problem, ai.AIError):
        return Fail(str(problem), 502, code="ai", ai=ai_is_on)
    return Fail(str(problem), 422, code=problem.code, ai=ai_is_on)


@route("/api/import", "POST", "user", slow=True)
def import_recipe(ctx):
    """Read a recipe without saving it. Send one of:

    url    a link to open
    html   a page's source, as sent by the bookmark button (with its url, if known)
    text   anything pasted

    "force_ai": true has AI read it even if the ordinary readers managed. "one_picture": true copies only the main
    photo, for adding many recipes at once. Returns what preview() makes.
    """
    vocab, ai_is_on, force = Vocab(ctx.con), ai.enabled(ctx.settings), bool(ctx.data.get("force_ai"))
    if force and not ai_is_on:
        raise Fail("AI isn't set up. An admin can turn it on in Settings.")
    use_ai = _ai_reader(ctx, vocab) if ai_is_on and (ctx.settings["ai_auto"] or force) else None

    url = ctx.text("url", 2000)
    page, text = (
        ctx.data.get(name) if isinstance(ctx.data.get(name), str) else "" for name in ("html", "text")
    )
    if url and not re.match(r"[a-z]+://", url, re.I):
        url = "https://" + url  # "example.com/pie" typed by hand
    try:
        if not page and not text:
            if not url:
                raise Fail("Paste a link first.")
            page, url, kind = download.fetch(url)
            if kind and not re.search(r"html|xml|text/plain|octet", kind, re.I):
                raise download.ImportProblem("That link is a file, not a web page.", "no_recipe")
        if page:
            read = _read_page_with_ai if force else _read_page
            return preview(ctx, vocab, read(page, safe_url(url), use_ai))
        if len(text) > 60_000:
            raise Fail("That's too much text. Paste one recipe at a time.")
        return preview(ctx, vocab, _read_text(text, use_ai, force, "text", safe_url(url)))
    except (download.ImportProblem, ai.AIError) as e:
        raise _explain(e, ai_is_on) from e


def _read_page(page, url, use_ai):
    """Read a page with the ordinary readers. AI, if given, only fills in when those come up short."""

    def careful(text):
        """AI that is switched off or asleep mustn't spoil an import that nearly worked without it."""
        try:
            return use_ai(text)
        except ai.AIError as e:
            return {}, [str(e)]

    return importer.read_html(page, url, careful if use_ai else None)


def _read_page_with_ai(page, url, use_ai):
    """Have AI read a page from scratch. The picture and nutrition still come from the page itself."""
    try:
        known = importer.read_html(page, url)
    except download.ImportProblem:
        known = {}
    soup = importer.BeautifulSoup(page, "lxml")
    info = importer.meta(soup, url)
    recipe, warnings = use_ai(importer.page_text(importer.strip_chrome(soup)))
    recipe["images"] = known.get("images") or info["images"]
    recipe["nutrition"] = known.get("nutrition")
    recipe["source_url"] = importer.tidy_url(url)
    recipe["source_name"] = known.get("source_name") or info["site"]
    recipe["author"] = known.get("author") or info["author"]
    recipe["published"] = known.get("published") or info["published"]
    return importer.finish(recipe, ["ai"], warnings)


def _read_text(text, use_ai, force, method, url=""):
    """Read plain text. AI helps if something is missing, or if it was asked for.

    method: "text" or "photo", for the line that says where the recipe came from.
    """
    recipe, warnings, methods = importer.read_text(text), [], [method]
    if use_ai and (force or not importer.complete(recipe)):
        try:
            better, warnings = use_ai(text)
            if force or importer.score(better) > importer.score(recipe):
                recipe, methods = better, [method, "ai"]
        except ai.AIError as e:
            if force:
                raise
            warnings = [str(e)]
    if not recipe.get("ingredients") and not recipe.get("steps"):
        message = (
            "No recipe could be made out in that. Check that it includes the ingredients and the method."
        )
        raise download.ImportProblem(message, "no_recipe")
    recipe["source_url"] = importer.tidy_url(url)
    return importer.finish(recipe, methods, warnings)


def recognize_text(data):
    """Read the words in a photo with Tesseract, on this server. Returns plain text."""
    from PIL import Image, ImageOps  # only needed here

    program = shutil.which("tesseract")
    if not program:
        raise Fail("Reading photos needs the tesseract program, which isn't installed here.")
    try:
        photo = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("L")  # upright and grey
    except Exception as e:
        raise Fail("That file isn't a picture this app can read. Try a JPG or PNG.") from e
    photo = ImageOps.autocontrast(photo)
    if max(photo.size) < 1800:  # small text is read far better when enlarged
        factor = 1800 / max(photo.size)
        photo = photo.resize((max(1, int(photo.width * factor)), max(1, int(photo.height * factor))))
    photo.thumbnail((4000, 4000))
    with tempfile.NamedTemporaryFile(suffix=".png") as file:
        photo.save(file.name)
        try:
            # Page mode 4: one column of text in different sizes, which suits recipe cards.
            command = [program, file.name, "-", "--psm", "4"]
            result = subprocess.run(command, capture_output=True, timeout=120, text=True, errors="replace")
        except subprocess.TimeoutExpired as e:
            raise Fail("Reading that photo took too long. Try one that shows just the recipe.") from e
    if result.returncode:
        raise Fail("The photo couldn't be read on this server: " + result.stderr.strip()[-200:], 500)
    return result.stdout


@route("/api/import/photo", "POST", "user", slow=True)
def import_photo(ctx):
    """Read a photo of a recipe, sent as a form file named "file". "force_ai" has AI look at the photo."""
    if not ctx.files.get("file"):
        raise Fail("Choose a photo first.")
    data, vocab, ai_is_on = ctx.files["file"][0][1], Vocab(ctx.con), ai.enabled(ctx.settings)
    try:
        if ctx.data.get("force_ai"):
            if not ai_is_on:
                raise Fail("AI isn't set up. An admin can turn it on in Settings.")
            return preview(ctx, vocab, _read_photo_with_ai(ctx, vocab, data))
        text = recognize_text(data)
        use_ai = _ai_reader(ctx, vocab) if ai_is_on and ctx.settings["ai_auto"] else None
        recipe = _read_text(text, use_ai, False, "photo")
        recipe["warnings"].insert(0, "Text read from a photo often has small mistakes. Check the amounts.")
        return {**preview(ctx, vocab, recipe), "raw_text": text}
    except (download.ImportProblem, ai.AIError) as e:
        raise _explain(e, ai_is_on) from e


def _read_photo_with_ai(ctx, vocab, data):
    """Send a photo to AI. It is shrunk first, which is quicker and drops where the photo was taken."""
    try:
        image_id = images.save(data)
    except ValueError as e:
        raise Fail(str(e)) from e
    try:
        small = images.path(image_id).read_bytes()
    finally:
        images.delete(image_id)
    names = [tag["name"] for tag in vocab.tags.values() if tag["kind"] != "ingredient"]
    recipe, warnings = ai.extract(ctx.settings, "", names, (small, "image/webp"))
    return importer.finish(recipe, ["ai"], warnings)


@route("/api/import/file", "POST", "user", slow=True)
def import_file(ctx):
    """Read a file. A web page gives one recipe to check. JSON with schema.org recipes is saved straight away,
    because it can hold hundreds; that includes the file made by "Download my recipes". Recipes that are here
    already are skipped, unless "anyway" is sent."""
    if not ctx.files.get("file"):
        raise Fail("Choose a file first.")
    text = ctx.files["file"][0][1].decode("utf-8", "replace").replace("\x00", "")
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        ctx.data = {"html": text}
        return import_recipe(ctx)

    ctx.lock()
    saved, skipped, vocab = 0, [], Vocab(ctx.con)
    for item in importer.walk(data):
        if not importer.is_recipe(item):
            continue
        recipe = importer.from_schema(item, "")
        sections = item.get("ladleSections")
        own = isinstance(sections, list)
        if own and len(sections) == len(recipe["ingredients"]):
            for ingredient, section in zip(recipe["ingredients"], sections, strict=True):
                ingredient["section"] = importer.clean(section)
        found = duplicates.find(
            ctx, recipe["title"], recipe["ingredients"], importer.clean(item.get("url")), vocab
        )
        if found and not ctx.data.get("anyway"):
            skipped.append(f"{recipe['title']}: already here")
            continue
        recipe["auto_tags"] = [
            line["tag"] for line in parse_block(recipe["ingredients"], vocab) if line["tag"]
        ]
        tags = (
            _dish_tags(vocab, recipe["keywords"])
            if own
            else _all_dish_tags(vocab, recipe, recipe["keywords"])
        )
        recipe.update(
            tags=tags,
            details=item.get("ladleDetails") or recipe["details"],
            images=[],
            source_url=importer.clean(item.get("url")),
            source_name=importer.clean(item.get("ladleSource")),
            # Our own files keep the line breaks in notes. Elsewhere "comment" can be anything.
            notes=(
                item["comment"]
                if isinstance(item.get("comment"), str) and own
                else importer.clean(item.get("comment"))
            ),
            visibility=item.get("ladleVisibility"),  # write() falls back to the person's default
            servings=as_number(item.get("ladleServings")) or recipe["servings"],
        )
        try:
            write(ctx, recipe)
            saved += 1
        except Fail as e:
            skipped.append(f"{recipe['title'] or 'Untitled'}: {e}")
    if not saved and not skipped:
        raise Fail("There are no recipes in that file.")
    return {"saved": saved, "skipped": skipped}


@route("/api/parse", "POST", "user")
def parse_lines(ctx):
    """For the editor, while typing: which standard food and tag each ingredient line was recognized as."""
    items = parse_block(rows_from(ctx.data.get("lines"), "ingredients", 300), Vocab(ctx.con))
    return {
        "items": [{name: item[name] for name in ("original", "food", "tag", "section")} for item in items]
    }
