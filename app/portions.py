"""How many a recipe serves and how long it takes, when it says so in other words. Nothing in here guesses.

A page often has no number for the servings, while its text says "enough for 4" or "divide among four bowls", or its list has
4 pork chops. Each rule below was tested with recipes that do give the number, and only those stayed that agree with it for
nine of ten. Working the servings out from the weight or the name of a dish was tried with 7,903 recipes too. It was within a
quarter of the truth for 43 in 100, and even for the surest ones for 55, so that isn't done: the recipe is shown without
numbers for a serving, and says why.
"""

import re

from .sense import servings_of
from .text import servings as read_servings

NUMBERS = {
    word: number
    for number, word in enumerate("two three four five six seven eight nine ten eleven twelve".split(), 2)
}
NUMBER = rf"(\d{{1,2}}|{'|'.join(NUMBERS)})"
# "Serves 4.", "enough for six people", "makes 8 servings". Not "serves 2 cups" or "serve with 3 lemons"
SAYS = re.compile(
    rf"\b(?:serves|feeds|enough (?:for|to (?:serve|feed))) (?:about |around |approximately |roughly |up to )?{NUMBER}\b"
    rf"(?: ?(?:-|–|to|or) ?{NUMBER}\b)?"
    r"(?= ?(?:[.,;)!\n]|$|people|persons|adults|hungry|generously|as an?\b|for\b|with\b|and\b))"
    rf"|\b(?:makes|yields) (?:about |around )?{NUMBER} (?:generous |large |small |hearty )?servings\b",
    re.I,
)
# "Divide among 4 bowls". Not "pour into 2 cups of milk"
SHARED_OUT = re.compile(
    r"\b(?:divide|split|portion|ladle|spoon|scoop|pour|serve|transfer|place|pile|arrange)\b[^.;\n]{0,70}?"
    rf"\b(?:among|between|onto|into|in|on|over) (?:the )?{NUMBER} (?:\w+ )?(?:serving )?(?:soup bowls|bowls|plates|glasses)\b(?! of)",
    re.I,
)
# What everybody gets one of, and what one of it weighs at least and at most
ONE_EACH = {
    "steak": (110, 500),
    "beef tenderloin": (100, 350),
    "pork chops": (80, 450),
    "halibut": (80, 350),
    "cod": (80, 350),
    "tilapia": (80, 350),
    "tuna steaks": (80, 350),
    "burger buns": (30, 130),
    "hot dog buns": (30, 130),
    "hoagie rolls": (40, 200),
    "kaiser rolls": (40, 130),
}
# Where such a thing is cut up and goes in with the rest
IN_A_POT = re.compile(
    r"soup|stew|chowder|pasta|pie|cakes?\b|risotto|salad|casserole|curry|kebab|taco|slider|strata|pudding|bake\b",
    re.I,
)
READY_IN = re.compile(
    r"\b(?:ready|done|on the table|made|finished|comes? together|whip(?:s|ped)? up) in (?:just |only |about |under |less than )*"
    r"(\d{1,3}) ?(?:min(?:ute)?s?)\b(?! (?:flat|per|a day))",
    re.I,
)


def _number(text):
    """A number in digits or as a word."""
    return NUMBERS.get(text.lower()) or int(text)


def _only(numbers):
    """The number, if all that were found are the same and it can be one of servings."""
    numbers = {number for number in numbers if 2 <= number <= 30}
    return numbers.pop() if len(numbers) == 1 else None


def _each_gets_one(title, lines):
    """(number, food) when the list has one thing for everybody, such as 4 pork chops. Or None."""
    found = []
    for line in lines:
        item, limits = line["item"], ONE_EACH.get(line["item"]["food"])
        if not limits or not line["grams"] or item["unit"] or item["qty_max"]:
            continue
        number = item["qty"] or 0
        if (
            number != int(number)
            or not 2 <= number <= 12
            or not limits[0] <= line["grams"] / number <= limits[1]
        ):
            return None
        found.append((int(number), item["food"]))
    return found[0] if len({number for number, _ in found}) == 1 and not IN_A_POT.search(title) else None


def servings(title, texts, steps, lines=(), makes=""):
    """How many a recipe serves by its own words, as (number, where that is from), or (None, "").

    title: its name
    texts: its description and notes
    steps: its method, [{"text"}]
    lines: its ingredients, from nutrition.lines()
    makes: what the page says that it makes, such as "24 cookies"
    """
    number, _ = servings_of(*read_servings(makes), title) if makes else (None, "")
    if number:
        return number, f"It makes {makes}"
    method = "\n".join(step["text"] for step in steps)
    said = [match for text in (*texts, method) for match in SAYS.finditer(text or "")]
    if number := _only(_number(match[1] or match[3]) for match in said):
        return number, f"Its text says “{said[0][0].strip()}”"
    if said:
        return None, ""  # it says two different numbers
    shared = list(SHARED_OUT.finditer(method))
    # Two bowls are mostly for two colors of batter
    number = _only(_number(match[1]) for match in shared)
    if number and (number > 2 or "bowl" not in shared[0][0].lower()):
        words = re.search(rf"{NUMBER} (?:\w+ )*\w+$", shared[0][0], re.I)
        return number, f"A step shares it out over {words[0]}"
    if not shared and (found := _each_gets_one(title, lines)):
        return found[0], f"It has {found[0]} {found[1]}, one for each"
    return None, ""


def minutes(title, texts):
    """How long a recipe takes by its own words, such as "ready in 30 minutes", as (minutes, where that is from)."""
    found = [match for text in (title, *texts) for match in READY_IN.finditer(text or "")]
    numbers = {int(match[1]) for match in found}
    if len(numbers) == 1 and 5 <= min(numbers) <= 240:
        return numbers.pop(), f"Its text says “{found[0][0]}”"
    return None, ""
