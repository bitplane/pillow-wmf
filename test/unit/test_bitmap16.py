from random import Random
from struct import pack, pack_into
from time import process_time

import pytest
from verbatim_recorder import EagerRecorder

from pillow_wmf import FormatError, Limits, Metafile, PlaceableHeader, RasterContext, Recorder, play
from pillow_wmf.bitmap import RejectedBitmap, RGBBitmap
from pillow_wmf.bitmap16 import encode_bitmap16, monochrome_layout, read_bitmap16
from pillow_wmf.wmf.objects import BitmapData


@pytest.mark.parametrize("pattern", (False, True))
def test_known_monochrome_bytes_and_top_down_word_rows(pattern):
    values = (1, 0, 1, 0, 1, 0)
    source = encode_bitmap16(3, 2, values, pattern=pattern)
    assert source.data == pack("<hhhhBB", 0, 3, 2, 2, 1, 1) + (bytes(22) if pattern else b"") + b"\xa0\0\x40\0"
    assert read_bitmap16(source).decode().pixels == bytes(c for v in values for c in (255 * v,) * 3)


@pytest.mark.parametrize("width", (1, 7, 8, 9, 16, 17, 33))
def test_black_and_white_packs_into_one_bit(width):
    values = Random(width).choices((0, 1), k=3 * width)
    layout = monochrome_layout(RGBBitmap(width, 3, bytes(255 * value for value in values for _ in range(3))))
    source = read_bitmap16(encode_bitmap16(width, 3, values))
    assert (layout.stride, layout.data) == (source.stride, source.data[source.offset :])


