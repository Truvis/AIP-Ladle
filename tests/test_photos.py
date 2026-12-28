"""Photos and details that come along with a recipe from a web page."""

import sqlite3
import subprocess
import sys

from conftest import ROOT, Site
from app import config, db, images
import make


def test_finds_the_photos_of_the_dish(people, web):
    Site.seen.clear()
    got = people["ana"]("POST", "/api/import", {"url": web + "/gallery"})
    asked = [path for path, _, _ in Site.seen if path != "/gallery"]
    # The large version of each photo, and nothing from the header, ad, author box, sidebar or related recipes
    assert not [
        path
        for path in asked
        if path[:9] in ("/photo/90", "/photo/91", "/photo/93", "/photo/94", "/photo/95")
    ]
    assert "/photo/12.jpg" in asked and "/photo/11.jpg" in asked and "/photo/10-1200x800.jpg" in asked
    assert not any("logo" in path for path in asked)
    # Dishes 10, 11 and 12. The second copy of 10, the broken file and the tiny one are left out.
    assert len(got["images"]) == 1 and len(got["more_images"]) == 2, asked
    main = people["ana"].raw("GET", f"/img/{got['images'][0]}/full")
    assert images.looks_like(images.measure(main.content)[2], images.measure(make.photo(10, (1200, 800)))[2])
    # The recipe site is told which of its pages asked, because some refuse otherwise
    referers = {headers.get("Referer") for path, headers, _ in Site.seen if path.startswith("/photo/")}
    assert referers == {web + "/gallery"}


def test_one_picture_when_adding_many(people, web):
    got = people["ana"]("POST", "/api/import", {"url": web + "/gallery", "one_picture": True})
    assert len(got["images"]) == 1 and got["more_images"] == []


def test_keeps_chosen_photos_and_where_it_came_from(people, web):
    ana = people["ana"]
    got = ana("POST", "/api/import", {"url": web + "/gallery"})
    assert (got["author"], got["published"], got["source_url"]) == (
        "Maya Lopez",
        "2024-03-09",
        web + "/gallery",
    )
    chosen = [got["more_images"][0], got["images"][0]]
    rid = ana("POST", "/api/recipes", {**got, "images": chosen})["id"]
    saved = ana.get(f"/api/recipes/{rid}")
    assert saved["images"] == chosen
    assert (saved["author"], saved["published"], saved["source_name"]) == (
        "Maya Lopez",
        "2024-03-09",
        got["source_name"],
    )
    copy = ana.get(f"/api/recipes/{ana('POST', f'/api/recipes/{rid}/copy')['id']}")
    assert (copy["author"], copy["published"], copy["source_url"]) == (
        "Maya Lopez",
        "2024-03-09",
        web + "/gallery",
    )
    exported = next(r for r in ana.get("/api/export") if r["name"] == "Tomato Soup")
    assert exported["author"]["name"] == "Maya Lopez" and exported["datePublished"] == "2024-03-09"
    assert exported["url"] == web + "/gallery"
    ana("DELETE", f"/api/recipes/{copy['id']}")
    ana("DELETE", f"/api/recipes/{rid}")


def test_author_from_elsewhere_on_the_page():
    """The ways sites say who wrote a recipe, apart from the plain one."""
    from app import importer

    lines = {"recipeIngredient": ["1 egg", "2 cups milk"], "recipeInstructions": "Mix."}
    recipe = {"@type": "Recipe", "name": "Flan", **lines}
    person = {"@type": "Person", "@id": "#sam", "name": "Sam Ek"}
    head = '<meta name="author" content="Jo"><meta property="article:published_time" content="2023-01-02T03:04Z">'
    micro = """<div itemscope itemtype="https://schema.org/Recipe"><h1 itemprop="name">Flan</h1>
    <span itemprop="author" itemscope itemtype="https://schema.org/Person"><b itemprop="name">Lee</b></span>
    <time itemprop="datePublished" datetime="2020-05-06">May 6</time><p itemprop="recipeIngredient">1 egg</p>
    <p itemprop="recipeInstructions">Mix.</p></div>"""
    for page, author, published in (
        (
            make.page("x", "", make.ld({"@graph": [{**recipe, "author": {"@id": "#sam"}}, person]})),
            "Sam Ek",
            "",
        ),
        (make.page("x", "", make.ld({**recipe, "author": ["Al", {"name": "Bo"}]})), "Al, Bo", ""),
        (make.page("x", "", make.ld({**recipe, "author": {"@id": "#gone"}}) + head), "Jo", "2023-01-02"),
        (make.page("x", "", make.ld({**recipe, "author": "https://x.test/sam"})), "", ""),
        (make.page("x", micro), "Lee", "2020-05-06"),
        (make.page("x", "", make.ld({**recipe, "datePublished": "2024-00-00"})), "", ""),
    ):
        got = importer.read_html(page, "https://x.test/flan")
        assert (got["author"], got["published"], got["title"]) == (author, published, "Flan")


