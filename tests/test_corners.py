"""The paths people rarely take: refusals, odd files, services that misbehave, and settings that conflict.

tests/untested.py shows which lines no test reaches. Most tests here exist because of that list.
"""

import io
import json
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests
from PIL import Image

import make
from conftest import ROOT, Client
from app import ai, auth, config, db, download, images, importer, ingredients, main, manage, photos


def png(mode="RGB", size=(400, 300), color=None):
    """A plain picture as PNG bytes."""
    out = io.BytesIO()
    Image.new(mode, size, color).save(out, "PNG")
    return out.getvalue()


# --- importing -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body, code, words",
    [
        ({}, 400, "Paste a link"),
        ({"text": "x" * 60_001}, 400, "too much text"),
        ({"text": "Just a letter to my aunt."}, 422, "No recipe could be made out"),
        ({"html": "<p>Nothing here</p>"}, 422, "no recipe"),
        ({"url": "http://127.0.0.1:99999/x"}, 422, "doesn't look like a web link"),
        ({"url": "http://127.0.0.1:1/x"}, 422, "didn't answer"),
        ({"url": "127.0.0.1:1/pie"}, 422, "didn't answer"),  # typed without https://
        ({"url": "x" * 2001}, 400, "too long"),
        ({"text": "1 egg", "force_ai": True}, 400, "AI isn't set up"),
    ],
)
def test_import_refusals(people, body, code, words):
    assert words in people["ana"]("POST", "/api/import", body, status=code)["error"]


def test_photo_and_file_refusals(people):
    ana = people["ana"]
    for path in ("/api/import/photo", "/api/import/file", "/api/images"):
        ana("POST", path, status=400, files={"other": ("a.txt", b"x")})
        assert ana.raw("POST", path, {}).status_code == 400
    broken = {"file": ("a.jpg", b"not a picture")}
    assert "isn't a picture" in ana("POST", "/api/import/photo", status=400, files=broken)["error"]
    assert "isn't a picture" in ana("POST", "/api/images", status=400, files=broken)["error"]
    tiny = {"file": ("a.png", png(size=(20, 20)))}
    assert "too small" in ana("POST", "/api/images", status=400, files=tiny)["error"]
    blank = {"file": ("a.png", png(color="white"))}
    assert "No recipe" in ana("POST", "/api/import/photo", status=422, files=blank)["error"]
    form = {"files": {"file": ("a.png", png())}, "data": {"force_ai": "1"}}
    assert "AI isn't set up" in ana("POST", "/api/import/photo", status=400, **form)["error"]


def test_without_a_working_tesseract(people, monkeypatch):
    ana, photo = people["ana"], {"file": ("a.png", png())}
    monkeypatch.setattr(photos.shutil, "which", lambda name: None)
    assert "tesseract" in ana("POST", "/api/import/photo", status=400, files=photo)["error"]
    monkeypatch.setattr(photos.shutil, "which", lambda name: "/bin/false")
    assert "couldn't be read" in ana("POST", "/api/import/photo", status=500, files=photo)["error"]

    def too_slow(*args, **kw):
        raise subprocess.TimeoutExpired("tesseract", 120)

    monkeypatch.setattr(photos.subprocess, "run", too_slow)
    assert "took too long" in ana("POST", "/api/import/photo", status=400, files=photo)["error"]


def test_see_through_pictures_get_a_white_background(people):
    for mode, color in (
        ("RGBA", (255, 0, 0, 0)),
        ("LA", (0, 0)),
        ("P", 0),
        ("CMYK", None),
        ("I;16", None),
        ("1", 1),
    ):
        out = io.BytesIO()
        Image.new(mode, (300, 200), color).save(out, "TIFF" if mode == "CMYK" else "PNG")
        image_id = people["ana"]("POST", "/api/images", files={"file": ("a", out.getvalue())})["ids"][0]
        with Image.open(images.path(image_id)) as saved:
            assert saved.size == (300, 200) and saved.mode == "RGB"
            if mode in ("RGBA", "LA"):
                assert min(saved.getpixel((9, 9))) > 250


def test_files_of_recipes(people):
    ana = people["ana"]

    assert "no recipes" in ana.bring("r.json", "[]")["r.json"]["note"]
    assert "no recipes" in ana.bring("r.json", '{"a": [1, null, "x"]}')["r.json"]["note"]
    file = {"file": ("r.html", make.PAGES["/jsonld"].encode())}
    page = ana("POST", "/api/import/file", files=file)  # a saved web page is shown for checking
    assert page["title"].startswith("Chicken Tacos")
    good = {"@type": "Recipe", "name": "Good", "recipeIngredient": ["1 egg"], "comment": {"text": "Nice"}}
    empty = {"@type": "Recipe", "name": "Empty"}
    got = ana.bring("r.json", json.dumps([good, empty]))
    assert got["Good"]["state"] == "added" and "no steps" in got["Good"]["note"]
    assert (
        got["Empty"]["state"] == "added" and "no ingredients and steps" in got["Empty"]["note"]
    )  # nothing is dropped
    # Notes keep their lines when our own file is read back
    first = {"title": "Lined", "steps": ["a"], "notes": "One\n\nTwo"}
    rid = ana("POST", "/api/recipes", first)["id"]
    mine = [r for r in ana.get("/api/export") if r["name"] == "Lined"]
    ana("DELETE", f"/api/recipes/{rid}")
    ana.bring("mine.json", json.dumps(mine))
    for found in ana.get("/api/recipes?mine=1&limit=200")["recipes"]:
        if found["title"] in ("Lined", "Good", "Empty"):
            notes = ana.get(f"/api/recipes/{found['id']}")["notes"]
            assert notes == {"Lined": "One\n\nTwo", "Good": "Nice", "Empty": ""}[found["title"]]
            ana("DELETE", f"/api/recipes/{found['id']}")


def schema(**changes):
    """A page with published data that is unusual in one way."""
    recipe = {"@type": "Recipe", "name": "Flan", "recipeIngredient": ["1 egg", "2 cups milk"], **changes}
    recipe.setdefault("recipeInstructions", ["Mix.", "Bake."])
    return importer.read_html(make.page("x", "", make.ld(recipe)), "https://x.test/flan")


