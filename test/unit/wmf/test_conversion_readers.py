"""Regions, brushes and bitmaps that other programs skip, or that keep them from drawing the rest of a file."""

import struct

import pytest

from pillow_wmf import emf, wmf
from pillow_wmf.constants import BS_DIBPATTERN, BS_HATCHED, WINDING
from pillow_wmf.dib_header import DIBHeader
from pillow_wmf.objects import BitmapData, PaletteEntries, PaletteUpdate
from pillow_wmf.playing import play
from pillow_wmf.raster import RasterContext
from pillow_wmf.wmf import fixed, variable
from pillow_wmf.wmf.objects import Region, Scan

DIB_PAL_COLORS = 1
TRANSPARENT, R2_XORPEN = 1, 7
SRCCOPY = 0xCC0020
# A frame around a hole, a step to the right, and a part of its own.
SHAPE = Region(
    (0, 0, 60, 50),
    (
        Scan(0, 10, (0, 30)),
        Scan(10, 20, (0, 10, 20, 30, 40, 60)),
        Scan(20, 30, (0, 30, 40, 60)),
        Scan(30, 40, (30, 45)),
        Scan(40, 50, (45, 60)),
    ),
)


def converted(draw):
    """The WMF of a recording, which has the same pixels as the calls themselves."""

    def picture(target):
        target.rectangle(0, 100, 20, 130)
        draw(target)
        target.rectangle(150, 0, 200, 150)

    recorder = emf.Recorder()
    picture(recorder)
    result = wmf.from_emf(recorder.metafile(), embed=False)
    expected, dc = RasterContext(200, 150), RasterContext(200, 150)
    picture(expected)
    play(result, dc, rect=(0, 0, 199, 149))
    assert dc.image.convert("RGB").tobytes() == expected.image.convert("RGB").tobytes()
    return result


def kinds(metafile):
    return [type(record) for record in metafile.records]


@pytest.mark.parametrize("mode", (1, WINDING))
@pytest.mark.parametrize("brush", ((0, 0x3366CC, 0), (BS_HATCHED, 0x3366CC, 4)))
@pytest.mark.parametrize("call", ("fill", "paint", "invert", "frame", "nothing"))
def test_a_region_is_drawn_without_one(call, brush, mode):
    def draw(recorder):
        recorder.set_polygon_fill_mode(mode)
        recorder.set_background_mode(TRANSPARENT)
        recorder.set_rop2(R2_XORPEN)
        made, region = recorder.create_brush(*brush), recorder.create_region(SHAPE)
        if call == "fill":
            recorder.fill_region(region, made)
        elif call == "frame":
            recorder.frame_region(region, made, 3, 2)
        elif call == "nothing":
            recorder.fill_region(recorder.create_region(None), made)
        else:
            recorder.select_object(made)
            getattr(recorder, f"{call}_region")(region)
        # The mode and the pen are the same as before.
        recorder.polygon(((70, 0), (110, 0), (110, 40), (70, 40), (70, 0), (90, 20), (110, 40), (70, 40)))

    found = kinds(converted(draw))
    assert variable.CreateRegion not in found
    assert found.count(fixed.SaveDC) == found.count(fixed.RestoreDC)


