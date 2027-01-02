"""Reads ingredient lines and adds them up for shopping lists.

A line such as "1 ½ cups (360 ml) all-purpose flour, sifted" is split into

    qty       1.5      the amount, or None when there isn't one ("salt to taste")
    qty_max   None     the upper end of a range ("3-4 cloves" gives 3 and 4)
    unit      "cup"    one of the standard names in UNIT_WORDS, or "" for things that are simply counted
    rest      "(360 ml) all-purpose flour, sifted"
    original  the line as it was written, which is always kept
    alt_qty, alt_unit  the same amount in another measure, if the line gives one: 360 ml here. It is what the
              shopping list and the nutrition go by when the first amount can't be used ("a wedge (about 2 cups)")

Which food the rest refers to is worked out separately, in vocab.py. Some lines hold more than one food:

    "1 tbsp sugar + ½ tsp salt"         sugar, and salt with an amount of its own
    "salt and pepper"                   salt, and pepper
    "olive oil or avocado oil"          olive oil, and avocado oil as something to use instead

parse_block() puts the other foods of a line in "more", each marked with how it belongs to the line (see PARTS).
"""

import re
import unicodedata
from functools import lru_cache

# How much one of each unit holds (millilitres) or weighs (grams). Only units in the same table can be added up.
VOL = {
    "tsp": 4.92892,
    "tbsp": 14.7868,
    "fl oz": 29.5735,
    "cup": 236.588,
    "pint": 473.176,
    "quart": 946.353,
    "gallon": 3785.41,
    "ml": 1.0,
    "cl": 10.0,
    "dl": 100.0,
    "l": 1000.0,
}
WEIGHT = {"g": 1.0, "kg": 1000.0, "oz": 28.3495, "lb": 453.592, "mg": 0.001}

# Every way of writing a unit, by its standard name.
UNIT_WORDS = {
    "tsp": "tsp tsps teaspoon teaspoons t. ts",
    "tbsp": "tbsp tbsps tbs tb tbl tablespoon tablespoons tblsp",
    "cup": "cup cups c. c",
    "fl oz": "fl-oz floz",
    "pint": "pint pints pt pts",
    "quart": "quart quarts qt qts",
    "gallon": "gallon gallons gal",
    "ml": "ml mls milliliter milliliters millilitre millilitres",
    "cl": "cl",
    "dl": "dl deciliter deciliters decilitre",
    "l": "l liter liters litre litres",
    "g": "g gr gram grams gramme grammes gm gms",
    "kg": "kg kgs kilo kilos kilogram kilograms",
    "oz": "oz ozs ounce ounces",
    "lb": "lb lbs pound pounds #",
    "mg": "mg",
    "clove": "clove cloves",
    "can": "can cans tin tins",
    "jar": "jar jars",
    "package": "package packages pkg pkgs packet packets pack packs sachet sachets envelope envelopes",
    "bag": "bag bags",
    "box": "box boxes",
    "bottle": "bottle bottles",
    "carton": "carton cartons",
    "container": "container containers tub tubs",
    "bunch": "bunch bunches",
    "handful": "handful handfuls",
    "sprig": "sprig sprigs",
    "stalk": "stalk stalks rib ribs",
    "stick": "stick sticks",
    "slice": "slice slices",
    "piece": "piece pieces",
    "head": "head heads",
    "ear": "ear ears",
    "sheet": "sheet sheets",
    "pinch": "pinch pinches",
    "dash": "dash dashes",
    "splash": "splash splashes",
    "drop": "drop drops",
    "spritz": "spritz spritzes",
    "knob": "knob knobs",
    "scoop": "scoop scoops",
    "strip": "strip strips",
    "fillet": "fillet fillets",
    "inch": "inch inches",
}
UNITS = {word: unit for unit, words in UNIT_WORDS.items() for word in words.split()}
# "tablespoos", "tableaspoons", "teapsoon", "teasoons"
TYPING_ERRORS = (
    (re.compile(r"tab\w{0,4}sp\w*$|tab\w{1,4}oons?$"), "tbsp"),
    (re.compile(r"tea(?:sp|ps)\w*$|tea\w{0,2}oons?$"), "tsp"),
)

# "Pinch of salt" means one pinch, even without a number.
IMPLIED_ONE = ("pinch", "dash", "handful", "splash", "knob", "bunch", "drop", "spritz")
# Units of which the size is a remark: "1 (small) bunch cilantro"
LOOSE = (
    "pinch",
    "dash",
    "handful",
    "splash",
    "knob",
    "bunch",
    "sprig",
    "can",
    "jar",
    "package",
    "bag",
    "piece",
)
WORD_NUMBERS = {
    "a": 1,
    "an": 1,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "twelve": 12,
    "dozen": 12,
    "half": 0.5,
    "quarter": 0.25,
    "couple": 2,
}
LONGEST = 500  # characters of one line. The longest on over a thousand real pages has 305
MOST = 1_000_000  # a larger amount is a mistake, and very large ones can't be stored

