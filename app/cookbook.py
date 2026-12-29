"""Finds the recipes in the lines of a document, which can hold one or a whole cookbook.

recipes_of()  the recipes in a file that files.py opened. A web page that was printed holds one, with menus and comments around it.
recipes_in()  cuts lines at the titles of the recipes: above each heading "Ingredients", or where the letters are as large
              as those of the other titles
as_text()     the lines of one recipe in an order and form that the reader of plain text in importer.py understands
"""

import re
from dataclasses import replace
from statistics import median

from . import importer
from .layout import UNITS, Line, Photo
from .page import INGREDIENTS_HEADING, METHOD_HEADING, NOTES_TITLE


def _is_amount(text):
    """Whether a line reads like an ingredient."""
    text = re.sub(r"^[•▢☐□*·–-]\s*", "", text)
    if re.search(
        r"\b(?:calories|kcal|(?:total |saturated |trans )?fat|carb\w*|proteins?|sodium|cholesterol|fiber|sugars)\W*(?:\d+%)?$",
        text,
        re.I,
    ):
        return False  # from the nutrition
    named = re.sub(rf"\b{UNITS}\b", "", text, flags=re.I)  # "2 g" under "Total fat" is an amount of nothing
    return importer.looks_like_ingredient(text) and bool(
        re.search(r"[^\W\d_]{2}|[\u3040-\u9fff\uac00-\ud7a3]", named)
    )


def _is_long(text):
    """Whether a line reads like part of a method."""
    return len(text) > 60 or bool(re.match(r"^\(?\d{1,2}[.)]\s+[A-Z]", text))


def _is_ingredients_heading(line):
    """Whether a line is the heading "Ingredients", in any language."""
    return bool(INGREDIENTS_HEADING.match(line.text)) and len(line.text) < 45 and not _is_amount(line.text)


def _starts(lines):
    """Where the recipes of a document begin: the places of their titles."""
    known = [place for place, line in enumerate(lines) if _is_ingredients_heading(line)]
    starts: list[int] = []
    last = -1
    if len(known) > 1:
        for place in known:
            between = lines[last + 1 : place]
            cooked = [
                n for n, line in enumerate(between) if METHOD_HEADING.match(line.text) or _is_long(line.text)
            ]
            if starts and not cooked:  # "Ingredients" again for the sauce of the same recipe
                last = place
                continue
            starts.append(_title_before(lines, max(last + 1, starts[-1] + 1 if starts else 0), place))
            last = place
        if len(starts) > 1:  # what stands above the first recipe can be the title of the whole book
            size = median(lines[start].size for start in starts[1:])
            alike = [
                n
                for n in range(starts[0], known[0])
                if lines[n].heading and abs(lines[n].size - size) < 0.05 * size
            ]
            starts[0] = alike[-1] if alike else starts[0]
        return sorted(set(starts))
    large = [line.size for line in lines if line.heading and line.size >= 1.3 and line.text]
    for size in sorted(set(large), reverse=True):
        titles = [n for n, line in enumerate(lines) if line.heading and abs(line.size - size) <= 0.06 * size]
        whole = []
        for title, end in zip(titles, [*titles[1:], len(lines)], strict=True):
            inside = lines[title + 1 : end]
            if sum(_is_amount(line.text) for line in inside) >= 2 and any(
                _is_long(line.text) for line in inside
            ):
                whole.append(title)
        if len(whole) > 1:
            return whole
    return starts


