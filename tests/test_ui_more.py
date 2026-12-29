"""The newer parts of the interface, in a real browser: collections, typing help, nutrition, pantry, tools."""

import re
import zipfile

import pytest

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
    toast(page, "Taken out of Mine")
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
    toast(page, "Taken out of One")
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
    expect(page.locator(".steps li").nth(1)).to_contain_text("2 cups red cabbage, ¼ cup red onion")
    press(page, "More servings")
    expect(page.locator(".ingredients")).to_contain_text("(2½ cups for 5)")


def test_the_nutrition_label(visit, salmon, add):  # noqa: F811
    page = visit("ana")
    page.goto(f"/recipe/{salmon}")
    label = page.locator(".facts-label")
    expect(label).to_contain_text("4 servings per recipe")
    expect(label.locator("tr", has_text="Protein")).to_contain_text("38 g")
    expect(page.locator("#main")).to_contain_text("Worked out from the ingredients")
    pick_menu(page, "Edit")
    page.get_by_text("Nutrition for one serving").click()
    page.get_by_label("Calories").fill("512")
    page.get_by_label("Protein (g)").fill("40,5")
    page.get_by_label("Sodium (mg)").fill("1000")
    press(page, "Save changes")
    expect(label.locator(".calories")).to_have_text("Calories510")  # rounded like on a package
    expect(label.locator("tr", has_text="Sodium")).to_contain_text("43%")
    # Back to the ingredients, and a look at what each of them adds
    press(page, "Change")
    dialog = page.locator("dialog")
    dialog.get_by_role("button", name="From the ingredients").click()
    expect(dialog).to_contain_text("What each ingredient adds")
    expect(dialog.locator(".line", has_text="salmon")).to_contain_text("680 g")
    dialog.get_by_role("button", name="Save").click()
    expect(label.locator(".calories")).not_to_have_text("Calories510")
    other = add("No servings", ["1 lb beef"])
    page.goto(f"/recipe/{other}")
    press(page, "Add nutrition")
    expect(page.locator("dialog")).to_contain_text("Say how many servings this makes")
    page.locator("dialog").get_by_role("button", name="My own numbers").click()
    page.locator("dialog").get_by_label("Calories").fill("300")
    page.locator("dialog").get_by_role("button", name="Save").click()
    expect(label.locator(".calories")).to_have_text("Calories300")


def test_changing_a_food_for_every_recipe(visit, salmon):  # noqa: F811
    page = visit("boss")
    page.goto(f"/recipe/{salmon}")
    press(page, "Change")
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
    press(page, "Bring this version back")
    page.locator("dialog").last.get_by_role("button", name="Bring back").click()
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
    expect(page.locator(".suggest li:visible")).to_have_text(
        ["black beans", "black bean sauce", "refried beans"]
    )
    page.keyboard.press("Tab")
    page.keyboard.type(", 2 lb rice")
    press(page, "Add")
    toast(page, "Added salt, black beans, rice")
    row = lambda name: page.locator(".pantry-item", has_text=name)
    expect(row("Salt")).to_contain_text("Always there")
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
    dialog.get_by_text("Always there").click()
    press(page, "Save")
    expect(row("Rice")).to_contain_text("Always there")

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
    expect(page.locator("#main")).to_contain_text("leave the cook guessing")
    press(page, "Read all recipes again")
    history = page.locator(".setting", has_text="What ran before")
    expect(history).to_contain_text("2 recipes read again", timeout=20000)
    press(page, "Check now")
    expect(history).to_contain_text("No damage found", timeout=20000)
    # The second answer invents a number, so it needs a careful look
    model.reply = staticmethod(
        lambda recipe: (
            GOOD
            if recipe["title"] != "Fish"
            else {"steps": [{"section": "", "text": "Fry the cod for 5 minutes at 180 degrees."}]}
        )
    )
    press(page, "Start")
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
    press(page, "Drop all")
    page.locator("dialog").get_by_role("button", name="Drop them").click()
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
    expect(page.locator(".steps li:not(.section)")).to_have_count(2)
    pick_menu(page, "Earlier versions")
    expect(page.locator("dialog")).to_contain_text("Before: Improved with AI")


def test_foods_that_were_learned(visit, add, people):  # noqa: F811
    rid = add("Odd", ["1 cup wugberry", "2 tbsp blicket powder"])
    page = visit("boss")
    page.goto("/settings/names")
    press(page, re.compile("^To check"), exact=False)
    page.locator("tr", has_text="blicket").get_by_role("button", name="Set").click()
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
    page.evaluate("import('/static/js/router.js').then((router) => router.reload())")
    page.wait_for_timeout(500)
    page.keyboard.type("o")
    expect(search).to_have_value("salmon")
