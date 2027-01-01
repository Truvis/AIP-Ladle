"""The page Settings, Databases: what Ladle knows about foods, where that is from, and loading newer versions of it.

An update is one file that an admin chooses. Ladle never fetches one by itself, so this works without internet too: the
file can be downloaded anywhere and brought along. There are two kinds:

    a release of an official table   of the United States, France, the United Kingdom, Australia or Canada (releases.py). The
                                     numbers of every food that is taken from it are worked out again.
    a set of Ladle's own files       ladle-databases.zip from another Ladle, or the download of a newer Ladle itself. All
                                     databases are replaced: foods and their names, nutrition, substitutes and sources.

It goes in three steps. Uploading only makes the new files and says what they would change. Using them moves the files
into place, and a job goes over every recipe. Going back brings the files from before back. What somebody here changed
always stays: their own foods, names, numbers and substitutes are in the database of the site, and go first.
"""

import io
import json
import re
import shutil
import zipfile
from datetime import UTC, datetime

from starlette.responses import Response

from . import VERSION, data, nutrition, reference, releases, substitutes, tables, tools, vocab
from .web import Fail, route

RELEASES = [  # where the files are that can be loaded: (name, address, which ones). For a person to open, not for Ladle.
    (
        "FoodData Central of the USDA",
        "https://fdc.nal.usda.gov/download-datasets",
        "Foundation Foods, SR Legacy or FNDDS",
    ),
    ("CIQUAL of ANSES", "https://ciqual.anses.fr", "the Excel file (.xlsx)"),
    (
        "CoFID of the UK government",
        "https://www.gov.uk/government/publications/composition-of-foods-integrated-dataset-cofid",
        "the Excel file (.xlsx)",
    ),
    (
        "AFCD of Food Standards Australia New Zealand",
        "https://www.foodstandards.gov.au/science-data/food-nutrient-databases/afcd/data-files",
        "the Excel file “Nutrient profiles”",
    ),
    (
        "Canadian Nutrient File of Health Canada",
        "https://www.canada.ca/en/health-canada/services/food-nutrition/healthy-eating/nutrient-data.html",
        "the zip with the CSV files",
    ),
]
SHOWN = 200  # foods in the list of what an update would change
FULL = 40 * 1024 * 1024  # bytes that one file of a set can have when it is unpacked
PLAIN = {name for name in data.FILES if name.endswith(".txt")}


# --- what there is -------------------------------------------------------------------------------


@route("/api/databases", need="admin")
def overview(ctx):
    """What the databases hold, where they are from, and whether newer files are in use.

    "foods", "nutrition" and "substitutes" have counts, and "reference" is the number of official entries. "tables" are the
    official tables: see overview() in tables.py. "sources" is the list in sources.txt, and "releases" says where newer
    official tables are published. "loaded" is the title and day of the update in use, or null for the files that came with this version. "waiting" is an update that was
    uploaded but not used yet. "newer_app": an update that is there, but older than what this version brought itself.
    """
    one = lambda sql: ctx.one(sql)["n"]
    sources = list(nutrition.sources().values())
    own = [source for source in sources if tables.is_own(source)]
    backed = substitutes.backing()
    rows = ctx.all("SELECT id, food_id, words, instead, seed, state FROM substitutes WHERE state<>'removed'")
    loaded, waiting = data.loaded(), data.about("waiting")
    return {
        "foods": {
            "foods": one("SELECT COUNT(*) AS n FROM foods"),
            "names": one("SELECT COUNT(*) AS n FROM aliases WHERE scope='food'"),
            "tags": one("SELECT COUNT(*) AS n FROM tags"),
            "version": vocab.newest(),
        },
        "nutrition": {
            "foods": len(sources),
            "own": len(own),
            "two": sum(" / " in source for source in own),
            "changed": one("SELECT COUNT(*) AS n FROM food_facts WHERE source<>'none'"),
        },
        "substitutes": {
            "count": len(rows),
            "foods": len({row["food_id"] for row in rows}),
            "charts": sum(bool(one["charts"]) for one in backed.values()),
            "recipes": sum(bool(one["recipes"]) for one in backed.values()),
            "yours": sum(not row["seed"] or row["state"] == "changed" for row in rows),
        },
        "reference": len(reference.table()),
        "tables": tables.overview(nutrition.chosen, nutrition.foods_known()),
        "sources": data.sources(),
        "releases": [{"name": name, "url": url, "which": which} for name, url, which in RELEASES],
        "loaded": loaded and {"title": loaded["title"], "made": loaded["made"][:10]},
        "waiting": waiting and _shown(waiting),
        "newer_app": bool(data.about()) and not loaded,
    }


