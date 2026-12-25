"""A clip keeps what lies outside the picture, as a later OffsetClipRgn can bring that into view."""

import random
import struct

import pytest

from pillow_wmf import Limits, Recorder
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.clip import ClipRegion, PolygonRegion, RegionMask, too_tall
from pillow_wmf.constants import ALTERNATE, BS_SOLID, RGN_AND, RGN_COPY, RGN_DIFF, RGN_OR, RGN_XOR, WINDING
from pillow_wmf.emf import fixed, variable
from pillow_wmf.emf.file import Metafile, ReferenceDevice
from pillow_wmf.emf.player import fitted_outlines, fitted_rectangles, play
from pillow_wmf.geometry import coverage_box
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


@pytest.mark.parametrize("rows", (0, 30, 10_000))
@pytest.mark.parametrize("seed", range(60))
def test_clips_of_polygons_match_sets_of_pixels(seed, rows, monkeypatch):
    monkeypatch.setattr("pillow_wmf.clip.MOVED_OUTLINE_ROWS", rows)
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


def _move_a_clip_of_many_parts(height):
    dc = RasterContext(SIZE, SIZE, trace_calls=False, limits=Limits(max_painted_pixels=1_000_000))
    outline = PolygonRegion((((0, 0), (800, 0), (800, 16 * height)),), loose=False)
    dc.ext_select_clip_region(dc.create_region(RegionOutline(outline)), RGN_COPY)
    for x in range(200):
        dc.exclude_clip_rect(x, x, x + 1, x + 1)
    for _ in range(40):
        dc.offset_clip_region(1, 0)


def test_moving_a_clip_again_goes_through_its_parts_only_if_one_is_tall():
    _move_a_clip_of_many_parts(1000)
    with pytest.raises(ResourceLimitError):
        _move_a_clip_of_many_parts(1_000_000)


def _filled(dc, region):
    dc.fill_region(region, dc.create_brush(0, 0xFF, 0))


def _framed(dc, region):
    dc.frame_region(region, dc.create_brush(0, 0xFF, 0), 3, 2)


def _mirrored(dc, region):
    dc.set_layout(1)
    dc.ext_select_clip_region(region, RGN_COPY)


def _limited(dc, region):
    dc.ext_select_clip_region(region, RGN_COPY)
    dc.offset_clip_region(3, 2)
    dc.set_meta_region()
    dc.intersect_clip_rect(5, 0, 40, 30)


def _restored(dc, region):
    dc.ext_select_clip_region(region, RGN_COPY)
    dc.save_dc()
    dc.exclude_clip_rect(0, 0, 20, 20)
    dc.offset_clip_region(-3, 0)
    dc.restore_dc(-1)
    dc.offset_clip_region(4, 0)


@pytest.mark.parametrize(
    "use",
    (
        lambda dc, region: dc.select_clip_region(region),
        lambda dc, region: dc.select_object(region),
        lambda dc, region: dc.invert_region(region),
        *(_filled, _framed, _mirrored, _limited, _restored),
    ),
)
def test_an_outline_is_used_as_the_region_of_its_pixels(use):
    # The two figures cancel out in the last rows, which the box of a path's region would hold.
    contours = (
        ((-160, 80), (480, 160), (240, 400)),
        ((80, 560), (400, 560), (240, 700)),
        ((80, 560), (400, 560), (240, 700)),
    )
    outline = RegionOutline(PolygonRegion(contours, loose=False))
    drawn = []
    for region in (outline, RegionGeometry(outline.rectangles)):
        dc = RasterContext(SIZE, SIZE, trace_calls=False)
        use(dc, dc.create_region(region))
        box = dc.get_clip_box()
        dc.pat_blt(0, 0, SIZE, SIZE, 0x005A0049)
        drawn.append((dc.image.tobytes(), box))
    assert drawn[0] == drawn[1]
    assert len(set(drawn[0][0])) > 1


def _outlines(*figures, rows):
    """Closed 28.4 outlines from (x, y), where y goes from -1 to 1 over so many rows."""
    return tuple([(16 * x, round(8 * rows * y)) for x, y in figure] for figure in figures)


SLANTED = (0, -1), (8, -1), (24, 1), (16, 1)
TWO_SIDED = SLANTED, ((0, -1), (16, 0), (0, 1), (4, 0)), ((0, -1), (16, -0.5), (8, 0), (16, 0.5), (0, 1))
FORKED = ((0, -1), (4, 0), (8, -1), (8, 1)), ((0, -1), (4, -1), (4, 0), (12, 0), (12, -1), (16, -1), (16, 1), (0, 1))


