"""Every ingredient gets a tag, steps say what they mean, and nutrition is worked out. See ingredients.py and steps.py."""

import json

import pytest

from app import db, nutrition, upkeep
from conftest import ROOT
from app.ingredients import every_food, parse_block
from app.steps import explain
from app.vocab import Vocab

# The recipe that showed that some ingredients got no tag, and that "the sauce ingredients" says too little
SALMON = """1 1/2 pounds salmon filet (I have used both skinless and skin-on; either works)
2 tablespoons taco seasoning (I use Siete)
2 tablespoons brown sugar
¼ to ½ teaspoon chipotle powder, depending on spice preference
spritz of avocado oil
3 large navel oranges, cut into chunks (peeled with a knife, pith removed)
a small wedge of purple cabbage, finely shredded or pulsed in a food processor (about 2 cups)
½ cup chopped cilantro
a small wedge of red onion, minced (about 1/4 cup)
1-2 tablespoons olive oil or avocado oil
juice of 2 limes (2-3 tablespoons)
half of a jalapeño (ribs and seeds removed)
1 tablespoon sugar + ½ teaspoon salt (more to taste)
2 tablespoons olive oil
1/2 cup mayo
1 cup cilantro leaves and stems
half of a jalapeño pepper (ribs and seeds removed)
1 clove garlic
juice of 1 lime
a pinch of salt, to taste
Rice for serving""".splitlines()


@pytest.fixture(scope="module")
def v():
    db.init()
    with db.session() as con:
        yield Vocab(con)


@pytest.fixture
def ana(people):
    """Ana, without recipes and pantry before and after."""
    person = people["ana"]

    def clear():
        for recipe in person.get("/api/recipes?mine=1&limit=200")["recipes"]:
            person("DELETE", f"/api/recipes/{recipe['id']}")
        for food in person.get("/api/pantry")["foods"]:
            person("POST", "/api/pantry", {"remove": food["id"]})

    clear()
    yield person
    clear()


def new(person, title, lines, steps=("Mix.",), **more):
    """Save a recipe and return its id."""
    body = {"title": title, "ingredients": list(lines), "steps": list(steps), **more}
    return person("POST", "/api/recipes", body)["id"]


def tags_of(person, rid):
    """{tag: kind} of a recipe."""
    return {tag["name"]: tag["kind"] for tag in person.get(f"/api/recipes/{rid}")["tags"]}


# --- every ingredient has a tag ------------------------------------------------------------------


def test_the_salmon_recipe_has_every_tag(ana):
    rid = new(ana, "Taco salmon", SALMON, ["Bake at 400°F for 12 minutes."])
    tags = tags_of(ana, rid)
    assert set(tags) >= {
        *("salmon", "orange", "cabbage", "cilantro", "onion", "lime", "chili pepper", "garlic", "rice"),
        *("taco seasoning", "brown sugar", "chipotle powder", "avocado oil", "olive oil", "sugar", "salt"),
        *("mayonnaise", "baked", "main dish"),
    }
    assert tags["salmon"] == "ingredient" and tags["salt"] == "staple" and tags["baked"] == "method"


@pytest.mark.parametrize(
    "line,foods",
    [
        ("1 tablespoon sugar + ½ teaspoon salt", [("", "sugar", 1, "tbsp"), ("+", "salt", 0.5, "tsp")]),
        (
            "1/4 cup olive oil and 2 tablespoons butter",
            [("", "olive oil", 0.25, "cup"), ("+", "butter", 2, "tbsp")],
        ),
        ("Salt & pepper", [("", "salt", None, ""), ("&", "black pepper", None, "")]),
        (
            "1 tsp each cumin, coriander, and paprika",
            [("", "cumin", 1, "tsp"), ("&", "ground coriander", 1, "tsp"), ("&", "paprika", 1, "tsp")],
        ),
        ("olive oil or avocado oil", [("", "olive oil", None, ""), ("or", "avocado oil", None, "")]),
        (
            "4 cups chicken or vegetable broth",
            [("", "chicken broth", 4, "cup"), ("or", "vegetable broth", None, "")],
        ),
        ("For serving: lime wedges, cilantro leaves", [("", "lime", None, ""), ("&", "cilantro", None, "")]),
        # These are one food, whatever they look like
        ("1 cup plus 2 tbsp sugar", [("", "sugar", 1.125, "cup")]),
        ("2 limes, 1 juiced and 1 cut into wedges", [("", "lime", 2, "")]),
        ("1 cup half and half", [("", "half-and-half", 1, "cup")]),
        ("1 onion, 2 cups chopped", [("", "onion", 1, "")]),
        ("butter, melted", [("", "butter", None, "")]),
        ("1 egg plus 1 egg yolk", [("", "eggs", 1, "")]),
    ],
)
def test_lines_with_several_foods(v, line, foods):
    found = every_food(parse_block([line], v))
    assert [(food["part"], food["food"], food["qty"], food["unit"]) for food in found] == foods


@pytest.mark.parametrize(
    "line,measure",
    [
        ("a small wedge of purple cabbage (about 2 cups)", (2, "cup")),
        ("2 (6-ounce) salmon fillets", (12, "oz")),
        ("3 chicken breasts (about 1 1/2 lb)", (1.5, "lb")),
        ("1 1/2 cups (180 g) all-purpose flour", (180, "g")),
        ("2 cups/250 g flour", (250, "g")),
        ("1 (14.5 oz) can diced tomatoes", (14.5, "oz")),
        ("juice of 2 limes (2-3 tablespoons)", (2, "")),
        ("zest and juice of half a lemon", (0.5, "")),
        ("2 eggs (room temperature)", (None, "")),
    ],
)
def test_the_other_measure(v, line, measure):
    item = parse_block([line], v)[0]
    assert (item["alt_qty"], item["alt_unit"]) == measure


