"""The pantry with amounts, shopping that takes it into account, calendar ideas and collections. See kitchen.py."""

from datetime import date

import pytest

from app import db, kitchen
from app.vocab import Vocab

TODAY = date.today().isoformat()


@pytest.fixture
def ana(people):
    """Ana, with an empty kitchen before and after."""
    person = people["ana"]

    def clear():
        for recipe in person.get("/api/recipes?mine=1&limit=200")["recipes"]:
            person("DELETE", f"/api/recipes/{recipe['id']}")
        for food in person.get("/api/pantry")["foods"]:
            person("POST", "/api/pantry", {"remove": food["id"]})
        for one in person.get("/api/lists")["lists"]:
            person("DELETE", f"/api/lists/{one['id']}")
        for entry in person.get("/api/plan?from=2000-01-01&to=2100-01-01")["entries"]:
            person("DELETE", f"/api/plan/{entry['id']}")

    clear()
    yield person
    clear()


def shelf(person):
    """The pantry as {name: food}."""
    return {food["name"]: food for food in person.get("/api/pantry")["foods"]}


def add(person, title, *lines, servings=4):
    """Save a recipe and return its id."""
    return person(
        "POST", "/api/recipes", {"title": title, "ingredients": lines, "steps": ["x"], "servings": servings}
    )["id"]


# --- the pantry ----------------------------------------------------------------------------------


def test_adding_what_there_is(ana):
    got = ana(
        "POST",
        "/api/pantry",
        {
            "add": "2 lb rice, 3 (15 oz) cans black beans, salt\n4 servings oats, 1,5 l milk, see below, nori or rice"
        },
    )
    assert got == {"added": ["rice", "black beans", "salt", "oats", "milk", "nori"], "unknown": ["see below"]}
    foods = shelf(ana)
    look = lambda name: tuple(foods[name][column] for column in ("qty", "unit", "pack_qty", "pack_unit"))
    assert look("rice") == (2, "lb", None, "") and look("salt") == (None, "", None, "")
    assert look("black beans") == (3, "can", 15, "oz") and look("oats") == (4, "serving", None, "")
    assert look("milk") == (1.5, "l", None, "")
    # More of the same is added up, in the unit that is there. Something that is always there stays so.
    ana("POST", "/api/pantry", {"add": "8 oz rice, 2 cups milk, salt"})
    foods = shelf(ana)
    assert (
        look("rice")[0] == 2.5
        and look("milk")[0] == pytest.approx(1.973, abs=0.002)
        and look("salt")[0] is None
    )
    # An amount that can't be compared replaces the old one, which would otherwise be wrong for ever
    ana("POST", "/api/pantry", {"add": "3 bags rice"})
    assert (shelf(ana)["rice"]["qty"], shelf(ana)["rice"]["unit"]) == (3, "bag")


def test_measures_of_your_own(ana):
    ana("POST", "/api/pantry", {"add": "2 cans black beans, 2 lb rice"})
    foods = shelf(ana)
    change = lambda name, status=200, **values: ana(
        "PATCH", f"/api/pantry/{foods[name]['id']}", values, status=status
    )
    beans = change("black beans", pack_qty=15, pack_unit="ounces", serving_qty=0.5, serving_unit="cups")[
        "food"
    ]
    assert (beans["pack_unit"], beans["serving_unit"]) == ("oz", "cup")
    assert beans["servings"] == pytest.approx(6.8, abs=0.1)  # 30 oz are 850 g, and half a cup weighs 86 g
    rice = change("rice", serving_qty=45, serving_unit="g", expires="2030-01-31", note="Top shelf")["food"]
    assert (rice["servings"], rice["expires"], rice["note"]) == (20.2, "2030-01-31", "Top shelf")
    assert change("rice", qty=3, unit="serving")["food"]["servings"] == 3
    assert change("rice", qty=0)["food"]["qty"] == 0 and change("rice", qty=None)["food"]["qty"] is None
    assert "weight or volume" in change("rice", pack_unit="can", status=400)["error"]
    assert "Choose a date" in change("rice", expires="soon", status=400)["error"]
    change("rice", qty=-5)  # nonsense counts as no amount
    assert shelf(ana)["rice"]["qty"] is None
    ana("PATCH", "/api/pantry/999999", {"qty": 1}, status=404)


def test_the_pantry_of_another_household(ana, people):
    ana("POST", "/api/pantry", {"add": "2 lb rice"})
    rice = shelf(ana)["rice"]["id"]
    assert people["ben"].get("/api/pantry")["foods"] == []
    people["ben"]("PATCH", f"/api/pantry/{rice}", {"qty": 9}, status=404)
    people["ben"]("POST", "/api/pantry", {"remove": rice})
    assert shelf(ana)["rice"]["qty"] == 2
    assert people["guest"].raw("GET", "/api/pantry").status_code == 401


