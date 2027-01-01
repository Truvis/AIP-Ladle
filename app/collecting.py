"""Collections: groups of recipes that belong together, such as holiday baking.

A collection belongs to whoever made it. It can be only for them, for everybody, or shared with single people and with whole
households, who can then look at it or also put recipes in and take them out. A secret link opens it for people without an
account.

Sharing a collection passes on the recipes that its people put in themselves, private ones included: that is what sharing it
is for. It never passes on somebody else's private recipe, and being able to see a recipe this way doesn't let anybody
change it. The rule is in recipes.shared_with().
"""

import secrets

from . import auth, households, mail
from .recipes import IN_IT, by_link_too, full, get_visible, visible
from .web import Fail, as_id, route

MOST_SHARES = 100  # people and households that one collection is shared with

# --- who may do what -----------------------------------------------------------------------------


def opens(ctx):
    """An SQL condition for the collections "c" that this visitor can open."""
    return f"(c.visibility='public' OR {IN_IT.format(int(ctx.uid))})" if ctx.user else "c.visibility='public'"


def _changes(ctx):
    """An SQL condition for the collections "c" that this person can put recipes in."""
    me = int(ctx.uid or 0)
    return (
        f"(c.owner_id={me} OR EXISTS(SELECT 1 FROM collection_shares s WHERE s.collection_id=c.id AND s.can_edit=1 AND "
        f"(s.user_id={me} OR s.household_id IN (SELECT m.household_id FROM members m WHERE m.user_id={me}))))"
    )


def may_add_to(ctx, collection_id):
    """Whether this person can put recipes in a collection."""
    return bool(
        ctx.one(f"SELECT 1 FROM collections c WHERE c.id=? AND {_changes(ctx)}", as_id(collection_id))
    )


def _own(ctx):
    """The collection in the address, if it is this person's."""
    found = ctx.one("SELECT * FROM collections WHERE id=? AND owner_id=?", ctx.path["id"], ctx.uid)
    if not found:
        raise Fail("Only the person who made this collection can change it.", 403)
    return found


def put_in(ctx, collection_id, rid):
    """Put a recipe in a collection. Who did that is kept, because it decides whether a private one is passed on."""
    ctx.con.execute(
        "INSERT INTO collection_recipes(collection_id, recipe_id, added_by) VALUES(?,?,?) ON CONFLICT DO UPDATE SET "
        "added_by=CASE WHEN excluded.added_by=(SELECT owner_id FROM recipes WHERE id=excluded.recipe_id) "
        "THEN excluded.added_by ELSE added_by END",
        (collection_id, rid, ctx.uid),
    )


# --- collections ---------------------------------------------------------------------------------


@route("/api/collections")
def collections(ctx):
    """Your own collections, those shared with you and everyone's public ones, with a count and up to three pictures of each.

    Counts and pictures only cover recipes this visitor may see. With ?recipe=12, "has" says whether that one is in it.
    "can_edit" is whether you can put recipes in. For your own, "shares" is the number of people and households that it is
    shared with, and "link" whether it has a secret link. For others', "shared" is whether it was shared with you.
    """
    if not ctx.user and not ctx.settings["public_browsing"]:
        raise Fail("Sign in to do that.", 401)
    me = ctx.uid or 0
    found = ctx.all(
        f"""SELECT c.id, c.name, c.description, c.visibility, c.owner_id=? AS mine, u.display_name AS owner,
        {_changes(ctx)} AS can_edit, (c.owner_id<>? AND {IN_IT.format(int(me))}) AS shared,
        CASE WHEN c.owner_id=? THEN (SELECT COUNT(*) FROM collection_shares s WHERE s.collection_id=c.id) ELSE 0 END AS shares,
        (c.owner_id=? AND c.share_token IS NOT NULL) AS link,
        (SELECT COUNT(*) FROM collection_recipes cr JOIN recipes r ON r.id=cr.recipe_id
         WHERE cr.collection_id=c.id AND {visible(ctx)}) AS count
        FROM collections c JOIN users u ON u.id=c.owner_id WHERE {opens(ctx)}
        ORDER BY c.name COLLATE NOCASE, c.id""",
        *(me,) * 4,
    )
    for collection in found:
        # SQLite has no true and false, only 1 and 0
        for name in ("mine", "can_edit", "shared", "link"):
            collection[name] = bool(collection[name])
        pictures = ctx.all(
            "SELECT i.id FROM collection_recipes cr JOIN recipes r ON r.id=cr.recipe_id "
            "JOIN images i ON i.recipe_id=r.id AND i.pos=0 "
            f"WHERE cr.collection_id=? AND {visible(ctx)} LIMIT 3",
            collection["id"],
        )
        collection["images"] = [picture["id"] for picture in pictures]
        if ctx.query.get("recipe"):
            inside = "SELECT 1 FROM collection_recipes WHERE collection_id=? AND recipe_id=?"
            collection["has"] = bool(ctx.one(inside, collection["id"], as_id(ctx.query["recipe"])))
    return {"collections": found}


