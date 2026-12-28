"""Planning and shopping: the calendar, shopping lists, the pantry and collections.

The calendar, lists and pantry belong to a household, so everybody in it sees the same ones. Collections belong
to a person.
"""

import json
import re
import secrets
from datetime import date, datetime, timedelta, timezone

from starlette.responses import Response

from .ingredients import add_amounts, parse_block, tidy
from .recipes import get_visible, visible
from .vocab import Vocab, key
from .web import Fail, as_id, as_number, route

MEALS = ("breakfast", "lunch", "dinner", "snack")


def _day(value):
    """A date from a request, as YYYY-MM-DD."""
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError as e:
        raise Fail("Choose a date.") from e


# --- calendar ------------------------------------------------------------------------------------


def _entries(ctx, household, start, end):
    """The calendar from one day to another, both included.

    Someone may plan their own private recipe on the shared calendar. Others then see that something is
    planned, but not what: the condition below is repeated for every column that would give it away.
    """
    allowed = visible(ctx) if ctx.user else "r.visibility<>'private'"  # the calendar feed has no user
    return ctx.all(
        f"""SELECT p.id, p.day, p.meal, p.note, p.servings, p.made, u.display_name AS by,
        CASE WHEN r.id IS NULL THEN p.title WHEN {allowed} THEN r.title ELSE 'Private recipe' END AS title,
        CASE WHEN {allowed} THEN r.id END AS recipe_id,
        CASE WHEN {allowed} THEN (SELECT id FROM images i WHERE i.recipe_id=r.id ORDER BY pos LIMIT 1) END AS image,
        CASE WHEN {allowed} THEN r.total_min END AS total_min
        FROM plan p LEFT JOIN recipes r ON r.id=p.recipe_id LEFT JOIN users u ON u.id=p.user_id
        WHERE p.household_id=? AND p.day BETWEEN ? AND ?
        ORDER BY p.day, CASE p.meal WHEN 'breakfast' THEN 0 WHEN 'lunch' THEN 1 WHEN 'dinner' THEN 2 ELSE 3 END, p.id""",
        household,
        start,
        end,
    )


@route("/api/plan", need="user")
def plan(ctx):
    """The household's calendar, ?from=2026-12-01&to=2026-12-31."""
    return {"entries": _entries(ctx, ctx.hid, _day(ctx.query.get("from")), _day(ctx.query.get("to")))}


@route("/api/plan", "POST", "user")
def plan_add(ctx):
    """Add to the calendar: {"entries": [{"day", "meal", "recipe_id" or "title", "servings", "note", "made"}]}."""
    ids = []
    for entry in ctx.items("entries")[:100]:
        if not isinstance(entry, dict):
            raise Fail("That request couldn't be read.")
        recipe_id, title = None, str(entry.get("title") or "").strip()[:200]
        if entry.get("recipe_id"):
            recipe_id = get_visible(ctx, entry["recipe_id"])["id"]
            title = ""  # the recipe's own name is used, so a new name shows up here too
        elif not title:
            raise Fail("Choose a recipe or type what you're having.")
        row = ctx.con.execute(
            "INSERT INTO plan(household_id, user_id, day, meal, recipe_id, title, note, servings, made) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (
                ctx.hid,
                ctx.uid,
                _day(entry.get("day")),
                entry.get("meal") if entry.get("meal") in MEALS else "dinner",
                recipe_id,
                title,
                str(entry.get("note") or "").strip()[:500],
                as_number(entry.get("servings")),
                int(bool(entry.get("made"))),
            ),
        )
        ids.append(row.lastrowid)
    if not ids:
        raise Fail("Nothing was chosen.")
    return {"ids": ids}


