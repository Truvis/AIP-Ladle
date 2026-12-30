"""Keeps everything that is worked out from a recipe up to date.

What people typed or a site said is never touched: titles, the text of the ingredients, steps, notes. From those, Ladle
works out which foods are in each line, the tags, the nutrition and what the search knows. That part can be done again at
any time, and has to be when the dictionary changes or a new version of Ladle reads things better than before.
"""

import json

from . import dishes, nutrition, steps
from .ingredients import every_food, is_heading, read_line
from .vocab import Vocab

# Goes up when a new version of the code would read the same recipe differently. Every recipe is then read again
# once, when the app starts (see db.init).
VERSION = 6

COLUMNS = (
    "pos",
    "section",
    "original",
    "qty",
    "qty_max",
    "unit",
    "rest",
    "name",
    "food_id",
    "part",
    "alt_qty",
    "alt_unit",
)


def _rows(items):
    """The rows of the ingredients table for lines from parse_block()."""
    out = []
    for place, item in enumerate(items):
        for food in every_food([item]):
            out.append(
                (
                    place,
                    item["section"][:100],
                    item["original"][:500],
                    food["qty"],
                    food["qty_max"],
                    food["unit"],
                    food["rest"][:500],
                    food["name"][:80],
                    food["food_id"],
                    food["part"],
                    food["alt_qty"],
                    food["alt_unit"],
                )
            )
    return out


def _put_ingredients(con, rid, rows):
    """Replace a recipe's ingredients."""
    con.execute("DELETE FROM ingredients WHERE recipe_id=?", (rid,))
    marks = ",?" * len(COLUMNS)
    con.executemany(
        f"INSERT INTO ingredients(recipe_id, {', '.join(COLUMNS)}) VALUES(?{marks})",
        [(rid, *row) for row in rows],
    )


def automatic_tags(vocab, items, title, method, total_min, chosen=()):
    """The tags a recipe gets by itself: one for every ingredient, and what kind of dish it is.

    items:  its lines from parse_block()
    method: its steps, [{"text"}]
    chosen: ids of the tags a person or site gave. The course and cuisine aren't guessed when they are among them.

    Returns their ids, ingredients first.
    """
    foods = [vocab.foods[food["food_id"]] for food in every_food(items) if food["food_id"]]
    ids = dict.fromkeys(food["tag_id"] for food in foods if food["tag_id"])
    given = {vocab.tags[tag_id]["name"]: vocab.tags[tag_id]["kind"] for tag_id in chosen}
    main = [food["tag"] for food in foods if food["kind"] == "ingredient"]
    staples = [food["tag"] or food["name"] for food in foods if food["kind"] != "ingredient"]
    text = " ".join(step["text"] for step in method)
    for name in dishes.suggest(title, given, main, total_min, text, staples):
        tag, _ = vocab.tag_for(name)  # an admin may have renamed or removed it
        if tag:
            ids[tag["id"]] = None
    return list(ids)


def store(con, vocab, rid, recipe, items, chosen, hidden):
    """Write down everything that follows from a recipe: its ingredients, tags, nutrition and text for the search.

    recipe: needs "title", "steps" (a list), "notes", "total_min", "servings" and "nutrition" (a dict)
    items:  its ingredients from parse_block()
    chosen: ids of the tags a person or site gave
    hidden: ids of automatic tags that a person took off
    """
    for food in every_food(items):
        vocab.learn(con, food)
    _put_ingredients(con, rid, _rows(items))
    automatic = automatic_tags(vocab, items, recipe["title"], recipe["steps"], recipe["total_min"], chosen)
    _put_tags(con, rid, automatic, chosen, hidden)
    nutrition.store(con, vocab, rid, recipe["nutrition"], items, recipe["servings"])
    lines = [with_aisle(vocab, item) for item in items]
    unclear = steps.count_unclear(steps.explain(recipe["steps"], lines, recipe["notes"]))
    con.execute("UPDATE recipes SET unclear=? WHERE id=?", (unclear, rid))
    index(con, rid)


def with_aisle(vocab, item):
    """A line from parse_block() with the aisle of its food, which tells spices from the rest."""
    return {**item, "aisle": vocab.foods[item["food_id"]]["aisle"] if item["food_id"] else ""}


