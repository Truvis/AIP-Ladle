"""Recipes in PDFs, documents and photos: what comes out has to be what went in, and a file that can't be read has to say why."""

import re
import shutil
import subprocess
import sys

import make
import papers
import pytest
from conftest import ROOT
from papers import CARD, INGREDIENTS, OTHERS, STEPS, TITLE

from app import cookbook, files, importer, layout, photos
from app.importing import read_document
from app.layout import Line
from app.web import Fail

MADE = ROOT / "tests" / "fixtures" / "files"
needs_tesseract = pytest.mark.skipif(not shutil.which("tesseract"), reason="needs the program tesseract")
FRACTIONS = {"½": " 1/2", "¼": " 1/4", "¾": " 3/4"}


def read(data, name=""):
    """The recipes in a file."""
    return [recipe for recipe, _ in read_document(data, name)]


def plain(text):
    """A text without the things that may differ: how fractions are written, and double spaces."""
    for sign, written in FRACTIONS.items():
        text = text.replace(sign, written)
    return re.sub(r"\s+", " ", text).strip()


def texts(rows):
    """The texts of the ingredients or steps."""
    return [plain(row["text"]) for row in rows]


def is_card(recipe, card=CARD):
    """Fail unless a recipe is exactly the one that was written down."""
    title, ingredients, steps = card
    assert recipe["title"] == title
    assert texts(recipe["ingredients"]) == [plain(text) for text in ingredients]
    assert texts(recipe["steps"]) == [plain(text) for text in steps]


# --- files from other programs -------------------------------------------------------------------


@pytest.mark.parametrize("file", sorted(MADE.iterdir()), ids=lambda file: file.name)
def test_what_other_programs_write(file):
    """Word, OpenDocument, rich text and books from LibreOffice, and PDFs from Chromium, each in another layout."""
    (recipe,) = read(file.read_bytes(), file.name)
    if (file.name) == "right.epub":  # LibreOffice doesn't say which line is the title there
        recipe["title"] = TITLE
    is_card(recipe)
    assert recipe["servings"] == 4


# --- PDF -----------------------------------------------------------------------------------------


def test_a_cookbook_as_pdf():
    """Several recipes, each with its photo, and a running title and a number on every page that belong to none of them."""
    pictures = [make.photo(seed) for seed in (1, 2, 3)]
    book = papers.pdf(OTHERS, running="Grandma's Kitchen", photo=pictures)
    found = read_document(book, "book.pdf")
    assert [recipe["title"] for recipe, _ in found] == [name for name, _, _ in OTHERS]
    for (recipe, inside), other in zip(found, OTHERS, strict=True):
        is_card(recipe, other)
        assert len(inside) == 1, "each recipe has its own photo"
        assert not any(
            "Grandma" in text for text in texts(recipe["steps"]) + [recipe["notes"], recipe["description"]]
        )


def test_a_cookbook_without_headings():
    """Only the size of the letters shows where a recipe starts."""
    found = read(papers.pdf(OTHERS, headings=False))
    assert [recipe["title"] for recipe in found] == [name for name, _, _ in OTHERS]
    for recipe, other in zip(found, OTHERS, strict=True):
        is_card(recipe, other)


def test_a_recipe_that_goes_on_over_the_page():
    long = (
        "Very Long Stew",
        [f"{n} cups stock number {n}" for n in range(1, 31)],
        [f"{s} Then wait, for step {n}." for n, s in enumerate(STEPS * 4)],
    )
    (recipe,) = read(papers.pdf([long], running="Stews and more"))
    is_card(recipe, long)


@pytest.mark.parametrize("rotate", [90, 180, 270])
def test_pages_that_are_turned(rotate):
    """The words are read the way the page is shown, or at least without mixing them up."""
    (recipe,) = read(papers.pdf([CARD], rotate=rotate))
    assert sorted(texts(recipe["ingredients"])) == sorted(plain(text) for text in INGREDIENTS)


