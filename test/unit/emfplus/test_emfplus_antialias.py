"""Anti-aliased EMF+ shapes: GDI+'s rules one at a time. The fixtures of test/compatibility hold them together."""

from array import array
from dataclasses import replace
from fractions import Fraction
from math import floor
from random import Random

import pytest
from PIL import Image

from pillow_wmf.budget import GeometryBudget
from pillow_wmf.emfplus import Points, aliased, drawing, fixed
from pillow_wmf.emfplus.antialias import EIGHT_BY_EIGHT, EIGHT_BY_FOUR, WHOLE_PIXELS, Grid, coverage, grid_of
from pillow_wmf.emfplus.areas import Area, Bands
from pillow_wmf.emfplus.blending import LONG_RUN, covered, paint, premultiplied, tables
from pillow_wmf.emfplus.brushes import SolidBrush
from pillow_wmf.emfplus.compositing import SOURCE_OVER, Compositing
from pillow_wmf.emfplus.constants import LineStyle, PenAlignment
from pillow_wmf.emfplus.inks import SolidInk
from pillow_wmf.emfplus.paths import Path
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.pixel_outlines import pixel_outlines
from pillow_wmf.emfplus.single import Matrix
from pillow_wmf.geometry import coverage_spans

BLACK = SolidBrush(0xFF000000)
PLACE = aliased.Stage(Matrix(), Area((0, 0, 64, 64)), SolidInk(0xFF000000), grid=EIGHT_BY_FOUR)
GRIDS = EIGHT_BY_FOUR, EIGHT_BY_EIGHT


def covers(spans):
    """Coverage by pixel. Runs are ordered, joined, and never empty."""
    result, last = {}, None
    for y, start, end, amount in spans:
        assert start < end and amount > 0
        if last:
            assert (y, start) >= last[:2] and (y, start, amount) != last
        last = y, end, amount
        result.update(((x, y), amount) for x in range(start, end))
    return result


def rectangle(x, y, width, height, stage=PLACE):
    return covers(aliased.fill(drawing.FillRects(0, ((x, y, width, height),), color_brush=True), stage))


def lines(points, pen, stage=PLACE, *, closed=False):
    record = drawing.DrawLines(Points.floats(points), pen=0, closed=closed)
    return covers(aliased.stroke(record, pen, stage))


def test_grids_of_the_smoothing_modes():
    assert [grid_of(mode) for mode in range(6)] == [None, None, EIGHT_BY_FOUR, None, EIGHT_BY_FOUR, EIGHT_BY_EIGHT]
    assert {grid_of(mode) for mode in range(6, 16)} == {WHOLE_PIXELS}


@pytest.mark.parametrize("grid", GRIDS)
def test_whole_coordinates_are_the_middle_of_pixels(grid):
    full = grid.full
    covered_pixels = rectangle(2, 3, 3, 2, replace(PLACE, grid=grid))
    assert covered_pixels[3, 4] == full
    assert covered_pixels[2, 4] == covered_pixels[5, 4] == covered_pixels[3, 3] == covered_pixels[3, 5] == full // 2
    assert covered_pixels[2, 3] == full // 4
    assert len(covered_pixels) == 4 * 3


def test_half_pixel_offset_puts_whole_coordinates_on_the_edges_of_pixels():
    shifted = replace(PLACE, matrix=Matrix(dx=-0.5, dy=-0.5))
    assert rectangle(2, 3, 3, 2, shifted) == {(x, y): 32 for x in (2, 3, 4) for y in (3, 4)}


