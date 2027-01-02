"""Uses the site in a real browser, the way a person would, on a server and database of its own.

Needs Chrome and `pip install playwright`; skipped without them. With LADLE_UNTESTED=1 it also lists the parts of the
interface that no test ran (see tests/untested.py).
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import date, timedelta
from urllib.parse import unquote

import pytest
import requests

import make
import untested
from conftest import ROOT, Client

sync = pytest.importorskip("playwright.sync_api")
CHROME = os.environ.get("CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
pytestmark = pytest.mark.skipif(not CHROME, reason="Chrome isn't installed")
expect = sync.expect
TODAY = date.today()


FOLDERS = {}  # where each server keeps its files, by address


def run_server(port, folder):
    """Start the app as its own program, as in real use. Returns it once it answers."""
    env = {**os.environ, "DATA_DIR": str(folder), "ALLOW_PRIVATE_URLS": "1"}
    command = [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port), "--log-level", "warning"]
    program = subprocess.Popen(command, cwd=ROOT, env=env)
    for _ in range(200):
        try:
            if requests.get(f"http://127.0.0.1:{port}/health", timeout=1).ok:
                return program
        except requests.RequestException:
            time.sleep(0.05)
    raise RuntimeError("The server didn't start")


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """The address of a server just for these tests, so nothing another test did is in the way."""
    folder = tmp_path_factory.mktemp("ui")
    program = run_server(9376, folder)
    FOLDERS["http://127.0.0.1:9376"] = folder
    yield "http://127.0.0.1:9376"
    program.kill()
    program.wait()


@pytest.fixture(scope="module")
def people(server):
    """An admin and a member who are signed in, and a visitor, for doing things behind the scenes."""
    boss, ana, guest = (Client(server) for _ in range(3))
    boss("POST", "/api/setup", {"username": "boss", "name": "Boss", "password": "password1"})
    boss("POST", "/api/users", {"username": "ana", "name": "Ana", "password": "password1"})
    ana("POST", "/api/login", {"username": "ana", "password": "password1"})
    return {"boss": boss, "admin": boss, "ana": ana, "guest": guest}


@pytest.fixture(scope="module")
def browser():
    with sync.sync_playwright() as playwright:
        chrome = playwright.chromium.launch(
            executable_path=CHROME,
            args=["--no-sandbox", "--no-proxy-server", "--autoplay-policy=no-user-gesture-required"],
        )
        yield chrome
        chrome.close()


@pytest.fixture
def visit(browser, server, people):
    """visit(user, phone) opens a page. The test fails if anything breaks in it or loads from another site."""
    problems, opened = [], []

    def watch(page):
        """Note everything that goes wrong in a page."""
        page.set_default_timeout(8000)
        page.on("pageerror", lambda error: problems.append(str(error)))
        page.on(
            "console", lambda message: "Content Security" in message.text and problems.append(message.text)
        )
        page.on(
            "request",
            lambda request: request.url.startswith((server, "data:", "blob:"))
            or problems.append(request.url),
        )

    def open_page(user=None, phone=False, watched=True, **options):
        size = {"viewport": {"width": 1280, "height": 900}}
        if phone:
            size = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
        context = browser.new_context(base_url=server, **size, **options)
        opened.append(context)
        page = context.new_page()
        untested.watch_scripts(page)
        if watched:
            watch(page)
        if user:
            page.goto("/login")
            page.get_by_label("User name").fill(user)
            page.get_by_label("Password").fill("password1")
            page.locator("form").get_by_role("button", name="Sign in").click()
            page.wait_for_url("**/")
            page.locator("#main h1").wait_for(state="attached")
        return page

    yield open_page
    for context in opened:
        for page in context.pages:
            untested.collect_scripts(page)
        context.close()
    assert not problems, problems


@pytest.fixture
def add(people):
    """add(title, ...) saves a recipe behind the scenes and returns its id. They are deleted after the test."""
    made = []

    def save(title, ingredients=("2 eggs",), steps=("Cook for 5 minutes.",), who="ana", **more):
        body = {"title": title, "ingredients": list(ingredients), "steps": list(steps), **more}
        made.append((who, people[who]("POST", "/api/recipes", body)["id"]))
        return made[-1][1]

    yield save
    for who, rid in made:
        people[who].raw("DELETE", f"/api/recipes/{rid}", {})


@pytest.fixture(autouse=True)
def clean_slate(people):
    """After each test: no recipes, lists, plans or collections of Ana's are left for the next one."""
    yield
    ana = people["ana"]
    for recipe in ana.get("/api/recipes?mine=1&limit=200")["recipes"]:
        ana("DELETE", f"/api/recipes/{recipe['id']}")
    ana("DELETE", "/api/import/batch")
    for one in ana.get("/api/lists")["lists"]:
        ana("DELETE", f"/api/lists/{one['id']}")
    for entry in ana.get(f"/api/plan?from={TODAY - timedelta(400)}&to={TODAY + timedelta(400)}")["entries"]:
        ana("DELETE", f"/api/plan/{entry['id']}")
    for food in ana.get("/api/pantry")["foods"]:
        ana("POST", "/api/pantry", {"remove": food["id"]})
    for one in ana.get("/api/collections")["collections"]:
        if one["mine"]:
            ana("DELETE", f"/api/collections/{one['id']}")


def toast(page, text):
    """Wait for a message at the bottom of the screen."""
    expect(page.locator("#toasts")).to_contain_text(text)


def press(page, name, **options):
    """Press the button with this name."""
    page.get_by_role("button", name=name, exact=options.pop("exact", True), **options).first.click()


def pick_menu(page, name):
    """Open the "More" menu of a page and choose from it."""
    page.locator("#main, .selection").get_by_role("button", name="More", exact=True).last.click()
    page.locator(".menu:visible").get_by_text(name, exact=True).click()


def unfold(page, title):
    """Open one of the closed parts at the bottom of a recipe, if it isn't open already."""
    part = page.locator(".fold", has=page.get_by_role("heading", name=title, exact=True))
    expect(part).to_be_visible()
    if part.get_attribute("open") is None:
        part.locator("summary").click()


# --- signing in ----------------------------------------------------------------------------------


def test_signing_in_and_out(visit, people):
    page = visit()
    page.goto("/shopping")  # needs an account, so it asks, and then goes on to that page
    page.get_by_label("User name").fill("ana")
    page.get_by_label("Password").fill("wrong one")
    page.locator("form").get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("alert")).to_contain_text("don't match")
    page.get_by_label("Password").fill("password1")
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", name="Shopping", exact=True)).to_be_visible()
    page.goto("/settings")
    press(page, "Sign out")
    expect(page.locator("#side").get_by_text("Sign in")).to_be_visible()
    assert (
        page.evaluate("Object.keys(localStorage).filter(k => /^(list-|checks-|session)/.test(k)).length") <= 1
    )


def test_making_an_account(visit, people):
    people["boss"]("PUT", "/api/settings", {"open_registration": True})
    page = visit()
    page.goto("/login")
    press(page, "Create an account")
    page.get_by_label("Your name").fill("New Person")
    page.get_by_label("User name").fill("newbie")
    page.get_by_label("Password").fill("short")
    press(page, "Create account")
    expect(page.get_by_role("alert")).to_contain_text("at least 8")
    page.get_by_label("Password").fill("password1")
    press(page, "Create account")
    expect(page.locator("#side")).to_contain_text("New Person")
    people["boss"]("PUT", "/api/settings", {"open_registration": False})


def test_closed_site(visit, people, add):
    rid = add("Hidden from visitors")
    people["boss"]("PUT", "/api/settings", {"public_browsing": False})
    page = visit()
    for address in ("/", f"/recipe/{rid}", "/collections"):
        page.goto(address)
        expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
        assert "Hidden from" not in page.content()
    people["boss"]("PUT", "/api/settings", {"public_browsing": True})


def test_session_that_ran_out(visit, people):
    page = visit("ana")
    page.context.clear_cookies()
    page.locator("#side").get_by_role("link", name="Shopping").click()
    expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
    page.get_by_label("User name").fill("ana")
    page.get_by_label("Password").fill("password1")
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", name="Shopping", exact=True)).to_be_visible()


# --- adding recipes ------------------------------------------------------------------------------


def test_import_with_photos_to_choose_from(visit, web):
    page = visit("ana")
    page.get_by_role("link", name="Add recipe").first.click()
    page.get_by_label("Recipe link").fill(web + "/gallery")
    press(page, "Get recipe")
    expect(page.get_by_role("heading", name="Check the recipe")).to_be_visible()
    expect(page.locator(".shot")).to_have_count(1)  # the main photo is chosen already
    expect(page.locator(".offer")).to_have_count(2)  # the others can be added
    assert page.locator(".offer img").first.evaluate("i => i.decode().then(() => i.naturalWidth)") > 300
    page.get_by_role("button", name="Add photo 1 from the page").click()
    expect(page.locator(".shot")).to_have_count(2)
    page.locator(".shot").nth(1).get_by_role("button", name="Remove").click()  # and put back
    expect(page.locator(".offer")).to_have_count(2)
    page.get_by_role("button", name="Add photo 2 from the page").click()
    press(page, "Make main")
    assert page.get_by_label("Author").input_value() == "Maya Lopez"
    press(page, "Save recipe")
    page.wait_for_url(re.compile(r"/recipe/\d+$"))
    expect(page.locator(".thumbnails button")).to_have_count(2)
    page.get_by_role("button", name="Picture 2").click()
    expect(page.get_by_role("button", name="Picture 2")).to_have_attribute("aria-pressed", "true")
    # Where it came from is at the bottom, out of the way of the cooking
    unfold(page, "About this recipe")
    about = page.locator(".about")
    expect(about).to_contain_text("Maya Lopez")
    expect(about).to_contain_text("March 9, 2024")
    expect(about).to_contain_text(f"{TODAY:%B} {TODAY.day}, {TODAY.year}, by Ana")
    link = about.get_by_role("link")
    assert link.get_attribute("href") == web + "/gallery" and "noopener" in link.get_attribute("rel")
    below = lambda part: page.locator(part).bounding_box()["y"]
    assert below(".about") > below(".steps") and below(".about") > below(".ingredient >> nth=0")
    # The same link again: it says so
    page.goto("/import")
    page.get_by_label("Recipe link").fill(web + "/gallery?utm_source=mail")
    page.keyboard.press("Enter")
    expect(page.get_by_text("You already have this one")).to_be_visible()


