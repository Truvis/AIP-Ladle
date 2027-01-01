"""Reads the export files of other recipe apps.

read() looks at what is in a file, rather than at its name, and gives back one recipe after another:

    Paprika          .paprikarecipes: a zip of gzipped JSON, with the photos inside
    Mealie           a backup (database.json and pictures), or a zip with one JSON file for each recipe
    Tandoor          a zip that holds a zip for each recipe
    Nextcloud        a zip of folders, each with recipe.json and full.jpg
    Mela             .melarecipes: a zip of JSON, with the photos inside
    Recipe Keeper    a zip with recipes.html and pictures
    Plan to Eat      a .csv or .txt file. Other apps' .csv files work if the columns have the usual names.
    anything else    JSON in the schema.org form, which is also what Ladle itself exports. In a zip, saved pages,
                     text files and photos are handed back as they are, to be read one by one.

Files come from outside, so nothing in them is trusted: sizes are limited, names inside a zip are never used as a place
to write to, and one broken recipe doesn't stop the others.
"""

import base64
import binascii
import csv
import gzip
import io
import json
import logging
import re
import zipfile
from pathlib import PurePosixPath

from bs4 import BeautifulSoup

from . import files, importer
from .ingredients import is_heading

log = logging.getLogger("ladle")

MOST_RECIPES = 20_000
MOST_BYTES = 80_000_000  # of one thing inside a file, once it is unpacked
PICTURES = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif", ".avif", ".bmp", ".tif", ".tiff")
PAGES = (".html", ".htm", ".mhtml", ".txt", ".md", ".json")


class NotAnExport(Exception):
    """The file isn't one of the kinds above. The message is for the person."""


# --- helpers -------------------------------------------------------------------------------------


def _recipe(app, pictures=(), **found):
    """One recipe in the shape of importer.py. "pictures" are bytes, best first."""
    keywords = [str(word).strip() for word in found.pop("keywords", None) or [] if str(word or "").strip()]
    details = {name: value for name, value in (found.pop("details", None) or {}).items() if value}
    description = importer.clean(found.pop("description", ""))
    recipe = importer.finish(
        {**found, "keywords": keywords, "details": {**details, "from_app": app}}, ["app"]
    )
    recipe["description"] = description[:3000]  # what somebody wrote in their own app is kept whole
    recipe["read_from"], recipe["warnings"] = app, []
    recipe["my_rating"], recipe["favorite"] = found.get("my_rating"), bool(found.get("favorite"))
    return {"recipe": recipe, "pictures": [picture for picture in pictures if picture]}


def _text(value):
    """Text with its line breaks, from anything. Markup is dropped."""
    if value is None or isinstance(value, (dict, list, bool)):
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    if re.search(r"<(?:p|br|li|div|ol|ul|b|i|strong|em)\b", text, re.I):
        text = BeautifulSoup(re.sub(r"<(?:br|/p|/li|/div)[^>]*>", "\n", text, flags=re.I), "lxml").get_text()
    return text.strip()


def _plain(line):
    """A line without the marks of Markdown: "**Bold** and [a link](https://…)"."""
    line = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", line)
    line = re.sub(r"\[([^\]]+)\]\((?:https?:|/)[^)]*\)", r"\1", line)
    line = re.sub(r"\[(?:recipe|photo):([^\]]*)\]", r"\1", line)  # Paprika's links to other recipes
    return re.sub(r"(\*\*|__|(?<!\w)[*_](?=\S)|(?<=\S)[*_](?!\w))", "", line).strip()


def _lines(text, steps=False):
    """Rows of {"section", "text"} from a block of text with one thing on each line. Headings start a group."""
    rows, section = [], ""
    for line in _text(text).split("\n"):
        line = _plain(re.sub(r"^\s*(?:[-•▢☐]|\*(?!\*))\s+", "", line))
        if not line:
            continue
        heading = is_heading(line)
        if heading is not None:
            section = heading
            continue
        line = importer.strip_number(line) if steps else line
        if line:
            rows.append({"section": section, "text": line})
    if steps and len(rows) == 1:
        rows = [{"section": section, "text": part} for part in importer.split_steps(rows[0]["text"])]
    return rows


def _number(value):
    """A number from "4", 4.0 or "Serves 4", or None."""
    return importer.servings(value)[0]


