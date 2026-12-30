"""Work on the whole library: rebuild, refetch, AI over everything and the check for damage. See tools.py."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app import ai, config, db, images, tools
from app.vocab import Vocab

VAGUE = "Mix the sauce ingredients in a small dish for 5 minutes. See notes."
LINES = ["1 lb salmon", "2 tbsp olive oil", "1 tsp salt", "1/2 cup mayonnaise", "1 lime"]


class Model(BaseHTTPRequestHandler):
    """Stands in for an AI service. `reply` says what it answers to the recipe it gets."""

    reply = staticmethod(lambda recipe: {})
    asked: list = []
    status = 200

    def log_message(self, *_):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        recipe = json.loads(body["messages"][1]["content"])
        Model.asked.append((recipe, body))
        text = json.dumps({"message": {"content": json.dumps(Model.reply(recipe))}}).encode()
        self.send_response(Model.status)
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text)


GOOD = {
    "sections": ["Salmon", "Sauce", "Sauce", "Sauce", "Sauce"],
    "steps": [
        {
            "section": "",
            "text": "In a small dish mix 2 tbsp olive oil, 1 tsp salt, 1/2 cup mayonnaise and the juice of 1 lime.",
        },
        {"section": "", "text": "Stir the sauce for 5 minutes. Thin it with water, as the notes say."},
    ],
    "description": "Salmon with a lime sauce.",
    "servings": 4,
    "prep_min": 10,
    "cook_min": 12,
    "tags": ["mexican", "made up", "vegan"],
    "nutrition": {"calories": 400, "protein": 30, "fat": 28, "carbs": 3},
    "problems": [],
}


@pytest.fixture
def model(people):
    """An AI that is switched on, and gives GOOD unless a test says otherwise."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Model.reply, Model.asked, Model.status = staticmethod(lambda recipe: GOOD), [], 200
    boss = people["admin"]
    address = f"http://127.0.0.1:{server.server_port}"
    boss("PUT", "/api/settings", {"ai_provider": "ollama", "ai_url": address, "ai_model": "test"})
    yield Model
    boss("PUT", "/api/settings", {"ai_provider": "off", "ai_url": "", "ai_model": ""})
    server.shutdown()


@pytest.fixture
def boss(people):
    """The admin, with a library that is empty before and after."""
    person = people["admin"]

    def clear():
        for who in ("admin", "ana", "ben"):
            for recipe in people[who].get("/api/recipes?mine=1&limit=200")["recipes"]:
                people[who]("DELETE", f"/api/recipes/{recipe['id']}")

    clear()
    yield person
    clear()


def run(person, kind, seconds=60, **options):
    """Start a job and wait until it is over. Returns its row."""
    job = person("POST", "/api/tools/jobs", {"kind": kind, **options})["id"]
    end = time.time() + seconds
    while time.time() < end:
        row = person.get(f"/api/tools/jobs/{job}")
        if row["state"] != "running":
            return row
        time.sleep(0.05)
    raise AssertionError(row)


def add(person, title="Salmon", **more):
    """Save the vague recipe and return its id."""
    body = {"title": title, "ingredients": LINES, "steps": [VAGUE], "notes": "Thin with water.", **more}
    return person("POST", "/api/recipes", body)["id"]


# --- rebuild and check ---------------------------------------------------------------------------


def test_rebuild(boss, people):
    rid, theirs = add(boss), add(people["ana"], "Private", visibility="private")
    with db.session() as con:
        con.execute("DELETE FROM recipe_tags")
        con.execute("DELETE FROM nutrition")
    job = run(boss, "rebuild")
    assert (job["state"], job["done"], job["total"], job["changed"]) == ("done", 2, 2, 2)
    assert "salmon" in {tag["name"] for tag in boss.get(f"/api/recipes/{rid}")["tags"]}
    assert "salmon" in {
        tag["name"] for tag in people["ana"].get(f"/api/recipes/{theirs}")["tags"]
    }  # private ones too
    assert run(boss, "rebuild")["changed"] == 0


def test_check_finds_damage(boss):
    assert run(boss, "check")["note"].startswith("No damage found")
    import make

    image = boss("POST", "/api/images", files={"file": ("a", make.photo(1))})["ids"][0]
    images.path(image).unlink()
    job = run(boss, "check")
    assert "pictures have lost their file" in job["note"] and job["failed"] >= 1
    images.delete(image)
    with db.session() as con:
        con.execute("DELETE FROM images WHERE id=?", (image,))