def test_import_check_and_correct(visit, web):
    page = visit("ana")
    page.goto("/import")
    page.get_by_label("Recipe link").fill(web + "/jsonld")
    press(page, "Get recipe")
    page.get_by_text("9 ingredients recognized").click()
    expect(page.locator(".recognized")).to_contain_text("cilantro")
    page.get_by_text("from the site left out").click()
    expect(page.locator("#main")).to_contain_text("tacos night")
    # Tags become standard names, and the ones from the ingredients can be left out
    tag = page.get_by_placeholder("Dinner, Mexican, slow cooker")
    for typed, said in (
        ("Crock Pot", "is kept as “slow cooker”"),
        ("cilanto", "Did you mean"),
    ):
        tag.fill(typed)
        page.keyboard.press("Enter")
        expect(page.locator(".editor")).to_contain_text(said)
    page.locator(".editor .help").get_by_role("button", name="cilantro", exact=True).click()
    tag.fill("Zibbly")
    page.keyboard.press("Enter")
    press(page, "Create “zibbly”")
    press(page, "Remove zibbly")
    press(page, "Remove garlic")
    expect(page.get_by_text("Left out:")).to_be_visible()
    page.locator(".editor .help").get_by_role("button", name="garlic").click()
    press(page, "Remove chicken")
    page.locator("[name=ingredients]").press("End")
    page.keyboard.type("\n1 cup flumpet\nsee the note")
    expect(page.locator(".recognized summary")).to_contain_text("1 of 11 not recognized")
    expect(page.locator(".recognized")).to_contain_text("flumpet (new)")
    press(page, "Save recipe")
    page.wait_for_url(re.compile(r"/recipe/\d+$"))
    tags = page.locator("#main").inner_text()
    assert "\nflumpet\n" in tags and "\nolive oil\n" in tags  # everything has a tag, known or not
    assert "slow cooker" in tags and "\nchicken\n" not in tags and "\ngarlic\n" in tags
    # Editing keeps the tag that was left out, left out
    pick_menu(page, "Edit")
    expect(page.get_by_text("Left out:")).to_be_visible()
    page.get_by_label("Name", exact=True).fill("")
    press(page, "Save changes")
    assert page.url.endswith("/edit")  # a recipe needs a name
    page.get_by_label("Name", exact=True).fill("Tacos")
    page.once("dialog", lambda box: box.dismiss())  # "Leave without saving?" No.
    page.get_by_role("link", name="Shopping").first.click()
    assert page.url.endswith("/edit")
    page.once("dialog", lambda box: box.dismiss())
    page.evaluate("history.back()")
    page.wait_for_timeout(300)
    assert page.url.endswith("/edit") and page.get_by_label("Name", exact=True).input_value() == "Tacos"
    press(page, "Save changes")
    expect(page.get_by_role("heading", level=1)).to_have_text("Tacos")


def test_cancel_goes_back(visit, add):
    rid = add("Untouched")
    page = visit("ana")
    page.goto(f"/recipe/{rid}")
    pick_menu(page, "Edit")
    press(page, "Cancel")
    page.wait_for_url(f"**/recipe/{rid}")


def test_type_a_recipe_in(visit):
    page = visit("ana")
    page.goto("/new")
    page.get_by_label("Name", exact=True).fill("Secret sauce")
    page.locator("[name=ingredients]").fill("For the base:\n2 tbsp mayo\n1 tsp fresh coriander")
    page.locator("[name=steps]").fill("1. Mix.\n\nTo finish:\nChill for 1 hour.")
    page.locator("[name=source_url]").fill("https://example.com/sauce")
    press(page, "Only me")
    files = [{"name": f"{n}.jpg", "mimeType": "image/jpeg", "buffer": make.photo(n)} for n in (1, 2)]
    with page.expect_file_chooser() as chooser:
        press(page, "Add pictures")
    chooser.value.set_files(files)
    expect(page.locator(".shot")).to_have_count(2)
    # A picture can also be dropped on the form
    drop = """(zone, bytes) => {
      const data = new DataTransfer()
      data.items.add(new File([new Uint8Array(bytes)], 'c.jpg', { type: 'image/jpeg' }))
      for (const type of ['dragover', 'dragleave', 'dragover', 'drop'])
        zone.dispatchEvent(new DragEvent(type, { dataTransfer: data, bubbles: true, cancelable: true }))
    }"""
    page.locator(".drop-zone").evaluate(drop, list(make.photo(3)))
    expect(page.locator(".shot")).to_have_count(3)
    page.locator(".shot").nth(2).get_by_role("button", name="Remove").click()
    expect(page.locator(".shot")).to_have_count(2)
    press(page, "Save recipe")
    expect(page.get_by_text("Only you can see this")).to_be_visible()
    expect(page.get_by_role("heading", name="For the base")).to_be_visible()
    expect(page.get_by_role("heading", name="To finish")).to_be_visible()
    assert page.locator(".about a").get_attribute("href") == "https://example.com/sauce"


def test_several_links_at_once(visit, web, people, add):
    add("Buttermilk Pancakes", ["2 cups flour", "2 eggs", "1 1/2 cups buttermilk"])
    page = visit("ana")
    page.goto("/import")
    links = [
        web + path for path in ("/headings", "/headings?utm_source=x", "/blocked", "/no-steps", "/microdata")
    ]
    page.get_by_label("Recipe link").fill("\n".join(links))
    press(page, "Add 5 recipes")
    batch = page.locator(".batch")
    expect(batch).to_contain_text("You can leave this page")
    page.goto("/")  # so do that, and come back
    page.goto("/import")
    page.get_by_role("button", name="Show", exact=True).click()
    expect(batch.get_by_role("heading")).to_contain_text("Finished: 1 of 5 added", timeout=40000)
    for group in (
        "Possible duplicates (1)",
        "Not a whole recipe (1)",
        "Need you to open them (1)",
        "Already here (1)",
        "Added (1)",
    ):
        expect(batch).to_contain_text(group)
    expect(batch).to_contain_text("the browser container that could open it isn't running")
    press(page, "Save anyway")
    expect(batch.get_by_role("heading")).to_contain_text("Finished: 2 of 5 added", timeout=20000)
    batch.locator("summary", has_text="Added (2)").click()
    expect(batch.get_by_role("link", name="Grandma's Beef Stew").first).to_be_visible()
    press(page, "Try again")
    expect(batch.get_by_role("heading")).to_contain_text("Finished", timeout=20000)
    press(page, "Check it")
    expect(page.locator("[name=title]")).to_have_value("Dip")
    page.goto("/import")
    page.get_by_role("button", name="Show", exact=True).click()
    press(page, "Clear this list")
    page.locator("dialog").get_by_role("button", name="Clear", exact=True).click()  # one couldn't be read
    expect(page.get_by_label("Recipe link")).to_be_visible()
    page.reload()
    expect(page.get_by_text("from last time")).to_have_count(0)


def test_duplicates(visit, people, add):
    first, second = add("Crepes", ["2 eggs", "1 cup milk"]), add("Easy Crepes", ["4 eggs", "2 cups milk"])
    add("Popovers", ["2 eggs", "1 cup milk"])
    page = visit("ana")
    # Typing one in that is there already
    page.goto("/new")
    page.get_by_label("Name", exact=True).fill("The Best Crepes")
    page.locator("[name=ingredients]").fill("2 eggs\n1 cup milk")
    page.locator("[name=steps]").fill("Fry.")
    press(page, "Save recipe")
    dialog = page.locator("dialog")
    expect(dialog).to_contain_text("You may already have this")
    dialog.get_by_role("button", name="Cancel").click()
    assert (
        page.url.endswith("/new") and page.get_by_label("Name", exact=True).input_value() == "The Best Crepes"
    )
    press(page, "Save recipe")
    press(page, "Save anyway")
    page.wait_for_url(re.compile(r"/recipe/\d+$"))
    # All of them side by side
    page.goto("/settings")
    page.get_by_role("link", name="Look for duplicates").click()
    expect(page.locator(".twin")).to_have_count(3)
    page.locator(".twin", has_text="The Best Crepes").get_by_role("button", name="Delete this one").click()
    dialog.get_by_role("button", name="Delete", exact=True).click()
    expect(page.locator(".twin")).to_have_count(2)
    press(page, "Keep all, they’re different")
    expect(page.get_by_text("No duplicates")).to_be_visible()
    assert people["ana"].get(f"/api/recipes/{first}") and people["ana"].get(f"/api/recipes/{second}")


def test_what_the_site_said(visit, web):
    page = visit("ana")
    page.goto("/import")
    page.get_by_label("Recipe link").fill(web + "/details")
    page.keyboard.press("Enter")
    press(page, "Save recipe")
    page.wait_for_url(re.compile(r"/recipe/\d+$"))
    for words in (
        "4.5 out of 5, from 1,812 ratings",
        "Tex-Mex",
        "crowd pleaser",
        "Dutch oven, Blender",
        "Lee Park",
        "February 3, 2025",
    ):
        expect(page.locator(".about")).to_contain_text(words)
    pick_menu(page, "Edit")
    press(page, "Save changes")  # going through the editor keeps them
    expect(page.locator(".about")).to_contain_text("Dutch oven")


def test_import_text_file_and_photo(visit, web, people, add):
    from PIL import Image, ImageDraw, ImageFont

    page = visit("ana")
    page.goto("/import")
    press(page, "Text")
    press(page, "Read text")
    toast(page, "Paste the recipe first")
    page.get_by_label("Recipe text").fill(
        "Omelette\n3 eggs\n1 tbsp butter\n\nMethod\nWhisk.\nFry for 3 minutes."
    )
    press(page, "Read text")
    expect(page.locator("[name=title]")).to_have_value("Omelette")
    press(page, "Start again")
    page.get_by_label("Recipe text").fill(make.PAGES["/layout"])  # the source of a page works too
    press(page, "Read text")
    expect(page.locator("[name=title]")).to_have_value("Lentil Soup")
    press(page, "Start again")

    press(page, "Photos and files")
    expect(page.get_by_role("button", name="Add", exact=True)).to_be_disabled()
    page.locator("input[type=file]").set_input_files(
        {"name": "p.html", "mimeType": "text/html", "buffer": make.PAGES["/layout"].encode()}
    )
    press(page, "Read file")
    expect(page.locator("[name=title]")).to_have_value("Lentil Soup")
    press(page, "Start again")
    page.locator("input[type=file]").set_input_files(
        {"name": "p.html", "mimeType": "text/html", "buffer": b"<p>no</p>"}
    )
    press(page, "Read file")
    expect(page.get_by_role("alert")).to_contain_text("no recipe")
    recipes = [
        {"@type": "Recipe", "name": "From file", "recipeIngredient": ["1 egg"]},
        {"@type": "Recipe", "name": "Empty"},
    ]
    page.locator("input[type=file]").set_input_files(
        {"name": "r.json", "mimeType": "application/json", "buffer": json.dumps(recipes).encode()}
    )
    press(page, "Add to my recipes")
    expect(page.locator(".batch")).to_contain_text("Finished: 2 of 2 added", timeout=20000)
    expect(page.locator(".batch")).to_contain_text("It had no ingredients and steps in the other app")
    press(page, "Add more")
    if not shutil.which("tesseract"):
        return
    card = Image.new("RGB", (1000, 700), "white")
    font = ImageFont.load_default(40)
    text = "Flat Bread\nIngredients\n2 cups flour\n1 cup yogurt\nMethod\nMix the flour and yogurt.\nFry for 3 minutes."
    ImageDraw.Draw(card).multiline_text((60, 60), text, fill="black", font=font, spacing=26)
    import io

    out = io.BytesIO()
    card.save(out, "PNG")
    page.locator("input[type=file]").set_input_files(
        {"name": "c.png", "mimeType": "image/png", "buffer": out.getvalue()}
    )
    press(page, "Read photo")
    expect(page.locator("[name=title]")).to_have_value("Flat Bread", timeout=30000)
    assert "2 cups flour" in page.locator("[name=ingredients]").input_value()
    page.get_by_text("Text found").click()


def test_link_of_one_recipe_is_not_given_to_the_next(visit, web):
    page = visit("ana")
    page.goto("/import")
    page.get_by_label("Recipe link").fill(web + "/jsonld")
    press(page, "Get recipe")
    expect(page.locator("[name=source_url]")).to_have_value(web + "/jsonld")
    press(page, "Start again")
    press(page, "Text")
    page.get_by_label("Recipe text").fill("Omelette\n3 eggs\n1 tbsp butter\nMethod\nWhisk.")
    press(page, "Read text")
    expect(page.locator("[name=title]")).to_have_value("Omelette")
    assert page.locator("[name=source_url]").input_value() == ""


