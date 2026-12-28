"""Running the site: signing in, people, settings, the dictionary of standard names, and backups."""

import json
import re
import sqlite3
import tempfile
import time
import zipfile
from datetime import datetime
from pathlib import Path

from starlette.background import BackgroundTask
from starlette.responses import FileResponse

from . import VERSION, ai, auth, config, db, images
from .recipes import VISIBILITIES, remove, visible
from .vocab import Vocab, add_alias, key, refresh
from .web import Fail, as_id, route

# --- signing in ----------------------------------------------------------------------------------


@route("/api/boot")
def boot(ctx):
    """The first thing the interface asks for: what this site is like, and who is signed in."""
    settings, user = ctx.settings, ctx.user
    out = {
        "site_name": settings["site_name"],
        "public_browsing": settings["public_browsing"],
        "open_registration": settings["open_registration"],
        "version": VERSION,
        "needs_setup": not ctx.one("SELECT 1 FROM users"),
        "user": None,
        "ai": bool(user) and ai.enabled(settings),
    }
    if user:
        out["user"] = {
            "id": user["id"],
            "username": user["username"],
            "name": user["display_name"],
            "admin": bool(user["is_admin"]),
            "prefs": json.loads(user["prefs"] or "{}"),
        }
        household = ctx.one("SELECT * FROM households WHERE id=?", ctx.hid)
        out["household"], out["feed"] = household["name"], household["ical_token"]
    if ctx.admin:
        out["to_review"] = ctx.one("SELECT COUNT(*) AS n FROM tags WHERE needs_review=1")["n"]
    return out


def _password(value):
    """Check a new password, and return it in the form that is stored."""
    value = value if isinstance(value, str) else ""
    if len(value) < 8:
        raise Fail("Use a password of at least 8 characters.")
    if len(value) > 200:
        raise Fail("That password is too long.")
    return auth.hash_password(value)


def _new_user(ctx, admin=0, household=None):
    """Create an account from username, name and password. Returns its id. The first household is the default."""
    username = ctx.text("username", 40, "Choose a user name.")
    if not re.fullmatch(r"[\w.@+-]{2,40}", username):
        raise Fail("User names can use letters, numbers and . _ - @ +, with no spaces.")
    if ctx.one("SELECT 1 FROM users WHERE username=?", username):
        raise Fail("That user name is taken.")
    household = household or ctx.one("SELECT MIN(id) AS id FROM households")["id"]
    password = _password(ctx.data.get("password"))
    return ctx.con.execute(
        "INSERT INTO users(username, display_name, password, is_admin, household_id) VALUES(?,?,?,?,?)",
        (username, ctx.text("name", 60) or username, password, admin, household),
    ).lastrowid


def _sign_in(ctx, user_id):
    """Sign this browser in."""
    ctx.cookies[auth.COOKIE] = auth.start_session(ctx.con, user_id)


@route("/api/setup", "POST")
def setup(ctx):
    """Create the first account, which becomes the admin. Only works while there are none."""
    if ctx.one("SELECT 1 FROM users"):
        raise Fail("This site is already set up. Sign in instead.", 403)
    _sign_in(ctx, _new_user(ctx, admin=1))


@route("/api/register", "POST")
def register(ctx):
    """Create an account for yourself, if the site allows it."""
    if not ctx.settings["open_registration"]:
        raise Fail("New accounts are made by an admin on this site.", 403)
    if auth.too_many_registrations(ctx.ip):
        raise Fail("Too many new accounts from here. Wait 15 minutes.", 429)
    _sign_in(ctx, _new_user(ctx))


@route("/api/login", "POST", slow=True)  # checking a password is slow on purpose, so don't hold anyone up
def login(ctx):
    """Sign in with a username and password."""
    username, password = ctx.text("username", 100), ctx.data.get("password")
    if auth.too_many_guesses(ctx.ip, username):
        raise Fail("Too many wrong passwords. Wait 15 minutes, then try again.", 429)
    user = auth.login(ctx.con, ctx.ip, username, password[:200] if isinstance(password, str) else "")
    if not user:
        raise Fail("That user name and password don't match.", 401)
    _sign_in(ctx, user["id"])


