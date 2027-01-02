"""A thin layer over Starlette. Each address is handled by a plain function that gets a Ctx and returns data.

    @route("/api/pantry", need="user")
    def pantry(ctx):
        return {"foods": ctx.all("SELECT ...", ctx.hid)}

The layer takes care of everything the handlers have in common: who is signed in, whether they are allowed,
opening and closing the database, reading the request, and turning errors into answers.
"""

import json
import logging
import math
import secrets
import sqlite3

from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from . import auth, config, db

log = logging.getLogger("ladle")
routes: list[Route] = []  # filled by @route, read by main.py
described: list[dict] = []  # the same routes with what docs/make_api.py needs to describe them

BIGGEST_ID = 2**53  # beyond this, JavaScript can't tell neighbouring numbers apart


class Fail(Exception):
    """Stops a request with a message for the person.

    status: the HTTP status, 400 unless given.
    extra:  more fields for the answer, such as code="blocked", which the interface acts on.
    """

    def __init__(self, message, status=400, **extra):
        """message: what to tell people. extra: more for the program, sent along with it"""
        super().__init__(message)
        self.status, self.extra = status, extra


# --- reading values that came from outside -------------------------------------------------------


def as_id(value):
    """A row id from a request, or 0 if it isn't one. No row has id 0, so a look-up simply finds nothing."""
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    return number if 0 < number <= BIGGEST_ID else 0


def as_number(value, most=1000):
    """A positive number up to `most`, or None. Refuses NaN and infinity, which would break the JSON answer."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and 0 < number <= most else None


# --- context -------------------------------------------------------------------------------------


class Ctx:
    """Everything a handler needs to know about one request.

    con       database connection. Saved when the handler returns, undone if it raises.
    user      the signed-in user's row as a dict, or None
    settings  the site's settings (see db.DEFAULTS)
    data      what was sent: a JSON object, or the fields of a form
    files     uploaded files: {"file": [(name, bytes), ...]}
    path      values from the address, such as {"id": 3}
    query     values after "?"
    cookies   cookies to set with the answer. None removes one.
    """

    def __init__(self, request, con, user, settings, data, files):
        """Made by handle() below for each request, with the person who asks already looked up."""
        self.request, self.con, self.user, self.settings = request, con, user, settings
        self.data, self.files = data, files
        self.path = request.path_params if request else {}  # there is no request for work in the background
        self.query = request.query_params if request else {}
        self.cookies: dict[str, str | None] = {}

    @property
    def uid(self):
        """The signed-in user's id, or None."""
        return self.user["id"] if self.user else None

    @property
    def hid(self):
        """The signed-in user's household id. Only for handlers that need a user."""
        return self.user["household_id"]

    @property
    def admin(self):
        """Whether the signed-in user is an admin."""
        return bool(self.user and self.user["is_admin"])

    @property
    def ip(self):
        """The visitor's address, used to limit password guesses."""
        forwarded = self.request.headers.get("x-forwarded-for") if config.TRUST_PROXY else None
        if forwarded:  # the last entry was added by our own proxy; earlier ones could be made up
            return auth.home_of(forwarded.split(",")[-1].strip())
        return auth.home_of(self.request.client.host if self.request.client else "?")

    @property
    def https(self):
        """Whether the visitor is using https, so the cookie can insist on it."""
        forwarded = config.TRUST_PROXY and self.request.headers.get("x-forwarded-proto") == "https"
        return self.request.url.scheme == "https" or forwarded

    def lock(self):
        """Take the database's write lock now, instead of at the first change.

        Between reading something and changing it, nobody else can then change it too. Handlers get this by
        default (see route()); only those marked slow need to call it.
        """
        if not self.con.in_transaction:
            self.con.execute("BEGIN IMMEDIATE")

    def one(self, sql, *args):
        """The first row of a query as a dict, or None."""
        row = self.con.execute(sql, args).fetchone()
        return dict(row) if row else None

    def all(self, sql, *args):
        """All rows of a query as a list of dicts."""
        return [dict(row) for row in self.con.execute(sql, args)]

    def text(self, key, limit=300, required=None, default=""):
        """A piece of text that was sent, trimmed.

        limit:    the most characters to accept
        required: the message to stop with if it is empty
        default:  used when the field wasn't sent at all
        """
        value = self.data.get(key, default)
        value = str(value).strip() if isinstance(value, (str, int, float)) else ""
        if required and not value:
            raise Fail(required)
        if len(value) > limit:
            raise Fail(f"That's too long. The limit is {limit} characters.")
        return value

    def items(self, key):
        """A list that was sent. Anything else counts as empty."""
        value = self.data.get(key)
        return value if isinstance(value, list) else []

    def ids(self, key, most=500):
        """A list of row ids that was sent, without the ones that can't be ids. More than `most` are refused, because
        leaving some out without a word would look as if all were done."""
        sent = self.items(key)
        if len(sent) > most:
            raise Fail(f"That's {len(sent):,}. Choose up to {most:,} at a time.")
        return [number for number in map(as_id, sent) if number]


