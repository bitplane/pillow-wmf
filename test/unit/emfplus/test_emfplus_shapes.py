"""Aliased EMF+ shapes: GDI+'s rules one at a time. The fixtures of test/compatibility hold them together."""

from dataclasses import replace
from fractions import Fraction
from math import inf, nan
from random import Random
from struct import pack, unpack

import pytest

from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.emfplus import Points, aliased, drawing, fixed
from pillow_wmf.emfplus.antialias import WHOLE_PIXELS
from pillow_wmf.emfplus.brushes import SolidBrush
from pillow_wmf.emfplus.constants import DashCap, LineCap, LineJoin, LineStyle, PenAlignment, UnitType
from pillow_wmf.emfplus.paths import CustomLineCap, Path
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.scan import ceiling
from pillow_wmf.emfplus.single import Matrix, add, divide, f32, root, sub
from pillow_wmf.gdi import UnsupportedOperation
from pillow_wmf.numeric import float32

BLACK = SolidBrush(0xFF000000)
PLACE = aliased.Stage(Matrix(), (0, 0, 64, 64))


def pixels(spans, *, once=True):
    """The covered pixels, which must not repeat if a translucent colour could paint them."""
    covered = [(x, y) for y, start, end in spans for x in range(start, end)]
    assert not once or len(covered) == len(set(covered))
    return set(covered)


def block(left, top, right, bottom):
    return {(x, y) for x in range(left, right) for y in range(top, bottom)}


def lines(points, pen=None, *, opaque=True, closed=False, stage=PLACE):
    record = drawing.DrawLines(Points.floats(points), pen=0, closed=closed)
    return pixels(aliased.stroke(record, pen or wide(1.0), stage, opaque=opaque), once=not opaque)


def wide(width, **fields):
    return Pen(width, BLACK, **fields)


def polygon(points, *, winding=False, stage=PLACE):
    record = drawing.FillPolygon(0, Points.floats(points), color_brush=True, winding=winding)
    return pixels(aliased.fill(record, stage))


def rectangle(*rect, stage=PLACE):
    return pixels(aliased.fill(drawing.FillRects(0, (rect,), color_brush=True), stage))


# Fills


def test_coordinates_round_to_a_sixteenth_and_then_up():
    assert [ceiling(5 + part / 64) for part in (-63, -32, 0, 1, 2, 63)] == [4, 5, 5, 5, 6, 6]


def test_upright_rectangles_round_coarser_than_other_outlines():
    # A 64th of a pixel is lost in sixteenths, but not in the 256ths of an outline.
    edge = 10 + 1 / 64
    assert rectangle(edge, 10, 8, 4) == block(10, 10, 18, 14)
    upright = [(edge, 10), (18 + 1 / 64, 10), (18 + 1 / 64, 14), (edge, 14)]
    assert polygon(upright) == polygon([*upright, upright[0]]) == block(10, 10, 18, 14)
    # One more point hides the rectangle.
    assert polygon([*upright, (edge, 12)]) == block(11, 10, 19, 14)


def test_rectangles_turned_by_the_transform_are_outlines():
    quarter = aliased.Stage(Matrix(0.0, 1.0, -1.0, 0.0, 40.0, 0.0), PLACE.clip)
    assert rectangle(10, 20 - 1 / 64, 8, 4, stage=quarter) == block(17, 10, 21, 18)


def test_rectangles_with_negative_sizes_draw_nothing():
    assert rectangle(10, 10, -4, 4) == rectangle(10, 10, 0, 4) == set()
    mirrored = aliased.Stage(Matrix(-1.0, 0.0, 0.0, 1.0, 40.0, 0.0), PLACE.clip)
    assert rectangle(10, 10, 4, 4, stage=mirrored) == block(26, 10, 30, 14)


def test_overlapping_rectangles_are_painted_one_after_the_other():
    record = drawing.FillRects(0, ((2, 2, 4, 1), (4, 2, 4, 1)), color_brush=True)
    assert list(aliased.fill(record, PLACE)) == [(2, 2, 6), (2, 4, 8)]


