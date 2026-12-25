"""PostScript letters, mostly in ClearType, by the ink of Windows' pictures of them: its box around the origin and the sum of its channels."""

from math import cos, radians, sin
from pathlib import Path

import pytest
from PIL import ImageChops, ImageStat
from test_emfplus_text import CHARACTERS, draw, sheet, string

from pillow_wmf import FontCollection, FontFace
from pillow_wmf.emfplus.constants import DriverStringOption, TextRenderingHint
from pillow_wmf.emfplus.objects import Font

BOLD, ITALIC = 1, 2
LEVEL = 1, 0, 0, 1
BARS, PLAIN, CURVES = "Pillow WMF Bars", "Pillow WMF CFF", "Pillow WMF Turned Curves CFF"
UPRIGHT, TEST = "Pillow WMF Upright CFF", "Pillow WMF Test"
FILES = "bars.otf", "cff.otf", "direction-curves.otf", "upright-cff.otf", "layout.ttf"


@pytest.fixture(scope="module")
def fonts():
    folder = Path(__file__).resolve().parents[2] / "fonts"
    return FontCollection([FontFace.from_path(folder / name) for name in FILES])


def turn(degrees):
    c, s = (round(way(radians(degrees)), 6) for way in (cos, sin))
    return c, s, -s, c


def measured(
    fonts, family, text, style, size, matrix=LEVEL, *, vertical=False, hint=TextRenderingHint.CLEAR_TYPE_GRID_FIT
):
    writer = sheet(hint=hint)
    font = writer.define(0, Font(float(size), 0, style, family))
    options = CHARACTERS | (DriverStringOption.VERTICAL if vertical else 0)
    matrix = None if matrix == LEVEL else (*map(float, matrix), 0.0, 0.0)
    writer.add(string(text, (100, 100), font, options=options, matrix=matrix))
    negative = ImageChops.invert(draw(writer, fonts, 200)[0].convert("RGB"))
    return tuple(edge - 100 for edge in negative.getbbox()), sum(ImageStat.Stat(negative).sum)


@pytest.mark.parametrize(
    "text, style, size, box, darkness",
    [
        ("4", 0, 20, (1, -14, 13, 0), 40619),
        ("h", 0, 52, (-1, -29, 20, -3), 182936),
        # These paint every sample that they touch.
        ("H", 0, 72, (3, -27, 41, 0), 358176),
        ("q", 0, 72, (-1, -41, 51, -4), 125229),
        ("6", 0, 72, (4, -38, 47, 2), 822504),
        ("D", 0, 80, (4, -56, 46, 0), 693396),
        ("q", BOLD, 20, (-1, -11, 16, -1), 15360),
        ("6", BOLD, 55, (3, -29, 37, 1), 513048),
        ("B", BOLD, 60, (3, -27, 36, -15), 287712),
        ("A", BOLD, 80, (4, -15, 47, 0), 478215),
        ("A", ITALIC, 24, (1, -4, 16, 0), 36524),
        ("k", ITALIC, 72, (1, -41, 23, -4), 257662),
        ("D", BOLD | ITALIC, 52, (2, -38, 43, 0), 371578),
        ("4", BOLD | ITALIC, 60, (4, -44, 52, 0), 658309),
    ],
)
def test_hints_move_stems_of_level_letters_between_samples(fonts, text, style, size, box, darkness):
    assert measured(fonts, BARS, text, style, size) == (box, darkness)


@pytest.mark.parametrize(
    "hint, text, style, size, box, darkness",
    [
        # Gray stems move up and down alone, and keep the edge that is nearer to a pixel's.
        (TextRenderingHint.ANTIALIAS, "H", 0, 20, (1, -8, 12, 0), 25596),
        (TextRenderingHint.ANTIALIAS, "6", 0, 36, (2, -19, 23, 0), 181299),
        (TextRenderingHint.ANTIALIAS, "4", BOLD, 28, (2, -20, 18, 0), 121206),
        (TextRenderingHint.ANTIALIAS, "4", ITALIC, 36, (3, -26, 31, 0), 182895),
        (TextRenderingHint.ANTIALIAS_GRID_FIT, "H", 0, 20, (1, -8, 12, 0), 25596),
        (TextRenderingHint.SINGLE_BIT_PER_PIXEL_GRID_FIT, "6", 0, 12, (1, -6, 7, 0), 15300),
        (TextRenderingHint.SINGLE_BIT_PER_PIXEL_GRID_FIT, "h", 0, 48, (0, -27, 18, -3), 165240),
        (TextRenderingHint.SINGLE_BIT_PER_PIXEL_GRID_FIT, "h", BOLD, 48, (0, -27, 19, -3), 183600),
        (TextRenderingHint.SINGLE_BIT_PER_PIXEL_GRID_FIT, "4", ITALIC, 48, (4, -34, 40, 0), 315945),
    ],
)
def test_hints_move_stems_of_gray_and_unsmoothed_letters(fonts, hint, text, style, size, box, darkness):
    assert measured(fonts, BARS, text, style, size, hint=hint) == (box, darkness)


