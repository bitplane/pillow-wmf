"""Large bitmaps stay as they are stored, and look like those that become RGB at once."""

import random
import tracemalloc
from math import cos, sin
from struct import pack

import pytest

import pillow_wmf.bitmap
from pillow_wmf import RasterContext
from pillow_wmf.bitmap import IndexedBitmap, RGBBitmap, read_dib
from pillow_wmf.constants import BLACKONWHITE, COLORONCOLOR, HALFTONE, SRCCOPY, WHITEONBLACK
from pillow_wmf.objects import PaletteEntries
from pillow_wmf.wmf.objects import BitmapData

SIZE = WIDTH, HEIGHT = 60, 40


def stretched(mode, *, rop=SRCCOPY, box=(3, 2, 47, 31), usage=0):
    def draw(gdi, source, width, height):
        gdi.set_stretch_mode(mode)
        gdi.stretch_dib(*box, 0, 0, width, height, rop, usage, source)

    return draw


def enlarged(gdi, source, width, height):
    gdi.set_stretch_mode(HALFTONE)
    gdi.stretch_dib(0, 0, 60, 40, 5, 4, 23, 15, SRCCOPY, 0, source)


def adjusted(*options):
    def draw(gdi, source, width, height):
        gdi.set_color_adjustment(0, 0, *options)
        stretched(HALFTONE)(gdi, source, width, height)

    return draw


def turned(call):
    def draw(gdi, source, width, height):
        gdi.set_graphics_mode(2)
        gdi.set_world_transform(cos(0.4), sin(0.4), -sin(0.4), cos(0.4), 12, -4)
        call(gdi, source, width, height)

    return draw


def clipped(gdi, source, width, height):
    gdi.exclude_clip_rect(10, 5, 30, 20)
    stretched(HALFTONE)(gdi, source, width, height)


def brushed(gdi, source, width, height):
    gdi.select_object(gdi.create_brush(2, 0x3377AA, 3))
    stretched(COLORONCOLOR, rop=0xB8074A)(gdi, source, width, height)


def in_palette(gdi, source, width, height):
    entries = tuple((i, 255 - i, i * 7 % 256, 0) for i in range(200))
    gdi.select_palette(gdi.create_palette(PaletteEntries(entries)))
    gdi.realize_palette()
    stretched(COLORONCOLOR, usage=2)(gdi, source, width, height)


def to_device(gdi, source, width, height):
    gdi.set_dib_to_device(2, 1, 50, 30, 3, 5, 4, height - 6, 0, source)


def blended(flags):
    def draw(gdi, source, width, height):
        gdi.alpha_blend(1, 2, 45, 33, 0, 0, width, height, 0x900000 | flags << 8, source)

    return draw


def transparent(gdi, source, width, height):
    gdi.transparent_blt(2, 2, 44, 30, 0, 0, width, height, 0xFFFFFF, source)


def masked(gdi, source, width, height):
    gdi.mask_blt(1, 1, 50, 35, 2, 3, 0xAACC0020, source, indexed(90, 70, 1), 0, 0)


def slanted(gdi, source, width, height):
    gdi.set_stretch_mode(COLORONCOLOR)
    gdi.plg_blt(((5, 2), (50, 8), (9, 36)), 0, 0, width, height, source, None, 0, 0)


def patterned(gdi, source, width, height):
    gdi.select_object(gdi.create_dib_pattern_brush(5, 0, source))
    gdi.pat_blt(0, 0, 60, 40, 0xF00021)


CALLS = {
    "BLACKONWHITE": stretched(BLACKONWHITE),
    "WHITEONBLACK": stretched(WHITEONBLACK),
    "COLORONCOLOR": stretched(COLORONCOLOR),
    "HALFTONE": stretched(HALFTONE),
    "HALFTONE, one axis": stretched(HALFTONE, box=(0, 0, 90, 20)),
    "mirrored": stretched(HALFTONE, box=(50, 35, -45, -30)),
    "unscaled": stretched(COLORONCOLOR, box=(0, 0, 90, 70)),
    "unscaled and mirrored": stretched(COLORONCOLOR, box=(70, 0, -90, 70)),
    "enlarged": enlarged,
    "contrast": adjusted(12000, 10000, 9000, 0, 10000, 5, 5, 0, 0),
    "engine colours": adjusted(10000, 10000, 10000, 0, 10000, 0, 0, 20, 20),
    "clipped": clipped,
    "SRCAND": stretched(COLORONCOLOR, rop=0x8800C6),
    "brush": brushed,
    "palette": in_palette,
    "SetDIBitsToDevice": to_device,
    "turned": turned(stretched(COLORONCOLOR)),
    "turned HALFTONE": turned(stretched(HALFTONE)),
    "AlphaBlend": blended(0),
    "AlphaBlend HALFTONE": blended(1),
    "AlphaBlend, turned": turned(blended(0)),
    "TransparentBlt": transparent,
    "TransparentBlt, turned": turned(transparent),
    "MaskBlt": masked,
    "PlgBlt": slanted,
    "pattern brush": patterned,
}


