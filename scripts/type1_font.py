"""Build PostScript Type 1 fonts, the metrics that Windows has beside one, and an OpenType font of the same letters.

The outlines are original test geometry. Both fonts have them written by hand in their own language, so that one can
tell whether the other is read right: A has a foot and one stem of each way, B takes a part of its outline from a
subroutine and a size from a division, C is a ring of curves, D ends in the shallow curves that small sizes flatten,
E has three equal bars and other stems for its lower half, and an accent goes on the A.
The third font has four masters, for a weight and a width, and may have a fifth in the middle of them.
FontTools is a development dependency.
"""

import struct
from io import BytesIO

from fontTools.misc.eexec import encrypt

FAMILY = "Pillow Type One"
MASTERS_FAMILY = "Pillow Masters"
OPERATORS = {
    "hstem": (1,),
    "vstem": (3,),
    "vmoveto": (4,),
    "rlineto": (5,),
    "hlineto": (6,),
    "vlineto": (7,),
    "rrcurveto": (8,),
    "closepath": (9,),
    "callsubr": (10,),
    "return": (11,),
    "hsbw": (13,),
    "endchar": (14,),
    "rmoveto": (21,),
    "hmoveto": (22,),
    "vhcurveto": (30,),
    "hvcurveto": (31,),
    "dotsection": (12, 0),
    "vstem3": (12, 1),
    "hstem3": (12, 2),
    "seac": (12, 6),
    "sbw": (12, 7),
    "div": (12, 12),
    "callothersubr": (12, 16),
    "pop": (12, 17),
    "setcurrentpoint": (12, 33),
}
# The first four are the same in every font.
SUBROUTINES = (
    "3 0 callothersubr pop pop setcurrentpoint return",
    "0 1 callothersubr return",
    "0 2 callothersubr return",
    "return",
    "1 3 callothersubr pop callsubr return",
    "100 hlineto 400 vlineto return",
    "0 100 hstem 100 100 vstem return",
)
GLYPHS = {
    ".notdef": "0 500 hsbw endchar",
    "space": "0 300 hsbw endchar",
    "A": "50 600 hsbw 0 200 hstem 0 200 vstem 0 hmoveto 500 hlineto 200 vlineto -300 hlineto 500 vlineto -200 hlineto "
    "closepath endchar",
    "B": "50 0 450 0 sbw 1000 10 div 100 rmoveto 5 callsubr -100 hlineto closepath 150 -400 rmoveto 5 callsubr "
    "-100 hlineto closepath endchar",
    "C": "20 640 hsbw 330 vmoveto 166 134 134 166 vhcurveto 166 134 -134 -166 hvcurveto -166 -134 -134 -166 vhcurveto "
    "-166 -134 134 166 hvcurveto closepath 200 -100 rmoveto 200 vlineto 200 hlineto -200 vlineto closepath endchar",
    "D": "50 700 hsbw 0 100 hstem 0 vmoveto 1 callsubr 300 5 rmoveto 2 callsubr -200 -5 rmoveto 2 callsubr "
    "100 5 rmoveto 2 callsubr 100 0 rmoveto 2 callsubr 100 0 rmoveto 2 callsubr 100 -5 rmoveto 2 callsubr "
    "100 0 rmoveto 2 callsubr 50 650 0 0 callsubr 300 vlineto -600 hlineto closepath endchar",
    "E": "50 550 hsbw 0 100 300 100 600 100 hstem3 0 100 vstem 700 vmoveto 450 hlineto -100 vlineto -350 hlineto "
    "-200 vlineto 300 hlineto -100 vlineto 6 4 callsubr -300 hlineto -200 vlineto 350 hlineto -100 vlineto "
    "-450 hlineto closepath endchar",
    "acute": "100 300 hsbw 750 100 hstem 750 vmoveto 100 hlineto 50 100 rlineto -80 hlineto closepath endchar",
    "Aacute": "50 600 hsbw 100 220 60 65 194 seac",
}
CHARACTERS = {32: "space", 0xA0: "space", 65: "A", 66: "B", 67: "C", 68: "D", 69: "E", 0xB4: "acute", 0xC1: "Aacute"}
TWINS = {
    ".notdef": "500 endchar",
    "space": "300 endchar",
    "A": "600 0 200 hstem 50 200 vstem 50 hmoveto 500 hlineto 200 vlineto -300 hlineto 500 vlineto -200 hlineto endchar",
    "B": "450 150 100 rmoveto 100 hlineto 400 vlineto -100 hlineto 150 -400 rmoveto 100 hlineto 400 vlineto -100 hlineto "
    "endchar",
    "C": "640 20 330 rmoveto 0 166 134 134 166 0 rrcurveto 166 0 134 -134 0 -166 rrcurveto 0 -166 -134 -134 -166 0 "
    "rrcurveto -166 0 -134 134 0 166 rrcurveto 200 -100 rmoveto 200 vlineto 200 hlineto -200 vlineto endchar",
    "D": "700 0 100 hstem 50 0 rmoveto 100 0 100 5 100 0 rrcurveto 100 0 100 -5 100 0 rrcurveto 300 vlineto "
    "-600 hlineto endchar",
    "acute": "300 750 100 hstem 100 750 rmoveto 100 hlineto 50 100 rlineto -80 hlineto endchar",
    "Aacute": "600 0 200 hstem 50 200 vstem 50 hmoveto 500 hlineto 200 vlineto -300 hlineto 500 vlineto -200 hlineto "
    "220 110 rmoveto 100 hlineto 50 100 rlineto -80 hlineto endchar",
}
# The places of the stems of E that count: above, all but the second upright one; below, the lowest and that one.
UPPER, LOWER = b"\xf0", b"\x88"
PRIVATE = {"BlueValues": [-10, 0, 700, 710], "StdHW": 100, "StdVW": 100}
ZONES = "/BlueValues [-10 0 700 710] def /StdHW [100] def /StdVW [100] def"
# Four masters: the light narrow one, then the bold one, then both of them wide.
DESIGN_MAP = "[[[200 0] [500 0.25] [800 1]] [[300 0] [700 1]]]"
# With the fifth master, which has twice the lesser of x, 1 - x, y and 1 - y: all in the middle and none at the sides.
# The others share the rest as they do without it.
PROCEDURES = """/NormalizeDesignVector {
exch dup 500 le { 200 sub 1200 div } { 500 sub 400 div 0.25 add } ifelse exch 300 sub 400 div
} bind def
/ConvertDesignVector {
1 index dup 1 exch sub 2 copy gt { exch } if pop
1 index dup 1 exch sub 2 copy gt { exch } if pop
2 copy gt { exch } if pop 2 mul 1 1 index sub
1 4 index sub 1 4 index sub mul 1 index mul 5 1 roll
3 index 1 4 index sub mul 1 index mul 5 1 roll
1 4 index sub 3 index mul 1 index mul 5 1 roll
3 index 3 index mul 1 index mul 5 1 roll
pop 3 1 roll pop pop
} bind def"""