def _stars(value):
    """A rating from 1 to 5, or None. Other apps use 0 for "not rated"."""
    try:
        stars = round(float(value))
    except (TypeError, ValueError):
        return None
    return stars if 1 <= stars <= 5 else None


def _base64(value):
    """The bytes of a picture that is stored as text, or None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return base64.b64decode(value.split(",", 1)[-1] if value.startswith("data:") else value)
    except (binascii.Error, ValueError):
        return None


def _amount(value):
    """A number the way people write amounts: 0.5 gives "1/2", 2.0 gives "2"."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    if number <= 0:
        return ""
    whole, rest = int(number), number - int(number)
    for fraction, text in (
        (1 / 4, "1/4"),
        (1 / 3, "1/3"),
        (1 / 2, "1/2"),
        (2 / 3, "2/3"),
        (3 / 4, "3/4"),
        (1 / 8, "1/8"),
    ):
        if abs(rest - fraction) < 0.01:
            return f"{whole} {text}" if whole else text
    return f"{whole}" if rest < 0.005 else f"{number:.2f}".rstrip("0").rstrip(".")


def _name(value):
    """The name in {"name": ...}, or the text itself."""
    return importer.clean(value.get("name") if isinstance(value, dict) else value)


def _join(*parts):
    """The parts that aren't empty with a space between them."""
    return " ".join(str(part).strip() for part in parts if part and str(part).strip())


class _Zip:
    """A zip file whose parts are read with care."""

    def __init__(self, source):
        """source: the file, or something to read it from"""
        self.archive = zipfile.ZipFile(source)
        self.names = [
            info.filename
            for info in self.archive.infolist()
            if not info.is_dir()
            and not info.filename.startswith("__MACOSX/")
            and not PurePosixPath(info.filename).name.startswith(".")
        ]

    def read(self, name):
        """The bytes of one part, or None if it isn't there, is damaged or is far too large."""
        try:
            with self.archive.open(name) as part:
                data = part.read(MOST_BYTES + 1)
        except (KeyError, zipfile.BadZipFile, OSError, RuntimeError, ValueError, NotImplementedError):
            return None
        return data if len(data) <= MOST_BYTES else None

    def json(self, name):
        """One part as JSON, or None."""
        return _load(self.read(name))

    def ending(self, *endings):
        """Names of the parts that end like this, in order."""
        return sorted(name for name in self.names if name.lower().endswith(endings))


def _load(data):
    """JSON from bytes, or None."""
    try:
        return json.loads((data or b"").decode("utf-8-sig", "replace"))
    except (ValueError, RecursionError):
        return None


def _gunzip(data):
    """Unpack gzip, but not without end. None if it isn't gzip."""
    try:
        with gzip.open(io.BytesIO(data)) as part:
            out = part.read(MOST_BYTES + 1)
    except (OSError, EOFError, ValueError):
        return None
    return out if len(out) <= MOST_BYTES else None


# --- Paprika -------------------------------------------------------------------------------------


def _paprika(data):
    """One .paprikarecipe: gzipped JSON."""
    found = _load(_gunzip(data) or data)
    if not isinstance(found, dict) or not found.get("name"):
        return None
    number, yield_text = importer.servings(found.get("servings"))
    photos = found.get("photos") if isinstance(found.get("photos"), list) else []
    pictures = [
        _base64(found.get("photo_data")),
        *(_base64(photo.get("data")) for photo in photos if isinstance(photo, dict)),
    ]
    return _recipe(
        "Paprika",
        pictures,
        title=importer.clean(found["name"]),
        description=found.get("description"),
        servings=number,
        yield_text=yield_text,
        prep_min=importer.minutes(found.get("prep_time")),
        cook_min=importer.minutes(found.get("cook_time")),
        total_min=importer.minutes(found.get("total_time")),
        ingredients=_lines(found.get("ingredients")),
        steps=_lines(found.get("directions"), steps=True),
        notes=_text(found.get("notes")),
        images=[found["image_url"]] if found.get("image_url") and not any(pictures) else [],
        nutrition=_written_nutrition(_text(found.get("nutritional_info"))),
        keywords=found.get("categories") if isinstance(found.get("categories"), list) else [],
        source_url=importer.clean(found.get("source_url")),
        source_name=importer.clean(found.get("source")),
        my_rating=_stars(found.get("rating")),
        favorite=found.get("on_favorites"),
        details={
            "difficulty": importer.clean(found.get("difficulty")),
            "added": importer.clean(found.get("created"))[:10],
        },
    )


