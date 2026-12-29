"""One test for each bug found in review, so none of them can come back unnoticed.

Also throws malformed input at every address of the server, and many requests at once.
"""

import itertools
import json
import os
import random
import threading
import time
from datetime import date

import pytest
from conftest import Client

from app import auth, config, db, download, images, manage
from app.ingredients import parse
from app.web import routes

TODAY = date.today().isoformat()


def add(client, title, ingredients=("1 egg",), **extra):
    """Save a small recipe and return its id."""
    body = {"title": title, "ingredients": list(ingredients), "steps": ["Cook."], "servings": 4, **extra}
    return client("POST", "/api/recipes", body)["id"]


# --- importing over the network -----------------------------------------------------------------


def test_redirects_work_with_the_address_check_on(web, monkeypatch):
    """The check for private addresses read the connection after it could already be closed.

    A redirect with an empty body closes it at once, so ordinary links (http to https, or adding "www")
    were refused as "private". Every other test runs with the check switched off, which hid this.
    """
    monkeypatch.setattr(config, "ALLOW_PRIVATE_URLS", False)
    monkeypatch.setattr(
        download, "is_public", lambda ip: ip == "127.0.0.1"
    )  # pretend the test site is public
    data, url, _ = download.fetch(web + "/moved")
    assert url.endswith("/jsonld") and b"Chicken Tacos" in data
    assert download.fetch(web + "/photo/1.jpg")[2] == "image/jpeg"


def test_name_that_changes_address_is_refused(web, monkeypatch):
    """A site could answer the check with a public address, then the real request with a private one."""
    monkeypatch.setattr(config, "ALLOW_PRIVATE_URLS", False)
    monkeypatch.setattr(download, "check_host", lambda url: None)  # as if the first look-up was fine
    with pytest.raises(download.ImportProblem) as problem:
        download.fetch(web + "/jsonld")
    assert problem.value.code == "private"


def test_tracking_words_do_not_hide_duplicates(people):
    """The same page shared from a newsletter has extra words on its link."""
    ana = people["ana"]
    rid = add(ana, "Tracked", source_url="https://food.example/pie")
    page = "<h1>Pie</h1><h2>Ingredients</h2><ul><li>1 egg</li><li>1 cup milk</li></ul>"
    link = "https://food.example/pie?utm_source=mail&fbclid=9#comments"
    found = ana("POST", "/api/import", {"html": page, "url": link})
    assert found["source_url"] == "https://food.example/pie" and found["duplicate"]["id"] == rid
    ana("DELETE", f"/api/recipes/{rid}")


# --- reading amounts ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line,quantity,unit,rest",
    [
        ("1-1/2 cups flour", 1.5, "cup", "flour"),  # was read as "1 to ½", so 1 cup
        ("2-½ tsp salt", 2.5, "tsp", "salt"),
        ("1 / 2 cup milk", 0.5, "cup", "milk"),
        ("a dozen eggs", 12, "", "eggs"),
        ("1-2 cups rice", 1, "cup", "rice"),  # still a range
        ("9" * 400 + " cups flour", None, "", None),  # would have stored infinity and broken the page
    ],
)
def test_amounts(line, quantity, unit, rest):
    result = parse(line)
    assert (result["qty"], result["unit"]) == (quantity, unit)
    assert rest is None or result["rest"] == rest


# --- saving and exporting -----------------------------------------------------------------------


def test_private_recipes_stay_private_in_an_export(people):
    """A private recipe that was exported and read back in became visible to everyone."""
    ana = people["ana"]
    steps = [{"section": "", "text": "Boil."}, {"section": "Sauce", "text": "Stir."}]
    rid = add(ana, "Hush", ["1 egg", "Sauce:", "1 cup milk"], visibility="private", steps=steps)
    exported = [r for r in json.loads(ana.raw("GET", "/api/export").content) if r["name"] == "Hush"]
    ana("DELETE", f"/api/recipes/{rid}")
    ana.bring("mine.json", json.dumps(exported))
    again = ana.get(f"/api/recipes/{ana.get('/api/recipes?q=hush')['recipes'][0]['id']}")
    assert again["visibility"] == "private"
    assert [i["section"] for i in again["ingredients"]] == ["", "Sauce"]  # groups used to be lost
    assert [s["section"] for s in again["steps"]] == ["", "Sauce"]
    ana("DELETE", f"/api/recipes/{again['id']}")


def test_surprise_me_does_not_repeat(people):
    """Each page of a shuffled list used to be shuffled afresh, so recipes came up twice."""
    ana = people["ana"]
    ids = [add(ana, f"Shuffle {n}") for n in range(30)]
    seen = []
    for offset in range(0, 30, 10):
        page = ana.get(f"/api/recipes?q=shuffle&sort=random&seed=7&limit=10&offset={offset}")["recipes"]
        seen += [r["id"] for r in page]
    assert sorted(seen) == sorted(ids)
    other = ana.get("/api/recipes?q=shuffle&sort=random&seed=8&limit=30")["recipes"]
    assert [r["id"] for r in other] != seen
    ana("POST", "/api/recipes/bulk", {"ids": ids, "delete": True})


