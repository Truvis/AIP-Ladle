"""Accounts and sign-in.

Passwords are stored as scrypt hashes, which are slow to guess on purpose. Signing in creates a random token
that is kept in a cookie; the database only holds a hash of it, so a stolen database can't be used to sign in.
"""

import base64
import hashlib
import hmac
import ipaddress
import secrets
import threading
import time

COOKIE = "ladle_session"
SESSION_DAYS = 90
DAY = 86400  # seconds

# scrypt settings: about 32 MB of memory and a tenth of a second for each try.
_COST = {"n": 2**15, "r": 8, "p": 1, "maxmem": 2**26 + 2**20}


# --- passwords -----------------------------------------------------------------------------------

# Each try takes 32 MB, so only a few are worked out at a time. Otherwise a flood of sign-ins could use up all memory.
_working = threading.BoundedSemaphore(4)


def hash_password(password):
    """Turn a password into text that can be stored: "scrypt$<salt>$<hash>"."""
    salt = secrets.token_bytes(16)
    with _working:
        hashed = hashlib.scrypt(password.encode("utf-8", "replace"), salt=salt, **_COST)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(hashed).decode()


def check_password(password, stored):
    """Whether a password matches what hash_password() returned."""
    _, salt, expected = stored.split("$")
    with _working:
        hashed = hashlib.scrypt(password.encode("utf-8", "replace"), salt=base64.b64decode(salt), **_COST)
    return hmac.compare_digest(hashed, base64.b64decode(expected))


# Checked when a user name doesn't exist, so that takes as long as a wrong password and gives nothing away.
_NOBODY = hash_password("no such user")


# --- sessions ------------------------------------------------------------------------------------


def _digest(token):
    """The form in which a session token is stored."""
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()


def start_session(con, user_id):
    """Sign someone in. Returns the token for the cookie. Also clears out sessions that have run out."""
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    con.execute("DELETE FROM sessions WHERE expires_at<?", (now,))
    con.execute(
        "INSERT INTO sessions(token_hash, user_id, expires_at) VALUES(?,?,?)",
        (_digest(token), user_id, now + SESSION_DAYS * DAY),
    )
    return token


def end_all(con, user_id):
    """Sign somebody out everywhere, and take back the keys of their browser extensions.

    For when a password changes or somebody is switched off: whoever knew the old password is out, whichever way they came.
    """
    for table in ("sessions", "companions"):
        con.execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,))


def end_session(con, token):
    """Sign out one device."""
    con.execute("DELETE FROM sessions WHERE token_hash=?", (_digest(token or ""),))


def user_for(con, token):
    """The signed-in user as a dict, or None. Using the site at least once a season keeps someone signed in."""
    if not token:
        return None
    now = int(time.time())
    row = con.execute(
        "SELECT u.*, s.expires_at FROM sessions s JOIN users u ON u.id=s.user_id "
        "WHERE s.token_hash=? AND s.expires_at>? AND u.active=1",
        (_digest(token), now),
    ).fetchone()
    if row and row["expires_at"] - now < (SESSION_DAYS - 7) * DAY:  # at most one write a week
        con.execute(
            "UPDATE sessions SET expires_at=? WHERE token_hash=?", (now + SESSION_DAYS * DAY, _digest(token))
        )
        con.commit()
    if row and row["last_seen"] < time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(now - 3600)):
        con.execute("UPDATE users SET last_seen=CURRENT_TIMESTAMP WHERE id=?", (row["id"],))
        con.commit()
    return dict(row) if row else None


def new_link(con, kind, hours, user_id=None, email="", options="{}"):
    """Make a link that works once: an invitation, or for a new password. Returns its token; only a hash is kept."""
    token, now = secrets.token_urlsafe(32), int(time.time())
    con.execute("DELETE FROM links WHERE expires_at<?", (now,))
    if user_id:  # a newer link replaces the older ones
        con.execute("DELETE FROM links WHERE user_id=? AND kind=?", (user_id, kind))
    con.execute(
        "INSERT INTO links(token_hash, kind, user_id, email, options, expires_at) VALUES(?,?,?,?,?,?)",
        (_digest(token), kind, user_id, email, options, now + hours * 3600),
    )
    return token