def test_a_food_nobody_knows_is_learned(people, ana):
    rid = new(ana, "Odd", ["2 tbsp glimmerdust, sifted", "see the note above", "1 cup glimmerdust"])
    recipe = ana.get(f"/api/recipes/{rid}")
    assert [line["food"] for line in recipe["ingredients"]] == ["glimmerdust", None, "glimmerdust"]
    assert tags_of(ana, rid)["glimmerdust"] == "ingredient"
    learned = people["admin"].get("/api/names")["learned"]
    assert [food["example"] for food in learned if food["name"] == "glimmerdust"] == ["1 cup glimmerdust"]
    assert ana.get("/api/recipes?with=glimmerdust")["total"] == 1
    assert ana.get("/api/suggest?for=line&q=2+tbsp+glim")["names"] == ["glimmerdust"]
    # Adding it by hand approves it, rather than complaining that it exists
    people["admin"]("POST", "/api/names/food", {"name": "Glimmerdust", "aisle": "Baking", "tag": "sparkles"})
    assert "sparkles" in tags_of(ana, rid)
    assert "glimmerdust" not in [food["name"] for food in people["admin"].get("/api/names")["learned"]]


def test_a_learned_food_turns_out_to_be_another_word(people, ana):
    rid = new(ana, "Odd", ["1 cup blinkfruit"])
    ana("POST", "/api/pantry", {"add": "3 blinkfruit"})
    people["admin"]("POST", "/api/names/alias", {"text": "blinkfruit", "food": "mango"})
    assert "mango" in tags_of(ana, rid) and "blinkfruit" not in tags_of(ana, rid)
    assert [(food["name"], food["qty"]) for food in ana.get("/api/pantry")["foods"]] == [("mango", 3)]
    names = people["admin"].get("/api/names")
    assert "blinkfruit" not in [food["name"] for food in names["foods"]] + [
        tag["name"] for tag in names["tags"]
    ]


def test_searching_for_what_a_line_offers_instead(ana):
    rid = new(ana, "Taco bowl", ["1 lb chicken or tofu", "1 tbsp olive oil or butter"])
    for name in ("chicken", "tofu", "olive oil", "butter"):
        assert ana.get(f"/api/recipes?with={name}")["recipes"][0]["id"] == rid, name
    # It is only bought once, and having either one is enough
    items = ana("POST", "/api/lists/preview", {"recipes": [{"id": rid}]})["items"]
    assert {item["name"] for item in items} == {"chicken", "olive oil"}
    assert ana.get("/api/recipes?have=tofu")["recipes"][0]["missing"] == []


def test_editing_keeps_two_foods_in_one_line(ana):
    rid = new(ana, "Dressing", ["1 tbsp sugar + ½ tsp salt"])
    line = ana.get(f"/api/recipes/{rid}")["ingredients"][0]
    assert line["original"] == "1 tbsp sugar + ½ tsp salt" and line["rest"] == "sugar"
    assert [(other["food"], other["qty"], other["part"]) for other in line["more"]] == [("salt", 0.5, "+")]
    items = ana("POST", "/api/lists/preview", {"recipes": [{"id": rid, "scale": 2}]})["items"]
    assert {item["name"]: item["amounts"] for item in items} == {
        "sugar": [{"qty": 2, "unit": "tbsp"}],
        "salt": [{"qty": 1, "unit": "tsp"}],
    }


def test_the_editor_is_told_about_every_food(ana):
    body = {
        "lines": ["1 tsp salt and pepper", "2 cups flumpet"],
        "title": "Slow cooker chili",
        "steps": [{"section": "", "text": "Simmer for 2 hours."}],
        "total_min": "150",
        "tags": ["dinner"],
    }
    got = ana("POST", "/api/parse", body)
    assert [food["food"] for food in got["items"][0]["more"]] == ["black pepper"]
    assert got["tags"] == ["salt", "black pepper", "flumpet", "soup", "slow cooker", "simmered"]


# --- cooking style -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "steps,tags",
    [
        ("Preheat the oven to 400. Bake for 20 minutes.", {"baked"}),
        ("Roast the carrots in the oven.", {"roasted"}),
        (
            "Heat the oil in a skillet. Sauté the onion, then simmer for 10 minutes.",
            {"simmered"},  # the onion isn't the dish
        ),
        ("Sear the steak in a hot skillet, 4 minutes per side.", {"pan-fried"}),
        ("Sear the beef on all sides. Put it in the slow cooker for 8 hours.", {"slow cooker"}),
        ("Melt the butter in the microwave. Bake for 20 minutes.", {"baked"}),
        ("Cook the pasta in a large skillet of boiling water. Let the steam escape.", set()),
        ("Turn the oven to broil. Cook for 5 minutes.", {"broiled"}),
        ("Bake at 350. Turn the oven to broil for the last minute.", {"baked"}),
        ("Preheat the grill to medium-high. Grill for 5 minutes.", {"grilled"}),
        ("Cook in the air fryer at 380 until golden.", {"air fryer"}),
        ("Put everything in the slow cooker on low for 8 hours.", {"slow cooker"}),
        ("Heat oil to 350°F in a deep pot and fry until crisp.", {"deep-fried"}),
        ("Marinate overnight. Broil 4 minutes.", {"marinated", "broiled"}),
        ("Steam the buns in a bamboo steamer until fluffy.", {"steamed"}),
        ("Whisk the lime juice, honey and salt. Toss with the cabbage and cilantro.", {"no-cook"}),
        ("Put a lid on the Dutch oven and braise for 3 hours.", {"braised"}),
        ("Microwave the butter for 30 seconds in a microwave-safe bowl.", {"microwaved"}),
    ],
)
def test_cooking_style_from_the_steps(v, steps, tags):
    ids = upkeep.automatic_tags(v, [], "Dish", [{"text": steps}], None)
    assert {v.tags[tag]["name"] for tag in ids} == tags