@pytest.mark.parametrize(
    "figures, most",
    (
        *(((figure,), 107_374_182) for figure in TWO_SIDED),
        *(((figure,), 14_913_070) for figure in FORKED),
        ((SLANTED, SLANTED), 14_913_070),
        ((((0, -1), (8, -1), (8, -0.5)), ((0, 0.5), (8, 0.5), (8, 1))), 14_913_070),
    ),
)
def test_the_most_rows_of_a_region_of_outlines(figures, most):
    """As the probe ``tall-clips`` found them on Windows, for paths, turned rectangles and turned regions."""
    assert not too_tall(_outlines(*figures, rows=most))
    assert too_tall(_outlines(*figures, rows=most + 2))


@pytest.mark.parametrize("sides, made", ((3, True), (4, False)))
def test_a_path_that_is_too_tall_leaves_the_clip(sides, made):
    dc = RasterContext(SIZE, SIZE, trace_calls=False)
    dc.intersect_clip_rect(4, 4, 40, 40)
    dc.begin_path()
    dc.polygon([(20, -10_000_000), (10, 10_000_000), (50, 0), (90, 10_000_000)][:sides])
    dc.end_path()
    dc.select_clip_path(RGN_COPY)
    assert (dc._state.clip.mask.rectangle != (4, 4, 40, 40)) == made


def test_an_upright_region_fills_nothing_only_if_its_outlines_are_too_tall():
    for rectangles, drawn in (((0, -9, 1, 9),), True), (((0, -9, 1, 9), (2, -9, 3, 9)), False):
        dc = RasterContext(SIZE, SIZE, trace_calls=False)
        dc.set_map_mode(8)
        dc.set_window_extent(1, 1)
        dc.set_viewport_extent(10, 1_000_000)
        dc.fill_region(dc.create_region(RegionGeometry(rectangles)), dc.create_brush(BS_SOLID, 0, 0))
        assert (dc.image.getpixel((5, 5)) == (0, 0, 0)) == drawn


