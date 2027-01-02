"""Managing people, invitations, forgotten passwords, and everything that goes out by mail."""

import base64
import email
import http.server
import json
import re
import smtplib
import socketserver
import threading
import time
from email import policy
from urllib.parse import parse_qsl

import pytest
from conftest import Client

from app import accounts, auth, db, mail


class Mailbox:
    """A mail server for the tests. Keeps every message with whom it went to."""

    def __init__(self):
        self.mails, self.signed_in = [], []
        box = self

        class Talk(socketserver.StreamRequestHandler):
            """One connection, in the language of mail servers."""

            def say(self, text):
                self.wfile.write(text.encode() + b"\r\n")

            def handle(self):
                self.say("220 hello")
                to = []
                while line := self.rfile.readline().decode("utf-8", "replace").strip():
                    word = line.upper()
                    if word.startswith("EHLO"):
                        self.wfile.write(b"250-hello\r\n250-AUTH PLAIN\r\n250 8BITMIME\r\n")
                    elif word.startswith("AUTH"):
                        box.signed_in.append(line)
                        self.say("235 ok" if "AGdvb2QA" in line else "535 wrong")  # "\0good\0..."
                    elif word.startswith("RCPT"):
                        to.append(line[9:-1])
                        self.say("550 nobody here" if "nobody" in line else "250 ok")
                    elif word == "DATA":
                        self.say("354 go on")
                        data = b""
                        while (part := self.rfile.readline()) != b".\r\n":
                            data += part[1:] if part.startswith(b"..") else part
                        box.mails.append((to, email.message_from_bytes(data, policy=policy.default)))
                        to = []
                        self.say("250 ok")
                    elif word == "QUIT":
                        return self.say("221 bye")
                    else:
                        self.say("250 ok")

        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Talk)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def next(self, count=1):
        """Wait for some messages and take them out. For one, just the message."""
        end = time.time() + 5
        while len(self.mails) < count and time.time() < end:
            time.sleep(0.02)
        assert len(self.mails) == count, self.mails
        taken = [message for _, message in self.mails]
        self.mails.clear()
        return taken[0] if count == 1 else taken


@pytest.fixture(scope="module")
def box():
    mailbox = Mailbox()
    yield mailbox
    mailbox.server.shutdown()


@pytest.fixture
def mailing(people, box):
    """The site with a mail server set up, and switched off again afterwards."""
    auth.forget_failures()
    values = {"smtp_host": "127.0.0.1", "smtp_port": str(box.port), "smtp_security": "none"}
    values |= {"mail_from": "recipes@home.test", "site_url": "https://food.test/"}
    people["admin"]("PUT", "/api/settings", values)
    box.mails.clear()
    yield box
    people["admin"]("PUT", "/api/settings", {"smtp_host": "", "smtp_user": "", "site_url": ""})
    with db.session() as con:
        con.execute("DELETE FROM sent_mail")
        con.execute("UPDATE users SET email=''")


def link_in(message):
    """The path of the link in a message."""
    return re.search(r"https://food\.test(/\S+)", message.get_body(("plain",)).get_content())[1]


def new_recipe(who, title="Pie", **more):
    body = {
        "title": title,
        "ingredients": ["2 cups flour", "1 egg"],
        "steps": ["Mix the flour and egg."],
        **more,
    }
    return who("POST", "/api/recipes", body)["id"]


# --- the mail server -----------------------------------------------------------------------------


def test_trying_out_the_mail_server(people, box):
    admin = people["admin"]
    values = {
        "smtp_host": "127.0.0.1",
        "smtp_port": str(box.port),
        "smtp_security": "none",
        "mail_from": "a@b.test",
    }
    test = lambda status=200, **changes: admin(
        "POST", "/api/settings/mail-test", {**values, "to": "me@b.test", **changes}, status
    )
    assert test()["to"] == "me@b.test" and box.next()["Subject"].startswith("Test from")
    assert admin.get("/api/settings")["settings"]["smtp_host"] == ""  # only tried, not saved
    assert "app password" in test(502, smtp_user="bad", smtp_password="x")["error"]
    test(smtp_user="good", smtp_password="secret"), box.next()
    assert "protection" in test(502, smtp_security="starttls")["error"]
    assert "Port 465" in test(502, smtp_security="ssl")["error"]
    assert "couldn't be reached" in test(502, smtp_port="1")["error"]
    assert "refused that address" in test(502, to="nobody@b.test")["error"]
    assert "isn't an email address" in test(400, to="me")["error"]
    assert (
        "Where should" in test(400, to="")["error"]
        and "mail server first" in test(400, smtp_host="")["error"]
    )
    assert (
        "a number" in test(400, smtp_port="x")["error"]
        and "without http" in test(400, smtp_host="http://x/")["error"]
    )
    people["ana"]("POST", "/api/settings/mail-test", {}, status=403)


