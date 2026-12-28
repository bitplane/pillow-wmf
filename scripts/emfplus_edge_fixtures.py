"""Smoothed EMF+ text whose edges lie at and around the centres of the samples that GDI+ takes of a pixel.

The letters of ``samples_font.py`` have curves, and bars that end at such centres; those of ``stub_font.py`` have
strokes thinner than a sample, and programs that say how dropout control fills them. Gray text has four samples a
pixel each way, ClearType six across and one down. Letters that a row leaves out have single
samples that no known rule gives.
"""

from math import ceil

from emfplus_fixtures import picture
from emfplus_text_fixtures import (
    BOLD,
    CHARACTERS,
    CLEAR,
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


def upright(sheet, hints, large):
    """Curves at small sizes, bars, and large curves, the last with two rows of ``large`` letters. Both ``hints`` fit
    letters to the grid, or the first doesn't."""
    first, second = hints
    for y, hint, family, size, letters in (
        (7, first, PLAIN, 14.0, CURVES),
        (15, second, ROW, 14.0, CURVES),
        (22, second, STILL, 11.0, "acdefghijkmn"),
        (29, first, MOVED, 12.6, CURVES),
        (35, first, STILL, 9.7, CURVES),
        (41, second, MOVED, 8.0, CURVES),
    ):
        row(sheet, hint, (1, y), letters, size, 9 / 16, family=family)
    row(sheet, first, (88, 35), "abcdef", 8.3, 9 / 16, family=PLAIN)
    row(sheet, second, (72, 41), "efghijklmn", 7.0, 9 / 16, family=ROW)
    for y, hint, size, family in (
        (52, first, 13.7, PLAIN),
        (62, second, 12.0, ROW),
        (72, first, 11.3, PLAIN),
        (82, second, 15.0, ROW),
    ):
        row(sheet, hint, (4, y), "KLMNOP", size, 4 / 16, family=family)
        row(sheet, hint, (31, y), "QRSTUV", size, 4 / 16, family=family)
        row(sheet, hint, (57, y - 5), "ABCDE", size, 15 / 16, family=family)
        row(sheet, hint, (57, y), "FGHIJ", size, 15 / 16, family=family)
    row(sheet, first, (1, 104), "cgn", 32.0, 9 / 16, family=PLAIN)
    row(sheet, second, (1, 126), large[0], 28.0, 9 / 16, family=ROW)
    row(sheet, first, (62, 104), large[1], 30.0, 9 / 16, family=PLAIN)
    # PostScript outlines, of which "F" has a stroke between two rows of samples.
    row(sheet, second, (60, 115), "AEF", 13.0, (10, 0), family=POSTSCRIPT)
    row(sheet, second, (94, 115), "AF", 10.4, (8, 0), family=POSTSCRIPT)
    row(sheet, second, (60, 126), "E", 13.0, (10, 0), family=POSTSCRIPT, style=ITALIC)
    row(sheet, second, (76, 126), "AF", 10.4, (10, 0), family=POSTSCRIPT, style=ITALIC)


def gray(sheet):
    upright(sheet, (SMOOTH, SMOOTH_FITTED), ("bhk", "dem"))


def cleartype(sheet):
    upright(sheet, (CLEAR, CLEAR), ("h", "d"))


SLANTED = turn(33), turn(45), turn(-70), turn(155), (1.0, 0.0, 0.6, 1.0, 0.0, 0.0), (0.9, 0.5, 0.4, -0.8, 0.0, 0.0)


def turned(sheet):
    """Off the axes, turned by quarters, mirrored, and in the styles that Windows simulates."""
    for column, hint in enumerate((SMOOTH, SMOOTH_FITTED, CLEAR, UNFITTED)):
        for index, matrix in enumerate(SLANTED):
            x, y = 9 + 32 * column, 10 + 12 * index
            letters, family = CURVES[2 * index : 2 * index + 2], (PLAIN, STILL)[index % 2]
            letters = letters.replace("b", "m") if hint == UNFITTED else letters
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
            letters = "ej" if hint == CLEAR and style & BOLD else "cej"
            row(sheet, hint, at, letters, 13.0, (10, 0), family=family, style=style)


def strokes(sheet):
    """Strokes thinner than a sample, each font's at sizes for which its programs ask for something else."""
    narrow = (0.2, 0.0, 0.0, 1.0, 0.0, 0.0)
    flat = (1.0, 0.0, 0.0, 0.2, 0.0, 0.0)
    for column, hint in enumerate((SMOOTH, SMOOTH_FITTED, CLEAR)):
        x = 2 + 42 * column
        for index, (family, size, left_out) in enumerate(
            (
                (THIN, 9.0, ""),
                (THIN, 12.0, ""),
                (SIZED, 9.0, ""),
                (SIZED, 12.0, "CG"),
                (SIZED, 15.0, ""),
                (SMART, 9.0, ""),
                (SMART, 12.0, "C"),
            )
        ):
            y = 9 + 11 * index
            letters = "".join(letter for letter in STROKES if letter not in left_out)
            row(sheet, hint, (x, y), letters, size, (4 if hint == CLEAR else 3, 0), family=family, matrix=narrow)
            row(
                sheet,
                hint,
                (x + 33, y - 7),
                "DB" if (family, size) == (SMART, 9.0) else "DG",
                size,
                (0, 4),
                family=family,
                matrix=flat,
            )
        for index, size in enumerate((12.0, 13.0)):
            for half in (0, 1):
                letters = ASKING[13 * half : 13 * half + 13]
                at = x, 86 + 9 * (2 * index + half)
                row(sheet, hint, at, letters, size, (3, 0), family=SMART, matrix=(0.4, 0.0, 0.0, 1.0, 0.0, 0.0))
        row(sheet, hint, (x + 2, 124), "ADG", 12.0, (9, 0), family=SMART, matrix=(0.17, 0.1, -0.5, 0.8, 0.0, 0.0))


def leaning(hint, matrix):
    """Letters of a font with programs, at sizes that are no whole number of pixels once ``matrix`` has had its part."""

    def draw(sheet):
        for index, size in enumerate((10.0, 12.0, 15.0, 19.0)):
            sheet.hint(hint)
            at, step = (4, 12 + 24 * index), (size + 1, 0)
            sheet.text("naBgeS", at, size, options=CHARACTERS, step=step, family="Liberation Sans", matrix=matrix)

    return draw


STRETCHED = (1.3, 0.0, 0.0, 0.8, 0.0, 0.0)
CASES = {
    "gray": gray,
    "cleartype": cleartype,
    "turned": turned,
    "strokes": strokes,
    "rising": leaning(CLEAR, (1.0, 0.45, 0.0, 1.0, 0.0, 0.0)),
    "tilted": leaning(CLEAR, turn(20)),
    "stretched": leaning(CLEAR, STRETCHED),
    "stretched-plain": leaning(SMOOTH_FITTED, STRETCHED),
}


def cases():
    for name, draw in CASES.items():
        sheet = Sheet()
        draw(sheet)
        yield f"emfplus-text-edges-{name}", picture(sheet)
