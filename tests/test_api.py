"""Every feature, through the same web requests the interface makes."""

import io
import json
import re
import time
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

import make
from app import config, db, download, importer, manage
from conftest import Client, Site

DAY = lambda n=0: (date.today() + timedelta(n)).isoformat()


def new(c, title, ings, **kw):
    return c(
        "POST",
        "/api/recipes",
        {"title": title, "ingredients": ings, "steps": ["Cook it."], "servings": 4, **kw},
    )["id"]


def names(r):
    return {x["name"] for x in r["tags"]}


# --- importing


def test_import_published_data(people, web):
    r = people["ana"]("POST", "/api/import", {"url": web + "/jsonld"})
    assert r["title"] == "Chicken Tacos & Lime Crema" and r["description"] == "Quick weeknight tacos."
    assert (r["servings"], r["prep_min"], r["cook_min"], r["total_min"]) == (4, 15, 20, 35)
    assert len(r["ingredients"]) == 9 and [s["section"] for s in r["steps"]] == [
        "Chicken",
        "Chicken",
        "To serve",
        "To serve",
    ]
    assert {"main dish", "mexican", "quick", "gluten-free"} <= set(r["tags"]) and r["ignored_keywords"] == [
        "easy",
        "tacos night",
    ]
    assert {"chicken", "cilantro", "tortilla", "lime", "cream", "garlic"} | {
        "salt",
        "black pepper",
        "olive oil",
        "chicken broth",
        "simmered",
    } == set(r["auto_tags"])
    assert len(r["images"]) == 1 and r["methods"] == ["jsonld"] and r["nutrition"]["calories"] == "420 kcal"


@pytest.mark.parametrize(
    "path,title,method,n_ing,n_steps",
    [
        ("/moved", "Chicken Tacos & Lime Crema", "jsonld", 9, 4),
        ("/broken-jsonld", "Rice Bowl", "jsonld", 2, 3),
        ("/microdata", "Buttermilk Pancakes", "microdata", 3, 2),
        ("/layout", "Lentil Soup", "layout", 3, 2),
        ("/partial", "Lentil Soup", "layout", 3, 2),
        ("/headings", "Grandma's Beef Stew", "headings", 3, 2),
    ],
)
def test_import_fallbacks(people, web, path, title, method, n_ing, n_steps):
    r = people["ana"]("POST", "/api/import", {"url": web + path})
    assert r["title"] == title and r["methods"][-1] == method
    assert (len(r["ingredients"]), len(r["steps"])) == (n_ing, n_steps), r


def test_import_groups_come_from_the_page(people, web):
    r = people["ana"]("POST", "/api/import", {"url": web + "/partial"})
    assert [i["section"] for i in r["ingredients"]] == ["Soup", "Soup", "Topping"] and "cilantro" in r[
        "auto_tags"
    ]


@pytest.mark.parametrize(
    "path,code",
    [
        ("/blocked", "blocked"),
        ("/missing", "missing"),
        ("/story", "no_recipe"),
        ("/loop", "unreachable"),
        ("/huge", "too_large"),
        ("/photo/1.jpg", "no_recipe"),
    ],
)
def test_import_problems_are_explained(people, web, path, code):
    r = people["ana"]("POST", "/api/import", {"url": web + path}, 422)
    assert r["code"] == code and r["error"]