@route("/api/plan/{id:int}", "PATCH", "user")
def plan_edit(ctx):
    """Change an entry. Send only what changes: day, meal, note, servings or made."""
    entry = ctx.one("SELECT * FROM plan WHERE id=? AND household_id=?", ctx.path["id"], ctx.hid)
    if not entry:
        raise Fail("That entry is no longer on the calendar.", 404)
    data = ctx.data
    if "day" in data:
        entry["day"] = _day(data["day"])
    if data.get("meal") in MEALS:
        entry["meal"] = data["meal"]
    if "note" in data:
        entry["note"] = ctx.text("note", 500)
    if "servings" in data:
        entry["servings"] = as_number(data["servings"])
    if "made" in data:
        entry["made"] = int(bool(data["made"]))
    ctx.con.execute(
        "UPDATE plan SET day=?, meal=?, note=?, servings=?, made=? WHERE id=?",
        (entry["day"], entry["meal"], entry["note"], entry["servings"], entry["made"], entry["id"]),
    )


@route("/api/plan/{id:int}", "DELETE", "user")
def plan_delete(ctx):
    """Take an entry off the calendar."""
    ctx.con.execute("DELETE FROM plan WHERE id=? AND household_id=?", (ctx.path["id"], ctx.hid))


# --- calendar feed -------------------------------------------------------------------------------


@route("/api/plan/feed", "POST", "user")
def feed_toggle(ctx):
    """Switch the household's calendar address on or off. Switching it on always makes a new one."""
    token = secrets.token_urlsafe(20) if ctx.data.get("on") else None
    ctx.con.execute("UPDATE households SET ical_token=? WHERE id=?", (token, ctx.hid))
    return {"token": token}


def _ics_text(text):
    """Text as the iCalendar format wants it: some characters escaped, and long lines folded."""
    text = re.sub(r"([\\;,])", r"\\\1", str(text)).replace("\r", "").replace("\n", "\\n")
    lines, line = [], ""
    for char in text:
        # A line may be 75 bytes. The rest is for the name in front of it, such as "DESCRIPTION:".
        if len((line + char).encode()) > 60:
            lines.append(line)
            line = ""
        line += char
    return "\r\n ".join([*lines, line])  # a line that starts with a space continues the one before


@route("/calendar/{token}.ics")
def feed(ctx):
    """The calendar in iCalendar form, which phones and computers can subscribe to. The address is the secret."""
    household = ctx.one("SELECT * FROM households WHERE ical_token=?", ctx.path["token"])
    if not household:
        raise Fail("Not found.", 404)
    ctx.user = None  # the same answer for everyone, whoever happens to be signed in
    today = date.today()
    made_at = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Ladle//Meals//EN",
        "X-WR-CALNAME:" + _ics_text(f"Meals, {household['name']}"),
    ]
    start, end = (today - timedelta(90)).isoformat(), (today + timedelta(365)).isoformat()
    for entry in _entries(ctx, household["id"], start, end):
        day = date.fromisoformat(entry["day"])
        lines += [
            "BEGIN:VEVENT",
            f"UID:ladle-{entry['id']}@{household['id']}",  # stays the same, so a change replaces the old event
            "DTSTAMP:" + made_at,
            f"DTSTART;VALUE=DATE:{day:%Y%m%d}",
            f"DTEND;VALUE=DATE:{day + timedelta(1):%Y%m%d}",  # the end isn't included, so this is one day
            "SUMMARY:" + _ics_text(f"{entry['meal'].capitalize()}: {entry['title']}"),
            "TRANSP:TRANSPARENT",  # dinner doesn't make someone "busy" all day
        ]
        if entry["note"]:
            lines.append("DESCRIPTION:" + _ics_text(entry["note"]))
        lines.append("END:VEVENT")
    return Response("\r\n".join([*lines, "END:VCALENDAR", ""]), media_type="text/calendar; charset=utf-8")


# --- shopping lists ------------------------------------------------------------------------------