@route("/api/logout", "POST")
def logout(ctx):
    """Sign this browser out."""
    auth.end_session(ctx.con, ctx.request.cookies.get(auth.COOKIE))
    ctx.cookies[auth.COOKIE] = None


PREFERENCES = {
    "visibility": VISIBILITIES,  # for new recipes
    "units": ("original", "us", "metric"),
    "theme": ("auto", "light", "dark"),
}


@route("/api/me", "PATCH", "user")
def me(ctx):
    """Change your own name, preferences or password. A new password signs out your other devices."""
    if ctx.data.get("new_password"):
        current = ctx.data.get("password")
        if not auth.check_password(current if isinstance(current, str) else "", ctx.user["password"]):
            raise Fail("Your current password isn't right.")
        password = _password(ctx.data["new_password"])
        ctx.con.execute("UPDATE users SET password=? WHERE id=?", (password, ctx.uid))
        ctx.con.execute("DELETE FROM sessions WHERE user_id=?", (ctx.uid,))
        _sign_in(ctx, ctx.uid)
    preferences = json.loads(ctx.user["prefs"] or "{}")
    sent = ctx.data.get("prefs")
    for name, choices in PREFERENCES.items():
        if isinstance(sent, dict) and sent.get(name) in choices:
            preferences[name] = sent[name]
    ctx.con.execute(
        "UPDATE users SET display_name=?, prefs=? WHERE id=?",
        (ctx.text("name", 60) or ctx.user["display_name"], json.dumps(preferences), ctx.uid),
    )


# --- people --------------------------------------------------------------------------------------


@route("/api/users", need="admin")
def users(ctx):
    """Everyone with an account, and the households."""
    return {
        "users": ctx.all(
            "SELECT u.id, u.username, u.display_name AS name, u.is_admin AS admin, u.active, u.household_id, "
            "(SELECT COUNT(*) FROM recipes r WHERE r.owner_id=u.id) AS recipes FROM users u ORDER BY u.id"
        ),
        "households": ctx.all(
            "SELECT h.id, h.name, (SELECT COUNT(*) FROM users u WHERE u.household_id=h.id) AS people "
            "FROM households h ORDER BY h.id"
        ),
    }


def _household(ctx, value):
    """A household's id from a request, if it exists."""
    found = ctx.one("SELECT id FROM households WHERE id=?", as_id(value))
    if not found:
        raise Fail("Choose a household.")
    return found["id"]


@route("/api/users", "POST", "admin")
def user_add(ctx):
    """Create an account for someone: {"username", "name", "password", "admin", "household_id"}."""
    household = _household(ctx, ctx.data["household_id"]) if ctx.data.get("household_id") else None
    return {"id": _new_user(ctx, int(bool(ctx.data.get("admin"))), household)}


@route("/api/users/{id:int}", "PATCH", "admin")
def user_edit(ctx):
    """Change someone's account: "admin", "active", "household_id" or "password". Send only what changes."""
    user = ctx.one("SELECT * FROM users WHERE id=?", ctx.path["id"])
    if not user:
        raise Fail("That person no longer has an account.", 404)
    data = ctx.data
    admin, active = (
        int(bool(data.get(name, user[column])))
        for name, column in (("admin", "is_admin"), ("active", "active"))
    )
    if user["is_admin"] and user["active"] and not (admin and active):
        admins = ctx.one("SELECT COUNT(*) AS n FROM users WHERE is_admin=1 AND active=1")["n"]
        if admins < 2:  # nobody could change it back
            raise Fail("This is the only admin. Make someone else an admin first.")
    household = _household(ctx, data["household_id"]) if data.get("household_id") else user["household_id"]
    ctx.con.execute(
        "UPDATE users SET is_admin=?, active=?, household_id=? WHERE id=?",
        (admin, active, household, user["id"]),
    )
    if data.get("password"):
        ctx.con.execute("UPDATE users SET password=? WHERE id=?", (_password(data["password"]), user["id"]))
    if data.get("password") or not active:
        ctx.con.execute("DELETE FROM sessions WHERE user_id=?", (user["id"],))


