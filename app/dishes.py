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
NOT_QUICK = 60  # with more than this it isn't, whatever its site says

# Ingredient tags that usually make something a main dish, if its name doesn't say otherwise
MAIN_INGREDIENTS = set(
    "chicken turkey duck beef pork lamb veal venison bison sausage salmon tuna cod shrimp crab lobster scallops "
    "mussels clams squid trout herring mackerel sardines octopus rabbit goose quail pheasant oxtail goat".split()
) | {"white fish", "tofu", "tempeh", "seitan", "meat substitute", "vegetarian sausage"}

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


# What sites call their own shelves, when that isn't a standard name. Only for those: as a word in a title "bread" says less.
LABELS = {
    "main dish": "main meal, main meals, main entree, main entrees, main plates, large plates, meat dish, fish dish, pasta dish, "
    "pasta dishes, chicken dishes, rice dishes, noodle dishes, hoofdgerecht, hoofdgerechten",
    "side dish": "veggie dishes, vegetable dishes, vegetable side, vegetable sides",
    "baking": "bread, breads, sourdough, sourdough bread, pastry, pastries, biscuits, bakes, rolls, bread rolls, muffins, loaves",
    "dessert": "cheesecake, cheesecakes, cupcakes, mini cakes, sweet pie, sweet pastry, ice cream, frozen dessert, frozen treats, "
    "cookies + bars, bars, brownies, frosting, icing, confectionery, chocolates",
    "sauce": "salsa, salsas, jam, jams, jellies, jams and jellies, jams & marmalades, relish, chutney, pesto, gravy, spice mix, "
    "spice mixes, seasoning, seasonings, dry rubs and seasonings, syrup, syrups, spreads, dips",
    "snack": "crackers, crackers and chips, chips, munchies, nibbles",
    "appetizer": "small plates, small bites, canapes, antipasti, tapas",
    "drink": "tea, coffee, beer, wine, juice, juices, shakes, milkshakes, mocktails, hot drinks",
    "soup": "chili, chilis, broth",
    "sandwich": "wraps, toasties, subs",
    "breakfast": "pancakes, waffles, oatmeal, granola, brekkie",
}


def _people(title):
    """The cuisine that a title names outright, or None: "Korean-style burger", but not "French toast"."""
    text = f" {key(title)} "
    for words, tag in _words()["cuisine"].items():
        if tag == "none" and " " in words:
            text = text.replace(f" {words} ", " ")
    found = {PEOPLES[word] for word in text.split() if word in PEOPLES}
    return found.pop() if len(found) == 1 else None


@cache
def _labels():
    """LABELS as {simplified label: tag}."""
    return {key(label): tag for tag, labels in LABELS.items() for label in labels.split(",")}


def from_label(label):
    """The course that a site means by one of its own shelves, such as "Main Meals", or None."""
    return _labels().get(key(label))


# What a dish is, whatever it is eaten as. A smoothie that its site calls breakfast is still a drink
FORMS = ("soup", "salad", "sandwich", "drink", "sauce", "baking")
# What sites put on most recipes, or on everything from half a continent. A title that says more goes with it
GENERIC = {"american", "asian", "mediterranean", "african"}
# With one of these in the title nothing else is needed: "Korean-style chicken burger" isn't American
PEOPLES = {
    word: tag
    for tag, words in {
        "korean": "korean",
        "japanese": "japanese",
        "chinese": "chinese szechuan sichuan cantonese",
        "thai": "thai",
        "vietnamese": "vietnamese",
        "indian": "indian",
        "mexican": "mexican",
        "italian": "italian sicilian tuscan",
        "greek": "greek",
        "spanish": "spanish",
        "french": "french",
        "german": "german",
        "polish": "polish",
        "portuguese": "portuguese",
        "hungarian": "hungarian",
        "filipino": "filipino",
        "moroccan": "moroccan",
        "ethiopian": "ethiopian",
        "brazilian": "brazilian",
        "caribbean": "caribbean jamaican cuban",
        "cajun": "cajun creole",
        "irish": "irish",
        "british": "british english scottish welsh",
        "middle eastern": "lebanese turkish persian israeli yemenite",
    }.items()
    for word in words.split()
}


# "Turkey chili II" is a pot of chili. "Garlic chili oil" and "mango, chili and lime cups" aren't
CHILI_LAST = re.compile(r"\bchill?i(?: (?:recipe|i+|i?v|ever))*(?: (?:/|with|for|in|and bean)(?= ).*)? ?$")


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