def _title_before(lines, first, end):
    """The place of the title above the heading "Ingredients" at `end`. Nothing before `first` belongs to this recipe."""
    here = [n for n in range(first, end) if lines[n].text]
    if not here:
        return end
    large = [
        n
        for n in here
        if lines[n].heading
        and not METHOD_HEADING.match(lines[n].text)
        and not NOTES_TITLE.match(lines[n].text)
    ]
    if large:
        size = max(lines[n].size for n in large)
        if size >= 1.1 or len(large) == 1:
            return [n for n in large if lines[n].size >= 0.97 * size][-1 if first else 0]
    after = [
        n
        for n in here
        if _is_long(lines[n].text) or lines[n].text.endswith((".", "!")) or _is_amount(lines[n].text)
    ]
    if first == 0:
        return here[0]
    # The first short line after the last sentence of the recipe before it, if there is room above it
    short = [n for n in here if n > max(after, default=first - 1)]
    apart = [n for n in short if lines[n].blank]
    return (apart or short or here)[0]


def _is_recipe(lines):
    """Whether there are both ingredients and something of a method in some lines."""
    return sum(_is_amount(line.text) for line in lines) >= 2 and any(_is_long(line.text) for line in lines)


def _whole(lines, starts):
    """The starts that begin a whole recipe. "Ingredients you'll need", in the introduction, doesn't."""
    if not starts:
        return []
    out: list[int] = []
    unfinished = None
    for start, end in zip(starts, [*starts[1:], len(lines)], strict=True):
        if _is_recipe(lines[start:end]):
            out.append(start if unfinished is None else unfinished)
            unfinished = None
        elif not out and unfinished is None:
            unfinished = start  # what comes before the first whole one belongs to it
    return out


def recipes_of(found):
    """The recipes in a file that was opened, each as a list of lines."""
    return _of_web_page(found) if found.printed else recipes_in(found.lines)


# Headings after which a web page goes on with other things
JUNK = re.compile(
    r"^\W*(?:\d+\s+)?(?:(?:reader |recent )?(?:comments?|reviews?|responses?|interactions?|ratings?)\b|leave a|related|recommended|"
    r"more (?:recipes|from|like|great|about)|other\b.{0,30}recipes|you (?:may|might)(?: also)?|newsletter|subscribe|sign up|"
    r"join (?:the|our)|share\b|about (?:the author|me)|did you (?:make|try)|tags?\b|filed under|pin (?:it|this)|similar|"
    r"get inspired|latest|popular|trending|copyright|©|all rights|follow (?:us|me)|privacy|log ?in|kommentare?|commentaires?|"
    r"comentarios?|reacties|[äa]hnliche|weitere rezepte|das k[öo]nnte)",
    re.I,
)


def _before_junk(lines):
    """The lines up to where the page goes on with comments and other recipes, which is only looked for after the method."""
    cooking = next((n for n, line in enumerate(lines) if METHOD_HEADING.match(line.text)), len(lines))
    for n in range(cooking + 2, len(lines)):
        if len(lines[n].text) < 60 and JUNK.match(lines[n].text) and (lines[n].heading or lines[n].blank):
            return lines[:n]
    return lines


def _of_web_page(found):
    """The one recipe of a page that was printed from a browser, without the menus and comments around it."""
    lines = found.lines
    starts = sorted({0, *_starts(lines)})
    parts = [lines[start:end] for start, end in zip(starts, [*starts[1:], len(lines)], strict=True)]
    known = [place for place, line in enumerate(lines) if _is_ingredients_heading(line)]
    parts += [lines[place:] for place in known] + [lines]

    def quality(part):
        """How much of a recipe is in a part, and how little of anything else."""
        read = importer.read_text(as_text(_copy(part)))
        amounts = sum(_is_amount(row["text"]) for row in read["ingredients"])
        cooking = sum(len(row["text"].split()) for row in read["steps"] if COOKING.match(row["text"]))
        others = len(read["ingredients"]) - amounts + max(0, len(read["steps"]) - 15)
        return 3 * min(amounts, 10) + min(cooking, 120) / 6 - min(others, 40) / 2 - len(part) / 100

    best = max(map(_before_junk, parts), key=quality)
    title = _web_title(found)
    if not title and (place := title_of(lines)) is not None:
        title = lines[place].text
    if title:
        best = [Line(title, 3.0, True, True), *(line for line in best if line.text != title)]
    photo = next((line for line in lines if isinstance(line, Photo)), None)
    return [best if photo is None or any(isinstance(line, Photo) for line in best) else [photo, *best]]