# --- steps that say what they mean ---------------------------------------------------------------


def foods_in(v, lines, steps, notes=""):
    """What explain() says about some steps, with names instead of places."""
    items = [upkeep.with_aisle(v, item) for item in parse_block(lines, v)]
    out = explain([{"section": "", "text": step} for step in steps], items, notes)
    return [{**step, "uses": [items[place]["name"] for place in step["uses"]]} for step in out]


SAUCE = ["olive oil", "mayonnaise", "cilantro", "jalapeño", "garlic", "lime", "salt"]
VAGUE = "Preheat the oven to 400 degrees. Mix the sauce ingredients in a small dish. See notes for this."


def test_sauce_ingredients_without_a_heading(v):
    """The recipe doesn't say which ones are meant, so nothing is claimed."""
    step = foods_in(v, SALMON, [VAGUE], "Thin it with water.\nKeeps 3 days.")[0]
    assert step == {
        "uses": [],
        "own": {},
        "unclear": "sauce",
        "notes": "Thin it with water.\nKeeps 3 days.",
    }


def test_sauce_ingredients_with_a_heading(v):
    lines = [*SALMON[:13], "Cilantro lime sauce:", *SALMON[13:20], "To serve:", SALMON[20]]
    steps = foods_in(
        v,
        lines,
        [VAGUE, "Make the cilantro sauce.", "Rub the salmon with the taco seasoning and brown sugar."],
    )
    assert steps[0]["uses"] == SAUCE and not steps[0]["unclear"]
    assert steps[0]["notes"] is None  # it points at notes that aren't there
    assert steps[1]["uses"] == []  # they are in already, and aren't needed twice
    assert steps[2]["uses"] == ["salmon", "taco seasoning", "brown sugar"]  # and not "sugar"


def test_dry_wet_remaining_and_all(v):
    lines = [
        "2 cups flour",
        "1 tsp baking powder",
        "1/2 tsp salt",
        "1 cup sugar",
        "2 eggs",
        "1 cup milk",
        "1 tsp vanilla",
    ]
    grouped = ["Dry ingredients:", *lines[:4], "Wet ingredients:", *lines[4:]]
    said = ["Whisk the dry ingredients.", "Beat the wet ingredients.", "Mix everything in a bowl."]
    dry, wet, all_of = foods_in(v, grouped, said)
    assert dry["uses"] == ["all-purpose flour", "baking powder", "salt", "sugar"]
    assert wet["uses"] == ["eggs", "milk", "vanilla extract"]
    assert all_of["uses"] == []  # it is what the first two steps made; the list isn't needed a second time
    assert foods_in(v, lines, said)[0]["uses"] == []  # without headings the recipe doesn't say which are dry
    lines = ["1 lb beef", "1 tsp cumin", "1 tsp paprika", "1 onion", "2 cups broth"]
    steps = [
        "Brown the beef with the cumin.",
        "Add the remaining spices.",
        "Stir in the remaining ingredients.",
        "Rest.",
    ]
    assert [step["uses"] for step in foods_in(v, lines, steps)] == [
        ["beef", "cumin"],
        ["paprika"],
        ["onion", "broth"],
        [],
    ]


def test_the_right_one_of_two_with_the_same_name(v):
    lines = ["Salad:", "1 tbsp olive oil", "1 cucumber", "Dressing:", "3 tbsp olive oil", "1 tbsp honey"]
    items = [upkeep.with_aisle(v, item) for item in parse_block(lines, v)]
    steps = [
        {"section": "", "text": "Whisk the olive oil and honey."},
        {"section": "", "text": "Toss the cucumber with olive oil."},
    ]
    assert [step["uses"] for step in explain(steps, items)] == [[2, 3], [0, 1]]


def test_a_mixture_that_is_bought_is_no_riddle(v):
    steps = foods_in(
        v,
        ["1 cup salsa", "1 lb pizza dough"],
        ["Stir the salsa.", "Make the dough into a circle.", "Make the filling."],
    )
    assert steps[0]["uses"] == ["salsa"] and not any(step["unclear"] for step in steps[:2])


def test_numbered_notes(v):
    steps = foods_in(
        v,
        ["1 egg"],
        ["Boil the egg (note 2).", "Peel. See note 1."],
        "1. Cold water helps.\n2. Seven minutes.",
    )
    assert [step["notes"] for step in steps] == ["2. Seven minutes.", "1. Cold water helps."]


def test_a_recipe_shows_only_what_it_says(ana, people):
    """No guesses, questions or remarks: what isn't certain is simply not there."""
    rid = new(ana, "Salmon", SALMON, [VAGUE])
    about = ana.get(f"/api/recipes/{rid}")["steps"][0]["about"]
    assert about == {"uses": [], "own": {}, "notes": ""}
    assert people["admin"].get("/api/tools")["counts"]["unclear"] >= 1  # but the tools can have AI look at it


