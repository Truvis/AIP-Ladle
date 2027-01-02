"""Recipes: who may see them, searching, saving, sharing and pictures. Importing is in importing.py.

The words used throughout:
    ctx   the request (see web.Ctx)
    rid   a recipe's id
    vocab the dictionary of standard names (see vocab.Vocab)
"""

import hashlib
import json
import re
import secrets
import shutil
from datetime import date
from urllib.parse import urlsplit

from starlette.responses import FileResponse, JSONResponse

from . import households, images, nutrition, upkeep
from .importer import same_page
from .ingredients import parse_block, part_used
from .steps import explain
from .vocab import Vocab, key
from .web import Fail, as_id, as_number, route

VISIBILITIES = ("public", "members", "household", "private")

# --- who may see what ----------------------------------------------------------------------------
#
# Every query that returns recipes goes through visible(). Private recipes are hidden from admins too: the app only shows
# them to their owner. One for a household is kept as a private recipe with "household_only", and shown to its people.

FOR_HOUSEHOLD = "({0}.household_only=1 AND {0}.household_id IS NOT NULL)"  # with the name of the table
# Who may see a recipe, as the app names it (one of VISIBILITIES)
SEEN_BY = (
    f"CASE WHEN r.visibility='private' AND {FOR_HOUSEHOLD.format('r')} THEN 'household' ELSE r.visibility END"
)


# Whether somebody belongs to the collection "c": it is theirs, or it is shared with them or a household they are in
IN_IT = (
    "(c.owner_id={0} OR EXISTS(SELECT 1 FROM collection_shares s WHERE s.collection_id=c.id AND (s.user_id={0} OR "
    "s.household_id IN (SELECT m.household_id FROM members m WHERE m.user_id={0}))))"
)


def shared_with(person, alias="r"):
    """An SQL condition for the recipes that a shared collection passes on to somebody.

    Only whoever added a recipe can pass it on, by putting it in a collection themselves, and only for as long as they
    belong to that collection. So nobody can give away a recipe that somebody else kept private.
    """
    return (
        "EXISTS(SELECT 1 FROM collection_recipes cr JOIN collections c ON c.id=cr.collection_id "
        f"WHERE cr.recipe_id={alias}.id AND cr.added_by={alias}.owner_id AND {IN_IT.format(int(person))} "
        f"AND {IN_IT.format(f'{alias}.owner_id')})"
    )


def seen_by_home(alias, household):
    """An SQL condition for what everybody in a household can see. household: its id, or the column that has it."""
    return (
        f"({alias}.visibility<>'private' OR ({alias}.household_only=1 AND {alias}.household_id={household}) OR "
        "EXISTS(SELECT 1 FROM collection_recipes cr JOIN collections c ON c.id=cr.collection_id "
        f"JOIN collection_shares h ON h.collection_id=c.id AND h.household_id={household} "
        f"WHERE cr.recipe_id={alias}.id AND cr.added_by={alias}.owner_id AND {IN_IT.format(f'{alias}.owner_id')}))"
    )


def by_link_too(ctx):
    """An SQL condition for what the secret link of a collection "c" shows of the recipes "r" that are in it ("cr").

    That is what everybody can see anyway, and the recipes that whoever made the collection put in themselves. Somebody who
    may add recipes can't publish one of theirs this way.
    """
    return (
        "(r.owner_id=c.owner_id AND cr.added_by=c.owner_id OR "
        f"r.visibility='public' AND {int(bool(ctx.settings['public_browsing']))})"
    )


def visible(ctx, alias="r", shared=True):
    """An SQL condition for the recipes this visitor may read. `alias` is the table's name in the query.

    shared: also count private recipes of others that a shared collection passes on. They can be read, but never changed.
    """
    if ctx.user:
        also = f" OR {shared_with(ctx.uid, alias)}" if shared else ""
        return (
            f"({alias}.visibility<>'private' OR {alias}.owner_id={int(ctx.uid)} OR ({FOR_HOUSEHOLD.format(alias)} "
            f"AND {alias}.household_id IN (SELECT household_id FROM members WHERE user_id={int(ctx.uid)})){also})"
        )
    return f"{alias}.visibility='public'" if ctx.settings["public_browsing"] else "0"


def get_visible(ctx, rid):
    """A recipe's row, if this visitor may read it. The answer is the same for "private" and "doesn't exist"."""
    recipe = ctx.one(
        "SELECT r.*, u.display_name AS owner FROM recipes r JOIN users u ON u.id=r.owner_id "
        f"WHERE r.id=? AND {visible(ctx)}",
        as_id(rid),
    )
    if not recipe:
        raise Fail("That recipe doesn't exist, or it's private.", 404)
    return recipe


def may_edit(ctx, recipe):
    """Whether this person may change a recipe that they can see: their own, one of a household they are in, or for an
    admin any that isn't private. A private one that a collection was shared with is only to read.
    """
    if not ctx.user:
        return False
    if recipe["owner_id"] == ctx.uid:
        return True
    if recipe["visibility"] == "private":
        return _is_for_household(recipe) and households.is_member(ctx, recipe["household_id"])
    return ctx.admin


def _is_for_household(recipe):
    """Whether only the people of a household can see a recipe."""
    return bool(recipe["visibility"] == "private" and recipe["household_only"] and recipe["household_id"])


def get_editable(ctx, rid):
    """A recipe's row, if this person may change it. See may_edit()."""
    recipe = get_visible(ctx, rid)
    if not may_edit(ctx, recipe):
        text = "Only the person who added this recipe can change it. You can save your own copy instead."
        raise Fail(text, 403)
    return recipe


def get_own(ctx, rid):
    """A recipe's row, if this person may decide what happens to it: delete it, share it, or choose who sees it. Those of
    a household can be edited by all its people, but this is for whoever added it, and for an admin who can see it.
    """
    recipe = get_editable(ctx, rid)
    if recipe["owner_id"] != ctx.uid and not ctx.admin:
        raise Fail("Only the person who added this recipe can do that.", 403)
    return recipe


# --- reading one recipe --------------------------------------------------------------------------