@pytest.mark.parametrize("grid", GRIDS)
@pytest.mark.parametrize("winding", (False, True))
def test_coverage_counts_samples(grid, winding):
    random = Random(5)
    for _ in range(60):
        figures = [
            [(random.randrange(-60, 160), random.randrange(-60, 160)) for _ in range(random.randrange(3, 8))]
            for _ in range(random.randrange(1, 3))
        ]
        clip = random.randrange(-2, 2), random.randrange(-2, 2), random.randrange(3, 7), random.randrange(3, 7)
        expected = {}
        for x in range(clip[0] * 8, clip[2] * 8):
            for y in range(clip[1] * grid.rows, clip[3] * grid.rows):
                # Where the sample is, in sixteenths of a pixel.
                u, v = 2 * x - 8, Fraction(16 * y, grid.rows) - 8
                turns = 0
                for figure in figures:
                    for (x1, y1), (x2, y2) in zip(figure, figure[1:] + figure[:1], strict=True):
                        if (y1 < v) != (y2 < v) and x1 + (v - y1) * (x2 - x1) / (y2 - y1) <= u:
                            turns += 1 if y2 > y1 else -1
                # A sample on an upper edge is inside, one on a lower edge is not.
                if turns if winding else turns % 2:
                    pixel = x // 8, floor(Fraction(y, grid.rows))
                    expected[pixel] = expected.get(pixel, 0) + 1
        assert covers(coverage(figures, winding, clip, grid)) == expected


def test_upright_shapes_do_not_round_by_themselves():
    box = rectangle(2.04, 3, 3, 2)
    corners = Points.floats([(2.04, 3), (5.04, 3), (5.04, 5), (2.04, 5)])
    assert covers(aliased.fill(drawing.FillPolygon(0, corners, color_brush=True), PLACE)) == box
    assert box != rectangle(2, 3, 3, 2)


def test_rectangles_of_one_record_blend_twice():
    record = drawing.FillRects(0, ((2, 2, 5, 5), (4, 4, 5, 5)), color_brush=True)
    spans = list(aliased.fill(record, PLACE))
    assert sum(y == 5 and start <= 5 < end for y, start, end, _ in spans) == 2


def test_shapes_smaller_than_a_sample_may_vanish():
    assert rectangle(10.02, 10, 0.04, 5) == {}
    assert sum(rectangle(10.05, 10.05, 0.13, 0.26).values()) == 1


def test_opaque_thin_lines_are_outlines():
    points = [(3.2, 4.1), (20, 9), (11, 18)]
    for pen in Pen(1.0, BLACK), Pen(1.0, BLACK, line_style=LineStyle.DASH):
        assert lines(points, pen) == lines(points, pen, replace(PLACE, ink=SolidInk(0x80000000)))
    # The outline of a level line through the middle of pixels is one pixel high.
    assert lines([(3, 5), (9, 5)], Pen(0.0, BLACK))[6, 5] == 32


def test_unknown_modes_fill_whole_pixels_without_the_rule_of_rectangles():
    stage = replace(PLACE, grid=WHOLE_PIXELS)
    plain = replace(PLACE, grid=None)

    def left(stage):
        return min(span[1] for span in aliased.fill(drawing.FillRects(0, ((2.02, 3, 3, 2),), color_brush=True), stage))

    assert left(plain) == 2 and left(stage) == 3
    assert rectangle(2, 3, 3, 2, stage) == {(x, y): 1 for x in (2, 3, 4) for y in (3, 4)}


def test_work_follows_the_visible_pixels():
    far = 4e6
    assert len(list(aliased.fill(drawing.FillEllipse(0, (-far, -far, 2 * far, 2 * far), color_brush=True), PLACE)))
    assert rectangle(-far, -far, 2 * far, 2 * far) == {(x, y): 32 for x in range(64) for y in range(64)}


# Inset pens


def pixels_of(figures, *, winding=True):
    scaled = tuple([(16 * x, 16 * y) for x, y in figure] for figure in figures)
    return {
        (x, y)
        for y, start, end in coverage_spans(scaled, -1, -1, 40, 40, fill_mode=2 if winding else 1)
        for x in range(start, end)
    }


def test_outline_of_one_rectangle_keeps_its_corners():
    assert pixel_outlines([(3, 2, 7), (4, 2, 7)]) == [[(2, 3), (7, 3), (7, 5), (2, 5)]]
    assert pixel_outlines([]) == []


def test_outlines_cut_the_corners_of_small_steps():
    assert pixel_outlines([(0, 0, 1), (1, 0, 2), (2, 0, 3)]) == [[(0, 0), (0, 3), (3, 2), (1, 0)]]
    # Two pixels are too far for a cut.
    assert len(pixel_outlines([(0, 0, 2), (1, 0, 2), (2, 0, 4), (3, 0, 4)])[0]) == 6


