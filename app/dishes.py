"""Works out what kind of dish a recipe is: its course, cuisine and how it is cooked.

A site's own labels always come first. But many sites give none, or only their own invented ones, so suggest() fills
in what is missing from the name of the dish, its steps, the total time and the main ingredient. The words for titles
are in dish_seed.txt, those for steps below.

Diets are left alone on purpose. A page that says "gluten-free" is believed, but nothing here ever adds such a tag:
one overlooked ingredient could make somebody ill.
"""

import re
from functools import cache
from pathlib import Path

from .vocab import key

QUICK = 30  # minutes in total, to be tagged "quick"

# Ingredient tags that usually make something a main dish, if its name doesn't say otherwise
MAIN_INGREDIENTS = set(
    "chicken turkey duck beef pork lamb veal venison bison sausage salmon tuna cod shrimp crab lobster scallops "
    "mussels clams squid".split()
) | {"white fish", "tofu", "tempeh", "seitan"}

# Without meat these still make a meal
HEARTY = set("pasta noodles rice beans lentils chickpeas quinoa farro barley bulgur couscous".split()) | {
    "black beans",
    "kidney beans",
    "white beans",
    "pinto beans",
    "eggs",
    "egg noodles",
    "paneer",
}
SWEET = {
    "sugar",
    "brown sugar",
    "powdered sugar",
    "sweetened condensed milk",
    "chocolate",
    "chocolate syrup",
    "corn syrup",
    "marshmallows",
    "honey",
    "maple syrup",
    "frosting",
    "cake mix",
    "pudding mix",
}
SAVORY = {
    "onion",
    "garlic",
    "green onion",
    "shallot",
    "soy sauce",
    "chicken broth",
    "vegetable broth",
    "beef broth",
    "black pepper",
    "garlic powder",
    "mustard",
    "dijon mustard",
    "cumin",
    "chili pepper",
    "tomato",
    "white vinegar",
    "apple cider vinegar",
}


def _from_ingredients(main, staples):
    """The course when the name says nothing: "Grandma's favorite" with chocolate and sugar is a dessert.

    main:    standard tags of the main ingredients
    staples: those of flour, sugar, oil and the like
    """
    main, everything = set(main), {*main, *staples}
    if MAIN_INGREDIENTS & main:
        return "main dish"
    flour = any(name.endswith("flour") for name in everything)
    if flour and "yeast" in everything:
        return "baking"
    if SWEET & everything and not SAVORY & everything:
        return "dessert"
    if HEARTY & main:
        return "main dish"
    return "side dish" if main and SAVORY & everything else None


# Words that make a side dish on their own, but not next to meat
VEGETABLES = set(
    "potato bean broccoli cauliflower carrot sprout corn zucchini squash spinach kale cabbage beet mushroom pea parsnip turnip "
    "okra vegetable eggplant choy chard artichoke asparagus plantain yam rice couscous quinoa".split()
)
SPECIFIC = (
    "soup",
    "salad",
    "sandwich",
    "breakfast",
    "dessert",
    "drink",
)  # that can also be somebody's dinner


@cache
def _words():
    """dish_seed.txt as {kind: {word: tag}}, with every word in its simplified form."""
    out: dict[str, dict[str, str]] = {}
    kind = ""
    for line in Path(__file__).with_name("dish_seed.txt").read_text("utf-8").splitlines():
        if line.startswith("## "):
            kind = line[3:].strip()
        elif line and not line.startswith("#"):
            tag, _, words = line.partition(":")
            for word in words.split(","):
                out.setdefault(kind, {}).setdefault(key(word), tag.strip())
    return out


def _from_title(title, words):
    """The tag for the most telling word in a title: the longest one, and among those the last.

    "Taco soup" is a soup and "soup dumplings" are dumplings, because the thing itself comes last in English.
    """
    text = f" {key(title)} "
    # "Chicken soup with dumplings" is about soup: what follows "with" says little.
    start = min(
        (text.find(word) for word in (" with ", " for ", " in ") if text.find(word) > 0), default=len(text)
    )
    for part in (text[: start + 1], text):
        said = part.split()
        phrases = {
            " ".join(said[i:j]) for i in range(len(said)) for j in range(i + 1, min(len(said), i + 5) + 1)
        }
        found = [
            (part.rfind(f" {word} ") + len(word), len(word), words[word]) for word in phrases if word in words
        ]
        if found:
            _, _, tag = max(found)
            # "Beef and broccoli" ends in a vegetable, but isn't a side dish
            meat = MAIN_INGREDIENTS & set(part.split())
            return "main dish" if tag == "side dish" and meat and part.split()[-1] in VEGETABLES else tag
    return None