def test_fill_modes():
    inner, outer = [(6, 6), (14, 6), (14, 14), (6, 14)], [(0, 0), (20, 0), (20, 20), (0, 20)]
    path = Path.create(outer + inner, (0, 1, 1, 0x81) * 2)
    record = fixed.FillPath(0, path=0, color_brush=True)
    assert pixels(aliased.fill(record, PLACE, path)) == block(0, 0, 20, 20) - block(6, 6, 14, 14)
    path = Path.create(outer + inner, (0, 1, 1, 0x81) * 2, winding=True)
    assert pixels(aliased.fill(record, PLACE, path)) == block(0, 0, 20, 20)


def test_clear_covers_the_clip():
    assert pixels(aliased.clear(aliased.Stage(Matrix(9.0), (3, 4, 6, 8)))) == block(3, 4, 6, 8)


# One-pixel strokes


def test_thin_lines_include_both_ends_in_either_direction():
    for pen in wide(0.0), wide(1.0), wide(1.5):
        for opaque in True, False:
            row = lines([(10, 10), (20, 10)], pen, opaque=opaque)
            assert row == lines([(20, 10), (10, 10)], pen, opaque=opaque) == block(10, 10, 21, 11)
    assert lines([(10, 10), (10, 20)]) == block(10, 10, 11, 21)
    assert lines([(10, 10), (14, 14)]) == {(value, value) for value in range(10, 15)}
    # A wider pen does not.
    assert lines([(10, 10), (20, 10)], wide(2.0)) == block(10, 9, 20, 11)


def test_the_transform_counts_for_a_thin_line_but_the_pens_own_does_not():
    double = aliased.Stage(Matrix(2.0, 0.0, 0.0, 2.0), PLACE.clip)
    assert lines([(5, 5), (10, 5)], stage=double) == block(10, 9, 20, 11)
    assert lines([(10, 10), (20, 10)], wide(1.0, transform=(9.0, 0, 0, 9.0, 0, 0))) == block(10, 10, 21, 11)


def test_thin_rectangles_are_a_pixel_larger_than_their_size():
    record = drawing.DrawRects(((10, 12, 8, 6),), pen=0)
    for opaque in True, False:
        covered = {
            (x, y)
            for y, start, end in aliased.stroke(record, wide(1.0), PLACE, opaque=opaque)
            for x in range(start, end)
        }
        assert covered == block(10, 12, 19, 19) - block(11, 13, 18, 18)


def test_a_clip_cuts_thin_lines_without_moving_them():
    points = [(-30.3, 5.1), (90.6, 47.8), (3.4, -20.2)]
    whole = lines(points, stage=aliased.Stage(Matrix(), (-100, -100, 200, 200)))
    inside = {(x, y) for x, y in whole if 0 <= x < 64 and 0 <= y < 64}
    # The position at the edge is rounded again, so that a step may come one pixel earlier or later.
    assert all(any((x, y + step) in inside for step in (-1, 0, 1)) for x, y in lines(points))


# Wide strokes


@pytest.mark.parametrize(
    "join, corner",
    [
        (LineJoin.MITER, True),
        (LineJoin.MITER_CLIPPED, True),
        (LineJoin.BEVEL, False),
        (LineJoin.ROUND, False),
    ],
)
def test_joins(join, corner):
    covered = lines([(10, 30), (30, 30), (30, 10)], wide(8.0, join=join))
    body = block(10, 26, 30, 34) | block(26, 10, 34, 30)
    assert body <= covered <= body | block(30, 30, 34, 34)
    assert ((33, 33) in covered) is corner


def test_a_miter_beyond_its_limit_is_cut_off_or_a_bevel():
    points = [(10, 30), (30, 30), (30, 10)]
    bevel = lines(points, wide(8.0, join=LineJoin.BEVEL))
    cut = lines(points, wide(8.0, join=LineJoin.MITER, miter_limit=1.1))
    assert lines(points, wide(8.0, join=LineJoin.MITER_CLIPPED, miter_limit=1.1)) == bevel
    assert bevel < cut < lines(points, wide(8.0))
    assert lines(points, wide(8.0, miter_limit=1.0)) == bevel


