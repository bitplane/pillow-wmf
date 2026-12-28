"""Text in the vertical faces of outline fonts, whose names begin with an @, level and turned."""

import math
import struct

from emf_feature_fixtures import ext_text_w
from verbatim_recorder import EagerRecorder as Recorder
from vertical_font import (
    BARE,
    CHARACTERS,
    INSIDE,
    JAPANESE_ONLY,
    LARGE,
    LATIN_FIRST,
    OUTLINES,
    OVER,
    OVER_CURVED,
    SYMBOLS,
    VERTICAL,
)

from pillow_wmf import Font
from pillow_wmf.constants import ETO_IGNORELANGUAGE
from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.emf.objects import LogFont

COMPATIBLE, ADVANCED = 1, 2
BASELINE = 24
FRAME = (0, 0, 3387, 3383)
PAPER = 0xC0E0F0, 0xF0D0C0
IDEOGRAPH, TEXT = "\u4e00", "\u4e00A"


def _font(slot, family, height, width=0, *, charset=1, weight=400, quality=3, vertical=True, **style):
    name = f"{'@' * vertical}{family}".encode("utf-16-le").ljust(64, b"\0")
    logfont = LogFont(
        height=height, width=width, weight=weight, charset=charset, quality=quality, face_name=name, **style
    )
    extension = bytes(256) + struct.pack("<II", 0x08007664, 0)
    return variable.ExtCreateFontIndirectW(slot, logfont, extension), fixed.SelectObject(slot)


# The place, family, height, width and style of each font, the text and its advances.
LEVEL = (
    (0, 0, VERTICAL, -20, 0, {"weight": 700}, TEXT, ()),
    (32, 0, VERTICAL, -20, 0, {"italic": 1}, TEXT, ()),
    (64, 0, BARE, -20, 0, {"weight": 700, "italic": 1}, TEXT, ()),
    (96, 0, VERTICAL, -20, 0, {"underline": 1, "strikeout": 1}, TEXT, ()),
    (0, 32, VERTICAL, -20, 15, {}, IDEOGRAPH, ()),
    (32, 32, VERTICAL, -20, 0, {}, TEXT, (14, 16)),
    (64, 32, VERTICAL, -20, 0, {"quality": 4}, TEXT, ()),
)


def _level():
    records = [fixed.SetBkMode(2)]
    for number, (x, y, family, height, width, style, text, advances) in enumerate(LEVEL):
        records += [
            *_font(1, family, height, width, **style),
            fixed.SetBkColor(PAPER[number % 2]),
            fixed.SetTextAlign(0),
            ext_text_w(None, x, y, text, advances=advances),
            fixed.SelectObject(0x8000000D),
            fixed.DeleteObject(1),
        ]
    # The same outlines in a path.
    path = 97, 40
    records += [
        *_font(1, VERTICAL, -10),
        fixed.SetTextAlign(0),
        fixed.SetBkMode(1),
        fixed.BeginPath(),
        ext_text_w(None, *path, TEXT),
        fixed.EndPath(),
        fixed.SelectObject(0x80000004),
        fixed.FillPath(*path, path[0] + 31, path[1] + 11),
    ]
    return records


# Where in its cell a text has room that is turned by an angle, and world transforms, with room for theirs.
ROOM = {0: (3, 2), 900: (2, 28), 2700: (30, 4)}
LEVELLED, SLANTED, STRETCHED = (1, 0, 0, 1), (1, 0, -0.4, 1), (2, 0, 0, 1.5)
TURNED = (
    (0, 2700, 2700, {}, COMPATIBLE, LEVELLED, ()),
    (0, 900, 900, {}, COMPATIBLE, LEVELLED, ()),
    (0, 2700, 2700, {}, COMPATIBLE, LEVELLED, (15, 9)),
    (0, 2700, 2700, {"weight": 700, "underline": 1, "strikeout": 1}, COMPATIBLE, LEVELLED, ()),
    (0, 2700, 2700, {"italic": 1}, COMPATIBLE, LEVELLED, ()),
    (10, 2700, 2700, {}, COMPATIBLE, LEVELLED, ()),
    (0, 2700, 0, {}, ADVANCED, LEVELLED, ()),
    (0, 0, 0, {}, ADVANCED, STRETCHED, ()),
)


