"""What can be used instead of an ingredient, and what that does to the nutrition.

The list starts out as substitutes_seed.txt and is kept in the table "substitutes", where an admin can change it. A recipe
page asks for it only when somebody wants to see it, and what they pick stays in their browser: a substitute is never part
of the recipe, its tags or a shopping list. The search only looks at it when somebody asks for that (recipes.stands_in).

for_items() does the work. For every line of a recipe it says what the line adds in nutrition, and which substitutes there
are with the amount for this recipe. "1 cup butter = 7/8 cup oil" becomes "7 tbsp oil" for "1 stick butter", because amounts
are compared by what they weigh.
"""

import json
import re
import zlib
from functools import cache
from . import collecting, data, nutrition
from .facts import origin
from .ingredients import VOL, WEIGHT, parse_block, read_line
from .recipes import fits, get_visible
from .vocab import Vocab, key
from .web import Fail, route

LONGEST = 200  # letters in any part of a substitute
SPOONFUL = 28  # grams: less than an ounce is measured with a spoon, not weighed
LIQUID = re.compile(
    r"(?:oil|milk|buttermilk|cream|half-and-half|juice|broth|stock|water|vinegar|syrup|honey|molasses|wine|sauce)$",
    re.I,
)


# --- the list ------------------------------------------------------------------------------------


def read_seed(text=None):
    """The built-in list, as (food, words, amount, instead, note) for each food and substitute, in order.

    text: that of another substitutes_seed.txt than the one in use
    """
    out, heads = [], []
    for line in (text or data.path("substitutes_seed.txt").read_text("utf-8")).splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        first, _, last = (part.strip() for part in line.partition("|"))
        if not first.startswith("="):
            names, _, words = (part.strip() for part in first.partition("~"))
            heads = [(name.strip(), words, last) for name in names.split(",")]
            continue
        instead = first.lstrip("= ")
        out += [(food, words, amount, instead, last) for food, words, amount in heads]
    return out


@cache
def backing():
    """Where the built-in substitutes are from, kept in memory. See read_backing()."""
    return read_backing(data.path("substitutes_sources.txt").read_text("utf-8"))


def read_backing(text):
    """The text of substitutes_sources.txt: {(food, substitute): {"charts": [key], "recipes": n, "alike": bool}}.

    charts:  the published lists that have it, by their key in sources.txt
    recipes: how many published recipes offer the two as alternatives
    alike:   the recipes are about other foods of the same two kinds, such as another shape of pasta
    """
    out = {}
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        pair, _, said = line.rpartition(" : ")
        food, _, instead = pair.partition(" = ")
        charts, _, count = (part.strip() for part in said.partition("|"))
        out[food, instead] = {
            "charts": [] if charts == "-" else charts.split(),
            "recipes": 0 if count == "-" else int(count.lstrip("~")),
            "alike": count.startswith("~"),
        }
    return out


def _backed(food, row):
    """Where a row of the table is from, for the page. An admin's own, or a changed one, has no source."""
    if row["state"] == "changed" or not row["seed"]:
        return None
    found = backing().get((food.lower(), row["instead"]))
    return found or {"charts": [], "recipes": 0, "alike": False, "mix": " + " in row["instead"]}


