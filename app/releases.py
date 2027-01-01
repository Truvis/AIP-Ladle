"""Reading the food tables of five countries as they are published, for an update of the databases (see databases.py).

    United States   Foundation Foods, SR Legacy or FNDDS (the survey foods) of FoodData Central, JSON or CSV, in the zip or
                    out of it
    France          CIQUAL: the Excel file or a text file, in English or French
    United Kingdom  CoFID: the Excel file
    Australia       the Australian Food Composition Database: the Excel file "Nutrient profiles"
    Canada          the Canadian Nutrient File: the zip with all CSV files

Everything is brought to what an American label says: carbohydrate with the fiber in it, weighed as it is, and calories
that count fiber too. The British table says how much glucose the starch and sugar would give, which is up to 10% more
than they weigh, and leaves the energy of fiber out.
"""

import csv
import io
import json
import re
import zipfile
from contextlib import contextmanager

from lxml import etree

from .reference import CORE, NUMBERS, Entry, table

MOST_JSON = 90 * 1024 * 1024  # bytes: JSON has to be read in one piece, and takes many times as much memory
NOT_KNOWN = "That isn't a food table that Ladle can read. The list above says which files it takes."

# The number the USDA gives each nutrient. The first one that an entry has counts: newer entries have the calories
# worked out in another way (957, 958), and sugar and fiber measured in another way.
USDA_NUMBERS = (
    ("208", "958", "957"),
    ("204", "298"),
    ("606",),
    ("601",),
    ("307",),
    ("205", "205.2"),
    ("291", "293"),
    ("269", "269.3"),
    ("203",),
)
KINDS = {"foundation_food": "Foundation Foods", "sr_legacy_food": "SR Legacy", "survey_fndds_food": "FNDDS"}
LETTERS = {"Foundation Foods": "f", "SR Legacy": "u", "FNDDS": "s"}  # see TABLES in reference.py
USDA_KEYS = {"Foundation Foods": "foundation", "SR Legacy": "usda", "FNDDS": "fndds"}

# The columns of CIQUAL by how they begin, in English and French, without accents and in small letters
CIQUAL_COLUMNS = (
    r"energ(?:y|ie),.*1169.*kcal",
    r"(?:fat|lipides) ?\(",
    r"(?:fa|ag) satur",
    r"cholest",
    r"sodium",
    r"(?:carbohydrate|glucides) ?\(",
    r"fib(?:er|re)s?",
    r"(?:sugars|sucres) ?\(",
    r"prot(?:ein|eines)(?!.*6[.,]25)",
)


# CNF: the names of the nutrients, in the order of reference.txt.gz
CNF_NAMES = (
    "ENERGY (KILOCALORIES)",
    "FAT (TOTAL LIPIDS)",
    "FATTY ACIDS, SATURATED, TOTAL",
    "CHOLESTEROL",
    "SODIUM",
    "CARBOHYDRATE, TOTAL (BY DIFFERENCE)",
    "FIBRE, TOTAL DIETARY",
    "SUGARS, TOTAL",
    "PROTEIN",
)
# The Australian columns by how they begin, in small letters. The energy is in kJ.
AFCD_COLUMNS = (
    "energy with dietary fibre",
    "fat, total",
    "total saturated fatty acids, equated (g)",
    "cholesterol",
    "sodium",
    "available carbohydrate, with sugar",
    "total dietary fibre",
    "total sugars",
    "protein",
)
KJ = 4.184  # in one kcal


class Unreadable(Exception):
    """A file that isn't one of these. The message is for the person who chose it."""


# --- reading a release ---------------------------------------------------------------------------


