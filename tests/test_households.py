"""Households: who is in which, recipes that only one of them can see, and searching by household."""

import re
import sqlite3

import pytest
from conftest import Client

from app import config, db, households, web


@pytest.fixture(scope="module")
def village(people, server):
    """Three people: Mia and Noa in the Smiths, Noa and Omar in the Joneses. Mia and Omar share nothing."""
    boss, who = people["admin"], {}
    for name in ("mia", "noa", "omar"):
        home = boss("POST", "/api/households", {"name": f"Home of {name}", "join": False})["id"]
        sent = {"username": name, "name": name.title(), "password": "password1", "household_id": home}
        uid = boss("POST", "/api/users", sent)["id"]
        who[name] = Client(server)
        who[name]("POST", "/api/login", {"username": name, "password": "password1"})
        who[f"{name}_id"] = uid
    who["smiths"] = who["mia"]("POST", "/api/households", {"name": "The Smiths"})["id"]
    who["joneses"] = who["omar"]("POST", "/api/households", {"name": "The Joneses"})["id"]
    who["mia"]("POST", f"/api/households/{who['smiths']}/people", {"login": "noa"})
    who["omar"]("POST", f"/api/households/{who['joneses']}/people", {"login": "NOA"})
    who["guest"], who["boss"] = people["guest"], boss
    yield who
    for name in ("mia", "noa", "omar"):
        boss("DELETE", f"/api/users/{who[f'{name}_id']}")


def web_addresses():
    """Every address of the server, as (path, methods)."""
    return [(route.path, set(route.methods or ())) for route in web.routes]


def recipe(who, title, visibility="household", household=None, **more):
    """Add a recipe with one ingredient. Returns its id."""
    sent = {
        "title": title,
        "ingredients": ["1 cup rice"],
        "steps": ["Cook."],
        "visibility": visibility,
        **more,
    }
    return who("POST", "/api/recipes", {**sent, "household_id": household})["id"]


def titles(who, query=""):
    """The titles that a search finds."""
    return {one["title"] for one in who.get(f"/api/recipes?limit=200&{query}")["recipes"]}


@pytest.fixture(scope="module")
def cooked(village):
    """One recipe for each household, one for everybody, and one that is private."""
    smith = recipe(village["mia"], "Smith stew", household=village["smiths"])
    jones = recipe(village["omar"], "Jones jam", household=village["joneses"])
    everybody = recipe(village["mia"], "Village bread", "public", village["smiths"])
    secret = recipe(village["mia"], "Mia's secret", "private", village["smiths"])
    yield {"smith": smith, "jones": jones, "public": everybody, "secret": secret}
    for who, ids in (("mia", [smith, everybody, secret]), ("omar", [jones])):
        village[who]("POST", "/api/recipes/bulk", {"ids": ids, "delete": True})


def test_somebody_in_two_households(village):
    said = village["noa"].get("/api/households")
    assert {one["name"] for one in said["households"]} == {"Home of noa", "The Smiths", "The Joneses"}
    smiths = next(one for one in said["households"] if one["name"] == "The Smiths")
    assert [person["name"] for person in smiths["people"]] == ["Mia", "Noa"] and not smiths["manager"]
    assert {one["name"] for one in village["omar"].get("/api/households")["households"]} == {
        "Home of omar",
        "The Joneses",
    }
    boot = village["noa"].get("/api/boot")
    assert len(boot["households"]) == 3 and boot["household_id"] == said["here"]


def test_who_sees_the_recipes_of_a_household(village, cooked):
    """Its people do. Nobody else, not even an admin, whichever way they try."""
    see = {name: titles(village[name]) for name in ("mia", "noa", "omar", "boss", "guest")}
    ours = {"Smith stew", "Jones jam", "Village bread", "Mia's secret"}
    assert see["mia"] & ours == {"Smith stew", "Village bread", "Mia's secret"}
    assert see["noa"] & ours == {"Smith stew", "Jones jam", "Village bread"}
    assert see["omar"] & ours == {"Jones jam", "Village bread"}
    assert see["boss"] & ours == see["guest"] & ours == {"Village bread"}
    rid = cooked["smith"]
    for name in ("omar", "boss", "guest"):
        who = village[name]
        who.get(f"/api/recipes/{rid}", 404)
        who.get(f"/api/recipes/{rid}/ingredients", 404)
        who.get(f"/api/recipes/{rid}/nutrition", 404)
        assert who.raw("GET", f"/api/recipes/{rid}/file?format=txt").status_code in (404, 405)
        assert "Smith stew" not in str(who.get("/api/suggest?for=search&q=smith"))
        assert "Smith stew" not in titles(who, "q=smith") | titles(who, "with=rice&subs=1")
    for name in ("omar", "boss"):
        who = village[name]
        for method, path, body in (
            ("PUT", "", {"title": "Mine now", "ingredients": ["1 egg"]}),
            ("DELETE", "", None),
            ("POST", "/copy", None),
            ("POST", "/share", {"on": True}),
            ("POST", "/favorite", {"on": True}),
            ("POST", "/review", {"rating": 5}),
            ("PUT", "/nutrition", {"use": "ingredients"}),
            ("GET", "/versions", None),
        ):
            who(method, f"/api/recipes/{rid}{path}", body, status=404)
        who("POST", "/api/recipes/bulk", {"ids": [rid], "visibility": "public"}, status=404)


