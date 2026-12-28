# Ladle

A recipe site you host yourself. It runs in one Docker container and keeps everything in one data folder. The interface, fonts, dictionary and photo reader are all inside the image.

## Start it

You need Docker with Compose. The first build downloads the base image and packages; after that nothing is downloaded.

```sh
docker compose up -d --build
```

Open `http://<your-server>:8080` and create the first account straight away. It becomes the admin.

To change a setting, copy `.env.example` to `.env`, edit it, and run the command again.

| Setting | Default | What it does |
|---|---|---|
| `PORT` | 8080 | Where the site listens on your server |
| `TZ` | America/New_York | Decides when the nightly backup runs and what "today" is on the server |
| `KEEP_BACKUPS` | 7 | How many nightly backups to keep. 0 turns them off |
| `MAX_UPLOAD_MB` | 20 | The largest photo or file |
| `TRUST_PROXY` | false | Set to true behind a reverse proxy, see HTTPS below |
| `ALLOW_PRIVATE_URLS` | false | Lets the importer open links on your own network |
| `SITE_NAME` | | Sets the name here instead of in the app |
| `AI_PROVIDER`, `AI_URL`, `AI_MODEL`, `AI_KEY` | | Set up AI here instead of in the app |
| `DATA_DIR` | /data | Only for running without Docker |

Anything set here can't be changed in the app.

## What connects to the internet

- **Recipe links you paste.** The server opens that page and copies its picture.
- **AI, if an admin turns it on.** With local Ollama it stays on your network. With OpenAI, Claude or another service, the recipe's text or photo is sent there.

There is nothing else: no analytics, update checks or outside fonts. The browser is also told to refuse anything from another address.

## Adding recipes

| Way | Use it for |
|---|---|
| Link | Most sites. Paste one to check it first, or up to 1,000 to add them all in the background. The other photos on the page are offered too, so you can pick the ones you want. |
| Bookmark button (Settings) | Sites that block servers or need you to sign in. It sends the page you are looking at. |
| Text | Emails, documents, or a page's source code. |
| Photo | Cookbook pages and printed cards, read on your server. Handwriting needs AI. |
| File | A saved web page, or recipes in schema.org JSON. |

A link is read in this order, and each step fills gaps left by the one before: published recipe data, older page markup, site-specific readers (`recipe-scrapers`), known recipe-card layouts, headings and lists, then AI if it is on.

The source link, site, author and dates are kept with the recipe, together with what the site says about it: its rating, category, cuisine, labels, equipment and video. They are shown at the bottom of the page, below the ingredients and method.

Before saving, Ladle looks whether the recipe is already here, by its link and by its name and ingredients. **Settings, Look for duplicates** checks the whole library.

## Standard names

`app/vocab_seed.txt` and `app/tag_seed.txt` are loaded the first time the app starts. After that, change names under **Settings, Standard names**. Existing recipes are updated when you do. "Not recognized" lists ingredients the dictionary doesn't know yet.

## Who can see and do what

| | Visitor | Member | Admin |
|---|---|---|---|
| Read public recipes | yes, can be switched off | yes | yes |
| Read "Members" recipes | no | yes | yes |
| Read "Only me" recipes | no | only their own | only their own |
| Add recipes, rate, plan, shop | no | yes | yes |
| Change a recipe | no | their own | any they can see |

People in the same household share the calendar, shopping lists and pantry. Anyone who can open the server's data folder can read everything in it, private recipes included.

## AI (optional)

For a local model:

```sh
docker compose --profile ai up -d
docker compose exec ollama ollama pull gemma3:4b
```

Then choose **Settings, Site and AI, Local (Ollama)** and press Check connection. For OpenAI, Claude, LM Studio or another compatible service, choose it there and add the key. A key saved in the app is stored unencrypted in the data folder and left out of backups. You can set it in `.env` instead.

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

Download a backup from Settings first. Then replace the files and run `docker compose up -d --build`. Data stays in the `ladle-data` volume, and an older database is brought up to date when the app starts.

## Trying and testing it without Docker

```sh
pip install -r requirements.txt -r requirements-dev.txt
python tests/demo.py            # sample recipes at http://localhost:9000, sign in as demo / demo-pass
python -m pytest                # the browser tests need Chrome
node tests/units.test.mjs
LADLE_UNTESTED=1 python -m pytest   # also lists every line no test ran
```

## Changing the code

`docs/ARCHITECTURE.md` explains how the parts fit together and where to make common changes. `docs/API.md` lists every address. `docs/PLAN.md` has the research and the reasons behind the design.

Fonts: DM Sans and Source Sans 3, under the SIL Open Font License (see `app/static/fonts`).
