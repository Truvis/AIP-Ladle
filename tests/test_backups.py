"""Backups of everything and of a part, without pictures, and putting parts back while the site runs."""

import io
import json
import sqlite3
import time
import zipfile

import pytest

import make
from app import backups, config, db, images, manage


@pytest.fixture
def boss(people):
    """The admin, with a library that is empty before and after."""

    def clear():
        for who in ("admin", "ana", "ben"):
            for recipe in people[who].get("/api/recipes?mine=1&limit=200")["recipes"]:
                people[who]("DELETE", f"/api/recipes/{recipe['id']}")

    clear()
    yield people["admin"]
    clear()


def add(who, title, picture=None, **more):
    """Save a recipe, with a picture if a number for one is given. Returns its id."""
    if picture is not None:
        more["images"] = who("POST", "/api/images", files={"file": ("a", make.photo(picture))})["ids"]
    body = {"title": title, "ingredients": ["2 cups rice", "1 egg"], "steps": ["Cook the rice."], **more}
    return who("POST", "/api/recipes", body)["id"]


def part(boss, query=""):
    """Download a part. Returns (the bytes, what part.json says, the names in the zip)."""
    answer = boss.raw("GET", f"/api/backup/part?{query}")
    assert answer.status_code == 200, answer.text
    archive = zipfile.ZipFile(io.BytesIO(answer.content))
    return answer.content, json.loads(archive.read("part.json")), archive.namelist()


def read(boss, data, status=200):
    """Send a backup to look into."""
    answer = boss.s.post(
        boss.base + "/api/backup/read", params={"name": "b.zip"}, data=data, headers={"X-Ladle": "1"}
    )
    assert answer.status_code == status, answer.text
    return answer.json()


def finished(boss, number, seconds=60):
    """Wait for a job, and the one that follows it. Returns the row of the first."""
    end = time.time() + seconds
    while time.time() < end:
        jobs = boss.get("/api/tools")["jobs"]
        if not any(job["state"] == "running" for job in jobs):
            time.sleep(0.05)
            return next(job for job in jobs if job["id"] == number)
        time.sleep(0.05)
    raise AssertionError(jobs)


def put_back(boss, data, areas, **more):
    """Send a backup and put some of it back."""
    read(boss, data)
    return finished(boss, boss("POST", "/api/backup/restore", {"areas": areas, **more})["id"])


def titles(who, query=""):
    return {one["title"] for one in who.get(f"/api/recipes?limit=200&{query}")["recipes"]}


def test_only_admins(people):
    for path in ("/api/backup/count", "/api/backup/part", "/api/backups", "/api/backups/x"):
        people["ana"].get(path, 403), people["guest"].get(path, 401)
    people["ana"]("POST", "/api/backup/restore", {}, status=403)


def test_everything_without_pictures(boss):
    add(boss, "Rice", 1)
    whole, small = (boss.raw("GET", f"/api/backup{query}") for query in ("", "?pictures=0"))
    assert "no-pictures" in small.headers["content-disposition"] and len(small.content) < len(whole.content)
    names = lambda answer: zipfile.ZipFile(io.BytesIO(answer.content)).namelist()
    assert any(name.startswith("images/") for name in names(whole))
    assert not any(name.startswith("images/") for name in names(small)) and "ladle.db" in names(small)


def test_a_backup_without_pictures_keeps_the_ones_that_are_here(boss, tmp_path, monkeypatch):
    here, lost = add(boss, "Here", 1), add(boss, "Lost", 2, source_url="https://a.test/lost")
    with db.session() as con:
        con.execute("UPDATE recipes SET looked_at='2026-01-01' WHERE id=?", (lost,))
    manage.make_backup(tmp_path / "b.zip", pictures=False)
    folder = tmp_path / "images"
    folder.mkdir()
    [kept] = boss.get(f"/api/recipes/{here}")["images"]
    for size in images.SIZES:
        (folder / f"{kept}.{size}.webp").write_bytes(images.path(kept, size).read_bytes())
    monkeypatch.setattr(config, "IMAGE_DIR", folder)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "ladle.db")
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    assert manage.restore_backup(tmp_path / "b.zip") == 1
    with sqlite3.connect(tmp_path / "ladle.db") as con:
        assert con.execute("SELECT recipe_id FROM images").fetchall() == [(here,)]
        # Its page can be opened again to get the picture
        assert con.execute("SELECT looked_at FROM recipes WHERE id=?", (lost,)).fetchone() == ("",)


