"""Opens the files that people keep recipes in, and finds the recipes inside.

    PDF                      its text, or when it was scanned, the words in the pictures of its pages
    .docx .odt .rtf .epub    text with its headings, lists, tables and photos
    .eml .mhtml .webarchive  the page inside
    .txt .md .html           as they are, in whatever alphabet they were saved

What a file is comes from what is in it, because names are often wrong. open_file() gives back either a web page, for the readers
in importer.py, or lines (see layout.py), which cookbook.py cuts into recipes.

Files come from outside, so nothing in them is trusted: sizes are limited, and a PDF is opened by a program of its own.
"""

import email
import email.policy
import io
import json
import logging
import plistlib
import posixpath
import re
import subprocess
import sys
import tempfile
import warnings
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from bs4 import BeautifulSoup, NavigableString, Tag, XMLParsedAsHTMLWarning
from lxml import etree

from . import carried, layout, photos
from .cookbook import as_text
from .layout import AMOUNT, UNITS, Line, Photo, Word
from .web import Fail

log = logging.getLogger("ladle")
warnings.filterwarnings(
    "ignore", category=XMLParsedAsHTMLWarning
)  # a chapter of a book is read as a page on purpose

MOST_BYTES = 60_000_000  # of one part of a file, once it is unpacked
MOST_LINES = 120_000
SECONDS = 180  # for a PDF
DOCUMENTS = (".pdf", ".docx", ".docm", ".dotx", ".odt", ".rtf", ".epub", ".eml", ".webarchive")


@dataclass
class Opened:
    """What was in a file: either "html", or "lines" with "photos"."""

    kind: str  # for the line that says where the recipe was read
    html: str = ""
    text: str = ""  # plain text as it was written, when the file was no more than that
    lines: list = field(default_factory=list)
    photos: dict = field(
        default_factory=dict
    )  # {name: bytes}. A line whose "photo" is the name stands where it was.
    title: str = ""  # what the file calls itself
    address: str = ""  # the web page that it was printed or saved from
    printed: bool = (
        False  # whether a browser printed it: then it is a web page, with all that is around the recipe
    )
    scanned: bool = False  # whether the letters were recognized in a picture
    carried: list = field(default_factory=list)  # recipes as data, when Ladle made the file. See carried.py
    left_out: int = 0  # pages that weren't read because there were too many


# --- what a file is ------------------------------------------------------------------------------


def zip_kind(source):
    """What a zip file really is: docx, odt, epub, another office format, or "" for a plain one.

    source: its bytes, or the place of the file
    """
    try:
        with zipfile.ZipFile(io.BytesIO(source) if isinstance(source, bytes) else source) as archive:
            names = set(archive.namelist())
            mime = archive.read("mimetype")[:100].decode("ascii", "replace") if "mimetype" in names else ""
    except (zipfile.BadZipFile, OSError, RuntimeError, ValueError, NotImplementedError):
        return "damaged"
    if "word/document.xml" in names:
        return "docx"
    if "epub" in mime or "META-INF/container.xml" in names and any(name.endswith(".opf") for name in names):
        return "epub"
    if "opendocument.text" in mime:
        return "odt"
    if "opendocument" in mime or any(name.startswith(("xl/", "ppt/")) for name in names):
        return "office"
    if len(names) > 1 and any(
        name.startswith("Index/") or name.endswith(".iwa") or name == "Index.zip" for name in names
    ):
        return "pages"
    return ""


def kind_of(data):
    """What the bytes of a file are, or "" if they are nothing that is known. "text" for anything readable."""
    head = data[:4096]
    if b"%PDF-" in head[:1100]:
        return "pdf"
    if head.startswith(b"PK\x03\x04"):
        return zip_kind(data) or "zip"
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return "doc"
    if head.lstrip().startswith(b"{\\rtf"):
        return "rtf"
    if head.startswith(b"bplist00") and b"WebMainResource" in data:
        return "webarchive"
    is_picture = (b"\xff\xd8\xff", b"\x89PNG", b"GIF8", b"BM", b"II*\x00", b"MM\x00*", b"\x00\x00\x01\x00")
    if head.startswith(is_picture) or head[:4] == b"RIFF" and head[8:12] == b"WEBP" or head[4:8] == b"ftyp":
        return "picture"
    if min(head[::2].count(b"\0"), head[1::2].count(b"\0")) > 0.05 * len(
        head
    ):  # text with 16 bits has it in one of the two
        return ""
    text = decode(head)
    strange = sum(ord(letter) < 32 and letter not in "\n\r\t\f\x1b" or letter == "\ufffd" for letter in text)
    if strange > 0.05 * len(text) + 1:
        return ""
    return "text"


def is_document(name, head):
    """Whether a file has to be opened here, from its name and first bytes. Quick, for sorting a pile of files."""
    if name.lower().endswith(DOCUMENTS):
        return True
    return b"%PDF-" in head[:1100] or head.startswith((b"{\\rtf", b"\xd0\xcf\x11\xe0", b"bplist00"))


