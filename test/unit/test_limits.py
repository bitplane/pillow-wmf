"""A file is never refused for how much it holds, and a small one is never let do more than its size is worth."""

import inspect
import math
import struct
from io import BytesIO

import pytest
from PIL import Image, ImageChops
from verbatim_recorder import EagerRecorder

import pillow_wmf.plugin  # noqa: F401
from pillow_wmf import Limits, RasterContext, Recorder, emf, geometry, render, wmf
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.budget import GeometryBudget, Recent, charge_geometry_points
from pillow_wmf.clip import RegionMask
from pillow_wmf.emf import fixed as gdi
from pillow_wmf.emf import variable
from pillow_wmf.emfplus import Writer, fixed
from pillow_wmf.emfplus.constants import CombineMode
from pillow_wmf.emfplus.drawing import FillRects
from pillow_wmf.emfplus.paths import Path
from pillow_wmf.objects import BitmapData, RegionGeometry
from pillow_wmf.wmf import fixed as wmf_fixed
from pillow_wmf.wmf.objects import Region, Scan

BOX = {"bounds": (0, 0, 99, 99), "frame": (0, 0, 2646, 2646)}
NULL_PEN = 0x80000008
RED_PIXEL = FillRects(0xFFFF0000, ((0, 0, 1, 1),), color_brush=True)


def region(rectangles) -> bytes:
    return RegionGeometry(tuple(rectangles)).data


def emf_of(*records) -> bytes:
    return emf.Metafile.build(records, **BOX).to_bytes()


def emf_plus_of(*records) -> bytes:
    writer = Writer()
    writer.add(*records)
    return writer.metafile(**BOX).to_bytes()


def many_records(kind: str, count: int) -> bytes:
    if kind == "wmf":
        records = [wmf_fixed.SetTextColor(5)] * count
        return wmf.Metafile.build([*records, wmf_fixed.SetPixel(color=255, y=0, x=0)]).to_bytes()
    if kind == "emf":
        return emf_of(*[gdi.SetTextColor(5)] * count, gdi.SetPixelV(0, 0, 255))
    records = [fixed.SetRenderingOrigin(x=0, y=0)] * count
    return emf_plus_of(*records, RED_PIXEL)


@pytest.mark.parametrize("kind", ["wmf", "emf", "emf+"])
def test_any_number_of_records_draws(kind):
    image = render(many_records(kind, 100_001), (100, 100))
    assert (image.getpixel((0, 0)), image.getpixel((1, 1))) == ((255, 0, 0), (255, 255, 255))


@pytest.mark.parametrize("kind", ["wmf", "emf"])
def test_one_record_may_have_any_number_of_points(kind):
    if kind == "wmf":
        source = Recorder()
        source.poly_polygon((((500, 500),) * 30_000,) * 34)
        source.set_pixel(0, 0, 255)
        data = source.to_bytes()
    else:
        outside = variable.Polyline16(bounds=(0, 0, -1, -1), points=((500, 500),) * 1_000_001)
        data = emf_of(gdi.SelectObject(NULL_PEN), outside, gdi.SetPixelV(0, 0, 255))
    assert render(data, (4, 4)).getpixel((0, 0)) == (255, 0, 0)


@pytest.mark.parametrize("kind", ["emf", "emf+"])
def test_any_number_of_states_is_saved(kind):
    if kind == "emf":
        data = emf_of(*[gdi.SaveDC()] * 5000, gdi.RestoreDC(-5000), gdi.SetPixelV(0, 0, 255))
    else:
        saves = [fixed.Save(stack_index=index) for index in range(5000)]
        data = emf_plus_of(*saves, fixed.Restore(stack_index=0), RED_PIXEL)
    assert render(data, (100, 100)).getpixel((0, 0)) == (255, 0, 0)