@route("/api/users/{id:int}", "DELETE", "admin")
def user_delete(ctx):
    """Delete an account. Private recipes and lists go with it; recipes others can see move to this admin."""
    user_id = ctx.path["id"]
    if user_id == ctx.uid:
        raise Fail("You can't delete your own account while signed in to it.")
    for recipe in ctx.all("SELECT id FROM recipes WHERE owner_id=? AND visibility='private'", user_id):
        remove(ctx, recipe["id"])
    ctx.con.execute("UPDATE recipes SET owner_id=? WHERE owner_id=?", (ctx.uid, user_id))
    ctx.con.execute("UPDATE images SET owner_id=? WHERE owner_id=?", (ctx.uid, user_id))
    ctx.con.execute("DELETE FROM lists WHERE owner_id=? AND private=1", (user_id,))
    ctx.con.execute("DELETE FROM users WHERE id=?", (user_id,))


@route("/api/households", "POST", "admin")
def household_add(ctx):
    """Make a household. People are put in it with user_edit()."""
    name = ctx.text("name", 60, "Give the household a name.")
    return {"id": ctx.con.execute("INSERT INTO households(name) VALUES(?)", (name,)).lastrowid}


# --- settings ------------------------------------------------------------------------------------


@route("/api/settings", need="admin")
def settings(ctx):
    """The site's settings. The AI key is never sent, only whether there is one."""
    out = dict(ctx.settings)
    out["ai_key_set"] = bool(out.pop("ai_key"))
    return {"settings": out, "locked": db.locked_settings()}


@route("/api/settings", "PUT", "admin")
def settings_save(ctx):
    """Change settings (see db.DEFAULTS). Send only what changes. Ones set in the environment are skipped."""
    data, locked = ctx.data, db.locked_settings()
    for name, default in db.DEFAULTS.items():
        if name not in data or name in locked:
            continue
        value = bool(data[name]) if isinstance(default, bool) else ctx.text(name, 500)
        if name == "ai_provider" and value not in ("off", *ai.DEFAULT_URL):
            raise Fail("Choose an AI option from the list.")
        if name == "ai_url" and value and not re.match(r"https?://", value):
            raise Fail("The AI address should start with http:// or https://")
        if name == "ai_url" and value != ctx.settings["ai_url"] and "ai_key" not in data:
            db.set_setting(ctx.con, "ai_key", "")  # never send a saved key to a new address
        if name == "site_name":
            value = value[:60] or default
        db.set_setting(ctx.con, name, value)


@route("/api/settings/ai-test", "POST", "admin", slow=True)
def ai_test(ctx):
    """Try out AI settings before saving them. Returns the models the service offers."""
    trial, locked = dict(ctx.settings), db.locked_settings()
    for name in ("ai_provider", "ai_url", "ai_model"):
        if name in ctx.data and name not in locked:
            trial[name] = ctx.text(name, 500)
    if ctx.text("ai_key", 500):
        trial["ai_key"] = ctx.text("ai_key", 500)
    elif any(trial[name] != ctx.settings[name] for name in ("ai_url", "ai_provider")):
        trial["ai_key"] = ""  # the saved key belongs to the saved address
    if trial["ai_provider"] not in ai.DEFAULT_URL:
        raise Fail("Choose which AI to use first.")
    try:
        return {"models": ai.models(trial)}
    except ai.AIError as e:
        raise Fail(str(e), 502) from e


# --- looking up standard names -------------------------------------------------------------------


