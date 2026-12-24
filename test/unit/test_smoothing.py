"""GDI's smoothed TrueType ink: ClearType and grayscale levels and their blending (#340).

Samples come as runs along a row of samples: (row, first column, column after the last).
"""

import tracemalloc
from fractions import Fraction
from io import BytesIO
from itertools import pairwise, product
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

from pillow_wmf import FontCollection, FontRequest, RasterContext
from pillow_wmf.font import FontFace
from pillow_wmf.objects import EncodedText
from pillow_wmf.outline_scan import (
    flatten,
    sampled_arcs,
    scan_contours,
    scan_outline,
    smoothed_mask,
    turning_arcs,
)
from pillow_wmf.raster_font import _within_cell
from pillow_wmf.smoothing import (
    cleartype_levels,
    cleartype_pixel,
    combined_cleartype,
    gray_levels,
    gray_pixel,
    smoothed_pixel,
)
from pillow_wmf.transformed_font import TransformedFont

FONTS = Path(__file__).resolve().parents[1] / "fonts"


def test_cleartype_filters_each_subpixel_with_its_neighbours():
    # One sample (the red subpixel's first) of pixel 1, on row 0.
    size, bearing, levels = cleartype_levels([(0, 6, 7)])
    # It spreads to the blue of pixel 0 and the red and green of pixel 1.
    assert (size, bearing, levels) == ((2, 1), (0, 0), bytes((0, 0, 1, 1, 1, 0)))


def test_a_pixel_covered_with_its_neighbours_is_level_6_in_each_channel():
    _, _, levels = cleartype_levels([(0, 0, 18)])
    # Pixels -1 to 3: the outer two take the spread, and the edge pixels' outer channels miss a neighbour.
    assert levels == bytes((0, 0, 2, 4, 6, 6, 6, 6, 6, 6, 6, 4, 2, 0, 0))


def test_a_cleartype_window_cuts_columns_before_they_are_filtered():
    # Pixels 0 to 2 covered, the window keeping pixels 0 and 1: pixel 2's samples go, yet the filter still spreads
    # pixel 1's into it, as Windows' font-wide bitmap leaves it (#356).
    _, (left, _), levels = cleartype_levels([(0, 0, 18)], window=(0, 2, 10))
    assert left == -1
    assert levels == bytes((0, 0, 2, 4, 6, 6, 6, 6, 4, 2, 0, 0))
    # Ink more than the reach past the window is dropped.
    assert cleartype_levels([(0, 0, 18)], window=(0, 1, 1)) == ((0, 0), (0, 0), b"")


def test_vertical_cleartype_weights_five_rows_of_levels():
    # Pixels covered in the top three rows of five: weights 4, 9 and 10 of 36, so 6 is (23 * 6 + 18) // 36 = 4.
    (width, height), _, levels = cleartype_levels([(row, 0, 18) for row in range(3)], rows=5)
    assert (width, height) == (5, 1)
    assert levels[6:9] == bytes((4, 4, 4))
    # (0, 0, 2) weighs to (0, 0, 1), and (4, 6, 6) to (3, 4, 4).
    assert levels[:6] == bytes((0, 0, 1, 3, 4, 4))


def test_levels_the_filter_cannot_give_go_to_the_nearest_it_can():
    from pillow_wmf.smoothing import _filtered_levels, _nearest_levels  # noqa: PLC0415

    filtered, nearest = _filtered_levels(), _nearest_levels()
    assert len(filtered) == 115
    assert nearest[0, 0, 3] == (0, 0, 2)
    assert nearest[0, 6, 0] == (2, 4, 2)
    assert all(nearest[levels] == levels for levels in filtered)
    assert all(nearest[levels] in filtered for levels in product(range(7), repeat=3))


def test_cleartype_blends_in_gamma_1_2():
    white, black = (255, 255, 255), (0, 0, 0)
    assert [cleartype_pixel(black, white, (level,) * 3)[0] for level in range(7)] == [255, 219, 182, 144, 102, 58, 0]
    # All 0 keeps the destination and all 6 takes the text colour, whatever the curve gives.
    assert cleartype_pixel((10, 20, 30), (1, 2, 3), (0, 0, 0)) == (1, 2, 3)
    assert cleartype_pixel((10, 20, 30), (1, 2, 3), (6, 6, 6)) == (10, 20, 30)


