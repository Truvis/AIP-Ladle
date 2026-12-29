"""How real recipe pages are built, in small. Each page here copies something that a real site did and that went wrong.

They come from trying the import on 1,169 saved pages of 663 sites (see real_sites.py, which can be run again).
"""

import json

import pytest

from app import importer, page


def ld(**recipe):
    """A page's published data."""
    data = {"@context": "https://schema.org", "@type": "Recipe", **recipe}
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


def read(body, **recipe):
    """What the importer makes of a page."""
    head = ld(**recipe) if recipe else ""
    return importer.read_html(f"<html><head>{head}</head><body>{body}</body></html>", "https://x.test/pie")


def texts(rows):
    """Rows as [(section, text)]."""
    return [(row["section"], row["text"]) for row in rows]


INGREDIENTS = [
    "2 tablespoons honey",
    "1/4 cup stoneground mustard",
    "3-4 cloves of garlic, minced",
    "1 pound salmon",
]
STEPS = [
    "Mix the sauce ingredients in a small dish.",
    "Brush the sauce over the salmon and bake for 10 minutes.",
]

TASTY = """<div class="tasty-recipes"><h2 class="tasty-recipes-title">Hot salmon</h2>
<div class="tasty-recipes-ingredients"><h3>Ingredients</h3><div><p><strong>For the salmon:</strong></p><ul><li>2 tablespoons <strong>honey</strong></li>
<li>1/4 cup <strong>stoneground mustard</strong></li><li>3-4 cloves of garlic, minced</li><li>1 pound salmon</li></ul>
<p><strong>Extras:</strong></p><ul><li>1 baguette</li></ul></div></div>
<div class="tasty-recipes-instructions"><h3>Instructions</h3><ol><li>Mix the sauce ingredients in a small dish.</li>
<li>Brush the sauce over the salmon and bake for 10 minutes.</li></ol></div>
<div class="tasty-recipes-notes"><h3>Notes</h3><div class="tasty-recipes-notes-body"><p><span>i</span><strong>Salad hack:</strong> Save
some sauce and add olive oil.</p><p><span>i</span><strong>Nutrition:</strong> Without the extras.</p></div></div></div>"""


def test_notes_of_a_recipe_card():
    """Sites never publish the notes as data, so they have to come from the page."""
    got = read(
        TASTY, name="Hot salmon", recipeIngredient=[*INGREDIENTS, "1 baguette"], recipeInstructions=STEPS
    )
    assert got["notes"] == "Salad hack: Save some sauce and add olive oil.\nNutrition: Without the extras."
    assert [row["section"] for row in got["ingredients"]] == ["For the salmon"] * 4 + ["Extras"]
    assert [row["text"] for row in got["steps"]] == STEPS and {row["section"] for row in got["steps"]} == {""}


@pytest.mark.parametrize(
    "notes",
    [
        '<div class="wprm-recipe-notes-container"><h3>Notes</h3><div class="wprm-recipe-notes">Use <b>ripe</b> pears.</div></div>',
        '<div class="recipe__notes"><h3>Cook\'s Notes</h3><p>Use ripe pears.</p></div>',
        "<h3>Recipe tips</h3><ul><li>Use ripe pears.</li></ul><h3>Nutrition</h3><p>200 calories</p>",
        "<h3>Notes</h3><p>Use ripe pears.</p><h2>More recipes</h2><p>Apple pie, plum tart.</p>",
        "<p><strong>Note:</strong></p><p>Use ripe pears.</p>",
        "<h3>Tipp</h3><p>Use ripe pears.</p>",
    ],
)
def test_notes_of_any_page(notes):
    body = f"<article><h2>Method</h2><ol><li>{STEPS[0]}</li><li>{STEPS[1]}</li></ol>{notes}</article>"
    got = read(body, name="Pie", recipeIngredient=INGREDIENTS, recipeInstructions=STEPS)
    assert got["notes"] == "Use ripe pears."


def test_what_isnt_a_note():
    """The notes of a single ingredient, a visitor's own notes, and comments."""
    body = f"""<div class="recipe-ingredient-notes">chopped</div><div class="recipe-private-notes">Mine</div>
    <h2>Method</h2><ol><li>{STEPS[0]}</li></ol><h2>Comments</h2><p>Note: I loved it</p>"""
    assert read(body, name="Pie", recipeIngredient=INGREDIENTS, recipeInstructions=STEPS)["notes"] == ""


