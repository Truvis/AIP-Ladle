"""What the page shows under each step: the ingredients that this step uses, and no others."""

import pytest

from app import db, documents, importer, upkeep
from app.ingredients import parse_block, part_used
from app.steps import explain
from app.vocab import Vocab


@pytest.fixture(scope="module")
def v():
    """The dictionary."""
    db.init()
    with db.session() as con:
        yield Vocab(con)


SHRIMP = [
    "1 1/2 lb shrimp",
    "1/4 cup butter",
    "Salt",
    "Black pepper",
    "1 cauliflower",
    "5 cloves garlic",
    "1 lemon",
    "2 tbsp olive oil",
    "1 cup rice",
    "2 cups chicken broth",
]


def used(v, lines, *steps):
    """The foods under each step."""
    items = [upkeep.with_aisle(v, item) for item in parse_block(lines, v)]
    told = explain([{"section": "", "text": step} for step in steps], items)
    return [{items[place]["food"] for place in step["uses"]} for step in told]


@pytest.mark.parametrize(
    "step,foods",
    [
        (
            "To make the garlic butter shrimp with lemon cauliflower rice: In a bowl or shallow plate, season shrimp with salt and pepper.",
            {"shrimp", "salt", "black pepper"},
        ),
        (
            "Make the garlic butter shrimp: heat the oil and add the garlic.",
            {"shrimp", "olive oil", "garlic"},
        ),
        ("For the lemon butter sauce: melt the butter and stir in the garlic.", {"butter", "garlic"}),
        ("Prepare the cauliflower: cut it into florets.", {"cauliflower"}),
        ("Make the rice: simmer in the broth until tender.", {"rice", "chicken broth"}),
        ("Cook the lemon garlic shrimp – melt the butter.", {"shrimp", "butter"}),
        ("Meanwhile, make the garlic butter sauce: melt the butter, add lemon.", {"butter", "lemon"}),
        ("Season the shrimp: use salt and pepper.", {"shrimp", "salt", "black pepper"}),
    ],
)
def test_the_name_of_the_dish_is_not_what_goes_in(v, step, foods):
    assert used(v, SHRIMP, step) == [foods]


def test_a_title_that_names_a_group_still_means_the_group(v):
    lines = [
        "For the garlic butter sauce:",
        "4 tbsp butter",
        "3 cloves garlic",
        "For the shrimp:",
        "1 lb shrimp",
    ]
    found = used(v, lines, "To make the garlic butter sauce: combine all the ingredients.")
    assert found == [{"butter", "garlic"}]


def test_pepper_next_to_salt_is_the_black_one(v):
    lines = ["Salt", "Black pepper", "1 red bell pepper", "1 lb chicken breast"]
    assert used(
        v, lines, "Season the chicken with salt and freshly ground pepper.", "Add the bell pepper."
    ) == [
        {"salt", "black pepper", "chicken breast"},
        {"bell pepper"},
    ]


def test_what_is_made_in_another_step(v):
    """Things that a step only mentions: the next job, what is in the bowl already, a sauce that has a name."""
    lines = [
        "1 cup flour",
        "1/2 cup milk",
        "1/2 cup pecans",
        "For the icing:",
        "1 cup powdered sugar",
        "1/4 cup cocoa powder",
    ]
    found = used(
        v,
        lines,
        "Bake the cake for 20 minutes. Set it aside to cool while you make the icing.",
        "Add the pecans and mix everything.",
        "Mix everything in a bowl.",
        "Make the icing.",
    )
    assert found[0] == set() and found[1] == {"pecans"} and found[2] == {"all-purpose flour", "milk"}
    assert found[3] == {"powdered sugar", "cocoa powder"}
    meat = ["1 lb ground beef", "2 cups milk", "2 tbsp butter"]
    assert used(v, meat, "While the meat sauce simmers, melt the butter and add the milk.") == [
        {"milk", "butter"}
    ]


def test_everything_at_the_end(v):
    """ "Toss everything together" doesn't need the whole list again."""
    lines = ["1 lb pasta", "2 tbsp butter", "1 cup peas", "1/2 cup cream"]
    found = used(
        v,
        lines,
        "Boil the pasta with the peas.",
        "Melt the butter.",
        "Toss everything together over the heat.",
    )
    assert found[2] == set()


# --- once, only where it goes in, and with the right amount ---------------------------------------


