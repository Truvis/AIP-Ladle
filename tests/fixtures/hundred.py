"""A hundred recipe pages in the twenty ways sites publish them, with what should come out of each.

One line per recipe: title | course | cuisine | total minutes | ingredients | tags those ingredients should give.
A "-" means that nothing should be claimed. The expectations were written before looking at what the app made of them.
"""

import html
import json
from pathlib import Path

HERE = Path(__file__).parent

RECIPES = """
Chicken Tikka Masala|main dish|indian|50|1 1/2 lb boneless chicken thighs; 1 cup plain yogurt; 1 (15 oz) can tomato sauce; 2 tsp garam masala; 1/4 cup chopped cilantro|chicken yogurt tomato cilantro
Classic Beef Lasagna|main dish|italian|90|1 lb ground beef; 9 lasagna noodles; 15 oz ricotta; 2 cups shredded mozzarella; 1 large egg|beef pasta ricotta mozzarella eggs
Creamy Tomato Basil Soup|soup|-|40|2 (28 oz) cans whole peeled tomatoes; 1 yellow onion, diced; 1/2 cup heavy cream; 1/4 cup fresh basil|tomato onion cream basil
Greek Salad|salad|greek|15|1 English cucumber; 1 pint cherry tomatoes; 1/2 cup Kalamata olives; 4 oz feta, cubed; 1/2 red onion|cucumber tomato olives feta onion
Blueberry Muffins|baking|-|35|2 cups all-purpose flour; 1 1/2 cups fresh blueberries; 2 eggs; 1/2 cup buttermilk|berries eggs
Shrimp Pad Thai|main dish|thai|30|8 oz flat rice noodles; 1 lb shrimp, peeled; 2 eggs; 1/4 cup chopped peanuts; 1 lime, cut into wedges|noodles shrimp eggs peanut lime
Fudgy Brownies|dessert|-|45|1 cup semisweet chocolate chips; 1/2 cup cocoa powder; 3 large eggs; 1 cup sugar|chocolate eggs
Chicken Noodle Soup|soup|-|60|1 lb chicken breast; 8 oz egg noodles; 3 carrots, sliced; 3 ribs celery; 8 cups chicken broth|chicken noodles carrot celery
Slow Cooker Pulled Pork|main dish|american|480|4 lb pork shoulder; 1 cup BBQ sauce; 1 onion, sliced; 4 cloves garlic|pork onion garlic
Guacamole|appetizer|mexican|10|3 ripe avocados; 1 lime, juiced; 1/4 cup organic cilantro; 1 jalapeño, minced|avocado lime cilantro chili pepper
Banana Bread|baking|-|70|3 very ripe bananas, mashed; 1 1/2 cups flour; 1 egg; 1/2 cup chopped walnuts|banana eggs walnut
Vegetable Stir-Fry with Tofu|main dish|-|25|14 oz extra-firm tofu; 1 red bell pepper; 2 cups broccoli florets; 1 Tbsp grated ginger|tofu bell pepper broccoli ginger
French Onion Soup|soup|french|75|4 large yellow onions; 1 baguette, sliced; 2 cups grated Gruyère; 6 cups beef stock|onion bread cheese
Caesar Salad|salad|-|20|2 heads romaine; 1/2 cup grated Parmesan; 4 anchovy fillets; 1 cup croutons; 1 egg yolk|lettuce parmesan anchovy eggs
Mushroom Risotto|main dish|italian|45|1 1/2 cups Arborio rice; 1 lb cremini mushrooms; 1/2 cup dry white wine; 1/2 cup Parmigiano-Reggiano|rice mushroom wine parmesan
Pumpkin Pie|dessert|-|80|1 (15 oz) can pumpkin puree; 1 (12 oz) can evaporated milk; 2 eggs; 1 unbaked pie crust|pumpkin eggs
Beef Tacos|main dish|mexican|25|1 lb ground beef; 8 corn tortillas; 1 cup shredded lettuce; 1 cup shredded cheddar; 1 tomato, diced|beef tortilla lettuce cheddar tomato
Baked Ziti|main dish|italian|60|1 lb ziti; 24 oz marinara sauce; 15 oz ricotta; 1 lb Italian sausage|pasta ricotta sausage
Lentil Soup|soup|-|50|1 1/2 cups brown lentils; 2 carrots; 2 stalks celery; 1 bunch kale|lentils carrot celery kale
Pancakes|breakfast|-|20|1 1/2 cups flour; 1 1/4 cups milk; 1 egg; 3 Tbsp melted butter|eggs
Beef and Broccoli|main dish|chinese|25|1 lb flank steak, thinly sliced; 4 cups broccoli florets; 1/4 cup low-sodium soy sauce; 2 tsp cornstarch|beef broccoli
Garlic Butter Salmon|main dish|-|20|4 salmon fillets; 4 cloves garlic; 2 tbsp butter; 1 lemon|salmon garlic lemon
Chili Con Carne|soup|mexican|75|2 lbs ground beef; 2 cans kidney beans; 1 can diced tomatoes; 1 green bell pepper; 2 tbsp chili powder|beef kidney beans tomato bell pepper
Hummus|appetizer|middle eastern|10|1 can chickpeas; 1/4 cup tahini; 1 lemon, juiced; 1 clove garlic|chickpeas tahini lemon garlic
Eggplant Parmesan|main dish|italian|70|2 large eggplants; 2 cups marinara; 2 cups mozzarella; 1 cup panko; 2 eggs|eggplant mozzarella eggs
Chocolate Chip Cookies|dessert|-|30|2 1/4 cups flour; 1 cup butter; 2 cups semi-sweet chocolate chips; 2 eggs|chocolate eggs
Thai Green Curry|main dish|thai|35|1 lb chicken thighs; 1 can coconut milk; 3 tbsp green curry paste; 1 cup Thai basil|chicken coconut basil
Shakshuka|breakfast|middle eastern|30|6 eggs; 1 (28 oz) can crushed tomatoes; 1 red bell pepper; 1/2 cup crumbled feta|eggs tomato bell pepper feta
Potato Leek Soup|soup|-|45|2 lb Yukon Gold potatoes; 3 leeks; 1/2 cup heavy cream; 6 cups vegetable broth|potato leek cream
Chicken Quesadillas|main dish|mexican|20|2 cups shredded chicken; 4 flour tortillas; 2 cups Monterey Jack; 2 green onions|chicken tortilla cheese green onion
Roasted Brussels Sprouts|side dish|-|30|1 1/2 lb Brussels sprouts; 3 slices bacon; 1 tbsp balsamic vinegar|brussels sprouts bacon
Apple Crisp|dessert|-|60|6 Granny Smith apples; 1 cup rolled oats; 1/2 cup brown sugar; 1 tsp cinnamon|apple oats
Spaghetti Carbonara|main dish|italian|25|12 oz spaghetti; 4 oz guanciale or pancetta; 3 egg yolks; 1 cup Pecorino Romano|pasta bacon eggs parmesan
Pho Bo|soup|vietnamese|240|2 lb beef brisket; 1 lb rice noodles; 1 (4-inch) piece ginger; 2 star anise; 1 cup bean sprouts|beef noodles ginger bean sprouts
Coleslaw|salad|american|15|1 small green cabbage; 2 carrots; 1/2 cup mayonnaise; 1 tbsp apple cider vinegar|cabbage carrot
Mashed Potatoes|side dish|-|35|3 lb russet potatoes; 1/2 cup butter; 1 cup whole milk|potato
Teriyaki Chicken|main dish|japanese|30|1 1/2 lbs chicken thighs; 1/2 cup soy sauce; 2 tbsp honey; 1 tsp sesame seeds; 2 scallions|chicken sesame seeds green onion
Lemon Bars|dessert|-|60|1 cup butter; 2 cups flour; 4 eggs; 2/3 cup fresh lemon juice|eggs lemon
Butternut Squash Soup|soup|-|55|1 butternut squash; 1 onion; 1 can coconut milk; 1 tsp ground ginger|squash onion coconut
Falafel|main dish|middle eastern|40|2 cups dried chickpeas; 1 cup parsley; 1/2 cup cilantro; 1 onion; 4 cloves garlic|chickpeas parsley cilantro onion garlic
Jambalaya|main dish|cajun|55|12 oz andouille sausage; 1 lb shrimp; 1 1/2 cups long-grain rice; 1 green bell pepper; 2 stalks celery|sausage shrimp rice bell pepper celery
Overnight Oats|breakfast|-|10|1/2 cup old-fashioned oats; 1/2 cup almond milk; 1 tbsp chia seeds; 1/4 cup raspberries|oats berries
Tzatziki|sauce|greek|15|1 cup Greek yogurt; 1 cucumber, grated; 1 tbsp chopped dill; 1 clove garlic|yogurt cucumber dill garlic
Fish Tacos|main dish|mexican|30|1 lb tilapia; 8 corn tortillas; 2 cups shredded red cabbage; 1 avocado; 1 lime|white fish tortilla cabbage avocado lime
Moroccan Chicken Tagine|main dish|moroccan|80|8 bone-in chicken thighs; 1 cup dried apricots; 1/2 cup green olives; 1 can chickpeas|chicken apricot olives chickpeas
Cinnamon Rolls|baking|-|150|4 cups bread flour; 2 1/4 tsp yeast; 4 oz cream cheese; 1 egg|cream cheese eggs
Clam Chowder|soup|american|45|3 cans chopped clams; 1 lb potatoes; 4 slices bacon; 2 cups half-and-half|clams potato bacon cream
Kung Pao Chicken|main dish|chinese|30|1 lb chicken breast, diced; 8 dried red chilies; 1/2 cup roasted peanuts; 4 scallions|chicken chili pepper peanut green onion
Avocado Toast|breakfast|-|10|2 slices sourdough bread; 1 ripe avocado; 2 eggs; red pepper flakes|bread avocado eggs
Tiramisu|dessert|italian|30|24 ladyfingers; 16 oz mascarpone; 4 eggs; 1 cup strong espresso; 2 tbsp cocoa powder|cheese eggs coffee chocolate
Pot Roast|main dish|american|210|3 lb chuck roast; 1 lb baby potatoes; 4 carrots; 2 sprigs rosemary; 1 cup red wine|beef potato carrot rosemary wine
Quinoa Black Bean Salad|salad|-|25|1 cup quinoa; 1 can black beans; 1 cup corn; 1/2 cup cilantro; 2 limes|quinoa black beans corn cilantro lime
Bibimbap|main dish|korean|45|8 oz ground beef; 4 cups cooked rice; 2 cups spinach; 4 eggs; 2 tbsp gochujang; 1 carrot|beef rice spinach eggs carrot
Air Fryer Chicken Wings|appetizer|-|30|2 lb chicken wings; 1 tbsp baking powder; 1/2 cup Buffalo sauce|chicken
Zucchini Bread|baking|-|70|2 cups grated zucchini; 3 cups flour; 3 eggs; 1 cup chopped pecans|zucchini eggs pecan
Chicken Enchiladas|main dish|mexican|50|3 cups cooked shredded chicken; 10 flour tortillas; 2 cups enchilada sauce; 2 cups Mexican blend cheese|chicken tortilla cheese
Minestrone|soup|italian|50|1 can cannellini beans; 1 zucchini; 1 cup ditalini; 1 can diced tomatoes; 2 cups spinach|white beans zucchini pasta tomato spinach
Bruschetta|appetizer|italian|15|1 baguette; 6 Roma tomatoes; 1/4 cup basil; 2 cloves garlic|bread tomato basil garlic
Beef Stroganoff|main dish|-|35|1 1/2 lb sirloin steak; 8 oz mushrooms; 1 cup sour cream; 12 oz egg noodles|beef mushroom cream noodles
Peanut Butter Cookies|dessert|-|25|1 cup creamy peanut butter; 1 cup sugar; 1 egg|peanut butter eggs
Meatloaf|main dish|american|75|2 lb ground beef; 1 cup breadcrumbs; 2 eggs; 1 onion; 1/2 cup ketchup|beef eggs onion
Cobb Salad|salad|american|25|2 cups cooked chicken; 6 slices bacon; 2 hard-boiled eggs; 1 avocado; 1/2 cup blue cheese; 1 head romaine|chicken bacon eggs avocado blue cheese lettuce
Strawberry Shortcake|dessert|-|45|2 lb strawberries; 2 cups flour; 1 cup heavy whipping cream|berries cream
Instant Pot Beef Stew|soup|-|60|2 lb stew meat; 1 lb red potatoes; 3 carrots; 2 tbsp tomato paste; 1 cup frozen peas|beef potato carrot peas
Miso Soup|soup|japanese|15|4 cups dashi; 3 tbsp white miso paste; 8 oz silken tofu; 2 scallions; 1 sheet nori|miso tofu green onion seaweed
Chicken Parmesan|main dish|italian|45|2 chicken breasts; 1 cup panko; 1/2 cup Parmesan; 1 cup marinara; 4 oz fresh mozzarella|chicken parmesan mozzarella
Stuffed Bell Peppers|main dish|-|60|6 bell peppers; 1 lb ground turkey; 1 cup cooked rice; 1 can diced tomatoes|bell pepper turkey rice tomato
Pesto Pasta|main dish|italian|20|1 lb penne; 2 cups basil; 1/3 cup pine nuts; 1/2 cup Parmesan; 2 cloves garlic|pasta basil pine nuts parmesan garlic
Mango Smoothie|drink|-|5|1 cup frozen mango; 1 banana; 1/2 cup Greek yogurt; 1 cup orange juice|mango banana yogurt orange
Corned Beef Hash|breakfast|-|35|2 cups corned beef; 3 russet potatoes; 1 onion; 4 eggs|beef potato onion eggs
Black Bean Burgers|sandwich|american|35|2 cans black beans; 1/2 cup panko; 1 egg; 4 brioche buns|black beans eggs bread
Lamb Gyros|sandwich|greek|40|1 lb ground lamb; 4 pitas; 1 tomato; 1/2 red onion; 1 cup tzatziki|lamb bread tomato onion
Macaroni and Cheese|main dish|american|40|1 lb elbow macaroni; 4 cups sharp cheddar; 2 cups milk; 1/4 cup flour|pasta cheddar
Gazpacho|soup|spanish|20|2 lb ripe tomatoes; 1 cucumber; 1 green bell pepper; 1 clove garlic; 2 tbsp sherry vinegar|tomato cucumber bell pepper garlic
Seafood Paella|main dish|spanish|60|1 lb mussels; 1 lb shrimp; 2 cups bomba rice; 1 pinch saffron; 1 cup peas|mussels shrimp rice peas
Carrot Cake|dessert|-|75|3 cups grated carrots; 4 eggs; 8 oz cream cheese; 1 cup walnuts; 1/2 cup crushed pineapple|carrot eggs cream cheese walnut pineapple
Deviled Eggs|appetizer|american|25|12 large eggs; 1/4 cup mayonnaise; 1 tsp Dijon mustard; paprika|eggs
Ramen with Soft Eggs|soup|japanese|40|4 packages ramen noodles; 4 eggs; 8 cups chicken stock; 1 cup shiitake mushrooms; 2 baby bok choy|noodles eggs mushroom bok choy
Cauliflower Tacos|main dish|mexican|35|1 head cauliflower; 8 corn tortillas; 1 cup cabbage; 1/4 cup cilantro leaves|cauliflower tortilla cabbage cilantro
Chana Masala|main dish|indian|40|2 cans chickpeas; 1 can crushed tomatoes; 1 onion; 1 inch ginger; 2 tbsp coriander leaves|chickpeas tomato onion ginger cilantro
Grilled Pork Chops|main dish|-|25|4 bone-in pork chops; 2 tbsp olive oil; 1 tsp dried thyme; 3 cloves garlic|pork thyme garlic
Cheesecake|dessert|-|90|32 oz cream cheese; 1 1/2 cups graham cracker crumbs; 4 eggs; 1 cup sour cream|cream cheese eggs cream
Split Pea Soup with Ham|soup|-|100|1 lb dried split peas; 1 ham hock; 2 carrots; 2 ribs celery|split peas ham carrot celery
Turkey Meatballs|main dish|-|30|1 1/2 lb ground turkey; 1/2 cup breadcrumbs; 1 egg; 2 tbsp parsley|turkey eggs parsley
Waldorf Salad|salad|american|15|2 apples; 1 cup grapes; 1/2 cup walnuts; 2 stalks celery|apple grape walnut celery
Key Lime Pie|dessert|-|40|1 can sweetened condensed milk; 4 egg yolks; 1/2 cup key lime juice; 1 graham cracker crust|eggs lime
Gumbo|soup|cajun|120|1 lb andouille sausage; 1 lb okra; 2 cups cooked chicken; 1 green pepper; 1 onion|sausage okra chicken bell pepper onion
Caprese Salad|salad|italian|10|3 heirloom tomatoes; 8 oz fresh mozzarella; 1 cup basil leaves|tomato mozzarella basil
Fried Rice|main dish|chinese|20|4 cups day-old rice; 2 eggs; 1 cup frozen peas and carrots; 3 green onions|rice eggs green onion mixed vegetables
Dal Tadka|main dish|indian|40|1 cup red lentils; 1 tomato; 1 tsp cumin seeds; 2 green chilies; 2 tbsp fresh coriander|lentils tomato chili pepper cilantro
Swedish Meatballs|main dish|-|45|1 lb ground beef; 1/2 lb ground pork; 1/2 cup heavy cream; 1/2 tsp allspice|beef pork cream
Spinach Artichoke Dip|appetizer|-|30|10 oz frozen spinach; 1 can artichoke hearts; 8 oz cream cheese; 1/2 cup Parmesan|spinach artichoke cream cheese parmesan
Crab Cakes|main dish|american|30|1 lb lump crab meat; 1/2 cup panko; 1 egg; 1 tsp Old Bay; 1 lemon|crab eggs lemon
Beef Bourguignon|main dish|french|200|3 lb beef chuck; 1 bottle red wine; 8 oz pearl onions; 1 lb mushrooms; 4 slices bacon|beef wine onion mushroom bacon
Rice Pudding|dessert|-|45|1/2 cup white rice; 4 cups milk; 1/3 cup raisins; 1 cinnamon stick|rice raisins
Tuna Salad Sandwich|sandwich|-|10|2 cans tuna in water; 1/4 cup mayo; 1 stalk celery; 4 slices whole wheat bread|tuna celery bread
Veggie Lasagna|main dish|italian|80|12 lasagna sheets; 2 zucchini; 1 eggplant; 15 oz ricotta; 5 oz baby spinach|pasta zucchini eggplant ricotta spinach
Tom Kha Gai|soup|thai|35|1 lb chicken breast; 2 cans coconut milk; 2 stalks lemongrass; 1 inch galangal; 2 limes|chicken coconut lemongrass galangal lime
Gingerbread Cookies|dessert|-|50|3 cups flour; 1/2 cup molasses; 1 egg; 1 tbsp ground ginger|eggs
Cobbler with Peaches|dessert|-|60|8 ripe peaches; 1 cup flour; 1 cup sugar; 1/2 cup butter|peach
""".strip().splitlines()

