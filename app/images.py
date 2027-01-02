"""Pictures. Always copied to local storage, and shrunk to two sizes so pages load quickly.

Each picture has a random id. Its files are "<id>.full.webp" and "<id>.card.webp" in the images folder, and
one row in the images table says which recipe it belongs to.
"""

import io
import secrets

from PIL import Image, ImageOps

from . import config

# Refuse to open anything over twice this many pixels. A small file can unpack to a huge picture.
Image.MAX_IMAGE_PIXELS = 110_000_000  # so up to 220 million, which the largest phone cameras stay under
MOST_UNPACKED = (
    80_000_000  # pixels to hold in memory. A photo (JPG) can be read at a smaller size, others can't.
)

# Longest side in pixels: "full" for the recipe page, "card" for lists.
SIZES = {"full": 1600, "card": 640}


# What photos come as. Pillow knows many more kinds, some of which start other programs or are hardly ever looked after.
KINDS = ("JPEG", "MPO", "PNG", "WEBP", "GIF", "BMP", "TIFF", "AVIF", "ICO", "PPM")


def open_safely(data, longest=SIZES["full"]):
    """A picture from its bytes, before it is unpacked. Raises an error for other kinds of files and for ones that are too large.

    longest: how many dots are needed on a side. A large JPG is then read at a half, a quarter or an eighth right away, which
    is many times faster and takes far less memory.
    """
    picture = Image.open(io.BytesIO(data), formats=[kind for kind in KINDS if kind in _known()])
    picture.draft("RGB", (longest, longest))
    if picture.width * picture.height > MOST_UNPACKED:
        raise ValueError("too large")
    return picture


def _known():
    """The kinds that this Pillow can read. AVIF is missing from some."""
    Image.init()
    return Image.OPEN


def measure(data):
    """The size and a fingerprint of a picture, as (width, height, fingerprint), or None if it can't be read.

    The fingerprint is 64 bits that say, for a tiny grey version, whether each dot is brighter than the next.
    Two sizes or crops of one photo give nearly the same bits; see looks_like().
    """
    try:
        picture = open_safely(data)
        width, height = Image.open(io.BytesIO(data)).size  # as it is in the file
        tiny = picture.convert("L").resize((9, 8), Image.Resampling.BILINEAR).tobytes()
    except Exception:  # Pillow raises many different errors for damaged files
        return None
    fingerprint = 0
    for row in range(8):
        for column in range(8):
            place = row * 9 + column
            fingerprint = fingerprint << 1 | (tiny[place] > tiny[place + 1])
    return width, height, fingerprint


def looks_like(one, other):
    """Whether two fingerprints are of the same picture. A few bits always differ after resizing."""
    return (one ^ other).bit_count() <= 6


def save(data):
    """Store a picture and return its new id.

    data: the bytes of a file in any format Pillow reads (JPG, PNG, WebP, GIF, ...).

    Raises ValueError, with a message for the person, if it can't be used. Saving afresh also drops everything
    hidden in the file, such as where a photo was taken.
    """
    if not config.has_room(len(data)):
        raise ValueError(
            "The server's disk is almost full, so no more pictures can be added. An admin has to make room first."
        )
    try:
        picture = open_safely(data)
        picture.load()
        picture = ImageOps.exif_transpose(picture)  # phones store photos sideways, with a note to turn them
    except Exception as e:  # Pillow raises many different errors for damaged files
        raise ValueError("That file isn't a picture this app can read. Try a JPG, PNG or WebP.") from e
    if min(picture.size) < 40:  # tracking pixels and icons that pages list as pictures
        raise ValueError("That picture is too small to use.")
    if picture.mode in ("RGBA", "LA", "P"):  # put see-through pictures on white rather than black
        picture = picture.convert("RGBA")
        white = Image.new("RGB", picture.size, "white")
        white.paste(picture, mask=picture.getchannel("A"))
        picture = white
    picture = picture.convert("RGB")

    image_id = new_id()
    for name, longest in SIZES.items():  # the largest first, so each can be made from the one before
        picture.thumbnail((longest, longest), Image.Resampling.LANCZOS)
        picture.save(path(image_id, name), "WEBP", quality=82)
    return image_id


def make_card(image_id):
    """Make the version of a picture for lists from the large one."""
    with Image.open(path(image_id), formats=["WEBP"]) as picture:
        picture.thumbnail((SIZES["card"], SIZES["card"]), Image.Resampling.LANCZOS)
        picture.save(path(image_id, "card"), "WEBP", quality=82)


def stacked(pages):
    """Several photos as one, below each other: the pages of a recipe for AI, which gets one picture.

    Raises ValueError if one of them can't be read.
    """
    try:
        pictures = [ImageOps.exif_transpose(open_safely(data)).convert("RGB") for data in pages]
    except Exception as e:
        raise ValueError("That file isn't a picture this app can read. Try a JPG, PNG or WebP.") from e
    width = min(max(picture.width for picture in pictures), 1200)
    pictures = [
        picture.resize((width, max(1, picture.height * width // picture.width))) for picture in pictures
    ]
    whole = Image.new("RGB", (width, sum(picture.height for picture in pictures)), "white")
    top = 0
    for picture in pictures:
        whole.paste(picture, (0, top))
        top += picture.height
    out = io.BytesIO()
    whole.save(out, "JPEG", quality=88)
    return out.getvalue()


def new_id():
    """An id for a picture that no other one has."""
    return secrets.token_urlsafe(12)


def path(image_id, size="full"):
    """Where one size of a picture is kept."""
    return config.IMAGE_DIR / f"{image_id}.{size}.webp"


def delete(image_id):
    """Remove the files of a picture. Does nothing if they are already gone."""
    for size in SIZES:
        path(image_id, size).unlink(missing_ok=True)
