"""Outlines of wide pens. Expected 28.4 points were read back from native WidenPath."""

from fractions import Fraction

import pytest

from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.budget import GeometryBudget
from pillow_wmf.geometry import StrokeSegment
from pillow_wmf.stroke import realize_pen
from pillow_wmf.widen import (
    CAP_FLAT,
    CAP_ROUND,
    CAP_SQUARE,
    JOIN_BEVEL,
    JOIN_MITER,
    JOIN_ROUND,
    PenShape,
    square_vector,
    world_vector,
)
from pillow_wmf.widener import _Widener, dashes


def shape(pen, cap=CAP_ROUND, join=JOIN_ROUND, limit=10.0):
    width, pen = (pen, realize_pen(pen)) if isinstance(pen, int) else (0, pen)
    return PenShape(pen, (1.0, 1.0), cap, join, limit, None, width)


def figure(*points):
    points = [(16 * x, 16 * y) for x, y in points]
    return tuple(StrokeSegment.line(a, b) for a, b in zip(points, points[1:], strict=False))


def outline(shape, segments, closed=False):
    """The points of all contours of a figure's outline."""
    return [point for points, _ in _Widener(shape).figure(segments, closed) for point in points]


def line(pen, start, end):
    """A line's outline with round caps, between points in 28.4."""
    return outline(shape(pen), (StrokeSegment.line(start, end),))


@pytest.mark.parametrize(
    ("width", "direction", "expected"),
    [
        # Pen edge midpoints for lines along an edge, vertices for lines along
        # the chord joining the vertex's neighbours, interpolated between.
        (6, (64, 0), (0, -48)),
        (6, (64, 10), (8, -48)),
        (6, (64, 26), (16, -48)),
        (6, (64, 36), (16, -40)),
        (6, (64, 64), (32, -32)),
        (9, (12, 22), (56, -32)),
        (9, (24, 20), (48, -56)),
        (200, (64, 14), (288, -1576)),
        (200, (64, 17), (344, -1560)),
    ],
)
def test_perpendicular_follows_the_pen_polygon(width, direction, expected):
    # A flat start takes the perpendicular first.
    assert outline(shape(width, CAP_FLAT), figure((0, 0), direction))[0] == expected


def test_flat_bevel_vee_outline():
    assert outline(shape(5, CAP_FLAT, JOIN_BEVEL), figure((6, 6), (18, 28), (30, 6))) == [
        (128, 80),
        (64, 112),
        (256, 464),
        (320, 464),
        (512, 112),
        (448, 80),
        (256, 432),
        (288, 448),
        (320, 432),
    ]


def test_miter_tip_and_square_caps():
    points = outline(shape(5, CAP_SQUARE, JOIN_MITER), figure((6, 6), (18, 28), (30, 6)))
    assert points == [
        (109, 45),
        (45, 77),
        (256, 464),
        (288, 523),
        (320, 464),
        (531, 77),
        (467, 45),
        (256, 432),
        (288, 448),
        (320, 432),
    ]
    # A miter limit of one bevels every join.
    beveled = outline(shape(4, CAP_FLAT, JOIN_MITER, 1.0), figure((6, 6), (16, 20), (26, 6)))
    assert (256, 378) not in beveled and len(beveled) == 9


def test_round_caps_walk_half_the_pen_from_the_perpendicular():
    points = outline(shape(9, CAP_ROUND, JOIN_BEVEL), figure((6, 6), (46, 6)))
    # The pen vertex in the perpendicular's own direction is included at the
    # start of each cap; the one at the cap's far side is not.
    assert points[:6] == [(96, 24), (96, 25), (46, 46), (25, 96), (46, 146), (96, 168)]


def test_round_caps_walk_from_the_edge_holding_the_perpendicular():
    pen = shape(4, CAP_ROUND, JOIN_BEVEL)
    points = outline(pen, (StrokeSegment((320, 320), (704, 384), (384, 64)),))
    # The perpendicular (8, -32) is a pen vertex, but its keyframe interval
    # puts it on the edge to (-8, -32): the cap skips it and ends on its
    # opposite vertex instead.
    assert points[:8] == [
        (328, 288),
        (313, 289),
        (297, 297),
        (289, 313),
        (289, 327),
        (297, 343),
        (313, 351),
        (312, 352),
    ]


