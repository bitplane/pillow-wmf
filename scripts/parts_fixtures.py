"""Text in ``test/fonts/parts*.ttf``: parts of letters that have a scale, and parts that lend their metrics.

For black and white, gray and ClearType there is a row of the scaled parts, then
one of the borrowed metrics with a post after each letter that shows its
advance. Below them is ClearType text at other sizes, with widths of its own
and in bold, and at the right it is turned.
"""

import sys
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from composite_fixtures import ANTIALIASED, CLEARTYPE, NONANTIALIASED, SQUARE, ink
from moves_fixtures import BOLD, NATURAL, Sheet
from parts_font import BORROWED, FAMILY, HINTED_FAMILY, SCALES

from pillow_wmf.emf import Metafile

SCALED = "".join(("A", *SCALES))
# Windows has one of J's bars a 64th further right in gray than its other bars and letters tell.
GRAY = SCALED[:-1]
LENDING = "".join(letter + "|" for letter in BORROWED)
OTHERS = (
    *((CLEARTYPE, ppem, SCALED, {}) for ppem in (19, 11)),
    (CLEARTYPE, 11, LENDING, {}),
    (NATURAL, 16, LENDING[:8], {}),
    (CLEARTYPE, 16, LENDING[:8], BOLD),
)


def parts(family):
    sheet, y = Sheet(), 7
    rows = [
        (quality, ppem, run, {})
        # Windows draws text of 16 pixels to the em in gray only where a font asks for it.
        for quality, ppem in ((NONANTIALIASED, 16), (ANTIALIASED, 20), (CLEARTYPE, 16))
        for run in (GRAY if quality == ANTIALIASED else SCALED, LENDING[: 160 // ppem])
    ]
    for quality, ppem, run, style in (*rows, *OTHERS):
        sheet.cell(0, y, quality, face=family, height=ppem, run=run, **style)
        y += 8
    # Up the right side and up the bottom of the sheet.
    sheet.cell(127, 127, CLEARTYPE, 900, face=family, run=SCALED)
    for i, start in enumerate(range(0, len(LENDING), 4)):
        sheet.cell(8 + 8 * i, 127, CLEARTYPE, 900, face=family, run=LENDING[start : start + 4])
    return ink(*sheet.records)


def cases():
    for name, family in (("parts", FAMILY), ("parts-hinted", HINTED_FAMILY)):
        yield f"emf-text-{name}", Metafile.build(parts(family), frame=(0, 0, 3200, 3200), device=SQUARE)
