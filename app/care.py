"""Looking after the site by itself: checking that nothing is broken, keeping the database in shape, and throwing away what
nobody needs any more.

Once a day, after the nightly backup, daily() does all of this. What it finds is kept and shown under Settings, Tools. When
something needs a person, admins also see a mark on that tab, and get a message if the site can send mail.

What is thrown away is only what has run out or was done with long ago. Recipes, notes, lists and the calendar are never
touched.
"""

import contextlib
import json
import logging
import shutil
import sqlite3
import tempfile
import time
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

from . import config, db, images, mail
from .web import Fail, route

log = logging.getLogger("ladle.care")

KEEP_ADDRESSES = 730  # days to suggest an address that somebody mailed something to
KEEP_DONE = 30  # days that links that were added stay on the import list
LITTLE_SPACE = 1_000_000_000  # bytes. Below this much free disk space, somebody should know.
WASTE = 0.2  # part of the database file that is empty before it is packed together
BIG_STEPS = 7  # days between checks that read everything

# --- looking for trouble -------------------------------------------------------------------------


def check_database(con):
    """What is wrong with the database: damage to its file, and rows that point at something that is gone."""
    problems = [row[0] for row in con.execute("PRAGMA integrity_check(20)") if row[0] != "ok"]
    return problems + [
        f"{row[0]}: row {row[1]} points at something that is gone"
        for row in con.execute("PRAGMA foreign_key_check").fetchmany(20)
    ]


def lost_pictures(con):
    """The ids of pictures that have lost one of their files."""
    return [
        row["id"]
        for row in con.execute("SELECT id FROM images").fetchall()
        if not all(images.path(row["id"], size).exists() for size in images.SIZES)
    ]


def mend_pictures(con):
    """Make the small version of pictures again that lost it, from the large one. Returns how many."""
    made = 0
    for row in con.execute("SELECT id FROM images").fetchall():
        if not images.path(row["id"], "card").exists() and images.path(row["id"]).exists():
            try:
                images.make_card(row["id"])
                made += 1
            except Exception:  # Pillow raises many different errors for damaged files
                log.exception("The picture %s can't be read", row["id"])
    return made


def mend_links(con):
    """Clear rows that point at something that is gone, the way the database does it when that is deleted. Returns how many.

    It happens when a file was changed with another program, or came out of a damaged disk. What is cleared belongs to a
    recipe, person or list that is no longer there, so nobody could see it anyway.
    """
    mended = 0
    for table, row, _, number in con.execute("PRAGMA foreign_key_check").fetchall():
        link = [one for one in con.execute(f"PRAGMA foreign_key_list({table})") if one["id"] == number][0]
        if row is None:
            continue
        if link["on_delete"] == "CASCADE":
            mended += con.execute(f"DELETE FROM {table} WHERE rowid=?", (row,)).rowcount
        elif link["on_delete"] == "SET NULL":
            mended += con.execute(f"UPDATE {table} SET {link['from']}=NULL WHERE rowid=?", (row,)).rowcount
    return mended


def check_backup(file):
    """Try out a backup without putting it back: {"recipes"} with how many are in it. Raises Fail if it couldn't be restored.

    A backup that nobody ever opened is a hope rather than a backup. This unpacks the database in it, has SQLite go through
    all of it, and compares every file with its checksum.
    """
    try:
        with zipfile.ZipFile(file) as archive, tempfile.TemporaryDirectory(dir=config.DATA_DIR) as folder:
            if broken := archive.testzip():
                raise Fail(f"{file.name} is damaged: {broken} can’t be read.")
            archive.extract("ladle.db", folder)
            with contextlib.closing(sqlite3.connect(Path(folder) / "ladle.db")) as con:
                if con.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
                    raise Fail(f"The database in {file.name} is damaged.")
                return {"recipes": con.execute("SELECT COUNT(*) FROM recipes").fetchone()[0]}
    except (OSError, zipfile.BadZipFile, KeyError, sqlite3.DatabaseError) as e:
        raise Fail(f"{file.name} is damaged, and can’t be restored.") from e


