"""The addresses for importing: turns a link, page, text, photo or file into a recipe to check.

Nothing here saves a recipe, except import_file() with a file of many. The steps are

    download.py    gets the page and its pictures
    files.py       opens PDFs, documents and photos
    importer.py    finds the recipe in it
    ai.py          helps, if it is switched on
    preview()      adds standard tags and local copies of the pictures

and the interface then shows the result in the recipe form.
"""

import base64
import re
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from urllib.parse import urlsplit

from . import (
    ai,
    apps,
    browser,
    carried,
    cookbook,
    download,
    duplicates,
    diets,
    dishes,
    files,
    images,
    importer,
    links,
    upkeep,
)
from .ingredients import every_food, parse_block
from .layout import Photo
from .recipes import rows_from, safe_url, store_image
from .vocab import FOOD_KINDS, Vocab, key
from .web import Fail, as_number, route


def _ai_reader(ctx, vocab):
    """A function that lets AI read some text, for the importer. It may only choose from the existing tags."""
    names = [tag["name"] for tag in vocab.tags.values() if tag["kind"] not in FOOD_KINDS]
    return lambda text: ai.extract(ctx.settings, text, names)


def _dish_tags(vocab, keywords):
    """The labels from a site that match a standard tag for the dish. Ingredient tags come from the
    ingredients instead, because sites often list "chicken" on a page of side dishes."""
    found = (tag for word in keywords for tag in vocab.tags_for_label(word))
    return list(dict.fromkeys(tag["name"] for tag in found if tag["kind"] not in FOOD_KINDS))


def _automatic(vocab, recipe, found, chosen):
    """The names of the tags a recipe will get by itself when it is saved, as (ingredients, kind of dish).

    recipe: needs "title", "steps" and "total_min"
    found:  its ingredients from parse_block()
    chosen: names of the tags its site gave
    """
    ids = [vocab.tag_names[key(name)] for name in chosen]
    labels = (recipe.get("details") or {}).get("category") or ()
    tags = upkeep.automatic_tags(
        vocab, found, recipe["title"], recipe["steps"], recipe["total_min"], ids, labels
    )
    foods = [
        item["tag"] for item in every_food(found) if item["tag"]
    ]  # with the ones that are yet to be learned
    dish = [vocab.tags[tag]["name"] for tag in tags if vocab.tags[tag]["kind"] not in FOOD_KINDS]
    return list(dict.fromkeys(foods)), [name for name in dish if name not in chosen]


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
    recipe["tags"] = _dish_tags(vocab, keywords)
    wrong = diets.contradicted(vocab, [name for name in recipe["tags"] if name in diets.KNOWN], found)
    recipe["tags"] = [name for name in recipe["tags"] if name not in wrong]
    if "quick" in recipe["tags"] and (recipe["total_min"] or 0) > dishes.NOT_QUICK:
        recipe["tags"].remove("quick")
    recipe["details"]["doubted"] = [f"{diet}: {food}" for diet, food in wrong.items()]
    recipe["warnings"] += [
        f"The site says {diet}, but it has {food}. So it isn't tagged as that."
        for diet, food in wrong.items()
    ]
    foods, dish = _automatic(vocab, recipe, found, recipe["tags"])
    recipe["auto_tags"] = foods + dish
    recipe["ignored_keywords"] = [word for word in keywords if not vocab.tag_for(word)[0]][:20]

    offered = recipe["images"]
    found_images = _copy_pictures(ctx, offered, recipe["source_url"], 1 if ctx.data.get("one_picture") else 8)
    recipe["images"], recipe["more_images"] = found_images[:1], found_images[1:]
    if offered and not found_images:
        recipe["warnings"].append("The picture couldn't be copied. You can add one yourself.")
        recipe["missed_pictures"] = offered[:4]  # the browser extension can try them
    return recipe


# Smaller than this is a thumbnail or decoration, not a photo of the dish.
PHOTO_WIDTH, PHOTO_HEIGHT = 300, 200
MOST_PHOTOS = 12  # of one recipe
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
        except download.ImportProblem as e:
            if e.code not in WORTH_A_BROWSER or not browser.available():
                return None
        try:
            return browser.picture(address, page, _who(ctx))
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


