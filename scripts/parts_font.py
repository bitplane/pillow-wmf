"""Build ``test/fonts/parts*.ttf``, whose letters are parts that have a scale, or that lend their metrics.

The em is 2048 units, so at 16 pixels to the em a unit is half a 64th of a
pixel. ``SCALES`` has the parts with a scale: each letter is a stack of bars, a
pixel high, that end next to the middle of a pixel, some of them on another
side of it if the scale is applied before the size than after it, or if the
result is rounded otherwise. In ``A`` the bars have no scale: they end a 64th
before the middle of a pixel, on it and a 64th after it, twice.

In ``BORROWED`` a post stands a pixel and a half right of its side bearing, in
a letter with another post that stands on its own. The parts of the hinted font
have instructions, which touch a point and move none. The geometry is original
and dedicated to the public domain under CC0 1.0.
"""

from io import BytesIO
from itertools import cycle
from math import floor
from pathlib import Path

FAMILY = "Pillow WMF Parts"
HINTED_FAMILY = "Pillow WMF Parts Hinted"
FONTS = Path(__file__).resolve().parents[1] / "test/fonts"
FACES = {FAMILY: FONTS / "parts.ttf", HINTED_FAMILY: FONTS / "parts-hinted.ttf"}
EM, PPEM, PIXEL = 2048, 16, 128
ROUND, METRICS = 0x4, 0x200
BARS = 6
# The scale across of each letter's stack.
SCALES = {"B": 0.81, "C": 1.5, "D": 1 / 3, "E": 1.23, "F": 0.7, "G": -0.81, "H": -1.23, "J": 0.57}
PLAIN = tuple(64 * pixels + past for pixels in (2, 4) for past in (31, 32, 33))
# Where the odd post's ink begins, in units, and its side bearing.
INK, BEARING = 256, 64
# The parts of a letter that borrows metrics: each (glyph, offset, flags); then its own bearing and advance.
BORROWED = {
    "K": ((("odd", (0, 0), METRICS), ("post", (640, 0), 0)), BEARING),
    "L": ((("post", (640, 0), 0), ("odd", (0, 0), METRICS)), BEARING),
    "M": ((("odd", (0, 0), 0), ("post", (640, 0), 0)), INK),
    "N": ((("odd", (0, 0), 0), ("post", (640, 0), 0)), BEARING),
    "O": ((("odd", (0, 0), METRICS), ("post", (640, 0), 0)), INK),
    "P": ((("post", (640, 0), METRICS), ("odd", (0, 0), 0)), INK),
}
ADVANCE = 10 * PIXEL


def ways(x, scale):
    """Where a scaled part's point may lie, in 64ths of a pixel, by what is rounded when."""
    fixed = round(scale * 0x4000) / 0x4000
    size = PPEM * 64 / EM

    def near(value):
        return floor(value + 0.5)

    return {
        "size, scale": near(near(x * size) * fixed),
        "scale, size": near(near(x * fixed) * size),
        "once": near(x * fixed * size),
        "size, scale down": floor(near(x * size) * fixed),
        "scale down, size": near(floor(x * fixed) * size),
        "once down": floor(x * fixed * size),
    }