# --- reading a request ---------------------------------------------------------------------------

TOO_LARGE = f"That's too large. The limit is {config.MAX_UPLOAD // 1048576} MB."
UNREADABLE = "That request couldn't be read."
MOST_FROM_STRANGERS = (
    64 * 1024
)  # bytes. Without an account there is nothing to send but a name and a password


async def _read_json(request, most):
    """The JSON object in a request. Stops as soon as it is larger than `most` bytes, whatever size it claimed to be."""
    pieces, size = [], 0
    async for piece in request.stream():
        size += len(piece)
        if size > most:
            raise Fail(TOO_LARGE, 413)
        pieces.append(piece)
    raw = b"".join(pieces)
    if not raw:
        return {}
    try:
        # NUL characters turn up in some pages and cut text short in places, so they are dropped.
        data = json.loads(raw.replace(b"\\u0000", b""))
        # Half of an emoji ("\\ud83c") is valid JSON, but can't be stored.
        json.dumps(data, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError) as e:
        raise Fail(UNREADABLE) from e
    if not isinstance(data, dict):
        raise Fail(UNREADABLE)
    return data


async def _read_form(request):
    """The fields and files of an uploaded form, as (data, files)."""
    if not request.headers.get("content-length"):  # browsers always send it; without it the size is unknown
        raise Fail(UNREADABLE, 411)
    data, files = {}, {}
    try:
        async with request.form(max_files=30, max_part_size=config.MAX_UPLOAD) as form:
            for name, value in form.multi_items():
                if hasattr(value, "read"):
                    files.setdefault(name, []).append((value.filename, await value.read()))
                else:
                    data[name] = value
    except HTTPException as e:  # a form that is broken, or has far too many files
        raise Fail(UNREADABLE) from e
    return data, files


DISK_FULL = "The server's disk is almost full, so nothing more can be added. An admin has to make room first."
LOOK_EVERY = 50_000_000  # bytes of a large file between two looks at how full the disk is


async def _read_to_disk(request):
    """A large file that was sent as it is, as (data, files) with the place on disk instead of its bytes.

    Its name is in the address (?name=...), because the whole body is the file. The handler moves it away; if it
    doesn't, the endpoint removes it.
    """
    config.QUEUE_DIR.mkdir(parents=True, exist_ok=True)
    said = request.headers.get("content-length") or ""
    if not config.has_room(int(said) if said.isdecimal() else 0):
        raise Fail(DISK_FULL, 507)
    place, size = config.QUEUE_DIR / f"upload-{secrets.token_urlsafe(12)}", 0
    try:
        with place.open("wb") as file:
            async for piece in request.stream():
                size += len(piece)
                if size > config.MAX_IMPORT:
                    raise Fail(f"That's too large. The limit is {config.MAX_IMPORT // 1048576} MB.", 413)
                if size // LOOK_EVERY != (size - len(piece)) // LOOK_EVERY and not config.has_room():
                    raise Fail(DISK_FULL, 507)
                file.write(piece)
    except BaseException:
        place.unlink(missing_ok=True)
        raise
    return dict(request.query_params), {"file": [(request.query_params.get("name") or "file", place)]}


async def _read_request(request, need, to_disk=False):
    """What was sent, as (data, files)."""
    if to_disk:
        return await _read_to_disk(request)
    most = config.MAX_UPLOAD if need else MOST_FROM_STRANGERS
    said = request.headers.get("content-length") or "0"
    if not said.isdecimal() or int(said) > most:
        raise Fail(TOO_LARGE, 413)
    if need and request.headers.get("content-type", "").startswith("multipart/"):
        return await _read_form(request)
    return await _read_json(request, most), {}


