# How Ladle fits together

One Python program serves everything: the API, the pictures and the interface. Data is one SQLite file and a folder of pictures. A second program, `browser/serve.py`, runs beside it in a container of its own and only opens web pages. There is no build step: the files in `app/static` are what the browser gets.

```text
browser ── app/static (HTML, CSS, JavaScript)
   │  JSON
   ▼
app/web.py        reads requests, checks who is asking, turns errors into answers
app/workers.py    how many things are done at once in the background, and who may ask which site when
   │
   ├─ app/recipes.py     who may see what, search, saving, pictures
   ├─ app/importing.py   addresses for importing ─┬─ app/download.py     gets pages, safely
   │                                              ├─ app/files.py        opens PDF, Word, books, mail and photos
   │                                              ├─ app/importer.py     finds the recipe in a page
   │                                              ├─ app/page.py         reads what people see: cards, lists, notes
   │                                              ├─ app/text.py         cleans up text, times and servings
   │                                              ├─ app/sense.py        the last step: whether that can be right
   │                                              ├─ app/links.py        a page that only points to the recipe
   │                                              ├─ app/diets.py        whether a diet that a site claims can be right
   │                                              ├─ app/dishes.py       course, cuisine and method from the name
   │                                              ├─ app/browser.py      asks the browser container
   │                                              └─ app/ai.py           asks a model, if it is on
   ├─ app/batch.py       many links, files and photos at once, in the background
   │    └─ app/apps.py       reads the exports of other recipe apps
   ├─ app/companion.py   the browser extension in app/extension, and what it sends
   ├─ app/tools.py       jobs over all recipes: read again, fetch again, AI, check
   ├─ app/gaps.py        why recipes miss something, and filling it in
   ├─ app/care.py        the nightly check: backup, damage, lost pictures, space
   ├─ app/duplicates.py  finds recipes that are already here
   ├─ app/households.py  who is in which household, and which one they are in now
   ├─ app/kitchen.py     calendar, shopping lists, pantry
   ├─ app/collecting.py  collections, and sharing them with people, households and by link
   ├─ app/sharing.py     downloading and mailing ─┬─ app/documents.py    PDF, Word, web page, Markdown, text
   │                                              └─ app/mail.py         talks to the mail server
   ├─ app/accounts.py    invitations and forgotten passwords
   ├─ app/facts.py       looking into nutrition, and changing it
   ├─ app/substitutes.py what can be used instead of an ingredient
   ├─ app/databases.py   what the databases hold, their sources, and updates from a file
   │   └─ app/releases.py    reading the official tables as they are published
   ├─ app/about.py       the version and what is installed; what changed is in app/changes.md
   ├─ app/backups.py     backups of a part, and putting parts back
   └─ app/manage.py      accounts, settings, standard names, backups of everything
             │
             ├─ app/ingredients.py   "1 1/2 lb chicken thighs" to amount, unit and food; adding up
             ├─ app/vocab.py         the dictionary of standard names
             ├─ app/upkeep.py        everything worked out from a recipe: tags, search, nutrition, hints, versions
             ├─ app/steps.py         which ingredients a step means, and how much of them
             ├─ app/carried.py       recipes as data inside the documents Ladle makes, to read them back
             ├─ app/portions.py      how many a recipe serves and how long it takes, when it says so in other words
             ├─ app/nutrition.py     nutrition of a site, or estimated
             ├─ app/reference.py     the official food tables, and working our own table out from them
             ├─ app/tables.py        choosing which official table comes first
             ├─ app/data.py          which data files are used: the built-in ones or an update
             ├─ app/images.py        shrinking and storing pictures
             ├─ app/auth.py          passwords, sessions, limiting guesses
             ├─ app/config.py        what is set from outside, in docker-compose.yml or .env
             └─ app/db.py            tables, settings, changes between versions
```

`app/main.py` puts these together and starts the hourly upkeep. `app/restore.py` puts a backup back.

## A request

1. A function is connected to an address with `@route("/api/...", "POST", "user")` in `app/web.py`. It gets one argument, `ctx`, with the person, what was sent, and the database.
2. It returns a dict, which is sent as JSON, or raises `Fail("A sentence for the person", 404)`.
3. **Changes hold the database's write lock from start to finish**, so two people changing the same thing can't trip over each other. Functions that wait for something slow, such as another website, are marked `slow=True` and call `ctx.lock()` themselves when they start changing things.
4. Everything is undone if the function fails halfway.

