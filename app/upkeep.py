"""Keeps everything that is worked out from a recipe up to date.

What people typed or a site said is never touched: titles, the text of the ingredients, steps, notes. From those, Ladle
works out which foods are in each line, the tags, the nutrition and what the search knows. That part can be done again at
any time, and has to be when the dictionary changes or a new version of Ladle reads things better than before.
"""

import copy
import json
import logging
import sqlite3

from . import db, diets, dishes, nutrition, steps
from .ingredients import every_food, is_heading, read_line
from .sense import make_sense
from .vocab import FOOD_KINDS, Vocab, key, tokens

# Goes up when a new version of the code would read the same recipe differently. Every recipe is then read again
# once, when the app starts (see db.init).
VERSION = 8

log = logging.getLogger("ladle")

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


def automatic_tags(vocab, items, title, method, total_min, chosen=(), labels=()):
    """The tags a recipe gets by itself: one for every ingredient, and what kind of dish it is.

    items:  its lines from parse_block()
    method: its steps, [{"text"}]
    chosen: ids of the tags a person or site gave. The course and cuisine aren't guessed when they are among them.
    labels: what the site itself calls the kind of dish, such as "Main Meals". It counts when it wasn't understood before.

    Returns their ids, ingredients first.
    """
    foods = [vocab.foods[food["food_id"]] for food in every_food(items) if food["food_id"]]
    ids = dict.fromkeys(food["tag_id"] for food in foods if food["tag_id"])
    given = {vocab.tags[tag_id]["name"]: vocab.tags[tag_id]["kind"] for tag_id in chosen}
    for name in _courses(vocab, labels):
        if name not in given and ("course" not in given.values() or name == "lunch"):
            ids[vocab.tag_names[key(name)]] = None
    given |= {name: "course" for name in _courses(vocab, labels)}
    main = [food["tag"] for food in foods if food["kind"] == "ingredient"]
    staples = [food["tag"] or food["name"] for food in foods if food["kind"] != "ingredient"]
    text = " ".join(step["text"] for step in method)
    for name in dishes.suggest(title, given, main, total_min, text, staples):
        tag, _ = vocab.tag_for(name)  # an admin may have renamed or removed it
        if tag:
            ids[tag["id"]] = None
    return list(ids)


def _courses(vocab, labels):
    """The standard courses that a site's own labels stand for."""
    found = [
        tag["name"] for label in labels for tag in vocab.tags_for_label(label) if tag["kind"] == "course"
    ]
    found += [name for label in labels if (name := dishes.from_label(label)) and key(name) in vocab.tag_names]
    return list(dict.fromkeys(found))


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
    details = recipe.get("details") or {}
    labels = (json.loads(details) if isinstance(details, str) else details).get("category") or ()
    automatic = automatic_tags(
        vocab, items, recipe["title"], recipe["steps"], recipe["total_min"], chosen, labels
    )
    _put_tags(con, rid, automatic, chosen, hidden)
    nutrition.store(
        con,
        vocab,
        rid,
        recipe["nutrition"],
        items,
        recipe["servings"],
        recipe["steps"],
        recipe["title"],
        (recipe.get("description"), recipe["notes"]),
        recipe.get("yield_text") or "",
    )
    lines = [with_aisle(vocab, item) for item in items]
    unclear = steps.count_unclear(steps.explain(recipe["steps"], lines, recipe["notes"], recipe["title"]))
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
    before = _snapshot(con, rid)
    _put_right(con, rid)
    row = dict(con.execute("SELECT * FROM recipes WHERE id=?", (rid,)).fetchone())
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
    chosen = _without_wrong_tags(con, vocab, rid, recipe, items, chosen)
    store(con, vocab, rid, recipe, items, chosen, hidden)
    link = same_page(row["source_url"])
    if link != row["source_key"]:
        con.execute("UPDATE recipes SET source_key=? WHERE id=?", (link, rid))
    return before != _snapshot(con, rid) or link != row["source_key"]