def load(con):
    """Bring the table up to date with the built-in list. Does nothing if that list is the same as last time.

    What an admin changed or removed stays that way, and so do substitutes of their own.
    """
    version = str(zlib.crc32(data.path("substitutes_seed.txt").read_bytes()))
    kept = con.execute("SELECT value FROM settings WHERE key='substitutes_version'").fetchone()
    if kept and kept["value"] == json.dumps(version):
        return
    foods = {row["name"].lower(): row["id"] for row in con.execute("SELECT id, name FROM foods")}
    spelled = {
        row["key"]: row["food_id"]
        for row in con.execute("SELECT key, food_id FROM aliases WHERE scope='food' AND food_id IS NOT NULL")
    }
    there = {
        (row["food_id"], row["seed"]): row
        for row in con.execute("SELECT id, food_id, seed, state FROM substitutes WHERE seed<>''")
    }
    wanted = set()
    for place, (food, words, amount, instead, note) in enumerate(read_seed()):
        food_id = foods.get(food) or spelled.get(key(food))
        if not food_id:  # an admin removed it
            continue
        seed = f"{words}|{instead}"
        wanted.add((food_id, seed))
        row = there.get((food_id, seed))
        if row is None:
            con.execute(
                "INSERT OR IGNORE INTO substitutes(food_id, words, amount, instead, note, pos, seed) VALUES(?,?,?,?,?,?,?)",
                (food_id, words, amount, instead, note, place, seed),
            )
        elif not row["state"]:
            con.execute(
                "UPDATE substitutes SET amount=?, note=?, pos=? WHERE id=?", (amount, note, place, row["id"])
            )
    for place, row in there.items():
        if place not in wanted and not row["state"]:
            con.execute("DELETE FROM substitutes WHERE id=?", (row["id"],))
    name_main_foods(con)
    con.execute(
        "INSERT INTO settings(key, value) VALUES('substitutes_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (json.dumps(version),),
    )


def name_main_foods(con):
    """Write down for every substitute which food it mostly is. Needed again when names of foods have changed."""
    vocab = Vocab(con)
    main = {}
    for row in con.execute("SELECT id, instead, main_food_id FROM substitutes").fetchall():
        if row["instead"] not in main:
            main[row["instead"]] = _main_food(row["instead"], vocab)
        if main[row["instead"]] != row["main_food_id"]:
            con.execute("UPDATE substitutes SET main_food_id=? WHERE id=?", (main[row["instead"]], row["id"]))


def _main_food(instead, vocab):
    """The food that a substitute is mostly made of: broth in "1 cup chicken broth + 1 tsp soy sauce". Or None."""
    parts = [part for part in _pieces(instead, vocab) if part["food_id"] and part["food"] != "water"]
    if not parts:
        return None
    return max(parts, key=lambda part: _weight(part) or 0)["food_id"]


def of_foods(con, food_ids):
    """The substitutes for some foods: {food_id: [row, ...]}, in the order of the list. Without the removed ones."""
    out: dict[int, list] = {}
    marks = ",".join("?" * len(food_ids))
    for row in con.execute(
        f"SELECT * FROM substitutes WHERE state<>'removed' AND food_id IN ({marks}) ORDER BY pos, id",
        list(food_ids),
    ):
        out.setdefault(row["food_id"], []).append(row)
    return out


# --- amounts -------------------------------------------------------------------------------------


def _pieces(text, vocab):
    """The parts of "7/8 cup vegetable oil + 1/2 tsp salt", each as a line of a recipe with its food."""
    parts = [read_line(part.strip(), vocab) for part in re.split(r"\s\+\s", text) if part.strip()]
    return [{**part, "section": "", "more": []} for part in parts]


def _weight(item):
    """What a line weighs in grams, or None."""
    row = nutrition.facts_of(item) if item["food"] else None
    return nutrition.grams(item, row) if row else None


def _middle(item):
    """The amount of a line, or the middle of a range such as "2-3"."""
    return (item["qty"] + item["qty_max"]) / 2 if item["qty_max"] else item["qty"]


def _times(item, base):
    """How many times the amount that a substitute is written for goes into the line of a recipe. None if unknown.

    item: the line of the recipe
    base: that amount as a line about the same food, "1 cup butter"
    """
    if not item["qty"] or not base["qty"]:
        return None
    alike = {**base, "rest": f"{base['rest']} {item['rest']}"}  # so that both are "dried" or both "cooked"
    here, there = _weight(item), _weight(alike) or _weight(base)
    if here and there:
        return here / there
    if item["unit"] == base["unit"]:
        return _middle(item) / base["qty"]
    for table in (VOL, WEIGHT):
        if item["unit"] in table and base["unit"] in table:
            return _middle(item) * table[item["unit"]] / (base["qty"] * table[base["unit"]])
    return None


