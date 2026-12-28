"""The TrueType rasterizer's synthetic emboldening of outline points, and GDI's fixed-point helpers."""

from fractions import Fraction
from pathlib import Path

from PIL import Image

from pillow_wmf import FontFace
from pillow_wmf.embolden import _intersect, _normalize, bold_box, embolden, smeared, thicken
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


def test_thickened_outlines_grow_to_the_right_and_up():
    ring = [SQUARE[::-1], [(x // 2 + 64, y // 2 + 64, on) for x, y, on in SQUARE]]
    outer, hole = thicken(ring, (0, 40, 0, 20))
    assert outer == [(296, 0, 1), (296, 276, 1), (0, 276, 1), (0, 0, 1)]
    assert hole == [(104, 84, 1), (104, 192, 1), (192, 192, 1), (192, 84, 1)]
    # A glyph that runs the other way gets as bold.
    assert [contour[::-1] for contour in thicken([c[::-1] for c in ring], (0, 40, 0, 20))] == [outer, hole]


def test_slanted_edges_move_as_far_as_a_box_reaches():
    """Its corners run along them, so the edge moves further than one of a pen as wide would."""
    diamond = [(400, 0, 1), (0, 400, 1), (-400, 0, 1), (0, -400, 1)]
    # The points would move by 30, but a box 40 wide and 20 high ends before that. Fractions are cut off.
    assert thicken([diamond], (0, 40, 0, 20)) == [[(440, 9, 1), (20, 420, 1), (-400, 10, 1), (20, -400, 1)]]


def test_points_in_one_place_move_together():
    square = [(0, 0, 1), (256, 0, 1), (256, 0, 0), (256, 256, 1), (0, 256, 1), (0, 0, 0)]
    moved = [(0, 0, 1), (296, 0, 1), (296, 0, 0), (296, 276, 1), (0, 276, 1), (0, 0, 0)]
    for start in range(6):
        [contour] = thicken([square[start:] + square[:start]], (0, 40, 0, 20))
        assert contour == moved[start:] + moved[:start]
    points = [[], [(3, 4, 1)], [(3, 4, 1), (3, 4, 0)]]
    assert thicken(points, (0, 40, 0, 20)) == points


def test_bold_letters_grow_by_a_hundredth_of_the_em():
    em = 1000 << 16
    # In whole samples if they are level, one more to the right than to the left.
    assert bold_box((em, 2 * em), (1, 1), whole=True) == (10 << 16, 10 << 16, 19 << 16, 20 << 16)
    assert bold_box((em, 2 * em), (1, 1), whole=False) == (655000, 655000, 1310000, 1310000)
    # High ones whose samples are narrow get wider alone.
    assert bold_box((300 << 16, em), (6, 1), whole=True) == (0, 6 << 16, 0, 0)
    assert bold_box((72 << 16, em), (6, 1), whole=True) == (0, 4 << 16, 0, 0)


def bolder_rows(*rows):
    """Rows of ink, ``#``, after ``smeared``, whose new ink is ``+``."""
    image = Image.new("L", (len(rows[0]), len(rows)))
    image.putdata([255 * (sample == "#") for row in rows for sample in row])
    result = smeared(image)
    pixels, width = result.tobytes(), result.width
    assert (width, result.height) == (image.width + 6, image.height)
    grown = ["".join(".+"[level > 0] for level in pixels[at : at + width]) for at in range(0, len(pixels), width)]
    return [
        "".join("#" if old == "#" else new for old, new in zip(row.ljust(width, "."), new, strict=True))
        for row, new in zip(rows, grown, strict=True)
    ]


def test_small_bold_letters_keep_clear_of_the_ink_that_follows():
    # A pixel where there is room, less in a gap, but no less than 2 samples, and nothing over the next ink.
    assert bolder_rows("##..........##") == ["##++++++....##++++++"]
    assert bolder_rows("##.......##") == ["##+++....##++++++"]
    assert bolder_rows("##...##") == ["##++.##++++++"]
    assert bolder_rows("##.##") == ["##+##++++++"]


def test_an_edge_of_a_small_bold_letter_moves_by_one_amount():
    # Room for 6 and for 1 samples: both rows of the edge get 4, or all that is blank.
    assert bolder_rows("##............", ".##.....##....") == ["##++++..............", ".##++++.##++++++...."]
    # An edge that jumps by a pixel is another edge.
    assert bolder_rows("##............", "########.....#") == ["##++++++............", "########++...#++++++"]
    # Going down it also turns to the left, below ink.
    assert bolder_rows("####......", "##.....##.") == ["####++++........", "##++++.##++++++."]