def combine(ctx, picks):
    """Add up the ingredients of several recipes.

    picks: [{"id", "servings"}], or "scale" instead of servings for a recipe that doesn't say what it serves.
           The same recipe may be there twice.

    Returns one item for each food: name, food_id, aisle, amounts, sources (the recipes) and in_pantry.
    """
    items: dict = {}
    for pick in picks[:60]:
        if not isinstance(pick, dict):
            continue
        recipe = get_visible(ctx, pick.get("id"))
        wanted = as_number(pick.get("servings"))
        if wanted and recipe["servings"]:
            factor = wanted / recipe["servings"]
        else:
            factor = as_number(pick.get("scale")) or 1
        # Other people on the list only get to see the names of recipes they may read.
        source = {"id": recipe["id"], "title": recipe["title"] if recipe["visibility"] != "private" else ""}
        for row in ctx.all(
            "SELECT i.*, f.name AS food, f.aisle FROM ingredients i LEFT JOIN foods f ON f.id=i.food_id "
            "WHERE recipe_id=? ORDER BY pos",
            recipe["id"],
        ):
            if row["food"] == "water":
                continue
            item = items.setdefault(
                row["food_id"] or key(row["name"]),
                {
                    "name": row["food"] or row["name"] or row["original"],
                    "food_id": row["food_id"],
                    "aisle": row["aisle"] or "Other",
                    "amounts": [],
                    "sources": [],
                },
            )
            quantity = row["qty_max"] or row["qty"]  # for "3-4 cloves", buy enough
            add_amounts(item["amounts"], quantity * factor if quantity else None, row["unit"])
            if source not in item["sources"]:
                item["sources"].append(source)
    pantry = {row["food_id"] for row in ctx.all("SELECT food_id FROM pantry WHERE household_id=?", ctx.hid)}
    for item in items.values():
        item["amounts"] = tidy(item["amounts"])
        item["in_pantry"] = item["food_id"] in pantry
    return sorted(items.values(), key=lambda item: (item["aisle"], item["name"]))


def _get_list(ctx, list_id):
    """A list this person may use: any of their household's, except someone else's private one."""
    found = ctx.one(
        "SELECT * FROM lists WHERE id=? AND household_id=? AND (private=0 OR owner_id=?)",
        as_id(list_id),
        ctx.hid,
        ctx.uid,
    )
    if not found:
        raise Fail("That list no longer exists.", 404)
    return found


def _changed(ctx, list_id):
    """Raise a list's version, which is how other devices notice that something changed."""
    ctx.con.execute("UPDATE lists SET version=version+1 WHERE id=?", (list_id,))


def _read_amounts(value):
    """Amounts from a request, added together where they can be."""
    amounts: list[dict] = []
    for amount in value if isinstance(value, list) else []:
        if isinstance(amount, dict):
            unit = amount.get("unit")
            quantity = as_number(amount.get("qty"), 1_000_000)
            add_amounts(amounts, quantity, unit[:20] if isinstance(unit, str) else "")
    return amounts


def _read_sources(value):
    """The recipes an item is for, from a request."""
    return [
        {"id": as_id(source.get("id")), "title": str(source.get("title") or "")[:200]}
        for source in (value if isinstance(value, list) else [])[:60]
        if isinstance(source, dict) and as_id(source.get("id"))
    ]


def _put(ctx, list_id, items):
    """Add items to a list. One that is already there and not checked off yet gets the amounts added to it.

    items: [{"name", "food_id", "aisle", "amounts", "sources"}]; only the name is required.
    """
    waiting = {}  # what is on the list already, by food or by name
    for row in ctx.all("SELECT * FROM list_items WHERE list_id=? AND checked=0", list_id):
        waiting[row["food_id"] or key(row["name"])] = row
    added = 0
    for item in items[:500]:
        name = str(item.get("name") or "").strip()[:120] if isinstance(item, dict) else ""
        if not name:
            continue
        food = ctx.one("SELECT id, aisle FROM foods WHERE id=?", as_id(item.get("food_id")))
        amounts, sources = _read_amounts(item.get("amounts")), _read_sources(item.get("sources"))
        same = waiting.get(food["id"] if food else key(name))
        if same:
            total = json.loads(same["amounts"])
            for amount in amounts:
                add_amounts(total, amount["qty"], amount["unit"])
            known = json.loads(same["sources"])
            known += [source for source in sources if source["id"] not in {old["id"] for old in known}]
            same["amounts"], same["sources"] = json.dumps(tidy(total)), json.dumps(known)
            ctx.con.execute(
                "UPDATE list_items SET amounts=?, sources=? WHERE id=?",
                (same["amounts"], same["sources"], same["id"]),
            )
        else:
            aisle = food["aisle"] if food else str(item.get("aisle") or "Other")[:40]
            row = {
                "food_id": food["id"] if food else None,
                "amounts": json.dumps(tidy(amounts)),
                "sources": json.dumps(sources),
            }
            row["id"] = ctx.con.execute(
                "INSERT INTO list_items(list_id, name, food_id, aisle, amounts, sources) VALUES(?,?,?,?,?,?)",
                (list_id, name, row["food_id"], aisle, row["amounts"], row["sources"]),
            ).lastrowid
            waiting[row["food_id"] or key(name)] = row  # the same thing may come again in this request
        added += 1
    _changed(ctx, list_id)
    return added