def test_caps():
    points, body = [(20, 20), (40, 20)], block(20, 16, 40, 24)
    start = {cap: lines(points, wide(8.0, start_cap=cap)) - body for cap in (0, 1, 2, 3)}
    assert start[LineCap.FLAT] == set()
    assert start[LineCap.SQUARE] == block(16, 16, 20, 24)
    assert start[LineCap.TRIANGLE] < start[LineCap.ROUND] < start[LineCap.SQUARE]
    end = lines(points, wide(8.0, end_cap=LineCap.SQUARE)) - body
    assert end == block(40, 16, 44, 24)


def test_anchors_replace_the_end_of_the_line():
    arrow = lines([(10, 20), (40, 20)], wide(4.0, end_cap=LineCap.ARROW_ANCHOR))
    assert max(y for x, y in arrow) - min(y for x, y in arrow) > 4
    assert max(x for x, y in arrow) < 40
    with pytest.raises(UnsupportedOperation, match="Custom line caps"):
        lines([(10, 20), (40, 20)], wide(4.0, end_cap=LineCap.CUSTOM, custom_end_cap=CustomLineCap(0, 0.0)))


def test_custom_caps_do_not_matter_to_closed_figures():
    custom = wide(4.0, end_cap=LineCap.CUSTOM, custom_end_cap=CustomLineCap(0, 0.0))
    triangle = [(10, 10), (40, 10), (40, 40)]
    assert lines(triangle, custom, closed=True) == lines(triangle, wide(4.0), closed=True)


def test_anchors_of_thin_lines_are_smaller_on_a_fine_device():
    pen = wide(0.5, end_cap=LineCap.SQUARE_ANCHOR)
    sizes = [len(lines([(10, 20), (40, 20)], pen, stage=replace(PLACE, dpi=dpi))) for dpi in (96.0, 192.0, 193.0)]
    assert sizes[0] == sizes[1] > sizes[2]


def test_dashes_count_in_pen_widths():
    pen = wide(2.0, line_style=LineStyle.DASH)
    assert lines([(0, 10), (20, 10)], pen) == block(0, 9, 6, 11) | block(8, 9, 14, 11) | block(16, 9, 20, 11)
    shifted = wide(2.0, dash_pattern=(2.0, 1.0), dash_offset=1.0)
    assert lines([(0, 10), (12, 10)], shifted) == block(0, 9, 2, 11) | block(4, 9, 8, 11) | block(10, 9, 12, 11)


def test_a_pattern_of_odd_length_joins_its_last_dash_to_the_first():
    pen = wide(2.0, dash_pattern=(1.0, 1.0, 2.0))
    assert lines([(0, 10), (20, 10)], pen) == (block(0, 9, 2, 11) | block(4, 9, 10, 11) | block(12, 9, 18, 11))


def test_dash_caps_fit_into_the_dashes():
    plain = lines([(0, 20), (60, 20)], wide(6.0, line_style=LineStyle.DASH))
    rounded = lines([(0, 20), (60, 20)], wide(6.0, line_style=LineStyle.DASH, dash_cap=DashCap.ROUND))
    # The stroke keeps the caps of the pen where it begins.
    assert (0, 17) in rounded and (17, 17) in plain and (17, 17) not in rounded


def test_thin_dashes_are_at_least_a_unit_long():
    pen = wide(0.1, line_style=LineStyle.DOT)
    assert lines([(0, 5), (8, 5)], pen) == {(0, 5), (2, 5), (4, 5), (6, 5)}