# --- upkeep -------------------------------------------------------------------------------------


def test_leftover_files_are_removed(people):
    """A failed upload or an interrupted download left files behind for good."""
    old = time.time() - 3 * 86400
    picture = config.IMAGE_DIR / "leftover_id.full.webp"
    download = config.DATA_DIR / "download-20200101000000.zip"
    fresh = config.IMAGE_DIR / "arriving_id.full.webp"
    for file in (picture, download, fresh):
        file.write_bytes(b"x")
    for file in (picture, download):
        os.utime(file, (old, old))
    kept = people["ana"]("POST", "/api/images", files={"file": ("a.jpg", __import__("make").photo(1))})[
        "ids"
    ][0]
    manage.housekeeping()
    assert not picture.exists() and not download.exists()
    assert fresh.exists() and images.path(kept).exists()
    fresh.unlink()


def test_registration_is_limited(people, server):
    """Creating accounts was checked against a limit that nothing ever counted towards."""
    people["admin"]("PUT", "/api/settings", {"open_registration": True})
    try:
        answers = []
        for n in range(12):
            body = {"username": f"bot{n}", "password": "password1"}
            answers.append(Client(server).raw("POST", "/api/register", body).status_code)
        assert answers[0] == 200 and answers[-1] == 429
    finally:
        people["admin"]("PUT", "/api/settings", {"open_registration": False})
        auth.forget_failures()
        for user in people["admin"].get("/api/users")["users"]:
            if user["username"].startswith("bot"):
                people["admin"]("DELETE", f"/api/users/{user['id']}")


# --- malformed and simultaneous requests --------------------------------------------------------

STRANGE = [
    None, True, -1, 0, 1e308, float("inf"), float("nan"), 10**30, "", " ", "x" * 70000, "\x00", "\ud800", "' OR 1=1 --",
    "%_\\", "🍋", "2026-13-45", [], [None], [[]], ["a", 1, None], {}, {"id": "x"}, [{"id": {}}], [{"text": 5}],
]  # fmt: skip
FIELDS = [
    "title",
    "ingredients",
    "steps",
    "tags",
    "hidden_tags",
    "images",
    "nutrition",
    "servings",
    "prep_min",
    "visibility",
    "source_url",
    "notes",
    "ids",
    "tag",
    "delete",
    "on",
    "rating",
    "comment",
    "entries",
    "day",
    "meal",
    "recipe_id",
    "made",
    "recipes",
    "name",
    "items",
    "private",
    "list_id",
    "text",
    "checked",
    "clear_checked",
    "add",
    "remove",
    "description",
    "username",
    "password",
    "household_id",
    "admin",
    "active",
    "prefs",
    "new_password",
    "lines",
    "id",
    "aisle",
    "aliases",
    "food",
    "food_id",
    "merge_into",
    "kind",
    "url",
    "html",
    "force_ai",
    "site_name",
    "ai_provider",
    "ai_url",
    "ai_model",
    "ai_key",
    "address",
    "anyway",
    "apply",
    "best_before",
    "changes",
    "choices",
    "collection_id",
    "data",
    "min_protein",
    "more",
    "note",
    "one_picture",
    "only",
    "pack_qty",
    "pack_unit",
    "expires",
    "servings",
    "qty",
    "section",
    "serving_qty",
    "serving_unit",
    "total_min",
    "uncheck_all",
    "unit",
    "urls",
    "use",
]


def test_no_input_breaks_the_server(people):
    """Every address gets odd values in every field. It may say no, but must not fall over."""
    shuffle = random.Random(1)
    client = people["admin"]
    # Among the odd values are good ones, such as a new password for the admin. Accounts are put back afterwards.
    with db.session() as con:
        before = {
            name: con.execute(f"SELECT * FROM {name}").fetchall()
            for name in ("users", "sessions", "settings")
        }
    broken = []
    # Signing out, and importing (which would go online), are left out. So is making a new site.
    skip = {"/api/logout", "/api/setup", "/api/import", "/api/settings/ai-test", "/api/backup"}
    for route in routes:
        if route.path in skip:
            continue
        method = next(m for m in route.methods if m != "HEAD")
        paths = [route.path]
        if "{" in route.path:
            values = ["1", "0", str(10**30), "zz"]
            paths = [_fill(route.path, value) for value in values]
        for path in paths:
            for _ in range(1 if method == "GET" else 25):
                body = {field: shuffle.choice(STRANGE) for field in shuffle.sample(FIELDS, 40)}
                query = "?" + "&".join(f"{k}={v}" for k, v in itertools.islice(_odd_query(shuffle), 6))
                answer = _send(client, method, path + (query if method == "GET" else ""), body)
                if answer.status_code >= 500:
                    broken.append((method, path, {k: v for k, v in body.items() if k in answer.text} or body))
    with db.session() as con:
        for name, rows in before.items():
            for row in rows:
                changes = ",".join(f"{column}=?" for column in row.keys())
                if not con.execute(
                    f"UPDATE {name} SET {changes} WHERE {row.keys()[0]}=?", (*row, row[0])
                ).rowcount:
                    con.execute(f"INSERT INTO {name} VALUES({','.join('?' * len(row))})", tuple(row))
    assert not broken, f"{len(broken)} failures, such as {str(broken[0])[:1500]}"


