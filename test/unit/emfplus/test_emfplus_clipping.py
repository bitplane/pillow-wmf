"""Areas of pixels, clips and region objects."""

import json
from dataclasses import replace
from math import inf, nan
from pathlib import Path as File
from random import Random

import pytest

from pillow_wmf import play
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.budget import GeometryBudget
from pillow_wmf.emfplus import Graphics, Payload, Points, Writer, aliased, fixed, hairline
from pillow_wmf.emfplus.antialias import EIGHT_BY_FOUR
from pillow_wmf.emfplus.areas import EMPTY, REACH, UNLIMITED, Area
from pillow_wmf.emfplus.brushes import SolidBrush
from pillow_wmf.emfplus.clipping import Clipping, region_area
from pillow_wmf.emfplus.constants import CombineMode, RegionNodeType, SmoothingMode
from pillow_wmf.emfplus.drawing import DrawLines, FillEllipse, FillRects
from pillow_wmf.emfplus.inks import SolidInk
from pillow_wmf.emfplus.paths import Path
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.regions import Region, RegionNode
from pillow_wmf.emfplus.single import IDENTITY, Matrix
from pillow_wmf.emfplus.stream import ObjectAssembler
from pillow_wmf.emfplus.system import Object
from pillow_wmf.geometry import coverage_spans
from pillow_wmf.mapping import ReferenceDevice

REPLACE, INTERSECT, UNION, XOR, EXCLUDE, COMPLEMENT = CombineMode
SETS = {
    INTERSECT: set.intersection,
    UNION: set.union,
    XOR: set.symmetric_difference,
    EXCLUDE: set.difference,
    COMPLEMENT: lambda first, second: second - first,
}
SIZE = 24
WINDOW = 0, 0, SIZE, SIZE
TARGET = Area(WINDOW)
RECORDED = json.loads(File(__file__).with_name("recorded_regions.json").read_text())
RED, WHITE = (255, 0, 0), (255, 255, 255)
TRIANGLE = (0, 1, 0x81)


def pixels(spans):
    return {(x, y) for y, start, end, *_ in spans for x in range(start, end)}


def block(left, top, right, bottom):
    return {(x, y) for x in range(left, right) for y in range(top, bottom)}


def ragged(random, parts=6):
    area = EMPTY
    for _ in range(random.randint(1, parts)):
        x, y = random.randrange(SIZE), random.randrange(SIZE)
        part = Area.rectangle(x, y, x + random.randint(1, 12), y + random.randint(1, 12))
        area = area.combine(random.choice((UNION, UNION, XOR, EXCLUDE)), part)
    return area & TARGET


def rectangles(area):
    return [[left, top, right, bottom] for top, bottom, spans in area.bands_from(area.box[1]) for left, right in spans]


# Areas


def test_combinations_are_those_of_sets_of_pixels():
    random = Random(50)
    for _ in range(300):
        first, second = ragged(random), ragged(random)
        for mode, combined in SETS.items():
            area = first.combine(mode, second)
            expected = combined(pixels(first), pixels(second))
            assert pixels(area) == expected
            # The same pixels are always the same bands, however they came about.
            assert area == Area.rows((y, x, x + 1) for y, x in sorted((y, x) for x, y in expected))


def test_combinations_with_everything_and_nothing():
    some = Area.rectangle(2, 3, 9, 8).combine(UNION, Area.rectangle(5, 6, 14, 12))
    rest = UNLIMITED.combine(EXCLUDE, some)
    for mode, everything, nothing, first in (
        (INTERSECT, some, EMPTY, some),
        (UNION, UNLIMITED, some, UNLIMITED),
        (XOR, rest, some, rest),
        (EXCLUDE, EMPTY, some, rest),
        (COMPLEMENT, rest, EMPTY, EMPTY),
    ):
        assert some.combine(mode, UNLIMITED) == everything
        assert some.combine(mode, EMPTY) == nothing
        assert UNLIMITED.combine(mode, some) == first
    assert not rest.unlimited and rest.box == UNLIMITED.box
    assert pixels(rest & TARGET) == block(*WINDOW) - pixels(some)
    assert some.combine(6, UNLIMITED) is some


