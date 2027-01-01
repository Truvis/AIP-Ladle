"""What a serving contains: read from what a site says, or estimated from the ingredients.

Sites give nutrition as text ("12 g", "320 kcal", "1,200 mg"). numbers() turns that into plain numbers, so that recipes
can be searched and sorted by protein, fiber and the rest, and shown as the label known from food packages.

When a site says nothing, estimate() adds up the ingredients with the built-in table in nutrition_seed.txt. It reads the
line for what makes a difference: "low-fat", "cooked", "85% lean", "egg yolk", "large". It stays an estimate: it knows
nothing about brands, and counts a marinade as if it were all eaten. The interface always says when a figure is an
estimate, and shows what each ingredient added. All of it can be changed: the numbers of one recipe, and what a food
contains, for every recipe it is in (see facts.py).

The numbers of each recipe are kept in the nutrition table. They can be worked out again at any time (see upkeep.py).
"""

import json
import re
from functools import cache

from . import data, tables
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

# What a unit weighs in grams when an amount isn't a volume or weight, and the table has nothing better.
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
    "scoop": 40,
    "can": 411,
    "jar": 400,
    "bunch": 60,
    "head": 500,
}
# Units that mean one of the food itself: "2 fillets salmon", "3 cloves garlic", "1 head cauliflower"
PIECES = ("", "clove", "piece", "fillet", "ear", "stalk", "head", "sheet")
# Exceptions to the two tables above: (unit, food) -> grams
SPECIAL = {
    ("clove", "garlic"): 3,
    ("head", "garlic"): 45,
    ("clove", "whole cloves"): 0.1,
    ("bunch", "green onion"): 100,
    ("bunch", "kale"): 250,
    ("bunch", "swiss chard"): 250,
    ("bunch", "collard greens"): 250,
    ("bunch", "asparagus"): 400,
    ("bunch", "spinach"): 300,
    ("bunch", "broccoli"): 500,
    ("bunch", "broccolini"): 220,
    ("bunch", "carrots"): 350,
    ("bunch", "beets"): 350,
    ("bunch", "radishes"): 120,
    ("stick", "cinnamon"): 3,
    ("stalk", "celery"): 40,
    ("stalk", "lemongrass"): 15,
    ("head", "celery"): 450,
    ("inch", "ginger"): 12,
    ("inch", "cinnamon"): 1.5,
    ("slice", "cheese"): 21,
    ("slice", "ginger"): 3,
    ("slice", "lemon"): 8,
    ("slice", "lime"): 6,
    ("slice", "onion"): 14,
    ("slice", "tomatoes"): 20,
}
# Words that stay in the text of a line, although they say how the food is packed: "1 block feta"
PACKED = re.compile(
    r"^(block|brick|log|bar|loaf|square|envelope|sachet|rack|slab|ball|tube)s?\b(?: of\b)?", re.I
)
# "6 leaves napa cabbage": not six cabbages. What one of these weighs, for foods of which a whole one is big
PART_OF_ONE = re.compile(r"\b(lea(?:f|ves)|rings?|slices?|wedges?|florets?|sticks?|chunks?|cubes?)\b", re.I)
PARTS_OF_ONE = {
    "leaf": 15,
    "leaves": 15,
    "ring": 56,
    "rings": 56,
    "slice": 40,
    "slices": 40,
    "wedge": 60,
    "wedges": 60,
}
PARTS_OF_ONE |= {
    "floret": 12,
    "florets": 12,
    "stick": 10,
    "sticks": 10,
    "chunk": 15,
    "chunks": 15,
    "cube": 10,
    "cubes": 10,
}
MANY_WHOLE = 3000  # grams
MANY_LARGE = 4  # chickens, melons and other things that weigh a lot each
MANY_CALORIES = 1500  # in one serving. More is possible, but worth a second look.
# How much heavier or lighter one of something is than the usual one
SIZES = {"extra large": 1.6, "extra-large": 1.6, "jumbo": 1.6, "large": 1.35, "medium": 1, "small": 0.65}
SIZE = re.compile(
    r"^(?:an?\s+)?[(]?\s*(extra[- ]large|jumbo|large|medium|small)\b|[(](large|medium|small)\b", re.I
)
EGG_SIZES = {
    "extra large": 1.12,
    "extra-large": 1.12,
    "jumbo": 1.26,
    "large": 1,
    "medium": 0.88,
    "small": 0.76,
}
# "Low-sodium" broth and "no salt added" tomatoes, "reduced-sodium", and beans that are rinsed
NO_SALT = re.compile(r"no[- ]salt|unsalted|low[- ]sodium|salt[- ]free|sodium[- ]free|low[- ]salt", re.I)
LESS_SALT = re.compile(r"(?:reduced|less|lower|low)[- ](?:sodium|salt)|\blite\b", re.I)
SALTED_CANS = ("Cans & jars", "Canned goods")
FRYING = re.compile(
    r"\bfor (?:deep[- ]|shallow[- ]|pan[- ])*(?:fry|the fryer)|\bto fry\b|\bfor the fry", re.I
)
FAT_KEPT = 0.12  # the part of the oil in a deep pan that ends up in the food
MUCH_OIL = 400  # grams: more than this is for frying, unless there are many to share it: two large cakes have it in them
MUCH_OIL_EACH = 45  # grams in a serving
# Grams in a serving: nobody eats that, so it is for frying even when there is less of it. That only goes for a recipe that says
# for how many it is, and not for one: "1 serving" can be a whole jar of dressing.
TOO_MUCH_OIL_EACH = 100
MUCH_SPRAY = 5  # grams: what half a minute of spraying gives
FOR_WATER = re.compile(
    r"for (?:the )?(?:pasta |boiling |cooking )*water|\bbrin(?:e|ing)\b|for boiling|for the pasta", re.I
)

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
# "Sour cream, for serving": without an amount it isn't part of what a serving is said to contain.
EXTRA = re.compile(
    r"optional|for (?:serving|garnish|topping|dipping|drizzling|sprinkling|dusting|greasing|the pan|decorat)|to (?:serve|garnish|finish|taste|top)"
    r"|\bgarnish|\btoppings?\b|\bwedges?\b|as needed|if (?:desired|you like)|on the side",
    re.I,
)
ENOUGH = 0.75  # the share of ingredients that has to be counted before an estimate says anything


