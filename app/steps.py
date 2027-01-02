"""Works out which ingredients each step of a recipe is about, and how much of them.

A step often leaves that to the reader: "Mix the sauce ingredients", "Add the remaining spices", "See notes". explain()
finds what is meant, so that the interface can show it with the amounts right under the step:

    ingredients by name     "Stir in the cilantro and lime juice"
    a group                 "Mix the sauce ingredients": everything under the heading "Sauce"
    a kind                  "Stir in the spices", "Add the vegetables"
    what is left            "Add the remaining ingredients": what no earlier step used

The rules, in short:

    Once       An ingredient stands under a step once, also when the list has four lines with salt. Which of them it is
               follows from the amount in the step, the part of the recipe, and what earlier steps used (_Reader._pick).
    When used  It stands where it goes in, and before that where it is chopped or peeled. A step that only speaks of it later
               ("until the onions are soft", "take out the chicken") doesn't get it again.
    How much   "Heat 1 tablespoon of the oil" shows 1 tbsp and not all of it; "the remaining oil" shows what that leaves. When
               a recipe uses something in several steps without saying how much where, no amount is claimed.
    Not meant  A word can stand for something else: chicken broth, a butter knife, a rice cooker, the cheese sauce, "butter
               the pan", "a pot of salted water".

Only what the recipe itself makes certain is shown. When a step names a group that the ingredients don't have, nothing is
shown with it: a recipe page holds the recipe, not our guesses about it. Such steps are counted, so that AI can be asked to
put headings on the ingredients (see tools.py).
"""

import re
from functools import lru_cache

from .ingredients import NUMBER, UNITS, VOL, WEIGHT, add_amounts, heading_places, normalise_fractions, parse
from .vocab import DESCRIPTORS, HEAD_ENDS, TOO_GENERAL, key, strip_descriptors, tokens

# Last words that say too little on their own: "powder" could be any of three ingredients.
MOST_TEXT = (
    40_000  # characters of a method that are looked at. The longest of over a thousand real ones has 6,000
)
MOST_TIMES = 30  # that one name is looked at in one step
NEAR = 300  # characters before and behind a name that can say how much of it is meant
VAGUE = set(
    "powder sauce seed juice water cheese flake leaf paste extract pepper syrup breast thigh oil".split()
)
# "the <word> ingredients" and "ingredients for the <word>", or a mixture that has to be made first
MIXTURE = (
    r"sauce|dressing|vinaigrette|marinade|glaze|filling|topping|frosting|icing|crust|batter|dough|rub|spice mix(?:ture)?"
    r"|seasoning mix(?:ture)?|spice blend|brine|slaw|salsa|salad|crema|aioli|pesto|syrup|streusel|crumble|crumb topping|gravy"
    r"|dip|mayo|relish|breading|coating|filling|soup|stew|custard|ganache|cream"
)
A_MIXTURE = set(re.findall(r"[a-z]+", MIXTURE)) - {"mix", "ture"}
NAMED = re.compile(
    rf"\b(?:the |all |all the |all of the )?((?:[a-z-]+ ){{0,2}}?(?:{MIXTURE}|[a-z-]+))s? ingredients\b"
    rf"|\bingredients (?:for|of) (?:the |your )?((?:[a-z-]+ ){{0,2}}(?:{MIXTURE}))\b",
    re.I,
)
# "All the ingredients for the ranch", "everything listed under Salad"
FOR_PART = re.compile(
    r"\b(?:(?:ingredients|everything)(?: that is| that are)?(?: listed| needed)? (?:for|under|from)|ingredients of)(?: the| your)? "
    r"[\"'“]?(?!the\b|a\b)([a-z][a-z' /-]{2,40}?)[\"'”]?(?: ingredients| section| list| together)?"
    r"(?=\s*(?:[.,;:()!\"”]|$|\b(?:to|in|into|and|except|until|with|then|a|an|large|on|over)\b))",
    re.I,
)
MAKING = re.compile(r"\b(?:make|making|prepare|preparing|assemble|for) (?:the|your) ([a-z' -]{3,45})", re.I)
# "Make the sauce", "Whisk together the marinade": the same, if the step says nothing about what goes in
MADE = re.compile(
    r"\b(?:(?:make|prepare|assemble|start)(?: up)?(?: with| by making)?|(?:mix|whisk|combine|blend|stir)(?: up| together)) (?:the|your) "
    rf"((?:[a-z-]+ ){{0,2}}?(?:{MIXTURE}))\b(?! (?:over|into|on|with|onto|until|and|in|through))",
    re.I,
)
# Words that aren't about an ingredient here: a baking sheet isn't baking powder, and "cream the butter" has no cream
OTHERWISE = re.compile(
    r"\bbaking (?=(?:sheet|pan|dish|tray|paper|parchment|tin|rack|stone|mat)s?\b)"
    r"|(?:^|(?<=[.:;,]\s)|(?<=\bto\s)|(?<=\band\s))cream(?:ing)? (?=(?:the|together|butter|your|in)\b)"
    r"|\bmeat (?=(?:sauce|mixture|filling)\b)"
    r"|\b(?:while|when|before|until|as) (?:you |you're |you are |I )?(?:(?:begin|start)(?:ning)? to )?(?:make|making|made|prepare|preparing) (?:the|your)\b[^.;,]*"
    r"|\buntil (?:all )?(?:of )?(?:the )?(?:other |dry |wet )?ingredients\b|\bice bath\b|\bwater bath\b",
    re.I,
)
JUICE_OF = re.compile(
    r"^\W*(?:the\s+|fresh(?:ly)?\s+|squeezed\s+|finely\s+|grated\s+|zest\s+and\s+)*juice\b[^,;(]*\bof\b", re.I
)
EVERYTHING = re.compile(
    r"\ball (?:of )?(?:the |your )?(?:other )?ingredients\b|\b(?:add|combine|mix|blend|place|put|toss|whisk|stir) (?:everything|the ingredients|all(?= (?:together|in|into|to)\b|\W*$|[.,]))"
    r"|\beverything (?:in|into|to)\b",
    re.I,
)
# "Add the pecans and mix everything": everything that is in the bowl by now, not all that is on the list
TOGETHER = re.compile(r"\b(?:combine|mix|blend|toss|whisk|stir)\b (?:everything|the ingredients|all)\b", re.I)
REMAINING = re.compile(
    r"\b(?:remaining|rest of the|rest of your|other|leftover) (?:of the )?(ingredients|spices|seasonings|vegetables|veggies)\b",
    re.I,
)
SPICES = re.compile(
    r"\b(?:the|all the|all|your|and) (?:dry |dried |ground )?(spices|seasonings?|herbs)\b", re.I
)
GREENS = re.compile(
    r"\b(?:the|all the|your|all|sliced|chopped|prepared|cut|remaining) (?:other |chopped |sliced |prepared )?(?:vegetables|veggies)\b",
    re.I,
)
# Grown in a garden, but seldom meant by "the vegetables"
NOT_GREENS = {
    "garlic",
    "ginger",
    "lemon",
    "lime",
    "lemon juice",
    "lime juice",
    "orange",
    "orange juice",
    "avocado",
    "lemongrass",
    "tofu",
    "cilantro",
    "parsley",
    "basil",
    "thai basil",
    "mint",
    "dill",
    "chives",
    "thyme",
    "rosemary",
    "sage",
    "oregano",
}
FRUIT = {
    "apple",
    "pear",
    "banana",
    "berries",
    "cherry",
    "grape",
    "peach",
    "mango",
    "pineapple",
    "cranberry",
    "melon",
}
EXCEPT = re.compile(r"\b(?:except|but|apart from|besides|other than)(?: for)?\b([^.;]*)", re.I)
OIL = re.compile(r"\b(?:heat|warm|swirl)\b[^.]{0,40}\boil\b", re.I)
FOR_THE = re.compile(r"^\W*(?:meanwhile,? )?(?:to make|for|make) (?:the|your) ([a-z' -]{3,40}?)\s*[,:]", re.I)
# "To make the garlic butter shrimp with cauliflower rice: Season the shrimp." The first part only names the dish.
TITLE = re.compile(
    r"^\W*(?:(?:meanwhile|first|next|then|finally|step \d+)[,:.]?\s+)?(?:(?:to )?(?:make|prepare|assemble|build|cook)|for) "
    r"(?:the|your|a|an) ([^.:;!?]{3,90}?)\s*(?::|(?<=[a-z]) [-–—](?= ))",
    re.I,
)
# The pepper that goes with salt is the black one, also when there is a bell pepper on the list
SALT_AND_PEPPER = re.compile(
    r"\b(salt\s*(?:,|and|&|\+)\s*(?:and )?(?:freshly |fresh )?(?:ground |cracked )*)(?=pepper\b)", re.I
)
DRY_WET = re.compile(r"\b(dry|wet)(?: and (dry|wet))? ingredients\b", re.I)
NOTES = re.compile(
    r"\b(?:see|check|read|refer to|in)\s+(?:the\s+|my\s+|recipe\s+)*notes?\b(?:\s*#?(\d))?|\(notes?\s*#?(\d)\)|\*see note",
    re.I,
)
SERVING = re.compile(r"\b(?:for|to) (?:serving|serve|garnish)|\bgarnish\b|\btoppings?\b", re.I)