def test_rectangles_without_limits():
    assert Area.rectangle(0, 5, 2 * REACH, 9) == UNLIMITED
    assert Area.rectangle(0, 5, 2 * REACH - 1, 9).box == (0, 5, 2 * REACH - 1, 9)
    assert Area.rectangle(-REACH - 10, 5, 20, 9).box == (-REACH, 5, 20, 9)
    assert Area.rectangle(-2 * REACH, 5, 0, 9) == UNLIMITED
    assert Area.rectangle(5, 5, 5, 9) == EMPTY == Area.rectangle(5, 9, 2 * REACH, 5)


def test_runs_are_split_only_where_the_area_ends():
    area = Area.rectangle(2, 2, 6, 5).combine(UNION, Area.rectangle(6, 3, 9, 5))
    area = area.combine(UNION, Area.rectangle(12, 4, 14, 8))
    assert [list(area.runs(y, 0, 20)) for y in (1, 2, 3, 4, 7, 8)] == [
        [],
        [(2, 6)],
        [(2, 9)],
        [(2, 9), (12, 14)],
        [(12, 14)],
        [],
    ]
    assert list(area.runs(4, 8, 13)) == [(8, 9), (12, 13)]
    assert list(area.runs(4, 9, 12)) == []
    # What follows the end of a span, such as its coverage, is that of its parts.
    assert list(area.clip([(4, 5, 13, "some"), (2, 0, 3, "less"), (9, 0, 20, "none")])) == [
        (4, 5, 9, "some"),
        (4, 12, 13, "some"),
        (2, 2, 3, "less"),
    ]


def test_a_box_is_enclosed_by_one_span_of_one_band():
    area = Area.rectangle(0, 0, 10, 10).combine(UNION, Area.rectangle(0, 10, 12, 20))
    assert area.encloses((1, 1, 10, 10)) and area.encloses((0, 10, 12, 20))
    assert not area.encloses((1, 8, 5, 12))  # Every pixel is inside, but in two bands.
    assert not area.encloses((1, 1, 11, 5))
    assert Area(WINDOW).encloses(WINDOW) and UNLIMITED.encloses((-(2**30), 0, 2**30, 1))


# What GDI+ itself wrote for GDI


@pytest.mark.parametrize("case", RECORDED["fills"])
def test_filled_regions_that_gdi_plus_recorded(case):
    """The rectangles of the FillRgn records, in the same order."""
    region = Object(object_id=0, object_type=4, data=bytes.fromhex(case["object"])).decode()
    assert rectangles(region_area(region, IDENTITY, (0, 0, 128, 128))) == case["rectangles"]


def test_clips_that_gdi_plus_recorded():
    """The paths that it selected as the clip after each change."""
    assembler, objects, clipping = ObjectAssembler(), {}, Clipping.within(Area((0, 0, 128, 128)))
    for case in RECORDED["clips"]:
        for record in Payload.from_bytes(b"EMF+" + b"".join(map(bytes.fromhex, case["records"]))).records:
            record = assembler.add(record)
            match record:
                case Object():
                    objects[record.object_id] = record.decode()
                case fixed.SetClipRect():
                    clipping = clipping.set_rectangle(record.rect, record.combine, IDENTITY)
                case fixed.SetClipPath():
                    clipping = clipping.set_path(objects[record.path], record.combine, IDENTITY)
                case fixed.SetClipRegion():
                    clipping = clipping.set_region(objects[record.region], record.combine, IDENTITY)
                case fixed.OffsetClip():
                    clipping = clipping.offset(record.dx, record.dy, IDENTITY)
                case fixed.ResetClip():
                    clipping = clipping.reset()
        outline = tuple([(16 * x, 16 * y) for x, y in figure] for figure in case["outline"])
        assert pixels(clipping.area) == pixels(coverage_spans(outline, 0, 0, 128, 128, fill_mode=1))


# Clips


def clipped(*changes, matrix=IDENTITY):
    """The clip after (method, arguments) changes."""
    clipping = Clipping.within(TARGET)
    for name, *arguments in changes:
        clipping = getattr(clipping, name)(*arguments, matrix)
    return clipping


def rect(*values, mode=REPLACE):
    return "set_rectangle", values, mode