def _turned():
    records = [fixed.SetBkMode(2)]
    for cell, (width, escapement, orientation, style, mode, world, advances) in enumerate(TURNED, 8):
        row, column = divmod(cell, 4)
        x, y = ROOM[escapement]
        if orientation != escapement:
            x = 14
        height = -9 if world == STRETCHED else -14
        records += [
            *_font(1, VERTICAL, height, width, escapement=escapement, orientation=orientation, **style),
            fixed.SetWorldTransform(*map(float, world), float(32 * column + x), float(32 * row + y)),
            fixed.SetBkColor(PAPER[(row + column) % 2]),
            fixed.SetTextAlign(0),
            ext_text_w(None, 0, 0, TEXT, mode=mode, advances=advances),
            fixed.SelectObject(0x8000000D),
            fixed.DeleteObject(1),
        ]
    return records


def _styles():
    return _level() + _turned()


# The family, height, angle or world transform and character of each cell. The middle of its ink is in the middle of
# the cell.
OBLIQUE = (
    *((VERTICAL, -20, angle, IDEOGRAPH) for angle in (150, 300, 450, 600, 1200, 2100, 3300)),
    (VERTICAL, -14, 450, IDEOGRAPH),
    (VERTICAL, -17, 3300, IDEOGRAPH),
    *((BARE, -20, angle, IDEOGRAPH) for angle in (300, 450, 3300)),
    (VERTICAL, -20, 3300, "\u3042"),
    *((VERTICAL, -20, world, IDEOGRAPH) for world in (SLANTED, (1, 0.25, 0, 1), (1, 0, 0.3, 1))),
)


def _oblique():
    records = [fixed.SetBkMode(1), fixed.SetTextAlign(BASELINE)]
    for cell, (family, height, turn, text) in enumerate(OBLIQUE):
        world, angle = (LEVELLED, turn) if isinstance(turn, int) else (turn, 0)
        cosine, sine = math.cos(math.radians(angle / 10)), math.sin(math.radians(angle / 10))
        along, up = -height * 0.55, -height * 0.1
        x, y = along * cosine - up * sine, -along * sine - up * cosine
        x, y = x * world[0] + y * world[2], x * world[1] + y * world[3]
        row, column = divmod(cell, 4)
        origin = float(32 * column + 16 - round(x)), float(32 * row + 16 - round(y))
        records += [
            *_font(1, family, height, escapement=angle, orientation=angle),
            fixed.SetWorldTransform(*map(float, world), *origin),
            ext_text_w(None, 0, 0, text, mode=ADVANCED if angle == 0 else COMPATIBLE),
            fixed.SelectObject(0x8000000D),
            fixed.DeleteObject(1),
        ]
    return records


def _characters(characters, options=0):
    """The same characters in both fonts, a line of them after the other."""
    records = [fixed.SetBkMode(1), fixed.SetTextAlign(0)]
    for half, family in enumerate((LATIN_FIRST, JAPANESE_ONLY)):
        records += _font(1, family, -8)
        for place, character in enumerate(characters):
            row, column = divmod(place, 16)
            records.append(ext_text_w(None, 8 * column, 64 * half + 8 * row, character, options=options))
        records += [fixed.SelectObject(0x8000000D), fixed.DeleteObject(1)]
    return records


# The height, angle, style and text of PostScript outlines, and where in its cell each begins.
LETTER, COMMA = "\u3042", "\uff0c"
ORDINARY = "Pillow WMF Test"
OUTLINED = (
    (14, 0, {}, TEXT, (2, 2)),
    (20, 0, {"italic": 1}, "A", (2, 2)),
    (20, 0, {"italic": 1}, COMMA, (2, 2)),
    (14, 0, {"weight": 700}, IDEOGRAPH, (2, 2)),
    (14, 0, {"weight": 700, "italic": 1}, IDEOGRAPH, (2, 2)),
    (20, 0, {}, COMMA, (2, 2)),
    (14, 0, {}, "A" + COMMA, (2, 2)),
    (17, 0, {}, "C", (2, 2)),
    (17, 0, {"italic": 1}, LETTER, (2, 2)),
    (20, 0, {"underline": 1, "strikeout": 1}, IDEOGRAPH, (2, 2)),
    (30, 900, {}, IDEOGRAPH, (1, 30)),
    (30, 900, {}, COMMA, (1, 28)),
    (30, 1800, {}, IDEOGRAPH, (30, 31)),
    (30, 2700, {}, IDEOGRAPH, (31, 1)),
    (30, 2700, {}, COMMA, (31, 2)),
    (30, 1800, {}, COMMA, (28, 31)),
)


def _outlines():
    records = [fixed.SetBkMode(2), fixed.SetTextAlign(0)]
    for cell, (height, angle, style, text, (x, y)) in enumerate(OUTLINED):
        row, column = divmod(cell, 4)
        records += [
            *_font(1, OUTLINES, -height, escapement=angle, orientation=angle, **style),
            fixed.SetBkColor(PAPER[(row + column) % 2]),
            ext_text_w(None, 32 * column + x, 32 * row + y, text),
            fixed.SelectObject(0x8000000D),
            fixed.DeleteObject(1),
        ]
    return records