@route("/api/lists/preview", "POST", "user")
def list_preview(ctx):
    """What would have to be bought for some recipes, without saving anything. See combine()."""
    return {"items": combine(ctx, ctx.items("recipes"))}


@route("/api/lists", need="user")
def lists(ctx):
    """The household's lists, newest first, each with how much is on it and how much is checked off."""
    return {
        "lists": ctx.all(
            "SELECT l.id, l.name, l.private, l.created_at, COUNT(i.id) AS total, COALESCE(SUM(i.checked),0) AS done "
            "FROM lists l LEFT JOIN list_items i ON i.list_id=l.id "
            "WHERE l.household_id=? AND (l.private=0 OR l.owner_id=?) GROUP BY l.id ORDER BY l.id DESC",
            ctx.hid,
            ctx.uid,
        )
    }


@route("/api/lists", "POST", "user")
def list_create(ctx):
    """Make a list {"name", "private", "items"}, or add items to an existing one {"list_id", "items"}."""
    if ctx.data.get("list_id"):
        list_id = _get_list(ctx, ctx.data["list_id"])["id"]
    else:
        list_id = ctx.con.execute(
            "INSERT INTO lists(household_id, owner_id, name, private) VALUES(?,?,?,?)",
            (ctx.hid, ctx.uid, ctx.text("name", 100) or "Shopping list", int(bool(ctx.data.get("private")))),
        ).lastrowid
    _put(ctx, list_id, ctx.items("items"))
    return {"id": list_id}


@route("/api/lists/{id:int}", need="user")
def list_read(ctx):
    """One list with its items. With ?version=12, answers {"unchanged": true} if that is still the latest."""
    found = _get_list(ctx, ctx.path["id"])
    if ctx.query.get("version") == str(found["version"]):
        return {"unchanged": True}
    found["items"] = ctx.all(
        "SELECT id, name, aisle, food_id, amounts, sources, checked FROM list_items WHERE list_id=? ORDER BY id",
        found["id"],
    )
    for item in found["items"]:
        item["amounts"], item["sources"] = json.loads(item["amounts"]), json.loads(item["sources"])
    found["mine"] = found["owner_id"] == ctx.uid
    return found


@route("/api/lists/{id:int}", "PATCH", "user")
def list_edit(ctx):
    """Change a list: "name", "private" (owner only), "clear_checked": true or "uncheck_all": true."""
    found = _get_list(ctx, ctx.path["id"])
    name, private = ctx.text("name", 100) or found["name"], found["private"]
    if "private" in ctx.data and found["owner_id"] == ctx.uid:
        private = int(bool(ctx.data["private"]))
    ctx.con.execute("UPDATE lists SET name=?, private=? WHERE id=?", (name, private, found["id"]))
    if ctx.data.get("clear_checked"):
        ctx.con.execute("DELETE FROM list_items WHERE list_id=? AND checked=1", (found["id"],))
    if ctx.data.get("uncheck_all"):
        ctx.con.execute("UPDATE list_items SET checked=0 WHERE list_id=?", (found["id"],))
    _changed(ctx, found["id"])


@route("/api/lists/{id:int}", "DELETE", "user")
def list_delete(ctx):
    """Delete a list and everything on it."""
    ctx.con.execute("DELETE FROM lists WHERE id=?", (_get_list(ctx, ctx.path["id"])["id"],))


