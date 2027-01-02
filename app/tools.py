"""Work on the whole library: read everything again, fill gaps, let AI go over it, and check that nothing is broken.

    rebuild   works out foods, tags, nutrition and the search again from the text of every recipe (see upkeep.py). The full
              one makes a backup first, and also mends the search index and small pictures
    refetch   opens the page each recipe came from once more, and fills in what is missing here
    ai        has AI fill gaps, name the groups of ingredients and write vague steps out in full
    check     looks for damage in the database and for pictures without a file
    restore   puts recipes and other things from a backup back (see backups.py)

These take minutes or hours, so each runs as a job in the background. One runs at a time, and one that was cut off by a
restart goes on where it was. No job throws anything away: a recipe is kept as it was before every change (see
upkeep.remember), and what AI suggests is only used by itself when it passes the checks and somebody asked for that.
"""

import json
import logging
import threading
import time

from . import ai, browser, care, config, db, download, importer, nutrition, substitutes, upkeep, workers
from .importing import _copy_pictures, _dish_tags, _read_link, _who
from .recipes import GAPS, get_editable, get_visible, remember, visible, write
from .vocab import FOOD_KINDS, Vocab
from .web import Ctx, Fail, route

log = logging.getLogger("ladle")

KINDS = ("rebuild", "refetch", "ai", "check")
BETWEEN_PAGES = 1.5  # seconds between two pages when refetching, so no site takes it for an attack
AT_ONCE = 200  # recipes that an update reads again before the site opens. More are done in the background
HOLD = 0.5  # seconds that a rebuild keeps others from saving, before it lets them go first
BREATHE = 0.15  # seconds that it waits for that. Who waits tries again every tenth of a second
GIVE_UP_AFTER = 5  # times in a row that AI can't be reached
SITE_NAMES = {name: standard for name, (standard, _) in nutrition.FACTS.items()}

_new_work = threading.Event()

# Recipes "r" that miss something which the page they came from may have
ON_PAGE = (
    "r.source_url<>'' AND (r.total_min IS NULL OR r.servings IS NULL OR r.steps='[]' OR r.details='{}' OR r.author='' OR r.notes='' "
    "OR NOT EXISTS(SELECT 1 FROM images i WHERE i.recipe_id=r.id) "
    "OR NOT EXISTS(SELECT 1 FROM ingredients i WHERE i.recipe_id=r.id) "
    "OR NOT EXISTS(SELECT 1 FROM nutrition n WHERE n.recipe_id=r.id AND n.source IN ('site','person')) OR r.unclear>0)"
)


# --- addresses -----------------------------------------------------------------------------------


@route("/api/tools", need="admin")
def overview(ctx):
    """What could be better in the library, as counts, and the jobs that ran last."""
    counts = {
        "recipes": "1",
        **GAPS,
        "with_source": "r.source_url<>''",
        "not_looked": f"r.looked_at='' AND {ON_PAGE}",  # what "refetch" would open now
    }
    sums = ", ".join(f"COALESCE(SUM({condition}),0) AS {name}" for name, condition in counts.items())
    out = ctx.one(f"SELECT {sums} FROM recipes r WHERE {visible(ctx, shared=False)}")
    out["suggestions"] = ctx.one(
        f"SELECT COUNT(*) AS n FROM suggestions s JOIN recipes r ON r.id=s.recipe_id WHERE {visible(ctx, shared=False)}"
    )["n"]
    out["learned"] = ctx.one("SELECT COUNT(*) AS n FROM foods WHERE needs_review=1")["n"]
    return {
        "counts": out,
        "jobs": ctx.all(
            "SELECT j.*, (SELECT COUNT(*) FROM job_problems p WHERE p.job_id=j.id) AS problems FROM jobs j "
            "ORDER BY id DESC LIMIT 8"
        ),
        "ai": ai.enabled(ctx.settings),
        "browser": browser.available(),
        "size": config.DB_PATH.stat().st_size,
    }


