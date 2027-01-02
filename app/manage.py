"""Running the site: signing in, people, settings, the dictionary of standard names, and backups."""

import contextlib
import json
import logging
import re
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
import zipfile
from datetime import datetime
from collections import Counter
from pathlib import Path

from starlette.background import BackgroundTask
from starlette.responses import FileResponse

from . import (
    VERSION,
    ai,
    auth,
    browser,
    care,
    config,
    data,
    databases,
    db,
    download,
    households,
    images,
    mail,
    upkeep,
)
from .recipes import UNREAD, VISIBILITIES, remove, visible
from .ingredients import UNIT_WORDS, UNITS, parse
from .vocab import FOOD_KINDS, Vocab, add_alias, key
from .web import Fail, as_id, route

log = logging.getLogger("ladle")

# --- signing in ----------------------------------------------------------------------------------


@route("/api/boot")
def boot(ctx):
    """The first thing the interface asks for: what this site is like, and who is signed in."""
    settings, user = ctx.settings, ctx.user
    out = {
        "site_name": settings["site_name"],
        "public_browsing": settings["public_browsing"],
        "open_registration": settings["open_registration"],
        "managers_invite": settings["managers_invite"],
        "version": VERSION if user else None,  # strangers don't need to know which one to look up
        "needs_setup": not ctx.one("SELECT 1 FROM users"),
        "user": None,
        "ai": bool(user) and ai.enabled(settings),
        "mail": mail.enabled(settings),
        "browser": bool(config.BROWSER_URL),  # pages can be looked at in the browser container
        "offline": config.OFFLINE,  # links can't be opened, so the interface doesn't offer to
        "can_reset": mail.enabled(settings) and bool(settings["site_url"]),
    }
    if user:
        out["user"] = {
            "id": user["id"],
            "username": user["username"],
            "name": user["display_name"],
            "email": user["email"],
            "admin": bool(user["is_admin"]),
            "prefs": json.loads(user["prefs"] or "{}"),
        }
        household = ctx.one("SELECT * FROM households WHERE id=?", ctx.hid)
        out["household"], out["feed"] = household["name"], household["ical_token"]
        out["household_id"], out["households"] = ctx.hid, households.of_person(ctx.con, ctx.uid)
    if ctx.admin:
        out["to_review"] = ctx.one("SELECT COUNT(*) AS n FROM tags WHERE needs_review=1")["n"]
        out["problems"] = len(care.problems(ctx.con))  # that the daily check found
    return out


def _password(value):
    """Check a new password, and return it in the form that is stored."""
    value = value if isinstance(value, str) else ""
    if len(value) < 8:
        raise Fail("Use a password of at least 8 characters.")
    if len(value) > 200:
        raise Fail("That password is too long.")
    return auth.hash_password(value)


def _username(ctx, user_id=0):
    """The user name that was sent, if it can be used. user_id: whose it is already."""
    username = ctx.text("username", 40, "Choose a user name.")
    if not re.fullmatch(r"[\w.@+-]{2,40}", username):
        raise Fail("User names can use letters, numbers and . _ - @ +, with no spaces.")
    if ctx.one("SELECT 1 FROM users WHERE username=? AND id<>?", username, user_id):
        raise Fail("That user name is taken.")
    if ctx.one("SELECT 1 FROM users WHERE email=? COLLATE NOCASE AND id<>?", username, user_id):
        raise Fail("That is somebody's email address, so it can't be a user name.")
    return username


def _email(ctx, user_id=0):
    """The email address that was sent, or "". Two people can't have the same one, because it can be used to sign in."""
    email = mail.address(ctx.text("email", 200)) if ctx.text("email", 200) else ""
    taken = email and ctx.one(
        "SELECT 1 FROM users WHERE (email=? COLLATE NOCASE OR username=?) AND id<>?", email, email, user_id
    )
    if taken:
        raise Fail("Somebody else on this site has that email address.")
    return email


def _new_user(ctx, admin=0, household=None, manager=False):
    """Create an account from username, name and password. Returns its id.

    household: the one they come into, or None for one of their own. The first account gets the one that is there already.
    manager: whether they manage it. The first one in a household always does.
    """
    username = _username(ctx)
    email = _email(ctx)
    name = ctx.text("name", 60) or username
    if not household and not ctx.one("SELECT 1 FROM users"):
        household = ctx.one("SELECT MIN(id) AS id FROM households")["id"]
    household = household or households.make(ctx.con, f"{name}'s household"[:60])
    password = _password(ctx.data.get("password"))
    user_id = ctx.con.execute(
        "INSERT INTO users(username, display_name, password, is_admin, household_id, email) VALUES(?,?,?,?,?,?)",
        (username, name, password, admin, household, email),
    ).lastrowid
    households.join(ctx.con, household, user_id, manager)
    return user_id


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
    "pattern": ("wood", "herbs", "gingham", "plain"),  # what lies behind the pages
    "strength": ("soft", "medium", "strong"),  # and how strongly it shows
}