# How another food in the same line belongs to it.
PARTS = {
    "": "the line's main food",
    "+": "comes on top, with an amount of its own",
    "&": "comes on top, named in the same breath",
    "or": "can be used instead of the main food. It isn't bought or counted as well.",
}

# --- patterns ------------------------------------------------------------------------------------

# 1 1/2, 1/2, 1.5, 1,5 or .5
NUMBER = r"(?:\d+\s+\d+/\d+|\d+/\d+|\d+(?:[.,]\d+)?|\.\d+)"
# A number, or a range: "3-4", "1 to 2"
QTY = re.compile(rf"^\s*({NUMBER})(?:\s*(?:-|–|—|to|or)\s*({NUMBER}))?")
PACKAGE = (
    r"(cans?|tins?|jars?|packages?|pkgs?|packets?|packs?|sachets?|envelopes?|bags?|box(?:es)?|bottles?(?!\s+gourds?)|cartons?"
    r"|containers?|tubs?)"
)
# After the count: "x 400g tins tomatoes", "(14.5 oz) can tomatoes", "14-ounce can tomatoes"
SIZED_PACKAGE = re.compile(
    rf"\s*(?:x|×)?\s*\(?\s*({NUMBER})\s*-?\s*(g|kg|ml|l|(?:fl\.? ?)?oz|ounces?|lbs?|pounds?|grams?)\.?"
    rf"(?:\s*/\s*{NUMBER}\s*(?:g|oz|ounces?|lbs?)\.?)?\s*\)?\s*{PACKAGE}\b\s*(.*)$",
    re.I,
)
# "1 3 lb pork shoulder", "2 6-ounce salmon fillets": how much one weighs
SIZE_NEXT = re.compile(
    r"\s*(\d+(?:\.\d+)?)\s*-?\s*(oz|ounces?|lbs?|pounds?|kg|g)\b\.?\s+(?=[A-Za-z])(.*)$", re.I
)
SIZED_UNIT = re.compile(
    r"\s*(small|medium|large|big|generous|good|heaping|heaped|rounded|level|scant|tiny|healthy)\s+([A-Za-z]+)\.?\s+(?:of\s+)?(.+)$",
    re.I,
)
# The amount at the end: "chicken seasoning, 1 tsp", "Flour - 2 cups (240 g)", "Eggs: 2", "Basmati rice 200 g"
AT_THE_END = re.compile(
    rf"([^\d(]{{2,70}}?)\s*(?:[,:]|\s[-–—])\s*({NUMBER}(?:\s*(?:-|–|to)\s*{NUMBER})?)\s*(.*)$"
)
MEASURE_PHRASE = re.compile(
    rf"(?:(?:x|×)\s*{NUMBER}\s*-?\s*(?:g|kg|ml|l|oz|ounces?|lbs?|pounds?)\.?\s*{PACKAGE}\b|(?:small|medium|large)\b"
    rf"|(?:{'|'.join(re.escape(word) for word in sorted(set(UNITS) - {'inch', 'inches', '#'}, key=len, reverse=True))})(?![A-Za-z]))\.?\s*",
    re.I,
)
AT_THE_END_BARE = re.compile(rf"([^\d(,]{{2,70}}?)\s+({NUMBER})\s*([A-Za-z]+)\.?$")
# After "10 1/2 oz": "can condensed soup"
PACKAGE_NEXT = re.compile(rf"\s*{PACKAGE}\b\s*(.*)$", re.I)
# After "1 cup": "plus 2 tbsp sugar"
PLUS_MORE = re.compile(rf"\s*(?:plus|\+|and)\s+({NUMBER})\s+(\w+)\b\s*(.*)$", re.I)
DOZEN = re.compile(r"\s*dozen\s+(.*)$", re.I)
GARLIC_CLOVES = re.compile(r"\s*((?:\w+\s+)?garlic)\s+cloves?\b(.*)$", re.I)
# "two lemons", "half an onion", "a dozen eggs", "a pinch of salt"
IN_WORDS = re.compile(
    r"\s*(a|an|one|two|three|four|five|six|seven|eight|nine|ten|twelve|half|quarter)\b"
    r"(?:\s+(dozen|couple))?(\s+(?:a|an|of))?\s+(.*)$",
    re.I,
)
# "Scant 2 cups broth", "about 3 lemons"
ABOUT = re.compile(r"^(?:scant|heaping|generous|about|approx(?:imately|\.)?|roughly|around|~)\s*(?=\d)", re.I)
# "One 15-ounce can", "four (8-ounce) packages"
SIZE_BEHIND_WORD = re.compile(r"^\s*(one|two|three|four|five|six|eight)\s+(?=\(?\s*\d)", re.I)
FLUID_OUNCE = re.compile(r"\s*(fl\.?\s*oz\.?|fluid\s+ounces?)\b\.?\s*(.*)$", re.I)
FIRST_WORD = re.compile(r"\s*([A-Za-z#]+\.?)\*{0,2}(?=[\s,/)(]|$)\s*(.*)$")
# Where a second amount begins: "+ 1/2 teaspoon salt", "and 2 tbsp butter"
ANOTHER_AMOUNT = re.compile(rf"\s*(?:\+|&|,|\bplus\b|\band\b)\s*(?=(?:{NUMBER})\s*\w)", re.I)
# "about 2 cups", "14.5 oz", "2-3 tablespoons each", inside brackets
MEASURE = re.compile(
    rf"(?:about|approximately|approx\.?|around|roughly|generous|scant|~|or)?\s*({NUMBER})(?:\s*(?:-|–|to)\s*({NUMBER}))?"
    r"\s*-?\s*(fl\.?\s*oz|fluid ounces?|[A-Za-z]+)\b\.?(.*)$",
    re.I,
)
# "juice of 2 limes", "zest and juice of 1 lemon": what to buy is the fruit
JUICE_OF = re.compile(
    rf"^\s*(?:the\s+)?(?:finely\s+|freshly\s+)?(?:grated\s+|squeezed\s+)?(?:juice|zest)(?:\s*(?:and|&|\+)\s*(?:zest|juice))?"
    rf"\s+(?:of|from)\s+(?:about\s+)?({NUMBER}|half|one|two|three|four|an?)\b(?:\s*(?:-|to)\s*{NUMBER})?"
    rf"(?:\s+(?:of\s+)?an?\b)?\s+(.*)$",
    re.I,
)
# "For serving: lime wedges, cilantro"
PURPOSE = re.compile(
    r"^\s*(?:optional\s+)?(?:for\s+(?:the\s+)?)?(?:toppings?|garnish(?:es)?|serving|to serve|serve with|optional)\s*:\s*",
    re.I,
)
# A whole line without an amount: "For the filling", "To brush on the dough before baking", "Optional garnish"
BARE_HEADING = re.compile(
    r"(?:for|to make) (?:the|your) [^\d,;.(]{3,50}$|to \w+ (?:over|into|on|onto) (?:the|your) [^\d,;.(]{3,50}$"
    r"|(?:for )?(?:optional |remaining |other |the )?(?:garnish(?:es)?|toppings?|filling|dressing|marinade|glaze|frosting"
    r"|icing|crust|batter|dough|assembly|serving|to serve|to finish|to garnish|to assemble|ingredients)$",
    re.I,
)
EACH = re.compile(r"^\s*each\b(?:\s+(?:of\s+)?)?:?\s*|,?\s+\beach\b\s*$", re.I)