@route("/api/tools/browser", need="admin", slow=True)
def browser_state(ctx):
    """Whether the browser that opens difficult pages is there, and which one it is."""
    return {"set_up": browser.available(), "browser": browser.health()}


@route("/api/tools/jobs", "POST", "admin")
def job_start(ctx):
    """Start a job: {"kind"}, one of KINDS. For "refetch" and "ai" also:

    gap     only recipes that miss this, one of recipes.GAPS
    again   for "refetch": true to open the page of every recipe, also those that were read before or seem complete
    only    for "ai": "gaps" (the default) for recipes that miss something or have vague steps, or "all"
    apply   for "ai": true to use what passes the checks straight away. Otherwise everything waits for somebody to look.
    full    for "rebuild": true to make a backup first, and then also the search index and lost small pictures again
    then    for "refetch": "ai" to have AI go over the gaps that are left, once it is done
    """
    kind = ctx.data.get("kind")
    if kind not in KINDS:  # "restore" needs a file first, see backups.py
        raise Fail("Choose what to do.")
    if "ai" in (kind, ctx.data.get("then")) and not ai.enabled(ctx.settings):
        raise Fail("AI isn't set up. Turn it on in Settings first.")
    options = {
        "only": "all" if ctx.data.get("only") == "all" else "gaps",
        "apply": ctx.data.get("apply") is True,
        "again": ctx.data.get("again") is True,
        "full": ctx.data.get("full") is True and kind == "rebuild",
        "gap": ctx.data["gap"] if ctx.data.get("gap") in GAPS else "",
        "then": "ai" if ctx.data.get("then") == "ai" and kind == "refetch" else "",
    }
    return {"id": begin(ctx, kind, options)}


def begin(ctx, kind, options=None):
    """Put a job to work and return its id. Refuses while another one is running."""
    if ctx.one("SELECT 1 FROM jobs WHERE state='running'"):
        raise Fail("Something is running already. Wait until it is done, or stop it.")
    row = ctx.con.execute(
        "INSERT INTO jobs(user_id, kind, options) VALUES(?,?,?)", (ctx.uid, kind, json.dumps(options or {}))
    )
    _new_work.set()
    return row.lastrowid


@route("/api/tools/jobs/{id:int}", need="admin")
def job_read(ctx):
    """How far a job is."""
    job = ctx.one("SELECT * FROM jobs WHERE id=?", ctx.path["id"])
    if not job:
        raise Fail("That job is no longer known.", 404)
    return job


@route("/api/tools/jobs/{id:int}/problems", need="admin")
def job_problems(ctx):
    """The recipes that a job couldn't do anything for, each with the reason, by site."""
    rows = ctx.all(
        "SELECT p.recipe_id AS id, p.code, p.note, r.title, r.source_url, r.source_name FROM job_problems p "
        f"JOIN recipes r ON r.id=p.recipe_id WHERE p.job_id=? AND {visible(ctx, shared=False)} "
        "ORDER BY p.code<>'blocked', p.code, r.source_name COLLATE NOCASE, r.id",
        ctx.path["id"],
    )
    return {"problems": rows}


@route("/api/recipes/{id:int}/fill", "POST", "user", slow=True)
def fill(ctx):
    """Fill in what one recipe misses from the page it came from. With {"html"}, that page as somebody sees it is used.

    Nothing that is there is replaced. Returns whether something "changed".
    """
    recipe = get_editable(ctx, ctx.path["id"])
    if not recipe["source_url"]:
        raise Fail("This recipe has no link to a page.")
    page = ctx.data.get("html") if isinstance(ctx.data.get("html"), str) else ""
    try:
        changed = fill_from_site(ctx, recipe["id"], page)
    except download.ImportProblem as e:
        raise Fail(str(e), 422, code=e.code) from e
    ctx.con.execute("DELETE FROM job_problems WHERE recipe_id=?", (recipe["id"],))
    return {"changed": changed}