def _fill(path, value):
    """'/api/lists/{id:int}/items/{item:int}' with every placeholder replaced."""
    while "{" in path:
        path = path[: path.index("{")] + value + path[path.index("}") + 1 :]
    return path


def _odd_query(shuffle):
    names = [
        "q",
        "with",
        "without",
        "tag",
        "have",
        "pantry",
        "max_min",
        "sort",
        "collection",
        "mine",
        "limit",
        "offset",
        "seed",
        "from",
        "to",
        "for",
        "version",
        "all",
        "min_protein",
        "max_sodium",
        "recipe",
        "kind",
    ]
    values = [
        "",
        "x",
        "-1",
        "9" * 30,
        "%00",
        "%FF",
        '%22"*',
        "chicken",
        "1",
        TODAY,
        "%5C",
        "random",
        "a" * 3000,
    ]
    while True:
        yield shuffle.choice(names), shuffle.choice(values)


def _send(client, method, path, body):
    """Python's own JSON keeps values such as NaN and lone surrogates, which a browser could never send."""
    headers = {"X-Ladle": "1", "Content-Type": "application/json"}
    return client.s.request(method, client.base + path, headers=headers, data=json.dumps(body).encode())


def test_many_people_at_once(people):
    """Ten devices change one list and one recipe together. Nothing may be lost or refused as 'locked'."""
    ana = people["ana"]
    lid = ana("POST", "/api/lists", {"name": "Busy"})["id"]
    rid = add(ana, "Popular")
    problems = []

    def device(number):
        for turn in range(8):
            for method, path, body in (
                ("POST", f"/api/lists/{lid}/items", {"text": "1 cup rice"}),
                ("POST", f"/api/recipes/{rid}/review", {"rating": turn % 5 + 1}),
                ("POST", "/api/plan", {"entries": [{"title": f"m{number}-{turn}", "day": "2031-01-01"}]}),
            ):
                answer = ana.s.request(method, ana.base + path, headers={"X-Ladle": "1"}, json=body)
                if not answer.ok:
                    problems.append(answer.text)

    threads = [threading.Thread(target=device, args=(n,)) for n in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not problems, problems[:3]
    items = ana.get(f"/api/lists/{lid}")["items"]
    assert len(items) == 1 and items[0]["amounts"] == [{"qty": 80, "unit": "cup"}]
    assert len(ana.get("/api/plan?from=2031-01-01&to=2031-01-01")["entries"]) == 80
    ana("DELETE", f"/api/lists/{lid}")
    ana("DELETE", f"/api/recipes/{rid}")


def test_teaching_a_name_is_quick_with_many_recipes(people):
    """Changing the dictionary re-reads every recipe. It must stay usable with a large collection."""
    with db.session() as con:
        owner = con.execute("SELECT id FROM users WHERE username='ana'").fetchone()[0]
        for n in range(3000):
            rid = con.execute(
                "INSERT INTO recipes(owner_id, title) VALUES(?,?)", (owner, f"Load {n}")
            ).lastrowid
            con.executemany(
                "INSERT INTO ingredients(recipe_id, pos, original, rest, name) VALUES(?,?,?,?,?)",
                [(rid, k, "1 cup moonfruit", "moonfruit", "moonfruit") for k in range(8)],
            )
    start = time.time()
    people["admin"](
        "POST",
        "/api/names/food",
        {"name": "moonfruit", "aisle": "Produce", "tag": "moonfruit", "aliases": []},
    )
    took = time.time() - start
    found = people["ana"].get("/api/recipes?with=moonfruit&limit=1")["total"]
    with db.session() as con:
        con.execute(
            "DELETE FROM recipe_fts WHERE rowid IN (SELECT id FROM recipes WHERE title LIKE 'Load %')"
        )
        con.execute("DELETE FROM recipes WHERE title LIKE 'Load %'")
        con.execute("DELETE FROM foods WHERE name='moonfruit'")
        con.execute("DELETE FROM tags WHERE name='moonfruit'")
    assert found == 3000 and took < 6, took