class _Line:
    """One ingredient, with its words ready for comparing."""

    def __init__(self, place, item):
        """place: where it is in the list. item: the ingredient as recipes.full() has it"""
        self.place, self.section = place, item.get("section") or ""
        self.name = tokens(item.get("food") or item.get("name") or "")
        self.tag, self.aisle = key(item.get("tag") or ""), item.get("aisle") or ""
        self.food, self.original = item.get("food") or "", item.get("original") or ""
        self.item = item  # with its amounts
        self.food_key = " ".join(self.name)
        # What the line itself calls it, for a step that does so too: "treacle", where the food is molasses
        words = strip_descriptors(tokens(HEAD_ENDS.split((item.get("rest") or "").lower(), maxsplit=1)[0]))
        self.also = " ".join(words) if 0 < len(words) <= 3 and not set(words) <= TOO_GENERAL | VAGUE else ""
        if self.food and JUICE_OF.match(self.original):
            self.also = f"{self.food_key} juice"
        # "2 tbsp flour, for dusting" is for the table, but "2 cups flour, plus more for dusting" isn't
        self.for_pan = bool(FOR_THE_PAN.search(self.original)) and not re.search(
            r"\b(?:plus|extra|more|and|additional)\b", self.original, re.I
        )

    def amounts(self):
        """How much of it there is, as (amount, unit): in each measure that the line gives."""
        said = [(self.item.get("qty"), self.item.get("unit") or "")]
        said.append((self.item.get("alt_qty"), self.item.get("alt_unit") or ""))
        return [(qty, unit) for qty, unit in said if qty]


# Words for a whole family, and the tags or foods that belong to it. Only used when nothing is called that itself.
FAMILIES = {
    "cheese": {
        "cheddar",
        "mozzarella",
        "parmesan",
        "feta",
        "goat cheese",
        "blue cheese",
        "cheese",
    },
    "herb": {
        "cilantro",
        "parsley",
        "basil",
        "mint",
        "dill",
        "chives",
        "thyme",
        "rosemary",
        "sage",
        "oregano",
        "tarragon",
        "bay leaves",
    },
    "nut": {
        "almond",
        "walnut",
        "pecan",
        "peanut",
        "cashew",
        "pistachio",
        "hazelnut",
        "pine nuts",
        "macadamia nuts",
    },
    "pasta": {"pasta", "noodles"},
    "noodle": {"pasta", "noodles"},
    "stock": {"chicken broth", "beef broth", "vegetable broth", "broth"},
    "broth": {"chicken broth", "beef broth", "vegetable broth", "broth"},
    "meat": {"chicken", "beef", "pork", "turkey", "lamb", "sausage", "veal"},
    "fish": {"white fish", "cod", "salmon", "tuna"},
    "bean": {"black beans", "kidney beans", "white beans", "pinto beans", "beans", "chickpeas"},
    "berry": {"berries", "cranberry"},
    "chocolate": {"chocolate"},
    "tortilla": {"tortilla"},
    "bun": {"bread"},
    "steak": {"beef"},
}

FAMILIES = {word: {key(member) for member in members} for word, members in FAMILIES.items()}


def _words_of_group(section):
    """The words that name a group: "For the Cilantro Lime Sauce:" gives {"cilantro", "lime", "sauce"}."""
    return set(tokens(section)) - {
        "for",
        "the",
        "ingredient",
        "to",
        "make",
        "a",
        "an",
        "of",
        "and",
        "your",
        "homemade",
    }


# Words that can stand before the name of a mixture and aren't part of it
NOT_A_NAME = set(
    "the all of your mix toss add whisk combine stir blend together in with and place put remaining rest following main "
    "other listed above prepare gather measure for".split()
)


# And words that are never in one. What stands before them isn't either: "sauce over these ingredients" names nothing.
NEVER_IN_A_NAME = set(
    "a an these those this that both all any some each your other remaining rest following next last first added simple same "
    "one two three four five six seven eight nine ten then until once after before while when if so to of over onto into in on "
    "with and or through except let have bring recommend slowly gently thoroughly well alternatively together amount minutes "
    "work process divide prep skewer measuring mixing adding combining tucking incorporate few raw fresh main dry wet "
    "individual various additional necessary needed basic".split()
)


def _clean_name(text):
    """The name of a mixture without the words around it: "mix the lime sauce" gives "lime sauce".

    Nothing is left of what isn't a name at all, such as "stir to combine the" in "stir to combine the ingredients".
    """
    words = (text or "").lower().split()
    while words and words[0] in NOT_A_NAME:
        words.pop(0)
    for place in range(len(words) - 1, -1, -1):
        word = words[place]
        is_verb = word not in A_MIXTURE and tokens(word) and tokens(word)[0] in VERBS
        if word in NEVER_IN_A_NAME or word in NOT_A_NAME or is_verb:
            return " ".join(words[place + 1 :])
        if place == len(words) - 1 and re.search(r"(?:ed|ly)$", word):  # "the pan-roasted ingredients"
            return ""
    return " ".join(words)