# What is said about files that can't be read, with a way that does work
CANT = {
    "doc": "This is a Word file of the old kind. Open it in Word and save it as .docx or PDF, then add that.",
    "office": "Tables and slides can't be read. Save it as a PDF, then add that.",
    "pages": "This is a Pages, Numbers or Keynote file. Export it as a PDF or Word file, then add that.",
    "damaged": "This file is damaged and can't be opened. Try to save or download it again.",
    "locked": "This PDF is locked with a password. Open it, print it to a new PDF, and add that one.",
    "protected": "This book is protected against copying, so it can't be read.",
    "zip": "This is a zip file. Add it without the check, and everything in it will be read.",
    "": "This kind of file can't be read. PDF, Word, text, web pages and photos can.",
}


def open_file(data, name=""):
    """Open a file. Raises Fail with something to do about it when that isn't possible."""
    if not data.strip(b"\x00 \r\n\t"):
        raise Fail("That file is empty.", 422, code="no_recipe")
    kind = kind_of(data)
    readers = {
        "pdf": _pdf,
        "docx": _docx,
        "odt": _odt,
        "epub": _epub,
        "rtf": _rtf,
        "webarchive": _webarchive,
        "picture": _picture,
        "text": _text,
    }
    if kind not in readers:
        raise Fail(CANT[kind], 422, code="no_recipe")
    try:
        found = readers[kind](data)
    except Fail:
        raise
    except Exception as e:  # there are endless ways for a file to be malformed
        log.warning("%s could not be opened", name or "A file", exc_info=True)
        raise Fail(CANT["damaged"], 422, code="no_recipe") from e
    found.carried = carried.take_out(data)
    found.lines = found.lines[:MOST_LINES]
    if not found.title or re.match(r"(?:microsoft word|untitled|document\d*|unknown)\b", found.title, re.I):
        found.title = ""
    return found


def name_as_title(name):
    """A title from the name of a file: "grandmas_apple-pie (2).pdf" is "Grandmas apple pie"."""
    stem = re.sub(r"\.\w{1,11}$", "", PurePosixPath(name.replace("\\", "/")).name)
    stem = re.sub(
        r"\s*\(\d+\)$|[_\s-]*\b(?:copy|final|scan(?:ned)?|v\d+)\b$",
        "",
        re.sub(r"[_+]+|(?<=\w)-(?=\w)", " ", stem),
        flags=re.I,
    )
    stem = re.sub(r"\s+", " ", stem).strip()
    if len(re.sub(r"[\W\d]", "", stem)) < 3 or re.match(
        r"(?:img|dsc|image|scan|document|doc|file|photo|untitled)\b", stem, re.I
    ):
        return ""
    return stem[:1].upper() + stem[1:140]


# --- plain text ----------------------------------------------------------------------------------


