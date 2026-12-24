import random
import struct
from dataclasses import replace
from itertools import product

import pytest

from pillow_wmf import RasterContext
from pillow_wmf.bitmap import RGBBitmap, read_dib
from pillow_wmf.blit import StretchAxis
from pillow_wmf.constants import COLORONCOLOR
from pillow_wmf.objects import BitmapData
from pillow_wmf.paint import pattern_rop2, rop2, rop2_row, rop3, rop3_row
from pillow_wmf.transfer import SourceTransfer, TransferMask


@pytest.mark.parametrize("table", range(256))
def test_all_rop3_truth_table_entries(table):
    for p, s, d in product((0, 255), repeat=3):
        index = ((p & 1) << 2) | ((s & 1) << 1) | (d & 1)
        expected = 255 if table & (1 << index) else 0
        assert rop3(table << 16, (p,) * 3, (s,) * 3, (d,) * 3) == (expected,) * 3


def test_mixed_colour_bits_and_ignored_code_word():
    p, s, d = (0x35, 0xA7, 0x19), (0x89, 0x23, 0xBE), (0x76, 0x58, 0xC1)
    for table in range(256):
        expected = tuple(
            sum(
                ((table >> ((((a >> bit) & 1) << 2) | (((b >> bit) & 1) << 1) | ((c >> bit) & 1))) & 1) << bit
                for bit in range(8)
            )
            for a, b, c in zip(p, s, d, strict=True)
        )
        assert rop3((table << 16) | 0x8000FFFF, p, s, d) == expected


def test_exactly_sixteen_source_independent_tables_reduce_to_rop2():
    modes = []
    for table in range(256):
        mode = pattern_rop2(table << 16)
        independent = all(((table >> i) & 1) == ((table >> (i ^ 2)) & 1) for i in range(8))
        assert (mode is not None) == independent
        if mode is not None:
            modes.append(mode)
            for source in ((0, 0, 0), (255, 71, 129)):
                assert rop3(table << 16, (19, 87, 211), source, (231, 56, 91)) == rop2(
                    mode, (19, 87, 211), (231, 56, 91)
                )
    assert sorted(modes) == list(range(1, 17))


@pytest.mark.parametrize("seed", range(4))
def test_rows_at_once_are_what_each_pixel_gives(seed):
    generator = random.Random(seed)
    pattern, source, destination = (generator.randbytes(3 * 11) for _ in range(3))

    def pixels(row):
        return [tuple(row[at : at + 3]) for at in range(0, len(row), 3)]

    for table in range(256):
        expected = (
            rop3(table << 16, *three) for three in zip(*map(pixels, (pattern, source, destination)), strict=True)
        )
        assert rop3_row(table << 16, pattern, source, destination) == bytes(c for pixel in expected for c in pixel)
    for mode in range(1, 17):
        expected = (rop2(mode, *two) for two in zip(pixels(source), pixels(destination), strict=True))
        assert rop2_row(mode, source, destination) == bytes(c for pixel in expected for c in pixel)
    with pytest.raises(ValueError):
        rop2_row(17, source, destination)