def newest_backup():
    """The latest nightly backup, or None."""
    return max(config.BACKUP_DIR.glob("ladle-*.zip"), default=None)


def find_problems(con, thorough):
    """Everything that needs a person, as sentences. thorough: also read the whole database and look for lost pictures."""
    problems = []
    if config.KEEP_BACKUPS > 0:
        latest = newest_backup()
        if not latest or latest.name[6:16] < (date.today() - timedelta(2)).isoformat():
            when = f"The last one is from {latest.name[6:16]}" if latest else "There is none yet"
            problems.append(f"The nightly backup isn’t being made. {when}. The log says why.")
        else:
            try:
                found = check_backup(latest)
                here = con.execute("SELECT COUNT(*) FROM recipes").fetchone()[0]
                if here > 20 and found["recipes"] < here / 2:
                    problems.append(
                        f"The last backup has {found['recipes']} recipes, and there are {here} here."
                    )
            except Fail as e:
                problems.append(str(e))
    free = shutil.disk_usage(config.DATA_DIR).free
    needed = max(LITTLE_SPACE, 2 * (latest.stat().st_size if config.KEEP_BACKUPS > 0 and latest else 0))
    if free < needed:
        problems.append(
            f"The disk is nearly full: {free / 1e9:.1f} GB is free. Without room, nothing can be saved."
        )
    if thorough:
        if damage := check_database(con):
            problems.append(f"The database is damaged. Restore a backup. Found: {'; '.join(damage[:3])}")
        if lost := lost_pictures(con):
            problems.append(
                f"{len(lost)} {'picture has' if len(lost) == 1 else 'pictures have'} lost their file. "
                "A backup with pictures brings them back."
            )
    return problems


# --- keeping it in shape -------------------------------------------------------------------------


def throw_away(con):
    """Remove what has run out or was done with long ago. Returns how many rows went."""
    gone = 0
    for sql, *values in (
        ("DELETE FROM sessions WHERE expires_at<unixepoch()",),
        ("DELETE FROM links WHERE expires_at<unixepoch()",),
        ("DELETE FROM sent_mail WHERE created_at<datetime('now', ?)", f"-{KEEP_ADDRESSES} days"),
        # A list of links that are all dealt with is cleared by the next one. This is for somebody who never adds another.
        (
            "DELETE FROM import_queue WHERE state IN ('added','duplicate','opened') AND file='' AND recipe_id IS NOT NULL "
            "AND recipe_id IN (SELECT id FROM recipes WHERE created_at<datetime('now', ?))",
            f"-{KEEP_DONE} days",
        ),
    ):
        gone += con.execute(sql, values).rowcount
    return gone


def tidy_database(thorough):
    """Keep the database quick: a compact search index, no large holes in the file, and no statistics.

    SQLite can collect statistics about its tables to plan searches with (ANALYZE, PRAGMA optimize). Without them it goes by
    the indexes, which were made for these searches, and that works as well for five recipes as for five thousand. With them,
    somebody who starts small and then brings in thousands of recipes gets searches that take seconds, because the plans are
    still those for a few. So they are removed if something made them.
    """
    con = db.connect()
    try:
        if con.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_stat1'").fetchone():
            con.execute("DELETE FROM sqlite_stat1")
        if thorough:
            con.execute("INSERT INTO recipe_fts(recipe_fts) VALUES('optimize')")
            con.commit()
            pages, empty = (
                con.execute(f"PRAGMA {name}").fetchone()[0] for name in ("page_count", "freelist_count")
            )
            room = shutil.disk_usage(config.DATA_DIR).free > 3 * config.DB_PATH.stat().st_size
            if pages > 1000 and empty > WASTE * pages and room:  # packing makes a copy first
                con.execute("VACUUM")
        con.commit()
        con.execute(
            "PRAGMA wal_checkpoint(TRUNCATE)"
        )  # puts recent changes in the main file, and empties theirs
    except sqlite3.OperationalError as e:  # somebody is saving something, so it has to wait until tomorrow
        log.info("The database wasn't tidied: %s", e)
    finally:
        con.close()