NUTRIENTS = {
    "calories": r"calories|energy|kcal",
    "saturatedFatContent": r"saturated fat|saturates|sat\.? fat",
    "transFatContent": r"trans fat",
    "fatContent": r"total fat|(?<!saturated )(?<!trans )(?<!unsaturated )fat",
    "cholesterolContent": r"cholesterol",
    "sodiumContent": r"sodium",
    "carbohydrateContent": r"(?:total )?carb(?:ohydrate)?s?",
    "fiberContent": r"(?:dietary )?fib(?:er|re)",
    "sugarContent": r"(?:total )?sugars?",
    "proteinContent": r"protein",
}


def _written_nutrition(text):
    """Nutrition from a piece of text such as "Calories: 320, Fat 12 g, Protein: 30g"."""
    out = {}
    for name, words in NUTRIENTS.items():
        amount = r"(\d[\d.,]*\s*(?:kcal|cal|mg|g|kj)?)"
        found = re.search(rf"\b(?:{words})\b[^\d\n,;]{{0,20}}{amount}", text, re.I) or re.search(
            rf"{amount}\s*(?:of\s+)?(?:{words})\b", text, re.I
        )
        if found:
            out[name] = found.group(1).strip(" ,.")
    return out


# --- Tandoor -------------------------------------------------------------------------------------


def _tandoor(inner):
    """One recipe's zip inside a Tandoor export: recipe.json and image.*"""
    found = inner.json("recipe.json")
    if not isinstance(found, dict) or not found.get("name"):
        return None
    ingredients, steps = [], []
    several = len(found.get("steps") or []) > 1
    for step in sorted(
        (s for s in found.get("steps") or [] if isinstance(s, dict)), key=lambda s: s.get("order") or 0
    ):
        section = importer.clean(step.get("name")) if several else ""
        group = section
        for item in sorted(
            (i for i in step.get("ingredients") or [] if isinstance(i, dict)),
            key=lambda i: i.get("order") or 0,
        ):
            note = importer.clean(item.get("note"))
            if item.get("is_header"):
                group = note
                continue
            food = _name(item.get("food"))
            amount = "" if item.get("no_amount") else _amount(item.get("amount"))
            line = _join(amount, _name(item.get("unit")) if amount else "", food)
            line = f"{line}, {note}" if line and note else line or note
            if line:
                ingredients.append({"section": group, "text": line})
        for row in _lines(step.get("instruction"), steps=True):
            steps.append({"section": row["section"] or section, "text": row["text"]})
    facts = found.get("nutrition") if isinstance(found.get("nutrition"), dict) else {}
    names = {
        "calories": "calories",
        "carbohydrates": "carbohydrateContent",
        "fats": "fatContent",
        "proteins": "proteinContent",
    }
    # Tandoor's two times are for working and waiting, whatever the waiting is for.
    working, waiting = importer.minutes(found.get("working_time")), importer.minutes(
        found.get("waiting_time")
    )
    picture = next((name for name in inner.names if PurePosixPath(name).name.startswith("image")), None)
    return _recipe(
        "Tandoor",
        [inner.read(picture)] if picture else [],
        title=importer.clean(found["name"]),
        description=found.get("description"),
        servings=_number(found.get("servings")),
        yield_text=importer.servings(f"{found.get('servings')} {found.get('servings_text') or ''}")[1],
        prep_min=working,
        cook_min=waiting,
        ingredients=ingredients,
        steps=steps,
        nutrition={names[name]: str(value) for name, value in facts.items() if name in names and value},
        keywords=[_name(word) for word in found.get("keywords") or []],
        source_url=importer.clean(found.get("source_url")),
    )


# --- Mealie --------------------------------------------------------------------------------------


def _mealie_line(item, foods=None, units=None):
    """An ingredient of Mealie as a line: "2 cups flour, sifted"."""
    if not isinstance(item, dict):
        return importer.clean(item)
    whole = importer.clean(item.get("originalText") or item.get("original_text"))
    food = _name(item.get("food")) or (foods or {}).get(item.get("food_id"), "")
    unit = _name(item.get("unit")) or (units or {}).get(item.get("unit_id"), "")
    note = importer.clean(item.get("note"))
    if not food:  # not split up: the note is the line, sometimes with the amount in front
        quantity = _amount(item.get("quantity")) if unit or (item.get("quantity") or 0) not in (0, 1) else ""
        return whole or importer.clean(item.get("display")) or _join(quantity, unit, note)
    line = _join(_amount(item.get("quantity")), unit, food)
    return f"{line}, {note}" if note else line


