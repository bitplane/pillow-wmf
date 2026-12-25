"""Fixtures of WMFs that GDI+ draws, as (name, recorder).

A WMF with placeable bounds plays record by record into them. Without, GDI+
first makes an EMF of it. Each fixture has one part of that, and fails if the
records were played as PlayMetaFile plays them. Only ``scales`` has bitmaps that
change their size, which GDI+ filters by itself.
"""

import struct
from types import SimpleNamespace

import embedded_emf_cases as embedded
from emfplus_gdi_fixtures import (
    COLORREF_GREEN,
    COLORREF_ORANGE,
    COLORREF_WHITE,
    UNTOUCHED,
    mono_dib,
    rgb_dib,
    stock_rows,
)
from emfplus_gdi_fixtures import header as dib_header
from verbatim_recorder import VerbatimRecorder

from pillow_wmf import PlaceableHeader
from pillow_wmf.font_requests import STOCK_FONTS
from pillow_wmf.objects import PaletteEntries
from pillow_wmf.wmf import UnknownRecord
from pillow_wmf.wmf.objects import BitmapData, Font, Region, Scan

RED, BLUE = 0x0000FF, 0xFF0000
SRCCOPY, SRCPAINT, SRCINVERT, DSTINVERT, PATCOPY, NOP = 0xCC0020, 0xEE0086, 0x660046, 0x550009, 0xF00021, 0xAA0029
PATPAINT = 0xFB0A09
CANVAS = (0, 0, 128, 128)


class Drawing(VerbatimRecorder):
    """A recorder whose file has placeable bounds."""

    def __init__(self, bounds=None):
        super().__init__()
        self.bounds = bounds

    def to_bytes(self):
        return super().to_bytes(placeable=PlaceableHeader(*self.bounds) if self.bounds else None)

    def brush(self, color, style=0, hatch=0):
        self.select_object(self.create_brush(style, color, hatch))

    def pen(self, style, width, color=0):
        self.select_object(self.create_pen(style, width, color))


def bitmap(source):
    """A packed DIB from its header with table and its bits."""
    return BitmapData("dib", b"".join(source))


def mapping(dc):
    """Bounds in other units, with the larger edge first; then a window without an origin, which starts at zero."""
    dc.brush(BLUE)
    dc.rectangle(120, 70, 300, 250)
    dc.pen(0, 12, RED)
    dc.ellipse(320, 80, 600, 300)
    dc.set_window_extent(256, 256)
    dc.brush(COLORREF_ORANGE)
    dc.rectangle(8, 144, 120, 240)
    dc.set_window_origin(-128, 0)
    dc.set_window_extent(256, 256)
    dc.ellipse(8, 160, 120, 250)


def viewport(dc):
    """The first viewport of the file becomes the target, and later ones keep their place in it."""
    dc.set_map_mode(8)
    dc.set_window_origin(0, 0)
    dc.set_window_extent(100, 100)
    dc.set_viewport_origin(40, 20)
    dc.set_viewport_extent(300, 200)
    dc.brush(BLUE)
    dc.rectangle(5, 5, 95, 95)
    dc.set_viewport_origin(115, 70)
    dc.set_viewport_extent(150, 100)
    dc.brush(COLORREF_ORANGE)
    dc.ellipse(0, 0, 100, 100)
    dc.set_viewport_origin(301, 33)
    dc.rectangle(0, 0, 60, 60)
    dc.offset_viewport_origin(-100, 4)
    dc.rectangle(0, 0, 20, 20)


