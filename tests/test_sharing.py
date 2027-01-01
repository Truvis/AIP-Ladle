"""Collections that are shared: with people, with households, and with a secret link. See collecting.py.

The important part is what sharing does not do: it never passes on somebody else's private recipe, and never lets
anybody change a recipe that they can only read.
"""

import itertools
import sqlite3

import pytest

import make
from app import auth, config, db
from conftest import Client

SOUP = {"ingredients": ["2 onions", "1 l broth"], "steps": ["Cook it."], "servings": 4}


class Person:
    """Somebody with a browser. Answers are given as they come, refusals too."""

    def __init__(self, client):
        self.raw, self.upload = client.raw, client.upload

    def get(self, path):
        return self.raw("GET", path)

    def post(self, path, body=None):
        return self.raw("POST", path, body)

    def put(self, path, body):
        return self.raw("PUT", path, body)

    def patch(self, path, body):
        return self.raw("PATCH", path, body)

    def delete(self, path):
        return self.raw("DELETE", path)


@pytest.fixture
def admin(people):
    """The admin of the site."""
    return Person(people["admin"])


@pytest.fixture
def four(server, admin):
    """Kim has a home, Lee and Max share another one, and Zoe is alone. Returns their clients and the ids of the homes."""
    auth.forget_failures()
    people, homes = {}, {}
    for name in ("kim", "lee", "zoe"):
        made = admin.post("/api/households", {"name": f"{name.title()}'s place", "join": False}).json()["id"]
        homes[name] = made
    homes["max"] = homes["lee"]
    accounts = {}
    for name, home in homes.items():
        account = {"username": name, "name": name.title(), "password": "password1", "household_id": home}
        accounts[name] = admin.post("/api/users", account).json()["id"]
        people[name] = Person(Client(server))
        assert people[name].post("/api/login", {"username": name, "password": "password1"}).status_code == 200
    yield people, homes
    for account in accounts.values():
        admin.delete(f"/api/users/{account}")
    for home in set(homes.values()):
        admin.delete(f"/api/households/{home}")
    for one in admin.get("/api/collections").json()["collections"]:
        admin.delete(f"/api/collections/{one['id']}")


def add(client, title, visibility="private", **more):
    """Save a recipe and return its id."""
    answer = client.post("/api/recipes", {**SOUP, "title": title, "visibility": visibility, **more})
    assert answer.status_code == 200, answer.text
    return answer.json()["id"]


def collect(client, name, *ids, **more):
    """Make a collection with recipes and return its id."""
    return client.post("/api/collections", {"name": name, "add": list(ids), **more}).json()["id"]


def sees(client, rid):
    """Whether somebody can read a recipe. Every way to it has to agree."""
    page = client.get(f"/api/recipes/{rid}").status_code == 200
    listed = rid in {one["id"] for one in client.get("/api/recipes?limit=200").json()["recipes"]}
    book = client.get(f"/api/recipes/{rid}/document?format=txt").status_code == 200
    assert page == listed == book
    return page


def test_a_private_recipe_goes_with_the_collection(four):
    (kim, lee, zoe, maxi), homes = (four[0][name] for name in ("kim", "lee", "zoe", "max")), four[1]
    rid = add(kim, "Kim's secret soup")
    cid = collect(kim, "For friends", rid)
    assert [sees(one, rid) for one in (kim, lee, maxi, zoe)] == [True, False, False, False]

    share = kim.post(f"/api/collections/{cid}/shares", {"login": "zoe"}).json()["id"]
    assert [sees(one, rid) for one in (kim, lee, maxi, zoe)] == [True, False, False, True]
    found = zoe.get("/api/collections").json()["collections"]
    assert [(one["name"], one["mine"], one["shared"], one["can_edit"], one["count"]) for one in found] == [
        ("For friends", False, True, False, 1)
    ]
    assert zoe.get(f"/api/recipes?collection={cid}").json()["total"] == 1

    kim.post(f"/api/collections/{cid}/shares", {"login": "lee", "household_id": homes["lee"]})
    assert [sees(one, rid) for one in (kim, lee, maxi, zoe)] == [True, True, True, True]
    kim.delete(f"/api/collections/{cid}/shares/{share}")
    assert [sees(one, rid) for one in (kim, lee, maxi, zoe)] == [True, True, True, False]
    kim.delete(f"/api/collections/{cid}")
    assert [sees(one, rid) for one in (kim, lee, maxi, zoe)] == [True, False, False, False]