def test_the_outlines_of_a_region_are_few():
    def draw(recorder):
        region = Region((0, 0, 30, 100), tuple(Scan(y, y + 1, (y // 10, 30)) for y in range(100)))
        recorder.fill_region(recorder.create_region(region), recorder.create_brush(0, 0x3366CC, 0))

    (figure,) = (each for each in converted(draw).records if isinstance(each, (variable.Polygon, variable.PolyPolygon)))
    assert isinstance(figure, variable.Polygon) or len(figure.polygons) == 1


def palette_dib(width, height, indices, data):
    header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 8, 0, 0, 0, 0, len(indices), 0)
    return BitmapData("dib", header + struct.pack(f"<{len(indices)}H", *indices) + data)


def test_a_pattern_of_palette_indices_has_the_colours_of_the_moment():
    def draw(recorder):
        palette = recorder.create_palette(PaletteEntries(((255, 0, 0, 0), (0, 255, 0, 0), (0, 0, 255, 0))))
        recorder.select_palette(palette)
        recorder.realize_palette()
        pattern = palette_dib(8, 8, (0, 1, 2), bytes((x + y) % 3 for y in range(8) for x in range(8)))
        brush = recorder.create_dib_pattern_brush(BS_DIBPATTERN, DIB_PAL_COLORS, pattern)
        recorder.select_object(brush)
        recorder.rectangle(0, 0, 40, 40)
        recorder.set_palette_entries(PaletteUpdate(1, ((200, 100, 50, 0),)))
        recorder.realize_palette()
        recorder.rectangle(50, 0, 90, 40)
        recorder.set_brush_origin(3, 1)
        recorder.rectangle(100, 0, 140, 40)

    brushes = [each for each in converted(draw).records if isinstance(each, variable.DibCreatePatternBrush)]
    assert len(brushes) >= 3 and all(brush.color_usage == 0 for brush in brushes)


def test_a_bitmap_of_64_bits_that_gdi_does_not_draw_is_left_out():
    header = struct.pack("<IiiHHIIiiII", 40, 4, 4, 1, 64, 0, 0, 0, 0, 0, 0)

    def draw(recorder):
        recorder.stretch_dib(0, 0, 40, 40, 0, 0, 4, 4, SRCCOPY, 0, BitmapData("dib", header + bytes(128)))

    found = kinds(converted(draw))
    assert not [each for each in found if "Dib" in each.__name__ or "Stretch" in each.__name__]


@pytest.mark.parametrize("depth", (8, 16, 24))
@pytest.mark.parametrize("used", (0, 5, 300))
@pytest.mark.parametrize("size", (40, 52, 64, 108, 124))
def test_a_bitmap_gets_the_header_that_all_programs_know(size, used, depth):
    header = struct.pack("<IiiHHIIiiII", size, 4, 4, 1, depth, 0, 0, 0, 0, used, 0).ljust(size, b"\0")
    count = used or (256 if depth == 8 else 0)
    table = b"".join(bytes((i * 9 % 256, i * 5 % 256, 255 - i % 256, 0)) for i in range(count))
    bits = bytes(i % 5 if depth == 8 else i * 7 % 256 for i in range(4 * depth // 2))

    recorder = emf.Recorder()
    recorder.stretch_dib(0, 0, 40, 40, 0, 0, 4, 4, SRCCOPY, 0, BitmapData("dib", header + table + bits))
    result = wmf.from_emf(recorder.metafile(), embed=False)
    pictures = RasterContext(40, 40), RasterContext(40, 40)
    for metafile, context in zip((recorder.metafile(), result), pictures, strict=True):
        play(metafile, context, rect=(0, 0, 39, 39))
    assert pictures[0].image.tobytes() == pictures[1].image.tobytes()
    (record,) = (each for each in result.records if hasattr(each, "source"))
    assert struct.unpack_from("<I", record.source.data) == (40,)
    assert DIBHeader.read(record.source.data).colors <= (256 if depth == 8 else 0)


def test_a_clip_is_only_taken_away_where_there_is_one():
    def draw(recorder):
        recorder.ext_select_clip_region(None, 5)
        recorder.rectangle(0, 0, 40, 40)
        recorder.save_dc()
        recorder.intersect_clip_rect(5, 5, 30, 30)
        recorder.rectangle(0, 0, 40, 40)
        recorder.restore_dc(-1)
        recorder.ext_select_clip_region(None, 5)
        recorder.rectangle(0, 0, 60, 40)
        recorder.intersect_clip_rect(5, 5, 30, 30)
        recorder.rectangle(0, 0, 40, 40)
        recorder.ext_select_clip_region(None, 5)
        recorder.rectangle(0, 0, 70, 40)

    records = converted(draw).records
    found = [type(each) for each in records if isinstance(each, (fixed.SelectClipRegion, fixed.IntersectClipRect))]
    assert found == [fixed.IntersectClipRect, fixed.IntersectClipRect, fixed.SelectClipRegion]
