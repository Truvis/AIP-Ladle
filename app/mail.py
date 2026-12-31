"""Sends mail through a mail server that an admin sets up under Settings, or in the environment (SMTP_HOST and so on).

Nothing is mailed until that is done. Everything that sends goes through send(), which turns the errors of mail servers
into sentences somebody can act on. There are two ways, chosen with "mail_method":

    smtp       any mail server, with or without a user name and password
    microsoft  Exchange Online (Microsoft 365). It no longer takes a password from programs, unless an admin there allows it
               again. Instead, an app is registered in the directory, and Ladle signs in as that app and sends through
               Microsoft Graph. That needs neither SMTP nor a password of a person.
"""

import base64
import re
import smtplib
import ssl
import threading
import time
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import formatdate, make_msgid
from urllib.parse import quote, urlsplit

import requests

from .download import is_outside
from .web import Fail

WAIT = 20  # seconds for the mail server to answer
ADDRESS = re.compile(r"[^\s@<>()\[\],;:\"\\]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9.-]{0,250}[A-Za-z0-9])?")


# Where Microsoft hands out keys to apps, and where mail is sent from
MICROSOFT_SIGN_IN = "https://login.microsoftonline.com"
MICROSOFT_GRAPH = "https://graph.microsoft.com"
MICROSOFT_MOST = 3_900_000  # bytes in one request. Graph refuses more than 4 MB
NEEDED = {
    "smtp": ("smtp_host",),
    "microsoft": ("ms_tenant", "ms_client_id", "ms_client_secret"),
}


def enabled(settings):
    """Whether mail can be sent."""
    needed = NEEDED.get(settings["mail_method"], ("smtp_host",))
    return all(settings[name] for name in (*needed, "mail_from"))


def address(text):
    """An email address, checked as far as that is possible without mailing it. Raises Fail if it can't be one."""
    text = str(text).strip()
    if len(text) > 200 or not ADDRESS.fullmatch(text) or ".." in text:
        raise Fail(f"“{text[:80]}” isn't an email address.")
    return text


def _port(value):
    """Check the port of a mail server."""
    if not str(value).isdigit() or not 0 < int(value) < 65536:
        raise Fail("The port is a number, usually 587 or 465.")
    return str(int(value))


def _security(value):
    """Check how the connection is protected."""
    if value not in ("starttls", "ssl", "none"):
        raise Fail("Choose how the connection is protected.")
    return value


def _host(value):
    """Check the name of a mail server."""
    if value and not re.fullmatch(r"[A-Za-z0-9.:\[\]_-]+", value):
        raise Fail("The mail server is a name such as smtp.example.com, without http:// or a port.")
    return value


def _site_url(value):
    """Check the address of this site."""
    if value and not re.fullmatch(r"https?://[^\s/?#]+(?:/[^\s?#]*)?", value):
        raise Fail("The address of this site should look like https://recipes.example.com")
    return value.rstrip("/")


def _method(value):
    """Check the way mail is sent."""
    if value not in NEEDED:
        raise Fail("Choose how mail is sent.")
    return value


GUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"


def _tenant(value):
    """Check the name of a Microsoft directory. It becomes a part of an address, so nothing else may be in it."""
    if value and not re.fullmatch(rf"{GUID}|[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", value):
        raise Fail(
            "The directory (tenant) ID looks like 1a2b3c4d-0000-0000-0000-1a2b3c4d5e6f, or is a name such as example.com."
        )
    return value


def _client(value):
    """Check the number of an app that is registered with Microsoft."""
    if value and not re.fullmatch(GUID, value):
        raise Fail("The application (client) ID looks like 1a2b3c4d-0000-0000-0000-1a2b3c4d5e6f.")
    return value


CHECKS = {
    "mail_method": _method,
    "ms_tenant": _tenant,
    "ms_client_id": _client,
    "smtp_host": _host,
    "smtp_port": _port,
    "smtp_security": _security,
    "mail_from": lambda value: address(value) if value else "",
    "site_url": _site_url,
}


def _connect(settings):
    """Open a connection to the mail server and sign in."""
    host, port = settings["smtp_host"], int(settings["smtp_port"] or 587)
    if is_outside(host, port):
        raise Fail(
            "This site works without the internet, so only a mail server on your own network can be used."
        )
    secure = ssl.create_default_context()
    if settings["smtp_security"] == "ssl":
        server = smtplib.SMTP_SSL(host, port, timeout=WAIT, context=secure)
    else:
        server = smtplib.SMTP(host, port, timeout=WAIT)
    try:
        if settings["smtp_security"] == "starttls":
            server.starttls(context=secure)
        if settings["smtp_user"]:
            server.login(settings["smtp_user"], settings["smtp_password"])
    except BaseException:
        server.close()
        raise
    return server


