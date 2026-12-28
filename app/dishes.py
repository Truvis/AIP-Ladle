"""Works out what kind of dish a recipe is: its course, cuisine and how it is cooked.

A site's own labels always come first. But many sites give none, or only their own invented ones, so suggest() fills
in what is missing from the name of the dish, the total time and the main ingredient. The words are in dish_seed.txt.

Diets are left alone on purpose. A page that says "gluten-free" is believed, but nothing here ever adds such a tag:
one overlooked ingredient could make somebody ill.
"""

from functools import cache
from pathlib import Path

from .vocab import key

QUICK = 30  # minutes in total, to be tagged "quick"

# Ingredient tags that usually make something a main dish, if its name doesn't say otherwise
MAIN_INGREDIENTS = set(
    "chicken turkey duck beef pork lamb veal venison bison sausage salmon tuna cod shrimp crab lobster scallops "
    "mussels clams squid".split()
) | {"white fish", "tofu", "tempeh", "seitan"}


@cache
def _words():
    """dish_seed.txt as {kind: {word: tag}}, with every word in its simplified form."""
    out: dict[str, dict[str, str]] = {}
    kind = ""
    for line in Path(__file__).with_name("dish_seed.txt").read_text("utf-8").splitlines():
        if line.startswith("## "):
            kind = line[3:].strip()
        elif line and not line.startswith("#"):
            tag, _, words = line.partition(":")
            for word in words.split(","):
                out.setdefault(kind, {}).setdefault(key(word), tag.strip())
    return out


def _from_title(title, words):
    """The tag for the most telling word in a title: the longest one, and among those the last.

    "Taco soup" is a soup and "soup dumplings" are dumplings, because the thing itself comes last in English.
    """
    text = f" {key(title)} "
    # "Chicken soup with dumplings" is about soup: what follows "with" says little.
    start = min(
        (text.find(word) for word in (" with ", " for ", " in ") if text.find(word) > 0), default=len(text)
    )
    for part in (text[: start + 1], text):
        found = [
            (part.rfind(f" {word} ") + len(word), len(word), tag)
            for word, tag in words.items()
            if f" {word} " in part
        ]
        if found:
            return max(found)[2]
    return None


def suggest(title, given, ingredient_tags, total_min):
    """Tags for a dish, on top of the ones its site gave.

    title:           the recipe's name
    given:           {tag: kind} that are known already. A kind that is there isn't guessed again.
    ingredient_tags: the standard tags of its ingredients, in order
    total_min:       minutes from start to finish, or None

    Returns a list of names of tags.
    """
    kinds, out = set(given.values()), []
    for kind, words in _words().items():
        if kind in ("course", "cuisine") and kind in kinds:
            continue
        tag = _from_title(title, words)
        if tag and tag not in given:
            out.append(tag)
    has_course = "course" in kinds or any(tag in _words()["course"].values() for tag in out)
    if not has_course and MAIN_INGREDIENTS & set(ingredient_tags):
        out.append("main dish")
    if total_min and total_min <= QUICK and "quick" not in given:
        out.append("quick")
    return out
