"""Text in ``test/fonts/advance*.ttf``, whose letters show where ClearType's instructions put their end.

Every letter is followed by one that shows its advance. At the top is ordinary
text, then text in the font that asks for the native mode, and with widths of
its own. Below it is simulated bold, first at the same size, then at others.
The last row is bold and italic, and the column at the right bold and turned.

The second sheet has the fonts that say that instructions change advances.
"""

import sys
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from advance_font import FACES, FEW, FEW_SIZES, SAYING, characters
from composite_fixtures import CLEARTYPE, SQUARE, ink
from moves_fixtures import BOLD, BOTH, NATURAL, Sheet

from pillow_wmf.emf import Metafile

PLAIN, NATIVE, FLAGGED, FLAGGED_NATIVE, WIDTHS, SIZED = FACES.values()
FIRST, SECOND, SOME = "abcdefghij", "klRCGHDKNP", "abdefiRCHP"
ROWS = (
    *((face, CLEARTYPE, 16, letters, {}) for face in (PLAIN, NATIVE) for letters in (FIRST, SECOND)),
    (PLAIN, NATURAL, 16, FIRST, {}),
    *(
        (face, CLEARTYPE, ppem, letters, BOLD)
        for face, ppem in ((PLAIN, 16), (NATIVE, 16), (PLAIN, 11))
        for letters in (FIRST, SECOND)
    ),
    *((PLAIN, CLEARTYPE, ppem, SOME, BOLD) for ppem in (8, 24, 48)),
    (NATIVE, CLEARTYPE, 11, SOME, BOLD),
    (PLAIN, NATURAL, 16, SOME, BOLD),
    (PLAIN, CLEARTYPE, 16, SOME, BOTH),
)


ENDS, REST, TURNED = "abcdefghi", "jklRHDKNP", "abdefiCHP"
FLAGGED_ROWS = (
    *((FLAGGED, CLEARTYPE, 16, letters, {}) for letters in (ENDS, REST)),
    *((FLAGGED, CLEARTYPE, ppem, ENDS, {}) for ppem in (8, 11, 24)),
    *((FLAGGED_NATIVE, CLEARTYPE, 16, letters, {}) for letters in (ENDS, REST)),
    *((face, CLEARTYPE, 16, ENDS, {}) for face in (WIDTHS, SIZED)),
    (FLAGGED, NATURAL, 16, ENDS, {}),
    *((FLAGGED, CLEARTYPE, 16, letters, BOLD) for letters in (ENDS, REST)),
    *((FLAGGED, CLEARTYPE, ppem, ENDS, BOLD) for ppem in (8, 11)),
    *((face, CLEARTYPE, 16, ENDS, BOLD) for face in (FLAGGED_NATIVE, WIDTHS)),
    (FLAGGED, NATURAL, 16, ENDS, BOLD),
)


SAYING_ROWS = tuple((face, CLEARTYPE, ppem, FEW, {}) for face, _ in SAYING.values() for ppem in FEW_SIZES)


def advances(rows, pitch, turned, face, **style):
    sheet = Sheet()
    for row, (face_name, quality, ppem, letters, row_style) in enumerate(rows):
        for i, letter in enumerate(letters):
            run = characters(letter + "I", ppem)
            sheet.cell(pitch * i, 6 + 7 * row, quality, face=face_name, height=ppem, run=run, **row_style)
    for i, letter in enumerate(turned):
        sheet.cell(127, 127 - pitch * i, CLEARTYPE, 900, face=face, run=characters(letter + "I", 16), **style)
    return ink(*sheet.records)


def cases():
    for name, sheet in (
        ("emf-text-advances", advances(ROWS, 12, SOME, PLAIN, **BOLD)),
        ("emf-text-advances-flagged", advances(FLAGGED_ROWS, 13, TURNED, FLAGGED)),
        ("emf-text-advances-saying", advances(SAYING_ROWS, 13, "", "")),
    ):
        yield name, Metafile.build(sheet, frame=(0, 0, 3200, 3200), device=SQUARE)