# --- what a site says ----------------------------------------------------------------------------


def _number(text, unit):
    """ "1,200 mg" to 1200. Turns grams into milligrams and kilojoules into calories where needed. None if it isn't one."""
    calories = re.search(r"\d[\d.,]*(?=\s*k?cal\b)", str(text), re.I) if unit == "kcal" else None
    text = calories.group() if calories else text  # "2322kj (554Kcal)"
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
    if unit == "mg" and said in ("g", "gram", "grams") and value < 10:
        value *= 1000  # "650 g" of sodium is a mistake of the site: it means milligrams
    if unit == "g" and said.startswith(("mg", "milli")):
        value /= 1000
    if said in ("mcg", "µg"):
        value /= 1000 if unit == "mg" else 1_000_000
    return round(value, 2) if value <= MOST else None


# What some sites call them, in small letters
OTHER_NAMES = {
    "calories": "calories", "total calories": "calories", "energy": "calories", "kcal": "calories",
    "fat": "fat", "total fat": "fat", "saturated fat": "saturated_fat", "saturates": "saturated_fat",
    "cholesterol": "cholesterol", "sodium": "sodium", "carbohydrates": "carbs", "carbohydrate": "carbs",
    "total carbohydrate": "carbs", "total carbohydrates": "carbs", "carbs": "carbs", "dietary fiber": "fiber",
    "total fiber": "fiber", "fibre": "fiber", "fiber": "fiber", "total sugars": "sugar", "sugars": "sugar",
    "sugar": "sugar", "protein": "protein",
}  # fmt: skip