def test_gray_levels_are_one_less_than_the_samples_counted():
    assert gray_levels([(0, 5, 6)]) == ((1, 1), (1, 0), b"\0")
    assert gray_levels([(row, 0, 4) for row in range(4)]) == ((1, 1), (0, 0), bytes((15,)))
    # Runs count across pixels: 3 samples of pixel 0 and 2 of pixel 1 on each of two rows.
    assert gray_levels([(row, 1, 6) for row in range(2)]) == ((2, 1), (0, 0), bytes((5, 3)))


@pytest.mark.parametrize(("level", "value"), [(1, 240), (3, 225), (7, 189)])
def test_gray_blends_by_gdis_weights(level, value):
    assert gray_pixel((0, 0, 0), (255, 255, 255), level)[0] == value
    assert smoothed_pixel((0, 0, 0), (255, 255, 255), (level,), "gray")[0] == value


@pytest.mark.parametrize(
    ("foreground", "background", "level", "value"),
    [
        (0, 224, 6, 175),
        (90, 192, 2, 178),
        (128, 85, 8, 111),
        (235, 160, 14, 231),
        (235, 192, 3, 204),
    ],
)
def test_gray_over_its_own_background_blends_in_a_gamma(foreground, background, level, value):
    """Windows' shades, which differ from those of the same ink over what was there before."""
    assert smoothed_pixel((foreground,) * 3, (background,) * 3, (level,), "opaque gray") == (value,) * 3


def test_a_strings_glyphs_add_their_levels_where_both_have_ink():
    first = (0, 0, (2, 1), bytes((1, 2, 3, 4, 5, 6)))
    second = (1, 0, (2, 1), bytes((2, 2, 4, 0, 0, 0)))
    left, top, size, levels = combined_cleartype([first, second])
    assert (left, top, size) == (0, 0, (3, 1))
    # (4, 5, 6) and (2, 2, 4) add to (6, 6, 6) at most; ink-free levels leave the pixel as it is.
    assert levels == bytes((1, 2, 3, 6, 6, 6, 0, 0, 0))
    # Sums the filter cannot give go to the nearest it can: (1, 0, 0) and (0, 6, 0) add to (1, 6, 0).
    _, _, _, levels = combined_cleartype([(0, 0, (1, 1), bytes((1, 0, 0))), (0, 0, (1, 1), bytes((0, 6, 0)))])
    assert levels == bytes((2, 4, 2))


def _with_gasp_flags(flags):
    """The gray reach face with gasp ``flags`` at every size: fontTools writes version 1 for flags past bit 1."""
    font = TTFont(FONTS / "gray-reach.ttf")
    font["gasp"].gaspRange = {0xFFFF: flags}
    data = BytesIO()
    font.save(data)
    return FontFace(data.getvalue())


def test_glyphs_off_the_picture_take_no_memory_from_a_cleartype_string():
    """However far apart they lie, those that miss the surface leave the others as they are."""
    face = FontFace.from_path(FONTS / "layout.ttf")

    def drawn(text, advances):
        dc = RasterContext(40, 20, fonts=FontCollection([face]))
        dc.select_object(dc.create_font(FontRequest(height=-12, quality=5, face_name=face.family)))
        dc.ext_text_out(2, 2, EncodedText(text), advances=advances)
        return dc.image.tobytes()

    near = drawn(b"AB", (6, 6))
    tracemalloc.start()
    try:
        assert drawn(b"ABA", (6, 1 << 20, 6)) == near
        assert tracemalloc.get_traced_memory()[1] < 1 << 23
    finally:
        tracemalloc.stop()
    assert drawn(b"AA", (1 << 20, 6)) == drawn(b"A", (6,))


def test_a_gasp_table_of_version_0_counts_as_none():
    # The gray reach face's gasp table, of version 0, asks for gray smoothing without symmetric smoothing.
    face = FontFace.from_path(FONTS / "gray-reach.ttf")
    assert face.gasp_version == 0
    assert [face.cleartype_rows(pixels, square=True) for pixels in (13, 21, 27)] == [5, 5, 5]
    # Of version 1, it is read: without SYMMETRIC_SMOOTHING it keeps ClearType ink to whole rows.
    face = _with_gasp_flags(0x7)
    assert face.gasp_version == 1
    assert face.cleartype_rows(21, square=True) == 1
    assert _with_gasp_flags(0xF).cleartype_rows(21, square=True) == 5