@pytest.mark.parametrize("depth", (1, 4, 8, 24, 32))
@pytest.mark.parametrize("width", (1, 3, 7, 8, 9, 15, 16, 17))
def test_word_padding_and_depths(depth, width):
    chance = Random(depth * width)
    samples = [chance.getrandbits(depth) for _ in range(width * 3)]
    colors = [tuple(chance.randbytes(3)) for _ in range(1 << depth)] if depth <= 8 else None
    layout = read_bitmap16(encode_bitmap16(width, 3, samples, depth=depth))
    assert layout.stride == ((width * depth + 15) // 16) * 2
    expected = [colors[v] if colors else (v >> 16 & 255, v >> 8 & 255, v & 255) for v in samples]
    assert layout.decode(colors=colors).pixels == bytes(channel for color in expected for channel in color)


def test_24bit_word_aligned_scanlines_are_not_dib_dword_scanlines():
    source = BitmapData("bitmap16", pack("<hhhhBB", 0, 2, 2, 6, 1, 24) + bytes((3, 2, 1, 6, 5, 4, 9, 8, 7, 12, 11, 10)))
    assert read_bitmap16(source).decode().pixels == bytes(range(1, 13))


def test_indexed_device_bitmap_has_no_implicit_dib_palette():
    source = encode_bitmap16(3, 1, (2, 1, 0), depth=4)
    with pytest.raises(ValueError, match="device's colours"):
        read_bitmap16(source).decode()
    colors = ((7, 11, 13), (17, 23, 29), (31, 37, 41))
    assert read_bitmap16(source).decode(colors=colors).pixels == bytes(colors[2] + colors[1] + colors[0])


@pytest.mark.parametrize("pattern", (False, True))
def test_header_payload_truncation_and_pixel_budget(pattern):
    source = encode_bitmap16(9, 3, (0,) * 27, pattern=pattern)
    with pytest.raises(FormatError, match="limit"):
        read_bitmap16(source, max_pixels=26)
    for size in range(len(source.data)):
        with pytest.raises(FormatError):
            read_bitmap16(BitmapData(source.format, source.data[:size])).decode()


@pytest.mark.parametrize("field,value", ((2, 0), (4, 0), (2, -1), (4, -1), (8, 0), (9, 0)))
def test_transfer_bitmaps_without_bits_or_with_negative_extents_are_rejected(field, value):
    source = encode_bitmap16(1, 1, (0,))
    data = bytearray(source.data)
    pack_into("<B" if field >= 8 else "<h", data, field, value)
    with pytest.raises(RejectedBitmap):
        read_bitmap16(BitmapData(source.format, bytes(data)))


@pytest.mark.parametrize(
    "planes,depth,device",
    ((1, 1, 1), (1, 2, 4), (1, 3, 4), (2, 2, 4), (1, 5, 8), (2, 4, 8), (1, 12, 16), (3, 8, 24), (1, 25, 32),
     (4, 8, 32), (2, 32, None), (33, 1, None), (1, 33, None)),
)  # fmt: skip
def test_create_bitmap_rounds_planes_times_depth_up_to_a_device_format(planes, depth, device):
    width = 3
    header = pack("<hhhhBB", 0, width, 2, 0, planes, depth)
    bits = bytes(((width * planes * depth + 15) // 16) * 2 * 2)
    layout = read_bitmap16(BitmapData("bitmap16", header + bits))
    assert layout.device == device
    assert layout.selects == (device in (1, 32))
    with pytest.raises(RejectedBitmap):
        read_bitmap16(BitmapData("bitmap16", header + bits[:-1]))


def test_pattern_bits_are_copied_as_one_block_into_device_rows():
    # Seven bits per pixel make an 8-bit device bitmap; the packed 7-bit rows
    # are reinterpreted at the 8-bit pitch, and the missing tail is zero.
    header = pack("<hhhhBB", 0, 2, 2, 4, 1, 7)
    bits = bytes((1, 2, 0xAA, 0xBB, 3, 4, 0xCC, 0xDD))
    layout = read_bitmap16(BitmapData("pattern16", header + bytes(26) + bits), native_pattern=True)
    device = layout.device_bitmap()
    assert (device.depth, device.stride, device.data) == (8, 2, bytes((1, 2, 3, 4)))
    header = pack("<hhhhBB", 0, 3, 2, 4, 1, 5)
    layout = read_bitmap16(BitmapData("pattern16", header + bytes(26) + bytes(range(1, 9))), native_pattern=True)
    assert layout.device_bitmap().data == bytes((1, 2, 5, 6, 0, 0, 0, 0))


def test_zero_pattern_extent_makes_the_stock_monochrome_bitmap():
    header = pack("<hhhhBB", 0, 0, 2, 2, 1, 8)
    layout = read_bitmap16(BitmapData("pattern16", header + bytes(26) + bytes(4)), native_pattern=True)
    assert layout.device == 1
    assert layout.device_bitmap().decode().pixels == bytes(3)


def test_native_pattern_layout_is_explicit_not_guessed_from_length():
    source = encode_bitmap16(3, 2, (1, 0, 1, 0, 1, 0), pattern=True, native_pattern=True)
    assert source.data == pack("<hhhhBB", 0, 3, 2, 2, 1, 1) + bytes(26) + b"\xa0\0\x40\0"
    native = read_bitmap16(source, native_pattern=True)
    assert native.offset == 36
    assert native.decode().pixels == bytes((255, 255, 255, 0, 0, 0) * 3)
    assert read_bitmap16(source).decode().pixels == bytes(18)


def test_device_16bit_masks_are_not_assumed_to_be_dib_rgb555():
    source = encode_bitmap16(1, 1, (0x7E0,), depth=16)
    layout = read_bitmap16(source)
    with pytest.raises(ValueError, match="device's colours"):
        layout.decode()


@pytest.mark.parametrize("width,height", ((3000, 3000), (400, 32767)))
def test_large_patterns_are_decoded_in_bulk_and_charged(width, height):
    stride = (width + 15) // 16 * 2
    header = pack("<hhhhBB", 0, width, height, stride, 1, 1)
    source = BitmapData("pattern16", header + bytes(26) + bytes(stride * height))
    dc, started = RasterContext(8, 8), process_time()
    allowance = dc._geometry_budget.bitmap_work
    dc.select_object(dc.create_pattern_brush(source))
    assert process_time() - started < 0.5
    assert allowance - dc._geometry_budget.bitmap_work >= width * height
    dc.pat_blt(0, 0, 8, 8, 0xF00021)
    assert dc.image.getpixel((7, 7)) == (0, 0, 0)


def test_pattern_pitch_is_honoured_but_transfer_pitch_is_derived():
    header = pack("<hhhhBB", 0, 1, 2, 4, 1, 1)
    bits = b"\x80\0\0\0\x80\0\0\0"
    pattern = read_bitmap16(BitmapData("pattern16", header + bytes(22) + bits))
    bitmap = read_bitmap16(BitmapData("bitmap16", header + bits))
    assert pattern.decode().pixels == b"\xff" * 6
    assert bitmap.decode().pixels == b"\xff" * 3 + b"\0" * 3


@pytest.mark.parametrize("stride,planes", ((0, 1), (1, 1), (3, 1), (-2, 1), (2, 2)))
def test_invalid_pattern_pitch_or_planes_are_rejected(stride, planes):
    source = BitmapData("pattern16", pack("<hhhhBB", 0, 9, 1, stride, planes, 1) + bytes(24))
    with pytest.raises(RejectedBitmap, match="scanline"):
        read_bitmap16(source)


def test_incomplete_native_brush_is_null_but_incompatible_depth_is_not():
    dc = RasterContext(8, 8)
    short = dc.create_pattern_brush(encode_bitmap16(1, 1, (1,), pattern=True))
    incompatible = dc.create_pattern_brush(encode_bitmap16(1, 1, (1,), depth=4, pattern=True, native_pattern=True))
    assert dc.is_null_object(short)
    assert not dc.is_null_object(incompatible)
    dc.select_object(incompatible)
    dc.pat_blt(0, 0, 8, 8, 0xF00021)
    assert dc.image.getpixel((0, 0)) == (255, 255, 255)
    dc.pat_blt(0, 0, 8, 8, 0x550009)
    assert dc.image.getpixel((0, 0)) == (0, 0, 0)


@pytest.mark.parametrize("layout", (0, 1))
@pytest.mark.parametrize("height,destination_y,source_y", ((19, 51, 48), (-19, 71, 48)))
def test_self_copy_uses_destination_size_and_independently_mapped_low_source(layout, height, destination_y, source_y):
    """Native fractional BitBlt cases: unequal rounded extents must not stretch."""
    dc = RasterContext(128, 128)
    dc.image.putdata([(x, y, x ^ y) for y in range(128) for x in range(128)])
    original = dc.image.copy()
    dc.set_layout(layout)
    dc.set_window_extent(64, 64)
    dc.set_viewport_extent(96, 80)
    dc.set_window_origin(3, 2)
    dc.set_viewport_origin(7, 5)
    dc.bit_blt(17, destination_y, 24, height, 12, source_y, 0x660046)
    # Native ordered rectangle corners, including RTL's half-open edge.
    left, source_x = (63, 71) if layout else (28, 21)
    top, source_top, count = (66, 63, 24) if height > 0 else (68, 39, 23)
    for y in range(count):
        for x in range(36):
            expected = tuple(
                a ^ b
                for a, b in zip(
                    original.getpixel((left + x, top + y)),
                    original.getpixel((source_x + x, source_top + y)),
                    strict=True,
                )
            )
            assert dc.image.getpixel((left + x, top + y)) == expected


def test_overlapping_source_free_copy_reads_original_pixels():
    dc = RasterContext(8, 1)
    for x in range(8):
        dc.set_pixel(x, 0, x)
    dc.bit_blt(2, 0, 6, 1, 0, 0, 0xCC0020)
    assert list(dc.image.get_flattened_data()) == [(x, 0, 0) for x in (0, 1, 0, 1, 2, 3, 4, 5)]


def test_bitmap_limit_failure_does_not_allocate_a_brush():
    dc = RasterContext(8, 8, limits=Limits(max_bitmap_pixels=3))
    source = encode_bitmap16(2, 2, (0,) * 4, pattern=True, native_pattern=True)
    with pytest.raises(FormatError, match="limit"):
        dc.create_pattern_brush(source)
    assert not dc._objects


@pytest.mark.parametrize("depth", (1, 4, 8, 16, 24, 32))
@pytest.mark.parametrize("operation", ("bit_blt", "stretch_blt"))
def test_embedded_selection_result_controls_whether_pattern_rop_is_reached(depth, operation):
    dc = RasterContext(4, 4)
    source = encode_bitmap16(1, 1, (0,), depth=depth)
    if operation == "bit_blt":
        dc.bit_blt(0, 0, 4, 4, 0, 0, 0x000042, source)
    else:
        dc.stretch_blt(0, 0, 4, 4, 0, 0, 1, 1, 0x000042, source)
    assert dc.image.getpixel((0, 0)) == ((255, 255, 255) if depth in (1, 32) else (0, 0, 0))


@pytest.mark.parametrize("depth", (1, 4, 8, 16, 24, 32))
@pytest.mark.parametrize("operation", ("bit_blt", "stretch_blt"))
@pytest.mark.parametrize("mode", (1, 2, 3, 4))
def test_recorded_embedded_source_transfers_leave_destination_unchanged(depth, operation, mode):
    # Embedded Bitmap16 sources are not selected into the playback DC.
    # Source-dependent transfers therefore do nothing, unlike source-free ROPs.
    recorder = Recorder()
    recorder.set_stretch_mode(mode)
    source = encode_bitmap16(3, 2, (0, 1, 0, 1, 0, 1), depth=depth)
    for rop in (0xCC0020, 0x660046):  # SRCCOPY, SRCINVERT
        if operation == "bit_blt":
            recorder.bit_blt(1, 1, 3, 2, 0, 0, rop, source)
        else:
            recorder.stretch_blt(1, 1, 6, 4, 0, 0, 3, 2, rop, source)
    dc = RasterContext(8, 8)
    dc.image.putdata([(x * 29, y * 31, (x ^ y) * 17) for y in range(8) for x in range(8)])
    before = dc.image.tobytes()
    assert play(Metafile.from_bytes(recorder.to_bytes()), dc, strict=True) == ()
    assert dc.image.tobytes() == before


def test_short_embedded_bitmap_fails_before_pattern_rop_dispatch():
    dc = RasterContext(4, 4)
    source = encode_bitmap16(1, 1, (0,), depth=8)
    dc.bit_blt(0, 0, 4, 4, 0, 0, 0x000042, BitmapData("bitmap16", source.data[:10]))
    assert dc.image.getpixel((0, 0)) == (255, 255, 255)


def test_only_bitmap16_and_pattern_storage_is_read():
    """Files give transfers and pattern brushes only Bitmap16 or pattern storage, so a DIB is a caller's error."""
    with pytest.raises(ValueError, match="Caller passed dib storage"):
        read_bitmap16(BitmapData("dib", bytes(48)))


# Planes and bits per pixel that make every device depth, and two that CreateBitmap fails.
DEVICE_FORMATS = ((1, 1), (1, 2), (2, 2), (1, 4), (1, 7), (1, 8), (2, 4), (1, 12), (1, 16), (3, 8), (1, 24),
                  (1, 25), (4, 8), (1, 32), (2, 32), (1, 33))  # fmt: skip


def _legacy_bitmaps():
    """A WMF with each format as a transfer's bitmap and as a pattern brush."""
    dc = EagerRecorder()
    width, height = 3, 2
    for planes, bits in DEVICE_FORMATS:
        stride = ((width * planes * bits + 15) // 16) * 2
        samples = bytes((0x5A + 37 * i) & 0xFF for i in range(stride * height))
        header = pack("<hhhhBB", 0, width, height, stride, planes, bits)
        source = BitmapData("bitmap16", header + samples)
        for rop in (0xCC0020, 0x660046, 0xF00021, 0xB8074A):
            dc.bit_blt(1, 1, width, height, 0, 0, rop, source)
            dc.stretch_blt(1, 1, 6, 4, 0, 0, width, height, rop, source)
        pattern = BitmapData("pattern16", header + bytes(26) + samples)
        brush = dc.create_pattern_brush(pattern)
        dc.select_object(brush)
        dc.pat_blt(0, 0, 8, 8, 0xF00021)
        dc.rectangle(0, 0, 8, 8)
        dc.bit_blt(1, 1, width, height, 0, 0, 0xB8074A, source)
        dc.delete_object(brush)
    return dc


def test_playback_gives_bitmap16_only_what_it_can_decode(monkeypatch):
    """Playback decodes a Bitmap16 only for a pattern brush on the RGB device: a monochrome one, an 8-bit one with
    the device's colours, or a 32-bit one. Transfers never decode theirs. GDI+ makes other patterns solid black, and
    its recording of a WMF writes only monochrome brushes, which play as 1-bit patterns, and DIB ones. So no file of
    any depth reaches the guards of ``decode`` or ``read_bitmap16``."""
    from pillow_wmf import bitmap16, play, raster_state, transfer
    from pillow_wmf.emf import recorder_bitmaps, recorder_objects
    from pillow_wmf.emfplus import Graphics
    from pillow_wmf.emfplus.wmf_picture import converted
    from pillow_wmf.wmf import Limits

    formats, decoded = set(), set()
    read, decode = bitmap16.read_bitmap16, bitmap16.Bitmap16Layout.decode

    def reading(bitmap, **options):
        formats.add(bitmap.format)
        return read(bitmap, **options)

    def decoding(layout, *, colors=None):
        decoded.add((layout.depth, colors is not None))
        return decode(layout, colors=colors)

    for module in (raster_state, transfer, recorder_bitmaps, recorder_objects):
        monkeypatch.setattr(module, "read_bitmap16", reading)
    monkeypatch.setattr(bitmap16.Bitmap16Layout, "decode", decoding)

    dc = _legacy_bitmaps()
    metafile = Metafile.from_bytes(dc.to_bytes())
    assert play(metafile, RasterContext(16, 16), strict=True) == ()
    assert play(dc.to_bytes(placeable=PlaceableHeader(0, 0, 16, 16)), Graphics(16, 16), strict=True) == ()
    assert play(dc.to_bytes(), Graphics(16, 16), strict=True) == ()
    recording, omissions = converted(metafile, Graphics(16, 16), Limits(), True)
    assert omissions == ()
    assert play(recording, RasterContext(16, 16), strict=True) == ()
    assert formats == {"bitmap16", "pattern16"}
    assert decoded == {(1, False), (8, True), (32, False)}
