"""Tries the import on real recipe pages, and compares what comes out with what people wrote down from those pages.

The pages aren't part of Ladle. They come with the source of recipe-scrapers, which has more than a thousand of them:

    git clone --depth 1 https://github.com/hhursev/recipe-scrapers
    python tests/real_sites.py recipe-scrapers            the figures
    python tests/real_sites.py recipe-scrapers -v         and every page that isn't complete

"Complete" means that at least 97% of the words of the ingredients, or steps, are there. The expected texts differ from
the page in small ways ("250 g" or "250g"), so not everything below that is a mistake.

recipe-scrapers itself isn't used, even if it is installed: this measures the readers that are part of Ladle.
"""

import json
import logging
import os
import re
import sys
import tempfile
import unicodedata
from collections import Counter
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
os.environ.setdefault("DATA_DIR", tempfile.gettempdir())
logging.disable(logging.CRITICAL)

from app import importer  # noqa: E402

importer.recipe_scrapers = None


def words(rows):
    """The words of some lines, with "½" and "1/2" as the same."""
    text = unicodedata.normalize("NFKC", " ".join(rows).lower().replace("(s)", "")).replace("⁄", "/")
    return Counter(re.findall(r"\w+", text))


def shares(wanted, found):
    """(how much of what was wanted is there, how much of what is there was wanted)"""
    want, got = words(wanted), words(found)
    both = (want & got).total()
    return both / max(1, want.total()), both / max(1, got.total())


def try_page(file):
    """Import one page. Returns what is needed for the figures, or None if there is nothing to compare it with."""
    answer = file.with_suffix(".json")
    wanted = json.loads(answer.read_text("utf-8")) if answer.exists() else None
    if not isinstance(wanted, dict) or "ingredients" not in wanted:
        return None
    site, url = file.parent.name, wanted.get("canonical_url") or ""
    out = {"site": site, "file": f"{site}/{file.stem}", "read": False}
    try:
        got = importer.read_html(file.read_bytes(), url if url.startswith("http") else f"https://{site}/")
    except Exception as e:
        return {**out, "problem": str(e)}
    steps = [f"{row['section']} {row['text']}" for row in got["steps"]]
    out["ingredients"] = shares(wanted["ingredients"], [row["text"] for row in got["ingredients"]])[0]
    out["steps"] = (
        shares(wanted.get("instructions_list") or [], steps)[0] if wanted.get("instructions_list") else 1
    )
    return {**out, "read": True, "notes": bool(got["notes"]), "picture": bool(got["images"])}


def main(folder, verbose):
    """Try every page and print the figures."""
    files = sorted((Path(folder) / "tests" / "test_data").rglob("*.testhtml"))
    if not files:
        sys.exit("There are no pages in that folder. See the top of this file.")
    with Pool() as pool:
        found = [one for one in pool.imap(try_page, files, 8) if one]
    read = [one for one in found if one["read"]]
    print(f"{len(found)} pages of {len({one['site'] for one in found})} sites")
    figures = {
        "a recipe was found": read,
        "ingredients complete": [one for one in read if one["ingredients"] >= 0.97],
        "steps complete": [one for one in read if one["steps"] >= 0.97],
        "notes": [one for one in read if one["notes"]],
        "a picture": [one for one in read if one["picture"]],
    }
    for name, ones in figures.items():
        print(f"{name:24}{len(ones):6}{100 * len(ones) / len(found):7.1f}%")
    for one in found if verbose else []:
        if not one["read"]:
            print(one["file"], one["problem"])
        elif min(one["ingredients"], one["steps"]) < 0.97:
            print(one["file"], f"ingredients {one['ingredients']:.0%}, steps {one['steps']:.0%}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "recipe-scrapers", "-v" in sys.argv)
