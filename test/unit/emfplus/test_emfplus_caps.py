"""Custom line caps: GDI+'s rules one at a time. The emfplus-custom fixtures hold them together."""

from dataclasses import replace

import pytest

from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.budget import GeometryBudget
from pillow_wmf.emfplus import Points, aliased, drawing, fixed
from pillow_wmf.emfplus.areas import Area
from pillow_wmf.emfplus.brushes import SolidBrush
from pillow_wmf.emfplus.constants import LineCap, LineJoin, LineStyle, UnitType
from pillow_wmf.emfplus.inks import SolidInk
from pillow_wmf.emfplus.linecaps import CapShape, reversed_outline
from pillow_wmf.emfplus.outline import Outline
from pillow_wmf.emfplus.paths import AdjustableArrowCap, CustomLineCap, Path
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.single import Matrix

PLACE = aliased.Stage(Matrix(), Area((0, 0, 64, 64)), SolidInk(0xFF000000))
# Across the line, and along it towards its end.
BOX = [(-2, 0), (-2, -3), (2, -3), (2, 0)]
ACROSS = [(0, 20), (40, 20)]


def path(points, *, closed=True):
    return Path.create(points, (0, *(1,) * (len(points) - 2), 0x81 if closed else 1))


def filled(points=BOX, inset=0.0, **fields):
    return CustomLineCap(0, inset, fill_path=path(points), **fields)


def stroked(points, inset=0.0, **fields):
    return CustomLineCap(0, inset, line_path=path(points, closed=False), **fields)


def pen(width, end=None, start=None, **fields):
    for name, cap in ("start", start), ("end", end):
        if cap is not None:
            fields |= {f"{name}_cap": LineCap.CUSTOM, f"custom_{name}_cap": cap}
    return Pen(width, SolidBrush(0xFF000000), **fields)


def lines(points, pen, stage=PLACE, closed=False):
    record = drawing.DrawLines(Points.floats(points), pen=0, closed=closed)
    return {(x, y) for y, start, end in aliased.stroke(record, pen, stage) for x in range(start, end)}


def block(left, top, right, bottom):
    return {(x, y) for x in range(left, right) for y in range(top, bottom)}


def test_a_filled_cap_is_in_pen_widths():
    assert lines(ACROSS, pen(2.0, filled(inset=3.0))) == block(0, 19, 34, 21) | block(34, 16, 40, 24)
    assert lines(ACROSS, pen(2.0, start=filled(inset=3.0))) == block(0, 16, 6, 24) | block(6, 19, 40, 21)
    half = filled(inset=3.0, width_scale=0.5)
    assert lines(ACROSS, pen(4.0, half)) == block(0, 18, 34, 22) | block(34, 16, 40, 24)


def test_the_line_ends_at_the_base_inset():
    bar = [(-2, -2.5), (-2, -3), (2, -3), (2, -2.5)]
    for inset, end in (1.0, 38), (0.0, 40), (-1.0, 42):
        covered = lines(ACROSS, pen(2.0, filled(bar, inset)))
        assert covered == block(0, 19, end, 21) | block(34, 16, 35, 24)


def test_a_cap_that_turns_against_the_line_makes_a_hole():
    with_line, against = filled(), filled(BOX[::-1])
    covered = [lines(ACROSS, pen(2.0, cap)) for cap in (with_line, against)]
    whole = block(0, 19, 40, 21) | block(34, 16, 40, 24)
    assert sorted(map(len, covered)) == [len(whole) - 12, len(whole)]
    assert whole - min(covered, key=len) == block(34, 19, 40, 21)


def test_a_mirrored_pen_turns_its_caps_each_time():
    mirrored = pen(2.0, filled(), transform=(1.0, 0.0, 0.0, -1.0, 0.0, 0.0))
    first, second, third = (lines(ACROSS, mirrored) for _ in range(3))
    assert first == third != second
    # Figures without ends count as well, but not what is out of sight, and built-in caps are always new.
    lines([(2, 2), (9, 2), (9, 9)], mirrored, closed=True)
    lines([(200, 2), (209, 2)], mirrored)
    assert lines(ACROSS, mirrored) == first
    assert lines(ACROSS, replace(mirrored)) == first
    diamond = replace(mirrored, end_cap=LineCap.DIAMOND_ANCHOR)
    assert lines(ACROSS, diamond) == lines(ACROSS, diamond)