# What a title can't be about when it only comes after "with": "rissoles with curry sauce" isn't a sauce
ON_THE_SIDE = {"sauce", "side dish", "appetizer", "drink", "salad", "soup", "baking", "snack"}
# Meat in a title, as the title says it
MEAT = MAIN_INGREDIENTS | set(
    "fish meat ham steak prawn meatball poulet halibut haddock monkfish mullet snapper catfish tilapia sardine swordfish rib chop "
    "brisket liver kidney game".split()
)
# With one of these, a tart or a crumble is no dessert
NOT_SWEET = set(
    "onion leek tomato spinach mushroom asparagus broccoli kale cabbage feta cheddar gruyere bacon shallot parmesan stilton "
    "gorgonzola goat pea potato crab courgette thyme".split()
)


def _from_title(title, words):
    """The tag for the most telling word in a title: the longest one, and among those the last.

    "Taco soup" is a soup and "soup dumplings" are dumplings, because the thing itself comes last in English. What is in
    brackets only counts when the rest says nothing: "Chicken costoletta (Cheesecake Factory copycat)".
    """
    title = re.sub(r"[,;:|]+(?=\s)", " . ", title)  # "Mandarin orange, chicken" isn't orange chicken
    plain = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", title)
    found = _from_words(plain, words)
    return found or (_from_words(title, words) if plain != title else None)


def _from_words(title, words):
    """The work of _from_title(), for a title without what is in brackets."""
    text = f" {' / '.join(key(part) for part in title.split(' . '))} "
    first, of, _ = text.partition(
        " of "
    )  # "lasagna of mushrooms", but "cream of mushroom soup" and "leg of lamb"
    if of and (tag := _from_words(first, words)) in ("main dish", "salad", "sauce"):
        return tag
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
            (part.rfind(f" {word} ") + len(word), len(word), words[word])
            for word in phrases
            if word in words and (word not in ("chili", "chilli") or CHILI_LAST.search(part))
        ]
        if part == text and start < len(
            text
        ):  # a sauce on the side says nothing: "salmon with pesto" isn't Italian
            sauces = {word for word, tag in _words()["course"].items() if tag == "sauce"}
            found = [one for one in found if not any(part.endswith(f" {sauce} ") for sauce in sauces)]
        if found:
            _, _, tag = max(found)
            if part == text and start < len(text) and tag in ON_THE_SIDE:
                return None
            first, joined, _ = part.rpartition(" and ")
            if (
                tag == "sauce"
                and joined
                and (MEAT | {"main dish"}) & {*first.split(), _from_words(first, words)}
            ):
                return "main dish"  # "beef tips and gravy", but not "honey and mustard sauce"
            # "Beef and broccoli" ends in a vegetable, but isn't a side dish, and "salmon loaf" isn't bread
            meat = MEAT & set(part.split())
            if tag == "side dish" and meat and part.split()[-1] not in ("stuffing", "gravy"):
                return "main dish"
            return "main dish" if tag in ("baking", "dessert") and meat and "dough" not in part else tag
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
            r"\b(?:the|a|on|hot|preheat(?: the| a| your)?|your|gas|charcoal) grill\b(?! or broiler)|\bgrill (?:the|for|until|over|each|on|pan)\b",
        ),
    ),
    (
        (
            "roasted",  # not "the roast" and "a roasting pan", which are things
            r"(?<!the )(?<!your )(?<!chuck )(?<!pot )(?<!rib )(?<!this )(?<!trim )(?<!a )(?<!pan-)(?<!dry )\broast(?:ing)?\b"
            r"(?! (?:beef|pepper|garlic|pan|tin|rack|dish|tray|is|has|from|out|into|in half))",
        ),
        (
            "baked",
            r"(?<!no )(?<!no-)\bbake\b(?! shop)|(?<!dutch )(?<!microwave )(?<!low )(?<!warm )(?<!of )\boven\b(?! mitt|[- ]safe|[- ]proof)",
        ),
        ("broiled", r"\bbroil(?:er|ed|ing)?\b"),
    ),
    (
        ("stir-fry", r"stir[- ]?fr(?:y|ie)|(?<!or )\bwok\b(?! or\b)"),
        (
            "deep-fried",
            r"deep[- ]?fr(?:y(?!ing pan)|ie)|(?<!pre)(?<!pre-)\bheat\b(?:(?!oven)[^.]){0,60}\boil\b[^.]{0,30}\b(?:to|at|reaches) (?:about |around )?"
            r"(?:3[4-9]\d|1[789]\d ?°? ?c\b)|\binches? of (?:\w+ )?oil",
        ),
        (
            "pan-fried",
            r"pan[- ]?(?:fry|fried|sear)|\bsear\b|\bgriddle\b|\b(?:skillet|frying pan)\b(?=.{0,400}\b(?:(?:per|each|other|second|both) sides?|flip|turn(?:ing)? "
            r"(?:over|once|them|it)|golden|crisp))",
        ),
    ),
    (
        (
            "steamed",
            r"\bsteamer\b|\bsteam (?:the|them|it|for|until|over|all|in)\b(?! (?:to|out|off|from|dry|seconds|escape|release|30 sec|1 min))",
        ),
    ),
    (
        ("braised", r"\bbrais(?:e|ing)\b(?! liquid)"),
        (
            "simmered",
            r"\bsimmer(?:ing)?\b(?! water|[- ]safe)(?<!of simmering)(?<!until simmering)(?<!starts to simmer)(?<!to a bare simmer)",
        ),
    ),
    (("marinated", r"\bmarinat(?:e|ing)\b|\bmarinated (?!artichoke|olive|mushroom|feta|tomato)"),),
]
# "Turn the oven to broil" is the broiler and not the oven
BROILER = re.compile(
    r"\boven(?:['’]?s)?(?: \w+){0,2} (?:to|on|for) (?:high |the )?broil(?:er)?\b|\boven(?:['’]?s)? broiler\b"
)
HEAT = re.compile(
    r"cook|heat|oven|boil|simmer|fry|fried|frie|grill|bak(?:e|ing)|toast|roast|steam|melt|warm|microwave|sear|saut|brown"
    r"|broil|°|degrees|skillet|stove|burner|torch|poach|blanch|caramel|scald|smok",
    re.I,
)
IMPLIED = {"no-bake": "baked"}  # a title that says the first rules out the second


