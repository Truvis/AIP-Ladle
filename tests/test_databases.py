"""Settings, Databases: what there is, loading newer tables of foods, and going back.

The files here are small ones in the shape that the USDA and ANSES publish them in.
"""

import io
import json
import time
import zipfile

import pytest

from app import data, databases, db, nutrition, reference, substitutes, tables, vocab

ONIONS = {  # the Foundation entry for onions, with other calories than now
    "foodClass": "FinalFood",
    "description": "Onions, yellow, raw",
    "ndbNumber": 100253,
    "fdcId": 790646,
    "dataType": "Foundation",
    "publicationDate": "12/18/2025",
    "foodCategory": {"description": "Vegetables and Vegetable Products"},
    "foodNutrients": [
        {"type": "FoodNutrient", "nutrient": {"id": 1000 + n, "number": number}, "amount": amount}
        for n, (number, amount) in enumerate(
            [
                ("958", 33.0),
                ("204", 0.05),
                ("205", 8.61),
                ("291", 2.71),
                ("269.3", 5.82),
                ("203", 0.83),
                ("307", 1.0),
            ]
        )
    ],
    "foodPortions": [{"amount": 1.0, "gramWeight": 143.0, "modifier": "", "measureUnit": {"name": "whole"}}],
}
# A food that Foundation Foods didn't have. Its number is that of the older table, so Ladle knows what it is.
NEW = {**ONIONS, "description": "Shallots, raw, new", "ndbNumber": 11677, "fdcId": 2727000}
BROKEN = {**ONIONS, "description": "Nothing known", "ndbNumber": 100998, "foodNutrients": []}