def read_release(path, name):
    """What is in a published file: {"source": its key in sources.txt, "edition": text, "entries": {code: Entry}, "skipped": n}.

    name: what the file was called, which often has the date
    """
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            inside = {info.filename.rsplit("/", 1)[-1].lower(): info for info in archive.infolist()}
            if "food.csv" in inside and "food_nutrient.csv" in inside:
                found = _usda_csv(archive, inside)
            elif "food_name.csv" in inside and "nutrient_amount.csv" in inside:
                found = _cnf(archive, inside)
            elif any(one.startswith("xl/") for one in archive.namelist()):
                found = _workbook(archive)
            else:
                files = [
                    info for one, info in inside.items() if one.endswith((".json", ".csv", ".txt", ".xlsx"))
                ]
                if len(files) != 1:
                    raise Unreadable("There is no table of foods in that file.")
                with archive.open(files[0]) as file:
                    if files[0].filename.lower().endswith(".xlsx"):
                        with zipfile.ZipFile(io.BytesIO(file.read())) as excel:
                            found = _workbook(excel)
                    else:
                        found = _one_file(file, files[0].file_size)
                name = f"{name} {files[0].filename}"
    else:
        with open(path, "rb") as file:
            found = _one_file(file, path.stat().st_size)
    date = re.search(r"(20\d\d)[-_](\d\d)[-_](\d\d)", name)
    found["edition"] = " ".join(
        filter(None, (found.pop("kind"), "-".join(date.groups()) if date else found.pop("date", "")))
    )
    found.pop("date", None)
    number = re.search(r"release[ _%\d]*?(\d+)\b|(20\d\d)", name, re.I)
    if (
        not date and number and not re.search(r"\d", found["edition"])
    ):  # "AFCD Release 3 - Nutrient profiles.xlsx"
        found["edition"] += f" {number[1] or number[2]}"
    for entry in found["entries"].values():
        entry.numbers[0] = _calories(entry.numbers)
    good = {code: entry for code, entry in found["entries"].items() if _is_sound(entry.numbers)}
    found["skipped"] = len(found["entries"]) - len(good)
    found["entries"] = good
    if not good:
        raise Unreadable("No foods with their nutrition were found in that file.")
    return found


def _calories(numbers):
    """The calories of an entry. Some have none although the rest is known: then they follow from that."""
    fat, carbs, fiber, protein = (numbers[place] for place in (1, 5, 6, 8))
    if numbers[0] is not None or None in (fat, carbs, protein):
        return numbers[0]
    return round(9 * fat + 4 * (carbs - (fiber or 0)) + 2 * (fiber or 0) + 4 * protein, 1)


def _is_sound(numbers):
    """Whether the numbers of an entry can be right and have what is needed."""
    if any(numbers[place] is None for place in CORE) or any(one is not None and one < 0 for one in numbers):
        return False
    return numbers[0] <= 910 and numbers[1] + numbers[5] + numbers[8] <= 105


def _one_file(file, size):
    """A single file: JSON of the USDA, or CIQUAL as text."""
    start = file.read(1).strip()
    rest = file.read(200)
    head = start + rest
    if head.lstrip(b"\xef\xbb\xbf \r\n").startswith((b"{", b"[")):
        if size > MOST_JSON:
            raise Unreadable("That file is too large to read as JSON. Take the CSV version of it.")
        try:
            return _usda_json(json.loads(head + file.read()))
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise Unreadable("That file is damaged, or isn't a table of foods.") from e
    if b"alim_" in head:
        text = (head + file.read()).decode("utf-8-sig", "replace")
        between = max("\t;,", key=text[:3000].count)
        return _ciqual(csv.reader(io.StringIO(text, newline=""), delimiter=between))
    raise Unreadable(NOT_KNOWN)


def _first(values, names):
    """The first of some nutrients that has a value."""
    return next((values[name] for name in names if values.get(name) is not None), None)


def _usda_entry(kind, key, values, group, name, portions):
    """An entry of one of the American tables, None when it has no number.

    kind: one of KINDS
    key: its number there. The one of FoodData Central itself won't do, because every release gives a food a new one.
    """
    numbers = [_first(values, names) for names in USDA_NUMBERS]
    if not str(key or "").isdigit():
        return None
    return Entry(f"{LETTERS[kind]}{int(key)}", group or "", name, numbers, portions)


