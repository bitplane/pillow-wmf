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
        for run in (SCALED, LENDING[: 160 // ppem])
    ]
    for quality, ppem, run, style in (*rows, *OTHERS):
        sheet.cell(0, y, quality, face=family, height=ppem, run=run, **style)
        y += 8
    # Up the right side and up the bottom of the sheet.
    sheet.cell(127, 127, CLEARTYPE, 900, face=family, run=SCALED)
    for i, start in enumerate(range(0, len(LENDING), 4)):
        sheet.cell(8 + 8 * i, 127, CLEARTYPE, 900, face=family, run=LENDING[start : start + 4])
    return ink(*sheet.records)


def turned():
    """The scaled parts of both fonts off the level. The larger and the slanted rows leave letters out."""
    sheet, x = Sheet(), 10
    for quality, ppem, turn in ((ANTIALIASED, 20, 900), (NONANTIALIASED, 16, 900), (ANTIALIASED, 28, 2700)):
        for family in (FAMILY, HINTED_FAMILY):
            run = SCALED if ppem < 28 else SCALED[2:]
            sheet.cell(x - 8 if turn == 2700 else x, 0 if turn == 2700 else 127, quality, turn, face=family,
                       height=ppem, run=run)  # fmt: skip
            x += ppem * 5 // 8
    y = 40
    for quality, ppem in ((NONANTIALIASED, 16), (NONANTIALIASED, 20), (ANTIALIASED, 20)):
        for family in (FAMILY, HINTED_FAMILY):
            sheet.cell(x - 3, y, quality, 300, face=family, height=ppem, run=SCALED[-4:])
            y += ppem - 1
    return ink(*sheet.records)


def cases():
    for name, family in (("parts", FAMILY), ("parts-hinted", HINTED_FAMILY)):
        yield f"emf-text-{name}", Metafile.build(parts(family), frame=(0, 0, 3200, 3200), device=SQUARE)
    yield "emf-text-parts-turned", Metafile.build(turned(), frame=(0, 0, 3200, 3200), device=SQUARE)