@route("/api/tags")
def tags(ctx):
    """The tags in use, with the number of recipes this visitor can see for each. ?all=1 includes unused ones."""
    found = ctx.all(
        "SELECT t.id, t.name, t.kind, t.needs_review, COUNT(r.id) AS count FROM tags t "
        "LEFT JOIN recipe_tags rt ON rt.tag_id=t.id AND rt.source<>'hidden' "
        f"LEFT JOIN recipes r ON r.id=rt.recipe_id AND {visible(ctx)} GROUP BY t.id ORDER BY t.name"
    )
    return {"tags": [tag for tag in found if tag["count"] or ctx.query.get("all")]}


@route("/api/suggest")
def suggest(ctx):
    """Names to suggest while someone types. Looks through every spelling, but answers with standard names.

    ?for=tag          tags
    ?for=ingredient   tags and foods, for searching
    ?for=food         foods only

    Names that start with what was typed come first, then those with a word that does. If there are none, it
    suggests names that look similar, for typing mistakes.
    """
    typed, wanted = key(ctx.query.get("q", "")[:100]), ctx.query.get("for", "tag")
    if not typed:
        return {"names": []}
    vocab = Vocab(ctx.con)
    options: list[tuple[str, str]] = []  # (spelling, standard name)
    if wanted != "food":
        options += [(k, vocab.tags[i]["name"]) for k, i in (vocab.tag_keys | vocab.tag_names).items()]
        for spelling, food_id in vocab.food_keys.items():
            if vocab.foods[food_id]["tag"]:
                options.append((spelling, vocab.foods[food_id]["tag"]))
    if wanted != "tag":
        options += [(spelling, vocab.foods[food_id]["name"]) for spelling, food_id in vocab.food_keys.items()]

    ranks: dict[str, tuple] = {}
    for spelling, name in options:
        if spelling == typed:
            place = 0
        elif spelling.startswith(typed):
            place = 1
        elif f" {typed}" in spelling:
            place = 2
        else:
            continue
        rank = (place, not key(name).startswith(typed), len(name), name)  # shorter names are more general
        ranks[name] = min(rank, ranks.get(name, rank))
    names = sorted(ranks, key=lambda name: ranks[name])
    if typed == "coriander" and "cilantro" in names:  # it could also be the spice, but rarely in a search
        names.remove("cilantro")
        names.insert(0, "cilantro")
    return {"names": names[:8] or vocab.suggest(typed)}


@route("/api/tags/check", "POST", "user")
def tag_check(ctx):
    """What a typed tag will become, before it is saved. See Vocab.tag_for() for "why"."""
    vocab, text = Vocab(ctx.con), ctx.text("text", 50)
    tag, reason = vocab.tag_for(text)
    return {
        "tag": tag["name"] if tag else None,
        "why": reason,
        "suggestions": [] if tag else vocab.suggest(text),
        "can_create": ctx.admin or ctx.settings["members_create_tags"],
    }


# --- changing standard names ---------------------------------------------------------------------


@route("/api/names", need="admin")
def names(ctx):
    """The whole dictionary, and the ingredients in recipes that it doesn't know yet."""
    spellings: dict[tuple, list[str]] = {}
    for row in ctx.con.execute("SELECT scope, food_id, tag_id, label FROM aliases ORDER BY label"):
        spellings.setdefault((row["scope"], row["food_id"] or row["tag_id"]), []).append(row["label"])
    foods = ctx.all(
        "SELECT f.id, f.name, f.aisle, t.name AS tag, "
        "(SELECT COUNT(DISTINCT recipe_id) FROM ingredients i WHERE i.food_id=f.id) AS uses "
        "FROM foods f LEFT JOIN tags t ON t.id=f.tag_id ORDER BY f.name COLLATE NOCASE"
    )
    all_tags = ctx.all(
        "SELECT t.id, t.name, t.kind, t.needs_review, "
        "(SELECT COUNT(*) FROM recipe_tags rt WHERE rt.tag_id=t.id AND rt.source<>'hidden') AS uses "
        "FROM tags t ORDER BY t.name COLLATE NOCASE"
    )
    for scope, items in (("food", foods), ("tag", all_tags)):
        for item in items:
            others = spellings.get((scope, item["id"]), [])
            item["aliases"] = [label for label in others if label.lower() != item["name"].lower()]
    unknown = ctx.all(
        "SELECT i.name, MIN(i.original) AS example, COUNT(DISTINCT i.recipe_id) AS uses "
        "FROM ingredients i JOIN recipes r ON r.id=i.recipe_id "
        f"WHERE i.food_id IS NULL AND i.name<>'' AND {visible(ctx)} GROUP BY i.name ORDER BY uses DESC, i.name LIMIT 300"
    )
    aisles = sorted({food["aisle"] for food in foods})
    return {"foods": foods, "tags": all_tags, "unknown": unknown, "aisles": aisles}