def _mealie_rows(items, *tables):
    """Ingredients of Mealie with their groups. A title on one starts a group."""
    rows, section = [], ""
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and importer.clean(item.get("title")):
            section = importer.clean(item["title"])
        line = _mealie_line(item, *tables)
        if line:
            rows.append({"section": section, "text": line})
    return rows


def _mealie_steps(items):
    """Steps of Mealie with their groups."""
    rows, section = [], ""
    for item in items if isinstance(items, list) else []:
        text = item.get("text") if isinstance(item, dict) else item
        if isinstance(item, dict) and importer.clean(item.get("title")):
            section = importer.clean(item["title"])
        text = " ".join(_plain(line) for line in _text(text).split("\n") if _plain(line))
        if text:
            rows.append({"section": section, "text": text})
    return rows


def _mealie_notes(items):
    """Notes of Mealie as one text."""
    out = []
    for note in items if isinstance(items, list) else []:
        if isinstance(note, dict) and _text(note.get("text")):
            title = importer.clean(note.get("title"))
            out.append((f"{title}: " if title else "") + _text(note["text"]))
    return "\n\n".join(out)


def _mealie(found, pictures=()):
    """One recipe as Mealie writes it to a file of its own."""
    number, yield_text = importer.servings(found.get("recipeYield"))
    facts = found.get("nutrition") if isinstance(found.get("nutrition"), dict) else {}
    labels = [*(found.get("tags") or []), *(found.get("recipeCategory") or [])]
    return _recipe(
        "Mealie",
        pictures,
        title=importer.clean(found.get("name")),
        description=found.get("description"),
        servings=_number(found.get("recipeServings")) or number,
        yield_text=yield_text,
        prep_min=importer.minutes(found.get("prepTime")),
        cook_min=importer.minutes(found.get("performTime") or found.get("cookTime")),
        total_min=importer.minutes(found.get("totalTime")),
        ingredients=_mealie_rows(found.get("recipeIngredient")),
        steps=_mealie_steps(found.get("recipeInstructions")),
        notes=_mealie_notes(found.get("notes")),
        nutrition={name: str(value) for name, value in facts.items() if value and not name.startswith("@")},
        keywords=[_name(label) for label in labels],
        source_url=importer.clean(found.get("orgURL")),
        my_rating=_stars(found.get("rating")),
        details={"added": importer.clean(found.get("dateAdded"))[:10]},
    )


def _mealie_backup(archive, tables):
    """Every recipe in a Mealie backup, which is a copy of its database."""

    def rows(name):
        """The rows of a table, without anything that isn't one."""
        return [row for row in tables.get(name) or [] if isinstance(row, dict)]

    def by_recipe(name):
        """The rows of a table for each recipe, in order."""
        out: dict = {}
        for row in sorted(rows(name), key=lambda row: row.get("position") or 0):
            out.setdefault(row.get("recipe_id"), []).append(row)
        return out

    foods, units, tags, categories = (
        {row.get("id"): importer.clean(row.get("name")) for row in rows(name)}
        for name in ("ingredient_foods", "ingredient_units", "tags", "categories")
    )
    lines, steps, notes, facts = map(
        by_recipe, ("recipes_ingredients", "recipe_instructions", "notes", "recipe_nutrition")
    )
    tagged, filed = by_recipe("recipes_to_tags"), by_recipe("recipes_to_categories")
    pictures = {}  # recipe id without dashes -> name in the zip
    for name in archive.ending(*PICTURES):
        found = re.search(r"recipes/([0-9a-fA-F-]{32,36})/images/original\.", name)
        if found:
            pictures[found.group(1).replace("-", "").lower()] = name
    for row in rows("recipes"):
        rid = row.get("id")
        nutrition = (facts.get(rid) or [{}])[0]
        picture = pictures.get(str(rid).replace("-", "").lower())
        number, yield_text = importer.servings(row.get("recipe_yield"))
        yield _recipe(
            "Mealie",
            [archive.read(picture)] if picture else [],
            title=importer.clean(row.get("name")),
            description=row.get("description"),
            servings=_number(row.get("recipe_servings")) or number,
            yield_text=yield_text,
            prep_min=importer.minutes(row.get("prep_time")),
            cook_min=importer.minutes(row.get("perform_time") or row.get("cook_time")),
            total_min=importer.minutes(row.get("total_time")),
            ingredients=_mealie_rows(lines.get(rid), foods, units),
            steps=_mealie_steps(steps.get(rid)),
            notes=_mealie_notes(notes.get(rid)),
            nutrition={
                re.sub(r"_(\w)", lambda m: m.group(1).upper(), name): str(value)
                for name, value in nutrition.items()
                if value and (name == "calories" or name.endswith("_content"))
            },
            keywords=[
                *(tags.get(link.get("tag_id"), "") for link in tagged.get(rid, [])),
                *(categories.get(link.get("category_id"), "") for link in filed.get(rid, [])),
            ],
            source_url=importer.clean(row.get("org_url")),
            my_rating=_stars(row.get("rating")),
            details={"added": importer.clean(row.get("date_added") or row.get("created_at"))[:10]},
        )


