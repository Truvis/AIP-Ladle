"""Draws the patterns that can lie behind the pages: app/static/patterns/*.svg.

    python3 docs/make_patterns.py

Each is a square that repeats without a seam. Wood and herbs are large ones with everything in a random place, so nobody sees
them repeat; the start of the random numbers is fixed, so the same script always draws the same. They are only shapes: app.css gives them their color, the site's green, and
decides how strongly they show. That way one file does for light and for dark mode.
"""

import math
import random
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
    """Sprigs of basil, rosemary and olive, thrown over the page at random: none at the same angle, and no two too close."""
    chance, size, placed = random.Random(11), 1000, []
    far = lambda one, other: min(abs(one - other), size - abs(one - other))  # also over the edge
    for _ in range(4000):
        x, y = chance.uniform(0, size), chance.uniform(0, size)
        if all(math.hypot(far(x, a), far(y, b)) > 118 for a, b, *_ in placed):
            placed.append((x, y, chance.uniform(0, 360), chance.uniform(0.7, 1.25), chance.choice("bro")))
    sprigs = {"b": basil(), "r": rosemary(), "o": olive()}
    shapes = ["<defs>", *(f'<g id="{name}">{sprig}</g>' for name, sprig in sprigs.items()), "</defs>"]
    for across in (-size, 0, size):  # what sticks out on one side comes in again on the other
        for down in (-size, 0, size):
            for x, y, angle, scale, name in placed:
                if -50 < x + across < size + 50 and -50 < y + down < size + 50:
                    place = (round(x + across), round(y + down), round(angle), round(scale, 2))
                    shapes.append(turned(*place, f'<use href="#{name}"/>'))
    return picture(size, *shapes)


def grain(chance, width, height):
    """The lines on one board: they run along it, wander, and bend around a knot if it has one.

    Every line is as dark as chance has it, and some are worn away. No two boards have the same number of them.
    """
    close, worn, wild = chance.uniform(0.75, 1.7), chance.uniform(0.05, 0.4), chance.uniform(5, 16)
    knots = [
        (chance.uniform(0.15, 0.85) * width, chance.uniform(0.3, 0.7) * height, chance.uniform(5, 11))
        for _ in range(chance.choice((0, 0, 1, 1, 2)))
    ]
    waves = [
        (chance.uniform(0.4, 1) / 2**step, chance.uniform(0.6, 1.3) * 2**step, chance.uniform(0, 7))
        for step in range(4)
    ]
    lean, lines = chance.uniform(-0.045, 0.045), []

    def bent(x, y):
        """Where a line that would be at this height runs in fact."""
        out = y + lean * (x - width / 2)
        out += wild * sum(
            much * math.sin(often * 2 * math.pi * x / 620 + start + y / 46) for much, often, start in waves
        )
        for across, down, large in knots:
            beside = out - down
            near = math.exp(-(((x - across) / (large * 5)) ** 2)) * math.exp(-abs(beside) / (large * 3))
            out += math.copysign(large * 1.7 * near, beside)
        return out

    y = chance.uniform(-16, -8)
    while y < height + 16:
        start = -10.0
        while start < width:  # a line stops and goes on, as real ones do
            end = min(start + chance.uniform(140, 560), width + 10)
            if chance.random() < worn:
                start = end
                continue
            steps = max(2, round((end - start) / 38))
            points = [(start + (end - start) * step / steps, 0) for step in range(steps + 1)]
            points = [(x, bent(x, y)) for x, _ in points]
            path = f"M{points[0][0]:.0f} {points[0][1]:.0f}"
            for (ax, ay), (bx, by) in zip(
                points[1:-1], points[2:], strict=True
            ):  # smooth: through the middles
                path += f"Q{ax:.0f} {ay:.0f} {(ax + bx) / 2:.0f} {(ay + by) / 2:.1f}"
            dark = chance.choice((0.3, 0.45, 0.6, 0.8, 1))
            lines.append(
                f'<path d="{path}" stroke-width="{chance.choice((0.7, 0.9, 1.1, 1.4, 1.9))}" opacity="{dark}"/>'
            )
            start = end + chance.uniform(8, 120)
        y += close * chance.choice((4, 6, 8, 11, 15, 22))
    for across, down, large in knots:
        for part in (1, 0.62, 0.28):
            lines.append(
                f'<ellipse cx="{across:.0f}" cy="{down:.0f}" rx="{large * part * 1.5:.1f}" ry="{large * part * 0.85:.1f}" stroke-width="1"/>'
            )
    return "".join(lines)


def wood():
    """A table of boards, each of another width and length, with the grain drawn as thin lines."""
    chance, size, shapes, top = random.Random(5), 1400, [], 0
    heights = [chance.randint(60, 200) for _ in range(11)]
    heights = [round(height * size / sum(heights)) for height in heights]
    heights[-1] += size - sum(heights)
    for height in heights:
        start = first = chance.randint(0, 500)
        while start < first + size:
            width = chance.randint(330, 1050)
            if first + size - start - width < 330:  # no short piece at the end
                width = first + size - start
            name = f"c{len(shapes)}"
            one = f'<clipPath id="{name}"><rect width="{width}" height="{height}"/></clipPath><g clip-path="url(#{name})">{grain(chance, width, height)}</g>'
            edge = f'<path d="M0 0H{width}M0 0V{height}" stroke-width="1" opacity="{chance.uniform(0.25, 0.7):.2f}"/>'
            shapes.append(
                f'<g id="b{len(shapes)}" transform="translate({start} {top})" opacity="{chance.uniform(0.45, 1):.2f}">{one}{edge}</g>'
            )
            if start + width > size:  # goes on at the other side
                shapes.append(f'<use href="#b{len(shapes) - 1}" x="{-size}"/>')
            start += width
        top += height
    return picture(size, '<g fill="none" stroke="#000" stroke-linecap="round">', *shapes, "</g>")


def gingham():
    """A checked tablecloth: stripes both ways, darker where they cross."""
    stripes = '<path d="M0 0H20V40H0Z" opacity=".5"/><path d="M0 0H40V20H0Z" opacity=".5"/>'
    return picture(40, stripes)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for draw in (wood, herbs, gingham):
        file = OUT / f"{draw.__name__}.svg"
        file.write_text(draw(), "utf-8")
        print(file.name, file.stat().st_size, "bytes")
