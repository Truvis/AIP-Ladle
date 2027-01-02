"""How many things are done at the same time, that no site is hurried, and that nothing is done twice or forgotten."""

import json
import threading
import time
from collections import Counter
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup
from test_tools import add, boss, model, run  # noqa: F401  (fixtures)

from app import ai, batch, config, db, duplicates, page, tools, workers


@pytest.mark.parametrize(
    "found, quota, room, pages, files",
    [
        (1, "max 100000", "max", 4, 1),
        (2, "max 100000", "max", 6, 2),
        (16, "max 100000", "max", 8, 8),  # never more files than pages
        (16, "200000 100000", "max", 6, 2),  # Docker allows two of the sixteen
        (16, "50000 100000", "max", 4, 1),  # half a processor
        (8, "max 100000", str(256 << 20), 2, 2),  # little memory
        (8, "max 100000", str(32 << 20), 1, 1),
        (4, None, None, 8, 4),  # not in a container
    ],
)
def test_it_finds_out_by_itself(found, quota, room, pages, files, monkeypatch, tmp_path):
    """The numbers follow the processor and the memory that there are, and what Docker allows."""
    for name, text in (("cpu.max", quota), ("memory.max", room)):
        if text:
            (tmp_path / name).write_text(text + "\n")
    monkeypatch.setattr(workers, "CGROUP", tmp_path)
    monkeypatch.setattr(workers.os, "process_cpu_count", lambda: found)
    monkeypatch.setattr(workers.os, "sysconf", lambda name: 4096 if "SIZE" in name else 4 << 20)  # 16 GB
    monkeypatch.setattr(config, "WORKERS", 0)
    assert (workers.pages(), workers.files()) == (pages, files)
    assert workers.questions(outside=False) == 1 and workers.questions(outside=True) == min(4, pages)
    monkeypatch.setattr(config, "WORKERS", 1)
    assert (workers.pages(), workers.files(), workers.questions(True)) == (1, 1, 1)


def test_a_site_is_asked_by_one_at_a_time():
    """Nobody else gets a site until it is done and its pause is over. What has no site never waits."""
    turns = workers.Turns()
    assert turns.take("a") and not turns.take("a") and turns.take("b") and turns.take("") and turns.take("")
    turns.done("a", 0.1)
    assert not turns.take("a")
    time.sleep(0.12)
    assert turns.take("a")


def test_every_site_gets_its_turn(monkeypatch):
    """A site with many recipes doesn't keep the others waiting."""
    monkeypatch.setattr(workers, "turns", workers.Turns())
    line = workers.Line([("big", 1), ("big", 2), ("big", 3), ("small", 4)])
    assert [line.take(), line.take(), line.take()] == [("big", 1), ("small", 4), None]
    workers.turns.done("big", 0)
    assert line.take() == ("big", 2)
    workers.turns.done("big", 0)
    assert line.take() == ("big", 3)
    with pytest.raises(IndexError):
        line.take()


def test_an_error_ends_all_of_them():
    """The first thread that fails stops the others, and its error comes out."""

    def work(over):
        """One fails, the others would go on for ever."""
        if threading.current_thread() is first[0]:
            raise ValueError("no")
        while not over():
            time.sleep(0.01)

    first: list = []

    def choose(over):
        """The first thread to come is the one that fails."""
        first.append(threading.current_thread())
        work(over)

    with pytest.raises(ValueError, match="no"):
        workers.share(choose, 4, threading.Event())


def test_only_the_background_waits_to_compute():
    """A page that a person adds is read at once, also while a job is computing."""
    inside, most, seen = [], [], threading.Lock()

    def compute():
        """Notes how many are computing at the same time."""
        with workers.computing(), workers.computing():  # inside itself it mustn't wait for itself
            with seen:
                inside.append(1)
                most.append(len(inside))
            time.sleep(0.03)
            with seen:
                inside.pop()

    workers.share(lambda over: compute(), 4, threading.Event())
    assert max(most) == 1
    most.clear()
    people = [threading.Thread(target=compute) for _ in range(4)]
    [one.start() for one in people], [one.join() for one in people]
    assert max(most) > 1


@pytest.fixture
def slow_sites(monkeypatch):
    """Pages that take a while to come. Returns what was opened: [(site, from, until)]."""
    opened: list = []

    def read(url, read, who):
        """Stands in for a site."""
        began = time.monotonic()
        time.sleep(0.15)
        opened.append((workers.site_of(url), began, time.monotonic()))
        lines = [{"section": "", "text": "1 egg"}]
        return {
            "ingredients": lines,
            "steps": lines,
            "servings": 4,
            "nutrition": {},
            "details": {},
            "images": [],
        } | {
            "keywords": [],
            "notes": "From the page.",
        }

    monkeypatch.setattr(tools, "_read_link", read)
    monkeypatch.setattr(workers, "turns", workers.Turns())
    monkeypatch.setattr(config, "WORKERS", 6)
    return opened