def test_who_may_and_what_is_refused(boss, people):
    for method, path in (
        ("GET", "/api/tools"),
        ("POST", "/api/tools/jobs"),
        ("GET", "/api/tools/suggestions"),
        ("GET", "/api/tools/browser"),
    ):
        people["ana"](method, path, status=403)
        people["guest"](method, path, status=401)
    boss("POST", "/api/tools/jobs", {"kind": "nonsense"}, status=400)
    assert "AI isn't set up" in boss("POST", "/api/tools/jobs", {"kind": "ai"}, status=400)["error"]
    boss.get("/api/tools/jobs/99999", 404)
    counts = boss.get("/api/tools")["counts"]
    assert counts["recipes"] == 0 and counts["unclear"] == 0
    add(boss)
    counts = boss.get("/api/tools")["counts"]
    assert (counts["recipes"], counts["no_picture"], counts["no_servings"], counts["no_time"]) == (1, 1, 1, 1)


# --- refetch -------------------------------------------------------------------------------------


def test_filling_in_from_the_original_page(boss, web, monkeypatch):
    monkeypatch.setattr(tools, "BETWEEN_PAGES", 0)
    gaps = boss(
        "POST",
        "/api/recipes",
        {"title": "My own name", "ingredients": ["1 egg"], "source_url": web + "/jsonld", "notes": "Mine"},
    )["id"]
    gone = boss(
        "POST", "/api/recipes", {"title": "Gone", "ingredients": ["1 egg"], "source_url": web + "/missing"}
    )["id"]
    before = boss.get(f"/api/recipes/{gone}")
    job = run(boss, "refetch")
    assert (job["state"], job["done"], job["changed"], job["failed"]) == ("done", 2, 1, 1)
    got = boss.get(f"/api/recipes/{gaps}")
    # What was there stays, what was missing came
    assert (
        got["title"] == "My own name"
        and got["notes"] == "Mine"
        and [line["original"] for line in got["ingredients"]] == ["1 egg"]
    )
    assert got["servings"] == 4 and got["total_min"] == 35 and len(got["steps"]) == 4 and got["images"]
    assert "mexican" in {tag["name"] for tag in got["tags"]}
    assert boss.get(f"/api/recipes/{gone}") == before
    why = boss.get(f"/api/recipes/{gaps}/versions")["versions"][0]
    assert why["why"] == "Filled in from the original page" and why["data"]["servings"] is None
    assert run(boss, "refetch")["changed"] == 0


# --- AI over everything --------------------------------------------------------------------------


def test_ai_waits_for_somebody_to_look(boss, model):
    rid = add(boss)
    job = run(boss, "ai")
    assert (job["state"], job["done"], job["changed"]) == ("done", 1, 1)
    assert boss.get(f"/api/recipes/{rid}")["steps"][0]["text"] == VAGUE  # nothing happened yet
    waiting = boss.get("/api/tools/suggestions")
    one = waiting["suggestions"][0]
    assert waiting["total"] == 1 and one["warnings"] == [] and one["title"] == "Salmon"
    assert set(one["changes"]) == {
        "steps",
        "sections",
        "description",
        "servings",
        "prep_min",
        "cook_min",
        "nutrition",
        "tags",
    }
    assert one["changes"]["tags"] == ["mexican"]  # nothing invented, and never a diet
    # Use some of it
    boss("PUT", f"/api/recipes/{rid}/suggestion", {"use": ["steps", "sections", "servings"]})
    got = boss.get(f"/api/recipes/{rid}")
    assert len(got["steps"]) == 2 and [line["section"] for line in got["ingredients"]] == GOOD["sections"]
    assert (
        got["servings"] == 4
        and got["description"] == ""
        and [line["original"] for line in got["ingredients"]] == LINES
    )
    assert boss.get("/api/tools/suggestions")["total"] == 0
    boss("PUT", f"/api/recipes/{rid}/suggestion", {"use": []}, status=404)
    # And back
    version = boss.get(f"/api/recipes/{rid}/versions")["versions"][0]
    assert version["why"] == "Improved with AI"
    boss("POST", f"/api/recipes/{rid}/versions/{version['id']}")
    assert boss.get(f"/api/recipes/{rid}")["steps"][0]["text"] == VAGUE


