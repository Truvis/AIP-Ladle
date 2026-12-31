"""Sites that refuse: the browser beside Ladle, and the extension for people's own browsers.

browser/serve.py is tested with a real Chromium, against a site on this machine that behaves like the ones that turn
servers away. See browser.py and companion.py.
"""

import base64
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

import make
from app import batch, browser, config, download, importing
from conftest import ROOT, Client

CHROME = next(filter(None, map(shutil.which, ("google-chrome", "chromium", "chromium-browser"))), None)
needs_chrome = pytest.mark.skipif(not CHROME, reason="needs Chromium")

RECIPE = """<html><head><title>Soup</title><script type="application/ld+json">{"@type":"Recipe","name":"Hidden soup",
"image":"/pic.jpg","recipeIngredient":["1 onion","2 cups broth"],"recipeInstructions":["Cook it."]}</script></head>
<body><h1>Hidden soup</h1>Ingredients</body></html>"""
CHECKING = """<html><head><title>Just a moment...</title></head><body>Checking your browser
<script>setTimeout(() => { document.cookie = 'ok=1'; location.reload() }, 700)</script></body></html>"""
BUILT_BY_SCRIPT = """<html><head><title>App</title></head><body><div id="app"></div><script>setTimeout(() => {
document.getElementById('app').innerHTML = '<h1>Script soup</h1><h2>Ingredients</h2><ul><li>2 onions</li><li>1 cup milk</li></ul>' +
'<h2>Method</h2><ol><li>Cook the onions.</li><li>Add the milk.</li></ol>' }, 700)</script></body></html>"""


ASKS = """<html><head><title>Are you a person?</title></head><body style="margin:0"><div id="challenge-form">
<input id="name" style="position:absolute;left:0;top:0;width:200px;height:40px">
<button style="position:absolute;left:0;top:100px;width:200px;height:60px" onclick="if (event.isTrusted &&
document.getElementById('name').value === 'Ana') { document.cookie = 'person=1'; location.reload() }">Yes</button></div>
</body></html>"""


class Guarded(BaseHTTPRequestHandler):
    """A site that only gives its pages to a browser that runs scripts and keeps cookies."""

    seen: list = []

    def log_message(self, *_):
        pass

    def answer(self, status, body, kind="text/html", **headers):
        body = body if isinstance(body, bytes) else body.encode()
        self.send_response(status)
        for name, value in {"Content-Type": kind, "Content-Length": str(len(body)), **headers}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        Guarded.seen.append((self.path, dict(self.headers)))
        known = "ok=1" in (self.headers.get("Cookie") or "")
        if self.path.startswith("/soup"):
            return self.answer(*((200, RECIPE) if known else (403, CHECKING)))
        if self.path == "/pic.jpg":
            return self.answer(*((200, make.photo(4), "image/jpeg") if known else (403, "no")))
        if self.path == "/script":
            return self.answer(200, BUILT_BY_SCRIPT)
        if self.path == "/captcha":
            return self.answer(
                403, "<title>Just a moment...</title><div id='challenge-form'>Are you a person?</div>"
            )
        if self.path.startswith("/person"):  # asks for a person, and keeps to its answer
            return self.answer(
                *((200, RECIPE) if "person=1" in (self.headers.get("Cookie") or "") else (403, ASKS))
            )
        if self.path == "/picky":  # goes by the name of the browser
            is_phone = "iPhone" in self.headers["User-Agent"]
            return self.answer(*((200, RECIPE) if is_phone else (403, "no")))
        if self.path == "/hop":
            return self.answer(302, "", Location=f"http://127.0.0.1:{Guarded.secret}/soup")
        return self.answer(404, "<title>Gone</title>")