def test_many_pages_at_once(boss, slow_sites, monkeypatch):  # noqa: F811
    """Pages of different sites are read together, and those of one site after each other, with a pause."""
    monkeypatch.setattr(tools, "BETWEEN_PAGES", 0.1)
    for number in range(18):
        site = "big" if number < 4 else f"s{number}"
        add(boss, f"Soup {number}", notes="", source_url=f"https://{site}.test/{number}")
    began = time.monotonic()
    job = run(boss, "refetch")
    took = time.monotonic() - began
    assert (job["state"], job["total"], job["done"], job["changed"], job["failed"]) == ("done", 18, 18, 18, 0)
    assert len(slow_sites) == 18 and took < 18 * 0.15
    together = max(sum(a <= moment < b for _, a, b in slow_sites) for _, moment, _ in slow_sites)
    assert 2 < together <= 6
    big = sorted((a, b) for site, a, b in slow_sites if site == "big.test")
    assert len(big) == 4 and all(
        after[0] - before[1] >= 0.09 for before, after in zip(big, big[1:], strict=False)
    )
    with db.session() as con:
        assert not con.execute("SELECT COUNT(*) FROM job_done").fetchone()[0]


def test_it_goes_on_after_a_restart(boss, slow_sites, monkeypatch):  # noqa: F811
    """What was done isn't done again, in whatever order that was, and nothing is left out."""
    monkeypatch.setattr(tools, "BETWEEN_PAGES", 0)
    ids = [add(boss, f"Pie {n}", source_url=f"https://p{n}.test/{n}") for n in range(5)]
    with db.session() as con:
        user = con.execute("SELECT id FROM users WHERE username='boss'").fetchone()[0]
        job = con.execute(
            "INSERT INTO jobs(user_id, kind, options, state, done, total) VALUES(?, 'refetch', ?, 'paused', 2, 5)",
            (user, json.dumps({"again": True})),
        ).lastrowid
        con.executemany("INSERT INTO job_done VALUES(?,?)", [(job, ids[1]), (job, ids[4])])
        con.execute("UPDATE jobs SET state='running' WHERE id=?", (job,))
    tools._new_work.set()
    end = time.time() + 20
    while (row := boss.get(f"/api/tools/jobs/{job}"))["state"] == "running" and time.time() < end:
        time.sleep(0.05)
    assert (row["state"], row["done"], row["total"]) == ("done", 5, 5)
    assert Counter(site for site, *_ in slow_sites) == {"p0.test": 1, "p2.test": 1, "p3.test": 1}


def test_stopping_stops_all_of_them(boss, slow_sites, monkeypatch):  # noqa: F811
    """Whoever presses Stop doesn't see it go on."""
    monkeypatch.setattr(tools, "BETWEEN_PAGES", 0)
    for number in range(40):
        add(boss, f"Cake {number}", source_url=f"https://c{number}.test/")
    job = boss("POST", "/api/tools/jobs", {"kind": "refetch", "again": True})["id"]
    until = time.monotonic() + 10
    while not slow_sites and time.monotonic() < until:  # a busy computer needs longer to begin
        time.sleep(0.02)
    boss("DELETE", f"/api/tools/jobs/{job}")
    time.sleep(0.6)
    opened = len(slow_sites)
    time.sleep(0.4)
    assert 0 < opened == len(slow_sites) < 40
    assert boss.get(f"/api/tools/jobs/{job}")["state"] == "stopped"
    run(boss, "check")
    with db.session() as con:  # what it was through with isn't kept
        assert not con.execute("SELECT COUNT(*) FROM job_done").fetchone()[0]


def test_what_somebody_changes_meanwhile_stays(boss, monkeypatch):  # noqa: F811
    """A page can take a minute to come. If the recipe was edited by then, the edit wins."""
    monkeypatch.setattr(tools, "BETWEEN_PAGES", 0)
    rid = add(boss, "Stew", notes="", source_url="https://stew.test/")

    def read(url, read, who):
        """While the page is on its way, somebody writes a note."""
        recipe = boss.get(f"/api/recipes/{rid}")
        lines = [line["original"] for line in recipe["ingredients"]]
        steps = [step["text"] for step in recipe["steps"]]
        changed = {"title": "Stew", "ingredients": lines, "steps": steps, "notes": "Mine"}
        boss("PUT", f"/api/recipes/{rid}", {**changed, "source_url": url})
        found = {"ingredients": [], "steps": [], "nutrition": {}, "details": {}, "images": [], "keywords": []}
        return {**found, "notes": "Theirs", "servings": 4}

    monkeypatch.setattr(tools, "_read_link", read)
    assert run(boss, "refetch")["failed"] == 1
    assert boss.get(f"/api/recipes/{rid}")["notes"] == "Mine"