@route("/api/me", "PATCH", "user")
def me(ctx):
    """Change your own name, preferences, email address or password. The last two need the current password.

    A new password signs out your other devices and browser extensions. {"sign_out_others": true} signs out devices by itself.
    """
    email = _email(ctx, ctx.uid) if "email" in ctx.data else ctx.user["email"]
    if (
        ctx.data.get("new_password") or email != ctx.user["email"]
    ):  # with either, somebody could take over the account
        current = ctx.data.get("password")
        if auth.too_many("password", ctx.uid, 15):  # somebody at a computer that was left signed in
            raise Fail("Too many wrong passwords. Wait 15 minutes, then try again.", 429)
        if not auth.check_password(current if isinstance(current, str) else "", ctx.user["password"]):
            raise Fail("Your current password isn't right.")
        ctx.con.execute("UPDATE users SET email=? WHERE id=?", (email, ctx.uid))
    if ctx.data.get("sign_out_others") is True:
        ctx.con.execute("DELETE FROM sessions WHERE user_id=?", (ctx.uid,))
        _sign_in(ctx, ctx.uid)
    if ctx.data.get("new_password"):
        password = _password(ctx.data["new_password"])
        ctx.con.execute("UPDATE users SET password=? WHERE id=?", (password, ctx.uid))
        auth.end_all(ctx.con, ctx.uid)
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
    """Everyone with an account, each with the ids of their "households", and the households with their "members"."""
    in_them: dict[int, list[int]] = {}
    for row in ctx.all("SELECT user_id, household_id FROM members ORDER BY household_id"):
        in_them.setdefault(row["user_id"], []).append(row["household_id"])
    homes = ctx.all("SELECT id, name FROM households ORDER BY id")
    members: dict[int, list[dict]] = {}
    for row in ctx.all(
        "SELECT m.household_id, m.manager, u.id, u.display_name AS name FROM members m JOIN users u ON u.id=m.user_id "
        "ORDER BY m.manager DESC, m.rowid"
    ):
        members.setdefault(row.pop("household_id"), []).append(row)
    for home in homes:
        home["members"] = members.get(home["id"], [])
        home["people"] = len(home["members"])
    return {
        "users": [
            {**person, "households": in_them.get(person["id"], [])}
            for person in ctx.all(
                "SELECT u.id, u.username, u.display_name AS name, u.email, u.is_admin AS admin, u.active, u.household_id, "
                "u.last_seen, u.created_at, (SELECT COUNT(*) FROM recipes r WHERE r.owner_id=u.id) AS recipes, "
                "(SELECT COUNT(*) FROM sessions s WHERE s.user_id=u.id AND s.expires_at>unixepoch()) AS devices "
                "FROM users u ORDER BY u.id"
            )
        ],
        "invites": ctx.all(
            "SELECT id, email, created_at, expires_at FROM links WHERE kind='invite' AND expires_at>unixepoch() ORDER BY id DESC"
        ),
        "households": homes,
    }


def _household(ctx, value):
    """A household's id from a request, if it exists."""
    found = ctx.one("SELECT id FROM households WHERE id=?", as_id(value))
    if not found:
        raise Fail("Choose a household.")
    return found["id"]


@route("/api/users", "POST", "admin")
def user_add(ctx):
    """Create an account for someone: {"username", "name", "password", "admin", "household_id", "manager"}.

    Without a household they come into the one that you are in now. "manager" lets them manage it.
    """
    household = _household(ctx, ctx.data["household_id"]) if ctx.data.get("household_id") else ctx.hid
    manager = ctx.data.get("manager") is True
    return {"id": _new_user(ctx, int(bool(ctx.data.get("admin"))), household, manager)}


@route("/api/users/{id:int}", "PATCH", "admin")
def user_edit(ctx):
    """Change someone's account: "name", "username", "email", "admin", "active", "households" or "password".

    "households" has the ids of all the ones they are in. Send only what changes. {"sign_out": true} signs them out on all their devices.
    """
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
    if "households" in data:
        wanted = {_household(ctx, one) for one in ctx.items("households")[: households.MOST]}
        if not wanted:
            raise Fail("Choose at least one household.")
        now = {one["id"] for one in households.of_person(ctx.con, user["id"])}
        for one in wanted - now:
            households.join(ctx.con, one, user["id"])
        for one in now - wanted:
            households.leave(ctx.con, one, user["id"])
    ctx.con.execute(
        "UPDATE users SET is_admin=?, active=?, display_name=?, username=?, email=? WHERE id=?",
        (
            admin,
            active,
            ctx.text("name", 60) or user["display_name"],
            _username(ctx, user["id"]) if "username" in data else user["username"],
            _email(ctx, user["id"]) if "email" in data else user["email"],
            user["id"],
        ),
    )
    if data.get("password"):
        ctx.con.execute("UPDATE users SET password=? WHERE id=?", (_password(data["password"]), user["id"]))
    if data.get("password") or not active or data.get("sign_out") is True:
        auth.end_all(ctx.con, user["id"])