def test_import_sent_page_text_and_photo(people):
    ana = people["ana"]
    r = ana("POST", "/api/import", {"html": make.PAGES["/headings"], "url": "https://blocked.example/stew"})
    assert r["source_url"] == "https://blocked.example/stew" and "green onion" in r["auto_tags"]
    text = "Lemon Rice\nServes 4\nPrep time: 5 mins\n\nIngredients\n1 cup basmati rice\n2 lemons\nFor the top:\n1 bunch coriander\n\nMethod\n1. Boil the rice for 12 minutes.\n2. Add lemon juice.\n\nNotes\nGood cold."
    r = ana("POST", "/api/import", {"text": text})
    assert (r["title"], r["servings"], r["prep_min"], len(r["ingredients"]), len(r["steps"]), r["notes"]) == (
        "Lemon Rice",
        4,
        5,
        3,
        2,
        "Good cold.",
    )
    assert r["ingredients"][2]["section"] == "For the top" and "cilantro" in r["auto_tags"]
    r = ana(
        "POST",
        "/api/import",
        {
            "text": "Fried eggs\n\n2 eggs\n1 tbsp butter\n\nMelt the butter in a pan over a medium heat.\n\nFry the eggs for 3 minutes."
        },
    )
    assert (r["title"], len(r["ingredients"]), len(r["steps"])) == ("Fried eggs", 2, 2)
    im = Image.new("RGB", (1000, 760), "white")
    f = ImageFont.truetype("DejaVuSans.ttf", 34)
    ImageDraw.Draw(im).multiline_text(
        (40, 30),
        "Tomato Soup\n\nIngredients\n2 cups tomatoes\n1 cup vegetable broth\n1 onion\n\nMethod\n1. Simmer for 20 minutes.\n2. Blend until smooth.",
        "black",
        f,
        spacing=16,
    )
    b = io.BytesIO()
    im.save(b, "PNG")
    r = ana("POST", "/api/import/photo", files={"file": ("card.png", b.getvalue())})
    assert r["title"] == "Tomato Soup" and {"tomato", "onion"} <= set(r["auto_tags"]) and len(r["steps"]) == 2


def test_import_needs_sign_in_and_public_address(people, web, monkeypatch):
    people["guest"]("POST", "/api/import", {"url": web + "/jsonld"}, 401)
    monkeypatch.setattr(config, "ALLOW_PRIVATE_URLS", False)
    for u in (
        web + "/jsonld",
        "http://localhost/",
        "http://192.168.1.1/",
        "http://[::1]/",
        "http://169.254.169.254/latest",
        "http://[::ffff:10.0.0.1]/",
        "http://0.0.0.0/",
        "http://2130706433/",
    ):
        with pytest.raises(download.ImportProblem) as e:
            download.fetch(u)
        assert e.value.code in ("private", "unreachable"), u
    for u in ("file:///etc/passwd", "ftp://x.com/a", "javascript:alert(1)"):
        with pytest.raises(download.ImportProblem):
            download.fetch(u)


# --- AI


@pytest.mark.parametrize(
    "provider,suffix,key,call",
    [
        ("ollama", "", "", "/api/chat"),
        ("openai", "/v1", "good", "/v1/chat/completions"),
        ("anthropic", "", "good", "/v1/messages"),
    ],
)
def test_ai_providers(people, web, provider, suffix, key, call):
    a, ana = people["admin"], people["ana"]
    a(
        "PUT",
        "/api/settings",
        {"ai_provider": provider, "ai_url": web + suffix, "ai_model": "m", "ai_key": key},
    )
    try:
        Site.seen.clear()
        r = ana("POST", "/api/import", {"url": web + "/story"})  # nothing readable, so AI steps in
        assert (
            r["methods"] == ["ai"]
            and r["title"] == "Cacio e Pepe"
            and {"main dish", "italian"} <= set(r["tags"])
            and r["ignored_keywords"] == ["made up tag"]
        )
        assert any("lobster" in w for w in r["warnings"])  # invented, so it is pointed out
        assert Site.seen[-1][0] == call
        n = len(Site.seen)
        assert ana("POST", "/api/import", {"url": web + "/layout"})["methods"] == ["layout"]
        assert not any(s[0] == call for s in Site.seen[n:])  # not used when it isn't needed
        assert ana("POST", "/api/import", {"url": web + "/jsonld", "force_ai": True})["images"]
        assert (
            ana(
                "POST", "/api/import/photo", files={"file": ("a.jpg", make.photo(1))}, data={"force_ai": "1"}
            )["title"]
            == "Cacio e Pepe"
        )
        assert "base64" in json.dumps(Site.seen[-1][2]) or "images" in json.dumps(Site.seen[-1][2])
        s = a.get("/api/settings")["settings"]
        assert "ai_key" not in s and s["ai_key_set"] == bool(key)
    finally:
        a("PUT", "/api/settings", {"ai_provider": "off", "ai_key": ""})


