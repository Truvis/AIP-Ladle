"""Standard names. Turns however a food or tag was written into one agreed name.

'2 bunches organic fresh cilantro, chopped', 'coriander leaves' and 'chinese
parsley' all resolve to the food "cilantro" and the tag "cilantro".

There are two levels, because a shopping list and a tag need different things:

    text                          food (what to buy)    tag (what to look for)
    2 boneless chicken thighs     chicken thighs        chicken
    1 whole chicken               chicken               chicken
    2 cups chicken stock          chicken broth         chicken broth: a staple, not chicken

Every food has a tag. There are two kinds: "ingredient" for what a dish is about, and "staple" for what is in most
kitchens (salt, oil, broth), which the interface shows last and "what can I make?" takes as given. Only water has none.
A food that nobody has heard of is learned when a recipe with it is saved (see learn()), and an admin is asked to look.

The built-in dictionary is in vocab_seed.txt (foods) and tag_seed.txt (tags for the dish). It is copied into the
database once. After that admins change it in the app. When a new version of Ladle knows more foods, upgrade() adds
those and leaves the rest alone.
"""

import copy
import difflib
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from . import data

HERE = Path(__file__).parent

# Words that describe a food without changing what it is. They are ignored when looking a food up, so
# "large organic free-range eggs" is simply "eggs". Words that do change it, such as "ground", are not here.
DESCRIPTORS = set("""
organic fresh freshly chopped finely roughly coarsely thinly thickly sliced slice minced diced cubed crushed grated
shredded peeled seeded deseeded cored trimmed halved quartered julienned torn packed loosely lightly large small
medium extra big mini jumbo ripe raw boneless skinless bone skin on in free range cage grass fed wild caught local
homemade store bought good quality high best premium natural pure unsweetened sweetened unsalted salted low reduced
sodium fat nonfat full cold warm hot room temperature chilled frozen thawed melted softened divided optional about
approximately plus more needed taste serving garnish drained rinsed cooked uncooked prepared washed dried whole
heaping level generous scant a an the of your favorite favourite preferred
bunch handful sprig stalk head piece knob inch thick thin long wide pitted
shelled toasted crumbled beaten squeezed bite sized size fine coarse vegan kosher certified non gmo pasture raised
pinch dash splash drizzle pack packet package bag box can tin jar container bottle carton fluid stick ear
""".split())

# "chicken" followed by one of these is a flavour, not chicken.
FLAVOUR_WORDS = set(
    "broth stock bouillon soup seasoning flavor flavour flavored flavoured rub powder extract base "
    "gravy consomme salt juice style ramen cube essence liqueur syrup soda".split()
)

# Words behind a food that say which part or shape: "lettuce leaves", "chicken strips". The food still counts as last.
TAILS = set(
    "leaf wedge slice fillet piece strip chunk ring cube spear floret kernel rind bone meat filet".split()
)

# Words that look like plurals but aren't
NO_SINGULAR = {
    "molasses",
    "hummus",
    "asparagus",
    "couscous",
    "swiss",
    "schnapps",
    "citrus",
    "watercress",
    "bass",
    "glass",
    "grass",
    "brussels",
    "octopus",
    "cactus",
    "less",
    "boneless",
    "skinless",
    "gas",
    "haas",
    "hass",
    "preserves",
    "collards",
    "quick",
    "treacle",
    "express",
    "press",
    "cress",
    "molass",
    "swede",
    "is",
    "as",
    "this",
    "kids",
    "lens",
}
# Plurals that the rules in _singular() would get wrong
IRREGULAR = {
    "leaves": "leaf",
    "halves": "half",
    "loaves": "loaf",
    "knives": "knife",
    "potatoes": "potato",
    "tomatoes": "tomato",
    "mangoes": "mango",
    "jalapenos": "jalapeno",
    "radishes": "radish",
    "cookies": "cookie",
    "chilies": "chili",
    "chillies": "chilli",
    "chiles": "chile",
    "chilis": "chili",
    "calves": "calf",
    "smoothies": "smoothie",
    "brownies": "brownie",
    "veggies": "veggie",
    "pies": "pie",
    "zucchinis": "zucchini",
    "ties": "tie",
    "olives": "olive",
    "chives": "chive",
    "cloves": "clove",
    "sauces": "sauce",
    "martinis": "martini",
    "paninis": "panini",
    "blinis": "blini",
    "chapatis": "chapati",
    "rotis": "roti",
    "bhajis": "bhaji",
    "daiquiris": "daiquiri",
    "biscottis": "biscotti",
    "broccolis": "broccoli",
    "kiwis": "kiwi",
    "salamis": "salami",
}