STEPS = [
    "Prepare all the ingredients and heat the oven or pan.",
    "Combine everything in a large bowl & season with salt.",
    "Cook until done, about 20 minutes, stirring now and then.",
    "Rest for 5 minutes, then serve.",
]
AUTHORS = ["Maya Lopez", "Tom O'Neil", "Zoë Ångström", "J. Kenji", "Priya Raman"]
ITEMS = []
for _number, _line in enumerate(RECIPES):
    _title, _course, _cuisine, _time, _lines, _tags = _line.split("|")
    ITEMS.append(
        {
            "number": _number,
            "title": _title,
            "course": None if _course == "-" else _course,
            "cuisine": None if _cuisine == "-" else _cuisine,
            "total": int(_time),
            "servings": 2 + _number % 7,
            "author": AUTHORS[_number % 5],
            "published": f"20{10 + _number % 15}-0{1 + _number % 9}-1{_number % 10}",
            "ingredients": _lines.split("; "),
            "tags": _tags,
        }
    )

NOISE = """<header><img src="/photo/900.jpg" class="site-logo"><nav><ul><li>1 cup of Home</li><li>Recipes</li></ul></nav></header>
<p>I have loved this ever since my trip in 2009. It takes 5 minutes to tell the story, so here goes.</p>"""
FOOT = """<div class="related-posts"><h3>More recipes</h3><ul><li>10 cups Soup</li></ul></div>
<section id="comments"><h2>Comments</h2><ol><li>I used 2 eggs and it was great!</li></ol></section><footer><p>(c) Site</p></footer>"""