def _visibility(ctx, default):
    """A collection's visibility from a request: public or private."""
    wanted = ctx.data.get("visibility")
    return wanted if wanted in ("public", "private") else default


def _add_recipes(ctx, collection_id):
    """Put the recipes in "add" into a collection."""
    for rid in ctx.ids("add"):
        put_in(ctx, collection_id, get_visible(ctx, rid)["id"])


@route("/api/collections", "POST", "user")
def collection_create(ctx):
    """Make a collection: {"name", "description", "visibility", "add": [recipe ids]}."""
    name = ctx.text("name", 100, "Give the collection a name.")
    collection_id = ctx.con.execute(
        "INSERT INTO collections(owner_id, name, description, visibility) VALUES(?,?,?,?)",
        (ctx.uid, name, ctx.text("description", 500), _visibility(ctx, "private")),
    ).lastrowid
    _add_recipes(ctx, collection_id)
    return {"id": collection_id}


@route("/api/collections/{id:int}", "PATCH", "user")
def collection_edit(ctx):
    """Change a collection: recipe ids to "add" or "remove", and for your own also its name, description or visibility."""
    found = ctx.one(f"SELECT c.* FROM collections c WHERE c.id=? AND {opens(ctx)}", ctx.path["id"])
    if not found:
        raise Fail("That collection no longer exists, or it isn't shared with you any more.", 404)
    if any(name in ctx.data for name in ("name", "description", "visibility")):
        _own(ctx)
        ctx.con.execute(
            "UPDATE collections SET name=?, description=?, visibility=? WHERE id=?",
            (
                ctx.text("name", 100) or found["name"],
                ctx.text("description", 500, default=found["description"]),
                _visibility(ctx, found["visibility"]),
                found["id"],
            ),
        )
    mine = ()  # somebody who can only look can still take out what they put in themselves
    if not may_add_to(ctx, found["id"]):
        if ctx.ids("add") or not ctx.ids("remove"):
            raise Fail("You can look at this collection, but not change it.", 403)
        mine = (ctx.uid,)
    _add_recipes(ctx, found["id"])
    for rid in ctx.ids("remove"):
        ctx.con.execute(
            f"DELETE FROM collection_recipes WHERE collection_id=? AND recipe_id=?{' AND added_by=?' if mine else ''}",
            (found["id"], rid, *mine),
        )


@route("/api/collections/{id:int}", "DELETE", "user")
def collection_delete(ctx):
    """Delete a collection: your own, or a public one for an admin. The recipes in it stay."""
    done = ctx.con.execute(
        "DELETE FROM collections WHERE id=? AND (owner_id=? OR (visibility='public' AND ?))",
        (ctx.path["id"], ctx.uid, int(ctx.admin)),
    )
    if not done.rowcount:
        raise Fail("Only the person who made this collection can delete it.", 403)


# --- sharing one ---------------------------------------------------------------------------------