def _played_turned(dc, height, slope):
    """Play a file in a sheared one whose clip is a region of this height, after a small one."""
    size = {"frame": (0, 0, 1280, 1280), "device": ReferenceDevice((1000, 1000), (100, 100))}
    clips = [_region_data((0, 0, 8, 8)), _region_data((20, -height // 2, 28, height // 2))]
    records = [variable.ExtSelectClipRgn(RGN_COPY, clip) for clip in clips]
    fill = fixed.SelectObject(0x80000004), fixed.Rectangle(-500, -500, 500, 500)
    embedded = Metafile.build([*records, *fill], **size).to_bytes()
    comment = struct.pack("<II4iI", 0x43494447, 0x40000004, 0, 0, 128, 128, 1)
    comment += struct.pack("<4I", 0x464D4520, 0x00010000, len(embedded), 44) + embedded
    records = fixed.SetWorldTransform(1.0, 0.0, slope, 1.0, 0.0, 0.0), variable.Comment(comment)
    return play(Metafile.build(records, **size), dc)


@pytest.mark.parametrize("height, column", ((40_000_000, 24), (2**27 - 16, 4)))
def test_a_region_is_drawn_unless_it_is_too_tall_for_gdi(height, column):
    dc = RasterContext(128, 128, trace_calls=False)
    assert _played_turned(dc, height, 2.0**-30) == ()
    assert [x for x in range(128) if dc.image.getpixel((x, 4)) == (0, 0, 0)][4] == column


def test_a_recording_has_the_whole_region_or_refuses_it():
    recorder = Recorder("emf")
    _played_turned(recorder, 20_000, 0.5)
    records = Metafile.from_bytes(recorder.to_bytes()).records
    regions = [record.region for record in records if isinstance(record, variable.ExtSelectClipRgn)]
    left, top, right, bottom = struct.unpack_from("<4i", regions[-1], 16)
    assert (left, top, right, bottom) == (-4980, -10_000, 5028, 10_000)
    with pytest.raises(ResourceLimitError):
        _played_turned(Recorder("emf"), 40_000_000, 2.0**-30)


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


TURN, QUARTER, SHEAR = (0.75, 0.625, -0.625, 0.75), (0.0, 1.0, -1.0, 0.0), (1.0, 0.0, 0.5, 1.0)
LONG, LIMIT = 2**26, 2**27


def _box(region):
    if region is None:
        return None
    if isinstance(region, RegionMask):
        return region.bounds
    return coverage_box(tuple(map(list, region.contours)), fill_mode=region.fill_mode)[0]


@pytest.mark.parametrize(
    "rectangles, transform, box",
    [
        (((-88012976, -105615568, -88012816, -105615472),), (*TURN, 0.0, -134219776.0), (-60, -4111, 116, -3936)),
        (((0, 0, 160, 96), (32, 192, 64, 320)), (*TURN, 0.0, 268439552.0), (-176, 4097, 120, 4376)),
        (((134215680, 0, 134215840, 96),), (*QUARTER, 0.0, 134215680.0), (-96, -4096, 0, -3936)),
        (((-134221824, 0, -134221664, 96),), (*QUARTER, 0.0, 0.0), (-96, 134213632, 0, 134213792)),
        (((-134216704, 268433408, -134216544, 268433504),), (*SHEAR, 0.0, 268433408.0), (0, -4096, 208, -4000)),
        (((0, 0, 12000, 96),), (2.0, 0.0, 0.0, 2.0, 268439552.0, -2147479552.0), (4096, 4096, 28096, 4288)),
        # Corners that cannot be converted: of a call for each end of the topmost side and one for the other.
        (
            ((-134218752, 0, -134206752, 96), (-134218720, 192, -134218688, 320)),
            (2.0, 0.0, 0.0, 2.0, -268437504.0, 0.0),
            (-2048, 0, 19904, 192),
        ),
        (((0, -2147463648, 160, -2147463552),), (0.0, -1.0, 1.0, 0.0, 0.0, 0.0), (0, 0, 0, 0)),
        # Sides of 2^31 sixteenths, and a little less than twice that.
        (((-LONG, 0, LONG, 64),), (1.0, 2.0**-22, 0.0, 1.0, 0.0, 0.0), (-LONG - 16, -15, LONG, 80)),
        (
            ((0, 0, LIMIT - 512, 64),),
            (1.0, -(2.0**-24), -0.5, 1.0, LIMIT - 512.0, 0.0),
            (-117441120, -7, LIMIT - 512, 64),
        ),
        (((512 - LIMIT, 0, LIMIT - 512, 64),), (1.0, 2.0**-22, 0.0, 1.0, 0.0, 0.0), None),
    ],
)
def test_the_corners_of_a_region_wrap(rectangles, transform, box):
    """Answers of ``probe-windows-tall-clips.py --far``."""
    assert transform[1] or transform[2] or fitted_rectangles(rectangles, transform) is None
    region = fitted_outlines(rectangles, transform)
    assert _box(region and region.polygons) == box


@pytest.mark.parametrize(
    "rectangle, transform, box",
    [
        ((-88012976, -105615568, -88012816, -105615472), (*TURN, 0.0, -134219776.0), (-60, -4111, 116, -3936)),
        # The pixels of a translation of 2^28 count as sixteenths.
        ((0, 0, 160, 96), (*TURN, -268439552.0, 600.0), (-16777532, 601, -16777352, 772)),
        (
            (0, 0, 12000, 96),
            (2.0, 0.0, 0.0, 2.0, 268439552.0, -2147479552.0),
            (16777472, -134217472, 16801472, -134217280),
        ),
        ((134215680, 0, 134215840, 96), (*QUARTER, 0.0, 134215680.0), (-96, -4096, 0, -3936)),
        ((-134221824, 0, -134221664, 96), (*QUARTER, 0.0, 0.0), None),  # Logical edges of 2^27.
        ((-134216704, 268433408, -134216544, 268433504), (*SHEAR, 0.0, 268433408.0), None),
    ],
)
def test_the_corners_of_a_clip_rectangle_wrap(rectangle, transform, box):
    """Answers of ``probe-windows-tall-clips.py --far``."""
    dc = RasterContext(SIZE, SIZE, trace_calls=False)
    dc.set_graphics_mode(2)
    dc.set_world_transform(*transform)
    assert _box(dc._state.clip_shape("intersect_clip_rect", *rectangle)) == box
    assert _box(dc._state.clip_shape("exclude_clip_rect", *rectangle)) == box


@pytest.mark.parametrize(("loose", "bottom"), ((True, 93), (False, 92)))
def test_the_box_of_a_path_that_goes_down_twice_counts_rows_without_pixels(loose, bottom):
    # A mitred line, whose last row has no pixel's centre inside. Windows gives this box for the path.
    points = ((201, 281), (1696, 621), (504, 1473), (457, 1408), (1577, 608), (1592, 679), (184, 359))
    assert PolygonRegion((points,), fill_mode=WINDING, loose=loose).box[3] == bottom
