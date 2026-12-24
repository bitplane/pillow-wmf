"""TrueType faces with tables that leave no outline, em, cell or average width, or bounds of 0, that FreeType does
not scale or hint, or with a damaged glyph, and EMF sheets drawn with them.

``python scripts/broken_fonts.py`` writes the faces to ``test/fonts/broken``,
where the font globs of the tests do not reach them. The reference workflow
installs them as it installs the other test fonts, goes on where Windows
loads no font from one, and says how many it loaded from each. Each face's A
and B are boxes, unlike any letter of a face that might stand in for it, so a
sheet shows which face Windows drew. Only the faces Windows loads have
sheets: text in another face stands in for those it refuses.

The clip faces' glyphs are bars (``BARS``), and their head boxes are narrower
than the bars, or shifted from them. The faces of ``strike_fonts.py``, with
embedded bitmap strikes, are written here too.
"""

import struct
import sys
from io import BytesIO
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

import strike_fonts
from emf_drawing import Drawing
from emf_feature_fixtures import ext_text_w

from pillow_wmf.emf import fixed, variable
from pillow_wmf.emf.objects import LogFont

TA_BASELINE = 24
FONTS = Path(__file__).resolve().parents[1] / "test/fonts/broken"
# Name -> glyph code, advance and box, in a 1000-unit em.
GLYPHS = {
    ".notdef": (None, 500, (50, 0, 450, 700)),
    "space": (0x20, 300, None),
    "A": (0x41, 600, (50, 0, 550, 700)),
    "B": (0x42, 400, (50, -200, 350, 800)),
}


def _table(tag, data):
    from fontTools.ttLib.tables.DefaultTable import DefaultTable

    table = DefaultTable(tag)
    table.data = data
    return table


def strikes(*, outlines=False, bitmaps=True, lent=True):
    """Outlines for .notdef alone, as FontForge writes a bitmap font, so FreeType scales no glyph; with ``outlines``,
    A and B keep theirs.

    With ``bitmaps``, a one-bit strike at 24 pixels per em has A as a bar 3
    pixels wide and 14 high, and B as one 8 wide and 3 high, with advances of
    18 and 12 pixels where the outlines have 14 and 10. With ``lent`` too,
    EBSC lends the strike to 20.
    """

    def change(font):
        from fontTools.ttLib.tables._g_l_y_f import Glyph

        if not outlines:
            for name in ("A", "B"):
                font["glyf"][name] = Glyph()
        if not bitmaps:
            return
        # SmallGlyphMetrics (height, width, x bearing, y bearing, advance), then byte-aligned rows.
        images = (
            struct.pack("<BBbbB", 14, 3, 2, 14, 18) + b"\xe0" * 14,
            struct.pack("<BBbbB", 3, 8, 1, 8, 12) + b"\xff" * 3,
        )
        lines = struct.pack(">bbBbbbbbbbxx", 19, -5, 18, 1, 0, 0, 1, 0, 14, 0)
        # One size whose subtable of index format 1 holds glyphs 2 and 3 in image format 1.
        subtable = struct.pack(">HHI3I", 1, 1, 4, 0, len(images[0]), sum(map(len, images)))
        array = struct.pack(">HHI", 2, 3, 8)
        size = struct.pack(">4I", 56, len(array + subtable), 1, 0) + lines + lines
        size += struct.pack(">HHBBBb", 2, 3, 24, 24, 1, 1)
        font["EBLC"] = _table("EBLC", struct.pack(">II", 0x20000, 1) + size + array + subtable)
        font["EBDT"] = _table("EBDT", struct.pack(">I", 0x20000) + b"".join(images))
        if lent:
            font["EBSC"] = _table("EBSC", struct.pack(">II", 0x20000, 1) + lines + lines + bytes((20, 20, 24, 24)))

    return change


def damaged(font):
    """B's outline ends a contour at point 65535, past its points: FreeType loads no outline for it."""
    from fontTools.ttLib.tables._g_l_y_f import Glyph

    glyf = font["glyf"]
    data = bytearray(glyf["B"].compile(glyf))
    struct.pack_into(">H", data, 10, 0xFFFF)
    glyf["B"] = Glyph(bytes(data))


def instructions(tag):
    """A font program or control value program of one undefined instruction, 0x7B, which FreeType does not run."""

    def change(font):
        from fontTools.ttLib import newTable
        from fontTools.ttLib.tables import ttProgram

        table = newTable(tag)
        table.program = ttProgram.Program()
        table.program.fromBytecode(b"\x7b")
        font[tag] = table

    return change


