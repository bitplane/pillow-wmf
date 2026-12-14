"""Smoothed and instructed text for probe-windows-emfplus-text.py, as (name, EMF bytes).

The pictures are for the eye. The edges of smoothed glyphs, and the pixels of
a font with instructions, only have to look like Windows'.
"""

from emfplus_fixtures import picture
from emfplus_text_fixtures import BOLD, CHARACTERS, HALF_BLUE, ITALIC, RED, Sheet, turn
from test_font import FAMILY

from pillow_wmf.emfplus.constants import TextRenderingHint
from pillow_wmf.emfplus.fixed import SetTextContrast

SANS = "Liberation Sans"
HINTS = {
    "default": TextRenderingHint.SYSTEM_DEFAULT,
    "fitted": TextRenderingHint.SINGLE_BIT_PER_PIXEL_GRID_FIT,
    "unfitted": TextRenderingHint.SINGLE_BIT_PER_PIXEL,
    "gray-fitted": TextRenderingHint.ANTIALIAS_GRID_FIT,
    "gray": TextRenderingHint.ANTIALIAS,
    "clear-type": TextRenderingHint.CLEAR_TYPE_GRID_FIT,
}


def samples(sheet, family):
    """Sizes, fractions of a pixel, styles and transforms."""
    text = "Hamburg 12" if family == SANS else "ABBA AB"
    for row, size in enumerate((7.0, 8.25, 9.5, 11.0, 13.33)):
        sheet.text(text, (2 + row / 5, 9 + 13.2 * row), size, family=family)
    for row, style in enumerate((BOLD, ITALIC, BOLD | ITALIC)):
        sheet.text(text[:5], (76 + row / 3, 12.4 + 15 * row), 12.0, family=family, style=style)
    sheet.text(text[:4], (76, 60), 12.0, family=family, matrix=(1.5, 0.0, 0.0, 1.0, 0.0, 0.0))
    sheet.text(text[:5], (12, 112), 13.0, family=family, matrix=turn(-25), color=RED)
    sheet.text(text[:5], (70, 80), 13.0, family=family, matrix=turn(30), color=HALF_BLUE)
    sheet.text("AB", (84, 124), 30.0, family=family, options=CHARACTERS, step=(14.6, 0.3), color=HALF_BLUE)


def large(sheet):
    """The last sizes with bitmaps and the first without, for each kind of smoothing."""
    sheet.text("B", (4, 66), 82.0)
    sheet.text("B", (36, 66), 85.0, color=RED)
    sheet.text("A", (64, 120), 165.0, color=HALF_BLUE)
    sheet.text("A", (4.5, 126.5), 168.0, color=HALF_BLUE, matrix=turn(5))


def contrast(sheet):
    for row, value in enumerate((0, 1, 4, 8, 12, 13)):
        sheet.add(SetTextContrast(contrast=value))
        sheet.text("Contrast AB", (2.3, 14.4 + 20 * row), 14.0, family=SANS)
        sheet.text("Contrast", (82.6, 14.4 + 20 * row), 11.0, family=SANS, color=RED)


def drawn(draw, hint, *args):
    sheet = Sheet(hint)
    draw(sheet, *args)
    return picture(sheet).to_bytes()


def cases():
    for name, hint in HINTS.items():
        yield f"samples-controlled-{name}", drawn(samples, hint, FAMILY)
        yield f"samples-sans-{name}", drawn(samples, hint, SANS)
        yield f"large-{name}", drawn(large, hint)
    for name in ("gray", "clear-type"):
        yield f"contrast-{name}", drawn(contrast, HINTS[name])