@pytest.fixture(scope="module")
def guarded():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Guarded)
    Guarded.secret = server.server_port
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def run_browser(**environment):
    """Start browser/serve.py. Returns (its process, its address)."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    environment = {**os.environ, "PORT": str(port), "CHROME": CHROME, **environment}
    process = subprocess.Popen(
        [sys.executable, str(ROOT / "browser" / "serve.py")], env=environment, stderr=subprocess.DEVNULL
    )
    address = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if requests.get(address + "/health", timeout=30).ok:
                return process, address
        except requests.ConnectionError:
            time.sleep(0.1)
    process.kill()
    raise AssertionError("the browser didn't start")


@pytest.fixture(scope="module")
def helper():
    """The browser, allowed to open this machine's test site."""
    process, address = run_browser(ALLOW_PRIVATE_URLS="1")
    yield address
    process.terminate()
    process.wait(10)


@pytest.fixture
def with_browser(helper, monkeypatch):
    monkeypatch.setattr(config, "BROWSER_URL", helper)


@pytest.fixture
def ana(people):
    """Ana, without recipes before and after."""
    person = people["ana"]

    def clear():
        for recipe in person.get("/api/recipes?mine=1&limit=200")["recipes"]:
            person("DELETE", f"/api/recipes/{recipe['id']}")
        person("DELETE", "/api/import/batch")
        for one in person.get("/api/companion")["companions"]:
            person("DELETE", f"/api/companion/{one['id']}")

    clear()
    yield person
    clear()


# --- the plain way -------------------------------------------------------------------------------


def test_requests_look_like_a_browser(guarded):
    Guarded.seen.clear()
    page, address, _ = download.fetch(guarded + "/picky")  # refused as one browser, so tried as another
    assert b"Hidden soup" in page and address.endswith("/picky")
    first, second = (headers for _, headers in Guarded.seen)
    assert "Chrome/" in first["User-Agent"] and "iPhone" in second["User-Agent"]
    assert "Ladle" not in json.dumps(Guarded.seen) and "python" not in json.dumps(Guarded.seen).lower()
    # What a browser says about itself has to agree, or that alone gives it away
    version = first["User-Agent"].split("Chrome/")[1].split(".")[0]
    assert f'v="{version}"' in first["sec-ch-ua"] and first["Sec-Fetch-Dest"] == "document"
    with pytest.raises(download.ImportProblem):
        download.fetch(guarded + "/pic.jpg", accept="image/*", referer=guarded + "/soup")
    asked = Guarded.seen[-1][1]
    assert asked["Sec-Fetch-Dest"] == "image" and asked["Referer"].endswith("/soup")


def test_the_version_follows_the_browser_next_door(monkeypatch):
    monkeypatch.setattr(download, "BROWSERS", tuple(map(dict, download.BROWSERS)))
    monkeypatch.setattr(download, "CHROME_VERSION", download.CHROME_VERSION)
    for name in ("", None, "Firefox/150.0", "Chrome/x"):
        download.follow_version(name)
    before = dict(download.BROWSERS[0])
    download.follow_version("HeadlessChrome/199.0.7.8")
    now = download.BROWSERS[0]
    assert "Chrome/199.0.0.0" in now["User-Agent"] and now["sec-ch-ua"].count('v="199"') == 2
    assert {name for name in now if now[name] != before[name]} == {"User-Agent", "sec-ch-ua"}


# --- with a browser ------------------------------------------------------------------------------


@needs_chrome
def test_a_site_that_checks_the_browser(ana, guarded, with_browser):
    got = ana("POST", "/api/import", {"url": guarded + "/soup"})
    assert got["title"] == "Hidden soup" and got["source_url"] == guarded + "/soup"
    assert len(got["images"]) == 1  # the picture was refused as well, and came through the browser


@needs_chrome
def test_a_page_built_by_its_scripts(ana, guarded, with_browser):
    got = ana("POST", "/api/import", {"url": guarded + "/script"})
    assert got["title"] == "Script soup" and len(got["ingredients"]) == 2 and len(got["steps"]) == 2


@needs_chrome
def test_what_even_a_browser_cannot_open(ana, guarded, with_browser):
    refused = ana("POST", "/api/import", {"url": guarded + "/captcha"}, status=422)
    assert refused["code"] == "blocked" and "asks for a person" in refused["error"]
    assert ana("POST", "/api/import", {"url": guarded + "/missing"}, status=422)["code"] == "missing"


