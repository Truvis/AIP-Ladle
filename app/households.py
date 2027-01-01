"""Households: the people who share a kitchen.

A household has its own calendar, shopping lists and pantry, and recipes that only its people can see. Somebody can be in
several, such as their own and that of their parents. One of them is where they are right now ("users.household_id"): the
calendar, the lists and the pantry are those of that one, and new recipes belong to it. They switch in the menu. Recipes
of all their households can be seen at any time, and the search can be limited to one.

Anybody can start a household. Its managers name it, add and remove people, invite new ones, and make others managers too;
so can an admin of the site, for every household. Nobody is ever without one: whoever is taken out of their last household gets a new one of their own.
"""

from . import auth, mail
from .web import Fail, as_id, route

MOST = 20  # households that one person can be in


# --- who is in what ------------------------------------------------------------------------------


def of_person(con, user_id):
    """The households somebody is in, as [{"id", "name", "manager"}], by name."""
    return [
        dict(row)
        for row in con.execute(
            "SELECT h.id, h.name, m.manager FROM members m JOIN households h ON h.id=m.household_id "
            "WHERE m.user_id=? ORDER BY h.name COLLATE NOCASE, h.id",
            (user_id,),
        )
    ]


def is_member(ctx, household_id):
    """Whether the person who is signed in belongs to a household."""
    return bool(
        ctx.user
        and ctx.one("SELECT 1 FROM members WHERE user_id=? AND household_id=?", ctx.uid, as_id(household_id))
    )


def join(con, household_id, user_id, manager=False):
    """Put somebody in a household. The first person in it is its manager."""
    empty = not con.execute("SELECT 1 FROM members WHERE household_id=?", (household_id,)).fetchone()
    con.execute(
        "INSERT OR IGNORE INTO members(household_id, user_id, manager) VALUES(?,?,?)",
        (household_id, user_id, int(bool(manager) or empty)),
    )


def leave(con, household_id, user_id):
    """Take somebody out of a household. The recipes they added for it stay there."""
    con.execute("DELETE FROM members WHERE household_id=? AND user_id=?", (household_id, user_id))
    tidy(con, household_id)
    person = con.execute("SELECT id, display_name, household_id FROM users WHERE id=?", (user_id,)).fetchone()
    if not person or person["household_id"] != household_id:
        return
    others = of_person(con, user_id)
    if others:
        here = others[0]["id"]
    else:
        here = make(con, f"{person['display_name']}'s household"[:60], user_id)
    con.execute("UPDATE users SET household_id=? WHERE id=?", (here, user_id))


def make(con, name, user_id=None):
    """Make a household, with somebody in it who manages it. Returns its id."""
    household_id = con.execute("INSERT INTO households(name) VALUES(?)", (name,)).lastrowid
    if user_id:
        join(con, household_id, user_id, manager=True)
    return household_id


def tidy(con, household_id):
    """A household always has a manager: if the last one left, whoever has been in it longest becomes that."""
    con.execute(
        "UPDATE members SET manager=1 WHERE rowid=(SELECT rowid FROM members WHERE household_id=? ORDER BY rowid LIMIT 1) "
        "AND NOT EXISTS(SELECT 1 FROM members WHERE household_id=? AND manager=1)",
        (household_id, household_id),
    )


# --- addresses -----------------------------------------------------------------------------------


def managed(ctx):
    """The household in the address, if this person may change it."""
    found = ctx.one("SELECT * FROM households WHERE id=?", ctx.path["id"])
    if not found or not (ctx.admin or is_member(ctx, found["id"])):
        raise Fail("That household no longer exists.", 404)
    manages = ctx.one(
        "SELECT 1 FROM members WHERE household_id=? AND user_id=? AND manager=1", found["id"], ctx.uid
    )
    if not (ctx.admin or manages):
        raise Fail("Only a manager of this household can change that.", 403)
    return found


def _with_people(ctx, households):
    """Households with their "people" and the number of "recipes" that are only for them. Managers also get the open "invites"."""
    for household in households:
        household["manager"] = bool(household.get("manager"))
        household["people"] = ctx.all(
            "SELECT u.id, u.display_name AS name, m.manager FROM members m JOIN users u ON u.id=m.user_id "
            "WHERE m.household_id=? AND u.active=1 ORDER BY m.rowid",
            household["id"],
        )
        household["recipes"] = ctx.one(
            "SELECT COUNT(*) AS n FROM recipes WHERE household_id=? AND household_only=1", household["id"]
        )["n"]
        if household["manager"]:
            household["invites"] = _invites(ctx, household["id"])
    return households


def _invites(ctx, household_id):
    """The invitations to a household that nobody has used yet."""
    return ctx.all(
        "SELECT id, email, expires_at, COALESCE(json_extract(options,'$.manager'),0) AS manager FROM links "
        "WHERE kind='invite' AND expires_at>unixepoch() AND json_extract(options,'$.household_id')=? ORDER BY id DESC",
        household_id,
    )


