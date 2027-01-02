"""Reads a recipe from the visible part of a page: the ingredients, the method and the notes, as people see them.

Most sites also publish their recipe as data (see importer.py). That is easier to read, but often says less than the
page: it never has the notes, seldom the groups ("For the sauce"), and on some sites not even the amounts. So the page is
read as well, in three ways:

    read_layouts   the recipe cards that most blogs use, which always have the same class names
    read_lists     anything else: parts named "ingredients" in the page's code, or the lists below a heading such as
                   "Ingredients", "Zutaten" or "Ingrédients"
    find_notes     the notes, wherever they are

Nothing here guesses. What doesn't look like a recipe is left out.
"""

import re
import threading
import time
from itertools import islice

from bs4 import Tag

from .ingredients import QTY, normalise_fractions
from .text import BULLETS, clean, minutes, rows_of, servings, strip_number, words_of

HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")
# Parts of a page that never hold the recipe
NOT_CONTENT = "script style noscript svg iframe form nav footer aside template button".split()

# --- words for headings, in many languages -------------------------------------------------------

_INGREDIENTS = (
    r"ingredients?|(?:what|things) you.?ll need|you.?ll need|(?:what|things) you need|shopping list|ingr[ée]dients?|ingredientes?|ingredienti|"
    r"ingredi[ëe]nten|(?:die )?zutaten|ingrediens(?:er|erne)?|det skal du bruge|sk[łl]adniki|ainekset|ainesosat|"
    r"raaka-aineet|suroviny|ingredience|ingrediencie|hozz[áa]val[óo]k|malzemeler|ingrediente|ингредиенты|продукты|"
    r"інгредієнти|съставки|[υύ]λικ[άα]|συστατικ[άα]|sastojci|benodigdheden|材料|食材|用料|재료|מצרכים|المقادير|مكونات"
)
_METHOD = (
    r"step[- ]by[- ]step.{0,20}|(?:cooking |baking |recipe )?(?:instructions?|directions?|method|preparation|steps|procedure)|how to (?:make|cook|prepare)|"
    r"to make|what to do|let.?s (?:cook|make it|get started)|pr[ée]paration|[ée]tapes(?: de (?:la )?pr[ée]paration)?|r[ée]alisation|instructions|"
    r"preparaci[óo]n|elaboraci[óo]n|instrucciones|pasos|c[óo]mo (?:hacer|preparar)|modo de (?:prepar\w+|fazer)|"
    r"preparo|prepara[çc][ãa]o|preparazione|procedimento|(?:de )?bereiding(?:swijze)?|instructies|zo maak je|aan de slag|werkwijze|"
    r"(?:die )?zubereitung|anleitung|so (?:wird|geht|macht)|s[åa] g[öo]r du|g[öo]r s[åa] h[äa]r|tillagning|instruktioner|"
    r"fremgangsm[åa]de|framgangsm[åa]te|s[åa]dan g[øo]r du|slik gj[øo]r du|valmistus(?:ohje)?|ohje|przygotowanie|"
    r"spos[óo]b (?:przygotowania|wykonania)|wykonanie|postup|p[řr][íi]prava|elk[ée]sz[íi]t[ée]se?|haz[ıi]rlan[ıi][şs][ıi]|"
    r"yap[ıi]l[ıi][şs][ıi]|mod de preparare|приготовление|способ приготовления|как приготовить|рецепт приготовления|"
    r"приготування|начин на приготвяне|εκτ[έε]λεση|priprema|作り方|做法|步骤|步驟|만드는 ?법|조리 ?순서|אופן ההכנה|طريقة"
)
_NOTES = (
    r"(?:recipe |cook.?s |chef.?s |baker.?s |kitchen |my |author.?s |additional |extra |important |helpful |expert |pro |top |"
    r"cooking |baking )*(?:notes?|tips?)(?: (?:and|&|\+) (?:notes?|tips?|tricks?|substitutions?|variations?))?"
    r"(?: (?:from|for|on|about) .{2,30})?|"
    r"cook.?s note|footnotes?|(?:unser(?:e)? )?tipps?|hinweise?|notizen|anmerkung(?:en)?|notas?(?: de la receta)?|consejos|trucos|"
    r"(?:les )?conseils?|(?:trucs et )?astuces?|remarques?|note|consigli|(?:handige )?tips?(?: (?:&|en) trucs)?|dicas?|"
    r"wskaz[óo]wki|uwagi|vinkit?|tippek|noter|poznámky|примечани[ея]|советы?"
)
INGREDIENTS_HEADING = re.compile(rf"^\W*(?:the\s+)?(?:{_INGREDIENTS})(?!\w).{{0,30}}$", re.I)
METHOD_HEADING = re.compile(rf"^\W*(?:the\s+)?(?:{_METHOD})(?!\w).{{0,40}}$", re.I)
NOTES_TITLE = re.compile(rf"^\W*(?:{_NOTES})\W*$", re.I)
# What usually comes after the method
END_HEADING = re.compile(
    rf"^\W*(?:(?:{_NOTES})(?!\w)|nutrition|comments?|reviews?|related|more recipes|you (?:may|might)|video|watch|equipment|"
    r"storage|storing|how to store|faqs?|frequently|did you (?:make|try)|leave a|about|share|tags?|filed under|"
    r"subscribe|print|pin (?:it|this)|newsletter|advert|other recipes|similar|what to serve|substitut|variation|join the|"
    r"n[äa]hrwerte?|commentaires?|kommentare?|reacties|voedingswaarden?|valori|nutri|serving suggestion|get inspired)",
    re.I,
)
GROUP_HEADING = re.compile(
    r"^\W*(?:for (?:the|an?)\b|to (?:make|assemble|serve|finish|garnish)\b|part \d|f[üu]r (?:den|die|das)\b|pour (?:la|le|les|l.)|"
    r"(?:cooking|preparation|preparing|assembly|assembling|serving|finishing|baking|prep)\W*$|"
    r"para (?:el|la|los|las|o|a)\b|per (?:il|la|lo|i|le)\b|voor (?:de|het)\b|til\b)|:\s*$",
    re.I,
)

