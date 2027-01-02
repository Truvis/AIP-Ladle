"""Whether what was read from a page can be right: app/sense.py, and the same kind of doubt in nutrition.py and dishes.py.

Every example here is from a real page.
"""

import pytest
from conftest import ROOT

from app import db, dishes, gaps, importer, nutrition, sense, upkeep, vocab
from app.text import servings


@pytest.mark.parametrize(
    "number, said, title, serves, text",
    [
        (1, "1 loaf", "Banana Bread", 10, "1 loaf, about 10 slices"),
        (2, "2 loaves", "Sourdough", 20, "2 loaves, about 20 slices"),
        (1, "1 9-inch pie", "Pecan Pie", 8, "1 9-inch pie, about 8 slices"),
        (1, "one 8 x 8 pan", "Brownies", 12, "one 8 x 8 pan, about 12 slices"),
        (1, "1 cake", "Mug Cake", 1, "1 cake"),
        (1, "1 cake", "Chocolate Cake", 12, "1 cake, about 12 slices"),
        (1, "1 loaf", "Vanilla Ice Cream", 1, "1 loaf"),
        (1, "1 pizza", "Margherita", 3, "1 pizza, about 3 servings"),
        (12, "12 cupcakes", "Cupcakes", 12, "12 cupcakes"),
        (2, "2 cups", "Ranch Dressing", None, "2 cups"),
        (6, "6 cups", "Lentil Soup", 6, "6 cups"),
        (2, "2 cups", "Hot Chocolate", 2, "2 cups"),
        (48, "48 tablespoons", "Pesto", None, "48 tablespoons"),
        (
            1,
            "1 loaf (8 servings)",
            "Meatloaf",
            1,
            "1 loaf (8 servings)",
        ),  # it says servings, so it is left alone
        (4, "4 servings", "Stew", 4, "4 servings"),
        (None, "", "Stew", None, ""),
    ],
)
def test_how_many_it_serves(number, said, title, serves, text):
    """What a recipe makes isn't always for how many it is."""
    assert sense.servings_of(number, said, title) == (serves, text)


def rows(*texts, section=""):
    """Lines as the readers give them."""
    return [{"section": section, "text": text} for text in texts]


def test_a_list_in_two_measures_is_there_once():
    """Pages that switch between cups and grams have both lists in their code."""
    cups = rows("2 cups flour", "1 cup sugar", "3 eggs")
    grams = rows("480 ml flour", "240 ml sugar", "3 eggs")
    assert sense.without_copies(cups + grams) == cups
    assert sense.without_copies(cups + grams + cups) == cups


def test_what_is_there_twice_on_purpose_stays():
    """Salt and pepper for the meat, and again for the sauce."""
    twice = rows("1 tsp salt", "1 tsp pepper", "1 tsp salt", "1 tsp pepper")
    assert sense.without_copies(twice) == twice
    parts = rows("1 cup sugar", "2 eggs", "1 tsp salt", section="Cake") + rows(
        "1 cup sugar", "2 eggs", "1 tsp salt", section="Icing"
    )
    assert sense.without_copies(parts) == parts


def test_steps_without_the_page_around_them():
    """Buttons, the newsletter, labels, and a method that is there for phones and for larger screens."""
    method = rows("Preheat the oven to 350°F.", "Mix everything.", "Bake for 30 minutes.")
    assert sense.steps_only(rows("Love 517 Share Tweet") + method) == method
    assert sense.steps_only(method + rows("Subscribe to our newsletter for more recipes")) == method
    assert sense.steps_only(method + method) == method
    assert sense.steps_only(method + rows("Recipes", "Winter", "Breakfast", "Small pot")) == method
    short = rows("Boil the pasta.", "Drain.", "Enjoy!")
    assert sense.steps_only(short) == short
    assert sense.steps_only(rows("Filed under: dinner")) == rows(
        "Filed under: dinner"
    )  # never nothing at all


def test_notes_are_about_the_food():
    """Requests for a review go, and what is useful stays."""
    notes = "Keeps for 3 days in the fridge. Please leave a star rating below! Freezes well.\nThis post has affiliate links."
    assert sense.notes_only(notes) == "Keeps for 3 days in the fridge. Freezes well."
    assert sense.notes_only("Use a deep pan (affiliate link).") == "Use a deep pan."


