"""EMF+ fixtures for anti-aliased shapes, in the grids of 8 by 4 and 8 by 8 samples.

Some sheets are those of emfplus_shape_fixtures.py with anti-aliasing turned
on. The others are for what only anti-aliasing shows: parts of pixels, the
smoothing modes themselves, and colours blended over others.
"""

from math import cos, pi, sin

import emfplus_shape_fixtures as shapes
from emfplus_fixtures import picture
from emfplus_shape_fixtures import (
    BEZIER,
    BLACK,
    BLUE,
    CLOSE,
    EXTENT,
    GREEN,
    HALF_BLUE,
    HALF_RED,
    LINE,
    RED,
    START,
    Sheet,
    star,
)

from pillow_wmf.emfplus import Points
from pillow_wmf.emfplus.constants import LineStyle, PenAlignment, SmoothingMode, UnitType
from pillow_wmf.emfplus.drawing import DrawEllipse, DrawRects, FillEllipse, FillPolygon, FillRects
from pillow_wmf.emfplus.fixed import (
    Clear,
    DrawPath,
    FillPath,
    Restore,
    Save,
    SetAntiAliasMode,
    SetClipRect,
    SetWorldTransform,
)

FOUR_ROWS, EIGHT_ROWS = SmoothingMode.ANTI_ALIAS_8X4, SmoothingMode.ANTI_ALIAS_8X8


def smooth(mode):
    return SetAntiAliasMode(anti_alias=mode not in (0, 1, 3), mode=mode)


def polygon(sheet, color, points, at=(0, 0), **fields):
    x, y = at
    sheet.add(FillPolygon(color, Points.floats([(x + u, y + v) for u, v in points]), color_brush=True, **fields))


def modes(sheet):
    """Every value of the mode, also those that do not exist. Each row has one of every kind of shape."""
    for row, mode in enumerate((0, 1, 2, 3, 4, 5, 6, 7, 15)):
        y = 1.3 + 14 * row
        sheet.add(smooth(mode), FillRects(RED, ((2.3, y, 8.4, 5.02), (12.4, y + 0.2, 0.4, 6.3)), color_brush=True))
        polygon(sheet, BLUE, ((0, 0), (8.02, 0), (8.02, 4.4), (0, 4.4)), (15.3, y + 0.02))
        polygon(sheet, GREEN, star(0, 0, 6), (33.4, y + 5.7), winding=row % 2 == 1)
        sheet.add(FillEllipse(HALF_RED, (42.2, y, 12.4, 9.7), color_brush=True))
        for index, color in enumerate((BLACK, HALF_BLUE)):
            pen = sheet.pen(1.0, color)
            sheet.lines([(0, 0), (12, 3.4), (4, 9.2)], pen, at=(57.3 + 14 * index, y))
            sheet.add(DrawRects(((85.6 + 10 * index, y + 0.5, 7, 8),), pen=pen))
        sheet.lines([(0, 0), (12, 9.4)], sheet.pen(1.0, BLACK, line_style=LineStyle.DASH), at=(106.3, y))
        sheet.add(DrawEllipse((118.4, y, 7.2, 9.6), pen=sheet.pen(1.0, RED)))