def _page(item, body="", head="", style=""):
    """A whole page around a recipe, with the usual clutter."""
    title = html.escape(item["title"])
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><title>{title} - Site {style}</title>{head}</head>'
        f"<body>{NOISE}<article>{body}</article>{FOOT}</body></html>"
    )


def _script(data):
    """Published data, as a script tag."""
    text = data if isinstance(data, str) else json.dumps(data)
    return f'<script type="application/ld+json">{text}</script>'


def _data(item, **changes):
    """A recipe in schema.org form, as most sites publish it. `changes` replaces parts; None leaves a part out."""
    data = {
        "@context": "https://schema.org",
        "@type": "Recipe",
        "name": item["title"],
        "image": [f"/photo/{item['number']}.jpg"],
        "author": {"@type": "Person", "name": item["author"]},
        "datePublished": item["published"] + "T10:00:00+00:00",
        "recipeYield": f"{item['servings']} servings",
        "totalTime": f"PT{item['total']}M",
        "recipeIngredient": item["ingredients"],
        "recipeInstructions": [{"@type": "HowToStep", "text": step} for step in STEPS],
        **changes,
    }
    return {name: value for name, value in data.items() if value is not None}


def _lis(rows, attributes=""):
    """Rows as list items."""
    return "".join(f"<li {attributes}>{html.escape(row)}</li>" for row in rows)