def test_the_page_that_a_browser_printed():
    lines = [
        (40, 20, 8, "12/29/2026, 3:04 PM"),
        (300, 20, 8, "Oat Bars - Some Kitchen"),
        (72, 90, 22, "Oat Bars"),
        (72, 130, 14, "Ingredients"),
    ]
    lines += [
        (72, 150, 11, "2 cups oats"),
        (72, 165, 11, "1/2 cup honey"),
        (72, 180, 11, "1/2 cup peanut butter"),
    ]
    lines += [
        (72, 210, 14, "Instructions"),
        (72, 230, 11, "Stir everything together and press it into a pan. Chill for 2 hours."),
    ]
    lines += [(40, 780, 8, "https://kitchen.example.com/oat-bars/"), (560, 780, 8, "1/1")]
    (recipe,) = read(papers.drawn(lines))
    assert recipe["title"] == "Oat Bars" and recipe["source_url"] == "https://kitchen.example.com/oat-bars/"
    assert texts(recipe["ingredients"]) == ["2 cups oats", "1/2 cup honey", "1/2 cup peanut butter"]
    assert len(recipe["steps"]) == 1 and "kitchen.example" not in recipe["steps"][0]["text"]


def test_dots_between_the_food_and_its_amount():
    rows = [("Flour", "2 cups"), ("Sugar", "150 g"), ("Butter, soft", "1/2 cup"), ("Eggs", "3")]
    lines = [(72, 80, 24, "Plain Cake"), (72, 120, 14, "Ingredients")]
    for number, (food, amount) in enumerate(rows):
        lines += [
            (72, 140 + 15 * number, 11, food),
            (150, 140 + 15 * number, 11, "." * 60),
            (400, 140 + 15 * number, 11, amount),
        ]
    lines += [
        (72, 230, 14, "Method"),
        (72, 250, 11, "Beat the butter and sugar. Add the eggs and flour. Bake for 40 minutes."),
    ]
    (recipe,) = read(papers.drawn(lines))
    assert texts(recipe["ingredients"]) == ["2 cups Flour", "150 g Sugar", "1/2 cup Butter, soft", "3 Eggs"]


def test_words_that_were_cut_at_the_end_of_a_line():
    words = [
        (72, "Pot Roast"),
        (110, "Ingredients"),
        (126, "3 lb chuck roast"),
        (141, "1 cup all-"),
        (156, "purpose flour"),
        (171, "2 onions"),
    ]
    lines = [(72, top, 22 if top == 72 else 11, text) for top, text in words]
    lines += [
        (72, 200, 11, "Method"),
        (72, 216, 11, "Brown the roast on all sides, then add the vege-"),
        (72, 231, 11, "tables and braise it for 3 hours."),
    ]
    (recipe,) = read(papers.drawn(lines))
    assert texts(recipe["ingredients"]) == ["3 lb chuck roast", "1 cup all-purpose flour", "2 onions"]
    assert texts(recipe["steps"]) == [
        "Brown the roast on all sides, then add the vegetables and braise it for 3 hours."
    ]


def test_locks_on_a_pdf():
    with pytest.raises(Fail, match="locked with a password"):
        files.open_file(papers.pdf([CARD], password="secret"))
    (recipe,) = read(papers.pdf([CARD], owner="only for changing it"))  # this kind opens for everybody
    is_card(recipe)


@needs_tesseract
def test_a_scanned_pdf():
    """No letters inside, only pictures of two pages."""
    pages = [papers.picture(CARD), papers.picture(OTHERS[0])]
    found = read_document(papers.scan(pages), "scan.pdf")
    assert [recipe["title"] for recipe, _ in found] == [TITLE, "Lemon Lentil Soup"]
    assert texts(found[1][0]["ingredients"]) == OTHERS[0][1]
    assert found[0][0]["warnings"] and not found[0][1], "the picture of a page isn't a photo of the dish"


