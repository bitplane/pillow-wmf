"""Text squashed below the 2 pixel em that GDI's font driver realizes at least."""

from fractions import Fraction
from pathlib import Path

import pytest

from pillow_wmf import FontCollection, FontFace, Recorder, render
from pillow_wmf.font import driver_matrix
from pillow_wmf.wmf.objects import Font

ROOT = Path(__file__).resolve().parents[2]
# 2 pixels per em of 1000 units, as 16.16 pixels per unit.
TWO = Fraction(131, 65536)


def scale(x, y):
    """The matrix of an em x pixels wide and y pixels tall, of 1000 units."""
    return Fraction(x) / 1000, 0, 0, -Fraction(y) / 1000


def test_an_em_that_rounds_to_two_pixels_is_left_alone():
    matrix = scale(10, Fraction(151, 100))
    assert driver_matrix(matrix, 1000) == (matrix, 1, False)


def test_a_shorter_em_is_enlarged_to_two_pixels_on_both_axes():
    matrix, enlargement, blank = driver_matrix(scale(1, 1), 1000)
    assert matrix == (TWO, 0, 0, -TWO)
    assert not blank
    # 10 by 0.25 pixels are 655 and 16 in 16.16 per unit.
    matrix, enlargement, blank = driver_matrix(scale(-10, Fraction(1, 4)), 1000)
    assert enlargement == Fraction(131, 16)
    assert matrix == (Fraction(-5363, 65536), 0, 0, -TWO)
    assert not blank


def test_a_turned_matrix_is_enlarged_by_one_factor():
    matrix, enlargement, blank = driver_matrix((0, Fraction(-1, 1000), Fraction(-3, 1000), 0), 1000)
    assert enlargement == Fraction(130151, 65536)  # 2 pixels over 66000 / 65536.
    assert matrix == (0, -TWO, Fraction(-391, 65536), 0)
    assert not blank


@pytest.mark.parametrize(
    "x,y,blank",
    [
        (Fraction(2, 5), 12, True),
        (Fraction(3, 5), 12, False),
        (Fraction(1, 20), Fraction(1, 5), True),
        (Fraction(1, 10), Fraction(1, 5), False),  # Enlarged to about a pixel.
        (10, Fraction(1, 1000), True),  # Nothing left of the vertical scale in 16.16.
    ],
)
def test_an_em_at_most_half_a_pixel_wide_is_blank(x, y, blank):
    assert driver_matrix(scale(x, y), 1000)[2] is blank


@pytest.fixture(scope="module")
def fonts():
    return FontCollection([FontFace.from_path(ROOT / "test/fonts/layout.ttf")])


def ink(fonts, window, height, width=0, **style):
    recorder = Recorder()
    recorder.set_map_mode(8)
    recorder.set_window_extent(*window)
    recorder.set_viewport_extent(128, 128)
    fields = {"weight": 400, "quality": 3, "face_name": b"Pillow WMF Test".ljust(32, b"\0")} | style
    recorder.select_object(recorder.create_font(Font(height=height, width=width, **fields)))
    recorder.set_background_mode(1)
    recorder.text_out(0, window[1] // 4, b"AB")
    return render(recorder.to_bytes(), (128, 128), fonts=fonts).convert("L").point(lambda v: 255 - v).getbbox()


@pytest.mark.parametrize("style", [{}, {"weight": 700}, {"italic": 1}, {"weight": 700, "italic": 1}, {"quality": 4}])
def test_squashed_text_draws_as_a_two_pixel_em(fonts, style):
    natural = ink(fonts, (128, 128), -2, **style)
    assert natural is not None
    for window in ((160, 6000), (160, 12000), (160, 32000)):
        assert ink(fonts, window, -24, **style) == natural


def test_an_explicit_width_is_enlarged_with_the_height(fonts):
    unsquashed, squashed = (ink(fonts, (128, height), -24, width=4) for height in (128, 12000))
    assert squashed[2] - squashed[0] > 4 * (unsquashed[2] - unsquashed[0])


@pytest.mark.parametrize("style", [{}, {"weight": 700}, {"quality": 4}])
def test_narrow_text_is_blank(fonts, style):
    assert ink(fonts, (32000, 128), -12, width=40, **style) is None
    assert ink(fonts, (32000, 128), -12, width=100, **style) is not None


@pytest.mark.parametrize("weight", [400, 700])
def test_text_too_flat_to_enlarge_draws_nothing(fonts, weight):
    assert ink(fonts, (128, 32767), -1, weight=weight) is None