def _check_name(ctx, table, name, own_id):
    """Refuse a name for a food or tag that can't be told apart from another one, such as "chickens".

    table:  "foods" or "tags"
    own_id: the one being changed, or None for a new one

    Returns the existing name it clashes with, or None if it can be used.
    """
    wanted = key(name)
    if not wanted:
        raise Fail("Use a name with letters in it.")
    others = ctx.con.execute(f"SELECT id, name FROM {table}")
    return next(
        (other["name"] for other in others if other["id"] != own_id and key(other["name"]) == wanted), None
    )


def _ingredient_tag(ctx, name):
    """The id of the tag with this name, which is made if needed. None for no name."""
    name = re.sub(r"\s+", " ", name).lower()
    if not name:
        return None
    existing = _check_name(ctx, "tags", name, None)
    if existing:
        return ctx.one("SELECT id FROM tags WHERE name=?", existing)["id"]
    return ctx.con.execute("INSERT INTO tags(name, kind) VALUES(?, 'ingredient')", (name,)).lastrowid


@route("/api/names/food", "POST", "admin")
def food_save(ctx):
    """Add a food, or change the one with "id": {"name", "aisle", "tag", "aliases": [other spellings]}.

    Every recipe is updated. If "aliases" is sent, it replaces all the spellings the food had.
    """
    name = ctx.text("name", 60, "Give the food a name.").lower()
    aisle, tag = ctx.text("aisle", 40) or "Other", _ingredient_tag(ctx, ctx.text("tag", 50))
    old = ctx.one("SELECT id, name FROM foods WHERE id=?", as_id(ctx.data.get("id")))
    if ctx.data.get("id") and not old:
        raise Fail("That food was already removed.", 404)
    clash = _check_name(ctx, "foods", name, old["id"] if old else None)
    if clash:
        raise Fail(f"“{clash}” is already in the list.")
    if old:
        food_id = old["id"]
        ctx.con.execute("UPDATE foods SET name=?, aisle=?, tag_id=? WHERE id=?", (name, aisle, tag, food_id))
    else:
        food_id = ctx.con.execute(
            "INSERT INTO foods(name, aisle, tag_id) VALUES(?,?,?)", (name, aisle, tag)
        ).lastrowid
    if "aliases" in ctx.data:
        ctx.con.execute("DELETE FROM aliases WHERE scope='food' AND food_id=?", (food_id,))
        for label in ctx.items("aliases")[:200]:
            label = str(label or "")[:60]
            taken = ctx.one(
                "SELECT f.name FROM aliases a JOIN foods f ON f.id=a.food_id "
                "WHERE a.scope='food' AND a.key=? AND a.food_id<>?",
                key(label),
                food_id,
            )
            if taken:
                raise Fail(f"“{label}” already means {taken['name']}. Remove it there first.")
            add_alias(ctx.con, label, food_id=food_id)
    if old and old["name"] != name:
        add_alias(ctx.con, old["name"], food_id=food_id)  # recipes that use the old name still match
    add_alias(ctx.con, name, food_id=food_id, replace=True)
    refresh(ctx.con)
    return {"id": food_id}


