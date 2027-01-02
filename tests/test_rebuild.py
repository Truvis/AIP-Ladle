"""The full rebuild under Settings, Tools: everything that is worked out comes back, and what people typed stays."""

import json
import sqlite3
import zipfile

import make
import pytest
from test_tools import add, boss, run  # noqa: F401  (boss is a fixture)

from app import config, db, images, manage, tools, upkeep


@pytest.fixture(autouse=True)
def only_these(boss):  # noqa: F811
    """Without what an earlier test left."""
    with db.session() as con:
        con.execute("DELETE FROM recipes")
        con.execute("DELETE FROM jobs")
    yield


def found(boss, words):  # noqa: F811
    """The titles that a search finds."""
    return sorted(one["title"] for one in boss.get(f"/api/recipes?q={words}")["recipes"])


def picture(boss):  # noqa: F811
    """Upload a picture and return its id."""
    return boss("POST", "/api/images", files={"file": ("a.jpg", make.photo(3))})["ids"][0]


def test_everything_comes_back(boss, people):  # noqa: F811
    one = picture(boss)
    rid = add(boss, "Salmon bowl", images=[one])
    theirs = add(people["ana"], "Secret salmon", visibility="private")
    before = {number: boss.get(f"/api/recipes/{rid}") for number in (rid,)}[rid]
    with db.session() as con:
        for table in ("recipe_tags", "nutrition"):
            con.execute(f"DELETE FROM {table}")
        con.execute("UPDATE ingredients SET food_id=NULL, name='', qty=NULL, unit=''")
        con.execute("DROP TABLE recipe_fts")
        con.execute("CREATE TABLE recipe_fts(title, description, ingredients, tags, notes)")
    images.path(one, "card").unlink()
    job = run(boss, "rebuild", full=True)
    assert (job["state"], job["done"], job["changed"], job["failed"]) == ("done", 2, 2, 0)
    assert (
        "2 recipes worked out again, 2 changed" in job["note"]
        and "1 small pictures made again" in job["note"]
    )
    after = boss.get(f"/api/recipes/{rid}")
    same = ("title", "ingredients", "steps", "tags", "facts", "notes", "servings", "updated_at")
    assert {name: after[name] for name in same} == {name: before[name] for name in same}
    assert found(boss, "salmon") == ["Salmon bowl"] and images.path(one, "card").exists()
    assert people["ana"].get(f"/api/recipes/{theirs}")["tags"]

    # The backup it made first has everything but the pictures, and can be downloaded by an admin only
    kept = boss.get("/api/backups")["before_rebuild"]
    with zipfile.ZipFile(config.BACKUP_DIR / kept["name"]) as archive:
        assert "ladle.db" in archive.namelist() and not any("webp" in name for name in archive.namelist())
    people["ana"].get(f"/api/backups/{kept['name']}", status=403)
    # Once more, and there is nothing left to do
    assert run(boss, "rebuild", full=True)["changed"] == 0


def test_one_broken_recipe_doesnt_stop_it(boss):  # noqa: F811
    """Not in the job, and not when the app starts, which would keep the site closed."""
    good, bad, last = add(boss, "Good"), add(boss, "Bad"), add(boss, "Last")
    with db.session() as con:
        con.execute("DELETE FROM recipe_tags")
        con.execute("UPDATE recipes SET steps='{broken' WHERE id=?", (bad,))
    job = run(boss, "rebuild", full=True)
    assert (job["state"], job["done"], job["changed"], job["failed"]) == ("done", 3, 2, 1)
    problems = boss.get(f"/api/tools/jobs/{job['id']}/problems")["problems"]
    assert [one["id"] for one in problems] == [bad]
    with db.session() as con:
        assert upkeep.rebuild(con)["failed"] == [bad]
        assert not upkeep.is_due(con)
        con.execute("DELETE FROM recipes WHERE id=?", (bad,))
    assert found(boss, "salmon") == ["Good", "Last"] and boss.get(f"/api/recipes/{good}")["tags"] and last


def test_learned_foods_are_read_by_the_rules_of_today(boss):  # noqa: F811
    """An older version may have taken something for a new food that the dictionary knows by now."""
    rid = add(
        boss, "Mac", ingredients=["1 cup vegan shredded cheddar", "2 tbsp moonroot", "1 cup starflower"]
    )
    with db.session() as con:
        tag = con.execute(
            "INSERT INTO tags(name, kind) VALUES('shredded vegan thing', 'ingredient')"
        ).lastrowid
        food = con.execute(
            "INSERT INTO foods(name, tag_id, needs_review) VALUES('vegan shredded cheddar', ?, 1)", (tag,)
        ).lastrowid
        con.execute(
            "INSERT OR REPLACE INTO aliases(key, scope, food_id, label) VALUES('vegan shredded cheddar', 'food', ?, 'x')",
            (food,),
        )
        moon = con.execute("SELECT id FROM foods WHERE name='moonroot'").fetchone()[0]
    upkeep_names = lambda: [line["food"] for line in boss.get(f"/api/recipes/{rid}")["ingredients"]]
    with db.session() as con:
        upkeep.reread(con, rid)
    assert upkeep_names()[0] == "vegan shredded cheddar"
    run(boss, "rebuild")
    assert upkeep_names() == ["vegan cheese", "moonroot", "starflower"]
    with db.session() as con:
        assert con.execute("SELECT id FROM foods WHERE name='moonroot'").fetchone()[0] == moon  # the same one
        assert not con.execute("SELECT 1 FROM foods WHERE id=?", (food,)).fetchone()
        assert not con.execute("SELECT 1 FROM tags WHERE id=?", (tag,)).fetchone()


