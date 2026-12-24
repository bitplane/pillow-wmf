"""Shapes, clips and pens at values where one way to work them out shows other pixels than the next.

The seeds are those of cells where the ways that could be told apart differ; most random cells are the same with all.
"""

from math import cos, sin
from random import Random

from pillow_wmf.constants import BS_SOLID, PS_GEOMETRIC, PS_SOLID, RGN_COPY
from pillow_wmf.emf import bitmaps, fixed, variable

OPAQUE, PS_DASH = 2, 1
BOUNDS = 0, 0, 0, 0
COLORS = 0x2060C0, 0xA06020
STOCK_NULL_PEN, STOCK_NULL_BRUSH = 0x80000008, 0x80000005


def _cell(index, side, transform, records):
    """A square of the sheet with its own clip, in which the records draw under a transform about its corner."""
    row, column = divmod(index, 128 // side)
    x, y = column * side, row * side
    *linear, dx, dy = transform
    return [
        fixed.SaveDC(),
        fixed.IntersectClipRect(x, y, x + side - 1, y + side - 1),
        fixed.SetWorldTransform(*map(float, linear), float(dx + x), float(dy + y)),
        *records,
        fixed.RestoreDC(-1),
    ]


# Figures with points that are too large to convert

FAR = 1 << 30
# The transform, whether the points have 16 bits, and what near and far logical coordinates are.
WAYS = (
    ((16384, 0, 0, 1, 7 - 16384, 0), True, (1, 1), (0, 15), (32767, -32768), ()),
    ((1, 0, 0, -16384, 0, 16384 + 7), True, (0, 15), (1, 1), (), (32767, -32768)),
    ((0, 16384, 1, 0, 0, 7 - 16384), True, (1, 1), (0, 15), (32767, -32768), ()),
    ((0.5, 16384, 1, 1, 0, 0), True, (0, 0), (0, 15), (32767, -32768), ()),
    ((1.5, 0, 0, 1.5, 3, 2), False, (0, 7), (0, 7), (FAR, -FAR), (FAR, -FAR)),
    ((0.8, 0.6, -0.6, 0.8, 7, 1), False, (0, 11), (0, 11), (FAR, -FAR), (FAR, -FAR)),
    ((-1.5, 0.25, 0.5, 2, 7, 2), False, (-5, 4), (0, 6), (FAR, -FAR), (FAR, -FAR)),
    ((1.5, 0.5, 0, 1.5, 2, 1), False, (0, 8), (0, 6), (FAR, -FAR), (FAR, -FAR)),
)
KINDS = "Polygon", "PolyPolygon", "Polyline", "PolyPolyline", "PolyBezier", "PolylineTo", "PolyBezierTo", "PolyDraw"
# fmt: off
FIGURE_SEEDS = (
    5, 19, 106, 10, 59, 0, 94, 97, 13, 7, 22, 87, 31, 13, 19, 131,
    13, 14, 8, 36, 8, 81, 102, 23, 3, 42, 4, 99, 47, 34, 97, 30,
    18, 20, 2, 32, 4, 108, 5, 64, 87, 50, 24, 67, 1, 88, 13, 127,
    45, 47, 5, 39, 2, 90, 1, 138, 6, 17, 6, 6, 4, 51, 0, 55,
)
# fmt: on


def figure_cell(index, seed):
    row, column = divmod(index, 8)
    transform, short, across, down, far_x, far_y = WAYS[row]
    kind, random = KINDS[column], Random(seed * 64 + index)

    def points(count):
        found = []
        for _ in range(count):
            x, y = random.randint(*across), random.randint(*down)
            axis = random.choice([axis for axis, far in enumerate((far_x, far_y)) if far])
            if random.random() < 0.4:
                x, y = (random.choice(far_x), y) if axis == 0 else (x, random.choice(far_y))
            found.append((x, y))
        return tuple(found)

    pen = (PS_DASH, 0) if row < 4 or column % 2 else (PS_SOLID, 2)
    records = [
        fixed.SetBkMode(OPAQUE),
        fixed.SetBkColor(0x40A040),
        fixed.CreatePen(1, *pen, 0, COLORS[(row + column) % 2]),
        fixed.CreateBrushIndirect(2, BS_SOLID, COLORS[(row + column) % 2], 0),
        fixed.SelectObject(1 if column > 1 or row == 3 else STOCK_NULL_PEN),
        fixed.SelectObject(2),
    ]
    draw = getattr(variable, kind + "16" * short)
    if kind.startswith("PolyPoly"):
        data = (tuple(points(4) for _ in range(2)),)
    elif kind == "PolyDraw":
        data = points(5), bytes((6, 2, 2, 6, 2))
    else:
        data = (points({"PolyBezier": 7, "PolyBezierTo": 6}.get(kind, 5)),)
    if kind.endswith("To"):
        records.append(fixed.MoveToEx(*points(1)[0]))
    return _cell(index, 16, transform, [*records, draw(BOUNDS, *data)])


def far_figures(d):
    """Each record that draws lines and curves, with 16 and with 32 bits, where some points are too large."""
    for index, seed in enumerate(FIGURE_SEEDS):
        d.add(*figure_cell(index, seed))


# One coordinate of which the other is too large


def one_axis_too_large(d):
    """A triangle whose third corner lies ever further down, by powers of two: is it still to the right?

    Six rows where x does not depend on y, and as many where it does but y adds nothing, or adds something.
    """
    d.add(
        fixed.CreateBrushIndirect(1, BS_SOLID, COLORS[0], 0), fixed.SelectObject(1), fixed.SelectObject(STOCK_NULL_PEN)
    )
    for index in range(256):
        band, step = divmod(index, 96)
        size = 2.0 ** (28 + step)
        m21, corner = ((0, (4, 0)), (0.25, (4, 0)), (0.25, (4, 4)))[band]
        sign = -1 if index % 2 else 1
        figure = variable.Polygon(BOUNDS, ((0, 0), corner, (0, 7)))
        d.add(*_cell(index, 8, (1.5, sign * size / 4, m21, 1, 0, 0), [figure]))


# Clips moved by nearly half a pixel

TURNS = *((cos(a), sin(a), -sin(a), cos(a)) for a in (0.35, 2.3)), (1.1, 0.3, 0.7, -0.9), (-0.7, 1.3, 1.1, 0.45)
SCALES = (1.1, 0, 0, 0.7), (-0.7, 0, 0, 1.9)
LEAST = 0.5 - 2**-25  # Half a pixel in single precision, once half a pixel is added in that.
CLOSEST = (LEAST, 1, -1, LEAST), (-LEAST, 1, 1, -LEAST), (0.25, 0.25, LEAST, -LEAST), (LEAST, 0.5, 0.5, -LEAST)
# fmt: off
MOVES = (
    (-2771, -28711), (13815, -8748), (17995, 17050), (-19388, 9209), (-1085, 5365), (-6564, 1885),
    (-1548, -18759), (27578, 5777), (-21301, 14808), (-1660, -18210), (-4685, 26065), (-348, -6685),
    (23101, -23007), (-6268, -13381), (3428, 28731), (20980, 9435), (11029, 27585), (8205, 18306),
    (20338, -8281), (-6604, 14006), (25439, -14152), (-1214, 277), (-20803, -8875), (-2055, 22908),
    (-17718, 10040), (-21615, 21976), (9648, 19301), (-26952, -15839), (13018, 3535), (-2570, 21535),
    (-13764, 22511), (26269, 27911), (-4096, -24877), (9551, -23344), (-5858, -26425), (22409, -27535),
    (-28275, -9846), (18585, -27943), (-23310, -20205), (-63, -29308), (-17241, -16375), (29275, 28655),
    (22809, 21676), (21091, -10671), (9220, 28595), (29847, 5554), (889, -9765), (-23115, 17153),
    (-29001, 18558), (4802, -21373), (-17812, -23569), (-24800, -15555), (12352, -2805), (-857, 24575),
    (29514, -17240), (-5120, 19227), (11700, 15005), (27225, 24300), (25867, -26915), (1929, 16845),
    (1, 0), (0, 1), (0, -1), (1, 0),
)
# fmt: on


def half_moves(region_data):
    """Clips brought into their cells by OffsetClipRgn, nearly half a pixel from where they come to lie.

    The last four are the largest number below a half, and turned scales whose moves are made of such numbers.
    """

    def draw(d):
        for index, (x, y) in enumerate(MOVES):
            world = (*TURNS, *SCALES)[index % 6] if index < 60 else CLOSEST[index - 60]
            d.add(*move_cell(index, world, x, y, region_data))

    return draw


def moved(world, x, y):
    m11, m12, m21, m22 = world
    return x * m11 + y * m21, x * m12 + y * m22


def move_cell(index, world, x, y, region_data):
    row, column = divmod(index, 8)
    dx, dy = (int(value // 1) for value in moved(world, x, y))
    left, top = 16 * column + 4 - dx, 16 * row + 4 - dy
    return [
        fixed.SaveDC(),
        variable.ExtSelectClipRgn(RGN_COPY, region_data([(left, top, left + 7, top + 7)])),
        fixed.SetWorldTransform(*map(float, world), 0.0, 0.0),
        fixed.OffsetClipRgn(x, y),
        fixed.SetWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
        fixed.CreateBrushIndirect(1, BS_SOLID, COLORS[(row + column) % 2], 0),
        fixed.SelectObject(1),
        fixed.SelectObject(STOCK_NULL_PEN),
        fixed.Rectangle(-10, -10, 200, 200),
        fixed.RestoreDC(-1),
    ]


# Thin pens that are taller than wide

SQUEEZES = (0.01, 0.1), (0.005, 0.13), (-0.01, 0.1), (0.01, -0.07)
SQUEEZES += (-0.004, -0.09), (0.02, 0.17), (0.002, 0.05), (0.006, 0.21)
# fmt: off
PEN_SEEDS = (
    116, 104, 249, 152, 325, 321, 218, 107, 92, 23, 92, 124, 17, 130, 16, 1,
    8, 635, 1009, 226, 802, 191, 428, 240, 163, 88, 250, 96, 73, 117, 259, 33,
    69, 34, 1099, 704, 68, 110, 512, 980, 216, 158, 241, 38, 7, 19, 17, 12,
    68, 1741, 341, 107, 21, 135, 178, 138, 223, 40, 30, 86, 96, 82, 12, 65,
)
# fmt: on


def pen_cell(index, seed):
    row, column = divmod(index, 8)
    (across, down), random = SQUEEZES[column], Random(seed * 64 + index)
    width = round(random.choice((1.6, 2, 3, 4, 5, 7)) / abs(down))
    geometric = row > 5
    color = COLORS[(row + column) % 2]
    pen = (
        bitmaps.ExtCreatePen(1, 0, 0, 0, 0, PS_GEOMETRIC, width, BS_SOLID, color, 0)
        if geometric
        else fixed.CreatePen(1, PS_SOLID, width, 0, color)
    )
    points = tuple(
        (round(random.uniform(1, 14) / abs(across)), round(random.uniform(1, 14) / abs(down)))
        for _ in range(random.choice((2, 3, 4)))
    )
    transform = across, 0, 0, down, 15 * (across < 0), 15 * (down < 0)
    draw = variable.Polygon if row % 2 else variable.Polyline
    records = [pen, fixed.SelectObject(1), fixed.SelectObject(STOCK_NULL_BRUSH), draw(BOUNDS, points)]
    return _cell(index, 16, transform, records)


def tall_thin_pens(d):
    """Lines with pens that a transform makes thinner than a quarter of a pixel, but not low."""
    for index, seed in enumerate(PEN_SEEDS):
        d.add(*pen_cell(index, seed))


# Pens that measure lines in world units, where a transform has no inverse or a line is too long in them

PS_ENDCAP_SQUARE, PS_ENDCAP_FLAT, PS_JOIN_MITER, PS_USERSTYLE = 0x100, 0x200, 0x2000, 7
MOST = 1 << 30
# The transform when the path is stroked, not when it is drawn: with an inverse only without the translation, or not.
MEASURES = (
    (1, 1e30, 0, 1, 3, 0),
    (1, 0, 1e30, 1, 0, 3),
    (1, 0, 0, 1e-10, 0, 9),
    (1, 0, 1e12, 1, 0, 0),
    (1, 1e12, 0, 1, 0, 0),
    (1, 0, 4e8, 1, 0, 0),
    (1, 4.5e8, 0, 1, 0, 0),
    (1, 0, 0, 1e-10, 0, 0),
)
MEASURING_PENS = (
    (PS_ENDCAP_FLAT, ()),
    (PS_ENDCAP_SQUARE, ()),
    (PS_ENDCAP_FLAT | PS_JOIN_MITER, ()),
    (PS_ENDCAP_FLAT | PS_DASH, ()),
    (PS_ENDCAP_FLAT | PS_USERSTYLE, (40, 25)),
    (PS_ENDCAP_FLAT | PS_USERSTYLE, (MOST, MOST // 2)),
    (PS_ENDCAP_FLAT | PS_JOIN_MITER, ()),
    (PS_ENDCAP_SQUARE, ()),
)


PS_DOT = 2
CROSSING = "PolyPolyline", "PolyPolyline16", "PolyPolygon", "PolyDraw", "StrokePath", "StrokeAndFillPath", "Polyline"
CROSSING_SEEDS = 188, 54, 12, 93, 188, 3, 0


def crossing_cell(row, seed):
    """Two dotted figures that cross, whose gaps have a colour: are those of the second one above the first one?"""
    kind, random = CROSSING[row], Random(seed * 64 + row)
    first, second = (tuple((random.randint(1, 14), random.randint(1, 14)) for _ in range(4)) for _ in range(2))
    records = [
        fixed.SetBkMode(OPAQUE),
        fixed.SetBkColor(0x40A040),
        fixed.CreatePen(1, PS_DOT, 0, 0, COLORS[row % 2]),
        fixed.CreateBrushIndirect(2, BS_SOLID, 0xC0E0E0, 0),
        fixed.SelectObject(1),
        fixed.SelectObject(2),
    ]
    if kind == "PolyDraw":
        records.append(variable.PolyDraw(BOUNDS, first + second, bytes((6, 2, 2, 2) * 2)))
    elif kind.endswith("Path"):
        figures = [variable.Polyline(BOUNDS, figure) for figure in (first, second)]
        records += [fixed.BeginPath(), *figures, fixed.EndPath(), getattr(fixed, kind)(*BOUNDS)]
    elif kind == "Polyline":  # Each in a call of its own.
        records += [variable.Polyline(BOUNDS, figure) for figure in (first, second)]
    else:
        records.append(getattr(variable, kind)(BOUNDS, (first, second)))
    # Half a pixel to the right is no matter of whole pixels, for which GDI draws several polylines in its own way.
    return _cell(8 * row + 8, 16, (1, 0, 0, 1, 0.5 if row == 1 else 0, 0), records)


def measuring_cell(index):
    """The last two columns fill the figure too, and widen it to fill that."""
    row, column = divmod(index, 8)
    style, entries = MEASURING_PENS[column]
    if row in (5, 6) and column in (3, 4):  # Lines a billion units long would have millions of short dashes.
        style, entries = MEASURING_PENS[4][0], ((MOST // 4, MOST // 8), (MOST // 3, MOST // 9))[column - 3]
    *linear, dx, dy = MEASURES[row]
    x, y = 16 * column, 16 * row
    transform = *map(float, linear), float(x + dx if dx else 0), float(y + dy if dy else 0)
    color = COLORS[(row + column) % 2]
    pen = bitmaps.ExtCreatePen(1, 0, 0, 0, 0, PS_GEOMETRIC | style, 3, BS_SOLID, color, 0, entries)
    figure = variable.Polyline(BOUNDS, ((3, 3), (12, 5), (5, 12)))
    end = [fixed.StrokePath(*BOUNDS)]
    if column == 6:
        end = [fixed.StrokeAndFillPath(*BOUNDS)]
    elif column == 7:
        end = [fixed.WidenPath(), fixed.SetWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0), fixed.FillPath(*BOUNDS)]
    records = [
        pen,
        fixed.CreateBrushIndirect(2, BS_SOLID, 0x40A040, 0),
        fixed.SelectObject(1),
        fixed.SelectObject(2),
        fixed.BeginPath(),
        figure,
        fixed.EndPath(),
        fixed.SetWorldTransform(*transform),
        *end,
    ]
    return _cell(index, 16, (1, 0, 0, 1, 0, 0), records)


def dash_lengths_and_gaps(d):
    """Pens with styles, square caps and mitres under transforms in which a line's length can't be told.

    The first column, but for its first cell, has gaps of several figures instead.
    """
    for index in range(64):
        if index % 8 or not index:
            d.add(*measuring_cell(index))
        else:
            d.add(*crossing_cell(index // 8 - 1, CROSSING_SEEDS[index // 8 - 1]))