**Privacy.** Every query that returns recipes includes `visible(ctx)` from `app/recipes.py`. If you write a new query, include it too. Private recipes are hidden from admins as well. `get_visible()`, `get_editable()` and `get_own()` give one recipe to somebody who may read it, change it, or decide about it.

**Households.** The table `members` says who is in which. `users.household_id` is the one somebody is in now, and always one of those; `ctx.hid` is that number, and everything about the calendar, lists and pantry uses it. A recipe for a household is stored as a private one with `household_only=1` and the number of the household. So code that forgets about households shows too little, never too much. The API calls this visibility "household". `tests/test_households.py` tries every address that has a recipe's number in it, as somebody from outside.

**Shared collections.** `visible()` also lets somebody read the recipes of a collection that was shared with them, or with the household they are in now. Three things follow from "read, and nothing more":

- Only the owner of a private recipe passes it on. `collection_recipes.added_by` says who put a recipe in, and `IN_IT` in `app/recipes.py` leaves out private ones that somebody else added.
- `may_edit()` never says yes because of a collection. In the API such a recipe has the visibility "shared", so that the interface doesn't offer to change it.
- Tools, gaps and backups work on what somebody can see *without* shared collections: `visible(ctx, shared=False)`.

`test_everybody_and_every_kind_of_recipe` in `tests/test_sharing.py` tries every combination of six people, four kinds of recipe and four ways of sharing at every address. If you add an address that gives out a recipe, add it there.

## The ingredients under a step

`explain()` in `app/steps.py` works them out each time a recipe is opened, so nothing about it is stored. It goes through the steps in order and keeps track of what has gone in:

1. `_find()` finds the names of ingredients in the words of a step, and leaves out words that stand for something else ("rice cooker", "butter the pan", "until the onions are soft"). `_how_much()` reads the words in front: an amount, a share, "the remaining", or nothing.
2. `_Reader` decides which line of the list is meant when several fit, and whether it still has to go in. It runs twice: only after the last step is it known what is used in more than one.
3. "The sauce ingredients", "all the ingredients", "the spices" add lines that the step doesn't name.
4. `_once()` leaves one row for each food.

When in doubt it shows nothing. If you change it, compare the steps of many real recipes before and after, not only the tests.

## An import

1. `app/download.py` gets the page, with the headers a real browser sends. When a site refuses, or the page has no recipe until its scripts run, `app/browser.py` asks the browser container. When a site asks for a person, `visit()` in `app/importing.py` lets somebody look at the page and click in it (`js/remote.js`, `/visit` in `browser/serve.py`). Each person has cookies of their own there, which are kept in a volume of the container. The browser has a real window, on a screen in memory (Xvfb), so that it says everything about itself that any Chrome says. Don't make it claim something that isn't so: when a site isn't satisfied, a person answers it. When that is refused too, the link waits with the code "blocked" for the extension. Before connecting it checks that the address is public, and it checks again at the moment of connecting and after every redirect.
2. `app/importer.py` tries its readers in order: published data (JSON-LD), microdata, recipe-scrapers, known recipe cards, headings and lists. Each one only fills in what is still missing. AI comes last, if it is on. The page itself is always read too (`app/page.py`), because the data that sites publish never has the notes, and sometimes lacks groups or amounts. A list from the page replaces a published one only if it says the same and more (`_improve()`). If there is no recipe, `app/links.py` looks for the link that leads to it.
3. It also collects the photos in the main part of the page. `_copy_pictures()` in `app/importing.py` downloads them, and drops small ones and second copies of the same photo.
4. `preview()` adds standard tags: ingredients from the dictionary, and course and cuisine from the site's own labels or, without those, from `app/dish_seed.txt`. Diet tags only ever come from the site, and `app/diets.py` leaves one off when an ingredient contradicts it beyond doubt. Before that, `make_sense()` in `app/sense.py` puts right what can't be: a loaf for one person, a list that is there in cups and in grams, a "step" that is a row of buttons. It also looks for the same recipe with `find()` in `app/duplicates.py`. The person checks everything in the form, and only then is it saved.

## A file or photo

