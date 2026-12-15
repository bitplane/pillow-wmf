"""Fixtures of metafiles as images that are turned, sheared or mirrored.

GDI plays their records under a world transform, or on a bitmap that GDI+ then
draws as an image: see ``metafile_images``. Each sheet has one kind of
metafile, whole or in part, in nine places.
"""

import struct
from math import cos, radians, sin

import emfplus_gdi_fixtures as gdi
import emfplus_wmf_fixtures as wmf
from emf_feature_fixtures import region_data
from emfplus_clipping_fixtures import polygon, star
from emfplus_fixtures import DEVICE, FRAME_UNITS_PER_PIXEL
from emfplus_image_fixtures import NESTED, Sheet, embedded, framed

from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.emf.objects import LogFont
from pillow_wmf.emfplus import Writer
from pillow_wmf.emfplus import fixed as state
from pillow_wmf.emfplus.constants import (
    CombineMode,
    CompositingMode,
    CompositingQuality,
    InterpolationMode,
    PixelOffsetMode,
    UnitType,
)
from pillow_wmf.emfplus.drawing import FillEllipse, FillRects
from pillow_wmf.objects import PaletteEntries, PaletteUpdate
from pillow_wmf.wmf.objects import BitmapData, Font

WHOLE = (0, 0, *NESTED)
CELL = 42.0
R2_XORPEN, R2_COPYPEN, RGN_COPY = 7, 13, 5


def turned(degrees, across=1.0, down=1.0):
    """A turn of the mirrored or scaled picture."""
    c, s = cos(radians(degrees)), sin(radians(degrees))
    return c * across, s * across, -s * down, c * down


TURNS = (
    turned(9),
    turned(90),
    turned(180),
    turned(270),
    (0.9, 0.0, 0.45, 0.9),
    turned(-37, 0.9, 0.8),
    turned(0, -1),
    turned(0, 1, -1),
    (0.0, 1.0, 1.0, 0.0),
)
# More of them, for parts. The world pixel of a turn by 45 degrees has no width.
MORE_TURNS = (
    turned(45),
    turned(90, -1, 0.8),
    turned(180, 1.1, 0.7),
    turned(200, 0.9, 0.9),
    (1.0, 0.3, -0.35, 0.8),
    turned(20, -0.9, 0.9),
    turned(0, -1.3),
    turned(0, 0.7, -1.2),
    turned(1.5),
)


def corners(matrix, size=(34.0, 28.0)):
    """Three corners of a picture in the middle of a cell."""
    m11, m12, m21, m22 = matrix
    across, down = size
    return tuple(
        (CELL / 2 + 0.25 + x * across * m11 + y * down * m21, CELL / 2 + x * across * m12 + y * down * m22)
        for x, y in ((-0.5, -0.5), (0.5, -0.5), (-0.5, 0.5))
    )


