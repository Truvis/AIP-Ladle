"""The daily care of a site: backups that are tried out, damage that is found, and old things that are thrown away."""

import json
import os
import shutil
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest

import make
from app import care, config, db, images, mail, manage
from app.web import Fail


@pytest.fixture
def nightly(people, tmp_path, monkeypatch):
    """An empty folder for backups, and nothing known about earlier rounds."""
    monkeypatch.setattr(config, "BACKUP_DIR", tmp_path)
    with db.session() as con:
        con.execute("DELETE FROM settings WHERE key='care'")
        con.execute("DELETE FROM images WHERE recipe_id IS NULL")
    yield tmp_path
    with db.session() as con:
        con.execute("DELETE FROM settings WHERE key='care'")


def spoil(file):
    """Damage the database inside a backup, the way a bad disk does: the file is there, and its contents are not."""
    with zipfile.ZipFile(file) as archive:
        rest = {name: archive.read(name) for name in archive.namelist()}
    whole = rest["ladle.db"]
    rest["ladle.db"] = whole[:4096] + b"\xff" * (len(whole) // 2) + whole[4096 + len(whole) // 2 :]
    with zipfile.ZipFile(file, "w") as archive:
        for name, content in rest.items():
            archive.writestr(name, content)


def test_a_backup_is_tried_out(nightly):
    manage.nightly_backup()
    made = care.newest_backup()
    with db.session() as con:
        assert care.check_backup(made)["recipes"] == con.execute("SELECT COUNT(*) FROM recipes").fetchone()[0]
    spoil(made)
    with pytest.raises(Fail):
        care.check_backup(made)
    made.write_bytes(made.read_bytes()[:-500])  # cut off, as when a disk runs full
    with pytest.raises(Fail):
        care.check_backup(made)


def test_a_damaged_backup_does_not_push_out_good_ones(nightly, monkeypatch):
    monkeypatch.setattr(config, "KEEP_BACKUPS", 2)
    old = [nightly / f"ladle-{date.today() - timedelta(days)}.zip" for days in (1, 2, 3)]
    for file in old:
        file.write_bytes(b"good")
    real = manage.make_backup
    monkeypatch.setattr(manage, "make_backup", lambda file, pictures: (real(file, pictures), spoil(file)))
    manage.nightly_backup()
    assert all(file.exists() for file in old)
    care.newest_backup().unlink()
    monkeypatch.setattr(manage, "make_backup", real)
    manage.nightly_backup()
    assert [file.exists() for file in old] == [True, False, False]


def test_two_backups_at_the_same_moment(nightly, people):
    """They wrote into the same unfinished file once, which left a damaged backup for the rest of the day."""
    both = [threading.Thread(target=people["admin"], args=("POST", "/api/care")) for _ in range(4)]
    for one in both:
        one.start()
    for one in both:
        one.join()
    assert care.check_backup(care.newest_backup()) and len(list(nightly.glob("*"))) == 1

    def into_one_file(number):
        """What the rebuild and the download could do to each other."""
        manage.make_backup(nightly / "same.zip", pictures=False)

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(into_one_file, range(4)))
    assert care.check_backup(nightly / "same.zip")


def test_a_damaged_backup_of_today_is_made_again(nightly, people):
    manage.nightly_backup()
    spoil(care.newest_backup())
    assert not any("damaged" in one for one in people["admin"]("POST", "/api/care")["problems"])
    assert care.check_backup(care.newest_backup())


def test_what_a_backup_leaves_when_the_power_goes(nightly):
    old, new = config.DATA_DIR / "tmpabc", config.DATA_DIR / "tmpdef"
    for folder in (old, new):
        folder.mkdir()
        (folder / "ladle.db").write_bytes(b"x")
    os.utime(old, (1, 1))
    manage._remove_leftovers()
    assert not old.exists() and new.exists()
    shutil.rmtree(new)


def test_problems_are_found_and_told_once(nightly, people, monkeypatch):
    boss, sent = people["admin"], []
    monkeypatch.setattr(mail, "enabled", lambda settings: True)
    monkeypatch.setattr(care, "mail", mail)
    monkeypatch.setattr(mail, "send", lambda settings, messages: sent.extend(messages) or [])
    with db.session() as con:
        con.execute("UPDATE users SET email='boss@example.com' WHERE username='boss'")
        db.set_setting(con, "mail_from", "ladle@example.com")
        con.execute("INSERT INTO images(id, recipe_id) VALUES('gone-picture', NULL)")
    answer = boss("POST", "/api/care")  # makes a backup first, because there is none from today
    assert answer["backup"]["day"] == date.today().isoformat() and answer["free"] > 0 and answer["at"]
    assert ["lost their file" in one or "has lost" in one for one in answer["problems"]] == [True]
    assert boss.get("/api/boot")["problems"] == 1 and "problems" not in people["ana"].get("/api/boot")
    assert len(sent) == 1 and "needs attention" in sent[0]["Subject"] and "file" in sent[0].get_content()
    boss("POST", "/api/care")
    assert len(sent) == 1  # not again every day
    with db.session() as con:
        said = json.loads(con.execute("SELECT value FROM settings WHERE key='care'").fetchone()[0])
        said["day"] = "2020-01-01"  # tomorrow's round is a quick one, which doesn't look for pictures
        db.set_setting(con, "care", said)
    care.daily()
    assert boss.get("/api/boot")["problems"] == 1
    with db.session() as con:
        con.execute("DELETE FROM images WHERE id='gone-picture'")
    assert boss("POST", "/api/care")["problems"] == []
    spoil(care.newest_backup())
    care.daily(now=True)  # by night, when nobody presses the button that makes it again
    assert "damaged" in boss.get("/api/care")["problems"][0]
    care.newest_backup().rename(nightly / "ladle-2020-01-01.zip")
    with db.session() as con:
        assert "isn’t being made" in care.find_problems(con, False)[0]
    monkeypatch.setattr(shutil, "disk_usage", lambda _: type("Usage", (), {"free": 1000})())
    with db.session() as con:
        assert "nearly full" in care.find_problems(con, False)[1]
        con.execute("UPDATE users SET email='' WHERE username='boss'")
        db.set_setting(con, "mail_from", "")
    people["ana"]("GET", "/api/care", status=403)
    people["ana"]("POST", "/api/care", status=403)


