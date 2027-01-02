"""Turns a link, a saved page or plain text into a recipe.

read_html() reads a page and read_text() reads plain text. Getting the page is up to download.py. For a page, each
reader below is tried in turn, and later ones fill gaps left by earlier ones:
  1. JSON-LD recipe data        (most recipe sites publish this for search engines)
  2. Microdata / RDFa           (older sites)
  3. recipe-scrapers            (open-source readers for hundreds of named sites)
  4. Known recipe layouts       (WP Recipe Maker, Tasty, Mediavine and others; see page.py)
  5. Headings and lists         (anything with "Ingredients" and "Method" on the page; see page.py)
  6. AI                         (only if switched on)
The page itself also gives the notes, the groups ("For the sauce"), and amounts that a site left out of its data.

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
import itertools
import html as htmllib
import json
import logging
import math
import re
from collections import Counter, deque
from datetime import date
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse

from bs4 import BeautifulSoup

from . import page, sense, workers
from .download import ImportProblem
from .ingredients import LONGEST, QTY, find_headings, is_heading, normalise_fractions
from .nutrition import numbers
from .layout import UNITS
from .page import (
    MAKES,
    TIMES,
    page_facts,
    INGREDIENTS_HEADING,
    METHOD_HEADING,
    find_notes,
    looks_right,
    method_score,
    read_layouts,
    read_lists,
    strip_chrome,
)
from .text import BULLETS, clean, minutes, rows_of, servings, split_steps, strip_number, words_of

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


def _recipe_in_code(text):
    """Recipe data that a site put in a script of its own rather than where others look for it, or None."""
    for found in re.finditer(r'"@type"\s*:\s*(?:\[\s*)?"(?:https?:\\?/\\?/schema\.org\\?/)?Recipe"', text):
        start = text.rfind("{", 0, found.start())
        try:
            return json.JSONDecoder(strict=False).raw_decode(text, start)[0] if start >= 0 else None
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


def _with_title(rows, step):
    """Put a step's title in front of its text: "Make the sauce: whisk the oil and lime juice".

    Many sites only repeat the text, or its beginning, as the title, or say "Step 1". Those are left out.
    """
    title = clean(step.get("name")).rstrip(" .:…")
    if (
        not rows
        or not title
        or len(title) > 90
        or re.search(r"(?:^|\b(?:step|stap|schritt|[ée]tape|paso|passo|steg|trin)\s*|^\W*)\d*$", title, re.I)
    ):
        return rows
    title = strip_number(title)
    plain = lambda text: re.sub(r"\W+", " ", text).strip().lower()
    text = rows[0]["text"]
    if not title or plain(title) in plain(text) or plain(text) in plain(title):
        return rows
    return [{**rows[0], "text": f"{title}: {text}"}, *rows[1:]]


def _schema_steps(value, section=""):
    """The method, which comes as text, HTML, a list, or nested HowToSection and HowToStep objects."""
    if isinstance(value, str):
        text = htmllib.unescape(value)
        if not re.search(r"<(li|p|br)\b", text, re.I):
            return rows_of([clean(part) for part in split_steps(text)], section)
        found = BeautifulSoup(text, "lxml").find_all(["li", "p"])
        texts = [clean(tag.get_text(" ")) for tag in found]
        texts = texts or [clean(part) for part in re.split(r"<br\s*/?>", text, flags=re.I)]
        return rows_of([strip_number(text) for text in texts], section)

    if isinstance(value, dict):
        kind, inner = str(value.get("@type")), value.get("itemListElement")
        if inner is None and isinstance(
            value.get("item"), (dict, list, str)
        ):  # a ListItem around the real step
            return _schema_steps(value["item"], section)
        if inner is None and isinstance(
            value.get("steps") or value.get("step"), (list, dict)
        ):  # an older name
            inner = value.get("steps") or value["step"]
        if inner is None:
            said = str(value.get("text") or value.get("description") or value.get("name") or "")
            rows = _schema_steps(said, section) if re.search(r"<(li|p)\b|&lt;(li|p)\b", said, re.I) else []
            rows = rows or rows_of([strip_number(clean(said))], section)
            return _with_title(rows, value)
        if "HowToStep" in kind:  # one step, made up of several directions
            texts = " ".join(clean(part) for part in (inner if isinstance(inner, list) else [inner]))
            return _with_title(rows_of([texts], section), value)
        return _schema_steps(inner, clean(value.get("name")) if "HowToSection" in kind else section)

    if isinstance(value, list):
        if len(value) == 1 and isinstance(value[0], str):  # the whole method as the only entry of a list
            return _schema_steps(value[0], section)
        places = [item.get("position") if isinstance(item, dict) else None for item in value]
        if (
            len(value) > 1
            and all(str(place or "").isdigit() for place in places)
            and len(set(places)) == len(value)
        ):
            value = sorted(value, key=lambda item: int(item["position"]))  # "position" says the order
        out = []
        for item in value:
            out += (
                rows_of([strip_number(clean(item))], section)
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
    if any(isinstance(line, list) for line in lines):  # a list for each part of the dish
        lines = [one for line in lines for one in (line if isinstance(line, list) else [line])]
    if len(lines) == 1 and isinstance(lines[0], str):  # all of them in one text
        parts = re.split(r"\n|<br\s*/?>|(?:^|\s)[-•·▢]\s+(?=\w|[½¼¾⅓⅔])", lines[0])
        lines = parts if len(parts) > 3 else lines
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
        "ingredients": rows_of([clean(line) for line in lines]),
        "steps": _schema_steps(data.get("recipeInstructions") or []),
        "images": _images(data["image"], base) if data.get("image") else [],
        "nutrition": {
            name: clean(v) for name, v in nutrition.items() if not name.startswith("@") and clean(v)
        },
        "keywords": [word for label in labels for word in words_of(label)]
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
    # Each of these can be a list, an object or text, depending on the site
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
        "category": words_of(data.get("recipeCategory")),
        "cuisine": words_of(data.get("recipeCuisine")),
        "keywords": words_of(data.get("keywords")),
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
    if not found:
        for tag in soup.find_all("script", src=False):
            text = tag.string or ""
            item = _recipe_in_code(text) if '"Recipe"' in text or "schema.org/Recipe" in text else None
            if item and is_recipe(item):
                found.append(item)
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
            if name in (
                "prepTime",
                "cookTime",
                "totalTime",
            ):  # an empty one counts: later ones are of other recipes
                data.setdefault(name, value)
            elif value and name in REPEATED:
                data.setdefault(name, []).extend(value if isinstance(value, list) else [value])
            elif value:
                data.setdefault(name, value)
    return from_schema(data, base)


# --- 3. recipe-scrapers --------------------------------------------------------------------------


def has_own_reader(url):
    """Which lists recipe-scrapers reads in a way of its own for this site, because what the site publishes isn't enough.

    None when it doesn't know the site.
    """
    try:
        reader = recipe_scrapers.SCRAPERS[recipe_scrapers.get_host_name(url)]
    except Exception:  # not installed, or a site it doesn't know
        return None
    own = {name for kind in reader.__mro__[:-2] if kind.__name__ != "AbstractScraper" for name in vars(kind)}
    return [
        name
        for name, words in (
            ("ingredients", {"ingredients", "ingredient_groups"}),
            ("steps", {"instructions"}),
        )
        if own & words
    ]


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
        """What a reader says about one thing. Most of them raise some error when a page doesn't have it."""
        try:
            return getattr(page, name)() or default
        except Exception:
            return default

    ingredients = []
    for group in get("ingredient_groups", []):
        section = clean(getattr(group, "purpose", ""))
        ingredients += rows_of([clean(line) for line in getattr(group, "ingredients", [])], section)
    number, yield_text = servings(get("yields", None))
    # Some sites put the course under keywords, and others the keywords under course
    labels = [get(name, []) for name in ("keywords", "category", "cuisine")]
    return {
        "title": clean(get("title", "")),
        "description": clean(get("description", "")),
        "servings": number,
        "yield_text": yield_text,
        "prep_min": minutes(get("prep_time", None)),
        "cook_min": minutes(get("cook_time", None)),
        "total_min": minutes(get("total_time", None)),
        "ingredients": ingredients or rows_of([clean(line) for line in get("ingredients", [])]),
        "steps": rows_of([clean(step) for step in get("instructions_list", [])]),
        "images": _images(get("image", []), base),
        "nutrition": {name: clean(value) for name, value in get("nutrients", {}).items()},
        "keywords": [word for label in labels for word in words_of(label)],
        "author": _people(get("author", "")),
    }


