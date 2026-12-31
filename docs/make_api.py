"""Writes docs/API.md from the code, so it can't go out of date. Run it after changing an address:

python docs/make_api.py
"""

import inspect
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent))

INTRO = """# API

Everything the interface does goes through these addresses, so a script or another app can do the same.
This page is made from the code by `docs/make_api.py`.

- Send and receive JSON. Files are sent as a form.
- Every request that isn't a GET needs the header `X-Ladle: 1`. Another website can't add that, which is what stops
  one from acting in your name.
- Sign in with `POST /api/login`, and keep the cookie it sets.
- A refusal has a fitting status and `{"error": "a sentence you can show"}`. Something that changes data and has nothing
  to report answers `{"ok": true}`.

```sh
curl -c jar -H 'X-Ladle: 1' -H 'Content-Type: application/json' -d '{"username":"ana","password":"..."}' http://localhost:8080/api/login
curl -b jar 'http://localhost:8080/api/recipes?with=chicken&with=cilantro&max_min=45'
```
"""
PARTS = [
    ("manage", "Accounts, settings, names and backups"),
    ("backups", "Backups of a part, and putting them back"),
    ("recipes", "Recipes and pictures"),
    ("importing", "Importing"),
    ("batch", "Adding many links"),
    ("duplicates", "Duplicates"),
    ("kitchen", "Calendar, shopping, pantry and collections"),
]
WHO = {None: "anyone", "user": "signed in", "admin": "admins"}


def build():
    """The whole page, as text."""
    from app import (
        backups,
        batch,
        duplicates,
        importing,
        kitchen,
        manage,
        recipes,
        web,
    )  # this registers the addresses

    assert all((backups, batch, duplicates, importing, kitchen, manage, recipes))

    out = [INTRO]
    for module, title in PARTS:
        out.append(f"\n## {title}\n")
        for entry in web.described:
            if entry["handler"].__module__ != f"app.{module}":
                continue
            out.append(f"\n### {entry['method']} {entry['path']}\n\nFor: {WHO[entry['need']]}\n")
            first, _, rest = inspect.getdoc(entry["handler"]).partition("\n\n")
            out.append("\n" + " ".join(first.split("\n")) + "\n")
            if rest:
                out.append(f"\n```text\n{rest}\n```\n")
    return "".join(out)


if __name__ == "__main__":
    (HERE / "API.md").write_text(build(), "utf-8")