1. `app/files.py` looks at the first bytes to see what a file is, never at its name alone, and has a reader for each kind. A PDF is opened by `app/pdf.py`, a program of its own, so that a damaged one can't take the site down. A photo, and a page of a PDF without letters in it, goes through `app/photos.py`: even light, level, then Tesseract, which gives every word with its place.
2. `app/layout.py` puts words with places into lines: it cuts the page where an empty strip runs down it, reads the columns one after another, joins lines that were broken at the edge, and drops what is printed on every page. Word files and books have an order already and become the same kind of lines.
3. `app/cookbook.py` cuts the lines into recipes at their titles, and `as_text()` turns each into text for `read_text()` in `app/importer.py`. From there it is the same as for pasted text.

## Many at once

Several links, files and photos go into the `import_queue` table instead. `app/batch.py` reads several at a time (see `app/workers.py` below), waits between pages of one site, tries again when a site is busy, and goes on after a restart. Complete recipes are saved without a check.

The export of another app, or a cookbook, is one line in the queue that turns into one line for each recipe in it. Files wait in `/data/queue`.

Photos that aren't kept are removed by the upkeep after a day.

## What is worked out

`store()` in `app/upkeep.py` is the only place that saves what follows from a recipe's text: which food each line is, automatic tags, the search index, nutrition and unclear steps. Saving, importing, renaming and the tools all go through it. When you improve how something is worked out, raise `VERSION` there, and each site reads its recipes again the next time it starts: `after_update()` in `app/tools.py` does up to 200 right away, and gives more to a job in the background. That is the same job as **Full rebuild** under Settings, Tools, which also makes the search index again and looks for damage. It works in parts of half a second with a pause in between, because SQLite has no queue: without the pauses, somebody who saves would wait until the end. A recipe that fails stays as it was and is listed; trouble with the database itself stops the job.

Four rules hold everywhere: a recipe page shows only what the recipe says or makes certain, never a guess; what a person set is never replaced by something worked out; an estimate says that it is one; and a change made by AI or by fetching again first keeps the old version (`remember()`).

## What is missing, and why

`GAPS` in `app/recipes.py` has a condition in SQL for everything that a recipe can miss. The counts under Settings, Tools, the filter `?gap=` of the recipe list, and the jobs all use it, so they always agree. `app/gaps.py` explains each: `CAUSES` has the words and the fix for every cause, and `why()` finds which one it is. `looked_at` on a recipe is the day its page was last read, empty for never. When the importer gets better at reading pages, raise `READER` in `app/importer.py`: recipes that miss something then count as not read yet, and their pages are opened once more when somebody asks for it.

## Maintenance

`housekeeping()` in `app/manage.py` runs every hour. Its parts are independent, so one that fails doesn't keep the others from running. Once a night it also calls `daily()` in `app/care.py`, which saves what it finds in the setting `care`. `tidy_database()` there deletes the statistics SQLite may have kept: those of a small library made searches fifty times slower after thousands of recipes were added.

## What makes it fast

- `Vocab` is kept in memory. Triggers in the database (`STAMP` in `app/db.py`) change the setting `vocab_stamp` whenever a name changes, and that is how every thread notices. Never cache anything from those tables without looking at the stamp.
- When somebody changes a name, `catch_up()` in `app/upkeep.py` reads only the recipes again that it can matter to, by comparing the dictionary before and after. It has to leave nothing for `rebuild()` to change; `test_a_changed_name_reaches_every_recipe_it_should` checks that.
- The recipe list doesn't work out steps and nutrition. `full(..., explained=False)` skips that for anything that goes through many recipes.
- The files of the interface have a code in their address that stands for what is in them (`STAMP` in `app/main.py`), and browsers keep them for good. Nothing has to be done for that when a file changes: the code is worked out at the start.
- Pictures are kept in two sizes, and lists use the small one.

`app/workers.py` decides how many things are done at once in the background, and who may ask which site when (`turns`). Python computes in one thread at a time, so threads only help while something is waited for. Work that computes for long goes inside `workers.computing()`, which lets one background thread at a time do that, so that a page somebody opens shares the processor with one other thread and not with eight. Never hold the lock of the database while waiting for a site or for another thread.

Everything that reads what others wrote needs a limit, because some text takes time that grows with the square of its length. `LONGEST` in `app/ingredients.py` and `app/vocab.py`, `MOST_TEXT` in `app/steps.py`, `_within_reason()` in `app/importer.py`, and `MOST_TAGS` and the clock in `app/page.py` are those limits. They are many times what real recipes need. A new pattern that looks for something in a page goes through `test_text_that_is_made_to_be_slow`.

## Substitutes