# --- what a page says about itself ----------------------------------------------------------------


def meta(soup, base):
    """What a page says about itself: title, description, picture, author, date and the site's name."""

    said: dict = {"property": {}, "name": {}}  # of each name, only the first counts
    for tag in soup.find_all("meta"):
        for mark, known in said.items():
            known.setdefault(tag.get(mark), tag.get("content"))

    def content(*names):
        """The first of these that the head of the page has."""
        for name in names:
            found = said["property"][name] if name in said["property"] else said["name"].get(name)
            if found:
                return clean(found)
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


def _title_of_address(url):
    """ "Crab cakes" for ".../recipes/crab-cakes/", when a page has no title at all."""
    last = re.sub(r"\.\w{2,5}$", "", urlparse(url).path.rstrip("/").rsplit("/", 1)[-1])
    words = re.sub(r"[-_]+", " ", last).strip()
    return words.capitalize() if len(re.findall(r"[a-z]", words)) > 3 else ""


def page_text(soup):
    """The words of the main part of a page, one block on each line."""
    root = soup.find("article") or soup.find("main") or soup.body or soup
    if len(root.get_text(strip=True)) < 300:  # some themes leave <article> nearly empty
        root = soup.body or soup
    lines = (re.sub(r"\s+", " ", line).strip() for line in root.get_text("\n").splitlines())
    return "\n".join(line for line in lines if line)


