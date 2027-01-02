"""Looking into nutrition numbers, and changing them.

For one recipe somebody can choose: what the site says, what the ingredients add up to, or numbers of their own. The
estimate shows what every ingredient added. When one is off, the values of that food can be changed for all recipes at
once. Foods that the built-in table doesn't have can be filled in by hand, or by AI if that is on: with the setting
"ai_nutrition" a worker does so by itself, a few minutes after a recipe with such a food was added.
"""

import json
import logging
import threading

from . import ai, db, nutrition, reference, tables, upkeep
from .ingredients import parse_block
from .recipes import get_editable, get_visible, remember
from .vocab import Vocab
from .web import Fail, route

log = logging.getLogger("ladle.facts")

WAIT = 60  # seconds between looking for foods that nothing is known about
AT_ONCE = 12  # foods in one question to AI


def _items(ctx, vocab, rid):
    """The ingredients of a recipe, read again from their text."""
    rows = ctx.all(
        "SELECT section, original AS text FROM ingredients WHERE recipe_id=? AND part='' ORDER BY id", rid
    )
    return parse_block(rows, vocab)


@route("/api/recipes/{id:int}/nutrition")
def recipe_facts(ctx):
    """Where a recipe's nutrition comes from.

    "source": site, ingredients or person. "site", "ingredients" and "person": the numbers each of them gives for one
    serving, or null. "lines": what every ingredient adds to the whole recipe, in grams and in facts, with where that is
    from: table (built in), person, ai, or "" if nothing is known.
    """
    recipe = get_visible(ctx, ctx.path["id"])
    vocab, said = Vocab(ctx.con), json.loads(recipe["nutrition"])
    items = nutrition.with_aisles(vocab, _items(ctx, vocab, recipe["id"]))
    known = {row["food_id"]: row["source"] for row in ctx.all("SELECT food_id, source FROM food_facts")}
    method = nutrition.Method(json.loads(recipe["steps"]))
    lines = [
        {
            "text": line["item"].get("original") or line["item"]["name"],
            "food": line["item"]["food"],
            "food_id": line["item"]["food_id"],
            "grams": round(line["grams"], 1) if line["grams"] is not None else None,
            "facts": {name: round(value, 1) for name, value in line["facts"].items()},
            "from": origin(line["item"], known),
            "counts": line["counts"],
        }
        for line in nutrition.lines(items, recipe["servings"], method)
    ]
    by = said.get("by", "site")
    site = json.loads(recipe["nutrition_site"]) if recipe["nutrition_site"] else said if by == "site" else {}
    estimated, share, _ = nutrition.estimate(items, recipe["servings"], method)
    kept = nutrition.read(ctx.con, recipe["id"]) or {"source": "", "facts": {}}
    return {
        "source": {"estimate": "ingredients", "": "ingredients"}.get(kept["source"], kept["source"]),
        "facts": kept["facts"],
        "site": nutrition.numbers(site) or None,
        "ingredients": estimated,
        "share": round(share, 2),
        "servings": recipe["servings"],
        "lines": lines,
    }


def origin(item, known):
    """Where the values of a line's food are from."""
    if not item["food"] or not nutrition.facts_of(item):
        return ""
    return known.get(item["food_id"], "table") if item["food"] in nutrition.own else "table"


@route("/api/recipes/{id:int}/nutrition", "PUT", "user")
def recipe_facts_save(ctx):
    """Choose the numbers of a recipe: {"use": "site"}, {"use": "ingredients"}, or {"use": "person", "facts": {...}}."""
    facts = ctx.data.get("facts") if isinstance(ctx.data.get("facts"), dict) else {}
    use_numbers(ctx, get_editable(ctx, ctx.path["id"]), ctx.data.get("use"), facts)