def test_site_that_refuses_offers_other_ways(visit, web):
    page = visit("ana")
    page.goto("/import")
    press(page, "Get recipe")
    toast(page, "Paste a link first")
    page.get_by_label("Recipe link").fill(web + "/blocked")
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", name="Open it in your own browser")).to_be_visible()
    page.locator("summary", has_text="Bookmark button").click()
    page.get_by_role("link", name=re.compile("^Save to")).click()  # pressing it here explains what it is for
    toast(page, "Drag this to your bookmarks bar")
    press(page, "Paste the text")  # keeps the link of the page that was refused
    page.get_by_label("Recipe text").fill("Omelette\n3 eggs\n1 tbsp butter\nMethod\nWhisk.")
    press(page, "Read text")
    expect(page.locator("[name=source_url]")).to_have_value(web + "/blocked")


def test_bookmark_button_sends_the_page(visit, web):
    """The way past sites that block servers: the person's own browser hands the page over."""
    page = visit("ana", watched=False)
    page.goto("/settings")
    page.get_by_text("On a phone or tablet").click()
    box = page.get_by_label("Bookmark address")
    box.focus()
    code = box.input_value()
    other = page.context.new_page()
    other.goto(web + "/layout")
    with page.context.expect_page() as opened:
        other.evaluate(unquote(code)[len("javascript:") :])
    new = opened.value
    expect(new.get_by_role("heading", name="Check the recipe")).to_be_visible()
    assert new.locator("[name=title]").input_value() == "Lentil Soup"
    assert new.locator("[name=source_url]").input_value() == web + "/layout"


def test_shared_from_a_phone(visit, web):
    page = visit("ana", phone=True)
    page.goto(f"/import?title=Tacos&text=Look at this {web}/jsonld")
    expect(page.locator("[name=title]")).to_have_value("Chicken Tacos & Lime Crema")


def test_ai(visit, people, web):
    boss = visit("boss")
    boss.goto("/settings/site")
    press(boss, "OpenAI or compatible")
    boss.locator(".field", has_text="Leave empty for the usual one").locator("input").fill(web + "/v1")
    boss.get_by_label("API key").fill("bad")
    press(boss, "Check connection")
    toast(boss, "bad key")
    boss.get_by_label("API key").fill("good")
    press(boss, "Check connection")
    toast(boss, "Connected. 2 models")
    press(boss, "Local (Ollama)")
    boss.locator(".field", has_text="Leave empty for the usual one").locator("input").fill(web)
    # Turning a switch on this page must not wipe what is being typed
    boss.get_by_text("Members can create new tags").click()
    toast(boss, "Saved")
    boss.get_by_text("Members can create new tags").click()
    assert (
        boss.locator(".field", has_text="Leave empty for the usual one").locator("input").input_value() == web
    )
    press(boss, "Check connection")
    toast(boss, "Connected. 1 model")
    assert boss.get_by_label("Model", exact=True).input_value() == "gemma3:4b"
    press(boss, "Save AI settings")
    expect(boss.get_by_text("Use AI when a page has no readable recipe")).to_be_visible()

    page = visit("ana")
    page.goto("/import")
    page.get_by_label("Recipe link").fill(web + "/story")
    page.keyboard.press("Enter")
    expect(page.get_by_text("Read from AI")).to_be_visible()
    expect(page.get_by_text("isn't in the original text")).to_be_visible()
    press(page, "Start again")
    page.get_by_label("Recipe link").fill(web + "/jsonld")
    page.keyboard.press("Enter")
    expect(page.locator("[name=title]")).to_have_value(re.compile("Chicken Tacos"))
    press(page, "Clean up with AI")
    expect(page.locator("[name=title]")).to_have_value("Cacio e Pepe")
    press(page, "Start again")
    press(page, "Photos and files")
    page.locator("input[type=file]").set_input_files(
        {"name": "c.jpg", "mimeType": "image/jpeg", "buffer": make.photo(1)}
    )
    press(page, "Read with AI")
    expect(page.locator("[name=title]")).to_have_value("Cacio e Pepe")
    people["boss"]("PUT", "/api/settings", {"ai_auto": False})
    page.goto("/import")
    page.get_by_label("Recipe link").fill(web + "/story")
    page.keyboard.press("Enter")
    press(page, "Read with AI")
    expect(page.locator("[name=title]")).to_have_value("Cacio e Pepe")
    people["boss"]("PUT", "/api/settings", {"ai_provider": "off", "ai_url": "", "ai_auto": True})


# --- reading and cooking -------------------------------------------------------------------------

STEW = ["1 1/2 lb beef", "1 cup water", "For serving:", "2 tbsp parsley"]
STEW_STEPS = [
    "Brown the beef at 400°F.",
    "Add the water and simmer for 1 hour 30 minutes.",
    "Top with parsley.",
]


@pytest.fixture
def stew(add):
    """A recipe with groups, a time and a temperature."""
    return add(
        "Beef stew", STEW, STEW_STEPS, servings=4, prep_min=10, cook_min=100, notes="Better the next day.",
        nutrition={"calories": "500 kcal"}, tags=["dinner"], description="Warm.", yield_text="Makes 6 bowls",
    )  # fmt: skip


def test_scaling_and_units(visit, stew):
    page = visit("ana")
    page.goto(f"/recipe/{stew}")
    ingredients = page.locator(".ingredients")
    expect(page.locator(".recipe-facts")).to_contain_text("1 hr 50 min")
    press(page, "More servings")
    expect(page.get_by_label("Servings", exact=True)).to_have_value("5")
    press(page, "Fewer servings")
    page.get_by_label("Servings", exact=True).fill("8")
    page.keyboard.press("Tab")
    expect(ingredients).to_contain_text("3 lb")
    press(page, "Metric")
    expect(ingredients).to_contain_text("1.4 kg")
    expect(page.locator(".steps")).to_contain_text("205°C")
    page.reload()  # the choice of units is remembered, also for the next recipe
    expect(ingredients).to_contain_text("680 g")
    press(page, "US")
    press(page, "As written")
    page.get_by_label("Servings", exact=True).fill("nonsense")
    page.keyboard.press("Tab")
    expect(page.get_by_label("Servings", exact=True)).to_have_value("4")
    for address in (
        f"/recipe/{stew}?servings=-3",
        f"/recipe/{stew}?servings=0",
        f"/recipe/{stew}?servings=x",
    ):
        page.goto(address)
        expect(page.get_by_label("Servings", exact=True)).to_have_value("4")
    unfold(page, "Nutrition")
    expect(page.locator(".facts-label")).to_contain_text("Calories500")
    expect(page.locator(".units")).to_contain_text("Makes 6 bowls")


def test_checklist_and_steps_are_remembered(visit, stew):
    page = visit("ana")
    page.goto(f"/recipe/{stew}")
    line = page.locator(".checked-line")
    expect(line).to_be_hidden()
    page.locator(".ingredient", has_text="beef").click()
    page.get_by_role("button", name="Step 1 done").click()
    expect(line).to_contain_text("1 of 3 ready, 1 of 3 steps done")
    press(page, "More servings")  # redrawing keeps the marks
    expect(page.locator(".ingredient", has_text="beef").locator("input")).to_be_checked()
    page.reload()  # a locked phone or a closed tab
    expect(page.locator(".ingredient", has_text="beef").locator("input")).to_be_checked()
    expect(page.locator(".ingredient", has_text="parsley").locator("input")).not_to_be_checked()
    expect(page.locator(".steps li.done")).to_have_count(1)
    page.get_by_role("button", name="Step 1 done").click()  # and off again
    expect(page.locator(".steps li.done")).to_have_count(0)
    # The cooking view shares the same marks
    page.get_by_role("link", name="Start cooking").click()
    press(page, "Ingredients")
    expect(page.locator("dialog .ingredient", has_text="beef").locator("input")).to_be_checked()
    page.locator("dialog .ingredient", has_text="parsley").click()
    page.locator("dialog").get_by_role("button", name="Close").click()
    press(page, "Next")
    press(page, "Stop cooking")
    expect(line).to_contain_text("2 of 3 ready, 1 of 3 steps done")
    press(page, "Clear")
    expect(line).to_be_hidden()
    # Yesterday's marks are gone
    page.locator(".ingredient").first.click()
    page.evaluate(
        """() => { for (const k of Object.keys(localStorage)) if (k.startsWith('checks-recipe-')) {
        const v = JSON.parse(localStorage[k]); v.changed -= 24 * 3600e3; localStorage[k] = JSON.stringify(v) } }"""
    )
    page.reload()
    expect(page.locator(".ingredient input:checked")).to_have_count(0)


def test_checking_off_works_for_visitors(visit, stew):
    page = visit(phone=True)
    page.goto(f"/recipe/{stew}")
    page.locator(".ingredient", has_text="beef").tap()
    page.reload()
    expect(page.locator(".ingredient", has_text="beef").locator("input")).to_be_checked()


def test_cooking(visit, stew, people):
    page = visit("ana")
    page.goto(f"/recipe/{stew}?servings=8")
    page.get_by_role("link", name="Start cooking").click()
    cook = page.locator(".cook")
    expect(cook).to_contain_text("Step 1 of 3")
    expect(cook).to_contain_text("3 lb")  # the servings came along
    expect(page.get_by_role("button", name="Back", exact=True)).to_be_disabled()
    page.keyboard.press("ArrowRight")
    press(page, "1 hour 30 minutes")
    expect(page.get_by_role("timer")).to_contain_text(re.compile("1:(30:00|29:5)"))
    page.keyboard.press("ArrowLeft")
    expect(cook).to_contain_text("Step 1 of 3")
    page.reload()  # the timer survives
    expect(page.get_by_role("timer")).to_be_visible()
    press(page, "Stop timer")
    expect(page.get_by_role("timer")).to_have_count(0)
    press(page, "Next")
    press(page, "Next")
    press(page, "Finish")
    expect(cook).to_contain_text("All done")
    expect(cook).to_contain_text("Better the next day")
    press(page, "I made this")
    page.get_by_label("Note (optional)").fill("Less salt")
    press(page, "Lunch")
    press(page, "Save to calendar")
    toast(page, "Saved to the calendar")
    expect(page.get_by_text("Made 1 time, last today")).to_be_visible()
    expect(page.locator(".checked-line")).to_be_hidden()  # ready for the next time
    entry = people["ana"].get(f"/api/plan?from={TODAY}&to={TODAY}")["entries"][0]
    assert (entry["meal"], entry["note"], entry["servings"], entry["made"]) == ("lunch", "Less salt", 8, 1)
    page.goto(f"/recipe/{stew}/cook?step=1.7")
    expect(cook).to_contain_text("Step 2 of 3")
    page.keyboard.press("Escape")
    page.wait_for_url(f"**/recipe/{stew}")


def test_cooking_with_swipes(visit, stew):
    page = visit("ana", phone=True)
    page.goto(f"/recipe/{stew}/cook")
    swipe = """(stage, [from, to, down]) => {
      const point = (x, y) => new Touch({ identifier: 1, target: stage, clientX: x, clientY: y })
      stage.dispatchEvent(new TouchEvent('touchstart', { touches: [point(from, 300)], bubbles: true }))
      stage.dispatchEvent(new TouchEvent('touchend', { changedTouches: [point(to, 300 + down)], bubbles: true }))
    }"""
    stage = page.locator(".stage")
    for move, step in (
        ([300, 100, 5], 2),
        ([100, 300, 5], 1),
        ([300, 280, 5], 1),
        ([300, 200, 200], 1),
        ([300, 100, 0], 2),
        ([300, 100, 0], 3),
    ):
        stage.evaluate(swipe, move)
        expect(page.locator(".cook")).to_contain_text(f"Step {step} of 3")
    stage.evaluate(swipe, [300, 100, 0])
    expect(page.locator(".cook")).to_contain_text("All done")
    stage.evaluate(swipe, [300, 100, 0])  # a stray swipe doesn't record a meal
    expect(page.locator("dialog")).to_have_count(0)