def rectangles(sheet):
    """Rectangles at steps of a 32nd of a pixel, which have no rounding of their own here."""
    sheet.add(smooth(FOUR_ROWS))
    for index in range(64):
        if index == 32:
            sheet.add(smooth(EIGHT_ROWS))
        x, y, part = 2 + 16 * (index % 8), 2 + 16 * (index // 8), index % 32 / 32
        color = (BLACK, HALF_RED)[index // 8 % 2]
        sheet.add(
            FillRects(
                color,
                (
                    (x + part, y + 0.3, 5.4, 4.2),
                    (x + 7, y + part, 4.1, 4.5),
                    (x, y + 6.2, 4, 0.2 + part),
                    (x + 5.6, y + 6.2, 0.1 + part, 5.3),
                    # These overlap, and blend twice.
                    (x + 8.2, y + 6, 3.5, 5.5),
                    (x + 9 + part, y + 7.7, 3.5, 5),
                    # As large as a sample and less.
                    (x + 0.4 + part, y + 10, 0.13, 0.3),
                    (x + 2.9, y + 9.6 + part, 0.3, 0.1),
                ),
                color_brush=True,
            )
        )


def slivers(sheet):
    """Shapes narrower than a pixel, in every direction, and figures that share an edge."""
    for half, mode in enumerate((FOUR_ROWS, EIGHT_ROWS)):
        sheet.add(smooth(mode))
        top = 64 * half
        for index in range(24):
            angle = 2 * pi * index / 24 + 0.05
            u, v = cos(angle), sin(angle)
            width = 0.15 + index % 6 / 5
            polygon(
                sheet,
                (BLACK, HALF_RED)[index % 2],
                [(5 * u, 5 * v), (29 * u - width * v, 29 * v + width * u), (29 * u, 29 * v)],
                (31.3, top + 31.6),
            )
        for index in range(8):
            # A quadrilateral in two triangles, whose common edge is in both.
            x, y = 64.4 + 8 * index, top + 2.3 + index / 8
            corners = (0, 0), (6.3, 0.7 + index / 3), (5.2, 14.1), (0.8, 12.6 - index)
            polygon(sheet, HALF_BLUE, (corners[0], corners[1], corners[2]), (x, y))
            polygon(sheet, HALF_BLUE, (corners[0], corners[2], corners[3]), (x, y))
            sheet.add(FillEllipse(GREEN, (x, top + 20 + index / 8, 0.2 + index / 4, 7.4), color_brush=True))
            sheet.add(FillEllipse(BLACK, (x + index / 7, top + 31.3, 0.8 + index / 6, 0.9), color_brush=True))
            polygon(sheet, RED, ((0, 0), (0.6, 20), (0.6 + index / 8, 20)), (x + index / 5, top + 36))


def fill_modes(sheet):
    """Figures over others in both fill modes, with edges that cross within a pixel or coincide."""
    ring = [(0, 0), (12, 0), (12, 12), (0, 12), (3.2, 3.4), (3.2, 8.7), (8.8, 8.7), (8.8, 3.4)]
    lens = [(0, 6), (3, -3), (9, 15), (12, 6), (9.6, 1), (2.6, 10), (0, 6)]
    for half, mode in enumerate((FOUR_ROWS, EIGHT_ROWS)):
        sheet.add(smooth(mode))
        for index, winding in enumerate((False, True)):
            at = 64 * half, 64 * index
            polygon(sheet, RED, star(15, 15, 14), at, winding=winding)
            polygon(sheet, HALF_BLUE, star(15.3, 45.2, 14, points=11, skip=5), at, winding=winding)
            figures = [(x + 33.3, y + 2.6) for x, y in ring] + [(x + 41.6, y + 8.4) for x, y in ring]
            path = sheet.path(figures, ((START, LINE, LINE, LINE | CLOSE) * 4), winding=winding, at=at)
            sheet.add(FillPath(sheet.define(shapes.BRUSH, shapes.SolidBrush(HALF_RED)), path=path))
            path = sheet.path(lens, (START, *(BEZIER,) * 6), winding=winding, at=(at[0] + 34.2, at[1] + 30.7))
            sheet.add(FillPath(sheet.define(shapes.BRUSH, shapes.SolidBrush(GREEN)), path=path))
            # A very flat zigzag crosses itself many times in one row.
            flat = [(i % 2 * 26 + i / 9, 0.17 * i) for i in range(15)]
            polygon(sheet, BLACK, flat, (at[0] + 33.2, at[1] + 50.3), winding=winding)
            polygon(sheet, BLACK, [(x, 2.3 * y) for x, y in flat], (at[0] + 33.2, at[1] + 55.3), winding=winding)


def colors(sheet):
    """Many alphas over many colours, with whole and partly covered pixels."""
    sheet.add(Clear(0xFFB0D080))
    for index in range(16):
        shade = 0xFF000000 | (17 * index) << 16 | (255 - 13 * index) << 8 | (80 * index % 256)
        sheet.add(FillRects(shade, ((8 * index, 0, 8, 100),), color_brush=True, compressed=True))
    for half, mode in enumerate((FOUR_ROWS, EIGHT_ROWS)):
        sheet.add(smooth(mode))
        for index, alpha in enumerate((1, 2, 5, 17, 60, 127, 128, 200, 254, 255)):
            # Long and flat, so that coverage changes slowly along the edges.
            y = 1.2 + 64 * half + 6.2 * index
            color = alpha << 24 | (0x10D0F0, 0xFFFFFF, 0x000000, 0xF08020, 0x0000FF)[index % 5]
            polygon(sheet, color, ((1, 0), (126, 2.3), (125, 5.7), (2, 4.1)), (0, y))
    sheet.add(FillEllipse(0x00FF0000, (10, 10, 100, 100), color_brush=True))


def borders(sheet):
    """Shapes that the edges of the picture cut, or that only just reach it."""
    sheet.add(smooth(FOUR_ROWS))
    for index in range(16):
        if index == 8:
            sheet.add(smooth(EIGHT_ROWS))
        at = 2.2 + 7.8 * index
        reach = index % 8 / 8 - 0.53
        sheet.add(
            FillRects(
                (RED, HALF_BLUE)[index % 2],
                (
                    (at, -3, 2.6, 3 + reach),
                    (-3, at, 3 + reach, 2.6),
                    (at, EXTENT - 1 - reach, 2.6, 5),
                    (EXTENT - 1 - reach, at, 5, 2.6),
                ),
                color_brush=True,
            )
        )
        sheet.lines([(0, 0), (8.3, 9.6)], sheet.pen(1.0 + index % 3), at=(at + 2.2, -5.1))
        sheet.lines([(0, 0), (6.3, -7.6)], sheet.pen(1.0 + index % 3, HALF_RED), at=(at + 2.2, EXTENT + 3))
    sheet.add(
        FillEllipse(HALF_RED, (-20.4, 20.3, 60, 40), color_brush=True),
        FillEllipse(GREEN, (90.2, 60.6, 60, 40), color_brush=True),
        DrawEllipse((-300.3, 12.4, 400, 1000), pen=sheet.pen(1.0)),
        DrawEllipse((20.3, -900.4, 1000, 1000), pen=sheet.pen(4.3, HALF_BLUE)),
    )
    polygon(sheet, HALF_RED, ((-500, 70), (700, 90), (-500, 74)))


def insets(sheet):
    """Pens inside figures, which GDI+ makes of whole pixels with their corners cut off."""
    for half, mode in enumerate((FOUR_ROWS, EIGHT_ROWS)):
        sheet.add(smooth(mode))
        top = 64 * half
        for index, width in enumerate((0.4, 1.0, 2.3, 6.0)):
            pen = sheet.pen(width, (BLACK, HALF_RED)[index % 2], alignment=PenAlignment.INSET)
            x = 32 * index
            sheet.add(
                DrawEllipse((x + 1.3, top + 1.2, 14, 17.5), pen=pen),
                DrawRects(((x + 17.4, top + 1.3, 12, 7), (x + 17.6, top + 10.3, 9.2, 1.1)), pen=pen),
            )
            sheet.lines(star(8, 29, 8), pen, at=(x, top), closed=True)
            sheet.lines([(17, 15), (29, 18.6), (19, 29), (21, 14)], pen, at=(x, top))
            # Two figures with holes, and an open one over them.
            figures = [(2, 0), (26, 3), (24, 21), (0, 18), (8, 6), (8, 14), (18, 14), (18, 6), (4, 10), (27, 12)]
            path = sheet.path(figures, (*(START, LINE, LINE, LINE | CLOSE) * 2, START, LINE), at=(x + 2.2, top + 39.6))
            sheet.add(DrawPath(pen, path=path))


def scales(sheet):
    """Ellipses and a star scaled 1e5 and 2^20 times, each placed so that an edge of its fill or stroke crosses its cell.

    Columns: the fill, a pen one unit wide, the same pen inset, a pen one pixel wide, and the star with the inset pen.
    Rows: each scale without anti-aliasing, then with it.
    """
    diagonal = 0.70710678
    tip = star(0, 0, 10)[0]
    for row, (scale, mode) in enumerate((s, m) for s in (1e5, 2.0**20) for m in (0, FOUR_ROWS)):
        pens = (
            None,
            sheet.pen(1.0),
            sheet.pen(1.0, alignment=PenAlignment.INSET),
            sheet.pen(1.0, BLUE, UnitType.PIXEL),
            sheet.pen(1.0, RED, alignment=PenAlignment.INSET),
        )
        # Where the edge in question lies, in world units from the centre.
        edges = ((10 * diagonal,) * 2, (10.5 * diagonal,) * 2, (9 * diagonal,) * 2, (10 * diagonal,) * 2, tip)
        for column, (pen, (u, v)) in enumerate(zip(pens, edges, strict=True)):
            x, y = 16 * column, 16 * row
            sheet.add(Save(0), SetClipRect((x, y, 16, 16), combine=0), smooth(mode))
            sheet.add(SetWorldTransform((scale, 0.0, 0.0, scale, x + 8 - u * scale, y + 8 - v * scale)))
            if pen is None:
                sheet.add(FillEllipse(BLACK, (-10, -10, 20, 20), color_brush=True))
            elif column == 4:
                sheet.lines(star(0, 0, 10), pen, closed=True)
            else:
                sheet.add(DrawEllipse((-10, -10, 20, 20), pen=pen))
            sheet.add(Restore(0))


# Sheets of their own, then those that exist without anti-aliasing, with the grid to draw them in.
SHEETS = modes, rectangles, slivers, fill_modes, colors, borders, insets, scales
SMOOTHED = {
    shapes.fill_records: FOUR_ROWS,
    shapes.hairlines: EIGHT_ROWS,
    shapes.outlined_hairlines: FOUR_ROWS,
    shapes.hairline_dashes: EIGHT_ROWS,
    shapes.widths: FOUR_ROWS,
    shapes.joins: EIGHT_ROWS,
    shapes.miter_limits: EIGHT_ROWS,
    shapes.caps: FOUR_ROWS,
    shapes.anchors: EIGHT_ROWS,
    shapes.dashes: FOUR_ROWS,
    shapes.compound: EIGHT_ROWS,
    shapes.curves: FOUR_ROWS,
    shapes.draw_records: EIGHT_ROWS,
    shapes.far_away: FOUR_ROWS,
}


def cases():
    for draw in SHEETS:
        sheet = Sheet(1, 1)
        draw(sheet)
        yield f"emfplus-antialias-{draw.__name__.replace('_', '-')}", picture(sheet)
    for draw, mode in SMOOTHED.items():
        sheet = Sheet(*shapes.SHEETS[draw])
        sheet.add(smooth(mode))
        draw(sheet)
        yield f"emfplus-antialias-{draw.__name__.replace('_', '-')}", picture(sheet)
