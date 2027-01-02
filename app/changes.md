# What changed in each version, newest first. The interface shows this under Settings, About.

## 1.17.0, 2027-01-02
- Settings, Tools, Full rebuild works everything out again: ingredients, tags, nutrition, hints, the search index and small pictures. It makes a backup first, looks for damage at the end, and goes on by itself after a restart. What people typed stays as it is. It takes the place of Recalculate tags and nutrition.
- After an update the site opens in under a second. Going over thousands of recipes used to keep it closed for up to a minute, and happens in the background now.
- One recipe that can't be read no longer stops such a run. It stays as it was, and is listed.
- When two people change the same recipe, the second is asked before the first one's work is replaced. Both versions are kept.
- Two backups made at the same moment could leave a damaged one until the next day. That can't happen any more, and Run maintenance now makes a damaged one again.
- Another round of security tests: an intruder with an account who tries every address on somebody else's private recipes, lists and collections. Nothing got through.
- A full rebuild is a fifth faster than it would have been, the list of possible duplicates comes up three times as fast, and a library is exported in about half the time.
- The README starts with a compose file and settings to paste into Dockhand, Portainer or a file. If the images can't be downloaded, Docker builds them itself. It also says how Ladle is tested.

## 1.16.0, 2027-01-02
- Nutrition is only shown when it can be worked out. When something that matters can't be counted, the page names it and says what to write down, where it used to show numbers that were too low. Without servings, the label is for the whole recipe. Salt to taste and toppings without an amount are left out and named.
- Nutrition says what it is: an estimate with the range the calories are probably in, or the numbers of the site. There is a warning when a site's numbers are less than half or more than twice what the ingredients add up to. One press uses the ingredients instead. Settings, Tools counts these, and fixes them for all recipes at once.
- Estimates are closer: "1 salmon, about 1½ lbs" weighs that much, "1 cauliflower, cut into florets" is a whole one, vegan cheese, milk and butter aren't counted as dairy, and gelatin with a flavor is mostly sugar. Alcohol that cooks off, oil for deep-frying and salt in the pasta water are taken off. Checked against 505 recipes of real sites.
- Servings and times are no longer guessed under Settings, Tools, Why, and how to fix it. Only what a recipe says in other words is suggested, such as "divide among 4 bowls" or "ready in 30 minutes", and one press uses all of those. In a test with published recipes, more than nine in ten of them had the same servings. Otherwise it says what is known, such as the weight of the whole dish.
- Some sites gave lists where each ingredient had all the following ones behind it. Those are taken apart now, and recipes that came in like that are repaired when Ladle starts. Lists that somebody typed stay as they are.
- Tags were checked one kind at a time with 920 real recipes and 1,300 other names. Smoothies, dressings, breads, soups and salads are found under what they are, also when their site calls them breakfast or dinner. "American", which many sites put on everything, no longer hides that a dish is Korean or Italian. Irish is a cuisine of its own. "Easy" is no longer taken for quick, and what takes over an hour isn't quick.
- The way of cooking is the main one now. Melting butter in the microwave made 39 of those 920 recipes "microwaved", and letting steam escape made some "steamed".
- A diet that can't be right is left off, such as "vegan" with three eggs or "gluten-free" with wheat flour, also in the recipes you have. The recipe says why.
- Vegan cheese, sausage, mayonnaise, yogurt, cream and milk have tags of their own. They counted as cheese, sausage and so on. "Chicken or vegetable stock" is stock, and no longer chicken.
- The tabs in Settings no longer have a scroll bar, and the counts under Tools are readable on a phone. Food databases is called Food tables.
- The list of possible duplicates comes up twice as fast.

## 1.15.0, 2027-01-02
- Buttons and headings say what they do, and the same thing has the same name everywhere. Under Settings, Tools: Fill gaps from the web is now Get missing data from the original websites, Let AI go over everything is Improve recipes with AI, Read everything again is Recalculate tags and nutrition, and Looking after the site is Maintenance. Only the first of them opens websites, and it comes first. Backup says Restore instead of Put back.
- Adding a list of thousands of links is about four times faster, and no longer slows down as the library grows. Long pages are searched once instead of dozens of times, and a new recipe is compared with those that have a similar name instead of with all of them. Pages are read exactly as before, which was checked with 1,170 saved ones.
- A list with many links to one site after another goes on with the other sites in the meantime. Links with and without "www." count as one site, which is asked for one page at a time.
- The page that shows how far a long list is asks the server less often.

