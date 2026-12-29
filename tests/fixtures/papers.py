"""Makes files with recipes in them, whole and broken, for test_files.py. Everything is drawn here, so nothing is copied.

The files in the folder "files" hold CARD too. Those were made with other programs, LibreOffice and Chromium, because a reader that is
only tested with what the same libraries write proves little.
"""

import io
import zipfile

from PIL import Image, ImageDraw, ImageFilter, ImageFont

TITLE = "Skillet Chicken with Tomatoes and Cumin"
INTRO = "A weeknight dish that my family asks for every other week. The sauce makes itself while the oven does the work."
INGREDIENTS = [
    "1 1/2 lb chicken thighs, boneless and skinless",
    "3 tbsp olive oil, divided",
    "1 large yellow onion, thinly sliced",
    "4 cloves garlic, minced",
    "2 tsp ground cumin",
    "1 can (14.5 oz) diced tomatoes, with their juice",
    "1/2 cup chicken broth",
    "3/4 tsp salt",
    "1/4 cup chopped cilantro, plus more for serving",
]
STEPS = [
    "Heat the oven to 400°F. Pat the chicken dry and season it on both sides with the salt and half of the cumin.",
    "Warm 2 tablespoons of the oil in a large ovenproof skillet over medium-high heat. Brown the chicken for 4 minutes on each side, then move it to a plate.",
    "Lower the heat to medium. Add the rest of the oil and the onion and cook for 8 minutes, stirring now and then, until soft and golden. Stir in the garlic and the rest of the cumin and cook for 1 minute.",
    "Pour in the tomatoes and broth and bring to a simmer. Return the chicken to the pan and bake for 25 minutes, until it is cooked through.",
    "Scatter with the cilantro and serve straight from the pan.",
]
CARD = (TITLE, INGREDIENTS, STEPS)

OTHERS = [
    (
        "Lemon Lentil Soup",
        ["1 cup red lentils", "1 onion, diced", "4 cups vegetable broth", "2 lemons"],
        [
            "Cook the onion in a little oil until soft, about 6 minutes.",
            "Add the lentils and broth and simmer for 20 minutes. Stir in the juice of the lemons.",
        ],
    ),
    (
        "Oat Pancakes",
        ["1 cup oats", "1 cup buttermilk", "1 egg", "1 tsp baking powder"],
        [
            "Blend the oats to a coarse flour, then whisk in everything else and rest the batter for 10 minutes.",
            "Fry small pancakes over medium heat for 2 minutes on each side.",
        ],
    ),
    (
        "Green Beans with Almonds",
        ["1 lb green beans", "2 tbsp butter", "1/4 cup sliced almonds"],
        [
            "Boil the green beans in salted water for 4 minutes and drain them well.",
            "Brown the butter with the almonds and toss with the green beans just before serving.",
        ],
    ),
]


# --- PDF -----------------------------------------------------------------------------------------


def pdf(recipes, running="", photo=None, password=None, rotate=0, headings=True, owner=None, title=""):
    """A PDF with each recipe on a page of its own, or going on over the next one if it doesn't fit.

    running:  printed on top of every page, with the number of the page at the bottom
    photo:    a picture that goes above each recipe
    rotate:   how far the pages are turned, as in a file from a scanner
    headings: whether "Ingredients" and "Method" stand above the lists
    """
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.pdfencrypt import StandardEncryption
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Image as Picture
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate

    big = ParagraphStyle("big", fontName="Helvetica-Bold", fontSize=22, leading=26, spaceAfter=10)
    head = ParagraphStyle(
        "head", fontName="Helvetica-Bold", fontSize=13, leading=17, spaceBefore=10, spaceAfter=4
    )
    body = ParagraphStyle("body", fontName="Times-Roman", fontSize=11, leading=14, spaceAfter=6)
    line = ParagraphStyle("line", parent=body, spaceAfter=1)

    def around(canvas, doc):
        """What stands on every page."""
        if rotate:
            canvas.setPageRotation(rotate)
        if running:
            canvas.setFont("Helvetica", 8)
            canvas.drawString(72, 760, running)
            canvas.drawCentredString(306, 30, str(doc.page))

    story = []
    for place, (name, ingredients, steps) in enumerate(recipes):
        if place:
            story.append(PageBreak())
        if photo:
            story.append(Picture(io.BytesIO(photo[place] if isinstance(photo, list) else photo), 300, 200))
        story.append(Paragraph(name, big))
        story += [Paragraph("Ingredients", head)] if headings else []
        story += [Paragraph(text, line) for text in ingredients]
        story += [Paragraph("Method", head)] if headings else []
        story += [Paragraph(text, body) for text in steps]
    out = io.BytesIO()
    lock = StandardEncryption(password or "", ownerPassword=owner) if password or owner else None
    paper = SimpleDocTemplate(out, pagesize=letter, encrypt=lock, title=title or None)
    paper.build(story, onFirstPage=around, onLaterPages=around)
    return out.getvalue()


