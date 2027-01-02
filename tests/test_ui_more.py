"""The newer parts of the interface, in a real browser: collections, typing help, nutrition, pantry, tools."""

import re
import shutil
import zipfile

import pytest

import papers
import test_apps
from test_foods import SALMON, VAGUE
from test_tools import GOOD, model  # noqa: F401  (a fixture)
from test_ui import (
    TODAY,
    add,
    browser,
    clean_slate,
    people,
    pick_menu,
    press,
    server,
    toast,
    unfold,
    visit,
)  # noqa: F401  (fixtures)

playwright = pytest.importorskip("playwright.sync_api")
expect = playwright.expect


# --- collections ---------------------------------------------------------------------------------


def test_recipes_stay_in_a_collection(visit, add):  # noqa: F811
    """Every way there is to put a recipe in a collection, each checked after loading the page again."""
    for title in ("Alpha", "Beta", "Gamma", "Delta"):
        add(title)
    page = visit("ana")
    dialog = page.locator("dialog")
    inside = lambda *titles: expect(page.locator(".card h3")).to_have_text(list(titles))

    # A new collection takes along what is selected, and Enter saves it
    for title in ("Alpha", "Beta"):
        page.locator(".card", has_text=title).hover()
        page.get_by_label(f"Select {title}").check()
    page.get_by_role("link", name="Collections").first.click()
    press(page, "New collection")
    expect(dialog).to_contain_text("The 2 recipes you selected will be in it")
    page.get_by_label("Name").fill("Mine")
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", name="Mine")).to_be_visible()
    page.reload()
    inside("Alpha", "Beta")
    address = page.url

    # From inside the collection
    press(page, "Add recipes")
    expect(dialog.locator(".line")).to_have_text(["Delta", "Gamma"])  # not the ones that are in it
    dialog.get_by_label("Search recipes").fill("gam")
    expect(dialog.locator(".line")).to_have_text(["Gamma"])
    dialog.get_by_label("Gamma").check()
    press(page, "Add (1)")
    toast(page, "1 recipe added")
    page.reload()
    inside("Alpha", "Beta", "Gamma")

    # From a recipe. The dialog shows where it is, and takes it out again.
    page.goto("/")
    page.get_by_role("link", name="Delta").click()
    press(page, "Add to a collection")
    expect(dialog.get_by_label("Mine")).not_to_be_checked()
    dialog.get_by_label("Mine").check()
    toast(page, "Added to Mine")
    expect(dialog).to_contain_text("4 recipes")
    press(page, "Done")
    page.reload()
    press(page, "Add to a collection")
    expect(dialog.get_by_label("Mine")).to_be_checked()
    press(page, "Done")
    page.goto(address)
    inside("Alpha", "Beta", "Delta", "Gamma")
    page.goto("/")
    page.get_by_role("link", name="Alpha").click()
    press(page, "Add to a collection")
    dialog.get_by_label("Mine").uncheck()
    toast(page, "Removed from Mine")
    press(page, "Done")
    page.goto(address)
    inside("Beta", "Delta", "Gamma")


def test_an_empty_collection_and_a_phone(visit, add):  # noqa: F811
    add("Alpha")
    page = visit("ana", phone=True)
    page.goto("/collections")
    press(page, "New collection")
    page.get_by_label("Name").fill("Empty")
    press(page, "Create collection")
    expect(page.get_by_text("No recipes here yet")).to_be_visible()
    press(page, "Add recipes")
    page.locator("dialog").get_by_label("Alpha").check()
    press(page, "Add (1)")
    expect(page.locator(".card h3")).to_have_text(["Alpha"])


def test_a_failed_save_is_shown(visit, add):  # noqa: F811
    """A tick that wasn't saved must not stay on."""
    add("Alpha")
    page = visit("ana")
    page.get_by_role("link", name="Alpha").click()
    press(page, "Add to a collection")
    page.get_by_label("New collection name").fill("One")
    press(page, "Create")
    page.locator("dialog").get_by_label("One").uncheck()
    toast(page, "Removed from One")
    page.context.route("**/api/collections/*", lambda route: route.abort())
    page.locator("dialog").get_by_label("One").click()
    expect(page.locator("#toasts")).to_contain_text("connection")
    expect(page.locator("dialog").get_by_label("One")).not_to_be_checked()


# --- help while typing ---------------------------------------------------------------------------


def test_the_search_box_suggests(visit, add):  # noqa: F811
    add("Baked cod", ["1 lb cod", "1 tsp baking powder"], ["Bake at 400°F for 10 minutes."])
    add("Cod cakes", ["1 lb cod"], ["Fry them."])
    page = visit("ana")
    search = page.get_by_label("Search recipes")
    options = page.locator(".search li")
    search.press_sequentially("bak")
    expect(options.first).to_contain_text("Baked cod")
    expect(options.filter(has_text="Tag").first).to_contain_text("baked")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowUp")
    page.keyboard.press("Enter")
    expect(page.locator(".steps")).to_be_visible()
    page.go_back()
    expect(page.locator(".card")).not_to_have_count(0)
    search.fill("")
    search.press_sequentially("cod")
    options.filter(has_text="Ingredient").first.click()
    expect(page.locator(".chips")).to_contain_text("With cod")
    expect(search).to_have_value("")
    expect(page.locator(".card")).to_have_count(2)
    search.press_sequentially("cak")
    expect(options.first).to_be_visible()
    page.keyboard.press("Escape")
    expect(options.first).to_be_hidden()
    page.keyboard.press("Enter")  # searches as always
    expect(page.locator(".card")).to_have_count(1)


def test_typing_ingredients_and_steps(visit, add, people):  # noqa: F811
    add("Garlic bread", author="Lee Park", source_name="Bread Weekly")
    page = visit("ana")
    page.goto("/new")
    box = page.locator("[name=ingredients]")
    options = page.locator(".suggest li:visible")
    box.press_sequentially("2 lb chicken th")
    expect(options).to_have_text(["chicken thighs"])
    page.keyboard.press("Tab")
    expect(box).to_have_value("2 lb chicken thighs")
    page.keyboard.press("Enter")  # nothing chosen, so this is a new line
    page.keyboard.type("1 bunch cilan")
    expect(options.first).to_have_text("cilantro")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    page.keyboard.type(", chopped\n3 cu")
    expect(options.first).to_have_text("cups")
    options.first.click()
    page.keyboard.type(" rice\nxyzzy")
    expect(box).to_have_value("2 lb chicken thighs\n1 bunch cilantro, chopped\n3 cups rice\nxyzzy")
    expect(page.locator(".recognized summary")).to_contain_text("4 ingredients recognized")
    steps = page.locator("[name=steps]")
    steps.press_sequentially("Brown the chi")
    expect(options).to_have_text(["chicken thighs"])
    page.keyboard.press("Tab")
    page.keyboard.type(" in a skillet.")
    expect(steps).to_have_value("Brown the chicken thighs in a skillet.")
    expect(page.locator(".editor")).to_contain_text("pan-fried")  # the cooking style shows up by itself
    page.get_by_label("Name", exact=True).press_sequentially("garl")
    expect(options).to_have_text(["Garlic bread"])
    page.keyboard.press("Escape")
    page.get_by_label("Author").press_sequentially("lee")
    expect(options).to_have_text(["Lee Park"])
    page.keyboard.press("Tab")
    page.get_by_label("Site or book").press_sequentially("bre")
    options.first.click()
    expect(page.get_by_label("Site or book")).to_have_value("Bread Weekly")
    page.get_by_label("Name", exact=True).fill("Chicken and rice")
    press(page, "Save recipe")
    page.wait_for_url(re.compile(r"/recipe/\d+$"))
    unfold(page, "Tags")
    tags = page.locator(".chips").all_inner_texts()
    assert "xyzzy" in " ".join(tags) and "pan-fried" in " ".join(tags)