def _plain_list(soup):
    """The list on a page that looks most like ingredients, for a page that has no heading above them at all."""
    best, most = [], 0.55
    for box in soup.find_all(("ul", "ol")):
        rows = rows_of([clean(item.get_text(" ")) for item in box.find_all("li", recursive=False)])
        if len(rows) >= 4 and looks_right(rows) > most:
            best, most = rows, looks_right(rows)
    return best


def _from_text(soup):
    """The recipe of a page that has no lists at all, read as plain text. Only if it is clearly one."""
    found = read_text(page_text(soup))
    amounts = sum(looks_like_ingredient(row["text"]) for row in found["ingredients"])
    if amounts < 3 or amounts < 0.6 * len(found["ingredients"]):
        return None
    found["title"] = ""  # the first line of a page is rarely the title
    return found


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
        """How large the picture at an address is, going by its name."""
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

NOTES_HEADING = re.compile(r"^\W*(notes?|tips?)\b\s*:?$", re.I)
NUMBERED = re.compile(r"^(?:step\s*)?\d{1,2}\s*[.):]\s", re.I)


def looks_like_ingredient(line):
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
        """lines: the text, one line each"""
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
            steps = rows_of(split_steps(steps[0]["text"]))
        return {
            "title": self.title,
            "description": " ".join(self.intro)[:600],
            "notes": "\n".join(self.notes),
            "ingredients": self.ingredients,
            "steps": steps,
            **self.facts,
        }

    def _end_step(self):
        """The step that was being read is complete."""
        self.steps += rows_of([strip_number(" ".join(self.step))], self.section)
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
        elif looks_like_ingredient(line) and (self.title or not self.has_ingredients_heading):
            self.part = "ingredients"
            if self.intro and (group := is_heading(self.intro[-1])) is not None:
                self.section = group  # "For the sauce:" right above the first ingredient
                self.intro.pop()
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
        if not self.has_method_heading and looks_like_step and not looks_like_ingredient(line):
            self._start("steps")
            self.step.append(line)
            return
        self.ingredients += rows_of([BULLETS.sub("", line)], self.section)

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
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.replace("\r", "").split("\n")[:MOST_LINES]]
    lines = [line[: LONGEST_ROWS["steps"]] for line in lines]
    return _within_reason(_TextReader(_amounts_with_names(lines)).read())


# "2 cups", "1/2", "1 csipet": a number and at most one word
ONLY_AMOUNT = re.compile(
    rf"^(?:[•*-]\s*)?[\d½¼¾⅓⅔⅛][\d½¼¾⅓⅔⅛\s/.,–-]*(?:{UNITS}|[^\W\d_]{{1,10}})?\.?$", re.I
)