def _head(item):
    """Author, date and picture as page details, for the styles without published data."""
    return (
        f'<meta name="author" content="{html.escape(item["author"])}">'
        f'<meta property="article:published_time" content="{item["published"]}T08:00:00Z">'
        f'<meta property="og:image" content="/photo/{item["number"]}.jpg">'
    )


def _facts(item):
    """Time and servings in words, as older blogs write them."""
    return f"<p>Total Time: {item['total']} minutes</p><p>Serves {item['servings']}</p>"


def style_0(item):
    """The most used WordPress plugins: a graph in which the author is somewhere else, with steps in sections."""
    person = {"@type": "Person", "@id": "#author", "name": item["author"]}
    half = [{"@type": "HowToStep", "text": step} for step in STEPS]
    sections = [
        {"@type": "HowToSection", "name": "Cook", "itemListElement": half[:2]},
        {"@type": "HowToSection", "name": "Serve", "itemListElement": half[2:]},
    ]
    recipe = _data(item, author={"@id": "#author"}, recipeInstructions=sections)
    return _page(item, "", _script({"@graph": [{"@type": "WebPage", "name": "Page"}, person, recipe]}))


def style_1(item):
    """Large magazine sites: a list, several types, picture objects, and labels."""
    labels = {"recipeCategory": [item["course"].title()] if item["course"] else None}
    labels["recipeCuisine"] = [item["cuisine"].title()] if item["cuisine"] else None
    picture = {"@type": "ImageObject", "url": f"/photo/{item['number']}.jpg", "width": 1200}
    data = _data(item, image=picture, aggregateRating={"ratingValue": "4.6", "ratingCount": "812"}, **labels)
    return _page(item, "", _script([{**data, "@type": ["Recipe", "NewsArticle"]}]))