def zipped(files):
    """A zip in memory: {name: text or bytes}."""
    made = io.BytesIO()
    with zipfile.ZipFile(made, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return made.getvalue()


def usda_csv(folder="FoodData_Central_foundation_food_csv_2025-12-18/"):
    """The same onion in the CSV files, with another food that isn't one of the three kinds."""
    files = {
        "food.csv": '"fdc_id","data_type","description","food_category_id","publication_date"\n'
        '"790646","foundation_food","Onions, yellow, raw","11","2025-12-18"\n'
        '"1","sub_sample_food","Onion of a shop","11","2025-12-18"\n'
        '"5","branded_food","Onion rings","","2025-12-18"\n',
        "nutrient.csv": '"id","name","unit_name","nutrient_nbr","rank"\n"2048","Energy (specific)","KCAL","958","1"\n'
        '"1004","Fat","G","204","1"\n"1005","Carbohydrate","G","205","1"\n"1003","Protein","G","203","1"\n'
        '"1093","Sodium","MG","307","1"\n"1090","Magnesium","MG","304","1"\n',
        "food_nutrient.csv": '"id","fdc_id","nutrient_id","amount"\n"1","790646","2048","33"\n"2","790646","1004","0.05"\n'
        '"3","790646","1005","8.61"\n"4","790646","1003","0.83"\n"5","790646","1090","9"\n"6","5","2048","400"\n',
        "food_category.csv": '"id","code","description"\n"11","1100","Vegetables and Vegetable Products"\n',
        "foundation_food.csv": '"fdc_id","NDB_number","footnote"\n"790646","100253",""\n',
        "measure_unit.csv": '"id","name"\n"1000","cup"\n',
        "food_portion.csv": '"id","fdc_id","seq_num","amount","measure_unit_id","portion_description","modifier","gram_weight"\n'
        '"1","790646","1","1.0","1000","","chopped","160"\n',
    }
    return zipped({folder + name: text for name, text in files.items()})


def ciqual_excel():
    """An Excel file like CIQUAL's: headings with line breaks, "<" and commas, and texts that are kept apart."""
    heads = [
        "alim_grp_nom_eng", "alim_ssgrp_nom_eng", "alim_code", "alim_nom_eng",
        "Energy,\nRegulation\nEU No 1169\n2011 (kJ\n100g)", "Energy,\nRegulation\nEU No 1169\n2011 (kcal\n100g)",
        "Protein\n(g\n100g)", "Protein,\ncrude, N x\n6.25 (g\n100g)", "Carbohydrate\n(g\n100g)", "Fat\n(g\n100g)",
        "Sugars\n(g\n100g)", "Fibres\n(g\n100g)", "FA\nsaturated\n(g\n100g)", "Cholesterol\n(mg\n100g)", "Sodium\n(mg\n100g)",
    ]  # fmt: skip
    row = [
        "vegetables",
        "raw",
        "20034",
        "Onion, raw",
        "150",
        "36",
        "1,1",
        "1,2",
        "6,25",
        "0,4",
        "4,1",
        "1,7",
        "< 0,01",
        "traces",
        "3",
    ]
    texts = [*heads, *row]
    cell = lambda column, line, number: f'<c r="{chr(65 + column)}{line}" t="s"><v>{number}</v></c>'
    space = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rows = "".join(
        f'<row r="{line + 1}">{"".join(cell(i, line + 1, i + line * len(heads)) for i in range(len(heads)))}</row>'
        for line in range(2)
    )
    shared = "".join(f"<si><t>{text.replace('<', '&lt;')}</t></si>" for text in texts)
    return zipped(
        {
            "xl/sharedStrings.xml": f"<sst {space}>{shared}</sst>",
            "xl/worksheets/sheet1.xml": f"<worksheet {space}><sheetData>{rows}</sheetData></worksheet>",
        }
    )


@pytest.fixture
def boss(people):
    """The admin, on a site that has the databases of the app again afterwards."""
    yield people["admin"]
    import shutil

    shutil.rmtree(data.folder("current").parent, ignore_errors=True)
    nutrition.forget_table()
    reference.table.cache_clear()
    substitutes.backing.cache_clear()
    with db.session() as con:
        con.execute("DELETE FROM settings WHERE key='nutrition_table'")
        con.execute("UPDATE settings SET value=? WHERE key='vocab_version'", (str(vocab.VERSION),))
        substitutes.load(con)
        nutrition.load_own(con)
    settled(people["admin"])


def settled(boss):
    """Wait until the job that goes over the recipes is done."""
    for _ in range(300):
        jobs = boss.get("/api/tools")["jobs"]
        if not any(job["state"] == "running" for job in jobs):
            return jobs
        time.sleep(0.1)
    raise AssertionError("the job never ended")


def send(boss, name, content, status=200):
    """Upload a file the way the page does."""
    address, headers = f"{boss.base}/api/databases/update?name={name}", {"X-Ladle": "1"}
    answer = boss.s.post(address, data=content, headers=headers)
    assert answer.status_code == status, answer.text
    return answer.json()


def test_what_there_is(boss, people):
    said = boss.get("/api/databases")
    assert said["foods"]["foods"] > 1800 and said["foods"]["names"] > 8000
    assert said["nutrition"]["own"] > 1300
    assert said["reference"] > 28_000
    assert said["substitutes"]["count"] > 1800 and said["substitutes"]["recipes"] > 1200
    assert {source["key"] for source in said["sources"]} >= {
        *tables.CHOICES,
        *tables.HELPERS,
        "csu",
        "recipes",
    } - {"all"}
    assert said["loaded"] is said["waiting"] is None
    people["ana"]("GET", "/api/databases", status=403)
    people["guest"]("GET", "/api/databases", status=401)


def test_every_source_is_complete_and_used():
    """Each has all its parts, and the charts that substitutes name are all in the list."""
    sources = {source["key"]: source for source in data.sources()}
    for source in sources.values():
        assert all(source.values()) and source["url"].startswith("https://"), source
        assert set(source["used"]) <= {"nutrition", "substitutes", "foods"}
    named = {chart for one in substitutes.backing().values() for chart in one["charts"]}
    assert named == {key for key, one in sources.items() if "substitutes" in one["used"]} - {"recipes"}


def test_every_substitute_says_where_it_is_from():
    """Nine in ten have a published chart or recipes behind them, or are mixed from what the food is made of."""
    names = {
        (food, instead): " + " in instead
        for food, _, _, instead, _ in substitutes.read_seed()
        if not instead.endswith(f" {food}")  # a list for several foods has some of them in it
    }
    backed = substitutes.backing()
    count = sum(pair in backed or mixed for pair, mixed in names.items())
    assert count > 0.9 * len(names), count / len(names)
    assert all(one["charts"] or one["recipes"] >= 2 for one in backed.values())


def choose(boss, table):
    """Put an official table first, and wait until the recipes are done."""
    boss("PUT", "/api/databases/table", {"table": table})
    settled(boss)


@pytest.mark.parametrize("table", tables.CHOICES)
def test_putting_another_table_first(boss, people, table):
    """The recipes follow, foods that the table hasn't got keep their values, and so does what somebody filled in."""
    entry = reference.table()
    recipe = {
        "title": "Leeks",
        "servings": 1,
        "ingredients": ["100 g leeks", "100 g lemon myrtle"],
        "steps": ["Eat."],
    }
    rid = people["ana"]("POST", "/api/recipes", recipe)["id"]
    names = {food["name"]: food["id"] for food in boss.get("/api/nutrition")["foods"]}
    widest = {name: nutrition.built_in(name)[0] for name in ("lemon myrtle", "leek", "peas")}
    boss(
        "PUT",
        f"/api/names/food/{names['peas']}/facts",
        {"values": {"calories": 77, "carbs": 15, "protein": 4}},
    )
    choose(boss, table)
    said = {one["key"]: one for one in boss.get("/api/databases")["tables"]}
    assert [key for key, one in said.items() if one["chosen"]] == [table]
    assert said[table]["note"] and (table == "all" or 150 < said[table]["covers"] <= said[table]["entries"])
    codes = {"all": "c20039", "usda": "u11246", "foundation": "u11246", "cofid": "k13-624", "afcd": "a005164"}
    code = {**codes, "cnf": "n2396", "ciqual": "c20039"}[table]
    leek = nutrition.built_in("leek")[0]
    assert leek["calories"] == pytest.approx(entry[code].numbers[0], abs=0.5)
    assert nutrition.source_of("leek").startswith(code)
    assert nutrition.built_in("lemon myrtle")[0] == widest["lemon myrtle"]
    facts = people["ana"].get(f"/api/recipes/{rid}")["facts"]["facts"]
    assert facts["calories"] == pytest.approx(leek["calories"] + widest["lemon myrtle"]["calories"], abs=1.5)
    assert nutrition.own["peas"][0]["calories"] == 77
    # Every value still makes sense, whichever table it is from
    for food, (values, _, _) in nutrition.in_use()[0].items():
        assert all(value is not None and value >= 0 for value in values.values()), food
        assert values["fat"] + values["carbs"] + values["protein"] < 108, food
    boss("PUT", f"/api/names/food/{names['peas']}/facts", {"values": None})
    people["ana"]("DELETE", f"/api/recipes/{rid}")
    choose(boss, "all")
    assert nutrition.built_in("leek")[0] == widest["leek"]


def test_choosing_a_table_is_for_admins_and_needs_a_real_one(boss, people):
    people["ana"]("PUT", "/api/databases/table", {"table": "usda"}, status=403)
    for wrong in ("fndds", "", "x", None):  # the survey foods only fill gaps
        boss("PUT", "/api/databases/table", {"table": wrong}, status=400)


def test_side_by_side(boss):
    """A food shows what every table says about it."""
    names = {food["name"]: food["id"] for food in boss.get("/api/nutrition")["foods"]}
    found = boss.get(f"/api/names/food/{names['onion']}/facts")["tables"]
    assert len(found) >= 6 and len({one["table"] for one in found}) == len(found)
    assert all(one["values"]["calories"] is not None for one in found)
    assert boss.get(f"/api/names/food/{names['garam masala']}/facts")["tables"]


@pytest.mark.parametrize("shape", ["json", "zip", "csv"])
def test_a_newer_american_table(boss, people, shape):
    """Look at what it changes, use it, see it in a recipe, and go back. On a site that puts the newest tests first."""
    choose(boss, "foundation")
    text = json.dumps({"FoundationFoods": [ONIONS, NEW, BROKEN, {}]})
    name = "FoodData_Central_foundation_food_json_2025-12-18.json"
    content = {"json": text.encode(), "zip": zipped({name: text}), "csv": usda_csv()}[shape]
    before = reference.table()["f100253"].numbers
    said = send(boss, "food.zip" if shape == "csv" else name, content)
    assert said["title"].startswith("FoodData Central, Foundation Foods") and "2025" in said["title"]
    changed = {row["food"]: row for row in said["changes"]["nutrition"]["list"]}
    was = round(before[0])
    assert round(changed["onion"]["before"]["calories"]) == was != 33 == changed["onion"]["after"]["calories"]
    assert ("shallot" in changed) == (shape != "csv")
    assert said["changes"]["reference"]["changed"] == 1
    assert said["changes"]["reference"]["new"] == (0 if shape == "csv" else 1)
    assert boss.get("/api/databases")["waiting"]["title"] == said["title"]
    assert reference.table()["f100253"].numbers == before  # nothing has changed yet

    recipe = {"title": "Onions", "servings": 1, "ingredients": ["100 g onions"], "steps": ["Eat."]}
    rid = people["ana"]("POST", "/api/recipes", recipe)["id"]
    calories = lambda: people["ana"].get(f"/api/recipes/{rid}")["facts"]["facts"]["calories"]
    assert calories() == was
    boss("PUT", "/api/databases/update")
    settled(boss)
    assert calories() == 33
    now = boss.get("/api/databases")
    assert now["loaded"]["title"] == said["title"] and now["waiting"] is None
    assert "2025" in next(one["edition"] for one in now["sources"] if one["key"] == "foundation")
    assert reference.table()["f100253"].name == "Onions, yellow, raw"
    assert reference.table()["f100253"].numbers[2] == before[2]  # what the newer one doesn't say stays

    boss("POST", "/api/databases/back")
    settled(boss)
    assert calories() == was and boss.get("/api/databases")["loaded"] is None
    boss("POST", "/api/databases/back", status=400)
    people["ana"]("DELETE", f"/api/recipes/{rid}")


def test_a_newer_french_table(boss):
    """As Excel. Its carbohydrate leaves out the fiber, so that is added."""
    said = send(boss, "Table%20Ciqual%202027_ENG_2027_05_01.xlsx", ciqual_excel())
    assert said["title"] == "CIQUAL 2027-05-01" and said["changes"]["reference"] == {
        "new": 0,
        "changed": 1,
        "skipped": 0,
    }
    boss("PUT", "/api/databases/update")
    settled(boss)
    assert reference.table()["c20034"].numbers == [36, 0.4, 0, 0, 3, 7.95, 1.7, 4.1, 1.1]


def test_two_updates_and_one_step_back(boss):
    before = reference.table()["f100253"].numbers[0]
    send(boss, "ciqual_2027_05_01.xlsx", ciqual_excel())
    boss("PUT", "/api/databases/update")
    settled(boss)
    send(boss, "foundation_2027-06-01.zip", usda_csv())
    boss("PUT", "/api/databases/update")
    settled(boss)
    assert [reference.table()[code].numbers[0] for code in ("c20034", "f100253")] == [36, 33]
    boss("POST", "/api/databases/back")
    settled(boss)
    assert [reference.table()[code].numbers[0] for code in ("c20034", "f100253")] == [36, before]


def test_databases_of_another_ladle(boss):
    """What one site saves, another can load. A newer set brings its foods, and everybody's own changes stay."""
    saved = boss.raw("GET", "/api/databases/file").content
    with zipfile.ZipFile(io.BytesIO(saved)) as archive:
        files = {name: archive.read(name) for name in archive.namelist()}
    assert set(files) == {*data.FILES, data.ABOUT}
    same = send(boss, "ladle-databases.zip", saved)
    assert same["changes"]["foods"]["new"] == same["changes"]["nutrition"]["count"] == 0
    boss("DELETE", "/api/databases/update")
    boss("PUT", "/api/databases/update", status=404)

    foods = {food["name"]: food["id"] for food in boss.get("/api/nutrition")["foods"]}
    mine = {"calories": 45, "fat": 0, "carbs": 10, "protein": 1}
    boss("PUT", f"/api/names/food/{foods['shallot']}/facts", {"values": mine})
    text = (
        files["vocab_seed.txt"].decode()
        + f"\n## Produce @{vocab.VERSION + 1}\nmoonfruit: moonfruit (lunar fruit)\n"
    )
    line = "50 0 0 0 1 12 2 9 1 | 150 | 90 | ~u9003 Apples, raw, with skin : moonfruit\n\n## Kinds"
    newer = {
        **files,
        data.ABOUT: json.dumps({"vocab": vocab.VERSION + 1, "ladle": "9.9"}),
        "vocab_seed.txt": text,
        "nutrition_seed.txt": files["nutrition_seed.txt"].decode().replace("\n## Kinds", line, 1),
    }
    said = send(boss, "ladle-databases.zip", zipped(newer))
    assert said["title"] == "Databases of Ladle 9.9" and said["changes"]["foods"]["names"] == ["moonfruit"]
    boss("PUT", "/api/databases/update")
    settled(boss)
    with db.session() as con:
        words = vocab.Vocab(con)
    assert words.food_for("2 lunar fruits, sliced")["name"] == "moonfruit"
    foods = {food["name"]: food for food in boss.get("/api/nutrition")["foods"]}
    assert foods["moonfruit"]["values"]["calories"] == 50 and foods["shallot"]["values"]["calories"] == 45
    assert "older" in send(boss, "ladle-databases.zip", saved, 400)["error"]
    boss("PUT", f"/api/names/food/{foods['shallot']['id']}/facts", {"values": None})
    with db.session() as con:
        con.execute("DELETE FROM foods WHERE name='moonfruit'")


def test_the_download_of_ladle_itself(boss):
    """A newer ladle.zip works too: the files are in its folder app."""
    files = {f"ladle/app/{name}": (data.HERE / name).read_bytes() for name in data.FILES}
    files |= {f"ladle/app/{name}": (data.HERE / name).read_bytes() for name in ("vocab.py", "__init__.py")}
    files["ladle/tests/fixtures/vocab_seed.txt"] = b"nonsense"
    said = send(boss, "ladle.zip", zipped(files))
    assert said["kind"] == "ladle" and said["changes"]["foods"]["new"] == 0


@pytest.mark.parametrize(
    "name,content,words",
    [
        ("notes.txt", b"Buy onions", "isn't a food table"),
        ("empty.json", b"", "isn't a food table"),
        ("cut.json", b'{"FoundationFoods": [{"descr', "damaged"),
        ("brands.json", b'{"BrandedFoods": []}', "brands"),
        ("other.json", b'{"recipes": []}', "isn't a food table"),
        ("none.json", b'{"FoundationFoods": []}', "No foods"),
        ("photos.zip", zipped({"a.jpg": b"x", "b.jpg": b"y"}), "no table of foods"),
        ("half.zip", usda_csv()[:900], "isn't a food table"),
        ("ciqual.csv", b"alim_code\talim_nom_eng\n1\tOnion", "isn't a food table"),
        ("old.zip", zipped({"vocab_seed.txt": "a: b", "nutrition_seed.txt": ""}), "too old"),
    ],
)
def test_files_that_are_no_use(boss, name, content, words):
    assert words in send(boss, name, content, 400)["error"]
    assert boss.get("/api/databases")["waiting"] is None


def test_a_damaged_set_changes_nothing(boss):
    files = {name: (data.HERE / name).read_bytes() for name in data.FILES}
    files[data.ABOUT] = json.dumps({"vocab": 9})
    for name in (
        "nutrition_seed.txt",
        "reference.txt.gz",
        "substitutes_sources.txt",
        "sources.txt",
        "vocab_seed.txt",
    ):
        send(boss, "ladle-databases.zip", zipped({**files, name: b"onion, 12, 14 | x"}), 400)
    assert boss.get("/api/databases")["waiting"] is None


def test_choosing_an_entry_for_a_food(boss, people):
    """The values of an official entry can be used for a food, which then shows where they are from."""
    found = boss.get("/api/reference?q=onions sweet raw")["foods"]
    assert found[0]["name"] == "Onions, sweet, raw" and found[0]["values"]["calories"] == 32
    assert boss.get("/api/reference?q=")["foods"] == []
    people["ana"]("GET", "/api/reference?q=onion", status=403)
    foods = {food["name"]: food["id"] for food in boss.get("/api/nutrition")["foods"]}
    path = f"/api/names/food/{foods['shallot']}/facts"
    boss("PUT", path, {"values": {**found[0]["values"], "cup": 160}, "code": found[0]["code"]})
    assert boss.get(path)["from"] == "u11294 Onions, sweet, raw" and boss.get(path)["source"] == "person"
    # A number that was changed afterwards isn't from there any more
    boss("PUT", path, {"values": {**found[0]["values"], "calories": 50}, "code": found[0]["code"]})
    assert boss.get(path)["from"] == ""
    boss("PUT", path, {"values": None})
    assert boss.get(path)["from"].startswith(("u", "c"))


def test_a_chosen_entry_follows_an_update(boss):
    foods = {food["name"]: food["id"] for food in boss.get("/api/nutrition")["foods"]}
    path = f"/api/names/food/{foods['shallot']}/facts"
    entry = boss.get("/api/reference?q=onions yellow raw")["foods"]
    onion = next(one for one in entry if one["code"] == "f100253")
    boss("PUT", path, {"values": onion["values"], "code": "f100253"})
    send(boss, "foundation.zip", usda_csv())
    boss("PUT", "/api/databases/update")
    settled(boss)
    assert boss.get(path)["values"]["calories"] == 33 and "yellow" in boss.get(path)["from"]
    boss("PUT", path, {"values": None})


def test_an_update_that_nobody_used_goes_away(boss):
    send(boss, "foundation.zip", usda_csv())
    databases.tidy()
    assert data.about("waiting")
    about = data.about("waiting") | {"made": "2026-01-01T00:00:00+00:00"}
    (data.folder("waiting") / data.ABOUT).write_text(json.dumps(about))
    databases.tidy()
    assert not data.about("waiting")


def test_an_app_that_is_newer_than_the_update(boss, monkeypatch):
    """After an update of Ladle that brings a newer dictionary, its own files are used again."""
    send(boss, "foundation.zip", usda_csv())
    boss("PUT", "/api/databases/update")
    settled(boss)
    monkeypatch.setattr(vocab, "VERSION", vocab.VERSION + 1)
    assert data.loaded() is None and data.path("sources.txt") == data.HERE / "sources.txt"
    assert boss.get("/api/databases")["newer_app"] is True


def test_a_backup_keeps_the_update(boss, tmp_path):
    from app import manage

    send(boss, "foundation.zip", usda_csv())
    boss("PUT", "/api/databases/update")
    settled(boss)
    manage.make_backup(tmp_path / "b.zip")
    with zipfile.ZipFile(tmp_path / "b.zip") as archive:
        assert "databases/nutrition_seed.txt" in archive.namelist()