def test_every_address_of_a_recipe_is_closed(village, cooked):
    """Whatever address there is with a recipe's number in it, others get the same answer as for one that isn't there."""
    rid, tried = cooked["smith"], 0
    for path, methods in web_addresses():
        if not path.startswith("/api/recipes/{id"):
            continue
        address = re.sub(r"\{id[^}]*\}", str(rid), re.sub(r"\{(?!id)[^}]*\}", "1", path))
        for method in methods - {"HEAD"}:
            for name in ("omar", "boss"):
                answer = village[name].raw(method, address)
                assert answer.status_code == 404, (method, path, name, answer.status_code)
                tried += 1
            assert village["guest"].raw(method, address).status_code in (401, 403, 404), (method, path)
    assert tried > 25
    # And those that take the number in what is sent
    for name in ("omar", "boss"):
        who, sent = village[name], {"ids": [rid], "format": "txt"}
        assert who.raw("POST", "/api/documents", sent).status_code == 404
        who("POST", "/api/plan", {"entries": [{"day": "2026-12-20", "recipe_id": rid}]}, status=404)
        who("POST", "/api/lists/preview", {"recipes": [{"id": rid}]}, status=404)
        everything = who.raw("GET", "/api/export").text
        assert "Smith stew" not in everything


def test_what_the_page_of_a_recipe_says(village, cooked):
    mine, noas = (village[name].get(f"/api/recipes/{cooked['smith']}") for name in ("mia", "noa"))
    assert mine["visibility"] == noas["visibility"] == "household"
    assert mine["household"] == {"id": village["smiths"], "name": "The Smiths"}
    assert mine["can_decide"] and noas["can_edit"] and not noas["can_decide"]
    assert "household_only" not in mine and "share_token" not in noas
    # The name of a household is for its people only, also on a recipe that everybody can read
    assert village["mia"].get(f"/api/recipes/{cooked['public']}")["household"]["name"] == "The Smiths"
    assert village["omar"].get(f"/api/recipes/{cooked['public']}")["household"] is None
    assert "Smiths" not in str(village["omar"].get("/api/recipes?limit=200"))
    assert "Smiths" not in str(village["guest"].get(f"/api/recipes/{cooked['public']}"))


def test_pictures_follow_the_recipe(village):
    import make

    files = {"file": ("a.jpg", make.sized_photo("3"), "image/jpeg")}
    image = village["mia"]("POST", "/api/images", files=files)["ids"][0]
    rid = recipe(village["mia"], "Pictured", household=village["smiths"], images=[image])
    code = lambda name: village[name].raw("GET", f"/img/{image}/card").status_code
    assert (code("mia"), code("noa"), code("omar"), code("boss"), code("guest")) == (200, 200, 404, 404, 404)
    village["mia"]("DELETE", f"/api/recipes/{rid}")


def test_searching_by_household(village, cooked):
    noa, ours = village["noa"], {"Smith stew", "Jones jam", "Village bread"}
    assert titles(noa, f"household={village['smiths']}") == {"Smith stew", "Village bread"}
    assert titles(noa, f"household={village['joneses']}") == {"Jones jam"}
    assert titles(noa, "household=public") & ours == {"Village bread"}
    assert titles(noa, f"household={village['smiths']}&q=stew") == {"Smith stew"}
    assert titles(noa, f"household={village['smiths']}&with=rice") == {"Smith stew", "Village bread"}
    # One that they aren't in gives nothing, so nobody can find out what is from where
    assert titles(village["omar"], f"household={village['smiths']}") == set()
    assert titles(noa, "household=nonsense") == set()
    row = next(one for one in noa.get("/api/recipes?q=smith")["recipes"])
    assert (row["visibility"], row["household"]) == ("household", "The Smiths")