def style_2(item):
    """Newspaper sites: prep and cook time apart, the number of servings alone."""
    prep = item["total"] // 5
    times = {"totalTime": None, "prepTime": f"PT{prep}M", "cookTime": f"PT{item['total'] - prep}M"}
    return _page(item, "", _script(_data(item, recipeYield=item["servings"], **times)))


def style_3(item):
    """The recipe inside the article."""
    return _page(item, "", _script({"@type": "Article", "headline": "A story", "mainEntity": _data(item)}))


def style_4(item):
    """The method as one text with line breaks."""
    return _page(item, "", _script(_data(item, recipeInstructions="\n".join(STEPS))))


def style_5(item):
    """The method as HTML."""
    steps = "<ol>" + _lis(STEPS) + "</ol>"
    return _page(item, "", _script(_data(item, recipeInstructions=steps)))


def style_6(item):
    """Published data that isn't valid: a comma too many, a raw line break, and a comment around it."""
    text = json.dumps(_data(item))[:-1] + ',"description":"Line one\nline two",}'
    return _page(item, "", _script(f"<!-- {text} -->"))


def style_7(item):
    """Everything escaped twice."""
    twice = lambda text: html.escape(html.escape(text))
    steps = [{"@type": "HowToStep", "text": f"<p>{twice(step)}</p>"} for step in STEPS]
    lines = [twice(line) for line in item["ingredients"]]
    return _page(item, "", _script(_data(item, recipeIngredient=lines, recipeInstructions=steps)))


