"""A controlled Arabic marker face for how the language pack shapes Arabic.

Each glyph is a bar at its origin with its own vertical span and its own
advance, so the pixels show which contextual form was drawn and where. The
geometry is original and dedicated to the public domain under CC0 1.0.

The forms are reached through OpenType ``arab`` features: init, medi and
fina substitute them, rlig joins lam and alef, and GDEF classes fatha as a
mark. Uniscribe draws Arabic only from a face with OpenType Arabic layout: a
face whose Arabic is reached only through its nominal letters or their
Arabic Presentation Forms-B code points falls back to another face.

A third face, ``LEGACY_FAMILY``, has no OpenType layout at all, as old fonts have
none: the presentation forms of its Arabic letters are in its character map, and its
Hebrew points and Arabic marks have no width and lie left of their origin. It has two
precomposed Hebrew letters with points as well.

A second face, ``MARKS_FAMILY``, adds every kind of GPOS lookup Arabic uses:
cursive joins, pair and contextual kerning, and marks on bases, ligatures and
other marks. It also has all ten Arabic-Indic digits, which Uniscribe draws
from a face only when none is missing, and a contextual substitution.

A fourth face, ``NUMBERS_FAMILY``, is for numbers among Arabic letters: beh and alef
with their forms, A, all ten European, Arabic-Indic and Extended Arabic-Indic digits,
and the separators, signs and terminators of numbers, the Arabic ones among them.
"""

from io import BytesIO

FAMILY = "Pillow WMF Arabic"
MARKS_FAMILY = "Pillow WMF Arabic Marks"
LEGACY_FAMILY = "Pillow WMF Legacy Arabic"
NUMBERS_FAMILY = "Pillow WMF Arabic Numbers"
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

MARKS_GLYPHS = GLYPHS | {
    "beh.alt": (None, 440, 100),
    "kasra": (0x650, 160, -300),
    "shadda": (0x651, 170, 700),
    **{
        name: (0x660 + digit, 420 + 10 * digit, 700, 40 + 20 * digit)
        for digit, name in enumerate(("zero", None, None, "three", "four", "five", "six", "seven", "eight", "nine"))
        if name
    },
}
MARKS_FEATURES = (
    FEATURES[: FEATURES.index("table GDEF")]
    + """
feature calt { sub beh.init' heh.fina by beh.alt; } calt;
markClass fatha <anchor 30 650> @TOP;
markClass shadda <anchor 60 700> @TOP;
markClass kasra <anchor 20 -150> @BOTTOM;
feature curs {
    lookupflag RightToLeft IgnoreMarks;
    pos cursive heh.init <anchor NULL> <anchor 40 500>;
    pos cursive heh.medi <anchor 320 350> <anchor -20 550>;
    pos cursive heh.fina <anchor 460 250> <anchor NULL>;
} curs;
feature kern {
    pos alef <-60 0 -120 0> beh;
    pos lam.init alef 80;
    pos comma' 200 beh;
} kern;
feature mark {
    pos base [beh beh.fina beh.init beh.medi heh.init heh.medi heh.fina alef] <anchor 250 800> mark @TOP
        <anchor 120 -250> mark @BOTTOM;
    pos ligature [lamalef lamalef.fina] <anchor 420 850> mark @TOP <anchor 400 -200> mark @BOTTOM
        ligComponent <anchor 130 900> mark @TOP <anchor 100 -100> mark @BOTTOM;
} mark;
feature mkmk { pos mark shadda <anchor 90 950> mark @TOP; } mkmk;
"""
    + FEATURES[FEATURES.index("table GDEF") :]
    .replace("beh.medi lam ", "beh.medi beh.alt zero three four five six seven eight nine lam ")
    .replace("[fatha]", "[fatha kasra shadda]")
)


# The digits of each kind rise by a bar's height and lie further right, kind by kind.
NUMBERS_GLYPHS = {
    "space": (0x20, 300, None),
    "A": (0x41, 600, -250),
    "alef": (0x627, 300, -200),
    "alef.fina": (None, 320, -150),
    "beh": (0x628, 500, -100),
    "beh.fina": (None, 460, -50),
    "beh.init": (None, 420, 0),
    "beh.medi": (None, 380, 50),
    **{f"digit{digit}": (0x30 + digit, 450, 150 * digit - 300) for digit in range(10)},
    **{f"arabic{digit}": (0x660 + digit, 450, 150 * digit - 300, BAR, 150) for digit in range(10)},
    **{f"persian{digit}": (0x6F0 + digit, 450, 150 * digit - 300, BAR, 300) for digit in range(10)},
    "comma": (0x2C, 250, -300, 160),
    "period": (0x2E, 250, -300, 80, 120),
    "slash": (0x2F, 300, 0, 200),
    "colon": (0x3A, 250, 300, 160),
    "nbsp": (0xA0, 300, 900, 200),
    "arabiccomma": (0x60C, 250, 750, 160),
    "decimal": (0x66B, 260, -300, 200, 40),
    "thousands": (0x66C, 260, 900, 200, 40),
    "plus": (0x2B, 470, 150, 300),
    "hyphen": (0x2D, 400, 450, 300),
    "numbersign": (0x23, 500, 0, 400),
    "dollar": (0x24, 480, 300, 400),
    "percent": (0x25, 490, 600, 400),
    "arabicpercent": (0x66A, 490, 750, 400),
    "degree": (0xB0, 350, 900, 120, 200),
    "exclam": (0x21, 250, 600, 80, 80),
}
NUMBERS_FEATURES = """
languagesystem DFLT dflt;
languagesystem arab dflt;
feature init { sub beh by beh.init; } init;
feature medi { sub beh by beh.medi; } medi;
feature fina { sub alef by alef.fina; sub beh by beh.fina; } fina;
"""