def use_numbers(ctx, recipe, use, facts=None):
    """Give a recipe other numbers. use: site, ingredients, or person with its "facts". What the site said is kept."""
    said = json.loads(recipe["nutrition"])
    site = json.loads(recipe["nutrition_site"]) if recipe["nutrition_site"] else {} if "by" in said else said
    if use == "site":
        if not site:
            raise Fail("The site this came from doesn't say anything about nutrition.")
        chosen = site
    elif use == "ingredients":
        chosen = {"by": "ingredients"}
    elif use == "person":
        chosen = nutrition.numbers(
            {name: str(value) for name, value in (facts or {}).items() if value not in (None, "")}
        )
        if not chosen:
            raise Fail("Fill in at least one number.")
        chosen = {name: str(value) for name, value in chosen.items()} | {"by": "person"}
    else:
        raise Fail("Choose where the numbers should come from.")
    remember(ctx, recipe["id"], "Changed the nutrition")
    ctx.con.execute(
        "UPDATE recipes SET nutrition=?, nutrition_site=? WHERE id=?",
        (json.dumps(chosen), json.dumps(site) if site and use != "site" else "", recipe["id"]),
    )
    upkeep.reread(ctx.con, recipe["id"])


# --- foods ---------------------------------------------------------------------------------------


def _food(ctx):
    """The food in the address."""
    food = ctx.one(
        "SELECT f.*, t.name AS tag FROM foods f LEFT JOIN tags t ON t.id=f.tag_id WHERE f.id=?",
        ctx.path["id"],
    )
    if not food:
        raise Fail("That food was already removed.", 404)
    return food


def _shown(row):
    """A row of the table as one dict: facts for 100 g, and what a cup and one of it weigh."""
    return {**row[0], "cup": row[1], "each": row[2]} if row else None


def _kind(food, words):
    """The built-in row of a kind of a food, such as "80%, 80/20" of ground beef."""
    row = next((row for name, row in nutrition.kinds_of(food["name"]) if name == words), None)
    if not row:
        raise Fail("That kind isn't in the list.", 404)
    return row


@route("/api/nutrition", need="admin")
def table(ctx):
    """The whole table that nutrition is worked out with: every food with its "values" for 100 g.

    "source" says where the values are from: table (built in), person, ai, or "" if nothing is known. "from" is the entry of
    an official table behind them, as nutrition_seed.txt writes it. "as" is the food it is counted as,
    when it isn't in the table itself. "kinds" are the kinds that have values of their own, "uses" the number of recipes.
    """
    kept = {row["food_id"]: row for row in ctx.all("SELECT * FROM food_facts WHERE source<>'none'")}
    changed = {(row["food_id"], row["words"]): row["origin"] for row in ctx.all("SELECT * FROM kind_facts")}
    foods = []
    for food in ctx.all(
        "SELECT f.id, f.name, f.aisle, t.name AS tag, "
        "(SELECT COUNT(DISTINCT recipe_id) FROM ingredients i WHERE i.food_id=f.id) AS uses "
        "FROM foods f LEFT JOIN tags t ON t.id=f.tag_id ORDER BY f.name COLLATE NOCASE"
    ):
        name, tag = food["name"].lower(), food["tag"] or ""
        built_in = nutrition.built_in(name, tag)
        counted = nutrition.counted_as(name, tag)
        kinds = [
            {
                "words": words,
                "values": _shown(nutrition.own_kinds.get((name, words), row)),
                "source": "person" if (food["id"], words) in changed else "table",
                "from": changed.get((food["id"], words), nutrition.source_of(name, kind=words)),
            }
            for words, row in nutrition.kinds_of(name)
        ]
        # What somebody typed in goes before the table
        mine = kept.get(food["id"])
        foods.append(
            {
                "id": food["id"],
                "name": food["name"],
                "aisle": food["aisle"],
                "uses": food["uses"],
                "values": _shown(nutrition.own.get(name) if mine else built_in),
                "source": mine["source"] if mine else "table" if built_in else "",
                "from": mine["origin"] if mine else nutrition.source_of(name, tag),
                "as": counted if counted != name else "",
                "kinds": kinds,
            }
        )
    return {"foods": foods}