@route("/api/names/alias", "POST", "admin")
def alias_add(ctx):
    """Teach another way of writing a food: {"text": "gochugaru", "food": "red pepper flakes"}."""
    food = ctx.one("SELECT id FROM foods WHERE name=?", ctx.text("food", 60))
    if not food:
        raise Fail("Choose a food from the list.")
    text = ctx.text("text", 80, "Type the other name.")
    if not key(text):
        raise Fail("Use a name with letters in it.")
    add_alias(ctx.con, text, food_id=food["id"], replace=True)
    refresh(ctx.con)


@route("/api/names/food/{id:int}", "DELETE", "admin")
def food_delete(ctx):
    """Remove a food. Its ingredients become "not recognized", and keep the text they were written with."""
    ctx.con.execute("DELETE FROM foods WHERE id=?", (ctx.path["id"],))
    refresh(ctx.con)


TAG_KINDS = ("ingredient", "course", "cuisine", "diet", "method", "occasion", "other")


@route("/api/names/tag", "POST", "admin")
def tag_save(ctx):
    """Add a tag, or change the one with "id": {"name", "kind"}, or {"merge_into": "another tag"}.

    Saving a tag also approves it, if a member made it. The old word always keeps leading to the tag.
    """
    tag = ctx.one("SELECT * FROM tags WHERE id=?", as_id(ctx.data.get("id")))
    if ctx.data.get("id") and not tag:
        raise Fail("That tag was already removed.", 404)
    if ctx.data.get("merge_into"):
        _merge_tag(ctx, tag, ctx.one("SELECT * FROM tags WHERE name=?", ctx.text("merge_into", 50)))
        refresh(ctx.con)
        return {"ok": True}

    name = ctx.text("name", 50, "Give the tag a name.").lower()
    kind = ctx.data.get("kind") if ctx.data.get("kind") in TAG_KINDS else "other"
    clash = _check_name(ctx, "tags", name, tag["id"] if tag else None)
    if clash:
        raise Fail(f"“{clash}” already exists. Merge into it instead.")
    if tag:
        tag_id = tag["id"]
        ctx.con.execute("UPDATE tags SET name=?, kind=?, needs_review=0 WHERE id=?", (name, kind, tag_id))
        if name != tag["name"]:
            add_alias(ctx.con, tag["name"], tag_id=tag_id, replace=True)
    else:
        tag_id = ctx.con.execute("INSERT INTO tags(name, kind) VALUES(?,?)", (name, kind)).lastrowid
    refresh(ctx.con)
    return {"id": tag_id}


def _merge_tag(ctx, tag, into):
    """Move everything that has one tag over to another, and make the old word mean the new one."""
    if not tag or not into or tag["id"] == into["id"]:
        raise Fail("Choose a different tag to merge into.")
    ctx.con.execute(
        "INSERT OR IGNORE INTO recipe_tags(recipe_id, tag_id, source) "
        "SELECT recipe_id, ?, source FROM recipe_tags WHERE tag_id=?",
        (into["id"], tag["id"]),
    )
    ctx.con.execute("UPDATE foods SET tag_id=? WHERE tag_id=?", (into["id"], tag["id"]))
    ctx.con.execute("UPDATE aliases SET tag_id=? WHERE scope='tag' AND tag_id=?", (into["id"], tag["id"]))
    ctx.con.execute("DELETE FROM tags WHERE id=?", (tag["id"],))
    add_alias(ctx.con, tag["name"], tag_id=into["id"], replace=True)


@route("/api/names/tag/{id:int}", "DELETE", "admin")
def tag_delete(ctx):
    """Remove a tag from everything."""
    ctx.con.execute("DELETE FROM tags WHERE id=?", (ctx.path["id"],))
    refresh(ctx.con)


# --- backups -------------------------------------------------------------------------------------