# --- reading a line ------------------------------------------------------------------------------


SPACED_FRACTION = re.compile(r"(\d)\s+/\s+(\d)")
GLUED_FRACTION = re.compile(r"(?<![\d/.,])([1-9])(1/[2348]|2/3|3/4|[357]/8)(?![\d/])")  # "21/2 cups"
# Not after a slash: "1/2-3/4 cup" really is a range.
JOINED_FRACTION = re.compile(r"(?<![/\d.,])(\d+)(?:\s+and\s+|\s*-\s*)(\d+/\d+)")


def normalise_fractions(text):
    """Write every fraction as "1/2" and tidy the spaces, so one pattern can read them all.

    "1½" becomes "1 1/2". So do "1-1/2" and "1 and 1/2", which would otherwise look like a range.
    """
    if not text.isascii():
        out: list[str] = []
        for char in text:
            # NFKC turns "½" into "1⁄2" with a special slash (U+2044). Only number characters are changed.
            plain = _plain(char)
            if "\u2044" in plain:
                plain = plain.replace("\u2044", "/")
                if out and out[-1][-1:].isdigit():
                    plain = " " + plain
            out.append(plain)
        text = "".join(out)
    if "/" in text:
        text = SPACED_FRACTION.sub(r"\1/\2", text)
        text = GLUED_FRACTION.sub(r"\1 \2", text)
        text = JOINED_FRACTION.sub(r"\1 \2", text)
    return " ".join(text.split())