def test_unusual_published_data():
    steps = lambda value: [step["text"] for step in schema(recipeInstructions=value)["steps"]]
    assert steps("<ol><li>Mix.</li><li>2. Bake.</li></ol>") == ["Mix.", "Bake."]
    assert steps("Mix.<br>Bake.") == ["Mix.", "Bake."]
    long = "Whisk the eggs well. " * 6 + "Pour in the milk slowly while whisking. " * 6
    assert len(steps(long)) > 1  # one long paragraph is cut into steps
    assert " ".join(steps(long)) == long.strip()
    nested = [
        {
            "@type": "HowToStep",
            "itemListElement": [{"@type": "HowToDirection", "text": "Mix."}, {"text": "Rest."}],
        }
    ]
    assert steps(nested) == ["Mix. Rest."]
    assert steps([[{"text": "Mix."}], None, 7, "Bake."])[-1] == "Bake."
    assert [row["text"] for row in schema(recipeIngredient="1 egg\n2 cups milk")["ingredients"]] == [
        "1 egg",
        "2 cups milk",
    ]
    assert schema(nutrition=[{"calories": "200"}])["nutrition"] == {"calories": "200"}
    assert schema(nutrition=[])["nutrition"] == {} and schema(nutrition="none")["nutrition"] == {}
    assert schema(prepTime=15, cookTime="1 hr 5 min")["total_min"] == 80
    assert schema(name=["Flan", "Other"])["title"] == "Flan"
    pictures = lambda value: schema(image=value)["images"]
    assert pictures({"url": ["/a.jpg"]}) == ["https://x.test/a.jpg"]
    assert pictures([[], {"url": []}, "http://[broken", "/b.jpg"]) == ["https://x.test/b.jpg"]


def test_microdata_nutrition_and_unreadable_data():
    page = """<div itemscope itemtype="https://schema.org/Recipe"><h1 itemprop="name">Flan</h1>
    <div itemprop="nutrition" itemscope itemtype="https://schema.org/NutritionInformation">
    <span itemprop="calories">200 kcal</span></div><p itemprop="recipeIngredient">1 egg</p>
    <p itemprop="recipeInstructions">Mix.</p></div>"""
    assert importer.read_html(make.page("x", page))["nutrition"] == {"calories": "200 kcal"}
    broken = make.page("Flan", make.LAYOUT, make.ld('{"@type": "Recipe", "name": '))
    assert importer.read_html(broken)["methods"] == ["layout"]


def test_pages_without_any_markup():
    """Recipes typed as plain paragraphs, with bold words for headings."""
    body = """<h1>Flan</h1><p>My aunt's.</p><p><strong>Ingredients:</strong></p><p>2 eggs<br>1 cup milk<br>1/4 cup sugar</p>
    <p><strong>Method:</strong></p><p>1. Mix the eggs and milk well.</p><p>2. Bake for 40 minutes.</p>"""
    got = importer.read_html(make.page("Flan", body))
    assert got["title"] == "Flan" and len(got["ingredients"]) == 3 and len(got["steps"]) == 2, got
    # Only ingredients: they are kept, and the person is told what is missing
    only = importer.read_html(
        make.page("Flan", "<h2>Ingredients</h2><ul><li>2 eggs</li><li>1 cup milk</li></ul>")
    )
    assert len(only["ingredients"]) == 2 and any("method" in warning for warning in only["warnings"])
    # Something between the headings that isn't part of the recipe
    ads = """<h2>Ingredients</h2><ul><li>2 eggs</li><li>1 cup milk</li></ul><h2>Related recipes</h2><ul><li>Pie</li></ul>
    <h2>Method</h2><ol><li>Mix.</li><li>Bake.</li></ol><h2>Comments</h2><ol><li>Great!</li></ol>"""
    got = importer.read_html(make.page("Flan", ads))
    assert [step["text"] for step in got["steps"]] == ["Mix.", "Bake."] and len(got["ingredients"]) == 2


def test_plain_text_layouts():
    text = "Flan\nServes 6\nPrep time: 10 min\n\nIngredients\nFor the custard:\n2 eggs\n1 cup milk\n\nMethod\nMix. Bake.\n\nNotes\nKeeps 3 days."
    got = importer.read_text(text)
    assert got["title"] == "Flan" and got["servings"] == 6 and got["prep_min"] == 10
    assert got["ingredients"][0]["section"] == "For the custard" and "Keeps" in got["notes"]
    bare = importer.read_text(
        "Flan\n2 eggs\n1 cup milk\nWhisk everything together and bake it for 40 minutes at 350°F."
    )
    assert len(bare["ingredients"]) == 2 and len(bare["steps"]) == 1
    timed = importer.read_text(
        "Eggs\n2 eggs\n1 tsp salt\nTo cook:\n20 minutes in the oven, uncovered, is enough for these."
    )
    assert not any("20 minutes" in row["text"] for row in timed["ingredients"])


def test_reader_that_breaks_is_skipped(monkeypatch):
    def broken(*args):
        raise RuntimeError("a bug")

    monkeypatch.setattr(importer, "read_jsonld", broken)
    assert importer.read_html(make.page("Flan", make.LAYOUT, make.ld(make.TACOS)))["methods"] == ["layout"]


def test_scrapers_library(monkeypatch):
    """The recipe-scrapers library isn't always installed, so this stands in for it."""

    class Group:
        """A group of ingredients, as the library returns them."""

        purpose, ingredients = "Sauce", ["1 egg", "2 cups milk"]

    class Page:
        """A page the library can read, though not completely."""

        title = lambda self: "Flan"
        ingredient_groups = lambda self: [Group]
        instructions_list = lambda self: ["Mix.", "Bake."]
        yields = lambda self: "4 servings"
        author = lambda self: "Sam"

    class Library:
        """The library itself."""

        @staticmethod
        def scrape_html(html, org_url, supported_only):
            """Reads one site, and fails for others."""
            if "good" not in html:
                raise RuntimeError("unsupported")
            return Page()

    monkeypatch.setattr(importer, "recipe_scrapers", Library)
    got = importer.read_html("<p>good</p>", "https://x.test/")
    assert got["methods"] == ["scrapers"] and got["author"] == "Sam" and got["servings"] == 4
    assert got["ingredients"][0] == {"section": "Sauce", "text": "1 egg"}
    with pytest.raises(download.ImportProblem):
        importer.read_html("<p>bad</p>", "https://x.test/")