# Problems with a plain request that a real browser may not have
WORTH_A_BROWSER = ("blocked", "busy", "unreachable")
NO_BROWSER = "This site refuses plain requests, and the browser container that could open it isn't running."


def _who(ctx):
    """The name by which the browser container keeps somebody's cookies apart from those of others."""
    return who_is(ctx.user)


def who_is(user):
    """The same for the row of a user. It has the moment they joined in it, because the number of somebody who was deleted
    is given out again, and their cookies aren't for the next person."""
    return f"user-{user['id']}-{re.sub(r'[^0-9]', '', user['created_at'])}"


# Sites that turned away a plain request and opened in the browser: name -> until when to go there with the browser straight
# away. Asking a site twice for each page, the first time in a way that it refuses, only makes it more careful.
_needs_browser: dict[str, float] = {}
REMEMBER_FOR = 86400  # seconds


def _site(url):
    """The name of the site in a link."""
    return urlsplit(url).netloc.lower()


def _read_link(url, read, who):
    """Get a page and read the recipe in it, first the quick way and then with the browser, if there is one.

    read: a function that takes (page, address) and returns a recipe, or raises ImportProblem
    who:  what _who() says

    The browser is also asked when a page came but had no recipe in it, because some pages are empty until their
    scripts have run. If that doesn't help either, the more telling of the two problems is reported.
    """
    straight = browser.available() and _needs_browser.get(_site(url), 0) > time.time()
    try:
        if straight:
            raise download.ImportProblem("This site only opens its pages in a real browser.", "blocked")
        page, address, kind = download.fetch(url)
        if kind and not re.search(r"html|xml|text/plain|octet", kind, re.I):
            raise Fail("That link is a file, not a web page.", 422, code="no_recipe")
        return read(page, address)
    except download.ImportProblem as e:
        problem = e
    if problem.code not in (*WORTH_A_BROWSER, "no_recipe") or not browser.available():
        if problem.code == "blocked" and not browser.available():
            raise download.ImportProblem(NO_BROWSER, "blocked") from problem
        raise problem
    try:
        opened = browser.open_page(url, who)
        if problem.code == "blocked":
            _needs_browser[_site(url)] = time.time() + REMEMBER_FOR
        return read(*opened)
    except download.ImportProblem as e:
        if straight and e.code == "no_browser":  # it stopped since, so ask the plain way after all
            _needs_browser.pop(_site(url), None)
            return _read_link(url, read, who)
        if e.code == "no_browser" and problem.code == "blocked":
            raise download.ImportProblem(NO_BROWSER, "blocked") from e
        # A browser that isn't running says nothing about the site.
        raise (problem if e.code == "no_browser" or problem.code == "no_recipe" else e) from e


def _read_or_follow(ctx, url, read):
    """Read the recipe at a link. If the page only points to it, on another page or site, that one is read.

    Raises ImportProblem, or Fail with "links" when the page has several recipes to choose from.
    """
    seen = {}

    def keep(page, address):
        """Read a page, and remember it for its links."""
        seen["page"], seen["address"] = page, address
        return read(page, address)

    recipe, problem = None, None
    try:
        recipe = _read_link(url, keep, _who(ctx))
        if importer.complete(recipe):
            return recipe
    except download.ImportProblem as e:
        if e.code != "no_recipe" or not seen:
            raise
        problem = e
    page, address = seen["page"], seen["address"]
    others = links.all_recipes(page, address)
    target = links.recipe_link(page, address)
    if not target and others and ai.enabled(ctx.settings) and ctx.settings["ai_auto"]:
        title = importer.meta(importer.BeautifulSoup(page, "lxml"), address)["title"]
        try:
            picked = ai.pick_link(ctx.settings, title, others)
        except ai.AIError:
            picked = None  # it was only an extra
        target = picked["url"] if picked else None
    if target:
        try:
            there = _read_link(target, read, _who(ctx))
        except (download.ImportProblem, Fail):
            there = None
        if there and (importer.complete(there) or not recipe):
            there["details"] = {**there["details"], "found_on": address}
            there["warnings"].append(
                f"That page links to the recipe at {there['source_name']}, so it was read there."
            )
            return there
    if recipe:
        return recipe
    if len(others) > 1:
        raise Fail(
            "This page doesn't have a recipe itself, but it links to some.", 422, code="links", links=others
        )
    raise problem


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
    reader = _read_page_with_ai if force else _read_page

    def read(page, address):
        """Read a page with the readers that were asked for."""
        return reader(page, safe_url(address), use_ai)

    try:
        if not page and not text:
            if not url:
                raise Fail("Paste a link first.")
            return preview(ctx, vocab, _read_or_follow(ctx, url, read))
        if page:
            return preview(ctx, vocab, read(page, url))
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
    soup = importer.BeautifulSoup(importer.page.shorten(page), "lxml")
    info = importer.meta(soup, url)
    recipe, warnings = use_ai(importer.page_text(importer.without_menus(soup)))
    recipe["images"] = known.get("images") or info["images"]
    recipe["nutrition"] = known.get("nutrition")
    recipe["source_url"] = importer.tidy_url(url)
    recipe["source_name"] = known.get("source_name") or info["site"]
    recipe["author"] = known.get("author") or info["author"]
    recipe["published"] = known.get("published") or info["published"]
    return importer.finish(recipe, ["ai"], warnings)


