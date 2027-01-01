"""Why recipes miss something, and what can be done about it.

Settings, Tools counts what could be better (see recipes.GAPS). For each of those counts this works out the cause, recipe by
recipe, because the cause decides the remedy: a page that was never opened can be opened, one that doesn't say how many it
serves has to be filled in by somebody. Where a number can be worked out from the recipe itself, it is offered, but never
saved without a person agreeing to it.
"""

import json
import re
from collections import Counter

from . import nutrition, upkeep
from .ingredients import parse_block
from .recipes import GAPS, get_editable, remember, visible, write
from .steps import explain
from .sense import servings_of
from .text import normalise_fractions, servings
from .vocab import Vocab
from .web import Fail, as_id, as_number, route

MOST_LISTED = 500  # recipes in one answer
FILLED = {
    "no_servings": "servings",
    "odd_servings": "servings",
    "no_time": "total_min",
}  # gaps that are a number somebody can type

# --- the causes ----------------------------------------------------------------------------------
#
# What each means, and what to do: "fix" is one of
#   read   open the page again        open   in the browser beside Ladle, one by one      fill   type a number, with a suggestion
#   ai     let AI go over them        edit   change the recipe       servings, foods, names   another page to go to
#   none   nothing is wrong

CAUSES = {
    "unread": (
        "Their page hasn’t been opened since they were added",
        "They were added by an earlier version of Ladle, which read less from a page than this one does. Opening the page again "
        "fills in what is missing.",
        "read",
    ),
    "refused": (
        "The site turned Ladle away",
        "It only lets people in. Open the page here in the browser that runs beside Ladle, and answer what the site asks.",
        "open",
    ),
    "gone": (
        "The page couldn’t be opened",
        "It was removed, or the site is gone. What is missing has to come from you, or from AI.",
        "fill",
    ),
    "silent": (
        "Their page doesn’t say",
        "Ladle opened it, and it isn’t there. Many blogs leave it out.",
        "fill",
    ),
    "by_hand": (
        "They didn’t come from a web page",
        "They were typed in, or came from a file or a photo that didn’t say.",
        "fill",
    ),
    "no_servings": (
        "It isn’t known how many they serve",
        "The ingredients can be added up, but not divided. Once the servings are there, the nutrition follows by itself.",
        "servings",
    ),
    "no_amounts": (
        "The amounts are missing",
        "Most ingredients are named without how much of them, so there is nothing to add up. Adding the amounts fixes it.",
        "edit",
    ),
    "no_values": (
        "Nothing is known about some of the foods",
        "The food tables have no entry for them. Once you fill in what 100 g contains, every recipe with that food is counted.",
        "foods",
    ),
    "no_foods": (
        "The ingredients couldn’t be made out",
        "The lines are in another language, or aren’t foods at all.",
        "names",
    ),
    "no_ingredients": ("They have no ingredients", "There is nothing to add up.", "edit"),
    "mixture": (
        "A step names a mixture, and the list doesn’t say what is in it",
        "“Add the sauce”, without a heading “Sauce” above its ingredients. Put that heading in the list, or let AI write the "
        "step out in full.",
        "ai",
    ),
    "notes": (
        "A step points at notes that aren’t here",
        "“See notes”, but the notes weren’t taken over. Reading the page again brings them in, if it has any.",
        "read",
    ),
    "too_few": (
        "One serving would have over 1,400 calories",
        "Most likely the site counts a whole dish as one, or says for how many a part of it is. Look at the recipe, and fill in how "
        "many it really serves. If it is right as it is, leave it.",
        "fill",
    ),
    "estimated": (
        "The site gave no numbers",
        "They were added up from the ingredients. Nothing is wrong with these. You can check one on its page, under Nutrition.",
        "none",
    ),
    "chosen": ("Somebody chose the estimate", "On the recipe’s page, under Nutrition.", "none"),
    "ai": ("AI estimated them", "Because too little was known to add them up.", "none"),
}


def _cause_on_web(row):
    """The cause for something that the page a recipe came from could have said."""
    if not row["source_url"]:
        return "by_hand"
    if row["looked_at"]:
        return "silent"
    if not row["code"] and not row["problem"]:
        return "unread"
    return "refused" if row["code"] in ("blocked", "busy", "no_recipe") else "gone"


def _rows(ctx, gap):
    """The recipes with a gap, each with why its page couldn't be read, if that was tried."""
    return ctx.all(
        "SELECT r.id, r.title, r.source_url, r.source_name, r.looked_at, r.yield_text, r.servings, r.steps, r.notes, "
        "r.nutrition, COALESCE(p.code,'') AS code, COALESCE(p.note,'') AS problem FROM recipes r "
        "LEFT JOIN job_problems p ON p.recipe_id=r.id AND p.job_id=(SELECT MAX(q.job_id) FROM job_problems q "
        "JOIN jobs j ON j.id=q.job_id WHERE q.recipe_id=r.id AND j.kind='refetch') "
        f"WHERE {visible(ctx, shared=False)} AND {GAPS[gap]} ORDER BY r.source_name COLLATE NOCASE, r.title COLLATE NOCASE, r.id"
    )


