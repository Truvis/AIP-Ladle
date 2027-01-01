"""Draws the patterns that can lie behind the pages: app/static/patterns/*.svg.

    python3 docs/make_patterns.py

Each is a small square that repeats without a seam. They are only shapes: app.css gives them their color, the site's green, and
decides how strongly they show. That way one file does for light and for dark mode.
"""

import math
from pathlib import Path

OUT = Path(__file__).parent.parent / "app" / "static" / "patterns"


def picture(size, *shapes):
    """An SVG file of this size, in pixels."""
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 {size} {size}">{"".join(shapes)}</svg>\n'


def turned(x, y, angle, scale, shape):
    """A shape at this place, turned by an angle in degrees and made larger or smaller."""
    return f'<g transform="translate({x:g} {y:g}) rotate({angle:g}) scale({scale:g})">{shape}</g>'


def leaf(x, y, angle, length, width):
    """A filled leaf that starts at a point, with the vein in the middle left open."""
    half = width / 2
    sides = [
        f"M0 {side * 0.7:g}C{length * 0.25:g} {side * half * 1.5:g} {length * 0.7:g} {side * half * 1.3:g} {length:g} 0L0 {side * 0.7:g}Z"
        for side in (-1, 1)
    ]
    return turned(x, y, angle, 1, f'<path d="{"".join(sides)}"/>')


def stem(path):
    """A thin line with round ends."""
    return f'<path d="{path}" fill="none" stroke="#000" stroke-width="1.5" stroke-linecap="round"/>'


def basil():
    """A sprig with pairs of broad leaves that get smaller towards the top."""
    parts = [stem("M0 34C1 14 -1 -8 0 -24")]
    for y, length, width in ((16, 21, 13), (0, 18, 11), (-13, 13, 8)):
        parts += [leaf(0, y, -32, length, width), leaf(0, y, -148, length, width)]
    return "".join([*parts, leaf(0, -23, -90, 13, 8)])


def rosemary():
    """A bent twig with many needles."""
    parts = [stem("M-4 36C2 14 4 -10 -2 -34")]
    for step in range(11):
        y = 26 - step * 5.6
        x = 2.4 * math.cos((y + 4) / 24)
        length = 13 - step * 0.45
        parts += [leaf(x, y, -48, length, 3.4), leaf(x, y, -132, length, 3.4)]
    return "".join([*parts, leaf(-2, -34, -92, 9, 3.4)])


def olive():
    """A small branch with narrow leaves and two olives."""
    parts = [stem("M-30 8C-12 2 10 -2 30 -10")]
    for x, y, angle in (
        (-18, 4, -62),
        (-12, 2.5, 40),
        (-2, 0, -58),
        (6, -1.5, 44),
        (15, -4.5, -56),
        (29, -9.6, -18),
    ):
        parts.append(leaf(x, y, angle, 18, 6.5))
    for x, y in ((-3, 12), (17, 8)):
        parts += [f'<ellipse cx="{x}" cy="{y}" rx="4.2" ry="5.4"/>', stem(f"M{x} {y - 5}L{x + 1} {y - 11}")]
    return "".join(parts)


def herbs():
    """Sprigs of basil, rosemary and olive, loosely spread, with a few dots between them."""
    size = 300
    sprigs = {"b": basil(), "r": rosemary(), "o": olive()}
    shapes = ["<defs>", *(f'<g id="{name}">{sprig}</g>' for name, sprig in sprigs.items()), "</defs>"]
    spread = (
        (48, 60, -18, 1.0, "b"),
        (150, 42, 62, 0.92, "r"),
        (248, 84, 8, 1.0, "o"),
        (110, 138, 24, 0.95, "o"),
        (206, 176, -28, 1.0, "b"),
        (38, 196, 38, 0.95, "r"),
        (122, 246, -64, 0.95, "b"),
        (262, 262, -24, 0.95, "r"),
    )
    dots = (
        (96, 30),
        (202, 40),
        (28, 128),
        (170, 104),
        (272, 150),
        (84, 196),
        (164, 214),
        (196, 262),
        (52, 268),
        (296, 24),
    )
    for across in (-size, 0, size):  # what sticks out on one side comes in again on the other
        for down in (-size, 0, size):
            for x, y, angle, scale, name in spread:
                if -50 < x + across < size + 50 and -50 < y + down < size + 50:
                    shapes.append(turned(x + across, y + down, angle, scale, f'<use href="#{name}"/>'))
    shapes += [f'<circle cx="{x}" cy="{y}" r="1.8"/>' for x, y in dots]
    return picture(size, *shapes)


def gingham():
    """A checked tablecloth: stripes both ways, darker where they cross."""
    stripes = '<path d="M0 0H20V40H0Z" opacity=".5"/><path d="M0 0H40V20H0Z" opacity=".5"/>'
    return picture(40, stripes)


def tiles():
    """Kitchen tiles: rings that overlap, so each tile has a flower of four petals."""
    size, r = 72, 36
    petals = []
    for x, y, angle in ((0, 0, 45), (size, 0, 135), (size, size, 225), (0, size, 315)):
        long = r * math.sqrt(2)
        petals.append(
            turned(
                x,
                y,
                angle,
                1,
                f'<path d="M7 0Q{long / 2:g} -17 {long - 7:g} 0Q{long / 2:g} 17 7 0Z" fill="none" stroke="#000" stroke-width="1.6" stroke-linejoin="round"/>',
            )
        )
    dots = '<circle cx="36" cy="36" r="2.6"/>' + "".join(
        f'<circle cx="{x}" cy="{y}" r="2.6"/>' for x in (0, size) for y in (0, size)
    )
    dots += "".join(
        f'<path d="M{x} {y - 4}L{x + 4} {y}L{x} {y + 4}L{x - 4} {y}Z"/>'
        for x, y in ((36, 0), (36, size), (0, 36), (size, 36))
    )
    return picture(size, *petals, dots)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for draw in (herbs, gingham, tiles):
        file = OUT / f"{draw.__name__}.svg"
        file.write_text(draw(), "utf-8")
        print(file.name, file.stat().st_size, "bytes")