def test_compound_arrays():
    points = [(10, 20), (30, 20)]
    assert lines(points, wide(10.0, compound=(0.0, 0.2, 0.6, 1.0))) == block(10, 15, 30, 17) | block(10, 21, 30, 25)
    assert lines(points, wide(10.0, compound=(0.0, 1.0))) == block(10, 15, 30, 25)
    # One that does not rise is ignored.
    assert lines(points, wide(10.0, compound=(0.6, 0.2))) == block(10, 15, 30, 25)


def test_inset_pens_stay_inside_closed_figures():
    record = drawing.DrawRects(((10, 10, 20, 16),), pen=0)
    inset = wide(4.0, alignment=PenAlignment.INSET)
    assert pixels(aliased.stroke(record, inset, PLACE, opaque=True)) == block(10, 10, 30, 26) - block(14, 14, 26, 22)
    assert lines([(10, 20), (30, 20)], inset) == block(10, 18, 30, 22)
    outset = wide(4.0, alignment=PenAlignment.OUTSET)
    assert pixels(aliased.stroke(record, outset, PLACE, opaque=True)) == block(8, 8, 32, 28) - block(12, 12, 28, 24)


def test_pen_transform_and_units():
    pen = wide(2.0, transform=(1.0, 0, 0, 3.0, 50.0, 50.0))
    assert lines([(10, 20), (30, 20)], pen) == block(10, 17, 30, 23)
    assert lines([(20, 10), (20, 30)], pen) == block(19, 10, 21, 30)
    double = aliased.Stage(Matrix(2.0, 0.0, 0.0, 2.0), PLACE.clip)
    assert lines([(5, 10), (15, 10)], wide(2.0, unit=UnitType.PIXEL), stage=double) == block(10, 19, 30, 21)


def test_translucent_strokes_cover_no_pixel_twice():
    points = [(5, 5), (50, 9), (8, 20), (50, 30), (20, 3), (20, 60)]
    for width in 1.0, 5.0:
        for join in LineJoin:
            lines(points, wide(width, join=join), opaque=False, closed=True)


# Records


def test_every_encoding_draws_the_same():
    points = [(4, 4), (28, 6), (20, 24), (8, 20)]
    for make in (
        lambda encoded: drawing.DrawBeziers(encoded, pen=0),
        lambda encoded: drawing.DrawClosedCurve(0.5, encoded, pen=0),
        lambda encoded: drawing.DrawCurve(0.5, 1, 2, encoded, pen=0),
        lambda encoded: drawing.DrawLines(encoded, pen=0),
    ):
        pictures = [
            list(aliased.stroke(make(encode(points)), wide(3.0), PLACE, opaque=True))
            for encode in (Points.floats, Points.integers, Points.relative)
        ]
        assert pictures[0] and pictures[0] == pictures[1] == pictures[2]


def test_a_path_object_draws_like_the_record_of_its_shape():
    points = [(4, 4), (28, 6), (20, 24), (8, 20)]
    path = Path.create(points, (0, 1, 1, 0x81))
    stroked = pixels(aliased.stroke(fixed.DrawPath(0, path=0), wide(3.0), PLACE, opaque=True, path=path))
    assert stroked == lines(points, wide(3.0), closed=True)
    both = fixed.StrokeFillPath(0, 0, 0xFFFFFFFF, path=0)
    assert pixels(aliased.stroke(both, wide(3.0), PLACE, opaque=True, path=path)) == stroked
    assert pixels(aliased.fill(both, PLACE, path)) == polygon(points)


def test_refused_parameters_draw_nothing():
    points = Points.floats([(1, 1), (40, 4), (9, 40), (30, 30), (2, 20)])
    for record in (
        drawing.DrawBeziers(points, pen=0),
        drawing.DrawCurve(0.5, 0, 5, points, pen=0),
        drawing.DrawCurve(0.5, -1, 2, points, pen=0),
        drawing.DrawCurve(0.5, 2, 0, points, pen=0),
        drawing.DrawArc(0.0, 0.0, (1, 1, 30, 30), pen=0),
        drawing.DrawPie(0.0, 90.0, (1, 1, 30, 0), pen=0),
        drawing.DrawLines(Points.floats([(5, 5), (5, 5)]), pen=0),
    ):
        assert not list(aliased.stroke(record, wide(3.0), PLACE, opaque=True))