def _singular(word):
    """The singular of an English word, close enough for comparing. "berries" gives "berry"."""
    if word in NO_SINGULAR or len(word) < 4:
        return word
    if word in IRREGULAR:
        return IRREGULAR[word]
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("ches", "shes", "sses", "xes", "zes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


LONGEST = 500  # characters of a name or line that are looked at. The longest real ones have about 300


def tokens(text):
    """The words of a text, simplified for comparing: lower case, without accents, and singular."""
    text = str(text)
    return list(_remembered(text) if len(text) <= LONGEST else _tokens(text))


def _tokens(text):
    """The work of tokens()."""
    text = unicodedata.normalize("NFKD", text.lower())  # splits "é" into "e" and an accent
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = re.sub(r"['`’]s\b", "s", text).replace("'", "").replace("’", "")  # "confectioners' sugar"
    text = text.replace("&", " and ")
    return tuple(_singular(word) for word in re.findall(r"[^\W_]+%?", text))


# The same names and lines are looked at over and over. Only short ones are kept, or whole methods would fill the memory.
_remembered = lru_cache(maxsize=50_000)(_tokens)


def key(text):
    """The simplified form under which a name is stored and looked up: "Red Peppers" gives "red pepper"."""
    return " ".join(tokens(text))


def strip_descriptors(words):
    """Leave out describing words and numbers. If nothing would be left, the words come back unchanged."""
    kept = [word for word in words if word not in DESCRIPTORS and not re.fullmatch(r"[\d%]+", word)]
    return kept or words


# --- loading the built-in dictionary -------------------------------------------------------------


def split_foods(line):
    """Read "chicken (whole chicken, roasting chicken), chicken breast" as (name, [other spellings]) pairs."""
    for item in re.split(r",(?![^(]*\))", line):  # at commas that aren't inside brackets
        m = re.match(r"\s*([^(]+?)\s*(?:\((.*)\))?\s*$", item)
        if m:
            yield m.group(1), [other.strip() for other in (m.group(2) or "").split(",") if other.strip()]


def _sections(file):
    """The lines of a seed file, each with the "## Heading" above it. Comments are left out."""
    heading = ""
    path = data.path(file) if data.HERE == HERE else HERE / file  # a test can bring its own
    for line in path.read_text("utf-8").splitlines():
        if line.startswith("## "):
            heading = line[3:].strip()
        elif line and not line.startswith("#"):
            yield heading, line


def _built_in_foods():
    """Everything in vocab_seed.txt, as (aisle, tag, name, version that brought it, other spellings).

    "## Produce @5" says for all foods below it that version 5 brought them. "+" signs say it for a single one.
    """
    for heading, line in _sections("vocab_seed.txt"):
        aisle, _, since_all = heading.partition(" @")
        tag, _, foods = line.partition(":")
        for signed, others in split_foods(foods):
            name, since = known_since(signed)
            yield aisle, tag.strip(), name, max(since, int(since_all or 1)), others


def add_alias(con, label, food_id=None, tag_id=None, replace=False):
    """Record another way of writing a food or a tag. Give one of the two ids.

    replace: take the spelling over if it already means something else. Otherwise the first meaning stays.
    """
    spelling = key(label)
    if not spelling:
        return
    verb = "INSERT OR REPLACE" if replace else "INSERT OR IGNORE"
    con.execute(
        f"{verb} INTO aliases(key, scope, food_id, tag_id, label) VALUES(?,?,?,?,?)",
        (spelling, "food" if food_id else "tag", food_id, tag_id, label.strip().lower()),
    )


def known_since(name):
    """Split the "+" signs off a name in the seed file: "++tahini dressing" gives ("tahini dressing", 3).

    The number is the version of the dictionary that brought it. Without a sign that is 1.
    """
    return name.lstrip("+"), 1 + len(name) - len(name.lstrip("+"))


def seed(con):
    """Copy the built-in dictionary into the database, the first time only. Later changes by an admin are kept."""
    if con.execute("SELECT 1 FROM settings WHERE key='vocab_seeded'").fetchone():
        upgrade(con)
        return
    tag_ids: dict[str, int] = {}

    def tag_id(name, kind):
        """The id of a tag, which is made if it doesn't exist yet."""
        if name not in tag_ids:
            row = con.execute("INSERT INTO tags(name, kind) VALUES(?,?)", (name, kind))
            tag_ids[name] = row.lastrowid
        return tag_ids[name]

    spellings: list[tuple[str, int]] = []
    food_ids: dict[str, int] = {}
    for aisle, tag, name, _, others in _built_in_foods():
        if name in food_ids:  # a later line with more spellings of it
            spellings += [(other, food_ids[name]) for other in others]
            continue
        its_tag = {STAPLE: lambda name=name: tag_id(name, "staple"), UNTAGGED: lambda: None}.get(
            tag, lambda tag=tag: tag_id(tag, "ingredient")
        )()
        food_id = con.execute(
            "INSERT INTO foods(name, aisle, tag_id) VALUES(?,?,?)", (name, aisle, its_tag)
        ).lastrowid
        food_ids[name] = food_id
        add_alias(con, name, food_id=food_id)
        spellings += [(other, food_id) for other in others]
    for other, food_id in spellings:  # after all the names, so a name always wins over another spelling
        add_alias(con, other, food_id=food_id)

    for kind, line in _sections("tag_seed.txt"):
        for name, others in split_foods(line):
            for label in (name, *others):
                add_alias(con, label.lstrip("+"), tag_id=tag_id(name.lstrip("+"), kind))
    con.execute("INSERT INTO settings(key, value) VALUES('vocab_seeded', '1')")
    con.execute("INSERT INTO settings(key, value) VALUES('vocab_version', ?)", (str(newest()),))


VERSION = 9  # of the dictionary. Goes up when foods marked with a newer version are added to vocab_seed.txt.
FOOD_KINDS = ("ingredient", "staple")  # the kinds of tags that come from the ingredients
STAPLE, UNTAGGED = "-", "none"  # what a line in vocab_seed.txt can have in place of a tag


# Tags of older versions that stood in the way of a food by the same name: "egg" had only goose eggs in it, and "fish" only
# bonito powder. {version until which they were there: {the tag: the one its foods have now}}
RETAGGED = {
    6: {
        "egg": "eggs",
        "clam": "clams",
        "fish": "white fish",
        "haddock": "white fish",
        "sour cream": "cream",
        "chayote": "squash",
        "garlic chives": "chives",
        "mulberries": "berries",
    },
    5: {
        "orange peel": "orange",
        "date": "dates",
        "ground meat": "meat substitute",
        "whipped cream": "cream",
        "rye": "rye berries",
        "tomato sauce": "tomato",
        "nori": "seaweed",
    },
}


# Foods that got a tag of their own: {version: {food: (the tag it had, the one it has now)}}
MOVED = {
    9: {
        "vegan bacon": ("bacon", "vegan bacon"),
        "vegetarian sausage": ("sausage", "vegetarian sausage"),
        "veggie dogs": ("sausage", "vegetarian sausage"),
        "vegan sour cream": ("cream", "vegan sour cream"),
        "coconut whipped cream": ("cream", "plant-based cream"),
        "coconut yogurt": ("yogurt", "vegan yogurt"),
        "vegan cream cheese": ("cream cheese", "vegan cream cheese"),
        "vegan cheese": ("cheese", "vegan cheese"),
        "vegan mayonnaise": ("mayonnaise", "vegan mayonnaise"),
        "peanut butter chips": ("chocolate", "peanut butter"),
    }
}


def newest():
    """The version of the dictionary in use, which can be newer than the app's own (see data.py)."""
    return max(VERSION, (data.loaded() or {}).get("vocab", 0))


def upgrade(con):
    """Give a site that already runs the foods and tags that were added to the dictionary since.

    A spelling moves to its new food ("brisket" used to mean "beef") if it still belongs to a built-in food.
    Spellings that lead to a food an admin made stay where they are, and so does everything else an admin changed.
    """
    row = con.execute("SELECT value FROM settings WHERE key='vocab_version'").fetchone()
    had = int(row[0]) if row else 1
    if had >= newest():
        return
    built_in, added = {}, []
    for aisle, tag, name, since, others in _built_in_foods():
        built_in.setdefault(name, tag)
        if since > had:
            added.append((aisle, tag, name, others))
    for aisle, tag, name, others in added:
        food = con.execute("SELECT id, needs_review FROM foods WHERE name=?", (name,)).fetchone()
        if food:
            food_id = food["id"]
            if food["needs_review"]:  # it was learned here before, and now we know what it is
                con.execute(
                    "UPDATE foods SET aisle=?, tag_id=?, needs_review=0 WHERE id=?",
                    (aisle, _tag_of(con, tag, name), food_id),
                )
        else:
            values = (name, aisle, _tag_of(con, tag, name))
            food_id = con.execute("INSERT INTO foods(name, aisle, tag_id) VALUES(?,?,?)", values).lastrowid
        for label in (name, *others):
            owner = con.execute(
                "SELECT f.name, f.needs_review FROM aliases a JOIN foods f ON f.id=a.food_id "
                "WHERE a.scope='food' AND a.key=?",
                (key(label),),
            ).fetchone()
            theirs = owner and owner["name"] not in built_in and not owner["needs_review"]
            add_alias(con, label, food_id=food_id, replace=not theirs)
    if had < 7:
        _retag(con, had)
    if had < 3:  # until then, staples had no tag
        for food in con.execute("SELECT id, name FROM foods WHERE tag_id IS NULL").fetchall():
            its_tag = built_in.get(food["name"], STAPLE)
            if its_tag != UNTAGGED:
                tag_id = _tag_id(con, *((food["name"], "staple") if its_tag == STAPLE else (its_tag,)))
                con.execute("UPDATE foods SET tag_id=? WHERE id=?", (tag_id, food["id"]))
    if (
        had < 4
    ):  # "sauce" and "room" were learned as foods. Without a spelling they go when nothing uses them.
        for food in con.execute("SELECT id, name FROM foods WHERE needs_review=1").fetchall():
            if not is_worth_learning(food["name"]):
                con.execute("DELETE FROM aliases WHERE food_id=?", (food["id"],))
        # A cake used to count as baking, together with bread
        for label in ("cake", "cookies", "cookie", "pie"):
            con.execute(
                "UPDATE aliases SET tag_id=(SELECT id FROM tags WHERE name='dessert') WHERE scope='tag' AND key=? "
                "AND tag_id=(SELECT id FROM tags WHERE name='baking') AND EXISTS(SELECT 1 FROM tags WHERE name='dessert')",
                (key(label),),
            )
    if had < 8:  # lunch and dinner were one tag
        con.execute(
            "DELETE FROM aliases WHERE scope='tag' AND key=? AND tag_id=(SELECT id FROM tags WHERE name='main dish')",
            (key("lunch"),),
        )
    for version, foods in MOVED.items():
        for name, (old, new) in foods.items() if had < version else ():
            con.execute(  # unless an admin gave it another one
                "UPDATE foods SET tag_id=? WHERE name=? AND tag_id=(SELECT id FROM tags WHERE name=?)",
                (_tag_id(con, new), name, old),
            )
    if had < 9:  # Irish was taken for British, and everything from North Africa for Moroccan
        for label, tag in (("irish", "british"), ("north african", "moroccan")):
            con.execute(
                "DELETE FROM aliases WHERE scope='tag' AND key=? AND tag_id=(SELECT id FROM tags WHERE name=?)",
                (key(label), tag),
            )
        for scope, label in (("food", "beef or chicken broth"), ("tag", "easy")):  # easy isn't always quick
            con.execute("DELETE FROM aliases WHERE scope=? AND key=? AND label=?", (scope, key(label), label))
        african = _tag_id(con, "african", "cuisine")
        add_alias(con, "north african", tag_id=african)
    for kind, line in _sections("tag_seed.txt"):
        for signed, others in split_foods(line):
            name, since = known_since(signed)
            if since > had:
                tag_id = _tag_id(con, name, kind)
                for label in (name, *others):
                    add_alias(con, label, tag_id=tag_id)
    con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('vocab_version', ?)", (str(newest()),))
    con.execute(
        "DELETE FROM settings WHERE key='data_version'"
    )  # so every recipe is read again (see db.init)


def _retag(con, had):
    """Take the tags in RETAGGED out of a site that got them, with everything on them moved to the right one."""
    for until, tags in RETAGGED.items():
        for old, new in tags.items() if had >= until or until < 6 else ():
            row = con.execute("SELECT id FROM tags WHERE name=? AND kind='ingredient'", (old,)).fetchone()
            if not row:
                continue
            tag_id = _tag_id(con, new)
            if tag_id == row["id"]:
                continue
            con.execute("UPDATE foods SET tag_id=? WHERE tag_id=?", (tag_id, row["id"]))
            con.execute("UPDATE OR IGNORE recipe_tags SET tag_id=? WHERE tag_id=?", (tag_id, row["id"]))
            con.execute("UPDATE aliases SET tag_id=? WHERE scope='tag' AND tag_id=?", (tag_id, row["id"]))
            con.execute("DELETE FROM tags WHERE id=?", (row["id"],))
    plantain = con.execute(  # it counted as a banana, although there was a tag for the green and ripe ones
        "SELECT f.id FROM foods f JOIN tags t ON t.id=f.tag_id WHERE f.name='plantain' AND t.name='banana'"
    ).fetchone()
    if plantain:
        con.execute("UPDATE foods SET tag_id=? WHERE id=?", (_tag_id(con, "plantain"), plantain["id"]))


def _tag_of(con, tag, name):
    """The id of the tag for a food in vocab_seed.txt. tag: what stands in front of the line there."""
    if tag == UNTAGGED:
        return None
    return _tag_id(con, name, "staple") if tag == STAPLE else _tag_id(con, tag)


def _tag_id(con, name, kind="ingredient"):
    """The id of a tag, under whatever name an admin gave it. It is made if it doesn't exist."""
    row = con.execute("SELECT id FROM tags WHERE name=?", (name,)).fetchone()
    if not row:
        row = con.execute(
            "SELECT a.tag_id, t.kind FROM aliases a JOIN tags t ON t.id=a.tag_id WHERE scope='tag' AND key=?",
            (key(name),),
        ).fetchone()
        if row and row["kind"] not in FOOD_KINDS:
            row = None  # "cake" as an ingredient isn't the course "dessert"
    if row:
        return row[0]
    return con.execute("INSERT INTO tags(name, kind) VALUES(?, ?)", (name, kind)).lastrowid


# Words in a site's labels that say nothing: "Easy Weeknight Dinner Ideas" is about dinner.
LABEL_NOISE = re.compile(
    r"\b(?:inspired|recipes?|easy|best|quick(?= \w)|homemade|healthy(?= \w)|style|foods?|cuisine|ideas?|weeknight|simple|favorites?|family|traditional|classic|other|globally|modern)\b",
    re.I,
)


# --- looking names up ----------------------------------------------------------------------------

# An ingredient's name usually ends where one of these begins: "chicken or turkey", "limes, cut in half"
HEAD_ENDS = re.compile(
    r",|\(|;|\+|\bor\b|\bfor\b|\bsuch as\b|\bwith\b|\bplus\b|\bto taste\b|\bcut\b|\bpreferably\b"
    # "tuna in water" is tuna, but "chipotle in adobo" and "sun-dried tomatoes in oil" are foods of their own
    r"|(?<=[a-z ])/(?=[a-z ])|\bon top\b|\bto (?:add|grease|dust|coat|fry|brush|roll|drizzle|finish|garnish|serve|sprinkle)\b"
    r"|(?<=\s)in(?<!dried tomatoes in)(?=\s+(?!adobo))"
)
# What pages have between the ingredients: "Sign up to our newsletter to stay up to date" has no dates in it
NO_LINE = re.compile(
    r"newsletter|\bsubscribe\b|\bsign up\b|\bclick (?:here|on)\b|^\W*see (?:the|my|our) (?:\w+ ){0,2}(?:tips?|notes?|post)\b",
    re.I,
)
# "Vegan shredded cheddar" isn't cheddar. {what it imitates: the food it is}, for words that say it is made of plants
PLANTS = re.compile(
    r"(?<!non-)(?<!non )\b(?:vegan|dairy[- ]free|non[- ]?dairy|plant[- ]based|egg[- ]free|lactose[- ]free and vegan)\b"
)
MEATLESS = re.compile(
    r"(?<!non-)(?<!non )\b(?:vegan|vegetarian|veggie|plant[- ]based|meatless|meat[- ]free)\b"
)
CHEESES = "cheese|cheddar|mozzarella|parmesan|feta|goat cheese|blue cheese|ricotta|cottage cheese|monterey jack|swiss cheese|gouda"
OF_PLANTS = {
    "milk": "plant milk",
    "buttermilk": "plant milk",
    "cream": "plant-based cream",
    "cream cheese": "vegan cream cheese",
    "yogurt": "coconut yogurt",
    "butter": "vegan butter",
    "eggs": "egg replacer",
    "mayonnaise": "vegan mayonnaise",
    **dict.fromkeys(CHEESES.split("|"), "vegan cheese"),
}
WITHOUT_MEAT = {
    "sausage": "vegetarian sausage",
    "bacon": "vegan bacon",
    "fish sauce": "vegan fish sauce",
    "chicken broth": "vegetable broth",
    "beef broth": "vegetable broth",
    **dict.fromkeys(("beef", "chicken", "pork", "turkey", "lamb", "ham", "meatballs"), "meat substitute"),
}
# "Hot chicken or vegetable stock cubes": the last word goes with both
TWO_BROTHS = re.compile(
    r"\b(chicken|beef|vegetable|veggie|veg|veal|fish|lamb|turkey|pork|ham|seafood|mushroom)(?:\s*,\s*\w+)?\s*(?:\bor\b|\band/or\b|/)\s*"
    r"(?:an? |low[- ]sodium )?(?:\w+ )?(stock|broth|bouillon)\b(?= ?(?:cubes?|powder|granules?)?)"
)
# Diced or chopped tomatoes that come out of a can
CANNED = re.compile(
    r"\b(?:can(?:ned|s)?|tin(?:ned|s)?|jar|juices?|undrained|drained|sauce|fire[- ]roasted|petite|stewed|crushed|no[- ]salt|rotel|chiles?|chilies)\b"
)
HERB_WORDS = re.compile(
    r"\b(fresh|chopped|leaf|leaves|stems?|stalks?|torn|bunch(es)?|handfuls?|sprigs?|roughly|garnish)\b"
)
# A line with one of these is a remark rather than a food the dictionary should learn.
NOT_FOOD = set("""
see note recipe above below use using used if you your ingredient following instruction step optional topping
serving choice any other favorite equipment method time minute hour oven pan bowl skewer foil paper toothpick
parchment twine total each such like it this that these those same item click here link processor saucepan
thermometer mandoline knife assembly portion when entering mode metric imperial adjust side
""".split())
# What a line ends with when it is about something to cook with: "12 paper muffin cup liners", "a meat thermometer"
TOOLS = re.compile(
    r"\b(?:liners?|skewers?|toothpicks?|cocktail (?:picks?|sticks?)|(?:kitchen|butcher'?s?|cooking) (?:twine|string)|twine"
    r"|cheesecloth|thermometers?|(?:cookie|biscuit|pastry|dough) cutters?|(?:pepper|spice|coffee|meat) (?:grinders?|mills?)"
    r"|(?:lollipop|popsicle|craft|wooden|bamboo|candy|cake ?pop|ice cream|caramel apple|paper) sticks?"
    r"|(?:plastic|zip[ -]?(?:top|lock)?|ziploc|pastry|piping|freezer|oven|roasting|resealable|cooking|brining|paper|storage) bags?"
    r"|(?:parchment|waxed?|baking|greaseproof|butcher|tissue) paper|parchment|foil|paper (?:towels?|cups?|plates?|muffin cups?)"
    r"|(?:pizza|baking) stones?|(?:cedar|grilling) planks?|(?:pancake|egg|pastry|ring) rings?|(?:taco|cone) holders?"
    r"|(?:baking|sheet|loaf|cake|muffin|pie|tart|bundt|springform|roasting|frying|jelly[ -]roll|tube) (?:pans?|tins?|dish(?:es)?)"
    r"|baking sheets?|cookie sheets?|skillets?|saucepans?|ramekins?|bread machines?|food processors?|blenders?|stand mixers?"
    r"|pickle crisp(?: granules)?|calcium chloride|slow cookers?|pressure cookers?|waffle irons?|ice cream (?:makers?|machines?|scoops?)|wood chips?|(?<!activated )charcoal)\W*$"
)
# "butter to grease the baking dish" and "twists of the pepper mill" aren't about the tool, so only what is before these
TOOL_ENDS = re.compile(r",|\(|;|\b(?:for|to|in|into|from|with|or|on|of|by|as|and|tied)\b")
# "red, yellow or orange bell pepper", "shredded red and green cabbage": the colors to choose from say nothing more
COLOR = r"(?:red|green|yellow|orange|white|purple|black|brown|golden)"
COLORS = re.compile(
    rf"\b{COLOR}(?:\s*(?:,|/|\band/or\b|\band\b|\bor\b|&)\s*(?:(?:and|or)\s+)?{COLOR})+\b(?=\s+[a-z])"
)
TEMPERATURE = re.compile(r"\b(?:at |to )?room[ -]?temp(?:erature)?\b\.?|\bto room\b(?=\s*$)")
NO_SALT = re.compile(r"\bno[ -](?:added[ -]salt|salt(?:[ -]added)?)\b")
# A name that says no more than this isn't worth learning: "sauce" would then stand for every sauce.
TOO_GENERAL = set("""
sauce seasoning dressing green herb spice glaze filling topping salad marinade rub mix powder extract dough crust
noodle fruit vegetable berry cheese wine liquor red yellow white black orange room purchased not included final group
sandwich waffle to finish serve mix-in in each
""".split())
SPICE_WORDS = re.compile(r"\b(ground|seeds?|powder)\b")


# Lines that give an instruction or point elsewhere: "Preheat the oven to 220°C", "See notes below", "Step 2 Press start"
INSTRUCTION = re.compile(
    r"^\W*(?:pre-?heat|prepare your|adjust|serve with|serve over|see (?:the )?(?:notes?|recipe|above|below|post)|step \d+|optional"
    r"|not included|total weight|for serving|to serve|click|when entering|note:|notes?$|makes \d|yields? )",
    re.I,
)


def is_remark(text, qty=None):
    """Whether a line in which no food was found isn't about one: a tool, a heading, an instruction or a picture's size.

    There is nothing to look up for those, so nobody has to be asked what they are. With an amount only tools count, because
    "200 g dough" is something to eat.
    """
    text = str(text).strip().lower()
    words = tokens(re.sub(r"\([^)]*\)|,.*$", " ", text))
    if TOOLS.search(TOOL_ENDS.split(text, maxsplit=1)[0]) or INSTRUCTION.match(text) or not words:
        return True
    if all(len(word) < 3 or word in ("each", "inch") for word in words):  # "x", "kg", "cm"
        return True
    kept = {word for word in words if word not in DESCRIPTORS}
    return not qty and (
        kept <= TOO_GENERAL | NOT_FOOD or words[-1] in ("bowl", "pan", "dish", "assembly", "processor")
    )


def is_worth_learning(name):
    """Whether something the dictionary doesn't have looks like a food, going by its name."""
    words = set(tokens(name))
    if not 1 <= len(name.split()) <= 4 or not 3 <= len(name) <= 40:
        return False
    return not NOT_FOOD & words and not words <= TOO_GENERAL


class Vocab:
    """The dictionary in memory, for one request.

    Reading all of it takes longer than most of what is done with it, so the last one is kept. The database gives the three
    tables it comes from a new mark at every change (see STAMP in db.py), which tells whether that one still holds. Every
    request gets lists of its own, because learning a food adds to them before anything is saved.

    foods      id -> {"id", "name", "aisle", "tag_id", "tag", "kind"}, kind being that of its tag
    tags       id -> {"id", "name", "kind"}
    food_keys  every spelling of a food -> its id
    tag_keys   every spelling of a tag -> its id
    tag_names  only the standard names of tags -> their id
    """

    learned: frozenset | set = frozenset()  # ids of the foods that learn() met, if as_new() was called

    _kept: tuple = ("", None)  # the mark of the tables, and the Vocab that was read from them

    def __init__(self, con):
        """Read the dictionary, or use the one in memory if nothing was changed since. See db.STAMP."""
        row = con.execute("SELECT value FROM settings WHERE key='vocab_stamp'").fetchone()
        stamp, kept = Vocab._kept
        if row and row[0] == stamp:
            for name in ("foods", "tags", "food_keys", "tag_keys", "tag_names", "food_ids", "not_foods"):
                setattr(self, name, getattr(kept, name).copy())
            self.longest_name = kept.longest_name
            return
        self._read(con)
        if row:
            Vocab._kept = (row[0], copy.copy(self))
            for name in ("foods", "tags", "food_keys", "tag_keys", "tag_names", "food_ids", "not_foods"):
                setattr(self, name, getattr(self, name).copy())

    def _read(self, con):
        """Read everything from the database."""
        foods = con.execute(
            "SELECT f.id, f.name, f.aisle, f.tag_id, t.name AS tag, COALESCE(t.kind, 'staple') AS kind "
            "FROM foods f LEFT JOIN tags t ON t.id=f.tag_id"
        )
        self.foods = {row["id"]: dict(row) for row in foods}
        self.tags = {row["id"]: dict(row) for row in con.execute("SELECT id, name, kind FROM tags")}
        self.food_keys, self.tag_keys = {}, {}
        self.not_foods = set()  # what an admin said isn't a food, so it isn't learned again
        for row in con.execute("SELECT key, scope, food_id, tag_id FROM aliases"):
            if row["scope"] == "food" and not row["food_id"]:
                self.not_foods.add(row["key"])
            elif row["scope"] == "food":
                self.food_keys[row["key"]] = row["food_id"]
            else:
                self.tag_keys[row["key"]] = row["tag_id"]
        self.tag_names = {key(tag["name"]): tag["id"] for tag in self.tags.values()}
        self.food_ids = {food["name"].lower(): food["id"] for food in self.foods.values()}
        self.longest_name = max(
            (spelling.count(" ") + 1 for spelling in self.food_keys), default=1
        )  # in words

    def without(self, tag_ids, food_ids):
        """Forget some tags and foods, for suggesting names to somebody who isn't to see them. Returns itself."""
        for keys, ids in ((self.tag_keys, tag_ids), (self.tag_names, tag_ids), (self.food_keys, food_ids)):
            for spelling in [spelling for spelling, one in keys.items() if one in ids]:
                del keys[spelling]
        return self

    def as_new(self, con, keep):
        """Forget the foods that were only learned from recipes, so that they are learned again by the rules of today.

        One that is still found gets its old id back (see learn()). What people used or looked at stays: in a pantry or on
        a list, or with numbers or a substitute of its own. Returns itself.

        keep: ids of learned foods that were found again already
        """
        used = " UNION ".join(
            f"SELECT food_id FROM {table} WHERE food_id IS NOT NULL"
            for table in ("list_items", "pantry", "food_facts", "kind_facts", "substitutes")
        )
        rows = con.execute(f"SELECT id FROM foods WHERE needs_review=1 AND id NOT IN ({used})")
        gone = {row["id"] for row in rows} - set(keep)
        self.dropped = {
            self.foods[one]["name"].lower(): self.foods.pop(one) for one in gone if one in self.foods
        }
        self.food_keys = {spelling: one for spelling, one in self.food_keys.items() if one not in gone}
        self.food_ids = {name: one for name, one in self.food_ids.items() if one not in gone}
        self.learned = set()
        return self

    def _best_match(self, words):
        """The food that some words are about, as (whether it is at the end, number of words, food id), or None.

        The thing itself comes last in English: "whole milk ricotta" is ricotta, and "lemon pepper chicken" is
        chicken. So a food at the end wins, and otherwise the longest name: "peanut butter" rather than "butter".
        """
        best = None
        last = len(words)
        while last > 1 and words[last - 1] in TAILS:
            last -= 1
        for size in range(min(self.longest_name, len(words)), 0, -1):
            for start in range(len(words) - size, -1, -1):
                food_id = self.food_keys.get(" ".join(words[start : start + size]))
                if not food_id:
                    continue
                end = start + size
                after = words[end] if end < len(words) else ""
                if after.startswith("flavo") or (
                    after in FLAVOUR_WORDS and self.foods[food_id]["kind"] != "staple"
                ):
                    continue  # "chicken seasoning" isn't chicken, and a "caramel-flavored shake" isn't caramel
                match = (end >= last, size, food_id)
                best = match if not best or match[:2] > best[:2] else best
        return best

    def _name_words(self, text):
        """The words of the food's name in a text: "fresh half and half" gives "half and half". Empty if none."""
        words = max(
            tokens(text),
            strip_descriptors(tokens(text)),
            key=lambda words: (self._best_match(words) or (0, 0))[:2],
        )
        match = self._best_match(words)
        if not match:
            return []
        names = (words[i : i + match[1]] for i in range(len(words)))
        return next(name for name in names if self.food_keys.get(" ".join(name)) == match[2])

    def _shared_ending(self, text):
        """For "chicken or vegetable stock": the food "chicken stock", because the last word goes with both."""
        found = re.match(r"([^,(;]*?\w)\s*(?:\bor\b|\band/or\b|/)\s*([^,(;]+)", text)
        if not found:
            return None
        first, second = strip_descriptors(tokens(found[1])), strip_descriptors(tokens(found[2]))
        if not first or len(second) < 2:
            return None
        return self.food_keys.get(f"{first[-1]} {second[-1]}")

    def food_for(self, text, unit=""):
        """The standard food an ingredient refers to, or None if the dictionary doesn't have it.

        text: what comes after the amount, "organic cilantro, chopped"
        unit: the unit in front of it. It tells a can of diced tomatoes from three spoons of them, and the spice from the root.
        """
        text = str(text)[:LONGEST]
        if NO_LINE.search(text):
            return None
        food, said = self._food_for(text, unit), text.lower()
        instead = ""
        if not food:
            return None
        if (
            food["name"] == "canned tomatoes"
            and unit in ("tsp", "tbsp", "cup", "")
            and not CANNED.search(said)
        ):
            instead = "tomatoes"
        elif food["name"] == "ginger" and unit == "tsp" and key(said) == "ginger":
            instead = "ground ginger"
        elif food["name"] == "whole cloves" and unit in ("tsp", "tbsp", "pinch") and "whole" not in said:
            instead = "ground cloves"
        elif food["name"] == "black pepper" and re.search(r"(?<!black )(?<!white )\bpeppers\b", said):
            instead = "bell pepper"  # the spice has no plural
        else:
            instead = self._without_animals(food, said)
        return self.foods.get(self.food_ids.get(instead)) or food

    def _without_animals(self, food, said):
        """What a food is when the words in front of it say that it is made of plants, or "": "vegan shredded cheddar"."""
        head = HEAD_ENDS.split(said, maxsplit=1)[0]
        its_tag = food["tag"] or food["name"]
        if PLANTS.search(head) and its_tag in OF_PLANTS:
            if food["name"] in ("sour cream", "vegan sour cream"):
                return "vegan sour cream"
            return OF_PLANTS[its_tag]
        return WITHOUT_MEAT.get(its_tag, "") if MEATLESS.search(head) else ""

    def _food_for(self, text, unit):
        """The work of food_for(), by the words alone."""
        text = re.sub(
            r"^\s*(?:(?:crisp|tart|crisp-tart),\s+)+(?=\w)", "", str(text), flags=re.I
        )  # "crisp, sweet apples"
        exact = self.foods.get(self.food_keys.get(key(text)))
        if exact and exact["name"] != "ground coriander" and " " in key(text):
            return exact  # "diced tomatoes with green chiles" is a food of its own
        text = NO_SALT.sub(" ", TEMPERATURE.sub(" ", COLORS.sub(" ", str(text).lower())))
        first_part = HEAD_ENDS.split(text, maxsplit=1)[0]
        without_brackets = re.sub(r"\([^)]*\)", " ", text)
        if TOOLS.search(TOOL_ENDS.split(text, maxsplit=1)[0]):
            return None
        found = None
        outside = re.sub(r"\([^)]*\)", " ", text)
        broths = TWO_BROTHS.search(outside)
        if broths and not self._best_match(tokens(outside[: broths.start()])):
            one = {"veggie": "vegetable", "veg": "vegetable", "lamb": "veal"}.get(broths[1], broths[1])
            if known := self.food_keys.get(key(f"{one} {broths[2]}")):
                return self.foods[known]
        shared = self._shared_ending(text)
        if shared:
            return self.foods[shared]
        one_of_two = first_part.split(" and ")[0]
        if one_of_two != first_part and "and" not in self._name_words(first_part):
            first_part = (
                one_of_two if self._name_words(one_of_two) else first_part
            )  # "cilantro and lime wedges"
        for part in (first_part, HEAD_ENDS.split(without_brackets, maxsplit=1)[0], without_brackets, text):
            words = tokens(part)
            # As it is written, for names with a describing word in them ("half and half"), and without those.
            matches = [self._best_match(words), self._best_match(strip_descriptors(words))]
            found = max((match for match in matches if match), key=lambda match: match[:2], default=None)
            if found:
                break
        if not found:
            return None
        food = self.foods[found[2]]
        # In the US "coriander" is the spice. Elsewhere it is also the herb. The words around it tell which.
        if food["name"] == "ground coriander" and "cilantro" in self.food_ids:
            is_herb = HERB_WORDS.search(text) or unit in ("bunch", "handful", "sprig")
            if is_herb and not SPICE_WORDS.search(text):
                return self.foods[self.food_ids["cilantro"]]
        return food

    def exactly(self, text):
        """The foods in a text that names them and nothing else, or None: "fresh cilantro" but not "cilantro sauce".

        That is a list, because "salt and pepper" is one entry in the dictionary, but two things in the kitchen.
        """
        words = tokens(text[:LONGEST])
        for spelling in (" ".join(words), " ".join(strip_descriptors(words))):
            food = self.foods.get(self.food_keys.get(spelling))
            if food and food["name"] == "salt and pepper":
                both = [self.food_ids.get(name) for name in ("salt", "black pepper")]
                return [self.foods[one] for one in both if one] or [food]
            if food:
                return [food]
        return None

    def foods_in(self, text):
        """The ids of all foods that a longer text mentions by name."""
        words, found, place = tokens(text), set(), 0
        while place < len(words):
            for size in range(min(self.longest_name, len(words) - place), 0, -1):
                food_id = self.food_keys.get(" ".join(words[place : place + size]))
                if food_id:
                    found.add(food_id)
                    place += size - 1
                    break
            place += 1
        return found

    def at_the_end(self, text):
        """The food a text ends with, or None. For what follows "or", where any other mention means little."""
        words = tokens(HEAD_ENDS.split(text[:LONGEST].lower(), maxsplit=1)[0])
        match = self._best_match(words) or self._best_match(strip_descriptors(words))
        return self.foods[match[2]] if match and match[0] else None

    def new_tag(self, name):
        """The tag that a food the dictionary doesn't have will get: its own name. None if it isn't a likely food."""
        if key(name) in self.not_foods or not is_worth_learning(name) or TOOLS.search(name.lower()):
            return None
        tag, _ = self.tag_for(name)
        return tag["name"] if tag and tag["kind"] in FOOD_KINDS else name

    def learn(self, con, item):
        """Add a food that a recipe uses and the dictionary doesn't have, for an admin to look at later.

        item: a line from parse_block(). Its food_id, food and tag are filled in. Nothing happens if the name doesn't
        look like a food, such as "see the note above".
        """
        if item["food_id"] or not self.new_tag(item["name"]):
            return
        spelling = key(item["name"])
        food_id = self.food_keys.get(spelling)
        if not food_id:  # found again after as_new(), or there under this name while no spelling leads to it
            row = con.execute("SELECT id FROM foods WHERE name=?", (item["name"],)).fetchone()
            if row:
                food_id = self._take_back(con, row["id"], spelling)
        if not food_id:
            tag_id = _tag_id(con, self.new_tag(item["name"]))
            food_id = con.execute(
                "INSERT INTO foods(name, aisle, tag_id, needs_review) VALUES(?, 'Other', ?, 1)",
                (item["name"], tag_id),
            ).lastrowid
            add_alias(con, item["name"], food_id=food_id)
            tag = dict(con.execute("SELECT id, name, kind FROM tags WHERE id=?", (tag_id,)).fetchone())
            self.tags[tag_id], self.tag_names[key(tag["name"])] = tag, tag_id
            self.foods[food_id] = {
                "id": food_id,
                "name": item["name"],
                "aisle": "Other",
                "tag_id": tag_id,
                "tag": tag["name"],
                "kind": tag["kind"],
            }
            self.food_keys[spelling] = self.food_ids[item["name"].lower()] = food_id
            self.longest_name = max(self.longest_name, spelling.count(" ") + 1)
        if isinstance(self.learned, set):
            self.learned.add(food_id)
        food = self.foods[food_id]
        item.update(food_id=food_id, food=food["name"], name=food["name"], tag=food["tag"])

    def _take_back(self, con, food_id, spelling):
        """Put a food that is in the database, but not in here, back in here. Returns its id."""
        row = con.execute(
            "SELECT f.id, f.name, f.aisle, f.tag_id, t.name AS tag, COALESCE(t.kind, 'staple') AS kind "
            "FROM foods f LEFT JOIN tags t ON t.id=f.tag_id WHERE f.id=?",
            (food_id,),
        ).fetchone()
        self.foods[food_id] = dict(row)
        self.food_keys[spelling] = self.food_ids[row["name"].lower()] = food_id
        add_alias(con, row["name"], food_id=food_id)
        return food_id

    def name_for(self, text, qty=None):
        """The name for a line that no food was found in: clean_name(), or "" when it isn't about food at all."""
        return "" if is_remark(text, qty) else self.clean_name(text)

    def clean_name(self, text):
        """A tidy name for a food that isn't in the dictionary: "fresh gochugaru, sifted" gives "gochugaru"."""
        text = TEMPERATURE.sub(" ", COLORS.sub(" ", str(text)[:LONGEST].lower()))
        first_part = re.split(r",|\(|;| - |\bto (?:taste|serve|finish|garnish)\b|\bfor\b", text, maxsplit=1)[
            0
        ]
        words = re.findall(r"[^\W\d_][\w'’-]*", first_part)
        kept = [word for word in words if _singular(word) not in DESCRIPTORS and word not in DESCRIPTORS]
        return " ".join(kept or words)[:80]

    def tag_for(self, text):
        """The standard tag for a typed word, as (tag, reason).

        The tag is None if there isn't one. The reason says why:
            exact    it is a standard name
            alias    it is another way of writing one, or a food that has this tag
            staple   it is a food without a tag, which is only water
            unknown  the dictionary doesn't have it
            empty    nothing was typed
        """
        typed = key(text)
        if not typed:
            return None, "empty"
        if typed == "coriander" and "cilantro" in self.tag_names:  # as a tag, always the herb
            return self.tags[self.tag_names["cilantro"]], "alias"
        if typed in self.tag_names:
            return self.tags[self.tag_names[typed]], "exact"
        if typed in self.tag_keys:
            return self.tags[self.tag_keys[typed]], "alias"
        for spelling in (typed, " ".join(strip_descriptors(typed.split()))):
            if spelling in self.tag_names:
                return self.tags[self.tag_names[spelling]], "alias"
            food = self.foods.get(self.food_keys.get(spelling))
            if food:
                return (self.tags[food["tag_id"]], "alias") if food["tag_id"] else (None, "staple")
        return None, "unknown"

    def _dish_tag(self, label):
        """The tag for a label that says what kind of dish something is, or None.

        Foods don't count. Otherwise a word that was learned from one recipe, such as "side" from "a side of beef", would
        hide that "Sides" are side dishes.
        """
        spelling = key(label)
        for tag_id in (self.tag_keys.get(spelling), self.tag_names.get(spelling)):
            if tag_id and self.tags[tag_id]["kind"] not in FOOD_KINDS:
                return self.tags[tag_id]
        return None

    def tags_for_label(self, label):
        """The standard tags for a label of a site, which can be two in one: "Soups & Stews", "Lunch & Dinner".

        Of two that don't go together only the first counts: "Salads & Dressings" is a shelf, not a salad that is a dressing.
        """
        label = str(label)[:LONGEST]
        plain = LABEL_NOISE.sub(" ", label)
        for whole in (label, plain):
            if tag := self._dish_tag(whole):
                return [tag]
        pieces = re.split(r"\s*(?:&|/|>|\||,|-|\b(?:and|or)\b)\s*", plain)
        pieces += re.split(r"[\s-]+american\b", plain, flags=re.I)
        found = [tag for piece in pieces if piece.strip() and (tag := self._dish_tag(piece))]
        both = {tag["name"] for tag in found} <= {"lunch", "main dish", "breakfast"}
        return list({tag["id"]: tag for tag in found}.values()) if both else found[:1]

    def suggest(self, text, most=3):
        """Standard tags that look like a misspelled word: "cilanto" gives ["cilantro"]."""
        spellings = {
            spelling: self.foods[food_id]["tag_id"]
            for spelling, food_id in self.food_keys.items()
            if self.foods[food_id]["tag_id"]
        }
        spellings.update(self.tag_keys)
        spellings.update(self.tag_names)
        close = difflib.get_close_matches(key(text), spellings, n=8, cutoff=0.78)
        return list(dict.fromkeys(self.tags[spellings[match]]["name"] for match in close))[:most]