def decode(data):
    """Bytes as text, in the alphabet they were written in. Old Windows programs don't use UTF-8."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace").replace("\x00", "")
    if data[1:2] == b"\x00" and data[3:4] == b"\x00":
        return data.decode("utf-16-le", "replace").replace("\x00", "")
    try:
        return data.decode("utf-8-sig").replace("\x00", "")
    except UnicodeDecodeError as e:
        if e.start > len(data) - 4 or e.start and _mostly_utf8(data):  # cut off, or one damaged letter
            return data.decode("utf-8-sig", "replace").replace("\x00", "")
    said = re.search(rb"charset=[\"']?([\w-]+)", data[:3000], re.I)
    for name in ([said.group(1).decode("ascii")] if said else []) + ["cp1252", "latin-1"]:
        try:
            return data.decode(name).replace("\x00", "")
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", "replace")


def _mostly_utf8(data):
    """Whether far more letters are right than wrong when it is read as UTF-8."""
    text = data.decode("utf-8", "replace")
    return text.count("\ufffd") * 8 < sum(ord(letter) > 127 for letter in text)


IS_PAGE = re.compile(r"<(?:html|head|body|script|article|section|main|div|table|h[1-6]|ul|ol|p)\b", re.I)


def _text(data):
    """A text file, a web page, or an e-mail."""
    text = decode(data)
    if re.match(
        r"(?:[\w-]+: .*\r?\n(?:[ \t].*\r?\n)*)*(?:From|MIME-Version|Received|Return-Path): ", text[:6000]
    ) and re.search(r"^(?:Content-Type|Subject):", text[:20_000], re.I | re.M):
        return _mail(data)
    if IS_PAGE.search(text):
        return Opened("the page you saved", html=text)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n\n")
    is_markdown = (
        re.search(r"^#{1,4} \S", text, re.M) or len(re.findall(r"^\*\*[^*\n]+\*\*:?$", text, re.M)) > 1
    )
    lines, blank = [], True
    for raw in text.split("\n"):
        line, heading, size = raw.strip(), False, 1.0
        if is_markdown and line:
            marks = re.match(r"(#{1,6})\s+", line)
            if marks or re.fullmatch(r"\*\*[^*]+\*\*:?", line):
                heading, size = True, max(1.1, 2.2 - 0.3 * len(marks.group(1))) if marks else 1.1
            line = plain_markdown(line)
        if re.fullmatch(r"[-=_*~#\s]{3,}", line):  # a line drawn between two recipes
            line = ""
        if line:
            lines.append(Line(line, size, heading, blank))
        blank = not line
    return Opened("the file", text=as_text(lines) if is_markdown else text, lines=lines)


def plain_markdown(line):
    """A line without the marks of Markdown."""
    line = re.sub(r"^#{1,6}\s+", "", line)
    line = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", line)
    line = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", line)
    line = re.sub(r"^[*+-]\s+(?:\[[ xX]\]\s+)?", "• ", line)
    return re.sub(r"(\*\*|__|`|(?<!\w)[*_](?=\S)|(?<=\S)[*_](?!\w))", "", line).strip()


def _mail(data):
    """An e-mail, or a page that was saved as "single file", which is made in the same way."""
    message = email.message_from_bytes(data, policy=email.policy.default)
    pages, texts, inside = [], [], []
    for part in message.walk():
        kind = part.get_content_type()
        if part.is_multipart():
            continue
        content = part.get_payload(decode=True) or b""
        if kind in ("text/html", "text/plain") and part.get_content_disposition() != "attachment":
            try:
                text = content.decode(part.get_content_charset() or "utf-8")
            except (LookupError, UnicodeDecodeError):
                text = decode(content)
            (pages if kind == "text/html" else texts).append((text, part.get("Content-Location") or ""))
        elif kind in ("application/pdf", "message/rfc822") or kind.endswith("wordprocessingml.document"):
            inside.append(content)
    subject = re.sub(
        r"^\s*(?:(?:re|fwd?|aw|wg|tr)\s*:\s*)+", "", str(message.get("Subject") or ""), flags=re.I
    ).strip()
    address = str(message.get("Snapshot-Content-Location") or "")
    if pages:
        text, there = max(pages, key=lambda page: len(page[0]))
        found = Opened("the page you saved", html=text)
        found.address = address or (there if there.startswith("http") else "")
        if not found.address:  # a real e-mail: what it is called is in the subject, not in the page
            found.kind = "the email"
        found.title = subject
        body = BeautifulSoup(text, "lxml").get_text(" ", strip=True)
    else:
        text = "\n\n".join(text for text, _ in texts)
        found = _text(text.encode("utf-8")) if text.strip() else Opened("the email")
        found.kind, found.title, body = "the email", subject, text
    if inside and len(re.findall(r"\d", body)) < 6:  # "Here is the recipe!", with the recipe attached
        attached = open_file(inside[0])
        attached.title = attached.title or subject
        return attached
    return found


def _webarchive(data):
    """What Safari saves a page as."""
    main = plistlib.loads(data)["WebMainResource"]
    page = main["WebResourceData"].decode(main.get("WebResourceTextEncodingName") or "utf-8", "replace")
    address = str(main.get("WebResourceURL") or "")
    return Opened("the page you saved", html=page, address=address if address.startswith("http") else "")


# --- PDF and pictures ----------------------------------------------------------------------------


def _recognized(picture, mode="3"):
    """The words in a picture of a page."""
    return photos.words(photos.prepare(picture), mode)


def _pdf(data):
    """A PDF. Pages without letters are read like photos."""
    with tempfile.TemporaryDirectory() as folder:
        place = Path(folder)
        (place / "file.pdf").write_bytes(data)
        try:
            done = subprocess.run(
                [sys.executable, "-m", "app.pdf", str(place / "file.pdf"), str(place)],
                cwd=Path(__file__).parent.parent,
                capture_output=True,
                timeout=SECONDS,
            )
        except subprocess.TimeoutExpired as e:
            raise Fail(
                "This PDF takes too long to read. Split it, or add the pages you need.", 422, code="no_recipe"
            ) from e
        if not (place / "result.json").exists():
            log.warning("A PDF could not be opened: %s", done.stderr[-500:].decode("utf-8", "replace"))
            raise Fail(CANT["damaged"], 422, code="no_recipe")
        said = json.loads((place / "result.json").read_text("utf-8"))
        if said["problem"]:
            raise Fail(CANT[said["problem"]], 422, code="no_recipe")
        found = Opened("the PDF", title=said["title"].strip(), left_out=said["count"] - len(said["pages"]))
        pages, recognized = [], 0
        for page in said["pages"]:
            words = [Word(*box[:4], box[4], box[5], box[6]) for box in page["words"]]
            if page["scan"] and photos.is_available():
                from PIL import Image  # only needed for scans

                with Image.open(place / page["scan"]) as picture:
                    words = _recognized(picture.convert("L"))
                recognized += 1
            pages.append(words)
            for name in page["photos"]:
                found.photos[name] = (place / name).read_bytes()
    if not any(pages):
        nothing = "There is no text in this PDF."
        if any(page["scan"] for page in said["pages"]) and not photos.is_available():
            nothing = "This PDF is a scan, and reading those needs the tesseract program, which isn't installed here."
        raise Fail(nothing, 422, code="no_recipe")
    found.scanned = recognized > len(pages) / 2
    found.lines, found.address, found.printed = layout.document(pages, by_size=not found.scanned)
    _put_photos(found, [page["photos"] for page in said["pages"]])
    if recognized:
        correct_lists(found.lines)
    return found


def _put_photos(found, by_page):
    """Put the photos in front of the lines of the page they are on."""
    if sum(map(len, by_page)) > 3 * len(by_page) + 12:  # a catalog, or a page made of tiles
        return
    out, number = [], -1
    for line in [*found.lines, Line("", page=len(by_page))]:
        while number < line.page:
            number += 1
            if number < len(by_page):
                out += [Photo("", page=number, photo=name) for name in by_page[number]]
        out.append(line)
    found.lines = out[:-1]


def _picture(data):
    """A photo, or the pages of a .tif from a scanner."""
    return read_pictures([data])


def read_pictures(files):
    """Photos of one recipe, as if they were the pages of a document."""
    pages = []
    for data in files:
        for picture in photos.open_pictures(data):
            pages.append(_recognized(picture))
    lines, address, printed = layout.document(pages, by_size=False)
    correct_lists(lines)
    return Opened("the photo", lines=lines, address=address, printed=printed, scanned=True)


# "%", "Y2", "V4" and "'/2" are what is made of ½ and ¼ in a photo. Only where an amount belongs, so "2% milk" is left alone.
MISREAD = re.compile(
    rf"^((?:[•*-]\s*)?(?:\d+\s*)?)(%|[YVW¥][%24ae]|['‘’`][/¥]?[24]|[iIl1]/[234])(?=\s*{UNITS}\b)", re.I
)
MEANT = {"2": "½", "%": "½", "e": "½", "4": "¼", "a": "¼", "3": "⅓"}


# A bullet comes out as a letter or sign: "e 3 tbsp olive oil", "© 2 eggs"
BULLET = re.compile(r"^(?:[eo¢°©®«»@+*·.,>~-]|e\)|\(\))\s+(?=[\d½¼¾⅓⅔⅛])")


def correct_lists(lines):
    """Put right what goes wrong in all lines of a list together: bullets that became letters, and numbers of steps."""
    lines[:] = [
        line for line in lines if not re.fullmatch(r"\W*[a-z]?\W*", line.text)
    ]  # only a speck, or a bullet
    for line in lines:
        line.text = correct_amounts(line.text)
    marked = [bool(BULLET.match(line.text)) for line in lines]
    signs = {line.text[0] for line, is_marked in zip(lines, marked, strict=True) if is_marked}
    for place, line in enumerate(lines):
        near = any(marked[max(0, place - 2) : place + 3])
        if marked[place]:
            line.text = correct_amounts(BULLET.sub("• ", line.text))
        elif near and len(line.text) > 3 and line.text[0] in signs and line.text[1] == " ":
            line.text = f"• {line.text[2:]}"  # "e Salt and pepper", between others
    last = 0
    for line in lines:  # "4. Pour in", "ol Scatter": the second is number 5
        number = re.match(r"^(\d{1,2})[.):]\s+(?=\D)", line.text)
        if number:
            last = int(number.group(1))
        elif last > 1 and (odd := re.match(r"^(\S{1,3})\s+(?=[A-Z][a-z]+ )", line.text)):
            if not re.fullmatch(r"[A-Z][a-z]+|I|A", odd.group(1)):
                last += 1
                line.text = f"{last}. {line.text[odd.end():]}"


def correct_amounts(text):
    """A line that was recognized in a picture, with the fractions put right."""
    text = re.sub(r"^[‘’'`\"“”.,:;]+\s*(?=[\d½¼¾⅓⅔⅛])", "", text)
    found = MISREAD.match(text)
    if found:
        text = f"{found.group(1)}{MEANT.get(found.group(2)[-1].lower(), '½')}{text[found.end():]}"
    text = re.sub(rf"^((?:[•*-]\s*)?)[lI|](?=\s+{UNITS}\b)", r"\g<1>1", text)  # "l cup"
    text = re.sub(
        r"^((?:[•*-]\s*)?)[ilI](?=(?:cans?|cups?|tbsps?|tsps?|lbs?|large|medium|small)\b)", r"\g<1>1 ", text
    )
    text = re.sub(r"^((?:[•*-]\s*)?)A\s?(?=(?:cloves|cups|tbsps?|tsps?|oz|large)\b)", r"\g<1>4 ", text)
    text = re.sub(
        r"^((?:[•*-]\s*)?[1-9])(?=(?:1/[2348]|2/3|3/[48])(?:\s|$))", r"\1 ", text
    )  # "11/2 cups" is 1 1/2
    text = re.sub(r"(?<=\d)(\s?)0z\b", r"\1oz", text)
    text = re.sub(
        r"^((?:[•*-]\s*)?[\d½¼¾⅓⅔/.\s–-]*[\d½¼¾⅓⅔]\s*)(?:[iI1]?b|Ib)(s?)\b\.?(?=\s)", r"\1lb\2", text
    )  # "2 Ib"
    text = re.sub(rf"^((?:[•*-]\s*)?\d+)(?={UNITS}\b)", r"\1 ", text)  # "4cloves"
    return re.sub(r"^[|¦\[\]{}«»©®°_~=]+\s+|\s+[|¦\[\]{}_~=]+$", "", text)


# --- Word, OpenDocument and books ----------------------------------------------------------------


class _Zip:
    """A zip file whose parts are read with care."""

    def __init__(self, data):
        """data: the whole file"""
        self.archive = zipfile.ZipFile(io.BytesIO(data))

    def read(self, name):
        """The bytes of one part, or None if it isn't there or is far too large."""
        try:
            with self.archive.open(name) as part:
                data = part.read(MOST_BYTES + 1)
        except (
            KeyError,
            zipfile.BadZipFile,
            OSError,
            RuntimeError,
            ValueError,
            NotImplementedError,
            EOFError,
        ):
            return None
        return data if len(data) <= MOST_BYTES else None

    def xml(self, name):
        """One part as XML, or None. Nothing outside the file is ever loaded."""
        data = self.read(name)
        safe = etree.XMLParser(resolve_entities=False, no_network=True, recover=True, huge_tree=True)
        return etree.fromstring(data, safe) if data else None


