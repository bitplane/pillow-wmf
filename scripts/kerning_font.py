"""A small font with ligatures and kerning, for text that GDI+ shapes through DirectWrite.

Every glyph is a box of its own height and width, so that pixels show which one
was drawn and where. The geometry is original and dedicated to the public
domain under CC0 1.0. ``FEATURES`` has each kind of lookup that matters for
left-to-right text without marks. The ``cyrl`` script has kerning of its own. A
language system for Turkish, a feature that nobody asks for and a ``kern`` table
outside GPOS would all be plain to see if Windows applied them. DirectWrite
applies none of the three by default.

FontTools is a development dependency; native probes use the committed TTF.
"""

from io import BytesIO
from pathlib import Path

FAMILY = "Pillow WMF Kerning"
FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/kerning.ttf"

# Glyph name: code point or None, advance, and left, bottom, right and top of its box if it has any.
GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 620, (20, 0, 560, 200)),
    "B": (0x42, 540, (60, 0, 460, 700)),
    "T": (0x54, 600, (0, 500, 600, 700)),
    "V": (0x56, 620, (20, 450, 560, 700)),
    "f": (0x66, 320, (40, 0, 200, 720)),
    "i": (0x69, 260, (60, 0, 180, 450)),
    "l": (0x6C, 270, (60, 0, 200, 800)),
    "o": (0x6F, 520, (50, 100, 450, 450)),
    "x": (0x78, 500, (40, 200, 440, 380)),
    "x.alt": (None, 560, (40, 200, 500, 280)),
    "ae": (0xE6, 780, (40, 0, 720, 120)),
    "a.half": (None, 400, (40, 0, 340, 350)),
    "e.half": (None, 380, (40, 150, 320, 500)),
    "ffi": (None, 800, (40, 250, 720, 720)),
    "fi": (None, 540, (40, 350, 480, 720)),
    "hyphen": (0x2D, 340, (40, 250, 300, 330)),
    "nonbreakinghyphen": (0x2011, 340, (40, 210, 300, 330)),
    "endash": (0x2013, 500, (0, 250, 500, 330)),
    "emdash": (0x2014, 1000, (0, 250, 1000, 330)),
    "nonbreakingspace": (0xA0, 300, None),
    "enspace": (0x2002, 500, None),
    "emspace": (0x2003, 1000, None),
    "thinspace": (0x2009, 200, None),
    "Ghe": (0x413, 560, (40, 0, 200, 700)),
    "De": (0x414, 640, (20, 0, 600, 300)),
}
FEATURES = """
languagesystem DFLT dflt;
languagesystem latn dflt;
languagesystem latn TRK;
languagesystem cyrl dflt;
feature ccmp { script latn; sub ae by a.half e.half; } ccmp;
feature liga { script latn; sub f f i by ffi; sub f i by fi; } liga;
feature calt { script latn; sub x' x by x.alt; } calt;
feature locl { script latn; language TRK exclude_dflt; sub B by x.alt; } locl;
feature dlig { script latn; sub o o by ae; } dlig;
feature kern {
    script latn;
    lookup pairs {
        pos T o -180;
        pos T <0 0 -90 0> A <-30 40 -20 0>;
    } pairs;
    lookup classes {
        pos [A] [V] -170;
        pos [V] [A] -170;
        pos [V] [o a.half e.half] -60;
        pos [emdash] [B] -400;
        pos [B] [emdash nonbreakingspace space] -120;
        pos [nonbreakingspace enspace] [V] -200;
        pos [ffi fi] [o] 110;
    } classes;
    script cyrl;
    pos Ghe De -230;
} kern;
feature dist { script latn; pos l' <0 120 0 0> l; } dist;
"""


def font_bytes():
    from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import newTable
    from fontTools.ttLib.tables._k_e_r_n import KernTable_format_0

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
    builder.setupHorizontalHeader(ascent=850, descent=-150, lineGap=0)
    builder.setupNameTable(
        {
            "familyName": FAMILY,
            "styleName": "Regular",
            "uniqueFontIdentifier": "PillowWMFKerning-Regular-1",
            "fullName": FAMILY,
            "psName": "PillowWMFKerning-Regular",
            "version": "Version 1.000",
            "licenseDescription": "Original test geometry dedicated to the public domain under CC0 1.0.",
            "licenseInfoURL": "https://creativecommons.org/publicdomain/zero/1.0/",
        }
    )
    # Basic Latin, Latin-1, Cyrillic and general punctuation; Windows-1252 and Windows-1251.
    builder.setupOS2(
        sTypoAscender=850,
        sTypoDescender=-150,
        sTypoLineGap=0,
        usWinAscent=850,
        usWinDescent=150,
        fsType=0,
        fsSelection=0x40,
        ulUnicodeRange1=0b11 | 1 << 9 | 1 << 31,
        ulCodePageRange1=0b101,
        ulCodePageRange2=0,
    )
    builder.setupPost(underlinePosition=-80, underlineThickness=50)
    addOpenTypeFeaturesFromString(builder.font, FEATURES)
    legacy = KernTable_format_0()
    legacy.version, legacy.coverage, legacy.tupleIndex, legacy.kernTable = 0, 1, None, {("A", "B"): -300}
    builder.font["kern"] = kern = newTable("kern")
    kern.version, kern.kernTables = 0, [legacy]
    builder.font["head"].created = builder.font["head"].modified = 3786912000
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


if __name__ == "__main__":
    FONT_PATH.write_bytes(font_bytes())
    print(FONT_PATH)
