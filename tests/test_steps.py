"""What the page shows under each step: the ingredients that this step uses, and no others."""

import pytest

from app import db, upkeep
from app.ingredients import parse_block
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
    assert found[0] == set() and found[1] == {"pecans"} and len(found[2]) >= 3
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
