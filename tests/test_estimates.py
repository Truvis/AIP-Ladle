"""How close an estimate of nutrition is, what it can't know, and when a site's own numbers can't be right."""

import pytest
from test_tools import boss  # noqa: F401  (a fixture)

from app import db, nutrition, portions
from app.ingredients import parse_block
from app.vocab import Vocab


def reckon(lines, servings=1, steps=()):
    """What nutrition.reckon() makes of some lines of text."""
    with db.session() as con:
        vocab = Vocab(con)
        items = nutrition.with_aisles(vocab, parse_block(list(lines), vocab))
        method = nutrition.Method([{"text": step} for step in steps])
        return nutrition.reckon(items, servings, method) | {
            "grams": [line["grams"] for line in nutrition.lines(items, servings, method)]
        }


@pytest.mark.parametrize(
    "line, grams",
    [
        ("1 wild salmon, about 1½ lbs", 680),
        ("4 salmon fillets, 6 oz each", 680),
        ("2 medium sweet potatoes, about 1 pound total", 454),
        ("2 chicken breasts, 200 g each", 400),
        ("3 to 4 (1 pound) boneless skinless chicken breasts", 454),
        ("2 (8 oz) chicken breasts", 454),
        ("1 pound steak, cut in 2 oz pieces", 454),
        ("2 thin slices lemon", 16),
        ("1 cauliflower, broken into florets", 600),
        ("1 pineapple, cut into chunks", 900),
        ("20 carrot sticks", 183),
        ("12 basil leaves", 6),
        ("1 package refrigerated pie crust", 400),
    ],
)
def test_what_a_line_weighs(server, line, grams):
    assert reckon([line])["grams"][0] == pytest.approx(grams, rel=0.03)


def test_kinds_that_are_something_else(server):
    """Vegan cheese has no cholesterol and hardly any protein, and gelatin with a flavor is mostly sugar."""
    for line in (
        "1 cup vegan shredded cheddar cheese",
        "8 oz dairy-free cream cheese",
        "2 cups plant-based milk",
    ):
        assert reckon([line])["facts"]["cholesterol"] == 0, line
    assert reckon(["1 cup cheddar, shredded"])["facts"]["cholesterol"] > 50
    dessert, plain = (reckon([f"1 (3 oz) package {kind}"])["facts"] for kind in ("lime gelatin", "gelatin"))
    assert dessert["sugar"] > 60 and plain["sugar"] == 0
    light, full = (
        reckon([f"1 cup {kind}"])["facts"]["fat"] for kind in ("light coconut milk", "coconut milk")
    )
    assert light < full / 2
    assert reckon(["1 cup coconut milk (full fat or light)"])["facts"]["fat"] == full


def test_what_does_not_end_up_on_the_plate(server):
    """Alcohol cooks off, most of the oil stays in the pan, and the salt in the water."""
    wine = ["1 cup red wine"]
    raw = reckon(wine, 1, ["Pour the wine and drink it."])["facts"]["calories"]
    short = reckon(wine, 1, ["Add the wine and simmer for 15 minutes."])["facts"]["calories"]
    long = reckon(wine, 1, ["Add the wine.", "Braise in the oven for 2 1/2 hours."])["facts"]["calories"]
    assert raw == reckon(wine)["facts"]["calories"] and raw * 0.35 < short < raw * 0.6 and long < raw * 0.25
    assert (
        reckon(["1 cup milk"], 1, ["Simmer the milk for 2 hours."])["facts"]
        == reckon(["1 cup milk"])["facts"]
    )

    oil = ["2 cups vegetable oil", "10 bananas"]
    fried = reckon(oil, 10, ["Deep-fry the bananas in batches."])["facts"]["fat"]
    assert fried < 10 < reckon(oil, 10, ["Mix."])["facts"]["fat"]

    salt = ["2 tbsp salt", "1 lb pasta"]
    water = reckon(salt, 4, ["Cook the pasta in a large pot of boiling salted water."])["facts"]["sodium"]
    rubbed = reckon(salt, 4, ["Boil the pasta in water.", "Season with the salt."])["facts"]["sodium"]
    assert water < 300 < 2000 < rubbed


