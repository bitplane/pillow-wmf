from itertools import product
from random import Random

import pytest

from pillow_wmf import RasterContext
from pillow_wmf.bitmap import RGBBitmap, encode_dib24
from pillow_wmf.clip import RegionMask, region_outlines
from pillow_wmf.mapping import Mapping
from pillow_wmf.wmf.objects import Region, Scan


def test_band_difference_matches_set_subtraction():
    random = Random(943)
    for _ in range(30):
        first, second = (
            RegionMask.from_rectangles(tuple(random.randrange(-8, 9) for _ in range(4)) for _ in range(5))
            for _ in range(2)
        )
        difference = first.difference(second)
        for x, y in product(range(-10, 11), repeat=2):
            assert difference.contains(x, y) == (first.contains(x, y) and not second.contains(x, y))


def test_a_region_of_runs_is_that_of_their_rectangles():
    random = Random(508)
    for _ in range(100):
        rows = [sorted(random.sample(range(12), 2 * random.randrange(4))) for _ in range(6)]
        rows[2] = rows[1]
        runs = [(y, *row[at : at + 2]) for y, row in enumerate(rows) for at in range(0, len(row), 2)]
        rectangles = [(start, y, end, y + 1) for y, start, end in runs]
        assert RegionMask.from_runs(runs) == RegionMask.from_rectangles(rectangles)


def test_outlines_go_down_first_and_part_where_only_corners_touch():
    ring = RegionMask.from_rectangles(((0, 0, 9, 9),)).difference(RegionMask.from_rectangles(((3, 3, 6, 6),)))
    assert region_outlines(ring) == [[(0, 0), (0, 9), (9, 9), (9, 0)], [(3, 3), (3, 6), (6, 6), (6, 3)]]
    steps = RegionMask.from_rectangles(((0, 0, 2, 2), (2, 2, 4, 4), (3, 4, 6, 6)))
    assert region_outlines(steps) == [
        [(0, 0), (0, 2), (2, 2), (2, 0)],
        [(2, 2), (2, 4), (3, 4), (3, 6), (6, 6), (6, 4), (4, 4), (4, 2)],
    ]


def test_outlines_of_regions_with_many_edges():
    stairs = RegionMask.from_rectangles((0, i, 4000 - i, i + 1) for i in range(2000))
    (outline,) = region_outlines(stairs)
    assert len(outline) == 2 + 2 * 2000


@pytest.mark.parametrize("width,height", ((0, 0), (0, 2), (3, 0)))
def test_frames_without_a_width_or_a_height_paint_nothing(width, height):
    context = RasterContext(8, 8)
    region = context.create_region(Region((1, 1, 7, 7), (Scan(1, 7, (1, 7)),)))
    context.frame_region(region, context.create_brush(0, 0, 0), width, height)
    assert context.image.getcolors() == [(64, (255, 255, 255))]


@pytest.mark.parametrize("operation", ("fill_region", "frame_region", "paint_region", "invert_region"))
def test_region_paint_preserves_brush_and_clip(operation):
    context = RasterContext(32, 32)
    selected = context.create_brush(0, 0x000000FF, 0)
    explicit = context.create_brush(0, 0x0000FF00, 0)
    context.select_object(selected)
    region = context.create_region(Region((0, 0, 20, 20), (Scan(0, 20, (0, 20)),)))
    context.exclude_clip_rect(0, 0, 2, 32)
    if operation in ("fill_region", "frame_region"):
        getattr(context, operation)(region, explicit, *((3, 4) if operation == "frame_region" else ()))
    else:
        getattr(context, operation)(region)
    assert context.image.getpixel((1, 1)) == (255, 255, 255)
    assert (
        context.image.getpixel((2, 1))
        == {
            "fill_region": (0, 255, 0),
            "frame_region": (0, 255, 0),
            "paint_region": (255, 0, 0),
            "invert_region": (0, 0, 0),
        }[operation]
    )

    # Subsequent drawing must use the original selected brush and clip.
    context.paint_region(region)
    assert context.image.getpixel((1, 1)) == (255, 255, 255)
    assert context.image.getpixel((2, 1)) == (255, 0, 0)
    context.set_pixel(25, 25, 0)
    assert context.image.getpixel((25, 25)) == (0, 0, 0)


