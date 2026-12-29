"""Makes app/reference.txt.gz: the complete national food tables that the nutrition of ingredients is taken from.

    python3 docs/make_reference.py usda.sqlite ciqual.csv

usda.sqlite  release 28 of the National Nutrient Database of the U.S. Department of Agriculture, as SQLite
             (github.com/alyssaq/usda-sqlite). Public domain.
ciqual.csv   the English table of CIQUAL 2025 by ANSES, the French food safety agency, with tabs between the columns
             (github.com/openfoodfacts/openfoodfacts-server, external-data/ciqual). Open licence of the French state 2.0.

Nobody needs this to run or build Ladle. It is here so that anybody can see where the file comes from, and repeat it.
Newer tables can be loaded in the app itself (see app/reference.py).
"""

import csv
import gzip
import re
import sqlite3
import sys
from pathlib import Path

OUT = Path(__file__).parent.parent / "app" / "reference.txt.gz"
# kcal, fat, saturated fat, cholesterol, sodium, carbohydrate, fiber, sugar, protein: the order of nutrition.IN_TABLE
USDA_NUMBERS = (208, 204, 606, 601, 307, 205, 291, 269, 203)
CIQUAL_COLUMNS = (10, 17, 31, 48, 60, 16, 26, 18, 14)


def usda(path):
    """The rows of the American table."""
    con = sqlite3.connect(path)
    con.text_factory = lambda raw: raw.decode("latin-1")
    groups = dict(con.execute("SELECT id, name FROM food_group"))
    values, portions = {}, {}
    marks = ",".join(map(str, USDA_NUMBERS))
    for food, number, amount in con.execute(
        f"SELECT food_id, nutrient_id, amount FROM nutrition WHERE nutrient_id IN ({marks})"
    ):
        values.setdefault(food, {})[number] = amount
    for food, amount, what, grams in con.execute(
        "SELECT food_id, amount, description, gm_weight FROM weight ORDER BY food_id, sequence_num"
    ):
        portions.setdefault(food, []).append(f"{amount:g} {what}={grams:g}")
    for food, group, name in con.execute("SELECT id, food_group_id, long_desc FROM food ORDER BY id"):
        numbers = [values.get(food, {}).get(number) for number in USDA_NUMBERS]
        yield f"u{food}", groups[group], name, numbers, portions.get(food, [])


def _said(text):
    """A number of the French table: "0,71", "< 0,5" and "traces" (both as good as nothing), or "-" for unknown."""
    text = text.strip().replace(",", ".")
    if text in ("-", ""):
        return None
    return 0.0 if text == "traces" or text.startswith("<") else float(text)


def ciqual(path):
    """The rows of the French table. Its carbohydrate leaves out the fiber, which an American label counts too."""
    with open(path, encoding="utf-8", newline="") as file:
        for row in list(csv.reader(file, delimiter="\t"))[1:]:
            numbers = [_said(row[column]) for column in CIQUAL_COLUMNS]
            if numbers[5] is not None:
                numbers[5] = round(numbers[5] + (numbers[6] or 0), 2)
            group = row[4] if row[4] not in ("-", "") else row[3]
            yield f"c{row[6]}", group.capitalize(), row[7], numbers, []


def main(usda_file, ciqual_file):
    """Write both tables into one file, in a way that gives the same bytes every time."""
    lines = []
    for code, group, name, numbers, portions in (*usda(usda_file), *ciqual(ciqual_file)):
        said = " ".join("-" if number is None else f"{number:g}" for number in numbers)
        clean = [re.sub(r"[\t\n;]+", " ", text).strip() for text in (group, name)]
        lines.append("\t".join((code, *clean, said, ";".join(portions))))
    with open(OUT, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as file:
        file.write(("\n".join(lines) + "\n").encode())
    print(len(lines), "foods,", OUT.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main(*sys.argv[1:3])