# --- words in the code of a page -----------------------------------------------------------------
#
# Class names are nearly always English, whatever language the page is in: <ul class="recipe-ingredients">

INGREDIENT_MARK = re.compile(r"ingr[ei]{1,2}d[ei]|zutat|skladnik|hozzavalo|malzeme(?!nt)", re.I)
METHOD_MARK = re.compile(
    r"instruction|(?<!flex-)(?<!flex_)direction(?!al)|preparation|preparo|preparacion|zubereitung|bereiding|(?:recipe|cooking|prep)[\w-]*steps?|"
    r"steps?[-_]*(?:list|item|text|description|body|content|wrapper)|(?<![a-z])(?:method|steps?)(?![a-z])|elaboracion|procedure|"
    r"recipeMethod|recipe[-_]*method|method[-_]*(?:list|step|item|text)|fremgang",
    re.I,
)
NOTES_MARK = re.compile(
    r"(?<!ingredient)(?<!ingredient[-_])(?<!equipment[-_])(?:recipe|chef.?s?|cook.?s?|card|create)[-_]*(?:foot)?(?:notes?|tips?)(?![a-z])",
    re.I,
)
NOT_NOTES = re.compile(
    r"ingredient|equipment|private|personal|comment|tooltip|nav|print|user|header|title|icon", re.I
)
# Never part of a list, whatever box it is in
CONTROLS = re.compile(
    r"^\W*(?:(?:us|metric|imperial|cups?|units?|scale|print|save|pin|share|email|copy|facebook|twitter|pinterest|instagram|"
    r"whatsapp|show|hide|deselect all|select all|add (?:all )?to .{0,30}|add ingredients.{0,20}|shop.{0,30}|buy.{0,20}|"
    r"jump to.{0,20}|cook mode.{0,60}|prevent your screen.{0,40}|(?:\d+(?:/\d+)?|½)\s*x(?:\s+\d+\s*x)*|on off|on|off|"
    r"gluten free|low fodmap|dairy free|get ingredients.*|powered by.{0,20}|learn more|read more|see more|click here.{0,30}|"
    r"ingredients?|instructions?|directions?|method|preparation|step \d+(?: of \d+)?|notes?|advertisement|continued)\W*)$",
    re.I,
)
FACT = re.compile(  # but not "Cooked rice", or the step "Cook the onions."
    r"^\W*(?:(?:serves|servings?|yields?|makes)\b[\s:]*\d|(?:prep|cook|total|active|ready|bak)\w*\s+(?:time|in)\b|"
    r"(?:prep|cook|total|active)\w*\s*[:-]\s*\d|(?:difficulty|calories|serving size)\b|(?:serves|servings?|yields?|makes)\W*$|"
    r"\d+\s*(?:servings?|personen|personas|porties|portionen|porciones|people|calories|kcal|mins?|minut\w*|hours?|hrs?)\b).{0,30}$",
    re.I,
)


def _marks(tag):
    """The names a page's code gives to a tag: its classes, id and the like."""
    found = [
        *(tag.get("class") or []),
        tag.get("id"),
        tag.get("itemprop"),
        tag.get("data-testid"),
        tag.get("data-test"),
    ]
    return " ".join(str(one) for one in found if one)


MOST_TAGS = 15_000  # of one page. The largest of over a thousand real ones has 7,300


def shorten(html):
    """Cut off the end of a page, text or bytes, that is made of far more parts than any real one.

    What is done for a page takes longer the more parts it has, and for some of it much longer. Without this, a page that
    somebody made for it could keep the server busy for hours.
    """
    parts = re.finditer(rb"<[a-zA-Z]" if isinstance(html, bytes) else r"<[a-zA-Z]", html)
    end = next(islice(parts, MOST_TAGS, None), None)
    return html[: end.start()] if end else html


SECONDS = 15  # of computing for one page. Real ones take a tenth of a second, and a small computer is ten times slower
_clock = threading.local()