@needs_chrome
def test_links_in_the_background_use_it_too(ana, guarded, with_browser, monkeypatch):
    monkeypatch.setattr(batch, "SAME_SITE_WAIT", 0)
    links = [guarded + path for path in ("/soup", "/script", "/captcha")]
    ana("POST", "/api/import/batch", {"urls": links})
    states = {item["url"].removeprefix(guarded): item["state"] for item in ana.finished(120)["items"]}
    assert states == {"/soup": "added", "/script": "added", "/captcha": "failed"}


@needs_chrome
def test_the_browser_stays_out_of_the_home_network(guarded):
    """Not even by a redirect, and not for pictures. This one runs with the check that a real site has."""
    process, address = run_browser(ALLOW_PRIVATE_URLS="")
    try:
        host = guarded.removeprefix("http://")
        before = len(Guarded.seen)
        for link in (
            guarded + "/script",
            f"http://localhost:{host.split(':')[1]}/script",
            "http://192.168.1.1/",
            "http://[::1]/",
            "http://169.254.169.254/latest",
        ):
            for what in ("open", "picture"):
                answer = requests.post(f"{address}/{what}", json={"url": link}, timeout=60)
                assert answer.status_code == 422, link
        assert len(Guarded.seen) == before  # nothing was even asked
        for link in ("file:///etc/passwd", "chrome://version", "javascript:1", 5, None):
            assert requests.post(f"{address}/open", json={"url": link}, timeout=60).status_code == 400
    finally:
        process.terminate()
        assert process.wait(15) is not None


@needs_chrome
def test_it_comes_back_after_a_crash(helper):
    subprocess.run(["pkill", "-9", "-f", "user-data-dir=/tmp/browser-"], check=False)
    time.sleep(0.5)
    assert "Chrome/" in requests.get(helper + "/health", timeout=60).json()["browser"]


@needs_chrome
def test_a_person_answers(people, ana, guarded, with_browser):
    """A site that asks for a person: somebody looks at the page in Ladle, and answers it."""
    link = guarded + "/person"
    assert ana("POST", "/api/import", {"url": link}, status=422)["code"] == "blocked"

    def say(what="look", who=ana, status=200, **said):
        return who("POST", "/api/import/visit", {"id": number, "what": what, **said}, status=status)

    number = ana("POST", "/api/import/visit", {"url": link, "width": 600, "height": 500})["id"]
    for _ in range(50):  # it can still be loading
        seen = say()
        if seen["title"]:
            break
        time.sleep(0.1)
    assert seen["title"] == "Are you a person?" and not seen["recipe"] and seen["width"] == 600
    assert base64.b64decode(seen["picture"])[:2] == b"\xff\xd8"  # a JPEG
    # Nobody else can see or touch it
    assert say(who=people["ben"], status=422)["code"] == "closed"
    say("click", x=50, y=20)
    say("text", text="Anax")
    say("key", key="Backspace")
    say("click", x=50, y=130)
    for _ in range(50):
        seen = say()
        if seen["recipe"]:
            break
        time.sleep(0.1)
    page = say("take")
    got = ana("POST", "/api/import", {"url": page["url"], "html": page["html"]})
    assert got["title"] == "Hidden soup" and got["source_url"] == link
    say("end")
    assert say(status=422)["code"] == "closed"
    # The site knows her now, without a person looking. It doesn't know anybody else.
    assert ana("POST", "/api/import", {"url": link})["title"] == "Hidden soup"
    assert people["ben"]("POST", "/api/import", {"url": link}, status=422)["code"] == "blocked"
    # Things that make no sense don't break it, and links to the home network stay shut
    number = ana("POST", "/api/import/visit", {"url": link})["id"]
    for said in ({"what": "key", "key": "F12"}, {"what": "dance"}, {"what": "scroll", "y": 1e9}):
        say(**said)
    say("end")
    monkey = config.ALLOW_PRIVATE_URLS
    config.ALLOW_PRIVATE_URLS = False
    try:
        assert ana("POST", "/api/import/visit", {"url": link}, status=422)["code"] == "private"
    finally:
        config.ALLOW_PRIVATE_URLS = monkey


