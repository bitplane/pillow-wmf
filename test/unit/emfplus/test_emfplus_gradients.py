"""Linear and path gradients, pixel by pixel."""

import math
import random
from dataclasses import replace
from functools import partial

import pytest

from pillow_wmf.emfplus import Points
from pillow_wmf.emfplus.brushes import BlendColors, BlendFactors, LinearGradientBrush, PathGradientBrush
from pillow_wmf.emfplus.compositing import divide_255
from pillow_wmf.emfplus.constants import PathPointType, WrapMode
from pillow_wmf.emfplus.gradients import Blend, InvisibleBrush, linear_gradient
from pillow_wmf.emfplus.path_gradients import (
    Steps,
    Triangle,
    boundary_outline,
    brush_bounds,
    path_gradient,
    scaled_brush,
)
from pillow_wmf.emfplus.paths import Path
from pillow_wmf.emfplus.scan import fill
from pillow_wmf.emfplus.single import IDENTITY, Matrix, add, divide, f32, pixel_edge, sub

RED, GREEN, BLUE, WHITE, BLACK = 0xFFFF0000, 0xFF00FF00, 0xFF0000FF, 0xFFFFFFFF, 0xFF000000
GRAY = partial(LinearGradientBrush.create, start=BLACK, end=WHITE)
SQUARE = [(0.0, 0.0), (16.0, 0.0), (16.0, 16.0), (0.0, 16.0)]


def colors(source, y, left, right):
    """The pixels of a run as 0xAARRGGBB, and None for those that the source leaves out."""
    found = source.run(y, left, right)
    if found is None:
        return [None] * (right - left)
    start, pixels = found
    values = [int.from_bytes(pixels[at : at + 4], "little") for at in range(0, len(pixels), 4)]
    return [None] * (start - left) + values + [None] * (right - start - len(values))


def grays(source, y, left, right):
    values = colors(source, y, left, right)
    assert all(value >> 24 == 255 and len(set(value.to_bytes(4)[1:])) == 1 for value in values)
    return [value & 0xFF for value in values]


def around(colors=(BLUE,), boundary=SQUARE, center=(8.0, 8.0), inner=WHITE, wrap=WrapMode.CLAMP, **fields):
    return PathGradientBrush(wrap, inner, center, colors, Points.floats(boundary), **fields)


# Linear


def test_a_short_table_has_sixteen_steps_to_the_end_of_the_rectangle():
    source = linear_gradient(GRAY((0.0, 0.0, 16.0, 4.0)), IDENTITY)
    expected = [math.floor(255 * x / 16 + 0.5) for x in range(16)]
    assert grays(source, 0, 0, 16) == grays(source, 100, 0, 16) == expected
    # Between two entries, colours are mixed in steps of 1/256.
    wide = linear_gradient(GRAY((0.0, 0.0, 32.0, 4.0)), IDENTITY)
    assert grays(wide, 0, 1, 2) == [(expected[0] * 128 + expected[1] * 128 + 128) >> 8]


@pytest.mark.parametrize("wrap", WrapMode)
def test_only_flips_across_the_gradient_mirror_it(wrap):
    source = linear_gradient(GRAY((0.0, 0.0, 16.0, 4.0), wrap_mode=wrap), IDENTITY)
    first = grays(source, 0, 0, 16)
    if wrap in (WrapMode.TILE_FLIP_X, WrapMode.TILE_FLIP_XY):
        assert grays(source, 0, 16, 32) == [255, *first[:0:-1]]
    else:
        assert grays(source, 0, 16, 32) == first
    assert grays(source, 0, -32, 0) == grays(source, 0, 0, 32)


def test_a_tile_ends_with_the_end_colour_and_not_a_mix_with_the_next_one():
    source = linear_gradient(GRAY((0.0, 0.0, 64.0, 4.0)), IDENTITY)
    assert grays(source, 0, 62, 66) == [247, 251, 0, 4]


def test_pixels_do_not_depend_on_the_run():
    turned = Matrix(0.3, 0.8, -0.7, 0.4, 3.3, 1.9)
    source = linear_gradient(LinearGradientBrush.create((1.0, 2.0, 9.0, 3.0), 0x80FF2010, BLUE), turned)
    row = colors(source, 7, 0, 40)
    assert [colors(source, 7, x, x + 1)[0] for x in range(40)] == row
    assert colors(source, 7, 11, 29) == row[11:29]


@pytest.mark.parametrize(("extent", "count", "size"), [(128, 4, 32), (129, 4, 128), (513, 4, 512), (513, 3, 32)])
def test_long_tables_are_for_large_rectangles_with_many_factors(extent, count, size):
    blend = BlendFactors(tuple(i / (count - 1) for i in range(count)), tuple(i / (count - 1) for i in range(count)))
    source = linear_gradient(GRAY((0.0, 0.0, extent - 8.0, 8.0), horizontal_blend=blend), IDENTITY)
    assert source.mask == (size << 8) - 1