class TakesTooLong(Exception):
    """A page is built in such a way that reading it would take minutes."""


def start_clock():
    """Begin with a page. From now on this thread has SECONDS for it, not counting the time that others keep it waiting."""
    _clock.end = time.thread_time() + SECONDS


def look_at_clock():
    """Stop with TakesTooLong when the time is up. Called from everything here that is done over and over."""
    if time.thread_time() > getattr(_clock, "end", float("inf")):
        raise TakesTooLong("This page takes too long to read.")


def _has_over(tag, number):
    """Whether there are more than so many tags inside this one. Stops counting there, as a page is full of large boxes."""
    inside = (True for part in tag.descendants if isinstance(part, Tag))
    return next(islice(inside, number, None), False)


def tags_named(soup, names=()):
    """Every tag with one of these names, or every tag, in the order of the page. Several times as fast as find_all()."""
    names = frozenset(names)
    return [part for part in soup.descendants if isinstance(part, Tag) and (not names or part.name in names)]


def _names_of(selector):
    """The classes and ids in a selector, each with its dot or hash: ".recipe, #recipe" has two."""
    return {name.lower() for name in re.findall(r"[.#][\w-]+", selector)}


def names_in(soup):
    """Which classes and ids of the recipe cards below are somewhere in a page. Kept with the page, as it is needed again."""
    kept = vars(soup)
    if "card_names" not in kept:
        known = _names_of(" ".join([*(box for box, *_ in LAYOUTS), CARD_NOTES, OLDER_NOTES]))
        found = kept["card_names"] = set()  # only the known ones, because a page can hold millions of others
        for tag in tags_named(soup):
            found |= known.intersection(f".{name}".lower() for name in tag.get("class") or ())
            found |= known & {f"#{tag.get('id')}".lower()}
    return kept["card_names"]


def may_have(soup, selector):
    """Whether anything in the page can fit one of the selectors of the recipe cards, going by the names in it.

    Looking in a set takes no time. Trying a selector on each of the thousands of tags of a page does, and most pages have
    only one of the many kinds of recipe card.
    """
    return any(_names_of(one) <= names_in(soup) for one in selector.split(","))


def strip_chrome(soup):
    """Remove menus, scripts, forms and the like. Changes the page it is given."""
    for tag in soup(NOT_CONTENT):
        # Some pages wrap everything in a form, or print the steps on buttons.
        if tag.name in ("form", "button", "aside") and len(tag.get_text(strip=True)) > 400:
            continue
        tag.decompose()
    for tag in soup("select"):  # a choice of units in the middle of an ingredient: keep what is chosen
        chosen = tag.find("option", selected=True) or tag.find("option")
        tag.replace_with(chosen.get_text() if chosen and len(tag("option")) < 8 else "")
    _wrap_loose_text(soup)
    return soup


def _wrap_loose_text(soup):
    """Put text that stands between lists, without a paragraph of its own, into one."""
    for box in tags_named(soup, ("div", "td", "section", "article", "blockquote")):
        look_at_clock()
        if not box.find(["ul", "ol", "p", "div", "table", *HEADINGS], recursive=False):
            continue
        run: list = []
        for child in [*box.children, None]:
            inline = child is not None and (
                isinstance(child, str)
                or (child.name in INLINE and not child.find(["p", "div", "li", *HEADINGS]))
            )
            if inline:
                run.append(child)
                continue
            if sum(len(part if isinstance(part, str) else part.get_text()) for part in run) > 25:
                paragraph = soup.new_tag("p")
                run[0].insert_before(paragraph)
                for part in run:
                    paragraph.append(part.extract())
            run = []


INLINE = ("span", "strong", "b", "em", "i", "u", "a", "br", "font", "small", "sup", "sub", "mark")


# --- rows ----------------------------------------------------------------------------------------

BLOCKS = (
    "li",
    "tr",
    "p",
    "dt",
    "dd",
    "div",
    "section",
    "article",
    "ul",
    "ol",
    "table",
    "dl",
    "label",
    *HEADINGS,
)


def _said(tag):
    """The words of a tag on one line."""
    look_at_clock()
    return clean(re.sub(r"\(\s+", "(", tag.get_text(" ")))


def _by_breaks(tag):
    """The lines of a paragraph with line breaks in it."""
    if not tag.find("br"):
        return [_said(tag)]
    parts = re.split(r"<br\s*/?>", tag.decode_contents(), flags=re.I)
    return [line for line in (clean(re.sub(r"</?p[^>]*>", " ", part)) for part in parts) if line]


