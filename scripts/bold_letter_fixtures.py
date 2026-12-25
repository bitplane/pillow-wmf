"""Letters of Liberation Sans, whose instructions fit them to the pixels, in simulated bold and small.

``small`` draws without smoothing: a row to a size, upright and then slanted. ``turned`` has quarter and half turns.
``large`` is above 50 pixels per em, where bold is thicker than a pixel and its letters are a little smaller.
``gray`` is smoothed. Its records' scales differ a little, which turns the instructions off, and at these sizes the
lowest points of round letters are halfway between two 64ths of a pixel.
"""

import sys
from dataclasses import replace
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from composite_fixtures import EQUAL, SQUARE, ink
from emf_feature_fixtures import TEXT_SCALES
from moves_fixtures import BLACK, BOLD, BOTH, CLEAR, GRAY, ITALIC, Sheet

from pillow_wmf.emf import Metafile, text

SANS = "Liberation Sans"
# Pixels per em and the letters upright, slanted, and slanted without bold.
SMALL = (
    (8, ")@GJ]q", "hg]", 'W"|'),
    (9, ')hn"', "^L]", "L%"),
    (10, "wm]a", "W#", "|["),
    (11, '"W]', "|g", '|"'),
    (12, "S,W", "a@", "2"),
    (13, "a,h", "%", "%"),
)


def sheet(cells, *, scales=EQUAL):
    drawn = Sheet()
    for x, y, em, quality, run, turn, style in cells:
        drawn.cell(x, y, quality, turn, face=SANS, height=em, run=run, **style)
    records = [
        replace(record, ex_scale=scales[0], ey_scale=scales[1]) if isinstance(record, text.ExtTextOutW) else record
        for record in drawn.records
    ]
    return Metafile.build(ink(*records), frame=(0, 0, 3200, 3200), device=SQUARE)


def small():
    for row, (em, *runs) in enumerate(SMALL):
        y = 14 + 19 * row
        for x, run, style in zip((3, 60, 98), runs, (BOLD, BOTH, ITALIC), strict=True):
            yield x, y, em, BLACK, run, 0, style
    yield 3, 124, 11, BLACK, '"Hi:', 0, {}


def turned():
    for column, (em, run) in enumerate(((8, "@G]h"), (9, "%An"), (10, "VW,"), (13, "ah"))):
        yield 12 + 15 * column, 40, em, BLACK, run, 900, BOLD
        yield 66 + 15 * column, 5, em, BLACK, run, 2700, BOLD
        yield 60, 62 + 18 * column, em, BLACK, run, 1800, BOLD
        yield 80 + 12 * column, 80, em, BLACK, run, 900, BOTH
        yield 78 + 12 * column, 90, em, BLACK, run, 2700, BOTH


def large():
    yield 2, 42, 51, BLACK, "a", 0, BOLD
    yield 36, 42, 52, BLACK, "g", 0, BOTH
    yield 70, 48, 60, BLACK, "S", 0, BOLD
    yield 4, 122, 75, BLACK, "R", 0, BOLD
    yield 64, 122, 101, BLACK, "e", 0, BOTH


def clear(cells):
    for x, y, em, run in cells:
        yield x, y, em, CLEAR, run, 0, BOLD


# ClearType above 50 pixels per em, where the instructions fit letters to an advance that is a little shorter.
CLEAR_LARGE = (2, 68, 125, "e"), (74, 68, 90, "a"), (2, 122, 70, "e"), (44, 122, 60, "a"), (80, 122, 80, "r")
CLEAR_LARGER = (2, 60, 110, "a"), (66, 60, 100, "e"), (2, 118, 66, "m"), (62, 118, 55, "e"), (96, 118, 51, "n")


def gray():
    yield 3, 17, 20, GRAY, "0358CSacdeq", 0, {}
    yield 3, 38, 20, GRAY, "689GJbcdpu", 0, BOLD
    yield 3, 59, 20, GRAY, "035Oabcdeop", 0, ITALIC
    yield 3, 87, 28, GRAY, "38Sceop", 0, {}
    yield 3, 121, 36, GRAY, "69Gsu", 0, {}


def cases():
    yield "emf-text-bold-sans-small", sheet(small())
    yield "emf-text-bold-sans-turned", sheet(turned())
    yield "emf-text-bold-sans-large", sheet(large())
    yield "emf-text-bold-sans-clear-1", sheet(clear(CLEAR_LARGE))
    yield "emf-text-bold-sans-clear-2", sheet(clear(CLEAR_LARGER))
    yield "emf-text-gray-sans", sheet(gray(), scales=TEXT_SCALES)
