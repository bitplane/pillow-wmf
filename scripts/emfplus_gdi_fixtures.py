"""Fixtures of GDI records that GDI+ plays: after GetDC, and in files without EMF+.

GDI+ draws them on a bitmap of its own and copies what GDI has changed. Each
fixture has one part of that, and fails if the records were played as
PlayEnhMetaFile plays them. Only ``scales`` has bitmaps that change their size,
which GDI+ filters by itself.
"""

import struct
from math import cos, radians, sin

from emfplus_fixtures import COLORREF_BLUE, DEVICE, FRAME_UNITS_PER_PIXEL, RED, picture
from kerning_font import STOCK

from pillow_wmf.emf import Metafile, UnknownRecord, bitmaps, fixed, text, variable
from pillow_wmf.emf.objects import LogFont
from pillow_wmf.emfplus import Writer
from pillow_wmf.emfplus import fixed as state
from pillow_wmf.emfplus.constants import MetafileType, UnitType
from pillow_wmf.emfplus.drawing import DrawImage, FillRects
from pillow_wmf.emfplus.images import MetafileImage

YELLOW, GREEN = 0xFFFFE000, 0xFF00A000  # ARGB.
COLORREF_GREEN, COLORREF_ORANGE, COLORREF_WHITE = 0x00A000, 0x0080FF, 0xFFFFFF
UNTOUCHED = 0x0C0B0D  # The COLORREF that GDI+ takes for a pixel without drawing.
NULL_BRUSH, NULL_PEN, BLACK_PEN = 0x80000005, 0x80000008, 0x80000007
SRCCOPY, SRCPAINT, SRCINVERT, DSTINVERT, NOP, PATPSDPXAX = 0xCC0020, 0xEE0086, 0x660046, 0x550009, 0xAA0029, 0xB8074A
PS_DASH, PS_DOT, PS_DASHDOT, PS_DASHDOTDOT, PS_INSIDEFRAME, PS_ALTERNATE = 1, 2, 3, 4, 6, 8
PS_GEOMETRIC, PS_ENDCAP_FLAT = 0x10000, 0x200
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
BOUNDS = (0, 0, 127, 127)
NONANTIALIASED_QUALITY = 3
FACE = "Pillow WMF Test".encode("utf-16-le").ljust(64, b"\0")  # test/fonts/layout.ttf


def fill(color, *rects):
    return FillRects(color, rects, compressed=True, color_brush=True)


def brush(slot, color, style=0, hatch=0):
    return fixed.CreateBrushIndirect(slot, style, color, hatch), fixed.SelectObject(slot)


def pen(slot, style, width, color=0):
    return fixed.CreatePen(slot, style, width, 0, color), fixed.SelectObject(slot)


def line(left, top, right, bottom):
    return fixed.MoveToEx(left, top), fixed.LineTo(right, bottom)


def header(width, height, depth, colors=0):
    return struct.pack("<IiiHHIIiiII", 40, width, height, 1, depth, 0, 0, 0, 0, colors, 0)