def full(ctx, recipe, explained=True):
    """Fill in a recipe's row with everything its page shows. Returns the same dict.

    Signed-in people also get their household's history: when it was made and when it is planned.

    explained: whether to work out what goes into each step. That takes longer than all the rest, so do without it for
               many recipes at once when nobody gets to see it.
    """
    rid = recipe["id"]
    for name in ("steps", "nutrition", "details"):
        recipe[name] = json.loads(recipe[name])
    recipe.pop("source_key", None)  # only for finding duplicates
    recipe.pop("looked_at", None)
    recipe["ingredients"] = ctx.all(
        "SELECT i.section, i.original, i.qty, i.qty_max, i.unit, i.rest, i.alt_qty, i.alt_unit, i.name, i.part, i.pos, "
        "f.name AS food, f.aisle, t.name AS tag "
        "FROM ingredients i LEFT JOIN foods f ON f.id=i.food_id LEFT JOIN tags t ON t.id=f.tag_id "
        "WHERE i.recipe_id=? ORDER BY i.pos, i.id",
        rid,
    )
    recipe["ingredients"] = _lines(recipe["ingredients"])
    recipe["facts"] = nutrition.read(ctx.con, rid)
    if explained:
        for step, about in zip(
            recipe["steps"],
            explain(recipe["steps"], recipe["ingredients"], recipe["notes"], recipe["title"]),
            strict=True,
        ):
            step["about"] = {"uses": about["uses"], "own": about["own"], "notes": about["notes"] or ""}
    recipe["tags"] = ctx.all(
        "SELECT t.name, t.kind, rt.source FROM recipe_tags rt JOIN tags t ON t.id=rt.tag_id "
        "WHERE rt.recipe_id=? AND rt.source<>'hidden' ORDER BY t.kind='staple', t.kind='ingredient', t.name",
        rid,
    )
    recipe["hidden_tags"] = [
        row["name"]
        for row in ctx.all(
            "SELECT t.name FROM recipe_tags rt JOIN tags t ON t.id=rt.tag_id WHERE recipe_id=? AND rt.source='hidden'",
            rid,
        )
    ]
    pictures = ctx.all("SELECT id FROM images WHERE recipe_id=? ORDER BY pos", rid)
    recipe["images"] = [picture["id"] for picture in pictures]
    recipe["reviews"] = ctx.all(
        "SELECT v.rating, v.comment, v.updated_at, u.display_name AS name, v.user_id=? AS mine FROM reviews v "
        "JOIN users u ON u.id=v.user_id WHERE v.recipe_id=? ORDER BY v.updated_at DESC",
        ctx.uid or 0,
        rid,
    )
    ratings = [review["rating"] for review in recipe["reviews"] if review["rating"]]
    recipe["rating"] = round(sum(ratings) / len(ratings), 1) if ratings else None
    recipe["mine"] = recipe["owner_id"] == ctx.uid
    recipe["can_edit"] = may_edit(ctx, recipe)
    recipe["can_decide"] = recipe["mine"] or ctx.admin and recipe["can_edit"]  # see get_own()
    if not recipe["can_decide"]:
        recipe.pop("share_token", None)  # knowing it would let them pass a private recipe on
    if _is_for_household(recipe):
        recipe["visibility"] = "household"
    if ctx.user and recipe["visibility"] in ("household", "private") and not recipe["can_edit"]:
        recipe["visibility"] = "shared"  # it is here because of a collection
    del recipe["household_only"]
    belongs = ctx.user and ctx.one(  # the names of other households are nobody's business
        "SELECT h.id, h.name FROM households h JOIN members m ON m.household_id=h.id WHERE h.id=? AND m.user_id=?",
        recipe.pop("household_id"),
        ctx.uid,
    )
    recipe["household"] = belongs or None
    if ctx.user:
        recipe.update(_history(ctx, rid))
    return recipe


def _lines(rows):
    """Put the further foods of a line ("sugar + salt") in the "more" of the line itself."""
    lines: list[dict] = []
    for row in rows:
        place, part = row.pop("pos"), row["part"]
        if part and lines:
            lines[-1]["more"].append(row)
        else:
            lines.append({**row, "more": [], "pos": place})
    for line in lines:
        del line["pos"], line["part"]  # the aisle is needed once more, to explain the steps
        line["take"] = part_used(line["original"], line["food"] or "")
    return lines


def _history(ctx, rid):
    """What the signed-in person and their household did with a recipe."""
    return {
        "favorite": bool(
            ctx.one("SELECT 1 FROM favorites WHERE user_id=? AND recipe_id=?", ctx.uid, rid),
        ),
        "made": ctx.all(
            "SELECT day FROM plan WHERE household_id=? AND recipe_id=? AND made=1 ORDER BY day DESC LIMIT 50",
            ctx.hid,
            rid,
        ),
        "planned": ctx.all(
            "SELECT day, meal FROM plan WHERE household_id=? AND recipe_id=? AND made=0 AND day>=? "
            "ORDER BY day LIMIT 5",
            ctx.hid,
            rid,
            date.today().isoformat(),
        ),
    }


@route("/api/recipes/{id:int}")
def read(ctx):
    """One recipe. Who may change it also gets its "version", to send along as "based_on" when saving it."""
    recipe = full(ctx, get_visible(ctx, ctx.path["id"]))
    return {**recipe, "version": _fingerprint(ctx, recipe["id"])} if recipe["can_edit"] else recipe


@route("/api/shared/{token}")
def shared(ctx):
    """One recipe, opened with its secret link. Works for anyone, even when the recipe is private."""
    recipe = ctx.one(
        "SELECT r.*, u.display_name AS owner FROM recipes r JOIN users u ON u.id=r.owner_id WHERE r.share_token=?",
        ctx.path["token"],
    )
    if not recipe:
        raise Fail("This link has been switched off.", 404)
    out = full(ctx, recipe)
    out.pop("share_token", None)
    out["reviews"] = []  # comments were written for the people on this site
    return out


# --- searching -----------------------------------------------------------------------------------


def ingredient_clause(vocab, text):
    """An SQL condition for "uses this ingredient", whichever way it was typed.

    A general word finds everything with that tag: "chicken" finds thighs, wings and whole birds.
    A specific one finds just that food: "chicken thighs", or "chicken broth", which has no tag.
    A word the dictionary doesn't know is looked for in the text of the ingredients.

    Returns (condition, its values, the standard name).
    """
    typed = key(text)
    tag, _ = vocab.tag_for(text)
    food = vocab.foods.get(vocab.food_keys.get(typed))
    is_general = tag and food and key(food["name"]) == key(tag["name"])
    # "coriander" on its own is stored as the spice, but someone searching for it means the herb.
    if food and not is_general and typed not in vocab.tag_names and not (tag and tag["name"] == "cilantro"):
        condition = "EXISTS(SELECT 1 FROM ingredients x WHERE x.recipe_id=r.id AND x.food_id=?)"
        return condition, [food["id"]], food["name"]
    if tag:
        condition = (
            "(EXISTS(SELECT 1 FROM ingredients x JOIN foods xf ON xf.id=x.food_id "
            "WHERE x.recipe_id=r.id AND xf.tag_id=?) "
            "OR EXISTS(SELECT 1 FROM recipe_tags x WHERE x.recipe_id=r.id AND x.tag_id=? AND x.source<>'hidden'))"
        )
        return condition, [tag["id"], tag["id"]], tag["name"]
    escaped = re.sub(r"([%_\\])", r"\\\1", text.strip())  # so "100%" is looked for as it is
    condition = "EXISTS(SELECT 1 FROM ingredients x WHERE x.recipe_id=r.id AND x.original LIKE ? ESCAPE '\\')"
    return condition, [f"%{escaped}%"], text.strip()


def fits(words, text):
    """Whether a line of a recipe has one of the words of a substitute: "yolk, yolks" and "3 egg yolks"."""
    return any(
        re.search(rf"(?<!\w){re.escape(word.strip())}s?(?!\w)", text, re.I)
        for word in words.split(",")
        if word.strip()
    )


def stands_in(ctx, vocab, text):
    """An SQL condition for lines of recipes in which an ingredient works as a substitute, or None if there are none.

    text: the ingredient, as for ingredient_clause(). A general word counts for everything with that tag.

    The condition is about a row "x" of the ingredients table. It goes by the same rules as the choices on a recipe's page:
    a list for one kind of a food ("egg yolks") goes before the general one, and a line with two foods has no choices.
    Returns (condition, its values, {food id: name of the substitute}).
    """
    typed = key(text)
    tag, _ = vocab.tag_for(text)
    food = vocab.foods.get(vocab.food_keys.get(typed))
    if food and not (tag and key(food["name"]) == key(tag["name"])) and typed not in vocab.tag_names:
        wanted = {food["id"]}
    elif tag:
        wanted = {one["id"] for one in vocab.foods.values() if one["tag_id"] == tag["id"]}
    else:
        return None
    special: dict[int, set[str]] = {}
    found: list[dict] = []
    for row in ctx.all(
        "SELECT food_id, words, main_food_id FROM substitutes WHERE state<>'removed' ORDER BY pos, id"
    ):
        if row["words"]:
            special.setdefault(row["food_id"], set()).add(row["words"])
        if row["main_food_id"] in wanted and row["food_id"] not in wanted:
            found.append(row)
    if not found:
        return None
    ctx.con.create_function("fits", 2, lambda words, line: fits(words or "", line or ""), deterministic=True)
    plain = {row["food_id"] for row in found if not row["words"] and row["food_id"] not in special}
    parts = [f"x.food_id IN ({','.join(map(str, plain))})"] if plain else []
    values = []
    for row in found:
        if row["food_id"] in plain:
            continue
        if row["words"]:
            parts.append(f"x.food_id={row['food_id']} AND fits(?, x.original)")
            values.append(row["words"])
        else:  # the general list, for lines that no list for one kind goes with
            parts.append(f"x.food_id={row['food_id']} AND NOT fits(?, x.original)")
            values.append(",".join(special[row["food_id"]]))
    alone = "x.part='' AND NOT EXISTS(SELECT 1 FROM ingredients y WHERE y.recipe_id=x.recipe_id AND y.pos=x.pos AND y.part IN ('+','&'))"
    names: dict[int, str] = {}
    for row in found:
        names.setdefault(row["food_id"], vocab.foods[row["main_food_id"]]["name"])
    return f"({alone} AND ({' OR '.join(f'({part})' for part in parts)}))", values, names


