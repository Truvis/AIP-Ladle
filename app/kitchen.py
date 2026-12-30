"""Planning and shopping: the calendar, shopping lists, the pantry and collections.

The calendar, lists and pantry belong to a household, so everybody in it sees the same ones. Collections belong
to a person.
"""

import json
import re
import secrets
from datetime import date, datetime, timedelta, timezone

from starlette.responses import Response

from .ingredients import UNIT_WORDS, UNITS, VOL, WEIGHT, add_amounts, every_food, parse_block, read_line, tidy
from .nutrition import weigh
from .recipes import get_visible, visible
from .vocab import Vocab, key
from .web import Fail, as_id, as_number, route

MEALS = ("breakfast", "lunch", "dinner", "snack")
MOST_PICKS = 200  # recipes to plan or shop for in one go
MOST_ITEMS = 5000  # things to put on a list in one go


def _day(value):
    """A date from a request, as YYYY-MM-DD."""
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError as e:
        raise Fail("Choose a date.") from e


# --- calendar ------------------------------------------------------------------------------------


# What the people of a household can all see
FEED = "(r.visibility<>'private' OR (r.household_only=1 AND r.household_id=p.household_id))"


def _entries(ctx, household, start, end):
    """The calendar from one day to another, both included.

    Someone may plan their own private recipe on the shared calendar. Others then see that something is
    planned, but not what: the condition below is repeated for every column that would give it away.
    """
    allowed = visible(ctx) if ctx.user else FEED  # the calendar feed has no user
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
    entries = _entries(ctx, ctx.hid, _day(ctx.query.get("from")), _day(ctx.query.get("to")))
    typed = [entry for entry in entries if not entry["recipe_id"]]
    vocab = Vocab(ctx.con) if typed else None
    for entry in typed:
        entry["foods"] = [food["name"] for food in idea_foods(vocab, entry["title"])]
    return {"entries": entries}


def idea_foods(vocab, title):
    """The foods in a typed calendar entry: "chicken + rice" gives both, "Taco night" none.

    With them the calendar can offer recipes that use these foods, and a shopping list knows what to get.
    """
    found = []
    for piece in re.split(r"\s*(?:\+|&|,|/|\band\b|\bwith\b)\s*", title, flags=re.I):
        if re.match(r"left-?over", piece, re.I):  # it is there already, so there is nothing to get
            continue
        for food in vocab.exactly(piece) or []:
            if food not in found:
                found.append(food)
    return found


# Things to plan without a recipe, for people who want to know roughly what is for dinner.
USUAL_IDEAS = (
    "chicken + rice",
    "salmon + vegetables",
    "steak + potatoes",
    "pasta + salad",
    "soup + bread",
    "tacos",
    "stir-fry",
    "pizza",
    "burgers",
    "breakfast for dinner",
    "leftovers",
    "eating out",
)
# For putting one together from pieces
IDEA_PARTS = {
    "Main": "chicken, beef, ground beef, steak, pork chops, sausage, salmon, shrimp, white fish, eggs, tofu, beans",
    "Side": "rice, pasta, potatoes, sweet potatoes, noodles, quinoa, bread, tortillas, couscous",
    "Vegetable": "salad, broccoli, green beans, carrots, asparagus, spinach, peppers, corn, zucchini, mixed vegetables",
}


@route("/api/plan/ideas", need="user")
def plan_ideas(ctx):
    """What to offer for a calendar entry without a recipe: what this household typed before, the usual ideas, and
    pieces to put one together from."""
    recent = ctx.all(
        "SELECT MAX(title) AS title, COUNT(*) AS times FROM plan WHERE household_id=? AND recipe_id IS NULL AND title<>'' "
        "GROUP BY LOWER(title) ORDER BY COUNT(*) DESC, MAX(id) DESC LIMIT 12",
        ctx.hid,
    )
    mine = [row["title"] for row in recent]
    known = {title.lower() for title in mine}
    return {
        "recent": mine,
        "usual": [title for title in USUAL_IDEAS if title not in known],
        "parts": {name: foods.split(", ") for name, foods in IDEA_PARTS.items()},
    }


