"""The official tables of what foods contain: the American one, the French one, and newer releases of them.

reference.txt.gz has every entry of both: code, group, name, nine numbers for 100 g and what a cup or a piece weighs. A
code is "u" and the number of the U.S. Department of Agriculture, "c" and the number of CIQUAL, or "f" and a number for an
entry that only newer American releases have. Ladle's own table names an entry for every food (see nutrition_seed.txt),
so work_out() can always tell what the numbers of a food should be, and with a newer release every food follows.

read_release() reads the files as they are published:

    FoodData Central   Foundation Foods, SR Legacy or FNDDS (the survey foods), JSON or CSV, in the zip or out of it
    CIQUAL             the Excel file (.xlsx) or a text file, in English or French
"""

import csv
import gzip
import io
import json
import re
import zipfile
from contextlib import contextmanager
from functools import cache

from lxml import etree

from . import data

NUMBERS = 9  # calories, fat, saturated fat, cholesterol, sodium, carbohydrate, fiber, sugar, protein
WHOLE = (0, 3, 4)  # those that are written without decimals
CORE = (0, 1, 5, 8)  # an entry has to have these to be of use
MOST_JSON = 90 * 1024 * 1024  # bytes: JSON has to be read in one piece, and takes many times as much memory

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


class Unreadable(Exception):
    """A file that isn't one of these. The message is for the person who chose it."""


# --- the table that is in use --------------------------------------------------------------------


class Entry:
    """One food of an official table. numbers: nine, None for one that isn't known. portions: {"1 cup": grams}"""

    __slots__ = ("code", "group", "name", "numbers", "portions")

    def __init__(self, code, group, name, numbers, portions):
        self.code, self.group, self.name = code, group, name
        self.numbers, self.portions = numbers, portions

    def line(self):
        """The entry as reference.txt.gz has it."""
        clean = [re.sub(r"[\t\n;]+", " ", text).strip() for text in (self.group, self.name)]
        numbers = " ".join("-" if one is None else f"{one:g}" for one in self.numbers)
        portions = ";".join(f"{what}={grams:g}" for what, grams in self.portions.items())
        return "\t".join((self.code, *clean, numbers, portions))


def read_table(path):
    """{code: Entry} for a file like reference.txt.gz."""
    entries = {}
    with gzip.open(path, "rt", encoding="utf-8") as file:
        for line in file:
            code, group, name, said, portions = line.rstrip("\n").split("\t")
            numbers = [None if one == "-" else float(one) for one in said.split()]
            if len(numbers) != NUMBERS:
                raise ValueError(f"{code} has {len(numbers)} numbers")
            weights = (portion.rpartition("=") for portion in portions.split(";") if portion)
            entries[code] = Entry(
                code, group, name, numbers, {what: float(grams) for what, _, grams in weights}
            )
    return entries


@cache
def table():
    """{code: Entry} for everything in the official tables. Kept until databases.py says that there are other files."""
    return read_table(data.path("reference.txt.gz"))


def search(text, most=30):
    """Entries whose name has all the words, the plainest first."""
    words = re.findall(r"[^\W_]+", text.lower())
    if not words:
        return []
    found = []
    for entry in table().values():
        name = entry.name.lower()
        if all(word in name for word in words):
            starts = sum(bool(re.search(rf"\b{re.escape(word)}", name)) for word in words)
            found.append((-starts, not name.startswith(words[0]), len(name), name, entry))
    return [entry for *_, entry in sorted(found, key=lambda one: one[:4])[:most]]


# --- what a food should contain ------------------------------------------------------------------