def _person(con, request, need, companion):
    """Who asks, as a row of users, or None. Refuses somebody who isn't allowed to."""
    user = auth.user_for(con, request.cookies.get(auth.COOKIE))
    if companion and not user:
        user = auth.companion_for(con, request.headers.get("authorization"))
    if need and not user:
        raise Fail("Sign in to do that.", 401)
    if need == "admin" and not user["is_admin"]:
        raise Fail("Only an admin can do that.", 403)
    return user


def _let_in(request, need, companion):
    """Refuse what will be refused anyway before reading what was sent, so a stranger can't fill the memory or the disk.

    Also refuses requests that another website made in someone's name: a browser lets another site send a form here with
    the person's cookie, but not add this header.
    """
    if request.headers.get("x-ladle") != "1":
        raise Fail("That request didn't come from the app.", 403)
    if need:
        with db.session() as con:
            _person(con, request, need, companion)


# --- routes --------------------------------------------------------------------------------------


def _set_cookies(ctx, answer):
    """Put a handler's cookies on its answer. Scripts can't read them, and other sites can't send them."""
    for name, value in ctx.cookies.items():
        answer.set_cookie(
            name,
            value or "",
            max_age=auth.SESSION_DAYS * auth.DAY if value else 0,
            httponly=True,
            samesite="lax",
            secure=ctx.https,
        )


def route(path, method="GET", need=None, slow=False, companion=False, to_disk=False):
    """Connect an address to the function below it.

    path:   for example "/api/recipes/{id:int}"
    method: GET only reads. Everything else may change something.
    need:   who may use it. None is anyone, "user" is signed in, "admin" is admins.
    slow:   for handlers that wait on something else, such as another website. Changes normally hold the
            database's write lock from start to finish, so two at once can't trip over each other. A slow one
            would make everybody wait, so it takes the lock itself, once it has what it needs (ctx.lock()).

    companion: also open to the browser extension, which sends a key instead of a cookie (see companion.py)
    to_disk: the body is one large file, which is written to the disk instead of read into memory

    The function returns something that can be sent as JSON, nothing (which answers {"ok": true}), or a
    Starlette Response. To refuse, it raises Fail.
    """

    def decorate(handler):
        """Wraps one function and adds its address to `routes`."""

        def work(request, data, files):
            """Runs in a worker thread, because the database and pictures would hold up other visitors."""
            with db.session() as con:
                user = _person(con, request, need, companion)
                ctx = Ctx(request, con, user, db.get_settings(con), data, files)
                if method != "GET" and not slow:
                    ctx.lock()
                result = handler(ctx)
            answer = result if isinstance(result, Response) else JSONResponse(result or {"ok": True})
            _set_cookies(ctx, answer)
            return answer

        async def endpoint(request):
            """Reads the request, runs the handler, and turns anything that goes wrong into an answer."""
            files: dict = {}
            try:
                data: dict = {}
                if method != "GET":
                    await run_in_threadpool(_let_in, request, need, companion)
                    data, files = await _read_request(request, need, to_disk)
                return await run_in_threadpool(work, request, data, files)
            except Fail as e:
                return JSONResponse({"error": str(e), **e.extra}, e.status)
            except OverflowError:  # a number in the address too large for the database: nothing has that id
                return JSONResponse({"error": "Not found."}, 404)
            except sqlite3.OperationalError as e:
                log.exception("%s %s", method, request.url.path)
                busy = "locked" in str(e)
                text = (
                    "The site is busy. Try again in a moment." if busy else "The database couldn't be used."
                )
                return JSONResponse({"error": text}, 503)
            except Exception:
                log.exception("%s %s", method, request.url.path)
                text = "Something went wrong on the server. The log has the details."
                return JSONResponse({"error": text}, 500)
            finally:
                for _, place in files.get("file", []) if to_disk else []:
                    place.unlink(missing_ok=True)  # unless the handler moved it

        routes.append(Route(path, endpoint, methods=[method]))
        described.append({"path": path, "method": method, "need": need, "handler": handler})
        return handler

    return decorate