def _copy(lines):
    """Lines that can be changed without changing these."""
    return [replace(line) for line in lines]


def _web_title(found):
    """The name of the dish on a printed page: the heading that says the same as the title of the page."""
    words = lambda text: set(re.findall(r"\w{2,}", text.lower()))
    wanted = words(found.title)
    if not wanted:
        return ""
    headings = [
        line.text
        for line in found.lines[:80]
        if line.heading and len(words(line.text)) > 1 or line.size > 1.5
    ]
    alike = [text for text in headings if words(text) and len(words(text) & wanted) >= 0.7 * len(words(text))]
    return (
        max(alike, key=lambda text: len(words(text) & wanted), default="")
        or re.split(r"\s+[|–—-]\s+", found.title)[0]
    )


def recipes_in(lines):
    """Cut the lines of a document into recipes. One that holds a single recipe gives one list with everything."""
    starts = _whole(lines, _starts(lines))
    if len(starts) < 2:
        return [lines] if any(line.text for line in lines) else []
    out = [lines[start:end] for start, end in zip(starts, [*starts[1:], len(lines)], strict=True)]
    before = [line for line in lines[: starts[0]] if isinstance(line, Photo)]
    out[0] = before[-1:] + out[0]
    for this, following in zip(out, out[1:], strict=False):
        # A photo at the end of a recipe that has one already, or on a page after it, goes with the next recipe
        tail = []
        while this and isinstance(this[-1], Photo):
            tail.insert(0, this.pop())
        has_one = any(isinstance(line, Photo) for line in this)
        page = next((line.page for line in reversed(this) if line.text), 0)
        for photo in tail:
            if has_one or photo.page != page:
                following.insert(0, photo)
            else:
                this.append(photo)
    return out


def title_of(lines):
    """The place of a recipe's title among its lines, or None if nothing stands out."""
    end = next(
        (
            n
            for n, line in enumerate(lines)
            if _is_ingredients_heading(line) or METHOD_HEADING.match(line.text) or _is_amount(line.text)
        ),
        len(lines),
    )
    top = [n for n in range(end) if lines[n].text and re.search(r"[^\W\d_]{3}", lines[n].text)]
    large = [n for n in top if lines[n].heading and lines[n].size >= 1.25]
    if large:
        return max(large, key=lambda n: (lines[n].size, -n))
    marked = [n for n in top if lines[n].heading]
    if not marked and len(top) > 1 and lines[top[0]].text.isupper() and not lines[top[1]].text.isupper():
        if len(lines[top[1]].text) < 80 and not lines[top[1]].text.endswith("."):
            return top[1]  # "WEEKNIGHT DINNERS" above the name of the dish
    return marked[0] if marked else top[0] if top else None


def _amounts_first(lines):
    """Lists that say "flour 2 cups" the other way around, as "2 cups flour"."""
    behind = re.compile(
        rf"^((?:[•*-]\s*)?)([^\d½¼¾⅓⅔⅛]{{3,60}}?)[\s:,–-]+([\d½¼¾⅓⅔⅛][\d½¼¾⅓⅔⅛\s/.,–-]*\s*{UNITS}?\.?)$", re.I
    )
    start = 0
    while start < len(lines):
        end = start
        while (
            end < len(lines)
            and behind.match(lines[end].text)
            and not re.match(r"(?:serves|makes|yield|step|page|servings)\b", lines[end].text, re.I)
        ):
            end += 1
        if end - start >= 3:
            for line in lines[start:end]:
                line.text = behind.sub(
                    lambda m: f"{m.group(1)}{m.group(3).strip()} {m.group(2).strip()}", line.text
                )
        start = end + 1