def test_ai_failures_do_not_break_imports(people, web):
    a, ana = people["admin"], people["ana"]
    assert a("POST", "/api/settings/ai-test", {"ai_provider": "ollama", "ai_url": web})["models"] == [
        "gemma3:4b"
    ]
    assert (
        "bad key"
        in a(
            "POST",
            "/api/settings/ai-test",
            {"ai_provider": "openai", "ai_url": web + "/v1", "ai_key": "nope"},
            502,
        )["error"]
    )
    a("PUT", "/api/settings", {"ai_provider": "ollama", "ai_url": "http://127.0.0.1:9", "ai_model": "m"})
    try:
        r = ana(
            "POST",
            "/api/import",
            {
                "html": "<h1>Toast</h1><h2>Ingredients</h2><ul><li>2 slices bread</li><li>1 tbsp butter</li></ul>"
            },
        )
        assert r["ingredients"] and any("Couldn't reach" in w for w in r["warnings"])
        assert (
            "Couldn't reach" in ana("POST", "/api/import", {"text": "1 egg", "force_ai": True}, 502)["error"]
        )
    finally:
        a("PUT", "/api/settings", {"ai_provider": "off", "ai_url": ""})
    ana("POST", "/api/import", {"text": "1 egg", "force_ai": True}, 400)


def test_key_is_not_sent_to_a_new_address(people, web):
    a = people["admin"]
    a(
        "PUT",
        "/api/settings",
        {"ai_provider": "openai", "ai_url": web + "/v1", "ai_model": "m", "ai_key": "good"},
    )
    assert a("POST", "/api/settings/ai-test", {})["models"]
    a("PUT", "/api/settings", {"ai_url": "https://evil.example/v1"})
    assert not a.get("/api/settings")["settings"]["ai_key_set"]
    a("PUT", "/api/settings", {"ai_provider": "off", "ai_url": ""})


# --- recipes, tags and who sees what


def test_tags_are_standard(people):
    ana = people["ana"]
    rid = new(
        ana,
        "Herby chicken",
        ["2 organic chicken breasts", "1 bunch organic cilantro", "1 cup chicken stock"],
        tags=["Crockpot", "Organic Cilantro", "butter"],
    )
    r = ana.get(f"/api/recipes/{rid}")
    assert names(r) == {"chicken", "cilantro", "slow cooker", "chicken broth", "butter", "main dish"}
    # an automatic tag that is taken off stays off
    body = {
        **r,
        "tags": ["slow cooker"],
        "hidden_tags": ["chicken"],
        "ingredients": [i["original"] for i in r["ingredients"]],
    }
    ana("PUT", f"/api/recipes/{rid}", body)
    assert names(ana.get(f"/api/recipes/{rid}")) == {"cilantro", "slow cooker", "chicken broth", "main dish"}
    assert ana("POST", "/api/tags/check", {"text": "cilanto"})["suggestions"][0] == "cilantro"
    ana("DELETE", f"/api/recipes/{rid}")
    ana.get(f"/api/recipes/{rid}", 404)


def test_privacy(people):
    ana, ben, guest, admin = (people[k] for k in ("ana", "ben", "guest", "admin"))
    img = ana("POST", "/api/images", files={"file": ("a.jpg", make.photo(2))})["ids"][0]
    ids = {
        v: new(
            ana, f"Secret {v}", ["1 cup saffron rice"], visibility=v, images=[img] if v == "private" else []
        )
        for v in ("public", "members", "private")
    }
    see = lambda c: {r["title"] for r in c.get("/api/recipes?q=secret")["recipes"]}
    assert (
        see(guest) == {"Secret public"}
        and see(ben) == {"Secret public", "Secret members"}
        and see(admin) == see(ben)
        and len(see(ana)) == 3
    )
    for c in (guest, ben, admin):
        c.get(f"/api/recipes/{ids['private']}", 404)
        assert c.raw("GET", f"/img/{img}/card").status_code == 404
    assert ana.raw("GET", f"/img/{img}/card").headers["content-type"] == "image/webp"
    ben("PUT", f"/api/recipes/{ids['public']}", {"title": "Mine now"}, 403)
    ben("DELETE", f"/api/recipes/{ids['public']}", status=403)
    guest("POST", "/api/recipes", {"title": "x"}, 401)
    ben("POST", f"/api/recipes/{ids['private']}/favorite", {"on": True}, 404)
    ben("POST", "/api/lists/preview", {"recipes": [{"id": ids["private"]}]}, 404)
    ben("POST", "/api/plan", {"entries": [{"recipe_id": ids["private"], "day": DAY()}]}, 404)
    # a share link opens one private recipe and nothing else, until it is switched off
    tok = ana("POST", f"/api/recipes/{ids['private']}/share", {"on": True})["token"]
    r = guest.get(f"/api/shared/{tok}")
    assert (
        r["title"] == "Secret private" and "share_token" not in r and guest.raw("GET", f"/img/{img}/full").ok
    )
    ana("POST", f"/api/recipes/{ids['private']}/share", {"on": False})
    guest.get(f"/api/shared/{tok}", 404)
    # planned by its owner, the name is hidden from the rest of the household
    ana("POST", "/api/plan", {"entries": [{"recipe_id": ids["private"], "day": DAY(40)}]})
    e = admin.get(f"/api/plan?from={DAY(40)}&to={DAY(40)}")["entries"][0]
    assert e["title"] == "Private recipe" and not e["recipe_id"]
    admin("PUT", "/api/settings", {"public_browsing": False})
    assert see(guest) == set() and guest.get(f"/api/recipes/{ids['public']}", 404)
    admin("PUT", "/api/settings", {"public_browsing": True})
    ana("POST", "/api/recipes/bulk", {"ids": list(ids.values()), "delete": True})
    assert see(ana) == set() and not (config.IMAGE_DIR / f"{img}.card.webp").exists()


