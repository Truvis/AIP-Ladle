"""Standard names and amounts."""

import pytest

from app import db
from app.ingredients import add_amounts, parse, tidy
from app.vocab import Vocab


@pytest.fixture(scope="module")
def v():
    db.init()
    with db.session() as con:
        yield Vocab(con)


@pytest.mark.parametrize(
    "text,food,tag",
    [
        ("organic cilantro", "cilantro", "cilantro"),
        ("fresh coriander, chopped", "cilantro", "cilantro"),
        ("coriander leaves", "cilantro", "cilantro"),
        ("Chinese parsley", "cilantro", "cilantro"),
        ("cilantro stems and leaves", "cilantro", "cilantro"),
        ("ORGANIC FRESH CILANTRO LEAVES", "cilantro", "cilantro"),
        ("ground coriander", "ground coriander", "ground coriander"),
        ("coriander seeds", "ground coriander", "ground coriander"),
        ("boneless, skinless chicken breasts", "chicken breast", "chicken"),
        ("organic free-range chicken thighs", "chicken thighs", "chicken"),
        ("whole chicken (about 4 lb)", "chicken", "chicken"),
        ("rotisserie chicken, shredded", "rotisserie chicken", "chicken"),
        ("chicken mince", "ground chicken", "chicken"),
        ("low-sodium chicken broth", "chicken broth", "chicken broth"),
        ("chicken stock cube", "chicken bouillon", "chicken broth"),
        ("cream of chicken soup", "cream of chicken soup", "cream of chicken soup"),
        ("scallions, thinly sliced", "green onion", "green onion"),
        ("spring onions", "green onion", "green onion"),
        ("courgettes", "zucchini", "zucchini"),
        ("aubergine", "eggplant", "eggplant"),
        ("prawns, peeled", "shrimp", "shrimp"),
        ("lean ground beef (90%)", "ground beef", "beef"),
        ("peanut butter", "peanut butter", "peanut butter"),
        ("butternut squash, cubed", "butternut squash", "squash"),
        ("unsalted butter, melted", "butter", "butter"),
        ("coconut milk", "coconut milk", "coconut"),
        ("egg noodles", "egg noodles", "noodles"),
        ("large eggs, beaten", "eggs", "eggs"),
        ("eggplant", "eggplant", "eggplant"),
        ("freshly ground black pepper", "black pepper", "black pepper"),
        ("red pepper flakes", "red pepper flakes", "red pepper flakes"),
        ("red bell pepper", "bell pepper", "bell pepper"),
        ("garlic powder", "garlic powder", "garlic powder"),
        ("cloves garlic, minced", "garlic", "garlic"),
        ("ginger ale", "ginger ale", "ginger ale"),
        ("jalapeños, seeded", "jalapeño", "chili pepper"),
        ("half-and-half", "half-and-half", "cream"),
        ("dragon scales", None, None),
    ],
)
def test_foods(v, text, food, tag):
    f = v.food_for(text)
    assert (f and f["name"], f and f["tag"]) == (food, tag)


def test_bunch_of_coriander_is_the_herb(v):
    p = parse("1 bunch coriander")
    assert v.food_for(p["rest"], p["unit"])["name"] == "cilantro"
    p = parse("1 tsp coriander")
    assert v.food_for(p["rest"], p["unit"])["name"] == "ground coriander"


@pytest.mark.parametrize(
    "typed,tag",
    [
        ("Organic Cilantro", "cilantro"),
        ("coriander", "cilantro"),
        ("Chicken Thighs", "chicken"),
        ("crockpot", "slow cooker"),
        ("Gluten Free", "gluten-free"),
        ("Weeknight Dinner", "main dish"),
        ("zucchinis", "zucchini"),
        ("butter", "butter"),
        ("blorp", None),
    ],
)
def test_typed_tags(v, typed, tag):
    t, _ = v.tag_for(typed)
    assert (t and t["name"]) == tag


def test_typo_gets_a_suggestion(v):
    assert v.suggest("cilanto")[0] == "cilantro"


@pytest.mark.parametrize(
    "line,qty,qmax,unit,rest",
    [
        ("1 ½ cups (360 ml) flour, sifted", 1.5, None, "cup", "(360 ml) flour, sifted"),
        ("1½ cups milk", 1.5, None, "cup", "milk"),
        ("2 x 400g tins chopped tomatoes", 2, None, "can", "(400 g) chopped tomatoes"),
        ("2 (14.5 oz) cans diced tomatoes", 2, None, "can", "(14.5 oz) diced tomatoes"),
        ("10 1/2 oz can condensed soup", 1, None, "can", "(10 1/2 oz) condensed soup"),
        ("3-4 cloves garlic", 3, 4, "clove", "garlic"),
        ("3 garlic cloves, crushed", 3, None, "clove", "garlic, crushed"),
        ("a pinch of salt", 1, None, "pinch", "salt"),
        ("Pinch of cayenne", 1, None, "pinch", "cayenne"),
        ("2 T butter", 2, None, "tbsp", "butter"),
        ("1 to 2 tablespoons oil", 1, 2, "tbsp", "oil"),
        ("500g chicken", 500, None, "g", "chicken"),
        ("half an onion", 0.5, None, "", "onion"),
        ("1 dozen eggs", 12, None, "", "eggs"),
        ("1 cup plus 2 tbsp sugar", 1.125, None, "cup", "sugar"),
        ("Salt to taste", None, None, "", "Salt to taste"),
        ("4 cloves", 4, None, "", "cloves"),
        ("1,5 kg potatoes", 1.5, None, "kg", "potatoes"),
        ("• 2 large eggs", 2, None, "", "large eggs"),
        ("8 fl oz cream", 8, None, "fl oz", "cream"),
        ("1/0 cup nothing", None, None, "", "1/0 cup nothing"),
    ],
)
def test_amounts(line, qty, qmax, unit, rest):
    p = parse(line)
    assert (p["qty"], p["qty_max"], p["unit"], p["rest"]) == (qty, qmax, unit, rest)


def test_adding_up():
    a = []
    for q, u in ((0.25, "cup"), (1, "cup"), (2, "tbsp"), (200, "g"), (1, "kg"), (2, "")):
        add_amounts(a, q, u)
    assert tidy(a) == [{"qty": 1.375, "unit": "cup"}, {"qty": 1.2, "unit": "kg"}, {"qty": 2, "unit": ""}]
    assert tidy([{"qty": 3, "unit": "tsp"}]) == [{"qty": 1, "unit": "tbsp"}]