def _put_tags(con, rid, automatic, chosen, hidden):
    """Replace a recipe's tags. One that was taken off stays in the table as "hidden", so it doesn't come back."""
    rows = {tag: "auto" for tag in automatic}
    rows.update({tag: "hidden" for tag in hidden})
    rows.update({tag: "manual" for tag in chosen if rows.get(tag) != "auto"})
    con.execute("DELETE FROM recipe_tags WHERE recipe_id=?", (rid,))
    con.executemany(
        "INSERT INTO recipe_tags(recipe_id, tag_id, source) VALUES(?,?,?)",
        [(rid, tag, source) for tag, source in rows.items()],
    )


def index(con, rid):
    """Refresh what text search knows about a recipe."""
    recipe = con.execute(
        "SELECT title, description, notes || ' ' || author || ' ' || source_name FROM recipes WHERE id=?",
        (rid,),
    ).fetchone()
    lines = con.execute(
        "SELECT i.original, f.name, i.part FROM ingredients i LEFT JOIN foods f ON f.id=i.food_id WHERE recipe_id=?",
        (rid,),
    )
    # Both what was written and the standard name, so either finds it.
    ingredients = " ".join(f"{'' if part else original} {name or ''}" for original, name, part in lines)
    tags = con.execute(
        "SELECT t.name FROM recipe_tags rt JOIN tags t ON t.id=rt.tag_id WHERE recipe_id=? AND source<>'hidden'",
        (rid,),
    )
    con.execute("DELETE FROM recipe_fts WHERE rowid=?", (rid,))
    con.execute(
        "INSERT INTO recipe_fts(rowid, title, description, ingredients, tags, notes) VALUES(?,?,?,?,?,?)",
        (rid, recipe[0], recipe[1], ingredients, " ".join(row[0] for row in tags), recipe[2]),
    )


def reread(con, rid, vocab=None, known=None):
    """Work out everything about one recipe again from its text. Returns whether something changed.

    known: lines that were read already, {text: item}. Many recipes share the same ones.
    """
    from .importer import (
        same_page,
    )  # here, because importing it is slow and starting up doesn't always need it

    vocab, known = vocab or Vocab(con), {} if known is None else known
    row = dict(con.execute("SELECT * FROM recipes WHERE id=?", (rid,)).fetchone())
    before = _snapshot(con, rid)
    items = []
    lines = con.execute(
        "SELECT section, original FROM ingredients WHERE recipe_id=? AND part='' ORDER BY pos, id", (rid,)
    ).fetchall()
    heading, group = "", None  # "For the sauce" that an earlier version took for an ingredient
    for line, after in zip(lines, [*lines[1:], None], strict=False):
        if line["section"] != group:
            heading, group = "", line["section"]
        if not line["section"] and (
            found := is_heading(line["original"], after["original"] if after else "")
        ):
            heading = found
            continue
        if line["original"] not in known:
            item = read_line(line["original"], vocab)
            for food in every_food([item]):
                vocab.learn(con, food)
            known[line["original"]] = item
        items.append({**known[line["original"]], "section": line["section"] or heading})
    tags = con.execute("SELECT tag_id, source FROM recipe_tags WHERE recipe_id=?", (rid,)).fetchall()
    chosen = [tag["tag_id"] for tag in tags if tag["source"] == "manual"]
    hidden = [tag["tag_id"] for tag in tags if tag["source"] == "hidden"]
    recipe = {**row, "steps": json.loads(row["steps"]), "nutrition": json.loads(row["nutrition"])}
    store(con, vocab, rid, recipe, items, chosen, hidden)
    link = same_page(row["source_url"])
    if link != row["source_key"]:
        con.execute("UPDATE recipes SET source_key=? WHERE id=?", (link, rid))
    return before != _snapshot(con, rid) or link != row["source_key"]


def rebuild(con, progress=lambda done, total: None):
    """Read every recipe again and bring its foods, tags, nutrition and search text up to date.

    progress: called now and then with how many recipes are done and how many there are

    Returns {"recipes", "changed", "learned"}: how many were looked at, how many changed, and how many new foods came
    into the dictionary.
    """
    from .substitutes import name_main_foods  # here, because that module needs this one

    name_main_foods(con)
    vocab, known, changed = Vocab(con), {}, 0
    foods_before = len(vocab.foods)
    ids = [row["id"] for row in con.execute("SELECT id FROM recipes ORDER BY id")]
    for done, rid in enumerate(ids):
        if done % 50 == 0:
            progress(done, len(ids))
        changed += reread(con, rid, vocab, known)
    con.execute("DELETE FROM recipe_fts WHERE rowid NOT IN (SELECT id FROM recipes)")
    learned = len(vocab.foods) - foods_before
    forget_unused(con)
    con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('data_version', ?)", (str(VERSION),))
    progress(len(ids), len(ids))
    return {"recipes": len(ids), "changed": changed, "learned": learned}


