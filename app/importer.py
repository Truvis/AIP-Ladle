"""Turns a link, a saved page or plain text into a recipe.

read_html() reads a page and read_text() reads plain text. Getting the page is up to download.py. For a page, each
reader below is tried in turn, and later ones fill gaps left by earlier ones:
  1. JSON-LD recipe data        (most recipe sites publish this for search engines)
  2. Microdata / RDFa           (older sites)
  3. recipe-scrapers            (open-source readers for hundreds of named sites)
  4. Known recipe layouts       (WP Recipe Maker, Tasty, Mediavine and others)
  5. Headings and lists         (anything with "Ingredients" and "Method" on the page)
  6. AI                         (only if switched on)

A recipe is passed around as a plain dict. Readers fill in what they find:

    title, description, notes, source_url, source_name   text
    servings                                             a number, or None
    yield_text                                           "24 cookies", when that says more than the number
    prep_min, cook_min, total_min                        minutes, or None
    ingredients, steps                                   lists of {"section": "", "text": ""}
    images                                               addresses of pictures, best first
    details                                              what else the site says, see _details()
    author, published                                    who wrote it, and the day it appeared (YYYY-MM-DD)
    nutrition                                            {"calories": "420 kcal", ...}, with schema.org names
    keywords                                             the site's own labels, not yet standard tags
"""

import copy
import html as htmllib
import json
import logging
import math
import re
from collections import deque
from datetime import date
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse

from bs4 import BeautifulSoup

from .download import ImportProblem
from .ingredients import QTY, is_heading, normalise_fractions

try:
    import recipe_scrapers
except Exception:  # optional: the other readers work without it
    recipe_scrapers = None

log = logging.getLogger("ladle")

# Words in a link that say where a visitor came from, not which page it is
TRACKING = re.compile(r"utm_|fbclid|gclid|mc_[ce]id|igshid|ref$|ref_src", re.I)


def same_page(url):
    """A form of a link in which different addresses of one page are the same: without http(s), "www.", a slash at
    the end, and the endings of phone and print versions. Only for comparing. "" for no link."""
    try:
        parts = urlparse(tidy_url(url))
        host = re.sub(r"^(www|m|amp|mobile)\.", "", parts.netloc.lower())
    except ValueError:
        return url
    path = re.sub(r"(/(amp|print|index\.(html?|php)))*/*$", "", re.sub(r"/{2,}", "/", parts.path))
    path = re.sub(r"/wprm_print/.*$", "", path)
    words = [(name, value) for name, value in parse_qsl(parts.query) if name.lower() not in PAGE_VERSIONS]
    return f"{host}{path}{'?' + urlencode(sorted(words)) if words else ''}" if host else ""


PAGE_VERSIONS = {"amp", "print", "outputtype", "view", "servings", "units"}


def tidy_url(url):
    """The link without tracking words and without "#comments", so the same page is always the same link."""
    try:
        parts = urlparse(url)
    except ValueError:
        return url
    words = parse_qsl(parts.query, keep_blank_values=True)
    kept = [(name, value) for name, value in words if not TRACKING.match(name)]
    query = urlencode(kept) if len(kept) < len(words) else parts.query  # don't rewrite a link needlessly
    return parts._replace(query=query, fragment="").geturl()


# --- small helpers -------------------------------------------------------------------------------

BULLETS = re.compile(r"^[▢☐□•·*\-\s]+")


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
WRITTEN_DURATION = re.compile(r"(\d+(?:\.\d+)?)\s*(d(?:ays?)?|h(?:ours?|rs?|r)?|m(?:in(?:ute)?s?)?)\b")