def test_a_heading_of_the_ingredients_isnt_one_of_the_steps():
    """The last group of the ingredients was put on every step: "Cream cheese frosting: Preheat the oven"."""
    group = lambda kind, name, rows: (
        f'<div class="wprm-recipe-{kind}-group">{f"<h4 class=wprm-recipe-group-name>{name}</h4>" if name else ""}{rows}</div>'
    )
    line = lambda text: f'<li class="wprm-recipe-ingredient">{text}</li>'
    step = lambda text: f'<div class="wprm-recipe-instruction-text">{text}</div>'
    body = f"""<div class="wprm-recipe-container">{group("ingredient", "Cake", line("2 cups flour") + line("2 eggs"))}
    {group("ingredient", "Frosting", line("8 oz cream cheese"))}{group("instruction", "", step("Preheat the oven to 350F."))}
    {group("instruction", "Frosting", step("Beat the cream cheese until smooth."))}</div>"""
    plain = ["2 cups flour", "2 eggs", "8 oz cream cheese"]
    said = ["Preheat the oven to 350F.", "Beat the cream cheese until smooth."]
    for published in ({}, {"name": "Cake", "recipeIngredient": plain, "recipeInstructions": said}):
        got = read(body, **published)
        assert texts(got["ingredients"]) == [("Cake", plain[0]), ("Cake", plain[1]), ("Frosting", plain[2])]
        assert texts(got["steps"]) == [("", said[0]), ("Frosting", said[1])]


def test_amounts_that_are_only_on_the_page():
    """Some sites publish "flour" where the page says "1 1/2 cups flour"."""
    names = ["flour", "baking soda", "butter", "brown sugar"]
    rows = "".join(
        f"<li><span>{amount}</span><span>{name}</span></li>"
        for amount, name in zip(("1 1/2 cups", "1 tsp", "1/2 cup", "1 cup"), names, strict=True)
    )
    body = f'<h1>Cookies</h1><div class="recipe-ingredients"><h2>Ingredients</h2><ul>{rows}</ul></div>'
    got = read(body, name="Cookies", recipeIngredient=names, recipeInstructions=STEPS)
    assert [row["text"] for row in got["ingredients"]] == [
        "1 1/2 cups flour", "1 tsp baking soda", "1/2 cup butter", "1 cup brown sugar",
    ]  # fmt: skip


def test_amounts_that_a_machine_converted():
    """ "18.20 gm olive oil" where the page says "1 tbsp olive oil"."""
    page_says = ["250g macaroni", "1 tbsp olive oil", "2 cups grated cheddar"]
    body = f"<h2>Ingredients</h2><ul>{''.join(f'<li>{line}</li>' for line in page_says)}</ul>"
    data = ["250g macaroni", "18.20 gm olive oil", "240.00 gm grated cheddar"]
    got = read(body, name="Bake", recipeIngredient=data, recipeInstructions=STEPS)
    assert [row["text"] for row in got["ingredients"]] == page_says


def test_numbers_are_only_taken_off_steps():
    """A list that happens to start "1 egg", "2 cups milk" keeps its amounts."""
    got = read(
        "",
        name="Flan",
        recipeIngredient=["1 egg", "2 cups milk"],
        recipeInstructions=["1 Mix it.", "2 Bake it."],
    )
    assert [row["text"] for row in got["ingredients"]] == ["1 egg", "2 cups milk"]
    assert [row["text"] for row in got["steps"]] == ["Mix it.", "Bake it."]


def test_a_list_that_is_published_twice():
    """In US and in metric amounts: the first is enough. But two different parts with salt in both are not a copy."""
    us, metric = ["2 cups flour", "1 cup milk", "2 tbsp butter"], [
        "240 g flour",
        "240 ml milk",
        "28 g butter",
    ]
    got = read("", name="Flan", recipeIngredient=us + metric, recipeInstructions=STEPS)
    assert [row["text"] for row in got["ingredients"]] == us
    both = ["1 lb beef", "1 tsp salt", "1 onion", "1 cup yogurt", "1 tsp salt", "1 lemon"]
    got = read("", name="Flan", recipeIngredient=both, recipeInstructions=STEPS)
    assert len(got["ingredients"]) == 6


def test_a_published_list_that_is_complete_is_left_alone():
    """What the page has more, such as a story about each ingredient, doesn't replace it."""
    story = "".join(
        f"<li>{name} – the star of this dish, use a good one</li>"
        for name in ("Honey", "Mustard", "Garlic", "Salmon")
    )
    body = f"<h2>Ingredients you'll need</h2><ul>{story}</ul><h2>How to make it</h2><p>This one is easy! First mix the sauce.</p>"
    got = read(body, name="Salmon", recipeIngredient=INGREDIENTS, recipeInstructions=STEPS)
    assert [row["text"] for row in got["ingredients"]] == INGREDIENTS and [
        row["text"] for row in got["steps"]
    ] == STEPS