def test_timer_rings_after_a_reload(visit, add):
    """The browser wants a press before it allows sound, and forgets about earlier ones when a page reloads."""
    rid = add("Quick", steps=["Rest for 1 minute."])
    page = visit("ana")
    page.add_init_script(
        """
      const start = OscillatorNode.prototype.start
      OscillatorNode.prototype.start = function (...a) { window.beeps = (window.beeps || 0) + 1; return start.apply(this, a) }"""
    )
    page.goto(f"/recipe/{rid}")
    page.locator(".time").click()
    page.evaluate(
        """() => { const t = JSON.parse(localStorage.timers); t[0].end = Date.now() + 1500; localStorage.timers = JSON.stringify(t) }"""
    )
    page.reload()
    page.locator("h1").click()
    page.wait_for_timeout(3000)
    assert page.evaluate("window.beeps") >= 3
    press(page, "Stop timer")


def test_timer_that_ends(visit, add):
    rid = add("Quick", steps=["Rest for 1 minute, then fry for 1 to 2 minutes."])
    page = visit("ana")
    page.goto(f"/recipe/{rid}")
    page.locator(".time").first.click()
    toast(page, "Timer started")
    page.evaluate(
        """() => { const t = JSON.parse(localStorage.timers); t[0].end = Date.now() + 700; localStorage.timers = JSON.stringify(t) }"""
    )
    page.reload()
    page.locator("body").click()
    expect(page.locator(".timer.done")).to_contain_text("Done", timeout=5000)
    press(page, "Stop timer")


def test_recipe_menu(visit, stew, people):
    page = visit("ana", permissions=["clipboard-read", "clipboard-write"])
    page.goto(f"/recipe/{stew}")
    pick_menu(page, "Copy as text")
    toast(page, "Copied")
    copied = page.evaluate("navigator.clipboard.readText()")
    assert copied.startswith("Beef stew\n\n1½ lb beef") and "2. Add the water" in copied
    page.evaluate("window.print = () => (window.printed = true)")
    pick_menu(page, "Print")
    page.wait_for_function("window.printed")
    pick_menu(page, "I made this")
    page.locator("dialog").get_by_role("button", name="Cancel").click()
    pick_menu(page, "I made this")
    page.get_by_label("When").fill(str(TODAY - timedelta(1)))
    press(page, "Save to calendar")
    expect(page.get_by_text("last yesterday")).to_be_visible()
    press(page, "Plan")
    press(page, "Add to calendar")
    toast(page, "Added to the calendar")
    page.reload()
    expect(page.get_by_text("Planned for today")).to_be_visible()
    # Rating, changing it, and taking it back
    unfold(page, "Ratings and comments")
    page.get_by_role("button", name="4 stars").click()
    page.get_by_label("Your comment").fill("Good")
    page.locator("form").get_by_role("button", name="Save").click()
    expect(page.locator(".recipe-facts")).to_contain_text("1 rating")
    people["boss"]("POST", f"/api/recipes/{stew}/review", {"rating": 2, "comment": "Salty"})
    page.reload()
    expect(page.locator(".review")).to_contain_text("Salty")
    page.get_by_role("button", name="4 stars").click()
    page.get_by_label("Your comment").fill("")
    page.locator("form").get_by_role("button", name="Save").click()
    expect(page.locator(".recipe-facts")).to_contain_text("2")
    page.locator(".heart-button").click()
    expect(page.locator(".heart-button")).to_have_attribute("aria-pressed", "true")
    # My own version, then delete it
    pick_menu(page, "Make my own version")
    expect(page.get_by_label("Name", exact=True)).to_have_value("Beef stew (copy)")
    press(page, "Save changes")
    page.wait_for_url(re.compile(r"/recipe/\d+$"))
    assert not page.url.endswith(f"/{stew}")
    pick_menu(page, "Delete")
    page.locator("dialog").get_by_role("button", name="Cancel").click()
    pick_menu(page, "Delete")
    page.locator("dialog").get_by_role("button", name="Delete").click()
    toast(page, "Deleted")
    expect(page.locator(".card")).to_have_count(1)


def test_copy_without_permission(visit, stew):
    """Over plain http browsers refuse to copy, so the text is shown instead."""
    page = visit("ana")
    page.goto(f"/recipe/{stew}")
    page.evaluate("() => { navigator.clipboard.writeText = () => Promise.reject(new Error('no')) }")
    pick_menu(page, "Copy as text")
    expect(page.get_by_label("Text to copy")).to_have_value(re.compile("Beef stew"))


def test_share_a_private_recipe(visit, add):
    picture = make.photo(4)
    page = visit("ana", permissions=["clipboard-read", "clipboard-write"])
    rid = add("Family secret", visibility="private", images=[])
    page.goto(f"/recipe/{rid}/edit")
    page.locator("input[type=file]").set_input_files(
        {"name": "a.jpg", "mimeType": "image/jpeg", "buffer": picture}
    )
    expect(page.locator(".shot")).to_have_count(1)
    press(page, "Save changes")
    page.wait_for_url(f"**/recipe/{rid}")
    pick_menu(page, "Share a link")
    press(page, "Create link")
    link = page.get_by_label("Link", exact=True).input_value()
    press(page, "Copy link")
    toast(page, "Copied")
    guest = visit()
    guest.goto(f"/recipe/{rid}")
    expect(guest.get_by_text("doesn't exist, or it's private")).to_be_visible()
    guest.goto(link)
    expect(guest.get_by_role("heading", level=1)).to_have_text("Family secret")
    assert guest.locator(".gallery img").first.evaluate("i => i.decode().then(() => i.naturalWidth)") > 0
    guest.get_by_role("link", name="Start cooking").click()
    expect(guest.locator(".cook")).to_contain_text("Step 1 of 1")
    press(guest, "Finish")
    press(guest, "Close")
    guest.wait_for_url(link)
    press(page, "Switch off this link")
    guest.reload()
    expect(guest.get_by_text("This link has been switched off")).to_be_visible()


def test_visitor_can_only_read(visit, stew):
    page = visit()
    page.goto("/")
    expect(page.locator(".card")).to_have_count(1)
    assert page.locator(".card .tick, .card .heart").count() == 0
    assert page.get_by_role("link", name="Add recipe").count() == 0
    page.locator(".card a").click()
    expect(page.get_by_role("heading", name="Method")).to_be_visible()
    unfold(page, "Ratings and comments")
    expect(page.get_by_text("No ratings yet")).to_be_visible()
    page.get_by_role("button", name="More", exact=True).click()
    assert page.locator(".menu button, .menu a").all_inner_texts() == ["Download", "Print", "Copy as text"]
    page.keyboard.press("Escape")
    expect(page.locator(".menu")).to_be_hidden()
    for address in ("/calendar", f"/recipe/{stew}/edit", "/new", "/import", "/settings", "/settings/people"):
        page.goto(address)
        expect(page.get_by_role("heading", name="Sign in")).to_be_visible()


# --- finding recipes -----------------------------------------------------------------------------


def test_search_and_filters(visit, add, people):
    add("Beef stew", ["2 lb beef", "1 onion"], tags=["dinner"], total_min=120)
    add(
        "Cilantro rice",
        ["1 cup rice", "1 bunch organic coriander leaves"],
        tags=["mexican", "slow cooker"],
        total_min=20,
    )
    omelette = add("Omelette", ["3 eggs"], tags=["breakfast"], total_min=10)
    page = visit("ana")
    cards, chips = page.locator(".card"), page.locator(".chips").first
    expect(cards).to_have_count(3)

    press(page, "Ingredients")
    page.get_by_label("Must have", exact=True).fill("coriander l")
    page.locator(".suggest li", has_text="cilantro").first.click()
    expect(cards).to_have_count(1)
    expect(chips).to_contain_text("With cilantro")
    page.reload()  # the address keeps the filter
    expect(cards).to_have_count(1)
    press(page, "Clear all")
    expect(cards).to_have_count(3)
    press(page, "Ingredients")
    without = page.get_by_label("Must not have", exact=True)
    without.fill("beef")
    page.wait_for_timeout(300)
    for key in ("ArrowDown", "ArrowUp", "ArrowDown", "Enter"):
        page.keyboard.press(key)
    expect(chips).to_contain_text("No beef")
    expect(cards).to_have_count(2)
    page.keyboard.press("Escape")  # closes the panel
    press(page, "Remove No beef")
    expect(cards).to_have_count(3)

    press(page, "Time")
    page.locator(".menu:visible").get_by_text("30 minutes or less").click()
    expect(cards).to_have_count(2)
    expect(page.get_by_role("button", name="Time", exact=True)).to_have_class(re.compile(r"\bon\b"))
    press(page, "Remove 30 min or less")
    press(page, "Course")
    page.locator(".panel:visible").get_by_role("button", name="breakfast").click()
    expect(cards).to_have_count(1)
    page.locator(".panel:visible").get_by_role("button", name="breakfast").click()
    expect(cards).to_have_count(3)
    page.locator("h1").dispatch_event("click")  # a click elsewhere closes the panel
    press(page, "Cuisine")
    page.locator(".panel:visible").get_by_role("button", name="mexican").click()
    press(page, "Remove mexican")

    people["ana"]("POST", f"/api/recipes/{omelette}/favorite", {"on": True})
    people["ana"](
        "POST", "/api/plan", {"entries": [{"day": str(TODAY), "recipe_id": omelette, "made": True}]}
    )
    for label, count, chip in (
        ("My favorites", 1, "Favorites"),
        ("Recipes I added", 3, "Added by me"),
        ("Not made yet", 2, "Not made yet"),
    ):
        press(page, "More", exact=True)
        page.locator(".panel:visible").get_by_label(label).check()
        expect(cards).to_have_count(count)
        press(page, f"Remove {chip}")
        expect(cards).to_have_count(3)

    search = page.get_by_label("Search recipes")
    search.fill("scallion")
    expect(page.get_by_text("No recipes with scallion")).to_be_visible()  # it says where one would do instead
    search.fill("nothing like this")
    expect(page.get_by_text("No recipes match")).to_be_visible()
    press(page, "Clear search and filters")
    expect(cards).to_have_count(3)
    assert search.input_value() == ""
    search.fill("rice")
    expect(cards).to_have_count(1)
    search.fill("")
    first = lambda: cards.first.locator("h3")
    sort = page.get_by_label("Sort by")
    for choice, title in (
        ("title", "Beef stew"),
        ("quickest", "Omelette"),
        ("most_made", "Omelette"),
        ("longest_ago", "Omelette"),
        ("", "Omelette"),
    ):
        sort.select_option(choice)
        expect(first()).to_have_text(title)
    sort.select_option("random")
    expect(cards).to_have_count(3)
    sort.select_option("rating")