# --- nutrition -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "said,number",
    [
        ({"proteinContent": "12 g"}, {"protein": 12}),
        ({"sodiumContent": "1,200 mg"}, {"sodium": 1200}),
        ({"sodiumContent": "1.2 g"}, {"sodium": 1200}),
        ({"fatContent": "12,5 g"}, {"fat": 12.5}),
        ({"calories": "1000 kJ"}, {"calories": 239.01}),
        ({"calories": "about 320 calories"}, {"calories": 320}),
        ({"fiberContent": "500mg"}, {"fiber": 0.5}),
        ({"fiberContent": ""}, {}),
        ({"fiberContent": "none"}, {}),
        ({"calories": 99999999}, {}),
        ({"protein": "20"}, {"protein": 20}),  # typed in the form
    ],
)
def test_reading_what_a_site_says(said, number):
    assert nutrition.numbers(said) == number


def test_estimate(ana):
    """200 g of flour, 100 g of sugar and 2 eggs for 4 people, by hand: (728 + 387 + 143) / 4 = 315 calories."""
    rid = new(ana, "Dough", ["200 g flour", "100 g sugar", "2 eggs", "salt", "1 cup water"], servings=4)
    facts = ana.get(f"/api/recipes/{rid}")["facts"]
    assert facts["source"] == "estimate" and facts["left_out"] == ["salt"] and facts["share"] == 1
    assert facts["facts"]["calories"] == 314 or facts["facts"]["calories"] == 315
    assert facts["facts"]["protein"] == pytest.approx((2 * 10.3 + 12.6) / 4, abs=0.1)
    assert facts["facts"]["cholesterol"] == 93


def test_no_estimate_from_too_little(ana):
    rid = new(ana, "Vague", ["1 tbsp oil", "some moonroot", "rice", "2 cups flumpet"], servings=2)
    facts = ana.get(f"/api/recipes/{rid}")["facts"]
    assert facts["source"] == "" and facts["facts"] == {} and "rice" in facts["left_out"]


def test_unknown_servings_arent_guessed(ana):
    """Then there are the numbers for all of it, unless the recipe says in other words how many it makes."""
    facts = ana.get(f"/api/recipes/{new(ana, 'Roast', ['3 lb beef chuck roast', '2 lb potatoes'])}")["facts"]
    assert facts["source"] == "" and facts["facts"] == {} and facts["low"] is None
    assert 2000 < facts["whole"]["calories"] < 4500
    rid = new(ana, "Little things", ["3 lb beef chuck roast"], yield_text="24 meatballs")
    facts = ana.get(f"/api/recipes/{rid}")["facts"]
    assert facts["people"] == 24 and facts["source"] == "estimate" and "24 meatballs" in facts["basis"]
    rid = new(ana, "Known", ["3 lb beef chuck roast"], servings=6)
    facts = ana.get(f"/api/recipes/{rid}")["facts"]
    assert facts["people"] is None and facts["low"] < facts["facts"]["calories"] < facts["high"]


def test_search_by_nutrition(ana, people):
    lean = new(
        ana,
        "Lean",
        ["1 lb chicken breast"],
        servings=2,
        nutrition={"proteinContent": "50 g", "calories": "270", "fiberContent": "0 g"},
    )
    beans = new(
        ana,
        "Beans",
        ["1 cup beans"],
        servings=2,
        nutrition={"proteinContent": "12 g", "calories": "200", "fiberContent": "11 g"},
    )
    unknown = new(ana, "Unknown", ["some moonroot"])
    mine = {lean, beans, unknown}  # other tests leave recipes behind
    find = lambda query: [r["id"] for r in ana.get("/api/recipes?" + query)["recipes"] if r["id"] in mine]
    assert find("min_protein=40") == [lean] and find("min_fiber=8") == [beans]
    assert set(find("max_calories=300")) == {lean, beans} and find("max_calories=250&min_protein=10") == [
        beans
    ]
    assert find("max_fiber=0") == [lean] and set(find("min_protein=nonsense")) == {lean, beans, unknown}
    assert find("sort=protein") == [lean, beans, unknown] and find("sort=calories") == [beans, lean, unknown]
    listed = ana.get("/api/recipes?sort=fiber")["recipes"][0]
    assert (listed["fiber"], listed["nutrition_source"]) == (11, "site")


def test_nutrition_typed_by_hand_and_exported(ana):
    rid = new(
        ana, "Mine", ["1 egg"], servings=1, nutrition={"calories": "120", "protein": "9", "by": "person"}
    )
    recipe = ana.get(f"/api/recipes/{rid}")
    assert recipe["facts"]["source"] == "person" and recipe["facts"]["facts"] == {
        "calories": 120,
        "protein": 9,
    }
    exported = next(one for one in ana.get("/api/export") if one["name"] == "Mine")
    assert exported["nutrition"] == {
        "@type": "NutritionInformation",
        "calories": "120",
        "proteinContent": "9",
    }


def test_the_table_of_foods_adds_up():
    """Carbohydrate, protein and fat have to make up the calories, except in alcohol and leavening."""
    table = nutrition._read_table()[0]
    with db.session() as con:
        foods = {row["name"] for row in con.execute("SELECT name FROM foods WHERE needs_review=0")}
    missing = foods - set(table) - {"water", "salt and pepper"}
    assert not {
        name for name in missing if name in Vocab(db.connect()).food_ids and name in _seed_foods()
    }, missing
    drinks = {
        "wine",
        "beer",
        "cider",
        "vodka",
        "sherry",
        "liqueur",
        "vermouth",
        "extract",
        "powder",
        "gum",
        "bran",
        "cocoa",
    }
    for name, (facts, _, _) in table.items():
        assert facts["saturated_fat"] <= facts["fat"], name
        assert facts["fat"] + facts["carbs"] + facts["protein"] <= 102, name
        most = 4 * facts["carbs"] + 4 * facts["protein"] + 9 * facts["fat"]
        least = most - 4 * facts["fiber"]  # nobody agrees on how much of the fiber counts
        special = (
            any(word in name for word in drinks)
            or facts["calories"] > most + 20
            or name in ("sweetener", "spirulina")
        )
        off = max(least - facts["calories"], facts["calories"] - most)
        assert special or off <= max(20, 0.18 * facts["calories"]), (name, least, most, facts)


