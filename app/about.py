"""Which version this is, what changed in it, and what is installed next to it: the page Settings, About.

Nothing here asks the internet. Ladle doesn't look for new versions by itself.
"""

import platform
import re
import shutil
import sqlite3
import subprocess
from functools import cache
from importlib import metadata
from pathlib import Path

from . import VERSION, ai, browser, config, mail
from .recipes import visible
from .web import route

RELEASE = re.compile(r"^## (\S+), (\d{4}-\d\d-\d\d)$")


@cache
def releases():
    """The versions in changes.md, newest first: [{"version", "date", "changes": [text]}]."""
    out: list[dict] = []
    for line in Path(__file__).with_name("changes.md").read_text("utf-8").splitlines():
        if found := RELEASE.match(line):
            out.append({"version": found[1], "date": found[2], "changes": []})
        elif line.startswith("- "):
            out[-1]["changes"].append(line[2:])
    return out


@cache
def _photo_reader():
    """The version of the program that reads photos, or "" when it isn't installed."""
    program = shutil.which("tesseract")
    if not program:
        return ""
    try:
        said = subprocess.run([program, "--version"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ""
    found = re.search(r"\d+(?:\.\d+)+", said.stdout + said.stderr)
    return found.group() if found else "unknown"


def _site_readers():
    """The version of the recipe-scrapers library, or "" when it isn't installed."""
    try:
        return metadata.version("recipe-scrapers")
    except metadata.PackageNotFoundError:
        return ""


@route("/api/about", need="user", slow=True)
def about(ctx):
    """The version and what changed. For admins also "installed": what this site runs on and how much it holds."""
    out = {"version": VERSION, "releases": releases()}
    if ctx.admin:
        out["installed"] = {
            "recipes": ctx.one(f"SELECT COUNT(*) AS n FROM recipes r WHERE {visible(ctx)}")["n"],
            "database": config.DB_PATH.stat().st_size,
            "site_readers": _site_readers(),
            "photo_reader": _photo_reader(),
            "browser": (browser.health() or "off") if browser.available() else "",
            "ai": ctx.settings["ai_provider"] if ai.enabled(ctx.settings) else "",
            "mail": mail.enabled(ctx.settings),
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
        }
    return out