def codes(source):
    """The entries that a source in nutrition_seed.txt names, and how much of each: [(code, part)], [others].

    "u11282 Onions, raw / c20034 Onion, raw" gives [("u11282", 1)], ["c20034"]. "mix 60% u2047 Salt + 40% bone or shell"
    gives [("u2047", 0.6)], [].
    """
    if source.startswith("mix "):
        parts = re.findall(r"([\d.]+)% ([ucf]\d+)\b", source)
        return [(code, float(share) / 100) for share, code in parts], []
    first, *others = re.split(r" / (?=[ucf]\d+ )", source)
    code = re.match(r"~?([ucf]\d+)\b", first)
    if not code:
        return [], []
    times = re.search(r" x ([\d.]+)$", first)
    return [(code[1], float(times[1]) if times else 1.0)], [other.split(" ")[0] for other in others]


def work_out(source, entries, known=(None,) * NUMBERS):
    """The nine numbers that a source comes to with some entries, or None when one of them isn't there.

    known: what to use where an entry doesn't say something
    """
    parts, others = codes(source)
    if not parts or any(code not in entries for code, _ in parts):
        return None
    total = []
    for place in range(NUMBERS):
        said = [(entries[code].numbers[place], part) for code, part in parts]
        if len(parts) == 1 and said[0][0] is None:
            more = [entries[code].numbers[place] for code in others if code in entries]
            total.append(next((one for one in more if one is not None), known[place]))
        else:
            total.append(sum((one or 0) * part for one, part in said))
    return total


def _renamed(source, entries):
    """A source with the names that its entries have now."""

    def name(found):
        """One code with its name."""
        entry = entries.get(found[2])
        return f"{found[1]}{found[2]} {entry.name}" if entry else found[0]

    return re.sub(r"(~?|\d% )([ucf]\d+) .*?(?= x [\d.]+$| \+ [\d.]+% | / [ucf]\d+ |$)", name, source)


def _written(place, value):
    """A number as nutrition_seed.txt has it."""
    if place in WHOLE:
        return f"{round(value):d}"
    return f"{round(value, 1):g}" if abs(value) < 100 else f"{round(value):g}"


def recalculate(text, entries):
    """nutrition_seed.txt once more with the numbers of other entries, as (text, [(foods, before, after), ...]).

    before and after: the nine numbers of the foods for which something changed
    """
    lines, changed = [], []
    for line in text.splitlines():
        if not re.match(r"\d", line) or line.count("|") != 3:
            lines.append(line)
            continue
        facts, cup, each, rest = (part.strip() for part in line.split("|"))
        source, _, names = rest.rpartition(" : ")
        before = [float(one) for one in facts.split()]
        after = work_out(source, entries, before)
        if after:
            said = " ".join(_written(place, value) for place, value in enumerate(after))
            if said != facts:
                changed.append((names, before, [float(one) for one in said.split()]))
                facts = said
            source = _renamed(source, entries)
        lines.append(f"{facts} | {cup} | {each} | {source} : {names}")
    return "\n".join(lines) + "\n", changed


def merge(entries, newer):
    """A table with a newer release in it: what that has goes first, and the rest stays."""
    merged = dict(entries)
    for code, entry in newer.items():
        old = merged.get(code)
        if old:
            numbers = [
                new if new is not None else one for one, new in zip(old.numbers, entry.numbers, strict=True)
            ]
            entry = Entry(code, entry.group or old.group, entry.name, numbers, entry.portions or old.portions)
        merged[code] = entry
    return merged