def _seed_foods():
    """The names in the built-in dictionary."""
    from app import vocab

    names = set()
    for _, line in vocab._sections("vocab_seed.txt"):
        names |= {vocab.known_since(name)[0] for name, _ in vocab.split_foods(line.partition(":")[2])}
    return names


# --- upkeep --------------------------------------------------------------------------------------


def test_everything_can_be_worked_out_again(ana):
    """Wipe what is worked out from the text, and it comes back the same."""
    rid = new(ana, "Taco salmon", SALMON, [VAGUE], servings=4, tags=["dinner"], hidden_tags=["garlic"])
    before = ana.get(f"/api/recipes/{rid}")
    with db.session() as con:
        con.execute(
            "UPDATE ingredients SET food_id=NULL, name='', qty=NULL WHERE recipe_id=? AND part=''", (rid,)
        )
        con.execute("DELETE FROM ingredients WHERE recipe_id=? AND part<>''", (rid,))
        con.execute("DELETE FROM recipe_tags WHERE recipe_id=? AND source='auto'", (rid,))
        con.execute("DELETE FROM nutrition WHERE recipe_id=?", (rid,))
        con.execute("DELETE FROM recipe_fts WHERE rowid=?", (rid,))
        con.execute("UPDATE recipes SET unclear=0 WHERE id=?", (rid,))
        first = upkeep.rebuild(con)
        assert first["changed"] >= 1
        assert upkeep.rebuild(con)["changed"] == 0  # nothing left to do
    assert ana.get(f"/api/recipes/{rid}") == before
    assert "garlic" not in tags_of(ana, rid) and ana.get("/api/recipes?q=chipotle")["total"] == 1


def test_earlier_versions(ana, people):
    rid = new(
        ana, "First", ["For the base:", "1 egg"], ["Fry."], notes="n", tags=["quick"], servings=2, author="Me"
    )
    ana("PUT", f"/api/recipes/{rid}", {"title": "Second", "ingredients": ["2 eggs"], "steps": ["Boil."]})
    kept = ana.get(f"/api/recipes/{rid}/versions")["versions"]
    assert len(kept) == 1 and kept[0]["data"]["title"] == "First" and kept[0]["name"] == "Ana"
    people["ben"].get(f"/api/recipes/{rid}/versions", 403)
    people["ben"]("POST", f"/api/recipes/{rid}/versions/{kept[0]['id']}", status=403)
    ana("POST", f"/api/recipes/{rid}/versions/999999", status=404)
    ana("POST", f"/api/recipes/{rid}/versions/{kept[0]['id']}")
    back = ana.get(f"/api/recipes/{rid}")
    assert (back["title"], back["notes"], back["servings"], back["author"]) == ("First", "n", 2, "Me")
    assert back["ingredients"][0]["section"] == "For the base" and "quick" in tags_of(ana, rid)
    assert [one["data"]["title"] for one in ana.get(f"/api/recipes/{rid}/versions")["versions"]] == [
        "Second",
        "First",
    ]
    for number in range(30):
        ana("PUT", f"/api/recipes/{rid}", {"title": f"T{number}", "steps": ["x"]})
    assert len(ana.get(f"/api/recipes/{rid}/versions")["versions"]) == upkeep.KEEP_VERSIONS


# --- suggestions while typing --------------------------------------------------------------------


@pytest.mark.parametrize(
    "line,typed,first",
    [
        ("2 lb chicken th", "chicken th", "chicken thighs"),
        ("2 cu", "cu", "cups"),
        ("1 tables", "tables", "tablespoon"),
        ("1/2 cup chopped cila", "cila", "cilantro"),
        ("salt + 2 tbsp but", "but", "butter"),
        ("olive oil or avo", "avo", "avocado"),
        ("boneless skinless chicken br", "boneless skinless chicken br", "chicken breast"),
        ("3 ", "", None),
        ("2 cups xyzzy", "xyzzy", None),
    ],
)
def test_completing_a_line(people, line, typed, first):
    from urllib.parse import quote

    got = people["guest"].get(f"/api/suggest?for=line&q={quote(line)}")
    assert (got["names"] or [None])[0] == first and (got["typed"] == typed or not got["names"])


def test_completing_titles_authors_and_the_search(ana, people):
    new(
        ana,
        "Grandma's 100% rye",
        ["1 cup rye flour"],
        author="Lee Park",
        source_name="Rye Weekly",
        tags=["baking"],
    )
    new(ana, "Secret rye", ["1 egg"], author="Lena", visibility="private")
    names = lambda kind, text, who=ana: who.get(f"/api/suggest?for={kind}&q={text}")["names"]
    assert names("recipe", "rye") == ["Secret rye", "Grandma's 100% rye"] and names("recipe", "ye") == []
    assert names("recipe", "rye", people["ben"]) == ["Grandma's 100% rye"]  # nobody else's private ones
    assert names("recipe", "%25") == [] and names("author", "le") == ["Lena", "Lee Park"]
    assert names("author", "park") == ["Lee Park"] and names("source", "rye") == ["Rye Weekly"]
    got = ana.get("/api/suggest?for=search&q=bak")
    assert got["tags"][0] == "baked" and "baking powder" in got["ingredients"]
    assert [recipe["title"] for recipe in ana.get("/api/suggest?for=search&q=grand")["recipes"]] == [
        "Grandma's 100% rye"
    ]