def test_to_see_it_is_not_to_change_it(four, admin):
    people, homes = four
    kim, zoe = people["kim"], people["zoe"]
    private, home = add(kim, "Private"), add(kim, "For our home", "household")
    cid = collect(kim, "Both", private, home)
    for login in ("zoe", "boss"):
        kim.post(f"/api/collections/{cid}/shares", {"login": login, "edit": True})
    for client, rid in itertools.product((zoe, admin), (private, home)):
        recipe = client.get(f"/api/recipes/{rid}").json()
        assert (recipe["visibility"], recipe["can_edit"], recipe["can_decide"]) == ("shared", False, False)
        assert recipe["household"] is None and "share_token" not in recipe
        row = next(one for one in client.get("/api/recipes").json()["recipes"] if one["id"] == rid)
        assert (row["visibility"], row["household"], row["mine"]) == ("shared", None, 0)
        for method, path, body in (
            ("PUT", f"/api/recipes/{rid}", {**SOUP, "title": "Mine now"}),
            ("DELETE", f"/api/recipes/{rid}", None),
            ("POST", f"/api/recipes/{rid}/share", {"on": True}),
            ("POST", "/api/recipes/bulk", {"ids": [rid], "tag": "dinner"}),
            ("POST", "/api/recipes/bulk", {"ids": [rid], "visibility": "public"}),
            ("PUT", f"/api/recipes/{rid}/nutrition", {"use": "ingredients"}),
            ("GET", f"/api/recipes/{rid}/versions", None),
        ):
            assert client.raw(method, path, body).status_code == 403, (method, path)
    assert kim.get(f"/api/recipes/{private}").json()["title"] == "Private"
    # What an admin does to the whole library leaves these alone as well
    with db.session() as con:
        con.execute("UPDATE recipes SET servings=NULL WHERE id=?", (private,))
    found = admin.get("/api/recipes?gap=no_servings&limit=200").json()
    assert private not in {one["id"] for one in found["recipes"]}
    assert admin.get("/api/tools").json()["counts"]["no_servings"] == found["total"]
    assert zoe.post(f"/api/recipes/{private}/copy").status_code == 200  # a copy of their own is fine


def test_nobody_gives_away_what_is_not_theirs(four, admin):
    people, homes = four
    kim, lee, zoe, maxi = (people[name] for name in ("kim", "lee", "zoe", "max"))
    of_lee = add(lee, "Lee's, for the home", "household")
    cid = collect(maxi, "Best of our home", of_lee)  # Max sees it, because it is their home
    maxi.post(f"/api/collections/{cid}/shares", {"login": "zoe"})
    assert not sees(zoe, of_lee)
    assert zoe.get("/api/collections").json()["collections"][0]["count"] == 0
    assert maxi.get(f"/api/collections/{cid}/shares").json()["held_back"] == 1
    token = maxi.post(f"/api/collections/{cid}/link", {"on": True}).json()["token"]
    assert zoe.get(f"/api/shared-collections/{token}").json()["recipes"] == []
    assert zoe.get(f"/api/shared-collections/{token}/recipes/{of_lee}").status_code == 404
    # Lee can: by putting it in, once they may
    maxi.post(f"/api/collections/{cid}/shares", {"login": "lee", "edit": True})
    lee.patch(f"/api/collections/{cid}", {"add": [of_lee]})
    assert sees(zoe, of_lee)
    # and it is over when Lee no longer belongs to it
    share = next(
        one for one in maxi.get(f"/api/collections/{cid}/shares").json()["shares"] if one["name"] == "Lee"
    )
    maxi.delete(f"/api/collections/{cid}/shares/{share['id']}")
    assert not sees(zoe, of_lee) and sees(maxi, of_lee)


def test_adding_together(four):
    people, _ = four
    kim, zoe, lee = people["kim"], people["zoe"], people["lee"]
    kims, zoes = add(kim, "Kim's"), add(zoe, "Zoe's")
    cid = collect(kim, "Potluck", kims)
    share = kim.post(f"/api/collections/{cid}/shares", {"login": "zoe"}).json()["id"]
    assert zoe.patch(f"/api/collections/{cid}", {"add": [zoes]}).status_code == 403
    kim.patch(f"/api/collections/{cid}/shares/{share}", {"edit": True})
    assert zoe.patch(f"/api/collections/{cid}", {"add": [zoes]}).status_code == 200
    assert sees(kim, zoes) and not sees(lee, zoes)
    for change in ({"name": "Mine"}, {"visibility": "public"}, {"description": "x"}):
        assert zoe.patch(f"/api/collections/{cid}", change).status_code == 403
    assert zoe.delete(f"/api/collections/{cid}").status_code == 403
    for path in ("shares", "link"):
        assert (
            zoe.raw("POST", f"/api/collections/{cid}/{path}", {"login": "lee", "on": True}).status_code == 403
        )
    assert zoe.get(f"/api/collections/{cid}/shares").status_code == 403
    # Only looking again: Zoe can still take her own out, but not Kim's
    kim.patch(f"/api/collections/{cid}/shares/{share}", {"edit": False})
    zoe.patch(f"/api/collections/{cid}", {"remove": [kims, zoes]})
    assert not sees(kim, zoes) and kim.get(f"/api/recipes?collection={cid}").json()["total"] == 1
    assert lee.patch(f"/api/collections/{cid}", {"remove": [kims]}).status_code == 404  # never heard of it