@route("/api/tools/jobs/{id:int}", "DELETE", "admin")
def job_stop(ctx):
    """Stop a job. What it did so far stays."""
    ctx.con.execute(
        "UPDATE jobs SET state='stopped', finished_at=CURRENT_TIMESTAMP WHERE id=? AND state='running'",
        (ctx.path["id"],),
    )


@route("/api/tools/suggestions", need="admin")
def suggestions(ctx):
    """What AI would change, 20 recipes at a time: ?offset=20."""
    offset = int(ctx.query.get("offset") or 0) if str(ctx.query.get("offset") or "0").isdigit() else 0
    rows = ctx.all(
        f"SELECT s.recipe_id FROM suggestions s JOIN recipes r ON r.id=s.recipe_id WHERE {visible(ctx, shared=False)} "
        "ORDER BY s.warnings<>'[]', s.recipe_id LIMIT 20 OFFSET ?",
        offset,
    )
    total = f"SELECT COUNT(*) AS n FROM suggestions s JOIN recipes r ON r.id=s.recipe_id WHERE {visible(ctx, shared=False)}"
    return {
        "total": ctx.one(total)["n"],
        "suggestions": [_with_original(ctx, row["recipe_id"]) for row in rows],
    }


@route("/api/tools/suggestions", "POST", "admin")
def suggestions_all(ctx):
    """Use every suggestion that passed the checks, {"apply": true}, or drop all of them, {"apply": false}."""
    done = 0
    for row in ctx.all(
        f"SELECT s.* FROM suggestions s JOIN recipes r ON r.id=s.recipe_id WHERE {visible(ctx, shared=False)} ORDER BY s.recipe_id"
    ):
        if ctx.data.get("apply") is True and row["warnings"] != "[]":
            continue
        if ctx.data.get("apply") is True:
            _apply(ctx, row["recipe_id"], json.loads(row["changes"]))
        ctx.con.execute("DELETE FROM suggestions WHERE recipe_id=?", (row["recipe_id"],))
        done += 1
    return {"done": done}


@route("/api/recipes/{id:int}/suggestion", need="user")
def suggestion(ctx):
    """What AI would change about one recipe, next to how it is now."""
    return _with_original(ctx, get_editable(ctx, ctx.path["id"])["id"])


@route("/api/recipes/{id:int}/suggestion", "POST", "user", slow=True)
def suggestion_make(ctx):
    """Have AI look at one recipe now. Answers with what it would change. Nothing is saved yet."""
    recipe = get_editable(ctx, ctx.path["id"])
    if not ai.enabled(ctx.settings):
        raise Fail("AI isn't set up. An admin can turn it on in Settings.")
    try:
        found = _ask_ai(ctx, recipe["id"], Vocab(ctx.con))
    except ai.AIError as e:
        raise Fail(str(e), 502) from e
    ctx.lock()
    _keep_suggestion(ctx.con, recipe["id"], *found)
    return _with_original(ctx, recipe["id"])


@route("/api/recipes/{id:int}/suggestion", "PUT", "user")
def suggestion_use(ctx):
    """Use the suggestion for a recipe: {"use": ["steps", "sections", ...]}. An empty list drops it."""
    recipe = get_editable(ctx, ctx.path["id"])
    row = ctx.one("SELECT * FROM suggestions WHERE recipe_id=?", recipe["id"])
    if not row:
        raise Fail("That suggestion is no longer there.", 404)
    use = [name for name in ctx.items("use") if isinstance(name, str)]
    changes = {name: value for name, value in json.loads(row["changes"]).items() if name in use}
    if changes:
        _apply(ctx, recipe["id"], changes)
    ctx.con.execute("DELETE FROM suggestions WHERE recipe_id=?", (recipe["id"],))


def _with_original(ctx, rid):
    """A suggestion with the parts of the recipe it is about. "changes" is empty when there is nothing to change."""
    row = ctx.one("SELECT * FROM suggestions WHERE recipe_id=?", rid)
    now = upkeep.as_data(ctx.con, rid)
    return {
        "id": rid,
        "title": now["title"],
        "changes": json.loads(row["changes"]) if row else {},
        "warnings": json.loads(row["warnings"]) if row else [],
        "now": {name: now[name] for name in ("ingredients", "steps", "notes")},
    }