def _shown(about):
    """What the page needs of an update."""
    return {name: about.get(name) for name in ("title", "kind", "made", "changes")}


@route("/api/databases/file", need="admin")
def download(ctx):
    """All databases as one file, for another Ladle. What was changed here isn't in it: that is in a backup."""
    made = io.BytesIO()
    about = {**(data.loaded() or {}), "vocab": vocab.newest(), "ladle": VERSION}
    about = {name: about[name] for name in ("vocab", "ladle", "editions") if name in about}
    with zipfile.ZipFile(made, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(data.ABOUT, json.dumps(about, indent=1))
        for name in data.FILES:
            archive.write(data.path(name), name)
    head = {"Content-Disposition": 'attachment; filename="ladle-databases.zip"'}
    return Response(made.getvalue(), media_type="application/zip", headers=head)


@route("/api/databases/table", "PUT", "admin")
def choose_table(ctx):
    """Put another official table first: {"table": one of the keys in "tables"}. Answers with the job that goes over the recipes."""
    table = ctx.text("table", 20)
    if table not in tables.CHOICES:
        raise Fail("There is no such table to choose.")
    job = tools.begin(ctx, "rebuild")  # first, because it refuses while another one is running
    ctx.con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('nutrition_table', ?)", (table,))
    nutrition.load_own(ctx.con)
    return {"job": job}


# --- a newer version -----------------------------------------------------------------------------


@route("/api/databases/update", "POST", "admin", slow=True, to_disk=True)
def upload(ctx):
    """Read a file with newer databases (the body; ?name= is what it is called) and say what it would change.

    Nothing changes yet. "changes" has "foods" (new ones), "nutrition" (how many, and the largest differences), "reference"
    (new, changed and unusable entries) and "substitutes" (new and gone).
    """
    name, place = ctx.files["file"][0]
    waiting = data.folder("waiting")
    shutil.rmtree(waiting, ignore_errors=True)
    waiting.mkdir(parents=True)
    try:
        about = _own_files(place, waiting) or _official(place, name, waiting)
        about |= {"made": datetime.now(UTC).isoformat(timespec="seconds"), "ladle": VERSION}
        (waiting / data.ABOUT).write_text(json.dumps(about), "utf-8")
    except releases.Unreadable as e:
        shutil.rmtree(waiting, ignore_errors=True)
        raise Fail(str(e)) from e
    except (zipfile.BadZipFile, EOFError, OSError, ValueError, KeyError, IndexError, SyntaxError) as e:
        shutil.rmtree(waiting, ignore_errors=True)
        raise Fail("That file is damaged, or isn't a table of foods.") from e
    except BaseException:
        shutil.rmtree(waiting, ignore_errors=True)
        raise
    return _shown(about)


def _official(place, name, folder):
    """Work a release of an official table into the databases. Returns what is known about the result."""
    found = releases.read_release(place, name)
    before = reference.table()
    after = reference.merge(before, found["entries"])
    text, _ = reference.recalculate(data.path("nutrition_seed.txt").read_text("utf-8"), after)
    for file in data.FILES:
        shutil.copyfile(data.path(file), folder / file)
    (folder / "nutrition_seed.txt").write_text(text, "utf-8")
    reference.save(after, folder / "reference.txt.gz")
    known = data.loaded() or {}
    is_usda = found["source"] in releases.USDA_KEYS.values()
    title = f"{'FoodData Central, ' if is_usda else ''}{found['edition']}"
    old = [code for code in found["entries"] if code in before]
    return {
        "title": title,
        "kind": "official",
        "vocab": vocab.newest(),
        "editions": {**known.get("editions", {}), found["source"]: _edition(found["source"], title)},
        "changes": {
            "reference": {
                "new": len(found["entries"]) - len(old),
                "changed": sum(before[code].numbers != after[code].numbers for code in old),
                "skipped": found["skipped"],
            },
            "nutrition": _differences(text, None, after),
        },
    }


def _edition(source, title):
    """The edition to show for a source from now on: the old one, and the release that went into it."""
    now = next((one["edition"] for one in data.sources() if one["key"] == source), "")
    now = now.split(", with ")[0]
    return f"{now}, with {title}" if source == "usda" else title


def _differences(text, entries, known):
    """What other files would change for foods, with the table that this site puts first: how many, the largest ones first.

    text, entries, known: nutrition_seed.txt, tables.read() and reference.read_table() of the new files
    """
    now, new = nutrition.in_use(), nutrition.read_table(text)
    tables.put_first(nutrition.chosen, new[0], new[3], entries, known)
    rows = [(food, now[0].get(food), row) for food, row in new[0].items()]
    # The same for kinds, such as the yolk of an egg
    for food, kinds in new[1].items():
        old = {", ".join(words): row for words, row in now[1].get(food, ())}
        rows += [(f"{food}: {', '.join(words)}", old.get(", ".join(words)), row) for words, row in kinds]
    written = lambda row: [round(value, 1) for value in row[0].values()]
    changed = [
        (name, written(before), written(after))
        for name, before, after in rows
        if before and written(before) != written(after)
    ]

    def much(row):
        """How large a change is, from the calories and then the rest."""
        _, before, after = row
        parts = ((0, 100), (1, 10), (5, 20), (8, 10))
        return max(
            abs(after[place] - before[place]) / max(before[place], after[place], least)
            for place, least in parts
        )

    # Largest changes first, because those are what somebody should look at
    listed = [
        {
            "food": name,
            "before": dict(zip(nutrition.IN_TABLE, before, strict=True)),
            "after": dict(zip(nutrition.IN_TABLE, after, strict=True)),
            "much": much((name, before, after)) > 0.4,
        }
        for name, before, after in sorted(changed, key=much, reverse=True)
    ]
    return {"count": len(listed), "much": sum(row["much"] for row in listed), "list": listed[:SHOWN]}


def _own_files(place, folder):
    """Unpack a set of Ladle's own files, or return None when it isn't one. Everything in it is read to be sure of it."""
    if not zipfile.is_zipfile(place):
        return None
    with zipfile.ZipFile(place) as archive:
        inside: dict[str, zipfile.ZipInfo] = {}
        for info in archive.infolist():
            name = info.filename.rsplit("/", 1)[-1]
            # In the download of Ladle itself they are in the folder app, next to files of other tests and versions.
            if name in (*data.FILES, data.ABOUT, "vocab.py", "__init__.py") and (
                "/" not in info.filename or info.filename.split("/")[-2] == "app"
            ):
                inside.setdefault(name, info)
        if not {"vocab_seed.txt", "nutrition_seed.txt"} <= set(inside):
            return None
        if any(info.file_size > FULL for info in inside.values()):
            raise releases.Unreadable("Those files are too large to be Ladle's.")
        missing = [name for name in data.FILES if name not in inside]
        if missing:
            raise releases.Unreadable(f"That Ladle is too old: it doesn't have {missing[0]} yet.")
        read = lambda name: archive.read(inside[name]).decode("utf-8") if name in inside else ""
        about = json.loads(read(data.ABOUT) or "{}")
        if not about.get("vocab"):
            found = re.search(r"^VERSION = (\d+)", read("vocab.py"), re.M)
            version = re.search(r'^VERSION = "([\d.]+)"', read("__init__.py"), re.M)
            about = {"vocab": int(found[1]) if found else 0, "ladle": version[1] if version else ""}
        for name in data.FILES:
            (folder / name).write_bytes(archive.read(inside[name]))
    if about["vocab"] < vocab.newest():
        raise releases.Unreadable("Those databases are older than the ones you have.")
    changes = _check(folder)
    title = f"Databases of Ladle {about.get('ladle') or ''}".strip()
    return {
        "title": title,
        "kind": "ladle",
        "vocab": about["vocab"],
        "editions": about.get("editions", {}),
        "changes": changes,
    }


def _check(folder):
    """Read a set of files the way the app will, and compare it with what is there. ValueError if something is wrong."""
    text = {name: (folder / name).read_text("utf-8") for name in PLAIN}
    names = {}
    for file in ("now", "new"):
        lines = data.path("vocab_seed.txt").read_text("utf-8") if file == "now" else text["vocab_seed.txt"]
        rows = [line.partition(":")[2] for line in lines.splitlines() if line and not line.startswith("#")]
        names[file] = {vocab.known_since(name)[0] for row in rows for name, _ in vocab.split_foods(row)}
    if len(names["new"]) < 0.5 * len(names["now"]):
        raise ValueError("most foods are missing")
    table, now = reference.read_table(folder / "reference.txt.gz"), reference.table()
    subs = [set(substitutes.read_seed(one)) for one in (None, text["substitutes_seed.txt"])]
    substitutes.read_backing(text["substitutes_sources.txt"])
    data.read_sources(text["sources.txt"])
    fresh = sorted(names["new"] - names["now"])
    return {
        "foods": {"new": len(fresh), "names": fresh[:SHOWN]},
        "nutrition": _differences(
            text["nutrition_seed.txt"], tables.read(text["nutrition_tables.txt"]), table
        ),
        "reference": {
            "new": len(table.keys() - now.keys()),
            "changed": sum(table[code].numbers != now[code].numbers for code in table.keys() & now.keys()),
            "skipped": 0,
        },
        "substitutes": {"new": len(subs[1] - subs[0]), "gone": len(subs[0] - subs[1])},
    }


@route("/api/databases/update", "PUT", "admin")
def use(ctx):
    """Use the update that was uploaded. Every recipe is worked out again by a job, whose id is the answer."""
    if not data.about("waiting"):
        raise Fail("That update is no longer there. Choose the file again.", 404)
    job = tools.begin(ctx, "rebuild")  # first, because it refuses while another one is running
    waiting, current, previous = (data.folder(name) for name in ("waiting", "current", "previous"))
    if data.loaded():
        shutil.rmtree(previous, ignore_errors=True)
        current.rename(previous)
    else:  # what came with the app is what there is to go back to
        shutil.rmtree(previous, ignore_errors=True)
        shutil.rmtree(current, ignore_errors=True)
    waiting.rename(current)
    _other_files(ctx)
    return {"job": job}


@route("/api/databases/update", "DELETE", "admin")
def cancel(ctx):
    """Forget the update that was uploaded but not used."""
    shutil.rmtree(data.folder("waiting"), ignore_errors=True)


@route("/api/databases/back", "POST", "admin")
def back(ctx):
    """Go back to the databases from before the last update. Foods that it added stay: recipes can use them by now."""
    if not data.loaded():
        raise Fail("There is no update to go back from.")
    job = tools.begin(ctx, "rebuild")
    shutil.rmtree(data.folder("current"), ignore_errors=True)
    if data.about("previous"):
        data.folder("previous").rename(data.folder("current"))
    _other_files(ctx)
    return {"job": job}


def _other_files(ctx):
    """Forget what was kept in memory of the files before, and bring the database of the site up to date."""
    nutrition.forget_table()
    reference.table.cache_clear()
    substitutes.backing.cache_clear()
    vocab.upgrade(ctx.con)
    substitutes.load(ctx.con)
    _follow(ctx.con)
    nutrition.load_own(ctx.con)


def _follow(con):
    """Foods for which somebody chose an entry of an official table get its new numbers too."""
    columns = ", ".join(f"{name}=?" for name in nutrition.IN_TABLE)
    for table in ("food_facts", "kind_facts"):
        words = ", words" if table == "kind_facts" else ""
        for row in con.execute(f"SELECT food_id, origin{words} FROM {table} WHERE origin<>''").fetchall():
            entry = reference.table().get(row["origin"].split(" ")[0])
            if not entry:
                continue
            place = [row["food_id"], *([row["words"]] if words else [])]
            con.execute(
                f"UPDATE {table} SET {columns}, origin=? WHERE food_id=?{' AND words=?' if words else ''}",
                (*(number or 0 for number in entry.numbers), f"{entry.code} {entry.name}", *place),
            )


def tidy():
    """Remove an update that nobody used, a day after it was uploaded."""
    about = data.about("waiting")
    made = about and datetime.fromisoformat(about["made"])
    if about and (datetime.now(UTC) - made).days >= 1:
        shutil.rmtree(data.folder("waiting"), ignore_errors=True)
