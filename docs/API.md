# API

Everything the interface does goes through these addresses, so a script or another app can do the same.
This page is made from the code by `docs/make_api.py`.

- Send and receive JSON. Files are sent as a form.
- Every request that isn't a GET needs the header `X-Ladle: 1`. Another website can't add that, which is what stops
  one from acting in your name.
- Sign in with `POST /api/login`, and keep the cookie it sets.
- A refusal has a fitting status and `{"error": "a sentence you can show"}`. Something that changes data and has nothing
  to report answers `{"ok": true}`.

```sh
curl -c jar -H 'X-Ladle: 1' -H 'Content-Type: application/json' -d '{"username":"ana","password":"..."}' http://localhost:8080/api/login
curl -b jar 'http://localhost:8080/api/recipes?with=chicken&with=cilantro&max_min=45'
```

## Accounts, settings, names and backups of everything

### GET /api/boot

For: anyone

The first thing the interface asks for: what this site is like, and who is signed in.

### POST /api/setup

For: anyone

Create the first account, which becomes the admin. Only works while there are none.

### POST /api/register

For: anyone

Create an account for yourself, if the site allows it.

### POST /api/login

For: anyone

Sign in with a username and password.

### POST /api/logout

For: anyone

Sign this browser out.

### PATCH /api/me

For: signed in

Change your own name, preferences, email address or password. The last two need the current password.

```text
A new password signs out your other devices and browser extensions. {"sign_out_others": true} signs out devices by itself.
```

### GET /api/users

For: admins

Everyone with an account, each with the ids of their "households", and the households with their "members".

### POST /api/users

For: admins

Create an account for someone: {"username", "name", "password", "admin", "household_id", "manager"}.

```text
Without a household they come into the one that you are in now. "manager" lets them manage it.
```

### PATCH /api/users/{id:int}

For: admins

Change someone's account: "name", "username", "email", "admin", "active", "households" or "password".

```text
"households" has the ids of all the ones they are in. Send only what changes. {"sign_out": true} signs them out on all their devices.
```

### DELETE /api/users/{id:int}

For: admins

Delete an account. Private recipes and lists go with it.

```text
Recipes others can see move to this admin, or to {"to": id of somebody else}. Those of a household go to somebody in
it, so that they stay among those people.
```

### GET /api/settings

For: admins

The site's settings. The AI key and mail password are never sent, only whether there is one.

### PUT /api/settings

For: admins

Change settings (see db.DEFAULTS). Send only what changes. Ones set in the environment are skipped.

### POST /api/settings/ai-test

For: admins

Try out AI settings before saving them. Returns the models the service offers.

### GET /api/tags

For: anyone

The tags in use, with the number of recipes this visitor can see for each. ?all=1 includes unused ones.

### GET /api/suggest

For: anyone

Names to suggest while someone types ?q=... Answers with {"names"}, at most eight.

```text
?for=tag          tags
?for=ingredient   tags and foods, for searching
?for=food         foods only
?for=line         a line of ingredients up to the cursor, such as "2 lb chicken th". Units and foods for the last
                  part of it, which is also returned as "typed" so that it can be replaced.
?for=recipe, author or source   titles, authors and sites of the recipes this visitor can see
?for=search       for the big search box: {"recipes": [{"id", "title", "image"}], "ingredients", "tags"}

For foods and tags it looks through every spelling, but answers with standard names. Names that start with what was
typed come first, then those with a word that does. If there are none, it suggests names that look similar, for
typing mistakes.
```

### POST /api/tags/check

For: signed in

What a typed tag will become, before it is saved. See Vocab.tag_for() for "why".

### GET /api/names

For: admins

The whole dictionary, and what in the recipes needs a look: "learned" are foods that were added from a recipe without anybody checking, "unknown" are lines that no food could be made out in.

### POST /api/names/food

For: admins

Add a food, or change the one with "id": {"name", "aisle", "tag", "aliases": [other spellings]}.

```text
Every recipe is updated. If "aliases" is sent, it replaces all the spellings the food had. Without a tag, it is a
staple. Saving a food that was learned from a recipe also approves it.
```

