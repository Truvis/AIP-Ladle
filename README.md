# Ladle

A recipe site you host yourself, for a family or a few households. Paste a link, a photo or a PDF, and it becomes a clean recipe with tags, nutrition and amounts under each step. Plan meals, make shopping lists, and share collections with people who have an account or a link.

Everything it needs is in its Docker image, and everything you add is in one data folder. A second, optional container holds a real browser, for recipe sites that refuse a plain request. Nothing is sent anywhere unless you ask for it.

## Quick start

You need Docker with Compose, about 3 GB of disk, and 1 GB of free memory. It runs on PCs and servers (amd64) and on a 64-bit Raspberry Pi (arm64).

### 1. Start it

**With Dockhand, Portainer, Dockge or something like it:** make a new stack called `ladle`, paste the compose file, paste the settings as its environment variables, and deploy.

**On the command line:** put the two in an empty folder as `docker-compose.yml` and `.env`, and run `docker compose up -d`.

The compose file:

```yaml
# Ladle, ready to paste into Dockhand, Portainer, or a file called docker-compose.yml. It needs nothing else beside it.
# Every ${...} is a setting with its default. Change one in the environment of the stack, not here.
services:
  ladle:
    image: ghcr.io/truvis/aip-ladle:latest
    build: https://github.com/Truvis/AIP-Ladle.git#main # only used when the image can't be downloaded
    container_name: ladle
    restart: unless-stopped
    ports:
      - "${PORT:-8080}:8000"
    volumes:
      - ladle-data:/data
    environment:
      TZ: ${TZ:-America/New_York}
      TRUST_PROXY: ${TRUST_PROXY:-false}
      KEEP_BACKUPS: ${KEEP_BACKUPS:-7}
      MAX_UPLOAD_MB: ${MAX_UPLOAD_MB:-20}
      MAX_IMPORT_MB: ${MAX_IMPORT_MB:-2000}
      # How many pages are read at the same time. auto: what the processor and memory are good for
      WORKERS: ${WORKERS:-auto}
      # The browser below. BROWSER_URL=off is to do without it.
      BROWSER_URL: ${BROWSER_URL:-http://browser:3000}
      ALLOW_PRIVATE_URLS: ${ALLOW_PRIVATE_URLS:-false}
      # true: never contact anything outside your own network. See "Without internet" in the README.
      OFFLINE: ${OFFLINE:-false}
      # Optional. Anything set here is locked in the Settings page.
      SITE_NAME: ${SITE_NAME:-}
      AI_PROVIDER: ${AI_PROVIDER:-}
      AI_URL: ${AI_URL:-}
      AI_MODEL: ${AI_MODEL:-}
      AI_KEY: ${AI_KEY:-}
      MAIL_METHOD: ${MAIL_METHOD:-}
      SMTP_HOST: ${SMTP_HOST:-}
      SMTP_PORT: ${SMTP_PORT:-}
      SMTP_SECURITY: ${SMTP_SECURITY:-}
      SMTP_USER: ${SMTP_USER:-}
      SMTP_PASSWORD: ${SMTP_PASSWORD:-}
      MS_TENANT: ${MS_TENANT:-}
      MS_CLIENT_ID: ${MS_CLIENT_ID:-}
      MS_CLIENT_SECRET: ${MS_CLIENT_SECRET:-}
      MAIL_FROM: ${MAIL_FROM:-}
      SITE_URL: ${SITE_URL:-}
    # It can write to its data and to /tmp, can't run anything from there, and has none of the rights that root would have
    read_only: true
    tmpfs:
      - /tmp:noexec,nosuid,nodev
    pids_limit: 300
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]

  # A real browser with a window on a screen in memory, for recipe sites that refuse a plain request. It has no access to Ladle's
  # data and isn't reachable from outside. To do without it, see "Sites that refuse" in the README.
  browser:
    image: ghcr.io/truvis/aip-ladle-browser:latest
    build: https://github.com/Truvis/AIP-Ladle.git#main:browser
    container_name: ladle-browser
    restart: unless-stopped
    environment:
      TZ: ${TZ:-America/New_York}
      ALLOW_PRIVATE_URLS: ${ALLOW_PRIVATE_URLS:-false}
      # off: run it "headless". That saves some memory, and more sites refuse it.
      WINDOW: ${BROWSER_WINDOW:-on}
      TABS: ${BROWSER_TABS:-auto}
    # What sites want remembered, such as that you answered them, so that a restart doesn't undo it
    volumes:
      - ladle-browser:/state
    init: true
    read_only: true
    tmpfs:
      - /tmp
    mem_limit: 2g
    pids_limit: 500
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]

  # Optional local AI. It only starts with COMPOSE_PROFILES=ai among the settings.
  # Then download a model once:  docker exec ladle-ollama ollama pull gemma3:4b
  ollama:
    image: ollama/ollama:latest
    container_name: ladle-ollama
    profiles: [ai]
    restart: unless-stopped
    volumes:
      - ollama-data:/root/.ollama

volumes:
  ladle-data:
  ladle-browser:
  ollama-data:
```