@pytest.fixture(scope="module")
def book(people):
    ana = people["ana"]
    ids = dict(
        thai=new(
            ana,
            "Thai chicken curry",
            ["1 lb chicken thighs", "1 can coconut milk", "1/2 cup cilantro", "1 tbsp olive oil"],
            total_min=40,
            tags=["thai"],
        ),
        salad=new(
            ana,
            "Shrimp salad",
            ["1 lb prawns", "2 tbsp peanuts", "1/4 cup fresh coriander, chopped", "1 tbsp olive oil"],
            total_min=15,
            tags=["salad"],
        ),
        soup=new(
            ana,
            "Onion soup",
            ["4 onions", "4 cups chicken broth", "1/4 cup butter"],
            total_min=70,
            tags=["soup", "french"],
        ),
        roast=new(
            ana,
            "Roast chicken",
            ["1 whole chicken", "2 tbsp butter", "1 onion"],
            total_min=90,
            tags=["main dish"],
        ),
    )
    yield ids
    ana("POST", "/api/recipes/bulk", {"ids": list(ids.values()), "delete": True})


def test_search(people, book):
    g = people["guest"]
    find = lambda q, c=g: {r["title"] for r in c.get("/api/recipes?" + q)["recipes"]}
    assert find("with=chicken") == {"Thai chicken curry", "Roast chicken"}  # the soup only has chicken broth
    assert find("with=chicken+broth") == {"Onion soup"}
    assert find("with=chicken+thighs") == {"Thai chicken curry"}
    assert find("with=organic+cilantro") == {"Thai chicken curry", "Shrimp salad"} == find("with=coriander")
    assert find("with=cilantro&without=peanuts") == {"Thai chicken curry"}
    assert find("with=chicken&with=onion") == {"Roast chicken"}
    assert find("tag=French") == {"Onion soup"} and find("max_min=20") == {"Shrimp salad"}
    assert (
        "Shrimp salad" in find("q=prawn")
        and "Shrimp salad" in find("q=shrimp")
        and find("q=curr") == {"Thai chicken curry"}
    )
    assert find("q=%22%29+OR+1") == set() and find("q=%25") is not None
    assert [r["title"] for r in g.get("/api/recipes?sort=quickest")["recipes"]][0] == "Shrimp salad"
    d = g.get("/api/recipes?have=chicken&have=onions")["recipes"]
    assert d[0]["title"] == "Roast chicken" and d[0]["missing"] == []
    assert g.get("/api/suggest?q=coriander+l")["names"][0] == "cilantro"
    assert next(t for t in g.get("/api/tags")["tags"] if t["name"] == "chicken")["count"] == 2