def state(dc):
    """GDI+'s own bitmap behind raster operations, colours of a palette, and levels of SaveDC."""
    dc.brush(BLUE)
    dc.pat_blt(8, 8, 24, 24, DSTINVERT)
    dc.set_rop2(7)
    dc.ellipse(20, 8, 60, 40)
    dc.set_rop2(13)
    dc.pen(1, 4, RED)  # A wide dashed pen stays solid, unlike one of an EMF.
    dc.rectangle(72, 8, 120, 40)
    dc.pen(5, 1)
    dc.rectangle(8, 48, 32, 72)
    dc.brush(UNTOUCHED)
    dc.rectangle(16, 56, 24, 64)
    palette = dc.create_palette(PaletteEntries(((200, 40, 40, 0), (40, 160, 60, 0), (60, 60, 220, 0))))
    dc.brush(0x01000007)  # The default palette's light grey.
    dc.rectangle(40, 48, 56, 72)
    dc.select_palette(palette)
    dc.realize_palette()
    dc.brush(0x01000001)
    dc.rectangle(64, 48, 80, 72)
    dc.brush(0x010000FF)
    dc.rectangle(88, 48, 104, 72)
    for x in range(24):
        dc.set_pixel(100 + x, 44, 0x01000002)
    dc.brush(COLORREF_ORANGE)
    dc.save_dc()
    dc.brush(COLORREF_GREEN)
    level = dc.save_dc()
    dc.brush(BLUE)
    dc.save_dc()
    dc.brush(RED)
    dc.restore_dc(level)  # GDI+ restores the last level instead.
    dc.rectangle(8, 80, 32, 104)
    dc.restore_dc(-1)
    dc.rectangle(40, 80, 64, 104)


def transfers(dc):
    """Bitmaps. GDI+ takes one of 32 bits to have masks, and so finds its bits too short."""
    rgb, mono = bitmap(rgb_dib(24, 20)), bitmap(mono_dib(24, 20))
    info, bits = mono_dib(24, 20)
    black_white = bitmap((info[:40] + bytes(4) + b"\xff\xff\xff\0", bits))
    deep = bitmap((dib_header(8, 8, 32), bytes((0, 128, 255, 0)) * 64))
    dc.brush(COLORREF_GREEN)
    dc.pat_blt(0, 60, 128, 68, PATCOPY)
    dc.dib_bit_blt(4, 4, 24, 20, 0, 0, SRCCOPY, rgb)
    dc.dib_bit_blt(32, 4, 16, 8, 4, 3, SRCCOPY, rgb)
    dc.dib_stretch_blt(52, 4, 16, 8, 4, 3, 16, 8, SRCCOPY, rgb)
    dc.stretch_dib(72, 4, 16, 8, 4, 3, 16, 8, SRCCOPY, 0, rgb)
    dc.dib_bit_blt(92, 4, 20, 20, 12, 4, SRCCOPY, rgb)  # Beyond the bitmap.
    dc.stretch_dib(28, 30, -24, 20, 0, 0, 24, 20, SRCCOPY, 0, rgb)
    dc.dib_stretch_blt(32, 30, 24, 20, 3, 0, 1, 20, SRCCOPY, rgb)  # One column.
    dc.dib_bit_blt(60, 30, 8, 8, 0, 0, SRCCOPY, deep)
    dc.stretch_dib(72, 30, 8, 8, 0, 0, 8, 8, SRCCOPY, 0, deep)
    dc.dib_bit_blt(4, 64, 24, 20, 0, 0, SRCPAINT, rgb)
    dc.dib_bit_blt(32, 64, 24, 20, 0, 0, NOP, rgb)
    dc.brush(COLORREF_ORANGE)
    dc.dib_bit_blt(32, 64, 24, 20, 0, 0, PATCOPY, rgb)
    dc.set_text_color(BLUE)
    dc.set_background_color(COLORREF_WHITE)
    dc.dib_bit_blt(60, 64, 24, 20, 0, 0, SRCCOPY, mono)
    dc.dib_bit_blt(88, 64, 24, 20, 0, 0, SRCINVERT, mono)
    dc.dib_bit_blt(4, 92, 24, 20, 0, 0, SRCCOPY, black_white)
    dc.dib_stretch_blt(32, 92, 36, 30, 0, 0, 24, 20, SRCCOPY, black_white)  # GDI stretches this one.