def reach(font):
    """A as wide as the em: an advance of 1000 and a box from 50 to 950."""
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    pen = TTGlyphPen(None)
    pen.moveTo((50, 0))
    for point in ((50, 700), (950, 700), (950, 0)):
        pen.lineTo(point)
    pen.closePath()
    font["glyf"]["A"] = pen.glyph()
    font["hmtx"]["A"] = (1000, 50)


def bar_and_triangle(font):
    """A a bar 250 units wide, and B a triangle with its apex over the middle of a base 400 wide. Without a gasp
    table GDI takes five rows of ClearType samples a pixel."""
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    for name, points, advance in (
        ("A", ((50, 0), (50, 700), (300, 700), (300, 0)), 350),
        ("B", ((50, 0), (250, 700), (450, 0)), 500),
    ):
        pen = TTGlyphPen(None)
        pen.moveTo(points[0])
        for point in points[1:]:
            pen.lineTo(point)
        pen.closePath()
        font["glyf"][name] = pen.glyph()
        font["hmtx"][name] = (advance, 50)


def one_row(font):
    """The glyphs of ``bar_and_triangle``, and a gasp table of version 1 that asks for grid fitting and smoothing
    at every size but not SYMMETRIC_SMOOTHING, so that GDI takes one row of ClearType samples a pixel."""
    from fontTools.ttLib import newTable

    bar_and_triangle(font)
    table = newTable("gasp")
    # GRIDFIT, DOGRAY and SYMMETRIC_GRIDFIT; the last makes fontTools write version 1.
    table.gaspRange = {0xFFFF: 0x7}
    font["gasp"] = table


def unmeasured(*fields):
    """Set ``fields``, each (table, attribute, value), and save the font without measuring its glyphs again."""

    def change(font):
        font.recalcBBoxes = False
        for table, attribute, value in fields:
            setattr(font[table], attribute, value)

    return change


def zeroed(*fields):
    """Set ``fields``, each (table, attribute), to 0, and save the font without measuring its glyphs again."""
    return unmeasured(*((table, attribute, 0) for table, attribute in fields))


def ring(font):
    """B as two bars, 8 points in 2 contours, and C, advancing 1250, as a composite of A and A moved 625 across:
    15 pixels at an em of 24, which rounding to the grid leaves.

    The face is measured again: maxp allows 8 points in 2 contours, for
    simple glyphs and for composites.
    """
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    pen = TTGlyphPen(None)
    for bottom, top in ((-200, 250), (350, 800)):
        pen.moveTo((50, bottom))
        for point in ((50, top), (350, top), (350, bottom)):
            pen.lineTo(point)
        pen.closePath()
    font["glyf"]["B"] = pen.glyph()
    pen = TTGlyphPen(font.getGlyphSet())
    pen.addComponent("A", (1, 0, 0, 1, 0, 0))
    pen.addComponent("A", (1, 0, 0, 1, 625, 0))
    font.setGlyphOrder([*font.getGlyphOrder(), "C"])
    font["glyf"]["C"] = pen.glyph()
    font["hmtx"]["C"] = (1250, 50)
    for name in "BC":
        font["glyf"][name].recalcBounds(font["glyf"])
    for table in font["cmap"].tables:
        table.cmap[0x43] = "C"
    font["maxp"].recalc(font)
    font["hhea"].recalc(font)


def narrow(font):
    """.notdef and A from 2 to 22 and 23, with advances of 25, and B to 17 with one of 19: a font-wide box 21 units
    wide."""
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    glyphs = {".notdef": (22, 0, 700, 25), "A": (23, 0, 700, 25), "B": (17, -200, 800, 19)}
    for name, (right, bottom, top, advance) in glyphs.items():
        pen = TTGlyphPen(None)
        pen.moveTo((2, bottom))
        for point in ((2, top), (right, top), (right, bottom)):
            pen.lineTo(point)
        pen.closePath()
        font["glyf"][name] = pen.glyph()
        font["hmtx"][name] = (advance, 2)


# The bars of the clip faces, as GLYPHS: E starts left of its origin, C right of the others.
BARS = {
    ".notdef": (None, 500, (50, 0, 450, 700)),
    "space": (0x20, 300, None),
    "A": (0x41, 1000, (100, 0, 900, 700)),
    "B": (0x42, 400, (100, 0, 300, 700)),
    "C": (0x43, 1000, (500, 0, 900, 700)),
    "D": (0x44, 600, (100, -200, 500, 800)),
    "E": (0x45, 400, (-200, 100, 300, 500)),
}