# --- shopping ------------------------------------------------------------------------------------


def test_only_what_is_missing_is_bought(ana):
    rid = add(
        ana,
        "Bowls",
        "2 cans black beans",
        "1 cup rice",
        "1 lb ground beef",
        "2 tbsp olive oil",
        "3 eggs",
        "1 bunch kale",
        "1 tsp salt",
    )
    ana(
        "POST",
        "/api/pantry",
        {"add": "3 cans black beans, 2 lb rice, 8 oz ground beef, olive oil, 0 eggs, 200 ml kale"},
    )
    items = {
        item["name"]: item for item in ana("POST", "/api/lists/preview", {"recipes": [{"id": rid}]})["items"]
    }
    enough = {name for name, item in items.items() if item["in_pantry"]}
    assert enough == {"black beans", "rice", "olive oil"}  # cups of rice were compared with pounds
    assert items["ground beef"]["amounts"] == [{"qty": 0.5, "unit": "lb"}]
    assert items["ground beef"]["have"] == {"qty": 8, "unit": "oz"}
    assert items["eggs"]["amounts"] == [{"qty": 3, "unit": ""}] and items["eggs"]["have"]["qty"] == 0
    assert items["salt"]["have"] is None and items["olive oil"]["have"] is None
    # For twice the servings, two cans more than there are
    items = {
        item["name"]: item
        for item in ana("POST", "/api/lists/preview", {"recipes": [{"id": rid, "servings": 8}]})["items"]
    }
    assert items["black beans"]["amounts"] == [{"qty": 1, "unit": "can"}]


def test_amounts_that_cannot_be_compared(ana):
    rid = add(ana, "Odd", "2 packages flumpet")
    ana("POST", "/api/pantry", {"add": "300 ml flumpet"})
    item = ana("POST", "/api/lists/preview", {"recipes": [{"id": rid}]})["items"][0]
    assert item["unsure"] and item["in_pantry"] and item["amounts"] == [{"qty": 2, "unit": "package"}]


def test_amounts_inside_the_text_are_bought(ana):
    rid = add(ana, "Slaw", "a small wedge of purple cabbage (about 2 cups)", "juice of 2 limes", "1 lime")
    items = {
        item["name"]: item["amounts"]
        for item in ana("POST", "/api/lists/preview", {"recipes": [{"id": rid}]})["items"]
    }
    assert items == {"red cabbage": [{"qty": 2, "unit": "cup"}], "lime": [{"qty": 3, "unit": ""}]}


def test_cooking_uses_the_pantry_up(ana):
    rid = add(
        ana, "Bowls", "2 cans black beans", "1 cup rice", "1 lb ground beef", "1 tsp salt", "1 bunch kale"
    )
    ana("POST", "/api/pantry", {"add": "3 cans black beans, 2 lb rice, 8 oz ground beef, salt"})
    changes = {
        one["name"]: one for one in ana("POST", "/api/pantry/use", {"id": rid, "servings": 4})["changes"]
    }
    assert set(changes) == {"black beans", "rice", "ground beef"}
    assert (changes["black beans"]["before"], changes["black beans"]["after"]) == (3, 1)
    assert shelf(ana)["ground beef"]["qty"] == 0 and shelf(ana)["rice"]["qty"] == pytest.approx(
        1.581, abs=0.002
    )
    # What has run out doesn't count for "what can I make?"
    assert ana.get("/api/recipes?pantry=1")["recipes"][0]["missing"] == ["ground beef", "kale"]
    for one in changes.values():  # undo
        ana("PATCH", f"/api/pantry/{one['id']}", {"qty": one["before"], "unit": one["unit"]})
    assert shelf(ana)["black beans"]["qty"] == 3
    ana("POST", "/api/pantry/use", {"id": 999999}, status=404)


def test_from_the_shopping_list_to_the_pantry(ana):
    ana("POST", "/api/pantry", {"add": "1 lb rice"})
    list_id = ana("POST", "/api/lists", {"name": "L"})["id"]
    ana("POST", f"/api/lists/{list_id}/items", {"text": "2 lb rice\n1 dozen eggs\nflumpet\nsee note 3\nmilk"})
    for item in ana.get(f"/api/lists/{list_id}")["items"]:
        if item["name"] != "milk":
            ana("PATCH", f"/api/lists/{list_id}/items/{item['id']}", {"checked": True})
    got = ana("POST", f"/api/lists/{list_id}/to-pantry")
    assert got["added"] == ["rice", "eggs", "flumpet"] and got["kept"] == ["see note 3"]
    foods = shelf(ana)
    assert foods["rice"]["qty"] == 3 and foods["eggs"]["qty"] == 12 and foods["flumpet"]["qty"] is None
    assert [item["name"] for item in ana.get(f"/api/lists/{list_id}")["items"]] == ["see note 3", "milk"]


