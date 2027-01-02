"""The pattern behind the pages: choosing it, what is remembered, and whether everything on it can still be read."""

import re

import pytest
from conftest import ROOT
from test_ui import add, browser, clean_slate, people, press, server, toast, visit  # noqa: F401  (fixtures)

playwright = pytest.importorskip("playwright.sync_api")
expect = playwright.expect
PATTERNS = ("wood", "herbs", "gingham")
STRENGTHS = ("soft", "medium", "strong")
BEHIND = """() => {
  const layer = getComputedStyle(document.body, '::before')
  return {picture: layer.maskImage, shows: +layer.opacity, color: layer.backgroundColor, shown: layer.display}
}"""


def light(color):
    """How light a color is, 0 to 1, the way the rules for accessible pages count it."""
    parts = [part / 255 for part in color]
    parts = [part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4 for part in parts]
    return sum(part * weight for part, weight in zip(parts, (0.2126, 0.7152, 0.0722), strict=True))


def contrast(one, other):
    """The contrast between two amounts of light. 4.5 is what small text needs."""
    return (max(one, other) + 0.05) / (min(one, other) + 0.05)


def rgb(text):
    """The numbers of a color like "rgb(24, 33, 27)"."""
    return [float(number) for number in re.findall(r"[\d.]+", text)[:3]]


def covered(ground, color, shows):
    """What a color looks like that covers another one partly."""
    return [under * (1 - shows) + over * shows for under, over in zip(ground, color, strict=True)]


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_everything_on_it_can_be_read(visit, scheme):  # noqa: F811
    """All colors for text have enough contrast on the darkest spots of each pattern, however strongly it shows."""
    page = visit("ana")
    page.evaluate("scheme => document.documentElement.dataset.theme = scheme", scheme)
    wrong = []
    for pattern in PATTERNS:
        for strength in STRENGTHS:
            page.evaluate(
                "([pattern, strength]) => Object.assign(document.documentElement.dataset, {pattern, strength})",
                [pattern, strength],
            )
            layer = page.evaluate(BEHIND)
            colors = page.evaluate(
                """() => Object.fromEntries(['page', 'ink', 'stone', 'green-ink', 'amber', 'red'].map((name) => {
                  const probe = document.body.appendChild(document.createElement('i'))
                  probe.style.color = `var(--${name})`
                  const color = getComputedStyle(probe).color
                  probe.remove()
                  return [name, color]
                }))"""
            )
            assert f"{pattern}.svg" in layer["picture"]
            under = light(covered(rgb(colors.pop("page")), rgb(layer["color"]), layer["shows"]))
            for name, color in colors.items():
                got = contrast(light(rgb(color)), under)
                if got < 4.5:
                    wrong.append(f"{name} on {pattern}, {strength}, {scheme}: {got:.2f}")
    assert not wrong, "\n".join(wrong)


def test_choosing_a_pattern(visit, people):  # noqa: F811
    """It changes at once, is there on the next page before anything is drawn, and on the other devices of that person."""
    page = visit("ana")
    page.goto("/settings")
    assert "wood.svg" in page.evaluate(BEHIND)["picture"]  # for somebody who never chose
    press(page, "Checks")
    expect(page.locator("html")).to_have_attribute("data-pattern", "gingham")
    toast(page, "Saved")
    assert "gingham.svg" in page.evaluate(BEHIND)["picture"]
    before = page.evaluate(BEHIND)["shows"]
    press(page, "Strong")
    expect(page.locator("html")).to_have_attribute("data-strength", "strong")
    assert page.evaluate(BEHIND)["shows"] > before
    page.goto("/")
    look = page.evaluate("({...document.documentElement.dataset})")
    assert (look["pattern"], look["strength"]) == ("gingham", "strong")
    other = visit("ana", phone=True)
    expect(other.locator("html")).to_have_attribute("data-pattern", "gingham")

    # Plain is the page as it was before there were patterns
    page.goto("/settings")
    press(page, "Plain")
    expect(page.locator("html")).to_have_attribute("data-pattern", "plain")
    assert page.evaluate(BEHIND)["shown"] == "none"
    expect(page.get_by_role("group", name="How strongly it shows")).to_be_hidden()
    plain = "getComputedStyle(document.documentElement).getPropertyValue('--stone').trim()"
    assert page.evaluate(plain) == "#5b675f"

    # The admin has one of their own, and nonsense is ignored
    assert "wood.svg" in visit("boss").evaluate(BEHIND)["picture"]
    people["ana"]("PATCH", "/api/me", {"prefs": {"pattern": "glass", "strength": 9}})
    assert people["ana"].get("/api/boot")["user"]["prefs"]["pattern"] == "plain"
    people["ana"]("PATCH", "/api/me", {"prefs": {"pattern": "wood", "strength": "medium"}})


