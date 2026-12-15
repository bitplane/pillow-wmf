"""Fixtures of WMFs that GDI+ draws, as (name, recorder).

A WMF with placeable bounds plays record by record into them. Without, GDI+
first makes an EMF of it. Each fixture has one part of that, and fails if the
records were played as PlayMetaFile plays them. Only ``scales`` has bitmaps that
change their size, which GDI+ filters by itself.
"""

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

from pillow_wmf import PlaceableHeader, Recorder
from pillow_wmf.objects import PaletteEntries
from pillow_wmf.text import STOCK_FONTS
from pillow_wmf.wmf.objects import BitmapData, Font

RED, BLUE = 0x0000FF, 0xFF0000
SRCCOPY, SRCPAINT, SRCINVERT, DSTINVERT, PATCOPY, NOP = 0xCC0020, 0xEE0086, 0x660046, 0x550009, 0xF00021, 0xAA0029
CANVAS = (0, 0, 128, 128)


class Drawing(Recorder):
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


def cases():
    for name, draw, bounds in (
        ("mapping", mapping, (612, 50, 100, 562)),
        ("viewport", viewport, CANVAS),
        ("state", state, CANVAS),
        ("transfers", transfers, CANVAS),
        ("scales", scales, CANVAS),
        ("brushes", brushes, CANVAS),
        ("text", words, CANVAS),
        ("stock-fonts", stock_words, CANVAS),
        ("window", window, None),
        # The same drawing without a window.
        ("bounds", scene, None),
        ("unscaled", unscaled, None),
    ):
        dc = Drawing(bounds)
        draw(dc)
        yield f"emfplus-wmf-{name}", dc
    # An embedded EMF replaces the records, unless the file has placeable bounds.
    wrapped = embedded.wmf([*embedded.chunks(embedded.emf()), embedded.red_square])
    yield "emfplus-wmf-embedded", wrapped
    placed = wrapped.to_bytes(placeable=PlaceableHeader(0, 0, 64, 64))
    yield "emfplus-wmf-embedded-placeable", SimpleNamespace(calls=wrapped.calls, to_bytes=lambda: placed)
