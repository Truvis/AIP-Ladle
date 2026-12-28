"""Storage: the tables, connections and the site's settings.

Everything is in one SQLite file. How the tables relate:

    households ─< users ─< recipes ─< ingredients >─ foods >─ tags
         │                    ├─< recipe_tags >─────────────── tags
         │                    ├─< images, reviews, favorites
         │                    └─< collection_recipes >─ collections
         ├─< plan          (the calendar)
         ├─< lists ─< list_items
         └─< pantry >─ foods

    aliases: every other way of writing a food or a tag

People in one household share its calendar, shopping lists and pantry. Recipes belong to a person.
"""

import json
import os
import sqlite3
from contextlib import contextmanager

from . import config

# Every statement is safe to run again, so this also adds missing tables when the app is updated.
SCHEMA = """
-- Changes made under Settings. The value is JSON. Anything missing uses DEFAULTS below.
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);

-- ical_token: the secret part of the calendar address, or NULL while that is switched off
CREATE TABLE IF NOT EXISTS households(id INTEGER PRIMARY KEY, name TEXT NOT NULL, ical_token TEXT UNIQUE);

-- password: a scrypt hash (see auth.py). prefs: JSON with visibility, units and theme.
-- active: 0 means the account is kept but can't sign in
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY,
  username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  display_name TEXT NOT NULL,
  password TEXT NOT NULL,
  is_admin INTEGER NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1,
  household_id INTEGER NOT NULL REFERENCES households(id),
  prefs TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);

-- One row for each signed-in device. expires_at is in seconds since 1970.
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires_at INTEGER NOT NULL);

-- The standard tags. kind: ingredient, course, cuisine, diet, method, occasion or other.
-- needs_review: made by a member and not looked at by an admin yet
CREATE TABLE IF NOT EXISTS tags(
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  kind TEXT NOT NULL,
  needs_review INTEGER NOT NULL DEFAULT 0);

-- The standard foods, as they appear on a shopping list. Several share a tag: chicken thighs and chicken
-- breast are both tagged "chicken". Staples such as salt and broth have no tag.
CREATE TABLE IF NOT EXISTS foods(
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  aisle TEXT NOT NULL DEFAULT 'Other',
  tag_id INTEGER REFERENCES tags(id) ON DELETE SET NULL);

-- Every way of writing a food or tag, its own name included. key is the simplified form that text is
-- compared with (see vocab.key); label is how it was typed.
CREATE TABLE IF NOT EXISTS aliases(
  key TEXT NOT NULL,
  scope TEXT NOT NULL CHECK(scope IN ('food','tag')),
  food_id INTEGER REFERENCES foods(id) ON DELETE CASCADE,
  tag_id INTEGER REFERENCES tags(id) ON DELETE CASCADE,
  label TEXT NOT NULL,
  PRIMARY KEY(key, scope));

-- steps: JSON list of {"section", "text"}. nutrition: JSON with schema.org names.
-- source_url, source_name, author, published: where it came from. published is YYYY-MM-DD.
-- source_key: source_url in a form for finding duplicates (see importer.same_page)
-- details: JSON with what else the site said about it (see importer._details)
-- visibility: public (everyone), members (signed in) or private (only the owner)
-- share_token: the secret part of the share link, or NULL while there is none
CREATE TABLE IF NOT EXISTS recipes(
  id INTEGER PRIMARY KEY,
  owner_id INTEGER NOT NULL REFERENCES users(id),
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  servings REAL,
  yield_text TEXT NOT NULL DEFAULT '',
  prep_min INTEGER, cook_min INTEGER, total_min INTEGER,
  source_url TEXT NOT NULL DEFAULT '',
  source_name TEXT NOT NULL DEFAULT '',
  author TEXT NOT NULL DEFAULT '',
  published TEXT NOT NULL DEFAULT '',
  source_key TEXT NOT NULL DEFAULT '',
  details TEXT NOT NULL DEFAULT '{}',
  notes TEXT NOT NULL DEFAULT '',
  nutrition TEXT NOT NULL DEFAULT '{}',
  steps TEXT NOT NULL DEFAULT '[]',
  visibility TEXT NOT NULL DEFAULT 'public' CHECK(visibility IN ('public','members','private')),
  share_token TEXT UNIQUE,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS ix_recipes_owner ON recipes(owner_id);

-- One line of a recipe's ingredients. qty, qty_max, unit and rest come from ingredients.parse().
-- name: the standard food's name, or a cleaned-up version of the text when the food isn't known
CREATE TABLE IF NOT EXISTS ingredients(
  id INTEGER PRIMARY KEY,
  recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
  pos INTEGER NOT NULL,
  section TEXT NOT NULL DEFAULT '',
  original TEXT NOT NULL,
  qty REAL, qty_max REAL,
  unit TEXT NOT NULL DEFAULT '',
  rest TEXT NOT NULL DEFAULT '',
  name TEXT NOT NULL DEFAULT '',
  food_id INTEGER REFERENCES foods(id) ON DELETE SET NULL);
CREATE INDEX IF NOT EXISTS ix_ing_recipe ON ingredients(recipe_id);
CREATE INDEX IF NOT EXISTS ix_ing_food ON ingredients(food_id);

-- source: auto = from the ingredients, manual = added by a person,
-- hidden = an automatic tag that a person removed (so it stays removed)
CREATE TABLE IF NOT EXISTS recipe_tags(
  recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
  tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
  source TEXT NOT NULL,
  PRIMARY KEY(recipe_id, tag_id));
CREATE INDEX IF NOT EXISTS ix_rt_tag ON recipe_tags(tag_id);

-- The files are in the images folder (see images.py). recipe_id is NULL between uploading a picture and
-- saving the recipe; if that never happens, the nightly job removes it.
CREATE TABLE IF NOT EXISTS images(
  id TEXT PRIMARY KEY,
  recipe_id INTEGER REFERENCES recipes(id) ON DELETE CASCADE,
  owner_id INTEGER REFERENCES users(id),
  pos INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS ix_img_recipe ON images(recipe_id);

CREATE TABLE IF NOT EXISTS favorites(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
  PRIMARY KEY(user_id, recipe_id));

-- At most one for each person and recipe. rating is 1 to 5, or NULL for a comment on its own.
CREATE TABLE IF NOT EXISTS reviews(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
  rating INTEGER, comment TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY(user_id, recipe_id));

-- visibility: private or public. A public one still leaves out recipes the visitor may not see.
CREATE TABLE IF NOT EXISTS collections(
  id INTEGER PRIMARY KEY,
  owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  visibility TEXT NOT NULL DEFAULT 'private');
CREATE TABLE IF NOT EXISTS collection_recipes(
  collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
  recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
  PRIMARY KEY(collection_id, recipe_id));

-- The calendar, past and future. day is YYYY-MM-DD. meal: breakfast, lunch, dinner or snack.
-- title is used when there is no recipe ("Leftovers"), and keeps the name of a deleted one.
CREATE TABLE IF NOT EXISTS plan(
  id INTEGER PRIMARY KEY,
  household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
  user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  day TEXT NOT NULL,
  meal TEXT NOT NULL DEFAULT 'dinner',
  recipe_id INTEGER REFERENCES recipes(id) ON DELETE SET NULL,
  title TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  servings REAL,
  made INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_plan_day ON plan(household_id, day);
CREATE INDEX IF NOT EXISTS ix_plan_recipe ON plan(recipe_id);

-- version goes up with every change, so a device can ask "anything new since 12?"
CREATE TABLE IF NOT EXISTS lists(
  id INTEGER PRIMARY KEY,
  household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
  owner_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  name TEXT NOT NULL,
  private INTEGER NOT NULL DEFAULT 0,
  version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
-- amounts: JSON list of {"qty", "unit"}, more than one when they don't add up (1 cup + 200 g)
-- sources: JSON list of {"id", "title"} of the recipes it is for
CREATE TABLE IF NOT EXISTS list_items(
  id INTEGER PRIMARY KEY,
  list_id INTEGER NOT NULL REFERENCES lists(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  food_id INTEGER REFERENCES foods(id) ON DELETE SET NULL,
  aisle TEXT NOT NULL DEFAULT 'Other',
  amounts TEXT NOT NULL DEFAULT '[]',
  sources TEXT NOT NULL DEFAULT '[]',
  checked INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_items_list ON list_items(list_id);

-- Foods a household always has. They start unchecked when a shopping list is made.
CREATE TABLE IF NOT EXISTS pantry(
  household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
  food_id INTEGER NOT NULL REFERENCES foods(id) ON DELETE CASCADE,
  PRIMARY KEY(household_id, food_id));

-- Text search. rowid is the recipe's id. Filled by recipes.index(). "porter" makes "roasting" find "roast".
CREATE VIRTUAL TABLE IF NOT EXISTS recipe_fts USING fts5(
  title, description, ingredients, tags, notes, tokenize='porter unicode61 remove_diacritics 2');

-- Links waiting to be added, and what became of them (see batch.py)
-- state: waiting, reading, added, duplicate, similar, incomplete or failed. note: the reason, for the person.
-- after: the earliest time to try, in seconds since 1970
CREATE TABLE IF NOT EXISTS import_queue(
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  url TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'waiting',
  note TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL DEFAULT '',
  recipe_id INTEGER REFERENCES recipes(id) ON DELETE SET NULL,
  anyway INTEGER NOT NULL DEFAULT 0,
  tries INTEGER NOT NULL DEFAULT 0,
  after INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_queue_state ON import_queue(state);

-- Pairs of recipes that somebody said are not the same. The smaller id is always first.
CREATE TABLE IF NOT EXISTS different(
  one INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
  other INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
  PRIMARY KEY(one, other));
"""

