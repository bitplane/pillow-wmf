"""ClearType letters with arcs so large that Windows scans them coarsely, each about the middle of its cell.

Those with ``turned`` in their name are off the axes. All show where an arc passes close to a sample.
"""

import sys
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

import curve_font
import samples_font
from composite_fixtures import CLEARTYPE, SQUARE, ink
from moves_fixtures import BOLD, BOTH, ITALIC, Sheet, turned

from pillow_wmf.emf import Metafile

# The middle of each letter in ems, from its origin on the baseline.
MIDDLES = {"O": (0.3125, 0.3125), "D": (0.28125, 0.3125)}
BLOB = (0.25, 0.2)
SANS = (0.3, 0.35)
# Letters, their pixels per em and their turns in degrees.
SMALL = (
    *(("D", 12, 8), ("O", 14, 22), ("D", 16, 33), ("O", 18, 48), ("D", 20, 73), ("O", 22, 82)),
    *(("O", 23, 98), ("D", 24, 107), ("O", 26, 118), ("D", 23, 127), ("O", 21, 143), ("D", 26, 154)),
    *(("D", 24, 172), ("O", 20, 188), ("D", 23, 199), ("O", 24, 213), ("D", 21, 222), ("D", 26, 238)),
    *(("O", 26, 251), ("D", 22, 262), ("O", 23, 277), ("D", 25, 284), ("O", 24, 296), ("D", 23, 317)),
    *(("D", 26, 45), ("O", 24, 45), ("D", 23, 135), ("O", 25, 225), ("D", 24, 315), ("O", 21, 315)),
    *(("O", 26, 326), ("D", 24, 341), ("O", 22, 349), ("D", 26, 352), ("O", 25, 7), ("D", 25, 27)),
)
LARGE = (
    *(("D", 32, 8), ("O", 36, 22), ("D", 40, 33)),
    *(("O", 44, 118), ("D", 48, 73), ("O", 52, 154)),
    *(("D", 56, 199), ("O", 60, 277), ("D", 64, 317)),
)
# With a scale across and up before the turn, or a style.
STRETCHED = (
    *(("D", 24, 12, (1.7, 0.6)), ("O", 24, 28, (1.6, 0.5)), ("D", 20, 62, (0.6, 1.8)), ("O", 24, 77, (0.5, 1.6))),
    *(("D", 28, 101, (1.5, 0.4)), ("O", 28, 152, (1.4, 0.3)), ("D", 24, 196, (0.7, 1.5)), ("O", 26, 214, (1.5, 0.7))),
    *(("D", 24, 247, ITALIC), ("O", 24, 283, ITALIC), ("D", 26, 321, ITALIC), ("O", 26, 38, ITALIC)),
    *(("D", 24, 24, BOLD), ("O", 24, 116, BOLD), ("D", 24, 204, BOTH), ("O", 24, 338, BOTH)),
)
# With arcs that Windows halves, those of D twice.
LARGEST = (("O", 100, 0), ("D", 92, 137), ("O", 94, 0, ITALIC), ("D", 98, 0))
SHAPES = (
    *(("a", 40, 0), ("b", 42, 17), ("c", 44, 45), ("d", 46, 63), ("e", 43, 0, ITALIC), ("f", 41, 90)),
    *(("g", 45, 131), ("h", 40, 0, BOTH), ("i", 42, 209), ("j", 44, 0), ("k", 46, 300), ("l", 43, 337)),
)


def middled(sheet, middle, em, degrees, letter, face, more=None):
    """A letter turned about the ``middle`` of its cell, its own being where ``MIDDLES`` has it."""
    scale, style = ((1.0, 1.0), more or {}) if more is None or isinstance(more, dict) else (more, {})
    a, b, c, d = turned(degrees, *scale)
    own = MIDDLES.get(letter, BLOB) if face != "Liberation Sans" else SANS
    across, up = (em * value for value in own)
    x, y = round(middle[0] - across * a + up * c), round(middle[1] - across * b + up * d)
    if scale == (1.0, 1.0):
        sheet.cell(x, y, CLEARTYPE, 10 * degrees, face=face, height=em, run=letter, **style)
    else:
        sheet.cell(x, y, CLEARTYPE, world=(a, b, c, d), face=face, height=em, run=letter)


def letters(cells, columns, faces=(curve_font.FAMILY,)):
    sheet, size = Sheet(), 128 / columns
    for i, (letter, em, degrees, *more) in enumerate(cells):
        middle = size * (i % columns + 0.5), size * (i // columns + 0.5)
        middled(sheet, middle, em, degrees, letter, faces[i % len(faces)], *more)
    return Metafile.build(ink(*sheet.records), frame=(0, 0, 3200, 3200), device=SQUARE)


def sans():
    """Letters with instructions, mostly of straight strokes, at small sizes: an em and a turn to a row."""
    rows = (5, 45), (6, 30), (7, 60), (8, 45), (8, 320), (10, 45), (12, 30), (13, 75)
    return letters([(letter, *row) for row in rows for letter in "-TRDcesE"], 8, ("Liberation Sans",))


def cases():
    yield "emf-text-turned-arcs", letters(SMALL, 6)
    yield "emf-text-turned-arcs-large", letters(LARGE, 3)
    yield "emf-text-turned-arcs-stretched", letters(STRETCHED, 4)
    yield "emf-text-turned-sans", sans()
    yield "emf-text-large-arcs", letters(LARGEST, 2)
    # The last face takes one row of samples a pixel.
    faces = samples_font.FACES
    yield "emf-text-large-arcs-shapes", letters(SHAPES, 4, (faces["samples.ttf"], faces["samples-row.ttf"]))
