"""A clip keeps what lies outside the picture, as a later OffsetClipRgn can bring that into view."""

import random
import struct

import pytest

from pillow_wmf import Limits
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.clip import ClipRegion, PolygonRegion, RegionMask
from pillow_wmf.constants import ALTERNATE, RGN_AND, RGN_COPY, RGN_DIFF, RGN_OR, RGN_XOR, WINDING
from pillow_wmf.emf import fixed, variable
from pillow_wmf.emf.file import Metafile, ReferenceDevice
from pillow_wmf.emf.player import play
from pillow_wmf.objects import RegionGeometry, RegionOutline
from pillow_wmf.raster import RasterContext

IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
MODES = {"and": RGN_AND, "or": RGN_OR, "xor": RGN_XOR, "diff": RGN_DIFF, "copy": RGN_COPY}
SIZE = 48


def _path(dc, x, y, mode):
    dc.begin_path()
    dc.ellipse(x - 14, y - 20, x + 19, y + 13)
    dc.end_path()
    dc.select_clip_path(mode)


def _turned(dc, x, y, mode, clip):
    dc.set_graphics_mode(2)
    dc.set_world_transform(0.8, 0.6, -0.6, 0.8, float(x), float(y))
    clip(dc, 0, 0, mode)
    dc.set_world_transform(*IDENTITY)


def _region(dc, x, y, mode):
    dc.ext_select_clip_region(dc.create_region(RegionGeometry(((x - 9, y - 20, x + 19, y + 6),))), mode)


def _outline(dc, x, y, mode):
    figures = ((-9, -20), (19, -8), (2, 9)), ((4, 5), (15, 12), (-7, 17))
    contours = tuple([(16 * (x + dx), 16 * (y + dy)) for dx, dy in figure] for figure in figures)
    dc.ext_select_clip_region(dc.create_region(RegionOutline(PolygonRegion(contours, loose=False))), mode)


def _rectangle(dc, x, y, mode):
    call = {RGN_AND: dc.intersect_clip_rect, RGN_DIFF: dc.exclude_clip_rect}[mode]
    call(x - 16, y - 11, x + 5, y + 17)


CLIPS = {f"path-{name}": (_path, mode) for name, mode in MODES.items()}
CLIPS |= {f"region-{name}": (_region, mode) for name, mode in MODES.items()}
CLIPS |= {f"outline-{name}": (_outline, mode) for name, mode in MODES.items()}
CLIPS |= {f"rectangle-{name}": (_rectangle, MODES[name]) for name in ("and", "diff")}