# --- the worker ----------------------------------------------------------------------------------


def start(stop):
    """Start the worker. `stop` is an event that ends it."""
    threading.Thread(target=_work, args=(stop,), daemon=True).start()


def _work(stop):
    """Runs one job after another."""
    while not stop.is_set():
        try:
            with db.session() as con:
                job = con.execute("SELECT * FROM jobs WHERE state='running' ORDER BY id LIMIT 1").fetchone()
            if job:
                _run(dict(job), stop)
                continue
        except Exception:
            log.exception("The worker for long jobs failed")
        _new_work.wait(1)  # not longer: it can be told of a job just before that is saved
        _new_work.clear()


def _run(job, stop):
    """Run one job and write down how it ended."""
    ending, note = "done", ""
    with db.session() as con:  # of jobs that somebody stopped
        con.execute("DELETE FROM job_done WHERE job_id NOT IN (SELECT id FROM jobs WHERE state='running')")
    from . import backups  # here, because that module needs this one

    work = {
        "rebuild": _rebuild,
        "refetch": _refetch,
        "ai": _improve,
        "check": _check,
        "restore": backups.put_back,
    }
    try:
        note = work[job["kind"]](job, stop) or ""
    except _Stopped:
        return  # by the person, who has set the state already, or because the app is closing and it goes on later
    except Exception as e:
        log.exception("The job %s failed", job["kind"])
        ending, note = "failed", str(e) if isinstance(e, (Fail, ai.AIError)) else "The log has the details."
    with db.session() as con:
        con.execute(
            "UPDATE jobs SET state=?, note=?, finished_at=CURRENT_TIMESTAMP WHERE id=? AND state='running'",
            (ending, note, job["id"]),
        )
        options = json.loads(job["options"])
        if ending == "done" and options.get("then"):
            con.execute(
                "INSERT INTO jobs(user_id, kind, options) VALUES(?,?,?)",
                (job["user_id"], options["then"], json.dumps({**options, "then": ""})),
            )
        con.execute("DELETE FROM jobs WHERE id NOT IN (SELECT id FROM jobs ORDER BY id DESC LIMIT 50)")


class _Stopped(Exception):
    """The job was stopped by somebody, or the app is closing."""


def step(con, job, stop, **changes):
    """Write down how far a job is, and raise _Stopped if it has to end."""
    job.update(changes)
    con.execute(
        "UPDATE jobs SET position=?, total=?, done=?, changed=?, failed=? WHERE id=?",
        (*(job[name] for name in ("position", "total", "done", "changed", "failed")), job["id"]),
    )
    state = con.execute("SELECT state FROM jobs WHERE id=?", (job["id"],)).fetchone()
    con.commit()
    if stop.is_set() or not state or state[0] != "running":
        raise _Stopped


def context(con, job):
    """A Ctx for the person who started a job. It only touches recipes that person may see."""
    user = con.execute(
        "SELECT * FROM users WHERE id=? AND active=1 AND is_admin=1", (job["user_id"],)
    ).fetchone()
    if not user:
        raise Fail("The account that started this is gone.")
    return Ctx(None, con, dict(user), db.get_settings(con), {}, {})


