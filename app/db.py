"""Storage: the tables, connections and the site's settings.

Everything is in one SQLite file. How the tables relate:

    households >─< users ─< recipes ─< ingredients >─ foods >─ tags
         │                    ├─< recipe_tags >─────────────── tags
         │                    ├─< images, reviews, favorites
         │                    └─< collection_recipes >─ collections
         ├─< plan          (the calendar)
         ├─< lists ─< list_items
         └─< pantry >─ foods

    aliases: every other way of writing a food or a tag

People in one household share its calendar, shopping lists and pantry, and can have recipes that only they see (see
households.py). Somebody can be in several. A recipe was added by a person, for the household they were in.
"""

import json
import os
import sqlite3
from contextlib import contextmanager

from . import config

# The search index, which upkeep.search_again() makes from nothing when it is damaged
FTS = """CREATE VIRTUAL TABLE IF NOT EXISTS recipe_fts USING fts5(
  title, description, ingredients, tags, notes, tokenize='porter unicode61 remove_diacritics 2')"""

# Every statement is safe to run again, so this also adds missing tables when the app is updated.
SCHEMA = (
    """
-- Changes made under Settings. The value is JSON. Anything missing uses DEFAULTS below.
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);

-- ical_token: the secret part of the calendar address, or NULL while that is switched off
CREATE TABLE IF NOT EXISTS households(id INTEGER PRIMARY KEY, name TEXT NOT NULL, ical_token TEXT UNIQUE);

-- password: a scrypt hash (see auth.py). prefs: JSON with visibility, units and theme.
-- active: 0 means the account is kept but can't sign in
-- household_id: where they are right now, one of those in the table members
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY,
  username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  display_name TEXT NOT NULL,
  password TEXT NOT NULL,
  is_admin INTEGER NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1,
  household_id INTEGER NOT NULL REFERENCES households(id),
  prefs TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  email TEXT NOT NULL DEFAULT '',
  last_seen TEXT NOT NULL DEFAULT '');

-- Who is in which household. manager: may name it, and add and remove people
CREATE TABLE IF NOT EXISTS members(
  household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  manager INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(household_id, user_id));
CREATE INDEX IF NOT EXISTS ix_members_user ON members(user_id);

-- One row for each signed-in device. expires_at is in seconds since 1970.
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires_at INTEGER NOT NULL);

-- The standard tags. kind: ingredient, staple, course, cuisine, diet, method, occasion or other.
-- needs_review: made by a member and not looked at by an admin yet
CREATE TABLE IF NOT EXISTS tags(
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  kind TEXT NOT NULL,
  needs_review INTEGER NOT NULL DEFAULT 0);

-- The standard foods, as they appear on a shopping list. Several share a tag: chicken thighs and chicken
-- breast are both tagged "chicken". needs_review: learned from a recipe, and not looked at by an admin yet.
CREATE TABLE IF NOT EXISTS foods(
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  aisle TEXT NOT NULL DEFAULT 'Other',
  tag_id INTEGER REFERENCES tags(id) ON DELETE SET NULL,
  needs_review INTEGER NOT NULL DEFAULT 0);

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
-- unclear: how many steps leave the reader guessing (see steps.py)
-- nutrition_site: what the site said, once somebody chose other numbers, so that they can go back to it
-- visibility: public (everyone), members (signed in) or private (only the owner)
-- household_id: the household it was added for. household_only: 1 on a private one that the people of that household can
-- see too. It is a column of its own so that anything that doesn't know about it takes such a recipe as private.
-- share_token: the secret part of the share link, or NULL while there is none
-- looked_at: when the page it came from was last read in full, notes included, or '' if that never happened. It tells a page
-- without notes from one that nobody has looked at (see tools.py)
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
  unclear INTEGER NOT NULL DEFAULT 0,
  nutrition_site TEXT NOT NULL DEFAULT '',
  visibility TEXT NOT NULL DEFAULT 'public' CHECK(visibility IN ('public','members','private')),
  share_token TEXT UNIQUE,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  household_id INTEGER REFERENCES households(id) ON DELETE SET NULL,
  household_only INTEGER NOT NULL DEFAULT 0,
  looked_at TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS ix_recipes_owner ON recipes(owner_id);

-- One line of a recipe's ingredients. qty, qty_max, unit and rest come from ingredients.parse().
-- name: the standard food's name, or a cleaned-up version of the text when the food isn't known
-- part: '' for the line itself. A further food in the same line has a row of its own with the same pos and
-- original, and '+', '&' or 'or' here (see ingredients.PARTS).
-- alt_qty, alt_unit: the same amount in another measure, from "(about 2 cups)"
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
  food_id INTEGER REFERENCES foods(id) ON DELETE SET NULL,
  part TEXT NOT NULL DEFAULT '',
  alt_qty REAL, alt_unit TEXT NOT NULL DEFAULT '');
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
-- share_token: the secret part of its link, or NULL while there is none (see collecting.py)
CREATE TABLE IF NOT EXISTS collections(
  id INTEGER PRIMARY KEY,
  owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  visibility TEXT NOT NULL DEFAULT 'private',
  share_token TEXT);
-- added_by: who put it in. A private recipe is only passed on when that is the person whose recipe it is.
CREATE TABLE IF NOT EXISTS collection_recipes(
  collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
  recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
  added_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
  PRIMARY KEY(collection_id, recipe_id));
CREATE INDEX IF NOT EXISTS ix_cr_recipe ON collection_recipes(recipe_id);

-- Whom a collection is shared with: a person, or everybody in a household. can_edit: they can put recipes in too.
CREATE TABLE IF NOT EXISTS collection_shares(
  id INTEGER PRIMARY KEY,
  collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
  user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
  household_id INTEGER REFERENCES households(id) ON DELETE CASCADE,
  can_edit INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(collection_id, user_id), UNIQUE(collection_id, household_id),
  CHECK((user_id IS NULL)<>(household_id IS NULL)));
CREATE INDEX IF NOT EXISTS ix_shares_user ON collection_shares(user_id);
CREATE INDEX IF NOT EXISTS ix_shares_household ON collection_shares(household_id);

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

-- What a household has at home.
-- qty, unit: how much. qty is NULL for something that is simply always there, such as salt.
-- pack_qty, pack_unit: what one can, bag or box of it holds. serving_qty, serving_unit: what counts as one serving.
-- expires: YYYY-MM-DD or ''
CREATE TABLE IF NOT EXISTS pantry(
  household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
  food_id INTEGER NOT NULL REFERENCES foods(id) ON DELETE CASCADE,
  qty REAL, unit TEXT NOT NULL DEFAULT '',
  pack_qty REAL, pack_unit TEXT NOT NULL DEFAULT '',
  serving_qty REAL, serving_unit TEXT NOT NULL DEFAULT '',
  expires TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
  PRIMARY KEY(household_id, food_id));

-- Text search. rowid is the recipe's id. Filled by upkeep.index(). "porter" makes "roasting" find "roast".
"""
    + FTS
    + """;

-- Links and files waiting to be added, and what became of them (see batch.py)
-- kind: url, page, photo, archive (an export of another app) or recipe (one out of such an export)
-- url: the link, or the name of the file. file: its name in the queue folder.
-- state: waiting, reading, added, duplicate, similar, incomplete, opened (an archive) or failed
-- note: the reason, for the person. code: the same for the program, such as "blocked" (see download.ImportProblem)
-- options: JSON with what the person chose for the whole batch
-- anyway: 1 to save it even though it looks like another one or isn't complete
-- after: the earliest time to try, in seconds since 1970
CREATE TABLE IF NOT EXISTS import_queue(
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  url TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'url',
  file TEXT NOT NULL DEFAULT '',
  code TEXT NOT NULL DEFAULT '',
  options TEXT NOT NULL DEFAULT '{}',
  state TEXT NOT NULL DEFAULT 'waiting',
  note TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL DEFAULT '',
  recipe_id INTEGER REFERENCES recipes(id) ON DELETE SET NULL,
  anyway INTEGER NOT NULL DEFAULT 0,
  tries INTEGER NOT NULL DEFAULT 0,
  after INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_queue_state ON import_queue(state);

-- Recipes as they were before a change (see upkeep.remember). why: what changed it. data: JSON for recipes.write()
CREATE TABLE IF NOT EXISTS revisions(
  id INTEGER PRIMARY KEY,
  recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
  user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  why TEXT NOT NULL,
  data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_revisions_recipe ON revisions(recipe_id);

-- What AI would change about a recipe, until somebody has looked at it (see tools.py).
-- changes: JSON with the new values. warnings: JSON list of what the checks found wrong with them.
CREATE TABLE IF NOT EXISTS suggestions(
  recipe_id INTEGER PRIMARY KEY REFERENCES recipes(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  changes TEXT NOT NULL,
  warnings TEXT NOT NULL DEFAULT '[]');

-- Long work on the whole library (see tools.py). kind: rebuild, refetch, ai, check or restore
-- state: running, done, stopped or failed. position: the last recipe that was dealt with, to go on after a restart.
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY,
  user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  kind TEXT NOT NULL,
  options TEXT NOT NULL DEFAULT '{}',
  state TEXT NOT NULL DEFAULT 'running',
  position INTEGER NOT NULL DEFAULT 0,
  total INTEGER NOT NULL DEFAULT 0,
  done INTEGER NOT NULL DEFAULT 0,
  changed INTEGER NOT NULL DEFAULT 0,
  failed INTEGER NOT NULL DEFAULT 0,
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  finished_at TEXT NOT NULL DEFAULT '');

-- The recipes that a job is through with, while it runs. Several are worked on at once, so they don't end in order
CREATE TABLE IF NOT EXISTS job_done(
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  recipe_id INTEGER NOT NULL,
  PRIMARY KEY(job_id, recipe_id)) WITHOUT ROWID;

-- The recipes that a job couldn't do anything for, and why. code: the same for the program, such as "blocked"
CREATE TABLE IF NOT EXISTS job_problems(
  job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
  code TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL,
  PRIMARY KEY(job_id, recipe_id));

-- Keys for the browser extension, one for each browser it was added to (see companion.py). Only a hash is kept.
CREATE TABLE IF NOT EXISTS companions(
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  token_hash TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_used TEXT NOT NULL DEFAULT '');

-- Links that let somebody in once: an invitation, or a new password (see accounts.py). Only a hash is kept.
-- kind: invite or reset. user_id: whose password it is for. expires_at is in seconds since 1970.
CREATE TABLE IF NOT EXISTS links(
  id INTEGER PRIMARY KEY,
  token_hash TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL,
  user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
  email TEXT NOT NULL DEFAULT '',
  options TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  expires_at INTEGER NOT NULL);

-- Whom somebody mailed something, to suggest the address next time and to limit how much is sent.
CREATE TABLE IF NOT EXISTS sent_mail(
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  address TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);

-- What one serving contains (see nutrition.py). A column is NULL when that fact isn't known.
-- source: site, person, ai or estimate. '' when an estimate was tried but too much was unknown.
-- share: the part of the ingredients that an estimate counted. left_out: JSON list with the others. nutrition.read() says what
-- the rest is for.
CREATE TABLE IF NOT EXISTS nutrition(
  recipe_id INTEGER PRIMARY KEY REFERENCES recipes(id) ON DELETE CASCADE,
  source TEXT NOT NULL,
  share REAL NOT NULL DEFAULT 1,
  left_out TEXT NOT NULL DEFAULT '[]',
  missing TEXT NOT NULL DEFAULT '[]',
  whole TEXT NOT NULL DEFAULT '',
  basis TEXT NOT NULL DEFAULT '',
  low REAL, high REAL, counted REAL, people REAL,
  calories REAL, fat REAL, saturated_fat REAL, trans_fat REAL, cholesterol REAL, sodium REAL,
  carbs REAL, fiber REAL, sugar REAL, added_sugar REAL, protein REAL);

-- What a food contains, where somebody or AI said so. It goes before the built-in table in nutrition_seed.txt.
-- The facts are for 100 grams. cup and each: what a cup and what one of it weigh, in grams.
-- source: person, ai, or none (AI was asked and didn't know, so it isn't asked again)
-- origin: the entry of an official table that a person chose, "u11282 Onions, raw", or '' for numbers of their own
CREATE TABLE IF NOT EXISTS food_facts(
  food_id INTEGER PRIMARY KEY REFERENCES foods(id) ON DELETE CASCADE,
  source TEXT NOT NULL,
  cup REAL, each REAL,
  calories REAL, fat REAL, saturated_fat REAL, cholesterol REAL, sodium REAL,
  carbs REAL, fiber REAL, sugar REAL, protein REAL,
  origin TEXT NOT NULL DEFAULT '');

-- The same for a kind of a food that the built-in table has separately, such as lean ground beef. words: the words of that
-- kind, as they are in nutrition_seed.txt.
CREATE TABLE IF NOT EXISTS kind_facts(
  food_id INTEGER NOT NULL REFERENCES foods(id) ON DELETE CASCADE,
  words TEXT NOT NULL,
  cup REAL, each REAL,
  calories REAL, fat REAL, saturated_fat REAL, cholesterol REAL, sodium REAL,
  carbs REAL, fiber REAL, sugar REAL, protein REAL,
  origin TEXT NOT NULL DEFAULT '',
  PRIMARY KEY(food_id, words)) WITHOUT ROWID;

-- What can be used instead of a food (see substitutes.py): "amount" of it is replaced by "instead".
-- words: only for lines of a recipe with one of these. seed: which built-in one it is, or '' for one that an admin added.
-- state: '', changed or removed. The last two are kept, so that a new version doesn't undo them.
-- main_food_id: the food that "instead" is mostly made of, for finding recipes in which it works (see recipes.stands_in)
CREATE TABLE IF NOT EXISTS substitutes(
  id INTEGER PRIMARY KEY,
  food_id INTEGER NOT NULL REFERENCES foods(id) ON DELETE CASCADE,
  words TEXT NOT NULL DEFAULT '',
  amount TEXT NOT NULL,
  instead TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  pos INTEGER NOT NULL DEFAULT 0,
  seed TEXT NOT NULL DEFAULT '',
  state TEXT NOT NULL DEFAULT '',
  main_food_id INTEGER REFERENCES foods(id) ON DELETE SET NULL);
CREATE UNIQUE INDEX IF NOT EXISTS ix_substitutes_seed ON substitutes(food_id, seed) WHERE seed<>'';

-- Pairs of recipes that somebody said are not the same. The smaller id is always first.
CREATE TABLE IF NOT EXISTS different(
  one INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
  other INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
  PRIMARY KEY(one, other));
"""
)