def test_the_cell_cuts_rows_of_a_glyph_beyond_it():
    # Rows -3 to 2 about the baseline, one channel, in a cell of ascent 2 and descent 2.
    pixels = bytes(range(6))
    assert _within_cell((1, 6), (0, -3), pixels, 1, 2, 2, 21) == ((1, 4), (0, -2), bytes((1, 2, 3, 4)))
    # Three channels a pixel cut whole.
    assert _within_cell((1, 2), (0, -3), bytes(range(6)), 3, 2, 2, 21) == ((1, 1), (0, -2), bytes((3, 4, 5)))
    # More rows beyond it than the em, or 10, and it keeps them all.
    tall = bytes(30)
    assert _within_cell((1, 30), (0, -25), tall, 1, 2, 2, 13) == ((1, 30), (0, -25), tall)
    assert _within_cell((1, 30), (0, -25), tall, 1, 2, 2, 24)[:2] == ((1, 4), (0, -2))


@pytest.mark.parametrize("rows", [1, 5])
@pytest.mark.parametrize("matrix", [(0, -16, -16, 0), (13.856, -8, -8, -13.856)])
def test_turned_cleartype_ink_is_sampled_along_the_device_axes(matrix, rows):
    # A quarter turn and a turn of 30 degrees, both 16 pixels per em of 1000 units.
    notional = tuple(Fraction(value).limit_denominator(1000) / 1000 for value in matrix)
    data = (FONTS / "layout.ttf").read_bytes()
    font = TransformedFont(data, 0, notional, 1000, 700, 200, {}, smoothing="cleartype", cleartype_rows=rows)
    glyph = font.glyph(2, 10000)
    _, contours, closed = font._device_contours(2)
    contours = scan_contours(contours, rows)
    size, bearing, pixels = smoothed_mask(contours, "cleartype", closed=closed, dropout=True, rows=rows)
    assert (glyph.size, glyph.bearing, glyph.pixels, glyph.channels, glyph.smoothing) == (
        size,
        bearing,
        pixels,
        3,
        "cleartype",
    )


@pytest.mark.parametrize("size", [1, 4, 30, 1000])
def test_arcs_are_cut_into_lines_within_a_unit_of_them(size):
    unit = 64 * size
    points = flatten([((unit, 0), 1), ((unit, unit), 0), ((0, unit), 1), ((0, 0), 1)])
    arc = points[: points.index((0, unit)) + 1]
    assert len(arc) >= 9
    for step, (start, end) in enumerate(pairwise(arc)):
        t = Fraction(2 * step + 1, 2 * len(arc) - 2)
        middle = unit * (1 - t * t), unit * (1 - (1 - t) ** 2)
        assert all(abs((a + b) / 2 - value) <= 1 for a, b, value in zip(start, end, middle, strict=True))


def test_arcs_are_cut_where_they_turn():
    contour = turning_arcs([((0, 96), 1), ((96, -32), 0), ((192, 96), 1), ((192, 200), 0)])
    assert contour[:5] == [(0, 96), (48, 32, 0), (96, 32), (144, 32, 0), (192, 96)]
    # The second arc starts straight up, so it turns once.
    assert contour[5:] == [(192, 148, 0), (144, 148), (96, 148, 0)]


def test_gray_smoothing_rounds_the_points_it_adds_to_an_outline_to_64ths_of_a_sample():
    # The arc turns a third of the way along, at 64 across and 66 2/3 down, or 267 quarters.
    contour = sampled_arcs([((0, 100), 1), ((96, 0), 0), ((192, 200), 1)], 4, 4)
    assert contour[:4] == [(0, 100), (32, Fraction(267, 4), 0), (64, Fraction(267, 4)), (128, Fraction(267, 4), 0)]


def test_cleartype_rounds_the_points_it_adds_to_an_outline_to_64ths_of_a_sample():
    # The midpoint of 1 and 2 is 7.5 of the rows' units, y down, and that of 0 and 1 is 3 of the columns'.
    contour = sampled_arcs([((0, 64), 1), ((0, 1), 0), ((1, 2), 0), ((64, 64), 1)], 6, 5)
    assert (Fraction(1, 2), Fraction(7, 5)) in contour
    # With one row a pixel it is 1.5.
    contour = sampled_arcs([((0, 64), 1), ((0, 1), 0), ((1, 2), 0), ((64, 64), 1)], 6, 1)
    assert (Fraction(1, 2), 1) in contour
    # The arc turns a third of the way along, at 66 2/3.
    contour = sampled_arcs([((0, 100), 1), ((96, 0), 0), ((192, 200), 1)], 6, 1)
    assert contour[:4] == [(0, 100), (32, 67, 0), (64, 67), (128, 67, 0)]


