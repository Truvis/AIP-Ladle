"""Letting people in: invitations, forgotten passwords, and trying out the mail server.

Both work with a link that can be used once. It can be mailed, or copied by an admin when no mail server is set up. The
database only holds a hash of what is in the link.
"""

import json
import logging
import threading
from html import escape

from . import auth, db, documents, households, mail
from .manage import _household, _new_user, _password, _sign_in
from .web import Fail, route

log = logging.getLogger("ladle.accounts")

INVITE_HOURS = 24 * 7
MOST_INVITES = 20  # of one household that nobody has used yet
RESET_HOURS = 2  # for one somebody asked for
RESET_HOURS_ADMIN = 24 * 3  # for one an admin passes on


def _site(ctx):
    """The address of this site for a link that goes to somebody else.

    What a visitor's request says about it is never used in mail that anybody can cause to be sent: it could point to
    another site that collects passwords. For a signed-in admin, whose own browser says it, that is fine.
    """
    said = ctx.request.headers.get("origin") or ""
    address = ctx.settings["site_url"] or (
        said if ctx.admin and said.startswith(("http://", "https://")) else ""
    )
    return address.rstrip("/")


def _letter(settings, to, subject, words, link, button):
    """A short message with one button."""
    text = "\n\n".join([*words, link])
    paragraphs = "".join(f"<p>{escape(line)}</p>" for line in words)
    body = (
        f'{paragraphs}<p style="margin:24px 0"><a href="{escape(link)}" style="background:{documents.GREEN};color:#ffffff;'
        f'padding:12px 20px;border-radius:10px;text-decoration:none;font-weight:bold">{escape(button)}</a></p>'
        f'<p style="color:{documents.GRAY};font-size:14px">Or open this address: {escape(link)}</p>'
    )
    return mail.compose(settings, to, subject, text, documents.html_page(subject, body))


# --- invitations ---------------------------------------------------------------------------------


@route("/api/invites", "POST", "admin", slow=True)
def invite(ctx):
    """Invite somebody: {"email", "admin", "household_id", "manager"}. They choose their own name and password.

    "manager" lets them manage that household, "admin" the whole site. Returns the link, to pass on yourself, and whether it
    was mailed.
    """
    options = {"admin": bool(ctx.data.get("admin"))}
    if ctx.data.get("household_id"):
        options["household_id"] = _household(ctx, ctx.data["household_id"])
        options["manager"] = ctx.data.get("manager") is True
    return _invite(ctx, options)


@route("/api/households/{id:int}/invites", "POST", "user", slow=True)
def invite_home(ctx):
    """Invite somebody without an account to a household that you manage: {"email", "manager"}.

    Answers like /api/invites. When the address of this site isn't set up, the link starts with "/" and nothing is mailed.
    """
    household = households.managed(ctx)
    if not (ctx.admin or ctx.settings["managers_invite"]):
        raise Fail("On this site, only an admin can invite new people.", 403)
    open_ones = ctx.one(
        "SELECT COUNT(*) AS n FROM links WHERE kind='invite' AND expires_at>unixepoch() "
        "AND json_extract(options,'$.household_id')=?",
        household["id"],
    )
    if open_ones["n"] >= MOST_INVITES:
        raise Fail(f"There are {MOST_INVITES} invitations that nobody used yet. Take some back first.")
    options = {"admin": False, "household_id": household["id"], "manager": ctx.data.get("manager") is True}
    return _invite(ctx, options, household["name"])


@route("/api/households/{id:int}/invites/{invite:int}", "DELETE", "user")
def invite_home_cancel(ctx):
    """Take back an invitation to a household that you manage."""
    ctx.con.execute(
        "DELETE FROM links WHERE kind='invite' AND id=? AND json_extract(options,'$.household_id')=?",
        (ctx.path["invite"], households.managed(ctx)["id"]),
    )