@route("/api/users/{id:int}", "DELETE", "admin")
def user_delete(ctx):
    """Delete an account. Private recipes and lists go with it.

    Recipes others can see move to this admin, or to {"to": id of somebody else}. Those of a household go to somebody in
    it, so that they stay among those people.
    """
    user_id = ctx.path["id"]
    if user_id == ctx.uid:
        raise Fail("You can't delete your own account while signed in to it.")
    heir = as_id(ctx.data.get("to")) or ctx.uid
    if heir == user_id or not ctx.one("SELECT 1 FROM users WHERE id=?", heir):
        raise Fail("Choose who gets the recipes.")
    ctx.con.execute(
        "UPDATE recipes SET owner_id=(SELECT m.user_id FROM members m WHERE m.household_id=recipes.household_id "
        "AND m.user_id<>recipes.owner_id ORDER BY m.manager DESC, m.rowid LIMIT 1) WHERE owner_id=? AND visibility='private' "
        "AND household_only=1 AND EXISTS(SELECT 1 FROM members m WHERE m.household_id=recipes.household_id AND m.user_id<>?)",
        (user_id, user_id),
    )
    for recipe in ctx.all("SELECT id FROM recipes WHERE owner_id=? AND visibility='private'", user_id):
        remove(ctx, recipe["id"])
    ctx.con.execute("UPDATE recipes SET owner_id=? WHERE owner_id=?", (heir, user_id))
    ctx.con.execute("UPDATE images SET owner_id=? WHERE owner_id=?", (heir, user_id))
    ctx.con.execute("DELETE FROM lists WHERE owner_id=? AND private=1", (user_id,))
    homes = [one["id"] for one in households.of_person(ctx.con, user_id)]
    if config.BROWSER_URL:  # on the side, because it can take a while and may not answer
        gone = ctx.one("SELECT id, created_at FROM users WHERE id=?", user_id)
        threading.Thread(target=_forget_cookies, args=(gone,), daemon=True).start() if gone else None
    ctx.con.execute("DELETE FROM users WHERE id=?", (user_id,))
    for one in homes:
        households.tidy(ctx.con, one)


def _forget_cookies(user):
    """Have the browser container forget somebody who was deleted."""
    from .importing import who_is  # here, because it is only needed for this

    try:
        browser.forget(who_is(user))
    except download.ImportProblem as e:
        log.info("The cookies of a deleted account weren't removed: %s", e)


# --- settings ------------------------------------------------------------------------------------


@route("/api/settings", need="admin")
def settings(ctx):
    """The site's settings. The AI key and mail password are never sent, only whether there is one."""
    out = dict(ctx.settings)
    for name in db.SECRETS:
        out[f"{name}_set"] = bool(out.pop(name))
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
        if name == "smtp_host" and value != ctx.settings["smtp_host"] and "smtp_password" not in data:
            db.set_setting(ctx.con, "smtp_password", "")
        if (
            name == "ms_client_id"
            and value != ctx.settings["ms_client_id"]
            and "ms_client_secret" not in data
        ):
            db.set_setting(ctx.con, "ms_client_secret", "")  # it belongs to the app that was there before
        if name in mail.CHECKS:
            value = mail.CHECKS[name](value)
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


def _others_words(ctx):
    """Tags and foods that only exist because of recipes this visitor can't see: (tag ids, food ids).

    A new word in a recipe becomes a name for the whole site. If that recipe is private, the word is too, so it isn't
    suggested to others. Admins look after the names, and see all of them.
    """
    if ctx.admin:
        return set(), set()
    seen = f"SELECT r.id FROM recipes r WHERE {visible(ctx)}"
    foods = ctx.all(
        f"SELECT id FROM foods WHERE needs_review=1 AND id NOT IN (SELECT food_id FROM ingredients WHERE food_id "
        f"IS NOT NULL AND recipe_id IN ({seen})) AND id NOT IN (SELECT food_id FROM pantry WHERE household_id=?)",
        ctx.hid if ctx.user else 0,
    )
    hidden = {row["id"] for row in foods}
    names = ctx.all(
        "SELECT t.id, t.needs_review, EXISTS(SELECT 1 FROM recipe_tags x WHERE x.tag_id=t.id) AS used, "
        "(SELECT GROUP_CONCAT(f.id) FROM foods f WHERE f.tag_id=t.id) AS foods FROM tags t "
        "WHERE (t.kind IN ('other','ingredient','staple') OR t.needs_review=1) "
        f"AND t.id NOT IN (SELECT tag_id FROM recipe_tags WHERE recipe_id IN ({seen}))"
    )
    return {
        row["id"]
        for row in names
        if (row["needs_review"] or row["used"] or row["foods"])
        and {int(food) for food in (row["foods"] or "").split(",") if food} <= hidden
    }, hidden


