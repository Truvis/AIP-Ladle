"""What can be used instead of an ingredient: the list, the amounts, the nutrition, and that none of it leaks into anything else."""

import re

import pytest

from app import config, db, nutrition, substitutes, upkeep
from app.ingredients import parse_block
from app.vocab import Vocab, key


@pytest.fixture(scope="module")
def v(tmp_path_factory):
    """The dictionary as it comes, in a database of its own: other tests delete foods."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(config, "DB_PATH", tmp_path_factory.mktemp("substitutes") / "ladle.db")
        db.init()
        con = db.connect()
    db.init()  # the values of the shared database again
    yield Vocab(con)
    con.close()


def lines(v, *texts):
    """What a recipe page gets for some ingredients."""
    with db.session() as con:
        return substitutes.for_items(con, v, parse_block(list(texts), v))


def said(sub):
    """A substitute as text: "0.875 cup vegetable oil + 0.5 tsp salt"."""
    return " + ".join(
        f"{part['qty']:g} {part['unit']} {part['name']}".replace("  ", " ") for part in sub["parts"]
    )


# --- the list ------------------------------------------------------------------------------------


def test_every_line_of_the_list_can_be_used(v):
    """Each food is a standard name, and everything that is offered has an amount, a known food and a weight."""
    names = {food["name"].lower() for food in v.foods.values()}
    seen = set()
    for food, words, amount, instead, note in substitutes.read_seed():
        assert food in names, food
        assert (food, words, instead) not in seen, f"twice: {food}, {instead}"
        seen.add((food, words, instead))
        assert not note or note.endswith("."), note
        for part in substitutes._pieces(instead, v):
            assert part["qty"], instead
            if part["original"] != "2 cans jackfruit":  # nobody knows what those weigh
                assert part["food"] and (part["food"] == "water" or substitutes._weight(part)), part[
                    "original"
                ]
    assert len(seen) > 1200 and len({food for food, *_ in seen}) > 450


def test_what_is_called_free_of_something_is(v):
    """Somebody with an allergy may go by the note, so it has to be true for every part of the substitute."""
    dairy = {
        "milk",
        "butter",
        "cheese",
        "cream",
        "yogurt",
        "parmesan",
        "ghee",
        "buttermilk",
        "feta",
        "mozzarella",
    }
    dairy |= {"ricotta", "mascarpone", "skyr", "paneer", "whey", "half-and-half", "cheddar", "sour"}
    plant = {
        "coconut milk",
        "coconut cream",
        "almond milk",
        "oat milk",
        "soy milk",
        "cashew milk",
        "rice milk",
        "cream of tartar",
    }
    plant |= {
        "peanut butter",
        "almond butter",
        "vegan butter",
        "butter beans",
        "butternut squash",
        "coconut butter",
    }
    wheat = {
        "flour",
        "bread",
        "breadcrumbs",
        "couscous",
        "bulgur",
        "seitan",
        "barley",
        "farro",
        "spaghetti",
        "crackers",
    }
    not_wheat = {
        "gluten-free flour",
        "almond flour",
        "coconut flour",
        "rice flour",
        "oat flour",
        "corn tortilla",
    }
    animal = dairy | {
        "eggs",
        "honey",
        "gelatin",
        "chicken",
        "beef",
        "pork",
        "bacon",
        "turkey",
        "fish",
        "shrimp",
        "anchovies",
    }
    nuts = {
        "almonds",
        "almond",
        "cashews",
        "walnuts",
        "pecans",
        "hazelnuts",
        "pistachios",
        "peanut",
        "peanuts",
        "nutella",
    }
    has = lambda text, foods: {word for word in re.findall(r"[a-z-]+", text) if word in foods}
    for food, _, _, instead, note in substitutes.read_seed():
        text = instead.lower()
        for name in plant:
            text = text.replace(name, "")
        without_wheat = instead.lower()
        for name in not_wheat:
            without_wheat = without_wheat.replace(name, "")
        plainly = re.sub(r"(?:not|has|have) [a-z, ]*(?:dairy|gluten|vegan|vegetarian)", "", note.lower())
        if "dairy free" in plainly or "vegan" in plainly:
            assert not has(text, dairy), (food, instead, note)
        if "vegan" in plainly:
            assert not has(text, animal), (food, instead, note)
        if "gluten free" in plainly or "gluten and soy free" in plainly:
            assert not has(without_wheat, wheat), (food, instead, note)
        if "nut free" in plainly:
            assert not has(instead.lower().replace("nutmeg", "").replace("coconut", ""), nuts), (
                food,
                instead,
                note,
            )
        if "egg free" in plainly:
            assert not re.search(r"\beggs?\b|mayonnaise", instead), (food, instead, note)


@pytest.mark.parametrize(
    "food,amount,instead",
    [  # what the charts of the extension services say, to be sure that nothing slipped
        ("buttermilk", "1 cup", "1 tbsp lemon juice + 15/16 cup milk"),
        ("baking powder", "1 tsp", "1/4 tsp baking soda + 1/2 tsp cream of tartar + 1/4 tsp cornstarch"),
        ("cornstarch", "1 tbsp", "2 tbsp all-purpose flour"),
        ("cake flour", "1 cup", "7/8 cup all-purpose flour + 2 tbsp cornstarch"),
        ("heavy cream", "1 cup", "1/3 cup butter + 3/4 cup milk"),
        ("half-and-half", "1 cup", "7/8 cup milk + 1 1/2 tbsp butter"),
        ("butter", "1 cup", "7/8 cup vegetable oil + 1/2 tsp salt"),
        ("allspice", "1 tsp", "1/2 tsp cinnamon + 1/2 tsp ground cloves"),
        ("ketchup", "1 cup", "1 cup tomato sauce + 1/2 cup sugar + 2 tbsp white vinegar"),
        ("honey", "1 cup", "1 1/4 cup sugar + 1/4 cup water"),
        ("self-rising flour", "1 cup", "1 cup all-purpose flour + 1 1/2 tsp baking powder + 1/4 tsp salt"),
        ("cream of tartar", "1/2 tsp", "1 1/2 tsp lemon juice"),
        ("tomato sauce", "1 cup", "3/8 cup tomato paste + 1/2 cup water"),
        ("mirin", "2 tbsp", "2 tbsp white wine + 1 tsp sugar"),
    ],
)
def test_proportions_from_the_charts(food, amount, instead):
    assert any(
        line[0] == food and line[2] == amount and line[3] == instead for line in substitutes.read_seed()
    )


# --- amounts -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line,wanted",
    [
        ("1 cup butter", "0.875 cup vegetable oil + 0.5 tsp salt"),
        ("2 sticks butter", "0.8711 cup vegetable oil + 0.4978 tsp salt"),  # 226 g, and a cup is 227
        ("226 g butter", "190 g vegetable oil + 0.4978 tsp salt"),
        ("1/2 cup unsalted butter", "0.4375 cup vegetable oil"),
        ("3 large eggs", "3 tbsp flaxseed + 9 tbsp water"),
        ("2 egg yolks", "2 tbsp heavy cream"),
        ("1 cup buttermilk", "1 tbsp lemon juice + 0.9375 cup milk"),
        ("250 g all-purpose flour", "210 g whole wheat flour"),
        ("1 lb ground beef", "1 lb ground turkey"),
        ("2 tbsp fresh basil", "2 tsp dried basil"),
        ("1 tsp dried basil", "1 tbsp basil"),
        ("4 cloves garlic", "0.5 tsp garlic powder"),
        ("8 oz cream cheese", "8 oz mascarpone"),
    ],
)
def test_amounts_go_with_the_recipe(v, line, wanted):
    (found,) = lines(v, line)
    offered = [said(sub) for sub in found["subs"]]
    assert wanted in offered, offered


def test_a_kind_gets_its_own_substitutes(v):
    """An egg yolk isn't replaced by applesauce, and browned butter not by something that doesn't melt."""
    yolk, white, whole = lines(v, "2 egg yolks", "3 egg whites", "2 eggs")
    assert "applesauce" not in str(yolk["subs"]) and "meringue powder" in str(white["subs"])
    assert "applesauce" in str(whole["subs"])


def test_lines_that_cant_have_one(v):
    """Two foods in one line, no food, or no amount: nothing is made up."""
    both, nothing, salt = lines(v, "1 cup butter and 2 eggs", "a zorgblatt", "salt to taste")
    assert both["subs"] == [] and nothing["subs"] == [] and nothing["facts"] is None
    assert salt["facts"] is None
    assert all(
        sub["facts"] is None and sub["for"] for sub in salt["subs"]
    ), "the amount it is for is said instead"


def test_nutrition_of_a_substitute(v):
    """The same numbers as if the recipe had been written with the substitute."""
    pairs = (
        ("1 cup butter", "0.875 cup vegetable oil + 0.5 tsp salt", ["7/8 cup vegetable oil", "1/2 tsp salt"]),
    )
    pairs += (("1 lb ground beef", "1 lb ground turkey", ["1 lb ground turkey"]),)
    pairs += (("2 cups milk", "2 cup oat milk", ["2 cups oat milk"]),)
    for line, wanted, written in pairs:
        (found,) = lines(v, line)
        sub = next(sub for sub in found["subs"] if said(sub) == wanted)
        items = [upkeep.with_aisle(v, item) for item in parse_block(written, v)]
        direct = nutrition.estimate(items, 1)[0]
        assert sub["facts"]["calories"] == pytest.approx(direct["calories"], abs=3)
        assert sub["facts"]["sodium"] == pytest.approx(direct["sodium"], rel=0.03, abs=3)


def test_the_lines_add_up_to_the_label(v):
    """What the ingredients add, together, is what the label is worked out from."""
    texts = [
        "1 1/2 lb shrimp",
        "1/4 cup butter",
        "2 tsp salt",
        "1 cauliflower",
        "5 cloves garlic",
        "2 cups vegetable oil, for frying",
    ]
    items = [upkeep.with_aisle(v, item) for item in parse_block(texts, v)]
    whole = nutrition.estimate(items, 4)[0]
    added = lines(v, *texts)
    for name in ("calories", "fat", "carbs", "protein", "sodium"):
        together = sum(line["facts"][name] for line in added if line["facts"]) / 4
        assert together == pytest.approx(whole[name], rel=0.02, abs=2), name


# --- through the app -----------------------------------------------------------------------------


@pytest.fixture
def bread(people):
    """A recipe to look at."""
    ana = people["ana"]
    sent = {
        "title": "Milk Bread",
        "servings": 4,
        "ingredients": ["2 cups milk", "1/2 cup butter"],
        "steps": ["Bake."],
    }
    rid = ana("POST", "/api/recipes", sent)["id"]
    yield rid
    ana("DELETE", f"/api/recipes/{rid}")


def test_nothing_shows_anywhere_else(people, bread):
    """Not in the recipe, its tags, the search, a shopping list or an export."""
    ana = people["ana"]
    ana.get(f"/api/recipes/{bread}/ingredients")
    recipe = ana.get(f"/api/recipes/{bread}")
    assert "margarine" not in str(recipe) and "oat milk" not in str(recipe)
    for query in ("q=margarine", "with=margarine", "with=oat milk", "q=almond"):
        assert ana.get(f"/api/recipes?{query}")["recipes"] == []
    items = ana("POST", "/api/lists/preview", {"recipes": [{"id": bread}]})["items"]
    assert {item["name"] for item in items} == {"milk", "butter"}
    assert "margarine" not in str(ana.get("/api/export"))


def test_who_may_look(people, bread):
    ana, bob, guest = people["ana"], people["ben"], people["guest"]
    ana("PUT", f"/api/recipes/{bread}", {**ana.get(f"/api/recipes/{bread}"), "visibility": "private"})
    bob.get(f"/api/recipes/{bread}/ingredients", status=404)
    guest.get(f"/api/recipes/{bread}/ingredients", status=404)
    token = ana("POST", f"/api/recipes/{bread}/share", {"on": True})["token"]
    assert (
        len(guest.get(f"/api/shared/{token}/ingredients")["lines"]) == 2
    )  # with the link, everything on the page
    guest.get("/api/shared/not-a-token/ingredients", status=404)
    for path in ("/api/substitutes", "/api/nutrition"):
        ana.get(path, status=403)
        guest.get(path, status=401)


def test_changing_the_list(people, bread):
    boss, ana = people["admin"], people["ana"]
    offered = lambda: [said(sub) for sub in ana.get(f"/api/recipes/{bread}/ingredients")["lines"][0]["subs"]]
    mine = {
        "food": "milk",
        "amount": "1 cup",
        "instead": "1/2 cup heavy cream + 1/2 cup water",
        "note": "Leave out {1 tbsp}.",
    }
    made = boss("POST", "/api/substitutes", mine)["id"]
    assert "1 cup heavy cream + 1 cup water" in offered()
    boss("POST", "/api/substitutes", {**mine, "id": made, "instead": "1 cup goat milk"})
    assert "2 cup goat milk" in offered() and "1 cup heavy cream + 1 cup water" not in offered()
    # A built-in one: changed, taken off, and put back
    milk = lambda: next(food for food in boss.get("/api/substitutes")["foods"] if food["name"] == "milk")
    oat = next(sub for sub in milk()["subs"] if sub["instead"] == "1 cup oat milk")
    boss("POST", "/api/substitutes", {**oat, "food": "milk", "instead": "3/4 cup oat milk"})
    assert "1.5 cup oat milk" in offered()
    boss("DELETE", f"/api/substitutes/{oat['id']}")
    assert not any(re.search(r"\boat milk", text) for text in offered())
    with db.session() as con:  # the next start, also of a new version, leaves it that way
        con.execute("UPDATE settings SET value='\"old\"' WHERE key='substitutes_version'")
        substitutes.load(con)
    assert not any(re.search(r"\boat milk", text) for text in offered())
    boss("POST", f"/api/substitutes/{oat['id']}/reset")
    assert "2 cup oat milk" in offered()
    boss("DELETE", f"/api/substitutes/{made}")
    boss("DELETE", f"/api/substitutes/{made}", status=404)
    assert all(not sub["state"] for sub in milk()["subs"])


@pytest.mark.parametrize(
    "change,words",
    [
        ({"food": "zorgblatt"}, "from the list"),
        ({"food": ""}, "Choose a food"),
        ({"amount": ""}, "amount that is replaced"),
        ({"amount": "some"}, "needs a number"),
        ({"instead": ""}, "what to use instead"),
        ({"instead": "oat milk"}, "an amount too"),
        ({"instead": "1 cup oat milk + salt"}, "an amount too"),
        ({"id": 999999}, "already removed"),
    ],
)
def test_mistakes_in_the_form(people, change, words):
    sent = {"food": "milk", "amount": "1 cup", "instead": "1 cup oat milk", **change}
    status = 404 if "id" in change else 400
    assert words in people["admin"]("POST", "/api/substitutes", sent, status=status)["error"]


def test_the_table_of_foods(people, bread):
    """Every food with its numbers and where they are from, and changing one for all recipes, also for a kind of it."""
    boss, ana = people["admin"], people["ana"]
    foods = {food["name"]: food for food in boss.get("/api/nutrition")["foods"]}
    assert len(foods) > 750
    assert foods["butter"]["from"].startswith("u1001 Butter, salted") and foods["butter"]["source"] == "table"
    assert foods["milk"]["uses"] >= 1 and foods["milk"]["values"]["cup"] == 244
    sourced = sum(bool(food["from"]) for food in foods.values())
    assert sourced > 0.95 * len(foods)
    before = ana.get(f"/api/recipes/{bread}")["facts"]["facts"]["calories"]
    path = f"/api/names/food/{foods['milk']['id']}/facts"
    values = boss.get(path)["values"]
    boss("PUT", path, {"values": {**values, "calories": 161}})
    after = ana.get(f"/api/recipes/{bread}")["facts"]["facts"]["calories"]
    assert after - before == pytest.approx((161 - values["calories"]) * 4.88 / 4, abs=2)
    boss("PUT", path, {"values": None})
    assert ana.get(f"/api/recipes/{bread}")["facts"]["facts"]["calories"] == before
    # One kind: skim milk has numbers of its own, and changing those leaves ordinary milk alone
    kind = next(one for one in foods["milk"]["kinds"] if "skim" in one["words"])
    boss("PUT", path, {"kind": kind["words"], "values": {**kind["values"], "calories": 99}})
    assert ana.get(f"/api/recipes/{bread}")["facts"]["facts"]["calories"] == before
    found = boss.get(f"{path}?kind={kind['words']}")
    assert found["values"]["calories"] == 99 and found["source"] == "person"
    assert found["built_in"]["calories"] == kind["values"]["calories"]
    sent = {"title": "Skim", "servings": 1, "ingredients": ["100 g skim milk"], "steps": ["Drink."]}
    skim = ana("POST", "/api/recipes", sent)["id"]
    assert ana.get(f"/api/recipes/{skim}")["facts"]["facts"]["calories"] == 99
    boss("PUT", path, {"kind": kind["words"], "values": None})
    assert ana.get(f"/api/recipes/{skim}")["facts"]["facts"]["calories"] == round(kind["values"]["calories"])
    boss("PUT", path, {"kind": "no such kind", "values": None}, status=404)
    ana("DELETE", f"/api/recipes/{skim}")


def test_names_in_the_list_have_no_double(v):
    """Two foods whose names mean the same would each show only half of the substitutes."""
    foods = {food for food, *_ in substitutes.read_seed()}
    assert len({key(food) for food in foods}) == len(foods)


def test_weighed_ingredients_get_weighed_substitutes(v):
    """A recipe in grams or ounces is made with scales, so what goes in instead is weighed too."""
    recipe = [
        "5 oz feta, crumbled",
        "250 g all-purpose flour",
        "2 lb ricotta",
        "1 cup sour cream",
        "10 g butter",
    ]
    found = [[said(sub) for sub in line["subs"]] for line in lines(v, *recipe, "8 oz butter")]
    feta, flour, ricotta, cream, little, butter = found
    assert any(re.fullmatch(r"[45](\.\d+)? oz goat cheese", text) for text in feta), feta
    assert any(" oz tofu + " in text and " tsp salt" in text for text in feta), feta
    assert any(re.match(r"\d+ g ", text) for text in flour), flour
    assert ricotta and all(" lb " in text or " oz " in text for text in ricotta), ricotta
    assert not any(" g " in text or " oz " in text for text in cream + little), (cream, little)
    # Ounces of a liquid could be taken for fluid ounces
    assert any(re.match(r"0\.8\d+ cup vegetable oil", text) for text in butter), butter


# --- searching for recipes in which something works as a substitute ------------------------------


@pytest.fixture(scope="module")
def grains(people):
    """Recipes without rice in which rice could be used, one with it, and one of somebody else that is private."""
    ana, ben = people["ana"], people["ben"]
    recipes = [
        (ana, "Couscous bowl", ["1 cup couscous", "1 can chickpeas"], "public"),
        (ana, "Risotto of old", ["4 cups water", "1 cup rice"], "public"),
        (ana, "Quinoa and beef", ["1 cup quinoa", "1 lb ground beef"], "public"),
        (ben, "Hidden couscous", ["1 cup couscous"], "private"),
        (ana, "Meringue shells", ["3 egg whites", "1 cup sugar"], "public"),
        (ana, "Plain cakes", ["2 eggs", "1 cup flour"], "public"),
    ]
    made = []
    for who, title, ingredients, visibility in recipes:
        sent = {"title": title, "ingredients": ingredients, "steps": ["Cook."], "visibility": visibility}
        made.append((who, who("POST", "/api/recipes", sent)["id"]))
    yield people
    for who, rid in made:
        who("DELETE", f"/api/recipes/{rid}")


def found(who, query):
    """What a search gives, as ({title: what would be replaced}, the whole answer)."""
    answer = who.get(f"/api/recipes?limit=200&{query}")
    said = {recipe["title"]: recipe.get("instead") for recipe in answer["recipes"]}
    return said, answer


def test_recipes_in_which_rice_could_be_used(grains):
    plain, answer = found(grains["ana"], "with=rice")
    assert "Risotto of old" in plain and "Couscous bowl" not in plain
    wide, more = found(grains["ana"], "with=rice&subs=1")
    assert (
        wide["Couscous bowl"] == [{"use": "rice", "for": "couscous"}]
        or wide["Couscous bowl"][0]["for"] == "couscous"
    )
    assert wide["Risotto of old"] is None and "Quinoa and beef" in wide
    assert "Hidden couscous" not in wide and "Plain cakes" not in wide
    assert answer["with_subs"] == more["total"] - answer["total"] > 0 == more["with_subs"]
    titles = [recipe["title"] for recipe in more["recipes"]]
    having = [title for title in titles if wide[title] is None]
    assert titles[: len(having)] == having  # those that have it themselves come first
    assert "Hidden couscous" in found(grains["ben"], "with=rice&subs=1")[0]


def test_typing_the_ingredient_in_the_search_does_the_same(grains):
    plain, answer = found(grains["ana"], "q=rice")
    wide, more = found(grains["ana"], "q=rice&subs=1")
    assert "Couscous bowl" in wide and "Couscous bowl" not in plain
    assert answer["with_subs"] == more["total"] - answer["total"]
    assert found(grains["ana"], "q=meringue")[1]["with_subs"] == 0  # not a food


def test_a_substitute_for_one_kind_only(grains):
    """Applesauce replaces an egg, but not the whites of a meringue. Something for whites isn't offered for whole eggs."""
    wide, _ = found(grains["ana"], "with=applesauce&subs=1")
    assert "Plain cakes" in wide and "Meringue shells" not in wide
    wide, _ = found(grains["ana"], "with=egg substitute&subs=1")
    assert "Meringue shells" in wide and "Plain cakes" in wide


def test_substitutes_together_with_other_filters(grains):
    wide, answer = found(grains["ana"], "with=rice&with=ground beef&without=chickpeas&subs=1")
    assert "Quinoa and beef" in wide and "Couscous bowl" not in wide
    both, _ = found(grains["ana"], "with=rice&with=ground turkey&subs=1")
    assert {swap["for"] for swap in both["Quinoa and beef"]} == {"quinoa", "ground beef"}
    pages = [found(grains["ana"], f"with=rice&subs=1&sort=title&limit=1&offset={n}")[1] for n in range(2)]
    assert pages[0]["recipes"][0]["id"] != pages[1]["recipes"][0]["id"]


def test_a_substitute_for_a_range(people):
    """For "2-3 cups milk" the substitute is worked out for what lies in the middle."""
    body = {"title": "Range", "ingredients": ["2-3 cups milk"], "steps": ["Warm the milk."]}
    rid = people["ana"]("POST", "/api/recipes", body)["id"]
    [line] = people["ana"].get(f"/api/recipes/{rid}/ingredients")["lines"]
    people["ana"]("DELETE", f"/api/recipes/{rid}")
    assert "2.5 cup oat milk" in [said(sub) for sub in line["subs"]], [said(sub) for sub in line["subs"]]
