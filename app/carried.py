"""Recipes that travel inside the documents Ladle makes, so that a PDF, Word file or web page can be added again without loss.

What people see in a document is made for reading: amounts are rounded, and each step repeats what it needs. So the same
recipes are also in the file as data, in the schema.org form of recipes.as_schema(), where only a program looks:

    web page   a script of the type application/ld+json, which every recipe program understands
    Word       a part of its own in the file. It counts only as long as the text is the one it was made with, because
               somebody can change that in Word.
    PDF        an object that nothing on the pages refers to

Plain text and Markdown can't hide anything. Those are read by their layout, which is always the same (see documents.as_text
and as_markdown), so that also works after somebody changed a line in them.

put_in()    adds them to a finished document
take_out()  finds them in a file. A file without any is read like that of anybody else, by its text.
"""

import base64
import hashlib
import io
import json
import logging
import re
import zipfile
import zlib

log = logging.getLogger("ladle.carried")

PART = "customXml/ladle.json"  # in a Word file
RELATION = "https://schema.org/Recipe"  # what the Word file calls its relation to that part
MARK = b"/Type /LadleRecipes"  # in a PDF
MOST = 60_000_000  # bytes, once they are unpacked


def put_in(kind, data, recipes):
    """A document with its recipes in it. kind: a key of documents.FORMATS. Other kinds come back as they are."""
    adders = {"html": _in_html, "docx": _in_docx, "pdf": _in_pdf}
    return adders[kind](data, recipes) if kind in adders else data


def take_out(data):
    """The recipes that a file carries, as a list in the schema.org form. Empty when it has none."""
    try:
        if data[:5] == b"%PDF-":
            return _of_pdf(data)
        if data[:4] == b"PK\x03\x04":
            return _of_docx(data)
        return _of_html(data) or _of_plain(data.decode("utf-8", "replace"))
    except (ValueError, KeyError, OSError, zlib.error, zipfile.BadZipFile):
        log.info("What a file carries couldn't be read", exc_info=True)
        return []


def _list(text):
    """The recipes in some JSON."""
    found = json.loads(text)
    return [one for one in found if isinstance(one, dict)] if isinstance(found, list) else []


# --- web pages -----------------------------------------------------------------------------------

SCRIPT = '<script type="application/ld+json" data-ladle>'


def _in_html(data, recipes):
    """Before the end of the head. "</script>" in a recipe mustn't end it early."""
    said = json.dumps(recipes, ensure_ascii=False).replace("<", "\\u003c")
    return data.replace(b"</head>", f"{SCRIPT}{said}</script></head>".encode("utf-8", "replace"), 1)


def _of_html(data):
    """From our own script only. Those of other sites are read together with their page."""
    start = data.find(SCRIPT.encode())
    if start < 0:
        return []
    start += len(SCRIPT)
    return _list(data[start : data.index(b"</script>", start)].decode("utf-8"))


# --- Word ----------------------------------------------------------------------------------------


def _in_docx(data, recipes):
    """As a part that the document names, with the fingerprint of the text it goes with."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as old, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as new:
        for info in old.infolist():
            part = old.read(info)
            if info.filename == "[Content_Types].xml":
                kind = b'<Default Extension="json" ContentType="application/json"/>'
                part = re.sub(rb"(<Types\b[^>]*>)", rb"\1" + kind, part, count=1)
            elif info.filename == "word/_rels/document.xml.rels":
                link = f'<Relationship Id="rLadle" Type="{RELATION}" Target="../{PART}"/>'
                part = part.replace(b"</Relationships>", link.encode() + b"</Relationships>", 1)
            new.writestr(info.filename, part)
        said = {"text": _fingerprint(old), "recipes": recipes}
        new.writestr(PART, json.dumps(said, ensure_ascii=False))
    return out.getvalue()


def _of_docx(data):
    """Only while nobody has changed the document."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if PART not in archive.namelist() or archive.getinfo(PART).file_size > MOST:
            return []
        said = json.loads(archive.read(PART))
        return _list(json.dumps(said["recipes"])) if said["text"] == _fingerprint(archive) else []


def _fingerprint(archive):
    """Tells one text from another."""
    return hashlib.sha256(archive.read("word/document.xml")).hexdigest()


# --- PDF -----------------------------------------------------------------------------------------


