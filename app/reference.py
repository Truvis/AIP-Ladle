"""The official tables of what foods contain, from seven countries, as one list of entries.

reference.txt.gz has every entry: code, group, name, nine numbers for 100 g and what a cup or a piece weighs. The first
letter of a code says which table it is from (TABLES), and the rest is the number that the food has there. Ladle's own
table names an entry for every food (see nutrition_seed.txt), so work_out() can always tell what the numbers of a food
should be, and with a newer release every food follows. nutrition_tables.txt says which entry a food has in each of the
other tables, for a site that would rather use one of those (see tables.py).

The countries count differently, and here all count as an American label does: carbohydrate includes the fiber. releases.py
takes care of that when it reads their files.
"""

import gzip
import re
from functools import cache

from . import data

NUMBERS = 9  # calories, fat, saturated fat, cholesterol, sodium, carbohydrate, fiber, sugar, protein
WHOLE = (0, 3, 4)  # those that are written without decimals
CORE = (0, 1, 5, 8)  # an entry has to have these to be of use
CODE = r"[ufskancgj][A-Z]?\d[\dA-Z-]*"
# The first letter of a code: the key of its table in sources.txt
TABLES = {
    "u": "usda",
    "f": "foundation",
    "s": "fndds",
    "k": "cofid",
    "a": "afcd",
    "n": "cnf",
    "c": "ciqual",
    "g": "bls",
    "j": "mext",
}


# --- the table that is in use --------------------------------------------------------------------


class Entry:
    """One food of an official table. numbers: nine, None for one that isn't known. portions: {"1 cup": grams}"""

    __slots__ = ("code", "group", "name", "numbers", "portions")

    def __init__(self, code, group, name, numbers, portions):
        """numbers and portions are as reference.txt.gz has them, see below"""
        self.code, self.group, self.name = code, group, name
        self.numbers, self.portions = numbers, portions

    def line(self):
        """The entry as reference.txt.gz has it."""
        clean = [re.sub(r"[\t\n;]+", " ", text).strip() for text in (self.group, self.name)]
        numbers = " ".join("-" if one is None else f"{one:g}" for one in self.numbers)
        portions = ";".join(f"{what}={grams:g}" for what, grams in self.portions.items())
        return "\t".join((self.code, *clean, numbers, portions))


def read_table(path):
    """{code: Entry} for a file like reference.txt.gz."""
    entries = {}
    with gzip.open(path, "rt", encoding="utf-8") as file:
        for line in file:
            code, group, name, said, portions = line.rstrip("\n").split("\t")
            numbers = [None if one == "-" else float(one) for one in said.split()]
            if len(numbers) != NUMBERS:
                raise ValueError(f"{code} has {len(numbers)} numbers")
            weights = (portion.rpartition("=") for portion in portions.split(";") if portion)
            entries[code] = Entry(
                code, group, name, numbers, {what: float(grams) for what, _, grams in weights}
            )
    return entries


@cache
def table():
    """{code: Entry} for everything in the official tables. Kept until databases.py says that there are other files."""
    return read_table(data.path("reference.txt.gz"))


def search(text, most=30):
    """Entries whose name has all the words, the plainest first."""
    words = re.findall(r"[^\W_]+", text.lower())
    if not words:
        return []
    found = []
    for entry in table().values():
        name = entry.name.lower()
        if all(word in name for word in words):
            starts = sum(bool(re.search(rf"\b{re.escape(word)}", name)) for word in words)
            found.append((-starts, not name.startswith(words[0]), len(name), name, entry))
    return [entry for *_, entry in sorted(found, key=lambda one: one[:4])[:most]]


# --- what a food should contain ------------------------------------------------------------------


def codes(source):
    """The entries that a source in nutrition_seed.txt names, and how much of each: [(code, part)], [others].

    "u11282 Onions, raw / c20034 Onion, raw" gives [("u11282", 1)], ["c20034"]. "mix 60% u2047 Salt + 40% bone or shell"
    gives [("u2047", 0.6)], [].
    """
    if source.startswith("mix "):
        parts = re.findall(rf"([\d.]+)% ({CODE})\b", source)
        return [(code, float(share) / 100) for share, code in parts], []
    first, *others = re.split(rf" / (?={CODE} )", source)
    code = re.match(rf"~?({CODE})\b", first)
    if not code:
        return [], []
    times = re.search(r" x ([\d.]+)$", first)
    return [(code[1], float(times[1]) if times else 1.0)], [other.split(" ")[0] for other in others]


def work_out(source, entries, known=(None,) * NUMBERS):
    """The nine numbers that a source comes to with some entries, or None when one of them isn't there.

    known: what to use where an entry doesn't say something
    """
    parts, others = codes(source)
    if not parts or any(code not in entries for code, _ in parts):
        return None
    total = []
    for place in range(NUMBERS):
        said = [(entries[code].numbers[place], part) for code, part in parts]
        if len(parts) == 1 and said[0][0] is None:
            more = [entries[code].numbers[place] for code in others if code in entries]
            total.append(next((one for one in more if one is not None), known[place]))
        else:
            total.append(sum((one or 0) * part for one, part in said))
    return total


def _renamed(source, entries):
    """A source with the names that its entries have now."""

    def name(found):
        """One code with its name."""
        entry = entries.get(found[2])
        return f"{found[1]}{found[2]} {entry.name}" if entry else found[0]

    return re.sub(rf"(~?|\d% )({CODE}) .*?(?= x [\d.]+$| \+ [\d.]+% | / {CODE} |$)", name, source)


def _written(place, value):
    """A number as nutrition_seed.txt has it."""
    if place in WHOLE:
        return f"{round(value):d}"
    return f"{round(value, 1):g}" if abs(value) < 100 else f"{round(value):g}"


def recalculate(text, entries):
    """nutrition_seed.txt once more with the numbers of other entries, as (text, [(foods, before, after), ...]).

    before and after: the nine numbers of the foods for which something changed
    """
    lines, changed = [], []
    for line in text.splitlines():
        if not re.match(r"\d", line) or line.count("|") != 3:
            lines.append(line)
            continue
        facts, cup, each, rest = (part.strip() for part in line.split("|"))
        source, _, names = rest.rpartition(" : ")
        before = [float(one) for one in facts.split()]
        after = work_out(source, entries, before)
        if after:
            said = " ".join(_written(place, value) for place, value in enumerate(after))
            if said != facts:
                changed.append((names, before, [float(one) for one in said.split()]))
                facts = said
            source = _renamed(source, entries)
        lines.append(f"{facts} | {cup} | {each} | {source} : {names}")
    return "\n".join(lines) + "\n", changed


def merge(entries, newer):
    """A table with a newer release in it: what that has goes first, and the rest stays."""
    merged = dict(entries)
    for code, entry in newer.items():
        old = merged.get(code)
        if old:
            numbers = [
                new if new is not None else one for one, new in zip(old.numbers, entry.numbers, strict=True)
            ]
            entry = Entry(code, entry.group or old.group, entry.name, numbers, entry.portions or old.portions)
        merged[code] = entry
    return merged


def save(entries, path):
    """Write a table, in a way that gives the same bytes every time."""
    text = "\n".join(entry.line() for entry in entries.values()) + "\n"
    with open(path, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as file:
        file.write(text.encode())
