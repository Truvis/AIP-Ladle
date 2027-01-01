"""Puts the words of a page in the order somebody would read them.

A PDF, and a photo after its letters were recognized, is only a lot of words with their places. Cookbooks set ingredients
beside the method, print the chapter on top of every page, and break lines wherever the column ends. This turns such pages
into lines of text that the reader for plain text understands:

    columns()  cuts a page where an empty strip runs down it, so that columns are read one after another
    flow()     puts words on lines, and the lines of one ingredient or sentence together again
    document() does so for all pages, leaves out what is printed on each of them, and finds the titles

Nothing here knows about files. pdf.py and photos.py bring the words, files.py uses the lines.
"""

import re
from dataclasses import dataclass, field
from statistics import median

from .page import INGREDIENTS_HEADING, METHOD_HEADING, NOTES_TITLE


@dataclass
class Word:
    """One word and its box. The unit doesn't matter as long as it is the same for a whole page. y grows downwards."""

    left: float
    top: float
    right: float
    bottom: float
    text: str
    size: float = 0  # of the letters. Without it the height of the box is used.
    bold: bool = False

    def __post_init__(self):
        """Without the size of its letters, take how high the word is."""
        self.size = self.size or self.bottom - self.top


@dataclass
class Line:
    """One line of the text that comes out."""

    text: str
    size: float = 1.0  # compared with the ordinary letters of the document: 2.0 is twice as large
    heading: bool = False  # set apart as a heading: large or bold, or marked as one in the file
    blank: bool = False  # whether there is room above it
    page: int = 0
    words: list = field(default_factory=list, repr=False)


@dataclass
class Photo(Line):
    """The place of a photo between the lines."""

    photo: str = ""


LEADERS = re.compile(
    r"^(?:[.…_·‧]{3,}|[|¦])$"
)  # the dots between "flour" and "2 cups", and lines drawn as letters
UNITS = (
    r"(?:cups?|c|tbsps?|tbs|tablespoons?|tsps?|teaspoons?|oz|ounces?|lbs?|pounds?|g|gr|grams?|kg|ml|cl|dl|l|liters?|litres?|"
    r"cans?|cloves?|sticks?|pinch|dash|bunch|slices?|pieces?|large|medium|small|el|tl|cs|cc|x)"
)
# What stands in a column of amounts, or of numbers in front of the steps: "1 1/2 cups", "200 g", "2.", "Step 3"
AMOUNT = re.compile(
    rf"^(?:(?:step|stap|schritt)?\s*[\d½¼¾⅓⅔⅛⅜⅝⅞/.,\s–-]+(?:\s*{UNITS}\.?)*[.):]?|{UNITS}\.?|to taste|[•▢☐□*-])$",
    re.I,
)


def _overlap(one, other):
    """How much of the lower of two boxes is beside the other one, from 0 to 1."""
    shared = min(one.bottom, other.bottom) - max(one.top, other.top)
    return shared / (min(one.bottom - one.top, other.bottom - other.top) or 1)


class _Piece:
    """Words that stand next to each other on one line, without a wide gap."""

    def __init__(self, word):
        """A line starts with its first word and grows from there."""
        self.words = [word]
        self.left, self.top, self.right, self.bottom = word.left, word.top, word.right, word.bottom

    def add(self, word):
        """Put a word at the end."""
        self.words.append(word)
        self.right = max(self.right, word.right)
        self.top, self.bottom = min(self.top, word.top), max(self.bottom, word.bottom)

    @property
    def text(self):
        """Its words."""
        return " ".join(word.text for word in self.words)

    @property
    def size(self):
        """The size of its letters."""
        return median(word.size for word in self.words)

    @property
    def middle(self):
        """Its height on the page."""
        return (self.top + self.bottom) / 2


def _pieces(words):
    """Words as pieces of lines."""
    pieces: list[_Piece] = []
    for word in sorted(words, key=lambda word: word.left):
        best, gap = None, 0.0
        for piece in pieces:
            last = piece.words[-1]
            distance = word.left - piece.right
            size = max(word.size, last.size)
            if -0.6 * size < distance < 1.1 * size and _overlap(word, last) > 0.5:
                if best is None or distance < gap:
                    best, gap = piece, distance
        if best:
            best.add(word)
        else:
            pieces.append(_Piece(word))
    return pieces