def test_holes_turn_the_other_way():
    ring = [(0, 0, 9), *((y, *part) for y in range(1, 8) for part in ((0, 1), (8, 9))), (8, 0, 9)]
    outer, hole = pixel_outlines(ring)
    assert pixels_of([outer, hole]) == {(x, y) for y, start, end in ring for x in range(start, end)}
    assert pixels_of([hole, outer]) != pixels_of([hole[::-1], outer])


def test_outlines_cover_the_same_whole_pixels():
    random = Random(3)
    for _ in range(200):
        size, density = random.randrange(1, 12), random.random()
        spans = []
        for y in range(size):
            row = [random.random() < density for _ in range(size)] + [False]
            start = None
            for x, inside in enumerate(row):
                if inside and start is None:
                    start = x
                elif not inside and start is not None:
                    spans.append((y, start, x))
                    start = None
        expected = {(x, y) for y, start, end in spans for x in range(start, end)}
        for winding in (False, True):
            assert pixels_of(pixel_outlines(spans, winding=winding), winding=winding) == expected


def test_inset_pens_stay_inside_and_show_half_pixels():
    record = drawing.DrawRects(((4, 4, 20, 12),), pen=0)
    pen = Pen(2.0, BLACK, alignment=PenAlignment.INSET)
    found = covers(aliased.stroke(record, pen, PLACE))
    assert found[4, 10] == 16 and found[5, 10] == 32 and found[6, 10] == 16 and (7, 10) not in found
    # Without anti-aliasing, the same pixels are whole.
    whole = covers(aliased.stroke(record, pen, replace(PLACE, grid=WHOLE_PIXELS)))
    plain = aliased.stroke(record, pen, replace(PLACE, grid=None))
    assert whole == {(x, y): 1 for y, start, end in plain for x in range(start, end)}


def test_inset_pens_look_at_each_pixel_once_for_all_figures():
    pen = Pen(2.0, BLACK, alignment=PenAlignment.INSET)
    corners = [(40 * at + x, y) for at in range(300) for x, y in ((1, 1), (9, 1000), (30, 1))]
    path = Path.create(corners, [0, 1, 0x81] * 300)
    record = fixed.DrawPath(0, path=0)
    place = replace(PLACE, area=Area((0, 0, 12000, 1000)))
    with GeometryBudget(1_000_000).activate():  # Once for each figure would be 300 times 1000 rows.
        found = covers(aliased.stroke(record, pen, place, named=path))
    one = covers(aliased.stroke(record, pen, place, named=Path.create(corners[:3], [0, 1, 0x81])))
    assert found == {(x + 40 * at, y): cover for (x, y), cover in one.items() for at in range(300)}


def test_outlines_of_rows_that_are_alike_have_no_corners_between_them():
    high = 1 << 22
    bands = Bands()
    bands.add(-high, 0, array("i", (2, 7)))
    bands.add(0, high, array("i", (2, 4, 5, 7)))
    with GeometryBudget(100).activate():
        (outline,) = pixel_outlines(Area.of(bands))
    assert sorted(outline) == sorted(
        [(2, -high), (7, -high), (7, high), (5, high), (5, 0), (4, 0), (4, high), (2, high)]
    )


@pytest.mark.parametrize("place", (PLACE, replace(PLACE, grid=None)))
def test_inset_pens_draw_figures_far_larger_than_the_picture(place):
    """Two frames, the inner one a hole, whose sides run through the picture."""
    pen = Pen(2.0, BLACK, alignment=PenAlignment.INSET)

    def drawn(reach):
        frames = [
            (4, -reach),
            (30, -reach),
            (30, reach),
            (4, reach),
            (12, -reach),
            (12, reach),
            (22, reach),
            (22, -reach),
        ]
        path = Path.create(frames, [0, 1, 1, 0x81] * 2)
        with GeometryBudget(100_000).activate():
            return [
                span for span in aliased.stroke(fixed.DrawPath(0, path=0), pen, place, named=path) if 0 <= span[0] < 30
            ]

    assert drawn(4e6) == drawn(100) != []


