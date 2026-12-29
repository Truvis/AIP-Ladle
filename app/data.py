"""The files with Ladle's databases, and newer ones that an admin loaded in their place.

    vocab_seed.txt             every food with its standard tag, aisle and other names
    tag_seed.txt               the other standard tags: courses, cuisines, diets
    nutrition_seed.txt         what 100 g of every food contains, and what a cup or a can of it weighs
    substitutes_seed.txt       what can be used instead
    substitutes_sources.txt    where each substitute is from
    reference.txt.gz           the complete official tables that the nutrition is taken from
    sources.txt                every source, with its edition and address

They come with the app. An update puts newer ones in the folder "databases" of the data directory (see databases.py):
"current" is used instead of the app's own, "previous" is what was there before, for going back, and "waiting" is an update
that somebody is still looking at. When Ladle itself is updated and brings a newer dictionary than the loaded files have,
its own files are used again.
"""

import json
from pathlib import Path

from . import config

HERE = Path(__file__).parent
FILES = (
    "vocab_seed.txt",
    "tag_seed.txt",
    "nutrition_seed.txt",
    "nutrition_tables.txt",
    "substitutes_seed.txt",
    "substitutes_sources.txt",
    "reference.txt.gz",
    "sources.txt",
)
ABOUT = "about.json"  # goes with every set of files: {"title", "made", "vocab", "editions": {source: text}}


def folder(name):
    """One of the folders described above: current, previous or waiting."""
    return config.DB_PATH.parent / "databases" / name


def about(name="current"):
    """What is known about the files in one of the folders, or None when it is empty."""
    try:
        return json.loads((folder(name) / ABOUT).read_text("utf-8"))
    except (OSError, ValueError):
        return None


def loaded():
    """What is known about the files that are used instead of the app's own, or None when it uses its own."""
    from .vocab import VERSION  # here, because the dictionary asks this module for its files

    known = about()
    return known if known and known.get("vocab", 0) >= VERSION else None


def path(name):
    """The file to read for one of FILES."""
    newer = folder("current") / name
    return newer if loaded() and newer.is_file() else HERE / name


def sources():
    """The list in sources.txt, as dicts. An edition that an update brought goes before the one in the file."""
    editions = (loaded() or {}).get("editions", {})
    return [
        {**source, "edition": editions.get(source["key"], source["edition"])}
        for source in read_sources(path("sources.txt").read_text("utf-8"))
    ]


def read_sources(text):
    """The text of sources.txt as dicts, with "used" as a list."""
    out = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        names = ("key", "title", "publisher", "edition", "terms", "url", "used")
        source = dict(zip(names, (part.strip() for part in line.split("|")), strict=True))
        source["used"] = [one.strip() for one in source["used"].split(",")]
        out.append(source)
    return out
