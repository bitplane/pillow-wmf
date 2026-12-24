"""Build ``test/fonts/moves*.ttf``, whose instructions move what they fit, and show what the rasterizer tells them.

At 16 pixels to the em a unit is a 64th of a pixel. ``M`` has four boxes: one
that stays, one that moves up by two pixels, one that moves right by a pixel,
and one whose top goes to the grid. ``S`` has seven bars, and each is higher by
what a question of the control value program was answered, in pixels: whether
the glyph is rotated (1) and stretched (2), smoothed in gray (1) and in
ClearType (2), of compatible widths (1) and in vertical stripes (2), placed
between pixels (1) and smoothed both ways (2), and in gray ClearType (1); then
an eighth of the pixels per em across, and of those down.

In ClearType GDI moves points across, but FreeType only if the font asks for
it, which ``moves-native.ttf`` does. The other fonts leave their box there.
``moves-east.ttf`` asks for no smoothing down the rows, and has a face for
vertical text, where both letters also stand for ideographs, which lie on their
side. The geometry and programs are original and dedicated to the public domain
under CC0 1.0.
"""

from io import BytesIO
from pathlib import Path

FONT_DIRECTORY = Path(__file__).resolve().parents[1] / "test/fonts"
FACES = {
    "moves.ttf": "Pillow WMF Moves",
    "moves-native.ttf": "Pillow WMF Moves Native",
    "moves-east.ttf": "Pillow WMF Moves East",
}
IDEOGRAPHS = {0x4E00: "M", 0x4E01: "S"}
PIXEL = 64
EM = 16 * PIXEL
BARS = 7
# Moves a point up by a distance; both are on the stack.
FONT_PROGRAM = "PUSHB[] 0 FDEF[] SWAP[] DUP[] GC[0] PUSHB[] 3 MINDEX[] ADD[] SCFS[] ENDF[]"
# Each answer is a bit, or two, that divisions take down to one and two pixels.
PRE_PROGRAM = """
PUSHW[] 511 SCANCTRL[] PUSHB[] 1 SCANTYPE[]
PUSHB[] 0 6 GETINFO[] PUSHW[] 256 DIV[] WS[]
PUSHB[] 1 96 GETINFO[] PUSHW[] 4096 DIV[] WS[]
PUSHB[] 2 PUSHW[] 384 GETINFO[] PUSHW[] 16384 DIV[] WS[]
PUSHB[] 3 PUSHW[] 3072 GETINFO[] PUSHW[] 4096 DIV[] PUSHW[] 2048 DIV[] WS[]
PUSHB[] 4 PUSHW[] 4096 GETINFO[] PUSHW[] 4096 DIV[] PUSHW[] 8192 DIV[] WS[]
PUSHB[] 5 SVTCA[1] MPPEM[] PUSHW[] 512 MUL[] WS[]
PUSHB[] 6 SVTCA[0] MPPEM[] PUSHW[] 512 MUL[] WS[]
"""


def program(text):
    from fontTools.ttLib.tables.ttProgram import Program

    result = Program()
    result.fromAssembly(text.split())
    return result


def letters(native=False):
    """Each letter's advance, its boxes as (left, bottom, right, top) in pixels, and its program."""
    boxes = (0.25, 0, 2.25, 3), (3.25, 0, 5.25, 2), (6.25, 0, 8.25, 2), (10.25, 0, 12.25, 2.6)
    # The points of a box: left below, left above, right above, right below.
    up = " ".join(f"PUSHB[] {point} {2 * PIXEL} 0 CALL[]" for point in range(4, 8))
    right = " ".join(f"PUSHB[] {point} {PIXEL} SHPIX[]" for point in range(8, 12))
    if not native:
        right = f"PUSHB[] 1 RS[] PUSHB[] {2 * PIXEL} LT[] IF[] {right} EIF[]"
    text = f"SVTCA[0] {up} SVTCA[1] {right} SVTCA[0] PUSHB[] 13 MDAP[1] PUSHB[] 14 MDAP[1]"
    bars = [(2 * i, 0, 2 * i + 1, 1) for i in range(BARS)]
    raised = "SVTCA[0] " + " ".join(
        f"PUSHB[] {4 * i + top} {i} RS[] PUSHB[] 0 CALL[]" for i in range(BARS) for top in (1, 2)
    )
    return {"M": (13, boxes, text), "S": (14, bars, raised)}


def font_bytes(name):
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import newTable

    family, east = FACES[name], "east" in name
    shapes = {".notdef": (8, [(1, 0, 7, 7)], ""), "space": (4, [], "")} | letters("native" in name)
    builder = FontBuilder(EM, isTTF=True)
    builder.setupGlyphOrder(list(shapes))
    characters = {32: "space"} | {ord(letter): letter for letter in shapes if len(letter) == 1}
    builder.setupCharacterMap(characters | (IDEOGRAPHS if east else {}))
    glyphs, metrics = {}, {}
    for letter, (advance, boxes, text) in shapes.items():
        pen = TTGlyphPen(None)
        for left, bottom, right, top in (tuple(round(PIXEL * edge) for edge in box) for box in boxes):
            pen.moveTo((left, bottom))
            for point in ((left, top), (right, top), (right, bottom)):
                pen.lineTo(point)
            pen.closePath()
        glyphs[letter] = pen.glyph()
        if text:
            glyphs[letter].program = program(text)
        metrics[letter] = PIXEL * advance, round(PIXEL * min((left for left, *_ in boxes), default=0))
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=12 * PIXEL, descent=-4 * PIXEL, lineGap=0)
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
        sTypoAscender=12 * PIXEL,
        sTypoDescender=-4 * PIXEL,
        sTypoLineGap=0,
        usWinAscent=12 * PIXEL,
        usWinDescent=4 * PIXEL,
        fsType=0,
        fsSelection=0x40,
        ulCodePageRange1=1 | east << 17,
        ulCodePageRange2=0,
    )
    builder.setupPost()
    font = builder.font
    # Fixed timestamps keep the font byte-for-byte reproducible.
    font["head"].created = font["head"].modified = 3786912000
    for tag, text in (("fpgm", FONT_PROGRAM), ("prep", PRE_PROGRAM + "PUSHB[] 4 3 INSTCTRL[]" * ("native" in name))):
        font[tag] = newTable(tag)
        font[tag].program = program(text)
    font["gasp"] = newTable("gasp")
    font["gasp"].version, font["gasp"].gaspRange = 1, {0xFFFF: 0x07 if east else 0x0F}
    maxp = font["maxp"]
    maxp.maxFunctionDefs, maxp.maxStackElements, maxp.maxSizeOfInstructions = 1, 16, 256
    maxp.maxStorage, maxp.maxZones = BARS, 2
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


if __name__ == "__main__":
    for name in FACES:
        (FONT_DIRECTORY / name).write_bytes(font_bytes(name))
    print(*FACES)
