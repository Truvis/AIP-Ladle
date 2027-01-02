"""Backups of everything or of a part, and putting a part back while the site is running.

There are two kinds of file, both a zip:

    everything   the database as it is, with or without the pictures. manage.make_backup() writes it, each night too. All of
                 it is put back with "python -m app.restore", while the app is stopped.
    a part       "part.json" with the areas that were chosen, and the pictures of its recipes. The recipes can be any that the
                 filters of the recipe list find.

put_back() takes chosen areas out of either kind, as a job in the background (see tools.py). It adds what is gone, and
leaves what is there alone unless somebody asks to replace it.

Like everything else in the app, a part only holds what the admin who makes it can see: private recipes of other people, and
the calendars of households they aren't in, are only in a backup of everything.
"""

import json
import re
import sqlite3
import tempfile
import zipfile
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path

from starlette.background import BackgroundTask
from starlette.responses import FileResponse

from . import (
    VERSION,
    collecting,
    config,
    db,
    households,
    images,
    mail,
    manage,
    nutrition,
    substitutes,
    tables,
    tools,
    upkeep,
)
from .importer import same_page
from .recipes import SEEN_BY, filtered, remember, visible, write
from .vocab import Vocab, key
from .web import Ctx, Fail, route

FORMAT = 1  # of part.json. Goes up when an older Ladle couldn't read it any more
AREAS = ("recipes", "collections", "kitchen", "names", "settings")
NIGHTLY = re.compile(r"ladle-\d{4}-\d\d-\d\d\.zip")
PICTURE = re.compile(r"[\w-]{6,40}")
MOST_JSON = 500_000_000  # bytes of part.json, against a small zip that unpacks to a huge file
FACTS = ("cup", "each", *nutrition.IN_TABLE, "origin")
PANTRY = ("qty", "unit", "pack_qty", "pack_unit", "serving_qty", "serving_unit", "expires", "note")


# --- collecting ----------------------------------------------------------------------------------
#
# Each of these reads one area with the rights of ctx, whose database can also be the one inside a backup.


def _recipes(ctx, condition="1", values=()):
    """The recipes that fit a condition, each with everything that is needed to make it again."""
    rows = ctx.all(
        f"SELECT r.id, u.username AS owner, {SEEN_BY} AS visibility, r.household_id, h.name AS household, r.created_at, "
        "r.updated_at, r.looked_at, r.nutrition_site FROM recipes r JOIN users u ON u.id=r.owner_id "
        f"LEFT JOIN households h ON h.id=r.household_id WHERE {visible(ctx)} AND {condition} ORDER BY r.id",
        *values,
    )
    mine = {one["id"] for one in households.of_person(ctx.con, ctx.uid)}
    for row in rows:
        rid = row["id"]
        if row["household_id"] not in mine:  # the names of other households are nobody's business
            row["household_id"] = row["household"] = None
        row["data"] = upkeep.as_data(ctx.con, rid)
        row["images"] = [
            one["id"] for one in ctx.all("SELECT id FROM images WHERE recipe_id=? ORDER BY pos", rid)
        ]
        row["reviews"] = ctx.all(
            "SELECT u.username AS by, v.rating, v.comment, v.updated_at FROM reviews v JOIN users u ON u.id=v.user_id "
            "WHERE v.recipe_id=?",
            rid,
        )
        row["favorite"] = bool(
            ctx.one("SELECT 1 FROM favorites WHERE recipe_id=? AND user_id=?", rid, ctx.uid)
        )
    return rows


def _which(ctx, rid):
    """What a recipe can be found by again, on this site or another one: {"title", "created_at", "source_key"}, or None."""
    return ctx.one(
        f"SELECT r.title, r.created_at, r.source_key FROM recipes r WHERE r.id=? AND {visible(ctx)}", rid
    )


def _collections(ctx):
    """The collections this person can open, with their recipes."""
    found = ctx.all(
        "SELECT c.id, c.name, c.description, c.visibility, u.username AS owner FROM collections c "
        f"JOIN users u ON u.id=c.owner_id WHERE {collecting.opens(ctx)} ORDER BY c.id"
    )
    for one in found:
        ids = ctx.all("SELECT recipe_id AS id FROM collection_recipes WHERE collection_id=?", one.pop("id"))
        one["recipes"] = [which for row in ids if (which := _which(ctx, row["id"]))]
    return found