@pytest.mark.parametrize(
    "ingredients,method",
    [("Zutaten", "Zubereitung"), ("Ingrédients", "Préparation"), ("Ingredientes", "Elaboración"), ("Ingrediënten", "Bereiding"),
     ("Ingredienti", "Preparazione"), ("Składniki", "Przygotowanie"), ("Things you'll need", "Let's get started!")],
)  # fmt: skip
def test_headings_in_other_languages(ingredients, method):
    body = f"""<nav><ul><li>12 March 2024</li><li>Home</li></ul></nav><article><h1>Pie</h1><p>16 octobre 2013</p>
    <h2>{ingredients}</h2><ul><li>250 g pasta</li><li>100 g bacon</li><li>2 eggs</li></ul>
    <h2>{method}</h2><p>Boil the pasta in salted water.</p><p>Fry the bacon and mix it with the eggs.</p>
    <h2>Share</h2><p>Follow us for more recipes every week.</p></article>"""
    got = read(body)
    assert [row["text"] for row in got["ingredients"]] == ["250 g pasta", "100 g bacon", "2 eggs"]
    assert [row["text"] for row in got["steps"]] == [
        "Boil the pasta in salted water.",
        "Fry the bacon and mix it with the eggs.",
    ]


def test_a_page_without_a_recipe_gives_none():
    """Dates and menus were taken for ingredients once: "16 octobre 2013"."""
    body = "<article><h1>News</h1><p>16 octobre 2013</p><p>24 reactions</p><p>3 min read</p><p>We went to town.</p></article>"
    with pytest.raises(importer.ImportProblem):
        read(body)


def test_amounts_in_boxes_of_their_own():
    before = ["275 g", "fennel", "1", "onion", "20 ml", "oil", "2", "eggs"]
    assert page._join_amounts(before) == ["275 g fennel", "1 onion", "20 ml oil", "2 eggs"]
    after = ["fennel", "275 g", "onion", "1", "oil", "20 ml", "eggs", "2"]
    assert page._join_amounts(after) == ["275 g fennel", "1 onion", "20 ml oil", "2 eggs"]
    assert page._join_amounts(["2 eggs", "1 cup milk", "salt", "pepper"]) == [
        "2 eggs",
        "1 cup milk",
        "salt",
        "pepper",
    ]


def test_a_choice_of_units_inside_a_line():
    """A menu for cup or grams stands in the middle of the ingredient."""
    row = "<li>{} <select><option>cup</option><option>g</option></select> {}</li>"
    body = (
        "<h2>Ingredients</h2><ul>"
        + row.format("1", "leek")
        + row.format("2", "spinach")
        + "</ul><h2>Method</h2><p>Fry the leek slowly.</p>"
    )
    assert [line["text"] for line in read(body)["ingredients"]] == ["1 cup leek", "2 cup spinach"]


def test_short_lines_that_only_look_like_facts():
    """ "Cooked rice" is an ingredient and "Cook the onions." a step, but "Cook time: 10 min" is neither."""
    body = """<h2>Ingredients</h2><p>Serves 4</p><ul><li>Cooked rice</li><li>2 onions</li><li>1 cup milk</li></ul>
    <h2>Method</h2><p>Cook time: 10 min</p><ol><li>Cook the onions.</li><li>Bake.</li><li>Add the milk and rice.</li></ol>"""
    got = read(body)
    assert [row["text"] for row in got["ingredients"]] == ["Cooked rice", "2 onions", "1 cup milk"]
    assert [row["text"] for row in got["steps"]] == ["Cook the onions.", "Bake.", "Add the milk and rice."]


def test_times_and_servings_that_are_only_on_the_page():
    """Also when the published ones have the wrong letters: "PT30H" for 30 minutes."""
    body = "<p>Prep in <b>10 min</b></p><p>Cooks in <b>30 min</b></p><p>Yield:</p><p>4 servings</p>"
    got = read(
        body,
        name="Soup",
        recipeIngredient=INGREDIENTS,
        recipeInstructions=STEPS,
        prepTime="PT10H",
        cookTime="PT30H",
    )
    assert (got["prep_min"], got["cook_min"], got["total_min"], got["servings"]) == (10, 30, 40, 4)
    assert importer.minutes("PT28564219M") is None  # a date, by the look of it
    assert importer.minutes("1 Std. 20 Min.") == 80 and importer.minutes("1 heure 5 minutes") == 65
    facts = lambda html: page.page_facts(importer.BeautifulSoup(html, "lxml"))
    assert facts("<p>Pour 6 personnes</p>")["servings"] == 6 and "servings" not in facts(
        "<p>Serves</p><p>15 min</p>"
    )
    assert "servings" not in facts("<p>Serving size</p><p>1 bar</p>")


