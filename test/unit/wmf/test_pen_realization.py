"""Fixed-point pen construction, guarded end-to-end by native pen-radius probes."""

from dataclasses import replace
from fractions import Fraction

import pytest

from pillow_wmf.raster import RasterContext
from pillow_wmf.stroke import realize_pen


@pytest.mark.parametrize("width", (1, 2, 3, 4, 5, 6, 7, 12))
@pytest.mark.parametrize("scale", (Fraction(1, 2), 1, 2))
def test_uniform_scale_selects_the_same_device_pen(width, scale):
    # These scales have exact integral/half-integral diameters. Circular
    # table selection rounds half upward, but the hairline stays cosmetic.
    device_width = (width * scale * 2 + 1) // 2
    assert realize_pen(width, scale, scale) == realize_pen(device_width)


@pytest.mark.parametrize("scale_y", (Fraction(1, 2), 1, 2, 20))
@pytest.mark.parametrize(
    "scale_x,cosmetic",
    (
        (Fraction(5, 4), True),
        (Fraction(1503, 1024), True),
        (Fraction(47, 32), False),
        (Fraction(3, 2), False),
        (Fraction(7, 4), False),
    ),
)
def test_hairline_transition_depends_on_rounded_x_width(scale_x, scale_y, cosmetic):
    assert realize_pen(1, scale_x, scale_y).cosmetic is cosmetic


@pytest.mark.parametrize(
    "width,scale_x,scale_y,radii",
    (
        (176, Fraction(128, 8118), Fraction(128, 8035), (22, 23)),
        (6, Fraction(128, 412), Fraction(128, 1915), (15, 8)),
        (8, Fraction(128, 412), Fraction(128, 1915), (20, 5)),
        (6, Fraction(128, 412), Fraction(128, 1536), (15, 8)),
        (6, Fraction(128, 412), Fraction(128, 1535), (15, 8)),
        (6, Fraction(128, 412), Fraction(128, 1280), (15, 5)),
        (1, Fraction(3, 2), Fraction(3, 4), (12, 6)),
        (4, Fraction(2224, 3200), Fraction(2300, 3200), (22, 23)),
        (4, Fraction(2226, 3200), Fraction(2300, 3200), (23, 23)),
        (4, Fraction(2220, 3200), Fraction(324, 3200), (22, 8)),
        (4, Fraction(2220, 3200), Fraction(326, 3200), (22, 8)),
    ),
)
@pytest.mark.parametrize("x_sign,y_sign", ((1, 1), (-1, 1), (1, -1), (-1, -1)))
def test_diameter_rounding_and_collapsed_axis(width, scale_x, scale_y, radii, x_sign, y_sign):
    pen = realize_pen(width, scale_x * x_sign, scale_y * y_sign)
    assert not pen.cosmetic
    side = 1 if 8 in radii else x_sign  # A thin pen's diamond is not mirrored.
    assert pen.vertices[0] == (radii[0] * side, 0)
    assert (0, -radii[1] * side) in pen.vertices
    assert max(abs(x) for x, _ in pen.vertices) == radii[0]
    assert max(abs(y) for _, y in pen.vertices) == radii[1]


@pytest.mark.parametrize("sign", (1, -1))
@pytest.mark.parametrize("radii", ((20, 8), (8, 20), (8, 8)))
def test_a_thin_pen_is_a_diamond_that_starts_on_the_x_axis(radii, sign):
    scale_x, scale_y = (
        Fraction(2 * radius if radius > 8 else thin, 16) for radius, thin in zip(radii, (1, 2), strict=True)
    )
    pen = realize_pen(1, sign * scale_x, scale_y, hairline=False)
    x, y = radii  # Also in a mirrored picture.
    assert pen.vertices == ((x, 0), (0, -y), (-x, 0), (-x, 0), (0, y), (x, 0))


def test_minor_axis_minimum_does_not_enlarge_cosmetic_pen():
    assert realize_pen(1, Fraction(1, 4), 20) == realize_pen(0)


@pytest.mark.parametrize("diameter", range(2, 7))
@pytest.mark.parametrize("sign", (1, -1))
def test_small_pen_table_rounds_the_fixed_diameter(diameter, sign):
    # A half-pixel table boundary is reached one half-sixteenth early:
    # first round the diameter to 28.4, then choose the nearest table.
    boundary = Fraction(2 * diameter - 1, 2) - Fraction(1, 32)
    below = boundary - Fraction(1, 1024)
    assert realize_pen(1, sign * below, below) == realize_pen(diameter - 1)
    assert realize_pen(1, sign * boundary, boundary) == realize_pen(diameter)


def test_near_circular_pen_uses_fixed_diameter_for_both_shape_and_table():
    assert realize_pen(53, Fraction(257, 3035), Fraction(193, 2260)) == realize_pen(5)


@pytest.mark.parametrize("sign", (1, -1))
def test_fixed_diameter_boundary_leaves_the_small_pen_tables(sign):
    boundary = Fraction(13, 2) - Fraction(1, 32)
    below = boundary - Fraction(1, 1024)
    assert realize_pen(1, sign * below, below) == realize_pen(6)
    pen = realize_pen(1, sign * boundary, boundary)
    assert pen.vertices[0] == (sign * 52, 0)
    assert pen.vertices[len(pen.vertices) // 2 - 1] == (-sign * 52, 0)


def test_geometric_frame_pen_keeps_subpixel_minor_axis():
    pen = realize_pen(6, Fraction(128, 412), Fraction(128, 1915), geometric=True)
    assert max(abs(y) for _, y in pen.vertices) == 3


def test_geometric_pens_are_never_hairlines():
    """Seen in a GetDC part of GDI+: 3 units at 0.42 across and 0.75 down are 1.25 by 2.25 pixels, not one."""
    across, down = Fraction(0.4247491657733917), Fraction(0.7514792680740356)
    assert realize_pen(3, across, down).cosmetic
    pen = realize_pen(3, across, down, hairline=False)
    assert not pen.cosmetic and max(x for x, _ in pen.vertices) == 10 and max(y for _, y in pen.vertices) == 18
    # Otherwise it is realized as a CreatePen pen.
    assert realize_pen(3, 2, 2, hairline=False) == realize_pen(3, 2, 2)


def test_what_is_kept_of_a_pen_goes_with_whatever_it_depends_on() -> None:
    context = RasterContext(64, 64)
    context.set_map_mode(8)
    pens = [
        context.ext_create_pen(0x10000 | cap | join, 9, 0) for cap in (0, 0x100, 0x200) for join in (0, 0x1000, 0x2000)
    ]
    pens.append(context.create_pen(0, 9, 0))
    changes = (
        lambda: context.set_miter_limit(3.0),
        lambda: context.set_viewport_extent(2, 1),
        lambda: context.set_miter_limit(1.0),
        lambda: context.set_graphics_mode(2),
        lambda: context.set_world_transform(0.8, 0.6, -0.6, 0.8, 0.0, 0.0),
        lambda: context.save_dc(),
        lambda: context.modify_world_transform(1.0, 0.0, 0.5, 1.0, 0.0, 0.0, 2),
        lambda: context.restore_dc(-1),
    )
    for change in changes:
        for _ in range(2):  # The second time, all of it is kept.
            for pen in pens:
                context.select_object(pen)
                state = context._state
                anew = replace(state, mapping=replace(state.mapping))
                assert state.pen_shape() == anew.pen_shape()
                assert state.pen_shape().dash_reach == anew.pen_shape().dash_reach
                for miter in (False, True):
                    assert state.stroke_reach(miter=miter) == anew.stroke_reach(miter=miter)
        change()