def test_a_page_is_put_right_but_not_somebodys_own(boss):  # noqa: F811
    """What today's version does when a recipe is added is done for those that an older one added."""
    double = ["1 cup (120 g) flour", "2 eggs", "1 cup milk", "1 pinch salt"]
    body = {
        "ingredients": double * 2,
        "details": {"read_by": ["jsonld"]},
        "source_url": "https://example.com/a",
    }
    page = add(boss, "From a page", **body)
    changed = add(boss, "Changed by hand", **{**body, "source_url": "https://example.com/b"})
    recipe = boss.get(f"/api/recipes/{changed}")
    boss("PUT", f"/api/recipes/{changed}", {**recipe, "ingredients": double * 2, "tags": [], "notes": "Mine"})
    typed = add(boss, "Typed", ingredients=double * 2)
    count = lambda rid: len(boss.get(f"/api/recipes/{rid}")["ingredients"])
    assert run(boss, "rebuild")["changed"] >= 1
    assert (count(page), count(changed), count(typed)) == (4, 8, 8)
    version = boss.get(f"/api/recipes/{page}/versions")["versions"][0]
    assert version["why"] == "Put right what its page had wrong"


def test_an_update_with_many_recipes_runs_in_the_background(boss, monkeypatch):  # noqa: F811
    add(boss, "One")
    add(boss, "Two")
    due = lambda con: con.execute("UPDATE settings SET value='1' WHERE key='data_version'")
    with db.session() as con:
        due(con)
        tools.after_update(con)
        assert not upkeep.is_due(con)  # few are done right away
    monkeypatch.setattr(tools, "AT_ONCE", 1)
    with db.session() as con:
        due(con)
        con.execute(
            "INSERT INTO jobs(kind, options, position) VALUES('rebuild', ?, 5)", (json.dumps({"version": 1}),)
        )
        tools.after_update(con)  # the one that an older version began is of no use
        tools.after_update(con)  # as after a restart in the middle
        states = [tuple(row) for row in con.execute("SELECT state, position FROM jobs ORDER BY id")]
        assert states == [("stopped", 5), ("running", 0)]
        jid = con.execute("SELECT MAX(id) FROM jobs").fetchone()[0]
    for _ in range(200):
        if (job := boss.get(f"/api/tools/jobs/{jid}"))["state"] != "running":
            break
        __import__("time").sleep(0.05)
    assert (job["state"], job["done"]) == ("done", 2)
    with db.session() as con:
        assert not upkeep.is_due(con)


def test_who_may(boss, people):  # noqa: F811
    for path in ("/api/tools/jobs",):
        people["ana"]("POST", path, {"kind": "rebuild", "full": True}, status=403)
    assert manage.BEFORE_REBUILD not in str(people["ana"].get("/api/tools", status=403))


def test_a_full_disk_stops_it_instead_of_failing_every_recipe(boss, monkeypatch):  # noqa: F811
    """Nothing is marked as done then, so it begins again after there is room."""
    rids, tries = [add(boss, f"Soup {number}") for number in range(5)], []

    def full(*_):
        """What SQLite says when there is no room."""
        tries.append(1)
        raise sqlite3.OperationalError("database or disk is full")

    with monkeypatch.context() as broken:
        broken.setattr(upkeep, "reread", full)
        job = run(boss, "rebuild", full=True)
        assert (job["state"], job["failed"], len(tries)) == ("failed", 0, 1)
    assert boss.get(f"/api/recipes/{rids[0]}")["tags"]
    assert run(boss, "rebuild", full=True)["state"] == "done"


def test_loose_ends_are_cleared(boss):  # noqa: F811
    """Rows of a recipe that was taken out of the file with another program."""
    gone, kept = add(boss, "Gone"), add(boss, "Kept")
    boss("POST", f"/api/recipes/{gone}/review", {"rating": 4, "comment": "Good"})
    con = sqlite3.connect(config.DB_PATH)  # which doesn't look after such links unless it is told to
    with con:
        con.execute("DELETE FROM recipes WHERE id=?", (gone,))
        con.execute("UPDATE ingredients SET food_id=987654 WHERE recipe_id=?", (kept,))
    con.close()
    job = run(boss, "rebuild", full=True)
    assert "loose ends" in job["note"] and "damaged" not in job["note"]
    with db.session() as con:
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    assert boss.get(f"/api/recipes/{kept}")["ingredients"][0]["food"]
