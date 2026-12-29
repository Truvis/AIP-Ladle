"""Choosing which official food table comes first, with a note on each to choose by.

Ladle's own choice (nutrition_seed.txt) has the widest coverage: every food has the best entry that any of nine tables has
for it. A site can put the table of one country first instead. Then a food gets the entry of that table when it has one
of its own, and keeps Ladle's choice when it hasn't, so nothing goes missing. What a cup or a piece weighs stays the
same, and so do kinds of a food ("skim milk", "80% lean"), because hardly any table has those by the same names.

nutrition_tables.txt says which entry each table has for a food. The entries themselves are in reference.txt.gz.
The choice is kept in the settings of the site, under "nutrition_table". See nutrition.load_own().
"""

import re
from functools import cache

from . import data, reference

WIDEST = "all"  # Ladle's own choice

# key -> (name, letters of its entries, the first one first, what to know about it)
CHOICES = {
    WIDEST: (
        "Widest coverage",
        "",
        "Ladle's own choice, and the best one for most people. It takes the U.S. table where that has the food, and fills "
        "the gaps with the other eight. Where the U.S. entry is far from what the others agree on, one of those is used.",
    ),
    "usda": (
        "United States",
        "u",
        "The largest single table, and the one many recipe sites and apps count with. It is no longer updated, and some "
        "of its entries are decades old.",
    ),
    "foundation": (
        "United States, newest first",
        "fu",
        "The newest laboratory tests of the USDA, updated twice a year, and the table above for everything else. Accurate, "
        "but still small.",
    ),
    "cofid": (
        "United Kingdom",
        "k",
        "Good for British foods: cuts of meat, cheeses, baking and Indian ingredients. Fiber was measured in an older way "
        "for part of it, which gives less.",
    ),
    "afcd": (
        "Australia",
        "a",
        "Recent and mostly laboratory tests, with native Australian foods. Few packaged foods.",
    ),
    "cnf": (
        "Canada",
        "n",
        "Large, but more than half of it has the same numbers as the U.S. table. Its own part is Canadian meat, dairy and "
        "foods with vitamins added. This copy doesn't say how much cholesterol is in a food, so that stays as it was.",
    ),
    "ciqual": (
        "France",
        "c",
        "Updated in 2025. Strong in cheese, bread, cured meat and fish. Part of it is calculated or taken from other tables.",
    ),
}
# The tables that only fill gaps: they have too few of the usual foods in a form that recipes use, or aren't lab tests.
HELPERS = {
    "fndds": (
        "United States, survey foods",
        "s",
        "Foods as people eat them. Calculated from recipes, so only used for what no other table has.",
    ),
    "bls": ("Germany", "g", "Only the entries that Ladle uses, for what the others don't have."),
    "mext": (
        "Japan",
        "j",
        "Only the entries that Ladle uses: Japanese vegetables, seaweed, fish and sauces.",
    ),
}
NAMES = {
    letter: name for name, letters, _ in (*CHOICES.values(), *HELPERS.values()) for letter in letters[:1]
}
NAMES["f"] = "United States, newest tests"  # of which "newest first" is what a site can choose


def name_of(code):
    """The name of the table that an entry is in, by its code."""
    return NAMES.get(code[:1], "")


def read(text):
    """{food: [code, ...]} from the text of nutrition_tables.txt."""
    found = {}
    for line in text.splitlines():
        food, _, codes = line.partition(":")
        if codes and not line.startswith("#"):
            found[food.strip()] = codes.split()
    return found


@cache
def _entries():
    """What nutrition_tables.txt says, kept in memory."""
    return read(data.path("nutrition_tables.txt").read_text("utf-8"))


def forget():
    """Read the file again the next time, because an update brought another."""
    _entries.cache_clear()


def entries_of(food):
    """The entries that the tables have for a food, one for each table that has it."""
    known = reference.table()
    return [known[code] for code in _entries().get(food.lower(), ()) if code in known]


def _best(codes, letters, known):
    """The entry of the table that somebody chose, from those of one food. None when that table hasn't got it."""
    for letter in letters:
        found = [code for code in codes if code[0] == letter]
        if letter == "f":  # a newer release can have foods that weren't in it before, under their old number
            found += [f"f{code[1:]}" for code in codes if code[0] == "u"]
        for code in found:
            if code in known:
                return known[code]
    return None


def _is_complete(entry, facts):
    """Whether an entry says enough to be used instead of these facts: a food with fiber in it needs its fiber."""
    calories, *_, fiber, _, _ = entry.numbers
    return calories is not None and (fiber is not None or facts["fiber"] < 1)


def put_first(choice, foods, sources, entries=None, known=None):
    """Give foods the numbers of a table.

    foods, sources: as nutrition.read_table() returns them. They are changed. A number that the entry doesn't have stays.
    entries, known: what read() and reference.read_table() return, for other files than the ones in use
    """
    letters = CHOICES[choice][1]
    if not letters:
        return
    known = known or reference.table()
    for food, codes in (entries or _entries()).items():
        entry = _best(codes, letters, known)
        if food not in foods or not entry or not _is_complete(entry, foods[food][0]):
            continue
        facts, cup, each = foods[food]
        pairs = zip(facts.items(), entry.numbers, strict=True)
        foods[food] = ({name: old if new is None else new for (name, old), new in pairs}, cup, each)
        sources[food] = f"{entry.code} {entry.name}"


def overview(chosen, foods):
    """Every table for the page Settings, Databases, those to choose from first.

    chosen: the key of the one in use
    foods:  the foods that Ladle has values for
    """
    known, codes = reference.table(), _entries()
    count = dict.fromkeys(NAMES, 0)
    for code in known:
        count[code[0]] += 1
    editions = {source["key"]: source["edition"] for source in data.sources()}
    out = []
    for key, (name, letters, note) in (*CHOICES.items(), *HELPERS.items()):
        mine = [food for food in foods if food in codes and _best(codes[food], letters[:1], known)]
        out.append(
            {
                "key": key,
                "name": name,
                "note": note,
                "edition": editions.get(key, ""),
                "entries": count[letters[0]] if letters else len(known),
                "covers": len(mine) if letters else len(foods),
                "can_choose": key in CHOICES,
                "chosen": key == chosen,
            }
        )
    return out


def is_own(source):
    """Whether a source in nutrition_seed.txt is an entry for that very food, rather than for one close to it."""
    return bool(re.match(rf"{reference.CODE} ", source))