def _each_recipe(job, stop, condition, work, many=1, pause=None):
    """Do something with each recipe that fits a condition, several at a time. After a restart it goes on with the rest.

    work:  called with (ctx, recipe id). Returns whether the recipe changed. A Fail or ImportProblem counts as failed.
    many:  how many are worked on at the same time
    pause: seconds between two recipes from one site. None if the sites aren't asked
    """
    with db.session() as con:
        ctx = context(con, job)
        rows = ctx.all(
            f"SELECT r.id, r.source_url FROM recipes r WHERE {visible(ctx, shared=False)} AND ({condition}) AND r.id>? "
            "AND r.id NOT IN (SELECT recipe_id FROM job_done WHERE job_id=?) ORDER BY r.id",
            job["position"],  # where a version before this one was, which did them in order
            job["id"],
        )
        step(con, job, stop, total=job["done"] + len(rows))
    line = workers.Line(
        ("" if pause is None else workers.site_of(row["source_url"]), row["id"]) for row in rows
    )
    count = threading.Lock()

    def go_on(over):
        """What each thread does: one recipe after another, until none is left."""
        while not over():
            try:
                found = line.take()
            except IndexError:
                return
            if not found:  # only sites that were just asked are left
                stop.wait(0.1)
                continue
            site, rid = found
            try:
                one(rid)
            finally:
                if site:
                    workers.turns.done(site, pause)

    def one(rid):
        """One recipe, and how it went."""
        changed = failed = 0
        with db.session() as con:
            ctx = context(con, job)
            problem = None
            try:
                if ctx.one("SELECT 1 FROM recipes WHERE id=?", rid):  # it may have been deleted meanwhile
                    changed = int(bool(work(ctx, rid)))
                con.commit()
            except (Fail, download.ImportProblem) as e:
                con.rollback()
                log.info("Recipe %s was left as it is: %s", rid, e)
                failed, problem = 1, e
            with count:  # after the commit: nobody may wait for this while holding the lock of the database
                if problem:
                    known = isinstance(problem, download.ImportProblem)
                    code = problem.code if known else problem.extra.get("code") or ""
                    con.execute(
                        "INSERT OR REPLACE INTO job_problems(job_id, recipe_id, code, note) "
                        "SELECT ?, id, ?, ? FROM recipes WHERE id=?",
                        (job["id"], code, str(problem)[:300], rid),
                    )
                con.execute("INSERT OR IGNORE INTO job_done(job_id, recipe_id) VALUES(?,?)", (job["id"], rid))
                step(
                    con,
                    job,
                    stop,
                    done=job["done"] + 1,
                    changed=job["changed"] + changed,
                    failed=job["failed"] + failed,
                )

    workers.share(go_on, max(1, min(many, len(rows))), stop)
    if stop.is_set():
        raise _Stopped
    with db.session() as con:
        con.execute("DELETE FROM job_done WHERE job_id=?", (job["id"],))


# --- the jobs ------------------------------------------------------------------------------------


def _phase(job, text):
    """Say what a job is doing besides going over the recipes. The page shows it while the job runs."""
    with db.session() as con:
        con.execute("UPDATE jobs SET note=? WHERE id=? AND state='running'", (text, job["id"]))