def link_for(con, token):
    """The row of a link that still works, or None."""
    row = con.execute(
        "SELECT * FROM links WHERE token_hash=? AND expires_at>?", (_digest(token), int(time.time()))
    ).fetchone()
    return dict(row) if row else None


# --- the browser extension -----------------------------------------------------------------------


def new_companion(con, user_id):
    """Make a key for the browser extension of one person. Returns it; the database only keeps a hash."""
    token = secrets.token_urlsafe(32)
    con.execute("INSERT INTO companions(user_id, token_hash) VALUES(?,?)", (user_id, _digest(token)))
    return token


def companion_for(con, header):
    """The person whose extension sends a request with this Authorization header, or None."""
    kind, _, token = (header or "").partition(" ")
    if kind != "Bearer" or not token:
        return None
    row = con.execute(
        "SELECT u.*, c.id AS companion FROM companions c JOIN users u ON u.id=c.user_id WHERE c.token_hash=? AND u.active=1",
        (_digest(token),),
    ).fetchone()
    if row:
        con.execute(
            "UPDATE companions SET last_used=CURRENT_TIMESTAMP WHERE id=? AND last_used<datetime('now','-1 hour')",
            (row["companion"],),
        )
        con.commit()
    return dict(row) if row else None


# --- limiting guesses ----------------------------------------------------------------------------
#
# Counts are kept in memory: a restart forgets them, which is fine for slowing down guessing.

WINDOW = 900  # seconds that an attempt counts for
PER_NAME = 8  # wrong passwords for one user name from one address
PER_ADDRESS = 100  # wrong passwords from one address. Behind some routers a whole household shares one.
REGISTRATIONS = 10  # new accounts from one address


def home_of(address):
    """The part of an address that stands for one home or server, for counting.

    With IPv6 everybody gets billions of addresses, so counting for each of them would stop nobody. The first half is what a
    provider gives to one customer.
    """
    try:
        found = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return address[:60]
    if found.version == 4 or found.ipv4_mapped:
        return str(getattr(found, "ipv4_mapped", None) or found)
    return str(ipaddress.ip_network((found, 64), strict=False))


_attempts: dict[tuple, list[float]] = {}  # (address, what) -> times
_lock = threading.Lock()


def _recent(key):
    """How many attempts of one kind still count. Call while holding the lock."""
    return sum(1 for moment in _attempts.get(key, []) if time.time() - moment < WINDOW)


def _count(*keys):
    """Record an attempt, and drop the ones that no longer matter so the list can't grow for ever."""
    now = time.time()
    with _lock:
        for key in [k for k, times in _attempts.items() if now - times[-1] > WINDOW]:
            del _attempts[key]
        for key in keys:
            _attempts.setdefault(key, []).append(now)


def too_many_guesses(address, username):
    """Whether sign-in should be refused for now, before the password is even looked at."""
    with _lock:
        return (
            _recent((address, "user", username.lower())) >= PER_NAME
            or _recent((address, "any")) >= PER_ADDRESS
        )


def too_many_registrations(address):
    """Whether this address has made too many accounts. Each call counts as an attempt."""
    _count((address, "register"))
    with _lock:
        return _recent((address, "register")) > REGISTRATIONS


def too_many(what, address, most):
    """Whether something else is asked for too often from an address or for a person. Each call counts."""
    _count((address, what))
    with _lock:
        return _recent((address, what)) > most


def forget_failures():
    """Start counting again from zero."""
    with _lock:
        _attempts.clear()


def login(con, address, username, password):
    """The user as a dict if the name and password are right, otherwise None. Wrong guesses are counted.

    An email address works as well as the user name.
    """
    row = con.execute("SELECT * FROM users WHERE username=? AND active=1", (username,)).fetchone()
    if not row and "@" in username:
        row = con.execute(
            "SELECT * FROM users WHERE email=? COLLATE NOCASE AND email<>'' AND active=1", (username,)
        ).fetchone()
    matches = check_password(password, row["password"] if row else _NOBODY)
    if not row or not matches:
        _count((address, "user", username.lower()), (address, "any"))
        return None
    with _lock:
        _attempts.pop((address, "user", username.lower()), None)
    return dict(row)