def boxed(x_min=None, y_min=None, x_max=None, y_max=None):
    """Head's font-wide box, where given, in place of the measured one (-200, -200, 900, 800)."""
    given = zip(("xMin", "yMin", "xMax", "yMax"), (x_min, y_min, x_max, y_max), strict=True)
    return unmeasured(*(("head", name, value) for name, value in given if value is not None))


# File name -> family and head box of the faces of BARS, whose other bounds are measured.
CLIPS = {
    "clip-control.ttf": ("Pillow WMF Clip Control", ()),
    "clip-sliver.ttf": ("Pillow WMF Clip Sliver", (boxed(x_min=100, x_max=101),)),
    "clip-right.ttf": ("Pillow WMF Clip Right", (boxed(x_min=520),)),
    "clip-left.ttf": ("Pillow WMF Clip Left", (boxed(x_max=530),)),
    "clip-inside.ttf": ("Pillow WMF Clip Inside", (boxed(x_min=170, x_max=470),)),
    "clip-shifted.ttf": ("Pillow WMF Clip Shifted", (boxed(x_min=330, x_max=1130),)),
    "clip-short.ttf": ("Pillow WMF Clip Short", (boxed(y_min=130, y_max=420),)),
}

HEAD_BOX = tuple(("head", name) for name in ("xMin", "yMin", "xMax", "yMax"))
# Each face's head, hhea or maxp fields that a face saved without measuring its glyphs leaves 0.
BOUNDS = {
    "zero-box.ttf": ("Pillow WMF Zero Box", HEAD_BOX),
    "zero-box-height.ttf": ("Pillow WMF Zero Box Height", (("head", "yMin"), ("head", "yMax"))),
    "zero-box-span.ttf": ("Pillow WMF Zero Box Span", (("head", "xMin"), ("head", "xMax"))),
    "zero-advance-max.ttf": ("Pillow WMF Zero Advance Max", (("hhea", "advanceWidthMax"),)),
    "zero-extents.ttf": (
        "Pillow WMF Zero Extents",
        (("hhea", "minLeftSideBearing"), ("hhea", "minRightSideBearing"), ("hhea", "xMaxExtent")),
    ),
    "zero-points.ttf": ("Pillow WMF Zero Points", (("maxp", "maxPoints"), ("maxp", "maxContours"))),
    "zero-max-points.ttf": ("Pillow WMF Zero Max Points", (("maxp", "maxPoints"),)),
    "zero-max-contours.ttf": ("Pillow WMF Zero Max Contours", (("maxp", "maxContours"),)),
}

# Each face's maxp fields, below the ring face's measured 8 points in 2 contours.
SHORT = {
    "short-points.ttf": ("Pillow WMF Short Points", (("maxp", "maxPoints", 7),)),
    "short-contours.ttf": ("Pillow WMF Short Contours", (("maxp", "maxContours", 1),)),
    "short-composite.ttf": (
        "Pillow WMF Short Composite",
        (("maxp", "maxCompositePoints", 7), ("maxp", "maxCompositeContours", 1)),
    ),
}

