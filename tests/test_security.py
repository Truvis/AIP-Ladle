"""Attacks: what somebody could try who wants in, wants more than they may, or wants the site to stop working.

The rules for who sees which recipe are in test_combinations.py and test_sharing.py, and links to private addresses in
test_access.py.
"""

import contextlib
import io
import json
import os
import random
import re
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest
import requests
from PIL import Image

from app import auth, db, images, sharing, web
from conftest import ROOT, Client

NONSENSE = [
    None,
    0,
    -1,
    1,
    10**30,
    1.5,
    1e308,
    "",
    "x",
    "<script>alert(1)</script>",
    "' OR 1=1 --",
    "%_\\",
    "\u202e😀",
]
NONSENSE += [
    "a" * 5000,
    [],
    [1],
    [None],
    {},
    {"a": 1},
    True,
    False,
    ["x"] * 600,
    "2026-13-45",
    "../../etc/passwd",
]
NONSENSE += [[[1]], [{"id": 1}], [{"id": "x", "value": -1}]]
# These contact somebody else, sign the tests out, or remove the people that the tests need
LEFT_OUT = (
    "/api/setup",
    "/api/logout",
    "/api/settings/ai-test",
    "/api/settings/mail-test",
    "/api/import/visit",
    "/api/users/{id:int}",
)


@pytest.fixture
def temporary(people):
    """An admin and a member that only exist for one test, so nothing it breaks matters to the others."""
    auth.forget_failures()
    made, boss = {}, people["admin"]
    for name, admin in (("mallory", False), ("trent", True)):
        person = {"username": name, "name": name, "password": "password1", "admin": admin}
        made[name] = boss("POST", "/api/users", person)["id"]
        made[name + "_"] = Client(boss.base)
        made[name + "_"]("POST", "/api/login", {"username": name, "password": "password1"})
    yield made
    auth.forget_failures()
    for name in ("mallory", "trent"):
        boss("DELETE", f"/api/users/{made[name]}")


def test_every_address_asks_who_is_there(people):
    """Whoever isn't signed in gets nowhere that needs it, and a member nowhere that is for admins."""
    some = {"id": "1", "token": "x", "name": "x", "gap": "no_time", "size": "card"}
    for address in web.described:
        path = re.sub(r"\{(\w+)[^}]*\}", lambda found: some.get(found[1], "1"), address["path"])
        if address["need"]:
            assert people["guest"].raw(address["method"], path).status_code == 401, path
        if address["need"] == "admin":
            assert people["ana"].raw(address["method"], path).status_code == 403, path


def test_what_anybody_can_reach_is_on_a_list():
    """A new address without "need" has to be put here on purpose, so that none is left open by mistake."""
    open_to_all = {address["path"] for address in web.described if not address["need"]}
    assert open_to_all == {
        *(
            "/api/boot",
            "/api/setup",
            "/api/register",
            "/api/login",
            "/api/logout",
            "/api/forgot",
            "/api/links/{token}",
        ),
        *(
            "/api/recipes",
            "/api/recipes/{id:int}",
            "/api/tags",
            "/api/suggest",
            "/api/collections",
            "/img/{id}/{size}",
        ),
        *(f"/api/recipes/{{id:int}}/{part}" for part in ("document", "ingredients", "nutrition")),
        *("/api/shared/{token}", "/api/shared/{token}/document", "/api/shared/{token}/ingredients"),
        *("/api/shared-collections/{token}", "/calendar/{token}.ics"),
        *(
            f"/api/shared-collections/{{token}}/recipes/{{id:int}}{part}"
            for part in ("", "/document", "/ingredients")
        ),
    }