def indexed(width, height, depth, *, top_down=False, monochrome=False):
    """Squares of two indexes with others in between, which is what the filter for dithered pictures looks for."""
    chosen = random.Random(depth)
    table = bytes(4) + b"\xff\xff\xff\0" if monochrome else chosen.randbytes((4 << depth) - 4) + b"\xff\xff\xff\0"
    stride = (width * depth + 31) // 32 * 4
    rows = [bytes(b ^ (chosen.random() < 0.1) for b in bytes((pattern,)) * stride) for pattern in (0x55, 0xAA, 0xFF)]
    header = pack("<IiiHHIIiiII", 40, width, -height if top_down else height, 1, depth, 0, 0, 0, 0, 0, 0)
    return BitmapData("dib", header + table + b"".join(rows[y * 7 // 5 % 3] for y in range(height)))


def compressed(width, height, depth, *, every=False):
    """Runs, single indexes and gaps. ``every`` index may occur."""
    chosen, data = random.Random(depth), bytearray()
    for _ in range(height):
        x = 0
        while x < width:
            count = min(width - x, chosen.randint(3, 20))
            kind = chosen.randrange(3)
            if kind == 0:
                data += bytes((count, chosen.randrange(256 if every else 200)))
            elif kind == 1:
                data += bytes((0, 2, count, 0))
            else:
                literal = chosen.randbytes(count if depth == 8 else (count + 1) // 2)
                literal = literal if every else bytes(value % 200 for value in literal)
                data += bytes((0, count)) + literal + bytes(len(literal) % 2)
            x += count
        data += bytes(2)
    data += b"\0\1"
    header = pack("<IiiHHIIiiII", 40, width, height, 1, depth, 1 if depth == 8 else 2, len(data), 0, 0, 0, 0)
    return BitmapData("dib", header + chosen.randbytes(4 << depth) + data)


BITMAPS = {
    "1": lambda *size: indexed(*size, 1),
    "1, monochrome": lambda *size: indexed(*size, 1, monochrome=True),
    "1, top-down": lambda *size: indexed(*size, 1, top_down=True),
    "4": lambda *size: indexed(*size, 4),
    "8": lambda *size: indexed(*size, 8),
    "RLE4": lambda *size: compressed(*size, 4),
    "RLE8": lambda *size: compressed(*size, 8),
    "RLE8, every index": lambda *size: compressed(*size, 8, every=True),
}


def drawn(monkeypatch, limit, draw, source, *size):
    monkeypatch.setattr(pillow_wmf.bitmap, "LARGE_BITMAP", limit)
    gdi = RasterContext(*SIZE)
    gdi.set_text_color(0x204060)
    gdi.set_background_color(0xF0D0B0)
    gdi.pat_blt(0, 0, 30, 40, 0x000042)
    draw(gdi, source, *size)
    return gdi.image.tobytes()


@pytest.mark.parametrize("name", BITMAPS)
@pytest.mark.parametrize("call", CALLS)
def test_a_bitmap_looks_the_same_as_it_is_stored(call, name, monkeypatch):
    size = 90, 70
    source = BITMAPS[name](*size)
    at_once = drawn(monkeypatch, 1 << 30, CALLS[call], source, *size)
    assert drawn(monkeypatch, 0, CALLS[call], source, *size) == at_once


@pytest.mark.parametrize("name", BITMAPS)
def test_only_a_large_bitmap_stays_as_it_is_stored(name, monkeypatch):
    layout = read_dib(BITMAPS[name](90, 70))
    monkeypatch.setattr(pillow_wmf.bitmap, "LARGE_BITMAP", 90 * 70)
    small = layout.source()
    monkeypatch.setattr(pillow_wmf.bitmap, "LARGE_BITMAP", 90 * 70 - 1)
    large = layout.source()
    assert (type(small), type(large)) == (RGBBitmap, IndexedBitmap)
    assert large.decoded() == small
    pixels = [small.pixel(x, y) for y in range(70) for x in range(90)]
    assert [large.pixel(x, y) for y in range(70) for x in range(90)] == pixels
    assert [bytes(part) for part in large.column(37, 5, 66)] == [bytes(part) for part in small.column(37, 5, 66)]
    places = [(-1, 3), (0, 0), (89, 69), (41, 17), (90, 0), (5, 70)]
    assert large.gather(places, b"abc") == small.gather(places, b"abc")
    for columns in (range(7, 50), range(49, 6, -1)):
        assert list(large.row_pixels(columns, 11)) == list(small.row_pixels(columns, 11))


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("depth", (1, 4, 8))
def test_a_large_bitmap_takes_little_memory(depth, call):
    size = {1: (4096, 2048), 4: (2048, 1024), 8: (1024, 1100)}[depth]
    source = indexed(*size, depth)
    gdi = RasterContext(*SIZE)
    tracemalloc.start()
    try:
        CALLS[call](gdi, source, *size)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 1.5 * len(source.data)