# --- the recipe page -----------------------------------------------------------------------------


@pytest.fixture
def salmon(add):  # noqa: F811
    """The recipe with "the sauce ingredients"."""
    steps = [VAGUE, "Toss the cabbage and red onion.", "Serve over rice."]
    return add("Taco salmon", SALMON, steps, servings=4, notes="Thin the sauce with lime juice.")


def test_steps_show_only_what_is_certain(visit, salmon):  # noqa: F811
    """The recipe says "mix the sauce ingredients", but not which. So the page doesn't claim or ask anything."""
    page = visit("ana")
    page.goto(f"/recipe/{salmon}")
    step = page.locator(".steps li").first
    expect(step).to_contain_text("From the notes: Thin the sauce with lime juice.")
    for words in ("Probably", "Is this right", "doesn’t say", "Choose them", "weren’t on the page"):
        expect(page.locator("#main")).not_to_contain_text(words)
    expect(page.locator(".steps > li").nth(1).locator(".uses li")).to_have_text(
        ["2 cups red cabbage", "¼ cup red onion"]
    )
    press(page, "More servings")
    expect(page.locator(".ingredients")).to_contain_text("(2½ cups for 5)")


def test_the_nutrition_label(visit, salmon, add):  # noqa: F811
    page = visit("ana")
    page.goto(f"/recipe/{salmon}")
    unfold(page, "Nutrition")
    label = page.locator(".facts-label")
    expect(label).to_contain_text("4 servings per recipe")
    expect(label.locator("tr", has_text="Protein")).to_contain_text("38 g")  # large oranges, in chunks
    expect(page.locator("#main")).to_contain_text("Estimate from the ingredients")
    pick_menu(page, "Edit")
    page.get_by_text("Nutrition for one serving").click()
    page.get_by_label("Calories").fill("512")
    page.get_by_label("Protein (g)").fill("40,5")
    page.get_by_label("Sodium (mg)").fill("1000")
    press(page, "Save changes")
    expect(label.locator(".calories")).to_have_text("Calories510")  # rounded like on a package
    expect(label.locator("tr", has_text="Sodium")).to_contain_text("43%")
    # Back to the ingredients, and a look at what each of them adds
    pick_menu(page, "Edit nutrition")
    dialog = page.locator("dialog")
    dialog.get_by_role("button", name="From the ingredients").click()
    expect(dialog).to_contain_text("What each ingredient adds")
    expect(dialog.locator(".line", has_text="salmon")).to_contain_text("680 g")
    dialog.get_by_role("button", name="Save").click()
    expect(label.locator(".calories")).not_to_have_text("Calories510")
    other = add("No servings", ["1 lb beef"])
    page.goto(f"/recipe/{other}")
    pick_menu(page, "Edit nutrition")
    expect(page.locator("dialog")).to_contain_text("Say how many servings this makes")
    page.locator("dialog").get_by_role("button", name="My own numbers").click()
    page.locator("dialog").get_by_label("Calories").fill("300")
    page.locator("dialog").get_by_role("button", name="Save").click()
    expect(label.locator(".calories")).to_have_text("Calories300")


def test_changing_a_food_for_every_recipe(visit, salmon):  # noqa: F811
    page = visit("boss")
    page.goto(f"/recipe/{salmon}")
    pick_menu(page, "Edit nutrition")
    press(page, "Change salmon")
    food = page.locator("dialog").last
    food.get_by_label("Calories").fill("300")
    food.get_by_role("button", name="Save").click()
    toast(page, "All recipes with it were updated")
    expect(page.locator("dialog").first.locator(".line", has_text="salmon")).to_contain_text("Your values")
    press(page, "Change salmon")
    press(page, "Use the built-in values")
    expect(page.locator("dialog").first.locator(".line", has_text="salmon")).not_to_contain_text(
        "Your values"
    )


def test_choosing_from_a_page_with_links(visit, web):  # noqa: F811
    page = visit("ana")
    page.goto("/import")
    page.get_by_label("Recipe link").fill(web + "/round-up")
    page.keyboard.press("Enter")
    expect(page.get_by_text("Which ones do you want?")).to_be_visible()
    page.locator("label.line", has_text="Pear pie").locator("input").uncheck()
    expect(page.get_by_role("button", name="Add 1 recipe")).to_be_visible()


def test_filters_for_nutrition(visit, add):  # noqa: F811
    add("Lean", nutrition={"proteinContent": "50 g", "calories": "270", "fiberContent": "0 g"})
    add("Beans", nutrition={"proteinContent": "12 g", "calories": "200", "fiberContent": "11 g"})
    page = visit("ana")
    page.locator(".filter-bar").get_by_role("button", name="Nutrition").click()
    protein = page.locator(".limit", has_text="Protein, at least")
    protein.get_by_role("button", name="25").click()
    expect(page.locator(".card h3")).to_have_text(["Lean"])
    expect(page.locator(".card")).to_contain_text("50g protein")
    protein.get_by_role("button", name="25").click()  # again takes it off
    expect(page.locator(".card")).to_have_count(2)
    page.get_by_label("Fiber, at least (g)").fill("10,5")
    page.keyboard.press("Tab")
    expect(page.locator(".card h3")).to_have_text(["Beans"])
    assert "min_fiber=10.5" in page.url
    page.reload()
    expect(page.locator(".chips")).to_contain_text("Fiber at least 10.5 g")
    press(page, "Clear all")
    page.get_by_label("Sort by").select_option("protein")
    expect(page.locator(".card h3").first).to_have_text("Lean")


def test_versions(visit, add):  # noqa: F811
    rid = add("First", ["1 egg"])
    page = visit("ana")
    page.goto(f"/recipe/{rid}/edit")
    page.get_by_label("Name", exact=True).fill("Second")
    press(page, "Save changes")
    expect(page.get_by_role("heading", level=1)).to_have_text("Second")
    pick_menu(page, "Earlier versions")
    page.locator(".version summary").click()
    press(page, "Restore this version")
    page.locator("dialog").last.get_by_role("button", name="Restore").click()
    expect(page.get_by_role("heading", level=1)).to_have_text("First")


# --- importing -----------------------------------------------------------------------------------