def minutes(value):
    """A length of time as whole minutes, or None. Reads "PT1H30M", "1 hr 30 min", "90 minutes" and 90."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value) or None
    text = clean(value)
    iso = ISO_DURATION.match(text)
    if iso:
        days, hours, mins, seconds = (float(part or 0) for part in iso.groups())
        return int(days * 1440 + hours * 60 + mins + seconds / 60) or None
    total = 0.0
    for number, unit in WRITTEN_DURATION.findall(normalise_fractions(text.lower())):
        total += float(number) * {"d": 1440, "h": 60, "m": 1}[unit[0]]
    return int(total) or None


def servings(value):
    """How much a recipe makes, as (number, text).

    The text is empty when it adds nothing: "4 servings" gives (4, ""), "24 cookies" gives (24, "24 cookies").
    Sites often give both, such as ["4", "4 servings"]; the one that mentions servings is preferred.
    """
    texts = [clean(item) for item in (value if isinstance(value, list) else [value])]
    texts = [text for text in texts if text]
    texts.sort(key=lambda text: not re.search(r"serv|people|portion", text, re.I))
    for text in texts:
        number = re.search(r"\d+(?:\.\d+)?", text)
        if number and 0 < float(number.group()) < 1000:
            words = next((other for other in texts if re.search(r"[a-z]", other, re.I)), "")
            says_nothing_new = re.search(r"^\D*\d+\s*(servings?|people|portions?)?$", words, re.I)
            return float(number.group()), "" if says_nothing_new else words[:80]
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
    if len(parts) < 2 and len(text) > 350:
        parts = []
        for sentence in re.split(r"(?<=[.!])\s+(?=[A-Z])", text):
            if parts and len(parts[-1]) < 160:  # keep short sentences together
                parts[-1] += " " + sentence
            else:
                parts.append(sentence)
    return [strip_number(part) for part in parts]


def _rows(texts, section=""):
    """Texts as ingredient or step rows, without the empty ones."""
    return [{"section": section, "text": text} for text in texts if text]


# --- 1. JSON-LD ----------------------------------------------------------------------------------
#
# <script type="application/ld+json">{"@type": "Recipe", "name": ...}</script>
# Described at https://schema.org/Recipe. Search engines ask for it, so nearly every recipe site has it.

# Comment marks that some sites wrap around the data: <!-- -->, <![CDATA[ ]]>
WRAPPERS = re.compile(
    r"^\s*(?:<!--|//<!\[CDATA\[|<!\[CDATA\[|/\*<!\[CDATA\[\*/)|(?:-->|//\]\]>|\]\]>|/\*\]\]>\*/)\s*$"
)


def _load_json(raw):
    """Parse JSON as published, which isn't always valid. Returns None if it can't be repaired."""
    raw = WRAPPERS.sub("", raw.strip()).strip().rstrip(";")
    without_trailing_commas = re.sub(r",\s*([}\]])", r"\1", raw)
    for attempt in (raw, without_trailing_commas):
        try:
            return json.loads(attempt, strict=False)  # not strict: line breaks inside text are allowed
        except ValueError:
            continue
    return None


def walk(data):
    """Every object in some JSON, however deeply nested. Sites put the recipe in many different places."""
    waiting = deque([data])
    while waiting:
        item = waiting.popleft()
        if isinstance(item, dict):
            yield item
            waiting.extend(value for value in item.values() if isinstance(value, (dict, list)))
        elif isinstance(item, list):
            waiting.extend(item)


def is_recipe(item):
    """Whether a JSON object says it is a recipe. The type can be a list, or a full address."""
    kinds = item.get("@type")
    kinds = kinds if isinstance(kinds, list) else [kinds]
    return any(str(kind).rsplit("/", 1)[-1].lower() == "recipe" for kind in kinds)


def _schema_steps(value, section=""):
    """The method, which comes as text, HTML, a list, or nested HowToSection and HowToStep objects."""
    if isinstance(value, str):
        text = htmllib.unescape(value)
        if not re.search(r"<(li|p|br)\b", text, re.I):
            return _rows([clean(part) for part in split_steps(text)], section)
        found = BeautifulSoup(text, "lxml").find_all(["li", "p"])
        texts = [clean(tag.get_text(" ")) for tag in found]
        texts = texts or [clean(part) for part in re.split(r"<br\s*/?>", text, flags=re.I)]
        return _rows([strip_number(text) for text in texts], section)

    if isinstance(value, dict):
        kind, inner = str(value.get("@type")), value.get("itemListElement")
        if inner is None:
            text = clean(value.get("text") or value.get("description") or value.get("name"))
            return _rows([strip_number(text)], section)
        if "HowToStep" in kind:  # one step, made up of several directions
            return _rows(
                [" ".join(clean(part) for part in (inner if isinstance(inner, list) else [inner]))], section
            )
        return _schema_steps(inner, clean(value.get("name")) if "HowToSection" in kind else section)

    if isinstance(value, list):
        if len(value) == 1 and isinstance(value[0], str):  # the whole method as the only entry of a list
            return _schema_steps(value[0], section)
        out = []
        for item in value:
            out += (
                _rows([strip_number(clean(item))], section)
                if isinstance(item, str)
                else _schema_steps(item, section)
            )
        return out
    return []


def _images(value, base):
    """Addresses of pictures. They come as text, as objects, or as lists of either.

    base: the page's own address, to complete links such as "/photos/1.jpg".
    """
    out = []
    for item in value if isinstance(value, list) else [value]:
        if isinstance(item, dict):
            item = item.get("url") or item.get("contentUrl") or item.get("@id")
        if isinstance(item, list):
            item = item[0] if item else None
        if isinstance(item, str) and item.strip() and not item.startswith("data:"):
            try:
                out.append(urljoin(base, htmllib.unescape(item.strip())))
            except ValueError:  # "http://[broken"
                continue
    return out


def _people(value):
    """Names of the authors, whether they come as text, as objects or as a list of either."""
    names = [clean(item) for item in (value if isinstance(value, list) else [value])]
    # Some sites give the address of the author's page instead of a name.
    return ", ".join(name for name in names if name and not name.startswith("http"))


def _day(value):
    """The day in a date such as "2024-03-05T08:00:00+00:00", or "" if there isn't one."""
    found = re.match(r"\d{4}-\d{2}-\d{2}", clean(value))
    try:
        return date.fromisoformat(found.group()).isoformat() if found else ""
    except ValueError:  # "2024-00-00"
        return ""


def _words(value):
    """Labels, whether they come as a list or as "easy, dinner; quick"."""
    out = []
    for item in value if isinstance(value, list) else [value]:
        out += [word.strip() for word in re.split(r"[,;|]", clean(item)) if word.strip()]
    return out


def _diets(value):
    """ "https://schema.org/GlutenFreeDiet" as "Gluten Free"."""
    names = (str(item).rsplit("/", 1)[-1] for item in (value if isinstance(value, list) else [value]) if item)
    return [re.sub(r"(?<!^)(?=[A-Z])", " ", name).replace(" Diet", "") for name in names]