def test_sides_round_to_the_nearest_sixteenth_first():
    for side, start in ((4.0, 4), (4.03125 - 1 / 512, 4), (4.03125, 5), (4.5, 5)):
        assert clipped(rect(side, 2.0, 8.0, 2.0)).area.box[0] == start
        # Any other path with straight sides, though a fill rounds its points up to a sixteenth.
        corners = [(side, 2.0), (side, 6.0), (12.0, 2.0)]
        assert clipped(("set_path", Path.create(corners, TRIANGLE), REPLACE)).area.box[0] == start
    side = 4.0 + 1 / 64
    bent = [(side, 2.0), (side, 6.0), (side + 1, 6.0), (side + 2, 6.0), (12.0, 2.0)]
    assert clipped(("set_path", Path.create(bent, (0, 1, 3, 3, 0x83)), REPLACE)).area.box[0] == 5


def test_rectangles_in_files():
    whole = TARGET
    for values, mode, area in (
        ((4.0, 4.0, 5.0, 6.0), REPLACE, Area((4, 4, 9, 10))),
        ((4.0, 4.0, 0.0, 6.0), REPLACE, EMPTY),
        ((4.0, 4.0, 1e-8, 6.0), EXCLUDE, whole),
        ((4.0, 4.0, 1e7, 6.0), REPLACE, whole),  # So wide that its height does not matter.
        ((-1e7, 4.0, 1e7 + 8, 6.0), REPLACE, whole),
        ((-4194310.0, 4.0, 4194320.0, 6.0), REPLACE, Area((0, 4, 10, 10))),
        ((-1e9, -1e9, 2e9, 2e9), EXCLUDE, EMPTY),
        ((nan, 4.0, 5.0, 6.0), REPLACE, EMPTY),
        ((4.0, 4.0, nan, 6.0), UNION, whole),
        ((inf, 4.0, 5.0, 6.0), INTERSECT, EMPTY),
        ((4.0, 4.0, 5.0, 6.0), 9, whole),  # No combination.
    ):
        assert clipped(rect(*values, mode=mode)).area == area, (values, mode)


def test_a_reversed_rectangle_is_put_in_order_too_late():
    """Without a transform GDI+ takes the pixels of a new clip from the sides as they are."""
    reversed_ = rect(9.0, 10.0, -5.0, -6.0)
    ordered = Area((4, 4, 9, 10))
    assert clipped(reversed_).area == EMPTY
    assert clipped(reversed_).inner == ordered
    assert clipped(rect(0.0, 0.0, 20.0, 20.0), (*reversed_[:2], INTERSECT)).area == ordered
    moved = clipped(reversed_, matrix=Matrix(dx=1.0))
    assert moved.area == Area((5, 4, 10, 10))


def test_combined_clips():
    first, second = rect(2.0, 2.0, 8.0, 8.0), block(6, 6, 14, 12)
    star = Path.create([(3, 1), (20, 8), (5, 20)], TRIANGLE)
    area = region_area(Region.path(star), IDENTITY, WINDOW)
    for mode, combined in SETS.items():
        for last, pixels_ in (
            (rect(6.0, 6.0, 8.0, 6.0, mode=mode), second),
            (("set_path", star, mode), pixels(area)),
            (("set_region", Region.path(star), mode), pixels(area)),
        ):
            assert pixels(clipped(first, last).area) == combined(block(2, 2, 10, 10), pixels_)


def test_a_moved_clip_gets_new_pixels():
    thin = clipped(rect(4.1, 2.0, 0.5, 4.0))
    assert thin.area == EMPTY
    assert thin.offset(0.5, 0.0, IDENTITY).area == Area((5, 2, 6, 6))
    # By a vector of the world, and from where the target does not show the clip.
    away = clipped(rect(-40.0, 2.0, 10.0, 4.0))
    assert away.area == EMPTY
    assert away.offset(1.0, 20.0, Matrix(0.0, 1.0, 2.1, 0.0, 5.0, 5.0)).area == Area((2, 3, 12, 7))
    whole = clipped(("set_path", Path.create([(2, 2), (9, 2), (2, 9)], TRIANGLE), EXCLUDE))
    moved = whole.offset(3.0, 4.0, IDENTITY)
    missing = pixels(TARGET) - pixels(whole.area)
    assert pixels(TARGET) - pixels(moved.area) == {(x + 3, y + 4) for x, y in missing}
    assert clipped().offset(1e9, nan, IDENTITY).area == TARGET


