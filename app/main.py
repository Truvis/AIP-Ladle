"""Starts the app: puts the API, the interface files and the hourly upkeep together.

Run with:  uvicorn app.main:app
"""

import hashlib
import json
import logging
import re
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

# These modules add their addresses to web.routes when they are imported.
from . import (  # noqa: F401  (importing them adds their addresses)
    VERSION,
    about,
    accounts,
    backups,
    batch,
    care,
    collecting,
    companion,
    databases,
    db,
    duplicates,
    facts,
    gaps,
    households,
    importing,
    kitchen,
    manage,
    recipes,
    sharing,
    substitutes,
    tools,
    web,
    workers,
)

STATIC = Path(__file__).parent / "static"
log = logging.getLogger("ladle")

# --- headers -------------------------------------------------------------------------------------

# Tells the browser to load nothing from any other address. So even if some code tried to, it couldn't.
CONTENT_POLICY = (
    "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; object-src 'none'; "
    "base-uri 'none'; frame-ancestors 'self'; form-action 'self'"
)
EXTRA_HEADERS = [
    (b"content-security-policy", CONTENT_POLICY.encode()),
    (b"x-content-type-options", b"nosniff"),  # an uploaded file is never run as a script
    (b"referrer-policy", b"same-origin"),  # other sites don't see which recipe a link was on
    # Nothing here needs these, so no script that got in somehow could use them either
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=(), usb=()"),
]


class Headers:
    """Adds the headers above to every answer."""

    def __init__(self, app):
        """app: what handles the request once this is done with it"""
        self.app = app

    async def __call__(self, scope, receive, send):
        """Called by the server for each request."""

        async def send_with_headers(message):
            """Sends the answer on, with the headers added to its start."""
            if message["type"] == "http.response.start":
                message["headers"] += EXTRA_HEADERS
                if not any(name == b"cache-control" for name, _ in message["headers"]):
                    # "Ask each time whether it changed", so an update of the app shows up straight away.
                    message["headers"].append((b"cache-control", b"no-cache"))
            await send(message)

        await self.app(scope, receive, send_with_headers if scope["type"] == "http" else send)


# --- upkeep --------------------------------------------------------------------------------------

HOUR = 3600  # seconds


def _upkeep(stop):
    """Runs beside the app and does the housekeeping every hour until it stops."""
    while not stop.wait(HOUR):
        try:
            manage.housekeeping()
        except Exception:
            log.exception("The hourly upkeep failed")  # and try again in an hour


@asynccontextmanager
async def lifespan(app):
    """Before the first request, and after the last."""
    db.init()
    sys.setswitchinterval(workers.TURN)
    log.info("Reads %s pages and %s files at a time in the background", workers.pages(), workers.files())
    stop = threading.Event()
    threading.Thread(target=_upkeep, args=(stop,), daemon=True).start()
    batch.start(stop)
    tools.start(stop)
    facts.start(stop)
    yield
    stop.set()


# --- addresses that aren't part of the API -------------------------------------------------------


async def health(request):
    """For Docker, to see whether the app is running."""
    return JSONResponse({"ok": True})


def _interface_files():
    """Every file the interface is made of, as paths below static/, except for the page itself and the service worker."""
    kinds = {".js", ".css", ".woff", ".png", ".svg"}
    found = sorted(file for file in STATIC.rglob("*") if file.suffix in kinds and file.name != "sw.js")
    return [file.relative_to(STATIC).as_posix() for file in found]


def _stamp():
    """A short code for what is in all those files together. It changes as soon as one of them does."""
    total = hashlib.sha256()
    for name in _interface_files():
        total.update(name.encode() + (STATIC / name).read_bytes())
    return total.hexdigest()[:12]


# The files have this code in their address: /static/3f9a.../js/app.js. So a browser can keep them for good and never has to
# ask again, and still gets the new ones straight after an update, because those have another address.
STAMP = _stamp()


def _index():
    """index.html with the addresses of this version, and a hint to get all scripts at once.

    Without the hint a browser only finds out about a script when it has read the one that needs it, one round after another.
    """
    hints = "".join(
        f'    <link rel="modulepreload" href="/static/{name}" />\n'
        for name in _interface_files()
        if name.startswith("js/")
        and name != "js/theme.js"  # that one is needed before anything is drawn, and isn't a module
    )
    text = (STATIC / "index.html").read_text("utf-8").replace("  </head>", hints + "  </head>")
    return text.replace('"/static/', f'"/static/{STAMP}/')


INDEX = _index()


async def page(request):
    """The one HTML file, whatever the address. The interface then draws the right page (js/router.js)."""
    return HTMLResponse(INDEX)


class InterfaceFiles(StaticFiles):
    """Serves static/, with or without the code above in the address."""

    async def get_response(self, path, scope):
        """A file. Only the address with the right code may be kept: a page from before an update can still ask for old ones."""
        stamp, _, rest = path.partition("/")
        answer = await super().get_response(rest if re.fullmatch("[0-9a-f]{12}", stamp) else path, scope)
        if stamp == STAMP and answer.status_code in (200, 304):
            answer.headers["cache-control"] = "public, max-age=31536000, immutable"
        return answer


async def service_worker(request):
    """sw.js with the version and file list filled in. A new version makes browsers replace their copy.

    It has to be served from the top of the site: a service worker only looks after addresses below its own.
    """
    text = (STATIC / "sw.js").read_text("utf-8")
    files = ["/", *(f"/static/{STAMP}/{name}" for name in _interface_files())]
    text = text.replace("__VERSION__", STAMP).replace("__FILES__", json.dumps(files))
    return Response(text, media_type="text/javascript")


def manifest(request):
    """What a phone needs to install the site as an app, and to offer it in its Share menu."""
    with db.session() as con:
        name = db.get_settings(con)["site_name"]
    icons = [("192", 192, "any"), ("512", 512, "any"), ("maskable", 512, "maskable")]
    data = {
        "name": name,
        "short_name": name,
        "start_url": "/",
        "display": "standalone",
        "background_color": "#ffffff",
        "theme_color": "#ffffff",
        "share_target": {
            "action": "/import",
            "method": "GET",
            "params": {"title": "title", "text": "text", "url": "url"},
        },
        "icons": [
            {
                "src": f"/static/icons/{file}.png",
                "sizes": f"{size}x{size}",
                "type": "image/png",
                "purpose": use,
            }
            for file, size, use in icons
        ],
    }
    return Response(json.dumps(data), media_type="application/manifest+json")


async def api_missing(request):
    """An API address that doesn't exist. Without this it would get the HTML page."""
    return JSONResponse({"error": "Not found."}, 404)


# --- the app -------------------------------------------------------------------------------------

app = Starlette(
    lifespan=lifespan,
    middleware=[Middleware(Headers), Middleware(GZipMiddleware, minimum_size=1000)],
    routes=[
        # The first match is used, so fixed addresses ("/api/recipes/bulk") go before "/api/recipes/{id}".
        *sorted(web.routes, key=lambda route: "{" in route.path),
        Route("/health", health),
        Route("/sw.js", service_worker),
        Route("/manifest.webmanifest", manifest),
        Mount("/static", InterfaceFiles(directory=STATIC)),
        Route("/api/{rest:path}", api_missing, methods=["GET", "POST", "PUT", "PATCH", "DELETE"]),
        Route("/{rest:path}", page),
    ],
)
