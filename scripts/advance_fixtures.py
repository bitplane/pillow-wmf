"""Text in ``test/fonts/advance*.ttf``, whose letters show where ClearType's instructions put their end.

Every letter is followed by one that shows its advance. At the top is ordinary
text, then text in the font that asks for the native mode, and with widths of
its own. Below it is simulated bold, first at the same size, then at others.
The last row is bold and italic, and the column at the right bold and turned.
"""

import sys
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from advance_font import FACES, characters
from composite_fixtures import CLEARTYPE, SQUARE, ink
from moves_fixtures import BOLD, BOTH, NATURAL, Sheet

from pillow_wmf.emf import Metafile

PLAIN, NATIVE = FACES.values()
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


def advances():
    sheet = Sheet()
    for row, (face, quality, ppem, letters, style) in enumerate(ROWS):
        for i, letter in enumerate(letters):
            run = characters(letter + "I", ppem)
            sheet.cell(12 * i, 6 + 7 * row, quality, face=face, height=ppem, run=run, **style)
    for i, letter in enumerate(SOME):
        sheet.cell(127, 127 - 12 * i, CLEARTYPE, 900, face=PLAIN, run=characters(letter + "I", 16), **BOLD)
    return ink(*sheet.records)


def cases():
    yield "emf-text-advances", Metafile.build(advances(), frame=(0, 0, 3200, 3200), device=SQUARE)
