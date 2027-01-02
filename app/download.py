"""Downloads pages and pictures from links that people paste.

Everything that this program itself gets from the internet for an import goes through fetch(). It refuses private
addresses, follows redirects with care, limits size and time, and explains problems in plain words.
"""

import ipaddress
import re
import socket
import time
from urllib.parse import urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3 import HTTPConnectionPool, HTTPSConnectionPool

from . import config

# Many sites turn away anything that doesn't look like a browser, and compare all of these with each other. So they are
# what a real one sends, complete and in agreement. If the first is refused, the second is tried.
ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8"
BROWSERS = (
    {
        "sec-ch-ua": '"Chromium";v="148", "Google Chrome";v="148", "Not/A)Brand";v="99"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "Upgrade-Insecure-Requests": "1",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/148.0.0.0 Safari/537.36",
        "Accept": ACCEPT,
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-User": "?1",
        "Sec-Fetch-Dest": "document",
        "Accept-Language": "en-US,en;q=0.9",
    },
    {
        "Sec-Fetch-Dest": "document",
        "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
        "Version/26.0 Mobile/15E148 Safari/604.1",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-Mode": "navigate",
        "Accept-Language": "en-US,en;q=0.9",
    },
)
CHROME_VERSION = "148"  # in the first of them


def follow_version(name):
    """Name the version of the browser that runs beside Ladle ("Chrome/152.0.1.2"), so that ours doesn't grow old."""
    global CHROME_VERSION
    found = re.match(r"(?:Headless)?Chrom(?:e|ium)/(\d{2,3})\.", name or "")
    if found and found[1] != CHROME_VERSION:
        for header in ("sec-ch-ua", "User-Agent"):
            BROWSERS[0][header] = BROWSERS[0][header].replace(CHROME_VERSION, found[1])
        CHROME_VERSION = found[1]


MAX_PAGE, MAX_IMAGE = 8_000_000, 25_000_000  # bytes
MAX_REDIRECTS, MAX_SECONDS = 6, 60


class ImportProblem(Exception):
    """A recipe couldn't be read. The message is for the person; the code tells the interface what to offer.

    Codes: bad_url, unreachable, missing, blocked, private, too_large, no_recipe, offline
    """

    def __init__(self, message, code="unreadable"):
        """message: what to tell people. code: the kind of problem, such as "refused", for the program."""
        super().__init__(message)
        self.code = code


# --- checking addresses --------------------------------------------------------------------------
#
# The server opens links that people paste. Without care, someone could paste "http://192.168.1.1/" and use this
# server to look at machines on the owner's own network. So an address is checked twice: by name before
# connecting, and again on the open connection, because a name can answer differently the second time.

PRIVATE = "That link points to a private network address, so it was not opened."


TRANSLATED = ipaddress.ip_network(
    "64:ff9b::/96"
)  # "64:ff9b::192.168.1.1" becomes 192.168.1.1 on some networks


def is_public(ip):
    """Whether an IP address is on the open internet, rather than on a home network or this machine."""
    address = ipaddress.ip_address(ip.split("%")[0])  # "fe80::1%eth0" carries an interface name
    if address.version == 6:  # some carry an older address inside, which is where they really lead
        inside = [address.ipv4_mapped, address.sixtofour, *(address.teredo or ())]
        if address in TRANSLATED:
            inside.append(ipaddress.ip_address(int(address) & 0xFFFFFFFF))
        if any(one and not (one.is_global and not one.is_multicast) for one in inside):
            return False
        address = address.ipv4_mapped or address
    return address.is_global and not address.is_multicast


class _PrivateAddress(Exception):
    """Raised inside the HTTP library when a connection turns out to lead to a private address."""


def _checked(connection_class):
    """A version of an HTTP connection that refuses private addresses at the moment it connects.

    Checking here, before anything is sent, is the only reliable place: once an answer has arrived the
    connection may already be closed, and its address is gone.
    """

    class Checked(connection_class):
        """The connection with the check added."""

        def _new_conn(self):
            """Connect, and hang up if that led to a computer in this home instead of one on the internet."""
            sock = super()._new_conn()
            if not is_public(sock.getpeername()[0]):
                sock.close()
                raise _PrivateAddress
            return sock

    return Checked


class _CheckedHTTPPool(HTTPConnectionPool):
    """Hands out checked connections for http."""

    ConnectionCls = _checked(HTTPConnectionPool.ConnectionCls)


class _CheckedHTTPSPool(HTTPSConnectionPool):
    """Hands out checked connections for https."""

    ConnectionCls = _checked(HTTPSConnectionPool.ConnectionCls)


class _CheckedAdapter(HTTPAdapter):
    """Makes `requests` use the checked connections above."""

    def init_poolmanager(self, *args, **kwargs):
        """Use the connections above, which look where they lead."""
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {"http": _CheckedHTTPPool, "https": _CheckedHTTPSPool}


OFFLINE = "This site works without the internet, so it can't open links. Save the page as a file or PDF, and add that."


def is_outside(host, port=443):
    """Whether a machine may not be contacted, because this site keeps to its own network (OFFLINE) and that is elsewhere."""
    if not config.OFFLINE:
        return False
    try:
        found = {entry[4][0] for entry in socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)}
    except (OSError, UnicodeError):
        return True
    return not found or any(is_public(ip) for ip in found)