def _amount(number):
    """1.0 as "1" and 0.5 as "0.5", for a portion."""
    return f"{float(number or 1):g}"


def _usda_json(said):
    """The JSON of FoodData Central: {"FoundationFoods": [...]}, or SRLegacyFoods or SurveyFoods."""
    lists = {"FoundationFoods": "Foundation Foods", "SRLegacyFoods": "SR Legacy", "SurveyFoods": "FNDDS"}
    kind = next((name for name in lists if isinstance(said, dict) and name in said), None)
    if not kind:
        if isinstance(said, dict) and "BrandedFoods" in said:
            raise Unreadable(
                "Those are packaged products of brands. Take Foundation Foods, SR Legacy or FNDDS."
            )
        raise Unreadable(NOT_KNOWN)
    entries, dates = {}, []
    for food in said[kind]:
        if not isinstance(food, dict) or not food.get("fdcId"):  # some releases have an empty one
            continue
        values = {}
        for nutrient in food.get("foodNutrients") or []:
            amount = nutrient.get("amount", nutrient.get("median"))
            if amount is not None:
                values[str(nutrient["nutrient"]["number"])] = float(amount)
        portions = {}
        for portion in food.get("foodPortions") or []:
            unit = (portion.get("measureUnit") or {}).get("name") or ""
            what = portion.get("portionDescription") or " ".join(
                filter(None, ("" if unit == "undetermined" else unit, portion.get("modifier")))
            )
            if what and portion.get("gramWeight"):
                what = (
                    what if portion.get("portionDescription") else f"{_amount(portion.get('amount'))} {what}"
                )
                portions[re.sub(r"[;=\t\n]", " ", what)] = float(portion["gramWeight"])
        group = (food.get("foodCategory") or food.get("wweiaFoodCategory") or {}) or {}
        group = group.get("description") or group.get("wweiaFoodCategoryDescription") or ""
        number = food.get("ndbNumber") or food.get("foodCode")
        entry = _usda_entry(lists[kind], number, values, group, food["description"], portions)
        if entry:
            entries[entry.code] = entry
        dates.append(str(food.get("publicationDate") or "").rsplit("/", 1)[-1][:4])
    return {
        "source": USDA_KEYS[lists[kind]],
        "kind": lists[kind],
        "date": max(dates, default=""),
        "entries": entries,
    }


@contextmanager
def _rows(archive, info):
    """The rows of a CSV file in a zip as dicts, read piece by piece: some have millions."""
    with archive.open(info) as raw:
        yield csv.DictReader(io.TextIOWrapper(raw, "utf-8-sig", "replace", newline=""))


