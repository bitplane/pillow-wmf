"""Fixtures of GDI records that GDI+ plays: after GetDC, and in files without EMF+.

GDI+ draws them on a bitmap of its own and copies what GDI has changed. Each
fixture has one part of that, and fails if the records were played as
PlayEnhMetaFile plays them. Only ``scales`` has bitmaps that change their size,
which GDI+ filters by itself.
"""

import struct
from math import cos, radians, sin

from emfplus_fixtures import COLORREF_BLUE, DEVICE, FRAME_UNITS_PER_PIXEL, RED, picture

from pillow_wmf.emf import Metafile, bitmaps, fixed, text, variable
from pillow_wmf.emf.objects import LogFont
from pillow_wmf.emfplus import Writer
from pillow_wmf.emfplus import fixed as state
from pillow_wmf.emfplus.drawing import FillRects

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


def word(x, y, string):
    blob = string.encode("utf-16-le")
    return text.ExtTextOutW(
        (0, 0, -1, -1), 2, 1.0, 1.0, x, y, len(string), 76, 0, (0, 0, -1, -1), 0, blob.ljust(8, b"\0")
    )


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
        ("blits", blits, picture),
        ("scales", scales, picture),
        ("saved", saved, picture),
        ("text", words, picture),
        ("scaled", scaled, lambda writer: picture(writer, 51)),
        ("offset", offset, offset_picture),
    ):
        writer = Writer(dual=draw is regions)
        draw(writer)
        yield f"emfplus-get-dc-{name}", finish(writer)
    yield "emfplus-plain-emf", plain()
