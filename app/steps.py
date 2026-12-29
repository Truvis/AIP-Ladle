"""Works out which ingredients each step of a recipe is about.

A step often leaves that to the reader: "Mix the sauce ingredients", "Add the remaining spices", "See notes". explain()
finds what is meant, so that the interface can show it with the amounts right under the step:

    ingredients by name     "Stir in the cilantro and lime juice"
    a group                 "Mix the sauce ingredients": everything under the heading "Sauce"
    a kind                  "Stir in the spices", "Add the vegetables"
    what is left            "Add the remaining ingredients": what no earlier step used

Only what the recipe itself makes certain is shown. When a step names a group that the ingredients don't have, nothing is
shown with it: a recipe page holds the recipe, not our guesses about it. Such steps are counted, so that AI can be asked to
put headings on the ingredients (see tools.py).
"""

import re

from .vocab import HEAD_ENDS, TOO_GENERAL, key, strip_descriptors, tokens

# Last words that say too little on their own: "powder" could be any of three ingredients.
VAGUE = set(
    "powder sauce seed juice water cheese flake leaf paste extract pepper syrup breast thigh oil".split()
)
# "the <word> ingredients" and "ingredients for the <word>", or a mixture that has to be made first
MIXTURE = (
    r"sauce|dressing|vinaigrette|marinade|glaze|filling|topping|frosting|icing|crust|batter|dough|rub|spice mix(?:ture)?"
    r"|seasoning mix(?:ture)?|spice blend|brine|slaw|salsa|salad|crema|aioli|pesto|syrup|streusel|crumble|crumb topping|gravy"
    r"|dip|mayo|relish|breading|coating|filling|soup|stew|custard|ganache|cream"
)
NAMED = re.compile(
    rf"\b(?:the |all |all the |all of the )?((?:[a-z-]+ ){{0,2}}?(?:{MIXTURE}|[a-z-]+))s? ingredients\b"
    rf"|\bingredients (?:for|of) (?:the |your )?((?:[a-z-]+ ){{0,2}}(?:{MIXTURE}))\b",
    re.I,
)
# "Make the sauce", "Whisk together the marinade": the same, if the step says nothing about what goes in
MADE = re.compile(
    r"\b(?:make|prepare|mix|whisk|combine|blend|stir|assemble|start|toss|pulse)(?: up| together)?(?: with| by making)? (?:the|your) "
    rf"((?:[a-z-]+ ){{0,2}}?(?:{MIXTURE}))\b(?! (?:over|into|on|with|onto|until|and|in|through))",
    re.I,
)
# Words that aren't about an ingredient here: a baking sheet isn't baking powder, and "cream the butter" has no cream
OTHERWISE = re.compile(
    r"\bbaking (?=(?:sheet|pan|dish|tray|paper|parchment|tin|rack|stone|mat)s?\b)"
    r"|(?:^|(?<=[.:;,]\s)|(?<=\bto\s)|(?<=\band\s))cream(?:ing)? (?=(?:the|together|butter|your|in)\b)"
    r"|\bmeat (?=(?:sauce|mixture|filling)\b)"
    r"|\b(?:while|when|before|until|as) (?:you |you're |you are |I )?(?:make|making|made|prepare|preparing) (?:the|your)\b[^.;,]*"
    r"|\buntil (?:all )?(?:of )?(?:the )?(?:other |dry |wet )?ingredients\b|\bice bath\b|\bwater bath\b",
    re.I,
)
JUICE_OF = re.compile(
    r"^\W*(?:the\s+|fresh(?:ly)?\s+|squeezed\s+|finely\s+|grated\s+|zest\s+and\s+)*juice\b[^,;(]*\bof\b", re.I
)
EVERYTHING = re.compile(
    r"\ball (?:of )?(?:the |your )?(?:other )?ingredients\b|\b(?:add|combine|mix|blend|place|put|toss|whisk|stir) (?:everything|the ingredients|all)\b"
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
        self.place, self.section = place, item.get("section") or ""
        self.name = tokens(item.get("food") or item.get("name") or "")
        self.tag, self.aisle = key(item.get("tag") or ""), item.get("aisle") or ""
        self.food, self.original = item.get("food") or "", item.get("original") or ""
        self.food_key = " ".join(self.name)
        # What the line itself calls it, for a step that does so too: "treacle", where the food is molasses
        words = strip_descriptors(tokens(HEAD_ENDS.split((item.get("rest") or "").lower(), maxsplit=1)[0]))
        self.also = " ".join(words) if 0 < len(words) <= 3 and not set(words) <= TOO_GENERAL | VAGUE else ""
        if self.food and JUICE_OF.match(self.original):
            self.also = f"{self.food_key} juice"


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


def _by_family(text, lines, found, here, used):
    """Places meant by a word such as "the cheese" when the list says mozzarella, or "vanilla" for vanilla extract.

    found:      places that were already found by name
    here, used: see _by_name()
    """
    words, out = set(tokens(text)), set()
    names = {line.place: set(line.name) for line in lines}
    serving = {line.place for line in lines if SERVING.search(line.original)}
    for word, members in FAMILIES.items():
        if word in words and not any(word in names[place] for place in found):
            family = {line.place for line in lines if line.tag in members or line.food_key in members}
            if not family & found:
                out |= (family - serving) or family
    already = {tuple(line.name) for line in lines if line.place in found}
    groups = [line.section for line in lines if line.place in found]
    for (
        line
    ) in lines:  # "vanilla", if no other ingredient has that word. But "vegetables" never means the oil.
        first, last = line.name if len(line.name) == 2 else ("", "")
        if first in words and last in VAGUE - {"oil"} and tuple(line.name) not in already:
            if len({tuple(other.name) for other in lines if first in other.name}) == 1:
                same = [other for other in lines if other.name == line.name]
                out |= _which(same, here, used, groups) if len(same) > 1 else {line.place}
    return out


def _in_group(text, lines, here, uses):
    """For a step about one group: "the sugar" is that group's powdered sugar, not the sugar of the cake."""
    words, uses = set(tokens(text)), set(uses)
    for word in words:
        inside = [line.place for line in lines if line.place in here and line.name and line.name[-1] == word]
        outside = {
            line.place for line in lines if line.place not in here and line.name and line.name[-1] == word
        }
        if len(inside) == 1 and outside & uses:
            uses = (uses - outside) | set(inside)
    return uses


def _by_name(text, lines, here, used):
    """The places of the ingredients that a text mentions.

    Full names are looked for first, longest first, and each is taken out once found. That way "chicken broth" isn't
    also read as "chicken". What is left is checked for the general name ("chicken" for chicken thighs) and then for the
    last word ("oil" for olive oil), but only if one ingredient ends that way.

    here, used: places in the group this step belongs to, and those that earlier steps used, see _which()
    """
    # A comma keeps "the tomatoes, paste and basil" from being read as tomato paste
    text = f" {' | '.join(' '.join(tokens(piece)) for piece in re.split(r'[,;:.()]+', text))} "
    by_name: dict[str, list[_Line]] = {}
    for line in lines:
        if line.name:
            by_name.setdefault(" ".join(line.name), []).append(line)
    last_words = [name.split()[-1] for name in by_name]
    foods = list(by_name.items())
    tags = {line.tag for line in lines}
    for line in lines:  # "tomatoes" goes for every kind of tomato, so it isn't the name of one
        if line.name and line.also not in ("", *tags) and line not in by_name.get(line.also, ()):
            by_name.setdefault(line.also, []).append(line)
    found = []
    for name in sorted(by_name, key=lambda name: -name.count(" ")):
        if f" {name} " in text:
            found.append(name)
            text = text.replace(f" {name} ", " | ").replace(f" {name} ", " | ")
    for name, same in foods:
        last = name.split()[-1]
        # "Oil" may be any of them, unless there is just one
        clear = last_words.count(last) == 1 and len(last) > 2 and (last not in VAGUE or last == "oil")
        general = any(line.tag and f" {line.tag} " in text for line in same)
        named = any(line.also in found for line in same if line.also)
        if name not in found and not named and (general or (clear and f" {last} " in text)):
            found.append(name)
    single = {by_name[name][0].place for name in found if len(by_name[name]) == 1}
    groups = [line.section for line in lines if line.place in single]
    return single.union(
        *(_which(by_name[name], here, used, groups) for name in found if len(by_name[name]) > 1)
    )


def _which(same, here, used, groups):
    """Which of several lines with the same food a step means, such as the olive oil for the slaw or for the sauce.

    groups: the groups of the other ingredients in the step
    """
    in_group = {line.place for line in same} & here
    if in_group:
        return in_group
    counts = [groups.count(line.section) for line in same]
    if len({line.section for line in same}) > 1 and max(counts):
        return {same[counts.index(max(counts))].place}
    unused = [line.place for line in same if line.place not in used]
    return {unused[0]} if unused else {line.place for line in same}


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


def _clean_name(text):
    """The name of a mixture without the words around it: "mix the lime sauce" gives "lime sauce"."""
    words = (text or "").lower().split()
    while words and words[0] in NOT_A_NAME:
        words.pop(0)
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
    wanted = _words_of_group(name)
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


def explain(steps, ingredients, notes=""):
    """What each step is about.

    steps:       [{"section", "text"}]
    ingredients: lines in the shape of recipes.full(), or from parse_block()
    notes:       the recipe's notes, for steps that say "see notes"

    Returns for each step:
        uses     places in the list of ingredients, in order
        unclear  the name of a mixture of which the ingredients aren't known ("sauce"), or ""
        notes    the notes the step points at, "" when it doesn't, None when the recipe doesn't have them
    """
    lines = [_Line(place, item) for place, item in enumerate(ingredients)]
    everything = {line.place for line in lines}
    used: set[int] = set()
    before: set[int] = set()  # what the last step that names any ingredients uses
    serving = {line.place for line in lines if SERVING.search(f"{line.original} {line.section}")}
    out = []
    for step in steps:
        text = SALT_AND_PEPPER.sub(r"\1black ", OTHERWISE.sub(" ", step["text"]))
        here = _group(step.get("section") or "", lines) if step.get("section") else set()
        opening = FOR_THE.match(text)  # "For the frosting, beat the butter": it is about that group
        if not here and opening:
            here = _group(opening.group(1), lines)
        said = _without_title(text, lines)
        uses, unclear = _by_name(said, lines, here, used), ""
        if here:
            uses = _in_group(said, lines, here, uses)
        family = _by_family(said, lines, uses, here, used)
        uses |= (family & here) or family

        dry_wet = DRY_WET.search(text)
        named = NAMED.search(text)
        name = _clean_name(named.group(1) or named.group(2)) if named else ""
        if not name and len({" ".join(lines[place].name) for place in uses}) < 2:
            made = MADE.search(text)
            name = _clean_name(made.group(1)) if made else ""
            if name and _is_an_ingredient(name, lines):
                name = ""
        rest = REMAINING.search(text)

        if rest and rest.group(1).lower() == "ingredients":
            # The rest of the meat's marinade, not also the rice that comes later
            parts = {lines[place].section for place in uses or before}
            nearby = {line.place for line in lines if line.section in parts}
            left = ((here or nearby or everything) - used) or (everything - used)
            uses |= (left - serving) or left
        elif dry_wet:
            for kind in filter(None, dry_wet.groups()):
                uses |= _group(kind, lines)
        elif _means_everything(text, lines, here, used) and not name:
            without = EXCEPT.search(text)
            uses |= ((here or everything) - serving) or here or everything
            if without:
                left_out = _by_name(without.group(1), lines, here, set())
                uses -= left_out | _by_family(without.group(1), lines, left_out, here, set())
        elif name:
            group = _group(name, lines)
            if group:  # and not the cilantro of another group as well, for "the cilantro sauce"
                names = {tuple(lines[place].name) for place in group}
                uses = group | {place for place in uses if tuple(lines[place].name) not in names}
            elif named or re.search(rf"\b(?:{MIXTURE})\b", name):
                if here:  # "Make the glaze" in the part of the method called "Glaze"
                    uses |= here
                elif named:
                    unclear = name
        if GREENS.search(text) and not uses & _greens(lines):
            greens = _greens(lines)
            uses |= (greens & here) or (greens - used) or greens
        if OIL.search(text) and not any(lines[place].food.endswith("oil") for place in uses):
            oils = [line.place for line in lines if line.food.endswith("oil") and line.food != "sesame oil"]
            uses |= set([place for place in oils if place in here] or oils[:1])
        if SPICES.search(text) or (rest and rest.group(1).lower() in ("spices", "seasonings")):
            spices = {line.place for line in lines if line.aisle == "Spices & seasonings"} - (
                used if rest else set()
            )
            uses |= spices & here if here & spices else spices

        pointer, notes_said = NOTES.search(text), ""
        if pointer:
            notes_said = _notes_for(pointer, notes) if notes.strip() else None
        used |= uses
        before = uses or before
        out.append({"uses": sorted(uses), "unclear": unclear, "notes": notes_said})
    return out


def _means_everything(text, lines, here, used):
    """Whether a step uses all the ingredients: "add all the ingredients to a blender"."""
    found = EVERYTHING.search(text)
    if not found or not TOGETHER.match(found.group()):
        return bool(found)
    # "Toss everything together" at the end is about what is in the pan already
    mostly_in = len(used) * 2 >= len(lines)
    return not mostly_in and not _by_name(text[: found.start()], lines, here, set())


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