def test_taking_it_off_the_list(four, admin):
    people, homes = four
    kim, lee, zoe, maxi = (people[name] for name in ("kim", "lee", "zoe", "max"))
    cid = collect(kim, "Cookies")
    kim.post(f"/api/collections/{cid}/shares", {"login": "zoe"})
    kim.post(f"/api/collections/{cid}/shares", {"login": "lee", "household_id": homes["lee"]})
    assert zoe.post(f"/api/collections/{cid}/leave").status_code == 200
    assert zoe.get("/api/collections").json()["collections"] == []
    assert maxi.post(f"/api/collections/{cid}/leave").status_code == 403  # the home's, and Lee manages that
    assert len(maxi.get("/api/collections").json()["collections"]) == 1
    assert lee.post(f"/api/collections/{cid}/leave").status_code == 200
    assert maxi.get("/api/collections").json()["collections"] == []
    # Whoever leaves the home loses what was shared with it
    kim.post(f"/api/collections/{cid}/shares", {"login": "lee", "household_id": homes["lee"]})
    user = next(one for one in admin.get("/api/users").json()["users"] if one["username"] == "max")["id"]
    admin.patch(f"/api/users/{user}", {"households": [homes["zoe"]]})
    assert maxi.get("/api/collections").json()["collections"] == []


def test_finding_people(four, admin):
    people, homes = four
    kim = people["kim"]
    assert kim.post("/api/people/find", {"login": "zoe"}).json() == {
        "name": "Zoe",
        "homes": [{"id": homes["zoe"], "name": "Zoe's place"}],
    }
    assert kim.post("/api/people/find", {"login": "zo"}).status_code == 404
    assert kim.post("/api/people/find", {"login": "kim"}).status_code == 400
    cid = collect(kim, "Mine")
    assert kim.post(f"/api/collections/{cid}/shares", {}).status_code == 400
    # Only homes of oneself or of whoever was named, and any for an admin
    assert kim.post(f"/api/collections/{cid}/shares", {"household_id": homes["lee"]}).status_code == 400
    bad = {"login": "zoe", "household_id": homes["lee"]}
    assert kim.post(f"/api/collections/{cid}/shares", bad).status_code == 400
    assert kim.post(f"/api/collections/{cid}/shares", {"household_id": homes["kim"]}).status_code == 200
    of_admin = collect(admin, "Everybody")
    assert (
        admin.post(f"/api/collections/{of_admin}/shares", {"household_id": homes["lee"]}).status_code == 200
    )
    assert admin.post(f"/api/collections/{of_admin}/shares", {"household_id": 999}).status_code == 400
    # Twice is once, with what was said last
    kim.post(f"/api/collections/{cid}/shares", {"login": "zoe"})
    kim.post(f"/api/collections/{cid}/shares", {"login": "zoe", "edit": True})
    shares = kim.get(f"/api/collections/{cid}/shares").json()["shares"]
    assert [(one["name"], one["kind"], one["can_edit"]) for one in shares] == [
        ("Kim's place", "home", 0),
        ("Zoe", "person", 1),
    ]
    for _ in range(40):
        last = kim.post("/api/people/find", {"login": "nobody"})
    assert last.status_code == 429