def test_the_password_stays_on_the_server(people, box):
    admin = people["admin"]
    admin("PUT", "/api/settings", {"smtp_host": "mail.test", "smtp_password": "hush"})
    shown = admin.raw("GET", "/api/settings")
    assert "hush" not in shown.text and shown.json()["settings"]["smtp_password_set"] is True
    # A test with another server doesn't get the password of this one
    body = {
        "smtp_host": "127.0.0.1",
        "smtp_port": str(box.port),
        "smtp_security": "none",
        "smtp_user": "good",
    }
    box.signed_in.clear()
    admin("POST", "/api/settings/mail-test", {**body, "mail_from": "a@b.test", "to": "c@b.test"})
    box.next()
    assert not any("aHVzaA" in line for line in box.signed_in)
    admin("PUT", "/api/settings", {"smtp_host": "other.test"})  # and saving another one forgets it
    assert admin.get("/api/settings")["settings"]["smtp_password_set"] is False
    admin("PUT", "/api/settings", {"smtp_host": ""})


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "me",
        "a@b@c",
        "a b@c.test",
        "a@b\nBcc: x@y.test",
        "a@b..test",
        "<a@b.test>",
        "a@b,c@d",
        "x" * 200 + "@b.c",
    ],
)
def test_what_isnt_an_address(bad):
    with pytest.raises(mail.Fail):
        mail.address(bad)


def test_a_title_cant_add_headers():
    settings = {**db.DEFAULTS, "mail_from": "a@b.test"}
    message = mail.compose(settings, "c@d.test", "Pie\r\nBcc: x@y.test", "text", sender='Eve"\r\nX: 1')
    raw = message.as_bytes()
    assert b"\nBcc" not in raw and b"\nX: 1" not in raw and message["Subject"] == "Pie Bcc: x@y.test"


# --- mailing recipes and lists -------------------------------------------------------------------


def test_mailing_a_recipe(people, mailing):
    ana = people["ana"]
    ana("PATCH", "/api/me", {"email": "ana@home.test", "password": "password1"})
    rid = new_recipe(ana, "Crème <b>pie</b>", visibility="private", notes="Best cold.", servings=2)
    answer = ana(
        "POST",
        "/api/recipes/email",
        {
            "ids": [rid],
            "to": "sam@x.test; mia@x.test, sam@x.test",
            "message": "Try <this>",
            "servings": 4,
            "attach": "pdf",
        },
    )
    assert answer == {"sent": 2, "refused": []}
    first, second = mailing.next(2)
    assert {first["To"], second["To"]} == {
        "sam@x.test",
        "mia@x.test",
    }  # each their own, so they don't see each other
    assert (
        first["Reply-To"] == "ana@home.test"
        and "Ana" in first["From"]
        and "recipes@home.test" in first["From"]
    )
    text, html = (first.get_body((kind,)).get_content() for kind in ("plain", "html"))
    assert text.startswith("Try <this>") and "4 cups flour" in text and "Best cold." in text
    assert "Try &lt;this&gt;" in html and "Crème &lt;b&gt;pie" in html and "<script" not in html
    [file] = first.iter_attachments()
    assert file.get_filename().endswith(".pdf") and file.get_content().startswith(b"%PDF")
    assert ana.get("/api/mail/people")["people"][:2] == ["mia@x.test", "sam@x.test"]
    # Somebody else's private recipe can't be sent, and visitors can't send at all
    people["ben"]("POST", "/api/recipes/email", {"ids": [rid], "to": "x@y.test"}, status=404)
    people["guest"]("POST", "/api/recipes/email", {"ids": [rid], "to": "x@y.test"}, status=401)
    ana("DELETE", f"/api/recipes/{rid}")