def _without_title(text, lines):
    """A step without the name of the dish or mixture that it opens with, so that isn't read as what goes in.

    "To make the garlic butter shrimp: season the shrimp" is about shrimp, not about butter. In "Make the rice: cook until
    done" the name is an ingredient, so that stays.
    """
    title = TITLE.match(text)
    if not title:
        return text
    name = " ".join(tokens(title.group(1)))
    last = name.split()[-1] if name else ""
    known = {line.food_key for line in lines} | {line.tag for line in lines} | {line.also for line in lines}
    if name in known:
        return text
    single = not re.search(r"\b(?:with|and|&|in|on|over)\b", title.group(1), re.I)
    kept = last if single and any(line.name and line.name[-1] == last for line in lines) else ""
    return f"{kept}. {text[title.end() :]}"


def _group(name, lines):
    """The places in the group that a step calls by this name, or an empty set."""
    name = re.sub(r"\b(?:method|directions?|instructions?|steps?|preparation)\b", " ", name, flags=re.I)
    wanted = _words_of_group(name)
    if not wanted:
        return set()
    sections = dict.fromkeys(line.section for line in lines if line.section)
    best, score = "", 0
    for section in sections:
        common = len(wanted & _words_of_group(section))
        # The last word is the thing itself: "sauce" fits "Lime sauce", but "lime sauce" doesn't fit "Lime salad".
        if common > score and tokens(name)[-1] in _words_of_group(section):
            best, score = section, common
    return {line.place for line in lines if best and line.section == best}


def _notes_for(found, notes):
    """The part of the notes a step points at: the one with that number, or all of them if they are short."""
    number = next((group for group in found.groups() if group), None)
    paragraphs = [part.strip() for part in re.split(r"\n+", notes) if part.strip()]
    if number:
        numbered = next(
            (part for part in paragraphs if re.match(rf"(?:note\s*)?#?{number}\s*[.):-]", part, re.I)), None
        )
        if numbered:
            return numbered
        if len(paragraphs) >= int(number) > 0:
            return paragraphs[int(number) - 1]
    return "\n".join(paragraphs)


# --- the words of a step -------------------------------------------------------------------------

# With one of these behind it, a word is only part of a name: butter mixture, rice cooker, cheese sauce, egg wash
THINGS = set("""
    mixture sauce frosting buttercream icing glaze cake cupcake cheesecake dough batter filling gravy dressing marinade
    vinaigrette crust topping wash slurry patty ball meatball bowl pot pan knife grater peeler press masher thermometer
    cooker grinder mill spatula paper cloth cutter side salad soup stew curry sandwich burger taco pie muffin bread cookie
    biscuit pancake waffle grease dripping fat liquid brine skin shell bone ice flavor flavour colour color base layer ganache
    pesto salsa puree syrup jam compote crumb crumble streusel rub mousse custard pudding roll wrap bun cup glass plate dish
    package packet label instruction maker machine basket flake style combo blend spread dip skewer kebab bake casserole
    """.split())
# "Eggs, mix well": the same words as something to do
DOING = re.compile(
    r"\s*(?:mix|blend|spread|roll|wrap|rub|bake|glaze|press|skewer|dip|layer|plate|puree|curry)\s+(?:well|until|in|into|it|them|the|on|over|together|and|for|to|with|up|out|again|gently)\b",
    re.I,
)
# What is said about something that happens anyway, not about what to put in
AWAY = re.compile(
    r"\b(?:until|till|when|while|whilst|once|as soon as|before|so that|making sure|make sure|ensure|as (?=the|you|your|it))\b"
    r"[^,.;:()!?]*?(?=[,.;:()!?]|$|\b(?:then|add|adding|stir in|pour in|mix in|whisk in|fold in|toss in)\b)"
    r"|\bif (?:you|your)(?:'d| would)? (?!(?:like|want|wish|prefer|desire)?\s*[,.)])[^.!?]*"
    r"|(?:(?<=[.!?] )|(?<=^))\W*(?:notes?|tips?|alternatively|optional(?:ly)?|leftovers?|store|storage|to (?:store|freeze|reheat))\b[^.!?]*"
    r"|\b(?:except|excluding|apart from|with the exception of)\b[^.;)]*"
    r"|\b(?:without|instead of|rather than|in place of|don'?t (?!forget)|don’t (?!forget)|do not|avoid|never)\b[^,.;:!?]*"
    r"|\b(?:not|no)\s+(?:the\s+)?(?:[a-z-]+\s+){0,2}[a-z-]+"
    r"|\b(?:set|put|leave|keep|save|reserve)\b[^.,;]{0,40}\bfor (?:the|later|your)\b[^,.;]*",
    re.I,
)
PANS = (
    r"(?:(?:bak(?:ing|e)|cake|loaf|muffin|springform|sheet|pie|tart|bundt|roasting|bread|casserole)\s+(?:pans?|tins?|dish(?:es)?|trays?|plates?|"
    r"sheets?|molds?|moulds?|cups?)|ramekins?|surface|counter(?:top)?|work ?bench|board|rolling pin|foil|"
    r"parchment|plastic wrap|grates?|griddle|bakeware)"
)
# "Butter the pan and dust it with flour" takes a little of both, and seldom what is on the list
_GREASE = (
    r"(?:(?:grease|dust|spray|line|coat|brush|rub|sprinkle|smear|greasing|dusting|coating|brushing)"
    r"|(?:butter|oil|flour)(?= (?:and (?:flour|line|oil|butter|sugar) )?(?:an?|the|your|two|one|three|four|each|both|\d+|sides|bottom|inside|baking|"
    r"muffin|cake|loaf|ramekins?|hands)\b))"
)
_AND_ALSO = r"(?:,? (?:then|and)(?: then)? (?:dust|flour|line|coat|spray|sprinkle|butter|grease)[^.;]*)?"
GREASING = re.compile(
    rf"\b{_GREASE}\b[^.;]*?\b{PANS}\b[^.;,]*{_AND_ALSO}"
    rf"|\b(?:grease|spray|greasing|dust|(?:butter|oil|flour)(?= (?:an?|the|your|two|one|three|four|each|both|\d+)\b))\b"
    rf"[^.;]{{0,50}}?\b(?:pans?|tins?|dish(?:es)?|trays?|sheets?|molds?|moulds?|tables?|bowls?|cooker)\b[^.;,]*{_AND_ALSO}"
    r"|\b(?:oil|butter|flour|grease|wet|dust|coat|rub)\w* (?:your )?(?:hands|fingers|fingertips|palms)\b[^.;,]*"
    rf"|\b{PANS}\b[^.;,]{{0,30}}\b(?:with|in)\b[^.;,]*\b(?:oil|butter|flour|spray|cornmeal|semolina|sugar|cocoa)\b",
    re.I,
)
GREASY = re.compile(
    r"\b(?:oil|butter|flour|spray|shortening|lard|ghee|cornmeal|semolina|cocoa|cornstarch|sugar|margarine)\b",
    re.I,
)
FOR_THE_PAN = re.compile(
    rf"\b(?:for|to)\s+(?:the\s+|your\s+|a\s+)?(?:greas|dust|roll|knead|brush|flour|coat(?:ing)? (?:the )?pan|pan\b|tin\b|dish\b|{PANS})",
    re.I,
)
POT_OF_WATER = re.compile(
    r"\b(?:pot|pan|saucepan|bowl|kettle|inch(?:es)?|plenty|full|lots|glass|dish|salted|running|ice|iced|enough|under)\b(?:\s+of)?(?:\s+[a-z-]+){0,3}\s*$",
    re.I,
)
# Getting something ready, or moving it around: afterwards it still has to go in
READYING = set("""
    chop dice slice mince peel rinse drain wash grate zest juice trim cut cube halve quarter shred pat soak thaw measure core seed
    deseed crush julienne prepare prep season marinate score pound flatten remove transfer separate devein stem tear crumble clean
    scrub pit smash gather bring take soften butterfly dry squeeze crack open defrost let rest rough finely thinly
    """.split())