def _in_pdf(data, recipes):
    """As one more object behind the end, the way PDF files are changed: with a short table that points to the first."""
    packed = base64.b85encode(
        zlib.compress(json.dumps(recipes, ensure_ascii=False).encode("utf-8", "replace"), 9)
    )
    size = re.findall(rb"/Size\s+(\d+)", data)
    root = re.findall(rb"/Root\s+(\d+\s+\d+\s+R)", data)
    before = re.findall(rb"startxref\s+(\d+)", data)
    # Not a PDF with a plain table at the end. Better without the recipe than damaged.
    if not size or not root or not before:
        return data
    number, start = int(size[-1]), len(data) + 1
    info = re.findall(rb"/Info\s+(\d+\s+\d+\s+R)", data)
    what = b"%d 0 obj\n<< %s /Length %d >>\nstream\n%s\nendstream\nendobj\n" % (
        number,
        MARK,
        len(packed),
        packed,
    )
    table = (
        b"xref\n%d 1\n%010d 00000 n \ntrailer\n<< /Size %d /Root %s%s /Prev %s >>\nstartxref\n%d\n%%%%EOF\n"
        % (
            number,
            start,
            number + 1,
            root[-1],
            b" /Info " + info[-1] if info else b"",
            before[-1],
            start + len(what),
        )
    )
    return data + b"\n" + what + table


def _of_pdf(data):
    """From the last such object, if the file is still as Ladle made it."""
    place = data.rfind(MARK)
    if place < 0:
        return []
    start = data.index(b"stream\n", place) + len(b"stream\n")
    unpack = zlib.decompressobj()
    text = unpack.decompress(base64.b85decode(data[start : data.index(b"\nendstream", start)]), MOST)
    return _list(text.decode("utf-8"))


# --- plain text and Markdown ---------------------------------------------------------------------

# The headings of both, as they stand in the file
HEADINGS = {
    "INGREDIENTS": "ingredients",
    "METHOD": "steps",
    "NOTES": "notes",
    "NUTRITION, one serving": "nutrition",
    "### Ingredients": "ingredients",
    "### Method": "steps",
    "### Notes": "notes",
    "### Nutrition, one serving": "nutrition",
}
TIMES = {"Prep": "prepTime", "Cook": "cookTime", "Total": "totalTime"}
FACT = re.compile(
    r"(?:^|, | · )(Prep|Cook|Total|Serves|Makes) (.+?)(?=$|(?:, | · )(?:Prep|Cook|Total|Serves|Makes) )"
)
NUTRIENTS = {
    "calories": "calories",
    "fat": "fatContent",
    "saturated fat": "saturatedFatContent",
    "trans fat": "transFatContent",
    "cholesterol": "cholesterolContent",
    "sodium": "sodiumContent",
    "carbohydrate": "carbohydrateContent",
    "fiber": "fiberContent",
    "sugars": "sugarContent",
    "protein": "proteinContent",
}


def _of_plain(text):
    """The recipes in a text or Markdown file with the layout of Ladle. Empty when it isn't one."""
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    # A title that is underlined, or that of the whole file and then the first one
    if re.match(r"(?:[^\n]+\n\n)?[^\n]+\n=+\n", text) and "\nINGREDIENTS\n" in text and "\nMETHOD\n" in text:
        parts = re.split(r"\n\n-{60}\n\n(?=[^\n]+\n=+\n)", text)
        parts[0] = re.sub(r"^[^\n]+\n\n(?=[^\n]+\n=+\n)", "", parts[0])
        parts = [re.sub(r"\n=+(?=\n|$)", "\n", part, count=1) for part in parts]
        return [_of_layout(part.split("\n"), str) for part in parts]
    if re.match(r"##? \S", text) and "\n### Ingredients\n" in text and "\n### Method\n" in text:
        several = len(re.findall(r"(?m)^### Ingredients$", text)) > 1
        parts = re.split(r"(?m)^(?=## )", text) if several else [text]
        return [_of_layout(part.split("\n"), _unmarked) for part in parts if "### Ingredients" in part]
    return []


def _unmarked(line):
    """A line of Markdown without its marks, which as_markdown() puts in front of anything that could be one."""
    line = re.sub(r"(?<!\\)\*\*|^(\s*)(?<!\\)\*(?=\S)|(?<=\S)(?<!\\)\*$", r"\1", line)
    return re.sub(r"\\([\\`*_\[\]<>])", r"\1", line)


