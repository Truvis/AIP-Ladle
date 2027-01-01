"""Recipes as documents: PDF, Word, a web page, Markdown and plain text.

recipe_content() turns a recipe into plain pieces of text, scaled to the servings somebody wants. Each format below only
decides how those look. A document can hold one recipe or a whole collection, which then gets a cover and a contents page.

PDFs are made with ReportLab and Word files with python-docx. The fonts for PDFs are in app/fonts: DM Sans, and DejaVu for
letters it doesn't have, such as Greek and Cyrillic. Chinese, Japanese and Korean use fonts that PDF readers bring along.
"""

import io
import re
from functools import cache, partial
from html import escape
from pathlib import Path

from . import images, nutrition
from .recipes import safe_url

FORMATS = {  # what each is called, its ending and its type
    "pdf": ("PDF", "application/pdf"),
    "docx": ("Word", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "html": ("Web page", "text/html; charset=utf-8"),
    "md": ("Markdown", "text/markdown; charset=utf-8"),
    "txt": ("Text", "text/plain; charset=utf-8"),
    "json": ("Recipe file", "application/json"),
}
GREEN, GRAY, LINE = "#1b7a43", "#5d6660", "#d9ded9"
FONTS = Path(__file__).with_name("fonts")

# --- amounts -------------------------------------------------------------------------------------
#
# The same rules as in app/static/js/units.js, so that a document shows what the page shows.

FRACTIONS = ((1 / 8, "⅛"), (1 / 4, "¼"), (1 / 3, "⅓"), (3 / 8, "⅜"), (1 / 2, "½"), (5 / 8, "⅝"), (2 / 3, "⅔"))
FRACTIONS += ((3 / 4, "¾"), (7 / 8, "⅞"))
METRIC = ("g", "kg", "mg", "ml", "cl", "dl", "l")
SAME_FOR_MANY = ("tsp", "tbsp", "fl oz", "oz", "lb", *METRIC)
PLURALS = {"bunch": "bunches", "box": "boxes", "pinch": "pinches", "dash": "dashes", "spritz": "spritzes"}
PLURALS |= {"splash": "splashes", "inch": "inches"}


def show_number(value, unit=""):
    """A number the way a cook writes it: 0.333 is "⅓", 2.5 is "2½". Metric amounts stay in decimals."""
    if unit in METRIC:
        return f"{value:.0f}" if value >= 20 else f"{max(round(value, 1), 0.1):g}"
    if value >= 20:
        return f"{value:.0f}"
    whole = int(value + 1e-6)
    rest = value - whole
    if rest < 0.04:
        return str(whole) if whole else ("⅛" if value > 0 else "0")
    if rest > 0.96:
        return str(whole + 1)
    nearest, sign = min(FRACTIONS, key=lambda one: abs(one[0] - rest))
    return f"{whole or ''}{sign}" if abs(nearest - rest) < 0.045 else f"{value:.2f}".rstrip("0")


def show_amount(qty, unit, up_to=None):
    """An amount with its unit: "1½ cups", "3–4 cloves". Empty when there is none."""
    if qty is None:
        return ""
    word = unit
    if unit and unit not in SAME_FOR_MANY and (up_to or qty) > 1:
        word = PLURALS.get(unit, f"{unit}s")
    end = f"–{show_number(up_to, unit)}" if up_to else ""
    return f"{show_number(qty, unit)}{end}{f' {word}' if word else ''}"


def _ingredient(item, factor):
    """(amount, text) of one line, for some multiple of the servings."""
    if item["qty"] is None:
        hint = ""
        if (
            factor != 1 and item["alt_qty"]
        ):  # "juice of 1 lime": the text can't be scaled, so the amount is added
            hint = f" ({show_amount(item['alt_qty'] * factor, item['alt_unit'])} for these servings)"
        return "", item["original"] + hint
    up_to = item["qty_max"] * factor if item["qty_max"] else None
    text = item["rest"]
    if factor != 1 and item["alt_unit"] and item["unit"] not in ("", "can", "jar", "package", "bag", "box"):
        text = re.sub(r"^\s*\([^)]*\)\s*", "", text)  # "(240 g)" would be wrong now
    for other in item["more"]:
        if other["part"] == "+":
            amount, rest = _ingredient({**other, "more": []}, factor)
            text += f" + {amount} {rest}"
    return show_amount(item["qty"] * factor, item["unit"], up_to), text


# These stay as they are after any number: "2 corn", "10 garlic"
UNCOUNTED = (
    r"(?:s|sh|ch|corn|fish|garlic|rice|ginger|butter|broth|flour|milk|oil|salt|water|cheese|cream|beef|pork|lamb|salmon|shrimp|"
    r"sauce|vinegar|honey|wine|bacon|spinach|cilantro|parsley|thyme|sage|dill|mint|basil|oregano|lettuce|celery|okra|puree|paste)$"
)
# Names that end in "s" and are no plurals
SINGULAR = r"(?:ss|us|chives|oats|grits|molasses|noodles|brussels|swiss|flakes|greens|sprouts|seeds|nuts|leaves|capers|peas)$"


def _counted(name, qty):
    """A food after a number: "3 oranges", "2 limes", but "1 egg" and "½ carrot". The same as shortName() in units.js."""
    if qty <= 1:
        if not name.endswith("s") or re.search(SINGULAR, name):
            return name
        if re.search(r"(?:potato|tomato|mango|chili)es$", name):
            return name[:-2]
        is_y = re.search(r"[^aeiou]ies$", name) and not re.search(
            r"(?:cook|brown|smooth|chil|vegg)ies$", name
        )
        return f"{name[:-3]}y" if is_y else name[:-1]
    if re.search(UNCOUNTED, name):
        return name
    if re.search(r"(?:potato|tomato|mango)$", name):
        return f"{name}es"
    if re.search(r"(?:leaf|loaf)$", name):
        return f"{name[:-1]}ves"
    return f"{name[:-1]}ies" if re.search(r"[^aeiou]y$", name) else f"{name}s"


def _step_amounts(step, items, factor):
    """What goes into a step, with amounts: "2 tbsp olive oil, 1 lime". See steps.explain() for "uses" and "own"."""
    out = []
    for place in step["about"]["uses"]:
        item, own = items[place], step["about"]["own"].get(place)
        name = (item["food"] or item["name"] or "").strip()
        if own and "said" in own:  # it isn't known how much, or the list doesn't say
            out += [] if own["said"] else [name]
            continue
        if own:
            qty, unit, up_to = own["qty"], own["unit"], own["qty_max"]
        elif item["qty"] is not None:
            qty, unit, up_to = item["qty"], item["unit"], item["qty_max"]
        else:
            qty, unit, up_to = item["alt_qty"], item["alt_unit"], None
        name = name.removeprefix("canned ") if unit == "can" else name  # not "1 can canned tomatoes"
        amount = show_amount(qty * factor, unit, up_to and up_to * factor)
        name = name if unit else _counted(name, qty * factor)
        for other in item["more"] if not own else ():
            name += (
                f" and {other['food'] or other['name']}" if other["part"] == "&" else ""
            )  # "salt and pepper"
        take = item.get("take")  # "1 tsp lemon zest", and "2 lemons (zest)"
        out.append(f"{amount} {name}{f' {take}' if unit else f' ({take})'}" if take else f"{amount} {name}")
        for other in item["more"] if not own else ():  # "1 tbsp sugar + ½ tsp salt"
            if other["part"] == "+":
                more, rest = _ingredient({**other, "more": []}, factor)
                out.append(f"{more} {other['food'] or rest}".strip())
    return out


# --- what is in a document -----------------------------------------------------------------------


def _minutes(value):
    """ "1 hr 20 min" for 80."""
    hours, rest = divmod(value, 60)
    return " ".join(
        filter(None, (f"{hours} hr" if hours else "", f"{rest} min" if rest or not hours else ""))
    )


def _groups(rows, value):
    """[(section, [value(row), ...])] for rows that follow each other."""
    out: list[tuple[str, list]] = []
    for row in rows:
        if not out or out[-1][0] != row["section"]:
            out.append((row["section"], []))
        out[-1][1].append(value(row))
    return out


def recipe_content(recipe, servings=None):
    """The pieces of a recipe for a document.

    recipe:   from recipes.full()
    servings: how many to write it for. Nutrition is for one serving, so that doesn't change.
    """
    # What amounts are multiplied with
    factor = servings / recipe["servings"] if servings and recipe["servings"] else 1
    facts = [
        (label, _minutes(recipe[name]))
        for label, name in (("Prep", "prep_min"), ("Cook", "cook_min"), ("Total", "total_min"))
        if recipe[name]
    ]
    if recipe["servings"]:
        facts.append(("Serves", show_number(servings or recipe["servings"])))
    if (
        # "Makes 24 cookies" is wrong once the recipe is for more people, and "4 servings" says nothing new
        recipe["yield_text"]
        and factor == 1
        and not re.fullmatch(r"[\d.]+( servings?)?", recipe["yield_text"])
    ):
        facts.append(("Makes", recipe["yield_text"]))
    number = iter(range(1, 10_000))

    def step(row):
        """A step with its number and how much goes into it."""
        about = row.get("about")  # not there when recipes.full() was asked to do without
        uses = ", ".join(_step_amounts(row, recipe["ingredients"], factor)) if about else ""
        notes = about["notes"] if about else ""
        return {"number": next(number), "text": row["text"], "uses": uses, "notes": notes or ""}

    label = []
    if recipe["facts"] and recipe["facts"]["facts"]:
        for name, value in recipe["facts"]["facts"].items():
            unit = nutrition.FACTS[name][1]
            label.append((NUTRITION_NAMES[name], f"{value:.0f}" + ("" if name == "calories" else f" {unit}")))
    by = [recipe["author"], recipe["source_name"]]
    return {
        "title": recipe["title"],
        "description": recipe["description"],
        "facts": facts,
        "ingredients": _groups(recipe["ingredients"], lambda item: _ingredient(item, factor)),
        "steps": _groups(recipe["steps"], step),
        "notes": recipe["notes"],
        "nutrition": label,
        "estimate": bool(label) and recipe["facts"]["source"] == "estimate",
        "source": ", ".join(dict.fromkeys(filter(None, by))),
        "source_url": recipe["source_url"],
        "tags": [tag["name"] for tag in recipe["tags"] if tag["kind"] not in ("ingredient", "staple")],
        "image": recipe["images"][0] if recipe["images"] else None,
        "scaled": factor != 1,
        "servings": servings if factor != 1 else recipe["servings"],
    }


NUTRITION_NAMES = {
    "calories": "Calories",
    "fat": "Fat",
    "saturated_fat": "Saturated fat",
    "trans_fat": "Trans fat",
    "cholesterol": "Cholesterol",
    "sodium": "Sodium",
    "carbs": "Carbohydrate",
    "fiber": "Fiber",
    "sugar": "Sugars",
    "added_sugar": "Added sugars",
    "protein": "Protein",
}


def picture(image_id, width):
    """A recipe's picture as JPEG bytes, or None. Word and mail programs can't show the WebP files it is kept in."""
    from PIL import Image

    try:
        with Image.open(images.path(image_id, "full")) as image:
            smaller = image.convert("RGB")
            smaller.thumbnail((width, width))
            out = io.BytesIO()
            smaller.save(out, "JPEG", quality=82)
            return out.getvalue(), smaller.size
    except (OSError, ValueError, TypeError):
        return None, None


def _nutrition_line(content):
    """The nutrition as one sentence."""
    facts = ", ".join(f"{name.lower()} {value}" for name, value in content["nutrition"])
    return (
        f"{facts[:1].upper()}{facts[1:]}.{' Estimated from the ingredients.' if content['estimate'] else ''}"
    )


# --- text ----------------------------------------------------------------------------------------


def as_text(contents, title="", pictures=True):
    """Plain text, for reading anywhere."""
    out = [title.upper(), ""] if title and len(contents) > 1 else []
    for number, one in enumerate(contents):
        if number:
            out += ["", "-" * 60, ""]
        out += [one["title"], "=" * len(one["title"])]
        out += [one["description"]] if one["description"] else []
        out += [", ".join(f"{label} {value}" for label, value in one["facts"])] if one["facts"] else []
        out += ["", "INGREDIENTS"]
        for section, rows in one["ingredients"]:
            out += ["", f"{section}:"] if section else []
            out += [f"- {f'{amount} {text}'.strip()}" for amount, text in rows]
        out += ["", "METHOD"]
        for section, steps in one["steps"]:
            out += ["", f"{section}:"] if section else []
            for step in steps:
                out += [f"{step['number']}. {step['text']}"]
                out += [f"   ({step['uses']})"] if step["uses"] else []
        out += ["", "NOTES", one["notes"]] if one["notes"] else []
        out += ["", "NUTRITION, one serving", _nutrition_line(one)] if one["nutrition"] else []
        source = " ".join(filter(None, (one["source"], one["source_url"])))
        out += ["", f"From: {source}"] if source else []
    return "\n".join(out) + "\n"


def as_markdown(contents, title="", pictures=True):
    """Markdown, for note apps such as Obsidian."""
    safe = lambda text: re.sub(r"([\\`*_\[\]<>])", r"\\\1", text)
    out = [f"# {safe(title)}", ""] if title and len(contents) > 1 else []
    for one in contents:
        out += [f"{'##' if len(contents) > 1 else '#'} {safe(one['title'])}", ""]
        out += [safe(one["description"]), ""] if one["description"] else []
        out += (
            [" · ".join(f"**{label}** {safe(value)}" for label, value in one["facts"]), ""]
            if one["facts"]
            else []
        )
        out += ["### Ingredients", ""]
        for section, rows in one["ingredients"]:
            out += [f"**{safe(section)}**", ""] if section else []
            out += [f"- {f'**{amount}** ' if amount else ''}{safe(text)}" for amount, text in rows] + [""]
        out += ["### Method", ""]
        for section, steps in one["steps"]:
            out += [f"**{safe(section)}**", ""] if section else []
            for step in steps:
                out += [f"{step['number']}. {safe(step['text'])}"]
                out += [f"   *{safe(step['uses'])}*"] if step["uses"] else []
            out += [""]
        out += ["### Notes", "", safe(one["notes"]), ""] if one["notes"] else []
        out += ["### Nutrition, one serving", "", _nutrition_line(one), ""] if one["nutrition"] else []
        if one["source_url"]:
            out += [
                f"From [{safe(one['source'] or one['source_url'])}]({one['source_url'].replace(')', '%29')})",
                "",
            ]
        elif one["source"]:
            out += [f"From {safe(one['source'])}", ""]
    return "\n".join(out).rstrip() + "\n"


# --- a web page, also used for mail --------------------------------------------------------------


def html_recipe(one, address=""):
    """One recipe as HTML with its styles in the tags themselves, because mail programs ignore the rest.

    address: of the picture. "" leaves it out.
    """
    small = f"color:{GRAY};font-size:14px"
    out = [f'<h1 style="font-size:28px;line-height:1.2;margin:0 0 8px">{escape(one["title"])}</h1>']
    if one["description"]:
        out.append(f'<p style="margin:0 0 12px;color:{GRAY}">{escape(one["description"])}</p>')
    if one["facts"]:
        facts = " &nbsp; ".join(f"<b>{escape(label)}</b> {escape(value)}" for label, value in one["facts"])
        out.append(f'<p style="margin:0 0 16px">{facts}</p>')
    if address:
        out.append(
            f'<img src="{escape(address)}" alt="" style="width:100%;max-width:640px;border-radius:12px;display:block">'
        )
    # Mail programs know tables and styles on each tag, and little else
    heading = lambda text: f'<h2 style="font-size:20px;margin:28px 0 8px">{escape(text)}</h2>'
    group = lambda text: f'<h3 style="font-size:16px;margin:16px 0 4px">{escape(text)}</h3>' if text else ""
    out.append(heading("Ingredients"))
    for section, rows in one["ingredients"]:
        cells = "".join(
            f'<tr><td width="96" style="padding:5px 12px 5px 0;text-align:right;vertical-align:top;font-weight:bold">'
            f'{escape(amount)}</td><td style="padding:5px 0;border-bottom:1px solid {LINE}">{escape(text)}</td></tr>'
            for amount, text in rows
        )
        out.append(
            f'{group(section)}<table role="presentation" style="border-collapse:collapse;width:100%">{cells}</table>'
        )
    out.append(heading("Method"))
    for section, steps in one["steps"]:
        out.append(group(section))
        for step in steps:
            uses = f'<br><span style="{small}">{escape(step["uses"])}</span>' if step["uses"] else ""
            out.append(
                f'<p style="margin:0 0 14px"><b style="color:{GREEN}">{step["number"]}.</b> {escape(step["text"])}{uses}</p>'
            )
    if one["notes"]:
        out.append(heading("Notes") + f'<p style="white-space:pre-line">{escape(one["notes"])}</p>')
    if one["nutrition"]:
        out.append(heading("Nutrition, one serving") + f"<p>{escape(_nutrition_line(one))}</p>")
    if one["source_url"] and re.match(r"https?://", one["source_url"]):
        link = f'<a href="{escape(one["source_url"])}" style="color:{GREEN}">{escape(one["source"] or one["source_url"])}</a>'
        out.append(f'<p style="{small}">From {link}</p>')
    elif one["source"]:
        out.append(f'<p style="{small}">From {escape(one["source"])}</p>')
    return "\n".join(out)


def html_page(title, body):
    """A whole page around some HTML."""
    return (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{escape(title)}</title>'
        '<meta name="viewport" content="width=device-width, initial-scale=1"></head>'
        '<body style="margin:0;background:#ffffff"><div style="max-width:680px;margin:0 auto;padding:24px;color:#16201a;'
        f"font:16px/1.55 -apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif\">{body}</div></body></html>"
    )


def as_html(contents, title="", pictures=True):
    """One web page that has everything in it, pictures too."""
    import base64

    parts = []
    for one in contents:
        data = picture(one["image"], 1200)[0] if pictures and one["image"] else None
        parts.append(
            html_recipe(one, f"data:image/jpeg;base64,{base64.b64encode(data).decode()}" if data else "")
        )
    between = f'<hr style="border:0;border-top:1px solid {LINE};margin:48px 0">'
    top = f'<h1 style="font-size:34px">{escape(title)}</h1>' if title and len(contents) > 1 else ""
    return html_page(title or contents[0]["title"], top + between.join(parts))


# --- Word ----------------------------------------------------------------------------------------

UNPRINTABLE = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]"
)  # Word files can't hold these