def numbers(said):
    """The facts in what a site or a person gave, as {our name: number}. Unknown ones are left out.

    Sites use the names of schema.org, the form in the app uses ours.
    """
    out = {}
    others = {
        OTHER_NAMES.get(re.sub(r"[\W_]+", " ", str(name)).strip().lower()): text
        for name, text in said.items()
    }
    for name, (standard, unit) in FACTS.items():
        text = said.get(standard) if said.get(standard) not in (None, "") else said.get(name)
        text = others.get(name) if text in (None, "") else text
        value = _number(text, unit) if text not in (None, "") else None
        if value is not None:
            out[name] = value
    return _possible(out)


def _possible(facts):
    """Numbers that can be true. Some sites mix up their units, or give the calories of something else."""
    for name in ("sodium", "cholesterol"):  # "39 g" of sodium, where the site means milligrams
        if facts.get(name, 0) >= 10_000:
            facts[name] = round(facts[name] / 1000, 2)
    parts = [facts.get(name) for name in ("fat", "carbs", "protein")]
    if None not in parts and facts.get("calories"):
        # Fat has 9 calories a gram, the others 4. A dish can have more than that, from alcohol, but never far less.
        least = 9 * parts[0] + 4 * parts[1] + 4 * parts[2]
        if least > 1.8 * facts["calories"] and facts["calories"] > 30:
            facts["calories"] = round(least)
    return facts


# --- estimating ----------------------------------------------------------------------------------


chosen = tables.WIDEST  # the official table that this site puts first, one of tables.CHOICES


@cache
def _read_table():
    """The table in use, which is kept in memory. See read_table(), and put_first() in tables.py."""
    found = read_table(data.path("nutrition_seed.txt").read_text("utf-8"))
    tables.put_first(chosen, found[0], found[3])
    return found


def in_use():
    """What read_table() returned for the table in use, with the official table that comes first put in."""
    return _read_table()


def forget_table():
    """Read the table again the next time, because other files are in use now (see databases.py)."""
    _read_table.cache_clear()
    tables.forget()


def _choose(con):
    """Follow what the settings of the site say about which official table comes first."""
    global chosen
    row = con.execute("SELECT value FROM settings WHERE key='nutrition_table'").fetchone()
    wanted = row[0] if row and row[0] in tables.CHOICES else tables.WIDEST
    if wanted != chosen:
        chosen = wanted
        forget_table()


def sources():
    """{food, or (food, words of a kind): where its facts are from} for everything in the table."""
    return _read_table()[3]


def read_table(text):
    """The text of nutrition_seed.txt as four dicts.

    foods:    {food: (facts for 100 g, grams in a cup, grams of one)}
    kinds:    {food: [(words, that same tuple), ...]}
    packages: {(word, food or ""): grams}
    sources:  {food: "u11282 Onions, raw / c20034 Onion, raw"}: where a food's facts are from, as that file writes it (see
              its first lines). For a kind: {(food, words)}
    """
    foods: dict[str, tuple] = {}
    kinds: dict[str, list] = {}
    packages: dict[tuple, float] = {}
    sources: dict[str, str] = {}
    section = ""
    for line in text.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
        if not line or line.startswith("#"):
            continue
        if section == "Packages":
            said, _, names = line.partition(":")
            weight, _, words = said.partition(" ")
            for word in words.split(","):
                for food in names.split(","):
                    packages[word.strip(), food.strip()] = float(weight)
            continue
        facts, cup, each, rest = line.split("|")
        source, _, names = rest.partition(" : ")
        names, _, words = names.partition("~")
        values = dict(zip(IN_TABLE, map(float, facts.split()), strict=True))
        weights = [None if text.strip() == "-" else float(text) for text in (cup, each)]
        listed = tuple(word.strip() for word in words.split(",") if word.strip())
        for food in names.split(","):
            if listed:
                kinds.setdefault(food.strip(), []).append((listed, (values, *weights)))
                sources[food.strip(), ", ".join(listed)] = source.strip()
            else:
                foods[food.strip()] = (values, *weights)
                sources[food.strip()] = source.strip()
    return foods, kinds, packages, sources


