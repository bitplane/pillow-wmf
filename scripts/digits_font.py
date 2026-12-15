"""Build ``test/fonts/digits.ttf`` and ``digits-hinted.ttf``: a 2048-unit em whose 1 and 8 advance half an em.

Each digit is a bar 160 units wide and 220 high, from 362 units after its
origin. The hinted copy adds what a hinted text face has: a font program, a
control value table and a pre-program that set up the grid, instructions that
round each glyph's advance, ``hdmx``, ``LTSH`` and ``gasp`` tables, and the
``head`` flags of a whole-pixel em whose advances instructions may change.
Two unhinted copies have a kern table of one pair, which GDI then reports. The
geometry and programs are original and dedicated to the public domain under CC0 1.0.
"""

from array import array
from io import BytesIO
from pathlib import Path

FAMILY = "Pillow WMF Digits"
HINTED_FAMILY = "Pillow WMF Digits Hinted"
FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/digits.ttf"
HINTED_PATH = FONT_PATH.with_name("digits-hinted.ttf")
# Unhinted copies with a kern table: its one pair, of two 1s, or of the 1 and the 8.
KERNED = {
    "digits-kerned.ttf": ("Pillow WMF Digits Kerned", ("one", "one")),
    "digits-kerned-18.ttf": ("Pillow WMF Digits Kerned 18", ("one", "eight")),
}
KERNING = -100
EM, ADVANCE, ASCENT, DESCENT = 2048, 1024, 1825, 443
BAR = (362, 0, 522, 220)
# Sets up the grid: a function that rounds a point, scan control with dropouts, a cut-in.
FONT_PROGRAM = "PUSHB[] 0 FDEF[] SVTCA[1] MDAP[1] ENDF[]"
PRE_PROGRAM = "PUSHW[] 511 SCANCTRL[] PUSHB[] 1 SCANTYPE[] PUSHB[] 68 SCVTCI[] SVTCA[0] PUSHB[] 0 RCVT[] ROUND[01] PUSHB[] 0 SWAP[] WCVTP[]"


def program(text):
    from fontTools.ttLib.tables.ttProgram import Program

    result = Program()
    result.fromAssembly(text.split())
    return result


def font_bytes(hinted=False, kerned=None):
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import newTable

    family = HINTED_FAMILY if hinted else KERNED[kerned][0] if kerned else FAMILY
    names = [".notdef", "space", "one", "eight"]
    builder = FontBuilder(EM, isTTF=True)
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap({32: "space", ord("1"): "one", ord("8"): "eight"})
    glyphs = {"space": TTGlyphPen(None).glyph()}
    for name in (".notdef", "one", "eight"):
        left, bottom, right, top = BAR
        pen = TTGlyphPen(None)
        pen.moveTo((left, bottom))
        for point in ((left, top), (right, top), (right, bottom)):
            pen.lineTo(point)
        pen.closePath()
        glyphs[name] = pen.glyph()
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics({name: (ADVANCE, BAR[0] if name != "space" else 0) for name in names})
    builder.setupHorizontalHeader(ascent=ASCENT, descent=-DESCENT, lineGap=87)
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
        sTypoAscender=1420,
        sTypoDescender=-442,
        sTypoLineGap=307,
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
    if hinted:
        font["head"].flags = 0x1B
        font["fpgm"] = newTable("fpgm")
        font["fpgm"].program = program(FONT_PROGRAM)
        font["prep"] = newTable("prep")
        font["prep"].program = program(PRE_PROGRAM)
        font["cvt "] = newTable("cvt ")
        font["cvt "].values = array("h", [220, 300])
        for name in (".notdef", "one", "eight"):
            # The advance's phantom point follows the bar's four points: the font program rounds it.
            font["glyf"][name].program = program("PUSHB[] 5 0 CALL[]")
        maxp = font["maxp"]
        maxp.maxFunctionDefs, maxp.maxStackElements, maxp.maxSizeOfInstructions = 1, 8, 32
        maxp.maxStorage, maxp.maxZones, maxp.maxTwilightPoints = 0, 2, 0
        hdmx = newTable("hdmx")
        hdmx.version = 0
        hdmx.hdmx = {
            size: {name: (2 * font["hmtx"][name][0] * size + EM) // (2 * EM) for name in names}
            for size in range(9, 121)
        }
        font["hdmx"] = hdmx
        ltsh = newTable("LTSH")
        ltsh.version = 0
        ltsh.yPels = dict.fromkeys(names, 1)
        font["LTSH"] = ltsh
        gasp = newTable("gasp")
        gasp.version = 1
        gasp.gaspRange = {8: 0x0A, 16: 0x05, 0xFFFF: 0x0F}
        font["gasp"] = gasp
    if kerned:
        from fontTools.ttLib.tables._k_e_r_n import KernTable_format_0

        table = KernTable_format_0()
        table.version, table.coverage, table.format = 0, 1, 0
        table.kernTable = {KERNED[kerned][1]: KERNING}
        font["kern"] = newTable("kern")
        font["kern"].version = 0
        font["kern"].kernTables = [table]
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


if __name__ == "__main__":
    FONT_PATH.write_bytes(font_bytes())
    HINTED_PATH.write_bytes(font_bytes(hinted=True))
    for name in KERNED:
        FONT_PATH.with_name(name).write_bytes(font_bytes(kerned=name))
    print(FONT_PATH, HINTED_PATH, *KERNED)