def from_schema(data, base):
    """A schema.org Recipe object as our kind of recipe. Used for JSON-LD, microdata and imported files."""
    number, yield_text = servings(data.get("recipeYield") or data.get("yield"))
    lines = data.get("recipeIngredient") or data.get("ingredients") or []
    if not isinstance(lines, list):
        lines = re.split(r"\n|<br\s*/?>", str(lines))
    nutrition = data.get("nutrition")
    if isinstance(nutrition, list):
        nutrition = nutrition[0] if nutrition else None
    if not isinstance(nutrition, dict):
        nutrition = {}
    labels = [data.get(name) for name in ("keywords", "recipeCategory", "recipeCuisine")]
    return {
        "title": clean(data.get("name") or data.get("headline")),
        "description": clean(data.get("description")),
        "servings": number,
        "yield_text": yield_text,
        "prep_min": minutes(data.get("prepTime")),
        "cook_min": minutes(data.get("cookTime")),
        "total_min": minutes(data.get("totalTime")),
        "ingredients": _rows([clean(line) for line in lines]),
        "steps": _schema_steps(data.get("recipeInstructions") or []),
        "images": _images(data["image"], base) if data.get("image") else [],
        "nutrition": {
            name: clean(v) for name, v in nutrition.items() if not name.startswith("@") and clean(v)
        },
        "keywords": [word for label in labels for word in _words(label)]
        + _diets(data.get("suitableForDiet")),
        "author": _people(data.get("author")),
        "published": _day(data.get("datePublished")),
        "details": _details(data),
    }


def _details(data):
    """Everything else a site says about its recipe, under names of our own. Only what is there is included.

    rating, rating_count   what the site's visitors thought, out of 5
    updated                the day it was last changed there
    category, cuisine, keywords, diet, method   the site's own labels, before they were made standard
    equipment, cost, language, publisher, video, photo_credit, based_on
    """
    rating = data.get("aggregateRating")
    rating = rating[0] if isinstance(rating, list) and rating else rating
    rating = rating if isinstance(rating, dict) else {}
    video = data.get("video")
    video = video[0] if isinstance(video, list) and video else video
    video = video if isinstance(video, dict) else {"url": video}
    picture = data.get("image")
    picture = picture[0] if isinstance(picture, list) and picture else picture
    credit = picture.get("creditText") or picture.get("author") if isinstance(picture, dict) else None
    tools = data.get("tool") or []
    out = {
        "rating": _rating(rating),
        "rating_count": _count(rating.get("ratingCount") or rating.get("reviewCount")),
        "updated": _day(data.get("dateModified")),
        "category": _words(data.get("recipeCategory")),
        "cuisine": _words(data.get("recipeCuisine")),
        "keywords": _words(data.get("keywords")),
        "diet": _diets(data.get("suitableForDiet")),
        "method": clean(data.get("cookingMethod")),
        "equipment": [clean(tool) for tool in (tools if isinstance(tools, list) else [tools])],
        "cost": clean(data.get("estimatedCost")),
        "language": clean(data.get("inLanguage")),
        "publisher": clean(data.get("publisher")),
        "video": clean(video.get("contentUrl") or video.get("embedUrl") or video.get("url")),
        "photo_credit": clean(credit),
        "based_on": clean(data.get("isBasedOn")),
    }
    return {name: value for name, value in out.items() if value}


def _count(value):
    """A whole number, however it is written: 812, "812" or "1,812". None if there isn't one."""
    digits = re.sub(r"[,\s]", "", clean(value))
    return int(digits) if re.fullmatch(r"\d{1,9}", digits) else None


def _rating(value):
    """A site's average rating, turned into one out of 5. Some sites rate out of 10 or 100."""
    try:
        rating, best = float(clean(value.get("ratingValue"))), float(clean(value.get("bestRating")) or 5)
    except ValueError:
        return None
    return round(rating / best * 5, 1) if best > 0 and 0 < rating <= best else None


def read_jsonld(soup, base):
    """Reader 1. A page can hold several recipes, such as "you may also like". The fullest one wins."""
    found, by_id = [], {}
    for tag in soup.find_all("script", type=re.compile(r"ld\+json", re.I)):
        for item in walk(_load_json(tag.string or tag.get_text() or "")):
            if is_recipe(item):
                found.append(item)
            if isinstance(item.get("@id"), str) and item.get("name"):
                by_id[item["@id"]] = item
    for item in found:
        # Many blogs describe the author once, elsewhere on the page, and only refer to that: {"@id": "...#sam"}
        author = item.get("author")
        if isinstance(author, dict) and not author.get("name") and isinstance(author.get("@id"), str):
            item["author"] = by_id.get(author["@id"])
    return max((from_schema(item, base) for item in found), key=score, default=None)


# --- 2. microdata and RDFa -----------------------------------------------------------------------
#
# The same information written into the page's own tags: <li itemprop="recipeIngredient">2 eggs</li>

REPEATED = {
    "recipeIngredient",
    "ingredients",
    "recipeInstructions",
    "image",
    "recipeCategory",
    "recipeCuisine",
    "keywords",
    "recipeYield",
}


def _microdata_value(tag, name):
    """What one marked tag says. The value can be in an attribute, or simply the text on the page."""
    if name == "image":
        return tag.get("content") or tag.get("src") or tag.get("data-src") or tag.get("href")
    if name in ("prepTime", "cookTime", "totalTime", "datePublished"):
        return tag.get("content") or tag.get("datetime") or tag.get_text(" ")
    if name == "recipeInstructions":
        items = tag.find_all("li") or tag.find_all("p")
        return [clean(item.get_text(" ")) for item in items] or clean(tag.get_text(" "))
    return tag.get("content") or tag.get_text(" ")


