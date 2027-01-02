"""Adds many recipes at once, in the background: links, photos, saved pages, and the exports of other apps.

Everything that is waiting is a row in the import_queue table, read by a few workers, so it goes on when the person
closes the page, and picks up where it was after a restart. Files wait in the queue folder. Complete recipes are saved
straight away. The rest is listed with the reason, to be looked at one by one: recipes that are already here, pages
without a whole recipe, and sites that refuse. Those last ones can be opened by the browser extension (companion.py).
"""

import json
import logging
import re
import secrets
import threading
import time
from pathlib import Path

from . import apps, collecting, config, cookbook, db, download, duplicates, files, images, workers
from .importing import import_photo, import_recipe, preview, read_document, store_pictures
from .recipes import VISIBILITIES, write
from .vocab import Vocab
from .web import Ctx, Fail, as_id, route

log = logging.getLogger("ladle")

MOST = 5000  # links in one go
SAME_SITE_WAIT = 1.5  # seconds between two pages of one site, so it doesn't take us for an attack
TRY_AGAIN = (20, 120)  # seconds to wait before the second and third try
WORTH_RETRYING = ("unreachable", "busy")
HEAVY = "('photo','document','page','archive')"  # kinds that are work for the processor
OPEN = "('waiting','reading')"  # not finished yet
# Problems that go away when the page is opened in the person's own browser
FOR_THE_EXTENSION = ("blocked", "no_browser")

_new_work = threading.Event()
_lock = threading.Lock()


# --- addresses -----------------------------------------------------------------------------------


@route("/api/import/batch", need="user")
def progress(ctx):
    """What you added and what became of it, with a count for each state."""
    items = ctx.all(
        "SELECT q.id, q.url, q.kind, q.state, q.note, q.code, q.title, q.recipe_id FROM import_queue q "
        "WHERE q.user_id=? ORDER BY q.id",
        ctx.uid,
    )
    counts: dict[str, int] = {}
    for item in items:
        counts[item["state"]] = counts.get(item["state"], 0) + 1
    return {
        "items": items,
        "counts": counts,
        "busy": any(state in counts for state in ("waiting", "reading")),
    }


def _options(ctx):
    """What the person chose for everything in this batch, as JSON to keep with each item."""
    options = {}
    if ctx.data.get("visibility") in VISIBILITIES:
        options["visibility"] = ctx.data["visibility"]
        if ctx.data["visibility"] == "household":  # as it is now: they may be in another one when it is saved
            options["household_id"] = as_id(ctx.data.get("household_id")) or ctx.hid
    collection = as_id(ctx.data.get("collection_id"))
    if collection:
        if not collecting.may_add_to(ctx, collection):
            raise Fail("That collection no longer exists.", 404)
        options["collection_id"] = collection
    return json.dumps(options)


def _tidy_up(ctx):
    """Clear the list of last time, if everything on it has been dealt with."""
    if not ctx.one(f"SELECT 1 FROM import_queue WHERE user_id=? AND state IN {OPEN}", ctx.uid):
        _forget(ctx, "1")


def _forget(ctx, condition):
    """Remove items of this person from the list, and their files."""
    where = f"user_id=? AND state<>'reading' AND {condition}"
    with_files = ctx.all(f"SELECT kind, file FROM import_queue WHERE {where} AND file<>''", ctx.uid)
    ctx.con.execute(f"DELETE FROM import_queue WHERE {where}", (ctx.uid,))
    for item in with_files:
        _remove_file(item)