def _as_weighed(part, item):
    """A part of a substitute in the unit of the line it replaces, if that one is weighed: "5 oz" and not "7/8 cup".

    Little things stay in spoons: nobody weighs half a teaspoon of salt.
    """
    weight = _weight(part) if item["unit"] in WEIGHT and part["unit"] in VOL and part["qty"] else None
    if not weight or weight < SPOONFUL:
        return part
    metric = item["unit"] in ("g", "kg", "mg")
    if not metric and LIQUID.search(part["rest"]):  # "6 oz milk" could be taken for a measure of volume
        return part
    small, large = ("g", "kg") if metric else ("oz", "lb")
    unit = large if item["unit"] == large and weight >= WEIGHT[large] else small
    step = {"g": 5 if weight >= 50 else 1, "oz": 1 / 4, "kg": 1 / 20, "lb": 1 / 8}[unit]
    return {**part, "unit": unit, "qty": round(weight / WEIGHT[unit] / step) * step}


def _fits(row, text):
    """Whether a substitute for one kind of a food goes with a line: "yolk" with "3 egg yolks"."""
    return fits(row["words"], text)


def _choose(rows, item):
    """The substitutes that go with a line: those for its kind if there are any, otherwise the general ones."""
    text = f"{item['original']} {item['rest']}"
    special = [row for row in rows if row["words"] and _fits(row, text)]
    return special or [row for row in rows if not row["words"]]


ALL_EATEN = 1_000_000  # servings: with so many, no amount of oil counts as oil for frying


def _facts(items, vocab, servings=None, method=nutrition.NO_STEPS):
    """What some lines add up to: (facts or None if something in them is unknown, grams).

    servings, method: of the recipe, see nutrition.lines()
    """
    total, weight = dict.fromkeys(nutrition.IN_TABLE, 0.0), 0.0
    for line in nutrition.lines(nutrition.with_aisles(vocab, items), servings, method):
        if line["grams"] is None:
            if line["counts"]:
                return None, None
            continue
        weight += line["grams"]
        for name, value in line["facts"].items():
            total[name] += value
    return total, weight


def _rounded(facts):
    """Facts for sending to the page."""
    return facts and {name: round(value, 2) for name, value in facts.items()}


def _one(row, item, vocab, eaten):
    """One substitute for a line of a recipe, for the page. None if it is the same thing.

    eaten: the part of the ingredient that ends up on the plate, such as a little of the oil for frying
    """
    parts = _pieces(row["instead"], vocab)
    if (
        len(parts) == 1
        and not row["words"]
        and key(parts[0]["rest"]) in (key(item["food"]), key(item["rest"]))
    ):
        return None  # "walnuts, pecans" share a list with both in it
    base = {**read_line(f"{row['amount']} {item['food']}", vocab), "section": "", "more": []}
    times = _times(item, base)
    scaled = [
        {**part, "qty": part["qty"] * (times or 1) if part["qty"] else None, "qty_max": None, "alt_qty": None}
        for part in parts
    ]
    # All of it, because "eaten" already takes off what stays in the pan
    facts = _facts(scaled, vocab, ALL_EATEN)[0] if times else None
    return {
        "id": row["id"],
        "parts": [
            {"qty": part["qty"] and round(part["qty"], 4), "unit": part["unit"], "name": part["rest"]}
            for part in (_as_weighed(part, item) for part in scaled)
        ],
        "for": "" if times else f"{row['amount']}",
        "note": row["note"],
        "scale": times and round(times, 4),
        "facts": _rounded(facts and {name: value * eaten for name, value in facts.items()}),
    }