def read_microdata(soup, base):
    """Reader 2. Collects the marked tags into the same shape as JSON-LD, then reads that."""
    root = soup.find(attrs={"itemtype": re.compile(r"schema\.org/Recipe", re.I)})
    mark, scope = "itemprop", "itemscope"
    if not root:  # RDFa uses other attributes for the same idea
        root = soup.find(attrs={"typeof": re.compile(r"(^|:|\s)Recipe\b")})
        mark, scope = "property", "typeof"
    if not root:
        return None

    data = {}
    for tag in root.find_all(attrs={mark: True}):
        # Skip what belongs to something inside the recipe: the "name" of an author or a reviewer isn't the title.
        owner = tag.find_parent(attrs={scope: True})
        if owner is not None and owner is not root and root in owner.parents:
            if "HowTo" not in str(owner.get("itemtype") or owner.get("typeof") or ""):
                continue
        for name in str(tag.get(mark)).split():
            name = name.split(":")[-1]  # "schema:name"
            if name == "nutrition":
                facts = tag.find_all(attrs={mark: True})
                data[name] = {
                    str(f.get(mark)).split(":")[-1]: f.get("content") or f.get_text(" ") for f in facts
                }
                continue
            value = _microdata_value(tag, name)
            if value and name in REPEATED:
                data.setdefault(name, []).extend(value if isinstance(value, list) else [value])
            elif value:
                data.setdefault(name, value)
    return from_schema(data, base)


# --- 3. recipe-scrapers --------------------------------------------------------------------------


def read_scrapers(html, base):
    """Reader 3: the open-source recipe-scrapers library, which knows hundreds of sites by name.

    It raises an error for anything a page doesn't have, so every value is asked for on its own.
    """
    if recipe_scrapers is None:
        return None
    try:
        page = recipe_scrapers.scrape_html(html, org_url=base, supported_only=False)
    except Exception:
        return None

    def get(name, default):
        try:
            return getattr(page, name)() or default
        except Exception:
            return default

    ingredients = []
    for group in get("ingredient_groups", []):
        section = clean(getattr(group, "purpose", ""))
        ingredients += _rows([clean(line) for line in getattr(group, "ingredients", [])], section)
    number, yield_text = servings(get("yields", None))
    labels = [get(name, []) for name in ("keywords", "category", "cuisine")]
    return {
        "title": clean(get("title", "")),
        "description": clean(get("description", "")),
        "servings": number,
        "yield_text": yield_text,
        "prep_min": minutes(get("prep_time", None)),
        "cook_min": minutes(get("cook_time", None)),
        "total_min": minutes(get("total_time", None)),
        "ingredients": ingredients or _rows([clean(line) for line in get("ingredients", [])]),
        "steps": _rows([clean(step) for step in get("instructions_list", [])]),
        "images": _images(get("image", []), base),
        "nutrition": {name: clean(value) for name, value in get("nutrients", {}).items()},
        "keywords": [word for label in labels for word in _words(label)],
        "author": _people(get("author", "")),
    }


# --- 4. known layouts ----------------------------------------------------------------------------
#
# Most blogs use one of a few recipe-card plugins, which always use the same class names.
# Each entry: the card, an ingredient, a step, and the heading of a group.

LAYOUTS = [
    (  # WP Recipe Maker
        ".wprm-recipe-container, .wprm-recipe",
        ".wprm-recipe-ingredient",
        ".wprm-recipe-instruction-text",
        ".wprm-recipe-group-name",
    ),
    (
        ".tasty-recipes",
        ".tasty-recipes-ingredients li",
        ".tasty-recipes-instructions li",
        "h4",
    ),  # Tasty Recipes
    (".mv-create-card", ".mv-create-ingredients li", ".mv-create-instructions li", "h4"),  # Mediavine Create
    (".easyrecipe", ".ERSIngredients li", ".ERSInstructions li", ".ERSSectionHead"),  # EasyRecipe
    (  # Zip Recipes and ZipList
        ".zlrecipe-container-border, .zrdn-recipe",
        ".zrdn-ingredients li, #zlrecipe-ingredients-list li",
        ".zrdn-instructions li, #zlrecipe-instructions-list li",
        "h4",
    ),
    (  # Jetpack
        ".jetpack-recipe",
        ".jetpack-recipe-ingredients li",
        ".jetpack-recipe-directions li, .jetpack-recipe-directions p",
        "h4",
    ),
    (  # Cooked
        ".cooked-recipe-info, .cooked-post",
        ".cooked-single-ingredient",
        ".cooked-single-direction",
        ".cooked-heading",
    ),
    (".h-recipe", ".p-ingredient", ".e-instructions li, .e-instructions p", "h4"),  # microformats
    (".hrecipe", ".ingredient", ".instruction, .instructions li", "h4"),  # older microformats
]
CARD_TITLES = ".wprm-recipe-name, .tasty-recipes-title, .mv-create-title, .ERSName, .p-name, .fn, h2"


def _card_rows(card, wanted, headings):
    """The rows of a recipe card, each with the group heading above it. Walks the card in reading order."""
    wanted_ids = {id(tag) for tag in card.select(wanted)}
    heading_ids = {id(tag) for tag in card.select(headings)}
    rows, section = [], ""
    for tag in card.find_all(True):
        if id(tag) in heading_ids:
            section = clean(tag.get_text(" ")).rstrip(":")
            if section.lower() in ("ingredients", "instructions", "directions", "method"):
                section = ""  # the card's own headings aren't groups
        elif id(tag) in wanted_ids:
            rows += _rows([clean(tag.get_text(" "))], section)
    return rows