def test_clips_keep_the_transform_they_were_set_with():
    matrix = Matrix(0.0, 2.0, -2.0, 0.0, 20.0, 1.0)
    assert clipped(rect(1.0, 1.0, 4.0, 3.0), matrix=matrix).area == Area((12, 3, 18, 11))
    region = Region.combined(XOR, Region.rect(0, 0, 4, 4), Region.rect(2, 0, 4, 4))
    turned = clipped(("set_region", region, REPLACE), matrix=matrix)
    assert pixels(turned.area) == block(12, 1, 20, 5) | block(12, 9, 20, 13)


def test_region_leaves():
    reversed_ = Region.rect(9.0, 10.0, -5.0, -6.0)
    moved = Matrix(dx=1.0)
    # A clip is transformed first, which puts the sides in order.
    assert region_area(reversed_, moved, WINDOW) == EMPTY
    assert region_area(reversed_, moved, WINDOW, ()) == Area((5, 4, 10, 10))
    assert region_area(Region.empty(), moved, WINDOW) == EMPTY
    assert region_area(Region.infinite(), moved, WINDOW) == UNLIMITED
    assert region_area(Region.path(Path.create([(3, 3)], (0,))), IDENTITY, WINDOW) == EMPTY
    unknown = Region((RegionNode(RegionNodeType.OR), *reversed_.nodes, RegionNode(0x10000009)))
    with pytest.raises(ValueError):
        region_area(unknown, IDENTITY, WINDOW)
    # It leaves no clip at all, not the one before.
    assert clipped(rect(2.0, 2.0, 4.0, 4.0), ("set_region", unknown, UNION)) == Clipping.within(TARGET)


def test_containers_begin_with_the_clip():
    inner = clipped(rect(2.0, 2.0, 8.0, 8.0)).contain()
    assert inner.area == inner.reset().area == Area((2, 2, 10, 10))
    wider = inner.set_rectangle((6.0, 6.0, 12.0, 12.0), REPLACE, IDENTITY)
    assert wider.area == Area((6, 6, 10, 10)) and wider.contain().reset().area == wider.area
    assert pixels(inner.set_rectangle((4.0, 4.0, 2.0, 2.0), EXCLUDE, IDENTITY).area) == block(2, 2, 10, 10) - block(
        4, 4, 6, 6
    )


# Drawing


def finish(writer, extent=SIZE):
    far = extent - 1
    device = ReferenceDevice((1280, 1024), (320, 256))
    return writer.metafile(bounds=(0, 0, far, far), frame=(0, 0, far * 25, far * 25), device=device)


def drawn(*records, objects=(), **options):
    writer = Writer()
    for index, value in enumerate(objects):
        writer.define(index, value)
    writer.add(*records)
    graphics = Graphics(SIZE, SIZE)
    assert not play(finish(writer), graphics, **options)
    return graphics.image


def covered(image, color=RED):
    return {(x, y) for x in range(image.width) for y in range(image.height) if image.getpixel((x, y))[:3] == color}


COVER = FillRects(0xFFFF0000, ((-99, -99, 999, 999),), compressed=True, color_brush=True)
CLIP = fixed.SetClipRect((2.0, 3.0, 8.0, 6.0), combine=REPLACE)
HOLE = fixed.SetClipRect((4.0, 4.0, 3.0, 3.0), combine=EXCLUDE)
SEEN = block(2, 3, 10, 9) - block(4, 4, 7, 7)
SMOOTH = fixed.SetAntiAliasMode(anti_alias=True, mode=SmoothingMode.ANTI_ALIAS_8X8)


def test_drawing_is_clipped():
    for change in (), (SMOOTH,):
        assert covered(drawn(CLIP, HOLE, *change, COVER)) == SEEN
        assert covered(drawn(CLIP, HOLE, *change, fixed.Clear(0xFFFF0000))) == SEEN
        region = fixed.FillRegion(0xFFFF0000, region=0, color_brush=True)
        assert covered(drawn(CLIP, HOLE, *change, region, objects=[Region.infinite()])) == SEEN
        assert covered(drawn(*change, region, objects=[Region.rect(5.5, 5.5, 4, 4)])) == block(6, 6, 10, 10)


