"""What a serving contains: read from what a site says, or estimated from the ingredients.

Sites give nutrition as text ("12 g", "320 kcal", "1,200 mg"). numbers() turns that into plain numbers, so that recipes
can be searched and sorted by protein, fiber and the rest, and shown as the label known from food packages.

When a site says nothing, estimate() adds up the ingredients with the built-in table in nutrition_seed.txt. That is a
rough figure: it takes foods as they are bought, knows nothing about brands, and counts a marinade or frying oil as if it
were all eaten. The interface always says when a figure is an estimate, and what was left out of it.

The numbers of each recipe are kept in the nutrition table. They can be worked out again at any time (see upkeep.py).
"""

import json
import re
from functools import cache
from pathlib import Path

from .ingredients import VOL, WEIGHT, every_food

# Our name -> (the name in schema.org's standard, its unit). In the order of the label.
FACTS = {
    "calories": ("calories", "kcal"),
    "fat": ("fatContent", "g"),
    "saturated_fat": ("saturatedFatContent", "g"),
    "trans_fat": ("transFatContent", "g"),
    "cholesterol": ("cholesterolContent", "mg"),
    "sodium": ("sodiumContent", "mg"),
    "carbs": ("carbohydrateContent", "g"),
    "fiber": ("fiberContent", "g"),
    "sugar": ("sugarContent", "g"),
    "added_sugar": ("addedSugarContent", "g"),  # not part of the standard, but it is on the label
    "protein": ("proteinContent", "g"),
}
# The columns of nutrition_seed.txt
IN_TABLE = ("calories", "fat", "saturated_fat", "cholesterol", "sodium", "carbs", "fiber", "sugar", "protein")
MOST = 100_000  # a larger number is a mistake on the site

# What a piece weighs in grams when an amount isn't a volume or weight. Used when the table has no weight for "each".
UNIT_GRAMS = {
    "pinch": 0.4,
    "dash": 0.6,
    "drop": 0.05,
    "spritz": 1,
    "splash": 10,
    "sprig": 1,
    "handful": 30,
    "knob": 15,
    "stick": 113,
    "slice": 25,
    "strip": 15,
    "sheet": 40,
    "scoop": 40,
    "can": 400,
    "jar": 400,
    "bunch": 60,
    "head": 500,
}
# Units that mean one of the food itself: "2 fillets salmon", "3 cloves garlic"
PIECES = ("", "clove", "piece", "fillet", "ear", "stalk")
# Exceptions to the two tables above: (unit, food) -> grams
SPECIAL = {
    ("clove", "garlic"): 3,
    ("head", "garlic"): 45,
    ("clove", "whole cloves"): 0.1,
    ("bunch", "green onion"): 100,
    ("bunch", "kale"): 250,
    ("bunch", "asparagus"): 400,
    ("bunch", "spinach"): 300,
    ("stick", "cinnamon"): 3,
    ("stalk", "celery"): 40,
    ("stalk", "lemongrass"): 15,
    ("slice", "bacon"): 28,
    ("slice", "cheese"): 21,
    ("slice", "ginger"): 3,
    ("slice", "lemon"): 8,
    ("slice", "lime"): 6,
    ("can", "tomato paste"): 170,
    ("can", "tuna"): 142,
    ("can", "diced green chiles"): 113,
    ("can", "evaporated milk"): 354,
    ("can", "beer"): 355,
}
# Without an amount these hardly count, so an estimate is complete without them.
TRIFLES = ("Spices & seasonings",)
TRIFLE_FOODS = {
    "cooking spray",
    "water",
    "cilantro",
    "parsley",
    "basil",
    "mint",
    "chives",
    "dill",
    "thyme",
    "rosemary",
}
ENOUGH = 0.75  # the share of ingredients that has to be counted before an estimate says anything


# --- what a site says ----------------------------------------------------------------------------


def _number(text, unit):
    """ "1,200 mg" to 1200. Turns grams into milligrams and kilojoules into calories where needed. None if it isn't one."""
    m = re.search(r"\d+(?:[.,]\d+)*", str(text))
    if not m:
        return None
    digits = m.group()
    if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", digits):  # "1,200"
        digits = digits.replace(",", "")
    try:
        value = float(digits.replace(",", "."))  # "12,5" as written in much of Europe
    except ValueError:  # "1.2.3"
        return None
    said = re.match(
        r"\s*(kj|kilojoules?|kcal|cal|mcg|µg|mg|milligrams?|g|grams?)\b", str(text)[m.end() :], re.I
    )
    said = said.group(1).lower() if said else ""
    if said.startswith(("kj", "kilo")):
        value /= 4.184
    if unit == "mg" and said in ("g", "gram", "grams"):
        value *= 1000
    if unit == "g" and said.startswith(("mg", "milli")):
        value /= 1000
    if said in ("mcg", "µg"):
        value /= 1000 if unit == "mg" else 1_000_000
    return round(value, 2) if value <= MOST else None


def numbers(said):
    """The facts in what a site or a person gave, as {our name: number}. Unknown ones are left out.

    Sites use the names of schema.org, the form in the app uses ours.
    """
    out = {}
    for name, (standard, unit) in FACTS.items():
        text = said.get(standard) if said.get(standard) not in (None, "") else said.get(name)
        value = _number(text, unit) if text not in (None, "") else None
        if value is not None:
            out[name] = value
    return out