def test_files_of_other_apps(visit, people):  # noqa: F811
    cid = people["ana"]("POST", "/api/collections", {"name": "Moved here"})["id"]
    page = visit("ana")
    page.goto("/import?source=file")
    files = [
        {"name": name, "mimeType": "application/octet-stream", "buffer": content}
        for name, content in test_apps.EXPORTS.items()
    ]
    page.locator("input[type=file]").set_input_files(files)
    expect(page.locator(".drop-zone")).to_contain_text("9 files")
    page.get_by_label("Put them in").select_option("Moved here")
    press(page, "Add to my recipes")
    expect(page.locator(".batch")).to_contain_text("Finished: 10 of 10 added", timeout=30000)
    page.locator("summary", has_text="Added (").click()
    page.locator(".batch").get_by_role("link", name="Chili").click()
    expect(page.locator(".about")).to_contain_text("Paprika")
    page.goto(f"/collections/{cid}")
    expect(page.locator(".card")).to_have_count(10)


def test_a_photo_and_a_page_are_checked_first(visit):  # noqa: F811
    page = visit("ana")
    page.goto("/import?source=file")
    photo = {
        "name": "c.png",
        "mimeType": "image/png",
        "buffer": test_apps.card("Flat Bread", "2 cups flour", "1 cup yogurt"),
    }
    page.locator("input[type=file]").set_input_files(photo)
    press(page, "Read photo")
    expect(page.locator("[name=title]")).to_have_value("Flat Bread", timeout=30000)
    press(page, "Start again")
    page.locator("input[type=file]").set_input_files(photo)
    page.get_by_label("Let me check it before it is saved").uncheck()
    press(page, "Add to my recipes")
    expect(page.locator(".batch")).to_contain_text("Added, please check (1)", timeout=30000)
    expect(page.locator(".batch")).to_contain_text("Compare the amounts")


def test_one_link_without_checking(visit, web):  # noqa: F811
    page = visit("ana")
    page.goto("/import")
    page.get_by_label("Recipe link").fill(web + "/jsonld")
    page.get_by_label("Let me check it before it is saved").uncheck()
    page.get_by_label("Who can see them").select_option("private")
    press(page, "Add recipe")
    expect(page.locator(".batch")).to_contain_text("Finished: 1 of 1 added", timeout=20000)
    page.goto("/")
    expect(page.locator(".card .badge")).to_have_text("Only you")


def test_the_extension_can_be_downloaded(visit, web, tmp_path):  # noqa: F811
    page = visit("ana")
    page.goto("/import")
    page.get_by_label("Recipe link").fill(web + "/blocked")
    press(page, "Get recipe")
    with page.expect_download() as download:
        press(page, "Download the extension")
    download.value.save_as(tmp_path / "x.zip")
    assert "ladle-extension/manifest.json" in zipfile.ZipFile(tmp_path / "x.zip").namelist()
    page.goto("/settings")
    expect(page.get_by_text("Not used yet")).to_be_visible()
    press(page, "Switch off")
    expect(page.get_by_text("Not used yet")).to_have_count(0)


# --- pantry and calendar -------------------------------------------------------------------------


def test_the_pantry(visit, add, people):  # noqa: F811
    rid = add("Bowls", ["2 cans black beans", "1 cup rice", "1 tsp salt"], servings=4)
    page = visit("ana")
    page.goto("/pantry")
    box = page.get_by_label("Add to pantry")
    box.press_sequentially("salt, 3 cans black b")
    expect(page.locator(".suggest li:visible").first).to_have_text("black beans")
    expect(page.locator(".suggest li:visible", has_text="black bean sauce")).to_be_visible()
    page.keyboard.press("Tab")
    page.keyboard.type(", 2 lb rice")
    press(page, "Add")
    toast(page, "Added salt, black beans, rice")
    row = lambda name: page.locator(".pantry-item", has_text=name)
    expect(row("Salt")).to_contain_text("Always in stock")
    expect(row("Black beans")).to_contain_text("3 cans")
    press(page, "One more black beans")
    expect(row("Black beans")).to_contain_text("4 cans")
    press(page, "One less black beans")
    press(page, "Change black beans")
    dialog = page.locator("dialog")
    dialog.get_by_label("Size of a package").fill("15")
    dialog.get_by_label("Size of a serving").fill("0,5")
    dialog.get_by_label("Unit of the serving").select_option("cup")
    dialog.get_by_label("Use by").fill(str(TODAY))
    press(page, "Save")
    expect(row("Black beans")).to_contain_text("About 10 servings. 15 oz in each. Use it today")
    press(page, "Change rice")
    dialog.get_by_label("How much").fill("lots")
    press(page, "Save")
    toast(page, "isn’t a number")
    dialog.get_by_text("Always in stock").click()
    press(page, "Save")
    expect(row("Rice")).to_contain_text("Always in stock")

    # Making it takes the beans off, and that can be undone
    page.goto(f"/recipe/{rid}")
    pick_menu(page, "I made this")
    expect(dialog.get_by_label("Take what it used from the pantry")).to_be_checked()
    press(page, "Save to calendar")
    toast(page, "Took 1 thing from the pantry")
    page.goto("/pantry")
    expect(row("Black beans")).to_contain_text("1 can")
    page.goto(f"/recipe/{rid}")
    pick_menu(page, "I made this")
    press(page, "Save to calendar")
    toast(page, "Now out of black beans")
    press(page, "Undo")
    toast(page, "The pantry is as it was")
    # The shopping list asks for the can that is missing
    press(page, "Shop")
    expect(dialog.locator("label", has_text="black beans")).to_contain_text("On top of the 1 can you have")
    expect(dialog.locator("label", has_text="black beans").locator(".amount")).to_have_text("1 can")
    press(page, "Add to shopping list")
    press(page, "Open list")
    page.locator(".item", has_text="Black beans").locator("input").check()
    pick_menu(page, "Put checked items in the pantry")
    toast(page, "1 thing put in the pantry")
    press(page, "Open pantry")
    expect(row("Black beans")).to_contain_text("2 cans")


def test_ideas_for_the_calendar(visit, add, people):  # noqa: F811
    add("Chicken fried rice", ["1 lb chicken", "2 cups rice"])
    add("Toast", ["2 slices bread"])
    page = visit("ana")
    page.goto(f"/calendar?view=week&day={TODAY}")
    page.locator(".week-day.today").get_by_role("button", name=re.compile("Add a meal")).click()
    dialog = page.locator("dialog")
    press(page, "steak + potatoes")
    expect(dialog.locator(".picked")).to_have_text("steak + potatoes")
    press(page, "potatoes")  # take a piece out
    press(page, "steak")
    dialog.locator(".idea-row", has_text="Main").get_by_role("button", name="chicken", exact=True).click()
    dialog.locator(".idea-row", has_text="Side").get_by_role("button", name="rice", exact=True).click()
    expect(dialog.locator(".picked")).to_have_text("chicken + rice")
    press(page, "Add to calendar")
    meal = page.get_by_role("button", name="chicken + rice")
    meal.click()
    expect(dialog.get_by_label("What", exact=True)).to_have_value("chicken + rice")
    dialog.get_by_role("link", name="Recipes with chicken and rice").click()
    expect(page.locator(".card h3")).to_have_text(["Chicken fried rice"])
    page.goto(f"/calendar?view=week&day={TODAY}")
    press(page, "Shop for the week")
    expect(dialog).to_contain_text("Idea")
    expect(dialog.locator("label", has_text="chicken")).to_be_visible()
    press(page, "Close")
    page.locator(".week-day.today").get_by_role("button", name=re.compile("Add a meal")).click()
    expect(dialog).to_contain_text("You had before")