def _kitchen(ctx):
    """The calendar, shopping lists and pantry of the households this person is in."""
    out = []
    for home in households.of_person(ctx.con, ctx.uid):
        plan = ctx.all(
            "SELECT p.day, p.meal, p.recipe_id, p.title, p.note, p.servings, p.made, u.username AS by FROM plan p "
            "LEFT JOIN users u ON u.id=p.user_id WHERE p.household_id=? ORDER BY p.id",
            home["id"],
        )
        # Ids mean nothing on another site, so a recipe is written down by its title and address
        for entry in plan:
            entry["recipe"] = _which(ctx, entry.pop("recipe_id"))
        lists = ctx.all(
            "SELECT l.id, l.name, l.private, l.created_at, u.username AS owner FROM lists l "
            "LEFT JOIN users u ON u.id=l.owner_id WHERE l.household_id=? AND (l.private=0 OR l.owner_id=?) ORDER BY l.id",
            home["id"],
            ctx.uid,
        )
        for one in lists:
            one["items"] = ctx.all(
                "SELECT i.name, f.name AS food, i.aisle, i.amounts, i.sources, i.checked FROM list_items i "
                "LEFT JOIN foods f ON f.id=i.food_id WHERE i.list_id=? ORDER BY i.id",
                one.pop("id"),
            )
        columns = ", ".join(f"p.{name}" for name in PANTRY)
        pantry = ctx.all(
            f"SELECT f.name AS food, {columns} FROM pantry p JOIN foods f ON f.id=p.food_id WHERE p.household_id=?",
            home["id"],
        )
        out.append({"id": home["id"], "name": home["name"], "plan": plan, "lists": lists, "pantry": pantry})
    return out


def _names(ctx):
    """The dictionary, and what was changed about nutrition and substitutes."""
    facts = ", ".join(f"x.{name}" for name in FACTS)
    return {
        "tags": ctx.all("SELECT name, kind, needs_review FROM tags ORDER BY id"),
        "foods": ctx.all(
            "SELECT f.name, f.aisle, t.name AS tag, f.needs_review FROM foods f LEFT JOIN tags t ON t.id=f.tag_id ORDER BY f.id"
        ),
        "aliases": ctx.all(
            "SELECT a.scope, a.label, f.name AS food, t.name AS tag FROM aliases a LEFT JOIN foods f ON f.id=a.food_id "
            "LEFT JOIN tags t ON t.id=a.tag_id"
        ),
        "facts": ctx.all(
            f"SELECT f.name AS food, x.source, {facts} FROM food_facts x JOIN foods f ON f.id=x.food_id"
        ),
        "kinds": ctx.all(
            f"SELECT f.name AS food, x.words, {facts} FROM kind_facts x JOIN foods f ON f.id=x.food_id"
        ),
        "substitutes": ctx.all(
            "SELECT f.name AS food, x.words, x.amount, x.instead, x.note, x.pos, x.seed, x.state FROM substitutes x "
            "JOIN foods f ON f.id=x.food_id WHERE x.state<>'' OR x.seed=''"
        ),
        "table": ctx.one("SELECT value FROM settings WHERE key='nutrition_table'"),
    }


def _settings(ctx):
    """What was changed under Settings, without the key and passwords."""
    rows = ctx.all("SELECT key, value FROM settings")
    return {
        row["key"]: json.loads(row["value"])
        for row in rows
        if row["key"] in db.DEFAULTS and row["key"] not in db.SECRETS
    }


COLLECT = {"collections": _collections, "kitchen": _kitchen, "names": _names, "settings": _settings}


def _collect(ctx, areas, condition="1", values=()):
    """The areas that were asked for, as they are kept in part.json."""
    out = {name: COLLECT[name](ctx) for name in areas if name in COLLECT}
    if "recipes" in areas:
        out["recipes"] = _recipes(ctx, condition, values)
        used = {name for one in out["recipes"] for name in one["data"]["tags"]}
        out["tag_kinds"] = {
            row["name"]: row["kind"] for row in ctx.all("SELECT name, kind FROM tags") if row["name"] in used
        }
    return out


