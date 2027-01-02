# Research and plan

## What was compared

| App | Known for | Gaps that shaped this build |
|---|---|---|
| Mealie | Polish, reliable link import, simple setup | Tags don't line up; editing ingredients is fiddly; confusing scaling |
| Tandoor | Depth: merging foods, aisles, private recipes, calendar feed | Dense screens; needs PostgreSQL |
| KitchenOwl | Shared shopping lists | Lighter on recipes and planning |
| Recipya | Simplicity, single container, reads photos | Smaller project, fewer planning tools |
| Norish | Link import that falls back to AI, households | Needs PostgreSQL; many features need an AI provider |
| RecipeSage | Import from link, photo, PDF or text | |

The most useful source was Mealie's own user survey (October 2024), where people wrote what they wanted in their own words.

## What people asked for, and what was built

| Request | Here |
|---|---|
| One tag per thing ("Chicken" vs "Chicken soup") | Built-in dictionary of foods and spellings; admin screen to teach and merge names |
| Amounts next to the step that uses them | Shown under each step and in the cooking view |
| Scaling by single servings; can sizes left alone | Yes, with US and metric |
| Quicker ingredient editing | One text box, with live recognition beside it |
| Check an import before saving; paste text; send saved pages | Yes, all three |
| Warn about duplicates and unsaved changes | Yes |
| Combine ingredients on shopping lists | Added up across units, grouped by aisle |
| Pantry and "what can I make?" | Yes |
| Exclude an ingredient from a search | Yes |
| Several timers, screen stays on | Yes (screen needs HTTPS) |
| Calendar feed, change tags in bulk, private recipes, share links, print | Yes |
| Read without an account | On by default |
| Mail a recipe, print it, keep it as a file | Mail from the site; PDF, Word, web page, Markdown and text, for one recipe or a whole collection |
| Invite people, reset a forgotten password | By mail, or with a link to pass on |
| Families and friends on one site, each with their own recipes | Households. People can be in several, and see the public recipes too |
| Share a collection with another family, or with somebody who has no account | With a person, a household or by link, to look or to add to |
| Know why something is missing from a recipe | Settings, Tools says what caused it, and has the button that fixes it |
| Correct the nutrition | Per recipe, and in the table of foods it is worked out from |

## Design decisions

- **SQLite, and as few containers as possible.** The browser for sites that refuse is a second one, because it is large and shows pages from anywhere. It is kept away from the data, and Ladle works without it.
- **Sites that insist on a person get one.** No server can always get in: some sites check where a request comes from, or show a puzzle. So a person can answer it, first in the browser of the server, shown inside Ladle, and only if that is refused too in their own, with a bookmark or an extension that works through the list. The server's browser has a real window but doesn't pretend: tricks to pass for somebody else break with every change of a site, and aren't fair to it.
- **Two levels of names.** A shopping list needs "chicken thighs"; a tag needs "chicken". Each food has its own name and points to one tag. Chicken broth never tags a recipe as chicken. Staples such as oil and salt have tags of their own that are searched but not shown first.
- **A recipe page shows the recipe.** No remarks, questions or guesses. Next to a step are only the ingredients it certainly uses. "Mix the sauce ingredients" gets them when the recipe says which those are, and nothing when it doesn't. What is still unclear is counted under Settings, Tools, where the original page can be read again or AI can fill it in.
- **Notes belong to the recipe.** Many sites leave them out of the data they publish for search engines, so Ladle reads them from the page itself.
- **A page about a recipe leads to the recipe.** When a page only links to one, Ladle follows the link. When it links to several, the person picks.
- **"Coriander" is read from context.** Leaves, a bunch, or "fresh" means cilantro. Ground, seeds, or no hint means the spice.
- **AI is a helper, never required.** Its answers go through the same dictionary, and any ingredient that isn't in the original text is pointed out.
- **Links to private network addresses are refused**, so the importer can't be used to reach other machines on your network.