@route("/api/tools/gaps/{gap}", need="admin")
def why(ctx):
    """Why recipes miss something: one of recipes.GAPS, except "unread", which has a page of its own (/api/names).

    "causes" are those found, the one with the most recipes first: {"code", "title", "text", "fix", "count"}. "recipes" are
    up to 500 of them, each with its "cause", a "detail" in words and, for servings and time, a "suggest"ed number with "from"
    what it was worked out. "foods" are those that the nutrition of most recipes waits for.
    """
    gap = ctx.path["gap"]
    if gap not in GAPS or gap == "unread":
        raise Fail("There's nothing to explain about that.", 404)
    vocab, rows, foods = Vocab(ctx.con), _rows(ctx, gap), Counter()
    for number, row in enumerate(rows):
        row["detail"], row["suggest"], row["from"] = "", None, ""
        about = {
            "no_nutrition": _nutrition,
            "unclear": _unclear,
            "estimated": _estimated,
            "odd_servings": _odd_servings,
        }.get(gap)
        if about:
            row["cause"], row["detail"] = about(ctx, vocab, row, foods)
        else:
            row["cause"] = _cause_on_web(row)
            row["detail"] = row["problem"] if row["cause"] in ("refused", "gone") else ""
        if gap in FILLED and number < MOST_LISTED:
            row["suggest"], row["from"] = (_guess_time if gap == "no_time" else _guess_servings)(
                ctx, vocab, row
            )
    counts = Counter(row["cause"] for row in rows)
    shown = ("id", "title", "source_name", "source_url", "cause", "detail", "suggest", "from")
    return {
        "total": len(rows),
        "causes": [
            {
                "code": code,
                **dict(zip(("title", "text", "fix"), CAUSES[code], strict=True)),
                "count": count,
            }
            for code, count in counts.most_common()
        ],
        "recipes": [{name: row[name] for name in shown} for row in rows[:MOST_LISTED]],
        "foods": [{"name": name, "recipes": count} for name, count in foods.most_common(15)],
    }


# --- nutrition and steps -------------------------------------------------------------------------


def _items(ctx, vocab, rid):
    """The ingredients of a recipe, read from their text."""
    lines = "SELECT section, original AS text FROM ingredients WHERE recipe_id=? AND part='' ORDER BY pos, id"
    return parse_block(ctx.all(lines, rid), vocab)


def _names(names, most=6):
    """A few names with commas between them."""
    names = list(dict.fromkeys(name for name in names if name))
    return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "")


def _nutrition(ctx, vocab, row, foods):
    """Why the nutrition of a recipe can't be worked out, as (cause, detail)."""
    items = _items(ctx, vocab, row["id"])
    if not items:
        return "no_ingredients", ""
    unknown, unmeasured, unread = [], [], []
    for line in nutrition.lines(nutrition.with_aisles(vocab, items), row["servings"]):
        item = line["item"]
        if line["grams"] is not None or not line["counts"]:
            continue
        if not item["food"]:
            unread.append(item["name"] or item["rest"][:40])
        elif not nutrition.facts_of(item):
            unknown.append(item["food"])
        else:
            unmeasured.append(item["food"])
    if not row["servings"]:
        return "no_servings", ""
    foods.update(set(unknown))
    groups = (("no_values", unknown), ("no_amounts", unmeasured), ("no_foods", unread))
    cause, names = max(groups, key=lambda group: len(group[1]))
    return cause, _names(names)


def _unclear(ctx, vocab, row, _):
    """Which step leaves the cook guessing, as (cause, detail)."""
    lines = [upkeep.with_aisle(vocab, item) for item in _items(ctx, vocab, row["id"])]
    found = [
        (number, step)
        for number, step in enumerate(explain(json.loads(row["steps"]), lines, row["notes"], row["title"]), 1)
        if step["unclear"] or step["notes"] is None
    ]
    mixtures = [
        f"step {number}: what is in the {step['unclear']}" for number, step in found if step["unclear"]
    ]
    if mixtures:
        return "mixture", _names(mixtures, 3).capitalize()
    missing = [f"step {number} points at the notes" for number, _ in found]
    return ("silent" if row["looked_at"] else "notes"), _names(missing, 3).capitalize()


def _odd_servings(ctx, vocab, row, _):
    """What a recipe says now, when one serving is too much for anybody, as (cause, detail)."""
    now = nutrition.read(ctx.con, row["id"])
    return "too_few", f"Serves {row['servings']:g} now, with {now['facts']['calories']:,.0f} calories each"


def _estimated(ctx, vocab, row, _):
    """Where an estimate is from, as (cause, detail)."""
    by = json.loads(row["nutrition"]).get("by")
    return {"ai": "ai", "ingredients": "chosen"}.get(by, "estimated"), ""


# --- suggestions ---------------------------------------------------------------------------------