@route("/api/names/food/{id:int}/facts", need="admin")
def food_facts(ctx):
    """What 100 g of a food contains: "values" as they are used now, their "source", and what is "built_in".
    "tables" is what each official table says about it, for those that have it.

    With ?kind= it is about one kind of the food, named by its words as /api/nutrition has them.
    """
    food, words, origin_of = _food(ctx), ctx.query.get("kind", ""), None
    if words:
        built_in = _shown(_kind(food, words))
        changed = nutrition.own_kinds.get((food["name"].lower(), words))
        source = "person" if changed else "table"
        values = _shown(changed) or built_in
        origin_of = ctx.one("SELECT origin FROM kind_facts WHERE food_id=? AND words=?", food["id"], words)
    else:
        kept = ctx.one("SELECT * FROM food_facts WHERE food_id=? AND source<>'none'", food["id"])
        built_in = _shown(nutrition.built_in(food["name"], food["tag"] or ""))
        values = _shown(nutrition.own.get(food["name"].lower()) if kept else None) or built_in
        source, origin_of = kept["source"] if kept else "table" if built_in else "", kept
    return {
        "name": food["name"],
        "tables": [] if words else [_entry(entry) for entry in tables.entries_of(food["name"])],
        "values": values,
        "source": source,
        "built_in": built_in,
        "from": (
            origin_of["origin"] if origin_of else nutrition.source_of(food["name"], food["tag"] or "", words)
        ),
    }


def _read_values(said):
    """The numbers of the form, checked."""
    if not isinstance(said, dict):
        raise Fail("Fill in the values.")
    values = {}
    for name in (*nutrition.IN_TABLE, "cup", "each"):
        text = str(said.get(name) if said.get(name) is not None else "").replace(",", ".").strip()
        try:
            values[name] = float(text) if text else None
        except ValueError:
            raise Fail("Use only numbers.") from None
        if values[name] is not None and not 0 <= values[name] <= 100_000:
            raise Fail("Use only numbers from 0.")
    if values["calories"] is None:
        raise Fail("Fill in at least the calories.")
    if sum(values[name] or 0 for name in ("fat", "carbs", "protein")) > 105:
        raise Fail(
            "Fat, carbohydrate and protein together are more than 100 g. The values are for 100 g of the food."
        )
    return values


@route("/api/names/food/{id:int}/facts", "PUT", "admin")
def food_facts_save(ctx):
    """Change what 100 g of a food contains, for every recipe: {"values": {...}}, or {"values": null} for the built-in ones.

    With "kind" it is about one kind of the food. "code" is the entry of an official table that the values were filled in
    from (see /api/reference). It is remembered as their source, unless a number was changed afterwards.
    """
    food, said, words = _food(ctx), ctx.data.get("values"), ctx.text("kind", 300)
    if words:
        _kind(food, words)  # refuses one that isn't there
        ctx.con.execute("DELETE FROM kind_facts WHERE food_id=? AND words=?", (food["id"], words))
    elif said is None:
        ctx.con.execute("DELETE FROM food_facts WHERE food_id=?", (food["id"],))
    if said is not None:
        values = _read_values(said)
        values["origin"] = _origin(ctx.text("code", 20), values)
        if words:
            columns = [*nutrition.IN_TABLE, "cup", "each", "origin"]
            ctx.con.execute(
                f"INSERT INTO kind_facts(food_id, words, {', '.join(columns)}) VALUES(?,?{',?' * len(columns)})",
                (food["id"], words, *(values[name] for name in columns)),
            )
        else:
            _keep(ctx.con, food["id"], "person", values)
    nutrition.load_own(ctx.con)
    _again(ctx.con, [food["id"]])


@route("/api/names/food/{id:int}/facts/ai", "POST", "admin", slow=True)
def food_facts_ai(ctx):
    """Ask AI what a food contains. Nothing is saved: the answer is for the form."""
    food = _food(ctx)
    if not ai.enabled(ctx.settings):
        raise Fail("AI is off. An admin can turn it on under Settings, Site and AI.")
    try:
        found = ai.food_facts(ctx.settings, [food["name"]])
    except ai.AIError as e:
        raise Fail(str(e), 502) from e
    if food["name"] not in found:
        raise Fail("The AI doesn't know this food well enough.")
    return {"values": found[food["name"]]}