@route("/api/import/batch", "POST", "user")
def add(ctx):
    """Add links: {"urls": [...]}, and optionally "visibility" and "collection_id" for all of them.

    "text" can hold them instead: any text with links in it, such as the bookmarks a browser saves. Ones that are
    waiting already aren't added twice. "more": true keeps the list of last time.
    """
    text = ctx.data.get("text")
    wanted = links_in(text) if isinstance(text, str) else []
    wanted += [str(url).strip()[:2000] for url in ctx.items("urls") if isinstance(url, str) and url.strip()]
    wanted = list(dict.fromkeys(wanted))
    if not wanted:
        raise Fail("There are no links in that." if text else "Paste a link first.")
    if len(wanted) > MOST:
        raise Fail(f"That's {len(wanted):,} links. Add up to {MOST:,} at a time.")
    options = _options(ctx)
    if not ctx.data.get("more"):
        _tidy_up(ctx)
    waiting = {
        row["url"]
        for row in ctx.all(f"SELECT url FROM import_queue WHERE user_id=? AND state IN {OPEN}", ctx.uid)
    }
    new = [url for url in wanted if url not in waiting]
    ctx.con.executemany(
        "INSERT INTO import_queue(user_id, url, options) VALUES(?,?,?)",
        [(ctx.uid, url, options) for url in new],
    )
    _new_work.set()
    return {"added": len(new)}


def links_in(text):
    """The web links in a text, in order and without repeats. Reads lists, tables and saved bookmarks alike."""
    found = re.findall(r"https?://[^\s\"'<>|\\^`{}]+", text.replace("&amp;", "&"), re.I)
    links = (link.rstrip(".,;:!?*") for link in found)
    # A bracket at the end belongs to the text around the link, unless it was opened inside it.
    links = (link[:-1] if link.endswith(")") and "(" not in link else link for link in links)
    return [link[:2000] for link in dict.fromkeys(links) if workers.site_of(link)]


@route("/api/import/upload", "POST", "user", to_disk=True)
def upload(ctx):
    """Add one file: a photo, a saved page, a list of links, or the export of another app.

    The body is the file itself. In the address: ?name=recipes.zip, and optionally visibility and collection_id. "more=1"
    keeps the list of last time, for the second and later files of a group.
    """
    name, place = ctx.files["file"][0]
    name = Path(name.replace("\\", "/")).name[:200] or "file"
    with place.open("rb") as file:
        head = file.read(5000)
    if not head:
        raise Fail(f"{name} is empty.")
    try:
        kind = apps.kind_of(name, head)
    except apps.NotAnExport as e:
        raise Fail(f"{name}: {e}") from e
    if (
        kind == "archive" and head[:2] == b"PK" and files.zip_kind(place) not in ("", "damaged")
    ):  # a document, whatever it is called
        kind = "document"
    options = _options(ctx)
    if not ctx.data.get("more"):
        _tidy_up(ctx)
    if kind == "page" and place.stat().st_size < config.MAX_UPLOAD:  # a list of links, or saved bookmarks
        text = place.read_text("utf-8", "replace")
        links = links_in(text)
        is_list = (
            "NETSCAPE-Bookmark-file" in text[:500] or len("".join(links)) > len(re.sub(r"\s", "", text)) * 0.6
        )
        if links and is_list:
            rows = [(ctx.uid, link, options) for link in links[:MOST]]
            ctx.con.executemany("INSERT INTO import_queue(user_id, url, options) VALUES(?,?,?)", rows)
            _new_work.set()
            return {"added": len(rows), "kind": "links"}
    _put_file(ctx.con, ctx.uid, kind, name, options, place)
    _new_work.set()
    return {"added": 1, "kind": kind}


def _put_file(con, user_id, kind, name, options, content):
    """Put a file in the queue. content is the place of a file, which is moved, or bytes."""
    config.QUEUE_DIR.mkdir(parents=True, exist_ok=True)
    stored = secrets.token_urlsafe(16)
    if isinstance(content, Path):
        content.rename(config.QUEUE_DIR / stored)
    else:
        (config.QUEUE_DIR / stored).write_bytes(content)
    con.execute(
        "INSERT INTO import_queue(user_id, url, kind, file, options) VALUES(?,?,?,?,?)",
        (user_id, name, kind, stored, options),
    )


@route("/api/import/batch/retry", "POST", "user")
def retry(ctx):
    """Try items again: {"ids": [...]}. With "anyway": true, one is saved even if it looks like a recipe you have,
    or isn't complete."""
    for item_id in ctx.ids("ids", MOST):
        ctx.con.execute(
            "UPDATE import_queue SET state='waiting', note='', code='', tries=0, after=0, anyway=? "
            f"WHERE id=? AND user_id=? AND state NOT IN {OPEN}",
            (int(ctx.data.get("anyway") is True), item_id, ctx.uid),
        )
    _new_work.set()