@route("/api/plan", "POST", "user")
def plan_add(ctx):
    """Add to the calendar: {"entries": [{"day", "meal", "recipe_id" or "title", "servings", "note", "made"}]}."""
    ids, entries = [], ctx.items("entries")
    if len(entries) > MOST_PICKS:
        raise Fail(f"That's {len(entries)}. Plan up to {MOST_PICKS} at a time.")
    for entry in entries:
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
    """Change an entry. Send only what changes: day, meal, title (without a recipe), note, servings or made."""
    entry = ctx.one("SELECT * FROM plan WHERE id=? AND household_id=?", ctx.path["id"], ctx.hid)
    if not entry:
        raise Fail("That entry is no longer on the calendar.", 404)
    data = ctx.data
    if "day" in data:
        entry["day"] = _day(data["day"])
    if data.get("meal") in MEALS:
        entry["meal"] = data["meal"]
    if ctx.text("title", 200) and not entry["recipe_id"]:
        entry["title"] = ctx.text("title", 200)
    if "note" in data:
        entry["note"] = ctx.text("note", 500)
    if "servings" in data:
        entry["servings"] = as_number(data["servings"])
    if "made" in data:
        entry["made"] = int(bool(data["made"]))
    ctx.con.execute(
        "UPDATE plan SET day=?, meal=?, title=?, note=?, servings=?, made=? WHERE id=?",
        (
            entry["day"],
            entry["meal"],
            entry["title"],
            entry["note"],
            entry["servings"],
            entry["made"],
            entry["id"],
        ),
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


def _needed(ctx, picks):
    """Add up the ingredients of several recipes, as {food id or name: item for a list}.

    picks: [{"id", "servings"}], or "scale" instead of servings for a recipe that doesn't say what it serves. The same
           recipe may be there twice. {"title": "chicken + rice"} is a calendar idea, which needs some of each.
    """
    items: dict = {}

    def add(row, amounts, source):
        """Add one food with its amounts."""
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
        for qty, unit in amounts:
            add_amounts(item["amounts"], qty, unit)
        if source and source not in item["sources"]:
            item["sources"].append(source)

    if len(picks) > MOST_PICKS:
        raise Fail(f"That's {len(picks)} recipes. Shop for up to {MOST_PICKS} at a time.")
    for pick in picks:
        if not isinstance(pick, dict):
            continue
        if not pick.get("id"):
            for food in idea_foods(Vocab(ctx.con), str(pick.get("title") or "")):
                add({"food_id": food["id"], "food": food["name"], "aisle": food["aisle"]}, [], None)
            continue
        recipe = get_visible(ctx, pick["id"])
        wanted = as_number(pick.get("servings"))
        if wanted and recipe["servings"]:
            factor = wanted / recipe["servings"]
        else:
            factor = as_number(pick.get("scale")) or 1
        # Other people on the list only get to see the names of recipes they may read.
        is_ours = recipe["household_only"] and recipe["household_id"] == ctx.hid
        shown = recipe["visibility"] != "private" or is_ours
        source = {"id": recipe["id"], "title": recipe["title"] if shown else ""}
        for row in ctx.all(
            "SELECT i.*, f.name AS food, f.aisle FROM ingredients i LEFT JOIN foods f ON f.id=i.food_id "
            "WHERE recipe_id=? AND part<>'or' ORDER BY pos, i.id",
            recipe["id"],
        ):
            if row["food"] == "water":
                continue
            quantity, unit = row["qty_max"] or row["qty"], row["unit"]  # for "3-4 cloves", buy enough
            if not quantity:  # "a small wedge of cabbage (about 2 cups)", "juice of 2 limes"
                quantity, unit = row["alt_qty"], row["alt_unit"]
            add(row, [(quantity * factor, unit)] if quantity else [], source)
    return items


def combine(ctx, picks):
    """What has to be bought for several recipes. See _needed() for what to send.

    Returns one item for each food: name, food_id, aisle, amounts, sources (the recipes), and what the pantry says:
    "in_pantry" when there is enough, "have" with how much there is, and "unsure" when the two can't be compared.
    What the pantry has some of is already taken off the amounts.
    """
    shelf, items = _pantry(ctx), _needed(ctx, picks)
    for item in items.values():
        _take_from_pantry(item, shelf.get(item["food_id"]))
        item["amounts"] = tidy(item["amounts"])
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
    if len(items) > MOST_ITEMS:
        raise Fail(f"That's too much for one list. Add up to {MOST_ITEMS:,} things at a time.")
    added = 0
    for item in items:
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
    found = every_food(parse_block(lines, Vocab(ctx.con)))
    items = [_typed_item(item) for item in found if item["part"] != "or"]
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
#
# Each food is there once, with how much of it is left. No amount means "always there", such as salt. An amount can be
# in anything: 2 lb, 3 cans, 6 servings. To compare that with what a recipe needs, both are weighed: with the food's
# usual weights (see nutrition.py), or with what the person said one can or one serving holds.

PANTRY_COLUMNS = "qty, unit, pack_qty, pack_unit, serving_qty, serving_unit, expires, note"
PACKAGES = ("can", "jar", "package", "bag", "box", "bottle", "carton", "container")
SERVING = "serving"


def _unit(value):
    """A standard unit from what somebody typed or chose, or "" for things that are counted."""
    text = str(value or "").strip().lower().rstrip(".")
    return SERVING if text in (SERVING, "servings") else UNITS.get(text, "")


def _pantry(ctx):
    """The household's pantry as {food id: row}, with "servings": how many servings are left, if that can be told."""
    rows = ctx.all(
        f"SELECT f.id, f.name, f.aisle, t.name AS tag, {PANTRY_COLUMNS} FROM pantry p JOIN foods f ON f.id=p.food_id "
        "LEFT JOIN tags t ON t.id=f.tag_id WHERE p.household_id=? ORDER BY f.name",
        ctx.hid,
    )
    for row in rows:
        row["servings"] = _servings_left(row)
    return {row["id"]: row for row in rows}


def _weigh(row, qty, unit):
    """What an amount of a food in the pantry weighs in grams, going by the person's own measures first."""
    if unit == SERVING:
        return _weigh(row, qty * row["serving_qty"], row["serving_unit"]) if row["serving_qty"] else None
    if row["pack_qty"] and (unit in PACKAGES or (unit == "" and row["unit"] in PACKAGES)):
        return weigh(row["name"], row["tag"], qty * row["pack_qty"], row["pack_unit"])
    return weigh(row["name"], row["tag"], qty, unit)


def _as_much_as(row, qty, unit, other):
    """An amount of a food in another unit, or None: 2 cans of 14 oz are 28 "oz"."""
    if unit == other:
        return qty
    for table in (VOL, WEIGHT):
        if unit in table and other in table:
            return qty * table[unit] / table[other]
    total, one = _weigh(row, qty, unit), _weigh(row, 1, other)
    return total / one if total is not None and one else None


def _servings_left(row):
    """How many servings are left of something in the pantry, to a tenth. None if that can't be told."""
    if row["qty"] is None or not (row["serving_qty"] or row["unit"] == SERVING):
        return None
    left = _as_much_as(row, row["qty"], row["unit"], SERVING)
    return None if left is None else round(left, 1)


def _take_from_pantry(item, row):
    """Take what is at home off an item for the shopping list.

    Sets "in_pantry" when nothing has to be bought, and "have" to what is there. What is missing stays in "amounts".
    """
    item["in_pantry"], item["have"] = False, None
    if not row:
        return
    if row["qty"] is None:
        item["in_pantry"] = True
        return
    item["have"] = {"qty": row["qty"], "unit": row["unit"]}
    if not row["qty"]:
        return
    needed = [_as_much_as(row, amount["qty"], amount["unit"], row["unit"]) for amount in item["amounts"]]
    if None in needed:  # "2 bunches" and "300 ml" say nothing about each other, so the person has to look
        item["in_pantry"], item["unsure"] = True, True
        return
    total = sum(needed)
    if total <= row["qty"] * 1.02:  # a teaspoon more or less isn't worth a trip to the shop
        item["in_pantry"] = True
        return
    share = 1 - row["qty"] / total
    item["amounts"] = [{**amount, "qty": amount["qty"] * share} for amount in item["amounts"]]


@route("/api/pantry", need="user")
def pantry(ctx):
    """What this household has: each food with its amount, what a package and a serving hold, and servings left."""
    return {"foods": list(_pantry(ctx).values()), "units": [*UNIT_WORDS, SERVING]}


def _put_in_pantry(ctx, food_id, qty=None, unit="", bought=False):
    """Add some of a food. An amount is added to what is there, in the unit that is there if they can be compared.

    bought: whether it comes from a shopping list. Then what the person said about the pantry stays: something that is
            always there still is, and "5 lb" isn't replaced by "1 bag" because nobody knows what a bag holds. What is
            typed in the pantry itself does replace it.

    Returns whether it could be put there.
    """
    row = _pantry(ctx).get(food_id)
    if not row:
        ctx.con.execute(
            "INSERT INTO pantry(household_id, food_id, qty, unit) VALUES(?,?,?,?)",
            (ctx.hid, food_id, qty, unit),
        )
        return True
    if qty is None or (bought and row["qty"] is None):
        return True  # it is there already
    if row["qty"]:
        more = _as_much_as(row, qty, unit, row["unit"])
        if more is None and bought:
            return False
        qty, unit = (row["qty"] + more, row["unit"]) if more is not None else (qty, unit)
    ctx.con.execute(
        "UPDATE pantry SET qty=?, unit=? WHERE household_id=? AND food_id=?",
        (round(qty, 3), unit, ctx.hid, food_id),
    )
    return True


@route("/api/pantry", "POST", "user")
def pantry_set(ctx):
    """Add foods as they are typed, {"add": "2 lb rice, 3 cans black beans, salt"}, or take one off, {"remove": 12}.

    Returns the names that were added and what no food could be made out in.
    """
    if ctx.data.get("remove"):
        food_id = as_id(ctx.data["remove"])
        ctx.con.execute("DELETE FROM pantry WHERE household_id=? AND food_id=?", (ctx.hid, food_id))
        return {"added": [], "unknown": []}
    vocab, added, unknown = Vocab(ctx.con), [], []
    for typed in re.split(r",(?!\d)|\n", ctx.text("add", 5000)):
        for item in every_food(parse_block([typed], vocab)):
            vocab.learn(ctx.con, item)
            if not item["food_id"]:
                unknown.append(typed.strip())
            elif item["part"] != "or":
                servings = re.match(r"servings?\b\s*(?:of\s+)?(.*)", item["rest"], re.I)
                _put_in_pantry(ctx, item["food_id"], item["qty"], SERVING if servings else item["unit"])
                if item["alt_qty"] and item["unit"] in PACKAGES and item["qty"]:  # "2 (14 oz) cans tomatoes"
                    ctx.con.execute(
                        "UPDATE pantry SET pack_qty=?, pack_unit=? WHERE household_id=? AND food_id=?",
                        (item["alt_qty"] / item["qty"], item["alt_unit"], ctx.hid, item["food_id"]),
                    )
                added.append(item["food"])
    return {"added": added, "unknown": unknown}


@route("/api/pantry/{id:int}", "PATCH", "user")
def pantry_edit(ctx):
    """Change what is known about a food in the pantry. Send only what changes:

    qty, unit                  how much there is. qty null means it is always there, 0 that it has run out.
    pack_qty, pack_unit        what one can, bag or box holds
    serving_qty, serving_unit  what one serving is
    expires, note
    """
    row = _pantry(ctx).get(ctx.path["id"])
    if not row:
        raise Fail("That isn't in the pantry any more.", 404)
    data = ctx.data
    for name in ("qty", "pack_qty", "serving_qty"):
        if name in data:
            row[name] = 0.0 if data[name] in (0, "0") and name == "qty" else as_number(data[name], 1_000_000)
    for name in ("unit", "pack_unit", "serving_unit"):
        if name in data:
            row[name] = _unit(data[name])
    if row["pack_unit"] in (*PACKAGES, SERVING) or row["serving_unit"] == SERVING:
        raise Fail("Describe a package or serving with a weight or volume, such as 14 oz or ½ cup.")
    if "expires" in data:
        row["expires"] = _day(data["expires"]) if data["expires"] else ""
    if "note" in data:
        row["note"] = ctx.text("note", 200)
    columns = PANTRY_COLUMNS.split(", ")
    ctx.con.execute(
        f"UPDATE pantry SET {', '.join(f'{column}=?' for column in columns)} WHERE household_id=? AND food_id=?",
        (*(row[column] for column in columns), ctx.hid, row["id"]),
    )
    return {"food": _pantry(ctx)[row["id"]]}


@route("/api/pantry/use", "POST", "user")
def pantry_use(ctx):
    """Take what a recipe used out of the pantry: {"id", "servings"}. Foods without an amount stay as they are.

    Returns what changed as [{"id", "name", "before", "after", "unit"}], so that it can be undone.
    """
    shelf, changes = _pantry(ctx), []
    for item in _needed(ctx, [ctx.data]).values():
        row = shelf.get(item["food_id"])
        if not row or not row["qty"]:
            continue
        used = [_as_much_as(row, amount["qty"], amount["unit"], row["unit"]) for amount in item["amounts"]]
        total = sum(amount for amount in used if amount)
        if total:
            left = round(max(0.0, row["qty"] - total), 3)
            left = 0.0 if left < row["qty"] * 0.01 else left  # crumbs
            ctx.con.execute(
                "UPDATE pantry SET qty=? WHERE household_id=? AND food_id=?", (left, ctx.hid, row["id"])
            )
            change = {
                "id": row["id"],
                "name": row["name"],
                "before": row["qty"],
                "after": left,
                "unit": row["unit"],
            }
            changes.append(change)
    return {"changes": changes}


@route("/api/lists/{id:int}/to-pantry", "POST", "user")
def list_to_pantry(ctx):
    """Put everything that is checked off on a list into the pantry, and take it off the list.

    "kept" stays on the list: no food could be made out in it, or its amount can't be added to what is there, such as "1 bag"
    to "5 lb".
    """
    found = _get_list(ctx, ctx.path["id"])
    vocab, names, kept = Vocab(ctx.con), [], []
    for row in ctx.all("SELECT * FROM list_items WHERE list_id=? AND checked=1", found["id"]):
        food_id = row["food_id"]
        if not food_id:
            item = read_line(row["name"], vocab)
            vocab.learn(ctx.con, item)
            food_id = item["food_id"]
        if not food_id:
            kept.append(row["name"])
            continue
        amounts = json.loads(row["amounts"]) or [{"qty": None, "unit": ""}]
        left = [one for one in amounts if not _put_in_pantry(ctx, food_id, one["qty"], one["unit"], True)]
        if left:
            kept.append(row["name"])
            ctx.con.execute("UPDATE list_items SET amounts=? WHERE id=?", (json.dumps(left), row["id"]))
            continue
        names.append(row["name"])
        ctx.con.execute("DELETE FROM list_items WHERE id=?", (row["id"],))
    _changed(ctx, found["id"])
    return {"added": names, "kept": kept}


# --- collections ---------------------------------------------------------------------------------


@route("/api/collections")
def collections(ctx):
    """Your own collections and everyone's public ones, with a count and up to three pictures of each.

    Counts and pictures only cover recipes this visitor may see. With ?recipe=12, "has" says whether that one is in it.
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
        if ctx.query.get("recipe"):
            inside = "SELECT 1 FROM collection_recipes WHERE collection_id=? AND recipe_id=?"
            collection["has"] = bool(ctx.one(inside, collection["id"], as_id(ctx.query["recipe"])))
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