# A mark that changes with every change to the dictionary, so that it only has to be read again then (see vocab.Vocab).
# It is random rather than a count: a change that is undone afterwards must not leave a mark that comes up again later.
STAMP = "".join(
    f"CREATE TRIGGER IF NOT EXISTS stamp_{table}_{event} AFTER {event} ON {table} BEGIN "
    "UPDATE settings SET value=hex(randomblob(12)) WHERE key='vocab_stamp'; END;\n"
    for table in ("foods", "tags", "aliases")
    for event in ("INSERT", "UPDATE", "DELETE")
)

# Columns added after the first version, for databases made before then: (table, column, definition)
NEW_COLUMNS = [
    ("recipes", "author", "TEXT NOT NULL DEFAULT ''"),  # 1.1
    ("recipes", "published", "TEXT NOT NULL DEFAULT ''"),  # 1.1
    ("recipes", "source_key", "TEXT NOT NULL DEFAULT ''"),  # 1.2
    ("recipes", "details", "TEXT NOT NULL DEFAULT '{}'"),  # 1.2
    ("recipes", "unclear", "INTEGER NOT NULL DEFAULT 0"),  # 1.3
    ("foods", "needs_review", "INTEGER NOT NULL DEFAULT 0"),  # 1.3
    ("ingredients", "part", "TEXT NOT NULL DEFAULT ''"),  # 1.3
    ("ingredients", "alt_qty", "REAL"),  # 1.3
    ("ingredients", "alt_unit", "TEXT NOT NULL DEFAULT ''"),  # 1.3
    ("import_queue", "kind", "TEXT NOT NULL DEFAULT 'url'"),  # 1.3
    ("import_queue", "file", "TEXT NOT NULL DEFAULT ''"),  # 1.3
    ("import_queue", "code", "TEXT NOT NULL DEFAULT ''"),  # 1.3
    ("import_queue", "options", "TEXT NOT NULL DEFAULT '{}'"),  # 1.3
    ("pantry", "qty", "REAL"),  # 1.3, like the rest
    ("pantry", "unit", "TEXT NOT NULL DEFAULT ''"),
    ("pantry", "pack_qty", "REAL"),
    ("pantry", "pack_unit", "TEXT NOT NULL DEFAULT ''"),
    ("pantry", "serving_qty", "REAL"),
    ("pantry", "serving_unit", "TEXT NOT NULL DEFAULT ''"),
    ("pantry", "expires", "TEXT NOT NULL DEFAULT ''"),
    ("pantry", "note", "TEXT NOT NULL DEFAULT ''"),
    ("users", "email", "TEXT NOT NULL DEFAULT ''"),  # 1.4
    ("users", "last_seen", "TEXT NOT NULL DEFAULT ''"),  # 1.4
    ("recipes", "nutrition_site", "TEXT NOT NULL DEFAULT ''"),  # 1.4
    ("recipes", "household_id", "INTEGER REFERENCES households(id) ON DELETE SET NULL"),  # 1.7
    ("recipes", "household_only", "INTEGER NOT NULL DEFAULT 0"),  # 1.7
    ("food_facts", "origin", "TEXT NOT NULL DEFAULT ''"),  # 1.7
    ("kind_facts", "origin", "TEXT NOT NULL DEFAULT ''"),  # 1.7
    ("substitutes", "main_food_id", "INTEGER REFERENCES foods(id) ON DELETE SET NULL"),  # 1.7
    ("recipes", "looked_at", "TEXT NOT NULL DEFAULT ''"),  # 1.9
    ("collections", "share_token", "TEXT"),  # 1.12
    ("collection_recipes", "added_by", "INTEGER REFERENCES users(id) ON DELETE SET NULL"),  # 1.12
    ("nutrition", "missing", "TEXT NOT NULL DEFAULT '[]'"),  # 1.16
    ("nutrition", "whole", "TEXT NOT NULL DEFAULT ''"),  # 1.16
    ("nutrition", "basis", "TEXT NOT NULL DEFAULT ''"),  # 1.16
    ("nutrition", "low", "REAL"),  # 1.16
    ("nutrition", "high", "REAL"),  # 1.16
    ("nutrition", "counted", "REAL"),  # 1.16
    ("nutrition", "people", "REAL"),  # 1.16
]