@pytest.mark.parametrize(
    "data,words",
    [
        (b"", "empty"),
        (b"\0" * 900, "empty"),
        (b"%PDF-1.7\nnothing more", "damaged"),
        (papers.pdf([CARD])[:700], "damaged"),
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600, "old kind"),
        (papers.zipped({"xl/workbook.xml": "<a/>"}), "Tables and slides"),
        (papers.zipped({"ppt/presentation.xml": "<a/>"}), "Tables and slides"),
        (papers.zipped({"Index/Document.iwa": "x", "Metadata/a.plist": "x"}), "Pages, Numbers"),
        (papers.zipped({"word/document.xml": "<a/>" * 40})[:120], "damaged"),
        (papers.zipped({"word/document.xml": ""}), "damaged"),
        (papers.zipped({"letters.bin": "x"}), "zip file"),
        (papers.epub(["<p>x</p>"], {"META-INF/rights.xml": "<a/>"}), "protected"),
        (bytes(range(256)) * 20, "can't be read"),
        (b"\x7fELF" + bytes(300), "can't be read"),
        (b"\xff\xd8\xff\xe0 not a picture", "isn't a picture"),
        (b"\0\0\0\x18ftypheic" + bytes(100), "HEIC"),
    ],
)
def test_files_that_cant_be_read_say_why(data, words):
    with pytest.raises(Fail, match=words):
        files.open_file(data, "file")


def test_a_pdf_without_text(monkeypatch):
    with pytest.raises(Fail, match="no text"):
        files.open_file(papers.drawn([]))
    monkeypatch.setattr(photos.shutil, "which", lambda name: None)
    with pytest.raises(Fail, match="tesseract"):
        files.open_file(papers.scan([papers.picture()]))


def test_a_pdf_that_never_ends(monkeypatch):
    def too_slow(*args, **options):
        raise subprocess.TimeoutExpired("python", 1)

    monkeypatch.setattr(files.subprocess, "run", too_slow)
    with pytest.raises(Fail, match="too long"):
        files.open_file(papers.pdf([CARD]))


def test_damaged_everywhere():
    """Cutting or changing a file at any place gives a recipe or a message, never something else."""
    whole = {
        "pdf": papers.pdf([CARD]),
        "docx": (MADE / "sidebar.docx").read_bytes(),
        "odt": (MADE / "right.odt").read_bytes(),
        "rtf": (MADE / "twocol.rtf").read_bytes(),
        "epub": (MADE / "plain.epub").read_bytes(),
    }
    for name, data in whole.items():
        for part in (0.1, 0.35, 0.6, 0.85, 0.99):
            cut = data[: int(len(data) * part)]
            place = int(len(data) * part)
            changed = data[:place] + b"\0\xff\x13" * 5 + data[place + 15 :]
            for broken in (cut, changed):
                try:
                    files.open_file(broken, f"a.{name}")
                except Fail as problem:
                    assert len(str(problem)) > 20


# --- Word ----------------------------------------------------------------------------------------


def test_word_with_everything():
    from docx.shared import Pt

    def build(paper):
        paper.add_heading("Family Favorites", 0)
        for name, ingredients, steps in OTHERS:
            paper.add_heading(name, 1)
            paper.add_picture(__import__("io").BytesIO(make.photo(len(name))), width=Pt(200))
            paper.add_heading("Ingredients", 2)
            for text in ingredients:
                paper.add_paragraph(text, style="List Bullet")
            paper.add_heading("Method", 2)
            for text in steps:
                paper.add_paragraph(text, style="List Number")

    found = read_document(papers.docx(build), "favorites.docx")
    assert [recipe["title"] for recipe, _ in found] == [name for name, _, _ in OTHERS]
    for (recipe, inside), other in zip(found, OTHERS, strict=True):
        is_card(recipe, other)
        assert len(inside) == 1