@route("/api/tags")
def tags(ctx):
    """The tags in use, with the number of recipes this visitor can see for each. ?all=1 includes unused ones."""
    found = ctx.all(
        "SELECT t.id, t.name, t.kind, t.needs_review, COUNT(r.id) AS count FROM tags t "
        "LEFT JOIN recipe_tags rt ON rt.tag_id=t.id AND rt.source<>'hidden' "
        f"LEFT JOIN recipes r ON r.id=rt.recipe_id AND {visible(ctx)} GROUP BY t.id ORDER BY t.name"
    )
    if not ctx.query.get("all"):
        return {"tags": [tag for tag in found if tag["count"]]}
    hidden, _ = _others_words(ctx)
    return {"tags": [tag for tag in found if tag["id"] not in hidden]}


@route("/api/suggest")
def suggest(ctx):
    """Names to suggest while someone types ?q=... Answers with {"names"}, at most eight.

    ?for=tag          tags
    ?for=ingredient   tags and foods, for searching
    ?for=food         foods only
    ?for=line         a line of ingredients up to the cursor, such as "2 lb chicken th". Units and foods for the last
                      part of it, which is also returned as "typed" so that it can be replaced.
    ?for=recipe, author or source   titles, authors and sites of the recipes this visitor can see
    ?for=search       for the big search box: {"recipes": [{"id", "title", "image"}], "ingredients", "tags"}

    For foods and tags it looks through every spelling, but answers with standard names. Names that start with what was
    typed come first, then those with a word that does. If there are none, it suggests names that look similar, for
    typing mistakes.
    """
    text, wanted = ctx.query.get("q", "")[:200], ctx.query.get("for", "tag")
    if not text.strip():
        return {"names": []}
    if wanted in SUGGEST_COLUMNS:
        return {"names": _suggest_from_recipes(ctx, SUGGEST_COLUMNS[wanted], text.strip())}
    vocab = Vocab(ctx.con).without(*_others_words(ctx))
    if wanted == "line":
        return _suggest_in_line(vocab, text)
    if wanted == "search":
        tag_names = [
            name for name in _suggest_names(vocab, text, "tag") if _kind(vocab, name) not in FOOD_KINDS
        ]
        return {
            "recipes": ctx.all(
                "SELECT r.id, r.title, (SELECT id FROM images i WHERE i.recipe_id=r.id ORDER BY pos LIMIT 1) AS image "
                f"FROM recipes r WHERE {visible(ctx)} AND {LIKE_WORDS.format(column='r.title')} "
                "ORDER BY r.title LIKE ? DESC, LENGTH(r.title) LIMIT 5",
                *_like_words(text),
                _escape(text.strip()) + "%",
            ),
            "ingredients": _suggest_names(vocab, text, "ingredient", foods_only=True)[:4],
            "tags": tag_names[:3],
        }
    return {"names": _suggest_names(vocab, text, wanted) or vocab.suggest(key(text))}


SUGGEST_COLUMNS = {"recipe": "title", "author": "author", "source": "source_name"}
LIKE_WORDS = "(' ' || {column} LIKE ? ESCAPE '\\' OR {column} LIKE ? ESCAPE '\\')"


def _escape(text):
    """Text for LIKE, so that "100%" is looked for as it is."""
    return re.sub(r"([%_\\])", r"\\\1", text)


def _like_words(text):
    """The two values for LIKE_WORDS: a word that starts with the text, wherever it is."""
    return f"% {_escape(text.strip())}%", f"{_escape(text.strip())}%"


def _suggest_from_recipes(ctx, column, text):
    """Values of a column of the recipes this visitor can see, the most used first."""
    rows = ctx.all(
        f"SELECT r.{column} AS name FROM recipes r WHERE {visible(ctx)} AND r.{column}<>'' "
        f"AND {LIKE_WORDS.format(column='r.' + column)} GROUP BY r.{column} COLLATE NOCASE "
        "ORDER BY COUNT(*) DESC, LENGTH(name) LIMIT 8",
        *_like_words(text),
    )
    return [row["name"] for row in rows]


def _kind(vocab, name):
    """The kind of the tag with this name."""
    return vocab.tags[vocab.tag_names[key(name)]]["kind"]