def _amounts_with_names(lines):
    """Lines of a table that was copied cell by cell: "2 cups" and then "flour" become one line. So do "3" and the third step."""
    full = [(place, line) for place, line in enumerate(lines) if line]
    amounts = [n for n, (_, line) in enumerate(full[:-1]) if ONLY_AMOUNT.match(line)]
    pairs = [
        (full[n][0], full[n + 1][0]) for n in amounts if not re.match(r"[•*-]?\s*[\d½¼¾⅓⅔⅛]", full[n + 1][1])
    ]
    if len(pairs) < 3 or len(pairs) < 0.6 * len(amounts) or len(pairs) < 0.12 * len(full):
        return lines
    out = list(lines)
    for amount, name in pairs:
        dot = "." if re.fullmatch(r"\d{1,2}", lines[amount]) and len(lines[name]) > 45 else ""
        out[amount] = f"{lines[amount]}{dot} {lines[name]}"
        for place in range(amount + 1, name + 1):
            out[place] = None
    return [line for line in out if line is not None]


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
    "file": "the file",
    "app": "another app",
}


# The most of each that is taken from a page: many times what real recipes have, and little enough to work with quickly
MOST_ROWS = {"ingredients": 300, "steps": 200, "keywords": 100, "images": 200}
LONGEST_ROWS = {"ingredients": LONGEST, "steps": 5000, "keywords": 100, "images": 2000}
MOST_LINES = 5000  # of a text that is pasted or sent
LONGEST_TEXTS = {"title": 300, "description": 3000, "yield_text": 300, "author": 200, "notes": 10_000}


def _within_reason(found):
    """What a reader found, without the millions of lines or letters that a hostile page could hold."""
    if not isinstance(found, dict):
        return found
    for name, most in MOST_ROWS.items():
        longest, rows = LONGEST_ROWS[name], found.get(name)
        if isinstance(rows, list):
            found[name] = [
                (
                    {**row, "text": row["text"][:longest], "section": (row.get("section") or "")[:200]}
                    if isinstance(row, dict) and "text" in row
                    else row[:longest] if isinstance(row, str) else row
                )
                for row in rows[:most]
            ]
    for name, longest in LONGEST_TEXTS.items():
        if isinstance(found.get(name), str):
            found[name] = found[name][:longest]
    return found


def _attempt(reader, *args):
    """Run a reader, and carry on without it if a page is so odd that it fails.

    There are endless ways for a page to be malformed. One confused reader mustn't stop the others.
    """
    try:
        return _within_reason(reader(*args))
    except Exception:
        log.warning("%s could not read a page", reader.__name__, exc_info=True)
        return None


def words_in(rows):
    """How often each word is in some rows, for comparing two versions of a list."""
    return Counter(re.findall(r"\w+", " ".join(row["text"] for row in rows).lower()))


ONLY_A_NUMBER = re.compile(
    r"^\W*(?:step|stap|schritt|[ée]tape|paso|passo|steg|trin)?\s*\d*\W*$", re.I
)  # "Step 2"


def _improve(result, name, found, trusted, own=False):
    """Take a list from the page instead of the published one, if it says the same and more.

    trusted: whether it comes from a recipe card that is known to hold just the recipe. Otherwise it is only taken for
    amounts that the published list lacks, or for a published list that is hardly there.
    own: whether a reader made for this very site found it. That exists because what the site publishes is no good, so it
    also counts when it says something else: a few sites publish their introduction as the method.
    """
    rows, published = (found or {}).get(name), result.get(name)
    if not rows or not published:
        return
    if (
        name == "ingredients"
        and _converted(published)
        and len(rows) == len(published)
        and looks_right(rows) > 0.6
    ):
        result[name] = rows  # "18.20 gm olive oil" where the page says "1 tbsp olive oil"
        return
    on_page, in_data = words_in(rows), words_in(published)
    if name == "ingredients" and trusted and len(rows) == len(published):
        for place, row in enumerate(rows):  # a line can be cut short in the data
            here, there = words_in([published[place]]), words_in([row])
            if here.total() > 1 and here <= there and here.total() + 1 < there.total() < here.total() + 40:
                published[place]["text"] = row["text"]
        in_data = words_in(published)
    if sum((on_page & in_data).values()) < 0.8 * in_data.total():
        # Even such a reader can break when a site changes, and then gives single letters or words stuck together
        no_worse = name != "ingredients" or looks_right(rows) > looks_right(published) - 0.1
        if own and on_page.total() > 12 and no_worse and len(on_page) > on_page.total() / 8:
            result[name] = rows
        return  # otherwise it is another recipe, or another way of putting it
    if own and on_page.total() > 1.05 * in_data.total():
        result[name] = rows
        return
    fuller = on_page.total() > 1.15 * in_data.total() + 3
    # The published list is one block of text, or a few of them, and the page has it line by line
    better_split = len(rows) >= 1.5 * len(published) + 1 and on_page.total() < 1.3 * in_data.total() + 3
    if name == "ingredients" and not trusted:
        amounts = lambda lines: sum(bool(re.search(r"[\d½¼¾⅓⅔⅛]", row["text"])) for row in lines) / len(lines)
        lacks_amounts = (
            amounts(published) < 0.35 and 0.6 * len(published) <= len(rows) <= 1.5 * len(published) + 1
        )
        in_blocks = len(published) < 3 or in_data.total() > 25 * len(published)
        fuller = fuller and amounts(rows) > 0.4 and (lacks_amounts or len(published) < 3)
        better_split = better_split and in_blocks
    elif not trusted:  # only if what was published can't be the whole method
        only_titles = in_data.total() < 7 * len(published) and (len(published) > 1 or in_data.total() < 25)
        much_more = on_page.total() > 3 * in_data.total() and method_score(rows, ()) >= 1 and len(rows) > 2
        fuller = much_more and only_titles
        better_split = better_split and len(published) == 1
    if fuller or better_split:
        result[name] = rows