# File name -> family and the changes that break it: (table, attribute, value), a table to leave out, or a function
# that changes the font.
BROKEN = {
    "no-outlines.ttf": ("Pillow WMF No Outlines", ("glyf", "loca")),
    "zero-em.ttf": ("Pillow WMF Zero Em", (("head", "unitsPerEm", 0),)),
    "no-cell.ttf": (
        "Pillow WMF No Cell",
        (("OS/2", "usWinAscent", 0), ("OS/2", "usWinDescent", 0), ("hhea", "ascent", 0), ("hhea", "descent", 0)),
    ),
    "hhea-cell.ttf": ("Pillow WMF Hhea Cell", (("OS/2", "usWinAscent", 0), ("OS/2", "usWinDescent", 0))),
    "zero-average.ttf": ("Pillow WMF Zero Average", (("OS/2", "xAvgCharWidth", 0),)),
    "below-average.ttf": ("Pillow WMF Below Average", (("OS/2", "xAvgCharWidth", -500),)),
    "zero-average-reach.ttf": ("Pillow WMF Zero Average Reach", (reach, ("OS/2", "xAvgCharWidth", 0))),
    "intact.ttf": ("Pillow WMF Intact", ()),
    "damaged-glyph.ttf": ("Pillow WMF Damaged Glyph", (damaged,)),
    **{name: (family, (zeroed(*fields),)) for name, (family, fields) in BOUNDS.items()},
    "zeroed.ttf": ("Pillow WMF Zeroed", ()),
    "zero-average-empty.ttf": ("Pillow WMF Zero Average Empty", (zeroed(*HEAD_BOX), ("OS/2", "xAvgCharWidth", 0))),
    "zero-average-odd.ttf": ("Pillow WMF Zero Average Odd", (narrow, ("OS/2", "xAvgCharWidth", 0))),
    "inverted-box.ttf": ("Pillow WMF Inverted Box", (unmeasured(("head", "xMin", 550), ("head", "xMax", 50)),)),
    "sliver-box.ttf": ("Pillow WMF Sliver Box", (unmeasured(("head", "xMax", 51)),)),
    "sliver-average.ttf": (
        "Pillow WMF Sliver Average",
        (unmeasured(("head", "xMax", 51)), ("OS/2", "xAvgCharWidth", 0)),
    ),
    "ring.ttf": ("Pillow WMF Ring", (ring,)),
    **{name: (family, (ring, unmeasured(*fields))) for name, (family, fields) in SHORT.items()},
    "strikes.ttf": ("Pillow WMF Strikes", (strikes(),)),
    "strikes-unlent.ttf": ("Pillow WMF Strikes Unlent", (strikes(lent=False),)),
    "strikes-drawn.ttf": ("Pillow WMF Strikes Drawn", (strikes(outlines=True),)),
    "notdef-only.ttf": ("Pillow WMF Notdef Only", (strikes(bitmaps=False),)),
    "fpgm-fault.ttf": ("Pillow WMF Fpgm Fault", (instructions("fpgm"),)),
    "prep-fault.ttf": ("Pillow WMF Prep Fault", (instructions("prep"),)),
    "one-row.ttf": ("Pillow WMF One Row", (one_row,)),
    "five-row.ttf": ("Pillow WMF Five Row", (bar_and_triangle,)),
}
# The faces whose head, hhea and maxp tables measure their glyphs: all that Windows loads. The others, which it
# refuses, leave those bounds 0.
MEASURED = (
    "zero-average.ttf",
    "below-average.ttf",
    "zero-average-reach.ttf",
    "intact.ttf",
    "damaged-glyph.ttf",
    *BOUNDS,
    "zero-average-empty.ttf",
    "zero-average-odd.ttf",
    "inverted-box.ttf",
    "sliver-box.ttf",
    "sliver-average.ttf",
    "ring.ttf",
    *SHORT,
    "strikes.ttf",
    "strikes-unlent.ttf",
    "strikes-drawn.ttf",
    "notdef-only.ttf",
    "fpgm-fault.ttf",
    "prep-fault.ttf",
    "one-row.ttf",
    "five-row.ttf",
)


def font_bytes(family, changes=(), *, measured=False, glyphs=GLYPHS):
    """A face whose A and B are boxes, or else ``glyphs``, with an 800 by 200 cell and an average width of 500,
    then ``changes``.

    A ``measured`` face has the bounds of its glyphs in head, hhea and maxp;
    a damaged glyph keeps the bounds it had.
    """
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(list(glyphs))
    builder.setupCharacterMap({code: name for name, (code, _, _) in glyphs.items() if code is not None})
    outlines, metrics = {}, {}
    for name, (_, advance, box) in glyphs.items():
        pen = TTGlyphPen(None)
        if box is not None:
            left, bottom, right, top = box
            pen.moveTo((left, bottom))
            for point in ((left, top), (right, top), (right, bottom)):
                pen.lineTo(point)
            pen.closePath()
        outlines[name], metrics[name] = pen.glyph(), (advance, box[0] if box else 0)
    builder.setupGlyf(outlines)
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=800, descent=-200, lineGap=0)
    builder.setupNameTable(
        {
            "familyName": family,
            "styleName": "Regular",
            "uniqueFontIdentifier": family.replace(" ", "") + "-Regular-1",
            "fullName": family,
            "psName": family.replace(" ", "") + "-Regular",
            "version": "Version 1.000",
            "licenseDescription": "Original test geometry dedicated to the public domain under CC0 1.0.",
            "licenseInfoURL": "https://creativecommons.org/publicdomain/zero/1.0/",
        }
    )
    builder.setupOS2(
        sTypoAscender=800,
        sTypoDescender=-200,
        sTypoLineGap=0,
        usWinAscent=800,
        usWinDescent=200,
        xAvgCharWidth=500,
        fsType=0,
        fsSelection=0x40,
        ulUnicodeRange1=1,
        ulCodePageRange1=1,
    )
    builder.setupPost()
    builder.font["head"].created = builder.font["head"].modified = 3786912000
    font = builder.font
    font.recalcBBoxes, font.recalcTimestamp = measured, False
    stream = BytesIO()
    font.save(stream)
    font = type(font)(BytesIO(stream.getvalue()), recalcBBoxes=measured, recalcTimestamp=False)
    if damaged in changes:
        font.recalcBBoxes = False
    for change in changes:
        if isinstance(change, str):
            del font[change]
        elif callable(change):
            change(font)
        else:
            table, attribute, value = change
            setattr(font[table], attribute, value)
    stream = BytesIO()
    font.save(stream)
    return stream.getvalue()


