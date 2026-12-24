"""The TrueType rasterizer's synthetic emboldening of outline points, and GDI's fixed-point helpers."""

from fractions import Fraction
from pathlib import Path

from pillow_wmf import FontFace
from pillow_wmf.embolden import _intersect, _normalize, embolden
from pillow_wmf.transformed_font import TransformedFont

ROOT = Path(__file__).resolve().parents[2]

# A clockwise square (y up) and a clockwise triangle with a slanted right side.
SQUARE = [(0, 0, 1), (0, 256, 1), (256, 256, 1), (256, 0, 1)]
TRIANGLE = [(0, 0, 1), (64, 256, 1), (192, 0, 1)]


def test_one_pixel_grid_fitted_strength_moves_downward_edges_right():
    assert embolden([SQUARE], 1, grid_fitted=True) == [[(0, 0, 1), (0, 256, 1), (320, 256, 1), (320, 0, 1)]]
    # The apex joins an upward and a downward edge: it moves along the upward
    # edge's line, at most the strength.
    [[left, apex, right]] = embolden([TRIANGLE], 1, grid_fitted=True)
    assert (left, right) == ((0, 0, 1), (256, 0, 1))
    assert apex[1] == 256 and 64 <= apex[0] <= 128


def test_unfitted_strength_splits_and_short_contours_stay():
    assert embolden([SQUARE], 1, grid_fitted=False)[0][2][:2] == (320, 256)
    assert embolden([SQUARE], 1, grid_fitted=False)[0][0][:2] == (32, 0)
    line = [(0, 0, 1), (64, 64, 1)]
    assert embolden([line], 1, grid_fitted=True) == [line]


def test_wider_strengths_offset_both_edges_along_normals():
    [[*points]] = embolden([SQUARE], 2, grid_fitted=True)
    assert [point[:2] for point in points] == [(0, 0), (0, 256), (384, 256), (384, 0)]


def test_fixed_point_helpers():
    assert _normalize(3, 4) == (9830, 13107)  # 0.6 and 0.8 in 2.14
    assert _normalize(0, 0) == (0x4000, 0)
    assert _intersect((0, 0), (64, 0), (32, -32), (32, 32)) == (32, 0)


def test_gdi_square_root_truncates_the_mantissa():
    from pillow_wmf.numeric import efloat_sqrt, float32

    assert efloat_sqrt(4.0) == 2.0 and efloat_sqrt(0.25) == 0.5
    # sqrt(5) rounds up in binary32; GDI's bitwise root truncates.
    assert efloat_sqrt(5.0) == 2.236067771911621 < float32(5.0**0.5)


def test_simulated_bold_loses_ink_thinner_than_a_pixel_when_mirrored():
    data = (ROOT / "test/fonts/bidi.ttf").read_bytes()
    index = FontFace(data).cmap[ord("A")]

    def ink(size, bold, mirror=-1):
        scale = Fraction(size, 1000)
        face = TransformedFont(data, 0, (mirror * scale, 0, 0, -scale), 1000, 800, 200, {}, embolden=bold)
        return any(face.glyph(index, 1000).pixels)

    assert [ink(10, False), ink(10, True), ink(10, True, 1)] == [True, False, True]
    assert ink(25, True)  # Wide enough to span a pixel's centre.


def test_simulated_bold_loses_only_the_thin_strokes_beyond_the_plain_letter_when_mirrored():
    data = (ROOT / "test/fonts/curves.ttf").read_bytes()
    scale = Fraction(6, 1000)
    face = TransformedFont(data, 0, (-scale, 0, 0, -scale), 1000, 800, 200, {}, embolden=True)
    glyph = face.glyph(FontFace(data).cmap[ord("O")], 1000)
    assert glyph.size == (3, 3)
    rows = ["".join(".#"[value > 0] for value in glyph.pixels[at : at + 3]) for at in range(0, 9, 3)]
    assert rows == ["###", ".##", "##."]


def test_device_lengths_convert_by_the_inverse_of_the_scale():
    from pillow_wmf.numeric import unscaled

    # 0.4 in binary32 is a little more than 0.4, its rounded inverse is 2.5.
    assert 3 / float(Fraction(13421773, 1 << 25)) < 7.5 == unscaled(3, 0.4)
    assert unscaled(3, 1e-45) == unscaled(3, 0) == 0


def test_scripts_with_substitutions_leave_out_those_with_positions_alone():
    face = FontFace((ROOT / "test/fonts/controls.ttf").read_bytes())
    assert face.substituted_scripts == {"arab"}
    assert face.layout_scripts > {"arab", "latn", "hebr"}