def style_8(item):
    """Microdata: the same information as attributes on the page."""
    body = f"""<div itemscope itemtype="https://schema.org/Recipe"><h1 itemprop="name">{html.escape(item["title"])}</h1>
    <span itemprop="author" itemscope itemtype="https://schema.org/Person"><span itemprop="name">{html.escape(item["author"])}</span></span>
    <meta itemprop="datePublished" content="{item["published"]}"><img itemprop="image" src="/photo/{item["number"]}.jpg">
    <time itemprop="totalTime" datetime="PT{item["total"]}M">a while</time><span itemprop="recipeYield">Serves {item["servings"]}</span>
    <ul>{_lis(item["ingredients"], 'itemprop="recipeIngredient"')}</ul>
    <div itemprop="recipeInstructions"><ol>{_lis(STEPS)}</ol></div></div>"""
    return _page(item, body)


def style_9(item):
    """RDFa: the same idea with other attributes."""
    body = f"""<div vocab="http://schema.org/" typeof="Recipe"><h1 property="name">{html.escape(item["title"])}</h1>
    <span property="author">{html.escape(item["author"])}</span><meta property="datePublished" content="{item["published"]}">
    <img property="image" src="/photo/{item["number"]}.jpg"><meta property="totalTime" content="PT{item["total"]}M">
    <span property="recipeYield">{item["servings"]} servings</span><ul>{_lis(item["ingredients"], 'property="recipeIngredient"')}</ul>
    <div property="recipeInstructions"><ol>{_lis(STEPS)}</ol></div></div>"""
    return _page(item, body)


