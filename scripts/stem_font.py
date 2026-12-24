"""An original font whose letters are bars with stem hints: one stem, several, close, thin and changing ones.

The small letters are the capitals with their axes swapped, so what holds up holds across.
"""

from io import BytesIO
from pathlib import Path
from string import ascii_letters

FAMILY = "Pillow WMF Bars"
FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/bars.otf"
ADVANCE = 700
# Where the letters are once more in a font for Japanese.
IDEOGRAPHS = 0x4E00
ZONES = {"BlueValues": [-15, 0, 500, 515, 700, 715]}
STANDARD = {**ZONES, "StdHW": 180, "StdVW": 180, "StemSnapH": [60, 180], "StemSnapV": [60, 180]}
# The stems of each letter, from its lower to its upper edge. Each has a bar of its own, side by side.
STEMS = {
    "A": [(0, 180)],
    "B": [(250, 430)],
    "C": [(520, 700)],
    "D": [(0, 180)],
    "E": [(250, 430)],
    "F": [(520, 700)],
    "G": [(0, 180), (520, 700)],
    "H": [(0, 180), (200, 380)],
    "I": [(0, 180), (180, 330)],
    "J": [(0, 180), (120, 300)],
    "K": [(0, 180), (60, 120)],
    "L": [(0, 180), (260, 440), (520, 700)],
    "M": [(0, 20)],
    "N": [(340, 360)],
    "O": [(680, 700)],
    "P": [(340, 400)],
    "Q": [(0, 60), (320, 380), (640, 700)],
    "R": [(0, 100), (200, 300), (400, 500), (600, 700)],
    "S": [(-200, -20)],
    "T": [(0, 90), (400, 680)],
    "U": [(0, 180), (270, 450)],
    "V": [(300, 480)],
    "W": [(21, 0), (720, 700)],  # Edges alone, of -21 and -20 units.
    "X": [(520, 500)],
    "Y": [(-12, 168), (532, 712)],
    "Z": [(332, 512)],
}
# Bars that aren't where the stems are.
BARS = {"V": [(250, 520)], "W": [(0, 700)], "X": [(100, 500)]}
# Single stems at many heights and of many widths, and edges alone as fonts have them, for a probe. Each edge has the
# bars that it is for.
PLACES = [(low, width) for low in (100, 150, 170, 190, 210, 230, 260, 300, 350, 400) for width in (60, 120, 180, 240)]
EDGES = {
    "A": ([(21, 0), (700, 680)], [(0, 700)]),
    "B": ([(500, 480)], [(100, 500)]),
    "C": ([(6, -15), (715, 695)], [(-15, 715)]),
    "D": ([(610, 590)], [(100, 610)]),
    "E": ([(121, 100)], [(100, 610)]),
    "F": ([(0, 180), (700, 680)], [(0, 180), (520, 700)]),
    "G": ([(21, 0), (520, 700)], [(0, 180), (520, 700)]),
    "H": ([(-12, 168), (532, 712)], [(-12, 168), (532, 712)]),
    "I": ([(332, 512)], [(332, 512)]),
}
# Zones that are as high as the overshoots in them, of so many units.
WIDE_ZONES = {"BlueValues": [-40, 0, 500, 540, 700, 740]}
OVERSHOOTS = (0, 3, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 18, 20, 23, 26, 30, 36)
# Pairs of stems that overlap or touch: from 0 to 180, and these.
OVERLAPS = [(low, width) for low in (20, 60, 100, 140, 180, 200) for width in (60, 120, 180, 240)]
# Many zones close to each other, with all that a private dictionary says about them, and the tops of the letters.
_CLOSE = [-12, 0, 486, 498, 518, 530, 574, 586, 638, 650, 656, 668, 712, 724]
_BELOW = [-217, -205]
_FAMILY = {"FamilyBlues": _CLOSE, "FamilyOtherBlues": _BELOW}
CLOSE_ZONES = {"BlueValues": _CLOSE, "OtherBlues": _BELOW, **_FAMILY, "BlueScale": 0.0625, "BlueFuzz": 0}
CLOSE_ZONES |= {"StdHW": 73, "StdVW": 84, "StemSnapH": [73], "StemSnapV": [84]}
TOPS = _CLOSE[2:]
SIDEWAYS_FEATURES = """
languagesystem DFLT dflt;
languagesystem latn dflt;
languagesystem hani dflt;
feature vert { sub seven by six; } vert;
feature vrt2 { sub seven by six; } vrt2;
"""
ADVANCES = (50, 125, 150, 250, 300, 333, 350, 450, 500, 550, 580, 650, 700, 750, 850, 950, 1150, 1250)
TALL = "DEF"  # These have a bar without a stem beside the other, as high as the capitals.