def told(v, lines, *steps, sections=()):
    """What stands under each step, the way a document shows it: "1 tbsp olive oil"."""
    items = [upkeep.with_aisle(v, item) for item in parse_block(lines, v)]
    items = [{**item, "take": part_used(item["original"], item["food"] or "")} for item in items]
    rows = [{"section": sections[n] if sections else "", "text": text} for n, text in enumerate(steps)]
    explained = explain(rows, items)
    return [
        documents._step_amounts({**row, "about": about}, items, 1)
        for row, about in zip(rows, explained, strict=True)
    ]


MANY_SALTS = ["¼ tsp salt", "salt", "salt", "salt", "1 tbsp vegetable oil", "beef", "4 eggs", "2 cups rice"]


def test_every_ingredient_once(v):
    """The list that somebody found under one step: salt four times, beef, and the eggs of another step."""
    assert told(
        v,
        MANY_SALTS,
        "Heat the oil and season the beef with salt.",
        "Fry the eggs with a little salt.",
        "Season the rice with salt and serve.",
    ) == [["¼ tsp salt", "1 tbsp vegetable oil"], ["4 eggs"], ["2 cups rice"]]


@pytest.mark.parametrize(
    "lines,steps,under",
    [
        # A step says how much
        (["3 tbsp olive oil", "1 onion"], ["Heat 1 tablespoon of the olive oil.", "Add the onion.", "Add the remaining oil."],
         [["1 tbsp olive oil"], ["1 onion"], ["2 tbsp olive oil"]]),
        (["2 cups cheddar"], ["Top with half of the cheddar.", "Sprinkle over the rest of the cheddar."], [["1 cup cheddar"], ["1 cup cheddar"]]),
        (["1 cup sugar"], ["Beat in the sugar, ¼ cup at a time."], [["1 cup sugar"]]),
        (["2 tbsp butter"], ["Melt the butter (1 tbsp).", "Stir in the remaining butter."], [["1 tbsp butter"], ["1 tbsp butter"]]),
        (["1 tsp salt"], ["Add ½ teaspoon salt.", "Add ½ teaspoon salt."], [["½ tsp salt"], ["½ tsp salt"]]),
        (["1 tbsp oil", "2 tsp salt"], ["Add 1 teaspoon each oil and salt."], [["1 tsp vegetable oil", "1 tsp salt"]]),
        (["3 eggs", "1 cup milk"], ["Beat two eggs with the milk.", "Fry the last egg."], [["2 eggs", "1 cup milk"], []]),
        # It doesn't say how much, and uses it more than once: no amount is claimed
        (["3 tbsp olive oil, divided", "1 onion"], ["Heat some of the olive oil.", "Fry the onion in the remaining olive oil."], [[], ["1 onion"]]),
        # Speaking of what is in already
        (["2 onions", "1 lb chicken"], ["Fry the onions.", "Cook until the onions are soft, then add the chicken.", "Take out the chicken."],
         [["2 onions"], ["1 lb chicken"], []]),
        # Made ready first, and then put in
        (["2 carrots", "1 onion"], ["Chop the carrots and onion.", "Add the carrots to the pan.", "Add the onion to the carrots."],
         [["1 onion", "2 carrots"], ["2 carrots"], ["1 onion"]]),
        # Not the ingredient
        (["1 cup butter", "2 cups flour"], ["Butter a baking pan and dust it with flour.", "Rub the butter into the flour."],
         [[], ["1 cup butter", "2 cups all-purpose flour"]]),
        (["1 cup rice", "1 tsp salt"], ["Bring a pot of salted water to a boil. Set out a rice cooker.", "Add the rice and salt."], [[], ["1 cup rice", "1 tsp salt"]]),
        (["4 oz cream cheese", "1 lb cheddar"], ["Pour the cheese sauce over it."], [[]]),
        (["1 cup milk", "1 egg"], ["Beat the egg without the milk.", "Now add the milk."], [["1 egg"], ["1 cup milk"]]),
        # A fork in the text, and things that are only advice
        (["1 lb chicken"], ["Tip: chicken from a farm is best.", "Roast the chicken."], [[], ["1 lb chicken"]]),
        (["zest of 2 lemons", "1 tsp orange zest", "1 cup sugar"], ["Rub the lemon zest and orange zest into the sugar."],
         [["2 lemons (zest)", "1 tsp orange zest", "1 cup sugar"]]),
    ],
)  # fmt: skip
def test_what_stands_under_a_step(v, lines, steps, under):
    assert [sorted(step) for step in told(v, lines, *steps)] == [sorted(step) for step in under]