The list starts from `app/substitutes_seed.txt` and lives in the table `substitutes`, where an admin can change it. `for_items()` in `app/substitutes.py` compares the amount of a line with the amount a substitute is written for, by weight, and gives both with their nutrition. The page asks for this only when somebody presses the arrows or opens Nutrition. What they pick stays in their browser (`app/static/js/substitutes.js`), so there is nothing on the server that could end up in tags or lists. The label is the recipe's own numbers plus the difference.

New lines in the seed file reach existing sites at the next start. What an admin changed or removed stays that way.

`app/substitutes_sources.txt` says what stands behind each: charts from `app/sources.txt`, and in how many published recipes the two are alternatives. A search with `subs=1` goes through the same table from the other side: `main_food_id` is the food that a substitute mainly consists of, and `stands_in` in `app/recipes.py` finds the recipes with an ingredient it could replace.

## How sure nutrition is

The rule is that a number is shown when it can be worked out, and otherwise the page says why not. `reckon()` in `app/nutrition.py` adds up a recipe. It gives no numbers at all when something that matters can't be counted (`_is_main()`), or when less than `ENOUGH` of the lines can. It says between what numbers the calories of a serving probably are (`_unsure()` says how far each line may be off; what goes wrong for one has nothing to do with the next, so it partly evens out), and what small things it went without. `Method` reads the steps for what doesn't end up on the plate.

Without servings there are only the numbers for all of it (`whole`), unless the recipe says in other words for how many it is. `app/portions.py` knows those words, and each of its rules was kept only because it agrees with nine of ten recipes that do give the number. Guessing them from the weight and the name was tried and left out, and so was the usual amount of an ingredient that has none: both were wrong too often.

`store()` keeps the result in the table `nutrition`, together with our own calories next to those of a site (`counted`), and `read()` says what each column is for. `GAPS` in `app/recipes.py` finds the recipes where something is missing or odd, and `app/gaps.py` says why. The page draws the explanation in `noNumbers()` in `app/static/js/pages/recipe.js`. After changing anything here, compare with `tests/fixtures/published.json` and with the sites of a real library.

## The databases

Each food in `app/nutrition_seed.txt` names the entries of the official tables it is worked out from, and how: one entry, the closest one, or a mix. `app/reference.txt.gz` holds those tables as a whole. `recalculate()` in `app/reference.py` turns the two into the numbers, so a new release of a table only needs to be read (`app/releases.py`) and calculated again. `app/nutrition_tables.txt` says which entry each table has for a food. With another table chosen, `put_first()` in `app/tables.py` puts its numbers over ours when the table is read into memory; no file changes. An update is written to `databases/waiting` in the data folder, compared, and only used after somebody agrees; the one before is kept to go back to. `app/data.py` decides which files count, and everything that reads a data file asks it.

## Going out

These are the only places that contact another machine: `app/download.py` and `app/browser.py` for links, `app/ai.py`, and `app/mail.py`. Each asks `is_outside()` or `check_host()` first, which refuse everything outside the own network when `OFFLINE` is set. If you add another, do the same; `tests/test_offline.py` listens for connections while it uses the site.

## Mail and links that let somebody in

Nothing is sent until an admin sets up a mail server. Invitations and links for a new password are random tokens of which only a hash is kept (`links` table). They work once. The address in such mail comes from the setting `site_url`, never from the request, so nobody can have a link sent that leads to another site. Asking for a new password always gets the same answer, whether or not the account exists. The password of the mail server, the secret for Microsoft 365 and the AI key (`SECRETS` in `app/db.py`) are never sent to a browser and left out of backups.

Whoever manages a household can make invitations too. They hold the number of the household and of the person who made them, and only work while that person could still make them (`_still_stands()` in `app/accounts.py`).

Exchange Online doesn't take a password from programs. With `mail_method` set to `microsoft`, `app/mail.py` gets a key for an app that an admin registered, and hands the finished message to Microsoft Graph.

## Backups

`make_backup()` in `app/manage.py` copies the whole database. `app/backups.py` makes a `part.json` with chosen areas; its functions `_recipes()`, `_names()` and so on read with the rights of a `Ctx`, so a part never has more than its maker can see. The same functions read the database inside a backup of everything, so that parts can be taken out of either. Putting back is a job, like those in `app/tools.py`. A recipe is recognized by its title and the moment it was added, never by its number, because that can be another recipe's by now. If you add a column that people fill in, add it there too.

## Standard names

Each ingredient line becomes an amount, a unit and the rest. `Vocab.food_for()` in `app/vocab.py` finds which *food* the rest is, such as chicken thighs. A food can point to a *tag*, such as chicken. Lists use foods; tags and filters use tags.