def test_recipe_cards_with_odd_parts():
    """Headings that aren't groups, a picture that loads late, and a card without ingredients."""
    card = make.LAYOUT.replace(
        '<h2 class="wprm-recipe-name">',
        '<h4 class="wprm-recipe-group-name">Ingredients</h4><img data-src="/late.jpg"><h2 class="wprm-recipe-name">',
    )
    got = importer.read_html(make.page("x", card), "https://x.test/")
    assert "https://x.test/late.jpg" in got["images"]
    only_steps = make.ld({"@type": "Recipe", "name": "Flan", "recipeInstructions": ["Mix.", "Bake."]})
    got = importer.read_html(make.page("x", "", only_steps))
    assert any("No ingredients" in warning for warning in got["warnings"])
    text = importer.read_text(
        "Flan\nIngredients\n2 eggs\n1 cup milk\nMethod\nFor the base:\nMix it all.\nTop:\nPour over."
    )
    assert [step["section"] for step in text["steps"]] == ["For the base", "Top"]
    assert (
        importer.read_html(make.page("x", '<img src="data:image/gif;base64,R0"><img>' + make.LAYOUT))[
            "images"
        ]
        == []
    )


def test_page_with_empty_headings():
    body = """<h2>Ingredients</h2><p></p><ul><li></li><li>2 eggs</li><li>1 cup milk</li></ul>
    <h2>Method</h2><p><b></b></p><div><strong><p>Not a heading</p></strong></div><ol><li>Mix.</li></ol>"""
    got = importer.read_html(make.page("Flan", body))
    assert len(got["ingredients"]) == 2 and got["steps"][-1]["text"] == "Mix."


def test_link_helpers():
    assert importer.tidy_url("http://[broken") == "http://[broken"
    assert importer.distinct_images(["http://[broken", "/a-300x200.jpg", "/a.jpg", "/a.jpg"]) == ["/a.jpg"]


# --- downloading ---------------------------------------------------------------------------------


class Odd(BaseHTTPRequestHandler):
    """A server that misbehaves. The path says how."""

    def log_message(self, *args):
        """Quiet."""

    def send(self, code, body, kind="application/json"):
        """One complete answer."""
        body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        """Pages, and lists of AI models."""
        if self.path == "/cut-off":
            self.send_response(200)
            self.send_header("Content-Length", "1000")
            self.end_headers()
            self.wfile.write(b"only this")
        elif self.path == "/error":
            self.send(500, "oops")
        elif self.path == "/gone":
            self.send(410, "")
        elif self.path == "/file.zip":
            self.send(200, "PK", "application/zip")
        elif self.path == "/to-private":
            self.send_response(302)
            self.send_header("Location", "http://10.0.0.1/admin")
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            self.send(200, "not json")

    def do_POST(self):
        """AI answers. The first part of the path chooses what is wrong with them."""
        self.rfile.read(int(self.headers["Content-Length"]))
        kind = self.path.split("/")[1]
        text = {
            "words": "Sorry, I can't.",
            "list": "[1, 2]",
            "empty": '{"title": "x"}',
            "strange": '{"title": 5, "servings": [2], "prep_min": "soon", "tags": 5, "ingredients": ["1 egg", 7, null], "steps": "x"}',
            "number": 5,
        }.get(kind)
        if kind == "error":
            self.send(500, "<h1>broken</h1>", "text/html")
        elif kind == "slow":
            time.sleep(1.5)
            self.send(200, "{}")
        elif text is None:
            self.send(200, '{"unexpected": true}')
        else:
            self.send(200, json.dumps({"message": {"content": text}}))