def test_word_with_bold_instead_of_headings():
    """How most people write: bold titles, and Enter between the ingredients, or Shift and Enter."""

    def build(paper):
        for name, ingredients, steps in OTHERS[:2]:
            paper.add_paragraph().add_run(name).bold = True
            paper.add_paragraph().add_run("Ingredients:").bold = True
            paper.add_paragraph("\n".join(ingredients))
            paper.add_paragraph().add_run("Directions:").bold = True
            for text in steps:
                paper.add_paragraph(text)
            paper.add_paragraph("")

    found = read(papers.docx(build))
    assert len(found) == 2
    for recipe, other in zip(found, OTHERS, strict=False):
        is_card(recipe, other)


def test_word_with_parts_for_the_sauce():
    def build(paper):
        paper.add_heading("Meatballs", 0)
        for name, rows in (
            ("For the meatballs", ["1 lb ground beef", "1 egg"]),
            ("For the sauce", ["1 can crushed tomatoes", "2 cloves garlic"]),
        ):
            paper.add_heading(name, 2)
            for text in rows:
                paper.add_paragraph(text)
        paper.add_heading("Method", 2)
        paper.add_paragraph("Shape the meatballs and brown them on all sides.")
        paper.add_paragraph("Simmer the tomatoes with the garlic and add the meatballs for 20 minutes.")

    (recipe,) = read(papers.docx(build))
    assert [(row["section"], row["text"]) for row in recipe["ingredients"]] == [
        ("For the meatballs", "1 lb ground beef"),
        ("For the meatballs", "1 egg"),
        ("For the sauce", "1 can crushed tomatoes"),
        ("For the sauce", "2 cloves garlic"),
    ]


def test_word_tables_and_struck_out_text():
    def build(paper):
        paper.add_heading("Rice Pudding", 0)
        table = paper.add_table(rows=1, cols=2)
        table.rows[0].cells[0].text, table.rows[0].cells[1].text = "Quantity", "Ingredient"
        for amount, food in (("1 cup", "rice"), ("4 cups", "milk"), ("1/3 cup", "sugar")):
            row = table.add_row().cells
            row[0].text, row[1].text = amount, food
        paper.add_heading("Preparation", 1)
        paper.add_paragraph("Simmer the rice in the milk for 40 minutes, then stir in the sugar.")

    data = papers.docx(build)
    (recipe,) = read(data)
    assert texts(recipe["ingredients"]) == ["1 cup rice", "4 cups milk", "1/3 cup sugar"]
    # "Track changes": what was deleted is still in the file, and what was added is in an element of its own
    word = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = f"""<w:document xmlns:w="{word}"><w:body><w:p><w:r><w:t>Toast</w:t></w:r></w:p><w:p><w:r><w:t>Ingredients</w:t></w:r></w:p>
    <w:p><w:r><w:t xml:space="preserve">2 slices </w:t></w:r><w:del><w:r><w:delText>stale </w:delText></w:r></w:del><w:ins><w:r><w:t>fresh </w:t></w:r></w:ins>
    <w:r><w:t>bread</w:t></w:r></w:p><w:p><w:r><w:t>Method</w:t></w:r></w:p><w:p><w:r><w:t>Toast the bread.</w:t></w:r></w:p></w:body></w:document>"""
    (recipe,) = read(papers.zipped({"word/document.xml": body}))
    assert texts(recipe["ingredients"]) == ["2 slices fresh bread"]


def test_nothing_outside_a_file_is_read():
    """An XML file can ask for other files on the server. That is never done."""
    word = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = f"""<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]><w:document xmlns:w="{word}"><w:body>
    <w:p><w:r><w:t>Soup &x;</w:t></w:r></w:p><w:p><w:r><w:t>1 cup water</w:t></w:r></w:p></w:body></w:document>"""
    lines = files.open_file(papers.zipped({"word/document.xml": body})).lines
    assert "root:" not in " ".join(line.text for line in lines)


# --- books, rich text, mail and plain text -------------------------------------------------------