def test_what_can_i_make(visit, add):
    add("Omelette", ["3 eggs", "1 tsp salt"])
    add("Big breakfast", ["3 eggs", "2 potatoes", "1 lb bacon", "1 avocado", "2 tomatoes"])
    add("Rice", ["1 cup rice"])
    page = visit("ana")
    page.goto("/pantry")
    page.get_by_label("Add to pantry").fill("rice, blorpstuff, eggs")
    press(page, "Add")
    toast(page, "Added rice, blorpstuff, eggs")  # an unknown food is taken as it is
    for name in ("eggs", "blorpstuff"):
        press(page, f"Change {name}")
        page.locator("dialog").get_by_role("button", name="Remove").click()
        expect(page.get_by_role("button", name=f"Change {name}")).to_have_count(0)
    expect(page.locator(".pantry-item")).to_have_count(1)
    page.goto("/")
    press(page, "What can I make?")
    box = page.get_by_placeholder("Chicken, rice, cilantro")
    box.fill("eggs")
    page.keyboard.press("Enter")
    press(page, "Find recipes")
    expect(page.locator(".card")).to_have_count(3)  # rice comes from the pantry
    expect(page.locator(".card", has_text="Omelette")).to_contain_text("You have everything")
    expect(page.locator(".card", has_text="Big breakfast")).to_contain_text("and 1 more")
    press(page, "Remove What I can make")
    page.goto("/pantry")
    press(page, "Change rice")
    page.locator("dialog").get_by_role("button", name="Remove").click()
    expect(page.get_by_text("Nothing here yet")).to_be_visible()


def test_back_returns_to_the_same_place(visit, people):
    for number in range(60):
        people["ana"]("POST", "/api/recipes", {"title": f"Recipe {number:02}", "steps": ["x"]})
    page = visit("ana")
    expect(page.locator(".card")).to_have_count(48)
    press(page, "Show more")
    expect(page.locator(".card")).to_have_count(60)
    card = page.locator(".card", has_text="Recipe 03")
    card.scroll_into_view_if_needed()
    place = page.evaluate("scrollY")
    assert place > 500
    card.locator("a").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Recipe 03")
    assert page.evaluate("scrollY") == 0
    page.go_back()
    expect(page.locator(".card")).to_have_count(60)
    expect(card).to_be_in_viewport()
    assert abs(page.evaluate("scrollY") - place) < 60
    page.go_forward()
    expect(page.get_by_role("heading", level=1)).to_have_text("Recipe 03")


def test_first_visit_and_unknown_pages(visit, people):
    page = visit("ana")
    expect(page.get_by_text("Add your first recipe")).to_be_visible()
    guest = visit()
    guest.goto("/")
    expect(guest.get_by_text("Nothing here yet")).to_be_visible()
    guest.goto("/collections")
    expect(guest.get_by_text("No collections yet")).to_be_visible()
    for address in (
        "/nonsense",
        "/recipe/999999",
        "/collections/99999",
        "/shopping/99999",
        "/recipe/abc",
        "/calendar/x",
    ):
        page.goto(address)
        expect(page.locator(".empty")).to_contain_text("This page couldn’t open")
    page.goto("/recipe/99999999999999999999999")
    expect(page.locator(".empty")).to_contain_text("couldn’t open")
    press(page, "Try again")
    page.get_by_role("link", name="All recipes").click()
    expect(page.get_by_text("Add your first recipe")).to_be_visible()


# --- choosing several ----------------------------------------------------------------------------


def test_pick_several_then_shop_and_plan(visit, add, people):
    add("Pancakes", ["2 cups flour", "3 eggs"], servings=4)
    add("Tacos", ["1 lb chicken thighs", "1/2 cup organic cilantro", "1 egg"], servings=2)
    people["ana"]("POST", "/api/pantry", {"add": "flour"})
    page = visit("ana")

    def pick():
        """Select both recipes."""
        for title in ("Pancakes", "Tacos"):
            page.locator(".card", has_text=title).hover()
            page.get_by_label(f"Select {title}").check()

    pick()
    press(page, "Plan")
    page.get_by_label("Meal for Tacos").select_option("lunch")
    page.get_by_label("Date for Tacos").fill(str(TODAY + timedelta(5)))
    press(page, "Add to calendar")
    toast(page, "Added to the calendar")
    expect(page.locator(".selection")).to_have_count(0)
    planned = people["ana"].get(f"/api/plan?from={TODAY}&to={TODAY + timedelta(9)}")["entries"]
    assert [(entry["title"], entry["day"], entry["meal"]) for entry in planned] == [
        ("Pancakes", str(TODAY + timedelta(1)), "dinner"),
        ("Tacos", str(TODAY + timedelta(5)), "lunch"),
    ]
    page.reload()
    expect(page.locator(".coming-up")).to_contain_text("Tacos")

    pick()
    page.locator(".selection").get_by_role("button", name="Shopping list").click()
    dialog = page.locator("dialog")
    expect(dialog.locator("label", has_text="egg")).to_contain_text("4")  # 3 and 1 were added together
    expect(dialog.locator("label", has_text="flour").locator("input")).not_to_be_checked()  # in the pantry
    dialog.locator(".line", has_text="Tacos").get_by_role("button", name="More servings").click()
    expect(dialog.locator("label", has_text="chicken")).to_contain_text("1½ lb")
    dialog.locator("label", has_text="cilantro").locator("input").uncheck()
    press(page, "Add to shopping list")
    press(page, "Open list")
    items = page.locator(".item")
    expect(items).to_have_count(2)
    expect(page.locator("#main")).to_contain_text("Meat & poultry")
    # A second time, the unfinished list is suggested, and a new one can be chosen
    page.goto("/")
    pick()
    page.locator(".selection").get_by_role("button", name="Shopping list").click()
    dialog.locator("select").select_option("new")
    dialog.get_by_label("Name").fill("Second list")
    press(page, "Add to shopping list")
    toast(page, "Added to your shopping list")
    assert [one["name"] for one in people["ana"].get("/api/lists")["lists"]][0] == "Second list"
    people["ana"]("POST", "/api/pantry", {"remove": people["ana"].get("/api/pantry")["foods"][0]["id"]})


def test_change_several_at_once(visit, add, people):
    ids = [add("One"), add("Two"), add("Three")]
    page = visit("ana")

    def pick(*titles):
        """Select recipes by name."""
        for title in titles:
            page.locator(".card", has_text=title).hover()
            page.get_by_label(f"Select {title}").check()

    pick("One", "Two")
    pick_menu(page, "Add a tag")
    page.get_by_label("Type a tag").fill("Crockpot")
    page.keyboard.press("Enter")
    toast(page, "was saved as “slow cooker”")
    pick("One", "Two")
    pick_menu(page, "Change who can see them")
    page.locator("dialog").get_by_role("button", name="Members").click()
    page.locator("dialog").get_by_role("button", name="Save").click()
    toast(page, "Saved")
    expect(page.locator(".badge")).to_have_count(2)
    pick("One", "Two")
    press(page, "Collection")
    page.get_by_label("New collection name").fill("Favorites of ours")
    page.locator("dialog").get_by_role("button", name="Create").click()
    expect(page.locator("dialog")).to_contain_text("2 recipes")
    page.locator("dialog").get_by_role("button", name="Done").click()
    pick("Three")
    press(page, "Collection")
    page.locator("dialog").get_by_label("Favorites of ours").check()
    toast(page, "Added to Favorites of ours")
    expect(page.locator("dialog")).to_contain_text("3 recipes")
    page.locator("dialog").get_by_role("button", name="Done").click()
    pick("One")
    press(page, "Clear selection")
    expect(page.locator(".selection")).to_have_count(0)
    pick("Three")
    pick_menu(page, "Delete")
    page.locator("dialog").get_by_role("button", name="Cancel").click()
    expect(page.locator(".selection")).to_be_visible()  # nothing was done, so it stays selected
    pick_menu(page, "Delete")
    page.locator("dialog").get_by_role("button", name="Delete").click()
    expect(page.locator(".card")).to_have_count(2)
    people["ana"].get(f"/api/recipes/{ids[2]}", status=404)


def test_choosing_on_a_phone(visit, add):
    add("One")
    add("Two")
    page = visit("ana", phone=True)
    press(page, "Select")
    page.locator(".card", has_text="One").tap()  # a press on the card selects it instead of opening it
    expect(page.locator(".selection")).to_contain_text("1")
    assert page.url.endswith("/")
    page.locator(".card", has_text="One").tap()
    expect(page.locator(".selection")).to_have_count(0)
    page.locator(".card", has_text="Two").tap()
    press(page, "Done")
    expect(page.locator(".selection")).to_have_count(0)
    # All filters are on one sheet
    press(page, "Filters")
    sheet = page.locator("dialog")
    sheet.get_by_label("Longest total time").select_option("15")
    sheet.get_by_label("My favorites").check()
    press(page, "Show recipes")
    expect(page.get_by_text("No recipes match")).to_be_visible()
    page.locator(".heart").count()


def test_collections(visit, add, people):
    first, second = add("Pie", tags=["dessert"]), add("Tart")
    page = visit("ana")
    page.goto("/collections")
    press(page, "New collection")
    press(page, "Create collection")
    toast(page, "Give the collection a name")
    page.get_by_label("Name").fill("Baking")
    page.get_by_label("Description").fill("For the holidays")
    press(page, "Everyone")
    press(page, "Create collection")
    expect(page.get_by_role("heading", name="Baking")).to_be_visible()
    expect(page.get_by_text("No recipes here yet")).to_be_visible()
    cid = page.url.rsplit("/", 1)[1]
    people["ana"]("PATCH", f"/api/collections/{cid}", {"add": [first, second]})
    page.reload()
    expect(page.locator(".card")).to_have_count(2)
    page.locator(".card", has_text="Tart").hover()
    page.get_by_label("Select Tart").check()
    page.locator(".page-head").get_by_role("button", name="More").click()
    page.get_by_text("Remove selected recipes").click()
    toast(page, "Removed from the collection")
    expect(page.locator(".card")).to_have_count(1)
    page.locator(".page-head").get_by_role("button", name="More").click()
    page.get_by_text("Change", exact=True).click()
    page.get_by_label("Name").fill("Sweet things")
    page.locator("dialog").get_by_role("button", name="Save").click()
    expect(page.get_by_role("heading", name="Sweet things")).to_be_visible()
    guest = visit()
    guest.goto("/collections")
    expect(guest.locator(".collection")).to_contain_text("By Ana")
    guest.locator(".collection").click()
    expect(guest.locator(".card")).to_have_count(1)
    phone = visit("ana", phone=True)
    phone.goto(f"/collections/{cid}")
    press(phone, "Select")  # works here too
    phone.locator(".card").tap()
    expect(phone.locator(".selection")).to_be_visible()
    press(phone, "Done")
    page.locator(".page-head").get_by_role("button", name="More").click()
    page.get_by_text("Delete", exact=True).click()
    page.locator("dialog").get_by_role("button", name="Delete").click()
    expect(page.get_by_text("No collections yet")).to_be_visible()
    people["ana"].get(f"/api/recipes/{first}")  # the recipes stay


# --- calendar ------------------------------------------------------------------------------------


