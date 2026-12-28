"""Text squashed below the 2 pixel em that GDI's font driver realizes at least."""

from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest

from pillow_wmf import FontCollection, FontFace, Recorder, render
from pillow_wmf.font_scaler import driver_matrix
from pillow_wmf.glyph import GlyphCache
from pillow_wmf.outline_scan import scan_outline
from pillow_wmf.transformed_font import TransformedFont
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


def test_a_shorter_em_of_a_postscript_font_keeps_its_size():
    matrix = scale(1, 1)
    assert driver_matrix(matrix, 1000, postscript=True) == (matrix, 1, False)


@pytest.mark.parametrize("y,blank", [(Fraction(11, 20), False), (Fraction(9, 20), True), (Fraction(1, 5), True)])
def test_an_em_of_a_postscript_font_less_than_half_a_pixel_high_is_blank(y, blank):
    assert driver_matrix(scale(4, y), 1000, postscript=True)[2] is blank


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
    # Either side of an em of 1.5 pixels: the shorter one is enlarged by a third.
    kept, enlarged = (ink(fonts, (128, height), -24, width=12) for height in (2030, 2060))
    assert enlarged[2] - enlarged[0] == pytest.approx((kept[2] - kept[0]) * 131 / 98, abs=2)


def test_a_width_is_ignored_where_the_height_leaves_characters_none(fonts):
    for width in (1, 12, 400):
        assert ink(fonts, (128, 12000), -24, width=width) == ink(fonts, (128, 12000), -24)
    # Or a 256th of the width requested.
    face = FontFace.from_path(ROOT / "test/fonts/layout.ttf")
    request = Font(height=-16, width=1791)
    assert not face.ignores_width(request, (1, 1))
    assert face.ignores_width(replace(request, width=1792), (1, 1))


def test_bold_widens_a_narrow_glyphs_pixels_but_not_an_advance_of_none():
    face = FontFace.from_path(ROOT / "test/fonts/layout.ttf")
    regular, bold = (face.at_size(12, width=Fraction(86, 100), synthetic_bold=bold) for bold in (False, True))
    for character, advance in (("A", 1), ("B", 0)):
        plain, heavy = regular.glyph(character, 1000), bold.glyph(character, 1000)
        assert (plain.advance, heavy.advance) == (advance, advance + bool(advance))
        assert (plain.size, heavy.size) == ((1, 8), (2, 8))
        assert set(heavy.pixels) == {255}


def test_glyphs_round_from_the_precise_reference_point(fonts):
    """At 1.6 pixels, B's advance of 0.8 takes it to 2.4 and so to the same pixel as A."""
    recorder = Recorder()
    recorder.set_map_mode(8)
    recorder.set_window_extent(160, 12000)
    recorder.set_viewport_extent(128, 128)
    recorder.select_object(
        recorder.create_font(Font(height=-24, weight=400, quality=3, face_name=b"Pillow WMF Test".ljust(32, b"\0")))
    )
    recorder.set_background_mode(1)
    recorder.text_out(2, 200, b"AB A")
    image = render(recorder.to_bytes(), (128, 128), fonts=fonts).convert("L")
    assert [x for x in range(128) if any(image.getpixel((x, y)) < 128 for y in range(8))] == [2, 5]


def test_dropout_control_leaves_stretches_beside_covered_pixels():
    # A squashed, rotated bold italic glyph and the pixels Windows draws of it.
    points = [(56, 28), (361, 83), (649, 227), (431, 188), (766, 355), (679, 339)]
    assert scan_outline([points], closed=True) == {
        (1, 0),
        *((x, 1) for x in (2, 3, 4, 5)),
        *((x, 2) for x in (5, 6, 7)),
        *((x, 3) for x in (7, 8, 9)),
        (9, 4),
        *((x, 5) for x in (10, 11)),
    }


def test_rotated_bold_is_cut_at_the_fonts_own_box():
    matrix = tuple(Fraction(value, 65536) for value in (41, 41, 22, -122))
    font = TransformedFont((ROOT / "test/fonts/layout.ttf").read_bytes(), 0, matrix, 1000, 700, 200, {}, embolden=True)
    assert font.glyph(2, 1000).size == (2, 1)
    assert replace(font, bounds=(-50, -200, 550, 700), _glyphs=GlyphCache()).glyph(2, 1000).size == (1, 1)


@pytest.mark.parametrize("style", [{}, {"weight": 700}, {"quality": 4}])
def test_narrow_text_is_blank(fonts, style):
    assert ink(fonts, (32000, 128), -12, width=40, **style) is None
    assert ink(fonts, (32000, 128), -12, width=100, **style) is not None


@pytest.mark.parametrize("weight", [400, 700])
def test_text_too_flat_to_enlarge_draws_nothing(fonts, weight):
    assert ink(fonts, (128, 32767), -1, weight=weight) is None


def test_narrow_glyphs_are_blank_in_a_mirror_too():
    face = FontFace((ROOT / "test/fonts/arabic-marks.ttf").read_bytes())
    glyph = face.at_size(12, width=Fraction(1, 4)).glyph("%", 1000)
    assert glyph.size == glyph.reflected(True, False).size == (0, 0)