### POST /api/names/alias

For: admins

Teach another way of writing a food: {"text": "gochugaru", "food": "red pepper flakes"}.

### POST /api/names/learned

For: admins

Approve foods that were learned from recipes as they are: {"ids": [...]}. Nothing else changes, so it is quick.

### POST /api/names/not-food

For: admins

Say that a word in the ingredients isn't a food, such as a heading: {"text"}. It is no longer listed to check.

### DELETE /api/names/food/{id:int}

For: admins

Remove a food. Ingredients that were it keep the text they were written with.

```text
Removing one that was learned from a recipe says that it isn't a food, so it isn't learned again. Any other name
is, as soon as a recipe has it.
```

### POST /api/names/tag

For: admins

Add a tag, or change the one with "id": {"name", "kind"}, or {"merge_into": "another tag"}.

```text
Saving a tag also approves it, if a member made it. The old word always keeps leading to the tag.
```

### DELETE /api/names/tag/{id:int}

For: admins

Remove a tag from everything.

### GET /api/backup

For: admins

Make a backup of everything now and download it. ?pictures=0 leaves the pictures out. See also /api/backup/part.

## Invitations and new passwords

### POST /api/invites

For: admins

Invite somebody: {"email", "admin", "household_id", "manager"}. They choose their own name and password.

```text
"manager" lets them manage that household, "admin" the whole site. Returns the link, to pass on yourself, and whether it
was mailed.
```

### POST /api/households/{id:int}/invites

For: signed in

Invite somebody without an account to a household that you manage: {"email", "manager"}.

```text
Answers like /api/invites. When the address of this site isn't set up, the link starts with "/" and nothing is mailed.
```

### DELETE /api/households/{id:int}/invites/{invite:int}

For: signed in

Take back an invitation to a household that you manage.

### DELETE /api/invites/{id:int}

For: admins

Take back an invitation. Its link stops working.

### POST /api/users/{id:int}/reset

For: admins

Make a link with which somebody can choose a new password. {"send": true} mails it to them.

### POST /api/forgot

For: anyone

Mail a link for a new password: {"login": user name or email address}.

```text
The answer is always the same, so that nobody can find out this way who has an account.
```

### GET /api/links/{token}

For: anyone

What a link is for: {"kind": "invite" or "reset", "email", "username"}.

### POST /api/links/{token}

For: anyone

Use a link: {"password"} for a new password, or {"username", "name", "password"} to join. Signs the person in.

### POST /api/settings/mail-test

For: admins

Try out a mail server before saving it, by mailing {"to"}. Takes the same names as the settings.

## Households

### GET /api/households

For: signed in

The households you are in, each with its people and how many recipes are only for it. "here" is the current one.

### POST /api/households

For: signed in

Start a household: {"name"}. You are in it, and manage it. With "join": false an admin makes one for others.

### PUT /api/households/here

For: signed in

Go to another of your households: {"id"}. The calendar, lists and pantry are then those of that one.

### PATCH /api/households/{id:int}

For: signed in

Give a household another name.

### DELETE /api/households/{id:int}

For: signed in

Delete a household that nobody else is in, with its calendar, lists and pantry.

```text
Recipes that were only for it stay with whoever added them, as private ones.
```

### POST /api/households/{id:int}/people

For: signed in

Add somebody who has an account here: {"login": their user name or email address}. {"manager": true} as a manager.

### PATCH /api/households/{id:int}/people/{user:int}

For: signed in

Let somebody manage the household, or no longer: {"manager": true or false}.

### DELETE /api/households/{id:int}/people/{user:int}

For: signed in

Take somebody out of a household, or leave it yourself.

## Recipes and pictures

### GET /api/recipes/{id:int}

For: anyone

One recipe. Who may change it also gets its "version", to send along as "based_on" when saving it.

### GET /api/shared/{token}

For: anyone

One recipe, opened with its secret link. Works for anyone, even when the recipe is private.

### GET /api/recipes

For: anyone

The recipe list, filtered and sorted. Everything after "?" is optional:

```text
q                        words to look for
with, without            ingredients to require or avoid. Can be repeated.
tag                      tags to require. Can be repeated.
max_min                  the longest total time in minutes
min_protein, max_carbs …  the least or most of a nutrition fact in one serving (see nutrition.FACTS). Recipes
                         whose nutrition isn't known are left out.
favorites, mine, never_made   "1" to show only those (signed in)
household                the id of one of your households, for the recipes that its people added there. "public" for
                         those that everyone can see.
collection               a collection's id
gap                      one of GAPS, for the recipes that miss something, such as no_servings (signed in)
since                    only those that were added on this day or later, YYYY-MM-DD
subs                     "1" to also find recipes in which an ingredient works as a substitute: for each "with", and for
                         "q" when it names a food. Recipes that have it themselves go first, and the others say in
                         "instead" what it would replace: [{"use": "rice", "for": "couscous"}].
have, pantry             "what can I make?": foods at hand, and "1" to include the pantry
sort                     one of SORTS, or "random" with a seed
limit, offset            which part of the list

Returns the number of matches, this part of the list, and the standard names of the ingredients asked for. Without
"subs", "with_subs" says how many more recipes there would be with it (0 when that makes no difference).
```

### GET /api/recipes/{id:int}/versions

For: signed in

How this recipe was before its latest changes, newest first: when, what changed it and by whom.

### POST /api/recipes/{id:int}/versions/{version:int}

For: signed in

Bring a recipe back to an earlier version. How it is now is kept as well, so this can be undone too.

### POST /api/recipes

For: signed in

Add a recipe. See write() for what to send.

### PUT /api/recipes/{id:int}

For: signed in

Replace a recipe. See write() for what to send.

```text
"based_on": the "version" that the recipe had when somebody began to change it. If another person saved it since, this
answers 409 with code "changed" and nothing is saved. Without it, the last one to save wins.
```

### DELETE /api/recipes/{id:int}

For: signed in

Delete a recipe.

### POST /api/recipes/{id:int}/copy

For: signed in

Make your own private copy of a recipe, pictures included, to change as you like.

### POST /api/recipes/bulk

For: signed in

Change several recipes at once: {"ids": [...]} with "tag", "visibility" (and "household_id") or "delete": true.

```text
If one of them can't be changed by this person, none are.
```

### POST /api/recipes/{id:int}/favorite

For: signed in

Add to your favorites with {"on": true}, or take off with false.

### POST /api/recipes/{id:int}/review

For: signed in

Set your rating (1 to 5) and comment. Sending neither removes them.

### POST /api/recipes/{id:int}/share

For: signed in

Switch a recipe's secret link on or off. Switching it on again makes a new one; the old stays dead.

### GET /api/export

For: signed in

All the recipes you added, as one JSON file.

### POST /api/images

For: signed in

Upload pictures as form files named "file". Returns their ids, to send along when saving a recipe.

### GET /img/{id}/{size}

For: anyone

A picture file. Follows the same rules as the recipe it belongs to.

```text
One that isn't on a recipe yet is only shown to the person who uploaded it. One on a recipe with a share
link is shown to anyone who knows its id, which is random and only appears on that recipe's page.
```

## Nutrition

### GET /api/recipes/{id:int}/nutrition

For: anyone

Where a recipe's nutrition comes from.

```text
"source": site, ingredients or person. "site", "ingredients" and "person": the numbers each of them gives for one
serving, or null. "lines": what every ingredient adds to the whole recipe, in grams and in facts, with where that is
from: table (built in), person, ai, or "" if nothing is known.
```

### PUT /api/recipes/{id:int}/nutrition

For: signed in

Choose the numbers of a recipe: {"use": "site"}, {"use": "ingredients"}, or {"use": "person", "facts": {...}}.

### GET /api/nutrition

For: admins

The whole table that nutrition is worked out with: every food with its "values" for 100 g.

```text
"source" says where the values are from: table (built in), person, ai, or "" if nothing is known. "from" is the entry of
an official table behind them, as nutrition_seed.txt writes it. "as" is the food it is counted as,
when it isn't in the table itself. "kinds" are the kinds that have values of their own, "uses" the number of recipes.
```

