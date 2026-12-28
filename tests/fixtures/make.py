"""Sample recipe pages, one for each way a site can publish a recipe."""

import io
import json
from PIL import Image, ImageDraw


def sized_photo(name):
    """The photo for an address: "7" is a full-size one, "7-300x200" is the same dish in another size."""
    seed, _, size = name.partition("-")
    full = Image.open(io.BytesIO(photo(int(seed), (1200, 800))))
    out = io.BytesIO()
    full.resize(tuple(map(int, size.split("x"))) if size else full.size).save(out, "JPEG", quality=80)
    return out.getvalue()


def photo(seed=0, size=(1200, 900)):
    """A drawn dish seen from above, so tests need no downloaded pictures."""
    import random

    r = random.Random(seed)
    bg = [(196, 178, 150), (92, 104, 120), (214, 220, 222), (120, 86, 60), (66, 84, 74), (226, 214, 190)][
        seed % 6
    ]
    food = [
        [(206, 92, 40), (238, 176, 70), (96, 140, 60)],
        [(232, 206, 150), (120, 160, 80), (210, 60, 50)],
        [(150, 84, 46), (242, 224, 190), (80, 128, 64)],
        [(240, 200, 90), (250, 240, 220), (200, 80, 60)],
        [(98, 60, 44), (190, 130, 80), (240, 236, 228)],
        [(110, 160, 80), (240, 140, 100), (250, 230, 160)],
    ][seed % 6]
    im = Image.new("RGB", (size[0] * 2, size[1] * 2), bg)
    d = ImageDraw.Draw(im)
    w, h = im.size
    for _ in range(60):
        y = r.randrange(h)
        d.line(
            (0, y, w, y + r.randrange(-30, 30)),
            fill=tuple(max(0, c - r.randrange(4, 16)) for c in bg),
            width=r.randrange(2, 9),
        )
    cx, cy, R = w // 2 + r.randrange(-80, 80), h // 2, int(h * 0.42)
    d.ellipse((cx - R + 24, cy - R + 34, cx + R + 24, cy + R + 34), fill=tuple(int(c * 0.7) for c in bg))
    d.ellipse((cx - R, cy - R, cx + R, cy + R), fill=(247, 247, 243))
    d.ellipse(
        (cx - R * 0.8, cy - R * 0.8, cx + R * 0.8, cy + R * 0.8), fill=tuple(int(c * 0.85) for c in food[0])
    )
    for _ in range(420):
        import math

        a, q = r.random() * 6.283, R * 0.72 * math.sqrt(r.random())
        x, y, s = cx + q * math.cos(a), cy + q * math.sin(a), r.randrange(14, 58)
        c = r.choice(food)
        c = tuple(min(255, max(0, v + r.randrange(-22, 22))) for v in c)
        d.ellipse((x - s, y - s * 0.7, x + s, y + s * 0.7), fill=c)
    b = io.BytesIO()
    im.resize(size, Image.LANCZOS).save(b, "JPEG", quality=88)
    return b.getvalue()


def page(title, body, head=""):
    return f"<!doctype html><html><head><title>{title} | Test Kitchen</title>{head}</head><body><nav><ul><li>Home</li><li>Recipes</li></ul></nav><main>{body}</main><footer>Copyright</footer></body></html>"


def ld(d):
    return f'<script type="application/ld+json">{d if isinstance(d, str) else json.dumps(d)}</script>'