def test_the_nightly_one_goes_by_the_setting(boss):
    for file in config.BACKUP_DIR.glob("ladle-*.zip"):
        file.unlink()
    add(boss, "Rice", 1)
    boss("PUT", "/api/settings", {"backup_pictures": False})
    try:
        manage.housekeeping()
        listed = boss.get("/api/backups")
        [night] = listed["backups"]
        assert not listed["pictures"] and night["size"] > 1000
        got = boss.raw("GET", f"/api/backups/{night['name']}")
        assert not any(n.startswith("images/") for n in zipfile.ZipFile(io.BytesIO(got.content)).namelist())
    finally:
        boss("PUT", "/api/settings", {"backup_pictures": True})
    for name in ("ladle.db", "..%2Fladle.db", "ladle-2026-01-01.zip"):
        assert boss.raw("GET", f"/api/backups/{name}").status_code == 404


def test_recipes_by_filter(boss, people):
    add(boss, "Soup", 1, tags=["dinner", "Italian"])
    add(boss, "Cake", tags=["dessert"], ingredients=["1 cup sugar", "2 eggs"])
    add(people["ana"], "Ana's secret", visibility="private")
    count = boss.get("/api/backup/count")
    assert (count["recipes"], count["all"], count["hidden"], count["pictures"]) == (2, 2, 1, 1)
    assert count["picture_bytes"] > 1000
    for query, wanted in (
        ("", {"Soup", "Cake"}),
        ("tag=dessert", {"Cake"}),
        ("with=sugar", {"Cake"}),
        ("q=soup", {"Soup"}),
        ("gap=no_picture", {"Cake"}),
        ("since=2100-01-01", set()),
        ("since=nonsense", set()),
        ("tag=dinner&tag=dessert", set()),
        ("household=public", {"Soup", "Cake"}),
    ):
        assert boss.get(f"/api/backup/count?{query}")["recipes"] == len(wanted), query
        if wanted:
            _, said, _ = part(boss, f"areas=recipes&{query}")
            assert {one["data"]["title"] for one in said["areas"]["recipes"]} == wanted, query
            assert set(said["areas"]) == {"recipes", "tag_kinds"}
        else:
            assert "No recipe fits" in boss.get(f"/api/backup/part?areas=recipes&{query}", 400)["error"]
    assert "Choose what" in boss.get("/api/backup/part?areas=nonsense", 400)["error"]
    _, _, names = part(boss, "areas=recipes")
    assert len([name for name in names if name.startswith("images/")]) == len(images.SIZES)
    _, said, names = part(boss, "areas=recipes&pictures=0")
    assert names == ["part.json"] and not said["pictures"]


def test_recipes_come_back_as_they_were(boss, people):
    ana = people["ana"]
    rid = add(
        ana,
        "Rice pudding",
        3,
        servings=4,
        prep_min=5,
        notes="Stir well.",
        tags=["dessert"],
        source_url="https://a.test/pudding",
        author="Jo",
    )
    add(boss, "Stays")
    ana("POST", f"/api/recipes/{rid}/review", {"rating": 4, "comment": "Good"})
    boss("POST", f"/api/recipes/{rid}/favorite", {"on": True})
    before = boss.get(f"/api/recipes/{rid}")
    data, _, _ = part(boss, "areas=recipes")
    ana("DELETE", f"/api/recipes/{rid}")

    found = read(boss, data)
    assert found["areas"] == {"recipes": 2} and found["pictures"] and not found["everything"]
    job = finished(boss, boss("POST", "/api/backup/restore", {"areas": ["recipes"]})["id"])
    assert job["state"] == "done" and (job["changed"], job["failed"]) == (1, 0)
    assert job["note"] == "1 of 2 recipes put back, 1 were here already."
    after = boss.get(f"/api/recipes/{boss.get('/api/recipes?q=pudding')['recipes'][0]['id']}")
    same = (
        "title",
        "servings",
        "prep_min",
        "notes",
        "source_url",
        "author",
        "created_at",
        "owner",
        "visibility",
    )
    assert {name: after[name] for name in same} == {name: before[name] for name in same}
    assert after["ingredients"] == before["ingredients"] and after["steps"] == before["steps"]
    assert after["tags"] == before["tags"] and after["rating"] == 4 and after["favorite"]
    assert len(after["images"]) == 1
    assert boss.raw("GET", f"/img/{after['images'][0]}/full").content[:4] == b"RIFF"
    assert not list(config.DATA_DIR.glob("restore-*"))
    # Once more changes nothing
    assert put_back(boss, data, ["recipes"])["changed"] == 0