def _numbered(value):
    if -107 <= value <= 107:
        return bytes((value + 139,))
    if 108 <= abs(value) <= 1131:
        high, low = divmod(abs(value) - 108, 256)
        return bytes((high + (247 if value > 0 else 251), low))
    return b"\xff" + value.to_bytes(4, signed=True)


def charstring(text):
    """The program of a glyph from its words."""
    return b"".join(bytes(OPERATORS[word]) if word in OPERATORS else _numbered(int(word)) for word in text.split())


def _hidden(data, key, start):
    return encrypt(start + data, key)[0]


def program(
    glyphs=GLYPHS,
    subroutines=SUBROUTINES,
    family=FAMILY,
    info="",
    top="",
    private=ZONES,
    encoding=None,
    hidden="",
    stroke=None,
):
    """The text of a font and the part that is encrypted. Charstrings may be bytes instead of words.

    With ``stroke`` its letters are lines of that width along the outlines. It does not say how wide where that is "".
    """
    if encoding is None:
        codes = "/Encoding StandardEncoding def"
    else:
        entries = "\n".join(f"dup {code} /{name} put" for code, name in encoding.items())
        codes = f"/Encoding 256 array\n0 1 255 {{1 index exch /.notdef put}} for\n{entries}\nreadonly def"
    name = family.replace(" ", "")
    painted = "/PaintType 0 def" if stroke is None else "/PaintType 2 def"
    if stroke not in (None, ""):
        painted += f"\n/StrokeWidth {stroke} def"
    clear = f"""%!PS-AdobeFont-1.0: {name} 001.000
11 dict begin
/FontInfo 9 dict dup begin
/FamilyName ({family}) readonly def
/Weight (Regular) readonly def
/ItalicAngle 0 def
/isFixedPitch false def
/UnderlinePosition -100 def
/UnderlineThickness 50 def
{info}
end readonly def
/FontName /{name} def
{codes}
{painted}
/FontType 1 def
/FontMatrix [0.001 0 0 0.001 0 0] readonly def
/FontBBox {{0 -10 700 920}} readonly def
{top}
currentdict end
currentfile eexec
"""

    def coded(text):
        code = _hidden(text if isinstance(text, bytes) else charstring(text), 4330, bytes(4))
        return str(len(code)).encode() + b" RD " + code

    secret = (
        b"dup /Private 12 dict dup begin\n"
        b"/RD {string currentfile exch readstring pop} executeonly def\n"
        b"/ND {noaccess def} executeonly def\n/NP {noaccess put} executeonly def\n"
        + private.encode()
        + f"\n/password 5839 def\n{hidden}\n/Subrs {len(subroutines)} array\n".encode()
        + b"".join(f"dup {number} ".encode() + coded(text) + b" NP\n" for number, text in enumerate(subroutines))
        + f"ND\n2 index /CharStrings {len(glyphs)} dict dup begin\n".encode()
        + b"".join(f"/{name} ".encode() + coded(text) + b" ND\n" for name, text in glyphs.items())
        + b"end\nend\nreadonly put\nnoaccess put\ndup /FontName get exch definefont pop\nmark currentfile closefile\n"
    )
    return clear.encode(), secret