def _name(node):
    """The name of an XML element without its namespace."""
    return etree.QName(node).localname if isinstance(node.tag, str) else ""


def _attribute(node, name):
    """An attribute whatever its namespace, or ""."""
    return next((value for key, value in node.attrib.items() if etree.QName(key).localname == name), "")


def _photo_line(found, data, name):
    """Keep a photo of a document, and return the line that stands for it. None if it isn't a photo."""
    from . import images

    size = images.measure(data) if data else None
    if not size or size[0] < 300 or size[1] < 200:
        return None
    found.photos[name] = data
    return Photo("", photo=name)


HEADER_CELL = re.compile(
    r"^\W*(?:amounts?|quantit(?:y|ies)|qty|units?|measures?|ingredients?|items?|steps?|no|#)?\W*$", re.I
)


def _table(rows):
    """The lines of a table, from its rows of cells, each a list of lines.

    A table that only sets two columns next to each other is read column by column. In one with amounts, each row is a line.
    """
    rows = [row for row in rows if any(row)]
    if not rows:
        return []
    is_layout = any(
        len(cell) > 2 or sum(len(line.text) for line in cell) > 220 for row in rows for cell in row
    )
    if is_layout or all(len([cell for cell in row if cell]) < 2 for row in rows):
        return [line for row in rows for cell in row for line in cell]
    out = []
    for place, row in enumerate(rows):
        texts = [" ".join(line.text for line in cell).strip() for cell in row]
        if place == 0 and len(texts) > 1 and all(HEADER_CELL.match(text) for text in texts):
            if any("ingredient" in text.lower() for text in texts):
                out.append(Line("Ingredients", heading=True, blank=True))
            continue
        texts = [text for text in texts if text]
        if len(texts) > 1 and AMOUNT.match(texts[-1]) and not AMOUNT.match(texts[0]):  # "flour", "2 cups"
            texts = (
                [*texts[1:], texts[0]]
                if len(texts) == 3 and AMOUNT.match(texts[1])
                else [texts[-1], *texts[:-1]]
            )
        out.append(Line(" ".join(texts), blank=place == 0))
    return out