def ends(scale):
    """The ends of a stack's bars in units: the first that tell most of these ways apart."""
    found = {}
    for x in range(2 * PIXEL, int(9 * PIXEL / abs(scale)) if abs(scale) > 1 else 9 * PIXEL):
        sides = tuple((place - 32) // 64 for place in ways(x, scale).values())
        if len(set(sides)) > 1:
            found.setdefault(tuple(side - min(sides) for side in sides), []).append(x)
    chosen = []
    for places in cycle(sorted(found.values(), key=len)):
        if places:
            chosen.append(places.pop(0))
        if len(chosen) == BARS or not any(found.values()):
            return chosen


def _simple(bars):
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    pen = TTGlyphPen(None)
    for left, right, bottom, top in bars:
        pen.moveTo((left, bottom))
        for point in ((left, top), (right, top), (right, bottom)):
            pen.lineTo(point)
        pen.closePath()
    return pen.glyph()


def _composite(parts):
    from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphComponent

    glyph = Glyph()
    glyph.numberOfContours, glyph.components = -1, []
    for name, (x, y), flags, scale in parts:
        part = GlyphComponent()
        part.glyphName, part.x, part.y, part.flags = name, x, y, flags
        if scale is not None:
            part.transform = [[scale, 0], [0, 1.0]]
        glyph.components.append(part)
    return glyph


def _stack(ends):
    return _simple([(0, end, PIXEL * row, PIXEL * (row + 1)) for row, end in enumerate(ends)])


def _program(text):
    from fontTools.ttLib.tables.ttProgram import Program

    program = Program()
    program.fromAssembly(text.split("\n"))
    return program


def _hinted(font):
    """Give the parts instructions that say that their first point is where it is."""
    from fontTools.ttLib import newTable

    # An empty function, and a control value program that keeps dropout control off.
    for tag, text in (("fpgm", "PUSH[] 0\nFDEF[]\nENDF[]"), ("prep", "PUSH[] 0\nSCANCTRL[]")):
        font[tag] = newTable(tag)
        font[tag].program = _program(text)
    table = font["glyf"]
    for name in table.glyphs:
        if table[name].numberOfContours > 0:
            table[name].program = _program("SVTCA[0]\nPUSH[] 0\nMDAP[0]")
    limits = font["maxp"]
    limits.maxZones, limits.maxFunctionDefs, limits.maxStackElements = 2, 1, 16
    limits.maxSizeOfInstructions = 16


def font_bytes(family=FAMILY):
    from fontTools.fontBuilder import FontBuilder

    glyphs = {
        ".notdef": _simple([(0, 512, 0, 512)]),
        "space": _simple(()),
        "odd": _simple([(INK, INK + PIXEL, 0, 5 * PIXEL)]),
        "post": _simple([(0, PIXEL, 0, 3 * PIXEL)]),
        "A": _stack([2 * end for end in PLAIN]),
    }
    bearings = {"odd": BEARING}
    for letter, scale in SCALES.items():
        glyphs[f"stack{letter}"] = _stack(ends(scale))
        # A stack turned about ends 9 pixels right of the origin.
        glyphs[letter] = _composite([(f"stack{letter}", (9 * PIXEL * (scale < 0), 0), ROUND, scale)])
    for letter, (parts, bearing) in BORROWED.items():
        glyphs[letter] = _composite([(*part, None) for part in parts])
        bearings[letter] = bearing
    builder = FontBuilder(EM, isTTF=True)
    builder.setupGlyphOrder(list(glyphs))
    letters = ("A", *SCALES, *BORROWED)
    builder.setupCharacterMap({32: "space", 0x7C: "post"} | {ord(letter): letter for letter in letters})
    builder.setupGlyf(glyphs)
    table = builder.font["glyf"]
    builder.setupHorizontalMetrics(
        {name: (ADVANCE, bearings.get(name, getattr(table[name], "xMin", 0))) for name in glyphs}
    )
    builder.setupHorizontalHeader(ascent=EM, descent=-256, lineGap=0)
    compact = family.replace(" ", "")
    builder.setupNameTable(
        {
            "familyName": family,
            "styleName": "Regular",
            "uniqueFontIdentifier": f"{compact}-Regular-1",
            "fullName": family,
            "psName": f"{compact}-Regular",
            "version": "Version 1.000",
            "licenseDescription": "Original test geometry dedicated to the public domain under CC0 1.0.",
            "licenseInfoURL": "https://creativecommons.org/publicdomain/zero/1.0/",
        }
    )
    builder.setupOS2(
        sTypoAscender=EM,
        sTypoDescender=-256,
        sTypoLineGap=0,
        usWinAscent=EM,
        usWinDescent=256,
        xAvgCharWidth=ADVANCE,
        fsType=0,
        fsSelection=0x40,
        ulCodePageRange1=1,
        ulCodePageRange2=0,
    )
    builder.setupPost()
    if family == HINTED_FAMILY:
        _hinted(builder.font)
    # Fixed timestamps keep the font byte-for-byte reproducible.
    builder.font["head"].created = builder.font["head"].modified = 3786912000
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


if __name__ == "__main__":
    for family, path in FACES.items():
        path.write_bytes(font_bytes(family))
        print(path)
