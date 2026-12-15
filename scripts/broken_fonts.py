"""TrueType faces with tables that leave no outline, em, cell or average width, that FreeType does not scale
or hint, or with a damaged glyph, and EMF sheets drawn with them.

``python scripts/broken_fonts.py`` writes the faces to ``test/fonts/broken``,
where the font globs of the tests do not reach them. The reference workflow
installs them as it installs the other test fonts, goes on where Windows
loads no font from one, and says how many it loaded from each. Each face's A
and B are boxes, unlike any letter of a face that might stand in for it, so a
sheet shows which face Windows drew. Only the faces Windows loads have
sheets: text in another face stands in for those it refuses.
"""

import struct
import sys
from io import BytesIO
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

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
    "no-average.ttf": ("Pillow WMF No Average", (("OS/2", "xAvgCharWidth", 0),)),
    "negative-average.ttf": ("Pillow WMF Negative Average", (("OS/2", "xAvgCharWidth", -500),)),
    "zero-average.ttf": ("Pillow WMF Zero Average", (("OS/2", "xAvgCharWidth", 0),)),
    "below-average.ttf": ("Pillow WMF Below Average", (("OS/2", "xAvgCharWidth", -500),)),
    "zero-average-reach.ttf": ("Pillow WMF Zero Average Reach", (reach, ("OS/2", "xAvgCharWidth", 0))),
    "intact.ttf": ("Pillow WMF Intact", ()),
    "damaged-glyph.ttf": ("Pillow WMF Damaged Glyph", (damaged,)),
    "strikes.ttf": ("Pillow WMF Strikes", (strikes(),)),
    "strikes-unlent.ttf": ("Pillow WMF Strikes Unlent", (strikes(lent=False),)),
    "strikes-drawn.ttf": ("Pillow WMF Strikes Drawn", (strikes(outlines=True),)),
    "notdef-only.ttf": ("Pillow WMF Notdef Only", (strikes(bitmaps=False),)),
    "fpgm-fault.ttf": ("Pillow WMF Fpgm Fault", (instructions("fpgm"),)),
    "prep-fault.ttf": ("Pillow WMF Prep Fault", (instructions("prep"),)),
}
# The faces whose head, hhea and maxp tables measure their glyphs. The others leave those bounds 0, which Windows
# draws no text for.
MEASURED = (
    "zero-average.ttf",
    "below-average.ttf",
    "zero-average-reach.ttf",
    "intact.ttf",
    "damaged-glyph.ttf",
    "strikes.ttf",
    "strikes-unlent.ttf",
    "strikes-drawn.ttf",
    "notdef-only.ttf",
    "fpgm-fault.ttf",
    "prep-fault.ttf",
)


def font_bytes(family, changes=(), *, measured=False):
    """A face whose A and B are boxes, with an 800 by 200 cell and an average width of 500, then ``changes``.

    A ``measured`` face has the bounds of its glyphs in head, hhea and maxp;
    a damaged glyph keeps the bounds it had.
    """
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(list(GLYPHS))
    builder.setupCharacterMap({code: name for name, (code, _, _) in GLYPHS.items() if code is not None})
    glyphs, metrics = {}, {}
    for name, (_, advance, box) in GLYPHS.items():
        pen = TTGlyphPen(None)
        if box is not None:
            left, bottom, right, top = box
            pen.moveTo((left, bottom))
            for point in ((left, top), (right, top), (right, bottom)):
                pen.lineTo(point)
            pen.closePath()
        glyphs[name], metrics[name] = pen.glyph(), (advance, box[0] if box else 0)
    builder.setupGlyf(glyphs)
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
    return {name: font_bytes(family, changes, measured=name in MEASURED) for name, (family, changes) in BROKEN.items()}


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


# The faces Windows loads that draw no text, and the measured ones.
SHEETS = {
    "no-average.ttf": sheet,
    "negative-average.ttf": sheet,
    "zero-average.ttf": sheet,
    "below-average.ttf": sheet,
    "intact.ttf": sheet,
    "damaged-glyph.ttf": damaged_sheet,
    "strikes.ttf": strike_sheet,
    "strikes-unlent.ttf": strike_sheet,
    "strikes-drawn.ttf": strike_sheet,
    "notdef-only.ttf": strike_sheet,
    "fpgm-fault.ttf": sheet,
    "prep-fault.ttf": sheet,
}


def cases(drawing):
    for name, draw in SHEETS.items():
        family, _ = BROKEN[name]
        d = drawing(128)
        draw(d, family)
        yield f"emf-font-broken-{name.removesuffix('.ttf')}", d.metafile()


if __name__ == "__main__":
    FONTS.mkdir(exist_ok=True)
    for name, data in broken_fonts().items():
        (FONTS / name).write_bytes(data)