def _add_facts(result, found):
    """Take servings, times and nutrition from recipe-scrapers where the published data lacks them."""
    if not result.get("servings"):
        result["servings"], result["yield_text"] = found["servings"], found["yield_text"]
    if not any(result.get(name) for name in ("prep_min", "cook_min", "total_min")):
        result.update({name: found[name] for name in ("prep_min", "cook_min", "total_min")})
    if len(numbers(found["nutrition"])) > len(numbers(result.get("nutrition") or {})):
        result["nutrition"] = found["nutrition"]


UNITS_IN_NAME = re.compile(
    r"[\W\d_]+|\b(?:g|kg|ml|l|oz|lbs?|cups?|tbsp|tsp|grams?|ounces?|pounds?|tablespoons?|teaspoons?)\b"
)


def _converted(rows):
    """Whether amounts were turned into other units by a machine, such as "18.20 gm" or "15.873 oz"."""
    return sum(bool(re.match(r"\d+\.\d{2,} ?(?:gm?|ml|oz|lbs?|kg)\b", row["text"])) for row in rows) >= 2


def _tidy_amount(text):
    """ "1/2 gallon(s)", "3 egg(s)" and "0 as required salt", as a person would write them."""
    text = re.sub(
        r"^(?:0|Info)\s+(?=[A-Za-z\d⅓⅔¼½¾])", "", text
    )  # "Info" is the label of a button next to it
    text = re.sub(r"\(\(([^()]*)\)\)", r"(\1)", text)  # "((optional))", from sites that add a pair themselves
    one = re.match(r"(?:1|[\d/]*/\d+|[½¼¾⅓⅔⅛])\s*(?![\d/½¼¾⅓⅔⅛])", text)
    return re.sub(r"(?<=[a-z])\(s\)", "" if one else "s", text)


def _once(rows):
    """Some sites publish a list twice, in US and in metric amounts, or for two sizes. Keeps the first."""
    half = len(rows) // 2
    names = [UNITS_IN_NAME.sub(" ", row["text"].lower()).split() for row in rows]
    twice = half > 2 and len(rows) % 2 == 0 and names[:half] == names[half:]
    return rows[:half] if twice else rows


def _apart(rows):
    """Steps that a site glued together, "Set aside.2. Melt the butter.3. Stir", as steps of their own."""
    out = []
    for row in rows:
        places = list(re.finditer(r"(?<=[.!?)])(\d{1,2})[.)]\s+(?=[A-Z])", row["text"]))
        numbers = [int(place[1]) for place in places]
        if not numbers or numbers != list(range(numbers[0], numbers[0] + len(numbers))):
            out.append(row)
            continue
        cuts = [0, *(place.start() for place in places), len(row["text"])]
        out += [
            {**row, "text": strip_number(row["text"][start:end].strip())}
            for start, end in zip(cuts, cuts[1:], strict=False)
        ]
    return out