def _rows_in(box, method=False):
    """What is in a part of a page, one row each, in reading order, as (tag, text, whether it is a heading)."""
    out, taken = [], set()
    for tag in [box, *box.find_all(BLOCKS)]:
        look_at_clock()
        if id(tag) in taken or any(id(parent) in taken for parent in tag.parents):
            continue
        if tag.name in HEADINGS:
            out.append((tag, _said(tag), True))
        elif tag.name in ("li", "tr"):
            if tag.find(["li", "tr"]) or (method and len(tag.find_all("p")) > 1 and len(_said(tag)) > 600):
                continue  # a list in a list: its parts come by themselves
            out.append((tag, _said(tag), False))
        elif tag.name in ("p", "dt", "dd", "label") or not tag.find(BLOCKS):
            if tag.find(["li", "tr"]):
                continue
            lines = _by_breaks(tag)
            bold = tag.find(["strong", "b"])
            heading = bool(bold) and _said(bold) == _said(tag) and len(_said(tag)) < 60
            out += [(tag, line, heading) for line in lines]
        else:
            continue
        taken.add(id(tag))
    return [(tag, text, heading) for tag, text, heading in out if text]


def _join_amounts(texts):
    """Put amounts and names together when a page has them in separate boxes: "275 g", "fennel"."""
    bare = [bool(re.fullmatch(r"[\d\s.,/½¼¾⅓⅔⅛–-]+\s*[^\W\d]{0,12}\.?", text)) for text in texts]
    if len(texts) < 4 or not len(texts) * 0.3 <= sum(bare) <= len(texts) * 0.6:
        return texts
    if bare[-1] and not bare[0]:  # the amount comes after the name
        return _join_amounts(texts[::-1])[::-1]
    out: list[str] = []
    waiting = ""
    for text, is_bare in zip(texts, bare, strict=True):
        if is_bare:
            if waiting:
                out.append(waiting)
            waiting = text
        else:
            out.append(f"{waiting} {text}".strip())
            waiting = ""
    return out


def _ingredients(rows):
    """Ingredient rows from what _rows_in() found, with the headings as groups."""
    texts = [text for _, text, heading in rows if not heading]
    joined = _join_amounts(texts)
    if len(joined) < len(texts):  # headings no longer have a place, which is rare
        rows = [(None, text, False) for text in joined]
    out, section = [], ""
    for _, text, heading in rows:
        text = BULLETS.sub("", text).strip()
        if not text or CONTROLS.match(text):
            continue
        number = QTY.match(normalise_fractions(text))
        if heading or (text.endswith(":") and len(text) < 60 and not number):
            if not INGREDIENTS_HEADING.match(text) and not FACT.match(text) and len(text) < 80:
                section = text.rstrip(": ")
            continue
        if FACT.match(text) or len(text) > 250:
            continue
        out += rows_of([text], section)
    return out


def _steps(rows):
    """Steps from what _rows_in() found."""
    out, section, over = [], "", False
    for _, text, heading in rows:
        if CONTROLS.match(text) or re.fullmatch(r"\W*(?:step\s*)?\d*\W*", text, re.I):
            continue
        if heading and END_HEADING.match(text):
            over = True
        elif heading and (METHOD_HEADING.match(text) or not out):
            over = False
        if over:
            continue
        if heading or (text.endswith(":") and len(text) < 60):
            section = "" if METHOD_HEADING.match(text) else strip_number(text.rstrip(": "))
            continue
        if FACT.match(text) and len(text) < 30:
            continue
        text = strip_number(re.sub(r"^step \d+\W+(?=\w)", "", BULLETS.sub("", text), flags=re.I))
        if re.search(r"[^\W\d]", text):
            out += rows_of([text], section)
    return out


def looks_right(rows, evidence=0.0):
    """How much a list looks like ingredients, from 0 to about 1. evidence: what the page itself says about it."""
    if len(rows) < 2:
        return 0.0
    good = 0.0
    for row in rows:
        text = normalise_fractions(row["text"])
        amount = QTY.match(text)
        words = len(re.findall(r"[^\W\d_]{2,}|[\u3040-\u9fff\uac00-\ud7a3]", text))
        if re.search(r"\b(?:19|20)\d\d\b|https?:|@|©|\|", text) or not words:
            good -= 0.5
        elif amount and words:
            good += 1
        elif len(text) < 90:
            good += 0.45 if words < 9 else 0.2
        else:
            good -= 0.3
    return good / len(rows) + evidence


# --- known layouts -------------------------------------------------------------------------------
#
# Most blogs use one of a few recipe-card plugins, which always use the same class names.
# Each entry: the card, the part with the ingredients, an ingredient, the part with the method, a step, and the heading of
# a group. A heading only counts inside its own part.