TACOS = {
    "@context": "https://schema.org",
    "@graph": [
        {"@type": "WebPage", "name": "Page"},
        {
            "@type": ["Recipe", "NewsArticle"],
            "name": "Chicken Tacos &amp; Lime Crema",
            "description": "<p>Quick weeknight tacos.</p>",
            "image": [{"@type": "ImageObject", "url": "/photo/0.jpg"}],
            "recipeYield": ["4", "4 servings"],
            "prepTime": "PT15M",
            "cookTime": "PT20M",
            "totalTime": "PT35M",
            "recipeCategory": "Dinner",
            "recipeCuisine": "Mexican",
            "keywords": "easy, tacos night, Weeknight",
            "suitableForDiet": "https://schema.org/GlutenFreeDiet",
            "recipeIngredient": [
                "1 1/2 lb boneless, skinless chicken thighs",
                "2 cloves garlic, minced",
                "1 tbsp olive oil",
                "1/2 cup organic cilantro, chopped",
                "8 corn tortillas",
                "1 lime, juiced",
                "1/2 cup (120 ml) sour cream",
                "Salt and pepper to taste",
                "1 cup low-sodium chicken broth",
            ],
            "recipeInstructions": [
                {
                    "@type": "HowToSection",
                    "name": "Chicken",
                    "itemListElement": [
                        {"@type": "HowToStep", "text": "Season the chicken with salt and pepper."},
                        {
                            "@type": "HowToStep",
                            "text": "Cook in the olive oil for 6 minutes on each side, add the broth and simmer for 10 minutes.",
                        },
                    ],
                },
                {
                    "@type": "HowToSection",
                    "name": "To serve",
                    "itemListElement": [
                        {"@type": "HowToStep", "text": "Mix the sour cream with the lime juice."},
                        {"@type": "HowToStep", "text": "Fill the tortillas and top with cilantro."},
                    ],
                },
            ],
            "nutrition": {"@type": "NutritionInformation", "calories": "420 kcal", "proteinContent": "34 g"},
            "author": {"@type": "Person", "name": "Sam"},
        },
    ],
}

LAYOUT = """<div class="wprm-recipe-container"><h2 class="wprm-recipe-name">Lentil Soup</h2>
<h4 class="wprm-recipe-group-name">Soup</h4><ul><li class="wprm-recipe-ingredient">&#9634; <span>1</span> <span>cup</span> red lentils</li><li class="wprm-recipe-ingredient">2 carrots, diced</li></ul>
<h4 class="wprm-recipe-group-name">Topping</h4><ul><li class="wprm-recipe-ingredient">1/4 cup coriander leaves</li></ul>
<ul><li><div class="wprm-recipe-instruction-text">Simmer lentils and carrots for 25 minutes.</div></li><li><div class="wprm-recipe-instruction-text">Top with the herbs.</div></li></ul></div>"""

# A page as busy as real ones: several photos of the dish between a logo, an ad, a face and links to other recipes.
GALLERY = """<header><img src="/photo/90.jpg" alt="Logo"></header><article>
<div class="author-box"><img src="/photo/91.jpg"></div>
<p>So good.</p><img src="/photo/10-1200x800.jpg" width="1200" height="800">
<img src="/assets/logo.png"><img src="/photo/92-100x100.jpg" width="100" height="100">
<div class="advert"><img src="/photo/93.jpg"></div>
<img src="data:image/gif;base64,R0lGOD" data-src="/photo/11.jpg">
<picture><source srcset="/photo/12-400x300.jpg 400w, /photo/12.jpg 1200w"><img src="/photo/12-400x300.jpg"
  srcset="/photo/12-400x300.jpg 400w, /photo/12.jpg 1200w"></picture>
<img src="/same-as/10.jpg"><img src="/broken.jpg"><img src="/photo/13-120x90.jpg">
<div class="related-posts"><img src="/photo/94.jpg"></div></article><aside><img src="/photo/95.jpg"></aside>"""

SOUP = {
    "@type": "Recipe",
    "name": "Tomato Soup",
    "image": "/photo/10-300x200.jpg",
    "author": [{"@type": "Person", "name": "Maya Lopez"}],
    "datePublished": "2024-03-09T08:00:00+00:00",
    "recipeIngredient": ["2 lb tomatoes", "1 onion"],
    "recipeInstructions": [
        {"@type": "HowToStep", "text": "Roast."},
        {"@type": "HowToStep", "text": "Blend."},
    ],
}