def test_shopping(people, book):
    ana, admin, ben = people["ana"], people["admin"], people["ben"]
    ana("POST", "/api/pantry", {"add": "olive oil, unobtainium"})
    items = {
        i["name"]: i
        for i in ana(
            "POST",
            "/api/lists/preview",
            {
                "recipes": [
                    {"id": book["thai"], "servings": 8},
                    {"id": book["salad"]},
                    {"id": book["soup"]},
                    {"id": book["roast"]},
                ]
            },
        )["items"]
    }
    assert (
        items["cilantro"]["amounts"] == [{"qty": 1.25, "unit": "cup"}]
        and len(items["cilantro"]["sources"]) == 2
    )  # 1/2 x 2 + 1/4
    assert items["chicken thighs"]["amounts"] == [{"qty": 2, "unit": "lb"}] and items["onion"]["amounts"] == [
        {"qty": 5, "unit": ""}
    ]
    assert (
        items["butter"]["amounts"] == [{"qty": 0.375, "unit": "cup"}]
        and items["olive oil"]["in_pantry"]
        and not items["onion"]["in_pantry"]
    )
    lid = ana("POST", "/api/lists", {"name": "Week", "items": [items["cilantro"], items["onion"]]})["id"]
    ana("POST", f"/api/lists/{lid}/items", {"text": "2 yellow onions\npaper towels"})
    lst = admin.get(f"/api/lists/{lid}")  # same household
    by = {i["name"]: i for i in lst["items"]}
    assert (
        by["onion"]["amounts"] == [{"qty": 7, "unit": ""}]
        and by["onion"]["aisle"] == "Produce"
        and by["paper towels"]["aisle"] == "Other"
    )
    assert admin.get(f"/api/lists/{lid}?version={lst['version']}") == {"unchanged": True}
    admin("PATCH", f"/api/lists/{lid}/items/{by['onion']['id']}", {"checked": True})
    assert (
        next(
            i for i in ana.get(f"/api/lists/{lid}?version={lst['version']}")["items"] if i["name"] == "onion"
        )["checked"]
        == 1
    )
    ben.get(f"/api/lists/{lid}", 404)  # another household
    ana("PATCH", f"/api/lists/{lid}", {"private": True})
    admin.get(f"/api/lists/{lid}", 404)
    ana("PATCH", f"/api/lists/{lid}", {"clear_checked": True, "name": "Fri"})
    assert {i["name"] for i in ana.get(f"/api/lists/{lid}")["items"]} == {"cilantro", "paper towels"}
    ana("PATCH", f"/api/lists/{lid}/items/{by['paper towels']['id']}", {"text": "3 lemons"})
    assert "lemon" in {i["name"] for i in ana.get(f"/api/lists/{lid}")["items"]}
    ana("DELETE", f"/api/lists/{lid}")


def test_calendar(people, book):
    ana, admin, ben, guest = (people[k] for k in ("ana", "admin", "ben", "guest"))
    ids = ana(
        "POST",
        "/api/plan",
        {
            "entries": [
                {"recipe_id": book["thai"], "day": DAY(1), "servings": 6},
                {"recipe_id": book["soup"], "day": DAY(2), "meal": "lunch"},
                {"recipe_id": book["thai"], "day": DAY(-3), "made": True},
                {"title": 'Leftovers; "mum\'s"', "day": DAY(3)},
            ]
        },
    )["ids"]
    es = admin.get(f"/api/plan?from={DAY(-7)}&to={DAY(7)}")["entries"]
    assert [e["title"] for e in es] == [
        "Thai chicken curry",
        "Thai chicken curry",
        "Onion soup",
        'Leftovers; "mum\'s"',
    ]
    assert ben.get(f"/api/plan?from={DAY(-7)}&to={DAY(7)}")["entries"] == []
    ben("PATCH", f"/api/plan/{ids[0]}", {"made": True}, 404)
    admin("PATCH", f"/api/plan/{ids[1]}", {"day": DAY(0), "made": True, "note": "Great"})
    r = ana.get(f"/api/recipes/{book['soup']}")
    assert r["made"] == [{"day": DAY(0)}] and ana.get(f"/api/recipes/{book['thai']}")["planned"][0][
        "day"
    ] == DAY(1)
    assert [x["title"] for x in ana.get("/api/recipes?never_made=1&q=roast")["recipes"]] == [
        "Roast chicken"
    ] and not ana.get("/api/recipes?never_made=1&q=onion+soup")["recipes"]
    ana("POST", "/api/plan", {"entries": [{"title": "x", "day": "tomorrow"}]}, 400)
    tok = ana("POST", "/api/plan/feed", {"on": True})["token"]
    ics = guest.raw("GET", f"/calendar/{tok}.ics")
    assert (
        ics.headers["content-type"].startswith("text/calendar")
        and "Dinner: Thai chicken curry" in ics.text
        and "Leftovers\\;" in ics.text
        and all(len(x) <= 75 for x in ics.text.split("\r\n"))
    )
    ana("POST", "/api/plan/feed", {"on": False})
    assert guest.raw("GET", f"/calendar/{tok}.ics").status_code == 404
    ana("DELETE", f"/api/plan/{ids[3]}")