@route("/api/lists/{id:int}/items", "POST", "user")
def item_add(ctx):
    """Add what was typed by hand, one thing on each line: {"text": "2 lb chicken thighs"}."""
    list_id = _get_list(ctx, ctx.path["id"])["id"]
    lines = ctx.text("text", 5000, "Type something to add.").splitlines()
    items = [_typed_item(item) for item in parse_block(lines, Vocab(ctx.con))]
    return {"added": _put(ctx, list_id, items)}


def _typed_amounts(text, vocab):
    """Read "½ cup + 2 lb cilantro", which is how a list shows two amounts that can't be added together.

    Returns an item for a list, or None when there is nothing in the text.
    """
    *others, last = text.split(" + ")
    parsed = parse_block([last], vocab)
    if not parsed:
        return None
    item = _typed_item(parsed[0])
    first_amounts = []
    for amount in others:  # each is read with the name behind it, because "2" alone isn't an ingredient
        more = parse_block([f"{amount} {item['name']}"], vocab)
        first_amounts += _typed_item(more[0])["amounts"] if more else []
    item["amounts"] = tidy(_read_amounts(first_amounts + item["amounts"]))
    return item


def _typed_item(item):
    """A line read by parse_block(), as an item for a list."""
    return {
        "name": item["food"] or item["rest"],
        "food_id": item["food_id"],
        "amounts": [{"qty": item["qty"], "unit": item["unit"]}] if item["qty"] else [],
    }


@route("/api/lists/{id:int}/items/{item:int}", "PATCH", "user")
def item_edit(ctx):
    """Check an item on or off with "checked", or replace it with "text", typed as in item_add()."""
    list_id = _get_list(ctx, ctx.path["id"])["id"]
    item = ctx.one("SELECT * FROM list_items WHERE id=? AND list_id=?", ctx.path["item"], list_id)
    if not item:
        raise Fail("That item was already removed.", 404)
    if "checked" in ctx.data:
        checked = int(bool(ctx.data["checked"]))
        ctx.con.execute("UPDATE list_items SET checked=? WHERE id=?", (checked, item["id"]))
    text = ctx.text("text", 300)
    new = _typed_amounts(text, Vocab(ctx.con)) if text else None
    if new:
        food = ctx.one("SELECT aisle FROM foods WHERE id=?", new["food_id"] or 0)
        ctx.con.execute(
            "UPDATE list_items SET name=?, food_id=?, aisle=?, amounts=? WHERE id=?",
            (
                new["name"][:120],
                new["food_id"],
                food["aisle"] if food else item["aisle"],
                json.dumps(new["amounts"]),
                item["id"],
            ),
        )
    _changed(ctx, list_id)


@route("/api/lists/{id:int}/items/{item:int}", "DELETE", "user")
def item_delete(ctx):
    """Take one item off a list."""
    list_id = _get_list(ctx, ctx.path["id"])["id"]
    ctx.con.execute("DELETE FROM list_items WHERE id=? AND list_id=?", (ctx.path["item"], list_id))
    _changed(ctx, list_id)


# --- pantry --------------------------------------------------------------------------------------


@route("/api/pantry", need="user")
def pantry(ctx):
    """The foods this household always has."""
    return {
        "foods": ctx.all(
            "SELECT f.id, f.name, f.aisle FROM pantry p JOIN foods f ON f.id=p.food_id WHERE p.household_id=? "
            "ORDER BY f.name",
            ctx.hid,
        )
    }


@route("/api/pantry", "POST", "user")
def pantry_set(ctx):
    """Add foods by name, {"add": "olive oil, rice"}, or take one off by id, {"remove": 12}.

    Only foods in the dictionary can be added. Returns the names that were added and those not recognized.
    """
    if ctx.data.get("remove"):
        food_id = as_id(ctx.data["remove"])
        ctx.con.execute("DELETE FROM pantry WHERE household_id=? AND food_id=?", (ctx.hid, food_id))
        return {"added": [], "unknown": []}
    vocab, added, unknown = Vocab(ctx.con), [], []
    for name in re.split(r"[,\n]", ctx.text("add", 3000)):
        if not name.strip():
            continue
        food = vocab.food_for(name)
        if food:
            ctx.con.execute(
                "INSERT OR IGNORE INTO pantry(household_id, food_id) VALUES(?,?)", (ctx.hid, food["id"])
            )
            added.append(food["name"])
        else:
            unknown.append(name.strip())
    return {"added": added, "unknown": unknown}