# --- making one ----------------------------------------------------------------------------------


def _areas(ctx):
    """The areas in ?areas=recipes,names, or all of them."""
    asked = [name for name in (ctx.query.get("areas") or ",".join(AREAS)).split(",") if name in AREAS]
    if not asked:
        raise Fail("Choose what goes in the backup.")
    return asked


@route("/api/backup/count", need="admin")
def count(ctx):
    """What a backup of a part would hold: how many "recipes" fit the filters (those of /api/recipes), of how many in
    "all", how much their pictures take in "picture_bytes", and how many private ones of others are "hidden".
    """
    where = filtered(ctx, Vocab(ctx.con))[0]
    fits = f"SELECT r.id FROM recipes r WHERE {where.sql}"
    pictures = [
        row["id"] for row in ctx.all(f"SELECT id FROM images WHERE recipe_id IN ({fits})", *where.values)
    ]
    files = [images.path(one, size) for one in pictures for size in images.SIZES]
    number = lambda sql, *values: ctx.one(sql, *values)["n"]
    return {
        "recipes": number(f"SELECT COUNT(*) AS n FROM ({fits})", *where.values),
        "all": number(f"SELECT COUNT(*) AS n FROM recipes r WHERE {visible(ctx)}"),
        "hidden": number(f"SELECT COUNT(*) AS n FROM recipes r WHERE NOT {visible(ctx)}"),
        "pictures": len(pictures),
        "picture_bytes": sum(file.stat().st_size for file in files if file.exists()),
        "collections": len(_collections(ctx)),
    }


@route("/api/backup/part", need="admin")
def part(ctx):
    """Download a backup of a part: ?areas=recipes,collections,kitchen,names,settings and ?pictures=0 to leave those out.

    Everything else after "?" is a filter for the recipes, as for /api/recipes: ?areas=recipes&tag=dinner&household=3.
    """
    areas, with_pictures = _areas(ctx), ctx.query.get("pictures") != "0"
    where = filtered(ctx, Vocab(ctx.con))[0]
    found = _collect(ctx, areas, where.sql, where.values)
    if areas == ["recipes"] and not found["recipes"]:
        raise Fail("No recipe fits those filters.")
    about = {
        "ladle": FORMAT,
        "version": VERSION,
        "made": datetime.now().isoformat(timespec="seconds"),
        "pictures": with_pictures,
        "filters": {name: ctx.query.getlist(name) for name in ctx.query if name not in ("areas", "pictures")},
    }
    now = datetime.now()
    file = config.DATA_DIR / f"download-{now:%Y%m%d%H%M%S%f}.zip"
    with zipfile.ZipFile(file, "w") as archive:
        archive.writestr(
            "part.json", json.dumps({**about, "areas": found}, ensure_ascii=False), zipfile.ZIP_DEFLATED
        )
        for one in found.get("recipes", ()) if with_pictures else ():
            for name in one["images"]:
                manage.add_picture(archive, name)
    name = f"ladle-{areas[0] if len(areas) == 1 else 'part'}-{now:%Y-%m-%d}.zip"
    return FileResponse(file, filename=name, background=BackgroundTask(file.unlink, missing_ok=True))


def _before_rebuild():
    """The backup that the last full rebuild made first, or None."""
    file = config.BACKUP_DIR / manage.BEFORE_REBUILD
    if not file.exists():
        return None
    about = file.stat()
    return {
        "name": file.name,
        "day": datetime.fromtimestamp(about.st_mtime).date().isoformat(),
        "size": about.st_size,
    }


@route("/api/backups", need="admin")
def nightly(ctx):
    """The backups of everything that are made each night, newest first, and how many are kept. "before_rebuild" is the one that
    the last full rebuild made first, or null."""
    files = sorted(config.BACKUP_DIR.glob("ladle-*.zip"), reverse=True)
    return {
        "keep": config.KEEP_BACKUPS,
        "pictures": ctx.settings["backup_pictures"],
        "backups": [
            {"name": file.name, "day": file.name[6:16], "size": file.stat().st_size}
            for file in files
            if NIGHTLY.fullmatch(file.name)
        ],
        "before_rebuild": _before_rebuild(),
    }