def as_docx(contents, title="", pictures=True):
    """A Word document with real headings and lists, so that it can be edited and gets a contents list."""
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Inches, Pt, RGBColor

    doc = Document()
    clean = partial(UNPRINTABLE.sub, "")
    page = doc.sections[0]
    page.left_margin = page.right_margin = Inches(0.9)
    page.top_margin = page.bottom_margin = Inches(0.8)
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Calibri", Pt(11)
    normal.paragraph_format.space_after = Pt(6)
    for level, size in ((1, 24), (2, 15), (3, 12)):
        style = doc.styles[f"Heading {level}"]
        style.font.name, style.font.size = "Calibri", Pt(size)
        style.font.color.rgb = RGBColor(0x16, 0x20, 0x1A)
        style.element.rPr.rFonts.attrib.clear()  # the theme's own font would win otherwise
        style.element.rPr.rFonts.set(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}ascii", "Calibri"
        )
        style.element.rPr.rFonts.set(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}hAnsi", "Calibri"
        )
    gray = RGBColor(0x5D, 0x66, 0x60)
    doc.core_properties.title = clean(title or contents[0]["title"])[:250]
    doc.core_properties.author = ""

    if title and len(contents) > 1:
        doc.add_heading(clean(title), 0)
        for one in contents:
            doc.add_paragraph(clean(one["title"]), style="List Bullet")
        doc.add_page_break()

    for number, one in enumerate(contents):
        if number:
            doc.add_page_break()
        doc.add_heading(clean(one["title"]), 1)
        if one["description"]:
            doc.add_paragraph().add_run(clean(one["description"])).font.color.rgb = gray
        if one["facts"]:
            line = doc.add_paragraph()
            for place, (label, value) in enumerate(one["facts"]):
                line.add_run(f"{'     ' if place else ''}{label} ").bold = True
                line.add_run(clean(value))
        data, size = picture(one["image"], 1200) if pictures and one["image"] else (None, None)
        if data:
            width = min(6.2, 3.4 * size[0] / size[1])
            doc.add_picture(io.BytesIO(data), width=Inches(width))
        doc.add_heading("Ingredients", 2)
        for section, rows in one["ingredients"]:
            if section:
                doc.add_heading(clean(section), 3)
            grid = doc.add_table(rows=0, cols=2)
            grid.alignment, grid.autofit = WD_TABLE_ALIGNMENT.LEFT, False
            grid.columns[0].width, grid.columns[1].width = Inches(1.3), Inches(5.3)
            for amount, text in rows:
                cells = grid.add_row().cells
                cells[0].width, cells[1].width = Inches(1.3), Inches(5.3)
                for cell, words in zip(cells, (amount, text), strict=True):
                    paragraph = cell.paragraphs[0]
                    paragraph.paragraph_format.space_after = Pt(2)
                    paragraph.add_run(clean(words)).bold = cell is cells[0]
                cells[0].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
        doc.add_heading("Method", 2)
        for section, steps in one["steps"]:
            if section:
                doc.add_heading(clean(section), 3)
            for step in steps:
                paragraph = doc.add_paragraph()
                paragraph.paragraph_format.left_indent = Inches(0.35)
                paragraph.paragraph_format.first_line_indent = Inches(-0.35)
                paragraph.paragraph_format.tab_stops.add_tab_stop(Inches(0.35))
                run = paragraph.add_run(f"{step['number']}.\t")
                run.bold = True
                paragraph.add_run(clean(step["text"]))
                if step["uses"]:
                    paragraph.paragraph_format.space_after = Pt(1)
                    paragraph.paragraph_format.keep_with_next = True
                    below = doc.add_paragraph()
                    below.paragraph_format.left_indent = Inches(0.35)
                    uses = below.add_run(clean(step["uses"]))
                    uses.font.size, uses.font.color.rgb = Pt(9.5), gray
        if one["notes"]:
            doc.add_heading("Notes", 2)
            for part in clean(one["notes"]).splitlines():
                if part.strip():
                    doc.add_paragraph(part.strip())
        if one["nutrition"]:
            doc.add_heading("Nutrition, one serving", 2)
            doc.add_paragraph(clean(_nutrition_line(one)))
        source = " ".join(filter(None, (one["source"], one["source_url"])))
        if source:
            run = doc.add_paragraph().add_run(clean(f"From {source}"))
            run.font.size, run.font.color.rgb = Pt(9.5), gray
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


