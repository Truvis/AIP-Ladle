"""A hundred recipes at once, from pages in twenty formats, the way someone moves in with their bookmarks."""

import time

import pytest

import hundred
from conftest import ROOT, Site
from app import batch, db, dishes, importer, upkeep, vocab
from app.ingredients import parse_block


def finished(person, seconds=120):
    """Wait until the links in the background are done, and return the list."""
    for _ in range(seconds * 5):
        got = person.get("/api/import/batch")
        if not got["busy"]:
            return got
        time.sleep(0.2)
    raise AssertionError(got["counts"])


@pytest.fixture
def quick(monkeypatch):
    """All test pages are on one site, so don't wait between them."""
    monkeypatch.setattr(batch, "SAME_SITE_WAIT", 0)
    monkeypatch.setattr(batch, "TRY_AGAIN", (0.1, 0.1))


@pytest.fixture
def ana(people):
    """Ana, without recipes before and after."""

    def empty():
        while mine := person.get("/api/recipes?mine=1&limit=200")["recipes"]:
            person("POST", "/api/recipes/bulk", {"ids": [r["id"] for r in mine], "delete": True})
        person("DELETE", "/api/import/batch")

    person = people["ana"]
    empty()
    yield person
    empty()


def wanted_tags(words, names):
    """The tags in "chicken bell pepper cilantro", which are names of one or two words."""
    out, rest = set(), f" {words} "
    for name in sorted(names, key=len, reverse=True):
        if f" {name} " in rest:
            out.add(name)
            rest = rest.replace(f" {name} ", " | ")
    assert not rest.replace("|", "").strip(), rest
    return out


def test_a_hundred_recipes_from_twenty_kinds_of_pages(ana, web, quick):
    ana("POST", "/api/import/batch", {"urls": [f"{web}/hundred/{number}" for number in range(100)]})
    got = finished(ana)
    assert got["counts"] == {"added": 100}, [item for item in got["items"] if item["state"] != "added"]
    names = {tag["name"]: tag["kind"] for tag in ana.get("/api/tags?all=1")["tags"]}
    wrong = []
    for item, link in zip(hundred.ITEMS, got["items"], strict=True):
        saved = ana.get(f"/api/recipes/{link['recipe_id']}")
        tags = {tag["name"] for tag in saved["tags"]}
        kinds = {kind: {name for name in tags if names[name] == kind} for kind in ("course", "cuisine")}
        found = {
            "title": saved["title"],
            "ingredients": [line["original"].replace("▢", "").strip() for line in saved["ingredients"]],
            "steps": [step["text"] for step in saved["steps"]],
            "total": saved["total_min"],
            "servings": saved["servings"],
            "author": saved["author"],
            "published": saved["published"],
            "photos": len(saved["images"]),
            "source": saved["source_url"],
            "tags": {name for name in tags if names[name] == "ingredient"},
            "course": kinds["course"] - {"lunch"},  # that comes on top, see test_lunch()
            "cuisine": kinds["cuisine"],
            "quick": "quick" in tags,
        }
        lines = item["ingredients"]
        if item["number"] % 20 == 19:  # these are written with "½"
            lines = [
                line.replace("1 1/2", "1½").replace("1/2", "½").replace("1/4", "¼").replace("3/4", "¾")
                for line in lines
            ]
        expected = {
            "title": item["title"],
            "ingredients": lines,
            "steps": hundred.STEPS,
            "total": item["total"],
            "servings": item["servings"],
            "author": item["author"],
            "published": item["published"],
            "photos": 1,
            "source": f"{web}/hundred/{item['number']}",
            "tags": wanted_tags(item["tags"], [name for name, kind in names.items() if kind == "ingredient"]),
            "course": {item["course"]},
            "cuisine": {item["cuisine"]} - {None},
            "quick": item["total"] <= 30,
        }
        style = hundred.STYLES[item["number"] % 20].__doc__
        wrong += [
            f"{item['title']} ({style}) {k}: {found[k]} instead of {expected[k]}"
            for k in found
            if found[k] != expected[k]
        ]
    assert not wrong, "\n".join(wrong)
    assert ana.get("/api/duplicates")["groups"] == []  # a hundred different dishes: none is taken for another
    # The same links again, written differently: nothing is added twice
    again = [f"{web}/hundred/{number}/?utm_source=mail" for number in range(100)]
    ana("POST", "/api/import/batch", {"urls": again})
    assert finished(ana)["counts"] == {"duplicate": 100}
    assert ana.get("/api/recipes?mine=1")["total"] == 100