### GET /api/names/food/{id:int}/facts

For: admins

What 100 g of a food contains: "values" as they are used now, their "source", and what is "built_in". "tables" is what each official table says about it, for those that have it.

```text
With ?kind= it is about one kind of the food, named by its words as /api/nutrition has them.
```

### PUT /api/names/food/{id:int}/facts

For: admins

Change what 100 g of a food contains, for every recipe: {"values": {...}}, or {"values": null} for the built-in ones.

```text
With "kind" it is about one kind of the food. "code" is the entry of an official table that the values were filled in
from (see /api/reference). It is remembered as their source, unless a number was changed afterwards.
```

### POST /api/names/food/{id:int}/facts/ai

For: admins

Ask AI what a food contains. Nothing is saved: the answer is for the form.

### GET /api/reference

For: admins

Search the official tables: ?q=onions raw. "foods" have a "code", "name", "group", "table", "values" and "portions".

## Substitutes

### GET /api/recipes/{id:int}/ingredients

For: anyone

What every ingredient of a recipe adds in nutrition, and what can be used instead of it.

```text
"lines" has one entry for each ingredient, in the order of the recipe: "grams" and "facts" for the whole recipe as it
is written (null if unknown), where those are "from" (table, person, ai or ""), and "subs". A substitute has its
"parts" with amounts for this recipe, a "note", and its own "facts". An amount between { } in the note still has to be
multiplied by "scale". "for" is the amount that the parts replace, when
the amount in the recipe can't be compared with it.
```

### GET /api/shared-collections/{token}/recipes/{id:int}/ingredients

For: anyone

The same for a recipe out of a collection that was opened with its secret link.

### GET /api/shared/{token}/ingredients

For: anyone

The same for somebody who followed a share link.

### GET /api/substitutes

For: admins

The whole list: "foods", each with its "subs". "state" is "", "changed", "removed" or "own".

```text
"backed" says where a built-in one is from: the "charts" that have it (keys of "sources"), and how many published
"recipes" offer the two as alternatives, or are about foods "alike". With neither it is a "mix" of what the food is made
of, or usual practice.
```

### POST /api/substitutes

For: admins

Add a substitute, or change the one with "id": {"food", "amount", "instead", "note", "words"}.

```text
"1 cup" of butter is replaced by "7/8 cup vegetable oil + 1/2 tsp salt". "words" limits it to lines with one of them.
```

### DELETE /api/substitutes/{id:int}

For: admins

Take a substitute off the list. A built-in one can be put back.

### POST /api/substitutes/{id:int}/reset

For: admins

Put a built-in substitute back the way it came.

## Importing

### POST /api/import

For: signed in

Read a recipe without saving it. Send one of:

```text
url    a link to open
html   a page's source, as sent by the bookmark button (with its url, if known)
text   anything pasted

"force_ai": true has AI read it even if the ordinary readers managed. "one_picture": true copies only the main
photo, for adding many recipes at once. Returns what preview() makes.
```

### POST /api/import/visit

For: signed in

Look at a page in the browser container, and click and type in it, for a site that asks for a person.

```text
{"url", "width", "height"} opens one and returns its "id". Then {"id"} with "what":

look                                a "picture" of it now (JPEG as base64), its "url" and "title", and whether it has a "recipe"
click, scroll, text, key, back, reload    pass on what the person did: "x" and "y", "text", or "key"
down, move, up                            the same for a button that has to be held, or something to drag
take                                its "url" and "html", to send to /api/import
end                                 close it. It also closes after two minutes without a question.
```

### DELETE /api/import/visit

For: signed in

Have the browser container forget what sites know about you: that you answered them, or signed in there.

### POST /api/import/photo

For: signed in

Read a photo of a recipe, sent as a form file named "file". Several of them are the pages of one recipe, in order.

```text
"force_ai" has AI look at the photo. "raw_text" in the answer has the words that were found.
```

### POST /api/import/file

For: signed in

Read a file with one recipe, sent as a form file named "file", and show it for checking.