def foods_known():
    """The names of all foods in the table, without the kinds."""
    return list(_read_table()[0])


@cache
def _says(word):
    """A pattern for a word or its plural on its own: "2%" but not in "52%"."""
    return re.compile(rf"(?<![\w%.]){re.escape(word)}s?(?![\w%])", re.I)


own: dict[str, tuple] = {}  # {food: row} for what somebody or AI said about foods (the table food_facts)
own_kinds: dict[tuple, tuple] = (
    {}
)  # {(food, words): row} for the kinds that somebody changed (the table kind_facts)


def load_own(con):
    """Read which table comes first, and the foods that were given other values. Call it after each change to them."""
    _choose(con)
    found = {}
    for row in con.execute(
        "SELECT f.name, x.* FROM food_facts x JOIN foods f ON f.id=x.food_id WHERE x.source<>'none'"
    ):
        _, cup, each = _read_table()[0].get(row["name"].lower(), ({}, None, None))
        facts = {name: row[name] or 0.0 for name in IN_TABLE}
        found[row["name"].lower()] = (facts, row["cup"] or cup, row["each"] or each)
    kinds = {}
    for row in con.execute("SELECT f.name, x.* FROM kind_facts x JOIN foods f ON f.id=x.food_id"):
        food = row["name"].lower()
        built = next((kind for words, kind in kinds_of(food) if words == row["words"]), None)
        if built:
            facts = {name: row[name] or 0.0 for name in IN_TABLE}
            kinds[food, row["words"]] = (facts, row["cup"] or built[1], row["each"] or built[2])
    own.clear()
    own.update(found)
    own_kinds.clear()
    own_kinds.update(kinds)


def kinds_of(food):
    """The kinds of a food that the built-in table has separately, as [("80%, 80/20", row), ...]."""
    return [(", ".join(words), row) for words, row in _read_table()[1].get(food.lower(), ())]


def built_in(food, tag=""):
    """What the built-in table says about a food, or None."""
    return _facts_for(food.lower(), tag, {})


def counted_as(food, tag=""):
    """The name that the built-in table counts a food as: itself, or the general food with its tag. "" for neither."""
    table = _read_table()[0]
    return next((name for name in (food.lower(), tag, f"{tag}s", f"{tag}es") if name in table), "")


def source_of(food, tag="", kind=""):
    """Where the built-in facts of a food, or of a kind of it, are from, as nutrition_seed.txt says it. "" for none."""
    sources = _read_table()[3]
    return sources.get((food.lower(), kind), "") if kind else sources.get(counted_as(food, tag), "")


def _facts_for(food, tag, changed=own):
    """The row for a food, or for the general food with its tag. None if there is neither."""
    if food in changed:
        return changed[food]
    return _read_table()[0].get(counted_as(food, tag))


def _is_cooked(text, unit):
    """Whether the amount is of the cooked food.

    "2 cups cooked rice" and "2 cups pasta (cooked)" are. "8 oz pasta, cooked and drained" is weighed before cooking, and
    "cooked according to the package" says what to do.
    """
    said = re.search(
        r"(?<!un)(?<!not )(?<!\w)(?:pre-?)?cooked\b(?! (?:according|as|per|to|until|al dente|in|for|following))|\bleftover\b|\brotisserie\b",
        text,
        re.I,
    )
    if not said:
        return False
    after = re.search(r"[,;]", text[: said.start()])  # behind a comma it is something to do
    return not after or unit in VOL and unit != ""


