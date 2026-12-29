"""Takes a PDF apart: its words with their places, its photos, and pictures of the pages that were scanned.

This runs as a program of its own (python -m app.pdf file folder), started by files.py. PDFs come from anywhere, and the library
that opens them is written in C: a damaged one can then only stop this program, not the whole app, and one that takes forever
can be stopped.

It writes result.json to the folder, next to the pictures:

    {"pages": [{"words": [[left, top, right, bottom, text, size, bold], ...], "scan": "page-0.png" or null,
                "photos": ["photo-0-1.png", ...]}],
     "count": 12, "title": "...", "problem": ""}

"problem" is "locked" or "damaged" when it couldn't be opened.
"""

import ctypes
import json
import sys
from pathlib import Path

MOST_PAGES = 400
MOST_SCANNED = 60  # recognizing letters takes seconds for each page
MOST_WORDS = 6000  # on one page. More than that is a drawing made of letters.
SCAN_WIDTH = 2000  # pixels. Enough for the small letters of a cookbook.
PHOTO = (300, 200)  # the smallest picture that counts as a photo


def _is_garbled(text):
    """Whether the letters mean nothing, because the file doesn't say which they are. It has to be read like a photo then."""
    strange = sum(
        letter in "\ufffd\x00" or "\ue000" <= letter <= "\uf8ff" or ord(letter) < 9 for letter in text
    )
    return strange > 0.2 * len(text)


def _words(page, raw):
    """The words of a page with their boxes, from the letters. y is turned to grow downwards."""
    text = page.get_textpage()
    left0, bottom0, right0, top0 = page.get_cropbox()
    name, flags = ctypes.create_string_buffer(200), ctypes.c_int()
    words, now = [], None
    for place in range(min(text.count_chars(), 200_000)):
        letter = chr(raw.FPDFText_GetUnicode(text, place))
        if letter.isspace() or letter in "\x00\u200b\ufeff":
            now = None
            continue
        if raw.FPDFText_IsHyphen(text, place) == 1:
            letter = "-"
        left, bottom, right, top = text.get_charbox(place, loose=True)
        if right <= left and top <= bottom:
            continue
        if not (left0 - 5 < left < right0 + 5 and bottom0 - 5 < bottom < top0 + 5):
            continue  # outside the part of the page that is shown
        size = abs(top - bottom) / 1.15 or raw.FPDFText_GetFontSize(text, place)
        up, down = top0 - top, top0 - bottom
        # A new word when there is a gap without a space, or when the letters go on somewhere else
        if now and (
            left - now[2] > 0.25 * size or left < now[0] - 0.5 * size or abs(down - now[3]) > 0.5 * size
        ):
            now = None
        if now is None:
            raw.FPDFText_GetFontInfo(text, place, name, 200, ctypes.byref(flags))
            font = name.value.decode("utf-8", "replace").lower()
            heavy = raw.FPDFText_GetFontWeight(text, place) >= 600
            bold = heavy or any(word in font for word in ("bold", "black", "heavy", "semibold", "demi"))
            now = [left - left0, up, right - left0, down, letter, size, bold]
            words.append(now)
            if len(words) > MOST_WORDS:
                return []
        else:
            now[2], now[1], now[3] = max(now[2], right - left0), min(now[1], up), max(now[3], down)
            now[4] += letter
    seen, out = set(), []
    for word in words:  # some programs print a word twice to make it bold
        key = (word[4], round(word[0] / 1.5), round(word[1] / 1.5))
        if key not in seen:
            seen.add(key)
            out.append([*(round(value, 2) for value in word[:4]), word[4], round(word[5], 2), word[6]])
    return out


def _photos(page, number, folder, pdfium, raw):
    """Save the photos on a page. Returns (names, share of the page that the largest picture covers)."""
    width, height = page.get_size()
    names, largest = [], 0.0
    for place, thing in enumerate(page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE], max_depth=4)):
        if place > 40:
            break
        try:
            left, bottom, right, top = thing.get_bounds()
            covers = (right - left) * (top - bottom) / (width * height or 1)
            largest = max(largest, covers)
            across, down = thing.get_px_size()
            if across < PHOTO[0] or down < PHOTO[1] or covers < 0.02 or not 0.3 < across / down < 4:
                continue
            picture = thing.get_bitmap(render=False).to_pil().convert("RGB")
            picture.thumbnail((2400, 2400))
            name = f"photo-{number}-{place}.jpg"
            picture.save(folder / name, quality=92)
            names.append((covers, name))
        except Exception:  # one odd picture doesn't matter
            continue
    return [name for _, name in sorted(names, reverse=True)], largest


def take_apart(file, folder):
    """Do all of the above for a file. Returns what goes into result.json."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    try:
        book = pdfium.PdfDocument(str(file))
        count = len(book)
    except pdfium.PdfiumError as e:
        return {
            "pages": [],
            "count": 0,
            "title": "",
            "problem": "locked" if "password" in str(e).lower() else "damaged",
        }
    title = (book.get_metadata_dict() or {}).get("Title") or ""
    pages, scanned = [], 0
    for number in range(min(count, MOST_PAGES)):
        found = {"words": [], "scan": None, "photos": []}
        pages.append(found)
        try:
            page = book[number]
            turned = page.get_rotation()
            words = _words(page, raw)
            letters = "".join(word[4] for word in words)
            found["photos"], covers = _photos(page, number, folder, pdfium, raw)
            unreadable = _is_garbled(letters) if letters else True
            if turned:  # the boxes are for the page before it was turned
                words = _turned(words, turned, page)
            if unreadable or (len(letters) < 40 and covers > 0.4):
                words, found["photos"] = [], [] if covers > 0.8 else found["photos"]
                if scanned < MOST_SCANNED:
                    scanned += 1
                    scale = min(SCAN_WIDTH / (page.get_width() or 1), 8)
                    found["scan"] = f"page-{number}.png"
                    page.render(scale=scale, grayscale=True).to_pil().save(folder / found["scan"])
            elif covers > 0.85:  # a scan that was made searchable: its picture is the page, not a photo
                found["photos"] = found["photos"][1:]
            found["words"] = words
            page.close()
        except Exception as e:  # a damaged page doesn't spoil the others
            print(f"page {number + 1}: {e}", file=sys.stderr)
    return {"pages": pages, "count": count, "title": title[:300], "problem": ""}


def _turned(words, turned, page):
    """Boxes on a page that is shown turned, the way they are seen."""
    across, down = page.get_width(), page.get_height()  # of the page as it is shown
    out = []
    for left, top, right, bottom, text, size, bold in words:
        if turned == 90:
            box = (across - bottom, left, across - top, right)
        elif turned == 180:
            box = (across - right, down - bottom, across - left, down - top)
        else:
            box = (top, down - right, bottom, down - left)
        out.append([*(round(value, 2) for value in box), text, size, bold])
    return out


if __name__ == "__main__":
    place = Path(sys.argv[2])
    (place / "result.json").write_text(json.dumps(take_apart(Path(sys.argv[1]), place)), "utf-8")