# The place, font, height, angle and text of glyphs that Windows moves off the axes, then of those that begin before
# their cells, on paper.
PLACES = (
    (0, 12, VERTICAL, 40, 3300, IDEOGRAPH),
    (36, 14, VERTICAL, 40, 3500, IDEOGRAPH),
    (99, -10, VERTICAL, 40, 2100, LETTER),
    (86, -4, VERTICAL, 40, 3500, COMMA),
    (16, 83, VERTICAL, 40, 600, LETTER),
    (81, 69, VERTICAL, 40, 1200, LETTER),
    (63, 38, VERTICAL, 40, 3300, COMMA),
    (88, 78, VERTICAL, 40, 600, COMMA),
    (1, 87, OVER, 20, 0, TEXT),
    (34, 87, OVER_CURVED, 20, 0, "A" + IDEOGRAPH),
    (75, 87, OVER_CURVED, 20, 0, COMMA),
    (1, 111, OVER, 14, 0, IDEOGRAPH),
    (16, 111, OVER, 14, 0, COMMA),
    (28, 111, OVER, 14, 0, "A" + IDEOGRAPH),
    (51, 112, OVER_CURVED, 14, 0, TEXT),
    (125, 118, OVER_CURVED, 30, 1800, COMMA),
)

# The same of glyphs in fonts whose box is larger than they are, or begins inside the em. The height of a font may be
# that of its cell, below zero here.
BOXED = (
    (1, 1, LARGE, 10, 0, TEXT),
    (25, 20, LARGE, 10, 900, TEXT),
    (84, 41, LARGE, 10, 1800, TEXT),
    (127, 1, LARGE, 10, 2700, TEXT),
    (25, 23, LARGE, -24, 0, TEXT),
    (40, 23, LARGE, -40, 0, TEXT),
    (58, 104, LARGE, 24, 3300, TEXT),
    (1, 66, INSIDE, 24, 0, TEXT),
    (88, 72, INSIDE, 24, 900, TEXT),
    (50, 118, INSIDE, 24, 1800, TEXT),
    (127, 76, INSIDE, 24, 2700, TEXT),
    (88, 85, INSIDE, 40, 1800, COMMA),
    (1, 41, INSIDE, -24, 0, IDEOGRAPH),
)


# The place in its own quarter of the page, height, angle and text of large letters in simulated bold, which are drawn
# smaller to leave room for it.
BOLD = (
    (2, 2, 52, 0, IDEOGRAPH),
    (2, 62, 60, 900, IDEOGRAPH),
    (62, 62, 104, 1800, IDEOGRAPH),
    (62, 2, 60, 2700, IDEOGRAPH),
)
# The place in its own cell, font, whether that is the vertical face, height, angle and text of what begins before its
# cell. A text of one kind has paper there, others not: a sign before a letter is of another kind, a space after it not.
# The last are in simulated bold and off the axes, then cut to a box that begins inside the em.
PIECES = (
    (4, 2, OVER, False, 20, 0, IDEOGRAPH),
    (4, 2, OVER, False, 14, 0, IDEOGRAPH * 2),
    (4, 2, OVER, False, 14, 0, COMMA + IDEOGRAPH),
    (4, 2, OVER, False, 20, 0, IDEOGRAPH + " "),
    (4, 2, OVER_CURVED, False, 14, 0, COMMA + IDEOGRAPH),
    (4, 2, OVER_CURVED, False, 14, 0, COMMA * 2),
    (2, 28, OVER, False, 20, 900, IDEOGRAPH + " "),
    (2, 28, OVER, False, 14, 900, COMMA + IDEOGRAPH),
    (3, 14, OVER, False, 20, 300, IDEOGRAPH),
    (3, 18, OVER, False, 14, 300, COMMA + IDEOGRAPH),
    (8, 2, OUTLINES, True, 100, 0, COMMA),
    (8, -22, INSIDE, True, 100, 0, COMMA),
    (-18, 16, VERTICAL, True, 60, 300, IDEOGRAPH, 700),
    (12, -28, VERTICAL, True, 60, 3300, IDEOGRAPH, 700),
    (-30, -80, INSIDE, True, 100, 100, LETTER),
)


