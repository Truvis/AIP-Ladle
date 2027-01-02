"""Somebody with an account who wants to see or change what belongs to others.

Ana keeps something private in every corner of the site, each with a word that is nowhere else. Then others try every address
there is, with every number there is: a stranger without an account, somebody of another home, and somebody of her own home
who isn't meant to see her private things. None of them may see one of the words, and nothing of hers may change.
"""

import itertools
import json
import re
import sqlite3

import pytest
from test_security import scapegoat  # noqa: F401  (a fixture: a site of its own)

import make
from app import web

WORD = "zqxsecret"


def rows(path, sql, *args):
    """Read something straight from the database of the other process."""
    con = sqlite3.connect(path / "ladle.db", timeout=30)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


@pytest.fixture
def home(scapegoat, tmp_path):  # noqa: F811
    """Ana with her private things, and the others. Returns (everybody, what there is, the folder of the database)."""
    admin = scapegoat["admin"]
    who = {"stranger": type(admin)(admin.base)}
    other = admin("POST", "/api/households", {"name": "Other home"})["id"]
    hers = admin("POST", "/api/households", {"name": "Her home"})["id"]
    for name, household in (("ana", hers), ("housemate", hers), ("neighbour", other)):
        admin("POST", "/api/users", {"username": name, "password": "password1", "household_id": household})
        who[name] = type(admin)(admin.base)
        who[name]("POST", "/api/login", {"username": name, "password": "password1"})
    ana = who["ana"]
    picture = ana("POST", "/api/images", files={"file": ("a.jpg", make.photo(5))})["ids"][0]
    body = {
        "title": f"{WORD} one",
        "description": f"{WORD} two",
        "notes": f"{WORD} three",
        "ingredients": [f"1 cup {WORD}root", "1 onion"],
        "steps": [f"Cook the {WORD} four."],
        "visibility": "private",
        "images": [picture],
        "source_url": f"https://example.com/{WORD}",
    }
    recipe = ana("POST", "/api/recipes", body)["id"]
    ana("PUT", f"/api/recipes/{recipe}", {**body, "notes": f"{WORD} five"})
    ana("POST", f"/api/recipes/{recipe}/review", {"rating": 5, "comment": f"{WORD} six"})
    ana("POST", f"/api/recipes/{recipe}/favorite", {"on": True})
    collection = ana("POST", "/api/collections", {"name": f"{WORD} seven", "description": f"{WORD} eight"})[
        "id"
    ]
    ana("PATCH", f"/api/collections/{collection}", {"add": [recipe]})
    private = ana("POST", "/api/lists", {"name": f"{WORD} nine", "private": True})["id"]
    ana("POST", f"/api/lists/{private}/items", {"text": f"1 {WORD}ten"})
    ana("POST", "/api/import/batch", {"text": f"http://127.0.0.1:9/{WORD}"})
    assert ana.raw("POST", "/api/companion", {"address": ana.base}).ok
    return who, {"recipe": recipe, "collection": collection, "list": private, "picture": picture}, tmp_path


def everything(folder):
    """What is hers, as it is in the database, for telling whether somebody changed it."""
    ana = rows(folder, "SELECT id FROM users WHERE username='ana'")[0][0]
    out = {}
    for table, condition in {
        "recipes": "owner_id=?",
        "images": "owner_id=?",
        "collections": "owner_id=?",
        "lists": "owner_id=?",
        "users": "id=?",
        "reviews": "user_id=?",
        "favorites": "user_id=?",
        "companions": "user_id=?",
        "import_queue": "user_id=?",
        "sessions": "user_id=?",
        "ingredients": "recipe_id IN (SELECT id FROM recipes WHERE owner_id=?)",
        "recipe_tags": "recipe_id IN (SELECT id FROM recipes WHERE owner_id=?)",
        "revisions": "recipe_id IN (SELECT id FROM recipes WHERE owner_id=?)",
        "nutrition": "recipe_id IN (SELECT id FROM recipes WHERE owner_id=?)",
        "collection_recipes": "collection_id IN (SELECT id FROM collections WHERE owner_id=?)",
        "collection_shares": "collection_id IN (SELECT id FROM collections WHERE owner_id=?)",
        "list_items": "list_id IN (SELECT id FROM lists WHERE owner_id=?)",
        "members": "user_id=?",
    }.items():
        found = rows(folder, f"SELECT * FROM {table} WHERE {condition}", ana)
        # When she was last there, and how far her links are, changes by itself
        drop = {"users": {9, 10}, "import_queue": {7, 8, 12, 13, 14}}.get(table, set())
        names = [column[1] for column in rows(folder, f"PRAGMA table_info({table})")]
        if table == "users":
            drop = {names.index("last_seen")}
        if table == "import_queue":
            drop = {names.index(name) for name in ("state", "note", "code", "tries", "after")}
        out[table] = [[value for place, value in enumerate(row) if place not in drop] for row in found]
    return out