# --- Mela, Recipe Keeper, tables of text ---------------------------------------------------------


def _mela(found):
    """One recipe of Mela."""
    number, yield_text = importer.servings(found.get("yield"))
    return _recipe(
        "Mela",
        [_base64(image) for image in found.get("images") or []],
        title=importer.clean(found.get("title")),
        description=found.get("text"),
        servings=number,
        yield_text=yield_text,
        prep_min=importer.minutes(found.get("prepTime")),
        cook_min=importer.minutes(found.get("cookTime")),
        total_min=importer.minutes(found.get("totalTime")),
        ingredients=_lines(found.get("ingredients")),
        steps=_lines(found.get("instructions"), steps=True),
        notes=_text(found.get("notes")),
        nutrition=_written_nutrition(_text(found.get("nutrition"))),
        keywords=found.get("categories") or [],
        source_url=importer.clean(found.get("link")),
        favorite=found.get("favorite"),
    )


def _recipe_keeper(archive, name):
    """Every recipe in the recipes.html of Recipe Keeper."""
    soup = BeautifulSoup(archive.read(name) or b"", "lxml")
    folder = str(PurePosixPath(name).parent)
    for card in soup.select("div.recipe-details"):

        def text(prop, card=card):
            """What a card says for a property, on one line."""
            tag = card.find(attrs={"itemprop": prop})
            return importer.clean(tag.get("content") or tag.get_text(" ")) if tag else ""

        def block(prop, card=card):
            """The same for a longer text, with a line for each paragraph."""
            tag = card.find(attrs={"itemprop": prop})
            return "\n".join(p.get_text(" ", strip=True) for p in tag.find_all("p")) if tag else ""

        def time(kind, card=card):
            """A time of a card in minutes: "prepTime" or "cookTime"."""
            tag = card.find("meta", attrs={"itemprop": kind}) or card.find(attrs={"meta": kind})
            return importer.minutes(tag.get("content") or tag.get_text()) if tag else None

        # The same photo is often named twice: as the main one and in the list.
        photos = [img.get("src", "") for img in card.select("img.recipe-photo, .recipe-photos-div img")]
        places = [photo if folder == "." else f"{folder}/{photo}" for photo in dict.fromkeys(photos) if photo]
        source = card.find(attrs={"itemprop": "recipeSource"})
        link = source.find("a") if source else None
        labels = card.find_all(attrs={"itemprop": re.compile("^recipe(Category|Course|Collection)$")})
        number, yield_text = importer.servings(text("recipeYield"))
        yield _recipe(
            "Recipe Keeper",
            [archive.read(place) for place in places],
            title=text("name"),
            servings=number,
            yield_text=yield_text,
            prep_min=time("prepTime"),
            cook_min=time("cookTime"),
            ingredients=_lines(block("recipeIngredients")),
            steps=_lines(block("recipeDirections"), steps=True),
            notes=block("recipeNotes"),
            keywords=[importer.clean(tag.get("content") or tag.get_text()) for tag in labels],
            source_url=(link.get("href") or "") if link else "",
            source_name="" if link else text("recipeSource"),
            my_rating=_stars(text("recipeRating")),
            favorite=text("recipeIsFavourite") == "True",
        )


