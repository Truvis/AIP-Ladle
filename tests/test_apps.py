"""Exports of other apps, and many files at once. See apps.py and batch.py.

The files are made here after the way each app writes them, as documented in the source code of Tandoor's importers.
"""

import base64
import gzip
import io
import json
import zipfile

import pytest

import make
from app import apps, config, db


def zipped(files):
    """A zip as bytes, from {name: content}."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content if isinstance(content, (bytes, str)) else json.dumps(content))
    return out.getvalue()


PHOTO = make.photo(3)

PAPRIKA = {
    "uid": "A",
    "name": "Chili",
    "description": "Hot",
    "ingredients": "1 lb beef\n2 cans beans\n\nTopping:\n1 cup cheese",
    "directions": "Brown the beef.\n\nAdd **beans**. Serve with [recipe:Cornbread].",
    "notes": "Good\nfor cold days",
    "nutritional_info": "Calories: 420, Protein 30 g\nSodium 1,200mg",
    "prep_time": "10 min",
    "cook_time": "1 hr 20 min",
    "servings": "6 bowls",
    "rating": 4,
    "source": "Mum",
    "source_url": "https://m.test/chili",
    "photo_data": base64.b64encode(PHOTO).decode(),
    "categories": ["Dinner", "Tex-Mex"],
    "on_favorites": True,
    "difficulty": "Easy",
    "created": "2021-02-03 10:00:00",
}
TANDOOR = {
    "name": "Curry",
    "description": "d",
    "keywords": [{"name": "thai"}],
    "steps": [
        {
            "name": "Curry",
            "order": 2,
            "instruction": "Simmer.",
            "ingredients": [
                {
                    "food": None,
                    "unit": None,
                    "amount": 0,
                    "note": "For the pot",
                    "is_header": True,
                    "order": 0,
                },
                {
                    "food": {"name": "coconut milk"},
                    "unit": {"name": "ml"},
                    "amount": 400,
                    "note": "",
                    "order": 1,
                },
                {
                    "food": {"name": "salt"},
                    "unit": None,
                    "amount": 0,
                    "note": "to taste",
                    "no_amount": True,
                    "order": 2,
                },
            ],
        },
        {
            "name": "Paste",
            "order": 1,
            "instruction": "Blend it.\n\nFry it.",
            "ingredients": [
                {
                    "food": {"name": "garlic"},
                    "unit": {"name": "cloves"},
                    "amount": "3.0000",
                    "note": "peeled",
                    "order": 1,
                }
            ],
        },
    ],
    "working_time": 15,
    "waiting_time": 20,
    "servings": 4,
    "servings_text": "portions",
    "nutrition": {"calories": 500, "proteins": 20, "source": ""},
    "source_url": "https://t.test/c",
}
MEALIE = {
    "name": "Soup",
    "slug": "soup",
    "recipeServings": 4,
    "recipeYield": "4 bowls",
    "recipeIngredient": [
        {"title": "Base", "quantity": 2.0, "unit": {"name": "cup"}, "food": {"name": "stock"}, "note": "hot"},
        {"quantity": 1, "unit": None, "food": None, "note": "1 onion, chopped"},
        {"quantity": 0.5, "unit": None, "food": {"name": "lemon"}, "note": ""},
    ],
    "recipeInstructions": [{"title": "Cook", "text": "Boil **all**."}, {"title": "", "text": "Serve."}],
    "notes": [{"title": "Tip", "text": "Freeze it"}],
    "orgURL": "https://s.test",
    "tags": [{"name": "easy"}],
    "recipeCategory": [{"name": "soup"}],
    "rating": 5,
    "nutrition": {"calories": "120"},
    "performTime": "30 minutes",
    "dateAdded": "2023-01-02",
}
RID = "0b1c2d3e4f5061728394a5b6c7d8e9f0"
MEALIE_BACKUP = {
    "recipes": [
        {"id": RID, "name": "Stew", "recipe_yield": "6 servings", "org_url": None, "perform_time": "2 hours"}
    ],
    "recipes_ingredients": [
        {"recipe_id": RID, "position": 1, "food_id": "f", "unit_id": "u", "quantity": 1.5, "note": "cubed"},
        {
            "recipe_id": RID,
            "position": 0,
            "title": "Meat",
            "food_id": None,
            "quantity": 1,
            "note": "2 onions",
        },
    ],
    "ingredient_foods": [{"id": "f", "name": "beef"}],
    "ingredient_units": [{"id": "u", "name": "pound"}],
    "recipe_instructions": [{"recipe_id": RID, "position": 0, "title": "", "text": "Cook."}],
    "notes": [{"recipe_id": RID, "title": "", "text": "n"}],
    "tags": [{"id": "t", "name": "winter"}],
    "recipes_to_tags": [{"recipe_id": RID, "tag_id": "t"}],
    "recipe_nutrition": [{"recipe_id": RID, "calories": "300", "protein_content": "20"}],
}
KEEPER = """<div class="recipe-details"><h2 itemprop="name">Keeper</h2><span itemprop="recipeCourse">Dinner</span>
<meta itemprop="recipeCategory" content="Quick"><span itemprop="recipeYield">4</span><meta content="PT15M" itemprop="prepTime">
<div itemprop="recipeIngredients"><p>1 egg</p><p>2 cups milk</p></div><div itemprop="recipeDirections"><p>Mix.</p><p>Bake.</p></div>
<div itemprop="recipeNotes"><p>note</p></div><span itemprop="recipeSource"><a href="https://k.test/x">k</a></span>
<img src="images/a_0.jpg" class="recipe-photo" /></div>"""
CSV = (
    "Title,Course,Cuisine,Description,Source,Url,Prep Time,Cook Time,Servings,Ingredients,Directions,Tags,Rating,Calories\r\n"
    '"Tacos, best",Dinner,Mexican,Yum,Blog,https://p.test/t,0:10,20,4,"1 lb beef\r\n8 shells","Cook.\r\nFill.","a, b",5,300\r\n'
    ",,,,,,,,,,,,,\r\n"
)
PLAN_TO_EAT = (
    'Title: "Old"\nDescription: x\nSource: https://o.test/r\nServes: 2\nPrep Time: 5\nTags: a^b\nIngredients:\n1 egg\n\n'
    "Directions:\nFry.\nEat.\n--------------------\nTitle: Two\nIngredients:\n2 eggs\nDirections:\nBoil.\n"
)
MELA = {
    "title": "Mel",
    "ingredients": "# Dough\n1 egg\n1 cup flour",
    "instructions": "Mix.\nBake.",
    "images": [base64.b64encode(PHOTO).decode()],
    "categories": ["Bread"],
    "yield": "2",
    "link": "https://q.test/m",
    "favorite": True,
}
LONG_ID = "0b1c2d3e-4f50-6172-8394-a5b6c7d8e9f0"
EXPORTS = {
    "My recipes.paprikarecipes": zipped(
        {"Chili.paprikarecipe": gzip.compress(json.dumps(PAPRIKA).encode()), "bad.paprikarecipe": b"no"}
    ),
    "tandoor.zip": zipped({"12.zip": zipped({"recipe.json": TANDOOR, "image.jpeg": PHOTO})}),
    "mealie.zip": zipped(
        {
            "recipes/soup/soup.json": MEALIE,
            "recipes/soup/images/original.webp": PHOTO,
            "recipes/soup/images/min-original.webp": PHOTO,
        }
    ),
    "mealie_backup.zip": zipped(
        {"database.json": MEALIE_BACKUP, f"data/recipes/{LONG_ID}/images/original.webp": PHOTO}
    ),
    "nextcloud.zip": zipped(
        {
            "Recipes/Pie/recipe.json": {
                "@type": "Recipe",
                "name": "Pie",
                "recipeIngredient": ["1 crust"],
                "recipeInstructions": ["Bake."],
            },
            "Recipes/Pie/full.jpg": PHOTO,
            "Recipes/Pie/thumb.jpg": PHOTO,
        }
    ),
    "all.melarecipes": zipped({"a.melarecipe": MELA}),
    "keeper.zip": zipped({"recipes.html": KEEPER, "images/a_0.jpg": PHOTO}),
    "plan.csv": CSV.encode(),
    "plan.txt": PLAN_TO_EAT.encode(),
}


@pytest.fixture
def ana(people):
    """Ana, without recipes before and after."""
    person = people["ana"]

    def clear():
        for recipe in person.get("/api/recipes?mine=1&limit=200")["recipes"]:
            person("DELETE", f"/api/recipes/{recipe['id']}")
        person("DELETE", "/api/import/batch")

    clear()
    yield person
    clear()


def recipe_named(person, title):
    """A recipe by its exact title."""
    from urllib.parse import quote

    found = person.get(f"/api/recipes?limit=50&q={quote(title)}")["recipes"]
    return person.get(f"/api/recipes/{next(one['id'] for one in found if one['title'] == title)}")


# --- each app ------------------------------------------------------------------------------------


def test_every_app_at_once(ana):
    """All of them one after another, as somebody would who has tried a few."""
    for number, (name, content) in enumerate(EXPORTS.items()):
        ana.upload(name, content, **({"more": 1} if number else {}))
    got = ana.finished()
    assert got["counts"] == {"opened": 9, "added": 10}, got["items"]
    assert ana.get("/api/recipes?mine=1")["total"] == 10
    assert not list(config.QUEUE_DIR.iterdir())  # nothing is left lying around


def test_paprika(ana):
    got = ana.bring("My recipes.paprikarecipes", EXPORTS["My recipes.paprikarecipes"])
    assert got["Chili"]["state"] == "added"
    recipe = recipe_named(ana, "Chili")
    assert [(line["section"], line["original"]) for line in recipe["ingredients"]] == [
        ("", "1 lb beef"),
        ("", "2 cans beans"),
        ("Topping", "1 cup cheese"),
    ]
    assert [step["text"] for step in recipe["steps"]] == [
        "Brown the beef.",
        "Add beans. Serve with Cornbread.",
    ]
    assert (
        recipe["servings"],
        recipe["yield_text"],
        recipe["prep_min"],
        recipe["cook_min"],
        recipe["total_min"],
    ) == (6, "6 bowls", 10, 80, 90)
    assert recipe["notes"] == "Good\nfor cold days" and recipe["description"] == "Hot" and recipe["favorite"]
    assert (
        recipe["facts"]["facts"] == {"calories": 420, "protein": 30, "sodium": 1200}
        and recipe["facts"]["source"] == "site"
    )
    assert (
        recipe["source_url"] == "https://m.test/chili"
        and recipe["source_name"] == "Mum"
        and len(recipe["images"]) == 1
    )
    assert recipe["reviews"][0]["rating"] == 4 and recipe["reviews"][0]["mine"]
    assert (
        recipe["details"]["from_app"] == "Paprika"
        and recipe["details"]["added"] == "2021-02-03"
        and recipe["details"]["difficulty"] == "Easy"
    )
    assert {"main dish", "mexican"} <= {tag["name"] for tag in recipe["tags"]}


def test_tandoor(ana):
    ana.bring("tandoor.zip", EXPORTS["tandoor.zip"])
    recipe = recipe_named(ana, "Curry")
    assert [(line["section"], line["original"]) for line in recipe["ingredients"]] == [
        ("Paste", "3 cloves garlic, peeled"),
        ("For the pot", "400 ml coconut milk"),
        ("For the pot", "salt, to taste"),
    ]
    assert [(step["section"], step["text"]) for step in recipe["steps"]] == [
        ("Paste", "Blend it."),
        ("Paste", "Fry it."),
        ("Curry", "Simmer."),
    ]
    assert (
        recipe["facts"]["facts"] == {"calories": 500, "protein": 20}
        and recipe["total_min"] == 35
        and recipe["images"]
    )


def test_mealie_both_ways(ana):
    ana.bring("mealie.zip", EXPORTS["mealie.zip"])
    recipe = recipe_named(ana, "Soup")
    assert [(line["section"], line["original"]) for line in recipe["ingredients"]] == [
        ("Base", "2 cup stock, hot"),
        ("Base", "1 onion, chopped"),
        ("Base", "1/2 lemon"),
    ]
    assert [(step["section"], step["text"]) for step in recipe["steps"]] == [
        ("Cook", "Boil all."),
        ("Cook", "Serve."),
    ]
    assert (
        recipe["notes"] == "Tip: Freeze it"
        and recipe["cook_min"] == 30
        and recipe["source_url"] == "https://s.test"
        and len(recipe["images"]) == 1
    )
    ana.bring("mealie_backup.zip", EXPORTS["mealie_backup.zip"])
    recipe = recipe_named(ana, "Stew")
    assert [(line["section"], line["original"]) for line in recipe["ingredients"]] == [
        ("Meat", "2 onions"),
        ("Meat", "1 1/2 pound beef, cubed"),
    ]
    assert recipe["servings"] == 6 and recipe["images"] and recipe["facts"]["facts"]["protein"] == 20
    assert "winter" in {tag["name"] for tag in recipe["tags"]}


def test_the_others(ana):
    for name in ("nextcloud.zip", "all.melarecipes", "keeper.zip", "plan.csv", "plan.txt"):
        ana.bring(name, EXPORTS[name])
    assert recipe_named(ana, "Pie")["images"]
    mela = recipe_named(ana, "Mel")
    assert (
        [line["section"] for line in mela["ingredients"]] == ["Dough", "Dough"]
        and mela["favorite"]
        and mela["images"]
    )
    keeper = recipe_named(ana, "Keeper")
    assert (keeper["prep_min"], keeper["servings"], keeper["notes"], keeper["source_url"]) == (
        15,
        4,
        "note",
        "https://k.test/x",
    ) and keeper["images"]
    tacos = recipe_named(ana, "Tacos, best")
    assert (tacos["prep_min"], tacos["cook_min"], len(tacos["steps"]), tacos["source_name"]) == (
        10,
        20,
        2,
        "Blog",
    )
    assert tacos["reviews"][0]["rating"] == 5 and tacos["facts"]["facts"]["calories"] == 300
    old = recipe_named(ana, "Old")
    assert (old["servings"], old["source_url"], [step["text"] for step in old["steps"]]) == (
        2,
        "https://o.test/r",
        ["Fry.", "Eat."],
    )
    assert recipe_named(ana, "Two")["ingredients"][0]["original"] == "2 eggs"


def test_the_same_export_twice(ana):
    """A second time everything is recognized, and nothing is there twice."""
    ana.bring("a.paprikarecipes", EXPORTS["My recipes.paprikarecipes"])
    again = ana.bring("a.paprikarecipes", EXPORTS["My recipes.paprikarecipes"])
    assert again["Chili"]["state"] == "duplicate" and ana.get("/api/recipes?mine=1")["total"] == 1


def test_a_large_export(ana):
    """500 recipes. None may get lost on the way."""
    many = {}
    for number in range(500):
        one = {
            **PAPRIKA,
            "name": f"Dish number {number}",
            "source_url": f"https://m.test/{number}",
            "photo_data": "",
        }
        one["ingredients"] = f"{number + 1} cups flour\n1 egg"
        many[f"{number}.paprikarecipe"] = gzip.compress(json.dumps(one).encode())
    ana.upload("big.paprikarecipes", zipped(many))
    got = ana.finished(240)
    states = {}
    for item in got["items"]:
        states[item["state"]] = states.get(item["state"], 0) + 1
    assert states == {"opened": 1, "added": 500}
    titles = set()
    for offset in range(0, 500, 200):
        titles |= {
            one["title"] for one in ana.get(f"/api/recipes?mine=1&limit=200&offset={offset}")["recipes"]
        }
    assert titles == {f"Dish number {number}" for number in range(500)}
    for offset in range(0, 500, 200):
        ids = [one["id"] for one in ana.get("/api/recipes?mine=1&limit=200")["recipes"]]
        ana("POST", "/api/recipes/bulk", {"ids": ids, "delete": True})


# --- files that aren't what they seem -------------------------------------------------------------


@pytest.mark.parametrize(
    "name,content,words",
    [
        ("empty.zip", zipped({}), "can't be read"),
        ("cut off.zip", zipped({"a": "b" * 500})[:60], "damaged"),
        ("odd.csv", b"a,b\n1,2\n", "no columns"),
        ("nothing.json", b"[1, null]", "no recipes"),
        ("letters.zip", zipped({"a.bin": b"x"}), "no recipes"),
        ("report.pdf", b"%PDF-1.4 \0\0", "damaged"),
        ("notes.doc", b"\xd0\xcf\x11\xe0" + b"\0" * 60, "old kind"),
        ("prices.xlsx", zipped({"xl/workbook.xml": "<a/>"}), "Tables and slides"),
    ],
)
def test_files_without_recipes(ana, name, content, words):
    if "can't be read" in words:
        assert words in ana.upload(name, content, status=400)["error"]
    else:
        got = ana.bring(name, content)[name]
        assert got["state"] == "failed" and words in got["note"]


def test_nothing_sent(ana, people):
    assert "empty" in ana.upload("a.txt", b"", status=400)["error"]
    people["guest"].upload("a.txt", b"x", status=401)
    assert not list(config.QUEUE_DIR.iterdir())


def test_too_large(ana, monkeypatch):
    monkeypatch.setattr(config, "MAX_IMPORT", 1000)
    assert "too large" in ana.upload("a.zip", b"PK\x03\x04" + b"x" * 5000, status=413)["error"]
    assert not list(config.QUEUE_DIR.iterdir())


def test_a_zip_that_unpacks_without_end(ana, monkeypatch):
    monkeypatch.setattr(apps, "MOST_BYTES", 10_000)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("bomb.paprikarecipe", gzip.compress(b"0" * 5_000_000))
        archive.writestr("bomb.json", b"0" * 5_000_000)
    assert ana.bring("bomb.zip", out.getvalue())["bomb.zip"]["state"] == "failed"


def test_names_inside_a_zip_lead_nowhere(ana, tmp_path):
    page = "<h1>Pie</h1><h2>Ingredients</h2><ul><li>1 egg</li><li>1 cup milk</li></ul><h2>Method</h2><ol><li>Bake it well.</li></ol>"
    got = ana.bring(
        "odd.zip", zipped({"../../../etc/passwd.html": page, "/abs.html": page.replace("Pie", "Tart")})
    )
    assert {got["Pie"]["state"], got["Tart"]["state"]} <= {"added", "similar"}
    assert not (config.DATA_DIR.parent / "etc").exists()


# --- photos and saved pages ----------------------------------------------------------------------


def card(title, *lines):
    """A photo of a printed recipe card."""
    from PIL import Image, ImageDraw, ImageFont

    picture = Image.new("RGB", (1000, 800), "white")
    text = "\n".join([title, "Ingredients", *lines, "Method", "Mix everything well.", "Bake for 20 minutes."])
    ImageDraw.Draw(picture).multiline_text(
        (60, 50), text, fill="black", font=ImageFont.load_default(40), spacing=24
    )
    out = io.BytesIO()
    picture.save(out, "PNG")
    return out.getvalue()


def test_several_photos_and_pages(ana):
    ana.upload("one.png", card("Flat Bread", "2 cups flour", "1 cup yogurt"))
    ana.upload("two.png", card("Bean Soup", "2 cans beans", "1 onion"), more=1)
    ana.upload("dish.jpg", PHOTO, more=1)  # a photo of food, without a word on it
    ana.upload("saved.html", make.PAGES["/jsonld"], more=1)
    mail = "MIME-Version: 1.0\nContent-Type: multipart/related; boundary=X\n\n--X\nContent-Type: text/html; charset=utf-8\n\n"
    ana.upload("saved.mhtml", mail + make.PAGES["/layout"] + "\n--X--\n", more=1)
    ana.upload("typed.txt", "Omelette\n3 eggs\n1 tbsp butter\n\nMethod\nWhisk.\nFry for 3 minutes.", more=1)
    got = {item["url"]: item for item in ana.finished()["items"]}
    assert {name: item["state"] for name, item in got.items()} == {
        "one.png": "added",
        "two.png": "added",
        "dish.jpg": "failed",
        "saved.html": "added",
        "saved.mhtml": "added",
        "typed.txt": "added",
    }
    assert got["one.png"]["title"] == "Flat Bread" and "Compare the amounts" in got["one.png"]["note"]
    assert "2 cups flour" in recipe_named(ana, "Flat Bread")["ingredients"][0]["original"]
    assert got["saved.mhtml"]["title"] == "Lentil Soup" and got["typed.txt"]["title"] == "Omelette"
    # What failed keeps its file, to look at or to try again
    look = ana("POST", f"/api/import/batch/{got['dish.jpg']['id']}", status=422)
    assert "No recipe" in look["error"] and len(list(config.QUEUE_DIR.iterdir())) == 1
    ana("DELETE", "/api/import/batch", {"ids": [got["dish.jpg"]["id"]]})
    assert not list(config.QUEUE_DIR.iterdir()) and len(ana.get("/api/import/batch")["items"]) == 5


def test_a_zip_of_saved_pages(ana):
    files = {
        "a.html": make.PAGES["/jsonld"],
        "a_files/logo.png": PHOTO,
        "photos/card.png": card("Rye", "2 cups rye flour", "1 cup water"),
    }
    got = ana.bring("pages.zip", zipped(files))
    assert got["pages.zip"]["note"] == "2 files inside" and got["Rye"]["state"] == "added"
    assert next(item for title, item in got.items() if title.startswith("Chicken"))["state"] == "added"


def test_an_incomplete_one_can_be_looked_at_or_saved(ana, people):
    got = ana.bring("half.txt", "Half a cake\nIngredients\n2 eggs\n1 cup flour\n")["Half a cake"]
    assert got["state"] == "incomplete"
    shown = ana("POST", f"/api/import/batch/{got['id']}")
    assert shown["title"] == "Half a cake" and len(shown["ingredients"]) == 2
    people["ben"]("POST", f"/api/import/batch/{got['id']}", status=404)
    ana("POST", "/api/import/batch/retry", {"ids": [got["id"]], "anyway": True})
    assert ana.finished()["counts"] == {"added": 1}


# --- links in files, and choices for everything --------------------------------------------------


def test_lists_of_links(ana, web, monkeypatch):
    from app import batch

    monkeypatch.setattr(batch, "SAME_SITE_WAIT", 0)
    bookmarks = f'<!DOCTYPE NETSCAPE-Bookmark-file-1><DL><DT><A HREF="{web}/jsonld?a=1&amp;b=2" ADD_DATE="1">Tacos</A><DT><A HREF="{web}/microdata">Stew</A></DL>'
    assert ana.upload("bookmarks.html", bookmarks) == {"added": 2, "kind": "links"}
    assert ana.finished()["counts"] == {"added": 2}
    assert ana.upload("links.txt", f"{web}/headings\n{web}/layout\n")["kind"] == "links"
    ana.finished()
    assert batch.links_in(
        "See (https://a.test/x), <https://b.test/y>. Or https://c.test/z_(1)! a@b.c https://a.test/x"
    ) == [
        "https://a.test/x",
        "https://b.test/y",
        "https://c.test/z_(1)",
    ]
    ana("POST", "/api/import/batch", {"text": "no links here"}, status=400)


def test_choices_for_the_whole_batch(ana, people, web):
    cid = ana("POST", "/api/collections", {"name": "From Paprika"})["id"]
    ana.bring(
        "a.paprikarecipes", EXPORTS["My recipes.paprikarecipes"], visibility="private", collection_id=cid
    )
    assert [one["title"] for one in ana.get(f"/api/recipes?collection={cid}")["recipes"]] == ["Chili"]
    assert recipe_named(ana, "Chili")["visibility"] == "private"
    ana(
        "POST",
        "/api/import/batch",
        {"urls": [web + "/layout"], "visibility": "members", "collection_id": cid},
    )
    ana.finished()
    assert (
        ana.get(f"/api/recipes?collection={cid}")["total"] == 2
        and recipe_named(ana, "Lentil Soup")["visibility"] == "members"
    )
    theirs = people["ben"]("POST", "/api/collections", {"name": "Ben's"})["id"]
    ana("POST", "/api/import/batch", {"urls": [web + "/layout"], "collection_id": theirs}, status=404)
    ana("DELETE", f"/api/collections/{cid}")
    people["ben"]("DELETE", f"/api/collections/{theirs}")


def test_files_are_cleaned_up(ana):
    from app import manage
    import os
    import time

    forgotten = config.QUEUE_DIR / "forgotten"
    forgotten.write_bytes(b"x")
    os.utime(forgotten, (time.time() - 2 * manage.DAY,) * 2)
    got = ana.bring("half.txt", "Half a cake\nIngredients\n2 eggs\n1 cup flour\n")
    with db.session() as con:
        kept = con.execute(
            "SELECT file FROM import_queue WHERE id=?", (got["Half a cake"]["id"],)
        ).fetchone()[0]
    manage.housekeeping()
    assert not forgotten.exists() and (config.QUEUE_DIR / kept).exists()


def test_one_recipe_without_a_zip(ana):
    """What the apps' own "share" buttons give: a single recipe, not packed."""
    ana.bring("Chili.paprikarecipe", gzip.compress(json.dumps(PAPRIKA).encode()))
    ana.bring("soup.json", json.dumps(MEALIE).encode())
    ana.bring("mel.melarecipe", json.dumps(MELA).encode())
    assert ana.get("/api/recipes?mine=1")["total"] == 3
    chili = recipe_named(ana, "Chili")
    assert chili["images"] and chili["facts"]["facts"]["calories"] == 420