def _from_steps(title, steps):
    """The tags for how a dish is cooked, from the text of its steps."""
    text, name = BROILER.sub("broiler", steps.lower()), title.lower()
    out = []
    for choices in IN_STEPS:
        out += [tag for tag, pattern in choices if re.search(pattern, text)][:1]
    if "air fryer" in out:  # "preheat the air fryer oven", "fry until golden"
        out = [tag for tag in out if tag not in ("baked", "deep-fried")]
    # Melting butter in the microwave isn't cooking in it, and neither is searing meat for the slow cooker frying
    others = set(out) - {"microwaved", "marinated"}
    if "microwaved" in out and others and not re.search(r"microwav|\bmug\b", name):
        out.remove("microwaved")
    if "pan-fried" in out and others & {
        "slow cooker",
        "pressure cooker",
        "baked",
        "roasted",
        "braised",
        "smoked",
        "sous vide",
    }:
        out.remove("pan-fried")
    if "simmered" in out and others & {"baked", "roasted", "slow cooker", "pressure cooker"}:
        out.remove("simmered")  # its filling or sauce
    if (
        not others
        and re.search(r"\b(?:skillet|frying pan|saut[eé])", text)
        and not re.search(r"\bboil", text)
    ):
        out.append("pan-fried")  # there is nothing else it could be
    if len(text) > 40 and not HEAT.search(text) and not HEAT.search(title):
        out.append("no-cook")
    return out


def _is_savory(title, main, staples):
    """Whether a tart, crumble or the like is no dessert, going by its name and by what goes in."""
    everything = {*main, *staples}
    return bool(
        NOT_SWEET & set(key(title).split()) and (SAVORY & everything or everything and not SWEET & everything)
    )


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
        said = {name for name, its_kind in given.items() if its_kind == kind}
        tag = _from_title(title, words)
        if kind == "cuisine":
            tag = _people(title) or tag
            if said and (said - GENERIC or tag in GENERIC):
                continue
        if kind == "course" and tag == "dessert" and _is_savory(title, ingredient_tags, staples):
            tag = "main dish"  # "caramelized onion tart"
        # A course that the site gives stands. What the dish is goes with it, and "dinner" says little about a cake
        if kind == "course" and said and tag not in FORMS:
            if said - {"main dish", "side dish", "lunch"} or tag != "dessert":
                continue
        if tag and tag != "none" and tag not in given:
            out.append(tag)
    if {"salad", "side dish"} & set(given) and re.search(
        r"^(?!.*\b(?:with|and|in)\b).*\b(?:dressing|vinaigrette)$", title.strip(), re.I
    ):
        out.append("sauce")  # sites put a dressing with the salads
    out += [tag for tag in _from_steps(title, steps) if tag not in given and tag not in out]
    for said, ruled_out in IMPLIED.items():
        if said in out or said in given:
            out = [tag for tag in out if tag != ruled_out]
    has_course = "course" in kinds or any(tag in _words()["course"].values() for tag in out)
    if not has_course and (course := _from_ingredients(ingredient_tags, staples)):
        out.append(course)
    # What sites that tell lunch from dinner put under lunch most. Anything else is as likely to be somebody's dinner.
    filling = (MAIN_INGREDIENTS | HEARTY) & set(ingredient_tags)
    if "course" not in kinds and ("sandwich" in out or "salad" in out and filling):  # not coleslaw
        out.append("lunch")
    if total_min and total_min <= QUICK and "quick" not in given:
        out.append("quick")
    return out
