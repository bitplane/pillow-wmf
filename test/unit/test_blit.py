from itertools import product
from random import Random

import pytest

from pillow_wmf import FormatError, RasterContext
from pillow_wmf.bitmap import RGBBitmap, encode_dib, encode_dib24, read_dib
from pillow_wmf.bitmap16 import encode_bitmap16
from pillow_wmf.blit import BlitAxis, StretchAxis
from pillow_wmf.constants import BLACKONWHITE, WHITEONBLACK
from pillow_wmf.paint import rop3
from pillow_wmf.raster_paint import RasterPainter
from pillow_wmf.transfer import NOTHING, FailedTransfer, PatternTransfer, SourceTransfer
from pillow_wmf.wmf.objects import BitmapData


@pytest.mark.parametrize(
    "destination,extent,source,source_extent,expected",
    (
        (12, 7, 8, 7, BlitAxis(12, 8, 3)),
        (12, -7, 8, -7, BlitAxis(6, 2, 7)),
        (12, -7, 8, 7, BlitAxis(6, 10, 3, -1)),
        (12, -7, -3, 7, BlitAxis(9, 3, 4, -1)),
        (12, 7, 8, -7, BlitAxis(12, 8, 7, -1)),
        (12, 0, 0, 0, BlitAxis(12, 0, 0)),
    ),
)
def test_unscaled_axis(destination, extent, source, source_extent, expected):
    assert BlitAxis.unscaled(destination, extent, source, source_extent, 11) == expected


def test_axis_source_clipping_is_bounded_for_both_directions():
    for source, extent, mirror in product(range(-16, 17), range(-12, 13), (-1, 1)):
        axis = BlitAxis.unscaled(17, extent * mirror, source, extent, 11)
        assert 0 <= axis.length <= min(11, abs(extent))
        assert all(0 <= axis.source + i * axis.step < 11 for i in range(axis.length))


def test_ternary_axis_uses_half_open_edges_without_an_anchor_correction():
    assert BlitAxis.unscaled(12, -7, 8, -7, 11, anchor_pixel=False) == BlitAxis(5, 1, 7)


@pytest.mark.parametrize("top_down", (False, True))
def test_reflected_ternary_transfer_composes_black_outside_realized_source(top_down):
    context = RasterContext(4, 1, background=(10, 20, 30))
    context.set_window_extent(1, 1)
    context.set_viewport_extent(-1, 1)
    context.set_viewport_origin(3, 0)
    source = encode_dib24(RGBBitmap(1, 1, bytes((10, 20, 30))), top_down=top_down)
    context.dib_bit_blt(0, 0, 3, 1, 0, 0, 0x330008, source)  # NOTSRCCOPY
    assert list(context.image.get_flattened_data()) == [(10, 20, 30), (245, 235, 225), (255, 255, 255), (255, 255, 255)]


@pytest.mark.parametrize("top_down", (False, True))
def test_dib_blt_source_coordinates_are_top_left(top_down):
    source = RGBBitmap(2, 4, bytes(range(24)))  # A row more than the copy reaches, which has another rule at the end.
    context = RasterContext(8, 8)
    context.dib_bit_blt(2, 3, 2, 2, 0, 1, 0xCC0020, encode_dib24(source, top_down=top_down))
    assert context.image.getpixel((2, 3)) == (6, 7, 8)
    assert context.image.getpixel((3, 4)) == (15, 16, 17)
    assert context.image.getpixel((2, 5)) == (255, 255, 255)


def test_all_rop3_tables_ignore_dc_rop2_and_low_code_word():
    source = encode_dib24(RGBBitmap(1, 1, bytes((0x36, 0x79, 0xAB))))
    p, s, d = (0xA5, 0xC3, 0x17), (0x36, 0x79, 0xAB), (0x63, 0x9C, 0xE8)
    for table in range(256):
        context = RasterContext(1, 1, background=d)
        context.select_object(context.create_brush(0, 0x17C3A5, 0))
        context.set_rop2(7)
        context.dib_bit_blt(0, 0, 1, 1, 0, 0, table << 16 | 0xFFFF, source)
        expected = tuple(
            sum(
                ((table >> (((pc >> bit & 1) << 2) | ((sc >> bit & 1) << 1) | (dc >> bit & 1))) & 1) << bit
                for bit in range(8)
            )
            for pc, sc, dc in zip(p, s, d, strict=True)
        )
        assert context.image.getpixel((0, 0)) == expected