def test_ai_that_asks_to_wait(boss, model, monkeypatch):  # noqa: F811
    """A service that says "too many requests" is asked again a little later, and the job goes on."""
    refused: list = []
    real = ai._raise_for

    def ask(settings, *rest):
        """Refuses the first time for each recipe."""
        if len(refused) < 3:
            refused.append(1)
            problem = ai.AIError("Too many requests")
            problem.wait = 0.01
            raise problem
        return asked(settings, *rest)

    asked = tools._ask_ai
    monkeypatch.setattr(tools, "_ask_ai", ask)
    add(boss, "Salmon")
    job = run(boss, "ai", only="all")
    assert (job["state"], job["done"], job["failed"]) == ("done", 1, 0) and len(refused) == 3

    class Answer:
        """What a busy service sends."""

        status_code, headers = 429, {"Retry-After": "7"}

        def json(self):
            """Its explanation."""
            return {"error": {"message": "slow down"}}

    with pytest.raises(ai.AIError) as caught:
        real(Answer())
    assert caught.value.wait == 7 and "slow down" in str(caught.value)


def test_a_list_that_is_sorted_by_site(boss, monkeypatch):  # noqa: F811
    """Many links to one site after another don't keep the others waiting, and "www." doesn't make it two sites."""
    monkeypatch.setattr(workers, "turns", workers.Turns())
    with db.session() as con:
        con.execute("DELETE FROM import_queue")
        uid = con.execute("SELECT MIN(id) FROM users").fetchone()[0]
        links = [f"https://{'www.' * (number % 2)}big.test/{number}" for number in range(700)]
        con.executemany(
            "INSERT INTO import_queue(user_id, url, options) VALUES(?,?,'{}')",
            [(uid, link) for link in [*links, "https://small.test/soup", "https://tiny.test/pie"]],
        )
    found = [batch._next() for _ in range(4)]
    assert [one and one["url"] for one in found] == [
        "https://big.test/0",
        "https://small.test/soup",
        "https://tiny.test/pie",
        None,
    ]
    with db.session() as con:
        con.execute("DELETE FROM import_queue")


def test_recognising_a_recipe_stays_quick(boss):  # noqa: F811
    """Only the ingredients of recipes with a similar title are read, and the same one is still found."""
    rid = add(boss, "Plum and walnut cake")
    for number in range(30):
        add(boss, f"Soup number {number}")
    with db.session() as con:
        ctx = batch._context(
            con, con.execute("SELECT owner_id FROM recipes WHERE id=?", (rid,)).fetchone()[0]
        )
        lines = [
            row["original"] for row in ctx.all("SELECT original FROM ingredients WHERE recipe_id=?", rid)
        ]
        asked: list = []
        con.set_trace_callback(asked.append)
        assert duplicates.find(ctx, "Easy walnut and plum cake", lines)["id"] == rid
        con.set_trace_callback(None)
        assert not duplicates.find(ctx, "Plum jam", ["1 kg sugar", "2 kg plums"])
    read = [line for line in asked if "FROM ingredients" in line]
    assert len(read) == 1 and f"r.id IN ({rid})" in read[0]


def test_a_service_that_says_oddly_how_long_to_wait():
    """Retry-After comes from outside, so it can hold anything."""
    for said, seconds in (("7", 7), ("9" * 5000, 120), ("²", 10), ("soon", 10), ("", 10), ("0", 1)):
        answer = SimpleNamespace(status_code=429, headers={"Retry-After": said}, json=dict)
        with pytest.raises(ai.AIError) as problem:
            ai._raise_for(answer)
        assert problem.value.wait == seconds


def test_a_page_with_endless_names():
    """Only the names of recipe cards are kept, in whatever case they are written."""
    names = " ".join(f"c{number}" for number in range(5000))
    soup = BeautifulSoup(f'<div class="{names} WPRM-Recipe"><p id="zlrecipe-notes-list">x</p></div>', "lxml")
    assert page.names_in(soup) == {".wprm-recipe", "#zlrecipe-notes-list"}
    assert page.may_have(soup, ".nothing, .wprm-recipe") and not page.may_have(soup, ".tasty-recipes")