@pytest.fixture
def scapegoat(tmp_path):
    """A site of its own in another process, with an admin and a member, because what is sent to it changes anything."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    command = [
        sys.executable,
        "-m",
        "uvicorn",
        "app.main:app",
        "--port",
        str(port),
        "--log-level",
        "critical",
    ]
    site = subprocess.Popen(command, cwd=ROOT, env={**os.environ, "DATA_DIR": str(tmp_path)})
    who = {name: Client(f"http://127.0.0.1:{port}") for name in ("admin", "member")}
    for _ in range(300):
        try:
            who["admin"].get("/health")
            break
        except requests.ConnectionError:
            time.sleep(0.1)
    who["admin"]("POST", "/api/setup", {"username": "admin", "password": "password1"})
    who["admin"]("POST", "/api/users", {"username": "member", "password": "password1"})
    who["member"]("POST", "/api/login", {"username": "member", "password": "password1"})
    who["admin"]("POST", "/api/recipes", {"title": "Soup", "ingredients": ["1 onion"], "steps": ["Cook."]})
    yield who
    site.terminate()
    site.wait(20)


def test_nonsense_never_breaks_anything(scapegoat):
    """Every address with every kind of nonsense: a refusal is fine, an error on the server isn't."""
    chance, names = random.Random(12), set()
    for module in Path(web.__file__).parent.glob("*.py"):
        names |= set(
            re.findall(
                r'(?:data\.get|data\[|ctx\.\w+|query\.\w+)\(?\[?"([a-z_]+)"', module.read_text("utf-8")
            )
        )
    broken = []
    for address in web.described:
        if address["path"] in LEFT_OUT:
            continue
        for who in ("admin", "member"):
            for _ in range(2):
                path = re.sub(
                    r"\{\w+:int\}", lambda _: str(chance.choice([0, 1, 99, 10**9, 10**25])), address["path"]
                )
                path = re.sub(
                    r"\{\w+\}", lambda _: chance.choice(["x", "a" * 300, "%00", "..%2f..%2fladle.db"]), path
                )
                body = {name: chance.choice(NONSENSE) for name in chance.sample(sorted(names), 12)}
                query = "&".join(
                    f"{name}={chance.choice(['', '1', '-1', 'x', '%25_'])}"
                    for name in chance.sample(sorted(names), 4)
                )
                answer = scapegoat[who].raw(address["method"], f"{path}?{query}", body)
                if answer.status_code >= 500:
                    broken.append((address["method"], path, query, body))
    assert not broken, broken[:3]


def test_a_new_password_locks_everybody_out(temporary, people):
    """Somebody who knew the old one can't stay in with a device or a browser extension that was signed in."""
    mine, boss = temporary["mallory_"], people["admin"]

    def get_key():
        answer = mine.raw("POST", "/api/companion", {"address": mine.base})
        with zipfile.ZipFile(io.BytesIO(answer.content)) as archive:
            return json.loads(archive.read("ladle-extension/settings.js").decode().split(" = ")[1])["key"]

    for change in (
        lambda: mine("PATCH", "/api/me", {"password": "password1", "new_password": "password2"}),
        lambda: boss("PATCH", f"/api/users/{temporary['mallory']}", {"password": "password1"}),
        lambda: boss("PATCH", f"/api/users/{temporary['mallory']}", {"sign_out": True}),
    ):
        key, other = get_key(), Client(mine.base)
        other.s.cookies.update(mine.s.cookies)
        outside = Client(mine.base)
        check = lambda: outside.raw(
            "GET", "/api/companion/waiting", headers={"Authorization": f"Bearer {key}"}
        ).status_code
        assert check() == 200
        change()
        assert check() == 401 and other.raw("GET", "/api/pantry").status_code == 401
        with db.session() as con:
            secret = con.execute("SELECT password FROM users WHERE username='mallory'").fetchone()[0]
        now = next(one for one in ("password1", "password2") if auth.check_password(one, secret))
        mine("POST", "/api/login", {"username": "mallory", "password": now})


def test_guessing_the_password_of_a_computer_left_signed_in(temporary):
    mine = temporary["mallory_"]
    for _ in range(15):
        mine("PATCH", "/api/me", {"password": "wrong", "new_password": "password3"}, status=400)
    mine("PATCH", "/api/me", {"password": "password1", "new_password": "password3"}, status=429)


def test_guests_cannot_ask_for_endless_documents(people, monkeypatch):
    auth.forget_failures()
    rid = people["admin"](
        "POST", "/api/recipes", {"title": "Toast", "ingredients": ["bread"], "visibility": "public"}
    )["id"]
    monkeypatch.setattr(sharing, "GUEST_DOCUMENTS", 3)
    path = f"/api/recipes/{rid}/document?format=txt"
    assert [people["guest"].raw("GET", path).status_code for _ in range(4)] == [200, 200, 200, 429]
    assert people["ana"].raw("GET", path).status_code == 200
    people["admin"]("DELETE", f"/api/recipes/{rid}")
    auth.forget_failures()


def test_code_in_a_recipe_stays_text(people):
    """Everywhere a recipe is shown outside the interface, which builds its pages without any HTML in text."""
    bad = '<script>alert(1)</script><img src=x onerror="alert(2)">'
    data = {
        "title": f"Pie {bad}",
        "description": bad,
        "ingredients": [f"1 cup {bad}"],
        "steps": [bad],
        "notes": bad,
    }
    data |= {"source_url": "javascript:alert(3)", "author": bad, "source_name": bad, "servings": 2}
    rid = people["admin"]("POST", "/api/recipes", data)["id"]
    assert people["admin"].get(f"/api/recipes/{rid}")["source_url"] == ""
    page = people["admin"].raw("GET", f"/api/recipes/{rid}/document?format=html")
    text = re.sub(r'<script type="application/(?:ld\+)?json"[^>]*>.*?</script>', "", page.text, flags=re.S)
    assert (
        "<script>alert" not in text
        and "<img src=x" not in text
        and "onerror=" not in re.sub(r"&lt;.*?&gt;", "", text)
    )
    assert "</script><img" not in page.text  # nor by ending the data early
    answer = people["admin"].raw("GET", "/api/boot")
    assert "default-src 'self'" in answer.headers["content-security-policy"]
    assert (
        "camera=()" in answer.headers["permissions-policy"]
        and answer.headers["x-content-type-options"] == "nosniff"
    )
    people["admin"]("DELETE", f"/api/recipes/{rid}")


