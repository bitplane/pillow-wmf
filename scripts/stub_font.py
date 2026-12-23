"""Build ``test/fonts/stubs.ttf`` and ``stubs-sized.ttf``: thin letters whose strokes end between pixels.

The programs of ``stubs.ttf`` turn dropout control on without the tips of strokes (``SCANTYPE`` 1). Those of
``stubs-sized.ttf`` ask for the tips up to 10 pixels per em, leave them out up to 13, and turn dropout control off
above; its letters F and G have programs of their own, which ask for it with and without the tips. No program moves
a point, and both fonts ask for gray smoothing at every size. The geometry and programs are original and dedicated to
the public domain under CC0 1.0.
"""

from io import BytesIO
from pathlib import Path

FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/stubs.ttf"
SIZED_PATH = FONT_PATH.with_name("stubs-sized.ttf")
FAMILIES = {FONT_PATH: "Pillow WMF Stubs", SIZED_PATH: "Pillow WMF Stubs Sized"}
GRIDFIT, DOGRAY = 1, 2
# Widths asked of GDI are in fractions of the average width: those of 800 give ems of whole 64ths of a pixel.
EM, ADVANCE, AVERAGE, ASCENT, DESCENT = 1000, 700, 800, 800, 200
# Contours of (x, y) corners, y up; a third value of 0 marks the control point of an arc.
LETTERS = {
    # A stem with a curved flag, as a 1 has.
    "A": [
        [
            (380, 0),
            (290, 0),
            (290, 560),
            (258, 531, 0),
            (201, 501),
            (145, 472, 0),
            (100, 458),
            (100, 543),
            (180, 581, 0),
            (241, 634),
            (302, 687, 0),
            (327, 737),
            (380, 737),
        ]
    ],
    # A hook that starts with a serif, on a foot that ends in one.
    "B": [
        [
            (520, 160),
            (470, 0),
            (60, 0),
            (60, 26),
            (240, 190, 0),
            (315, 290),
            (390, 395, 0),
            (390, 480),
            (390, 545, 0),
            (345, 590),
            (305, 630, 0),
            (245, 630),
            (190, 630, 0),
            (150, 605),
            (105, 575, 0),
            (85, 525),
            (60, 525),
            (75, 630, 0),
            (135, 685),
            (195, 735, 0),
            (280, 735),
            (370, 735, 0),
            (430, 675),
            (490, 615, 0),
            (490, 530),
            (490, 475, 0),
            (465, 420),
            (425, 310, 0),
            (340, 245),
            (210, 125, 0),
            (190, 105),
            (400, 105),
            (440, 115, 0),
            (495, 160),
        ]
    ],
    # Two strokes that meet in a point, and one across them.
    "C": [
        [(40, 700), (80, 700), (300, 60), (520, 700), (560, 700), (330, 0), (270, 0)],
        [(20, 390), (20, 410), (580, 440), (580, 420)],
    ],
    # A frame thinner than a pixel.
    "D": [[(80, 20), (80, 730), (540, 730), (540, 20)], [(110, 50), (510, 50), (510, 700), (110, 700)]],
    # Wedges that point up, right and left.
    "E": [[(40, 0), (120, 740), (200, 0)], [(250, 60), (250, 260), (640, 150)], [(620, 420), (620, 620), (230, 540)]],
    # Bars, two of them across each other, and a slanted one.
    "F": [
        [(120, 0), (120, 700), (150, 700), (150, 0)],
        [(20, 330), (20, 360), (400, 360), (400, 330)],
        [(420, 40), (560, 690), (585, 690), (445, 40)],
    ],
    # An arch thinner than a pixel, and a drop above it.
    "G": [
        [
            (60, 0),
            (60, 250),
            (60, 470, 0),
            (290, 470),
            (520, 470, 0),
            (520, 250),
            (520, 0),
            (490, 0),
            (490, 250),
            (490, 440, 0),
            (290, 440),
            (90, 440, 0),
            (90, 250),
            (90, 0),
        ],
        [(290, 560), (240, 640, 0), (290, 760), (340, 640, 0)],
    ],
    # Steps whose corners stick out by less than a pixel, and strokes without any width.
    "H": [
        [
            (60, 0),
            (60, 120),
            (150, 120),
            (150, 310),
            (240, 310),
            (240, 520),
            (330, 520),
            (330, 730),
            (360, 730),
            (360, 490),
            (270, 490),
            (270, 280),
            (180, 280),
            (180, 90),
            (90, 90),
            (90, 0),
        ],
        [(480, 0), (480, 700)],
        [(400, 200), (620, 200)],
    ],
}
PROGRAMS = {
    FONT_PATH: "PUSHW[] 511 SCANCTRL[] PUSHB[] 1 SCANTYPE[]",
    SIZED_PATH: "PUSHW[] 269 SCANCTRL[] PUSHB[] 1 SCANTYPE[] MPPEM[] PUSHB[] 11 LT[] IF[] PUSHB[] 0 SCANTYPE[] EIF[]",
}
# Programs of letters' own.
OWN = {"F": "PUSHW[] 511 SCANCTRL[] PUSHB[] 0 SCANTYPE[]", "G": "PUSHW[] 511 SCANCTRL[] PUSHB[] 1 SCANTYPE[]"}