def test_calendar(visit, add, people):
    stew = add("Beef stew", ["2 lb beef"], servings=4)
    page = visit("ana")
    page.goto("/calendar?view=month&day=2031-05-15")
    expect(page.get_by_role("heading", level=1)).to_have_text("May 2031")
    page.get_by_label("Add a meal on Wed, May 14").click()
    dialog = page.locator("dialog")
    press(page, "Add to calendar")
    toast(page, "Choose a recipe or an idea")
    dialog.get_by_label("What to eat").fill("stew")
    dialog.locator(".suggest li", has_text="Beef stew").click()
    press(page, "Add to calendar")
    stew_entry = page.locator(".meal", has_text="Beef stew")
    expect(stew_entry).to_be_visible()
    # Something that isn't a recipe. What is still in the box wins over an earlier choice.
    page.get_by_label("Add a meal on Thu, May 15").click()
    dialog.get_by_label("What to eat").fill("stew")
    dialog.locator(".suggest li", has_text="Beef stew").click()
    dialog.get_by_label("What to eat").fill("Leftovers")
    dialog.get_by_role("button", name="Lunch").click()
    press(page, "Add to calendar")
    expect(page.locator(".meal", has_text="Leftovers")).to_be_visible()
    # Move by dragging, and by changing the date
    cells = page.locator(".day")
    stew_entry.drag_to(cells.filter(has=page.get_by_label("Add a meal on Tue, May 13")))
    toast(page, "Moved to Tue, May 13")
    stew_entry.click()
    dialog.get_by_label("Date").fill("2031-05-20")
    dialog.get_by_label("Meal").select_option("lunch")
    dialog.get_by_label("Note").fill("With bread")
    dialog.get_by_role("button", name="More servings").click()
    dialog.get_by_label("Made it").check()
    dialog.get_by_role("button", name="Save").click()
    expect(page.locator(".meal.made", has_text="Beef stew")).to_be_visible()
    entries = people["ana"].get("/api/plan?from=2031-05-20&to=2031-05-20")["entries"]
    assert [(e["meal"], e["note"], e["servings"], e["made"]) for e in entries] == [
        ("lunch", "With bread", 5, 1)
    ]
    press(page, "Later")
    expect(page.get_by_role("heading", level=1)).to_have_text("June 2031")
    press(page, "Earlier")
    press(page, "Week")
    page.goto("/calendar?view=week&day=2031-05-20")
    expect(page.get_by_role("heading", level=1)).to_have_text("May 18 to May 24")
    meal = page.locator(".week-meal", has_text="Beef stew")
    expect(meal).to_contain_text("With bread")
    meal.get_by_role("button", name="Made").click()
    toast(page, "Marked as not made")
    press(page, "Mark made")
    toast(page, "Marked as made")
    meal.locator(".name").click()
    dialog.get_by_role("link", name="Open recipe").click()
    page.wait_for_url(f"**/recipe/{stew}?servings=5")
    page.go_back()
    press(page, "Later")
    expect(page.get_by_role("heading", level=1)).to_have_text("May 25 to May 31")
    press(page, "Earlier")
    page.locator(".week-meal .name").click()
    dialog.get_by_role("button", name="Remove").click()
    toast(page, "Removed from the calendar")
    expect(page.locator(".week-meal")).to_have_count(0)
    press(page, "Shop for the week")
    toast(page, "Nothing to shop for")
    page.goto("/calendar?view=nonsense&day=whenever")
    expect(page.locator(".day.today")).to_have_count(1)
    press(page, "Today")


def test_shop_for_the_week(visit, add, people):
    stew = add("Beef stew", ["2 lb beef"], servings=4)
    entries = [{"day": str(TODAY), "recipe_id": stew, "servings": 8}, {"day": str(TODAY), "title": "Out"}]
    people["ana"]("POST", "/api/plan", {"entries": entries})
    page = visit("ana")
    page.goto("/calendar?view=month")
    press(page, "Shop for the week")
    expect(page.locator("dialog")).to_contain_text("Beef stew (today)")
    expect(page.locator("dialog label", has_text="beef")).to_contain_text("4 lb")
    press(page, "Cancel")


def test_calendar_on_a_phone(visit, people):
    people["ana"]("POST", "/api/plan", {"entries": [{"day": str(TODAY), "title": "Soup"}]})
    page = visit("ana", phone=True)
    page.goto("/calendar")
    expect(page.locator(".week-meal")).to_contain_text("Soup")  # starts with the week, which fits better
    press(page, "Month")
    expect(page.locator(".day.today .dots i")).to_have_count(1)
    page.locator(".day.today").tap()
    expect(page.locator(".week-meal")).to_contain_text("Soup")


# --- shopping ------------------------------------------------------------------------------------


def test_shopping_list(visit, people):
    page = visit("ana")
    page.evaluate("window.print = () => (window.printed = true)")
    page.locator("#side").get_by_role("link", name="Shopping").click()
    expect(page.get_by_text("No lists yet")).to_be_visible()
    press(page, "New list")
    page.locator("dialog").get_by_label("Name").fill("Weekend")
    page.get_by_label("Only I can see it").check()
    press(page, "Create list")
    expect(page.get_by_text("This list is empty")).to_be_visible()
    box = page.get_by_label("Add an item")
    press(page, "Add")  # nothing typed: nothing happens
    for text in ("2 lbs organic coriander leaves", "1/2 cup cilantro", "paper towels", "3 onions"):
        box.fill(text)
        page.keyboard.press("Enter")
        expect(box).to_have_value("")
    herb = page.locator(".item", has_text="Cilantro")
    expect(herb.locator(".amount")).to_have_text("2 lb + ½ cup")
    headings = page.locator(".aisle h2")
    expect(headings).to_have_text(["Produce", "Other"])
    # Changing the name keeps both amounts
    press(page, "Change cilantro")
    expect(page.locator("dialog input")).to_have_value("2 lb + ½ cup cilantro")
    page.locator("dialog").get_by_role("button", name="Save").click()  # nothing changed
    press(page, "Change cilantro")
    page.locator("dialog input").fill("2 lb + ½ cup parsley")
    page.locator("dialog").get_by_role("button", name="Save").click()
    expect(page.locator(".item", has_text="Parsley").locator(".amount")).to_have_text("2 lb + ½ cup")
    press(page, "Change paper towels")
    page.locator("dialog").get_by_role("button", name="Close").click()
    press(page, "Change paper towels")
    page.locator("dialog").get_by_role("button", name="Remove").click()
    expect(page.locator(".item")).to_have_count(2)
    # Checking off
    page.locator(".item", has_text="Parsley").locator("input").focus()
    page.keyboard.press("Space")
    expect(page.get_by_role("heading", name="In the basket (1)")).to_be_visible()
    expect(page.locator(".item.done input")).to_be_focused()  # a keyboard user stays where they were
    page.locator(".item", has_text="Onion").locator("input").check()
    expect(page.get_by_text("Everything is checked off")).to_be_visible()
    pick_menu(page, "Uncheck everything")
    expect(page.locator(".item.done")).to_have_count(0)
    page.locator(".item", has_text="Onion").locator("input").check()
    pick_menu(page, "Remove checked items")
    expect(page.locator(".item")).to_have_count(1)
    pick_menu(page, "Rename")
    page.locator("dialog input").fill("Sunday")
    page.locator("dialog").get_by_role("button", name="Save").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("Sunday")
    people["boss"].get("/api/lists/" + page.url.rsplit("/", 1)[1], status=404)  # private
    pick_menu(page, "Share with household")
    page.wait_for_timeout(300)
    people["boss"].get("/api/lists/" + page.url.rsplit("/", 1)[1])
    pick_menu(page, "Print")
    page.wait_for_function("window.printed")
    page.get_by_role("link", name="All lists").click()
    expect(page.locator(".list-row")).to_contain_text("1 to get")
    expect(page.locator(".list-row")).to_contain_text(f"{TODAY:%b} {TODAY.day}")
    page.locator(".list-row").click()
    pick_menu(page, "Delete list")
    page.locator("dialog").get_by_role("button", name="Cancel").click()
    pick_menu(page, "Delete list")
    page.locator("dialog").get_by_role("button", name="Delete").click()
    expect(page.get_by_text("No lists yet")).to_be_visible()


def test_two_people_on_one_list(visit, people):
    lid = people["ana"]("POST", "/api/lists", {"name": "Together", "items": [{"name": "rice"}]})["id"]
    ana, boss = visit("ana"), visit("boss")
    for page in (ana, boss):
        page.goto(f"/shopping/{lid}")
    ana.locator(".item input").check()
    expect(boss.locator(".item.done")).to_have_count(1, timeout=9000)
    boss.get_by_label("Add an item").fill("milk")
    boss.keyboard.press("Enter")
    expect(ana.locator(".item", has_text="Milk")).to_be_visible(timeout=9000)


def test_set_up_then_shop_without_a_connection(browser, tmp_path):
    """A new site, set up in the browser. Then the server is stopped, as if the phone lost its signal in the shop."""
    port = 9377
    program = run_server(port, tmp_path)
    phone = {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True}
    context = browser.new_context(base_url=f"http://127.0.0.1:{port}", **phone)
    try:
        page = context.new_page()
        untested.watch_scripts(page)
        page.set_default_timeout(8000)
        page.goto("/shopping")
        expect(page.get_by_role("heading", name="Set up your recipe site")).to_be_visible()
        page.get_by_label("Your name").fill("Ana")
        page.get_by_label("User name").fill("ana")
        page.get_by_label("Password").fill("password1")
        press(page, "Create account")
        expect(page.get_by_text("Add your first recipe")).to_be_visible()

        ana = Client(f"http://127.0.0.1:{port}")
        ana("POST", "/api/login", {"username": "ana", "password": "password1"})
        rid = ana(
            "POST", "/api/recipes", {"title": "Omelette", "ingredients": ["3 eggs"], "steps": ["Cook."]}
        )["id"]
        lid = ana("POST", "/api/lists", {"name": "Shop", "items": []})["id"]
        ana("POST", f"/api/lists/{lid}/items", {"text": "3 eggs\n1 lb chicken"})
        eggs = lambda: next(i for i in ana.get(f"/api/lists/{lid}")["items"] if i["name"] == "eggs")[
            "checked"
        ]
        page.wait_for_function("navigator.serviceWorker.controller")
        page.goto("/")
        page.wait_for_selector(".card")
        page.goto(f"/recipe/{rid}")
        expect(page.get_by_role("heading", level=1)).to_have_text("Omelette")
        page.goto(f"/shopping/{lid}")
        page.wait_for_selector(".item")
        page.wait_for_timeout(1000)  # the offline copy is made in the background

        program.kill()
        program.wait()
        page.locator(".item", has_text="Eggs").locator("input").check()
        expect(page.get_by_text("You're offline")).to_be_visible()
        page.reload()  # reopened in the shop
        expect(page.locator(".item.done", has_text="Eggs")).to_be_visible()
        page.goto(f"/recipe/{rid}")  # a recipe opened earlier still opens
        expect(page.get_by_role("heading", level=1)).to_have_text("Omelette")
        page.goto("/collections")  # one that wasn't says why
        expect(page.get_by_role("heading", name="You're offline")).to_be_visible()
        page.goto(f"/shopping/{lid}")
        program = run_server(port, tmp_path)
        assert eggs() == 0
        expect(page.get_by_text("You're offline")).to_be_hidden(timeout=12000)
        assert eggs() == 1
        ana(
            "POST", f"/api/lists/{lid}/items", {"text": "bananas"}
        )  # added by someone else, turns up by itself
        expect(page.locator(".item", has_text="Banana")).to_be_visible(timeout=9000)
        untested.collect_scripts(page)
    finally:
        context.close()
        program.kill()
        program.wait()


# --- settings ------------------------------------------------------------------------------------