def test_what_ran_out_is_thrown_away_and_nothing_else(nightly, people):
    boss = people["admin"]
    rid = boss("POST", "/api/recipes", {"title": "Old soup", "ingredients": ["1 onion"], "steps": ["Cook."]})[
        "id"
    ]
    tables = ("recipes", "ingredients", "lists", "plan", "users", "collections", "foods", "tags", "revisions")
    count = lambda con, table: con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    with db.session() as con:
        before = {table: count(con, table) for table in tables}
        alive = con.execute("SELECT COUNT(*) FROM sessions WHERE expires_at>unixepoch()").fetchone()[0]
        con.execute("INSERT INTO sessions VALUES('old', 1, 5)")
        con.execute("INSERT INTO links(token_hash, kind, expires_at) VALUES('old', 'invite', 5)")
        con.execute(
            "INSERT INTO sent_mail(user_id, address, created_at) VALUES(1, 'old@example.com', '2001-01-01')"
        )
        con.execute("INSERT INTO sent_mail(user_id, address) VALUES(1, 'new@example.com')")
        con.execute("UPDATE recipes SET created_at='2001-01-01' WHERE id=?", (rid,))
        con.execute(
            "INSERT INTO import_queue(user_id, url, state, recipe_id) VALUES(1, 'https://a.b', 'added', ?)",
            (rid,),
        )
        con.execute("INSERT INTO import_queue(user_id, url, state) VALUES(1, 'https://c.d', 'failed')")
    care.daily(now=True)
    with db.session() as con:
        assert before == {table: count(con, table) for table in tables}
        assert count(con, "sessions") == alive
        assert [
            row[0] for row in con.execute("SELECT address FROM sent_mail WHERE address LIKE '%@example.com'")
        ] == ["new@example.com"]
        assert [
            row[0] for row in con.execute("SELECT url FROM import_queue WHERE url LIKE 'https://_._'")
        ] == ["https://c.d"]
        con.execute("DELETE FROM import_queue WHERE url='https://c.d'")
        con.execute("DELETE FROM sent_mail WHERE address='new@example.com'")
    assert boss.get(f"/api/recipes/{rid}")["title"] == "Old soup"
    boss("DELETE", f"/api/recipes/{rid}")


def test_one_part_that_fails_does_not_stop_the_rest(nightly, monkeypatch):
    def full(*_):
        raise OSError("No space left on device")

    monkeypatch.setattr(manage, "make_backup", full)
    manage.housekeeping()
    with db.session() as con:
        assert "There is none yet" in care.problems(con)[0]


def test_a_file_with_holes_is_packed(people):
    with db.session() as con:
        con.execute("CREATE TABLE filler(text TEXT)")
        con.executemany("INSERT INTO filler VALUES(?)", [("x" * 4000,)] * 3000)
    with db.session() as con:
        con.execute("DROP TABLE filler")
    care.tidy_database(thorough=True)
    with db.session() as con:
        assert con.execute("PRAGMA freelist_count").fetchone()[0] < 50


def test_no_statistics_are_kept(people):
    """Those of a small library make searches in a large one slow. See care.tidy_database()."""
    with db.session() as con:
        con.execute("ANALYZE")
        assert con.execute("SELECT COUNT(*) FROM sqlite_stat1").fetchone()[0]
    care.tidy_database(thorough=False)
    with db.session() as con:
        assert not con.execute("SELECT COUNT(*) FROM sqlite_stat1").fetchone()[0]


def test_lost_pictures_can_be_fetched_again(nightly, people):
    boss = people["admin"]
    picture = boss.raw("POST", "/api/images", files={"file": make.photo(5)}).json()["ids"][0]
    data = {"title": "Photo pie", "ingredients": ["1 egg"], "steps": ["Bake."], "images": [picture]}
    rid = boss("POST", "/api/recipes", {**data, "source_url": "https://example.com/photo-pie"})["id"]
    images.path(picture).unlink()
    assert "lost" in boss("POST", "/api/care")["problems"][0]
    assert boss("POST", f"/api/recipes/{rid}/copy")[
        "id"
    ]  # a lost file doesn't keep a recipe from being copied
    assert boss("POST", "/api/care/pictures") == {"forgotten": 1}
    assert boss.get("/api/care")["problems"] == [] and boss.get(f"/api/recipes/{rid}")["images"] == []
    with db.session() as con:  # so "refetch" opens its page again
        assert con.execute("SELECT looked_at FROM recipes WHERE id=?", (rid,)).fetchone()[0] == ""
    for one in boss.get("/api/recipes?q=photo+pie")["recipes"]:
        boss("DELETE", f"/api/recipes/{one['id']}")