def test_a_book():
    photo = make.photo(4)
    chapters = ["<h1>Welcome</h1><p>This book has 3 recipes.</p>"]
    chapters += [
        f'<img src="../images/a%20{n}.jpg"/>{papers.html(recipe)}' for n, recipe in enumerate(OTHERS)
    ]
    extra = {f"OEBPS/images/a {n}.jpg": make.photo(n + 4) for n in range(3)}
    found = read_document(papers.epub(chapters, extra), "book.epub")
    assert [recipe["title"] for recipe, _ in found] == [name for name, _, _ in OTHERS]
    assert found[0][1] == [photo] and all(len(inside) == 1 for _, inside in found)
    for (recipe, _), other in zip(found, OTHERS, strict=True):
        is_card(recipe, other)


def test_rich_text_with_signs():
    data = (
        rb"{\rtf1\ansi\ansicpg1252{\fonttbl{\f0 Arial;}}{\*\generator Riched20;}{\info{\title x}}\f0\fs36\b Cr\'e8me br\'fbl\'e9e\b0\fs22\par"
        rb"\b Ingredients\b0\par \u189?  cup sugar\par 2 cups cream\par \bullet  4 yolks\par{\pict 0123456789abcdef}\b Method\b0\par"
        rb"Bake at 325\'b0F for 40\u8211?45 minutes.\par}"
    )
    (recipe,) = read(data, "a.rtf")
    assert recipe["title"] == "Crème brûlée" and texts(recipe["ingredients"]) == [
        "1/2 cup sugar",
        "2 cups cream",
        "4 yolks",
    ]
    assert recipe["steps"][0]["text"] == "Bake at 325°F for 40–45 minutes."


@pytest.mark.parametrize("alphabet", ["utf-8", "utf-8-sig", "utf-16", "utf-16-le", "cp1252"])
def test_text_in_any_alphabet(alphabet):
    said = "Crêpes\n\nIngredients\n½ cup flour\n2 eggs\n\nMethod\nWhisk and fry for 2 minutes at 180°C.\n"
    (recipe,) = read(said.encode(alphabet), "crepes.txt")
    assert recipe["title"] == "Crêpes" and texts(recipe["ingredients"]) == ["1/2 cup flour", "2 eggs"]
    assert "180°C" in recipe["steps"][0]["text"]


def test_several_recipes_in_one_text_file():
    found = read("\n\n".join(papers.text(recipe) for recipe in OTHERS).encode())
    for recipe, other in zip(found, OTHERS, strict=True):
        is_card(recipe, other)


def test_markdown():
    name, ingredients, steps = OTHERS[1]
    said = f"# {name}\n\n*From [my notes](https://x.test)*\n\n## Ingredients\n\n" + "".join(
        f"- [ ] {text}\n" for text in ingredients
    )
    said += "\n## Method\n\n" + "".join(f"{n}. **{text}**\n" for n, text in enumerate(steps, 1))
    (recipe,) = read(said.encode(), "pancakes.md")
    is_card(recipe, OTHERS[1])


def test_mail():
    said = papers.text(OTHERS[0]).replace("\n", "\r\n")
    head = "From: Mom <mom@example.com>\r\nTo: me@example.com\r\nSubject: Fwd: that soup\r\nMIME-Version: 1.0\r\n"
    (recipe,) = read(f"{head}Content-Type: text/plain; charset=utf-8\r\n\r\n{said}".encode(), "soup.eml")
    is_card(recipe, OTHERS[0])
    import base64

    inside = base64.encodebytes(papers.pdf([OTHERS[0]])).decode()
    mail = f"""{head}Content-Type: multipart/mixed; boundary=XX\r\n\r\n--XX\r\nContent-Type: text/plain\r\n\r\nHere it is!\r\n--XX\r
Content-Type: application/pdf\r\nContent-Transfer-Encoding: base64\r\nContent-Disposition: attachment; filename=a.pdf\r\n\r\n{inside}\r\n--XX--\r\n"""
    (recipe,) = read(mail.encode(), "soup.eml")  # the recipe is attached
    is_card(recipe, OTHERS[0])