def test_ratings_favorites_collections_copy(people, book):
    ana, ben, guest = people["ana"], people["ben"], people["guest"]
    ben("POST", f"/api/recipes/{book['thai']}/review", {"rating": 4, "comment": "<b>Nice</b>"})
    ana("POST", f"/api/recipes/{book['thai']}/review", {"rating": 5})
    assert guest.get(f"/api/recipes/{book['thai']}")["rating"] == 4.5
    ben("POST", f"/api/recipes/{book['thai']}/favorite", {"on": True})
    assert [r["title"] for r in ben.get("/api/recipes?favorites=1")["recipes"]] == ["Thai chicken curry"]
    cid = ana("POST", "/api/collections", {"name": "Best", "add": [book["thai"], book["soup"]]})["id"]
    assert (
        cid not in [c["id"] for c in guest.get("/api/collections")["collections"]]
        and not guest.get(f"/api/recipes?collection={cid}")["recipes"]
    )
    ana("PATCH", f"/api/collections/{cid}", {"visibility": "public", "remove": [book["soup"]]})
    assert [r["title"] for r in guest.get(f"/api/recipes?collection={cid}")["recipes"]] == [
        "Thai chicken curry"
    ]
    ben("PATCH", f"/api/collections/{cid}", {"name": "Mine"}, 403)
    ana("DELETE", f"/api/collections/{cid}")
    c = ben.get(f"/api/recipes/{ben('POST', '/api/recipes/%d/copy' % book['thai'])['id']}")
    assert c["mine"] and c["visibility"] == "private" and c["title"].endswith("(copy)")
    ben("DELETE", f"/api/recipes/{c['id']}")


def test_pictures(people):
    ana = people["ana"]
    im = Image.new("RGB", (3000, 1000), "red")
    ex = im.getexif()
    ex[274] = 6  # a phone photo taken sideways
    b = io.BytesIO()
    im.save(b, "JPEG", exif=ex)
    iid = ana("POST", "/api/images", files={"file": ("p.jpg", b.getvalue())})["ids"][0]
    got = Image.open(io.BytesIO(ana.raw("GET", f"/img/{iid}/full").content))
    assert got.height == 1600 and got.width < got.height and not got.getexif()
    ana("POST", "/api/images", files={"file": ("p.jpg", b"not a picture")}, status=400)
    people["ben"]("POST", "/api/recipes", {"title": "Thief", "steps": ["x"], "images": [iid]})
    assert people["ben"].raw("GET", f"/img/{iid}/full").status_code == 404


# --- standard names


def test_admin_can_teach_names(people):
    a, ana = people["admin"], people["ana"]
    rid = new(ana, "Kimchi stew", ["2 tbsp gochuzaru", "1 cup zorbleberries"], tags=["Banchan"])
    d = a.get("/api/names")
    assert {"gochuzaru", "zorbleberries"} <= {u["name"] for u in d["learned"]}
    assert next(t for t in d["tags"] if t["name"] == "banchan")["needs_review"] == 1
    a("POST", "/api/names/alias", {"text": "gochuzaru", "food": "red pepper flakes"})
    a("POST", "/api/names/food", {"name": "zorbleberry", "aisle": "Produce", "tag": "berries", "aliases": []})
    r = ana.get(f"/api/recipes/{rid}")
    assert [i["food"] for i in r["ingredients"]] == [
        "red pepper flakes",
        "zorbleberry",
    ] and "berries" in names(r)
    a(
        "POST",
        "/api/names/tag",
        {"id": next(t["id"] for t in d["tags"] if t["name"] == "banchan"), "merge_into": "korean"},
    )
    assert (
        "korean" in names(ana.get(f"/api/recipes/{rid}"))
        and ana("POST", "/api/tags/check", {"text": "Banchan"})["tag"] == "korean"
    )
    ana.get("/api/names", 403)
    a("POST", "/api/names/food", {"name": "cilantro", "aliases": []}, 400)
    ana("DELETE", f"/api/recipes/{rid}")