def scales(dc):
    """Bitmaps that change their size, which GDI+ interpolates, in units of a canvas and of the bounds."""
    rgb, mono = bitmap(rgb_dib(24, 20)), bitmap(mono_dib(24, 20))
    dc.brush(COLORREF_GREEN)
    dc.pat_blt(0, 72, 128, 56, PATCOPY)
    dc.dib_stretch_blt(2, 2, 40, 30, 0, 0, 24, 20, SRCCOPY, rgb)
    dc.dib_stretch_blt(44, 2, 30, 30, 4, 3, 15, 12, SRCCOPY, rgb)
    dc.stretch_dib(76, 2, 50, 30, 4, 3, 15, 12, SRCCOPY, 0, rgb)
    dc.stretch_dib(42, 34, -40, 34, 0, 0, 24, 20, SRCCOPY, 0, rgb)
    dc.stretch_dib(44, 34, 40, 34, 0, 0, 24, 20, SRCCOPY, 0, mono)
    dc.dib_stretch_blt(86, 34, 11, 9, 0, 0, 24, 20, SRCCOPY, rgb)
    dc.dib_stretch_blt(2, 76, 40, 30, 0, 0, 24, 20, SRCPAINT, rgb)
    dc.set_window_extent(192, 160)
    dc.dib_bit_blt(80, 100, 24, 20, 0, 0, SRCCOPY, rgb)
    dc.dib_bit_blt(120, 100, 24, 20, 0, 0, SRCINVERT, rgb)


def brushes(dc):
    """Pattern brushes. One of 32 bits fails before it takes a slot, so the next object gets its number."""
    info, bits = mono_dib(8, 8)
    indexed = info[:40] + bytes((1, 0, 2, 0)), bits
    palette = dc.create_palette(PaletteEntries(((200, 40, 40, 0), (40, 160, 60, 0), (60, 60, 220, 0))))
    dc.select_palette(palette)
    dc.select_object(dc.create_dib_pattern_brush(5, 1, bitmap(indexed)))
    dc.rectangle(8, 8, 56, 56)
    dc.select_object(dc.create_dib_pattern_brush(5, 0, bitmap((info, bits))))
    dc.rectangle(64, 8, 120, 56)
    dc.set_text_color(BLUE)
    dc.select_object(dc.create_dib_pattern_brush(3, 0, bitmap((info, bits))))
    dc.rectangle(8, 64, 56, 120)
    deep = dc.create_dib_pattern_brush(5, 0, bitmap((dib_header(8, 8, 32), bytes((160, 0, 160, 0)) * 64)))
    solid = dc.create_brush(0, COLORREF_ORANGE, 0)
    dc.select_object(deep)
    dc.rectangle(64, 64, 88, 120)
    dc.select_object(solid)
    dc.rectangle(96, 64, 120, 120)


def words(dc):
    """Unsmoothed text in a test font, over drawing and beside it."""
    dc.brush(COLORREF_ORANGE)
    dc.rectangle(4, 4, 124, 40)
    for y, height, mode in ((6, -24, 1), (44, -24, 2), (84, -40, 1)):
        face = b"Pillow WMF Test".ljust(32, b"\0")
        dc.select_object(dc.create_font(Font(height=height, weight=400, quality=3, face_name=face)))
        dc.set_background_mode(mode)
        dc.set_text_color(BLUE)
        dc.text_out(8, y, b"ABA")


def stock_words(dc):
    """The sheet of stock fonts of emfplus_gdi_fixtures.py: text before any font, then fonts with the descriptions
    of the stock ones, which GDI+ asks for again as TrueType ones."""
    for index, _, color, runs in stock_rows():
        if index is not None:
            stock = STOCK_FONTS[index]
            values = {name: getattr(stock, name) for name in Font.__dataclass_fields__ if name != "face_name"}
            dc.select_object(dc.create_font(Font(**values, face_name=stock.face_name.encode().ljust(32, b"\0"))))
        dc.set_background_mode(2)
        dc.set_background_color(color)
        dc.set_text_color(color)
        for x, y, string, options, rectangle in runs:
            if options:
                dc.set_background_mode(1)
                dc.set_text_color(0)
            dc.ext_text_out(x, y, string.encode(), options=options, rectangle=rectangle)


def scene(dc):
    """A drawing that does not reach the edges of the canvas. The dashed pen is solid unless it plays in an EMF."""
    dc.brush(BLUE)
    dc.rectangle(20, 20, 70, 60)
    dc.pen(1, 3, RED)
    dc.ellipse(50, 40, 130, 110)


def window(dc):
    """A window scales the recording, but the frame is still the box of what is drawn."""
    dc.set_map_mode(8)
    dc.set_window_origin(10, 10)
    dc.set_window_extent(128, 128)
    scene(dc)