def test_editing_together(village):
    """Everybody in the household can improve a recipe, but only who added it decides who sees it, or deletes it."""
    mia, noa = village["mia"], village["noa"]
    rid = recipe(mia, "Shared soup", household=village["smiths"])
    sent = {"title": "Shared soup, better", "ingredients": ["2 cups rice"], "visibility": "private"}
    noa("PUT", f"/api/recipes/{rid}", sent)
    assert mia.get(f"/api/recipes/{rid}")["title"] == "Shared soup, better"
    assert noa.get(f"/api/recipes/{rid}")["visibility"] == "household"  # and still there for both
    noa("DELETE", f"/api/recipes/{rid}", status=403)
    noa("POST", f"/api/recipes/{rid}/share", {"on": True}, status=403)
    noa("POST", "/api/recipes/bulk", {"ids": [rid], "visibility": "public"}, status=403)
    noa("POST", "/api/recipes/bulk", {"ids": [rid], "tag": "soup"})
    mia("DELETE", f"/api/recipes/{rid}")


def test_everything_in_an_import_for_a_household(village):
    """The choice holds for the household it was made for, even if the person has gone to another one meanwhile."""
    noa = village["noa"]
    noa("PUT", "/api/households/here", {"id": village["smiths"]})
    page = b"<html><body><h1>Batch buns</h1><h2>Ingredients</h2><ul><li>2 cups flour</li><li>1 cup milk</li></ul>"
    page += b"<h2>Method</h2><ol><li>Mix it.</li><li>Bake for 20 minutes.</li></ol></body></html>"
    items = noa.bring("buns.html", page, visibility="household", household_id=village["joneses"])
    made = next(iter(items.values()))["recipe_id"]
    assert noa.get(f"/api/recipes/{made}")["household"]["name"] == "The Joneses"
    village["omar"].get(f"/api/recipes/{made}")
    village["mia"].get(f"/api/recipes/{made}", 404)
    noa("DELETE", f"/api/recipes/{made}")


def test_changing_who_sees_a_recipe(village):
    noa, mia, omar = village["noa"], village["mia"], village["omar"]
    rid = recipe(noa, "Moving pie", household=village["smiths"])
    sees = lambda who: who.raw("GET", f"/api/recipes/{rid}").status_code == 200
    assert sees(mia) and not sees(omar)
    noa(
        "POST",
        "/api/recipes/bulk",
        {"ids": [rid], "visibility": "household", "household_id": village["joneses"]},
    )
    assert sees(omar) and not sees(mia)
    body = noa.get(f"/api/recipes/{rid}")
    lines = {"ingredients": [one["original"] for one in body["ingredients"]], "tags": []}
    noa(
        "PUT", f"/api/recipes/{rid}", {**body, **lines, "title": "Moved pie"}
    )  # nothing said about the household
    assert sees(omar) and not sees(mia)
    noa("POST", "/api/recipes/bulk", {"ids": [rid], "visibility": "members"})
    assert sees(mia) and sees(omar) and not sees(village["guest"])
    noa("POST", "/api/recipes/bulk", {"ids": [rid], "visibility": "private"})
    assert not sees(mia) and not sees(omar)
    # Not into a household that somebody isn't in
    wrong = {
        "title": "X",
        "ingredients": ["1 egg"],
        "visibility": "household",
        "household_id": village["smiths"],
    }
    omar("POST", "/api/recipes", wrong, status=400)
    noa("DELETE", f"/api/recipes/{rid}")


def test_switching_changes_the_calendar_lists_and_pantry(village):
    noa, mia, omar = village["noa"], village["mia"], village["omar"]
    for who, home in ((mia, "smiths"), (omar, "joneses"), (noa, "smiths")):
        who("PUT", "/api/households/here", {"id": village[home]})
    noa("POST", "/api/plan", {"entries": [{"day": "2026-12-24", "title": "Goose", "meal": "dinner"}]})
    noa("POST", "/api/lists", {"name": "For the goose"})
    days = lambda who: [one["title"] for one in who.get("/api/plan?from=2026-12-24&to=2026-12-24")["entries"]]
    lists = lambda who: [one["name"] for one in who.get("/api/lists")["lists"]]
    assert days(mia) == days(noa) == ["Goose"] and "For the goose" in lists(mia)
    assert days(omar) == [] and "For the goose" not in lists(omar)
    noa("PUT", "/api/households/here", {"id": village["joneses"]})
    assert days(noa) == [] and "For the goose" not in lists(noa)
    assert "Smith stew" in titles(noa)  # recipes of both can be seen from either
    new = noa(
        "POST", "/api/recipes", {"title": "Where am I", "ingredients": ["1 egg"], "visibility": "household"}
    )
    assert noa.get(f"/api/recipes/{new['id']}")["household"]["name"] == "The Joneses"
    noa("DELETE", f"/api/recipes/{new['id']}")
    omar("PUT", "/api/households/here", {"id": village["smiths"]}, status=404)