LAYOUTS = [
    (  # WP Recipe Maker
        ".wprm-recipe-container, .wprm-recipe",
        ".wprm-recipe-ingredient-group",
        ".wprm-recipe-ingredient",
        ".wprm-recipe-instruction-group",
        ".wprm-recipe-instruction-text",
        ".wprm-recipe-group-name",
    ),
    (  # Tasty Recipes
        ".tasty-recipes",
        ".tasty-recipes-ingredients, .tasty-recipe-ingredients",
        "li",
        ".tasty-recipes-instructions, .tasty-recipe-instructions",
        "li",
        "h4, p > strong:only-child, p > b:only-child",
    ),
    (  # Mediavine Create
        ".mv-create-card",
        ".mv-create-ingredients",
        "li",
        ".mv-create-instructions",
        "li",
        "h4, h5, p > strong:only-child",
    ),
    (".easyrecipe", ".ERSIngredients", "li", ".ERSInstructions", "li", ".ERSSectionHead"),  # EasyRecipe
    (  # Zip Recipes and ZipList
        ".zlrecipe-container-border, .zrdn-recipe",
        ".zrdn-ingredients, #zlrecipe-ingredients-list",
        "li",
        ".zrdn-instructions, #zlrecipe-instructions-list",
        "li",
        "h4",
    ),
    (  # Jetpack
        ".jetpack-recipe",
        ".jetpack-recipe-ingredients",
        "li",
        ".jetpack-recipe-directions",
        "li, p",
        "h4",
    ),
    (  # Cooked
        ".cooked-recipe-info, .cooked-post",
        "",
        ".cooked-single-ingredient",
        "",
        ".cooked-single-direction",
        ".cooked-heading",
    ),
    (".h-recipe", "", ".p-ingredient", ".e-instructions", "li, p", "h4"),  # microformats
    (".hrecipe", "", ".ingredient", "", ".instruction, .instructions li", "h4"),  # older microformats
]
CARD_TITLES = ".wprm-recipe-name, .tasty-recipes-title, .mv-create-title, .ERSName, .p-name, .fn, h2"


def _card_rows(card, parts, wanted, headings, other):
    """The rows in a part of a recipe card, each with the heading of its group. Walks the card in reading order.

    other: what the rows of the other part look like. A heading above those isn't for these.
    """
    rows = []
    for part in _outermost(card.select(parts) if parts else []) or [card]:
        section = ""  # a heading belongs to its own part, never to the next one
        wanted_ids = {id(tag) for tag in part.select(wanted)}
        other_ids = {id(tag) for tag in part.select(other)} - wanted_ids if part is card else set()
        heading_ids = {id(tag) for tag in part.select(headings)}
        for tag in part.find_all(True):
            if id(tag) in other_ids:
                section = ""
            elif id(tag) in heading_ids:
                section = _said(tag).rstrip(": ")
                if section.lower() in ("ingredients", "instructions", "directions", "method"):
                    section = ""  # the card's own headings aren't groups
            elif id(tag) in wanted_ids and not (tag.name == "p" and tag.find_parent("li")):
                rows += rows_of([_said(tag)], section)
    return rows


def read_layouts(soup, base):
    """The recipe card of a known kind. Returns None unless there is one with ingredients."""
    from .importer import _images

    for box, ingredient_part, ingredient, step_part, step, heading in LAYOUTS:
        card = soup.select_one(box) if may_have(soup, box) else None
        ingredients = _card_rows(card, ingredient_part, ingredient, heading, step) if card else []
        if not ingredients:
            continue
        steps = _card_rows(card, step_part, step, heading, ingredient)
        if not steps and step_part:  # a card whose method is written in paragraphs
            steps = [row for part in card.select(step_part) for row in _steps(_rows_in(part, method=True))]
        title, picture = card.select_one(CARD_TITLES), card.find("img")
        source = picture and (
            picture.get("data-src") or picture.get("src")
        )  # data-src: loaded when scrolled to
        return {
            "title": _said(title) if title else "",
            "images": _images(source, base) if source else [],
            "ingredients": [{**row, "text": BULLETS.sub("", row["text"])} for row in ingredients],
            "steps": [{**row, "text": strip_number(row["text"])} for row in steps],
        }
    return None


# --- times and servings --------------------------------------------------------------------------