def test_limits_on_mailing(people, mailing):
    ana = people["ana"]
    rid = new_recipe(ana)
    send = lambda to, status=200, **more: ana(
        "POST", "/api/recipes/email", {"ids": [rid], "to": to, **more}, status
    )
    assert "who should get it" in send(" , ", 400)["error"]
    assert "too many" in send([f"a{n}@x.test" for n in range(21)], 400)["error"]
    assert "format" in send("a@x.test", 400, attach="exe")["error"] and not mailing.mails
    assert send("nobody@x.test", 502) and send("nobody@x.test, a@x.test")["refused"] == ["nobody@x.test"]
    mailing.next()
    with db.session() as con:
        me = con.execute("SELECT id FROM users WHERE username='ana'").fetchone()[0]
        con.executemany("INSERT INTO sent_mail(user_id, address) VALUES(?, 'x@x.test')", [(me,)] * 199)
    assert "Try again tomorrow" in send("a@x.test", 429)["error"] and not mailing.mails
    ana("DELETE", f"/api/recipes/{rid}")


def test_mailing_a_shopping_list(people, mailing):
    ana = people["ana"]
    lid = ana("POST", "/api/lists", {"name": "Saturday", "items": []})["id"]
    ana("POST", f"/api/lists/{lid}/email", {"to": "a@x.test"}, status=400)  # nothing on it
    for text in ("2 lb chicken", "1 cup rice", "3 limes"):
        ana("POST", f"/api/lists/{lid}/items", {"text": text})
    done = next(item for item in ana.get(f"/api/lists/{lid}")["items"] if "lime" in item["name"])
    ana("PATCH", f"/api/lists/{lid}/items/{done['id']}", {"checked": True})
    ana("POST", f"/api/lists/{lid}/email", {"to": "a@x.test", "message": "Thanks!"})
    text = mailing.next().get_body(("plain",)).get_content()
    assert "chicken, 2 lb" in text and "rice, 1 cup" in text and "lime" not in text and "Thanks!" in text
    people["ben"]("POST", f"/api/lists/{lid}/email", {"to": "a@x.test"}, status=404)
    ana("DELETE", f"/api/lists/{lid}")


def test_nothing_is_mailed_before_it_is_set_up(people):
    rid = new_recipe(people["ana"])
    answer = people["ana"]("POST", "/api/recipes/email", {"ids": [rid], "to": "a@x.test"}, status=400)
    assert "isn't set up" in answer["error"] and not people["ana"].get("/api/boot")["mail"]
    people["guest"]("POST", "/api/forgot", {"login": "ana"}, status=400)
    people["ana"]("DELETE", f"/api/recipes/{rid}")


# --- invitations ---------------------------------------------------------------------------------


def test_an_invitation_by_mail(people, server, mailing):
    admin = people["admin"]
    home = next(one["id"] for one in admin.get("/api/users")["households"] if one["name"] == "Next door")
    answer = admin("POST", "/api/invites", {"email": "Kim@x.test", "household_id": home})
    message, kim = mailing.next(), Client(server)
    assert (
        answer["mailed"]
        and message["To"] == "Kim@x.test"
        and "Boss" in message.get_body(("plain",)).get_content()
    )
    path = "/api/links/" + link_in(message).removeprefix("/join/")
    assert kim.get(path) == {"kind": "invite", "email": "Kim@x.test", "username": ""}
    assert "taken" in kim("POST", path, {"username": "ana", "password": "password1"}, status=400)["error"]
    kim(
        "POST",
        path,
        {"username": "kim", "name": "Kim", "password": "password1", "admin": True, "email": "other@x.test"},
    )
    user = kim.get("/api/boot")["user"]
    assert (
        user["name"] == "Kim" and user["email"] == "Kim@x.test" and not user["admin"]
    )  # not what was sent along
    [row] = [one for one in admin.get("/api/users")["users"] if one["username"] == "kim"]
    assert row["household_id"] == home and row["devices"] == 1 and row["last_seen"]
    kim.get(path, status=404)  # it works once
    assert "account already" in admin("POST", "/api/invites", {"email": "kim@x.test"}, status=400)["error"]
    # Signing in works with the address too, in any case
    Client(server)("POST", "/api/login", {"username": "KIM@X.test", "password": "password1"})
    admin("DELETE", f"/api/users/{row['id']}")