def test_null_brush_only_rejects_pattern_dependent_rops():
    context = RasterContext(2, 1)
    context.select_object(context.create_brush(1, 0, 0))
    source = encode_dib24(RGBBitmap(1, 1, bytes((12, 34, 56))))
    context.dib_bit_blt(0, 0, 1, 1, 0, 0, 0xCC0020, source)
    context.dib_bit_blt(1, 0, 1, 1, 0, 0, 0xFC0000, source)
    assert list(context.image.get_flattened_data()) == [(12, 34, 56), (255, 255, 255)]


def test_missing_dib_is_patblt_not_a_self_copy():
    context = RasterContext(3, 1)
    context.select_object(context.create_brush(0, 0x332211, 0))
    context.dib_bit_blt(0, 0, 1, 1, 99, 99, 0xF00021)
    context.dib_bit_blt(1, 0, 1, 1, 0, 0, 0xCC0020)
    assert list(context.image.get_flattened_data()) == [(17, 34, 51), (255, 255, 255), (255, 255, 255)]


@pytest.mark.parametrize(
    "changes,expected",
    (
        ({"source": None, "rop": 0xF00021}, PatternTransfer(0, 0, 1, 1, 0xF00021)),
        ({"rop": 0xF00021}, PatternTransfer(0, 0, 1, 1, 0xF00021)),
        ({"width": 0}, NOTHING),
        ({"src_x": 2}, NOTHING),
    ),
)
def test_transfer_preparation_distinguishes_pattern_from_noop(changes, expected):
    context = RasterContext(3, 3)
    context.set_stretch_mode(4)
    args = {
        "x": 0,
        "y": 0,
        "width": 1,
        "height": 1,
        "src_x": 0,
        "src_y": 0,
        "src_width": 2,
        "src_height": 2,
        "rop": 0xCC0020,
        "source": encode_dib24(RGBBitmap(2, 2, bytes(12))),
    }
    assert context._transfer_preparation().dib_stretch_blt(args | changes) == expected
    with pytest.raises(FailedTransfer):
        context._transfer_preparation().dib_stretch_blt(args | {"source": None})


def test_replication_prepares_a_source_transfer_not_a_noop():
    context = RasterContext(3, 3)
    context.set_stretch_mode(4)
    args = {
        "x": 0,
        "y": 0,
        "width": 3,
        "height": 3,
        "src_x": 0,
        "src_y": 0,
        "src_width": 2,
        "src_height": 2,
        "rop": 0xCC0020,
        "source": encode_dib24(RGBBitmap(2, 2, bytes(12))),
    }
    transfer = context._transfer_preparation().dib_stretch_blt(args)
    assert isinstance(transfer, SourceTransfer)
    assert isinstance(transfer.bitmap, RGBBitmap)
    assert isinstance(transfer.horizontal, StretchAxis)


def test_source_noop_does_not_fall_through_to_pattern_renderer(monkeypatch):
    context = RasterContext(3, 3, trace_calls=True)

    def unexpected_pattern(*args, **kwargs):
        pytest.fail("Source no-op dispatched to PatBlt")

    monkeypatch.setattr(RasterPainter, "pat_blt", unexpected_pattern)
    context.dib_bit_blt(0, 0, 1, 1, 0, 0, 0xCC0020)
    assert context.calls[-1].name == "dib_bit_blt"


@pytest.mark.parametrize("top_down", (False, True))
def test_band_positions_buffer_without_skipping_bytes(top_down):
    source = encode_dib24(RGBBitmap(1, 4, bytes(range(12))), top_down=top_down)
    context = RasterContext(1, 4)
    context.set_dib_to_device(0, 0, 1, 4, 0, 0, 1, 1, 0, source)
    pixels = list(context.image.get_flattened_data())
    assert pixels == [(255, 255, 255), (255, 255, 255), (0, 1, 2) if top_down else (9, 10, 11), (255, 255, 255)]


def test_device_transfer_maps_origin_but_not_dimensions_or_source():
    context = RasterContext(16, 16)
    context.set_window_extent(1, 1)
    context.set_viewport_extent(-3, 2)
    context.set_viewport_origin(12, 1)
    context.set_rop2(7)
    source = encode_dib24(RGBBitmap(2, 1, bytes((1, 2, 3, 4, 5, 6))))
    context.set_dib_to_device(2, 3, 2, 1, 0, 0, 0, 1, 0, source)
    assert context.image.getpixel((6, 7)) == (1, 2, 3)
    assert context.image.getpixel((7, 7)) == (4, 5, 6)
    assert sum(p != (255, 255, 255) for p in context.image.get_flattened_data()) == 2


