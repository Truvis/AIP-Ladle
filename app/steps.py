"""Works out which ingredients each step of a recipe is about.

A step often leaves that to the reader: "Mix the sauce ingredients", "Add the remaining spices", "See notes". explain()
finds what is meant, so that the interface can show it with the amounts right under the step:

    ingredients by name     "Stir in the cilantro and lime juice"
    a group                 "Mix the sauce ingredients": everything under the heading "Sauce"
    a kind                  "Whisk the dry ingredients": flour, sugar, baking powder
    what is left            "Add the remaining ingredients": what no earlier step used

When a step names a group that the ingredients don't have, it looks for the part of the list that is most likely meant.
That is marked as a guess, and the interface asks somebody to confirm it, which gives those lines a heading.
"""

import re

from .vocab import key, tokens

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
EVERYTHING = re.compile(
    r"\ball (?:of )?(?:the |your )?(?:other )?ingredients\b|\b(?:add|combine|mix|blend|place|put|toss|whisk|stir) (?:everything|the ingredients|all)\b"
    r"|\beverything (?:in|into|to)\b",
    re.I,
)
REMAINING = re.compile(
    r"\b(?:remaining|rest of the|rest of your|other|leftover) (?:of the )?(ingredients|spices|seasonings|vegetables|veggies)\b",
    re.I,
)
SPICES = re.compile(
    r"\b(?:the|all the|all|your|and) (?:dry |dried |ground )?(spices|seasonings?|herbs)\b", re.I
)
DRY_WET = re.compile(r"\b(dry|wet)(?: and (dry|wet))? ingredients\b", re.I)
NOTES = re.compile(
    r"\b(?:see|check|read|refer to|in)\s+(?:the\s+|my\s+|recipe\s+)*notes?\b(?:\s*#?(\d))?|\(notes?\s*#?(\d)\)|\*see note",
    re.I,
)
# Foods that count as wet although they stand between the baking things
WET = set(
    "vanilla extract|almond extract|lemon extract|peppermint extract|orange extract|sweetened condensed milk|evaporated milk"
    "|food coloring|pumpkin|applesauce|peanut butter|water|coffee|honey|maple syrup|molasses|corn syrup|agave".split(
        "|"
    )
)
WET_AISLES = ("Dairy & eggs", "Oils, sauces & condiments", "Drinks")
DRY_AISLES = ("Baking", "Spices & seasonings", "Pasta, rice & grains")
SERVING = re.compile(r"\b(?:for|to) (?:serving|serve|garnish)|\bgarnish\b|\btoppings?\b", re.I)


class _Line:
    """One ingredient, with its words ready for comparing."""

    def __init__(self, place, item):
        self.place, self.section = place, item.get("section") or ""
        self.name = tokens(item.get("food") or item.get("name") or "")
        self.tag, self.aisle = key(item.get("tag") or ""), item.get("aisle") or ""
        self.food, self.original = item.get("food") or "", item.get("original") or ""


def _by_name(text, lines, here, used):
    """The places of the ingredients that a text mentions.

    Full names are looked for first, longest first, and each is taken out once found. That way "chicken broth" isn't
    also read as "chicken". What is left is checked for the general name ("chicken" for chicken thighs) and then for the
    last word ("oil" for olive oil), but only if one ingredient ends that way.

    here, used: places in the group this step belongs to, and those that earlier steps used, see _which()
    """
    text = f" {' '.join(tokens(text))} "
    by_name: dict[str, list[_Line]] = {}
    for line in lines:
        if line.name:
            by_name.setdefault(" ".join(line.name), []).append(line)
    found = []
    for name in sorted(by_name, key=lambda name: -name.count(" ")):
        if f" {name} " in text:
            found.append(name)
            text = text.replace(f" {name} ", " | ").replace(f" {name} ", " | ")
    last_words = [name.split()[-1] for name in by_name]
    for name, same in by_name.items():
        last = name.split()[-1]
        # "Oil" may be any of them, unless there is just one
        clear = last_words.count(last) == 1 and len(last) > 2 and (last not in VAGUE or last == "oil")
        general = any(line.tag and f" {line.tag} " in text for line in same)
        if name not in found and (general or (clear and f" {last} " in text)):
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