def rgb_dib(width, height):
    """A bitmap with another colour in every row and column, as (info, bits), bottom row first."""
    rows = []
    for y in reversed(range(height)):
        row = b"".join(bytes((255 - x * 11 & 255, y * 17 & 255, x * 23 & 255)) for x in range(width))
        rows.append(row.ljust((width * 3 + 3) // 4 * 4, b"\0"))
    return header(width, height, 24), b"".join(rows)


def mono_dib(width, height):
    """Diagonal stripes of red and cyan."""
    stride = (width + 31) // 32 * 4
    rows = []
    for y in range(height):
        value = sum(1 << stride * 8 - 1 - x for x in range(width) if (x + y) % 6 < 3)
        rows.append(value.to_bytes(stride, "big"))
    return header(width, height, 1, 2) + bytes((0, 0, 255, 0, 255, 255, 0, 0)), b"".join(rows)


def blit(x, y, width, height, rop, source=None, src=(0, 0), transform=IDENTITY, stretch=None):
    """BitBlt, or StretchBlt with the source size ``stretch``."""
    info, bits = source or (b"", b"")
    start = 108 if stretch else 100
    offsets = (start, len(info), start + len(info), len(bits)) if source else (0, 0, 0, 0)
    fields = (*BOUNDS, x, y, width, height, rop, *src, *transform, COLORREF_WHITE, 0, *offsets)
    if stretch:
        return bitmaps.StretchBlt(*fields, *stretch, info + bits)
    return bitmaps.BitBlt(*fields, info + bits)


def dib_bits(x, y, width, height, source, src, rop=SRCCOPY, usage=0):
    """StretchDIBits of the rectangle ``src``."""
    info, bits = source
    offsets = (80, len(info), 80 + len(info), len(bits))
    return bitmaps.StretchDIBits(*BOUNDS, x, y, *src, *offsets, usage, rop, width, height, info + bits)


def regions(writer):
    """Which records play, and what lasts from one GetDC to the next. The EMF+ clip and transform do not count."""
    writer.add(fill(YELLOW, (8, 8, 112, 60)))
    # The fallback of a dual file, which must leave no trace for the records after GetDC.
    writer.gdi(*brush(2, 0x0000FF), fixed.SetWindowOrgEx(40, 40), fixed.Rectangle(0, 0, 127, 127))
    writer.get_dc(*brush(1, COLORREF_BLUE), fixed.SelectObject(2), fixed.Ellipse(16, 16, 56, 56))
    writer.add(fill(RED, (40, 40, 32, 32)))
    writer.gdi(fixed.Ellipse(0, 64, 127, 127))
    writer.add(state.TranslateWorldTransform(30.0, 0.0), state.SetClipRect((0.0, 0.0, 8.0, 8.0), combine=0))
    # The brush of the first region is still selected, and the window is the first region's.
    writer.get_dc(fixed.SetWindowOrgEx(-8, 0), fixed.Ellipse(48, 48, 72, 112))
    writer.get_dc(fixed.Rectangle(80, 80, 112, 112))
    writer.add(state.ResetWorldTransform(), state.ResetClip(), fill(GREEN, (100, 100, 20, 20)))


def destination(writer):
    """Operations on the destination find GDI+'s own bitmap instead of the picture."""
    writer.add(fill(YELLOW, (4, 4, 120, 120)))
    writer.get_dc(
        *brush(1, COLORREF_BLUE),
        blit(8, 8, 32, 32, DSTINVERT),
        blit(24, 24, 32, 32, DSTINVERT),
        fixed.SetROP2(7),  # R2_XORPEN
        fixed.Ellipse(56, 8, 120, 56),
        fixed.SetROP2(6),  # R2_NOT
        fixed.Ellipse(56, 32, 88, 72),
        fixed.SetROP2(9),  # R2_MASKPEN
        fixed.Rectangle(8, 64, 48, 88),
        fixed.SetROP2(13),
        fixed.Rectangle(16, 72, 112, 120),
        # A pixel of this colour counts as untouched again.
        *brush(2, UNTOUCHED),
        fixed.SelectObject(NULL_PEN),
        fixed.Ellipse(32, 80, 96, 112),
    )


def pens(writer):
    """Wide dashed pens, and pens of less than a pixel, at two scales."""
    writer.get_dc(*pen_lines(1.0), *pen_lines(0.375))


def pen_lines(scale):
    """A column of lines whose place does not depend on the scale of their pens."""

    def u(value):
        return round(value / scale)

    left, right = (8, 76) if scale == 1 else (84, 120)
    records = [fixed.SetWorldTransform(scale, 0.0, 0.0, scale, 0.0, 0.0)]
    y = 8
    for style, width in (
        (PS_DASH, 1),
        (PS_DOT, 3),
        (PS_DASH, 4),
        (PS_DASHDOT, 3),
        (PS_DASHDOTDOT, 5),
        (PS_ALTERNATE, 1),
        (PS_ALTERNATE, 5),
        (PS_INSIDEFRAME, 4),
        (9, 4),
    ):
        records += *pen(1, style, width, COLORREF_BLUE), *line(u(left), u(y), u(right), u(y))
        records.append(fixed.DeleteObject(1))
        y += 8
    # Geometric pens: cosmetic if they are thin enough, except with a hatch, which a cosmetic pen cannot have.
    for style, width, brush_style, hatch in (
        (PS_GEOMETRIC | PS_ENDCAP_FLAT | PS_DASH, 1, 0, 0),
        (PS_GEOMETRIC | PS_ENDCAP_FLAT | PS_DASH, 2, 0, 0),
        (PS_GEOMETRIC | PS_ENDCAP_FLAT, 7, 2, 4),
        (PS_GEOMETRIC | PS_ENDCAP_FLAT, 1, 2, 4),
    ):
        records += (
            bitmaps.ExtCreatePen(1, 0, 0, 0, 0, style, width, brush_style, 0x0000FF, hatch),
            fixed.SelectObject(1),
            *line(u(left), u(y), u(right), u(y)),
            fixed.DeleteObject(1),
        )
        y += 10
    return records


def rectangles(writer):
    """Rectangles are polygons of their corners."""
    c, s = cos(radians(20)), sin(radians(20))
    writer.get_dc(
        *brush(1, COLORREF_ORANGE),
        fixed.Rectangle(8, 8, 40, 32),
        fixed.SelectObject(NULL_PEN),
        fixed.Rectangle(48, 8, 80, 32),
        fixed.Rectangle(112, 32, 88, 8),
        *pen(2, PS_INSIDEFRAME, 5, COLORREF_BLUE),
        fixed.Rectangle(8, 40, 40, 64),
        fixed.SelectObject(BLACK_PEN),
        fixed.SelectObject(NULL_BRUSH),
        fixed.Rectangle(48, 40, 48, 64),
        fixed.Rectangle(56, 40, 80, 40),
        fixed.SelectObject(1),
        fixed.Rectangle(60, 46, 61, 47),
        fixed.SetWorldTransform(c, s, -s, c, 40.0, 60.0),
        fixed.Rectangle(0, 8, 48, 40),
        fixed.SelectObject(NULL_PEN),
        fixed.Rectangle(52, -16, 84, 16),
    )


def colors(writer):
    """Palette indexes are looked up in the selected palette, which the DC never gets."""
    info, bits = mono_dib(16, 16)
    indexed = info[:40] + struct.pack("<HH", 2, 1), bits
    entries = ((10, 20, 30, 0), (200, 40, 40, 0), (40, 160, 60, 0), (60, 60, 220, 0))
    records = [
        variable.CreatePalette(9, entries),
        *brush(1, 0x01000007),  # The default palette's light grey.
        fixed.Rectangle(8, 8, 32, 32),
        fixed.SelectPalette(9),
        fixed.RealizePalette(),
    ]
    for slot, color in enumerate((0x01000001, 0x01000002, 0x010000FF, 0x02000000 | COLORREF_ORANGE, 0x01FF0003), 2):
        records += *brush(slot, color), fixed.Rectangle(8 + (slot - 1) * 24 % 96, 8 + (slot - 1) // 4 * 24, 100, 60)
    pattern = bitmaps.CreateDIBPatternBrushPt(
        7, 1, 32, len(indexed[0]), 32 + len(indexed[0]), len(bits), b"".join(indexed)
    )
    records += (
        variable.SetPaletteEntries(9, 1, ((250, 120, 0, 0),)),
        *pen(8, 0, 3, 0x01000001),
        fixed.Ellipse(8, 72, 40, 120),
        pattern,
        fixed.SelectObject(7),
        variable.SetPaletteEntries(9, 1, ((0, 0, 0, 0),)),
        fixed.Rectangle(48, 72, 80, 120),
        dib_bits(88, 72, 16, 16, indexed, (0, 0, 16, 16), usage=1),
        *(fixed.SetPixelV(88 + x, 96, 0x01000003) for x in range(24)),
    )
    writer.get_dc(*records)


def blits(writer):
    """Transfers are StretchDIBits of the part of the bitmap that the source rectangle covers."""
    rgb, mono = rgb_dib(24, 20), mono_dib(24, 20)
    writer.add(fill(GREEN, (0, 64, 128, 64)))
    writer.get_dc(
        blit(4, 4, 24, 20, SRCCOPY, rgb),
        # BitBlt counts the rows of part of a bitmap from its first in memory, StretchBlt from its top.
        blit(32, 4, 16, 8, SRCCOPY, rgb, (4, 3)),
        blit(32, 14, 16, 8, SRCCOPY, rgb, (4, 3), stretch=(16, 8)),
        dib_bits(56, 4, 16, 8, rgb, (4, 3, 16, 8)),
        blit(56, 14, 16, 8, SRCCOPY, rgb, (2, 1), transform=(1.0, 0.0, 0.0, 1.0, 2.5, 1.5)),
        # A rectangle beyond the bitmap is cut, and its rest fills the whole destination.
        dib_bits(80, 4, 20, 20, rgb, (12, 4, 20, 20)),
        dib_bits(104, 4, 20, 20, rgb, (-6, 0, 20, 20)),
        dib_bits(28, 30, -24, 20, rgb, (0, 0, 24, 20)),
        dib_bits(32, 50, 24, -20, rgb, (0, 0, 24, 20)),
        # One row or column is left to GDI to stretch.
        dib_bits(64, 30, 24, 20, rgb, (3, 0, 1, 20)),
        dib_bits(92, 30, 24, 20, rgb, (0, 7, 24, 1)),
        blit(4, 72, 24, 20, SRCPAINT, rgb),
        blit(32, 72, 24, 20, SRCINVERT, rgb),
        blit(60, 72, 24, 20, NOP, rgb),
        *brush(1, COLORREF_ORANGE),
        fixed.SetTextColor(COLORREF_BLUE),
        fixed.SetBkColor(COLORREF_WHITE),
        blit(60, 72, 24, 20, PATPSDPXAX, mono),
        blit(88, 72, 24, 20, SRCCOPY, mono),
        blit(4, 96, 24, 20, SRCINVERT, mono, (4, 4)),
        blit(32, 96, 24, 20, 0xF00021),  # PATCOPY
    )


def masked_dib(width, height):
    """The colours of ``rgb_dib`` in 5, 6 and 5 bits."""
    rows = []
    for y in reversed(range(height)):
        values = [
            (x * 23 & 255) >> 3 << 11 | (y * 17 & 255) >> 2 << 5 | (255 - x * 11 & 255) >> 3 for x in range(width)
        ]
        rows.append(struct.pack(f"<{width}H", *values).ljust((width * 2 + 3) // 4 * 4, b"\0"))
    info = header(width, height, 16)
    return info[:16] + struct.pack("<I", 3) + info[20:] + struct.pack("<III", 0xF800, 0x07E0, 0x001F), b"".join(rows)


def run_dib(width, height):
    """Run-length encoded stripes of four colours."""
    table = bytes((40, 40, 200, 0, 60, 160, 40, 0, 220, 60, 60, 0, 250, 250, 210, 0))
    bits = (
        b"".join(bytes((width // 2, y % 4, width - width // 2, (y + 1) % 4, 0, 0)) for y in range(height)) + b"\0\1\0\0"
    )
    info = header(width, height, 8, 4)
    return info[:16] + struct.pack("<II", 1, len(bits)) + info[24:] + table, bits


def scales(writer):
    """Bitmaps that change their size, which GDI+ interpolates: larger, smaller, mirrored, in part and by a transform."""
    rgb, mono = rgb_dib(24, 20), mono_dib(24, 20)
    c, s = cos(radians(30)), sin(radians(30))
    # The mode of the file does not count, but that of the target.
    writer.add(fill(GREEN, (0, 72, 128, 56)), state.SetInterpolationMode(mode=5))
    writer.get_dc(
        dib_bits(2, 2, 40, 30, rgb, (0, 0, 24, 20)),
        dib_bits(44, 2, 13, 11, rgb, (0, 0, 24, 20)),
        dib_bits(44, 16, 30, 14, rgb, (3, 2, 9, 6)),
        dib_bits(106, 2, -28, 24, rgb, (0, 0, 24, 20)),
        dib_bits(108, 2, 18, 30, rgb, (20, 18, -12, -15)),
        # A rectangle beyond the bitmap is cut before it is scaled.
        dib_bits(2, 34, 30, 34, rgb, (-4, 6, 20, 20)),
        blit(34, 34, 30, 34, SRCCOPY, rgb, (4, 3), stretch=(15, 12)),
        fixed.SetWorldTransform(1.5, 0.0, 0.0, 1.25, 66.0, 34.0),
        blit(0, 0, 16, 12, SRCCOPY, rgb, (4, 3)),
        fixed.SetWorldTransform(*IDENTITY),
        dib_bits(94, 34, 32, 15, mono, (0, 0, 24, 20)),
        dib_bits(94, 51, 15, 18, masked_dib(12, 10), (0, 0, 12, 10)),
        dib_bits(111, 51, 15, 18, run_dib(10, 12), (0, 0, 10, 12)),
        # Large enough to be averaged before it is filtered.
        dib_bits(2, 76, 58, 18, mono_dib(440, 36), (0, 0, 440, 36)),
        blit(2, 98, 36, 26, SRCPAINT, rgb, stretch=(24, 20)),
        blit(40, 98, 20, 26, SRCINVERT, rgb, stretch=(24, 20)),
        fixed.SetWorldTransform(c, s, -s, c, 84.0, 74.0),
        dib_bits(0, 0, 40, 32, rgb, (0, 0, 24, 20)),
        fixed.SetWorldTransform(*IDENTITY),
    )


def edges(writer):
    """Scaled bitmaps of which one row or column is left after the cut to the bitmap, negative source extents
    beyond its start, points that GDI cannot map back, and pictures one pixel wide or high, whose GDI records play
    on a transform that GDI cannot set."""
    rgb = rgb_dib(24, 20)
    writer.add(fill(GREEN, (0, 64, 128, 64)))
    writer.get_dc(
        dib_bits(2, 2, 16, 30, rgb, (23, 0, 8, 20)),
        dib_bits(20, 2, 30, 16, rgb, (0, 19, 24, 6)),
        dib_bits(20, 20, 30, 12, rgb, (-7, 0, 8, 20)),
        blit(52, 2, 16, 30, SRCCOPY, rgb, (23, 0), stretch=(8, 20)),
        dib_bits(70, 2, 26, 30, rgb, (4, 2, -10, 15)),
        dib_bits(98, 2, 26, 30, rgb, (2, 3, 12, -10)),
        # A pen and transfers under a scale whose points GDI cannot map back, and transfers beyond its coordinates.
        fixed.SetWorldTransform(3e38, 0.0, 0.0, 1.0, 10.0, 36.0),
        *pen(3, 0, 1, 0x0000FF),
        *line(0, 0, 50, 20),
        dib_bits(0, 0, 4, 3, rgb, (0, 0, 24, 20)),
        fixed.SetWorldTransform(1.0, 0.0, 0.0, 1.0, float("nan"), 36.0),
        *pen(5, 0, 1, 0x00A000),
        *line(0, 0, 50, 20),
        dib_bits(0, 0, 4, 3, rgb, (0, 0, 24, 20)),
        fixed.SetWorldTransform(8.0, 0.0, 0.0, 8.0, 0.0, 0.0),
        dib_bits(2**28, 5, 4, 3, rgb, (0, 0, 24, 20)),
        dib_bits(-(2**28), 5, 4, 3, rgb, (0, 0, 24, 20)),
        fixed.SetWorldTransform(*IDENTITY),
        *line(4, 40, 26, 58),
        fixed.SetWorldTransform(*IDENTITY),
        *brush(4, COLORREF_ORANGE),
        fixed.Rectangle(30, 36, 60, 60),
    )
    nested = writer.define(0, MetafileImage(MetafileType.EMF, nested_picture().to_bytes()))
    whole = (0.0, 0.0, 40.0, 30.0)
    for rect in ((4.0, 68.0, 1.0, 30.0), (10.0, 68.0, 30.0, 1.0), (44.0, 68.0, 0.4, 30.0), (60.0, 68.0, 40.0, 30.0)):
        writer.add(DrawImage(0xFFFFFFFF, UnitType.PIXEL, whole, rect, image=nested))


def nested_picture():
    """A GDI picture of 40 by 30 pixels."""
    records = (
        *brush(1, COLORREF_BLUE),
        fixed.Rectangle(2, 2, 30, 24),
        blit(20, 10, 18, 16, SRCCOPY, rgb_dib(24, 20), (4, 3)),
    )
    bounds = (0, 0, 39, 29)
    frame = tuple(edge * FRAME_UNITS_PER_PIXEL for edge in bounds)
    return Metafile.build(records, bounds=bounds, frame=frame, device=DEVICE)


PALETTEINDEX = 0x01000000
DEFAULT_PALETTE = 0x8000000F


def striped(depth, *, usage=0, compression=0, width=8, height=8):
    """Diagonal stripes of indexes 1 and 3 (0 with one bit), or of the largest value and zero, as (info, bits).

    Palette indexes (``usage`` 1) have a table of WORDs, here each index for itself.
    """
    stride = (width * depth + 31) // 32 * 4
    rows = bytearray(stride * height)
    for y in range(height):
        for x in range(width):
            on = (x + 2 * y) % 6 < 3
            if depth <= 8:
                value = 1 if on else 3 if depth > 1 else 0
                rows[y * stride + x * depth // 8] |= value << (8 - depth - x * depth % 8)
            elif on:
                rows[y * stride + x * depth // 8 : y * stride + (x + 1) * depth // 8] = bytes((255,)) * (depth // 8)
    if compression == 1:
        # Run-length encoded rows of the same stripes.
        encoded = bytearray()
        for y in range(height):
            encoded += b"".join(bytes((1, rows[y * stride + x])) for x in range(width)) + b"\0\0"
        rows = (encoded + b"\0\1").ljust(len(encoded) + 5 & ~3, b"\0")
    table = b""
    if depth <= 8:
        count = 1 << depth
        table = struct.pack(f"<{count}H", *range(count)) if usage == 1 else bytes(4 * count)
    elif compression == 3:
        table = (
            struct.pack("<III", 0xF800, 0x07E0, 0x001F) if depth == 16 else struct.pack("<III", 0xFF0000, 0xFF00, 0xFF)
        )
    info = struct.pack("<IiiHHIIiiII", 40, width, height, 1, depth, compression, len(rows), 0, 0, 0, 0)
    return info + table, bytes(rows)


def pattern_brush(slot, source, usage):
    info, bits = source
    return bitmaps.CreateDIBPatternBrushPt(
        slot, usage, 32, len(info), 32 + len(info), len(bits), info + bits
    ), fixed.SelectObject(slot)


def short(record, length):
    """A record cut to ``length`` bytes of its own, envelope included."""
    data = record.to_bytes()
    return UnknownRecord(record.kind, data[8:length])


def palettes(writer):
    """Palettes as GDI+ notes them, colours by palette index, bitmaps of palette indexes, unknown styles, short records."""
    writer.add(fill(GREEN, (0, 0, 128, 128)))
    cells = iter([(4 + 20 * column, 4 + 20 * row) for row in range(6) for column in range(6)])
    slot = iter(range(20, 200))

    def cell(*records, shape=fixed.Rectangle):
        x, y = next(cells)
        return (*records, shape(x, y, x + 18, y + 18))

    def solid(color, style=0, hatch=0):
        return brush(next(slot), color, style, hatch)

    def bits(source, usage, size=8):
        x, y = next(cells)
        return (
            dib_bits(x + 1, y + 1, size * 2, size * 2, source, (0, 0, 8, 8), usage=usage)
            if size != 8
            else (dib_bits(x + 5, y + 5, 8, 8, source, (0, 0, 8, 8), usage=usage))
        )

    entries = ((200, 40, 40, 0), (40, 160, 60, 0), (60, 60, 220, 0), (230, 200, 0, 0))
    records = [*pen(1, 0, 1, 0)]
    # Created, selected, changed, resized, the default one, deleted while selected, and a new one.
    records += cell(*solid(PALETTEINDEX | 1))
    records += cell(variable.CreatePalette(9, entries), fixed.SelectPalette(9), *solid(PALETTEINDEX | 1))
    records += cell(variable.SetPaletteEntries(9, 1, ((0, 200, 200, 0),)), *solid(PALETTEINDEX | 1))
    records += cell(fixed.ResizePalette(9, 2), *solid(PALETTEINDEX | 3))
    records += cell(fixed.ResizePalette(9, 6), *solid(PALETTEINDEX | 1))
    records += cell(*solid(PALETTEINDEX | 4))
    records += cell(fixed.SelectPalette(DEFAULT_PALETTE), *solid(PALETTEINDEX | 1))
    records += cell(fixed.SelectPalette(9), fixed.DeleteObject(9), *solid(PALETTEINDEX | 1))
    records += cell(fixed.SelectPalette(9), *solid(PALETTEINDEX | 2))
    records += cell(variable.CreatePalette(10, entries[::-1]), fixed.SelectPalette(10), *solid(PALETTEINDEX | 1))
    records += cell(variable.CreatePalette(9, entries), *solid(PALETTEINDEX | 1, 2, 4))
    records += cell(*pen(2, 0, 4, PALETTEINDEX | 2), *solid(COLORREF_WHITE), shape=fixed.Ellipse)
    # Bitmaps of palette indexes: of 1 to 8 bits, run-length encoded, and of more bits, which have no table.
    records += [*pen(3, 0, 1, 0), fixed.SelectPalette(9)]
    for depth, compression in ((1, 0), (4, 0), (8, 0), (8, 1), (24, 0), (16, 3)):
        records.append(bits(striped(depth, usage=1, compression=compression), 1))
    # The same scaled by GDI+, and as pattern brushes.
    for depth, compression in ((8, 0), (24, 0), (32, 0)):
        records.append(bits(striped(depth, usage=1, compression=compression), 1, 9))
    for depth, compression in ((8, 0), (24, 0), (16, 3)):
        records += cell(*pattern_brush(next(slot), striped(depth, usage=1, compression=compression), 1))
    # Brush and pen styles that GDI does not know.
    records += cell(*solid(COLORREF_ORANGE, 3, 1))
    records += cell(*solid(COLORREF_ORANGE, 9, 1))
    records += cell(*pen(4, 9, 3, COLORREF_BLUE), *solid(COLORREF_WHITE))
    records += cell(*pen(5, 7, 3, COLORREF_BLUE))
    records += cell(*pen(6, PS_ALTERNATE, 3, PALETTEINDEX | 3))
    records += cell(*pen(7, 0, 1, 0), *solid(COLORREF_ORANGE))
    # Records too short for GDI+, which passes them over where GDI would stop.
    records += cell(short(fixed.CreateBrushIndirect(next(slot), 0, COLORREF_BLUE, 0), 20))
    records += cell(short(fixed.SelectObject(4), 8), short(fixed.SetROP2(6), 8))
    x, y = next(cells)
    records += [short(fixed.Rectangle(x, y, x + 18, y + 18), 20), short(fixed.CreatePen(8, 0, 9, 0, 0xFF), 24)]
    records += [short(blit(x, y, 18, 18, DSTINVERT), 96)]
    records += cell(fixed.SelectObject(8))
    writer.get_dc(*records)


def red_stripes(depth, compression=0, width=8, height=8):
    """Diagonal stripes of red and black in a bitmap of 16 or 32 bits with palette indexes, as (info, bits).

    Bit fields are the usual ones: five, six and five bits, or eight each.
    """
    red = {(16, 0): 0x7C00, (16, 3): 0xF800, (32, 0): 0xFF0000, (32, 3): 0xFF0000}[depth, compression]
    stride = (width * depth + 31) // 32 * 4
    rows = bytearray(stride * height)
    for y in range(height):
        for x in range(width):
            if (x + 2 * y) % 6 < 3:
                rows[y * stride + x * depth // 8 : y * stride + (x + 1) * depth // 8] = red.to_bytes(
                    depth // 8, "little"
                )
    masks = {16: (0xF800, 0x07E0, 0x001F), 32: (0xFF0000, 0xFF00, 0xFF)}[depth] if compression == 3 else ()
    info = struct.pack("<IiiHHIIiiII", 40, width, height, 1, depth, compression, len(rows), 0, 0, 0, 0)
    return info + struct.pack(f"<{len(masks)}I", *masks), bytes(rows)


def palette_edges(writer):
    """Palettes resized and the default one selected in a GetDC part, and palette indexes of more than 8 bits."""
    writer.add(fill(0xFFFFFFFF, (0, 0, 128, 128)))
    cells = iter([(4 + 20 * column, 4 + 20 * row) for row in range(6) for column in range(6)])
    slot = iter(range(20, 200))

    def cell(*records, shape=fixed.Rectangle):
        x, y = next(cells)
        return (*records, shape(x, y, x + 18, y + 18))

    def solid(index):
        return brush(next(slot), PALETTEINDEX | index)

    def bits(source, size=8):
        x, y = next(cells)
        offset = 1 if size == 16 else 5
        return dib_bits(x + offset, y + offset, size, size, source, (0, 0, 8, 8), usage=1)

    red, lime, blue, yellow = (255, 0, 0, 0), (0, 255, 0, 0), (0, 0, 255, 0), (255, 255, 0, 0)
    cyan, magenta, white = (0, 255, 255, 0), (255, 0, 255, 0), (255, 255, 255, 0)
    records = [*pen(1, 0, 1, 0)]
    records += cell(variable.CreatePalette(9, (red, lime, blue, yellow)), fixed.SelectPalette(9), *solid(2))
    # Made longer, then an entry set in the new part.
    records += cell(fixed.ResizePalette(9, 6), variable.SetPaletteEntries(9, 5, (magenta,)), *solid(5))
    # Made shorter and longer again: the entries that come back are black.
    records += cell(fixed.ResizePalette(9, 2), fixed.ResizePalette(9, 4), *solid(3))
    records += cell(*solid(1))
    # A palette that is not there.
    records += cell(fixed.ResizePalette(30, 1), *solid(1))
    # Another palette, not selected, made shorter.
    records += cell(variable.CreatePalette(10, (cyan, white)), fixed.ResizePalette(10, 1), *solid(1))
    records += cell(fixed.SelectPalette(10), *solid(1))
    # The selected palette made longer.
    records += cell(fixed.ResizePalette(10, 3), variable.SetPaletteEntries(10, 2, (magenta,)), *solid(2))
    records += cell(fixed.ResizePalette(10, 0), *solid(0))
    # The default palette, after another, and beyond its 20 entries.
    records += cell(fixed.SelectPalette(DEFAULT_PALETTE), *solid(13))
    records += cell(*solid(20))
    records += cell(variable.SetPaletteEntries(9, 0, (cyan,)), *solid(17))
    records += cell(fixed.SelectPalette(9), *solid(0))
    records += cell(fixed.SelectPalette(DEFAULT_PALETTE), *pen(2, 0, 4, PALETTEINDEX | 16), *solid(19))
    # Palette indexes of 16 and 32 bits, with and without bit fields, have no table, unscaled and scaled.
    records += [*pen(3, 0, 1, 0), fixed.SelectPalette(9)]
    for depth, compression in ((16, 0), (32, 0), (32, 3)):
        records.append(bits(red_stripes(depth, compression)))
    for depth, compression in ((16, 0), (32, 3), (16, 3)):
        records.append(bits(red_stripes(depth, compression), 16))
    # And as pattern brushes.
    for depth, compression in ((16, 0), (32, 0), (32, 3)):
        records += cell(*pattern_brush(next(slot), red_stripes(depth, compression), 1))
    writer.get_dc(*records)


def run_coded(width, height, *, gaps=False, absolute=False, four=False):
    """Run-length encoded bands of four colours, with escapes for absolute runs, a move, and an early end."""
    table = bytes((40, 40, 200, 0, 60, 160, 40, 0, 220, 60, 60, 0, 250, 250, 210, 0))
    data = bytearray()
    for y in range(height):
        if gaps and y == height // 2:
            data += bytes((0, 2, width // 3, 1))  # A move right and up, which leaves pixels out.
            data += bytes((width - width // 3, 0x33 if four else 3, 0, 0))
            continue
        if absolute and y % 3 == 0:
            values = [(x // 2 + y) % 4 for x in range(width)]
            if four:
                packed = bytes(values[x] << 4 | (values[x + 1] if x + 1 < width else 0) for x in range(0, width, 2))
            else:
                packed = bytes(values)
            data += bytes((0, width)) + packed + bytes(len(packed) % 2) + b"\0\0"
            continue
        first = (y // 2) % 4
        value = first << 4 | (first + 1) % 4 if four else first
        data += bytes((width // 2, value, width - width // 2, (value + 1) % 4 if not four else value ^ 0x11, 0, 0))
    data += b"\0\1"
    data = bytes(data.ljust(len(data) + 3 & ~3, b"\0"))
    info = header(width, height, 4 if four else 8, 4)
    return info[:16] + struct.pack("<II", 2 if four else 1, len(data)) + info[24:] + table, data


def gradient_dib(width, height, *, colors=None):
    """A bitmap of 24 bits whose every pixel differs, or of ``colors`` in bands, as (info, bits)."""
    rows = []
    for y in reversed(range(height)):
        if colors is None:
            row = b"".join(bytes((x * 7 & 255, y * 5 & 255, (x + y) * 3 & 255)) for x in range(width))
        else:
            row = b"".join(bytes(colors[(x // 6 + y // 6) % len(colors)]) for x in range(width))
        rows.append(row.ljust((width * 3 + 3) // 4 * 4, b"\0"))
    return header(width, height, 24), b"".join(rows)


def large_dibs(writer):
    """Run-length bitmaps, and bitmaps that GDI+ scales to more pixels than its census counts, partly shown."""
    writer.add(fill(GREEN, (0, 0, 128, 128)))
    records = [
        # Run-length encoded, unscaled and scaled; with absolute runs; with a move that leaves pixels out; of 4 bits.
        dib_bits(2, 2, 20, 16, run_coded(20, 16), (0, 0, 20, 16)),
        dib_bits(24, 2, 30, 24, run_coded(20, 16), (0, 0, 20, 16)),
        dib_bits(56, 2, 30, 24, run_coded(20, 16, absolute=True), (0, 0, 20, 16)),
        dib_bits(88, 2, 20, 16, run_coded(20, 16, gaps=True), (0, 0, 20, 16)),
        dib_bits(88, 20, 30, 24, run_coded(20, 16, gaps=True), (0, 0, 20, 16)),
        dib_bits(2, 28, 30, 24, run_coded(20, 16, four=True), (0, 0, 20, 16)),
        dib_bits(34, 28, 30, 24, run_coded(20, 16, four=True, absolute=True), (0, 0, 20, 16)),
        dib_bits(66, 28, 20, 16, run_coded(20, 16, four=True), (4, 2, 12, 10)),
    ]
    # Larger than 128 x 128 pixels in their final size, of which only a part shows.
    many, few = gradient_dib(40, 30), gradient_dib(40, 30, colors=((0, 0, 255), (255, 255, 0), (40, 40, 40)))
    # Few colours where it shows, many where it does not.
    mixed = gradient_dib(40, 30, colors=((200, 0, 0), (0, 0, 200)))
    mixed = mixed[0], mixed[1][: len(mixed[1]) // 2] + many[1][len(mixed[1]) // 2 :]
    for (x, y), source in zip(((0, 56), (64, 56), (0, 92), (64, 92)), (many, few, mixed, many), strict=True):
        records += [fixed.SaveDC(), fixed.IntersectClipRect(x, y, x + 62, y + 34)]
        if source is mixed:
            records.append(dib_bits(x - 150, y - 120, 220, 160, source, (0, 0, 40, 30)))
        elif x == 64 and y == 92:
            # More pixels than GDI+ scales, which GDI stretches instead.
            records.append(dib_bits(x - 1000, y - 1500, 3200, 3000, source, (0, 0, 40, 30)))
        else:
            records.append(dib_bits(x - 40, y - 60, 180, 160, source, (0, 0, 40, 30)))
        records.append(fixed.RestoreDC(-1))
    writer.get_dc(*records)


def saved(writer):
    """Any absolute level restores the last one, and a level beyond the first restores the first."""
    writer.get_dc(
        *brush(1, COLORREF_BLUE),
        fixed.RestoreDC(-1),
        fixed.Rectangle(8, 8, 32, 32),
        fixed.SaveDC(),
        *brush(2, COLORREF_GREEN),
        fixed.SaveDC(),
        *brush(3, COLORREF_ORANGE),
        fixed.Rectangle(40, 8, 64, 32),
        fixed.RestoreDC(1),
        fixed.Rectangle(72, 8, 96, 32),
        fixed.SaveDC(),
        fixed.SelectObject(3),
        fixed.RestoreDC(-9),
        fixed.Rectangle(8, 40, 32, 64),
        fixed.RestoreDC(0),
        fixed.SelectObject(2),
        fixed.Rectangle(40, 40, 64, 64),
    )


def words(writer):
    """Text with and without an opaque background, over the picture and beside it.

    It is not smoothed: how much of an edge pixel a smoothed glyph covers is not exact.
    """
    writer.add(fill(YELLOW, (0, 0, 128, 64)))
    records = []
    for slot, (height, y) in enumerate(((-24, 4), (-17, 36), (-24, 68)), 1):
        font = LogFont(height=height, weight=400, quality=NONANTIALIASED_QUALITY, face_name=FACE)
        extension = bytes(256) + struct.pack("<II", 0x08007664, 0)
        records += (
            variable.ExtCreateFontIndirectW(slot, font, extension),
            fixed.SelectObject(slot),
            fixed.SetBkMode(1),
            fixed.SetTextColor(0),
            word(4, y, "ABA"),
            fixed.SetBkMode(2),
            fixed.SetTextColor(COLORREF_BLUE),
            word(68, y, "BAB"),
        )
    writer.get_dc(*records)


def word(x, y, string, options=0, rectangle=None):
    blob = string.encode("utf-16-le")
    rectangle = rectangle or (0, 0, -1, -1)
    return text.ExtTextOutW(
        (0, 0, -1, -1), 2, 1.0, 1.0, x, y, len(string), 76, options, rectangle, 0, blob.ljust(8, b"\0")
    )


# The rows of the sheets of stock fonts: the font that GDI+ selects before any, then stock fonts 10 to 16 but
# DEFAULT_PALETTE, with the test font that has its name.
STOCK_ROWS = (
    (None, "system.ttf"),
    (10, "terminal.ttf"),
    (11, "courier.ttf"),
    (12, "ms-sans-serif.ttf"),
    (13, "system.ttf"),
    (14, "system.ttf"),
    (16, "fixedsys.ttf"),
)
# Colours whose channels are 0 or 255.
FULL_COLORS = (0xFF0000, 0x00FF00, 0xFF00FF, 0xFFFF00, 0x0000FF, 0x00FFFF, 0x000000)
STOCK_OBJECT, ETO_CLIPPED = 0x80000000, 4


def stock_rows():
    """(Stock object or None, its test font, colour, runs) of each row. A run is (x, y, text, options, rectangle).

    The stock fonts have PROOF_QUALITY, which smooths their text, and smoothed edges are not exact. So the cell
    of AB is opaque in the colour of its text, and A and B are each clipped to the inside of their boxes.
    """
    y = 2
    for (index, name), color in zip(STOCK_ROWS, FULL_COLORS, strict=True):
        font = STOCK[name]
        runs = [(4, y, "AB", 0, None)]
        for x, character in ((40, "A"), (60, "B")):
            runs.append((x, y, character, ETO_CLIPPED, (x + 1, y, x + font.bars[character][0] - 1, y + font.height)))
        yield index, font, color, runs
        y += font.height + 2


def stock_fonts(writer):
    """Text in the stock fonts after GetDC, as GDI+ selects them again: TrueType ones of the same description."""
    parts = [], []
    for row, (index, _, color, runs) in enumerate(stock_rows()):
        records = parts[row > 3]
        if index is not None:
            records.append(fixed.SelectObject(STOCK_OBJECT | index))
        records += (fixed.SetBkMode(2), fixed.SetBkColor(color), fixed.SetTextColor(color))
        for x, y, string, options, rectangle in runs:
            if options:
                records += (fixed.SetBkMode(1), fixed.SetTextColor(0))
            records.append(word(x, y, string, options, rectangle))
    for records in parts:
        writer.get_dc(*records)


def scaled(writer):
    """On a picture of 51 pixels, which the reference draws at about two and a half times."""
    writer.add(fill(YELLOW, (4, 4, 20, 20)))
    writer.get_dc(
        *brush(1, COLORREF_BLUE),
        *pen(2, PS_DASH, 1, 0x0000FF),
        fixed.Rectangle(4, 4, 24, 24),
        *pen(3, PS_DASHDOT, 2, COLORREF_GREEN),
        fixed.Ellipse(16, 16, 46, 40),
        *line(2, 47, 48, 47),
        fixed.SetPixelV(30, 6, 0),
    )


def offset_picture(writer):
    """A frame from (20, 12) to (84, 76), which clips the drawing that reaches beyond it."""
    frame = tuple(edge * FRAME_UNITS_PER_PIXEL for edge in (20, 12, 84, 76))
    return writer.metafile(bounds=(20, 12, 84, 76), frame=frame, device=DEVICE)


def offset(writer):
    writer.add(fill(YELLOW, (20, 12, 16, 16), (60, 60, 40, 40)))
    writer.get_dc(
        *brush(1, COLORREF_BLUE), fixed.Rectangle(28, 20, 60, 44), fixed.Ellipse(8, 40, 52, 90), *line(20, 76, 84, 12)
    )


def plain():
    """A file without EMF+, whose GDI records all play."""
    records = (
        *brush(1, COLORREF_BLUE, 2, 4),
        fixed.Rectangle(8, 8, 56, 56),
        *pen(2, PS_DASH, 3, 0x0000FF),
        fixed.Ellipse(40, 40, 120, 104),
        blit(64, 8, 48, 24, DSTINVERT),
        fixed.SetROP2(7),
        fixed.Rectangle(16, 72, 72, 120),
        blit(8, 104, 24, 20, SRCCOPY, rgb_dib(24, 20), (4, 3)),
    )
    frame = (0, 0, 127 * FRAME_UNITS_PER_PIXEL, 127 * FRAME_UNITS_PER_PIXEL)
    return Metafile.build(records, bounds=BOUNDS, frame=frame, device=DEVICE)


def cases():
    for name, draw, finish in (
        ("regions", regions, picture),
        ("destination", destination, picture),
        ("pens", pens, picture),
        ("rectangles", rectangles, picture),
        ("colors", colors, picture),
        ("palettes", palettes, picture),
        ("palette-edges", palette_edges, picture),
        ("large-dibs", large_dibs, picture),
        ("blits", blits, picture),
        ("scales", scales, picture),
        ("saved", saved, picture),
        ("text", words, picture),
        ("scaled", scaled, lambda writer: picture(writer, 51)),
        ("offset", offset, offset_picture),
        ("edges", edges, picture),
        ("stock-fonts", stock_fonts, picture),
    ):
        writer = Writer(dual=draw is regions)
        draw(writer)
        yield f"emfplus-get-dc-{name}", finish(writer)
    yield "emfplus-plain-emf", plain()