# Settings an admin can change, and what they are until then. The type of the default decides the type kept.
DEFAULTS = {
    "site_name": "Ladle",
    "public_browsing": True,  # people can read public recipes without signing in
    "open_registration": False,  # people can create their own account
    "members_create_tags": True,  # new tags from members are flagged for an admin to review
    "managers_invite": True,  # whoever manages a household can invite people who have no account here yet
    "ai_provider": "off",  # off, ollama, openai or anthropic
    "ai_url": "",
    "ai_model": "",
    "ai_key": "",
    "ai_auto": True,  # let AI step in when a page has no readable recipe
    "ai_nutrition": True,  # let AI look up what foods contain that the built-in table doesn't have
    "mail_method": "smtp",  # smtp, or microsoft for Exchange Online without a password (see mail.py)
    "smtp_host": "",  # the mail server. Empty means that nothing can be mailed
    "smtp_port": "587",
    "smtp_security": "starttls",  # starttls, ssl or none
    "smtp_user": "",
    "smtp_password": "",
    "ms_tenant": "",  # for microsoft: the directory, and the app that was registered in it
    "ms_client_id": "",
    "ms_client_secret": "",
    "mail_from": "",  # the address mail comes from
    "site_url": "",  # where people open this site, for links in mail
    "backup_pictures": True,  # whether the nightly backup has the pictures in it
    "mail_problems": True,  # mail admins when the daily check finds something wrong (see care.py)
}
SECRETS = ("ai_key", "smtp_password", "ms_client_secret")  # never sent to a browser, and left out of backups
# These can also be set in the environment, which then wins and locks them in the app.
ENV_OVERRIDES = {
    name: name.upper()
    for name in (
        "site_name",
        "ai_provider",
        "ai_url",
        "ai_model",
        "ai_key",
        "mail_method",
        "smtp_host",
        "smtp_port",
        "smtp_security",
        "smtp_user",
        "smtp_password",
        "ms_tenant",
        "ms_client_id",
        "ms_client_secret",
        "mail_from",
        "site_url",
    )
}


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
    from . import (
        nutrition,
        substitutes,
        tools,
        vocab,
    )  # here, because imports would otherwise go round in a circle

    for folder in (config.DATA_DIR, config.IMAGE_DIR, config.BACKUP_DIR, config.QUEUE_DIR):
        folder.mkdir(parents=True, exist_ok=True)
    with session() as con:
        con.execute("PRAGMA journal_mode=WAL")  # reading doesn't have to wait for writing
        upgrade(con)
        if not con.execute("SELECT 1 FROM households").fetchone():
            con.execute("INSERT INTO households(name) VALUES('Home')")
        vocab.seed(con)
        nutrition.load_own(con)
        substitutes.load(con)
        tools.after_update(con)