def test_your_settings(visit, people):
    page = visit("ana", permissions=["clipboard-read", "clipboard-write"])
    page.goto("/settings")
    page.get_by_label("Your name").fill("Ana B")
    page.locator("form").first.get_by_role("button", name="Save").click()
    toast(page, "Saved")
    page.reload()
    expect(page.locator("#side")).to_contain_text("Ana B")
    press(page, "Dark")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    page.reload()  # before anything is drawn, so there is no white flash
    assert page.evaluate("getComputedStyle(document.body).backgroundColor") != "rgb(255, 255, 255)"
    press(page, "Match device")
    page.get_by_role("group", name="Amounts").get_by_role("button", name="Metric").click()
    page.get_by_role("group", name="New recipes can be seen by").get_by_role("button", name="Members").click()
    toast(page, "Saved")
    page.wait_for_timeout(300)
    preferences = people["ana"].get("/api/boot")["user"]["prefs"]
    assert (preferences["units"], preferences["visibility"], preferences["theme"]) == (
        "metric",
        "members",
        "auto",
    )
    press(page, "Create calendar address")
    address = page.get_by_label("Calendar address").input_value()
    assert requests.get(address).text.startswith("BEGIN:VCALENDAR")
    press(page, "Copy address")
    toast(page, "Copied")
    press(page, "Switch off")
    expect(page.get_by_role("button", name="Create calendar address")).to_be_visible()
    assert requests.get(address).status_code == 404
    with page.expect_download() as download:
        page.get_by_role("link", name="Recipes I added").click()
    assert download.value.suggested_filename == "my-recipes.json"
    page.get_by_label("Current password").fill("wrong")
    page.get_by_label(re.compile("^New password")).fill("password2")
    press(page, "Change password")
    toast(page, "current password isn't right")
    page.get_by_label("Current password").fill("password1")
    press(page, "Change password")
    toast(page, "Password changed")
    people["ana"]("POST", "/api/login", {"username": "ana", "password": "password2"})
    people["ana"]("PATCH", "/api/me", {"password": "password2", "new_password": "password1", "name": "Ana"})
    people["ana"]("PATCH", "/api/me", {"prefs": {"units": "original", "visibility": "public"}})


def test_site_settings(visit, people):
    page = visit("boss")
    page.goto("/settings/site")
    page.get_by_label("Site name").fill("Our Kitchen")
    page.locator("form").first.get_by_role("button", name="Save").click()
    expect(page.locator("#side")).to_contain_text("Our Kitchen")
    switch = page.get_by_role("switch", name=re.compile("Anyone can read"))
    switch.click()
    toast(page, "Saved")
    assert not people["guest"].get("/api/boot")["public_browsing"]
    page.context.set_offline(True)  # it can't be saved now: the switch goes back
    switch.click()
    toast(page, "Can't reach the server")
    expect(switch).not_to_be_checked()
    page.context.set_offline(False)
    switch.click()
    page.wait_for_timeout(300)
    assert people["guest"].get("/api/boot")["public_browsing"]
    press(page, "Claude")
    expect(page.get_by_text("Nothing else is sent")).to_be_visible()
    press(page, "Off")
    press(page, "Save AI settings")
    toast(page, "Saved")


def test_people(visit, people):
    page = visit("boss")
    page.goto("/settings/people")
    dialog = page.locator("dialog")
    box = lambda name: dialog.get_by_role("textbox", name=re.compile(f"^{name}"))
    press(page, "Add a person")
    box("User name").fill("dee")
    box("Password").fill("short")
    press(page, "Add person")
    toast(page, "at least 8")
    box("Password").fill("password1")
    dialog.get_by_label("What they can do").select_option("admin")
    press(page, "Add person")
    row = page.locator(".person", has_text="dee")
    expect(row).to_contain_text("Site admin")
    choose = lambda name: (
        press(page, "Actions for dee"),
        row.get_by_role("button", name=name, exact=True).click(),
    )
    press(page, "New household")
    box("Name").fill("Next door")
    press(page, "Create household")
    expect(page.locator(".line", has_text="Next door")).to_contain_text("0 people")
    choose("Change")
    box("Name").fill("Dee Dee")
    box("Email").fill("dee@home.test")
    dialog.get_by_label("Next door").check()
    dialog.get_by_label("Site admin: can change").uncheck()
    dialog.get_by_label("Can sign in").uncheck()
    press(page, "Save")
    expect(page.locator(".line", has_text="Next door").last).to_contain_text("1 person")
    expect(row).to_contain_text("dee, dee@home.test")
    expect(row).to_contain_text(", Next door")  # in both
    expect(row).to_contain_text("Can’t sign in")
    dee = next(user for user in people["boss"].get("/api/users")["users"] if user["username"] == "dee")
    assert not dee["admin"] and not dee["active"] and dee["name"] == "Dee Dee"
    row = page.locator(".person", has_text="Dee Dee")
    press(page, "Actions for Dee Dee")
    row.get_by_role("button", name="Set a password").click()
    box("Password").fill("password3")
    press(page, "Set password")
    toast(page, "Password set")
    press(page, "Actions for Dee Dee")
    row.get_by_role("button", name="Link for a new password").click()
    assert "/reset/" in dialog.get_by_label("Link", exact=True).input_value()
    page.keyboard.press("Escape")
    # The only admin can't lock everyone out
    press(page, "Actions for Boss")
    page.locator(".person", has_text="Boss").get_by_role("button", name="Change", exact=True).click()
    dialog.get_by_label("Can sign in").uncheck()
    press(page, "Save")
    toast(page, "This is the only admin")
    press(page, "Cancel")
    press(page, "Actions for Dee Dee")
    row.get_by_role("button", name="Delete account").click()
    dialog.get_by_role("button", name="Delete account").click()
    expect(row).to_have_count(0)
    press(page, "Actions for Next door")
    press(page, "Rename")
    box("Name").fill("Down the road")
    press(page, "Save")
    press(page, "Actions for Down the road")
    press(page, "Delete")
    dialog.get_by_role("button", name="Delete").click()
    expect(page.locator(".line", has_text="Down the road")).to_have_count(0)


def test_joining_with_an_invitation(visit, people):
    page = visit("boss")
    page.goto("/settings/people")
    press(page, "Invite")
    page.locator("dialog").get_by_role("button", name="Invite").click()
    link = page.locator("dialog").get_by_label("Link", exact=True).input_value()
    page.locator("dialog").get_by_role("button", name="Close").click()
    expect(page.get_by_text("Link without an address")).to_be_visible()
    guest = visit()
    guest.goto(link)
    expect(guest.get_by_role("heading", name=re.compile("^Join"))).to_be_visible()
    guest.get_by_label("Your name").fill("Gus")
    guest.get_by_label("User name").fill("gus")
    guest.get_by_label("Password").fill("short")
    press(guest, "Create account")
    expect(guest.get_by_role("alert")).to_contain_text("at least 8")
    guest.get_by_label("Password").fill("password1")
    press(guest, "Create account")
    expect(guest.locator("#side")).to_contain_text("Gus")
    gus = next(user for user in people["boss"].get("/api/users")["users"] if user["username"] == "gus")
    # An admin's link for a new password
    reset = people["boss"]("POST", f"/api/users/{gus['id']}/reset")["link"].rsplit("/", 1)[1]
    other = visit()
    other.goto(f"/reset/{reset}")
    expect(other.get_by_label("User name")).to_have_value("gus")
    other.get_by_label("Password").fill("password7")
    press(other, "Save and sign in")
    expect(other.locator("#side")).to_contain_text("Gus")
    other.goto(f"/reset/{reset}")
    expect(other.locator("#main")).to_contain_text("used already")
    people["boss"]("DELETE", f"/api/users/{gus['id']}")


def test_mail_in_the_interface(visit, people, stew):
    from test_accounts import Mailbox

    box = Mailbox()
    page = visit("boss")
    page.goto(f"/recipe/{stew}")
    pick_menu(page, "Email")
    press(page, "Set up email")
    page.get_by_label("Mail server").fill("127.0.0.1")
    page.get_by_label("Security").select_option("none")
    page.get_by_role("textbox", name="Port").fill(str(box.port))
    page.get_by_label("Mail comes from").fill("recipes@home.test")
    page.get_by_label("Address of this site").fill("https://food.test")
    page.get_by_label("Send a test to").fill("me@home.test")
    press(page, "Send a test")
    toast(page, "Look in the mailbox")
    box.next()
    press(page, "Save email settings")
    toast(page, "Saved")
    page.goto(f"/recipe/{stew}")
    pick_menu(page, "Email")
    page.get_by_placeholder("sam@example.com").fill("sam@home.test")
    page.get_by_label("Message").fill("Hi")
    press(page, "Send")
    toast(page, "Sent to 1 person")
    assert box.next()["To"] == "sam@home.test"
    pick_menu(page, "Email")  # the address is suggested next time
    page.get_by_placeholder("sam@example.com").press_sequentially("sa")
    page.locator("dialog .suggest li", has_text="sam@home.test").click()
    page.keyboard.press("Escape")
    number = people["boss"]("POST", "/api/lists", {"name": "Market"})[
        "id"
    ]  # a shopping list goes the same way
    people["boss"]("POST", f"/api/lists/{number}/items", {"text": "paper towels"})
    page.goto(f"/shopping/{number}")
    pick_menu(page, "Email")
    page.get_by_placeholder("sam@example.com").fill("sam@home.test")
    press(page, "Send")
    toast(page, "Sent to 1 person")
    mail = box.next()
    assert "Market" in mail["Subject"] and "towels" in mail.get_body(("plain",)).get_content().lower()
    people["boss"]("DELETE", f"/api/lists/{number}")
    guest = visit()
    guest.goto("/login")
    press(guest, "Forgot your password?")
    guest.get_by_label("User name or email").fill("nobody-here")
    press(guest, "Send the link")
    expect(guest.get_by_role("heading", name="Check your email")).to_be_visible()
    people["boss"]("PUT", "/api/settings", {"smtp_host": "", "site_url": ""})


def test_downloads(visit, stew, people):
    page = visit("ana")
    page.goto(f"/recipe/{stew}")
    pick_menu(page, "Download")
    page.locator(".choice", has_text="To change it in Word").click()
    with page.expect_download() as download:
        page.locator("dialog").get_by_role("button", name="Download").click()
    assert download.value.suggested_filename.endswith(".docx")
    page.goto("/settings")
    press(page, "Download as a book")
    page.get_by_label("Title on the cover").fill("Our book")
    with page.expect_download() as download:
        page.locator("dialog").get_by_role("button", name="Download").click()
    assert download.value.suggested_filename == "Our book.pdf"
    page.goto("/")
    page.locator(".card .tick").first.click()
    page.locator(".selection").get_by_role("button", name="More").click()
    page.locator(".selection").get_by_role("button", name="Download").click()
    expect(page.locator("dialog")).to_contain_text("Download as one file")


def test_standard_names(visit, people, add):
    odd = add("Odd", ["1 cup flumpet", "2 cups zorble", "1 cup splonk"])
    page = visit("boss")
    page.goto("/settings/names")
    dialog = page.locator("dialog")
    press(page, re.compile("^To check"), exact=False)
    page.locator("tr", has_text="flumpet").get_by_role("button", name="Choose food").click()
    page.get_by_label("It’s the same as…").fill("sour cr")
    page.locator(".suggest li", has_text=re.compile("^sour cream$")).click()
    toast(page, "now means sour cream")
    # Saving stays on the same tab, so the next one can be done
    expect(page.locator("tr", has_text="zorble")).to_be_visible()
    page.locator("tr", has_text="zorble").get_by_role("button", name="Choose food").click()
    press(page, "Add it as a new food")
    expect(dialog.get_by_label("Standard name")).to_have_value("zorble")
    dialog.get_by_label("Also written as").fill("zorble root")
    dialog.get_by_role("button", name="Save").click()
    toast(page, "All recipes were updated")
    recipe = people["ana"].get(f"/api/recipes/{odd}")
    assert [item["food"] for item in recipe["ingredients"]] == ["sour cream", "zorble", "splonk"]
    assert "zorble" in [tag["name"] for tag in recipe["tags"]]
    press(page, "Foods")
    page.get_by_label("Find a name or spelling").fill("zorble root")
    page.locator("tr", has_text="zorble").get_by_role("button", name="Change").click()
    dialog.get_by_role("button", name="Remove").click()
    toast(page, "Removed")
    expect(page.get_by_label("Find a name or spelling")).to_have_value(
        "zorble root"
    )  # still searching for it
    press(page, "Add a food")
    dialog.get_by_label("Standard name").fill("Chicken")
    dialog.get_by_role("button", name="Save").click()
    toast(page, "already in the list")
    dialog.get_by_role("button", name="Close").click()

    page.get_by_label("Find a name or spelling").fill("")
    press(page, "Tags")
    press(page, "Add a tag")
    dialog.get_by_label("Standard name").fill("Picnic things")
    dialog.get_by_label("Kind").select_option("occasion")
    dialog.get_by_role("button", name="Save").click()
    expect(dialog).to_have_count(0)  # nobody can type behind an open dialog, only this test
    expect(page.get_by_text("Search to find the others")).to_be_visible()
    page.get_by_label("Find a name or spelling").fill("picnic")
    row = page.locator("tr", has_text="picnic things")
    row.get_by_role("button", name="Change").click()
    dialog.get_by_label("Merge into").select_option("snack")
    dialog.get_by_role("button", name="Save").click()
    toast(page, "Merged")
    expect(row).to_have_count(0)
    assert people["ana"]("POST", "/api/tags/check", {"text": "Picnic things"})["tag"] == "snack"
    # A tag a member made is waiting to be checked, and there is a number to say so
    rid = add("New tag", tags=["wobbly"])
    page.goto("/settings/names")
    expect(page.locator(".tabs .count")).to_have_text(re.compile(r"\d"))
    page.locator("tr", has_text="wobbly").get_by_role("button", name="Change").click()
    dialog.get_by_role("button", name="Remove").click()
    toast(page, "Removed")
    assert "wobbly" not in str(people["ana"].get(f"/api/recipes/{rid}")["tags"])