# What a serving usually has, in calories. These are the middles of what several hundred recipe sites give themselves.
A_SERVING = (
    ("sauce", 130),
    ("drink", 240),
    ("dessert", 360),
    ("baking", 340),
    ("breakfast", 360),
    ("appetizer", 300),
    ("snack", 300),
    ("side dish", 300),
)
A_MEAL = 490


def _guess_servings(ctx, vocab, row):
    """How many a recipe may serve, as (number or None, what that is from)."""
    number, _ = servings_of(*servings(row["yield_text"]), row["title"])
    if number:
        return number, f"it makes {row['yield_text']}"
    items = nutrition.with_aisles(vocab, _items(ctx, vocab, row["id"]))
    whole, _, _ = nutrition.estimate(items, 1)
    if not whole or not whole["calories"]:
        return None, ""
    tags = {
        tag["name"]
        for tag in ctx.all(
            "SELECT t.name FROM recipe_tags rt JOIN tags t ON t.id=rt.tag_id WHERE rt.recipe_id=? AND rt.source<>'hidden'",
            row["id"],
        )
    }
    one = next((calories for name, calories in A_SERVING if name in tags), A_MEAL)
    return (
        max(1, min(48, round(whole["calories"] / one))),
        f"all of it has about {whole['calories']:,.0f} calories",
    )


LENGTH = re.compile(
    r"((?:\d+\s+)?\d+/\d+|\d+(?:\.\d+)?|half an|an?|one|two|three)\s*(?:(?:-|–|to|or)\s*(\d+(?:\.\d+)?)\s*)?(?:more |full |additional )?"
    r"(minutes?|mins?|hours?|hrs?)\b",
    re.I,
)
IN_WORDS = {"half an": 0.5, "a": 1, "an": 1, "one": 1, "two": 2, "three": 3}
# Sentences about keeping it, or about doing something meanwhile, rather than about making it
NOT_MAKING = re.compile(
    r"\b(?:stor(?:e|ed|age)|leftovers?|keeps?|every|ahead|reheat|optional(?:ly)?|within|"
    r"up to (?:\d+|an?|one|two|three) (?:days?|hours?|weeks?|months?))\b",
    re.I,
)
PART_OF_IT = re.compile(r"\b(?:after|last|final|first|about half|remaining)\s*(?:about )?$", re.I)


def _as_number(text):
    """ "1 1/2", "half an" or "20" as a number."""
    if text.lower() in IN_WORDS:
        return IN_WORDS[text.lower()]
    whole, _, part = text.rpartition(" ")
    if "/" in part:
        above, below = part.split("/")
        return float(whole or 0) + int(above) / (int(below) or 1)
    return float(text)


def minutes_in(steps):
    """What the times named in a method add up to, in minutes: "bake 30 minutes" and "rest 10" are 40."""
    total = 0.0
    for step in steps:
        for sentence in re.split(r"(?<=[.!?;])\s+", normalise_fractions(step["text"])):
            if NOT_MAKING.search(sentence):
                continue
            for found in LENGTH.finditer(sentence):
                if PART_OF_IT.search(sentence[: found.start()]):
                    continue
                number = _as_number(found[1])
                number = (number + float(found[2])) / 2 if found[2] else number
                total += number * (60 if found[3][0].lower() == "h" else 1)
            if re.search(r"\bovernight\b", sentence, re.I):
                total += 480
    return total


def _guess_time(ctx, vocab, row):
    """How long a recipe may take, as (minutes or None, what that is from)."""
    cooking = minutes_in(json.loads(row["steps"]))
    if not cooking:
        return None, ""
    lines = ctx.one("SELECT COUNT(*) AS n FROM ingredients WHERE recipe_id=? AND part=''", row["id"])["n"]
    total = cooking + 5 + lines  # washing, peeling and measuring: about a minute for each
    return round(total / 5) * 5 or 5, f"its steps name {cooking:.0f} minutes"


@route("/api/tools/gaps/{gap}", "POST", "admin")
def fill_in(ctx):
    """Fill in numbers for several recipes at once: {"values": [{"id", "value"}]}, for no_servings or no_time.

    How each recipe was is kept under its earlier versions. Returns how many were "changed".
    """
    column = FILLED.get(ctx.path["gap"])
    if not column:
        raise Fail("That can't be filled in with a number.", 404)
    values = ctx.items("values")
    if len(values) > MOST_LISTED:
        raise Fail(f"That's {len(values):,}. Fill in up to {MOST_LISTED} at a time.")
    done = 0
    for one in values:
        one = one if isinstance(one, dict) else {}
        number = as_number(one.get("value"), 1000 if column == "servings" else 100_000)
        if number is None:
            raise Fail("Use only numbers above 0.")
        recipe = get_editable(ctx, as_id(one.get("id")))
        data = upkeep.as_data(ctx.con, recipe["id"])
        if data[column] and ctx.path["gap"] != "odd_servings":
            continue  # somebody was faster
        remember(ctx, recipe["id"], "Filled in under Tools")
        write(ctx, {**data, column: number if column == "servings" else max(1, round(number))}, recipe["id"])
        done += 1
    return {"changed": done}