The dictionary starts from `app/vocab_seed.txt` and `app/tag_seed.txt`, and then lives in the database. When an admin changes a name, `catch_up()` in `app/upkeep.py` applies it to the recipes it can matter to. To give sites that already run more foods, add them to `app/vocab_seed.txt` with one more `+` in front than the last ones have and raise `VERSION` in `app/vocab.py`.

## A new version

Raise `VERSION` in `app/__init__.py`, the two image tags in `docker-compose.yml` and the one in `README.md` (Without internet), and write what changed at the top of `app/changes.md`. Settings, About shows both.

Every push to `main` makes GitHub build both images, for amd64 and arm64, and publish them as `latest` (`.github/workflows/docker-publish.yml`). `docker-compose.release.yml` uses those. So what is on `main` is what people get with `docker compose pull`.

## The interface

| File in `app/static/js` | What it does |
|---|---|
| `app.js` | Starts everything, draws the menus, lists the pages |
| `router.js` | Turns an address into a page, remembers scroll positions, asks before unsaved changes are lost |
| `api.js` | Talks to the server. Holds who is signed in, and small things kept in the browser |
| `dom.js` | `h('div.card', ...)` makes elements. Text is always added as text, never as HTML |
| `widgets.js` | Dialogs, menus, messages, switches, text boxes with suggestions |
| `actions.js` | Things you do with recipes from several pages: shop, plan, share, tag |
| `theme.js` | Light or dark, and the pattern behind the pages, before anything is drawn, so that it doesn't flash |
| `format.js` | Dates, times, sizes and numbers in words |
| `units.js` | Fractions, scaling, US and metric, times in steps |
| `remote.js` | A page in the browser container, shown so that a person can click in it |
| `label.js`, `nutrition.js` | The Nutrition Facts label, and changing its numbers |
| `substitutes.js` | Substitutes on a recipe page, and what each ingredient adds |
| `share.js` | Downloading and mailing |
| `sharewith.js` | The dialog for sharing a collection |
| `improve.js` | What AI suggests for a recipe, and its earlier versions |
| `progress.js`, `timers.js` | What is checked off while cooking, and kitchen timers |
| `pages/` | One file for each part of the site |

`app/static/app.css` starts with the colors and sizes. Dark mode and the patterns behind the pages only change those. `app/static/sw.js` keeps copies for offline use; the server fills in its list of files.

A page is a function that draws into the element it is given and may return a cleanup function. The comment at the top of `router.js` has the details.

## Where to change things

| To | Change |
|---|---|
| Add a food or spelling | Settings, Standard names. For every site: `app/vocab_seed.txt`, below a heading with the new version, such as `## Produce @6` |
| Support another recipe-card plugin | `LAYOUTS` in `app/page.py` |
| Read headings in another language | `_INGREDIENTS`, `_METHOD` and `_NOTES` in `app/page.py` |
| Read another app's export | `app/apps.py` |
| Add or correct a substitute | Settings, Substitutes. For every site: `app/substitutes_seed.txt` |
| Read another kind of file | A reader in `open_file()` in `app/files.py` that gives `Line`s |
| Name a source | `app/sources.txt` |
| Correct a food's nutrition, cup or piece weight | `app/nutrition_seed.txt`, then raise `VERSION` in `app/upkeep.py` |
| Recognize another dish | `app/dish_seed.txt` |
| Add a mail service to the list | `SERVICES` in `app/static/js/pages/mail.js` |
| Count something else that recipes can miss | `GAPS` in `app/recipes.py`, its causes in `app/gaps.py`, and its name in `app/static/js/pages/browse.js` and `gaps.js` |
| Add or change a pattern behind the pages | `docs/make_patterns.py` draws them, `app/static/app.css` near the top shows them, and `PREFERENCES` in `app/manage.py` and `settings.js` have the names |
| Have another thing checked each night | `find_problems()` in `app/care.py` |
| Correct something that sites often get wrong | `app/sense.py` |
| Add another AI service | `_ASK`, `DEFAULT_URL` and `TIMEOUT` in `app/ai.py`, and `PROVIDERS` in `app/static/js/pages/settings.js` |
| Add a column | The table in `SCHEMA`, and a line in `NEW_COLUMNS`, both in `app/db.py` |
| Add a page | A function in `app/static/js/pages`, and a line in `ROUTES` in `app/static/js/app.js` |
| Change colors | The first section of `app/static/app.css` |