@route("/api/backups/{name}", need="admin")
def nightly_get(ctx):
    """Download one of the nightly backups."""
    name = ctx.path["name"]
    if (
        not (NIGHTLY.fullmatch(name) or name == manage.BEFORE_REBUILD)
        or not (config.BACKUP_DIR / name).exists()
    ):
        raise Fail("That backup is no longer kept.", 404)
    return FileResponse(config.BACKUP_DIR / name, filename=name)


# --- looking into one ----------------------------------------------------------------------------


@contextmanager
def _opened(path, ctx):
    """Open a backup of either kind. Gives (what part.json says, a function that returns the chosen areas)."""
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as e:
        raise Fail("That file isn't a backup, or it is damaged.") from e
    with archive:
        names = set(archive.namelist())
        # A backup of a part has everything in one file. One of the whole site has the database itself.
        if "part.json" in names:
            if archive.getinfo("part.json").file_size > MOST_JSON:
                raise Fail("That backup is too large to read.")
            try:
                about = json.loads(archive.read("part.json"))
                areas = about["areas"]
                newer = int(about["ladle"]) > FORMAT
            except (ValueError, KeyError, TypeError, zipfile.BadZipFile) as e:
                raise Fail("That backup is damaged.") from e
            if newer or not isinstance(areas, dict):
                raise Fail("That backup was made by a newer Ladle. Update this one first.")
            yield about, lambda wanted: areas
        elif "ladle.db" in names:
            with (
                tempfile.TemporaryDirectory(dir=config.DATA_DIR) as folder,
                _database(archive, folder, ctx) as inside,
            ):
                pictures = any(name.startswith("images/") for name in names)
                about = {"version": "", "made": "", "pictures": pictures, "everything": True}
                yield about, lambda wanted: _collect(inside, wanted)
        else:
            raise Fail("That isn't a backup of Ladle.")


@contextmanager
def _database(archive, folder, ctx):
    """The database in a backup of everything, as a Ctx with the rights that this person had there."""
    archive.extract("ladle.db", folder)
    with closing(sqlite3.connect(Path(folder) / "ladle.db")) as con:
        con.row_factory = sqlite3.Row
        con.execute(
            "PRAGMA trusted_schema=OFF"
        )  # the file could have been tampered with, so none of its code is trusted
        try:
            db.upgrade(con)
            user = con.execute(
                "SELECT * FROM users WHERE username=? AND is_admin=1", (ctx.user["username"],)
            ).fetchone()
        except sqlite3.DatabaseError as e:
            raise Fail("The database in that backup is damaged.") from e
        nobody = {"id": 0, "household_id": 0, "is_admin": 1}  # sees what every member could see
        yield Ctx(None, con, dict(user) if user else nobody, db.get_settings(con), {}, {})


def _place(ctx):
    """Where the backup that this person is putting back waits."""
    return config.DATA_DIR / f"restore-{ctx.uid}.zip"


@route("/api/backup/read", "POST", "admin", slow=True, to_disk=True)
def read(ctx):
    """Send a backup, the file itself as the body, to see what is in it. Nothing changes yet.

    Returns when it was "made", by which "version", whether it has "pictures", and the count of each of its "areas".
    """
    if ctx.one("SELECT 1 FROM jobs WHERE state='running' AND kind='restore'"):
        raise Fail("A backup is being restored already. Wait until that is done.")
    place = _place(ctx)
    ctx.files["file"][0][1].replace(place)
    try:
        with _opened(place, ctx) as (about, areas_of):
            found = areas_of(AREAS)
            counts = {
                name: len(found[name]) if name != "names" else len(found[name]["foods"])
                for name in AREAS
                if found.get(name)
            }
    except (Fail, KeyError, TypeError, AttributeError) as e:
        place.unlink(missing_ok=True)
        raise e if isinstance(e, Fail) else Fail("That backup is damaged.") from e
    said = {name: about.get(name) for name in ("version", "made", "pictures", "everything", "filters")}
    return {**said, "areas": counts}


