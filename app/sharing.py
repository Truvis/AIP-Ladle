"""Taking recipes out of the site: as a document to download, or by mail."""

import base64
import json
from html import escape
from urllib.parse import quote

from starlette.responses import Response

from . import auth, carried, collecting, documents, mail
from .kitchen import _get_list
from .recipes import as_schema, full, get_visible, visible
from .web import Fail, as_id, as_number, route

MOST_RECIPES = 500  # in one document
GUEST_DOCUMENTS = 60  # in 15 minutes, from one address that isn't signed in
MOST_PEOPLE = 20  # in one go
MAILS_A_DAY = 200  # from one person, so that a stolen password can't be used to send junk
MOST_ATTACHED = 15_000_000  # bytes. Many mail servers refuse more


def _as_data(recipe, content, pictures):
    """A recipe as as_schema() has it, for as many servings as the document is for.

    Who can see it is left out: that is up to whoever adds the file. "ladlePictures" says how many of the photos in the document
    are of this recipe.
    """
    schema = as_schema(recipe)
    schema.pop("ladleVisibility", None)
    if content["scaled"]:
        lines = [f"{amount} {text}".strip() for _, rows in content["ingredients"] for amount, text in rows]
        schema |= {"recipeIngredient": lines, "ladleServings": content["servings"]}
        schema |= {"recipeYield": f"{content['servings']:g} servings"}
    schema["ladlePictures"] = int(bool(pictures and content["image"]))
    return schema


def _document(kind, recipes, title, servings=None, pictures=True):
    """Recipes from full() as (bytes, name of the file, type)."""
    if kind not in documents.FORMATS:
        raise Fail("Choose a format from the list.")
    name = documents.file_name(title or recipes[0]["title"], kind)
    contents = [
        documents.recipe_content(recipe, servings if len(recipes) == 1 else None) for recipe in recipes
    ]
    # The same recipes as data, for a program that reads the file
    schemas = [_as_data(recipe, one, pictures) for recipe, one in zip(recipes, contents, strict=True)]
    if kind == "json":
        for schema, one in zip(schemas, contents, strict=True):
            photo = documents.picture(one["image"], 1600)[0] if pictures and one["image"] else None
            if photo:
                schema["ladlePhotos"] = [base64.b64encode(photo).decode()]
        data = json.dumps(schemas, ensure_ascii=False, indent=2).encode("utf-8", "replace")
    else:
        data = carried.put_in(kind, documents.make(kind, contents, title, pictures), schemas)
    return data, name, documents.FORMATS[kind][1]


def _not_too_often(ctx):
    """Making a document takes a while, so somebody who isn't signed in can't ask for hundreds of them."""
    if not ctx.user and auth.too_many("document", ctx.ip, GUEST_DOCUMENTS):
        raise Fail("That's a lot of downloads. Wait 15 minutes, then try again.", 429)


def _download(data, name, kind):
    """The answer that makes a browser save a file, whatever letters its name has."""
    plain = name.encode("ascii", "ignore").decode().strip(" .") or "recipes"
    headers = {
        "Content-Disposition": f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name)}",
        "Cache-Control": "no-store",
    }
    return Response(data, media_type=kind, headers=headers)


@route("/api/recipes/{id:int}/document", slow=True)
def document(ctx):
    """One recipe as a file: ?format=pdf, docx, html, md, txt or json, ?servings=6 and ?pictures=0."""
    _not_too_often(ctx)
    recipe = full(ctx, get_visible(ctx, ctx.path["id"]))
    servings = as_number(ctx.query.get("servings"), 10_000)
    pictures = ctx.query.get("pictures") != "0"
    return _download(*_document(ctx.query.get("format", "pdf"), [recipe], "", servings, pictures))


@route("/api/shared/{token}/document", slow=True)
def shared_document(ctx):
    """The same for a recipe opened with its secret link."""
    _not_too_often(ctx)
    row = ctx.one("SELECT * FROM recipes WHERE share_token=?", ctx.path["token"])
    if not row:
        raise Fail("This link has been switched off.", 404)
    servings, pictures = as_number(ctx.query.get("servings"), 10_000), ctx.query.get("pictures") != "0"
    return _download(*_document(ctx.query.get("format", "pdf"), [full(ctx, row)], "", servings, pictures))