_LABEL_END = r"(?:\s*(?:time|in|duration))?\s*[:=\-|]?\s*"
TIMES = [
    (
        "prep_min",
        re.compile(
            rf"^(?:prep(?:aration|ping)?|active|hands[- ]on|vorbereitung(?:szeit)?|pr[ée]paration|preparaci[óo]n|preparo|"
            rf"preparazione|voorbereiding(?:stijd)?|f[öo]rberedelse){_LABEL_END}(\d.*)$",
            re.I,
        ),
    ),
    (
        "cook_min",
        re.compile(
            rf"^(?:cook(?:s|ing)?|bak(?:e|ing)|kochzeit|backzeit|garzeit|(?:temps de )?cuisson|cocci[óo]n|cottura|cozimento|"
            rf"kooktijd|baktijd|oventijd|tillagning){_LABEL_END}(\d.*)$",
            re.I,
        ),
    ),
    (
        "total_min",
        re.compile(
            rf"^(?:total(?:e|zeit)?|ready|takes|gesamtzeit|gesamt|dauer|zubereitungszeit|arbeitszeit|temps(?: total)?|"
            rf"tiempo(?: total)?|tempo(?: total[e]?| di preparazione| de preparo)?|bereidingstijd|(?:totale )?tijd|tid|"
            rf"tidsforbrug|time|prep(?:aration)? ?(?:&|and|\+) ?cook(?:ing)?){_LABEL_END}(\d.*)$",
            re.I,
        ),
    ),
]
LABELLED = re.compile(r"^(?:course|cuisine|category|diet)\s*:?\s+(.+)$", re.I)
# "Serving size: 4-6", where somebody meant how many it serves. With a measure behind it, "1 cup", it is what it says.
SIZE_AS_NUMBER = re.compile(
    r"^serving size\s*[:=\-]?\s*(\d{1,2}(?:\s*(?:-|–|to)\s*\d{1,2})?)(?:\s*(?:people|servings?|persons?))?$",
    re.I,
)
_EATERS = (
    r"servings?|serves|people|persons?|personen|personnes?|personas|pessoas|persone|portions?|portionen|porties|por[çc][õo]es|"
    r"porciones|porzioni|porcj[ei]|porsjoner|portioner|personer|adag|ki[şs]ilik|porcí|порци[ийя]|pers"
)
_PIECES = r"(?:\w+ )?(?:cookies|bars|muffins|cupcakes|rolls|buns|pancakes|waffles|balls|bites|pieces|slices|loa(?:f|ves)|cakes?|pies?|cups)\b"
MAKES = re.compile(
    rf"^(?:serves|servings|yields?|makes|portions|portionen|porties|porciones|por[çc][õo]es|rendimento|dosi per)\s*[:=\-]?\s*(.*\d.*)$|"
    rf"^\W*(?:(?:ingredients |zutaten |ingr[ée]dients )?(?:for|f[üu]r|pour|para|per|voor|till|til|f[öo]r)\s+)?(\d+(?:\s*(?:-|–|to|bis|à|a|of|tot)\s*\d+)?\s*(?:\(\w+\)\s*)?(?:{_EATERS}))\b\W*$",
    re.I,
)


def page_facts(soup):
    """Times, servings, course and cuisine as they are written on a page: "Total Time: 45 minutes", "Serves 4".

    For what a site doesn't publish as data. A label is often in a box of its own, with its value in the next one.
    """
    boxes = (box for box, *_ in LAYOUTS if may_have(soup, box))
    card = next((found for box in boxes if (found := soup.select_one(box))), None)
    out: dict = {"keywords": []}
    for root in (card, soup.find("article") or soup.find("main"), soup.body):
        # "Serves 4 | Prep 10 min | Cook 25 min" is three of them
        pieces = re.split(r"\n|\s[|•·]\s|\|", root.get_text("\n")) if root else []
        lines = [clean(line) for line in pieces]
        lines = [line for line in lines if line]
        for place, line in enumerate(lines):
            if len(line) > 60:
                continue
            joined = line
            if re.fullmatch(r"\W*[^\W\d][^\d:=]{2,22}\W{0,2}", line):  # a bare label: its value comes next
                value = lines[place + 1 : place + 3]
                number_and_unit = (  # "20", "minutes", but not "4", "Total time: 1 hour"
                    len(value) == 2
                    and re.fullmatch(r"\d+", value[0])
                    and re.match(r"[^\W\d]", value[1])
                    and not any(pattern.match(f"{value[1]} 1") for _, pattern in TIMES)
                    and (
                        value[1][0].islower() or re.match(rf"{_EATERS}|{_PIECES}", value[1], re.I)
                    )  # nor "Most popular"
                )
                joined = " ".join([line, *(value if number_and_unit else value[:1])])
            joined = joined.lstrip("| ")[:60]
            for name, pattern in TIMES:
                found = pattern.match(joined)
                if found and name not in out and 0 < (minutes(found[1]) or 0) < 5000:
                    out[name] = minutes(found[1])
            found = MAKES.match(joined)
            said = found and (found[1] or found[2])
            size = SIZE_AS_NUMBER.match(joined)
            said = size[1] if size else said
            if said and "servings" not in out and servings(said)[0] and not minutes(said):
                out["servings"], out["yield_text"] = servings(said)
            found = LABELLED.match(joined)
            if found:
                out["keywords"] += words_of(found[1])
        if "servings" in out and any(name in out for name, _ in TIMES):
            break
    out["keywords"] = list(dict.fromkeys(out["keywords"]))
    return out


# --- any other page ------------------------------------------------------------------------------


def _outermost(tags):
    """Without the tags that are inside another one of them."""
    ids = {id(tag) for tag in tags}
    out = []
    for tag in tags:
        look_at_clock()
        if not any(id(parent) in ids for parent in tag.parents):
            out.append(tag)
    return out


def _marked(soup, mark):
    """Parts of the page whose code calls them ingredients, or method. Copies for phones or other units are left out."""
    found = _outermost(
        [
            tag
            for tag in tags_named(soup, BLOCKS + ("span",))
            if tag.name != "body" and mark.search(_marks(tag))
        ]
    )
    parts: list = []
    seen: list[set] = []
    for tag in found[:MOST_TRIED]:
        words = set(re.findall(r"[^\W\d]{3,}", _said(tag).lower()))
        if not words or (len(words) > 6 and any(len(words & before) > 0.75 * len(words) for before in seen)):
            continue
        parts.append(tag)
        seen.append(words)
    return parts