- **Substitutes stay out of the way.** They show when somebody asks, and never become part of the recipe, its tags or a list. The label changes by the difference between the substitute and the ingredient, which also works when its numbers came from a site.
- **The pattern stays behind the text.** Pictures of wood and stone were tried and taken out again: they colored the whole page. So the grain is drawn as thin lines, in the site's own green, and each text color is measured against it.
- **Sharing a collection lets people read, and nothing more.** Only the owner of a private recipe can pass it on, so adding to somebody's collection never shows more than was meant.
- **The site looks after itself.** A backup that was never opened isn't one, so each night's is tried out before an older one goes.
- **Nutrition can be checked.** Each food names the entry of the official table behind it, and everything can be changed in the app. Of the ingredient lines in published recipes, 93% are foods with an entry of their own.
- **Substitutes say what stands behind them**, and "usual practice" when it is only that.
- **A household recipe is a private one that more people see**, not a public one with exceptions. A mistake then hides something, instead of showing it.
- **Members of a household can edit its recipes, but not take them away.** A family improves a recipe together; whoever added it decides whether it stays.
- **A photo and a PDF are the same problem:** words with places on a page. One reader puts both in order, so what is learned from one helps the other.
- **Nothing goes out by itself.** The server contacts another machine only when a person asks for it, and never with `OFFLINE=true`.
- **The cooking comes first.** A recipe page starts with the picture, a checklist of ingredients and the method step by step. Tags, ratings and where it came from are below that.
- **Photos are chosen, not guessed.** An import copies the photos in the main part of the page, leaves out logos, ads, faces and links to other recipes, and lets the person pick.

## Look

| | |
|---|---|
| Ground | White with a little green and the faint grain of a wood table, or near-black green in dark mode. Herbs, checks or plain white for who prefers that. No boxes around things that don't need one |
| Color | One green, `#1b7a43`, for what can be pressed and what is on. Tomato red only for hearts and deleting |
| Type | DM Sans. Fractions come from Source Sans 3, because DM Sans doesn't have thirds and eighths |
| Memorable part | Amounts line up in a column of their own, so a cook can scan down them |
| Wide screens | Side menu, which shrinks to icons on a tablet |
| Phones | Tabs at the bottom, within reach of a thumb, with Add in the middle |

## Left out for now

- HEIC photos from a computer (a phone turns them into JPEG itself)
- Old Word files (.doc), Excel, PowerPoint and Pages files
- The extension for Firefox and Safari; the bookmark button works there
- One recipe used as an ingredient in another
- Recipes from video links
- Single sign-on (OIDC)

## Sources

Substitutes and nutrition:

- https://extension.colostate.edu/resource/ingredient-substitutions
- https://food.unl.edu/ingredient-substitutions
- https://www.ndsu.edu/agriculture/extension/publications/ingredient-substitutions
- https://extension.illinois.edu/food/recipe-substitutions
- https://pubs.nmsu.edu/_e/E131/
- https://extension.missouri.edu/publications/mp564
- https://www.americastestkitchen.com/lessons/articles/100134-smart-everyday-substitutions
- USDA National Nutrient Database for Standard Reference, release 28 (public domain), from https://github.com/alyssaq/usda-sqlite
- CIQUAL food composition table 2025, ANSES (Open Licence 2.0)
- FoodData Central (Foundation Foods, October 2026, and FNDDS 2021-2023), CoFID 2021, AFCD Release 3, the Canadian Nutrient File 2026, and entries of the German BLS 4.0 and the Japanese table of 2023, from copies of the published files on GitHub
- The full list, with editions and terms, is in `app/sources.txt` and under Settings, Databases

Other recipe apps:

- https://mealie.io/news/surveys/2024-october/q12/ and /q13/
- https://cooklang.org/blog/42-tandoor-vs-mealie-vs-kitchenowl/ (written by a competing project)
- https://selfhosting.sh/best/recipes/
- https://github.com/reaper47/recipya
- https://github.com/FXeio/norish and https://deepwiki.com/norish-recipes/norish
- https://github.com/julianpoy/RecipeSage
- https://github.com/hhursev/recipe-scrapers
- https://docs.ollama.com/capabilities/structured-outputs