@pytest.mark.parametrize("fx", range(16))
@pytest.mark.parametrize("fy", range(16))
def test_cap_origin_quantization_matches_native_matrix(fx, fy) -> None:
    # Run 35098165992: all 256 phases, same line and same realized pen.
    start = (512 + fx, 512 + fy)
    outline = line(realize_pen(3), start, (start[0] + 128, start[1] + 32))
    relative_cap = [(x - start[0], y - start[1]) for x, y in outline[:5]]
    expected = [(8, -24), (-8, -24), (-24, -8), (-24, 8), (-8, 24)]
    if fx == fy == 0:
        expected = [(8, -24), (-7, -23), (-23, -7), (-23, 7), (-8, 24)]
    assert relative_cap == expected


@pytest.mark.parametrize(
    ("start", "end", "width", "scale", "expected"),
    [
        (
            (16, 8),
            (96, 8),
            1,
            (2, 1),
            [(256, 120), (241, 128), (256, 136), (1536, 136), (1551, 128), (1536, 120)],
        ),
        (
            (16, 8),
            (96, 8),
            3,
            (2, 1),
            [
                (256, 104),
                (223, 112),
                (209, 128),
                (223, 144),
                (256, 152),
                (1536, 152),
                (1569, 144),
                (1583, 128),
                (1569, 112),
                (1536, 104),
            ],
        ),
        (
            (16, 16),
            (80, 40),
            3,
            (2, 1),
            [
                (288, 240),
                (256, 233),
                (223, 240),
                (209, 256),
                (224, 272),
                (1248, 656),
                (1280, 663),
                (1313, 656),
                (1327, 640),
                (1312, 624),
            ],
        ),
        (
            (8, 32),
            (40, 80),
            3,
            (1, 2),
            [
                (144, 480),
                (128, 465),
                (112, 479),
                (105, 512),
                (112, 544),
                (624, 1312),
                (640, 1327),
                (656, 1313),
                (663, 1280),
                (656, 1248),
            ],
        ),
    ],
)
def test_widened_line_matches_windows_fixed_path(start, end, width, scale, expected) -> None:
    ends = (tuple(16 * value for value in point) for point in (start, end))
    assert line(realize_pen(width, *scale), *ends) == expected


@pytest.mark.parametrize("sign", (1, -1))
@pytest.mark.parametrize("width", (511, 512, 513))
def test_native_thin_pen_size_limit(width, sign):
    # Native pen thickening rejects half-basis components
    # >=4096 fixed units before testing the collapsed minor axis.
    pen = realize_pen(width, sign, Fraction(1, 1024))
    outline = line(pen, (0, 0), (0, 0))
    if width == 511:
        assert outline == [(0, -8), (-4087, 0), (0, 8), (0, 8), (4087, 0), (0, -8)]
    else:
        expected = {
            (512, 1): [(4072, 0), (4095, 0), (4074, 0), (4012, 0), (3911, 0), (3773, 0), (3601, -1)],
            (512, -1): [(-4072, 0), (-4095, 0), (-4074, 0), (-4012, 0), (-3911, 0), (-3773, 1), (-3601, 1)],
            (513, 1): [(4080, 0), (4103, 0), (4082, 0), (4020, 0), (3919, 0), (3781, 0), (3608, -1)],
            (513, -1): [(-4080, 0), (-4103, 0), (-4082, 0), (-4020, 0), (-3918, 0), (-3780, 1), (-3608, 1)],
        }
        assert outline[:7] == expected[width, sign]
        assert len(outline) == 62
        assert (0, -3) in outline and (0, 3) in outline


@pytest.mark.parametrize("window", ((2232, 2218), (2213, 2223)))
def test_circular_table_selection_uses_fixed_diameters(window):
    # Both native coin pens have the width-3 contour despite unequal scales.
    pen = realize_pen(48, Fraction(128, window[0]), Fraction(128, window[1]))
    assert pen == realize_pen(3)
    assert line(pen, (1024, 1024), (1024, 1024)) == [
        (1032, 1000),
        (1017, 1001),
        (1001, 1017),
        (1001, 1031),
        (1016, 1048),
        (1016, 1048),
        (1031, 1047),
        (1047, 1031),
        (1047, 1017),
        (1032, 1000),
    ]


def test_fractional_pen_matches_native_widened_contour():
    # Exact device sixteenths measured from the widened path, not inferred
    # from the final raster pixels. No unrounded logical tangent is needed.
    pen = realize_pen(176, Fraction(128, 8118), Fraction(128, 8035))
    assert line(pen, (1024, 1024), (1200, 592)) == [
        (1008, 1008),
        (1003, 1024),
        (1009, 1039),
        (1024, 1046),
        (1040, 1040),
        (1216, 608),
        (1221, 592),
        (1215, 577),
        (1200, 570),
        (1184, 576),
    ]