The settings. All of them are optional, so this can also be left out. `PORT` and `TZ` are the two to look at:

```sh
# Settings for Ladle. Every line is optional. Remove the # in front of one to use it.

# Where the site listens on your server: http://<your-server>:8080
PORT=8080
# Your time zone, for the nightly backup and for what "today" is
TZ=America/New_York
# true only when a reverse proxy with HTTPS (Caddy, Traefik, Nginx) sits in front
TRUST_PROXY=false
# The address people open, for the links in mail
# SITE_URL=https://recipes.example.com

# How many nightly backups to keep. 0 turns them off.
KEEP_BACKUPS=7
# The largest photo or file, and the largest export of another recipe app, in MB
MAX_UPLOAD_MB=20
MAX_IMPORT_MB=2000
# How many pages are read at the same time. auto: what the processor and memory are good for
WORKERS=auto

# true: never contact anything outside your own network
OFFLINE=false
# true: also import from recipe sites on your own network
ALLOW_PRIVATE_URLS=false

# The browser for sites that refuse a plain request. BROWSER_URL=off does without it, BROWSER_WINDOW=off saves some memory.
# BROWSER_URL=off
# BROWSER_WINDOW=off
# BROWSER_TABS=auto

# From here on, everything can also be set in the app, under Settings. What is set here can't be changed there.
# SITE_NAME=Our Kitchen

# AI with imports. AI_PROVIDER is ollama, openai or anthropic. COMPOSE_PROFILES=ai also starts Ollama beside Ladle.
# COMPOSE_PROFILES=ai
# AI_PROVIDER=ollama
# AI_URL=http://ollama:11434
# AI_MODEL=gemma3:4b
# AI_KEY=

# A mail server. SMTP_SECURITY is starttls, ssl or none.
# MAIL_FROM=recipes@example.com
# SMTP_HOST=smtp.example.com
# SMTP_PORT=587
# SMTP_SECURITY=starttls
# SMTP_USER=
# SMTP_PASSWORD=

# Or Exchange Online (Microsoft 365), which doesn't take a password from programs
# MAIL_METHOD=microsoft
# MS_TENANT=
# MS_CLIENT_ID=
# MS_CLIENT_SECRET=
```

- **The images** are made by GitHub from this repository. If they can't be downloaded (`denied`), Docker builds them from the same repository instead. That takes a few minutes, because it downloads Chromium.
- **Do you have Ladle already?** Docker names the data after the stack or folder. Run `docker volume ls`: with `aip-ladle_ladle-data` in that list, call the new stack `aip-ladle`, or it starts empty. First stop the old one with `docker compose down`, **without** `-v`, because two containers can't both be called `ladle`.
- **From a copy of this repository:** `git clone https://github.com/Truvis/AIP-Ladle.git && cd AIP-Ladle && docker compose up -d --build`

### 2. Create your account

Open `http://<your-server>:8080` **straight away**. The first account becomes the admin, whoever makes it.

### 3. Set it up

Everything is in the app, under **Settings**. Only the first two matter on the first day.

