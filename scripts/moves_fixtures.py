"""Text in ``test/fonts/moves*.ttf``, whose letters show whether and how GDI runs the instructions of turned text.

Every cell has an M and an S. At the top those of text going up or down, then
ideographs in a face for vertical text, then text along the rows, and last text
off the axes.
"""

import sys
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

import struct
from math import cos, radians, sin

from composite_fixtures import ANTIALIASED, CLEARTYPE, GM_ADVANCED, NONANTIALIASED, SQUARE, ink, text
from moves_font import FACES

from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.emf.objects import LogFont

PLAIN, NATIVE, EAST = FACES.values()
BLACK, GRAY, CLEAR = NONANTIALIASED, ANTIALIASED, CLEARTYPE
NATURAL = 6  # ClearType with widths of its own.
UPRIGHT = (1.0, 0.0, 0.0, 1.0)
MIRRORED = (-1.0, 0.0, 0.0, 1.0)


def turned(degrees, across=1.0, up=1.0):
    """A world transform that scales text and then turns it anticlockwise."""
    c, s = cos(radians(degrees)), sin(radians(degrees))
    return tuple(round(value, 6) for value in (across * c, -across * s, up * s, up * c))


class Sheet:
    def __init__(self):
        self.records, self.slot = [], 0

    def cell(self, x, y, quality, turn=0, *, world=None, face=PLAIN, height=16, run="MS", **style):
        self.slot += 1
        logfont = LogFont(
            height=-height,
            escapement=turn,
            orientation=turn,
            quality=quality,
            face_name=face.encode("utf-16-le").ljust(64, b"\0"),
            **{"weight": 400, **style},
        )
        extension = bytes(256) + struct.pack("<II", 0x08007664, 0)
        self.records += variable.ExtCreateFontIndirectW(self.slot, logfont, extension), fixed.SelectObject(self.slot)
        if world is None:
            self.records.append(text(x, y, run))
        else:
            self.records += (
                fixed.SetWorldTransform(*world, float(x), float(y)),
                text(0, 0, run, mode=GM_ADVANCED),
                fixed.SetWorldTransform(*UPRIGHT, 0.0, 0.0),
            )
        self.records.append(fixed.DeleteObject(self.slot))


BOLD, ITALIC, BOTH = {"weight": 700}, {"italic": 1}, {"weight": 700, "italic": 1}


# Of text going up or down, 8 pixels each: the quality, the turn in tenths of a degree, and more.
UP = (
    *((quality, 900, {}) for quality in (BLACK, GRAY, CLEAR)),
    (GRAY, 2700, {}),
    (CLEAR, 0, {"world": turned(270)}),
    (BLACK, 900, BOLD),
    (CLEAR, 900, BOLD),
    (GRAY, 900, ITALIC),
    (CLEAR, 900, ITALIC),
    # Widths apart from heights, by the font and by the transform, and an em of no whole pixels.
    (CLEAR, 900, {"width": 8}),
    (BLACK, 0, {"world": turned(90, 1.0, 1.2)}),
    (CLEAR, 0, {"world": turned(90, 0.9, 0.9)}),
    (CLEAR, 900, {"face": NATIVE}),
    (CLEAR, 900, {"face": EAST}),
    (NATURAL, 900, {}),
    (CLEAR, 900, {"world": MIRRORED}),
)
SIDEWAYS = (BLACK, 0), (GRAY, 0), (CLEAR, 0), (CLEAR, 1800)
SLANTED = (1.0, 0.0, 0.5, 1.0)
ALONG = (
    *((quality, 0, {}) for quality in (BLACK, GRAY, CLEAR, NATURAL)),
    *((CLEAR, turn, {"face": face}) for turn in (0, 1800) for face in (NATIVE, EAST)),
    *((quality, 1800, {}) for quality in (GRAY, CLEAR, NATURAL)),
    (CLEAR, 0, {"world": MIRRORED}),
    *((quality, 0, {"world": SLANTED}) for quality in (BLACK, GRAY, CLEAR)),
    (CLEAR, 0, {"world": (1.0, 0.0, 0.0, -1.0)}),
)
# In columns of three.
OFF = (
    *((quality, 300, {}) for quality in (BLACK, GRAY, CLEAR)),
    *((quality, 450, {}) for quality in (BLACK, CLEAR)),
    (CLEAR, 300, {"face": EAST}),
    (BLACK, 300, BOLD),
    (CLEAR, 300, BOTH),
    (BLACK, 300, {"width": 8}),
    (CLEAR, 0, {"world": turned(30)}),
    (CLEAR, 300, {"face": NATIVE}),
    (CLEAR, 300, {"width": 8}),
)


def turns():
    sheet = Sheet()
    for i, (quality, turn, more) in enumerate(UP):
        down = turn == 2700 or more.get("world") == turned(270)
        right = down or more.get("world") == MIRRORED
        sheet.cell(7 + 8 * i - 5 * right, 30 - 28 * down, quality, turn, **more)
    for i, (quality, turn) in enumerate(SIDEWAYS):
        back = turn == 1800
        sheet.cell(32 * i + 32 * back, 46 - 6 * back, quality, turn, face=f"@{EAST}", run="\u4e00\u4e01")
    for i, (quality, turn, more) in enumerate(ALONG):
        x, y = 32 * (i % 4), 55 + 7 * (i // 4)
        a, _, _, d = more.get("world", UPRIGHT)
        sheet.cell(x + 28 * (turn == 1800 or a < 0), y - 5 * (turn == 1800 or d < 0), quality, turn, **more)
    for i, (quality, turn, more) in enumerate(OFF):
        sheet.cell(4 + 32 * (i // 3), 107 + 9 * (i % 3), quality, turn, **more)
    return ink(*sheet.records)


def cases():
    yield "emf-text-moves-turns", Metafile.build(turns(), frame=(0, 0, 3200, 3200), device=SQUARE)
