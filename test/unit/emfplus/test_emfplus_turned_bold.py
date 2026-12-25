"""Large bold letters of PostScript fonts, turned and slanted, as Windows draws them in ``emfplus-string-turned-bold``."""

from math import cos, radians, sin
from pathlib import Path

import pytest
from PIL import ImageChops, ImageStat
from test_emfplus_strings import ink
from test_emfplus_text import CHARACTERS, draw, sheet, string

from pillow_wmf import FontCollection, FontFace
from pillow_wmf.emfplus.constants import TextRenderingHint
from pillow_wmf.emfplus.objects import Font

BIT, CLEAR = TextRenderingHint.SINGLE_BIT_PER_PIXEL_GRID_FIT, TextRenderingHint.CLEAR_TYPE_GRID_FIT
BOLD, ITALIC = 1, 2


@pytest.fixture(scope="module")
def fonts():
    folder = Path(__file__).resolve().parents[2] / "fonts"
    return FontCollection(
        [FontFace.from_path(folder / name) for name in ("cff.otf", "direction-curves.otf", "direction.otf")]
    )


def turn(degrees):
    angle = radians(degrees)
    return cos(angle), sin(angle), -sin(angle), cos(angle), 0.0, 0.0


def letter(fonts, style, size=55, hint=BIT, matrix=None, text="B", family="Pillow WMF CFF", at=(64, 64)):
    writer = sheet(hint=hint)
    font = writer.define(0, Font(float(size), 0, style, family))
    writer.add(string(text, at, font, options=CHARACTERS, matrix=matrix))
    return draw(writer, fonts, 128)[0]


def grown(fonts, *, style=0, **options):
    """How far each edge moves outwards in bold, from the left one clockwise."""
    plain, bold = (ink(letter(fonts, style | more, **options)) for more in (0, BOLD))
    return tuple((after - before) * way for before, after, way in zip(plain, bold, (-1, -1, 1, 1), strict=True))


@pytest.mark.parametrize("degrees", (90, 180, 270))
@pytest.mark.parametrize("style", (0, ITALIC))
def test_small_letters_are_repeated_to_the_right_of_the_picture(fonts, degrees, style):
    assert grown(fonts, size=30, style=style, matrix=turn(degrees)) == (0, 0, 1, 0)


@pytest.mark.parametrize("degrees, edges", [(90, (0, 1, 3, 1)), (180, (1, 1, 2, 1)), (270, (1, 2, 2, 0))])
def test_large_letters_grow_to_the_right_of_the_picture_and_up(fonts, degrees, edges):
    assert grown(fonts, matrix=turn(degrees)) == edges


@pytest.mark.parametrize("degrees, edges", [(90, (0, 0, 1, 0)), (270, (0, 0, 0, 0))])
def test_sideways_cleartype_letters_keep_their_height(fonts, degrees, edges):
    assert grown(fonts, hint=CLEAR, matrix=turn(degrees)) == edges


@pytest.mark.parametrize("matrix", ((-1.0, 0.0, 0.0, 1.0, 0.0, 0.0), (1.0, 0.0, 0.0, -1.0, 0.0, 0.0)))
def test_mirrored_letters_grow_too(fonts, matrix):
    edges = grown(fonts, matrix=matrix)
    assert min(edges) >= 0 and edges[1] and edges[2]


@pytest.mark.parametrize(
    "text, size, italic, matrix, box, darkness",
    [
        # Repeated: thickening them would add 6 samples across or 8 rows, or more.
        ("a", 40, False, turn(30), (1, -7, 14, 5), 51194),
        ("j", 44, True, turn(75), (-1, 0, 12, 9), 37627),
        ("d", 36, True, turn(200), (-11, -2, 1, 5), 28057),
        ("j", 62, True, turn(-45), (-6, -18, 11, -1), 72665),
        ("i", 63, True, turn(60), (1, 0, 18, 5), 28351),
        ("i", 67, False, turn(75), (1, 0, 17, 6), 30318),
        ("i", 73, True, turn(-60), (-8, -19, 3, -2), 42183),
        ("d", 30, True, (1.5, 0, 0, 1), (0, -6, 13, 0), 27327),
        ("d", 60, True, (0, 1.4, -1, 0), (-1, 2, 13, 21), 77977),
        ("k", 66, True, (-0.258819, -0.965926, -0.965926, 0.258819), (-3, -19, 12, -4), 91214),
        ("d", 32, True, (1, 0, 0, -1), (0, 0, 10, 7), 21578),
        # Thickened.
        ("q", 60, True, turn(0), (0, -14, 18, 0), 133084),
        ("a", 60, False, turn(10), (1, -14, 17, 1), 86500),
        ("i", 59, True, turn(30), (1, -10, 16, 1), 41565),
        ("q", 80, False, turn(45), (0, -18, 25, 12), 266758),
        ("j", 80, False, turn(75), (0, -13, 19, 11), 237843),
        ("i", 75, True, turn(100), (0, -7, 14, 13), 89260),
        ("q", 66, False, turn(200), (-18, -8, 1, 12), 171370),
        ("j", 75, False, turn(250), (-18, -18, 1, 4), 203704),
        ("d", 60, True, (1.5, 0, 0, 1), (1, -16, 23, 0), 112738),
        ("k", 66, True, (0.8, 0, 0, 1.2), (2, -18, 16, 0), 130444),
        ("d", 60, True, (0, 1, -1.4, 0), (-1, 1, 18, 15), 95059),
        ("d", 64, False, (1, 0, 0.5, 1), (-3, -18, 13, 0), 83709),
    ],
)
def test_tilted_cleartype_letters_are_as_bold_as_windows(fonts, text, size, italic, matrix, box, darkness):
    """Windows' ink around the origin, and the sum of its channels, which is within a hundredth of what is drawn."""
    matrix = (*map(float, matrix[:4]), 0.0, 0.0)
    style = BOLD | ITALIC if italic else BOLD
    options = {"text": text, "family": "Pillow WMF Turned Curves CFF"}
    image = letter(fonts, style, size=size, hint=CLEAR, matrix=matrix, **options)
    negative = ImageChops.invert(image.convert("RGB"))
    left, top, right, bottom = negative.getbbox()
    assert (left - 64, top - 64, right - 64, bottom - 64) == box
    assert sum(ImageStat.Stat(negative).sum) == pytest.approx(darkness, rel=0.01)