def test_band_decoder_checks_requested_buffer_and_header_budget():
    source = encode_dib24(RGBBitmap(1, 4, bytes(range(12))))
    band = BitmapData("dib", source.data[:44])
    layout = read_dib(band)
    assert layout.decode(1).pixel(0, 0) == (9, 10, 11)
    with pytest.raises(FormatError, match="Truncated"):
        layout.decode(2)
    with pytest.raises(FormatError, match="limit"):
        read_dib(band, max_pixels=3)
    for rows in (0, -1, 5):
        with pytest.raises(ValueError):
            layout.decode(rows)


@pytest.mark.parametrize("operation", ("dib_bit_blt", "set_dib_to_device"))
def test_truncated_header_fails_natively_without_drawing(operation):
    source = encode_dib24(RGBBitmap(1, 1, bytes((1, 2, 3))))
    source = BitmapData("dib", source.data[:39])
    context = RasterContext(2, 2, trace_calls=True)
    if operation == "dib_bit_blt":
        context.dib_bit_blt(0, 0, 1, 1, 0, 0, 0xCC0020, source)
    else:
        context.set_dib_to_device(0, 0, 1, 1, 0, 0, 0, 1, 0, source)
    assert len(context.calls) == 1  # Failed native drawing still appears in the trace.
    assert set(context.image.get_flattened_data()) == {(255, 255, 255)}


def _damaged(bitmap, damaged, keep):
    return BitmapData(bitmap.format, bitmap.data[:keep]) if damaged else bitmap


def _source(damaged):
    """A non-white 1x1 DIB, or its header without the last byte."""
    return _damaged(encode_dib24(RGBBitmap(1, 1, bytes((1, 2, 3)))), damaged, 39)


def _mask(damaged):
    return _damaged(encode_dib(1, 1, (1,), depth=1, colors=((0, 0, 0), (255, 255, 255))), damaged, 39)


def _bitmap16(damaged):
    """A 4-bpp Bitmap16, which does not select into the RGB32 DC, so a pattern ROP paints; or its bits cut short."""
    return _damaged(encode_bitmap16(4, 1, (1,) * 4, depth=4), damaged, 11)


def _pattern(context, rop, draw):
    context.select_object(context.get_stock_object(4))  # BLACK_BRUSH
    draw(rop)


PATCOPY, SRCCOPY, KEEP_SOURCE = 0xF00021, 0xCC0020, 0xAACC0020
BITMAP_CALLS = {
    "bit_blt": lambda dc, d: _pattern(dc, PATCOPY, lambda rop: dc.bit_blt(0, 0, 1, 1, 0, 0, rop, _bitmap16(d))),
    "stretch_blt": lambda dc, d: _pattern(
        dc, PATCOPY, lambda rop: dc.stretch_blt(0, 0, 2, 2, 0, 0, 4, 1, rop, _bitmap16(d))
    ),
    "dib_bit_blt": lambda dc, d: dc.dib_bit_blt(0, 0, 1, 1, 0, 0, SRCCOPY, _source(d)),
    "dib_stretch_blt": lambda dc, d: dc.dib_stretch_blt(0, 0, 2, 2, 0, 0, 1, 1, SRCCOPY, _source(d)),
    "stretch_dib": lambda dc, d: dc.stretch_dib(0, 0, 2, 2, 0, 0, 1, 1, SRCCOPY, 0, _source(d)),
    "set_dib_to_device": lambda dc, d: dc.set_dib_to_device(0, 0, 1, 1, 0, 0, 0, 1, 0, _source(d)),
    "transparent_blt": lambda dc, d: dc.transparent_blt(0, 0, 1, 1, 0, 0, 1, 1, 0, _source(d)),
    "alpha_blend": lambda dc, d: dc.alpha_blend(0, 0, 1, 1, 0, 0, 1, 1, 0xFF0000, _source(d)),
    "plg_blt": lambda dc, d: dc.plg_blt(((0, 0), (1, 0), (0, 1)), 0, 0, 1, 1, _source(d)),
    "plg_blt mask": lambda dc, d: dc.plg_blt(((0, 0), (1, 0), (0, 1)), 0, 0, 1, 1, _source(False), _mask(d)),
    "mask_blt": lambda dc, d: dc.mask_blt(0, 0, 1, 1, 0, 0, KEEP_SOURCE, _source(d), _mask(False)),
    "mask_blt mask": lambda dc, d: dc.mask_blt(0, 0, 1, 1, 0, 0, KEEP_SOURCE, _source(False), _mask(d)),
}