def _read_text(text, use_ai, force, method, url=""):
    """Read plain text. AI helps if something is missing, or if it was asked for.

    method: "text", "photo" or "file", for the line that says where the recipe came from.
    """
    own = carried.take_out(text.encode("utf-8", "replace"))
    if len(own) == 1:  # copied out of a file that Ladle made
        return next(apps.from_schema(own, "a document of Ladle"))["recipe"]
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
        raise download.ImportProblem(NOTHING, "no_recipe")
    recipe["source_url"] = importer.tidy_url(url)
    return importer.finish(recipe, methods, warnings)


def store_pictures(ctx, recipe, pictures):
    """Keep the photos that came inside a file, and offer them with a recipe that went through preview()."""
    ids, prints = [], []
    for data in pictures[:8]:
        size = images.measure(data)
        if not size or any(images.looks_like(size[2], other) for other in prints):
            continue
        prints.append(size[2])
        try:
            ids.append(store_image(ctx, data))
        except Fail:  # damaged after all
            continue
    if ids:
        recipe["images"], recipe["more_images"] = ids[:1], ids[1:] + recipe.get("more_images", [])
    return recipe


def read_document(data, name, use_ai=None, force=False, opened=None):
    """The recipes in a file, each as (recipe, photos), without tags yet. For a saved page, {"html", "url"} instead.

    name:   what the file was called. It is the title when nothing in the file can be.
    opened: what files.open_file() made of it, if that was done already
    """
    if opened is None and _is_export(data, name):
        return _exported(data, name)
    found = opened or files.open_file(data, name)
    if found.carried:
        return _carried(found)
    if found.html:
        return {"html": found.html, "url": found.address}
    parts = cookbook.recipes_of(found)
    # Plain text goes to its reader as it is, because blank lines and indents mean something there
    texts = [found.text] if found.text and len(parts) < 2 else [cookbook.as_text(part) for part in parts]
    out, problem = [], None
    for part, text in zip(parts, texts, strict=False):
        try:
            recipe = _read_text(
                text, use_ai, force, "photo" if found.scanned else "file", safe_url(found.address)
            )
        except download.ImportProblem as e:
            problem = e
            continue
        if len(parts) < 2 and (not recipe["title"] or cookbook.INGREDIENTS_HEADING.match(recipe["title"])):
            recipe["title"] = found.title or files.name_as_title(name)
        recipe["read_from"] = found.kind
        if found.scanned:
            recipe["warnings"].insert(0, SCANNED)
        if found.printed and recipe["source_url"]:
            recipe["warnings"].append(PRINTED)
        if found.left_out:
            recipe["warnings"].append(f"The last {found.left_out} pages were too many, so they weren't read.")
        out.append((recipe, [found.photos[line.photo] for line in part if isinstance(line, Photo)]))
    if not out:
        raise problem or download.ImportProblem(NOTHING, "no_recipe")
    return out


def _is_export(data, name):
    """Whether a file comes from an app, such as a .json, rather than being a document or page, whatever it is called."""
    if files.kind_of(data) not in ("text", "zip", ""):
        return False
    try:
        return apps.kind_of(name, data[:5000]) == "archive"
    except apps.NotAnExport:
        return False