# --- tools ---------------------------------------------------------------------------------------


def test_the_tools_page(visit, add, people, model):  # noqa: F811
    add(
        "Taco salmon",
        ["1 lb salmon", "2 tbsp olive oil", "1 tsp salt", "1/2 cup mayonnaise", "1 lime"],
        ["Mix the sauce ingredients in a small dish for 5 minutes. See notes."],
        notes="Thin with water.",
    )
    add("Fish", ["1 lb cod"], ["Fry for 5 minutes."])
    page = visit("boss")
    page.goto("/settings/tools")
    expect(page.locator("#main")).to_contain_text("have unclear steps")
    press(page, "Full rebuild")
    if page.locator("dialog").is_visible():
        page.locator("dialog").get_by_role("button", name="Full rebuild").click()
    history = page.locator(".setting", has_text="Earlier runs")
    expect(history).to_contain_text("2 recipes worked out again", timeout=20000)
    # It made a backup and looked for damage, and the page says so without being opened again
    expect(page.locator(".setting", has_text="Latest backup")).not_to_contain_text("None yet")
    press(page, "Run maintenance now")
    expect(page.locator(".setting", has_text="Maintenance")).to_contain_text("Free on the disk")
    expect(page.locator("#toasts")).to_contain_text(re.compile("All is well|Something needs"), timeout=20000)
    # The second answer invents a number, so it needs a careful look
    model.reply = staticmethod(
        lambda recipe: (
            GOOD
            if recipe["title"] != "Fish"
            else {"steps": [{"section": "", "text": "Fry the cod for 5 minutes at 180 degrees."}]}
        )
    )
    press(page, "Improve recipes with AI")
    expect(page.get_by_role("heading", name="2 suggestions to look at")).to_be_visible(timeout=20000)
    page.locator(".version", has_text="Taco salmon").locator("summary").first.click()
    one = page.locator(".version", has_text="Taco salmon")
    expect(one).to_contain_text("juice of 1 lime")
    one.get_by_text("How it is now").click()
    expect(one).to_contain_text("Mix the sauce ingredients")
    one.get_by_label("Description").uncheck()
    one.get_by_role("button", name="Use what is ticked").click()
    expect(page.get_by_role("heading", name="1 suggestion to look at")).to_be_visible()
    fish = page.locator(".version", has_text="Fish")
    fish.locator("summary").first.click()
    expect(fish).to_contain_text("numbers that weren't there: 180")
    expect(fish.get_by_label("Steps written out in full")).not_to_be_checked()
    press(page, "Reject all")
    page.locator("dialog").get_by_role("button", name="Reject them").click()
    expect(fish).to_have_count(0)
    recipes = {recipe["title"]: recipe["id"] for recipe in people["ana"].get("/api/recipes")["recipes"]}
    changed = people["ana"].get(f"/api/recipes/{recipes['Taco salmon']}")
    assert len(changed["steps"]) == 2 and changed["description"] == "" and changed["servings"] == 4


def test_improving_one_recipe(visit, add, model):  # noqa: F811
    rid = add(
        "Salmon",
        ["1 lb salmon", "2 tbsp olive oil", "1 tsp salt", "1/2 cup mayonnaise", "1 lime"],
        ["Mix the sauce ingredients for 5 minutes."],
    )
    page = visit("ana")
    page.goto(f"/recipe/{rid}")
    pick_menu(page, "Improve with AI")
    expect(page.locator("dialog")).to_contain_text("Steps written out in full")
    press(page, "Use what is ticked")
    toast(page, "How it was is kept")
    expect(page.locator(".steps > li:not(.section)")).to_have_count(2)
    pick_menu(page, "Earlier versions")
    expect(page.locator("dialog")).to_contain_text("Before: Improved with AI")


def test_foods_that_were_learned(visit, add, people):  # noqa: F811
    rid = add("Odd", ["1 cup wugberry", "2 tbsp blicket powder"])
    page = visit("boss")
    page.goto("/settings/names")
    press(page, re.compile("^To check"), exact=False)
    page.locator("tr", has_text="blicket").get_by_role("button", name="Choose food").click()
    press(page, "It isn’t a food")
    toast(page, "won’t be added again")
    expect(page.locator("tr", has_text="wugberry")).to_be_visible()
    foods = [line["food"] for line in people["ana"].get(f"/api/recipes/{rid}")["ingredients"]]
    assert foods == ["wugberry", None]


def test_typing_goes_on_while_a_page_is_drawn_again(visit):  # noqa: F811
    """After saving a name the page is drawn again. Whoever is in the search box by then stays there."""
    page = visit("boss")
    page.goto("/settings/names")
    search = page.get_by_label("Find a name or spelling")
    search.press_sequentially("salmn")
    page.keyboard.press("ArrowLeft")
    page.evaluate(
        "import(document.querySelector('[href$=\"/js/router.js\"]').href).then((router) => router.reload())"
    )
    page.wait_for_timeout(500)
    page.keyboard.type("o")
    expect(search).to_have_value("salmon")


# --- substitutes, the food tables, the camera ----------------------------------------------------


def calories(page):
    """The number on the label."""
    return int(page.locator(".facts-label .calories span").last.inner_text())


