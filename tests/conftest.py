"""What the tests share: the site, people who use it, and a small web server that stands in for recipe sites and AI services.

Each run has a data folder of its own, which is made and forgotten here.
"""

import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "tests" / "fixtures")]
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="ladle-test-")
os.environ["ALLOW_PRIVATE_URLS"] = "1"
for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
    os.environ.pop(k, None)

import hundred  # noqa: E402
import make  # noqa: E402
import untested  # noqa: E402

if os.environ.get("LADLE_UNTESTED"):
    untested.start()


def pytest_terminal_summary(terminalreporter):
    """Show what the tests didn't reach, if that was asked for."""
    if os.environ.get("LADLE_UNTESTED"):
        terminalreporter.write_line(untested.report())


AI_RECIPE = {
    "title": "Cacio e Pepe",
    "description": "Roman pasta.",
    "servings": 2,
    "prep_min": None,
    "cook_min": 15,
    "total_min": 15,
    "ingredients": [
        {"section": "", "text": "spaghetti"},
        {"section": "", "text": "pecorino"},
        {"section": "", "text": "2 cups lobster"},
    ],
    "steps": [{"section": "", "text": "Boil the spaghetti."}, {"section": "", "text": "Toss with pecorino."}],
    "tags": ["dinner", "Italian", "made up tag"],
    "notes": "",
}


class Site(BaseHTTPRequestHandler):
    """Stands in for recipe sites and for the three kinds of AI service."""

    seen = []

    def log_message(self, *a):
        """Say nothing about each request."""
        pass

    def out(self, code, body, ctype="text/html; charset=utf-8", **h):
        """Send an answer."""
        body = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        for k, v in {"Content-Type": ctype, "Content-Length": len(body), **h}.items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        """Pages and pictures, and what a few services answer. What is asked for is kept in "seen"."""
        Site.seen.append((self.path, dict(self.headers), None))
        if self.path.split("?")[0] in make.PAGES:
            self.out(200, make.PAGES[self.path.split("?")[0]])
        elif self.path.startswith("/hundred/"):
            self.out(200, hundred.page(int(self.path.split("/")[2].split("?")[0])), "text/html")
        elif self.path == "/copy-of-jsonld":  # the same recipe on another page
            self.out(200, make.PAGES["/jsonld"])
        elif self.path == "/busy":
            self.out(429, "slow down")
        elif self.path.startswith("/photo/"):
            self.out(200, make.sized_photo(self.path[7:].split(".")[0]), "image/jpeg")
        elif self.path == "/same-as/10.jpg":  # the same dish, saved again at another size
            self.out(200, make.sized_photo("10-900x600"), "image/jpeg")
        elif self.path == "/broken.jpg":
            self.out(200, "not a picture", "image/jpeg")
        elif self.path == "/moved":
            self.out(302, "", Location="/jsonld")
        elif self.path == "/points-to":
            self.out(
                200, '<h1>Nice pie</h1><p>We loved it.</p><p><a href="/jsonld">Get the full recipe</a></p>'
            )
        elif self.path == "/round-up":
            links = '<a href="/hot-honey-salmon">Hot honey salmon</a><a href="/dish/pear-pie-1">Pear pie</a>'
            self.out(200, f"<article><h1>Ten dinners</h1><p>For a week.</p>{links}</article>")
        elif self.path == "/unclear":
            links = '<a href="/some-other-dish">The sauce</a><a href="/copy-of-jsonld">The dish itself</a>'
            self.out(200, f"<article><h1>Our favorite</h1><p>So good.</p>{links}</article>")
        elif self.path == "/loop":
            self.out(302, "", Location="/loop")
        elif self.path == "/blocked":
            self.out(403, "no robots")
        elif self.path == "/huge":
            self.out(200, b"x" * 9_000_000)
        elif self.path == "/api/tags":
            self.out(200, json.dumps({"models": [{"name": "gemma3:4b"}]}), "application/json")
        elif self.path == "/v1/models" and self.headers.get("Authorization") == "Bearer good":
            self.out(200, json.dumps({"data": [{"id": "small"}, {"id": "big"}]}), "application/json")
        elif self.path.startswith("/v1/models"):
            self.out(401, json.dumps({"error": {"message": "bad key"}}), "application/json")
        else:
            self.out(404, "missing")

    def do_POST(self):
        """What the three kinds of AI services answer."""
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Site.seen.append((self.path, dict(self.headers), body))
        text = json.dumps(AI_RECIPE)
        if self.path == "/api/chat":
            return self.out(
                200, json.dumps({"message": {"content": "<think>hmm {</think>" + text}}), "application/json"
            )
        if self.path == "/v1/chat/completions":
            if "response_format" in body:  # an older compatible server
                return self.out(
                    400,
                    json.dumps({"error": {"message": "response_format not supported"}}),
                    "application/json",
                )
            return self.out(
                200,
                json.dumps({"choices": [{"message": {"content": "```json\n" + text + "\n```"}}]}),
                "application/json",
            )
        if self.path == "/v1/messages":
            return self.out(
                200, json.dumps({"content": [{"type": "text", "text": text}]}), "application/json"
            )
        self.out(404, "missing")