# --- PDF -----------------------------------------------------------------------------------------

EAST_ASIAN = (  # fonts every PDF reader knows, so they aren't in the file: letters they are for, name
    (re.compile("[\u3040-\u30ff]"), "HeiseiKakuGo-W5"),
    (re.compile("[\uac00-\ud7af\u1100-\u11ff]"), "HYGothic-Medium"),
    (re.compile("[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]"), "STSong-Light"),
)


@cache
def _pdf_fonts():
    """Register the fonts. Returns the letters DM Sans and the fallback font have."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfbase.ttfonts import TTFont

    for family, file in (("Body", "dmsans"), ("Other", "fallback")):
        for name, weight in ((family, "regular"), (f"{family}-Bold", "bold")):
            pdfmetrics.registerFont(TTFont(name, str(FONTS / f"{file}-{weight}.ttf")))
        pdfmetrics.registerFontFamily(family, family, f"{family}-Bold", family, f"{family}-Bold")
    for _, name in EAST_ASIAN:
        pdfmetrics.registerFont(UnicodeCIDFont(name))
    return tuple(set(pdfmetrics.getFont(name).face.charToGlyph) for name in ("Body", "Other"))


def _font_of(char, asian):
    """The font for a letter: "" for the usual one, None when no font has it."""
    usual, other = _pdf_fonts()
    if ord(char) in usual or char in "\n\t":
        return ""
    if ord(char) in other:
        return "Other"
    return asian if any(letters.match(char) for letters, _ in EAST_ASIAN) else None


def _rich(text):
    """Text for ReportLab, with letters that DM Sans lacks set in a font that has them. Emoji are left out."""
    asian = next((name for letters, name in EAST_ASIAN if letters.search(text)), EAST_ASIAN[-1][1])
    out, font = [], ""
    for char in text:
        wanted = _font_of(char, asian)
        if wanted is None:
            continue
        if wanted != font:
            out.append(("</font>" if font else "") + (f'<font name="{wanted}">' if wanted else ""))
            font = wanted
        out.append(escape(char).replace("\n", "<br/>"))
    return "".join(out) + ("</font>" if font else "")


def as_pdf(contents, title="", pictures=True):
    """A PDF on letter paper. With several recipes it has a cover, a contents page with links, and bookmarks."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import (
        BaseDocTemplate,
        CondPageBreak,
        Frame,
        Image,
        KeepTogether,
        PageBreak,
        PageTemplate,
        Paragraph,
        Spacer,
        Table,
        TableStyle,
    )
    from reportlab.platypus.tableofcontents import TableOfContents

    _pdf_fonts()
    make = partial(
        ParagraphStyle, fontName="Body", fontSize=10.5, leading=15, textColor=colors.HexColor("#16201a")
    )
    body = make("body")
    quiet = make("quiet", fontSize=9, leading=12.5, textColor=colors.HexColor(GRAY))
    styles = {
        "title": make("title", fontName="Body-Bold", fontSize=24, leading=28, spaceAfter=6),
        "h2": make("h2", fontName="Body-Bold", fontSize=14, leading=18, spaceBefore=14, spaceAfter=5),
        "h3": make("h3", fontName="Body-Bold", fontSize=11, leading=15, spaceBefore=6, spaceAfter=2),
        "cover": make("cover", fontName="Body-Bold", fontSize=38, leading=44, spaceAfter=10),
        "amount": make("amount", fontName="Body-Bold", alignment=TA_RIGHT),
        "number": make("number", fontName="Body-Bold", textColor=colors.HexColor(GREEN)),
    }
    name = title or contents[0]["title"]
    several = len(contents) > 1

    class Document(BaseDocTemplate):
        """Tells the contents page and the bookmarks where each recipe starts."""

        def afterFlowable(self, flowable):  # noqa: N802 (ReportLab calls it this)
            """Called for each thing that is put on a page. At the start of a recipe, sets a bookmark for the list of contents."""
            place = getattr(flowable, "recipe", None)
            if place is not None:
                key = f"recipe-{place}"
                self.canv.bookmarkPage(key)
                self.canv.addOutlineEntry(contents[place]["title"][:120], key, 0)
                self.notify("TOCEntry", (0, _rich(contents[place]["title"]), self.page, key))

    def footer(canvas, doc):
        """The page number, and which book this is."""
        canvas.saveState()
        canvas.setFont("Body", 8.5)
        canvas.setFillColor(colors.HexColor(GRAY))
        canvas.drawRightString(doc.pagesize[0] - doc.rightMargin, 0.45 * inch, str(doc.page))
        canvas.restoreState()

    out = io.BytesIO()
    doc = Document(
        out,
        pagesize=letter,
        leftMargin=0.8 * inch,
        rightMargin=0.8 * inch,
        topMargin=0.75 * inch,
        bottomMargin=0.8 * inch,
        title=UNPRINTABLE.sub("", name),
        author="",
    )
    frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, 0, 0, 0, 0)
    doc.addPageTemplates([PageTemplate(id="page", frames=[frame], onPage=footer)])

    def rows(cells, widths, line=True):
        """A list set in two columns that can go on over a page."""
        look = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (0, -1), 0)]
        look += [("RIGHTPADDING", (0, 0), (0, -1), 8), ("LEFTPADDING", (1, 0), (1, -1), 0)]
        look += [("RIGHTPADDING", (1, 0), (1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 2.5)]
        look += [("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
        if line:
            look.append(("LINEBELOW", (1, 0), (1, -1), 0.5, colors.HexColor(LINE)))
        # A very long step may be split between two pages. A short one stays whole.
        return Table(cells, colWidths=widths, style=TableStyle(look), splitInRow=1, hAlign="LEFT")

    story = []
    if several:
        story += [Spacer(1, 2.2 * inch), Paragraph(_rich(name), styles["cover"])]
        story += [
            Paragraph(f"{len(contents)} recipes", quiet),
            PageBreak(),
            Paragraph("Contents", styles["title"]),
        ]
        contents_page = TableOfContents(dotsMinLevel=0)
        contents_page.levelStyles = [make("toc", leading=20)]
        story += [contents_page, PageBreak()]

    for place, one in enumerate(contents):
        if place:
            story.append(PageBreak())
        heading = Paragraph(_rich(one["title"]), styles["title"])
        heading.recipe = place if several else None
        story.append(heading)
        if one["description"]:
            story += [Paragraph(_rich(one["description"]), quiet), Spacer(1, 4)]
        if one["facts"]:
            facts = "&nbsp;&nbsp;&nbsp;&nbsp;".join(
                f"<b>{label}</b> {_rich(value)}" for label, value in one["facts"]
            )
            story += [Paragraph(facts, body), Spacer(1, 6)]
        data, size = picture(one["image"], 1400) if pictures and one["image"] else (None, None)
        if data:
            scale = min(doc.width / size[0], 2.9 * inch / size[1])
            story += [Image(io.BytesIO(data), size[0] * scale, size[1] * scale, hAlign="LEFT"), Spacer(1, 4)]
        story.append(Paragraph("Ingredients", styles["h2"]))
        wide = max((len(amount) for _, lines in one["ingredients"] for amount, _ in lines), default=0)
        first = min(1.5, 0.35 + 0.085 * wide) * inch if wide else 0.15 * inch  # the same for every group
        for section, lines in one["ingredients"]:
            cells = [
                [Paragraph(_rich(amount), styles["amount"]), Paragraph(_rich(text), body)]
                for amount, text in lines
            ]
            if section:
                story += [CondPageBreak(0.9 * inch), Paragraph(_rich(section), styles["h3"])]
            story.append(rows(cells, [first, doc.width - first]))
        story += [CondPageBreak(1.2 * inch), Paragraph("Method", styles["h2"])]
        for section, steps in one["steps"]:
            if section:
                story += [CondPageBreak(0.9 * inch), Paragraph(_rich(section), styles["h3"])]
            for step in steps:
                words = [Paragraph(_rich(step["text"]), body)]
                words += [Paragraph(_rich(step["uses"]), quiet)] if step["uses"] else []
                cells = [[Paragraph(f"{step['number']}", styles["number"]), words]]
                story.append(rows(cells, [0.32 * inch, doc.width - 0.32 * inch], line=False))
        if one["notes"]:
            story += [CondPageBreak(1 * inch), Paragraph("Notes", styles["h2"])]
            story += [Paragraph(_rich(part), body) for part in one["notes"].splitlines() if part.strip()]
        if one["nutrition"]:
            text = Paragraph(_rich(_nutrition_line(one)), body)
            story.append(KeepTogether([Paragraph("Nutrition, one serving", styles["h2"]), text]))
        if one["source"] or one["source_url"]:
            said = _rich(one["source"] or one["source_url"])
            if re.match(r"https?://", one["source_url"] or ""):
                said = f'<link href="{escape(one["source_url"])}" color="{GREEN}">{said}</link>'
            story += [Spacer(1, 10), Paragraph(f"From {said}", quiet)]
    doc.multiBuild(story) if several else doc.build(story)
    return out.getvalue()


MAKERS = {"pdf": as_pdf, "docx": as_docx, "html": as_html, "md": as_markdown, "txt": as_text}


def make(kind, contents, title="", pictures=True):
    """A document as bytes. kind: a key of FORMATS, except json, which recipes.as_schema() makes."""
    contents = [{**one, "source_url": safe_url(one["source_url"])} for one in contents]
    made = MAKERS[kind](contents, title, pictures)
    return made if isinstance(made, bytes) else UNPRINTABLE.sub("", made).encode("utf-8", "replace")


def file_name(title, kind):
    """A name for the file that every computer accepts."""
    plain = re.sub(r"[^\w\s.-]+", "", UNPRINTABLE.sub("", title)).strip(" .")
    return f"{re.sub(r'\s+', ' ', plain)[:80] or 'recipes'}.{kind}"