# What the columns of a table can be called, in lower case and without punctuation
COLUMNS = {
    "title": "title name recipe recipename",
    "description": "description summary",
    "ingredients": "ingredients ingredient",
    "steps": "directions instructions method steps preparation",
    "notes": "notes note comments",
    "servings": "servings serves yield yields quantity",
    "prep_min": "preptime preparationtime prep",
    "cook_min": "cooktime cookingtime cook",
    "total_min": "totaltime total",
    "source_url": "url sourceurl originalurl link website",
    "source_name": "source author urlhost",
    "picture": "photourl imageurl image photo picture",
    "keywords": "tags categories category course cuisine keywords mainingredient",
    "my_rating": "rating stars",
}
FACT_COLUMNS = {
    "calories": "calories",
    "fat": "fatContent",
    "saturatedfat": "saturatedFatContent",
    "cholesterol": "cholesterolContent",
    "sodium": "sodiumContent",
    "sugar": "sugarContent",
    "carbohydrate": "carbohydrateContent",
    "fiber": "fiberContent",
    "protein": "proteinContent",
}


def _table(text):
    """Every recipe in a .csv file."""
    try:
        dialect = csv.Sniffer().sniff(text[:5000].split("\n")[0], ",;\t")
    except csv.Error:
        dialect = csv.excel
    csv.field_size_limit(MOST_BYTES)
    reader = csv.reader(io.StringIO(text, newline=""), dialect, doublequote=True)
    head = [re.sub(r"[^a-z]", "", name.lower()) for name in next(reader, [])]
    places = {
        field: [i for i, name in enumerate(head) if name in names.split()] for field, names in COLUMNS.items()
    }
    if not places["title"] or not (places["ingredients"] or places["steps"]):
        raise NotAnExport("That table has no columns for the name and ingredients of a recipe.")
    facts = {i: FACT_COLUMNS[name] for i, name in enumerate(head) if name in FACT_COLUMNS}
    for row in reader:

        def first(field, row=row):
            """The first column with this meaning that has something in it."""
            return next((row[i] for i in places[field] if i < len(row) and row[i].strip()), "")

        if first("title"):
            number, yield_text = importer.servings(first("servings"))
            # A cell can hold lines, or everything on one line with bars between.
            ingredients = first("ingredients")
            ingredients = (
                ingredients if "\n" in ingredients else ingredients.replace("|", "\n").replace("; ", "\n")
            )
            yield _recipe(
                "a table",
                title=importer.clean(first("title")),
                description=first("description"),
                servings=number,
                yield_text=yield_text,
                prep_min=_table_minutes(first("prep_min")),
                cook_min=_table_minutes(first("cook_min")),
                total_min=_table_minutes(first("total_min")),
                ingredients=_lines(ingredients),
                steps=_lines(first("steps"), steps=True),
                notes=_text(first("notes")),
                nutrition={name: row[i] for i, name in facts.items() if i < len(row) and row[i].strip()},
                keywords=[
                    word for i in places["keywords"] if i < len(row) for word in re.split(r"[,;^|]", row[i])
                ],
                images=[first("picture")] if first("picture").startswith("http") else [],
                source_url=first("source_url") if first("source_url").startswith("http") else "",
                source_name=importer.clean(first("source_name")),
                my_rating=_stars(first("my_rating")),
            )


def _table_minutes(text):
    """A time in a table: "45", "0:45" or "45 min"."""
    clock = re.fullmatch(r"\s*(\d{1,2}):(\d{2})(?::\d{2})?\s*", text)
    if clock:
        return int(clock.group(1)) * 60 + int(clock.group(2)) or None
    return importer.minutes(f"{text} min" if text.strip().isdigit() else text)


