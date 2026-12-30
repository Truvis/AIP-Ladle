"""Downloading recipes, looking into and changing nutrition, and links that lead to the recipe elsewhere."""

import io
import json
import re

import make
import pytest
from docx import Document

from app import ai, documents, facts, links, nutrition
from app import db

CAKE = {
    "title": "Cake “Ünïcode” 蛋糕",
    "servings": 4,
    "ingredients": [
        "For the cake:",
        "2 cups flour",
        "1 can (14 oz) coconut milk",
        "3 oranges",
        "For the glaze:",
        "1/2 lemon",
    ],
    "steps": ["Mix the flour and coconut milk.", "Slice the oranges."],
    "notes": "Keeps 3 days.\nBetter cold.",
}


@pytest.fixture
def ana(people):
    return people["ana"]


def file(client, path, body=None, status=200):
    """Download a file. Returns its bytes and name."""
    answer = client.raw("POST" if body else "GET", path, body)
    assert answer.status_code == status, answer.text[:300]
    return answer.content, answer.headers.get("content-disposition", "")


def words_of(data):
    """Every word in a Word file, tables included."""
    doc = Document(io.BytesIO(data))
    return "\n".join(
        [
            *(p.text for p in doc.paragraphs),
            *(cell.text for t in doc.tables for row in t.rows for cell in row.cells),
        ]
    )


def test_one_recipe_in_every_format(ana, people):
    [picture] = ana("POST", "/api/images", files=[("file", ("a", make.photo(3)))])["ids"]
    rid = ana("POST", "/api/recipes", {**CAKE, "images": [picture]})["id"]
    get = lambda kind, more="": file(ana, f"/api/recipes/{rid}/document?format={kind}{more}")
    data, name = get("pdf")
    assert (
        data.startswith(b"%PDF")
        and "filename*=UTF-8''Cake%20" in name
        and data.count(b"/Subtype /Image") >= 1
    )
    without, _ = get("pdf", "&pictures=0")
    assert len(without) < len(data)
    word = words_of(get("docx", "&servings=8")[0])
    for part in (
        "Cake “Ünïcode” 蛋糕",
        "For the cake",
        "4 cups",
        "2 cans",
        "Keeps 3 days.",
        "Mix the flour and coconut milk.",
    ):
        assert part in word, part
    text = get("txt")[0].decode()
    assert (
        "2 cups flour" in text and "3 oranges" in text and "Better cold." in text and "can canned" not in text
    )
    page = get("html")[0].decode()
    assert (
        page.startswith("<!")
        and "data:image/jpeg" in page
        and not re.search(r"(?:src|href)=.?http", page.split("</head>")[0])  # nothing is fetched
    )
    assert get("md")[0].decode().startswith("# Cake")
    assert json.loads(get("json")[0])[0]["recipeIngredient"][1] == "1 can (14 oz) coconut milk"
    file(ana, f"/api/recipes/{rid}/document?format=exe", status=400)
    # Whoever may read it may download it, also with the secret link
    file(people["guest"], f"/api/recipes/{rid}/document?format=txt")
    ana("POST", "/api/recipes/bulk", {"ids": [rid], "visibility": "private"})
    file(people["ben"], f"/api/recipes/{rid}/document?format=txt", status=404)
    token = ana("POST", f"/api/recipes/{rid}/share", {"on": True})["token"]
    assert b"Keeps 3 days" in file(people["guest"], f"/api/shared/{token}/document?format=txt")[0]
    file(people["guest"], "/api/shared/none/document?format=txt", status=404)
    ana("DELETE", f"/api/recipes/{rid}")