DETAILS = {
    "@type": "Recipe",
    "name": "Chili",
    "image": {"@type": "ImageObject", "url": "/photo/14.jpg", "creditText": "Lee Park"},
    "recipeIngredient": ["2 cans kidney beans", "1 lb ground beef"],
    "recipeInstructions": "Simmer.",
    "aggregateRating": {"@type": "AggregateRating", "ratingValue": "4.52", "reviewCount": "1,812"},
    "dateModified": "2025-02-03T10:00:00Z",
    "recipeCategory": "Dinner",
    "recipeCuisine": "Tex-Mex",
    "keywords": "weeknight, crowd pleaser",
    "suitableForDiet": "https://schema.org/GlutenFreeDiet",
    "cookingMethod": "Braising",
    "tool": [{"@type": "HowToTool", "name": "Dutch oven"}, "Blender"],
    "estimatedCost": "$12",
    "inLanguage": "en-US",
    "publisher": {"@type": "Organization", "name": "Test Kitchen"},
    "video": [{"@type": "VideoObject", "contentUrl": "https://example.com/v.mp4"}],
}

PAGES = {
    "/details": page("Chili", "", ld(DETAILS)),
    "/no-steps": page(
        "Dip", "", ld({"@type": "Recipe", "name": "Dip", "recipeIngredient": ["1 cup cream cheese"]})
    ),
    "/gallery": page("Tomato Soup", GALLERY, ld(SOUP)),
    "/jsonld": page("Chicken Tacos", "<p>My long story.</p>", ld(TACOS)),
    "/broken-jsonld": page(
        "Rice Bowl",
        "<p>hi</p>",
        ld(
            '<!-- {"@type":"Recipe","name":"Rice Bowl","recipeIngredient":["1 cup rice","2 eggs",],"recipeInstructions":"1. Cook the rice.\n2. Fry the eggs.\n3. Serve.",} -->'
        ),
    ),
    "/microdata": page(
        "Pancakes",
        """<div itemscope itemtype="http://schema.org/Recipe"><h1 itemprop="name">Buttermilk Pancakes</h1><img itemprop="image" src="/photo/3.jpg">
      <time itemprop="prepTime" datetime="PT10M">10 min</time><span itemprop="recipeYield">Serves 4</span><ul><li itemprop="recipeIngredient">2 cups flour</li><li itemprop="recipeIngredient">2 cups buttermilk</li><li itemprop="recipeIngredient">2 eggs</li></ul>
      <div itemprop="recipeInstructions"><ol><li>Whisk everything.</li><li>Fry for 2 minutes per side.</li></ol></div></div>""",
    ),
    "/layout": page("Lentil Soup", LAYOUT),
    "/partial": page(
        "Lentil Soup",
        LAYOUT,
        ld(
            {
                "@type": "Recipe",
                "name": "Lentil Soup",
                "recipeIngredient": ["1 cup red lentils", "2 carrots, diced", "1/4 cup coriander leaves"],
            }
        ),
    ),
    "/headings": page(
        "Grandma's Beef Stew",
        """<h1>Grandma's Beef Stew</h1><p>Such memories. It takes 2 hours.</p><h2>Why you'll love it</h2><ul><li>Cozy</li></ul><h3>Ingredients</h3><h4>For the stew</h4><ul><li>2 lbs stewing beef</li><li>3 scallions, sliced</li><li>1 cup red wine</li></ul>
      <h3>Instructions</h3><ol><li>Brown the beef.</li><li>Add wine and cook for 1 hour 30 minutes.</li></ol><h3>Comments</h3><ul><li>Loved it!</li></ul>""",
    ),
    "/story": page(
        "Our trip to Rome",
        "<h1>Our trip to Rome</h1><p>"
        + "We ate cacio e pepe with spaghetti, pecorino and black pepper. " * 12
        + "</p>",
    ),
}