def _rebuild(job, stop):
    """Work everything out again that is worked out: read every recipe from its text, a second of work at a time so that
    others can save in between.

    With the option "full" also what is only needed when something is wrong: first a backup to go back to, and afterwards the
    search index from nothing, small pictures that are lost, and a look for damage.
    """
    from . import manage  # here, because that module needs this one

    options, parts = json.loads(job["options"]), []
    full = options.get("full")
    if full and not job["position"] and config.KEEP_BACKUPS > 0:
        _phase(job, "Making a backup to go back to")
        if config.has_room(3 * config.DB_PATH.stat().st_size):
            manage.make_backup(config.BACKUP_DIR / manage.BEFORE_REBUILD, pictures=False)
        else:
            parts.append("There was no room for a backup")
    with db.session() as con:
        substitutes.name_main_foods(con)
        ids = [
            row["id"]
            for row in con.execute("SELECT id FROM recipes WHERE id>? ORDER BY id", (job["position"],))
        ]
        step(con, job, stop, total=job["done"] + len(ids))
    _phase(job, "")
    known: dict = {}
    with db.session() as con:  # learned foods that were found again, also by the part before a restart
        found = con.execute("SELECT DISTINCT food_id FROM ingredients WHERE recipe_id<=?", (job["position"],))
        again = {row[0] for row in found} - {None}
    place, size = 0, 50
    while part := ids[place : place + size]:
        started = time.monotonic()
        with db.session() as con:
            con.execute("BEGIN IMMEDIATE")
            there = [
                row[0]
                for row in con.execute(
                    f"SELECT id FROM recipes WHERE id IN ({','.join(map(str, part))}) ORDER BY id"
                )
            ]
            changed, failed = upkeep.reread_many(con, there, known, again)
            con.executemany(
                "INSERT OR REPLACE INTO job_problems(job_id, recipe_id, note) VALUES(?,?,?)",
                [
                    (job["id"], rid, "It couldn't be read again, and is as it was. The log says why.")
                    for rid in failed
                ],
            )
            step(
                con,
                job,
                stop,
                position=part[-1],
                done=job["done"] + len(part),
                changed=job["changed"] + changed,
                failed=job["failed"] + len(failed),
            )
        place += len(part)
        stop.wait(
            BREATHE
        )  # SQLite doesn't keep a queue: without this, somebody who saves may wait until the end
        size = min(400, max(10, round(size * HOLD / max(0.01, time.monotonic() - started))))
    if full:
        _phase(job, "Making the search index")
        with db.session() as con:
            con.execute("BEGIN IMMEDIATE")
            upkeep.search_again(con)
    with db.session() as con:
        upkeep.finish(con)
    if not full:
        return ""
    _phase(job, "Looking for lost pictures and damage")
    with db.session() as con:
        mended, loose = care.mend_pictures(con), care.mend_links(con)
    try:
        manage.nightly_backup(look=True)  # if there is none from today, or the next lines would complain
    except Exception:
        log.exception("There is no nightly backup")
    care.daily(now=True)
    with db.session() as con:
        problems = care.problems(con)
    parts.insert(0, f"{job['done']:,} recipes worked out again, {job['changed']:,} changed")
    parts += [f"{job['failed']:,} couldn't be read"] if job["failed"] else []
    parts += [f"{mended:,} small pictures made again"] if mended else []
    parts += [f"{loose:,} loose ends of things that are gone were cleared"] if loose else []
    parts += problems or ["No damage found"]
    return ". ".join(part.rstrip(".") for part in parts) + "."


def after_update(con):
    """See to it that every recipe is read again once, when this version reads them differently. Called when the app starts.

    With many recipes that is done by a job in the background, so that the site is there meanwhile. One that an update cut
    off begins from the start.
    """
    if not upkeep.is_due(con):
        return
    if con.execute("SELECT COUNT(*) FROM recipes").fetchone()[0] <= AT_ONCE:
        upkeep.rebuild(con)
        return
    now = json.dumps({"version": upkeep.VERSION})
    if con.execute(
        "SELECT 1 FROM jobs WHERE state='running' AND kind='rebuild' AND json_extract(options, '$.version')=?",
        (upkeep.VERSION,),
    ).fetchone():
        return
    con.execute(
        "UPDATE jobs SET state='stopped', note='An update began it again', finished_at=CURRENT_TIMESTAMP "
        "WHERE state='running' AND kind='rebuild'"
    )
    con.execute("INSERT INTO jobs(kind, options) VALUES('rebuild', ?)", (now,))


def _check(job, stop):
    """Look for damage: in the database file, in the links between its tables, and pictures without a file."""
    with db.session() as con:
        problems, lost = care.check_database(con), care.lost_pictures(con)
        con.execute("INSERT INTO recipe_fts(recipe_fts) VALUES('optimize')")
        pictures = con.execute("SELECT COUNT(*) FROM images").fetchone()[0]
        recipes = con.execute("SELECT COUNT(*) FROM recipes").fetchone()[0]
        step(con, job, stop, total=recipes, done=recipes, failed=len(problems) + len(lost))
    if lost:
        problems.append(f"{len(lost)} of {pictures} pictures have lost their file")
    if problems:
        return "Found: " + "; ".join(problems[:10])
    return f"No damage found. {recipes} recipes and {pictures} pictures were checked."