def _docx(data):
    """A Word document. Text that was struck out by "track changes" isn't part of it."""
    archive = _Zip(data)
    body = archive.xml("word/document.xml")
    if body is None:
        raise ValueError("no document")
    relations = archive.xml("word/_rels/document.xml.rels")
    targets = (
        {node.get("Id"): node.get("Target") or "" for node in relations} if relations is not None else {}
    )
    styles = archive.xml("word/styles.xml")
    names = {}
    for style in styles if styles is not None else []:
        if _name(style) == "style":
            label = next((_attribute(node, "val") for node in style if _name(node) == "name"), "")
            names[_attribute(style, "styleId")] = label.lower()
    found = Opened("the Word file")
    core = archive.xml("docProps/core.xml")
    if core is not None:
        found.title = next((node.text or "" for node in core if _name(node) == "title"), "").strip()

    def size_of(style):
        """How large the letters of a paragraph's style are, from its name."""
        level = re.search(r"heading (\d)|(?:^|\s)(title)$", names.get(style, style.lower()))
        return (2.4 if level.group(2) else max(1.15, 2.2 - 0.25 * int(level.group(1)))) if level else 1.0

    def paragraph(node):
        """A paragraph as one or more lines, and the photos in it."""
        texts, style, listed, bold, plain, drawn = [""], "", False, False, False, []
        largest = 0
        for part in node.iter():
            name = _name(part)
            if name in ("p", "txbxContent") and part is not node:  # a text box inside: it comes on its own
                continue
            if any(_name(up) == "txbxContent" for up in _between(part, node)):
                continue
            if name == "t":
                texts[-1] += part.text or ""
                run = part.getparent()
                marks = next((child for child in run if _name(child) == "rPr"), None)
                if (part.text or "").strip():
                    marked = (
                        {_name(child): _attribute(child, "val") for child in marks}
                        if marks is not None
                        else {}
                    )
                    if "b" in marked and marked["b"] not in ("0", "false"):
                        bold = True
                    else:
                        plain = True
                    largest = max(largest, int(marked["sz"]) if marked.get("sz", "").isdigit() else 0)
            elif name == "tab":
                texts[-1] += " " if part.getparent() is not None and _name(part.getparent()) == "r" else ""
            elif name in ("br", "cr"):
                texts.append("")
            elif name == "noBreakHyphen":
                texts[-1] += "-"
            elif name == "pStyle":
                style = _attribute(part, "val")
            elif name == "numPr":
                listed = True
            elif name == "blip":
                target = targets.get(_attribute(part, "embed"), "")
                where = posixpath.normpath(posixpath.join("word", target)).lstrip("/") if target else ""
                photo = (
                    _photo_line(found, archive.read(where), where)
                    if where and where not in found.photos
                    else None
                )
                drawn += [photo] if photo else []
        size = size_of(style)
        if size == 1.0 and largest >= 28:  # half points: 14 and up
            size = largest / 22
        lines = [re.sub(r"\s+", " ", text).strip() for text in texts]
        whole = " ".join(line for line in lines if line)
        short = len(whole) < 90 and not whole.endswith((".", ",", ";"))
        heading = short and (size > 1.05 or bold and not plain and not listed)
        mark = "• " if listed and not heading else ""
        return drawn + [
            Line(mark + line, size, heading, place == 0 or not lines[place - 1])
            for place, line in enumerate(lines)
            if line
        ]

    def blocks(node):
        """The lines of everything inside an element, in order."""
        out = []
        for child in node:
            name = _name(child)
            if name in ("del", "moveFrom", "sectPr", "Fallback"):
                continue
            if name == "p":
                out += paragraph(child)
                for box in child.iter():
                    if _name(box) == "txbxContent" and not any(
                        _name(up) == "Fallback" for up in _between(box, child)
                    ):
                        out += blocks(box)
            elif name == "tbl":
                rows = [
                    [blocks(cell) for cell in row if _name(cell) == "tc"]
                    for row in child.iter()
                    if _name(row) == "tr"
                ]
                out += _table(rows)
            elif name in ("sdt", "sdtContent", "ins", "moveTo", "customXml", "body", "smartTag"):
                out += blocks(child)
        return out

    found.lines = blocks(body)
    return found