@pytest.fixture(scope="module")
def odd():
    """The address of the server that misbehaves."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), Odd)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.mark.parametrize(
    "path, code, words",
    [
        ("/cut-off", "unreachable", "dropped"),
        ("/error", "unreachable", "500"),
        ("/gone", "missing", "doesn't exist"),
        ("/file.zip", "no_recipe", "not a web page"),
    ],
)
def test_sites_that_misbehave(people, odd, path, code, words):
    answer = people["ana"]("POST", "/api/import", {"url": odd + path}, status=422)
    assert answer["code"] == code and words in answer["error"]


def test_slow_site_is_given_up(monkeypatch, odd):
    monkeypatch.setattr(download, "MAX_SECONDS", -1)
    with pytest.raises(download.ImportProblem, match="too slow"):
        download.fetch(odd + "/anything")


def test_private_addresses(monkeypatch, odd):
    """With the check on, as in real use. The public test server is this machine under a made-up public name."""
    monkeypatch.setattr(config, "ALLOW_PRIVATE_URLS", False)
    monkeypatch.setattr(requests.utils, "get_environ_proxies", lambda *args, **kw: {})
    for url in (
        "http://127.0.0.1/",
        "http://localhost/",
        "http://10.1.2.3/",
        "http://[::1]/",
        "http://169.254.169.254/",
    ):
        with pytest.raises(download.ImportProblem) as problem:
            download.fetch(url)
        assert problem.value.code == "private", url
    with pytest.raises(download.ImportProblem) as problem:
        download.fetch("http://no-such-name.invalid/")
    assert problem.value.code == "unreachable"
    # The name check passes, but the connection turns out to go somewhere private
    monkeypatch.setattr(download, "check_host", lambda url: None)
    with pytest.raises(download.ImportProblem) as problem:
        download.fetch(odd + "/x")
    assert problem.value.code == "private"


def test_whether_an_error_hides_our_refusal():
    outer = requests.ConnectionError()
    outer.__cause__ = ValueError()
    assert not download._is_private(outer)
    outer.__cause__.__context__ = download._PrivateAddress()
    assert download._is_private(outer)


# --- AI ------------------------------------------------------------------------------------------


@pytest.fixture
def ai_at(people):
    """ai_at(address) switches on AI at that address. Off again afterwards."""
    turn = lambda **values: people["admin"]("PUT", "/api/settings", values)
    yield lambda url, provider="ollama": turn(ai_provider=provider, ai_url=url, ai_model="m", ai_auto=True)
    turn(ai_provider="off", ai_url="", ai_model="")


@pytest.mark.parametrize(
    "kind, words",
    [
        ("words", "couldn't be read as a recipe"),
        ("list", "couldn't be read as a recipe"),
        ("number", "couldn't be read as a recipe"),
        ("empty", "couldn't find a recipe"),
        ("other", "doesn't understand"),
        ("error", "answered with an error (500)"),
    ],
)
def test_ai_that_misbehaves(people, odd, ai_at, kind, words):
    ai_at(f"{odd}/{kind}")
    body = {"text": "Flan\n2 eggs\n1 cup milk", "force_ai": True}
    answer = people["ana"]("POST", "/api/import", body, status=502)
    assert words in answer["error"] and answer["code"] == "ai"
    # Not asked for: what could be read without it is still shown, with the reason
    assert any(words in w for w in people["ana"]("POST", "/api/import", {"text": body["text"]})["warnings"])


def test_ai_errors_from_every_service(people, odd, ai_at):
    for provider in ("openai", "anthropic", "ollama"):
        ai_at(f"{odd}/error", provider)
        answer = people["ana"]("POST", "/api/import", {"text": "egg", "force_ai": True}, status=502)
        assert "(500)" in answer["error"], provider


def test_strange_but_usable_ai_answer(people, odd, ai_at):
    ai_at(f"{odd}/strange")
    got = people["ana"]("POST", "/api/import", {"text": "egg", "force_ai": True})
    assert got["title"] == "5" and got["servings"] is None and got["prep_min"] is None
    assert [row["text"] for row in got["ingredients"]][0] == "1 egg" and got["steps"] == []


def test_ai_that_is_slow_or_gone(people, odd, ai_at, monkeypatch):
    monkeypatch.setitem(ai.TIMEOUT, "ollama", 0.3)
    ai_at(f"{odd}/slow")
    body = {"text": "egg", "force_ai": True}
    assert "too long" in people["ana"]("POST", "/api/import", body, status=502)["error"]
    ai_at("http://127.0.0.1:1")
    assert "Couldn't reach" in people["ana"]("POST", "/api/import", body, status=502)["error"]
    page = make.page("x", make.LAYOUT.split("<ul><li><div")[0])  # ingredients only, so AI would be asked
    got = people["ana"]("POST", "/api/import", {"html": page})
    assert got["ingredients"] and any("Couldn't reach" in warning for warning in got["warnings"])
    photo = {"files": {"file": ("a.png", png())}, "data": {"force_ai": "1"}}
    people["ana"]("POST", "/api/import/photo", status=502, **photo)
    photo["files"] = {"file": ("a.png", b"no")}
    people["ana"]("POST", "/api/import/photo", status=400, **photo)


def test_ai_reads_better_than_the_text_reader(people, web, ai_at):
    ai_at(web)
    got = people["ana"]("POST", "/api/import", {"text": "We ate cacio e pepe with spaghetti and pecorino."})
    assert got["title"] == "Cacio e Pepe" and got["methods"] == ["text", "ai"]
    got = people["ana"]("POST", "/api/import", {"html": "<h1>Rome</h1><p>Spaghetti.</p>", "force_ai": True})
    assert got["title"] == "Cacio e Pepe" and got["methods"] == ["ai"]


def test_ai_connection_check(people, odd):
    check = lambda body: people["admin"]("POST", "/api/settings/ai-test", body, status=body.pop("status"))[
        "error"
    ]
    assert "Choose which AI" in check({"ai_provider": "off", "status": 400})
    assert "isn't an AI service" in check({"ai_provider": "openai", "ai_url": odd, "status": 502})
    assert "Couldn't reach" in check({"ai_provider": "openai", "ai_url": "http://127.0.0.1:1", "status": 502})
    assert "http" in people["admin"]("PUT", "/api/settings", {"ai_url": "ollama:11434"}, status=400)["error"]


# --- amounts -------------------------------------------------------------------------------------


def test_amounts_are_shown_in_handy_units():
    show = lambda qty, unit: [(a["qty"], a["unit"]) for a in ingredients.tidy([{"qty": qty, "unit": unit}])]
    assert show(1500, "g") == [(1.5, "kg")] and show(2000, "ml") == [(2, "l")]
    assert show(32, "oz") == [(2, "lb")]
    assert show(0.125, "cup")[0][1] in ("tbsp", "tsp")
    assert show(0.02, "cup") == [(0.96, "tsp")]
    total: list = []
    assert ingredients.add_amounts(total, None, "") in (None, total) and total == []
    assert ingredients.parse("1,500 g flour")["qty"] == 1500
    assert (
        ingredients.parse("a few leaves")["qty"] is None
        and ingredients.parse("half-ripe mango")["qty"] is None
    )
    assert ingredients.is_heading("## Sauce:") == "Sauce" and ingredients.is_heading("# 2 can") is None


# --- accounts ------------------------------------------------------------------------------------


def test_account_rules(people, server):
    admin = people["admin"]
    refused = lambda **body: admin("POST", "/api/users", body, status=400)["error"]
    assert "spaces" in refused(username="a b", password="password1")
    assert "taken" in refused(username="ANA", password="password1")
    assert "at least 8" in refused(username="eve", password="short")
    assert "at least 8" in refused(username="eve", password=12345678)
    assert "too long" in refused(username="eve", password="x" * 201)
    assert "household" in refused(username="eve", password="password1", household_id=999)
    uid = admin("POST", "/api/users", {"username": "eve", "password": "password1"})["id"]
    eve = Client(server)
    eve("POST", "/api/login", {"username": "eve", "password": "password1"})
    # A new password from an admin signs them out everywhere
    admin("PATCH", f"/api/users/{uid}", {"password": "password2"})
    assert eve.get("/api/boot")["user"] is None
    eve("POST", "/api/login", {"username": "eve", "password": "password1"}, status=401)
    eve("POST", "/api/login", {"username": "eve", "password": "password2"})
    # Signing out ends the session on the server too, not just the cookie
    cookie = eve.s.cookies.get_dict()
    eve("POST", "/api/logout")
    assert eve.get("/api/boot")["user"] is None
    assert requests.get(server + "/api/boot", cookies=cookie).json()["user"] is None
    # An account that is switched off can't be used, even while signed in
    eve("POST", "/api/login", {"username": "eve", "password": "password2"})
    admin("PATCH", f"/api/users/{uid}", {"active": False})
    assert eve.get("/api/boot")["user"] is None
    eve("POST", "/api/login", {"username": "eve", "password": "password2"}, status=401)
    admin("DELETE", f"/api/users/{uid}")
    admin("PATCH", f"/api/users/{uid}", {"admin": True}, status=404)


def test_long_use_keeps_someone_signed_in(people, server):
    ben = Client(server)
    ben("POST", "/api/login", {"username": "ben", "password": "password1"})
    digest = auth._digest(ben.s.cookies.get(auth.COOKIE))
    soon = int(time.time()) + 3 * auth.DAY
    with db.session() as con:
        con.execute("UPDATE sessions SET expires_at=? WHERE token_hash=?", (soon, digest))
    assert ben.get("/api/boot")["user"]
    with db.session() as con:
        ends = con.execute("SELECT expires_at FROM sessions WHERE token_hash=?", (digest,)).fetchone()[0]
        assert ends > soon + 30 * auth.DAY
        con.execute("UPDATE sessions SET expires_at=1 WHERE token_hash=?", (digest,))
    assert ben.get("/api/boot")["user"] is None


def test_old_guesses_are_forgotten(monkeypatch):
    auth.forget_failures()
    auth._count(("1.2.3.4", "any"))
    now = time.time()
    monkeypatch.setattr(auth.time, "time", lambda: now + auth.WINDOW + 5)
    auth._count(("5.6.7.8", "any"))
    assert ("1.2.3.4", "any") not in auth._attempts
    auth.forget_failures()


def test_settings_from_the_environment(people, monkeypatch):
    monkeypatch.setenv("SITE_NAME", "From outside")
    assert people["admin"].get("/api/settings")["locked"] == ["site_name"]
    people["admin"]("PUT", "/api/settings", {"site_name": "Changed"})
    assert people["guest"].get("/api/boot")["site_name"] == "From outside"


# --- recipes and tags ----------------------------------------------------------------------------


def test_editing_pictures_tags_and_visibility(people):
    ana, ben = people["ana"], people["ben"]
    ids = ana("POST", "/api/images", files=[("file", ("a", make.photo(1))), ("file", ("b", make.photo(2)))])[
        "ids"
    ]
    body = {
        "title": "Edit me",
        "ingredients": ["1 lb chicken"],
        "steps": ["x"],
        "images": ids,
        "visibility": "members",
    }
    rid = ana("POST", "/api/recipes", body)["id"]
    # A picture that is taken off is deleted, and leaving out the visibility keeps it
    body = {**body, "images": [ids[1]], "visibility": None}
    ana("PUT", f"/api/recipes/{rid}", body)
    got = ana.get(f"/api/recipes/{rid}")
    assert got["images"] == [ids[1]] and got["visibility"] == "members"
    assert not images.path(ids[0]).exists() and ana.raw("GET", f"/img/{ids[0]}/full").status_code == 404
    assert ana.raw("GET", f"/img/{ids[1]}/huge").status_code == 404
    # Nobody can take a picture from someone else's recipe
    stolen = ben("POST", "/api/recipes", {"title": "Mine", "steps": ["x"], "images": [ids[1]]})["id"]
    assert ben.get(f"/api/recipes/{stolen}")["images"] == [] and ana.get(f"/api/recipes/{rid}")["images"]
    ben("DELETE", f"/api/recipes/{stolen}")
    # Changing several at once
    ana("POST", "/api/recipes/bulk", {"ids": [rid], "tag": "Crock Pot", "visibility": "private"})
    got = ana.get(f"/api/recipes/{rid}")
    assert got["visibility"] == "private" and "slow cooker" in [tag["name"] for tag in got["tags"]]
    assert ana.get("/api/recipes?q=slow+cooker+edit")["total"] == 1
    # Favorites and ratings can be taken back
    ana("POST", f"/api/recipes/{rid}/favorite", {"on": True})
    ana("POST", f"/api/recipes/{rid}/favorite", {"on": False})
    ana("POST", f"/api/recipes/{rid}/review", {"rating": 4, "comment": "ok"})
    ana("POST", f"/api/recipes/{rid}/review", {"rating": 0, "comment": ""})
    got = ana.get(f"/api/recipes/{rid}")
    assert not got["favorite"] and got["reviews"] == [] and got["rating"] is None
    assert (
        ana.get("/api/recipes?mine=1&q=edit")["total"] == 1
        and ben.get("/api/recipes?q=edit+me")["total"] == 0
    )
    ana("DELETE", f"/api/recipes/{rid}")


def test_search_for_words_nobody_taught(people):
    ana = people["ana"]
    rid = ana(
        "POST", "/api/recipes", {"title": "Odd one", "ingredients": ["100% zorble juice", "5 zorbles"]}
    )["id"]
    for text, count in (("zorble", 1), ("100%", 1), ("100_", 0), ("%", 1), ("' OR 1=1 --", 0)):
        assert (
            len(ana.get("/api/recipes?" + requests.compat.urlencode({"with": text}))["recipes"]) == count
        ), text
    ana("DELETE", f"/api/recipes/{rid}")


def test_too_much_of_something(people):
    ana = people["ana"]
    for part, count in (("ingredients", 301), ("steps", 201), ("tags", 61), ("images", 21)):
        body = {"title": "Big", "steps": ["x"], part: ["1 egg"] * count}
        assert "more than" in ana("POST", "/api/recipes", body, status=400)["error"], part
    assert ana.get("/api/recipes?q=big")["total"] == 0  # and nothing was half saved


def test_new_tags_only_from_admins(people):
    people["admin"]("PUT", "/api/settings", {"members_create_tags": False})
    answer = people["ana"](
        "POST", "/api/recipes", {"title": "Tagged", "steps": ["x"], "tags": ["grumblewump"]}
    )
    assert "isn't a standard tag" in answer["notes"][0]
    people["admin"]("PUT", "/api/settings", {"members_create_tags": True})
    people["ana"]("DELETE", f"/api/recipes/{answer['id']}")


def test_steps_in_groups_survive_an_export(people):
    ana = people["ana"]
    steps = [
        {"section": s, "text": t}
        for s, t in (("", "a"), ("Sauce", "b"), ("Sauce", "c"), ("", "d"), ("Top", "e"))
    ]
    rid = ana("POST", "/api/recipes", {"title": "Grouped", "steps": steps})["id"]
    mine = [r for r in ana.get("/api/export") if r["name"] == "Grouped"]
    assert len(mine[0]["recipeInstructions"]) == 4
    assert importer.from_schema(mine[0], "")["steps"] == steps
    ana("DELETE", f"/api/recipes/{rid}")


def test_names_made_of_signs(people):
    """ "!!!" has no letters, so it can't be told apart from "???". It is refused everywhere."""
    admin, ana = people["admin"], people["ana"]
    for _ in range(2):
        rid = ana("POST", "/api/recipes", {"title": "Signs", "steps": ["x"], "tags": ["!!!", "???", "🌮"]})[
            "id"
        ]
        assert ana.get(f"/api/recipes/{rid}")["tags"] == []
        ana("DELETE", f"/api/recipes/{rid}")
    admin("POST", "/api/names/food", {"name": "!!!"}, status=400)
    for name in ("Chickens", "chicken"):  # one food must not end up under two names
        assert "already" in admin("POST", "/api/names/food", {"name": name}, status=400)["error"]
        assert "already" in admin("POST", "/api/names/tag", {"name": name}, status=400)["error"]
    admin("POST", "/api/names/tag", {"name": "!!!"}, status=400)
    admin("POST", "/api/names/alias", {"text": "!!!", "food": "rice"}, status=400)