```text
PDF, Word (.docx), OpenDocument, RTF, EPUB, e-mails, saved pages and text. When there are several recipes in it, the answer
is the problem "several" with their "titles"; /api/import/upload then adds them all.
```

### POST /api/parse

For: signed in

For the editor, while typing: which foods and tags each ingredient line was recognized as.

```text
Send the {"lines"}, and for the tags about the dish also "title", "steps", "total_min" and the chosen "tags".
```

## Adding many at once

### GET /api/import/batch

For: signed in

What you added and what became of it, with a count for each state.

### POST /api/import/batch

For: signed in

Add links: {"urls": [...]}, and optionally "visibility" and "collection_id" for all of them.

```text
"text" can hold them instead: any text with links in it, such as the bookmarks a browser saves. Ones that are
waiting already aren't added twice. "more": true keeps the list of last time.
```

### POST /api/import/upload

For: signed in

Add one file: a photo, a saved page, a list of links, or the export of another app.

```text
The body is the file itself. In the address: ?name=recipes.zip, and optionally visibility and collection_id. "more=1"
keeps the list of last time, for the second and later files of a group.
```

### POST /api/import/batch/retry

For: signed in

Try items again: {"ids": [...]}. With "anyway": true, one is saved even if it looks like a recipe you have, or isn't complete.

### DELETE /api/import/batch

For: signed in

Clear the list, or only {"ids": [...]}. What is still waiting is dropped too; recipes that were added stay.

### POST /api/import/batch/{id:int}

For: signed in

Read one item again and show it for checking, instead of saving it. Answers like /api/import.

## The browser extension

### GET /api/companion

For: signed in

The browsers you added the extension to, and when each was last used.

### POST /api/companion

For: signed in

Make the extension for this person, as a zip: {"address": "https://recipes.example"}, this site's address.

### DELETE /api/companion/{id:int}

For: signed in

Take back the key of one browser. Its extension stops working.

### GET /api/companion/waiting

For: signed in

Your links that need your own browser, oldest first, and how many of them there are.

### POST /api/companion/page

For: signed in

Save the recipe on a page: {"url", "html"}, and "id" when it is one of the waiting links.

```text
"anyway": true saves it even if it looks like another one or isn't complete. Returns {"state", "note", "title",
"recipe_id"} as in the list of links, and "pictures" with addresses for the extension to fetch, if this site
refused to give them to us.
```

### POST /api/companion/picture

For: signed in

Give a recipe that was just added its picture: {"recipe_id", "data"}, the bytes in base64.

## Duplicates

### POST /api/duplicates/check

For: signed in

Whether a recipe that is about to be saved is already here: {"title", "ingredients": [lines], "source_url"}.

### GET /api/duplicates

For: signed in

Recipes in the whole library that look like the same one, in groups.

### POST /api/duplicates/different

For: signed in

Say that recipes in a group aren't the same, so they aren't shown again: {"ids": [...]}.

## Collections, and sharing them

### GET /api/collections

For: anyone

Your own collections, those shared with you and everyone's public ones, with a count and up to three pictures of each.

```text
Counts and pictures only cover recipes this visitor may see. With ?recipe=12, "has" says whether that one is in it.
"can_edit" is whether you can put recipes in. For your own, "shares" is the number of people and households that it is
shared with, and "link" whether it has a secret link. For others', "shared" is whether it was shared with you.
```

### POST /api/collections

For: signed in

Make a collection: {"name", "description", "visibility", "add": [recipe ids]}.

### PATCH /api/collections/{id:int}

For: signed in

Change a collection: recipe ids to "add" or "remove", and for your own also its name, description or visibility.

### DELETE /api/collections/{id:int}

For: signed in

Delete a collection: your own, or a public one for an admin. The recipes in it stay.

### POST /api/people/find

For: signed in

Who somebody is, to share with them: {"login": their user name or email address}.

```text
Returns their "name" and "homes", the households they are in. Only an exact match is answered, and not too often, so that
nobody can go through the people on this site.
```

### GET /api/collections/{id:int}/shares

For: signed in