def read_layouts(soup, base):
    """Reader 4. Returns None unless a known card with ingredients is on the page."""
    for box, ingredient, step, heading in LAYOUTS:
        card = soup.select_one(box)
        ingredients = _card_rows(card, ingredient, heading) if card else []
        if not ingredients:
            continue
        title, picture = card.select_one(CARD_TITLES), card.find("img")
        source = picture and (
            picture.get("data-src") or picture.get("src")
        )  # data-src: loaded when scrolled to
        return {
            "title": clean(title.get_text(" ")) if title else "",
            "images": _images(source, base) if source else [],
            "ingredients": [{**row, "text": BULLETS.sub("", row["text"])} for row in ingredients],
            "steps": [{**row, "text": strip_number(row["text"])} for row in _card_rows(card, step, heading)],
        }
    return None


# --- 5. headings and lists -----------------------------------------------------------------------

INGREDIENTS_HEADING = re.compile(
    r"^\W*(the\s+)?(ingredients?|what you.?ll need|you.?ll need|shopping list)\b.{0,30}$", re.I
)
METHOD_HEADING = re.compile(
    r"^\W*(the\s+)?(instructions?|directions?|method|preparation|steps|how to make( it)?|procedure|to make)"
    r"\b.{0,40}$",
    re.I,
)
# What usually comes after the method
END_HEADING = re.compile(
    r"^\W*(notes?|nutrition|comments?|reviews?|related|more recipes|you may also|video|equipment|storage|faqs?"
    r"|did you make|leave a|about|tips|share)\b",
    re.I,
)
HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")
NOT_CONTENT = (
    "script style noscript svg iframe form nav footer aside template button".split()
)  # parts of a page that never hold the recipe


def strip_chrome(soup):
    """Remove menus, scripts, forms and the like. Changes the page it is given, so do this last."""
    for tag in soup(NOT_CONTENT):
        tag.decompose()
    return soup


def page_text(soup):
    """The words of the main part of a page, one block on each line."""
    root = soup.find("article") or soup.find("main") or soup.body or soup
    if len(root.get_text(strip=True)) < 300:  # some themes leave <article> nearly empty
        root = soup.body or soup
    lines = (re.sub(r"\s+", " ", line).strip() for line in root.get_text("\n").splitlines())
    return "\n".join(line for line in lines if line)


def read_headings(soup, base):
    """Reader 5. Walks down the page and collects the lists after "Ingredients" and "Method"."""
    ingredients, steps, seen = [], [], set()
    collecting, section = None, ""
    for tag in (soup.body or soup).find_all([*HEADINGS, "strong", "b", "p", "li", "dt", "div", "span"]):
        if tag.name in ("div", "span"):  # only as a makeshift heading, not as a box around other things
            if tag.find(["p", "li", "h2", "h3", "h4", "div"]) or len(tag.get_text(strip=True)) > 60:
                continue
        text = clean(tag.get_text(" "))
        if not text:
            continue
        real_heading = tag.name in HEADINGS
        if real_heading or (tag.name != "li" and len(text) < 45):
            if INGREDIENTS_HEADING.match(text):
                if len(ingredients) < 2:  # a "jump to ingredients" link higher up may have come first
                    collecting, section, ingredients = "ingredients", "", []
                continue
            if METHOD_HEADING.match(text) and ingredients:
                if not steps:
                    collecting, section = "steps", ""
                continue
        if real_heading and collecting and END_HEADING.match(text):
            if collecting == "steps" and steps:
                break
            collecting = None
            continue
        if not collecting:
            continue
        bold_heading = tag.name in ("strong", "b") and text.endswith(":") and tag.parent.name != "li"
        if real_heading or (bold_heading and len(text) < 45):
            section = text.rstrip(":")
            continue
        is_step_paragraph = tag.name == "p" and collecting == "steps" and not tag.find_parent("li")
        if (tag.name != "li" and not is_step_paragraph) or text in seen or tag.find("li"):
            continue
        seen.add(text)
        if collecting == "steps":
            steps += _rows([strip_number(text)], section)
        else:
            ingredients += _rows([BULLETS.sub("", text)], section)
    if len(ingredients) >= 2:
        return {"ingredients": ingredients, "steps": steps}
    # No lists at all: perhaps one paragraph with line breaks. Read the page as plain text instead.
    found = read_text(page_text(soup))
    if len(found["ingredients"]) < 2:
        return None
    found["title"] = ""  # the first line of a page is rarely the title
    return found


def meta(soup, base):
    """What a page says about itself: title, description, picture, author, date and the site's name."""

    def content(*names):
        for name in names:
            tag = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name})
            if tag and tag.get("content"):
                return clean(tag["content"])
        return ""

    heading = soup.find("h1")
    title = clean(heading.get_text(" ")) if heading else ""
    title = title or content("og:title", "twitter:title")
    title = title or (clean(soup.title.get_text()) if soup.title else "")
    image = content("og:image", "og:image:url", "twitter:image")
    return {
        "title": re.sub(r"\s+[|–—-]\s+[^|–—-]{2,40}$", "", title),  # "Pie | Sam's Kitchen" is just "Pie"
        "description": content("og:description", "description"),
        "images": _images(image, base) if image else [],
        "site": content("og:site_name"),
        "author": _people(content("author", "article:author")),
        "published": _day(content("article:published_time", "date")),
    }