# --- estimating ----------------------------------------------------------------------------------


@cache
def _table():
    """nutrition_seed.txt as {food: (facts for 100 g, grams in a cup, grams of one)}."""
    out = {}
    for line in Path(__file__).with_name("nutrition_seed.txt").read_text("utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        facts, cup, rest = line.split("|")
        each, foods = rest.split(":")
        values = dict(zip(IN_TABLE, map(float, facts.split()), strict=True))
        weights = [None if text.strip() == "-" else float(text) for text in (cup, each)]
        for food in foods.split(","):
            out[food.strip()] = (values, *weights)
    return out


def _facts_for(food, tag):
    """The row of the table for a food, or for the general food with its tag. None if there is neither."""
    table = _table()
    for name in (food, tag, f"{tag}s", f"{tag}es"):
        if name in table:
            return table[name]
    return None


def grams(item, row):
    """What an amount of a food weighs, or None if that can't be told.

    item: needs "food", "qty", "qty_max", "unit", "alt_qty" and "alt_unit"
    row:  the food's row of the table
    """
    _, cup, each = row
    middle = (item["qty"] + item["qty_max"]) / 2 if item["qty"] and item["qty_max"] else item["qty"]
    pairs = [(middle, item["unit"]), (item["alt_qty"], item["alt_unit"])]
    if item["alt_unit"] in WEIGHT:  # "1 1/2 cups (180 g)": the scales know best
        pairs.reverse()
    for amount, unit in pairs:
        if not amount:
            continue
        if unit in WEIGHT:
            return amount * WEIGHT[unit]
        if unit in VOL and cup:
            return amount * VOL[unit] / VOL["cup"] * cup
        if (unit, item["food"]) in SPECIAL:
            return amount * SPECIAL[unit, item["food"]]
        if unit in PIECES and each:
            return amount * each
        if unit == "slice" and each and each < 60:  # bread and cheese, but not a slice of a whole pineapple
            return amount * each
        if unit in UNIT_GRAMS:
            return amount * UNIT_GRAMS[unit]
    return None


def weigh(food, tag, qty, unit):
    """What some amount of a food weighs in grams, or None if that can't be told."""
    if not qty:
        return 0.0 if qty == 0 else None
    row = _facts_for(food, tag) or ({}, None, None)
    return grams(
        {"food": food, "qty": qty, "qty_max": None, "unit": unit, "alt_qty": None, "alt_unit": ""}, row
    )


def estimate(items, servings):
    """Add up the ingredients.

    items: lines from parse_block(), or rows of the ingredients table with "food", "tag" and "aisle" added

    Returns (facts for one serving, or None if too much is unknown; share of ingredients counted; names left out).
    """
    total, counted, left_out = dict.fromkeys(IN_TABLE, 0.0), 0, []
    for item in items:
        if item["part"] == "or" or item["food"] == "water":
            continue
        row = _facts_for(item["food"], item["tag"]) if item["food"] else None
        weight = grams(item, row) if row else None
        if weight is None:
            trifle = item["food"] in TRIFLE_FOODS or item.get("aisle") in TRIFLES
            if trifle and not item["qty"]:
                counted += 1
            else:
                left_out.append(item["food"] or item["name"] or item["rest"][:40])
            continue
        counted += 1
        for name in IN_TABLE:
            total[name] += row[0][name] * weight / 100
    share = counted / (counted + len(left_out)) if counted else 0
    if not servings or share < ENOUGH:
        return None, share, left_out
    digits = {"calories": 0, "cholesterol": 0, "sodium": 0}
    return {name: round(total[name] / servings, digits.get(name, 1)) for name in IN_TABLE}, share, left_out


# --- keeping the numbers -------------------------------------------------------------------------


def store(con, vocab, rid, said, items, servings):
    """Work out a recipe's numbers and keep them.

    said:  what the site or a person gave (the recipe's nutrition column, already read from JSON)
    items: its lines from parse_block()
    """
    facts, source, share, left_out = numbers(said), said.get("by") or "site", 1.0, []
    if (
        len(facts) < 2
    ):  # calories alone say too little to put the rest at zero, so they are kept with the estimate
        rows = [
            {**item, "aisle": vocab.foods[item["food_id"]]["aisle"] if item["food_id"] else ""}
            for item in every_food(items)
        ]
        guess, share, left_out = estimate(rows, servings)
        if guess:
            facts, source = {**guess, **facts}, "estimate"
    con.execute("DELETE FROM nutrition WHERE recipe_id=?", (rid,))
    if not facts and not items:
        return
    names = ", ".join(facts)
    marks = ",?" * (len(facts) + 4)
    con.execute(
        f"INSERT INTO nutrition(recipe_id, source, share, left_out{', ' if names else ''}{names}) VALUES({marks[1:]})",
        (rid, source if facts else "", round(share, 2), json.dumps(left_out[:20]), *facts.values()),
    )


def read(con, rid):
    """A recipe's numbers for one serving: {"facts", "source", "share", "left_out"}, or None.

    source: site, person, ai or estimate. "" means that an estimate was tried, but too much was unknown.
    """
    row = con.execute("SELECT * FROM nutrition WHERE recipe_id=?", (rid,)).fetchone()
    if not row:
        return None
    return {
        "facts": {name: row[name] for name in FACTS if row[name] is not None},
        "source": row["source"],
        "share": row["share"],
        "left_out": json.loads(row["left_out"]),
    }
