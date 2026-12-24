"""COLORADJUSTMENT in HALFTONE stretching. Expected levels were read back natively."""

import random

import pytest

from pillow_wmf import Limits, RasterContext
from pillow_wmf.bitmap import RGBBitmap, encode_dib24
from pillow_wmf.color_adjustment import AdjustedBitmap, ColorAdjustment


@pytest.mark.parametrize(
    ("adjustment", "levels"),
    [
        # The fixture's contrast 50 with brightness -50, including near-ties.
        (ColorAdjustment(contrast=50, brightness=-50), {24: 3, 32: 20, 117: 198, 136: 238, 145: 255}),
        (ColorAdjustment(contrast=-50), {20: 10, 60: 29, 255: 121}),
        (ColorAdjustment(contrast=100, brightness=-100), {35: 59, 72: 223, 79: 255}),
        (ColorAdjustment(brightness=20), {0: 19, 255: 255}),
        (ColorAdjustment(gamma=(20000, 20000, 20000)), {128: 64, 224: 197}),
        (ColorAdjustment(black=1000, white=9000 + 1000), {32: 7}),
        (ColorAdjustment(flags=2), {32: 77, 128: 185}),
        (ColorAdjustment(flags=3), {32: 178, 128: 70}),
        (ColorAdjustment(flags=1, contrast=50), {32: 188, 128: 0}),
    ],
)
def test_levels_match_native_halftone_output(adjustment, levels):
    table = adjustment.tables[0]
    assert {value: table[value] for value in levels} == levels


def test_channels_take_their_own_gamma():
    red, green, blue = ColorAdjustment(gamma=(20000, 10000, 10000)).tables
    assert (red[128], green[128], blue[128]) == (64, 128, 128)


def test_channel_mixing_adjustments_use_the_engine():
    assert ColorAdjustment(colorfulness=50).engine and ColorAdjustment(tint=-1).engine
    assert ColorAdjustment(illuminant=3).engine and not ColorAdjustment(illuminant=6).engine
    assert not ColorAdjustment(contrast=50).engine


def test_rows_and_columns_are_adjusted_as_pixels_are():
    adjustment = ColorAdjustment(contrast=30, brightness=-9, gamma=(20000, 10000, 5000))
    plain = RGBBitmap(7, 5, random.Random(625).randbytes(105))
    bitmap = AdjustedBitmap(plain, adjustment)
    pixels = [[bytes(adjustment.apply(plain.pixel(x, y))) for x in range(7)] for y in range(5)]
    assert bitmap.rows(1, 4) == b"".join(b"".join(row) for row in pixels[1:4])
    assert bitmap.run(2, 3, 6) == b"".join(pixels[2][3:6])
    assert list(map(bytes, zip(*bitmap.column(4, 1, 5), strict=True))) == [row[4] for row in pixels[1:5]]


def test_an_adjusted_enlargement_costs_what_a_plain_one_does():
    source = encode_dib24(RGBBitmap(2, 2, bytes(range(12))))
    context = RasterContext(100, 100, trace_calls=False, limits=Limits(max_painted_pixels=10_000))
    context.set_stretch_mode(4)
    context.set_color_adjustment(0, 0, 20000, 10000, 10000, 0, 10000, 30, 0, 0, 0)
    context.stretch_dib(0, 0, 100, 100, 0, 0, 2, 2, 0xCC0020, 0, source)
    assert len(context.image.getcolors()) == 4