def _snapshot(con, rid):
    """Everything that rebuild() may change about a recipe, for telling whether it did."""
    columns = ", ".join(COLUMNS)
    return (
        [
            tuple(row)
            for row in con.execute(f"SELECT {columns} FROM ingredients WHERE recipe_id=? ORDER BY id", (rid,))
        ],
        {
            tuple(row)
            for row in con.execute("SELECT tag_id, source FROM recipe_tags WHERE recipe_id=?", (rid,))
        },
        [tuple(row) for row in con.execute("SELECT * FROM nutrition WHERE recipe_id=?", (rid,))],
        con.execute("SELECT unclear FROM recipes WHERE id=?", (rid,)).fetchone()[0],
    )


def forget_unused(con):
    """Drop learned foods that no admin approved and nothing uses any more, and their tags."""
    unused = [
        (row["id"], row["tag_id"])
        for row in con.execute(
            "SELECT f.id, f.tag_id FROM foods f WHERE needs_review=1 "
            "AND NOT EXISTS(SELECT 1 FROM ingredients WHERE food_id=f.id) "
            "AND NOT EXISTS(SELECT 1 FROM list_items WHERE food_id=f.id) "
            "AND NOT EXISTS(SELECT 1 FROM pantry WHERE food_id=f.id)"
        )
    ]
    for food_id, tag_id in unused:
        con.execute("DELETE FROM foods WHERE id=?", (food_id,))
        con.execute(
            "DELETE FROM tags WHERE id=? AND NOT EXISTS(SELECT 1 FROM foods WHERE tag_id=tags.id) "
            "AND NOT EXISTS(SELECT 1 FROM recipe_tags WHERE tag_id=tags.id)",
            (tag_id,),
        )


def is_due(con):
    """Whether the recipes were last read by an older version of the code."""
    row = con.execute("SELECT value FROM settings WHERE key='data_version'").fetchone()
    return not row or int(row[0]) < VERSION


# --- earlier versions ----------------------------------------------------------------------------

KEEP_VERSIONS = 20  # of each recipe


def as_data(con, rid):
    """A recipe as recipes.write() takes it, without its pictures and who may see it."""
    recipe = dict(con.execute("SELECT * FROM recipes WHERE id=?", (rid,)).fetchone())
    data = {name: recipe[name] for name in PLAIN}
    data.update({name: json.loads(recipe[name]) for name in ("steps", "nutrition", "details")})
    lines = "SELECT section, original FROM ingredients WHERE recipe_id=? AND part='' ORDER BY pos, id"
    data["ingredients"] = [
        {"section": row["section"], "text": row["original"]} for row in con.execute(lines, (rid,))
    ]
    tags = "SELECT t.name FROM recipe_tags rt JOIN tags t ON t.id=rt.tag_id WHERE recipe_id=? AND source=?"
    for name, source in (("tags", "manual"), ("hidden_tags", "hidden")):
        data[name] = [row["name"] for row in con.execute(tags, (rid, source))]
    return data


PLAIN: tuple[str, ...] = (
    "title",
    "description",
    "servings",
    "yield_text",
    "prep_min",
    "cook_min",
    "total_min",
    "source_url",
)
PLAIN += ("source_name", "author", "published", "notes")


def remember(con, rid, user_id, why):
    """Keep a recipe as it is now, before something changes it, so that it can be brought back.

    why: what is about to happen, for the list that people choose from
    """
    data = json.dumps(as_data(con, rid))
    last = con.execute(
        "SELECT data FROM revisions WHERE recipe_id=? ORDER BY id DESC LIMIT 1", (rid,)
    ).fetchone()
    if last and last["data"] == data:
        return
    con.execute(
        "INSERT INTO revisions(recipe_id, user_id, why, data) VALUES(?,?,?,?)",
        (rid, user_id, why[:200], data),
    )
    con.execute(
        "DELETE FROM revisions WHERE recipe_id=? AND id NOT IN "
        "(SELECT id FROM revisions WHERE recipe_id=? ORDER BY id DESC LIMIT ?)",
        (rid, rid, KEEP_VERSIONS),
    )