# How the list can be sorted. Recipes without a value go last, and equal ones are put in a fixed order so
# that "show more" never skips or repeats any.
SORTS = {
    "newest": "r.id DESC",
    "title": "r.title COLLATE NOCASE, r.id",
    "rating": "rating IS NULL, rating DESC, r.title COLLATE NOCASE, r.id",
    "quickest": "r.total_min IS NULL, r.total_min, r.title COLLATE NOCASE, r.id",
    "most_made": "times_made DESC, r.title COLLATE NOCASE, r.id",
    "longest_ago": "times_made=0, last_made, r.title COLLATE NOCASE, r.id",
    # by what is in a serving
    "protein": "protein IS NULL, protein DESC, r.title COLLATE NOCASE, r.id",
    "fiber": "fiber IS NULL, fiber DESC, r.title COLLATE NOCASE, r.id",
    "calories": "calories IS NULL, calories, r.title COLLATE NOCASE, r.id",
    "carbs": "carbs IS NULL, carbs, r.title COLLATE NOCASE, r.id",
    "sodium": "sodium IS NULL, sodium, r.title COLLATE NOCASE, r.id",
}
MOST_AT_ONCE = 200  # recipes in one answer

# What can be missing in a recipe "r", as SQL conditions. Settings, Tools counts them, and the list can be filtered by them.
UNREAD = (  # a line without a food, apart from those of which an admin said that they aren't one
    "i.food_id IS NULL AND i.name<>'' AND NOT EXISTS(SELECT 1 FROM aliases a WHERE a.scope='food' AND a.food_id IS NULL "
    "AND a.label=i.name COLLATE NOCASE)"
)
GAPS = {
    "unclear": "r.unclear>0",
    "no_nutrition": "NOT EXISTS(SELECT 1 FROM nutrition n WHERE n.recipe_id=r.id AND n.source<>'')",
    "estimated": "EXISTS(SELECT 1 FROM nutrition n WHERE n.recipe_id=r.id AND n.source IN ('estimate','ai'))",
    "no_picture": "NOT EXISTS(SELECT 1 FROM images i WHERE i.recipe_id=r.id)",
    "no_time": "r.total_min IS NULL",
    "no_servings": "r.servings IS NULL",
    "no_steps": "r.steps='[]'",
    "odd_nutrition": "EXISTS(SELECT 1 FROM nutrition n WHERE n.recipe_id=r.id AND n.source='site' AND n.counted>0 "
    "AND n.calories>0 AND (n.calories>n.counted*2 OR n.calories*2<n.counted))",  # as nutrition._in_doubt() has it
    # A serving with this much in it is rather a whole cake, or a dish for six
    "odd_servings": "r.servings IS NOT NULL AND EXISTS(SELECT 1 FROM nutrition n WHERE n.recipe_id=r.id AND n.calories>1400)",
    # Many pages simply have no notes, so only those that nobody has looked at count
    "no_notes": "r.source_url<>'' AND r.notes='' AND r.looked_at=''",
    "unread": f"EXISTS(SELECT 1 FROM ingredients i WHERE i.recipe_id=r.id AND {UNREAD})",
}


def _order_list(ids):
    """SQL that puts recipes in the order of a list of ids. Others go last."""
    if not ids:
        return SORTS["newest"]
    cases = " ".join(f"WHEN {int(rid)} THEN {place}" for place, rid in enumerate(ids))
    return f"CASE r.id {cases} ELSE {len(ids)} END, r.id DESC"


def _whole(text, default, most=2**31):
    """A whole number from the address, or the default."""
    return min(int(text), most) if text and re.fullmatch(r"\d{1,9}", text) else default


class _Filter:
    """Collects the conditions of a search and their values, in the same order."""

    def __init__(self, condition):
        """condition: what has to be true for every recipe that is looked at, in SQL"""
        self.conditions, self.each = [condition], [()]

    def add(self, condition, *values):
        """One more condition that has to hold."""
        self.conditions.append(condition)
        self.each.append(values)

    @property
    def values(self):
        """All values together."""
        return [value for values in self.each for value in values]

    @property
    def sql(self):
        """Everything after WHERE."""
        return " AND ".join(self.conditions)


@route("/api/recipes")
def search(ctx):
    """The recipe list, filtered and sorted. Everything after "?" is optional:

    q                        words to look for
    with, without            ingredients to require or avoid. Can be repeated.
    tag                      tags to require. Can be repeated.
    max_min                  the longest total time in minutes
    min_protein, max_carbs …  the least or most of a nutrition fact in one serving (see nutrition.FACTS). Recipes
                             whose nutrition isn't known are left out.
    favorites, mine, never_made   "1" to show only those (signed in)
    household                the id of one of your households, for the recipes that its people added there. "public" for
                             those that everyone can see.
    collection               a collection's id
    gap                      one of GAPS, for the recipes that miss something, such as no_servings (signed in)
    since                    only those that were added on this day or later, YYYY-MM-DD
    subs                     "1" to also find recipes in which an ingredient works as a substitute: for each "with", and for
                             "q" when it names a food. Recipes that have it themselves go first, and the others say in
                             "instead" what it would replace: [{"use": "rice", "for": "couscous"}].
    have, pantry             "what can I make?": foods at hand, and "1" to include the pantry
    sort                     one of SORTS, or "random" with a seed
    limit, offset            which part of the list

    Returns the number of matches, this part of the list, and the standard names of the ingredients asked for. Without
    "subs", "with_subs" says how many more recipes there would be with it (0 when that makes no difference).
    """
    query, vocab = ctx.query, Vocab(ctx.con)
    swaps = _Swaps(ctx, vocab, query.get("subs") == "1")
    where, resolved, by_relevance, text = filtered(ctx, vocab, swaps)
    sort = query.get("sort")
    order = SORTS.get(sort, SORTS["newest"])
    if sort == "random":
        # A shuffle that comes out the same for the same seed, so the next part of the list continues it.
        seed = _whole(query.get("seed"), 1)
        order = f"((r.id * 7919 + {seed}) * 104729 + r.id * r.id * {seed % 997 + 1}) % 1000003, r.id"

    if text and not sort:
        order = by_relevance

    missing = None
    have = [name[:100] for name in query.getlist("have") if name.strip()][:60]
    if ctx.user and query.get("pantry"):
        pantry = "SELECT f.name FROM pantry p JOIN foods f ON f.id=p.food_id WHERE p.household_id=? "
        pantry += "AND (p.qty IS NULL OR p.qty>0)"
        have += [food["name"] for food in ctx.all(pantry, ctx.hid)]
    if have or query.get("pantry"):
        missing = _what_is_missing(ctx, vocab, have, where)
        order = _order_list(list(missing))
        where.add("r.id IN (%s)" % (",".join(map(str, missing)) or "0"))

    first, first_values = swaps.first()
    if first and missing is None:
        order = f"{first}, {order}"
    limit = _whole(query.get("limit"), 48, MOST_AT_ONCE)
    offset = _whole(query.get("offset"), 0)
    recipes = _list_rows(ctx, where, order, limit, offset, first_values if first and missing is None else [])
    swaps.explain(recipes)
    for recipe in recipes if missing is not None else ():
        recipe["missing"] = missing[recipe["id"]]
    total = ctx.con.execute(f"SELECT COUNT(*) FROM recipes r WHERE {where.sql}", where.values).fetchone()[0]
    more = swaps.others(where, total) if not offset and missing is None else 0
    return {"total": total, "recipes": recipes, "resolved": resolved, "with_subs": more}