def _exported(data, name):
    """The one recipe in the export of an app, as read_document() gives it. More than one is for batch.py: raises "several"."""
    first, titles = None, []
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "export"
        path.write_bytes(data)
        try:
            for one in apps.read(path, name):
                first = first or one
                titles.append(one["recipe"]["title"] if "recipe" in one else one["file"])
        except apps.NotAnExport as e:
            raise download.ImportProblem(str(e), "no_recipe") from e
    if len(titles) > 1 or "recipe" not in first:  # a page or photo inside has to be read by itself
        what = "recipe" if "recipe" in first else "file"
        count = (
            f"There are {len(titles)} {what}s in this file."
            if len(titles) > 1
            else f"There is a {what} in this file."
        )
        raise Fail(count, 422, code="several", titles=titles)
    return [(first["recipe"], first["pictures"])]


def _carried(found):
    """The recipes that a document of Ladle carries as data, each with its photos out of the document."""
    if found.html:
        shown = re.findall(r'src="data:image/\w+;base64,([A-Za-z0-9+/=]+)"', found.html)
        photos = iter([base64.b64decode(one) for one in shown])
    else:
        photos = iter(found.photos.values())
    out = []
    for schema in found.carried:
        one = next(apps.from_schema([schema], "a document of Ladle"), None)
        if one:
            count = schema.get("ladlePictures")
            mine = [next(photos, None) for _ in range(count if count in (1, 2, 3) else 0)]
            out.append((one["recipe"], one["pictures"] or [photo for photo in mine if photo]))
    if not out:
        raise download.ImportProblem(NOTHING, "no_recipe")
    return out


SCANNED = "Text read from a photo often has small mistakes. Check the amounts."
PRINTED = "This is a web page that was printed. Adding its link instead gives a cleaner result."
NOTHING = "No recipe could be made out in that. Check that it includes the ingredients and the method."


@route("/api/import/visit", "POST", "user", slow=True)
def visit(ctx):
    """Look at a page in the browser container, and click and type in it, for a site that asks for a person.

    {"url", "width", "height"} opens one and returns its "id". Then {"id"} with "what":

    look                                a "picture" of it now (JPEG as base64), its "url" and "title", and whether it has a "recipe"
    click, scroll, text, key, back, reload    pass on what the person did: "x" and "y", "text", or "key"
    down, move, up                            the same for a button that has to be held, or something to drag
    take                                its "url" and "html", to send to /api/import
    end                                 close it. It also closes after two minutes without a question.
    """
    if not browser.available():
        raise Fail(NO_BROWSER, 422, code="no_browser")
    what, number = ctx.text("what", 20) or "look", ctx.text("id", 100)
    try:
        if not number:
            size = {
                name: ctx.data.get(name)
                for name in ("width", "height")
                if isinstance(ctx.data.get(name), int)
            }
            return browser.visit("", _who(ctx), url=ctx.text("url", 2000, "Paste a link first."), **size)
        if what in ("look", "take", "end"):
            return browser.visit(what, _who(ctx), id=number)
        said = {name: ctx.data[name] for name in ("x", "y", "text", "key") if name in ctx.data}
        return browser.visit("do", _who(ctx), id=number, what=what, **said)
    except download.ImportProblem as e:
        raise Fail(str(e), 422, code=e.code) from e


@route("/api/import/visit", "DELETE", "user", slow=True)
def visit_forget(ctx):
    """Have the browser container forget what sites know about you: that you answered them, or signed in there."""
    if not browser.available():
        raise Fail(NO_BROWSER, 422, code="no_browser")
    try:
        browser.forget(_who(ctx))
    except download.ImportProblem as e:
        raise Fail(str(e), 422, code=e.code) from e


