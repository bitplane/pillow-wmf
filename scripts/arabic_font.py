"""Controlled Arabic marker faces for probing how the language pack shapes Arabic.

Each glyph is a bar at its origin with its own vertical span and its own
advance, so the pixels show which contextual form was drawn and where. The
geometry is original and dedicated to the public domain under CC0 1.0.

Three variants share the glyphs and differ in how the forms are reached:

``gsub``
    OpenType ``arab`` features: init, medi and fina substitute the forms,
    rlig joins lam and alef, and GDEF marks fatha as a mark.
``forms``
    No layout tables; the forms are mapped from their Arabic Presentation
    Forms-B code points.
``bare``
    Only the nominal letters, which are the isolated forms.
"""

from io import BytesIO

VARIANTS = {"gsub": "Pillow WMF Arabic GSUB", "forms": "Pillow WMF Arabic Forms", "bare": "Pillow WMF Arabic Bare"}
BAR = 40
# Glyph name: (nominal code point or None, presentation form code point or
# None, advance, bottom of the bar). Every bar is 150 units tall.
GLYPHS = {
    "space": (0x20, None, 300, None),
    "A": (0x41, None, 600, -250),
    "alef": (0x627, 0xFE8D, 300, -200),
    "alef.fina": (None, 0xFE8E, 320, -150),
    "beh": (0x628, 0xFE8F, 500, -100),
    "beh.fina": (None, 0xFE90, 460, -50),
    "beh.init": (None, 0xFE91, 420, 0),
    "beh.medi": (None, 0xFE92, 380, 50),
    "lam": (0x644, 0xFEDD, 520, 100),
    "lam.fina": (None, 0xFEDE, 480, 150),
    "lam.init": (None, 0xFEDF, 400, 200),
    "lam.medi": (None, 0xFEE0, 360, 250),
    "heh": (0x647, 0xFEE9, 540, 300),
    "heh.fina": (None, 0xFEEA, 500, 350),
    "heh.init": (None, 0xFEEB, 440, 400),
    "heh.medi": (None, 0xFEEC, 340, 450),
    "lamalef": (None, 0xFEFB, 560, 500),
    "lamalef.fina": (None, 0xFEFC, 580, 550),
    "tatweel": (0x640, None, 200, 600),
    "fatha": (0x64E, None, 0, 650),
    "one": (0x661, None, 400, 700),
    "two": (0x662, None, 410, 750),
    "comma": (0x60C, None, 250, 800),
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
        heh heh.fina heh.init heh.medi tatweel one two comma space], [lamalef lamalef.fina], [fatha], ;
} GDEF;
"""


def font_bytes(variant):
    from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    family = VARIANTS[variant]
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder([".notdef", *GLYPHS])
    cmap = {}
    for name, (nominal, form, _, _) in GLYPHS.items():
        if nominal is not None:
            cmap[nominal] = name
        if form is not None and variant == "forms":
            cmap[form] = name
    builder.setupCharacterMap(cmap)
    glyphs, metrics = {}, {".notdef": (500, 0)}
    pen = TTGlyphPen(None)
    for x, y in ((0, 0), (0, 500), (400, 500), (400, 0)):
        (pen.lineTo if x or y else pen.moveTo)((x, y))
    pen.closePath()
    glyphs[".notdef"] = pen.glyph()
    for name, (_, _, advance, bottom) in GLYPHS.items():
        pen = TTGlyphPen(None)
        if bottom is not None:
            pen.moveTo((0, bottom))
            pen.lineTo((0, bottom + HEIGHT))
            pen.lineTo((BAR, bottom + HEIGHT))
            pen.lineTo((BAR, bottom))
            pen.closePath()
        glyphs[name] = pen.glyph()
        metrics[name] = (advance, 0)
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=900, descent=-300, lineGap=0)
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
    # Basic Latin and Arabic, with Arabic Presentation Forms-B where mapped;
    # Windows-1252 and Windows-1256.
    builder.setupOS2(
        sTypoAscender=900,
        sTypoDescender=-300,
        sTypoLineGap=0,
        usWinAscent=900,
        usWinDescent=300,
        fsType=0,
        fsSelection=0x40,
        ulUnicodeRange1=1 | 1 << 13,
        ulUnicodeRange3=(1 << 3) if variant == "forms" else 0,
        ulCodePageRange1=1 | 1 << 6,
        ulCodePageRange2=0,
    )
    builder.setupPost()
    if variant == "gsub":
        addOpenTypeFeaturesFromString(builder.font, FEATURES)
    builder.font["head"].created = builder.font["head"].modified = 3786912000
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()