def _put_right(con, rid):
    """Do for a recipe from a page what is done today when one is added (see sense.py), if an older version didn't.

    Such as taking lines apart that hold all that follow, and dropping a list that is there twice. A recipe that somebody
    changed is left alone, and so is what people typed. How it was is kept among the earlier versions.
    """
    row = con.execute("SELECT source_url, details, servings FROM recipes WHERE id=?", (rid,)).fetchone()
    if not row["source_url"] and '"read_by"' not in row["details"]:
        return
    if con.execute("SELECT 1 FROM revisions WHERE recipe_id=? AND user_id IS NOT NULL", (rid,)).fetchone():
        return
    was = as_data(con, rid)
    now = make_sense(copy.deepcopy(was))
    if '"read_by"' not in row["details"]:  # before version 1.12 it isn't known who filled in the servings
        now |= {name: was[name] for name in ("servings", "yield_text")}
    if now == was or not now["ingredients"] and was["ingredients"] or not now["steps"] and was["steps"]:
        return
    remember(con, rid, None, "Put right what its page had wrong")
    con.execute(
        "UPDATE recipes SET servings=?, yield_text=?, steps=?, notes=? WHERE id=?",
        (now["servings"], now["yield_text"], json.dumps(now["steps"]), now["notes"], rid),
    )
    if now["ingredients"] != was["ingredients"]:  # read properly by reread(), right after this
        con.execute("DELETE FROM ingredients WHERE recipe_id=?", (rid,))
        con.executemany(
            "INSERT INTO ingredients(recipe_id, pos, section, original) VALUES(?,?,?,?)",
            [(rid, place, line["section"], line["text"]) for place, line in enumerate(now["ingredients"])],
        )


def _without_wrong_tags(con, vocab, rid, recipe, items, chosen):
    """The chosen tags without a diet that came from the site and can't be right, see diets.py. Returns their ids.

    "Quick" goes too, when it takes over an hour.

    That is done once for a recipe, and noted in its details as "doubted". Whoever puts the tag back keeps it.
    """
    details = json.loads(recipe["details"])
    if not (recipe["source_url"] or "read_by" in details) or "doubted" in details:
        return chosen
    named = {vocab.tags[tag]["name"]: tag for tag in chosen if tag in vocab.tags}
    wrong = diets.contradicted(vocab, [name for name in named if name in diets.KNOWN], items)
    if "quick" in named and (recipe["total_min"] or 0) > dishes.NOT_QUICK:
        wrong["quick"] = str(recipe["total_min"])
    if not wrong:
        return chosen
    remember(con, rid, None, "Took off a tag that can’t be right")
    details["doubted"] = [f"{diet}: {food}" for diet, food in wrong.items()]
    con.execute("UPDATE recipes SET details=? WHERE id=?", (json.dumps(details), rid))
    return [tag for tag in chosen if tag not in {named[diet] for diet in wrong}]


def rebuild(con, progress=lambda done, total: None):
    """Read every recipe again and bring its foods, tags, nutrition and search text up to date.

    progress: called now and then with how many recipes are done and how many there are

    Returns {"recipes", "changed", "learned", "failed"}: how many were looked at, how many changed, how many new foods came
    into the dictionary, and the recipes that couldn't be read.
    """
    from .substitutes import name_main_foods  # here, because that module needs this one

    name_main_foods(con)
    learned = {row[0] for row in con.execute("SELECT id FROM foods WHERE needs_review=1")}
    ids = [row["id"] for row in con.execute("SELECT id FROM recipes ORDER BY id")]
    changed, failed, known, again = 0, [], {}, set()
    for begin in range(0, len(ids), 200):
        progress(begin, len(ids))
        part, wrong = reread_many(con, ids[begin : begin + 200], known, again)
        changed += part
        failed += wrong
    finish(con)
    progress(len(ids), len(ids))
    now = {row[0] for row in con.execute("SELECT id FROM foods WHERE needs_review=1")}
    return {"recipes": len(ids), "changed": changed, "learned": len(now - learned), "failed": failed}


def reread_many(con, ids, known, again):
    """reread() for several recipes. One that can't be read stays as it is, and doesn't keep the others from it. Trouble with
    the database itself is raised.

    Foods that were only learned from recipes, and that nobody looked at, are learned afresh: "vegan shredded cheddar" may
    be something the dictionary knows by now.

    known: lines that were read already, kept from one call to the next. It is emptied when somebody changed the dictionary
    again: the learned foods that were found again so far. It is added to

    Returns (how many changed, the ids of those that couldn't be read).
    """
    stamp = "SELECT value FROM settings WHERE key='vocab_stamp'"
    if known.get(None) != con.execute(stamp).fetchone()[0]:
        known.clear()
    vocab, changed, failed = Vocab(con).as_new(con, again), 0, []
    for rid in ids:
        con.execute("SAVEPOINT one_recipe")
        try:
            changed += reread(con, rid, vocab, known)
        except (sqlite3.OperationalError, MemoryError):
            raise  # a full disk, for example: that isn't about this recipe, and would be the same for all the others
        except Exception:
            log.exception("Recipe %s couldn't be read again, and stays as it was", rid)
            con.execute("ROLLBACK TO one_recipe")
            failed.append(rid)
            known.clear()  # what it learned is gone again
            vocab = Vocab(con).as_new(con, again)
        con.execute("RELEASE one_recipe")
        again |= vocab.learned
    known[None] = con.execute(stamp).fetchone()[0]
    return changed, failed