# --- collections ---------------------------------------------------------------------------------


@route("/api/collections")
def collections(ctx):
    """Your own collections and everyone's public ones, with a count and up to three pictures of each.

    Counts and pictures only cover recipes this visitor may see.
    """
    if not ctx.user and not ctx.settings["public_browsing"]:
        raise Fail("Sign in to do that.", 401)
    me = ctx.uid or 0
    found = ctx.all(
        f"""SELECT c.id, c.name, c.description, c.visibility, c.owner_id=? AS mine, u.display_name AS owner,
        (SELECT COUNT(*) FROM collection_recipes cr JOIN recipes r ON r.id=cr.recipe_id
         WHERE cr.collection_id=c.id AND {visible(ctx)}) AS count
        FROM collections c JOIN users u ON u.id=c.owner_id WHERE c.owner_id=? OR c.visibility='public'
        ORDER BY c.name COLLATE NOCASE""",
        me,
        me,
    )
    for collection in found:
        pictures = ctx.all(
            "SELECT i.id FROM collection_recipes cr JOIN recipes r ON r.id=cr.recipe_id "
            "JOIN images i ON i.recipe_id=r.id AND i.pos=0 "
            f"WHERE cr.collection_id=? AND {visible(ctx)} LIMIT 3",
            collection["id"],
        )
        collection["images"] = [picture["id"] for picture in pictures]
    return {"collections": found}


def _visibility(ctx, default):
    """A collection's visibility from a request: public or private."""
    wanted = ctx.data.get("visibility")
    return wanted if wanted in ("public", "private") else default


def _add_recipes(ctx, collection_id):
    """Put the recipes in "add" into a collection."""
    for rid in ctx.ids("add"):
        ctx.con.execute(
            "INSERT OR IGNORE INTO collection_recipes(collection_id, recipe_id) VALUES(?,?)",
            (collection_id, get_visible(ctx, rid)["id"]),
        )


@route("/api/collections", "POST", "user")
def collection_create(ctx):
    """Make a collection: {"name", "description", "visibility", "add": [recipe ids]}."""
    name = ctx.text("name", 100, "Give the collection a name.")
    collection_id = ctx.con.execute(
        "INSERT INTO collections(owner_id, name, description, visibility) VALUES(?,?,?,?)",
        (ctx.uid, name, ctx.text("description", 500), _visibility(ctx, "private")),
    ).lastrowid
    _add_recipes(ctx, collection_id)
    return {"id": collection_id}


@route("/api/collections/{id:int}", "PATCH", "user")
def collection_edit(ctx):
    """Change your collection: name, description or visibility, and recipe ids to "add" or "remove"."""
    found = ctx.one("SELECT * FROM collections WHERE id=? AND owner_id=?", ctx.path["id"], ctx.uid)
    if not found:
        raise Fail("Only the person who made this collection can change it.", 403)
    ctx.con.execute(
        "UPDATE collections SET name=?, description=?, visibility=? WHERE id=?",
        (
            ctx.text("name", 100) or found["name"],
            ctx.text("description", 500, default=found["description"]),
            _visibility(ctx, found["visibility"]),
            found["id"],
        ),
    )
    _add_recipes(ctx, found["id"])
    for rid in ctx.ids("remove"):
        ctx.con.execute(
            "DELETE FROM collection_recipes WHERE collection_id=? AND recipe_id=?", (found["id"], rid)
        )


@route("/api/collections/{id:int}", "DELETE", "user")
def collection_delete(ctx):
    """Delete a collection: your own, or a public one for an admin. The recipes in it stay."""
    ctx.con.execute(
        "DELETE FROM collections WHERE id=? AND (owner_id=? OR (visibility='public' AND ?))",
        (ctx.path["id"], ctx.uid, int(ctx.admin)),
    )