@pytest.mark.parametrize("operation", BITMAP_CALLS)
def test_damaged_bitmap_fails_the_call_without_refusing_it(operation):
    """A bitmap GDI cannot read makes the call fail without effect, where the whole bitmap draws."""
    for damaged in (False, True):
        context = RasterContext(2, 2)
        BITMAP_CALLS[operation](context, damaged)
        painted = set(context.image.get_flattened_data()) != {(255, 255, 255)}
        assert painted is not damaged


@pytest.mark.parametrize("world", ((1.0, 0.0, 0.0, 1.0, 0.0, 0.0), (0.96, 0.28, -0.28, 0.96, 6.0, 4.0)))
@pytest.mark.parametrize(
    "x,width,height,mask_x,mask_y,draws",
    (
        (0, 13, 9, 2, 1, True),
        (0, 20, 16, 5, 3, False),
        (0, 20, 16, -3, -2, False),
        (13, -13, 9, 2, 1, False),
    ),
)
def test_a_brush_drawn_through_a_mask_stays_within_it_or_draws_nothing(world, x, width, height, mask_x, mask_y, draws):
    """Windows judges the logical size, and left each of these blank whichever way the page was turned."""
    context = RasterContext(32, 32)
    context.set_graphics_mode(2)
    context.set_world_transform(*world)
    context.select_object(context.create_brush(0, 0, 0))
    mask = encode_dib(16, 12, (1,) * 192, depth=1, colors=((0, 0, 0), (255, 255, 255)))
    context.mask_blt(x, 0, width, height, 0, 0, 0x55F00021, None, mask, mask_x, mask_y, 0)
    assert (set(context.image.get_flattened_data()) != {(255, 255, 255)}) is draws


def _masked_brush(world, bits, *, rop=0xAAF00021, clip=None):
    context = RasterContext(32, 32)
    context.set_graphics_mode(2)
    context.set_world_transform(*world)
    context.select_object(context.create_brush(0, 0, 0))
    if clip is not None:
        context.intersect_clip_rect(*clip)
    if bits is None:
        context.pat_blt(0, 0, 16, 12, PATCOPY)
    else:
        mask = encode_dib(16, 12, bits, depth=1, colors=((0, 0, 0), (255, 255, 255)))
        context.mask_blt(0, 0, 16, 12, 0, 0, rop, None, mask, 0, 0, 0)
    return {(x, y) for x, y in product(range(32), range(32)) if context.image.getpixel((x, y)) == (0, 0, 0)}


@pytest.mark.parametrize("world", ((1.0, 0.0, 0.0, 1.0, 0.0, 0.0), (0.96, 0.28, -0.28, 0.96, 6.0, 4.0)))
def test_a_mask_that_chooses_between_equal_operations_is_ignored(world):
    checks = [(x + y) % 2 for y, x in product(range(12), range(16))]
    assert _masked_brush(world, checks, rop=0xF0F00021) == _masked_brush(world, None)


def test_a_clip_moves_the_mask_of_a_brush_a_second_time():
    """What the clip takes off the left and the top is left out of the mask twice, and the mask starts again."""
    bits = [x in (3, 6) for _, x in product(range(12), range(16))]
    world = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    assert {x for x, _ in _masked_brush(world, bits)} == {3, 6}
    assert {x for x, _ in _masked_brush(world, bits, clip=(2, 0, 16, 12))} == {4}
    assert {x for x, _ in _masked_brush(world, bits, clip=(12, 0, 16, 12))} == set()
    assert {x for x, _ in _masked_brush(world, bits, clip=(8, 0, 16, 12))} == {11, 14}


def test_a_null_brush_draws_through_a_mask_where_no_operation_reads_it():
    context = RasterContext(2, 1)
    context.pat_blt(0, 0, 2, 1, 0x42)
    context.select_object(context.create_brush(1, 0, 0))
    mask = encode_dib(2, 1, (0, 1), depth=1, colors=((0, 0, 0), (255, 255, 255)))
    context.mask_blt(0, 0, 2, 1, 0, 0, 0xAAFF0062, None, mask, 0, 0)
    assert list(context.image.get_flattened_data()) == [(0, 0, 0), (255, 255, 255)]