def page_facts(soup):
    """Times, servings, course and cuisine as they are written on a page: "Total Time: 45 minutes", "Serves 4".

    Only for pages without published data. A label is often in a box of its own, with its value in the next one.
    """
    card = next((found for box, *_ in LAYOUTS if (found := soup.select_one(box))), None)
    out: dict = {"keywords": []}
    for root in (card, soup.find("article") or soup.find("main") or soup.body):
        lines = [clean(line) for line in root.get_text("\n").splitlines()] if root else []
        lines = [line for line in lines if line]
        for place, line in enumerate(lines):
            if len(line) > 60:
                continue
            joined = line
            if re.fullmatch(r"[A-Za-z ]{4,20}:?", line):  # a bare label: its value comes next
                value = lines[place + 1 : place + 3]
                number_and_unit = (
                    len(value) == 2 and re.fullmatch(r"\d+", value[0]) and re.match(r"[a-z]", value[1])
                )
                joined = " ".join([line, *(value if number_and_unit else value[:1])])
            for name, pattern in TIMES:
                found = pattern.match(joined[:60])
                if found and name not in out and minutes(found[1]):
                    out[name] = minutes(found[1])
            found = MAKES.match(joined[:60])
            if found and "servings" not in out and servings(found[1])[0]:
                out["servings"], out["yield_text"] = servings(found[1])
            found = LABELLED.match(joined[:60])
            if found:
                out["keywords"] += _words(found[1])
    out["keywords"] = list(dict.fromkeys(out["keywords"]))
    return out


# --- pictures on the page ------------------------------------------------------------------------

# Parts of a page, and words in an address, that mean a picture isn't of the dish
OTHER_PARTS = re.compile(
    # Not "widget" alone: one popular page builder calls every part of a page that, photos included.
    r"(?<![a-z])(related|sidebar|comments?|author|newsletter|share|sharing|social|widget[-_]area|popular|promo|"
    r"advert\w*|ads?|menu|footer)(?![a-z])",
    re.I,
)
NOT_A_PHOTO = re.compile(  # whole words, so "silicone" isn't an icon and button mushrooms aren't a button
    r"(?<![a-z])(logo|icon|avatar|gravatar|badge|sprite|pixel|button|banner|placeholder|spinner|emoji)s?"
    r"(?![a-z]|[-_ ]?mushroom)|\.(svg|gif)$",
    re.I,
)
SIZE_IN_NAME = re.compile(r"[-_](\d{2,4})x(\d{2,4})(?=\.\w+$)")  # "tacos-300x200.jpg"


def _best_address(tag):
    """The largest version of a picture that a tag offers.

    Pages load pictures late, so "src" is often an empty stand-in and the real address is in another attribute.
    "srcset" lists several sizes: "small.jpg 300w, large.jpg 1200w".
    """
    options = []
    for name in ("srcset", "data-srcset", "data-lazy-srcset"):
        for entry in str(tag.get(name) or "").split(", "):
            address, _, size = entry.strip().partition(" ")
            number = re.match(r"[\d.]+", size)
            if address and not address.startswith("data:"):
                options.append((float(number.group()) if number else 0, address))
    if options:
        return max(options)[1]
    for name in ("data-pin-media", "data-src", "data-lazy-src", "data-original", "src"):
        address = str(tag.get(name) or "")
        if address and not address.startswith("data:"):
            return address
    return None


def page_images(soup, base):
    """Addresses of the photos in the main part of a page, in the order they appear."""
    root = soup.find("article") or soup.find("main") or soup.body or soup
    if not root.find("img"):
        root = soup.body or soup
    out = []
    for tag in root.find_all("img"):
        address = _best_address(tag)
        # The site's own name doesn't count: a photo on "pixelkitchen.com" is still a photo.
        if not address or NOT_A_PHOTO.search(re.sub(r"^(\w+:)?//[^/]*|\?.*", "", address)):
            continue
        sizes = [int(tag[name]) for name in ("width", "height") if str(tag.get(name) or "").isdigit()]
        if any(size < 150 for size in sizes):  # drawn small, so it isn't a photo of the dish
            continue
        boxes = (box for box in tag.parents if box is not root and box.name != "[document]")
        labels = " ".join(
            f"{box.name} {box.get('id') or ''} {' '.join(box.get('class') or [])}" for box in boxes
        )
        if tag.find_parent(["nav", "footer", "aside", "form"]) or OTHER_PARTS.search(labels):
            continue
        out += _images(address, base)
    return out


def distinct_images(addresses):
    """Drop repeats, and keep the largest of several sizes of the same picture. The order stays."""

    def area(address):
        size = SIZE_IN_NAME.search(urlparse(address).path)
        return int(size[1]) * int(size[2]) if size else math.inf  # without a size it is the original

    best: dict[str, str] = {}
    for address in addresses:
        try:
            path = urlparse(address).path
        except ValueError:
            continue
        name = SIZE_IN_NAME.sub("", path)
        if name not in best or area(address) > area(best[name]):
            best[name] = address  # a dict keeps the place of its first entry
    return list(best.values())


# --- plain text ----------------------------------------------------------------------------------

TIMES = [
    ("prep_min", re.compile(r"^prep(?:aration)?(?:\s*time)?\s*[:\-]?\s*(\d.*)$", re.I)),
    ("cook_min", re.compile(r"^cook(?:ing)?(?:\s*time)?\s*[:\-]?\s*(\d.*)$", re.I)),
    ("total_min", re.compile(r"^(?:total(?:\s*time)?|ready in)\s*[:\-]?\s*(\d.*)$", re.I)),
]
LABELLED = re.compile(r"^(?:course|cuisine|category|diet)\s*:?\s+(.+)$", re.I)
MAKES = re.compile(r"^(?:serves|servings|yields?|makes|serving size)\s*[:\-]?\s*(.*\d.*)$", re.I)
NOTES_HEADING = re.compile(r"^\W*(notes?|tips?)\b\s*:?$", re.I)
NUMBERED = re.compile(r"^(?:step\s*)?\d{1,2}\s*[.):]\s", re.I)