def test_suggestions(people):
    names = lambda q, kind: people["ana"].get(f"/api/suggest?for={kind}&q={q}")["names"]
    assert names("", "tag") == []
    assert names("cor", "tag") != [] and names("cilantro", "tag")[0] == "cilantro"
    assert names("coriander", "ingredient")[0] == "cilantro"
    assert "chicken thighs" in names("thighs", "food")
    assert "green onion" in names("scallion", "food")
    assert "chicken" in names("chiken", "ingredient")  # a typing mistake


def test_changing_the_dictionary(people):
    admin = people["admin"]
    food = lambda **body: admin("POST", "/api/names/food", body, status=body.pop("status", 200))
    fid = food(name="Blorp", aisle="Produce", tag="Blorp Family", aliases=["blorpies", "red blorp"])["id"]
    rid = admin("POST", "/api/recipes", {"title": "B", "ingredients": ["2 cups red blorp"]})["id"]
    seen = lambda: (lambda r: (r["ingredients"][0]["food"], [t["name"] for t in r["tags"]]))(
        admin.get(f"/api/recipes/{rid}")
    )
    assert seen() == ("blorp", ["blorp family"])
    assert "already in the list" in food(name="blorp", status=400)["error"]
    assert "already means" in food(id=fid, name="blorp", aliases=["coriander leaves"], status=400)["error"]
    food(
        id=fid, name="glorp", aisle="Baking", tag="", aliases=["red blorp"]
    )  # a new name; the old one still works
    assert seen() == ("glorp", ["glorp"]) and admin.get("/api/suggest?for=food&q=blorp")["names"] == ["glorp"]
    admin("DELETE", f"/api/names/food/{fid}")
    assert seen() == ("red blorp", ["red blorp"])  # without the dictionary's help, it goes by what is written
    learned = admin.get("/api/names")["learned"][0]
    assert learned["name"] == "red blorp" and learned["needs_review"]
    admin("DELETE", f"/api/names/food/{learned['id']}")  # an admin says that isn't a food, so it stays away
    assert seen() == (None, [])
    assert "already removed" in food(id=fid, name="x", status=404)["error"]

    tag = lambda **body: admin("POST", "/api/names/tag", body, status=body.pop("status", 200))
    tid = tag(name="Zibble", kind="occasion")["id"]
    assert "already exists" in tag(name="zibble", status=400)["error"]
    tag(id=tid, name="Zabble", kind="nonsense")
    assert admin("POST", "/api/tags/check", {"text": "zibble"})["tag"] == "zabble"
    assert "different tag" in tag(id=tid, merge_into="zabble", status=400)["error"]
    assert "different tag" in tag(id=tid, merge_into="no such tag", status=400)["error"]
    admin("DELETE", f"/api/names/tag/{tid}")
    assert "already removed" in tag(id=tid, name="x", status=404)["error"]
    assert admin("POST", "/api/names/alias", {"text": "x", "food": "no such food"}, status=400)
    admin("DELETE", f"/api/recipes/{rid}")