def program(text):
    from fontTools.ttLib.tables.ttProgram import Program

    result = Program()
    result.fromAssembly(text.split())
    return result


def outline(contours):
    from array import array

    from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphCoordinates

    glyph, points = Glyph(), [point for contour in contours for point in contour]
    glyph.numberOfContours = len(contours)
    if contours:
        glyph.coordinates = GlyphCoordinates([point[:2] for point in points])
        glyph.flags = array("B", [len(point) == 2 for point in points])
        ends = [sum(map(len, contours[: index + 1])) - 1 for index in range(len(contours))]
        glyph.endPtsOfContours = ends
        glyph.program = program("")
    return glyph


def font_bytes(path=FONT_PATH):
    from fontTools.fontBuilder import FontBuilder
    from fontTools.ttLib import newTable

    family = FAMILIES[path]
    names = [".notdef", "space", *LETTERS]
    builder = FontBuilder(EM, isTTF=True)
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap({32: "space", **{ord(name): name for name in LETTERS}})
    glyphs = {name: outline(LETTERS.get(name, ())) for name in names}
    glyphs[".notdef"] = outline(LETTERS["D"])
    builder.setupGlyf(glyphs)
    lefts = {name: min((x for contour in LETTERS.get(name, ()) for x, *_ in contour), default=0) for name in names}
    builder.setupHorizontalMetrics({name: (ADVANCE, lefts[name]) for name in names})
    builder.setupHorizontalHeader(ascent=ASCENT, descent=-DESCENT)
    compact = family.replace(" ", "")
    builder.setupNameTable(
        {
            "familyName": family,
            "styleName": "Regular",
            "uniqueFontIdentifier": f"{compact}-Regular-1",
            "fullName": family,
            "psName": f"{compact}-Regular",
            "version": "Version 1.000",
            "licenseDescription": "Original test geometry dedicated to the public domain under CC0 1.0.",
            "licenseInfoURL": "https://creativecommons.org/publicdomain/zero/1.0/",
        }
    )
    builder.setupOS2(
        xAvgCharWidth=AVERAGE,
        sTypoAscender=ASCENT,
        sTypoDescender=-DESCENT,
        usWinAscent=ASCENT,
        usWinDescent=DESCENT,
        fsType=0,
        fsSelection=0x40,
        ulCodePageRange1=1,
        ulCodePageRange2=0,
    )
    builder.setupPost()
    font = builder.font
    font["head"].created = font["head"].modified = 3786912000
    font["prep"] = newTable("prep")
    font["prep"].program = program(PROGRAMS[path])
    gasp = font["gasp"] = newTable("gasp")
    gasp.version, gasp.gaspRange = 1, {0xFFFF: GRIDFIT | DOGRAY}
    maxp = font["maxp"]
    maxp.maxStackElements, maxp.maxZones = 8, 2
    if path == SIZED_PATH:
        for name, text in OWN.items():
            font["glyf"][name].program = program(text)
        maxp.maxSizeOfInstructions = 32
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


if __name__ == "__main__":
    for path in FAMILIES:
        path.write_bytes(font_bytes(path))
        print(path)
