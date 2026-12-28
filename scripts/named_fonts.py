"""Small fonts that differ in their names, weights, slants and classes, and requests that tell which one GDI chooses.

The letter A is as wide in each as its place in ``FONTS`` says, B is half an em. The geometry is original and dedicated
to the public domain under CC0 1.0.
"""

from dataclasses import dataclass
from io import BytesIO

from style_font import FONTS as STYLED
from style_font import style_font

EM = 1000
SWISS, ROMAN, NONE = (2, 11, 0), (2, 2, 0), (0, 0, 0)  # Family type, serif style and proportion in PANOSE.
JAPANESE = 1 << 17


@dataclass(frozen=True)
class Named:
    family: str
    style: str = "Regular"
    weight: int = 400
    # The name of the font by itself, if it isn't the other two together.
    own: str = ""
    panose: tuple = SWISS
    fixed: bool = False
    codepages: int = 1
    # Its family and own name in German.
    german: tuple = ()

    @property
    def own_name(self):
        return self.own or f"{self.family} {self.style}"


FONTS = [
    Named("Nm One"),
    Named("Nm One", "Bold", 700),
    Named("Nm One", "Italic"),
    # The italic alone says that it has serifs, or the bold that it has none.
    Named("Nm Half", panose=NONE),
    Named("Nm Half", "Italic", panose=ROMAN),
    Named("Nm Mixed", panose=ROMAN),
    Named("Nm Mixed", "Bold", 700),
    Named("Nm Pitch", fixed=True, panose=(2, 11, 9)),
    Named("Nm Pitch", "Bold", 700),
    # Names that others have too, as their family's or their own.
    Named("Nm Two", weight=700, own="Nm One"),
    Named("Nm Three", own="Nm One Bold"),
    Named("Nm Four", weight=300, own="Nm Shared"),
    Named("Nm Five", "Italic", weight=700, own="Nm Shared"),
    # Longer than the 31 characters of a request.
    Named("Nm Long", own="Nm Long With A Name Of Forty Characters"),
    Named("Nm Other", german=("Nm Andere", "Nm Andere Normal")),
    # What the fields of PANOSE say, against a plain font of the family.
    *(
        each
        for name, *said in (
            ("Script", (3, 0, 0)),
            ("Fancy", (4, 0, 0)),
            ("Modern", (2, 11, 9)),
            ("Kanji", (2, 11, 9), False, 1 | JAPANESE),
            ("Any", (2, 0, 0)),
            ("Unfit", (2, 1, 0)),
            ("Cove", (2, 2, 0)),
            ("Triangle", (2, 10, 0)),
            ("Normal", (2, 11, 0)),
            ("Rounded", (2, 15, 0)),
            ("Beyond", (2, 16, 0)),
            ("Symbols", (5, 2, 0)),
            ("Typed", (2, 2, 0), True),
        )
        for each in (
            Named(f"Nm {name}", "Bold", 700),
            Named(f"Nm {name}", "Regular", 400, "", *said),
        )
    ),
]
# Variable fonts, whose letters are as wide as their styles are heavy.
VARIABLE = ("weights", "width", "italic")
CLASSES = (0, 0x01, 0x02, 0x10, 0x12, 0x20, 0x31, 0x40, 0x50)


def font_bytes(number: int) -> bytes:
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    named = FONTS[number]
    pen = TTGlyphPen(None)
    for at, point in enumerate(((100, 0), (100, 700), (200, 700), (200, 0))):
        (pen.lineTo if at else pen.moveTo)(point)
    pen.closePath()
    builder = FontBuilder(EM, isTTF=True)
    builder.setupGlyphOrder([".notdef", "A", "B"])
    builder.setupCharacterMap({65: "A", 66: "B"})
    builder.setupGlyf({".notdef": TTGlyphPen(None).glyph(), "A": pen.glyph(), "B": pen.glyph()})
    builder.setupHorizontalMetrics({".notdef": (500, 0), "A": (width(number), 100), "B": (500, 100)})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    names = {
        "familyName": named.family,
        "styleName": named.style,
        "uniqueFontIdentifier": f"Nm-{number}",
        "fullName": named.own_name,
        "psName": f"Nm-{number}",
        "version": "Version 1.000",
    }
    if named.german:
        names["familyName"], names["fullName"] = (
            {"en": english, "de": german}
            for english, german in zip((named.family, named.own_name), named.german, strict=True)
        )
    builder.setupNameTable(names, mac=False)
    italic, bold = named.style == "Italic", named.style == "Bold"
    kind, serif, proportion = named.panose
    builder.setupOS2(
        sTypoAscender=800,
        usWinAscent=800,
        usWinDescent=200,
        usWeightClass=named.weight,
        fsSelection=1 if italic else 32 if bold else 64,
        ulCodePageRange1=named.codepages,
        version=4,
    )
    panose = builder.font["OS/2"].panose
    panose.bFamilyType, panose.bSerifStyle, panose.bProportion = kind, serif, proportion
    builder.setupPost(isFixedPitch=int(named.fixed))
    builder.font["head"].macStyle = 2 if italic else int(bold)
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


def width(number: int) -> int:
    """How wide the letter A is, in thousandths of the em. Simulated bold adds about 20."""
    return 100 + 50 * number


def fonts() -> list[bytes]:
    return [*map(font_bytes, range(len(FONTS))), *map(style_font, VARIABLE)]


def names() -> list[str]:
    """Every name to ask for: of families, of fonts, and what may be one of a variable font's styles."""
    found = [name for named in FONTS for name in (named.family, named.own_name[:31], *named.german)]
    for key in VARIABLE:
        family = STYLED[key].family
        found += [family, *(f"{family} {style}"[:31] for style in STYLED[key].instances)]
    return list(dict.fromkeys(found))


def requests() -> list[tuple[str, int, bool, int]]:
    """The name, weight, slant, and pitch and family of each request."""
    return [
        (name, weight, italic, classes)
        for name in names()
        for weight in (300, 400, 700)
        for italic in (False, True)
        for classes in CLASSES
    ]