@lru_cache(maxsize=4000)
def _plain(char):
    """A number character such as "½" in plain ones. Any other character as it is."""
    return unicodedata.normalize("NFKC", char) if unicodedata.category(char) == "No" else char


def to_number(text):
    """ "1 1/2" to 1.5. None if it isn't a sensible amount."""
    text = text.strip()
    try:
        if " " in text:
            whole, fraction = text.split()
            value = int(whole) + to_number(fraction)
        elif "/" in text:
            top, bottom = text.split("/")
            value = int(top) / int(bottom)
        elif re.fullmatch(r"\d{1,3},\d{3}", text):  # "1,000"
            value = float(text.replace(",", ""))
        else:
            value = float(text.replace(",", "."))  # "1,5" as written in much of Europe
    except (ValueError, TypeError, ZeroDivisionError, OverflowError):
        return None
    return value if value <= MOST else None


def _take_unit(text):
    """Split off a unit at the start: "cups flour" gives ("cup", "flour"). The unit is "" if there is none."""
    m = FLUID_OUNCE.match(text)
    if m:
        return "fl oz", m.group(2)
    m = FIRST_WORD.match(text)
    if not m:
        return "", text.strip()
    word, after = m.groups()
    sized = SIZED_UNIT.match(text)
    if sized and UNITS.get(sized.group(2).lower()) in (
        *VOL,
        *LOOSE,
    ):  # "small bunch cilantro", "heaping tbsp sugar"
        return UNITS[sized.group(2).lower()], f"({sized.group(1).lower()}) {sized.group(3).strip()}"
    if word.rstrip(".") == "T":  # a capital T is a tablespoon, a small t a teaspoon
        return "tbsp", after
    plain = word.lower().rstrip(".")
    if plain == "bottle" and re.match(r"gourds?\b", after or "", re.I):  # a vegetable
        return "", text.strip()
    unit = UNITS.get(word.lower()) or UNITS.get(plain)
    if not unit and after:
        unit = next((unit for pattern, unit in TYPING_ERRORS if pattern.match(plain)), None)
    if not unit or (unit == "clove" and not after):  # "2 cloves" with nothing after it is the spice
        return "", text.strip()
    return unit, after


def _after_number(qty, qty_max, text, number_text):
    """Read what follows a number. Returns (qty, qty_max, unit, rest)."""
    m = SIZED_PACKAGE.match(text)
    if m:  # "2 (14.5 oz) cans tomatoes" is two cans. The size stays in the text.
        size, size_unit, package, food = m.groups()
        return qty, qty_max, UNITS[package.lower()], f"({size} {size_unit}) {food}"

    m = SIZE_NEXT.match(text) if number_text.isdigit() else None
    if m:
        return qty, qty_max, "", f"({m.group(1)} {m.group(2)}) {m.group(3)}"

    unit, rest = _take_unit(re.sub(r"^\s*-\s*(?=[a-z])", "", text))  # "2-inch piece"
    m = PACKAGE_NEXT.match(rest)
    if m and unit in ("oz", "g", "ml", "lb", "kg", "l"):  # "10 1/2 oz can soup" is one can
        return 1.0, None, UNITS[m.group(1).lower()], f"({number_text} {unit}) {m.group(2)}"
    m = PLUS_MORE.match(rest)
    if m and unit in VOL and UNITS.get(m.group(2).lower()) in VOL:  # "1 cup plus 2 tbsp"
        more = (to_number(m.group(1)) or 0) * VOL[UNITS[m.group(2).lower()]]
        return round(qty + more / VOL[unit], 4), None, unit, m.group(3)
    m = DOZEN.match(rest)
    if m and not unit:
        return qty * 12, qty_max * 12 if qty_max else None, "", m.group(1)
    m = GARLIC_CLOVES.match(rest)
    if m and not unit:  # "3 garlic cloves" and "3 cloves garlic" have to add up
        return qty, qty_max, "clove", m.group(1) + m.group(2)
    return qty, qty_max, unit, rest


def _amount_in_words(text):
    """Read "two lemons", "half an onion" or "pinch of salt". Returns (qty, unit, rest)."""
    m = IN_WORDS.match(text)
    if m:
        number, group, joiner, after = m.groups()
        number = number.lower()
        qty = float(WORD_NUMBERS[number] * WORD_NUMBERS.get((group or "").lower(), 1))
        unit, rest = _take_unit(after)
        # "A few leaves" and "half-ripe" aren't amounts, so "a" and "half" need a unit or a joining word.
        if unit or group or joiner or number not in ("a", "an", "half", "quarter"):
            return qty, unit, rest
        return None, "", text
    unit, rest = _take_unit(text)
    if unit in IMPLIED_ONE:
        return 1.0, unit, rest
    return None, "", text