def test_substitutes_change_the_page_and_the_label(visit, add, people):  # noqa: F811
    rid = add(
        "Butter Rice",
        ["1 cup rice", "1/2 cup butter", "2 tsp salt"],
        ["Melt the butter and stir in the rice."],
        servings=4,
    )
    page = visit("ana")
    page.goto(f"/recipe/{rid}")
    assert page.get_by_role("button", name="Substitutes", exact=True).count() == 0
    expect(page.get_by_role("button", name="Substitutes for butter")).to_be_visible()  # without asking for it
    assert page.locator(".subs").count() == 0
    unfold(page, "Nutrition")
    before = calories(page)
    press(page, "Substitutes for butter")
    offered = page.locator(".subs tbody tr")
    expect(offered.first).to_contain_text("½ cup butter")
    oil = offered.filter(has_text="vegetable oil")
    expect(oil).to_contain_text("¼ cup + 3 tbsp vegetable oil + ¼ tsp salt")
    lighter = offered.filter(has_text="applesauce")
    lighter.get_by_role("radio").check()
    row = page.locator(".ingredient", has_text="applesauce")
    expect(row).to_contain_text("Instead of ½ cup butter")
    expect(page.locator(".swapped-line")).to_contain_text("1 substitute used")
    expect(page.locator(".steps .uses")).to_contain_text("¼ cup applesauce + ¼ cup butter instead of butter")
    after = calories(page)
    assert before - 110 < after < before - 80
    expect(page.locator(".nutrition")).to_contain_text("calories less in a serving")
    expect(page.locator(".fold summary").first).to_contain_text(f"{after} calories")
    expect(page.locator(".amounts tbody tr", has_text="applesauce")).to_contain_text(
        "Instead of ½ cup butter"
    )
    # Twice as much, and after coming back later
    press(page, "More servings")
    for _ in range(3):
        press(page, "More servings")
    expect(row).to_contain_text("½ cup")
    page.reload()
    expect(page.locator(".swapped-line")).to_contain_text("1 substitute used")
    expect(page.locator(".ingredient", has_text="applesauce")).to_be_visible()
    assert calories(page) == after
    # The cooking view has it too, but nobody else, and no list
    page.get_by_role("link", name="Start cooking").click()
    expect(page.locator(".uses")).to_contain_text("instead of butter")
    page.goto("/")
    page.get_by_role("searchbox").first.fill("applesauce")
    expect(page.locator(".card")).to_have_count(0)
    assert "applesauce" not in str(people["ana"].get(f"/api/recipes/{rid}"))
    page.goto(f"/recipe/{rid}")
    press(page, "Back to the recipe as written")
    expect(page.locator(".swapped-line")).to_be_hidden()
    assert calories(page) == before
    # The recipe was edited: a choice for a line that is gone doesn't come back at another one
    press(page, "Substitutes for butter")
    page.locator(".subs tbody tr", has_text="margarine").get_by_role("radio").check()
    recipe = people["ana"].get(f"/api/recipes/{rid}")
    lines = [{"text": text} for text in ("1/2 cup butter, soft", "1 cup rice")]
    people["ana"]("PUT", f"/api/recipes/{rid}", {**recipe, "ingredients": lines})
    page.reload()
    expect(page.locator(".swapped-line")).to_be_hidden()


def test_substitutes_for_a_visitor_on_a_phone(visit, add):  # noqa: F811
    rid = add("Plain Pancakes", ["1 cup milk", "1 egg", "1 cup flour"], servings=2)
    page = visit(phone=True)
    page.goto(f"/recipe/{rid}")
    page.get_by_role("button", name="Substitutes for milk").tap()
    page.locator(".subs label", has_text="oat milk").tap()
    expect(page.locator(".ingredient", has_text="oat milk")).to_contain_text("Instead of 1 cup milk")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_what_is_open_stays_open(visit, add):  # noqa: F811
    one, two = add("One", ["1 egg"]), add("Two", ["2 eggs"])
    page = visit("ana")
    page.goto(f"/recipe/{one}")
    expect(page.locator(".fold[open]")).to_have_count(0)
    unfold(page, "Tags")
    page.goto(f"/recipe/{two}")
    expect(page.locator(".fold[open]")).to_have_count(1)
    page.locator(".fold[open] summary").click()
    expect(page.locator(".fold[open]")).to_have_count(0)
    page.reload()
    expect(page.locator(".fold[open]")).to_have_count(0)
    page.wait_for_load_state(
        "networkidle"
    )  # the ingredients are drawn once more when the substitutes are there
    below = lambda part: page.locator(part).first.bounding_box()["y"]
    assert below(".recipe-more") > below(".steps") and below(".recipe-more") > below(".ingredient")


def test_the_food_table_in_settings(visit, add, people):  # noqa: F811
    rid = add("Rice", ["100 g rice"], servings=1)
    page = visit("boss")
    page.goto("/settings/nutrition")
    page.get_by_label("Find a food").fill("ric")
    row = page.locator("tr", has=page.get_by_text("rice", exact=True))
    expect(row).to_contain_text("USDA:")
    press(page, "Change rice")
    page.locator("dialog").get_by_label("Calories").fill("400")
    page.locator("dialog").get_by_role("button", name="Save").click()
    toast(page, "All recipes with it were updated")
    expect(row).to_contain_text("Your values")
    expect(page.get_by_label("Find a food")).to_have_value("ric")  # the place in the list isn't lost
    assert people["ana"].get(f"/api/recipes/{rid}")["facts"]["facts"]["calories"] == 400
    press(page, "Changed")
    expect(page.locator(".food-facts tbody tr:not(.kind)")).to_have_count(1)
    press(page, "Change rice")
    press(page, "Use the built-in values")
    expect(page.get_by_text("No food with that name.")).to_be_visible()
    press(page, re.compile("^All"), exact=False)
    page.get_by_label("Find a food").fill("ground beef")
    press(page, re.compile("^Change ground beef, 80%"), exact=False)
    expect(page.locator("dialog")).to_contain_text("Only for lines with: 80%")


def test_the_substitutes_in_settings(visit, add):  # noqa: F811
    rid = add("Tea", ["1 cup milk"], servings=1)
    page = visit("boss")
    page.goto("/settings/substitutes")
    press(page, "Add a substitute")
    dialog = page.locator("dialog")
    dialog.get_by_label("Amount", exact=True).fill("1 cup")
    dialog.get_by_label("Instead of").press_sequentially("mil")
    page.locator(".suggest li:visible").first.click()
    dialog.get_by_label(re.compile("^Use")).fill("1 cup hazelnut milk")
    dialog.get_by_role("button", name="Save").click()
    toast(page, "Saved")
    page.get_by_label("Find a food").fill("milk")
    first = page.locator(".substitutes").first
    expect(first).to_contain_text("hazelnut milk")
    first.get_by_role("button", name="Change 1 cup soy milk for milk").click()
    press(page, "Remove")
    page.locator("dialog").last.get_by_role("button", name="Remove").click()
    expect(first.locator("tr", has_text="soy milk")).to_contain_text("Removed")
    page.goto(f"/recipe/{rid}")
    press(page, "Substitutes for milk")
    expect(page.locator(".subs")).to_contain_text("hazelnut milk")
    expect(page.locator(".subs")).not_to_contain_text("soy milk")
    page.goto("/settings/substitutes")
    press(page, "Changed here")
    press(page, "Restore the built-in one")
    toast(page, "Back to the built-in one")


def test_the_databases_in_settings(visit, people):  # noqa: F811
    """What there is, what an update would change, using it and going back."""
    import test_databases as made

    page = visit("boss")
    page.goto("/settings/databases")
    for words in (
        "ways of writing them",
        "Colorado State University",
        "Open Licence 2.0",
        "in the tables of seven countries",
    ):
        expect(page.locator(".settings")).to_contain_text(words)
    wrong = {"name": "notes.txt", "mimeType": "text/plain", "buffer": b"Buy onions"}
    page.get_by_label("Choose a file").set_input_files(wrong)
    toast(page, "isn't a food table")
    # Another table first. It starts with nothing to press, because the one in use is chosen.
    use = page.get_by_role("button", name="Use this table")
    expect(use).to_be_disabled()
    page.get_by_role("radio", name="United States, newest first").check()
    use.click()
    toast(page, "being worked out again")
    page.reload()  # the page draws itself again as well, and nobody can tell when that is done
    expect(page.get_by_role("radio", name="United States, newest first")).to_be_checked()
    made.settled(people["admin"])
    update = {"name": "foundation_2025-12-18.zip", "mimeType": "application/zip", "buffer": made.usda_csv()}
    page.get_by_label("Choose a file").set_input_files(update)
    expect(page.locator("h3", has_text="FoodData Central, Foundation Foods 2025-12-18")).to_be_visible()
    expect(page.locator(".food-facts tr", has_text="onion").first).to_contain_text("33")
    press(page, "Use this")
    toast(page, "The new databases are in use")
    expect(page.get_by_text("In use since")).to_be_visible()
    made.settled(people["admin"])
    press(page, "Go back")
    page.locator("dialog").get_by_role("button", name="Go back").click()
    toast(page, "Back to the databases from before")
    expect(page.get_by_text("In use since")).to_be_hidden()
    made.settled(people["admin"])
    people["admin"]("PUT", "/api/databases/table", {"table": "all"})
    made.settled(people["admin"])