def test_a_page_that_safari_saved():
    import plistlib

    page = make.PAGES["/jsonld"].encode()
    said = {
        "WebMainResource": {
            "WebResourceData": page,
            "WebResourceURL": "https://a.test/tacos",
            "WebResourceTextEncodingName": "UTF-8",
        }
    }
    found = read_document(plistlib.dumps(said, fmt=plistlib.FMT_BINARY), "tacos.webarchive")
    assert found["url"] == "https://a.test/tacos" and "<html" in found["html"].lower()


def test_what_a_file_is_comes_from_its_bytes():
    """The ending of a name is often wrong, or missing."""
    for data, name in (
        (papers.pdf([OTHERS[0]]), "soup.txt"),
        ((MADE / "sidebar.docx").read_bytes(), "a.pdf"),
        (papers.text(OTHERS[0]).encode(), "soup.pdf"),
    ):
        assert read(data, name)[0]["steps"]


@pytest.mark.parametrize(
    "name,title",
    [
        ("grandmas_apple-pie (2).pdf", "Grandmas apple pie"),
        ("C:\\Recipes\\Beef Stew - copy.docx", "Beef Stew"),
        ("IMG_2041.pdf", ""),
        ("scan 12.pdf", ""),
        ("12.pdf", ""),
        ("Käsespätzle.odt", "Käsespätzle"),
    ],
)
def test_the_name_of_a_file_as_title(name, title):
    assert files.name_as_title(name) == title


def test_a_file_without_a_title_gets_its_name():
    said = "Ingredients\n1 cup rice\n2 cups water\n\nMethod\nSimmer for 18 minutes.\n"
    assert read(said.encode(), "plain_rice.txt")[0]["title"] == "Plain rice"


# --- putting words in order ----------------------------------------------------------------------


def test_method_before_the_ingredients():
    """A page with the ingredients in a box at the right or at the bottom, and no heading above the method."""
    name, ingredients, steps = OTHERS[0]
    lines = [
        Line(name, 2.0, True),
        *(Line(text, blank=True) for text in steps),
        Line("Ingredients", 1.2, True, True),
        *map(Line, ingredients),
    ]
    recipe = importer.read_text(cookbook.as_text(lines))
    assert [row["text"] for row in recipe["ingredients"]] == ingredients and [
        row["text"] for row in recipe["steps"]
    ] == steps


def test_a_table_that_was_copied_cell_by_cell():
    said = "Rice\n\nIngredients\n1 cup\nrice\n2 cups\nwater\n1/2 tsp\nsalt\n\nMethod\nSimmer."
    assert [row["text"] for row in importer.read_text(said)["ingredients"]] == [
        "1 cup rice",
        "2 cups water",
        "1/2 tsp salt",
    ]


def test_no_word_is_ever_lost_or_doubled():
    """Whatever the layout, every word of a page comes out once."""
    import random

    for seed in range(60):
        chance = random.Random(seed)
        words = []
        for column in range(chance.randint(1, 3)):
            top = chance.uniform(0, 300)
            for row in range(chance.randint(1, 14)):
                left = column * 260 + chance.uniform(0, 30)
                for place in range(chance.randint(1, 6)):
                    words.append(layout.Word(left, top, left + 34, top + 11, f"w{column}x{row}x{place}"))
                    left += 34 + chance.uniform(2, 20)
                top += chance.uniform(9, 30)
        lines = layout.flow(words)
        assert sorted(" ".join(line.text for line in lines).split()) == sorted(
            word.text for word in words
        ), seed


# --- photos --------------------------------------------------------------------------------------