def test_nothing_is_lost_in_the_database(ana):
    """What is kept for a recipe is what was sent, word for word."""
    steps = [{"section": "A", "text": "x" * 4000}, {"section": "", "text": "½ ✓ “quoted” <b>"}]
    rid = new(ana, "Ünïcode — dish", ["½ cup crème fraîche", "1 tsp ñora pepper"], steps, notes="a\n\nb")
    with db.session() as con:
        kept = upkeep.as_data(con, rid)
        assert json.loads(con.execute("SELECT steps FROM recipes WHERE id=?", (rid,)).fetchone()[0]) == steps
    assert [line["text"] for line in kept["ingredients"]] == ["½ cup crème fraîche", "1 tsp ñora pepper"]
    assert kept["notes"] == "a\n\nb" and kept["title"] == "Ünïcode — dish"


def test_notes_counted_without_numbers(v):
    steps = foods_in(v, ["1 egg"], ["Boil it (note 2)."], "Cold water helps.\nSeven minutes.")
    assert steps[0]["notes"] == "Seven minutes."


@pytest.mark.parametrize(
    "said,name,number",
    [
        ("1.2 g", "sodium", 1200),
        ("500 mg", "fat", 0.5),
        ("1000 kJ", "calories", 239.01),
        ("1.2.3", "fat", None),
    ],
)
def test_other_units_on_a_site(said, name, number):
    keys = {"sodium": "sodiumContent", "fat": "fatContent", "calories": "calories"}
    assert nutrition.numbers({keys[name]: said}).get(name) == number


def test_no_bake_isnt_baked(v):
    steps = [
        {"text": "Bake nothing: press the crumbs into the pan and chill. Bake at 350 only for a crisp base."}
    ]
    ids = upkeep.automatic_tags(v, [], "No-bake cheesecake", steps, None)
    names = {v.tags[tag]["name"] for tag in ids}
    assert "no-bake" in names and "baked" not in names


CAKE = ["Cake:", "2 cups flour", "1 1/2 cups sugar", "2 tsp baking powder", "2 eggs", "1 cup milk"]
CAKE += [
    "1/2 cup vegetable oil",
    "1 tsp vanilla extract",
    "Frosting:",
    "1 cup butter",
    "4 cups powdered sugar",
]
CAKE += ["2 tbsp milk", "1 tsp vanilla extract"]
STIR_FRY = [
    "1 lb chicken breast",
    "2 tbsp cornstarch",
    "1 tbsp vegetable oil",
    "3 cups broccoli",
    "1 red bell pepper",
]
STIR_FRY += ["1/4 cup soy sauce", "2 tbsp honey", "1 tbsp sesame oil", "2 cloves garlic", "1 tsp ginger"]
STIR_FRY += ["Sesame seeds, for garnish"]
SOUP = [
    "2 tbsp olive oil",
    "1 onion",
    "2 carrots",
    "4 cloves garlic",
    "1 lb chicken thighs",
    "6 cups chicken broth",
]
SOUP += ["2 bay leaves", "1 tsp dried thyme", "8 oz egg noodles", "Fresh parsley, for garnish"]


@pytest.mark.parametrize(
    "lines,step,uses",
    [
        (CAKE, "For the frosting, beat the butter with the sugar, milk and vanilla.", "butter, powdered sugar, milk, vanilla extract"),
        (STIR_FRY, "Heat oil in a wok.", "vegetable oil"),
        (STIR_FRY, "Stir-fry the vegetables for 4 minutes.", "broccoli, bell pepper"),
        (SOUP, "Heat the oil. Add the vegetables.", "olive oil, onion, carrots"),
        (SOUP, "Add the garlic, stock, herbs and chicken.", "garlic, chicken thighs, chicken broth, bay leaves, thyme"),
        (SOUP, "Add the pasta and cook 6 minutes.", "egg noodles"),
        (["8 oz pasta", "2 cups water", "1 cup mozzarella"], "Put everything except the cheese in a pot.", "pasta, water"),
        (["1 can crushed tomatoes", "2 tbsp tomato paste", "1 tsp basil"], "Add the tomatoes, paste and basil.", "crushed tomatoes, basil"),
    ],
)  # fmt: skip
def test_what_a_step_is_about(v, lines, step, uses):
    assert foods_in(v, lines, [step])[0]["uses"] == uses.split(", ")


# --- reading amounts for an estimate -------------------------------------------------------------


@pytest.mark.parametrize(
    "line,calories",
    [
        ("2 cups cooked brown rice", 480),
        ("1 cup brown rice", 697),
        ("8 oz pasta, cooked and drained", 841),
        ("2 cups cooked pasta", 442),
        ("1 lb dried black beans", 1547),
        ("1 (15 oz) can black beans, drained", 387),
        ("3 egg yolks", 164),
        ("1 egg white", 17),
        ("1 cup skim milk", 83),
        ("1 cup whole milk", 149),
        ("1 lb 95% lean ground beef", 621),
        ("1 lb 80/20 ground beef", 1152),
        ("1/2 cup light mayonnaise", 262),
        ("1 cup light coconut milk", 142),
        ("8 small flour tortillas", 685),
        ("1 large onion", 59),
        ("1 small onion", 29),
        ("zest of 1 orange", 3),
        ("2 quarts vegetable oil, for frying", 972),
        ("1 baguette", 718),
        ("1 package cream cheese", 791),
        ("1 sheet puff pastry", 1348),
        ("1 head cauliflower", 150),
        ("chicken seasoning, 1 tsp", 8),
        ("Flour - 2 cups (240 g)", 874),
        ("4 duck breasts", 3370),
    ],
)
def test_calories_of_a_line(v, line, calories):
    items = [upkeep.with_aisle(v, item) for item in parse_block([line], v)]
    facts, share, left_out = nutrition.estimate(items, 1)
    assert share == 1 and not left_out and facts["calories"] == pytest.approx(calories, abs=3)