# Columns added after the first version, for databases made before then: (table, column, definition)
NEW_COLUMNS = [
    ("recipes", "author", "TEXT NOT NULL DEFAULT ''"),  # 1.1
    ("recipes", "published", "TEXT NOT NULL DEFAULT ''"),  # 1.1
    ("recipes", "source_key", "TEXT NOT NULL DEFAULT ''"),  # 1.2
    ("recipes", "details", "TEXT NOT NULL DEFAULT '{}'"),  # 1.2
]

# Settings an admin can change, and what they are until then. The type of the default decides the type kept.
DEFAULTS = {
    "site_name": "Ladle",
    "public_browsing": True,  # people can read public recipes without signing in
    "open_registration": False,  # people can create their own account
    "members_create_tags": True,  # new tags from members are flagged for an admin to review
    "ai_provider": "off",  # off, ollama, openai or anthropic
    "ai_url": "",
    "ai_model": "",
    "ai_key": "",
    "ai_auto": True,  # let AI step in when a page has no readable recipe
}
# These can also be set in the environment, which then wins and locks them in the app.
ENV_OVERRIDES = {name: name.upper() for name in ("site_name", "ai_provider", "ai_url", "ai_model", "ai_key")}


def connect():
    """Open the database. The caller closes it."""
    con = sqlite3.connect(config.DB_PATH, timeout=30, check_same_thread=False)  # wait up to 30 s for a lock
    con.row_factory = sqlite3.Row  # rows can be read by column name
    con.execute("PRAGMA foreign_keys=ON")  # off by default in SQLite, and needed for ON DELETE above
    con.execute("PRAGMA synchronous=NORMAL")  # safe together with WAL, and much faster
    return con