def test_a_large_file_may_generate_as_much_as_small_ones_could():
    def ellipses(count):
        source = Recorder()
        for _ in range(count):
            source.ellipse(0, 0, 500, 500)
        return source.to_bytes()

    render(ellipses(1500), (50, 50), limits=Limits(max_geometry_points=60_000))
    context = RasterContext(50, 50, limits=Limits(max_geometry_points=60_000))
    with pytest.raises(ResourceLimitError, match="point limit"):
        for _ in range(1500):  # Nothing says how large a file these are from.
            context.ellipse(0, 0, 500, 500)


def test_load_takes_the_same_limits_as_render():
    data = many_records("emf", 10)
    small, enough = Limits(max_bytes=len(data) - 1), Limits(max_bytes=len(data))
    with pytest.raises(ResourceLimitError, match="byte limit"):
        render(data, (4, 4), limits=small)
    with Image.open(BytesIO(data)) as image:
        with pytest.raises(OSError, match=r"byte limit.*Limits\(max_bytes=...\)"):
            image.load(size=(4, 4), limits=small)
        image.load(size=(4, 4), limits=enough)
        assert image.getpixel((0, 0)) == (255, 0, 0)
        with pytest.raises(ValueError, match="already loaded"):
            image.load(limits=enough)


def test_a_bitmap_that_is_all_there_is_never_too_large():
    def bitmap(depth, compression, bits):
        width, height = 4224, 4000  # More than 1 << 24 pixels.
        header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, depth, compression, len(bits), 0, 0, 2, 0)
        pixels = BitmapData("dib", header + b"\0\0\xff\0" * 2 + bits)
        source = Recorder()
        source.stretch_dib(0, 0, 4, 4, 0, 0, width, height, 0xCC0020, 0, pixels)
        return source.to_bytes()

    assert render(bitmap(1, 0, bytes(4224 * 4000 // 8)), (4, 4)).getpixel((0, 0)) == (255, 0, 0)
    with pytest.raises(ResourceLimitError, match="pixel limit"):  # Run lengths.
        render(bitmap(8, 1, b"\0\1"), (4, 4))


def test_a_file_without_bitmaps_draws_when_none_may_be_decoded():
    data = many_records("emf+", 1)
    assert render(data, (100, 100), limits=Limits(max_bitmap_pixels=0)).getpixel((0, 0)) == (255, 0, 0)


def test_the_points_in_memory_at_once_grow_less_than_all_points():
    budget = GeometryBudget.for_picture(4096, 1024, 1000, 0, 0)
    for _ in range(5):
        with budget.activate():
            charge_geometry_points(1000)
    with budget.activate(), pytest.raises(ResourceLimitError, match="point limit"):
        charge_geometry_points(1001)
    budget.grow(1 << 16)
    with budget.activate():
        charge_geometry_points(2000)


ROWS = 400
JAGGED = [(y & 1, y, 50 + (y & 1), y + 1) for y in range(ROWS)]


def saved_clips(kind: str, levels: int, *, change: bool = True) -> bytes:
    """A small file that keeps many states, each with a slightly different copy of a large clip."""
    if kind == "emf+":
        edge = [(float(99 * (y % 2)), float(y)) for y in range(0, 100, 5)]
        path = Path.create([*edge, (99.0, 0.0)], (0, *[1] * (len(edge) - 1), 0x81))
        records = [fixed.SetClipPath(path=0, combine=CombineMode.REPLACE)]
        for level in range(levels):
            records.append(fixed.Save(stack_index=level))
            if change:
                hole = (50.0, float(level % 90), 1.0, 1.0)
                records.append(fixed.SetClipRect(rect=hole, combine=CombineMode.EXCLUDE))
        writer = Writer()
        writer.define(0, path)
        writer.add(*records)
        return writer.metafile(**BOX).to_bytes()
    records = [variable.ExtSelectClipRgn(5, region(JAGGED))]
    if kind == "emf, meta":
        records.append(gdi.SetMetaRgn())
    for _ in range(levels):
        records.append(gdi.SaveDC())
        if change:
            records.append(gdi.OffsetClipRgn(0, 1) if kind == "emf" else variable.ExtSelectClipRgn(5, region(JAGGED)))
    return emf_of(*records)


@pytest.mark.parametrize("kind", ["emf", "emf+"])
def test_the_clips_of_saved_states_are_limited(kind):
    options = {"size": (100, 400), "limits": Limits(max_geometry_points=4000)}
    render(saved_clips(kind, 2), **options)
    render(saved_clips(kind, 1000, change=False), **options)  # All levels share one.
    with pytest.raises(ResourceLimitError, match="Saved clip limit"):
        render(saved_clips(kind, 500), **options)


def test_a_meta_region_that_saved_states_share_counts_once():
    render(saved_clips("emf, meta", 1000, change=False), (100, 400), limits=Limits(max_geometry_points=1000))


@pytest.mark.parametrize("playback", ["gdi", "gdi+"])
@pytest.mark.parametrize("what", ["fill", "frame", "clip"])
def test_drawing_with_one_large_region_again_and_again_is_limited(what, playback):
    def drawn(times):
        source = EagerRecorder()  # Another one makes the region anew for each use.
        source.set_window_origin(0, 0)
        source.set_window_extent(100, 100)
        brush = source.create_brush(0, 255, 0)
        rows = tuple(Scan(y, y + 1, tuple(range(y & 1, 100, 2))) for y in range(100))
        grid = source.create_region(Region((0, 0, 100, 100), rows))
        source.select_object(brush)
        if what == "clip":
            source.select_clip_region(grid)
        for _ in range(times):
            match what:
                case "fill":
                    source.fill_region(grid, brush)
                case "frame":
                    source.frame_region(grid, brush, 1, 1)
                case "clip":
                    source.rectangle(0, 0, 100, 100)
        return source.to_bytes()

    options = {"size": (100, 100), "playback": playback, "limits": Limits(max_painted_pixels=3_000_000)}
    render(drawn(1), **options)
    with pytest.raises(ResourceLimitError, match="limit exceeded"):
        render(drawn(200), **options)


STAR = tuple((x * 7919 % 97, x * 6007 % 89) for x in range(60))


def star_path(*records, times=1, before=()):
    """The same path for each of the records, which use it up."""
    path = gdi.BeginPath(), variable.Polygon16(bounds=(0, 0, 99, 99), points=STAR), gdi.EndPath()
    again = [record for _ in range(times) for one in records for record in (gdi.SaveDC(), one, gdi.RestoreDC(-1))]
    return emf_of(gdi.SelectObject(0x80000004), *before, *path, *again)


@pytest.mark.parametrize(
    "record", [gdi.FillPath(0, 0, 99, 99), gdi.StrokePath(0, 0, 99, 99), gdi.StrokeAndFillPath(0, 0, 99, 99)]
)
@pytest.mark.parametrize("pen", [0, 3])
def test_drawing_with_one_path_again_and_again_is_limited(record, pen):
    pens = gdi.CreatePen(1, 0, pen, 0, 255), gdi.SelectObject(1)
    options = {"size": (100, 100), "limits": Limits(max_painted_pixels=300_000)}
    render(star_path(record, before=pens), **options)
    with pytest.raises(ResourceLimitError, match="limit exceeded"):
        render(star_path(record, before=pens, times=500), **options)


def counted_scans(monkeypatch):
    scans = []
    scanned = geometry._scanned
    monkeypatch.setattr(geometry, "_scanned", lambda *given: scans.append(given) or scanned(*given))
    return scans


@pytest.mark.parametrize("record", [gdi.FillPath(0, 0, 99, 99), gdi.StrokePath(0, 0, 99, 99), gdi.SelectClipPath(5)])
def test_a_path_that_is_used_again_is_scanned_once(record, monkeypatch):
    scans = counted_scans(monkeypatch)
    before = gdi.CreatePen(1, 0, 5, 0, 255), gdi.SelectObject(1)
    render(star_path(record, before=before), (100, 100))
    once = len(scans)
    render(star_path(record, before=before, times=20), (100, 100))
    assert len(scans) == 2 * once > 0


def test_a_region_is_scanned_again_only_for_another_transform(monkeypatch):
    def turned(*angles):
        dc = RasterContext(100, 100, trace_calls=False)
        grid, brush = dc.create_region(RegionGeometry(tuple(JAGGED))), dc.create_brush(0, 255, 0)
        dc.set_graphics_mode(2)
        for angle in angles:
            dc.set_world_transform(math.cos(angle), math.sin(angle), -math.sin(angle), math.cos(angle), 50, 0)
            dc.fill_region(grid, brush)
        return dc.image

    scans = counted_scans(monkeypatch)
    again = turned(0.5, 0.7, 0.5, 0.5)
    assert len(scans) == 2
    assert ImageChops.difference(again, ImageChops.darker(turned(0.5), turned(0.7))).getbbox() is None
    assert ImageChops.difference(again, turned(0.5)).getbbox()


def test_what_is_kept_to_draw_it_again_is_limited():
    kept = Recent(100)
    made = []

    def get(key, size):
        return kept.get(key, lambda: made.append(key) or key, lambda _: size)

    for key in "ab":
        assert get(key, 40) == key
    get("a", 40)
    get("c", 40)  # There is no room for all three, and b was not used for the longest time.
    assert made == ["a", "b", "c"]
    get("a", 40)
    get("b", 40)
    assert made == ["a", "b", "c", "b"]
    get("large", 60)
    get("large", 60)
    get("b", 40)
    assert made == ["a", "b", "c", "b", "large", "large"]
    for key in range(1000):
        get(key, 0)
    made.clear()
    get(0, 0)
    assert made == [0]


def test_recorded_fills_of_a_region_share_its_bytes():
    recorder = Recorder("emf")
    grid = recorder.create_region(RegionGeometry(tuple(JAGGED)))
    brush = recorder.create_brush(0, 255, 0)
    recorder.fill_region(grid, brush)
    recorder.invert_region(grid)
    fill, invert = (record for record in recorder.metafile().records if hasattr(record, "region"))
    assert fill.region is invert.region
    assert emf.Metafile.from_bytes(recorder.to_bytes()).records[-2].region == region(JAGGED)


def test_the_spans_of_a_row_can_be_limited_to_some_pixels():
    mask = RegionMask.from_rectangles([(left, 0, left + 2, 1) for left in range(0, 40, 4)])
    everything = list(mask.spans(0))
    assert everything == [(left, left + 2) for left in range(0, 40, 4)]
    for start in range(-1, 43):
        for end in range(start + 1, 43):
            reached = [(left, right) for left, right in everything if right > start and left < end]
            assert list(mask.spans(0, start, end)) == reached


@pytest.mark.parametrize("name", ["max_bytes", "max_bitmap_pixels", "max_geometry_points", "max_painted_pixels"])
def test_every_limit_is_one_of_limits(name):
    assert getattr(Limits(**{name: 0}), name) == 0
    with pytest.raises(ValueError, match="nonnegative"):
        Limits(**{name: -1})
    assert name in inspect.signature(Limits).parameters
    assert len(inspect.signature(Limits).parameters) == 4  # And none that only the package has a use for.


@pytest.mark.parametrize("limits", [{"max_bitmap_pixels": 3}, {"max_geometry_points": 10}, {"max_painted_pixels": 50}])
def test_pillow_takes_the_same_limits_as_render(limits):
    source = Recorder("emf")
    picture = BitmapData.from_image(Image.new("RGB", (2, 2)))
    source.stretch_dib(0, 0, 4, 4, 0, 0, 2, 2, 0xCC0020, 0, picture)
    for _ in range(20):
        source.ellipse(0, 0, 8, 8)
    data = source.to_bytes()
    limits = Limits(**limits)
    with pytest.raises(ResourceLimitError):
        render(data, (8, 8), limits=limits)
    with Image.open(BytesIO(data)) as image, pytest.raises(OSError, match="limit"):
        image.load(size=(8, 8), limits=limits)
    assert render(data, (8, 8), limits=Limits()).getpixel((0, 0)) == (0, 0, 0)