def _origin(code, values):
    """An entry of an official table by its code, "u11282 Onions, raw", when these are its values. Otherwise ""."""
    entry = reference.table().get(code)
    pairs = zip(nutrition.IN_TABLE, entry.numbers, strict=True) if entry else ()
    same = all(abs((values[name] or 0) - (number or 0)) < 0.051 for name, number in pairs)
    return f"{code} {entry.name}" if entry and same else ""


def _entry(entry):
    """An entry of an official table, as the page needs it."""
    return {
        "code": entry.code,
        "name": entry.name,
        "group": entry.group,
        "table": tables.name_of(entry.code),
        "values": {
            name: round(number, 1) if number is not None else None
            for name, number in zip(nutrition.IN_TABLE, entry.numbers, strict=True)
        },
        "portions": entry.portions,
    }


@route("/api/reference", need="admin")
def find_reference(ctx):
    """Search the official tables: ?q=onions raw. "foods" have a "code", "name", "group", "table", "values" and "portions"."""
    return {"foods": [_entry(entry) for entry in reference.search(ctx.query.get("q", "")[:100])]}


def _keep(con, food_id, source, values):
    """Write down what a food contains."""
    values = {"origin": "", **values}
    columns = [*nutrition.IN_TABLE, "cup", "each", "origin"]
    con.execute(
        f"INSERT OR REPLACE INTO food_facts(food_id, source, {', '.join(columns)}) VALUES(?,?{',?' * len(columns)})",
        (food_id, source, *(values.get(name) for name in columns)),
    )


def _again(con, food_ids):
    """Work out the recipes with these foods once more."""
    vocab, marks = Vocab(con), ",".join("?" * len(food_ids))
    rows = con.execute(
        f"SELECT DISTINCT recipe_id FROM ingredients WHERE food_id IN ({marks})", food_ids
    ).fetchall()
    for row in rows:
        upkeep.reread(con, row["recipe_id"], vocab)


# --- the worker ----------------------------------------------------------------------------------


def start(stop):
    """Start the worker that has AI look up new foods. `stop` is an event that ends it."""
    threading.Thread(target=_work, args=(stop,), daemon=True).start()


def _work(stop):
    """Every minute: fill in foods that recipes use and nothing is known about, if AI may."""
    while not stop.wait(WAIT):
        try:
            while not stop.is_set() and look_up():
                pass
        except ai.AIError as e:
            log.info("Foods couldn't be looked up: %s", e)
        except Exception:
            log.exception("Foods couldn't be looked up")


def look_up():
    """Ask AI about a few foods that nothing is known about. Returns how many it was asked about."""
    with db.session() as con:
        settings = db.get_settings(con)
        if not ai.enabled(settings) or not settings["ai_nutrition"]:
            return 0
        rows = con.execute(
            "SELECT DISTINCT f.id, f.name, t.name AS tag FROM foods f JOIN ingredients i ON i.food_id=f.id "
            "LEFT JOIN tags t ON t.id=f.tag_id WHERE f.id NOT IN (SELECT food_id FROM food_facts) ORDER BY f.id"
        ).fetchall()
    unknown = {
        row["name"]: row["id"] for row in rows if not nutrition.built_in(row["name"], row["tag"] or "")
    }
    asked = dict(list(unknown.items())[:AT_ONCE])
    if not asked:
        return 0
    found = ai.food_facts(settings, list(asked))
    with db.session() as con:
        con.execute("BEGIN IMMEDIATE")
        for name, food_id in asked.items():
            if con.execute("SELECT 1 FROM foods WHERE id=?", (food_id,)).fetchone():
                _keep(con, food_id, "ai" if name in found else "none", found.get(name, {}))
        nutrition.load_own(con)
        _again(con, [asked[name] for name in found] or [0])
    return len(asked)