def _between(node, top):
    """The elements that `node` is in, up to `top`."""
    up = node.getparent()
    while up is not None and up is not top:
        yield up
        up = up.getparent()


def _odt(data):
    """An OpenDocument text, from LibreOffice, Google Docs or OnlyOffice."""
    archive = _Zip(data)
    root = archive.xml("content.xml")
    if root is None:
        raise ValueError("no content")
    found = Opened("the document")
    about = archive.xml("meta.xml")
    if about is not None:
        found.title = next((node.text or "" for node in about.iter() if _name(node) == "title"), "").strip()
    # Bold text is a style with a number, which is explained at the start of the document
    bold = set()
    for style in root.iter():
        if _name(style) == "style" and any(_attribute(node, "font-weight") == "bold" for node in style):
            bold.add(_attribute(style, "name"))
    # A paragraph that was changed a little gets a style of its own, which names the one it comes from
    parents = {
        _attribute(node, "name"): _attribute(node, "parent-style-name")
        for node in root.iter()
        if _name(node) == "style"
    }

    def text_of(node):
        """The text of a paragraph. Line breaks and tabs are elements of their own."""
        out = node.text or ""
        for child in node:
            name = _name(child)
            if name == "line-break":
                out += "\n"
            elif name == "tab":
                out += " "
            elif name == "s":
                out += " " * min(20, int(_attribute(child, "c") or 1))
            elif name not in ("note", "annotation", "tracked-changes", "frame"):
                out += text_of(child)
            out += child.tail or ""
        return out

    def paragraph(node, listed):
        """A paragraph or heading as lines, and the photos in it."""
        out = []
        for image in node.iter():
            if _name(image) == "image" and (href := _attribute(image, "href")) and href not in found.photos:
                photo = _photo_line(found, archive.read(href), href)
                out += [photo] if photo else []
        style = _attribute(node, "style-name")
        base = parents.get(style) or style
        level = _attribute(node, "outline-level")
        # Titles and headings say what they are. From here on, that is a size of letters, like for other kinds of files.
        size = 2.4 if base == "Title" else max(1.15, 2.2 - 0.25 * int(level)) if level.isdigit() else 1.0
        lines = [re.sub(r"\s+", " ", line).strip() for line in text_of(node).split("\n")]
        whole = " ".join(lines)
        spans = [child for child in node if _name(child) == "span"]
        # Many people only make a heading bold
        all_bold = (
            style in bold
            or bool(spans)
            and not (node.text or "").strip()
            and all(
                _attribute(span, "style-name") in bold and not (span.tail or "").strip() for span in spans
            )
        )
        heading = (
            len(whole) < 90 and not whole.endswith((".", ",", ";")) and (size > 1 or all_bold and not listed)
        )
        mark = "• " if listed and not heading else ""
        out += [
            Line(mark + line, size, heading, place == 0 or not lines[place - 1])
            for place, line in enumerate(lines)
            if line
        ]
        for box in node.iter():
            if _name(box) == "text-box":
                out += blocks(box)
        return out

    def blocks(node, listed=False):
        """The lines of everything inside an element, in order."""
        out = []
        for child in node:
            name = _name(child)
            if name in ("p", "h"):
                out += paragraph(child, listed)
            elif name == "table":
                rows = [
                    [blocks(cell) for cell in row if _name(cell) == "table-cell"]
                    for row in child.iter()
                    if _name(row) == "table-row"
                ]
                out += _table(rows)
            elif name in ("tracked-changes", "sequence-decls", "forms"):
                continue
            else:
                out += blocks(child, listed or name == "list")
        return out

    for node in root.iter():
        if _name(node) == "text" and _name(node.getparent()) == "body":
            found.lines = blocks(node)
    return found


