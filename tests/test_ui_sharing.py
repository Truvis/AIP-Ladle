"""Sharing collections, filling in what is missing, and looking after the site, in a real browser."""

import re

import pytest

import make
from conftest import ROOT
from test_ui import (
    FOLDERS,
    add,
    browser,
    clean_slate,
    people,
    press,
    server,
    toast,
    visit,
)  # noqa: F401  (fixtures)

playwright = pytest.importorskip("playwright.sync_api")
expect = playwright.expect


@pytest.fixture
def cara(people):  # noqa: F811
    """Somebody with a household of her own."""
    boss = people["boss"]
    home = boss("POST", "/api/households", {"name": "Cara's place", "join": False})["id"]
    account = {"username": "cara", "name": "Cara", "password": "password1", "household_id": home}
    uid = boss("POST", "/api/users", account)["id"]
    yield "cara"
    boss("DELETE", f"/api/users/{uid}")
    boss.raw("DELETE", f"/api/households/{home}", {})


def collection_of_ana(people, *recipes):  # noqa: F811
    """A private collection with these recipes, as its address."""
    made = people["ana"]("POST", "/api/collections", {"name": "Grandma's", "add": list(recipes)})
    return f"/collections/{made['id']}"


def test_sharing_with_a_person_and_taking_it_back(visit, add, people, cara):  # noqa: F811
    """From the button to what the other one sees, may do, and no longer sees in the end."""
    address = collection_of_ana(people, add("Secret pie", visibility="private"), add("Open tart"))
    page = visit("ana")
    page.goto(address)
    press(page, "Share")
    dialog = page.locator("dialog")
    expect(dialog).to_contain_text("Only you can see it now")
    expect(dialog).to_contain_text("1 recipe in it is private")
    dialog.get_by_label("User name or email").fill("nobody-here")
    press(page, "Find")
    expect(page.locator("#toasts")).to_contain_text("nobody", ignore_case=True)
    dialog.get_by_label("User name or email").fill("cara")
    page.keyboard.press("Enter")
    dialog.get_by_role("button", name="Cara", exact=True).click()
    toast(page, "Shared with Cara")
    expect(dialog.locator(".person")).to_contain_text("Can look")

    # She reads the private one, and can't change anything
    other = visit(cara)
    other.goto("/collections")
    expect(other.locator(".collection")).to_contain_text("Shared by Ana")
    other.locator(".collection").click()
    expect(other.locator(".card h3")).to_have_text(["Open tart", "Secret pie"])
    expect(other.get_by_role("button", name="Add recipes")).to_have_count(0)
    other.get_by_role("link", name="Secret pie").click()
    expect(other.get_by_role("heading", name="Secret pie")).to_be_visible()
    expect(other.get_by_role("link", name="Edit")).to_have_count(0)

    # Ana lets her add recipes
    press(page, "Actions for Cara")
    page.locator(".menu:visible").get_by_text("Let them change it").click()
    expect(dialog.locator(".person")).to_contain_text("Can add and take out recipes")
    press(page, "Done")
    expect(page.locator(".page-head")).to_contain_text("Shared with 1 person or household")
    other.goto(address)
    expect(other.get_by_role("button", name="Add recipes")).to_be_visible()

    # And stops sharing
    press(page, "Share")
    press(page, "Actions for Cara")
    page.locator(".menu:visible").get_by_text("Stop sharing").click()
    expect(dialog).to_contain_text("Only you can see it now")
    other.goto("/collections")
    expect(other.get_by_text("No collections yet")).to_be_visible()


def test_sharing_with_a_household(visit, add, people, cara):  # noqa: F811
    """Whoever lives with the person that was found sees it too, and somebody can take it off the list."""
    address = collection_of_ana(people, add("Open tart"))
    page = visit("ana")
    page.goto(address)
    press(page, "Share")
    dialog = page.locator("dialog")
    dialog.get_by_label("User name or email").fill("cara")
    press(page, "Find")
    dialog.get_by_role("button", name="Cara's place").click()
    toast(page, "Shared with Cara's place")
    expect(dialog.locator(".person")).to_contain_text("Everybody in this household")
    other = visit(cara, phone=True)
    other.goto(address)
    expect(other.locator(".card h3")).to_have_text(["Open tart"])
    other.locator(".page-head").get_by_role("button", name="More").click()
    other.get_by_text("Remove from my list").first.click()
    other.locator("dialog").get_by_role("button", name="Remove from my list").click()
    expect(other.locator("#main h1")).to_have_text("Collections")