def test_an_invitation_to_pass_on(people, server):
    admin = people["admin"]
    answer = admin("POST", "/api/invites", {"admin": True}, headers={"Origin": server})
    assert not answer["mailed"] and answer["link"].startswith(f"{server}/join/")
    path = "/api/links/" + answer["link"].rsplit("/", 1)[1]
    [waiting] = admin.get("/api/users")["invites"]
    admin("DELETE", f"/api/invites/{waiting['id']}")
    Client(server)("POST", path, {"username": "late", "password": "password1"}, status=404)
    people["ana"]("POST", "/api/invites", {}, status=403)
    token = admin("POST", "/api/invites", {})["link"].rsplit("/", 1)[1]
    with db.session() as con:
        assert token not in str(
            [tuple(row) for row in con.execute("SELECT * FROM links")]
        )  # only a hash is kept
        con.execute("UPDATE links SET expires_at=1")
    Client(server).get(f"/api/links/{token}", status=404)


# --- a forgotten password ------------------------------------------------------------------------


def test_forgotten_password(people, server, mailing):
    admin = people["admin"]
    uid = admin("POST", "/api/users", {"username": "leo", "password": "password1", "email": "leo@x.test"})[
        "id"
    ]
    leo, guest = Client(server), Client(server)
    leo("POST", "/api/login", {"username": "leo", "password": "password1"})
    # A made-up address in the request mustn't end up in the mail
    guest(
        "POST",
        "/api/forgot",
        {"login": "LEO@x.test"},
        headers={"Host": "evil.test", "Origin": "https://evil.test"},
    )
    message = mailing.next()
    assert "evil" not in message.as_string() and "leo" in message.get_body(("plain",)).get_content()
    path = "/api/links/" + link_in(message).removeprefix("/reset/")
    assert guest.get(path)["username"] == "leo"
    assert "at least 8" in guest("POST", path, {"password": "short"}, status=400)["error"]
    guest("POST", path, {"password": "password9"})  # still works after a mistake
    assert guest.get("/api/boot")["user"]["username"] == "leo" and leo.get("/api/boot")["user"] is None
    guest("POST", path, {"password": "password7"}, status=404)
    Client(server)("POST", "/api/login", {"username": "leo", "password": "password9"})
    # Nobody can find out who has an account: the answer is the same, and nothing is sent
    assert guest("POST", "/api/forgot", {"login": "ghost"}) == {"ok": True}
    assert guest("POST", "/api/forgot", {"login": "ben"}) == {"ok": True}  # who has no address
    time.sleep(0.3)
    assert not mailing.mails
    for _ in range(3):
        last = guest.raw("POST", "/api/forgot", {"login": "ghost"})
    assert last.status_code == 429
    # An admin can make the link too. A newer one replaces the older
    first = admin("POST", f"/api/users/{uid}/reset")["link"]
    second = admin("POST", f"/api/users/{uid}/reset", {"send": True})
    assert second["mailed"] and link_in(mailing.next()) == second["link"].removeprefix("https://food.test")
    guest.get("/api/links/" + first.rsplit("/", 1)[1], status=404)
    admin("PATCH", f"/api/users/{uid}", {"active": False})
    guest("POST", "/api/links/" + second["link"].rsplit("/", 1)[1], {"password": "password8"}, status=403)
    admin("DELETE", f"/api/users/{uid}")


def test_mail_that_fails_on_the_side_is_only_logged(people, mailing, caplog):
    with db.session() as con:
        uid = con.execute("SELECT id FROM users WHERE username='ben'").fetchone()[0]
        con.execute("UPDATE users SET email='nobody@x.test' WHERE id=?", (uid,))
    accounts._mail_reset(uid)
    accounts._mail_reset(999)
    assert "refused that address" in caplog.text


# --- people --------------------------------------------------------------------------------------


