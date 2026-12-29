"""Ladle keeps to itself: pages load nothing from elsewhere, and the server contacts nobody unless a person asks for it."""

import re
import socket

import make
import papers
import pytest
from conftest import ROOT

from app import ai, config, db, download, facts, mail
from app.web import Fail

STATIC = ROOT / "app" / "static"


@pytest.fixture
def contacted(monkeypatch):
    """The machines, other than this one, that anything in this program looked up or connected to."""
    seen = []
    look_up, connect = socket.getaddrinfo, socket.socket.connect

    def spy_look_up(host, *args, **options):
        if host not in ("127.0.0.1", "localhost", "::1", None):
            seen.append(host)
        return look_up(host, *args, **options)

    def spy_connect(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and address[0] not in ("127.0.0.1", "::1"):
            seen.append(address[0])
        return connect(self, address)

    monkeypatch.setattr(socket, "getaddrinfo", spy_look_up)
    monkeypatch.setattr(socket.socket, "connect", spy_connect)
    return seen


def test_pages_name_no_other_address():
    """Fonts, scripts, styles and pictures all come from this server. The only addresses in the code are examples in forms."""
    allowed = {"api.openai.com", "api.anthropic.com", "ollama", "www.w3.org"}
    for file in STATIC.rglob("*"):
        if file.suffix not in (".js", ".css", ".html", ".json"):
            continue
        text = file.read_text("utf-8")
        for host in re.findall(
            r"(?:https?:)?//([\w-]+(?:\.[\w-]+)*)", re.sub(r"(?m)^\s*(?://|\*|/\*).*", "", text)
        ):
            if "." in host or host == "ollama":
                assert host in allowed, f"{host} in {file.name}"
        assert not re.search(r"@import|(?:src|url)\(?=?[\"'(]?(?:https?:)?//", text), file.name


def test_browsers_are_told_to_load_nothing_from_elsewhere(server):
    import requests

    policy = requests.get(server).headers["content-security-policy"]
    assert "default-src 'self'" in policy and "http" not in policy and "*" not in policy


def test_nobody_is_contacted_by_daily_use(people, contacted):
    """Everything except adding a link: saving, reading files, photos, exports, lists, the calendar and the nightly work."""
    ana = people["ana"]
    picture = ana("POST", "/api/images", files={"file": ("a.jpg", make.photo(3))})["ids"]
    sent = {
        "title": "Quiet Stew",
        "ingredients": ["1 lb beef", "2 carrots", "1 cup unheardofium"],
        "steps": ["Simmer."],
    }
    rid = ana(
        "POST", "/api/recipes", {**sent, "images": picture, "source_url": "https://kitchen.example.com/stew"}
    )["id"]
    for path in ("ingredients", "nutrition"):
        ana.get(f"/api/recipes/{rid}/{path}")
    ana("POST", "/api/import/file", files={"file": ("soup.pdf", papers.pdf([papers.OTHERS[0]]))})
    ana("POST", "/api/import/file", files={"file": ("p.html", make.PAGES["/jsonld"].encode())})
    ana("POST", "/api/import", {"text": papers.text(papers.OTHERS[1])})
    for kind in ("pdf", "docx", "html", "json"):
        assert ana.raw("GET", f"/api/export?format={kind}&ids={rid}").status_code < 500
    ana("POST", "/api/lists", {"name": "x", "items": [{"name": "milk"}]})
    ana.get("/api/about")
    ana.get("/api/boot")
    with db.session() as con:
        from app import upkeep

        upkeep.rebuild(con)
    facts.look_up()
    ana("DELETE", f"/api/recipes/{rid}")
    # A saved page names its pictures by their address on the web. Those are the one thing that is fetched, with the recipe.
    outside = {host for host in contacted if not re.search(r"example|x\.test|a\.test", host)}
    assert not outside


def test_offline_refuses_what_is_outside(people, monkeypatch, web):
    monkeypatch.setattr(config, "OFFLINE", True)
    monkeypatch.setattr(config, "ALLOW_PRIVATE_URLS", False)
    ana = people["ana"]
    answer = ana("POST", "/api/import", {"url": "https://example.com/pie"}, status=422)
    assert answer["code"] == "offline" and "works without the internet" in answer["error"]
    assert ana.get("/api/boot")["offline"] is True
    settings = {"ai_provider": "openai", "ai_url": "http://93.184.216.34/v1", "ai_model": "m", "ai_key": "k"}
    with pytest.raises(ai.AIError, match="own network"):
        ai.models(settings)
    with pytest.raises(Fail, match="own network"):
        mail._connect({"smtp_host": "93.184.216.34", "smtp_port": "25", "smtp_security": "none"})
    # What is on the own network goes on working
    assert not download.is_outside("127.0.0.1") and not download.is_outside("192.168.1.20")
    assert download.is_outside("93.184.216.34") and download.is_outside("no-such-machine.invalid")
    # A recipe site at home, when that was allowed
    monkeypatch.setattr(config, "ALLOW_PRIVATE_URLS", True)
    assert ana("POST", "/api/import", {"url": web + "/jsonld"})["title"]


def test_offline_switches_the_browser_next_door_off(monkeypatch):
    import subprocess
    import sys

    code = "from app import config, browser; print(config.OFFLINE, repr(config.BROWSER_URL), browser.available())"
    env = {"OFFLINE": "true", "BROWSER_URL": "http://browser:3000", "PATH": "/usr/bin", "DATA_DIR": "/tmp"}
    said = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True
    ).stdout
    assert said.split() == ["True", "''", "False"]