def _is_dried(text, unit, aisle):
    """Whether beans or herbs are the dried ones: when it says so. By the pound, beans are too, and herbs are fresh."""
    if re.search(r"\bcans?\b|canned|\btins?\b|drained|\bcooked\b(?! (?:according|until))", text, re.I):
        return False
    return bool(re.search(r"\bdried\b|\bdry\b|soaked|picked over|\bsorted\b", text, re.I)) or (
        unit == "lb" and aisle != "Produce"
    )


def facts_of(item):
    """The row of the table for a line of a recipe: the kind it names ("skim milk"), or else the food in general."""
    text = f"{item.get('about') or ''} {item.get('rest') or ''}{' canned' if item['unit'] == 'can' else ''}"
    cooked, dried = _is_cooked(text, item["unit"]), _is_dried(text, item["unit"], item.get("aisle"))
    for words, row in _read_table()[1].get(item["food"], ()):
        row = own_kinds.get((item["food"], ", ".join(words)), row)
        if "dried" in words:
            if dried or any(_says(word).search(text) for word in words if word != "dried"):  # "rubbed sage"
                return row
            continue
        if "cooked" in words and cooked:
            return row
        if any(_says(word).search(text) for word in words if word != "cooked"):
            return row
    return _facts_for(item["food"], item["tag"])


def _package(word, food):
    """What a package of a food weighs, or None. word: "package", "can", "block" …"""
    packages = _read_table()[2]
    return packages.get((word, food))


def _size(item):
    """How one of this food compares with the usual one, from "large", "small" and so on."""
    said = SIZE.search(item.get("rest") or "")
    if not said or item["food"] in ("flour tortillas", "cucumber"):  # their sizes have lines of their own
        return 1
    word = (said.group(1) or said.group(2)).lower()
    return (EGG_SIZES if item["food"] == "eggs" else SIZES)[word]


def grams(item, row):
    """What an amount of a food weighs, or None if that can't be told.

    item: needs "food", "qty", "qty_max", "unit", "alt_qty" and "alt_unit". "rest" is used for sizes when it is there.
    row:  the food's row of the table
    """
    _, cup, each = row
    middle = (item["qty"] + item["qty_max"]) / 2 if item["qty"] and item["qty_max"] else item["qty"]
    pairs = [(middle, item["unit"]), (item["alt_qty"], item["alt_unit"])]
    if item["alt_unit"] in WEIGHT:  # "1 1/2 cups (180 g)": the scales know best
        pairs.reverse()
    packed = PACKED.match(item.get("rest") or "")
    for amount, unit in pairs:
        if not amount:
            continue
        if unit in WEIGHT:
            return amount * WEIGHT[unit]
        if unit in VOL:
            if known := _package(unit, item["food"]):
                return amount * known
            if cup:
                return amount * VOL[unit] / VOL["cup"] * cup
        if (unit, item["food"]) in SPECIAL:
            return amount * SPECIAL[unit, item["food"]]
        word = packed.group(1).lower() if packed and not unit else unit
        if word and (known := _package(word, item["food"])):
            return amount * known
        if unit in PIECES and each:
            text = item.get("rest") or ""
            if part := PART_OF_ONE.search(text):  # "6 leaves napa cabbage", "12 pineapple rings"
                return amount * PARTS_OF_ONE[part.group(1).lower()] if each > 150 else amount * each
            weight = amount * each * _size(item)
            # "600 tomatoes", "6 bone-in chicken", "17.3 puff pastry": a unit or a word is missing, so nobody knows
            odd = amount > 3 and amount * 4 % 1 > 0.01
            most = max(MANY_WHOLE, MANY_LARGE * each)
            return None if amount > 1 and weight > most or odd else weight
        if unit == "slice" and each and each < 60:  # bread and cheese, but not a slice of a whole pineapple
            return amount * each
        if unit in UNIT_GRAMS:
            return amount * UNIT_GRAMS[unit]
    return None