def filtered(ctx, vocab, swaps=None):
    """The conditions for the filters in the address, apart from "what can I make?". See search() for what they are.

    swaps: collects what is needed to search with substitutes. Without it, they aren't looked at.

    Returns (a _Filter, the standard names of the ingredients asked for, SQL that puts the best matches first, the words).
    """
    query, where, by_relevance = ctx.query, _Filter(visible(ctx)), ""
    swaps = swaps or _Swaps(ctx, vocab, query.get("subs") == "1")
    resolved: dict[str, list[str]] = {"with": [], "without": []}
    text = (query.get("q") or "").strip()[:200]
    if text:
        by_relevance = _filter_text(ctx, vocab, where, text, swaps)
    for name, prefix in (("with", ""), ("without", "NOT ")):
        for typed in query.getlist(name)[:20]:
            if typed.strip():
                condition, values, label = ingredient_clause(vocab, typed[:100])
                if name == "with":
                    condition, values = swaps.widen(typed[:100], condition, values, len(where.conditions))
                where.add(prefix + condition, *values)
                resolved[name].append(label)
    for typed in query.getlist("tag")[:20]:
        tag, _ = vocab.tag_for(typed[:100])
        where.add(
            "EXISTS(SELECT 1 FROM recipe_tags x WHERE x.recipe_id=r.id AND x.tag_id=? AND x.source<>'hidden')",
            tag["id"] if tag else 0,  # an unknown tag matches nothing
        )
    if query.get("max_min"):
        where.add("r.total_min<=?", _whole(query["max_min"], 0))
    for name in nutrition.FACTS:
        for prefix, sign in (("min_", ">="), ("max_", "<=")):
            limit_to = as_number(query.get(prefix + name), 100_000)
            if limit_to is None and query.get(prefix + name) in ("0", "0.0"):
                limit_to = 0.0
            if limit_to is not None:
                where.add(
                    f"EXISTS(SELECT 1 FROM nutrition x WHERE x.recipe_id=r.id AND x.{name}{sign}?)", limit_to
                )
    if query.get("collection"):
        where.add(
            "EXISTS(SELECT 1 FROM collection_recipes x JOIN collections c ON c.id=x.collection_id "
            f"WHERE x.recipe_id=r.id AND c.id=? AND (c.visibility='public' OR {IN_IT.format(int(ctx.uid or 0))}))",
            _whole(query["collection"], 0),
        )
    if ctx.user:
        _filter_member(ctx, where)
    return where, resolved, by_relevance, text


class _Swaps:
    """The part of a search that is about substitutes. See stands_in()."""

    def __init__(self, ctx, vocab, on):
        """on: whether recipes count that only have a substitute for what somebody asked for"""
        self.ctx, self.vocab, self.on = ctx, vocab, on
        self.found = (
            []
        )  # (place in the conditions, the condition and values for "has it", the answer of stands_in)

    def widen(self, text, condition, values, place):
        """The condition for "uses this ingredient", with the recipes added in which it can replace something."""
        found = stands_in(self.ctx, self.vocab, text)
        if not found:
            return condition, values
        self.found.append((place, condition, values, found))
        return self._either(condition, values, found) if self.on else (condition, values)

    @staticmethod
    def _either(condition, values, found):
        """Has it, or has something it can replace."""
        exists = f"EXISTS(SELECT 1 FROM ingredients x WHERE x.recipe_id=r.id AND {found[0]})"
        return f"({condition} OR {exists})", [*values, *found[1]]

    def first(self):
        """SQL that puts recipes which have everything themselves before the others, and its values."""
        if not self.on or not self.found:
            return "", []
        has = " AND ".join(condition for _, condition, _, _ in self.found)
        return f"NOT ({has})", [value for _, _, values, _ in self.found for value in values]

    def explain(self, recipes):
        """Add to each recipe what the ingredient would replace, where it isn't in the recipe itself."""
        ids = ",".join(str(recipe["id"]) for recipe in recipes)
        if not self.on or not ids:
            return
        by_id = {recipe["id"]: recipe for recipe in recipes}
        for _, condition, values, (swap, swap_values, names) in self.found:
            for row in self.ctx.all(
                "SELECT x.recipe_id, x.food_id, f.name FROM ingredients x JOIN foods f ON f.id=x.food_id "
                f"JOIN recipes r ON r.id=x.recipe_id WHERE r.id IN ({ids}) AND {swap} AND NOT {condition} "
                "GROUP BY x.recipe_id ORDER BY x.recipe_id, x.pos",
                *swap_values,
                *values,
            ):
                by_id[row["recipe_id"]].setdefault("instead", []).append(
                    {"use": names[row["food_id"]], "for": row["name"]}
                )

    def others(self, where, total):
        """How many more recipes there would be with substitutes, when they weren't asked for."""
        if self.on or not self.found:
            return 0
        conditions, values = list(where.conditions), []
        wide = {place: self._either(condition, own, found) for place, condition, own, found in self.found}
        for place, own in enumerate(where.each):
            conditions[place], more = wide.get(place, (conditions[place], own))
            values += more
        sql = f"SELECT COUNT(*) FROM recipes r WHERE {' AND '.join(conditions)}"
        return self.ctx.con.execute(sql, values).fetchone()[0] - total


def _filter_text(ctx, vocab, where, text, swaps):
    """Keep recipes that contain all the words. Returns SQL that puts the best matches first."""
    words = re.findall(r"\w+", text)[:12]
    # Each word is quoted, so nothing in it is taken as a search command. The * also finds longer words,
    # which makes results appear while someone is still typing.
    match = " AND ".join(f'"{word}"*' for word in words) or '""'
    condition, values = "r.id IN (SELECT rowid FROM recipe_fts WHERE recipe_fts MATCH ?)", [match]
    place = len(where.conditions)
    if vocab.food_keys.get(key(text)) or vocab.tag_for(text)[0]:  # "scallions" also finds "green onion"
        uses, uses_values, _ = ingredient_clause(vocab, text)
        condition, values = f"({condition} OR {uses})", values + uses_values
        condition, values = swaps.widen(text, condition, values, place)
    where.add(condition, *values)
    # A match in the title counts most, then tags, then ingredients.
    ranked = ctx.con.execute(
        "SELECT rowid FROM recipe_fts WHERE recipe_fts MATCH ? ORDER BY bm25(recipe_fts,10,2,3,5,1) LIMIT 500",
        (match,),
    )
    return _order_list([row[0] for row in ranked])