def _usda_csv(archive, inside):
    """The CSV files of FoodData Central, which refer to each other by number."""

    def column(file, key, value):
        """{key: value} from two columns of a file, or {} when it isn't there."""
        if file not in inside:
            return {}
        with _rows(archive, inside[file]) as rows:
            return {row[key]: row.get(value) or "" for row in rows}

    foods, kinds, dates = {}, set(), []
    with _rows(archive, inside["food.csv"]) as rows:
        for row in rows:
            if row.get("data_type") in KINDS:
                kind = KINDS[row["data_type"]]
                foods[row["fdc_id"]] = (row["description"], row.get("food_category_id") or "", kind)
                kinds.add(kind)
                dates.append(
                    (row.get("publication_date") or "")[-4:]
                    if "/" in (row.get("publication_date") or "")
                    else (row.get("publication_date") or "")[:4]
                )
    # There is a fourth file, with a million products of brands in it
    if not foods:
        raise Unreadable("Those are packaged products of brands. Take Foundation Foods, SR Legacy or FNDDS.")
    wanted = {name for names in USDA_NUMBERS for name in names}
    # Older files number the nutrients in another way than newer ones, so both numbers are tried
    by_id = {
        one: number
        for one, number in column("nutrient.csv", "id", "nutrient_nbr").items()
        if number in wanted
    }
    by_number = {number: number for number in by_id.values()}
    values: dict[str, dict] = {}
    with _rows(archive, inside["food_nutrient.csv"]) as rows:
        for row in rows:
            number = by_id.get(row["nutrient_id"]) or by_number.get(row["nutrient_id"])
            if number and row["fdc_id"] in foods and row.get("amount"):
                values.setdefault(row["fdc_id"], {})[number] = float(row["amount"])
    units = column("measure_unit.csv", "id", "name")
    # What a cup or a piece weighs: {food: {"1 cup, chopped": grams}}
    portions: dict[str, dict] = {}
    if "food_portion.csv" in inside:
        with _rows(archive, inside["food_portion.csv"]) as rows:
            for row in rows:
                unit = units.get(row.get("measure_unit_id") or "", "")
                said = row.get("portion_description") or ""
                what = said or " ".join(
                    filter(None, ("" if unit == "undetermined" else unit, row.get("modifier")))
                )
                if row["fdc_id"] in foods and what and row.get("gram_weight"):
                    what = what if said else f"{_amount(row.get('amount'))} {what}"
                    portions.setdefault(row["fdc_id"], {})[re.sub(r"[;=\t\n]", " ", what)] = float(
                        row["gram_weight"]
                    )
    # The number a food had before is what nutrition_seed.txt calls it, and that stays the same between releases
    old = {
        **column("sr_legacy_food.csv", "fdc_id", "NDB_number"),
        **column("foundation_food.csv", "fdc_id", "NDB_number"),
        **column("survey_fndds_food.csv", "fdc_id", "food_code"),
    }
    groups = column("food_category.csv", "id", "description")
    entries = {}
    for fdc_id, (name, group, kind) in foods.items():
        entry = _usda_entry(
            kind,
            old.get(fdc_id),
            values.get(fdc_id, {}),
            groups.get(group, ""),
            name,
            portions.get(fdc_id, {}),
        )
        if entry:
            entries[entry.code] = entry
    return {
        "source": USDA_KEYS[min(kinds)],
        "kind": " and ".join(sorted(kinds)),
        "date": max(dates, default=""),
        "entries": entries,
    }


def _sheets(archive):
    """The sheets of an .xlsx file: {name in small letters: the file in it}."""
    space = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    safe = etree.XMLParser(resolve_entities=False, no_network=True)
    read = lambda name: etree.fromstring(archive.read(name), safe) if name in archive.namelist() else ()
    files = {one.get("Id"): one.get("Target", "") for one in read("xl/_rels/workbook.xml.rels")}
    found = {}
    for sheet in read("xl/workbook.xml").iter("{*}sheet") if "xl/workbook.xml" in archive.namelist() else ():
        file = files.get(sheet.get(f"{space}id"), "").lstrip("/").removeprefix("xl/")
        found[sheet.get("name", "").strip().lower()] = f"xl/{file}"
    return found


def _workbook(archive):
    """An Excel file of one of the countries, told apart by its sheets."""
    sheets = _sheets(archive)
    if "1.3 proximates" in sheets:
        return _cofid(archive, sheets)
    profiles = next((file for name, file in sheets.items() if name.startswith("all solids")), None)
    return _afcd(_excel(archive, profiles)) if profiles else _ciqual(_excel(archive))