@route("/api/backup/restore", "POST", "admin")
def restore(ctx):
    """Put back what was sent to /api/backup/read: {"areas": [...], "replace": false}. Returns the "id" of the job.

    What is gone is added. What is there stays as it is, or with "replace" becomes what it was in the backup. A recipe that
    is replaced keeps its present form under "Earlier versions".
    """
    areas = [name for name in AREAS if name in ctx.items("areas")]
    if not areas:
        raise Fail("Choose what to restore.")
    if not _place(ctx).exists():
        raise Fail("Send the backup again.", 404)
    options = {"file": _place(ctx).name, "areas": areas, "replace": ctx.data.get("replace") is True}
    return {"id": tools.begin(ctx, "restore", options)}


# --- putting it back -----------------------------------------------------------------------------


def put_back(job, stop):
    """The job: one area after another, and the recipes one by one so that others can go on working in between."""
    options = json.loads(job["options"])
    path, areas, replace = config.DATA_DIR / options["file"], options["areas"], options["replace"]
    if not path.exists():
        raise Fail("The backup is no longer here. Send it again.")
    with db.session() as con:
        asking = tools.context(con, job)
    with zipfile.ZipFile(path) as archive, _opened(path, asking) as (_, areas_of):
        found = areas_of(areas)
        recipes = found.get("recipes") or [] if "recipes" in areas else []
        with db.session() as con:
            ctx = tools.context(con, job)
            ctx.lock()
            if "settings" in areas:
                _put_settings(ctx, found.get("settings") or {})
            if "names" in areas:
                _put_names(ctx, found.get("names") or {})
            for name, kind in (found.get("tag_kinds") or {}).items():
                con.execute(
                    "INSERT OR IGNORE INTO tags(name, kind) VALUES(?,?)",
                    (str(name)[:50], kind if kind in manage.TAG_KINDS else "other"),
                )
            tools.step(con, job, stop, total=len(recipes))
        for place, one in enumerate(recipes[job["position"] :], job["position"] + 1):
            changed = failed = 0
            with db.session() as con:
                ctx = tools.context(con, job)
                ctx.lock()
                try:
                    changed = int(_put_recipe(ctx, archive, one, replace))
                except (Fail, KeyError, TypeError, ValueError, AttributeError) as e:
                    con.rollback()
                    tools.log.info("A recipe of a backup was left out: %s", e)
                    failed = 1
                tools.step(
                    con,
                    job,
                    stop,
                    position=place,
                    done=place,
                    changed=job["changed"] + changed,
                    failed=job["failed"] + failed,
                )
        with db.session() as con:
            ctx = tools.context(con, job)
            ctx.lock()
            if "collections" in areas:
                _put_collections(ctx, found.get("collections") or [])
            if "kitchen" in areas:
                _put_kitchen(ctx, found.get("kitchen") or [], replace)
            if "names" in areas:  # the recipes that were here already have to follow the names
                options["then"] = "rebuild"
                job["options"] = json.dumps(options)
                con.execute("UPDATE jobs SET options=? WHERE id=?", (job["options"], job["id"]))
    path.unlink(missing_ok=True)
    others = [name for name in areas if name != "recipes"]
    parts = []
    if "recipes" in areas:
        there = job["done"] - job["changed"] - job["failed"]
        parts = [
            f"{job['changed']} of {len(recipes)} recipes restored",
            f"{there} were here already" if there else "",
        ]
        parts.append(f"{job['failed']} couldn't be read" if job["failed"] else "")
    if others:
        words = {"kitchen": "calendar, lists and pantry", "names": "standard names"}
        parts.append(
            "also " * bool(parts) + ", ".join(words.get(name, name) for name in others) + " restored"
        )
    text = ", ".join(filter(None, parts)) + "."
    return text[0].upper() + text[1:]


def _find(ctx, which):
    """The id of a recipe that is on this site, by what _which() says about it, or None."""
    if not which:
        return None
    for condition, values in (
        ("r.created_at=? AND r.title=?", (which.get("created_at"), which.get("title"))),
        ("r.source_key<>'' AND r.source_key=?", (which.get("source_key"),)),
        ("r.source_key='' AND r.title=?", (which.get("title"),)),
    ):
        row = ctx.one(f"SELECT r.id FROM recipes r WHERE {condition} AND {visible(ctx)}", *values)
        if row:
            return row["id"]
    return None