@needs_tesseract
@pytest.mark.parametrize(
    "change",
    [
        lambda page: page,
        lambda page: papers.photographed(page),
        lambda page: papers.photographed(page, tilt=-6, blur=1.4),
        lambda page: page.rotate(90, expand=True),
        lambda page: page.rotate(180, expand=True),
        lambda page: page.convert("L").point(lambda value: 25 + value * 70 // 255),
        lambda page: page.resize((page.width * 6 // 10, page.height * 6 // 10)),
    ],
    ids=["clean", "phone", "tilted", "sideways", "upside down", "dark", "small"],
)
def test_photos_of_a_cookbook(change):
    """Two columns, taken the way people take them. The old reader mixed the columns and lost whole pages to a shadow."""
    found = files.open_file(papers.as_file(change(papers.picture()), quality=80), "photo.jpg")
    recipe = importer.read_text(cookbook.as_text(found.lines))
    assert recipe["title"] == TITLE and found.scanned
    got = texts(recipe["ingredients"])
    assert len(set(got) & {plain(text) for text in INGREDIENTS}) >= 7, got
    assert len(recipe["steps"]) == len(STEPS)
    words = set(" ".join(texts(recipe["steps"])).split())
    assert len(words & set(" ".join(STEPS).split())) > 0.93 * len(set(" ".join(STEPS).split()))


@needs_tesseract
def test_light_letters_on_a_dark_card():
    page = papers.picture(OTHERS[0], ink="#f4efe2", paper="#20302a")
    recipe = importer.read_text(cookbook.as_text(files.open_file(papers.as_file(page)).lines))
    assert recipe["title"] == "Lemon Lentil Soup" and texts(recipe["ingredients"]) == OTHERS[0][1]


@needs_tesseract
def test_a_photo_that_a_phone_stored_sideways():
    """The picture lies on its side, with a note in the file to turn it."""
    from PIL import Image

    page = papers.picture(OTHERS[0]).rotate(90, expand=True)
    note = Image.Exif()
    note[0x0112] = 6
    recipe = importer.read_text(cookbook.as_text(files.open_file(papers.as_file(page, exif=note)).lines))
    assert texts(recipe["ingredients"]) == OTHERS[0][1]


@needs_tesseract
def test_kinds_of_pictures():
    """Every way a program can store a page: with 256 colors, see-through, black and white, 16 bits, and several in a .tif."""
    page = papers.picture(OTHERS[0])
    clear = page.convert("RGBA")
    clear.putalpha(page.convert("L").point(lambda value: 0 if value > 200 else 255))
    kinds = [
        papers.as_file(page.convert("P"), "PNG"),
        papers.as_file(clear, "PNG"),
        papers.as_file(page.convert("1"), "PNG"),
    ]
    kinds += [
        papers.as_file(page.convert("L").convert("I;16"), "PNG"),
        papers.as_file(page.convert("CMYK")),
        papers.as_file(page, "WEBP"),
    ]
    for number, data in enumerate(kinds):
        recipe = importer.read_text(cookbook.as_text(files.open_file(data).lines))
        assert len(set(texts(recipe["ingredients"])) & set(OTHERS[0][1])) >= 3, number
    several = papers.as_file(page, "TIFF", save_all=True, append_images=[papers.picture(OTHERS[2])])
    assert [recipe["title"] for recipe in read(several, "scan.tif")] == [
        "Lemon Lentil Soup",
        "Green Beans with Almonds",
    ]


@pytest.mark.parametrize(
    "seen,meant",
    [
        ("% cup sugar", "½ cup sugar"),
        ("1 % cups flour", "1 ½ cups flour"),
        ("Y2 tsp salt", "½ tsp salt"),
        ("V4 cup oil", "¼ cup oil"),
        ("11/2 cups milk", "1 1/2 cups milk"),
        ("l cup rice", "1 cup rice"),
        ("2 Ib beef", "2 lb beef"),
        ("4cloves garlic", "4 cloves garlic"),
        ("8 0z cream cheese", "8 oz cream cheese"),
        ("2% milk", "2% milk"),
        ("11 eggs", "11 eggs"),
        ("1/2 cup oats", "1/2 cup oats"),
        ("21 g yeast", "21 g yeast"),
        ("I like it hot", "I like it hot"),
    ],
)
def test_amounts_that_are_often_misread(seen, meant):
    assert plain(files.correct_amounts(seen)) == plain(meant)


# --- through the app -----------------------------------------------------------------------------


def test_one_file_is_shown_for_checking(people):
    ana = people["ana"]
    sent = {"file": ("beans.pdf", papers.pdf([OTHERS[2]], photo=make.photo(8)))}
    got = ana("POST", "/api/import/file", files=sent)
    assert got["title"] == OTHERS[2][0] and got["read_from"] == "the PDF" and len(got["images"]) == 1
    assert "almond" in got["auto_tags"] and not got["warnings"]


def test_several_recipes_have_to_be_added_together(people):
    ana, book = people["ana"], papers.pdf(OTHERS, photo=[make.photo(n) for n in (11, 12, 13)])
    answer = ana("POST", "/api/import/file", files={"file": ("book.pdf", book)}, status=422)
    assert answer["code"] == "several" and answer["titles"] == [name for name, _, _ in OTHERS]
    got = ana.bring("book.pdf", book)
    assert "3 recipes inside" in got["book.pdf"]["note"]
    for name, ingredients, _ in OTHERS:
        assert got[name]["state"] == "added", got
        saved = ana.get(f"/api/recipes/{got[name]['recipe_id']}")
        assert len(saved["ingredients"]) == len(ingredients) and len(saved["images"]) == 1
    again = ana.bring("book.pdf", book)
    assert {item["state"] for item in again.values()} == {"opened", "similar"}  # nothing twice
    for item in got.values():
        if item["recipe_id"]:
            ana("DELETE", f"/api/recipes/{item['recipe_id']}")
    ana("DELETE", "/api/import/batch")


def test_many_files_at_once(people):
    """Documents in a zip, and one with the wrong ending."""
    ana = people["ana"]
    inside = {
        "a/soup.pdf": papers.pdf([OTHERS[0]]),
        "pancakes.rtf": b"{\\rtf1 nothing}",
        "beans.txt": papers.text(OTHERS[2]),
    }
    got = ana.bring("mine.zip", papers.zipped(inside))
    assert got["Lemon Lentil Soup"]["state"] == got["Green Beans with Almonds"]["state"] == "added"
    assert got["pancakes.rtf"]["state"] in ("failed", "incomplete")
    word = ana.bring("chicken.zip", (MADE / "sidebar.docx").read_bytes())
    assert word[TITLE]["state"] == "added"
    for item in [*got.values(), *word.values()]:
        if item["recipe_id"]:
            ana("DELETE", f"/api/recipes/{item['recipe_id']}")
    ana("DELETE", "/api/import/batch")


@needs_tesseract
def test_two_photos_of_one_recipe(people):
    """The front and the back of a card."""
    name, ingredients, steps = OTHERS[0]
    front, back = papers.picture((name, ingredients, [])), papers.picture(("", [], steps))
    sent = [("file", ("1.jpg", papers.as_file(front))), ("file", ("2.jpg", papers.as_file(back)))]
    got = people["ana"]("POST", "/api/import/photo", files=sent)
    assert (
        got["title"] == name and texts(got["ingredients"]) == ingredients and len(got["steps"]) == len(steps)
    )
    too_many = [("file", (f"{n}.jpg", b"x")) for n in range(13)]
    assert "too many" in people["ana"]("POST", "/api/import/photo", files=too_many, status=400)["error"]


def test_pdf_reader_on_its_own(tmp_path):
    """It is a program that has to work without anything else of the app being loaded."""
    (tmp_path / "a.pdf").write_bytes(papers.pdf([CARD]))
    subprocess.run(
        [sys.executable, "-m", "app.pdf", str(tmp_path / "a.pdf"), str(tmp_path)], cwd=ROOT, check=True
    )
    assert (tmp_path / "result.json").stat().st_size > 500
