"""The browser extension: opens recipe pages in the person's own browser and sends them here.

Some sites only show a page to somebody who sits at a browser, is signed in, or has ticked a box. No server can do that,
but the person's own browser does it all day. The extension has a button that saves the page they are looking at, and
can work through the links that Ladle couldn't open: it opens each in a background tab, waits until it has loaded, sends
the page, and closes the tab.

It is made for each person when they download it, with this site's address and a key of its own inside. The key only
opens the addresses below that are marked "companion", and can be taken back in Settings.
"""

import base64
import binascii
import io
import json
import re
import zipfile
from pathlib import Path

from starlette.responses import Response

from . import VERSION, auth, batch
from .importing import import_recipe
from .recipes import get_editable, store_image
from .web import Fail, as_id, route

FILES = Path(__file__).with_name("extension")


@route("/api/companion", need="user")
def companions(ctx):
    """The browsers you added the extension to, and when each was last used."""
    rows = "SELECT id, created_at, last_used FROM companions WHERE user_id=? ORDER BY id DESC"
    return {"companions": ctx.all(rows, ctx.uid)}


@route("/api/companion", "POST", "user")
def companion_make(ctx):
    """Make the extension for this person, as a zip: {"address": "https://recipes.example"}, this site's address."""
    address = ctx.text("address", 300).rstrip("/")
    if not re.fullmatch(r"https?://[^/\s\"'<>\\]+", address):
        raise Fail("The address of this site is missing.")
    key = auth.new_companion(ctx.con, ctx.uid)
    name = ctx.settings["site_name"]
    manifest = json.loads((FILES / "manifest.json").read_text("utf-8"))
    manifest.update(version=VERSION, name=f"Save to {name}", host_permissions=[address + "/*"])
    settings = json.dumps({"address": address, "key": key, "name": name})
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for file in sorted(FILES.iterdir()):
            if file.name != "manifest.json":
                archive.write(file, f"ladle-extension/{file.name}")
        archive.writestr("ladle-extension/manifest.json", json.dumps(manifest, indent=2))
        archive.writestr("ladle-extension/settings.js", f"globalThis.LADLE = {settings}\n")
    disposition = {"Content-Disposition": 'attachment; filename="ladle-extension.zip"'}
    return Response(out.getvalue(), media_type="application/zip", headers=disposition)


@route("/api/companion/{id:int}", "DELETE", "user")
def companion_remove(ctx):
    """Take back the key of one browser. Its extension stops working."""
    ctx.con.execute("DELETE FROM companions WHERE id=? AND user_id=?", (ctx.path["id"], ctx.uid))


@route("/api/companion/waiting", need="user", companion=True)
def waiting(ctx):
    """Your links that need your own browser, oldest first, and how many of them there are."""
    codes = ",".join(f"'{code}'" for code in batch.FOR_THE_EXTENSION)
    items = ctx.all(
        f"SELECT id, url FROM import_queue WHERE user_id=? AND kind='url' AND state='failed' AND code IN ({codes}) ORDER BY id",
        ctx.uid,
    )
    return {
        "site": ctx.settings["site_name"],
        "name": ctx.user["display_name"],
        "count": len(items),
        "items": items[:200],
    }


@route("/api/companion/page", "POST", "user", slow=True, companion=True)
def page(ctx):
    """Save the recipe on a page: {"url", "html"}, and "id" when it is one of the waiting links.

    "anyway": true saves it even if it looks like another one or isn't complete. Returns {"state", "note", "title",
    "recipe_id"} as in the list of links, and "pictures" with addresses for the extension to fetch, if this site
    refused to give them to us.
    """
    item = ctx.one("SELECT * FROM import_queue WHERE id=? AND user_id=?", as_id(ctx.data.get("id")), ctx.uid)
    url = item["url"] if item else ctx.text("url", 2000)
    anyway = int(ctx.data.get("anyway") is True)
    row = {
        "kind": "url",
        "options": item["options"] if item else "{}",
        "anyway": anyway,
        "file": "",
        "url": url,
    }
    recipe, code = None, ""
    try:
        if not isinstance(ctx.data.get("html"), str) or not ctx.data["html"].strip():
            raise Fail("That page was empty.")
        ctx.data = {"html": ctx.data["html"], "url": url, "one_picture": True}
        recipe = import_recipe(ctx)
        state, note, title, recipe_id = (*batch.save(ctx, recipe, row), None)[:4]
    except Fail as e:
        state, note, title, recipe_id, code = "failed", str(e), "", None, e.extra.get("code") or "unreadable"
    if item:
        values = (state, note, title, recipe_id, code, item["id"])
        ctx.con.execute(
            "UPDATE import_queue SET state=?, note=?, title=?, recipe_id=?, code=? WHERE id=?", values
        )
    pictures = recipe.get("missed_pictures", []) if recipe and state == "added" else []
    return {"state": state, "note": note, "title": title, "recipe_id": recipe_id, "pictures": pictures}


@route("/api/companion/picture", "POST", "user", slow=True, companion=True)
def picture(ctx):
    """Give a recipe that was just added its picture: {"recipe_id", "data"}, the bytes in base64."""
    recipe = get_editable(ctx, ctx.data.get("recipe_id"))
    if ctx.one("SELECT 1 FROM images WHERE recipe_id=?", recipe["id"]):
        return {"ok": True}  # it has one already
    try:
        data = base64.b64decode(ctx.text("data", 40_000_000), validate=True)
    except (binascii.Error, ValueError) as e:
        raise Fail("That isn't a picture.") from e
    image_id = store_image(ctx, data)
    ctx.con.execute("UPDATE images SET recipe_id=? WHERE id=?", (recipe["id"], image_id))
    return {"id": image_id}