Whom your collection is shared with: {"shares": [{"id", "name", "kind": "person" or "home", "can_edit"}], "token"}.

```text
"token" is that of the secret link, if there is one. "homes" are the households that you can choose without looking for
somebody. "held_back" counts private recipes of other people in it, which the others don't get to see. "passed_on" counts
your own recipes that only these people can see because of it.
```

### POST /api/collections/{id:int}/shares

For: signed in

Share your collection with somebody, {"login": user name or email address}, or with a household, {"household_id"}.

```text
A household has to be one of yours, or with "login" one of theirs. An admin can choose any. With {"edit": true} they can
put recipes in and take them out. Sharing it with somebody again changes only that.
```

### PATCH /api/collections/{id:int}/shares/{share:int}

For: signed in

Let somebody change the recipes in your collection, or only look: {"edit": true or false}.

### DELETE /api/collections/{id:int}/shares/{share:int}

For: signed in

Stop sharing your collection with somebody. The recipes they put in stay, but private ones of theirs are hidden.

### POST /api/collections/{id:int}/leave

For: signed in

Take a collection that was shared with you off your list. For one shared with a household, its managers can do that.

### POST /api/collections/{id:int}/link

For: signed in

Switch your collection's secret link on or off: {"on"}. Switching it on again makes a new one; the old stays dead.

### GET /api/shared-collections/{token}

For: anyone

A collection opened with its secret link, with the recipes in it. Works for anyone.

```text
It has the recipes that whoever made the collection put in, and public ones. Those of others that aren't public are left out.
```

### GET /api/shared-collections/{token}/recipes/{id:int}

For: anyone

One recipe out of a collection that was opened with its secret link.

## Calendar, shopping and pantry

### GET /api/plan

For: signed in

The household's calendar, ?from=2026-12-01&to=2026-12-31.

### GET /api/plan/ideas

For: signed in

What to offer for a calendar entry without a recipe: what this household typed before, the usual ideas, and pieces to put one together from.

### POST /api/plan

For: signed in

Add to the calendar: {"entries": [{"day", "meal", "recipe_id" or "title", "servings", "note", "made"}]}.

### PATCH /api/plan/{id:int}

For: signed in

Change an entry. Send only what changes: day, meal, title (without a recipe), note, servings or made.

### DELETE /api/plan/{id:int}

For: signed in

Take an entry off the calendar.

### POST /api/plan/feed

For: signed in

Switch the household's calendar address on or off. Switching it on always makes a new one.

### GET /calendar/{token}.ics

For: anyone

The calendar in iCalendar form, which phones and computers can subscribe to. The address is the secret.

### POST /api/lists/preview

For: signed in

What would have to be bought for some recipes, without saving anything. See combine().

### GET /api/lists

For: signed in

The household's lists, newest first, each with how much is on it and how much is checked off.

### POST /api/lists

For: signed in

Make a list {"name", "private", "items"}, or add items to an existing one {"list_id", "items"}.

### GET /api/lists/{id:int}

For: signed in

One list with its items. With ?version=12, answers {"unchanged": true} if that is still the latest.

### PATCH /api/lists/{id:int}

For: signed in

Change a list: "name", "private" (owner only), "clear_checked": true or "uncheck_all": true.

### DELETE /api/lists/{id:int}

For: signed in

Delete a list and everything on it.

### POST /api/lists/{id:int}/items

For: signed in

Add what was typed by hand, one thing on each line: {"text": "2 lb chicken thighs"}.

### PATCH /api/lists/{id:int}/items/{item:int}

For: signed in

Check an item on or off with "checked", or replace it with "text", typed as in item_add().

### DELETE /api/lists/{id:int}/items/{item:int}

For: signed in

Take one item off a list.

### GET /api/pantry

For: signed in

What this household has: each food with its amount, what a package and a serving hold, and servings left.

### POST /api/pantry

For: signed in

Add foods as they are typed, {"add": "2 lb rice, 3 cans black beans, salt"}, or take one off, {"remove": 12}.

```text
Returns the names that were added and what no food could be made out in.
```

