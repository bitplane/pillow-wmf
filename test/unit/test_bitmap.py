from struct import pack, pack_into, unpack_from

import pytest

from pillow_wmf import FormatError, Limits, RasterContext
from pillow_wmf.bitmap import RejectedBitmap, RGBBitmap, decode_dib, encode_dib, encode_dib24, read_dib
from pillow_wmf.wmf.objects import BitmapData


def test_encoder_has_independent_known_bytes():
    bitmap = RGBBitmap(1, 2, bytes((1, 2, 3, 4, 5, 6)))
    bottom = encode_dib24(bitmap).data
    top = encode_dib24(bitmap, top_down=True).data
    assert unpack_from("<IiiHHIIiiII", bottom) == (40, 1, 2, 1, 24, 0, 8, 0, 0, 0, 0)
    assert unpack_from("<i", top, 8)[0] == -2
    assert bottom[40:] == bytes((6, 5, 4, 0, 3, 2, 1, 0))
    assert top[40:] == bytes((3, 2, 1, 0, 6, 5, 4, 0))


@pytest.mark.parametrize("width", range(1, 9))
def test_encoder_row_alignment(width):
    bitmap = RGBBitmap(width, 3, bytes(range(width * 9)))
    assert len(encode_dib24(bitmap).data) == 40 + ((width * 3 + 3) & ~3) * 3


def test_bitmap_is_owned_immutable_and_bounded():
    with pytest.raises(TypeError):
        RGBBitmap(1, 1, bytearray(3))
    with pytest.raises(ValueError):
        RGBBitmap(0, 1, b"")
    with pytest.raises(ValueError):
        RGBBitmap(1, 1, b"")
    with pytest.raises(IndexError):
        RGBBitmap(1, 1, bytes(3)).pixel(-1, 0)


@pytest.mark.parametrize(
    "height,payload", ((2, bytes((6, 5, 4, 99, 3, 2, 1, 88))), (-2, bytes((3, 2, 1, 99, 6, 5, 4, 88))))
)
def test_decoder_known_bytes_not_encoder_roundtrip(height, payload):
    header = pack("<IiiHHIIiiII", 40, 1, height, 1, 24, 0, 0, 0, 0, 0, 0)
    decoded = decode_dib(BitmapData("dib", header + payload))
    assert decoded == RGBBitmap(1, 2, bytes((1, 2, 3, 4, 5, 6)))


@pytest.mark.parametrize("width", range(1, 9))
@pytest.mark.parametrize("top_down", (False, True))
def test_dib_roundtrip(width, top_down):
    bitmap = RGBBitmap(width, 3, bytes(range(width * 9)))
    assert decode_dib(encode_dib24(bitmap, top_down=top_down)) == bitmap


@pytest.mark.parametrize("length", (0, 3, 20, 39, 40, 43))
def test_truncated_header_or_pixels(length):
    source = encode_dib24(RGBBitmap(1, 1, bytes(3))).data
    with pytest.raises(FormatError):
        decode_dib(BitmapData("dib", source[:length]))


@pytest.mark.parametrize("offset,fmt,value", ((4, "i", 0), (4, "i", -1), (8, "i", 0), (12, "H", 0), (12, "H", 2)))
def test_invalid_header_fields(offset, fmt, value):
    data = bytearray(encode_dib24(RGBBitmap(1, 1, bytes(3))).data)
    pack_into("<" + fmt, data, offset, value)
    with pytest.raises(FormatError):
        decode_dib(BitmapData("dib", bytes(data)))


@pytest.mark.parametrize("compression", (6, 11))
def test_unimplemented_representations_are_not_approximated(compression):
    # Alpha bit fields and CMYK parse, but no RGB decoding is invented for them.
    header = pack("<IiiHHIIiiII", 40, 1, 1, 1, 32, compression, 4, 0, 0, 0, 0)
    masks = pack("<4I", 0xFF0000, 0xFF00, 0xFF, 0xFF000000) if compression == 6 else b""
    with pytest.raises(RejectedBitmap, match="no RGB decoder"):
        decode_dib(BitmapData("dib", header + masks + bytes(4)))


@pytest.mark.parametrize(
    "offset,fmt,value",
    ((0, "I", 12), (0, "I", 64), (0, "I", 108), (14, "H", 2), (14, "H", 8), (16, "I", 1), (16, "I", 3)),
)
def test_header_mutations_without_required_format_data_are_malformed(offset, fmt, value):
    data = bytearray(encode_dib24(RGBBitmap(1, 1, bytes(3))).data)
    pack_into("<" + fmt, data, offset, value)
    with pytest.raises(FormatError):
        decode_dib(BitmapData("dib", bytes(data)))


