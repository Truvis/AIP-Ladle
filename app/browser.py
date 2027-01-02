"""Asks the browser that runs beside Ladle to open a page or picture, for sites that refuse a plain request.

The browser is a small server of its own (browser/serve.py), in a container without access to Ladle's data. It is
optional: without BROWSER_URL, everything here says that there is none, and Ladle goes on as if nobody had asked.
"""

import threading
from contextlib import nullcontext

import requests

from . import config, download
from .download import MAX_IMAGE, MAX_PAGE, ImportProblem, check_host

# Questions that may be there at once. The rest waits here, where waiting doesn't count as an answer that never came
_places = threading.BoundedSemaphore(4)

WAIT = (5, 90)  # seconds to connect, and to get an answer. The browser itself gives up well before that.


def available():
    """Whether this site has a browser to ask. It may still be switched off or starting."""
    return bool(config.BROWSER_URL)


def _ask(address, limit, **question):
    """Send a question to the browser's server. Returns its answer, or raises ImportProblem."""
    if "url" in question:
        check_host(question["url"])  # the browser checks as well, at the moment it connects
    try:
        with _places if address in ("open", "picture") else nullcontext(), requests.Session() as session:
            session.trust_env = False  # it is next door, so never through a proxy
            answer = session.post(f"{config.BROWSER_URL}/{address}", json=question, timeout=WAIT)
    except requests.RequestException as e:
        raise ImportProblem("The browser that opens such pages isn't running.", "no_browser") from e
    download.follow_version(answer.headers.get("X-Browser", ""))
    if answer.ok:
        if len(answer.content) > limit * 2:  # JSON takes more room than the page itself
            raise ImportProblem("That page is too large to import.", "too_large")
        return answer
    try:
        problem = answer.json()
    except ValueError:
        problem = {}
    raise ImportProblem(
        problem.get("error") or "The browser couldn't open that page.", problem.get("code") or "unreachable"
    )


def open_page(url, who=""):
    """A page as it is once its scripts have run. Returns (html, final address).

    who: the person it is for, because each has cookies of their own there
    """
    page = _ask("open", MAX_PAGE, url=url, who=who).json()
    return page["html"], page["url"]


def picture(url, page="", who=""):
    """The bytes of a picture, opened with the cookies the browser got on its page."""
    return _ask("picture", MAX_IMAGE, url=url, page=page, who=who).content


def visit(step, who, **said):
    """A page that a person looks at and clicks in. See /visit in browser/serve.py, whose answer this returns.

    step: "" to open one, or look, do, take or end
    """
    return _ask(f"visit/{step}".rstrip("/"), MAX_PAGE, who=who, **said).json()


def forget(who):
    """Throw away the cookies that sites gave to somebody."""
    _ask("forget", MAX_PAGE, who=who)


def health():
    """The browser's name and version, or None when it doesn't answer."""
    if not available():
        return None
    try:
        with requests.Session() as session:
            session.trust_env = False
            answer = session.get(f"{config.BROWSER_URL}/health", timeout=(3, 30))
        return answer.json().get("browser") if answer.ok else None
    except (requests.RequestException, ValueError):
        return None