def _looks_like_ingredient(line):
    """Whether a line starts with an amount of something. "1. Mix" and "20 minutes" don't count."""
    text = normalise_fractions(line)
    amount = QTY.match(text)
    if not amount or len(line) > 110:
        return False
    after = text[amount.end() :]
    if re.match(r"[.):]\s", after) or not after.strip():
        return False
    return not re.match(r"\s*(minutes?|mins?|hours?|servings?|people)\b", after, re.I)


class _TextReader:
    """Reads a recipe from plain text, one line at a time.

    `part` is what is being read: None at the top, then "ingredients", "steps" or "notes". Headings switch
    between them. Without headings, the first line that starts with an amount begins the ingredients, and the
    first long or numbered line after that begins the method.
    """

    def __init__(self, lines):
        self.lines = lines
        self.part, self.section = None, ""
        self.title, self.intro, self.notes = "", [], []
        self.ingredients, self.steps = [], []
        self.facts = {}  # servings and times
        self.step = []  # lines of the step being read; one step can run over several lines
        self.after_blank = False
        self.has_ingredients_heading = any(INGREDIENTS_HEADING.match(line) for line in lines)
        self.has_method_heading = any(METHOD_HEADING.match(line) for line in lines)

    def read(self):
        """Read everything and return a recipe."""
        for line in self.lines:
            if line:
                self._line(line)
            elif self.part == "steps":
                self._end_step()  # a blank line ends a step
            self.after_blank = not line
        self._end_step()
        steps = self.steps
        if len(steps) == 1:
            steps = _rows(split_steps(steps[0]["text"]))
        return {
            "title": self.title,
            "description": " ".join(self.intro)[:600],
            "notes": "\n".join(self.notes),
            "ingredients": self.ingredients,
            "steps": steps,
            **self.facts,
        }

    def _end_step(self):
        self.steps += _rows([strip_number(" ".join(self.step))], self.section)
        self.step = []

    def _start(self, part):
        """Move on to another part."""
        self._end_step()
        self.part, self.section = part, ""

    def _line(self, line):
        """Decide what one line is."""
        if self._fact(line):
            return
        if INGREDIENTS_HEADING.match(line):
            self._start("ingredients")
        elif METHOD_HEADING.match(line):
            self._start("steps")
        elif NOTES_HEADING.match(line):
            self._start("notes")
        elif self.part == "notes":
            self.notes.append(line)
        elif self.part == "steps":
            self._step_line(line)
        elif self.part == "ingredients":
            self._ingredient_line(line)
        elif _looks_like_ingredient(line) and (self.title or not self.has_ingredients_heading):
            self.part = "ingredients"
            self._ingredient_line(line)
        elif not self.title:
            self.title = line[:140]
        else:
            self.intro.append(line)

    def _fact(self, line):
        """Read "Prep: 10 min" or "Serves 4". Returns whether the line was one of those."""
        if len(line) >= 60 or self.part == "notes":
            return False
        for name, pattern in TIMES:
            found = pattern.match(line)
            if found and minutes(found.group(1)) and len(line) < 40:
                self.facts[name] = minutes(found.group(1))
                return True
        found = MAKES.match(line)
        if found and self.part != "steps":  # "Makes about 12" inside a step belongs to the step
            self.facts["servings"], self.facts["yield_text"] = servings(found.group(1))
            return True
        return False

    def _ingredient_line(self, line):
        """One line of the ingredients, unless the method has started without a heading."""
        heading = is_heading(line)
        if heading is not None:
            self.section = heading
            return
        is_sentence = line[-1] in ".!" and (line[0].isupper() or line[0].isdigit())
        looks_like_step = (
            NUMBERED.match(line)
            or len(line) > 70
            or (self.after_blank and line[-1] in ".!")
            or (is_sentence and len(line) > 35 and len(self.ingredients) > 1)
        )
        if not self.has_method_heading and looks_like_step and not _looks_like_ingredient(line):
            self._start("steps")
            self.step.append(line)
            return
        self.ingredients += _rows([BULLETS.sub("", line)], self.section)

    def _step_line(self, line):
        """One line of the method, which either starts a new step or continues the last one."""
        heading = is_heading(line)
        if heading is not None and (not self.step or self.step[-1][-1] in ".!"):
            self._end_step()
            self.section = heading
            return
        has_mark = NUMBERED.match(line) or re.match(r"^[•*\-]\s", line)
        sentence_ended = self.step and self.step[-1][-1] in ".!" and re.match(r"[A-Z]", line)
        if has_mark or sentence_ended:
            self._end_step()
        self.step.append(re.sub(r"^[•*\-]\s+", "", line))


def read_text(text):
    """Read pasted text, an email, or the words found in a photo."""
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.replace("\r", "").split("\n")]
    return _TextReader(lines).read()


# --- putting it together -------------------------------------------------------------------------


def score(recipe):
    """How much of a recipe was found, to choose between two readings of the same page."""
    if not recipe:
        return 0
    ingredients, steps = len(recipe.get("ingredients") or []), len(recipe.get("steps") or [])
    return (
        min(ingredients, 8) * 2 + min(steps, 5) * 2 + bool(recipe.get("title")) + bool(recipe.get("images"))
    )