def html_lines(page, folder="", photo=None):
    """The lines of a chapter of a book.

    photo: a function that takes the address of a picture and returns the line for it, or None
    """
    soup = BeautifulSoup(page, "lxml")
    for tag in soup(["script", "style", "nav", "head"]):
        tag.decompose()
    out: list[Line] = []
    blocks = {
        "p",
        "li",
        "td",
        "th",
        "div",
        "section",
        "blockquote",
        "dt",
        "dd",
        "figcaption",
        "br",
        "tr",
        "ul",
        "ol",
        "table",
    }

    def put(texts, size, heading, listed):
        """End the line that is being put together."""
        text = re.sub(r"\s+", " ", "".join(texts)).strip()
        texts.clear()
        if text:
            short = len(text) < 90 and not text.endswith((".", ",", ";"))
            out.append(Line(("• " if listed and not heading else "") + text, size, heading and short, True))

    def walk(node, texts, size, heading, listed):
        """Go through the page and collect its lines. Bold text and large letters are noted, because headings often are only that."""
        for child in node.children:
            if isinstance(child, NavigableString):
                if type(child) is NavigableString:
                    texts.append(str(child))
            elif isinstance(child, Tag):
                if child.name in ("img", "image"):
                    address = child.get("src") or child.get("href") or child.get("xlink:href") or ""
                    line = (
                        photo(posixpath.normpath(posixpath.join(folder, unquote(address))))
                        if photo and address
                        else None
                    )
                    if line:
                        put(texts, size, heading, listed)
                        out.append(line)
                elif re.fullmatch(r"h[1-6]", child.name):
                    put(texts, size, heading, listed)
                    walk(child, texts, 2.4 - 0.25 * int(child.name[1]), True, False)
                    put(texts, 2.4 - 0.25 * int(child.name[1]), True, False)
                elif child.name == "table" and not child.find("table"):
                    put(texts, size, heading, listed)
                    rows = []
                    for row in child.find_all("tr"):
                        rows.append([])
                        for cell in row.find_all(["td", "th"]):
                            before = len(out)
                            walk(cell, texts, size, heading, False)
                            put(texts, size, heading, False)
                            rows[-1].append(out[before:])
                            del out[before:]
                    out.extend(_table(rows))
                elif child.name in blocks:
                    put(texts, size, heading, listed)
                    label = " ".join(child.get("class") or [])
                    title = child.name in ("p", "div") and re.search(r"title|head(?!er)", label, re.I)
                    short = title and len(child.get_text(strip=True)) < 90
                    walk(
                        child,
                        texts,
                        1.6 if short else size,
                        heading or bool(short),
                        listed or child.name == "li",
                    )
                    put(texts, 1.6 if short else size, heading or bool(short), listed or child.name == "li")
                else:
                    walk(child, texts, size, heading, listed)

    texts: list[str] = []
    walk(soup, texts, 1.0, False, False)
    put(texts, 1.0, False, False)
    return out


def _epub(data):
    """A book: its chapters in the order they are read."""
    archive = _Zip(data)
    locks = archive.read("META-INF/encryption.xml") or b""
    # Books from a shop are locked. Only the letters being locked is fine, and common.
    if re.search(rb"<[^>]*CipherReference[^>]*\.x?html", locks) or archive.read("META-INF/rights.xml"):
        raise Fail(CANT["protected"], 422, code="no_recipe")
    container = archive.xml("META-INF/container.xml")
    where = (
        next((_attribute(node, "full-path") for node in container.iter() if _name(node) == "rootfile"), "")
        if container is not None
        else ""
    )
    package = archive.xml(where) if where else None
    if package is None:
        raise ValueError("no package")
    # The package lists all files with an id, and then the ids in the order of reading
    base = posixpath.dirname(where)
    items = {
        _attribute(node, "id"): _attribute(node, "href") for node in package.iter() if _name(node) == "item"
    }
    order = [_attribute(node, "idref") for node in package.iter() if _name(node) == "itemref"]
    found = Opened(
        "the book", title=next((n.text or "" for n in package.iter() if _name(n) == "title"), "").strip()
    )

    def photo(name):
        """The line for a photo, which is only kept once."""
        return (
            _photo_line(found, archive.read(name), name)
            if name not in found.photos and len(found.photos) < 600
            else None
        )

    for number, item in enumerate(order[:1500]):
        name = posixpath.normpath(posixpath.join(base, unquote(items.get(item, ""))))
        chapter = archive.read(name)
        if not chapter:
            continue
        lines = html_lines(decode(chapter), posixpath.dirname(name), photo)
        for line in lines:
            line.page = number
        found.lines += lines
        if len(found.lines) > MOST_LINES:
            break
    return found