PUTTING = set("""
    add stir mix combine toss pour place put fold whisk sprinkle top layer arrange scatter spread blend drizzle cook saute sear brown
    fry roast grill bake melt heat simmer boil steam nestle lay beat cream knead process pulse rub coat dip dredge dissolve garnish
    sift whip mash swirl incorporate work puree blitz shake grind
    throw tip drop pop stuff fill thread insert include return poach broil caramelize sweat smoke tuck
    """.split())
# What these are done to is there already: "coat the vegetables", "top the salad"
TO_IT = set("coat top cover stuff fill rub brush garnish spread dip dredge layer".split())
HANDLING = set(
    "serve cover check turn flip enjoy store discard keep reheat set cool taste adjust divide portion baste".split()
)
VERBS = READYING | PUTTING | HANDLING
ONTO = re.compile(r"\b(?:over|on|onto|into|to|around|from|under|beside|atop)\b", re.I)
WITH = re.compile(r"\b(?:with|in|into|over|on|onto|to|from|using)\b", re.I)

WORD_NUMBERS = "an?|one|two|three|four|five|six|seven|eight|nine|ten|half an?"
UNIT_WORDS = "|".join(sorted((re.escape(word) for word in UNITS if word != "#"), key=len, reverse=True))
AMOUNT_BEFORE = re.compile(
    rf"(?:^|[\s(])((?:{NUMBER}(?:\s*(?:-|–|—|to|or)\s*{NUMBER})?|(?:{WORD_NUMBERS})\b)(?:\s*-?\s*(?:{UNIT_WORDS})\b\.?)?)(?:\s*\([^)]*\))?\s*$",
    re.I,
)
AMOUNT_BEHIND = re.compile(rf"\s*\(\s*(?:about |approx\.? )?({NUMBER}\s*(?:{UNIT_WORDS}))\s*\)", re.I)
# "1 tsp each salt and pepper"
EACH_OF = re.compile(
    rf"({NUMBER}\s*(?:{UNIT_WORDS}))\.? each(?: of)?(?: the)? ((?:[a-z][a-z '-]*(?:, and |, | and | & ))+[a-z][a-z '-]*)",
    re.I,
)
REST_OF = re.compile(r"\b(?:remaining|rest|remainder|leftover|left-over|other)\s*$", re.I)
SHARES = {
    r"(?:one[- ]|a )?half|1/2": 1 / 2,
    r"(?:one[- ]|a )?third|1/3": 1 / 3,
    r"two[- ]thirds?|2/3": 2 / 3,
    r"(?:one[- ]|a )?(?:quarter|fourth)|1/4": 1 / 4,
    r"three[- ](?:quarters?|fourths?)|3/4": 3 / 4,
}
SHARE_OF = {re.compile(rf"(?:^|\s)(?:{words})\s*$", re.I): share for words, share in SHARES.items()}
# A part of it, without saying how much
PART_OF = re.compile(
    r"\b(?:some|most|part|portion|few|couple|batch(?:es)?|any|each|bit|little|enough)\s*$", re.I
)
# Something on top of what is on the list, or hardly anything
BESIDES = re.compile(
    r"\b(?:more|extra|additional|another|pinch(?:es)?|dash(?:es)?|splash|touch|sprinkling|dusting|dollop|spoonful|squeeze|handful|"
    r"knob|drizzle|sprinkle|drop|layer|slice|piece|wedge|amount|[a-z]+spoons?|[a-z]+spoonfuls?|tbsp|tsp|cups?|bed|sprigs?)\s*$",
    re.I,
)
ALSO_VERBS = re.compile(r"\b(?:drizzle|sprinkle|layer|slice|squeeze|dash|drop|splash)\s*$", re.I)
AS_NEEDED = re.compile(r"\s*(?:,\s*)?(?:as|if) (?:needed|necessary|required|desired)\b", re.I)
SKIPPED = set("the your of this that these those both about all".split())
NOT_COOKING = re.compile(
    r"^\W*(?:how to )?(?:notes?|tips?|storage|stor(?:e|ing)|leftovers?|freez(?:e|ing)|to (?:store|freeze|reheat)|reheat(?:ing)?|make[- ]ahead|nutrition|"
    r"serving suggestions?|variations?|substitut\w+|faqs?|equipment|tools)\b",
    re.I,
)


class _Said:
    """One place where a step names ingredients.

    lines   the lines of the list that the words fit, usually one
    many    whether all of those are meant ("the cheese", with two cheeses on the list), or just one
    amount  what the step says about how much: ("all",), ("is", qty, qty_max, unit), ("share", 0.5), ("rest",), ("part",)
            or ("besides",)
    ready   whether it is only made ready here
    puts    whether the words say that it goes in
    """

    def __init__(self, lines, many=False):
        """lines: the places in the list that are meant. many: whether the words stand for several of them, like "spices" does"""
        self.lines, self.many = lines, many
        self.amount, self.ready, self.puts, self.greasing = ("all",), False, True, False


@lru_cache(maxsize=200)  # the same step is asked about several times in a row
def _away(text):
    """Where a step speaks of what isn't put in now. See AWAY."""
    return tuple(found.span() for found in AWAY.finditer(text))


@lru_cache(maxsize=200)
def _greasing(text):
    """Where a step says to grease something. See GREASING."""
    return tuple(found.span() for found in GREASING.finditer(text))