def test_the_secret_link(server, four, admin):
    people, _ = four
    kim, visitor = people["kim"], Person(Client(server))
    picture = kim.raw("POST", "/api/images", files={"file": make.photo(7)}).json()["ids"][0]
    private = add(kim, "Private", images=[picture])
    public, other = add(admin, "Public", "public"), add(people["zoe"], "Members only", "members")
    cid = collect(kim, "Holidays", private, public, other)
    token = kim.post(f"/api/collections/{cid}/link", {"on": True}).json()["token"]
    page = visitor.get(f"/api/shared-collections/{token}").json()
    assert [one["title"] for one in page["recipes"]] == ["Private", "Public"] and page["owner"] == "Kim"
    assert "id" not in page and "share_token" not in page
    base = f"/api/shared-collections/{token}/recipes"
    recipe = visitor.get(f"{base}/{private}").json()
    assert recipe["title"] == "Private" and "share_token" not in recipe and not recipe["can_edit"]
    assert visitor.get(f"{base}/{private}/ingredients").status_code == 200
    assert visitor.get(f"{base}/{private}/document?format=pdf").content[:4] == b"%PDF"
    for path in ("", "/ingredients", "/document"):
        assert visitor.get(f"{base}/{other}{path}").status_code == 404
    assert visitor.get(f"/api/recipes/{private}").status_code == 404
    assert visitor.get(f"/img/{picture}/card").status_code == 200
    # Without public browsing, the link only shows what Kim added
    admin.put("/api/settings", {"public_browsing": False})
    assert [one["title"] for one in visitor.get(f"/api/shared-collections/{token}").json()["recipes"]] == [
        "Private"
    ]
    admin.put("/api/settings", {"public_browsing": True})
    kim.post(f"/api/collections/{cid}/link", {"on": False})
    for path in (
        "",
        f"/recipes/{private}",
        f"/recipes/{private}/ingredients",
        f"/recipes/{private}/document",
    ):
        assert visitor.get(f"/api/shared-collections/{token}{path}").status_code == 404
    assert visitor.get(f"/img/{picture}/card").status_code == 404
    assert kim.post(f"/api/collections/{cid}/link", {"on": True}).json()["token"] != token


def test_the_calendar_and_lists_of_a_home(four):
    """What is shared with a whole home can be named on its calendar. What is shared with one of them can't."""
    people, homes = four
    kim, lee, maxi = people["kim"], people["lee"], people["max"]
    for_lee, for_home = add(kim, "Only Lee"), add(kim, "Whole home")
    one, other = collect(kim, "A", for_lee), collect(kim, "B", for_home)
    kim.post(f"/api/collections/{one}/shares", {"login": "lee"})
    kim.post(f"/api/collections/{other}/shares", {"login": "lee", "household_id": homes["lee"]})
    entries = [{"day": "2027-02-01", "recipe_id": rid} for rid in (for_lee, for_home)]
    lee.post("/api/plan", {"entries": entries})
    titles = lambda who: [
        entry["title"] for entry in who.get("/api/plan?from=2027-02-01&to=2027-02-01").json()["entries"]
    ]
    assert titles(lee) == ["Only Lee", "Whole home"] and titles(maxi) == ["Private recipe", "Whole home"]
    items = lee.post("/api/lists/preview", {"recipes": [{"id": for_lee}, {"id": for_home}]}).json()["items"]
    assert {source["title"] for source in items[0]["sources"]} == {"", "Whole home"}
    # Deleting them leaves the name only where everybody knew it
    kim.delete(f"/api/recipes/{for_lee}")
    kim.delete(f"/api/recipes/{for_home}")
    assert titles(maxi) == ["Deleted recipe", "Whole home"]


def test_a_collection_from_an_older_version(admin):
    """Until 1.12 nobody wrote down who put a recipe in. It was always whoever made the collection."""
    rid = add(admin, "Old")
    cid = collect(admin, "From before", rid)
    with db.session() as con:
        con.execute("DROP INDEX ix_cr_recipe")
        con.execute("ALTER TABLE collection_recipes RENAME TO newer")
        con.execute(
            "CREATE TABLE collection_recipes(collection_id INTEGER, recipe_id INTEGER, PRIMARY KEY(collection_id, recipe_id))"
        )
        con.execute("INSERT INTO collection_recipes SELECT collection_id, recipe_id FROM newer")
        con.execute("DROP TABLE newer")
        db.upgrade(con)
    con = sqlite3.connect(config.DB_PATH)
    assert con.execute(
        "SELECT added_by FROM collection_recipes WHERE collection_id=?", (cid,)
    ).fetchone() == (1,)
    con.close()


def test_a_link_shows_only_what_its_owner_put_in(server, four):
    """Max lives with Lee, so he can see a recipe of their household. He can't publish it with a link that Lee made."""
    people, homes = four
    lee, maxi, guest = people["lee"], people["max"], Person(Client(server))
    rid = add(lee, "A family secret", "household")
    assert sees(maxi, rid) and not sees(people["kim"], rid)
    cid = collect(lee, "For the neighbors")
    lee.post(f"/api/collections/{cid}/shares", {"login": "max", "edit": True})
    token = lee.post(f"/api/collections/{cid}/link", {"on": True}).json()["token"]
    assert maxi.patch(f"/api/collections/{cid}", {"add": [rid]}).status_code == 200
    address = f"/api/shared-collections/{token}"
    assert guest.get(address).json()["recipes"] == []
    assert guest.get(f"{address}/recipes/{rid}").status_code == 404
    lee.patch(f"/api/collections/{cid}", {"add": [rid]})  # now it is Lee who passes it on
    assert [one["id"] for one in guest.get(address).json()["recipes"]] == [rid]
    assert guest.get(f"{address}/recipes/{rid}").status_code == 200


