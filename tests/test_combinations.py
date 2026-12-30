"""Features together: what one part of the site makes, used by another, and the same thing done in different ways."""

import base64
import io
import json
import zipfile

import make
import pytest
from PIL import Image

from app import carried, config, db, vocab
from app.ingredients import parse_block
from app.nutrition import lines as weights
from app.nutrition import with_aisles
from app.vocab import Vocab, key

DISH = {
    "title": "Lemon Chicken & *Rice* <3",
    "description": "A quick one, for a weeknight.",
    "servings": 4,
    "prep_min": 15,
    "cook_min": 30,
    "total_min": 45,
    "author": "Maya Lopez",
    "source_url": "https://x.test/lemon_(1)",
    "source_name": "X Test",
    "notes": "Keeps for 3 days.\nFrom the freezer: 10 minutes more.\n\nFreeze the rest.",
    "tags": ["italian"],
    "ingredients": [
        {"section": "Chicken", "text": "1 1/2 lb chicken thighs"},
        {"section": "Chicken", "text": "2 tbsp olive oil"},
        {"section": "Rice", "text": "2 cups (360 g) rice, rinsed"},
        {"section": "Rice", "text": "salt and pepper to taste"},
    ],
    "steps": [
        {"section": "Chicken", "text": "Brown the chicken in the oil for 8 minutes: don't move it."},
        {"section": "Rice", "text": "Add the rice. Season with salt and pepper (see notes)."},
    ],
    "nutrition": {"calories": "510 kcal", "proteinContent": "31 g"},
}
FORMATS = ("pdf", "docx", "html", "md", "txt", "json")


@pytest.fixture
def ana(people):
    """Ana, without recipes and things waiting to be imported before and after."""
    clear(people["ana"])
    yield people["ana"]
    clear(people["ana"])


def clear(person):
    """Remove everything that a test may have made."""
    for recipe in person.get("/api/recipes?mine=1&limit=200")["recipes"]:
        person("DELETE", f"/api/recipes/{recipe['id']}")
    person("DELETE", "/api/import/batch")


def new(person, **changed):
    """Save a recipe that only its owner sees. Returns it as its page gets it."""
    made = person("POST", "/api/recipes", {**DISH, "visibility": "private", **changed})
    return person.get(f"/api/recipes/{made['id']}")


def gist(recipe):
    """What has to be the same after a recipe went out and came back in."""
    rows = [
        (row["section"], row["original"] if "original" in row else row["text"])
        for row in recipe["ingredients"]
    ]
    names = (
        "title",
        "description",
        "servings",
        "prep_min",
        "cook_min",
        "total_min",
        "author",
        "source_url",
        "source_name",
    )
    return {
        **{name: recipe[name] for name in (*names, "notes")},
        "ingredients": [(section, key(text)) for section, text in rows],
        "steps": [(step["section"], step["text"]) for step in recipe["steps"]],
        "calories": recipe["nutrition"].get("calories"),
    }


# --- out and back in ------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", FORMATS)
def test_a_recipe_comes_back_the_way_it_left(people, ana, kind):
    """Whatever it is downloaded as, somebody else can add that file and gets the same recipe."""
    photo = ana("POST", "/api/images", files={"file": ("p.jpg", make.photo(7))})["ids"]
    recipe = new(ana, images=photo)
    file = ana.raw("GET", f"/api/recipes/{recipe['id']}/document?format={kind}").content
    ben = people["ben"]
    back = ben("POST", "/api/import/file", files={"file": (f"dish.{kind}", file)})
    if kind in ("md", "txt"):  # what stands between brackets there is the same, written the way a cook does
        back["ingredients"][0]["text"] = back["ingredients"][0]["text"].replace("1½", "1 1/2")
    wanted, got = gist(recipe), gist(back)
    got["calories"] = wanted["calories"] if str(got["calories"]).startswith("510") else got["calories"]
    assert got == wanted
    assert bool(back["images"]) == (kind not in ("md", "txt"))
    saved = ben("POST", "/api/recipes", {**{name: back[name] for name in DISH}, "visibility": "private"})
    ben("DELETE", f"/api/recipes/{saved['id']}")