def _number_steps(lines):
    """Give the numbers of steps a dot: "1 Heat the oven", "2 Warm the oil". Only when they count up."""
    wanted, found = 1, []
    for line in lines:
        number = re.match(r"^(\d{1,2})\s+(?=[A-Z][\w’']+[ ,])", line.text)
        if number and int(number.group(1)) == wanted:
            found.append(line)
            wanted += 1
    if len(found) > 1 and sum(len(line.text) > 45 for line in found) >= len(found) / 2:
        for line in found:
            line.text = re.sub(r"^(\d+)", r"\1.", line.text)


COOKING = re.compile(
    r"^(?:\W*\d{0,2}[.):]?\s*)(?:(?:meanwhile|then|next|first|finally|once|when|while|after|in|on|using|with|to|for|combine|"
    r"lightly|gently|carefully|slowly|quickly|thoroughly|evenly|if)\b[^.]{0,90}?[ ,])?"
    r"(?:pre-?heat|heat|add|mix|stir|whisk|beat|cook|bake|roast|grill|fry|saut[ée]|simmer|boil|bring|place|put|pour|combine|"
    r"season|sprinkle|serve|melt|warm|cut|chop|slice|dice|peel|drain|rinse|toss|fold|knead|roll|spread|brush|line|grease|"
    r"spray|arrange|transfer|remove|reduce|let|leave|chill|cover|blend|process|puree|cream|sift|divide|shape|form|brown|sear|"
    r"soak|marinate|marinade|toast|garnish|top|drizzle|set|turn|lower|raise|make|prepare|dissolve|strain|mash|crush|wash|pat|"
    r"rub|coat|dip|dredge|assemble|layer|cool|refrigerate|freeze|microwave|scoop|drop|press|pull|shred|squeeze|wrap|thread|"
    r"return|continue|start|begin|use|fill|stuff|steam|poach|broil|deglaze|scrape|swirl|scatter|adjust|taste|check)\b",
    re.I,
)


def _method_last(lines, first):
    """Move the ingredients in front of the method where a page has them the other way around, without a heading.

    first: the place after the title
    """
    if any(METHOD_HEADING.match(line.text) for line in lines):
        return lines
    start = next((n for n, line in enumerate(lines) if n >= first and _is_ingredients_heading(line)), None)
    if start is None:
        amounts = [n for n, line in enumerate(lines) if n >= first and _is_amount(line.text)]
        if len(amounts) < 3:
            return lines
        start = amounts[0]
    steps = next(
        (n for n in range(first, start) if len(lines[n].text) > 45 and COOKING.match(lines[n].text)), None
    )
    if steps is None or any(_is_long(line.text) and not _is_amount(line.text) for line in lines[start:]):
        return lines
    heading = Line("Method", heading=True, blank=True)
    return [*lines[:steps], *lines[start:], heading, *lines[steps:start]]


def as_text(lines):
    """The lines of one recipe as text for the reader of plain text: the title first, headings with a colon."""
    lines = [line for line in lines if line.text]
    _amounts_first(lines)
    _number_steps(lines)
    place = title_of(lines)
    lines = _method_last(lines, place + 1 if place is not None else 0)
    out = []
    if place is not None:
        out.append(lines[place].text)
        # Small print above the title, such as the chapter, isn't part of the recipe. An introduction is.
        out += [line.text for line in lines[:place] if len(line.text) > 60]
    started = False
    rest = lines[place + 1 if place is not None else 0 :]
    for number, line in enumerate(rest):
        text = line.text
        known = INGREDIENTS_HEADING.match(text) or METHOD_HEADING.match(text) or NOTES_TITLE.match(text)
        following = next((other.text for other in rest[number + 1 :]), "")
        started = started or bool(known) or _is_amount(text) or _is_amount(following)
        if (
            line.heading
            and started
            and not known
            and not re.search(r"[:.!?]$", text)
            and not _is_amount(text)
        ):
            text += ":"
        if line.blank and out:
            out.append("")
        out.append(text)
    return "\n".join(out)