# --- accounts and safety


def test_accounts(people, server):
    a = people["admin"]
    c = Client(server)
    c("POST", "/api/setup", {"username": "evil", "password": "password1"}, 403)
    c("POST", "/api/register", {"username": "cat", "password": "password1"}, 403)
    a("PUT", "/api/settings", {"open_registration": True})
    c("POST", "/api/register", {"username": "cat", "password": "short"}, 400)
    c("POST", "/api/register", {"username": "cat", "password": "password1"})
    assert c.get("/api/boot")["user"]["admin"] is False
    a("PUT", "/api/settings", {"open_registration": False})
    c("PATCH", "/api/me", {"password": "wrong", "new_password": "password2"}, 400)
    other = Client(server)
    other("POST", "/api/login", {"username": "cat", "password": "password1"})
    c(
        "PATCH",
        "/api/me",
        {"password": "password1", "new_password": "password2", "prefs": {"visibility": "private"}},
    )
    assert other.get("/api/boot")["user"] is None and c.get("/api/boot")["user"]
    rid = new(c, "Cat food", ["1 can tuna"])
    assert c.get(f"/api/recipes/{rid}")["visibility"] == "private"  # the person's own default
    c("GET", "/api/users", status=403)
    uid = next(u["id"] for u in a.get("/api/users")["users"] if u["username"] == "cat")
    a("PATCH", f"/api/users/{uid}", {"active": False})
    assert c.get("/api/boot")["user"] is None
    c("POST", "/api/login", {"username": "cat", "password": "password2"}, 401)
    a("DELETE", f"/api/users/{uid}")
    boss = a.get("/api/boot")["user"]["id"]
    a("PATCH", f"/api/users/{boss}", {"admin": False}, 400)
    r = Client(server).raw("POST", "/api/login", {"username": "boss", "password": "correct horse"})
    assert "HttpOnly" in r.headers["set-cookie"] and "SameSite=lax" in r.headers["set-cookie"]
    for _ in range(8):
        c("POST", "/api/login", {"username": "nobody", "password": "x"}, 401)
    c("POST", "/api/login", {"username": "nobody", "password": "x"}, 429)


def test_requests_from_other_sites_are_refused(people):
    r = people["ana"].s.post(people["ana"].base + "/api/recipes", json={"title": "x", "steps": ["y"]})
    assert r.status_code == 403


def test_nothing_loads_from_elsewhere(server, people):
    r = people["guest"].raw("GET", "/")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    static = Path(__file__).parent.parent / "app" / "static"
    for f in [*static.rglob("*.js"), static / "index.html", static / "app.css"]:
        hits = [
            u
            for u in re.findall(r"https?://[\w.-]+", f.read_text())
            if u not in ("https://api.openai.com", "https://api.anthropic.com", "http://ollama")
        ]
        assert not hits, (f, hits)  # those three are only hints shown in Settings


def test_bad_input(people):
    ana = people["ana"]
    ana("POST", "/api/recipes", {"title": "", "steps": ["x"]}, 400)
    ana("POST", "/api/recipes", {"title": "Empty"}, 400)
    rid = ana(
        "POST",
        "/api/recipes",
        {
            "title": "<script>x</script>",
            "steps": ["x"],
            "source_url": "javascript:alert(1)",
            "servings": "lots",
            "prep_min": -4,
            "tags": [None, "", 5],
        },
    )["id"]
    r = ana.get(f"/api/recipes/{rid}")
    assert r["source_url"] == "" and r["servings"] is None and r["prep_min"] is None
    ana("DELETE", f"/api/recipes/{rid}")
    ana.get("/api/nothing", 404)