def test_a_word_that_means_nothing_never_makes_a_recipe_public(four):
    """A program that sends "secret" gets told, instead of a recipe that everybody can read."""
    kim = four[0]["kim"]
    answer = kim.post("/api/recipes", {**SOUP, "title": "Typo", "visibility": "secret"})
    assert answer.status_code == 400 and "private" in answer.json()["error"]


def test_everybody_and_every_kind_of_recipe(server, four, admin):
    """Each way a recipe can be kept, each way it can be shared, and everybody who may or may not get at it.

    A table instead of a story: 6 people, 4 kinds of recipe and 4 ways of sharing. What somebody may do is worked out here from
    the rules in words, and compared with what the site lets them do at every address that reads or changes a recipe.
    """
    people, homes = four
    guest = Person(Client(server))
    everybody = {**people, "admin": admin, "guest": guest}
    shared_with = {
        "nobody": None,
        "zoe": {"login": "zoe"},
        "lee's home": {"login": "lee", "household_id": homes["lee"]},
    }
    shared_with["zoe, to change"] = {"login": "zoe", "edit": True}
    wrong = []
    for kind, (way, share) in itertools.product(
        ("private", "household", "members", "public"), shared_with.items()
    ):
        rid = add(people["kim"], f"{kind} for {way}", kind)
        cid = collect(people["kim"], way, rid)
        if share:
            assert people["kim"].post(f"/api/collections/{cid}/shares", share).status_code == 200
        gets_it = {"zoe"} if way.startswith("zoe") else {"lee", "max"} if share else set()
        for name, one in everybody.items():
            # Admins look after what everybody can see. What is private or for a household stays hidden from them too.
            signed_in, is_open = name != "guest", kind in ("members", "public")
            may_read = (
                name == "kim" or kind == "public" or (kind == "members" and signed_in) or name in gets_it
            )
            may_change = name == "kim" or (name == "admin" and is_open)
            edited = {**SOUP, "title": f"{kind} for {way}", "visibility": kind}
            tried = {
                "read": (one.get(f"/api/recipes/{rid}"), may_read),
                "print": (one.get(f"/api/recipes/{rid}/document?format=txt"), may_read),
                "nutrition": (one.get(f"/api/recipes/{rid}/nutrition"), may_read),
                "substitutes": (one.get(f"/api/recipes/{rid}/ingredients"), may_read),
                "copy": (one.post(f"/api/recipes/{rid}/copy"), may_read and signed_in),
                "favorite": (one.post(f"/api/recipes/{rid}/favorite", {"on": True}), may_read and signed_in),
                "review": (one.post(f"/api/recipes/{rid}/review", {"rating": 5}), may_read and signed_in),
                "versions": (one.get(f"/api/recipes/{rid}/versions"), may_change),
                "change": (one.put(f"/api/recipes/{rid}", edited), may_change),
                "link": (one.post(f"/api/recipes/{rid}/share", {"on": True}), may_change),
                "nutrition by hand": (
                    one.raw("PUT", f"/api/recipes/{rid}/nutrition", {"use": "site"}),
                    may_change,
                ),
                "bulk": (one.post("/api/recipes/bulk", {"ids": [rid], "tag": "soup"}), may_change),
            }
            for what, (answer, allowed) in tried.items():
                if (answer.status_code in (200, 400)) != allowed:
                    wrong.append(f"{name} {what} a {kind} recipe shared with {way}: {answer.status_code}")
            if not may_read and "Cook it" in "".join(answer.text for answer, _ in tried.values()):
                wrong.append(f"{name} got the text of a {kind} recipe shared with {way}")
        for name, one in everybody.items():
            if name == "kim" or (name == "admin" and kind in ("members", "public")):
                continue
            if one.delete(f"/api/recipes/{rid}").status_code == 200:
                wrong.append(f"{name} deleted a {kind} recipe shared with {way}")
        assert people["kim"].delete(f"/api/recipes/{rid}").status_code == 200
    assert not wrong, "\n".join(wrong)