class _Text:
    """The words of a step, each with its place in the text, so that what stands around them can be looked at."""

    def __init__(self, text):
        """Take a sentence apart into words that can be compared."""
        self.text = text = normalise_fractions(text)
        self.words: list[tuple[str, int, int]] = (
            []
        )  # (simplified word, start, end). "|" is a comma or full stop.
        for found in re.finditer(r"[^\W_]+(?:['’`][^\W_]+)*['’]?|&|[,;:.()!?]", text):
            if found.group() in ",;:.()!?":
                self.words.append(("|", *found.span()))
            else:
                self.words += [(word, *found.span()) for word in tokens(found.group())]
        self.taken = [word == "|" for word, _, _ in self.words]
        self.at: dict[str, list[int]] = {}  # {word: its places in self.words}
        for place, (word, _, _) in enumerate(self.words):
            self.at.setdefault(word, []).append(place)

    def find(self, name):
        """Each place where a name stands that isn't part of a longer one found before, as (first word, last word + 1)."""
        wanted, out = name.split(), []
        for first in self.at.get(wanted[0], ()) if wanted else ():
            last = first + len(wanted)
            if [word for word, _, _ in self.words[first:last]] == wanted and not any(self.taken[first:last]):
                out.append((first, last))
        return out

    def take(self, places):
        """Mark words as found, so that "chicken broth" isn't also read as "chicken"."""
        for first, last in places:
            self.taken[first:last] = [True] * (last - first)

    def said(self, lines, first, last, many=False):
        """What the step says about the ingredients that it names here, as a _Said, or None if they aren't meant."""
        start, end = self.words[first][1], self.words[last - 1][2]
        if any(a <= start < b for a, b in _away(self.text)):
            return None
        if self._is_part_of_a_name(lines, first, last):
            return None
        out = _Said(lines, many)
        out.amount = self._how_much(lines, start, end, last)
        if out.amount == ("besides",):
            return None
        is_water = all(line.food == "water" for line in lines)
        if is_water and out.amount[0] != "is" and POT_OF_WATER.search(self.text[max(0, start - 60) : start]):
            return None
        out.greasing = all(GREASY.search(line.food or line.food_key) for line in lines) and any(
            a <= start < b for a, b in _greasing(self.text)
        )
        self._doing(out, first, start, end)
        return out

    def _is_part_of_a_name(self, lines, first, last):
        """Whether the words only belong to the name of something else, such as "the butter mixture"."""
        if last >= len(self.words) or self.words[last][0] not in THINGS:
            return False
        between = self.text[self.words[last - 1][2] : self.words[last][1]]
        if between.strip(" -") or DOING.match(self.text, self.words[last - 1][2]):
            return False
        whole = " ".join(word for word, _, _ in self.words[first : last + 1])
        return not any(f" {whole} " in f" {key(line.original)} " for line in lines)

    def _how_much(self, lines, start, end, last):
        """What stands before the name, without the words that only describe it: "1 tbsp" of "1 tbsp of the olive oil"."""
        known = {word for line in lines for word in tokens(line.original)}
        behind = self.text[end : end + NEAR]
        if AS_NEEDED.match(behind):
            return ("besides",)
        if re.match(
            r"[^.;,]{0,15}\bat a time\b", behind, re.I
        ):  # "add the sugar, 1 cup at a time" is all of it
            return ("all",)
        found = AMOUNT_BEHIND.match(behind)
        if found:
            read = parse(f"{found.group(1)} x")
            return ("is", read["qty"], read["qty_max"], read["unit"])
        before, of = re.split(r"[.;:!?](?!\d)", self.text[max(0, start - NEAR) : start])[-1].rstrip(), ""
        while True:
            word = re.search(r"(?:^|\s)([^\W\d_]+(?:['’-][^\W\d_]+)*),?$", before)
            if not word:
                break
            plain = word.group(1).lower()
            parts = tokens(plain)
            if plain in UNITS or any(part in UNITS for part in parts):
                break
            if plain not in SKIPPED and not all(part in DESCRIPTORS or part in known for part in parts):
                break
            if PART_OF.search(plain) or BESIDES.search(plain) or REST_OF.search(plain) or plain in ("half",):
                break
            if word.group().endswith(",") and plain not in DESCRIPTORS:
                break
            of = of or (plain if plain in ("of", "the") else "")
            before = before[: word.start()].rstrip()
        for pattern, share in SHARE_OF.items():
            found = pattern.search(before)
            if found and (of or not re.search(r"\d\s*$", found.group())):
                return ("part",) if REST_OF.search(before) else ("share", share)
        if re.search(r"\bor (?:two|so|more)\s*$", before, re.I):  # "a pinch or two of salt"
            return ("besides",)
        found = AMOUNT_BEFORE.search(before)
        if found and found.group(1).lower().strip() in (
            "a",
            "an",
        ):  # "a chicken breast": one of them, or the kind
            found = None
        if found:
            read = parse(f"{found.group(1)} x")
            unit = read["unit"]
            if not unit and last < len(self.words):  # "3 garlic cloves"
                unit = UNITS.get(self.words[last][0], "")
            counted = any(line.item.get("unit") in ("", None) for line in lines) or unit
            if read["qty"] and counted and unit != "inch":
                return ("is", read["qty"], read["qty_max"], unit)
            return ("all",)
        if REST_OF.search(before):
            return ("rest",)
        besides = BESIDES.search(before)
        if besides and (of == "of" or not ALSO_VERBS.search(besides.group())):
            unit = UNITS.get(besides.group().strip().lower())  # "a pinch of salt" can be what is on the list
            return ("all",) if unit and any(line.item.get("unit") == unit for line in lines) else ("besides",)
        return ("part",) if PART_OF.search(before) else ("all",)

    def _doing(self, out, first, start, end):
        """Find out what is done with it: the last verb before it in the same sentence."""
        place = first - 1
        while place >= 0 and self.words[place][0] not in VERBS:
            if self.words[place][0] == "|" and self.text[self.words[place][1]] in ".;!?":
                place = -1
                break
            place -= 1
        if place < 0:
            return
        verb = self.words[place][0]
        between = self.text[self.words[place][2] : start]
        after = re.split(r"[.;!?](?!\d)", self.text[end : end + NEAR])[0]
        then = re.search(rf"\b(?:and|then)\s+(?:then\s+)?(?:{'|'.join(PUTTING)})\b", after, re.I)
        out.ready = verb in READYING and not WITH.search(between) and not then
        out.puts = verb in PUTTING - TO_IT and not ONTO.search(between) or bool(verb in READYING and then)


def _names(lines):
    """{name: lines} for the full names, and what else a step can call them."""
    by_name: dict[str, list[_Line]] = {}
    for line in lines:
        if line.name:
            by_name.setdefault(" ".join(line.name), []).append(line)
    foods = list(by_name.items())
    tags = {line.tag for line in lines}
    for line in lines:  # "tomatoes" goes for every kind of tomato, so it isn't the name of one
        if line.name and line.also not in ("", *tags) and line not in by_name.get(line.also, ()):
            by_name.setdefault(line.also, []).append(line)
    peppers = {line.food_key for line in lines if line.name and line.name[-1] == "pepper"}
    if peppers == {"black pepper"}:
        by_name.setdefault("pepper", by_name["black pepper"])
    return by_name, foods


def _find(text, lines):
    """Everything that a step names, as a list of _Said.

    Full names are looked for first, longest first, and each is taken out once found. That way "chicken broth" isn't
    also read as "chicken". What is left is checked for the general name ("chicken" for chicken thighs), for the last word
    ("oil" for olive oil) if only one ingredient ends that way, and for words that go for a whole family ("the cheese").
    """
    text = _Text(text)
    by_name, foods = _names(lines)
    out, found = [], set()

    def note(same, name, many=False):
        """Keep each place where a name of these lines stands."""
        places = text.find(name)
        text.take(places)
        said = [text.said(same, first, last, many) for first, last in places[:MOST_TIMES]]
        out.extend(filter(None, said))
        if places:
            found.update(line.place for line in same)

    for name in sorted(by_name, key=lambda name: -name.count(" ")):
        note(by_name[name], name)
    last_words = [name.split()[-1] for name, _ in foods]
    general: dict[str, list[_Line]] = {}
    for name, same in foods:
        last = name.split()[-1]
        # "Oil" may be any of them, unless there is just one
        clear = last_words.count(last) == 1 and len(last) > 2 and (last not in VAGUE or last == "oil")
        if not any(line.place in found for line in same):
            for word in {same[0].tag, last if clear else ""} - {""}:
                general.setdefault(word, []).extend(same)
    for word in sorted(general, key=lambda word: -word.count(" ")):
        note(general[word], word, len({line.food_key for line in general[word]}) > 1)
    for word, members in FAMILIES.items():
        family = [line for line in lines if line.tag in members or line.food_key in members]
        if family and not any(line.place in found for line in family):
            shown = [line for line in family if not SERVING.search(line.original)] or family
            note(shown, word, len({line.food_key for line in shown}) > 1)
    for (
        name,
        same,
    ) in foods:  # "vanilla", if no other ingredient has that word. But "vegetables" never means the oil.
        first, last = name.split() if name.count(" ") == 1 else ("", "")
        if last in VAGUE - {"oil"} and not any(line.place in found for line in same):
            if len({other.food_key for other in lines if first in other.name}) == 1:
                note(same, first)
    return out


