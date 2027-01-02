"""Diets that a site claims and the ingredients contradict, see app/diets.py."""

import pytest
from test_tools import boss  # noqa: F401  (a fixture)

from app import db, diets, upkeep
from app.ingredients import parse_block
from app.vocab import Vocab


@pytest.mark.parametrize(
    "diet, line, against",
    [
        ("vegan", "3 eggs (room temperature)", "eggs"),
        ("vegan", "2 tbsp honey", "honey"),
        ("vegetarian", "16 ounces large shrimp", "shrimp"),
        ("vegetarian", "1 cup beef or chicken broth", "beef broth"),
        ("gluten-free", "2 tablespoons all purpose flour", "all-purpose flour"),
        ("gluten-free", "1 tablespoon soy sauce", "soy sauce"),
        ("dairy-free", "1 cup shredded cheddar cheese", "cheddar"),
        ("nut-free", "1/2 cup chopped walnuts", "walnuts"),
        # What can be meant well is left alone
        ("vegan", "2 cups vegan shredded cheddar cheese", None),
        ("vegan", "2 cups dairy free milk", None),
        ("vegan", "2 cups oat milk", None),
        ("vegan", "1 cup cashew cream cheese, vegan", None),
        ("vegan", "1 tablespoon butter (optional)", None),
        ("vegan", "1/2 cup butter or margarine", None),
        ("vegetarian", "1/3 cup beef or chicken broth (or water)", None),
        ("vegetarian", "3 eggs", None),
        ("gluten-free", "1 tbsp soy sauce (use tamari if gluten-free)", None),
        ("gluten-free", "2 cups gluten-free all purpose flour", None),
        ("gluten-free", "1 cup buckwheat flour", None),
        ("dairy-free", "1 cup coconut milk", None),
        ("dairy-free", "2 tbsp peanut butter", None),
        ("nut-free", "1 tsp almond extract", None),
        ("nut-free", "1 tsp nutmeg", None),
        ("low-carb", "1 cup sugar", None),
    ],
)
def test_what_contradicts_a_diet(server, diet, line, against):
    with db.session() as con:
        vocab = Vocab(con)
        assert diets.contradicted(vocab, [diet], parse_block([line], vocab)) == (
            {diet: against} if against else {}
        )


def test_a_wrong_diet_is_taken_off_once(boss):  # noqa: F811
    """In a recipe from a page that is here already. Somebody's own choice stands, also when the tag is put back."""
    body = {
        "title": "Crepes",
        "ingredients": ["3 eggs", "1 cup milk"],
        "steps": ["Fry it."],
        "tags": ["vegan"],
    }
    typed = boss("POST", "/api/recipes", body)["id"]
    page = boss("POST", "/api/recipes", {**body, "title": "Page", "details": {"read_by": ["jsonld"]}})["id"]
    names = lambda rid: {tag["name"] for tag in boss("GET", f"/api/recipes/{rid}")["tags"]}

    def again():
        """Work both out once more, as an update does."""
        with db.session() as con:
            for rid in (typed, page):
                upkeep.reread(con, rid)

    again()
    assert "vegan" in names(typed) and "vegan" not in names(page)
    recipe = boss("GET", f"/api/recipes/{page}")
    assert recipe["details"]["doubted"] == ["vegan: eggs"]
    assert boss("GET", f"/api/recipes/{page}/versions")["versions"][0]["why"].startswith("Took off a tag")
    boss("PUT", f"/api/recipes/{page}", {**recipe, "tags": ["vegan"]})
    again()
    assert "vegan" in names(page)
    for rid in (typed, page):
        boss("DELETE", f"/api/recipes/{rid}")


def test_a_wrong_diet_isnt_imported(boss):  # noqa: F811
    html = """<script type="application/ld+json">{"@context":"https://schema.org","@type":"Recipe","name":"Crepes",
      "suitableForDiet":["https://schema.org/VeganDiet","https://schema.org/GlutenFreeDiet"],"recipeYield":"4",
      "recipeIngredient":["3 eggs","1 cup buckwheat flour"],"recipeInstructions":"Mix it. Fry it."}</script>"""
    recipe = boss("POST", "/api/import", {"url": "https://example.com/crepes", "html": html})
    assert "gluten-free" in recipe["tags"] and "vegan" not in recipe["tags"]
    assert any("vegan" in warning and "eggs" in warning for warning in recipe["warnings"])