def test_fills_of_unknown_combinations_need_the_first_pixel():
    """GDI+ takes a box of one pixel at the origin for the region when it checks the clip."""
    left, right = Region.rect(4, 4, 6, 5), Region.rect(8, 4, 9, 9)
    unknown = Region((RegionNode(7), *left.nodes, *right.nodes))
    fill = fixed.FillRegion(0xFFFF0000, region=0, color_brush=True)
    origin = fixed.SetClipRect((0.0, 0.0, 1.0, 1.0), combine=UNION)
    for clip, seen in ((), True), ((CLIP,), False), ((CLIP, origin), True), ((CLIP, HOLE), False):
        expected = block(4, 4, 10, 9) if seen else set()
        assert covered(drawn(*clip, fill, objects=[unknown])) == expected & (
            SEEN | block(4, 4, 7, 7) if clip else expected
        )
    # As a clip, or below a known combination, it is always its left side.
    use = fixed.SetClipRegion(region=0, combine=INTERSECT)
    assert covered(drawn(CLIP, use, COVER, objects=[unknown])) == block(4, 4, 10, 9)
    for tree in Region.combined(UNION, unknown, left), Region.combined(UNION, left, unknown):
        assert covered(drawn(CLIP, fill, objects=[tree])) == block(4, 4, 10, 9)
    broken = Region((RegionNode(UNION), *left.nodes, RegionNode(XOR), RegionNode(0x10000009), *right.nodes))
    assert covered(drawn(fill, objects=[broken])) == set()
    assert covered(drawn(CLIP, use, COVER, objects=[broken])) == block(*WINDOW)


def test_coverage_is_found_before_clipping():
    """A clip cuts whole pixels off, and changes none of the others."""
    ellipse = FillEllipse(0xFFFF0000, (1.3, 1.6, 20.0, 17.0), color_brush=True)
    whole, part = drawn(SMOOTH, ellipse), drawn(SMOOTH, CLIP, HOLE, ellipse)
    for x, y in block(*WINDOW):
        expected = whole.getpixel((x, y)) if (x, y) in SEEN else whole.getpixel((0, 0))
        assert part.getpixel((x, y)) == expected


def test_clips_in_saved_states():
    for records, seen in (
        ((CLIP, fixed.Save(0), HOLE, fixed.Restore(0)), block(2, 3, 10, 9)),
        ((CLIP, fixed.ResetClip()), block(*WINDOW)),
        ((CLIP, fixed.BeginContainerNoParams(0), fixed.ResetClip()), block(2, 3, 10, 9)),
        ((CLIP, fixed.BeginContainerNoParams(0), HOLE, fixed.EndContainer(0)), block(2, 3, 10, 9)),
        ((CLIP, fixed.TranslateWorldTransform(4.0, 0.0), fixed.OffsetClip(1.0, 2.0)), block(3, 5, 11, 11)),
        ((fixed.ScaleWorldTransform(2.0, 2.0), CLIP), block(4, 6, 20, 18)),
    ):
        assert covered(drawn(*records, COVER)) == seen


def test_clips_with_objects():
    triangle = Path.create([(2, 2), (12, 2), (2, 12)], TRIANGLE)
    scale = fixed.ScaleWorldTransform(0.5, 0.5)
    for record, box in (
        (fixed.SetClipPath(path=0, combine=REPLACE), (1, 1, 6, 6)),
        (fixed.SetClipPath(path=0, combine=REPLACE, device_units=True), (2, 2, 12, 12)),
        (fixed.SetClipRegion(region=1, combine=REPLACE), (2, 2, 5, 5)),
        # Nothing happens without an object of the type.
        (fixed.SetClipPath(path=1, combine=REPLACE), WINDOW),
        (fixed.SetClipRegion(region=7, combine=REPLACE), WINDOW),
    ):
        seen = covered(drawn(scale, record, COVER, objects=[triangle, Region.rect(4, 4, 6, 6)]))
        xs, ys = zip(*seen, strict=True)
        assert (min(xs), min(ys), max(xs) + 1, max(ys) + 1) == box


def test_a_clip_cannot_leave_the_rectangle_of_the_picture():
    for change in fixed.ResetClip(), fixed.SetClipRect((-99.0, -99.0, 999.0, 999.0), combine=UNION):
        assert covered(drawn(change, COVER, rect=(4, 5, 12, 11))) == block(4, 5, 12, 11)