def test_salt_that_isnt_there(v):
    sodium = lambda line: nutrition.estimate([upkeep.with_aisle(v, i) for i in parse_block([line], v)], 1)[0][
        "sodium"
    ]
    assert sodium("4 cups low-sodium chicken broth") < 0.2 * sodium("4 cups chicken broth")
    assert sodium("1 can black beans, drained and rinsed") == pytest.approx(
        0.6 * sodium("1 can black beans"), abs=2
    )
    assert sodium("1/4 cup reduced-sodium soy sauce") < 0.7 * sodium("1/4 cup soy sauce")
    assert sodium("1 cup unsalted butter") < 0.1 * sodium("1 cup butter")
    assert sodium("2 tbsp salt, for the pasta water") < 0.1 * sodium("2 tbsp salt")


def test_toppings_without_an_amount_dont_stop_an_estimate(v):
    """They used to: a recipe with a list of optional toppings had no nutrition at all."""
    lines = [
        "1 lb chicken breast",
        "8 small flour tortillas",
        "Toppings:",
        "sour cream",
        "salsa",
        "avocado, optional",
    ]
    items = [upkeep.with_aisle(v, item) for item in parse_block(lines, v)]
    facts, share, left_out = nutrition.estimate(items, 4)
    assert share == 1 and facts["calories"] == 307 and left_out == ["sour cream", "salsa", "avocado"]


REAL = json.loads((ROOT / "tests" / "fixtures" / "published.json").read_text("utf-8"))


@pytest.mark.parametrize("title,servings,lines,published", REAL, ids=[one[0] for one in REAL])
def test_against_published_nutrition(v, title, servings, lines, published):
    """Recipes of real sites, half of them calculated by the USDA. An estimate has to be in the neighborhood."""
    items = [upkeep.with_aisle(v, food) for item in parse_block(lines, v) for food in every_food([item])]
    facts, share, _ = nutrition.estimate(items, servings)
    assert share >= 0.9
    assert facts["calories"] == pytest.approx(published["calories"], rel=0.21), facts
    if "protein" in published:
        assert facts["protein"] == pytest.approx(published["protein"], rel=0.2, abs=1.5), facts


# --- lines from real pages that went wrong once ------------------------------------------------------


@pytest.mark.parametrize(
    "line, qty, qty_max, unit, food",
    [
        ("2-21/2 pounds beef stew meat (cut into cubes)", 2, 2.5, "lb", "stew meat"),
        ("11/2 cups flour", 1.5, None, "cup", "all-purpose flour"),
        ("22 ozs pumpkin", 22, None, "oz", "pumpkin"),
        ("100 gm Lurpak salted butter", 100, None, "g", "butter"),
        ("6 TB butter", 6, None, "tbsp", "butter"),
        ("2 tablespoos chili powder", 2, None, "tbsp", "chili powder"),
        ("2 x 400 g / 14 oz can of chickpeas", 2, None, "can", "chickpeas"),
        ("1 x 14 fl oz tin coconut milk", 1, None, "can", "coconut milk"),
        ("One 15-ounce can cannellini beans", 1, None, "can", "cannellini beans"),
        ("1, 14 oz can of sweetened condensed milk", 1, None, "can", "sweetened condensed milk"),
        ("1 3 lb pork shoulder (boneless)", 1, None, "", "pork shoulder"),
        ("2 x 7g sachets dried yeast", 2, None, "package", "yeast"),
        ("3 cups* sweet rice flour", 3, None, "cup", "sweet rice flour"),
        ("1/2-3/4 cup sugar", 0.5, 0.75, "cup", "sugar"),
        ("1 large red, yellow, or orange bell pepper", 1, None, "", "bell pepper"),
        ("½ cup shredded red and green cabbage", 0.5, None, "cup", "cabbage"),
        ("8 tablespoons Butter at room temp", 8, None, "tbsp", "butter"),
        ("Scant 2 cups chicken broth", 2, None, "cup", "chicken broth"),
        ("2 tbsp no salt added tomato paste", 2, None, "tbsp", "tomato paste"),
        ("1 breaded chicken fillet", 1, None, "", "chicken breast"),
        ("1/4 cup pineapple juice", 0.25, None, "cup", "pineapple juice"),
        ("2 packages ground Portuguese linguica", 2, None, "package", "linguica"),
    ],
)
def test_lines_as_sites_write_them(v, line, qty, qty_max, unit, food):
    item = parse_block([line], v)[0]
    assert (item["qty"], item["qty_max"], item["unit"], item["food"]) == (qty, qty_max, unit, food)


def test_headings_without_a_colon(v):
    lines = [
        "2 eggs",
        "For the custard",
        "1 cup milk",
        "Topping",
        "1 cup cream",
        "For garnish: mint",
        "Glaze",
    ]
    rows = [(item["section"], item["original"]) for item in parse_block(lines, v)]
    assert rows == [
        ("", "2 eggs"),
        ("For the custard", "1 cup milk"),
        ("Topping", "1 cup cream"),
        ("Topping", "For garnish: mint"),
        ("Topping", "Glaze"),  # nothing follows, so it can be the food
    ]
    # A heading among imported lines holds until the import names another group
    imported = [{"section": "", "text": text} for text in ("For the sauce:", "1 cup milk", "2 eggs")]
    assert {item["section"] for item in parse_block(imported, v)} == {"For the sauce"}