def test_a_plan_with_a_recipe_of_another_household(village, cooked):
    """Noa plans a Jones recipe on the calendar of the Smiths. Mia sees that something is planned, but not what."""
    noa, mia = village["noa"], village["mia"]
    noa("PUT", "/api/households/here", {"id": village["smiths"]})
    noa(
        "POST",
        "/api/plan",
        {"entries": [{"day": "2026-12-27", "recipe_id": cooked["jones"], "meal": "dinner"}]},
    )
    noa(
        "POST",
        "/api/plan",
        {"entries": [{"day": "2026-12-28", "recipe_id": cooked["smith"], "meal": "dinner"}]},
    )
    plan = lambda who: {
        one["day"]: one for one in who.get("/api/plan?from=2026-12-27&to=2026-12-28")["entries"]
    }
    assert plan(noa)["2026-12-27"]["title"] == "Jones jam"
    hidden = plan(mia)["2026-12-27"]
    assert hidden["title"] == "Private recipe" and hidden["recipe_id"] is None
    assert plan(mia)["2026-12-28"]["title"] == "Smith stew"
    token = noa("POST", "/api/plan/feed", {"on": True})["token"]
    feed = village["guest"].raw("GET", f"/calendar/{token}.ics").text
    assert "Smith stew" in feed and "Jones jam" not in feed
    noa("POST", "/api/plan/feed", {"on": False})


def test_managing(village):
    mia, noa, omar, smiths = village["mia"], village["noa"], village["omar"], village["smiths"]
    path = f"/api/households/{smiths}"
    noa("PATCH", path, {"name": "Noa's"}, status=403)
    omar("PATCH", path, {"name": "Omar's"}, status=404)
    omar("POST", f"{path}/people", {"login": "omar"}, status=404)
    noa("POST", f"{path}/people", {"login": "omar"}, status=403)
    mia("POST", f"{path}/people", {"login": "nobody-here"}, status=404)
    mia("POST", f"{path}/people", {"login": "noa"})  # twice does no harm
    mia("PATCH", path, {"name": "The Smith family"})
    assert "The Smith family" in str(noa.get("/api/households"))
    mia("PATCH", path, {"name": "The Smiths"})
    mia("PATCH", f"{path}/people/{village['noa_id']}", {"manager": True})
    noa("PATCH", path, {"name": "The Smiths"})
    mia("PATCH", f"{path}/people/{village['noa_id']}", {"manager": False})
    mia("PATCH", f"{path}/people/{village['mia_id']}", {"manager": False})  # somebody has to be
    people = next(one for one in mia.get("/api/households")["households"] if one["id"] == smiths)["people"]
    assert sum(person["manager"] for person in people) == 1
    mia("DELETE", path, status=400)


def test_leaving_and_being_taken_out(village, cooked):
    mia, noa, smiths = village["mia"], village["noa"], village["smiths"]
    rid = recipe(noa, "Noa's gift", household=smiths)
    noa("PUT", "/api/households/here", {"id": smiths})
    mia("DELETE", f"/api/households/{smiths}/people/{village['noa_id']}")
    noa.get(f"/api/recipes/{cooked['smith']}", 404)
    assert noa.get("/api/boot")["household_id"] != smiths
    assert noa.get(f"/api/recipes/{rid}")["household"] is None  # her own she still sees
    assert "Noa's gift" in titles(mia)  # and it stays with the household
    mia("POST", f"/api/households/{smiths}/people", {"login": "noa"})
    noa("DELETE", f"/api/households/{smiths}/people/{village['noa_id']}")  # leaving yourself
    noa("DELETE", f"/api/households/{smiths}/people/{village['noa_id']}", status=404)
    mia("POST", f"/api/households/{smiths}/people", {"login": "noa"})
    noa("DELETE", f"/api/recipes/{rid}")


