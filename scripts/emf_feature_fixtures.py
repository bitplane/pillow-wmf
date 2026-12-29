"""EMF fixtures for every remaining drawing, state and transfer feature.

Each drawing uses the 128-unit design grid of emf_drawing.py. Features
whose output depends on the playback transform are also recorded at a
non-integer frame scale.
"""

import itertools
import math
import runpy
import struct
from pathlib import Path
from random import Random

import far_box_fixtures
import far_clip_fixtures
import figure_edge_fixtures
import swapped_box_fixtures
import universal_font
from emf_drawing import EXTENTS, Drawing
from kerning_font import DELETED, VIRAMAS
from verbatim_recorder import EagerRecorder as Recorder

from pillow_wmf.bitmap import encode_dib
from pillow_wmf.emf import Metafile, UnknownRecord, bitmaps, fixed, system, text, variable
from pillow_wmf.emf.objects import LogFont
from pillow_wmf.mapping import ReferenceDevice

PS_SOLID, PS_DASH, PS_DOT, PS_USERSTYLE, PS_ALTERNATE, PS_NULL = 0, 1, 2, 7, 8, 5
PS_INSIDEFRAME = 6
PS_GEOMETRIC = 0x00010000
PS_ENDCAP_ROUND, PS_ENDCAP_SQUARE, PS_ENDCAP_FLAT = 0x0000, 0x0100, 0x0200
PS_JOIN_ROUND, PS_JOIN_BEVEL, PS_JOIN_MITER = 0x0000, 0x1000, 0x2000
BS_SOLID, BS_NULL, BS_HATCHED, BS_DIBPATTERN = 0, 1, 2, 5
HS_HORIZONTAL, HS_BDIAGONAL, HS_DIAGCROSS = 0, 3, 5
DIB_RGB_COLORS, DIB_PAL_COLORS, DIB_PAL_MONO = 0, 1, 2
TRANSPARENT, OPAQUE = 1, 2
ALTERNATE, WINDING = 1, 2
AD_CLOCKWISE = 2
PT_CLOSEFIGURE, PT_LINETO, PT_BEZIERTO, PT_MOVETO = 1, 2, 4, 6
RGN_AND, RGN_OR, RGN_XOR, RGN_DIFF, RGN_COPY = 1, 2, 3, 4, 5
SRCCOPY, PATCOPY, SRCINVERT, DSTINVERT = 0x00CC0020, 0x00F00021, 0x00660046, 0x00550009
STOCK = 0x80000000
DC_BRUSH, DC_PEN, DEFAULT_PALETTE = STOCK | 18, STOCK | 19, STOCK | 15
HALFTONE = 4


def rgb_dib(width, height, colour):
    """A bottom-up 24-bit DIB split into (BitmapInfo, bits)."""
    stride = (width * 3 + 3) & ~3
    header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0, stride * height, 0, 0, 0, 0)
    rows = []
    for y in range(height - 1, -1, -1):
        row = b"".join(bytes(reversed(colour(x, y))) for x in range(width))
        rows.append(row + bytes(stride - len(row)))
    return header, b"".join(rows)


def gradient(x, y):
    return (x * 8) % 256, (y * 10) % 256, ((x + y) * 5 + 40) % 256


def argb_dib(width, height):
    """A bottom-up 32-bit DIB with premultiplied alpha rising left to right."""
    header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 32, 0, width * height * 4, 0, 0, 0, 0)
    rows = []
    for y in range(height - 1, -1, -1):
        for x in range(width):
            alpha = round(255 * x / (width - 1))
            red, green, blue = 255, (y * 20) % 256, 0
            rows.append(bytes((blue * alpha // 255, green * alpha // 255, red * alpha // 255, alpha)))
    return header, b"".join(rows)


def mono_dib(width, height, bit, colours=((0, 0, 128), (255, 255, 0))):
    stride = ((width + 31) // 32) * 4
    header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 1, 0, stride * height, 0, 0, 2, 0)
    table = b"".join(bytes((b, g, r, 0)) for r, g, b in colours)
    rows = []
    for y in range(height - 1, -1, -1):
        value = 0
        for x in range(width):
            value |= bit(x, y) << (stride * 8 - 1 - x)
        rows.append(value.to_bytes(stride, "big"))
    return header + table, b"".join(rows)


def indexed_dib(width, height, depth, index, colours):
    """A bottom-up 4 or 8-bit DIB split into (BitmapInfo, bits)."""
    stride = (width * depth + 31) // 32 * 4
    header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, depth, 0, stride * height, 0, 0, len(colours), 0)
    table = b"".join(bytes((b, g, r, 0)) for r, g, b in colours)
    rows = []
    for y in range(height - 1, -1, -1):
        value = 0
        for x in range(width):
            value |= index(x, y) << (stride * 8 - depth * (x + 1))
        rows.append(value.to_bytes(stride, "big"))
    return header + table, b"".join(rows)


def region_data(rectangles):
    left = min(r[0] for r in rectangles)
    top = min(r[1] for r in rectangles)
    right = max(r[2] for r in rectangles)
    bottom = max(r[3] for r in rectangles)
    header = struct.pack("<4I4i", 32, 1, len(rectangles), 16 * len(rectangles), left, top, right, bottom)
    return header + b"".join(struct.pack("<4i", *r) for r in rectangles)


def offset_fields(cls, *blocks, extra=0):
    """Offsets and sizes for (info, bits) blocks placed after the fixed fields."""
    offset = 8 + struct.calcsize("<" + cls.wire_layout) + extra
    values, data = [], b""
    for block in blocks:
        values.append((offset + len(data), len(block)))
        data += block
    return values, data


def background_modes(d):
    d.pen(PS_DASH, 0, 0x0000C0)
    d.brush(BS_HATCHED, 0x008000, HS_DIAGCROSS)
    d.add(fixed.SetBkColor(0x80FFFF), fixed.SetBkMode(OPAQUE))
    d.add(fixed.Rectangle(*d.rect(8, 8, 60, 60)))
    d.add(fixed.SetBkMode(TRANSPARENT))
    d.add(fixed.Rectangle(*d.rect(68, 8, 120, 60)))
    d.add(fixed.SetBkColor(0xFF8080), fixed.SetBkMode(OPAQUE), fixed.SetROP2(7))
    d.add(fixed.Ellipse(*d.rect(30, 30, 98, 98)))
    d.add(fixed.SetROP2(13), fixed.SetTextColor(0x0000FF))
    info, bits = mono_dib(8, 8, lambda x, y: (x + y) % 3 == 0)
    d.select(lambda slot: bitmaps.CreateMonoBrush(slot, DIB_PAL_MONO, *_brush_offsets(info, bits)))
    d.add(fixed.Rectangle(*d.rect(8, 68, 60, 120)))
    d.add(fixed.SetBkMode(TRANSPARENT))
    d.add(fixed.Rectangle(*d.rect(68, 68, 120, 120)))


def _brush_offsets(info, bits):
    offset = 8 + struct.calcsize("<" + bitmaps.CreateMonoBrush.wire_layout)
    return offset, len(info), offset + len(info), len(bits), info + bits


def fill_modes(d):
    star = [
        (64 + 50 * math.cos(math.radians(90 + 144 * i)), 60 - 50 * math.sin(math.radians(90 + 144 * i)))
        for i in range(5)
    ]
    points = tuple((d.u(x - 30), d.u(y)) for x, y in star)
    d.brush(BS_SOLID, 0xC08000)
    d.add(fixed.SetPolyFillMode(ALTERNATE), variable.Polygon((0, 0, 0, 0), points))
    d.add(fixed.SetPolyFillMode(WINDING), variable.Polygon16((0, 0, 0, 0), tuple((x + d.u(60), y) for x, y in points)))
    square = ((10, 80), (60, 80), (60, 125), (10, 125))
    inner = ((25, 90), (25, 115), (45, 115), (45, 90))
    same = ((30, 95), (50, 95), (50, 120), (30, 120))
    figures = tuple(tuple((d.u(x), d.u(y)) for x, y in figure) for figure in (square, inner))
    d.add(fixed.SetPolyFillMode(ALTERNATE), variable.PolyPolygon((0, 0, 0, 0), figures))
    figures = tuple(tuple((d.u(x + 64), d.u(y)) for x, y in figure) for figure in (square, same))
    d.add(fixed.SetPolyFillMode(WINDING), variable.PolyPolygon16((0, 0, 0, 0), figures))
    d.add(variable.Polyline((0, 0, 0, 0), ((d.u(4), d.u(126)), (d.u(124), d.u(70)))))


def curves(d):
    def pts(*values):
        return tuple((d.u(x), d.u(y)) for x, y in values)

    d.pen(PS_SOLID, 0, 0x000000)
    d.add(variable.PolyBezier((0, 0, 0, 0), pts((4, 20), (20, 0), (40, 40), (56, 12))))
    d.add(
        variable.PolyBezier16((0, 0, 0, 0), pts((64, 20), (80, 0), (100, 40), (120, 12), (124, 30), (90, 36), (70, 30)))
    )
    d.add(fixed.MoveToEx(d.u(4), d.u(44)))
    d.add(variable.PolyBezierTo((0, 0, 0, 0), pts((20, 34), (30, 60), (50, 44))))
    d.add(variable.PolylineTo((0, 0, 0, 0), pts((58, 56), (40, 60))))
    d.add(variable.PolyBezierTo16((0, 0, 0, 0), pts((30, 70), (10, 50), (6, 62))))
    d.add(fixed.MoveToEx(d.u(70), d.u(44)), variable.PolylineTo16((0, 0, 0, 0), pts((120, 44), (95, 60))))
    d.add(variable.PolyPolyline((0, 0, 0, 0), (pts((64, 64), (80, 70), (64, 76)), pts((90, 64), (100, 76)))))
    d.add(
        fixed.SetROP2(7), variable.PolyPolyline16((0, 0, 0, 0), (pts((104, 64), (124, 76)), pts((104, 76), (124, 64))))
    )
    d.add(fixed.SetROP2(13))
    draw = pts((4, 84), (20, 84), (30, 100), (10, 110), (20, 90), (4, 100))
    types = bytes((PT_MOVETO, PT_LINETO, PT_BEZIERTO, PT_BEZIERTO, PT_BEZIERTO, PT_LINETO | PT_CLOSEFIGURE))
    d.add(variable.PolyDraw((0, 0, 0, 0), draw, types))
    draw = pts((34, 84), (50, 84), (50, 100), (40, 106), (34, 96))
    d.add(variable.PolyDraw16((0, 0, 0, 0), draw, bytes((PT_MOVETO, PT_LINETO, PT_LINETO, PT_MOVETO, PT_LINETO))))
    d.add(fixed.MoveToEx(d.u(60), d.u(90)), fixed.AngleArc(d.u(80), d.u(96), d.u(14), 30.0, 240.0))
    d.add(fixed.LineTo(d.u(124), d.u(84)))
    d.add(
        fixed.ArcTo(*d.rect(100, 84, 124, 108), d.u(124), d.u(96), d.u(100), d.u(96)), fixed.LineTo(d.u(110), d.u(126))
    )
    d.add(fixed.SetArcDirection(AD_CLOCKWISE))
    d.brush(BS_SOLID, 0x80C0FF)
    d.add(fixed.Arc(*d.rect(4, 108, 28, 126), *d.rect(28, 117, 4, 108)))
    d.add(fixed.Pie(*d.rect(32, 108, 56, 126), *d.rect(56, 108, 32, 126)))
    d.add(fixed.Chord(*d.rect(60, 108, 84, 126), *d.rect(84, 112, 60, 126)))
    d.add(fixed.Ellipse(*d.rect(88, 110, 98, 124)), fixed.RoundRect(*d.rect(100, 110, 112, 124), d.u(4), d.u(4)))


def paths(d):
    def pts(*values):
        return tuple((d.u(x), d.u(y)) for x, y in values)

    d.pen(PS_SOLID, 0, 0x000000)
    d.brush(BS_SOLID, 0x60A0FF)
    d.add(fixed.BeginPath(), fixed.MoveToEx(d.u(4), d.u(4)), fixed.LineTo(d.u(40), d.u(10)))
    d.add(variable.PolyBezierTo((0, 0, 0, 0), pts((50, 30), (10, 40), (8, 20))), fixed.CloseFigure())
    d.add(fixed.Ellipse(*d.rect(20, 14, 34, 28)), fixed.EndPath(), fixed.FillPath(*d.rect(0, 0, 0, 0)))
    d.add(fixed.BeginPath(), fixed.Rectangle(*d.rect(48, 4, 80, 36)), fixed.Ellipse(*d.rect(56, 12, 72, 28)))
    d.add(fixed.EndPath(), fixed.StrokeAndFillPath(*d.rect(0, 0, 0, 0)))
    d.add(fixed.SetPolyFillMode(WINDING), fixed.BeginPath(), fixed.RoundRect(*d.rect(88, 4, 124, 36), d.u(10), d.u(10)))
    d.add(fixed.Pie(*d.rect(94, 10, 118, 30), *d.rect(118, 20, 94, 10)), fixed.EndPath(), fixed.FillPath(0, 0, 0, 0))
    d.add(fixed.BeginPath(), fixed.Arc(*d.rect(4, 44, 40, 76), *d.rect(40, 60, 4, 44)), fixed.EndPath())
    d.add(fixed.StrokePath(0, 0, 0, 0))
    d.add(fixed.BeginPath(), variable.PolyBezier((0, 0, 0, 0), pts((48, 60), (60, 30), (80, 90), (84, 50))))
    d.add(fixed.EndPath(), fixed.FlattenPath(), fixed.StrokePath(0, 0, 0, 0))
    style = PS_GEOMETRIC | PS_ENDCAP_FLAT | PS_JOIN_MITER
    d.select(lambda slot: bitmaps.ExtCreatePen(slot, 0, 0, 0, 0, style, d.u(6), BS_SOLID, 0x008000, 0))
    d.add(fixed.BeginPath(), fixed.MoveToEx(d.u(92), d.u(46)), fixed.LineTo(d.u(110), d.u(74)))
    d.add(fixed.LineTo(d.u(122), d.u(46)), fixed.EndPath(), fixed.WidenPath())
    d.pen(PS_SOLID, 0, 0x000000)
    d.add(fixed.StrokeAndFillPath(0, 0, 0, 0))
    d.add(fixed.BeginPath(), fixed.Ellipse(*d.rect(8, 84, 56, 124)), fixed.EndPath(), fixed.SelectClipPath(RGN_COPY))
    d.brush(BS_HATCHED, 0x800000, HS_DIAGCROSS)
    d.add(fixed.Rectangle(*d.rect(0, 80, 64, 128)))
    d.add(fixed.BeginPath(), fixed.Rectangle(*d.rect(20, 96, 120, 110)), fixed.EndPath(), fixed.SelectClipPath(RGN_OR))
    d.brush(BS_SOLID, 0x00C0C0)
    d.add(fixed.Rectangle(*d.rect(60, 80, 128, 128)))
    d.add(fixed.BeginPath(), fixed.Rectangle(*d.rect(0, 0, 128, 128)), fixed.AbortPath(), fixed.FillPath(0, 0, 0, 0))


def rectangle_pens(d):
    """Small rectangles outlined by geometric pens, which keep their own joins, and by CreatePen pens, which mitre."""

    def ext_pen(width, style=0, entries=()):
        style |= PS_GEOMETRIC
        d.select(lambda slot: bitmaps.ExtCreatePen(slot, 0, 0, 0, 0, style, d.u(width), 0, 0x803000, 0, entries))

    def box(column, row, left=3, top=3, right=11, bottom=11):
        x, y = 16 * column, 16 * row
        d.add(fixed.Rectangle(*d.rect(x + left, y + top, x + right, y + bottom)))

    d.add(fixed.SelectObject(STOCK | 5))  # NULL_BRUSH
    square, oblong = (3, 3, 11, 11), (3, 3, 12, 10)
    widths = (*((width, square) for width in range(1, 7)), (3, oblong), (4, oblong))
    for column, (width, shape) in enumerate(widths):
        ext_pen(width)
        box(column, 0, *shape)
        d.pen(PS_SOLID, d.u(width), 0x803000)
        box(column, 1, *shape)
        ext_pen(width, (PS_JOIN_BEVEL, PS_JOIN_MITER)[column % 2])
        box(column, 2, *shape)
    # The same boxes walked the other way round.
    d.add(fixed.SetArcDirection(AD_CLOCKWISE))
    for column, (width, shape) in enumerate(widths):
        ext_pen(width)
        box(column, 3, *shape)
    for column, cap in enumerate((PS_ENDCAP_SQUARE, PS_ENDCAP_FLAT)):
        ext_pen(4 + column, cap)
        box(column, 4)
    d.add(fixed.SetArcDirection(1))
    for column, cap in enumerate((PS_ENDCAP_SQUARE, PS_ENDCAP_FLAT)):
        ext_pen(4 + column, cap)
        box(column, 5)
    # Boxes near and below the pen's width, and off the box's even positions.
    shapes = ((3, 3, 5, 11), (3, 3, 11, 5), (4, 4, 6, 6), (4, 3, 12, 12), (3, 4, 10, 11), (2, 2, 12, 9))
    for column, shape in enumerate(shapes, 2):
        ext_pen(3)
        box(column, 4, *shape)
        ext_pen(5)
        box(column, 5, *shape)
    d.brush(BS_HATCHED, 0x0000C0, HS_DIAGCROSS)
    for column, (width, style, entries) in enumerate(
        (
            (3, 0, ()),
            (4, PS_JOIN_BEVEL, ()),
            (3, PS_DASH, ()),
            (3, PS_USERSTYLE | PS_ENDCAP_FLAT, (d.u(5), d.u(3))),
            (4, PS_INSIDEFRAME, ()),
            (4, PS_INSIDEFRAME | PS_JOIN_MITER, ()),
        )
    ):
        ext_pen(width, style, entries)
        box(column, 6)
    # A join past the miter limit bevels, and an empty corner makes RoundRect a Rectangle.
    ext_pen(4, PS_JOIN_MITER)
    d.add(fixed.SetMiterLimit(1))
    box(6, 6)
    d.add(fixed.SetMiterLimit(10))
    ext_pen(4)
    d.add(fixed.RoundRect(*d.rect(115, 99, 123, 107), 0, d.u(4)))
    transforms = (
        (1.0, 0.0, 0.0, 1.0, 0.25, 0.5),
        (0.9, 0.0, 0.0, 1.1, 0.0, 0.0),
        (-1.0, 0.0, 0.0, 1.0, 14.0, 0.0),
        (0.0, 1.0, -1.0, 0.0, 14.0, 0.0),
        (0.9, 0.3, -0.3, 0.9, 3.0, -1.0),
        (1.0, 0.0, 0.3, 1.0, -2.0, 0.0),
    )
    for column, (*matrix, dx, dy) in enumerate(transforms):
        ext_pen(4)
        scale = d.extent / 128
        d.add(fixed.SetWorldTransform(*matrix, (16 * column + dx) * scale, (112 + dy) * scale))
        d.add(fixed.Rectangle(*d.rect(3, 3, 11, 11)))
        d.add(fixed.ModifyWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1))
    # In a path the CreatePen pen joins round too.
    for column in (6, 7):
        if column == 6:
            ext_pen(5)
        else:
            d.pen(PS_SOLID, d.u(5), 0x803000)
        d.add(fixed.BeginPath())
        box(column, 7)
        d.add(fixed.EndPath(), fixed.StrokePath(0, 0, 0, 0))


def crossing_strokes(d):
    """Figures of one call that cross, drawn by wide pens in modes that show what is painted twice.

    The rows are a pen of CreatePen, a geometric one and a hatched one, each with R2_NOT and with R2_XORPEN. Two lines
    of PolyPolyline, of PolyDraw and of a path cross, then two figures of a path that StrokeAndFillPath draws. The last
    column is AngleArc from the middle of its circle with a pen that would stay inside of the frame of a box.
    """
    d.add(fixed.SelectObject(STOCK | 5))  # NULL_BRUSH

    def pen(kind, style=PS_SOLID):
        if kind == 0:
            d.pen(style, d.u(5), 0x803000)
            return
        brush, hatch = (0, 0) if kind == 1 else (2, 4)
        style |= PS_GEOMETRIC
        d.select(lambda slot: bitmaps.ExtCreatePen(slot, 0, 0, 0, 0, style, d.u(5), brush, 0x803000, hatch, ()))

    for row in range(6):
        pen(row // 2)
        d.add(fixed.SetROP2((6, 7)[row % 2]))
        for column in range(4):
            x, y = 25 * column, 21 * row
            down, up = (
                tuple((d.u(x + across), d.u(y + below)) for across, below in line)
                for line in (((4, 4), (21, 17)), ((4, 17), (21, 4)))
            )
            if column == 0:
                d.add(variable.PolyPolyline((0, 0, 0, 0), (down, up)))
            elif column == 1:
                d.add(variable.PolyDraw((0, 0, 0, 0), down + up, bytes((PT_MOVETO, PT_LINETO) * 2)))
            else:
                d.add(fixed.BeginPath(), variable.Polyline((0, 0, 0, 0), down), variable.Polyline((0, 0, 0, 0), up))
                d.add(fixed.EndPath(), (fixed.StrokePath, fixed.StrokeAndFillPath)[column - 2](0, 0, 0, 0))
        pen(row // 2, PS_INSIDEFRAME)
        x, y = d.u(113), d.u(21 * row + 10)
        d.add(fixed.MoveToEx(x, y), fixed.AngleArc(x, y, d.u(7), 30.0, 240.0))


def rectangle_pens_nested(d):
    """The same rectangles from an embedded metafile at 1:1."""
    inner = type(d)(d.extent)
    rectangle_pens(inner)
    embedded = inner.metafile().to_bytes()
    data = struct.pack("<II4iI", 0x43494447, 0x40000004, 0, 0, d.extent, d.extent, 1)
    data += struct.pack("<4I", 0x464D4520, 0x00010000, len(embedded), 8 + 16 + 4 + 16) + embedded
    d.add(variable.Comment(data))


def extended_pens(d):
    def line(points, x, y):
        coordinates = tuple((d.u(px + x), d.u(py + y)) for px, py in points)
        d.add(variable.Polyline((0, 0, 0, 0), coordinates))

    vee = ((0, 0), (12, 22), (24, 0))
    for column, cap in enumerate((PS_ENDCAP_ROUND, PS_ENDCAP_SQUARE, PS_ENDCAP_FLAT)):
        for row, join in enumerate((PS_JOIN_ROUND, PS_JOIN_BEVEL, PS_JOIN_MITER)):
            style = PS_GEOMETRIC | cap | join
            d.select(lambda slot, style=style: bitmaps.ExtCreatePen(slot, 0, 0, 0, 0, style, d.u(5), 0, 0x803000, 0))
            line(vee, 6 + 40 * column, 6 + 28 * row)
    d.add(fixed.SetMiterLimit(1))
    style = PS_GEOMETRIC | PS_ENDCAP_FLAT | PS_JOIN_MITER
    d.select(lambda slot: bitmaps.ExtCreatePen(slot, 0, 0, 0, 0, style, d.u(4), 0, 0x000080, 0))
    line(((0, 0), (10, 14), (20, 0)), 4, 92)
    d.add(fixed.SetMiterLimit(10))
    line(((0, 0), (10, 14), (20, 0)), 28, 92)
    user = PS_GEOMETRIC | PS_USERSTYLE | PS_ENDCAP_FLAT
    d.select(
        lambda slot: bitmaps.ExtCreatePen(
            slot, 0, 0, 0, 0, user, d.u(3), 0, 0xC00000, 0, (d.u(6), d.u(3), d.u(2), d.u(3))
        )
    )
    line(((0, 0), (40, 0)), 52, 92)
    d.select(lambda slot: bitmaps.ExtCreatePen(slot, 0, 0, 0, 0, PS_ALTERNATE, 1, 0, 0x000000, 0))
    line(((0, 0), (40, 0), (40, 8)), 52, 100)
    dashed = PS_GEOMETRIC | PS_DASH | PS_ENDCAP_ROUND
    d.select(lambda slot: bitmaps.ExtCreatePen(slot, 0, 0, 0, 0, dashed, d.u(3), 0, 0x008080, 0))
    line(((0, 0), (40, 8)), 52, 112)
    cosmetic = PS_USERSTYLE
    d.select(lambda slot: bitmaps.ExtCreatePen(slot, 0, 0, 0, 0, cosmetic, 1, 0, 0x800080, 0, (4, 2)))
    line(((0, 0), (24, 0)), 98, 92)
    d.select(
        lambda slot: bitmaps.ExtCreatePen(slot, 0, 0, 0, 0, PS_GEOMETRIC, d.u(6), BS_HATCHED, 0x0000FF, HS_BDIAGONAL)
    )
    line(((0, 0), (24, 20)), 98, 100)
    info, bits = rgb_dib(4, 4, lambda x, y: (255, 0, 0) if (x + y) % 2 else (0, 0, 255))
    offset = 8 + struct.calcsize("<" + bitmaps.ExtCreatePen.wire_layout) + 4
    style = PS_GEOMETRIC | PS_ENDCAP_FLAT
    pattern = bitmaps.ExtCreatePen
    d.select(
        lambda slot: pattern(
            slot,
            offset,
            len(info),
            offset + len(info),
            len(bits),
            style,
            d.u(6),
            BS_DIBPATTERN,
            DIB_RGB_COLORS,
            0,
            (),
            info + bits,
        )
    )
    line(((0, 0), (110, 0)), 6, 124)


def brushes(d):
    d.pen(PS_NULL, 0, 0)
    d.brush(BS_HATCHED, 0x000080, HS_DIAGCROSS)
    d.add(fixed.Rectangle(*d.rect(4, 4, 40, 40)), fixed.SetBrushOrgEx(3, 5), fixed.Rectangle(*d.rect(44, 4, 80, 40)))
    info, bits = rgb_dib(5, 3, gradient)
    offset = 8 + struct.calcsize("<" + bitmaps.CreateDIBPatternBrushPt.wire_layout)
    d.select(
        lambda slot: bitmaps.CreateDIBPatternBrushPt(
            slot, DIB_RGB_COLORS, offset, len(info), offset + len(info), len(bits), info + bits
        )
    )
    d.add(fixed.Rectangle(*d.rect(84, 4, 124, 40)), fixed.SetBrushOrgEx(0, 0))
    for index in range(6):
        d.add(fixed.SelectObject(STOCK | index), fixed.Rectangle(*d.rect(4 + 20 * index, 46, 22 + 20 * index, 64)))
    for index in range(6, 9):
        d.add(fixed.SelectObject(STOCK | index), fixed.SelectObject(STOCK | 1))
        d.add(fixed.Rectangle(*d.rect(4 + 20 * (index - 6), 70, 22 + 20 * (index - 6), 88)))
    d.add(fixed.SelectObject(DC_BRUSH), fixed.SelectObject(DC_PEN), fixed.Rectangle(*d.rect(64, 70, 100, 88)))
    info, bits = mono_dib(8, 8, lambda x, y: x == y or x == 7 - y)
    d.select(lambda slot: bitmaps.CreateMonoBrush(slot, DIB_PAL_MONO, *_brush_offsets(info, bits)))
    d.add(fixed.SetTextColor(0x0000C0), fixed.SetBkColor(0xC0FFC0), fixed.Rectangle(*d.rect(4, 94, 60, 124)))
    d.add(fixed.SetBrushOrgEx(2, 1), fixed.Rectangle(*d.rect(64, 94, 124, 124)))


def clip_regions(d):
    d.brush(BS_SOLID, 0x2080E0)
    region = variable.ExtSelectClipRgn
    for index, mode in enumerate((RGN_AND, RGN_OR, RGN_XOR, RGN_DIFF)):
        x, y = 4 + 64 * (index % 2), 4 + 44 * (index // 2)
        d.add(fixed.SaveDC(), region(RGN_COPY, region_data([d.rect(x, y, x + 40, y + 30)])))
        d.add(region(mode, region_data([d.rect(x + 20, y + 10, x + 58, y + 40)])))
        d.add(fixed.Rectangle(0, 0, d.extent, d.extent), fixed.RestoreDC(-1))
    d.add(fixed.SaveDC(), fixed.IntersectClipRect(*d.rect(4, 92, 60, 124)), fixed.SetMetaRgn())
    d.add(fixed.IntersectClipRect(*d.rect(30, 80, 128, 110)), fixed.Rectangle(0, 0, d.extent, d.extent))
    d.add(region(RGN_COPY), fixed.Ellipse(*d.rect(0, 88, 70, 128)), fixed.RestoreDC(-1))
    d.add(fixed.SaveDC(), fixed.IntersectClipRect(*d.rect(64, 92, 90, 120)), fixed.OffsetClipRgn(d.u(30), d.u(4)))
    d.add(fixed.Ellipse(*d.rect(60, 88, 128, 128)), fixed.RestoreDC(1))
    d.add(fixed.SaveDC(), fixed.SaveDC(), fixed.IntersectClipRect(0, 0, 1, 1), fixed.RestoreDC(1))
    d.add(fixed.Rectangle(*d.rect(100, 78, 124, 88)))


def clips_moved_in(d):
    """Clips made around a corner of the picture or far outside it, one a cell, and moved into the cell.

    The cell is then filled, which shows what the clip has kept of what was outside.
    """
    d.pen(PS_NULL, 0, 0)
    turn = (0.8, 0.6, -0.6, 0.8)

    def rectangle(x, y, record=fixed.IntersectClipRect):
        d.add(record(*d.rect(x - 8, y - 5, x + 7, y + 8)))

    def exclude(x, y):
        rectangle(x, y, fixed.ExcludeClipRect)

    def path(x, y, mode=RGN_COPY):
        d.add(fixed.BeginPath(), fixed.Ellipse(*d.rect(x - 6, y - 9, x + 9, y + 6)), fixed.EndPath())
        d.add(fixed.SelectClipPath(mode))

    def tall_path(x, y, mode=RGN_COPY):
        outline = tuple((d.u(x + dx), d.u(dy)) for dx, dy in ((-6, -4_000_000), (3, -4_000_000), (3, 4_000_000)))
        d.add(fixed.BeginPath(), variable.Polygon((0, 0, 0, 0), outline), fixed.EndPath(), fixed.SelectClipPath(mode))

    def region(x, y, mode):
        d.add(variable.ExtSelectClipRgn(mode, region_data([d.rect(x - 4, y - 9, x + 9, y + 3)])))

    def turned(clip):
        def draw(x, y, *mode):
            d.add(fixed.SetWorldTransform(*turn, float(d.u(x)), float(d.u(y))))
            clip(0, 0, *mode)
            d.add(fixed.SetWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0))

        return draw

    def moved(x, y):
        d.add(fixed.OffsetClipRgn(d.u(x), d.u(y)))

    def outside(clip):
        """A clip combined while the earlier one is out of sight."""

        def draw(x, y):
            moved(-300, -200)
            clip(x - 300, y - 200, RGN_DIFF)
            region(x + 40, y + 40, RGN_OR)
            moved(300, 200)

        return draw

    def meta(x, y):
        rectangle(x - 4, y - 4)
        d.add(fixed.SetMetaRgn())

    combined = itertools.product(([(rectangle,)], []), (path, region), (RGN_AND, RGN_OR, RGN_XOR, RGN_DIFF))
    # (The distance from the corner, the clips made there)
    cases = (
        *((0, [*first, (clip, mode)]) for first, clip, mode in combined),
        (0, [(path, RGN_COPY)]),
        (0, [(rectangle,)]),
        (0, [(exclude,)]),
        (0, [(rectangle,), (region, RGN_OR), (exclude,)]),
        (0, [(turned(rectangle),)]),
        (0, [(turned(exclude),)]),
        (0, [(path, RGN_COPY), (turned(rectangle),)]),
        (0, [(path, RGN_COPY), (turned(exclude),)]),
        (0, [(turned(path), RGN_COPY)]),
        (0, [(rectangle,), (turned(path), RGN_XOR)]),
        (20_000, [(path, RGN_COPY)]),
        (20_000, [(path, RGN_COPY), (turned(rectangle),)]),
        (20_000, [(turned(rectangle),), (path, RGN_XOR)]),
        (20_000, [(turned(exclude),)]),
        (0, [(rectangle,), (outside(path),)]),
        (0, [(exclude,), (region, RGN_XOR)]),
        (0, [(rectangle,), (tall_path, RGN_COPY)]),
        (0, []),
        (20_000, [(region, RGN_COPY), (turned(path), RGN_DIFF)]),
        (0, [(meta,), (path, RGN_COPY)]),
    )
    for index, (distance, clips) in enumerate(cases):
        x, y = 12 + 21 * (index % 6), 12 + 21 * (index // 6)
        near = index % 2 == 0
        corner = (-distance if near else 128 + distance,) * 2
        d.brush(BS_SOLID, (0x2060C0, 0xA06020)[(index // 6 + index) % 2])
        d.add(fixed.SaveDC())
        for clip, *mode in clips:
            clip(*corner, *mode)
        moved(x - corner[0], y - corner[1])
        d.add(fixed.Rectangle(*d.rect(x - 10, y - 10, x + 11, y + 11)), fixed.RestoreDC(-1))


def regions(d):
    d.add(
        fixed.CreateBrushIndirect(1, BS_SOLID, 0x00A000, 0),
        fixed.CreateBrushIndirect(2, BS_HATCHED, 0xA00000, HS_HORIZONTAL),
    )
    shape = [(4, 4, 40, 20), (10, 20, 60, 40), (30, 40, 44, 58)]

    def placed(dx, dy):
        return region_data([d.rect(x + dx, y + dy, r + dx, b + dy) for x, y, r, b in shape])

    d.add(variable.FillRgn(bounds=(0, 0, 0, 0), brush=1, region=placed(0, 0)))
    d.add(variable.FrameRgn(bounds=(0, 0, 0, 0), brush=2, width=3, height=2, region=placed(64, 0)))
    d.brush(BS_SOLID, 0x0080FF)
    d.add(variable.PaintRgn(bounds=(0, 0, 0, 0), region=placed(0, 64)))
    d.add(fixed.Rectangle(*d.rect(60, 60, 124, 124)))
    d.add(variable.InvertRgn(bounds=(0, 0, 0, 0), region=placed(50, 64)))


def transfer_background(d):
    d.pen(PS_NULL, 0, 0)
    d.brush(BS_SOLID, 0x80C080)
    d.add(fixed.Rectangle(0, 0, d.extent + 1, d.extent + 1))


SOURCE = rgb_dib(16, 12, gradient)
MASK = mono_dib(16, 12, lambda x, y: (x // 4 + y // 4) % 2, ((0, 0, 0), (255, 255, 255)))


def source_fields(cls, blocks):
    """Zeroed fields with an identity source transform and the blocks' offsets."""
    pairs, data = offset_fields(cls, *blocks)
    fields = dict.fromkeys(cls.fields, 0) | {"src_m11": 1.0, "src_m22": 1.0, "background": 0xFFFFFF}
    names = ("bitmap_offset", "bitmap_size", "bits_offset", "bits_size")
    names += ("mask_offset", "mask_size", "mask_bits_offset", "mask_bits_size")
    for index, (offset, size) in enumerate(pairs):
        fields |= {names[2 * index]: offset, names[2 * index + 1]: size}
    return fields, data


def flat_frames(d):
    """CreatePen frames without a width, a height or both: upright, scaled unevenly, turned, and both."""
    d.brush(BS_NULL, 0)
    cos, sin = 0.866, 0.5
    worlds = (
        (1.0, 0.0, 0.0, 1.0),
        (1.5, 0.0, 0.0, 0.75),
        (cos, sin, -sin, cos),
        (1.5 * cos, 1.5 * sin, -0.75 * sin, 0.75 * cos),
    )
    cells = [(world, corner) for world in worlds for corner in ((0, 11), (11, 0), (0, 0))]
    for row, width in enumerate((4, 7)):
        d.pen(PS_SOLID, width, 0xC00000)
        for index, (world, corner) in enumerate(cells):
            x, y = 9 + 20 * (index % 6), 9 + 32 * (2 * row + index // 6)
            d.add(fixed.SetWorldTransform(*world, x, y), fixed.Rectangle(0, 0, *corner))
    d.add(fixed.SetWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0))


def mask_blt(masked):
    def draw(d):
        transfer_background(d)
        fields, data = source_fields(bitmaps.MaskBlt, (*SOURCE, *MASK) if masked else SOURCE)
        # MAKEROP4(SRCCOPY, DSTCOPY): the source where the mask is 1, the destination elsewhere.
        fields |= {"x": d.u(8), "y": d.u(8), "width": 16, "height": 12, "rop": 0xAACC0020, "src_x": 1}
        d.add(bitmaps.MaskBlt(**fields, data=data))
        d.add(bitmaps.MaskBlt(**fields | {"x": d.u(64), "rop": 0xCCAA0029 if masked else SRCINVERT}, data=data))

    return draw


def top_down(dib):
    """The same bytes, whose first row is now the top one."""
    info, bits = dib
    height = struct.unpack_from("<i", info, 8)[0]
    return info[:8] + struct.pack("<i", -height) + info[12:], bits


def combined_samples(d):
    """Reductions that combine samples, of StretchDIBits, StretchBlt and MaskBlt records with sources of all depths."""
    transfer_background(d)
    d.brush(BS_SOLID, 0x3078F0)
    mask = mono_dib(17, 13, lambda x, y: (x // 4 + y // 5) % 2, ((0, 0, 0), (255, 255, 255)))
    for index, depth in enumerate((1, 1, 4, 8, 16)):
        source = _noise_dib(depth, table=None if index else ((255, 255, 255), (0, 0, 0)))
        for half, mode in enumerate((1, 2)):
            d.add(fixed.SetStretchBltMode(mode))
            for column, (cls, rop) in enumerate(
                (
                    *((bitmaps.StretchDIBits, rop) for rop in (SRCCOPY, SRCAND, SRCPAINT, SRCINVERT)),
                    *((bitmaps.StretchBlt, rop) for rop in (SRCCOPY, SRCAND, SRCPAINT, SRCINVERT)),
                    (bitmaps.MaskBlt, 0xAACC0020),
                    (bitmaps.MaskBlt, 0x88EE0086),
                )
            ):
                x, y = d.u(2 + 12 * column), d.u(2 + 25 * index + 12 * half)
                area = {"x": x, "y": y, "width": d.u(10), "height": d.u(10), "src_x": 1, "src_y": 1, "rop": rop}
                if cls is bitmaps.MaskBlt:
                    fields, data = source_fields(cls, (*source, *mask))
                    area |= {"x": 0, "y": 0, "width": 15, "height": 11}
                    scale = d.u(10) / 15, 0.0, 0.0, d.u(10) / 11, float(x), float(y)
                    d.add(fixed.SaveDC(), fixed.SetWorldTransform(*scale), cls(**fields | area, data=data))
                    d.add(fixed.RestoreDC(-1))
                elif cls is bitmaps.StretchBlt:
                    fields, data = source_fields(cls, source)
                    d.add(cls(**fields | area | {"src_width": 15, "src_height": 11}, data=data))
                else:
                    _stretch_dib_rop(
                        d, (2 + 12 * column, 2 + 25 * index + 12 * half, 10, 10), source, rop, (1, 1, 15, 11)
                    )


def _noise_dib(depth, across=17, down=13, table=None):
    """A bottom-up DIB of samples without any order, split into (BitmapInfo, bits)."""
    random = Random(depth)
    colors = [tuple(random.randrange(256) for _ in range(3)) for _ in range(1 << depth if depth < 16 else 0)]
    samples = [random.randrange(1 << min(depth, 15)) for _ in range(across * down)]
    dib = encode_dib(across, down, samples, depth=depth, colors=table or colors).data
    return dib[: 40 + 4 * len(colors)], dib[40 + 4 * len(colors) :]


def samples_outside(d):
    """Sources of all depths that a stretch reads past the edges of, by StretchDIBits and StretchBlt records."""
    transfer_background(d)
    for index, (depth, cls) in enumerate(itertools.product((1, 4, 8, 16), (bitmaps.StretchDIBits, bitmaps.StretchBlt))):
        source = _noise_dib(depth)
        modes = (1, SRCCOPY), (1, SRCAND), (2, SRCPAINT), (3, SRCINVERT), (4, SRCCOPY), (4, SRCINVERT)
        for half, crop in enumerate(((-4, -3, 25, 19), (-1, -2, 6, 5))):
            for column, (mode, rop) in enumerate(modes):
                place = 2 + 10 * (column + 6 * half), 2 + 15 * index, 9, 12
                d.add(fixed.SetStretchBltMode(mode))
                if cls is bitmaps.StretchDIBits:
                    _stretch_dib_rop(d, place, source, rop, crop)
                    continue
                fields, data = source_fields(cls, source)
                names = "x", "y", "width", "height", "src_x", "src_y", "src_width", "src_height"
                area = dict(zip(names, (*map(d.u, place), *crop), strict=True))
                d.add(cls(**fields | area | {"rop": rop}, data=data))


def scaled_masks(d):
    """MaskBlt and PlgBlt records smaller and larger than their source and mask, in every stretch mode."""
    transfer_background(d)
    mask = _noise_dib(1, 11, 9, ((0, 0, 0), (255, 255, 255)))
    source = _noise_dib(16, 11, 9)
    rops = 0xAACC0020, 0xCCAA0029, 0x88EE0086, 0x668800C6, 0xCC660046
    for row, (mode, size) in enumerate(itertools.product((1, 2, 3, 4), (7, 17))):
        d.add(fixed.SetStretchBltMode(mode))
        for column, rop in enumerate(rops):
            fields, data = source_fields(bitmaps.MaskBlt, (*source, *mask))
            scale = d.u(size + 5) / 11, 0.0, 0.0, d.u(size - 3) / 9
            place = float(d.u(2 + 24 * column)), float(d.u(2 + 11 * row + 5 * (row // 2)))
            d.add(fixed.SaveDC(), fixed.SetWorldTransform(*scale, *place))
            d.add(bitmaps.MaskBlt(**fields | {"width": 11, "height": 9, "rop": rop}, data=data), fixed.RestoreDC(-1))
    left = 2
    for mode, (width, height) in (
        (1, (7, 5)),
        (2, (7, 5)),
        (3, (7, 5)),
        (4, (7, 5)),
        (1, (17, 14)),
        (4, (17, 14)),
        (2, (-7, 5)),
    ):
        fields, data = source_fields(bitmaps.PlgBlt, (*source, *mask))
        x = left if width > 0 else left - width - 1
        fields |= {
            "x0": d.u(x),
            "y0": d.u(111),
            "x1": d.u(x + width),
            "y1": d.u(111),
            "x2": d.u(x),
            "y2": d.u(111 + height),
        }
        d.add(fixed.SetStretchBltMode(mode))
        d.add(bitmaps.PlgBlt(**fields | {"src_width": 11, "src_height": 9}, data=data))
        left += abs(width) + 2


def mirrored_letters(d):
    """A letter for each way that a page and the scales of its record mirror text, on an uneven and a narrow page.

    The font has a VDMX table, by which upright letters get a whole number of pixels per em.
    """
    signs = ((1, 1), (1, -1), (-1, 1), (-1, -1))
    d.add(fixed.SetMapMode(8), fixed.SetWindowExtEx(128, 128), fixed.SetBkMode(TRANSPARENT))
    for column, ((across, down), height) in enumerate((((124, 128), 27), ((92, 128), 21))):
        for row, page in enumerate(signs):
            d.add(fixed.SetViewportExtEx(across * page[0], down * page[1]))
            text_font(d, height - row % 2, "Pillow WMF Device Metrics", weight=400)
            for number, record in enumerate(signs):
                left, up = (one * other < 0 for one, other in zip(page, record, strict=True))
                x, y = 64 * column + 16 * number, 32 * row
                d.add(fixed.SetViewportOrgEx(x + (15 if left else 1), y + (30 if up else 1)))
                scales = tuple(scale * sign for scale, sign in zip(TEXT_SCALES, record, strict=True))
                d.add(ext_text_w(d, 0, 0, "A", scales=scales))


def partial_mask_blts(d):
    """Some rows of a source and of a mask, each with its bottom or its top row first."""
    transfer_background(d)
    d.brush(BS_SOLID, 0x4040FF)
    mask = mono_dib(16, 12, lambda x, y: (3 * x + 5 * y) % 7 < 3, ((0, 0, 0), (255, 255, 255)))
    cells = [
        (source, own, *rows)
        for source in (SOURCE, top_down(SOURCE))
        for own in (mask, top_down(mask))
        for rows in ((0, 0), (3, 0), (0, 4), (3, 4), (6, 1))
    ]
    cells += [(None, own, 0, row) for own in (mask, top_down(mask)) for row in (0, 4)]
    for index, (source, own, src_y, mask_y) in enumerate(cells):
        fields, data = source_fields(bitmaps.MaskBlt, (*(source or (b"", b"")), *own))
        if source is None:
            fields |= {"bitmap_offset": 0, "bits_offset": 0}
        # The source, or the brush, where the mask is 1. Elsewhere the destination, or its inverse.
        fields |= {"rop": 0xAACC0020 if source else 0x55F00021}
        fields |= {"x": d.u(4 + 24 * (index % 5)), "y": d.u(4 + 24 * (index // 5)), "width": 13, "height": 6}
        d.add(bitmaps.MaskBlt(**fields | {"src_x": 1, "src_y": src_y, "mask_x": 2, "mask_y": mask_y}, data=data))


# Bits that differ from their neighbours every which way, so that one read a pixel off shows.
SCATTERED = mono_dib(
    16, 12, lambda x, y: (73 * x + 41 * y * y + 29 * x * y ^ x * x) % 7 < 3, ((0, 0, 0), (255, 255, 255))
)


# Turned pages at such places show the leftmost and the topmost pixel of the box around the drawing. Where they
# don't, Windows moves the mask of a MaskBlt without a source, and we differ on purpose.
ASIDE = 0.375


def _brush_through_mask(d, world, place, mask_x=2, mask_y=1, *, rop=0x55F00021):
    """A MaskBlt without a source: the brush where the mask is 1, the destination inverted elsewhere."""
    fields, data = source_fields(bitmaps.MaskBlt, (b"", b"", *SCATTERED))
    fields |= {"bitmap_offset": 0, "bits_offset": 0, "rop": rop, "mask_x": mask_x, "mask_y": mask_y}
    fields |= dict(zip(("x", "y", "width", "height"), place, strict=True))
    d.add(fixed.SetWorldTransform(*world), bitmaps.MaskBlt(**fields, data=data))


def scaled_brush_masks(d):
    """MaskBlts without a source on pages that scale and mirror, and partly outside their mask."""
    transfer_background(d)
    whole, beyond, small = (0, 0, 13, 9), (0, 0, 20, 16), (0, 0, 14, 10)
    cells = (
        ((1.0, 1.0), whole),
        ((2.0, 2.0), whole),
        ((0.5, 0.5), small),
        ((1.5, 0.75), whole),
        ((-1.0, 1.0), whole),
        ((1.0, -1.0), whole),
        ((-2.0, -2.0), whole),
        ((1.0, 1.0), (13, 0, -13, 9)),
        ((1.0, 1.0), beyond, 0, 0),
        ((1.0, 1.0), beyond, 5, 3),
        ((1.5, 1.5), beyond, 5, 3),
        ((1.0, 1.0), beyond, -3, -2),
        ((0.5, 0.5), small),
        ((0.5, 0.5), small),
        ((2.0, 2.0), whole),
        ((2.0, 2.0), whole),
    )
    d.brush(BS_SOLID, 0x4040FF)
    for index, ((across, down), place, *offset) in enumerate(cells):
        if index in (12, 13):
            d.add(fixed.SetStretchBltMode(3 if index == 12 else HALFTONE))
        if index == 15:
            d.brush(BS_HATCHED, 0x0000C0, HS_DIAGCROSS)
        x, y = 2 + 32 * (index % 4), 2 + 32 * (index // 4)
        corner = x + 28 * (across < 0), y + 28 * (down < 0)
        _brush_through_mask(d, (across, 0.0, 0.0, down, *map(float, corner)), place, *offset)


def turned_brush_masks(d):
    """MaskBlts without a source under rotations and shears, and partly outside their mask."""
    transfer_background(d)
    whole, beyond = (0, 0, 13, 9), (0, 0, 20, 16)
    cells = (
        ((0.96, 0.28, -0.28, 0.96, 6.0, 4.0), whole),
        ((0.0, 1.0, -1.0, 0.0, 30.0, 6.0), whole),
        ((1.0, 0.0, 0.5, 1.0, 6.0, 6.0), whole),
        ((1.92, 0.56, -0.56, 1.92, 10.0, 4.0), whole),
        ((0.96, 0.28, -0.28, 0.96, 10.0, 4.0), beyond, 5, 3),
        ((-0.96, 0.28, 0.28, 0.96, 24.0, 6.0), whole),
        ((0.96, 0.28, -0.28, 0.96, 6.0, 4.0), (13, 0, -13, 9)),
        ((0.48, 0.14, -0.14, 0.48, 6.0, 4.0), (0, 0, 14, 10)),
        ((0.96, 0.28, -0.28, 0.96, 10.0, 4.0), beyond, -3, -2),
    )
    d.brush(BS_SOLID, 0x4040FF)
    for index, ((*turn, x, y), place, *offset) in enumerate(cells):
        world = *turn, x + ASIDE + 42 * (index % 3), y + ASIDE + 42 * (index // 3)
        _brush_through_mask(d, world, place, *offset)


_TILTED = (0.96, 0.28, -0.28, 0.96)
_TILTED_LARGE = (1.92, 0.56, -0.56, 1.92)
_UPRIGHT = (1.0, 0.0, 0.0, 1.0)


def brush_masks_by_mode(d):
    """MaskBlts without a source: turned, in each stretch mode, with part of the mask, all of it and mirrored."""
    transfer_background(d)
    d.brush(BS_SOLID, 0x4040FF)
    for index in range(16):
        row, column = divmod(index, 4)
        x, y = 5 + ASIDE + 32 * column, 2 + ASIDE + 32 * row
        d.add(fixed.SetStretchBltMode(column + 1 if row < 2 else 1))
        if row == 0:
            _brush_through_mask(d, (*(1.3 * value for value in _TILTED), x, y), (0, 0, 13, 9))
        elif row == 1:
            _brush_through_mask(d, (*(1.2 * value for value in _TILTED), x, y), (0, 0, 16, 12), 0, 0)
        elif row == 2:
            world = _TILTED_LARGE if column < 3 else _UPRIGHT
            place, offset = (
                ((12, 0, -12, 9), (14, 1)),
                ((0, 9, 12, -9), (2, 10)),
                ((12, 9, -12, -9), (14, 10)),
                ((12, 9, -12, -9), (14, 10)),
            )[column]
            _brush_through_mask(d, (*world, x, y), place, *offset)
        else:
            # The same operation on both sides needs no mask, nor one large enough.
            world, place, rop = (
                (_TILTED, (0, 0, 20, 16), 0x55550009),
                (_UPRIGHT, (0, 0, 20, 16), 0x55550009),
                (_TILTED_LARGE, (12, 0, -12, 5), 0x55F00021),
                (_UPRIGHT, (0, 9, 12, -9), 0x55F00021),
            )[column]
            _brush_through_mask(d, (*world, x, y), place, *((14, 1), (2, 1), (14, 1), (2, 10))[column], rop=rop)


def clipped_brush_masks(d):
    """MaskBlts without a source, upright and turned, whose right and bottom clips cut off, with a hole below."""
    transfer_background(d)
    d.brush(BS_SOLID, 0x4040FF)
    for index in range(12):
        row, column = divmod(index, 4)
        world = (_UPRIGHT, _TILTED, (2.0, 0.0, 0.0, 2.0), _TILTED_LARGE)[column]
        x, y = 32 * column + (6 if column == 3 else 4), 32 * row + 2
        d.add(fixed.SaveDC())
        if row == 0:
            d.add(fixed.IntersectClipRect(x - 6, y, x + 9, y + 30))
        elif row == 1:
            d.add(fixed.IntersectClipRect(x - 6, y, x + 26, y + (5, 10, 11, 19)[column]))
        else:
            d.add(fixed.ExcludeClipRect(x + 3, y + 3, x + 7, y + 6))
        _brush_through_mask(d, (*world, x + ASIDE, y + ASIDE), (0, 0, 13, 9))
        d.add(fixed.RestoreDC(-1))


def turned_masks_by_mode(d):
    """Turned MaskBlts whose operations are not a plain masked copy, and two-colour DIBs, in each stretch mode."""
    transfer_background(d)
    d.brush(BS_SOLID, 0x4040FF)
    offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
    info, bits = mono_dib(16, 12, lambda x, y: (73 * x + 41 * y * y + 29 * x * y ^ x * x) % 7 < 3)
    for index in range(16):
        row, column = divmod(index, 4)
        d.add(fixed.SetStretchBltMode(column + 1))
        world = (*(1.2 * value for value in _TILTED), 6.0 + 32 * column, 2.0 + 32 * row)
        d.add(fixed.SetWorldTransform(*world))
        if row == 3:
            placement = 0, 0, 1, 1, 14, 10, offset, len(info), offset + len(info), len(bits)
            d.add(bitmaps.StretchDIBits(0, 0, 0, 0, *placement, 0, SRCCOPY, 14, 10, info + bits))
            continue
        fields, data = source_fields(bitmaps.MaskBlt, (*SOURCE, *SCATTERED))
        fields |= {"rop": (0xCCAA0029, 0xF0660046, 0xAACC0020)[row], "width": 13, "height": 9, "src_x": 1, "src_y": 2}
        beyond = row == 2 and column > 1
        d.add(bitmaps.MaskBlt(**fields | {"mask_x": 2, "mask_y": 4 if beyond else 1}, data=data))


def turned_halftone(d):
    """DIBs of 1, 4, 8 and 24 bits a pixel, turned in HALFTONE. Below, a BitBlt, a MaskBlt, another ROP and a clip."""
    transfer_background(d)
    d.add(fixed.SetStretchBltMode(HALFTONE))
    bit = lambda x, y: (73 * x + 41 * y * y + 29 * x * y ^ x * x) % 7 < 3  # noqa: E731
    colours = tuple((40 * (n % 7), 60 * (n % 5), 85 * (n % 4)) for n in range(16))
    pictures = (
        mono_dib(16, 12, bit),
        indexed_dib(16, 12, 4, lambda x, y: (x * y + bit(x, y)) % 16, colours),
        indexed_dib(16, 12, 8, lambda x, y: (x * y + bit(x, y)) % 16, colours),
        rgb_dib(16, 12, lambda x, y: colours[(x * y + bit(x, y)) % 16]),
    )
    offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
    for row, (tilt, size) in enumerate((((1.0, 1.0), (16, 12)), ((1.7, 1.7), (14, 10)), ((0.7, 0.8), (16, 12)))):
        for column, (info, bits) in enumerate(pictures):
            world = (tilt[0] * 0.96, tilt[0] * 0.28, -tilt[1] * 0.28, tilt[1] * 0.96)
            d.add(fixed.SetWorldTransform(*world, 7.0 + 32 * column, 1.0 + 32 * row))
            placement = 0, 0, 0, 0, 16, 12, offset, len(info), offset + len(info), len(bits)
            d.add(bitmaps.StretchDIBits(0, 0, 0, 0, *placement, 0, SRCCOPY, *size, info + bits))
    for column in range(4):
        d.add(fixed.SetWorldTransform(1.2, 0.35, -0.35, 1.2, 7.0 + 32 * column, 97.0))
        if column == 3:
            d.add(fixed.IntersectClipRect(4, 3, 13, 10))
        if column >= 2:
            info, bits = pictures[0]
            placement = 0, 0, 0, 0, 16, 12, offset, len(info), offset + len(info), len(bits)
            rop = SRCCOPY if column == 3 else SRCINVERT
            d.add(bitmaps.StretchDIBits(0, 0, 0, 0, *placement, 0, rop, 16, 12, info + bits))
            continue
        cls = bitmaps.MaskBlt if column else bitmaps.BitBlt
        fields, data = source_fields(cls, (*pictures[3], *SCATTERED) if column else pictures[3])
        fields |= {"width": 16, "height": 12, "rop": 0xAACC0020 if column else SRCCOPY}
        d.add(cls(**fields, data=data))


def turned_partial_masks(d):
    """Rows of partial masks under a rotation, then PlgBlts onto a rectangle and onto a sheared one."""
    transfer_background(d)
    mask = mono_dib(16, 12, lambda x, y: (3 * x + 5 * y) % 7 < 3, ((0, 0, 0), (255, 255, 255)))
    rows = ((0, 0), (3, 4))
    cells = [
        (source, own, *row) for source in (SOURCE, top_down(SOURCE)) for own in (mask, top_down(mask)) for row in rows
    ]
    cos, sin = 0.96, 0.28
    for index, (source, own, src_y, mask_y) in enumerate(cells):
        fields, data = source_fields(bitmaps.MaskBlt, (*source, *own))
        d.add(fixed.SetWorldTransform(cos, sin, -sin, cos, d.u(8 + 30 * (index % 4)), d.u(4 + 28 * (index // 4))))
        fields |= {"rop": 0xAACC0020, "width": 13, "height": 6, "src_x": 1, "src_y": src_y, "mask_x": 2}
        d.add(bitmaps.MaskBlt(**fields | {"mask_y": mask_y}, data=data))
    d.add(fixed.SetWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0))
    for index, (source, own, src_y, mask_y) in enumerate(cells):
        x, y = 4 + 30 * (index % 4), 64 + 32 * (index // 4)
        fields, data = source_fields(bitmaps.PlgBlt, (*source, *own))
        fields |= {"src_x": 1, "src_y": src_y, "src_width": 13, "src_height": 6, "mask_x": 2, "mask_y": mask_y}
        for top, shear in ((y, 0), (y + 12, 5)):
            corners = {
                "x0": d.u(x),
                "y0": d.u(top),
                "x1": d.u(x + 13),
                "y1": d.u(top + shear),
                "x2": d.u(x),
                "y2": d.u(top + 6),
            }
            d.add(bitmaps.PlgBlt(**fields | corners, data=data))


def plg_blt(masked):
    def draw(d):
        transfer_background(d)
        fields, data = source_fields(bitmaps.PlgBlt, (*SOURCE, *MASK) if masked else SOURCE)
        fields |= {"x0": d.u(30), "y0": d.u(8), "x1": d.u(110), "y1": d.u(40), "x2": d.u(10), "y2": d.u(70)}
        d.add(bitmaps.PlgBlt(**fields | {"src_width": 16, "src_height": 12}, data=data))
        fields |= {"x0": d.u(120), "y0": d.u(120), "x1": d.u(70), "y1": d.u(120), "x2": d.u(120), "y2": d.u(80)}
        d.add(bitmaps.PlgBlt(**fields | {"src_x": 2, "src_y": 1, "src_width": 10, "src_height": 8}, data=data))

    return draw


def alpha_blend(per_pixel):
    def draw(d):
        transfer_background(d)
        fields, data = source_fields(bitmaps.AlphaBlend, argb_dib(16, 12) if per_pixel else SOURCE)
        blend = 0x01FF0000 if per_pixel else 0x00800000  # AC_SRC_ALPHA, or a constant half.
        fields |= {"src_width": 16, "src_height": 12, "blend": blend}
        d.add(bitmaps.AlphaBlend(**fields | {"x": d.u(8), "y": d.u(8), "width": d.u(48), "height": d.u(36)}, data=data))
        d.add(bitmaps.AlphaBlend(**fields | {"x": d.u(64), "y": d.u(60), "width": 16, "height": 12}, data=data))

    return draw


def transparent_blt(d):
    transfer_background(d)
    fields, data = source_fields(bitmaps.TransparentBlt, SOURCE)
    red, green, blue = gradient(5, 5)
    fields |= {"src_width": 16, "src_height": 12, "transparent": red | green << 8 | blue << 16}
    d.add(bitmaps.TransparentBlt(**fields | {"x": d.u(8), "y": d.u(8), "width": d.u(48), "height": d.u(36)}, data=data))
    d.add(bitmaps.TransparentBlt(**fields | {"x": d.u(64), "y": d.u(60), "width": 16, "height": 12}, data=data))


def source_transforms(d):
    """BitBlt and StretchBlt records whose source DC had a world transform.

    The source rectangle is logical in the recorded source transform: scales
    and mirrors stretch it; a rotation or shear is expected to fail.
    """
    transfer_background(d)
    d.add(fixed.SetStretchBltMode(3))  # COLORONCOLOR
    fields, data = source_fields(bitmaps.BitBlt, SOURCE)
    blits = (
        # (x, y, width, height, src_x, src_y, (m11, m12, m21, m22, dx, dy))
        (4, 4, 32, 24, 0, 0, (0.5, 0, 0, 0.5, 0, 0)),
        (44, 4, 8, 6, 0, 0, (2, 0, 0, 2, 0, 0)),
        (60, 4, 10, 8, 0, 0, (1, 0, 0, 1, 4, 2)),
        (76, 4, 10, 8, 3, 1, (1, 0, 0, 1, 2, 1)),
        (92, 4, 16, 12, 0, 0, (-1, 0, 0, 1, 16, 0)),
        (4, 36, 16, 12, 0, 0, (1, 0, 0, -1, 0, 12)),
        (24, 36, 20, 8, 0, 0, (0.75, 0, 0, 1.5, 0, 0)),
        (48, 36, 13, 9, 1, 1, (1.2, 0, 0, 1.25, 0.5, 0.4)),
        (68, 36, 16, 12, 0, 0, (0.866, 0.5, -0.5, 0.866, 6, 0)),
        (88, 36, 16, 12, 0, 0, (1, 0, 0.5, 1, 0, 0)),
    )
    for x, y, width, height, src_x, src_y, xform in blits:
        place = {"x": d.u(x), "y": d.u(y), "width": d.u(width), "height": d.u(height), "src_x": src_x, "src_y": src_y}
        transform = dict(zip(bitmaps.SOURCE_XFORM, xform, strict=True))
        d.add(bitmaps.BitBlt(**fields | place | transform | {"rop": SRCCOPY}, data=data))
    fields, data = source_fields(bitmaps.StretchBlt, SOURCE)
    stretches = (
        # (x, y, width, height, src_x, src_y, src_width, src_height, transform)
        (4, 60, 48, 36, 0, 0, 16, 12, (0.5, 0, 0, 0.5, 0, 0)),
        (56, 60, 16, 12, 0, 0, 8, 6, (2, 0, 0, 2, 0, 0)),
        (76, 60, 24, 18, 2, 2, 12, 8, (1, 0, 0, 1, -1, -1)),
        (104, 60, 20, 16, 0, 0, 16, 12, (-1, 0, 0, -1, 16, 12)),
        (4, 100, 30, 20, 0, 0, 10, 10, (1.5, 0, 0, 1.2, 0, 0)),
        (40, 100, 24, 18, 0, 0, 16, 12, (0.866, 0.5, -0.5, 0.866, 6, 0)),
    )
    for x, y, width, height, src_x, src_y, src_width, src_height, xform in stretches:
        place = {"x": d.u(x), "y": d.u(y), "width": d.u(width), "height": d.u(height), "src_x": src_x, "src_y": src_y}
        place |= {"src_width": src_width, "src_height": src_height}
        transform = dict(zip(bitmaps.SOURCE_XFORM, xform, strict=True))
        d.add(bitmaps.StretchBlt(**fields | place | transform | {"rop": SRCCOPY}, data=data))
    # A transformed source with a ternary operation.
    place = {"x": d.u(70), "y": d.u(100), "width": d.u(32), "height": d.u(24), "rop": SRCINVERT}
    d.add(
        bitmaps.StretchBlt(
            **fields | place | {"src_m11": 0.5, "src_m22": 0.5, "src_width": 32, "src_height": 24}, data=data
        )
    )


def palette_dib(depth, width, height, indexes, sample):
    """A bottom-up DIB whose colour table is WORD logical palette indexes."""
    stride = ((width * depth + 31) // 32) * 4
    header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, depth, 0, stride * height, 0, 0, len(indexes), 0)
    rows = []
    for y in range(height - 1, -1, -1):
        value = 0
        for x in range(width):
            value |= sample(x, y) << (stride * 8 - depth * (x + 1))
        rows.append(value.to_bytes(stride, "big"))
    return header + struct.pack(f"<{len(indexes)}H", *indexes), b"".join(rows)


def palette_sources(d):
    """Transfers whose source colour table indexes the selected logical palette."""
    transfer_background(d)
    entries = ((255, 0, 0, 0), (0, 160, 0, 0), (0, 0, 255, 0), (255, 255, 0, 0), (128, 0, 128, 0))
    d.add(variable.CreatePalette(1, entries), fixed.SelectPalette(1), fixed.RealizePalette())
    sources = (
        palette_dib(8, 8, 6, (4, 3, 2, 1, 0, 9), lambda x, y: (x + y) % 6),
        palette_dib(4, 8, 6, (1, 2, 7, 300), lambda x, y: (x // 2 + y) % 4),
        palette_dib(1, 8, 6, (2, 3), lambda x, y: (x + y // 2) % 2),
        palette_dib(8, 8, 6, tuple(range(8)), lambda x, y: (x * 3 + y) % 8),
    )

    def transfers(top):
        for column, source in enumerate(sources):
            fields, data = source_fields(bitmaps.BitBlt, source)
            place = {"x": d.u(4 + 30 * column), "y": d.u(top), "width": 8, "height": 6, "usage": DIB_PAL_COLORS}
            d.add(bitmaps.BitBlt(**fields | place | {"rop": SRCCOPY}, data=data))
            fields, data = source_fields(bitmaps.StretchBlt, source)
            place |= {"y": d.u(top + 10), "width": d.u(24), "height": d.u(18), "src_width": 8, "src_height": 6}
            d.add(bitmaps.StretchBlt(**fields | place | {"rop": SRCCOPY}, data=data))

    transfers(4)
    d.add(fixed.SelectPalette(DEFAULT_PALETTE), fixed.RealizePalette())
    transfers(40)
    d.add(fixed.SelectPalette(1), variable.SetPaletteEntries(1, 0, ((0, 0, 0, 0), (255, 255, 255, 0))))
    transfers(76)


def blend_sources(d):
    """AlphaBlend, TransparentBlt, MaskBlt and PlgBlt with a scaled, a palette-indexed
    and a rotated source, one column each."""
    transfer_background(d)
    d.add(fixed.SetStretchBltMode(3))  # COLORONCOLOR
    scaled = {"src_m11": 0.5, "src_m22": 0.5}
    rotated = {"src_m11": 0.866, "src_m12": 0.5, "src_m21": -0.5, "src_m22": 0.866, "src_dx": 6.0}
    indexed = palette_dib(8, 16, 12, (4, 3, 2, 1, 0, 9), lambda x, y: (x // 2 + y // 2) % 6)
    columns = (({**scaled}, SOURCE, 32, 24), ({"usage": DIB_PAL_COLORS}, indexed, 16, 12), (rotated, SOURCE, 16, 12))
    red, green, blue = gradient(5, 5)
    for column, (change, source, src_width, src_height) in enumerate(columns):
        x = d.u(4 + 40 * column)
        size = {"width": d.u(32), "height": d.u(24), "src_width": src_width, "src_height": src_height}
        fields, data = source_fields(bitmaps.AlphaBlend, source)
        d.add(bitmaps.AlphaBlend(**fields | change | size | {"x": x, "y": d.u(4), "blend": 0x00C00000}, data=data))
        fields, data = source_fields(bitmaps.TransparentBlt, source)
        key = {"transparent": red | green << 8 | blue << 16 if source is SOURCE else 0x000080}
        d.add(bitmaps.TransparentBlt(**fields | change | size | key | {"x": x, "y": d.u(36)}, data=data))
        fields, data = source_fields(bitmaps.MaskBlt, (*source, *MASK))
        place = {"x": x, "y": d.u(68), "width": d.u(16), "height": d.u(12), "rop": 0xAACC0020}
        d.add(bitmaps.MaskBlt(**fields | change | place, data=data))
        fields, data = source_fields(bitmaps.PlgBlt, source)
        corners = {"x0": x, "y0": d.u(100), "x1": x + d.u(32), "y1": d.u(104), "x2": x + d.u(4), "y2": d.u(124)}
        d.add(
            bitmaps.PlgBlt(**fields | change | corners | {"src_width": src_width, "src_height": src_height}, data=data)
        )


def blends_of_nothing(d):
    """AlphaBlend whose source transform leaves no rows: first all of the bitmap, then from further right.

    One row for each header and kind of table: a BITMAPINFOHEADER and a BITMAPCOREHEADER with palette
    indexes, and the latter with colours. The last cell of a row blends the whole bitmap.
    """
    transfer_background(d)
    indexed, bits = palette_dib(1, 16, 12, (13, 16), lambda x, y: (x // 4 + y // 4) % 2)
    core = struct.pack("<IHHHH", 12, 16, 12, 1, 1)
    sources = (
        (DIB_PAL_COLORS, indexed),
        (DIB_PAL_COLORS, core + indexed[40:]),
        (DIB_RGB_COLORS, core + bytes((0, 0, 255, 255, 0, 0, 0, 0))),  # Two of padding: the blocks fill a record.
    )
    for row, (usage, info) in enumerate(sources):
        fields, data = source_fields(bitmaps.AlphaBlend, (info, bits))
        fields |= {"usage": usage, "width": 16, "height": 12, "src_width": 16, "src_height": 12, "blend": 0x00800000}
        for column, src_x in enumerate((0, 8, 16, 17, 600, None)):
            place = {"x": 4 + 20 * column, "y": 8 + 40 * row}
            place |= {} if src_x is None else {"src_x": src_x, "src_m22": 0.01}
            d.add(bitmaps.AlphaBlend(**fields | place, data=data))


def scan_bands(d):
    """SetDIBitsToDevice records carrying partial scan bands of a 16x12 DIB.

    Each record holds the full-height header and only its band's scan lines,
    as a band-by-band caller passes them.
    """
    transfer_background(d)
    stride = 16 * 3
    pixels = {y: b"".join(bytes(reversed(gradient(x, y))) for x in range(16)) for y in range(12)}
    bands = (
        # (x, y, src_x, src_y, src_width, src_height, start, count, top_down)
        (4, 4, 0, 0, 16, 12, 0, 4, False),
        (24, 4, 0, 0, 16, 12, 4, 4, False),
        (44, 4, 0, 0, 16, 12, 8, 8, False),
        (64, 4, 2, 3, 10, 6, 2, 5, False),
        (84, 4, 0, 0, 16, 12, 3, 20, False),
        (4, 40, 0, 0, 16, 12, 0, 4, True),
        (24, 40, 0, 0, 16, 12, 5, 4, True),
        (44, 40, 1, 2, 12, 8, 2, 6, True),
    )
    for x, y, src_x, src_y, src_width, src_height, start, count, top_down in bands:
        height = -12 if top_down else 12
        info = struct.pack("<IiiHHIIiiII", 40, 16, height, 1, 24, 0, 0, 0, 0, 0, 0)
        # Scan line n is row n from the top of a top-down DIB, else from the bottom.
        lines = range(start, min(start + count, 12))
        bits = b"".join(pixels[line if top_down else 11 - line] for line in lines)
        bits += bytes(stride * (count - len(lines)))
        offset = 8 + struct.calcsize("<" + bitmaps.SetDIBitsToDevice.wire_layout)
        placement = (d.u(x), d.u(y), src_x, src_y, src_width, src_height)
        blocks = (offset, len(info), offset + len(info), len(bits), 0, start, count)
        d.add(bitmaps.SetDIBitsToDevice(0, 0, 0, 0, *placement, *blocks, info + bits))


def scaled_scans(d):
    """SetDIBitsToDevice on scaled pages: the page places the bitmap, but only the frame scales it.

    Below them, a StretchDIBits without a bitmap draws what needs none.
    """
    transfer_background(d)
    d.brush(BS_HATCHED, 0x0000C0, HS_DIAGCROSS)
    info = struct.pack("<IiiHHIIiiII", 40, 16, 12, 1, 24, 0, 0, 0, 0, 0, 0)
    bits = b"".join(bytes(reversed(gradient(x, 11 - y))) for y in range(12) for x in range(16))
    offset = 8 + struct.calcsize("<" + bitmaps.SetDIBitsToDevice.wire_layout)

    def scans(x, y, start=0, count=12):
        band = bits[start * 48 : (start + count) * 48]
        blocks = (offset, len(info), offset + len(info), len(band), 0, start, count)
        d.add(bitmaps.SetDIBitsToDevice(0, 0, 0, 0, x, y, 0, 0, 16, 12, *blocks, info + band))

    identity = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    pages = (
        ((1, 1), identity),
        ((3, 2), identity),
        ((1, 3), (0.5, 0.0, 0.0, 1.5, 2.0, 1.0)),
        ((-2, -1), (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)),
        ((1, 1), (0.8, 0.6, -0.6, 0.8, 0.0, 0.0)),
    )
    d.add(fixed.SetMapMode(8), fixed.SetWindowExtEx(2, 2))
    for index, (page, world) in enumerate(pages):
        d.add(fixed.SetViewportExtEx(*page), fixed.SetViewportOrgEx(d.u(10 + 24 * index), d.u(8)))
        d.add(fixed.SetWorldTransform(*world))
        scans(3, 5)
        scans(3, 5 + d.u(60) * (1 if page[1] > 0 else -1), 4, 5)
        # Drawing goes on under the page's own transform.
        d.add(fixed.Rectangle(0, 0, 5, 5))
    d.add(fixed.SetWorldTransform(*identity), fixed.SetMapMode(1), fixed.SetViewportOrgEx(0, 0))
    for index, rop in enumerate((0x00F00021, 0x005A0049, 0x00550009, 0x00CC0020, 0x00000042)):
        box = (d.u(6 + 24 * index), d.u(100), 0, 0, 16, 12)
        d.add(bitmaps.StretchDIBits(0, 0, 0, 0, *box, 0, 0, 0, 0, 0, rop, d.u(20), d.u(20), b""))


def clockwise_dashes(d):
    """Dashes around ellipses and rounded rectangles in both directions, on mirrored pages, and with flat corners."""

    def wide(slot):
        style = PS_GEOMETRIC | PS_DASH | PS_ENDCAP_FLAT
        return bitmaps.ExtCreatePen(slot, 0, 0, 0, 0, style, d.u(3), BS_SOLID, 0x008000, 0)

    d.add(fixed.SetBkMode(TRANSPARENT), fixed.SetMapMode(8), fixed.SetWindowExtEx(1, 1))
    for index, (across, down) in enumerate(((1, 1), (-1, 1), (1, -1), (-1, -1))):
        d.add(fixed.SetViewportExtEx(across, down))
        for row, direction in enumerate((AD_CLOCKWISE, 1)):
            x, y = 32 * index + (32 if across < 0 else 0), 64 * row + (64 if down < 0 else 0)
            d.add(fixed.SetViewportOrgEx(d.u(x), d.u(y)), fixed.SetArcDirection(direction))
            d.pen(PS_DASH, 1, 0x000080)
            d.add(fixed.Ellipse(*d.rect(2, 2, 30, 15)))
            d.add(fixed.RoundRect(*d.rect(2, 17, 30, 31), d.u(12), d.u(9)))
            d.pen(PS_DOT, 1, 0x800000)
            d.add(fixed.RoundRect(*d.rect(2, 33, 30, 44), 0, d.u(8)))
            d.select(wide)
            d.add(fixed.RoundRect(*d.rect(4, 48, 28, 61), d.u(12), d.u(9)))


def offset_ties(d):
    """OffsetClipRgn offsets that scale to exact half pixels, one cell each.

    A clip rectangle is set and offset under a scaling world transform, then
    a cell-sized rectangle is filled through it under the identity.
    """
    d.pen(PS_NULL, 0, 0)
    d.brush(BS_SOLID, 0x2060C0)
    cases = (
        # (m11, m22, offset x, offset y)
        (0.5, 0.5, 1, 1),
        (0.5, 0.5, -1, -1),
        (0.5, 0.5, 3, -3),
        (0.5, 0.5, 5, 7),
        (2.5, 1.5, 1, 1),
        (2.5, 1.5, -1, -1),
        (2.5, 1.5, 3, 3),
        (-0.5, 0.5, 1, 1),
        (1.5, -2.5, -1, 3),
        (1.25, 0.75, 2, -2),
        (0.25, 0.25, 2, 6),
        (0.25, 0.25, -2, -6),
    )
    for index, (m11, m22, offset_x, offset_y) in enumerate(cases):
        left, top = 4 + 31 * (index % 4), 4 + 40 * (index // 4)
        # The clip covers device (left + 6, top + 6) to (left + 18, top + 22).
        corners = [((left + 6 + dx) / m11, (top + 6 + dy) / m22) for dx, dy in ((0, 0), (12, 16))]
        (x0, y0), (x1, y1) = (tuple(round(value) for value in corner) for corner in corners)
        d.add(fixed.SaveDC(), fixed.SetWorldTransform(m11, 0.0, 0.0, m22, 0.0, 0.0))
        d.add(fixed.IntersectClipRect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))
        d.add(fixed.OffsetClipRgn(offset_x, offset_y))
        d.add(fixed.SetWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0))
        d.add(fixed.Rectangle(left, top, left + 30, top + 36), fixed.RestoreDC(-1))


def top_down_dib(width, height, colour):
    """A top-down 24-bit DIB split into (BitmapInfo, bits)."""
    stride = (width * 3 + 3) & ~3
    header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 24, 0, stride * height, 0, 0, 0, 0)
    rows = (b"".join(bytes(reversed(colour(x, y))) for x in range(width)) for y in range(height))
    return header, b"".join(row + bytes(stride - len(row)) for row in rows)


def hues(x, y):
    """Many distinct colours, so HALFTONE filters rather than replicates."""
    return (x * 37 + y * 11) % 256, (x * 13 + y * 41) % 256, (x * 23 + y * 29 + 90) % 256


def color_engine(orientation, transfers):
    """HALFTONE StretchDIBits through the colour engine (colourfulness, tint, illuminant)."""
    dib = top_down_dib if orientation == "top-down" else rgb_dib

    def draw(d):
        d.add(fixed.SetStretchBltMode(HALFTONE))
        for adjustment, clip, (x, y, width, height), (src_x, src_y, src_width, src_height), source in transfers:
            colorfulness, tint, illuminant = adjustment
            d.add(
                fixed.SaveDC(),
                fixed.SetColorAdjustment(24, 0, illuminant, 10000, 10000, 10000, 0, 10000, 0, 0, colorfulness, tint),
            )
            if clip:
                d.add(fixed.IntersectClipRect(*clip))
            info, bits = dib(*source)
            offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
            placement = (x, y, src_x, src_y, src_width, src_height, offset, len(info), offset + len(info), len(bits))
            d.add(bitmaps.StretchDIBits(0, 0, 0, 0, *placement, 0, SRCCOPY, width, height, info + bits))
            d.add(fixed.RestoreDC(-1))

    return draw


SMALL, WIDE = (16, 12, gradient), (50, 50, hues)
ENGINE_REPLICATED = (
    ((60, 0, 0), None, (2, 2, 64, 48), (0, 0, 16, 12), SMALL),
    ((0, -40, 0), None, (66, 2, 48, 36), (0, 0, 16, 12), SMALL),
    ((0, 0, 1), None, (2, 52, 64, 48), (3, 2, 10, 8), SMALL),
    ((30, 20, 8), (70, 60, 110, 110), (66, 52, 60, 72), (0, 0, 10, 12), SMALL),
)
ENGINE_FILTERED = (((40, -30, 0), None, (1, 1, 125, 125), (0, 0, 50, 50), WIDE),)
ENGINE_OFFSET = (((40, -30, 0), (10, 10, 110, 118), (0, 0, 120, 120), (5, 4, 40, 40), WIDE),)
ENGINE_REDUCED = (
    ((50, 0, 0), None, (4, 4, 30, 30), (0, 0, 50, 50), WIDE),
    ((0, 30, 2), None, (40, 4, 41, 36), (0, 0, 50, 50), WIDE),
)
ENGINE_LARGE = (((-50, 60, 0), None, (2, 2, 120, 108), (0, 0, 16, 12), (16, 12, hues)),)


def gradients(d):
    vertices = ((d.u(4), d.u(4), 0xFF00, 0, 0, 0), (d.u(60), d.u(40), 0, 0, 0xFF00, 0))
    d.add(variable.GradientFill((0, 0, 0, 0), 0, vertices, ((0, 1),)))
    vertices = ((d.u(68), d.u(4), 0xFF00, 0xFF00, 0, 0), (d.u(124), d.u(40), 0, 0x8000, 0xFF00, 0))
    d.add(variable.GradientFill((0, 0, 0, 0), 1, vertices, ((0, 1),)))
    corners = ((4, 124), (64, 50), (124, 124), (64, 90))
    colours = ((0xFF00, 0, 0), (0, 0xFF00, 0), (0, 0, 0xFF00), (0xFF00, 0xFF00, 0xFF00))
    vertices = tuple((d.u(x), d.u(y), *colour, 0) for (x, y), colour in zip(corners, colours, strict=True))
    d.add(variable.GradientFill((0, 0, 0, 0), 2, vertices, ((0, 1, 3), (1, 2, 3))))


def gradient_edges(d):
    """GradientFill edge conditions: flat edges, clamped channels, tiny and huge shapes."""

    def triangle(points, colours):
        vertices = tuple((x, y, *colour, 0) for (x, y), colour in zip(points, colours, strict=True))
        d.add(variable.GradientFill((0, 0, 0, 0), 2, vertices, ((0, 1, 2),)))

    odd = ((0x1234, 0xFEDC, 0x0F0F), (0xF0F0, 0x2468, 0x8642), (0x7777, 0x0101, 0xFF00))
    triangle(((4, 4), (60, 4), (30, 40)), odd)  # flat top
    triangle(((70, 4), (100, 40), (66, 40)), odd)  # flat bottom
    triangle(((4, 46), (60, 50), (20, 80)), ((0xFFFF, 0, 0xFF80), (0, 0xFFFF, 0x80), (0xFF01, 0xFFFF, 0)))
    triangle(((110, 46), (112, 47), (111, 50)), odd)
    triangle(((115, 46), (125, 46), (120, 46)), odd)  # degenerate
    vertices = ((66, 46, 0xFFFF, 0x1234, 0x0001, 0), (124, 60, 0x0101, 0xFEFE, 0xFFFF, 0))
    d.add(variable.GradientFill((0, 0, 0, 0), 0, vertices, ((0, 1),)))
    vertices = ((66, 62, 0x1357, 0xFFFF, 0x2468, 0), (124, 86, 0xFFFF, 0x0102, 0x9ABC, 0))
    d.add(fixed.SaveDC(), fixed.IntersectClipRect(70, 64, 120, 84))
    d.add(variable.GradientFill((0, 0, 0, 0), 1, vertices, ((0, 1),)), fixed.RestoreDC(-1))
    triangle(
        ((-20000, 90), (30000, 100), (64, 30000)), ((0xFF00, 0, 0x1000), (0, 0xFF00, 0x8000), (0x4000, 0x4000, 0xFF00))
    )


def rotated_frames(d):
    """FrameRgn under rotating, shearing and general world transforms."""
    d.add(
        fixed.CreateBrushIndirect(1, BS_SOLID, 0xA00000, 0),
        fixed.CreateBrushIndirect(2, BS_HATCHED, 0x0060C0, HS_DIAGCROSS),
    )
    shapes = (
        [(0, 0, 30, 20)],
        [(0, 0, 14, 10), (0, 10, 34, 22)],
        [(0, 0, 30, 6), (0, 6, 8, 18), (22, 6, 30, 18), (0, 18, 30, 24)],
    )
    cases = (
        ((0.9063, 0.4226, -0.4226, 0.9063, 18.0, 2.0), 0, 1, (1, 1)),
        ((0.9063, 0.4226, -0.4226, 0.9063, 70.0, 2.0), 1, 2, (3, 2)),
        ((1.0, 0.0, 0.5, 1.0, 4.0, 46.0), 2, 1, (2, 5)),
        ((0.9, 0.35, -0.2, 1.1, 70.0, 44.0), 1, 1, (4, 4)),
        ((0.7071, -0.7071, 0.7071, 0.7071, 10.0, 104.0), 2, 2, (6, 3)),
        ((1.2, 0.3, 0.1, 0.8, 70.0, 88.0), 0, 1, (2, 7)),
    )
    d.add(fixed.SetMiterLimit(2))
    for index, (transform, shape, brush, (width, height)) in enumerate(cases):
        if index == 3:
            d.add(fixed.SetMiterLimit(10))
        region = region_data(list(shape_rects for shape_rects in shapes[shape]))
        d.add(fixed.SetWorldTransform(*transform))
        d.add(variable.FrameRgn(bounds=(0, 0, 0, 0), brush=brush, width=width, height=height, region=region))
    d.add(fixed.SetWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0))


def palettes(d):
    entries = ((255, 0, 0, 0), (0, 160, 0, 0), (0, 0, 255, 0), (255, 255, 0, 0))
    d.add(variable.CreatePalette(1, entries), fixed.SelectPalette(1), fixed.RealizePalette())
    for index in range(4):
        d.brush(BS_SOLID, 0x01000000 | index)
        d.add(fixed.Rectangle(*d.rect(4 + 30 * index, 4, 30 + 30 * index, 30)))
    d.add(variable.SetPaletteEntries(1, 1, ((128, 0, 128, 0),)), fixed.ResizePalette(1, 6), fixed.RealizePalette())
    d.brush(BS_SOLID, 0x01000001)
    d.add(fixed.Rectangle(*d.rect(4, 36, 30, 62)))
    # A 2x2 8-bit DIB whose two colour-table entries are logical palette indexes.
    info = struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 8, 0, 8, 0, 0, 2, 0)
    indexes = struct.pack("<2H", 2, 3)
    bits = bytes((0, 1, 0, 0, 1, 0, 0, 0))
    offset = 8 + struct.calcsize("<" + bitmaps.CreateDIBPatternBrushPt.wire_layout)
    full = info + indexes
    d.select(
        lambda slot: bitmaps.CreateDIBPatternBrushPt(
            slot, DIB_PAL_COLORS, offset, len(full), offset + len(full), len(bits), full + bits
        )
    )
    d.add(fixed.Rectangle(*d.rect(36, 36, 90, 62)))
    d.add(fixed.SelectPalette(DEFAULT_PALETTE), fixed.RealizePalette())
    d.brush(BS_SOLID, 0x01000002)
    d.add(fixed.Rectangle(*d.rect(4, 70, 60, 120)))
    d.add(variable.Eof(((0, 0, 0, 0), (255, 255, 255, 0))))


def flood_fills(d):
    d.pen(PS_SOLID, 0, 0x000000)
    d.add(fixed.Ellipse(*d.rect(8, 8, 120, 120)), fixed.Rectangle(*d.rect(40, 40, 88, 88)))
    d.brush(BS_SOLID, 0x00C0FF)
    d.add(fixed.ExtFloodFill(d.u(20), d.u(64), 0x000000, 0))
    d.brush(BS_HATCHED, 0xC00000, HS_DIAGCROSS)
    d.add(fixed.ExtFloodFill(d.u(64), d.u(64), 0xFFFFFF, 1))


def layout(d):
    d.add(fixed.SetLayout(1))
    d.brush(BS_SOLID, 0x00C000)
    d.add(fixed.Rectangle(*d.rect(4, 4, 50, 40)), fixed.Ellipse(*d.rect(60, 10, 120, 50)))
    d.add(fixed.Arc(*d.rect(4, 60, 60, 120), *d.rect(60, 90, 4, 60)), fixed.LineTo(d.u(120), d.u(124)))


def rotation(d):
    angle = math.radians(25)
    cos, sin = math.cos(angle), math.sin(angle)
    d.add(fixed.SetWorldTransform(cos, sin, -sin, cos, d.u(40), d.u(-10)))
    d.pen(PS_SOLID, d.u(3), 0x000080)
    d.brush(BS_HATCHED, 0x008000, HS_DIAGCROSS)
    d.add(fixed.Rectangle(*d.rect(10, 10, 60, 40)), fixed.Ellipse(*d.rect(10, 50, 60, 80)))
    d.add(
        fixed.Pie(*d.rect(64, 10, 100, 46), *d.rect(100, 28, 64, 10)), fixed.RoundRect(*d.rect(64, 50, 100, 80), 10, 10)
    )
    d.pen(PS_SOLID, 0, 0xC00000)
    d.add(fixed.MoveToEx(d.u(0), d.u(90)), fixed.LineTo(d.u(90), d.u(90)))
    d.add(fixed.ModifyWorldTransform(1.0, 0.0, 0.4, 1.0, 0.0, 0.0, 2))
    info, bits = rgb_dib(16, 12, gradient)
    offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
    d.add(
        bitmaps.StretchDIBits(
            0,
            0,
            0,
            0,
            d.u(10),
            d.u(96),
            0,
            0,
            16,
            12,
            offset,
            len(info),
            offset + len(info),
            len(bits),
            0,
            SRCCOPY,
            d.u(40),
            d.u(24),
            info + bits,
        )
    )


def save_levels(d):
    d.brush(BS_SOLID, 0xFF0000)
    d.add(fixed.SaveDC())
    d.brush(BS_SOLID, 0x00FF00)
    d.add(fixed.SaveDC())
    d.brush(BS_SOLID, 0x0000FF)
    d.add(fixed.SaveDC(), fixed.Rectangle(*d.rect(4, 4, 40, 40)))
    d.add(fixed.RestoreDC(2), fixed.Rectangle(*d.rect(44, 4, 80, 40)))
    d.add(fixed.RestoreDC(1), fixed.Rectangle(*d.rect(84, 4, 120, 40)))
    d.add(fixed.RestoreDC(5), fixed.RestoreDC(0), fixed.Rectangle(*d.rect(4, 44, 40, 80)))
    d.add(fixed.SaveDC(), fixed.SetMapMode(8), fixed.SetWindowExtEx(2, 2), fixed.SetViewportExtEx(1, 1))
    d.add(fixed.RestoreDC(-1), fixed.Rectangle(*d.rect(44, 44, 80, 80)))


def text_metric_pages(d):
    """GM_ADVANCED text on the pages in metric units, which run upward: plain, aligned, turned and under transforms."""
    d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE))
    # A map mode, its units to a pixel roughly, and a world transform.
    pages = (
        (2, 2.6, None),
        (3, 26, None),
        (4, 1.04, None),
        (6, 15, None),
        (2, 2.6, (1.0, 0.0, 0.0, -1.0)),
        (2, 2.6, (-1.0, 0.0, 0.0, 1.0)),
        (3, 26, (0.866, 0.5, -0.5, 0.866)),
    )
    styles = (
        dict(alignment=0),
        dict(alignment=0x18, underline=1),
        dict(alignment=0, escapement=300, orientation=300),
        dict(alignment=8, escapement=900, orientation=900),
    )
    for column, (mode, unit, world) in enumerate(pages):
        d.add(fixed.SaveDC(), fixed.SetMapMode(mode))
        for row, style in enumerate(styles):
            fields = dict(style)
            d.add(fixed.SetTextAlign(fields.pop("alignment")))
            text_font(d, -round(8 * unit), **fields)
            d.add(fixed.SetViewportOrgEx(18 * column + 4, 32 * row + 14))
            if world:
                d.add(fixed.SetWorldTransform(*world, 0.0, 0.0))
            d.add(ext_text_w(d, 0, 0, "AB", mode=2, scales=(0.0, 0.0)))
        d.add(fixed.RestoreDC(-1))


def angle_arc_mirrored(d):
    """AngleArc sweeping both ways, thin at 1:1 and wide on a larger page: upright, leftward, upward and both."""
    d.add(fixed.SetMapMode(8), fixed.SetViewportExtEx(100, 100))
    for row, (sweep, width, extent) in enumerate(((200.0, 1, 100), (-200.0, 1, 100), (200.0, 4, 80), (-200.0, 4, 80))):
        d.pen(PS_SOLID, width, 0x800000)
        for column, (x, y) in enumerate(((1, 1), (-1, 1), (1, -1), (-1, -1))):
            left, top = 32 * column + (1 if x > 0 else 30), 32 * row + (1 if y > 0 else 30)
            d.add(fixed.SetWindowExtEx(x * extent, y * extent), fixed.SetViewportOrgEx(left, top))
            d.add(fixed.MoveToEx(2, 20), fixed.AngleArc(12, 10, 7, 30.0, sweep), fixed.LineTo(20, 21))


def after_arc(d):
    """What draws on from the end of an arc, between pixels, where a unit is a pixel. The dashes' gaps are filled in."""

    def ext_pen(style, width):
        d.select(lambda slot: bitmaps.ExtCreatePen(slot, 0, 0, 0, 0, style, width, 0, 0x000080, 0))

    d.add(fixed.SetMapMode(8), fixed.SetWindowExtEx(1, 1), fixed.SetViewportExtEx(1, 1))
    d.add(fixed.SetBkColor(0x000080), fixed.SetBkMode(OPAQUE))
    line = fixed.LineTo(28, 19)
    solid, dashed = (lambda: d.pen(PS_SOLID, 1, 0x000080)), (lambda: d.pen(PS_DASH, 1, 0x000080))
    cells = (
        (solid, line),
        (dashed, line),
        (lambda: ext_pen(0, 1), line),
        (lambda: ext_pen(PS_GEOMETRIC, 1), line),
        (lambda: d.pen(PS_SOLID, 3, 0x000080), line),
        (solid, variable.PolylineTo((0, 0, 0, 0), ((28, 19), (20, 27)))),
        (solid, variable.PolyBezierTo((0, 0, 0, 0), ((28, 19), (28, 27), (14, 27)))),
        (solid, fixed.ArcTo(16, 14, 29, 27, 29, 18, 16, 24)),
    )
    for index, (pen, call) in enumerate(cells):
        pen()
        for turn, arc in enumerate((fixed.AngleArc(12, 10, 7, 30.0, 200.0), fixed.ArcTo(4, 3, 20, 17, 16, 3, 5, 18))):
            d.add(fixed.SetViewportOrgEx(32 * (index % 4), 32 * (index // 4 * 2 + turn)))
            d.add(fixed.MoveToEx(2, 20), arc, call)


def dashes_carry_on(d):
    """Which calls carry a dashed one-pixel pen's style on from the last line, and which start it again."""

    def ext_pen(style, *entries):
        return lambda: d.select(lambda slot: bitmaps.ExtCreatePen(slot, 0, 0, 0, 0, style, 1, 0, 0x000080, 0, entries))

    def line(x, y):
        return lambda: d.add(fixed.LineTo(x, y))

    def add(*records):
        return lambda: d.add(*records)

    def other_pen():
        d.add(fixed.SelectObject(STOCK | 7))

    def back():
        d.add(fixed.SelectObject(d.slot))

    zigzag = line(13, 22), line(20, 5), line(28, 24)
    dashed, dotted = (lambda: d.pen(PS_DASH, 1, 0x000080)), (lambda: d.pen(PS_DOT, 1, 0x000080))
    box = (0, 0, 0, 0)
    origin = object()
    cells = (
        (dashed, *zigzag),
        (dashed, add(fixed.AngleArc(12, 13, 9, 30.0, 200.0)), line(28, 19), line(20, 28)),
        (dashed, add(fixed.ArcTo(4, 3, 24, 17, 20, 3, 5, 18)), line(28, 19), line(20, 28)),
        (
            dashed,
            line(9, 20),
            add(variable.PolylineTo(box, ((14, 6), (17, 17)))),
            add(variable.PolyBezierTo(box, ((22, 30), (30, 20), (24, 4)))),
            line(29, 21),
        ),
        (dashed, line(13, 22), add(fixed.MoveToEx(13, 22)), line(20, 5), line(28, 24)),
        (dashed, line(13, 22), other_pen, back, line(20, 5), line(28, 24)),
        (dashed, line(13, 22), other_pen, line(20, 5), back, line(28, 24)),
        (dashed, line(13, 22), add(variable.Polyline(box, ((4, 28), (17, 28)))), line(20, 5), line(28, 24)),
        (dashed, line(13, 22), add(fixed.Rectangle(3, 24, 14, 30)), line(20, 5), line(28, 24)),
        (dashed, line(13, 22), origin, line(20, 5), line(28, 24)),
        (dashed, line(13, 22), add(fixed.SaveDC()), line(20, 5), add(fixed.RestoreDC(-1)), line(28, 24)),
        (
            dashed,
            line(13, 22),
            add(variable.PolyDraw(box, ((20, 5), (24, 13), (6, 28), (17, 28)), bytes((2, 2, 6, 2)))),
            line(28, 24),
        ),
        (
            dashed,
            line(13, 22),
            add(fixed.BeginPath(), fixed.LineTo(20, 5), fixed.LineTo(24, 13), fixed.EndPath()),
            add(fixed.StrokePath(0, 0, 0, 0)),
            line(28, 24),
        ),
        (ext_pen(PS_USERSTYLE, 7, 3, 2, 3), *zigzag),
        (ext_pen(PS_ALTERNATE), *zigzag),
        (lambda: (dotted(), d.add(fixed.SetBkMode(OPAQUE))), *zigzag),
    )
    d.add(fixed.SetMapMode(8), fixed.SetWindowExtEx(1, 1), fixed.SetViewportExtEx(1, 1))
    d.add(fixed.SetBkMode(TRANSPARENT), fixed.SetBkColor(0x80E0FF))
    for index, (pen, *steps) in enumerate(cells):
        place = fixed.SetViewportOrgEx(32 * (index % 4), 32 * (index // 4))
        d.add(place)
        pen()
        d.add(fixed.MoveToEx(3, 4))
        for step in steps:
            d.add(place) if step is origin else step()


def dashes_start_again(d):
    """Which mapping records start a dashed pen's style again: those by which playback sets the transform."""
    cases = (
        (),
        (fixed.SetWindowOrgEx(0, 0),),
        (fixed.SetWindowExtEx(2, 2),),
        (fixed.SetWindowExtEx(0, 2),),
        (fixed.SetViewportExtEx(0, 2),),
        (fixed.SetMapMode(8),),
        (fixed.SetMapMode(1), fixed.SetMapMode(1)),
        (fixed.ScaleWindowExtEx(1, 1, 1, 1),),
        (fixed.ScaleWindowExtEx(1, 0, 1, 1),),
        (fixed.SetLayout(0),),
        (fixed.ModifyWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 2),),
        (fixed.ModifyWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 9),),
        (fixed.SetWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0),),
        (fixed.SetBkMode(TRANSPARENT), fixed.SetROP2(13), fixed.SetTextColor(0)),
        (fixed.SetMapMode(1), fixed.SetWindowExtEx(3, 3)),
        (fixed.IntersectClipRect(0, 0, 64, 64),),
    )
    d.add(fixed.SetBkMode(TRANSPARENT))
    d.pen(PS_DASH, 1, 0x000080)
    for index, records in enumerate(cases):
        d.add(fixed.SaveDC(), fixed.SetMapMode(8), fixed.SetWindowExtEx(2, 2), fixed.SetViewportExtEx(2, 2))
        d.add(fixed.SetViewportOrgEx(32 * (index % 4), 32 * (index // 4)))
        d.add(fixed.MoveToEx(3, 4), fixed.LineTo(13, 22), *records)
        d.add(fixed.LineTo(20, 5), fixed.LineTo(28, 24), fixed.RestoreDC(-1))


def lines_from_the_start(d):
    """Lines from the current position that no record has set, once the page has moved or turned."""
    box = (0, 0, 0, 0)
    d.pen(PS_SOLID, 1, 0x000080)
    cells = (
        (fixed.SetViewportOrgEx(10, 6), fixed.ArcTo(8, 6, 40, 30, 40, 18, 8, 18)),
        (fixed.SetWindowOrgEx(-70, -8), variable.PolyBezierTo(box, ((30, 2), (2, 40), (44, 44)))),
        (fixed.SetWorldTransform(0.866, 0.5, -0.5, 0.866, 30.0, 70.0), fixed.ArcTo(8, 6, 40, 30, 40, 18, 8, 18)),
        (fixed.SetWorldTransform(1.5, 0.0, 0.0, 1.2, 74.0, 68.0), variable.PolylineTo(box, ((30, 10), (8, 40)))),
    )
    for records in cells:
        d.add(fixed.SaveDC(), *records, fixed.RestoreDC(-1))


def lines_after_arcs(d):
    """Lines from the end of an arc that isn't seen, once the page or the world has changed.

    GDI takes the sixteenths of a pixel that the arc ended at for whole ones, so arcs that end near the corner put
    the starts of the lines all over the picture.
    """
    page = fixed.SetMapMode(8), fixed.SetWindowExtEx(100, 100), fixed.SetViewportExtEx(150, 125)

    def world(*matrix):
        return fixed.SetWorldTransform(*map(float, matrix))

    def arc(x, y):
        return fixed.ArcTo(x - 6, y - 4, x, y + 4, x - 3, y - 9, x + 9, y)

    def angle_arc(x, y):
        return fixed.AngleArc(x - 5, y, 5, 90.0, -90.0)

    text_font(d, 12)
    spaces = fixed.SetTextAlign(1), fixed.SetBkMode(TRANSPARENT), ext_text_w(d, 0, 0, "  ", advances=(1, 2), mode=2)
    cells = (
        ((), arc(1, 1), (fixed.SetWindowOrgEx(4, -6),), (30, 4)),
        ((), arc(3, 1), (fixed.SetViewportOrgEx(-5, 4),), (62, 2)),
        ((), arc(5, 1), (world(1, 0, 0, 1, -3, 8),), (93, 2)),
        ((), arc(6, -3), (world(0.866, 0.5, -0.5, 0.866, 0, 10),), (110, -40)),
        ((), arc(1, 3), (fixed.SetMapMode(8),), (28, 34)),
        ((), arc(8, -8), (fixed.SetMapMode(2),), (170, -90)),
        ((), arc(5, 3), (fixed.SetWindowOrgEx(0, 0),), (93, 34)),
        (page, arc(6, 3), (fixed.SetViewportExtEx(120, 60),), (105, 72)),
        (page, arc(1, 5), (fixed.ScaleWindowExtEx(3, 2, 3, 2),), (28, 66)),
        ((), angle_arc(3, 5), (world(1, 0, 0, 1, 6, 3),), (52, 62)),
        ((), angle_arc(5, 5), (fixed.SetWindowOrgEx(0, 9),), (93, 75)),
        # Text goes on from the arc, and is where the line starts.
        ((), arc(7, 5), (*spaces, world(1, 0, 0, 1, 2, 7)), (124, 60)),
        # The first change is used by a shape, the second by the line.
        ((world(0.5, 0, 0, 0.5, 0, 0),), arc(3, 14), (world(1, 0, 0, 1, 3, 4),), (30, 100)),
        ((), arc(3, 7), (fixed.Rectangle(-9, -9, -5, -5), world(1, 0, 0, 1, 0, 0), world(1, 0, 0, 1, 5, 0)), (58, 98)),
        ((), arc(5, 7), (fixed.SaveDC(), world(1, 0, 0, 1, 5, 0), fixed.RestoreDC(-1)), (93, 98)),
        ((fixed.SetWindowOrgEx(0, 3),), arc(7, 10), (fixed.SetPixelV(-9, -9, 0), world(1, 0, 0, 1, 0, 2)), (124, 98)),
    )
    for index, (before, leave, change, end) in enumerate(cells):
        d.add(fixed.SaveDC(), *before, fixed.SelectObject(STOCK | 8), leave, *change)
        d.pen(PS_SOLID, 1, (0x000080, 0x800000, 0x008000, 0x800080)[index % 4])
        d.add(fixed.LineTo(*end), fixed.RestoreDC(-1))


def postscript_cells(d):
    """Papers of fonts with PostScript outlines, whose ems are no whole number of pixels, along sheared and turned axes."""
    sheared, leaning, turned, back = (
        (1.1, 0.2, -0.1, 1.05),
        (1.0, 0.0, 0.3, 1.03),
        (0.95, 0.4, -0.4, 0.95),
        (1.0, -0.2, 0.2, 0.97),
    )
    faces = "Pillow WMF CFF", "Pillow WMF Curved", "@Pillow WMF Vertical Back"
    d.add(fixed.SetBkMode(OPAQUE))
    for number, (matrix, face) in enumerate(itertools.product((sheared, leaning, turned, back), faces)):
        for half in range(2):
            column, row = number % 6, 2 * (number // 6) + half
            height = 11 + (5 * number + 7 * half) % 13
            d.add(fixed.SetWorldTransform(*matrix, float(d.u(6 + 21 * column)), float(d.u(6 + 32 * row))))
            d.add(fixed.SetBkColor((0xF0D0A0, 0xA0E0C0)[(column + row) % 2]))
            text_font(d, d.u(height), face)
            d.add(fixed.SetTextAlign((0, 24, 8)[(number + half) % 3]))
            x, y = 0, (0, 14, 18)[(number + half) % 3]
            d.add(ext_text_w(d, d.u(x), d.u(y), "A", mode=2))
    d.add(fixed.SetTextAlign(0))


def postscript_hints(d):
    """Letters with PostScript outlines and hints of all kinds, smoothed or not, upright, sheared, on their side, slanted and
    bold."""
    every, level = "omEsgdtzwx", (1.0, 0.0, 0.0, 1.0)
    lean, climb = (1.0, 0.0, 0.3, 1.0), (1.0, 0.2, 0.0, 1.0)
    side_lean, side_climb = (0.0, 1.0, -1.0, 0.3), (0.2, 1.0, -1.0, 0.0)
    cells = (
        (0, 0, 9, 3, every, level, {}),
        (65, 0, 8, 4, every, level, {}),
        (0, 11, 11, 3, every, level, {}),
        (79, 11, 10, 4, every[:6], level, {}),
        (0, 24, 13, 3, every, level, {}),
        (92, 24, 12, 4, every[6:], level, {}),
        (0, 39, 15, 3, every, level, {}),
        (106, 39, 14, 4, "sg", level, {}),
        (0, 56, 17, 4, every, level, {}),
        (0, 74, 21, 3, "omEsgdtz", level, {}),
        (0, 96, 16, 3, "mEs", lean, {}),
        (38, 96, 19, 4, "Es", lean, {}),
        (68, 90, 18, 3, "omE", climb, {}),
        (108, 94, 22, 4, "x", climb, {}),
        (128, 59, 9, 3, "mEo", side_lean, {}),
        (125, 82, 9, 4, "Em", side_climb, {}),
        (2, 112, 14, 3, "ogdm", level, {"italic": 1}),
        (44, 113, 13, 4, "mEtw", level, {"weight": 700}),
        (84, 113, 12, 3, "mEtwx", level, {"weight": 700}),
    )
    d.add(fixed.SetBkMode(1))
    for x, y, em, quality, letters, matrix, style in cells:
        d.add(fixed.SetWorldTransform(*matrix, float(d.u(x)), float(d.u(y))))
        text_font(d, -d.u(em), "Pillow WMF Hinted", quality=quality, **style)
        d.add(ext_text_w(d, 0, 0, letters, mode=2))


def postscript_strokes(d):
    """Letters of many strokes in a font that says it is for Japanese, smoothed or not, sheared, on their side, slanted
    and bold."""
    every, level = "abcdefghij", (1.0, 0.0, 0.0, 1.0)
    cells = (
        (0, 0, 12, 3, every, level, {}),
        (87, 0, 9, 3, "abcdeg", level, {}),
        (0, 14, 13, 4, every[:9], level, {}),
        (87, 13, 10, 4, "abdghi", level, {}),
        (0, 29, 16, 3, every, level, {}),
        (0, 48, 17, 4, "abcdeghj", level, {}),
        (0, 68, 20, 3, "abcdghj", level, {}),
        (0, 91, 14, 3, "abcdef", (1.0, 0.0, 0.3, 1.0), {}),
        (66, 91, 15, 4, "acdg", (1.0, 0.2, 0.0, 1.0), {}),
        (128, 31, 11, 3, "abcd", (0.0, 1.0, -1.0, 0.0), {}),
        (2, 110, 15, 3, "abcg", level, {"italic": 1}),
        (52, 110, 15, 4, "acdgh", level, {"weight": 700}),
        (110, 110, 8, 3, "ab", level, {}),
    )
    _hinted_cells(d, "Pillow WMF Strokes", cells)


def postscript_counters(d):
    """Tips within thin stems that a counter mask spaces, or not, unsmoothed, in ClearType, turned and slanted."""
    level = (1.0, 0.0, 0.0, 1.0)
    cells = (
        *((x, 0, em, 3, "klmn", level, {}) for x, em in ((0, 8), (25, 9), (52, 10), (82, 11))),
        *((x, 14, em, 3, "klmn", level, {}) for x, em in ((0, 12), (36, 13), (75, 14))),
        *((x, 32, em, 3, "klmn", level, {}) for x, em in ((0, 15), (44, 16))),
        *((x, 51, em, 5, "klmn", level, {}) for x, em in ((0, 17), (50, 18))),
        *((x, 72, em, 5, "klmn", level, {}) for x, em in ((0, 19), (56, 20))),
        (0, 96, 21, 3, "klmn", level, {"italic": 1}),
        (127, 94, 22, 3, "kn", (0.0, 1.0, -1.0, 0.0), {}),
        (66, 98, 23, 3, "kn", (1.0, 0.0, 0.3, 1.0), {}),
    )
    _hinted_cells(d, "Pillow WMF Strokes", cells)


def postscript_flex(d):
    """Letters with pairs of shallow curves, which are drawn straight in small letters, smoothed or not, on their side,
    sheared and slanted."""
    every, level = "IluH", (1.0, 0.0, 0.0, 1.0)
    cells = (
        *((x, 0, em, 3, every, level, {}) for x, em in ((0, 9), (25, 10), (52, 11), (82, 12))),
        *((x, 13, em, 3, every, level, {}) for x, em in ((0, 13), (35, 14), (73, 15))),
        *((x, 29, em, 3, every, level, {}) for x, em in ((0, 16), (44, 18))),
        *((x, 48, em, 3, "IlH", level, {}) for x, em in ((0, 21), (45, 24))),
        *((x, 73, em, 4, every, level, {}) for x, em in ((0, 17), (47, 19))),
        *((x, 93, em, 4, "IlH", level, {}) for x, em in ((0, 23), (48, 27))),
        (128, 30, 20, 3, "Il", (0.0, 1.0, -1.0, 0.0), {}),
        (104, 93, 22, 3, "I", (1.0, 0.0, -0.3, 1.0), {}),
        (106, 66, 25, 3, "H", level, {"italic": 1}),
    )
    _hinted_cells(d, "Pillow WMF Hinted", cells)


def postscript_forced_bold(d):
    """Letters of a font that asks for bold small letters: at both sides of the size up to which it gets them, smoothed
    or not, turned, sheared, slanted, and with simulated bold."""
    every, level = "omEsgd", (1.0, 0.0, 0.0, 1.0)
    cells = (
        *((x, 0, em, 3, every, level, {}) for x, em in ((0, 8), (33, 11), (79, 12))),
        *((x, 14, em, 3, "omEsg", level, {}) for x, em in ((0, 16), (54, 17))),
        *((x, 33, em, 4, "omEsg", level, {}) for x, em in ((0, 13), (44, 15))),
        (0, 50, 18, 4, "omEsg", level, {}),
        (0, 69, 14, 3, "omEgd", level, {"italic": 1}),
        (50, 69, 10, 4, "omEsgd", level, {"italic": 1}),
        (0, 85, 9, 3, every, level, {"weight": 700}),
        (40, 85, 19, 3, "omE", level, {"weight": 700}),
        (0, 106, 14.5, 4, "omEs", level, {"weight": 700}),
        (44, 106, 15.5, 3, "omE", (1.0, 0.0, 0.3, 1.0), {}),
        (128, 34, 13.5, 3, "omEsg", (0.0, 1.0, -1.0, 0.0), {}),
        (84, 110, 12.5, 3, "omEs", (0.8, -0.6, 0.6, 0.8), {}),
    )
    _hinted_cells(d, "Pillow WMF Forced", cells)


def postscript_stretched(d):
    """Letters stretched one way, sheared and slanted: how closely lines follow their curves, whether hints move their
    stems, and whether they cover all that they touch, goes by the longer side of the em."""
    level = (1.0, 0.0, 0.0, 1.0)
    cells = (
        (0, 0, 10, 3, "omsgd", (2.2, 0.0, 0.0, 1.0), {}),
        (84, 0, 9, 3, "omsgd", (1.0, 0.0, 0.0, 2.3), {}),
        (0, 16, 11, 4, "omsgd", (1.9, 0.0, 0.0, 1.0), {}),
        (84, 26, 8, 4, "omsgd", (1.0, 0.0, 0.0, 3.0), {}),
        (0, 32, 30, 4, "o", (3.6, 0.0, 0.0, 1.0), {}),
        (0, 65, 14, 3, "osd", (3.2, 0.0, 0.0, 1.0), {}),
        (92, 54, 15, 3, "oms", level, {"italic": 1}),
        (92, 72, 12, 4, "omsg", level, {"italic": 1}),
        (0, 86, 3, 3, "omsd", (4.0, 0.0, 0.0, 1.0), {}),
        (44, 86, 3, 4, "omsgd", (1.0, 0.0, 0.0, 5.0), {}),
        (62, 88, 13, 3, "omsgd", (1.0, 0.0, 0.5, 1.0), {}),
        (4, 104, 16, 4, "omsgd", (1.0, 0.0, -0.4, 1.0), {}),
        (74, 110, 14, 3, "osgd", (0.9, -0.4, 0.4, 0.9), {}),
    )
    _hinted_cells(d, "Pillow WMF Hinted", cells)


def postscript_sideways(d):
    """Letters on their side in a font for Japanese, smoothed or not, slanted, bold and in lines at many angles, whose
    thin gaps stay open and which are cut at the font's box; and upright ones in slanted lines, of which one lies before
    where it starts, though the font's metrics say otherwise."""
    level, up, over, down = ((a, b, -b, a) for a, b in ((1.0, 0.0), (0.0, -1.0), (-1.0, 0.0), (0.0, 1.0)))
    wide, steep = (0.8660254, -0.5, 0.5, 0.8660254), (0.0174524, -0.9998477, 0.9998477, 0.0174524)
    aside = "@Pillow WMF Sideways"
    cells = (
        (0, 0, 13, 3, "DFHId", level, {}, aside),
        (66, 0, 13, 4, "CFLd", level, {}, aside),
        (0, 17, 11, 3, "DHIhk", level, {"italic": 1}, aside),
        (62, 17, 15, 4, "STFe", level, {"italic": 1}, aside),
        (0, 34, 10, 4, "FLRe", level, {"italic": 1}, aside),
        (46, 36, 14, 4, "Fd", level, {"weight": 700}, aside),
        (0, 128, 14, 3, "DHF", up, {}, aside),
        (18, 128, 12, 4, "CSF", up, {}, aside),
        (126, 52, 10, 3, "DHLh", over, {}, aside),
        (128, 56, 12, 4, "CTd", down, {}, aside),
        (28, 80, 15, 3, "DHO", wide, {}, aside),
        (32, 114, 16, 4, "CFd", wide, {}, aside),
        (114, 72, 11, 3, "0IHi", over, {}, "Pillow WMF Sideways"),
        (92, 80, 11, 3, "HIi", down, {}, "Pillow WMF Sideways"),
        (80, 118, 17, 3, "sO", steep, {}, "Pillow WMF Sideways"),
        (100, 112, 18, 4, "sr", wide, {}, "Pillow WMF Sideways"),
    )
    for *cell, family in cells:
        x, y, em, quality, letters, *style = cell
        if family == aside:
            letters = "".join(chr(ord(letter) + 0x4E00) for letter in letters)
        _hinted_cells(d, family, [(x, y, em, quality, letters, *style)])


def postscript_columns(d):
    """Letters on their side whose stems are placed together or one by one, in sheared text: across the line, along it,
    turned, mirrored and slanted, smoothed or not; and upright ones that are slanted along a rising line."""
    across, back = (1.0, 0.0, 0.3, 1.0), (1.0, 0.0, -0.3, 1.0)
    rising, falling = (1.0, -0.25, 0.0, 1.0), (1.0, 0.25, 0.0, 1.0)
    level, up, down = (1.0, 0.0, 0.0, 1.0), (0.0, -1.0, 1.0, 0.3), (0.0, 1.0, -1.0, 0.3)
    columns, sideways, upright = "@Pillow WMF Columns", "@Pillow WMF Sideways", "Pillow WMF Columns"
    italic = {"italic": 1}
    cells = (
        (0, 0, 12, 3, "abcdeg", level, {}, columns),
        (72, 0, 13, 4, "acbh", level, {}, columns),
        (0, 14, 14, 3, "abce", across, {}, columns),
        (62, 14, 15, 4, "aceh", back, {}, columns),
        (0, 46, 16, 3, "bcg", falling, {}, columns),
        (40, 44, 17, 4, "abh", rising, {}, columns),
        (78, 50, 18, 3, "g", rising, italic, columns),
        (104, 38, 19, 4, "c", level, italic, columns),
        (0, 126, 20, 3, "ab", up, {}, columns),
        (126, 62, 21, 3, "cg", down, {}, columns),
        (30, 76, 11, 3, "abcg", (1.0, 0.0, 0.2, 1.3), {}, columns),
        (30, 92, 14, 3, "DHLR", across, {}, sideways),
        (30, 108, 17, 4, "DHR", back, {}, sideways),
        (74, 110, 15, 3, "HLd", rising, {}, sideways),
        (82, 76, 10, 3, "bc", falling, italic, upright),
    )
    for *cell, family in cells:
        if family[0] == "@":
            cell[4] = "".join(chr(ord(letter) + 0x4E00) for letter in cell[4])
        _hinted_cells(d, family, [cell])


def postscript_overshoots(d):
    """Round letters at the sizes from which their overshoots show, where the zones are no pixel high, smoothed or not;
    and slanted ones along a rising line."""
    level, rising, falling = (1.0, 0.0, 0.0, 1.0), (1.0, -0.25, 0.0, 1.0), (1.0, 0.25, 0.0, 1.0)
    cells = (
        (0, -9, 37, 3, "ot", level, {}),
        (44, -10, 40, 3, "o", level, {}),
        (80, -8, 39, 4, "d", level, {}),
        (0, 20, 42, 4, "od", level, {}),
        (50, 14, 69, 4, "o", level, {}),
        (0, 70, 41, 3, "gz", level, {}),
        (50, 80, 17, 3, "mI", falling, {"italic": 1}),
        (88, 96, 18, 4, "mI", rising, {"italic": 1}),
    )
    _hinted_cells(d, "Pillow WMF Hinted", cells)


def postscript_paper(d):
    """The paper behind PostScript letters in slanted lines, which ends where their ink does, upright letters in
    simulated italic that are cut at the font's box, and smoothed ones too small to cover a pixel."""
    level = 1.0, 0.0, 0.0, 1.0
    wide, flat, steep = ((c, -s, s, c) for c, s in ((0.8660254, 0.5), (0.9961947, 0.0871557), (0.6427876, 0.7660444)))
    italic, both = {"italic": 1}, {"italic": 1, "weight": 700}
    hinted, letters, strokes, bars = (f"Pillow WMF {name}" for name in ("Hinted", "Letters", "Strokes", "Bars"))
    cells = (
        (0, 14, 16, 4, "uw", wide, italic, hinted),
        (34, 12, 12, 4, "gl", flat, italic, hinted),
        (62, 14, 14, 4, "Id", wide, both, hinted),
        (92, 14, 11, 4, "xz", steep, italic, hinted),
        (0, 42, 12, 4, "be", flat, italic, letters),
        (26, 46, 18, 3, "RW", wide, {}, letters),
        (68, 46, 13, 3, "no", steep, {}, letters),
        (94, 42, 13, 4, "MN", flat, both, letters),
        (0, 74, 16, 4, "cd", wide, italic, strokes),
        (32, 72, 12, 4, "gh", flat, both, strokes),
        (58, 74, 11, 3, "ij", flat, {}, strokes),
        (84, 80, 18, 4, "ef", steep, italic, strokes),
        (0, 98, 14, 4, "mo", level, italic, hinted),
        (28, 98, 6, 4, "uwEH", level, italic, hinted),
        (52, 98, 13, 4, "cdij", level, italic, strokes),
        (0, 116, 5, 4, "qrklef", level, italic, bars),
        (26, 114, 12, 4, "qr", level, italic, bars),
        (56, 116, 18, 4, "qr", wide, {}, bars),
        (92, 112, 13, 4, "EF", flat, italic, bars),
    )
    d.add(fixed.SetBkColor(0xB0D8F0))
    for *cell, family in cells:
        _hinted_cells(d, family, [cell], mode=2)


def postscript_paths(d):
    """PostScript letters as paths, which keep their curves and hints: level, stretched, mirrored, sheared, slanted,
    turned and on their side. Simulated bold does nothing to them."""
    level, rising, turned = (1.0, 0.0, 0.0, 1.0), (1.0, -0.25, 0.0, 1.0), (0.8, -0.6, 0.6, 0.8)
    hinted, strokes, sideways = "Pillow WMF Hinted", "Pillow WMF Strokes", "@Pillow WMF Sideways"
    cells = (
        (0, 0, 11, 3, "omEsgdtz", level, {}, hinted),
        (62, 0, 15, 4, "omEsgd", level, {}, hinted),
        (0, 17, 21, 3, "Isg", level, {}, hinted),
        (50, 16, 13, 3, "acdgkm", level, {}, strokes),
        (0, 40, 17, 3, "omEs", level, {"italic": 1}, hinted),
        (46, 36, 9, 3, "omEsd", (1.7, 0.0, 0.0, 1.0), {}, hinted),
        (126, 36, 12, 3, "omE", (-1.0, 0.0, 0.0, 1.0), {}, hinted),
        (0, 60, 14, 3, "omEsg", (1.0, 0.0, 0.3, 1.0), {}, hinted),
        (52, 74, 19, 3, "omE", rising, {}, hinted),
        (126, 50, 16, 3, "ms", (0.0, 1.0, -1.0, 0.0), {}, hinted),
        (0, 114, 23, 4, "osg", turned, {}, hinted),
        (42, 116, 18, 3, "ac", turned, {"weight": 700}, strokes),
        (84, 84, 20, 3, "DF", level, {}, sideways),
        (66, 117, 10, 3, "omEsd", level, {"weight": 700}, hinted),
        (102, 104, 22, 3, "d", level, {"italic": 1}, sideways),
    )
    for *cell, family in cells:
        if family == sideways:
            cell[4] = "".join(chr(ord(letter) + 0x4E00) for letter in cell[4])
        _hinted_cells(d, family, [cell], filled=True)


def postscript_large(d):
    """Parts of PostScript letters that are too large for bitmaps, which fill their outlines: level, smoothed or not,
    slanted and turned."""
    level, turned = (1.0, 0.0, 0.0, 1.0), (0.96, -0.28, 0.28, 0.96)
    cells = (
        (0, 0, -112, -736, 900, 3, "o", level, {}),
        (32, 0, -160, -752, 1000, 3, "s", level, {}),
        (64, 0, -352, -496, 940, 3, "g", level, {}),
        (96, 0, -240, -384, 520, 4, "s", level, {}),
        (0, 64, -96, -752, 960, 3, "d", level, {"italic": 1}),
        (32, 64, -320, -372, 980, 3, "s", turned, {}),
        (64, 64, -704, -468, 1020, 3, "o", turned, {}),
        (96, 64, -368, -224, 560, 4, "m", level, {"italic": 1}),
    )
    for left, top, x, y, *cell in cells:
        d.add(fixed.SaveDC(), fixed.IntersectClipRect(*d.rect(left, top, left + 31, top + 63)))
        _hinted_cells(d, "Pillow WMF Hinted", [(left + x, top + y, *cell)])
        d.add(fixed.RestoreDC(-1))


def _hinted_cells(d, family, cells, mode=1, *, filled=False):
    """Texts of a font, each as (left, top, em, quality, text, matrix, style), or ``filled`` as paths."""
    d.add(fixed.SetBkMode(mode))
    for x, y, em, quality, letters, matrix, style in cells:
        d.add(fixed.SetWorldTransform(*matrix, float(d.u(x)), float(d.u(y))))
        text_font(d, -d.u(em), family, quality=quality, **style)
        drawn = ext_text_w(d, 0, 0, letters, mode=2)
        if filled:
            d.add(fixed.SelectObject(0x80000004), fixed.BeginPath(), drawn, fixed.EndPath(), fixed.FillPath(0, 0, 0, 0))
        else:
            d.add(drawn)


def region_frames(d):
    """Frames of regions with a hole, with parts that touch at a corner and with a gap that vanishes, on many pages."""
    shapes = (
        ((0, 0, 30, 9), (0, 9, 9, 21), (18, 9, 30, 21), (0, 21, 30, 30)),
        ((0, 0, 12, 12), (12, 12, 24, 24), (20, 24, 30, 30)),
        ((0, 0, 14, 18), (15, 0, 30, 18), (0, 18, 30, 30)),
        ((0, 0, 8, 30), (12, 0, 30, 10), (12, 10, 20, 30), (24, 14, 30, 30)),
    )
    d.brush(BS_SOLID, 0xF0E0C0)
    d.add(fixed.CreateBrushIndirect(2, BS_SOLID, 0xA04020, 0))
    d.add(fixed.SetMapMode(8), fixed.SetWindowExtEx(30, 30))
    turn = 0.8, 0.45, -0.45, 0.8
    pages = (
        ((24, 24), (1, 1), None),
        ((-24, 24), (1, 1), None),
        ((24, -24), (3, 2), None),
        ((-24, -24), (2, 5), None),
        ((15, 24), (5, 7), None),
        ((-9, 24), (9, 3), None),
        ((24, 9), (12, 1), None),
        ((24, 24), (3, 5), turn),
        ((24, 12), (2, 4), turn),
        ((-24, 20), (4, 2), turn),
    )
    for index, ((across, down), (width, height), world) in enumerate(pages):
        for row, shape in enumerate(shapes[:2] if index % 2 else shapes[2:]):
            x, y = 2 + 25 * (index % 5), 2 + 25 * (row + 2 * (index // 5))
            corner = x + (24 if across < 0 else 0), y + (24 if down < 0 else 0)
            d.add(fixed.SetViewportOrgEx(*map(d.u, corner)), fixed.SetViewportExtEx(d.u(across), d.u(down)))
            d.add(fixed.SetWorldTransform(*(world or (1.0, 0.0, 0.0, 1.0)), 9.0 if world else 0.0, 0.0))
            region = region_data(shape)
            d.add(variable.PaintRgn(bounds=(0, 0, 0, 0), region=region))
            d.add(variable.FrameRgn(bounds=(0, 0, 0, 0), brush=2, width=width, height=height, region=region))


def deleted_while_selected(d):
    """Brushes, pens and a font that are deleted while they are selected, after a use of them, and drawn with again."""
    none = (0, 0, -1, -1)

    def pts(x, y, *places):
        return tuple((d.u(x + across), d.u(y + down)) for across, down in places)

    def box(x, y):
        return d.rect(x, y, x + 11, y + 11)

    def path(*records):
        return lambda x, y: (fixed.BeginPath(), fixed.Rectangle(*box(x, y)), fixed.EndPath(), *records)

    corners = (0, 0), (10, 0), (10, 10), (0, 10)
    blit = dict.fromkeys(bitmaps.BitBlt.fields, 0) | {"src_m11": 1.0, "src_m22": 1.0, "data": b""}
    blit |= {"width": d.u(11), "height": d.u(11), "rop": PATCOPY}
    fills = (
        lambda x, y: (variable.PaintRgn(bounds=none, region=region_data((box(x, y),))),),
        lambda x, y: (fixed.Rectangle(*box(x, y)),),
        lambda x, y: (fixed.Ellipse(*box(x, y)),),
        lambda x, y: (fixed.RoundRect(*box(x, y), d.u(5), d.u(5)),),
        lambda x, y: (variable.Polygon(none, pts(x, y, *corners)),),
        lambda x, y: (variable.PolyPolygon(none, (pts(x, y, *corners[:3]), pts(x, y, *corners[1:]))),),
        lambda x, y: (bitmaps.BitBlt(**blit | {"x": d.u(x), "y": d.u(y)}),),
    )
    lines = (
        lambda x, y: (fixed.MoveToEx(d.u(x), d.u(y)), fixed.LineTo(d.u(x + 10), d.u(y + 10))),
        lambda x, y: (variable.Polyline(none, pts(x, y, *corners)),),
        lambda x, y: (variable.PolyBezier(none, pts(x, y, *corners)),),
        lambda x, y: (fixed.Arc(*box(x, y), d.u(x), d.u(y), d.u(x + 10), d.u(y)),),
        lambda x, y: (fixed.Rectangle(*box(x, y)),),
        lambda x, y: (variable.PolyDraw(none, pts(x, y, *corners), bytes((6, 2, 2, 3))),),
        path(fixed.StrokePath(*none)),
        path(fixed.StrokeAndFillPath(*none)),
    )
    filled = (path(fixed.FillPath(*none)), path(fixed.StrokeAndFillPath(*none)))
    stock = fixed.SelectObject(STOCK | 8), fixed.SelectObject(STOCK | 5)
    for row, (kind, drawings) in enumerate((("brush", (*fills, *filled)), ("pen", lines))):
        for column, draw in enumerate(drawings):
            x, y = 2 + 14 * column, 2 + 14 * row
            d.add(*stock)
            slot = d.brush(BS_SOLID, 0x2060E0) if kind == "brush" else d.pen(PS_SOLID, 0, 0xC04000)
            d.add(fixed.Rectangle(*d.rect(x + 11, y, x + 14, y + 3)), fixed.DeleteObject(slot), *draw(x, y))
    # A state that has the deleted brush, or the one before it.
    for column, (outer, draw) in enumerate(itertools.product((False, True), fills[:2])):
        d.add(*stock)
        slot = d.brush(BS_SOLID, 0x2060E0)
        d.add(fixed.SaveDC())
        if outer:
            d.brush(BS_SOLID, 0x40A040)
        d.add(fixed.DeleteObject(slot), fixed.RestoreDC(-1), *draw(2 + 14 * column, 32))
    d.add(*stock)
    text_font(d, -d.u(12))
    d.add(ext_text_w(d, d.u(60), d.u(46), "A"))
    d.add(fixed.DeleteObject(d.slot), ext_text_w(d, d.u(60), d.u(30), "AB"))


def turned_figures(d):
    """Arcs both ways in turned worlds, dashes both ways on a page its layout mirrors, and lines that text decides.

    Each line goes from an arc that isn't seen, once the page has moved. Where it starts depends on the page that GDI
    last mapped device points back with, and with some texts that is the one that the text is on.
    """
    page = fixed.SetMapMode(8), fixed.SetWindowExtEx(1, 1), fixed.SetViewportExtEx(1, 1), fixed.SetBkMode(TRANSPARENT)
    box, radials = (-6, -5, 7, 6), (10, 2, -3, -9)
    worlds = (0.866, 0.5, -0.5, 0.866), (-0.34, -0.94, 0.94, -0.34), (1.0, 0.3, 0.5, 0.8), (-0.866, 0.5, 0.5, 0.866)
    d.add(fixed.SaveDC(), *page)
    d.brush(BS_SOLID, 0x80E0FF)
    for column, (world, direction) in enumerate((world, way) for world in worlds for way in (1, AD_CLOCKWISE)):
        d.add(fixed.SetArcDirection(direction))
        shapes = fixed.Arc(*box, *radials), fixed.Chord(*box, *radials), fixed.Pie(*box, *radials), fixed.Ellipse(*box)
        for row, (shape, (style, width)) in enumerate(
            zip(shapes, ((PS_SOLID, 1), (PS_SOLID, 3), (PS_SOLID, 1), (PS_DASH, 1)), strict=True)
        ):
            d.pen(style, width, 0x800000)
            d.add(fixed.SetWorldTransform(*world, 16.0 * column + 8, 16.0 * row + 8), shape)
    # The reference device, whose right edge the layout measures from, is 1024 pixels wide.
    d.add(fixed.RestoreDC(-1), fixed.SaveDC(), *page, fixed.SetLayout(1), fixed.SetViewportOrgEx(896 + 64, 64))
    for column, (turn, direction) in enumerate((turn, way) for turn in (0.0, 0.26) for way in (1, AD_CLOCKWISE)):
        d.add(fixed.SetArcDirection(direction))
        world = (0.966, turn, -turn, 0.966) if turn else (1.0, 0.0, 0.0, 1.0)
        for row, (width, shape) in enumerate(
            ((1, fixed.Ellipse), (1, fixed.RoundRect), (3, fixed.RoundRect), (3, fixed.Ellipse))
        ):
            d.add(fixed.SetWorldTransform(*world, 16.0 * column + 1, 16.0 * row + 1 - 2 * (turn > 0)))
            style = PS_GEOMETRIC | PS_DASH | PS_ENDCAP_FLAT if width > 1 else PS_DASH
            d.select(
                lambda slot, style=style, width=width: bitmaps.ExtCreatePen(
                    slot, 0, 0, 0, 0, style, width, BS_SOLID, 0x008000, 0
                )
            )
            edges = (1, 1, 14, 13) if width == 1 else (2, 2, 13, 12)
            d.add(shape(*edges, *((8, 7) if shape is fixed.RoundRect else ())))
    d.add(fixed.RestoreDC(-1), *page)
    # Whether the text moves the position, its advances, and whether its font is new.
    texts = [(moves, advances, new) for moves in (1, 0) for advances in ((1, 2), ()) for new in (True, False)]
    d.pen(PS_SOLID, 1, 0)
    fonts = []
    for index, (moves, advances, new) in enumerate(texts * 2):
        # The second half has the fonts of the first in worlds of other sizes, where they are new again.
        scale = 1.0 if index < 8 else 1.25 + index // 2 / 16
        if new and index < 8:
            fonts.append(text_font(d, 12 + index))
        origin = 2 * index - 9, 13 - 3 * index
        d.add(fixed.SaveDC(), fixed.SelectObject(fonts[index % 8 // 2]), fixed.SelectObject(STOCK | 8))
        d.add(fixed.SetWorldTransform(scale, 0.0, 0.0, scale, 0.0, 0.0), fixed.SetWindowOrgEx(*origin))
        d.add(fixed.SetTextAlign(moves), ext_text_w(d, -90, -90, "  ", advances=advances, mode=2))
        d.add(fixed.SetWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0))
        # An arc that ends at (3.25, 1) on the page, whose sixteenths of a pixel GDI takes for whole ones.
        x, y = origin[0] + 3, origin[1] + 1
        d.add(fixed.ArcTo(x - 6, y - 4, x, y + 4, x - 3, y - 9, x + 9, y))
        start = [round((end + move) / scale) for end, move in zip((52, 16), origin, strict=True)]
        x, y = start if moves and new else (52, 16)
        d.add(fixed.SetWindowOrgEx(x - 66 - 16 * (index % 4), y - 66 - 16 * (index // 4)))
        d.pen(PS_SOLID, 1, (0x000080, 0x800000, 0x008000, 0x800080)[index % 4])
        d.add(fixed.LineTo(x + 10, y + 8), fixed.RestoreDC(-1))


def comments(d):
    embedded = Metafile.build([fixed.Rectangle(0, 0, 100, 100)], frame=(0, 0, 2000, 2000)).to_bytes()
    multiformats = struct.pack("<II4iI", 0x43494447, 0x40000004, 0, 0, 100, 100, 1)
    multiformats += struct.pack("<4I", 0x464D4520, 0x00010000, len(embedded), 8 + 16 + 4 + 16) + embedded
    d.add(variable.Comment(multiformats))
    begin = struct.pack("<II4iI", 0x43494447, 2, 0, 0, 10, 10, 2) + "g\0".encode("utf-16-le")
    d.add(variable.Comment(begin), variable.Comment(struct.pack("<II", 0x43494447, 3)))
    d.add(variable.Comment(b"EMF+" + struct.pack("<HHII", 0x4001, 1, 28, 16) + bytes(16)))
    d.brush(BS_SOLID, 0x0080FF)
    d.add(fixed.Rectangle(*d.rect(20, 20, 108, 108)))


def _stretch_dib(d, left, top, bounds, source):
    """A StretchDIBits of ``source`` at design (left, top), 1:1, with explicit record bounds."""
    info, bits = source
    offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
    width, height = struct.unpack_from("<ii", info, 4)
    fields = (d.u(left), d.u(top), 0, 0, width, abs(height), offset, len(info), offset + len(info), len(bits))
    d.add(bitmaps.StretchDIBits(*bounds, *fields, 0, SRCCOPY, width, abs(height), info + bits))


def _dib_variants():
    """DIBs GDI may or may not draw: rarer headers, compressions and depths, 4x3 each."""
    import io

    from PIL import Image

    pixels = [((x * 80) % 256, (y * 120) % 256, (x * 40 + y * 60) % 256) for y in range(3) for x in range(4)]

    def info(header, depth, compression, size=0, colors=0, extra=b""):
        base = struct.pack("<IiiHHIIiiII", header, 4, 3, 1, depth, compression, size, 0, 0, colors, 0)
        return (base + extra).ljust(header, b"\0") if header > 40 else base + extra

    def rows(depth, sample):
        stride = (4 * depth + 31) // 32 * 4
        data = bytearray()
        for y in reversed(range(3)):
            row = bytearray()
            for x in range(4):
                row += sample(*pixels[y * 4 + x])
            data += bytes(row).ljust(stride, b"\0")
        return bytes(data)

    bgr = rows(24, lambda r, g, b: bytes((b, g, r)))
    bgrx = rows(32, lambda r, g, b: bytes((b, g, r, 0xFF)))
    masks = struct.pack("<III", 0xFF0000, 0xFF00, 0xFF)
    image = Image.new("RGB", (4, 3))
    image.putdata(pixels)
    encoded = {}
    for name in ("JPEG", "PNG"):
        buffer = io.BytesIO()
        image.save(buffer, name)
        encoded[name] = buffer.getvalue()
    two = bytes((0b00011011, 0b11100100, 0b01010101, 0b10101010) * 3)
    cmyk = rows(32, lambda r, g, b: bytes((0, 255 - r, 255 - g, 255 - b))[::-1])
    wide = rows(64, lambda r, g, b: struct.pack("<4H", b << 8, g << 8, r << 8, 0xFFFF))
    return (
        (info(52, 32, 3, extra=masks), bgrx),
        (info(56, 32, 3, extra=masks + struct.pack("<I", 0xFF000000)), bgrx),
        (info(64, 24, 0), bgr),
        (info(40, 0, 4, len(encoded["JPEG"])), encoded["JPEG"]),
        (info(40, 0, 5, len(encoded["PNG"])), encoded["PNG"]),
        (info(40, 32, 6) + masks + struct.pack("<I", 0xFF000000), bgrx),
        (info(40, 32, 11), cmyk),
        (info(40, 2, 0, colors=4) + struct.pack("<4I", 0x000080, 0x008000, 0x800000, 0x808080), two),
        (info(40, 64, 0), wide),
    )


def dib_variants(d):
    """StretchDIBits of rarer DIB headers, compressions and depths, each enlarged in its own cell."""
    offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
    for index, (header, bits) in enumerate(_dib_variants()):
        left, top = 4 + 41 * (index % 3), 4 + 41 * (index // 3)
        d.brush(BS_SOLID, 0xC0C0C0)
        d.add(fixed.Rectangle(*d.rect(left - 2, top - 2, left + 38, top + 32)))
        fields = (d.u(left), d.u(top), 0, 0, 4, 3, offset, len(header), offset + len(header), len(bits))
        d.add(bitmaps.StretchDIBits(-1, -1, 1000, 1000, *fields, 0, SRCCOPY, d.u(36), d.u(30), header + bits))


def dib_usages(d):
    """StretchDIBits of 24- and 8-bit sources with every class of colour usage value."""
    offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
    rgb = struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 24, 0, 0, 0, 0, 0, 0)
    rgb_bits = bytes((0, 0, 255, 0, 255, 0, 0, 0)) + bytes((255, 0, 0, 0, 255, 255, 0, 0))
    indexed = struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 8, 0, 0, 0, 0, 4, 0)
    table = struct.pack("<4I", 0x0000FF, 0x00FF00, 0xFF0000, 0x00FFFF)
    sources = ((rgb, rgb_bits), (indexed + table, bytes((0, 1, 0, 0, 2, 3, 0, 0))))
    for row, (header, bits) in enumerate(sources):
        for column, usage in enumerate((0, 1, 2, 3, 4, 0xFFFFFFFF)):
            left, top = 4 + 20 * column, 8 + 40 * row
            d.brush(BS_SOLID, 0xC0C0C0)
            d.add(fixed.Rectangle(*d.rect(left - 2, top - 2, left + 18, top + 18)))
            fields = (d.u(left), d.u(top), 0, 0, 2, 2, offset, len(header), offset + len(header), len(bits))
            d.add(bitmaps.StretchDIBits(-1, -1, 1000, 1000, *fields, usage, SRCCOPY, d.u(16), d.u(16), header + bits))


def record_culling(dense):
    """Transfers and region painting whose record bounds miss the clip box.

    Native playback skips these records when their non-empty bounds lie
    wholly outside the clip box, widened by a margin, that it reads before
    the first record. Each record draws inside the picture whatever its
    bounds say, so only culling leaves a gap.
    """

    def draw(d):
        if dense:
            d.device = ReferenceDevice((4096, 3072), (271, 203), dpi=None)
        source = rgb_dib(12, 9, gradient)
        edge = d.u(128)
        # Far outside; reversed (empty) bounds are never culled.
        _stretch_dib(d, 4, 4, (500, 500, 520, 520), source)
        _stretch_dib(d, 24, 4, (520, 520, 500, 500), source)
        # At and just past the widened box's leading and trailing edges.
        for column, offset in enumerate(range(-1, -7, -1)):
            _stretch_dib(d, 4 + 20 * column, 20, (-20, -20, offset, offset), source)
        for column, offset in enumerate(range(1, 7)):
            _stretch_dib(d, 4 + 20 * column, 36, (edge + offset, 0, edge + offset + 5, 5), source)
            _stretch_dib(d, 4 + 20 * column, 52, (0, edge + offset, 5, edge + offset + 5), source)
        d.brush(BS_SOLID, 0x2080C0)
        region = region_data(((d.u(4), d.u(72), d.u(40), d.u(100)),))
        brush = d.slot
        d.add(variable.FillRgn(bounds=(600, 0, 700, 10), brush=brush, region=region))
        region = region_data(((d.u(48), d.u(72), d.u(84), d.u(100)),))
        d.add(variable.PaintRgn(bounds=(-1, -1, -1, -1), region=region))
        region = region_data(((d.u(92), d.u(72), d.u(124), d.u(100)),))
        d.add(variable.InvertRgn(bounds=(0, -30, 10, -3), region=region))
        blit = dict.fromkeys(bitmaps.BitBlt.fields, 0) | {"src_m11": 1.0, "src_m22": 1.0, "data": b""}
        blit |= {"x": d.u(4), "y": d.u(106), "width": d.u(56), "height": d.u(18), "rop": PATCOPY}
        d.add(bitmaps.BitBlt(**blit | dict(zip(bitmaps.BOUNDS, (0, edge + 2, 10, edge + 9), strict=True))))
        blit |= {"x": d.u(68)}
        d.add(bitmaps.BitBlt(**blit | dict(zip(bitmaps.BOUNDS, (-9, 0, -1, 10), strict=True))))

    return draw


def nested_reset(d):
    """An embedded metafile drawing with the attributes native playback resets.

    The outer metafile changes every attribute playback resets, selects a
    hatched brush and wide pen, and clips; the embedded metafile then draws
    with its defaults, and removes its own clip to reach the outer one.
    """
    d.brush(BS_SOLID, 0xC0C0C0)
    d.add(fixed.Rectangle(*d.rect(0, 0, 64, 128)))
    d.brush(BS_HATCHED, 0x0000C0, HS_DIAGCROSS)
    d.pen(PS_SOLID, 3, 0x00C000)
    d.add(
        fixed.SetBkColor(0x80FFFF),
        fixed.SetTextColor(0xFF0000),
        fixed.SetBkMode(TRANSPARENT),
        fixed.SetPolyFillMode(WINDING),
        fixed.SetROP2(7),
        fixed.SetStretchBltMode(HALFTONE),
        fixed.SetBrushOrgEx(3, 5),
        fixed.SetMiterLimit(1),
        fixed.SetArcDirection(AD_CLOCKWISE),
        fixed.MoveToEx(d.u(120), d.u(30)),
        fixed.IntersectClipRect(*d.rect(4, 4, 124, 124)),
    )
    star = [
        (30 + 24 * math.cos(math.radians(90 + 144 * i)), 32 - 24 * math.sin(math.radians(90 + 144 * i)))
        for i in range(5)
    ]
    inner = [
        fixed.Rectangle(70, 8, 120, 30),
        fixed.LineTo(60, 60),
        fixed.Arc(70, 36, 120, 76, 120, 56, 70, 56),
        fixed.CreateBrushIndirect(1, BS_HATCHED, 0x008000, HS_BDIAGONAL),
        fixed.SelectObject(1),
        variable.Polygon((0, 0, 0, 0), tuple((round(x), round(y)) for x, y in star)),
        fixed.Rectangle(8, 64, 60, 96),
        bitmaps.ExtCreatePen(2, 0, 0, 0, 0, PS_GEOMETRIC | PS_JOIN_MITER | PS_ENDCAP_FLAT, 6, BS_SOLID, 0x800080, 0),
        fixed.SelectObject(2),
        variable.Polyline((0, 0, 0, 0), ((70, 120), (80, 84), (90, 120))),
        variable.ExtSelectClipRgn(RGN_COPY),
        fixed.SelectObject(STOCK | 8),
        fixed.CreateBrushIndirect(3, BS_SOLID, 0xC08040, 0),
        fixed.SelectObject(3),
        fixed.Rectangle(100, 84, 140, 140),
    ]
    embedded = Metafile.build(inner, frame=(0, 0, 3388, 3383)).to_bytes()
    left, top, right, bottom = d.rect(0, 0, 128, 128)
    multiformats = struct.pack("<II4iI", 0x43494447, 0x40000004, left, top, right, bottom, 1)
    multiformats += struct.pack("<4I", 0x464D4520, 0x00010000, len(embedded), 8 + 16 + 4 + 16) + embedded
    d.add(variable.Comment(multiformats))
    # The outer state is back after the embedded metafile.
    d.add(fixed.LineTo(d.u(100), d.u(124)))


def embedded_emf(records, size=(128, 128), **header):
    """A comment with an EMF of these records, which plays 1:1 with a drawing of 128 units."""
    data = Metafile.build(records, **{"frame": (0, 0, 3388, 3383)} | header).to_bytes()
    header = struct.pack("<II4iI", 0x43494447, 0x40000004, 0, 0, *size, 1)
    return variable.Comment(header + struct.pack("<4I", 0x464D4520, 0x00010000, len(data), 44) + data)


def clips_of_tall_paths(d):
    """Clips of one and of two outlines that are 100 and 132 million rows tall, each after a clip that they replace."""
    d.pen(PS_NULL, 0, 0)
    for index in range(4):
        x, y, height = 32 + 64 * (index % 2), 32 + 64 * (index // 2), (50_000_000, 66_000_000)[index // 2]
        d.brush(BS_SOLID, (0x2060C0, 0xA06020)[index in (1, 2)])
        d.add(fixed.SaveDC(), fixed.IntersectClipRect(*d.rect(x - 28, y - 28, x + 28, y + 4)), fixed.BeginPath())
        for left in (-20, 4)[: 1 + index % 2]:
            outline = ((left, -height), (left + 16, -height), (left + 16, height))
            d.add(variable.Polygon((0, 0, 0, 0), tuple((d.u(x + dx), d.u(dy)) for dx, dy in outline)))
        d.add(fixed.EndPath(), fixed.SelectClipPath(RGN_COPY))
        d.add(fixed.Rectangle(*d.rect(x - 30, y - 30, x + 31, y + 31)), fixed.RestoreDC(-1))


def turned_regions_moved_in(d):
    """Clip regions of files that play turned within this one, made far outside the picture and moved into the cell.

    One transform a row, and one use of the region a column.
    """
    worlds = (
        (0.8, 0.6, -0.6, 0.8),
        (0.0, 1.0, -1.0, 0.0),
        (1.0, 0.25, 0.5, 1.0),
        (-0.6, 0.8, 0.8, 0.6),
        (0.96, -0.28, 0.28, 0.96),
        (0.5, -1.0, 1.0, 0.25),
    )
    ways = (0, 1), (1, 0), (-1, 1), (0, -1), (1, -1), (0, 0)
    save, restore = fixed.SaveDC(), fixed.RestoreDC(-1)
    for index in range(36):
        row, column = divmod(index, 6)
        far, down = (20_000 * way for way in ways[row])

        def region(mode, x=far, y=down):
            holes = (x - 8, y - 7, x + 5, y - 3), (x - 8, y - 4, x - 5, y + 4), (x + 1, y - 4, x + 5, y + 4)
            others = (x - 8, y + 3, x + 5, y + 5), (x + 4, y + 4, x + 9, y + 9), (x - 6, y + 7, x - 1, y + 8)
            return variable.ExtSelectClipRgn(mode, region_data([*holes, *others]))

        rectangle = fixed.IntersectClipRect(far - 6, down - 8, far + 7, down + 6)
        moved = fixed.OffsetClipRgn(-far, -down)
        records = (
            (region(RGN_COPY), moved),
            (rectangle, region(RGN_AND), moved),
            (rectangle, region(RGN_OR), moved),
            (rectangle, region(RGN_XOR), moved),
            (rectangle, region(RGN_DIFF), moved),
            (region(RGN_COPY), save, region(RGN_DIFF, far + 4), moved, restore, moved, region(RGN_XOR, 3, 2)),
        )[column]
        x, y = 12 + 21 * column, 12 + 21 * row
        brush = fixed.CreateBrushIndirect(1, BS_SOLID, (0x2060C0, 0xA06020)[(row + column) % 2], 0)
        paint = fixed.SelectObject(STOCK | 8), brush, fixed.SelectObject(1), fixed.Rectangle(-60, -60, 60, 60)
        # The outer clip, which becomes the meta region of the file within, is not turned with it.
        d.add(fixed.SaveDC(), fixed.IntersectClipRect(x - 10, y - 10, x + 11, y + 11))
        d.add(fixed.SetWorldTransform(*worlds[row], float(x), float(y)), embedded_emf([*records, *paint]))
        d.add(fixed.RestoreDC(-1))


def nested_state(d):
    """The outer file goes on in its own state, whatever the metafile within it leaves behind.

    Each cell saves the DC, plays an embedded file, draws above in the state
    from before it, and draws below after one RestoreDC. The text is of spaces,
    whose opaque boxes show which font is selected and no glyph.
    """
    # Text before any font is selected, and in an embedded file while the outer one has a large font selected. The
    # clip ends within the boxes, as smoothing would widen them.
    spaces = {"advances": (12, 12), "scales": (1.0, 1.0)}
    clip = fixed.IntersectClipRect
    d.add(fixed.SetBkColor(0x40C040), fixed.SaveDC(), clip(8, 0, 24, 128), ext_text_w(d, 4, 98, "  ", **spaces))
    d.add(fixed.RestoreDC(-1))
    text_font(d, 28)
    small = LogFont(height=8, face_name=TEXT_FACE.encode("utf-16-le").ljust(64, b"\0"), weight=400, quality=3)
    select_small = variable.ExtCreateFontIndirectW(1, small, bytes(256) + struct.pack("<II", 0x08007664, 0))
    words = fixed.SetBkColor(0xC06020), clip(40, 0, 56, 128), ext_text_w(d, 36, 98, "  ", **spaces)
    d.add(embedded_emf([*words, select_small, fixed.SelectObject(1), fixed.SaveDC()]))
    d.add(ext_text_w(d, 68, 98, "  ", **spaces))

    def change(x, y):
        """Change what the outer drawing depends on."""
        return [
            fixed.CreatePen(3, PS_SOLID, 5, 0, 0xFF00FF),
            fixed.SelectObject(3),
            fixed.SelectObject(STOCK | 4),
            fixed.SetBkMode(TRANSPARENT),
            fixed.SetBkColor(0),
            fixed.SetROP2(7),
            fixed.SetBrushOrgEx(3, 5),
            clip(x, y, x + 20, y + 20),
            fixed.SetMetaRgn(),
            fixed.SetMapMode(8),
            fixed.SetWindowExtEx(2, 1),
            fixed.SetWorldTransform(1.5, 0.0, 0.0, 1.5, 7.0, 3.0),
            fixed.SetLayout(1),
        ]

    save, restore = fixed.SaveDC(), fixed.RestoreDC(-1)
    # A record too short for its type ends the embedded file.
    end = UnknownRecord(fixed.Rectangle.kind, bytes(4))
    header = variable.Comment(b"EMF+" + struct.pack("<HHII4I", 0x4001, 1, 28, 16, 0xDBC01002, 1, 96, 96))

    def within(x, y):
        """What the embedded file of each cell has, with a mark that shows its state so far."""
        mark, changes = fixed.Rectangle(x + 10, y + 22, x + 22, y + 28), change(x, y)
        gray = fixed.SelectObject(STOCK | 2)
        windows = Recorder()
        windows.save_dc()
        windows.select_object(windows.create_brush(0, 0, 0))
        windows.rectangle(0, 0, 128, 128)
        data = windows.to_bytes()
        comment = struct.pack("<IIHHIII", 0x43494447, 0x80000001, 0x0300, 0, 0, 0, len(data)) + data
        return (
            [embedded_emf([mark, save, *changes, restore])],
            [embedded_emf([mark, *changes, save])],
            [embedded_emf([mark, save, *changes, save])],
            [embedded_emf([gray, save, restore, restore, mark, *changes])],
            [embedded_emf([gray, fixed.RestoreDC(-2), mark, *changes])],
            [embedded_emf([gray, fixed.RestoreDC(1), mark, *changes])],
            [embedded_emf([mark, *changes, fixed.BeginPath(), fixed.MoveToEx(0, 0), fixed.LineTo(20, 20)])],
            [embedded_emf([gray, mark, save, *changes, save, end, mark])],
            [embedded_emf([mark, embedded_emf([gray, mark, *changes, save, save]), save, *changes, save])],
            [embedded_emf([header, mark, *changes, save])],
            [variable.Comment(comment)],
            [fixed.BeginPath(), embedded_emf([gray, mark, save, fixed.EndPath(), save])],
        )

    for index in range(12):
        x, y = 32 * (index % 4), 32 * (index // 4)
        d.pen(PS_SOLID, 0, 0)
        d.brush(BS_SOLID, 0xF0A040)
        d.add(variable.ExtSelectClipRgn(RGN_COPY), fixed.SetBkColor(0x80FFFF), save)
        d.pen(PS_SOLID, 3, 0x008000)
        d.brush(BS_HATCHED, 0x0000C0, HS_DIAGCROSS)
        d.add(clip(x + 2, y + 2, x + 30, y + 30), *within(x, y)[index])
        d.add(fixed.Rectangle(x, y + 4, x + 28, y + 18))
        if index == 11:
            d.add(fixed.EndPath(), fixed.StrokeAndFillPath(0, 0, 0, 0))
        d.add(restore, fixed.Rectangle(x + 24, y + 18, x + 32, y + 31))


def nested_empty_and_deep(d):
    """Embedded files without a picture, which the outer file goes on after, and files embedded in one another."""

    def empty(*records):
        """What Windows writes for a recording that drew nothing."""
        return embedded_emf(records, bounds=(0, 0, -1, -1), frame=(0, 0, -26, -26))

    pixel = fixed.SetPixelV
    changes = fixed.SetROP2(7), fixed.SetWorldTransform(1.5, 0.0, 0.0, 1.5, 7.0, 3.0), fixed.SaveDC()
    embedded = [
        (empty(),),
        (empty(*changes, fixed.IntersectClipRect(0, 0, 1, 1)),),
        (embedded_emf([pixel(4, 4, 0x0000FF), empty(*changes), fixed.Rectangle(80, 4, 88, 12)]),),
        (fixed.BeginPath(), empty(*changes)),
    ]
    for index, records in enumerate(embedded):
        d.pen(PS_SOLID, 3, 0x008000)
        d.brush(BS_HATCHED, 0x0000C0, HS_DIAGCROSS)
        d.add(*records, fixed.Rectangle(32 * index + 4, 14, 32 * index + 28, 34))
    d.add(fixed.EndPath(), fixed.StrokeAndFillPath(0, 0, 0, 0))

    # Each file draws at its own place before and after the one within it, and hands on a world that moves a pixel.
    records = []
    for level in reversed(range(60)):
        color = 0x40 + 2 * level << 8 * (level % 3)
        move = fixed.ModifyWorldTransform(1.0, 0.0, 0.0, 1.0, 1.0, float(level % 2), 2)
        pixels = [pixel(8, y, color) for y in range(48, 80, 4)]
        records = [embedded_emf([*pixels, move, *records, fixed.Rectangle(4 + level, 90, 6 + level, 100 + level % 7)])]
    d.add(*records, fixed.Rectangle(4, 118, 124, 124))


def transform_limits(d):
    """Native playback's transform arithmetic at its limits.

    A chain of left-multiplying ModifyWorldTransform records is applied to
    the target's transform directly, so its rounding differs from composing
    the world transform first; one stroke crosses that difference. A world
    offset that overflows once fitted, and a matrix that is singular only in
    single precision, leave the transform unchanged. ScaleViewportExtEx
    wraps its 32-bit product.
    """
    import random

    random.seed(0)
    scale = random.uniform(0.002, 0.006)
    d.add(
        fixed.SaveDC(), fixed.SetWorldTransform(scale, 0.0, 0.0, scale, random.uniform(10, 40), random.uniform(10, 40))
    )
    for _ in range(30):
        angle = random.uniform(-0.2, 0.2)
        stretch = random.uniform(0.98, 1.02)
        offsets = random.uniform(-3, 3), random.uniform(-3, 3)
        rotation = (math.cos(angle) * stretch, math.sin(angle), -math.sin(angle), math.cos(angle))
        d.add(fixed.ModifyWorldTransform(*rotation, *offsets, 2))
    points = tuple(
        (round(9000 + 8000 * math.cos(t * 0.37)), round(9000 + 8000 * math.sin(t * 0.53))) for t in range(1500)
    )
    d.pen(PS_SOLID, 0, 0x2080C0)
    d.add(variable.Polyline((0, 0, 0, 0), points), fixed.RestoreDC(-1))
    d.brush(BS_SOLID, 0x00A000)
    d.add(fixed.SaveDC(), fixed.SetWorldTransform(1.0, 0.0, 0.0, 1.0, 3e9, 0.0), fixed.Rectangle(2, 30, 12, 40))
    d.add(fixed.SetWorldTransform(3.0, 1.0, 1.0, 1 / 3, 0.0, 0.0), fixed.Rectangle(16, 30, 26, 40), fixed.RestoreDC(-1))
    d.add(fixed.SaveDC(), fixed.SetMapMode(8), fixed.SetWindowExtEx(1, 1), fixed.SetViewportExtEx(65536, 65536))
    d.add(fixed.ScaleViewportExtEx(65537, 65536, 65537, 65536), fixed.Rectangle(30, 30, 40, 40), fixed.RestoreDC(-1))


def gradient_rop2(d):
    """GradientFill over a coloured ground under several ROP2 modes."""
    transfer_background(d)
    for column, mode in enumerate((7, 6, 15, 9)):  # XORPEN, NOT, WHITE, MASKPEN
        left = 4 + 31 * column
        d.add(fixed.SetROP2(mode))
        vertices = ((d.u(left), d.u(4), 0xFF00, 0x2000, 0, 0), (d.u(left + 27), d.u(60), 0, 0x8000, 0xFF00, 0))
        d.add(variable.GradientFill((0, 0, 0, 0), 0, vertices, ((0, 1),)))
        corners = ((left, 68), (left + 27, 80), (left + 8, 124))
        colours = ((0xFF00, 0, 0), (0, 0xFF00, 0), (0, 0, 0xFF00))
        vertices = tuple((d.u(x), d.u(y), *colour, 0) for (x, y), colour in zip(corners, colours, strict=True))
        d.add(variable.GradientFill((0, 0, 0, 0), 2, vertices, ((0, 1, 2),)))


def mirrored_shapes(d):
    """Shapes with inside-frame pens of odd and even widths, and an ordinary one, on mirrored pages.

    By an extent across, by a world transform down and both ways, and by the layout.
    """
    d.add(fixed.SetMapMode(8), fixed.SetWindowExtEx(128, 128))
    pages = ((-142, 154), None), ((142, 154), (1.0, -1.0)), ((142, 154), (-1.0, -1.0)), ((142, 154), None)
    for page, (extent, world) in enumerate(pages):
        left, top = page % 2 * 64, page // 2 * 64
        if page == 3:
            d.add(fixed.SetLayout(1))
        across, down = world or (1.0, 1.0)
        d.add(fixed.SetViewportExtEx(*extent))
        # The reference device, whose right edge the layout measures from, is 1024 pixels wide.
        d.add(fixed.SetViewportOrgEx(896 if page == 3 else left + 63 * (across * extent[0] < 0), top + 63 * (down < 0)))
        d.add(fixed.SetWorldTransform(across, 0.0, 0.0, down, 0.0, 0.0))
        d.brush(BS_SOLID, 0xCC8844)
        for column, (style, width) in enumerate(((PS_INSIDEFRAME, 3), (PS_INSIDEFRAME, 4), (PS_SOLID, 3))):
            d.pen(style, width, 0x402010)
            x = 1 + 14 * column
            d.add(fixed.Ellipse(x, 1, x + 12, 12), fixed.RoundRect(x, 14, x + 12, 25, 7, 6))
            d.add(fixed.Arc(x, 27, x + 12, 38, x + 14, 30, x - 2, 36))
            d.add(fixed.Chord(x, 40, x + 12, 51, x + 14, 43, x - 2, 49))
            y = 1 + 13 * column
            d.add(fixed.Pie(43, y, 55, y + 11, 57, y + 3, 41, y + 9))
        # A pen that fills its box, whose edges are the wrong way round.
        d.pen(PS_INSIDEFRAME, 11, 0x402010)
        d.add(fixed.Ellipse(55, 51, 43, 40))


def rotated_insideframe(d):
    """PS_INSIDEFRAME shapes under a rotating and a shearing world transform."""
    transforms = (
        (
            math.cos(math.radians(20)),
            math.sin(math.radians(20)),
            -math.sin(math.radians(20)),
            math.cos(math.radians(20)),
        ),
        (1.0, 0.0, 0.45, 1.0),
    )
    for row, matrix in enumerate(transforms):
        d.add(fixed.SetWorldTransform(*matrix, d.u(6), d.u(4 + 62 * row)))
        for column, width in enumerate((1, 6, 9)):
            d.pen(6, d.u(width), (0x800000, 0x008000, 0x000080)[column])  # PS_INSIDEFRAME
            d.brush(BS_HATCHED, 0x0080C0, HS_DIAGCROSS)
            left = 4 + 38 * column
            d.add(fixed.Rectangle(*d.rect(left, 2, left + 30, 18)))
            d.add(fixed.Ellipse(*d.rect(left, 22, left + 30, 38)))
            d.add(fixed.RoundRect(*d.rect(left, 40, left + 14, 56), d.u(8), d.u(6)))
            d.add(fixed.Pie(*d.rect(left + 16, 40, left + 32, 56), *d.rect(left + 32, 48, left + 16, 40)))
    d.add(fixed.ModifyWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1))


def widened_curves(d):
    """Wide pens along curves, widened paths filled by alternation, inside-frame paths."""

    def pts(*values):
        return tuple((d.u(x), d.u(y)) for x, y in values)

    def ext_pen(style, width, color):
        d.select(lambda slot: bitmaps.ExtCreatePen(slot, 0, 0, 0, 0, PS_GEOMETRIC | style, d.u(width), 0, color, 0))

    d.brush(BS_NULL, 0, 0)
    styles = (
        PS_JOIN_MITER | PS_ENDCAP_FLAT,
        PS_JOIN_BEVEL | PS_ENDCAP_SQUARE,
        PS_JOIN_MITER | PS_ENDCAP_ROUND,
        PS_JOIN_ROUND | PS_ENDCAP_FLAT,
    )
    for column, style in enumerate(styles):
        left = 4 + 31 * column
        ext_pen(style, 5, (0x800000, 0x008000, 0x000080, 0x808000)[column])
        d.add(fixed.Ellipse(*d.rect(left, 4, left + 26, 22)))
        d.add(fixed.Pie(*d.rect(left, 24, left + 26, 44), *d.rect(left + 26, 30, left, 26)))
        d.add(variable.PolyBezier((0, 0, 0, 0), pts((left + 2, 58), (left + 8, 40), (left + 24, 70), (left + 24, 48))))
    # Widened paths filled and clipped by alternation keep the widener's
    # self-overlapping contours.
    d.add(fixed.SetPolyFillMode(ALTERNATE))
    d.brush(BS_SOLID, 0x2060C0)
    for column, style in enumerate((PS_JOIN_MITER | PS_ENDCAP_FLAT, PS_JOIN_ROUND | PS_ENDCAP_ROUND)):
        left = 4 + 32 * column
        ext_pen(style, 7, 0)
        d.add(fixed.BeginPath(), fixed.Ellipse(*d.rect(left, 72, left + 28, 92)), fixed.EndPath(), fixed.WidenPath())
        d.add(fixed.FillPath(0, 0, 0, 0))
    d.pen(PS_SOLID, d.u(7), 0)
    d.add(fixed.BeginPath(), variable.PolyBezier((0, 0, 0, 0), pts((70, 76), (76, 64), (96, 100), (100, 74))))
    d.add(fixed.EndPath(), fixed.WidenPath(), fixed.FillPath(0, 0, 0, 0))
    d.add(fixed.SaveDC())
    ext_pen(PS_JOIN_MITER | PS_ENDCAP_FLAT, 6, 0)
    d.add(fixed.BeginPath(), fixed.Pie(*d.rect(104, 70, 126, 94), *d.rect(126, 82, 104, 70)), fixed.EndPath())
    d.add(fixed.WidenPath(), fixed.SelectClipPath(RGN_COPY))
    d.brush(BS_HATCHED, 0xC02020, HS_DIAGCROSS)
    d.add(fixed.Rectangle(*d.rect(100, 66, 128, 98)))
    d.add(fixed.RestoreDC(-1))
    # Inside-frame pens inset the shapes a path is built from; a box narrower
    # than the pen keeps its full size, and a covered pie adds nothing, so
    # SelectClipPath fails and keeps the clip.
    d.pen(6, d.u(7), 0x008080)  # PS_INSIDEFRAME
    d.brush(BS_SOLID, 0xC0C000)
    d.add(fixed.BeginPath(), fixed.Rectangle(*d.rect(4, 100, 30, 124)), fixed.Ellipse(*d.rect(34, 100, 60, 124)))
    d.add(fixed.Rectangle(*d.rect(64, 100, 69, 124)), fixed.EndPath(), fixed.StrokeAndFillPath(0, 0, 0, 0))
    d.add(fixed.SaveDC(), fixed.IntersectClipRect(*d.rect(72, 98, 126, 126)))
    d.add(fixed.BeginPath(), fixed.Pie(*d.rect(80, 100, 85, 124), *d.rect(85, 100, 80, 110)), fixed.EndPath())
    d.add(fixed.SelectClipPath(RGN_AND))
    d.brush(BS_HATCHED, 0x404040, HS_BDIAGONAL)
    d.add(fixed.Rectangle(*d.rect(70, 96, 128, 128)))
    d.add(fixed.RestoreDC(-1))


def dashed_curves(d):
    """Styled wide pens along curves, widened dashes filled by alternation, inside-frame ArcTo."""

    def pts(*values):
        return tuple((d.u(x), d.u(y)) for x, y in values)

    def ext_pen(style, width, color, user=()):
        d.select(
            lambda slot: bitmaps.ExtCreatePen(
                slot, 0, 0, 0, 0, PS_GEOMETRIC | style, d.u(width), 0, color, 0, tuple(d.u(v) for v in user)
            )
        )

    d.brush(BS_NULL, 0, 0)
    styles = (
        (PS_DASH | PS_JOIN_MITER | PS_ENDCAP_FLAT, ()),
        (PS_DOT | PS_JOIN_BEVEL | PS_ENDCAP_SQUARE, ()),
        (PS_USERSTYLE | PS_JOIN_MITER | PS_ENDCAP_FLAT, (14, 4, 6, 4)),
        (PS_USERSTYLE | PS_JOIN_ROUND | PS_ENDCAP_ROUND, (10, 6)),
    )
    for column, (style, user) in enumerate(styles):
        left = 4 + 31 * column
        ext_pen(style, 4, (0x800000, 0x008000, 0x000080, 0x808000)[column], user)
        d.add(fixed.Ellipse(*d.rect(left, 4, left + 26, 22)))
        d.add(fixed.Pie(*d.rect(left, 24, left + 26, 44), *d.rect(left + 26, 30, left, 26)))
        d.add(variable.PolyBezier((0, 0, 0, 0), pts((left + 2, 58), (left + 8, 40), (left + 24, 70), (left + 24, 48))))
    d.add(fixed.SetPolyFillMode(ALTERNATE))
    d.brush(BS_SOLID, 0x2060C0)
    ext_pen(PS_USERSTYLE | PS_JOIN_MITER | PS_ENDCAP_SQUARE, 6, 0, (20, 8))
    d.add(fixed.BeginPath(), fixed.Ellipse(*d.rect(4, 70, 40, 96)), fixed.EndPath(), fixed.WidenPath())
    d.add(fixed.FillPath(0, 0, 0, 0))
    # ArcTo in a path with an inside-frame pen, both directions, then a box
    # narrower than the pen.
    d.pen(6, d.u(6), 0x008080)  # PS_INSIDEFRAME
    d.brush(BS_SOLID, 0xC0C000)
    for column, direction in enumerate((1, 2)):
        left = 46 + 28 * column
        d.add(fixed.SetArcDirection(direction))
        d.add(fixed.BeginPath(), fixed.MoveToEx(d.u(left), d.u(70)))
        d.add(fixed.ArcTo(*d.rect(left + 2, 70, left + 26, 96), *d.rect(left + 26, 80, left + 2, 72)))
        d.add(fixed.CloseFigure(), fixed.EndPath(), fixed.StrokeAndFillPath(0, 0, 0, 0))
    d.add(fixed.SetArcDirection(1))
    d.add(fixed.BeginPath(), fixed.MoveToEx(d.u(104), d.u(70)))
    d.add(fixed.ArcTo(*d.rect(106, 70, 110, 96), *d.rect(110, 80, 106, 72)), fixed.LineTo(d.u(124), d.u(96)))
    d.add(fixed.EndPath(), fixed.StrokePath(0, 0, 0, 0))
    # Inside-frame chords and arcs in a path, and a covered ellipse.
    d.add(fixed.BeginPath(), fixed.Chord(*d.rect(4, 100, 34, 124), *d.rect(34, 104, 4, 120)))
    d.add(fixed.Arc(*d.rect(38, 100, 68, 124), *d.rect(68, 112, 38, 112)), fixed.CloseFigure())
    d.add(fixed.Ellipse(*d.rect(72, 100, 76, 124)), fixed.EndPath(), fixed.StrokeAndFillPath(0, 0, 0, 0))


TEXT_FACE = "Pillow WMF Test"
# Page units to 0.01 mm on the reference device in MM_TEXT, as GM_COMPATIBLE
# text records carry them.
TEXT_SCALES = (100 * 271 / 1024, 100 * 203 / 768)


def text_font(d, height, name=TEXT_FACE, **fields):
    """Select a controlled font, the layout font by default."""
    face = name.encode("utf-16-le").ljust(64, b"\0")
    font = LogFont(height=height, face_name=face, **{"weight": 400, "quality": 3} | fields)
    return d.select(
        lambda slot: variable.ExtCreateFontIndirectW(slot, font, bytes(256) + struct.pack("<II", 0x08007664, 0))
    )


def ext_text_a(d, x, y, data, *, options=0, rectangle=None, advances=(), mode=1, scales=TEXT_SCALES):
    """An EMR_EXTTEXTOUTA record: bytes, then advances, after the fixed fields.

    Native playback always reads the rectangle field, so it is always written.
    """
    rectangle = rectangle if rectangle is not None else (0, 0, -1, -1)
    start = 8 + 52 + 16
    padded = data + bytes(-len(data) % 4)
    dx_offset = start + len(padded) if advances else 0
    blob = padded + b"".join(struct.pack("<i", value) for value in advances)
    return text.ExtTextOutA((0, 0, -1, -1), mode, *scales, x, y, len(data), start, options, rectangle, dx_offset, blob)


def text_modes(d):
    """Controlled-font ExtTextOutA in compatible and advanced records, with rectangles, advances and alignment."""
    text_font(d, -d.u(12))
    d.add(fixed.SetTextColor(0x802000), fixed.SetBkColor(0xC0E0F0))
    rows = (
        dict(mode=1),
        dict(mode=1, scales=(0.0, 0.0)),
        dict(mode=2, scales=(0.0, 0.0)),
    )
    for row, kwargs in enumerate(rows):
        y = d.u(4 + 18 * row)
        d.add(ext_text_a(d, d.u(4), y, b"AB BA", **kwargs))
        d.add(fixed.SetBkMode(2))  # OPAQUE
        rectangle = d.rect(60, 4 + 18 * row, 120, 18 + 18 * row)
        d.add(
            ext_text_a(
                d,
                d.u(64),
                y,
                b"ABBA",
                options=0x06,
                rectangle=rectangle,
                advances=tuple(d.u(v) for v in (10, 4, 13, 7)),
                **kwargs,
            )
        )
        d.add(fixed.SetBkMode(1))  # TRANSPARENT
    for column, alignment in enumerate((0x18, 0x06, 0x0A)):  # baseline; centre; right bottom
        x = d.u(20 + 40 * column)
        d.add(fixed.SetTextAlign(alignment))
        d.add(fixed.Rectangle(x - d.u(1), d.u(68), x + d.u(1), d.u(70)))
        d.add(ext_text_a(d, x, d.u(70), b"AB"))
    d.add(fixed.SetTextAlign(0))
    # Advanced records follow a non-uniform world scale.
    d.add(fixed.SetWorldTransform(1.5, 0.0, 0.0, 0.75, float(d.u(4)), float(d.u(84))))
    d.add(ext_text_a(d, 0, 0, b"ABA B", mode=2, scales=(0.0, 0.0)))
    d.add(fixed.SetBkMode(2))
    d.add(
        ext_text_a(
            d, d.u(40), d.u(20), b"BA", options=0x02, rectangle=d.rect(38, 18, 60, 40), mode=2, scales=(0.0, 0.0)
        )
    )
    d.add(fixed.ModifyWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1))


def text_double_bytes(d):
    """Double-byte ExtTextOutA text upright and turned, whose advances, single and paired, count bytes.

    Each page sums a pair's two advances, but Johab takes the first ones, a character each.
    """
    d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(0x18))
    dx, dy = (10, 6, 4, 6), (0, 1, 2, -3)
    pairs = tuple(value for pair in zip(dx, dy, strict=True) for value in pair)
    # Each row's baseline, the page's turn in tenths of a degree, and the font's escapement.
    rows = ((14, 0, 0), (34, 300, 0), (66, 900, 0), (122, 0, 300))
    for column, (charset, codec) in enumerate(((129, "cp949"), (130, "johab"))):
        text_bytes = "A\uac00B".encode(codec)
        for y, turn, escapement in rows:
            text_font(d, -12, "Pillow WMF DBCS", charset=charset, escapement=escapement)
            cosine, sine = (0.0, 1.0) if turn == 900 else (math.cos(math.radians(turn / 10)), float(turn == 300) / 2)
            for paired in (False, True):
                x = 5 + 64 * column + 32 * paired
                d.add(fixed.SetWorldTransform(cosine, sine, -sine, cosine, float(x), float(y)))
                options, advances = (0x2000, pairs) if paired else (0, dx)
                d.add(ext_text_a(d, 0, 0, text_bytes, options=options, advances=advances, mode=2, scales=(0.0, 0.0)))


TURNED = (math.cos(math.radians(30)), 0.5, -0.5, math.cos(math.radians(30)))


def text_script_parts(advances):
    """Runs of several scripts under transforms, which the language pack draws in parts over one background.

    The last column goes on from the current position that each run leaves.
    Only explicit advances are drawn along an escapement of their own.
    """
    strings = ("A\uac00B", "A\u4e00\u3042B", "\uac00 BA", "A\uac00\uac00\u0393", "\u0393A\u4e00")

    def draw(d):
        d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE))
        for column, (world, escapement) in enumerate(
            ((TURNED, 0), ((1.0, 0.0, 0.0, 1.0), 300), ((-1.0, 0.0, 0.0, 1.0), 0))
        ):
            if escapement and not advances:
                continue
            text_font(d, -d.u(9), "Pillow WMF DBCS", charset=129, escapement=escapement)
            d.add(fixed.SetTextAlign(0x19 if column == 2 else 0x18))
            for row, string in enumerate(strings):
                x, y = d.u((6, 48, 126)[column]), d.u((9, 23, 14)[column] + 24 * row)
                d.add(fixed.SetWorldTransform(*world, float(x), float(y)))
                steps = tuple(d.u(value) for value in (9, 6, 8, 5)[: len(string)]) if advances else ()
                d.add(fixed.MoveToEx(0, 0))
                d.add(ext_text_w(d, 0, 0, string, advances=steps, mode=2, scales=(0.0, 0.0)))
                if column == 2:
                    d.add(ext_text_w(d, 0, 0, "B", mode=2, scales=(0.0, 0.0)))

    return draw


def text_script_parts_apart(d):
    """Runs of several scripts with natural advances, their glyphs turned apart from the escapement.

    The first column goes on from the current position that each run leaves.
    """
    d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE))
    strings = ("A\uac00B", "A\u4e00\u3042B", "\uac00 BA", "A\uac00\uac00\u0393", "\u0393A\u4e00")
    # Escapements, orientations, alignments, weights and where each run starts.
    columns = (
        (300, 0, 0x19, 400, (4, 22)),
        (0, 300, 0x18, 400, (42, 16)),
        (300, 0, 0x1A, 700, (92, 10)),
        (200, 1100, 0x18, 400, (99, 20)),
    )
    for escapement, orientation, alignment, weight, (left, top) in columns:
        text_font(
            d,
            -d.u(9),
            "Pillow WMF DBCS",
            charset=129,
            escapement=escapement,
            orientation=orientation,
            weight=weight,
        )
        d.add(fixed.SetTextAlign(alignment))
        for row, string in enumerate(strings):
            d.add(fixed.SetWorldTransform(1.0, 0.0, 0.0, 1.0, float(d.u(left)), float(d.u(top + 24 * row))))
            d.add(fixed.MoveToEx(0, 0))
            d.add(ext_text_w(d, 0, 0, string, mode=2, scales=(0.0, 0.0)))
            if alignment & 1:
                d.add(ext_text_w(d, 0, 0, "B", mode=2, scales=(0.0, 0.0)))


def text_lone_scripts(d):
    """Runs of a single script under transforms, which the language pack draws in one call, and Thai among letters."""
    d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(0x18))
    thai, wide = ("Pillow WMF Thai", 222), ("Pillow WMF DBCS", 129)
    rows = (
        (thai, "A\u0e01\u0e1bA", ()),
        (thai, "\u0e1b\u0e01\u0e0d", ()),
        (wide, "\uac00\uac00\uac00", ()),
        (wide, "\u4e00\u4e00\u4e00", ()),
        (wide, "\uac00\uac00\uac00", (9, 6, 5)),
    )
    for column, world in enumerate((TURNED, (-1.0, 0.0, 0.0, 1.0))):
        for row, ((family, charset), string, advances) in enumerate(rows):
            text_font(d, -d.u(11), family, charset=charset)
            x, y = d.u((6, 122)[column]), d.u((9, 14)[column] + 24 * row)
            d.add(fixed.SetWorldTransform(*world, float(x), float(y)))
            steps = tuple(d.u(value) for value in advances)
            d.add(ext_text_w(d, 0, 0, string, advances=steps, mode=2, scales=(0.0, 0.0)))


def text_script_parts_bold(d):
    """Simulated bold in the scripts Uniscribe places glyph by glyph, alone and among letters, under transforms."""
    d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(0x18))
    wide, thai = ("Pillow WMF DBCS", 129), ("Pillow WMF Thai", 222)
    hebrew = ("Pillow WMF Bidi", 177)
    rows = (
        (wide, "A\uac00B", ()),
        (wide, "\uac00\uac00\uac00", ()),
        (thai, "A\u0e01\u0e1b", ()),
        (hebrew, "A\u05d0\u05d1", ()),
        (hebrew, "A\u05d0\u05d1", (9, 6, 8)),
    )
    columns = ((TURNED, 0, (5, 8)), ((-1.0, 0.0, 0.0, 1.0), 0, (76, 13)), ((1.0, 0.0, 0.0, 1.0), 300, (88, 20)))
    for world, escapement, (left, top) in columns:
        for row, ((family, charset), string, advances) in enumerate(rows):
            text_font(d, -d.u(10), family, charset=charset, weight=700, escapement=escapement, orientation=escapement)
            d.add(fixed.SetWorldTransform(*world, float(d.u(left)), float(d.u(top + 24 * row))))
            steps = tuple(d.u(value) for value in advances)
            d.add(ext_text_w(d, 0, 0, string, advances=steps, mode=2, scales=(0.0, 0.0)))


def _placed_text(d, family, size, string, world, x, y, *, options=0, rectangle=None, advances=(), **style):
    text_font(d, -size, family, **style)
    d.add(fixed.SetWorldTransform(*world, float(x), float(y)))
    d.add(
        ext_text_w(d, 0, 0, string, advances=advances, options=options, rectangle=rectangle, mode=2, scales=(0.0, 0.0))
    )


def text_mirrored_bold(d):
    """Letters thinner than a pixel and thicker ones, plain over simulated bold, on a page mirrored across."""
    d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(0x18))
    bidi, controls, mirror = "Pillow WMF Bidi", "Pillow WMF Controls", (-1.0, 0.0, 0.0, 1.0)
    cells = (
        (bidi, 10, "AB", mirror, 14, {}),
        (bidi, 14, "AB", mirror, 36, {}),
        (bidi, 25, "A", mirror, 58, {}),
        (bidi, 10, "\u05d1\u05d0", mirror, 74, {"quality": 4}),
        (bidi, 10, "AB", mirror, 91, {"quality": 5}),
        (bidi, 10, "AB", (-1.0, 0.0, 0.0, -1.0), 108, {}),
        (bidi, 10, "AB", (1.0, 0.0, 0.0, -1.0), 112, {}),
        (controls, 14, "AB", mirror, 20, {}),
        (controls, 14, "\u05d0\u05d1", mirror, 42, {}),
        (controls, 18, "AB", mirror, 69, {"quality": 4}),
        (controls, 14, "AB", mirror, 91, {"quality": 5}),
        (controls, 16, "AB", (-0.4, 0.0, 0.0, 1.0), 104, {}),
        (controls, 16, "AB", (0.4, 0.0, 0.0, 1.0), 110, {}),
    )
    for index, (family, size, string, world, x, style) in enumerate(cells):
        for row in range(2):
            y = 20 + 62 * (index > 6) + 31 * row - (8 if world[3] < 0 else 0)
            _placed_text(d, family, size, string, world, x, y, weight=400 + 300 * row, **style)


def text_mixed_parts(d):
    """Mixed runs drawn in one call or in parts, which cover other pixels before a thin letter and blend otherwise."""
    d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(0x18))
    upright, mirror, alef, bet = (1.0, 0.0, 0.0, 1.0), (-1.0, 0.0, 0.0, 1.0), "\u05d0", "\u05d1"
    strings = (
        ("A" + alef, "A" + alef + "B", "A" + alef + "B" + bet, "A1" + alef, "(" + alef),
        ("AB" + alef, "A" + alef + bet, "A " + alef, "A" + alef + "\u0300", "A" + alef + "."),
    )
    for row, line in enumerate(strings):
        for column, string in enumerate(line):
            _placed_text(d, "Pillow WMF Bidi", 10, string, mirror, 23 + 25 * column, 10 + 15 * row)
    # Smoothed ink blends otherwise in parts, each part's glyphs combined first.
    cells = (
        ("Pillow WMF Controls", "A" + alef, upright, 4, 50, {}),
        ("Pillow WMF Controls", "AB" + alef, mirror, 70, 50, {}),
        ("Pillow WMF Controls", "A" + alef + bet, upright, 80, 50, {}),
        ("Pillow WMF Controls", "A" + alef + bet, upright, 4, 80, {"options": 2, "rectangle": (-2, -18, 40, 6)}),
        ("Pillow WMF Controls", "A\u0750" + alef, upright, 48, 80, {}),
        ("Pillow WMF Controls", "AB" + alef, TURNED, 88, 68, {}),
        ("Pillow WMF Bidi", "A" + alef, upright, 4, 114, {"size": 30}),
        ("Pillow WMF Bidi", "A" + alef + bet, upright, 48, 114, {"size": 30}),
    )
    for family, string, world, x, y, style in cells:
        _placed_text(d, family, style.pop("size", 18), string, world, x, y, quality=4, **style)


def text_control_characters(d):
    """Control characters that the face draws, beside Hebrew and Latin letters, under world transforms."""
    d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(0x18))
    bidi, controls, returns, alef = "Pillow WMF Bidi", "Pillow WMF Controls", "Pillow WMF Returns", "\u05d0"
    strings = (
        (bidi, "A\x1f" + alef, ()),
        (bidi, alef + "\x1f" + alef, ()),
        (bidi, "A\x1f" + alef, (8, 6, 7)),
        (controls, "A\x1f" + alef, ()),
        (controls, "A\x0b" + alef, ()),
        (controls, "A\x01" + alef, ()),
        (controls, "A\x7f" + alef, ()),
        (controls, "A\x85" + alef, ()),
        (controls, "A\x1fB", ()),
        (returns, "A\r" + alef, ()),
    )
    worlds = (
        ((1.0, 0.0, 0.0, 1.0), 2, 0),
        ((1.0, 0.0, 0.0, 1.25), 34, 0),
        ((-1.0, 0.0, 0.0, 1.0), 92, 0),
        (TURNED, 98, -4),
    )
    for world, x, up in worlds:
        for row, (family, string, advances) in enumerate(strings):
            _placed_text(d, family, 9, string, world, x, 12 + 12 * row + up, advances=advances)


def text_separators(d):
    """Control characters in a face that has glyphs for them, beside Hebrew or among Latin letters alone."""
    d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(0x18))
    upright, mirror = (1.0, 0.0, 0.0, 1.0), (-1.0, 0.0, 0.0, 1.0)
    columns = (
        (upright, 2, "\u05d0", ()),
        (upright, 28, "B", ()),
        (upright, 54, "\u05d0", (9, 7, 8)),
        (mirror, 124, "\u05d0", ()),
    )
    for world, x, last, advances in columns:
        for row, character in enumerate("\t\n\r\x1c\x1d\x1e\x1f\x80\x90\x9f"):
            string = "A" + character + last
            _placed_text(d, "Pillow WMF Separators", 10, string, world, x, 10 + 12 * row, advances=advances)


def text_control_advances(d):
    """Explicit advances of Hebrew letters after a control character, drawn or not, and mirrored across."""
    d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(0x18))
    bidi, controls, alef, bet = "Pillow WMF Bidi", "Pillow WMF Controls", "\u05d0", "\u05d1"
    strings = (
        (bidi, "A" + alef, (9, 10)),
        (bidi, "A\x1f" + alef + bet, (9, 6, 10, 11)),
        (bidi, alef + "\x1f" + bet, (9, 6, 10)),
        (bidi, "\x1f" + alef, (6, 10)),
        (bidi, "A\x1fB" + alef, (9, 6, 10, 11)),
        (controls, "A\x1f" + alef, (9, 6, 10)),
        (controls, "A\x0b" + alef, (9, 6, 10)),
        (controls, "A\x01" + alef + bet, (9, 6, 10, 11)),
        (controls, alef + "\x7f" + bet, (9, 6, 10)),
        ("Pillow WMF Returns", "A\r" + alef, (9, 6, 10)),
    )
    for world, x in (((1.0, 0.0, 0.0, 1.0), 4), ((-1.0, 0.0, 0.0, 1.0), 124)):
        for row, (family, string, advances) in enumerate(strings):
            _placed_text(d, family, 10, string, world, x, 10 + 12 * row, advances=advances)


def arabic_separators(d):
    """Separators and other control characters among Arabic letters, in a face that has glyphs for them."""
    d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(0x18))
    first, second, upright = "\u0750", "\u0751", (1.0, 0.0, 0.0, 1.0)
    columns = ((upright, 2, ()), (upright, 36, (9, 7, 10)), ((-1.0, 0.0, 0.0, 1.0), 122, (9, 7, 10)))
    for world, x, advances in columns:
        for row, character in enumerate("\x1f\x85\x01\x0b"):
            for pair, (left, right) in enumerate(((first, second), ("A", first))):
                string = left + character + right
                _placed_text(
                    d, "Pillow WMF Controls", 10, string, world, x, 12 + 15 * row + 60 * pair, advances=advances
                )


def arabic_deleted(d):
    """Arabic runs whose only letter the font replaces by no glyph, which GDI leaves, alone and between others.

    On a background, with advances, underlined, turned, aligned, and with the letter after them where they leave the
    current position.
    """
    noon, between, upright = "\u0751", "A\u0751A", (1.0, 0.0, 0.0, 1.0)
    update, right, centre = 1, 2, 6
    d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE))
    # The string, its advances, the alignment beside the baseline's, and what else tells it apart.
    cells = (
        (noon, (), 0, {}),
        (noon, (14,), 0, {}),
        (between, (), 0, {}),
        (between, (10, 9, 12), 0, {}),
        ("A\u0751", (), 0, {}),
        ("\u0751A", (), 0, {}),
        (noon, (14,), 0, {"underline": True}),
        (between, (), 0, {"underline": True}),
        (noon, (), update, {}),
        (noon, (14,), update, {}),
        (between, (), update, {}),
        (between, (10, 9, 12), update, {}),
        (noon, (14,), right, {}),
        (between, (10, 9, 12), centre, {}),
    )
    family = "Pillow WMF Turned Deletion"
    for index, (string, advances, alignment, style) in enumerate(cells):
        x, y = 4 + 64 * (index % 2), 12 + 15 * (index // 2)
        x += {right: 40, centre: 26}.get(alignment, 0)
        d.add(fixed.SetTextAlign(0x18 | alignment), fixed.MoveToEx(0, 0))
        _placed_text(d, family, 12, string, upright, x, y, advances=advances, **style)
        if alignment == update:
            d.add(ext_text_w(d, 0, 0, "A", mode=2, scales=(0.0, 0.0)))
    d.add(fixed.SetTextAlign(0x18))
    # Filled rectangles, then text turned with the page.
    _placed_text(d, family, 12, noon, upright, 4, 117, options=ETO_OPAQUE, rectangle=(2, -9, 20, 3), advances=(14,))
    down = (0.0, 1.0, -1.0, 0.0)
    _placed_text(d, family, 12, noon, down, 40, 106, advances=(14,))
    _placed_text(d, family, 12, noon, down, 56, 106)
    _placed_text(d, family, 12, between, down, 66, 96, advances=(10, 9, 12))
    d.add(fixed.SetBkMode(TRANSPARENT))
    _placed_text(d, family, 12, between, upright, 86, 117, advances=(10, 9, 12))


def text_part_widths(d):
    """The widths of Latin parts beside a control character, whose letters' fractions of a pixel add up, mirrored."""
    d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(0x18))
    strings = ("\x01BBBB", "\x01AAAA", "\x01ABAB", "BBBB\x01", "A\x1fBBB", "\u05d0BBBB", "BBBB", "AAAA")
    for size, scale, x in ((8, -1.0, 30), (12, -1.0, 68), (12, -1.25, 124)):
        for row, string in enumerate(strings):
            _placed_text(d, "Pillow WMF Controls", size, string, (scale, 0.0, 0.0, 1.0), x, 13 + 15 * row)


def text_mirrored_edges(d):
    """Strokes thinner than a pixel with an edge on a line of pixel centres, mirrored each way."""
    d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(0x18))
    worlds = (
        ((-1.0, 0.0, 0.0, 1.0), 30, 8),
        ((1.0, 0.0, 0.0, -1.0), 34, 0),
        ((0.0, 1.0, 1.0, 0.0), 68, 0),
        ((0.0, -1.0, -1.0, 0.0), 108, 14),
    )
    for world, x, down in worlds:
        for row, character in enumerate("\x01\x0b\x0c\x7f"):
            for size, below in ((9, 0), (5, 64)):
                _placed_text(d, "Pillow WMF Controls", size, character + "AB", world, x, 2 + 16 * row + down + below)


def text_slants(d):
    """Simulated italic and bold italic, unsmoothed and smoothed, in a face with instructions."""
    d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE))
    cells = (
        ("A", 29, {}, (4, 2)),
        ("A", 37, {"weight": 700}, (30, 2)),
        ("AB", 29, {"quality": 4}, (62, 2)),
        ("A", 33, {"quality": 4, "weight": 700}, (100, 2)),
        ("AB", 29, {"quality": 5}, (4, 46)),
        ("A", 33, {"quality": 5, "weight": 700}, (46, 46)),
    )
    for string, height, style, (x, y) in cells:
        text_font(d, -d.u(height), "Pillow WMF Test Rounded", italic=1, **style)
        d.add(ext_text_w(d, d.u(x), d.u(y), string))


def text_stretched_ems(d):
    """Text that the world stretches and mirrors, or turns by a quarter, in a font that asks for whole pixels per em,
    at ems with a fraction of a pixel across and down: a row to each transform and quality."""
    ems = {
        3: ((9.8, 13.0), (15.9, 12.5), (9.9, 13.4), (13.5, 13.2), (10.4, 14.3), (9.7, 12.5), (14.2, 15.3), (14.5, 9.6)),
        4: (
            (9.9, 21.2),
            (19.9, 18.1),
            (14.6, 18.6),
            (16.5, 20.7),
            (16.8, 19.4),
            (12.4, 18.2),
            (9.5, 17.9),
            (14.5, 18.6),
        ),
        5: (
            (15.1, 12.4),
            (10.6, 9.8),
            (15.8, 13.7),
            (13.3, 11.4),
            (9.4, 10.1),
            (13.8, 13.7),
            (9.8, 13.7),
            (11.4, 11.3),
        ),
    }
    rows = (
        *(("flipped", 3), ("flipped", 4), ("flipped", 5), ("left", 3)),
        *(("left", 4), ("left", 5), ("over", 5), ("right", 4)),
    )
    d.add(fixed.SetTextAlign(24), fixed.SetBkMode(1))
    for row, (turn, quality) in enumerate(rows):
        text_font(d, -20, "Pillow WMF Test Rounded", quality=quality)
        for column, pixels in enumerate(ems[quality]):
            x, y = (em / 20 for em in pixels)
            (left, top), matrix = {
                "left": ((15, 13), (0.0, -x, y, 0.0)),
                "right": ((1, 2), (0.0, x, -y, 0.0)),
                "over": ((13, 1), (-x, 0.0, 0.0, -y)),
                "flipped": ((2, 1), (x, 0.0, 0.0, -y)),
            }[turn]
            d.add(fixed.SetWorldTransform(*matrix, float(d.u(left + 16 * column)), float(d.u(top + 16 * row))))
            d.add(ext_text_w(d, 0, 0, "A", mode=2, scales=(0.0, 0.0)))
    d.add(fixed.SetWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0))


def text_turning_runs(d):
    """Runs of Arabic, Hebrew and Latin whose readings change, and runs in parts with a negative width."""
    d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE))
    text_font(d, -d.u(12), "Pillow WMF Controls")
    rightward = ("\u05d0A\u0750", "\u05d0A\u05d1\u0750", "\u05d1B\u05d0\u0750")
    leftward = ("B\u05d0\u0750", "\u0750A\u05d0", "A\u05d0B\u0750", "A\u05d0 \u0750")
    for column, (reading, strings) in enumerate(((0, rightward), (0x100, leftward))):
        d.add(fixed.SetTextAlign(reading))
        for row, string in enumerate(strings):
            x, y = d.u(4 + 62 * column), d.u(2 + 16 * row)
            d.add(ext_text_w(d, x, y, string, advances=(d.u(14),) * len(string)))
    # Punctuation at either end of letters takes its place from what comes before it.
    for string, x, y in (("-A\u0750", 2, 50), ("\u0750A-", 33, 50), ("\u0750\u05d0.", 97, 68)):
        d.add(ext_text_w(d, d.u(x), d.u(y), string, advances=(d.u(9),) * 3))
    text_font(d, -d.u(12), "Pillow WMF Bidi", charset=177)
    cells = (
        (" 1A", (0, -10, 5), 0x100, (20, 68)),
        ("AB ", (-6, -7, -8), 0x100, (56, 68)),
        (" A\u05d0", (-12, 2, 0), 0x100, (84, 68)),
        ("AB ", (-6, -7, -8), 0x102, (20, 88)),
        (" A\u05d0", (-12, 2, 0), 0x102, (56, 88)),
        ("AB ", (-6, -7, -8), 0x106, (84, 88)),
    )
    for string, advances, alignment, (x, y) in cells:
        d.add(fixed.SetTextAlign(alignment))
        d.add(ext_text_w(d, d.u(x), d.u(y), string, advances=tuple(d.u(value) for value in advances)))
    d.add(fixed.SetTextAlign(0x100))
    for column, (string, advances, _, _) in enumerate(cells[:3]):
        d.add(fixed.SetWorldTransform(*TURNED, float(d.u(24 + 28 * column)), float(d.u(108))))
        steps = tuple(d.u(value) for value in advances)
        d.add(ext_text_w(d, 0, 0, string, advances=steps, mode=2, scales=(0.0, 0.0)))


def text_backward_boxes(d):
    """Opaque runs whose letters step back behind their start, upright, mirrored and turned, in each smoothing."""
    d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(0x18))
    worlds = ((1.0, 0.0, 0.0, 1.0), (-1.0, 0.0, 0.0, 1.0), (0.0, 1.0, -1.0, 0.0), TURNED)
    runs = (("AB", (-9, 14)), ("AB", (6, -13)), ("A B", (4, -9, -4)))
    for column, world in enumerate(worlds):
        for row, (quality, (string, advances)) in enumerate(itertools.product((3, 5), runs)):
            text_font(d, -12, "Pillow WMF Controls", quality=quality)
            d.add(fixed.SetWorldTransform(*world, 14.0 + 32 * column, 14.0 + 21 * row))
            d.add(ext_text_w(d, 0, 0, string, advances=advances, mode=2, scales=(0.0, 0.0)))


def text_apart_boxes(d):
    """Opaque runs placed glyph by glyph: turned apart from their glyphs, or by paired advances under a transform."""
    d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(0x18))
    upright = (1.0, 0.0, 0.0, 1.0)
    columns = (
        (upright, 300, 0, (4, 20)),
        (upright, 0, 900, (12, 16)),
        (upright, 200, 1100, (12, 20)),
        (TURNED, 0, 0, (6, 9)),
        ((-1.0, 0.0, 0.0, 1.0), 0, 0, (22, 16)),
    )
    rows = (
        ({}, ()),
        ({"weight": 700}, (9, 7)),
        ({"italic": 1}, (9, 2, 6, -3)),
        ({"quality": 4}, (8, 1, 7, 2)),
        ({"quality": 5}, (8, -1, 7, 3)),
    )
    for column, (world, escapement, orientation, (left, top)) in enumerate(columns):
        for row, (fields, advances) in enumerate(rows):
            if len(advances) != 4 and column > 2:
                advances = (7, 1, 8, -2)
            text_font(d, -d.u(10), escapement=escapement, orientation=orientation, **fields)
            d.add(fixed.SetWorldTransform(*world, float(d.u(left + 25 * column)), float(d.u(top + 25 * row))))
            steps = tuple(d.u(value) if value > 0 else -d.u(-value) for value in advances)
            options = 0x2000 if len(steps) == 4 else 0
            d.add(ext_text_a(d, 0, 0, b"AB", options=options, advances=steps, mode=2, scales=(0.0, 0.0)))


def text_apart_ink(d):
    """Opaque runs along another escapement, whose boxes hold their glyphs' ink, at several sizes and turns."""
    d.add(fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(0x18))
    rows = (
        ("Pillow WMF Test", 3),
        ("Pillow WMF Test", 4),
        ("Pillow WMF Test", 5),
        ("Pillow WMF Test Hinted", 3),
        ("Pillow WMF Test Hinted", 5),
    )
    # Heights, the glyphs' orientations, whether the page is mirrored, and where each run starts.
    columns = ((11, 0, False, (3, 20)), (13, 0, False, (3, 20)), (11, 900, False, (9, 14)), (13, 900, False, (9, 14)))
    columns += ((13, 0, True, (24, 20)),)
    for column, (height, orientation, mirrored, (left, top)) in enumerate(columns):
        for row, (family, quality) in enumerate(rows):
            escapement = 0 if orientation else 300
            text_font(d, -d.u(height), family, escapement=escapement, orientation=orientation, quality=quality)
            x, y = float(d.u(left + 25 * column)), float(d.u(top + 25 * row))
            d.add(fixed.SetWorldTransform(-1.0 if mirrored else 1.0, 0.0, 0.0, 1.0, x, y))
            d.add(ext_text_a(d, 0, 0, b"AB", mode=2, scales=(0.0, 0.0)))


def ext_text_w(d, x, y, string, *, options=0, rectangle=None, advances=(), mode=1, scales=TEXT_SCALES):
    """An EMR_EXTTEXTOUTW record with its fixed rectangle field."""
    rectangle = rectangle if rectangle is not None else (0, 0, -1, -1)
    data = string.encode("utf-16-le")
    start = 8 + 52 + 16
    padded = data + bytes(-len(data) % 4)
    dx_offset = start + len(padded) if advances else 0
    blob = padded + b"".join(struct.pack("<i", value) for value in advances)
    chars = len(data) // 2
    return text.ExtTextOutW((0, 0, -1, -1), mode, *scales, x, y, chars, start, options, rectangle, dx_offset, blob)


def poly_text(cls, entries, *, mode=1, scales=TEXT_SCALES, unit=2):
    """A PolyTextOut record; each entry is (x, y, data, options, rectangle, advances or None for offset 0).

    Playback always reads an entry's advances.
    """
    cursor = 8 + 32 + 40 * len(entries)
    blob = b""
    texts = []
    for x, y, data, options, rectangle, advances in entries:
        string_offset = cursor + len(blob) if data else 0
        blob += data + bytes(-len(data) % 4)
        dx_offset = 0
        if advances is not None:
            dx_offset = cursor + len(blob)
            blob += b"".join(struct.pack("<i", value) for value in advances)
        texts.append(text.EmrText(x, y, len(data) // unit, string_offset, options, rectangle, dx_offset))
    return cls((0, 0, -1, -1), mode, *scales, tuple(texts), blob)


def text_records(d):
    """Unicode ExtTextOutW, PolyTextOutA/W and SmallTextOut with the controlled encoding font."""
    face = "Pillow WMF Encoding".encode("utf-16-le").ljust(64, b"\0")
    font = LogFont(height=-d.u(12), weight=400, quality=3, face_name=face)
    d.select(lambda slot: variable.ExtCreateFontIndirectW(slot, font, bytes(256) + struct.pack("<II", 0x08007664, 0)))
    d.add(fixed.SetTextColor(0x802000), fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(1))
    word = "A\u00e9\u20ac\u0416B"
    d.add(ext_text_w(d, d.u(4), d.u(4), word))
    d.add(ext_text_w(d, d.u(64), d.u(4), word, advances=tuple(d.u(v) for v in (12, 6, 14, 9, 10))))
    d.add(ext_text_w(d, d.u(4), d.u(20), word, mode=2, scales=(0.0, 0.0)))
    # ETO_NO_RECT leaves the fixed layout, rectangle included, in place.
    narrow = ext_text_a(d, d.u(64), d.u(20), b"A\xe9B", options=0x100, advances=tuple(d.u(v) for v in (9, 13, 9)))
    d.add(narrow)
    w = lambda value: value.encode("utf-16-le")  # noqa: E731
    d.add(fixed.SetBkMode(2))
    d.add(
        poly_text(
            text.PolyTextOutW,
            (
                (d.u(4), d.u(36), w("B\u0416A"), 0, (0, 0, -1, -1), tuple(d.u(v) for v in (8, 12, 8))),
                (d.u(40), d.u(36), w("\u20acA"), 0x02, d.rect(38, 36, 60, 50), tuple(d.u(v) for v in (14, 9))),
                (d.u(64), d.u(36), b"", 0x02, d.rect(64, 38, 72, 46), ()),
            ),
        )
    )
    d.add(fixed.SetBkMode(1))
    d.add(
        poly_text(
            text.PolyTextOutA,
            (
                (d.u(80), d.u(36), b"\xe9A", 0x100, (0, 0, -1, -1), (d.u(8), d.u(8))),
                (d.u(100), d.u(36), b"BA", 0, (0, 0, -1, -1), (d.u(9), d.u(9))),
            ),
            unit=1,
        )
    )
    # Small records widen 8-bit characters to UTF-16 code units.
    small = text.SmallTextOut
    d.add(small(d.u(4), d.u(54), 0x300, 1, *TEXT_SCALES, None, b"A\xe9B", None))
    d.add(fixed.SetBkMode(2))
    d.add(small(d.u(40), d.u(54), 0x002, 1, *TEXT_SCALES, d.rect(40, 54, 70, 68), w("\u0416\u20ac")))
    d.add(fixed.SetBkMode(1))
    d.add(small(d.u(80), d.u(54), 0x100, 2, 0.0, 0.0, None, w("BA\u00e9")))
    # Current-position output: ExtTextOutW, then PolyTextOutW.
    d.add(fixed.SetTextAlign(1), fixed.MoveToEx(d.u(4), d.u(72)))
    d.add(ext_text_w(d, 0, 0, "AB"))
    d.add(
        poly_text(
            text.PolyTextOutW,
            (
                (0, 0, w("BA"), 0, (0, 0, -1, -1), (d.u(9), d.u(9))),
                (d.u(90), d.u(90), w("A"), 0, (0, 0, -1, -1), (d.u(9),)),
            ),
        )
    )
    d.add(ext_text_w(d, 0, 0, "\u0416"))
    d.add(fixed.SetTextAlign(0))
    # A zero advance offset addresses the record's own header.
    d.add(poly_text(text.PolyTextOutW, ((d.u(4), d.u(88), w("AB"), 0, (0, 0, -1, -1), None),)))


def text_small(indexed):
    def drawing(d):
        """SmallTextOut in 16 and in 8 bits, with and without a rectangle, beside the same run as ExtTextOutW.

        It is of characters, or of the glyph indices of the same ones. The last
        row then has some past the face's, which as characters are letters.
        """
        text_font(d, -d.u(14), "Pillow WMF Encoding")
        d.add(fixed.SetTextColor(0x802000), fixed.SetBkColor(0xC0E0F0))
        opaque, clipped, no_rectangle, eight_bits = 0x02, 0x04, 0x100, 0x200
        rows = (
            ((2, 3, 1, 2), 0, 1),
            ((3, 2, 3), opaque, 1),
            ((2, 2, 3), clipped, 1),
            ((3, 3, 2), 0, 2),
            ((2, 3, 3), opaque | clipped, 2),
            ((0x41, 3, 0x42), 0, 2),
        )
        characters = {1: " ", 2: "A", 3: "B", 0x41: "\xe9", 0x42: "A"}
        for row, (glyphs, options, background) in enumerate(rows):
            d.add(fixed.SetBkMode(background))
            y = 3 + 21 * row
            words = "".join(map(chr if indexed else characters.get, glyphs))
            options |= 0x10 if indexed else 0
            for column, small in enumerate((None, 0, eight_bits, no_rectangle, no_rectangle | eight_bits)):
                x = 2 + 25 * column
                rectangle = d.rect(x + 3, y + 2, x + 22, y + 10)
                if small is None:
                    d.add(ext_text_w(d, d.u(x), d.u(y), words, options=options, rectangle=rectangle))
                    continue
                data = words.encode("latin-1" if small & eight_bits else "utf-16-le")
                bounds = None if small & no_rectangle else rectangle
                d.add(text.SmallTextOut(d.u(x), d.u(y), options | small, 1, *TEXT_SCALES, bounds, data))

    return drawing


def text_transforms(d):
    """Controlled-font text under non-uniform, mirrored and rotating world transforms, in both record modes."""
    d.add(fixed.SetTextColor(0x802000), fixed.SetBkMode(1))
    transforms = (
        (1.5, 0.0, 0.0, 0.75),  # non-uniform
        (-1.0, 0.0, 0.0, 1.0),  # mirrored
        (0.9, 0.4, -0.4, 0.9),  # rotating
        (1.0, 0.0, 0.45, 1.0),  # shearing
    )
    for row, matrix in enumerate(transforms):
        for column, (mode, scales, escapement) in enumerate(
            ((1, TEXT_SCALES, 0), (1, (13.0, 40.0), 0), (2, (0.0, 0.0), 0), (1, TEXT_SCALES, 300))
        ):
            text_font(d, -d.u(10), escapement=escapement, orientation=escapement)
            x = 6 + 31 * column + (24 if matrix[0] < 0 else 0)
            d.add(fixed.SetWorldTransform(*matrix, float(d.u(x)), float(d.u(6 + 31 * row))))
            d.add(ext_text_a(d, 0, 0, b"AB A", mode=mode, scales=scales))
            d.add(fixed.ModifyWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1))


def text_transform_styles(d):
    """Opaque, decorated, current-position, paired-advance and synthetic text under rotation, shear and mirroring."""
    d.add(fixed.SetTextColor(0x802000), fixed.SetBkColor(0xC0E0F0))
    transforms = ((0.9, 0.4, -0.4, 0.9), (1.0, 0.0, 0.45, 1.0), (-1.0, 0.0, 0.0, 1.0))
    rows = (
        ("opaque", {}, 1),
        ("decorated", {"underline": 1, "strikeout": 1}, 1),
        ("current-position", {}, 1),
        ("paired", {}, 1),
        ("synthetic", {"weight": 700, "italic": 1}, 1),
        ("escapement", {"escapement": 300}, 2),
        ("default-height", {}, 1),
    )
    for column, matrix in enumerate(transforms):
        for row, (kind, fields, mode) in enumerate(rows):
            scales = TEXT_SCALES if mode == 1 else (0.0, 0.0)
            height = 0 if kind == "default-height" else -d.u(8)
            text_font(d, height, **fields)
            x = 6 + 42 * column + (30 if matrix[0] < 0 else 0)
            d.add(fixed.SetWorldTransform(*matrix, float(d.u(x)), float(d.u(4 + 17 * row))))
            if kind == "opaque":
                d.add(fixed.SetBkMode(2))
                d.add(ext_text_a(d, 0, 0, b"AB A", mode=mode, scales=scales))
                d.add(fixed.SetBkMode(1))
            elif kind == "current-position":
                d.add(fixed.SetTextAlign(1), fixed.MoveToEx(0, 0))
                d.add(ext_text_a(d, 0, 0, b"AB", mode=mode, scales=scales))
                d.add(ext_text_a(d, 0, 0, b"BA", mode=mode, scales=scales))
                d.add(fixed.SetTextAlign(0))
            elif kind == "paired":
                pairs = tuple(d.u(v) for v in (7, 2, 9, -3, 6, 4))
                d.add(ext_text_a(d, 0, 0, b"ABA", options=0x2000, advances=pairs, mode=mode, scales=scales))
            else:
                d.add(ext_text_a(d, 0, 0, b"AB A", mode=mode, scales=scales))
            d.add(fixed.ModifyWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1))


def _float(bits):
    return struct.unpack("<f", struct.pack("<I", bits))[0]


def text_record_scales(d):
    """The scales of GM_COMPATIBLE text records at the ends of what a float holds, and in GM_ADVANCED ones.

    Some writers leave the frame's size there as whole numbers, 2540 by 4572,
    which read as floats are far below the smallest normal one.
    """
    d.add(fixed.SetTextColor(0x802000), fixed.SetBkMode(1))
    whole, least = (_float(2540), _float(4572)), _float(0x00800000)
    nan, inf = math.nan, math.inf
    cells = (
        (1.0, 1.8),
        whole,
        (least, 1.5 * least),
        (least / 2, 1.5 * least / 2),
        (_float(10), _float(18)),
        (_float(18), _float(10)),
        (least / 2, 1.5 * least),
        (1.5 * least / 2, least),
        (least, 1.5 * least / 2),
        (1.0, whole[1]),
        (whole[0], 1.0),
        (0.0, 1.8),
        (1.8, 0.0),
        (-0.0, 1.8),
        (0.0, whole[1]),
        (-1.0, 1.8),
        (1.0, -1.8),
        (-1.0, -1.8),
        (-whole[0], whole[1]),
        (whole[0], -whole[1]),
        (1e30, 1.5e30),
        (inf, 1.0),
        (1.0, inf),
        (inf, inf),
        (nan, 1.0),
        (1.0, nan),
        (nan, nan),
    )
    rows = [({}, 1, scales) for scales in cells]
    rows += [({"width": d.u(4)}, 1, whole), ({"width": d.u(4)}, 1, (1.0, 1.8))]
    rows += [({"name": "Pillow WMF Several"}, 1, scales) for scales in ((1.0, 1.8), whole, (-whole[0], whole[1]))]
    rows += [({}, 2, scales) for scales in (whole, (-1.0, 1.8), (inf, 1.0), (nan, nan))]
    for index, (fields, mode, scales) in enumerate(rows):
        row, column = divmod(index, 4)
        text_font(d, -d.u(10), **fields)
        d.add(ext_text_a(d, d.u(4 + 32 * column), d.u(2 + 14 * row), b"AB", mode=mode, scales=scales))


ARABIC_FACE, ARABIC_MARKS_FACE = "Pillow WMF Arabic", "Pillow WMF Arabic Marks"
BEH, HEH, LAM_ALEF, FATHA, SHADDA, KASRA = "\u0628", "\u0647", "\u0644\u0627", "\u064e", "\u0651", "\u0650"


# The worlds Arabic is drawn under, and the height it takes in each, at either
# scale. Uniscribe keeps a font's widths for every DC whose text metrics
# agree, whatever the world, so no size serves two worlds. At these, too, no
# edge of a glyph lies within a 64th of a pixel centre.
ARABIC_WORLDS = ((1.5, 0.0, 0.0, 0.75), (-1.0, 0.0, 0.0, 1.0), (0.9, 0.4, -0.4, 0.9), (1.0, 0.0, 0.45, 1.0))
ARABIC_SIZES = ((11, 7), (17, 8), (13, 4), (12, 5))
ARABIC_RECORD_SIZES = ((15, 7), (17, 8), (13, 6), (16, 5))


def arabic_size(d, sizes):
    return sizes[d.extent != 128]


def arabic_rows(d, faces, sizes, mode, scales):
    """A word and a mixed run, natural and stretched by kashidas, under each of the Arabic worlds."""
    d.add(fixed.SetTextColor(0x802000), fixed.SetBkMode(1), fixed.SetTextAlign(24))
    word, mixed = HEH + BEH * 2, "A " + BEH * 2
    for row, (matrix, face, size) in enumerate(zip(ARABIC_WORLDS, faces, sizes, strict=True)):
        size = arabic_size(d, size)
        # Over the widths at this size, the letters leave room for kashidas.
        stretched = tuple(round(size * share) for share in (0.6, 0.3, 1.1, 1.2))
        for column, (string, advances) in enumerate(((word, ()), (mixed, stretched), (mixed, ()))):
            text_font(d, -size, face)
            x = (3, 30, 88)[column] + (28 + 12 * (column == 1) if matrix[0] < 0 else 0)
            d.add(fixed.SetWorldTransform(*matrix, float(d.u(x)), float(d.u(18 + 31 * row))))
            d.add(ext_text_w(d, 0, 0, string, advances=advances, mode=mode, scales=scales))
            d.add(fixed.ModifyWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1))


def arabic_transforms(d):
    """Arabic, natural and stretched by kashidas, under world transforms."""
    faces = (ARABIC_FACE, ARABIC_FACE, ARABIC_MARKS_FACE, ARABIC_MARKS_FACE)
    arabic_rows(d, faces, ARABIC_SIZES, 2, (0.0, 0.0))


def arabic_record_transforms(d):
    """The same from GM_COMPATIBLE records, whose scales the font follows."""
    faces = (ARABIC_MARKS_FACE, ARABIC_MARKS_FACE, ARABIC_FACE, ARABIC_FACE)
    arabic_rows(d, faces, ARABIC_RECORD_SIZES, 1, TEXT_SCALES)


def arabic_transform_styles(d):
    """Opaque, underlined, aligned, current-position, escaped and mark-placed Arabic under rotation and shear."""
    d.add(fixed.SetTextColor(0x802000), fixed.SetBkColor(0xC0E0F0))
    mixed = "A " + BEH * 2
    for column, (matrix, size) in enumerate(zip(ARABIC_WORLDS[2:], ARABIC_SIZES[2:], strict=True)):
        size = arabic_size(d, size)
        spaced = tuple(round(size * share) for share in (0.6, 0.3, 1.1, 1.2))
        rows = (
            ({}, 2, 24, mixed, spaced),
            ({"underline": 1}, 1, 24, BEH * 3, ()),
            ({}, 1, 26, mixed, ()),
            ({}, 1, 25, mixed, spaced),
            ({"escapement": 300}, 1, 24, mixed, ()),
            ({}, 1, 24, HEH * 2 + SHADDA + FATHA + LAM_ALEF + KASRA, ()),
        )
        for row, (fields, background, alignment, string, advances) in enumerate(rows):
            text_font(d, -size, ARABIC_MARKS_FACE, **fields)
            x = 6 + 63 * column + (40 if alignment == 26 else 0)
            d.add(fixed.SetWorldTransform(*matrix, float(d.u(x)), float(d.u(14 + 19 * row))))
            d.add(fixed.SetBkMode(background), fixed.SetTextAlign(alignment), fixed.MoveToEx(0, 0))
            d.add(ext_text_w(d, 0, 0, string, advances=advances, mode=2, scales=(0.0, 0.0)))
            if alignment & 1:
                d.add(ext_text_w(d, 0, 0, BEH, mode=2, scales=(0.0, 0.0)))
            d.add(fixed.ModifyWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1))


def arabic_numbers(d):
    """Arabic-Indic digits beside letters, Latin text and European digits, read both ways, natural and spaced."""
    d.add(fixed.SetTextColor(0x802000), fixed.SetBkMode(1), fixed.SetTextAlign(24))
    text_font(d, -d.u(16), ARABIC_MARKS_FACE)
    runs = (BEH + "\u0661\u0663", "\u0665 " + BEH * 2, "A\u0662" + BEH, BEH + "\u0661+\u0662 12")
    for row, string in enumerate(runs):
        for column, options in enumerate((0, 0x80)):
            x, y = d.u(4 + 62 * column), d.u(16 + 31 * row)
            d.add(ext_text_w(d, x, y, string, options=options))
            advances = tuple(d.u(11 - index % 3) for index in range(len(string)))
            d.add(ext_text_w(d, x, y + d.u(14), string, options=options, advances=advances))


def syriac(d):
    """Syriac joined, marked, among Latin and digits and read either way, natural and spaced.

    The face's bars tell each form by its height. The last rows have Alaph after each kind of letter that does not
    join it, within the text and at its end, with marks, joiners and what ends a word beside it.
    """
    d.add(fixed.SetTextColor(0x802000), fixed.SetBkMode(1), fixed.SetTextAlign(24))
    alaph, beth, dalath, waw, lamadh, pthaha = "\u0710\u0712\u0715\u0718\u0720\u0730"
    abbreviation, stop, forced = "\u070f", "\u0700", "\u202d"
    word = beth + lamadh + beth + alaph + " " + beth + " " + dalath + alaph
    ends = beth + alaph + beth + " " + alaph * 2 + " " + lamadh + alaph
    marked = beth + pthaha + lamadh + pthaha + beth + " " + pthaha + beth
    mixed = f"A {beth}{lamadh}{alaph} 1{beth}"
    signs = f"{abbreviation}{beth}{lamadh}{stop} {beth}\u200d {beth}\u200c{beth}"
    after = f"{waw}{alaph} {beth}{waw}{alaph} {waw}{alaph}"
    alaphs = f"{dalath}{alaph} {beth}{alaph}{alaph} {alaph}{alaph}"
    points = f"{pthaha}{beth} {waw}{pthaha}{alaph} {waw}{alaph}{pthaha}"
    joiners = f"{waw}\u200c{alaph} {beth}\u200c{alaph} \u200d{alaph}"
    stops = f"{waw}{alaph}{stop} {dalath}{alaph}1 {waw}{alaph}{beth}"
    # For each column a string, its options and whether it is spaced.
    rows = (
        ((word, 0, False), (word, 0, True)),
        ((ends, 0, False), (ends, 0, True)),
        ((marked, 0, False), (marked, 0, True)),
        ((mixed, 0, False), (mixed, 0x80, False)),
        ((mixed, 0, True), (mixed, 0x80, True)),
        ((signs, 0, False), (forced + beth + lamadh + pthaha + beth, 0, False)),
        ((after, 0, False), (alaphs, 0, False)),
        ((points, 0, False), (points, 0, True)),
        ((joiners, 0, False), (stops, 0, False)),
    )
    text_font(d, -d.u(10), "Pillow WMF Syriac")
    for row, columns in enumerate(rows):
        for column, (string, options, spaced) in enumerate(columns):
            advances = tuple(d.u(8 - index % 3) for index in range(len(string))) if spaced else ()
            d.add(ext_text_w(d, d.u(3 + 62 * column), d.u(11 + 14 * row), string, options=options, advances=advances))


def script_cells(d, rows):
    """Rows of two texts each, of a face, a string, and how it is drawn if not as it stands."""
    d.add(fixed.SetTextColor(0x802000), fixed.SetBkMode(1), fixed.SetTextAlign(24))
    for row, columns in enumerate(rows):
        for column, (face, string, *options) in enumerate(columns):
            how = options[0] if options else {}
            count = len(string.encode("utf-16-le")) // 2
            steps = how.get("steps") or ([8 - index % 3 for index in range(count)] if how.get("spaced") else ())
            turn, size = how.get("turn", 0), how.get("size", 10)
            text_font(d, -d.u(size), face, escapement=turn, orientation=turn)
            if spread := how.get("spread", 0):
                d.add(fixed.SetTextJustification(d.u(spread), string.count(" ")))
            x, y, advances = d.u(3 + 62 * column), d.u(11 + 14 * row), tuple(map(d.u, steps))
            d.add(ext_text_w(d, x, y, string, options=how.get("options", 0), advances=advances))
            if spread:
                d.add(fixed.SetTextJustification(0, 0))


def letter_forms(d):
    """Letters that a face deletes in 13 scripts, and Syriac and Arabic in one face.

    Of each script the first letter takes another form, and two of them join. The Syriac has Alaph after two letters
    that do not join it, marks and letters of either script beside the other's, and letters of the Syriac Supplement.
    The Arabic begins with marks, natural and spaced.
    """
    alaph, beth, dalath, waw = "\u0710\u0712\u0715\u0718"
    beh, alef, tatweel, fatha, shadda = "\u0628\u0627\u0640\u064e\u0651"
    nya, ja, ra = "\u0860\u0861\u0867"
    deletions, joined = "Pillow WMF Deletions", "Pillow WMF Syriac Arabic"
    texts = [
        (deletions, first + second + first * 2 + second, ())
        for tag, (first, second) in DELETED.items()
        if tag not in VIRAMAS
    ]
    texts += [
        (joined, waw + alaph * 2 + " " + dalath + alaph * 2, ()),
        (joined, beth + beh + beth + beh * 2 + beth, ()),
        (joined, beth + fatha + beth + tatweel + beth, ()),
        (joined, nya * 3 + ra + ja, ()),
        (joined, beth + nya * 2 + beth, ()),
        (joined, beh + nya * 2 + alef, ()),
        (joined, fatha + beh * 2, ()),
        (joined, shadda + fatha + beh + " " + fatha, ()),
        (joined, fatha + beh * 2, (5, 7, 6)),
    ]
    d.add(fixed.SetTextColor(0x802000), fixed.SetBkMode(1), fixed.SetTextAlign(24))
    for index, (face, string, steps) in enumerate(texts):
        text_font(d, -d.u(9 if face == deletions else 10), face)
        x, y = d.u(3 + 42 * (index % 3)), d.u(9 + 11 * (index // 3))
        d.add(ext_text_w(d, x, y, string, advances=tuple(map(d.u, steps))))


def indic_deletions(d):
    """Letters that a face deletes in Devanagari and Tamil, before and after others and beside the virama."""
    d.add(fixed.SetTextColor(0x802000), fixed.SetBkMode(1), fixed.SetTextAlign(24))
    text_font(d, -d.u(20), "Pillow WMF Deletions")
    for column, (tag, virama) in enumerate(VIRAMAS.items()):
        first, second = DELETED[tag]
        joined = first + virama + first
        for row, string in enumerate(
            (first + second + first * 2 + second, second + first * 2, joined, joined + second)
        ):
            d.add(ext_text_w(d, d.u(3 + 64 * column), d.u(24 + 30 * row), string))


SPACED, FROM_THE_RIGHT = {"spaced": True}, {"options": 0x80, "spaced": True}
SPREAD, ON_A_SLOPE = {"spread": 9}, {"turn": 60}


def loose_accents(d):
    """Accents written as characters of their own in Latin, Greek and Cyrillic, without and with explicit advances.

    The font calls them marks and gives them a width. Its kerning and its ligature pass over them, but not beyond the
    item, which ends at the last accent. Each script has text that ends in letters without one, and text that begins
    with one.
    """
    acute, face = "\u0301", "Pillow WMF Loose Accents"
    rows = []
    for a, v in ("AV", "\u0391\u03a5", "\u0410\u0423"):
        rows += [f"{a}{acute}{v}{acute * 2}{a}{v}", f"{acute}{a}{v} {a}{acute}"]
    rows += [f"f{acute}i{acute}fi", f"A{acute}\u0391{acute}\u0410{acute}\u0423"]
    script_cells(d, [((face, row), (face, row, SPACED)) for row in rows])


def variation_selectors(d):
    """The selector of a variation after a letter and after a mark, in scripts that have no variations."""
    rows = []
    for name, letter, mark, other in (
        ("Thai", "\u0e01", "\u0e48", "\u0e01"),
        ("Plain Thai", "\u0e01", "\u0e48", "\u0e01"),
        ("Lao", "\u0e81", "\u0ec8", "\u0e82"),
        ("Hebrew", "\u05d0", "", "\u05d1"),
        ("Thaana", "\u0780", "\u07a6", "\u0781"),
        ("Arabic", "\u0628", "\u064e", "\u0628"),
        ("Syriac", "\u0712", "\u0730", "\u0712"),
        ("Devanagari", "\u0915", "\u0941", "\u0924"),
        ("Loose Accents", "A", "\u0301", "V"),
    ):
        string = f"{letter}\ufe0f{other}{mark}\ufe0e{letter}"
        rows.append(((f"Pillow WMF {name}", string), (f"Pillow WMF {name}", string, SPACED)))
    script_cells(d, rows)


def hebrew_bitmaps(d):
    """Hebrew with points in a bitmap font and in one of strokes, of the Hebrew code page.

    Dagesh and the dots of shin stand beside the letter, or a character for both stands in their place, that the fonts
    may lack. Other points lie on what is before them. The last row of each font has advances.
    """
    alef, bet, yod, vav, shin = "\u05d0\u05d1\u05d9\u05d5\u05e9"
    patah, holam, dagesh, rafe, shin_dot, sin_dot = "\u05b7\u05b9\u05bc\u05bf\u05c1\u05c2"
    rows = (
        (bet + dagesh, shin + shin_dot, alef + dagesh, alef + dagesh + patah, bet + shin_dot),
        (shin + sin_dot + dagesh + patah, "A" + dagesh, vav + holam, bet + rafe + dagesh, alef + shin_dot + dagesh),
        (alef + patah + bet + dagesh, shin + shin_dot + yod + holam),
    )
    d.add(fixed.SetTextColor(0x802000), fixed.SetBkMode(1), fixed.SetTextAlign(24))
    for at, (face, height) in enumerate((("Pillow WMF Hebrew Raster", 24), ("Pillow WMF Hebrew Vector", -20))):
        text_font(d, height, face, charset=177)
        for row, strings in enumerate(rows):
            for column, string in enumerate(strings):
                x, y = 2 + 127 * column // len(strings), 20 + 64 * at + 21 * row
                advances = tuple(9 + index for index in range(len(string))) if row == 2 else ()
                d.add(ext_text_w(d, x, y, string, advances=advances))


def hebrew(d):
    """Hebrew with points, in faces that place them, for the script or for any, and in one without layout.

    Points come out of order, without a letter and one too many, with joiners and direction marks. A face without
    points has a ligature and kerning. The lower rows have presentation forms, typed and in the place of letters with
    points, and at twice the size points with widths of their own.
    """
    marks, plain, legacy, other = (f"Pillow WMF {name}" for name in ("Marks", "Hebrew", "Legacy Arabic", "Any Marks"))
    alef, bet, gimel, vav, lamed, shin = "\u05d0\u05d1\u05d2\u05d5\u05dc\u05e9"
    qamats, patah, holam, dagesh, dot = "\u05b8\u05b7\u05b9\u05bc\u05c1"
    zwj, lrm, rlm, forced = "\u200d\u200e\u200f\u202d"
    pointed = f"{shin}{qamats}{dot}{bet}{holam}{dagesh}{alef}{patah}"
    wrong = f"{qamats}{bet} {patah}{alef}{qamats}{patah}{dot}"
    mixed = f"A {bet}{dagesh}{alef}){shin}{dot}"
    joiners = f"{bet}{zwj}{dagesh}{alef}{rlm}{patah}{lrm}{shin}"
    joined = f"{alef}{lamed}{bet}{gimel}{vav}{bet}"
    precomposed = f"\ufb2a{qamats}\ufb31{alef}{holam} {bet}{dagesh}"
    wide = f"{bet}{patah}{holam}{alef}{patah} {qamats}{shin}{dagesh}{dot}"
    script_cells(
        d,
        (
            ((marks, pointed), (marks, pointed, SPACED)),
            ((marks, wrong), (marks, wrong, SPACED)),
            ((marks, mixed), (marks, mixed, FROM_THE_RIGHT)),
            ((marks, joiners), (marks, forced + bet + dagesh + alef + qamats + bet)),
            ((marks, f"{bet}{dagesh} {alef} {shin}{dot}", SPREAD), (marks, pointed, ON_A_SLOPE)),
            ((plain, joined), (plain, joined, SPACED)),
            ((legacy, pointed), (legacy, pointed, SPACED)),
            ((legacy, wrong, SPACED), (legacy, precomposed)),
            ((other, wide, {"size": 20}), (other, wide, {"size": 20, "steps": (12, 4, 5, 9, 4, 5, 3, 10, 2, 4)})),
        ),
    )


def points_beside(d):
    """Hebrew in two fonts without layout for it, on its paper, which shows the widths of points.

    A dagesh and a dot of shin end presentation forms that the first font has, a holam and a rafe those of the second.
    Each text is in both that have its letters, the last ones with explicit advances and from right to left.
    """
    bet, vav, shin = "\u05d1\u05d5\u05e9"
    patah, holam, dagesh, rafe, dot = "\u05b7\u05b9\u05bc\u05bf\u05c1"
    own = {"faces": ("Pillow WMF Pointed Forms",)}
    texts = (
        (bet + holam + bet,),
        (bet + dagesh + bet,),
        (bet + holam + patah + bet,),
        (bet + dagesh + patah + bet,),
        (shin + dot + bet,),
        (shin + dagesh + dot + bet,),
        (vav + holam + bet, own),
        (bet + rafe + dagesh + bet, own),
        (bet + rafe + bet, own),
        (holam + bet + dagesh,),
        (dagesh + patah + bet,),
        (bet + holam + patah + bet, {"steps": (12, 5, 3, 10)}),
        (bet + dagesh + patah + bet, {"steps": (12, 5, 3, 10)}),
        (bet + holam + dagesh, {"options": 0x80}),
    )
    paper_cells(d, ("Pillow WMF Any Marks", "Pillow WMF Pointed Forms"), texts)


def signs_alone(d):
    """Thaana's signs without a letter, after digits, letters of other scripts and spaces, on their paper.

    The last texts have a Thai sign and one of Devanagari after a digit, forced to go from right to left.
    """
    haa, sign, other = "\u0780\u07a6\u07aa"
    texts = (
        (f"3{sign}",),
        (f"3{sign}{other}",),
        (f"33 {sign}",),
        (f" {sign}",),
        (f"{haa}{sign}3{other}",),
        (f"A{sign}",),
        (f"A {sign}3",),
        (f"{sign}3",),
        (f"3.{sign}",),
        (f"{haa} {sign}{haa}",),
        (f"3{sign}", {"steps": (9, 12)}),
        (f"3{sign}{haa}", {"options": 0x80}),
        ("\u202e3\u0e34\u0e01", {"faces": ("Pillow WMF Thai",)}),
        ("\u202e3\u093f\u0915", {"faces": ("Pillow WMF Devanagari", "Pillow WMF Old Devanagari")}),
    )
    paper_cells(d, ("Pillow WMF Thaana",), texts)


def paper_cells(d, faces, texts):
    """Texts on gray paper, in two halves of seven rows, each text in one face or in two beside each other."""
    d.add(fixed.SetTextColor(0), fixed.SetBkMode(2), fixed.SetBkColor(0xC0C0C0), fixed.SetTextAlign(24))
    for at, (string, *options) in enumerate(texts):
        how = options[0] if options else {}
        for column, face in enumerate(how.get("faces", faces)):
            text_font(d, -15, face)
            x, y = 2 + 64 * (at // 7) + 32 * column, 15 + 18 * (at % 7)
            d.add(ext_text_w(d, x, y, string, options=how.get("options", 0), advances=how.get("steps", ())))


def beside_scripts(d):
    """Letters that need no layout beside Hebrew, in a face with rules for them, and Gothic, which are pairs of units.

    Hebrew after Latin letters that a face has rules for lies elsewhere in the cells of its explicit advances. The last
    rows have Hebrew with such advances turned and sheared, in a face with a ligature and kerning for it.
    """
    marks, plain, gothic = (f"Pillow WMF {name}" for name in ("Marks", "Hebrew", "Astral"))
    bet, alef, dagesh, lamed, vav, gimel = "\u05d1\u05d0\u05bc\u05dc\u05d5\u05d2"
    mixed, after = f"fi {bet}{dagesh}{alef} Aafi", f"{alef}{bet} fi {bet}{dagesh}"
    ahsa, bairkan, mark = "\U00010330\U00010331\U0001d167"
    letters = f"A{ahsa}{bairkan}{ahsa} {bairkan}{mark}\U00020000A"
    joined = f"{alef}{lamed}{bet}{gimel}{vav}{bet}"
    script_cells(
        d,
        (
            ((marks, mixed), (marks, mixed, SPACED)),
            ((marks, after), (marks, after, SPACED)),
            ((marks, mixed, FROM_THE_RIGHT), (marks, after, FROM_THE_RIGHT)),
            ((gothic, letters), (gothic, letters, SPACED)),
            ((gothic, letters, SPREAD), (gothic, letters, ON_A_SLOPE)),
            ((plain, joined, SPACED | ON_A_SLOPE), (plain, joined, SPACED | {"turn": 3540})),
        ),
    )
    text_font(d, -d.u(28), plain)
    for world, x, y in (((1.0, 0.0, 0.5, 1.0), 4, 118), ((0.8, 0.6, -0.6, 0.8), 74, 94)):
        d.add(fixed.SetWorldTransform(*world, float(d.u(x)), float(d.u(y))))
        d.add(ext_text_w(d, 0, 0, alef + bet, advances=(d.u(24), d.u(27))))
    d.add(fixed.SetWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0))


def fitted_hebrew(d):
    """Hebrew with explicit advances, level and turned, in faces with other widths on the device than their outlines have.

    Letters read from the right lie at the far ends of their cells, which shows the widths that Uniscribe has for them.
    One face has a table of widths for each size, and the other's instructions make its letters narrower.
    """
    d.add(fixed.SetTextColor(0x802000), fixed.SetBkMode(1), fixed.SetTextAlign(24))
    alef, both = "\u05d0", "\u05d0\u05d1"
    for column, face in enumerate(("Pillow WMF Hebrew Fitted", "Pillow WMF Hebrew Instructed")):
        left = 64 * column
        # The place, the turn in tenths of a degree, the text and its advances.
        cells = (
            (4, 14, 0, alef, (22,)),
            (30, 14, 0, both, (16, 14)),
            (14, 62, 900, both, (22, 20)),
            (30, 62, 900, alef, (30,)),
            (36, 22, 2700, both, (20, 20)),
            (52, 22, 2700, alef, ()),
            (4, 98, 300, both, (24, 20)),
            (60, 76, 1800, both, (24, 20)),
            (4, 122, 60, both, (24, 20)),
        )
        for x, y, turn, string, advances in cells:
            text_font(d, -d.u(14), face, escapement=turn, orientation=turn)
            d.add(ext_text_w(d, d.u(left + x), d.u(y), string, advances=tuple(map(d.u, advances))))


def thaana(d):
    """Thaana with its vowel signs, also without a letter, among other scripts and with joiners."""
    face = "Pillow WMF Thaana"
    haa, shaviyani, noonu, raa, baa, alifu = "\u0780\u0781\u0782\u0783\u0784\u0787"
    aba, aabaa, ibi, eebee, ubu, sukun = "\u07a6\u07a7\u07a8\u07a9\u07aa\u07b0"
    word = f"{haa}{aba}{noonu}{sukun}{raa}{ibi}{baa}{aabaa}"
    ligature = f"{haa}{sukun}{alifu}{eebee} {shaviyani}{ubu}"
    wrong = f"{aba}{raa} {ibi}{baa}{aba}{ibi}{noonu}"
    mixed = f"A{baa}{ibi}\u060c {raa}{aba}3"
    joiners = f"{haa}\u200d{sukun}{baa}\u200c{aba}\u200f{raa}"
    after = f"{raa}.{aba}{noonu}3{ibi}{baa}"
    script_cells(
        d,
        (
            ((face, word), (face, word, SPACED)),
            ((face, ligature), (face, ligature, SPACED)),
            ((face, wrong), (face, wrong, SPACED)),
            ((face, mixed), (face, mixed, FROM_THE_RIGHT)),
            ((face, joiners), (face, joiners, SPACED)),
            ((face, f"\u202d{haa}{sukun}{raa}{aba}{baa}"), (face, word, ON_A_SLOPE)),
            ((face, f"{haa}{aba} {raa} {baa}{ibi}", SPREAD), (face, after)),
            ((face, after, SPACED), (face, f"\u202d{haa}{sukun}{raa}{aba}{baa}", SPACED)),
        ),
    )


def thai(d):
    """Thai and Lao: sara am, marks on letters, on marks and on nothing, and letters losing a descender.

    Lao is in a face without layout too.
    """
    face, plain = "Pillow WMF Thai", "Pillow WMF Plain Thai"
    ko, yo, po, am, ek, tho, i, u = "\u0e01\u0e0d\u0e1b\u0e33\u0e48\u0e49\u0e34\u0e38"
    lao_ko, lao_kho, lao_am, lao_ek, lao_i, lao_u = "\u0e81\u0e82\u0eb3\u0ec8\u0eb4\u0eb8"
    marked = f"{ko}{ek}{ko}{i}{tho}{yo}{u}{po}{i}{ek}{po}{ek}"
    apart = f"{ko}{am}{ko}{ek}{am}{po}{tho}{am}"
    wrong = f"{ek}{ko}{ek}{ek} {i}{ko}\u200b{tho}"
    mixed = f"A{ko}{ek}3 {po}{am}A"
    alone = f"{am}{ko}{i} {am}3{i}"
    lao = f"{lao_ko}{lao_i}{lao_ek}{lao_kho}{lao_u}{lao_ko}{lao_ek}{lao_am}"
    lao_alone = f"{lao_i}{lao_ko} {lao_i}{lao_am}A{lao_i}"
    script_cells(
        d,
        (
            ((face, marked), (face, marked[:8], SPACED)),
            ((face, apart), (face, apart, SPACED)),
            ((face, wrong), (face, wrong, SPACED)),
            ((face, mixed), (face, mixed, SPACED)),
            ((face, f"{ko}{ek} {po}{am} {ko}", SPREAD), (face, marked[:8], ON_A_SLOPE)),
            ((face, alone), (face, alone, SPACED)),
            ((face, lao), (face, lao, SPACED)),
            ((plain, lao), (plain, lao, SPACED)),
            ((face, lao_alone), (face, lao_alone, SPACED)),
        ),
    )


def devanagari(d):
    """Devanagari: the vowel sign i before its consonants, half forms, reph, ra below, conjuncts and marks.

    With joiners, signs without a consonant, digits and Latin, in the font of indic_font.py for EMF+.
    """
    face = "Pillow WMF Devanagari"
    ka, ga, ta, na, pa, ya, ra, ssa, a = "\u0915\u0917\u0924\u0928\u092a\u092f\u0930\u0937\u0905"
    virama, nukta, anusvara, i, u, e, o = "\u094d\u093c\u0902\u093f\u0941\u0947\u094b"
    zwnj, zwj = "\u200c\u200d"
    signs = f"{ka}{i}{ka}{u}{ka}{e}{anusvara}{ka}{o}{a}{anusvara}"
    reph = f"{ra}{virama}{ka}{i}{ra}{virama}{ka}{anusvara}{ra}{virama}{ra}"
    half = f"{ka}{virama}{ta}{i}{ga}{virama}{na}{virama}{ya}{i}{ta}{virama}{ta}"
    below = f"{ka}{virama}{ra}{pa}{virama}{ra}{i}{ka}{virama}{ssa}{e}"
    joiners = f"{ka}{virama}{zwj}{ssa}{ka}{virama}{zwnj}{ssa}{ka}{virama}"
    wrong = f"{virama}{ka} {i} {ka}{i}{i} {ka}{nukta}{i}"
    mixed = f"A{ka}{i}3{ka}{u}{ra}{virama}{ka}A"
    script_cells(
        d,
        (
            ((face, signs), (face, signs, SPACED)),
            ((face, reph), (face, reph, SPACED)),
            ((face, half), (face, half, SPACED)),
            ((face, below), (face, below, SPACED)),
            ((face, joiners), (face, joiners, SPACED)),
            ((face, wrong), (face, wrong, SPACED)),
            ((face, mixed), (face, mixed, SPACED)),
            ((face, f"{ka}{i} {ra}{virama}{ka} {ta}", SPREAD), (face, reph, ON_A_SLOPE)),
            ((face, f"\u202e{ka}{i}{ra}{virama}{ka}A"), (face, mixed[:9], FROM_THE_RIGHT)),
        ),
    )


def indic_scripts(d):
    """The other scripts of India, a row for each: vowel signs before the consonant and of two parts, their rephs,
    forms below, before and after the base, and conjuncts. The last row has several in one text."""
    first, second = "Pillow WMF Indic", "Pillow WMF Indic More"
    rows = (
        (first, "\u0995\u09bf\u0995\u09cb\u09b0\u09cd\u0995\u0995\u09cd\u09af\u09bf\u0995\u09cd\u09b0\u09c7"),
        (first, "\u0b95\u0bc6\u0b95\u0bca\u0b95\u0bcd\u0bb7\u0b95\u0bcd\u0b95 \u0bc6"),
        (first, "\u0d15\u0d4a\u0d15\u0d4d\u0d30\u0d46\u0d28\u0d4d\u200d\u0d7b\u0d30\u0d4d\u0d15"),
        (second, "\u0a15\u0a3f\u0a15\u0a4d\u0a30\u0a15\u0a4d\u0a2f\u0a3f\u0a15\u0a71\u0a15 \u0a3f"),
        (second, "\u0ab0\u0acd\u0a95\u0abf\u0a95\u0acd\u0ab0\u0a95\u0acd\u0aa4\u0a95\u0acd\u0ab7"),
        (second, "\u0b15\u0b48\u0b15\u0b4c\u0b30\u0b4d\u0b15\u0b15\u0b4d\u0b2f\u0b47 \u0b47"),
        (second, "\u0c15\u0c48\u0c15\u0c4d\u0c15\u0c30\u0c4d\u0c15\u0c30\u0c4d\u200d\u0c15\u0c15\u0c4d\u0c37"),
        (second, "\u0c95\u0cbf\u0c95\u0ccb\u0cb0\u0ccd\u0c95\u0c95\u0ccd\u0c95\u0c95\u0ccd\u0cb7"),
    )
    mixed = "\u0a95\u0abf\u0b15\u0b47A\u0cb0\u0ccd\u0c95\u0a15\u0a3f"
    script_cells(d, [*(((*row,), (*row, SPACED)) for row in rows), ((second, mixed), (second, mixed, SPACED))])


def indic_widths(d):
    """The nine scripts of India in a font whose vowel signs, rephs and forms of consonants are marks with widths, with
    an avagraha and joiners after the letter."""
    letters = str.maketrans("kyravJj", "\x15\x2f\x30\x3e\x4d\u200d\u200c")
    rows = []
    for block, before in zip(range(0x900, 0xD80, 0x80), "\x3f\x3f\x3f\x3f\x47\x46\x3f\x3f\x46", strict=True):
        # Gurmukhi and Tamil have no avagraha, and Oriya's row has its wa.
        special = {0xA00: "kJk", 0xB00: "\x71ak", 0xB80: "kJk"}.get(block, "k\x3dak")
        texts = f"kakki{special}kvrak", "kvyikrvkakJkjak"
        texts = [text.replace("i", before).translate(letters) for text in texts]
        rows.append(
            [
                ("Pillow WMF Indic Widths", "".join(chr(block + ord(at)) if ord(at) < 0x80 else at for at in text))
                for text in texts
            ]
        )
    script_cells(d, rows)


def indic_layouts(d):
    """Indic scripts in fonts of the older layouts and of both, and Sinhala.

    Forms below, before and after the base have another glyph for each order of the consonant and its virama.
    """
    one, more, both = (f"Pillow WMF {name}" for name in ("Old Indic", "Old Indic More", "Both Devanagari"))
    sinhala = "\u0d9a\u0dd9\u0d9a\u0ddc\u0dbb\u0dca\u200d\u0d9a\u0d9a\u0dca\u200d\u0dba\u0dda"
    vowels = "\u0d9a\u0dd9\u0d9a\u0ddc\u0d9a\u0dca\u0d9a\u0dcf A\u0dd9"
    script_cells(
        d,
        (
            ((one, "\u0915\u094d\u0930\u093f\u0930\u094d\u0915\u0915\u094d\u0924\u0915\u094d\u0937"),)
            + ((one, "\u0915\u094d\u0930\u093f\u0930\u094d\u0915", SPACED),),
            ((one, "\u0995\u09cd\u09af\u09cb\u09b0\u09cd\u0995\u0995\u09cd\u09b0"),)
            + ((one, "\u0d15\u0d4d\u0d30\u0d46\u0b95\u0bca\u0b95\u0bcd\u0bb7"),),
            ((more, "\u0a15\u0a4d\u0a30\u0a15\u0a4d\u0a2f\u0a3f\u0ab0\u0acd\u0a95\u0acd\u0ab0\u0abf"),)
            + ((more, "\u0b15\u0b4d\u0b2f\u0b48\u0b30\u0b4d\u0b15 \u0b47"),),
            ((more, "\u0c15\u0c4d\u0c15\u0c30\u0c4d\u200d\u0c15\u0c48"),)
            + ((more, "\u0c95\u0ccd\u0c95\u0cb0\u0ccd\u0c95\u0ccb"),),
            ((both, "\u0915\u094d\u0937\u0915\u094d\u0930\u093f"), (both, "\u0930\u094d\u0915\u094d\u0937", SPACED)),
            ((more, "\u0a95\u0acd\u0a95\u0ab0\u0acd\u0a95\u0abf\u0a95\u0acd\u0ab7", SPACED),)
            + ((more, "\u0a15\u0a4d\u0a30\u0a15\u0a4d\u0a2f\u0a3f", SPACED),),
            (("Pillow WMF Universal", vowels), ("Pillow WMF Universal", vowels, SPACED)),
            (("Pillow WMF Conjuncts", "\u0d9a\u0dca\u200d\u0dba\u0d9a\u0dca\u200d\u0dc2\u0d9a\u0dca\u0dbb"),)
            + (("Pillow WMF Clusters", sinhala),),
        ),
    )


def khmer(d):
    """Khmer: letters below, after and before the letter that they follow, vowel signs before and around it, and marks.

    With signs without a letter, several letters below one, joiners, digits and Latin.
    """
    face = "Pillow WMF Syllables"
    ka, da, ro, coeng, e, oe, aa, i, u, au = "\u1780\u178a\u179a\u17d2\u17c1\u17be\u17b6\u17b7\u17bb\u17c5"
    nikahit, reahmuk, triisap, robat = "\u17c6\u17c7\u17ca\u17cc"
    zwnj, zwj = "\u200c\u200d"
    signs = f"{da}{e}{ka}{e}{da}{oe}{ka}{aa}{da}{au}{ro}{i}"
    subscripts = f"{da}{coeng}{ka}{da}{coeng}{ro}{da}{coeng}{da}{ro}{coeng}{ro}{e}"
    stacked = f"{da}{coeng}{ka}{coeng}{ro}{oe}{ro}{coeng}{da}{coeng}{ka}{u}"
    marks = f"{da}{u}{nikahit}{ro}{triisap}{i}{da}{robat}{e}{reahmuk}{ka}{u}{i}"
    wrong = f"{coeng}{ka} {i} {da}{i}{i} {e}{aa} {da}{coeng}"
    joiners = f"{da}{zwnj}{coeng}{ka}{da}{coeng}{zwj}{ro}{e}{zwnj}{aa}"
    mixed = f"A{da}{e}3{da}{coeng}{ro}3{ka}{oe}A"
    rows = signs, subscripts, stacked, marks, wrong, joiners, mixed
    script_cells(
        d,
        (
            *(((face, text), (face, text, SPACED)) for text in rows),
            ((face, f"{da}{e} {ro}{coeng}{ro} {ka}", SPREAD), (face, stacked, ON_A_SLOPE)),
            ((face, f"\u202e{da}{e}{ro}{coeng}{ro}A"), (face, mixed[:8], FROM_THE_RIGHT)),
        ),
    )


def myanmar(d):
    """Myanmar: kinzi, stacked letters, medials and vowel signs before, above and below, in fonts of either layout.

    A font with both has stacked letters only in the older one.
    """
    face, older, both = (f"Pillow WMF {name}" for name in ("Syllables", "Old Myanmar", "Both Myanmar"))
    ka, nga, ra, virama, asat = "\u1000\u1004\u101b\u1039\u103a"
    medya, medra, medwa, medha = "\u103b\u103c\u103d\u103e"
    e, aa, i, u, dot, visarga = "\u1031\u102c\u102d\u102f\u1037\u1038"
    signs = f"{ra}{e}{ka}{e}{aa}{ra}{i}{u}{ka}{aa}{asat}{visarga}"
    stacks = f"{nga}{asat}{virama}{ra}{ra}{virama}{ka}{e}{nga}{asat}{virama}{ka}{i}"
    medials = f"{ra}{medra}{e}{ka}{medra}{ra}{medya}{medwa}{medha}{nga}{medha}{asat}"
    wrong = f"{virama}{ka} {i} {e} {medra} {ka}{i}{i}{ka}{virama}"
    mixed = f"A{ra}{e}3{ka}{dot}\u1041{ra}{medra}{e}A"
    rows = signs, stacks, medials, wrong, mixed
    script_cells(
        d,
        (
            *(((face, text), (face, text, SPACED)) for text in rows),
            ((older, signs), (older, stacks)),
            ((older, medials), (older, wrong, SPACED)),
            ((both, stacks), (both, medials)),
            ((face, f"\u202e{ra}{e}{ra}{medra}A"), (older, mixed[:8], FROM_THE_RIGHT)),
        ),
    )


def old_hangul(d):
    """Hangul from jamos: syllables that Unicode has a letter for and old ones, fillers, tone marks and jamos alone,
    and Sinhala's signs with an anusvara or a visarga after them."""
    face, more, sinhala = (f"Pillow WMF {name}" for name in ("Hangul", "Hangul More", "Syllables"))
    kiyeok, a, trailing, old, vowel, last = "\u1100\u1161\u11a8\u1113\u1176\u11c3"
    leading_filler, vowel_filler, tone, tones = "\u115f\u1160\u302e\u302f"
    modern = f"\uac00\ub098{kiyeok}{a}\uac00{trailing}"
    ancient = f"{old}{vowel}{last}{old}{a}{kiyeok}{vowel}"
    alone = f"{old}A{vowel} {last}{kiyeok}{kiyeok}{a}{a}"
    marked = f"{old}{vowel}{tone}\uac00{tones}{old}{vowel}{last}{tones}"
    ka, ra = "\u0d9a\u0dbb"
    anusvara, visarga = "\u0d82\u0d83"
    signs = f"{ka}\u0dd2{anusvara}{ra}\u0dcf{visarga}{ka}\u0dd9{anusvara}{ra}\u0ddc{visarga}"
    more_signs = f"{ka}\u0dd4{visarga}{ka}{anusvara}{ra}\u0dca{visarga} {visarga}"
    script_cells(
        d,
        (
            ((face, modern), (face, modern, SPACED)),
            ((face, ancient), (face, ancient, SPACED)),
            ((face, alone), (face, alone, SPACED)),
            ((more, marked), (more, marked, SPACED)),
            ((more, f"{old}{vowel} {kiyeok}{a}A", SPREAD), (more, ancient, ON_A_SLOPE)),
            ((sinhala, signs), (sinhala, signs, SPACED)),
            ((sinhala, more_signs), (sinhala, more_signs, SPACED)),
            ((face, "\uac00\ub098 \uac00A"), (more, f"\u202e{old}{vowel}{tone}\uac00{old}A")),
        ),
    )


def joining_scripts(d):
    """Mandaic, N'Ko, Mongolian, Phags-pa and Adlam: letters in each form, with signs, joiners and variants of a letter.

    With signs alone, texts of both directions, and a font without rules.
    """
    face, plain = "Pillow WMF Universal Syllables", "Pillow WMF Plain Universal"
    scripts = [universal_font.SCRIPTS[tag] for tag in ("mand", "nko", "mong", "phag", "adlm")]
    zwnj, zwj = "\u200c\u200d"
    rows = []
    for script in scripts:
        (a, b, c, e), signs = script.letters, script.above + script.below
        sign, other = (signs[0], signs[-1]) if signs else ("", "")
        rows.append(f"{a}{sign}{b}{e} {b}{b}{c}{a}{zwj} {e}{zwnj}{b}{other}")
    mandaic, nko, mongolian, phags, adlam = scripts
    unruled = "".join(script.letters[1::-1] + (script.above or script.below)[:1] for script in (mandaic, nko, adlam))
    a, b = mongolian.letters[:2]
    variants = f"{a}\u180b{b}\u180e{a} {b}\u180b{a}{mongolian.above}"
    alone = f"{mandaic.below} A {nko.above} {adlam.above[0]}"
    mixed = f"{nko.letters[:2]} A{mongolian.letters[:2]}{adlam.letters[1]}{nko.letters[0]}"
    script_cells(
        d,
        (
            *(((face, text), (face, text.partition(" ")[0], SPACED)) for text in rows),
            ((face, variants), (face, alone)),
            ((face, mixed), (face, mixed[:7], SPACED)),
            ((plain, unruled), (plain, unruled[:6], SPACED)),
            ((face, f"{b}{a} {phags.letters[:2]} {a}", SPREAD), (face, f"\u202e{phags.letters[:3]}{a}{b}")),
        ),
    )


def syllable_signs(d):
    """Signs that go before, above, below and after a letter in ten scripts of the universal engine, and in Brahmi numbers.

    Joined letters have forms below, above and before the letter, and the last one a form of its own.
    """
    face, scripts = "Pillow WMF Universal Syllables", universal_font.SCRIPTS
    rows = []
    for tag in ("bali", "java", "cakm", "gran", "newa", "lana", "sylo"):
        script = scripts[tag]
        (a, b, c, e), h, first = script.letters, script.joiner, script.others[0]
        rows.append(f"{a}{first}{a}{h}{b}{script.above[0]}{c}{h}{a}{h}{e}{script.others[1]}{e}{h}")
    limbu, buginese, lepcha, tibetan = (scripts[tag] for tag in ("limb", "bugi", "lepc", "tibt"))
    signs = f"{buginese.letters[0]}{buginese.others[0]}{lepcha.letters[1]}{lepcha.others[4]}{lepcha.others[0]}"
    signs += f"{limbu.letters[1]}{limbu.above[0]}{limbu.below[0]}"
    stacks = f"{tibetan.letters[0]}{tibetan.below[0]}{tibetan.above[2]}{tibetan.letters[1]}{tibetan.below[2:4]}"
    numbers = f"\U00011052\U0001107f\U00011053 {scripts['brah'].letters[0]}{scripts['brah'].above[0]}"
    script_cells(
        d,
        (
            *(((face, text), (face, text, SPACED)) for text in rows),
            ((face, signs), (face, signs, SPACED)),
            ((face, stacks), (face, numbers, SPACED)),
        ),
    )


def syllable_orders(d):
    """What the universal engine makes of signs in other orders: circles, a second sign, joiners and signs alone.

    With letters that one feature or two change, digits, Latin, both directions, and a font without rules.
    """
    face, plain = "Pillow WMF Universal Syllables", "Pillow WMF Plain Universal"
    scripts = universal_font.SCRIPTS
    balinese, javanese, kharoshthi, sundanese = (scripts[tag] for tag in ("bali", "java", "khar", "sund"))
    zwnj, zwj = "\u200c\u200d"
    (a, b, c, e), h, first, above = balinese.letters, balinese.joiner, balinese.others[0], balinese.above[1]
    alone = f"{first} {above}{h}{a} {javanese.above[0]}{javanese.others[0]}"
    orders = f"{a}{above}{first}{b}{balinese.above[3]}{above}{b}{first}{first}"
    joiners = f"{a}{h}{zwnj}{b}{a}{h}{zwj}{b}{c}{zwnj}{first}{zwj}{e}"
    singles = "".join(f"{chr(code)}{a}" for code in universal_font.SINGLES[2:7])
    both = "".join(map(chr, universal_font.PAIRS[1:9]))
    k, more, joiner = kharoshthi.letters, kharoshthi.below, kharoshthi.joiner
    backward = f"{k[0]}{more[0]}{k[1]}{joiner}{k[1]} {k[2]}{joiner}{k[0]}A{k[3]}"
    mixed = f"A{sundanese.letters[0]}{sundanese.others[0]}{a}{first}{javanese.letters[0]}{javanese.above[0]}"
    unruled = f"{a}{first}{a}{h}{b}{sundanese.letters[1]}{sundanese.others[0]}{k[:2]}"
    script_cells(
        d,
        (
            ((face, alone), (face, alone, SPACED)),
            ((face, orders), (face, orders, SPACED)),
            ((face, joiners), (face, joiners, SPACED)),
            ((face, singles), (face, both)),
            ((face, backward), (face, backward.partition(" ")[2], {"steps": (7, 2) * 6})),
            ((face, mixed), (face, mixed, SPACED)),
            ((plain, unruled), (plain, unruled, SPACED)),
            ((face, f"{a}{first} {c}{h}{b} {a}", SPREAD), (face, f"{c}{h}{b}{above}{a}{first}", ON_A_SLOPE)),
            ((face, f"\u202e{a}{first}{a}{h}{b}A"), (face, mixed, FROM_THE_RIGHT)),
        ),
    )


def text_minimum_em(d):
    """Text a transform squashes below the font driver's 2 pixel em, and to glyphs too narrow to draw."""
    d.add(fixed.SetTextColor(0x802000), fixed.SetBkColor(0xC0E0F0))
    regular, bold, both = {}, {"weight": 700}, {"weight": 700, "italic": 1}
    escaped, turned = {"escapement": 300}, {"escapement": 300, "orientation": 300}
    rows = (
        ((0.25, 0.0, 0.0, 0.03), (regular, bold, both), 2),
        ((0.8, 0.0, 0.0, 0.1495), (regular, bold, both), 2),  # Either side of 1.5 pixels.
        ((0.8, 0.0, 0.0, 0.1515), (regular, bold, both), 2),
        ((-0.25, 0.0, 0.0, 0.03), (regular, bold, both), 2),
        ((0.25, 0.0, 0.0, -0.03), (regular, bold, both), 2),
        ((0.4, 0.2, -0.02, 0.04), (regular, bold, both), 1),
        ((0.1, 0.02, 0.06, 0.05), (regular, bold, both), 1),
        ((0.12, 0.0, 0.0, 0.04), (escaped, turned, turned | bold), 1),
        ((0.04, 0.0, 0.0, 1.0), (regular, bold, both), 1),  # Under half a pixel wide: blank.
        ((0.02, 0.01, -0.02, 0.06), (regular, bold, both), 1),  # Wide enough once enlarged.
    )
    for row, (matrix, styles, background) in enumerate(rows):
        d.add(fixed.SetBkMode(background))
        for column, style in enumerate(styles):
            text_font(d, -d.u(10), **style)
            x = 3 + 42 * column + (34 if matrix[0] < 0 else 0)
            d.add(fixed.SetWorldTransform(*matrix, float(d.u(x)), float(d.u(4 + 12 * row))))
            d.add(ext_text_a(d, 0, 0, b"AB A", mode=2, scales=(0.0, 0.0)))
            d.add(fixed.ModifyWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1))


def scale_extents(d):
    """ScaleWindowExtEx and ScaleViewportExtEx: anisotropic, isotropic, mirrored, and ignored in MM_TEXT."""
    d.brush(BS_SOLID, 0x00A000)
    cases = (
        (8, fixed.ScaleWindowExtEx(3, 2, 2, 3), (4, 4, 60, 30)),
        (7, fixed.ScaleViewportExtEx(2, 3, 4, 5), (70, 4, 124, 40)),
        (8, fixed.ScaleWindowExtEx(-1, 1, 1, 1), (-60, 50, -8, 80)),
        (1, fixed.ScaleWindowExtEx(2, 1, 2, 1), (70, 90, 124, 124)),
    )
    for mode, scale, box in cases:
        d.add(fixed.SaveDC(), fixed.SetMapMode(mode))
        if mode != 1:
            d.add(fixed.SetWindowExtEx(d.u(100), d.u(100)), fixed.SetViewportExtEx(d.u(100), d.u(100)))
        d.add(scale, fixed.Rectangle(*d.rect(*box)), fixed.Ellipse(*d.rect(*box)), fixed.RestoreDC(-1))


def map_mode_again(d):
    """SetMapMode to the mode already set, after the extents were, and by way of another mode."""
    d.brush(BS_SOLID, 0x00A000)
    cases = ((7, 7), (7, 8), (7, 8, 7), (8, 8), (8, 7), (2, 2), (7, 2, 7), (8, 1, 8))
    for index, (mode, *again) in enumerate(cases):
        d.add(fixed.SaveDC(), fixed.SetMapMode(mode))
        d.add(fixed.SetWindowExtEx(d.u(200), d.u(100)), fixed.SetViewportExtEx(d.u(100), d.u(120)))
        d.add(fixed.SetViewportOrgEx(d.u(4 + 31 * (index % 4)), d.u(30 + 62 * (index // 4))))
        d.add(*map(fixed.SetMapMode, again))
        d.add(fixed.Rectangle(*d.rect(0, 0, 24, 18)), fixed.Rectangle(*d.rect(0, -20, 16, -4)), fixed.RestoreDC(-1))


def text_justification(d):
    """SetTextJustification spreading extra space over break characters, before and with explicit advances."""
    text_font(d, -d.u(12))
    d.add(fixed.SetTextColor(0x802000))
    rows = ((d.u(10), 1), (d.u(10), 2), (d.u(7), 3), (-d.u(3), 1), (d.u(20), 4))
    for row, (extra, count) in enumerate(rows):
        d.add(fixed.SetTextJustification(extra, count))
        d.add(ext_text_a(d, d.u(4), d.u(4 + 20 * row), b"A B A"))
    d.add(fixed.SetTextJustification(d.u(10), 1))
    d.add(ext_text_a(d, d.u(70), d.u(4), b"A B A", advances=tuple(d.u(v) for v in (8, 5, 8, 5, 8))))
    d.add(fixed.SetTextJustification(0, 0), ext_text_a(d, d.u(70), d.u(24), b"A B A"))


def rotated_color_adjustment(d):
    """HALFTONE stretches with colour adjustment under a rotating transform."""
    transfer_background(d)
    d.add(fixed.SetStretchBltMode(HALFTONE))
    angle = math.radians(15)
    d.add(fixed.SetWorldTransform(math.cos(angle), math.sin(angle), -math.sin(angle), math.cos(angle), d.u(20), 0.0))
    adjustments = (
        (24, 0, 0, 10000, 10000, 10000, 0, 10000, 30, 20, 0, 0),
        (24, 0, 0, 10000, 10000, 10000, 0, 10000, 0, 0, 40, -30),
    )
    for row, adjustment in enumerate(adjustments):
        d.add(fixed.SetColorAdjustment(*adjustment))
        info, bits = SOURCE
        offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
        fields = (d.u(8), d.u(8 + 56 * row), 0, 0, 16, 12, offset, len(info), offset + len(info), len(bits), 0, SRCCOPY)
        d.add(bitmaps.StretchDIBits(0, 0, 0, 0, *fields, d.u(48), d.u(36), info + bits))
        fields, data = source_fields(bitmaps.StretchBlt, SOURCE)
        fields |= {"x": d.u(64), "y": d.u(8 + 56 * row), "width": d.u(40), "height": d.u(30)}
        d.add(bitmaps.StretchBlt(**fields | {"rop": SRCCOPY, "src_width": 16, "src_height": 12}, data=data))


def plgblt_mirrored_masks(d):
    """Masked PlgBlt onto parallelograms mirrored on one axis of the source."""
    transfer_background(d)
    fields, data = source_fields(bitmaps.PlgBlt, (*SOURCE, *MASK))
    fields |= {"src_width": 16, "src_height": 12}
    corners = (
        ((60, 8), (8, 8), (60, 44)),  # mirrored horizontally
        ((68, 44), (120, 44), (68, 8)),  # mirrored vertically
        ((50, 60), (8, 70), (60, 110)),  # mirrored and sheared
        ((80, 120), (124, 110), (70, 70)),  # flipped and sheared
    )
    for (x0, y0), (x1, y1), (x2, y2) in corners:
        placed = {"x0": d.u(x0), "y0": d.u(y0), "x1": d.u(x1), "y1": d.u(y1), "x2": d.u(x2), "y2": d.u(y2)}
        d.add(bitmaps.PlgBlt(**fields | placed, data=data))


def _rle8(rows):
    """RLE8 bits for rows given bottom-up as lists of (count, index) runs."""
    data = b""
    for runs in rows:
        data += b"".join(bytes((count, index)) for count, index in runs) + b"\0\0"
    data += b"\0\1"
    return data + bytes(-len(data) % 4)


def rle_bands(d):
    """SetDIBitsToDevice of an RLE8 DIB, whole and in partial bands."""
    transfer_background(d)
    palette = b"".join(bytes((b, g, r, 0)) for r, g, b in ((200, 30, 30), (30, 160, 30), (30, 30, 200), (230, 200, 40)))
    # Bottom-up rows of a 12x8 DIB; the second row leaves its end unwritten.
    rows = [[(12, y % 4)] if y != 1 else [(5, 1)] for y in range(8)]
    bits = _rle8(rows)
    info = struct.pack("<IiiHHIIiiII", 40, 12, 8, 1, 8, 1, len(bits), 0, 0, 4, 0) + palette
    offset = 8 + struct.calcsize("<" + bitmaps.SetDIBitsToDevice.wire_layout)
    for column, (start, count) in enumerate(((0, 8), (0, 4), (2, 3), (5, 6))):
        placement = (d.u(4 + 30 * column), d.u(10), 0, 0, 12, 8)
        blocks = (offset, len(info), offset + len(info), len(bits), 0, start, count)
        d.add(bitmaps.SetDIBitsToDevice(0, 0, 0, 0, *placement, *blocks, info + bits))
    placement = (d.u(4), d.u(60), 2, 1, 8, 5)
    blocks = (offset, len(info), offset + len(info), len(bits), 0, 1, 6)
    d.add(bitmaps.SetDIBitsToDevice(0, 0, 0, 0, *placement, *blocks, info + bits))


def advanced_round_rects(d):
    """Upright rounded boxes of GM_ADVANCED whose sides are an odd number of sixteenths of a pixel long.

    Scaled up and down, mirrored, with a clockwise arc direction, and with each kind of pen. Below them are
    boxes without width or height, and corners without either.
    """
    d.brush(BS_SOLID, 0xCC8844)
    pens = (PS_SOLID, 0), (PS_SOLID, 3), (PS_NULL, 0), (PS_INSIDEFRAME, 4)
    boxes = (3, 2, 27, 15, 30, 17), (3, 2, 16, 14, 8, 9), (2, 3, 25, 14, 11, 5), (2, 2, 15, 13, 13, 11)
    worlds = (0.9425, 1.7694), (-1.0683, 1.3131), (0.8142, -1.5637), (-0.9425, -1.6869)
    for row, (across, down) in enumerate(worlds):
        d.add(fixed.SetArcDirection(1 + row // 2))
        for column, (pen, box) in enumerate(zip(pens, boxes, strict=True)):
            d.pen(*pen, 0x402010)
            left, top = 32 * column + 32 * (across < 0), 25 * row + 25 * (down < 0)
            d.add(fixed.SetWorldTransform(across, 0.0, 0.0, down, float(left), float(top)))
            d.add(fixed.RoundRect(*box))
    d.add(fixed.SetArcDirection(1))
    d.brush(BS_HATCHED, 0x0000C0, HS_DIAGCROSS)
    d.add(fixed.SetWorldTransform(1.4333, 0.0, 0.0, 1.4333, 0.0, 100.0))
    for column, (pen, mode) in enumerate(
        (((PS_SOLID, 0), 13), ((PS_NULL, 0), 13), ((PS_NULL, 0), 6), ((PS_DASH, 0), 7))
    ):
        d.pen(*pen, 0x402010)
        d.add(fixed.SetROP2(mode))
        x = 1 + 22 * column
        d.add(fixed.RoundRect(x, 1, x, 9, 5, 4), fixed.RoundRect(x + 3, 1, x + 14, 1, 5, 4))
        d.add(fixed.RoundRect(x + 3, 3, x + 11, 9, 0, 4), fixed.RoundRect(x + 13, 3, x + 20, 9, 5, 0))
        d.add(fixed.RoundRect(x + 3, 11, x + 11, 18, 1, 1), fixed.RoundRect(x + 13, 11, x + 20, 18, -5, 40))


def many_clip_rectangles(d):
    """HALFTONE stretches with colour adjustment through a comb of nine rectangles, and of ten.

    The clip has two more rectangles that lie outside each picture, before and after it.
    """
    transfer_background(d)
    d.add(fixed.SetStretchBltMode(HALFTONE))
    d.add(fixed.SetColorAdjustment(24, 0, 0, 10000, 10000, 10000, 0, 10000, 0, 0, 40, -30))
    larger = rgb_dib(60, 38, lambda x, y: (x * 4, y * 6, 250 - 2 * x - 3 * y))
    # Enlarged by each filter, turned over both ways, made smaller, and with too few colours to be filtered.
    cells = (9, SOURCE, 1, 1), (10, SOURCE, 1, 1), (10, SOURCE, 1, -1), (10, SOURCE, -1, 1), (10, larger, 1, 1)
    for index, (count, source, across, down) in enumerate((*cells, (10, STRIPES, 1, 1))):
        left, top = 3 + 62 * (index % 2), 3 + 42 * (index // 2)
        right, bottom = left + 56, top + 36
        comb = [(x, top + 4, x + 3, bottom - 5) for x in range(left + 5, left + 5 + 5 * count, 5)]
        outside = (left - 2, top - 2, left - 1, top - 1), (right + 1, bottom + 1, right + 2, bottom + 2)
        d.add(variable.ExtSelectClipRgn(RGN_COPY, region_data([outside[0], *comb, outside[1]])))
        corner = left if across > 0 else right, top if down > 0 else bottom
        _stretch_dib_rop(d, (*corner, 56 * across, 36 * down), source, SRCCOPY)


def rle_cut_short(d):
    """RLE8 and RLE4 bitmaps whose size ends them within their last command, drawn as they are and stretched.

    The last command holds literal pixels: all of them, without the byte that pads them, or only some.
    """
    transfer_background(d)
    colors = [(37 * i % 256, 91 * i % 200, 60 + 53 * i % 190) for i in range(16)]
    table = b"".join(bytes((b, g, r, 0)) for r, g, b in colors)
    lines = {8: bytes((8, 1, 0, 0, 3, 2, 0, 0, 2, 3)), 4: bytes((8, 0x11, 0, 0, 3, 0x22, 0, 0, 2, 0x33))}
    literals = {
        8: ((5, "0405060708 00"), (5, "0405060708"), (5, "04050607"), (6, "040506070809"), (6, "0405060708"), (6, "04"))
        + ((6, ""), (7, "04050607080900"), (7, "040506070809")),
        4: ((5, "45678000"), (5, "456780"), (5, "4567"), (3, "4560"), (3, "45"), (6, "456789"), (6, "4567")),
    }
    streams = [
        (depth, bytes((0, count)) + bytes.fromhex(data)) for depth in literals for count, data in literals[depth]
    ]
    streams += (8, b"\5"), (8, b"\0\2\1"), (8, b"\0\2")
    offset = 8 + struct.calcsize("<" + bitmaps.SetDIBitsToDevice.wire_layout)
    for index, (depth, last) in enumerate(streams):
        bits = lines[depth] + last
        info = struct.pack("<IiiHHIIiiII", 40, 8, 4, 1, depth, 1 + (depth == 4), len(bits), 0, 0, 16, 0) + table
        # What follows the bits in the record would show as pixels of the last two colours.
        source, blocks = info, (offset, len(info), offset + len(info), len(bits), 0)
        data = info + bits + bytes((0xEF, 0xFE, 0xEF, 0xFE))[: -len(bits) % 4]
        x, y = 4 + 12 * (index % 10), 6 + 60 * (index // 10)
        d.add(bitmaps.SetDIBitsToDevice(0, 0, 0, 0, x, y, 0, 0, 8, 4, *blocks, 0, 4, data))
        d.add(bitmaps.SetDIBitsToDevice(0, 0, 0, 0, x, y + 6, 0, 0, 8, 3, *blocks, 0, 3, data))
        offset2 = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
        fields = offset2, len(source), offset2 + len(source), len(bits), 0, SRCCOPY
        d.add(bitmaps.StretchDIBits(0, 0, 0, 0, x, y + 12, 0, 0, 8, 4, *fields, 8, 4, data))
        d.add(bitmaps.StretchDIBits(0, 0, 0, 0, x, y + 18, 0, 0, 8, 4, *fields, 10, 14, data))
        d.add(bitmaps.StretchDIBits(0, 0, 0, 0, x, y + 48, 0, 0, 8, 4, *fields, 10, -14, data))
    # Where an RLE4 stream ends after an odd number of pixels: two rows, stretched below the others.
    pixels = "0003 4560"
    ends = ["03 45", "02 45", f"{pixels} 0000", f"{pixels} 0001", f"{pixels} 0004 12", f"{pixels} 0002 01"]
    ends += [f"{pixels} 05", f"{pixels} 02 45", f"{pixels} 0002 0100", "03 45 0001", "01 44 0004 5678"]
    ends += ["01 44 0003 5670", "04 11 0005 45678000", "01 45", "", "03 45 0000"]
    ways = [((0, 0, 8, 2), (10, 5), SRCCOPY, 3)] * len(ends)
    ends += [pixels] * 4
    ways += ((1, 0, 7, 2), (7, 2), SRCCOPY, 3), ((0, 0, 8, 2), (10, 5), 0x00C000CA, 3)
    ways += ((0, 0, 8, 2), (10, 5), SRCCOPY, HALFTONE), ((0, 0, 8, 2), (8, 2), SRCCOPY, 3)
    d.brush(BS_SOLID, 0x00FFFF)
    for index, (end, (part, size, rop, mode)) in enumerate(zip(ends, ways, strict=True)):
        bits = b"\x08\x11\0\0" + bytes.fromhex(end)
        info = struct.pack("<IiiHHIIiiII", 40, 8, 2, 1, 4, 2, len(bits), 0, 0, 16, 0) + table
        data = info + bits + bytes((0xEF, 0xFE, 0xEF, 0xFE))[: -len(bits) % 4]
        x, y = 4 + 12 * (index % 10), 116 + 6 * (index // 10)
        fields = offset2, len(info), offset2 + len(info), len(bits), 0, rop
        d.add(fixed.SetStretchBltMode(mode))
        d.add(bitmaps.StretchDIBits(0, 0, 0, 0, x, y, *part, *fields, *size, data))


def invalid_modes(d):
    """Out-of-range mode values for ROP2, fill, stretch, background and arc direction.

    Each row starts from a valid mode, sets an out-of-range value and then
    draws something whose appearance shows the mode in effect.
    """
    d.pen(PS_NULL, 0, 0)
    d.brush(BS_SOLID, 0x30A0E0)
    for column in range(8):
        d.add(fixed.Rectangle(*d.rect(column * 16, 0, column * 16 + 8, 128)))
    d.brush(BS_SOLID, 0x0000C0)
    for column, value in enumerate((0, 17, 23, 29, 0x107, 0x10D, 0xFFFFFFFF, 255)):
        d.add(
            fixed.SetROP2(7), fixed.SetROP2(value), fixed.Rectangle(*d.rect(2 + 16 * column, 2, 14 + 16 * column, 24))
        )
    d.add(fixed.SetROP2(13))
    star = [
        (8 + 7 * math.cos(math.radians(90 + 144 * i)), 36 - 7 * math.sin(math.radians(90 + 144 * i))) for i in range(5)
    ]
    d.brush(BS_SOLID, 0x008000)
    for column, value in enumerate((0, 3, 0x101, 0x102, 0xFFFFFFFF)):
        points = tuple((d.u(x + 16 * column), d.u(y)) for x, y in star)
        d.add(fixed.SetPolyFillMode(2), fixed.SetPolyFillMode(value), variable.Polygon((0, 0, 0, 0), points))
    d.add(fixed.SetPolyFillMode(1))
    info, bits = rgb_dib(16, 16, lambda x, y: (255, 255, 255) if (x + y) % 2 else (40, 40, 160))
    offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
    for column, value in enumerate((0, 5, 0x101, 0x104, 0xFFFFFFFF)):
        d.add(fixed.SetStretchBltMode(3), fixed.SetStretchBltMode(value))
        fields = (
            d.u(2 + 16 * column),
            d.u(48),
            0,
            0,
            16,
            16,
            offset,
            len(info),
            offset + len(info),
            len(bits),
            0,
            SRCCOPY,
        )
        d.add(bitmaps.StretchDIBits(0, 0, 0, 0, *fields, 5, 5, info + bits))
    d.add(fixed.SetStretchBltMode(3))
    d.brush(BS_HATCHED, 0x800080, HS_DIAGCROSS)
    d.add(fixed.SetBkColor(0x00FFFF))
    for column, value in enumerate((0, 3, 0x101, 0x102, 0xFFFFFFFF)):
        d.add(
            fixed.SetBkMode(1),
            fixed.SetBkMode(value),
            fixed.Rectangle(*d.rect(2 + 16 * column, 66, 14 + 16 * column, 86)),
        )
    d.add(fixed.SetBkMode(2))
    d.pen(PS_SOLID, 0, 0x000000)
    for column, value in enumerate((0, 3, 0x101, 0xFFFFFFFF)):
        box = d.rect(2 + 16 * column, 92, 14 + 16 * column, 104)
        d.add(fixed.SetArcDirection(2), fixed.SetArcDirection(value))
        d.add(fixed.Arc(*box, box[2], (box[1] + box[3]) // 2, box[0], box[1]))
    d.add(fixed.SetArcDirection(1))


def state_calls(d):
    """Map modes, layouts, world transforms, miter limits and colour adjustments there are not, each followed by a mark.

    The cells take the left half. A layout from right to left mirrors the reference device, 1024 pixels wide, so that
    only the second mark is on the picture, in the right half.
    """
    after = fixed.SetWindowExtEx(64, 64)
    world, turn = fixed.SetWorldTransform(2.0, 0.0, 0.0, 2.0, 1.0, 1.0), (0.8, 0.6, -0.6, 0.8, 4.0, 0.0)
    cells = (
        *((fixed.SetMapMode(mode), after) for mode in (0, 9, 99, 0x101, 0x108, 0xFFFFFFFF)),
        (fixed.SetMapMode(3), fixed.SetMapMode(0), after),
        (fixed.SetLayout(1), fixed.SetMapMode(99), after),
        *((fixed.SetLayout(layout),) for layout in (2, 3, 4, 5, 8, 9, 0x10, 0x11, 0x80000001, 0xFFFFFFFF)),
        (fixed.SetLayout(1), fixed.SetLayout(0x10)),
        (fixed.SetLayout(1), fixed.SetLayout(2)),
        *((world, fixed.ModifyWorldTransform(*turn, mode)) for mode in (0, 1, 2, 3, 4, 5, 0xFFFFFFFF)),
        (world, fixed.SetWorldTransform(1.0, 1.0, 1.0, 1.0, 0.0, 0.0)),
        *((world, fixed.SetWorldTransform(scale, 0.0, 0.0, 1.0, 0.0, 0.0)) for scale in (math.nan, math.inf)),
    )
    d.pen(PS_SOLID, 0, 0x000000)
    for index, records in enumerate(cells):
        d.add(fixed.SaveDC(), fixed.SetMapMode(8), fixed.SetWindowExtEx(128, 128), fixed.SetViewportExtEx(128, 128))
        x, y = 16 * (index % 4), 12 * (index // 4)
        brush = d.brush(BS_SOLID, 0x301000 * (index % 5) + 0x0020FF - 0x18 * (index % 7))
        mark = fixed.Rectangle(1, 1, 6, 4), fixed.MoveToEx(1, 1), fixed.LineTo(6, 5)
        d.add(fixed.SetViewportOrgEx(x, y), *records, *mark, fixed.SetViewportOrgEx(1024 - 128 + x, y), *mark)
        d.add(fixed.RestoreDC(-1), fixed.DeleteObject(brush))
    d.slot += 1
    d.add(bitmaps.ExtCreatePen(d.slot, 0, 0, 0, 0, PS_GEOMETRIC | PS_ENDCAP_FLAT | PS_JOIN_MITER, 3, 0, 0x803000, 0))
    d.add(fixed.SelectObject(d.slot))
    corner = variable.Polyline((0, 0, 0, 0), ((2, 4), (12, 7), (2, 10)))
    for index, limit in enumerate((10, 0, 1, 4, 0xFFFFFFFF, 0x3F800000)):
        d.add(fixed.SetViewportOrgEx(16 * index, 98), fixed.SetMiterLimit(10), fixed.SetMiterLimit(limit), corner)
    d.add(fixed.SetViewportOrgEx(0, 0), fixed.SetStretchBltMode(HALFTONE))
    info, bits = rgb_dib(6, 6, gradient)
    offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
    # Each field past its bounds, after an adjustment that shows, and with it a contrast that would.
    changes = {}, {0: 4}, {1: 9}, {2: 2499}, {4: 65001}, {5: 4001}, {6: 5999}, {7: 101}, {8: -101}, {10: 101}
    for index, change in enumerate(changes):
        first = 0, 0, 10000, 10000, 10000, 0, 10000, 60, 0, 0, 0
        second = [change.get(field, -30 if field == 7 else value) for field, value in enumerate(first)]
        fields = (2 + 12 * index, 115, 0, 0, 6, 6, offset, len(info), offset + len(info), len(bits), 0, SRCCOPY)
        d.add(fixed.SetColorAdjustment(24, *first), fixed.SetColorAdjustment(24, *second))
        d.add(bitmaps.StretchDIBits(0, 0, 0, 0, *fields, 10, 10, info + bits))


def layout_turns(d):
    """One layout after another, over a page whose origin is not at an edge.

    Each cell draws a figure at every place that the second layout may leave
    it: turned over or not, its origin too or not, or from the other edge of
    the reference device, 1024 pixels wide. The brush says which one it is.
    """
    turns = [(first, second) for first in (0, 1, 2, 3, 4, 8, 9) for second in (0, 1, 2, 3, 4, 8, 9)]
    cells = [(fixed.SetLayout(first), fixed.SetLayout(second)) for first, second in turns if first != second]
    cells += [(fixed.SetLayout(layout), fixed.SetMapMode(99)) for layout in (2, 3, 8, 9)]
    cells += [(fixed.SetLayout(layout), fixed.SetMapMode(1)) for layout in (1, 2, 3, 8)]
    cells += [
        (fixed.SetLayout(layout), fixed.SetWindowExtEx(-16, 16), fixed.SetViewportExtEx(16, 16)) for layout in (1, 2)
    ]
    cells += [(fixed.SetArcDirection(2), fixed.SetLayout(2)), (fixed.SetLayout(2), fixed.SetArcDirection(2))]
    d.pen(PS_SOLID, 0, 0x000000)
    colors = 0x0000FF, 0x00C000, 0xFF4000, 0x00C0FF, 0xFF00FF, 0xC0C000, 0x808080, 0x004080
    brushes = [d.brush(BS_SOLID, color) for color in colors]
    for index, records in enumerate(cells):
        x, y = 16 * (index % 8) + 1, 16 * (index // 8) + 1
        d.add(fixed.SaveDC(), fixed.IntersectClipRect(x, y, x + 14, y + 15))
        d.add(fixed.SetMapMode(8), fixed.SetWindowExtEx(16, 16), fixed.SetViewportExtEx(16, 16))
        d.add(fixed.SetViewportOrgEx(x, y), *records)
        rightward, leftward = (0, 2 * x, 2 * x - 1023, -1023), (0, -2 * x, 1023 - 2 * x, 1023)
        places = [(left, 1) for left in rightward] + [(left, -1) for left in leftward]
        for brush, (left, step) in zip(brushes, places, strict=True):
            d.add(fixed.SelectObject(brush))
            d.add(variable.Polygon((0, 0, 0, 0), ((left, 0), (left + 11 * step, 2), (left + 3 * step, 6))))
            box = min(left, left + 12 * step), 7, max(left, left + 12 * step), 14
            d.add(fixed.Chord(*box, box[2], 10, box[0], 7))
        d.add(fixed.RestoreDC(-1))


def stroke_bounds(d):
    """Strokes whose bounds are too large for GDI, which then draws nothing, and others that nearly are."""
    d.brush(BS_SOLID, 0x40C0FF)
    figure = variable.Polygon((0, 0, 0, 0), ((3, 3), (12, 6), (3, 10)))
    styles = PS_JOIN_MITER, PS_JOIN_MITER | PS_ENDCAP_SQUARE, PS_JOIN_BEVEL, 0
    limits = 10, 17895680, 17895690, 26843520, 26843530, 53687000, 0x3F800000, 0xFFFFFFFF
    for row, style in enumerate(styles):
        d.slot += 1
        d.add(bitmaps.ExtCreatePen(d.slot, 0, 0, 0, 0, PS_GEOMETRIC | style, 3, 0, 0x803000, 0))
        d.add(fixed.SelectObject(d.slot))
        for column, limit in enumerate(limits):
            d.add(fixed.SetViewportOrgEx(16 * column, 14 * row), fixed.SetMiterLimit(limit), figure)
    for row, style in enumerate((PS_SOLID, PS_INSIDEFRAME)):
        d.pen(style, 3, 0x803000)
        for column, limit in enumerate(limits):
            d.add(fixed.SetViewportOrgEx(16 * column, 56 + 14 * row), fixed.SetMiterLimit(limit))
            d.add(fixed.Rectangle(3, 3, 13, 11))
    d.add(fixed.SetMiterLimit(10))
    for column, (width, far) in enumerate(
        ((3, 67108800), (3, 67108863), (0, 67108863), (130000000, 12), (134217727, 12))
    ):
        d.pen(PS_SOLID, width, 0x803000)
        d.add(fixed.SaveDC(), fixed.SetViewportOrgEx(16 * column, 84), fixed.IntersectClipRect(1, 1, 15, 15))
        d.add(variable.Polygon((0, 0, 0, 0), ((3, 3), (far, 6), (3, 10))), fixed.RestoreDC(-1))


def low_gammas(d):
    """Gammas below the documented 2500. GDI takes them down to 1344, and else keeps the adjustment it had."""
    info, bits = rgb_dib(16, 16, lambda x, y: (16 * y + x, 255 - (16 * y + x), (7 * (16 * y + x)) % 256))
    offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
    d.add(fixed.SetStretchBltMode(HALFTONE))
    combos = (
        (0, 0, 0, 0, 0, 10000, 0, 0),
        (0, 1, 10, 99, 0, 10000, 0, 0),
        (0, 100, 500, 1000, 0, 10000, 0, 0),
        (0, 1500, 2000, 2499, 0, 10000, 0, 0),
        (1, 50, 700, 2400, 0, 10000, 0, 0),
        (2, 50, 700, 2400, 0, 10000, 0, 0),
        (0, 50, 700, 2400, 1000, 8500, 0, 0),
        (0, 50, 700, 2400, 0, 10000, -40, -30),
    )
    for index, (flags, rg, gg, bg, black, white, contrast, brightness) in enumerate(combos):
        d.add(fixed.SetColorAdjustment(24, flags, 0, rg, gg, bg, black, white, contrast, brightness, 0, 0))
        fields = (
            32 * (index % 4),
            32 * (index // 4),
            0,
            0,
            16,
            16,
            offset,
            len(info),
            offset + len(info),
            len(bits),
            0,
        )
        d.add(bitmaps.StretchDIBits(0, 0, 0, 0, *fields, SRCCOPY, 32, 32, info + bits))


def color_adjustment_combos(d):
    """Colour adjustment steps in combination, on every channel level.

    The source holds all 256 levels in each channel; each panel stretches it
    2x in HALFTONE under one combination of reference black and white,
    per-channel gamma, the log filter, contrast, brightness and negative.
    """
    info, bits = rgb_dib(16, 16, lambda x, y: (16 * y + x, 255 - (16 * y + x), (7 * (16 * y + x)) % 256))
    offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
    d.add(fixed.SetStretchBltMode(HALFTONE))
    combos = (
        # (flags, rg, gg, bg, black, white, contrast, brightness)
        (0, 18000, 8000, 25000, 0, 10000, 40, 0),
        (0, 15000, 15000, 15000, 0, 10000, 0, 30),
        (2, 10000, 10000, 10000, 0, 10000, -30, 20),  # CA_LOG_FILTER
        (1, 12000, 9000, 10000, 0, 10000, 25, -15),  # CA_NEGATIVE
        (0, 10000, 10000, 10000, 1000, 8500, 35, 10),
        (3, 20000, 6500, 13000, 800, 9000, -45, 40),
        (2, 25000, 25000, 25000, 2000, 7000, 0, 0),
        (1, 10000, 10000, 10000, 3000, 6000, -100, -100),
    )
    for index, (flags, rg, gg, bg, black, white, contrast, brightness) in enumerate(combos):
        d.add(fixed.SetColorAdjustment(24, flags, 0, rg, gg, bg, black, white, contrast, brightness, 0, 0))
        x, y = 32 * (index % 4), 32 * (index // 4)
        fields = (x, y, 0, 0, 16, 16, offset, len(info), offset + len(info), len(bits), 0, SRCCOPY)
        d.add(bitmaps.StretchDIBits(0, 0, 0, 0, *fields, 32, 32, info + bits))


def background_mode_values(d):
    """Raw SetBkMode values with each primitive that draws a background.

    Rows set 0, 1, 2, 3, 0x101 and 0xFFFF; columns draw a hatched PatBlt, a
    hatched Rectangle, a hatched Polygon, a hatched FillRgn, a hatched
    PATCOPY BitBlt and a dashed cosmetic line.
    """
    d.pen(PS_NULL, 0, 0)
    d.brush(BS_SOLID, 0x30A0E0)
    d.add(fixed.Rectangle(0, 0, d.extent + 1, d.extent + 1))
    d.add(fixed.SetBkColor(0x00FFFF))
    hatch = d.brush(BS_HATCHED, 0x800080, HS_DIAGCROSS)
    blit = dict.fromkeys(bitmaps.BitBlt.fields, 0) | {"src_m11": 1.0, "src_m22": 1.0, "data": b""}
    for row, value in enumerate((0, 1, 2, 3, 0x101, 0xFFFF)):
        top = 2 + 21 * row
        d.add(fixed.SetBkMode(value))
        d.add(bitmaps.BitBlt(**blit | {"x": 2, "y": top, "width": 18, "height": 18, "rop": PATCOPY}))
        d.add(fixed.Rectangle(23, top, 41, top + 18))
        d.add(variable.Polygon((0, 0, 0, 0), ((44, top), (62, top), (53, top + 18))))
        region = region_data(((65, top, 83, top + 18),))
        d.add(variable.FillRgn(bounds=(0, 0, 0, 0), brush=hatch, region=region))
        d.add(bitmaps.BitBlt(**blit | {"x": 86, "y": top, "width": 18, "height": 18, "rop": 0x005A0049}))  # PATINVERT
        d.add(fixed.SelectObject(STOCK | 7))
        dash = d.pen(PS_DASH, 0, 0x000000)
        d.add(fixed.MoveToEx(107, top + 4), fixed.LineTo(126, top + 4), fixed.MoveToEx(107, top + 12))
        d.add(fixed.LineTo(126, top + 12), fixed.SelectObject(STOCK | 8), fixed.DeleteObject(dash))


def state_record(*records):
    """Records that should not change a bitmap DC's output, followed by drawing."""

    def draw(d):
        d.add(*records)
        d.brush(BS_SOLID, 0x2040C0)
        d.add(fixed.Rectangle(*d.rect(10, 10, 118, 60)), fixed.SetStretchBltMode(HALFTONE))
        info, bits = rgb_dib(16, 12, gradient)
        offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
        stretch = (d.u(10), d.u(66), 0, 0, 16, 12, offset, len(info), offset + len(info), len(bits), 0, SRCCOPY)
        d.add(bitmaps.StretchDIBits(0, 0, 0, 0, *stretch, d.u(108), d.u(52), info + bits))

    return draw


COLOR_SPACE = struct.pack("<5I", 0x50534F43, 0x400, 328, 0x73524742, 4) + bytes(308)
COLOR_SPACE_W = struct.pack("<5I", 0x50534F43, 0x400, 588, 0x73524742, 4) + bytes(568)
STATE_RECORDS = {
    "icm-on": (fixed.SetICMMode(2),),
    "icm-off": (fixed.SetICMMode(1),),
    "miter-limit": (fixed.SetMiterLimit(4),),
    "mapper-flags": (fixed.SetMapperFlags(1),),
    "color-adjustment": (fixed.SetColorAdjustment(24, 0, 0, 10000, 10000, 10000, 0, 10000, 50, -50, 0, 0),),
    "color-space": (system.CreateColorSpace(5, COLOR_SPACE), fixed.SetColorSpace(5), fixed.DeleteColorSpace(5)),
    "color-correct-palette": (fixed.ColorCorrectPalette(1, 0, 0, 0),),
    "icm-profile": (system.SetICMProfileA(0, b"sRGB\0\0\0\0"),),
    "icm-profile-w": (system.SetICMProfileW(0, "sRGB\0\0\0\0".encode("utf-16-le")),),
    "color-space-w": (system.CreateColorSpaceW(6, COLOR_SPACE_W), fixed.SetColorSpace(6), fixed.DeleteColorSpace(6)),
    "color-match": (system.ColorMatchToTargetW(1, 0, b"", b""),),
    "font-mapping": (fixed.ForceUFIMapping(1, 2), system.SetLinkedUFIs(((1, 2),))),
    "opengl": (system.GlsRecord(bytes(8)), system.GlsBoundedRecord((0, 0, 1, 1), bytes(8))),
    "pixel-format": (system.PixelFormat(bytes(40)),),
    "escapes": (system.DrawEscape(0x1000, bytes(4)), system.ExtEscape(0x1000, bytes(4))),
    "named-escape": (system.NamedEscape(0x1000, b"x\0\0\0", b""),),
}


# (name, draw, extents): 128 plays 1:1, 51 at a non-integer 2.5x.
def pen_gaps(d):
    """Opaque gaps in the styles of CreatePen pens, and none in those of ExtCreatePen pens."""
    d.add(fixed.SetBkMode(2), fixed.SetBkColor(0x00FFFF))
    d.brush(BS_SOLID, 0xC08040)
    styles = (PS_DASH, PS_DOT, PS_ALTERNATE, PS_USERSTYLE)
    for row, style in enumerate(styles):
        for column, extended in enumerate((False, True)):
            if extended:
                entries = (4, 2) if style == PS_USERSTYLE else ()
                d.select(
                    lambda slot, style=style, entries=entries: bitmaps.ExtCreatePen(
                        slot, 0, 0, 0, 0, style, 1, 0, 0x000080, 0, entries
                    )
                )
            else:
                d.pen(PS_SOLID if style in (PS_ALTERNATE, PS_USERSTYLE) else style, 0, 0x000080)
            box = 6 + 62 * column, 5 + 31 * row, 60 + 62 * column, 29 + 31 * row
            d.add((fixed.Rectangle if row % 2 else fixed.Ellipse)(*d.rect(*box)))


FEATURES = (
    ("background", background_modes, (128, 51)),
    ("fill-modes", fill_modes, (128, 51)),
    ("curves", curves, (128, 51)),
    ("paths", paths, (128, 51)),
    ("extended-pens", extended_pens, (128, 51)),
    ("rectangle-pens", rectangle_pens, (128, 51)),
    ("crossing-strokes", crossing_strokes, (128,)),
    ("rectangle-pens-nested", rectangle_pens_nested, (128,)),
    ("brushes", brushes, (128, 51)),
    ("clip-regions", clip_regions, (128, 51)),
    ("clips-moved-in", clips_moved_in, (128, 51)),
    ("clips-moved-in-turned", turned_regions_moved_in, (128,)),
    ("clips-of-tall-paths", clips_of_tall_paths, (128,)),
    ("regions", regions, (128, 51)),
    ("flat-frames", flat_frames, (128,)),
    ("maskblt", mask_blt(True), (128, 51)),
    ("maskblt-unmasked", mask_blt(False), (128,)),
    ("maskblt-partial", partial_mask_blts, (128,)),
    ("masks-turned", turned_partial_masks, (128,)),
    ("maskblt-brush-scaled", scaled_brush_masks, (128,)),
    ("maskblt-brush-turned", turned_brush_masks, (128,)),
    ("maskblt-brush-modes", brush_masks_by_mode, (128,)),
    ("maskblt-brush-clipped", clipped_brush_masks, (128,)),
    ("maskblt-turned-modes", turned_masks_by_mode, (128,)),
    ("turned-halftone", turned_halftone, (128,)),
    ("plgblt", plg_blt(False), (128, 51)),
    ("plgblt-masked", plg_blt(True), (128,)),
    ("alphablend", alpha_blend(True), (128, 51)),
    ("alphablend-constant", alpha_blend(False), (128,)),
    ("transparentblt", transparent_blt, (128, 51)),
    ("source-transforms", source_transforms, (128, 51)),
    ("palette-sources", palette_sources, (128,)),
    ("blend-sources", blend_sources, (128,)),
    ("blends-of-nothing", blends_of_nothing, (128,)),
    ("scan-bands", scan_bands, (128, 51)),
    ("offset-ties", offset_ties, (128,)),
    ("tip-tie", runpy.run_path(str(Path(__file__).with_name("tip_tie_cases.py")))["plain"], (128,)),
    *(
        (f"color-engine-{name}-{orientation}", color_engine(orientation, transfers), (128,))
        for name, transfers in (
            ("replicated", ENGINE_REPLICATED),
            ("filtered", ENGINE_FILTERED),
            ("offset", ENGINE_OFFSET),
            ("reduced", ENGINE_REDUCED),
            ("large", ENGINE_LARGE),
        )
        for orientation in ("top-down", "bottom-up")
    ),
    ("gradientfill", gradients, (128, 51)),
    ("gradient-edges", gradient_edges, (128,)),
    ("rotated-frames", rotated_frames, (128, 51)),
    ("palettes", palettes, (128,)),
    ("flood-fill", flood_fills, (128, 51)),
    ("layout", layout, (128,)),
    ("rotation", rotation, (128, 51)),
    ("save-levels", save_levels, (128,)),
    ("comments", comments, (128,)),
    ("record-culling", record_culling(False), (128, 51)),
    ("record-culling-dense", record_culling(True), (128,)),
    ("nested-reset", nested_reset, (128,)),
    ("nested-state", nested_state, (128,)),
    ("nested-empty-and-deep", nested_empty_and_deep, (128,)),
    ("transform-limits", transform_limits, (51,)),
    ("gradient-rop2", gradient_rop2, (128,)),
    ("rotated-insideframe", rotated_insideframe, (128, 51)),
    ("rotated-color-adjustment", rotated_color_adjustment, (128,)),
    ("widened-curves", widened_curves, (128, 51)),
    ("dashed-curves", dashed_curves, (128, 51)),
    ("text-modes", text_modes, (128, 51)),
    ("text-double-bytes", text_double_bytes, (128,)),
    ("text-script-parts", text_script_parts(False), (128, 51)),
    ("text-script-parts-dx", text_script_parts(True), (128, 51)),
    ("text-script-parts-apart", text_script_parts_apart, (128, 51)),
    ("text-script-parts-bold", text_script_parts_bold, (128, 51)),
    ("text-mirrored-bold", text_mirrored_bold, (128,)),
    ("text-mixed-parts", text_mixed_parts, (128,)),
    ("text-control-characters", text_control_characters, (128,)),
    ("text-separators", text_separators, (128,)),
    ("text-mirrored-edges", text_mirrored_edges, (128,)),
    ("arabic-separators", arabic_separators, (128,)),
    ("arabic-deleted", arabic_deleted, (128,)),
    ("text-part-widths", text_part_widths, (128,)),
    ("text-control-advances", text_control_advances, (128,)),
    ("text-lone-scripts", text_lone_scripts, (128, 51)),
    ("text-apart-boxes", text_apart_boxes, (128, 51)),
    ("text-apart-ink", text_apart_ink, (128,)),
    ("text-transforms", text_transforms, (128, 51)),
    ("text-record-scales", text_record_scales, (128,)),
    ("text-records", text_records, (128, 51)),
    ("text-small-glyphs", text_small(True), (128, 51)),
    ("text-small-characters", text_small(False), (128, 51)),
    ("text-transform-styles", text_transform_styles, (128, 51)),
    ("arabic-transforms", arabic_transforms, (128, 51)),
    ("arabic-record-transforms", arabic_record_transforms, (128, 51)),
    ("arabic-transform-styles", arabic_transform_styles, (128, 51)),
    ("arabic-numbers", arabic_numbers, (128, 51)),
    ("syriac", syriac, (128, 51)),
    ("letter-forms", letter_forms, (128,)),
    ("indic-deletions", indic_deletions, (128,)),
    ("hebrew", hebrew, (128, 51)),
    ("points-beside", points_beside, (128,)),
    ("signs-alone", signs_alone, (128,)),
    ("loose-accents", loose_accents, (128,)),
    ("variation-selectors", variation_selectors, (128,)),
    ("hebrew-bitmaps", hebrew_bitmaps, (128,)),
    ("beside-scripts", beside_scripts, (128, 51)),
    ("fitted-hebrew", fitted_hebrew, (128,)),
    ("thaana", thaana, (128,)),
    ("thai", thai, (128, 51)),
    ("devanagari", devanagari, (128, 51)),
    ("indic-scripts", indic_scripts, (128, 51)),
    ("indic-layouts", indic_layouts, (128,)),
    ("indic-widths", indic_widths, (128,)),
    ("khmer", khmer, (128, 51)),
    ("myanmar", myanmar, (128, 51)),
    ("old-hangul", old_hangul, (128,)),
    ("joining-scripts", joining_scripts, (128, 51)),
    ("syllable-signs", syllable_signs, (128, 51)),
    ("syllable-orders", syllable_orders, (128, 51)),
    ("text-minimum-em", text_minimum_em, (128,)),
    ("text-slants", text_slants, (128,)),
    ("text-stretched-ems", text_stretched_ems, (128,)),
    ("text-turning-runs", text_turning_runs, (128,)),
    ("text-backward-boxes", text_backward_boxes, (128,)),
    ("scale-extents", scale_extents, (128, 51)),
    ("map-mode-again", map_mode_again, (128, 51)),
    ("dib-variants", dib_variants, (128,)),
    ("dib-usages", dib_usages, (128,)),
    ("text-justification", text_justification, (128, 51)),
    ("plgblt-mirrored-masks", plgblt_mirrored_masks, (128,)),
    ("rle-bands", rle_bands, (128,)),
    ("rle-cut-short", rle_cut_short, (128,)),
    ("many-clip-rectangles", many_clip_rectangles, (128,)),
    ("advanced-round-rects", advanced_round_rects, (128,)),
    ("invalid-modes", invalid_modes, (128,)),
    ("state-calls", state_calls, (128,)),
    ("layout-turns", layout_turns, (128,)),
    ("mirrored-shapes", mirrored_shapes, (128,)),
    ("swapped-boxes", swapped_box_fixtures.swapped_boxes, (128,)),
    ("stroke-bounds", stroke_bounds, (128,)),
    ("far-boxes", far_box_fixtures.far_boxes, (128,)),
    ("far-rectangles", far_box_fixtures.far_rectangles, (128,)),
    ("far-clips", far_clip_fixtures.far_clips(embedded_emf, region_data), (128,)),
    ("far-figures", figure_edge_fixtures.far_figures, (128,)),
    ("one-axis-too-large", figure_edge_fixtures.one_axis_too_large, (128,)),
    ("half-moves", figure_edge_fixtures.half_moves(region_data), (128,)),
    ("tall-thin-pens", figure_edge_fixtures.tall_thin_pens, (128,)),
    ("dash-lengths-and-gaps", figure_edge_fixtures.dash_lengths_and_gaps, (128,)),
    ("low-gammas", low_gammas, (128,)),
    ("color-adjustment-combos", color_adjustment_combos, (128,)),
    ("background-mode-values", background_mode_values, (128,)),
    ("pen-gaps", pen_gaps, (128,)),
    ("angle-arc-mirrored", angle_arc_mirrored, (128,)),
    ("text-metric-pages", text_metric_pages, (128,)),
    ("scaled-scans", scaled_scans, (128, 51)),
    ("clockwise-dashes", clockwise_dashes, (128, 51)),
    ("after-arc", after_arc, (128,)),
    ("dashes-carry-on", dashes_carry_on, (128,)),
    ("dashes-start-again", dashes_start_again, (128,)),
    ("lines-from-the-start", lines_from_the_start, (128,)),
    ("lines-after-arcs", lines_after_arcs, (128, 171)),
    ("turned-figures", turned_figures, (128,)),
    ("region-frames", region_frames, (128, 51)),
    ("combined-samples", combined_samples, (128, 51)),
    ("samples-outside", samples_outside, (128, 51)),
    ("scaled-masks", scaled_masks, (128, 51)),
    ("mirrored-letters", mirrored_letters, (128,)),
    ("deleted-while-selected", deleted_while_selected, (128,)),
    ("postscript-cells", postscript_cells, (128,)),
    ("postscript-hints", postscript_hints, (128,)),
    ("postscript-strokes", postscript_strokes, (128,)),
    ("postscript-columns", postscript_columns, (128,)),
    ("postscript-overshoots", postscript_overshoots, (128,)),
    ("postscript-counters", postscript_counters, (128,)),
    ("postscript-flex", postscript_flex, (128,)),
    ("postscript-forced-bold", postscript_forced_bold, (128,)),
    ("postscript-stretched", postscript_stretched, (128,)),
    ("postscript-sideways", postscript_sideways, (128,)),
    ("postscript-paper", postscript_paper, (128,)),
    ("postscript-paths", postscript_paths, (128,)),
    ("postscript-large", postscript_large, (128,)),
    *((f"state-{name}", state_record(*records), (128,)) for name, records in STATE_RECORDS.items()),
    *runpy.run_path(str(Path(__file__).with_name("bidi_cases.py")))["emf_features"](ext_text_w, text_font),
)
SCALE_NAMES = {extent: name for name, extent in EXTENTS.items()}


NOP, PATAND, SRCAND, SRCPAINT = 0x00AA0029, 0x00A000C9, 0x008800C6, 0x00EE0086
BLACKONWHITE = 1
ETO_OPAQUE, ETO_CLIPPED, ETO_NUMERICSLATIN = 0x02, 0x04, 0x800
MWT_IDENTITY, MWT_SET = 1, 4
STRIPES = rgb_dib(16, 12, lambda x, y: (255, 255, 255) if (x + y // 3) % 2 else (40, 60, 200))


def _stretch_dib_rop(d, place, source, rop, crop=None):
    """A StretchDIBits of ``source`` to design ``place`` (left, top, width, height) with ``rop``."""
    info, bits = source
    offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
    width, height = struct.unpack_from("<ii", info, 4)
    src_x, src_y, src_width, src_height = crop or (0, 0, width, abs(height))
    left, top, across, down = place
    fields = (d.u(left), d.u(top), src_x, src_y, src_width, src_height, offset, len(info), offset + len(info))
    d.add(bitmaps.StretchDIBits(-1, -1, 1000, 1000, *fields, len(bits), 0, rop, d.u(across), d.u(down), info + bits))


def corpus_options(d):
    """Options that real files use: rops without a source and with one, a stretch mode, text options, a world
    transform set outright, a cosmetic pen and text at 45 degrees, over stripes that show what the rops keep.
    """
    d.pen(PS_NULL, 0, 0)
    for index, color in enumerate((0x2060E0, 0xE0C040, 0x40A040, 0xC040C0)):
        d.brush(BS_SOLID, color)
        d.add(fixed.Rectangle(*d.rect(32 * index, 0, 32 * index + 33, 50)))
    # Blocks of the bits only: NOP keeps the picture, also with a source, and PATAND keeps where the brush is set.
    blank = dict.fromkeys(bitmaps.BitBlt.fields, 0) | {"src_m11": 1.0, "src_m22": 1.0, "background": 0xFFFFFF}
    blank |= {"bounds_left": -1, "bounds_top": -1, "bounds_right": 1000, "bounds_bottom": 1000}
    place = lambda x, y, w, h: {"x": d.u(x), "y": d.u(y), "width": d.u(w), "height": d.u(h)}  # noqa: E731
    d.add(bitmaps.BitBlt(**blank | place(4, 4, 20, 14) | {"rop": NOP}, data=b""))
    fields, data = source_fields(bitmaps.BitBlt, SOURCE)
    d.add(bitmaps.BitBlt(**fields | place(28, 4, 16, 12) | {"rop": NOP}, data=data))
    d.brush(BS_HATCHED, 0x0000C0, HS_DIAGCROSS)
    d.add(fixed.SetBkColor(0xF0F0F0))
    d.add(bitmaps.BitBlt(**blank | place(48, 4, 24, 14) | {"rop": PATAND}, data=b""))
    d.add(fixed.SetBkMode(TRANSPARENT))
    d.add(bitmaps.BitBlt(**blank | place(76, 4, 20, 14) | {"rop": PATAND}, data=b""))
    d.brush(BS_SOLID, 0x30C0F0)
    d.add(bitmaps.BitBlt(**blank | place(100, 4, 24, 14) | {"rop": PATAND}, data=b""))
    # StretchDIBits that AND and OR the source into the picture, 1:1, enlarged, reduced and cropped.
    _stretch_dib_rop(d, (4, 22, 16, 12), SOURCE, SRCAND)
    _stretch_dib_rop(d, (24, 22, 16, 12), SOURCE, SRCPAINT)
    _stretch_dib_rop(d, (44, 22, 28, 24), SOURCE, SRCAND)
    _stretch_dib_rop(d, (76, 22, 8, 6), SOURCE, SRCPAINT)
    _stretch_dib_rop(d, (88, 22, 12, 10), SOURCE, SRCPAINT, crop=(4, 2, 8, 6))
    # BLACKONWHITE keeps the dark pixels where a reduction drops some.
    d.add(fixed.SetStretchBltMode(BLACKONWHITE))
    _stretch_dib_rop(d, (104, 22, 8, 6), STRIPES, SRCCOPY)
    _stretch_dib_rop(d, (116, 22, 6, 9), STRIPES, SRCCOPY)
    _stretch_dib_rop(d, (104, 34, 8, 4), STRIPES, SRCAND)
    _stretch_dib_rop(d, (76, 36, 20, 6), STRIPES, SRCCOPY)
    _stretch_dib_rop(d, (4, 38, 32, 10), MASK, SRCCOPY)
    # ExtTextOutW clipped to its rectangle, opaque, and with the option 0x804.
    text_font(d, -d.u(11))
    d.add(fixed.SetTextColor(0x802000), fixed.SetBkColor(0xA0E0F0), fixed.SetBkMode(TRANSPARENT))
    d.add(ext_text_w(d, d.u(4), d.u(54), "AB BA", options=ETO_CLIPPED, rectangle=d.rect(6, 56, 26, 63)))
    d.add(ext_text_w(d, d.u(36), d.u(54), "BA", options=ETO_OPAQUE, rectangle=d.rect(34, 52, 62, 70)))
    d.add(ext_text_w(d, d.u(66), d.u(54), "AB", options=ETO_OPAQUE, rectangle=d.rect(70, 58, 80, 60)))
    rectangle = d.rect(88, 55, 118, 61)
    d.add(ext_text_w(d, d.u(86), d.u(54), "ABBA", options=ETO_NUMERICSLATIN | ETO_CLIPPED, rectangle=rectangle))
    d.add(fixed.SetBkMode(OPAQUE))
    d.add(ext_text_w(d, d.u(4), d.u(68), "A B", options=ETO_CLIPPED, rectangle=d.rect(8, 70, 24, 80)))
    d.add(ext_text_w(d, d.u(86), d.u(68), "BAB", options=0x804, rectangle=d.rect(84, 66, 104, 84)))
    d.add(fixed.SetBkMode(TRANSPARENT))
    # A cosmetic pen, which stays one pixel wide under a world transform set outright, also twice in a row.
    d.select(lambda slot: bitmaps.ExtCreatePen(slot, 0, 0, 0, 0, PS_SOLID, 1, BS_SOLID, 0x0000A0, 0))
    d.brush(BS_SOLID, 0x80E0FF)
    d.add(fixed.Rectangle(*d.rect(4, 86, 20, 100)))
    d.add(fixed.ModifyWorldTransform(1.5, 0.0, 0.0, 0.5, float(d.u(24)), float(d.u(86)), MWT_SET))
    d.add(fixed.Rectangle(0, 0, d.u(16), d.u(24)), fixed.Ellipse(d.u(4), d.u(4), d.u(14), d.u(20)))
    d.add(fixed.ModifyWorldTransform(0.866, 0.5, -0.5, 0.866, float(d.u(64)), float(d.u(84)), MWT_SET))
    d.add(fixed.Rectangle(0, 0, d.u(18), d.u(12)))
    d.add(fixed.ModifyWorldTransform(2.0, 0.0, 0.0, 2.0, 0.0, 0.0, 2))  # Then multiplied on the right.
    d.add(fixed.MoveToEx(0, 0), fixed.LineTo(d.u(6), d.u(4)))
    d.add(fixed.ModifyWorldTransform(1.0, 0.0, 0.0, 1.0, float(d.u(92)), float(d.u(86)), MWT_SET))
    d.add(fixed.RoundRect(0, 0, d.u(30), d.u(14), d.u(8), d.u(6)))
    d.add(fixed.ModifyWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0, MWT_IDENTITY))
    # Text at 45 degrees, with its letters upright and turned with it.
    for column, orientation in enumerate((450, 0)):
        text_font(d, -d.u(10), escapement=450, orientation=orientation)
        d.add(ext_text_w(d, d.u(8 + 60 * column), d.u(124), "AB BA"))


def cases():
    for name, draw, extents in FEATURES:
        for extent in extents:
            drawing = Drawing(extent)
            draw(drawing)
            yield f"emf-{name}-{SCALE_NAMES[extent]}", drawing.metafile()
    drawing = Drawing(128)
    corpus_options(drawing)
    yield "emf-corpus-options", drawing.metafile()