def test_ai_by_itself(boss, model, people):
    rid = add(boss)
    whole = add(boss, "Complete", steps=["Fry the salmon."], servings=2, total_min=5, description="d")
    hidden = add(people["ana"], "Private", visibility="private")
    assert run(boss, "ai", apply=True)["done"] == 1  # only the one with gaps, and nobody else's private one
    got = boss.get(f"/api/recipes/{rid}")
    assert (
        got["description"] == "Salmon with a lime sauce."
        and got["total_min"] == 22
        and len(got["steps"]) == 2
    )
    assert got["facts"]["source"] in ("estimate", "ai") and boss.get("/api/tools/suggestions")["total"] == 0
    assert run(boss, "ai", only="all", apply=True)["done"] == 2
    assert boss.get(f"/api/recipes/{whole}")["description"] == "d"  # what is there isn't replaced
    assert people["ana"].get(f"/api/recipes/{hidden}")["description"] == ""
    assert not [recipe for recipe, _ in model.asked if recipe["title"] == "Private"]


@pytest.mark.parametrize(
    "steps,words",
    [
        ("Mix 2 tbsp olive oil, 1 tsp salt, 1/2 cup mayonnaise and 1 lime.", "leaves out 5"),
        (
            "Mix the olive oil, salt, mayonnaise and lime for 5 minutes, then bake at 400 degrees.",
            "weren't there: 400",
        ),
        (
            "Mix the olive oil, salt, mayonnaise, garlic and lime for 5 minutes.",
            "aren't in the recipe: garlic",
        ),
        ("Mix for 5 minutes.", "much shorter"),
    ],
)
def test_ai_that_makes_mistakes(boss, model, steps, words):
    """Such an answer is never used by itself, even when that was asked for."""
    model.reply = staticmethod(lambda recipe: {**GOOD, "steps": [{"section": "", "text": steps}]})
    rid = add(boss)
    run(boss, "ai", apply=True)
    assert boss.get(f"/api/recipes/{rid}")["steps"][0]["text"] == VAGUE
    one = boss.get("/api/tools/suggestions")["suggestions"][0]
    assert any(words in warning for warning in one["warnings"]), one["warnings"]
    assert boss("POST", "/api/tools/suggestions", {"apply": True})["done"] == 0
    assert boss("POST", "/api/tools/suggestions", {"apply": False})["done"] == 1


@pytest.mark.parametrize(
    "answer",
    [
        {},
        {"steps": "text", "sections": 5, "nutrition": [], "tags": "x", "problems": None, "servings": "many"},
        {
            "sections": ["too", "few"],
            "steps": [],
            "nutrition": {"calories": "a lot", "protein": -3, "odd": 1},
        },
        {"steps": [None, {"text": ""}, 7], "servings": -1, "prep_min": 1e99},
    ],
)
def test_ai_in_the_wrong_shape(boss, model, answer):
    model.reply = staticmethod(lambda recipe: answer)
    rid = add(boss)
    before = boss.get(f"/api/recipes/{rid}")
    assert run(boss, "ai", apply=True)["state"] == "done"
    after = boss.get(f"/api/recipes/{rid}")
    assert (
        after["ingredients"] == before["ingredients"] and after["steps"] and after["facts"] == before["facts"]
    )


def test_ai_that_is_gone(boss, model):
    model.status = 500
    for number in range(8):
        add(boss, f"Salmon {number}")
    job = run(boss, "ai")
    assert job["state"] == "failed" and "error" in job["note"] and job["done"] < 8  # it gave up in time


def test_ai_for_one_recipe(boss, model, people):
    ana = people["ana"]
    rid = add(ana)
    got = ana("POST", f"/api/recipes/{rid}/suggestion")
    assert got["changes"]["description"] and got["now"]["steps"][0]["text"] == VAGUE
    people["ben"]("POST", f"/api/recipes/{rid}/suggestion", status=403)
    people["ben"]("PUT", f"/api/recipes/{rid}/suggestion", {"use": ["steps"]}, status=403)
    ana("PUT", f"/api/recipes/{rid}/suggestion", {"use": ["description"]})
    assert ana.get(f"/api/recipes/{rid}")["description"] == GOOD["description"]
    model.status = 500
    assert "error" in ana("POST", f"/api/recipes/{rid}/suggestion", status=502)["error"]


def test_the_question_has_everything_and_nothing_more(boss, model):
    add(boss)
    boss("POST", f"/api/recipes/{boss.get('/api/recipes?mine=1')['recipes'][0]['id']}/suggestion")
    recipe, body = model.asked[0]
    assert recipe["notes"] == "Thin with water." and [line["text"] for line in recipe["ingredients"]] == LINES
    assert (
        body["format"] == ai.IMPROVED
        and "vegan" not in body["messages"][0]["content"].split("- nutrition")[0].split("this list")[1]
    )