@pytest.mark.parametrize("window_y,end_y,cap_y", ((1915, 2096, 7), (1536, 2352, 7), (1535, 2352, 7), (1280, 2624, 4)))
def test_subpixel_axis_matches_native_vertical_caps(window_y, end_y, cap_y):
    pen = realize_pen(6, Fraction(128, 412), Fraction(128, window_y))
    assert line(pen, (1024, 1024), (1024, end_y)) == [
        (1040, 1024),
        (1024, 1024 - cap_y),
        (1008, 1024),
        (1008, end_y),
        (1024, end_y + cap_y),
        (1040, end_y),
    ]


@pytest.mark.parametrize("window_x,cap_x", ((324, 25), (128, 63), (32, 255), (-128, 63)))
@pytest.mark.parametrize("window_y", (8192, 4096, 2048))
def test_collapsed_pen_axis_has_native_diamond_contour(window_x, cap_x, window_y):
    # Run 35321454120: shoulders disappear across aspect ratios and reflection.
    pen = realize_pen(8, Fraction(128, window_x), Fraction(128, window_y))
    assert line(pen, (0, 0), (0, 0)) == [
        (0, -8),
        (-cap_x, 0),
        (0, 8),
        (0, 8),
        (cap_x, 0),
        (0, -8),
    ]


def test_collapsed_pen_matches_native_shallow_segment():
    # Run 35321235589, with the original corpus mapping and mapped endpoints.
    pen = realize_pen(8, Fraction(128, 324), Fraction(128, 2038))
    assert line(pen, (1648, 944), (1744, 960)) == [
        (1648, 936),
        (1623, 944),
        (1648, 952),
        (1744, 968),
        (1769, 960),
        (1744, 952),
    ]


@pytest.mark.parametrize(
    "window_x,half",
    (
        (324, ((0, -8), (-18, -2), (-25, 0), (-18, 2), (0, 8))),
        (128, ((0, -8), (-44, -2), (-63, 0), (-45, 2), (0, 8))),
        (-128, ((0, -8), (-44, -3), (-63, 0), (-44, 3), (0, 8))),
        (32, ((0, -8), (-99, -3), (-180, -2), (-235, -1), (-255, 0), (-235, 1), (-180, 2), (-99, 3), (0, 8))),
    ),
)
def test_adjacent_noncollapsed_pen_retains_native_shoulders(window_x, half):
    # The same run measures the adjacent cubic contours, including reflection.
    pen = realize_pen(8, Fraction(128, window_x), Fraction(128, 1920))
    assert line(pen, (0, 0), (0, 0)) == [*half, *((-x, -y) for x, y in half)]


@pytest.mark.parametrize(
    "width,delta,expected",
    (
        (2, (-64, 128), (1032, 1040)),
        (7, (-128, 312), (1064, 1064)),
        (8, (-152, 360), (1072, 1072)),
        (8, (152, -360), (960, 1024)),
    ),
)
def test_native_support_at_half_contour_seams(width, delta, expected):
    # First widened-path vertex in original 28.4 device coordinates.
    # Support ties must select the same half-contour as the native traversal.
    start = (1024, 1024)
    end = (start[0] + delta[0], start[1] + delta[1])
    assert line(realize_pen(width), start, end)[0] == expected


def test_straight_continuation_needs_no_joint_and_a_reversal_a_half_circle():
    there, on, back = ((48, 64), (64, 64)), ((64, 64), (80, 64)), ((64, 64), (48, 64))
    cap = [(1063, 1062), (1079, 1024), (1063, 986)]
    assert not set(cap) & set(outline(shape(7), figure(*there, on[1])))
    assert set(cap) <= set(outline(shape(7), figure(*there, back[1])))


@pytest.mark.parametrize("reflection", (1, -1))
def test_vertical_reversal_keeps_support_seams_out_of_the_round_cap(reflection):
    pen = realize_pen(10, reflection * Fraction(257, 1079), Fraction(193, 996))
    # Body supports are +/-16. The genuine cap interior is (0, 15);
    # the repeated seam must not add a separately inset (18, 0).
    points = outline(shape(pen), figure((0, -49), (0, 0), (0, -2)))
    assert max(abs(x) for x, _ in points) == 16 and (0, 15) in points


