"""Letters of Liberation Sans, whose instructions fit them to the pixels, in simulated bold and small.

``small`` draws without smoothing: a row to a size, upright and then slanted. ``turned`` has quarter and half turns.
``large`` is above 50 pixels per em, where bold is thicker than a pixel, without smoothing, and ``large-smoothed``
is gray and in ClearType.
"""

import sys
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from composite_fixtures import SQUARE, ink
from moves_fixtures import BLACK, BOLD, BOTH, CLEAR, GRAY, ITALIC, Sheet

from pillow_wmf.emf import Metafile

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


def sheet(cells):
    drawn = Sheet()
    for x, y, em, quality, run, turn, style in cells:
        drawn.cell(x, y, quality, turn, face=SANS, height=em, run=run, **style)
    return Metafile.build(ink(*drawn.records), frame=(0, 0, 3200, 3200), device=SQUARE)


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


def large_smoothed():
    yield 2, 42, 51, GRAY, "a", 0, BOLD
    yield 36, 48, 60, GRAY, "S", 0, BOTH
    yield 84, 42, 51, CLEAR, "a", 0, BOLD
    yield 4, 122, 75, CLEAR, "R", 0, BOLD
    yield 64, 122, 101, CLEAR, "e", 0, BOTH


def cases():
    yield "emf-text-bold-sans-small", sheet(small())
    yield "emf-text-bold-sans-turned", sheet(turned())
    yield "emf-text-bold-sans-large", sheet(large())
    yield "emf-text-bold-sans-large-smoothed", sheet(large_smoothed())