@contextmanager
def session():
    """A connection for one piece of work. Saves at the end, or undoes everything if something goes wrong."""
    con = connect()
    try:
        yield con
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.close()


def init():
    """Get everything ready when the app starts: folders, tables, the first household and the dictionary."""
    from . import vocab  # here, because vocab.py is only needed once and imports would go round in a circle

    for folder in (config.DATA_DIR, config.IMAGE_DIR, config.BACKUP_DIR):
        folder.mkdir(parents=True, exist_ok=True)
    with session() as con:
        con.execute("PRAGMA journal_mode=WAL")  # reading doesn't have to wait for writing
        con.executescript(SCHEMA)
        _add_new_columns(con)
        if not con.execute("SELECT 1 FROM households").fetchone():
            con.execute("INSERT INTO households(name) VALUES('Home')")
        vocab.seed(con)


def _add_new_columns(con):
    """Bring the tables of an older version up to date. SCHEMA adds missing tables, but not missing columns."""
    for table, column, definition in NEW_COLUMNS:
        if column not in {row["name"] for row in con.execute(f"PRAGMA table_info({table})")}:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
            if column == "source_key":
                from .importer import same_page  # here, because importing it is slow and this happens once

                for row in con.execute("SELECT id, source_url FROM recipes WHERE source_url<>''").fetchall():
                    changed = (same_page(row["source_url"]), row["id"])
                    con.execute("UPDATE recipes SET source_key=? WHERE id=?", changed)
    # Here rather than in SCHEMA, because the column may only have been added just now.
    con.execute("CREATE INDEX IF NOT EXISTS ix_recipes_source ON recipes(source_key)")


# --- settings ------------------------------------------------------------------------------------


def get_settings(con):
    """The site's settings: defaults, then what an admin changed, then the environment."""
    settings = dict(DEFAULTS)
    for row in con.execute("SELECT key, value FROM settings"):
        if row["key"] in settings:
            settings[row["key"]] = json.loads(row["value"])
    for name, variable in ENV_OVERRIDES.items():
        if os.environ.get(variable):
            settings[name] = os.environ[variable]
    return settings


def locked_settings():
    """Names of the settings that the environment decides."""
    return [name for name, variable in ENV_OVERRIDES.items() if os.environ.get(variable)]


def set_setting(con, name, value):
    """Store one setting."""
    con.execute(
        "INSERT INTO settings(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (name, json.dumps(value)),
    )