def test_blends_follow_gdi_plus_rules():
    stops = BlendColors((0.0, 0.5, 1.0), (RED, GREEN, BLUE))
    soft = BlendFactors((0.0, 0.5, 1.0), (0.0, 1.0, 0.0))
    bad = BlendFactors((0.1, 1.0), (0.0, 0.5))
    power = BlendFactors((0.0,), (2.0,))
    blend = Blend().with_colors(stops)
    assert blend.color(0.25, False) == (0.0, 127.5, 127.5, 255.0)
    assert blend.with_factors(bad) is blend  # Does not start at 0.
    assert blend.with_factors(soft).adjust(0.25) == 0.5 and not blend.with_factors(soft).preset
    assert blend.with_factors(power).adjust(0.5) == 0.25  # One factor is an exponent.
    assert Blend().with_factors(soft).adjust(1.5) == 1.5


@pytest.mark.parametrize("fields", [{}, {"preset_colors": BlendColors((0.0, 1.0), (RED, BLUE))}])
def test_a_vertical_blend_has_no_effect(fields):
    vertical = BlendFactors((0.0, 1.0), (1.0, 0.0))
    both = GRAY((0.0, 0.0, 16.0, 4.0), vertical_blend=vertical, **fields)
    plain = GRAY((0.0, 0.0, 16.0, 4.0), **fields)
    assert colors(linear_gradient(both, IDENTITY), 0, 0, 16) == colors(linear_gradient(plain, IDENTITY), 0, 0, 16)


def test_gamma_correction_mixes_light():
    source = linear_gradient(GRAY((0.0, 0.0, 16.0, 4.0), gamma_corrected=True), IDENTITY)
    for x, gray in enumerate(grays(source, 0, 0, 16)):
        assert gray == pytest.approx(255 * (x / 16) ** (1 / 2.2), abs=1)


def test_rectangles_that_are_not_valid_are_black():
    for rect in ((0.0, 0.0, -8.0, 4.0), (0.0, 0.0, 8.0, -4.0)):
        assert set(colors(linear_gradient(GRAY(rect), IDENTITY), 0, 0, 16)) == {BLACK}
    assert set(colors(linear_gradient(GRAY((0.0, 0.0, 8.0, 4.0), wrap_mode=5), IDENTITY), 0, 0, 16)) == {BLACK}
    with pytest.raises(InvisibleBrush):
        linear_gradient(GRAY((0.0, 0.0, 0.0, 4.0)), IDENTITY)


def test_the_reserved_colours_count():
    rect = 0.0, 0.0, 16.0, 4.0
    with pytest.raises(InvisibleBrush):
        linear_gradient(LinearGradientBrush(0, rect, (RED, BLUE, 0, 0)), IDENTITY)
    # Two equal rows of two colours each would run downwards, which GDI+ does not do.
    assert set(colors(linear_gradient(LinearGradientBrush(0, rect, (RED, RED, BLUE, BLUE)), IDENTITY), 0, 0, 9)) == {
        RED
    }


def test_wild_factors_run_into_the_next_channel():
    wild = BlendFactors((0.0, 1.0), (0.0, 2.0))
    source = linear_gradient(GRAY((0.0, 0.0, 16.0, 4.0), horizontal_blend=wild), IDENTITY)
    # 2 * 15 / 16 of 255 is 478, and 0x1DE fills 16 bits of its own before the bytes are cut out.
    assert colors(source, 0, 15, 16)[0] & 0xFF == 478 & 0xFF


# Path gradients


def test_one_colour_runs_from_the_centre_to_the_boundary():
    source = path_gradient(around(), IDENTITY)
    assert colors(source, 8, 8, 9) == [WHITE]
    row = [value & 0xFF0000 for value in colors(source, 8, 0, 16)]
    assert row == [*sorted(row[:9]), *sorted(row[9:], reverse=True)] and row[0] == 0
    assert set(colors(source, 8, 16, 20)) == {0} and set(colors(source, 16, 0, 20)) == {0}
    # Halfway there is half of each.
    assert colors(source, 8, 4, 5) == [0xFF8080FF]


def test_one_colour_does_not_depend_on_the_run():
    source = path_gradient(around(focus_scales=(0.4, 0.7)), Matrix(1.3, 0.2, -0.1, 1.7, 0.4, 0.0))
    for y in range(30):
        row = colors(source, y, 0, 30)
        assert [colors(source, y, x, x + 1)[0] for x in range(30)] == row


def test_focus_scales_fill_the_inside_with_the_centre():
    source = path_gradient(around(focus_scales=(0.5, 0.5)), IDENTITY)
    assert set(colors(source, 8, 5, 12)) == {WHITE}
    assert colors(source, 8, 2, 3) == [0xFF8080FF]


def test_missing_corners_are_white_and_surplus_colours_ignored():
    few = path_gradient(around((RED, GREEN)), IDENTITY)
    many = path_gradient(around((RED, GREEN, WHITE, WHITE, BLUE, BLACK)), IDENTITY)
    for y in range(16):
        assert colors(few, y, 0, 16) == colors(many, y, 0, 16)