def unscaled(dc):
    """The drawing is as large as the target, so that the bitmap keeps its size in spite of the window."""
    dc.set_window_extent(128, 128)
    dc.brush(COLORREF_ORANGE)
    dc.rectangle(0, 0, 128, 128)
    dc.stretch_dib(20, 30, 48, 40, 0, 0, 48, 40, SRCCOPY, 0, bitmap(rgb_dib(48, 40)))


LIME, YELLOW, NOP_LOW = 0x00FF00, 0x00FFFF, 0xAA0000  # NOP_LOW: no operation, with a low word of zero.
DIBBITBLT, DIBSTRETCHBLT = 0x0940, 0x0B41


def grid(columns=6, rows=6):
    """The corners of cells 18 pixels wide, two apart."""
    return iter([(4 + 20 * column, 4 + 20 * row) for row in range(rows) for column in range(columns)])


def stripes(size=16, *, depth=24, extra=b""):
    """A packed DIB of diagonal stripes of blue and yellow, of 24 bits or of 7 bits that GDI refuses, then ``extra``."""
    stride = (size * 3 + 3) // 4 * 4
    rows = b"".join(
        b"".join(bytes((255, 0, 0)) if (x + y) % 8 < 4 else bytes((0, 255, 255)) for x in range(size)).ljust(
            stride, b"\0"
        )
        for y in range(size)
    )
    info = dib_header(size, size, 24)
    info = info[:14] + depth.to_bytes(2, "little") + info[16:]
    return BitmapData("dib", info + rows + extra)