def _refetch(job, stop):
    """Fill gaps from the pages the recipes came from. A page that was read before is left alone, unless somebody asks.

    Then every page is opened, also of a recipe that seems to miss nothing: an older version may have got half of its list.
    """
    options = json.loads(job["options"])
    wanted = ["r.source_url<>''" if options.get("again") else ON_PAGE]
    wanted += [GAPS[options["gap"]]] if options.get("gap") else []
    if not options.get("again"):
        wanted.append("r.looked_at=''")
    _each_recipe(job, stop, " AND ".join(wanted), fill_from_site, workers.pages(), BETWEEN_PAGES)


def fill_from_site(ctx, rid, page=""):
    """Open the page a recipe came from, and take over what is missing here. page: its HTML, if somebody has it already

    Nothing that is there is replaced, with one exception: a list of which every word is on the page too, where the page
    says more, such as the amounts. Somebody's own changes aren't on the page, so those always stay. A list that somebody
    changed here is never replaced, because they may have taken something out.
    """
    data = upkeep.as_data(ctx.con, rid)
    if page:
        found = importer.read_html(page, data["source_url"])
    else:
        found = _read_link(data["source_url"], importer.read_html, _who(ctx))
    new = dict(data)
    for name in (
        "description",
        "servings",
        "yield_text",
        "prep_min",
        "cook_min",
        "total_min",
        "author",
        "published",
        "notes",
    ):
        new[name] = data[name] or found.get(name)
    edits = [
        json.loads(row["data"])
        for row in ctx.all(
            "SELECT data FROM revisions WHERE recipe_id=? AND why IN ('Edited', 'Went back to an earlier version')",
            rid,
        )
    ]
    for name in ("ingredients", "steps"):
        new[name] = data[name] or found[name]
        if any(before.get(name) != data[name] for before in edits):
            continue
        mine, theirs = (importer.words_in(rows) for rows in (new[name], found[name]))
        if theirs.total() > 1.15 * mine.total() + 3 and not mine - theirs:
            new[name] = found[name]
    # Headings such as "Sauce", if the list is otherwise the same
    same_length = len(data["ingredients"]) == len(found["ingredients"])
    if same_length and not any(item["section"] for item in data["ingredients"]):
        new["ingredients"] = [
            {**item, "section": other["section"]}
            for item, other in zip(data["ingredients"], found["ingredients"], strict=True)
        ]
    new["nutrition"] = data["nutrition"] or found["nutrition"]
    new["details"] = {**found["details"], **data["details"]}
    if not data["tags"]:
        new["tags"] = _dish_tags(Vocab(ctx.con), found["keywords"])
    if not ctx.one("SELECT 1 FROM images WHERE recipe_id=?", rid) and found["images"]:
        new["images"] = _copy_pictures(ctx, found["images"], data["source_url"], 1)
    ctx.lock()
    if upkeep.as_data(ctx.con, rid) != data:
        raise Fail("Somebody changed this recipe just now, so it was left as it is.", 409)
    ctx.con.execute("UPDATE recipes SET looked_at=CURRENT_TIMESTAMP WHERE id=?", (rid,))
    if new == data:
        return False
    remember(ctx, rid, "Filled in from the original page")
    write(ctx, new, rid)
    return True


def _improve(job, stop):
    """Let AI go over the recipes."""
    options = json.loads(job["options"])
    gaps = GAPS.get(options.get("gap") or "") or (
        "r.unclear>0 OR r.description='' OR r.servings IS NULL OR r.total_min IS NULL "
        "OR NOT EXISTS(SELECT 1 FROM nutrition n WHERE n.recipe_id=r.id AND n.source<>'')"
    )
    unanswered = 0

    def work(ctx, rid):
        """One recipe. Stops the whole job when AI seems to be gone, rather than failing thousands of times."""
        nonlocal unanswered
        if not ai.enabled(ctx.settings):
            raise ai.AIError("AI was switched off.")
        try:
            for again in (True, True, True, False):
                try:
                    changes, warnings = _ask_ai(ctx, rid, Vocab(ctx.con))
                    break
                except ai.AIError as e:  # too much at once: wait as long as the service asks for
                    if not (again and e.wait) or stop.wait(e.wait):
                        raise
            unanswered = 0
        except ai.AIError as e:
            unanswered += 1
            if unanswered >= GIVE_UP_AFTER:
                raise
            raise Fail(str(e)) from e
        ctx.lock()
        if options.get("apply") and not warnings and changes:
            _apply(ctx, rid, changes)
            ctx.con.execute("DELETE FROM suggestions WHERE recipe_id=?", (rid,))
        else:
            _keep_suggestion(ctx.con, rid, changes, warnings)
        return bool(changes)

    with db.session() as con:
        many = ai.at_once(db.get_settings(con))
    _each_recipe(job, stop, "1" if options.get("only") == "all" else gaps, work, many)