def _of_layout(lines, plain):
    """One recipe in the schema.org form. plain: takes the marks off a line."""
    part, section, above = "", "", []
    title = plain(re.sub(r"^##? ", "", lines[0])).strip()
    ingredients, sections, steps, notes = [], [], [], []
    out = {"@type": "Recipe", "name": title}
    last = max(
        (n for n, line in enumerate(lines) if line.strip()), default=0
    )  # where it is from, if that is said
    for place, raw in enumerate(lines[1:], 1):
        if raw.strip() in HEADINGS:
            part, section = HEADINGS[raw.strip()], ""
            continue
        line = plain(raw).strip()
        origin = re.match(r"From(?::| (?=\[|\S))\s*(.+)$", raw.strip())
        if origin and place == last and part and part != "ingredients":
            out |= _origin(origin.group(1), plain)
        elif part == "notes":
            notes.append(line)
        elif not line:
            continue
        elif not part:
            above.append(line)
        elif part == "nutrition":
            if "Estimated from the ingredients" not in line:  # those are worked out again
                out["nutrition"] = _nutrition(line)
        elif part == "ingredients":
            if re.match(r"\s*-\s", raw):
                ingredients.append(re.sub(r"^-\s+", "", line))
                sections.append(section)
            elif raw.startswith("**") or line.endswith(":"):
                section = line.rstrip(":")
            else:
                ingredients.append(line)
                sections.append(section)
        elif re.match(r"\d+\. ", line):
            steps.append((section, re.sub(r"^\d+\. ", "", line)))
        elif re.match(r"   (?:\(.*\)|\*.*\*)$", raw):
            continue  # what the step uses, which only repeats the ingredients
        elif raw.startswith("**") or (line.endswith(":") and len(line) < 80):
            section = line.rstrip(":")
        elif steps:  # somebody went on with a step on a new line
            steps[-1] = (steps[-1][0], f"{steps[-1][1]} {line}")
        else:
            steps.append((section, line))
    about = []
    for line in above:
        found = FACT.findall(line)
        if found and re.match(r"(?:Prep|Cook|Total|Serves|Makes) ", line):
            out |= {TIMES[name]: value for name, value in found if name in TIMES}
            said = dict(found)
            out["recipeYield"] = said.get("Makes") or (
                f"{said['Serves']} servings" if "Serves" in said else None
            )
            if "Serves" in said:
                out["ladleServings"] = _amount(said["Serves"])
        else:
            about.append(line)
    out |= {"description": " ".join(about), "recipeIngredient": ingredients, "ladleSections": sections}
    out["comment"] = "\n".join(notes).strip()
    groups: list[dict] = []
    for name, step in steps:
        if not groups or groups[-1]["name"] != name:
            groups.append({"@type": "HowToSection", "name": name, "itemListElement": []})
        groups[-1]["itemListElement"].append({"@type": "HowToStep", "text": step})
    out["recipeInstructions"] = groups if any(one["name"] for one in groups) else [step for _, step in steps]
    return {name: value for name, value in out.items() if value or name == "ladleSections"}


def _amount(text):
    """The number in "4" or "2½"."""
    values = {"½": 0.5, "¼": 0.25, "¾": 0.75, "⅓": 1 / 3, "⅔": 2 / 3, "⅛": 0.125}
    whole = re.match(r"\d+(?:\.\d+)?", text)
    return (float(whole.group()) if whole else 0) + sum(values.get(letter, 0) for letter in text) or None


def _nutrition(line):
    """ "Calories 595, fat 14 g" as schema.org has it."""
    found = re.findall(r"([A-Za-z ]+?) (\d[\d.,]*(?: [a-z]+)?)(?=[,.]|$)", line)
    named = {NUTRIENTS.get(name.strip().lower()): value for name, value in found}
    return {"@type": "NutritionInformation", **{name: value for name, value in named.items() if name}}


def _origin(text, plain):
    """Who a recipe is from and where it is: "Maya Lopez, X Test https://x.test/lemon", or a link in Markdown."""
    link = re.match(r"\[(.*)\]\((\S+)\)$", text)
    address = link.group(2).replace("%29", ")") if link else (re.search(r"https?://\S+$", text) or [""])[0]
    names = plain(link.group(1)) if link else plain(text).removesuffix(address).strip()
    names = "" if names == address else names
    author, _, site = names.partition(", ")
    out = {
        "url": address,
        "author": {"@type": "Person", "name": author} if author else None,
        "ladleSource": site,
    }
    return {name: value for name, value in out.items() if value}