def _tidy_steps(rows):
    """Leave out a group that every step is in, such as "Directions", and numbers that stand in front of each step.

    Only for steps: a list of ingredients may well begin with "1 egg" and "2 cups milk".
    """
    if len({row["section"] for row in rows}) == 1:
        rows = [{**row, "section": ""} for row in rows]
    if len(rows) > 1 and all(re.match(rf"{place}\s*[.):]", row["text"]) for place, row in enumerate(rows, 1)):
        rows = [{**row, "text": strip_number(row["text"])} for row in rows]
    rows = _join_titles(_apart(rows))
    if len(rows) > 1 and all(re.match(rf"{place}\s+\S", row["text"]) for place, row in enumerate(rows, 1)):
        rows = [{**row, "text": row["text"].split(None, 1)[1].lstrip("-–. ")} for row in rows]
    return _tidy_sections(rows)


def _join_titles(rows):
    """Put "Mix" and "Roast the cauliflower" in front of the step they announce, when a site gives them as steps.

    Only when it does so all the time, because "Serve warm" can be a step.
    """
    size = lambda row: len(row["text"].split())
    is_title = lambda row: size(row) <= 7 and not re.search(r"[.!?:;,)\d]$", row["text"])
    titles = {
        place
        for place, (row, after) in enumerate(itertools.pairwise(rows))
        if is_title(row)
        and not is_title(after)
        and size(after) > size(row)
        and row["section"] == after["section"]
    }
    if len(titles) < 3 or len(titles) < 0.3 * len(rows) or 0 not in titles:
        return rows
    out = []
    for place, row in enumerate(rows):
        if place - 1 in titles:
            row = {**row, "text": f"{rows[place - 1]['text']}: {row['text']}"}
        if place not in titles:
            out.append(row)
    return out


def _tidy_sections(rows):
    """Leave out headings that say nothing: "Ingredients" above the ingredients, or a whole sentence."""
    empty = (
        lambda name: len(name) > 80 or INGREDIENTS_HEADING.match(name) and not re.search(r" for ", name, re.I)
    )
    return [{**row, "section": "" if empty(row["section"]) else row["section"]} for row in rows]


def _add_groups(ingredients, card):
    """Published data has no "For the sauce" groups, but the recipe card on the page does. Copy them over."""
    if card and len(card) == len(ingredients):
        for ingredient, row in zip(ingredients, card, strict=True):
            ingredient["section"] = ingredient["section"] or row["section"]


def without_menus(soup):
    """A page without its menus, scripts and forms, for what reads it outside of read_html(). It gets its own time for it."""
    page.start_clock()
    return _attempt(strip_chrome, soup) or soup


def read_html(html, url="", ai=None):
    """Read a recipe from a page's source.

    html: text or bytes
    url:  the page's address, to complete links and to remember where the recipe came from
    ai:   optional, a function that takes text and returns (recipe, warnings). Only used if the other readers
          don't find a whole recipe.

    Returns what finish() makes. Raises ImportProblem if there is nothing to be found.
    """
    if ai:  # waiting for an answer isn't computing
        return _read_html(html, url, ai)
    with workers.computing():
        return _read_html(html, url)