@pytest.mark.parametrize("sourceless", (False, True))
@pytest.mark.parametrize("top_down", (False, True))
def test_each_bit_of_a_mask_picks_the_operation_of_its_pixel(sourceless, top_down):
    """Under a clip with a hole, with the mask further in than the source, and with operations that read all there is."""
    size = width, height = 23, 9
    chance = Random(5)
    page, picture, tile = (
        RGBBitmap(across, down, chance.randbytes(3 * across * down)) for across, down in (size, (30, 12), (8, 8))
    )
    bits = [chance.randrange(2) for _ in range(30 * 14)]
    mask = encode_dib(30, 14, bits, depth=1, colors=((0,) * 3, (255,) * 3), top_down=top_down)
    foreground, background = (0x5A0000, 0xA50000) if sourceless else (0xB80000, 0x960000)
    context = RasterContext(*size)
    context.dib_bit_blt(0, 0, *size, 0, 0, SRCCOPY, encode_dib24(page))
    context.select_object(context.create_dib_pattern_brush(5, 0, encode_dib24(tile)))
    context.exclude_clip_rect(5, 3, 9, 6)
    source = None if sourceless else encode_dib24(picture)
    context.mask_blt(0, 0, *size, 2, 1, background << 8 | foreground, source, mask, 4, 3)
    for x, y in product(range(width), range(height)):
        expected = page.pixel(x, y)
        if not (5 <= x < 9 and 3 <= y < 6):
            operation = foreground if bits[(y + 3) * 30 + x + 4] else background
            read = (0, 0, 0) if sourceless else picture.pixel(x + 2, y + 1)
            expected = rop3(operation, tile.pixel(x % 8, y % 8), read, expected)
        assert context.image.getpixel((x, y)) == expected, (x, y)


def test_a_turned_two_colour_picture_keeps_thin_lines_of_the_winning_colour():
    """At a third of its size a one pixel line survives in the mode that favours it, and not in the other."""
    line = encode_dib(
        24, 24, [x == 12 for _, x in product(range(24), range(24))], depth=1, colors=((0,) * 3, (255,) * 3)
    )

    def white(mode):
        context = RasterContext(32, 32)
        context.set_graphics_mode(2)
        context.set_world_transform(0.32, 0.09, -0.09, 0.32, 12.0, 8.0)
        context.pat_blt(-40, -40, 200, 200, 0x42)
        context.set_stretch_mode(mode)
        context.stretch_dib(0, 0, 24, 24, 0, 0, 24, 24, SRCCOPY, 0, line)
        return sum(pixel == (255, 255, 255) for pixel in context.image.get_flattened_data())

    outside = white(BLACKONWHITE)
    assert white(WHITEONBLACK) >= outside + 8


@pytest.mark.parametrize(
    "create",
    (
        lambda dc, d: dc.create_pattern_brush(
            _damaged(encode_bitmap16(8, 8, (1,) * 64, pattern=True, native_pattern=True), d, 40)
        ),
        lambda dc, d: dc.create_dib_pattern_brush(5, 0, _source(d)),
    ),
)
def test_damaged_pattern_brush_is_a_null_object(create):
    for damaged in (False, True):
        context = RasterContext(2, 2)
        assert context.is_null_object(create(context, damaged)) is damaged


def test_wmf_device_transfer_rejects_short_packed_image_even_with_complete_band():
    source = encode_dib24(RGBBitmap(1, 4, bytes(range(12))))
    context = RasterContext(1, 4, trace_calls=True)
    context.set_dib_to_device(0, 0, 1, 4, 0, 0, 1, 1, 0, BitmapData("dib", source.data[:44]))
    assert len(context.calls) == 1  # Failed native drawing still appears in the trace.
    assert set(context.image.get_flattened_data()) == {(255, 255, 255)}


def test_fully_unavailable_halftone_source_is_a_recorded_noop():
    context = RasterContext(8, 8, trace_calls=True)
    context.set_window_extent(2, 2)
    context.set_viewport_extent(1, 1)
    context.set_stretch_mode(4)
    before = list(context.calls)
    context.dib_bit_blt(0, 0, 3, 3, -4, -4, 0xCC0020, encode_dib24(RGBBitmap(3, 3, bytes(27))))
    assert context.calls[:-1] == before
    assert context.calls[-1].name == "dib_bit_blt"
    assert set(context.image.get_flattened_data()) == {(255, 255, 255)}


@pytest.mark.parametrize(
    "source,destination,expected",
    (
        (2, 5, (0, 0, 1, 1, 1)),
        (7, 5, (0, 2, 3, 4, 6)),
        (11, 2, (2, 8)),
        (9, 1, (4,)),
    ),
)
def test_stretch_centre_phase(source, destination, expected):
    axis = StretchAxis.create(0, destination, 0, source, source)
    assert tuple(next(iter(axis.samples(x, 3))) for x in range(destination)) == expected