def test_replacing_what_is_here(boss):
    rid = add(boss, "Rice", notes="As it was")
    data, _, _ = part(boss, "areas=recipes")
    boss("PUT", f"/api/recipes/{rid}", {"title": "Rice", "ingredients": ["1 egg"], "notes": "Changed"})
    put_back(boss, data, ["recipes"])
    assert boss.get(f"/api/recipes/{rid}")["notes"] == "Changed"
    assert put_back(boss, data, ["recipes"], replace=True)["changed"] == 1
    assert boss.get(f"/api/recipes/{rid}")["notes"] == "As it was"
    assert boss.get(f"/api/recipes/{rid}/versions")["versions"][0]["data"]["notes"] == "Changed"


def test_a_household_recipe_goes_back_to_its_household(boss, people):
    home = boss("POST", "/api/households", {"name": "The Cooks"})["id"]
    rid = add(boss, "Family stew", visibility="household", household_id=home)
    data, _, _ = part(boss, f"areas=recipes&household={home}")
    boss("DELETE", f"/api/recipes/{rid}")
    put_back(boss, data, ["recipes"])
    assert "Family stew" not in titles(people["ana"]) and "Family stew" in titles(boss, f"household={home}")
    # Without the household it is nobody's but the owner's
    [again] = boss.get("/api/recipes?q=stew")["recipes"]
    boss("DELETE", f"/api/recipes/{again['id']}")
    boss("DELETE", f"/api/households/{home}")
    put_back(boss, data, ["recipes"])
    [again] = boss.get("/api/recipes?q=stew")["recipes"]
    assert again["visibility"] == "private" and "Family stew" not in titles(people["ana"])


def test_taking_recipes_out_of_a_backup_of_everything(boss, people, tmp_path):
    rid, secret = add(boss, "Gone soon", 4), add(people["ana"], "Ana's secret", visibility="private")
    whole = boss.raw("GET", "/api/backup").content
    boss("DELETE", f"/api/recipes/{rid}"), people["ana"]("DELETE", f"/api/recipes/{secret}")
    found = read(boss, whole)
    assert found["everything"] and found["areas"]["recipes"] == 1  # not the private one of somebody else
    assert put_back(boss, whole, ["recipes"])["changed"] == 1
    [again] = boss.get("/api/recipes?q=soon")["recipes"]
    assert again["image"] and "Ana's secret" not in titles(people["ana"])


