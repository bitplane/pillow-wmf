"""Smoothed EMF+ text whose edges lie at and around the centres of the samples that GDI+ takes of a pixel.

The letters of ``samples_font.py`` have curves, and bars that end at such centres; those of ``stub_font.py`` have
strokes thinner than a sample, and programs that say how dropout control fills them. Gray text has four samples a
pixel each way, ClearType six across and one down.
"""

from math import ceil

from emfplus_fixtures import picture
from emfplus_text_fixtures import (
    BOLD,
    CHARACTERS,
    CLEAR,
    FITTED,
    ITALIC,
    SMOOTH,
    SMOOTH_FITTED,
    UNFITTED,
    Sheet,
    turn,
)
from samples_font import BLOBS, FACES
from stub_font import FAMILIES, FONT_PATH, KINDS, LETTERS, SIZED_PATH, SMART_PATH, TURNS_OFF, TURNS_ON

# Only the last asks for gray smoothing where letters are fitted to the grid.
PLAIN, STILL, MOVED, ROW = FACES.values()
THIN, SIZED, SMART = (FAMILIES[path] for path in (FONT_PATH, SIZED_PATH, SMART_PATH))
CURVES, STROKES = "".join(BLOBS), "".join(LETTERS)
ASKING = "".join((*KINDS, *TURNS_ON, *TURNS_OFF))
POSTSCRIPT = "Pillow WMF CFF"


def row(sheet, hint, at, letters, size, step, **options):
    """Letters a ``step`` apart, or as far as whole pixels hold their part of the em."""
    sheet.hint(hint)
    if not isinstance(step, tuple):
        step = ceil(step * size), 0
    sheet.text(letters, at, size, options=CHARACTERS, step=step, **options)


def upright(sheet, hints):
    """Curves at small sizes, bars, and large curves. Both ``hints`` fit letters to the grid, or the first doesn't."""
    first, second = hints
    for y, hint, family, size in (
        (7, first, PLAIN, 14.0),
        (15, second, ROW, 14.0),
        (22, second, STILL, 11.0),
        (29, first, MOVED, 12.6),
        (35, first, STILL, 9.7),
        (41, second, MOVED, 8.0),
    ):
        row(sheet, hint, (1, y), CURVES, size, 9 / 16, family=family)
    row(sheet, first, (88, 35), "abcdef", 8.3, 9 / 16, family=PLAIN)
    row(sheet, second, (72, 41), "efghijklmn", 7.0, 9 / 16, family=ROW)
    for y, hint, size, family in (
        (52, first, 13.7, PLAIN),
        (62, second, 12.0, ROW),
        (72, first, 11.3, PLAIN),
        (82, second, 15.0, ROW),
    ):
        row(sheet, hint, (4, y), "KLMNOPQRSTUV", size, 4 / 16, family=family)
        row(sheet, hint, (57, y - 5), "ABCDE", size, 15 / 16, family=family)
        row(sheet, hint, (57, y), "FGHIJ", size, 15 / 16, family=family)
    row(sheet, first, (1, 104), "cgn", 32.0, 9 / 16, family=PLAIN)
    row(sheet, second, (1, 124), "bk", 40.0, 9 / 16, family=ROW)
    row(sheet, first, (52, 124), "l", 72.0, 9 / 16, family=PLAIN)
    row(sheet, second, (93, 122), "h", 60.0, 9 / 16, family=ROW)


def gray(sheet):
    upright(sheet, (SMOOTH, SMOOTH_FITTED))


def cleartype(sheet):
    upright(sheet, (CLEAR, CLEAR))


SLANTED = turn(33), turn(45), turn(-70), turn(155), (1.0, 0.0, 0.6, 1.0, 0.0, 0.0), (0.9, 0.5, 0.4, -0.8, 0.0, 0.0)