@route("/api/people/find", "POST", "user")
def find_person(ctx):
    """Who somebody is, to share with them: {"login": their user name or email address}.

    Returns their "name" and "homes", the households they are in. Only an exact match is answered, and not too often, so that
    nobody can go through the people on this site.
    """
    person = _person(ctx)
    return {
        "name": person["display_name"],
        "homes": [
            {"id": home["id"], "name": home["name"]} for home in households.of_person(ctx.con, person["id"])
        ],
    }


def _person(ctx):
    """The person in {"login"}."""
    if auth.too_many("find", ctx.uid, 40):
        raise Fail("That's a lot of people to look for. Wait 15 minutes, then try again.", 429)
    person = households.find_person(ctx)
    if person["id"] == ctx.uid:
        raise Fail("That's you.")
    return person


@route("/api/collections/{id:int}/shares", need="user")
def shares(ctx):
    """Whom your collection is shared with: {"shares": [{"id", "name", "kind": "person" or "home", "can_edit"}], "token"}.

    "token" is that of the secret link, if there is one. "homes" are the households that you can choose without looking for
    somebody. "held_back" counts private recipes of other people in it, which the others don't get to see. "passed_on" counts
    your own recipes that only these people can see because of it.
    """
    found = _own(ctx)
    return {
        "shares": ctx.all(
            "SELECT s.id, CASE WHEN s.user_id IS NULL THEN 'home' ELSE 'person' END AS kind, s.can_edit, "
            "COALESCE(u.display_name, h.name) AS name FROM collection_shares s LEFT JOIN users u ON u.id=s.user_id "
            "LEFT JOIN households h ON h.id=s.household_id WHERE s.collection_id=? ORDER BY s.id",
            found["id"],
        ),
        "token": found["share_token"],
        "homes": (
            ctx.all("SELECT id, name FROM households ORDER BY name COLLATE NOCASE")
            if ctx.admin
            else [{"id": home["id"], "name": home["name"]} for home in households.of_person(ctx.con, ctx.uid)]
        ),
        **ctx.one(
            "SELECT COALESCE(SUM(cr.added_by IS NOT r.owner_id),0) AS held_back, "
            "COALESCE(SUM(cr.added_by IS r.owner_id),0) AS passed_on FROM collection_recipes cr "
            "JOIN recipes r ON r.id=cr.recipe_id WHERE cr.collection_id=? AND r.visibility='private'",
            found["id"],
        ),
    }


@route("/api/collections/{id:int}/shares", "POST", "user")
def share_add(ctx):
    """Share your collection with somebody, {"login": user name or email address}, or with a household, {"household_id"}.

    A household has to be one of yours, or with "login" one of theirs. An admin can choose any. With {"edit": true} they can
    put recipes in and take them out. Sharing it with somebody again changes only that.
    """
    found, edit = _own(ctx), int(ctx.data.get("edit") is True)
    person = _person(ctx) if ctx.text("login", 200) else None
    home = as_id(ctx.data.get("household_id"))
    if home:
        known = households.of_person(ctx.con, person["id"] if person else ctx.uid)
        if home not in {one["id"] for one in known} and not (
            ctx.admin and ctx.one("SELECT 1 FROM households WHERE id=?", home)
        ):
            raise Fail("Choose a household from the list.")
    elif not person:
        raise Fail("Type a user name or email address, or choose a household.")
    column, number = ("household_id", home) if home else ("user_id", person["id"])
    ctx.con.execute(
        f"DELETE FROM collection_shares WHERE collection_id=? AND {column}=?", (found["id"], number)
    )
    many = ctx.one("SELECT COUNT(*) AS n FROM collection_shares WHERE collection_id=?", found["id"])["n"]
    if many >= MOST_SHARES:
        raise Fail(f"A collection can be shared with {MOST_SHARES} people and households at most.")
    row = ctx.con.execute(
        f"INSERT INTO collection_shares(collection_id, {column}, can_edit) VALUES(?,?,?)",
        (found["id"], number, edit),
    )
    return {"id": row.lastrowid}


