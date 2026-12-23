"""AlphaBlend through the HALFTONE engine (BlendFlags bit 0 with a stretched source)."""

import random
import struct

import pytest
from PIL import Image

from pillow_wmf.bitmap import RGBBitmap
from pillow_wmf.blit import BlitAxis, StretchAxis
from pillow_wmf.clip import ClipRegion, RegionMask
from pillow_wmf.constants import COLORONCOLOR, MM_ANISOTROPIC, RGN_DIFF
from pillow_wmf.halftone import output_bounds
from pillow_wmf.halftone_alpha import (
    HalftoneAlpha,
    alpha_image,
    alpha_mix,
    alpha_pixel,
    alpha_scans,
    constant_blend,
    unpremultiplied,
)
from pillow_wmf.objects import BitmapData
from pillow_wmf.raster import RasterContext
from pillow_wmf.raster_paint import RasterPainter
from pillow_wmf.surface import Surface
from pillow_wmf.transfer import AlphaTransfer

SIZE = 64


def dib32(width, height, pixel):
    header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, width * height * 4, 0, 0, 0, 0)
    samples = (pixel(x, y) for y in range(height) for x in range(width))
    return BitmapData("dib", header + b"".join(bytes((b, g, r, a)) for r, g, b, a in samples))


def noise(x, y):
    alpha = (x * 37 + y * 61) % 256
    return (*(alpha * ((x * a + y * b) % 256) // 255 for a, b in ((29, 83), (101, 43), (67, 149))), alpha)


def blended(source, size, rectangle, blend, prepare=lambda dc: None):
    dc = RasterContext(SIZE, SIZE, trace_calls=False)
    for y in range(0, SIZE, 8):
        dc.select_object(dc.create_brush(0, y * 0x030201, 0))
        dc.pat_blt(0, y, SIZE, 8, 0xF00021)
    prepare(dc)
    dc.alpha_blend(*rectangle, 0, 0, *size, blend, source)
    return dc.image.tobytes()


def test_unpremultiplying_rounds_and_wraps():
    pixels = bytes((0, 37, 74, 9, 9, 9, 1, 0, 2, 200, 3, 1))
    result = unpremultiplied(RGBBitmap(4, 1, pixels), bytes((74, 0, 1, 255)))
    # A transparent sample is black, an opaque one unchanged, and 2 / 1 wraps past 255.
    assert result.pixels == bytes((0, 128, 255, 0, 0, 0, 255, 0, 254, 200, 3, 1))


def test_alpha_mix_rounds_once():
    assert alpha_mix((10, 20, 30), (200, 100, 0), 0) == (200, 100, 0)
    assert alpha_mix((10, 20, 30), (200, 100, 0), 255) == (10, 20, 30)
    assert alpha_mix((255, 0, 128), (0, 255, 128), 128) == (128, 127, 128)


def test_a_channel_past_255_carries_into_the_next():
    # Blue comes to 200 + div255(100 * 155) = 261, and red's own carry is lost.
    assert alpha_pixel((250, 10, 200), (100, 0, 100), 100, 255) == (55, 11, 5)


@pytest.mark.parametrize("constant", (0, 1, 127, 128, 254, 255))
@pytest.mark.parametrize("opacities", (None, (0, 255), range(1, 255), range(256)))
def test_pictures_blend_as_their_pixels_do(opacities, constant):
    chosen, size = random.Random(constant), (64, 40)
    source, under = (chosen.randbytes(3 * size[0] * size[1]) for _ in range(2))
    alpha = None if opacities is None else bytes(chosen.choices(opacities, k=size[0] * size[1]))
    expected = [
        alpha_pixel(tuple(source[3 * i : 3 * i + 3]), tuple(under[3 * i : 3 * i + 3]), alpha and alpha[i], constant)
        for i in range(size[0] * size[1])
    ]
    result = alpha_image(source, Image.frombytes("RGB", size, under), alpha, constant)
    assert result.tobytes() == b"".join(map(bytes, expected))


def _random_axis(chosen, limit):
    destination, length = chosen.randrange(-20, 40), chosen.choice((1, 30, 90))
    if chosen.random() < 0.5:
        return BlitAxis(destination, chosen.randrange(-8, limit + 8), length, chosen.choice((-1, 1)))
    source, source_length = chosen.randrange(-8, 6), chosen.randrange(8, 30)
    return StretchAxis(destination, source, length, source_length, chosen.random() < 0.5, limit)


def _blend_by_pixel(painter, transfer):
    pixels, bitmap = painter.surface.pixels(), transfer.bitmap
    for y in range(SIZE):
        for x in range(SIZE):
            covered = all(
                axis.destination <= at < axis.destination + axis.length
                for axis, at in ((transfer.horizontal, x), (transfer.vertical, y))
            )
            if not covered or not painter.state.clip.contains(x, y):
                continue
            for sx in transfer.horizontal.samples(x, COLORONCOLOR):
                for sy in transfer.vertical.samples(y, COLORONCOLOR):
                    if 0 <= sx < bitmap.width and 0 <= sy < bitmap.height:
                        alpha = transfer.alpha and transfer.alpha[sy * bitmap.width + sx]
                        pixels[x, y] = alpha_pixel(bitmap.pixel(sx, sy), pixels[x, y], alpha, transfer.constant)


@pytest.mark.parametrize("blended_pixels", (1, 100, 1 << 16))
def test_scaled_and_clipped_blends_match_their_pixels(monkeypatch, blended_pixels):
    monkeypatch.setattr("pillow_wmf.raster_paint.BLENDED_PIXELS", blended_pixels)
    chosen = random.Random(426)
    drawn = 0
    for _ in range(200):
        width, height = chosen.randrange(6, 24), chosen.randrange(6, 24)
        bitmap = RGBBitmap(width, height, chosen.randbytes(3 * width * height))
        alpha = chosen.choice((None, bytes(chosen.choices((0, 90, 180, 255), k=width * height))))
        axes = _random_axis(chosen, width), _random_axis(chosen, height)
        transfer = AlphaTransfer(bitmap, alpha, *axes, chosen.choice((1, 100, 255)))
        clips = [(chosen.random() < 0.8, *(chosen.randrange(70) for _ in range(4))) for _ in range(chosen.randrange(4))]
        images = []
        background = chosen.randbytes(3 * SIZE * SIZE)
        for paint in (RasterPainter.alpha_blt, _blend_by_pixel):
            dc = RasterContext(SIZE, SIZE, trace_calls=False)
            dc.image.paste(Image.frombytes("RGB", (SIZE, SIZE), background))
            for excluded, left, top, right, bottom in clips:
                (dc.exclude_clip_rect if excluded else dc.intersect_clip_rect)(left, top, right, bottom)
            paint(RasterPainter(dc.surface, dc._state), transfer)
            images.append(dc.image.tobytes())
        assert images[0] == images[1]
        drawn += images[0] != background
    assert drawn > 40


def test_constant_blend_truncates_the_sum_of_two_tables():
    for level in range(256):
        assert constant_blend(255)((level,), (9,), 0, 0) == (level,)
        assert constant_blend(0)((9,), (level,), 0, 0) == (level,)
    assert constant_blend(160)((0,), (64,), 0, 0) == (23,)
    assert constant_blend(128)((255,), (255,), 0, 0) == (255,)


def test_alpha_replicates_when_nothing_is_clipped():
    runs = [(0,), (), (), (1,), (), (2,), (), ()]  # 3 -> 8: runs of 3, 2 and 3.
    for filtering in (None, "fast", "general"):
        assert alpha_scans(3, 8, 0, 8, filtering) == runs
        assert alpha_scans(3, 8, 0, 8, filtering, columns=True) == runs
        assert alpha_scans(4, 4, 1, 3, filtering) == [(1,), (2,)]


def test_clipped_alpha_starts_where_the_colour_filter_reads():
    # Scan 4 of 8 -> 20 covers outputs 10 to 12; the clip starts at 11.
    assert alpha_scans(8, 20, 11, 14, None) == [(4,), (), (5,)]
    # The fast filter reads two scans earlier, and gives the first column its whole run.
    assert alpha_scans(8, 20, 11, 14, "fast") == [(2,), (), (3,)]
    assert alpha_scans(8, 20, 11, 15, "fast", columns=True) == [(2,), (), (), (3,)]
    assert alpha_scans(8, 20, 4, 6, "fast") == [(0,), (1,)]  # Only one scan precedes scan 1.
    # The general filter reads one scan before the first it weighs.
    assert alpha_scans(8, 80, 40, 42, "general") == [(2,), ()]
    assert alpha_scans(8, 80, 49, 51, "general") == [(3,), (4,)]


def test_reduced_alpha_runs():
    assert alpha_scans(9, 6, 0, 6, None) == [(0, 1), (2,), (3, 4), (5,), (6, 7), (8,)]
    # Reduction also reads the scans of the output before the first.
    assert alpha_scans(8, 4, 2, 4, "general") == [(2, 3), (4, 5)]
    assert alpha_scans(8, 4, 1, 3, "general") == [(0, 1), (2, 3)]
    assert alpha_scans(8, 4, 2, 4, None) == [(4, 5), (6, 7)]


def test_reduced_alpha_is_a_running_average():
    def rows(alpha, stride, columns, rows, **reduced):
        return [tuple(row) for row in HalftoneAlpha(bytes(alpha), stride, (0, 0), columns, rows, **reduced)]

    # (0 + 1 + 101) >> 1, then with 200.
    assert rows((0, 101, 200), 3, [(0, 1, 2)], [(0,)], reduce_x=True, reduce_y=True) == [(126,)]
    # Rows alone keep the last one of each run.
    assert rows((10, 20, 30, 40), 1, [(0,)], [(0, 1), (2, 3)], reduce_x=False, reduce_y=True) == [(20,), (40,)]
    # Columns alone also average with the row before, the first with zero.
    one_axis = rows((100, 100, 100, 100), 2, [(0, 1)], [(0,), (), (1,)], reduce_x=True, reduce_y=False)
    assert one_axis == [(75,), (75,), (94,)]


def test_output_bounds_are_loose_for_many_rectangles():
    surface = Surface(SIZE, SIZE)
    bounds = (0, 0, SIZE, SIZE)
    clip = ClipRegion(RegionMask.from_rectangles((bounds,)))
    assert output_bounds(clip, surface, (-5, 3, 20, 99)) == (0, 3, 20, 64)
    assert output_bounds(clip, surface, (70, 3, 90, 99)) is None
    for column in range(0, SIZE, 4):
        clip = clip.combine(RegionMask.from_rectangles(((column, 20, column + 2, 40),)), RGN_DIFF, bounds)
    # Below the notches one rectangle is visible; among them the first column is still counted.
    assert output_bounds(clip, surface, (8, 22, 13, 30)) == (10, 22, 12, 30)
    assert output_bounds(clip, surface, (8, 22, 60, 30)) == (8, 22, 60, 30)


@pytest.mark.parametrize("size", ((16, 12), (50, 50)))
def test_partial_constant_ignores_the_source_alpha(size):
    source = dib32(*size, noise)
    rectangle = (2, 2, 60, 61)
    assert blended(source, size, rectangle, 0x01800100) == blended(source, size, rectangle, 0x00800100)


def test_dc_stretch_mode_and_colour_adjustment_do_not_apply():
    source, size, rectangle = dib32(50, 50, noise), (50, 50), (2, 2, 60, 61)

    def adjust(dc):
        dc.set_stretch_mode(4)
        dc.set_color_adjustment(0, 2, 20000, 10000, 5000, 500, 9000, 30, -20, 40, 25)

    plain = blended(source, size, rectangle, 0x01FF0100)
    assert plain == blended(source, size, rectangle, 0x01FF0100, adjust)
    assert plain != blended(source, size, rectangle, 0x01FF0000)


def test_opaque_constant_without_alpha_is_a_halftone_copy():
    source, size, rectangle = dib32(50, 50, noise), (50, 50), (2, 2, 60, 61)

    def copy(dc):
        dc.set_stretch_mode(4)
        dc.dib_stretch_blt(*rectangle, 0, 0, *size, 0x00CC0020, source)

    assert blended(source, size, rectangle, 0x00FF0100) == blended(source, size, rectangle, 0x00000100, copy)


@pytest.mark.parametrize("extents", ((-1, 1), (1, -1), (-1, -1)))
def test_mirroring_transforms_ignore_bit_0(extents):
    source, size = dib32(20, 16, noise), (20, 16)

    def mirror(dc):
        dc.set_map_mode(MM_ANISOTROPIC)
        dc.set_window_extent(1, 1)
        dc.set_viewport_extent(*extents)
        dc.set_viewport_origin(*(SIZE if extent < 0 else 0 for extent in extents))

    rectangle = (3, 3, 50, 40)
    flagged = blended(source, size, rectangle, 0x01FF0100, mirror)
    assert flagged == blended(source, size, rectangle, 0x01FF0000, mirror)


@pytest.mark.parametrize("change", ({"src_x": 1}, {"src_height": -16}, {"width": -40}))
def test_outside_or_reversed_rectangles_draw_nothing(change):
    arguments = {"x": 10, "y": 10, "width": 40, "height": 40, "source": dib32(20, 16, noise)}
    arguments |= {"src_x": 0, "src_y": 0, "src_width": 20, "src_height": 16, "blend": 0x01FF0100}
    dc = RasterContext(SIZE, SIZE, trace_calls=False)
    dc.alpha_blend(**arguments | change)
    assert set(dc.image.tobytes()) == {255}