def test_cleartype_halves_long_arcs():
    def scanned(length):
        contour = sampled_arcs([((0, 0), 1), ((501, 0), 0), ((501, length), 1)], 6, 1)
        return [(6 * x, y) for x, y, *_ in contour]

    assert scanned(3200) == [(0, 0), (3006, 0), (3006, 3200)]
    # Halves of odd numbers, 2254.5 here and 800.5, are rounded to the left and down the page.
    assert scanned(3201) == [(0, 0), (1503, 0), (2254, 801), (3006, 1601), (3006, 3201)]


@pytest.mark.parametrize(("across", "down", "grain"), [(85, 513, 0), (100, 450, 2), (150, 1100, 2), (171, 1023, 4)])
def test_cleartype_scans_large_arcs_coarsely(across, down, grain):
    # Twice the area of the arc's triangle and its longer side have 28, 29, 31 and 32 bits together.
    contour = sampled_arcs([((0, 0), 1), ((across, 0), 0), ((across, down), 1)], 6, 1)
    assert contour[1] == (across, 0, grain)


def test_the_points_added_to_an_outline_are_whole_units():
    # The midpoint is at 1.5 both ways, y down, and the arc turns at 66 2/3.
    assert (2, 1) in turning_arcs([((0, 64), 1), ((0, 1), 0), ((3, 2), 0), ((64, 64), 1)])
    contour = turning_arcs([((0, 100), 1), ((96, 0), 0), ((192, 200), 1)])
    assert contour[:4] == [(0, 100), (32, 67, 0), (64, 67), (128, 67, 0)]
    # An arc that turns halfway is cut from 1/2 to 5/2 across, at 1/2 down.
    contour = turning_arcs([((0, 1), 1), ((1, 0), 0), ((4, 1), 1)])
    assert contour[:4] == [(0, 1), (1, 0, 0), (2, 0), (3, 0, 0)]


def test_a_centre_on_an_arc_is_on_its_hollow_side():
    # The middle of the arc, (96, 32), is the centre of the pixel (1, 0).
    bowl = turning_arcs([((0, 0), 1), ((128, 0), 0), ((128, 128), 1), ((0, 128), 1)])
    notch = turning_arcs([((0, 0), 1), ((128, 0), 1), ((128, 128), 1), ((128, 0), 0)])
    for closed in (False, True):
        assert scan_outline([bowl], closed=closed, dropout=False) == {(0, 0), (0, 1), (1, 1)}
        assert scan_outline([notch], closed=closed, dropout=False) == {(1, 0)}


def test_a_coarse_scan_puts_a_centre_close_to_an_arc_on_it():
    # As above, but the arc passes the centre by less than half a 64th of a pixel.
    for grain, covers in ((0, True), (2, True), (4, False)):
        bowl = [(0, 0), (129, 0, grain), (129, 128), (0, 128)]
        assert ((1, 0) in scan_outline([bowl], closed=False, dropout=False)) is covers


def test_a_centre_that_an_arc_touches_as_it_turns_is_on_the_edge():
    # The arc turns at (96, 32), the centre of the pixel (1, 0).
    hill = turning_arcs([((0, 100), 1), ((96, -36), 0), ((192, 100), 1)])
    row = {(column, 1) for column in range(3)}
    assert scan_outline([hill], closed=True, dropout=False) == row | {(1, 0)}
    assert scan_outline([hill], closed=False, dropout=False) == row


def test_dropout_control_can_leave_out_the_tips_of_a_glyph():
    # A bar a third of a pixel wide that crosses the centres of four rows and of no column, which another point does.
    bar, room = [[(40, 20), (60, 20), (60, 236), (40, 236)]], [(100, 100)]
    assert scan_outline(bar, closed=True, points=room) == {(1, row) for row in range(4)}
    assert scan_outline(bar, closed=True, stubs=False, points=room) == {(1, 1), (1, 2)}


def test_points_off_the_curves_make_room_for_dropout_pixels():
    # The bar lies right of the first column's centre, which only a point further left brings into the bitmap.
    bar = [[(40, 20), (60, 20), (60, 236), (40, 236)]]
    assert scan_outline(bar, closed=True, points=[(20, 100)]) == {(0, row) for row in range(4)}
