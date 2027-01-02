"""Small helpers that turn what a site publishes into plain text, minutes and numbers. Used by all readers."""

import html as htmllib
import re

from bs4 import BeautifulSoup

from .ingredients import normalise_fractions

BULLETS = re.compile(r"^[▢☐□•·*\-\s]+")


# "Â½" and "â€™": UTF-8 that was read as something else
GARBLED = re.compile("[\u00c2\u00c3][\u0080-\u00bf]|\u00e2[\u20ac\u0080]")


def _repair(text):
    """Undo the mistake of a site that saved its text in the wrong alphabet: "1Â¼ cups" is "1¼ cups"."""
    for alphabet in ("cp1252", "latin-1"):
        try:
            return text.encode(alphabet).decode("utf-8")
        except UnicodeError:
            continue
    # Only part of it is wrong
    text = re.sub("\u00c2(?=[\u00a0-\u00bf])", "", text)
    for wrong, right in (
        ("\u00e2\u20ac\u2122", "’"),
        ("\u00e2\u20ac\u0153", "“"),
        ("\u00e2\u20ac\u201c", "–"),
    ):
        text = text.replace(wrong, right)
    return text


def clean(value):
    """Any value as plain text on one line, without markup.

    Sites put all sorts of things where text belongs: lists, objects such as {"@type": "Person", "name": "Sam"},
    HTML, and entities that were escaped twice ("&amp;amp;").
    """
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, list):
        return clean(value[0]) if value else ""
    if isinstance(value, dict):
        return clean(value.get("text") or value.get("name") or value.get("@value"))
    text = htmllib.unescape(htmllib.unescape(str(value)))
    text = _repair(text) if GARBLED.search(text) else text
    if re.search(r"<[a-zA-Z/!]", text):  # not for "cook for < 5 minutes"
        text = BeautifulSoup(text, "lxml").get_text(" ")
    text = re.sub(r"[\u200b\ufeff\x00]", "", text)  # invisible characters
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"\s+([,.;:)])", r"\1", text)  # "salt , pepper", left behind by removed tags


ISO_DURATION = re.compile(
    r"^-?P(?:\d+Y)?(?:\d+M)?(?:(\d+(?:\.\d+)?)D)?"
    r"(?:T(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?)?$",
    re.I,
)
WRITTEN_DURATION = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(?:(d(?:ays?)?|tagen?|jours?|dagen)|(h(?:ours?|rs?|r)?|heures?|horas?|std|stunden?|ore|uur|uren|tim(?:mar|mer|e)?)|"
    r"m(?:in(?:ut\w*)?s?)?)(?![^\W\d])"
)


LONGEST = 60 * 24 * 60  # 60 days. Some sites publish nonsense, such as the date as a number


LONGEST_FACT = 300  # characters that are looked at for a time or a number of servings


def minutes(value):
    """A length of time as whole minutes, or None. Reads "PT1H30M", "1 hr 30 min", "90 minutes" and 90."""
    found = _minutes(value)
    return found if found and 0 < found <= LONGEST else None