After changing an address, run `python docs/make_api.py`.

## Tests

| File | Covers |
|---|---|
| `tests/test_names.py` | Reading ingredient lines and standard names |
| `tests/test_api.py` | Every feature, through the API |
| `tests/test_photos.py` | Photos, author, date, and databases from an older version |
| `tests/test_hundred.py` | A hundred recipes from pages in twenty formats, duplicates, details, and 590 ingredient lines |
| `tests/test_real_pages.py` | Small copies of what real sites do: notes, groups, amounts only on the page, other languages |
| `tests/test_accounts.py` | People, invitations, forgotten passwords, and mail with a mail server of its own |
| `tests/test_documents.py` | Downloads in every format, changing nutrition, following links |
| `tests/test_corners.py` | Refusals, odd files, and services that misbehave |
| `tests/test_foods.py` | Tags for every ingredient, cooking styles, unclear steps, nutrition |
| `tests/test_estimates.py` | How close estimated nutrition is, what it can't know, and sites whose own numbers can't be right |
| `tests/test_diets.py` | Diets that a site claims and the ingredients contradict |
| `tests/test_kitchen.py` | Pantry amounts, collections, calendar ideas, suggestions while typing |
| `tests/test_access.py` | Sites that refuse, and the browser container's program with a real browser |
| `tests/test_extension.py` | The extension, in a real Chrome |
| `tests/test_apps.py` | Exports of other apps, many files at once |
| `tests/test_files.py` | PDFs, documents and photos: whole, broken, scanned, tilted, locked, misnamed |
| `tests/test_substitutes.py` | The list of substitutes, their amounts and nutrition, and that they show nowhere else |
| `tests/test_reference.py` | The official food tables, reading a release, and that our table follows from them |
| `tests/test_databases.py` | The sources, which table comes first, updates from a file, and going back |
| `tests/test_remote_ui.py` | Opening a page of a difficult site inside Ladle, and answering it there |
| `tests/test_households.py` | Who sees what, switching, managing, searching by household |
| `tests/test_sharing.py` | Shared collections: every person, kind of recipe and way of sharing |
| `tests/test_security.py` | Who can reach which address, thousands of nonsense requests, sessions, limits, and text, pages and files that are made to do harm |
| `tests/test_gaps.py` | Why something is missing, and filling it in |
| `tests/test_sense.py` | What can't be right: servings, doubled lists, units, and the food for an amount |
| `tests/test_rebuild.py` | The full rebuild: everything comes back, and one broken recipe or a full disk does no harm |
| `tests/test_intruder.py` | Somebody with an account who tries every address on what is private |
| `tests/test_care.py` | The nightly check, and what is thrown away |
| `tests/test_workers.py` | Several things at once: the numbers, that no site is hurried, restarts, stopping |
| `tests/test_steps.py` | The ingredients below each step |
| `tests/test_combinations.py` | Features together: out in every format and back in, tags and foods with one name, filters combined |
| `tests/test_offline.py` | That nothing is contacted unless somebody asks for it |
| `tests/test_tools.py` | Jobs over all recipes, AI suggestions, earlier versions, what is missing |
| `tests/test_backups.py` | Backups of everything and of a part, filters, and putting them back |
| `tests/test_regressions.py` | Bugs that were found, so they can't come back. Random input. Many people at once |
| `tests/test_ui.py` | The interface in Chrome, on a server of its own: every page, six widths, light and dark |
| `tests/test_ui_odd.py` | The same for what nobody plans for: two people at once, pressing twice, offline |
| `tests/test_ui_more.py` | The same for collections, typing, nutrition, pantry, files and tools |
| `tests/test_ui_pattern.py` | The pattern behind the pages: choosing one, and the contrast of every text color on each of them |
| `tests/test_ui_sharing.py` | The same for sharing, filling in gaps, and looking after the site |
| `tests/test_about.py` | The page Settings, About, and that its version is the newest one in `app/changes.md` |
| `tests/test_documented.py` | That everything has an explanation and `docs/API.md` is current |
| `tests/units.test.mjs` | Amounts, temperatures and times in the interface |

`tests/conftest.py` has the shared parts, including a small web server that stands in for recipe sites and AI services. `tests/untested.py` finds code that no test runs. `tests/real_sites.py` tries the import on more than a thousand saved pages of real sites, which you download yourself; run it after changing anything about importing.