def test_pictures_that_unpack_to_something_huge(monkeypatch):
    """A JPG of any size is read at a smaller one. Others can't be, so there is a limit to those."""
    out = io.BytesIO()
    Image.new("RGB", (6000, 4000), "red").save(out, "JPEG")
    made = images.save(out.getvalue())
    assert Image.open(images.path(made)).size == (1600, 1067) and Image.open(
        images.path(made, "card")
    ).size == (640, 427)
    images.delete(made)
    monkeypatch.setattr(images, "MOST_UNPACKED", 1_000_000)
    out = io.BytesIO()
    Image.new("RGB", (2000, 1000)).save(out, "PNG")
    with pytest.raises(ValueError):
        images.save(out.getvalue())


def test_a_request_from_another_site_is_refused(people):
    """A page elsewhere can make a browser send a form here with the cookie, but not with our header."""
    answer = people["admin"].s.post(people["admin"].base + "/api/pantry", json={"add": "salt"})
    assert answer.status_code == 403


def _send_raw(base, head, body=b""):
    """Send a request exactly as written, and return the answer's first line. For what no normal program would send."""
    place = base.split("//")[1].split(":")
    with socket.create_connection((place[0], int(place[1])), timeout=10) as line:
        line.sendall(head.encode() + b"\r\n\r\n" + body)
        return line.recv(200).split(b"\r\n")[0].decode()


def test_a_stranger_cannot_make_the_server_read_something_large(people):
    """Who isn't signed in is refused before anything they send is read or written to the disk."""
    base = people["admin"].base
    for path in ("/api/recipes", "/api/images", "/api/import", "/api/import/upload"):
        head = f"POST {path} HTTP/1.1\r\nHost: x\r\nX-Ladle: 1\r\nContent-Type: application/json\r\nContent-Length: 15000000"
        # Only the head is sent. An answer means that the server didn't wait for the rest
        assert _send_raw(base, head).split()[1] in ("401", "404", "405"), path
    head = "POST /api/login HTTP/1.1\r\nHost: x\r\nX-Ladle: 1\r\nContent-Type: application/json\r\nContent-Length: "
    assert " 413 " in _send_raw(base, head + "100000")
    assert (
        requests.post(
            f"{base}/api/login", data=(b"x" * 9000 for _ in range(12)), headers={"X-Ladle": "1"}, timeout=10
        ).status_code
        == 413
    )  # without saying beforehand how much it will be


def test_strangers_are_not_told_the_version(people):
    """Which version runs here is for who uses it. It would tell a stranger which old mistakes to try."""
    base, known = people["admin"].base, people["admin"]("GET", "/api/boot")["version"]
    assert known
    for path in ("/health", "/api/boot", "/sw.js", "/", "/manifest.webmanifest"):
        assert known not in requests.get(base + path, timeout=10).text, path


def test_one_home_counts_as_one_address():
    """Somebody with IPv6 has billions of addresses. Guessing passwords from each of them in turn mustn't help."""
    assert auth.home_of("2001:db8:1:2:aaaa::1") == auth.home_of("2001:db8:1:2:bbbb::9")
    assert auth.home_of("2001:db8:1:2::1") != auth.home_of("2001:db8:1:3::1")
    assert auth.home_of("203.0.113.7") == auth.home_of("::ffff:203.0.113.7") == "203.0.113.7"
    assert auth.home_of("203.0.113.8") != auth.home_of("203.0.113.7")
    assert auth.home_of("fe80::1%eth0") == auth.home_of("fe80::2")
    assert len(auth.home_of("x" * 5000)) < 100