def _filter_member(ctx, where):
    """The filters that only make sense for someone who is signed in."""
    household = ctx.query.get("household")
    if household == "public":
        where.add("r.visibility='public'")
    elif household:
        where.add(
            "r.household_id=? AND r.household_id IN (SELECT household_id FROM members WHERE user_id=?)",
            _whole(household, 0),
            ctx.uid,
        )
    if ctx.query.get("mine"):
        where.add("r.owner_id=?", ctx.uid)
    if ctx.query.get("gap"):
        where.add(f"{GAPS.get(ctx.query['gap'], '0')} AND {visible(ctx, shared=False)}")
    if ctx.query.get("since"):
        where.add(
            "r.created_at>=?", _published(ctx.query["since"]) or "9999"
        )  # nothing, for what isn't a day
    if ctx.query.get("favorites"):
        where.add("EXISTS(SELECT 1 FROM favorites x WHERE x.recipe_id=r.id AND x.user_id=?)", ctx.uid)
    if ctx.query.get("never_made"):
        where.add(
            "NOT EXISTS(SELECT 1 FROM plan x WHERE x.recipe_id=r.id AND x.made=1 AND x.household_id=?)",
            ctx.hid,
        )


def _list_rows(ctx, where, order, limit, offset, order_values=()):
    """The rows for the recipe list, each with its first picture, rating, tags and history."""
    uid, hid = ctx.uid or 0, ctx.hid if ctx.user else 0
    rows = ctx.all(
        f"""SELECT r.id, r.title, r.total_min, r.servings, {SEEN_BY} AS visibility, r.owner_id={int(uid)} AS mine,
        CASE WHEN {SEEN_BY}='household' THEN (SELECT h.name FROM households h JOIN members m ON m.household_id=h.id
        WHERE h.id=r.household_id AND m.user_id={int(uid)}) END AS household,
        (SELECT id FROM images i WHERE i.recipe_id=r.id ORDER BY pos LIMIT 1) AS image,
        (SELECT ROUND(AVG(rating),1) FROM reviews v WHERE v.recipe_id=r.id) AS rating,
        EXISTS(SELECT 1 FROM favorites f WHERE f.recipe_id=r.id AND f.user_id={int(uid)}) AS favorite,
        (SELECT MAX(day) FROM plan p WHERE p.recipe_id=r.id AND p.made=1 AND p.household_id={int(hid)}) AS last_made,
        (SELECT COUNT(*) FROM plan p WHERE p.recipe_id=r.id AND p.made=1 AND p.household_id={int(hid)}) AS times_made,
        n.calories, n.protein, n.fiber, n.carbs, n.sodium, n.source AS nutrition_source
        FROM recipes r LEFT JOIN nutrition n ON n.recipe_id=r.id WHERE {where.sql} ORDER BY {order} LIMIT ? OFFSET ?""",
        *where.values,
        *order_values,
        limit,
        offset,
    )
    # One query for all tags is far quicker than one for each recipe.
    tags: dict[int, list[str]] = {}
    ids = ",".join(str(row["id"]) for row in rows) or "0"
    for rid, name in ctx.con.execute(
        "SELECT rt.recipe_id, t.name FROM recipe_tags rt JOIN tags t ON t.id=rt.tag_id "
        f"WHERE rt.recipe_id IN ({ids}) AND rt.source<>'hidden' ORDER BY t.kind='staple', t.kind='ingredient', t.id"
    ):
        tags.setdefault(rid, []).append(name)
    for row in rows:
        row["tags"] = tags.get(row["id"], [])
        if not row["mine"] and (
            row["visibility"] == "private" or row["visibility"] == "household" and not row["household"]
        ):
            row["visibility"] = "shared"  # it is here because of a collection
    return rows


def _what_is_missing(ctx, vocab, have, where):
    """For "what can I make?": recipes that use something at hand, and what else each one needs.

    Staples such as salt, oil and broth don't count. They are taken as given.

    Returns {recipe id: [names of missing foods]}, fewest missing first. Among equals, the recipe that uses
    the most of what is there comes first.
    """
    foods, tags = set(), set()
    for name in have:
        food = vocab.foods.get(vocab.food_keys.get(key(name)))
        tag, _ = vocab.tag_for(name)
        if food:
            foods.add(food["id"])
        # "Chicken" covers any cut, but "chicken thighs" doesn't cover a whole chicken.
        if tag and (not food or key(food["name"]) == key(tag["name"]) or key(tag["name"]) == key(name)):
            tags.add(tag["id"])

    rows = ctx.con.execute(
        "SELECT r.id AS rid, i.pos, i.part, f.name, f.id AS food_id, f.tag_id FROM recipes r "
        "JOIN ingredients i ON i.recipe_id=r.id JOIN foods f ON f.id=i.food_id "
        "JOIN tags t ON t.id=f.tag_id AND (t.kind='ingredient' OR i.part='or') "
        f"WHERE {where.sql}",
        where.values,
    ).fetchall()
    at_hand = {
        (row["rid"], row["food_id"]) for row in rows if row["food_id"] in foods or row["tag_id"] in tags
    }
    # "Butter or olive oil": having either one is enough.
    replaced = {
        (row["rid"], row["pos"])
        for row in rows
        if row["part"] == "or" and (row["rid"], row["food_id"]) in at_hand
    }
    needed: dict[int, dict[str, bool]] = {}  # recipe -> name of a food -> whether it is at hand
    for row in rows:
        if row["part"] != "or":
            have_it = (row["rid"], row["food_id"]) in at_hand or (row["rid"], row["pos"]) in replaced
            needed.setdefault(row["rid"], {})[row["name"]] = have_it
    missing = {
        rid: [name for name, have_it in uses.items() if not have_it]
        for rid, uses in needed.items()
        if any(uses.values())
    }
    best_first = sorted(missing, key=lambda rid: (len(missing[rid]), -len(needed[rid]), -rid))
    return {rid: missing[rid] for rid in best_first}


# --- saving --------------------------------------------------------------------------------------


def rows_from(value, what, most):
    """A list from the editor. Text is split into lines; anything else counts as empty."""
    if isinstance(value, str):
        value = value.splitlines()
    if not isinstance(value, list):
        return []
    if len(value) > most:
        raise Fail(f"That's more than {most} {what}.")
    return value


def _text(data, name, most):
    """A piece of text from the editor, trimmed and cut to length. Anything that isn't text counts as empty."""
    value = data.get(name)
    return str(value).strip()[:most] if isinstance(value, (str, int, float)) else ""


def _minutes(value):
    """Whole minutes, or None. The limit is about two months, for things like vanilla extract."""
    number = as_number(value, 100_000)
    return int(number) or None if number else None


def _published(value):
    """The day a recipe first appeared, as YYYY-MM-DD, or ""."""
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        return ""


def _details(value):
    """What a site said about its recipe, from an import (see importer._details). Anything else is left out."""
    out: dict = {}
    for name, kind in DETAILS.items():
        found = value.get(name) if isinstance(value, dict) else None
        if kind is list and isinstance(found, list):
            out[name] = [str(item)[:80] for item in found if isinstance(item, (str, int, float))][:40]
        elif kind is str and isinstance(found, str):
            out[name] = (
                safe_url(found[:1000]) if name in ("video", "based_on", "found_on") else found.strip()[:200]
            )
        elif kind is int:
            out[name] = as_number(found, 10**9)
    return {name: found for name, found in out.items() if found}


DETAILS = {
    **dict.fromkeys(("rating", "rating_count"), int),
    **dict.fromkeys(("category", "cuisine", "keywords", "diet", "equipment", "read_by", "doubted"), list),
    **dict.fromkeys(
        (
            *(
                "updated",
                "method",
                "cost",
                "language",
                "publisher",
                "video",
                "photo_credit",
                "based_on",
                "found_on",
            ),
            *("from_app", "difficulty", "added"),
        ),
        str,
    ),
}