def font_bytes(*arguments, text=False, **options):
    """A font as a .pfb file, or as a .pfa one."""
    clear, secret = program(*arguments, **options)
    code, zeros = _hidden(secret, 55665, b"wmf\xff"), (b"0" * 64 + b"\n") * 8 + b"cleartomark\n"
    if text:
        digits = code.hex()
        return clear + "\n".join(digits[at : at + 64] for at in range(0, len(digits), 64)).encode() + b"\n" + zeros
    parts = ((1, clear), (2, code), (1, zeros))
    return b"".join(struct.pack("<BBI", 0x80, kind, len(part)) + part for kind, part in parts) + b"\x80\3"


def metrics_bytes(family=FAMILY, weight=400, italic=False, charset=0):
    """The .pfm file of a font: how high its lines are, and the name that it is listed by."""
    device, names = b"PostScript\0", family.encode("cp1252") + b"\0"
    start = 117 + 30 + 52
    size = start + len(device) + len(names)
    header = struct.pack("<HI60s7H", 0x100, size, b"", 0x81, 10, 300, 300, 850, 50, 20)
    header += struct.pack("<3BHB2HB2H", italic, 0, 0, weight, charset, 0, 1050, 0x11, 520, 700)
    header += struct.pack("<4BH4I", 32, 255, 0, 0, 0, start, start + len(device), 0, 0)
    extension = struct.pack("<H7I", 30, 117 + 30, 0, 0, 0, 0, 0, 0)
    lines = [0] * 26
    lines[0], lines[22], lines[23] = 52, 300, 40
    return header + extension + struct.pack("<26h", *lines) + device + names


