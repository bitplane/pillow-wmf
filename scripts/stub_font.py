"""Build ``test/fonts/stubs.ttf`` and its kin: thin letters whose strokes end between pixels.

The programs of ``stubs.ttf`` turn dropout control on without the tips of strokes (``SCANTYPE`` 1). Those of
``stubs-sized.ttf`` ask for the tips up to 10 pixels per em, leave them out up to 13, and turn dropout control off
above; its letters F and G have programs of their own, which ask for it with and without the tips. ``stubs-smart.ttf``
asks for smart dropout control, with the tips up to 10 pixels per em (``SCANTYPE`` 4 and 5). Its small letters are a
thin stem on a foot, each with a program of its own that changes one thing about that (``ASKED``). ``stubs-slivers.ttf``
leaves out the tips too, smartly for its capitals; its letters A to F can lie between two columns or rows of pixels
as a whole, and its round ones have most of their points off the curve. ``stubs-asking.ttf`` asks for nothing below 10
pixels per em across; from there it turns dropout control on, without the tips, only if it is told that text is turned.
Its other letters are made of two that ask for something of their own (``PARTS``). No program moves a point, and all
fonts ask for gray smoothing at every size. The geometry and programs are original and dedicated to the public domain
under CC0 1.0.
"""

from io import BytesIO
from pathlib import Path

FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/stubs.ttf"
SIZED_PATH = FONT_PATH.with_name("stubs-sized.ttf")
SMART_PATH = FONT_PATH.with_name("stubs-smart.ttf")
SLIVERS_PATH = FONT_PATH.with_name("stubs-slivers.ttf")
ASKING_PATH = FONT_PATH.with_name("stubs-asking.ttf")
FAMILIES = {
    FONT_PATH: "Pillow WMF Stubs",
    SIZED_PATH: "Pillow WMF Stubs Sized",
    SMART_PATH: "Pillow WMF Stubs Smart",
    SLIVERS_PATH: "Pillow WMF Stubs Slivers",
    ASKING_PATH: "Pillow WMF Stubs Asking",
}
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
SLIVERS = {
    # A stem, one with a dot, a dash, a dot, a slanted stem and a drop.
    "A": [[(57, 0), (57, 700), (121, 700), (121, 0)]],
    "B": [[(57, 0), (57, 510), (121, 510), (121, 0)], [(57, 610), (57, 700), (121, 700), (121, 610)]],
    "C": [[(40, 270), (40, 334), (470, 334), (470, 270)]],
    "D": [[(57, 270), (57, 334), (121, 334), (121, 270)]],
    "E": [[(45, 0), (80, 700), (133, 700), (98, 0)]],
    "F": [[(90, 0), (55, 350, 0), (90, 700), (125, 350, 0)]],
    # Two stems.
    "G": [[(57, 0), (57, 700), (121, 700), (121, 0)], [(400, 0), (400, 510), (464, 510), (464, 0)]],
    # Three rings, an arch and a bowl, whose pixels show how the points between their arcs are rounded.
    "O": [
        [
            (30, 252, 0),
            (33, 397, 0),
            (163, 514, 0),
            (411, 517, 0),
            (543, 407, 0),
            (545, 105, 0),
            (407, -15, 0),
            (168, -9, 0),
        ],
        [
            (190, 54, 0),
            (382, 53, 0),
            (448, 128, 0),
            (446, 381, 0),
            (384, 451, 0),
            (193, 456, 0),
            (125, 371, 0),
            (132, 134, 0),
        ],
    ],
    "P": [
        [
            (20, 262, 0),
            (22, 426, 0),
            (141, 542, 0),
            (377, 546, 0),
            (497, 424, 0),
            (502, 108, 0),
            (372, -15, 0),
            (144, -8, 0),
        ],
        [
            (170, 58, 0),
            (353, 53, 0),
            (408, 132, 0),
            (409, 403, 0),
            (347, 479, 0),
            (170, 481, 0),
            (105, 398, 0),
            (110, 136, 0),
        ],
    ],
    "Q": [
        [
            (65, 265, 0),
            (64, 430, 0),
            (192, 554, 0),
            (427, 552, 0),
            (559, 431, 0),
            (553, 112, 0),
            (424, -15, 0),
            (191, -12, 0),
        ],
        [
            (219, 59, 0),
            (399, 58, 0),
            (462, 136, 0),
            (461, 406, 0),
            (402, 480, 0),
            (220, 482, 0),
            (150, 397, 0),
            (152, 143, 0),
        ],
    ],
    "N": [
        [
            (406, 0),
            (406, 337),
            (402, 397, 0),
            (375, 465, 0),
            (321, 462),
            (231, 463, 0),
            (158, 389, 0),
            (159, 308),
            (159, 0),
            (72, 0),
            (72, 532),
            (155, 532),
            (158, 441),
            (194, 499, 0),
            (291, 544, 0),
            (349, 542),
            (425, 545, 0),
            (489, 456, 0),
            (493, 354),
            (493, 0),
        ],
    ],
    "U": [
        [
            (126, 518),
            (126, 189),
            (130, 130, 0),
            (151, 66, 0),
            (203, 68),
            (284, 68, 0),
            (348, 146, 0),
            (350, 218),
            (350, 518),
            (428, 518),
            (428, 0),
            (353, 0),
            (350, 88),
            (311, 26, 0),
            (228, -13, 0),
            (177, -10),
            (109, -9, 0),
            (44, 79, 0),
            (47, 173),
            (47, 518),
        ],
    ],
}
SLIVERS |= {letter.lower(): SLIVERS[letter] for letter in "ABCDEFG"}
PROGRAMS = {
    FONT_PATH: "PUSHW[] 511 SCANCTRL[] PUSHB[] 1 SCANTYPE[]",
    SIZED_PATH: "PUSHW[] 269 SCANCTRL[] PUSHB[] 1 SCANTYPE[] MPPEM[] PUSHB[] 11 LT[] IF[] PUSHB[] 0 SCANTYPE[] EIF[]",
    SMART_PATH: "PUSHW[] 511 SCANCTRL[] PUSHB[] 5 SCANTYPE[] MPPEM[] PUSHB[] 11 LT[] IF[] PUSHB[] 4 SCANTYPE[] EIF[]",
    SLIVERS_PATH: "PUSHW[] 511 SCANCTRL[] PUSHB[] 5 SCANTYPE[]",
    ASKING_PATH: "MPPEM[] PUSHB[] 10 GTEQ[] IF[] PUSHB[] 2 GETINFO[] IF[] PUSHW[] 511 SCANCTRL[] PUSHB[] 1 SCANTYPE[] "
    "ELSE[] PUSHB[] 0 SCANCTRL[] EIF[] EIF[]",
}
STEM = [(0, 0), (0, 90), (172, 90), (172, 520), (187, 520), (187, 90), (250, 90), (250, 0)]
# What the small letters ask: a kind of dropout control, or when to turn it on or off, at up to 12 pixels per em.
KINDS = dict(zip("abcdefgh", range(8), strict=True))
TURNS_ON = dict(zip("ijklmnop", (0x010C, 0x020C, 0x040C, 0x00FF, 0x02FF, 0x0A0C, 0x0700, 0x060C), strict=True))
TURNS_OFF = dict(
    zip("qrstuvwxyz", (0x0000, 0x080C, 0x100C, 0x200C, 0x000C, 0x190C, 0x220C, 0x210C, 0x0C0C, 0x110C), strict=True)
)
ASKED = {
    **{letter: f"PUSHB[] {kind} SCANTYPE[]" for letter, kind in KINDS.items()},
    **{letter: f"PUSHW[] {flags} 0 SCANCTRL[] SCANCTRL[]" for letter, flags in TURNS_ON.items()},
    **{letter: f"PUSHW[] {flags} SCANCTRL[]" for letter, flags in TURNS_OFF.items()},
}
# The letters of two parts, small ones that ask for the kinds of dropout control in ``KINDS``. The last two have
# programs of their own: what the font asks for anyway below 10 pixels per em, and something else.
PARTS = dict(zip("0123456789xy", ("ab", "ba", "bc", "cb", "ea", "ae", "be", "eb", "ff", "cc", "cc", "cc"), strict=True))
ALL_SIZES = {letter: f"PUSHW[] 511 SCANCTRL[] PUSHB[] {KINDS[letter]} SCANTYPE[]" for letter in "abcef"}
# Programs of letters' own.
OWN = {
    FONT_PATH: {},
    SIZED_PATH: {
        "F": "PUSHW[] 511 SCANCTRL[] PUSHB[] 0 SCANTYPE[]",
        "G": "PUSHW[] 511 SCANCTRL[] PUSHB[] 1 SCANTYPE[]",
    },
    SMART_PATH: ASKED,
    SLIVERS_PATH: {letter: "PUSHB[] 1 SCANTYPE[]" for letter in SLIVERS if letter.islower()},
    ASKING_PATH: ALL_SIZES
    | {"x": "PUSHW[] 288 SCANCTRL[] PUSHB[] 0 SCANTYPE[]", "y": "PUSHW[] 511 SCANCTRL[] PUSHB[] 1 SCANTYPE[]"},
}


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