def safe_url(url):
    """A complete web link, or "" for anything else. Keeps "javascript:" links from ever reaching a page."""
    try:
        parts = urlsplit(url or "")
        usable = parts.scheme.lower() in ("http", "https") and parts.hostname
        parts.port  # noqa: B018  (reading it raises an error for a port that isn't a number)
    except ValueError:
        return ""
    return url if usable and not re.search(r"\s", url) else ""


def resolve_tags(ctx, vocab, names, create=True):
    """Turn typed names into standard tags.

    create: whether an unknown name may become a new tag. A member's new tag is flagged for an admin to check.

    Returns (tag ids, notes). The notes tell the person about names that were changed or left out.
    """
    ids, notes = [], []
    for name in names:
        name = re.sub(r"\s+", " ", str(name if name is not None else "")).strip()[:50]
        if not name:
            continue
        tag, reason = vocab.tag_for(name)
        may_create = create and (ctx.admin or ctx.settings["members_create_tags"])
        if not tag and reason == "unknown" and may_create:
            tag_id = ctx.con.execute(
                "INSERT INTO tags(name, kind, needs_review) VALUES(?, 'other', ?)",
                (name.lower(), int(not ctx.admin)),
            ).lastrowid
            tag = {"id": tag_id, "name": name.lower(), "kind": "other"}
            vocab.tags[tag_id] = tag  # so the same new name twice in one request makes one tag
            vocab.tag_names[key(name)] = tag_id
        if tag:
            ids.append(tag["id"])
        if not create:
            continue
        if tag and tag["name"] != name.lower():
            notes.append(f"“{name}” was saved as “{tag['name']}”.")
        elif not tag and reason == "staple":
            notes.append(f"“{name}” is a pantry staple, so it isn't used as a tag.")
        elif not tag and reason == "unknown":
            notes.append(f"“{name}” isn't a standard tag. Ask an admin to add it.")
    return list(dict.fromkeys(ids)), notes


def remember(ctx, rid, why):
    """Keep a recipe as it is before this request changes it. See upkeep.remember()."""
    upkeep.remember(ctx.con, rid, ctx.uid, why)


def _fingerprint(ctx, rid):
    """A short text that is another one as soon as somebody changes what a recipe says."""
    data = upkeep.as_data(ctx.con, rid)
    for name in ("tags", "hidden_tags"):
        data[name] = sorted(data[name])
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]


def _last_to_change(ctx, rid):
    """Who changed a recipe last, for the start of a sentence."""
    last = ctx.one(
        "SELECT v.user_id, u.display_name AS name FROM revisions v LEFT JOIN users u ON u.id=v.user_id "
        "WHERE v.recipe_id=? ORDER BY v.id DESC LIMIT 1",
        rid,
    )
    if last and last["user_id"] == ctx.uid:
        return "You"
    return last["name"] if last and last["name"] else "Somebody"


@route("/api/recipes/{id:int}/versions", need="user")
def versions(ctx):
    """How this recipe was before its latest changes, newest first: when, what changed it and by whom."""
    recipe = get_editable(ctx, ctx.path["id"])
    rows = ctx.all(
        "SELECT v.id, v.created_at, v.why, v.data, u.display_name AS name FROM revisions v "
        "LEFT JOIN users u ON u.id=v.user_id WHERE v.recipe_id=? ORDER BY v.id DESC",
        recipe["id"],
    )
    return {"versions": [{**row, "data": json.loads(row["data"])} for row in rows]}


@route("/api/recipes/{id:int}/versions/{version:int}", "POST", "user")
def version_restore(ctx):
    """Bring a recipe back to an earlier version. How it is now is kept as well, so this can be undone too."""
    recipe = get_editable(ctx, ctx.path["id"])
    found = ctx.one("SELECT * FROM revisions WHERE id=? AND recipe_id=?", ctx.path["version"], recipe["id"])
    if not found:
        raise Fail("That version is no longer kept.", 404)
    remember(ctx, recipe["id"], "Went back to an earlier version")
    write(ctx, json.loads(found["data"]), recipe["id"])


def _new_id(con):
    """An id that was never used before.

    SQLite would hand out the id of a deleted recipe again, and old bookmarks, shopping lists and copies kept
    for offline use would then lead to somebody else's recipe.
    """
    row = con.execute("SELECT value FROM settings WHERE key='last_recipe_id'").fetchone()
    highest = con.execute("SELECT COALESCE(MAX(id), 0) FROM recipes").fetchone()[0]
    new = max(int(row[0]) if row else 0, highest) + 1
    con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('last_recipe_id', ?)", (str(new),))
    return new


def _read_steps(data):
    """The method from the editor, as a list of {"section", "text"} without empty steps."""
    steps = []
    for step in rows_from(data.get("steps"), "steps", 200):
        step = step if isinstance(step, dict) else {"text": step}
        text = _text(step, "text", 5000)
        if text:
            steps.append({"section": _text(step, "section", 100), "text": text})
    return steps


def _read_values(ctx, data, rid, title, steps):
    """The columns of the recipes table, from the editor's data."""
    old = (
        ctx.one("SELECT owner_id, visibility, household_id, household_only FROM recipes WHERE id=?", rid)
        if rid
        else None
    )
    if old and not (old["owner_id"] == ctx.uid or ctx.admin):  # see get_own()
        seen_by = {name: old[name] for name in ("visibility", "household_id", "household_only")}
    else:
        seen_by = _seen_by(ctx, data.get("visibility"), data.get("household_id"), old)
    nutrition = data.get("nutrition") if isinstance(data.get("nutrition"), dict) else {}
    if rid is not None and "details" not in data:  # an editor that doesn't know about them mustn't erase them
        details = ctx.one("SELECT details FROM recipes WHERE id=?", rid)["details"]
    else:
        details = json.dumps(_details(data.get("details")))
    link = safe_url(_text(data, "source_url", 1000))
    prep, cook, total = (_minutes(data.get(name)) for name in ("prep_min", "cook_min", "total_min"))
    return {
        "title": title,
        "description": _text(data, "description", 3000),
        "servings": as_number(data.get("servings")),
        "yield_text": _text(data, "yield_text", 80),
        "prep_min": prep,
        "cook_min": cook,
        "total_min": total or ((prep or 0) + (cook or 0) or None),
        "source_url": link,
        "source_key": same_page(link),
        "details": details,
        "source_name": _text(data, "source_name", 120),
        "author": _text(data, "author", 200),
        "published": _published(data.get("published")),
        "notes": _text(data, "notes", 10_000),
        "steps": json.dumps(steps),
        **seen_by,
        "nutrition": json.dumps({str(k)[:40]: str(v)[:60] for k, v in list(nutrition.items())[:20]}),
    }


def _seen_by(ctx, wanted, household_id, old=None):
    """The columns for who can see a recipe: {"visibility", "household_id", "household_only"}.

    wanted: one of VISIBILITIES. Nothing keeps it as it was, or takes the person's own choice for new recipes.
    household_id: which of their households it is for. By default the one it was for already, or the one they are in now.
    old: the recipe as it was
    """
    if (
        wanted and wanted not in VISIBILITIES
    ):  # better to refuse than to show it to people who shouldn't see it
        raise Fail(f"Who can see it has to be one of: {', '.join(VISIBILITIES)}.")
    if not wanted:
        if old:
            wanted = "household" if _is_for_household(old) else old["visibility"]
        else:
            wanted = json.loads(ctx.user["prefs"] or "{}").get("visibility", "public")
    allowed = {
        row["household_id"] for row in ctx.all("SELECT household_id FROM members WHERE user_id=?", ctx.uid)
    }
    before = old["household_id"] if old else None
    if as_id(household_id) in allowed:
        belongs = as_id(household_id)
    elif household_id and wanted == "household":
        raise Fail("You aren't in that household.")
    else:
        belongs = (
            before
            if before and (before in allowed or wanted != "household" or _is_for_household(old))
            else ctx.hid
        )
    return {
        "visibility": "private" if wanted == "household" else wanted,
        "household_id": belongs,
        "household_only": int(wanted == "household"),
    }