def _user(ctx, name):
    """The id of the person with this user name, or None."""
    row = ctx.one("SELECT id FROM users WHERE username=?", str(name or ""))
    return row["id"] if row else None


def _home(ctx, number, name):
    """The id of a household from a backup, by its number and name, or by its name if only one has that. Or None."""
    rows = ctx.all("SELECT id FROM households WHERE name=?", str(name or ""))
    if number in [row["id"] for row in rows]:
        return number
    return rows[0]["id"] if len(rows) == 1 else None


def _put_recipe(ctx, archive, one, replace):
    """Make a recipe of a backup again. Returns whether anything changed, which isn't so when it is here already."""
    said = one["data"]
    link = same_page(said.get("source_url") or "")
    there = _find(ctx, {"title": said["title"], "created_at": one.get("created_at"), "source_key": link})
    if there and not replace:
        return False
    recipe = {name: value for name, value in said.items() if name not in ("visibility", "household_id")}
    if there:
        remember(ctx, there, "Restore from a backup")
    rid, _ = write(ctx, recipe, there)
    pictures = _put_pictures(ctx, archive, one.get("images") or [])
    if pictures:
        for old in ctx.all("SELECT id FROM images WHERE recipe_id=?", rid):
            ctx.con.execute("DELETE FROM images WHERE id=?", (old["id"],))
            images.delete(old["id"])
        for place, picture in enumerate(pictures):
            ctx.con.execute(
                "INSERT INTO images(id, recipe_id, owner_id, pos) VALUES(?,?,?,?)",
                (picture, rid, ctx.uid, place),
            )
    if there:
        return True
    owner, seen_by = _user(ctx, one.get("owner")) or ctx.uid, one.get("visibility")
    home = _home(ctx, one.get("household_id"), one.get("household")) if one.get("household") else None
    lost = bool(one.get("images")) and not pictures  # then its page can be opened again to get them
    ctx.con.execute(
        "UPDATE recipes SET owner_id=?, visibility=?, household_id=?, household_only=?, created_at=?, updated_at=?, "
        "looked_at=?, nutrition_site=? WHERE id=?",
        (
            owner,
            seen_by if seen_by in ("public", "members") else "private",
            home,
            int(seen_by == "household" and home is not None),
            str(one["created_at"]),
            str(one["updated_at"]),
            "" if lost else str(one.get("looked_at") or ""),
            str(one.get("nutrition_site") or ""),
            rid,
        ),
    )
    for review in one.get("reviews") or []:
        by = _user(ctx, review["by"])
        if by:
            ctx.con.execute(
                "INSERT OR IGNORE INTO reviews(user_id, recipe_id, rating, comment, updated_at) VALUES(?,?,?,?,?)",
                (by, rid, review["rating"], str(review["comment"])[:3000], str(review["updated_at"])),
            )
    if one.get("favorite"):
        ctx.con.execute("INSERT OR IGNORE INTO favorites(user_id, recipe_id) VALUES(?,?)", (ctx.uid, rid))
    return True


def _put_pictures(ctx, archive, names):
    """Take the pictures of a recipe out of the backup. Returns their ids, which are new when somebody has the old one."""
    ids = []
    for name in names[:20]:
        try:
            files = {size: archive.read(f"images/{name}.{size}.webp") for size in images.SIZES}
        except (KeyError, zipfile.BadZipFile):
            continue
        if not PICTURE.fullmatch(name) or not all(images.measure(one) for one in files.values()):
            continue
        if ctx.one("SELECT 1 FROM images WHERE id=?", name):
            name = images.new_id()
        for size, content in files.items():
            images.path(name, size).write_bytes(content)
        ids.append(name)
    return ids


