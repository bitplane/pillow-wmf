"""Records that other programs understand as Windows does: contours that overlap, and masks next to their pictures."""

import random
import struct
from dataclasses import replace

import pytest

from pillow_wmf import emf, render, wmf
from pillow_wmf.constants import PS_ENDCAP_SQUARE, PS_GEOMETRIC, PS_JOIN_MITER, R2_COPYPEN, WINDING
from pillow_wmf.objects import BitmapData
from pillow_wmf.playing import play
from pillow_wmf.raster import RasterContext
from pillow_wmf.wmf import bitmaps, fixed, variable
from pillow_wmf.wmf.conversion_strips import crosses, strips
from pillow_wmf.wmf.conversion_winding import layers, paints_again

SQUARE = (0, 0), (40, 0), (40, 40), (0, 40)
PS_ENDCAP_FLAT, PS_JOIN_ROUND, PS_JOIN_BEVEL = 0x200, 0, 0x1000
R2_XORPEN = 7
ALTERNATE = 1


def drawn(metafile, size=(200, 150)):
    dc = RasterContext(*size)
    play(metafile, dc, rect=(0, 0, *size))
    return dc.image.convert("RGB")


def moved(points, x, y):
    return tuple((a + x, b + y) for a, b in points)


def filled(contours, mode, size=(120, 120)):
    dc = RasterContext(*size)
    dc.select_object(dc.get_stock_object(4))
    dc.set_polygon_fill_mode(mode)
    for each in contours:
        dc.poly_polygon(each)
    return dc.image.convert("RGB").tobytes()


def test_contours_that_overlap_are_in_different_layers():
    first, second, apart = SQUARE, moved(SQUARE, 20, 20), moved(SQUARE, 70, 0)
    assert layers((first, second, apart)) == [(first, apart), (second,)]
    assert layers((first, apart)) == [(first, apart)]


def test_a_hole_stays_with_its_contour():
    hole = moved(((0, 0), (0, 20), (20, 20), (20, 0)), 10, 10)
    beyond = moved(SQUARE, 30, 30)
    assert layers((SQUARE, hole, beyond)) == [(SQUARE, hole), (beyond,)]


def test_a_contour_that_winds_both_ways_stays_with_those_that_it_meets():
    eight = (0, 0), (40, 40), (40, 0), (0, 40)
    beside = moved(SQUARE, 20, 20)
    assert layers((eight, beside)) == [(eight, beside)]


def test_a_contour_that_overlaps_itself_is_cut():
    twice = (0, 0), (40, 0), (40, 40), (10, 40), (10, 10), (50, 10), (50, 50), (0, 50)
    found = layers((twice,))
    assert len(found) == 2 and not any(crosses(layer) for layer in found)
    assert filled(found, WINDING) == filled([(twice,)], WINDING)


def test_a_contour_that_winds_both_ways_is_not_cut():
    eight = (0, 0), (40, 40), (40, 0), (0, 40)
    assert strips((eight,)) is None
    assert layers((eight,)) == [(eight,)]