def test_round_join_retains_native_half_contour_seam():
    # The unrounded seam (122,225) lies between the rounded support (118,225)
    # and the next ordinary pen vertex.
    first = StrokeSegment((372, 274), (374, 225), (1, -40))
    second = StrokeSegment((374, 225), (376, 206), (2, 0))
    points = outline(shape(realize_pen(21, Fraction(3, 2), Fraction(3, 4))), (first, second))
    joint = [(374, 97), (276, 109), (196, 136), (142, 176), (122, 225), (118, 225)]
    assert points[-len(joint) :] == joint


def test_round_joints_of_large_pens_spend_the_geometry_budget():
    pen, there_and_back = shape(4000), figure((0, 0), (10, 0), (0, 0))
    assert outline(pen, there_and_back)
    with GeometryBudget(200).activate(), pytest.raises(ResourceLimitError, match="Generated geometry point limit"):
        for _ in range(100):
            outline(pen, there_and_back)
    assert outline(pen, there_and_back)  # An exhausted budget is not inherited.


def test_dashes_are_logical_lengths_with_round_cap_ends_pulled_back():
    line = figure((6, 6), (46, 14))
    pen = shape(3, CAP_FLAT, JOIN_MITER)
    flat = [dash for dash, *_ in dashes(pen, line, (9, 3))]
    assert [(dash[0].start, dash[-1].end) for dash in flat][:2] == [((96, 96), (237, 124)), ((284, 134), (425, 162))]
    # Round caps pull each predefined dash end back by the width.
    rounded = [dash for dash, *_ in dashes(pen, line, (6, 6))]
    assert rounded[0][-1].end == (190, 115)
    # Dots with extending caps become zero-length dashes.
    dots = dashes(pen, figure((6, 6), (46, 6)), (0, 6))
    assert dots[1] == ((StrokeSegment((192, 96), (192, 96), (640, 0), chord=(640, 0)),), False, 0, 1)


def test_a_dash_joins_the_lines_it_covers_even_where_it_has_no_length_on_the_first():
    pen = shape(3, CAP_FLAT, JOIN_MITER)
    # The second dash starts so near the corner that both ends of its first part round to it.
    dash = dashes(pen, figure((0, 0), (12, 0), (12, 12)), (8, 3.98))[1]
    assert [(piece.start == piece.end, piece.direction) for piece in dash[0]] == [(True, (192, 0)), (False, (0, 192))]
    # It has the corner's outside, which a dash along the second line alone has not.
    assert (216, -24) in outline(pen, dash[0]) and (216, -24) not in outline(pen, dash[0][1:])


def test_a_figure_without_length_has_no_dashes():
    pen = shape(3, CAP_ROUND, JOIN_MITER)
    assert dashes(pen, figure((6, 6), (6, 6), (6, 6)), (9, 3)) == []


@pytest.mark.parametrize(
    "transform,vector,expected",
    [
        # World components too large to convert keep the device's sixteenths, and those past 2^31 wrap.
        ((1.0, 0.0, 1e30, 1.0), (32, 160), (32, 10)),
        ((1.0, 1e30, 0.0, 1.0), (160, 0), (10, 0)),
        ((1.0, 0.0, 3e8, 1.0), (32, 160), (2**32 - 3 * 10**9, 10)),
        # The inverse of one that GDI nearly cannot has the error of a float32.
        (
            (1.0010342597961426, 0.9998029470443726, 1.0010342597961426, 0.9998030662536621),
            (176, 176),
            (-113616, 113624),
        ),
        # A transform GDI cannot invert takes every vector to none.
        ((2.0, 0.0, float("inf"), 2.0), (160, 16), (0, 0)),
        ((2.0, 0.0, float("nan"), float("nan")), (160, 16), (0, 0)),
    ],
)
def test_world_vectors_convert_what_whole_world_units_can_hold(transform, vector, expected):
    pen = PenShape(realize_pen(3, 1, 1), (1.0, 1.0), CAP_ROUND, JOIN_MITER, 10.0, transform, 3)
    assert world_vector(pen, vector) == expected


def test_closed_dashes_run_on_across_the_closing_vertex():
    square = figure((0, 0), (10, 0), (10, 10), (0, 10), (0, 0))
    figures = dashes(shape(3, CAP_FLAT, JOIN_MITER), square, (7, 2), closed=True)
    # The dash drawing at the close joins the first; its seam is that joint.
    merged, _, seam, _ = figures[0]
    assert seam == 1
    assert (merged[0].start, merged[0].end, merged[1].start) == ((0, 64), (0, 0), (0, 0))
    assert all(seam == 0 for _, _, seam, _ in figures[1:])