def test_several_colours_leave_out_what_no_triangle_reaches():
    source = path_gradient(around((RED, GREEN, BLUE, BLACK)), IDENTITY)
    assert colors(source, 4, -3, 20)[:3] == [None] * 3 and colors(source, 4, -3, 20)[-4:] == [None] * 4
    assert colors(source, 0, 0, 1) == [RED]
    assert colors(source, 20, 0, 16) == [None] * 16


def test_a_boundary_of_curves_is_flattened_and_repeats_its_last_colour():
    points = [(0.0, 8.0), (0.0, -2.0), (16.0, -2.0), (16.0, 8.0)]
    path = Path.create(points, (PathPointType.START, *(PathPointType.BEZIER,) * 3))
    brush = PathGradientBrush(4, WHITE, (8.0, 6.0), (RED, RED, RED, BLUE), path)
    source = path_gradient(brush, IDENTITY)
    assert len(source.triangles) > 8
    ends = {color for triangle in source.triangles for _, color, _ in triangle.differences[:1]}
    assert len(ends) > 1
    assert boundary_outline(brush).curved


def test_steps_are_the_sums_one_by_one():
    for count in (1, 2, 3, 7, 100, 1000, 12345):
        step, total = divide(1.0, float(count)), 0.0
        steps = Steps(step, count)
        for index in range(count + 1):
            assert steps[index] == total
            total = add(total, step)


def test_triangles_cover_what_the_rasteriser_does():
    chance = random.Random(52)
    for _ in range(300):
        corners = [(f32(chance.uniform(-5, 40)), f32(chance.uniform(-5, 40))) for _ in range(3)]
        triangle = Triangle(corners, ((0.0,) * 4,) * 3, Blend(), False)
        vertices = [(pixel_edge(f32(x * 16)), pixel_edge(f32(y * 16))) for x, y in corners]
        spans = {y: (start, end) for y, start, end in fill([vertices], False, (-50, -50, 90, 90))}
        for y in range(-10, 50):
            found = triangle.extent(y)
            assert (found if found and found[0] < found[1] else None) == spans.get(y)


def test_a_triangle_cannot_go_back_up():
    """Where one brush paints several rectangles, the rows above the last one repeat its edges."""
    triangle = Triangle([(0.0, 0.0), (16.0, 0.0), (0.0, 16.0)], ((0.0,) * 4,) * 3, Blend(), False)
    assert triangle.extent(2) == (0, 14)
    assert triangle.extent(12) == (0, 4) == triangle.extent(2)


def test_the_last_triangle_is_on_top():
    chance = random.Random(625)
    boundary = [(chance.uniform(-3, 35), chance.uniform(-3, 35)) for _ in range(9)]
    brush = around([chance.getrandbits(32) for _ in boundary], boundary, center=(14.3, 17.8))
    whole, single = path_gradient(brush, IDENTITY), path_gradient(brush, IDENTITY)
    for y in range(32):
        expected = [None] * 32
        for triangle in single.triangles:
            row = [None] * 32
            if triangle.extent(y):
                triangle.paint(row, y, 0, 32)
            expected = [pixel or before for pixel, before in zip(row, expected, strict=True)]
        found = colors(whole, y, 0, 32)
        assert [each or 0 for each in found] == [int.from_bytes(pixel or b"", "little") for pixel in expected]


def test_a_scaled_brush_moves_boundary_and_centre_only():
    brush = around(transform=(1.0, 0.0, 0.0, 1.0, 3.0, 4.0))
    scaled = scaled_brush(brush, Matrix(0.5, 0.0, 0.0, 0.25))
    assert list(scaled.boundary.coordinates) == [(0, 0), (8, 0), (8, 4), (0, 4)]
    assert scaled.center == (4, 2) and scaled.transform == brush.transform


def test_a_scaled_brush_has_a_rectangle_of_its_own():
    """GDI+ scales the sides of the rectangle, not its edges, so that they need not fit the scaled points."""
    points = Points.floats([(67.4, 97.3), (89.3, 97.3), (89.3, 125.1), (67.4, 125.1)])
    brush = replace(around(), boundary=points)
    scaled = scaled_brush(brush, Matrix(1 - 2.0**-23, 0.0, 0.0, 1 - 2.0**-23))
    x, y, width, height = brush_bounds(scaled)
    assert (x, y) == min(scaled.boundary.coordinates)
    corner = max(scaled.boundary.coordinates)
    assert (width, height) != (sub(corner[0], x), sub(corner[1], y))
    assert all(after < before for after, before in zip(scaled.center, brush.center, strict=True))
    # Such a scale is none for the points of a path.
    path = Path.create(points.coordinates, (0, 1, 1, 0x81))
    scaled = scaled_brush(replace(brush, boundary=path), Matrix(1 - 2.0**-23, 0.0, 0.0, 1 - 2.0**-23))
    assert scaled.boundary.points.coordinates == path.points.coordinates
    assert brush_bounds(scaled) == (x, y, width, height)


def test_translucent_ends_are_premultiplied_before_they_mix():
    source = linear_gradient(LinearGradientBrush.create((0.0, 0.0, 16.0, 4.0), 0x80FF0000, 0x80FF0000), IDENTITY)
    assert set(colors(source, 0, 0, 16)) == {0x80000000 | divide_255(255 * 128) << 16}
