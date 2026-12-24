"""Build the project's small, unhinted font for layout experiments, and its copies.

One copy has device metrics. Others differ only in what tells a rasterizer that
the font is hinted: instructions that do nothing, or the ``head`` flags that say
instructions may change advances and that the em is a whole number of pixels.
More copies give whole-pixel advances as hinted fonts do: in an ``hdmx``
table, by an ``LTSH`` table that says they scale linearly, or by instructions
that round each advance to the grid.

The outlines are original test geometry, not extracted from another font.
FontTools is a development dependency; native probes use the committed TTF.
"""

from io import BytesIO
from pathlib import Path

FAMILY = "Pillow WMF Test"
FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/layout.ttf"
DEVICE_FONT_PATH = FONT_PATH.with_name("device-metrics.ttf")
# File name: family, head flags, and whether each glyph with an outline has instructions.
HINTING_VARIANTS = {
    "layout-instructed.ttf": ("Pillow WMF Test Instructed", 0x03, True),
    "layout-advances.ttf": ("Pillow WMF Test Advances", 0x13, False),
    "layout-hinted.ttf": ("Pillow WMF Test Hinted", 0x1B, True),
}


def font_bytes():
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    # Different widths, an overhang, a descender and a blank distinguish ink
    # bounds from advances. Clockwise contours are filled TrueType outlines.
    outlines = {
        ".notdef": ((0, 0), (0, 500), (400, 500), (400, 0)),
        "space": (),
        "A": ((50, 0), (50, 700), (250, 700), (250, 200), (550, 200), (550, 0)),
        "B": ((-50, -200), (-50, 500), (300, 500), (300, 0), (150, 0), (150, -200)),
    }
    advances = {".notdef": 500, "space": 300, "A": 600, "B": 450}
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(list(outlines))
    builder.setupCharacterMap({32: "space", 65: "A", 66: "B"})
    glyphs = {}
    for name, points in outlines.items():
        pen = TTGlyphPen(None)
        if points:
            pen.moveTo(points[0])
            for point in points[1:]:
                pen.lineTo(point)
            pen.closePath()
        glyphs[name] = pen.glyph()
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics(
        {name: (advances[name], min((x for x, _ in points), default=0)) for name, points in outlines.items()}
    )
    builder.setupHorizontalHeader(ascent=800, descent=-200, lineGap=100)
    builder.setupNameTable(
        {
            "familyName": FAMILY,
            "styleName": "Regular",
            "uniqueFontIdentifier": "PillowWMFTest-Regular-1",
            "fullName": FAMILY,
            "psName": "PillowWMFTest-Regular",
            "version": "Version 1.000",
            "licenseDescription": "Original test geometry dedicated to the public domain under CC0 1.0.",
            "licenseInfoURL": "https://creativecommons.org/publicdomain/zero/1.0/",
        }
    )
    builder.setupOS2(
        sTypoAscender=800,
        sTypoDescender=-200,
        sTypoLineGap=100,
        usWinAscent=900,
        usWinDescent=300,
        fsType=0,
        fsSelection=0x40,
        ulCodePageRange1=1,
        ulCodePageRange2=0,
    )
    builder.setupPost()
    # Fixed timestamps keep fixture regeneration byte-for-byte deterministic.
    builder.font["head"].created = builder.font["head"].modified = 3786912000
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


DEVICE_CELLS = {16: (15, -4), 17: (16, -5), 18: (16, -5), 20: (17, -6), 24: (23, -6)}
# Tables whose cells are higher or lower than the proportions make those of the
# ems they leave out: at the start, on both sides of a gap, and before one.
UNEVEN_DEVICE_CELLS = {
    "Pillow WMF High Start": {8: (9, -3), 9: (10, -3), 12: (13, -4)},
    "Pillow WMF High Gap": {8: (8, -2), 14: (16, -5), 15: (17, -5), 16: (18, -6)},
    "Pillow WMF Low Gap": {12: (9, -2), 14: (15, -4)},
}


def device_font_bytes(family="Pillow WMF Device Metrics", cells=None):
    """Original outlines with conspicuous, sparse device-height overrides."""
    from fontTools.ttLib import TTFont, newTable

    with TTFont(BytesIO(font_bytes()), recalcTimestamp=False) as font:
        for record in font["name"].names:
            if record.nameID in (1, 3, 4, 6):
                record.string = family
        table = newTable("VDMX")
        table.version = 0
        table.numRecs = table.numRatios = 1
        table.ratRanges = [dict(bCharSet=1, xRatio=1, yStartRatio=1, yEndRatio=1, groupIndex=0)]
        table.groups = [DEVICE_CELLS if cells is None else cells]
        font["VDMX"] = table
        data = BytesIO()
        font.save(data)
    return data.getvalue()