def test_no_page_to_look_at_without_a_browser(ana, guarded):
    assert ana("POST", "/api/import/visit", {"url": guarded}, status=422)["code"] == "no_browser"


def test_without_a_browser_or_with_one_that_is_down(ana, guarded, monkeypatch):
    refused = ana("POST", "/api/import", {"url": guarded + "/soup"}, status=422)
    assert refused["code"] == "blocked" and browser.health() is None
    monkeypatch.setattr(config, "BROWSER_URL", "http://127.0.0.1:1")
    refused = ana("POST", "/api/import", {"url": guarded + "/soup"}, status=422)
    assert refused["code"] == "blocked" and "browser container" in refused["error"]  # says what would help
    assert browser.health() is None


def test_private_links_never_reach_the_browser(ana, helper, monkeypatch):
    monkeypatch.setattr(config, "ALLOW_PRIVATE_URLS", False)
    monkeypatch.setattr(config, "BROWSER_URL", helper)
    assert ana("POST", "/api/import", {"url": "http://192.168.1.1/"}, status=422)["code"] == "private"
    with pytest.raises(download.ImportProblem) as problem:
        browser.open_page("http://127.0.0.1/")
    assert problem.value.code == "private"


# --- the extension: what the server does ---------------------------------------------------------


@pytest.fixture
def extension(ana):
    """A client that only has the key of an extension, like the extension itself."""
    answer = ana.raw("POST", "/api/companion", {"address": ana.base})
    archive = zipfile.ZipFile(io.BytesIO(answer.content))
    settings = json.loads(archive.read("ladle-extension/settings.js").decode().split("=", 1)[1])
    client = Client(ana.base)
    client.s.headers["Authorization"] = f"Bearer {settings['key']}"
    client.archive, client.settings = archive, settings
    return client


def test_what_is_in_the_extension(extension, ana):
    manifest = json.loads(extension.archive.read("ladle-extension/manifest.json"))
    assert manifest["host_permissions"] == [ana.base + "/*"] and extension.settings["address"] == ana.base
    names = {name.split("/")[1] for name in extension.archive.namelist()}
    assert names == {
        "manifest.json",
        "settings.js",
        "background.js",
        "popup.html",
        "popup.js",
        "popup.css",
        "icon.png",
    }
    for address in ("", "nonsense", "https://a.test/x'\"", "javascript:alert(1)"):
        ana("POST", "/api/companion", {"address": address}, status=400)


def test_the_key_opens_only_what_it_should(extension, ana, people):
    assert extension.get("/api/companion/waiting")["count"] == 0
    for path in ("/api/recipes?mine=1", "/api/boot"):  # as a visitor
        assert extension.get(path).get("user") is None
    for method, path in (
        ("GET", "/api/pantry"),
        ("GET", "/api/export"),
        ("PATCH", "/api/me"),
        ("POST", "/api/companion"),
    ):
        assert extension.raw(method, path).status_code == 401, path
    assert (
        Client(ana.base)
        .raw("GET", "/api/companion/waiting", headers={"Authorization": "Bearer x"})
        .status_code
        == 401
    )
    mine = ana.get("/api/companion")["companions"][0]
    assert mine["last_used"]
    people["ben"]("DELETE", f"/api/companion/{mine['id']}")  # not his
    assert extension.get("/api/companion/waiting")
    ana("DELETE", f"/api/companion/{mine['id']}")
    extension.get("/api/companion/waiting", 401)