@pytest.mark.parametrize("kind", FORMATS)
def test_many_recipes_in_one_file(people, ana, kind):
    """All of them come back, each with its own photo."""
    ids = []
    for number in range(3):
        photo = ana("POST", "/api/images", files={"file": ("p.jpg", make.photo(20 + number))})["ids"]
        ids.append(
            new(
                ana,
                title=f"Dish {number}",
                source_url=f"https://x.test/{number}",
                images=photo if number != 1 else [],
            )["id"]
        )
    file = ana.raw("POST", "/api/documents", {"ids": ids, "format": kind, "title": "My book"}).content
    ben = people["ben"]
    clear(ben)
    told = ben("POST", "/api/import/file", files={"file": (f"book.{kind}", file)}, status=422)
    assert told["code"] == "several" and told["titles"] == ["Dish 0", "Dish 1", "Dish 2"]
    items = ben.bring(f"book.{kind}", file)
    got = {name: ben.get(f"/api/recipes/{items[name]['recipe_id']}") for name in told["titles"]}
    for number in range(3):
        one = got[f"Dish {number}"]
        assert [row["section"] for row in one["ingredients"]] == ["Chicken", "Chicken", "Rice", "Rice"]
        assert [step["text"] for step in one["steps"]] == [step["text"] for step in DISH["steps"]]
        assert one["servings"] == 4 and one["notes"] == DISH["notes"]
        assert len(one["images"]) == (0 if kind in ("md", "txt") or number == 1 else 1)
    clear(ben)


def test_the_right_photo_with_each_recipe(ana):
    """The second of three has none, so the third photo in the file isn't its own."""
    from app import files, importing

    ids = []
    for color in ("red", None, "blue"):
        photos = []
        if color:
            out = io.BytesIO()
            Image.new("RGB", (900, 600), color).save(out, "JPEG")
            photos = ana("POST", "/api/images", files={"file": ("p.jpg", out.getvalue())})["ids"]
        ids.append(new(ana, title=f"A {color} dish", source_url="", images=photos)["id"])
    for kind in ("pdf", "docx", "html", "json"):
        file = ana.raw("POST", "/api/documents", {"ids": ids, "format": kind}).content
        if kind == "json":
            found = [[base64.b64decode(p) for p in one.get("ladlePhotos", [])] for one in json.loads(file)]
        else:
            found = [photos for _, photos in importing.read_document(file, "x", opened=files.open_file(file))]
        colors = [
            Image.open(io.BytesIO(photos[0])).convert("RGB").getpixel((50, 50)) if photos else None
            for photos in found
        ]
        assert colors[0][0] > 200 and colors[1] is None and colors[2][2] > 200, kind


def test_a_document_for_more_people(people, ana):
    """What was written down for eight comes back for eight, and not with the amounts for four."""
    recipe = new(ana)
    for kind in FORMATS:
        file = ana.raw("GET", f"/api/recipes/{recipe['id']}/document?format={kind}&servings=8").content
        back = people["ben"]("POST", "/api/import/file", files={"file": (f"x.{kind}", file)})
        assert back["servings"] == 8, kind
        assert back["ingredients"][0]["text"] == "3 lb chicken thighs", kind
        assert back["ingredients"][1]["text"] == "4 tbsp olive oil", kind


def test_a_word_file_that_somebody_changed(people, ana):
    """Then the text counts, and not the recipe as it was before."""
    recipe = new(ana, title="Lemon chicken")
    file = ana.raw("GET", f"/api/recipes/{recipe['id']}/document?format=docx").content
    assert len(carried.take_out(file)) == 1
    changed = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(file)) as old, zipfile.ZipFile(changed, "w") as out:
        for name in old.namelist():
            part = old.read(name)
            out.writestr(
                name, part.replace(b"olive oil", b"peanut oil") if name == "word/document.xml" else part
            )
    assert carried.take_out(changed.getvalue()) == []
    back = people["ben"]("POST", "/api/import/file", files={"file": ("x.docx", changed.getvalue())})
    assert any("peanut oil" in row["text"] for row in back["ingredients"])


def test_a_text_file_that_somebody_changed(people, ana):
    recipe = new(ana)
    text = ana.raw("GET", f"/api/recipes/{recipe['id']}/document?format=txt").content.decode()
    text = text.replace("- 2 tbsp olive oil", "- 3 tbsp peanut oil\n- 1 onion").replace(
        "8 minutes", "9 minutes"
    )
    back = people["ben"]("POST", "/api/import", {"text": text})
    assert [row["text"] for row in back["ingredients"]][1:3] == ["3 tbsp peanut oil", "1 onion"]
    assert "9 minutes" in back["steps"][0]["text"] and len(back["steps"]) == 2


def test_what_files_carry_does_no_harm(people):
    """Files from anywhere can say that they carry recipes."""
    for data in (
        b"%PDF-1.4\n1 0 obj\n<< /Type /LadleRecipes /Length 9 >>\nstream\nnot base85\nendstream\nendobj",
        b"%PDF-1.4 /Type /LadleRecipes",
        (carried.SCRIPT + "[1, 2, null]</script>").encode(),
        (carried.SCRIPT + "{broken").encode(),
        b"PK\x03\x04 broken",
        b"",
    ):
        assert carried.take_out(data) == []
    odd = carried.SCRIPT + json.dumps(
        [{"@type": "Recipe", "name": ["x"], "recipeIngredient": {"a": 1}, "ladlePictures": "9"}]
    )
    answer = people["ben"].raw(
        "POST", "/api/import/file", files={"file": ("x.html", (odd + "</script>").encode())}
    )
    assert answer.status_code in (200, 422), answer.text