# --- stopping and going on -----------------------------------------------------------------------


def wait_for(boss, job, ready):
    """A job as soon as something is so, or as it is after half a minute."""
    end = time.time() + 30
    while not ready(row := boss.get(f"/api/tools/jobs/{job}")) and time.time() < end:
        time.sleep(0.05)
    return row


def test_stopping_a_job(boss, model):
    model.reply = staticmethod(lambda recipe: time.sleep(0.3) or GOOD)
    for number in range(6):
        add(boss, f"Salmon {number}")
    job = boss("POST", "/api/tools/jobs", {"kind": "ai"})["id"]
    assert "running already" in boss("POST", "/api/tools/jobs", {"kind": "check"}, status=400)["error"]
    row = wait_for(boss, job, lambda row: row["done"])  # it is under way
    boss("DELETE", f"/api/tools/jobs/{job}")
    row = wait_for(boss, job, lambda row: row["state"] != "running")
    assert row["state"] == "stopped" and 0 < row["done"] < 6
    assert run(boss, "check")["state"] == "done"


def test_going_on_after_a_restart(boss, model, monkeypatch):
    """A job that was cut off after two of four recipes goes on with the third."""
    ids = [add(boss, f"Salmon {number}") for number in range(4)]
    stop = threading.Event()
    job = {
        "user_id": 1,
        "kind": "ai",
        "options": '{"only": "all", "apply": false}',
        "position": ids[1],
        "done": 2,
        "total": 4,
        "changed": 2,
        "failed": 0,
    }
    with db.session() as con:
        columns = ", ".join(job)
        row = con.execute(
            f"INSERT INTO jobs({columns}, state) VALUES({','.join('?' * len(job))}, 'done')",
            tuple(job.values()),
        )
        job["id"] = row.lastrowid
        con.execute("UPDATE jobs SET state='running' WHERE id=?", (job["id"],))
        con.commit()
    end = time.time() + 30  # the worker that is running picks it up, like after a restart
    while boss.get(f"/api/tools/jobs/{job['id']}")["state"] == "running" and time.time() < end:
        time.sleep(0.05)
    row = boss.get(f"/api/tools/jobs/{job['id']}")
    assert (row["done"], row["total"], row["changed"]) == (4, 4, 4)
    assert [recipe["title"] for recipe, _ in model.asked] == ["Salmon 2", "Salmon 3"]
    stop.set()


def test_checking_steps_alone():
    with db.session() as con:
        words = Vocab(con)
    recipe = {
        "ingredients": [{"text": "2 cups flour"}, {"text": "1 lb chicken thighs"}],
        "notes": "Rest 10 minutes.",
    }
    check = lambda old, new: ai.check_steps(old, new, recipe, words)
    assert (
        check(
            "Bake at 350°F for 1 1/2 hours.",
            "Bake the chicken at 350°F for 1½ hours. Rest it for 10 minutes.",
        )
        == []
    )
    assert check("Mix.", "Mix 2 cups of flour with 1 lb of chicken, and divide it into 3.") == []
    assert "350" in check("Bake at 350.", "Bake until golden brown all over.")[0]


def test_queue_folder_is_not_in_the_backup():
    assert config.QUEUE_DIR.parent == config.DATA_DIR and config.QUEUE_DIR != config.IMAGE_DIR


def test_suggestions_one_by_one_and_all_at_once(boss, model):
    """Looked at first, and then all that passed the checks are used in one go."""
    first, second = add(boss), add(boss, "Second")
    run(boss, "ai")
    one = boss.get(f"/api/recipes/{first}/suggestion")
    assert one["changes"]["servings"] == 4 and boss.get(f"/api/recipes/{first}")["servings"] is None
    assert boss("POST", "/api/tools/suggestions", {"apply": True})["done"] == 2
    for rid in (first, second):
        assert boss.get(f"/api/recipes/{rid}")["servings"] == 4
        assert boss.get(f"/api/recipes/{rid}/versions")["versions"]
    assert boss.get(f"/api/recipes/{first}/suggestion")["changes"] == {}


def test_the_state_of_the_browser(boss, people, monkeypatch):
    assert boss.get("/api/tools/browser") == {"set_up": False, "browser": None}
    monkeypatch.setattr(config, "BROWSER_URL", "http://127.0.0.1:9")  # set up, but not running
    assert boss.get("/api/tools/browser") == {"set_up": True, "browser": None}
    people["ana"].get("/api/tools/browser", status=403)