def check_host(url):
    """First check, by name: the link must be http(s) and lead somewhere public. Raises ImportProblem."""
    try:
        parts = urlparse(url)
        host, port = parts.hostname, parts.port
    except ValueError:  # a port such as ":99999"
        host = port = None
        parts = urlparse("")
    if parts.scheme not in ("http", "https") or not host:
        raise ImportProblem("That doesn't look like a web link. It should start with https://", "bad_url")
    if config.OFFLINE and (not config.ALLOW_PRIVATE_URLS or is_outside(host, port or 443)):
        raise ImportProblem(OFFLINE, "offline")
    if config.ALLOW_PRIVATE_URLS:
        return
    try:
        found = {entry[4][0] for entry in socket.getaddrinfo(host, port or 443, proto=socket.IPPROTO_TCP)}
    except (OSError, UnicodeError) as e:
        raise ImportProblem(f"Couldn't find {host}. Check the link for typos.", "unreachable") from e
    if not found or not all(is_public(ip) for ip in found):
        raise ImportProblem(PRIVATE, "private")


def _is_private(error):
    """Whether our own refusal is somewhere behind an error from the HTTP library, which wraps it."""
    while error:
        if isinstance(error, _PrivateAddress):
            return True
        reason = getattr(error, "reason", None)
        error = reason if isinstance(reason, Exception) else error.__cause__ or error.__context__
    return False


# --- downloading ---------------------------------------------------------------------------------


def fetch(url, limit=MAX_PAGE, accept=None, referer=None):
    """Download a page or picture the plain way, as one browser and, if that is refused, as another.

    The arguments and what comes back are those of _fetch_as(). Sites that want a browser that also runs their scripts
    need browser.py.
    """
    refusal = None
    for headers in BROWSERS:
        try:
            return _fetch_as(headers, url, limit, accept, referer)
        except ImportProblem as e:
            if e.code != "blocked":
                raise
            refusal = refusal or e
    raise refusal


def _fetch_as(browser, url, limit, accept, referer):
    """Download a page or picture.

    Redirects are followed one at a time, so each new address goes through the same checks.

    browser: one of BROWSERS, the headers to send
    url:    the link, starting with http:// or https://
    limit:  the most bytes to accept
    accept: the Accept header, when asking for something other than a web page
    referer: the page a picture is on. Many sites only give their pictures to a browser that names it.

    Returns (bytes, final address, content type). Raises ImportProblem with an explanation and a code.
    """
    headers = dict(browser)
    if accept:  # a picture on a page, rather than a page somebody goes to
        headers.update({"Accept": accept, "Sec-Fetch-Dest": "image", "Sec-Fetch-Mode": "no-cors"})
        headers["Sec-Fetch-Site"] = "cross-site"
        for name in ("Sec-Fetch-User", "Upgrade-Insecure-Requests"):
            headers.pop(name, None)
    if referer:
        headers["Referer"] = referer
    with requests.Session() as session:
        # A proxy makes the connection for us, so only the check by name is possible then.
        if not config.ALLOW_PRIVATE_URLS and not requests.utils.get_environ_proxies(url):
            session.mount("http://", _CheckedAdapter())
            session.mount("https://", _CheckedAdapter())
        for _ in range(MAX_REDIRECTS):
            check_host(url)
            try:
                answer = session.get(
                    url, headers=headers, timeout=(8, 20), stream=True, allow_redirects=False
                )
            except _PrivateAddress as e:
                raise ImportProblem(PRIVATE, "private") from e
            except (requests.RequestException, UnicodeError) as e:
                if _is_private(e):
                    raise ImportProblem(PRIVATE, "private") from e
                text = "The site didn't answer. It may be down, or the link may be wrong."
                raise ImportProblem(text, "unreachable") from e
            with answer:
                if answer.is_redirect:
                    url = urljoin(url, answer.headers["Location"])
                    continue
                _check_status(answer)
                return _read(answer, limit), url, answer.headers.get("Content-Type", "")
    raise ImportProblem("That link redirects too many times.", "unreachable")


def _check_status(answer):
    """Turn a refusal from the site into words, and a code that lets the interface offer another way."""
    if answer.status_code in (429, 503):
        raise ImportProblem("This site is busy or asks us to slow down. Try again in a few minutes.", "busy")
    if answer.status_code in (401, 402, 403, 406, 451):
        raise ImportProblem("This site only opens its pages in a real browser.", "blocked")
    if answer.status_code in (404, 410):
        raise ImportProblem("The site says that page doesn't exist.", "missing")
    if not answer.ok:
        raise ImportProblem(f"The site answered with an error ({answer.status_code}).", "unreachable")


def _read(answer, limit):
    """Read an answer in pieces, giving up as soon as it is too large or takes too long in total."""
    pieces, size, started = [], 0, time.monotonic()
    try:
        for piece in answer.iter_content(65536):
            pieces.append(piece)
            size += len(piece)
            if size > limit:
                raise ImportProblem("That page is too large to import.", "too_large")
            if time.monotonic() - started > MAX_SECONDS:  # a site could send one byte a second for ever
                raise ImportProblem("The site is too slow to answer.", "unreachable")
    except requests.RequestException as e:
        raise ImportProblem("The connection dropped before the page finished loading.", "unreachable") from e
    return b"".join(pieces)