def test_everything_that_can_happen_to_a_link(ana, web, quick):
    links = [
        "/jsonld",
        "/jsonld#comments",
        "/copy-of-jsonld",
        "/blocked",
        "/busy",
        "/headings",
        "/no-steps",
        "/loop",
        "/missing",
    ]
    ana("POST", "/api/import/batch", {"urls": [web + link for link in links] + [web + "/jsonld", " "]})
    got = finished(ana)
    states = {item["url"].removeprefix(web): item["state"] for item in got["items"]}
    assert len(got["items"]) == len(links)  # the same link twice is one link
    assert sorted((states["/jsonld"], states["/jsonld#comments"], states["/copy-of-jsonld"])) in (
        ["added", "duplicate", "similar"],
        ["added", "similar", "similar"],  # when the copy came first
    )
    assert (states["/headings"], states["/no-steps"]) == ("added", "incomplete")
    assert all(states[link] == "failed" for link in ("/blocked", "/busy", "/loop", "/missing"))
    notes = {item["url"].removeprefix(web): item["note"] for item in got["items"]}
    assert "No method was found" in notes["/no-steps"] and "slow down" in notes["/busy"]
    tries = sum(1 for path, *_ in Site.seen if path == "/busy")
    assert tries == 3  # a site that is busy is asked again, twice
    # Adding one that looks like another after all, and trying a failed one again
    similar = next(item for item in got["items"] if item["state"] == "similar")
    ana("POST", "/api/import/batch/retry", {"ids": [similar["id"]], "anyway": True})
    after = next(item for item in finished(ana)["items"] if item["id"] == similar["id"])
    assert after["state"] in ("added", "duplicate")
    ana("POST", "/api/import/batch", {"urls": []}, status=400)
    ana("POST", "/api/import/batch", {"urls": [f"x{n}" for n in range(5001)]}, status=400)


def test_goes_on_after_a_restart(ana, people, web, quick):
    """What was being read when the app stopped is read again. Other people's links are none of your business."""
    with db.session() as con:
        user = con.execute("SELECT id FROM users WHERE username='ana'").fetchone()[0]
        con.execute(
            "INSERT INTO import_queue(user_id, url, state) VALUES(?,?,'reading')", (user, web + "/microdata")
        )
    stop = batch.threading.Event()
    batch.start(stop)
    assert finished(ana)["counts"] == {"added": 1}
    stop.set()
    assert people["ben"].get("/api/import/batch")["items"] == []


def test_a_link_never_gets_stuck(ana, web, quick, monkeypatch):
    def broken(ctx):
        raise RuntimeError("disk full")

    monkeypatch.setattr(batch, "import_recipe", broken)
    ana("POST", "/api/import/batch", {"urls": [web + "/jsonld", "http://[broken"]})
    got = finished(ana, 20)
    assert got["counts"] == {"failed": 2} and "went wrong" in got["items"][0]["note"]
    monkeypatch.undo()
    ana("POST", "/api/import/batch/retry", {"ids": [got["items"][0]["id"]]})
    assert finished(ana, 20)["counts"] == {"failed": 1, "added": 1}


def test_course_and_cuisine_written_on_the_page():
    card = hundred.page(10).replace("<p>Serves", "<p>Course: Dinner</p><p>Cuisine</p><p>Greek</p><p>Serves")
    assert importer.read_html(card)["keywords"] == ["Dinner", "Greek"]
    # Labels, numbers and units in boxes of their own, one after another
    boxes = "<div>Prep Time</div><div>10</div><div>mins</div><div>Total Time:</div><div>1 hr 5 mins</div><div>Cook Time</div><div>55 mins</div><div>Servings</div><div>6</div><div>people</div>"
    page = hundred.page(13)
    start, end = page.index("<p>Total Time"), page.index("<h2>Ingredients")
    got = importer.read_html(page[:start] + boxes + page[end:])
    assert (got["prep_min"], got["cook_min"], got["total_min"], got["servings"]) == (10, 55, 65, 6)


def test_one_site_is_not_hurried(ana, web, monkeypatch):
    monkeypatch.setattr(batch, "SAME_SITE_WAIT", 0.7)
    started = time.time()
    ana("POST", "/api/import/batch", {"urls": [web + "/hundred/1", web + "/hundred/2", web + "/hundred/3"]})
    finished(ana)
    assert time.time() - started > 1.4