# --- which one, and how much ---------------------------------------------------------------------


def _compare(qty, unit, line):
    """An amount as a share of what a line has, or None when the two can't be compared."""
    for total, measure in line.amounts():
        if unit == measure:
            return qty / total
        for sizes in (VOL, WEIGHT):
            if unit in sizes and measure in sizes:
                return qty * sizes[unit] / (total * sizes[measure])
    return None


def _is_all(one, line):
    """Whether a step says the same amount as the line itself."""
    share = _compare(one.amount[1], one.amount[3], line) if one.amount[0] == "is" else None
    return share is not None and abs(share - 1) < 0.03


class _Reader:
    """Goes through the steps of a recipe in order and keeps track of what has gone in."""

    def __init__(self, lines, split=()):
        """split: the places of ingredients that the list itself divides up"""
        self.lines = lines
        self.state = dict.fromkeys(range(len(lines)), 0)  # 0: not seen yet, 1: made ready, 2: it is in
        self.left = dict.fromkeys(range(len(lines)), 1.0)  # what is left, as a share. None: nobody can tell.
        self.split = set(
            split
        )  # places of what several steps share. Without an amount in the step, none is claimed.
        self.found_split: set[int] = set()
        self.group = None  # the part of the list that the last step was about
        self.now: dict[int, list] = {}  # for the step that is being read: {place: shares or amounts}

    def open(self, place):
        """Whether there is still something of it to go in."""
        return self.state[place] < 2

    def step(self, said, here):
        """The ingredients that a step names. here: the places in the part of the list that the step belongs to."""
        self.now = {}
        sure = [one.lines[0] for one in said if len(one.lines) == 1]
        groups = [line.section for line in sure if self.open(line.place)] or [line.section for line in sure]
        for one in said:
            if one.many:
                self._many(one, here, groups)
                continue
            line = self._pick(one, here, groups)
            if line:
                self._use(line, one)
        self.finish(set(self.now))
        return self.now

    def finish(self, places):
        """Close a step."""
        if places:
            sections = [self.lines[place].section for place in sorted(places)]
            self.group = max(sections, key=sections.count)

    def _many(self, one, here, groups):
        """ "The cheese" for both cheeses: those that haven't gone in yet."""
        lines = [line for line in one.lines if self.open(line.place) and not line.for_pan]
        inside = [line for line in lines if line.place in here]
        nearby = [line for line in lines if line.section in groups or line.section == self.group]
        lines = inside or nearby or lines
        if one.amount[0] == "all" or len(lines) == 1:
            for line in lines:
                self._use(line, one)
        elif one.amount[0] != "rest":
            self.found_split |= {line.place for line in lines}

    def _pick(self, one, here, groups):
        """The line that is meant, of those that fit the words. None if the recipe doesn't make that clear."""
        lines = one.lines
        if (
            one.greasing
        ):  # "Butter the pan": only what is on the list for that, or as much as the step itself says
            special = [line for line in lines if line.for_pan or line.food.endswith("spray")]
            if not special and one.amount[0] != "is":
                return None
            lines = special or lines
        else:
            lines = [line for line in lines if not line.for_pan] or lines
        if len(lines) == 1:
            return lines[0]
        again = [line for line in lines if line.place in self.now]
        if again and (one.amount[0] == "all" or _is_all(one, again[0])):  # said twice in one step
            return again[0]
        if one.amount[0] == "is":
            exact = [line for line in lines if self.open(line.place) and _is_all(one, line)]
            if exact:
                return next((line for line in exact if line.place in here), exact[0])
        inside = [line for line in lines if line.place in here]
        if not inside and len({line.section for line in lines}) > 1:
            counts = [groups.count(line.section) for line in lines]
            if max(counts):
                inside = [line for line in lines if groups.count(line.section) == max(counts)]
            else:
                inside = [line for line in lines if line.section == self.group]
            if not inside:
                unused = [line for line in lines if self.open(line.place)]
                return unused[0] if len(unused) == 1 else None
        lines = inside or lines
        unused = [line for line in lines if self.open(line.place)]
        if unused:
            return unused[0]
        return lines[-1] if one.amount[0] in ("is", "rest", "share") else None

    def _use(self, line, one):
        """Note that a line is used here, with how much the step says."""
        place, how = line.place, one.amount
        share = None
        if how[0] == "is":
            share = _compare(how[1], how[3], line)
            if share is not None and share > 1.03:  # more than there is: then it isn't about this line
                return
            if share is not None and share > 0.97:
                how = ("all",)
            elif line.amounts():
                self.found_split.add(place)
        elif how[0] == "share":
            share = how[1]
            self.found_split.add(place)
        elif how[0] in ("rest", "part"):
            self.found_split.add(place)
        if how[0] == "all":
            again = place in self.now and self.now[place] != ["ready"]
            if not again and self._may_show(place, one):
                self.now[place] = ["ready"] if one.ready else ["?"] if place in self.split else [1.0]
                self.state[place] = max(self.state[place], 1 if one.ready else 2)
            return
        left = self.left[place]
        if how[0] == "rest":
            known = left is not None and 0.02 < left < 0.98
            amount, self.left[place] = left if known else "?", 0.0 if known else None
        elif how[0] == "part":
            amount, self.left[place] = "?", None
        elif how[0] == "share":
            amount, self.left[place] = share, None if left is None else left - share
        else:
            amount = (how[1], how[2], how[3], share)
            self.left[place] = None if left is None or share is None else left - share
        self.state[place] = 2
        self.now.setdefault(place, []).append(amount)

    def _may_show(self, place, one):
        """An ingredient stands where it is made ready and where it goes in, and not again after that."""
        if self.state[place] == 0:
            return True
        return self.state[place] == 1 and not one.ready and one.puts

    def add(self, places, ready=False):
        """Use lines that a step means without naming them, such as "the sauce ingredients". Returns those that still go in.

        ready: whether they are only made ready: "chop the vegetables"
        """
        new = {place for place in places if self.state[place] < (1 if ready else 2) and place not in self.now}
        for place in new:
            self.now[place] = ["ready"] if ready else ["?"] if place in self.split else [1.0]
            self.state[place] = 1 if ready else 2
        return new