@route("/api/import/photo", "POST", "user", slow=True)
def import_photo(ctx):
    """Read a photo of a recipe, sent as a form file named "file". Several of them are the pages of one recipe, in order.

    "force_ai" has AI look at the photo. "raw_text" in the answer has the words that were found.
    """
    sent = [data for _, data in ctx.files.get("file") or []]
    if not sent:
        raise Fail("Choose a photo first.")
    if len(sent) > MOST_PHOTOS:
        raise Fail(f"That's too many photos for one recipe. Use up to {MOST_PHOTOS}.")
    vocab, ai_is_on = Vocab(ctx.con), ai.enabled(ctx.settings)
    try:
        if ctx.data.get("force_ai"):
            if not ai_is_on:
                raise Fail("AI isn't set up. An admin can turn it on in Settings.")
            return preview(
                ctx,
                vocab,
                _read_photo_with_ai(ctx, vocab, sent),
            )
        lines = files.read_pictures(sent).lines
        text = cookbook.as_text(lines)
        use_ai = _ai_reader(ctx, vocab) if ai_is_on and ctx.settings["ai_auto"] else None
        recipe = _read_text(text, use_ai, False, "photo")
        recipe["warnings"].insert(0, SCANNED)
        return {**preview(ctx, vocab, recipe), "raw_text": text}
    except (download.ImportProblem, ai.AIError) as e:
        raise _explain(e, ai_is_on) from e


def _read_photo_with_ai(ctx, vocab, pages):
    """Send photos to AI. They are shrunk first, which is quicker and drops where they were taken. Several become one."""
    try:
        if len(pages) > 1:
            small, kind = images.stacked(pages), "image/jpeg"
        else:
            image_id = images.save(pages[0])
            try:
                small, kind = images.path(image_id).read_bytes(), "image/webp"
            finally:
                images.delete(image_id)
    except ValueError as e:
        raise Fail(str(e)) from e
    names = [tag["name"] for tag in vocab.tags.values() if tag["kind"] not in FOOD_KINDS]
    recipe, warnings = ai.extract(ctx.settings, "", names, (small, kind))
    return importer.finish(recipe, ["ai"], warnings)


@route("/api/import/file", "POST", "user", slow=True)
def import_file(ctx):
    """Read a file with one recipe, sent as a form file named "file", and show it for checking.

    PDF, Word (.docx), OpenDocument, RTF, EPUB, e-mails, saved pages and text. When there are several recipes in it, the answer
    is the problem "several" with their "titles"; /api/import/upload then adds them all.
    """
    if not ctx.files.get("file"):
        raise Fail("Choose a file first.")
    name, data = ctx.files["file"][0]
    ai_is_on, force = ai.enabled(ctx.settings), bool(ctx.data.get("force_ai"))
    if force and not ai_is_on:
        raise Fail("AI isn't set up. An admin can turn it on in Settings.")
    vocab = Vocab(ctx.con)
    use_ai = _ai_reader(ctx, vocab) if ai_is_on and (ctx.settings["ai_auto"] or force) else None
    try:
        found = read_document(data, name, use_ai, force)
        if isinstance(found, dict):
            ctx.data = {**ctx.data, **found}
            return import_recipe(ctx)
        if len(found) > 1:
            titles = [recipe["title"] or "Without a name" for recipe, _ in found]
            raise Fail(f"There are {len(found)} recipes in this file.", 422, code="several", titles=titles)
        recipe, pictures = found[0]
        return store_pictures(ctx, preview(ctx, vocab, recipe), pictures)
    except (download.ImportProblem, ai.AIError) as e:
        raise _explain(e, ai_is_on) from e


@route("/api/parse", "POST", "user")
def parse_lines(ctx):
    """For the editor, while typing: which foods and tags each ingredient line was recognized as.

    Send the {"lines"}, and for the tags about the dish also "title", "steps", "total_min" and the chosen "tags".
    """
    vocab = Vocab(ctx.con)
    items = parse_block(rows_from(ctx.data.get("lines"), "ingredients", 300), vocab)
    steps = [
        {"text": str(step.get("text", "") if isinstance(step, dict) else step)}
        for step in rows_from(ctx.data.get("steps"), "steps", 200)
    ]
    recipe = {
        "title": ctx.text("title", 1000),
        "steps": steps,
        "total_min": as_number(ctx.data.get("total_min"), 100_000),
    }
    chosen = [vocab.tag_for(name)[0] for name in ctx.items("tags")[:60] if isinstance(name, str)]
    foods, dish = _automatic(vocab, recipe, items, [tag["name"] for tag in chosen if tag])
    shown = ("original", "food", "name", "tag", "section", "qty", "unit")
    return {
        "items": [
            {
                **{name: item[name] for name in shown},
                "more": [
                    {name: food.get(name) for name in shown} | {"part": food["part"]} for food in item["more"]
                ],
            }
            for item in items
        ],
        "tags": foods + dish,
    }