# --- planning and shopping -----------------------------------------------------------------------


def test_calendar_corners(people):
    ana, today = people["ana"], time.strftime("%Y-%m-%d")
    add = lambda entry, status=200: ana("POST", "/api/plan", {"entries": [entry]}, status=status)
    assert "couldn't be read" in add("x", 400)["error"]
    assert "Choose a recipe" in add({"day": today}, 400)["error"]
    assert "Choose a date" in add({"day": "someday", "title": "x"}, 400)["error"]
    assert "Nothing was chosen" in ana("POST", "/api/plan", {"entries": []}, status=400)["error"]
    pid = add(
        {"day": today, "title": "Dinner, at Mia's; with\nfriends " + "ünïcödé " * 12, "meal": "brunch"}
    )["ids"][0]
    ana("PATCH", f"/api/plan/{pid}", {"meal": "lunch", "note": "Bring\nwine", "servings": 3})
    entry = next(e for e in ana.get(f"/api/plan?from={today}&to={today}")["entries"] if e["id"] == pid)
    assert (entry["meal"], entry["note"], entry["servings"]) == ("lunch", "Bring\nwine", 3)
    token = ana("POST", "/api/plan/feed", {"on": True})["token"]
    feed = ana.raw("GET", f"/calendar/{token}.ics").content.decode()
    assert all(len(line.encode()) <= 75 for line in feed.split("\r\n"))  # what the format allows
    whole = feed.replace("\r\n ", "")
    assert "SUMMARY:Lunch: Dinner\\, at Mia's\\; with\\nfriends" in whole and "ünïcödé" in whole
    assert "DESCRIPTION:Bring\\nwine" in whole
    ana("POST", "/api/plan/feed", {"on": False})
    ana("DELETE", f"/api/plan/{pid}")
    ana("PATCH", f"/api/plan/{pid}", {"made": True}, status=404)