def _amount_first(text):
    """Turn "Flour, 2 cups (240 g)" into "2 cups Flour (240 g)". A line that isn't like that comes back unchanged."""
    m = AT_THE_END.match(text)
    if m:
        food, number, after = m.group(1).strip(), m.group(2), m.group(3)
        measure = MEASURE_PHRASE.match(after)
        if not after or (measure and measure.group().strip()):
            said = measure.group().strip() if measure else ""
            return re.sub(
                r"\s+", " ", f"{number} {said} {food} {after[len(measure.group()) :] if measure else ''}"
            ).strip()
    m = AT_THE_END_BARE.match(text)
    if m and UNITS.get(m.group(3).lower()) in (*VOL, *WEIGHT):
        return f"{m.group(2)} {m.group(3)} {m.group(1).strip()}"
    return text


def parse(line):
    """Split one ingredient line. See the top of this file for what comes back."""
    original = re.sub(r"\s+", " ", str(line)[:LONGEST]).strip(" \t-•*▢☐□·")
    text = normalise_fractions(original)
    text = re.sub(r"(?<=\d)\s?fl\.?\s?oz\b", " fl oz", text, flags=re.I)  # "500ml/17fl oz stock"
    text = ABOUT.sub("", text)
    text = SIZE_BEHIND_WORD.sub(lambda m: str(WORD_NUMBERS[m.group(1).lower()]) + " ", text)
    text = _amount_first(re.sub(r"^(\d+),\s+(?=\d+(?:\.\d+)?\s*-?\s*(?:oz|ounce|g|ml|lb)\b)", r"\1 ", text))
    qty, qty_max, unit, rest = None, None, "", text
    m = QTY.match(text)
    first = to_number(m.group(1)) if m else None
    if first is not None:
        last = to_number(m.group(2)) if m.group(2) else None
        qty, qty_max, unit, rest = _after_number(first, last, text[m.end() :], m.group(1))
    elif not m:
        qty, unit, rest = _amount_in_words(text)
    rest = re.sub(rf"^\s*/\s*({NUMBER}\s*[A-Za-z]+)\b", r"(\1)", rest)  # "2 cups/250 g flour"
    rest = re.sub(r"^\s*of\s+", "", rest).strip()
    if qty is not None:  # "half of a jalapeño" is ½ jalapeño
        rest = re.sub(r"^(?:an?|the)\s+(?=[A-Za-z])", "", rest)
    if qty_max is not None and qty_max <= qty:  # "4-3 eggs" isn't a range
        qty_max = None
    alt_qty, alt_unit = _other_measure(rest, qty, unit, qty_max)
    fruit = JUICE_OF.match(rest) if qty is None else None
    if fruit:
        word = fruit.group(1).lower()
        alt_qty, alt_unit = float(WORD_NUMBERS.get(word) or to_number(word) or 1), ""
    return {
        "original": original,
        "qty": qty,
        "qty_max": qty_max,
        "unit": unit,
        "rest": rest or original,
        "alt_qty": alt_qty,
        "alt_unit": alt_unit,
        "about": fruit.group(2) if fruit else "",
    }


def _other_measure(rest, qty, unit, qty_max=None):
    """The amount in brackets, as (amount, unit): "(about 2 cups)" gives (2, "cup"). (None, "") if there is none.

    One right behind the number is the size of each: "2 (6-ounce) fillets" is 12 ounces. One further on is the size
    of everything together, unless it says "each": "3 chicken breasts (about 1 1/2 lb)". So is the one behind "3 to 4": nobody
    knows how many, so the weight is what counts.
    """
    for found in re.finditer(r"\(([^()]*)\)", rest):
        for piece in re.split(r"[/;,]", found.group(1).replace("1/", "1\u2044")):
            m = MEASURE.match(piece.replace("\u2044", "/").strip())
            other = _take_unit(m.group(3))[0] if m else ""
            if other not in VOL and other not in WEIGHT or other == unit:
                continue
            amount = to_number(m.group(1))
            if amount is None:
                continue
            counted = unit not in VOL and unit not in WEIGHT  # not for "1 1/2 cups (180 g) flour"
            each = (found.start() == 0 and counted and not qty_max) or re.search(
                r"\beach\b", m.group(4) or ""
            )
            return round(amount * (qty if each and qty else 1), 4), other
    return None, ""


def _outside_brackets(text, pattern):
    """Split a text at the matches of a pattern, but not inside brackets."""
    pieces, start = [], 0
    for m in pattern.finditer(text):
        before = text[: m.start()]
        if before.count("(") > before.count(")") or m.start() < start:
            continue
        pieces.append(text[start : m.start()])
        start = m.end()
    return [*pieces, text[start:]]


