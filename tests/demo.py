"""Runs the site with sample recipes, for trying it out or taking pictures. python tests/demo.py [port]"""

import os
import sys
import tempfile
import threading
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests"), str(ROOT / "tests" / "fixtures")]
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="ladle-demo-"))
os.environ["ALLOW_PRIVATE_URLS"] = "1"

RECIPES = [
    (
        "Chicken tinga tacos",
        45,
        4,
        "Smoky shredded chicken with chipotle, piled into warm tortillas.",
        [
            "1 1/2 lb boneless, skinless chicken thighs",
            "1 tbsp olive oil",
            "1 onion, sliced",
            "3 cloves garlic, minced",
            "1 (14.5 oz) can fire roasted diced tomatoes",
            "2 chipotle peppers in adobo",
            "1/2 cup (120 ml) chicken broth",
            "1 tsp cumin",
            "For serving:",
            "12 corn tortillas",
            "1/2 cup organic cilantro, chopped",
            "1 avocado, sliced",
            "2 limes, cut into wedges",
        ],
        [
            "Heat the olive oil in a wide pan over medium heat. Add the onion and cook for 8 minutes, until soft.",
            "Stir in the garlic and cumin and cook for 1 minute.",
            "Add the tomatoes, chipotle and chicken broth, then blend until smooth.",
            "Add the chicken thighs, cover, and simmer for 25 minutes. Shred with two forks.",
            "Warm the tortillas, fill with chicken, and top with cilantro and avocado. Serve with the limes.",
        ],
        ["mexican", "main dish", "one-pot"],
        0,
    ),
    (
        "Lemon herb salmon",
        25,
        2,
        "Fast, bright and hard to overcook.",
        ["2 salmon fillets", "2 tbsp butter", "1 lemon", "2 cloves garlic", "1/4 cup fresh dill"],
        [
            "Heat the oven to 400°F.",
            "Melt the butter with the garlic, spoon over the salmon and bake for 12 minutes.",
            "Finish with lemon and dill.",
        ],
        ["quick", "main dish"],
        5,
    ),
    (
        "Red lentil dal",
        40,
        6,
        "A pantry dinner that freezes well.",
        [
            "2 cups red lentils",
            "1 can coconut milk",
            "1 onion",
            "1 thumb fresh ginger",
            "4 cloves garlic",
            "1 tsp ground coriander",
            "1 tsp turmeric",
            "1 bunch coriander leaves",
            "2 cups cooked rice",
        ],
        [
            "Fry the onion, ginger and garlic for 5 minutes.",
            "Add the spices, lentils and 5 cups water. Simmer for 25 minutes.",
            "Stir in the coconut milk and top with the coriander.",
        ],
        ["indian", "vegan", "soup"],
        3,
    ),
    (
        "Buttermilk pancakes",
        20,
        4,
        "",
        [
            "2 cups all-purpose flour",
            "2 cups buttermilk",
            "2 large eggs",
            "3 tbsp melted butter",
            "2 tsp baking powder",
            "1 cup blueberries",
        ],
        [
            "Whisk the dry ingredients, then stir in the buttermilk, eggs and butter.",
            "Cook on a hot griddle for 2 minutes per side.",
        ],
        ["breakfast", "kid-friendly"],
        None,
    ),
    (
        "Thai basil beef",
        20,
        4,
        "",
        [
            "1 lb ground beef",
            "1 cup basil leaves",
            "3 Thai chilies",
            "4 cloves garlic",
            "2 tbsp fish sauce",
            "2 cups jasmine rice",
        ],
        [
            "Cook the rice.",
            "Fry the garlic and chilies for 1 minute. Add the beef and cook for 6 minutes.",
            "Stir in the fish sauce and basil.",
        ],
        ["thai", "quick"],
        4,
    ),
    (
        "Greek salad",
        15,
        4,
        "",
        [
            "1 cucumber",
            "4 tomatoes",
            "1 red onion",
            "6 oz feta",
            "1/2 cup kalamata olives",
            "1/4 cup olive oil",
            "1 tsp dried oregano",
        ],
        ["Chop the vegetables.", "Toss with the oil and oregano. Top with feta and olives."],
        ["greek", "salad", "vegetarian"],
        1,
    ),
    (
        "Roast chicken with potatoes",
        95,
        5,
        "",
        [
            "1 whole chicken",
            "2 lb Yukon Gold potatoes",
            "1 lemon",
            "1 head garlic",
            "4 sprigs thyme",
            "3 tbsp butter",
        ],
        ["Heat the oven to 425°F.", "Roast for 1 hour 15 minutes.", "Rest for 15 minutes before carving."],
        ["main dish", "roasted", "comfort food"],
        2,
    ),
    (
        "Sunday bolognese",
        180,
        8,
        "",
        [
            "1 lb ground beef",
            "1/2 lb ground pork",
            "2 carrots",
            "2 stalks celery",
            "1 onion",
            "2 cans crushed tomatoes",
            "1 cup whole milk",
            "1 cup red wine",
            "1 lb tagliatelle",
        ],
        [
            "Soften the vegetables for 10 minutes.",
            "Brown the meat, then add the wine, milk and tomatoes.",
            "Simmer for 2 hours 30 minutes. Serve over the pasta.",
        ],
        ["italian", "comfort food"],
        None,
    ),
]