def test_a_full_turn_is_closed():
    ellipse = drawing.DrawEllipse((10, 10, 30, 20), pen=0)
    arc = drawing.DrawArc(0.0, 360.0, (10, 10, 30, 20), pen=0)
    covered = [pixels(aliased.stroke(record, wide(3.0), PLACE, opaque=True)) for record in (ellipse, arc)]
    assert len(covered[0] ^ covered[1]) <= 2


# Limits


def test_distant_geometry_costs_what_shows():
    # A few thousand dashes would show; billions are refused before any is cut.
    pen = wide(3.0, line_style=LineStyle.DOT)
    assert lines([(0, 10), (100_000, 10)], pen)
    with pytest.raises(ResourceLimitError):
        lines([(0, 10), (900_000_000, 10)], pen)
    assert lines([(0, 10), (900_000, 10)]) == block(0, 10, 64, 11)
    # GDI+ draws nothing that is larger than this.
    assert lines([(0, 10), (2.0**31, 10)]) == set()


@pytest.mark.parametrize("value", [inf, -inf, nan, f32(3e38), 2.0**-149])
def test_extreme_numbers_are_safe(value):
    points = [(value, 5), (20, value), (30, 30), (value, value)]
    polygon(points)
    for pen in wide(1.0), wide(3.0, dash_offset=value, line_style=1), wide(abs(value)), wide(3.0, miter_limit=value):
        lines(points, pen)
        lines([(5, 5), (30, 8), (6, 30)], pen)
        for angles in (value, 30.0), (30.0, value):
            list(aliased.stroke(drawing.DrawPie(*angles, (5, 5, 30, 20), pen=0), pen, PLACE, opaque=True))
    list(aliased.stroke(drawing.DrawCurve(value, 0, 3, Points.floats(points), pen=0), wide(3.0), PLACE, opaque=True))
    rectangle(value, 5, 10, 10)
    rectangle(5, 5, value, 10)


# Arithmetic


def test_arithmetic_rounds_down():
    """GDI+ sets the processor to round towards minus infinity."""
    numbers = Random(49)
    values = [f32(numbers.uniform(-1, 1) * 2.0 ** numbers.randint(-60, 60)) for _ in range(300)]
    values += [0.0, 1.0, -1.0, 2.0**-149, -(2.0**-149), 3.0, -3.0]
    for first in values:
        assert f32(first) == first
        for second in numbers.sample(values, 20):
            exact = Fraction(first), Fraction(second)
            assert_down(add(first, second), sum(exact))
            assert_down(sub(first, second), exact[0] - exact[1])
            assert_down(f32(first * second), exact[0] * exact[1])
            if second and abs(exact[0] / exact[1]) < 2**127:  # Within the range of a single.
                assert_down(divide(first, second), exact[0] / exact[1])
    for value in map(abs, values):
        rounded = root(value)
        assert Fraction(rounded) ** 2 <= Fraction(value) < Fraction(nextafter32(rounded)) ** 2
    # The double sum of these is 1.
    assert add(1.0, -(2.0**-149)) == 1 - 2.0**-24
    assert f32(1e39) < inf and f32(-1e39) == -inf


def nextafter32(value):
    bits = unpack("<i", pack("<f", value))[0] if value else 0
    if bits < 0:
        return unpack("<f", pack("<i", bits - 1))[0] if bits != -(2**31) + 1 else -0.0
    return unpack("<f", pack("<i", bits + 1))[0]


def assert_down(rounded, exact):
    assert Fraction(rounded) <= exact < Fraction(nextafter32(rounded)), (rounded, exact)


def test_a_tie_falls_below():
    """Seven steps of 5/7 come to just under 5, which keeps the last pixel on the row before."""
    assert lines([(32.5625, 3.0625), (36.0625, 5.5625)]) == {(33, 3), (34, 4), (35, 5), (36, 5)}