def test_everything_means_the_right_everything(v):
    """ "All the ingredients" are those of the part that is being made, and not the whole list each time."""
    lines = ["Sauce:", "1 cup mayonnaise", "2 tbsp ketchup", "Rice:", "1 cup rice", "2 cups water"]
    assert told(v, lines, "Combine all the ingredients for the sauce.", "Put all the ingredients in a pot.",
                sections=["", "Rice method"]) == [["1 cup mayonnaise", "2 tbsp ketchup"], ["1 cup rice", "2 cups water"]]  # fmt: skip
    flat = [line for line in lines if not line.endswith(":")]
    # Without headings nobody can tell which are for the sauce
    assert told(v, flat, "Boil the rice in the water.", "Make the sauce: mix all ingredients.")[1] == []
    assert told(v, flat, "Prepare all the ingredients.", "Boil the rice.")[0] == []
    # The next steps go on to name them one by one
    assert told(v, flat, "Put all the ingredients within reach, all in bowls.", "Boil the rice in the water.", "Add the mayonnaise and ketchup.")[1:] == [
        ["1 cup rice", "2 cups water"], ["1 cup mayonnaise", "2 tbsp ketchup"]]  # fmt: skip


def test_amounts_of_a_step_follow_the_servings(people):
    """Half of the oil for twice as many people is all that is on the list."""
    ana = people["ana"]
    ana = people["ana"]
    rid = ana("POST", "/api/recipes", {"title": "Oil", "servings": 2, "ingredients": ["2 tbsp olive oil", "1 egg"],
                                       "steps": ["Heat half of the olive oil.", "Add the egg and the remaining olive oil."]})["id"]  # fmt: skip
    recipe = ana.get(f"/api/recipes/{rid}")
    assert recipe["steps"][0]["about"]["own"] == {
        "0": {"qty": 1.0, "qty_max": None, "unit": "tbsp", "share": 0.5}
    }
    text = ana.raw("GET", f"/api/recipes/{rid}/document?format=txt&servings=4").text
    assert "(2 tbsp olive oil)" in text and "(2 tbsp olive oil, 2 eggs)" in text


def test_names_after_a_number():
    counted = documents._counted
    assert [counted(name, 1) for name in ("eggs", "carrots", "potatoes", "cherries", "chives", "asparagus")] == [
        "egg", "carrot", "potato", "cherry", "chives", "asparagus"]  # fmt: skip
    assert [counted(name, 1) for name in ("thai chilies", "cookies", "peas")] == [
        "thai chili",
        "cookie",
        "peas",
    ]
    assert [counted(name, 3) for name in ("lime", "potato", "bay leaf", "garlic", "corn", "berry")] == [
        "limes", "potatoes", "bay leaves", "garlic", "corn", "berries"]  # fmt: skip


def test_a_heading_that_was_saved_as_an_ingredient(v):
    """As in recipes from before headings without a colon were understood. "Beef" isn't something to put in."""
    lines = [
        "Beef",
        "2 lb beef",
        "¼ tsp salt",
        "1 tbsp vegetable oil",
        "Eggs",
        "4 eggs",
        "salt",
        "1 tbsp butter",
    ]
    assert told(v, lines, "Season the beef with salt.", "Brown it in the oil.", "Fry the eggs in the butter. Add salt.") == [
        ["2 lb beef", "¼ tsp salt"], ["1 tbsp vegetable oil"], ["4 eggs", "1 tbsp butter"]]  # fmt: skip


def test_headings_without_a_colon():
    """ "Chicken" above "2 lb chicken thighs" is a heading. "Salt" above "2 eggs" isn't."""
    rows = lambda *lines: [{"section": "", "text": line} for line in lines]
    steps = [{"section": "", "text": "Cook."}]
    sections = lambda found: [(row["section"], row["text"]) for row in found]
    found = importer.find_headings(
        rows("Rice", "1 cup rice", "2 cups water", "Chicken", "2 lb chicken thighs", "1 tsp cumin"), steps
    )
    assert sections(found) == [("Rice", "1 cup rice"), ("Rice", "2 cups water"), ("Chicken", "2 lb chicken thighs"), ("Chicken", "1 tsp cumin")]  # fmt: skip
    found = importer.find_headings(
        rows("1 lb beef", "1 onion", "SAUCE", "1 cup ketchup", "1 tsp salt"), steps
    )
    assert sections(found)[2:] == [("Sauce", "1 cup ketchup"), ("Sauce", "1 tsp salt")]
    for plain in (
        ["Salt", "2 eggs", "Black pepper", "1 cup milk", "Olive oil"],
        ["Zucchini", "2 cups basil", "Pine nuts", "1 lemon", "Kritharaki", "2 eggs"],
        ["1 cup milk", "coconut and panko crumbs", "2 eggs", "1 tsp salt", "tikka masala paste", "1 onion"],
    ):
        assert len(importer.find_headings(rows(*plain), steps)) == len(plain), plain
