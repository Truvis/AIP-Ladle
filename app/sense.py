"""Checks whether what was read from a page can be right, and puts right what can't.

The readers in importer.py look for a recipe, and find more or less of it. This is the last step: it knows nothing about web
pages, but something about recipes. A cake isn't for one person, a list that says everything twice came from a page with
metric and American amounts side by side, and "Love 517 Share Tweet" isn't a step.

Each rule here comes from a real page. They only take away what is certainly not part of the recipe, or what is there twice.
"""

import re

from .text import BEHIND_A_MEASURE
from .ingredients import VOL, WEIGHT, normalise_fractions, parse

# --- how much it makes ---------------------------------------------------------------------------

# What is cut into pieces, and into how many that usually is. "1 loaf" says nothing about servings, and taking it for one
# serving gives a slice of cake 6,000 calories.
WHOLE_BAKES = (
    ("loaf", 10, r"loaf|loaves|banana bread|bread"),
    ("pie", 8, r"pies?|tarts?|quiches?|galettes?|(?:pie |tart )?crusts?|flans?|frittatas?"),
    (
        "cake",
        12,
        r"(?:bundt |layer |round |sheet |coffee |pound )*(?:cheese)?cakes?|bundts?|tortes?|(?:9\s*x\s*13|8\s*x\s*8)\b.*",
    ),
    ("pizza", 3, r"pizzas?"),
)
# Small ones are for one person, and some only sound like a cake
NOT_WHOLE = re.compile(
    r"\b(?:mini|mug|individual|small|personal|crab|fish|rice|potato|salmon|corn|slices?|pieces?|wedges|servings?)\b",
    re.I,
)
# "2 cups", "48 tablespoons", "3 8-oz jars": how much there is of it, not for how many it is
MEASURED = re.compile(
    r"^\s*(?:makes |about |approx\w*\.? |yields? )*[\d\s./½¼¾⅓⅔⅛-]+(?:(?:to|or)\s+[\d./½¼¾⅓⅔]+\s*)?(?:\d+[- ]?oz\.? )?"
    r"(?:cups?|quarts?|qts?|pints?|tablespoons?|tbsps?|teaspoons?|tsps?|ounces?|oz|fl\.? ?oz|ml|millilit\w+|l|lit(?:er|re)s?|grams?|g|kg"
    r"|pounds?|lbs?|gallons?|(?:\w+ )?jars?|batch(?:es)?)\b",
    re.I,
)


# In a cup of its own, or frozen in a loaf tin
ONE_CUP_EACH = re.compile(
    r"\b(?:cocoa|hot chocolate|coffee|latte|smoothie|tea|chai|cocktail|punch|shake|lemonade|cider)\b", re.I
)


def servings_of(number, text, title=""):
    """For how many a recipe is, going by what it says it makes: (number or None, text).

    "1 loaf" gives 10 and "1 loaf, about 10 slices", so that anybody can see where the number is from. "2 cups" gives None,
    because nobody knows how much of it somebody takes: with four or more it is soup or salad, a cup each, but less than that is
    a sauce. Everything else stays as it is.

    title: the recipe's name, which may say that the cake is one in a mug
    """
    said = normalise_fractions(text or "")
    if not number or not said or re.search(r"serv|people|portion|person", said, re.I):
        return number, text
    if MEASURED.match(said) and not BEHIND_A_MEASURE.match(
        said
    ):  # "5 cups (about 120 crackers)" says how many
        by_the_cup = re.search(r"\bcups?\b", said, re.I) and (4 <= number <= 30 or ONE_CUP_EACH.search(title))
        return (number if by_the_cup else None), text
    if (
        number > 3
        or NOT_WHOLE.search(said)
        or NOT_WHOLE.search(title)
        or re.search(r"\bice cream\b", title, re.I)
    ):
        return number, text
    for _, slices, words in WHOLE_BAKES:
        if re.search(rf"\b(?:{words})\b", said, re.I) and not re.search(
            r"\bcup ?cakes?|pancakes?\b", said, re.I
        ):
            count = round(number * slices)
            return float(count), f"{text}, about {count} {'slices' if slices > 3 else 'servings'}"[:80]
    return number, text


# --- lists that are there twice ------------------------------------------------------------------


def _weight_or_volume(line):
    """(kind, amount) of a line in grams or milliliters, or None without a measure."""
    for table, kind in ((VOL, "volume"), (WEIGHT, "weight")):
        if line["unit"] in table and line["qty"]:
            return kind, line["qty"] * table[line["unit"]]
    return None