def _is_table(left, right):
    """Whether two groups of pieces are the columns of one list: "2 cups" and "flour", or "3." and the third step."""
    # Only where both have something: the heading above a list isn't part of it
    start = max(min(p.top for p in left), min(p.top for p in right))
    end = min(max(p.bottom for p in left), max(p.bottom for p in right))
    left, right = ([p for p in side if start - 1 < p.bottom and p.top < end + 1] for side in (left, right))
    for side, other in ((left, right), (right, left)):
        amounts = [
            piece
            for piece in side
            if AMOUNT.match(piece.text)
            or len(piece.text) < 11
            and re.search(rf"\d|{UNITS}$", piece.text, re.I)
        ]
        if not amounts or len(amounts) < 0.6 * len(side):
            continue
        beside = sum(any(_overlap(piece, one) > 0.4 for one in other) for piece in amounts)
        if beside >= 0.6 * len(amounts):
            return True
    return False


def _best_cut(pieces):
    """The place where a page is best cut in two columns, as (above, left, right, below), or None if it has just one.

    An empty strip counts when at least three lines on either side of it are beside each other. What crosses the strip, such
    as a title over the whole page, goes above or below.
    """
    if len(pieces) < 6:
        return None
    size = median(piece.size for piece in pieces)
    in_order = sorted(pieces, key=lambda piece: piece.middle)
    best, best_score = None, 0.0
    for edge in sorted({round(piece.left, 1) for piece in pieces}):
        start = edge - 1.1 * size  # the strip is from here to the edge
        groups, group = [], []
        for piece in in_order:
            if piece.left < edge - 0.05 * size and piece.right > start:
                groups.append(group)
                group = []
            else:
                group.append(piece)
        groups.append(group)
        for group in groups:
            left = [piece for piece in group if piece.right <= start]
            right = [piece for piece in group if piece.left >= edge - 0.05 * size]
            if min(len(left), len(right)) < 3:
                continue
            shared = min(max(p.bottom for p in left), max(p.bottom for p in right)) - max(
                min(p.top for p in left), min(p.top for p in right)
            )
            shortest = min(max(p.bottom for p in side) - min(p.top for p in side) for side in (left, right))
            if shared < 0.5 * shortest or _is_table(left, right):
                continue
            gap = edge - max(piece.right for piece in left)
            score = min(len(left), len(right)) + 0.5 * min(gap / size, 4)
            if score > best_score:
                first, last = group[0].middle, group[-1].middle
                above = [piece for piece in in_order if piece not in group and piece.middle <= first]
                below = [piece for piece in in_order if piece not in group and piece.middle >= last]
                best, best_score = (above, left, right, below), score
    return best and _heading_below(*best, size)


def _heading_below(above, left, right, below, size):
    """The same cut, but with a heading that follows both columns taken out of the first one.

    Ingredients are often set in two columns, with the heading "Method" below them at the left edge of the page.
    """
    end = max(piece.bottom for piece in right)
    if any(
        sum(bool(STARTS_AMOUNT.match(piece.text)) for piece in side) < 0.4 * len(side)
        for side in (left, right)
    ):
        return above, left, right, below
    for piece in sorted(left, key=lambda piece: piece.top):
        if piece.top > end - 0.3 * size and (
            METHOD_HEADING.match(piece.text) or NOTES_TITLE.match(piece.text)
        ):
            tail = [one for one in left if one.top >= piece.top - 0.3 * size]
            if len(tail) < len(left):
                return above, [one for one in left if one not in tail], right, tail + below
    return above, left, right, below


def columns(words):
    """The words of a page as groups in the order they are read, each group one column wide."""
    waiting, out = [_pieces([word for word in words if not LEADERS.match(word.text)])], []
    while waiting:
        pieces = waiting.pop(0)
        if not pieces:
            continue
        cut = _best_cut(pieces)
        if cut and sum(map(len, cut)) == len(pieces):
            waiting = [*cut, *waiting]
        else:
            out.append(pieces)
    return out


def _rows(pieces):
    """Pieces of one column as lines from left to right, the highest first."""
    rows: list[list[_Piece]] = []
    for piece in sorted(pieces, key=lambda piece: piece.middle):
        row = next((row for row in rows[-3:] if _overlap(row[0], piece) > 0.5), None)
        if row:
            row.append(piece)
        else:
            rows.append([piece])
    return [sorted(row, key=lambda piece: piece.left) for row in rows]


