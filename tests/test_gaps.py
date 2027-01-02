"""Why recipes miss something: the causes that Settings, Tools explains, and the reading mistakes that caused some of them.

Every page here is cut down from a real one that Ladle read less from than it says.
"""

import json

import pytest

from app import db, gaps, importer, page, steps
from app.ingredients import parse_block
from app.vocab import Vocab

LIST = "<h2>Ingredients</h2><ul><li>2 onions</li><li>1 cup milk</li><li>3 eggs</li></ul>"
METHOD = "<h2>Method</h2><ol><li>Chop the onions.</li><li>Cook them in the milk for 20 minutes.</li></ol>"


def facts(shown):
    """What is found on a page with this above the recipe."""
    return page.page_facts(importer.BeautifulSoup(f"<body>{shown}{LIST}{METHOD}</body>", "lxml"))


@pytest.mark.parametrize(
    "shown, wanted",
    {
        "<p>Serves 2-4 | Prep 10 min | Cook 25 min | Whole30 compliant</p>": (2, 10, 25, None),
        "<p>Serves: 4 | Total Time: 35 minutes</p>": (4, None, None, 35),
        "<b>Servings</b><i>4</i><p>Total time: 1 hour</p>": (4, None, None, 60),
        "<td>Servings</td><td>8</td><td>Time</td><td>60 minutes + cooling</td>": (8, None, None, 60),
        "<p>Serving Size: 4-6</p>": (4, None, None, None),
        "<p>Serving Size: 1 cup</p>": (None, None, None, None),
        "<dt>Makes</dt><dd>12 servings</dd><dt>Prep &amp; Cook Time</dt><dd>1 hour 20 minutes</dd>": (
            12,
            None,
            None,
            80,
        ),
        "<p>A dish of all time, with 4 uses</p>": (None, None, None, None),
    }.items(),
)
def test_what_a_page_says_next_to_its_recipe(shown, wanted):
    found = facts(shown)
    assert tuple(found.get(name) for name in ("servings", "prep_min", "cook_min", "total_min")) == wanted


def test_recipe_data_in_a_script_of_its_own():
    """A few sites hand their data to their own code instead of publishing it."""
    data = {
        "@context": "https://schema.org/",
        "@type": "Recipe",
        "name": "Bites",
        "recipeYield": "8",
        "totalTime": "PT30M",
        "recipeIngredient": ["2 cups flour"],
        "recipeInstructions": ["Mix.", "Bake."],
    }
    html = f"<body><script>if ([{json.dumps(data)}].length) run()</script><h1>Bites</h1></body>"
    found = importer.read_html(html, "https://example.com/bites")
    assert (found["title"], found["servings"], found["total_min"]) == ("Bites", 8, 30)
    broken = '<body><script>x = {"@type":"Recipe", nonsense</script>' + LIST + METHOD
    assert importer.read_html(broken, "https://example.com/recipes/onion-milk.html")["title"] == "Onion milk"


def test_steps_that_were_glued_together():
    rows = [
        {
            "section": "",
            "text": "Cook the pasta. Drain and set aside.2. Melt the butter.3. Add 1.5 cups milk.",
        }
    ]
    assert [row["text"] for row in importer._tidy_steps(rows)] == [
        "Cook the pasta. Drain and set aside.",
        "Melt the butter.",
        "Add 1.5 cups milk.",
    ]
    kept = [{"section": "", "text": "Heat to 180.5. Bake.9. No."}]
    assert len(importer._tidy_steps(kept)) <= 2  # numbers that don't follow each other aren't steps


@pytest.mark.parametrize(
    "text",
    [
        "Stir to combine the ingredients.",
        "Whisk until both ingredients dissolve and set aside.",
        "Divide the ingredients between 2 medium-size bowls.",
        "Let those ingredients rest for about ten minutes.",
        "Once the ingredients form a wet, sandy mixture, press it into the pan.",
        "I recommend measuring the ingredients in grams on a kitchen scale.",
        "Drizzle half of the vinaigrette over these ingredients.",
        "Stir until you achieve an even distribution of all ingredients.",
        "Put all the cake ingredients into a large bowl and beat.",
        "Combine the marinade ingredients (soy sauce, honey, garlic and ginger).",
    ],
)
def test_steps_that_leave_nothing_to_guess(text, people):
    """These were all counted as steps that leave the cook guessing."""
    with db.session() as con:
        lines = [
            "2 cups flour",
            "1 cup soy sauce",
            "2 tbsp honey",
            "3 cloves garlic",
            "1 tbsp ginger",
            "1 cup vinaigrette",
        ]
        items = parse_block(lines, Vocab(con))
    explained = steps.explain([{"section": "", "text": text}], items, "", "Chocolate Cupcakes")
    assert not steps.count_unclear(explained), explained
    real = steps.explain(
        [{"section": "", "text": "Mix the glaze ingredients."}], items, "", "Chocolate Cupcakes"
    )
    assert real[0]["unclear"] == "glaze"


def test_times_named_in_a_method():
    said = lambda *texts: gaps.minutes_in([{"text": text} for text in texts])
    assert said("Bake for 30 minutes. Let it rest 10 min.", "Chill for 1 to 2 hours.") == 130
    assert said("Cook 1½ hours.") == 90 and said("Marinate overnight.") == 480
    assert said("Keeps up to 3 days.", "Stir every 5 minutes.", "Store for 2 hours.") == 0
    assert said("After 10 minutes, turn it. Cook 5 minutes more.") == 5