def test_text_in_the_wrong_alphabet():
    assert importer.clean("1Â¼ cups half and half") == "1¼ cups half and half"
    assert (
        importer.clean("youâ€™re done") == "you’re done" and importer.clean("Crème brûlée") == "Crème brûlée"
    )


def test_odd_amounts():
    got = read(
        "",
        name="Pie",
        recipeIngredient=["1/2 gallon(s) milk", "3 egg(s)", "1 package(s) yeast", "0 as required salt"],
        recipeInstructions=STEPS,
    )
    assert [row["text"] for row in got["ingredients"]] == [
        "1/2 gallon milk",
        "3 eggs",
        "1 package yeast",
        "as required salt",
    ]


def test_a_reader_made_for_the_site(monkeypatch):
    """recipe-scrapers knows sites whose published data isn't enough. What it finds there goes first."""

    class AbstractScraper:
        """What all readers have in common."""

    class Known(AbstractScraper):
        """One that reads the ingredients itself."""

        ingredients = lambda self: ["1 cup flour", "2 cups milk"]
        ingredient_groups = lambda self: []

    class Library:
        """Stands in for the library."""

        SCRAPERS = {"x.test": Known}
        get_host_name = staticmethod(lambda url: "x.test")
        scrape_html = staticmethod(lambda html, org_url, supported_only: Known())

    monkeypatch.setattr(importer, "recipe_scrapers", Library)
    assert importer.has_own_reader("https://x.test/a") == ["ingredients"]
    got = read("", name="Pie", recipeIngredient=["flour", "milk"], recipeInstructions=STEPS)
    assert [row["text"] for row in got["ingredients"]] == ["1 cup flour", "2 cups milk"]


def test_yields_times_and_titles_as_sites_write_them():
    from app.importer import _tidy_title
    from app.text import minutes, servings

    assert servings("8-10") == (8, "8-10 servings") and servings("4 servings") == (4, "")
    assert servings("about 2 dozen")[0] == 24 and servings("1 loaf (8 slices)")[0] == 8
    assert servings(["2", "2 dozen"])[0] == 24 and servings(["6", "6 servings"]) == (6, "")
    assert servings("4 undefined") == (4, "")
    assert servings("2 loaves")[0] == 2 and servings("1 Slice = 12 Pieces")[0] == 12
    assert servings({"@type": "QuantitativeValue", "value": "6", "unitText": "servings"}) == (6, "")
    assert minutes("PTH25MS") == 25 and minutes("PT1H5M") == 65
    assert _tidy_title("Lemon Tartlets Recipe - (4.8/5)", "") == "Lemon Tartlets Recipe"
    assert _tidy_title("Rákóczi túrós | Mindmegette.hu", "Mindmegette") == "Rákóczi túrós"
    assert _tidy_title("Beans - Two Ways", "Sam's Kitchen") == "Beans - Two Ways"


def test_titles_and_numbers_that_come_as_steps():
    rows = lambda *texts: [{"section": "", "text": text} for text in texts]
    said = lambda *texts: [row["text"] for row in importer._tidy_steps(rows(*texts))]
    assert said("1. Melt the butter.", "2. Add 2 eggs.") == ["Melt the butter.", "Add 2 eggs."]
    assert said(
        "Mix", "Mix the flour with the sugar and salt.", "Roll", "Roll out the dough to a thin sheet.",
        "Bake", "Bake for 10 minutes, or until golden brown.",
    ) == [
        "Mix: Mix the flour with the sugar and salt.",
        "Roll: Roll out the dough to a thin sheet.",
        "Bake: Bake for 10 minutes, or until golden brown.",
    ]  # fmt: skip
    alone = (
        "Preheat the oven",
        "Mix the flour with the sugar and salt.",
        "Bake for 10 minutes until it is golden.",
    )
    assert said(*alone) == list(alone)


def test_a_reader_made_for_the_site_wins():
    published = {"ingredients": [{"section": "", "text": "Chocolate cake"}], "steps": []}
    found = {"ingredients": [{"section": "", "text": text} for text in ("2 cups flour, sifted", "3 large eggs", "1 cup dark cocoa powder", "200 g soft butter")]}  # fmt: skip
    other = {name: list(rows) for name, rows in published.items()}
    importer._improve(other, "ingredients", found, trusted=True)
    assert len(other["ingredients"]) == 1  # from elsewhere it could be another recipe
    importer._improve(published, "ingredients", found, trusted=True, own=True)
    assert len(published["ingredients"]) == 4
    letters = {"ingredients": [{"section": "", "text": letter} for letter in "2 cups flour and 3 large eggs"]}
    importer._improve(published, "ingredients", letters, trusted=True, own=True)
    assert len(published["ingredients"]) == 4