def test_pixel_budget_checked_before_allocation_and_before_context_commit():
    bitmap = encode_dib24(RGBBitmap(3, 2, bytes(18)))
    with pytest.raises(FormatError, match="limit"):
        decode_dib(bitmap, max_pixels=5)
    context = RasterContext(16, 16, limits=Limits(max_bitmap_pixels=5), trace_calls=True)
    with pytest.raises(FormatError, match="limit"):
        context.create_dib_pattern_brush(5, 0, bitmap)
    assert context.calls == []
    assert context._objects == {}


def test_optional_colour_table_is_skipped_not_decoded_as_pixels():
    data = bytearray(encode_dib24(RGBBitmap(1, 1, bytes((1, 2, 3)))).data)
    pack_into("<I", data, 32, 2)
    bitmap = BitmapData("dib", bytes(data[:40]) + bytes(8) + bytes(data[40:]))
    assert decode_dib(bitmap).pixel(0, 0) == (1, 2, 3)
    with pytest.raises(FormatError):
        decode_dib(BitmapData("dib", bytes(data)))


def test_unknown_palette_usage_is_rejected_and_legacy_bitmap_is_a_caller_error():
    """A WMF's BitBlt and StretchBlt carry Bitmap16s, read by ``read_bitmap16``; every other call carries a DIB."""
    bitmap = encode_dib24(RGBBitmap(1, 1, bytes(3)))
    with pytest.raises(RejectedBitmap):
        decode_dib(bitmap, color_usage=3)
    with pytest.raises(ValueError, match="packed DIB"):
        decode_dib(BitmapData("bitmap16", bytes(20)))