def for_items(con, vocab, items, servings=None, steps=()):
    """For every line of a recipe: its nutrition in the whole recipe, and what can be used instead.

    items:    from parse_block()
    servings: of the whole recipe, if it says so
    steps:    its method, which says what doesn't end up on the plate

    Returns [{"grams", "facts", "from", "subs"}]. "facts" and "grams" are None when the amount or the food isn't known.
    """
    alone = [item for item in items if item["food_id"] and not any(m["part"] != "or" for m in item["more"])]
    rows = of_foods(con, {item["food_id"] for item in alone})
    known = {row["food_id"]: row["source"] for row in con.execute("SELECT food_id, source FROM food_facts")}
    out, method = [], nutrition.Method(steps)
    for item in items:
        facts, weight = _facts([item], vocab, servings, method)
        counted = facts is not None and (weight or item["food"] == "water")
        full = _weight(item) if item in alone else None
        eaten = weight / full if weight and full else 1.0
        subs = [_one(row, item, vocab, eaten) for row in _choose(rows.get(item["food_id"], []), item)]
        out.append(
            {
                "grams": round(weight, 1) if counted else None,
                "facts": _rounded(facts) if counted else None,
                "from": origin(item, known),
                "subs": [sub for sub in subs if sub],
            }
        )
    return out


def _answer(ctx, recipe):
    """What the two addresses below return."""
    rows = ctx.all(
        "SELECT section, original AS text FROM ingredients WHERE recipe_id=? AND part='' ORDER BY pos, id",
        recipe["id"],
    )
    vocab = Vocab(ctx.con)
    lines = for_items(
        ctx.con, vocab, parse_block(rows, vocab), recipe["servings"], json.loads(recipe["steps"])
    )
    return {"servings": recipe["servings"], "lines": lines}


@route("/api/recipes/{id:int}/ingredients")
def ingredients(ctx):
    """What every ingredient of a recipe adds in nutrition, and what can be used instead of it.

    "lines" has one entry for each ingredient, in the order of the recipe: "grams" and "facts" for the whole recipe as it
    is written (null if unknown), where those are "from" (table, person, ai or ""), and "subs". A substitute has its
    "parts" with amounts for this recipe, a "note", and its own "facts". An amount between { } in the note still has to be
    multiplied by "scale". "for" is the amount that the parts replace, when
    the amount in the recipe can't be compared with it.
    """
    return _answer(ctx, get_visible(ctx, ctx.path["id"]))


@route("/api/shared-collections/{token}/recipes/{id:int}/ingredients")
def collection_list(ctx):
    """The same for a recipe out of a collection that was opened with its secret link."""
    return _answer(ctx, collecting.recipe_by_link(ctx))


@route("/api/shared/{token}/ingredients")
def shared_ingredients(ctx):
    """The same for somebody who followed a share link."""
    recipe = ctx.one("SELECT id, servings, steps FROM recipes WHERE share_token=?", ctx.path["token"])
    if not recipe:
        raise Fail("This link has been switched off.", 404)
    return _answer(ctx, recipe)


# --- changing the list ---------------------------------------------------------------------------


@route("/api/substitutes", need="admin")
def listing(ctx):
    """The whole list: "foods", each with its "subs". "state" is "", "changed", "removed" or "own".

    "backed" says where a built-in one is from: the "charts" that have it (keys of "sources"), and how many published
    "recipes" offer the two as alternatives, or are about foods "alike". With neither it is a "mix" of what the food is made
    of, or usual practice.
    """
    rows = ctx.all(
        "SELECT s.id, s.food_id, f.name AS food, f.aisle, s.words, s.amount, s.instead, s.note, s.seed, s.state "
        "FROM substitutes s JOIN foods f ON f.id=s.food_id ORDER BY f.name COLLATE NOCASE, s.pos, s.id"
    )
    foods: dict[int, dict] = {}
    for row in rows:
        food = foods.setdefault(
            row["food_id"], {"id": row["food_id"], "name": row["food"], "aisle": row["aisle"], "subs": []}
        )
        state = row["state"] or ("" if row["seed"] else "own")
        food["subs"].append(
            {
                **{name: row[name] for name in ("id", "words", "amount", "instead", "note")},
                "state": state,
                "backed": _backed(row["food"], row),
            }
        )
    return {"foods": list(foods.values()), "sources": {one["key"]: one for one in data.sources()}}