def _amount_here(line, parts):
    """How much of a line a step uses, from what _Reader noted: None for all of it, {} when that can't be told."""
    if parts in (["ready"], [1.0]):
        return None
    # "Half of the remaining butter", after a step that didn't say how much it took
    if "?" in parts:
        return {}
    qty, _ = line.amounts()[0] if line.amounts() else (None, "")
    amounts: list[dict] = []
    total, upper = 0.0, None
    for part in parts:
        if part == "ready":
            continue
        if isinstance(part, tuple):
            add_amounts(amounts, part[0], part[2])
            upper = part[1] if len(parts) == 1 else None
            total = None if total is None or part[3] is None else total + part[3]
        elif qty:
            measure = line.amounts()[0][1]
            add_amounts(amounts, qty * part, measure)
            total = None if total is None else total + part
        else:
            return {}
    # Thirds don't quite add up to one
    if total is not None and 0.98 < total < 1.02:
        return None
    if len(amounts) != 1:
        return {}
    return {
        "qty": round(amounts[0]["qty"], 4),
        "qty_max": upper,
        "unit": amounts[0]["unit"],
        "share": total and round(total, 4),
    }


def _once(now, lines, named):
    """Leave one row per food, and say how much of each. Returns (places, {place: amount}).

    named: the places that the words of the step name. Without an amount there is nothing to add to those.
    """
    own = {}
    for place, parts in now.items():
        amount = _amount_here(lines[place], parts)
        if amount is not None:
            own[place] = amount
    # The list may have a food in several lines: butter for the pan, and butter for the dough
    by_food: dict[str, list[int]] = {}
    for place in sorted(now):
        by_food.setdefault(lines[place].food_key or str(place), []).append(place)
    out = []
    for same in by_food.values():
        with_amount = [place for place in same if own.get(place, {"qty": 1}) and lines[place].amounts()]
        if len(with_amount) > 1:
            amounts: list[dict] = []
            for place in with_amount:
                item = own.get(place) or lines[place].item
                add_amounts(amounts, item["qty"], item["unit"])
            # "1 to 2 tbsp" and "1 cup" can't be added up to something that is easy to read
            ranges = any((own.get(place) or lines[place].item).get("qty_max") for place in with_amount)
            if (
                len(amounts) == 1
                and not ranges
                and all((own.get(p) or lines[p].item)["qty"] for p in with_amount)
            ):
                merged = {"qty": round(amounts[0]["qty"], 4), "qty_max": None, "unit": amounts[0]["unit"]}
                own[with_amount[0]] = {**merged, "share": None}
                with_amount = with_amount[:1]
        out += with_amount or same[:1]
    for place in out:
        # Salt without an amount. Whether the step names it decides how it is shown.
        if place not in own and not lines[place].amounts():
            own[place] = {}
        if own.get(place) == {}:
            own[place] = {"said": place in named}
    return sorted(out), {place: own[place] for place in sorted(out) if place in own}


def _lines(steps, ingredients):
    """The ingredients as _Line. One that is a heading ("Beef", above "2 lb beef") has None for a section and no name."""
    lines = [_Line(place, item) for place, item in enumerate(ingredients)]
    rows = [{"section": line.section, "text": line.original} for line in lines]
    headings, section = heading_places(rows, {step.get("section") or "" for step in steps}), ""
    for line in lines:
        if line.place in headings:
            section, line.section = line.original, None
            line.name, line.tag, line.also, line.food, line.food_key, line.aisle = [], "", "", "", "", ""
        elif section and not line.section:
            line.section = section
    return lines


def _tidy(text):
    """The text of a step without what misleads, and with "1 tsp each salt and pepper" written out."""
    text = SALT_AND_PEPPER.sub(r"\1black ", OTHERWISE.sub(" ", text))
    if " each " not in text:
        return text
    one_by_one = lambda found: re.sub(
        r"((?:, and |, | and | & ))", rf"\g<1>{found.group(1)} ", f"{found.group(1)} {found.group(2)}"
    )
    return EACH_OF.sub(one_by_one, normalise_fractions(text))


def explain(steps, ingredients, notes="", title=""):
    """What each step is about.

    steps:       [{"section", "text"}]
    ingredients: lines in the shape of recipes.full(), or from parse_block()
    notes:       the recipe's notes, for steps that say "see notes"
    title:       its name. "The salad ingredients" of a salad aren't a mixture that somebody has to guess at.

    Returns for each step:
        uses     places in the list of ingredients, in order. No food is in it twice.
        own      {place: ...} for those of which the step doesn't take the amount in the list. Either {"qty", "qty_max", "unit",
                 "share"}, where "share" is the part of the whole line or None, or {"said"} when there is no amount to show; "said"
                 is whether the step names the food itself, so that there is nothing to add
        unclear  the name of a mixture of which the ingredients aren't known ("sauce"), or ""
        notes    the notes the step points at, "" when it doesn't, None when the recipe doesn't have them
    """
    lines = _lines(steps, ingredients)
    texts, room = [], MOST_TEXT
    for step in steps:
        texts.append(_tidy(step["text"][: max(0, room)]))
        room -= len(step["text"])
    said = [_find(_without_title(text, lines), lines) for text in texts]
    # Read once to see what is used in several steps, and then again knowing that
    first = _Reader(lines)
    dish = set(tokens(re.split(r"\b(?:with|and|in|on)\b|[,(|]", title)[0]))
    _read(first, steps, texts, said, lines, notes, dish)
    return _read(_Reader(lines, first.found_split), steps, texts, said, lines, notes, dish)