def test_a_book(ana, people):
    ids = [ana("POST", "/api/recipes", {**CAKE, "title": f"Cake {n}"})["id"] for n in range(3)]
    cid = ana("POST", "/api/collections", {"name": "Cakes", "add": ids})["id"]
    data, name = file(ana, "/api/documents", {"collection": cid, "title": "My cakes", "format": "pdf"})
    assert data.startswith(b"%PDF") and data.count(b"/Type /Page\n") >= 5 and "My%20cakes.pdf" in name
    word = words_of(file(ana, "/api/documents", {"ids": ids, "title": "My cakes", "format": "docx"})[0])
    assert all(f"Cake {n}" in word for n in range(3)) and "My cakes" in word
    assert len(json.loads(file(ana, "/api/documents", {"ids": ids, "format": "json"})[0])) == 3
    file(ana, "/api/documents", {"all": True, "format": "txt"})
    file(ana, "/api/documents", {"ids": []} | {"format": "pdf"}, status=400)
    file(
        people["ben"], "/api/documents", {"collection": cid, "format": "txt"}, status=400
    )  # a private collection
    file(people["guest"], "/api/documents", {"ids": ids, "format": "txt"}, status=401)
    for rid in ids:
        ana("DELETE", f"/api/recipes/{rid}")
    ana("DELETE", f"/api/collections/{cid}")


@pytest.mark.parametrize("kind", list(documents.MAKERS))
def test_difficult_text(kind):
    """Control characters, markup, other alphabets, and a step longer than a page."""
    one = {
        "title": "A\x00 <b>&amp;</b> Борщ 😀", "description": "", "facts": [], "ingredients": [("", [("", "x" * 400)])],
        "steps": [("", [{"number": 1, "text": "stir " * 3000, "uses": "", "notes": "see"}])], "notes": "", "nutrition": [],
        "estimate": False, "source": "", "source_url": "javascript:alert(1)", "tags": [], "image": None,
    }  # fmt: skip
    data = documents.make(kind, [one, one], "Two\x07 of them")
    assert len(data) > 1000 and b"javascript:" not in data


@pytest.mark.parametrize(
    "title,name",
    [
        ("Mac & cheese / 2", "Mac cheese 2.pdf"),
        ("..", "recipes.pdf"),
        ("", "recipes.pdf"),
        ("CON<>|", "CON.pdf"),
    ],
)
def test_names_of_files(title, name):
    assert documents.file_name(title, "pdf") == name


# --- nutrition -----------------------------------------------------------------------------------


def test_choosing_the_numbers_of_a_recipe(ana, people):
    body = {
        "title": "Buns",
        "servings": 4,
        "ingredients": ["2 cups flour", "1 egg"],
        "steps": ["Mix."],
        "nutrition": {"calories": "300 kcal", "proteinContent": "9 g"},
    }
    rid = ana("POST", "/api/recipes", body)["id"]
    path = f"/api/recipes/{rid}/nutrition"
    found = ana.get(path)
    assert found["source"] == "site" and found["site"] == {"calories": 300, "protein": 9}
    assert found["ingredients"]["calories"] == pytest.approx(240, abs=25)
    flour, egg = found["lines"]
    assert (
        flour["grams"] == pytest.approx(250, abs=15)
        and flour["from"] == "table"
        and egg["facts"]["protein"] > 5
    )
    ana("PUT", path, {"use": "person", "facts": {"calories": "280", "fiber": 3, "protein": ""}})
    now = ana.get(f"/api/recipes/{rid}")["facts"]
    assert now["source"] == "person" and now["facts"] == {"calories": 280, "fiber": 3}
    ana("PUT", path, {"use": "ingredients"})
    assert ana.get(f"/api/recipes/{rid}")["facts"]["source"] == "estimate"
    ana("PUT", path, {"use": "site"})  # what the site said was kept all along
    assert ana.get(path)["source"] == "site" and ana.get(path)["facts"] == {"calories": 300, "protein": 9}
    ana("PUT", path, {"use": "person", "facts": {}}, status=400)
    ana("PUT", path, {"use": "magic"}, status=400)
    people["ben"]("PUT", path, {"use": "ingredients"}, status=403)
    ana("DELETE", f"/api/recipes/{rid}")


def food_id(name):
    with db.session() as con:
        return con.execute("SELECT id FROM foods WHERE name=?", (name,)).fetchone()[0]