### PATCH /api/pantry/{id:int}

For: signed in

Change what is known about a food in the pantry. Send only what changes:

```text
qty, unit                  how much there is. qty null means it is always there, 0 that it has run out.
pack_qty, pack_unit        what one can, bag or box holds
serving_qty, serving_unit  what one serving is
expires, note
```

### POST /api/pantry/use

For: signed in

Take what a recipe used out of the pantry: {"id", "servings"}. Foods without an amount stay as they are.

```text
Returns what changed as [{"id", "name", "before", "after", "unit"}], so that it can be undone.
```

### POST /api/lists/{id:int}/to-pantry

For: signed in

Put everything that is checked off on a list into the pantry, and take it off the list.

```text
"kept" stays on the list: no food could be made out in it, or its amount can't be added to what is there, such as "1 bag"
to "5 lb".
```

## Downloading and mailing

### GET /api/recipes/{id:int}/document

For: anyone

One recipe as a file: ?format=pdf, docx, html, md, txt or json, ?servings=6 and ?pictures=0.

### GET /api/shared/{token}/document

For: anyone

The same for a recipe opened with its secret link.

### GET /api/shared-collections/{token}/recipes/{id:int}/document

For: anyone

The same for a recipe out of a collection that was opened with its secret link.

### POST /api/documents

For: signed in

Several recipes as one file: {"format", "title", "pictures"} and "ids", "collection" or "all": true.

```text
PDF and Word get a list of contents. Recipes this person can't see are refused.
```

### POST /api/recipes/email

For: signed in

Mail recipes: {"ids", "to", "message", "attach": "pdf", "docx" or "", "servings"}.

```text
The recipes are in the message itself, with their picture. A file can be attached as well.
```

### POST /api/lists/{id:int}/email

For: signed in

Mail what is still to buy on a shopping list: {"to", "message"}.

### GET /api/mail/people

For: signed in

Addresses to suggest: those this person mailed before, the latest first, and people in the same household.

## Tools

### GET /api/tools

For: admins

What could be better in the library, as counts, and the jobs that ran last.

### GET /api/tools/browser

For: admins

Whether the browser that opens difficult pages is there, and which one it is.

### POST /api/tools/jobs

For: admins

Start a job: {"kind"}, one of KINDS. For "refetch" and "ai" also:

```text
gap     only recipes that miss this, one of recipes.GAPS
again   for "refetch": true to open the page of every recipe, also those that were read before or seem complete
only    for "ai": "gaps" (the default) for recipes that miss something or have vague steps, or "all"
apply   for "ai": true to use what passes the checks straight away. Otherwise everything waits for somebody to look.
full    for "rebuild": true to make a backup first, and then also the search index and lost small pictures again
then    for "refetch": "ai" to have AI go over the gaps that are left, once it is done
```

### GET /api/tools/jobs/{id:int}

For: admins

How far a job is.

### GET /api/tools/jobs/{id:int}/problems

For: admins

The recipes that a job couldn't do anything for, each with the reason, by site.

### POST /api/recipes/{id:int}/fill

For: signed in

Fill in what one recipe misses from the page it came from. With {"html"}, that page as somebody sees it is used.

```text
Nothing that is there is replaced. Returns whether something "changed".
```

### DELETE /api/tools/jobs/{id:int}

For: admins

Stop a job. What it did so far stays.

### GET /api/tools/suggestions

For: admins

What AI would change, 20 recipes at a time: ?offset=20.

### POST /api/tools/suggestions

For: admins

Use every suggestion that passed the checks, {"apply": true}, or drop all of them, {"apply": false}.

### GET /api/recipes/{id:int}/suggestion

For: signed in

What AI would change about one recipe, next to how it is now.

### POST /api/recipes/{id:int}/suggestion

For: signed in

Have AI look at one recipe now. Answers with what it would change. Nothing is saved yet.

### PUT /api/recipes/{id:int}/suggestion

For: signed in

Use the suggestion for a recipe: {"use": ["steps", "sections", ...]}. An empty list drops it.

## What is missing, and why

### GET /api/tools/gaps/{gap}

For: admins