def test_pages_from_the_extension(extension, ana, guarded, people):
    ana(
        "POST",
        "/api/import/batch",
        {"urls": [guarded + "/soup", guarded + "/missing"], "visibility": "private"},
    )
    ana.finished()
    waiting = extension.get("/api/companion/waiting")
    assert [item["url"] for item in waiting["items"]] == [
        guarded + "/soup"
    ]  # the missing one needs no browser
    send = lambda **body: extension("POST", "/api/companion/page", body)
    got = send(id=waiting["items"][0]["id"], html=RECIPE, url="https://elsewhere.test/")
    assert got["state"] == "added" and got["pictures"] == [guarded + "/pic.jpg"]
    recipe = ana.get(f"/api/recipes/{got['recipe_id']}")
    assert (
        recipe["source_url"] == guarded + "/soup"
        and recipe["visibility"] == "private"
        and not recipe["images"]
    )
    # The picture, from the person's own browser
    photo = {"recipe_id": got["recipe_id"], "data": base64.b64encode(make.photo(4)).decode()}
    extension("POST", "/api/companion/picture", photo)
    extension("POST", "/api/companion/picture", photo)  # a second one isn't needed
    assert len(ana.get(f"/api/recipes/{got['recipe_id']}")["images"]) == 1
    extension("POST", "/api/companion/picture", {**photo, "data": "§"})
    assert extension.get("/api/companion/waiting")["count"] == 0
    assert ana.get("/api/import/batch")["counts"] == {"added": 1, "failed": 1}
    # The page somebody is looking at
    assert send(html=RECIPE, url=guarded + "/soup")["state"] == "duplicate"
    assert send(html=RECIPE, url="https://other.test/soup")["state"] == "similar"
    assert send(html=RECIPE, url="https://other.test/soup", anyway=True)["state"] == "added"
    assert (
        send(html="<p>nothing</p>", url="https://x.test/")["state"] == "failed"
        and send(html="", url="x")["state"] == "failed"
    )
    theirs = people["ben"]("POST", "/api/recipes", {"title": "Ben's", "steps": ["x"]})["id"]
    extension("POST", "/api/companion/picture", {**photo, "recipe_id": theirs}, status=403)
    people["ben"]("DELETE", f"/api/recipes/{theirs}")


# --- the browser has a window, remembers, and passes on what a hand does ---------------------------

HOLD = """<html><head><title>Hold the button</title></head><body style="margin:0"><div id="challenge-form">
<button id="b" style="position:absolute;left:0;top:0;width:200px;height:60px">Hold</button></div><script>
let since = 0, moves = 0
addEventListener('mousemove', (event) => { if (event.buttons) moves++ })
b.onmousedown = () => { since = Date.now(); moves = 0 }
onmouseup = () => { if (since && Date.now() - since > 600 && moves) { document.cookie = 'person=1; max-age=9999'; location.reload() } }
</script></body></html>"""


def ask(address, path, **said):
    return requests.post(f"{address}/{path}", json={"who": "user-1", **said}, timeout=60).json()


@needs_chrome
@pytest.mark.skipif(not shutil.which("Xvfb"), reason="needs Xvfb")
def test_a_browser_with_a_window_says_who_it_is(guarded, monkeypatch):
    """With a window, Chromium sends everything about itself without any help. Nothing is changed or made up."""
    for window, has_brands in (("on", True), ("off", False)):
        process, address = run_browser(ALLOW_PRIVATE_URLS="1", WINDOW=window)
        try:
            health = requests.get(address + "/health", timeout=30).json()
            assert health["window"] is (window == "on")
            Guarded.seen.clear()
            assert "Script soup" in ask(address, "open", url=guarded + "/script")["html"]
            sent = Guarded.seen[0][1]
            assert "Headless" not in json.dumps(sent) and ("sec-ch-ua" in sent) is has_brands
        finally:
            process.terminate()
            process.wait(15)