# File name: family, and the hdmx, LTSH and advance-rounding instructions it has.
DEVICE_WIDTH_VARIANTS = {
    "layout-hdmx.ttf": ("Pillow WMF Test Hdmx", True, False, False),
    "layout-ltsh.ttf": ("Pillow WMF Test Ltsh", False, True, False),
    "layout-rounded.ttf": ("Pillow WMF Test Rounded", False, False, True),
    "layout-widths.ttf": ("Pillow WMF Test Widths", True, True, True),
}
# The pixels per em of the hdmx table's records.
HDMX_SIZES = range(6, 49)


def hinting_variant_bytes(name):
    """The layout font, renamed, with other ``head`` flags and perhaps instructions that move nothing."""
    from fontTools.ttLib import TTFont
    from fontTools.ttLib.tables.ttProgram import Program

    family, flags, instructed = HINTING_VARIANTS[name]
    with TTFont(BytesIO(font_bytes()), recalcTimestamp=False) as font:
        for record in font["name"].names:
            if record.nameID in (1, 3, 4):
                record.string = family
            elif record.nameID == 6:
                record.string = family.replace(" ", "")
        font["head"].flags = flags
        if instructed:
            for name in font.getGlyphOrder():
                glyph = font["glyf"][name]
                if glyph.numberOfContours > 0:
                    glyph.program = Program()
                    glyph.program.fromAssembly(["SVTCA[0]"])
            font["maxp"].maxSizeOfInstructions = 1
        data = BytesIO()
        font.save(data)
    return data.getvalue()


def device_width_variant_bytes(name):
    """The layout font, renamed, with whole-pixel advances in the tables or instructions that ``name`` asks for."""
    from fontTools.ttLib import TTFont, newTable
    from fontTools.ttLib.tables.ttProgram import Program

    family, hdmx, ltsh, rounded = DEVICE_WIDTH_VARIANTS[name]
    with TTFont(BytesIO(font_bytes()), recalcTimestamp=False) as font:
        for record in font["name"].names:
            if record.nameID in (1, 3, 4):
                record.string = family
            elif record.nameID == 6:
                record.string = family.replace(" ", "")
        order = font.getGlyphOrder()
        upem = font["head"].unitsPerEm
        if hdmx:
            table = newTable("hdmx")
            table.version = 0
            # Rounded half up, as the linear advance is.
            table.hdmx = {
                size: {glyph: (2 * font["hmtx"][glyph][0] * size + upem) // (2 * upem) for glyph in order}
                for size in HDMX_SIZES
            }
            font["hdmx"] = table
        if ltsh:
            table = newTable("LTSH")
            table.version = 0
            table.yPels = dict.fromkeys(order, 1)  # Linear from the first pixel per em.
            font["LTSH"] = table
        if rounded:
            font["head"].flags = 0x1B
            for glyph_name in order:
                glyph = font["glyf"][glyph_name]
                if glyph.numberOfContours > 0:
                    # The advance's phantom point follows the outline's points.
                    advance = len(glyph.coordinates) + 1
                    glyph.program = Program()
                    glyph.program.fromAssembly(["SVTCA[1]", f"PUSHB[] {advance}", "MDAP[1]"])
            font["maxp"].maxSizeOfInstructions = 4
            font["maxp"].maxStackElements = 1
        data = BytesIO()
        font.save(data)
    return data.getvalue()


if __name__ == "__main__":
    FONT_PATH.parent.mkdir(parents=True, exist_ok=True)
    FONT_PATH.write_bytes(font_bytes())
    DEVICE_FONT_PATH.write_bytes(device_font_bytes())
    for variant in HINTING_VARIANTS:
        FONT_PATH.with_name(variant).write_bytes(hinting_variant_bytes(variant))
    for variant in DEVICE_WIDTH_VARIANTS:
        FONT_PATH.with_name(variant).write_bytes(device_width_variant_bytes(variant))
    print(FONT_PATH, DEVICE_FONT_PATH, *HINTING_VARIANTS, *DEVICE_WIDTH_VARIANTS)