def finish(con):
    """What is left to do once every recipe was read again: the search index, foods nobody uses, and the mark for is_due()."""
    con.execute("DELETE FROM recipe_fts WHERE rowid NOT IN (SELECT id FROM recipes)")
    forget_unused(con)
    con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('data_version', ?)", (str(VERSION),))


def search_again(con):
    """Make the search index from nothing, for when it is damaged or something is missing in it."""
    con.execute("DROP TABLE IF EXISTS recipe_fts")
    con.execute(db.FTS)
    for row in con.execute("SELECT id FROM recipes ORDER BY id").fetchall():
        index(con, row["id"])


def names_now(con):
    """The dictionary, and which recipes use what in it. Take this before changing a name, for catch_up() afterwards."""
    vocab = Vocab(con)
    uses = con.execute(
        "SELECT DISTINCT recipe_id, food_id FROM ingredients WHERE food_id IS NOT NULL"
    ).fetchall()
    tagged = con.execute("SELECT DISTINCT recipe_id, tag_id FROM recipe_tags").fetchall()
    return {**_names(vocab), "uses": [tuple(row) for row in uses], "tagged": [tuple(row) for row in tagged]}


def _names(vocab):
    """Copies of what the dictionary says, for comparing."""
    return {
        "foods": {number: dict(food) for number, food in vocab.foods.items()},
        "tags": {number: dict(tag) for number, tag in vocab.tags.items()},
        "food_keys": dict(vocab.food_keys),
        "tag_keys": dict(vocab.tag_keys),
    }


def catch_up(con, before):
    """Read the recipes again that a change to the dictionary can make a difference to. Returns how many were read.

    before: from names_now(), before the change

    That gives the same as rebuild(), which reads all of them, and takes a fraction of a second instead of many. Those are
    the recipes with a food or tag that was changed or is gone, and those with a line that has all the words of a new spelling.
    """
    from .substitutes import name_main_foods  # here, because that module needs this one

    name_main_foods(con)
    vocab = Vocab(con)
    now = _names(vocab)
    differs = lambda kind: {
        one for one in {*before[kind], *now[kind]} if before[kind].get(one) != now[kind].get(one)
    }
    foods, tags, spellings = differs("foods"), differs("tags"), differs("food_keys")
    new_words = {word for word in differs("tag_keys") if word in now["tag_keys"]}
    if any(now["tags"][now["tag_keys"][word]]["kind"] not in FOOD_KINDS for word in new_words):
        return rebuild(con)["recipes"]  # a new word for a course or a cuisine can be in any title
    foods |= {
        book["food_keys"][one] for book in (before, now) for one in spellings if one in book["food_keys"]
    }
    # Foods without values of their own are counted as the one their tag is named after
    names = {book["foods"][one]["name"] for book in (before, now) for one in foods if one in book["foods"]}
    foods |= {one for one, food in now["foods"].items() if food["tag"] in names}
    tags |= {now["tag_keys"][word] for word in new_words}
    wanted = {rid for rid, food in before["uses"] if food in foods} | {
        rid for rid, tag in before["tagged"] if tag in tags
    }
    words = [set(spelling.split()) for spelling in spellings if spelling in now["food_keys"]]
    if words:
        for row in con.execute("SELECT DISTINCT recipe_id, original FROM ingredients"):
            if row["recipe_id"] not in wanted:
                there = set(tokens(row["original"]))
                if any(spelling <= there for spelling in words):
                    wanted.add(row["recipe_id"])
    known: dict[str, dict] = {}
    for rid in sorted(wanted):
        reread(con, rid, vocab, known)
    forget_unused(con)
    return len(wanted)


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