# --- once a day ----------------------------------------------------------------------------------


def _said(con):
    """What the last round found."""
    row = con.execute("SELECT value FROM settings WHERE key='care'").fetchone()
    return json.loads(row["value"]) if row else {}


def problems(con):
    """The problems that the last round found."""
    return _said(con).get("problems", [])


def daily(now=False):
    """Look after the site, unless that was done today already. now: do it in any case, and read everything."""
    today = date.today()
    with db.session() as con:
        before = _said(con)
        if before.get("day") == today.isoformat() and not now:
            return
        last_full = before.get("thorough") or "2000-01-01"
        thorough = now or (today - date.fromisoformat(last_full)).days >= BIG_STEPS
        removed = throw_away(con)
    tidy_database(thorough)
    with db.session() as con:
        found = find_problems(con, thorough)
        if not thorough:  # what only the thorough check can see still stands until it says otherwise
            found += [one for one in before.get("lasting", []) if one not in found]
        report = {
            "day": today.isoformat(),
            "at": datetime.now().isoformat(timespec="seconds"),
            "thorough": today.isoformat() if thorough else last_full,
            "problems": found,
            "lasting": [one for one in found if "lost their file" in one or "database is damaged" in one],
            "removed": removed,
        }
        db.set_setting(con, "care", report)
        news = [one for one in found if one not in before.get("problems", [])]
        settings = db.get_settings(con)
        to = [
            row["email"]
            for row in con.execute("SELECT email FROM users WHERE is_admin=1 AND active=1 AND email<>''")
        ]
    for problem in found:
        log.warning("%s", problem)
    if news and to and settings["mail_problems"] and mail.enabled(settings):
        _tell(settings, to, news)


def _tell(settings, to, news):
    """Mail the admins about new problems. Each is only mentioned once, not every day until it is solved."""
    site = settings["site_name"]
    link = f"{settings['site_url'].rstrip('/')}/settings/tools" if settings["site_url"] else ""
    text = "\n\n".join([f"{site} found something that needs your attention:", *news, link]).strip()
    try:
        mail.send(settings, [mail.compose(settings, one, f"{site} needs attention", text) for one in to])
    except Fail as e:
        log.warning("The admins couldn't be told: %s", e)


@route("/api/care", need="admin")
def report(ctx):
    """How the site is doing: what the last daily round found ("problems"), when it was ("at"), how large the database is, how
    much disk space is "free", and the latest "backup"."""
    latest = newest_backup()
    said = _said(ctx.con)
    return {
        "at": said.get("at", ""),
        "problems": said.get("problems", []),
        "removed": said.get("removed", 0),
        "size": config.DB_PATH.stat().st_size,
        "free": shutil.disk_usage(config.DATA_DIR).free,
        "backup": {"day": latest.name[6:16], "size": latest.stat().st_size} if latest else None,
        "keep": config.KEEP_BACKUPS,
    }


@route("/api/care", "POST", "admin", slow=True)
def look_now(ctx):
    """Look after the site now instead of tonight, and read everything. Answers like GET."""
    from . import manage  # here, because that module needs this one

    started = time.monotonic()
    manage.nightly_backup(look=True)  # does nothing when there is a good one from today
    daily(now=True)
    log.info("The site was looked after in %.1f s", time.monotonic() - started)
    return report(ctx)


@route("/api/care/pictures", "POST", "admin", slow=True)
def pictures_again(ctx):
    """Forget the pictures that lost their file, so that "Get missing data from the original websites" gets them again. Returns how many."""
    from . import manage  # here, because that module needs this one

    forgotten = manage.forget_lost_pictures()
    daily(now=True)
    return {"forgotten": forgotten}