# Thin lines


def walked(start, stop, region):
    points = [(16 * x, 16 * y) for x, y in (start, stop)]
    return pixels(hairline._line(*points, region, cut=True, last=True))


def test_thin_lines_go_through_the_bands_of_a_clip():
    """GDI+ estimates where, so that a line can lose pixels at the edges, but hardly ever gets others."""
    random = Random(7)
    lost = total = 0
    for _ in range(600):
        region = ragged(random)
        if region.bands is None:
            continue
        ends = [(random.randint(-9, SIZE + 9), random.randint(-9, SIZE + 9)) for _ in range(2)]
        whole = walked(*ends, Area(region.box)) & pixels(region)
        seen = walked(*ends, region)
        total += len(whole)
        lost += len(whole - seen)
    assert 0 < lost < total / 40


def test_a_step_at_the_end_of_a_span_comes_late():
    columns = Area.rectangle(0, 0, 8, 16).combine(UNION, Area.rectangle(12, 0, 20, 16))
    whole = walked((1, 2), (16, 15), Area(columns.box)) & pixels(columns)
    seen = walked((1, 2), (16, 15), columns)
    assert whole - seen == {(12, 12)} and seen - whole == {(12, 11)}


def test_thin_lines_in_one_band_are_not_cut():
    points = [(48.78125, 13.364583), (52.364583, 15.78125)]
    record = DrawLines(Points.floats(points), pen=0)
    pen = Pen(1.0, SolidBrush(0xFF000000))
    stage = aliased.Stage(Matrix(), Area((0, 0, 64, 64)), SolidInk(0xFF000000))
    large, low = Area.rectangle(0, 0, 64, 40), Area.rectangle(0, 40, 9, 64)
    for region, last in (
        (None, (52, 16)),
        (large.combine(UNION, low), (52, 16)),
        (large.combine(EXCLUDE, Area.rectangle(0, 14, 5, 15)), (51, 15)),
    ):
        spans = aliased.stroke(record, pen, replace(stage, area=region or stage.area))
        assert max(pixels(spans)) == last


def test_smooth_thin_lines_are_outlines_in_a_clip():
    record = DrawLines(Points.floats([(1.0, 2.0), (20.0, 15.0)]), pen=0)
    pen = Pen(1.0, SolidBrush(0xFF000000))
    region = ragged(Random(3))
    stage = aliased.Stage(Matrix(), Area(region.box), SolidInk(0xFF000000), grid=EIGHT_BY_FOUR)
    whole = {(x, y, n) for y, start, end, n in aliased.stroke(record, pen, stage) for x in range(start, end)}
    spans = aliased.stroke(record, pen, replace(stage, area=region))
    inside = pixels(region)
    assert {(x, y, n) for y, start, end, n in spans for x in range(start, end)} == {
        item for item in whole if item[:2] in inside
    }


# Bounds


def test_the_numbers_of_a_file_do_not_make_areas_large():
    far = 1e8
    huge = Path.create([(-far, -far), (far, 4.0), (-far, far)], TRIANGLE)
    clipping = clipped(("set_path", huge, REPLACE), rect(-1e30, 5.0, 2e30, 1e38, mode=XOR))
    area = clipping.inner & Area((-REACH, -REACH, REACH, REACH))
    assert len(rectangles(area)) <= 2 * SIZE + 2


def test_deep_regions_do_not_recurse():
    count = 20_000
    bars = [RegionNode(RegionNodeType.RECT, (index % 20, 2, 1, 4)) for index in range(count)]
    left = Region((*[RegionNode(XOR)] * (count - 1), *bars))
    right = Region((*(node for bar in bars[:-1] for node in (RegionNode(XOR), bar)), bars[-1]))
    assert region_area(left, IDENTITY, WINDOW) == region_area(right, IDENTITY, WINDOW) == EMPTY


def test_combinations_are_limited():
    circle = Path.create([(1, 12), (1, -3), (23, -3), (23, 12), (23, 27), (1, 27), (1, 12)], (0, 3, 3, 3, 3, 3, 0x83))
    clipping = Clipping.within(TARGET)
    with GeometryBudget(10**6, painting=10**5).activate(), pytest.raises(ResourceLimitError, match="Painted pixel"):
        for index in range(1000):
            clipping = clipping.set_path(circle, XOR, Matrix(dx=index % 9))
    with GeometryBudget(10**6, painting=10**5).activate(), pytest.raises(ResourceLimitError):
        for _ in range(1000):
            clipping = clipping.offset(0.1, 0.1, IDENTITY)