def test_how_sure_it_is(server):
    """A range around the calories, smaller when things are weighed, and the main ingredients that couldn't be counted."""
    weighed, counted = reckon(["500 g potatoes", "100 g butter"], 2), reckon(
        ["3 potatoes", "1 stick butter"], 2
    )
    for found in (weighed, counted):
        assert found["low"] < found["facts"]["calories"] < found["high"]
    width = [(one["high"] - one["low"]) / one["facts"]["calories"] for one in (weighed, counted)]
    assert width[0] < width[1] < 1
    lines = ["1 lb apples", "1/2 cup sugar", "1 tsp cinnamon", "2 tbsp butter", "1 recipe unheardof dough"]
    missing = reckon(lines, 4)
    assert missing["facts"] is None and missing["missing"] == [
        "unheardof dough"
    ]  # no number beats a wrong one
    little = reckon([*lines[:-1], "1 tsp unheardof dust"], 4)
    assert little["missing"] == [] and little["facts"]["calories"] > 100
    whole = reckon(lines[:-1], None)  # without servings there is only what all of it has
    assert whole["facts"] is None and whole["whole"]["calories"] == pytest.approx(
        4 * little["facts"]["calories"], abs=3
    )


def test_a_site_that_is_wrong(boss):  # noqa: F811
    """Its numbers stay, with a warning, unless they can't be true at all. One press uses the ingredients instead."""
    body = {
        "title": "Flat bread",
        "servings": 4,
        "ingredients": ["500 g all-purpose flour", "50 g olive oil", "1 tsp salt"],
        "steps": ["Bake it."],
    }

    def saved(calories):
        """A recipe whose site says so many calories."""
        said = {"calories": f"{calories} kcal", "fatContent": "3 g", "proteinContent": "4 g"}
        return boss("POST", "/api/recipes", {**body, "title": f"Flat bread {calories}", "nutrition": said})[
            "id"
        ]

    fine, low, high, silly = (saved(calories) for calories in (600, 150, 1400, 2))
    facts = {rid: boss.get(f"/api/recipes/{rid}")["facts"] for rid in (fine, low, high, silly)}
    assert facts[fine]["counted"] is None and facts[fine]["source"] == "site"
    assert facts[low]["counted"] == facts[high]["counted"] == pytest.approx(565, abs=25)
    assert facts[silly]["source"] == "estimate" and facts[silly]["facts"]["calories"] > 500

    listed = boss.get("/api/tools/gaps/odd_nutrition")
    assert {recipe["id"]: recipe["cause"] for recipe in listed["recipes"]} == {
        low: "site_low",
        high: "site_high",
    }
    assert {one["id"] for one in boss.get("/api/recipes?gap=odd_nutrition")["recipes"]} == {low, high}
    values = {"values": [{"id": low}, {"id": high}, {"id": fine}]}
    assert boss("POST", "/api/tools/gaps/odd_nutrition", values)["changed"] == 2
    assert boss.get(f"/api/recipes/{low}")["facts"]["source"] == "estimate"
    assert boss.get("/api/tools/gaps/odd_nutrition")["total"] == 0
    boss("PUT", f"/api/recipes/{low}/nutrition", {"use": "site"})  # and back again
    assert boss.get(f"/api/recipes/{low}")["facts"]["facts"]["calories"] == 150


def test_no_numbers_says_why(boss):  # noqa: F811
    """A number that can't be right isn't shown. The page and Tools say what is missing."""
    lines = ["1 lb apples", "1/2 cup sugar", "1 tsp cinnamon", "2 tbsp butter", "1 recipe unheardof dough"]
    body = {"title": "Apple pie", "servings": 4, "ingredients": lines, "steps": ["Bake it."]}
    rid = boss("POST", "/api/recipes", body)["id"]
    facts = boss.get(f"/api/recipes/{rid}")["facts"]
    assert facts["source"] == "" and facts["facts"] == {} and facts["whole"] is None
    assert facts["missing"] == ["unheardof dough"]
    listed = boss.get("/api/tools/gaps/no_nutrition")
    assert [one["detail"] for one in listed["recipes"] if one["id"] == rid] == [
        "Can’t be counted: unheardof dough"
    ]

    body = {"title": "Apple pot", "servings": None, "ingredients": lines[:-1], "steps": ["Cook it."]}
    rid = boss("POST", "/api/recipes", body)["id"]
    facts = boss.get(f"/api/recipes/{rid}")["facts"]
    assert facts["source"] == "" and facts["facts"] == {} and 700 < facts["whole"]["calories"] < 1100
    causes = {one["id"]: one["cause"] for one in boss.get("/api/tools/gaps/no_nutrition")["recipes"]}
    assert causes[rid] == "no_servings"
    told = {one["id"]: one for one in boss.get("/api/tools/gaps/no_servings")["recipes"]}
    assert told[rid]["suggest"] is None and "weighs about" in told[rid]["from"]
    assert rid not in {one["id"] for one in boss.get("/api/recipes?max_calories=5000")["recipes"]}