| | Where | What to decide |
|---|---|---|
| 1 | **Site and AI, Access** | Whether people can read public recipes without signing in. This is **on** at first. Switch it off if the site can be reached from outside. Creating an account without an invitation is off |
| 2 | **Site and AI, Site** | The name of the site |
| 3 | **You** | US or metric amounts, light or dark, the background, and who sees your new recipes |
| 4 | **People** | **Invite** your family. Without mail you get a link to pass on |
| 5 | **Households** | One calendar, shopping list and pantry for each. You have one already; add more for other homes |
| 6 | **Site and AI, Email** | A mail server, for invitations, forgotten passwords and mailing recipes. Gmail, Microsoft 365 and others are in a list. See [Downloading and mailing](#downloading-and-mailing) |
| 7 | **Site and AI, AI help with imports** | Optional. Ollama on your own computer, or OpenAI or Claude with a key. See [AI](#ai-optional) |
| 8 | **Tools, Maintenance** | Press **Run maintenance now** once. It makes the first backup, and says whether anything is wrong |

Then press **Add recipe** and paste a link, or up to 5,000 at once. Coming from Paprika, Mealie, Tandoor or another app? Choose its export under **Photos and files**.

### 4. Change the port, or anything else about the server

Change it in the environment of the stack, for example `PORT=1111`, and deploy the stack again. On the command line, change `.env` and run `docker compose up -d`. What each setting does is under [Settings for the server](#settings-for-the-server).

### 5. Reach it from outside

Put it behind a reverse proxy with HTTPS, and set `TRUST_PROXY=true`. HTTPS is also what lets a phone install the site as an app and keep its screen on while you cook. See [HTTPS](#https) for an example.

### Everyday commands

Run these in the folder with `docker-compose.yml`.

| To | Run |
|---|---|
| See whether it is running | `docker compose ps` |
| Read what went wrong | `docker compose logs --tail 100 ladle` |
| Stop it, and start it again | `docker compose stop`, `docker compose start` |
| Update, when you cloned it | `git pull && docker compose up -d --build` |
| Update, with the images from GitHub | `docker compose pull && docker compose up -d`, or **Pull** and **Deploy** in Dockhand or Portainer |
| Copy the backups out | `docker compose cp ladle:/data/backups ./backups` |

**Never run `docker compose down -v`.** The `-v` deletes your recipes.

### If something doesn't work

| What you see | What it is |
|---|---|
| `port is already allocated` | Something else uses 8080. Put another `PORT` in `.env` |
| The page doesn't open from another device | A firewall on the server, or `localhost` in the address. Use the address of the server |
| "This site refuses plain requests, and the browser container … isn't running" | Only the Ladle container was started. Run `docker compose up -d`, and look at **Settings, About, Browser for difficult sites** |
| The site is empty after you moved or renamed its folder | Docker Compose names the data after the folder. Give it the old name back, or put a [backup](#backups) back |
| The admin forgot the password, and mail isn't set up | See [A lost admin password](#a-lost-admin-password) |
| Steps, servings or nutrition are missing | **Settings, Tools, Why, and how to fix it** says why, for each recipe |

Still stuck? [Open an issue](https://github.com/Truvis/AIP-Ladle/issues), with what **Settings, About, Copy details** gives.

## What is in this page

- **Setting up:** [Settings for the server](#settings-for-the-server) · [What connects to the internet](#what-connects-to-the-internet) · [HTTPS](#https) · [AI](#ai-optional) · [Security](#security)
- **Using it:** [Adding recipes](#adding-recipes) · [Tags, steps and nutrition](#tags-unclear-steps-and-nutrition) · [Substitutes](#substitutes) · [Sharing collections](#sharing-collections) · [Downloading and mailing](#downloading-and-mailing) · [The pattern behind the pages](#the-pattern-behind-the-pages)
- **People:** [Households](#households) · [People](#people) · [Who can see and do what](#who-can-see-and-do-what)
- **Looking after it:** [Tools](#tools) · [Backups](#backups) · [Updating](#updating) · [The databases](#the-databases) · [Standard names](#standard-names)
- **Changing the code:** [How it is tested](#how-it-is-tested) · [Trying it without Docker](#trying-and-testing-it-without-docker) · [How it is built](#changing-the-code)

## Settings for the server

These go in the environment of the stack, or in `.env` next to `docker-compose.yml`. Every one is optional. After a change, deploy the stack again, or run `docker compose up -d`.

Two containers start: Ladle, and the browser for sites that refuse a plain request. Starting only the Ladle image with `docker run` leaves the browser out, and those sites then can't be opened.

| Setting | Default | What it does |
|---|---|---|
| `PORT` | 8080 | Where the site listens on your server |
| `TZ` | America/New_York | Decides when the nightly backup runs and what "today" is on the server |
| `KEEP_BACKUPS` | 7 | How many nightly backups to keep. 0 turns them off |
| `MAX_UPLOAD_MB` | 20 | The largest photo or file |
| `MAX_IMPORT_MB` | 2000 | The largest export of another recipe app |
| `WORKERS` | auto | How many pages are read at the same time in the background, see [Several at a time](#several-at-a-time). Leave it on `auto` |
| `BROWSER_URL` | http://browser:3000 | Where the browser container is. `off` does without it |
| `TRUST_PROXY` | false | Set to true behind a reverse proxy, see HTTPS below |
| `OFFLINE` | false | Set to true to never contact anything outside your own network, see Without internet below |
| `ALLOW_PRIVATE_URLS` | false | Lets the importer open links on your own network |
| `SITE_NAME` | | Sets the name here instead of in the app |
| `AI_PROVIDER`, `AI_URL`, `AI_MODEL`, `AI_KEY` | | Set up AI here instead of in the app |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY`, `SMTP_USER`, `SMTP_PASSWORD`, `MAIL_FROM` | | Set up the mail server here instead of in the app. `SMTP_SECURITY` is `starttls`, `ssl` or `none` |
| `MAIL_METHOD`, `MS_TENANT`, `MS_CLIENT_ID`, `MS_CLIENT_SECRET` | | For Exchange Online: set `MAIL_METHOD=microsoft` and the three values of the app, see Mail with Microsoft 365 below. `MAIL_FROM` is the mailbox |
| `BROWSER_TABS` | auto | How many pages the browser container has open at the same time, 1 to 4. Each takes up to 400 MB of memory |
| `BROWSER_WINDOW` | on | `off` runs the browser container without a window. That saves some memory, and more sites refuse it |
| `COMPOSE_PROFILES` | | `ai` also starts Ollama beside Ladle, for AI on your own computer |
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
docker save ladle:1.17.0 | gzip > ladle-image.tar.gz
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
3. **The same browser, with you at it.** Some sites ask whether somebody is a person. **Open in Ladle** shows you the page inside Ladle. Click, hold, drag and type in it, and the recipe is read as soon as it shows. For a list of links, **Open them here** goes through the sites one after another, and tries the other links of a site again once it knows you.
4. **Your own browser**, if a site refuses even then. The bookmark button sends the page you are looking at, with nothing to install. The Ladle extension for Chrome, Edge or Brave does the same for a whole list. Both are under **Add recipe** and **Settings**.

The browser keeps your cookies apart from those of others, also after a restart, so you usually answer a site only once. They are in a volume of their own, `ladle-browser`. That includes sites you signed in to there, so treat it like the data folder. **Settings, My account, Website cookies, Delete these cookies** throws yours away.

**Why do sites refuse?** Mostly for one of three reasons. A plain request is recognized by how it connects, whatever it says about itself. A browser without a window ("headless") is recognized by what it leaves out, which is why this one has a window. And some sites go by the address a request comes from, or insist on a person; no setting changes that.

Ladle doesn't solve puzzles for you, hide that a page is opened by a program, or get past paywalls. So a site that looks for a program still finds one, and then it takes you.

**"This site refuses plain requests, and the browser container that could open it isn't running"** means that only the first way was possible. Look at **Settings → About → Browser for difficult sites**, and at `docker compose ps`. The container is called `ladle-browser`.

Chromium runs without its own sandbox here, because Docker doesn't allow that one by default. The container around it has no access to your data, no extra rights, a read-only disk, and refuses addresses on your own network.

### How a page is read

A link is read in this order, and each step fills gaps left by the one before: published recipe data, older page markup, site-specific readers (`recipe-scrapers`), known recipe-card layouts, headings and lists (in about 25 languages), then AI if it is on.

What sites publish as data often leaves things out, so the page itself is always read as well: for the **notes**, the groups ("For the sauce"), and for amounts, times and servings that the data lacks.

**A page that only points to the recipe** ("Get the recipe at ...", a pin on Pinterest) is followed to the page that has it. A round-up of many recipes shows them as a list to choose from. When it isn't clear which link is meant, AI decides if it is on.

For 1.14.0 this was checked with 1,170 saved pages of 664 recipe sites, compared with what is known to be right. With `recipe-scrapers`, which the Docker image has, 1,168 of them were read, and all but one of those had the right ingredients and steps, give or take a few words. Without it, 1,154 were read, and about fifty were incomplete. Those are saved pages: a site that changes, or that refuses programs, can still fail, see [Sites that refuse](#sites-that-refuse). You can measure it yourself with `tests/real_sites.py`.

The source link, site, author and dates are kept with the recipe, together with what the site says about it: its rating, category, cuisine, labels, equipment and video. They are shown at the bottom of the page, below the ingredients and method.

Before saving, Ladle looks whether the recipe is already here, by its link and by its name and ingredients. **Settings, Look for duplicates** checks the whole library.

## Tags, unclear steps and nutrition

- **Every ingredient gets a tag**, and so does the way of cooking (baked, grilled, simmered and so on), which is read from the steps. An ingredient the dictionary doesn't know is learned and tagged too, and listed under **Settings, Standard names, To check**. Staples such as salt and oil are tagged and can be searched for, but aren't shown among the main tags.
- **Course and cuisine** come from the site when it gives them, and otherwise from the name of the dish and what goes in. What a dish is goes with what the site says: a smoothie that it calls breakfast is a drink too, and "American", which many sites put on everything, doesn't keep a pad thai from being Thai.
- **The way of cooking** is the main one. Melting butter in the microwave, searing meat for the slow cooker and a last minute under the broiler don't count.
- **Diets** are never guessed. They only come from the site, and one that can't be right is left off: "vegan" with three eggs, or "gluten-free" with wheat flour. The recipe says so under Tags. That is no promise that the others are right: with an allergy, read the ingredients.
- **Made of plants.** Vegan cheese, sausage, butter, milk and the like have tags of their own, so a search without cheese finds the recipes with vegan cheese.
- **How good is it?** In a list of 600 names of recipes that weren't used for making the rules, about 15 got a course that was plainly wrong. Of 125 cuisines that Ladle added to 920 real recipes, one or two were doubtful. You can change every tag, and a tag that you take off stays off.
- **A recipe page shows the recipe**, without guesses or remarks. Below a step are the amounts of what it uses, and the part of the notes it points to, but only where the recipe itself makes that certain: "mix the sauce ingredients" shows them if the list has a heading "Sauce". AI can put such headings on, see Tools.
- **Nutrition** comes from the site when it has any. Otherwise it is an estimate: the ingredients are added up, with a table of what 100 g of each food contains and what a cup or one of it weighs. The values are from the official food tables of seven countries, which are in the image. They are for the food in general, not for a brand. Most foods have an entry of their own; the others use the closest one or a mix of several, and say so. Recipes can be filtered and sorted by protein, fiber, calories and the rest.
- **How sure the numbers are** is on the page:
  - An estimate says between what numbers the calories probably are. Ingredients that are weighed make that range smaller than "2 onions" do.
  - When something that matters can't be counted, such as "1 recipe pizza dough", there are no numbers. The page says what is missing and how to write it down.
  - When a recipe doesn't say how many it serves, the label is for the whole recipe, and the page asks for the servings. Only when its own words say it, such as "divide among 4 bowls", or it has 4 pork chops, is one serving worked out from that.
  - Salt to taste and toppings without an amount are left out, and named below the label.
  - Recipe sites mostly have their numbers estimated by a program too. When one says less than half or more than twice what the ingredients add up to, the page warns you, and one press uses the ingredients instead. Numbers that can't be true, such as 2 calories for a slice of bread, aren't used.
- **What the steps say counts too**: most of the oil for deep-frying stays in the pan, salt in the pasta water stays in the water, and alcohol cooks off as in USDA's table of retention factors. Vitamins and minerals aren't shown.
- **How close is it?** In a test with 505 recipes of real sites, the middle one of the estimates was 2% above its site. Two in three were within 20%, and 93 in 100 within half or twice as many. For comparison, the label of a package may be off by 20% in the US. The large differences were mostly other servings or a mistake of the site. It is a guide, not something to rely on for a medical diet.
- **Changing nutrition.** Under **Settings, Nutrition** an admin can look up every food, see where its values are from, and change them for all recipes. For one recipe, **Edit nutrition** in its menu chooses between the site's numbers, those from the ingredients, and your own. If AI is on, it looks up foods that the table doesn't have. Answers that can't be true, such as more than 100 g of fat in 100 g, are thrown away.
- **What each ingredient adds** stands next to the label, in the section Nutrition under the recipe.

## Substitutes

Press the arrows next to an ingredient. You see what can be used instead, in the amount this recipe needs, what to look out for, and what it does to the calories. Pick one, and the list, the steps, the cooking view and the Nutrition Facts change.

A substitute is never part of the recipe. What you pick is kept in your browser only, and isn't used for tags, shopping lists or downloads.

**Searching with substitutes.** Tick **Also where it works as a substitute** under Ingredients to find recipes in which rice, say, could take the place of something else. Each says what it would replace. If only such recipes exist, the list offers to show them.

The list has about 2,150 substitutes for 810 foods. Under **Settings, Substitutes** each says what stands behind it: charts of university extension services and test kitchens, how many of the published recipes that were read name the two as alternatives, or that it is usual practice where neither says anything. Notes such as "gluten free" are about the ingredient in general: with an allergy, read the package. An admin can change, add and remove them under **Settings, Substitutes**.

## The databases

**Settings, Food tables** shows what is in the dictionary, the food tables and the list of substitutes, with every source, its edition and its terms.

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

The pages are white with a little green, and have the faint grain of a wood table. Under **Settings, My account, Preferences** everybody chooses their own: wood, scattered herbs, checks like a tablecloth, or plain white as it was before, and how strongly it shows. The cooking view and printed recipes stay plain, because those are for reading from a distance and for paper.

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

### A lost admin password

Another admin can make a link for a new one, and with mail set up there is **Forgot your password?**. If you have neither, whoever runs the server can set one. Copy all of this at once:

```sh
docker compose exec ladle python -c "
import getpass
from app import auth, db
with db.session() as con:
    user = con.execute('SELECT id FROM users WHERE username=?', (input('User name: '),)).fetchone()
    new = getpass.getpass('New password, at least 8 characters: ')
    if user and len(new) >= 8:
        con.execute('UPDATE users SET password=? WHERE id=?', (auth.hash_password(new), user['id']))
        auth.end_all(con, user['id'])
    print('Done. Sign in with it.' if user and len(new) >= 8 else 'Nothing was changed: check the name and the length.')
"
```

What you type for the password isn't shown. Every device of that account is signed out.

## Tools

Under **Settings, Tools**, for admins. It starts with a list of what could be better, such as recipes without servings. **Show recipes** opens those recipes, and **Fix these automatically** gets what their websites have and then has AI go over the rest, if it is on.

**Why, and how to fix it** says what caused it, for each recipe, and has the button that fixes that cause:

| What it says | What happened | What to do |
|---|---|---|
| Their page hasn’t been opened since they were added | An older version of Ladle added them, and read less from a page than this one | **Open … original pages again** |
| The site turned Ladle away | It only lets people in | **Open in Ladle**, and answer what the site asks |
| The page couldn’t be opened | It was removed, or the site is gone | Type it in, or let AI estimate it |
| Their page doesn’t say | Many blogs leave out servings and times | Type it in. Ladle says what it knows, such as the weight and calories of the whole dish. It only suggests a number when the recipe says it in other words |
| It isn’t known how many they serve | The page has the numbers for the whole recipe | Fill in the servings, and the rest follows |
| It isn’t clear how much goes in of something that matters | "1 recipe pizza dough", or "cheese" | Write down what it weighs |
| The site says less than half, or more than twice, of what the ingredients add up to | The site's program skipped something, or counts other servings | **Use the ingredients** for one or for all, if the servings are right |
| Nothing is known about some of the foods | The food tables don't have them | Fill in what 100 g contains, once for all recipes |
| A step names a mixture, and the list doesn’t say what is in it | "Add the sauce", without a heading "Sauce" | Put the heading in, or let AI write the step out |
| One serving would have over 1,400 calories | The site counts a whole cake as one serving | Say how many it serves |
| The site gave no numbers | The nutrition was added up from the ingredients | Nothing. That is fine as it is |

| Tool | What it does |
|---|---|
| Full rebuild | Works everything out again from the text of each recipe: ingredients, tags, nutrition and hints. It also makes the search index from nothing, makes lost small pictures again, clears loose ends and looks for damage. It makes a backup first, without pictures, which is under **Settings, Backup** afterwards. What people typed stays as it is, and no website is opened. Everybody can go on using the site, and after a restart it goes on where it was. 6,000 recipes take one to three minutes |
| Get missing data from the original websites | The one to use for better data after an update. Gets what is missing, such as notes, a photo or nutrition, from each recipe's own page. It also completes a list that is only half of what the page has, unless somebody changed that list here. Each page is read once. **Open the page of every recipe** reads them all again, which is worth it after an update that reads pages better. Afterwards **Which ones, and why** lists the pages that didn't work; those that ask for a person can be opened there |
| Improve recipes with AI | Goes through all recipes, fills gaps and writes unclear steps out in full. Changes with a warning, such as a new number, always wait for your approval |
| Restore from a backup | Started under Settings, Backup |

#### Several at a time

Long jobs work on several things at once, and Ladle sets the numbers by itself from the processor and the memory that Docker gives it. **Settings, About** shows them.

- **Web pages**, for adding many links and for getting missing data: 4 with one processor, 6 with two, 8 with more. Most of that time is waiting for a site. More than eight gained nothing when it was measured, and made Ladle slow for the people using it.
- **Photos and documents**: one for each processor, because reading those is computing.
- **AI**: 4 with a service on the internet, and 1 with a model on your own computer, which is busy with the first. If a service says that it is too much, Ladle waits and asks again.
- **One site** still gets one page at a time, with a pause of 1.5 seconds, so that it doesn't shut you out. If most of your recipes are from one site, that is what decides how long it takes.

In a test, 250 pages a minute were read this way, where it used to be about 20. Searching stayed at about a tenth of a second meanwhile.

The version from before every change is kept, up to 20 for each recipe, under **Earlier versions** on its page.

### Maintenance

This happens by itself. Every hour Ladle throws away what has run out: old sign-ins, links, unused pictures. Every night it also makes a backup and **opens it again to see whether it works**, looks for damage in the database and for lost pictures, gives back unused space, and checks that the disk isn't nearly full. An older backup is only removed once the new one has proved good.

**Settings, Tools, Maintenance** shows when that was last done and what it found. When something is wrong, admins see it there and next to Settings in the menu, and get a mail if **Mail admins when something is wrong** is on.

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

For a local model, which needs about 4 GB of memory more:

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
- Every page, file and text has a limit on how long and how large it may be to work on, so that none can keep the server busy for hours. Uploads stop while there is still room on the disk for the database and its backup.
- Both containers run without rights of the system, on a read-only disk. The browser container has no access to your data.

### The security reviews

The whole code went through a deep security review for 1.14.0, and through further rounds for 1.15.0, 1.16.0 and 1.17.0. They were done by Claude, an AI, for the project. They are not an audit by an independent company. What was done:

- **Everything that somebody can type, paste, upload or send**, signed in or not: each address of the server, each kind of file, recipe pages, pictures, links, names, searches, mail settings and backups.
- **An intruder with an account.** One person keeps something private in every corner of the site. Then a stranger, somebody of another household, somebody of the same household and another member try every address there is, with every number there is. None of them may see a word of it, and nothing may change. This runs with every change, and new addresses are included by themselves.
- **Nonsense**: thousands of requests to every address, as a guest, a member, a manager and an admin. A refusal is fine, an error on the server is not.
- **Text and pages made to be slow**, for everything that reads text. Each stops at a limit.
- **The rest of the code**: passwords and sessions, what the database is asked, what is written into pages, documents and mails, requests that go out, the browser container, the browser extension, the Docker files and the build on GitHub.

What was found is fixed, and has a test that runs with every change:

| Found | Now |
|---|---|
| Somebody without an account could make the server read a large upload before it refused it | Who isn't signed in is refused before anything is read |
| A page or text built for it could keep the server busy for minutes | Limits on length, on the number of parts and on computing time |
| With IPv6, one home could guess passwords from billions of addresses | A whole home network counts as one address |
| Some IPv6 addresses that carry a home address inside them counted as public | They are taken apart and refused, also in the browser container |
| Uploads could fill the disk until nothing could be saved any more | They stop while there is room left |
| Kinds of picture files that no photo comes as were opened too | Only photos and the usual kinds of pictures are |
| The version could be read without an account | Only who is signed in sees it |
| Two backups at the same moment wrote into one file, which left a damaged one for the rest of the day | Each has a file of its own, and a damaged backup is made again |
| One recipe that couldn't be read stopped the work after an update | It is left as it was and listed, and the others go on |
| Who saved last silently replaced what somebody else had just written in the same recipe | The second one is asked first, and both versions are kept |

Found something yourself? Please write to the address at the end of this page rather than opening a public issue.

What is up to you:

- **Use HTTPS** if anybody opens the site from outside your home, see above. Without it, passwords can be read on the way.
- **Switch off reading without an account** under **Settings, Site and AI, Access**, if the recipes aren't for everybody who finds the address.
- **Keep the data folder and its backups to yourself.** Whoever has them can read everything.
- **Update once a month**, see Maintenance.

## Backups

Everything about them is under **Settings, Backup**, for admins.

- **Everything**: one file with recipes, pictures, accounts, households and settings. Without pictures it is many times smaller.
- **A part**: recipes, collections, the calendar with lists and pantry, standard names, or settings, in any combination. The recipes can be those of one household, collection, course, cuisine or ingredient, or added since a day. For any other filter, search in the recipe list and press **Back up these**.
- **Restore from a backup** takes either kind of file while the site is running. It adds what is missing, and leaves what is there alone unless you ask to replace it. So a recipe that was deleted yesterday can be taken out of last night's backup.
- **Nightly backups**: one of everything is made in `/data/backups`, and seven are kept. You can download them there, and leave the pictures out. They sit on the same disk as the site, so copy one elsewhere now and then.

A part only has what the admin who makes it can see. Private recipes of others, and the calendars of households you aren't in, are only in a backup of everything. So are accounts.

To restore all of it, stop the site first. Pictures that are on the disk stay, so a backup without them loses none on the same machine. On a new one, **Get missing data from the original websites** gets those of recipes from the web again.

```sh
# copy them out
docker compose cp ladle:/data/backups ./backups
# restore one
docker compose stop ladle
docker compose run --rm ladle python -m app.restore /data/backups/ladle-2026-01-31.zip
docker compose start ladle
```

## Updating

1. Download a backup, under **Settings, Backup**.
2. Get the new version, in the same folder as before:
   - cloned: `git pull && docker compose up -d --build`
   - with the images from GitHub: `docker compose pull && docker compose up -d`
   - from a zip: put the new files over the old ones, then `docker compose up -d --build`
3. Open **Settings, About**. It shows the version that is running, and what changed.

Your data stays in the volume `ladle-data`, and an older database is brought up to date when the app starts. After an update that reads recipes better, your recipes are gone over once in the background. That takes a minute or two for a few thousand, and the site can be used meanwhile. Ladle never looks for a new version by itself.

Settings that you have in `.env` stay as they are. If you changed `docker-compose.yml` itself, such as the port, put that in `.env` instead, so an update doesn't undo it.

## How it is tested

There are about 1,260 automatic tests. They run in about 15 minutes, and all of them have to pass before a version is released.

| What | How |
|---|---|
| Every feature in a real browser | More than 130 tests press the buttons in Chrome, on a computer and at the size of a phone: adding, cooking, planning, shopping, sharing, settings |
| Reading recipe pages | Recipes from 664 sites were compared with what is known to be right, and 1,170 saved pages have to give the same result after each change to the reader |
| Files | Exports of other recipe apps, PDF, Word, text, photos, and each kind of backup, there and back again |
| Tags | 920 recipes of real sites and 1,300 other names, one kind of tag at a time |
| Nutrition | Estimates were compared with the numbers that 505 published recipes give |
| A large library | 5,900 recipes, with several people using it during a full rebuild. Nobody got an error, and saving took under a second |
| Two things at once | Three people at random deleting, merging, renaming, restoring and saving during a rebuild, and then a look at whether everything in the database still fits together |
| When the power goes | The server was killed 23 times at random moments of one full rebuild. The database was sound each time, and the rebuild ended by itself |
| What nobody plans for | Pressing Save twice, saving offline, signing out in another window, a recipe that is deleted while somebody changes it, a full disk, a damaged backup |
| Updating | From earlier versions with their data, which has to come out as if it had been added today |
| Who may do what | Each address as a guest, member, manager and admin. See [the security reviews](#the-security-reviews) |

Not covered: sites that change tomorrow, recipes in languages other than English beyond the basics, and phones and browsers other than Chrome. If something goes wrong there, [open an issue](https://github.com/Truvis/AIP-Ladle/issues).

### Trying and testing it without Docker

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
