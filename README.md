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
| `MAIL_METHOD`, `MS_TENANT`, `MS_CLIENT_ID`, `MS_CLIENT_SECRET` | | For Exchange Online: set `MAIL_METHOD=microsoft` and the three values of the app, see Mail with Microsoft 365 below. `MAIL_FROM` is the mailbox |
| `BROWSER_WINDOW` | on | `off` runs the browser container without a window. That saves some memory, and more sites refuse it |
| `SITE_URL` | | The address people open, for links in mail, such as https://recipes.example.com |
| `DATA_DIR` | /data | Only for running without Docker |

Anything set here can't be changed in the app.

## What connects to the internet

- **Recipe links you paste.** The server, or its browser container, opens that page and copies its picture. The browser also loads what the page itself asks for, like any browser.
- **AI, if an admin turns it on.** With local Ollama it stays on your network. With OpenAI, Claude or another service, the recipe's text or photo is sent there. The list of models is asked for when an admin opens Settings, Site and AI.

- **Your mail server, or Microsoft 365, if an admin sets one up.** Only when somebody mails something, is invited, or asks for a new password.

There is nothing else: no analytics, update checks or outside fonts. The browser is also told to refuse anything from another address, and `tests/test_offline.py` checks all of this.

### Without internet

Everything except opening links works on a network without internet: the photo and PDF readers, nutrition, substitutes, fonts and the dictionary are part of the image.

Put `OFFLINE=true` in `.env` to be certain. Links are then refused, the browser container isn't used, and AI and mail only go to servers on your own network. The interface leaves out what can't be done.

Only the first build needs a connection. To run Ladle on a machine that has none, build it on another one and carry it over:

```sh
# on a computer with internet
docker compose build ladle
docker save ladle:1.13.1 | gzip > ladle-image.tar.gz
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
2. The browser container. It is a real Chromium with an ordinary window, on a screen that exists only in memory. It runs the page's scripts and waits for "checking your browser" to finish. A site that was opened this way is asked this way first for the next day. It takes about 1 GB of disk and a few hundred MB of memory. To do without it, put `BROWSER_URL=off` in `.env` and start with `docker compose up -d --build ladle`.
3. **The same browser, with you at it.** Some sites ask whether somebody is a person. **Open the page here** shows you the page inside Ladle. Click, hold, drag and type in it, and the recipe is read as soon as it shows. For a list of links, **Open them here** goes through the sites one after another, and tries the other links of a site again once it knows you.
4. **Your own browser**, if a site refuses even then. The bookmark button sends the page you are looking at, with nothing to install. The Ladle extension for Chrome, Edge or Brave does the same for a whole list. Both are under **Add recipe** and **Settings**.

The browser keeps your cookies apart from those of others, also after a restart, so you usually answer a site only once. They are in a volume of their own, `ladle-browser`. That includes sites you signed in to there, so treat it like the data folder. **Settings, You, Make them forget me** throws yours away.

**Why do sites refuse?** Mostly for one of three reasons. A plain request is recognized by how it connects, whatever it says about itself. A browser without a window ("headless") is recognized by what it leaves out, which is why this one has a window. And some sites go by the address a request comes from, or insist on a person; no setting changes that.

Ladle doesn't solve puzzles for you, hide that a page is opened by a program, or get past paywalls. So a site that looks for a program still finds one, and then it takes you.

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

- **Settings, Households**: everybody can start one. Whoever starts it is its manager.
- **Managers** name the household, add people who have an account here by their user name or email address, **invite new people** by email or with a link, take people out, and can make others managers too. Somebody they invite gets an account without any rights over the rest of the site. An admin can switch inviting off for managers, under **Settings, Site and AI, Access**.
- **Site admins** can do all that for every household, under **Settings, People**, without being in it. They still don't see its recipes, calendar or lists.
- With more than one, the menu shows which you are in, and switches. The calendar, lists and pantry are those of that one. Recipes of all your households are always in the list.
- **Who can see it**, on a recipe, for a selection or for a whole import, has your households as a choice. Everybody in the household can then edit the recipe. Deleting it, or changing who sees it, is for whoever added it.
- The **Household** filter shows the recipes of one household, or only the public ones.
- Leaving a household takes its recipes out of sight. Those you added for it stay with it.

## The pattern behind the pages

The pages are white with a little green, and have a faint pattern of herbs. Under **Settings, You, Preferences** everybody chooses their own: herbs, checks like a tablecloth, kitchen tiles, or plain white as it was before, and how strongly it shows. The cooking view and printed recipes stay plain, because those are for reading from a distance and for paper.

## Sharing collections

Make a collection, open it, and press **Share**.

- **With a person.** Type their user name or email address. Ladle doesn't list the people of the site to anybody, so you need to know it.
- **With a household.** Everybody in it gets the collection, also people who join later. You can choose your own households from a list. For another one, find somebody who lives there, and choose the household instead of the person.
- **With a link.** Anyone who has it can read the recipes, without an account. Switch it off and it stops working at once.

Each person or household can look, or also add and take out recipes. Nobody can change or delete a recipe because it was shared with them; they can save a copy of their own.

**Private recipes** in a collection can be read by those you share it with, as long as they are in it. That only goes for your own. When somebody else adds a private one of theirs, it is theirs to pass on, and the dialog says how many of those others don't see. Whoever a collection was shared with can take it off their list.

## Downloading and mailing

**Download** in the menu of a recipe gives a PDF, Word file, web page, text, Markdown, or data for another recipe app. Select several recipes, open a collection, or go to **Settings, Download as a book** for one file with a cover and a list of contents.

**Email** sends recipes in the message itself, with a PDF or Word file if you like. Everybody gets a message of their own, and replies go to the address under your own settings. Shopping lists can be mailed too. One person can send up to 200 messages a day.

An admin sets this up under **Settings, Site and AI, Email**, and tries it with **Send a test**. Any server that speaks SMTP works, and the usual ones can be picked from a list. Gmail, iCloud, Yahoo and others need an app password, which you make in your account there. Fill in the address of the site too, so that links in mail lead to the right place.

Personal Outlook.com and Hotmail addresses can't be used to send: Microsoft no longer takes a password for them, not even an app password.

### Mail with Microsoft 365

At the end of December 2026, Exchange Online stops taking passwords from programs, unless an admin there allows it again. So choose **Microsoft 365 or Exchange Online** instead, for which Ladle signs in as an app:

1. In [Microsoft Entra](https://entra.microsoft.com), under App registrations, make a new registration. Copy the directory (tenant) ID and the application (client) ID.
2. Under API permissions, add Microsoft Graph, **Application permissions**, `Mail.Send`, and press **Grant admin consent**.
3. Under Certificates & secrets, make a client secret and copy its **Value**. It expires after the time you choose, so note when.
4. Fill in the three in Ladle, with the address of the mailbox to send from. A shared mailbox works.

With that permission the app can send from every mailbox in the organization. To limit it to one, an Exchange admin leaves out step 2 and gives the app the role `Application Mail.Send` for that mailbox, with [RBAC for Applications](https://learn.microsoft.com/exchange/permissions-exo/application-rbac).

One message can be about 2 MB with attachments this way. A relay connector also works, as **Microsoft 365, relay without a password** in the list, if your server has a fixed address.

## People

Under **Settings, People**, for admins:

- **Invite** somebody by email, or copy a link and pass it on yourself. They choose their own name and password. An invitation works once, for a week. You choose what they can do: member, household manager or site admin.
- **Add a person** yourself, with a password they can change.
- Change someone's name, user name, email address, households or rights, sign them out everywhere, or switch the account off.
- **Link for a new password**, when mail isn't set up. When it is, people can use **Forgot your password?** themselves.
- Delete an account, and choose who gets the recipes that others can see. Private ones are deleted with it, and those for a household stay there.

## Tools

Under **Settings, Tools**, for admins. It starts with a list of what could be better, such as recipes without servings. **Look** opens those recipes, and **Fill in what is missing** gets what their pages have and then has AI go over the rest, if it is on.

**Why, and what helps** says what caused it, for each recipe, and has the button that fixes that cause:

| What it says | What happened | What to do |
|---|---|---|
| Their page hasn’t been opened since they were added | An older version of Ladle added them, and read less from a page than this one | **Read … pages again** |
| The site turned Ladle away | It only lets people in | **Open the page here**, and answer what the site asks |
| The page couldn’t be opened | It was removed, or the site is gone | Type it in, or let AI estimate it |
| Their page doesn’t say | Many blogs leave out servings and times | Type it in. Ladle suggests a number from the steps or the amount of food |
| It isn’t known how many they serve | So the nutrition can't be divided | Fill in the servings, and the nutrition follows |
| Nothing is known about some of the foods | The food tables don't have them | Fill in what 100 g contains, once for all recipes |
| A step names a mixture, and the list doesn’t say what is in it | "Add the sauce", without a heading "Sauce" | Put the heading in, or let AI write the step out |
| One serving would have over 1,400 calories | The site counts a whole cake as one serving | Say how many it serves |
| The site gave no numbers | The nutrition was added up from the ingredients | Nothing. That is fine as it is |

| Tool | What it does |
|---|---|
| Read everything again | Applies newer tags, names, nutrition and hints to everything you have. This also happens by itself after an update that needs it |
| Fill gaps from the web | Gets what is missing, such as notes, a photo or nutrition, from each recipe's own page. Each page is read once, unless you ask for it again. Afterwards **Which ones, and why** lists the pages that didn't work; those that ask for a person can be opened there |
| Let AI go over everything | Goes through all recipes, fills gaps and writes unclear steps out in full. Changes with a warning, such as a new number, always wait for your approval |
| Put back from a backup | Started under Settings, Backup |

The version from before every change is kept, up to 20 for each recipe, under **Earlier versions** on its page.

### Looking after the site

This happens by itself. Every hour Ladle throws away what has run out: old sign-ins, links, unused pictures. Every night it also makes a backup and **opens it again to see whether it works**, looks for damage in the database and for lost pictures, gives back unused space, and checks that the disk isn't nearly full. An older backup is only removed once the new one has proved good.

**Settings, Tools, Looking after the site** shows when that was last done and what it found. When something is wrong, admins see it there and next to Settings in the menu, and get a mail if **Mail admins when something is wrong** is on.

What is left for you:

- **Once a month**, `docker compose build --pull && docker compose up -d`. That brings the security updates of the system and of Chromium, which Ladle can't get by itself.
- **Now and then**, copy a backup to another machine.

## Standard names

`app/vocab_seed.txt` and `app/tag_seed.txt` are loaded the first time the app starts. After that, change names under **Settings, Standard names**. Existing recipes are updated when you do. **To check** lists foods that were learned from recipes, to approve one by one or all at once, and words in which no food was found.

## Who can see and do what

| | Visitor | Member | Site admin |
|---|---|---|---|
| Read public recipes | yes, can be switched off | yes | yes |
| Read "Members" recipes | no | yes | yes |
| Read recipes of a household | no | of those they are in | of those they are in |
| Read "Only me" recipes | no | only their own | only their own |
| Add recipes, rate, plan, shop | no | yes | yes |
| Change a recipe | no | their own, and those of their households | any they can see |
| Delete a recipe, share it, choose who sees it | no | their own | any they can see |
| Add, invite and take out people of a household | no | if they manage it | every household |
| Settings, accounts, backups | no | no | yes |

A collection that was shared with somebody lets them read the recipes in it, and nothing more: see Sharing collections.

The AI and web tools leave recipes alone that the admin who starts them can't see. Anyone who can open the server's data folder can read everything in it, private recipes included.

## AI (optional)

For a local model:

```sh
docker compose --profile ai up -d
docker compose exec ollama ollama pull gemma3:4b
```

Then choose **Settings, Site and AI, Local (Ollama)**, and pick a model from the list. For OpenAI, Claude, LM Studio or another compatible service, choose it there and add the key; the models it offers are then listed. **Another one…** takes a name that isn't in the list. A key saved in the app is stored unencrypted in the data folder and left out of backups, and so are the password of the mail server and the client secret for Microsoft 365. You can set it in `.env` instead.

## HTTPS

Over plain `http://`, browsers don't allow offline use, installing the site as an app, or keeping the screen on while cooking. Put a reverse proxy such as Caddy in front to get those, and always do so if the site can be reached from the internet. Set `TRUST_PROXY=true` when you do. For example, in a Caddyfile:

```
recipes.example.com {
  reverse_proxy localhost:8080
}
```

## Security

What Ladle does by itself:

- Passwords are stored as scrypt hashes, and sign-ins, links and extension keys as hashes too. Wrong passwords are limited, for each account and for each address. A new password signs out every device and browser extension.
- Each request is checked on the server, whatever the interface shows. Somebody who may not see a recipe gets the same answer as for one that doesn't exist.
- The browser is told to run nothing but Ladle's own files. What a recipe page or file contains is shown as text, never as code.
- Links are only opened when they lead to the public internet, which is checked again at the moment of connecting, so a link can't be used to look around your home network.
- Files and pictures are opened with limits on size and on what they unpack to. PDFs are read by a program of its own.
- Both containers run without rights of the system, on a read-only disk. The browser container has no access to your data.

What is up to you:

- **Use HTTPS** if anybody opens the site from outside your home, see above. Without it, passwords can be read on the way.
- **Switch off reading without an account** under **Settings, Site and AI, Access**, if the recipes aren't for everybody who finds the address.
- **Keep the data folder and its backups to yourself.** Whoever has them can read everything.
- **Update once a month**, see Looking after the site.

## Backups

Everything about them is under **Settings, Backup**, for admins.

- **Everything**: one file with recipes, pictures, accounts, households and settings. Without pictures it is many times smaller.
- **A part**: recipes, collections, the calendar with lists and pantry, standard names, or settings, in any combination. The recipes can be those of one household, collection, course, cuisine or ingredient, or added since a day. For any other filter, search in the recipe list and press **Back up these**.
- **Put something back** takes either kind of file while the site is running. It adds what is gone, and leaves what is there alone unless you ask to replace it. So a recipe that was deleted yesterday can be taken out of last night's backup.
- **Each night** one of everything is made in `/data/backups`, and seven are kept. You can download them there, and leave the pictures out. They sit on the same disk as the site, so copy one elsewhere now and then.

A part only has what the admin who makes it can see. Private recipes of others, and the calendars of households you aren't in, are only in a backup of everything. So are accounts.

To put back all of it, stop the site first. Pictures that are on the disk stay, so a backup without them loses none on the same machine. On a new one, **Fill in from the original pages** gets those of recipes from the web again.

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