def _plan_to_eat(text):
    """Every recipe in the older text export of Plan to Eat: "Title: ..." and so on, with a line of dashes between."""
    labels = {
        "description": "description",
        "source": "source_url",
        "photo url": "picture",
        "prep time": "prep_min",
        "cook time": "cook_min",
        "serves": "servings",
        "tags": "keywords",
    }
    for block in re.split(r"^-{10,}.*$", text.replace("\r", ""), flags=re.M):
        found: dict = {"ingredients": "", "directions": ""}
        part = None
        # "Ingredients:" and "Directions:" stand on a line of their own, and everything below belongs to them
        for line in block.split("\n"):
            label, colon, rest = line.partition(":")
            label = label.strip().lower()
            if colon and label == "title":
                found["title"], part = rest.strip().strip('"'), None
            elif colon and label in ("ingredients", "directions"):
                part = label
            elif colon and part is None and label in labels:
                found[labels[label]] = rest.strip()
            elif part:
                found[part] += line + "\n"
        if found.get("title"):
            number, yield_text = importer.servings(found.get("servings"))
            source = found.get("source_url", "")
            yield _recipe(
                "Plan to Eat",
                title=found["title"],
                description=found.get("description"),
                servings=number,
                yield_text=yield_text,
                prep_min=_table_minutes(found.get("prep_min", "")),
                cook_min=_table_minutes(found.get("cook_min", "")),
                ingredients=_lines(found["ingredients"]),
                steps=_lines(found["directions"], steps=True),
                images=[found["picture"]] if found.get("picture", "").startswith("http") else [],
                keywords=re.split(r"[,^]", found.get("keywords", "")),
                source_url=source if source.startswith("http") else "",
                source_name="" if source.startswith("http") else source,
            )


# --- schema.org ----------------------------------------------------------------------------------


def from_schema(data, app="a recipe file", pictures=()):
    """Every recipe in JSON of the schema.org form. Ladle's own export has a few more things in it."""
    for item in importer.walk(data):
        if not importer.is_recipe(item):
            continue
        recipe = importer.from_schema(item, importer.clean(item.get("url")))
        sections, comment = item.get("ladleSections"), item.get("comment")
        own = isinstance(sections, list)
        if own and len(sections) == len(recipe["ingredients"]):
            for ingredient, section in zip(recipe["ingredients"], sections, strict=True):
                ingredient["section"] = importer.clean(section)
        found = _recipe(
            app,
            pictures,
            **{
                **recipe,
                # Our own files keep the line breaks in notes. Elsewhere "comment" can be anything.
                "notes": comment if own and isinstance(comment, str) else importer.clean(comment),
                "source_url": importer.clean(item.get("url")),
                "source_name": importer.clean(item.get("ladleSource")),
                "servings": _number(item.get("ladleServings")) or recipe["servings"],
            },
        )
        if own:
            found["recipe"]["details"] = item.get("ladleDetails") or {}
            found["recipe"]["visibility"] = item.get("ladleVisibility")
            found["pictures"] = found["pictures"] or [
                photo for photo in map(_base64, item.get("ladlePhotos") or []) if photo
            ]
        yield found


# --- which one is it? ----------------------------------------------------------------------------


def _is_mealie(found):
    """Whether some JSON is a recipe as Mealie writes it, rather than plain schema.org."""
    return isinstance(found, dict) and "recipeIngredient" in found and ("orgURL" in found or "slug" in found)


def _from_zip(archive):
    """Every recipe in a zip, whichever app it is from."""
    if archive.ending(".paprikarecipe"):
        yield from (_paprika(archive.read(name) or b"") for name in archive.ending(".paprikarecipe"))
        return
    if archive.ending(".melarecipe"):
        found = (archive.json(name) for name in archive.ending(".melarecipe"))
        yield from (_mela(one) for one in found if isinstance(one, dict))
        return
    database = next(iter(archive.ending("database.json")), None)
    tables = archive.json(database) if database else None
    if isinstance(tables, dict) and "recipes" in tables:
        yield from _mealie_backup(archive, tables)
        return
    keeper = next(iter(archive.ending("recipes.html")), None)
    if keeper and b"recipe-details" in (archive.read(keeper) or b""):
        yield from _recipe_keeper(archive, keeper)
        return
    if "recipe.json" in archive.names and isinstance((archive.json("recipe.json") or {}).get("steps"), list):
        yield _tandoor(archive)
        return
    yield from _loose_files(archive)


