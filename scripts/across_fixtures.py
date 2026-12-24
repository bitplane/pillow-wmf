"""Text in ``test/fonts/across*.ttf``, whose letters show in numbers what instructions do across in ClearType text.

At the top are two rows each of ordinary ClearType text, of text with widths of
its own, of text in the font that asks for the native mode and in the one
without smoothing down the rows. Below them is the same, turned a quarter.
"""

import sys
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from across_font import FACES
from composite_fixtures import CLEARTYPE, SQUARE, ink
from moves_fixtures import NATURAL, Sheet

from pillow_wmf.emf import Metafile

PLAIN, NATIVE, ROW = FACES.values()
KINDS = (PLAIN, CLEARTYPE), (PLAIN, NATURAL), (NATIVE, CLEARTYPE), (ROW, CLEARTYPE)
# Rows of letters, each letter where it starts; those that move their own ends are followed by one that shows it.
ROWS = {"A": 0, "B": 32, "C": 64, "D": 96}, {"E": 0, "F": 33, "G": 58, "H": 72, "WI": 100, "XI": 114}
COLUMNS = {"A": 0, "B": 33}, {"C": 0, "D": 33}, {"E": 0, "F": 33}, {"G": 0, "H": 13, "WI": 38, "XI": 51}
MORE_ROWS = {"J": 0, "K": 32, "L": 64, "M": 96}, {"N": 0, "O": 33, "P": 66}
MORE_COLUMNS = {"J": 0, "K": 33}, {"L": 0, "M": 33}, {"N": 0, "O": 33}, {"P": 0}


def across(rows, columns):
    sheet = Sheet()
    for i, (face, quality) in enumerate(KINDS):
        for j, letters in enumerate(rows):
            for run, x in letters.items():
                sheet.cell(x, 7 + 7 * (2 * i + j), quality, face=face, run=run)
        for j, letters in enumerate(columns):
            for run, up in letters.items():
                sheet.cell(7 + 8 * (4 * i + j), 127 - up, quality, 900, face=face, run=run)
    return ink(*sheet.records)


def cases():
    for name, *letters in (("across", ROWS, COLUMNS), ("across-more", MORE_ROWS, MORE_COLUMNS)):
        yield f"emf-text-{name}", Metafile.build(across(*letters), frame=(0, 0, 3200, 3200), device=SQUARE)