def twin_bytes(family=FAMILY):
    """The OpenType font with the same letters and hints as the other."""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.misc.psCharStrings import T2CharString

    def words(text):
        return [int(word) if word.lstrip("-").isdigit() else word for word in text.split()]

    upper = "50 700 rmoveto 450 hlineto -100 vlineto -350 hlineto -200 vlineto 300 hlineto -100 vlineto"
    lower = "-300 hlineto -200 vlineto 350 hlineto -100 vlineto -450 hlineto endchar"
    stems = "550 0 100 200 100 200 100 hstemhm 50 100 0 100 vstemhm"
    lettered = {name: words(text) for name, text in TWINS.items()}
    lettered["E"] = [*words(stems), "cntrmask", b"\xe0", "hintmask", UPPER, *words(upper), "hintmask", LOWER]
    lettered["E"] += words(lower)
    glyphs = {name: lettered[name] for name in GLYPHS}
    builder = FontBuilder(1000, isTTF=False)
    builder.setupGlyphOrder(list(glyphs))
    builder.setupCharacterMap(CHARACTERS)
    charstrings = {name: T2CharString(program=program) for name, program in glyphs.items()}
    builder.setupCFF("Twin", {}, charstrings, PRIVATE)
    bearings = {"A": 50, "B": 150, "C": 20, "D": 50, "E": 50, "acute": 100, "Aacute": 50}
    builder.setupHorizontalMetrics({name: (text[0], bearings.get(name, 0)) for name, text in glyphs.items()})
    builder.setupHorizontalHeader(ascent=850, descent=-200, lineGap=20)
    builder.setupNameTable({"familyName": family, "styleName": "Regular"}, mac=False)
    builder.setupOS2(
        version=0,
        usWeightClass=400,
        fsSelection=0x40,
        xAvgCharWidth=520,
        usWinAscent=850,
        usWinDescent=200,
        yStrikeoutPosition=300,
        yStrikeoutSize=40,
    )
    builder.setupPost(keepGlyphNames=False, underlinePosition=-75, underlineThickness=50)
    head = builder.font["head"]
    builder.font.recalcBBoxes = builder.font.recalcTimestamp = False
    head.xMin, head.yMin, head.xMax, head.yMax = 0, -10, 700, 920
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


def masters_bytes(
    family=MASTERS_FAMILY,
    places="[[0 0] [1 0] [0 1] [1 1]]",
    steps=DESIGN_MAP,
    weights="[1 0 0 0]",
    bars=(100, 300, 100, 300),
    advances=(500, 700, 900, 1100),
    procedures="",
    stroke=None,
):
    """A font of an upright bar and of a box: 100 wide in the light masters and 300 in the bold ones, each of them
    advancing by 400 more, or by 800 in the wide ones. ``procedures`` say how they are mixed, if a grid does not."""

    def mixed(values, sign=1):
        # A value of the first master, then how much more the others have.
        return " ".join(str(sign * value) for value in (values[0], *(value - values[0] for value in values[1:])))

    start, across, back = f"50 {mixed(advances)} 5 callsubr hsbw", mixed(bars), mixed(bars, -1)
    glyphs = {
        ".notdef": "0 500 hsbw endchar",
        "space": "0 300 hsbw endchar",
        "A": f"{start} 0 {across} 5 callsubr vstem 0 vmoveto "
        f"{across} 5 callsubr hlineto 700 vlineto {back} 5 callsubr hlineto closepath endchar",
        "x": f"{start} 0 vmoveto {across} 5 callsubr hlineto 500 vlineto {back} 5 callsubr hlineto closepath endchar",
    }
    count = len(bars)
    subroutines = (
        *SUBROUTINES[:5],
        f"{count} 14 callothersubr pop return",
        f"{2 * count} 15 callothersubr pop pop return",
    )
    info = f"/BlendDesignPositions {places} def\n/BlendDesignMap {steps} def\n/BlendAxisTypes [/Weight /Width] def"
    box = "".join(
        "{" + " ".join(map(str, side)) + "}"
        for side in ([0] * count, [-10] * count, [advance + 200 for advance in advances], [710] * count)
    )
    blend = f"""/Blend 3 dict dup begin
/FontBBox{{{box}}}def
/Private 14 dict def
end def"""
    hidden = f"""3 index /Blend get /Private get begin
/StdVW [[{" ".join(map(str, bars))}]] def
/ForceBold [{" ".join(str(bar >= 200).lower() for bar in bars)}] def
end
/ForceBoldThreshold 0.5 def"""
    return font_bytes(
        glyphs,
        subroutines,
        family,
        info,
        f"/WeightVector {weights} def\n{blend}\n{procedures}",
        "/BlueValues [-10 0 700 710] def /StdVW [100] def /ForceBold false def",
        hidden=hidden,
        stroke=stroke,
    )


def between_bytes(procedures=PROCEDURES, weights="[1 0 0 0 0]", **options):
    """The font with a fifth master in the middle, whose bar is 160 wide and advances by 1000."""
    return masters_bytes(
        places="[[0 0] [1 0] [0 1] [1 1] [0.5 0.5]]",
        weights=weights,
        bars=(100, 300, 100, 300, 160),
        advances=(500, 700, 900, 1100, 1000),
        procedures=procedures,
        **options,
    )