Why recipes miss something: one of recipes.GAPS, except "unread", which has a page of its own (/api/names).

```text
"causes" are those found, the one with the most recipes first: {"code", "title", "text", "fix", "count"}. "recipes" are
up to 500 of them, each with its "cause", a "detail" in words and, for servings and time, a "suggest"ed number with "from"
what it was worked out. "foods" are those that the nutrition of most recipes waits for.
```

### POST /api/tools/gaps/{gap}

For: admins

Fill in numbers for several recipes at once: {"values": [{"id", "value"}]}, for no_servings or no_time.

```text
For odd_nutrition, {"values": [{"id"}]} uses the numbers from the ingredients instead of the site's. How each recipe was
is kept under its earlier versions. Returns how many were "changed".
```

## Looking after the site

### GET /api/care

For: admins

How the site is doing: what the last daily round found ("problems"), when it was ("at"), how large the database is, how much disk space is "free", and the latest "backup".

### POST /api/care

For: admins

Look after the site now instead of tonight, and read everything. Answers like GET.

### POST /api/care/pictures

For: admins

Forget the pictures that lost their file, so that "Get missing data from the original websites" gets them again. Returns how many.

## Backups of a part, and putting them back

### GET /api/backup/count

For: admins

What a backup of a part would hold: how many "recipes" fit the filters (those of /api/recipes), of how many in "all", how much their pictures take in "picture_bytes", and how many private ones of others are "hidden".

### GET /api/backup/part

For: admins

Download a backup of a part: ?areas=recipes,collections,kitchen,names,settings and ?pictures=0 to leave those out.

```text
Everything else after "?" is a filter for the recipes, as for /api/recipes: ?areas=recipes&tag=dinner&household=3.
```

### GET /api/backups

For: admins

The backups of everything that are made each night, newest first, and how many are kept. "before_rebuild" is the one that the last full rebuild made first, or null.

### GET /api/backups/{name}

For: admins

Download one of the nightly backups.

### POST /api/backup/read

For: admins

Send a backup, the file itself as the body, to see what is in it. Nothing changes yet.

```text
Returns when it was "made", by which "version", whether it has "pictures", and the count of each of its "areas".
```

### POST /api/backup/restore

For: admins

Put back what was sent to /api/backup/read: {"areas": [...], "replace": false}. Returns the "id" of the job.

```text
What is gone is added. What is there stays as it is, or with "replace" becomes what it was in the backup. A recipe that
is replaced keeps its present form under "Earlier versions".
```

## The databases

### GET /api/databases

For: admins

What the databases hold, where they are from, and whether newer files are in use.

```text
"foods", "nutrition" and "substitutes" have counts, and "reference" is the number of official entries. "tables" are the
official tables: see overview() in tables.py. "sources" is the list in sources.txt, and "releases" says where newer
official tables are published. "loaded" is the title and day of the update in use, or null for the files that came with this version. "waiting" is an update that was
uploaded but not used yet. "newer_app": an update that is there, but older than what this version brought itself.
```

### GET /api/databases/file

For: admins

All databases as one file, for another Ladle. What was changed here isn't in it: that is in a backup.

### PUT /api/databases/table

For: admins

Put another official table first: {"table": one of the keys in "tables"}. Answers with the job that goes over the recipes.

### POST /api/databases/update

For: admins

Read a file with newer databases (the body; ?name= is what it is called) and say what it would change.

```text
Nothing changes yet. "changes" has "foods" (new ones), "nutrition" (how many, and the largest differences), "reference"
(new, changed and unusable entries) and "substitutes" (new and gone).
```

### PUT /api/databases/update

For: admins

Use the update that was uploaded. Every recipe is worked out again by a job, whose id is the answer.

### DELETE /api/databases/update

For: admins

Forget the update that was uploaded but not used.

### POST /api/databases/back

For: admins

Go back to the databases from before the last update. Foods that it added stay: recipes can use them by now.

## About

### GET /api/about

For: signed in

The version, what changed and whose work it is ("copyright", see owner()). For admins also "installed": what this site runs on and how much it holds.