def style_10(item):
    """A WP Recipe Maker card without published data. Amount, unit and name are separate."""
    row = (
        lambda line: '<li class="wprm-recipe-ingredient">'
        + "".join(f"<span>{html.escape(part)}</span> " for part in line.split(" ", 1))
        + "</li>"
    )
    body = f"""<h1>{html.escape(item["title"])}</h1><div class="wprm-recipe-container"><h2 class="wprm-recipe-name">{html.escape(item["title"])}</h2>
    {_facts(item)}<ul>{"".join(map(row, item["ingredients"]))}</ul>
    <ul>{"".join(f'<li><div class="wprm-recipe-instruction-text">{html.escape(step)}</div></li>' for step in STEPS)}</ul></div>"""
    return _page(item, body, _head(item))


def style_11(item):
    """A Tasty Recipes card without published data."""
    body = f"""<h1>{html.escape(item["title"])}</h1><div class="tasty-recipes"><h2 class="tasty-recipes-title">{html.escape(item["title"])}</h2>
    {_facts(item)}<div class="tasty-recipes-ingredients"><ul>{_lis(item["ingredients"])}</ul></div>
    <div class="tasty-recipes-instructions"><ol>{_lis(STEPS)}</ol></div></div>"""
    return _page(item, body, _head(item))


