"""Vertical text in fonts with PostScript outlines that replace letters: by a glyph before them, or after, or listed."""

import sys
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from composite_fixtures import SQUARE, ink
from moves_fixtures import BLACK, GRAY, Sheet
from vertical_font import BACK, CODED, LISTED

from pillow_wmf.emf import Metafile


def replaced(face):
    """Letters, some of them replaced, small, smoothed, large and turned. Windows may refuse such a font, which then has
    no picture."""
    sheet = Sheet()
    sheet.cell(4, 24, BLACK, face=f"@{face}", height=20, run="A\u4e00C")
    sheet.cell(76, 24, GRAY, face=f"@{face}", height=20, run="AC")
    sheet.cell(4, 64, BLACK, face=f"@{face}", height=30, run="A\u4e00C")
    sheet.cell(24, 124, BLACK, 900, face=f"@{face}", height=20, run="AC")
    sheet.cell(60, 90, BLACK, 3300, face=f"@{face}", height=20, run="AC")
    return Metafile.build(ink(*sheet.records), frame=(0, 0, 3200, 3200), device=SQUARE)


def cases():
    for face in (BACK, LISTED, CODED):
        yield f"emf-text-vertical-{face.split()[-1].lower()}", replaced(face)
