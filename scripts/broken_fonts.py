"""TrueType faces with tables that leave no outline, em, cell or average width, and EMF sheets drawn with them.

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
# File name -> family and the changes that break it: (table, attribute, value), or a table to leave out.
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
}


def font_bytes(family, changes=()):
    """A face whose A and B are boxes, with an 800 by 200 cell and an average width of 500, then ``changes``."""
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
    font.recalcBBoxes = font.recalcTimestamp = False
    stream = BytesIO()
    font.save(stream)
    font = type(font)(BytesIO(stream.getvalue()), recalcBBoxes=False, recalcTimestamp=False)
    for change in changes:
        if isinstance(change, str):
            del font[change]
        else:
            table, attribute, value = change
            setattr(font[table], attribute, value)
    stream = BytesIO()
    font.save(stream)
    return stream.getvalue()


def broken_fonts():
    """File name -> bytes."""
    return {name: font_bytes(family, changes) for name, (family, changes) in BROKEN.items()}


def select(d, family, height, width=0):
    face = family.encode("utf-16-le").ljust(64, b"\0")
    # NONANTIALIASED_QUALITY: whole pixels, which a sheet compares exactly.
    logfont = LogFont(height=height, width=width, weight=400, quality=3, face_name=face)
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


# The faces Windows loads, which draw no text.
SHEETS = ("no-average.ttf", "negative-average.ttf")


def cases(drawing):
    for name in SHEETS:
        family, _ = BROKEN[name]
        d = drawing(128)
        sheet(d, family)
        yield f"emf-font-broken-{name.removesuffix('.ttf')}", d.metafile()


if __name__ == "__main__":
    FONTS.mkdir(exist_ok=True)
    for name, data in broken_fonts().items():
        (FONTS / name).write_bytes(data)