def style_12(item):
    """A Mediavine Create card without published data."""
    body = f"""<h1>{html.escape(item["title"])}</h1><section class="mv-create-card"><h2 class="mv-create-title">{html.escape(item["title"])}</h2>
    {_facts(item)}<div class="mv-create-ingredients"><ul>{_lis(item["ingredients"])}</ul></div>
    <div class="mv-create-instructions"><ol>{_lis(STEPS)}</ol></div></section>"""
    return _page(item, body, _head(item))


def style_13(item):
    """An older blog: only headings and lists."""
    body = f"""<h1>{html.escape(item["title"])}</h1>{_facts(item)}<h2>Ingredients</h2><ul>{_lis(item["ingredients"])}</ul>
    <h2>Directions</h2><ol>{_lis(STEPS)}</ol>"""
    return _page(item, body, _head(item))


def style_14(item):
    """A hand-typed page: bold words and line breaks."""
    lines = "<br>".join(html.escape(line) for line in item["ingredients"])
    steps = "".join(f"<p>{number}. {html.escape(step)}</p>" for number, step in enumerate(STEPS, 1))
    body = f"""<h1>{html.escape(item["title"])}</h1>{_facts(item)}<p><strong>Ingredients:</strong></p><p>{lines}</p>
    <p><strong>Method:</strong></p>{steps}"""
    return _page(item, body, _head(item))


def style_15(item):
    """Microformats."""
    body = f"""<div class="h-recipe"><h1 class="p-name">{html.escape(item["title"])}</h1>{_facts(item)}
    <ul>{"".join(f'<li class="p-ingredient">{html.escape(line)}</li>' for line in item["ingredients"])}</ul>
    <div class="e-instructions"><ol>{_lis(STEPS)}</ol></div></div>"""
    return _page(item, body, _head(item))


def style_16(item):
    """Published data for several recipes: this one, and shorter ones that are only linked to."""
    other = {
        "@type": "Recipe",
        "name": "Something Else",
        "recipeIngredient": ["1 cup beans"],
        "image": "/photo/901.jpg",
    }
    return _page(item, "", _script({"@type": "ItemList", "itemListElement": [other]}) + _script(_data(item)))


def style_17(item):
    """Long forms of times, a range of servings, and lines with bullets and double spaces."""
    hours, rest = divmod(item["total"], 60)
    lines = [f"▢  {line.replace(' ', '  ', 1)}" for line in item["ingredients"]]
    changes = {"totalTime": f"P0DT{hours}H{rest}M0S", "recipeYield": [str(item["servings"]), "Serves a few"]}
    return _page(item, "", _script(_data(item, recipeIngredient=lines, **changes)))


def style_18(item):
    """Only half is published; the method is in the page."""
    body = f"<h2>Instructions</h2><ol>{_lis(STEPS)}</ol>"
    return _page(
        item,
        f"<h2>Ingredients</h2><ul>{_lis(item['ingredients'])}</ul>{body}",
        _script(_data(item, recipeInstructions=[])),
    )


def style_19(item):
    """An old page in a Western European encoding, with fractions as single characters."""
    swap = {"1/2": "½", "1/4": "¼", "3/4": "¾"}
    lines = [line.replace("1 1/2", "1½") for line in item["ingredients"]]
    for old, new in swap.items():
        lines = [line.replace(old, new) for line in lines]
    page = _page(item, "", _script(json.dumps(_data(item, recipeIngredient=lines), ensure_ascii=False)))
    return page.replace('charset="utf-8"', 'charset="iso-8859-1"').encode("iso-8859-1", "xmlcharrefreplace")


STYLES = [globals()[f"style_{number}"] for number in range(20)]


def page(number):
    """The page of one recipe. Its style goes by its number, so every style comes five times."""
    return STYLES[number % len(STYLES)](ITEMS[number])