@needs_chrome
def test_an_answer_is_remembered_after_a_restart(guarded, tmp_path, monkeypatch):
    """Somebody holds a button as long as the site wants. After a restart the site still knows them, and only them."""
    plain = Guarded.do_GET

    def do_get(self):
        """A site that wants a button to be held."""
        if not self.path.startswith("/hold"):
            return plain(self)
        known = "person=1" in (self.headers.get("Cookie") or "")
        return self.answer(*((200, RECIPE) if known else (403, HOLD)))

    monkeypatch.setattr(Guarded, "do_GET", do_get)
    link = guarded + "/hold"
    process, address = run_browser(ALLOW_PRIVATE_URLS="1", STATE_DIR=str(tmp_path))
    try:
        assert ask(address, "open", url=link)["code"] == "blocked"
        number = ask(address, "visit", url=link, width=500, height=400)["id"]
        for _ in range(50):
            if ask(address, "visit/look", id=number)["title"]:
                break
            time.sleep(0.1)
        ask(address, "visit/do", id=number, what="down", x=40, y=20)
        for step in range(8):
            ask(address, "visit/do", id=number, what="move", x=40 + step, y=21)
            time.sleep(0.1)
        ask(address, "visit/do", id=number, what="up", x=48, y=21)
        for _ in range(50):
            if ask(address, "visit/look", id=number)["recipe"]:
                break
            time.sleep(0.1)
        ask(address, "visit/end", id=number)
        assert "Hidden soup" in ask(address, "open", url=link)["html"]
    finally:
        process.terminate()
        process.wait(15)
    kept = tmp_path / "cookies.json"
    assert "person" in kept.read_text() and oct(kept.stat().st_mode)[-3:] == "600"
    process, address = run_browser(ALLOW_PRIVATE_URLS="1", STATE_DIR=str(tmp_path))
    try:
        assert "Hidden soup" in ask(address, "open", url=link)["html"]
        assert ask(address, "open", url=link, who="user-2")["code"] == "blocked"
        ask(address, "forget")
        assert ask(address, "open", url=link)["code"] == "blocked" and "person" not in kept.read_text()
        assert requests.post(address + "/forget", json={}, timeout=30).status_code == 400
    finally:
        process.terminate()
        process.wait(15)


@needs_chrome
def test_a_site_that_needs_the_browser_isnt_asked_twice(ana, guarded, with_browser):
    importing._needs_browser.clear()
    ana("POST", "/api/import", {"url": guarded + "/soup"})
    Guarded.seen.clear()
    assert ana("POST", "/api/import", {"url": guarded + "/soup?again"})["title"] == "Hidden soup"
    pages = [headers for path, headers in Guarded.seen if path.startswith("/soup")]
    assert pages and not any(
        "Windows" in headers["User-Agent"] or "iPhone" in headers["User-Agent"] for headers in pages
    )
    importing._needs_browser.clear()


@needs_chrome
def test_when_the_browser_stops_the_plain_way_is_tried_again(ana, web, monkeypatch):
    monkeypatch.setattr(config, "BROWSER_URL", "http://127.0.0.1:1")
    monkeypatch.setitem(importing._needs_browser, web.split("//")[1], time.time() + 99)
    assert "Tacos" in ana("POST", "/api/import", {"url": web + "/jsonld"})["title"]


@needs_chrome
def test_sites_forget_somebody(ana, people, guarded, with_browser):
    link = guarded + "/person"
    number = ana("POST", "/api/import/visit", {"url": link})["id"]
    say = lambda what, **said: ana("POST", "/api/import/visit", {"id": number, "what": what, **said})
    for _ in range(50):
        if say("look")["title"]:
            break
        time.sleep(0.1)
    say("click", x=50, y=20), say("text", text="Ana"), say("click", x=50, y=130)
    time.sleep(1)
    say("end")
    assert ana("POST", "/api/import", {"url": link})["title"] == "Hidden soup"
    ana("DELETE", "/api/import/visit")
    assert ana("POST", "/api/import", {"url": link}, status=422)["code"] == "blocked"


def test_a_new_person_never_gets_the_cookies_of_somebody_who_left():
    old, new = ({"id": 5, "created_at": moment} for moment in ("2026-01-01 10:00:00", "2026-02-01 10:00:00"))
    assert importing.who_is(old) != importing.who_is(new) and len(importing.who_is(old)) <= 40