@route("/api/collections/{id:int}/shares/{share:int}", "PATCH", "user")
def share_edit(ctx):
    """Let somebody change the recipes in your collection, or only look: {"edit": true or false}."""
    ctx.con.execute(
        "UPDATE collection_shares SET can_edit=? WHERE id=? AND collection_id=?",
        (int(ctx.data.get("edit") is True), ctx.path["share"], _own(ctx)["id"]),
    )


@route("/api/collections/{id:int}/shares/{share:int}", "DELETE", "user")
def share_remove(ctx):
    """Stop sharing your collection with somebody. The recipes they put in stay, but private ones of theirs are hidden."""
    ctx.con.execute(
        "DELETE FROM collection_shares WHERE id=? AND collection_id=?", (ctx.path["share"], _own(ctx)["id"])
    )


@route("/api/collections/{id:int}/leave", "POST", "user")
def leave(ctx):
    """Take a collection that was shared with you off your list. For one shared with a household, its managers can do that."""
    mine = "household_id IN (SELECT household_id FROM members WHERE user_id=? AND manager=1)"
    ctx.con.execute(
        f"DELETE FROM collection_shares WHERE collection_id=? AND (user_id=? OR {mine})",
        (ctx.path["id"], ctx.uid, ctx.uid),
    )
    if ctx.one(
        f"SELECT 1 FROM collections c WHERE c.id=? AND c.owner_id<>? AND {IN_IT.format(int(ctx.uid))}",
        ctx.path["id"],
        ctx.uid,
    ):
        raise Fail(
            "This is shared with your whole household. Only a manager of it can take it off the list.", 403
        )


# --- the secret link -----------------------------------------------------------------------------


@route("/api/collections/{id:int}/link", "POST", "user")
def link(ctx):
    """Switch your collection's secret link on or off: {"on"}. Switching it on again makes a new one; the old stays dead."""
    found = _own(ctx)
    token = (found["share_token"] or secrets.token_urlsafe(16)) if ctx.data.get("on") else None
    ctx.con.execute("UPDATE collections SET share_token=? WHERE id=?", (token, found["id"]))
    return {"token": token}


@route("/api/shared-collections/{token}")
def by_link(ctx):
    """A collection opened with its secret link, with the recipes in it. Works for anyone.

    It has the recipes that whoever made the collection put in, and public ones. Those of others that aren't public are left out.
    """
    found = ctx.one(
        "SELECT c.id, c.name, c.description, u.display_name AS owner FROM collections c JOIN users u ON u.id=c.owner_id "
        "WHERE c.share_token=? AND u.active=1",
        ctx.path["token"],
    )
    if not found:
        raise Fail("This link has been switched off.", 404)
    found["recipes"] = ctx.all(
        "SELECT r.id, r.title, r.total_min, r.servings, (SELECT id FROM images i WHERE i.recipe_id=r.id ORDER BY pos LIMIT 1) "
        "AS image FROM collection_recipes cr JOIN collections c ON c.id=cr.collection_id JOIN recipes r ON r.id=cr.recipe_id "
        f"WHERE c.id=? AND {by_link_too(ctx)} ORDER BY r.title COLLATE NOCASE, r.id",
        found.pop("id"),
    )
    return found


def recipe_by_link(ctx):
    """The row of the recipe in the address, if the link of the collection shows it."""
    recipe = ctx.one(
        "SELECT r.*, u.display_name AS owner FROM collections c JOIN collection_recipes cr ON cr.collection_id=c.id "
        "JOIN recipes r ON r.id=cr.recipe_id JOIN users u ON u.id=r.owner_id JOIN users o ON o.id=c.owner_id "
        f"WHERE c.share_token=? AND o.active=1 AND r.id=? AND {by_link_too(ctx)}",
        ctx.path["token"],
        ctx.path["id"],
    )
    if not recipe:
        raise Fail("This recipe is no longer shared.", 404)
    return recipe


@route("/api/shared-collections/{token}/recipes/{id:int}")
def recipe_read_by_link(ctx):
    """One recipe out of a collection that was opened with its secret link."""
    out = full(ctx, recipe_by_link(ctx))
    out.pop("share_token", None)
    out["reviews"] = []  # comments were written for the people on this site
    return out