## 1.14.1, 2027-01-01
- Settings, Tools, Fill gaps from the web can now open the page of every recipe again, also of those that seem complete. That completes recipes that got only part of their ingredients from an older version. A list that somebody changed here is left alone.
- Long jobs work on several recipes at once. Filling gaps from the web is about ten times faster with recipes from many sites, and letting AI go over everything up to four times with a service on the internet. How many at once is worked out from the processor and memory, and shown under Settings, About. No site is asked more often than before.
- The site stays quick while such a job runs.

## 1.14.0, 2027-01-01
- The pattern behind the pages is the faint grain of a wood table now, in thin green lines, with no two boards alike. The herbs are scattered at random and are fainter too. Checks and plain white are still there, under Settings, Preferences. Tiles are gone.
- A security review of everything that can be typed, uploaded or sent, and of the rest of the code. What it found is fixed. The README lists it, under Security.
- Recipes from 664 sites were compared with what is known to be right. Sites that publish a list of ingredients for each part of a dish come in with all of them, where only the last list used to arrive. "3 cups (serves 6)" is for six.
- Pages and texts of an absurd length are cut instead of keeping the server busy.
- The README starts with how to set Ladle up, and what to do first.

## 1.13.1, 2027-01-01
- The pages are white with a little green, and have a faint pattern of herbs. Under Settings, Preferences you can choose another one, choose how strongly it shows, or go back to plain white. The wood, butcher block and stone of 1.13.0 are gone again.
- On a phone, text no longer peeks out below the bar with the Save button.

## 1.12.0, 2027-01-01
- This is the look of 1.9.0. The other looks that 1.10 and 1.11 tried out are not in it.
- A collection can be shared with people, with whole households, and by a link with people who have no account. They can only look, or also add and take out recipes. Private recipes in it can be read there, but only if whoever added them is the one who shares them.
- Settings, Tools: “Why, and what helps”, next to each count, says what caused it, and offers what fixes that cause. Missing servings and times can be typed in for many recipes at once, with a suggestion for each.
- Pages that were added by an older version are read again when somebody fills in what is missing. That version read less from them. Pages that write "Serves 4 | Total time: 35 min" on one line, glue their steps together or keep their recipe in a script are read in full now.
- A new count: recipes with servings that can't be right, where one serving would have over 1,400 calories. "1 loaf" is now taken as ten slices, and "2 cups" of a sauce as unknown, where it used to say that it serves one or two.
- Steps were often called unclear when they weren't. In a test with 920 recipes, 10 are left of 54. Kitchen tools and remarks in a list of ingredients no longer count as an unknown food.
- Dinner, lunch, sauce, drink and the rest are picked better, and lunch is a tag of its own. Five more cuisines are recognized.
- A spoon of diced tomatoes puts tomatoes on the shopping list, and no longer a can. Ground cloves, fig and blueberry jam, tonic water and a few others are foods of their own.
- Every night Ladle tries out its backup, looks for damage and lost pictures, and throws away what has run out. Settings, Tools shows the result, and admins can get a mail when something is wrong.
- Security: a new password also signs out browser extensions, guessing the password on a computer that was left signed in is limited, a flood of sign-ins can't use up the memory, and large pictures and endless documents are refused. The container can't run anything from its temporary folder.
- Speed: opening the site again takes half as long, the recipe list is four times faster, duplicates are found in half a second instead of 17, and a library is exported in one second instead of 18. Changing or removing a standard name takes a moment, where it used to keep everybody waiting for ten seconds or more.
- Fractions such as ½ always have the same letters as the text next to them, and on a small phone all buttons for selected recipes are on the screen.

## 1.9.0, 2026-12-31
- Mail through Exchange Online and Microsoft 365, which stop taking passwords from programs. Ladle signs in as an app instead. Other mail services can be picked from a list.
- Whoever manages a household can invite people who have no account yet, and make them managers too. Site admins can do that for every household, and choose between member, household manager and site admin for a new person.
- Settings, Backup: everything or only a part, such as the recipes of one household or cuisine, with or without pictures. Any filter of the recipe list works. A part can be put back while the site is running, also out of a nightly backup.
- The models of an AI service are a list to choose from.
- Difficult sites are opened by a browser with an ordinary window, which fewer of them refuse. When a site asks for a person, buttons can be held and things dragged, and it remembers you after a restart. A list of such links is gone through one after another, without the extension.
- Settings, Tools: every count opens the recipes it is about, and one button fills in what is missing. A page without notes no longer counts once it was read. What didn't work is listed with the reason.
- Foods that were learned from recipes can be approved all at once, and a word can be marked as not being a food.
- An invitation no longer works when whoever made it could no longer make it.