def save(entries, path):
    """Write a table, in a way that gives the same bytes every time."""
    text = "\n".join(entry.line() for entry in entries.values()) + "\n"
    with open(path, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as file:
        file.write(text.encode())


# --- reading a release ---------------------------------------------------------------------------


def read_release(path, name):
    """What is in a published file: {"source": usda or ciqual, "edition": text, "entries": {code: Entry}, "skipped": n}.

    name: what the file was called, which often has the date
    """
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            inside = {info.filename.rsplit("/", 1)[-1].lower(): info for info in archive.infolist()}
            if "food.csv" in inside and "food_nutrient.csv" in inside:
                found = _usda_csv(archive, inside)
            elif any(one.startswith("xl/") for one in archive.namelist()):
                found = _ciqual(_excel(archive))
            else:
                files = [
                    info for one, info in inside.items() if one.endswith((".json", ".csv", ".txt", ".xlsx"))
                ]
                if len(files) != 1:
                    raise Unreadable("There is no table of foods in that file.")
                with archive.open(files[0]) as file:
                    if files[0].filename.lower().endswith(".xlsx"):
                        with zipfile.ZipFile(io.BytesIO(file.read())) as excel:
                            found = _ciqual(_excel(excel))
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
    good = {code: entry for code, entry in found["entries"].items() if _is_sound(entry.numbers)}
    found["skipped"] = len(found["entries"]) - len(good)
    found["entries"] = good
    if not good:
        raise Unreadable("No foods with their nutrition were found in that file.")
    return found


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
    raise Unreadable("That isn't a file of FoodData Central, CIQUAL or Ladle.")


def _first(values, names):
    """The first of some nutrients that has a value."""
    return next((values[name] for name in names if values.get(name) is not None), None)


def _usda_entry(key, values, group, name, portions):
    """An entry of the American table. key: (its number in the old table, or None; its new number)"""
    numbers = [_first(values, names) for names in USDA_NUMBERS]
    if numbers[0] is None and None not in (numbers[1], numbers[5], numbers[8]):
        numbers[0] = 4 * numbers[5] + 4 * numbers[8] + 9 * numbers[1]
    old, new = key
    code = f"u{int(old)}" if old and str(old).isdigit() else f"f{new}"
    return Entry(code, group or "", name, numbers, portions)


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
        raise Unreadable("That isn't a file of FoodData Central, CIQUAL or Ladle.")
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
        entry = _usda_entry(
            (food.get("ndbNumber"), food["fdcId"]), values, group, food["description"], portions
        )
        entries[entry.code] = entry
        dates.append(str(food.get("publicationDate") or "").rsplit("/", 1)[-1][:4])
    return {"source": "usda", "kind": lists[kind], "date": max(dates, default=""), "entries": entries}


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
                foods[row["fdc_id"]] = (row["description"], row.get("food_category_id") or "")
                kinds.add(KINDS[row["data_type"]])
                dates.append(
                    (row.get("publication_date") or "")[-4:]
                    if "/" in (row.get("publication_date") or "")
                    else (row.get("publication_date") or "")[:4]
                )
    if not foods:
        raise Unreadable("Those are packaged products of brands. Take Foundation Foods, SR Legacy or FNDDS.")
    wanted = {name for names in USDA_NUMBERS for name in names}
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
    old = {
        **column("sr_legacy_food.csv", "fdc_id", "NDB_number"),
        **column("foundation_food.csv", "fdc_id", "NDB_number"),
    }
    groups = column("food_category.csv", "id", "description")
    entries = {}
    for fdc_id, (name, group) in foods.items():
        entry = _usda_entry(
            (old.get(fdc_id), fdc_id),
            values.get(fdc_id, {}),
            groups.get(group, ""),
            name,
            portions.get(fdc_id, {}),
        )
        entries[entry.code] = entry
    return {
        "source": "usda",
        "kind": " and ".join(sorted(kinds)),
        "date": max(dates, default=""),
        "entries": entries,
    }


def _excel(archive):
    """The rows of the first sheet of an .xlsx file, each a list of texts."""
    safe = {"resolve_entities": False, "no_network": True, "huge_tree": True}
    space = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    shared = []
    if "xl/sharedStrings.xml" in archive.namelist():
        with archive.open("xl/sharedStrings.xml") as file:
            for _, item in etree.iterparse(file, tag=f"{space}si", **safe):
                shared.append("".join(text.text or "" for text in item.iter(f"{space}t")))
                item.clear()
    sheets = sorted(name for name in archive.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name))
    if not sheets:
        raise Unreadable("There is no table in that file.")
    with archive.open(sheets[0]) as file:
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
        raise Unreadable("That isn't a file of FoodData Central, CIQUAL or Ladle.")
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
