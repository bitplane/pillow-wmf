"""Make PillowWMFSymbol.ttf, in its folder, of Wine's symbol.ttf: ``python fit_symbol.py symbol.ttf``.

It comes with the font, as its licence asks for what a changed font is made with.
"""

import sys
from io import BytesIO
from itertools import pairwise
from pathlib import Path

from fontTools.ttLib import TTFont

# The licence asks for a notice in a changed file.
SYMBOL_CHANGES = "Changed for pillow-wmf on 2026-12-25: glyphs scaled and moved to the measures of Windows' Symbol."
# The average width of Windows' Symbol, in 2048ths of the em.
AVERAGE_WIDTH = 1229
# The straight pieces of tall brackets and integrals, with the pieces that go above them and those below.
# The middle of a brace has the straight piece at both ends.
STRAIGHT_PIECES = {
    0xE7: ((0xE6,), (0xE8,)),
    0xEA: ((0xE9,), (0xEB,)),
    0xEF: ((0xEC, 0xED, 0xFC, 0xFD), (0xEE, 0xFE)),
    0xF4: ((0xF3,), (0xF5,)),
    0xF7: ((0xF6,), (0xF8,)),
    0xFA: ((0xF9,), (0xFB,)),
}


def build_symbol(data, metrics):
    """Wine's Symbol with each of its own glyphs scaled and moved to where Windows' Symbol has that character.

    Its glyphs start at the origin, and a few have another width. Text that is
    centred, or put together of pieces, falls apart with those.
    """
    # The boxes are those of the curves, not of the points that bend them.
    with TTFont(BytesIO(data), recalcBBoxes=False, recalcTimestamp=False) as font:
        glyphs, widths = font["glyf"], font["hmtx"]
        names = {code & 0xFF: name for code, name in font["cmap"].getcmap(3, 0).cmap.items()}
        boxes = symbol_metrics(metrics)
        stems = {}
        for straight, (above, below) in STRAIGHT_PIECES.items():
            target = boxes[straight][1], boxes[straight][3]
            stems |= {code: (glyphs[names[code]].yMin, *target) for code in above}
            stems |= {code: (glyphs[names[code]].yMax, *target) for code in below}
        for code, (advance, left, bottom, right, top) in boxes.items():
            name = names.get(code, ".notdef")
            glyph = glyphs[name]
            widths[name] = advance, left
            if not glyph.numberOfContours:
                continue
            across = {glyph.xMin: left, glyph.xMax: right}
            if code in stems:
                # Bends may be wider than the stand-in's, but the stem has to go on in the straight piece.
                cut, *stem = stems[code]
                own = [x for x, y in glyph.coordinates if y == cut]
                across = {min(own): stem[0], max(own): stem[1]} | across
            across, down = sorted(across.items()), [(glyph.yMin, bottom), (glyph.yMax, top)]
            for index, (x, y) in enumerate(glyph.coordinates):
                glyph.coordinates[index] = round(between(across, x)), round(between(down, y))
            glyph.xMin, glyph.yMin, glyph.xMax, glyph.yMax = left, bottom, right, top
        lefts, bottoms, rights, tops = zip(*(box for _, *box in boxes.values()), strict=True)
        head = font["head"]
        head.xMin, head.yMin, head.xMax, head.yMax = min(lefts), min(bottoms), max(rights), max(tops)
        font["OS/2"].xAvgCharWidth = AVERAGE_WIDTH
        font["name"].setName(SYMBOL_CHANGES, 10, 3, 1, 0x409)
        output = BytesIO()
        font.save(output)
        return output.getvalue()


def symbol_metrics(text):
    """The advance and the box of each byte in a table of metrics."""
    rows = (line.split() for line in text.splitlines() if not line.startswith("#"))
    return {int(code, 16): tuple(map(int, values)) for code, *values in rows}


def between(knots, value):
    """The value of a line through ``knots``, which goes on straight beyond its ends."""
    pairs = list(pairwise(knots))
    (x0, y0), (x1, y1) = next((pair for pair in pairs if value <= pair[1][0]), pairs[-1])
    return y0 + (value - x0) * (y1 - y0) / (x1 - x0)


if __name__ == "__main__":
    folder = Path(__file__).parent
    fitted = build_symbol(Path(sys.argv[1]).read_bytes(), (folder / "symbol-metrics.txt").read_text())
    (folder / "PillowWMFSymbol.ttf").write_bytes(fitted)