def _from_marks(soup, mark, method):
    """Rows from the parts that a page's own code calls ingredients, or method."""
    rows: list = []
    for part in _marked(soup, mark):
        inside = _rows_in(part, method)
        if part.name in ("li", "tr") or (
            not method and not part.find(["li", "tr", "p"]) and len(_said(part)) < 160
        ):
            inside = [(part, _said(part), False)]  # the part is a row by itself
        rows += inside
    return rows


MOST_TRIED = 40  # places on a page that could be the start of the ingredients or the method


def _below_heading(soup, pattern, method):
    """Rows below the heading that says "Ingredients" or "Method". Every place that fits is tried; the best one wins."""
    best, best_score, tried = [], 0.0, 0
    for heading in tags_named(
        soup, [*HEADINGS, "strong", "b", "p", "div", "span", "summary", "dt", "legend"]
    ):
        look_at_clock()
        text = clean(heading.get_text(" ")) if not _has_over(heading, 5) else ""
        if not text or len(text) > 60 or not pattern.match(text) or heading.find_parent("a"):
            continue
        tried += 1
        if tried > MOST_TRIED:
            break
        rows = _after(heading, method)
        found = _steps(rows) if method else _ingredients(rows)
        value = (
            method_score(found, ()) if method else looks_right(found, 0.2) * (0.4 + min(len(found), 12) / 12)
        )
        value += 0.2 * (heading.name in HEADINGS)
        if found and value > best_score + 0.01:
            best, best_score = found, value
    return best


def _after(heading, method):
    """What comes below a heading, up to the next part of the page."""
    level = int(heading.name[1]) if heading.name in HEADINGS else 7
    box = heading
    for _ in range(6):  # climb until the box around the heading also holds something below it
        box = box.parent
        if box is None or box.name in ("body", "html", "[document]"):
            break
        if box.name in (
            "p",
            "li",
            "span",
            "strong",
            "b",
            *HEADINGS,
        ):  # the heading's own line, not a box around it
            continue
        rows = _rows_after(box, heading, method)
        if sum(len(text) > 3 and not is_heading for _, text, is_heading in rows) >= (1 if method else 2):
            break
    if box is None:
        return []
    rows = _rows_after(box, heading, method)
    out: list = []
    for place, (tag, text, is_heading) in enumerate(rows):
        others = INGREDIENTS_HEADING if method else METHOD_HEADING
        if len(text) < 60 and (is_heading or tag.name not in ("li", "tr")):
            if others.match(text) or (END_HEADING.match(text) and out):
                break
            same_kind = is_heading and tag.name in HEADINGS and int(tag.name[1]) <= level
            after = next((words for _, words, head in rows[place + 1 :] if not head), "")
            is_group = GROUP_HEADING.search(text) or (not method and QTY.match(normalise_fractions(after)))
            if same_kind and out and not is_group:
                break
        if not method and len(text) > 200:  # a paragraph: the list has ended
            if out:
                break
            continue
        out.append((tag, text, is_heading))
    if method and any(tag.name == "li" for tag, *_ in out):  # numbered steps, and then other things
        last = max(place for place, (tag, *_) in enumerate(out) if tag.name == "li")
        first = next(place for place, (tag, *_) in enumerate(out) if tag.name == "li")
        out = out[: last + 1] if first <= 2 else out
    return out


def _rows_after(box, heading, method):
    """The rows of a box that come after a heading in it."""
    inside, seen, out = {id(tag) for tag in [heading, *heading.find_all(True)]}, False, []
    before = {id(tag) for tag in heading.parents}
    order = {id(tag): place for place, tag in enumerate(box.find_all(True))}
    start = order.get(id(heading), 0)
    for tag, text, is_heading in _rows_in(box, method):
        if id(tag) in inside:
            continue
        if id(tag) in before:  # the heading is part of this row: "<p><b>Method</b> Mix everything"
            title = clean(heading.get_text(" "))
            if seen and title not in text:  # further lines of the same paragraph
                out.append((tag, text, False))
                continue
            rest = clean(text.replace(title, "", 1)).lstrip(":- ")
            seen = True
            if rest and rest != text:
                out.append((tag, rest, False))
            continue
        if seen or order.get(id(tag), 0) > start:
            out.append((tag, text, is_heading))
    return out


def read_lists(soup, base=""):
    """Ingredients and steps of a page of any make. The page must have been through strip_chrome(). None if none are found."""
    marked, headed = _ingredients(_from_marks(soup, INGREDIENT_MARK, False)), _below_heading(
        soup, INGREDIENTS_HEADING, False
    )
    ingredients = max(
        (marked, headed), key=lambda rows: looks_right(rows, 0.2) * (0.4 + min(len(rows), 12) / 12)
    )
    if looks_right(ingredients, 0.2) < 0.55:
        return None
    known = {row["text"] for row in ingredients}
    marked = _steps(_from_marks(soup, METHOD_MARK, True))
    headed = _below_heading(soup, METHOD_HEADING, True)
    steps = max((marked, headed), key=lambda rows: method_score(rows, known))
    if method_score(steps, known) <= 0:
        steps = []
    return {"ingredients": ingredients, "steps": [row for row in steps if row["text"] not in known]}