def _loose_files(archive):
    """The files in a zip one by one: other apps' JSON with a picture beside it, zips, saved pages and photos."""
    used = set()
    for name in archive.ending(".json"):
        found = archive.json(name)
        folder = str(PurePosixPath(name).parent)
        beside = [
            other for other in archive.ending(*PICTURES) if folder != "." and other.startswith(folder + "/")
        ]
        # The original first, then the largest that is there
        beside.sort(
            key=lambda other: (
                "original" not in other and "full" not in other,
                "min" in other or "thumb" in other,
            )
        )
        pictures = [data for data in (archive.read(other) for other in beside[:1]) if data]
        if _is_mealie(found):
            yield _mealie(found, pictures)
            used.update(beside)
        else:
            app = "Nextcloud" if PurePosixPath(name).name == "recipe.json" else "a recipe file"
            recipes = list(from_schema(found, app, pictures)) if found is not None else []
            yield from recipes
            used.update(beside if recipes else ())
        used.add(name)
    for name in archive.ending(".zip", ".paprikarecipes", ".melarecipes"):
        try:
            yield from _from_zip(_Zip(io.BytesIO(archive.read(name) or b"")))
        except (zipfile.BadZipFile, NotAnExport):
            log.info("Skipped a damaged file inside an import")
    for name in archive.ending(*PAGES, *PICTURES, *files.DOCUMENTS):
        if name not in used and "_files/" not in name:  # the pictures that belong to a saved page
            data = archive.read(name)
            if data:
                yield {"file": PurePosixPath(name).name, "data": data}


def kind_of(name, head):
    """What a file is, by its first bytes and, failing that, its name.

    Returns "photo" and "page" for things that hold one recipe, "document" for what files.py opens, which can hold many,
    and "archive" for what read() takes apart.
    """
    ending = PurePosixPath(name.lower()).suffix
    if files.is_document(name, head):
        return "document"
    if head[:4] == b"PK\x03\x04" or head[:2] == b"\x1f\x8b":
        return "archive"
    is_picture = (
        head[:3] == b"\xff\xd8\xff"
        or head[:8] == b"\x89PNG\r\n\x1a\n"
        or head[:4] in (b"GIF8", b"BM6\x00", b"II*\x00", b"MM\x00*")
    )
    if is_picture or head[8:12] == b"WEBP" or head[4:8] == b"ftyp" or ending in PICTURES:
        return "photo"
    start = head.lstrip(b"\xef\xbb\xbf \t\r\n")[:1]
    if ending in (".csv", ".tsv") or start in (b"{", b"[") or ending == ".json":
        return "archive"
    if ending == ".txt" and re.search(rb"(?mi)^title:.*", head) and re.search(rb"(?mi)^ingredients:", head):
        return "archive"
    if head[:2] in (b"\xff\xfe", b"\xfe\xff"):  # text the way Notepad saves it as "Unicode"
        return "page"
    if b"\x00" in head[:1000] or ending in (".exe", ".xls", ".ppt"):
        raise NotAnExport(files.CANT[""])
    return "page"


def read(path, name):
    """Every recipe in the export of an app, one after another, so that a large file never has to be held whole.

    path: where the file is
    name: what the person's file was called

    Gives {"recipe", "pictures"} for a recipe, and {"file", "data"} for a page or photo that has to be read first.
    Raises NotAnExport if there is nothing in it.
    """
    count = 0
    for found in _recipes_in(path, name):
        if not found or ("recipe" in found and not found["recipe"]["title"]):
            continue
        count += 1
        if count > MOST_RECIPES:
            raise NotAnExport(f"That file has more than {MOST_RECIPES:,} recipes. Split it up first.")
        yield found
    if not count:
        raise NotAnExport("There are no recipes in that file.")


def _recipes_in(path, name):
    """The part of read() that chooses the reader."""
    with open(path, "rb") as file:
        head = file.read(4)
    if head == b"PK\x03\x04":
        try:
            yield from _from_zip(_Zip(path))
        except zipfile.BadZipFile as e:
            raise NotAnExport("That file is damaged or wasn't uploaded completely.") from e
        return
    data = path.read_bytes()
    if head[:2] == b"\x1f\x8b":  # one recipe shared from Paprika
        yield _paprika(data)
        return
    text = data.decode("utf-8-sig", "replace")
    found = _load(data)
    if found is None:
        yield from _plan_to_eat(text) if re.search(r"(?mi)^title:", text) else _table(text)
    elif _is_mealie(found):
        yield _mealie(found)
    elif isinstance(found, dict) and "ingredients" in found and "instructions" in found and "title" in found:
        yield _mela(found)
    else:
        yield from from_schema(found)