# A line that ends like this goes on
OPEN_END = re.compile(
    r"(?:[,(&/–—]|\b(?:and|or|plus|with|of|in|to|for|the|a|an|into|from|about|such as|cut|finely|freshly))$",
    re.I,
)
STARTS_NEW = re.compile(r"^(?:[•▢☐□*·–-]\s|\(?\d{1,2}[.):]\s|step\b)", re.I)
NUMBERED_STEP = re.compile(r"^\d{1,2}[.):]\s+[A-Z]")  # all lines up to the next number belong to it
STARTS_AMOUNT = re.compile(r"^[\d½¼¾⅓⅔⅛⅜⅝⅞]")
# Words before a hyphen that keep it: "all-purpose" at the end of a line isn't "allpurpose"
KEEPS_HYPHEN = re.compile(
    r"(?:^|\W)(?:all|low|non|self|half|extra|one|two|three|four|gluten|dairy|fat|sugar|salt|medium|cold|dry|oven|heavy|"
    r"free|full|deep|pre|semi|sun|stir|pan|bite|thick|thin|well|room|air|no|over|\d+)$",
    re.I,
)


def _goes_on(last, words, edge, size):
    """Whether a line continues the one above it, because that one was full.

    last:  the words of the line above
    words: those of this line
    edge:  where the column ends on the right
    """
    text = " ".join(word.text for word in words)
    before = " ".join(word.text for word in last)
    before_size = median(word.size for word in last)
    if STARTS_NEW.match(text) or abs(before_size - size) > 0.25 * size:
        return False
    first = words[0]
    slack = 1.6 if text[0].islower() else 0.2  # how far from the edge a line can end and still be a full one
    fits = last[-1].right + 0.3 * size + (first.right - first.left) < edge - slack * size
    indented = words[0].left > last[0].left + 0.6 * size
    if before.endswith("-") and text[0].islower():
        return True
    in_the_middle = text[0].islower() and len(before) >= 40 and not re.search(r"[.!?:;]$", before)
    if fits and not in_the_middle and not (OPEN_END.search(before) and (indented or text[0].islower())):
        return False
    if STARTS_AMOUNT.match(text):
        return bool(OPEN_END.search(before)) and (
            indented or not re.match(rf"[\d\s/.½¼¾⅓⅔⅛-]+{UNITS}\b", text, re.I)
        )
    if not fits and len(before) >= 40 and not STARTS_AMOUNT.match(before) and re.search(r"[.!?,;:]$", before):
        return True  # a new sentence in the same paragraph
    return text[0].islower() or text[0] in "(&" or indented or bool(OPEN_END.search(before))


def _join(before, text):
    """Two lines as one, with a word that was cut in two put together."""
    if before.endswith(("\u00ad", "\ufffe")):
        return before[:-1] + text
    if re.search(r"[^\W\d]-$", before) and text[:1].islower():
        return before + text if KEEPS_HYPHEN.search(before[:-1]) else before[:-1] + text
    return f"{before} {text}"


def flow(words, page=0):
    """The words of one page as lines, column after column. Sizes are still in the unit of the page."""
    out: list[Line] = []
    for pieces in columns(words):
        rows = _rows(pieces)
        edge = max(piece.right for piece in pieces)
        gaps = [
            min(piece.top for piece in below) - max(piece.bottom for piece in above)
            for above, below in zip(rows, rows[1:], strict=False)
        ]
        last: list[Word] = []
        for place, row in enumerate(rows):
            line = [word for piece in row for word in piece.words]
            size = median(word.size for word in line)
            # The usual room between lines of this size. Between large letters there is more of it.
            alike = [
                gap
                for gap, above in zip(gaps, rows, strict=False)
                if abs(above[0].size - size) < 0.2 * size and gap < 0.9 * size
            ]
            usual = max(median(alike), 0) if len(alike) > 2 else 0.35 * size
            blank = place == 0 or gaps[place - 1] > usual + 0.4 * size
            text = " ".join(word.text for word in line)
            # Nearly full lines in a numbered step: the next one belongs to it, even after the end of a sentence
            start = min(piece.left for piece in pieces)
            is_full = last and last[-1].right > edge - 0.15 * (edge - start)
            in_step = is_full and NUMBERED_STEP.match(out[-1].text) and not STARTS_NEW.match(text)
            if last and not blank and (in_step or _goes_on(last, line, edge, size)):
                out[-1].text = _join(out[-1].text, text)
                out[-1].words += line
            else:
                bold = all(word.bold for word in line)
                out.append(Line(text, size, bold, blank, page, list(line)))
            last = line
    return out


# --- whole documents -----------------------------------------------------------------------------

