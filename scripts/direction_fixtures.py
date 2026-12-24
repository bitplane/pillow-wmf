"""Simulated bold of ``test/fonts/direction.ttf`` and ``direction.otf``, whose letters' contours run either way round.

At 60 pixels to the em bold is 2 pixels wider and 1 higher.
"""

import struct
import sys
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from composite_fixtures import EQUAL, NONANTIALIASED, SQUARE, ink
from direction_font import (
    CHARACTERS,
    CURVED_CHARACTERS,
    CURVED_TRUETYPE_FAMILY,
    POSTSCRIPT_FAMILY,
    TRUETYPE_FAMILY,
)
from emf_feature_fixtures import ext_text_w
from emfplus_fixtures import picture
from emfplus_text_fixtures import BOLD, CLEAR, FITTED, UNFITTED, Sheet

from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.emf.objects import LogFont
from pillow_wmf.emfplus.constants import TextRenderingHint

FAMILIES = TRUETYPE_FAMILY, POSTSCRIPT_FAMILY
BLACK_BRUSH = 0x80000004
GRAY_FITTED = TextRenderingHint.ANTIALIAS_GRID_FIT


def font(slot, family, height, *, weight=700, italic=0, escapement=0, quality=NONANTIALIASED):
    face = family.encode("utf-16-le").ljust(64, b"\0")
    logfont = LogFont(height=-height, escapement=escapement, orientation=escapement, weight=weight, italic=italic,
                      quality=quality, face_name=face)  # fmt: skip
    extension = bytes(256) + struct.pack("<II", 0x08007664, 0)
    return [variable.ExtCreateFontIndirectW(slot, logfont, extension), fixed.SelectObject(slot)]


def text(x, y, letters):
    return ext_text_w(None, x, y, letters, mode=1, scales=EQUAL)


def rows(letters, count):
    return [letters[at : at + count] for at in range(0, len(letters), count)]


def turned():
    records, y = [], 16
    for slot, (height, count, step) in enumerate(((60, 7, 14), (40, 10, 11)), 1):
        records += font(slot, TRUETYPE_FAMILY, height, escapement=100)
        for letters in rows(CHARACTERS, count):
            y += step
            records.append(text(2, y, letters))
    return ink(*records)


def curves():
    """Curved holes and holes that touch the edge around them or stick out, which runs of the letters show."""
    records, y = [], 12
    for slot, (height, count, step) in enumerate(((60, 7, 14), (40, 10, 11)), 1):
        records += font(slot, CURVED_TRUETYPE_FAMILY, height, escapement=30)
        for letters in rows(CURVED_CHARACTERS[10:] if height == 60 else CURVED_CHARACTERS, count):
            y += step
            records.append(text(2, y, letters))
    return ink(*records)


def paths():
    """GDI doesn't simulate bold for PostScript text in a path. Its letters are placed one by one."""
    records, y = [fixed.SelectObject(BLACK_BRUSH)], 0

    def filled(*drawn):
        return fixed.BeginPath(), *drawn, fixed.EndPath(), fixed.FillPath(0, 0, 127, 127)

    for slot, (height, count, step) in enumerate(((60, 7, 14), (40, 10, 11)), 1):
        records += font(slot, TRUETYPE_FAMILY, height)
        for letters in rows(CHARACTERS, count):
            y += step
            records += filled(text(2, y, letters))
    records += font(3, POSTSCRIPT_FAMILY, 60)
    records += filled(*(text(2 + 17 * at, y + 16, letter) for at, letter in enumerate(CHARACTERS[:7])))
    return ink(*records)


def emfplus_bilevel():
    sheet, y = Sheet(), 0
    for hint, letters in ((FITTED, CHARACTERS), (UNFITTED, CHARACTERS[:7] + CHARACTERS[10:])):
        sheet.hint(hint)
        for row in rows(letters, 7):
            y += 14
            sheet.text(row, (1, y), 60.0, family=TRUETYPE_FAMILY, style=BOLD)
    # Text too large for ClearType is filled as paths.
    sheet.hint(CLEAR)
    sheet.text("bdeg", (1, 127), 90.0, family=TRUETYPE_FAMILY, style=BOLD)
    return picture(sheet)


def cases():
    sheets = {"turned": turned, "path": paths, "curves": curves}
    for name, records in sheets.items():
        yield f"emf-direction-{name}", Metafile.build(records(), frame=(0, 0, 3200, 3200), device=SQUARE)
    yield "emfplus-direction", emfplus_bilevel()
