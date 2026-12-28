"""Build the controlled CFF-outline OpenType face.

The outlines are original test geometry, not extracted from another font:
A and B repeat the layout font's shapes (``test_font.py``) as unhinted CFF
charstrings, C is a ring of four cubic arcs around a square hole, and D, E
and F are thin diagonal strokes, a hairline frame and a narrow wedge, so
PostScript-outline faces can be tested against the TrueType face.
A second font gives the width of its stems, which a rasterizer can go by when
it makes letters of small sizes heavier, and wants gray text at all sizes.
A third is the first in units half as large.
FontTools is a development dependency; tests use the committed OTF.
"""

from io import BytesIO
from math import floor
from pathlib import Path

FAMILY = "Pillow WMF CFF"
STEMS_FAMILY = "Pillow WMF CFF Stems"
HALVES_FAMILY = "Pillow WMF CFF Halves"
FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/cff.otf"
# Counterclockwise outer contours fill CFF outlines (the reverse of TrueType).
POLYGONS = {
    "A": [((50, 0), (550, 0), (550, 200), (250, 200), (250, 700), (50, 700))],
    "B": [((-50, -200), (150, -200), (150, 0), (300, 0), (300, 500), (-50, 500))],
    # Two thin diagonal strokes (a V) and a hairline bar: dropouts.
    "D": [
        ((40, 700), (290, 0), (310, 0), (560, 700), (530, 700), (300, 40), (70, 700)),
        ((40, 330), (560, 330), (560, 350), (40, 350)),
    ],
    # A hairline frame: walls 25 units thick.
    "E": [
        ((40, 0), (540, 0), (540, 600), (40, 600)),
        ((65, 575), (515, 575), (515, 25), (65, 25)),
    ],
    # A narrow wedge and a shallow sliver.
    "F": [((40, 0), (90, 0), (60, 700)), ((120, 300), (600, 330), (600, 345), (120, 315))],
}
ADVANCES = {".notdef": 500, "space": 300, "A": 600, "B": 450, "C": 640, "D": 600, "E": 580, "F": 640}


def _ring(pen):
    # Four cubic quarter arcs around (320, 330) with radius 300, then a square hole.
    k = round(300 * 0.5523)
    cx, cy, r = 320, 330, 300
    pen.moveTo((cx + r, cy))
    pen.curveTo((cx + r, cy + k), (cx + k, cy + r), (cx, cy + r))
    pen.curveTo((cx - k, cy + r), (cx - r, cy + k), (cx - r, cy))
    pen.curveTo((cx - r, cy - k), (cx - k, cy - r), (cx, cy - r))
    pen.curveTo((cx + k, cy - r), (cx + r, cy - k), (cx + r, cy))
    pen.closePath()
    pen.moveTo((cx - 100, cy - 100))
    for point in ((cx - 100, cy + 100), (cx + 100, cy + 100), (cx + 100, cy - 100)):
        pen.lineTo(point)
    pen.closePath()


def _polygons(points):
    def draw(pen):
        for polygon in points:
            pen.moveTo(polygon[0])
            for point in polygon[1:]:
                pen.lineTo(point)
            pen.closePath()

    return draw


def font_bytes(family=FAMILY, private=None, scale=1):
    glyphs = {
        ".notdef": _polygons([((0, 0), (400, 0), (400, 500), (0, 500))]),
        "space": _polygons([]),
        **{name: _ring if name == "C" else _polygons(POLYGONS[name]) for name in "ABCDEF"},
    }
    return built(family, glyphs, ADVANCES, private, gray=bool(private), scale=scale)


def built(family, glyphs, advances, private=None, *, gray=False, scale=1):
    """A font of ``glyphs``, by functions that draw them with a pen, that can want ``gray`` text at all sizes.

    It has ``scale`` thousand units to the em, and what the functions draw in thousandths is as much larger."""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.boundsPen import BoundsPen
    from fontTools.pens.t2CharStringPen import T2CharStringPen
    from fontTools.pens.transformPen import TransformPen
    from fontTools.ttLib import newTable

    order = list(glyphs)
    builder = FontBuilder(1000 * scale, isTTF=False)
    builder.setupGlyphOrder(order)
    builder.setupCharacterMap({32: "space", **{ord(name): name for name in order[2:]}})
    charstrings, bearings = {}, {}
    for name, draw in glyphs.items():
        pen, bounds = T2CharStringPen(advances[name] * scale, None), BoundsPen(None)
        for target in (pen, bounds):
            draw(TransformPen(target, (scale, 0, 0, scale, 0, 0)))
        charstrings[name], bearings[name] = pen.getCharString(), floor((bounds.bounds or (0,))[0])
    builder.setupCFF(
        f"{family.replace(' ', '')}-Regular",
        {"FullName": family, "FamilyName": family, "Weight": "Regular"},
        charstrings,
        private or {},
    )
    builder.setupHorizontalMetrics({name: (advances[name] * scale, bearings[name]) for name in order})
    builder.setupHorizontalHeader(ascent=800 * scale, descent=-200 * scale, lineGap=100 * scale)
    builder.setupNameTable(
        {
            "familyName": family,
            "styleName": "Regular",
            "uniqueFontIdentifier": f"{family.replace(' ', '')}-Regular-1",
            "fullName": family,
            "psName": f"{family.replace(' ', '')}-Regular",
            "version": "Version 1.000",
            "licenseDescription": "Original test geometry dedicated to the public domain under CC0 1.0.",
            "licenseInfoURL": "https://creativecommons.org/publicdomain/zero/1.0/",
        }
    )
    builder.setupOS2(
        sTypoAscender=800 * scale,
        sTypoDescender=-200 * scale,
        sTypoLineGap=100 * scale,
        usWinAscent=900 * scale,
        usWinDescent=300 * scale,
        fsType=0,
        fsSelection=0x40,
        ulCodePageRange1=1,
        ulCodePageRange2=0,
    )
    builder.setupPost()
    if gray:
        builder.font["gasp"] = gasp = newTable("gasp")
        gasp.version, gasp.gaspRange = 1, {0xFFFF: 0xF}
    builder.font["head"].created = builder.font["head"].modified = 3786912000
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


def stems_font_bytes():
    return font_bytes(STEMS_FAMILY, {"StdVW": 150})


def halves_font_bytes():
    return font_bytes(HALVES_FAMILY, scale=2)


if __name__ == "__main__":
    FONT_PATH.write_bytes(font_bytes())
    print(FONT_PATH)
    FONT_PATH.with_name("cff-stems.otf").write_bytes(stems_font_bytes())
    FONT_PATH.with_name("cff-halves.otf").write_bytes(halves_font_bytes())