def is_heading(line, following=""):
    """The heading in "For the sauce:" or "# Sauce", which starts a group. None for an ordinary line.

    following: the next line. Some sites write their headings without a colon, "For the sauce" or "Topping", and then
               it takes an ingredient behind it to be sure.
    """
    text = line.strip()
    if text.startswith("#") and not re.match(r"#\s*\d", text):  # "# 2 can" is a size
        return text.lstrip("# ").rstrip(": ")
    if text.endswith(":") and len(text) < 70 and not re.match(r"[\d½¼¾⅓⅔]", text):
        return text.rstrip(": ")
    if following.strip() and BARE_HEADING.match(text):
        return text
    return None


def parse_block(lines, vocab):
    """Read a whole list of ingredients.

    lines: text, or {"section": ..., "text": ...} from an import. Heading lines start a new group.
    vocab: the Vocab that says which standard food each line is.

    Returns one dict per line: everything from parse(), plus section, name, part (""), food_id, food and tag, and
    "more" with a dict of the same kind for each further food in the line. food_id and food are None when the food
    isn't in the dictionary; tag is then the name it will get there, or None if it doesn't look like a food.
    """
    rows, given = [], ""
    for line in lines:
        if isinstance(line, dict):
            given = str(line.get("section", given) or "")
            line = line.get("text") or line.get("original") or ""
        if str(line or "").strip():
            rows.append((given, str(line).strip()[:LONGEST]))
    out, section, before = [], "", None
    for place, (given, line) in enumerate(rows):
        if given != before:  # otherwise a heading among the lines still holds
            section = before = given
        heading = is_heading(line, rows[place + 1][1] if place + 1 < len(rows) else "")
        if heading is not None:
            section = heading
            continue
        item = read_line(line, vocab)
        if item["original"]:  # otherwise it was just a dash or bullet
            out.append({**item, "section": section})
    return out


# What stands on a line of its own above the ingredients that come from there or are for that
PLAIN_HEADING = re.compile(
    r"^(?:pantry|dairy|produce|meat|refrigerator|fridge|freezer|spices|sauce|salad|dough|filling|topping|glaze|frosting|icing|dressing|"
    r"marinade|meatballs?|crust|batter|base|slaw|salsa|rub|gravy|soup|(?:the )?(?:remaining|other) ingredients|[\w ]{2,25} version)$",
    re.I,
)
# These often have no amount, so a line with only that is an ingredient
WITHOUT_AMOUNT = re.compile(
    r"\b(?:salt|pepper|oil|spray|water|butter|parsley|cilantro|basil|chives|mint|dill|sugar|flour|cheese|parmesan|sprinkles|"
    r"(?:sour|heavy|whipped|whipping|ice|fresh|light) cream|wedges|lemons?$|limes?$|ice|sesame|paprika|seasoning|vinegar|broth|stock|optional|garnish|serving|taste|needed|leaves|seeds)\b",
    re.I,
)


def _same_word(heading, line):
    """Whether a line has the word of a heading in it, also when only one of them is plural."""
    word = heading.lower().rstrip("s")
    return bool(re.search(rf"\b{re.escape(word)}", line.lower()))


def heading_places(rows, step_names):
    """Which lines of a list are headings, although nothing marks them as such: "Chicken" above "2 lb chicken thighs".

    Some sites print them without a colon. Such a line is taken for a heading only if

        it is a common one ("Sauce", "Pantry") or a part of the method is called the same ("Beans" and "Beans method"), or
        the list begins with one, there are more, and each has at least two lines with an amount below it

    rows:       [{"section", "text"}]. Lines that are under a heading already are left alone.
    step_names: what the parts of the method are called

    Returns their places as a set.
    """
    texts = [row["text"].strip() for row in rows]
    free = [not row.get("section") for row in rows]  # not under a heading yet
    if sum(free) < 4:
        return set()
    parts = {
        re.sub(r"\W+|\b(?:method|directions|instructions|for|to|make|the)\b", " ", name.lower()).strip()
        for name in step_names
    }
    amount = [bool(re.search(r"[\d½¼¾⅓⅔⅛]", text)) for text in texts]
    possible = [
        place
        for place, text in enumerate(texts[:-1])
        if free[place]
        and not amount[place]
        and amount[place + 1]
        and len(text.split()) <= 5
        and text[:1].isupper()
        and not re.search(r"[,;()]", text)
        and (not WITHOUT_AMOUNT.search(text) or text.isupper())
    ]
    sure = {
        place
        for place in possible
        if PLAIN_HEADING.match(texts[place])
        or re.sub(r"\W+", " ", texts[place].lower()).strip() in parts - {""}
    }
    ends = [*possible[1:], sum(free) if free == sorted(free, reverse=True) else len(texts)]
    # "Rice" above "1 cup rice", or a name of several words such as "Pulled pork". "Olive oil" alone is just an ingredient.
    named = all(
        " " in texts[start]
        or texts[start].isupper()
        or start in sure
        or any(_same_word(texts[start], text) for text in texts[start + 1 : end])
        for start, end in zip(possible, ends, strict=False)
    )
    full = named and all(sum(amount[start:end]) >= 2 for start, end in zip(possible, ends, strict=False))
    others = [
        place
        for place, text in enumerate(texts)
        if free[place] and not amount[place] and place not in possible and not WITHOUT_AMOUNT.search(text)
    ]
    if len(possible) > 1 and possible[0] == 0 and full and len(others) <= len(possible):
        sure |= set(possible)
    return sure