def test_inset_pens_look_at_all_rows_of_a_figure_that_the_budget_allows():
    """Only one that would be refused is approximated by the rows near the picture, which moves a side of this one."""
    pen = Pen(8.0, BLACK, alignment=PenAlignment.INSET)
    points = [(17.3, -2891.7), (66.7, -3948.5), (30.3, 3186.4), (-11.9, 434.2), (41.7, -3672.8), (17.9, 1627.8)]
    path = Path.create(points, [0, 1, 1, 1, 1, 0x81])

    def drawn(points, area=PLACE.area):
        with GeometryBudget(points).activate():
            spans = list(aliased.stroke(fixed.DrawPath(0, path=0), pen, replace(PLACE, area=area), named=path))
        return [span for span in spans if 0 <= span[0] < 64]

    # Rows in the picture cost nothing, so in one as high as the figure they all count.
    exact = drawn(1000, Area((0, -4000, 64, 4000)))
    assert drawn(60_000) == exact
    assert len(drawn(20_000)) == len(exact) and drawn(20_000) != exact


# Blending


def test_coverage_reduces_colours_to_the_nearest_value():
    assert premultiplied(0x80FF8001) == (128, 128, 64, 1)
    assert covered((255, 128, 64, 1), 1, EIGHT_BY_FOUR) == (8, 4, 2, 0)
    assert covered((255, 128, 64, 1), 32, EIGHT_BY_EIGHT) == (128, 64, 32, 1)
    assert covered((255, 128, 64, 1), 32, EIGHT_BY_FOUR) == (255, 128, 64, 1)


def test_paint_blends_over_what_is_there():
    image = Image.new("RGB", (4, 1), (200, 100, 0))
    paint(image, [(0, 0, 1, 16), (0, 1, 2, 32)], 0xFF0000FF, EIGHT_BY_FOUR)
    paint(image, [(0, 2, 3, 32)], 0x80FFFFFF, EIGHT_BY_FOUR)
    paint(image, [(0, 3, 4, 32)], 0x00FFFFFF, EIGHT_BY_FOUR)
    assert list(image.get_flattened_data()) == [(100, 50, 128), (0, 0, 255), (228, 178, 128), (200, 100, 0)]


@pytest.mark.parametrize("color", (0xFF305080, 0x47F0A010))
def test_paint_does_the_same_for_long_runs_as_for_single_pixels(color):
    random = Random(9)
    size = 3 * LONG_RUN, 12
    background = Image.frombytes("RGB", size, random.randbytes(3 * size[0] * size[1]))
    spans = []
    for _ in range(3):  # As for three rectangles, which overlap.
        left, right = random.randrange(8), size[0] - random.randrange(8)
        for y in range(random.randrange(4), 12):
            amount = 32 if y % 5 else 11
            spans += [(y, left, left + 1, 7), (y, left + 1, right, amount)]
    expected, found = background.copy(), background.copy()
    paint(found, spans, color, EIGHT_BY_FOUR)
    for y, start, end, amount in spans:
        for x in range(start, end):
            paint(expected, [(y, x, x + 1, amount)], color, EIGHT_BY_FOUR)
    assert found.tobytes() == expected.tobytes()


def test_grid_counts_its_samples():
    assert (Grid(8, 4).full, Grid(8, 8).full, WHOLE_PIXELS.full) == (32, 64, 1)


@pytest.mark.parametrize("compositing", (SOURCE_OVER, Compositing(gamma=True)))
def test_tables_give_what_each_value_becomes(compositing):
    for color in (
        (0, 0, 0, 0),
        (1, 1, 0, 1),
        (100, 0, 50, 100),
        (254, 254, 3, 127),
        (255, 255, 0, 9),
        (90, 200, 91, 7),
    ):
        alpha, *channels = color
        pixel = bytes((*reversed(channels), alpha))
        made = tables(color, compositing)
        for value in range(256):
            blue, green, red, _ = compositing.combined(pixel, bytes((value, value, value, 255)))
            assert (red, green, blue) == tuple(table[value] for table in made)
