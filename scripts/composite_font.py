"""Build ``test/fonts/composite.ttf``, whose letters are composite glyphs placed by known offsets.

The em is 1000 units, so at 20 pixels to the em a pixel is 50 units and an
offset of 5 units a tenth of one. The comb, the simple glyph most letters
place, has three upright bars whose edges lie at different fractions of a
pixel at that em, so that whether the scaler rounds an offset to the pixel
grid shows in which pixels each bar covers. The font has no instructions. The
geometry is original and dedicated to the public domain under CC0 1.0.
"""

from io import BytesIO
from pathlib import Path

FAMILY = "Pillow WMF Composite"
FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/composite.ttf"
# Component flags.
ROUND, METRICS, SCALED, UNSCALED = 0x4, 0x200, 0x800, 0x1000
# The comb's bars: left, right, bottom and top in units.
COMB = ((15, 90, 15, 440), (173, 248, 23, 448), (328, 403, 28, 453))
# A square whose first point lies 0.4 pixels right of and above the origin at 20 pixels to the em.
DOT = ((20, 70, 20, 70),)
# Bars 6 pixels high from one pixel after the origin, ending a whole pixel, a 25th or 6 25ths of one after it.
POSTS = {"post0": ((50, 150, 0, 300),), "post2": ((50, 152, 0, 300),), "post8": ((50, 158, 0, 300),)}
TENTHS = range(10)
# Composite letters: their advance and components, each (glyph, offset or matched points, flags, scale).
# A to J, and a to j without rounding, place the comb 10 pixels and i tenths right and i tenths up; K to T,
# and k to t without rounding, 5 pixels and i tenths left and i tenths down.
LETTERS = {
    **{chr(0x41 + i): (1000, (("comb", (500 + 5 * i, 5 * i), ROUND, None),)) for i in TENTHS},
    **{chr(0x61 + i): (1000, (("comb", (500 + 5 * i, 5 * i), 0, None),)) for i in TENTHS},
    **{chr(0x4B + i): (1000, (("comb", (-250 - 5 * i, -5 * i), ROUND, None),)) for i in TENTHS},
    **{chr(0x6B + i): (1000, (("comb", (-250 - 5 * i, -5 * i), 0, None),)) for i in TENTHS},
    # The comb half as wide again, moved 10.4 pixels across and 0.4 up: the offset with no say whether the scale
    # applies to it, scaled, unscaled, without rounding; then moved 10.6 and 0.6.
    "U": (1000, (("comb", (520, 20), ROUND, (1.5, 1)),)),
    "V": (1000, (("comb", (520, 20), ROUND | SCALED, (1.5, 1)),)),
    "W": (1000, (("comb", (520, 20), ROUND | UNSCALED, (1.5, 1)),)),
    "X": (1000, (("comb", (520, 20), 0, (1.5, 1)),)),
    "Y": (1000, (("comb", (530, 30), ROUND, (1.5, 1)),)),
    # The comb, and a dot whose first point lies on the comb's third, the top right of the first bar.
    "Z": (1000, (("comb", (0, 0), ROUND, None), ("dot", (2, 0), ROUND, None))),
    "z": (1000, (("comb", (0, 0), ROUND, None), ("dot", (2, 0), 0, None))),
    # Two combs, 0.4 and 10.6 pixels across.
    "0": (1000, (("comb", (20, 20), ROUND, None), ("comb", (530, 30), ROUND, None))),
    # A composite of a composite: 10.4 pixels across and 0.4 up of the comb 0.4 across and up, rounded or not.
    "1": (1000, (("inner", (520, 20), ROUND, None),)),
    "2": (1000, (("inner", (520, 20), 0, None),)),
    "3": (1000, (("loose", (520, 20), ROUND, None),)),
    # The comb with its own metrics: an advance of 500 in place of 1000.
    "4": (1000, (("comb", (0, 0), METRICS, None),)),
    # From U+00C0, for each tenth five posts 10 pixels and i tenths right, advancing 5 pixels: each length of
    # post with rounding, then the shortest and the longest without.
    **{
        chr(0xC0 + 5 * i + column): (250, ((post, (500 + 5 * i, 0), flags, None),))
        for i in TENTHS
        for column, (post, flags) in enumerate(
            (("post0", ROUND), ("post2", ROUND), ("post8", ROUND), ("post0", 0), ("post8", 0))
        )
    },
}
INNER = {
    "inner": (500, (("comb", (20, 20), ROUND, None),)),
    "loose": (500, (("comb", (20, 20), 0, None),)),
}


def _simple(bars):
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    pen = TTGlyphPen(None)
    for left, right, bottom, top in bars:
        pen.moveTo((left, bottom))
        for point in ((left, top), (right, top), (right, bottom)):
            pen.lineTo(point)
        pen.closePath()
    return pen.glyph()


def _composite(components):
    from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphComponent

    glyph = Glyph()
    glyph.numberOfContours = -1
    glyph.components = []
    for name, (first, second), flags, scale in components:
        component = GlyphComponent()
        component.glyphName, component.flags = name, flags
        if name == "dot":
            # Point numbers: the composite's, then the component's.
            component.firstPt, component.secondPt = first, second
        else:
            component.x, component.y = first, second
        if scale is not None:
            component.transform = [[scale[0], 0], [0, scale[1]]]
        glyph.components.append(component)
    return glyph


def font_bytes():
    from fontTools.fontBuilder import FontBuilder

    simple = {".notdef": ((0, 400, 0, 400),), "space": (), "comb": COMB, "dot": DOT, **POSTS}
    advances = {".notdef": 500, "space": 500, "comb": 500, "dot": 500} | dict.fromkeys(POSTS, 250)
    composites = INNER | LETTERS
    names = [*simple, *composites]
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap({32: "space", 0x7C: "comb"} | {ord(name): name for name in LETTERS})
    glyphs = {name: _simple(bars) for name, bars in simple.items()}
    glyphs |= {name: _composite(components) for name, (_, components) in composites.items()}
    builder.setupGlyf(glyphs)
    advances |= {name: advance for name, (advance, _) in composites.items()}
    # The left bearing is the ink's start.
    metrics = {name: (advances[name], getattr(builder.font["glyf"][name], "xMin", 0)) for name in names}
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=500, descent=-100, lineGap=0)
    compact = FAMILY.replace(" ", "")
    builder.setupNameTable(
        {
            "familyName": FAMILY,
            "styleName": "Regular",
            "uniqueFontIdentifier": f"{compact}-Regular-1",
            "fullName": FAMILY,
            "psName": f"{compact}-Regular",
            "version": "Version 1.000",
            "licenseDescription": "Original test geometry dedicated to the public domain under CC0 1.0.",
            "licenseInfoURL": "https://creativecommons.org/publicdomain/zero/1.0/",
        }
    )
    builder.setupOS2(
        sTypoAscender=500,
        sTypoDescender=-100,
        sTypoLineGap=0,
        usWinAscent=500,
        usWinDescent=100,
        xAvgCharWidth=500,
        fsType=0,
        fsSelection=0x40,
        ulCodePageRange1=1,
        ulCodePageRange2=0,
    )
    builder.setupPost()
    # Fixed timestamps keep the font byte-for-byte reproducible.
    builder.font["head"].created = builder.font["head"].modified = 3786912000
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


if __name__ == "__main__":
    FONT_PATH.write_bytes(font_bytes())
    print(FONT_PATH)