def test_two_foods_on_one_typed_line(ana):
    list_id = ana("POST", "/api/lists", {"name": "L"})["id"]
    ana("POST", f"/api/lists/{list_id}/items", {"text": "salt and pepper\nbutter or margarine"})
    assert [item["name"] for item in ana.get(f"/api/lists/{list_id}")["items"]] == [
        "salt",
        "black pepper",
        "butter",
    ]


# --- calendar ideas ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "title,foods",
    [
        ("chicken+rice", ["chicken", "rice"]),
        ("Chicken & Rice with green beans", ["chicken", "rice", "green beans"]),
        ("Salmon, broccoli and potatoes", ["salmon", "broccoli", "potatoes"]),
        ("Taco night", []),
        ("Dinner at Mia's", []),
        ("Leftover chicken", []),
        ("rice + rice", ["rice"]),
    ],
)
def test_foods_in_an_idea(people, title, foods):
    with db.session() as con:
        assert [food["name"] for food in kitchen.idea_foods(Vocab(con), title)] == foods


def test_ideas_on_the_calendar(ana, people):
    ideas = ana.get("/api/plan/ideas")
    assert "chicken + rice" in ideas["usual"] and "rice" in ideas["parts"]["Side"] and ideas["recent"] == []
    entries = [
        {"day": TODAY, "title": title} for title in ("chicken + rice", "Chicken + rice", "Dinner at Mia's")
    ]
    ids = ana("POST", "/api/plan", {"entries": entries})["ids"]
    planned = ana.get(f"/api/plan?from={TODAY}&to={TODAY}")["entries"]
    assert planned[0]["foods"] == ["chicken", "rice"] and planned[2]["foods"] == []
    ideas = ana.get("/api/plan/ideas")
    assert ideas["recent"][0].lower() == "chicken + rice" and len(ideas["recent"]) == 2
    assert "chicken + rice" not in ideas["usual"]
    assert people["ben"].get("/api/plan/ideas")["recent"] == []  # another household
    items = ana(
        "POST", "/api/lists/preview", {"recipes": [{"title": "chicken + rice"}, {"title": "Taco night"}]}
    )["items"]
    assert {item["name"] for item in items} == {"chicken", "rice"}
    ana("PATCH", f"/api/plan/{ids[0]}", {"title": "salmon + rice"})
    assert ana.get(f"/api/plan?from={TODAY}&to={TODAY}")["entries"][0]["foods"] == ["salmon", "rice"]


def test_every_ready_made_part_is_a_food(people):
    """What is offered has to work: each piece is a food the dictionary knows."""
    with db.session() as con:
        words = Vocab(con)
    odd = [
        name for names in kitchen.IDEA_PARTS.values() for name in names.split(", ") if not words.exactly(name)
    ]
    assert odd == ["salad"]


# --- collections ---------------------------------------------------------------------------------


def test_collections_keep_their_recipes(ana):
    one, two = add(ana, "One", "1 egg"), add(ana, "Two", "2 eggs")
    cid = ana("POST", "/api/collections", {"name": "Eggs", "add": [one]})["id"]
    inside = lambda: [
        recipe["title"] for recipe in ana.get(f"/api/recipes?collection={cid}&sort=title")["recipes"]
    ]
    has = lambda rid: next(
        c["has"] for c in ana.get(f"/api/collections?recipe={rid}")["collections"] if c["id"] == cid
    )
    assert inside() == ["One"] and has(one) and not has(two)
    ana("PATCH", f"/api/collections/{cid}", {"add": [two, two]})
    assert inside() == ["One", "Two"]
    # Changing the collection or a recipe in it, or reading everything again, takes nothing out
    ana("PATCH", f"/api/collections/{cid}", {"name": "All eggs", "visibility": "public"})
    ana("PUT", f"/api/recipes/{one}", {"title": "One", "ingredients": ["3 eggs"]})
    with db.session() as con:
        kitchen.Vocab(con)
        from app import upkeep

        upkeep.rebuild(con)
    assert inside() == ["One", "Two"]
    ana("PATCH", f"/api/collections/{cid}", {"remove": [one]})
    assert inside() == ["Two"] and not has(one)
    ana("DELETE", f"/api/collections/{cid}")
    assert ana.get("/api/recipes?mine=1")["total"] == 2