def test_an_official_entry_for_a_food(visit):  # noqa: F811
    page = visit("boss")
    page.goto("/settings/nutrition")
    page.get_by_label("Find a food").fill("shallot")
    press(page, "Change shallot")
    dialog = page.locator("dialog")
    # What each table says, side by side
    dialog.get_by_text("official tables say").click()
    dialog.get_by_role("button", name="Use Australia").click()
    expect(dialog.get_by_label("Calories")).to_have_value(re.compile(r"^2\d"))
    expect(dialog.get_by_role("status")).to_contain_text("Australian table: Shallot")
    # Or any other entry
    dialog.get_by_text("Take the values of an official entry").click()
    dialog.get_by_label("Search the official tables").fill("onions sweet raw")
    dialog.locator(".pick", has_text="Onions, sweet, raw").click()
    expect(dialog.get_by_label("Calories")).to_have_value("32")
    dialog.get_by_role("button", name="Save").click()
    toast(page, "Saved")
    row = page.locator("tr", has=page.get_by_text("shallot", exact=True))
    expect(row).to_contain_text("Chosen here. USDA: Onions, sweet, raw")
    press(page, "Change shallot")
    press(page, "Use the built-in values")
    expect(row).to_contain_text("French table agrees")


def test_the_camera_on_a_phone(visit):  # noqa: F811
    """Two pages of a cookbook, one after the other, become one recipe. A bad one can be left out."""
    if not shutil.which("tesseract"):
        pytest.skip("needs the program tesseract")
    name, ingredients, steps = papers.OTHERS[0]
    front, back = papers.picture((name, ingredients, [])), papers.picture(("", [], steps))
    photo = lambda page: {"name": "image.jpg", "mimeType": "image/jpeg", "buffer": papers.as_file(page)}
    page = visit("ana", phone=True)
    page.goto("/import?source=file")
    camera = page.locator("input[capture=environment]")
    assert camera.get_attribute("accept") == "image/*"
    camera.set_input_files(photo(front))
    expect(page.get_by_text("Take the next page")).to_be_visible()
    camera.set_input_files(photo(front))
    camera.set_input_files(photo(back))
    expect(page.locator(".pages img")).to_have_count(3)
    press(page, "Leave out photo 2")
    expect(page.locator(".pages img")).to_have_count(2)
    expect(page.get_by_label("These photos are one recipe")).to_be_checked()
    press(page, "Read 2 photos")
    expect(page.locator("[name=title]")).to_have_value(name, timeout=60000)
    expect(page.locator("[name=ingredients]")).to_have_value("\n".join(ingredients))
    assert page.locator("[name=steps]").input_value().count("\n\n") == len(steps) - 1


def test_no_camera_button_on_a_computer(visit):  # noqa: F811
    page = visit("ana")
    page.goto("/import?source=file")
    expect(page.locator(".drop-zone")).to_be_visible()
    assert page.locator("input[capture]").count() == 0


def test_a_cookbook_as_pdf(visit):  # noqa: F811
    page = visit("ana")
    page.goto("/import?source=file")
    book = {"name": "book.pdf", "mimeType": "application/pdf", "buffer": papers.pdf(papers.OTHERS)}
    page.locator("input[type=file]").set_input_files(book)
    press(page, "Read file")
    expect(page.get_by_role("alert")).to_contain_text("There are 3 recipes in this file")
    expect(page.locator(".found-titles li")).to_have_text([title for title, _, _ in papers.OTHERS])
    press(page, "Add all 3 recipes")
    expect(page.locator(".batch")).to_contain_text("Finished: 3 of 3 added", timeout=30000)


def test_every_page_loads_only_from_here(visit, add):  # noqa: F811
    """Walks through the whole site and looks at every request that the browser makes."""
    rid = add("Bread", ["1 cup flour", "1 cup milk"], servings=2)
    page = visit("boss")
    asked = []
    page.on("request", lambda request: asked.append(request.url))
    pages = [
        "/",
        f"/recipe/{rid}",
        f"/recipe/{rid}/cook",
        f"/recipe/{rid}/edit",
        "/new",
        "/import",
        "/import?source=file",
    ]
    pages += ["/calendar", "/shopping", "/collections", "/pantry", "/settings", "/duplicates"]
    pages += [
        f"/settings/{name}"
        for name in ("site", "people", "names", "nutrition", "substitutes", "tools", "about")
    ]
    for address in pages:
        page.goto(address)
        expect(page.locator("#main h1, #main h2").first).to_be_visible()
        page.wait_for_load_state("networkidle")
    outside = {url for url in asked if not url.startswith(("http://127.0.0.1:9376/", "blob:", "data:"))}
    assert len(asked) > 60 and not outside


def test_cooking_with_a_long_title_on_a_phone(visit, add):  # noqa: F811
    """The cooking view lies over the page, so the page itself doesn't get wider when something sticks out."""
    recipe = add(
        "Garlic butter shrimp with lemon cauliflower rice and a very long name", ["1 lb shrimp"], ["Cook it."]
    )
    page = visit("ana", phone=True)
    page.goto(f"/recipe/{recipe}/cook")
    for part in (".cook header button", ".cook .segments", ".cook footer .btn"):
        box = page.locator(part).last.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= page.viewport_size["width"], part


# --- households ----------------------------------------------------------------------------------


@pytest.fixture
def cabin(people):  # noqa: F811
    """A second household, in which Ana manages and Ben isn't yet."""
    ana = people["ana"]
    new = ana("POST", "/api/households", {"name": "The cabin"})["id"]
    first = next(one["id"] for one in ana.get("/api/households")["households"] if one["id"] != new)
    yield new
    for person in ana.get("/api/households")["households"]:
        if person["id"] == new:
            for one in person["people"]:
                if one["name"] != "Ana":
                    ana("DELETE", f"/api/households/{new}/people/{one['id']}")
    ana("PUT", "/api/households/here", {"id": first})
    ana("DELETE", f"/api/households/{new}")


