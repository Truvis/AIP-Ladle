"""Settings that come from the environment, read once when the app starts.

These are the ones that have to be known before the database opens, or that only the person running the
server should decide. Everything else is changed in the app itself, under Settings (see DEFAULTS in db.py).
"""

import os
import shutil
from pathlib import Path


def _bool(name, default=False):
    """Read an on/off setting. "1", "true", "yes" and "on" mean on; anything else means off."""
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))  # the one folder that has to be kept
IMAGE_DIR = DATA_DIR / "images"
BACKUP_DIR = DATA_DIR / "backups"
QUEUE_DIR = DATA_DIR / "queue"  # files that are waiting to be imported
DB_PATH = DATA_DIR / "ladle.db"

# For a server that has to keep to itself. Nothing on the internet is contacted then, whatever somebody asks for: no links,
# no AI or mail server outside your own network. Without it, Ladle only goes out when a person asks for something there.
OFFLINE = _bool("OFFLINE")

# Only needed if a recipe site lives on your own network. Off by default, so that nobody can use the
# importer to reach other machines on it.
ALLOW_PRIVATE_URLS = _bool("ALLOW_PRIVATE_URLS")

# The browser that runs beside Ladle, for sites that refuse a plain request (see browser.py). Empty or "off" means none.
BROWSER_URL = os.environ.get("BROWSER_URL", "").strip().rstrip("/")
if BROWSER_URL.lower() in ("off", "false", "no", "0", "none"):
    BROWSER_URL = ""
if OFFLINE:  # its only use is to open pages on the internet
    BROWSER_URL = ""

# Set this when a reverse proxy sits in front of the app and sets X-Forwarded-For and X-Forwarded-Proto.
# Without a proxy anyone could send those headers themselves, so they are ignored by default.
TRUST_PROXY = _bool("TRUST_PROXY")

KEEP_BACKUPS = int(os.environ.get("KEEP_BACKUPS") or 7)  # nightly backups to keep; 0 turns them off
MAX_UPLOAD = int(os.environ.get("MAX_UPLOAD_MB") or 20) * 1024 * 1024  # bytes in one request
# The export of another app holds all its photos, so that may be larger. It goes straight to the disk.
MAX_IMPORT = int(os.environ.get("MAX_IMPORT_MB") or 2000) * 1024 * 1024

# How many pages are read at the same time in the background. 0 means that Ladle finds out by itself (see workers.py).
WORKERS = os.environ.get("WORKERS", "").strip()
WORKERS = min(32, int(WORKERS)) if WORKERS.isdigit() else 0

SPARE = (
    300 * 1024 * 1024
)  # bytes that are always left free, so that the database and the nightly backup go on working


def has_room(more=0):
    """Whether the disk has room for this many bytes more. Yes if that can't be found out."""
    try:
        return shutil.disk_usage(DATA_DIR).free - more > SPARE
    except OSError:
        return True
