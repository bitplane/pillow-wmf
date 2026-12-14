"""Build the controlled faces of the bidirectional fixtures.

``test/fonts/bidi.ttf`` follows the reading face (``reading_cases.py``): each
glyph is a bar at its origin with its own vertical span. It adds brackets'
mathematical relatives, a combining mark and separators, and an OpenType
``latn`` script without features, so that Uniscribe draws its western runs as
glyphs. ``bidi-raster.fon`` and ``bidi-vector.fon`` hold a raster and a
vector face with HEBREW_CHARSET, each with brackets and two Hebrew letters.

The geometry is original and dedicated to the public domain under CC0 1.0.
"""

import runpy
import sys
from io import BytesIO
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
FONTS = SCRIPTS.parent / "test/fonts"
FAMILY = "Pillow WMF Bidi"
RASTER_FAMILY = "Pillow WMF Bidi Raster"
VECTOR_FAMILY = "Pillow WMF Bidi Vector"
HEBREW = 177
BAR = 40
# Each glyph's character, advance and the bottom and top of its bar.
GLYPHS = {
    "space": (" ", 300, None),
    "A": ("A", 600, (0, 700)),
    "B": ("B", 450, (-200, 450)),
    "bar": ("|", 600, (100, 800)),
    "one": ("1", 600, (0, 300)),
    "two": ("2", 450, (300, 600)),
    "parenleft": ("(", 600, (450, 800)),
    "parenright": (")", 450, (-200, 150)),
    "comma": (",", 300, (-200, 0)),
    "period": (".", 250, (-50, 100)),
    "plus": ("+", 500, (200, 400)),
    # Its partner is missing.
    "less": ("<", 550, (250, 500)),
    # A control character with a glyph of its own.
    "separator": ("\x1f", 350, (-200, 800)),
    "element": ("\u2208", 650, (550, 750)),
    "contains": ("\u220b", 500, (-150, 50)),
    "summation": ("\u2211", 700, (-100, 600)),
    "gravecomb": ("\u0300", 200, (650, 800)),
    # Uniscribe takes digits from a fallback face unless a face holds all ten,
    # symbols unless it holds b, and a character before a joiner unless it
    # holds the joiner.
    "zero": ("0", 600, (-200, 100)),
    "three": ("3", 600, (-150, 150)),
    "four": ("4", 600, (-100, 200)),
    "five": ("5", 600, (50, 350)),
    "six": ("6", 600, (100, 400)),
    "seven": ("7", 600, (150, 450)),
    "eight": ("8", 600, (350, 650)),
    "nine": ("9", 600, (400, 700)),
    "b": ("b", 550, (0, 750)),
    # Drawn blank, whatever the glyph.
    "zwnj": ("\u200c", 250, (-200, 800)),
    "zwj": ("\u200d", 250, (-200, 800)),
    # Drawn like any character.
    "wordjoiner": ("\u2060", 250, (150, 500)),
    "alef": ("\u05d0", 600, (200, 550)),
    "bet": ("\u05d1", 450, (-100, 250)),
}