@route("/api/import/batch", "DELETE", "user")
def clear(ctx):
    """Clear the list, or only {"ids": [...]}. What is still waiting is dropped too; recipes that were added stay."""
    ids = ctx.ids("ids", MOST)
    _forget(ctx, f"id IN ({','.join(map(str, ids))})" if ids else "1")


@route("/api/import/batch/{id:int}", "POST", "user", slow=True)
def look(ctx):
    """Read one item again and show it for checking, instead of saving it. Answers like /api/import."""
    item = ctx.one("SELECT * FROM import_queue WHERE id=? AND user_id=?", ctx.path["id"], ctx.uid)
    if not item:
        raise Fail("That is no longer on the list.", 404)
    return _recipe_of(ctx, item)


# --- in the background ---------------------------------------------------------------------------


def start(stop):
    """Start the workers. `stop` is an event that ends them."""
    with db.session() as con:  # what was being read when the app stopped has to start over
        con.execute("UPDATE import_queue SET state='waiting' WHERE state='reading'")
    for _ in range(workers.pages()):
        threading.Thread(target=_work, args=(stop,), daemon=True).start()


def _work(stop):
    """One worker: reads one thing after another, and sleeps while there are none."""
    workers.in_background()
    while not stop.is_set():
        try:
            item = _next()
            if item:
                _finish(item, *_read(item))
                continue
        except Exception:
            log.exception("An import in the background failed")
        _new_work.wait(1)
        _new_work.clear()


def _next():
    """Take the next item that may be read now, or None. Links wait until their site may be asked again."""
    now = time.time()
    with db.session() as con:  # a look without the write lock, because this happens every second
        if not con.execute(
            "SELECT 1 FROM import_queue WHERE state='waiting' AND after<=?", (now,)
        ).fetchone():
            return None
    with _lock, db.session() as con:
        con.execute("BEGIN IMMEDIATE")
        # Reading photos and documents is work for the processor. So many at a time, and links go on beside them
        heavy = con.execute(f"SELECT COUNT(*) FROM import_queue WHERE state='reading' AND kind IN {HEAVY}")
        full = heavy.fetchone()[0] >= workers.files()
        rows = con.execute(
            "SELECT id, kind, url FROM import_queue WHERE state='waiting' AND after<=? "
            f"AND (kind NOT IN {HEAVY} OR NOT ?) ORDER BY id",
            (now, full),
        )
        busy = set()  # a list can have hundreds of links to one site after another: look beyond those
        for row in rows.fetchall():
            site = workers.site_of(row["url"]) if row["kind"] == "url" else ""
            if site in busy:
                continue
            if workers.turns.take(site):
                con.execute("UPDATE import_queue SET state='reading' WHERE id=?", (row["id"],))
                return dict(con.execute("SELECT * FROM import_queue WHERE id=?", (row["id"],)).fetchone())
            busy.add(site)
    return None


def _context(con, user_id):
    """A Ctx for working in the name of somebody without a request, or None if their account is switched off."""
    user = con.execute("SELECT * FROM users WHERE id=? AND active=1", (user_id,)).fetchone()
    return Ctx(None, con, dict(user), db.get_settings(con), {}, {}) if user else None


def _read(item):
    """Read one item and save its recipe. Returns the columns that changed in its row, see _finish()."""
    try:
        with db.session() as con:
            ctx = _context(con, item["user_id"])
            if not ctx:
                return "failed", "This account is switched off."
            if item["kind"] == "archive":
                return _open_archive(item)
            opened = None
            if item["kind"] in ("document", "page"):
                opened = files.open_file(_bytes_of(item), item["url"])
                if (
                    len(opened.carried) > 1
                    or not (opened.html or opened.carried)
                    and len(cookbook.recipes_of(opened)) > 1
                ):
                    return _open_document(item, opened)
            return save(ctx, _recipe_of(ctx, item, opened), item)
    except Fail as e:
        code = e.extra.get("code") or ""
        if code in WORTH_RETRYING and item["tries"] < len(TRY_AGAIN):
            later = int(time.time()) + TRY_AGAIN[item["tries"]]
            return "waiting", "Trying again soon. " + str(e), "", None, later, code
        return "failed", str(e), "", None, 0, code
    except Exception:  # a bug, or a full disk. The item mustn't stay on "reading" for ever.
        log.exception("Importing %s failed", item["url"])
        return "failed", "Something went wrong on the server. The log has the details."
    finally:
        if item["kind"] == "url":
            workers.turns.done(workers.site_of(item["url"]), SAME_SITE_WAIT)