def test_and_or_reduce_through_chosen_scan_not_an_area_box():
    axis = StretchAxis.create(0, 2, 0, 9, 9)
    assert tuple(axis.samples(0, 1)) == (0, 1, 2)
    assert tuple(axis.samples(1, 2)) == (3, 4, 5, 6)
    # Trailing scans 7 and 8 are not part of either destination sample.


def test_mirror_follows_source_clipping_without_restarting_dda():
    axis = StretchAxis.create(0, 13, 3, -7, 11)
    assert [tuple(axis.samples(x, 3)) for x in range(13)] == [
        (),
        (),
        (),
        (),
        (),
        (),
        (3,),
        (2,),
        (2,),
        (1,),
        (1,),
        (0,),
        (0,),
    ]


def test_a_mirrored_copy_of_the_same_size_within_a_clip():
    source = RGBBitmap(9, 4, bytes(range(1, 109)))
    context = RasterContext(12, 5, background=(255, 255, 255))
    context.set_stretch_mode(3)
    context.intersect_clip_rect(2, 1, 10, 4)
    context.exclude_clip_rect(5, 2, 7, 3)
    context.dib_stretch_blt(10, 0, -9, 4, 0, 0, 9, 4, 0xCC0020, encode_dib24(source))
    for y, x in product(range(5), range(12)):
        shown = 2 <= x < 10 and 1 <= y < 4 and not (5 <= x < 7 and y == 2)
        assert context.image.getpixel((x, y)) == (source.pixel(10 - x, y) if shown else (255, 255, 255))


def test_reduction_clips_work_to_bitmap_and_requires_selected_scan():
    axis = StretchAxis.create(0, 1, -16000, 32001, 1)
    assert tuple(axis.samples(0, 1)) == (0,)
    axis = StretchAxis.create(0, 1, 0, 9, 4)
    assert tuple(axis.samples(0, 1)) == ()


def test_stretch_mode_is_saved_and_restored():
    context = RasterContext(3, 1)
    context.set_stretch_mode(3)
    context.save_dc()
    context.set_stretch_mode(1)
    source = encode_dib24(RGBBitmap(3, 1, bytes((1, 2, 4, 8, 16, 32, 64, 128, 255))))
    context.dib_stretch_blt(0, 0, 1, 1, 0, 0, 3, 1, 0xCC0020, source)
    context.restore_dc(-1)
    context.dib_stretch_blt(1, 0, 1, 1, 0, 0, 3, 1, 0xCC0020, source)
    context.set_stretch_mode(2)
    context.dib_stretch_blt(2, 0, 1, 1, 0, 0, 3, 1, 0xCC0020, source)
    assert list(context.image.get_flattened_data()) == [(0, 0, 0), (8, 16, 32), (9, 18, 36)]


@pytest.mark.parametrize("stretch_mode", (1, 2, 3))
@pytest.mark.parametrize("extents", ((13, 9, 5, 7), (-13, 9, 5, 7), (4, -6, 11, 9), (9, 9, 9, 9)))
def test_copy_fast_path_matches_generic_source_composition(stretch_mode, extents):
    # SRCPAINT onto black is S | 0 = S through the generic ROP3 path.
    width, height, source_width, source_height = extents
    pixels = bytes((x * 37 + y * 11 + c * 5) & 255 for y in range(9) for x in range(11) for c in range(3))
    source = encode_dib24(RGBBitmap(11, 9, pixels))
    images = []
    for rop, background in ((0xCC0020, (40, 50, 60)), (0xEE0086, (0, 0, 0))):
        context = RasterContext(16, 12, background=background)
        context.set_stretch_mode(stretch_mode)
        context.exclude_clip_rect(3, 2, 6, 5)
        context.stretch_dib(7, 1, width, height, 1, 1, source_width, source_height, rop, 0, source)
        images.append(context.image)
    copy, generic = images
    painted = 0
    for y in range(12):
        for x in range(16):
            # No source colour equals either background.
            if copy.getpixel((x, y)) == (40, 50, 60):
                assert generic.getpixel((x, y)) == (0, 0, 0), (x, y)
            else:
                assert copy.getpixel((x, y)) == generic.getpixel((x, y)), (x, y)
                painted += 1
    assert painted
    assert copy.getpixel((4, 3)) == (40, 50, 60)
