"""Reads the words in a photo, on this server, with the program Tesseract.

A photo from a phone needs work before that: it can lie on its side, be a few degrees off, have a shadow over half the page or
show a dark card. prepare() takes care of those with Pillow alone. words() then gives every word with its place, so that
layout.py can tell the ingredients from the method next to them.
"""

import logging
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter, ImageMath, ImageOps, ImageSequence, ImageStat

from . import images
from .layout import Word
from .web import Fail

log = logging.getLogger("ladle")

LONGEST = 3200  # pixels. More doesn't help, and takes much longer.
SHORTEST = (
    2300  # small text is read far better when enlarged. Below 2000, the "1" at the start of a line gets lost.
)
SECONDS = 120
MOST_DOTS = 400_000_000  # in all of them together
MOST_PICTURES = 30  # in one file, such as a .tif from a scanner
SURE = 30  # how sure Tesseract has to be of a word, 0 to 100. Below that it is mostly specks and pictures.
SURE_OF_LINE = 45  # in a line that it is this sure of, doubtful words count too


def is_available():
    """Whether Tesseract is installed."""
    return bool(shutil.which("tesseract"))


def _run(picture, *options):
    """Run Tesseract on a picture and return what it prints."""
    program = shutil.which("tesseract")
    if not program:
        raise Fail("Reading photos needs the tesseract program, which isn't installed here.")
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "photo.png"
        picture.save(file)
        try:
            result = subprocess.run(
                [program, str(file), "-", *options],
                capture_output=True,
                timeout=SECONDS,
                text=True,
                errors="replace",
            )
        except subprocess.TimeoutExpired as e:
            raise Fail("Reading that photo took too long. Try one that shows just the recipe.") from e
    if result.returncode:
        raise Fail("The photo couldn't be read on this server: " + result.stderr.strip()[-200:], 500)
    return result.stdout


