"""Build ``test/fonts/scan.ttf``, whose letters lie on the centres of pixels in every way that a scan can meet.

The em is 1024 units, so at 16 pixels to the em a unit is a 64th of a pixel. The corners, control points and tips of
random contours lie on the centres of pixels or of the samples of gray text. Their edges run along those centres, both
ways round, and over each other. Some points coincide, and some contours are a single point. No program fits them, and
the font asks for gray smoothing at every size. The geometry is original and dedicated to the public domain under
CC0 1.0.
"""

from io import BytesIO
from pathlib import Path

FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/scan.ttf"
FAMILY = "Pillow WMF Scan"
EM, ADVANCE, ASCENT, DESCENT = 1024, 704, 640, 128
# Contours of (x, y) points, y up; a third value of 0 marks the control point of an arc.
LETTERS = {
    "A": [
        [(428, 32), (480, 352), (352, 224, 0)],
        [(352, 32)],
        [(352, 480), (544, 416), (160, 416), (288, 288), (288, 288)],
    ],
    "B": [
        [(416, 32), (544, 480, 0), (224, 152, 0), (224, 152), (224, -32)],
    ],
    "C": [
        [(160, 288), (96, 288), (544, 288), (352, 480)],
        [(24, 24, 0)],
    ],
    "D": [
        [(352, 480, 0), (352, 352, 0), (352, 352), (224, 352), (96, 356)],
        [(480, 96), (480, 480), (352, 352), (224, 480)],
        [(96, 288)],
    ],
    "E": [
        [(160, 480, 0), (416, 480, 0), (416, 480, 0), (480, 480), (544, -32)],
    ],
    "F": [
        [(264, 416), (264, 32), (416, 480), (416, 480), (416, 480)],
        [(160, 480)],
    ],
    "G": [
        [(160, 480, 0), (24, 288, 0), (544, 32)],
        [(416, 416, 0)],
        [(224, 412, 0), (224, 412), (416, 416), (416, 486), (72, 486, 0)],
    ],
    "H": [
        [(406, 224), (568, 224, 0), (32, 224, 0), (32, 224), (32, 32)],
    ],
    "I": [
        [(568, 288, 0), (7, 24, 0), (480, 24), (525, 416)],
        [(96, 32, 0), (224, 416, 0), (224, 416)],
    ],
    "J": [
        [(96, 416), (46, 224, 0), (96, 224), (32, -32), (168, -32, 0), (544, -32)],
        [(96, 288), (352, 120, 0)],
        [(248, 72)],
    ],
    "K": [
        [(288, 96), (288, 96), (288, 96), (544, 352), (480, 171), (160, 160)],
        [(120, 375)],
    ],
    "L": [
        [(288, -32), (424, 160, 0), (32, 224), (32, 224, 0)],
    ],
    "M": [
        [(404, -32), (416, 252), (416, 352, 0), (352, 416, 0), (352, 416)],
        [(255, 104), (544, 113), (544, 480, 0), (544, 352)],
        [(416, 416)],
    ],
    "N": [
        [(520, 480, 0), (520, 480, 0), (288, 480), (416, -32, 0)],
        [(352, 248), (96, 160, 0), (96, 160), (288, 160, 0)],
    ],
    "O": [
        [(96, 160), (416, 160), (505, -32), (288, 236, 0), (480, 288)],
    ],
    "P": [
        [(288, 216, 0), (224, 416), (224, 416), (160, 32, 0)],
        [(544, 416, 0)],
        [(32, 96, 0), (32, 96), (552, 480), (480, 416), (480, 416)],
    ],
    "Q": [
        [(559, 288, 0), (96, 416), (96, -32), (416, 288), (416, 32)],
        [(160, 352)],
    ],
    "R": [
        [(480, -32), (480, -32), (480, -32), (544, -32), (224, 288)],
    ],
    "S": [
        [(160, 352), (559, 160), (352, 160, 0), (352, 32, 0), (352, 32), (480, 32, 0)],
        [(424, 96, 0), (424, 288), (160, 248)],
        [(224, 416)],
    ],
    "T": [
        [(288, 416), (288, 416), (32, 160), (416, 160, 0)],
        [(72, 352), (224, 352, 0), (160, 352), (32, 352, 0)],
    ],
    "U": [
        [(224, 416), (554, 32, 0), (480, 416, 0), (480, -8, 0), (480, -8), (584, 224)],
        [(168, 488)],
        [(352, -32), (544, 224, 0), (32, -32, 0), (32, -32)],
    ],
    "V": [
        [(32, 352), (32, 352), (352, 288), (32, 152), (544, 152), (544, 416, 0)],
    ],
}


def _glyph(contours):
    from array import array
    from itertools import accumulate

    from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphCoordinates
    from fontTools.ttLib.tables.ttProgram import Program

    glyph, points = Glyph(), [point for contour in contours for point in contour]
    glyph.numberOfContours = len(contours)
    glyph.endPtsOfContours = [count - 1 for count in accumulate(map(len, contours))]
    glyph.coordinates = GlyphCoordinates([point[:2] for point in points])
    glyph.flags = array("B", [len(point) == 2 for point in points])
    glyph.program = Program()
    glyph.program.fromBytecode(b"")
    return glyph


def font_bytes():
    from fontTools.fontBuilder import FontBuilder
    from fontTools.ttLib import newTable
    from fontTools.ttLib.tables._g_l_y_f import Glyph

    glyphs = {".notdef": _glyph([[(0, 0), (0, 256), (256, 256), (256, 0)]]), "space": Glyph()}
    glyphs |= {letter: _glyph(contours) for letter, contours in LETTERS.items()}
    builder = FontBuilder(EM, isTTF=True)
    builder.setupGlyphOrder(list(glyphs))
    builder.setupCharacterMap({32: "space", **{ord(letter): letter for letter in LETTERS}})
    builder.setupGlyf(glyphs)
    bearings = {name: getattr(glyph, "xMin", 0) for name, glyph in builder.font["glyf"].glyphs.items()}
    builder.setupHorizontalMetrics({name: (ADVANCE, bearing) for name, bearing in bearings.items()})
    builder.setupHorizontalHeader(ascent=ASCENT, descent=-DESCENT)
    builder.setupOS2(
        sTypoAscender=ASCENT,
        sTypoDescender=-DESCENT,
        sTypoLineGap=0,
        usWinAscent=ASCENT,
        usWinDescent=DESCENT,
        xAvgCharWidth=ADVANCE,
        fsType=0,
        fsSelection=0x40,
        ulCodePageRange1=1,
        ulCodePageRange2=0,
    )
    builder.setupNameTable(
        {
            "familyName": FAMILY,
            "styleName": "Regular",
            "uniqueFontIdentifier": f"{FAMILY} 1.0",
            "fullName": FAMILY,
            "psName": FAMILY.replace(" ", ""),
            "version": "Version 1.0",
            "licenseDescription": "Original test geometry dedicated to the public domain under CC0 1.0.",
            "licenseInfoURL": "https://creativecommons.org/publicdomain/zero/1.0/",
        }
    )
    builder.setupPost()
    font = builder.font
    font["gasp"] = newTable("gasp")
    font["gasp"].version, font["gasp"].gaspRange = 0, {0xFFFF: 0x2}
    font["head"].created = font["head"].modified = 3786912000
    output = BytesIO()
    font.save(output)
    return output.getvalue()


if __name__ == "__main__":
    FONT_PATH.write_bytes(font_bytes())
    print(FONT_PATH)