def test_axis_symmetric_pens_mirror_their_perpendiculars():
    pen = realize_pen(7, 1, 1, geometric=True)
    for end, first in (((12, 18), (40, -32)), ((12, -18), (-40, -32)), ((-12, 18), (40, 32))):
        assert outline(shape(pen, CAP_FLAT), figure((0, 0), end))[0] == first


def test_scaled_square_caps_round_twice():
    scale = (2.5092592239379883, 2.5098910331726074)
    scaled = PenShape(realize_pen(2, *scale), scale, CAP_SQUARE, JOIN_BEVEL, 10.0, None, 2)
    # Native 28.4 extensions for these device directions of the 2.5x fixture.
    assert square_vector(scaled, (201, 362)) == (20, 35)
    assert square_vector(scaled, (200, 362)) == (19, 35)
    assert square_vector(scaled, (200, 321)) == (21, 34)


def drawn(**pen):
    from pillow_wmf.raster import RasterContext

    context = RasterContext(24, 12, background=(255, 255, 255), trace_calls=False)
    context.select_object(context.ext_create_pen(**pen))
    context.set_background_mode(1)
    context.polyline(((2, 6), (22, 6)))
    return context.image.convert("RGB")


def test_hatched_pens_fill_their_footprint_with_the_hatch():
    image = drawn(style=0x00010200, width=6, color=0x0000FF, brush_style=2, hatch=3)
    marks = {(x, y) for x in range(24) for y in range(12) if image.getpixel((x, y)) == (255, 0, 0)}
    # Backward diagonals at (x + y) % 8 == 7 within the flat-capped body.
    assert marks and all((x + y) % 8 == 7 and 2 <= x < 22 and 3 <= y < 9 for x, y in marks)


def test_bitmap_brush_pens_fail_creation():
    from pillow_wmf.raster import RasterContext

    context = RasterContext(4, 4)
    pen = context.ext_create_pen(style=0x00010000, width=6, color=0, brush_style=3)
    assert context.is_null_object(pen)


@pytest.mark.parametrize(
    "pen",
    [
        {"style": 0x00000000, "width": 1, "color": 0, "brush_style": 2, "hatch": 1},  # Cosmetic, hatched.
        {"style": 0x00010008, "width": 3, "color": 0},  # Geometric alternate.
        {"style": 0x00000007, "width": 1, "color": 0},  # User style without entries.
        {"style": 0x00000000, "width": 1, "color": 0, "brush_style": 1},  # Cosmetic, hollow.
        {"style": 0x00000001, "width": 1, "color": 0, "brush_style": 1},
        {"style": 0x00000006, "width": 1, "color": 0},  # Cosmetic, inside frame.
        {"style": 0x00010000, "width": 3, "color": 0, "brush_style": 4},
    ],
)
def test_extended_pens_that_cannot_be_created(pen):
    """ExtCreatePen returns NULL, as the native recordings of such pens show."""
    from pillow_wmf.raster import RasterContext

    context = RasterContext(4, 4)
    assert context.is_null_object(context.ext_create_pen(**pen))


@pytest.mark.parametrize("brush_style", range(7))
def test_a_cosmetic_null_pen_is_made_whatever_its_brush(brush_style):
    from pillow_wmf.bitmap import RGBBitmap, encode_dib24
    from pillow_wmf.raster import RasterContext

    context = RasterContext(4, 4)
    bitmap = encode_dib24(RGBBitmap(1, 1, bytes(3))) if brush_style in (3, 5, 6) else None
    made = context.ext_create_pen(style=5, width=1, color=0, brush_style=brush_style, bitmap=bitmap)
    assert context.is_null_object(made) == (brush_style == 4)


def widened(style, width=5):
    from pillow_wmf.raster import RasterContext

    context = RasterContext(32, 32, trace_calls=False)
    context.select_object(context.ext_create_pen(style=style, width=width, color=0))
    context.begin_path()
    context.polyline(((6, 6), (18, 28), (30, 6)))
    context.end_path()
    context.widen_path()
    return context


def test_widen_path_replaces_the_figure_with_its_outline():
    context = widened(0x00010000 | 0x0200 | 0x1000)
    ((commands, closed),) = context._state.path
    vertices = [command[0] for command in commands]
    assert closed and vertices == outline(shape(5, CAP_FLAT, JOIN_BEVEL), figure((6, 6), (18, 28), (30, 6)))