def test_numbers_that_cannot_be():
    """A site that gives sodium in grams, and one whose calories are those of something else."""
    facts = nutrition.numbers(
        {"calories": "300", "sodium": "650 g", "fat": "10 g", "carbs": "30 g", "protein": "12 g"}
    )
    assert facts["sodium"] == 650
    assert facts["calories"] == 300
    wrong = nutrition.numbers({"calories": "100", "fat": "30 g", "carbs": "40 g", "protein": "20 g"})
    assert wrong["calories"] == 510
    wine = nutrition.numbers({"calories": "220", "fat": "0 g", "carbs": "5 g", "protein": "0 g"})
    assert wine["calories"] == 220  # alcohol has calories that are none of the three


def saved(people, **data):
    """The id of a new recipe."""
    lines = [{"text": text} for text in data.pop("lines")]
    data = {"steps": [{"text": "Mix it all."}], "ingredients": lines, **data}
    return people["admin"]("POST", "/api/recipes", data)["id"]


def test_oil_for_frying_is_not_eaten(people):
    """A cup and a half of oil for two is for the pan, whether or not the line says so."""
    much = saved(people, title="Sense chips", servings=2, lines=["1 1/2 cups vegetable oil", "1 lb potatoes"])
    little = saved(
        people, title="Sense potatoes", servings=2, lines=["2 tbsp vegetable oil", "1 lb potatoes"]
    )
    with db.session() as con:
        fat = [nutrition.read(con, rid)["facts"]["fat"] for rid in (much, little)]
    assert fat[0] < 60
    assert 10 < fat[1] < 20


def test_servings_that_look_wrong_are_found_and_changed(people):
    """A whole cake as one serving is in the list under Tools, until somebody says for how many it is."""
    boss, address = people["admin"], "/api/tools/gaps/odd_servings"
    cake = saved(
        people, title="Sense cake", servings=1, lines=["4 cups flour", "3 cups sugar", "2 cups butter"]
    )
    soup = saved(people, title="Sense soup", servings=4, lines=["4 cups milk"])
    rows = {row["id"]: row for row in boss("GET", address)["recipes"]}
    assert cake in rows and soup not in rows
    assert rows[cake]["cause"] == "too_few" and "Serves 1 now" in rows[cake]["detail"]
    assert boss("POST", address, {"values": [{"id": cake, "value": 12}]}) == {"changed": 1}
    assert boss("GET", f"/api/recipes/{cake}")["servings"] == 12
    assert cake not in [row["id"] for row in boss("GET", address)["recipes"]]
    assert cake not in [
        row["id"] for row in boss("GET", "/api/recipes?gap=odd_servings&limit=100")["recipes"]
    ]


def test_a_dressing_among_the_salads_is_also_a_sauce():
    """Sites put a dressing with the salads, where nobody finds it who looks for a sauce."""
    assert "sauce" in dishes.suggest("Caesar Salad Dressing", {"salad": "course"}, [], 10)
    assert "sauce" not in dishes.suggest("Salad with Lemon Dressing and Nuts", {"salad": "course"}, [], 10)


def test_which_food_depends_on_how_much(people):
    """The same words are another thing from a can than from a spoon, which matters on a shopping list."""
    with db.session() as con:
        words = vocab.Vocab(con)
    food = lambda text, unit: words.food_for(text, unit)["name"]
    assert food("diced tomatoes", "can") == "canned tomatoes"
    assert food("diced tomatoes", "cup") == "tomatoes"
    assert food("fire-roasted diced tomatoes", "cup") == "canned tomatoes"
    assert food("ginger", "tsp") == "ground ginger"
    assert food("fresh ginger", "tsp") == "ginger"
    assert food("cloves", "tsp") == "ground cloves"
    assert food("whole cloves", "") == "whole cloves"
    assert food("peppers", "") == "bell pepper"
    assert food("black peppers", "") == "black pepper"
    assert food("vegetable oil to add to the flour", "tbsp") == "vegetable oil"


