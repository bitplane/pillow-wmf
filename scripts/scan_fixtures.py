"""Letters of ``test/fonts/scan.ttf``, whose edges, corners and tips lie on the centres of pixels, at 16 pixels to the em.

They show which pixels a scan takes where contours meet, cross or run along such a centre, level and turned.
"""

import sys
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from composite_fixtures import ANTIALIASED, CLEARTYPE, NONANTIALIASED, SQUARE, ink
from direction_font import TRUETYPE_FAMILY
from emfplus_fixtures import picture
from emfplus_text_fixtures import BOLD, FITTED, UNFITTED
from emfplus_text_fixtures import CLEAR as SMOOTH
from emfplus_text_fixtures import Sheet as PlusSheet
from moves_fixtures import MIRRORED, Sheet
from scan_font import FAMILY, LETTERS

from pillow_wmf.emf import Metafile

ROWS = "".join(LETTERS)[:11], "".join(LETTERS)[11:]
BLACK, GRAY, CLEAR = NONANTIALIASED, ANTIALIASED, CLEARTYPE


def level():
    sheet, y = Sheet(), 10
    for quality in (BLACK, GRAY, CLEAR):
        for row in ROWS:
            sheet.cell(3, y, quality, face=FAMILY, run=row)
            y += 10
    for quality in (BLACK, GRAY):
        sheet.cell(3, y - 3, quality, face=FAMILY, run="".join(ROWS), height=8)
        y += 6
    for row in ROWS:
        sheet.cell(125, y - 9, BLACK, 1800, face=FAMILY, run=row)
        y += 10
    for row in ROWS:
        sheet.cell(125, y, BLACK, face=FAMILY, run=row, world=MIRRORED)
        y += 10
    return ink(*sheet.records)


def turned():
    sheet, x = Sheet(), 10
    for quality in (BLACK, GRAY, CLEAR):
        for row in ROWS:
            sheet.cell(x, 125, quality, 900, face=FAMILY, run=row)
            x += 10
    for quality in (BLACK, GRAY):
        sheet.cell(x - 3, 125, quality, 900, face=FAMILY, run="".join(ROWS), height=8)
        x += 6
    for quality in (BLACK, GRAY):
        for row in ROWS:
            sheet.cell(x - 9, 3, quality, 2700, face=FAMILY, run=row)
            x += 10
    return ink(*sheet.records)


def emfplus():
    sheet, y = PlusSheet(), 0
    for hint, sizes in ((FITTED, (16, 24, 8)), (UNFITTED, (16, 8))):
        sheet.hint(hint)
        for size in sizes:
            for row in ROWS if size > 8 else ("".join(ROWS),):
                y += size * 5 // 8 + 1
                sheet.text(row[: 180 // size], (3, y - 1), float(size), family=FAMILY)
    # Bold letters whose holes have edges along the centres of pixels, some with contours the other way round.
    for x, hint, letters in ((1, UNFITTED, "cdw"), (77, SMOOTH, "dw")):
        sheet.hint(hint)
        sheet.text(letters, (x, 126), 90.0, family=TRUETYPE_FAMILY, style=BOLD)
    return picture(sheet)


def cases():
    for name, records in (("", level), ("-turned", turned)):
        yield f"emf-text-scan{name}", Metafile.build(records(), frame=(0, 0, 3200, 3200), device=SQUARE)
    yield "emfplus-text-scan", emfplus()