def test_many_clips_in_one_tree():
    clipping = Clipping.within(TARGET)
    for index in range(5000):
        clipping = clipping.set_rectangle((index % 20, 3.0, 1.0, 5.0), XOR, IDENTITY)
    assert clipping.area == TARGET
    assert clipping.offset(1.0, 0.0, IDENTITY).area == TARGET


def test_rectangles_of_an_area_must_be_in_rows():
    boxes = [(5, 5, 5, 9), (4, 0, 8, 4), (0, 0, 3, 4), (8, 0, 9, 7), (10, 0, 12, 2), (0, 3, 9, 9), (1, 4, 2, 6)]
    area = Area.rectangles(boxes)
    assert pixels(area) == block(4, 0, 9, 4) | block(10, 0, 12, 4) | block(1, 4, 2, 6)
    assert Area.rectangles([]).empty and Area.rectangles([(3, 3, 1, 9)]).empty
    # Sizes are 32-bit integers.
    assert Area.rectangles([(-(2**30), -(2**30), 2**30, 2**30)]).unlimited
    assert Area.rectangles([(-(2**31), 0, 2**31 - 1, 4)]).empty


def test_a_path_that_reaches_far_is_cut_like_one_nearby():
    """A clip without a window looks at the rows that change alone."""
    far = 3e6
    corner = [(-far, -far), (20, -far), (20, 30), (far, 30), (far, far), (-far, far)]
    path = Path.create(corner, (0, 1, 1, 1, 1, 0x81))
    with GeometryBudget(100, painting=1000).activate():
        area = Clipping.within(UNLIMITED).set_path(path, REPLACE, IDENTITY).area
    assert len(area.bands) == 2
    assert area & TARGET == Clipping.within(TARGET).set_path(path, REPLACE, IDENTITY).area


@pytest.mark.parametrize("mode", CombineMode)
def test_paths_end_around_the_picture_where_a_clip_has_no_limits(mode):
    """Only the rows that can be seen are worked out, and the picture has the pixels that the whole path gives it."""
    far = 3e6
    slanted = Path.create([(-far, -far), (far, 9 - far), (12, far)], TRIANGLE)

    def clips(start):
        clipping = start.set_rectangle((4.0, 4.0, 15.0, 9.0), REPLACE, IDENTITY).set_path(slanted, mode, IDENTITY)
        moved = clipping.offset(-8.0, 2.0, IDENTITY)
        return clipping, moved, moved.contain().set_region(Region.path(slanted), mode, Matrix(dx=3.0))

    with GeometryBudget(100, painting=10**6).activate():
        endless = clips(Clipping.within(UNLIMITED, WINDOW))
    for clipping, target in zip(endless, clips(Clipping.within(TARGET)), strict=True):
        assert clipping.area & TARGET == target.area


def test_a_nested_picture_sees_what_shows_of_it():
    """An enlarged one has fewer pixels of its own than are drawn, a turned one others."""
    around = Clipping.within(UNLIMITED, (0, 0, 60000, 40000))
    assert around.nested((2.0, 0.0, 0.0, 4.0, 100.0, -80.0)).picture == (-50, 20, 29950, 10020)
    assert around.nested((0.0, 1.0, -1.0, 0.0, 10.0, 0.0)).picture == (0, -59990, 40000, 10)
    # The pixels of the picture in between are those of the outer one, taken away and back.
    assert around.nested((2.0, 0.0, 0.0, 2.0, 0.0, 0.0), (0.5, 0.0, 0.0, 0.5, 0.0, 0.0)).picture == (0, 0, 15000, 10000)
    for lost in ((0.0, 0.0, 0.0, 1.0, 0.0, 0.0), (1e-30, 0.0, 0.0, 1.0, 0.0, 0.0)):
        assert around.nested(lost).window == UNLIMITED.box
    assert Clipping.within(UNLIMITED).nested((2.0, 0.0, 0.0, 2.0, 0.0, 0.0)).window == UNLIMITED.box