def test_a_household_of_your_own(visit, add, people):  # noqa: F811
    """Start one, add somebody, make them a manager, take them out, rename it and delete it again."""
    page = visit("ana")
    dialog = page.locator("dialog")
    expect(page.locator(".household")).to_have_count(0)  # nothing to choose with only one
    page.goto("/settings/households")
    press(page, "New household")
    dialog.get_by_label("Name").fill("The cabin")
    press(page, "Create household")
    block = page.locator(".setting", has_text="The cabin")
    expect(block).to_contain_text("Ana (you)")
    block.get_by_label("Add somebody to The cabin").fill("nobody")
    block.get_by_role("button", name="Add", exact=True).click()
    toast(page, "Nobody on this site has that user name")
    block.get_by_label("Add somebody to The cabin").fill("boss")
    page.keyboard.press("Enter")
    toast(page, "Boss is in The cabin now")
    person = block.locator(".person", has_text="Boss")
    person.get_by_role("button", name="Actions for Boss").click()
    person.get_by_role("button", name="Make a manager").click()
    expect(person).to_contain_text("Manager")
    person.get_by_role("button", name="Actions for Boss").click()
    person.get_by_role("button", name="Remove from the household").click()
    dialog.get_by_role("button", name="Remove").click()
    expect(person).to_have_count(0)
    choose = lambda action: (
        press(page, "Actions for The cabin"),
        block.get_by_role("button", name=action, exact=True).click(),
    )
    choose("Rename")
    dialog.get_by_label("Name").fill("The old cabin")
    press(page, "Save")
    expect(page.get_by_role("heading", name="The old cabin")).to_be_visible()
    press(page, "Actions for The old cabin")
    page.locator(".menu:visible").get_by_role("button", name="Delete").click()
    dialog.get_by_role("button", name="Delete").click()
    expect(page.get_by_role("heading", name="The old cabin")).to_have_count(0)


def test_recipes_for_a_household(visit, add, people, cabin):  # noqa: F811
    """Choose who sees a recipe, search by household, and go from one to the other in the menu."""
    rid = add("Cabin stew")
    add("For everybody")
    page = visit("ana")
    cards = page.locator(".card")
    page.goto(f"/recipe/{rid}/edit")
    page.get_by_label("Who can see it").select_option(label="The cabin")
    press(page, "Save changes")
    expect(page.locator("main")).to_contain_text("Only The cabin can see this")
    people["boss"].get(f"/api/recipes/{rid}", 404)
    page.goto(f"/recipe/{rid}/edit")
    expect(page.get_by_label("Who can see it")).to_have_value(f"household:{cabin}")

    page.goto("/")
    expect(cards).to_have_count(2)
    expect(page.locator(".card", has_text="Cabin stew").locator(".badge")).to_have_text("The cabin")
    press(page, "Household", exact=True)
    page.locator(".panel:visible").get_by_role("button", name="The cabin").click()
    expect(cards).to_have_count(1)
    expect(page.locator(".chips").first).to_contain_text("From The cabin")
    page.reload()  # it is in the address
    expect(cards.locator("h3")).to_have_text("Cabin stew")
    press(page, "Household", exact=True)
    page.locator(".panel:visible").get_by_role("button", name="Public recipes").click()
    expect(cards.locator("h3")).to_have_text("For everybody")
    press(page, "Remove Public recipes")
    expect(cards).to_have_count(2)

    # The lists are those of the household you are in
    page.goto("/shopping")
    page.locator("#side .household").click()
    page.locator("#side .menu").get_by_role("button", name="The cabin").click()
    toast(page, "You’re in The cabin now")
    expect(page.locator("#side .household")).to_contain_text("The cabin")
    assert people["ana"].get("/api/boot")["household_id"] == cabin


def test_choosing_a_household_for_many(visit, add, people, cabin):  # noqa: F811
    """For a selection, and for everything that is imported at once."""
    one, two = add("One"), add("Two")
    page = visit("ana")
    page.goto("/")
    for title in ("One", "Two"):
        page.locator(".card", has_text=title).hover()
        page.get_by_label(f"Select {title}").check()
    page.locator(".selection").get_by_role("button", name="More").click()
    page.locator(".selection").get_by_role("button", name="Change who can see them").click()
    page.locator("dialog").get_by_label("Who can see these").select_option(label="The cabin")
    press(page, "Save")
    toast(page, "Saved")
    for rid in (one, two):
        assert people["ana"].get(f"/api/recipes/{rid}")["household"]["name"] == "The cabin"


def test_a_part_of_an_ingredient_in_each_step(visit, add):  # noqa: F811
    """Half the butter now and the rest later: also for more people, in metric, and with something else in its place."""
    rid = add(
        "Two Butters",
        ["1/2 cup butter", "1 egg", "2 tsp salt", "salt", "zest of 1 lemon"],
        [
            "Melt half of the butter with the salt.",
            "Add the remaining butter, egg and lemon zest.",
            "Season with salt.",
        ],
        servings=4,
    )
    page = visit("ana")
    page.goto(f"/recipe/{rid}")
    step = lambda number: page.locator(".steps > li").nth(number).locator(".uses li")
    expect(step(0)).to_have_text(["¼ cup butter", "2 tsp salt"])
    expect(step(1)).to_have_text(["¼ cup butter", "1 egg", "1 lemon (zest)"])
    expect(step(2)).to_have_count(0)
    for _ in range(4):
        press(page, "More servings")
    expect(step(0)).to_have_text(["½ cup butter", "4 tsp salt"])
    expect(step(1)).to_have_text(["½ cup butter", "2 eggs", "2 lemons (zest)"])
    press(page, "Metric")
    expect(step(1).first).to_contain_text("ml butter")
    press(page, "As written")
    press(page, "Substitutes for butter")
    page.locator(".subs tbody tr").filter(has_text="applesauce").get_by_role("radio").check()
    expect(step(0).first).to_have_text("¼ cup applesauce + ¼ cup butter instead of butter")
    expect(step(1).first).to_have_text("¼ cup applesauce + ¼ cup butter instead of butter")


# --- backups, managers, models and mail ----------------------------------------------------------


def test_backing_up_a_part_and_putting_it_back(visit, add, people, tmp_path):
    add("Lemon cake", ["2 lemons"], tags=["dessert"], who="boss")
    add("Beef stew", ["1 lb beef"], tags=["dinner"], who="boss")
    page = visit("boss")
    page.goto("/?tag=dessert")
    page.get_by_role("link", name="Back up these").click()
    summary = page.get_by_text(re.compile("^1 of 2 recipes"))
    expect(summary).to_be_visible()
    page.get_by_label("Remove dessert").click()
    expect(page.get_by_text("All 2 recipes")).to_be_visible()
    page.get_by_label("Course").select_option("dessert")
    expect(summary).to_be_visible()
    with page.expect_download() as download:
        page.get_by_role("link", name="Download this part").click()
    file = tmp_path / "part.zip"
    download.value.save_as(file)
    assert download.value.suggested_filename.startswith("ladle-recipes-")
    page.get_by_label("Collections").check()
    expect(page.get_by_text("1 of 2 recipes, collections.")).to_be_visible()
    page.get_by_label("Recipes", exact=True).uncheck()
    page.get_by_label("Collections").uncheck()
    expect(page.get_by_text("Choose at least one")).to_be_visible()
    with page.expect_download() as download:
        page.get_by_label("With pictures").first.uncheck()
        page.get_by_role("link", name="Download everything").click()
    assert "no-pictures" in download.value.suggested_filename
    [cake] = people["boss"].get("/api/recipes?q=cake")["recipes"]
    people["boss"]("DELETE", f"/api/recipes/{cake['id']}")
    page.get_by_label("Backup", exact=True).set_input_files(file)
    expect(page.get_by_label("Recipes (1)")).to_be_checked()
    press(page, "Restore")
    expect(page.locator(".setting", has_text="Earlier runs")).to_contain_text("1 of 1 recipes restored")
    [cake] = people["boss"].get("/api/recipes?q=cake")["recipes"]
    people["boss"]("DELETE", f"/api/recipes/{cake['id']}")
    page.goto("/settings/backup")
    page.get_by_label("Backup", exact=True).set_input_files(
        {"name": "x.zip", "mimeType": "x", "buffer": b"x"}
    )
    expect(page.get_by_role("alert")).to_contain_text("isn't a backup")