def write(ctx, data, rid=None):
    """Create a recipe, or replace one completely, from the editor's data.

    data: title, ingredients (lines, see ingredients.parse_block), steps, tags, hidden_tags, images and the
          fields in _read_values(). Only a title and one ingredient or step are required.
    rid:  the recipe to replace, or None for a new one.

    Returns (id, notes for the person about tags).
    """
    con, vocab = ctx.con, Vocab(ctx.con)
    title = re.sub(r"\s+", " ", _text(data, "title", 200))
    if not title:
        raise Fail("Give the recipe a name.")
    ingredients = parse_block(rows_from(data.get("ingredients"), "ingredients", 300), vocab)
    steps = _read_steps(data)
    if not ingredients and not steps:
        raise Fail("Add at least one ingredient or step.")

    values = _read_values(ctx, data, rid, title, steps)
    if rid is None:
        rid = _new_id(con)
        columns = ", ".join(values)
        marks = ",?" * len(values)
        con.execute(
            f"INSERT INTO recipes(id, owner_id, {columns}) VALUES(?,?{marks})",
            (rid, ctx.uid, *values.values()),
        )
        if values["source_url"] and json.loads(values["details"]).get(
            "read_by"
        ):  # it was just read from there
            con.execute("UPDATE recipes SET looked_at=CURRENT_TIMESTAMP WHERE id=?", (rid,))
    else:
        old = json.loads(con.execute("SELECT nutrition FROM recipes WHERE id=?", (rid,)).fetchone()[0])
        if old and "by" not in old and "by" in json.loads(values["nutrition"]):  # keep what the site said
            values["nutrition_site"] = json.dumps(old)
        changes = ", ".join(f"{column}=?" for column in values)
        con.execute(
            f"UPDATE recipes SET {changes}, updated_at=CURRENT_TIMESTAMP WHERE id=?", (*values.values(), rid)
        )
    chosen, notes = resolve_tags(ctx, vocab, rows_from(data.get("tags"), "tags", 60))
    hidden, _ = resolve_tags(ctx, vocab, rows_from(data.get("hidden_tags"), "tags", 200), create=False)
    known = {**values, "steps": steps, "nutrition": json.loads(values["nutrition"])}
    upkeep.store(con, vocab, rid, known, ingredients, chosen, set(hidden) - set(chosen))
    if "images" in data:
        _write_images(ctx, rows_from(data.get("images"), "pictures", 20), rid)
    return rid, notes


def _write_images(ctx, wanted, rid):
    """Give a recipe exactly these pictures, in this order. The first is the main one."""
    wanted = [str(image_id) for image_id in wanted]
    for old in ctx.all("SELECT id FROM images WHERE recipe_id=?", rid):
        if old["id"] not in wanted:
            ctx.con.execute("DELETE FROM images WHERE id=?", (old["id"],))
            images.delete(old["id"])
    for place, image_id in enumerate(wanted):
        # Only pictures already on this recipe, or that this person uploaded and hasn't used yet.
        ctx.con.execute(
            "UPDATE images SET recipe_id=?, pos=? WHERE id=? AND (recipe_id=? OR (recipe_id IS NULL AND owner_id=?))",
            (rid, place, image_id, rid, ctx.uid),
        )


@route("/api/recipes", "POST", "user")
def create(ctx):
    """Add a recipe. See write() for what to send."""
    rid, notes = write(ctx, ctx.data)
    return {"id": rid, "notes": notes}


@route("/api/recipes/{id:int}", "PUT", "user")
def update(ctx):
    """Replace a recipe. See write() for what to send.

    "based_on": the "version" that the recipe had when somebody began to change it. If another person saved it since, this
    answers 409 with code "changed" and nothing is saved. Without it, the last one to save wins.
    """
    recipe = get_editable(ctx, ctx.path["id"])
    if "based_on" in ctx.data and ctx.data["based_on"] != _fingerprint(ctx, recipe["id"]):
        raise Fail(
            f"{_last_to_change(ctx, recipe['id'])} changed this recipe in the meantime.", 409, code="changed"
        )
    remember(ctx, recipe["id"], "Edited")
    rid, notes = write(ctx, ctx.data, recipe["id"])
    return {"id": rid, "notes": notes}


def remove(ctx, rid):
    """Delete a recipe with its pictures. The calendar keeps its name, so the history stays readable."""
    for picture in ctx.all("SELECT id FROM images WHERE recipe_id=?", rid):
        images.delete(picture["id"])
    ctx.con.execute(
        f"UPDATE plan SET title=COALESCE((SELECT title FROM recipes r WHERE id=? AND {seen_by_home('r', 'plan.household_id')}), "
        "'Deleted recipe') WHERE recipe_id=? AND title=''",
        (rid, rid),
    )
    ctx.con.execute("DELETE FROM recipe_fts WHERE rowid=?", (rid,))
    ctx.con.execute("DELETE FROM recipes WHERE id=?", (rid,))


@route("/api/recipes/{id:int}", "DELETE", "user")
def delete(ctx):
    """Delete a recipe."""
    remove(ctx, get_own(ctx, ctx.path["id"])["id"])


@route("/api/recipes/{id:int}/copy", "POST", "user")
def copy(ctx):
    """Make your own private copy of a recipe, pictures included, to change as you like."""
    recipe = full(ctx, get_visible(ctx, ctx.path["id"]))
    copies = []
    for image_id in recipe["images"]:
        new = secrets.token_urlsafe(12)
        try:
            for size in images.SIZES:
                shutil.copyfile(images.path(image_id, size), images.path(new, size))
        except FileNotFoundError:  # its file is lost, which mustn't keep the recipe from being copied
            images.delete(new)
            continue
        ctx.con.execute("INSERT INTO images(id, owner_id) VALUES(?,?)", (new, ctx.uid))
        copies.append(new)
    data = {
        **recipe,
        "title": recipe["title"][:190] + " (copy)",
        "tags": [tag["name"] for tag in recipe["tags"]],
        "images": copies,
        "visibility": "private",
        "ingredients": [
            {"section": item["section"], "text": item["original"]} for item in recipe["ingredients"]
        ],
    }
    rid = write(ctx, data)[0]
    ctx.con.execute("INSERT INTO different(one, other) VALUES(?,?)", (recipe["id"], rid))  # alike on purpose
    return {"id": rid}


@route("/api/recipes/bulk", "POST", "user")
def bulk(ctx):
    """Change several recipes at once: {"ids": [...]} with "tag", "visibility" (and "household_id") or "delete": true.

    If one of them can't be changed by this person, none are.
    """
    decides = ctx.data.get("visibility") in VISIBILITIES or ctx.data.get("delete") is True
    recipes = [(get_own if decides else get_editable)(ctx, rid) for rid in ctx.ids("ids")]
    notes: list[str] = []
    tag = ctx.text("tag", 50)
    if tag:
        tag_ids, notes = resolve_tags(ctx, Vocab(ctx.con), [tag])
        for recipe in recipes:
            for tag_id in tag_ids:
                # Adding a tag that was hidden brings it back.
                ctx.con.execute(
                    "INSERT INTO recipe_tags(recipe_id, tag_id, source) VALUES(?,?,'manual') ON CONFLICT "
                    "DO UPDATE SET source=CASE source WHEN 'hidden' THEN 'manual' ELSE source END",
                    (recipe["id"], tag_id),
                )
            upkeep.index(ctx.con, recipe["id"])
    if ctx.data.get("visibility") in VISIBILITIES:
        for recipe in recipes:
            seen_by = _seen_by(ctx, ctx.data["visibility"], ctx.data.get("household_id"), recipe)
            ctx.con.execute(
                "UPDATE recipes SET visibility=?, household_id=?, household_only=? WHERE id=?",
                (*seen_by.values(), recipe["id"]),
            )
    if ctx.data.get("delete") is True:
        for recipe in recipes:
            remove(ctx, recipe["id"])
    return {"changed": len(recipes), "notes": notes}