def test_changing_what_a_food_contains(ana, people):
    admin = people["admin"]
    rid = ana(
        "POST",
        "/api/recipes",
        {"title": "Rice", "servings": 1, "ingredients": ["100 g rice"], "steps": ["Boil."]},
    )["id"]
    calories = lambda: ana.get(f"/api/recipes/{rid}")["facts"]["facts"]["calories"]
    before, path = calories(), f"/api/names/food/{food_id('rice')}/facts"
    shown = admin.get(path)
    assert shown["source"] == "table" and shown["values"] == shown["built_in"] and before > 300
    admin("PUT", path, {"values": {**shown["values"], "calories": "111,5"}})
    assert calories() == 112 and admin.get(path)["source"] == "person"  # in every recipe, at once
    assert ana.get(f"/api/recipes/{rid}/nutrition")["lines"][0]["from"] == "person"
    for wrong in (
        {"calories": "lots"},
        {"fat": 1},
        {"calories": -1},
        {"calories": 5, "fat": 90, "carbs": 90},
    ):
        admin("PUT", path, {"values": wrong}, status=400)
    ana("PUT", path, {"values": None}, status=403)
    admin("PUT", path, {"values": None})
    assert calories() == before
    admin.get("/api/names/food/999999/facts", status=404)
    ana("DELETE", f"/api/recipes/{rid}")


GOOD = {
    "calories": 335,
    "fat": 2,
    "saturated_fat": 0.4,
    "cholesterol": 0,
    "sodium": 10,
    "carbs": 70,
    "fiber": 10,
    "sugar": 3,
    "protein": 11,
    "cup": 120,
    "each": None,
}


@pytest.fixture
def ai_on(people, monkeypatch):
    """AI that answers from a list, without a service."""
    answers = {}

    def ask(settings, system, text, schema, picture=None):
        """Answers questions in JSON. It can't read whole pages."""
        if not text.startswith(("[", "{")):
            raise ai.AIError("can't read that")
        return answers["say"](json.loads(text))

    monkeypatch.setattr(ai, "_ask", ask)
    people["admin"]("PUT", "/api/settings", {"ai_provider": "ollama", "ai_model": "x"})
    yield answers
    people["admin"]("PUT", "/api/settings", {"ai_provider": "off"})


def test_ai_fills_in_foods_that_nobody_knows(ana, people, ai_on):
    asked = []

    def say(names):
        asked.append(names)
        return {"foods": [{"name": name, **GOOD} for name in names if name != "zorble"]}

    ai_on["say"] = say
    rid = ana(
        "POST",
        "/api/recipes",
        {
            "title": "Odd",
            "servings": 2,
            "ingredients": ["2 cups quibble flakes", "1 cup zorble"],
            "steps": ["Mix."],
        },
    )["id"]
    assert ana.get(f"/api/recipes/{rid}")["facts"]["source"] == ""
    people["admin"]("PUT", "/api/settings", {"ai_nutrition": False})
    assert facts.look_up() == 0 and not asked
    people["admin"]("PUT", "/api/settings", {"ai_nutrition": True})
    while facts.look_up():
        pass
    assert any("quibble flakes" in names for names in asked)
    lines = ana.get(f"/api/recipes/{rid}/nutrition")["lines"]
    assert lines[0]["from"] == "ai" and lines[0]["facts"]["calories"] == pytest.approx(804)
    assert lines[1]["from"] == "" and facts.look_up() == 0  # it isn't asked again about what it didn't know
    assert people["admin"]("POST", f"/api/names/food/{food_id('zorble')}/facts/ai", status=400)[
        "error"
    ].startswith("The AI doesn't")
    assert (
        people["admin"]("POST", f"/api/names/food/{food_id('quibble flakes')}/facts/ai")["values"]["protein"]
        == 11
    )
    ana("DELETE", f"/api/recipes/{rid}")
    with db.session() as con:
        con.execute("DELETE FROM food_facts")
        nutrition.load_own(con)


@pytest.mark.parametrize(
    "changes,sure",
    [
        ({}, True),
        ({"calories": 900}, False),
        ({"protein": 60}, False),
        ({"fat": -1}, False),
        ({"sugar": 90}, False),
        ({"calories": 20}, False),
    ],
)
def test_answers_that_cant_be_true(changes, sure):
    values = {name: value for name, value in {**GOOD, **changes}.items() if value is not None}
    assert ai.believable(values) is sure