def broken_fonts():
    """File name -> bytes."""
    fonts = {name: font_bytes(family, changes, measured=name in MEASURED) for name, (family, changes) in BROKEN.items()}
    for name, (family, changes) in CLIPS.items():
        fonts[name] = font_bytes(family, changes, measured=True, glyphs=BARS)
    for name, (family, glyphs, changes) in strike_fonts.STRIKES.items():
        fonts[name] = font_bytes(family, changes, measured=True, glyphs=glyphs)
    return fonts


def select(d, family, height, width=0, escapement=0):
    face = family.encode("utf-16-le").ljust(64, b"\0")
    # NONANTIALIASED_QUALITY: whole pixels, which a sheet compares exactly.
    logfont = LogFont(
        height=height,
        width=width,
        escapement=escapement,
        orientation=escapement,
        weight=400,
        quality=3,
        face_name=face,
    )
    d.select(
        lambda slot: variable.ExtCreateFontIndirectW(slot, logfont, bytes(256) + struct.pack("<II", 0x08007664, 0))
    )


def sheet(d, family):
    """On baselines: AB at an em of 24 pixels, at it 20 pixels wide, in a cell 24 pixels high, and 20 pixels wide
    in GM_ADVANCED; then a box."""
    d.add(fixed.SetBkColor(0xC0C0C0), fixed.SetBkMode(2), fixed.SetTextAlign(TA_BASELINE))
    for y, height, width, mode in ((24, -24, 0, 1), (52, -24, 20, 1), (80, 24, 0, 1), (108, -24, 20, 2)):
        select(d, family, height, width)
        d.add(ext_text_w(d, 4, y, "AB", mode=mode))
    d.brush(0, 0)
    d.add(fixed.Rectangle(4, 116, 60, 126))


def strike_sheet(d, family):
    """On baselines: ABA at ems of 16, 18 and 12 pixels, which have no strike, and at 24 pixels 20 wide. Then a box.

    Windows draws the strike's bitmaps at 24 pixels per em, and scales them
    to the sizes EBSC lends it to, but not here: these draw outlines.
    """
    d.add(fixed.SetBkColor(0xC0C0C0), fixed.SetBkMode(2), fixed.SetTextAlign(TA_BASELINE))
    for y, height, width in ((22, -16, 0), (50, -18, 0), (80, -24, 20), (104, -12, 0)):
        select(d, family, height, width)
        d.add(ext_text_w(d, 4, y, "ABA"))
    d.brush(0, 0)
    d.add(fixed.Rectangle(4, 116, 60, 126))


def damaged_sheet(d, family):
    """On baselines: ABA, then AA, at an em of 24 pixels, and AA turned 45 degrees from 80, 104. Then a box."""
    d.add(fixed.SetBkColor(0xC0C0C0), fixed.SetBkMode(2), fixed.SetTextAlign(TA_BASELINE))
    select(d, family, -24)
    d.add(ext_text_w(d, 4, 24, "ABA"), ext_text_w(d, 4, 56, "AA"))
    select(d, family, -24, escapement=450)
    d.add(ext_text_w(d, 80, 104, "AA"))
    d.brush(0, 0)
    d.add(fixed.Rectangle(4, 116, 60, 126))


def turned_box_sheet(d):
    """A face whose box has no height, then the intact one: AA at an em of 24 pixels turned 45 degrees and 90, in
    GM_COMPATIBLE and then GM_ADVANCED. Windows draws nothing of the broken face at 45 degrees, so it isn't here."""
    d.add(fixed.SetBkColor(0xC0C0C0), fixed.SetBkMode(2), fixed.SetTextAlign(TA_BASELINE))
    for row, name in enumerate(("zero-box-height.ttf", "intact.ttf")):
        for column, (mode, escapement) in enumerate(((1, 450), (1, 900), (2, 450), (2, 900))):
            if row == 0 and escapement == 450:
                continue
            select(d, BROKEN[name][0], -24, escapement=escapement)
            d.add(ext_text_w(d, 32 * column + (8 if escapement == 450 else 22), 56 + 64 * row, "AA", mode=mode))