def _explain(problem):
    """What to do about an error of a mail server."""
    said = getattr(problem, "smtp_error", b"")
    said = (said.decode("utf-8", "replace") if isinstance(said, bytes) else str(said)).split("\n")[0][:200]
    if isinstance(problem, smtplib.SMTPAuthenticationError):
        # What Exchange Online says once passwords are switched off for programs
        if re.search(r"5\.7\.(139|30|57)|SmtpClientAuth|basic authentication", said, re.I):
            return (
                "Microsoft 365 doesn't take a password from programs any more, unless an admin there switches it on again. "
                "Choose “Microsoft 365 or Exchange Online” under How mail is sent."
            )
        return (
            "The mail server refused the user name or password. Many services, such as Gmail, need an app password, "
            "which you make in your account there."
        )
    if isinstance(problem, smtplib.SMTPNotSupportedError):
        return "This mail server doesn't offer that kind of protection or sign-in. Try another choice under Security."
    if isinstance(problem, smtplib.SMTPRecipientsRefused):
        return "The mail server refused that address."
    if isinstance(problem, smtplib.SMTPSenderRefused):
        return f"The mail server doesn't let this account send from that address. {said}".strip()
    if isinstance(problem, smtplib.SMTPResponseException):
        return f"The mail server refused: {said}"
    if isinstance(problem, ssl.SSLCertVerificationError):
        return "The mail server's certificate can't be trusted, so nothing was sent. Check the name of the server."
    if isinstance(problem, ssl.SSLError):
        return "The secure connection failed. Port 465 goes with SSL, port 587 with STARTTLS."
    if isinstance(problem, TimeoutError):
        return "The mail server didn't answer. Check the name, the port, and whether your provider blocks it."
    if isinstance(problem, smtplib.SMTPServerDisconnected):
        return "The mail server hung up. Port 465 goes with SSL, port 587 with STARTTLS."
    return "The mail server couldn't be reached. Check its name and port."


def compose(settings, to, subject, text, html="", pictures=None, files=(), sender="", reply_to=""):
    """One message. pictures: {name: JPEG bytes}, shown in the HTML as "cid:name". files: [(name, bytes, type)]."""
    plain = lambda value: re.sub(r"\s+", " ", str(value)).strip()  # a line break would start a new header
    message = EmailMessage()
    message["Subject"] = plain(subject)[:200]
    user, _, domain = settings["mail_from"].rpartition("@")
    message["From"] = Address(plain(sender or settings["site_name"])[:80], user, domain)
    message["To"] = to
    if reply_to:
        message["Reply-To"] = reply_to
    message["Date"] = formatdate(localtime=True)
    message["Message-ID"] = make_msgid(domain=domain)
    message.set_content(text)
    if html:
        message.add_alternative(html, subtype="html")
        for name, data in (pictures or {}).items():
            message.get_payload()[1].add_related(data, "image", "jpeg", cid=f"<{name}>")
    for name, data, kind in files:
        major, _, minor = kind.split(";")[0].partition("/")
        message.add_attachment(data, maintype=major, subtype=minor, filename=name)
    return message


def send(settings, messages):
    """Send messages over one connection. Returns the addresses that were refused. Raises Fail if nothing could be sent."""
    if not enabled(settings):
        raise Fail("Mail isn't set up. An admin can do that under Settings, Site and AI.")
    if settings["mail_method"] == "microsoft":
        return _send_with_microsoft(settings, messages)
    refused, sent, problem = [], 0, None
    try:
        with _connect(settings) as server:
            for message in messages:
                try:
                    server.send_message(message, from_addr=settings["mail_from"])
                    sent += 1
                except (smtplib.SMTPRecipientsRefused, smtplib.SMTPDataError) as e:
                    refused.append(message["To"])
                    problem = e
    except (smtplib.SMTPException, OSError) as e:
        if not sent:
            raise Fail(_explain(e), 502) from e
    if not sent and problem:
        raise Fail(_explain(problem), 502)
    return refused


# --- Exchange Online -----------------------------------------------------------------------------

_keys: dict[tuple, tuple[str, float]] = {}  # (directory, app, secret) -> (key, until when it works)
_keys_lock = threading.Lock()