def _eaten(item, weight, servings=None):
    """The part of an ingredient that ends up on the plate: little of the oil for frying, or the salt in the water."""
    text = item.get("rest") or ""
    if item["food"] == "cooking spray":
        return min(weight, MUCH_SPRAY)  # "1 can cooking spray" is what to have at hand, not what goes in
    if (item.get("tag") or "").endswith("oil") or item["food"] in ("lard", "shortening", "ghee"):
        each = weight / (servings or 1)
        much = weight > MUCH_OIL and each > MUCH_OIL_EACH
        much = much or (servings or 1) > 1 and weight > 150 and each > TOO_MUCH_OIL_EACH
        if much or (weight > 60 and FRYING.search(text)):
            return min(110, max(40, weight * FAT_KEPT))
    if re.search(r"\bzest", text, re.I) and not re.search(r"juice", text, re.I) and item["unit"] not in VOL:
        return min(weight, 6 * (item["qty"] or 1))
    if item["food"] == "salt" and FOR_WATER.search(text):
        return weight * 0.05
    return weight


def _sodium(item):
    """What part of the usual sodium is in it, from "low-sodium", "no salt added" and "rinsed"."""
    text = item.get("rest") or ""
    if item["food"] in ("soy sauce", "tamari", "dark soy sauce", "teriyaki sauce"):
        return 0.62 if LESS_SALT.search(text) or NO_SALT.search(text) else 1
    if item.get("aisle") not in SALTED_CANS and item["tag"] not in ("peanut butter", "peanut"):
        return 1
    if NO_SALT.search(text):
        return 0.15
    if LESS_SALT.search(text):
        return 0.6
    return 0.6 if re.search(r"\brinsed\b", text, re.I) and item["unit"] in ("can", "oz", "cup") else 1


def weigh(food, tag, qty, unit):
    """What some amount of a food weighs in grams, or None if that can't be told."""
    if not qty:
        return 0.0 if qty == 0 else None
    row = _facts_for(food, tag) or ({}, None, None)
    return grams(
        {"food": food, "qty": qty, "qty_max": None, "unit": unit, "alt_qty": None, "alt_unit": ""}, row
    )


def _extra_egg(item):
    """ "1 egg plus 2 egg yolks" is read as one line about eggs. This is what comes on top, as a line of its own."""
    m = re.search(
        r"\beggs?\b\s*(?:,\s*)?(?:\+|plus|and|&)\s*(\d+)?\s*(?:large |extra |egg )*(yolk|white)s?\b",
        item.get("rest") or "",
        re.I,
    )
    if item["food"] != "eggs" or not m or not item["qty"]:
        return None
    return {
        **item,
        "qty": float(m.group(1) or 1),
        "qty_max": None,
        "alt_qty": None,
        "rest": f"egg {m.group(2)}",
        "about": "",
    }


def _counted(items):
    """The lines an estimate adds up. What can be used instead, and water, don't count."""
    for item in items:
        if item["part"] == "or" or item["food"] == "water":
            continue
        if not item["food"] and not item["name"]:  # a tool or a remark, see vocab.is_remark()
            continue
        extra = _extra_egg(item)
        if extra:
            yield {**item, "rest": "egg", "about": ""}
            yield extra
        else:
            yield item


def _is_extra(item):
    """Whether a line without an amount is something to put on top or on the side."""
    said = f"{item.get('original') or ''} {item.get('section') or ''}"
    return not item["qty"] and bool(EXTRA.search(said))


def lines(items, servings=None):
    """What each ingredient adds: {"item", "grams", "facts", "counts"}. "grams" is None if it can't be told.

    servings: of the whole recipe, which tells oil for frying from oil in the dough
        counts: whether leaving it out makes the total incomplete. A trifle such as "salt to taste" doesn't.
    """
    for item in _counted(items):
        row = facts_of(item) if item["food"] else None
        weight = grams(item, row) if row else None
        if weight is None:
            trifle = item["food"] in TRIFLE_FOODS or item.get("aisle") in TRIFLES
            yield {"item": item, "grams": None, "facts": {}, "counts": bool(item["qty"]) or not trifle}
            continue
        weight = _eaten(item, weight, servings)
        facts = {
            name: row[0][name] * weight / 100 * (_sodium(item) if name == "sodium" else 1)
            for name in IN_TABLE
        }
        yield {"item": item, "grams": weight, "facts": facts, "counts": True}