@route("/api/shared-collections/{token}/recipes/{id:int}/document", slow=True)
def collection_document(ctx):
    """The same for a recipe out of a collection that was opened with its secret link."""
    _not_too_often(ctx)
    servings, pictures = as_number(ctx.query.get("servings"), 10_000), ctx.query.get("pictures") != "0"
    recipe = full(ctx, collecting.recipe_by_link(ctx))
    return _download(*_document(ctx.query.get("format", "pdf"), [recipe], "", servings, pictures))


@route("/api/documents", "POST", "user", slow=True)
def document_of_many(ctx):
    """Several recipes as one file: {"format", "title", "pictures"} and "ids", "collection" or "all": true.

    PDF and Word get a list of contents. Recipes this person can't see are refused.
    """
    recipes = _chosen(ctx)
    title = ctx.text("title", 100) or (
        recipes[0]["title"] if len(recipes) == 1 else ctx.settings["site_name"]
    )
    kind = ctx.text("format", 10, default="pdf")
    return _download(*_document(kind, recipes, title, None, ctx.data.get("pictures") is not False))


def _chosen(ctx):
    """The recipes a request is about, each from full(). Data for other apps does without what is worked out for the steps."""
    explained = ctx.data.get("format") != "json"
    if ctx.data.get("collection"):
        rows = ctx.all(
            "SELECT r.id FROM collection_recipes cr JOIN recipes r ON r.id=cr.recipe_id JOIN collections c "
            f"ON c.id=cr.collection_id WHERE cr.collection_id=? AND {collecting.opens(ctx)} "
            f"AND {visible(ctx)} ORDER BY r.title COLLATE NOCASE",
            as_id(ctx.data["collection"]) or 0,
        )
        ids = [row["id"] for row in rows]
    elif ctx.data.get("all") is True:
        rows = ctx.all(f"SELECT r.id FROM recipes r WHERE {visible(ctx)} ORDER BY r.title COLLATE NOCASE")
        ids = [row["id"] for row in rows]
    else:
        ids = list(dict.fromkeys(ctx.ids("ids", MOST_RECIPES + 1)))
    if not ids:
        raise Fail("Choose at least one recipe.")
    if len(ids) > MOST_RECIPES:
        raise Fail(f"One document can hold {MOST_RECIPES} recipes. Choose fewer, for example one collection.")
    return [full(ctx, get_visible(ctx, rid), explained) for rid in ids]


# --- mail ----------------------------------------------------------------------------------------


def _people(ctx):
    """The addresses in {"to"}: a list, or text with commas between them."""
    said = ctx.data.get("to")
    said = said if isinstance(said, list) else str(said or "").replace(";", ",").split(",")
    found = list(dict.fromkeys(mail.address(one) for one in said[: MOST_PEOPLE + 1] if str(one).strip()))
    if not found:
        raise Fail("Fill in who should get it.")
    if len(found) > MOST_PEOPLE:
        raise Fail(f"That's too many people at once. The limit is {MOST_PEOPLE}.")
    today = ctx.one(
        "SELECT COUNT(*) AS n FROM sent_mail WHERE user_id=? AND created_at>datetime('now','-1 day')", ctx.uid
    )
    if today["n"] + len(found) > MAILS_A_DAY:
        raise Fail("You sent a lot of mail today. Try again tomorrow.", 429)
    return found


def _send(ctx, people, subject, text, html, pictures=None, files=()):
    """Send everybody a message of their own, so they don't see each other's address. Remembers whom it went to."""
    sender = f"{ctx.user['display_name']} ({ctx.settings['site_name']})"
    messages = [
        mail.compose(ctx.settings, to, subject, text, html, pictures, files, sender, ctx.user["email"])
        for to in people
    ]
    refused = mail.send(ctx.settings, messages)
    ctx.lock()
    for to in people:
        if to not in refused:
            ctx.con.execute("INSERT INTO sent_mail(user_id, address) VALUES(?,?)", (ctx.uid, to))
    return {"sent": len(people) - len(refused), "refused": refused}


def _greeting(ctx):
    """What the person wrote to go with it, as (text, html)."""
    message = ctx.text("message", 3000)
    return message, (
        f'<p style="white-space:pre-line;margin:0 0 24px">{escape(message)}</p>' if message else ""
    )