# --- RTF -----------------------------------------------------------------------------------------

RTF = re.compile(
    rb"\\([a-z]{1,32})(-?\d{1,10})?[ ]?|\\'([0-9a-fA-F]{2})|\\([^a-z])|([{}])|[\r\n]+|([^\\{}\r\n]+)", re.S
)
# Groups that hold no text of the document
RTF_SKIP = set(
    b"fonttbl colortbl stylesheet info pict header headerl headerr headerf footer footerl footerr footerf footnote object "
    b"themedata colorschememapping datastore latentstyles listtable listoverridetable rsidtbl generator xmlnstbl fldinst "
    b"bkmkstart bkmkend annotation atnid atnauthor filetbl revtbl".split()
)
RTF_BREAKS = {
    b"par": "\n\n",
    b"line": "\n",
    b"sect": "\n\n",
    b"page": "\n\n",
    b"row": "\n",
    b"cell": " ",
    b"tab": " ",
}
RTF_SIGNS = {
    b"emdash": "—",
    b"endash": "–",
    b"bullet": "•",
    b"lquote": "‘",
    b"rquote": "’",
    b"ldblquote": "“",
    b"rdblquote": "”",
    b"emspace": " ",
    b"enspace": " ",
    b"qmspace": " ",
}


def _rtf(data):
    """Rich text, from WordPad, TextEdit and older programs."""
    alphabet = re.search(rb"\\ansicpg(\d+)", data[:2000])
    page = f"cp{alphabet.group(1).decode()}" if alphabet else "cp1252"
    try:
        b"".decode(page)
    except LookupError:
        page = "cp1252"
    out: list[tuple] = []  # (text, bold, size)
    state = {"skip": False, "bold": False, "size": 24, "after": 1}
    stack, ignore, special = [], 0, False
    for match in RTF.finditer(data):
        word, number, letter, sign, brace, text = match.groups()
        if brace == b"{":
            stack.append(dict(state))
        elif brace == b"}":
            state = stack.pop() if stack else state
        elif sign == b"*":
            special = True
            continue
        elif state["skip"]:
            continue
        elif word:
            if word in RTF_SKIP or special:
                state["skip"] = True
            elif word in RTF_BREAKS:
                out.append((RTF_BREAKS[word], None, 0))
            elif word in RTF_SIGNS:
                out.append((RTF_SIGNS[word], state["bold"], state["size"]))
            elif word == b"b":
                state["bold"] = number != b"0"
            elif word == b"fs":
                state["size"] = int(number or 24)
            elif word in (b"plain", b"pard"):
                state["bold"] = False if word == b"plain" else state["bold"]
            elif word == b"uc":
                state["after"] = int(number or 1)
            elif word == b"u" and number:
                out.append((chr(int(number) % 65536), state["bold"], state["size"]))
                ignore = state["after"]
        elif letter:
            if ignore:
                ignore -= 1
            else:
                out.append((bytes([int(letter, 16)]).decode(page, "replace"), state["bold"], state["size"]))
        elif sign in (b"\\", b"{", b"}"):
            out.append((sign.decode(), state["bold"], state["size"]))
        elif sign == b"~":
            out.append((" ", state["bold"], state["size"]))
        elif sign == b"_":
            out.append(("-", state["bold"], state["size"]))
        elif sign in (b"\r", b"\n"):
            out.append(("\n\n", None, 0))
        elif text:
            said = text.decode(page, "replace")
            said, ignore = said[ignore:], max(0, ignore - len(said))
            out.append((said, state["bold"], state["size"]))
        special = False
    return Opened("the document", lines=_rich_lines(out))


def _rich_lines(parts):
    """Pieces of text with their look as lines. Line breaks are pieces of their own."""
    sizes = sorted(size for text, bold, size in parts if bold is not None for _ in text)
    ordinary = sizes[len(sizes) // 2] if sizes else 24
    lines, now, blank = [], [], True
    for text, bold, size in [*parts, ("\n\n", None, 0)]:
        if "\n" not in text or bold is not None:
            now.append((text, bold, size))
            continue
        whole = re.sub(r"\s+", " ", "".join(piece for piece, _, _ in now)).strip()
        if whole:
            shown = [(bold, size) for piece, bold, size in now if piece.strip() and bold is not None]
            relative = max((size for _, size in shown), default=ordinary) / ordinary
            short = len(whole) < 90 and not whole.endswith((".", ",", ";"))
            heading = short and (relative >= 1.15 or bool(shown) and all(bold for bold, _ in shown))
            lines.append(Line(whole, round(relative, 2), heading, blank))
        blank = text == "\n\n"
        now = []
    return lines