def _excel(archive, sheet=None):
    """The rows of a sheet of an .xlsx file, or of the first one, each a list of texts."""
    safe = {"resolve_entities": False, "no_network": True, "huge_tree": True}
    space = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    shared = []
    if "xl/sharedStrings.xml" in archive.namelist():
        with archive.open("xl/sharedStrings.xml") as file:
            for _, item in etree.iterparse(file, tag=f"{space}si", **safe):
                shared.append("".join(text.text or "" for text in item.iter(f"{space}t")))
                item.clear()
    sheets = sorted(name for name in archive.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name))
    if not sheets or (sheet and sheet not in archive.namelist()):
        raise Unreadable("There is no table in that file.")
    with archive.open(sheet or sheets[0]) as file:
        for _, row in etree.iterparse(file, tag=f"{space}row", **safe):
            cells = []
            for cell in row.iter(f"{space}c"):
                place = 0
                for letter in re.match(r"[A-Z]*", cell.get("r") or "")[0]:
                    place = place * 26 + ord(letter) - 64
                cells += [""] * (place - 1 - len(cells))
                if cell.get("t") == "inlineStr":
                    cells.append("".join(text.text or "" for text in cell.iter(f"{space}t")))
                else:
                    value = cell.findtext(f"{space}v") or ""
                    cells.append(shared[int(value)] if cell.get("t") == "s" and value else value)
            row.clear()
            yield cells


def _said(text):
    """A number of the French table: "0,71", "< 0,5" and "traces" (both as good as nothing), or "-" for unknown."""
    text = (text or "").strip().replace(",", ".")
    if text in ("-", ""):
        return None
    try:
        return 0.0 if text.lower() == "traces" or text.startswith("<") else float(text)
    except ValueError:
        return None


def _ciqual(rows):
    """The French table. Its carbohydrate leaves out the fiber, which an American label counts too."""
    rows = iter(rows)
    plain = str.maketrans("éèêàçù°", "eeeacu ")
    heads = [re.sub(r"[\s_]+", " ", head).strip().lower().translate(plain) for head in next(rows, [])]
    place = {name: next((i for i, head in enumerate(heads) if re.match(pattern, head)), None) for name, pattern in {
        "code": r"alim code", "name": r"alim nom (?:eng|fr)", "group": r"alim ssgrp nom", "wide": r"alim grp nom",
    }.items()}  # fmt: skip
    columns = [next((i for i, head in enumerate(heads) if re.match(p, head)), None) for p in CIQUAL_COLUMNS]
    if None in (place["code"], place["name"], *(columns[one] for one in CORE)):
        raise Unreadable(NOT_KNOWN)
    french = any(head.startswith("alim nom fr") for head in heads)
    known = table() if french else {}
    entries = {}
    for row in rows:
        row = [*row, *[""] * (len(heads) - len(row))]
        if not row[place["code"]].strip():
            continue
        numbers = [_said(row[column]) if column is not None else None for column in columns]
        if numbers[5] is not None:
            numbers[5] = round(numbers[5] + (numbers[6] or 0), 2)
        code = f"c{row[place['code']].strip().removesuffix('.0')}"
        group = row[place["group"]].strip() if place["group"] is not None else ""
        group = group if group not in ("", "-") else row[place["wide"]] if place["wide"] is not None else ""
        name, english = row[place["name"]], known.get(code)
        entries[code] = Entry(
            code,
            english.group if english else group.capitalize(),
            english.name if english else name,
            numbers,
            {},
        )
    return {"source": "ciqual", "kind": "CIQUAL", "entries": entries}


def _count(text):
    """A number of the British, Australian or Canadian table. "Tr" is a trace, "N" and nothing mean that it isn't known."""
    text = (text or "").strip().strip("()")
    if text.lower() == "tr":
        return 0.0
    try:
        return max(0.0, round(float(text), 4))
    except ValueError:
        return None