@route("/api/recipes/email", "POST", "user", slow=True)
def email_recipes(ctx):
    """Mail recipes: {"ids", "to", "message", "attach": "pdf", "docx" or "", "servings"}.

    The recipes are in the message itself, with their picture. A file can be attached as well.
    """
    if not mail.enabled(ctx.settings):
        raise Fail("Mail isn't set up. An admin can do that under Settings, Site and AI.")
    people, recipes = _people(ctx), _chosen(ctx)
    if len(recipes) > 50:
        raise Fail("That's too much for one message. Send up to 50 recipes, or download them as one file.")
    servings = as_number(ctx.data.get("servings"), 10_000) if len(recipes) == 1 else None
    contents = [documents.recipe_content(recipe, servings) for recipe in recipes]
    message, greeting = _greeting(ctx)
    pictures, parts = {}, []
    for number, one in enumerate(contents):
        data = documents.picture(one["image"], 900)[0] if one["image"] and len(contents) <= 10 else None
        if data:
            pictures[f"picture{number}"] = data
        parts.append(documents.html_recipe(one, f"cid:picture{number}" if data else ""))
    title = contents[0]["title"] if len(contents) == 1 else f"{len(contents)} recipes"
    between = f'<hr style="border:0;border-top:1px solid {documents.LINE};margin:40px 0">'
    html = documents.html_page(title, greeting + between.join(parts))
    text = f"{message}\n\n{documents.as_text(contents)}" if message else documents.as_text(contents)
    files = []
    if ctx.data.get("attach"):
        name = "" if len(recipes) == 1 else ctx.text("title", 100) or f"{len(recipes)} recipes"
        data, file, kind = _document(str(ctx.data["attach"]), recipes, name, servings)
        if len(data) > MOST_ATTACHED:
            raise Fail("That file is too large to mail. Send fewer recipes, or download it.")
        files = [(file, data, kind)]
    return _send(ctx, people, title, text, html, pictures, files)


@route("/api/lists/{id:int}/email", "POST", "user", slow=True)
def email_list(ctx):
    """Mail what is still to buy on a shopping list: {"to", "message"}."""
    found = _get_list(ctx, ctx.path["id"])
    people, (message, greeting) = _people(ctx), _greeting(ctx)
    items = ctx.all("SELECT * FROM list_items WHERE list_id=? AND checked=0 ORDER BY id", found["id"])
    if not items:
        raise Fail("Everything on this list is checked off.")
    aisles: dict[str, list[str]] = {}
    for item in items:
        amounts = " + ".join(
            documents.show_amount(one["qty"], one["unit"]) for one in json.loads(item["amounts"])
        )
        aisles.setdefault(item["aisle"] or "Other", []).append(
            f"{item['name']}{f', {amounts}' if amounts else ''}"
        )
    text = "\n\n".join(
        "\n".join([aisle, *(f"[ ] {line}" for line in lines)]) for aisle, lines in aisles.items()
    )
    html = "".join(
        f'<h2 style="font-size:16px;margin:20px 0 4px">{escape(aisle)}</h2>'
        + "".join(f'<p style="margin:0 0 4px">&#9744; {escape(line)}</p>' for line in lines)
        for aisle, lines in aisles.items()
    )
    heading = f'<h1 style="font-size:26px;margin:0 0 8px">{escape(found["name"])}</h1>'
    page = documents.html_page(found["name"], greeting + heading + html)
    return _send(ctx, people, found["name"], f"{message}\n\n{text}".strip(), page)


@route("/api/mail/people", need="user")
def mail_people(ctx):
    """Addresses to suggest: those this person mailed before, the latest first, and people in the same household."""
    before = ctx.all(
        "SELECT address, MAX(id) AS latest FROM sent_mail WHERE user_id=? GROUP BY address COLLATE NOCASE "
        "ORDER BY latest DESC LIMIT 50",
        ctx.uid,
    )
    home = ctx.all(
        "SELECT DISTINCT u.email FROM users u JOIN members m ON m.user_id=u.id WHERE m.household_id IN "
        "(SELECT household_id FROM members WHERE user_id=?) AND u.email<>'' AND u.active=1 AND u.id<>?",
        ctx.uid,
        ctx.uid,
    )
    names = [*(row["address"] for row in before), *(row["email"] for row in home), ctx.user["email"]]
    return {"people": list(dict.fromkeys(filter(None, names)))}