@pytest.mark.parametrize("cap", (PS_ENDCAP_SQUARE, PS_ENDCAP_FLAT))
@pytest.mark.parametrize("join", (PS_JOIN_ROUND, PS_JOIN_BEVEL, PS_JOIN_MITER))
@pytest.mark.parametrize("closed", (False, True))
def test_the_joins_of_a_wide_line_have_no_holes_for_other_readers(monkeypatch, cap, join, closed):
    recorder = emf.Recorder()
    recorder.select_object(recorder.ext_create_pen(PS_GEOMETRIC | cap | join, 18, 0x3366CC, 0, 0, ()))
    for x, points in (
        (30, ((0, 0), (90, 60), (0, 60), (90, 0))),
        (180, ((0, 0), (60, 20), (10, 25), (70, 70), (0, 90))),
    ):
        points = [(x + across, 30 + down) for across, down in points]
        (recorder.polygon if closed else recorder.polyline)(points)
    metafile = recorder.metafile()
    result = wmf.from_emf(metafile, embed=False)
    monkeypatch.setattr("pillow_wmf.wmf.target_figures.layers", lambda contours: [contours])
    whole = wmf.from_emf(metafile, embed=False)
    size = tuple(value // 16 for value in next((r.x, r.y) for r in whole.records if isinstance(r, fixed.SetWindowExt)))

    def read(metafile, mode):
        records = [
            replace(record, mode=mode) if isinstance(record, fixed.SetPolyFillMode) else record
            for record in metafile.records
        ]
        return render(replace(metafile, records=tuple(records)).to_bytes(), size).tobytes()

    assert read(whole, WINDING) == read(result, WINDING) == read(result, ALTERNATE) != read(whole, ALTERNATE)


def test_layers_fill_the_same_pixels():
    chance = random.Random(7)
    parted = 0
    for _ in range(150):
        contours = [
            tuple((chance.randrange(100), chance.randrange(100)) for _ in range(chance.choice((3, 3, 4, 7))))
            for _ in range(chance.randrange(2, 7))
        ]
        found = layers(contours)
        assert filled(found, WINDING) == filled([contours], WINDING)
        parted += len(found) > 1
    assert parted > 10


def painted(mode, times):
    dc = RasterContext(4, 1)
    dc.pat_blt(2, 0, 2, 1, 0x000042)  # Black.
    dc.set_rop2(mode)
    dc.select_object(dc.get_stock_object(8))
    for start, brush in (0, 4), (1, 0), (2, 4), (3, 0):  # Black and white, on white and on black.
        dc.select_object(dc.get_stock_object(brush))
        for _ in range(times):
            dc.polygon(moved(((0, 0), (1, 0), (1, 1), (0, 1)), start, 0))
    return dc.image.convert("RGB").tobytes()


@pytest.mark.parametrize("mode", range(1, 17))
def test_only_some_modes_can_paint_twice(mode):
    assert paints_again(mode) == (painted(mode, 1) == painted(mode, 2))


@pytest.mark.parametrize("mode", (R2_COPYPEN, R2_XORPEN))
def test_outlines_that_cross_are_filled_one_after_the_other(monkeypatch, mode):
    recorder = emf.Recorder()
    recorder.select_object(recorder.get_stock_object(8))
    recorder.set_polygon_fill_mode(WINDING)
    recorder.set_rop2(mode)
    recorder.poly_polygon((SQUARE, moved(SQUARE, 20, 20), moved(SQUARE, 70, 0)))
    recorder.select_object(recorder.ext_create_pen(0x10200, 24, 0x3366CC))  # Flat caps.
    recorder.begin_path()
    for line in ((130, 20), (190, 100)), ((190, 20), (130, 100)):
        recorder.polyline(line)
    recorder.end_path()
    recorder.stroke_path()
    metafile = recorder.metafile()
    result = wmf.from_emf(metafile, embed=False)
    count = [len(each.polygons) for each in result.records if isinstance(each, variable.PolyPolygon)]
    assert count == ([2, 1, 1, 1] if mode == R2_COPYPEN else [3, 2])
    monkeypatch.setattr("pillow_wmf.wmf.target_figures.layers", lambda contours: [contours])
    assert drawn(result) == drawn(wmf.from_emf(metafile, embed=False))


def neighbours(metafile):
    """How many bitmaps follow right after another one."""
    transfers = [isinstance(each, (bitmaps.DibStretchBlt, bitmaps.DibBitBlt)) for each in metafile.records]
    return sum(map(all, zip(transfers, transfers[1:], strict=False)))


def dib(width, height, depth, colors, data):
    header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, depth, 0, 0, 0, 0, len(colors), 0)
    return BitmapData("dib", header + b"".join(struct.pack("<I", color) for color in colors) + data)


@pytest.mark.parametrize("colors", ((0, 0xFFFFFF), (0x123456, 0x654321)))
def test_a_mask_stays_next_to_its_picture(colors):
    text, background = colors
    result, expected = (wmf.from_emf(masked(*each), embed=False) for each in (colors, (0, 0xFFFFFF)))
    assert neighbours(result) == 1
    assert drawn(result) == drawn(expected)
    shown = [each.color for each in result.records if isinstance(each, (fixed.SetTextColor, fixed.SetBkColor))]
    assert shown[-2:] == [text, background]


def masked(text, background):
    recorder = emf.Recorder()
    recorder.set_text_color(text)
    recorder.set_background_color(background)
    mask = dib(8, 2, 1, (0, 0xFFFFFF), bytes((0x0F, 0, 0, 0, 0xF0, 0, 0, 0)))
    picture = dib(8, 2, 8, (0xFFFFFF, 0x3366CC), bytes((0, 0, 0, 0, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0)))
    recorder.stretch_dib(10, 10, 80, 20, 0, 0, 8, 2, 0x00EE0086, 0, mask)
    recorder.stretch_dib(10, 10, 80, 20, 0, 0, 8, 2, 0x008800C6, 0, picture)
    recorder.rectangle(100, 10, 120, 30)
    return recorder.metafile()


def test_the_pictures_of_a_mask_blt_stay_together():
    recorder = emf.Recorder()
    mask = dib(8, 2, 1, (0, 0xFFFFFF), bytes((0x0F, 0, 0, 0, 0xF0, 0, 0, 0)))
    picture = dib(8, 2, 8, (0xFFFFFF, 0x3366CC), bytes((0, 0, 0, 0, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0)))
    recorder.mask_blt(10, 10, 8, 2, 0, 0, 0xAACC0020, picture, mask, 0, 0)
    recorder.set_graphics_mode(2)
    recorder.set_world_transform(0.8, 0.6, -0.6, 0.8, 40.0, 0.0)
    recorder.mask_blt(60, 10, 8, 2, 0, 0, 0xAACC0020, picture, mask, 0, 0)
    result = wmf.from_emf(recorder.metafile(), embed=False)
    assert neighbours(result) == 3
    assert [each.rop for each in result.records if hasattr(each, "rop")] == [0xEE0086, 0x8800C6, 0x8800C6, 0x660046]