def _put_collections(ctx, found):
    """Make collections that are gone, and add the recipes that are missing in the ones that are here."""
    for one in found:
        owner = _user(ctx, one.get("owner")) or ctx.uid
        name = str(one["name"])[:100]
        there = ctx.one("SELECT id FROM collections WHERE owner_id=? AND name=?", owner, name)
        number = (
            there["id"]
            if there
            else ctx.con.execute(
                "INSERT INTO collections(owner_id, name, description, visibility) VALUES(?,?,?,?)",
                (
                    owner,
                    name,
                    str(one.get("description") or ""),
                    "public" if one.get("visibility") == "public" else "private",
                ),
            ).lastrowid
        )
        for rid in filter(None, (_find(ctx, which) for which in one.get("recipes") or [])):
            ctx.con.execute(
                "INSERT OR IGNORE INTO collection_recipes(collection_id, recipe_id, added_by) VALUES(?,?,?)",
                (number, rid, owner),
            )


def _put_kitchen(ctx, found, replace):
    """Put back planned meals, lists and the pantry of households."""
    vocab = Vocab(ctx.con)
    food_id = lambda name: vocab.food_keys.get(key(str(name or "")))
    for one in found:
        name = str(one["name"])[:60]
        # A household that this person isn't in may only have the same name, so it gets one of its own
        home = _home(ctx, one.get("id"), name)
        if not home or not households.is_member(ctx, home):
            home = households.make(ctx.con, name, ctx.uid)
        for entry in one.get("plan") or []:
            rid, title = _find(ctx, entry.get("recipe")), str(entry.get("title") or "")
            # The recipe isn't here any more. Its name stays in the calendar.
            if not rid and entry.get("recipe"):
                title = title or str(entry["recipe"]["title"])
            values = (home, str(entry["day"]), str(entry["meal"]), rid, title)
            if ctx.one(
                "SELECT 1 FROM plan WHERE household_id=? AND day=? AND meal=? AND recipe_id IS ? AND title=?",
                *values,
            ):
                continue
            ctx.con.execute(
                "INSERT INTO plan(household_id, day, meal, recipe_id, title, note, servings, made, user_id) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    *values,
                    str(entry.get("note") or ""),
                    entry.get("servings"),
                    int(bool(entry.get("made"))),
                    _user(ctx, entry.get("by")),
                ),
            )
        for shopping in one.get("lists") or []:
            _put_list(ctx, home, shopping, food_id, replace)
        verb = "INSERT OR REPLACE" if replace else "INSERT OR IGNORE"
        for item in one.get("pantry") or []:
            if food_id(item["food"]):
                ctx.con.execute(
                    f"{verb} INTO pantry(household_id, food_id, {', '.join(PANTRY)}) VALUES(?,?{',?' * len(PANTRY)})",
                    (home, food_id(item["food"]), *(item[name] for name in PANTRY)),
                )


def _put_list(ctx, home, one, food_id, replace):
    """Put back a shopping list."""
    there = ctx.one(
        "SELECT id FROM lists WHERE household_id=? AND name=? AND created_at=?",
        home,
        one["name"],
        one["created_at"],
    )
    if there and not replace:
        return
    if there:
        ctx.con.execute("DELETE FROM list_items WHERE list_id=?", (there["id"],))
        ctx.con.execute("UPDATE lists SET version=version+1 WHERE id=?", (there["id"],))
        number = there["id"]
    else:
        number = ctx.con.execute(
            "INSERT INTO lists(household_id, owner_id, name, private, created_at) VALUES(?,?,?,?,?)",
            (
                home,
                _user(ctx, one.get("owner")) or ctx.uid,
                str(one["name"])[:100],
                int(bool(one.get("private"))),
                str(one["created_at"]),
            ),
        ).lastrowid
    for item in one.get("items") or []:
        sources = []
        for source in json.loads(item["sources"]):  # their numbers may be those of other recipes by now
            rid = _find(ctx, {"title": source["title"]})
            sources += [{**source, "id": rid}] if rid else []
        ctx.con.execute(
            "INSERT INTO list_items(list_id, name, food_id, aisle, amounts, sources, checked) VALUES(?,?,?,?,?,?,?)",
            (
                number,
                str(item["name"]),
                food_id(item.get("food")),
                str(item["aisle"]),
                json.dumps(json.loads(item["amounts"])),
                json.dumps(sources),
                int(bool(item["checked"])),
            ),
        )