@pytest.mark.parametrize("program", ["app/download.py", "browser/serve.py"])
def test_home_addresses_in_disguise(program):
    """An IPv6 address can carry an IPv4 one. If that leads into a home network, it is refused too, by both programs."""
    source = (ROOT / program).read_text("utf-8")
    start = source.index("TRANSLATED = ")
    code = source[start : source.index("\n\n\n", source.index("def is_public"))]
    found: dict = {}
    exec("import ipaddress\n" + code, found)  # alone, because the browser's program needs what isn't here
    inside = [
        "192.168.1.1",
        "10.0.0.1",
        "127.0.0.1",
        "169.254.169.254",
        "::1",
        "fd00::1",
        "fe80::1%eth0",
        "0.0.0.0",
    ]
    inside += [
        "::ffff:192.168.1.1",
        "64:ff9b::192.168.1.1",
        "64:ff9b::127.0.0.1",
        "2002:c0a8:0101::1",
        "224.0.0.1",
        "ff02::1",
    ]
    for address in inside:
        assert not found["is_public"](address), address
    for address in ("93.184.216.34", "2606:4700::1111", "64:ff9b::93.184.216.34", "::ffff:93.184.216.34"):
        assert found["is_public"](address), address


def test_only_kinds_of_pictures_that_photos_come_as():
    """Pillow also opens files that start other programs, such as EPS. Those are never given to it."""
    page = b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 9 9\n%%EndComments\nshowpage\n%%EOF"
    for read in (images.save, images.open_safely):
        with pytest.raises(Exception):  # noqa: B017 - any refusal is good
            read(page)
    assert images.measure(page) is None
    out = io.BytesIO()
    Image.new("RGB", (9000, 50), "red").save(out, "JPEG")
    assert images.measure(out.getvalue())[:2] == (9000, 50)


def test_a_full_disk_takes_nothing_more(people, monkeypatch):
    """Uploads stop while there is room left for the database and the backup. The rest goes on working."""
    from app import config

    monkeypatch.setattr(config.shutil, "disk_usage", lambda _: type("Disk", (), {"free": 200_000_000}))
    assert not config.has_room()
    out = io.BytesIO()
    Image.new("RGB", (50, 50), "red").save(out, "PNG")
    with pytest.raises(ValueError, match="disk"):
        images.save(out.getvalue())
    monkeypatch.setattr(config.shutil, "disk_usage", lambda _: type("Disk", (), {"free": 2_000_000_000}))
    assert config.has_room(1_000_000_000) and not config.has_room(1_900_000_000)


SLOW = [
    "a ",
    "1 ",
    "½",
    ",",
    "-",
    "( ",
    "and ",
    "min ",
    "http://a",
    "1 cup ",
    "| ",
    "or ",
    "aa, ",
    '"',
    "1/",
    "chicken or ",
]


@pytest.mark.parametrize("piece", SLOW)
def test_text_that_is_made_to_be_slow(piece, people):
    """One page or pasted text of a few thousand odd characters once kept the server busy for minutes."""
    bulk = piece * (60_000 // len(piece))
    data = {"@context": "https://schema.org", "@type": "Recipe", "name": "Soup " + bulk, "recipeYield": bulk}
    data |= {"recipeIngredient": ["1 cup milk", bulk, bulk], "prepTime": bulk, "keywords": bulk}
    data |= {"recipeInstructions": [{"@type": "HowToStep", "text": bulk}], "recipeCategory": bulk}
    page = (
        f'<h1>Soup</h1><script type="application/ld+json">{json.dumps(data)}</script><ul><li>{bulk}</li></ul>'
    )
    line = (piece * 500)[:500]
    recipe = {"title": "Slow soup", "ingredients": [{"text": line}] * 40, "steps": [{"text": line * 8}] * 10}
    member, began = people["ana"], time.monotonic()
    member.raw("POST", "/api/import", {"url": "https://example.com/soup", "html": page})
    member.raw("POST", "/api/import", {"text": f"Soup\n\nIngredients\n1 cup milk\n{bulk}\n\nMethod\n{bulk}"})
    answer = member.raw("POST", "/api/recipes", recipe)
    assert time.monotonic() - began < 15
    if answer.ok:
        member("DELETE", f"/api/recipes/{answer.json()['id']}")


@pytest.mark.parametrize(
    "piece", ["<h2>Ingredients</h2><ul><li>1 cup milk</li></ul>", "<div class='ingredients'>1 ", "<b>Method"]
)
def test_pages_that_are_built_to_be_slow(piece, monkeypatch):
    """A page of a hundred thousand parts once took many minutes to read. Now a page is cut, and has its time."""
    from app import importer, page

    assert page.shorten("<p>a") == "<p>a" and page.shorten(b"<p>a") == b"<p>a"
    html = "<html><body><h1>Soup</h1>" + piece * 100_000
    assert page.shorten(html.encode()).decode() == page.shorten(html) != html
    monkeypatch.setattr(page, "SECONDS", 1)
    began = time.monotonic()
    with contextlib.suppress(importer.ImportProblem):
        importer.read_html(html, "https://example.com/soup")
    assert time.monotonic() - began < 12
