"""Geometry measured from Windows GetPath after WidenPath in 28.4 units."""

from itertools import product

import pytest

from pillow_wmf import widener
from pillow_wmf.geometry import DevicePath, StrokeSegment, flatten_cubic
from pillow_wmf.stroke import _cosmetic_pixel, cosmetic_line, cosmetic_span


def segments(path):
    return tuple(widener.segments(path))


def test_subdivided_cubic_retains_endpoint_tangents() -> None:
    # Native widened-path measurements distinguish both
    # endpoint tangents from their chords, not just a cardinal Arc endpoint.
    cubic = ((256, 256), (768, 768), (768, 256), (1024, 256))
    path = DevicePath((cubic,))
    assert segments(path)[0].direction == (512, 512)
    assert segments(path)[-1].direction == (256, 0)
    flattened = path.flattened()
    assert path.vertices == flattened.vertices
    assert segments(path)[0].direction != segments(flattened)[0].direction
    assert segments(path)[-1].direction != segments(flattened)[-1].direction


def test_a_large_curve_ends_at_its_last_point() -> None:
    cubic = ((640, 349), (640, 243), (-15360, 264), (640, 24))
    assert flatten_cubic(cubic)[-1] == (640, 23)
    path = DevicePath((cubic, ((640, 24), (0, 0))))
    assert path.vertices[-2:] == path.flattened().vertices[-2:] == [(640, 24), (0, 0)]


def test_single_chord_cubic_uses_its_chord_direction() -> None:
    path = DevicePath((((512, 512), (516, 512), (512, 516), (516, 516)),))
    assert segments(path) == (StrokeSegment((512, 512), (516, 516), (4, 4)),)


def test_flattening_closed_path_does_not_add_a_zero_length_segment() -> None:
    path = DevicePath.polyline(((0, 0), (16, 0), (16, 16)), closed=True)
    assert path.flattened() == path


@pytest.mark.parametrize(
    "start,end,expected",
    [
        ((736, 424), (710, 308), {(45, 20), (45, 21), (45, 22), (45, 23), (45, 24), (46, 25), (46, 26)}),
        ((432, 128), (424, 128), {(27, 8)}),
        ((427, 472), (395, 499), {(26, 30), (25, 31)}),
        ((395, 499), (384, 528), {(24, 32)}),
    ],
)
def test_fractional_segments_match_native_windows(start, end, expected) -> None:
    # Run 35096891899: fractional paths verified with GetPath before StrokePath.
    # The shared vertex (395, 499) is outside the diamond: the incoming segment
    # owns (25, 31), contrary to the former blanket "following segment" rule.
    assert set(cosmetic_line(start, end, 128, 128)) == expected


def test_cosmetic_line_clips_enumeration_without_changing_the_line() -> None:
    assert list(cosmetic_line((-(10**12), 64), (10**12, 64), 8, 8)) == [(x, 4) for x in range(8)]


@pytest.mark.parametrize("reverse", [False, True])
def test_cosmetic_half_ties_keep_the_same_interior_pixel(reverse: bool) -> None:
    start, end = (0, 0), (32, 16)
    if reverse:
        start, end = end, start
    pixels = set(cosmetic_line(start, end, 8, 8))
    assert (1, 0) in pixels
    assert (1, 1) not in pixels
    assert (end[0] // 16, end[1] // 16) not in pixels


def test_lines_between_centres_of_pixels_take_the_same_pixels_as_the_diamonds() -> None:
    for x, y in product(range(-7, 8), repeat=2):
        start, end = (80, -48), (80 + 16 * x, -48 + 16 * y)
        major = int(abs(y) > abs(x))
        near = range(start[major] // 16 - 9, start[major] // 16 + 10)
        crossed = [v for v in near if _cosmetic_pixel(start, end, v) is not None]
        assert sorted(cosmetic_span(start, end)) == crossed