def font_bytes():
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import newTable
    from fontTools.ttLib.tables import otTables

    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder([".notdef", *GLYPHS])
    builder.setupCharacterMap({ord(character): name for name, (character, _, _) in GLYPHS.items()})
    pen = TTGlyphPen(None)
    for x, y in ((0, 0), (0, 500), (400, 500), (400, 0)):
        (pen.lineTo if x or y else pen.moveTo)((x, y))
    pen.closePath()
    glyphs, metrics = {".notdef": pen.glyph()}, {".notdef": (500, 0)}
    for name, (_, advance, span) in GLYPHS.items():
        pen = TTGlyphPen(None)
        if span:
            bottom, top = span
            pen.moveTo((0, bottom))
            for point in ((0, top), (BAR, top), (BAR, bottom)):
                pen.lineTo(point)
            pen.closePath()
        glyphs[name] = pen.glyph()
        metrics[name] = (advance, 0)
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=800, descent=-200, lineGap=100)
    builder.setupNameTable(
        {
            "familyName": FAMILY,
            "styleName": "Regular",
            "uniqueFontIdentifier": "PillowWMFBidi-Regular-1",
            "fullName": FAMILY,
            "psName": "PillowWMFBidi-Regular",
            "version": "Version 1.000",
            "licenseDescription": "Original test geometry dedicated to the public domain under CC0 1.0.",
            "licenseInfoURL": "https://creativecommons.org/publicdomain/zero/1.0/",
        }
    )
    # Windows-1252 and Windows-1255 (Hebrew).
    builder.setupOS2(
        sTypoAscender=800,
        sTypoDescender=-200,
        sTypoLineGap=100,
        usWinAscent=900,
        usWinDescent=300,
        fsType=0,
        fsSelection=0x40,
        ulCodePageRange1=1 | 1 << 5,
        ulCodePageRange2=0,
    )
    builder.setupPost()
    table = otTables.GSUB()
    table.Version = 0x00010000
    table.ScriptList, table.FeatureList, table.LookupList = (
        otTables.ScriptList(),
        otTables.FeatureList(),
        otTables.LookupList(),
    )
    record = otTables.ScriptRecord()
    record.ScriptTag, record.Script = "latn", otTables.Script()
    record.Script.DefaultLangSys = otTables.DefaultLangSys()
    record.Script.DefaultLangSys.ReqFeatureIndex, record.Script.DefaultLangSys.FeatureIndex = 0xFFFF, []
    record.Script.LangSysRecord = []
    table.ScriptList.ScriptRecord, table.FeatureList.FeatureRecord, table.LookupList.Lookup = [record], [], []
    builder.font["GSUB"] = newTable("GSUB")
    builder.font["GSUB"].table = table
    builder.font["head"].created = builder.font["head"].modified = 3786912000
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


def _script(name):
    """A font script's functions over globals of their own, its sibling modules importable."""
    sys.path.insert(0, str(SCRIPTS))
    try:
        return runpy.run_path(str(SCRIPTS / name))
    finally:
        sys.path.remove(str(SCRIPTS))


def raster_bytes():
    """One 14 pixel strike: each glyph is a column in its own rows of a cell of its own width."""
    raster = _script("raster_font.py")
    height, ascent = 14, 11
    spans = {
        "A": (9, 2, 11),
        "B": (7, 6, 14),
        "|": (5, 0, 14),
        "1": (8, 8, 11),
        "(": (6, 0, 4),
        ")": (4, 10, 14),
        "\xe0": (8, 3, 7),
        "\xe1": (6, 6, 9),
        " ": (4, 0, 0),
    }
    box = raster["glyph_rows"](
        7, height, {(x, y) for x in range(5) for y in range(3, 11) if x in (0, 4) or y in (3, 10)}
    )
    glyphs = dict.fromkeys(range(0x20, 0x100), box)
    for character, (width, top, bottom) in spans.items():
        glyphs[ord(character)] = raster["glyph_rows"](width, height, {(0, y) for y in range(top, bottom)})
    font = raster["fnt_bytes"](glyphs, face=RASTER_FAMILY, ascent=ascent, internal_leading=2, charset=HEBREW, last=0xFF)
    return raster["fon_bytes"]([font], module="BidiRaster")


def vector_bytes():
    """The vector face's glyphs with brackets and Hebrew letters, data padded as Windows' parser needs."""
    vector = _script("vector_font.py")
    make = vector["vector_fnt_bytes"]
    make.__globals__["GLYPHS"].update(
        {
            0x28: (12, (((8, 4), (4, 12), (4, 16)),)),
            0x29: (14, (((4, 24), (8, 30), (8, 36)),)),
            0xE0: (22, (((3, 12), (18, 24)), ((16, 12), (16, 18)))),
            0xE1: (18, (((3, 14), (14, 14), (14, 28)),)),
        }
    )
    font = make(face=VECTOR_FAMILY, charset=HEBREW, padding=bytes((0x80, 0, 0)) * 3, empty=b"")
    return vector["fon_bytes"]([font], module="BidiVector", description=vector["DESCRIPTION"] % VECTOR_FAMILY.encode())


FILES = {"bidi.ttf": font_bytes, "bidi-raster.fon": raster_bytes, "bidi-vector.fon": vector_bytes}


if __name__ == "__main__":
    for name, build in FILES.items():
        (FONTS / name).write_bytes(build())