def test_too_general_to_learn(v):
    for name in ("sauce", "seasoning", "room", "red", "greens", "to serve"):
        assert v.new_tag(name) is None, name
    assert v.new_tag("cupuacu") == "cupuacu"


def test_weights_nobody_can_know(v):
    weigh = lambda line: next(nutrition.lines(nutrition.with_aisles(v, parse_block([line], v))))["grams"]
    assert weigh("600 tomatoes") is None and weigh("17.3 puff pastry") is None
    assert weigh("6 leaves napa cabbage") == 90 and weigh("12 pineapple rings") == 672
    assert weigh("2 onions") == 220


def test_numbers_for_the_whole_pan():
    of = lambda calories: {"calories": calories, "fat": calories / 20}
    fix = nutrition._for_one_serving
    assert fix(of(3720), 650, 6) == {"calories": 620, "fat": 31} == fix(of(3720), None, 6)
    assert fix(of(1700), 961, 2) == of(1700)  # a large plate
    assert fix(of(87424), None, 25) is None
    assert nutrition._with_calories({"calories": 500, "fat": 20}, 250, True) == {"calories": 250, "fat": 10}
    assert nutrition._with_calories({"calories": 184, "fat": 9}, 1, True)["calories"] == 184
    assert nutrition.numbers({"Energy": "2322kj (554Kcal)", "Total Fat": "23 g"}) == {
        "calories": 554,
        "fat": 23,
    }


def _uses(v, lines, *steps):
    items = parse_block(lines, v)
    explained = explain([{"section": "", "text": text} for text in steps], items)
    return [[items[place]["food"] for place in step["uses"]] for step in explained]


def test_steps_in_the_words_of_the_recipe(v):
    lines = [
        "2 tbsp butter",
        "1 tbsp treacle",
        "juice of 1 lemon",
        "2 tsp baking powder",
        "1 cup heavy cream",
    ]
    assert _uses(v, lines, "Melt the butter and treacle", "Add the lemon juice") == [
        ["butter", "molasses"],
        ["lemon"],
    ]
    # Words that look like an ingredient
    assert _uses(v, lines, "Line two baking sheets", "Cream the butter until pale") == [[], ["butter"]]
    assert _uses(v, lines, "Stir the butter until all ingredients are just combined") == [["butter"]]
    assert _uses(v, lines, "Combine all ingredients")[0] == [
        "butter",
        "molasses",
        "lemon",
        "baking powder",
        "heavy cream",
    ]


def test_vanilla_of_the_right_part(v):
    lines = [
        "Cookies:",
        "2 eggs",
        "1 cup milk",
        "1 tsp vanilla",
        "Icing:",
        "2 cups powdered sugar",
        "½ tsp vanilla",
    ]
    items = parse_block(lines, v)
    steps = [
        {"section": "", "text": text}
        for text in ("Beat the eggs, milk and vanilla.", "Mix the powdered sugar with the vanilla.")
    ]
    assert [step["uses"] for step in explain(steps, items)] == [[0, 1, 2], [3, 4]]


def test_the_rest_of_one_part(v):
    lines = ["Meat:", "2 lb chuck roast", "1 onion", "1 tbsp cumin", "Rice:", "1 cup rice", "1 tbsp butter"]
    items = parse_block(lines, v)
    steps = [
        {"section": "", "text": text}
        for text in ("Brown the meat.", "Add the remaining ingredients to the onion.")
    ]
    assert [step["uses"] for step in explain(steps, items)] == [[0], [1, 2]]


def test_a_sprinkle_is_an_amount(v):
    item = parse_block(["Cumin, a sprinkle"], v)[0]
    assert item["food"] == "cumin" and item["more"] == []


def test_a_changed_name_reaches_every_recipe_it_should(people):
    """Only the recipes that a change can matter to are read again. That has to give the same as reading all of them."""
    boss, made = people["admin"], []
    for title, lines in {
        "Names one": ["2 cups quillberries", "1 cup milk"],
        "Names two": ["1 tbsp dried quillberries, chopped", "salt"],
        "Names three": ["1 lb glimmerroot", "1 cup milk"],
    }.items():
        made.append(
            boss("POST", "/api/recipes", {"title": title, "ingredients": lines, "steps": ["Cook."]})["id"]
        )

    def left():
        """How many recipes a full reading would still change."""
        with db.session() as con:
            return upkeep.rebuild(con)["changed"]

    left()
    names = lambda rid: [line["food"] for line in boss.get(f"/api/recipes/{rid}")["ingredients"]]
    boss(
        "POST",
        "/api/names/food",
        {"name": "moonberries", "aisle": "Produce", "tag": "fruit", "aliases": ["quillberry"]},
    )
    assert names(made[0])[0] == names(made[1])[0] == "moonberries" and left() == 0
    food = next(one for one in boss.get("/api/names")["foods"] if one["name"] == "moonberries")
    boss(
        "POST",
        "/api/names/food",
        {"id": food["id"], "name": "moon fruit", "aisle": "Produce", "tag": "berry"},
    )
    assert names(made[0])[0] == "moon fruit" and left() == 0
    boss("POST", "/api/names/alias", {"text": "glimmerroot", "food": "moon fruit"})
    assert names(made[2])[0] == "moon fruit" and left() == 0
    boss("DELETE", f"/api/names/food/{food['id']}")
    assert "moon fruit" not in names(made[0]) + names(made[2]) and left() == 0
    for rid in made:
        boss("DELETE", f"/api/recipes/{rid}")