def _read(reader, steps, texts, all_said, lines, notes, dish):
    """The work of explain(), with a new _Reader. texts, all_said: the words of each step, and what _find() found in them."""
    everything = {line.place for line in lines if line.section is not None}
    serving = {line.place for line in lines if SERVING.search(f"{line.original} {line.section}")}
    parts = {line.section for line in lines if line.place not in serving} - {None}
    # "All ingredients" of a recipe in several parts are those of one part, and which one has to be clear
    in_parts = len(parts) > 1 or len({step.get("section") or "" for step in steps}) > 1
    before: set[int] = set()  # what the last step that names any ingredients uses
    out = []
    later = _named_later(all_said)
    for number, (step, text, said) in enumerate(zip(steps, texts, all_said, strict=True)):
        pointer, notes_said = NOTES.search(text), ""
        if pointer:
            notes_said = _notes_for(pointer, notes) if notes.strip() else None
        if NOT_COOKING.match(step.get("section") or "") or NOT_COOKING.match(text):
            out.append({"uses": [], "own": {}, "unclear": "", "notes": notes_said})
            continue
        here = _group(step.get("section") or "", lines) if step.get("section") else set()
        opening = FOR_THE.match(text)  # "For the frosting, beat the butter": it is about that group
        if not here and opening:
            here = _group(opening.group(1), lines)
        if here:
            _in_group(said, lines, here)
        seen = set(reader.state) - {
            place for place in reader.state if reader.open(place)
        }  # what earlier steps used
        reader.step(said, here)
        named, unclear = set(reader.now), ""
        mentioned = {line.food_key for one in said for line in one.lines}

        dry_wet = DRY_WET.search(text)
        group_named = FOR_PART.search(text) or NAMED.search(text)
        name = _clean_name(group_named.group(group_named.lastindex)) if group_named else ""
        if not name and len(mentioned) < 2:
            made = MADE.search(text)
            name = _clean_name(made.group(1)) if made else ""
            if name and _is_an_ingredient(name, lines):
                name = ""
        rest = REMAINING.search(text)
        rest = rest if rest and _meant(REMAINING, text) else None
        ready = bool(GATHERED.search(text))
        made = here or _group_made(text, lines)
        without = EXCEPT.search(text)
        left_out = (
            {line.place for one in _find(without.group(1), lines) for line in one.lines} if without else set()
        )

        if rest and rest.group(1).lower() == "ingredients":
            # The rest of the meat's marinade, not also the rice that comes later
            sections = {lines[place].section for place in named or before}
            nearby = {line.place for line in lines if line.section in sections}
            left = {
                place for place in made or nearby or (set() if in_parts else everything) if reader.open(place)
            }
            left = (left - serving or left) - left_out
            if _is_certain(left, later[number]):
                reader.add(left, ready)
        elif dry_wet:
            for kind in filter(None, dry_wet.groups()):
                reader.add(_group(kind, lines))
        elif _means_everything(text, said, len(seen), len(lines)) and not name:
            all_of = made or everything
            if not made and len(parts) > 1:  # only what belongs to the part that the steps have come to
                all_of = {line.place for line in lines if line.section == reader.group}
            elif not made and in_parts:
                all_of = set()
            all_of = (all_of - serving or all_of) - left_out
            # "Make the pico: mix all ingredients", for a dish with pico, when the list doesn't say what is for the pico
            a_part = not made and seen and (MADE.search(text) or FOR_THE.match(text))
            if not a_part and _is_certain(all_of, later[number]):
                reader.add(all_of)
        elif name:
            group = _group(name, lines)
            if group:  # and not the cilantro of another group as well, for "the cilantro sauce"
                names = {lines[place].food_key for place in group}
                for place in [
                    p for p in reader.now if p not in group and lines[p].food_key in names and p not in seen
                ]:
                    del reader.now[place]
                    reader.state[place] = 0
                reader.add(group)
            elif group_named or re.search(rf"\b(?:{MIXTURE})\b", name):
                if here:  # "Make the glaze" in the part of the method called "Glaze"
                    reader.add(here)
                # Not when the step goes on to name them, or when it is the dish itself
                elif group_named and len(mentioned) < 3 and not _is_dish(name, dish):
                    unclear = name
        greens = _greens(lines)
        doing = _meant(GREENS, text)
        if doing and not greens & {line.place for one in said for line in one.lines}:
            still = {place for place in greens if reader.open(place) and lines[place].amounts()}
            reader.add(still & here or still, ready=doing == "ready")
        if _meant(OIL, text) and not any(line.food.endswith("oil") for one in said for line in one.lines):
            oils = {line.place for line in lines if line.food.endswith("oil") and line.food != "sesame oil"}
            oils = {place for place in oils if reader.open(place) and not lines[place].for_pan}
            oils = oils & here or oils
            if len(oils) == 1:
                named |= reader.add(oils)
        doing = _meant(SPICES, text) or (rest and rest.group(1).lower() in ("spices", "seasonings"))
        if doing:
            spices = {line.place for line in lines if line.aisle == "Spices & seasonings" and line.amounts()}
            nearby = {
                place
                for place in spices
                if lines[place].section in {lines[p].section for p in named or before}
            }
            reader.add(spices & here or nearby or (set() if in_parts else spices), ready=doing == "ready")

        reader.finish(set(reader.now))
        before = set(reader.now) or before
        uses, own = _once(reader.now, lines, named)
        out.append({"uses": uses, "own": own, "unclear": unclear, "notes": notes_said})
    return out


def _group_made(text, lines):
    """The places in the group of what a step says it makes: "Prepare the spicy ranch" with a group "Ranch sauce"."""
    for found in MAKING.finditer(text):
        words = found.group(1).split()
        for count in range(min(4, len(words)), 0, -1):
            group = _group(" ".join(words[:count]), lines)
            if group:
                return group
    return set()


GATHERED = re.compile(
    r"\b(?:gather|prepare|prep|measure|weigh|assemble|get|have|lay|collect|chop|read)\b[^.;]{0,30}\bingredients\b",
    re.I,
)


def _named_later(all_said):
    """For each step the places that a later step names as something to put in."""
    out: list[set[int]] = []
    after: set[int] = set()
    for said in reversed(all_said):
        out.append(set(after))
        after |= {
            one.lines[0].place for one in said if one.puts and one.amount == ("all",) and len(one.lines) == 1
        }
    return out[::-1]


def _is_certain(places, later):
    """Whether "all the ingredients" can be the ones on the list. Not when the next steps go on to add them one by one."""
    return len(places & later) <= 0.25 * len(places) or len(places & later) < 2


def _meant(pattern, text):
    """Whether a kind of ingredient goes in, and isn't only spoken of: "until the vegetables are soft", "pour over the vegetables".

    Returns "in", or "ready" for "chop the vegetables", or "".
    """
    for found in pattern.finditer(text):
        before = re.split(r"[.;!?]", text[max(0, found.end() - NEAR) : found.end()])[-1]
        verbs = [word for word in re.finditer(r"[^\W\d_]+", before) if set(tokens(word.group())) & VERBS]
        if not verbs or any(a <= found.start() < b for a, b in _away(text)):
            continue
        verb = tokens(verbs[-1].group())[0]
        if ONTO.search(before, verbs[-1].end()) or verb in TO_IT:
            continue
        if verb in PUTTING:
            return "in"
        if verb in READYING:
            return "ready"
    return ""


def _in_group(said, lines, here):
    """For a step about one group: "the sugar" is that group's powdered sugar, not the sugar of the cake."""
    for one in said:
        if one.many or any(line.place in here for line in one.lines):
            continue
        last = one.lines[0].name[-1] if one.lines[0].name else ""
        inside = [line for line in lines if line.place in here and line.name and line.name[-1] == last]
        if len(inside) == 1 and len(one.lines[0].name) == 1:
            one.lines = inside


def _means_everything(text, said, used, count):
    """Whether a step uses all the ingredients: "add all the ingredients to a blender".

    used, count: how many of the ingredients earlier steps used, and how many there are
    """
    found = EVERYTHING.search(text)
    if not found or GATHERED.search(text):  # "prepare all the ingredients" only says to start
        return False
    if "ingredients" in found.group().lower() and not TOGETHER.match(found.group()):
        return True
    # "Toss everything together" at the end is about what is in the pan already. So it is after "add the pecans and".
    return used * 2 < count and not said


def _is_dish(name, dish):
    """Whether the name of a mixture is the dish itself: "the cake ingredients" of cupcakes. dish: the words of its title"""
    return all(any(word.endswith(part) for word in dish) for part in tokens(name))


def _greens(lines):
    """The places of what is meant by "the vegetables"."""
    return {
        line.place
        for line in lines
        if line.aisle in ("Produce", "Frozen")
        and line.food not in NOT_GREENS
        and line.tag not in FRUIT
        and not SERVING.search(f"{line.original} {line.section}")
    }


def _is_an_ingredient(name, lines):
    """Whether a mixture is simply bought: "stir the salsa" when salsa is on the list."""
    last = tokens(name)[-1]
    return any(line.name and line.name[-1] == last for line in lines)


def count_unclear(explained):
    """How many steps leave the reader guessing: an unknown mixture, or notes that aren't there."""
    return sum(1 for step in explained if step["unclear"] or step["notes"] is None)