# --- favorites, ratings and sharing --------------------------------------------------------------


@route("/api/recipes/{id:int}/favorite", "POST", "user")
def favorite(ctx):
    """Add to your favorites with {"on": true}, or take off with false."""
    rid = get_visible(ctx, ctx.path["id"])["id"]
    if ctx.data.get("on"):
        ctx.con.execute("INSERT OR IGNORE INTO favorites(user_id, recipe_id) VALUES(?,?)", (ctx.uid, rid))
    else:
        ctx.con.execute("DELETE FROM favorites WHERE user_id=? AND recipe_id=?", (ctx.uid, rid))


@route("/api/recipes/{id:int}/review", "POST", "user")
def review(ctx):
    """Set your rating (1 to 5) and comment. Sending neither removes them."""
    rid = get_visible(ctx, ctx.path["id"])["id"]
    stars = as_number(ctx.data.get("rating"), 5)
    rating, comment = int(stars) or None if stars else None, ctx.text("comment", 3000)
    if not rating and not comment:
        ctx.con.execute("DELETE FROM reviews WHERE user_id=? AND recipe_id=?", (ctx.uid, rid))
        return
    ctx.con.execute(
        "INSERT INTO reviews(user_id, recipe_id, rating, comment) VALUES(?,?,?,?) ON CONFLICT DO UPDATE SET "
        "rating=excluded.rating, comment=excluded.comment, updated_at=CURRENT_TIMESTAMP",
        (ctx.uid, rid, rating, comment),
    )


@route("/api/recipes/{id:int}/share", "POST", "user")
def share(ctx):
    """Switch a recipe's secret link on or off. Switching it on again makes a new one; the old stays dead."""
    recipe = get_own(ctx, ctx.path["id"])
    token = (recipe["share_token"] or secrets.token_urlsafe(16)) if ctx.data.get("on") else None
    ctx.con.execute("UPDATE recipes SET share_token=? WHERE id=?", (token, recipe["id"]))
    return {"token": token}


# --- exporting -----------------------------------------------------------------------------------


def _schema_steps(steps):
    """The method in schema.org form. Groups become a HowToSection, as recipe sites do it."""
    out: list[dict] = []
    current = ""
    for step in steps:
        item = {"@type": "HowToStep", "text": step["text"]}
        section = step.get("section", "")
        if not section:
            out.append(item)
        elif section == current:
            out[-1]["itemListElement"].append(item)
        else:
            out.append({"@type": "HowToSection", "name": section, "itemListElement": [item]})
        current = section
    return out


def _schema_nutrition(said):
    """Nutrition with the names of schema.org, whoever gave it."""
    names = {name: standard for name, (standard, _) in nutrition.FACTS.items()}
    return {names.get(name, name): value for name, value in said.items() if name != "by"}


def as_schema(recipe):
    """A recipe in the standard schema.org form, which other recipe apps can read.

    That form has no place for groups of ingredients or for who may see a recipe, so those are added under
    names of our own. Other apps skip them; this one reads them back (see import_file).
    """

    def duration(minutes):
        """Minutes as schema.org writes them: "PT45M"."""
        return f"PT{minutes}M" if minutes else None

    servings = f"{recipe['servings']:g} servings" if recipe["servings"] else None
    out = {
        "@context": "https://schema.org",
        "@type": "Recipe",
        "name": recipe["title"],
        "description": recipe["description"],
        "recipeYield": recipe["yield_text"] or servings,
        "prepTime": duration(recipe["prep_min"]),
        "cookTime": duration(recipe["cook_min"]),
        "totalTime": duration(recipe["total_min"]),
        "recipeIngredient": [item["original"] for item in recipe["ingredients"]],
        "recipeInstructions": _schema_steps(recipe["steps"]),
        "keywords": ", ".join(tag["name"] for tag in recipe["tags"]),
        "nutrition": (
            {"@type": "NutritionInformation", **_schema_nutrition(recipe["nutrition"])}
            if recipe["nutrition"]
            else None
        ),
        "url": recipe["source_url"] or None,
        "author": {"@type": "Person", "name": recipe["author"]} if recipe["author"] else None,
        "datePublished": recipe["published"] or None,
        "comment": recipe["notes"] or None,
        "ladleSource": recipe["source_name"] or None,
        "ladleSections": [item["section"] for item in recipe["ingredients"]],
        "ladleServings": recipe["servings"],
        "ladleDetails": recipe["details"] or None,
        "ladleVisibility": recipe["visibility"],
    }
    return {name: value for name, value in out.items() if value or name == "ladleSections"}


@route("/api/export", need="user")
def export(ctx):
    """All the recipes you added, as one JSON file."""
    recipes = ctx.all("SELECT r.*, '' AS owner FROM recipes r WHERE owner_id=? ORDER BY id", ctx.uid)
    return JSONResponse(
        [as_schema(full(ctx, recipe, explained=False)) for recipe in recipes],
        headers={"Content-Disposition": 'attachment; filename="my-recipes.json"'},
    )


# --- pictures ------------------------------------------------------------------------------------


def store_image(ctx, data):
    """Save a picture that doesn't belong to a recipe yet. Returns its id."""
    try:
        image_id = images.save(data)
    except ValueError as e:
        raise Fail(str(e)) from e
    ctx.con.execute("INSERT INTO images(id, owner_id) VALUES(?,?)", (image_id, ctx.uid))
    return image_id


@route("/api/images", "POST", "user", slow=True)
def upload(ctx):
    """Upload pictures as form files named "file". Returns their ids, to send along when saving a recipe."""
    if not ctx.files.get("file"):
        raise Fail("Choose a picture first.")
    return {"ids": [store_image(ctx, data) for _, data in ctx.files["file"]]}


@route("/img/{id}/{size}")
def picture(ctx):
    """A picture file. Follows the same rules as the recipe it belongs to.

    One that isn't on a recipe yet is only shown to the person who uploaded it. One on a recipe with a share
    link is shown to anyone who knows its id, which is random and only appears on that recipe's page.
    """
    image_id, size = ctx.path["id"], ctx.path["size"]
    allowed = ctx.one(
        "SELECT i.id FROM images i LEFT JOIN recipes r ON r.id=i.recipe_id WHERE i.id=? AND "
        "((i.recipe_id IS NULL AND i.owner_id=?) "
        f"OR (r.id IS NOT NULL AND (r.share_token IS NOT NULL OR {visible(ctx)} OR EXISTS(SELECT 1 FROM collection_recipes cr "
        "JOIN collections c ON c.id=cr.collection_id WHERE cr.recipe_id=r.id AND c.share_token IS NOT NULL "
        f"AND {by_link_too(ctx)}))))",
        image_id,
        ctx.uid or 0,
    )
    if not allowed or size not in images.SIZES or not images.path(image_id, size).exists():
        raise Fail("Not found.", 404)
    # A picture never changes, so browsers can keep it. "private" stops shared caches from doing so.
    headers = {"Cache-Control": "private, max-age=31536000, immutable"}
    return FileResponse(images.path(image_id, size), media_type="image/webp", headers=headers)