def test_every_cause_has_something_to_do():
    """Each cause under "Why" has a title and words, and a fix that the page knows.

    "edit" and "none" have no button: each recipe has a link to change it, or nothing is wrong.
    """
    page = (ROOT / "app/static/js/pages/gaps.js").read_text("utf-8")
    for name, (title, text, fix) in gaps.CAUSES.items():
        assert title and text.endswith("."), name
        assert fix == "edit" or f"'{fix}'" in page, (name, fix)


def test_what_stands_behind_a_measure():
    """ "3 cups (serves 6)" is for six. Another measure in the brackets says nothing about how many it is for."""
    for text, number in (
        ("5 cups (about 120 to 160 crackers)", 120),
        ("3 cups (serves 6)", 6),
        ("2 quarts (8 servings)", 8),
        ("750 g (about 20 pieces)", 20),
        ("2 cups (480 ml)", 2),
        ("2 cups (16 tablespoons)", 2),
        ("1 pound (450 - 500 g)", 1),
        ("1 loaf (12 slices)", 12),
    ):
        assert servings(text)[0] == number, text
    assert sense.servings_of(120, "5 cups (about 120 to 160 crackers)", "Crackers")[0] == 120
    assert sense.servings_of(2, "2 cups (480 ml)", "Ranch Dressing")[0] is None


def test_ingredients_in_groups():
    """Some sites publish a list for each part of the dish. Only the last of them used to arrive."""
    groups = [["2 eggs", "1 cup milk"], ["3 cups flour"], "1 tsp salt"]
    found = importer.from_schema({"name": "Cake", "recipeIngredient": groups}, "https://example.com/")
    assert [row["text"] for row in found["ingredients"]] == [
        "2 eggs",
        "1 cup milk",
        "3 cups flour",
        "1 tsp salt",
    ]


# --- lines that hold all that follow -------------------------------------------------------------

CAKE = [
    "1 cupcarrot juice",
    "2 cups (280 g) all purpose flour",
    "1/2 cup (65 g) almond meal",
    "1 tablespoonbaking powder",
    "3/4 cup(175 mL) cooking oil (like sunflower)",
    "1 lbs (450 g) carrots, grated",
    "2 cupcakes for decoration",
]
TANGLED = [" ".join(CAKE[place:])[:500] for place in range(len(CAKE))]


def test_swallowed_lines_are_taken_apart():
    """A page that never closes its items gives each line with everything behind it."""
    found = sense.untangle(TANGLED)
    assert found[0] == "1 cup carrot juice" and found[3] == "1 tablespoon baking powder"
    assert found[1:3] == CAKE[1:3] and found[5:] == CAKE[5:]


@pytest.mark.parametrize(
    "fine",
    [
        ["1 cup brown sugar", "sugar", "1 lb beef"],
        ["salt and pepper", "pepper"],
        ["2 cups flour", "2 cups flour", "1 egg"],
        ["Mix the eggs. Bake.", "Bake."],
        [],
        [""],
        ["", "", ""],
    ],
)
def test_other_lines_stay_as_they_are(fine):
    assert sense.untangle(fine) == fine


def test_swallowed_lines_in_the_library_are_repaired(people):
    """An earlier version saved them like that. Working everything out again repairs them, and keeps the old list."""
    boss = people["admin"]
    body = {"title": "Carrot cake", "ingredients": TANGLED, "steps": ["Bake it."], "servings": 12}
    typed = boss("POST", "/api/recipes", body)["id"]
    page = boss("POST", "/api/recipes", {**body, "title": "From a page", "details": {"read_by": ["jsonld"]}})[
        "id"
    ]
    with db.session() as con:
        for rid in (typed, page):
            upkeep.reread(con, rid)
    lines = lambda rid: [line["original"] for line in boss("GET", f"/api/recipes/{rid}")["ingredients"]]
    assert lines(page) == sense.untangle(TANGLED)
    assert lines(typed) == TANGLED  # somebody's own words are left alone
    versions = boss("GET", f"/api/recipes/{page}/versions")["versions"]
    assert versions[0]["why"] == "Put right what its page had wrong"
    for rid in (typed, page):
        boss("DELETE", f"/api/recipes/{rid}")