def test_filled_caps_have_a_least_size_and_stroked_ones_do_not():
    thin = lines(ACROSS, pen(0.5, filled(inset=3.0)))
    assert block(34, 16, 40, 24) <= thin
    open_box = lines(ACROSS, pen(0.5, stroked([(-8, 0), (8, 0)])))
    assert {y for x, y in open_box if x > 30} <= set(range(15, 25))
    for least in (0.0, 1e-30):
        assert block(34, 16, 40, 24) <= lines(ACROSS, pen(least, filled(inset=3.0)))
    # A pen without a width has no stroked caps, and one of a negative width is as wide as one of width 1.
    bare = lines(ACROSS, pen(0.0))
    assert lines(ACROSS, pen(0.0, stroked([(-8, 0), (8, 0)]))) <= bare
    assert lines(ACROSS, pen(-1.0, stroked([(-8, 0), (8, 0)]))) == lines(ACROSS, pen(1.0, stroked([(-8, 0), (8, 0)])))
    # A cap that a negative width scale turns has no stroke either, but the line still makes room for it.
    turned = lines(ACROSS, pen(1.0, stroked([(-8, 0), (8, 0)], inset=3.0, width_scale=-1.0)))
    assert turned < lines(ACROSS, pen(1.0)) and max(x for x, _ in turned) < 38


def test_a_stroked_cap_has_joins_and_caps_but_no_limit_of_its_own():
    corner = [(-2, 0), (0, 0), (0, -2)]

    def drawn(**fields):
        return lines(ACROSS, pen(4.0, stroked(corner, **fields)))

    bevel, round_, miter = (drawn(join=join) for join in (LineJoin.BEVEL, LineJoin.ROUND, LineJoin.MITER))
    assert bevel < round_ < miter
    assert drawn(miter_limit=1.0) == miter
    assert drawn() < drawn(start_cap=LineCap.SQUARE)
    # One kind of caps has shapes itself, which are left out.
    assert drawn(start_cap=LineCap.ARROW_ANCHOR) == drawn()


def test_a_cap_with_both_paths_shows_the_stroked_one():
    both = CustomLineCap(0, 3.0, path(BOX), path([(-2, 0), (2, 0)], closed=False))
    stroke = CustomLineCap(0, 3.0, None, both.line_path)
    covered = lines(ACROSS, pen(2.0, both))
    assert (36, 17) not in covered and (39, 17) in covered
    assert len(covered) < len(lines(ACROSS, pen(2.0, stroke)))


def test_a_hot_spot_moves_a_cap_that_is_not_of_size_one():
    def extent(width, spot):
        covered = lines(ACROSS, pen(width, filled(inset=3.0, fill_hot_spot=spot)))
        return max(x for x, y in covered), min(y for x, y in covered)

    assert extent(3.0, (0, 1)) == (extent(3.0, (0, 0))[0] - 4, extent(3.0, (0, 0))[1])
    assert extent(3.0, (1, 0))[1] != extent(3.0, (0, 0))[1]


def test_adjustable_arrows():
    arrow = CapShape.of(AdjustableArrowCap(4.0, 6.0))
    assert arrow.fill.points == ((2, -6), (0, 0), (-2, -6)) and arrow.fill.types == b"\0\1\x81"
    assert arrow.inset == 1.5 and arrow.fill_depth == 6 and not arrow.stroke.points
    moved = CapShape.of(AdjustableArrowCap(4.0, 6.0, 2.0))
    assert moved.fill.points[3] == (0, -4) and moved.fill_depth == 4
    unfilled = CapShape.of(AdjustableArrowCap(4.0, 6.0, 2.0, 0))
    assert unfilled.stroke.points == arrow.fill.points and unfilled.stroke.types == b"\0\1\1"
    assert not unfilled.fill.points and unfilled.stroke_depth == 0
    assert CapShape.of(AdjustableArrowCap(0.0, 6.0)).inset == 0


