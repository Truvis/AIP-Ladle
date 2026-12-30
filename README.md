# Ladle

A recipe site you host yourself. It keeps everything in one data folder. The interface, fonts, dictionary, nutrition values and photo reader are all inside the image. A second, optional container holds a real browser, for recipe sites that refuse a plain request.

## Start it

You need Docker with Compose. The first build downloads the base image and packages, including Chromium; after that nothing is downloaded.

```sh
docker compose up -d --build
```

Or use the images that GitHub builds, without building anything yourself:

```sh
docker compose -f docker-compose.release.yml up -d
```

Both start two containers: Ladle, and the browser for sites that refuse. Starting only the Ladle image with `docker run` leaves the browser out, and those sites then can't be opened.

Open `http://<your-server>:8080` and create the first account straight away. It becomes the admin.

To change a setting, copy `.env.example` to `.env`, edit it, and run the command again.

| Setting | Default | What it does |
|---|---|---|
| `PORT` | 8080 | Where the site listens on your server |
| `TZ` | America/New_York | Decides when the nightly backup runs and what "today" is on the server |
| `KEEP_BACKUPS` | 7 | How many nightly backups to keep. 0 turns them off |
| `MAX_UPLOAD_MB` | 20 | The largest photo or file |
| `MAX_IMPORT_MB` | 2000 | The largest export of another recipe app |
| `BROWSER_URL` | http://browser:3000 | Where the browser container is. `off` does without it |
| `TRUST_PROXY` | false | Set to true behind a reverse proxy, see HTTPS below |
| `OFFLINE` | false | Set to true to never contact anything outside your own network, see Without internet below |
| `ALLOW_PRIVATE_URLS` | false | Lets the importer open links on your own network |
| `SITE_NAME` | | Sets the name here instead of in the app |
| `AI_PROVIDER`, `AI_URL`, `AI_MODEL`, `AI_KEY` | | Set up AI here instead of in the app |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM` | | Set up the mail server here instead of in the app. `SMTP_SECURITY` is `starttls`, `ssl` or `none` |
| `SITE_URL` | | The address people open, for links in mail, such as https://recipes.example.com |
| `DATA_DIR` | /data | Only for running without Docker |

Anything set here can't be changed in the app.

## What connects to the internet

- **Recipe links you paste.** The server, or its browser container, opens that page and copies its picture. The browser also loads what the page itself asks for, like any browser.
- **AI, if an admin turns it on.** With local Ollama it stays on your network. With OpenAI, Claude or another service, the recipe's text or photo is sent there.

- **Your mail server, if an admin sets one up.** Only when somebody mails something, is invited, or asks for a new password.

There is nothing else: no analytics, update checks or outside fonts. The browser is also told to refuse anything from another address, and `tests/test_offline.py` checks all of this.

### Without internet

Everything except opening links works on a network without internet: the photo and PDF readers, nutrition, substitutes, fonts and the dictionary are part of the image.

Put `OFFLINE=true` in `.env` to be certain. Links are then refused, the browser container isn't used, and AI and mail only go to servers on your own network. The interface leaves out what can't be done.

Only the first build needs a connection. To run Ladle on a machine that has none, build it on another one and carry it over:

```sh
# on a computer with internet
docker compose build ladle
docker save ladle:1.8.1 | gzip > ladle-image.tar.gz
# on the server, in the folder with docker-compose.yml and an .env with OFFLINE=true
docker load < ladle-image.tar.gz
docker compose up -d --no-build ladle
```

## Adding recipes

| Way | Use it for |
|---|---|
| Links | Paste one to check it first, or up to 5,000 to add them all in the background. Complete recipes are saved by themselves; the ones that need a look are listed. |
| Extension or bookmark button | Sites that ask for a person, or need you to sign in. See below. |
| Text | Emails, or a page's source code. |
| Photos | Cookbook pages and printed cards, read on your server. On a phone, **Take a photo** opens the camera, and more photos after the first are the next pages. Handwriting needs AI. |
| Documents | PDF, also scanned ones, Word (.docx), LibreOffice (.odt), RTF, e-books (.epub), e-mails and text. A document with several recipes is split up. |
| Other files | Saved web pages, and exports of Paprika, Mealie, Tandoor, Nextcloud Cookbook, Mela, Recipe Keeper and Plan to Eat, or a CSV. Several at once, also in a zip. |

Everything that is added in the background goes on after a restart, and nothing is left out silently: each link and file ends up as added, already here, please check, or not added with the reason.

### Photos and documents

Ladle straightens a photo, takes out shadows, and tells columns apart, so that ingredients beside the method don't get mixed up with it. What helps most is holding the camera straight above the page in good light. Letters are recognized by Tesseract and often have small mistakes, so compare the amounts.

- **A cookbook** as PDF, Word file or e-book is cut at the titles of its recipes, and each gets the photo next to it. Page numbers and running titles are left out.
- **A web page printed to PDF** works, but adding its link gives a cleaner result.
- **These can't be read**, and Ladle says what to do instead: PDFs with a password, Word files from before 2007 (.doc), Pages, Excel and PowerPoint files, and protected e-books.
- **iPhone photos (HEIC)** are turned into JPEG by the phone when you add them there. From a computer, save them as JPEG first.

### Sites that refuse

A link is tried in four ways:

1. A request that looks like the one Chrome or Safari sends.
2. The browser container. It is a real Chromium that runs the page's scripts and waits for "checking your browser" to finish. It takes about 1 GB of disk and a few hundred MB of memory. To do without it, put `BROWSER_URL=off` in `.env` and start with `docker compose up -d --build ladle`.
3. **The same browser, with you at it.** Some sites ask whether somebody is a person. **Open the page here** shows you the page inside Ladle. Click and type in it, and the recipe is read as soon as it shows. The browser keeps your cookies apart from those of others, so the site usually lets the next link through by itself. They are gone when the container restarts.
4. **Your own browser.** Some sites also turn away the address of a server. Those links wait in the list, and the Ladle extension for Chrome, Edge or Brave opens them in your browser, where you are a normal visitor, and sends the pages to Ladle. If a site shows a puzzle, the extension brings that tab forward for you. Download it under **Add recipe** or **Settings**; the steps are shown there. The bookmark button does the same for one page, in any browser.

Ladle doesn't solve puzzles for you, hide that a page is opened by a program, or get past paywalls.

**"This site refuses plain requests, and the browser container that could open it isn't running"** means that only the first way was possible. Look at **Settings → About → Browser for difficult sites**, and at `docker compose ps`. The container is called `ladle-browser`.

Chromium runs without its own sandbox here, because Docker doesn't allow that one by default. The container around it has no access to your data, no extra rights, a read-only disk, and refuses addresses on your own network.

### How a page is read

A link is read in this order, and each step fills gaps left by the one before: published recipe data, older page markup, site-specific readers (`recipe-scrapers`), known recipe-card layouts, headings and lists (in about 25 languages), then AI if it is on.

What sites publish as data often leaves things out, so the page itself is always read as well: for the **notes**, the groups ("For the sauce"), and for amounts, times and servings that the data lacks.

**A page that only points to the recipe** ("Get the recipe at ...", a pin on Pinterest) is followed to the page that has it. A round-up of many recipes shows them as a list to choose from. When it isn't clear which link is meant, AI decides if it is on.

You can measure this yourself on more than a thousand saved pages of real sites: see `tests/real_sites.py`.

The source link, site, author and dates are kept with the recipe, together with what the site says about it: its rating, category, cuisine, labels, equipment and video. They are shown at the bottom of the page, below the ingredients and method.

Before saving, Ladle looks whether the recipe is already here, by its link and by its name and ingredients. **Settings, Look for duplicates** checks the whole library.

## Tags, unclear steps and nutrition

- **Every ingredient gets a tag**, and so does the way of cooking (baked, grilled, simmered and so on), which is read from the steps. An ingredient the dictionary doesn't know is learned and tagged too, and listed under **Settings, Standard names, To check**. Staples such as salt and oil are tagged and can be searched for, but aren't shown among the main tags.
- **A recipe page shows the recipe**, without guesses or remarks. Below a step are the amounts of what it uses, and the part of the notes it points to, but only where the recipe itself makes that certain: "mix the sauce ingredients" shows them if the list has a heading "Sauce". AI can put such headings on, see Tools.
- **Nutrition** comes from the site when it has any. Otherwise it is added up from the ingredients, by what is in the recipe and how much, with a table of what 100 g of each food contains and what a cup or one of it weighs. The values are from the official food tables of seven countries, which are in the image. Most foods have an entry of their own; the others use the closest one or a mix of several, and say so. It is a guide, not something to rely on for a medical diet. Recipes can be filtered and sorted by protein, fiber, calories and the rest.
- **Changing nutrition.** Under **Settings, Nutrition** an admin can look up every food, see where its values are from, and change them for all recipes. For one recipe, **Edit nutrition** in its menu chooses between the site's numbers, those from the ingredients, and your own. If AI is on, it looks up foods that the table doesn't have. Answers that can't be true, such as more than 100 g of fat in 100 g, are thrown away.
- **What each ingredient adds** stands next to the label, in the section Nutrition under the recipe.

## Substitutes

Press the arrows next to an ingredient. You see what can be used instead, in the amount this recipe needs, what to look out for, and what it does to the calories. Pick one, and the list, the steps, the cooking view and the Nutrition Facts change.

A substitute is never part of the recipe. What you pick is kept in your browser only, and isn't used for tags, shopping lists or downloads.

**Searching with substitutes.** Tick **Also where it works as a substitute** under Ingredients to find recipes in which rice, say, could take the place of something else. Each says what it would replace. If only such recipes exist, the list offers to show them.

The list has about 2,150 substitutes for 810 foods. Under **Settings, Substitutes** each says what stands behind it: charts of university extension services and test kitchens, how many of the published recipes that were read name the two as alternatives, or that it is usual practice where neither says anything. Notes such as "gluten free" are about the ingredient in general: with an allergy, read the package. An admin can change, add and remove them under **Settings, Substitutes**.

## The databases

**Settings, Databases** shows what is in the dictionary, the food tables and the list of substitutes, with every source, its edition and its terms.

**Which nutrition table comes first** is a choice there, with a note on each:

| Table | Foods in it | What to know |
|---|---|---|
| Widest coverage (default) | 28,664 | The U.S. table where it has the food, the others for what it hasn't, and what the others agree on where the U.S. value is far off |
| United States | 8,789 | The largest. No longer updated |
| United States, newest first | 364 | The newest laboratory tests, and the table above for everything else |
| United Kingdom | 2,851 | British meat, cheese, baking, Indian ingredients. Older way of measuring fiber |
| Australia | 1,588 | Recent, mostly laboratory tests |
| Canada | 5,993 | More than half has the same numbers as the U.S. table |
| France | 3,484 | Cheese, bread, cured meat, fish. Updated in 2025 |

A food that a table hasn't got keeps the value of the default, so every ingredient still counts. German, Japanese and U.S. survey entries only fill gaps. In a test with 2,808 published recipes, another table changed the calories of a typical recipe by about 1%, and those of up to 4 in 100 recipes by more than 10%. For a single food it can matter more: under **Settings, Nutrition, Change** you see what every table says about it, and can take the values of one.

An update comes from a file, so it works without internet too:

- **Food tables.** Download a newer release on any computer, and choose the file. It can be Foundation Foods, SR Legacy or FNDDS from USDA FoodData Central (JSON or CSV), CIQUAL, the British CoFID or the Australian “Nutrient profiles” (Excel), or the Canadian Nutrient File (zip). Ladle works out every food again from the same entries, and shows what would change before you say yes.
- **Everything.** `ladle-databases.zip`, saved on the same page of another Ladle, or the download of a newer Ladle.

What you changed yourself stays. **Go back** returns to what was there before.

## Households

The people in a household share a calendar, shopping lists and a pantry, and can have recipes that only they see. Somebody can be in several, such as their own and that of their parents.

- **Settings, Households**: everybody can start one, and add people who have an account here by their user name or email address. Whoever starts it is its manager, and can make others that too.
- With more than one, the menu shows which you are in, and switches. The calendar, lists and pantry are those of that one. Recipes of all your households are always in the list.
- **Who can see it**, on a recipe, for a selection or for a whole import, has your households as a choice. Everybody in the household can then edit the recipe. Deleting it, or changing who sees it, is for whoever added it.
- The **Household** filter shows the recipes of one household, or only the public ones.
- Leaving a household takes its recipes out of sight. Those you added for it stay with it.

## Downloading and mailing

**Download** in the menu of a recipe gives a PDF, Word file, web page, text, Markdown, or data for another recipe app. Select several recipes, open a collection, or go to **Settings, Download as a book** for one file with a cover and a list of contents.

**Email** sends recipes in the message itself, with a PDF or Word file if you like. Everybody gets a message of their own, and replies go to the address under your own settings. Shopping lists can be mailed too. One person can send up to 200 messages a day.

An admin sets up the mail server under **Settings, Site and AI, Email**, and tries it with **Send a test**. Any server that speaks SMTP works. Gmail, Outlook and iCloud need an app password, which you make in your account there. Fill in the address of the site too, so that links in mail lead to the right place.

## People

Under **Settings, People**, for admins:

- **Invite** somebody by email, or copy a link and pass it on yourself. They choose their own name and password. An invitation works once, for a week.
- **Add a person** yourself, with a password they can change.
- Change someone's name, user name, email address, households or rights, sign them out everywhere, or switch the account off.
- **Link for a new password**, when mail isn't set up. When it is, people can use **Forgot your password?** themselves.
- Delete an account, and choose who gets the recipes that others can see. Private ones are deleted with it, and those for a household stay there.

## Tools

Under **Settings, Tools**, for admins:

| Tool | What it does |
|---|---|
| Read everything again | Applies newer tags, names, nutrition and hints to everything you have. This also happens by itself after an update that needs it |
| Fill gaps from the web | Gets what is missing, such as notes, a photo or nutrition, from each recipe's own page. Run it once after updating to 1.4: older versions didn't read notes |
| Let AI go over everything | Goes through all recipes, fills gaps and writes unclear steps out in full. Changes with a warning, such as a new number, always wait for your approval |
| Check for damage | Looks for damage in the database and for missing pictures |

The version from before every change is kept, up to 20 for each recipe, under **Earlier versions** on its page.

## Standard names

`app/vocab_seed.txt` and `app/tag_seed.txt` are loaded the first time the app starts. After that, change names under **Settings, Standard names**. Existing recipes are updated when you do. "Not recognized" lists ingredients the dictionary doesn't know yet.

## Who can see and do what

| | Visitor | Member | Admin |
|---|---|---|---|
| Read public recipes | yes, can be switched off | yes | yes |
| Read "Members" recipes | no | yes | yes |
| Read recipes of a household | no | of those they are in | of those they are in |
| Read "Only me" recipes | no | only their own | only their own |
| Add recipes, rate, plan, shop | no | yes | yes |
| Change a recipe | no | their own, and those of their households | any they can see |
| Delete a recipe, share it, choose who sees it | no | their own | any they can see |

The AI and web tools leave recipes alone that the admin who starts them can't see. Anyone who can open the server's data folder can read everything in it, private recipes included.

## AI (optional)

For a local model:

```sh
docker compose --profile ai up -d
docker compose exec ollama ollama pull gemma3:4b
```

Then choose **Settings, Site and AI, Local (Ollama)** and press Check connection. For OpenAI, Claude, LM Studio or another compatible service, choose it there and add the key. A key saved in the app is stored unencrypted in the data folder and left out of backups, and so is the password of the mail server. You can set it in `.env` instead.

## HTTPS

Over plain `http://`, browsers don't allow offline use, installing the site as an app, or keeping the screen on while cooking. Put a reverse proxy such as Caddy in front to get those, and always do so if the site can be reached from the internet. Set `TRUST_PROXY=true` when you do. For example, in a Caddyfile:

```
recipes.example.com {
  reverse_proxy localhost:8080
}
```

## Backups

One is made each night in `/data/backups`, and seven are kept. Admins can download one from Settings. These sit on the same disk as the site, so copy one elsewhere now and then.

```sh
# copy them out
docker compose cp ladle:/data/backups ./backups
# put one back
docker compose stop ladle
docker compose run --rm ladle python -m app.restore /data/backups/ladle-2026-01-31.zip
docker compose start ladle
```

## Updating

Download a backup from Settings first. Then replace the files and run `docker compose up -d --build`. Data stays in the `ladle-data` volume, and an older database is brought up to date when the app starts. **Settings, About** shows which version is running and what changed in it. Ladle never looks for a new version by itself.

## Trying and testing it without Docker

```sh
pip install -r requirements.txt -r requirements-dev.txt
python tests/demo.py            # sample recipes at http://localhost:9000, sign in as demo / demo-pass
python -m pytest                # the browser tests need Chrome, run from the project's folder
node tests/units.test.mjs
LADLE_UNTESTED=1 python -m pytest   # also lists every line no test ran
```

## Changing the code

`docs/ARCHITECTURE.md` explains how the parts fit together and where to make common changes. `docs/API.md` lists every address. `docs/PLAN.md` has the research and the reasons behind the design.

Fonts: DM Sans and Source Sans 3, under the SIL Open Font License (see `app/static/fonts`).

## Copyright and contact

© 2026 TRUValue Information Security, [truvis.thornton@truv.is](mailto:truvis.thornton@truv.is).

- Code: <https://github.com/Truvis/AIP-Ladle>
- Bugs: [open an issue](https://github.com/Truvis/AIP-Ladle/issues). "Copy details" under Settings, About gives what to send along.