def complete(recipe):
    """Whether there is enough to stop looking: a title, ingredients and a method."""
    return bool(recipe and recipe.get("title") and recipe.get("ingredients") and recipe.get("steps"))


# How each reader is described to the person checking the recipe
NAMES = {
    "jsonld": "recipe data published by the site",
    "microdata": "recipe data published by the site",
    "scrapers": "a reader made for this site",
    "layout": "the page's recipe card",
    "headings": "the page's headings and lists",
    "ai": "AI",
    "text": "the text you pasted",
    "photo": "text in the photo",
    "app": "another app",
}


def _attempt(reader, *args):
    """Run a reader, and carry on without it if a page is so odd that it fails.

    There are endless ways for a page to be malformed. One confused reader mustn't stop the others.
    """
    try:
        return reader(*args)
    except Exception:
        log.warning("%s could not read a page", reader.__name__, exc_info=True)
        return None


def _add_groups(ingredients, card):
    """Published data has no "For the sauce" groups, but the recipe card on the page does. Copy them over."""
    if card and len(card["ingredients"]) == len(ingredients):
        for ingredient, row in zip(ingredients, card["ingredients"], strict=True):
            ingredient["section"] = ingredient["section"] or row["section"]


def read_html(html, url="", ai=None):
    """Read a recipe from a page's source.

    html: text or bytes
    url:  the page's address, to complete links and to remember where the recipe came from
    ai:   optional, a function that takes text and returns (recipe, warnings). Only used if the other readers
          don't find a whole recipe.

    Returns what finish() makes. Raises ImportProblem if there is nothing to be found.
    """
    soup = BeautifulSoup(html, "lxml")
    info = meta(soup, url)
    result: dict = {}
    methods: list[str] = []
    warnings: list[str] = []

    def fill_gaps(found, method):
        """Take over what isn't known yet. The method is only named if it gave ingredients or steps."""
        helped = False
        for name, value in (found or {}).items():
            if value and not result.get(name):
                result[name] = value
                helped = helped or name in ("ingredients", "steps")
        if helped:
            methods.append(method)

    fill_gaps(_attempt(read_jsonld, soup, url), "jsonld")
    if not complete(result):
        fill_gaps(_attempt(read_microdata, soup, url), "microdata")
    if not complete(result):
        fill_gaps(_attempt(read_scrapers, html, url or "https://example.com/"), "scrapers")
    card = _attempt(read_layouts, soup, url)
    if result.get("ingredients"):
        _add_groups(result["ingredients"], card)
    if not complete(result):
        fill_gaps(card, "layout")
    # Every photo on the page, so the person can choose. The one the site itself names comes first.
    photos = [*(result.get("images") or []), *((card or {}).get("images") or []), *info["images"]]
    photos += _attempt(page_images, soup, url) or []  # before the next line, which takes the page apart
    facts = _attempt(page_facts, soup) or {}
    body = strip_chrome(soup)
    if not complete(result):
        fill_gaps(_attempt(read_headings, body, url), "headings")
    if methods and "jsonld" not in methods and "microdata" not in methods:
        fill_gaps(facts, "")

    if ai and not complete({**result, "title": result.get("title") or info["title"]}):
        found, ai_warnings = ai(page_text(body))
        if score(found) > score(result):
            # Take ingredients and steps together, so they match each other. Keep times and pictures.
            result.update({name: found[name] for name in ("ingredients", "steps") if found.get(name)})
            fill_gaps(found, "ai")
            methods, warnings = ["ai"], ai_warnings
        elif not found:
            warnings += ai_warnings  # AI couldn't be reached: say so, and keep what the page gave

    for name in ("title", "description", "author", "published"):
        result[name] = result.get(name) or info[name]
    result["images"] = distinct_images(photos)
    if not result.get("ingredients") and not result.get("steps"):
        raise ImportProblem("There's no recipe this app can recognize on that page.", "no_recipe")
    result["source_url"] = tidy_url(url)
    result["source_name"] = info["site"] or re.sub(
        r"^www\.", "", urlparse(result["source_url"]).hostname or ""
    )
    return finish(result, methods, warnings)


# Every field a recipe has, and its value when nothing was found
EMPTY: dict = {
    "title": "",
    "description": "",
    "servings": None,
    "yield_text": "",
    "prep_min": None,
    "cook_min": None,
    "total_min": None,
    "ingredients": [],
    "steps": [],
    "images": [],
    "nutrition": {},
    "keywords": [],
    "notes": "",
    "source_url": "",
    "source_name": "",
    "author": "",
    "published": "",
    "details": {},
}


def finish(recipe, methods, warnings=()):
    """Complete a recipe with empty values for what is missing, and say what to look out for.

    methods:  names of the readers that helped (keys of NAMES)
    warnings: things to show the person who checks the recipe
    """
    warnings = list(warnings)
    if not recipe.get("ingredients"):
        warnings.append("No ingredients were found. Add them before saving.")
    if not recipe.get("steps"):
        warnings.append("No method was found. Add the steps before saving.")
    out = {name: recipe.get(name) or copy.copy(value) for name, value in EMPTY.items()}  # never share a list
    out["description"] = out["description"][:600]
    out["total_min"] = out["total_min"] or (out["prep_min"] or 0) + (out["cook_min"] or 0) or None
    out["methods"] = methods
    out["read_from"] = " and ".join(dict.fromkeys(NAMES[method] for method in methods))
    out["warnings"] = warnings
    return out