def _bytes_of(item):
    """The file of an item."""
    try:
        return (config.QUEUE_DIR / item["file"]).read_bytes()
    except OSError as e:
        raise Fail("That file is no longer here. Add it again.") from e


def _recipe_of(ctx, item, opened=None):
    """The recipe in a queued link or file, as preview() makes it. opened: what files.open_file() made of it, if it did."""
    ctx.data = {"one_picture": True}
    if item["kind"] == "url":
        ctx.data["url"] = item["url"]
        return import_recipe(ctx)
    data = _bytes_of(item)
    if item["kind"] == "photo":
        ctx.files = {"file": [(item["url"], data)]}
        return import_photo(ctx)
    if item["kind"] in ("page", "document"):
        try:
            read = read_document(data, item["url"], opened=opened)
        except download.ImportProblem as e:
            raise Fail(str(e), 422, code=e.code) from e
        if isinstance(read, dict):
            ctx.data.update(read)
            return import_recipe(ctx)
        recipe = store_pictures(ctx, preview(ctx, Vocab(ctx.con), read[0][0]), read[0][1])
        return {**recipe, "more_images": []}
    if item["kind"] == "archive":  # the file of another app: what was in it has lines of its own
        raise Fail("That file was opened. Its recipes are on the list.")
    found = json.loads(data)
    recipe = {**found["recipe"], "images": []}
    missing = found["recipe"]["images"]
    pictures = []
    for name in found["pictures"]:
        picture = (config.QUEUE_DIR / name).read_bytes() if (config.QUEUE_DIR / name).exists() else None
        try:
            pictures.append(images.save(picture)) if picture else None
        except ValueError:  # not a picture after all
            log.info("Skipped a damaged picture inside an import")
    recipe = preview(ctx, Vocab(ctx.con), {**recipe, "images": [] if pictures else missing})
    for image_id in pictures:
        ctx.con.execute("INSERT INTO images(id, owner_id) VALUES(?,?)", (image_id, ctx.uid))
    recipe["images"] = pictures or recipe["images"]
    return recipe


def save(ctx, recipe, item):
    """Save a recipe from the queue, unless it is here already or incomplete.

    item: its row in the queue; "anyway" and "options" count

    Returns (state, note, title, recipe id) for the row.
    """
    title = recipe["title"]
    note = "Read from a photo. Compare the amounts with it." if "photo" in recipe.get("methods", ()) else ""
    if (
        item["kind"] == "recipe" and title
    ):  # somebody's own recipes from another app are all kept, whole or not
        missing = " and ".join(name for name in ("ingredients", "steps") if not recipe[name])
        note = f"It had no {missing} in the other app." if missing else ""
        if not recipe["ingredients"] and not recipe["steps"]:
            recipe["steps"] = [{"section": "", "text": "Nothing was written down. See the notes or picture."}]
    whole = recipe["ingredients"] and recipe["steps"]
    if not whole and not (
        (item["anyway"] or item["kind"] == "recipe") and title and (recipe["ingredients"] or recipe["steps"])
    ):
        missing = "method was" if recipe["ingredients"] else "ingredients were"
        return "incomplete", f"No {missing} found.", title
    if not title:
        return "incomplete", "No name was found.", title
    ctx.lock()
    # Again, now that nobody else can save: another worker may have just added the same recipe.
    same = duplicates.find(ctx, title, recipe["ingredients"], recipe["source_url"])
    if same and same["why"] == "link" and not (item["anyway"] and item["kind"] != "url"):
        return "duplicate", "", same["title"], same["id"]
    if same and not item["anyway"]:
        return "similar", same["title"], title, same["id"]
    options = json.loads(item["options"] or "{}")
    if options.get("visibility") and not recipe.get("visibility"):
        recipe["visibility"], recipe["household_id"] = options["visibility"], options.get("household_id")
    rid, _ = write(ctx, recipe)
    if options.get("collection_id") and collecting.may_add_to(ctx, options["collection_id"]):
        collecting.put_in(ctx, options["collection_id"], rid)
    if recipe.get("my_rating"):  # what this person thought of it in their other app
        ctx.con.execute(
            "INSERT INTO reviews(user_id, recipe_id, rating) VALUES(?,?,?)",
            (ctx.uid, rid, recipe["my_rating"]),
        )
    if recipe.get("favorite"):
        ctx.con.execute("INSERT INTO favorites(user_id, recipe_id) VALUES(?,?)", (ctx.uid, rid))
    return "added", note, title, rid