def test_the_other_areas(boss):
    rid = add(boss, "Rice")
    number = boss("POST", "/api/collections", {"name": "Best"})["id"]
    boss("PATCH", f"/api/collections/{number}", {"add": [rid]})
    entry = {"day": "2030-01-02", "meal": "dinner", "recipe_id": rid}
    boss("POST", "/api/plan", {"entries": [entry]})
    with db.session() as con:
        hid = con.execute("SELECT household_id FROM users WHERE username='boss'").fetchone()[0]
        egg = con.execute("SELECT id FROM foods WHERE name='eggs'").fetchone()[0]
        con.execute("INSERT INTO pantry(household_id, food_id, qty) VALUES(?,?,6)", (hid, egg))
        shopping = con.execute(
            "INSERT INTO lists(household_id, owner_id, name) VALUES(?,1,'Party')", (hid,)
        ).lastrowid
        con.execute(
            "INSERT INTO list_items(list_id, name, food_id, sources) VALUES(?,?,?,?)",
            (shopping, "eggs", egg, json.dumps([{"id": rid, "title": "Rice"}])),
        )
    boss(
        "POST",
        "/api/names/food",
        {"name": "moon cheese", "tag": "", "aisle": "Dairy", "aliases": ["mooncheese"]},
    )
    boss("PUT", "/api/settings", {"site_name": "Before", "smtp_host": "mail.test", "smtp_password": "hush"})
    data, said, _ = part(boss, "areas=recipes,collections,kitchen,names,settings")
    assert b"hush" not in json.dumps(said).encode() and "smtp_password" not in said["areas"]["settings"]
    with db.session() as con:
        for table in ("collections", "plan", "pantry", "lists"):
            con.execute(f"DELETE FROM {table}")
        con.execute("DELETE FROM foods WHERE name='moon cheese'")
    boss("PUT", "/api/settings", {"site_name": "After", "smtp_host": "other.test", "smtp_password": "new"})
    job = put_back(boss, data, ["collections", "kitchen", "names", "settings"])
    assert job["state"] == "done" and "standard names" in job["note"]
    assert boss.get("/api/boot")["site_name"] == "Before"
    settings = boss.get("/api/settings")["settings"]
    assert (
        settings["smtp_host"] == "mail.test" and not settings["smtp_password_set"]
    )  # never for another server
    [best] = [one for one in boss.get("/api/collections")["collections"] if one["name"] == "Best"]
    assert titles(boss, f"collection={best['id']}") == {"Rice"}
    plan = boss.get("/api/plan?from=2030-01-01&to=2030-01-05")["entries"]
    assert [(one["recipe_id"], one["day"]) for one in plan] == [(rid, "2030-01-02")]
    with db.session() as con:
        assert con.execute("SELECT qty FROM pantry").fetchone()[0] == 6
        [item] = con.execute("SELECT i.* FROM list_items i JOIN lists l ON l.id=i.list_id").fetchall()
        assert item["food_id"] == egg and json.loads(item["sources"])[0]["id"] == rid
        assert con.execute("SELECT aisle FROM foods WHERE name='moon cheese'").fetchone()[0] == "Dairy"
    assert boss.get("/api/suggest?for=food&q=mooncheese")["names"] == ["moon cheese"]
    # Twice doesn't double anything
    put_back(boss, data, ["collections", "kitchen"])
    assert len(boss.get("/api/plan?from=2030-01-01&to=2030-01-05")["entries"]) == 1
    with db.session() as con:
        assert con.execute("SELECT COUNT(*) FROM lists").fetchone()[0] == 1
        con.execute("DELETE FROM collections"), con.execute("DELETE FROM plan")
        con.execute("DELETE FROM lists"), con.execute("DELETE FROM pantry")
    boss("PUT", "/api/settings", {"site_name": "Ladle", "smtp_host": ""})