def test_a_link_to_a_collection(visit, add, people):  # noqa: F811
    """Somebody without an account reads the recipes, and nothing any more once the link is switched off."""
    address = collection_of_ana(people, add("Secret pie", visibility="private", servings=4))
    page = visit("ana")
    page.goto(address)
    press(page, "Share")
    press(page, "Create link")
    link = page.locator("dialog").get_by_label("Link").input_value()
    guest = visit()
    guest.goto(link)
    expect(guest.locator("#main")).to_contain_text("Shared by Ana. 1 recipe.")
    guest.get_by_role("link", name="Secret pie").click()
    expect(guest.get_by_role("heading", name="Secret pie")).to_be_visible()
    expect(guest.locator(".steps")).to_contain_text("Cook for 5 minutes")
    inside = guest.url
    press(page, "Switch off this link")
    expect(page.get_by_role("button", name="Create link")).to_be_visible()
    for where in (link, inside):
        guest.goto(where)
        expect(guest.get_by_role("heading", name="Secret pie")).to_have_count(0)
        expect(guest.locator(".steps")).to_have_count(0)


def test_from_a_count_to_why_and_filling_it_in(visit, add, people):  # noqa: F811
    """Tools says how many miss something. "Why" says what caused it, and takes the number."""
    rid = add("No idea how many", ["4 cups flour", "1 lb ham"], servings=None, who="boss")
    page = visit("boss")
    page.goto("/settings/tools")
    page.locator(".line", has_text="don’t say how many they serve").get_by_role("link", name="Why").click()
    expect(page.locator(".cause")).to_contain_text("didn’t come from a web page", ignore_case=True)
    expect(page.locator(".cause")).to_contain_text("All of it weighs about")
    page.locator(".cause input").first.fill("5")
    press(page, "Save what is filled in")
    expect(page.locator("#main")).to_contain_text("None left")
    assert people["boss"].get(f"/api/recipes/{rid}")["servings"] == 5

    more = [add(f"Chops {n}", ["4 pork chops", "2 lb potatoes"], servings=None, who="boss") for n in range(2)]
    page.reload()
    page.get_by_role("button", name="Use all 2 suggestions").click()
    page.get_by_role("button", name="Fill in", exact=True).click()
    expect(page.locator("#main")).to_contain_text("None left")
    assert all(people["boss"].get(f"/api/recipes/{one}")["servings"] == 4 for one in more)
    for gap in ("no_nutrition", "unclear", "estimated", "no_time", "no_picture", "odd_servings", "no_notes"):
        page.goto(f"/settings/tools/why/{gap}")
        expect(page.locator(".gap-title")).to_be_visible()


def test_looking_after_the_site(visit, add, people, server):  # noqa: F811
    """A problem is shown on the page and beside Settings. After it is solved, neither is there."""
    picture = people["boss"].raw("POST", "/api/images", files={"file": make.photo(5)}).json()["ids"][0]
    add("Photo pie", images=[picture], who="boss")
    folder = FOLDERS[server] / "images"
    for file in folder.glob(f"{picture}*"):
        file.unlink()
    page = visit("boss")
    page.goto("/settings/tools")
    press(page, "Run maintenance now")
    toast(page, "Something needs your attention")
    expect(page.locator(".trouble")).to_contain_text("lost their file")
    page.goto("/settings")
    expect(page.locator("#main")).to_contain_text("1")
    page.goto("/settings/tools")
    press(page, "Get them from the web again")
    expect(page.locator(".trouble")).to_have_count(0)
    expect(page.locator(".setting", has_text="Maintenance")).to_contain_text("all is well")


def test_the_bar_for_selected_recipes_fits_a_phone(visit, add):  # noqa: F811
    """Its last button once fell off the screen."""
    add("Alpha")
    page = visit("ana", phone=True)
    press(page, "Select")
    page.locator(".card").first.tap()
    bar = page.locator("div.selection")
    expect(bar).to_be_visible()
    assert bar.evaluate("e => e.scrollWidth <= e.clientWidth")
    page.set_viewport_size({"width": 360, "height": 740})
    assert bar.evaluate("e => e.scrollWidth <= e.clientWidth")


def test_letters_and_fractions_go_together():
    """A browser only uses two files for one family when both give the same weights."""
    styles = (ROOT / "app/static/app.css").read_text("utf-8")
    weights = {}
    for block in re.findall(r"@font-face \{(.*?)\}", styles, re.S):
        value = lambda key: re.search(rf"{key}: ([^;]+);", block)[1]
        weights.setdefault(value("font-family"), set()).add(value("font-weight"))
        assert (ROOT / "app/static" / re.search(r"url\((.+?)\)", block)[1]).is_file()
    assert weights and all(len(ranges) == 1 for ranges in weights.values()), weights
