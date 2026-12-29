"""The browser extension, loaded into a real Chrome. The server's side of it is tested in test_access.py."""

import io
import json
import re
import time
import zipfile

import pytest

from test_access import CHROME, ana, guarded, needs_chrome  # noqa: F401  (fixtures)

playwright = pytest.importorskip("playwright.sync_api")
pytestmark = needs_chrome


@pytest.fixture
def browser_with_extension(ana, tmp_path):  # noqa: F811
    """Chrome with Ana's extension in it. Gives (the browser, the page of the popup)."""
    answer = ana.raw("POST", "/api/companion", {"address": ana.base})
    zipfile.ZipFile(io.BytesIO(answer.content)).extractall(tmp_path)
    folder = tmp_path / "ladle-extension"
    manifest = json.loads((folder / "manifest.json").read_text())
    # Chrome asks the person for this in a window of its own, which a test can't press.
    manifest["host_permissions"] += manifest.pop("optional_host_permissions")
    (folder / "manifest.json").write_text(json.dumps(manifest))
    with playwright.sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            str(tmp_path / "profile"),
            executable_path=CHROME,
            headless=False,
            args=[
                "--headless=new",
                "--no-sandbox",
                "--no-proxy-server",
                f"--disable-extensions-except={folder}",
                f"--load-extension={folder}",
            ],
        )
        worker = (
            context.service_workers[0] if context.service_workers else context.wait_for_event("serviceworker")
        )
        popup = context.new_page()
        popup.goto(f"chrome-extension://{worker.url.split('/')[2]}/popup.html")
        yield context, popup
        context.close()


def test_working_through_the_list(ana, guarded, browser_with_extension):  # noqa: F811
    """Links that the server couldn't open are opened here one after another, and saved with their picture."""
    _, popup = browser_with_extension
    links = [guarded + "/soup", guarded + "/soup?again", guarded + "/script"]
    ana("POST", "/api/import/batch", {"urls": links})
    before = {item["url"]: item["state"] for item in ana.finished()["items"]}
    assert before[links[0]] == before[links[1]] == "failed"
    popup.reload()
    expect = playwright.expect
    expect(popup.locator("#count")).to_have_text("2 links need your browser")
    popup.get_by_role("button", name="Open them for me").click()
    end = time.time() + 60
    while time.time() < end and ana.get("/api/companion/waiting")["count"]:
        time.sleep(0.3)
    items = {item["url"]: item for item in ana.get("/api/import/batch")["items"]}
    assert items[links[0]]["state"] == "added" and items[links[1]]["state"] in ("similar", "duplicate")
    for _ in range(20):
        recipe = ana.get(f"/api/recipes/{items[links[0]]['recipe_id']}")
        if recipe["images"]:
            break
        time.sleep(0.2)
    assert recipe["title"] == "Hidden soup" and len(recipe["images"]) == 1
    expect(popup.locator("#list")).to_be_hidden(timeout=15000)


def test_saving_the_page_in_view(ana, guarded, browser_with_extension):  # noqa: F811
    context, popup = browser_with_extension
    page = context.new_page()
    page.goto(guarded + "/soup")
    page.wait_for_function("document.title === 'Soup'")
    # The popup belongs to the tab in front. Here it is a tab itself, so it is told which one is meant.
    tab = popup.evaluate("chrome.tabs.query({}).then((tabs) => tabs.find((tab) => tab.title === 'Soup').id)")
    save = lambda anyway=False: popup.evaluate(
        "([tab, anyway]) => chrome.runtime.sendMessage({ do: 'save', tab, anyway })", [tab, anyway]
    )
    assert save()["result"]["state"] == "added" and save()["result"]["state"] == "duplicate"
    assert ana.get("/api/recipes?mine=1")["recipes"][0]["title"] == "Hidden soup"
    popup.evaluate("tellResult({ state: 'similar', note: 'Other soup', title: 'Soup', recipe_id: 5 })")
    playwright.expect(popup.locator("#result")).to_have_text(
        "This looks like one you have: Other soup. Save it anyway"
    )


def test_when_the_key_was_taken_back(ana, browser_with_extension):  # noqa: F811
    _, popup = browser_with_extension
    ana("DELETE", f"/api/companion/{ana.get('/api/companion')['companions'][0]['id']}")
    popup.reload()
    playwright.expect(popup.locator("#result")).to_contain_text(
        re.compile("doesn’t know this extension any more")
    )
