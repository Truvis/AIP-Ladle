"""Sends mail through a mail server that an admin sets up under Settings, or in the environment (SMTP_HOST and so on).

Nothing is mailed until that is done. Everything that sends goes through send(), which turns the errors of mail servers
into sentences somebody can act on.
"""

import re
import smtplib
import ssl
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from .download import is_outside
from .web import Fail

WAIT = 20  # seconds for the mail server to answer
ADDRESS = re.compile(r"[^\s@<>()\[\],;:\"\\]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9.-]{0,250}[A-Za-z0-9])?")


def enabled(settings):
    """Whether mail can be sent."""
    return bool(settings["smtp_host"] and settings["mail_from"])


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


CHECKS = {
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