def _invite(ctx, options, household=""):
    """Make an invitation and mail it, if there is an address and mail is set up. household: its name, for the message."""
    email = mail.address(ctx.text("email", 200)) if ctx.text("email", 200) else ""
    if email and ctx.one("SELECT 1 FROM users WHERE email=? COLLATE NOCASE", email):
        raise Fail("Somebody with that address has an account already. Add them to the household instead.")
    ctx.lock()
    if email:  # a new invitation replaces the older one, but not that of a manager of another household
        ctx.con.execute(
            "DELETE FROM links WHERE kind='invite' AND email=? COLLATE NOCASE "
            "AND (? OR json_extract(options,'$.household_id')=?)",
            (email, ctx.admin, options.get("household_id")),
        )
    options["by"] = ctx.uid
    token = auth.new_link(ctx.con, "invite", INVITE_HOURS, email=email, options=json.dumps(options))
    address = _site(ctx)
    link = f"{address}/join/{token}"
    mailed = bool(email and address) and mail.enabled(ctx.settings)
    if mailed:
        ctx.con.commit()  # sending can take a while, and nobody should wait for that
        site = ctx.settings["site_name"]
        where = f"{household} on {site}" if household else site
        words = [
            f"{ctx.user['display_name']} invited you to {where}, a site with recipes, a meal calendar and shopping lists.",
            "Choose a name and password to get in. This invitation works for a week.",
        ]
        mail.send(
            ctx.settings, [_letter(ctx.settings, email, f"Come and join {site}", words, link, "Accept")]
        )
    return {"link": link, "mailed": mailed}


@route("/api/invites/{id:int}", "DELETE", "admin")
def invite_cancel(ctx):
    """Take back an invitation. Its link stops working."""
    ctx.con.execute("DELETE FROM links WHERE kind='invite' AND id=?", (ctx.path["id"],))


# --- a new password ------------------------------------------------------------------------------


@route("/api/users/{id:int}/reset", "POST", "admin", slow=True)
def reset_for(ctx):
    """Make a link with which somebody can choose a new password. {"send": true} mails it to them."""
    user = ctx.one("SELECT * FROM users WHERE id=?", ctx.path["id"])
    if not user:
        raise Fail("That person no longer has an account.", 404)
    wanted = ctx.data.get("send") is True
    if wanted and not user["email"]:
        raise Fail(f"{user['display_name']} has no email address here. Add one first, or copy the link.")
    ctx.lock()
    link = f"{_site(ctx)}/reset/{auth.new_link(ctx.con, 'reset', RESET_HOURS_ADMIN, user['id'])}"
    if wanted:
        ctx.con.commit()
        mail.send(ctx.settings, [_reset_letter(ctx.settings, user, link, "three days")])
    return {"link": link, "mailed": wanted}


def _reset_letter(settings, user, link, time):
    """The message with a link for a new password."""
    words = [
        f"Hello {user['display_name']},",
        f"With this link you can choose a new password for {settings['site_name']}. Your user name is {user['username']}.",
        f"It works for {time}. If you didn't ask for this, you can ignore it: your password stays as it is.",
    ]
    return _letter(
        settings,
        user["email"],
        f"A new password for {settings['site_name']}",
        words,
        link,
        "Choose a password",
    )


@route("/api/forgot", "POST", slow=True)
def forgot(ctx):
    """Mail a link for a new password: {"login": user name or email address}.

    The answer is always the same, so that nobody can find out this way who has an account.
    """
    if not mail.enabled(ctx.settings) or not ctx.settings["site_url"]:
        raise Fail("This site can't send mail. Ask the person who runs it for a new password.")
    login = ctx.text("login", 200, "Type your user name or email address.")
    if auth.too_many("forgot", ctx.ip, 10) or auth.too_many("forgot", login.lower(), 3):
        raise Fail("That was asked for several times. Wait 15 minutes, and look in your junk mail.", 429)
    user = ctx.one(
        "SELECT * FROM users WHERE (username=? OR (email=? COLLATE NOCASE)) AND email<>'' AND active=1",
        login,
        login,
    )
    if user:  # sent on the side: an answer that takes longer would give it away
        threading.Thread(target=_mail_reset, args=(user["id"],), daemon=True).start()


def _mail_reset(user_id):
    """Send the link for a new password, in the background."""
    try:
        with db.session() as con:
            settings = db.get_settings(con)
            user = dict(con.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())
            token = auth.new_link(con, "reset", RESET_HOURS, user_id)
        link = f"{settings['site_url'].rstrip('/')}/reset/{token}"
        mail.send(settings, [_reset_letter(settings, user, link, "two hours")])
    except Fail as e:
        log.warning("A link for a new password couldn't be mailed: %s", e)
    except Exception:
        log.exception("A link for a new password couldn't be mailed")


# --- using a link --------------------------------------------------------------------------------


def _open(ctx):
    """The link in the address, if it still works."""
    link = auth.link_for(ctx.con, ctx.path["token"])
    if not link or not _still_stands(ctx, link):
        raise Fail("This link has been used already, or it is too old. Ask for a new one.", 404)
    return link