def test_bounds_that_gdiplus_reports():
    """GdipGetImageBounds on Windows, for frames in units of which one is 0.04 pixels."""
    unit = divide(f32(4.0 * float32(25.4)), 2540.0)
    assert (f32(unit * 200), f32(unit * -100)) == (7.999999523162842, -4.0)
    assert [add(f32(size * unit), 1) for size in (3175, 2375, 1250, 4250)] == [
        127.99999237060547,
        95.99999237060547,
        50.999996185302734,
        170.99998474121094,
    ]


def test_only_a_cut_line_stops_at_its_last_row():
    # The walk is one row further down than the last point at its last column.
    points = [(48.78125, 13.364583), (52.364583, 15.78125)]
    assert max(lines(points)) == (52, 16)
    beside = aliased.Stage(Matrix(), (0, 0, 53, 64))
    assert max(lines(points, stage=beside)) == (51, 15)
    boxes = []
    for inside, last in (True, (52, 16)), (False, (51, 15)):
        region = aliased.Stage(Matrix(), PLACE.clip, encloses=lambda box, inside=inside: boxes.append(box) or inside)
        assert max(lines(points, stage=region)) == last
    # The line with its pen of at least 1.42 pixels on each side, and a pixel more.
    assert boxes == [(47, 11, 55, 19)] * 2


def test_lines_make_a_winding_path():
    """An inset pen is cut off at the figure, whose inside includes the pentagon of a star."""
    star = [(20, 2), (30, 36), (2, 14), (38, 14), (10, 36)]
    inset = wide(40.0, alignment=PenAlignment.INSET)
    assert (20, 22) in lines(star, inset, closed=True)
    path = Path.create(star, (0, 1, 1, 1, 0x81))
    covered = pixels(aliased.stroke(fixed.DrawPath(0, path=0), inset, PLACE, opaque=True, path=path))
    assert (20, 22) not in covered
    assert lines(star, inset, closed=True) == polygon(star, winding=True)


def test_inset_strokes_of_one_path_can_cancel_out():
    pen = wide(3.0, alignment=PenAlignment.INSET)
    square = [(4, 4), (24, 4), (24, 24), (4, 24)]

    def stroked(points, types):
        record = fixed.DrawPath(0, path=0)
        return pixels(aliased.stroke(record, pen, PLACE, opaque=False, path=Path.create(points, types)))

    closed = (0, 1, 1, 0x81)
    alone = stroked(square, closed)
    line = stroked([(0, 14), (30, 14)], (0, 1))
    both = stroked([*square, (0, 14), (30, 14)], (*closed, 0, 1))
    assert alone == block(4, 4, 24, 24) - block(7, 7, 21, 21)
    assert both == alone ^ line
    # Whole pixels are the same as with one sample in each.
    smooth = aliased.stroke(
        fixed.DrawPath(0, path=0),
        pen,
        replace(PLACE, grid=WHOLE_PIXELS),
        opaque=False,
        path=Path.create([*square, (0, 14), (30, 14)], (*closed, 0, 1)),
    )
    assert both == pixels(span[:3] for span in smooth)


def test_round_joins_whose_halves_lie_on_different_sides():
    # The directions there and back are not quite opposite, after rounding. The stroke is visible at its near end.
    stage = replace(PLACE, matrix=Matrix(-1.0, 0.0, 0.0, 1.0, 90.0, 0.0), clip=(0, 0, 64, 160))
    points = Points.floats([(-134941952.0, 71.83720397949219), (43.605979919433594, 102.26929473876953)])
    pen = wide(float32(1.4), join=LineJoin.ROUND, end_cap=LineCap.ARROW_ANCHOR, alignment=PenAlignment.INSET)
    record = drawing.DrawLines(points, pen=0, closed=True)
    assert pixels(aliased.stroke(record, pen, stage, opaque=False)) <= block(0, 0, 64, 160)