def fill(url):
    import make
    from conftest import Client

    c, kid = Client(url), Client(url)
    c("POST", "/api/setup", {"username": "demo", "name": "Dana", "password": "demo-pass"})
    c("POST", "/api/users", {"username": "sam", "name": "Sam", "password": "demo-pass"})
    kid("POST", "/api/login", {"username": "sam", "password": "demo-pass"})
    ids = []
    for t, total, sv, desc, ing, steps, tags, img in RECIPES:
        pics = (
            c("POST", "/api/images", files={"file": ("a.jpg", make.photo(img))})["ids"]
            if img is not None
            else []
        )
        ids.append(
            c(
                "POST",
                "/api/recipes",
                {
                    "title": t,
                    "total_min": total,
                    "servings": sv,
                    "description": desc,
                    "ingredients": ing,
                    "steps": steps,
                    "tags": tags,
                    "images": pics,
                },
            )["id"]
        )
    day = lambda n: (date.today() + timedelta(n)).isoformat()
    plan = [
        (0, 0, 0),
        (1, 1, 0),
        (2, 5, 0),
        (3, 2, 0),
        (5, 6, 0),
        (-1, 4, 1),
        (-2, 7, 1),
        (-4, 0, 1),
        (-6, 3, 1),
        (-8, 1, 1),
        (-11, 2, 1),
        (-13, 7, 1),
    ]
    c(
        "POST",
        "/api/plan",
        {
            "entries": [{"day": day(n), "recipe_id": ids[r], "made": m} for n, r, m in plan]
            + [{"day": day(4), "title": "Dinner at Mia's"}]
        },
    )
    kid(
        "POST",
        f"/api/recipes/{ids[0]}/review",
        {"rating": 5, "comment": "Doubled the chipotle. Great the next day too."},
    )
    c("POST", f"/api/recipes/{ids[1]}/review", {"rating": 4})
    c("POST", f"/api/recipes/{ids[0]}/favorite", {"on": True})
    c("POST", "/api/pantry", {"add": "olive oil, cumin, butter"})
    c("POST", "/api/collections", {"name": "Weeknight dinners", "visibility": "public", "add": ids[:5]})
    items = c("POST", "/api/lists/preview", {"recipes": [{"id": i} for i in ids[:3]]})["items"]
    lid = c("POST", "/api/lists", {"name": "This week", "items": [i for i in items if not i["in_pantry"]]})[
        "id"
    ]
    first = c.get(f"/api/lists/{lid}")["items"]
    for i in first[:2]:
        c("PATCH", f"/api/lists/{lid}/items/{i['id']}", {"checked": True})
    return ids


if __name__ == "__main__":
    import time
    import uvicorn
    from app.main import app

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9000
    srv = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=port, log_level="warning"))
    t = threading.Thread(target=srv.run)
    t.start()
    while not srv.started:
        time.sleep(0.1)
    fill(f"http://127.0.0.1:{port}")
    print(f"Open http://localhost:{port} and sign in as demo / demo-pass", flush=True)
    t.join()