@pytest.mark.parametrize(
    "text, size, box, darkness", [("A", 52, (-30, -1, -1, 9), 207710), ("k", 66, (-13, 2, 2, 37), 254445)]
)
def test_hints_move_stems_of_bold_letters_upside_down(fonts, text, size, box, darkness):
    assert measured(fonts, BARS, text, BOLD, size, turn(180)) == (box, darkness)


@pytest.mark.parametrize(
    "family, text, style, size, across, down, box, darkness",
    [
        (CURVES, "g", BOLD, 20, 1, 0.7, (0, -3, 7, 0), 8543),
        (CURVES, "g", BOLD, 32, 2, 1, (2, -7, 18, 0), 43729),
        (CURVES, "g", BOLD, 46, 1, 1.5, (0, -14, 13, 0), 74835),
        (BARS, "a", BOLD, 20, 0.8, 1.2, (-1, -13, 4, -1), 32412),
        (BARS, "a", BOLD, 56, 0.75, 1.25, (-1, -39, 9, -4), 223335),
        (PLAIN, "B", BOLD, 32, 2, 1, (-4, -16, 21, 7), 368123),
        (PLAIN, "B", BOLD, 70, 1, 0.7, (-4, -25, 23, 10), 611135),
        (BARS, "D", 0, 56, 1.5, 1, (4, -40, 48, 0), 503400),
        (BARS, "A", 0, 70, 2, 1, (8, -13, 79, 1), 749784),
        (PLAIN, "B", 0, 46, 1, 1.5, (-3, -35, 15, 14), 525084),
    ],
)
def test_stretched_letters(fonts, family, text, style, size, across, down, box, darkness):
    assert measured(fonts, family, text, style, size, (across, 0, 0, down)) == (box, darkness)


@pytest.mark.parametrize(
    "text, style, size, degrees, box, darkness",
    [
        ("\u30fc", 0, 52, 90, (-46, -3, -2, 3), 194346),
        ("\u3042", 0, 52, 200, (1, -44, 36, 0), 646265),
        ("\u4e00", ITALIC, 31, 0, (-15, 14, 15, 28), 95199),
        ("\u4e00", ITALIC, 52, 30, (-33, 1, 6, 47), 266850),
        ("\u3042", ITALIC, 52, 90, (-54, -21, -6, 1), 654197),
        ("\u3042", ITALIC, 31, 200, (0, -26, 20, 4), 228040),
        ("\u4e00", BOLD, 52, 90, (-32, -25, -23, 24), 287679),
        ("\u30fc", BOLD | ITALIC, 52, 0, (-5, 3, 4, 49), 250431),
        ("\u3042", BOLD | ITALIC, 52, 30, (-39, -10, -2, 41), 684726),
        ("\u30fc", BOLD | ITALIC, 52, 200, (-1, -45, 21, -1), 232024),
    ],
)
def test_simulated_styles_move_upright_glyphs_by_whole_font_units(fonts, text, style, size, degrees, box, darkness):
    assert measured(fonts, UPRIGHT, text, style, size, turn(degrees), vertical=True) == (box, darkness)


@pytest.mark.parametrize(
    "family, size, degrees, box, darkness",
    [
        (TEST, 108, 90, (-1, 5, 76, 67), 1778323),
        (TEST, 112, 90, (0, 6, 79, 70), 1945395),
        (TEST, 104, 270, (-74, -64, 1, -5), 1646335),
        (PLAIN, 100, 90, (-1, 5, 71, 62), 1584012),
        (PLAIN, 104, 90, (0, 6, 73, 65), 1662345),
        (PLAIN, 94, 270, (-67, -59, 1, -4), 1397788),
    ],
)
def test_the_bounds_of_outlines_say_when_italics_become_paths(fonts, family, size, degrees, box, darkness):
    assert measured(fonts, family, "A", ITALIC, size, turn(degrees)) == (box, darkness)
