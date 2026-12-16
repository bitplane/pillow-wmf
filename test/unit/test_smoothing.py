"""GDI's smoothed TrueType ink: ClearType and grayscale levels and their blending (#340).

Samples come as runs along a row of samples: (row, first column, column after the last).
"""

from itertools import product

import pytest

from pillow_wmf.smoothing import cleartype_levels, cleartype_pixel, gray_levels, gray_pixel, smoothed_pixel


def test_cleartype_filters_each_subpixel_with_its_neighbours():
    # One sample (the red subpixel's first) of pixel 1, on row 0.
    size, bearing, levels = cleartype_levels([(0, 6, 7)])
    # It spreads to the blue of pixel 0 and the red and green of pixel 1.
    assert (size, bearing, levels) == ((2, 1), (0, 0), bytes((0, 0, 1, 1, 1, 0)))


def test_a_pixel_covered_with_its_neighbours_is_level_6_in_each_channel():
    _, _, levels = cleartype_levels([(0, 0, 18)])
    # Pixels -1 to 3: the outer two take the spread, and the edge pixels' outer channels miss a neighbour.
    assert levels == bytes((0, 0, 2, 4, 6, 6, 6, 6, 6, 6, 6, 4, 2, 0, 0))


def test_vertical_cleartype_weights_five_rows_of_levels():
    # Pixels covered in the top three rows of five: weights 4, 9 and 10 of 36, so 6 is (23 * 6 + 18) // 36 = 4.
    (width, height), _, levels = cleartype_levels([(row, 0, 18) for row in range(3)], rows=5)
    assert (width, height) == (5, 1)
    assert levels[6:9] == bytes((4, 4, 4))
    # (0, 0, 2) weighs to (0, 0, 1), and (4, 6, 6) to (3, 4, 4).
    assert levels[:6] == bytes((0, 0, 1, 3, 4, 4))


def test_levels_the_filter_cannot_give_go_to_the_nearest_it_can():
    from pillow_wmf.smoothing import _FILTERED, _NEAREST  # noqa: PLC0415

    assert len(_FILTERED) == 115
    assert _NEAREST[0, 0, 3] == (0, 0, 2)
    assert _NEAREST[0, 6, 0] == (2, 4, 2)
    assert all(_NEAREST[levels] == levels for levels in _FILTERED)
    assert all(_NEAREST[levels] in _FILTERED for levels in product(range(7), repeat=3))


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