def make_backup(destination: Path):
    """Write one zip with the database and every picture. Works while the site is in use.

    Sign-ins and the AI key are left out, so a lost backup can't be used to get in anywhere. Passwords are in
    it, but only as hashes.
    """
    with tempfile.TemporaryDirectory(dir=config.DATA_DIR) as folder:
        copy = Path(folder) / "ladle.db"
        source, target = db.connect(), sqlite3.connect(copy)
        try:
            source.backup(target)  # a consistent copy, even if someone is saving at this moment
            target.execute("PRAGMA journal_mode=DELETE")  # everything in one file
            target.execute("DELETE FROM sessions")
            target.execute("DELETE FROM settings WHERE key='ai_key'")
            target.commit()
            target.execute("VACUUM")  # otherwise deleted text stays readable in the file
        finally:
            source.close()
            target.close()
        unfinished = destination.with_suffix(".part")
        with zipfile.ZipFile(unfinished, "w") as archive:
            archive.write(copy, "ladle.db", zipfile.ZIP_DEFLATED)
            for file in sorted(config.IMAGE_DIR.glob("*.webp")):
                try:
                    archive.write(file, "images/" + file.name)  # already compressed
                except FileNotFoundError:  # deleted since the list was made
                    continue
        unfinished.replace(destination)  # so a half-written file never looks like a backup


def restore_backup(source: Path):
    """Replace everything with a backup. Only while the app is stopped. See restore.py."""
    with zipfile.ZipFile(source) as archive:
        files = archive.namelist()
        if "ladle.db" not in files:
            raise SystemExit("That isn't a Ladle backup.")
        database = archive.read("ladle.db")  # before anything is removed, in case the file is damaged
        config.IMAGE_DIR.mkdir(parents=True, exist_ok=True)
        for ending in ("", "-wal", "-shm"):  # the last two hold changes that belong to the old database
            Path(str(config.DB_PATH) + ending).unlink(missing_ok=True)
        config.DB_PATH.write_bytes(database)
        for name in files:
            if re.fullmatch(r"images/[\w-]+\.(full|card)\.webp", name):  # and nothing outside that folder
                (config.IMAGE_DIR / Path(name).name).write_bytes(archive.read(name))


@route("/api/backup", need="admin")
def backup(ctx):
    """Make a backup now and download it."""
    now = datetime.now()
    file = config.DATA_DIR / f"download-{now:%Y%m%d%H%M%S%f}.zip"
    make_backup(file)
    clean_up = BackgroundTask(file.unlink, missing_ok=True)  # after it has been sent
    return FileResponse(file, filename=f"ladle-backup-{now:%Y-%m-%d}.zip", background=clean_up)


# --- upkeep --------------------------------------------------------------------------------------

DAY = 86400  # seconds


def housekeeping():
    """Daily upkeep: a backup, and removing what was left behind. Called every hour; does no harm if repeated."""
    file = config.BACKUP_DIR / f"ladle-{datetime.now():%Y-%m-%d}.zip"
    if config.KEEP_BACKUPS > 0 and not file.exists():
        make_backup(file)
        for old in sorted(config.BACKUP_DIR.glob("ladle-*.zip"))[: -config.KEEP_BACKUPS]:
            old.unlink()

    # Pictures that were uploaded or imported, but never saved with a recipe
    with db.session() as con:
        forgotten = "SELECT id FROM images WHERE recipe_id IS NULL AND created_at<datetime('now','-1 day')"
        for row in con.execute(forgotten).fetchall():
            con.execute("DELETE FROM images WHERE id=?", (row["id"],))
            images.delete(row["id"])
        known = {row["id"] for row in con.execute("SELECT id FROM images")}

    # Files that nothing refers to, from an upload that failed or a download that was cut off. Only old ones:
    # a picture being saved right now has its file before its row in the database.
    leftovers = [f for f in config.IMAGE_DIR.glob("*.webp") if f.name.split(".")[0] not in known]
    leftovers += [*config.DATA_DIR.glob("download-*"), *config.BACKUP_DIR.glob("*.part")]
    for path in leftovers:
        if time.time() - path.stat().st_mtime > DAY:
            path.unlink(missing_ok=True)