# --- what AI suggests ----------------------------------------------------------------------------


def _ask_ai(ctx, rid, vocab):
    """Ask AI about one recipe. Returns (changes, warnings), with only what is really different."""
    data = upkeep.as_data(ctx.con, rid)
    names = [tag["name"] for tag in vocab.tags.values() if tag["kind"] not in (*FOOD_KINDS, "diet")]
    asked = ("title", "ingredients", "steps", "notes", "servings", "prep_min", "cook_min", "total_min")
    found = ai.improve(ctx.settings, {name: data[name] for name in asked}, names)
    changes: dict = {}
    warnings = [f"The AI noticed: {problem}" for problem in found["problems"][:10]]
    if found["steps"] and found["steps"] != data["steps"]:
        old, new = (" ".join(step["text"] for step in steps) for steps in (data["steps"], found["steps"]))
        warnings += ai.check_steps(old, new, data, vocab) if data["steps"] else []
        changes["steps"] = found["steps"]
    if (
        found["sections"]
        and any(found["sections"])
        and not any(item["section"] for item in data["ingredients"])
    ):
        changes["sections"] = found["sections"]
    for name in ("description", "servings"):
        if not data[name] and found[name]:
            changes[name] = found[name]
    if not (data["prep_min"] or data["cook_min"] or data["total_min"]):
        for name in ("prep_min", "cook_min"):
            if found[name]:
                changes[name] = found[name]
    # An estimate from the ingredients goes before one from AI, which can't add up as well.
    known = nutrition.read(ctx.con, rid)
    if len(found["nutrition"]) >= 4 and not (known and known["source"]):
        changes["nutrition"] = found["nutrition"]
    have = {
        row["name"]
        for row in ctx.all(
            "SELECT t.name FROM recipe_tags rt JOIN tags t ON t.id=rt.tag_id WHERE recipe_id=?", rid
        )
    }
    tags = [name for name in found["tags"] if name in names and name not in have]
    if tags:
        changes["tags"] = tags
    return changes, warnings


def _keep_suggestion(con, rid, changes, warnings):
    """Keep a suggestion until somebody has looked at it. Without any change there is nothing to keep but warnings."""
    con.execute("DELETE FROM suggestions WHERE recipe_id=?", (rid,))
    if changes or warnings:
        con.execute(
            "INSERT INTO suggestions(recipe_id, changes, warnings) VALUES(?,?,?)",
            (rid, json.dumps(changes), json.dumps(warnings)),
        )


def _apply(ctx, rid, changes):
    """Change a recipe the way AI suggested. How it was is kept."""
    get_visible(ctx, rid)
    data = upkeep.as_data(ctx.con, rid)
    remember(ctx, rid, "Improved with AI")
    for name in ("steps", "description", "servings", "prep_min", "cook_min"):
        if name in changes:
            data[name] = changes[name]
    if len(changes.get("sections", ())) == len(data["ingredients"]):
        data["ingredients"] = [
            {**item, "section": section}
            for item, section in zip(data["ingredients"], changes["sections"], strict=True)
        ]
    if "nutrition" in changes:
        data["nutrition"] = {SITE_NAMES[name]: str(value) for name, value in changes["nutrition"].items()} | {
            "by": "ai"
        }
    data["tags"] = data["tags"] + changes.get("tags", [])
    write(ctx, data, rid)