def _box(left, low, right, high):
    return [(left, low), (right, low), (right, high), (left, high)]


def _bars(bars, tall=False):
    room = 380 if tall else 500
    step = room // len(bars)
    boxes = [_box(60 + i * step, low, 60 + (i + 1) * step, high) for i, (low, high) in enumerate(bars)]
    return boxes + ([_box(460, 0, 560, 700)] if tall else [])


def _swapped(contours):
    return [[(y, x) for x, y in reversed(contour)] for contour in contours]


def _steps(stems):
    out, end = [], 0
    for low, high in stems:
        out += low - end, high - low
        end = high
    return out


def _program(contours, level=(), upright=(), masks=None, counter=None):
    """A charstring. ``masks`` has the bits of the stems for the contours that begin with other ones."""
    out = [ADVANCE]
    for stems, name in ((level, "hstem"), (upright, "vstem")):
        if stems:
            out += [*_steps(stems), name + "hm" * bool(masks or counter)]
    if counter:
        out += ["cntrmask", bytes([counter])]
    x = y = 0
    for number, contour in enumerate(contours):
        if masks and number in masks:
            out += ["hintmask", bytes([masks[number]])]
        for i, (to_x, to_y) in enumerate(contour):
            out += [to_x - x, to_y - y, "rlineto" if i else "rmoveto"]
            x, y = to_x, to_y
    return [*out, "endchar"]


def _programs():
    for letter, stems in STEMS.items():
        contours = _bars(BARS.get(letter, stems), letter in TALL)
        yield letter, _program(contours, level=stems)
        yield letter.lower(), _program(_swapped(contours), upright=stems)
    # Stems that overlap, each for one contour; then one for the second contour only; then none for the third.
    pair, three = [(0, 180), (120, 300)], [(0, 180), (260, 440), (520, 700)]
    yield "zero", _program(_bars(pair), level=pair, masks={0: 0x80, 1: 0x40})
    yield "one", _program(_bars(three), level=three, masks={0: 0xE0, 1: 0x40})
    yield "two", _program(_bars(three), level=three, masks={0: 0xE0, 2: 0x00})
    yield "three", _program(_swapped(_bars(three)), upright=three, counter=0xE0)
    letter = [(80, 0), (600, 0), (600, 90), (200, 90), (200, 310), (520, 310), (520, 400), (200, 400), (200, 610)]
    letter = [[*letter, (600, 610), (600, 700), (80, 700)]]
    yield "four", _program(letter, level=[(0, 90), (310, 400), (610, 700)], upright=[(80, 200)])
    yield "five", _program(letter)
    ring = [_box(60, -12, 640, 512), _box(180, 80, 520, 420)[::-1]]
    yield "six", _program(ring, level=[(-12, 80), (420, 512)], upright=[(60, 180), (520, 640)])
    yield "seven", _program(ring, level=[(420, 512)], upright=[(520, 640)])


def places_programs():
    for name, (low, width) in zip(ascii_letters, PLACES, strict=False):
        yield name, _program(_bars([(low, low + width)]), level=[(low, low + width)])


def edges_programs():
    for name, (stems, bars) in EDGES.items():
        yield name, _program(_bars(bars), level=stems)
        yield name.lower(), _program(_swapped(_bars(bars)), upright=stems)


def overshoots_programs():
    """The capitals have the overshoot at the top, the small letters at the bottom."""
    for name, beyond in zip(ascii_letters[26:], OVERSHOOTS, strict=False):
        yield name, _program(_bars([(520 + beyond, 700 + beyond)]), level=[(520 + beyond, 700 + beyond)])
        yield name.lower(), _program(_bars([(-beyond, 180 - beyond)]), level=[(-beyond, 180 - beyond)])