def _like_a_step(text):
    """1 for a sentence, a little for something short such as "Bake.", and less than nothing for a page of text."""
    return (
        1.0 if 25 < len(text) < 900 else 0.4 if len(text) <= 25 and re.search(r"[^\W\d]{3}", text) else -0.3
    )


def method_score(rows, ingredients):
    """How much a list looks like a method: some whole sentences, and none of the ingredients."""
    if not rows:
        return 0.0
    good = sum(_like_a_step(row["text"]) for row in rows if row["text"] not in ingredients) - sum(
        row["text"] in ingredients for row in rows
    )
    odd = sum(
        bool(re.search(r"https?:|cookie|©|privacy|newsletter|\bcomments?\b", row["text"], re.I))
        for row in rows
    )
    return good / len(rows) * (0.4 + min(good, 6) / 6) - odd / len(rows)


# --- notes ---------------------------------------------------------------------------------------

CARD_NOTES = (
    ".wprm-recipe-notes, .tasty-recipes-notes-body, .tasty-recipe-notes, .mv-create-notes-content, .ERSNotes, "
    "#zlrecipe-notes-list, .zrdn-notes-text, .jetpack-recipe-notes, .cooked-recipe-notes"
)
OLDER_NOTES = ".tasty-recipes-notes, .mv-create-notes"


def _note_lines(box):
    """The lines of a note, without its title."""
    lines = []
    for _, text, _heading in _rows_in(box):
        text = re.sub(r"^i (?=[A-Z])", "", text)  # the letter of an icon
        if not NOTES_TITLE.match(text) and not CONTROLS.match(text):
            lines.append(BULLETS.sub("", text))
    if not lines:
        lines = [_said(box)]
    return [line for line in lines if len(line) > 3]


def find_notes(soup, known=()):
    """The notes of a recipe as text, one per line. "" if the page has none.

    First the notes of a known recipe card, then parts that the page's code calls recipe notes or tips, then what is
    below a heading such as "Notes" or "Cook's tips". known: texts of the steps and ingredients, which aren't notes.
    """
    kinds = (CARD_NOTES, OLDER_NOTES)
    boxes = next((found for kind in kinds if may_have(soup, kind) and (found := soup.select(kind))), [])
    lines = [line for box in _outermost(boxes)[:1] for line in _note_lines(box)]
    if not lines:
        marked = [
            tag
            for tag in tags_named(soup, ("div", "section", "p", "ul", "ol", "li", "article"))
            if NOTES_MARK.search(_marks(tag)) and not NOT_NOTES.search(_marks(tag))
        ]
        lines = [line for tag in _outermost(marked) for line in _note_lines(tag)]
    if not lines:
        lines = _notes_below_heading(soup)
    known = {re.sub(r"\W+", "", text).lower() for text in known}
    out: list[str] = []
    for line in lines:
        plain = re.sub(r"\W+", "", line).lower()
        if plain and plain not in known and line not in out:
            out.append(line)
    text = "\n".join(out)
    return text[:6000].rsplit("\n", 1)[0] if len(text) > 6000 else text


def _notes_below_heading(soup):
    """The lines below a heading that says "Notes", if it comes after the method or in the same box."""
    methods = [
        tag for tag in tags_named(soup, [*HEADINGS, "strong", "b", "p"]) if _is_title(tag, METHOD_HEADING)
    ]
    if not methods:
        return []
    order = {id(tag): place for place, tag in enumerate(soup.find_all(True))}
    first = min(order[id(tag)] for tag in methods)
    for heading in tags_named(soup, [*HEADINGS, "strong", "b", "p", "div", "span"]):
        look_at_clock()
        if (
            not _is_title(heading, NOTES_TITLE)
            or order[id(heading)] < first
            or heading.find_parent(["li", "a"])
        ):
            continue
        level = int(heading.name[1]) if heading.name in HEADINGS else 7
        box = heading
        for _ in range(3):
            box = box.parent
            if box is None or box.name in ("body", "html"):
                return []
            rows = _rows_after(box, heading, False)
            if rows:
                break
        lines = []
        for tag, text, is_heading in rows:
            if is_heading and (tag.name in HEADINGS and int(tag.name[1]) <= level or END_HEADING.match(text)):
                break
            if END_HEADING.match(text) and len(text) < 40:
                break
            lines.append(BULLETS.sub("", text))
        if lines and sum(map(len, lines)) < 4000:
            return [line for line in lines if len(line) > 3 and not CONTROLS.match(line)]
    return []


def _is_title(tag, pattern):
    """Whether a tag is a short title of some kind."""
    if _has_over(tag, 4):
        return False
    text = _said(tag)
    return 0 < len(text) < 60 and bool(pattern.match(text))
