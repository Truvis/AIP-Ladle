# How Ladle fits together

One Python program serves everything: the API, the pictures and the interface. Data is one SQLite file and a folder of pictures. There is no build step: the files in `app/static` are what the browser gets.

```text
browser ── app/static (HTML, CSS, JavaScript)
   │  JSON
   ▼
app/web.py        reads requests, checks who is asking, turns errors into answers
   │
   ├─ app/recipes.py     who may see what, search, saving, pictures
   ├─ app/importing.py   addresses for importing ─┬─ app/download.py     gets pages, safely
   │                                              ├─ app/importer.py     finds the recipe in a page
   │                                              ├─ app/dishes.py       course, cuisine and method from the name
   │                                              └─ app/ai.py           asks a model, if it is on
   ├─ app/batch.py       many links at once, in the background, with the same steps
   ├─ app/duplicates.py  finds recipes that are already here
   ├─ app/kitchen.py     calendar, shopping lists, pantry, collections
   └─ app/manage.py      accounts, settings, standard names, backups
             │
             ├─ app/ingredients.py   "1 1/2 lb chicken thighs" to amount, unit and food; adding up
             ├─ app/vocab.py         the dictionary of standard names
             ├─ app/images.py        shrinking and storing pictures
             ├─ app/auth.py          passwords, sessions, limiting guesses
             └─ app/db.py            tables, settings, changes between versions
```

`app/main.py` puts these together and starts the hourly upkeep. `app/restore.py` puts a backup back.

## A request

1. A function is connected to an address with `@route("/api/...", "POST", "user")` in `app/web.py`. It gets one argument, `ctx`, with the person, what was sent, and the database.
2. It returns a dict, which is sent as JSON, or raises `Fail("A sentence for the person", 404)`.
3. **Changes hold the database's write lock from start to finish**, so two people changing the same thing can't trip over each other. Functions that wait for something slow, such as another website, are marked `slow=True` and call `ctx.lock()` themselves when they start changing things.
4. Everything is undone if the function fails halfway.

**Privacy.** Every query that returns recipes includes `visible(ctx)` from `app/recipes.py`. If you write a new query, include it too. Private recipes are hidden from admins as well.

## An import

1. `app/download.py` gets the page. Before connecting it checks that the address is public, and it checks again at the moment of connecting and after every redirect.
2. `app/importer.py` tries its readers in order: published data (JSON-LD), microdata, recipe-scrapers, known recipe cards, headings and lists. Each one only fills in what is still missing. AI comes last, if it is on.
3. It also collects the photos in the main part of the page. `_copy_pictures()` in `app/importing.py` downloads them, and drops small ones and second copies of the same photo.
4. `preview()` adds standard tags: ingredients from the dictionary, and course and cuisine from the site's own labels or, without those, from `app/dish_seed.txt`. Diet tags only ever come from the site. It also looks for the same recipe with `find()` in `app/duplicates.py`. The person checks everything in the form, and only then is it saved.

Several links go into the `import_queue` table instead. `app/batch.py` reads up to four at a time, waits between pages of one site, tries again when a site is busy, and goes on after a restart. Complete recipes are saved without a check.

Photos that aren't kept are removed by the upkeep after a day.

## Standard names

Each ingredient line becomes an amount, a unit and the rest. `Vocab.food_for()` in `app/vocab.py` finds which *food* the rest is, such as chicken thighs. A food can point to a *tag*, such as chicken. Lists use foods; tags and filters use tags.

The dictionary starts from `app/vocab_seed.txt` and `app/tag_seed.txt`, and then lives in the database. When an admin changes a name, `refresh()` in `app/vocab.py` applies it to every recipe. To give sites that already run more foods, add them to `app/vocab_seed.txt` with a `+` in front and raise `VERSION` in `app/vocab.py`.

## The interface

| File in `app/static/js` | What it does |
|---|---|
| `app.js` | Starts everything, draws the menus, lists the pages |
| `router.js` | Turns an address into a page, remembers scroll positions, asks before unsaved changes are lost |
| `api.js` | Talks to the server. Holds who is signed in, and small things kept in the browser |
| `dom.js` | `h('div.card', ...)` makes elements. Text is always added as text, never as HTML |
| `widgets.js` | Dialogs, menus, messages, switches, text boxes with suggestions |
| `actions.js` | Things you do with recipes from several pages: shop, plan, share, tag |
| `units.js` | Fractions, scaling, US and metric, times in steps |
| `progress.js`, `timers.js` | What is checked off while cooking, and kitchen timers |
| `pages/` | One file for each part of the site |

`app/static/app.css` starts with the colors and sizes. Dark mode only changes those. `app/static/sw.js` keeps copies for offline use; the server fills in its list of files.

A page is a function that draws into the element it is given and may return a cleanup function. The comment at the top of `router.js` has the details.

## Where to change things

| To | Change |
|---|---|
| Add a food or spelling | Settings, Standard names. For every new site: `app/vocab_seed.txt` |
| Support another recipe-card plugin | `LAYOUTS` in `app/importer.py` |
| Recognize another dish | `app/dish_seed.txt` |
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
| `tests/test_hundred.py` | A hundred recipes from pages in twenty formats, duplicates, details, and 575 ingredient lines |
| `tests/test_corners.py` | Refusals, odd files, and services that misbehave |
| `tests/test_regressions.py` | Bugs that were found, so they can't come back. Random input. Many people at once |
| `tests/test_ui.py` | The interface in Chrome, on a server of its own: every page, six widths, light and dark |
| `tests/test_documented.py` | That everything has an explanation and `docs/API.md` is current |
| `tests/units.test.mjs` | Amounts, temperatures and times in the interface |

`tests/conftest.py` has the shared parts, including a small web server that stands in for recipe sites and AI services. `tests/untested.py` finds code that no test runs.