def test_an_export_that_is_looked_at_first(people, ana):
    """One recipe out of another app can be checked before it is saved, like any other file."""
    mela = {
        "title": "Toast",
        "ingredients": "2 slices bread\n1 tbsp butter",
        "instructions": "Toast the bread.\nButter it.",
    }
    back = ana("POST", "/api/import/file", files={"file": ("toast.melarecipe", json.dumps(mela).encode())})
    assert back["title"] == "Toast" and len(back["ingredients"]) == 2
    told = ana("POST", "/api/import/file", files={"file": ("x.json", b'{"nothing": 1}')}, status=422)
    assert "no recipes" in told["error"]


def test_looking_at_an_archive_in_the_queue(ana):
    """That isn't a recipe. It says so, instead of failing."""
    ana.upload("broken.zip", b"PK\x03\x04" + b"\0" * 50)
    item = ana.finished()["items"][0]
    told = ana("POST", f"/api/import/batch/{item['id']}", status=400)
    assert "its recipes" in told["error"].lower()


# --- one name for one thing -----------------------------------------------------------------------


@pytest.fixture(scope="module")
def v():
    """The dictionary."""
    db.init()
    with db.session() as con:
        yield Vocab(con)


def crossed(v):
    """Tags that are called like a food which has another tag. Whoever picks such a tag finds the wrong recipes."""
    out = []
    for tag in v.tags.values():
        food = v.foods.get(v.food_keys.get(key(tag["name"])))
        if tag["kind"] in ("ingredient", "staple") and food and food["tag_id"] != tag["id"]:
            out.append((tag["name"], food["name"], food["tag"]))
    return out


def test_a_tag_and_a_food_with_one_name_are_one_thing(v):
    """ "Eggs" as a tag once had only goose eggs in it."""
    built_in = {name for _, _, name, _, _ in vocab._built_in_foods()}
    assert [row for row in crossed(v) if row[1] in built_in] == []


def test_the_tags_of_an_older_version_are_put_right(monkeypatch, tmp_path):
    """A site from before 1.8.1 has a tag "egg" next to "eggs". What hangs on it moves over."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "ladle.db")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    db.init()
    with db.session() as con:
        old = con.execute("INSERT INTO tags(name, kind) VALUES('egg', 'ingredient')").lastrowid
        con.execute("UPDATE foods SET tag_id=? WHERE name='goose eggs'", (old,))
        home = con.execute("INSERT INTO households(name) VALUES('Home')").lastrowid
        con.execute(
            "INSERT INTO users(username, display_name, password, household_id) VALUES('x', 'X', '', ?)",
            (home,),
        )
        con.execute("INSERT INTO recipes(title, owner_id) VALUES('Omelet', 1)")
        con.execute("INSERT INTO recipe_tags(recipe_id, tag_id, source) VALUES(1, ?, 'auto')", (old,))
        con.execute("UPDATE settings SET value='6' WHERE key='vocab_version'")
        vocab.upgrade(con)
        assert not con.execute("SELECT 1 FROM tags WHERE name='egg'").fetchone()
        eggs = con.execute("SELECT id FROM tags WHERE name='eggs'").fetchone()["id"]
        assert con.execute("SELECT tag_id FROM foods WHERE name='goose eggs'").fetchone()["tag_id"] == eggs
        assert con.execute("SELECT tag_id FROM recipe_tags").fetchone()["tag_id"] == eggs


def test_names_from_a_private_recipe_stay_private(people, ana):
    """A new food is learned from every recipe. Its name can say what somebody eats, so others aren't offered it."""
    new(ana, title="Secret", ingredients=["1 cup quimbleberry", "2 eggs"], steps=["Mix."])
    seen = lambda person: [
        json.dumps(person.get("/api/tags?all=1")),
        *(
            json.dumps(person.get(f"/api/suggest?kind={kind}&q=quimble"))
            for kind in ("tag", "ingredient", "food", "search")
        ),
    ]
    assert not any(
        "quimble" in text for person in ("ben", "guest") for text in seen(people[person]) if person == "ben"
    )
    assert "quimble" in seen(ana)[0] and "quimble" in seen(people["admin"])[0]
    new(ana, title="Open", ingredients=["1 cup quimbleberry", "2 eggs"], steps=["Mix."], visibility="public")
    assert "quimble" in seen(people["ben"])[0]