@pytest.fixture
def library(people):
    """Recipes that each miss something, for another reason."""
    boss, ids = people["admin"], {}
    with db.session() as con:
        before = {row[0] for row in con.execute("SELECT id FROM recipes")}

    def add(name, **more):
        data = {"title": name, "ingredients": ["500 g flour", "200 g sugar", "4 eggs"], "servings": None}
        data |= {"steps": ["Mix it.", "Bake for 30 minutes."], "visibility": "public"}
        ids[name] = boss("POST", "/api/recipes", {**data, **more})["id"]

    add("By hand")
    add("Makes some", yield_text="24 cookies")
    for name in ("Never opened", "Opened", "Refused", "Gone"):
        add(name, source_url=f"https://example.com/{name.replace(' ', '-')}")
    add("No amounts", servings=4, ingredients=["flour", "sugar", "eggs"], total_min=10)
    add(
        "No values", servings=4, ingredients=["1 cup zorgle paste", "2 cups blip root", "1 egg"], total_min=10
    )
    add("Mixture", servings=4, total_min=10, steps=["Mix the glaze ingredients."])
    add("Notes", servings=4, total_min=10, steps=["Cook it, see notes."], source_url="https://example.com/n")
    with db.session() as con:
        con.execute("UPDATE recipes SET looked_at='2027-01-01 00:00:00' WHERE id=?", (ids["Opened"],))
        job = con.execute("INSERT INTO jobs(user_id, kind, state) VALUES(1, 'refetch', 'done')").lastrowid
        for name, code in (("Refused", "blocked"), ("Gone", "missing")):
            con.execute("INSERT INTO job_problems VALUES(?,?,?,?)", (job, ids[name], code, "Said no."))
    yield ids
    for rid in ids.values():
        boss("DELETE", f"/api/recipes/{rid}")
    with db.session() as con:
        con.execute("DELETE FROM jobs WHERE id=?", (job,))
        assert before == {row[0] for row in con.execute("SELECT id FROM recipes")}


def test_every_gap_has_a_cause(people, library):
    boss = people["admin"]

    def causes(gap):
        answer = boss("GET", f"/api/tools/gaps/{gap}")
        assert answer["total"] == boss("GET", f"/api/recipes?gap={gap}&limit=200")["total"]
        assert sum(cause["count"] for cause in answer["causes"]) == answer["total"]
        assert all(cause["fix"] and cause["text"] for cause in answer["causes"])
        names = {rid: name for name, rid in library.items()}
        return {names[row["id"]]: row for row in answer["recipes"] if row["id"] in names}, answer

    found, _ = causes("no_servings")
    assert {name: row["cause"] for name, row in found.items()} == {
        "By hand": "by_hand",
        "Makes some": "by_hand",
        "Never opened": "unread",
        "Opened": "silent",
        "Refused": "refused",
        "Gone": "gone",
    }
    assert found["Makes some"]["suggest"] == 24 and "24 cookies" in found["Makes some"]["from"]
    assert found["By hand"]["suggest"] is None and "weighs about" in found["By hand"]["from"]
    assert found["Refused"]["detail"] == "Said no."
    found, _ = causes("no_time")
    assert found["By hand"]["suggest"] is None and "30 minutes" in found["By hand"]["from"]
    found, answer = causes("no_nutrition")
    assert found["By hand"]["cause"] == "no_servings" and found["No amounts"]["cause"] == "no_amounts"
    assert found["No values"]["cause"] == "no_values"
    assert {"zorgle paste", "blip root"} <= {food["name"] for food in answer["foods"]}
    found, _ = causes("unclear")
    assert (
        found["Mixture"]["cause"] == "mixture"
        and found["Mixture"]["detail"] == "Step 1: what is in the glaze"
    )
    assert found["Notes"]["cause"] == "notes"
    found, _ = causes("estimated")
    assert "By hand" not in found
    for gap in ("no_picture", "no_steps", "no_notes", "odd_nutrition"):
        causes(gap)
    boss("GET", "/api/tools/gaps/unread", status=404)
    boss("GET", "/api/tools/gaps/nonsense", status=404)
    people["ana"]("GET", "/api/tools/gaps/no_time", status=403)
    people["guest"]("GET", "/api/tools/gaps/no_time", status=401)


def test_filling_in_numbers(people, library):
    boss = people["admin"]
    one, other = library["By hand"], library["Opened"]
    values = [{"id": one, "value": 8}, {"id": other, "value": 6}]
    assert boss("POST", "/api/tools/gaps/no_servings", {"values": values}) == {"changed": 2}
    recipe = boss("GET", f"/api/recipes/{one}")
    assert recipe["servings"] == 8 and recipe["facts"]["source"] == "estimate"  # and so it has nutrition now
    assert boss("GET", f"/api/recipes/{one}/versions")["versions"][0]["why"] == "Filled in under Tools"
    assert boss("POST", "/api/tools/gaps/no_servings", {"values": [{"id": one, "value": 2}]}) == {
        "changed": 0
    }
    boss("POST", "/api/tools/gaps/no_time", {"values": [{"id": one, "value": "45"}]})
    assert boss("GET", f"/api/recipes/{one}")["total_min"] == 45
    for bad in (0, -1, "x", None, 1e9):
        boss(
            "POST",
            "/api/tools/gaps/no_servings",
            {"values": [{"id": library["Gone"], "value": bad}]},
            status=400,
        )
    boss("POST", "/api/tools/gaps/no_servings", {"values": [{"id": 99999999, "value": 2}]}, status=404)
    boss("POST", "/api/tools/gaps/no_picture", {"values": []}, status=404)
    people["ana"]("POST", "/api/tools/gaps/no_time", {"values": []}, status=403)
    # If one of them is refused, none are changed
    mixed = [{"id": library["Gone"], "value": 3}, {"id": library["Refused"], "value": "x"}]
    boss("POST", "/api/tools/gaps/no_servings", {"values": mixed}, status=400)
    assert boss("GET", f"/api/recipes/{library['Gone']}")["servings"] is None