def test_similar_recipes(ana):
    save = lambda title, *lines, **more: ana(
        "POST", "/api/recipes", {"title": title, "ingredients": lines, "steps": ["x"], **more}
    )["id"]
    check = lambda title, *lines, **more: (
        ana("POST", "/api/duplicates/check", {"title": title, "ingredients": lines, **more})["duplicate"]
        or {}
    ).get("why")
    tacos = ("1 lb chicken thighs", "8 corn tortillas", "1/2 cup cilantro", "2 limes", "1 onion")
    save("Chicken Tacos", *tacos, source_url="http://www.example.com/chicken-tacos/")
    assert check("Anything", "1 egg", source_url="https://example.com/chicken-tacos?utm_source=x") == "link"
    assert check("Anything", "1 egg", source_url="https://m.example.com/chicken-tacos/print/") == "link"
    assert check("The Best Easy Chicken Tacos Recipe", *tacos) == "similar"
    assert (
        check(
            "chicken taco", "2 lbs chicken thighs", "corn tortilla", "fresh coriander leaves", "lime wedges"
        )
        == "similar"
    )
    # Two sites, each with its own banana bread
    bread = ("2 cups flour", "1 cup sugar", "2 eggs", "1/2 cup butter", "3 bananas", "1 tsp baking soda")
    save("Banana Bread", *bread)
    other = ("240 g flour", "3/4 cup sugar", "1 egg", "1/3 cup butter", "2 bananas", "1 1/2 tsp baking soda")
    assert check("Easy Banana Bread", *other) is None
    twice = ("4 cups flour", "2 cups sugar", "4 eggs", "1 cup butter", "6 bananas", "2 tsp baking soda")
    assert check("Banana Bread", *bread) == check("My Banana Bread", *twice) == "similar"
    # Different dishes that have a lot in common
    assert check("Chicken Tacos", "2 lb shrimp", "1 cup rice") is None
    assert (
        check("Beef Tacos", "1 lb ground beef", "8 corn tortillas", "1/2 cup cilantro", "2 limes", "1 onion")
        is None
    )
    assert check("Chicken Soup", *tacos[:1], "3 carrots", "2 stalks celery") is None
    assert check("Chicken Tacos") == "similar"  # nothing but a title to go by


def test_duplicates_in_the_library(ana, people):
    save = lambda title, who=ana, **more: who(
        "POST",
        "/api/recipes",
        {"title": title, "ingredients": ["2 eggs", "1 cup milk", "1 cup flour"], "steps": ["x"], **more},
    )["id"]
    one, two, other = save("Crepes"), save("Easy Crepes"), save("Popovers")
    copy = ana("POST", f"/api/recipes/{one}/copy")["id"]
    secret = save("Crepes", people["ben"], visibility="private")
    groups = lambda: [[r["id"] for r in group] for group in ana.get("/api/duplicates")["groups"]]
    assert groups() == [[one, two, copy]] or groups() == [[one, two], [two, copy]]
    assert secret not in groups()[0] and other not in groups()[0]
    ana("POST", "/api/duplicates/different", {"ids": [one, two, copy]})
    assert groups() == []
    ana("POST", "/api/duplicates/different", {"ids": [one, secret]}, status=404)
    ana("POST", "/api/duplicates/different", {"ids": [one]}, status=404)
    people["ben"]("DELETE", f"/api/recipes/{secret}")


def test_own_copy_is_not_a_duplicate(ana):
    rid = ana(
        "POST",
        "/api/recipes",
        {"title": "Flan", "ingredients": ["2 eggs"], "steps": ["x"], "source_url": "https://x.test/f"},
    )["id"]
    ana("POST", f"/api/recipes/{rid}/copy")
    assert ana.get("/api/duplicates")["groups"] == []


def test_importing_your_own_file_twice(ana):
    import json

    ana("POST", "/api/recipes", {"title": "Flan", "ingredients": ["2 eggs", "1 cup milk"], "steps": ["x"]})
    got = ana.bring("r.json", json.dumps(ana.get("/api/export")))["Flan"]
    assert got["state"] == "similar"
    ana("POST", "/api/import/batch/retry", {"ids": [got["id"]], "anyway": True})
    assert ana.finished()["items"][1]["state"] == "added" and ana.get("/api/recipes?q=flan")["total"] == 2