def find_headings(ingredients, steps):
    """The same list with such lines as the "section" of what is below them. See heading_places()."""
    places = heading_places(ingredients, {step["section"] for step in steps})
    out, section = [], ""
    for place, row in enumerate(ingredients):
        if place in places:
            section = row["text"].strip()
            section = section.capitalize() if section.isupper() else section
        else:
            out.append({**row, "section": row.get("section") or section})
    return out


def part_used(original, food):
    """What a recipe takes of a fruit: "zest", "juice", "zest and juice", or "" when that isn't said or all of it is used.

    The food of "zest of 2 lemons" and "1 tsp lemon zest" is lemon, and this is what is left out by that.
    """
    if not (food or "").strip():
        return ""
    text = str(original).lower()
    if not any(part in text for part in ("zest", "juice", "peel", "rind")):  # as in nearly every line
        return ""
    if food.lower().split()[-1:] in (["juice"], ["zest"], ["peel"]):
        return ""
    before = re.match(
        r"\W*(?:[\d\s/.½¼¾⅓⅔-]*(?:tsp|tbsp|teaspoons?|tablespoons?|cups?)?\.?\s*)?(?:the\s+)?(?:(?:finely|freshly|fresh|grated|squeezed)\s+)*"
        r"(zest|juice|peel|rind)(?:\s*(?:and|&|\+)\s*(zest|juice))?\s+(?:of|from)\b",
        text,
    )
    last = re.escape((food or " ").split()[-1].rstrip("s"))
    behind = re.search(
        rf"\b{last}s?(?:'s|’s)?\s+(zest|juice|peel|rind)\b(?:\s*(?:and|&|\+)\s*(zest|juice)\b)?", text
    )
    found = before or behind
    words = (
        [{"peel": "zest", "rind": "zest"}.get(word, word) for word in found.groups() if word] if found else []
    )
    return " and ".join(dict.fromkeys(words))


def every_food(items):
    """The lines from parse_block() and, behind each, the further foods in it."""
    for item in items:
        yield item
        yield from item["more"]


def read_line(line, vocab):
    """One line with its food or foods. See parse_block()."""
    text = normalise_fractions(str(line)[:LONGEST])
    first, *others = _outside_brackets(text, ANOTHER_AMOUNT)
    if others:  # "1 tbsp sugar + 1/2 tsp salt", but not "1 cup plus 2 tbsp sugar"
        items = [_with_food(parse(piece), vocab, "+") for piece in (first, *others)]
        names = [item["food_id"] for item in items]
        if all(names) and len(set(names)) == len(names):
            items[0].update(original=parse(line)["original"], part="", more=items[1:])
            items[0]["more"] += _instead(items[0], vocab)
            return items[0]

    item = parse(line)
    several = _several(item, vocab)
    if several:
        main, *more = several
        for other in more:
            other["part"] = "&"
        main["more"] = more
        return main
    item = _with_food(item, vocab, "")
    item["more"] = _instead(item, vocab)
    return item


def _with_food(item, vocab, part):
    """Add which food a parsed line is."""
    food = vocab.food_for(item["about"] or item["rest"], item["unit"])
    text = item["about"] or item["rest"]
    name = food["name"] if food else vocab.name_for(text, item["qty"])
    return {
        **item,
        "part": part,
        "name": name,
        "food_id": food["id"] if food else None,
        "food": food["name"] if food else None,
        "tag": food["tag"] if food else vocab.new_tag(name),
        "more": [],
    }