def _put_names(ctx, found):
    """Make the dictionary say what it said in the backup. Names that came since stay."""
    con = ctx.con
    # In this order, because foods refer to tags, and everything below to foods. Ids are those of this site.
    for tag in found.get("tags") or []:
        kind = tag["kind"] if tag["kind"] in manage.TAG_KINDS else "other"
        con.execute(
            "INSERT INTO tags(name, kind, needs_review) VALUES(?,?,?) ON CONFLICT(name) DO UPDATE SET "
            "kind=excluded.kind, needs_review=excluded.needs_review",
            (str(tag["name"])[:60], kind, int(bool(tag["needs_review"]))),
        )
    tags = {row["name"].lower(): row["id"] for row in con.execute("SELECT id, name FROM tags")}
    for food in found.get("foods") or []:
        con.execute(
            "INSERT INTO foods(name, aisle, tag_id, needs_review) VALUES(?,?,?,?) ON CONFLICT(name) DO UPDATE SET "
            "aisle=excluded.aisle, tag_id=excluded.tag_id, needs_review=excluded.needs_review",
            (
                str(food["name"])[:80],
                str(food["aisle"])[:40],
                tags.get(str(food["tag"] or "").lower()),
                int(bool(food["needs_review"])),
            ),
        )
    foods = {row["name"].lower(): row["id"] for row in con.execute("SELECT id, name FROM foods")}
    for alias in found.get("aliases") or []:
        food, tag = foods.get(str(alias["food"] or "").lower()), tags.get(str(alias["tag"] or "").lower())
        if alias["scope"] in ("food", "tag") and key(alias["label"]):
            con.execute(
                "INSERT OR REPLACE INTO aliases(key, scope, food_id, tag_id, label) VALUES(?,?,?,?,?)",
                (key(alias["label"]), alias["scope"], food, tag, str(alias["label"])[:80]),
            )
    # What foods contain, as far as somebody changed it
    for table, more in (("food_facts", "source"), ("kind_facts", "words")):
        for row in found.get({"food_facts": "facts", "kind_facts": "kinds"}[table]) or []:
            if foods.get(str(row["food"]).lower()):
                con.execute(
                    f"INSERT OR REPLACE INTO {table}(food_id, {more}, {', '.join(FACTS)}) VALUES(?,?{',?' * len(FACTS)})",
                    (foods[str(row["food"]).lower()], row[more], *(row[name] for name in FACTS)),
                )
    for row in found.get("substitutes") or []:
        food = foods.get(str(row["food"]).lower())
        if not food:
            continue
        # One that came with Ladle is known by its seed, and one that somebody added by what it says
        same = "seed=?" if row["seed"] else "seed='' AND instead=?"
        con.execute(
            f"DELETE FROM substitutes WHERE food_id=? AND {same}", (food, row["seed"] or row["instead"])
        )
        columns = ("words", "amount", "instead", "note", "pos", "seed", "state")
        con.execute(
            f"INSERT INTO substitutes(food_id, {', '.join(columns)}) VALUES(?{',?' * len(columns)})",
            (food, *(row[name] for name in columns)),
        )
    if found.get("table") and found["table"]["value"] in tables.CHOICES:
        con.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES('nutrition_table', ?)",
            (found["table"]["value"],),
        )
    # What is worked out from the tables above and kept in memory
    substitutes.name_main_foods(con)
    nutrition.load_own(con)


def _put_settings(ctx, found):
    """Change the settings to what they were. A key or password never goes to an address that it wasn't meant for."""
    locked, now = db.locked_settings(), ctx.settings
    for name, value in found.items():
        default = db.DEFAULTS.get(name)
        if default is None or name in db.SECRETS or name in locked or type(value) is not type(default):
            continue
        if name in mail.CHECKS:
            try:
                value = mail.CHECKS[name](value)
            except Fail:
                continue
        for address, secret in SECRET_OF.items():
            if name == address and value != now[name]:
                db.set_setting(ctx.con, secret, "")
        db.set_setting(ctx.con, name, value)


# Which secret belongs to which setting: when the setting becomes another one, the secret is forgotten
SECRET_OF = {
    "ai_url": "ai_key",
    "ai_provider": "ai_key",
    "smtp_host": "smtp_password",
    "ms_client_id": "ms_client_secret",
}