def test_the_built_in_table_is_believable():
    """The same check for our own table, except for alcohol, whose calories aren't in the other values.

    In two of the official entries that are used, the sugar was measured apart and is a little more than the carbs. Citric acid gives
    energy, but is none of the three.
    """
    odd = [
        name for name, (row, _, _) in nutrition._read_table()[0].items()
        if not ai.believable({key: row[key] for key in ("calories", "fat", "saturated_fat", "carbs", "sugar", "protein")})
    ]  # fmt: skip
    alcohol = re.compile(
        r"extract|wine|champagne|vodka|rum|bourbon|tequila|brandy|gin|sherry|vermouth|sake|mirin|liqueur|aperol|bitters|irish cream|amaretto|menthe|ouzo"
        r"|whiskey|mezcal|calvados|cognac|port$|madeira|chartreuse|limoncello|schnapps|creme de|campari|pimm|jagermeister|kirsch|grappa"
        r"|cachaca|southern comfort|everclear|absinthe|vanilla bean|advocaat|soju|baijiu|aquavit"
    )
    assert [name for name in odd if not alcohol.search(name)] == ["deli turkey", "fry sauce", "citric acid"]


# --- links to the recipe -------------------------------------------------------------------------

HERE = "https://ideas.test/dinners"


@pytest.mark.parametrize(
    "body,target",
    [
        ('<a href="https://sams.test/hot-honey-salmon">Get the full recipe</a>', "https://sams.test/hot-honey-salmon"),
        ('<p>Recipe from <a href="https://sams.test/pear-pie">Sam\'s Kitchen</a></p>', "https://sams.test/pear-pie"),
        ('<a href="/2024/pear-pie">See the recipe</a><a href="/more">See all our recipes</a>', "https://ideas.test/2024/pear-pie"),
        ('<a href="https://a.test/x-y">Get the recipe</a><a href="https://b.test/x-y">Get the recipe</a>', None),
        ('<a href="#recipe">Jump to recipe</a><a href="https://facebook.com/x/y">Recipe on Facebook</a>', None),
        ('<a href="https://a.test/some-shop-page">Buy the pan</a>', None),
    ],
)  # fmt: skip
def test_which_link_leads_to_the_recipe(body, target):
    assert links.recipe_link(f"<html><body>{body}</body></html>", HERE) == target


def test_a_pin():
    page = '<script type="application/json">{"pin": {"link": "https:\\/\\/sams.test\\/pear-pie", "title": "Pie"}}</script>'
    assert links.recipe_link(page, "https://www.pinterest.com/pin/1/") == "https://sams.test/pear-pie"
    assert links.recipe_link(page, HERE) is None


def test_every_recipe_on_a_list():
    page = """<nav><a href="/not-this-one">Menu</a></nav><article><h2><a href="https://a.test/hot-honey-salmon">Hot honey salmon</a></h2>
    <a href="https://a.test/hot-honey-salmon/">Get the recipe</a><a href="/red-lentil-dal">Get the recipe</a>
    <a href="/tag/a-b-c">Tag</a><a href="https://c.test/recipes/1234"><img alt="Pear tart"></a></article>"""
    assert [(one["title"], one["url"]) for one in links.all_recipes(page, HERE)] == [
        ("Hot honey salmon", "https://a.test/hot-honey-salmon"),
        ("Red lentil dal", "https://ideas.test/red-lentil-dal"),
        ("Pear tart", "https://c.test/recipes/1234"),
    ]


def test_importing_a_page_that_points_elsewhere(ana, web, people):
    got = ana("POST", "/api/import", {"url": web + "/points-to"})
    assert got["title"] and got["ingredients"] and got["source_url"].endswith("/jsonld")
    assert got["details"]["found_on"].endswith("/points-to") and any(
        "read there" in text for text in got["warnings"]
    )
    many = ana("POST", "/api/import", {"url": web + "/round-up"}, status=422)
    assert many["code"] == "links" and [one["title"] for one in many["links"]] == [
        "Hot honey salmon",
        "Pear pie",
    ]


def test_ai_picks_the_link(ana, web, ai_on):
    ai_on["say"] = lambda told: (
        {"number": next(link["number"] for link in told["links"] if "jsonld" in link["url"])}
        if "links" in told
        else {}
    )
    assert ana("POST", "/api/import", {"url": web + "/unclear"})["source_url"].endswith("/copy-of-jsonld")
    ai_on["say"] = lambda told: {"number": 0} if isinstance(told, dict) else {}
    assert ana("POST", "/api/import", {"url": web + "/unclear"}, status=422)["code"] == "links"
