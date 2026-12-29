"""The table of nutrition facts against the official tables it names: every number has to be the one in there."""

import gzip
import re

import pytest

from app import tables
from app.data import HERE
from app.reference import CODE

LEVELS = (0, 1, 5, 8)  # calories, fat, carbohydrate, protein: what has to agree for a second source to count


@pytest.fixture(scope="module")
def reference():
    """{code: (name, the nine numbers, None for an unknown one)} from reference.txt.gz."""
    entries = {}
    with gzip.open(HERE / "reference.txt.gz", "rt", encoding="utf-8") as file:
        for line in file:
            if line.startswith("#") or not line.strip():
                continue
            code, _, name, numbers = line.rstrip("\n").split("\t")[:4]
            entries[code] = (name, [None if one == "-" else float(one) for one in numbers.split()])
    return entries


def rows():
    """(line, the nine numbers, source) for every line with facts in nutrition_seed.txt."""
    for line in (HERE / "nutrition_seed.txt").read_text("utf-8").splitlines():
        if re.match(r"-?\d", line) and line.count("|") == 3:
            numbers, _, _, rest = line.split("|")
            yield line, [float(one) for one in numbers.split()], rest.rpartition(" : ")[0].strip()


def test_the_official_tables_are_complete(reference):
    assert sum(code.startswith("u") for code in reference) > 8700  # USDA SR28 has 8,789
    assert sum(code.startswith("c") for code in reference) > 3300  # CIQUAL 2025
    for letter, least in {"f": 360, "s": 5400, "k": 2800, "a": 1580, "n": 5900, "g": 40, "j": 100}.items():
        assert sum(code.startswith(letter) for code in reference) > least, letter
    assert reference["u11282"][0] == "Onions, raw" and reference["u11282"][1][0] == 40


def test_every_number_is_the_one_in_the_official_table(reference):
    wrong, count = [], 0
    for line, facts, source in rows():
        count += 1
        first, *others = re.split(rf" / (?={CODE} )", source)
        expected = [0.0] * 9
        if first.startswith("mix "):
            parts = re.findall(rf"([\d.]+)% (bone|{CODE})", source)
            assert abs(sum(float(share) for share, _ in parts) - 100) < 0.6, line
            for share, code in parts:
                for place, value in enumerate(reference[code][1] if code != "bone" else ()):
                    expected[place] += float(share) / 100 * (value or 0)
            others = []
        else:
            code, name = first.lstrip("~").split(" ", 1)
            times = re.search(r" x ([\d.]+)$", name)
            assert name.removesuffix(times[0] if times else "") == reference[code][0], line
            for place, value in enumerate(reference[code][1]):
                expected[place] = None if value is None else value * float(times[1] if times else 1)
        for place, value in enumerate(expected):
            if value is not None and abs(facts[place] - value) > max(0.51, 0.006 * value):
                wrong.append((line[:60], place, facts[place], value))
        for other in others:
            code, name = other.split(" ", 1)
            assert name == reference[code][0], line
            for place in LEVELS:
                value = reference[code][1][place]
                room = 12.5 if place == 0 else 3.1
                if value is not None and abs(value - facts[place]) > max(
                    room, 0.31 * max(value, facts[place])
                ):
                    wrong.append((line[:60], other, place, facts[place], value))
    assert count > 1300 and not wrong, wrong[:20]


def test_most_foods_have_their_own_entry(reference):
    """A food without an entry of its own is said to be so, with "~" or "mix". Those have to stay the exception."""
    sources = [source for _, _, source in rows()]
    own = [source for source in sources if tables.is_own(source)]
    assert len(own) > 0.6 * len(sources) and sum(" / " in source for source in own) > 350


def test_the_entries_of_each_table_exist_and_are_about_that_food(reference):
    """nutrition_tables.txt: one entry for each table, known to reference.txt.gz, for a food that has values."""
    foods = {
        name.strip() for line, _, _ in rows() for name in line.rpartition(" : ")[2].split("~")[0].split(",")
    }
    listed = tables.read((HERE / "nutrition_tables.txt").read_text("utf-8"))
    assert len(listed) > 1500 and set(listed) <= foods
    for food, codes in listed.items():
        assert len({code[0] for code in codes}) == len(codes), food
        for code in codes:
            assert reference[code][1][0] is not None, (food, code)