@pytest.fixture(scope="session")
def web():
    """The address of the stand-in for recipe sites and AI services."""
    s = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}"
    s.shutdown()


@pytest.fixture(scope="session")
def server():
    """The address of the site itself, running in this process, so that tests can also look into it."""
    import time
    import requests
    import uvicorn
    from app.main import app

    cfg = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", proxy_headers=False)
    srv = uvicorn.Server(cfg)
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started:
        time.sleep(0.05)
    url = f"http://127.0.0.1:{srv.servers[0].sockets[0].getsockname()[1]}"
    assert requests.get(url + "/health").json()["ok"]
    yield url
    srv.should_exit = True


class Client:
    """Somebody with a browser: keeps cookies, and fails the test when an answer isn't what was expected."""

    def __init__(self, base):
        """base: the address of the site"""
        import requests

        self.base, self.s = base, requests.Session()

    def raw(self, method, path, body=None, files=None, data=None, headers=None):
        """Send a request and return the whole answer, whatever it is."""
        kw = (
            {"files": files, "data": data}
            if files
            else {"json": body if body is not None else {}} if method != "GET" else {}
        )
        return self.s.request(method, self.base + path, headers={"X-Ladle": "1", **(headers or {})}, **kw)

    def __call__(self, method, path, body=None, status=200, **kw):
        """Send a request that should be answered with this status, and return what it says."""
        r = self.raw(method, path, body, **kw)
        assert r.status_code == status, (method, path, r.status_code, r.text[:400])
        return r.json()

    def get(self, path, status=200):
        """The same for reading something."""
        return self("GET", path, status=status)

    def upload(self, name, content, status=200, **query):
        """Send one file to be imported in the background."""
        r = self.s.post(
            self.base + "/api/import/upload",
            params={"name": name, **query},
            data=content,
            headers={"X-Ladle": "1"},
        )
        assert r.status_code == status, (name, r.status_code, r.text[:400])
        return r.json()

    def bring(self, name, content, **query):
        """Import one file and wait until everything in it is done. Returns the items by title or name."""
        self.upload(name, content, **query)
        return {item["title"] or item["url"]: item for item in self.finished()["items"]}

    def finished(self, seconds=60):
        """Wait until the queue is empty and return it."""
        import time

        end = time.time() + seconds
        while time.time() < end:
            got = self.get("/api/import/batch")
            if not got["busy"]:
                return got
            time.sleep(0.05)
        raise AssertionError(f"still busy: {got}")


@pytest.fixture(scope="session")
def people(server):
    """admin, two members (one in another household) and a visitor who isn't signed in"""
    admin, ana, ben, guest = (Client(server) for _ in range(4))
    assert guest.get("/api/boot")["needs_setup"]
    admin("POST", "/api/setup", {"username": "boss", "name": "Boss", "password": "correct horse"})
    hh = admin("POST", "/api/households", {"name": "Next door"})["id"]
    admin("POST", "/api/users", {"username": "ana", "name": "Ana", "password": "password1"})
    admin(
        "POST", "/api/users", {"username": "ben", "name": "Ben", "password": "password1", "household_id": hh}
    )
    ana("POST", "/api/login", {"username": "ANA", "password": "password1"})
    ben("POST", "/api/login", {"username": "ben", "password": "password1"})
    return {"admin": admin, "ana": ana, "ben": ben, "guest": guest}