def bounds_sheet(d, family):
    """As ``sheet``, then two spaces, which have no outline, at an em of 24 pixels from 80 on the first baseline."""
    sheet(d, family)
    select(d, family, -24)
    d.add(ext_text_w(d, 80, 24, "  "))


def width_sheet(d, family):
    """On baselines: AB at an em of 24 pixels, 20 then 10 wide, then 20 wide in GM_ADVANCED. Then a box."""
    d.add(fixed.SetBkColor(0xC0C0C0), fixed.SetBkMode(2), fixed.SetTextAlign(TA_BASELINE))
    for y, width, mode in ((30, 20, 1), (62, 10, 1), (94, 20, 2)):
        select(d, family, -24, width)
        d.add(ext_text_w(d, 4, y, "AB", mode=mode))
    d.brush(0, 0)
    d.add(fixed.Rectangle(4, 116, 60, 126))


def ring_sheet(d, family):
    """On baselines: AB, AA and AC at an em of 24 pixels, then AB 20 wide in GM_ADVANCED; two spaces from 80 on the
    first. Then a box."""
    d.add(fixed.SetBkColor(0xC0C0C0), fixed.SetBkMode(2), fixed.SetTextAlign(TA_BASELINE))
    for y, string, width, mode in ((24, "AB", 0, 1), (52, "AA", 0, 1), (80, "AC", 0, 1), (108, "AB", 20, 2)):
        select(d, family, -24, width)
        d.add(ext_text_w(d, 4, y, string, mode=mode))
    select(d, family, -24)
    d.add(ext_text_w(d, 80, 24, "  "))
    d.brush(0, 0)
    d.add(fixed.Rectangle(4, 116, 60, 126))


def space_sheet(d, family):
    """As ``sheet`` with two spaces, which have no outline, in place of AB."""
    d.add(fixed.SetBkColor(0xC0C0C0), fixed.SetBkMode(2), fixed.SetTextAlign(TA_BASELINE))
    for y, height, width, mode in ((24, -24, 0, 1), (52, -24, 20, 1), (80, 24, 0, 1), (108, -24, 20, 2)):
        select(d, family, height, width)
        d.add(ext_text_w(d, 4, y, "  ", mode=mode))
    d.brush(0, 0)
    d.add(fixed.Rectangle(4, 116, 60, 126))


# Faces whose bounds GDI scales to no area, so that it makes their glyphs as bitmaps at any size; intact first.
EXTREME_FACES = (
    "intact.ttf",
    "zero-box.ttf",
    "zero-box-height.ttf",
    "zero-box-span.ttf",
    "zeroed.ttf",
    "zero-average-empty.ttf",
    "inverted-box.ttf",
    "sliver-box.ttf",
    "sliver-average.ttf",
)
HUGE_EM = 65536  # One pixel more than a FreeType size holds.