def test_export_import_and_backup(people, tmp_path, monkeypatch):
    a, ana = people["admin"], people["ana"]
    rid = new(ana, "Round trip", ["2 eggs"], tags=["breakfast"], notes="Runny")
    data = ana.raw("GET", "/api/export").content
    ana("DELETE", f"/api/recipes/{rid}")
    one = [r for r in json.loads(data) if r["name"] == "Round trip"]
    assert ana.bring("r.json", json.dumps(one))["Round trip"]["state"] == "added"
    r = ana.get(f"/api/recipes/{ana.get('/api/recipes?q=round+trip')['recipes'][0]['id']}")
    assert names(r) == {"breakfast", "eggs"} and r["notes"] == "Runny"
    a("PUT", "/api/settings", {"ai_key": "topsecret"})
    b = a.raw("GET", "/api/backup")
    ana.get("/api/backup", 403)
    a("PUT", "/api/settings", {"ai_key": ""})
    z = zipfile.ZipFile(io.BytesIO(b.content))
    assert "ladle.db" in z.namelist() and b"topsecret" not in z.read("ladle.db")
    f = tmp_path / "b.zip"
    f.write_bytes(b.content)
    for k, p in (
        ("DATA_DIR", tmp_path),
        ("IMAGE_DIR", tmp_path / "images"),
        ("DB_PATH", tmp_path / "ladle.db"),
    ):
        monkeypatch.setattr(config, k, p)
    manage.restore_backup(f)
    with db.session() as con:
        assert con.execute("SELECT COUNT(*) FROM recipes WHERE title='Round trip'").fetchone()[0] == 1


def test_nightly_job(people):
    ana = people["ana"]
    iid = ana("POST", "/api/images", files={"file": ("p.jpg", make.photo(4))})["ids"][0]
    with db.session() as con:
        con.execute("UPDATE images SET created_at=datetime('now','-2 days') WHERE id=?", (iid,))
    (config.BACKUP_DIR / f"ladle-{datetime.now():%Y-%m-%d}.zip").unlink(missing_ok=True)  # one a day
    for n in range(1, 10):
        (config.BACKUP_DIR / f"ladle-2020-01-0{n}.zip").write_bytes(b"old")
    manage.housekeeping()
    assert (
        not (config.IMAGE_DIR / f"{iid}.full.webp").exists()
        and len(list(config.BACKUP_DIR.glob("ladle-*.zip"))) == 7
    )


def test_fast_with_many_recipes(people):
    """A complaint about other apps is slowness past 1,000 recipes."""
    ana = people["ana"]
    from app.recipes import write
    from app.web import Ctx

    class R:
        path_params, query_params, cookies = {}, {}, {}

    foods = [
        "chicken thighs",
        "rice",
        "cilantro",
        "onions",
        "garlic",
        "eggs",
        "milk",
        "flour",
        "butter",
        "tomatoes",
        "beef",
        "lemons",
    ]
    with db.session() as con:
        u = dict(con.execute("SELECT * FROM users WHERE username='ana'").fetchone())
        ctx = Ctx(R, con, u, db.get_settings(con), {}, {})
        ids = [
            write(
                ctx,
                {
                    "title": f"Bulk dish {n}",
                    "ingredients": [f"{k + 1} cups {foods[(n + k) % 12]}" for k in range(8)],
                    "steps": ["Cook."] * 5,
                    "tags": ["quick"],
                },
            )[0]
            for n in range(2000)
        ]
    for q in ("", "?q=bulk+chicken", "?with=chicken&without=milk", "?have=rice&have=eggs"):
        t = time.time()
        assert ana.get("/api/recipes" + q)["total"] > 100
        assert time.time() - t < 1, q
    with db.session() as con:
        con.execute(f"DELETE FROM recipes WHERE id IN ({','.join(map(str, ids))})")
        con.execute(f"DELETE FROM recipe_fts WHERE rowid IN ({','.join(map(str, ids))})")


def test_site_specific_readers_fill_in(people, monkeypatch):
    """recipe-scrapers is optional. This stands in for it, with some fields failing the way real sites do."""

    class Reader:
        def title(self):
            return "Site special"

        def ingredients(self):
            return ["1 lb shrimp", "2 limes"]

        def instructions_list(self):
            return ["Grill.", "Serve."]

        def yields(self):
            return "3 servings"

        def total_time(self):
            raise ValueError("not on this page")

    class Fake:
        @staticmethod
        def scrape_html(html, org_url, supported_only):
            return Reader()

    monkeypatch.setattr(importer, "recipe_scrapers", Fake)
    r = people["ana"](
        "POST", "/api/import", {"html": "<html><body>odd page</body></html>", "url": "https://odd.example/r"}
    )
    assert (r["title"], r["servings"], r["total_min"], len(r["steps"]), r["methods"]) == (
        "Site special",
        3,
        None,
        2,
        ["scrapers"],
    )