def open_pictures(data):
    """The pictures in a file, upright and in grey. Nearly always one, but a scanner can put several pages in a .tif."""
    try:
        file = images.open_safely(data, 5000)  # letters need more dots than a photo on a page
        frames = ImageSequence.Iterator(file) if file.format == "TIFF" else [file]
        out = []
        unpacked = 0
        for frame in frames:
            unpacked += frame.width * frame.height
            if unpacked > MOST_DOTS:
                break
            picture = ImageOps.exif_transpose(frame)
            if picture.mode in ("RGBA", "LA", "P", "PA"):  # see-through parts are white, not black
                picture = picture.convert("RGBA")
                white = Image.new("RGBA", picture.size, "white")
                picture = Image.alpha_composite(white, picture)
            if picture.mode.startswith("I;16") or picture.mode in ("I", "F"):  # 16 bits for each dot
                low, high = picture.convert("F").getextrema()
                scale = 255 / ((high - low) or 1)
                picture = picture.convert("F").point(
                    lambda value, low=low, scale=scale: (value - low) * scale
                )
            grey = picture.convert("L")
            if picture.mode == "1":  # only black and white dots: grey has to be made of them again
                grey = grey.filter(ImageFilter.GaussianBlur(1.2))
            out.append(grey)
            if len(out) == MOST_PICTURES:
                break
        return out
    except Exception as e:  # Pillow raises many different errors for damaged files
        heic = data[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1", b"ftyphevc", b"ftypmsf1", b"ftypheim")
        raise Fail(
            "This is a HEIC photo, which this server can't open. Send it from the phone itself, or save it as a JPG."
            if heic
            else "That file isn't a picture this app can read. Try a JPG or PNG."
        ) from e


def _share(photo, part):
    """The brightness that this part of all dots is below."""
    dots, count = photo.width * photo.height, 0
    for value, share in enumerate(photo.histogram()):
        count += share
        if count > part * dots:
            return value
    return 255


def _is_dark_card(photo):
    """Whether the letters are lighter than what is around them. A dim photo of white paper isn't a dark card."""
    small = photo.copy()
    small.thumbnail((900, 900))
    around = small.filter(ImageFilter.GaussianBlur(9))
    lighter = ImageStat.Stat(ImageChops.subtract(small, around, 1, -12)).mean[0]
    darker = ImageStat.Stat(ImageChops.subtract(around, small, 1, -12)).mean[0]
    return lighter > 1.25 * darker


PAPER = 0.14  # less dark than this, compared with the letters nearby, is paper
INK = 0.95  # darker than this is ink


def _even_light(photo):
    """Black letters on white paper, whatever the light was.

    How dark every dot is gets measured from the brightness of the paper around it, and compared with the letters nearby. That
    takes out shadows and dim corners. Where there are no letters, it is compared with those elsewhere, so that specks stay pale.
    """
    small = photo.copy()
    small.thumbnail((400, 400))
    side = min(max(7, min(small.size) // 12) | 1, 25)
    paper = small.filter(ImageFilter.MaxFilter(side)).filter(
        ImageFilter.MinFilter(side)
    )  # fills in the letters
    paper = paper.filter(ImageFilter.GaussianBlur(side / 3))
    ink = small.filter(ImageFilter.MinFilter(side)).filter(ImageFilter.GaussianBlur(side / 2))
    contrast = ImageChops.subtract(paper, ink)
    least = max(12, _share(contrast, 0.85) * 0.4)
    contrast = contrast.point(lambda value: max(value, least)).resize(photo.size, Image.Resampling.BICUBIC)
    paper = paper.resize(photo.size, Image.Resampling.BICUBIC)
    even = ImageMath.lambda_eval(
        lambda args: args["convert"](
            args["min"](
                args["max"](
                    255
                    - ((args["paper"] - args["photo"]) / args["float"](args["contrast"]) - PAPER)
                    * 255
                    / (INK - PAPER),
                    0,
                ),
                255,
            ),
            "L",
        ),
        photo=photo,
        paper=paper,
        contrast=contrast,
    )
    return even


def _tilt(photo):
    """How many degrees a page is off, up to 12 either way. Lines of text that are level give the sharpest rows."""
    small = photo.copy()
    small.thumbnail((900, 900))
    small = ImageOps.invert(small)
    small = small.point(lambda value: 255 if value > 90 else 0)

    def sharpness(degrees):
        """How much the rows of the picture differ from each other when it is turned by this much."""
        turned = small.rotate(degrees, Image.Resampling.BILINEAR)
        rows = turned.resize((1, turned.height), Image.Resampling.BOX)
        steps = ImageChops.difference(rows, ImageChops.offset(rows, 0, 1))
        return ImageStat.Stat(steps).sum2[0]

    best = max((step / 2 for step in range(-24, 25)), key=sharpness)
    best = max((best + step / 10 for step in range(-4, 5)), key=sharpness)
    return best if sharpness(best) > 1.08 * sharpness(0) else 0.0


def _quarter_turns(photo):
    """How many degrees to turn a page that lies on its side or upside down: 0, 90, 180 or 270."""
    try:
        said = _run(photo, "--psm", "0")
    except Fail:  # too few letters to tell
        return 0
    turn = re.search(r"Rotate: (\d+)", said)
    sure = re.search(r"Orientation confidence: ([\d.]+)", said)
    return int(turn.group(1)) if turn and sure and float(sure.group(1)) > 2.5 else 0


def _resize(photo):
    """The size that is read best."""
    longest = max(photo.size)
    factor = SHORTEST / longest if longest < SHORTEST else LONGEST / longest if longest > LONGEST else 1
    if factor == 1:
        return photo
    size = (max(1, round(photo.width * factor)), max(1, round(photo.height * factor)))
    return photo.resize(size, Image.Resampling.LANCZOS)


def prepare(photo):
    """A grey photo made ready for reading: even light, dark letters on white, and level."""
    dark, light = (_share(photo, part) for part in (0.02, 0.9))
    soften = (
        0.6 if light - dark > 110 else 1.3
    )  # letters with hard edges are read worse, a dim photo is full of specks
    photo = _resize(photo).filter(ImageFilter.GaussianBlur(soften))
    if _is_dark_card(photo):
        photo = ImageOps.invert(photo)
    photo = _even_light(photo)
    turn = _quarter_turns(photo)
    if turn:
        photo = photo.rotate(-turn, expand=True, fillcolor=255)
    tilt = _tilt(photo)
    if abs(tilt) >= 0.3:
        photo = photo.rotate(tilt, Image.Resampling.BICUBIC, expand=True, fillcolor=255)
    return photo


def words(photo, mode="3"):
    """The words in a prepared picture with their places.

    mode: how Tesseract looks at the page (its option --psm). 3 finds the parts of a page by itself, 4 takes it as one column,
          11 looks for text anywhere.
    """
    lines: dict[tuple, list] = {}
    for row in _run(photo, "--psm", mode, "tsv").splitlines()[1:]:
        cells = row.split("\t")
        if len(cells) < 12 or cells[0] != "5" or not cells[11].strip():
            continue
        left, top, width, height = map(int, cells[6:10])
        text = _correct(cells[11].strip())
        if text and height <= photo.height / 5:
            word = Word(left, top, left + width, top + height, text)
            lines.setdefault(tuple(cells[1:5]), []).append((float(cells[10]), word))
    out = []
    for line in lines.values():
        while (
            line
            and re.fullmatch(r"[^\W\dAaI_]|[^\w\s½¼¾⅓⅔(]", line[0][1].text)
            and line[0][1].text not in "-–—"
        ):
            line.pop(0)  # a bullet, which comes out as "e" or "¢", or a speck
        if not line:
            continue
        average = sum(sure for sure, _ in line) / len(line)
        for sure, word in line:
            is_word = re.search(r"\d|[^\W\d_]{2}|^[AaI&]$", word.text)
            if sure >= SURE or (average >= SURE_OF_LINE and sure > 5 and is_word):
                out.append(word)
    return _same_height(out)


def _same_height(found):
    """Give the words on a line the same height. "cream" is lower than "flour", but not because its letters are smaller."""
    for word in found:
        low = not re.search(r"[A-Z\dbdfhklt½¼¾⅓⅔]", word.text)  # no tall letters
        deep = re.search(r"[gjpqy,;(){}/]", word.text)
        share = (0.72 if low else 1.0) + (0.25 if deep else 0.0)
        word.size = max(1.0, (word.bottom - word.top) / share)
        if low:  # as high as its neighbors, so that they are seen to be on one line
            word.top = word.bottom - max(word.bottom - word.top, round(word.size))
    return found


def _correct(text):
    """One word without the marks that a border or a stain leaves behind."""
    if re.fullmatch(r"[|¦_~=—\-«»©®°.,:;'‘’\"“”]+", text) and text not in ("-", "–", "—"):
        return ""
    return re.sub(r"^[|¦—_]+(?=\w)|[|¦]+$", "", text)