def test_arrows_reach_the_end_of_the_line():
    for width in (1.0, 2.0, 5.0):
        for fill in (0, 1):
            covered = lines(ACROSS, pen(width, AdjustableArrowCap(4, 4, filled=fill)))
            assert 38 <= max(x for x, y in covered) <= (39 if fill else 40 + 1.2 * width)


def test_only_open_figures_have_caps():
    cap = filled(inset=3.0)
    triangle = [(10, 10), (40, 10), (40, 40)]
    assert lines(triangle, pen(4.0, cap, cap), closed=True) == lines(triangle, pen(4.0), closed=True)
    # A custom cap without an object is none, and one that is not chosen has no effect.
    assert lines(triangle, pen(4.0, end_cap=LineCap.CUSTOM)) == lines(triangle, pen(4.0))
    assert lines(triangle, replace(pen(4.0, cap), end_cap=LineCap.ROUND)) == lines(
        triangle, pen(4.0, end_cap=LineCap.ROUND)
    )


def test_dashes_begin_where_the_cap_ends():
    covered = lines([(40, 20), (0, 20)], pen(2.0, start=filled(inset=3.0), line_style=LineStyle.DASH))
    row = {x for x, y in covered if y == 20}
    assert set(range(28, 40)) <= row and row.isdisjoint((26, 27))


def test_caps_ignore_the_unit_of_the_width():
    inches = lines(ACROSS, pen(2.0, filled(inset=3.0), unit=UnitType.INCH))
    assert block(34, 16, 40, 24) <= inches


def test_the_estimated_reach_decides_whether_a_line_shows():
    """GDI+ takes the left and upper edges of a stroked cap for all of them."""
    clip = 20, 0, 40, 64
    left, right = (stroked([(0, 0), (u, 0)], join=LineJoin.BEVEL) for u in (-9, 9))
    assert CapShape.of(left).reach(2.0) > 18 > CapShape.of(right).reach(2.0)
    for x, cap, shown in (9, left, True), (51, right, False), (40, right, True):
        line = [(x, 40), (x, 20)]
        assert lines(line, pen(2.0, cap)) & block(*clip)
        assert bool(lines(line, pen(2.0, cap), replace(PLACE, area=Area(clip)))) is shown


def test_the_reach_of_a_miter_depends_on_the_sharpest_angle():
    sharp, blunt = ([(-u, -9), (0, 0), (u, -9)] for u in (0.5, 9))
    far, near = (CapShape.of(stroked(points, miter_limit=50.0)).reach(2.0) for points in (sharp, blunt))
    assert far > near
    assert CapShape.of(stroked(sharp, miter_limit=1.0)).reach(2.0) < near
    assert CapShape.of(stroked([(1, 1), (1, 1)])).reach(0.0) == 0
    assert CapShape().reach(5.0) == 0


def test_reversed_outlines():
    outline = Outline(tuple((i, i) for i in range(9)), b"\0\x11\1\x13\x13\x93\0\1\x81")
    assert reversed_outline(outline).points == outline.points[::-1]
    assert reversed_outline(outline).types == b"\0\1\x81\x10\x13\x13\x13\1\x81"


def test_many_ends_with_large_caps_are_limited():
    count = 2000
    many = CustomLineCap(0, 0.0, path([(i % 7, -(i % 5)) for i in range(count)]))
    points = [(x, y) for i in range(count) for x, y in ((5, i % 60), (50, i % 60))]
    record = fixed.DrawPath(0, path=0)
    figures = Path.create(points, (0, 1) * count)
    with GeometryBudget(100_000).activate(), pytest.raises(ResourceLimitError, match="point limit"):
        list(aliased.stroke(record, pen(2.0, many, many), PLACE, named=figures))