def find_person(ctx):
    """The id and name of whoever has the user name or email address in {"login"}."""
    login = ctx.text("login", 200, "Type their user name or email address.")
    person = ctx.one(
        "SELECT id, display_name FROM users WHERE active=1 AND (username=? OR (email<>'' AND email=? COLLATE NOCASE))",
        login,
        mail.address(login) if "@" in login else "",
    )
    if not person:
        raise Fail("Nobody on this site has that user name or email address. An admin can invite them.", 404)
    return person


@route("/api/households", need="user")
def mine(ctx):
    """The households you are in, each with its people and how many recipes are only for it. "here" is the current one."""
    return {"here": ctx.hid, "households": _with_people(ctx, of_person(ctx.con, ctx.uid))}


@route("/api/households", "POST", "user")
def add(ctx):
    """Start a household: {"name"}. You are in it, and manage it. With "join": false an admin makes one for others."""
    name = ctx.text("name", 60, "Give the household a name.")
    if ctx.admin and ctx.data.get("join") is False:
        return {"id": make(ctx.con, name)}
    if len(of_person(ctx.con, ctx.uid)) >= MOST:
        raise Fail(f"You are in {MOST} households already.")
    return {"id": make(ctx.con, name, ctx.uid)}


@route("/api/households/here", "PUT", "user")
def switch(ctx):
    """Go to another of your households: {"id"}. The calendar, lists and pantry are then those of that one."""
    if not is_member(ctx, ctx.data.get("id")):
        raise Fail("You aren't in that household.", 404)
    ctx.con.execute("UPDATE users SET household_id=? WHERE id=?", (as_id(ctx.data["id"]), ctx.uid))


@route("/api/households/{id:int}", "PATCH", "user")
def edit(ctx):
    """Give a household another name."""
    household = managed(ctx)
    name = ctx.text("name", 60, "Give the household a name.")
    ctx.con.execute("UPDATE households SET name=? WHERE id=?", (name, household["id"]))


@route("/api/households/{id:int}", "DELETE", "user")
def delete(ctx):
    """Delete a household that nobody else is in, with its calendar, lists and pantry.

    Recipes that were only for it stay with whoever added them, as private ones.
    """
    household = managed(ctx)
    people = ctx.all("SELECT user_id FROM members WHERE household_id=?", household["id"])
    if any(person["user_id"] != ctx.uid for person in people):
        raise Fail("There are still people in it. Take them out first.")
    if ctx.one("SELECT COUNT(*) AS n FROM households")["n"] < 2:
        raise Fail("There has to be at least one household.")
    if people and len(of_person(ctx.con, ctx.uid)) < 2:
        raise Fail("This is the only household you are in. Start another one first.")
    if people:
        leave(ctx.con, household["id"], ctx.uid)
    ctx.con.execute(
        "UPDATE recipes SET household_only=0, household_id=NULL WHERE household_id=?", (household["id"],)
    )
    # Its number may be given to another household one day, and an old invitation mustn't lead into that one
    ctx.con.execute(
        "DELETE FROM links WHERE kind='invite' AND json_extract(options,'$.household_id')=?",
        (household["id"],),
    )
    ctx.con.execute("DELETE FROM households WHERE id=?", (household["id"],))


@route("/api/households/{id:int}/people", "POST", "user")
def person_add(ctx):
    """Add somebody who has an account here: {"login": their user name or email address}. {"manager": true} as a manager."""
    household = managed(ctx)
    if auth.too_many("find", ctx.uid, 40):
        raise Fail("That's a lot of people to look for. Wait 15 minutes, then try again.", 429)
    person = find_person(ctx)
    if len(of_person(ctx.con, person["id"])) >= MOST:
        raise Fail(f"{person['display_name']} is in {MOST} households already.")
    join(ctx.con, household["id"], person["id"], ctx.data.get("manager") is True)
    return {"id": person["id"], "name": person["display_name"]}


@route("/api/households/{id:int}/people/{user:int}", "PATCH", "user")
def person_edit(ctx):
    """Let somebody manage the household, or no longer: {"manager": true or false}."""
    household = managed(ctx)
    ctx.con.execute(
        "UPDATE members SET manager=? WHERE household_id=? AND user_id=?",
        (int(ctx.data.get("manager") is True), household["id"], ctx.path["user"]),
    )
    tidy(ctx.con, household["id"])


@route("/api/households/{id:int}/people/{user:int}", "DELETE", "user")
def person_remove(ctx):
    """Take somebody out of a household, or leave it yourself."""
    if ctx.path["user"] == ctx.uid:
        if not is_member(ctx, ctx.path["id"]):
            raise Fail("You aren't in that household.", 404)
        if len(of_person(ctx.con, ctx.uid)) < 2:
            raise Fail("This is the only household you are in. Start another one first.")
        household_id = ctx.path["id"]
    else:
        household_id = managed(ctx)["id"]
    leave(ctx.con, household_id, ctx.path["user"])