@route("/api/substitutes", "POST", "admin")
def save(ctx):
    """Add a substitute, or change the one with "id": {"food", "amount", "instead", "note", "words"}.

    "1 cup" of butter is replaced by "7/8 cup vegetable oil + 1/2 tsp salt". "words" limits it to lines with one of them.
    """
    food = ctx.one(
        "SELECT id, name FROM foods WHERE name=? COLLATE NOCASE", ctx.text("food", 60, "Choose a food.")
    )
    if not food:
        raise Fail("Choose a food from the list.")
    amount = ctx.text("amount", 40, "Fill in the amount that is replaced, such as 1 cup.")
    instead = ctx.text("instead", LONGEST, "Fill in what to use instead.")
    note, words = ctx.text("note", LONGEST), ctx.text("words", LONGEST)
    vocab = Vocab(ctx.con)
    if not read_line(f"{amount} {food['name']}", vocab)["qty"]:
        raise Fail("The amount needs a number, such as 1 cup or 2.")
    parts = _pieces(instead, vocab)
    if not parts or not all(part["qty"] for part in parts):
        raise Fail("Give what to use an amount too, such as 3/4 cup oil + 1/2 tsp salt.")
    old = ctx.one("SELECT id, seed FROM substitutes WHERE id=?", ctx.data.get("id") or 0)
    if ctx.data.get("id") and not old:
        raise Fail("That substitute was already removed.", 404)
    if old:
        state = "changed" if old["seed"] else ""
        ctx.con.execute(
            "UPDATE substitutes SET food_id=?, words=?, amount=?, instead=?, note=?, state=?, main_food_id=? WHERE id=?",
            (food["id"], words, amount, instead, note, state, _main_food(instead, vocab), old["id"]),
        )
        return {"id": old["id"]}
    last = ctx.one("SELECT COALESCE(MAX(pos), 0) AS pos FROM substitutes")["pos"]
    made = ctx.con.execute(
        "INSERT INTO substitutes(food_id, words, amount, instead, note, pos, main_food_id) VALUES(?,?,?,?,?,?,?)",
        (food["id"], words, amount, instead, note, last + 1, _main_food(instead, vocab)),
    )
    return {"id": made.lastrowid}


def _existing(ctx):
    """The substitute in the address."""
    row = ctx.one("SELECT * FROM substitutes WHERE id=?", ctx.path["id"])
    if not row:
        raise Fail("That substitute was already removed.", 404)
    return row


@route("/api/substitutes/{id:int}", "DELETE", "admin")
def remove(ctx):
    """Take a substitute off the list. A built-in one can be put back."""
    row = _existing(ctx)
    if row["seed"]:
        ctx.con.execute("UPDATE substitutes SET state='removed' WHERE id=?", (row["id"],))
    else:
        ctx.con.execute("DELETE FROM substitutes WHERE id=?", (row["id"],))


@route("/api/substitutes/{id:int}/reset", "POST", "admin")
def reset(ctx):
    """Put a built-in substitute back the way it came."""
    row = _existing(ctx)
    words, _, instead = row["seed"].partition("|")
    food = ctx.one("SELECT name FROM foods WHERE id=?", row["food_id"])["name"].lower()
    found = [line for line in read_seed() if line[1] == words and line[3] == instead]
    found = [line for line in found if line[0] == food] or found
    if not found:
        raise Fail("This one isn't built in, so there is nothing to go back to.")
    ctx.con.execute(
        "UPDATE substitutes SET words=?, amount=?, instead=?, note=?, state='', main_food_id=? WHERE id=?",
        (words, found[0][2], instead, found[0][4], _main_food(instead, Vocab(ctx.con)), row["id"]),
    )