def test_bad_details_are_left_out(people):
    ana = people["ana"]
    for address in (
        "http://",
        "https://[",
        "http://a b",
        "javascript:alert(1)",
        "http://x:port/",
        "ftp://x/",
    ):
        body = {"title": "T", "steps": ["x"], "source_url": address, "published": "soon"}
        rid = ana("POST", "/api/recipes", body)["id"]
        got = ana.get(f"/api/recipes/{rid}")
        assert got["source_url"] == "" and got["published"] == "", address
        ana("DELETE", f"/api/recipes/{rid}")


def test_small_photo_is_better_than_none(people, web):
    page = make.page(
        "X", '<img src="/photo/20-200x150.jpg">', make.ld({**make.SOUP, "image": "/photo/20-200x150.jpg"})
    )
    got = people["ana"]("POST", "/api/import", {"html": page, "url": web + "/x"})
    assert len(got["images"]) == 1


def test_only_an_icon_is_like_no_photo(people, web):
    page = make.page("X", "", make.ld({**make.SOUP, "image": "/photo/20-20x20.jpg"}))
    got = people["ana"]("POST", "/api/import", {"html": page, "url": web + "/x"})
    assert got["images"] == []


def test_missing_photo_is_mentioned(people, web):
    page = make.page("X", "", make.ld({**make.SOUP, "image": "/broken.jpg"}))
    got = people["ana"]("POST", "/api/import", {"html": page, "url": web + "/x"})
    assert got["images"] == [] and any("picture" in warning for warning in got["warnings"])


def test_opens_a_database_from_the_first_version(tmp_path):
    """Version 1.0 had no author and published columns. They are added, and nothing is lost."""
    file = tmp_path / "ladle.db"
    con = sqlite3.connect(file)
    for column in ("author", "published"):
        assert f"  {column} TEXT" in db.SCHEMA
    old = "\n".join(
        line for line in db.SCHEMA.splitlines() if not line.startswith(("  author TEXT", "  published TEXT"))
    )
    con.executescript(old)
    con.execute("INSERT INTO households(id, name) VALUES(1, 'Home')")
    con.execute(
        "INSERT INTO users(id, username, display_name, password, household_id) VALUES(1, 'a', 'A', 'x', 1)"
    )
    con.execute("INSERT INTO recipes(id, owner_id, title) VALUES(7, 1, 'Old pie')")
    con.commit()
    con.close()
    check = "from app import db; db.init(); db.init(); c = db.connect(); print(*c.execute('SELECT title, author, published FROM recipes').fetchone(), sep='|')"
    env = {"DATA_DIR": str(tmp_path), "PATH": "/usr/bin:/bin"}
    done = subprocess.run([sys.executable, "-c", check], cwd=ROOT, env=env, capture_output=True, text=True)
    assert done.stdout.strip() == "Old pie||", done.stderr
    assert tmp_path != config.DATA_DIR


def test_change_an_item_with_two_amounts(people):
    """Changing the name of "½ cup + 2 lb cilantro" must not lose one of the amounts."""
    ana = people["ana"]
    lid = ana("POST", "/api/lists", {"name": "Amounts", "items": []})["id"]
    ana("POST", f"/api/lists/{lid}/items", {"text": "1/2 cup cilantro\n2 lb cilantro"})
    item = ana.get(f"/api/lists/{lid}")["items"][0]
    assert len(item["amounts"]) == 2
    for text, name, amounts in (
        ("½ cup + 2 lb parsley", "parsley", [(0.5, "cup"), (2, "lb")]),
        ("3 onions", "onion", [(3, "")]),
        ("1 lb + 2 lb rice", "rice", [(3, "lb")]),
        ("paper towels", "paper towels", []),
    ):
        ana("PATCH", f"/api/lists/{lid}/items/{item['id']}", {"text": text})
        now = ana.get(f"/api/lists/{lid}")["items"][0]
        assert name in now["name"] and [(a["qty"], a["unit"]) for a in now["amounts"]] == amounts, (text, now)
    ana("DELETE", f"/api/lists/{lid}")
