"""An original font whose letters are bars with stem hints: one stem, several, close, thin and changing ones.

The small letters are the capitals with their axes swapped, so what holds up holds across.
"""

from io import BytesIO
from itertools import pairwise
from pathlib import Path
from string import ascii_letters

FAMILY = "Pillow WMF Bars"
FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/bars.otf"
LETTERS_FAMILY = "Pillow WMF Hinted"
LETTERS_PATH = FONT_PATH.with_name("hinted.otf")
STROKES_FAMILY = "Pillow WMF Strokes"
STROKES_PATH = FONT_PATH.with_name("strokes.otf")
FORCED_FAMILY = "Pillow WMF Forced"
SIDEWAYS_FAMILY = "Pillow WMF Sideways"
FORCED_PATH = FONT_PATH.with_name("forced.otf")
SIDEWAYS_PATH = FONT_PATH.with_name("sideways.otf")
COLUMNS_FAMILY = "Pillow WMF Columns"
COLUMNS_PATH = FONT_PATH.with_name("columns.otf")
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
# What a font with letters says, whose family has zones of its own and which lists widths without a level standard one.
LETTERS = {"BlueValues": [-12, 0, 500, 512, 700, 712], "OtherBlues": [-212, -200], "BlueScale": 0.0375}
LETTERS |= {"FamilyBlues": [-14, 0, 489, 503, 700, 714], "FamilyOtherBlues": [-217, -203]}
LETTERS |= {"StemSnapH": [60, 72, 90], "StdVW": 90, "StemSnapV": [78, 90, 101, 140]}
# The same letters in a font that asks for bold ones where they are small.
FORCED = LETTERS | {"ForceBold": 1}
# What a font for Japanese says, whose strokes are placed together. The zones don't count for that.
STROKES = {"BlueValues": [-15, 0, 640, 655], "StdHW": 40, "StdVW": 72, "StemSnapH": [40, 58], "StemSnapV": [60, 72]}
STROKES |= {"LanguageGroup": 1, "ExpansionFactor": 0.09}
SIDEWAYS_FEATURES = """
languagesystem DFLT dflt;
languagesystem latn dflt;
languagesystem hani dflt;
feature vert { sub %s by %s; } vert;
feature vrt2 { sub %s by %s; } vrt2;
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


def _ring(left, low, right, high):
    """A round contour: where it starts, and curves of three points."""
    x, y = (left + right) // 2, (low + high) // 2
    across, up = (right - left) * 11 // 40, (high - low) * 11 // 40
    return [
        [(left, y)],
        [(left, y + up), (x - across, high), (x, high)],
        [(x + across, high), (right, y + up), (right, y)],
        [(right, y - up), (x + across, low), (x, low)],
        [(x - across, low), (left, y - up), (left, y)],
    ]


def _inside(ring):
    points = [point for part in ring for point in part][::-1]
    return [points[:1], *(points[i : i + 3] for i in range(1, len(points), 3))]


def _lines(*points):
    return [[point] for point in points]


def _flex(start, points, depth=None):
    """The operator for two shallow curves from a ``start`` on, the shortest that there is, or the one that says how deep
    in hundredths of a pixel they may be to be drawn straight."""
    steps = [(to_x - x, to_y - y) for (x, y), (to_x, to_y) in pairwise([start, *points])]
    (_, first), _, (_, third), (_, fourth), (_, fifth), (last_x, last_y) = steps
    values = [value for step in steps for value in step]
    level = points[5][1] == start[1]
    if depth is not None or not level and points[5][0] != start[0]:
        return [*values, depth or 50, "flex"]
    if not level:
        return [*values[:10], last_y, "flex1"]
    if third or fourth:
        return [*values[:10], last_x, "flex1"]
    if first or last_y:
        return [*values[:5], values[6], values[8], fifth, last_x, "hflex1"]
    return [*values[:1], *values[2:5], values[6], values[8], last_x, "hflex"]


def _drawn(contours, level=(), upright=(), counters=(), masks=None):
    """A charstring of lines, curves and shallow pairs of curves, which may say how deep they are. ``masks`` has the numbers of the stems that hold from a part of a contour on, and
    ``counters`` those of stems that are spaced."""

    def mask(name, numbers):
        whole = sum(1 << 8 * size - 1 - number for number in numbers)
        return [name, whole.to_bytes(size, "big")]

    size = (len(level) + len(upright) + 7) // 8
    changing = "hm" * bool(masks or counters)
    out, x, y = [ADVANCE], 0, 0
    for stems, name in ((level, "hstem"), (upright, "vstem")):
        if stems:
            out += [*_steps(stems), name + changing]
    for counter in counters:
        out += mask("cntrmask", counter)
    for number, contour in enumerate(contours):
        for part, points in enumerate(contour):
            if masks and (number, part) in masks:
                out += mask("hintmask", masks[number, part])
            if len(points) > 3:
                out += _flex((x, y), points[:6], *points[6:])
                x, y = points[5]
                continue
            for to_x, to_y in points:
                out += [to_x - x, to_y - y]
                x, y = to_x, to_y
            out.append("rrcurveto" if len(points) == 3 else "rlineto" if part else "rmoveto")
    return [*out, "endchar"]


def letters_programs():
    """Letters with curves: counters of three stems, edges alone, and stems that change within a contour."""
    ring, hole = _ring(60, -12, 540, 512), _inside(_ring(150, 60, 450, 440))
    round_stems = {"level": [(-12, 60), (440, 512)], "upright": [(60, 150), (450, 540)]}
    yield "o", _drawn([ring, hole], **round_stems)
    arches = _lines((40, 0), (130, 0), (130, 380))
    for left, right in ((285, 375), (530, 620)):
        arches += [[(left - 90, 430), (left - 60, 440), (left - 40, 440)], [(left - 10, 440), (left, 420), (left, 380)]]
        arches += _lines((left, 0), (right, 0), (right, 400))
        arches += [[(right, 470), (right - 40, 512), (right - 100, 512)]]
        arches += [[(right - 150, 512), (right - 200, 490), (right - 245, 440)]] if right == 375 else []
    arches += [[(490, 512), (440, 490), (400, 430)]] + _lines((130, 430), (130, 500), (40, 500))
    uprights = [(40, 130), (285, 375), (530, 620)]
    yield "m", _drawn([arches], [(440, 512)], uprights, counters=[(1, 2, 3)])
    letter = _lines((80, 0), (560, 0), (560, 72), (180, 72), (180, 318), (500, 318), (500, 390), (180, 390))
    letter += _lines((180, 628), (550, 628), (550, 700), (80, 700))
    yield "E", _drawn([letter], [(0, 72), (318, 390), (628, 700)], [(80, 180)], counters=[(0, 1, 2)])
    spine = [[(80, 120)], [(100, 20), (180, -12), (290, -12)], [(430, -12), (510, 50), (510, 140)]]
    spine += [[(510, 330), (190, 260), (190, 370)], [(190, 410), (220, 440), (290, 440)]]
    spine += [[(350, 440), (390, 420), (410, 380)], [(490, 400)], [(460, 480), (390, 512), (290, 512)]]
    spine += [[(170, 512), (100, 450), (100, 365)], [(100, 180), (420, 250), (420, 135)]]
    spine += [[(420, 90), (380, 62), (290, 62)], [(220, 62), (180, 90), (165, 145)]]
    levels = [(-12, 62), (212, 300), (440, 512)]
    masks = {(0, 0): (0, 1, 2, 3, 4), (0, 5): (0, 2, 4)}
    yield "s", _drawn([spine], levels, [(80, 190), (410, 510)], counters=[(0, 1, 2)], masks=masks)
    above, below = _ring(90, 170, 470, 512), _ring(60, -212, 560, 60)
    shapes = [above, _inside(_ring(180, 240, 380, 440)), below, _inside(_ring(150, -140, 470, -10))]
    shapes.append(_lines((400, 430), (590, 430), (590, 500), (400, 500)))
    levels = [(-212, -140), (-10, 60), (170, 240), (430, 500), (440, 512)]
    upright = [(60, 150), (90, 180), (380, 470), (470, 560)]
    masks = {(0, 0): (2, 4, 6, 7), (0, 3): (2, 3, 6, 7), (2, 0): (0, 1, 5, 8), (4, 0): (3,)}
    yield "g", _drawn(shapes, levels, upright, masks=masks)
    bowl = _lines((430, 700), (430, 440)) + [[(400, 490), (340, 512), (280, 512)]]
    bowl += [[(150, 512), (50, 400), (50, 250)], [(50, 90), (150, -12), (280, -12)]]
    bowl += [[(340, -12), (400, 10), (430, 60)]] + _lines((430, 0), (520, 0), (520, 700))
    levels, upright = [(-12, 60), (440, 512), (700, 680)], [(50, 140), (430, 520)]
    masks = {(0, 0): (2, 4), (0, 3): (0, 1, 3, 4), (0, 6): (0, 2, 4)}
    yield "d", _drawn([bowl, _ring(140, 60, 430, 440)], levels, upright, masks=masks)
    cross = _lines((230, 0), (320, 0), (320, 428), (470, 428), (470, 500), (320, 500), (320, 640), (230, 600))
    cross += _lines((230, 500), (120, 500), (120, 428), (230, 428))
    yield "t", _drawn([cross], [(21, 0), (428, 500), (640, 620)], [(230, 320)])
    slope = _lines((60, 0), (173, 0), (500, 607), (500, 700), (60, 700), (60, 620), (387, 620))
    yield "z", _drawn([slope], [(21, 0), (700, 680)], [(81, 60), (500, 480)])
    combs = [(40, 100), (160, 220), (280, 340), (400, 460), (520, 580)]
    level = [_lines((low, 0), (high, 0), (high, 500), (low, 500)) for low, high in combs]
    yield "w", _drawn(level, [(0, 500)], combs, counters=[(1, 2, 3, 4, 5)])
    lying = [_lines((60, low), (60, high), (540, high), (540, low)) for low, high in combs]
    yield "x", _drawn(lying, combs, [(60, 540)], counters=[(0, 1, 2, 3, 4)])
    # Hollow serifs, with stems and without.
    serifs = [[(60, 0)], [(180, 0), (240, 30), (300, 30), (360, 30), (420, 0), (540, 0)]]
    serifs += _lines((540, 72), (345, 72), (345, 628), (540, 628), (540, 700))
    serifs += [[(420, 698), (360, 655), (300, 655), (240, 655), (180, 695), (60, 700)]]
    serifs += _lines((60, 628), (255, 628), (255, 72), (60, 72))
    yield "I", _drawn([serifs], [(0, 72), (628, 700)], [(255, 345)])
    yield "u", _drawn([serifs])
    # A stem with a waist, whose left side may be a pixel deep.
    waist = [
        [(230, 0)],
        [(380, 0)],
        [(380, 120), (340, 230), (340, 350), (340, 470), (380, 580), (380, 700)],
        [(230, 700)],
    ]
    waist.append([(230, 580), (265, 470), (265, 350), (265, 230), (230, 120), (230, 0), 100])
    yield "l", _drawn([waist], [(21, 0), (700, 680)], [(230, 380)])
    # A foot that ends higher than it starts, and a head that bulges.
    slab = [[(60, 0)], [(150, 10), (240, 50), (300, 50), (360, 50), (450, 40), (540, 20)]]
    slab += _lines((540, 110), (345, 110), (345, 580), (540, 580), (540, 660))
    slab += [[(420, 665), (380, 690), (300, 700), (220, 690), (180, 665), (60, 660)]]
    slab += _lines((60, 580), (255, 580), (255, 110), (60, 110))
    yield "H", _drawn([slab], [(0, 110), (580, 660)], [(255, 345)])


def _stroke(left, low, right, high):
    return _lines(*_box(left, low, right, high))


def _falling(left, middle, turn):
    """A thin stroke that falls to the right, whose tip is near the ``middle`` of a stem."""
    end, turn = left + turn + 150, left + turn
    tip = _lines((left + 9, middle + 6), (turn, middle - 4), (end, middle - 40))
    return tip + _lines((end, middle - 70), (turn, middle - 34), (left, middle))


def _window(level, upright):
    """A frame with bars across, whose panes are contours of their own."""
    (left, _), (_, right), low, high = upright[0], upright[-1], level[0][0], level[-1][1]
    panes = [
        _lines((x, y), (x, to_y), (to_x, to_y), (to_x, y))
        for (_, y), (to_y, _) in pairwise(level)
        for (_, x), (to_x, _) in pairwise(upright)
    ]
    return [_lines((left, low), (right, low), (right, high), (left, high)), *panes]


def strokes_programs():
    """Letters of many strokes like ideographs. Those of the first ones are spaced by counter masks."""
    sides, rungs = [(80, 150), (530, 600)], [(-40, 0), (170, 210), (390, 430), (640, 680)]
    yield "a", _drawn(_window(rungs, sides), rungs, sides, counters=[(0, 1, 2, 3, 4, 5)])
    close, three = [(y, y + 40) for y in (-60, 46, 153, 261, 367, 461, 640)], [(90, 165), (300, 372), (520, 600)]
    yield "b", _drawn(_window(close, three), close, three, counters=[(*range(7), 7, 8, 9)])
    # Two halves with strokes of their own, one after another in the masks.
    left, right = [(15, 60), (158, 200), (281, 322), (503, 543), (700, 740)], [(-70, -30), (114, 154), (223, 263)]
    right += [(328, 368), (444, 484), (577, 617)]
    level, upright = sorted(left + right), [(40, 100), (250, 310), (380, 440), (600, 660)]
    halves = _window(left, upright[:2]), _window(right, upright[2:])
    numbers = [[level.index(stem) for stem in half] for half in (left, right)]
    masks = {(0, 0): [*numbers[0], 11, 12], (len(halves[0]), 0): [*numbers[1], 13, 14]}
    yield "c", _drawn(halves[0] + halves[1], level, upright, counters=numbers, masks=masks)
    # Strokes that no mask names, between the others, and an edge alone.
    level, upright = [(-40, 10), (300, 340), (640, 690)], [(60, 130), (510, 580)]
    shapes = _window(level, upright)
    shapes += [_stroke(200, 120, 440, 170), _stroke(290, 200, 350, 270), _stroke(200, 480, 440, 520)]
    shapes.append(_stroke(270, 710, 340, 760))
    level = [level[0], (120, 170), level[1], (480, 520), level[2], (760, 740)]
    upright = [upright[0], (270, 340), (290, 350), upright[1]]
    masks = {(0, 0): (0, 2, 4, 6, 9), (3, 0): (0, 1, 2, 3, 4, 8), (6, 0): (4, 5, 7)}
    yield "d", _drawn(shapes, level, upright, counters=[(0, 2, 4, 6, 9)], masks=masks)
    # Masks that share a stroke, and one of a single stroke.
    level, upright = [(-20, 30), (150, 190), (330, 370), (480, 520), (650, 700)], [(100, 170), (320, 390), (540, 610)]
    yield "e", _drawn(_window(level, upright), level, upright, counters=[(0, 1, 2), (2, 3, 4, 5, 6), (7,)])
    # Named strokes that overlap: no way.
    level, upright = [(0, 50), (180, 260), (240, 300), (450, 500), (640, 690)], [(110, 180), (500, 570)]
    shapes = _window([(0, 50), (180, 300), *level[3:]], upright)
    yield "f", _drawn(shapes, level, upright, counters=[(0, 1, 2, 3, 4)])
    # The rest has no counter masks: a window, one of too many strokes, and strokes that aren't beside each other.
    yield "g", _drawn(_window(rungs, sides), rungs, sides)
    yield "h", _drawn(_window(close, three), close, three)
    steps = [(0, 60), (200, 260), (400, 460), (600, 660)]
    yield (
        "i",
        _drawn(
            [_stroke(40 + x, low, 180 + x, high) for x, (low, high) in zip((0, 160, 320, 480), steps, strict=True)],
            steps,
        ),
    )
    drop = [_ring(70, -40, 640, 440), _inside(_ring(142, 20, 568, 380)), _stroke(300, 160, 372, 240)]
    drop += [_stroke(100, 560, 600, 620), _stroke(300, 680, 372, 740)]
    level, upright = [(-40, 20), (380, 440), (560, 620)], [(70, 142), (300, 372), (568, 640)]
    yield "j", _drawn(drop, level, upright, masks={(0, 0): (0, 1, 3, 5), (2, 0): (0, 1, 4), (3, 0): (2,), (4, 0): (4,)})
    # Tips within thin stems, which are steeper than Windows allows in small letters: with a mask that names the stems, with
    # one that names none, and without.
    level, tips = [(y, y + 28) for y in (0, 112, 269, 403, 545, 690)], (63, 103, 73, 72, 87, 79)
    turns = 69, 72, 97, 119, 96, 119
    shapes = [_falling(left, low + 16, turn) for (low, _), left, turn in zip(level, tips, turns, strict=True)]
    yield "k", _drawn(shapes, level, counters=[(*range(6),)])
    yield "l", _drawn(shapes, level, counters=[()])
    yield "m", _drawn(shapes, level)
    # The same across. No letter reaches farther than those above, since Windows keeps stems within the font's box.
    lying = [[[(y + 100, x) for x, y in part] for part in shape[::-1]] for shape in shapes[:4]]
    yield "n", _drawn(lying, upright=[(low + 100, high + 100) for low, high in level[:4]], counters=[(*range(4),)])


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
        swap = ("seven", "six") if "seven" in programs else tuple(programs)[:-3:-1]
        builder.addOpenTypeFeatures(SIDEWAYS_FEATURES % (swap * 2))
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
    LETTERS_PATH.write_bytes(font_bytes(LETTERS_FAMILY, LETTERS, letters_programs))
    STROKES_PATH.write_bytes(font_bytes(STROKES_FAMILY, STROKES, strokes_programs))
    FORCED_PATH.write_bytes(font_bytes(FORCED_FAMILY, FORCED, letters_programs))
    SIDEWAYS_PATH.write_bytes(font_bytes(SIDEWAYS_FAMILY, ZONES, sideways=True))
    COLUMNS_PATH.write_bytes(font_bytes(COLUMNS_FAMILY, STROKES, strokes_programs, sideways=True))
    print(FONT_PATH, LETTERS_PATH, STROKES_PATH, FORCED_PATH, SIDEWAYS_PATH, COLUMNS_PATH)