def test_nobody_is_without_a_household(village):
    boss, mia = village["boss"], village["mia"]
    for one in mia.get("/api/households")["households"][1:]:
        mia("DELETE", f"/api/households/{one['id']}/people/{village['mia_id']}")
    last = mia.get("/api/households")["households"]
    assert len(last) == 1
    mia("DELETE", f"/api/households/{last[0]['id']}/people/{village['mia_id']}", status=400)
    boss("DELETE", f"/api/households/{last[0]['id']}/people/{village['mia_id']}")
    assert [one["name"] for one in mia.get("/api/households")["households"]] == ["Mia's household"]
    boss("POST", f"/api/households/{village['smiths']}/people", {"login": "mia", "manager": True})


def test_deleting_an_account_leaves_the_recipes_with_the_household(village, server):
    boss, mia = village["boss"], village["mia"]
    sent = {"username": "pim", "name": "Pim", "password": "password1", "household_id": village["smiths"]}
    uid = boss("POST", "/api/users", sent)["id"]
    pim = Client(server)
    pim("POST", "/api/login", {"username": "pim", "password": "password1"})
    ours, own = recipe(pim, "Pim's pancakes", household=village["smiths"]), recipe(
        pim, "Pim's own", "private"
    )
    boss("DELETE", f"/api/users/{uid}")
    assert mia.get(f"/api/recipes/{ours}")["visibility"] == "household"
    boss.get(f"/api/recipes/{ours}", 404)
    boss.get(f"/api/recipes/{own}", 404)
    with db.session() as con:
        assert not con.execute("SELECT 1 FROM recipes WHERE id=?", (own,)).fetchone()


def test_deleting_a_household_keeps_the_recipes_private(village):
    omar = village["omar"]
    new = omar("POST", "/api/households", {"name": "Boat"})["id"]
    rid = recipe(omar, "Boat bean", household=new)
    omar("DELETE", f"/api/households/{new}")
    assert omar.get(f"/api/recipes/{rid}")["visibility"] == "private"
    omar("DELETE", f"/api/recipes/{rid}")


def test_an_admin_puts_people_in_several(village):
    boss = village["boss"]
    wanted = [village["smiths"], village["joneses"]]
    boss("PATCH", f"/api/users/{village['omar_id']}", {"households": wanted})
    row = next(one for one in boss.get("/api/users")["users"] if one["id"] == village["omar_id"])
    assert row["households"] == sorted(wanted) and row["household_id"] in wanted
    boss("PATCH", f"/api/users/{village['omar_id']}", {"households": []}, status=400)
    boss("PATCH", f"/api/users/{village['omar_id']}", {"households": [village["joneses"]]})


def test_a_new_account_of_your_own_gets_its_own_household(people, server):
    """Somebody who signs up by themselves doesn't come into the kitchen of the people who were there first."""
    boss = people["admin"]
    boss("PUT", "/api/settings", {"open_registration": True})
    new = Client(server)
    new("POST", "/api/register", {"username": "quinn", "name": "Quinn", "password": "password1"})
    boss("PUT", "/api/settings", {"open_registration": False})
    boot = new.get("/api/boot")
    assert boot["household"] == "Quinn's household" and len(boot["households"]) == 1
    boss("DELETE", f"/api/users/{boot['user']['id']}")


def test_a_library_from_before(tmp_path, monkeypatch):
    """In 1.6 somebody was in one household. They still are, and every recipe belongs to it and is seen by the same people."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "old.db")
    db.init()
    con = sqlite3.connect(tmp_path / "old.db")
    con.executescript(
        """DROP TABLE members; DROP INDEX ix_recipes_household;
        ALTER TABLE recipes DROP COLUMN household_only; ALTER TABLE recipes DROP COLUMN household_id;
        INSERT INTO households(id, name) VALUES(2, 'Next door');
        INSERT INTO users(id, username, display_name, password, is_admin, household_id)
          VALUES(1,'a','A','x',1,1), (2,'b','B','x',0,1), (3,'c','C','x',0,2), (4,'d','D','x',0,2);
        INSERT INTO recipes(id, owner_id, title, visibility) VALUES(1,2,'One','private'), (2,3,'Two','public');"""
    )
    con.commit()
    con.close()
    db.init()
    with db.session() as con:
        rows = con.execute("SELECT household_id, user_id, manager FROM members ORDER BY user_id").fetchall()
        assert [tuple(row) for row in rows] == [(1, 1, 1), (1, 2, 0), (2, 3, 1), (2, 4, 0)]
        rows = con.execute(
            "SELECT household_id, household_only, visibility FROM recipes ORDER BY id"
        ).fetchall()
        assert [tuple(row) for row in rows] == [(1, 0, "private"), (2, 0, "public")]
        assert [one["name"] for one in households.of_person(con, 3)] == ["Next door"]