def _suggest_in_line(vocab, line):
    """Units and foods for the end of a line of ingredients that is being typed."""
    parsed = parse(line)
    rest = re.sub(r"^.*(?:[(,;+]|\band\b|\bor\b|\bplus\b)\s*", "", parsed["rest"], flags=re.I)
    if parsed["qty"] is None and parse(rest)["qty"] is not None:  # "salt + 2 tbsp but"
        parsed = parse(rest)
        rest = parsed["rest"]
    if not rest or line[-1:].isspace() and not rest.strip():
        return {"typed": "", "names": []}
    units = []
    if parsed["qty"] is not None and not parsed["unit"] and re.fullmatch(r"[A-Za-z]{1,10}", rest):
        many = parsed["qty"] > 1
        for unit, words in UNIT_WORDS.items():
            names = [word for word in words.split() if word.startswith(rest.lower()) and len(word) > 2]
            if names and rest.lower() not in UNITS:
                units.append(
                    max(names, key=len) if many else min(names, key=len) if unit != "tbsp" else "tablespoon"
                )
    words = rest.split()
    for start in range(
        len(words)
    ):  # "boneless chicken th": without the first word if nothing starts like that
        typed = " ".join(words[start:])
        if len(typed) < 2:
            break
        names = _suggest_names(vocab, typed, "food")
        if names:
            return {"typed": typed, "names": [*(units[:2] if start == 0 else []), *names][:8]}
    return {"typed": rest, "names": units[:3]}


def _suggest_names(vocab, text, wanted, foods_only=False):
    """Standard names of foods and tags that fit what was typed, best first."""
    typed = key(text)
    if not typed:
        return []
    options: list[tuple[str, str]] = []  # (spelling, standard name)
    if wanted != "food" and not foods_only:
        options += [(k, vocab.tags[i]["name"]) for k, i in (vocab.tag_keys | vocab.tag_names).items()]
    for spelling, food_id in vocab.food_keys.items():
        food = vocab.foods[food_id]
        if wanted != "food" and food["tag"]:
            options.append((spelling, food["tag"]))
        if wanted != "tag":
            options.append((spelling, food["name"]))

    kinds = Counter(
        food["tag"] for food in vocab.foods.values()
    )  # chicken comes in many kinds, chives in one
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
        # What there are many kinds of is wanted most often. After that, shorter names are more general.
        rank = (place, not key(name).startswith(typed), kinds[name] < 4, len(name), name)
        ranks[name] = min(rank, ranks.get(name, rank))
    names = sorted(ranks, key=lambda name: ranks[name])
    if typed == "coriander" and "cilantro" in names:  # it could also be the spice, but rarely in a search
        names.remove("cilantro")
        names.insert(0, "cilantro")
    return names[:8]


@route("/api/tags/check", "POST", "user")
def tag_check(ctx):
    """What a typed tag will become, before it is saved. See Vocab.tag_for() for "why"."""
    vocab, text = Vocab(ctx.con), ctx.text("text", 50)
    tag, reason = vocab.tag_for(text)
    return {
        "tag": tag["name"] if tag else None,
        "why": reason,
        "suggestions": [] if tag else vocab.without(*_others_words(ctx)).suggest(text),
        "can_create": ctx.admin or ctx.settings["members_create_tags"],
    }


# --- changing standard names ---------------------------------------------------------------------


@route("/api/names", need="admin")
def names(ctx):
    """The whole dictionary, and what in the recipes needs a look: "learned" are foods that were added from a recipe
    without anybody checking, "unknown" are lines that no food could be made out in."""
    spellings: dict[tuple, list[str]] = {}
    for row in ctx.con.execute("SELECT scope, food_id, tag_id, label FROM aliases ORDER BY label"):
        spellings.setdefault((row["scope"], row["food_id"] or row["tag_id"]), []).append(row["label"])
    foods = ctx.all(
        "SELECT f.id, f.name, f.aisle, f.needs_review, t.name AS tag, t.kind AS tag_kind, "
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
        f"WHERE {UNREAD} AND {visible(ctx)} GROUP BY i.name ORDER BY uses DESC, i.name LIMIT 300"
    )
    # A line from a recipe for each learned food, since "side" alone doesn't tell what it came from
    examples = {
        row["food_id"]: row["example"]
        for row in ctx.all(
            "SELECT i.food_id, MIN(i.original) AS example FROM ingredients i JOIN recipes r ON r.id=i.recipe_id "
            f"JOIN foods f ON f.id=i.food_id AND f.needs_review=1 WHERE {visible(ctx)} GROUP BY i.food_id"
        )
    }
    learned = [{**food, "example": examples[food["id"]]} for food in foods if food["id"] in examples]
    learned.sort(key=lambda food: (-food["uses"], food["name"]))
    return {
        "foods": foods,
        "tags": all_tags,
        "learned": learned[:300],
        "unknown": unknown,
        "aisles": sorted({food["aisle"] for food in foods}),
    }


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


def _ingredient_tag(ctx, name, food):
    """The id of the tag with this name, which is made if needed. Without a name, a staple's tag: the food's own name."""
    name = re.sub(r"\s+", " ", name).lower()
    kind = "ingredient" if name else "staple"
    name = name or food
    existing = _check_name(ctx, "tags", name, None)
    if existing:
        return ctx.one("SELECT id FROM tags WHERE name=?", existing)["id"]
    return ctx.con.execute("INSERT INTO tags(name, kind) VALUES(?,?)", (name, kind)).lastrowid