# How a dish is cooked, by what its steps say. Each is tag: words that show it, as a pattern. The first that fits of
# those on one line wins, so something that says "roast" isn't also "baked".
IN_STEPS = [
    (("slow cooker", r"slow[- ]?cooker|crock[- ]?pot"),),
    (("pressure cooker", r"instant pot|pressure[- ]?cook"),),
    (("air fryer", r"air[- ]?fr(?:y|ie)"),),
    (("sous vide", r"sous[- ]?vide"),),
    (("microwaved", r"\bmicrowave\b(?!-safe)(?! oven[- ]safe)"),),
    (("smoked", r"\bsmoker\b|wood chips|pellet grill"),),
    (
        (
            "grilled",
            r"\b(?:the|a|on|hot|preheat(?: the| a| your)?|your|gas|charcoal) grill\b|\bgrill (?:the|for|until|over|each|on|pan)\b",
        ),
    ),
    (
        ("broiled", r"\bbroil(?:er|ed|ing)?\b"),
        ("roasted", r"\broast(?:ing)?\b(?! (?:beef|pepper|garlic))"),
        (
            "baked",
            r"\bbake\b|\bbaking (?:sheet|dish|pan|tray)|(?<!dutch )(?<!microwave )(?<!low )(?<!warm )\boven\b(?! mitt)",
        ),
    ),
    (
        ("stir-fry", r"stir[- ]?fr(?:y|ie)|\bwok\b"),
        (
            "deep-fried",
            r"deep[- ]?fr(?:y|ie)|(?:fry|frying|heat)\b[^.]{0,80}\b(?:3[4-9]\d ?(?:°|degrees|f\b)|1[789]\d ?°? ?c\b)[^.]{0,40}oil|\binches? of oil|\bheat\b[^.]{0,40}\boil\b[^.]{0,20}\bto (?:about )?3[4-9]\d",
        ),
        ("pan-fried", r"\b(?:skillet|frying pan|saut[eé](?:ed|ing)?|pan[- ]?fry|pan[- ]?sear|griddle)\b"),
    ),
    (
        (
            "steamed",
            r"\bsteam(?:er|ing|ed)?\b(?! escape| vent| off| release)(?=.*(?:basket|steamer|cover|lid|until))",
        ),
    ),
    (("braised", r"\bbrais(?:e|ed|ing)\b"), ("simmered", r"\bsimmer(?:ing|ed)?\b")),
    (("marinated", r"\bmarinat(?:e|ed|ing)\b"),),
]
HEAT = re.compile(
    r"cook|heat|oven|boil|simmer|fry|fried|frie|grill|bak(?:e|ing)|toast|roast|steam|melt|warm|microwave|sear|saut|brown"
    r"|broil|°|degrees|skillet|stove|burner|torch|poach|blanch|caramel|scald|smok",
    re.I,
)
IMPLIED = {"no-bake": "baked"}  # a title that says the first rules out the second


def _from_steps(title, steps):
    """The tags for how a dish is cooked, from the text of its steps."""
    text = steps.lower()
    out = []
    for choices in IN_STEPS:
        out += [tag for tag, pattern in choices if re.search(pattern, text)][:1]
    if "air fryer" in out:  # "preheat the air fryer oven", "fry until golden"
        out = [tag for tag in out if tag not in ("baked", "deep-fried")]
    if len(text) > 40 and not HEAT.search(text) and not HEAT.search(title):
        out.append("no-cook")
    return out


def suggest(title, given, ingredient_tags, total_min, steps="", staples=()):
    """Tags for a dish, on top of the ones its site gave.

    title:           the recipe's name
    given:           {tag: kind} that are known already. A course or cuisine that is there isn't guessed again.
    ingredient_tags: the standard tags of its main ingredients, in order
    total_min:       minutes from start to finish, or None
    steps:           the text of the method, for how it is cooked
    staples:         the tags of its other ingredients, such as sugar and flour

    Returns a list of names of tags.
    """
    kinds, out = set(given.values()), []
    for kind, words in _words().items():
        if kind == "cuisine" and kind in kinds:
            continue
        tag = _from_title(title, words)
        if kind == "course" and kind in kinds:
            # "Dinner" says little about a chicken soup, so it becomes both. Any other course of the site stands.
            said = {name for name, its_kind in given.items() if its_kind == "course"}
            if said - {"main dish", "side dish"} or tag not in SPECIFIC:
                continue
        if tag and tag != "none" and tag not in given:
            out.append(tag)
    out += [tag for tag in _from_steps(title, steps) if tag not in given and tag not in out]
    for said, ruled_out in IMPLIED.items():
        if said in out or said in given:
            out = [tag for tag in out if tag != ruled_out]
    has_course = "course" in kinds or any(tag in _words()["course"].values() for tag in out)
    if not has_course and (course := _from_ingredients(ingredient_tags, staples)):
        out.append(course)
    if total_min and total_min <= QUICK and "quick" not in given:
        out.append("quick")
    return out
