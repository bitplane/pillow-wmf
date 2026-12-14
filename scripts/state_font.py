"""Build ``test/fonts/state.ttf``, whose advances tell what GDI says to a font's instructions.

Every glyph is the same small box, half as wide as high. Instructions make the
advance longer: that of A by 8 pixels if the rasterizer calls the glyph
stretched, that of B by 4 if it calls it rotated, that of C by 2 if there are
as many whole pixels to the em across as down, and that of D by a pixel for each
version of the rasterizer after 30. The geometry is original and dedicated to
the public domain under CC0 1.0.
"""

from io import BytesIO
from pathlib import Path

FAMILY = "Pillow WMF State"
FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/state.ttf"
RIGHT_POINT = 5  # After the four points of the box and the left point of the metrics.

# GETINFO answers in the unit of distances, 1/64 pixel: 512 and 256 for what A and B ask.
PREPARATION = """
PUSHB[] 0 4 GETINFO[] WS[]
PUSHB[] 1 2 GETINFO[] WS[]
PUSHB[] 2 SVTCA[1] MPPEM[] SVTCA[0] MPPEM[] EQ[] PUSHW[] 8192 MUL[] WS[]
PUSHB[] 3 1 GETINFO[] PUSHB[] 30 SUB[] PUSHW[] 4096 MUL[] WS[]
"""


def assembled(text):
    from fontTools.ttLib.tables.ttProgram import Program

    program = Program()
    program.fromAssembly(text.split())
    return program


def font_bytes():
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    letters = "ABCD"
    builder = FontBuilder(2048, isTTF=True)
    builder.setupGlyphOrder([".notdef", "space", *letters])
    builder.setupCharacterMap({32: "space"} | {ord(letter): letter for letter in letters})
    glyphs = {"space": TTGlyphPen(None).glyph()}
    for name in (".notdef", *letters):
        pen = TTGlyphPen(None)
        pen.moveTo((128, 0))
        for point in ((128, 768), (512, 768), (512, 0)):
            pen.lineTo(point)
        pen.closePath()
        glyphs[name] = pen.glyph()
    for number, name in enumerate(letters):
        glyphs[name].program = assembled(f"SVTCA[1] PUSHB[] {RIGHT_POINT} {number} RS[] SHPIX[]")
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics({name: (640, 128 if name != "space" else 0) for name in glyphs})
    builder.setupHorizontalHeader(ascent=1536, descent=-512)
    builder.setupNameTable(
        {
            "familyName": FAMILY,
            "styleName": "Regular",
            "uniqueFontIdentifier": "PillowWMFState-Regular-1",
            "fullName": FAMILY,
            "psName": "PillowWMFState-Regular",
            "version": "Version 1.000",
            "licenseDescription": "Original test geometry dedicated to the public domain under CC0 1.0.",
            "licenseInfoURL": "https://creativecommons.org/publicdomain/zero/1.0/",
        }
    )
    builder.setupOS2(
        sTypoAscender=1536,
        sTypoDescender=-512,
        usWinAscent=1536,
        usWinDescent=512,
        fsType=0,
        fsSelection=0x40,
        ulCodePageRange1=1,
        ulCodePageRange2=0,
    )
    builder.setupPost()
    from fontTools.ttLib import newTable

    font = builder.font
    font["prep"] = newTable("prep")
    font["prep"].program = assembled(PREPARATION)
    for name, value in (("maxStorage", 4), ("maxStackElements", 8), ("maxSizeOfInstructions", 16), ("maxZones", 1)):
        setattr(font["maxp"], name, value)
    font["head"].flags |= 0x10  # Instructions may change advances.
    font["head"].created = font["head"].modified = 3786912000
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


if __name__ == "__main__":
    FONT_PATH.write_bytes(font_bytes())