# The place in its own cell, font, whether that is the vertical face, height, angle, text, quality, weight and italic of
# glyphs off the axes, whose ink and paper end where the turned bitmap and the driver's own metrics put them.
SLANTED = (
    (6, 12, VERTICAL, True, 17, 300, LETTER, 3, 400, 0),
    (0, 14, VERTICAL, True, 26, 450, LETTER, 3, 400, 0),
    (-25, 31, VERTICAL, True, 40, 450, IDEOGRAPH, 3, 400, 0),
    (-33, 22, BARE, True, 40, 300, COMMA, 3, 400, 0),
    (7, 9, VERTICAL, True, 17, 100, LETTER, 3, 700, 0),
    (14, 4, VERTICAL, True, 20, 3300, LETTER, 3, 700, 0),
    (31, 21, VERTICAL, True, 26, 2100, LETTER, 3, 700, 0),
    (23, 65, BARE, True, 40, 1200, COMMA, 3, 700, 0),
    (7, 8, VERTICAL, True, 20, 150, LETTER, 4, 400, 0),
    (-19, 45, BARE, True, 40, 600, COMMA, 4, 400, 0),
    (3, 8, BARE, True, 20, 100, IDEOGRAPH, 4, 700, 0),
    (0, 15, VERTICAL, True, 26, 450, LETTER, 4, 700, 0),
    (12, 2, VERTICAL, True, 20, 3300, COMMA, 5, 400, 0),
    (4, 15, VERTICAL, True, 18, 450, IDEOGRAPH, 5, 400, 0),
    (-1, 22, VERTICAL, True, 26, 600, IDEOGRAPH, 5, 700, 0),
    (13, 30, VERTICAL, False, 20, 1200, LETTER, 3, 700, 0),
)
SLANTED_ITALIC = (
    (7, 9, VERTICAL, True, 17, 100, IDEOGRAPH, 3, 400, 1),
    (29, 19, VERTICAL, True, 20, 2100, IDEOGRAPH, 3, 400, 1),
    (5, 6, VERTICAL, True, 26, 150, LETTER, 3, 400, 1),
    (-5, 6, VERTICAL, True, 40, 300, LETTER, 3, 400, 1),
    (4, 20, BARE, True, 17, 600, LETTER, 3, 400, 1),
    (-2, 8, BARE, True, 26, 150, COMMA, 3, 400, 1),
    (13, 30, BARE, True, 20, 1200, LETTER, 3, 400, 1),
    (12, 3, VERTICAL, True, 20, 3300, IDEOGRAPH, 3, 400, 1),
    (4, 9, VERTICAL, True, 20, 150, IDEOGRAPH, 4, 400, 1),
    (9, -2, BARE, True, 26, 3300, LETTER, 4, 400, 1),
    (-2, 12, VERTICAL, True, 26, 300, COMMA, 5, 400, 1),
    (30, 19, BARE, True, 20, 2100, IDEOGRAPH, 5, 400, 1),
    (2, 16, VERTICAL, False, 20, 450, LETTER, 3, 400, 1),
    (34, 19, VERTICAL, False, 26, 2100, LETTER, 4, 400, 1),
    (10, 7, ORDINARY, False, 20, 150, "B", 3, 400, 1),
    (18, 3, ORDINARY, False, 26, 3300, "B", 5, 400, 1),
)

# ClearType, which is placed by its samples, and italic glyphs whose place is a hair past half a pixel.
SLANTED_SAMPLES = (
    (3, 12, VERTICAL, True, 20, 300, IDEOGRAPH, 5, 400, 0),
    (12, 32, BARE, True, 23, 1200, IDEOGRAPH, 5, 400, 0),
    (34, 19, VERTICAL, True, 26, 2100, COMMA, 5, 400, 0),
    (25, 13, VERTICAL, True, 17, 2500, LETTER, 5, 400, 0),
    (6, 8, VERTICAL, True, 18, 100, COMMA, 5, 400, 0),
    (4, 15, VERTICAL, True, 18, 450, IDEOGRAPH, 5, 400, 0),
    (4, 24, VERTICAL, True, 20, 750, IDEOGRAPH, 5, 400, 0),
    (4, 10, VERTICAL, True, 20, 200, IDEOGRAPH, 5, 400, 0),
    (0, 14, VERTICAL, True, 23, 370, IDEOGRAPH, 5, 400, 0),
    (21, 31, BARE, True, 22, 1500, IDEOGRAPH, 5, 400, 0),
    (3, 19, VERTICAL, True, 20, 600, IDEOGRAPH, 5, 400, 0),
    (8, 31, BARE, True, 23, 1050, IDEOGRAPH, 5, 400, 0),
    (34, 19, VERTICAL, True, 26, 2100, COMMA, 3, 400, 1),
    (19, -3, BARE, True, 26, 3000, LETTER, 3, 400, 1),
    (-10, 9, VERTICAL, True, 40, 300, IDEOGRAPH, 3, 400, 1),
    (36, 25, VERTICAL, True, 40, 2100, LETTER, 3, 400, 1),
)