def drawn(texts, size=(612, 792)):
    """A PDF with texts at exact places: [(left, from the top, letters in points, text), ...]."""
    from reportlab.pdfgen import canvas

    out = io.BytesIO()
    paper = canvas.Canvas(out, pagesize=size)
    for left, top, letters, text in texts:
        paper.setFont("Helvetica", letters)
        paper.drawString(left, size[1] - top, text)
    paper.showPage()
    paper.save()
    return out.getvalue()


def scan(pictures):
    """A PDF that holds nothing but pictures of its pages, like one from a scanner."""
    out = io.BytesIO()
    pictures[0].save(out, "PDF", save_all=True, append_images=pictures[1:], resolution=200)
    return out.getvalue()


# --- photos --------------------------------------------------------------------------------------


def picture(recipe=CARD, width=1500, ink="#1c1c1c", paper="#fbfaf6"):
    """A page of a cookbook as a picture: the title, and the ingredients next to the method."""
    name, ingredients, steps = recipe
    font = lambda size, look="DejaVuSans.ttf": ImageFont.truetype(look, size)
    image = Image.new("RGB", (width, int(width * 1.25)), paper)
    pen = ImageDraw.Draw(image)

    def put(text, left, top, wide, size, look="DejaVuSans.ttf"):
        """Write a text in a column, and return where the next one goes."""
        letters, row = font(size, look), ""
        for word in [*text.split(), None]:
            if word is None or pen.textlength(f"{row} {word}", letters) > wide:
                pen.text((left, top), row.strip(), ink, letters)
                top, row = top + int(size * 1.4), ""
            row += f" {word}"
        return top

    top = put(name, 90, 90, width - 180, 58, "DejaVuSans-Bold.ttf") + 40
    left = put("Ingredients", 90, top, 420, 32, "DejaVuSans-Bold.ttf") + 14
    for text in ingredients:
        left = put(text, 90, left, 430, 24) + 8
    right = put("Method", 620, top, 700, 32, "DejaVuSans-Bold.ttf") + 14
    for number, text in enumerate(steps, 1):
        right = put(f"{number}. {text}", 620, right, width - 720, 24) + 16
    return image


def photographed(image, tilt=3.0, shadow=True, blur=1.0):
    """The same page the way a phone sees it: on a dark table, a little off, soft, with a shadow over it."""
    table = Image.new("RGB", (int(image.width * 1.15), int(image.height * 1.12)), "#4a3b2f")
    table.paste(image, (int(image.width * 0.07), int(image.height * 0.06)))
    table = table.rotate(tilt, Image.Resampling.BICUBIC, fillcolor="#4a3b2f")
    if shadow:
        dark = (
            Image.linear_gradient("L")
            .rotate(90)
            .resize(table.size)
            .point(lambda value: 110 + value * 145 // 255)
        )
        table = Image.composite(table, Image.new("RGB", table.size, "black"), dark)
    return table.filter(ImageFilter.GaussianBlur(blur))


def as_file(image, kind="JPEG", **options):
    """The bytes of a picture."""
    out = io.BytesIO()
    image.save(out, kind, **options)
    return out.getvalue()


# --- Word, books, rich text ----------------------------------------------------------------------


def docx(build):
    """A Word file. `build` gets an empty document to fill."""
    from docx import Document

    paper = Document()
    build(paper)
    out = io.BytesIO()
    paper.save(out)
    return out.getvalue()


def zipped(parts):
    """A zip file from {name: text or bytes}."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return out.getvalue()


def epub(chapters, extra=None, title="A Small Cookbook"):
    """A book with a chapter for each piece of HTML."""
    items = "".join(
        f'<item id="c{n}" href="text/c%20{n}.xhtml" media-type="application/xhtml+xml"/>'
        for n in range(len(chapters))
    )
    refs = "".join(f'<itemref idref="c{n}"/>' for n in range(len(chapters)))
    parts = {
        "mimetype": "application/epub+zip",
        "META-INF/container.xml": '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
        '<rootfile full-path="OEBPS/book.opf"/></rootfiles></container>',
        "OEBPS/book.opf": '<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<metadata><dc:title>{title}</dc:title></metadata><manifest>{items}</manifest><spine>{refs}</spine></package>",
    }
    for number, chapter in enumerate(chapters):
        parts[f"OEBPS/text/c {number}.xhtml"] = (
            f'<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>x</title></head><body>{chapter}</body></html>'
        )
    return zipped({**parts, **(extra or {})})


def html(recipe):
    """A recipe as the HTML of a book."""
    name, ingredients, steps = recipe
    items = lambda texts: "".join(f"<li>{text}</li>" for text in texts)
    return f"<h2>{name}</h2><h3>Ingredients</h3><ul>{items(ingredients)}</ul><h3>Method</h3><ol>{items(steps)}</ol>"


def text(recipe):
    """A recipe as plain text."""
    name, ingredients, steps = recipe
    return "\n".join([name, "", "Ingredients", *ingredients, "", "Method", *steps, ""])