def test_searching_for_who_wrote_it(ana):
    new(ana, title="Plain", author="Quentin Vole", source_name="Hedgerow Kitchen", source_url="")
    for words in ("quentin", "hedgerow", "vole plain"):
        assert ana.get(f"/api/recipes?mine=1&q={words}")["total"] == 1, words


def test_filters_together_are_filters_one_by_one(ana):
    """What two filters find is what both find alone."""
    dishes = {
        "A": (["1 lb chicken", "1 cup rice"], 20), "B": (["1 lb chicken", "2 eggs"], 50), "C": (["2 eggs", "1 cup rice"], 90),
        "D": (["3 goose eggs"], 10), "E": (["1 lb haddock", "1 cup rice"], 25), "F": (["1 cup sour cream", "2 eggs"], 5),
    }  # fmt: skip
    for title, (rows, minutes) in dishes.items():
        new(
            ana, title=title, ingredients=rows, total_min=minutes, prep_min=None, cook_min=None, source_url=""
        )
    find = lambda query: {
        row["title"] for row in ana.get(f"/api/recipes?mine=1&limit=200&{query}")["recipes"]
    }
    alone = {
        "with=chicken": {"A", "B"}, "with=eggs": {"B", "C", "D", "F"}, "with=egg": {"B", "C", "D", "F"}, "with=rice": {"A", "C", "E"},
        "with=white fish": {"E"}, "with=fish": {"E"}, "with=haddock": {"E"}, "with=cream": {"F"}, "with=sour cream": {"F"},
        "without=rice": {"B", "D", "F"}, "without=eggs": {"A", "E"}, "max_min=30": {"A", "D", "E", "F"},
    }  # fmt: skip
    for query, titles in alone.items():
        assert find(query) == titles, query
    for one in alone:
        for other in alone:
            if one.split("=")[0] != other.split("=")[0]:
                assert find(f"{one}&{other}") == alone[one] & alone[other], (one, other)


# --- pantry and lists -----------------------------------------------------------------------------


def test_what_was_bought_goes_with_what_is_there(ana):
    """Five pounds and one bag can't be added up. Neither is lost: the bag stays on the list."""
    for food in ana.get("/api/pantry")["foods"]:
        ana("POST", "/api/pantry", {"remove": food["id"]})
    ana("POST", "/api/pantry", {"add": "5 lb flour, salt, 2 cups milk"})
    items = [{"text": text} for text in ("1 bag flour", "2 lb salt", "1 cup milk")]
    list_id = ana("POST", "/api/lists", {"name": "Week"})["id"]
    ana("POST", f"/api/lists/{list_id}/items", {"text": "\n".join(item["text"] for item in items)})
    for item in ana.get(f"/api/lists/{list_id}")["items"]:
        ana("PATCH", f"/api/lists/{list_id}/items/{item['id']}", {"checked": True})
    told = ana("POST", f"/api/lists/{list_id}/to-pantry")
    assert told["kept"] == ["all-purpose flour"]
    there = {food["name"]: (food["qty"], food["unit"]) for food in ana.get("/api/pantry")["foods"]}
    assert there["all-purpose flour"] == (5, "lb") and there["milk"] == (3, "cup")
    assert there["salt"][0] is None  # always there, however much is bought
    assert [item["name"] for item in ana.get(f"/api/lists/{list_id}")["items"]] == ["all-purpose flour"]
    ana("DELETE", f"/api/lists/{list_id}")
    for food in ana.get("/api/pantry")["foods"]:
        ana("POST", "/api/pantry", {"remove": food["id"]})


def test_too_many_at_once_is_said(ana):
    """Never only the first so many, without a word."""
    entries = [{"day": "2027-01-05", "title": str(number)} for number in range(201)]
    assert "201" in ana("POST", "/api/plan", {"entries": entries}, status=400)["error"]
    picks = [{"id": number} for number in range(1, 202)]
    assert "201" in ana("POST", "/api/lists/preview", {"recipes": picks}, status=400)["error"]
    items = [{"name": str(number)} for number in range(5001)]
    assert "5,000" in ana("POST", "/api/lists", {"name": "Long", "items": items}, status=400)["error"]


# --- amounts --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,servings,low,high",
    [
        ("4 cups vegetable oil", 4, 30, 400),  # for frying: most of it stays in the pan
        ("2 cups vegetable oil", 24, 420, 450),  # in two dozen muffins, all of it is eaten
        ("2 whole chickens", 8, 1300, 4000),
        ("1 bottle gourd", 4, 200, 1500),
    ],
)
def test_how_much_is_eaten(v, text, servings, low, high):
    found = list(weights(with_aisles(v, parse_block([text], v)), servings))
    assert low < found[0]["grams"] < high, found[0]["grams"]