def upgrade(con):
    """Give a database everything that this version expects, whichever one made it."""
    con.executescript(SCHEMA + STAMP)
    con.execute("INSERT OR IGNORE INTO settings(key, value) VALUES('vocab_stamp', hex(randomblob(12)))")
    _add_new_columns(con)
    _read_again(con)


def _read_again(con):
    """Forget that pages were read, for recipes that still miss something, when this version reads pages better."""
    from .importer import READER  # here, because importing it is slow

    row = con.execute("SELECT value FROM settings WHERE key='reader_version'").fetchone()
    if not row or int(row["value"]) < READER:
        con.execute(
            "UPDATE recipes SET looked_at='' WHERE source_url<>'' AND (servings IS NULL OR total_min IS NULL OR steps='[]')"
        )
        con.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('reader_version', ?)", (str(READER),))


def _add_new_columns(con):
    """Bring the tables of an older version up to date. SCHEMA adds missing tables, but not missing columns."""
    from . import households  # here, because that module needs this one

    for table, column, definition in NEW_COLUMNS:
        if column not in {row["name"] for row in con.execute(f"PRAGMA table_info({table})")}:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
            if (
                column == "household_id"
            ):  # until then somebody was in one household, and every recipe is from there
                con.execute(
                    "UPDATE recipes SET household_id=(SELECT household_id FROM users WHERE id=owner_id)"
                )
            if column == "added_by":  # until then, only whoever made a collection could put recipes in
                con.execute(
                    "UPDATE collection_recipes SET added_by=(SELECT owner_id FROM collections WHERE id=collection_id)"
                )
            if column == "source_key":
                from .importer import same_page  # here, because importing it is slow and this happens once

                for row in con.execute("SELECT id, source_url FROM recipes WHERE source_url<>''").fetchall():
                    changed = (same_page(row["source_url"]), row["id"])
                    con.execute("UPDATE recipes SET source_key=? WHERE id=?", changed)
    if not con.execute("SELECT 1 FROM members").fetchone():  # 1.7: before, somebody was in one household
        con.execute(
            "INSERT INTO members(household_id, user_id, manager) SELECT household_id, id, is_admin FROM users ORDER BY id"
        )
        for row in con.execute("SELECT id FROM households").fetchall():
            households.tidy(con, row["id"])
    # Here rather than in SCHEMA, because the column may only have been added just now.
    con.execute("CREATE INDEX IF NOT EXISTS ix_recipes_household ON recipes(household_id)")
    con.execute("CREATE INDEX IF NOT EXISTS ix_recipes_source ON recipes(source_key)")
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_collections_token ON collections(share_token)")
    con.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_email ON users(email COLLATE NOCASE) WHERE email<>''"
    )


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