# What a browser prints on every page: "12/29/2026, 3:04 PM", "https://example.com/pie 1/3"
PRINTED = re.compile(
    r"^(?:\d{1,2}[/.]\d{1,2}[/.]\d{2,4},? \d{1,2}:\d\d(?: ?[AP]M)?\b.*|(?:https?://|www\.)\S+(?:\s+\d+\s*(?:/|of)\s*\d+)?|"
    r"(?:page|seite|p\.)?\s*\d{1,4}(?:\s*(?:/|of|von)\s*\d{1,4})?|[-–—\s]*\d{1,4}[-–—\s]*)$",
    re.I,
)
PRINT_DATE = re.compile(r"^\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4},? \d{1,2}:\d\d(?: ?[AP]M)?\b", re.I)
ADDRESS = re.compile(r"https?://[^\s<>\"']+", re.I)


def _edges(lines):
    """The first two and the last two lines of a page, where the running title and the number of the page stand."""
    by_height = sorted((line for line in lines if line.words), key=lambda line: line.words[0].top)
    return by_height[:2] + by_height[-2:]


def _printed_on_each(pages):
    """The lines that are on every page rather than part of the text, by identity."""
    seen: dict[str, list] = {}
    drop = set()
    for lines in pages:
        for line in {id(line): line for line in _edges(lines)}.values():
            if (
                PRINTED.match(line.text)
                and not AMOUNT.match(line.text)
                or re.fullmatch(r"\d{1,4}", line.text)
            ):
                drop.add(id(line))
            seen.setdefault(re.sub(r"\d+", "#", line.text.lower()), []).append(line)
    for text, lines in seen.items():
        if (
            len(lines) >= max(2, 0.4 * len(pages))
            and not INGREDIENTS_HEADING.match(text)
            and not METHOD_HEADING.match(text)
        ):
            drop |= {id(line) for line in lines}
    return drop


def document(pages, by_size=True):
    """All pages as one list of lines.

    pages:   the words of each page
    by_size: whether larger letters mean a heading. The sizes that are measured in a photo differ too much for small steps.

    Returns (lines, address, printed). "address" is the web page that this was printed from, or "", and "printed" whether it
    was printed from a browser at all.
    """
    laid_out = [flow(words, number) for number, words in enumerate(pages)]
    address, printed = "", False
    for lines in laid_out:
        for line in _edges(lines):
            found = ADDRESS.search(line.text)
            if found and not address:
                address = found.group().rstrip(".,;)")
            printed = printed or bool(PRINT_DATE.match(line.text))
    drop = _printed_on_each(laid_out)
    lines = []
    for one_page in laid_out:
        kept = [line for line in one_page if id(line) not in drop]
        if lines and kept:
            _over_the_page(lines, kept)
        lines += kept
    letters = sorted((line.size for line in lines for _ in line.text))
    ordinary = letters[len(letters) // 2] if letters else 1.0
    larger = 1.12 if by_size else 1.35
    for line in lines:
        line.size = round(line.size / (ordinary or 1), 2)
        short = len(line.text) < 90 and not line.text.endswith((".", ",", ";"))
        large = line.size >= (
            1.4 if STARTS_AMOUNT.match(line.text) else larger
        )  # "5 Cheese Lasagna", not "2 cups milk"
        line.heading = short and (large or (line.heading and by_size and not STARTS_AMOUNT.match(line.text)))
    return _whole_headings(lines), address, printed or bool(address)


def _over_the_page(lines, new):
    """Go on with a sentence that runs over to the next page."""
    last, first = lines[-1], new[0]
    if last.words and first.words and first.text[0].islower() and not re.search(r"[.!?:]$", last.text):
        if abs(last.size - first.size) < 0.1 * last.size:
            last.text = _join(last.text, first.text)
            new.pop(0)
    elif first.words and not STARTS_NEW.match(first.text):
        first.blank = True


def _whole_headings(lines):
    """Titles that take two or three lines, as one."""
    out: list[Line] = []
    for line in lines:
        last = out[-1] if out else None
        known = (
            lambda text: INGREDIENTS_HEADING.match(text)
            or METHOD_HEADING.match(text)
            or NOTES_TITLE.match(text)
        )
        if (
            last
            and last.heading
            and line.heading
            and last.page == line.page
            and line.size >= 1.3
            and abs(last.size - line.size)
            < (0.25 if OPEN_END.search(last.text) else 0.05 if line.blank else 0.12) * line.size
            and not known(last.text)
            and not known(line.text)
        ):
            last.text = _join(last.text, line.text)
        else:
            out.append(line)
    return out