def test_what_isnt_counted(server):
    """Salt to taste and toppings without an amount are left out and named, not guessed."""
    lines = ["1 lb potatoes", "2 tbsp butter", "4 eggs", "1 lb carrots", "1 cup milk"]
    plain, salted = reckon(lines, 4), reckon([*lines, "salt to taste", "sour cream, for serving"], 4)
    assert salted["facts"] == plain["facts"] and salted["left_out"] == ["salt", "sour cream"]
    assert reckon(["2 lb potatoes", "3 quarts water", "salt for the water"], 4)["left_out"] == []
    assert reckon(["17.3 puff pastry", "4 apples"], 8)["facts"] is None
    # Several on one line: only the first would count
    assert reckon([*lines, "5 tbsp curry powder 1 tsp turmeric"], 4)["facts"] is None
    for fine in (
        "2 cups spinach, about 1 lb total",
        "1 cup milk or 8 oz cream",
        "1 14 oz can tomatoes",
    ):
        assert reckon([*lines, fine], 4)["facts"], fine


@pytest.mark.parametrize(
    "number, title, texts, steps, lines",
    [
        (4, "Chili", ["Serves 4, with leftovers."], [], []),
        (6, "Chili", ["", "Enough for six people."], [], []),
        (8, "Dough", ["Makes 8 servings"], [], []),
        (4, "Ramen", [], ["Cook it.", "Divide the noodles among four bowls."], []),
        (2, "Toast", [], ["Divide between two plates."], []),
        (4, "Apple pork", [], [], ["4 pork chops", "1 apple"]),
        (6, "Burgers", [], [], ["6 hamburger buns", "1 lb ground beef"]),
        (24, "Little cookies", ["24 cookies"], [], []),
        # And what says nothing
        (None, "Chili", ["Serves 4. Serves 6 as a side."], [], []),
        (None, "Chili", ["Serve with 3 lemons.", "It serves 2 cups"], [], []),
        (None, "Marble cake", [], ["Divide the batter between two bowls."], []),
        (None, "Pork stew", [], [], ["4 pork chops"]),
        (None, "Chops", [], [], ["4 pork chops", "3 burger buns"]),
        (None, "Chops", [], [], ["2 to 4 pork chops"]),
        (None, "Ham", ["Ready in 30 minutes, from 4 to 6."], ["Heat 2 cups of water."], ["1 lb ham"]),
        (None, "", [None, ""], [""], []),
    ],
)
def test_servings_in_other_words(server, number, title, texts, steps, lines):
    """For how many a recipe is, when its words or its pork chops say so."""
    makes = texts[0] if texts and texts[0] and "cookies" in texts[0] else ""
    with db.session() as con:
        vocab = Vocab(con)
        items = nutrition.with_aisles(vocab, parse_block(lines, vocab))
        found = portions.servings(
            title, texts, [{"text": step} for step in steps], list(nutrition.lines(items)), makes
        )
    assert found[0] == number and bool(found[1]) == bool(number)


def test_time_in_other_words():
    assert portions.minutes("Soup", ["Ready in just 30 minutes!", None])[0] == 30
    assert portions.minutes("Soup", ["Ready in 30 minutes.", "Done in 45 minutes"]) == (None, "")
    assert portions.minutes("Soup", ["Simmer for 30 minutes."]) == (None, "")


def test_servings_from_the_text_say_so(boss):  # noqa: F811
    """One serving is worked out with them, the recipe itself stays as it is, and the page names the words."""
    body = {
        "title": "Apple pork",
        "servings": None,
        "ingredients": ["4 pork chops", "2 apples", "2 tbsp butter"],
        "steps": ["Fry it."],
    }
    rid = boss("POST", "/api/recipes", body)["id"]
    recipe = boss.get(f"/api/recipes/{rid}")
    assert recipe["servings"] is None and recipe["facts"]["people"] == 4
    assert "4 pork chops" in recipe["facts"]["basis"] and recipe["facts"]["source"] == "estimate"