def _open_archive(item):
    """Take the export of an app apart, and put each recipe in it in the queue as an item of its own."""
    count, others = 0, 0
    try:
        for found in apps.read(config.QUEUE_DIR / item["file"], item["url"]):
            with db.session() as con:  # one by one, so they show up while a large file is still being read
                if "file" in found:
                    try:
                        kind = apps.kind_of(found["file"], found["data"][:5000])
                    except apps.NotAnExport:
                        continue
                    _put_file(con, item["user_id"], kind, found["file"], item["options"], found["data"])
                    others += 1
                else:
                    pictures = []
                    for picture in found["pictures"][:20]:
                        pictures.append("picture-" + secrets.token_urlsafe(16))
                        (config.QUEUE_DIR / pictures[-1]).write_bytes(picture)
                    content = json.dumps({"recipe": found["recipe"], "pictures": pictures}).encode()
                    _put_file(
                        con, item["user_id"], "recipe", found["recipe"]["title"], item["options"], content
                    )
                    count += 1
            _new_work.set()
    except apps.NotAnExport as e:
        return ("failed", str(e)) if not (count or others) else ("opened", str(e))
    inside = [f"{count} recipe{'' if count == 1 else 's'}"] if count else []
    inside += [f"{others} file{'' if others == 1 else 's'}"] if others else []
    return "opened", " and ".join(inside) + " inside"


def _open_document(item, opened):
    """Put each recipe of a document that holds several in the queue as an item of its own."""
    try:
        read = read_document(b"", item["url"], opened=opened)
    except download.ImportProblem as e:
        return "failed", str(e)
    for recipe, photos in read:
        pictures = []
        for photo in photos[:20]:
            pictures.append("picture-" + secrets.token_urlsafe(16))
            (config.QUEUE_DIR / pictures[-1]).write_bytes(photo)
        content = json.dumps({"recipe": recipe, "pictures": pictures}).encode()
        with db.session() as con:
            _put_file(con, item["user_id"], "part", recipe["title"] or item["url"], item["options"], content)
    _new_work.set()
    return "opened", f"{len(read)} recipes inside"


def _finish(item, state, note="", title="", recipe_id=None, after=0, code=""):
    """Write down what became of an item. The file of one that is done isn't needed any more."""
    done = state in ("added", "opened", "duplicate")
    if done and item["file"]:
        _remove_file(item)
    with db.session() as con:
        con.execute(
            "UPDATE import_queue SET state=?, note=?, title=?, recipe_id=?, after=?, code=?, file=?, tries=tries+1 WHERE id=?",
            (state, note, title, recipe_id, after, code, "" if done else item["file"], item["id"]),
        )


def _remove_file(item):
    """Remove an item's file, and for a recipe out of an export also its pictures."""
    place = config.QUEUE_DIR / item["file"]
    if item["kind"] in ("recipe", "part"):
        try:
            for name in json.loads(place.read_bytes())["pictures"]:
                (config.QUEUE_DIR / Path(name).name).unlink(missing_ok=True)
        except (OSError, ValueError, KeyError):
            log.info("A file in the queue was gone already")
    place.unlink(missing_ok=True)