def _same_line(one, other):
    """Whether two parsed lines are the same food in as much of it, maybe in another measure: "250g flour", "8.8oz flour"."""
    words = [
        set(re.findall(r"[^\W\d_]{3,}", re.sub(r"\([^)]*\)", " ", line["rest"].lower())))
        for line in (one, other)
    ]
    if words[0] != words[1]:
        return False
    if one["qty"] == other["qty"] and one["unit"] == other["unit"]:
        return True
    amounts = _weight_or_volume(one), _weight_or_volume(other)
    if not all(amounts):
        return False
    (kind, first), (other_kind, second) = amounts
    return kind != other_kind or 0.85 < first / second < 1.18


def without_copies(rows):
    """Ingredients without the same list in other measures right behind it, which a page shows one of at a time."""
    parsed = [(row["section"], parse(row["text"])) for row in rows]
    same = lambda a, b: parsed[a][0] == parsed[b][0] and _same_line(parsed[a][1], parsed[b][1])
    kept, place, last_block = [], 0, None
    while place < len(rows):
        # The longest stretch from here that is followed by itself
        for size in range((len(rows) - place) // 2, 1, -1):
            if all(same(place + step, place + size + step) for step in range(size)):
                break
        else:
            size = 0
        # Two lines can be there twice on purpose, "salt, pepper" for meat and for sauce. Not in two measures, though.
        certain = (
            size > 2
            or size
            and any(rows[place + n]["text"] != rows[place + size + n]["text"] for n in range(size))
        )
        if certain:
            last_block = (place, size)
            place += size  # leave the first one out now, and look again from the second: there may be a third
            kept_from = last_block[0]
            rows = (
                rows[:place] + rows[kept_from : kept_from + size] + rows[place + size :]
            )  # keep the first one's words
            continue
        kept.append(rows[place])
        place += 1
    return kept


# --- lines that swallowed the next ones ----------------------------------------------------------

SWALLOWED = 2  # lines after each other that do, before it counts. "1 cup brown sugar" and "sugar" can be a coincidence.
# "1 cupcarrot juice", where the amount stood in a box of its own. Not "2 cupcakes".
GLUED = re.compile(
    r"^([\d\s./½¼¾⅓⅔⅛–-]+)(cup|tablespoon|teaspoon|ounce|pound)(s?)(?!s?\b|ful|cake)(?=[a-z]{3})", re.I
)


def _letters(text):
    """The letters and digits of a text in small letters, and where in it each of them stands."""
    places = [place for place, letter in enumerate(text) if letter.isalnum()]
    return "".join(text[place].lower() for place in places), places


def _apart(line):
    """A line with a space between an amount and the word that is stuck to it. "1 cupsugar" is one cup, and sugar."""
    m = GLUED.match(line)
    if not m:
        return line
    one = re.fullmatch(r"\s*(?:1|[\d\s]*/\d+|[½¼¾⅓⅔⅛])\s*", m[1])
    end = m.end(2) if one and m[3] else m.end()
    return f"{line[:end]} {line[end:]}"


def untangle(texts):
    """Lines without the ones behind them, on a page where each holds all that follow: "1 cup milk 2 eggs", "2 eggs".

    That is what becomes of a list whose items are never closed in the page's code. Returns the same list if it is fine.
    """
    plain = [_letters(text) for text in texts]
    cuts: list = [None] * len(texts)  # where in each line the next one begins
    for number, ((letters, places), (after, _)) in enumerate(zip(plain, plain[1:], strict=False)):
        start = letters.find(after[:30], 1) if len(after) > 2 else -1
        rest = letters[start:] if start > 0 else ""
        # The end of either can be cut off, because a line has a greatest length
        if rest and (rest == after or len(after) > 60 and rest[: len(after)] == after[: len(rest)]):
            cuts[number] = places[start]
    runs, run = set(), []
    for number, cut in enumerate([*cuts, None]):
        if cut is not None:
            run.append(number)
            continue
        if len(run) >= SWALLOWED and len(texts[run[0]]) > 60:
            runs.update(run)
        run = []
    if not runs:
        return texts
    return [
        _apart(text[: cuts[number]].rstrip(" ,;")) if number in runs else _apart(text)
        for number, text in enumerate(texts)
    ]


# --- what isn't part of a recipe -----------------------------------------------------------------

# Parts of a page around the recipe that were taken for a step
NOT_A_STEP = re.compile(
    r"^\W*(?:love|like)s?\s+\d+\s+(?:share|tweet|pin)|\bshare\s+tweet\b|\btweet\s+share\b|\bpin\s+share\b"
    r"|\bis an online community\b|\bjoin the club\b|^\W*(?:filed under|posted in|tagged (?:with|as))\b"
    r"|\bmet een account kan je\b|\btime required:.*\btype: recipe\b|^\W*weekly new recipe\b|\bdiscount codes?\b"
    r"|^\W*(?:sign up|subscribe)\b.{0,80}\b(?:newsletter|emails?|inbox)\b|\benter your email\b|\bcookie policy\b",
    re.I,
)
# A sentence in the notes that is about the site rather than about the food
NOT_A_NOTE = re.compile(
    r"\baffiliate\b|\bsubscribe\b|\bnewsletter\b|\bprivacy policy\b|\bwe may (?:earn|receive)\b|\bas an amazon associate\b"
    r"|\b(?:leave|drop|give)\b.{0,40}\b(?:star )?(?:review|rating|comment)s?\b|\b(?:tag|follow) (?:me|us)\b|\b(?:share|find|post|pin)\b.{0,40}\b(?:on|to) (?:your )?(?:instagram|pinterest|facebook|tiktok)\b"
    r"|\b(?:pin|save) (?:this|it) (?:recipe )?(?:for later|to)\b|\ball rights reserved\b|©",
    re.I,
)
VERB = re.compile(
    r"\b(?:add|bake|beat|blend|boil|bring|broil|brush|chill|chop|combine|cook|cool|cover|cut|drain|drizzle|enjoy|fill|flip|fold"
    r"|fry|garnish|grate|grill|heat|knead|layer|let|make|marinate|melt|mix|peel|place|pour|preheat|press|process|pulse|put|reduce"
    r"|refrigerate|remove|repeat|rest|rinse|roast|roll|saut[eé]|season|serve|set|shake|simmer|slice|spread|sprinkle|steam|stir|strain"
    r"|taste|toast|top|toss|transfer|turn|use|warm|wash|whisk|wrap)\b",
    re.I,
)


def steps_only(rows):
    """A method without what stood around it on the page: buttons to share it, a newsletter, and a list of labels behind it."""
    kept = [row for row in rows if not NOT_A_STEP.search(row["text"][:400])]
    half = len(kept) // 2  # the whole method twice, once for phones and once for larger screens
    if half > 1 and [row["text"] for row in kept[:half]] == [row["text"] for row in kept[half:]]:
        kept = kept[:half]
    # "Recipes", "Winter", "Breakfast", "Small pot" behind the last real step
    end = len(kept)
    while end and len(kept[end - 1]["text"].split()) <= 4 and not VERB.search(kept[end - 1]["text"]):
        if re.search(r"[.!?:]\s*$", kept[end - 1]["text"]):
            break
        end -= 1
    if 2 <= end <= len(kept) - 3:  # one or two short lines at the end may well be steps
        kept = kept[:end]
    return kept or rows


def notes_only(text):
    """Notes without sentences that ask for a review, or say that there are links that somebody is paid for."""
    lines = []
    for line in re.sub(r"\s*\((?:amazon )?affiliate links?\)", "", text or "", flags=re.I).split("\n"):
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", line)
        kept = " ".join(sentence for sentence in sentences if not NOT_A_NOTE.search(sentence)).strip()
        if kept or not line.strip():
            lines.append(kept)
    return "\n".join(lines).strip()


def make_sense(recipe):
    """Put a recipe right that was read from a page. Changes the dict that importer.read_html() is about to return."""
    recipe["servings"], recipe["yield_text"] = servings_of(
        recipe.get("servings"), recipe.get("yield_text") or "", recipe.get("title") or ""
    )
    for name in ("ingredients", "steps"):
        if rows := recipe.get(name):
            texts = untangle([row["text"] for row in rows])
            recipe[name] = [{**row, "text": text} for row, text in zip(rows, texts, strict=True) if text]
    if recipe.get("ingredients"):
        recipe["ingredients"] = without_copies(recipe["ingredients"])
    if recipe.get("steps"):
        recipe["steps"] = steps_only(recipe["steps"])
    if recipe.get("notes"):
        recipe["notes"] = notes_only(recipe["notes"])
    return recipe