@pytest.mark.parametrize(
    "degrees, size, box, darkness",
    [
        (0, 52, (-3, -28, 18, 11), 511319),
        (0, 55, (-4, -29, 19, 11), 556715),
        (0, 70, (-4, -37, 23, 15), 906827),
        (90, 30, (-7, -1, 16, 9), 140310),
        (180, 30, (-10, -6, 3, 15), 161436),
        (270, 30, (-16, -9, 7, 1), 140310),
        (90, 55, (-12, -3, 29, 16), 497569),
        (180, 55, (-17, -12, 5, 28), 558115),
        (270, 55, (-28, -16, 12, 3), 496904),
        # Their tops are at whole samples, which matrices rounded to 16.16 put just beyond them.
        (90, 77, (-16, -4, 40, 24), 1029048),
        (180, 77, (-24, -17, 6, 39), 1087936),
        (270, 77, (-39, -24, 17, 4), 1029048),
        (90, 95, (-20, -5, 49, 29), 1550254),
        (270, 95, (-48, -29, 21, 5), 1550954),
    ],
)
def test_cleartype_letters_at_right_angles_are_as_bold_as_windows(fonts, degrees, size, box, darkness):
    matrix = (*(float(round(value)) for value in turn(degrees)[:4]), 0.0, 0.0)
    negative = ImageChops.invert(letter(fonts, BOLD, size=size, hint=CLEAR, matrix=matrix).convert("RGB"))
    left, top, right, bottom = negative.getbbox()
    assert (left - 64, top - 64, right - 64, bottom - 64) == box
    assert sum(ImageStat.Stat(negative).sum) == darkness


def test_large_mirrored_cleartype_letters_are_as_bold_as_windows(fonts):
    """Of this one, which is thickened, Windows cut off the top at the edge of the picture."""
    options = {"text": "a", "family": "Pillow WMF Turned Curves CFF", "at": (54, 2)}
    matrix = (1.0, 0.0, 0.0, -1.0, 0.0, 0.0)
    image = letter(fonts, BOLD | ITALIC, size=64, hint=CLEAR, matrix=matrix, **options)
    negative = ImageChops.invert(image.convert("RGB"))
    assert (negative.getbbox(), sum(ImageStat.Stat(negative).sum)) == ((57, 0, 76, 15), 119459)


@pytest.mark.parametrize("text, pixels", [("abc", 286), ("def", 228), ("ghi", 205)])
def test_large_letters_not_fitted_to_the_grid_paint_all_they_touch(fonts, text, pixels):
    """As many pixels as Windows painted for three letters next to each other."""
    options = {"size": 58, "hint": TextRenderingHint.SINGLE_BIT_PER_PIXEL, "family": "Pillow WMF Turned Curves CFF"}
    images = [letter(fonts, BOLD, text=character, **options) for character in text]
    assert sum(image.convert("L").histogram()[0] for image in images) == pixels


def test_slanted_letters_not_fitted_to_the_grid_grow_by_parts_of_a_pixel(fonts):
    """Windows painted 478 pixels in 14 rows for these letters, of which those grown by whole pixels have 13."""
    options = {"size": 60, "hint": TextRenderingHint.SINGLE_BIT_PER_PIXEL, "family": "Pillow WMF Direction CFF"}
    images = [letter(fonts, BOLD | ITALIC, text=character, **options) for character in "bdf"]
    assert [bottom - top for _, top, _, bottom in map(ink, images)] == [14, 14, 14]
    assert sum(image.convert("L").histogram()[0] for image in images) == pytest.approx(478, rel=0.015)