def extremes_sheet(d):
    """A row for each of ``EXTREME_FACES``, of three tiles 42 by 14, each clipped to itself: A at an em of
    ``HUGE_EM`` pixels, placed so that its box would begin 4 pixels into the tile; then A at an em of 8 pixels, 10**6
    wide, and of 1 pixel, 100000 wide, on baselines 11 and 8 pixels down. Faces of a sliver of a box draw a space,
    as Windows draws only a narrow part of their glyphs."""
    d.add(fixed.SetBkColor(0xC0C0C0), fixed.SetBkMode(2), fixed.SetTextAlign(TA_BASELINE))
    for row, name in enumerate(EXTREME_FACES):
        family, _ = BROKEN[name]
        y = row * 14
        left, _, _, top = GLYPHS["A"][2]
        tiles = (
            (HUGE_EM, 0, 4 - left * HUGE_EM // 1000, 4 + top * HUGE_EM // 1000),
            (8, 10**6, 2, 11),
            (1, 100000, 2, 8),
        )
        for column, (height, width, x, baseline) in enumerate(tiles):
            tile = column * 43
            d.add(fixed.SaveDC(), fixed.IntersectClipRect(tile, y, tile + 42, y + 14))
            select(d, family, -height, width)
            string = " " if name.startswith("sliver") else "A"
            d.add(ext_text_w(d, tile + x, y + baseline, string), fixed.RestoreDC(-1))


# Faces of either em, with their descent and a character, and ems about the most a font may have.
HUGE_FACES = (("intact.ttf", 200, 1000, "A"), ("zero-box-height.ttf", 200, 1000, "A"), (None, 443, 2048, "1"))
HUGE_EMS = (32767, 32768, 49152, 65535)
# Where A's advance of 600 units comes to 32767.8 pixels, and ems past 16 bits, the last a multiple of 32768.
HUGER_EMS = (54613, 65537, 70000, 98304)
# Ems where each face's character advances about 32769, 32800, 33000 and 34000 pixels.
ADVANCE_EMS = ((54615, 54667, 55000, 56667), (54615, 54667, 55000, 56667), (65538, 65600, 66000, 68000))


def huge_em_sheet(d, ems=(HUGE_EMS,) * 3):
    """A row for each of ``HUGE_FACES`` (None is Pillow WMF Digits), of tiles 32 by 42 at the row's ``ems``, each
    clipped to itself: a character whose opaque cell would end 4 pixels into the tile, across and down."""
    d.add(fixed.SetBkColor(0xC0C0C0), fixed.SetBkMode(2), fixed.SetTextAlign(TA_BASELINE))
    for row, ((name, descent, em, character), heights) in enumerate(zip(HUGE_FACES, ems, strict=True)):
        family = BROKEN[name][0] if name else "Pillow WMF Digits"
        y = row * 43
        for column, height in enumerate(heights):
            x = column * 32
            d.add(fixed.SaveDC(), fixed.IntersectClipRect(x, y, x + 31, y + 42))
            select(d, family, -height)
            d.add(ext_text_w(d, x + 4, y + 4 - descent * height // em, character), fixed.RestoreDC(-1))


# Advances of Pillow WMF Digits' 1, half its em, drawn 4000 pixels left of their tile, so that the cell's end
# stays far below 32768 pixels; then advances drawn 4 pixels into tiles at each column, ends 96 pixels apart.
FAR_ADVANCES = (32800, 32825, 32850, 32875, 32900, 32925, 32950, 32975, 33000, 33100, 34000, 40000)
NEAR_ADVANCES = (32780, 32800, 32850, 32900, 32950, 33000)


def advance_sheet(d):
    """Tiles 32 by 14, each clipped to itself, of a 1 in Pillow WMF Digits whose opaque cell would end 4 pixels
    down: three rows of ``FAR_ADVANCES`` begun 4000 pixels left of the tile, then a row for each of
    ``NEAR_ADVANCES`` begun 4 pixels into each tile."""
    d.add(fixed.SetBkColor(0xC0C0C0), fixed.SetBkMode(2), fixed.SetTextAlign(TA_BASELINE))
    tiles = [(advance, -4000) for advance in FAR_ADVANCES]
    tiles += [(advance, 4) for advance in NEAR_ADVANCES for _ in range(4)]
    for index, (advance, offset) in enumerate(tiles):
        x, y = index % 4 * 32, index // 4 * 14
        em = 2 * advance
        d.add(fixed.SaveDC(), fixed.IntersectClipRect(x, y, x + 31, y + 14))
        select(d, "Pillow WMF Digits", -em)
        d.add(ext_text_w(d, x + offset, y + 4 - 443 * em // 2048, "1"), fixed.RestoreDC(-1))


# Ems past what FreeType holds, and widths that keep a face whose box has no height in glyph bitmaps.
SQUEEZED_EMS = (66000, 70000, 100000)
SQUEEZED_WIDTHS = (1, 5, 20)


def squeezed_sheet(d):
    """Rows of A in Pillow WMF Zero Box Height, then in Pillow WMF Intact, at each of ``SQUEEZED_EMS``, in tiles
    42 by 21 at each of ``SQUEEZED_WIDTHS``, each clipped to itself: 4 pixels into the tile, the top of A's box
    would be."""
    d.add(fixed.SetBkColor(0xC0C0C0), fixed.SetBkMode(2), fixed.SetTextAlign(TA_BASELINE))
    _, _, _, top = GLYPHS["A"][2]
    rows = [(name, em) for name in ("zero-box-height.ttf", "intact.ttf") for em in SQUEEZED_EMS]
    for row, (name, em) in enumerate(rows):
        y = row * 21
        for column, width in enumerate(SQUEEZED_WIDTHS):
            x = column * 43
            d.add(fixed.SaveDC(), fixed.IntersectClipRect(x, y, x + 42, y + 21))
            select(d, BROKEN[name][0], -em, width)
            d.add(ext_text_w(d, x + 4, y + 4 + top * em // 1000, "A"), fixed.RestoreDC(-1))


# The clip sheets' rows: where each starts, em, requested width and graphics mode.
CLIP_ROWS = ((2, -20, 0, 1), (26, -24, 0, 1), (54, -28, 0, 1), (86, -20, 16, 1), (107, -20, 16, 2))


def clip_sheet(d, family):
    """EABCD in rows from their cells' tops: at ems of 20, 24 and 28 pixels, then at 20 pixels 16 wide, and 16 wide
    in GM_ADVANCED."""
    d.add(fixed.SetBkColor(0xC0C0C0), fixed.SetBkMode(2), fixed.SetTextAlign(0))
    for y, height, width, mode in CLIP_ROWS:
        select(d, family, height, width)
        d.add(ext_text_w(d, 8, y, "EABCD", mode=mode))


def turned_clip_sheet(d, family):
    """As ``clip_sheet``, in columns from 120 up: the text turned a quarter left. Windows draws nothing of the
    sliver face's stretched columns: unstretched, its font-wide bitmap rounds to no pixels down the device."""
    d.add(fixed.SetBkColor(0xC0C0C0), fixed.SetBkMode(2), fixed.SetTextAlign(0))
    for x, height, width, mode in CLIP_ROWS:
        select(d, family, height, width, escapement=900)
        d.add(ext_text_w(d, x, 120, "EABCD", mode=mode))


# The faces Windows loads.
SHEETS = {
    "zero-average.ttf": sheet,
    "below-average.ttf": sheet,
    "intact.ttf": sheet,
    "damaged-glyph.ttf": damaged_sheet,
    **dict.fromkeys(BOUNDS, bounds_sheet),
    "zeroed.ttf": bounds_sheet,
    "zero-average-empty.ttf": sheet,
    "zero-average-odd.ttf": width_sheet,
    "inverted-box.ttf": bounds_sheet,
    # Windows draws a narrow part of each glyph of these faces; their spaces show the cells.
    "sliver-box.ttf": space_sheet,
    "sliver-average.ttf": space_sheet,
    "ring.ttf": ring_sheet,
    **dict.fromkeys(SHORT, ring_sheet),
    "strikes.ttf": strike_sheet,
    "strikes-unlent.ttf": strike_sheet,
    "strikes-drawn.ttf": strike_sheet,
    "notdef-only.ttf": strike_sheet,
    "fpgm-fault.ttf": sheet,
    "prep-fault.ttf": sheet,
}


def cases():
    for name, draw in SHEETS.items():
        family, _ = BROKEN[name]
        d = Drawing(128)
        draw(d, family)
        yield f"emf-font-broken-{name.removesuffix('.ttf')}", d.metafile()
    d = Drawing(128)
    extremes_sheet(d)
    yield "emf-font-broken-extremes", d.metafile()
    d = Drawing(128)
    huge_em_sheet(d)
    yield "emf-font-huge-ems", d.metafile()
    d = Drawing(128)
    huge_em_sheet(d, (HUGER_EMS,) * 3)
    yield "emf-font-huger-ems", d.metafile()
    d = Drawing(128)
    huge_em_sheet(d, ADVANCE_EMS)
    yield "emf-font-huge-advances", d.metafile()
    d = Drawing(128)
    advance_sheet(d)
    yield "emf-font-advance-ends", d.metafile()
    d = Drawing(128)
    turned_box_sheet(d)
    yield "emf-font-broken-turned-box", d.metafile()
    d = Drawing(128)
    squeezed_sheet(d)
    yield "emf-font-broken-squeezed", d.metafile()
    for name, (family, _) in CLIPS.items():
        for suffix, draw in (("", clip_sheet), ("-turned", turned_clip_sheet)):
            d = Drawing(128)
            draw(d, family)
            yield f"emf-font-broken-{name.removesuffix('.ttf')}{suffix}", d.metafile()
    yield from strike_fonts.cases()
    d = Drawing(128)
    strike_fonts.draw(d, strike_fonts.bold_cleartype_sheet())
    yield "emf-font-bold-cleartype", d.metafile()
    d = Drawing(128)
    strike_fonts.draw(d, strike_fonts.bold_cleartype_five_sheet())
    yield "emf-font-bold-cleartype-five", d.metafile()
    d = Drawing(128)
    strike_fonts.draw(d, strike_fonts.bold_cleartype_turns_sheet())
    yield "emf-font-bold-cleartype-turns", d.metafile()


if __name__ == "__main__":
    FONTS.mkdir(exist_ok=True)
    for name, data in broken_fonts().items():
        (FONTS / name).write_bytes(data)
