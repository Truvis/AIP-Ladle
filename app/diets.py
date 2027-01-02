"""Whether a diet that a site says a recipe is for can be right, going by what goes in.

Ladle never adds a tag such as "vegan" by itself. But sites are wrong too: in a library of 920 recipes, a risotto with shrimp
was called vegetarian, crepes with three eggs vegan, and short ribs with two spoons of wheat flour gluten-free. A search for
"gluten-free" that finds those is worse than one that finds too little. So such a tag is left off, and the page says why.

Only what is beyond doubt counts. "Butter or margarine", "optional", "use tamari if gluten-free" and "vegan cream cheese" are
left alone, and a recipe without a contradiction isn't confirmed by that: this knows nothing about brands or traces.
"""

import re

from .ingredients import every_food

# A line with one of these says itself how it fits the diet, or that it can be left out
EXPLAINED = re.compile(
    r"\b(?:vegan|vegetarian|veggie|plant|gf|fodmap|meatless|(?:plant|dairy|lactose|gluten|meat|egg|nut|milk|wheat)[- ]?(?:free|based|friendly))\b"
    r"|option|\bif |omit|leave out|certified|tamari|of (?:your )?choice|(?:for|to) serv|garnish|non-?dairy",
    re.I,
)
ANOTHER = re.compile(
    r"\bor\b|(?<!\d)/(?!\d)|substitut|\bsub\b|replace|instead|alternativ", re.I
)  # there may be something else to take
KNOWN = ("vegetarian", "vegan", "dairy-free", "gluten-free", "nut-free")
MEAT_AISLES = ("Meat & poultry", "Fish & seafood")
NO_MEAT = {"meat substitute", "vegetarian sausage", "vegan bacon", "seaweed", "tofu", "tempeh", "seitan"}
MEAT_TOO = set(
    "chicken broth,beef broth,turkey broth,veal stock,pork stock,fish stock,seafood stock,chicken bouillon,beef bouillon,fish sauce,"
    "oyster sauce,anchovies,anchovy paste,bonito flakes,dashi,lard,bacon grease,beef tallow,duck fat,clam juice,shrimp paste,gelatin,"
    "salami,pepperoni,bacon,ham,prosciutto,sausage".split(",")
)
PLANTS = re.compile(
    r"\b(?:almond|soy|oat|coconut|rice|cashew|hemp|hazelnut|plant|vegan|macadamia|pea)\b|margarine|creamer|egg|tofu|juice"
)
GLUTEN = re.compile(
    r"^(?:(?:white )?whole wheat |bread |cake |all-purpose |self-rising |pastry |high-gluten |rye |spelt |00 )flour$|^(?:dark |light )?soy sauce$"
    r"|^(?:panko|(?:fresh )?breadcrumbs|couscous|bulgur|barley|pearl barley|farro|semolina|seitan|vital wheat gluten|wheat germ|wheat bran|beer"
    r"|spaghetti|penne|macaroni|fettuccine|linguine|orzo|lasagna noodles|egg noodles|rigatoni|udon noodles|ramen noodles|flour tortillas"
    r"|puff pastry|phyllo|graham crackers|graham cracker crumbs|burger buns|naan|pita|sourdough bread|baguette|malt|wheat berries)$"
)
NUTS = {
    "almond",
    "walnut",
    "pecan",
    "cashew",
    "pistachio",
    "hazelnut",
    "macadamia nut",
    "brazil nut",
    "pine nut",
    "peanut",
    "peanut butter",
    "almond flour",
    "almond butter",
}


def _breaks(diet, food, line):
    """Whether a food is against a diet. food: a row of Vocab.foods. line: what the recipe wrote"""
    name, tag, aisle = food["name"], food["tag"] or food["name"], food["aisle"]
    meat = (aisle in MEAT_AISLES and tag not in NO_MEAT) or name in MEAT_TOO
    dairy = aisle == "Dairy & eggs" and not PLANTS.search(name)
    if diet == "vegetarian":
        return meat
    if diet == "vegan":
        return meat or dairy or name in ("eggs", "egg whites", "egg yolks", "honey", "ghee")
    if diet == "dairy-free":
        return dairy
    if diet == "gluten-free":
        return bool(GLUTEN.search(name))
    return diet == "nut-free" and tag in NUTS and "extract" not in line


def contradicted(vocab, diets, items):
    """The diets that can't be right, with what is against each: {"vegan": "eggs"}.

    diets: names of diet tags
    items: the recipe's ingredients from parse_block()
    """
    out = {}
    for diet in diets:
        for item in items:
            line = item.get("original") or ""
            if EXPLAINED.search(line) or "optional" in (item.get("section") or "").lower():
                continue
            others = [vocab.foods.get(one["food_id"]) for one in item["more"] if one["part"] == "or"]
            known = others and len(others) == len(re.findall(r"\bor\b", line, re.I))
            if ANOTHER.search(line) and not (
                known and all(food and _breaks(diet, food, line.lower()) for food in others)
            ):
                continue
            foods = [vocab.foods.get(one["food_id"]) for one in every_food([item]) if one["part"] != "or"]
            against = next((food for food in foods if food and _breaks(diet, food, line.lower())), None)
            if against:
                out[diet] = against["name"]
                break
    return out