def test_shopping_corners(people):
    ana, ben = people["ana"], people["ben"]
    rid = ana(
        "POST", "/api/recipes", {"title": "Rice", "ingredients": ["1 cup rice", "2 cups water", "salt"]}
    )["id"]
    items = ana("POST", "/api/lists/preview", {"recipes": ["x", {"id": rid, "scale": 2}]})["items"]
    assert "water" not in [item["name"] for item in items]  # nobody buys that
    lid = ana("POST", "/api/lists", {"items": [{"name": ""}, "x", {"name": "Tea"}, *items]})["id"]
    shop = ana.get(f"/api/lists/{lid}")
    assert shop["name"] == "Shopping list" and len(shop["items"]) == 3
    tea = next(item for item in shop["items"] if item["name"] == "Tea")
    ana("PATCH", f"/api/lists/{lid}/items/{tea['id']}", {"checked": True})
    ana("PATCH", f"/api/lists/{lid}", {"uncheck_all": True})
    assert not any(item["checked"] for item in ana.get(f"/api/lists/{lid}")["items"])
    before = ana.get(f"/api/lists/{lid}")["version"]
    ana("PATCH", f"/api/lists/{lid}/items/{tea['id']}", {"text": "- "})  # nothing in it, so nothing changes
    assert "Tea" in [item["name"] for item in ana.get(f"/api/lists/{lid}")["items"]]
    ana("DELETE", f"/api/lists/{lid}/items/{tea['id']}")
    assert ana.get(f"/api/lists/{lid}?version={before}")["items"]
    ana("PATCH", f"/api/lists/{lid}/items/{tea['id']}", {"checked": True}, status=404)
    ben.get(f"/api/lists/{lid}", status=404)  # another household
    ana("DELETE", f"/api/lists/{lid}")
    ana.get(f"/api/lists/{lid}", status=404)
    ana("DELETE", f"/api/recipes/{rid}")


def test_collections_on_a_closed_site(people):
    ana, guest = people["ana"], people["guest"]
    picture = ana("POST", "/api/images", files={"file": ("a", make.photo(3))})["ids"]
    rid = ana("POST", "/api/recipes", {"title": "C", "steps": ["x"], "images": picture})["id"]
    cid = ana("POST", "/api/collections", {"name": "Show", "visibility": "public", "add": [rid]})["id"]
    shown = lambda who: next((c for c in who.get("/api/collections")["collections"] if c["id"] == cid), None)
    assert shown(guest)["images"] == picture and shown(guest)["count"] == 1
    ana(
        "PUT",
        f"/api/recipes/{rid}",
        {"title": "C", "steps": ["x"], "images": picture, "visibility": "private"},
    )
    assert shown(guest)["images"] == [] and shown(guest)["count"] == 0 and shown(ana)["count"] == 1
    people["admin"]("PUT", "/api/settings", {"public_browsing": False})
    guest.get("/api/collections", status=401)
    assert guest.get("/api/recipes")["total"] == 0
    people["admin"]("PUT", "/api/settings", {"public_browsing": True})
    ana("DELETE", f"/api/collections/{cid}")
    ana("DELETE", f"/api/recipes/{rid}")


# --- the server itself ---------------------------------------------------------------------------


def test_requests_that_make_no_sense(server, people):
    ana = people["ana"]
    post = lambda data, **headers: ana.s.post(
        server + "/api/lists",
        data=data,
        headers={"X-Ladle": "1", "Content-Type": "application/json", **headers},
    )
    assert post(b"").status_code == 200  # nothing at all means "with the usual values"
    for body in (b"{", b"[1]", b"\xff", b'"x"', b"[" * 100_000):
        assert post(body).status_code == 400, body[:9]
    assert post(b'{"name": "' + b"x" * config.MAX_UPLOAD + b'"}').status_code == 413
    for mine in ana.get("/api/lists")["lists"]:
        if mine["name"] == "Shopping list" and not mine["total"]:
            ana("DELETE", f"/api/lists/{mine['id']}")

    host, port = server.removeprefix("http://").split(":")
    cookie = f"Cookie: {auth.COOKIE}={ana.s.cookies.get(auth.COOKIE)}\r\n"

    def raw(headers):
        with socket.create_connection((host, int(port)), 5) as sock:
            start = f"POST /api/images HTTP/1.1\r\nHost: x\r\nX-Ladle: 1\r\n{cookie}Connection: close\r\n"
            sock.sendall((start + headers + "\r\n0\r\n\r\n").encode())
            return int(sock.recv(200).split()[1])

    form = "Content-Type: multipart/form-data; boundary=x\r\n"
    assert raw(form + "Transfer-Encoding: chunked\r\n") == 411  # a form has to say how long it is
    assert raw(form + "Content-Length: 99999999999\r\n") == 413
    assert raw(form + "Content-Length: x\r\n") in (400, 411)