def test_changing_and_deleting_people(people, server):
    admin, ana = people["admin"], people["ana"]
    uid = admin("POST", "/api/users", {"username": "zoe", "name": "Zoe", "password": "password1"})["id"]
    zoe = Client(server)
    zoe("POST", "/api/login", {"username": "zoe", "password": "password1"})
    change = lambda status=200, **values: admin("PATCH", f"/api/users/{uid}", values, status)
    change(name="Zoë", username="zoe2", email="zoe@x.test")
    assert zoe.get("/api/boot")["user"]["name"] == "Zoë"
    change(400, username="ana"), change(400, email="nonsense"), change(400, username="a b")
    admin("PATCH", f"/api/users/{uid}", {"admin": True})
    with db.session() as con:
        assert dict(con.execute("SELECT username, email, is_admin FROM users WHERE id=?", (uid,)).fetchone()) == {
            "username": "zoe2", "email": "zoe@x.test", "is_admin": 1}  # fmt: skip
    # Two people can't have one address, also not as somebody's user name
    assert (
        "that email address"
        in ana("PATCH", "/api/me", {"email": "ZOE@x.test", "password": "password1"}, status=400)["error"]
    )
    assert (
        "email address"
        in admin("POST", "/api/users", {"username": "zoe@x.test", "password": "password1"}, status=400)[
            "error"
        ]
    )
    change(sign_out=True)
    assert zoe.get("/api/boot")["user"] is None
    # Her recipes go to whoever the admin chooses
    zoe("POST", "/api/login", {"username": "zoe2", "password": "password1"})
    public, private = new_recipe(zoe, "Shared", visibility="public"), new_recipe(
        zoe, "Secret", visibility="private"
    )
    ana_id = ana.get("/api/boot")["user"]["id"]
    admin("DELETE", f"/api/users/{uid}", {"to": uid}, status=400)
    admin("DELETE", f"/api/users/{uid}", {"to": 9999}, status=400)
    admin("DELETE", f"/api/users/{uid}", {"to": ana_id})
    assert ana.get(f"/api/recipes/{public}")["can_edit"]
    admin.get(f"/api/recipes/{private}", status=404)
    ana("DELETE", f"/api/recipes/{public}")


def test_your_own_account(people, server):
    other, ana = Client(server), Client(server)
    for one in (other, ana):
        one("POST", "/api/login", {"username": "ana", "password": "password1"})
    assert "current password" in ana("PATCH", "/api/me", {"email": "a@x.test"}, status=400)["error"]
    ana("PATCH", "/api/me", {"email": "a@x.test", "password": "password1"})
    ana(
        "PATCH", "/api/me", {"email": "A@x.test", "name": "Ana"}, status=400
    )  # a change of the address, however small
    ana("PATCH", "/api/me", {"sign_out_others": True})
    assert ana.get("/api/boot")["user"]["email"] == "a@x.test" and other.get("/api/boot")["user"] is None
    ana("PATCH", "/api/me", {"email": "", "password": "password1"})
    people["ana"]("POST", "/api/login", {"username": "ana", "password": "password1"})


def test_households(people):
    admin = people["admin"]
    hid = admin("POST", "/api/households", {"name": "Cabin"})["id"]
    admin("PATCH", f"/api/households/{hid}", {"name": "Lake cabin"})
    assert "Lake cabin" in [one["name"] for one in admin.get("/api/users")["households"]]
    full = next(one["id"] for one in admin.get("/api/users")["households"] if one["people"])
    assert "Take them out first" in admin("DELETE", f"/api/households/{full}", status=400)["error"]
    admin("DELETE", f"/api/households/{hid}")
    admin("PATCH", f"/api/households/{hid}", {"name": "Gone"}, status=404)


def test_backups_hold_no_secrets(people, tmp_path):
    import sqlite3
    import zipfile

    from app import manage

    people["admin"]("PUT", "/api/settings", {"smtp_host": "mail.test", "smtp_password": "hush-hush"})
    people["admin"]("POST", "/api/invites", {})
    manage.make_backup(tmp_path / "copy.zip")
    zipfile.ZipFile(tmp_path / "copy.zip").extract("ladle.db", tmp_path)
    con = sqlite3.connect(tmp_path / "ladle.db")
    assert con.execute("SELECT COUNT(*) FROM links").fetchone()[0] == 0
    assert b"hush-hush" not in (tmp_path / "ladle.db").read_bytes()
    people["admin"]("PUT", "/api/settings", {"smtp_host": ""})


# --- Exchange Online -----------------------------------------------------------------------------

DIRECTORY = "11111111-2222-3333-4444-555555555555"
APP = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