def _still_stands(ctx, link):
    """Whether whoever made an invitation could still make it. Somebody who no longer manages a household, or was switched
    off, can't let people into it with a link they kept."""
    options = json.loads(link["options"])
    if link["kind"] != "invite" or not options.get("by"):
        return True
    return bool(
        ctx.one(
            "SELECT 1 FROM users u WHERE id=? AND active=1 AND (is_admin=1 OR (? AND EXISTS(SELECT 1 FROM members m "
            "WHERE m.user_id=u.id AND m.household_id=? AND m.manager=1)))",
            options["by"],
            not options.get("admin") and ctx.settings["managers_invite"],
            options.get("household_id"),
        )
    )


@route("/api/links/{token}")
def link_read(ctx):
    """What a link is for: {"kind": "invite" or "reset", "email", "username"}."""
    link = _open(ctx)
    user = ctx.one("SELECT username FROM users WHERE id=?", link["user_id"]) if link["user_id"] else None
    return {"kind": link["kind"], "email": link["email"], "username": user["username"] if user else ""}


@route("/api/links/{token}", "POST")
def link_use(ctx):
    """Use a link: {"password"} for a new password, or {"username", "name", "password"} to join. Signs the person in."""
    link = _open(ctx)
    ctx.con.execute("DELETE FROM links WHERE id=?", (link["id"],))  # undone if something below is refused
    if link["kind"] == "invite":
        options = json.loads(link["options"])
        household = options.get("household_id")
        if household and not ctx.one("SELECT 1 FROM households WHERE id=?", household):
            household = None  # it was deleted since
        ctx.data["email"] = link["email"] or ctx.data.get("email", "")
        user_id = _new_user(ctx, int(bool(options.get("admin"))), household, bool(options.get("manager")))
        _sign_in(ctx, user_id)
        return
    user = ctx.one("SELECT * FROM users WHERE id=? AND active=1", link["user_id"])
    if not user:
        raise Fail("This account is switched off. Ask an admin.", 403)
    ctx.con.execute(
        "UPDATE users SET password=? WHERE id=?", (_password(ctx.data.get("password")), user["id"])
    )
    for table in ("sessions", "companions"):  # whoever knew the old password is out
        ctx.con.execute(f"DELETE FROM {table} WHERE user_id=?", (user["id"],))
    _sign_in(ctx, user["id"])


# --- the mail server -----------------------------------------------------------------------------


@route("/api/settings/mail-test", "POST", "admin", slow=True)
def mail_test(ctx):
    """Try out a mail server before saving it, by mailing {"to"}. Takes the same names as the settings."""
    trial, locked = dict(ctx.settings), db.locked_settings()
    names = ("mail_method", "smtp_host", "smtp_port", "smtp_security", "smtp_user", "mail_from")
    for name in (*names, "ms_tenant", "ms_client_id"):
        if name in ctx.data and name not in locked:
            trial[name] = mail.CHECKS.get(name, str)(ctx.text(name, 300))
    if "smtp_password" not in locked:
        if ctx.text("smtp_password", 500):
            trial["smtp_password"] = ctx.text("smtp_password", 500)
        elif trial["smtp_host"] != ctx.settings["smtp_host"]:
            trial["smtp_password"] = ""  # the saved one belongs to the saved server
    if "ms_client_secret" not in locked:
        if ctx.text("ms_client_secret", 500):
            trial["ms_client_secret"] = ctx.text("ms_client_secret", 500)
        elif trial["ms_client_id"] != ctx.settings["ms_client_id"]:
            trial["ms_client_secret"] = ""
    if trial["mail_method"] == "microsoft":
        if not all(trial[name] for name in mail.NEEDED["microsoft"]):
            raise Fail("Fill in the directory ID, the application ID and the client secret first.")
    elif not trial["smtp_host"]:
        raise Fail("Fill in the mail server first.")
    if not trial["mail_from"]:
        raise Fail("Fill in the address the mail comes from.")
    to = mail.address(ctx.text("to", 200, "Where should the test go?"))
    text = f"This is a test from {trial['site_name']}. Mail works."
    html = documents.html_page("Test", f"<p>{escape(text)}</p>")
    mail.send(trial, [mail.compose(trial, to, f"Test from {trial['site_name']}", text, html)])
    return {"to": to}