# ClearType whose outline ends exactly halfway between two samples.
SLANTED_TIES = (
    (23, 25, VERTICAL, True, 18, 1750, IDEOGRAPH, 5, 400, 0),
    (1, 20, VERTICAL, True, 22, 600, COMMA, 5, 400, 1),
    (5, 8, BARE, True, 17, 50, IDEOGRAPH, 5, 400, 0),
    (12, 26, BARE, True, 16, 1100, IDEOGRAPH, 5, 400, 1),
    (1, 15, BARE, True, 19, 400, IDEOGRAPH, 5, 400, 0),
    (30, 10, BARE, True, 21, 2400, COMMA, 5, 400, 1),
    (26, 22, BARE, True, 17, 1850, LETTER, 5, 400, 0),
    (8, 24, VERTICAL, True, 17, 950, IDEOGRAPH, 5, 400, 1),
    (20, 2, VERTICAL, True, 20, 2950, COMMA, 5, 700, 0),
    (24, 20, BARE, True, 14, 1950, LETTER, 5, 400, 0),
    (-2, 18, BARE, True, 26, 450, IDEOGRAPH, 5, 400, 0),
    (3, 16, BARE, True, 17, 450, IDEOGRAPH, 5, 400, 1),
    (22, 8, VERTICAL, True, 14, 2750, IDEOGRAPH, 5, 400, 0),
    (22, 16, VERTICAL, True, 12, 2300, LETTER, 5, 400, 1),
    (18, 5, BARE, True, 14, 3000, LETTER, 5, 700, 0),
    (25, 22, VERTICAL, True, 16, 1900, COMMA, 5, 400, 0),
)


# PostScript outlines, whose paper follows their own ends, and a text that begins with the paper of a glyph without ink.
CURVES = (
    (21, 25, OVER_CURVED, False, 13, 1650, IDEOGRAPH + " ", 5, 400, 0),
    (6, 17, INSIDE, True, 12, 450, COMMA + COMMA, 3, 400, 0),
    (13, 25, OVER_CURVED, True, 14, 1200, COMMA, 4, 400, 0),
    (9, 14, OUTLINES, True, 12, 450, COMMA, 3, 400, 0),
    (20, 25, OVER_CURVED, True, 14, 1650, COMMA, 4, 700, 0),
    (3, 17, OVER_CURVED, False, 18, 600, IDEOGRAPH, 4, 400, 1),
    (15, 7, OVER_CURVED, False, 12, 3300, IDEOGRAPH, 5, 700, 1),
    (25, 14, OVER_CURVED, True, 13, 2400, COMMA, 3, 400, 0),
    (5, 12, INSIDE, True, 14, 150, COMMA + COMMA, 4, 400, 0),
    (6, 11, INSIDE, True, 18, 300, COMMA, 3, 400, 1),
    (8, 6, INSIDE, True, 14, 3450, COMMA + COMMA, 3, 400, 0),
    (11, 25, INSIDE, True, 17, 1200, COMMA, 5, 700, 0),
    (8, 6, INSIDE, True, 15, 3450, COMMA + COMMA, 5, 400, 0),
    (14, 29, OUTLINES, True, 16, 1200, COMMA + COMMA, 3, 400, 1),
    (7, 15, OUTLINES, True, 11, 300, COMMA + COMMA, 4, 400, 0),
    (8, 28, OVER_CURVED, True, 14, 900, COMMA + IDEOGRAPH, 3, 400, 0),
)

# Texts that a sign as wide as an ideograph parts into items, each of which lies at a whole place.
SIGNS = (
    (7, 6, OVER_CURVED, True, 13, 3450, COMMA + "A", 4, 400, 0),
    (19, 5, OVER, True, 14, 2850, "A" + COMMA, 3, 700, 0),
    (27, 19, OVER_CURVED, True, 12, 1950, COMMA + IDEOGRAPH, 5, 400, 0),
    (7, 8, OVER, False, 12, 3450, COMMA + "A", 5, 700, 1),
    (28, 25, INSIDE, True, 12, 1650, COMMA + IDEOGRAPH + COMMA, 3, 400, 0),
    (30, 17, OVER_CURVED, False, 15, 2100, COMMA + "A", 3, 700, 0),
    (4, 7, OVER_CURVED, True, 11, 3450, COMMA + IDEOGRAPH + COMMA, 5, 400, 0),
    (25, 25, INSIDE, True, 12, 1650, "A" + COMMA, 4, 700, 0),
    (28, 8, INSIDE, True, 14, 2400, COMMA + "A", 4, 700, 1),
    (2, 23, OVER_CURVED, True, 15, 600, IDEOGRAPH + COMMA, 3, 700, 1),
    (5, 12, INSIDE, True, 12, 150, IDEOGRAPH + COMMA, 4, 400, 0),
    (23, 3, OUTLINES, True, 14, 2700, "A" + COMMA, 4, 700, 0),
    (1, 20, INSIDE, True, 16, 450, "A" + COMMA, 4, 400, 0),
    (28, 26, LARGE, False, 13, 1800, IDEOGRAPH + COMMA, 3, 400, 0),
    (26, 19, OVER, True, 12, 1950, IDEOGRAPH + COMMA, 4, 400, 0),
    (14, 0, OUTLINES, True, 12, 3000, IDEOGRAPH + COMMA + IDEOGRAPH, 5, 400, 1),
)