# --- small things --------------------------------------------------------------------------------


def test_dialogs_and_suggestions(visit, add, people):
    rid = add("Soup", ["1 cup stock", "1/2 cup (120 ml) cream"], tags=["soup"], servings=None)
    page = visit("ana")
    page.goto(f"/recipe/{rid}")
    # Without servings, the recipe is scaled in batches, down to a half and a quarter
    press(page, "Fewer batches")
    expect(page.locator(".ingredients")).to_contain_text("(60 ml)")
    press(page, "Fewer batches")
    expect(page.get_by_label("Batches", exact=True)).to_have_value("0.25")
    press(page, "More batches")
    press(page, "More batches")
    press(page, "More batches")
    expect(page.locator(".ingredients")).to_contain_text("(240 ml)")
    press(page, "Shop")
    dialog = page.locator("dialog")
    cream = dialog.locator("label", has_text="cream").locator("input")
    cream.uncheck()
    cream.check()
    # Selecting text and letting go outside a dialog doesn't close it. A press outside does.
    page.mouse.move(640, 400)
    page.mouse.down()
    page.mouse.move(5, 5)
    page.mouse.up()
    expect(dialog).to_be_visible()
    page.mouse.click(5, 5)
    expect(dialog).to_have_count(0)
    # A collection from the recipe's own menu. Its card shows a picture.
    press(page, "Add to a collection")
    page.get_by_label("New collection name").fill("Soups")
    dialog.get_by_role("button", name="Create").click()
    toast(page, "Added to Soups")
    expect(dialog.get_by_label("Soups")).to_be_checked()
    dialog.get_by_role("button", name="Done").click()
    image = people["ana"]("POST", "/api/images", files={"file": ("a", make.photo(5))})["ids"]
    body = {"title": "Soup", "ingredients": ["1 cup stock"], "steps": ["x"], "images": image}
    people["ana"]("PUT", f"/api/recipes/{rid}", body)
    page.goto("/collections")
    expect(page.locator(".mosaic img")).to_have_count(1)
    expect(page.locator(".collection")).to_contain_text("Only you")

    page.goto("/calendar?view=month&day=2031-05-15")
    page.get_by_label("Add a meal on Wed, May 14").click()
    box = dialog.get_by_label("What to eat")
    box.fill("sou")
    expect(dialog.locator(".suggest li")).to_have_text(["Soup", "soup + bread"])
    page.keyboard.press("Escape")  # only closes the suggestions
    expect(dialog.locator(".suggest li")).to_have_count(0)
    expect(dialog).to_be_visible()
    box.fill("Takeout")
    page.wait_for_timeout(300)
    page.keyboard.press("Enter")
    expect(dialog.locator(".picked .chip")).to_have_text("Takeout")
    dialog.get_by_label("Already made").check()
    press(page, "Add to calendar")
    meal = page.locator(".meal.made", has_text="Takeout")
    expect(meal).to_be_visible()
    meal.drag_to(page.locator(".day").filter(has=meal))  # back where it was: nothing happens
    toast_count = page.locator(".toast", has_text="Moved").count()
    assert toast_count == 0


def test_someone_elses_recipe(visit, add, people):
    rid = add("Not Ana's", who="boss")
    page = visit("ana")
    page.goto(f"/recipe/{rid}/edit")
    expect(page.get_by_text("Only the person who added this recipe")).to_be_visible()
    page.goto(f"/recipe/{rid}")
    page.get_by_role("button", name="More", exact=True).click()
    assert (
        "Edit" not in page.locator(".menu").inner_text()
        and "Delete" not in page.locator(".menu").inner_text()
    )


def test_open_in_a_new_tab(visit, stew):
    page = visit("ana")
    page.goto(f"/recipe/{stew}")
    with page.context.expect_page() as opened:
        page.get_by_role("link", name="Start cooking").click(modifiers=["ControlOrMeta"])
    expect(opened.value.locator(".cook")).to_be_visible()
    assert not page.url.endswith("/cook")
    # Closing a form with changes asks first
    page.goto("/new")
    page.get_by_label("Name", exact=True).fill("x")
    asked = []
    page.on("dialog", lambda box: (asked.append(box.type), box.accept()))
    page.goto("/")
    assert asked == ["beforeunload"]


def test_evening_in_new_york(visit, stew, people):
    """The server keeps universal time. At 9 in the evening in New York that is already the next day."""
    page = visit("ana", timezone_id="America/New_York", service_workers="block")
    page.route(f"**/api/recipes/{stew}", lambda route: route.fulfill(
        json={**people["ana"].get(f"/api/recipes/{stew}"), "created_at": "2026-03-11 01:30:00", "updated_at": "2026-03-11 01:30:00"}
    ))  # fmt: skip
    page.goto(f"/recipe/{stew}")
    expect(page.locator(".about")).to_contain_text("March 10, 2026")


# --- every screen --------------------------------------------------------------------------------

CHECK_PAGE = """() => {
  const problems = []
  const visible = e => e.checkVisibility({ visibilityProperty: true }) && e.getBoundingClientRect().width > 0
  const name = e => (e.getAttribute('aria-label') || e.title || e.innerText || e.placeholder || '').trim()
  for (const e of document.querySelectorAll('button, a[href]')) if (visible(e) && !name(e)) problems.push('no name: ' + e.outerHTML.slice(0, 90))
  for (const e of document.querySelectorAll('input:not([hidden]):not([type=file]), select, textarea'))
    if (visible(e) && !name(e) && !e.closest('label')?.innerText.trim()) problems.push('no label: ' + e.outerHTML.slice(0, 90))
  for (const e of document.images) if (!e.hasAttribute('alt')) problems.push('no alt: ' + e.src)
  if (document.querySelectorAll('#main h1').length !== 1 && !document.querySelector('.cook')) problems.push('h1')
  // How well text stands out, for what is on a plain ground
  const parse = c => c.match(/[\\d.]+/g).map(Number)
  const light = ([r, g, b]) => { const f = v => ((v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4); return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b) }
  const ground = e => { for (; e; e = e.parentElement) { const c = parse(getComputedStyle(e).backgroundColor); if (c.length < 4 || c[3] === 1) return c } return [255, 255, 255] }
  for (const e of document.querySelectorAll('body *')) {
    if (![...e.childNodes].some(n => n.nodeType === 3 && n.data.trim()) || !visible(e) || e.closest('.photo, :disabled, .sr-only, .outside, option, .done')) continue
    const style = getComputedStyle(e), a = light(parse(style.color)), b = light(ground(e))
    const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05), large = parseFloat(style.fontSize) >= 24
    if (ratio < (large ? 3 : 4.4)) problems.push(`contrast ${ratio.toFixed(1)}: ${e.innerText.slice(0, 30)} (${e.className})`)
  }
  return problems
}"""


@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
@pytest.mark.parametrize("width", [320, 390, 768, 1024, 1440, 1920])
def test_fits_every_screen(visit, people, stew, width, dark):
    """No sideways scrolling at any size, every control has a name, and text is easy to read."""
    ana = people["ana"]
    cid = ana("POST", "/api/collections", {"name": "A collection with quite a long name", "add": [stew]})[
        "id"
    ]
    items = [
        {"name": "extra virgin olive oil from the shop on the corner"},
        {"name": "rice", "amounts": [{"qty": 1.5, "unit": "cup"}]},
    ]
    lid = ana("POST", "/api/lists", {"name": "A list with a long name for the weekend", "items": items})["id"]
    ana(
        "POST",
        "/api/plan",
        {
            "entries": [
                {"day": str(TODAY), "recipe_id": stew},
                {"day": str(TODAY), "title": "Dinner at Mia and Tom's place downtown"},
            ]
        },
    )
    page = visit("boss", color_scheme="dark" if dark else "light")
    page.set_viewport_size({"width": width, "height": 800})
    found = []
    for path in (
        "/", "/?with=beef", f"/recipe/{stew}", f"/recipe/{stew}/edit", f"/recipe/{stew}/cook", "/new", "/import",
        "/calendar?view=month", "/calendar?view=week", "/shopping", f"/shopping/{lid}", "/duplicates", "/collections", "/pantry",
        "/settings", "/settings/site", "/settings/people", "/settings/names", "/settings/about", "/nonsense",
    ):  # fmt: skip
        page.goto(path)
        page.wait_for_selector("#main .page > *", state="attached")
        page.wait_for_timeout(120)
        if page.evaluate("document.documentElement.scrollWidth") > width:
            found.append(f"{path}: wider than the screen")
        found += [
            f"{path}: {problem}"
            for problem in page.evaluate(CHECK_PAGE)
            if not (path == "/nonsense" and problem == "h1")
        ]
        if path != "/nonsense" and page.locator("text=This page couldn’t open").count():
            found.append(f"{path}: didn't open")
    ana("DELETE", f"/api/collections/{cid}")
    assert not found, "\n".join(found)


def test_print(visit, stew):
    """On paper: the recipe, without buttons and menus."""
    page = visit("ana")
    page.goto(f"/recipe/{stew}")
    page.emulate_media(media="print")
    for hidden in ("#side", ".actions", ".star-row", ".stepper"):
        expect(page.locator(hidden).first).to_be_hidden()
    expect(page.locator(".steps")).to_be_visible()
    expect(page.locator(".about")).to_be_hidden()  # what is closed isn't printed either
    page.emulate_media(media="screen")
    unfold(page, "About this recipe")
    page.emulate_media(media="print")
    expect(page.locator(".about")).to_be_visible()


def test_about_page(visit):
    from app import VERSION

    page = visit("boss")
    page.goto("/settings")
    page.get_by_role("link", name="About").click()
    main = page.locator("main")
    expect(main).to_contain_text(f"Ladle {VERSION}")
    expect(main).to_contain_text("MB, without pictures")
    page.get_by_text("1.4.0,").click()
    expect(page.get_by_text("Imports read the notes of a recipe")).to_be_visible()
    member = visit("ana")
    member.goto("/settings/about")
    expect(member.locator("main")).to_contain_text(f"Ladle {VERSION}")
    expect(member.locator("main")).not_to_contain_text("MB, without pictures")