def test_a_manager_looks_after_a_family(visit, people):
    page = visit("ana")
    page.goto("/settings/households")
    press(page, "New household")
    page.locator("dialog").get_by_label("Name").fill("The Reeds")
    press(page, "Create household")
    home = page.locator(".setting", has_text="The Reeds")
    home.get_by_role("button", name="Invite somebody new").click()
    dialog = page.locator("dialog")
    dialog.get_by_label("What they can do").select_option("1")
    dialog.get_by_role("button", name="Invite", exact=True).click()
    link = dialog.get_by_label("Link", exact=True).input_value()
    assert link.startswith("http") and "/join/" in link
    page.keyboard.press("Escape")
    expect(home).to_contain_text("Invited as a manager")
    other = visit()
    other.goto(link)
    other.get_by_label("User name").fill("cara")
    other.get_by_label("Password").fill("password1")
    other.locator("form").get_by_role("button").last.click()
    other.wait_for_url("**/")
    other.goto("/settings/households")
    expect(other.locator(".setting", has_text="The Reeds")).to_contain_text("cara (you)")
    expect(other.get_by_role("button", name="Invite somebody new")).to_be_visible()
    # An admin sees who manages it, and can change that
    boss = visit("boss")
    boss.goto("/settings/people")
    row = boss.locator(".line", has_text="The Reeds").last
    expect(row).to_contain_text("managed by Ana, cara")
    press(boss, "Actions for The Reeds")
    press(boss, "People and managers")
    boss.locator("dialog").get_by_label("cara").select_option("")
    press(boss, "Save")
    expect(row).to_contain_text("managed by Ana")
    expect(row).not_to_contain_text("cara")
    uid = next(one["id"] for one in people["boss"].get("/api/users")["users"] if one["username"] == "cara")
    people["boss"]("DELETE", f"/api/users/{uid}")
    [home] = [one for one in people["ana"].get("/api/households")["households"] if one["name"] == "The Reeds"]
    people["ana"]("DELETE", f"/api/households/{home['id']}")


def test_choosing_a_model_from_the_list(visit, people, web):  # noqa: F811
    people["boss"](
        "PUT",
        "/api/settings",
        {"ai_provider": "openai", "ai_url": web + "/v1", "ai_key": "good", "ai_model": "old"},
    )
    page = visit("boss")
    page.goto("/settings/site")
    model = page.get_by_label("Model", exact=True)
    expect(model.locator("option", has_text="old (not offered now)")).to_have_count(1)
    assert model.locator("option").all_inner_texts()[1:] == ["big", "small", "Another one…"]
    model.select_option("small")
    press(page, "Save AI settings")
    toast(page, "Saved")
    assert people["boss"].get("/api/settings")["settings"]["ai_model"] == "small"
    expect(model.locator("option", has_text="big")).to_have_count(1)
    model.select_option(label="Another one…")
    page.get_by_label("Name of the model").fill("my-own")
    press(page, "Save AI settings")
    page.wait_for_timeout(300)
    assert people["boss"].get("/api/settings")["settings"]["ai_model"] == "my-own"
    # Without a key nothing is asked yet
    press(page, "Claude")
    expect(page.get_by_text("Fill in the API key, and the models are listed here")).to_be_visible()
    people["boss"]("PUT", "/api/settings", {"ai_provider": "off", "ai_url": "", "ai_model": ""})


def test_choosing_how_mail_is_sent(visit, people):
    page = visit("boss")
    page.goto("/settings/site")
    page.get_by_label(re.compile("^Service")).select_option("yahoo")
    assert page.get_by_label("Mail server", exact=True).input_value() == "smtp.mail.yahoo.com"
    assert (
        page.get_by_role("textbox", name="Port").input_value() == "465"
        and page.get_by_label("Security").input_value() == "ssl"
    )
    press(page, "Microsoft 365 or Exchange Online")
    page.get_by_label("Directory (tenant) ID").fill("example.com")
    page.get_by_label("Application (client) ID").fill("nonsense")
    press(page, "Save email settings")
    toast(page, "looks like")
    page.get_by_label("Application (client) ID").fill("11111111-2222-3333-4444-555555555555")
    page.get_by_label("Client secret").fill("hush")
    page.get_by_label("Mail comes from").fill("recipes@example.com")
    press(page, "Save email settings")
    toast(page, "Saved")
    expect(page.get_by_label("Client secret")).to_have_attribute("placeholder", re.compile("^Saved"))
    assert people["boss"].get("/api/boot")["mail"]
    clean = {"mail_method": "smtp", "ms_tenant": "", "ms_client_id": "", "smtp_host": "", "mail_from": ""}
    people["boss"]("PUT", "/api/settings", {**clean, "smtp_port": "587", "smtp_security": "starttls"})


def test_from_a_count_to_its_recipes(visit, add, people, web):  # noqa: F811
    add("No idea how many", ["1 cup gribblefruit"], servings=None, source_url=web + "/blocked", who="boss")
    page = visit("boss")
    page.goto("/settings/tools")
    page.locator(".line", has_text="don’t say how many they serve").get_by_role(
        "link", name="Show recipes"
    ).click()
    expect(page.get_by_role("link", name="No idea how many")).to_be_visible()
    expect(page.locator(".chips")).to_contain_text("Without servings")
    page.goto("/settings/tools")
    press(page, "Fix these automatically")
    history = page.locator(".setting", has_text="Earlier runs")
    expect(history).to_contain_text("1 not possible", timeout=20000)
    history.get_by_text("Which ones, and why").first.click()
    expect(history.get_by_role("link", name="No idea how many")).to_be_visible()
    page.locator(".line", has_text="new foods were added from recipes").get_by_role(
        "link", name="Check the names"
    ).click()
    expect(page.locator("#main")).to_contain_text("gribblefruit")
    page.get_by_role("button", name=re.compile("^Approve all")).click()
    page.locator("dialog").get_by_role("button", name="Approve").click()
    expect(page.locator("#main")).to_contain_text("Every ingredient is recognized")
    with_food = people["boss"].get("/api/names")["foods"]
    number = next(one["id"] for one in with_food if one["name"] == "gribblefruit")
    people["boss"]("DELETE", f"/api/names/food/{number}")