def transferred(width, height, axis, size, stretch, clipped, gaps=False):
    """A stretched SRCAND over a pattern, and the same pixel by pixel: from a bitmap that the fast way does not know.

    One with ``gaps`` is drawn as TransparentBlt does, and once more through a mask.
    """

    class Other(RGBBitmap):
        direct = False

    generator = random.Random(width * height)
    pixels = bytes(generator.choice((0, 255, 170, 15)) for _ in range(3 * width * height))
    coverage = bytes(generator.choice((0, 0, 1, 255)) for _ in range(width * height)) if gaps else None
    header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 1, 0, 0, 0, 0, 0, 0) + bytes(8)
    bits = generator.randbytes((width + 31) // 32 * 4 * height)
    mask = TransferMask(read_dib(BitmapData("dib", header + bits)), 0, 0)
    results = []
    for kind in (RGBBitmap, Other):
        context = RasterContext(24, 20, background=(250, 160, 90), trace_calls=False)
        context.set_stretch_mode(stretch)
        context.select_object(context.create_brush(2, 0x3377AA, 5))
        if clipped:
            context.exclude_clip_rect(5, 4, 9, 30)
            context.intersect_clip_rect(1, 2, 20, 17)
        painter = context._painter()
        across = StretchAxis.create(2, axis * size[0], -1, width + 2, width)
        down = StretchAxis.create(1, size[1], 0, height, height)
        source = kind(width, height, pixels, coverage)
        if gaps:
            for operation, masked in ((0xCC0020, None), (0x660046, (mask, 0xB8074A)), (0xB8074A, (mask, 0xAA0029))):
                painter.source_blt(SourceTransfer(source, across, down, operation, mask=masked, mode=COLORONCOLOR))
        else:
            painter.source_blt(SourceTransfer(source, across, down, 0x8800C6, pad_bounds=(0, 0, 23, 19)))
            painter.source_blt(SourceTransfer(source, across, down, 0xB8074A))
        results.append(context.image.tobytes())
    return results


@pytest.mark.parametrize("clipped", (False, True))
@pytest.mark.parametrize("stretch", (1, 2, 3))
@pytest.mark.parametrize("axis", (1, -1))
@pytest.mark.parametrize("shape", [(50, 43, (17, 15)), (7, 5, (17, 15)), (17, 15, (17, 15)), (3, 90, (20, 4))])
def test_whole_rows_of_a_transfer_are_what_each_pixel_gives(shape, axis, stretch, clipped):
    width, height, size = shape
    fast, slow = transferred(width, height, axis, size, stretch, clipped)
    assert fast == slow


@pytest.mark.parametrize("clipped", (False, True))
@pytest.mark.parametrize("axis", (1, -1))
@pytest.mark.parametrize("shape", [(50, 43, (17, 15)), (7, 5, (17, 15)), (17, 15, (17, 15)), (1, 1, (20, 4))])
def test_whole_rows_leave_out_the_gaps_of_a_source(monkeypatch, shape, axis, clipped):
    monkeypatch.setattr("pillow_wmf.raster_paint.MASKED_COLUMNS", 0)
    width, height, size = shape
    fast, slow = transferred(width, height, axis, size, 3, clipped, gaps=True)
    assert fast == slow


def test_an_empty_run_beside_an_excluded_clip_draws_nothing():
    context = RasterContext(20, 10, trace_calls=False)
    context.exclude_clip_rect(3, 0, 9, 10)
    before = context.image.tobytes()
    context._painter().spans([(4, 12, 8)], (0, 0, 0), operation=7)
    assert context.image.tobytes() == before


def test_strips_that_read_the_same_columns_again(monkeypatch):
    generator, transfers = random.Random(5), []
    bitmaps = [RGBBitmap(width, 6, generator.randbytes(18 * width)) for width in (9, 40, 40)]
    axes = [
        StretchAxis.create(generator.randint(-3, 9), size, -1, extent, width)
        for size, extent, width in ((30, 9, 9), (30, 40, 40), (-30, 40, 40), (12, 40, 40), (30, 9, 40))
    ]
    for _ in range(120):
        bitmap, across = generator.choice(bitmaps), generator.choice(axes)
        across = replace(across, limit=bitmap.width)
        down = StretchAxis.create(generator.randint(0, 30), generator.choice((3, 9)), 0, 6, 6)
        pad = generator.choice((None, None, (0, 2, 33, 20)))
        operation = generator.choice((0xCC0020, 0x8800C6))
        transfers.append((generator.randint(1, 3), SourceTransfer(bitmap, across, down, operation, pad_bounds=pad)))

    def drawn():
        context, pictures = RasterContext(40, 36, background=(250, 160, 90), trace_calls=False), []
        with context._geometry_budget.activate():
            for stretch, transfer in transfers:
                context.set_stretch_mode(stretch)
                context._painter().source_blt(transfer)
                pictures.append(context.image.tobytes())
        return pictures, len(context._geometry_budget.recent._results)

    recalled, kept = drawn()
    assert 0 < kept < len(transfers)
    monkeypatch.setattr("pillow_wmf.raster_paint.recall", lambda key, make, size: make())
    assert drawn() == (recalled, 0)