def test_behind_a_proxy(people, server, monkeypatch):
    """The address used for limiting guesses comes from the proxy, if the site trusts one."""
    auth.forget_failures()
    body, headers = {"username": "nobody", "password": "wrong"}, {"X-Forwarded-For": "9.9.9.9, 8.8.8.8"}
    people["guest"]("POST", "/api/login", body, status=401, headers=headers)
    assert {address for address, *_ in auth._attempts} == {"127.0.0.1"}  # not trusted unless it is set up
    auth.forget_failures()
    monkeypatch.setattr(config, "TRUST_PROXY", True)
    headers["X-Forwarded-Proto"] = "https"
    people["guest"]("POST", "/api/login", body, status=401, headers=headers)
    assert {address for address, *_ in auth._attempts} == {"8.8.8.8"}
    good = {"username": "ben", "password": "password1"}
    answer = Client(server).raw("POST", "/api/login", good, headers=headers)
    assert (
        "secure" in answer.headers["Set-Cookie"].lower()
        and "httponly" in answer.headers["Set-Cookie"].lower()
    )
    auth.forget_failures()


def test_failures_inside_the_server(people, monkeypatch):
    def fail_with(error):
        def fail(*args, **kw):
            raise error

        return fail

    for error, status, words in (
        (sqlite3.OperationalError("database is locked"), 503, "busy"),
        (sqlite3.OperationalError("disk I/O error"), 503, "database"),
        (RuntimeError("secret detail"), 500, "Something went wrong"),
    ):
        monkeypatch.setattr(db, "get_settings", fail_with(error))
        answer = people["ana"].get("/api/lists", status=status)
        assert words in answer["error"] and "secret" not in answer["error"]
    monkeypatch.undo()
    people["ana"].get("/api/lists")


def test_app_files(server, people):
    """What a phone needs to install the site, and every file the offline copy lists."""
    manifest = requests.get(server + "/manifest.webmanifest").json()
    assert manifest["name"] == people["guest"].get("/api/boot")["site_name"]
    for icon in manifest["icons"]:
        with Image.open(io.BytesIO(requests.get(server + icon["src"]).content)) as picture:
            assert f"{picture.width}x{picture.height}" == icon["sizes"]
    worker = requests.get(server + "/sw.js")
    assert "javascript" in worker.headers["Content-Type"] and "__" not in worker.text
    files = json.loads(re.search(r"const FILES = (\[.*?\])", worker.text).group(1))
    start = f"/static/{main.STAMP}/"
    assert start + "js/app.js" in files and start + "app.css" in files and start + "sw.js" not in files
    for file in files:
        answer = requests.get(server + file)
        assert answer.status_code == 200, file
        assert ("immutable" in answer.headers["Cache-Control"]) == (
            file != "/"
        ), file  # the page itself is always new
    # Every module that a module asks for exists, and is in that list
    static = ROOT / "app" / "static"
    for module in (static / "js").rglob("*.js"):
        for wanted in re.findall(r"from '(\.[^']+)'", module.read_text("utf-8")):
            target = (module.parent / wanted).resolve()
            assert target.exists() and start + target.relative_to(static).as_posix() in files


def test_files_of_the_interface_can_be_kept(server):
    """Their address has a code for what is in them, so a browser asks once and gets the new ones after an update."""
    page = requests.get(server + "/").text
    addresses = re.findall(r'(?:src|href)="(/static/[^"]+)"', page)
    assert len(addresses) > 40 and all(address.startswith(f"/static/{main.STAMP}/") for address in addresses)
    # A tab that was opened before an update still gets its files, but those aren't kept under the old address
    for address in ("/static/js/app.js", "/static/0123456789ab/js/app.js"):
        answer = requests.get(server + address)
        assert answer.status_code == 200 and answer.headers["Cache-Control"] == "no-cache"
    for address in (
        f"/static/{main.STAMP}/nothing.js",
        f"/static/{main.STAMP}/../main.py",
        f"/static/{main.STAMP}/%2e%2e/main.py",
    ):
        answer = requests.get(server + address)
        assert "immutable" not in answer.headers.get("Cache-Control", "") and "Starlette" not in answer.text


def test_upkeep_goes_on_after_a_failure(monkeypatch):
    runs, stop = [], threading.Event()

    def once():
        runs.append(1)
        if len(runs) == 2:
            stop.set()
        raise RuntimeError("disk full")

    monkeypatch.setattr(main, "HOUR", 0.01)
    monkeypatch.setattr(manage, "housekeeping", once)
    main._upkeep(stop)
    assert len(runs) == 2


def test_restore_from_the_command_line(tmp_path):
    """The command in the README, run the way a person would, in a data folder of its own."""

    def run(*args):
        env = {"DATA_DIR": str(tmp_path), "PATH": "/usr/bin:/bin"}
        return subprocess.run([sys.executable, *args], cwd=ROOT, env=env, capture_output=True, text=True)

    prepare = (
        "from pathlib import Path; from app import config, db, manage; db.init(); c = db.connect();"
        "c.execute(\"INSERT INTO users(username, display_name, password, household_id) VALUES('a','A','x',1)\"); c.commit();"
        "(config.IMAGE_DIR / 'abc.full.webp').write_bytes(b'x'); manage.make_backup(Path(r'%s'));"
        "c.execute('DELETE FROM users'); c.commit(); (config.IMAGE_DIR / 'abc.full.webp').unlink()"
        % (tmp_path / "b.zip")
    )
    done = run("-c", prepare)
    assert done.returncode == 0, done.stderr
    assert run("-m", "app.restore").returncode != 0
    (tmp_path / "wrong.zip").write_bytes(b"PK\x05\x06" + bytes(18))
    assert "isn't a Ladle backup" in run("-m", "app.restore", str(tmp_path / "wrong.zip")).stderr
    done = run("-m", "app.restore", str(tmp_path / "b.zip"))
    assert "Restored" in done.stdout, done.stderr
    con = sqlite3.connect(tmp_path / "ladle.db")
    assert con.execute("SELECT username FROM users").fetchall() == [("a",)]
    assert (tmp_path / "images" / "abc.full.webp").read_bytes() == b"x"