def run_stripes(size=16):
    """A packed DIB of 8-bit runs of blue and yellow, two bytes longer than a multiple of four."""
    runs = b"".join(bytes((size // 2, y % 2, size - size // 2, 1 - y % 2, 0, 0)) for y in range(size)) + b"\0\1"
    info = dib_header(size, size, 8, 2)
    info = info[:16] + (1).to_bytes(4, "little") + len(runs).to_bytes(4, "little") + info[24:]
    return BitmapData("dib", info + bytes((255, 0, 0, 0, 0, 255, 255, 0)) + runs)


def pattern16(depth, *, planes=1):
    """A legacy pattern of 8 by 8 pixels, as CreatePatternBrush stores it."""
    stride = (8 * depth + 15) // 16 * 2
    header = struct.pack("<hhhhBB", 0, 8, 8, stride, planes, depth)
    return BitmapData("pattern16", header + bytes(22) + bytes((0x0F,)) * stride * 8 * planes)


def record_edges(dc):
    """Brush styles that GDI does not know, and transfers that change nothing."""
    cells = grid()
    dc.brush(LIME)
    dc.pat_blt(0, 0, 128, 128, PATCOPY)
    dc.pen(0, 1, BLUE)
    # A hollow brush, then styles that GDI+ makes solid black.
    for style in (1, 4, 7, 8, 10, 0x7FFF):
        dc.brush(RED, style, 1)
        x, y = next(cells)
        dc.rectangle(x, y, x + 18, y + 18)
    # Transfers that keep the destination, over red. The first does draw.
    rgb, bitmap16 = stripes(), BitmapData("bitmap16", struct.pack("<hhhhBB", 0, 16, 16, 2, 1, 1) + bytes(32))
    broken = BitmapData("dib", struct.pack("<I", 0xFFFF) + bytes(36))
    dc.brush(RED)
    transfers = (
        lambda x, y: dc.dib_bit_blt(x + 1, y + 1, 16, 16, 0, 0, SRCCOPY, rgb),
        lambda x, y: dc.dib_bit_blt(x + 1, y + 1, 16, 16, 0, 0, NOP_LOW, rgb),
        lambda x, y: dc.dib_stretch_blt(x + 1, y + 1, 16, 16, 0, 0, 8, 8, NOP, rgb),
        lambda x, y: dc.stretch_dib(x + 1, y + 1, 16, 16, 0, 0, 16, 16, NOP, 0, rgb),
        lambda x, y: dc.stretch_dib(x + 1, y + 1, 16, 16, 0, 0, 16, 16, NOP_LOW, 0, broken),
        lambda x, y: dc.bit_blt(x + 1, y + 1, 16, 16, 0, 0, NOP, bitmap16),
        lambda x, y: dc.stretch_blt(x + 1, y + 1, 16, 16, 0, 0, 8, 8, NOP_LOW, bitmap16),
        # Too short for a transfer, but of no operation, and so passed over.
        lambda x, y: dc.records.append(UnknownRecord(DIBBITBLT, struct.pack("<IHH", NOP, 0, 0))),
        lambda x, y: dc.records.append(UnknownRecord(DIBSTRETCHBLT, struct.pack("<I", NOP_LOW))),
    )
    for transfer in transfers:
        x, y = next(cells)
        dc.pat_blt(x, y, 18, 18, PATCOPY)
        transfer(x, y)
    # Playback goes on after them.
    dc.brush(BLUE)
    x, y = next(cells)
    dc.pat_blt(x, y, 18, 18, PATCOPY)


def conversion_edges(dc):
    """What GDI records of bitmaps whose size is not a multiple of four, or that it refuses, and brushes it cannot make.

    One unit is one pixel, and the lime square fills the picture.
    """
    cells = grid()
    dc.brush(LIME)
    dc.pat_blt(0, 0, 128, 128, PATCOPY)
    dc.pen(5, 1)
    # Bitmaps two bytes longer than a multiple of four.
    padded = stripes(extra=b"\0\0")
    for transfer in (
        lambda x, y: dc.stretch_dib(x + 1, y + 1, 16, 16, 0, 0, 16, 16, SRCCOPY, 0, padded),
        lambda x, y: dc.dib_bit_blt(x + 1, y + 1, 16, 16, 0, 0, SRCCOPY, padded),
        lambda x, y: dc.dib_stretch_blt(x + 1, y + 1, 16, 16, 0, 0, 16, 16, SRCCOPY, padded),
        lambda x, y: dc.stretch_dib(x + 1, y + 1, 16, 16, 0, 0, 16, 16, SRCCOPY, 0, run_stripes()),
    ):
        transfer(*next(cells))
    x, y = next(cells)
    dc.select_object(dc.create_dib_pattern_brush(5, 0, stripes(8, extra=b"\0\0")))
    dc.rectangle(x, y, x + 19, y + 19)

    # Every region first: a brush that GDI cannot make leaves its slot free for the next object.
    regions = []
    for _ in range(11):
        x, y = next(cells)
        regions.append(dc.create_region(Region((x, y, x + 18, y + 18), (Scan(y, y + 18, (x, x + 18)),))))
    regions = iter(regions)
    blue, red = dc.create_brush(0, BLUE, 0), dc.create_brush(0, RED, 0)
    dc.fill_region(next(regions), red)
    # Brushes that GDI cannot make paint no region, and selecting one keeps the brush before it: a pattern of 8 bits,
    # and runs; then bitmaps that GDI refuses: of 7 bits, and a pattern of two planes.
    dc.select_object(blue)
    for bitmap in (pattern16(8), run_stripes(8), stripes(8, depth=7), pattern16(1, planes=2)):
        failed = (
            dc.create_pattern_brush(bitmap)
            if bitmap.format == "pattern16"
            else dc.create_dib_pattern_brush(5, 0, bitmap)
        )
        dc.fill_region(next(regions), failed)
        if bitmap.format == "dib":
            dc.frame_region(next(regions), failed, 3, 3)
        dc.select_object(failed)
        dc.paint_region(next(regions))
        dc.delete_object(failed)
    # Transfers of a bitmap that GDI refuses draw nothing.
    dc.select_object(red)
    for transfer in (
        lambda x, y: dc.stretch_dib(x + 1, y + 1, 16, 16, 0, 0, 16, 16, SRCCOPY, 0, stripes(depth=7)),
        lambda x, y: dc.dib_bit_blt(x + 1, y + 1, 16, 16, 0, 0, SRCCOPY, stripes(depth=7)),
        lambda x, y: dc.dib_stretch_blt(x + 1, y + 1, 16, 16, 0, 0, 16, 16, PATPAINT, stripes(depth=7)),
    ):
        transfer(*next(cells))
    # Playback goes on.
    x, y = next(cells)
    dc.pat_blt(x, y, 18, 18, PATCOPY)


def damaged_dibs(dc):
    """Records whose DIB playback does not use: with a core header, or cut short. Then monochrome brushes.

    One unit is one pixel, and the lime square fills the picture.
    """
    cells = grid()
    dc.brush(LIME)
    dc.pat_blt(0, 0, 128, 128, PATCOPY)
    dc.brush(BLUE, 2, 4)
    whole = stripes().data
    core = BitmapData("dib", struct.pack("<IHHHH", 12, 16, 16, 1, 24) + whole[40:])
    for source in (core, BitmapData("dib", whole[:-2])):
        for rop in (SRCCOPY, PATCOPY, DSTINVERT):
            x, y = next(cells)
            dc.dib_bit_blt(x, y, 18, 18, 0, 0, rop, source)
            x, y = next(cells)
            dc.dib_stretch_blt(x, y, 18, 18, 0, 0, 16, 16, rop, source)
            x, y = next(cells)
            dc.stretch_dib(x, y, 18, 18, 0, 0, 16, 16, rop, 0, source)
        x, y = next(cells)
        dc.set_dib_to_device(x, y, 16, 16, 0, 0, 0, 16, 0, source)
    # The whole DIB, but too few bits for the lines that the record counts.
    x, y = next(cells)
    dc.set_dib_to_device(x, y, 16, 16, 0, 0, 0, 17, 0, stripes())
    # What needs no bitmap has none.
    for rop in (PATCOPY, DSTINVERT):
        x, y = next(cells)
        dc.dib_stretch_blt(x, y, 18, 18, 0, 0, 16, 16, rop)
    # Of a colour table one entry becomes white in a monochrome brush. A failure keeps the brush before it.
    dc.set_text_color(RED)
    top_down = BitmapData("dib", whole[:8] + struct.pack("<i", -16) + whole[12:])
    light = BitmapData("dib", whole[:40] + whole[40:].replace(b"\0\xff\xff", b"\xff\xff\xff"))
    for source in (bitmap(mono_dib(8, 8)), light, top_down, core):
        dc.select_object(dc.create_dib_pattern_brush(3, 0, source))
        x, y = next(cells)
        dc.pat_blt(x, y, 18, 18, PATCOPY)


def conversion_points(dc):
    """Lines and polygons of too few points, between figures that show the pen and the brush."""
    dc.brush(LIME)
    dc.pat_blt(0, 0, 128, 128, PATCOPY)
    dc.pen(0, 5, BLUE)
    dc.brush(RED)
    corners = ((0, 0), (22, 4), (12, 22))
    counts = ((), (0,), (1,), (2,), (3,), (3, 1), (1, 3), (3, 0), (0, 3), (3, 2))
    cells = iter([(6 + 31 * column, 6 + 31 * row) for row in range(4) for column in range(4)])
    for count in (1, 2):
        for draw in (dc.polyline, dc.polygon):
            x, y = next(cells)
            draw([(x + a, y + b) for a, b in corners[:count]])
    for figures in counts:
        x, y = next(cells)
        dc.poly_polygon([[(x + a + 3 * i, y + b) for a, b in corners[:count]] for i, count in enumerate(figures)])
    x, y = next(cells)
    dc.rectangle(x, y, x + 20, y + 20)


def conversion_shapes(dc):
    """Boxes recorded on scaled and mirrored pages, whose far edges GDI moves in by a pixel, not by a unit."""
    dc.brush(LIME)
    dc.pat_blt(0, 0, 128, 128, PATCOPY)
    dc.set_background_mode(1)
    dc.set_map_mode(8)
    for index, (across, down) in enumerate(((3, 3), (-3, 3), (3, -3), (-3, -3), (1, 2), (-2, 1))):
        x, y = 43 * (index % 3), 64 * (index // 3)
        dc.set_window_origin(0, 0)
        dc.set_window_extent(40 * across, 60 * down)
        dc.set_viewport_origin(x + (40 if across < 0 else 0), y + (60 if down < 0 else 0))
        dc.set_viewport_extent(40, 60)
        a, d = abs(across), abs(down)
        dc.brush(RED, 1)
        for style, width in ((2, 1), (0, 3 * a)):
            dc.pen(style, width, BLUE)
            top = 0 if width == 1 else 30 * d
            dc.ellipse(2 * a, top + 2 * d, 18 * a, top + 27 * d)
            dc.round_rect(20 * a, top + 2 * d, 38 * a, top + 14 * d, 7 * a, 7 * d)
            dc.round_rect(20 * a, top + 16 * d, 38 * a, top + 27 * d, 0, 7 * d)


def metric_pages(dc):
    """Pens on pages in metric units: one narrower than a pixel and a half is drawn as one pixel wide."""
    dc.brush(LIME)
    dc.pat_blt(0, 0, 128, 128, PATCOPY)
    for index, (mode, unit) in enumerate(((2, 1), (3, 10), (5, 4), (6, 6), (7, 1))):
        dc.set_map_mode(mode)
        dc.set_viewport_origin(4 + 42 * (index % 3), 4 + 62 * (index // 3))
        for row, width in enumerate((2, 3, 4, 5)):
            dc.pen(0, width * unit, BLUE)
            dc.brush(RED)
            top = -38 * unit * row
            dc.rectangle(0, top, 40 * unit, top - 32 * unit)
            dc.ellipse(50 * unit, top, 95 * unit, top - 32 * unit)


def fixed_modes(dc, origin):
    """A box of 128 pixels at 96 DPI, and pages in millimetres, inches and twips: do they follow the box?"""
    for index, (mode, inch) in enumerate(((2, 254), (3, 2540), (4, 100), (5, 1000), (6, 1440))):
        dc.set_map_mode(mode)
        if origin is not None:
            dc.set_window_origin(*(edge * inch // 96 for edge in origin))
        dc.brush((RED, BLUE, LIME, COLORREF_ORANGE, 0)[index])
        for up in (-1, 1):
            left, top = 6 + 22 * index, 8 + 16 * index + (30 if up > 0 else 0)
            pixels = left, up * top, left + 18, up * (top + 14), left + 6, up * (top + 18), 9, up * 5
            units = [edge * inch // 96 for edge in pixels]
            dc.rectangle(*units[:4])
            dc.pat_blt(*units[4:], PATCOPY)


def far(dc):
    """A window at the end of its range, so that the picture is far from the display."""
    dc.set_map_mode(8)
    dc.set_window_origin(32767, 32767)
    dc.set_window_extent(150, 128)
    scene(dc)


def cases():
    for name, draw, bounds in (
        ("mapping", mapping, (612, 50, 100, 562)),
        ("viewport", viewport, CANVAS),
        ("state", state, CANVAS),
        ("transfers", transfers, CANVAS),
        ("scales", scales, CANVAS),
        ("brushes", brushes, CANVAS),
        ("record-edges", record_edges, CANVAS),
        ("text", words, CANVAS),
        ("stock-fonts", stock_words, CANVAS),
        ("window", window, None),
        # The same drawing without a window.
        ("bounds", scene, None),
        ("unscaled", unscaled, None),
        ("conversion-edges", conversion_edges, None),
        ("damaged-dibs", damaged_dibs, None),
        ("conversion-points", conversion_points, None),
        ("conversion-shapes", conversion_shapes, None),
        ("metric-pages", metric_pages, None),
        ("far", far, None),
    ):
        dc = Drawing(bounds)
        draw(dc)
        yield f"emfplus-wmf-{name}", dc
    box = 0, 0, 3387, 3387
    for name, bounds, inch, origin in (
        ("fixed-modes", box, 2540, None),
        ("fixed-modes-half", box, 1270, None),
        ("fixed-modes-moved", (-60, 30, 3327, 3417), 2540, None),
        ("fixed-modes-window", box, 1270, (-20, 30)),
    ):
        dc = Drawing((*bounds, inch))
        fixed_modes(dc, origin)
        yield f"emfplus-wmf-{name}", dc
    # An embedded EMF replaces the records, unless the file has placeable bounds.
    wrapped = embedded.wmf([*embedded.chunks(embedded.emf()), embedded.red_square])
    yield "emfplus-wmf-embedded", wrapped
    placed = wrapped.to_bytes(placeable=PlaceableHeader(0, 0, 64, 64))
    yield "emfplus-wmf-embedded-placeable", SimpleNamespace(calls=wrapped.calls, to_bytes=lambda: placed)
