"""Adds many links at once, in the background.

The links are kept in the import_queue table and read by a few workers, so it goes on when the person closes the page,
and picks up where it was after a restart. Complete recipes are saved straight away. The rest is listed with the reason,
to be looked at one by one: links that are already here, pages without a whole recipe, and sites that refuse.
"""

import logging
import threading
import time
from urllib.parse import urlsplit

from . import db, duplicates
from .importing import import_recipe
from .recipes import write
from .web import Ctx, Fail, route

log = logging.getLogger("ladle")

WORKERS = 4  # links read at the same time
MOST = 1000  # links in one go
SAME_SITE_WAIT = 1.5  # seconds between two pages of one site, so it doesn't take us for an attack
TRY_AGAIN = (20, 120)  # seconds to wait before the second and third try
WORTH_RETRYING = ("unreachable", "busy")
OPEN = "('waiting','reading')"  # not finished yet

_new_work = threading.Event()
_sites: dict[str, float] = {}  # site -> when it may be asked again
_lock = threading.Lock()


# --- addresses -----------------------------------------------------------------------------------


@route("/api/import/batch", need="user")
def progress(ctx):
    """Your links and what became of them, with a count for each state."""
    items = ctx.all(
        "SELECT q.id, q.url, q.state, q.note, q.title, q.recipe_id FROM import_queue q WHERE q.user_id=? ORDER BY q.id",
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


@route("/api/import/batch", "POST", "user")
def add(ctx):
    """Add links: {"urls": [...]}. Ones that are waiting already aren't added twice."""
    wanted = [str(url).strip()[:2000] for url in ctx.items("urls") if isinstance(url, str) and url.strip()]
    if not wanted:
        raise Fail("Paste a link first.")
    if len(wanted) > MOST:
        raise Fail(f"That's {len(wanted)} links. Add up to {MOST} at a time.")
    waiting = {
        row["url"]
        for row in ctx.all(f"SELECT url FROM import_queue WHERE user_id=? AND state IN {OPEN}", ctx.uid)
    }
    if not waiting:  # the list of last time has been dealt with
        ctx.con.execute("DELETE FROM import_queue WHERE user_id=?", (ctx.uid,))
    new = [url for url in dict.fromkeys(wanted) if url not in waiting]
    ctx.con.executemany("INSERT INTO import_queue(user_id, url) VALUES(?,?)", [(ctx.uid, url) for url in new])
    _new_work.set()
    return {"added": len(new)}


@route("/api/import/batch/retry", "POST", "user")
def retry(ctx):
    """Try links again: {"ids": [...]}. With "anyway": true, one that looks like a recipe you have is added too."""
    for item_id in ctx.ids("ids", MOST):
        ctx.con.execute(
            f"UPDATE import_queue SET state='waiting', note='', tries=0, after=0, anyway=? WHERE id=? AND user_id=? AND state NOT IN {OPEN}",
            (int(ctx.data.get("anyway") is True), item_id, ctx.uid),
        )
    _new_work.set()


@route("/api/import/batch", "DELETE", "user")
def clear(ctx):
    """Clear the list. Links that are still waiting are dropped too; recipes that were added stay."""
    ctx.con.execute("DELETE FROM import_queue WHERE user_id=? AND state<>'reading'", (ctx.uid,))


# --- in the background ---------------------------------------------------------------------------


def start(stop):
    """Start the workers. `stop` is an event that ends them."""
    with db.session() as con:  # what was being read when the app stopped has to start over
        con.execute("UPDATE import_queue SET state='waiting' WHERE state='reading'")
    for _ in range(WORKERS):
        threading.Thread(target=_work, args=(stop,), daemon=True).start()


def _work(stop):
    """One worker: reads one link after another, and sleeps while there are none."""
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
    """Take the next link whose site may be asked, or None."""
    now = time.time()
    with db.session() as con:  # a look without the write lock, because this happens every second
        if not con.execute(
            "SELECT 1 FROM import_queue WHERE state='waiting' AND after<=?", (now,)
        ).fetchone():
            return None
    with _lock, db.session() as con:
        for site in [name for name, moment in _sites.items() if moment < now]:
            del _sites[site]
        con.execute("BEGIN IMMEDIATE")
        rows = con.execute(
            "SELECT * FROM import_queue WHERE state='waiting' AND after<=? ORDER BY id LIMIT 500", (now,)
        )
        for row in rows.fetchall():
            site = _site(row["url"])
            if _sites.get(site, 0) <= now:
                _sites[site] = now + 60  # nobody else asks this site meanwhile; _read() shortens it
                con.execute("UPDATE import_queue SET state='reading' WHERE id=?", (row["id"],))
                return dict(row)
    return None


def _site(url):
    """The name of the site in a link."""
    try:
        return urlsplit(url if "://" in url else "https://" + url).netloc.lower()
    except ValueError:
        return ""


def _read(item):
    """Read one link and save the recipe. Returns the columns that changed in its row."""
    try:
        with db.session() as con:
            user = con.execute("SELECT * FROM users WHERE id=? AND active=1", (item["user_id"],)).fetchone()
            if not user:
                return "failed", "This account is switched off."
            ctx = Ctx(
                None, con, dict(user), db.get_settings(con), {"url": item["url"], "one_picture": True}, {}
            )
            recipe = import_recipe(ctx)
            title = recipe["title"]
            if not recipe["ingredients"] or not recipe["steps"]:
                missing = "method was" if recipe["ingredients"] else "ingredients were"
                return "incomplete", f"No {missing} found.", title
            ctx.lock()
            # Again, now that nobody else can save: another worker may have just added the same recipe.
            same = duplicates.find(ctx, title, recipe["ingredients"], recipe["source_url"])
            if same and same["why"] == "link":
                return "duplicate", "", same["title"], same["id"]
            if same and not item["anyway"]:
                return "similar", same["title"], title, same["id"]
            return "added", "", title, write(ctx, recipe)[0]
    except Fail as e:
        delay = (
            TRY_AGAIN[item["tries"]]
            if e.extra.get("code") in WORTH_RETRYING and item["tries"] < len(TRY_AGAIN)
            else None
        )
        if delay:
            return "waiting", "Trying again soon. " + str(e), "", None, int(time.time()) + delay
        return "failed", str(e)
    except Exception:  # a bug, or a full disk. The link mustn't stay on "reading" for ever.
        log.exception("Importing %s failed", item["url"])
        return "failed", "Something went wrong on the server. The log has the details."
    finally:
        with _lock:
            _sites[_site(item["url"])] = time.time() + SAME_SITE_WAIT


def _finish(item, state, note="", title="", recipe_id=None, after=0):
    """Write down what became of a link."""
    with db.session() as con:
        con.execute(
            "UPDATE import_queue SET state=?, note=?, title=?, recipe_id=?, after=?, tries=tries+1 WHERE id=?",
            (state, note, title, recipe_id, after, item["id"]),
        )