def _read_html(html, url="", ai=None):
    """The work of read_html()."""
    page.start_clock()
    html = page.shorten(html)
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
    if result.get("steps"):
        result["steps"] = [row for row in result["steps"] if not ONLY_A_NUMBER.match(row["text"])] or result[
            "steps"
        ]
    known = has_own_reader(url)
    found = _attempt(read_scrapers, html, url) if known is not None else None
    if found:
        for name in known:
            _improve(result, name, found, trusted=True, own=True)
        _add_facts(result, found)
    card = _attempt(read_layouts, soup, url)
    for name in ("ingredients", "steps"):
        if not (found and name in known and found[name]):
            _improve(result, name, card, trusted=True)
        if card and result.get(name) and card[name]:
            _add_groups(result[name], card[name])
    if not complete(result):
        fill_gaps(card, "layout")
    # Every photo on the page, so the person can choose. The one the site itself names comes first.
    photos = [*(result.get("images") or []), *((card or {}).get("images") or []), *info["images"]]
    photos += _attempt(page_images, soup, url) or []  # before the next line, which takes the page apart
    facts = _attempt(page_facts, soup) or {}
    body = _attempt(strip_chrome, soup) or soup  # as it is, if that takes too long
    lists = _attempt(read_lists, body, url)
    for name in ("ingredients", "steps"):
        if not (card and card[name]) or not re.search(r"\d", str(card[name])):  # a card knows better
            _improve(result, name, lists, trusted=False)
        if lists and result.get(name) and lists[name]:
            _add_groups(result[name], lists[name])
    if not complete(result):
        fill_gaps(lists, "headings")
    if not result.get("ingredients"):
        fill_gaps(_attempt(_from_text, body), "headings")
    if len(result.get("ingredients") or []) < 3:
        rows = _attempt(_plain_list, body) or []
        if len(rows) > len(result.get("ingredients") or []):
            result["ingredients"] = rows
    if result.get("ingredients"):
        rows = [{**row, "text": _tidy_amount(row["text"])} for row in result["ingredients"]]
        result["ingredients"] = _tidy_sections(_once(rows))
    if result.get("steps"):
        result["steps"] = _tidy_steps(result["steps"])
    if not result.get("notes"):
        known = [row["text"] for name in ("ingredients", "steps") for row in result.get(name) or []]
        result["notes"] = _attempt(find_notes, body, known) or ""
    for name in ("prep_min", "cook_min", "total_min"):
        # "PT30H" or "PT30S" where the page says 30 minutes: the site mixed up the letters in its data
        said, shown = result.get(name), facts.get(name)
        parts = (result.get("prep_min") or 0) + (result.get("cook_min") or 0)
        if name == "total_min" and not said and shown and shown < parts:
            continue  # a "total" that leaves out one of the parts
        if shown and (said in (shown * 60, shown * 1440) or (not said or said < 5) and shown > 5):
            result[name] = shown
    if (result.get("total_min") or 0) < max(result.get("prep_min") or 0, result.get("cook_min") or 0):
        result["total_min"] = None  # worked out from the others below
    published = "jsonld" in methods or "microdata" in methods
    if methods and not published:
        fill_gaps(facts, "")
    elif methods and not result.get("servings"):  # some sites forget these in what they publish
        fill_gaps({name: facts.get(name) for name in ("servings", "yield_text")}, "")
    if published and not any(result.get(name) for name in ("prep_min", "cook_min", "total_min")):
        fill_gaps({name: facts.get(name) for name in ("prep_min", "cook_min", "total_min")}, "")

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
    result["title"] = result["title"] or _title_of_address(url)
    result["images"] = distinct_images(photos)
    if not result.get("ingredients") and not result.get("steps"):
        raise ImportProblem("There's no recipe this app can recognize on that page.", "no_recipe")
    result["source_url"] = tidy_url(url)
    result["source_name"] = info["site"] or re.sub(
        r"^www\.", "", urlparse(result["source_url"]).hostname or ""
    )
    return finish(sense.make_sense(result), methods, warnings)


# Goes up when a new version finds things on a page that earlier ones missed. Recipes that still lack their servings or time
# then count as never read, so that Settings, Tools offers to open their pages once more (see db.upgrade).
READER = 2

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


def _tidy_title(title, site):
    """The name of the dish alone: without " | Site name", "(4.8/5)" or "- Recipe" behind it."""
    title = re.sub(r"\s*[-–|]?\s*\(\d(?:[.,]\d)?\s*/\s*(?:5|10)\)\s*$", "", title)
    plain = lambda text: re.sub(r"[\W_]+", "", text.lower())
    if len(plain(site)) > 2:
        places = [m for m in re.finditer(r"\s+[|–—-]\s+", title) if m.start() > 2]
        for m in places:  # "Pancakes - Sam Cook | EAT WELL" on the site "Sam Cook | EAT WELL"
            behind = plain(title[m.end() :])
            if len(behind) > 2 and (behind in plain(site) or plain(site) in behind):
                title = title[: m.start()]
                break
    shorter = re.sub(
        r"\s+[|–—-]\s+(?:recipes?|recept|rezept|recette|receta|ricetta|receita)$", "", title, flags=re.I
    )
    return shorter if len(shorter) > 3 else title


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
    recipe["title"] = _tidy_title(recipe.get("title") or "", recipe.get("source_name") or "")
    out = {name: recipe.get(name) or copy.copy(value) for name, value in EMPTY.items()}  # never share a list
    if "app" not in methods:
        out["ingredients"] = find_headings(out["ingredients"], out["steps"])
    out["description"] = out["description"][:600]
    out["total_min"] = out["total_min"] or (out["prep_min"] or 0) + (out["cook_min"] or 0) or None
    out["methods"] = methods
    out["read_from"] = " and ".join(dict.fromkeys(NAMES[method] for method in methods))
    out["warnings"] = warnings
    return out
