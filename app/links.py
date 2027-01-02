"""Finds the recipe behind a page that only points to it.

Many pages are about a recipe without having it: a pin on Pinterest, a round-up of dinner ideas, a collection that says
"Get the recipe at ...". recipe_link() finds the one link that leads to the recipe, if the page says so clearly.
all_recipes() lists what else on the page looks like recipes, to choose from. AI can choose when the page isn't clear
(see ai.pick_link).
"""

import json
import re
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from .importer import is_recipe, same_page, tidy_url, walk, without_menus
from .page import shorten
from .text import clean

# "Get the full recipe", "Recipe at Sam's Kitchen", "Directions on example.com", "Read the original"
SAYS_SO = re.compile(
    r"\b(?:get|view|see|read|find|open|visit|go to|click|full|original|complete|entire|whole|here.?s|check out)\b[^.!?]{0,45}\brecipe\b(?! index| box| card)"
    r"|\brecipe\b[^.!?]{0,12}\b(?:here|at|on|from|via|by)\b|\b(?:directions|instructions|method)\b[^.!?]{0,12}\b(?:here|at|on|from)\b"
    r"|\b(?:recipe )?source\b|\boriginal(?:ly)? (?:post|published|recipe|article)\b|\badapted from\b"
    r"|\b(?:zum|das ganze|komplette[sn]?) rezept\b|\bvoir la recette\b|\bver (?:la )?receta\b|\bnaar het recept\b",
    re.I,
)
NOT_ONE = re.compile(
    r"\b(?:more|all|our|these|other|browse|submit|save|share|rate|print this list|newsletter|subscribe|cookbook|shop)\b.{0,25}\brecipes?\b|\brecipes\b(?! ?[|:-])",
    re.I,
)
ELSEWHERE = re.compile(  # places that never hold the recipe itself
    r"(?:^|\.)(?:facebook|instagram|twitter|x|tiktok|youtube|youtu|amazon|amzn|google|apple|whatsapp|t|linkedin|reddit|"
    r"pinterest|pin|threads|bit|walmart|target|etsy|patreon|flipboard|yummly|mailchi)\.(?:com|be|to|it|me|ly|co|net|[a-z]{2})(?:\.[a-z]{2})?$",
    re.I,
)
A_LIST = re.compile(
    r"/(?:tags?|categor(?:y|ies)|authors?|topics?|collections?|search)/|/(?:recipes?|about|contact|page|shop|privacy)/?$",
    re.I,
)


def _host(url):
    """The site of a link, without "www."."""
    return re.sub(r"^www\.", "", (urlparse(url).hostname or "").lower())


def _address(link, base):
    """Where a link leads, or "" if that can't be a recipe on another page."""
    try:
        address = tidy_url(urljoin(base, str(link or "").strip()))
        parts = urlparse(address)
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not parts.netloc or parts.path in ("", "/"):
        return ""
    if ELSEWHERE.search(_host(address)) or A_LIST.search(parts.path) or same_page(address) == same_page(base):
        return ""
    if re.search(r"\.(?:jpe?g|png|gif|webp|svg|pdf|mp4)$", parts.path, re.I):
        return ""
    return address


def recipe_link(page, base):
    """The address of the recipe that a page is about, if the page leaves no doubt. Otherwise None."""
    soup = BeautifulSoup(shorten(page), "lxml")
    found: dict[str, float] = {}

    def add(address, points):
        """Note an address with its points. Of two links to one page, the better one counts."""
        if address:
            found[address] = max(found.get(address, 0), points)

    for tag in soup.find_all("script", type=re.compile(r"json", re.I)):
        try:
            data = json.loads(tag.string or "null", strict=False)
        except ValueError:
            continue
        for item in walk(data):
            if is_recipe(item):
                based_on = item.get("isBasedOn") or item.get("isBasedOnUrl") or item.get("sourceUrl")
                add(_address(clean(based_on), base) if based_on else "", 5)
    if "pinterest." in _host(base):  # a pin keeps the address of its picture's page in its data
        for link in re.findall(r'"link"\s*:\s*"(https?:[^"]{8,500})"', str(page)):
            add(_address(json.loads(f'"{link}"'), base), 4)
            break
    for tag in soup.find_all("a", href=True):
        address = _address(tag["href"], base)
        text = clean(tag.get_text(" ")) or clean(tag.get("title") or tag.get("aria-label"))
        if not address or len(text) > 120:
            continue
        around = clean(tag.parent.get_text(" ")) if tag.parent else ""
        outside = 1 if _host(address) != _host(base) else 0
        if SAYS_SO.search(text) and not NOT_ONE.search(text):
            add(address, 3 + outside)
        elif outside and len(around) < 120 and SAYS_SO.search(around) and not NOT_ONE.search(around):
            add(address, 2 + outside)  # "Recipe from <a>Sam's Kitchen</a>"
    best = max(found.values(), default=0)
    winners = [address for address, points in found.items() if points == best]
    return winners[0] if len(winners) == 1 else None


def all_recipes(page, base, most=60):
    """Links in the main part of a page that look like recipes: [{"url", "title"}], in the order of the page."""
    soup = without_menus(BeautifulSoup(shorten(page), "lxml"))
    root = soup.find("article") or soup.find("main") or soup.body or soup
    if len(root.find_all("a")) < 3:
        root = soup.body or soup
    out: dict[str, dict] = {}
    for tag in root.find_all("a", href=True):
        address = _address(tag["href"], base)
        if not address:
            continue
        path = urlparse(address).path
        slug = path.rstrip("/").rsplit("/", 1)[-1]
        if slug.count("-") < 2 and not re.search(r"recip|rezept|recett|receta|ricett", path, re.I):
            continue
        picture = tag.find("img")
        title = clean(tag.get_text(" ")) or clean(picture.get("alt") if picture else "")
        generic = SAYS_SO.search(title) or len(title) < 4 or len(title) > 110
        known = out.setdefault(same_page(address), {"url": address, "title": ""})
        if not generic and len(title) > len(known["title"]):
            known["title"] = title
    for one in out.values():
        if not one["title"]:  # "Get the recipe": the address says more
            slug = urlparse(one["url"]).path.rstrip("/").rsplit("/", 1)[-1]
            one["title"] = (
                re.sub(r"\.\w+$", "", slug).replace("-", " ").replace("_", " ").strip().capitalize()
            )
    return list(out.values())[:most]
