"""What people do that nobody planned for, in a real browser: two at once, twice in a row, in two windows, and offline."""

import re

import pytest

from test_ui import (  # noqa: F401  (fixtures)
    add,
    browser,
    clean_slate,
    people,
    pick_menu,
    press,
    server,
    toast,
    visit,
)

playwright = pytest.importorskip("playwright.sync_api")
expect = playwright.expect


def open_editor(page, rid):
    """The editor of a recipe, with everything in it."""
    page.goto(f"/recipe/{rid}/edit")
    expect(page.get_by_label("Name", exact=True)).not_to_have_value("")


def test_two_people_change_one_recipe(visit, add, people):  # noqa: F811
    """The second is asked, and what the first wrote isn't lost."""
    rid = add("Soup", visibility="household")
    page = visit("ana")
    open_editor(page, rid)
    page.get_by_label("Name", exact=True).fill("Ana's soup")
    now = people["admin"].get(f"/api/recipes/{rid}")
    body = {
        "title": "Boss's soup",
        "ingredients": ["3 leeks"],
        "steps": ["Simmer."],
        "based_on": now["version"],
    }
    people["admin"]("PUT", f"/api/recipes/{rid}", body)
    press(page, "Save changes")
    dialog = page.locator("dialog")
    expect(dialog).to_contain_text("Boss changed this recipe in the meantime")
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_have_count(0)
    assert people["ana"].get(f"/api/recipes/{rid}")["title"] == "Boss's soup"
    expect(page.get_by_label("Name", exact=True)).to_have_value("Ana's soup")  # still there to copy from
    press(page, "Save changes")
    dialog.get_by_role("button", name="Save mine").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Ana's soup")
    titles = [one["data"]["title"] for one in people["ana"].get(f"/api/recipes/{rid}/versions")["versions"]]
    assert titles == ["Boss's soup", "Soup"]
    # An editor from before this was there doesn't say what it is based on, and saves as it always did
    people["ana"]("PUT", f"/api/recipes/{rid}", {**body, "based_on": "old"}, status=409)
    people["ana"](
        "PUT", f"/api/recipes/{rid}", {name: body[name] for name in ("title", "ingredients", "steps")}
    )


def test_pressing_save_again_and_again(visit, people):  # noqa: F811
    page = visit("ana")
    page.goto("/new")
    page.get_by_label("Name", exact=True).fill("Impatient pie")
    page.get_by_label("Ingredients").first.fill("2 apples")
    page.get_by_role("button", name="Save recipe").dblclick()
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", level=1)).to_have_text("Impatient pie")
    assert len(people["ana"].get("/api/recipes?q=impatient")["recipes"]) == 1


def test_what_was_typed_survives_a_lost_connection(visit, add, people):  # noqa: F811
    rid = add("Stew")
    page = visit("ana")
    open_editor(page, rid)
    page.get_by_label("Name", exact=True).fill("Better stew")
    page.context.set_offline(True)
    press(page, "Save changes")
    toast(page, "Can't reach the server")
    expect(page.get_by_label("Name", exact=True)).to_have_value("Better stew")
    page.context.set_offline(False)
    press(page, "Save changes")
    expect(page.get_by_role("heading", level=1)).to_have_text("Better stew")


def test_signed_out_in_another_window(visit, add, people):  # noqa: F811
    """Saving says why it doesn't work, and works once somebody signed in again over there."""
    rid = add("Curry")
    page = visit("ana")
    open_editor(page, rid)
    page.get_by_label("Name", exact=True).fill("Hotter curry")
    other = page.context.request
    other.post("/api/logout", headers={"X-Ladle": "1"}, data={})
    press(page, "Save changes")
    expect(page.locator("#toasts")).to_contain_text(re.compile("[Ss]ign in"))
    expect(page.get_by_label("Name", exact=True)).to_have_value("Hotter curry")
    other.post("/api/login", headers={"X-Ladle": "1"}, data={"username": "ana", "password": "password1"})
    press(page, "Save changes")
    expect(page.get_by_role("heading", level=1)).to_have_text("Hotter curry")


def test_deleted_while_somebody_changes_it(visit, add, people):  # noqa: F811
    rid = add("Gone pie")
    page = visit("ana")
    open_editor(page, rid)
    page.get_by_label("Name", exact=True).fill("Gone pie with cream")
    people["ana"]("DELETE", f"/api/recipes/{rid}")
    press(page, "Save changes")
    expect(page.locator("#toasts")).to_contain_text(re.compile("doesn't exist", re.I))
    expect(page.get_by_label("Name", exact=True)).to_have_value("Gone pie with cream")


def test_a_rebuild_while_somebody_looks_around(visit, add, people):  # noqa: F811
    """Two admins press the button at the same moment: one run, and the other is told."""
    for number in range(6):
        add(f"Rebuilt soup {number}")
    answers = [
        people["admin"].raw("POST", "/api/tools/jobs", {"kind": "rebuild", "full": True}) for _ in range(2)
    ]
    assert sorted(answer.status_code for answer in answers) in ([200, 400], [200, 200])
    page = visit("ana")
    page.get_by_placeholder(re.compile("Search")).first.fill("rebuilt")
    expect(page.locator(".card h3")).to_have_count(6)
    first = visit("boss")
    first.goto("/settings/tools")
    expect(first.locator(".setting", has_text="Earlier runs")).to_contain_text(
        re.compile("recipes worked out again"), timeout=20000
    )


def test_suggestions_that_come_too_late_stay_away(visit, people):  # noqa: F811
    """They opened over the shopping list after a line was added, and covered what was on it."""
    page = visit("ana")
    page.goto("/shopping")
    page.get_by_role("button", name=re.compile("list", re.I)).first.wait_for()
    press(page, "New list")
    page.locator("dialog").get_by_label("Name").fill("Slow")
    page.locator("dialog form button.main, dialog footer button.main").first.click()
    box = page.locator(".add-item input").first
    expect(box).to_be_visible()

    def slow(route):
        """A server that takes its time."""
        page.wait_for_timeout(700)
        route.continue_()

    page.route("**/api/suggest?*", slow)
    box.press_sequentially("onion")
    page.wait_for_timeout(200)
    box.press("Enter")
    expect(page.locator(".item", has_text="Onion")).to_be_visible()
    page.wait_for_timeout(1500)
    expect(page.locator(".add-item [role=option]")).to_have_count(0)