def together(parts):
    """A glyph of two others, the second to the right of the first."""
    from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphComponent

    glyph = Glyph()
    glyph.numberOfContours, glyph.components = -1, []
    for number, name in enumerate(parts):
        part = GlyphComponent()
        part.glyphName, part.x, part.y, part.flags = name, 330 * number, 0, 0
        glyph.components.append(part)
    return glyph


def font_bytes(path=FONT_PATH):
    from fontTools.fontBuilder import FontBuilder
    from fontTools.ttLib import newTable

    family = FAMILIES[path]
    letters = {**LETTERS, **{letter: [STEM] for letter in ASKED}} if path == SMART_PATH else LETTERS
    letters = SLIVERS if path == SLIVERS_PATH else letters
    if path == ASKING_PATH:
        letters = {**LETTERS, **{letter: [STEM] for letter in (*ALL_SIZES, *PARTS)}}
    names = [".notdef", "space", *letters]
    builder = FontBuilder(EM, isTTF=True)
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap({32: "space", **{ord(name): name for name in letters}})
    glyphs = {name: outline(letters.get(name, ())) for name in names}
    glyphs[".notdef"] = outline(LETTERS["D"])
    if path == ASKING_PATH:
        glyphs |= {letter: together(parts) for letter, parts in PARTS.items()}
    builder.setupGlyf(glyphs)
    lefts = {name: min((x for contour in letters.get(name, ()) for x, *_ in contour), default=0) for name in names}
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
    if OWN[path]:
        for name, text in OWN[path].items():
            font["glyf"][name].program = program(text)
        maxp.maxSizeOfInstructions = 32
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


if __name__ == "__main__":
    for path in FAMILIES:
        path.write_bytes(font_bytes(path))
        print(path)