def _several(item, vocab):
    """The foods in "salt and pepper", "1 tsp each cumin, paprika and salt" or "Toppings: salsa, cilantro".

    Every piece has to be a food and nothing else, so "chicken, cooked and shredded" stays one thing. Returns a list
    of items like _with_food() makes, or None when the line has one food.
    """
    text = PURPOSE.sub("", item["rest"])
    # "1 tsp each salt and pepper": the amount is for every one of them
    for_each = EACH.search(text) if item["qty"] is not None else None
    if for_each:
        text = EACH.sub("", text, count=1)
    text = re.sub(r"\([^)]*\)", " ", text)
    text = re.sub(
        r"[,\s]+(?:to taste|as needed|for \w+(?: \w+)?|optional|an? (?:sprinkle|sprinkling|pinch|dash|drizzle|splash|little|bit))\s*$",
        "",
        text,
        flags=re.I,
    )
    joined = r"\s*,\s*(?:and\s+|&\s*)?|\s+(?:and|&|\+)\s+"
    # "Salt and pepper" is an entry of its own in the dictionary. Anything else is cut at commas and "and".
    foods = vocab.exactly(text)
    if foods is None:
        pieces = [piece for piece in re.split(joined, text) if piece.strip()]
        if len(pieces) < 2 or (item["qty"] is not None and not for_each and "," in text):
            return None
        found = [vocab.exactly(piece) for piece in pieces]
        if any(one is None for one in found):
            return None
        foods = [food for one in found for food in one]
    # The same food twice is one food said in two ways
    if len(foods) < 2 or len({food["id"] for food in foods}) < len(foods):
        return None
    out = []
    for place, food in enumerate(foods):
        amount = {} if place == 0 or for_each else {"qty": None, "qty_max": None, "unit": ""}
        out.append(
            {
                **item,
                **amount,
                "part": "",
                "name": food["name"],
                "food_id": food["id"],
                "food": food["name"],
                "tag": food["tag"],
                "more": [],
            }
        )
    return out


def _instead(item, vocab):
    """The foods a line offers to use instead: "olive oil or avocado oil", "butter (or margarine)"."""
    out = []
    for m in re.finditer(r"\bor\b\s+([^,(;)]+)", item["rest"], re.I):
        food = vocab.at_the_end(re.sub(rf"^\s*{NUMBER}\s*", "", m.group(1)))
        if food and food["tag"] and food["id"] not in {item["food_id"], *(other["food_id"] for other in out)}:
            values = {"name": food["name"], "food_id": food["id"], "food": food["name"], "tag": food["tag"]}
            nothing = {"qty": None, "qty_max": None, "unit": "", "alt_qty": None, "alt_unit": ""}
            out.append({**item, **nothing, **values, "rest": m.group(1).strip(), "part": "or", "more": []})
    return out


# --- adding up -----------------------------------------------------------------------------------


def _dimension(unit):
    """What a unit measures. Amounts can only be added within the same one."""
    if unit in VOL:
        return "volume"
    if unit in WEIGHT:
        return "weight"
    return "count:" + unit  # two cans and three bunches don't add up


def add_amounts(amounts, qty, unit):
    """Add an amount to a list of {"qty", "unit"}, changing the list.

    Cups and tablespoons are added together. Cups and grams are kept side by side, because turning one into
    the other would need to know how heavy the food is.
    """
    if qty is None:
        return amounts
    for amount in amounts:
        if _dimension(amount["unit"]) != _dimension(unit):
            continue
        if amount["unit"] == unit:
            amount["qty"] += qty
        else:
            size = VOL if unit in VOL else WEIGHT
            # Keep the larger of the two units, so 1 tbsp + 1/4 cup stays readable.
            larger = max(amount["unit"], unit, key=size.__getitem__)
            total = amount["qty"] * size[amount["unit"]] + qty * size[unit]
            amount["qty"], amount["unit"] = total / size[larger], larger
        return amounts
    amounts.append({"qty": qty, "unit": unit})
    return amounts


def tidy(amounts):
    """Move each amount to a sensible unit: 16 tbsp becomes 1 cup, 0.06 cup 1 tbsp, 1500 g 1.5 kg."""
    out = []
    for amount in amounts:
        qty, unit = amount["qty"], amount["unit"]
        if unit in ("tsp", "tbsp", "cup"):
            teaspoons = qty * {"tsp": 1, "tbsp": 3, "cup": 48}[unit]
            # Just under the limits, because converted amounts carry small rounding errors.
            if teaspoons >= 11.99:
                qty, unit = teaspoons / 48, "cup"
            elif teaspoons >= 2.99:
                qty, unit = teaspoons / 3, "tbsp"
            else:
                qty, unit = teaspoons, "tsp"
        elif unit in ("g", "ml") and qty >= 1000:
            qty, unit = qty / 1000, {"g": "kg", "ml": "l"}[unit]
        elif unit == "oz" and qty >= 16:
            qty, unit = qty / 16, "lb"
        out.append({"qty": round(qty, 3), "unit": unit})
    return out