class Microsoft(http.server.BaseHTTPRequestHandler):
    """Stands in for Microsoft's sign-in and for Graph."""

    sent: list = []
    asked = 0
    answer = (202, {})  # to a message

    def log_message(self, *_):
        pass

    def out(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path.endswith("/oauth2/v2.0/token"):
            Microsoft.asked += 1
            said = dict(parse_qsl(body.decode()))
            assert said["grant_type"] == "client_credentials" and said["scope"].endswith("/.default")
            for wrong, code in (("old", 7000222), ("bad", 7000215), ("odd", 1234)):
                if said["client_secret"] == wrong:
                    return self.out(401, {"error": "x", "error_description": f"AADSTS{code}: no"})
            return self.out(200, {"access_token": f"key-{Microsoft.asked}", "expires_in": 3600})
        if self.headers["Authorization"] == "Bearer key-revoked":
            return self.out(401, {"error": {"code": "InvalidAuthenticationToken"}})
        assert self.headers["Content-Type"] == "text/plain"
        message = email.message_from_bytes(base64.b64decode(body), policy=policy.default)
        status, data = Microsoft.answer
        if status == 202:
            Microsoft.sent.append((self.path, message))
        return self.out(status, data)


@pytest.fixture
def microsoft(people, monkeypatch):
    """The site set up to send through Exchange Online."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Microsoft)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setattr(mail, "MICROSOFT_SIGN_IN", address)
    monkeypatch.setattr(mail, "MICROSOFT_GRAPH", address)
    Microsoft.sent, Microsoft.asked, Microsoft.answer = [], 0, (202, {})
    mail._keys.clear()
    values = {"mail_method": "microsoft", "ms_tenant": DIRECTORY, "ms_client_id": APP}
    values |= {"ms_client_secret": "good", "mail_from": "recipes@home.test", "site_url": "https://food.test"}
    people["admin"]("PUT", "/api/settings", values)
    yield Microsoft
    off = {"mail_method": "smtp", "ms_tenant": "", "ms_client_id": "", "mail_from": "", "site_url": ""}
    people["admin"]("PUT", "/api/settings", off)
    server.shutdown()
    with db.session() as con:
        con.execute("DELETE FROM sent_mail")


def test_mail_through_exchange_online(people, microsoft):
    boss = people["admin"]
    assert boss.get("/api/boot")["mail"]
    settings = boss.get("/api/settings")["settings"]
    assert settings["ms_client_secret_set"] and "ms_client_secret" not in settings
    rid = new_recipe(boss, "Crème brûlée")
    said = boss("POST", "/api/recipes/email", {"ids": [rid], "to": "a@x.test, b@x.test", "attach": "pdf"})
    assert said == {"sent": 2, "refused": []} and microsoft.asked == 1  # one key for both
    path, message = microsoft.sent[0]
    assert path == "/v1.0/users/recipes@home.test/sendMail"
    assert message["To"] == "a@x.test" and "Crème brûlée" in message["Subject"]
    assert message["From"].addresses[0].addr_spec == "recipes@home.test"
    assert [part.get_content_type() for part in message.iter_attachments()] == ["application/pdf"]
    boss("DELETE", f"/api/recipes/{rid}")


def test_a_key_that_was_taken_back(people, microsoft):
    who = (DIRECTORY, APP, "good")
    mail._keys[who] = ("key-revoked", time.time() + 999)
    people["admin"]("POST", "/api/settings/mail-test", {"to": "me@x.test"})
    assert len(microsoft.sent) == 1 and microsoft.asked == 1


def test_what_microsoft_refuses(people, microsoft):
    test = lambda status=502, **changes: people["admin"](
        "POST", "/api/settings/mail-test", {"to": "me@x.test", **changes}, status
    )["error"]
    assert "expired" in test(ms_client_secret="old") and "its Value" in test(ms_client_secret="bad")
    assert "AADSTS1234" in test(ms_client_secret="odd")
    for answer, words in (
        ((403, {"error": {"code": "ErrorAccessDenied"}}), "Mail.Send"),
        ((404, {"error": {"code": "ErrorInvalidUser"}}), "isn't a mailbox"),
        ((413, {}), "2 MB"),
        ((429, {}), "slow down"),
        ((500, {"error": {"message": "Oh no"}}), "Oh no"),
        ((400, []), "refused the message"),
    ):
        microsoft.answer = answer
        assert words in test(), words
    assert "tenant" in test(400, ms_tenant="a/b") and "client" in test(400, ms_client_id="x")
    assert "Choose how" in test(400, mail_method="pigeon")
    # A secret goes with its app. For another one it has to be typed again.
    assert "Fill in the directory" in test(400, ms_client_id=APP.replace("a", "f"))
    people["admin"]("PUT", "/api/settings", {"ms_client_id": APP.replace("a", "f")})
    assert not people["admin"].get("/api/settings")["settings"]["ms_client_secret_set"]
    assert not people["admin"].get("/api/boot")["mail"]


def test_messages_that_are_too_large_for_microsoft(people, microsoft, monkeypatch):
    monkeypatch.setattr(mail, "MICROSOFT_MOST", 100)
    said = people["admin"]("POST", "/api/settings/mail-test", {"to": "me@x.test"}, 502)["error"]
    assert "2 MB" in said and not microsoft.sent


def test_microsoft_without_internet(people, microsoft, monkeypatch):
    monkeypatch.setattr(mail, "is_outside", lambda *_: True)
    said = people["admin"]("POST", "/api/settings/mail-test", {"to": "me@x.test"}, 400)["error"]
    assert "without the internet" in said


@pytest.mark.parametrize(
    "words",
    [
        "5.7.139 Authentication unsuccessful, SmtpClientAuthentication is disabled for the Tenant.",
        "5.7.139 Authentication unsuccessful, basic authentication is disabled.",
    ],
)
def test_a_password_that_microsoft_no_longer_takes(words):
    said = mail._explain(smtplib.SMTPAuthenticationError(535, words.encode()))
    assert "Microsoft 365" in said and "How mail is sent" in said
    assert "app password" in mail._explain(smtplib.SMTPAuthenticationError(535, b"5.7.8 Bad password"))


# --- people who manage a household ---------------------------------------------------------------


@pytest.fixture
def family(people, server):
    """Ana manages a household of her own. Ben has nothing to do with it."""
    auth.forget_failures()
    ana, made = people["ana"], []
    home = ana("POST", "/api/households", {"name": "The Reeds"})["id"]

    def join(link, name):
        """Use an invitation as somebody new."""
        client = Client(server)
        token = link.rsplit("/", 1)[1]
        client(
            "POST", f"/api/links/{token}", {"username": name, "name": name.title(), "password": "password1"}
        )
        made.append(client.get("/api/boot")["user"]["id"])
        return client

    yield {"ana": ana, "home": home, "join": join, "path": f"/api/households/{home}"}
    for uid in made:
        people["admin"]("DELETE", f"/api/users/{uid}")
    ana("DELETE", f"/api/households/{home}")


def test_a_manager_invites_people_and_other_managers(people, family):
    ana, path = family["ana"], family["path"]
    link = ana("POST", f"{path}/invites", {"manager": True})["link"]
    assert link.startswith("/join/")  # without an address for the site, the page puts its own in front
    [home] = [one for one in ana.get("/api/households")["households"] if one["id"] == family["home"]]
    assert [(one["email"], one["manager"]) for one in home["invites"]] == [("", 1)]
    cara = family["join"](link, "cara")
    boot = cara.get("/api/boot")
    assert not boot["user"]["admin"] and [one["name"] for one in boot["households"]] == ["The Reeds"]
    # She manages it too, so she can invite somebody herself, who doesn't
    dan = family["join"](cara("POST", f"{path}/invites", {})["link"], "dan")
    assert "Only a manager" in dan("POST", f"{path}/invites", {}, 403)["error"]
    assert "invites" not in dan.get("/api/households")["households"][0]
    [home] = cara.get("/api/households")["households"]
    assert {one["name"]: one["manager"] for one in home["people"]} == {"Ana": 1, "Cara": 1, "Dan": 0}
    people["ben"]("POST", f"{path}/invites", {}, status=404)
    # An admin sees who manages what, for every household, without being in it
    homes = people["admin"].get("/api/users")["households"]
    [seen] = [one for one in homes if one["id"] == family["home"]]
    assert {one["name"]: one["manager"] for one in seen["members"]} == {"Ana": 1, "Cara": 1, "Dan": 0}
    uid = next(one["id"] for one in seen["members"] if one["name"] == "Dan")
    people["admin"]("PATCH", f"{path}/people/{uid}", {"manager": True})
    dan("POST", f"{path}/invites", {})


def test_nobody_becomes_an_admin_through_a_household(family):
    link = family["ana"]("POST", f"{family['path']}/invites", {"admin": True, "household_id": 1})["link"]
    boot = family["join"](link, "eve").get("/api/boot")
    assert not boot["user"]["admin"] and boot["household"] == "The Reeds"


def test_an_invitation_falls_with_whoever_made_it(people, family, server):
    ana, path = family["ana"], family["path"]
    cara = family["join"](ana("POST", f"{path}/invites", {"manager": True})["link"], "cara")
    link = cara("POST", f"{path}/invites", {})["link"]
    uid = cara.get("/api/boot")["user"]["id"]
    Client(server).get(f"/api/links/{link[6:]}")
    ana("PATCH", f"{path}/people/{uid}", {"manager": False})
    Client(server).get(f"/api/links/{link[6:]}", 404)
    ana("PATCH", f"{path}/people/{uid}", {"manager": True})
    people["admin"]("PUT", "/api/settings", {"managers_invite": False})
    try:
        Client(server).get(f"/api/links/{link[6:]}", 404)
        assert "only an admin" in ana("POST", f"{path}/invites", {}, 403)["error"]
        people["admin"]("POST", f"{path}/invites", {})
    finally:
        people["admin"]("PUT", "/api/settings", {"managers_invite": True})
    Client(server).get(f"/api/links/{link[6:]}")


def test_taking_back_an_invitation(people, family, server, monkeypatch):
    ana, path = family["ana"], family["path"]
    link = ana("POST", f"{path}/invites", {})["link"]
    find = lambda: next(
        one for one in ana.get("/api/households")["households"] if one["id"] == family["home"]
    )["invites"]
    number = find()[0]["id"]
    other = people["ben"]("POST", "/api/households", {"name": "Elsewhere"})["id"]
    people["ben"](
        "DELETE", f"/api/households/{other}/invites/{number}"
    )  # his household, but not his invitation
    assert find()
    ana("DELETE", f"{path}/invites/{number}")
    assert not find()
    Client(server).get(f"/api/links/{link[6:]}", 404)
    people["ben"]("DELETE", f"/api/households/{other}")
    monkeypatch.setattr(accounts, "MOST_INVITES", 1)
    ana("POST", f"{path}/invites", {})
    assert "Take some back" in ana("POST", f"{path}/invites", {}, 400)["error"]


def test_a_manager_mails_an_invitation(family, mailing):
    ana, path = family["ana"], family["path"]
    assert ana("POST", f"{path}/invites", {"email": "fay@x.test"})["mailed"]
    message = mailing.next()
    assert "The Reeds" in message.get_body(("plain",)).get_content() and link_in(message).startswith("/join/")
    # Without the address of the site a link in mail would lead nowhere, so there is only one to pass on
    with db.session() as con:
        db.set_setting(con, "site_url", "")
    evil = {"X-Ladle": "1", "Origin": "https://evil.test"}
    said = ana.raw("POST", f"{path}/invites", {"email": "gus@x.test"}, headers=evil).json()
    assert not said["mailed"] and said["link"].startswith("/join/") and not mailing.mails


def test_an_admin_adds_a_manager(people):
    boss = people["admin"]
    home = boss("POST", "/api/households", {"name": "The Birds", "join": False})["id"]
    ids = [
        boss(
            "POST",
            "/api/users",
            {"username": name, "password": "password1", "household_id": home, "manager": name == "ivy"},
        )["id"]
        for name in ("hal", "ivy")
    ]
    [seen] = [one for one in boss.get("/api/users")["households"] if one["id"] == home]
    assert [one["manager"] for one in seen["members"]] == [1, 1]  # the first one in it always is
    for uid in ids:
        boss("DELETE", f"/api/users/{uid}")
    boss("DELETE", f"/api/households/{home}")


def test_cookies_of_a_deleted_account(people, monkeypatch):
    """The browser container is told to forget somebody who is deleted. If it doesn't answer, they are deleted all the same."""
    from app import browser, config, download

    asked = []

    def forget(who):
        """Stands in for the browser container: notes who it is asked about, and fails."""
        asked.append(who)
        raise download.ImportProblem("It isn't running.", "unreachable")

    monkeypatch.setattr(config, "BROWSER_URL", "http://browser.test")
    monkeypatch.setattr(browser, "forget", forget)
    boss = people["admin"]
    made = boss("POST", "/api/users", {"username": "gone", "name": "Gone", "password": "password1"})
    number = made.get("id") or next(
        one["id"] for one in boss.get("/api/users")["users"] if one["username"] == "gone"
    )
    boss("DELETE", f"/api/users/{number}")
    for _ in range(50):
        if asked:
            break
        time.sleep(0.05)
    assert len(asked) == 1
    assert "gone" not in {one["username"] for one in boss.get("/api/users")["users"]}