def test_details_from_the_site_are_kept(ana, web):
    got = ana("POST", "/api/import", {"url": web + "/details"})
    rid = ana("POST", "/api/recipes", got)["id"]
    details = ana.get(f"/api/recipes/{rid}")["details"]
    assert details == {
        "rating": 4.5,
        "rating_count": 1812,
        "updated": "2025-02-03",
        "category": ["Dinner"],
        "cuisine": ["Tex-Mex"],
        "keywords": ["weeknight", "crowd pleaser"],
        "diet": ["Gluten Free"],
        "method": "Braising",
        "equipment": ["Dutch oven", "Blender"],
        "cost": "$12",
        "language": "en-US",
        "publisher": "Test Kitchen",
        "video": "https://example.com/v.mp4",
        "photo_credit": "Lee Park",
        "read_by": ["jsonld"],
    }
    # Kept when an editor doesn't send them, in a copy, and through a file
    ana(
        "PUT",
        f"/api/recipes/{rid}",
        {"title": "Chili", "ingredients": ["2 cans kidney beans"], "steps": ["x"]},
    )
    assert ana.get(f"/api/recipes/{rid}")["details"] == details
    copy = ana("POST", f"/api/recipes/{rid}/copy")["id"]
    assert ana.get(f"/api/recipes/{copy}")["details"] == details
    assert importer.from_schema(ana.get("/api/export")[0], "")["title"] == "Chili"
    assert ana.get("/api/export")[0]["ladleDetails"] == details
    bad = {
        "title": "Bad",
        "steps": ["x"],
        "details": {"video": "javascript:alert(1)", "rating": "x", "keywords": "x", "other": 1},
    }
    rid = ana("POST", "/api/recipes", bad)["id"]
    assert ana.get(f"/api/recipes/{rid}")["details"] == {}


def test_odd_ratings():
    rate = lambda **value: importer._rating({f"{name}": v for name, v in value.items()})
    assert rate(ratingValue="9", bestRating="10") == 4.5 and rate(ratingValue=4.52) == 4.5
    assert rate(ratingValue="n/a") is None and rate() is None and rate(ratingValue=9) is None


def test_what_kind_of_dish_it_is():
    kind = lambda title, *tags, given=None, total=None: dishes.suggest(title, given or {}, tags, total)
    assert kind("Slow Cooker Chicken Taco Soup", "chicken") == ["soup", "mexican", "slow cooker"]
    assert kind("Grandma's Sunday Surprise", "beef") == ["main dish"]
    assert kind("Grandma's Sunday Surprise", "potato") == []  # nothing is claimed without a reason
    assert kind("Cheese Scones with Chive Butter", total=25) == ["breakfast", "quick"]
    # The site knows best
    assert "soup" in kind("Ramen", given={"main dish": "course", "korean": "cuisine"})  # "dinner" says little
    assert "drink" in kind("Green smoothie", given={"breakfast": "course"})  # what it is goes with it
    assert "dessert" not in kind("Coffee cake", given={"breakfast": "course"})
    assert "japanese" not in kind("Ramen", given={"main dish": "course", "korean": "cuisine"})
    # "American" is what sites put on everything, so a title that says more goes with it
    assert "thai" in kind("Thai basil beef", given={"american": "cuisine"})
    assert "italian" not in kind("Tomato risotto", given={"spanish": "cuisine"})
    assert "american" not in kind("Korean-style crispy chicken burger")
    assert "chinese" not in kind("Mandarin Orange, Chicken, and Rice", "chicken")
    for name in ("Garlic chili oil", "Thai mango, chilli & lime cups"):
        assert "soup" not in kind(name)
    assert "soup" in kind("Turkey chili recipe II", "turkey")
    assert kind("Pea and bacon tart", "peas", "bacon") == kind("Rabbit pie", "rabbit") == ["main dish"]
    assert kind("Sweet-and-sour spareribs", "pork") == ["main dish", "chinese"]
    assert "sauce" not in kind("Green salad with lemon vinaigrette", given={"salad": "course"})
    # Nothing ever claims that a dish is safe for a diet
    text = (dishes.Path(dishes.__file__).with_name("dish_seed.txt")).read_text("utf-8")
    assert "## diet" not in text