def test_damaged_parts_dont_stop_the_rest(ana):
    good = gzip.compress(json.dumps({**PAPRIKA, "photo_data": "%%%not base64"}).encode())
    whole = zipped(
        {"Chili.paprikarecipe": good, "broken.zip": b"PK\x03\x04 not really", "photo.jpg": b"\xff\xd8no"}
    )
    items = ana.bring("mixed.zip", whole)
    assert items["Chili"]["state"] == "added"
    assert not recipe_named(ana, "Chili")["images"]


def test_a_table_with_another_separator(ana):
    ana.bring("mine.csv", "Name;Ingredients;Directions\nSoup;1 onion;Boil it.\n".encode())
    assert recipe_named(ana, "Soup")["ingredients"][0]["food"] == "onion"


def test_a_file_that_disappeared(ana, monkeypatch):
    """Somebody emptied the folder by hand, or a disk was restored without it."""
    from pathlib import Path

    read = Path.read_bytes
    monkeypatch.setattr(
        Path,
        "read_bytes",
        lambda self: (_ for _ in ()).throw(OSError()) if self.parent.name == "queue" else read(self),
    )
    items = ana.bring("page.html", b"<h1>Tart</h1><h2>Ingredients</h2><li>1 egg<h2>Directions</h2><p>Bake.")
    assert "no longer here" in items["page.html"]["note"]