def _minutes(value):
    """The same, without checking whether it can be true."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value) or None
    text = clean(value)[:LONGEST_FACT]
    if re.match(r"PT(?:\d*H)?(?:\d*M)?(?:\d*S)?$", text, re.I):  # "PTH25MS": the site left out the zeros
        text = re.sub(r"(?<=[THM])(?=[HMS])", "0", text.upper())
    iso = ISO_DURATION.match(text)
    if iso:
        days, hours, mins, seconds = (float(part or 0) for part in iso.groups())
        return int(days * 1440 + hours * 60 + mins + seconds / 60) or None
    total = 0.0
    for number, days, hours in WRITTEN_DURATION.findall(normalise_fractions(text.lower())):
        total += float(number.replace(",", ".")) * (1440 if days else 60 if hours else 1)
    return int(total) or None


# "3 cups (serves 6)", "5 cups (about 120 to 160 crackers)": what stands behind a measure says more than the measure
BEHIND_A_MEASURE = re.compile(
    r"^\D{0,12}[\d.,/]+\s*(?:cups?|quarts?|pints?|gallons?|oz|ounces?|lbs?|pounds?|g|grams?|kg|ml|l|lit(?:er|re)s?|cl|dl)\b[^(]*"
    r"\(\s*(?:about |approx\w*\.? |makes |serves |or |for )*(\d+)\b(?!\s*(?:-|–|to)?\s*[\d.,/]*\s*"
    r"(?:cups?|quarts?|pints?|gallons?|oz|ounces?|lbs?|pounds?|g|grams?|kg|ml|l|lit(?:er|re)s?|cl|dl|tbsp|tsp|tablespoons?|teaspoons?|inch|cm)\b)",
    re.I,
)
# "1 loaf (8 slices)", "1 slice = 12 pieces"
PIECES_OF_ONE = re.compile(
    r"[(=,:]\s*(?:about |approx\w*\.? |makes |or )?(\d+)\s*(?:-\s*\d+\s*)?(?:slices?|pieces?|servings?|portions?|bars|squares|wedges)\b",
    re.I,
)


def servings(value):
    """How much a recipe makes, as (number, text).

    The text is empty when it adds nothing: "4 servings" gives (4, ""), "24 cookies" gives (24, "24 cookies").
    Sites often give both, such as ["4", "4 servings"]; the one that mentions servings is preferred.
    """
    values = value if isinstance(value, list) else [value]
    texts = [
        clean(
            f"{item['value']} {item.get('unitText') or ''}"
            if isinstance(item, dict) and item.get("value")
            else item
        )
        for item in values
    ]
    texts = [re.sub(r"\s*\b(?:undefined|null|nan)\b", "", text[:LONGEST_FACT], flags=re.I) for text in texts]
    texts = [text for text in texts if text]
    # ["2", "2 dozen"]: the first of these says less than half
    texts.sort(
        key=lambda text: not re.search(r"serv|people|portion|\bdozen\b", text, re.I)
        and not PIECES_OF_ONE.search(text)
    )
    for text in texts:
        number = re.search(r"\d+(?:\.\d+)?", text)
        if number and 0 < float(number.group()) < 1000:
            words = next((other for other in texts if re.search(r"[^\W\d]", other)), "")
            if not words and re.fullmatch(r"\d+\s*(?:-|–|to)\s*\d+", text):  # "8-10"
                words = f"{text} servings"
            says_nothing_new = re.search(r"^\D*\d+\s*(servings?|people|portions?)?$", words, re.I)
            count = float(number.group())
            if re.match(r"(?:\s*(?:-|–|to)\s*\d+)?\s*dozen\b", text[number.end() :], re.I):
                count *= 12
            elif better := BEHIND_A_MEASURE.match(text):
                count = float(better.group(1))
            elif count <= 3 and (pieces := PIECES_OF_ONE.search(text)):
                count = float(pieces.group(1))
            return count, "" if says_nothing_new else words[:80]
    return None, texts[0][:80] if texts else ""


def strip_number(text):
    """Take "1." or "Step 2:" off the start of a step. Leaves "1.5 hours later" alone."""
    return re.sub(r"^\s*(?:step\s*)?\d{1,2}\s*[.):](?:\s+(?=\S)|(?=[^\s\d]))", "", text, flags=re.I).strip()


def split_steps(text):
    """Split a method that came as one block: at line breaks, else at "1." and "2.", else every few sentences."""
    text = text.strip()
    parts = [part for part in text.splitlines() if part.strip()]
    if len(parts) < 2:
        numbered = r"(?:(?<=\s)|^)(?:step\s*)?\d{1,2}[.):]\s+(?=[A-Z])"
        parts = [part for part in re.split(numbered, text, flags=re.I) if part.strip()]
    if len(parts) < 2 and len(text) > 240:
        parts = []
        for sentence in re.split(r"(?<=[.!])\s+(?=[A-Z])", text):
            if parts and len(parts[-1]) < 160:  # keep short sentences together
                parts[-1] += " " + sentence
            else:
                parts.append(sentence)
    return [strip_number(part) for part in parts]


def rows_of(texts, section=""):
    """Texts as ingredient or step rows, without the empty ones."""
    return [{"section": section, "text": text} for text in texts if text]


def words_of(value):
    """Labels, whether they come as a list or as "easy, dinner; quick"."""
    out = []
    for item in value if isinstance(value, list) else [value]:
        out += [word.strip() for word in re.split(r"[,;|]", clean(item)) if word.strip()]
    return out


# --- how long a method takes ----------------------------------------------------------------------

LENGTH = re.compile(
    r"((?:\d+\s+)?\d+/\d+|\d+(?:\.\d+)?|half an|an?|one|two|three)\s*(?:(?:-|–|to|or)\s*(\d+(?:\.\d+)?)\s*)?(?:more |full |additional )?"
    r"(minutes?|mins?|hours?|hrs?)\b",
    re.I,
)
IN_WORDS = {"half an": 0.5, "a": 1, "an": 1, "one": 1, "two": 2, "three": 3}
# Sentences about keeping it, or about doing something meanwhile, rather than about making it
NOT_MAKING = re.compile(
    r"\b(?:stor(?:e|ed|age)|leftovers?|keeps?|every|ahead|reheat|optional(?:ly)?|within|"
    r"up to (?:\d+|an?|one|two|three) (?:days?|hours?|weeks?|months?))\b",
    re.I,
)
PART_OF_IT = re.compile(r"\b(?:after|last|final|first|about half|remaining)\s*(?:about )?$", re.I)


def _as_number(text):
    """ "1 1/2", "half an" or "20" as a number."""
    if text.lower() in IN_WORDS:
        return IN_WORDS[text.lower()]
    whole, _, part = text.rpartition(" ")
    if "/" in part:
        above, below = part.split("/")
        return float(whole or 0) + int(above) / (int(below) or 1)
    return float(text)


def minutes_in(steps):
    """What the times named in a method add up to, in minutes: "bake 30 minutes" and "rest 10" are 40."""
    total = 0.0
    for step in steps:
        for sentence in re.split(r"(?<=[.!?;])\s+", normalise_fractions(step["text"])):
            if NOT_MAKING.search(sentence):
                continue
            for found in LENGTH.finditer(sentence):
                if PART_OF_IT.search(sentence[: found.start()]):
                    continue
                number = _as_number(found[1])
                number = (number + float(found[2])) / 2 if found[2] else number
                total += number * (60 if found[3][0].lower() == "h" else 1)
            if re.search(r"\bovernight\b", sentence, re.I):
                total += 480
    return total