# Ideographs in fonts asked for by the height of the cell, whose em is about half a pixel more than a whole one.
HEIGHTS = tuple(
    (2, 1, family, vertical, -height, 0, IDEOGRAPH, 3, 400, 0)
    for family, vertical, heights in (
        (OUTLINES, True, (12, 20, 28)),
        (INSIDE, True, (16, 17, 27)),
        (LARGE, True, (18, 21, 24)),
        (OVER_CURVED, False, (16, 28)),
        (OVER_CURVED, True, (17,)),
        (VERTICAL, True, (16, 27)),
        (OVER, False, (17, 28)),
    )
    for height in heights
)

# A sign that its font leaves blank before an ideograph, on paper at angles that run back over the page.
BLANK = tuple((27, 19, OVER_CURVED, True, 12, 1810 + 20 * i, COMMA + IDEOGRAPH, 5, 400, 0) for i in range(16))

# Simulated bold of so few pixels that the 16.16 matrix of the driver changes how wide it is.
SMALL_BOLD = tuple((16, 16, OUTLINES, True, 8 + i // 4, 450 + 900 * (i % 4), "A" + COMMA, 5, 700, 0) for i in range(16))

# Sizes at which the ascent and the descent across the text are halves of a pixel.
HALVES = tuple(
    (16, 16, "Pillow WMF Moves East", True, em, turn, IDEOGRAPH, 3, 400, 0)
    for em in (10, 14, 18, 22)
    for turn in (0, 900, 1800, 2700)
)

# PostScript outlines at an em of one pixel, which TrueType ones are not drawn at, and of two.
ONE_PIXEL = tuple(
    (6, 16, f"Pillow WMF {family}", vertical, em, turn, text, quality, weight, 0)
    for family, vertical, em, turn, text, quality, weight in (
        ("Letters", False, 1, 0, "AKMN%AKMN", 3, 400),
        ("Hinted", False, 1, 0, "EHIdgEHId", 5, 400),
        ("Bars", False, 1, 0, "ABC012ABC", 4, 700),
        ("Upright CFF", False, 1, 0, "AB\u4e00AB\u4e00", 3, 400),
        ("Letters", False, 1, 900, "AKMN%AKMN", 3, 400),
        ("Letters", False, 1, 1800, "AKMN%", 3, 400),
        ("Hinted", False, 1, 300, "EHIdgEHId", 3, 400),
        ("Bars", False, 1, 3300, "ABC012ABC", 5, 700),
        ("Vertical Outlines", True, 1, 0, "AC\u4e00AC\u4e00", 3, 400),
        ("Vertical Outlines", True, 1, 2700, "AC\u4e00AC\u4e00", 3, 400),
        ("Vertical Outlines", True, 1, 450, "AC\u4e00AC\u4e00", 4, 400),
        ("Test", False, 1, 0, "ABAB", 3, 400),
        ("Letters", False, 2, 0, "AKMN%", 3, 400),
        ("Letters", False, 2, 900, "AKMN%", 3, 400),
        ("Hinted", False, 2, 300, "EHIdg", 3, 400),
        ("Vertical Outlines", True, 2, 300, "AC\u4e00", 5, 400),
    )
)


# PostScript outlines at a height of less than a pixel: the scales across and down of an em of one.
UNDER_A_PIXEL = tuple(
    (6, 16, f"Pillow WMF {family}", turn, text, quality, scale)
    for family, turn, text, quality, scale in (
        ("Letters", 0, "AKMN%", 3, (4, 0.75)),
        ("Letters", 0, "AKMN%", 3, (4, 0.55)),
        ("Letters", 0, "AKMN%", 3, (4, 0.45)),
        ("Letters", 0, "AKMN%", 3, (4, 0.2)),
        ("Hinted", 0, "EHIdg", 4, (4, 0.75)),
        ("Hinted", 0, "EHIdg", 4, (4, 0.55)),
        ("Hinted", 0, "EHIdg", 4, (4, 0.45)),
        ("Hinted", 0, "EHIdg", 4, (4, 0.2)),
        ("Letters", 900, "AKMN%", 3, (0.75, 4)),
        ("Letters", 900, "AKMN%", 3, (0.45, 4)),
        ("Letters", 900, "AKMN%", 3, (0.2, 4)),
        ("Letters", 1800, "AKMN%", 3, (4, 0.45)),
        ("Bars", 300, "ABC012ABC", 4, (0.75, 0.75)),
        ("Bars", 300, "ABC012ABC", 4, (0.45, 0.45)),
        ("Bars", 0, "ABC012ABC", 4, (1, 0.45)),
        ("Letters", 0, "AKMN%", 5, (4, 0.45)),
    )
)


def _under_a_pixel():
    """``UNDER_A_PIXEL``: each cell's scale is about the start of its text."""
    records = [fixed.SetBkMode(2), fixed.SetTextAlign(0)]
    for number, (x, y, family, turn, text, quality, (across, down)) in enumerate(UNDER_A_PIXEL):
        row, column = divmod(number, 4)
        left, top = 32 * column, 32 * row
        records += [
            fixed.SaveDC(),
            fixed.IntersectClipRect(left, top, left + 32, top + 32),
            *_font(1, family, -1, escapement=turn, orientation=turn, vertical=False, quality=quality),
            fixed.SetBkColor(PAPER[(row + column) % 2]),
            fixed.SetWorldTransform(across, 0, 0, down, left + x, top + y),
            ext_text_w(None, 0, 0, text, mode=ADVANCED),
            fixed.RestoreDC(-1),
            fixed.DeleteObject(1),
        ]
    return records


def _slanted(cells):
    return _clipped(
        (
            (
                x,
                y,
                _font(
                    1,
                    family,
                    -em,
                    escapement=turn,
                    orientation=turn,
                    vertical=vertical,
                    quality=quality,
                    weight=weight,
                    italic=italic,
                ),
                text,
            )
            for x, y, family, vertical, em, turn, text, quality, weight, italic in cells
        ),
        32,
    )


def _clipped(cells, side):
    """Records that draw each cell, a place and what draws there, in its own square of the page."""
    records = [fixed.SetBkMode(2), fixed.SetTextAlign(0)]
    for number, (x, y, font, text) in enumerate(cells):
        row, column = divmod(number, 128 // side)
        left, top = side * column, side * row
        records += [
            fixed.SaveDC(),
            fixed.IntersectClipRect(left, top, left + side, top + side),
            *font,
            fixed.SetBkColor(PAPER[(row + column) % 2]),
            ext_text_w(None, left + x, top + y, text),
            fixed.RestoreDC(-1),
            fixed.DeleteObject(1),
        ]
    return records


def _bold():
    return _clipped(
        (
            (x, y, _font(1, VERTICAL, -em, escapement=turn, orientation=turn, weight=700), text)
            for x, y, em, turn, text in BOLD
        ),
        64,
    )


def _pieces():
    return _clipped(
        (
            (
                x,
                y,
                _font(1, family, -em, escapement=turn, orientation=turn, vertical=vertical, weight=(*weight, 400)[0]),
                text,
            )
            for x, y, family, vertical, em, turn, text, *weight in PIECES
        ),
        32,
    )


def _placed(places):
    records = []
    for number, (x, y, family, height, angle, text) in enumerate(places):
        records += [
            *_font(1, family, -height, escapement=angle, orientation=angle),
            # The paper behind PostScript glyphs off the axes is not known to the pixel.
            fixed.SetBkMode(1 if angle % 900 else 2),
            fixed.SetTextAlign(BASELINE if angle % 900 else 0),
            fixed.SetBkColor(PAPER[number % 2]),
            ext_text_w(None, x, y, text),
            fixed.SelectObject(0x8000000D),
            fixed.DeleteObject(1),
        ]
    return records


def emf_cases():
    sheets = {
        "styles": _styles(),
        "oblique": _oblique(),
        "characters": _characters(CHARACTERS),
        "symbols": _characters(SYMBOLS, ETO_IGNORELANGUAGE),
        "outlines": _outlines(),
        "places": _placed(PLACES),
        "boxes": _placed(BOXED),
        "bold": _bold(),
        "pieces": _pieces(),
        "slanted": _slanted(SLANTED),
        "slanted-italic": _slanted(SLANTED_ITALIC),
        "slanted-samples": _slanted(SLANTED_SAMPLES),
        "slanted-ties": _slanted(SLANTED_TIES),
        "slanted-curves": _slanted(CURVES),
        "slanted-blank": _slanted(BLANK),
        "slanted-bold": _slanted(SMALL_BOLD),
        "signs": _slanted(SIGNS),
        "heights": _slanted(HEIGHTS),
        "halves": _slanted(HALVES),
        "one-pixel": _slanted(ONE_PIXEL),
        "under-a-pixel": _under_a_pixel(),
    }
    for name, records in sheets.items():
        yield f"emf-vertical-{name}", Metafile.build(records, frame=FRAME)


# Two characters of two bytes and one of one, and a kana of one byte before a letter.
MIXED, KANA = "\u4e00\u3042A".encode("cp932"), b"\xb1A"
# The place, escapement, charset, text and advances of each run, whether it is underlined, and its page's scale.
BYTES = (
    (1, 1, 0, 128, MIXED, (), 0, (1, 1)),
    (56, 1, 0, 128, KANA, (), 0, (1, 1)),
    (90, 1, 0, 0, b"AA", (), 1, (1, 1)),
    (1, 25, 0, 128, MIXED, (10, 9, 13, 5, 12), 0, (1, 1)),
    (56, 25, 0, 128, MIXED, (), 1, (1, 1)),
    (24, 50, 2700, 128, MIXED, (), 0, (1, 1)),
    (48, 50, 2700, 128, MIXED, (10, 9, 13, 5, 12), 0, (1, 1)),
    (72, 50, 2700, 128, MIXED, (), 1, (1, 1)),
    (80, 98, 900, 128, MIXED, (), 0, (1, 1)),
    (105, 98, 2700, 128, MIXED, (), 0, (1, -1)),
    (1, 102, 0, 128, MIXED, (), 0, (2, 1)),
)

# The family, height and angle of a glyph on paper. The scale of the font puts one of its edges, its advance or its
# paper on another pixel than the glyph's em would, or the paper goes as far as the glyph's bitmap does off the axes.
PAPERED = (
    (VERTICAL, 25, 0, IDEOGRAPH),
    (VERTICAL, 25, 900, COMMA),
    (VERTICAL, -25, 0, IDEOGRAPH),
    (OUTLINES, 25, 0, IDEOGRAPH),
    (OUTLINES, 25, 900, COMMA),
    (OVER, 25, 2700, COMMA),
    (OVER, 25, 1800, IDEOGRAPH),
    (OVER, -30, 1800, IDEOGRAPH),
    (OVER_CURVED, 25, 1800, LETTER),
    (OVER_CURVED, -30, 0, IDEOGRAPH),
    (INSIDE, 25, 2700, IDEOGRAPH),
    (BARE, 20, 300, IDEOGRAPH),
    (BARE, 20, 2100, IDEOGRAPH),
)
# Where in its cell each begins.
BEGIN = (
    *((4, 2), (1, 28), (5, 3), (4, 3), (2, 24), (30, 7), (27, 29), (28, 31)),
    *((28, 28), (2, 1), (28, 3), (1, 12), (30, 18)),
)


def _papered():
    r = Recorder()
    r.set_map_mode(8)
    r.set_window_extent(128, 128)
    r.set_viewport_extent(128, 128)
    r.set_background_mode(2)
    for number, ((x, y), (family, height, angle, text)) in enumerate(zip(BEGIN, PAPERED, strict=True)):
        row, column = divmod(number, 4)
        font = Font(
            height=-height,
            escapement=angle,
            orientation=angle,
            weight=400,
            charset=128,
            quality=3,
            face_name=f"@{family}".encode().ljust(32, b"\0"),
        )
        r.select_object(r.create_font(font))
        r.set_background_color(PAPER[(row + column) % 2])
        r.text_out(32 * column + x, 32 * row + y, text.encode("cp932"))
    return r


def wmf_cases():
    yield "text-vertical-papered", _papered()
    r = Recorder()
    r.set_map_mode(8)
    r.set_window_extent(128, 128)
    r.set_background_mode(2)
    for number, (x, y, escapement, charset, text, advances, underline, scale) in enumerate(BYTES):
        r.set_viewport_extent(*(128 * value for value in scale))
        r.set_viewport_origin(x, y)
        font = Font(
            height=-20,
            escapement=escapement,
            orientation=escapement,
            weight=400,
            underline=underline,
            charset=charset,
            quality=3,
            face_name=f"@{VERTICAL}".encode().ljust(32, b"\0"),
        )
        r.select_object(r.create_font(font))
        r.set_background_color(PAPER[number % 2])
        if advances:
            r.ext_text_out(0, 0, text, advances=advances)
        else:
            r.text_out(0, 0, text)
    yield "text-vertical-faces", r