def _take_over(ctx, text, food_id):
    """Give a spelling to a food, together with everything that belongs to a learned food of that name.

    Learned foods were made from a recipe's text without anybody looking (see Vocab.learn), so they give way.
    """
    learned = ctx.one(
        "SELECT f.id, f.tag_id FROM aliases a JOIN foods f ON f.id=a.food_id WHERE a.scope='food' AND a.key=? AND f.needs_review=1 "
        "AND f.id<>?",
        key(text),
        food_id,
    )
    if learned:
        ctx.con.execute("UPDATE list_items SET food_id=? WHERE food_id=?", (food_id, learned["id"]))
        ctx.con.execute("UPDATE OR IGNORE pantry SET food_id=? WHERE food_id=?", (food_id, learned["id"]))
        ctx.con.execute("DELETE FROM foods WHERE id=?", (learned["id"],))
        ctx.con.execute(  # and the tag that was made for it, unless something else has it
            "DELETE FROM tags WHERE id=? AND NOT EXISTS(SELECT 1 FROM foods WHERE tag_id=tags.id) "
            "AND NOT EXISTS(SELECT 1 FROM recipe_tags WHERE tag_id=tags.id AND source='manual')",
            (learned["tag_id"],),
        )
    add_alias(ctx.con, text, food_id=food_id, replace=bool(learned))


@route("/api/names/food", "POST", "admin")
def food_save(ctx):
    """Add a food, or change the one with "id": {"name", "aisle", "tag", "aliases": [other spellings]}.

    Every recipe is updated. If "aliases" is sent, it replaces all the spellings the food had. Without a tag, it is a
    staple. Saving a food that was learned from a recipe also approves it.
    """
    before = upkeep.names_now(ctx.con)
    name = ctx.text("name", 60, "Give the food a name.").lower()
    old = ctx.one("SELECT id, name FROM foods WHERE id=?", as_id(ctx.data.get("id")))
    if ctx.data.get("id") and not old:
        raise Fail("That food was already removed.", 404)
    if not old:  # adding a food that was learned already is the same as approving it
        learned = ctx.all("SELECT id, name FROM foods WHERE needs_review=1")
        old = next((food for food in learned if key(food["name"]) == key(name)), None)
    aisle, tag = ctx.text("aisle", 40) or "Other", _ingredient_tag(ctx, ctx.text("tag", 50), name)
    clash = _check_name(ctx, "foods", name, old["id"] if old else None)
    if clash:
        raise Fail(f"“{clash}” is already in the list.")
    if old:
        food_id = old["id"]
        ctx.con.execute(
            "UPDATE foods SET name=?, aisle=?, tag_id=?, needs_review=0 WHERE id=?",
            (name, aisle, tag, food_id),
        )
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
                "WHERE a.scope='food' AND a.key=? AND a.food_id<>? AND f.needs_review=0",
                key(label),
                food_id,
            )
            if taken:
                raise Fail(f"“{label}” already means {taken['name']}. Remove it there first.")
            _take_over(ctx, label, food_id)
    if old and old["name"] != name:
        add_alias(ctx.con, old["name"], food_id=food_id)  # recipes that use the old name still match
    add_alias(ctx.con, name, food_id=food_id, replace=True)
    upkeep.catch_up(ctx.con, before)
    return {"id": food_id}


@route("/api/names/alias", "POST", "admin")
def alias_add(ctx):
    """Teach another way of writing a food: {"text": "gochugaru", "food": "red pepper flakes"}."""
    before = upkeep.names_now(ctx.con)
    food = ctx.one("SELECT id FROM foods WHERE name=?", ctx.text("food", 60))
    if not food:
        raise Fail("Choose a food from the list.")
    text = ctx.text("text", 80, "Type the other name.")
    if not key(text):
        raise Fail("Use a name with letters in it.")
    _take_over(ctx, text, food["id"])
    add_alias(ctx.con, text, food_id=food["id"], replace=True)
    upkeep.catch_up(ctx.con, before)


@route("/api/names/learned", "POST", "admin")
def learned_approve(ctx):
    """Approve foods that were learned from recipes as they are: {"ids": [...]}. Nothing else changes, so it is quick."""
    ids = ctx.ids("ids", 2000)
    marks = ",".join("?" * len(ids))
    tags = f"SELECT tag_id FROM foods WHERE id IN ({marks})"
    ctx.con.execute(f"UPDATE tags SET needs_review=0 WHERE id IN ({tags})", ids)
    done = ctx.con.execute(f"UPDATE foods SET needs_review=0 WHERE needs_review=1 AND id IN ({marks})", ids)
    return {"approved": done.rowcount}