def addresses(found, numbers):
    """Every address, with every number that could be something: (method, path, what it is in web.described)."""
    texts = {"token": ["x", "1"], "name": ["x.zip"], "gap": ["no_time"], "size": ["card", "full"]}
    for address in web.described:
        names = re.findall(r"\{(\w+)[^}]*\}", address["path"])
        choices = [
            (
                [found["picture"]]
                if address["path"].startswith("/img/") and name == "id"
                else texts.get(name, numbers)
            )
            for name in names
        ]
        for values in itertools.product(*choices):
            path, left = address["path"], list(values)
            path = re.sub(r"\{\w+[^}]*\}", lambda _, left=left: str(left.pop(0)), path)
            yield address["method"], path, address


@pytest.mark.parametrize("name", ["stranger", "neighbour", "housemate", "member"])
def test_nobody_sees_or_changes_what_is_private(home, scapegoat, name):  # noqa: F811
    who, found, folder = home
    person = {**who, **scapegoat}[name]
    numbers = range(1, 7)
    questions = (
        "",
        "?q=" + WORD,
        "?ids=1,2,3,4,5,6",
        f"?collection={found['collection']}",
        "?all=1&for=search",
    )
    seen = []
    for method, path, address in addresses(found, numbers):
        if method != "GET" or address["need"] == "admin":
            continue
        for question in questions:
            answer = person.raw("GET", path + question)
            assert answer.status_code < 500, path
            about_hers = re.match(rf"/(img|api/recipes/{found['recipe']}|api/lists/{found['list']})/", path)
            if WORD in answer.text.replace(f'"q":"{WORD}"', "") or about_hers and answer.ok:
                seen.append(path + question)
    assert not seen

    # She herself finds them in many places, so the words would have been noticed
    hers = [
        path
        for method, path, _ in addresses(found, numbers)
        if method == "GET" and WORD in who["ana"].raw("GET", path).text
    ]
    assert len(hers) > 7, hers

    before = everything(folder)
    ids = list(numbers)
    bodies = [
        {"title": "Mine", "name": "Mine", "text": "1 egg", "visibility": "public", "ingredients": ["1 egg"]},
        {
            "ids": ids,
            "recipes": ids,
            "add": ids,
            "remove": ids,
            "recipe_id": found["recipe"],
            "private": False,
        },
        {
            "ids": ids,
            "action": "delete",
            "visibility": "public",
            "on": True,
            "value": "public",
            "tags": ["vegan"],
        },
        {
            "id": found["recipe"],
            "one": 1,
            "other": found["recipe"],
            "user": 3,
            "user_id": 3,
            "household_id": 3,
        },
        {"delete": True, "confirm": True, "images": [found["picture"]], "title": "Mine", "steps": ["x"]},
        {
            "list_id": found["list"],
            "checked": True,
            "items": [{"text": "1 egg"}],
            "day": "2027-01-02",
            "meal": "dinner",
        },
        {
            "to": "x@example.com",
            "kind": "pdf",
            "use": ["title"],
            "rating": 1,
            "comment": "Mine",
            "can_edit": True,
        },
    ]
    leaks = []
    for method, path, address in addresses(found, numbers):
        # Signing out or changing oneself would end the attempt
        if method == "GET" or address["path"] in ("/api/logout", "/api/me", "/api/import/visit"):
            continue
        for body in bodies:
            answer = person.raw(method, path, body)
            assert answer.status_code < 500, (method, path, body)
            if WORD in answer.text:
                leaks.append((method, path, json.dumps(body)[:80]))
    assert not leaks
    after = everything(folder)
    assert after == before, [table for table in before if before[table] != after[table]]