def _cofid(archive, sheets):
    """The British table. Its foods are on one sheet, and the sodium on another."""
    sodium = {}
    for row in _excel(archive, sheets.get("1.4 inorganics")):
        row = [*row, *[""] * 8]
        sodium[row[0].strip()] = _count(row[7])
    rows = iter(_excel(archive, sheets["1.3 proximates"]))
    next(rows, None)
    at = {name: i for i, name in enumerate(next(rows, []))}  # the second row has short names: PROT, FAT, CHO
    if not {"PROT", "FAT", "CHO", "KCALS", "STAR", "TOTSUG", "AOACFIB", "ENGFIB", "SATFOD", "CHOL"} <= set(
        at
    ):
        raise Unreadable(NOT_KNOWN)
    entries: dict[str, Entry] = {}
    for row in rows:
        row = [*row, *[""] * (len(at) + 8 - len(row))]
        key = row[0].strip()
        if not re.fullmatch(r"\d+-\d+", key) or f"k{key}" in entries:
            continue
        said = {name: _count(row[i]) for name, i in at.items() if name}
        fiber = said["AOACFIB"] if said["AOACFIB"] is not None else said["ENGFIB"]
        sugar, carbs = said["TOTSUG"], said["CHO"]
        if sugar is not None and carbs is not None:
            double = min(sum(said.get(name) or 0 for name in ("SUCR", "MALT", "LACT")), sugar)
            light = round(sugar - double + double / 1.05, 2)
            carbs, sugar = light + max(carbs - sugar, 0) / 1.1, light  # what isn't sugar is starch
        if carbs is not None:
            carbs = round(carbs + (fiber or 0), 2)
        calories = said["KCALS"]
        if calories is not None:
            calories = round(calories + 2 * (fiber or 0), 1)
        numbers = [calories, said["FAT"], said["SATFOD"], said["CHOL"], sodium.get(key)]
        numbers += [carbs, fiber, sugar, said["PROT"]]
        entries[f"k{key}"] = Entry(f"k{key}", "", row[1].strip(), numbers, {})
    return {"source": "cofid", "kind": "CoFID", "entries": entries}


def _afcd(rows):
    """The Australian table. The names of its columns are somewhere in the first rows."""
    heads = []
    rows = iter(rows)
    for row in rows:
        heads = [re.sub(r"\s+", " ", head).strip().lower() for head in row]
        if "food name" in heads:
            break
    columns = [
        next((i for i, head in enumerate(heads) if head.startswith(name)), None) for name in AFCD_COLUMNS
    ]
    if "food name" not in heads or None in (columns[place] for place in CORE):
        raise Unreadable(NOT_KNOWN)
    name = heads.index("food name")
    entries = {}
    for row in rows:
        row = [*row, *[""] * (len(heads) - len(row))]
        key = re.fullmatch(r"F?(\d+)", row[0].strip())
        if not key:
            continue
        numbers = [_count(row[column]) if column is not None else None for column in columns]
        if numbers[0] is not None:
            numbers[0] = round(numbers[0] / KJ, 1)
        if numbers[5] is not None:
            numbers[5] = round(numbers[5] + (numbers[6] or 0), 2)
        entries[f"a{key[1]}"] = Entry(f"a{key[1]}", "", row[name].strip(), numbers, {})
    return {"source": "afcd", "kind": "Release", "entries": entries}


def _cnf(archive, inside):
    """The Canadian table: CSV files that refer to each other by number."""

    def rows_of(file, *columns):
        """The values of some columns of a file, row by row."""
        with _rows(archive, inside[file]) as rows:
            plain = {re.sub(r"[^a-z_]", "", name.lower()): name for name in rows.fieldnames or ()}
            if not set(columns) <= set(plain):
                raise Unreadable(NOT_KNOWN)
            for row in rows:
                yield [(row[plain[column]] or "").strip() for column in columns]

    wanted = {name: place for place, name in enumerate(CNF_NAMES)}
    places = {
        code: wanted[name.upper()]
        for code, name in rows_of("nutrient_name.csv", "nutrient_code", "nutrient_name_en")
        if name.upper() in wanted
    }
    numbers: dict[str, list] = {}
    for food, nutrient, amount in rows_of(
        "nutrient_amount.csv", "food_code", "nutrient_code", "nutrient_amount"
    ):
        if nutrient in places:
            numbers.setdefault(food, [None] * NUMBERS)[places[nutrient]] = _count(amount)
    entries = {
        f"n{food}": Entry(f"n{food}", "", name, numbers[food], {})
        for food, name in rows_of("food_name.csv", "food_code", "food_description_en")
        if food in numbers and food.isdigit()
    }
    return {"source": "cnf", "kind": "CNF", "entries": entries}