def tops_programs():
    """Bars from the baseline to each of ``TOPS``: the capitals with a stem at the top, the small letters with one at
    the bottom as well, the digits with an edge alone."""
    digits = ("zero", "one", "two", "three", "four", "five", "six", "seven")
    for name, top in zip(ascii_letters[26:], TOPS, strict=False):
        yield name, _program(_bars([(0, top)]), level=[(top - 73, top)])
        yield name.lower(), _program(_bars([(0, top)]), level=[(0, 73), (top - 73, top)])
    for name, top in zip(digits, TOPS[:2] + TOPS[6:], strict=True):
        yield name, _program(_bars([(0, top)]), level=[(top, top - 20)])


def overlaps_programs():
    for name, (low, width) in zip(ascii_letters[26:], OVERLAPS, strict=False):
        pair = [(0, 180), (low, low + width)]
        yield name, _program(_bars(pair), level=pair)
        yield name.lower(), _program(_swapped(_bars(pair)), upright=pair)


def advances_programs():
    """Letters without ink that advance by many widths, and one with a bar, since a font has a box."""
    yield "Z", _program(_bars([(0, 700)]))
    for name, advance in zip(ascii_letters, ADVANCES, strict=False):
        yield name, [advance, "endchar"]


def font_bytes(family=FAMILY, private=STANDARD, drawn=_programs, units=1000, sideways=False):
    """The font. With ``sideways`` it is one for Japanese, whose letters are ideographs too."""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.misc.psCharStrings import T2CharString

    programs = {".notdef": [ADVANCE, "endchar"], "space": [ADVANCE, "endchar"], **dict(drawn())}
    digits = {name: 48 + i for i, name in enumerate(["zero", "one", "two", "three", "four", "five", "six", "seven"])}
    codes = {digits.get(name) or ord(name): name for name in list(programs)[2:]}
    builder = FontBuilder(units, isTTF=False)
    builder.setupGlyphOrder(list(programs))
    if sideways:
        codes |= {IDEOGRAPHS + code: name for code, name in codes.items()}
    builder.setupCharacterMap({32: "space", **codes})
    name = family.replace(" ", "")
    shapes = {glyph: T2CharString(program=program) for glyph, program in programs.items()}
    builder.setupCFF(name, {"FullName": family, "FamilyName": family, "Weight": "Regular"}, shapes, private or {})
    advances = drawn is advances_programs
    builder.setupHorizontalMetrics({g: (program[0] if advances else ADVANCE, 0) for g, program in programs.items()})
    builder.setupHorizontalHeader(ascent=800, descent=-200, lineGap=100)
    builder.setupNameTable(
        {
            "familyName": family,
            "styleName": "Regular",
            "uniqueFontIdentifier": family,
            "fullName": family,
            "psName": name,
            "version": "Version 1.000",
            "licenseDescription": "Original test geometry dedicated to the public domain under CC0 1.0.",
            "licenseInfoURL": "https://creativecommons.org/publicdomain/zero/1.0/",
        }
    )
    builder.setupOS2(
        sTypoAscender=800,
        sTypoDescender=-200,
        sTypoLineGap=100,
        usWinAscent=900,
        usWinDescent=300,
        fsType=0,
        fsSelection=0x40,
        ulUnicodeRange1=0x80000003 if sideways else 1,
        ulUnicodeRange2=0x28010000 if sideways else 0,
        ulCodePageRange1=1 | sideways << 17,
        ulCodePageRange2=0,
    )
    if sideways:
        # Windows only offers a font with PostScript outlines under its name with an @ if it has the feature vrt2.
        builder.addOpenTypeFeatures(SIDEWAYS_FEATURES)
        builder.setupVerticalMetrics({glyph: (1000, 100) for glyph in programs})
        builder.setupVerticalHeader(ascent=500, descent=-500, lineGap=0)
        builder.setupVerticalOrigins({}, 800)
    builder.setupPost()
    builder.font["head"].created = builder.font["head"].modified = 3786912000
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


if __name__ == "__main__":
    FONT_PATH.write_bytes(font_bytes())
    print(FONT_PATH)