# The numbers with which Microsoft's sign-in says what is wrong, and what to do about it
SIGN_IN_PROBLEMS = {
    "7000215": "Microsoft doesn't accept the client secret. Copy its Value, not its Secret ID.",
    "7000222": "The client secret has expired. Make a new one for the app in Microsoft Entra, and fill it in here.",
    "700016": "Microsoft doesn't know that application (client) ID in this directory.",
    "90002": "Microsoft doesn't know that directory (tenant) ID.",
    "900023": "Microsoft doesn't know that directory (tenant) ID.",
    "7000112": "The app is switched off in Microsoft Entra.",
}
TOO_LARGE = (
    "Microsoft 365 takes messages of up to about 2 MB with attachments this way. "
    "Send fewer recipes, or leave out the attached file."
)


def _contact(address, **what):
    """Send a request to Microsoft. Returns its answer, whatever its status."""
    if is_outside(urlsplit(address).hostname):
        raise Fail("This site works without the internet, so mail can't go through Microsoft 365.")
    try:
        return requests.post(address, timeout=(10, 60), allow_redirects=False, **what)
    except requests.RequestException as e:
        raise Fail("Microsoft 365 couldn't be reached. Check the server's connection.", 502) from e


def _microsoft_key(settings):
    """A key to send mail with, for the app that an admin registered. It is good for about an hour."""
    who = tuple(settings[name] for name in NEEDED["microsoft"])
    with _keys_lock:
        key, until = _keys.get(who, ("", 0))
        if time.time() < until:
            return key
    answer = _contact(
        f"{MICROSOFT_SIGN_IN}/{who[0]}/oauth2/v2.0/token",
        data={
            "grant_type": "client_credentials",
            "client_id": who[1],
            "client_secret": who[2],
            "scope": "https://graph.microsoft.com/.default",
        },
    )
    try:
        said = answer.json()
    except ValueError:
        said = {}
    if not answer.ok or not said.get("access_token"):
        found = re.search(r"AADSTS(\d+)", str(said.get("error_description") or ""))
        text = SIGN_IN_PROBLEMS.get(found[1] if found else "")
        code = f" ({found[0]})" if found else ""
        raise Fail(text or f"Microsoft refused the app's sign-in{code}. Check the three values.", 502)
    with _keys_lock:
        _keys.clear()  # there is only ever one app in use
        _keys[who] = (said["access_token"], time.time() + int(said.get("expires_in") or 3600) - 300)
    return said["access_token"]


def _explain_microsoft(settings, answer):
    """What to do about a refusal of Microsoft Graph."""
    try:
        error = answer.json().get("error") or {}
    except (ValueError, AttributeError):
        error = {}
    code, said = str(error.get("code") or ""), str(error.get("message") or "")[:200]
    if answer.status_code == 413 or "MessageSize" in code:
        return TOO_LARGE
    if answer.status_code == 429:
        return "Microsoft 365 asks to slow down. Try again in a few minutes."
    if answer.status_code == 403:
        return (
            f"The app may not send as {settings['mail_from']}. In Microsoft Entra it needs the application permission "
            "Mail.Send (not the delegated one) with admin consent. If its mailboxes were limited, this one has to be among them."
        )
    if answer.status_code == 404 or code in ("MailboxNotEnabledForRESTAPI", "ErrorInvalidUser"):
        return f"{settings['mail_from']} isn't a mailbox in that directory. A shared mailbox works too."
    if answer.status_code == 401:
        return (
            "Microsoft no longer accepts the app's key. Try again, and check the three values if it goes on."
        )
    return f"Microsoft 365 refused the message ({answer.status_code}). {said}".strip()


def _send_with_microsoft(settings, messages):
    """The same as send(), through Microsoft Graph. Whether an address exists only turns out later, by mail to the sender."""
    address = f"{MICROSOFT_GRAPH}/v1.0/users/{quote(settings['mail_from'], safe='@')}/sendMail"
    refused, sent, problem = [], 0, ""
    for message in messages:
        body = base64.b64encode(message.as_bytes(policy=SMTP))
        if len(body) > MICROSOFT_MOST:
            refused, problem = [*refused, message["To"]], TOO_LARGE
            continue
        for _ in range(2):
            headers = {"Authorization": f"Bearer {_microsoft_key(settings)}", "Content-Type": "text/plain"}
            answer = _contact(address, data=body, headers=headers)
            if answer.status_code != 401:
                break
            with _keys_lock:  # taken back before its time, so ask for another one
                _keys.clear()
        if answer.status_code == 202:
            sent += 1
        else:
            refused, problem = [*refused, message["To"]], _explain_microsoft(settings, answer)
    if not sent and problem:
        raise Fail(problem, 502)
    return refused
