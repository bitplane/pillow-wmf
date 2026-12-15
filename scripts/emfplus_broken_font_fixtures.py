"""An EMF+ sheet of text in faces of test/fonts/broken that FreeType does not scale, hint or read, drawn by GDI+.

Each face's A and B are boxes (see broken_fonts.py). The reference workflow
installs the faces for GDI+ as it does the other test fonts. The faces with
strikes are drawn at sizes without a strike.
"""

import sys
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from broken_fonts import BROKEN, CLIPS
from emfplus_fixtures import picture
from emfplus_string_fixtures import StringSheet
from emfplus_text_fixtures import ADVANCE, FITTED, UNFITTED

INTACT, FPGM, PREP, DAMAGED, STRIKES, DRAWN, NOTDEF = (
    BROKEN[name][0]
    for name in (
        "intact.ttf",
        "fpgm-fault.ttf",
        "prep-fault.ttf",
        "damaged-glyph.ttf",
        "strikes.ttf",
        "strikes-drawn.ttf",
        "notdef-only.ttf",
    )
)
# Glyphs A, .notdef, B and .notdef, whose boxes show where the empty A and B end.
NOTDEFS = (2, 0, 3, 0)
# Rows of DrawDriverString at x 4 and of DrawString at x 66, at an em of 10 pixels: family, hint and text of each.
ROWS = (
    ((INTACT, FITTED, "ABBA"), (INTACT, FITTED, "ABBA")),
    ((FPGM, FITTED, "ABBA"), (FPGM, FITTED, "ABBA")),
    ((FPGM, UNFITTED, "ABBA"), (FPGM, UNFITTED, "ABBA")),
    ((PREP, FITTED, "ABBA"), (PREP, FITTED, "ABBA")),
    ((DAMAGED, FITTED, "ABA"), (DAMAGED, FITTED, "ABA")),
    ((DAMAGED, FITTED, "AA"), (DAMAGED, FITTED, "AA")),
    ((DAMAGED, UNFITTED, "ABA"), (DAMAGED, UNFITTED, "AA")),
    ((STRIKES, FITTED, NOTDEFS), (DRAWN, FITTED, "ABA")),
    ((NOTDEF, UNFITTED, NOTDEFS), (DRAWN, UNFITTED, "ABA")),
)


def broken_fonts(sheet):
    """Baselines 14 pixels apart from 12."""
    for row, (driver, string) in enumerate(ROWS):
        y = 12 + 14 * row
        family, hint, text = driver
        sheet.hint(hint)
        options = {} if isinstance(text, str) else {"options": ADVANCE}
        sheet.text(text, (4, y), 10.0, family=family, **options)
        family, hint, text = string
        sheet.hint(hint)
        # The line's ascent, 8 pixels, puts its baseline on the driver string's.
        sheet.string(text, (66, y - 8, 60, 12), 10.0, corners=False, family=family)


def clips(sheet):
    """EABCD in each face of CLIPS, a row each 18 pixels apart, at an em of 16 pixels: fitted from x 6 and unfitted
    from x 70."""
    for row, (family, _) in enumerate(CLIPS.values()):
        for x, hint in ((6, FITTED), (70, UNFITTED)):
            sheet.hint(hint)
            sheet.text("EABCD", (x, 15 + 18 * row), 16.0, family=family)


def cases():
    sheet = StringSheet()
    broken_fonts(sheet)
    yield "emfplus-text-broken-fonts", picture(sheet)
    sheet = StringSheet()
    clips(sheet)
    yield "emfplus-text-broken-clips", picture(sheet)