@route("/api/names/not-food", "POST", "admin")
def not_food(ctx):
    """Say that a word in the ingredients isn't a food, such as a heading: {"text"}. It is no longer listed to check."""
    text = ctx.text("text", 80, "Type the word.")
    if not key(text):
        raise Fail("Use a name with letters in it.")
    if ctx.one("SELECT 1 FROM aliases WHERE scope='food' AND key=? AND food_id IS NOT NULL", key(text)):
        raise Fail(f"“{text}” is the name of a food.")
    ctx.con.execute(
        "INSERT OR REPLACE INTO aliases(key, scope, food_id, tag_id, label) VALUES(?, 'food', NULL, NULL, ?)",
        (key(text), text),
    )


@route("/api/names/food/{id:int}", "DELETE", "admin")
def food_delete(ctx):
    """Remove a food. Ingredients that were it keep the text they were written with.

    Removing one that was learned from a recipe says that it isn't a food, so it isn't learned again. Any other name
    is, as soon as a recipe has it.
    """
    before = upkeep.names_now(ctx.con)
    food = ctx.one("SELECT name, needs_review FROM foods WHERE id=?", ctx.path["id"])
    ctx.con.execute("DELETE FROM foods WHERE id=?", (ctx.path["id"],))
    if food and food["needs_review"]:
        ctx.con.execute(
            "INSERT OR REPLACE INTO aliases(key, scope, food_id, tag_id, label) VALUES(?, 'food', NULL, NULL, ?)",
            (key(food["name"]), food["name"]),
        )
    upkeep.catch_up(ctx.con, before)


TAG_KINDS = (*FOOD_KINDS, "course", "cuisine", "diet", "method", "occasion", "other")


@route("/api/names/tag", "POST", "admin")
def tag_save(ctx):
    """Add a tag, or change the one with "id": {"name", "kind"}, or {"merge_into": "another tag"}.

    Saving a tag also approves it, if a member made it. The old word always keeps leading to the tag.
    """
    before = upkeep.names_now(ctx.con)
    tag = ctx.one("SELECT * FROM tags WHERE id=?", as_id(ctx.data.get("id")))
    if ctx.data.get("id") and not tag:
        raise Fail("That tag was already removed.", 404)
    if ctx.data.get("merge_into"):
        _merge_tag(ctx, tag, ctx.one("SELECT * FROM tags WHERE name=?", ctx.text("merge_into", 50)))
        upkeep.catch_up(ctx.con, before)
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
    upkeep.catch_up(ctx.con, before)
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
    before = upkeep.names_now(ctx.con)
    ctx.con.execute("DELETE FROM tags WHERE id=?", (ctx.path["id"],))
    upkeep.catch_up(ctx.con, before)


# --- backups -------------------------------------------------------------------------------------


def add_picture(archive, image_id):
    """Put the files of a picture in a backup."""
    for size in images.SIZES:
        try:
            archive.write(images.path(image_id, size), f"images/{image_id}.{size}.webp")  # already compressed
        except FileNotFoundError:  # deleted since the list was made
            continue


def make_backup(destination: Path, pictures=True):
    """Write one zip with the database, every picture and an update of the food tables. Works while the site is in use.

    pictures: False leaves those out, which makes the file many times smaller

    Sign-ins, invitations, the AI key and the secrets for mail are left out, so a lost backup can't be used to get in anywhere. Passwords are in
    it, but only as hashes.
    """
    with tempfile.TemporaryDirectory(dir=config.DATA_DIR) as folder:
        copy = Path(folder) / "ladle.db"
        source, target = db.connect(), sqlite3.connect(copy)
        try:
            source.backup(target)  # a consistent copy, even if someone is saving at this moment
            target.execute("PRAGMA journal_mode=DELETE")  # everything in one file
            target.execute("DELETE FROM sessions")
            target.execute("DELETE FROM links")
            target.execute(
                f"DELETE FROM settings WHERE key IN ({','.join('?' * len(db.SECRETS))})", db.SECRETS
            )
            target.commit()
            target.execute("VACUUM")  # otherwise deleted text stays readable in the file
        finally:
            source.close()
            target.close()
        # A name of its own: two at the same moment would otherwise write into one file, and leave a damaged backup
        unfinished = destination.with_name(f"{destination.stem}.{secrets.token_hex(4)}.part")
        with zipfile.ZipFile(unfinished, "w") as archive:
            archive.write(copy, "ladle.db", zipfile.ZIP_DEFLATED)
            archive.writestr("about.json", json.dumps({"version": VERSION, "pictures": bool(pictures)}))
            for image_id in (
                sorted({f.name.split(".")[0] for f in config.IMAGE_DIR.glob("*.webp")}) if pictures else ()
            ):
                add_picture(archive, image_id)
            for file in sorted(data.folder("current").glob("*")) if data.about() else ():  # see databases.py
                archive.write(file, "databases/" + file.name, zipfile.ZIP_DEFLATED)
        unfinished.replace(destination)  # so a half-written file never looks like a backup