def cell(index):
    return state.SetWorldTransform((1.0, 0.0, 0.0, 1.0, index % 3 * CELL + 1, index // 3 * CELL + 1))


def font(slot, height):
    logfont = LogFont(height=height, weight=400, quality=gdi.NONANTIALIASED_QUALITY, face_name=gdi.FACE)
    extension = bytes(256) + struct.pack("<II", 0x08007664, 0)
    return variable.ExtCreateFontIndirectW(slot, logfont, extension), fixed.SelectObject(slot)


def scene():
    """Shapes, dashes, a raster operation, text without smoothing, and a bitmap that GDI+ scales."""
    return (
        *gdi.brush(1, gdi.COLORREF_ORANGE),
        *gdi.pen(2, gdi.PS_DASH, 1, gdi.COLORREF_BLUE),
        fixed.Rectangle(2, 2, 24, 18),
        *gdi.pen(3, gdi.PS_DOT, 3, gdi.COLORREF_GREEN),
        fixed.Ellipse(22, 14, 45, 37),
        gdi.dib_bits(3, 20, 14, 17, gdi.rgb_dib(6, 5), (0, 0, 6, 5)),
        fixed.SetROP2(R2_XORPEN),
        *gdi.pen(4, 0, 1, 0x00FFFF),
        fixed.Rectangle(12, 10, 34, 26),
        fixed.SetROP2(R2_COPYPEN),
        *font(5, -12),
        fixed.SetBkMode(1),
        gdi.word(27, 1, "AB"),
    )


def details():
    """What has rules of its own under a transform: regions, hatches, bitmaps, opaque text, and a clip."""
    painted, kept = ((3, 20, 14, 30), (8, 26, 22, 37)), ((25, 30, 34, 38), (34, 27, 45, 34))
    return (
        *gdi.brush(1, gdi.COLORREF_BLUE, 2, 5),
        fixed.SetBkColor(0x80FFFF),
        fixed.Rectangle(2, 2, 22, 18),
        variable.PaintRgn(bounds=(0, 0, -1, -1), region=region_data(painted)),
        gdi.blit(24, 2, 10, 8, gdi.SRCCOPY, gdi.rgb_dib(10, 8)),
        gdi.blit(35, 2, 10, 8, gdi.SRCINVERT, gdi.mono_dib(10, 8)),
        gdi.dib_bits(34, 12, -10, 8, gdi.rgb_dib(6, 5), (1, 0, 4, 5)),
        gdi.blit(36, 11, 9, 9, gdi.DSTINVERT),
        *font(3, -10),
        gdi.word(24, 22, "AB"),
        fixed.SaveDC(),
        variable.ExtSelectClipRgn(RGN_COPY, region_data(kept)),
        fixed.ExcludeClipRect(30, 31, 37, 33),
        *gdi.brush(2, gdi.COLORREF_ORANGE),
        fixed.Ellipse(20, 24, 48, 46),
        fixed.RestoreDC(-1),
    )


def emf(records):
    box = (0, 0, NESTED[0] - 1, NESTED[1] - 1)
    frame = tuple(edge * FRAME_UNITS_PER_PIXEL for edge in box)
    return Metafile.build(records, bounds=box, frame=frame, device=DEVICE)


def shapes(writer):
    writer.add(
        FillRects(0xFFFFE000, ((1.0, 1.0, 22.0, 18.0),), color_brush=True),
        FillEllipse(0x80FF0000, (14.0, 10.0, 40.0, 26.0), color_brush=True),
    )


def plus(*, dual=False):
    """EMF+ records alone, with GDI ones that do not play in a dual file."""
    writer = Writer(dual=dual)
    shapes(writer)
    if dual:
        writer.gdi(*scene())
    return framed(writer)


def mixed(*, modes=()):
    """GDI records after GetDC, twice, with EMF+ ones before, between and after them."""
    writer = Writer()
    shapes(writer)
    writer.add(*modes)
    writer.get_dc(*scene())
    writer.add(FillRects(0x9000A0FF, ((20.0, 4.0, 10.0, 32.0),), color_brush=True))
    writer.get_dc(*gdi.brush(6, gdi.COLORREF_GREEN), fixed.Rectangle(4, 12, 40, 16))
    writer.add(FillRects(0x90FF00FF, ((6.0, 6.0, 36.0, 3.0),), color_brush=True))
    return framed(writer)


WMF_BOUNDS = 10, 10, 106, 90


def placeable():
    dc = wmf.Drawing(WMF_BOUNDS)
    dc.set_window_origin(10, 10)
    dc.set_window_extent(96, 80)
    dc.brush(gdi.COLORREF_ORANGE)
    dc.pen(gdi.PS_DASH, 1, gdi.COLORREF_BLUE)
    dc.rectangle(14, 14, 58, 46)
    dc.pen(0, 5, gdi.COLORREF_GREEN)
    dc.ellipse(54, 38, 100, 84)
    dc.stretch_dib(16, 50, 28, 34, 0, 0, 6, 5, gdi.SRCCOPY, 0, wmf.bitmap(gdi.rgb_dib(6, 5)))
    dc.set_rop2(R2_XORPEN)
    dc.rectangle(34, 30, 78, 62)
    dc.set_rop2(R2_COPYPEN)
    dc.select_object(
        dc.create_font(Font(height=-24, weight=400, quality=gdi.NONANTIALIASED_QUALITY, face_name=b"Pillow WMF Test"))
    )
    dc.set_background_mode(1)
    dc.text_out(64, 12, b"AB")
    return dc.to_bytes()


def bitmap16(depth, width=8, height=8):
    """A pattern Bitmap16 of diagonal stripes, in two colours of the device's table or two values."""
    stride = (width * depth + 15) // 16 * 2
    rows = bytearray(stride * height)
    for y in range(height):
        for x in range(width):
            value = (1 << depth) - 1 if (x + y) % 4 < 2 else 0
            if depth < 8:
                rows[y * stride + x * depth // 8] |= value << (8 - depth - x * depth % 8)
            else:
                rows[y * stride + x * depth // 8 : y * stride + (x + 1) * depth // 8] = value.to_bytes(
                    depth // 8, "little"
                )
    header = struct.pack("<hhhhBB", 0, width, height, stride, 1, depth)
    return BitmapData("pattern16", header + bytes(26) + bytes(rows))  # The layout that Windows plays.


def dib(depth, *, compression=0, masks=b"", table=b"", width=8, height=8):
    """A packed DIB of diagonal stripes of the largest value and zero."""
    stride = (width * depth + 31) // 32 * 4
    rows = bytearray(stride * height)
    for y in range(height):
        for x in range(width):
            if (x + 2 * y) % 6 < 3:
                if depth < 8:
                    rows[y * stride + x * depth // 8] |= (1 << depth) - 1 << (8 - depth - x * depth % 8)
                else:
                    rows[y * stride + x * depth // 8 : y * stride + (x + 1) * depth // 8] = bytes((255,)) * (depth // 8)
    header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, depth, compression, len(rows), 0, 0, 0, 0)
    return BitmapData("dib", header + masks + table + bytes(rows))


PALETTE_INDEX, COLORREF_YELLOW = 0x01000000, 0x00FFFF


def brushes_wmf():
    """WMF brushes and pens as GDI+ makes them, in 26 cells, and the palettes that it looks colours up in."""
    dc = wmf.Drawing(WMF_BOUNDS)
    dc.set_window_origin(10, 10)
    dc.set_window_extent(96, 80)
    cells = iter([(10 + 16 * column, 10 + 16 * row) for row in range(5) for column in range(6)])

    def draw(brush=None, pen=None):
        if brush is not None:
            dc.select_object(brush)
        if pen is not None:
            dc.select_object(pen)
        x, y = next(cells)
        dc.rectangle(x + 1, y + 1, x + 15, y + 15)

    dc.pen(0, 1, 0)
    first = dc.create_palette(PaletteEntries(((200, 40, 40, 0), (40, 160, 60, 0), (60, 60, 220, 0), (230, 200, 0, 0))))
    # Brush styles: solid by palette index before and after selecting a palette, hatched, and those that GDI+ makes black.
    draw(dc.create_brush(0, PALETTE_INDEX | 1, 0))
    dc.select_palette(first)
    draw(dc.create_brush(0, PALETTE_INDEX | 1, 0))
    draw(dc.create_brush(2, PALETTE_INDEX | 2, 3))
    for style in (3, 5, 6, 9):
        draw(dc.create_brush(style, wmf.RED, 1))
    # Pattern brushes of a monochrome bitmap and of coloured ones.
    dc.set_text_color(wmf.BLUE)
    dc.set_background_color(COLORREF_YELLOW)
    for depth in (1, 4, 8, 24):
        draw(dc.create_pattern_brush(bitmap16(depth)))
    # DIB pattern brushes: palette indexes of 1, 4 and 8 bits, which ask for the palette, and RGB.
    for depth in (1, 4, 8):
        indexes = struct.pack(f"<{1 << depth}H", *(3 - value % 4 for value in range(1 << depth)))
        draw(dc.create_dib_pattern_brush(5, 1, dib(depth, table=indexes)))
    draw(dc.create_dib_pattern_brush(5, 0, dib(24)))
    # Palette indexes with more than 8 bits, or with bit fields, have no table to look up.
    draw(dc.create_dib_pattern_brush(5, 1, dib(16, compression=3, masks=struct.pack("<III", 0xF800, 0x07E0, 0x001F))))
    draw(dc.create_dib_pattern_brush(5, 1, dib(24)))
    draw(dc.create_dib_pattern_brush(3, 0, dib(1, table=bytes((0, 0, 255, 0, 255, 255, 0, 0)))))
    # Pens of unknown styles keep their colour, and others are looked up.
    solid = dc.create_brush(0, COLORREF_YELLOW, 0)
    draw(solid, dc.create_pen(9, 3, PALETTE_INDEX | 2))
    draw(pen=dc.create_pen(6, 3, PALETTE_INDEX | 2))
    draw(pen=dc.create_pen(0, 1, 0))
    # A palette changed after it was noted, made shorter, deleted while selected, and another one.
    dc.set_palette_entries(PaletteUpdate(1, ((0, 200, 200, 0),)))
    draw(dc.create_brush(0, PALETTE_INDEX | 1, 0))
    dc.resize_palette(2)
    draw(dc.create_brush(0, PALETTE_INDEX | 3, 0))
    second = dc.create_palette(PaletteEntries(((250, 120, 0, 0), (120, 0, 160, 0))))
    dc.select_palette(second)
    draw(dc.create_brush(0, PALETTE_INDEX | 1, 0))
    dc.delete_object(second)
    draw(dc.create_brush(0, PALETTE_INDEX | 1, 0))
    dc.select_palette(first)
    draw(dc.create_brush(0, PALETTE_INDEX | 0, 0))
    return dc.to_bytes()


def sheet(metafile, source=WHOLE, turns=TURNS):
    result = Sheet()
    image = result.define(embedded(metafile))
    for index, matrix in enumerate(turns):
        result.writer.add(cell(index))
        result.image(image, source, corners(matrix))
    return result.finished()


PART = 10.5, 8, 24, 20


def clips():
    """Each way to play, under a clip that a transform has turned too, and in a container."""
    result = Sheet()
    add = result.writer.add
    ragged = result.define(polygon(star(21.0, 21.0, 20.0, 7, 3), winding=False))
    images = [result.define(embedded(metafile)) for metafile in (emf(scene()), mixed(), placeable())]
    for index, image in enumerate(images):
        source = (10, 10, 96, 80) if index == 2 else WHOLE
        add(cell(index), state.SetClipPath(path=ragged, combine=CombineMode.REPLACE))
        result.image(image, source, corners(turned(14)))
        add(cell(index + 3), state.SetClipRect((4.5, 3.0, 29.5, 33.0), combine=CombineMode.REPLACE))
        result.image(image, source, corners(turned(0, -1)))
        # The turn is that of the world and of a container here, in other units than pixels.
        add(
            state.ResetClip(),
            cell(index + 6),
            state.TranslateWorldTransform(21.0, 21.0),
            state.RotateWorldTransform(-12.0),
            state.BeginContainer((-17, -14, 34, 28), (0, 0, 12, 10), 1, unit=UnitType.MILLIMETER),
            state.SetPageTransform(unit=UnitType.MILLIMETER, scale=1.0),
            state.SetClipRect((1.0, 0.5, 10.5, 9.0), combine=CombineMode.REPLACE),
        )
        result.image(image, source, (12, 0, -12, 10) if index else (0, 0, 12, 10))
        add(state.EndContainer(1))
    return result.finished()


def modes():
    """The modes that the bitmap is drawn with: those of the file around it, or of an EMF+ file itself."""
    result = Sheet()
    add = result.writer.add
    inner = (
        state.SetInterpolationMode(mode=InterpolationMode.HIGH_QUALITY_BICUBIC),
        state.SetPixelOffsetMode(mode=PixelOffsetMode.HALF),
        state.SetClipRect((4.0, 3.0, 41.0, 30.0), combine=CombineMode.REPLACE),
    )
    copied = (
        state.SetCompositingMode(mode=CompositingMode.SOURCE_COPY),
        state.SetClipRect((4.0, 3.0, 41.0, 30.0), combine=CombineMode.REPLACE),
    )
    plain, wmf_file = result.define(embedded(emf(scene()))), result.define(embedded(placeable()))
    own, copy = (result.define(embedded(mixed(modes=modes))) for modes in (inner, copied))
    none, half = PixelOffsetMode.DEFAULT, PixelOffsetMode.HALF
    over, copying = CompositingMode.SOURCE_OVER, CompositingMode.SOURCE_COPY
    for index, (image, mode, offset, compositing, quality, matrix) in enumerate(
        (
            (plain, InterpolationMode.NEAREST_NEIGHBOR, none, over, 0, turned(180)),
            (plain, InterpolationMode.HIGH_QUALITY_BICUBIC, half, over, 0, turned(0, -0.8, 0.9)),
            (plain, InterpolationMode.BILINEAR, none, copying, 0, turned(0, 1, -1)),
            (wmf_file, InterpolationMode.NEAREST_NEIGHBOR, half, over, 0, turned(25)),
            (wmf_file, InterpolationMode.HIGH_QUALITY_BILINEAR, none, over, CompositingQuality.GAMMA_CORRECTED, turned(25)),
            (wmf_file, InterpolationMode.BICUBIC, none, copying, 0, turned(90)),
            (own, InterpolationMode.NEAREST_NEIGHBOR, none, over, 0, turned(0, -1)),
            (copy, InterpolationMode.BILINEAR, half, over, 0, turned(180, 0.9)),
            (plain, InterpolationMode.HIGH_QUALITY_BICUBIC, half, over, 0, turned(25)),
        )
    ):  # fmt: skip
        add(cell(index), state.SetCompositingMode(mode=compositing), state.SetCompositingQuality(quality=quality))
        result.mode(mode, offset)
        result.image(image, (10, 10, 96, 80) if image == wmf_file else WHOLE, corners(matrix))
    return result.finished()


def cases():
    for name, metafile in (
        ("emf", sheet(emf(scene()))),
        ("emf-parts", sheet(emf(scene()), PART, MORE_TURNS)),
        ("emf-details", sheet(emf(details()))),
        ("plus", sheet(plus())),
        ("dual", sheet(plus(dual=True), PART, MORE_TURNS)),
        ("get-dc", sheet(mixed())),
        ("get-dc-parts", sheet(mixed(), PART, MORE_TURNS)),
        ("wmf", sheet(placeable(), (10, 10, 96, 80))),
        ("wmf-parts", sheet(placeable(), (30, 26, 50, 44), MORE_TURNS)),
        ("wmf-brushes", sheet(brushes_wmf(), (10, 10, 96, 80))),
        ("clips", clips()),
        ("modes", modes()),
    ):
        yield f"emfplus-turned-{name}", metafile
