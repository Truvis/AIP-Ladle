"""Finds recipes that are already here.

Two recipes are taken to be the same when

    link      they come from the same page, even if one link has "www.", "/print" or tracking words in it
    similar   their names say the same and most of their ingredients match

The second kind is a guess, so it never stops anybody: the interface shows it, and asks.
"""

from .recipes import full, visible
from .vocab import Vocab, tokens
from .web import Fail, as_id, route
from .ingredients import parse_block
from .importer import same_page

# Words in a title that don't say which dish it is
FILLER = set(
    "a an the my our your of with and in for best ever easy simple quick classic homemade recipe perfect ultimate "
    "favorite favourite authentic traditional delicious amazing copy version style how to make mom moms grandma "
    "grandmas one minute hour".split()
)


def _title_words(title):
    """The words of a title that matter for comparing."""
    words = {word for word in tokens(title) if word not in FILLER and not word.isdigit()}
    return words or set(tokens(title))


def _overlap(one, other):
    """How much two sets have in common, from 0 to 1."""
    return len(one & other) / len(one | other) if one and other else 0


def _numbers(title):
    """The numbers in a title. "Chili 1" and "Chili 2" are two recipes, whatever else they share."""
    return {word for word in tokens(title) if word.isdigit()}


def is_similar(one, other):
    """Whether two recipes look like the same one.

    Each is (words of the title, names of the ingredients, numbers in the title).
    """
    if one[2] and other[2] and one[2] != other[2]:
        return False
    title, foods = _overlap(one[0], other[0]), _overlap(one[1], other[1])
    if not one[1] or not other[1]:  # one of them has no ingredients, so the title is all there is
        return title == 1
    return (
        (title == 1 and foods >= 0.5)
        or (title >= 0.6 and foods >= 0.7)
        or (title >= 0.3 and foods >= 0.9 and len(one[1]) >= 5)
    )


def _library(ctx, condition="1"):
    """Every recipe this person can see as {id: what is_similar() compares}."""
    foods: dict[int, set[str]] = {}
    where = f"{visible(ctx)} AND {condition}"
    query = f"SELECT i.recipe_id, i.name FROM ingredients i JOIN recipes r ON r.id=i.recipe_id WHERE {where}"
    for rid, name in ctx.con.execute(query):
        foods.setdefault(rid, set()).add(name)
    rows = ctx.con.execute(f"SELECT r.id, r.title FROM recipes r WHERE {where}")
    return {
        rid: (
            _title_words(title),
            foods.get(rid, set()) - {"", "salt", "water", "black pepper"},
            _numbers(title),
        )
        for rid, title in rows
    }


def find(ctx, title, ingredients, source_url="", vocab=None):
    """The recipe that is already here, as {"id", "title", "why"}, or None. why is "link" or "similar".

    ingredients: lines as typed or imported
    """
    link = same_page(source_url)
    if link:
        same = ctx.one(f"SELECT r.id, r.title FROM recipes r WHERE r.source_key=? AND {visible(ctx)}", link)
        if same:
            return {**same, "why": "link"}
    names = {item["name"] for item in parse_block(ingredients, vocab or Vocab(ctx.con))}
    new = (_title_words(title), names - {"", "salt", "water", "black pepper"}, _numbers(title))
    for rid, other in _library(ctx).items():
        if new[0] & other[0] and is_similar(new, other):
            return {**ctx.one("SELECT id, title FROM recipes WHERE id=?", rid), "why": "similar"}
    return None


@route("/api/duplicates/check", "POST", "user", slow=True)
def check(ctx):
    """Whether a recipe that is about to be saved is already here: {"title", "ingredients": [lines], "source_url"}."""
    lines = [line for line in ctx.items("ingredients")[:300] if isinstance(line, (str, dict))]
    return {"duplicate": find(ctx, ctx.text("title", 1000), lines, ctx.text("source_url", 2000))}


@route("/api/duplicates", need="user")
def duplicates(ctx):
    """Recipes in the whole library that look like the same one, in groups."""
    library = _library(ctx)
    different = {(row["one"], row["other"]) for row in ctx.all("SELECT one, other FROM different")}
    links: dict[str, list[int]] = {}
    for row in ctx.all(f"SELECT r.id, r.source_key FROM recipes r WHERE r.source_key<>'' AND {visible(ctx)}"):
        links.setdefault(row["source_key"], []).append(row["id"])
    # Only recipes that share a word in their title are compared, or thousands of them would take minutes.
    by_word: dict[str, list[int]] = {}
    for rid, (words, *_) in library.items():
        for word in words:
            by_word.setdefault(word, []).append(rid)

    pairs = {(min(a, b), max(a, b)) for ids in links.values() for a in ids for b in ids if a != b}
    compared = set()
    for ids in by_word.values():
        for place, one in enumerate(ids):
            for other in ids[place + 1 :]:
                pair = (min(one, other), max(one, other))
                if pair not in compared:
                    compared.add(pair)
                    if is_similar(library[one], library[other]):
                        pairs.add(pair)

    group_of: dict[int, set[int]] = {}
    for one, other in sorted(pairs - different):
        merged = group_of.get(one, {one}) | group_of.get(other, {other})
        for rid in merged:
            group_of[rid] = merged
    groups = {min(group): sorted(group) for group in group_of.values()}
    return {
        "groups": [[_summary(ctx, rid) for rid in groups[first]] for first in sorted(groups, reverse=True)][
            :100
        ]
    }


def _summary(ctx, rid):
    """What someone needs to see to choose which of several to keep."""
    recipe = full(
        ctx,
        ctx.one(
            "SELECT r.*, u.display_name AS owner FROM recipes r JOIN users u ON u.id=r.owner_id WHERE r.id=?",
            rid,
        ),
    )
    keep = (
        "id",
        "title",
        "owner",
        "source_name",
        "source_url",
        "created_at",
        "visibility",
        "can_edit",
        "favorite",
        "rating",
    )
    return {
        **{name: recipe[name] for name in keep},
        "image": recipe["images"][0] if recipe["images"] else None,
        "tags": [tag["name"] for tag in recipe["tags"]],
        "ingredients": len(recipe["ingredients"]),
        "steps": len(recipe["steps"]),
        "times_made": len(recipe["made"]),
    }


@route("/api/duplicates/different", "POST", "user")
def mark_different(ctx):
    """Say that recipes in a group aren't the same, so they aren't shown again: {"ids": [...]}."""
    ids = sorted(set(ctx.ids("ids")))
    if len(ids) < 2 or any(
        not ctx.one(f"SELECT 1 FROM recipes r WHERE r.id=? AND {visible(ctx)}", rid) for rid in ids
    ):
        raise Fail("Those recipes are no longer there.", 404)
    pairs = [(as_id(one), as_id(other)) for place, one in enumerate(ids) for other in ids[place + 1 :]]
    ctx.con.executemany("INSERT OR IGNORE INTO different(one, other) VALUES(?,?)", pairs)
