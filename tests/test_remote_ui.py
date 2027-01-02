"""Opening a page of a difficult site inside Ladle, as a person sees it: js/remote.js with a real browser container.

The site asks for a person. The page is opened in Ladle, answered there with clicks and typing, and the recipe is read.
"""

import re

import playwright.sync_api as sync
import pytest
from playwright.sync_api import expect
from test_access import (
    guarded,
    run_browser,
)  # noqa: F401  (a fixture, and what starts the container's program)
from test_ui import CHROME, Client, press, run_server

pytestmark = pytest.mark.skipif(not CHROME, reason="Chrome isn't installed")


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    """Ladle with a browser beside it, and somebody who can sign in."""
    helper, address = run_browser(ALLOW_PRIVATE_URLS="1")
    with pytest.MonkeyPatch.context() as environment:
        environment.setenv("BROWSER_URL", address)
        program = run_server(9377, tmp_path_factory.mktemp("remote"))
    boss = Client("http://127.0.0.1:9377")
    boss("POST", "/api/setup", {"username": "boss", "name": "Boss", "password": "password1"})
    yield "http://127.0.0.1:9377"
    for one in (program, helper):
        one.terminate()
        one.wait(15)


@pytest.fixture
def page(site):
    """Ladle in a person's own browser, signed in."""
    with sync.sync_playwright() as playwright:
        chrome = playwright.chromium.launch(
            executable_path=CHROME, args=["--no-sandbox", "--no-proxy-server"]
        )
        page = chrome.new_context(base_url=site, viewport={"width": 1280, "height": 900}).new_page()
        page.set_default_timeout(20000)
        page.goto("/login")
        page.get_by_label("User name").fill("boss")
        page.get_by_label("Password").fill("password1")
        page.locator("form").get_by_role("button", name="Sign in").click()
        page.wait_for_url("**/")
        page.locator("#main h1").wait_for(state="attached")
        yield page
        chrome.close()


def answer(page):
    """Type the name in the box of the page that is shown, and press its button."""
    screen = page.locator("img.remote")
    expect(page.get_by_text("Answer what the site asks")).to_be_visible()
    size = screen.bounding_box()
    factor = size["width"] / float(screen.get_attribute("width"))
    screen.click(position={"x": 50 * factor, "y": 20 * factor})
    page.keyboard.type("An")
    page.get_by_label("Type in the page").fill("a")
    press(page, "Type")
    expect(page.get_by_label("Type in the page")).to_have_value("")
    screen.click(position={"x": 50 * factor, "y": 130 * factor})


def test_one_link_answered_in_ladle(page, guarded):  # noqa: F811
    page.goto("/import")
    page.get_by_label("Recipe link").fill(guarded + "/person")
    press(page, "Get recipe")
    press(page, "Open the page in Ladle")
    answer(page)
    expect(page.locator("[name=title]")).to_have_value("Hidden soup")
    expect(page.locator("dialog")).to_have_count(0)
    # The server is known there now, so the next one needs nobody
    page.goto("/import")
    page.get_by_label("Recipe link").fill(guarded + "/person?again")
    press(page, "Get recipe")
    expect(page.locator("[name=title]")).to_have_value("Hidden soup")


def test_closing_it_changes_nothing(page, guarded):  # noqa: F811
    page.goto("/import")
    page.get_by_label("Recipe link").fill(guarded + "/captcha")
    press(page, "Get recipe")
    press(page, "Open the page in Ladle")
    expect(page.locator("img.remote")).to_have_attribute("src", re.compile("^data:image/jpeg"))
    page.locator("dialog").get_by_role("button", name="Close").click()
    expect(page.get_by_role("button", name="Open the page in Ladle")).to_be_visible()


def test_a_list_of_links_without_the_extension(page, guarded):  # noqa: F811
    """One answer for a site is enough for all of its links, and a site can be skipped."""
    page.goto("/settings")
    press(page, "Delete these cookies")  # it knew us from before
    expect(page.get_by_text("Deleted. Those sites may ask you again")).to_be_visible()
    other = guarded.replace("127.0.0.1", "localhost") + "/captcha"
    links = [guarded + "/person?1", guarded + "/person?2", other]
    page.goto("/import")
    page.get_by_label("Recipe link").fill("\n".join(links))
    press(page, "Add 3 recipes")
    batch = page.locator(".batch")
    expect(batch).to_contain_text("Need you to open them (3)", timeout=60000)
    press(page, "Open them in Ladle")
    expect(page.get_by_role("heading", name="1 of 2: 127.0.0.1")).to_be_visible()
    answer(page)
    expect(page.get_by_role("heading", name="2 of 2: localhost")).to_be_visible()
    press(page, "Skip this site")
    expect(page.locator("dialog")).to_have_count(0)
    expect(batch).to_contain_text("Need you to open them (1)", timeout=60000)
    expect(batch).to_contain_text("Added (1)")  # and the other link of that site was the same recipe
    expect(batch).to_contain_text("Already here (1)")