def _guess_group(lines, used):
    """The part of an unnamed list that is probably a separate mixture, or an empty set.

    A list that starts over tells on itself: when olive oil, cilantro and lime come a second time, the second part is for
    something else. What is only for serving doesn't belong to it.

    used: places that earlier steps used
    """
    sections = dict.fromkeys(
        line.section for line in lines if line.section and not SERVING.search(line.section)
    )
    if sections:  # the only group that nothing was said about yet
        groups = [{line.place for line in lines if line.section == section} for section in sections]
        untouched = [group for group in groups if not group & used]
        return untouched[0] if len(untouched) == 1 else set()
    seen, start = {}, None
    for line in lines:
        if line.food in seen and line.food not in ("salt", "black pepper", "water"):
            start = line.place
            break
        seen[line.food or line.original] = line.place
    if start is None:
        return set()
    # The mixture may start a little before the first food that comes again; that can't be told, so it isn't tried.
    part = [line for line in lines[start:] if not SERVING.search(line.original)]
    again = sum(1 for line in part if line.food in seen)
    return {line.place for line in part} if len(part) >= 3 and again >= 2 else set()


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
        guess    whether these are only what is probably meant
        unclear  the name of a mixture of which the ingredients aren't known for certain ("sauce"), or ""
        notes    the notes the step points at, "" when it doesn't, None when the recipe doesn't have them
    """
    lines = [_Line(place, item) for place, item in enumerate(ingredients)]
    everything = {line.place for line in lines}
    used: set[int] = set()
    guessed: dict[str, str] = {}  # the mixture that _guess_group() was used for
    out = []
    for step in steps:
        text = step["text"]
        here = _group(step.get("section") or "", lines) if step.get("section") else set()
        uses, guess, unclear = _by_name(text, lines, here, used), False, ""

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
            uses |= ((here or everything) - used) or (everything - used)
        elif dry_wet:
            for kind in filter(None, dry_wet.groups()):
                group = _group(kind, lines)
                aisles, food = (WET_AISLES, WET) if kind.lower() == "wet" else (DRY_AISLES, set())
                likely = {
                    line.place
                    for line in lines
                    if (not here or line.place in here)
                    and (line.aisle in aisles or line.food in food)
                    and not (kind.lower() == "dry" and line.food in WET)
                }
                uses |= group or likely
                guess = guess or not group
        elif EVERYTHING.search(text) and not name:
            uses |= here or everything
        elif name:
            group = _group(name, lines)
            if group:  # and not the cilantro of another group as well, for "the cilantro sauce"
                names = {tuple(lines[place].name) for place in group}
                uses = group | {place for place in uses if tuple(lines[place].name) not in names}
            elif named or re.search(rf"\b(?:{MIXTURE})\b", name):
                likely = here or _guess_group(lines, used)
                if (
                    guessed.setdefault("name", name) != name
                ):  # the same lines can't be the sauce and the salad
                    likely = set()
                if named or likely:
                    uses, guess, unclear = uses | likely, True, name
        if SPICES.search(text) or (rest and rest.group(1).lower() in ("spices", "seasonings")):
            spices = {line.place for line in lines if line.aisle == "Spices & seasonings"} - (
                used if rest else set()
            )
            uses |= spices & here if here & spices else spices

        pointer, said = NOTES.search(text), ""
        if pointer:
            said = _notes_for(pointer, notes) if notes.strip() else None
        used |= uses
        out.append({"uses": sorted(uses), "guess": guess and bool(uses), "unclear": unclear, "notes": said})
    return out


def _is_an_ingredient(name, lines):
    """Whether a mixture is simply bought: "stir the salsa" when salsa is on the list."""
    last = tokens(name)[-1]
    return any(line.name and line.name[-1] == last for line in lines)


def count_unclear(explained):
    """How many steps leave the reader guessing: an unknown mixture, or notes that aren't there."""
    return sum(1 for step in explained if step["unclear"] or step["notes"] is None)