## 1.8.1, 2026-12-29
- The ingredients under a step were worked out anew. Each stands there once, in the step where it goes in, and not again when a later step only mentions it. "1 tablespoon of the oil", "half of the cheese" and "the remaining butter" show that much. When a recipe doesn't say how much goes where, no amount is claimed.
- Headings without a colon, such as "Beef" above "2 lb beef", are no longer taken for an ingredient.
- Everything that Ladle exports can be added again without loss, one recipe or a whole book: PDF, Word, web page and JSON with photos, text and Markdown without. A .json of one recipe can be checked before it is saved.
- Picking eggs, clams, fish, sour cream and eleven other names as a filter found only part of the recipes, because there were two tags for the same thing. There is one now.
- Putting a bag of flour in the pantry no longer replaces the five pounds that are there. What can't be added up stays on the shopping list.
- The names of foods that only a private recipe has are no longer offered to other people.
- Search finds recipes by their author and site.
- Oil in a large batch of muffins counts in the nutrition as eaten, and no longer as oil for frying.
- Asking for more than fits in one go says so, where it used to leave out the rest without a word.

## 1.8.0, 2026-12-29
- Settings, Databases has a choice of nutrition tables, with a note on each: widest coverage, United States, its newest tests, United Kingdom, Australia, Canada or France.
- 235 more foods, most of them herbs, spices, Asian vegetables, seaweed, cheeses and fish. 181 foods that borrowed the values of something similar, or had a doubtful entry, got a better one.
- A food shows what every table says about it, side by side, and takes the values of the one you pick.
- A site that asks whether you are a person can be answered inside Ladle: press Open the page here. It usually lets the next link through by itself.
- When a site refuses and the browser container isn't running, the message says so, and how to start it.
- The browser container is published on GitHub too, and docker-compose.release.yml starts both without building anything.

## 1.7.0, 2026-12-29
- People can be in several households. Each household has its own people, calendar, lists, pantry, and recipes that only it can see. The menu switches between them, and the recipe list can be filtered by household.
- Every member can start a household and add people to it, under Settings, Households. Somebody who signs up by themselves gets one of their own.
- The dictionary has 1,839 foods with 9,700 spellings, twice as many as before, each with one standard name and tag.
- The nutrition of every food was worked out again from the full US and French food tables. Each says which entry it is from.
- 2,150 substitutes for 810 foods. Each says which published charts and how many published recipes stand behind it.
- Search can include recipes in which an ingredient would work as a substitute.
- The arrows for substitutes are always there, next to each ingredient that has some.
- Settings, Databases lists every source, and takes new releases of the food tables from a file. You see what would change first, and can go back.

## 1.6.0, 2026-12-29
- Substitutes for more than 490 ingredients, in the amount a recipe needs. They show only when you press Substitutes, and the Nutrition Facts change with what you pick.
- What each ingredient adds to the nutrition can be seen on the recipe page.
- The nutrition table was compared with the database of the US Department of Agriculture, and has a page of its own in Settings.
- PDF, Word, LibreOffice, RTF, e-book, mail and Safari files can be added, also scanned ones. A cookbook is split into its recipes.
- On a phone, the camera can be opened to take a photo of a recipe, page after page.
- Photos are read far better: two columns, shadows, tilted, sideways and dark ones.
- The ingredients of a step are a list below it, and only those it uses.
- Nutrition, tags, comments and details are closed sections under the recipe.
- On a phone, a long title no longer pushes the cooking view off the screen, and names in the week calendar stay whole.
- With OFFLINE=true, nothing on the internet is ever contacted.

## 1.5.0, 2026-12-29
- An About page in Settings, with the version, what is installed, and what changed.

## 1.4.1, 2026-12-29
- A long list of ingredients is shown as a whole, instead of in a box of its own.
- On a phone, the number of recipes and the sorting fit on one line.

## 1.4.0, 2026-12-29
- People can be invited by mail or with a link, and set a new password when they forget theirs.
- Recipes and shopping lists can be mailed, and downloaded as PDF, Word, web page or text.
- Imports read the notes of a recipe, and follow a link when the recipe is on another page.
- Many more ingredients, amounts and steps are read correctly.
- Nutrition can be changed, for one recipe or for a food.
- Recipe pages show only the recipe, without questions or remarks.

## 1.3.0, 2026-12-28
- Thousands of links can be added at once, also from sites that refuse other programs.
- Recipes from Paprika, Mealie and Tandoor, and many photos or saved pages at a time.
- The pantry keeps amounts, and typing suggests names everywhere.
- Nutrition Facts labels, and search by protein, fiber and more.
- Tools to read every recipe again, fill gaps, and check the library with AI.