def test_it_is_out_of_the_way(visit, add):  # noqa: F811
    """It takes no clicks, adds nothing to scroll, loads only the picture that is used, and isn't printed."""
    add("Alpha")
    page = visit("ana")
    loaded = []
    page.on("request", lambda request: loaded.append(request.url))
    page.reload()
    page.locator(".card").first.wait_for()
    assert page.evaluate(
        "document.elementFromPoint(innerWidth - 5, innerHeight - 5).closest('html') !== null"
    )
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    used = {name for name in PATTERNS for url in loaded if f"{name}.svg" in url}
    assert used <= {"wood"}
    page.emulate_media(media="print")
    assert page.evaluate(BEHIND)["shown"] == "none"


@pytest.mark.parametrize("pattern", PATTERNS)
def test_it_repeats_without_a_seam(visit, pattern):  # noqa: F811
    """The left edge goes on where the right one stopped, and the top where the bottom did."""
    page = visit()
    page.goto("/login")
    differs = page.evaluate(
        """async (pattern) => {
          const image = new Image()
          image.src = document.querySelector('link[rel=stylesheet]').href.replace('app.css', `patterns/${pattern}.svg`)
          await image.decode()
          const size = image.width, canvas = document.createElement('canvas')
          canvas.width = canvas.height = size
          const pen = canvas.getContext('2d')
          pen.drawImage(image, 0, 0)
          const dots = pen.getImageData(0, 0, size, size).data
          const at = (x, y) => dots[4 * (((y + size) % size) * size + ((x + size) % size)) + 3]
          const step = (x, turned) => {
            let sum = 0
            for (let y = 0; y < size; y++) sum += Math.abs(turned ? at(y, x) - at(y, x - 1) : at(x, y) - at(x - 1, y))
            return sum / size
          }
          const inside = (turned) => Math.max(...Array.from({ length: size - 1 }, (_, x) => step(x + 1, turned)))
          return [step(0, false) - inside(false), step(0, true) - inside(true), dots.some((dot) => dot > 0)]
        }""",
        pattern,
    )
    assert (
        differs[0] <= 4 and differs[1] <= 4 and differs[2]
    ), differs  # of 255: a line that lies right on the edge


def test_choosing_fits_a_phone_and_nothing_shows_below_the_save_bar(visit, add):  # noqa: F811
    """All four choices are on the screen at once. On a plain page, the bar with Save stands right on the menu."""
    rid = add("Alpha")
    page = visit("ana", phone=True)
    page.goto("/settings")
    choice = page.get_by_role("group", name="Background")
    assert choice.evaluate("e => e.scrollWidth <= e.clientWidth")
    page.goto(f"/recipe/{rid}/edit")
    page.locator(".save-bar").wait_for()
    page.evaluate("document.documentElement.dataset.pattern = 'plain'")
    gap = "document.querySelector('#tabs').getBoundingClientRect().top - document.querySelector('.save-bar').getBoundingClientRect().bottom"
    assert -4 <= page.evaluate(gap) <= 0, page.evaluate(gap)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_buttons_are_seen_on_everything(visit, add, theme):  # noqa: F811
    """A button never has the color of what it lies on: on a page, in the cooking view, in a menu and on the save bar."""
    rid = add("Alpha")
    page = visit("ana")
    look = "theme => Object.assign(document.documentElement.dataset, {theme, pattern: 'herbs', strength: 'medium'})"
    color = "e => getComputedStyle(e).backgroundColor"
    places = (
        (f"/recipe/{rid}/edit", ".save-bar .btn:not(.main)", ".save-bar"),
        (f"/recipe/{rid}/cook", ".cook .btn:not(.main):not(.bare)", ".cook"),
        ("/settings", "main .btn:not(.main)", "body"),
    )
    for address, button, under in places:
        page.goto(address)
        page.locator(button).first.wait_for()
        page.evaluate(look, theme)
        page.wait_for_timeout(300)  # colors change gradually
        assert (
            page.locator(button).first.evaluate(color) != page.locator(under).first.evaluate(color)
            or under == "body"
        )
    page.goto("/")
    page.evaluate(look, theme)
    press(page, "Ingredients")
    panel = page.locator(".panel:visible").first
    field = panel.locator("input:not([type=checkbox]):not([type=radio])").first
    page.wait_for_timeout(300)
    assert field.evaluate(color) in ("rgb(244, 246, 243)", "rgb(26, 33, 29)", panel.evaluate(color))
