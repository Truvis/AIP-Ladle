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

## Design decisions

- **SQLite, and as few containers as possible.** The browser for sites that refuse is a second one, because it is large and shows pages from anywhere. It is kept away from the data, and Ladle works without it.
- **Sites that insist on a person get one.** No server can always get in: some sites check where a request comes from, or show a puzzle. So the last step is the person's own browser, with an extension that works through the list.
- **Two levels of names.** A shopping list needs "chicken thighs"; a tag needs "chicken". Each food has its own name and points to one tag. Chicken broth never tags a recipe as chicken. Staples such as oil and salt have tags of their own that are searched but not shown first.
- **Unclear steps are explained, not rewritten.** Ladle shows which ingredients it thinks are meant and says so. The author's text only changes when a person agrees.
- **"Coriander" is read from context.** Leaves, a bunch, or "fresh" means cilantro. Ground, seeds, or no hint means the spice.
- **AI is a helper, never required.** Its answers go through the same dictionary, and any ingredient that isn't in the original text is pointed out.
- **Links to private network addresses are refused**, so the importer can't be used to reach other machines on your network.

- **The cooking comes first.** A recipe page starts with the picture, a checklist of ingredients and the method step by step. Tags, ratings and where it came from are below that.
- **Photos are chosen, not guessed.** An import copies the photos in the main part of the page, leaves out logos, ads, faces and links to other recipes, and lets the person pick.

## Look

| | |
|---|---|
| Ground | White, or near-black green in dark mode. No boxes around things that don't need one |
| Color | One green, `#1b7a43`, for what can be pressed and what is on. Tomato red only for hearts and deleting |
| Type | DM Sans. Fractions come from Source Sans 3, because DM Sans doesn't have thirds and eighths |
| Memorable part | Amounts line up in a column of their own, so a cook can scan down them |
| Wide screens | Side menu, which shrinks to icons on a tablet |
| Phones | Tabs at the bottom, within reach of a thumb, with Add in the middle |

## Left out for now

- HEIC photos (iPhones can send JPEG)
- The extension for Firefox and Safari; the bookmark button works there
- One recipe used as an ingredient in another
- Recipes from video links
- Single sign-on (OIDC)

## Sources

- https://mealie.io/news/surveys/2024-october/q12/ and /q13/
- https://cooklang.org/blog/42-tandoor-vs-mealie-vs-kitchenowl/ (written by a competing project)
- https://selfhosting.sh/best/recipes/
- https://github.com/reaper47/recipya
- https://github.com/FXeio/norish and https://deepwiki.com/norish-recipes/norish
- https://github.com/julianpoy/RecipeSage
- https://github.com/hhursev/recipe-scrapers
- https://docs.ollama.com/capabilities/structured-outputs
