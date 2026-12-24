"""How the calls that GDI fails or draws nothing for are recorded, as Windows recorded the ``refused`` sheets."""

import struct

import pytest

from pillow_wmf import RasterContext
from pillow_wmf.emf import Metafile, Recorder, bitmaps
from pillow_wmf.emf.player import Playback
from pillow_wmf.objects import BitmapData, RegionGeometry
from pillow_wmf.wmf import Metafile as WmfMetafile
from pillow_wmf.wmf import Recorder as WmfRecorder

EMPTY = (0, 0, -1, -1)
FAR = 1 << 27


def dib(depth, width=8, height=6, table=b"", core=False):
    stride = (width * depth + 31) // 32 * 4
    header = struct.pack("<IHHHH", 12, width, height, 1, depth)
    if not core:
        header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, depth, *[0] * 6)
    return BitmapData("dib", header + table + b"\x5a" * (stride * height))


PICTURE = dib(24)
MASK = dib(1, table=bytes((0, 0, 0, 0, 255, 255, 255, 0)))


def recorded(kind, recorder):
    return [record for record in Metafile.from_bytes(recorder.to_bytes()).records if type(record).__name__ == kind]


def bounds(record):
    return record.bounds_left, record.bounds_top, record.bounds_right, record.bounds_bottom


SIZES = [(-8, 6, 8, 6), (8, -6, 8, 6), (8, 6, -8, 6), (8, 6, 8, -6)]


@pytest.mark.parametrize("sizes", SIZES)
def test_a_blend_of_negative_size_has_no_bounds(sizes):
    recorder = Recorder()
    recorder.alpha_blend(10, 10, *sizes[:2], 0, 0, *sizes[2:], 0x00FF0000, PICTURE)
    (record,) = recorded("AlphaBlend", recorder)
    assert bounds(record) == EMPTY
    assert (record.width, record.height, record.src_width, record.src_height) == sizes


@pytest.mark.parametrize("core", (False, True))
@pytest.mark.parametrize(
    "place, drawn",
    (((0, 0, 8, 6), True), ((3, 0, 5, 6), True), ((4, 0, 5, 6), False), ((9, 0, 1, 6), False), ((600, 0, 8, 6), False)),
)
@pytest.mark.parametrize("turned", (False, True))
def test_a_source_that_its_transform_leaves_no_pixels_of_is_black_inside_the_bitmap(core, place, drawn, turned):
    """Also for a BITMAPCOREHEADER, here with a table of palette indexes."""
    width, height, scales = 8, 6, (1.0, 0.01)
    if turned:
        width, height, scales, place = height, width, scales[::-1], (place[1], place[0], place[3], place[2])
    header = struct.pack("<IHHHH", 12, width, height, 1, 1) if core else dib(1, width, height).data[:40]
    info, bits = header + struct.pack("<2H", 0, 1), bytes(4 * height)
    start = 8 + struct.calcsize("<" + bitmaps.AlphaBlend.wire_layout)
    fields = dict.fromkeys(bitmaps.AlphaBlend.fields, 0) | {"src_m11": scales[0], "src_m22": scales[1]}
    fields |= dict(zip(("src_x", "src_y", "src_width", "src_height"), place, strict=True))
    fields |= {"width": 8, "height": 6, "usage": 1, "blend": 0x00800000}
    fields |= {"bitmap_offset": start, "bitmap_size": len(info)}
    fields |= {"bits_offset": start + len(info), "bits_size": len(bits)}
    metafile = Metafile.build([bitmaps.AlphaBlend(**fields, data=info + bits)], frame=(0, 0, 3388, 3383))
    page = RasterContext(8, 6)
    playback = Playback(metafile, page)
    for index, record in enumerate(metafile.records):
        playback.play_record(index, record)
    assert (page.image.convert("L").getextrema() != (255, 255)) == drawn


@pytest.mark.parametrize("sizes", SIZES)
def test_a_transparent_blt_of_negative_size_is_not_recorded(sizes):
    recorder = Recorder()
    recorder.transparent_blt(10, 10, *sizes[:2], 0, 0, *sizes[2:], 0, PICTURE)
    assert not recorded("TransparentBlt", recorder)


def test_a_mask_is_recorded_without_the_source_that_is_not_read():
    recorder = Recorder()
    recorder.mask_blt(0, 0, 8, 6, 1, 2, 0xF0550009, PICTURE, MASK, 0, 0)
    (record,) = recorded("MaskBlt", recorder)
    assert (record.src_x, record.src_y, record.bitmap_size, record.bits_size) == (1, 2, 0, 0)
    assert record.mask_size and record.mask_bits_size


@pytest.mark.parametrize("edge", [FAR - 1, FAR - (1 << 25), 300])
def test_a_frame_too_far_out_to_stroke_has_no_bounds(edge):
    recorder = Recorder()
    region = recorder.create_region(RegionGeometry(((1, 1, 20, 20), (300, 1, max(edge, 310), 20))))
    recorder.frame_region(region, recorder.get_stock_object(4), 1, 1)
    (record,) = recorded("FrameRgn", recorder)
    assert (record.bounds == EMPTY) == (edge > 300)


def played(source, usage=0):
    """The transfers that playing one of each kind of record with this picture records and draws."""
    drawing = Recorder()
    drawing.stretch_dib(0, 0, 8, 6, 0, 0, 8, 6, 0xCC0020, usage, source)
    drawing.set_dib_to_device(0, 0, 8, 6, 0, 0, 0, 6, usage, source)
    metafile = Metafile.from_bytes(drawing.to_bytes())
    target, page = Recorder(), RasterContext(8, 6)
    for context in (target, page):
        playback = Playback(metafile, context)
        for index, record in enumerate(metafile.records):
            playback.play_record(index, record)
    names = [type(record).__name__ for record in Metafile.from_bytes(target.to_bytes()).records]
    return [name for name in names if "DIB" in name], page.image.convert("L").getextrema() != (255, 255)


def test_a_picture_of_two_bits_per_pixel_is_neither_drawn_nor_recorded():
    assert played(dib(2, table=bytes(range(16)))) == ([], False)
    assert played(dib(4, table=bytes(range(64)))) == (["StretchDIBits"] * 2, True)


def test_far_regions_in_a_wmf_keep_the_low_words_of_their_edges():
    recorder = WmfRecorder()
    for box in ((300, 1, FAR - 1, 4), (-FAR, 1, 20, 4), (300, 1, FAR, 4)):
        recorder.select_object(recorder.create_region(RegionGeometry((box,))))
    records = WmfMetafile.from_bytes(recorder.to_bytes()).records
    regions = [record.region for record in records if type(record).__name__ == "CreateRegion"]
    assert [region.bounds for region in regions] == [(300, 1, -1, 4), (0, 1, 20, 4)]  # GDI makes no third.


def test_a_mask_must_hold_the_source_that_is_not_read():
    page = RasterContext(20, 20)
    page.select_object(page.create_brush(0, 0xFF, 0))
    before = page.image.tobytes()
    page.mask_blt(0, 0, 12, 9, 0, 0, 0xF0550009, PICTURE, MASK, 0, 0)
    assert page.image.tobytes() == before
    page.mask_blt(0, 0, 8, 6, 0, 0, 0xF0550009, PICTURE, MASK, 0, 0)
    assert page.image.tobytes() != before