def zipped(**files):
    """A zip as bytes."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, content in files.items():
            archive.writestr(name.replace("__", "."), content)
    return out.getvalue()


def test_files_that_are_something_else(boss):
    for data, words in (
        (b"hello", "isn't a backup"),
        (zipped(a__txt="x"), "isn't a backup of Ladle"),
        (zipped(part__json="{"), "damaged"),
        (zipped(part__json="[]"), "damaged"),
        (zipped(part__json=json.dumps({"ladle": 99, "areas": {}})), "newer Ladle"),
        (zipped(ladle__db=b"not a database" * 100), "damaged"),
        (zipped(part__json=json.dumps({"ladle": 1, "areas": {"names": 5}})), "damaged"),
    ):
        assert words in read(boss, data, 400)["error"], words
        assert not list(config.DATA_DIR.glob("restore-*"))
    assert "Send the backup" in boss("POST", "/api/backup/restore", {"areas": ["recipes"]}, 404)["error"]
    assert "Choose what" in boss("POST", "/api/backup/restore", {"areas": ["x"]}, 400)["error"]


def test_a_damaged_recipe_doesnt_stop_the_others(boss):
    add(boss, "Good one", 1)
    data, said, _ = part(boss, "areas=recipes")
    good = said["areas"]["recipes"][0]
    evil = {**good, "data": {**good["data"], "title": "Evil"}, "images": ["../../ladle", "x" * 12]}
    evil["created_at"] = "2020-01-01 00:00:00"
    said["areas"]["recipes"] = [{"data": {}}, {"nothing": 1}, evil]
    files = {"part__json": json.dumps(said), f"images/{'x' * 12}__full__webp": b"no picture"}
    job = put_back(boss, zipped(**files), ["recipes"])
    assert (job["changed"], job["failed"]) == (1, 2) and "2 couldn't be read" in job["note"]
    [there] = boss.get("/api/recipes?q=evil")["recipes"]
    assert not there["image"]


def test_a_picture_that_somebody_has_gets_another_name(boss):
    rid = add(boss, "Rice", 1)
    data, said, _ = part(boss, "areas=recipes")
    with db.session() as con:  # the recipe is gone, and its picture is now that of another one
        other = add(boss, "Other")
        con.execute("UPDATE images SET recipe_id=? WHERE recipe_id=?", (other, rid))
    boss("DELETE", f"/api/recipes/{rid}")
    put_back(boss, data, ["recipes"])
    [there] = boss.get("/api/recipes?q=rice")["recipes"][:1]
    mine, its = (boss.get(f"/api/recipes/{one}")["images"] for one in (other, there["id"]))
    assert mine and its and mine != its


def test_old_uploads_are_removed(boss):
    import os

    left = config.DATA_DIR / "restore-7.zip"
    left.write_bytes(b"x")
    os.utime(left, (1, 1))
    manage.housekeeping()
    assert not left.exists() and backups.FORMAT == 1


def test_own_nutrition_and_substitutes_come_back(boss):
    """What somebody corrected by hand is the one thing that no update can bring again, so a backup has to have it."""
    with db.session() as con:
        milk = con.execute("SELECT id FROM foods WHERE name='milk'").fetchone()[0]
        known = con.execute("SELECT seed FROM substitutes WHERE food_id=? AND seed<>''", (milk,)).fetchone()[
            0
        ]
        con.execute("UPDATE substitutes SET state='hidden' WHERE food_id=? AND seed=?", (milk, known))
        for table, more in (("food_facts", "source"), ("kind_facts", "words")):
            con.execute(
                f"INSERT OR REPLACE INTO {table}(food_id, {more}, calories) VALUES(?, 'skim', 35)", (milk,)
            )
    mine = {"food": "milk", "amount": "1 cup", "instead": "1 cup hemp milk", "note": "Nutty"}
    boss("POST", "/api/substitutes", mine)
    look = (
        "SELECT calories FROM food_facts WHERE food_id=?",
        "SELECT words, calories FROM kind_facts WHERE food_id=?",
        "SELECT seed, instead, note, amount, words, state FROM substitutes WHERE food_id=? ORDER BY seed, instead",
    )

    def now():
        """Everything about milk that somebody can change."""
        with db.session() as con:
            return [[tuple(row) for row in con.execute(question, (milk,))] for question in look]

    before = now()
    assert before[0] and before[1] and any("hemp" in row[1] for row in before[2])
    data, _, _ = part(boss, "areas=names")
    with db.session() as con:
        con.execute("DELETE FROM food_facts"), con.execute("DELETE FROM kind_facts")
        con.execute("DELETE FROM substitutes WHERE seed=''")
        con.execute("UPDATE substitutes SET state='' WHERE food_id=?", (milk,))
    assert now() != before
    for _ in range(2):  # twice doesn't double anything
        put_back(boss, data, ["names"])
        assert now() == before
    with db.session() as con:
        con.execute("DELETE FROM food_facts"), con.execute("DELETE FROM kind_facts")
        con.execute("DELETE FROM substitutes WHERE seed=''")
        con.execute("UPDATE substitutes SET state='' WHERE food_id=?", (milk,))


def test_a_shopping_list_is_replaced_only_when_asked(boss):
    """A list that was changed since the backup stays, unless somebody wants it as it was."""
    number = boss("POST", "/api/lists", {"name": "Market", "items": []})["id"]
    boss("POST", f"/api/lists/{number}/items", {"text": "3 apples"})
    data, _, _ = part(boss, "areas=kitchen")
    boss("POST", f"/api/lists/{number}/items", {"text": "soap"})
    names = lambda: {item["name"] for item in boss.get(f"/api/lists/{number}")["items"]}
    with_soap = names()
    assert len(with_soap) == 2
    put_back(boss, data, ["kitchen"])
    assert names() == with_soap
    put_back(boss, data, ["kitchen"], replace=True)
    assert names() == with_soap - {"soap"}
    boss("DELETE", f"/api/lists/{number}")
