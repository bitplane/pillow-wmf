"""Text for what nobody had asked Windows: replaced and low letters of vertical fonts, and mirrored parts of letters.

At the top are ideographs of a variable font for vertical text whose tables disagree about their heights. Below them
are letters whose parts are mirrored: level at two sizes, and turned. At the lower left is a font whose cell is lower
than its em, on its paper, level and in vertical text.
"""

import sys
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

import parts_font
from composite_fixtures import SQUARE, ink
from moves_fixtures import BLACK, BOLD, CLEAR, GRAY, Sheet
from vertical_axis_font import FAMILY as AXIS
from vertical_font import BACK, CODED, LISTED, LOW_CELL

from pillow_wmf.emf import Metafile, fixed

OPAQUE, TRANSPARENT = 2, 1
PAPER = 0xE0E0E0
MIRRORED = "GHBC"


def questions():
    sheet = Sheet()
    sheet.records += fixed.SetBkMode(OPAQUE), fixed.SetBkColor(PAPER)
    for x, style in ((4, {}), (66, BOLD)):
        sheet.cell(x, 50, BLACK, face=f"@{AXIS}", height=20, run="\u4e00\u4e00", **style)
    for y, face in ((98, LOW_CELL), (122, f"@{LOW_CELL}")):
        sheet.cell(2, y, BLACK, face=face, height=20, run="A")
    sheet.records.append(fixed.SetBkMode(TRANSPARENT))
    font = parts_font.FAMILY
    sheet.cell(2, 74, BLACK, face=font, height=20, run=MIRRORED[:3])
    sheet.cell(50, 74, BLACK, face=font, height=27, run=MIRRORED[:3])
    for x, quality in ((50, BLACK), (80, GRAY), (110, CLEAR)):
        sheet.cell(x, 124, quality, 900, face=font, height=20, run=MIRRORED[:2])
    sheet.cell(98, 88, BLACK, 300, face=font, height=20, run=MIRRORED[:2])
    return Metafile.build(ink(*sheet.records), frame=(0, 0, 3200, 3200), device=SQUARE)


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
    yield "emf-text-vertical-questions", questions()
    for face in (BACK, LISTED, CODED):
        yield f"emf-text-vertical-{face.split()[-1].lower()}", replaced(face)