@pytest.mark.parametrize("mode", range(1, 17))
def test_invert_region_ignores_brush_and_rop_without_changing_them(mode):
    context = RasterContext(8, 8)
    context.image.paste((17, 63, 129), (0, 0, 8, 8))
    context.select_object(context.create_brush(1, 0, 0))
    context.set_rop2(mode)
    region = context.create_region(Region((1, 1, 7, 7), (Scan(1, 7, (1, 7)),)))
    context.invert_region(region)
    assert context.image.getpixel((2, 2)) == (238, 192, 126)
    assert context.image.getpixel((0, 0)) == (17, 63, 129)
    control = RasterContext(8, 8)
    control.image.paste(context.image)
    control.select_object(control.create_brush(1, 0, 0))
    control.set_rop2(mode)
    for dc in (context, control):
        dc.select_object(dc.create_pen(0, 0, 0x123456))
        dc.rectangle(0, 0, 8, 8)
    assert context.image.tobytes() == control.image.tobytes()
    # A solid fill observes ROP2 even when the selected null brush cannot.
    for dc in (context, control):
        dc.select_object(dc.create_brush(0, 0x654321, 0))
        dc.rectangle(1, 1, 7, 7)
    assert context.image.tobytes() == control.image.tobytes()


def test_clip_rectangle_edges_round_through_fixed_point():
    mapping = Mapping(window_origin=(1, -3), viewport_origin=(7, 9), viewport_extent=(43, 77))
    assert mapping.point(17, 51) == (12, 41)
    assert mapping.clip_points([(17, 51)]) == [(12, 42)]


@pytest.mark.parametrize("mode,color", ((1, (0, 0, 0)), (6, (238, 192, 126)), (16, (255, 255, 255))))
@pytest.mark.parametrize("operation", ("rectangle", "paint_region"))
def test_constant_rop_block_fill_and_masked_region_fill(mode, color, operation):
    context = RasterContext(8, 8)
    context.image.paste((17, 63, 129), (0, 0, 8, 8))
    context.select_object(context.create_pen(5, 0, 0))
    context.select_object(context.create_brush(2, 0x00123456, 4))
    context.set_background_mode(1)
    context.set_rop2(mode)
    if operation == "rectangle":
        context.rectangle(0, 0, 8, 8)
    else:
        context.paint_region(context.create_region(Region((0, 0, 8, 8), (Scan(0, 8, (0, 8)),))))
    for x, y in product(range(1, 7), repeat=2):
        covered = operation == "rectangle" or x % 8 == 4 or y % 8 == 3
        assert context.image.getpixel((x, y)) == (color if covered else (17, 63, 129))


SHAPES = {
    "rectangle": (20, 20, 100, 100),
    "round_rect": (20, 20, 100, 100, 30, 24),
    "ellipse": (20, 20, 100, 100),
    "pie": (20, 20, 100, 100, 100, 30, 30, 100),
    "chord": (20, 20, 100, 100, 100, 30, 30, 100),
    "polygon": (((20, 20), (100, 45), (60, 100), (35, 70)),),
    "poly_polygon": ((((20, 20), (100, 20), (60, 90)), ((40, 40), (90, 60), (30, 100))),),
    "pat_blt": (20, 20, 80, 80, 0xF00021),
}
# To the right of the shapes, across them, and past the page beside one that is off it too.
EXCLUSIONS = (((110, 40, 120, 60), 0), ((50, 30, 70, 80), 0), ((300, 0, 310, 128), 150))


@pytest.mark.parametrize("excluded,offset", EXCLUSIONS)
@pytest.mark.parametrize("width", (0, 1, 3, 8))
@pytest.mark.parametrize("shape", SHAPES)
def test_an_exclusion_only_hides_what_it_covers(shape, width, excluded, offset):
    pattern = RGBBitmap(3, 2, bytes(range(10, 28)))
    for kind, rop2, background in product(("solid", "hatch", "pattern"), (13, 7), (1, 2)):
        images = []
        for clipped in (False, True):
            context = RasterContext(128, 128)
            if kind == "pattern":
                context.select_object(context.create_dib_pattern_brush(5, 0, encode_dib24(pattern)))
            else:
                context.select_object(context.create_brush(0 if kind == "solid" else 2, 0x2040C0, 3))
            context.select_object(context.create_pen(0, width, 0x109030))
            context.set_rop2(rop2)
            context.set_background_mode(background)
            if clipped:
                context.exclude_clip_rect(*excluded)
            context.set_viewport_origin(offset, 0)
            getattr(context, shape)(*SHAPES[shape])
            images.append(context.image)
        expected, actual = images
        expected.paste((255, 255, 255), excluded)
        assert actual.tobytes() == expected.tobytes(), (kind, rop2, background)