def in_monochrome(source, usage=0):
    return [value // 255 for value in read_dib(source, color_usage=usage).monochrome().pixels[::3]]


def test_rgb_to_mono_is_exact_colour_matching():
    grays = bytes(channel for gray in range(256) for channel in (gray, gray, gray))
    assert in_monochrome(encode_dib24(RGBBitmap(256, 1, grays))) == [0] * 255 + [1]
    almost = b"\xfe\xff\xff\xff\xfe\xff\xff\xff\xfe"
    assert in_monochrome(encode_dib24(RGBBitmap(1, 4, almost + b"\xff" * 3))) == [0, 0, 0, 1]


@pytest.mark.parametrize(
    "depth, masks, samples, expected",
    [
        (16, None, (0x7FFF, 0xFFFF, 0x7FFE, 0), [1, 0, 0, 0]),
        (16, (0xF800, 0x07E0, 0x001F), (0xFFFF, 0x7FFF, 0xFFDF, 0), [1, 0, 0, 0]),
        (32, None, (0xFFFFFF, 0xFFFFFFFF, 0x1FFFFFF, 0), [1, 0, 0, 0]),
    ],
)
def test_a_pixel_with_bits_outside_its_channels_is_not_white(depth, masks, samples, expected):
    source = encode_dib(4, 1, samples, depth=depth, masks=masks)
    assert in_monochrome(source) == expected
    assert in_monochrome(source, 2) == [0] * 4


def test_palette_indices_to_mono():
    # Those of the default palette that are nearer to white than to black. 12 is the gray 0x808080.
    light = {7, 8, 9, 10, 11, 12, 15, 17, 18, 19}
    for first in range(0, 256, 16):
        table = range(first, first + 16)
        source = encode_dib(16, 1, range(16), depth=4, colors=table, color_usage=1)
        assert in_monochrome(source, 1) == [index % 20 in light for index in table]
    # Without a table a monochrome image keeps its bits, and others have no white.
    assert in_monochrome(encode_dib(4, 1, (0, 1, 1, 0), depth=1, color_usage=2), 2) == [0, 1, 1, 0]
    assert in_monochrome(encode_dib(4, 1, (0, 1, 15, 7), depth=4, color_usage=2), 2) == [0] * 4


def test_indexed_to_mono_makes_one_entry_white():
    def converted(*colors, depth=4):
        return in_monochrome(encode_dib(len(colors), 1, range(len(colors)), depth=depth, colors=colors))

    white, black, red, cyan = (255, 255, 255), (0, 0, 0), (255, 0, 0), (0, 255, 255)
    assert converted(white, black, depth=1) == [1, 0]
    # Without white, the one nearest to it.
    assert converted(red, cyan, depth=1) == [0, 1]
    assert converted(black, red, (0, 250, 250), (9, 255, 255)) == [0, 0, 0, 1]
    # The first of equals.
    assert converted(red, white, white, cyan) == [0, 1, 0, 0]
    assert converted(red, (0, 255, 0), (0, 0, 255)) == [1, 0, 0]
    # A short table is filled with black, which is as near as any.
    assert converted(black, black) == [1, 0]


def test_legacy_top_down_creation_is_null_and_selection_preserves_brush():
    context = RasterContext(8, 8)
    first = context.create_brush(0, 0x123456, 0)
    context.select_object(first)
    handle = context.create_dib_pattern_brush(3, 0, encode_dib24(RGBBitmap(1, 1, bytes(3)), top_down=True))
    assert context.is_null_object(handle)
    context.select_object(handle)
    context.pat_blt(0, 0, 8, 8, 0xF00021)
    assert set(context.image.get_flattened_data()) == {(0x56, 0x34, 0x12)}


@pytest.mark.parametrize("style,usage", ((5, 0), (5, 1), (3, 0)))
def test_a_brush_of_a_bitmap_with_a_core_header(style, usage):
    colors = ((255, 0, 0), (0, 0, 255)) if usage == 0 else (13, 16)
    drawn = []
    for size in 12, 40:
        bitmap = encode_dib(2, 2, (0, 1, 1, 0), depth=1, colors=colors, header_size=size, color_usage=usage)
        context = RasterContext(4, 4)
        context.select_object(context.create_dib_pattern_brush(style, usage, bitmap))
        context.pat_blt(0, 0, 4, 4, 0xF00021)
        drawn.append(context.image.tobytes())
    assert drawn[0] == drawn[1] != RasterContext(4, 4).image.tobytes()


def test_mono_brush_uses_live_colours_and_saved_text_state():
    context = RasterContext(4, 4)
    context.select_object(context.create_dib_pattern_brush(3, 0, encode_dib24(RGBBitmap(2, 1, b"\0\0\0\xff\xff\xff"))))
    context.set_background_mode(1)
    context.set_text_color(0x123456)
    context.set_background_color(0xABCDEF)
    context.save_dc()
    context.set_text_color(0)
    context.restore_dc(-1)
    context.pat_blt(0, 0, 4, 4, 0xF00021)
    assert context.image.getpixel((0, 0)) == (0x56, 0x34, 0x12)
    assert context.image.getpixel((1, 0)) == (0xEF, 0xCD, 0xAB)


def test_decoder_does_not_allocate_from_untrusted_size_image():
    data = bytearray(encode_dib24(RGBBitmap(1, 1, bytes(3))).data)
    pack_into("<I", data, 20, 0xFFFFFFFF)
    assert decode_dib(BitmapData("dib", bytes(data))).pixels == bytes(3)


@pytest.mark.parametrize(
    "depth, white, masks, columns",
    [
        (16, 0x7FFF, None, (2, 3)),  # Read from 12 bytes on, six pixels.
        (32, 0xFFFFFF, None, (5, 6)),  # Three pixels.
        (24, 0xFFFFFF, None, (0, 1)),
        (16, 0xFFFF, (0xF800, 0x07E0, 0x001F), (0, 1)),
    ],
)
def test_monochrome_brushes_of_a_wmf_skip_the_place_of_the_channel_masks(depth, white, masks, columns):
    source = encode_dib(8, 8, ([white] * 2 + [0] * 6) * 8, depth=depth, masks=masks)
    context = RasterContext(8, 8, background=(255, 0, 0))
    context.select_object(context.create_dib_pattern_brush(3, 0, source))
    context.pat_blt(0, 0, 8, 8, 0xF00021)
    rows = [[context.image.getpixel((x, y))[2] // 255 for x in range(8)] for y in range(8)]
    marked = [int(x in columns) for x in range(8)]
    # The row that is last in the file is the top one, and ends after the bits.
    assert rows == [[0] * 8 if depth != 24 and not masks else marked] + [marked] * 7


def test_giant_dimensions_rejected_before_missing_pixel_check():
    header = pack("<IiiHHIIiiII", 40, 0x7FFFFFFF, -0x80000000, 1, 24, 0, 0, 0, 0, 0, 0)
    with pytest.raises(FormatError, match="limit"):
        decode_dib(BitmapData("dib", header))