# Glyph name: (code point, advance, bottom of the bar), and the bar's width and left end where they are not
# BAR and 0. Each presentation form has a code point of its own, and a bar of its own.
LEGACY_GLYPHS = {
    "space": (0x20, 300, None),
    "alef": (0x627, 300, -200),
    "alef.isol": (0xFE8D, 300, -150),
    "alef.fina": (0xFE8E, 320, -100),
    "beh": (0x628, 500, -50),
    "beh.isol": (0xFE8F, 500, 0),
    "beh.fina": (0xFE90, 460, 50),
    "beh.init": (0xFE91, 420, 100),
    "beh.medi": (0xFE92, 380, 150),
    "lam": (0x644, 520, 200),
    "lam.isol": (0xFEDD, 520, 250),
    "lam.fina": (0xFEDE, 480, 300),
    "lam.init": (0xFEDF, 400, 350),
    "lam.medi": (0xFEE0, 360, 400),
    "heh": (0x647, 540, 450),
    "heh.isol": (0xFEE9, 540, 500),
    "heh.fina": (0xFEEA, 500, 550),
    "heh.init": (0xFEEB, 440, 600),
    "heh.medi": (0xFEEC, 340, 650),
    "lamalef": (0xFEFB, 560, 700),
    "lamalef.fina": (0xFEFC, 580, 750),
    "tatweel": (0x640, 200, 800),
    "fatha": (0x64E, 0, 850, BAR, -140),
    "kasra": (0x650, 0, -300, BAR, -100),
    "he.alef": (0x5D0, 600, -250, 80),
    "he.bet": (0x5D1, 560, -250, 120),
    "he.vav": (0x5D5, 300, -250, 160),
    "he.lamed": (0x5DC, 500, -250, 200),
    "he.finalmem": (0x5DD, 520, -250, 240),
    "he.shin": (0x5E9, 640, -250, 280),
    "he.qamats": (0x5B8, 0, -350, BAR, -300),
    "he.patah": (0x5B7, 0, -350, BAR, -200),
    "he.holam": (0x5B9, 0, 900, BAR, -250),
    "he.dagesh": (0x5BC, 0, 0, BAR, -180),
    "he.shindot": (0x5C1, 0, 900, BAR, -60),
    "he.shin.shindot": (0xFB2A, 640, 0, 320),
    "he.bet.dagesh": (0xFB31, 560, 0, 360),
}


def font_bytes():
    return _build(FAMILY, GLYPHS, FEATURES)


def legacy_font_bytes():
    # Arabic, Hebrew and both blocks of presentation forms; Windows-1252, 1255 and 1256.
    ranges = {"ulUnicodeRange1": 1 | 1 << 5 | 1 << 11 | 1 << 13 | 1 << 31, "ulUnicodeRange3": 1 << 3}
    return _build(LEGACY_FAMILY, LEGACY_GLYPHS, "", ranges=ranges, pages=1 | 1 << 5 | 1 << 6)


def marks_font_bytes():
    return _build(MARKS_FAMILY, MARKS_GLYPHS, MARKS_FEATURES, underlinePosition=-120, underlineThickness=90)


def numbers_font_bytes():
    # Basic Latin, Latin-1, Arabic and general punctuation; Windows-1252 and Windows-1256.
    return _build(
        NUMBERS_FAMILY, NUMBERS_GLYPHS, NUMBERS_FEATURES, ranges={"ulUnicodeRange1": 0b11 | 1 << 13 | 1 << 31}
    )


def _build(family, shapes, features, *, ranges=None, pages=1 | 1 << 6, **rules):
    from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder([".notdef", *shapes])
    builder.setupCharacterMap({code: name for name, (code, *_) in shapes.items() if code is not None})
    glyphs, metrics = {}, {".notdef": (500, 0)}
    pen = TTGlyphPen(None)
    for x, y in ((0, 0), (0, 500), (400, 500), (400, 0)):
        (pen.lineTo if x or y else pen.moveTo)((x, y))
    pen.closePath()
    glyphs[".notdef"] = pen.glyph()
    for name, (_, advance, bottom, *rest) in shapes.items():
        pen = TTGlyphPen(None)
        width = rest[0] if rest else BAR
        left = rest[1] if len(rest) > 1 else 0
        if bottom is not None:
            pen.moveTo((left, bottom))
            pen.lineTo((left, bottom + HEIGHT))
            pen.lineTo((left + width, bottom + HEIGHT))
            pen.lineTo((left + width, bottom))
            pen.closePath()
        glyphs[name] = pen.glyph()
        metrics[name] = (advance, left if bottom is not None else 0)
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
        **(ranges or {"ulUnicodeRange1": 1 | 1 << 13 | 1 << 31}),
        ulCodePageRange1=pages,
        ulCodePageRange2=0,
    )
    builder.setupPost(**rules)
    if features:
        addOpenTypeFeaturesFromString(builder.font, features)
    builder.font["head"].created = builder.font["head"].modified = 3786912000
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()