def restore_backup(source: Path):
    """Replace everything with a backup. Only while the app is stopped. See restore.py.

    Returns how many pictures are missing afterwards. Pictures that are here stay, so a backup without them loses none
    on the machine it was made on.
    """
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
        current = data.folder("current")
        shutil.rmtree(current.parent, ignore_errors=True)
        for name in (*data.FILES, data.ABOUT):
            if f"databases/{name}" in files:
                current.mkdir(parents=True, exist_ok=True)
                (current / name).write_bytes(archive.read(f"databases/{name}"))
        about = json.loads(archive.read("about.json")) if "about.json" in files else {}
    return forget_lost_pictures() if about.get("pictures") is False else 0


def forget_lost_pictures():
    """Forget pictures of which the files aren't here, so that they can be fetched from the web again. For after a backup
    without pictures was put back, and for files that were lost. Returns how many of them were on a recipe."""
    with contextlib.closing(sqlite3.connect(config.DB_PATH)) as con, con:
        rows = con.execute("SELECT id, recipe_id FROM images").fetchall()
        lost = [row for row in rows if not images.path(row[0]).exists()]
        con.executemany("DELETE FROM images WHERE id=?", [(image_id,) for image_id, _ in lost])
        con.executemany("UPDATE recipes SET looked_at='' WHERE id=?", [(recipe_id,) for _, recipe_id in lost])
    return sum(recipe_id is not None for _, recipe_id in lost)  # the others weren't saved with a recipe yet


@route("/api/backup", need="admin")
def backup(ctx):
    """Make a backup of everything now and download it. ?pictures=0 leaves the pictures out. See also /api/backup/part."""
    now, pictures = datetime.now(), ctx.query.get("pictures") != "0"
    file = config.DATA_DIR / f"download-{now:%Y%m%d%H%M%S%f}.zip"
    make_backup(file, pictures)
    clean_up = BackgroundTask(file.unlink, missing_ok=True)  # after it has been sent
    name = f"ladle-backup-{now:%Y-%m-%d}{'' if pictures else '-no-pictures'}.zip"
    return FileResponse(file, filename=name, background=clean_up)


# --- upkeep --------------------------------------------------------------------------------------

DAY = 86400  # seconds


def housekeeping():
    """Daily upkeep: a backup, and removing what was left behind. Called every hour; does no harm if repeated.

    Each part goes on when another one fails. A full disk must not also keep the site from saying so.
    """
    for part in (nightly_backup, databases.tidy, _remove_leftovers, care.daily):
        try:
            part()
        except Exception:
            log.exception("Part of the daily upkeep failed")


one_backup = threading.Lock()  # held while the nightly backup is made
BEFORE_REBUILD = "before-rebuild.zip"  # what a full rebuild keeps to go back to, without pictures


def nightly_backup(look=False):
    """Make today's backup, try it out, and remove the ones that are older than what is kept.

    If the new one turns out to be damaged, the older ones stay, because one of them may be needed.

    look: also try out the one that is there from today, and make it again if it is damaged
    """
    if config.KEEP_BACKUPS <= 0:
        return
    with one_backup:  # whoever comes second finds that it was made
        file = config.BACKUP_DIR / f"ladle-{datetime.now():%Y-%m-%d}.zip"
        if file.exists() and not (look and _is_damaged(file)):
            return
        with db.session() as con:
            pictures = db.get_settings(con)["backup_pictures"]
        make_backup(file, pictures)
        if _is_damaged(file):
            return
        for old in sorted(config.BACKUP_DIR.glob("ladle-*.zip"))[: -config.KEEP_BACKUPS]:
            old.unlink()


def _is_damaged(file):
    """Whether a backup can't be restored. The log says why."""
    try:
        care.check_backup(file)
    except Fail as e:
        log.error("This backup can't be used: %s", e)
        return True
    return False


def _remove_leftovers():
    """Remove files that nothing uses any more, a day after they were made."""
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
    # Files in the import queue that no item needs any more
    with db.session() as con:
        waiting = {row["file"] for row in con.execute("SELECT file FROM import_queue WHERE file<>''")}
        busy = con.execute("SELECT 1 FROM import_queue WHERE kind='recipe' AND file<>''").fetchone()
        if not con.execute("SELECT 1 FROM jobs WHERE state='running' AND kind='restore'").fetchone():
            leftovers += config.DATA_DIR.glob("restore-*.zip")  # a backup that somebody looked into
    # The copy of the database that a backup is made from, when the power went in the middle of it
    for folder in config.DATA_DIR.glob("tmp*"):
        if folder.is_dir() and time.time() - folder.stat().st_mtime > DAY:
            shutil.rmtree(folder, ignore_errors=True)
    leftovers += [
        f
        for f in config.QUEUE_DIR.glob("*")
        if f.name not in waiting and not (busy and f.name[:8] == "picture-")
    ]
    for path in leftovers:
        if time.time() - path.stat().st_mtime > DAY:
            path.unlink(missing_ok=True)