def test_every_dish_tag_exists():
    """dish_seed.txt may only use tags that are in tag_seed.txt."""
    known = {name for _, line in vocab._sections("tag_seed.txt") for name, _ in vocab.split_foods(line)}
    known = {name.lstrip("+") for name in known}
    for words in dishes._words().values():
        assert set(words.values()) - {"none"} <= known, set(words.values()) - known


def test_hundreds_of_dishes_by_name():
    """tests/fixtures/dishes.txt has the course and cuisine a person gave 460 dishes. A few are a matter of taste."""
    kinds = {
        name.lstrip("+"): kind
        for kind, line in vocab._sections("tag_seed.txt")
        for name, _ in vocab.split_foods(line)
    }
    wrong, dishes_seen = {"course": [], "cuisine": []}, 0
    for line in (ROOT / "tests" / "fixtures" / "dishes.txt").read_text("utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        title, course, cuisine, *foods = [part.strip() for part in line.split("|")]
        dishes_seen += 1
        got = dishes.suggest(title, {}, foods, None)
        for kind, wanted in (("course", course), ("cuisine", cuisine)):
            found = [tag for tag in got if kinds.get(tag) == kind and tag != "lunch"] or [
                "-"
            ]  # that comes on top
            if found != [wanted]:
                wrong[kind].append(f"{title}: {found[0]} instead of {wanted}")
    assert dishes_seen > 450
    for kind, mistakes in wrong.items():
        assert len(mistakes) <= dishes_seen * 0.015, (kind, mistakes)


def test_a_course_from_the_ingredients():
    """A name that says nothing still ends up on the right shelf."""
    course = lambda main, others=(): dishes.suggest("Grandma's Favorite", {}, main, None, "", others)
    assert course(["chicken", "onion"]) == ["main dish"]
    assert course(["chocolate"], ["sugar", "all-purpose flour"]) == ["dessert"]
    assert course([], ["bread flour", "yeast", "salt"]) == ["baking"]
    assert course(["pasta", "tomato", "garlic"]) == ["main dish"]
    assert course(["zucchini", "garlic"], ["olive oil"]) == ["side dish"]
    assert course([]) == []


@pytest.mark.parametrize(
    "label,tags",
    [
        ("Soups & Stews", ["soup"]),
        ("Cookies & Bars", ["dessert"]),
        ("Easy Weeknight Dinners", ["main dish"]),
        ("Main dish > Poultry", ["main dish"]),
        ("Indian Inspired", ["indian"]),
        ("Mexican American", ["mexican"]),
        ("US", ["american"]),
        ("Poultry", []),
        ("Our favorite things", []),
    ],
)
def test_labels_of_sites(people, label, tags):
    with db.session() as con:
        assert [tag["name"] for tag in vocab.Vocab(con).tags_for_label(label)] == tags


# --- ingredient names ----------------------------------------------------------------------------

LINES = [line.split("|") for line in (hundred.HERE / "lines.txt").read_text("utf-8").splitlines() if line]


def test_ingredient_lines_as_sites_write_them(people):
    """tests/fixtures/lines.txt has lines from all sorts of recipes, with the food and tag they stand for."""
    with db.session() as con:
        words = vocab.Vocab(con)
    wrong = []
    for line, food, tag in LINES:
        found = parse_block([line], words)[0]
        if (found["food"] or "-", found["tag"] or "-") != (food, tag):
            wrong.append(f"{line}: {found['food']} / {found['tag']} instead of {food} / {tag}")
    assert not wrong, "\n".join(wrong)


def test_new_foods_reach_a_site_that_already_runs(tmp_path, monkeypatch):
    """The dictionary of version 1.1, with changes by an admin, is brought up to date without undoing those."""
    from app import config
    from conftest import ROOT

    monkeypatch.setattr(config, "DB_PATH", tmp_path / "old.db")
    current = (ROOT / "app" / "vocab_seed.txt").read_text("utf-8")
    # A small dictionary from before, in which "brisket" was another word for beef
    old = "## Meat\nbeef: beef (brisket, pot roast), ground beef\nrice: rice\n## Other\ncheese: cheese (provolone)\n"
    monkeypatch.setattr(vocab, "HERE", tmp_path)
    (tmp_path / "vocab_seed.txt").write_text(old, "utf-8")
    (tmp_path / "tag_seed.txt").write_text((ROOT / "app" / "tag_seed.txt").read_text("utf-8"), "utf-8")
    db.init()
    with db.session() as con:
        con.execute("DELETE FROM settings WHERE key='vocab_version'")
        con.execute("INSERT INTO foods(name, aisle) VALUES('my smoked cheese', 'Dairy')")
        mine = con.execute("SELECT MAX(id) FROM foods").fetchone()[0]
        vocab.add_alias(con, "provolone", food_id=mine, replace=True)
        con.execute("UPDATE tags SET name='beefy things' WHERE name='beef'")
        beef = con.execute("SELECT id FROM tags WHERE name='beefy things'").fetchone()[0]
        vocab.add_alias(con, "beef", tag_id=beef)
        con.execute(
            "INSERT INTO users(id, username, display_name, password, household_id) VALUES(1,'a','A','x',1)"
        )
        con.execute("INSERT INTO recipes(id, owner_id, title) VALUES(1, 1, 'Smoked brisket')")
        con.execute(
            "INSERT INTO ingredients(recipe_id, pos, original, rest, name) VALUES(1, 0, '4 lb brisket', 'brisket', 'beef')"
        )
    (tmp_path / "vocab_seed.txt").write_text(current, "utf-8")
    db.init()
    with db.session() as con:
        row = con.execute("SELECT f.name FROM ingredients i JOIN foods f ON f.id=i.food_id").fetchone()
        assert row[0] == "brisket"  # recipes that were there already get the more precise name
        words = vocab.Vocab(con)
        assert words.food_for("provolone")["name"] == "my smoked cheese"
        assert words.food_for("brisket")["tag"] == "beefy things"
        assert words.food_for("tilapia")["tag"] == "white fish"
        count = con.execute("SELECT COUNT(*) FROM foods").fetchone()[0]
    db.init()  # only once
    with db.session() as con:
        assert con.execute("SELECT COUNT(*) FROM foods").fetchone()[0] == count


def test_an_older_library_learns_better_names(ana):
    """What an older version stored: a heading as an ingredient, and foods it learned under poor names."""
    from app import db, upkeep, vocab

    rid = ana(
        "POST",
        "/api/recipes",
        {"title": "Old one", "ingredients": ["1 cup milk", "1 lb linguica", "2 eggs"], "steps": ["Mix."]},
    )["id"]
    with db.session() as con:
        con.execute("UPDATE ingredients SET original='For the sauce', food_id=NULL WHERE recipe_id=? AND original='1 cup milk'", (rid,))  # fmt: skip
        tag = con.execute("INSERT INTO tags(name, kind) VALUES('room', 'ingredient')").lastrowid
        food = con.execute(
            "INSERT INTO foods(name, aisle, tag_id, needs_review) VALUES('room', 'Other', ?, 1)", (tag,)
        ).lastrowid
        vocab.add_alias(con, "room", food_id=food)
        con.execute("UPDATE foods SET needs_review=1, aisle='Other' WHERE name='grapefruit juice'")
        con.execute("UPDATE settings SET value='3' WHERE key='vocab_version'")
        vocab.upgrade(con)
        upkeep.rebuild(con)
        assert not con.execute("SELECT 1 FROM foods WHERE name='room'").fetchone()
        assert con.execute("SELECT needs_review FROM foods WHERE name='grapefruit juice'").fetchone()[0] == 0
    got = ana.get(f"/api/recipes/{rid}")["ingredients"]
    assert [(line["section"], line["food"]) for line in got] == [
        ("For the sauce", "linguica"),
        ("For the sauce", "eggs"),
    ]


def test_what_a_title_is_about():
    """Mistakes that turned up when nearly a thousand real recipes were compared with what their own sites call them."""
    course = lambda title, *foods, others=(): dishes.suggest(title, {}, foods, None, "", others)[:1]
    for title, wanted in {
        "Rissoles with Curry Sauce": "main dish",  # the sauce is on the side
        "Make Tender Beef Tips and Gravy": "main dish",
        "BBQ Cauliflower Steaks and Herb Sauce": "main dish",
        "Honey and Mustard Sauce": "sauce",
        "Easy Taco Seasoning Recipe": "sauce",
        "Mexican Chicken Marinade": "sauce",
        "Sriracha Mayo": "sauce",
        "Salmon Loaf": "main dish",
        "Keto Lemon Loaf": "baking",
        "Slow Cooker Chicken & Biscuits": "main dish",
        "Easy Homemade Pizza Dough": "baking",
        "Easy Strawberry Bread (One Bowl)": "baking",  # what is in brackets says less
        "Chicken Costoletta (Cheesecake Factory Copycat)": "main dish",
        "Vanilla Cream Ale": "drink",
        "Pistachio Coquito": "drink",
        "Chinese Scallion Pancakes": "appetizer",
        "Gingerbread Pancakes": "breakfast",
        "Breakfast Frittata Muffins": "breakfast",
        "Ramen Eggs": "snack",
        "Homemade Ice Cream Sandwich": "dessert",
        "Caramel Apple Dip": "dessert",
        "Spinach Dip": "appetizer",
        "Side Dishes for Swordfish": "side dish",
        "Irish Cheddar and Beer Fondue": "appetizer",
    }.items():
        assert wanted in course(title), (title, course(title))
    assert course("Caramelized Onion Tart", "onion", others=["sugar", "black pepper"]) == ["main dish"]
    assert course("Rhubarb Tart", "rhubarb", others=["sugar"]) == ["dessert"]
    cuisine = lambda title: {"italian", "mexican", "greek"} & set(dishes.suggest(title, {}, [], None))
    assert not cuisine("Grilled Salmon with Pesto") and not cuisine("Pork Chops with Peach Salsa")
    assert cuisine("Pesto Pasta") == {"italian"} and cuisine("Chicken with Spaghetti") == {"italian"}


def test_lunch():
    """Dinner is a main dish. Lunch is a tag of its own, for what sites that tell them apart put under it."""
    kinds = lambda title, foods=(), given=None: dishes.suggest(title, given or {}, foods, None)
    assert "lunch" in kinds("Grilled Cheese") and "lunch" in kinds("Chicken Caesar Salad", ["chicken"])
    assert "lunch" not in kinds("Coleslaw", ["cabbage"]) and "lunch" not in kinds("Beef Stew", ["beef"])
    assert "lunch" not in kinds("Grilled Cheese", given={"main dish": "course"})  # its site said when


def test_what_a_site_calls_its_shelves(people):
    """ "Lunch & Dinner" is both, and a food that was learned from a recipe doesn't hide what a label means."""
    with db.session() as con:
        con.execute("INSERT OR IGNORE INTO tags(name, kind) VALUES('side', 'ingredient')")
        v = vocab.Vocab(con)
        names = lambda label: [tag["name"] for tag in v.tags_for_label(label)]
        assert (
            names("Sides") == ["side dish"] and names("Cakes") == ["dessert"] and names("Lunch") == ["lunch"]
        )
        assert set(names("Lunch & Dinner")) == {"lunch", "main dish"} and names("Supper") == ["main dish"]
        assert names("Appetizer or Side Dishes") == ["appetizer"] and names("Salads & Dressings") == ["salad"]
        assert names("Easy Weeknight Dinner Ideas") == ["main dish"] and names("Beef") == []
        ids = upkeep.automatic_tags(v, [], "Grandma's Favorite", [], None, (), ["Main Meals", "Lunch"])
        assert {v.tags[one]["name"] for one in ids} >= {"main dish", "lunch"}
        dessert = v.tag_names["dessert"]  # somebody chose the course already, so only lunch is news
        ids = upkeep.automatic_tags(v, [], "Grandma's Favorite", [], None, [dessert], ["Main Meals"])
        assert "main dish" not in {v.tags[one]["name"] for one in ids}
        con.execute("DELETE FROM tags WHERE name='side'")


def test_a_site_from_before_lunch_was_a_tag(people):
    """An older dictionary has lunch as another word for a main dish. Saved recipes get the new tag when it is upgraded."""
    with db.session() as con:
        con.execute("DELETE FROM tags WHERE name='lunch'")
        con.execute(
            "INSERT OR REPLACE INTO aliases(key, scope, tag_id, label) SELECT 'lunch', 'tag', id, 'lunch' FROM tags "
            "WHERE name='main dish'"
        )
        con.execute("UPDATE settings SET value='7' WHERE key='vocab_version'")
        assert vocab.Vocab(con).tag_for("lunch")[0]["name"] == "main dish"
        vocab.upgrade(con)
        v = vocab.Vocab(con)
        assert v.tag_for("lunch")[0]["name"] == "lunch" and v.tag_for("dinner")[0]["name"] == "main dish"
        assert upkeep.is_due(con)
        upkeep.rebuild(con)