def turned(sheet):
    """Off the axes, turned by quarters, mirrored, and in the styles that Windows simulates."""
    for column, hint in enumerate((SMOOTH, SMOOTH_FITTED, CLEAR, UNFITTED)):
        for index, matrix in enumerate(SLANTED):
            x, y = 9 + 32 * column, 10 + 12 * index
            letters, family = CURVES[2 * index : 2 * index + 2], (PLAIN, STILL)[index % 2]
            family = ROW if hint == SMOOTH_FITTED else family
            row(sheet, hint, (x, y), letters, 13.0, (15, 0), family=family, matrix=matrix)
        for index, matrix in enumerate((turn(90), turn(180), turn(-90), (-1.0, 0.0, 0.0, 1.0, 0.0, 0.0))):
            at = 5 + 32 * column + 8 * index, 82
            family = ROW if hint == SMOOTH_FITTED else (PLAIN, STILL)[index % 2]
            row(sheet, hint, at, "adgm"[index], 11.0, 1, family=family, matrix=matrix)
        for index, (style, family) in enumerate(
            ((BOLD, PLAIN), (ITALIC, PLAIN), (BOLD | ITALIC, PLAIN), (BOLD, STILL), (ITALIC, STILL))
        ):
            at = 1 + 32 * column, 96 + 8 * index
            family = ROW if hint == SMOOTH_FITTED and family == PLAIN else family
            row(sheet, hint, at, "cej", 13.0, (10, 0), family=family, style=style)


def strokes(sheet):
    """Strokes thinner than a sample, each font's at sizes for which its programs ask for something else."""
    narrow = (0.2, 0.0, 0.0, 1.0, 0.0, 0.0)
    flat = (1.0, 0.0, 0.0, 0.2, 0.0, 0.0)
    for column, hint in enumerate((SMOOTH, SMOOTH_FITTED, CLEAR)):
        x = 2 + 42 * column
        for index, (family, size) in enumerate(
            ((THIN, 9.0), (THIN, 12.0), (SIZED, 9.0), (SIZED, 12.0), (SIZED, 15.0), (SMART, 9.0), (SMART, 12.0))
        ):
            y = 9 + 11 * index
            row(sheet, hint, (x, y), STROKES, size, (4 if hint == CLEAR else 3, 0), family=family, matrix=narrow)
            row(sheet, hint, (x + 33, y - 7), "DG", size, (0, 4), family=family, matrix=flat)
        for index, size in enumerate((12.0, 13.0)):
            for half in (0, 1):
                letters = ASKING[13 * half : 13 * half + 13]
                at = x, 86 + 9 * (2 * index + half)
                row(sheet, hint, at, letters, size, (3, 0), family=SMART, matrix=(0.4, 0.0, 0.0, 1.0, 0.0, 0.0))
        row(sheet, hint, (x + 2, 124), "ADGH", 12.0, (9, 0), family=SMART, matrix=(0.17, 0.1, -0.5, 0.8, 0.0, 0.0))


def postscript(sheet):
    for index, (hint, style) in enumerate(
        ((SMOOTH, 0), (SMOOTH_FITTED, 0), (CLEAR, 0), (SMOOTH, ITALIC), (SMOOTH_FITTED, ITALIC), (CLEAR, ITALIC))
    ):
        row(sheet, hint, (2, 9 + 11 * index), "ABCDEF", 13.0, (10, 0), family=POSTSCRIPT, style=style)
        row(sheet, hint, (66, 9 + 11 * index), "ACDF", 10.4, (8, 0), family=POSTSCRIPT, style=style)
        row(sheet, hint, (100, 9 + 11 * index), "CD", 12.0, (14, 0), family=POSTSCRIPT, style=style, matrix=turn(30))
    row(sheet, FITTED, (2, 126), "C", 56.0, 1, family=POSTSCRIPT, style=BOLD)
    row(sheet, UNFITTED, (44, 126), "A", 60.0, 1, family=POSTSCRIPT, style=BOLD)
    row(sheet, UNFITTED, (86, 126), "D", 62.0, 1, family=POSTSCRIPT, style=BOLD)


CASES = {"gray": gray, "cleartype": cleartype, "turned": turned, "strokes": strokes, "postscript": postscript}


def cases():
    for name, draw in CASES.items():
        sheet = Sheet()
        draw(sheet)
        yield f"emfplus-text-edges-{name}", picture(sheet)