def estimate(items, servings):
    """Add up the ingredients.

    items: lines from parse_block(), or rows of the ingredients table with "food", "tag" and "aisle" added

    Returns (facts for one serving, or None if too much is unknown; share of ingredients counted; names left out).
    """
    total, counted, missing, left_out = dict.fromkeys(IN_TABLE, 0.0), 0, 0, []
    for line in lines(items, servings):
        item = line["item"]
        if line["grams"] is None and line["counts"]:
            left_out.append(item["food"] or item["name"] or item["rest"][:40])
            missing += not _is_extra(item)
            continue
        counted += 1
        for name, value in line["facts"].items():
            total[name] += value
    share = counted / (counted + missing) if counted else 0
    if not servings or share < ENOUGH:
        return None, share, left_out
    digits = {"calories": 0, "cholesterol": 0, "sodium": 0}
    return {name: round(total[name] / servings, digits.get(name, 1)) for name in IN_TABLE}, share, left_out


# --- keeping the numbers -------------------------------------------------------------------------


def with_aisles(vocab, items):
    """Every food in some lines, each with the aisle it is sold in."""
    return [
        {**item, "aisle": vocab.foods[item["food_id"]]["aisle"] if item["food_id"] else ""}
        for item in every_food(items)
    ]


def _with_calories(guess, calories, from_site):
    """An estimate that agrees with the calories somebody gave: all of it becomes as much larger or smaller.

    A site can be far off, such as "1 calorie". Then the estimate stays as it is. What a person typed always counts.
    """
    if not calories or not guess["calories"]:
        return {**guess, "calories": calories or guess["calories"]}
    ratio = calories / guess["calories"]
    if from_site and not 0.25 <= ratio <= 4:
        return guess
    scaled = {name: round(value * ratio, 1) for name, value in guess.items()}
    return {**scaled, "calories": calories}


def _for_one_serving(facts, guess, servings):
    """What a site says, for one serving. Some give the numbers of the whole pan.

    guess: the calories in one serving by our own count, or None when that is unknown. Returns None when the site's
           numbers can't be right at all: one says that a chocolate ball has 87,424 calories.
    """
    calories = facts["calories"]
    shared = calories / servings if servings and servings > 1 else 0
    if guess:
        as_expected = 0.6 <= shared / guess <= 1.6 and calories > 1.8 * guess
        whole_pan = as_expected or shared >= 100 and calories > max(2500, 3 * guess)
    else:
        whole_pan = 100 <= shared <= 1300 and calories > 2500
    if whole_pan:
        return {name: round(value / servings, 1) for name, value in facts.items()}
    return facts if calories < (8 * guess if guess else 5000) else None


def store(con, vocab, rid, said, items, servings):
    """Work out a recipe's numbers and keep them.

    said:  what the site or a person gave (the recipe's nutrition column, already read from JSON)
    items: its lines from parse_block()
    """
    facts, source, share, left_out = numbers(said), said.get("by") or "site", 1.0, []
    if source == "ingredients":  # somebody would rather have the estimate than what the site says
        facts = {}
    calories = facts.get("calories", 0)
    if len(facts) < 2 or (source == "site" and calories > MANY_CALORIES):
        guess, counted, others = estimate(with_aisles(vocab, items), servings)
        if len(facts) < 2:  # calories alone say too little to put the rest at zero
            share, left_out = counted, others
            if guess:
                facts, source = _with_calories(guess, calories, source == "site"), "estimate"
        else:
            facts = _for_one_serving(facts, guess and guess["calories"], servings)
            if not facts:
                facts, share, left_out = guess or {}, counted, others
                source = "estimate" if guess else ""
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