def _shown(clip, mode, *, turned, far, corner):
    dc = RasterContext(SIZE, SIZE, trace_calls=False)
    x, y = (corner + direction * far for direction in ((-1, -1) if corner == 0 else (1, 1)))
    dc.intersect_clip_rect(x - 18, y - 9, x + 11, y + 14)
    if turned:
        _turned(dc, x, y, mode, clip)
    else:
        clip(dc, x, y, mode)
    dc.offset_clip_region(SIZE // 2 - x, SIZE // 2 - y)
    dc.pat_blt(0, 0, SIZE, SIZE, 0x00000042)
    return dc.image.tobytes()


# Regions are in pixels, whatever the transform.
CASES = [
    (name, turned)
    for name in CLIPS
    for turned in (False, True)
    if not (turned and name.startswith(("region", "outline")))
]


@pytest.mark.parametrize("corner", (0, SIZE))
@pytest.mark.parametrize("far", (0, 100, 5_000, 1_000_000))
@pytest.mark.parametrize("name, turned", CASES)
def test_a_clip_moved_into_the_picture_is_whole(name, turned, far, corner):
    clip, mode = CLIPS[name]
    in_view = _shown(clip, mode, turned=turned, far=-SIZE // 2, corner=corner)
    assert len(set(in_view)) == 2
    assert _shown(clip, mode, turned=turned, far=far, corner=corner) == in_view


def _embedded(world, *records):
    """A picture of black where a file of these records lets a file draw that is within it, under this transform."""
    size = {"frame": (0, 0, 1280, 1280), "device": ReferenceDevice((1000, 1000), (100, 100))}
    fill = fixed.SelectObject(0x80000004), fixed.Rectangle(-500, -500, 500, 500)
    embedded = Metafile.build([*records, *fill], **size).to_bytes()
    comment = struct.pack("<II4iI", 0x43494447, 0x40000004, 0, 0, 128, 128, 1)
    comment += struct.pack("<4I", 0x464D4520, 0x00010000, len(embedded), 44) + embedded
    dc = RasterContext(128, 128, trace_calls=False)
    outer = Metafile.build([fixed.SetWorldTransform(*world), variable.Comment(comment)], **size)
    assert play(outer, dc) == ()
    return dc.image.tobytes()


def _region_data(*rectangles):
    header = struct.pack("<4I4i", 32, 1, len(rectangles), 16 * len(rectangles), 0, 0, 0, 0)
    return header + b"".join(struct.pack("<4i", *rectangle) for rectangle in rectangles)


@pytest.mark.parametrize("far", ((20_000, 0), (0, -20_000), (-1_000_000, 1_000_000)))
@pytest.mark.parametrize("mode", MODES.values(), ids=MODES)
@pytest.mark.parametrize("world", ((0.8, 0.6, -0.6, 0.8, 40.0, 0.0), (1.0, 0.0, 0.5, 1.0, 0.0, 0.0)))
def test_a_region_of_a_file_that_is_played_turned_is_whole(world, mode, far):
    def shown(x, y):
        region = _region_data((x + 30, y + 20, x + 80, y + 44), (x + 40, y + 50, x + 60, y + 70))
        return _embedded(
            world,
            fixed.IntersectClipRect(x + 10, y + 5, x + 64, y + 64),
            variable.ExtSelectClipRgn(mode, region),
            fixed.OffsetClipRgn(-x, -y),
        )

    in_view = shown(0, 0)
    assert len(set(in_view)) == 2
    assert shown(*far) == in_view


@pytest.mark.parametrize("turned", (False, True), ids=("upright", "turned"))
@pytest.mark.parametrize("name", CLIPS)
def test_a_first_clip_is_whole_or_changes_the_region_of_the_picture(name, turned):
    clip, mode = CLIPS[name]
    dc = RasterContext(SIZE, SIZE, trace_calls=False)
    if turned:
        _turned(dc, -SIZE, 0, mode, clip)
    else:
        clip(dc, -SIZE, 0, mode)
    dc.offset_clip_region(SIZE, 0)
    dc.pat_blt(0, 0, SIZE, SIZE, 0x00000042)
    black = dc.image.convert("L").histogram()[0]
    # The region of the picture has moved out of it, with whatever else is there.
    assert (black == 0) == (mode == RGN_DIFF)


SURFACE = (0, 0, 14, 11)
AROUND = (-80, -80, 90, 90)


def _pixels(region):
    return {(x, y) for x0, y0, x1, y1 in region.rectangles() for x in range(x0, x1) for y in range(y0, y1)}


def _random_region(generator):
    kind, points = generator.random(), [(generator.randint(-320, 480), generator.randint(-320, 480)) for _ in range(6)]
    if kind < 0.3:
        return RegionMask.from_rectangles((x // 16, y // 16, x // 16 + 9, y // 16 + 6) for x, y in points[:3])
    if kind < 0.4:
        return PolygonRegion(((), ()))
    contours = (tuple(points),) if kind < 0.7 else (tuple(points[:3]), tuple(points[3:]))
    return PolygonRegion(contours, generator.choice((ALTERNATE, WINDING)))


@pytest.mark.parametrize("seed", range(60))
def test_clips_of_polygons_match_sets_of_pixels(seed):
    generator = random.Random(seed)
    combined = {
        RGN_AND: set.intersection,
        RGN_OR: set.union,
        RGN_XOR: set.symmetric_difference,
        RGN_DIFF: set.difference,
    }
    clip, reference = ClipRegion(), None
    for _ in range(12):
        choice = generator.random()
        if choice < 0.35:
            dx, dy = generator.randint(-5, 5), generator.randint(-5, 5)
            clip = clip.offset(dx, dy, SURFACE)
            reference = reference and {(x + dx, y + dy) for x, y in reference}
        else:
            region, mode = _random_region(generator), generator.choice((*combined, *combined, RGN_COPY))
            if choice < 0.6:
                x, y, mode = generator.randint(-9, 9), generator.randint(-9, 9), generator.choice((RGN_AND, RGN_DIFF))
                rectangle = (x, y, x + generator.randint(0, 9), y + generator.randint(0, 9))
                region = RegionMask.from_rectangles((rectangle,))
            clip = clip.combine(region, mode, SURFACE)
            pixels = _pixels(region if isinstance(region, RegionMask) else region.clipped(AROUND))
            if mode == RGN_COPY or (mode == RGN_AND and reference is None):
                reference = pixels
            else:
                whole = RegionMask.from_rectangles((SURFACE,))
                reference = combined[mode](_pixels(whole) if reference is None else reference, pixels)
        shown = _pixels(clip.within(SURFACE))
        assert reference is None or shown == {(x, y) for x, y in reference if 0 <= x < 14 and 0 <= y < 11}
    assert clip.mask is None or clip.history is not None or _pixels(clip.mask) == reference


def test_a_clip_of_a_huge_path_is_found_only_where_it_shows():
    dc = RasterContext(SIZE, SIZE, trace_calls=False)
    dc.begin_path()
    dc.polygon(((-6, -40_000_000), (30, -40_000_000), (30, 40_000_000)))
    dc.end_path()
    dc.select_clip_path(RGN_COPY)
    for _ in range(20):
        dc.offset_clip_region(0, -1_000_000)
    dc.pat_blt(0, 0, SIZE, SIZE, 0x00000042)
    assert [dc.image.getpixel((x, 5)) for x in (21, 22, 29, 30)] == [(255,) * 3, (0,) * 3, (0,) * 3, (255,) * 3]
    assert len(dc._state.clip.mask.bands) <= SIZE


def test_moving_a_clip_of_many_polygons_is_charged():
    dc = RasterContext(SIZE, SIZE, trace_calls=False, limits=Limits(max_painted_pixels=100_000))
    _turned(dc, 0, 0, RGN_AND, _rectangle)
    for x in range(200):
        dc.exclude_clip_rect(x, x, x + 1, x + 1)
    with pytest.raises(ResourceLimitError):
        for _ in range(20):
            dc.offset_clip_region(1, 0)


@pytest.mark.parametrize("clip", (_rectangle, _path))
@pytest.mark.parametrize(
    "call, arguments",
    (
        ("intersect_clip_rect", (-200_000_000, -200_000_000, 20, 20)),
        ("exclude_clip_rect", (-200_000_000, -200_000_000, 20, 20)),
        ("offset_clip_region", (150_000_000, 0)),
    ),
)
def test_a_call_that_takes_the_clip_too_far_fails(clip, call, arguments):
    """As in ``recorded_clip_cases.py`` on Windows, for its bitmap as for its recording."""
    dc = RasterContext(SIZE, SIZE, trace_calls=False)
    dc.intersect_clip_rect(4, 4, 40, 40)
    clip(dc, 24, 24, RGN_AND)
    before = dc._state.clip
    getattr(dc, call)(*arguments)
    assert dc._state.clip == before
