"""A controlled Arabic marker face for how the language pack shapes Arabic.

Each glyph is a bar at its origin with its own vertical span and its own
advance, so the pixels show which contextual form was drawn and where. The
geometry is original and dedicated to the public domain under CC0 1.0.

The forms are reached through OpenType ``arab`` features: init, medi and
fina substitute them, rlig joins lam and alef, and GDEF classes fatha as a
mark. Uniscribe draws Arabic only from a face with OpenType Arabic layout: a
face whose Arabic is reached only through its nominal letters or their
Arabic Presentation Forms-B code points falls back to another face.
"""

from io import BytesIO

FAMILY = "Pillow WMF Arabic"
BAR = 40
# Glyph name: (code point or None, advance, bottom of the bar), and the bar's
# width where it is not BAR. Every bar is 150 units tall.
GLYPHS = {
    "space": (0x20, 300, None),
    "A": (0x41, 600, -250),
    "alef": (0x627, 300, -200),
    "alef.fina": (None, 320, -150),
    "beh": (0x628, 500, -100),
    "beh.fina": (None, 460, -50),
    "beh.init": (None, 420, 0),
    "beh.medi": (None, 380, 50),
    "lam": (0x644, 520, 100),
    "lam.fina": (None, 480, 150),
    "lam.init": (None, 400, 200),
    "lam.medi": (None, 360, 250),
    "heh": (0x647, 540, 300),
    "heh.fina": (None, 500, 350),
    "heh.init": (None, 440, 400),
    "heh.medi": (None, 340, 450),
    "lamalef": (None, 560, 500),
    "lamalef.fina": (None, 580, 550),
    "tatweel": (0x640, 200, 600),
    "fatha": (0x64E, 150, 650),
    "one": (0x661, 400, 700),
    "two": (0x662, 410, 750),
    "comma": (0x60C, 250, 800),
    "digit1": (0x31, 430, 850),
    "digit2": (0x32, 450, 850, 120),
    "plus": (0x2B, 470, 900),
    "percent": (0x25, 490, -300),
    "zwnj": (0x200C, 0, None),
    "zwj": (0x200D, 0, None),
}
HEIGHT = 150
FEATURES = """
languagesystem DFLT dflt;
languagesystem arab dflt;
feature init { sub beh by beh.init; sub lam by lam.init; sub heh by heh.init; } init;
feature medi { sub beh by beh.medi; sub lam by lam.medi; sub heh by heh.medi; } medi;
feature fina {
    sub alef by alef.fina; sub beh by beh.fina; sub lam by lam.fina; sub heh by heh.fina;
} fina;
feature rlig {
    sub lam.init alef.fina by lamalef;
    sub lam.medi alef.fina by lamalef.fina;
} rlig;
table GDEF {
    GlyphClassDef [A alef alef.fina beh beh.fina beh.init beh.medi lam lam.fina lam.init lam.medi
        heh heh.fina heh.init heh.medi tatweel one two comma digit1 digit2 plus percent space zwnj zwj], [lamalef lamalef.fina],
        [fatha], ;
} GDEF;
"""


def font_bytes():
    from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    family = FAMILY
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder([".notdef", *GLYPHS])
    builder.setupCharacterMap({code: name for name, (code, *_) in GLYPHS.items() if code is not None})
    glyphs, metrics = {}, {".notdef": (500, 0)}
    pen = TTGlyphPen(None)
    for x, y in ((0, 0), (0, 500), (400, 500), (400, 0)):
        (pen.lineTo if x or y else pen.moveTo)((x, y))
    pen.closePath()
    glyphs[".notdef"] = pen.glyph()
    for name, (_, advance, bottom, *rest) in GLYPHS.items():
        pen = TTGlyphPen(None)
        width = rest[0] if rest else BAR
        if bottom is not None:
            pen.moveTo((0, bottom))
            pen.lineTo((0, bottom + HEIGHT))
            pen.lineTo((width, bottom + HEIGHT))
            pen.lineTo((width, bottom))
            pen.closePath()
        glyphs[name] = pen.glyph()
        metrics[name] = (advance, 0)
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=1050, descent=-300, lineGap=0)
    style = family.replace(" ", "")
    builder.setupNameTable(
        {
            "familyName": family,
            "styleName": "Regular",
            "uniqueFontIdentifier": f"{style}-Regular-1",
            "fullName": family,
            "psName": f"{style}-Regular",
            "version": "Version 1.000",
            "licenseDescription": "Original test geometry dedicated to the public domain under CC0 1.0.",
            "licenseInfoURL": "https://creativecommons.org/publicdomain/zero/1.0/",
        }
    )
    # Basic Latin, Arabic and general punctuation; Windows-1252 and
    # Windows-1256.
    builder.setupOS2(
        sTypoAscender=1050,
        sTypoDescender=-300,
        sTypoLineGap=0,
        usWinAscent=1050,
        usWinDescent=300,
        fsType=0,
        fsSelection=0x40,
        ulUnicodeRange1=1 | 1 << 13 | 1 << 31,
        ulCodePageRange1=1 | 1 << 6,
        ulCodePageRange2=0,
    )
    builder.setupPost()
    addOpenTypeFeaturesFromString(builder.font, FEATURES)
    builder.font["head"].created = builder.font["head"].modified = 3786912000
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()
