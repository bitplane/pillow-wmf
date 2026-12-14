"""EMF+ fixtures for aliased shapes: one sheet of cells for each group of features.

Coordinates have fractions that fall on both sides of GDI+'s rounding, but
none exactly halfway between two of its units, because the placement of a file
scales by very slightly less than 1.
"""

from math import cos, pi, sin

from emfplus_fixtures import picture

from pillow_wmf.emfplus import Points, Writer
from pillow_wmf.emfplus.brushes import SolidBrush
from pillow_wmf.emfplus.constants import (
    DashCap,
    LineCap,
    LineJoin,
    LineStyle,
    PathPointFlag,
    PathPointType,
    PenAlignment,
    UnitType,
)
from pillow_wmf.emfplus.drawing import (
    DrawArc,
    DrawBeziers,
    DrawClosedCurve,
    DrawCurve,
    DrawEllipse,
    DrawLines,
    DrawPie,
    DrawRects,
    FillClosedCurve,
    FillEllipse,
    FillPie,
    FillPolygon,
    FillRects,
)
from pillow_wmf.emfplus.fixed import Clear, DrawPath, FillPath, StrokeFillPath
from pillow_wmf.emfplus.paths import Path
from pillow_wmf.emfplus.pens import Pen

BLACK, RED, GREEN, BLUE = 0xFF000000, 0xFFFF0000, 0xFF008000, 0xFF0000FF
HALF_RED, HALF_BLUE = 0x80FF0000, 0x800000FF
EXTENT = 128
CAPS = LineCap.FLAT, LineCap.SQUARE, LineCap.ROUND, LineCap.TRIANGLE
JOINS = LineJoin.MITER, LineJoin.BEVEL, LineJoin.ROUND, LineJoin.MITER_CLIPPED
DASH_CAPS = DashCap.FLAT, DashCap.ROUND, DashCap.TRIANGLE
STYLES = LineStyle.DASH, LineStyle.DOT, LineStyle.DASH_DOT, LineStyle.DASH_DOT_DOT
START, LINE, BEZIER = PathPointType.START, PathPointType.LINE, PathPointType.BEZIER
CLOSE, DASH_MODE = PathPointFlag.CLOSE, PathPointFlag.DASH_MODE


PATH, BRUSH = 62, 63
PENS = 48


class Sheet(Writer):
    """A picture divided into cells, whose coordinates start at the cell."""

    def __init__(self, columns, rows, **options):
        super().__init__(**options)
        self.columns, self.rows = columns, rows
        self.pens = 0

    def cells(self, *axes):
        """(x, y, column value, row value) for each cell of a grid of two sequences."""
        for row, down in enumerate(axes[1]):
            for column, across in enumerate(axes[0]):
                yield column * EXTENT / self.columns, row * EXTENT / self.rows, across, down

    def pen(self, width=1.0, color=BLACK, unit=UnitType.WORLD, **fields):
        # Enough identifiers for the records of one call to use different pens.
        self.pens += 1
        return self.define(self.pens % PENS, Pen(width, SolidBrush(color), unit, **fields))

    def lines(self, points, pen, *, at=(0, 0), closed=False):
        x, y = at
        self.add(DrawLines(Points.floats([(x + u, y + v) for u, v in points]), pen=pen, closed=closed))

    def path(self, points, types, *, winding=False, at=(0, 0)):
        x, y = at
        return self.define(PATH, Path.create([(x + u, y + v) for u, v in points], types, winding=winding))


def star(x, y, radius, points=5, skip=2, turn=0.1):
    return [
        (x + radius * sin(turn + 2 * pi * skip * i / points), y - radius * cos(turn + 2 * pi * skip * i / points))
        for i in range(points)
    ]


def fill_records(sheet):
    """Every filling record, and each of its encodings."""
    sheet.add(Clear(0xFFFFFFE0))
    sheet.add(
        FillRects(
            HALF_RED,
            ((2, 2, 20, 12), (12, 8, 18, 14), (4, 20, 0, 5), (10, 30, -5, 5)),
            compressed=True,
            color_brush=True,
        ),
        FillRects(HALF_BLUE, ((34.3, 2.6, 20.2, 12.1), (44.7, 8.4, 9.95, 14.55)), color_brush=True),
    )
    for index, winding in enumerate((False, True)):
        whole = [(round(x), round(y)) for x, y in star(76 + 32 * index, 14, 13)]
        for points, color in (
            (Points.floats(star(76 + 32 * index, 14, 13)), RED),
            (Points.integers([(x, y + 28) for x, y in whole]), GREEN),
            (Points.relative([(x, y + 56) for x, y in whole]), BLUE),
        ):
            sheet.add(FillPolygon(color, points, color_brush=True, winding=winding))
    sheet.add(
        FillEllipse(GREEN, (2.4, 30.2, 25.3, 16.6), color_brush=True),
        FillEllipse(BLUE, (34, 30, 24, 17), compressed=True, color_brush=True),
        FillPie(RED, 20.0, 250.0, (2.5, 52.5, 25.0, 20.0), color_brush=True),
        FillPie(RED, 300.0, -100.0, (34, 52, 25, 20), compressed=True, color_brush=True),
    )
    for index, tension in enumerate((0.0, 0.5, 1.5)):
        for row, winding in enumerate((False, True)):
            points = Points.floats(star(14 + 26 * index, 88 + 26 * row, 11, turn=0.3))
            sheet.add(FillClosedCurve(BLUE, tension, points, color_brush=True, winding=winding))
    figures = [
        (0, 0),
        (30, 0),
        (30, 30),
        (0, 30),
        (5, 5),
        (5, 25),
        (25, 25),
        (25, 5),
        (15, 0),
        (40, 10),
        (-5, 20),
        (15, 30),
    ]
    types = (START, *(LINE,) * 2, LINE | CLOSE) * 2 + (START, *(BEZIER,) * 3)
    for index, winding in enumerate((False, True)):
        path = sheet.path(figures, types, winding=winding, at=(90.3, 78.2 + 25 * index))
        brush = sheet.define(BRUSH, SolidBrush(HALF_RED))
        sheet.add(FillPath(brush, path=path))


def fill_rounding(sheet):
    """Shapes whose edges cross the pixel grid in steps of a 64th.

    Rectangles and upright polygons round to a sixteenth of a pixel, other
    outlines finer, so the columns differ.
    """
    for step in range(16):
        edge = step / 16 + (1 / 64 if step % 2 else -1 / 64)
        x, y = 1 + edge, 2 + 8 * (step % 16) - edge
        sheet.add(FillRects(RED, ((x, y % 126, 6, 5),), color_brush=True))
        for column, points in enumerate(
            (
                ((0, 0), (6, 0), (6, 5), (0, 5)),
                ((0, 0), (6, 0), (6, 5), (0, 5), (0, 0)),
                ((0, 0), (6, 0), (6, 5), (3, 5), (0, 5)),
                ((0, 0), (6, 0.04), (6, 5), (0, 5)),
                ((0, 0), (6, 0.2), (6.1, 5), (0.2, 5.1)),
                ((0, 0), (7, 1), (2, 6)),
            )
        ):
            left = x + 10 * (column + 1)
            polygon = Points.floats([(left + u, y % 126 + v) for u, v in points])
            sheet.add(FillPolygon(BLUE, polygon, color_brush=True))
        sheet.add(
            FillEllipse(GREEN, (x + 72, y % 126, 6 + edge, 5), color_brush=True),
            FillPie(GREEN, 45.0, 270.0 + step, (x + 84, y % 126, 7, 6), color_brush=True),
            # As thin as a pixel and less.
            FillRects(BLACK, ((x + 96, y % 126, 5, edge + 0.1),), color_brush=True),
            FillPolygon(
                BLACK,
                Points.floats([(x + 104, y % 126), (x + 112, y % 126 + 2), (x + 104, y % 126 + 1.1)]),
                color_brush=True,
            ),
        )


def hairlines(sheet):
    """Opaque one-pixel lines, which are drawn without an outline."""
    pen = sheet.pen()
    for index in range(40):
        angle = 2 * pi * index / 40 + 0.03
        sheet.lines([(4 * cos(angle), 4 * sin(angle)), (30 * cos(angle), 30 * sin(angle))], pen, at=(31.5, 31.5))
    for index in range(24):
        # Short lines with ends at various places in their pixels, in both directions.
        u, v = index % 8 / 8 + 1 / 32, index // 8 / 3 + 1 / 32
        x, y = 66 + 7.5 * (index % 8), 3 + 10 * (index // 8)
        sheet.lines([(u, v), (4 + v, 2 + u)], pen, at=(x, y))
        sheet.lines([(4 + u, 5 + v), (v, 8 + u)], pen, at=(x, y))
    for index, width in enumerate((0.0, 0.3, 1.0, 1.5)):
        pen = sheet.pen(width)
        sheet.lines([(0, 0), (12.4, 3.3), (2.2, 11.6)], pen, at=(66.3 + 15 * index, 36.2), closed=index % 2 == 1)
        sheet.add(DrawRects(((66.5 + 15 * index, 51.5, 10, 8),), pen=pen))
    # Every figure of more than 32 points is drawn in parts.
    points = [(3 * i, 8 * (i % 2) + i / 10) for i in range(41)]
    sheet.lines(points, sheet.pen(color=RED), at=(2.5, 66.5))
    sheet.lines(points[:32], sheet.pen(color=GREEN), at=(2.5, 80.5), closed=True)
    # Lines that cross the edges of the picture.
    pen = sheet.pen(color=BLUE)
    for index in range(8):
        sheet.lines([(-20.3 - index, 92 + 4 * index), (150.7, 100.4 + 3.3 * index)], pen)
        sheet.lines([(5 + 16 * index, 95.5), (9.3 + 14.1 * index, 400 + index)], pen)


def outlined_hairlines(sheet):
    """One-pixel strokes that are filled: translucent ones, and all with curves."""
    pen = sheet.pen(color=HALF_RED)
    for index in range(40):
        angle = 2 * pi * index / 40 + 0.03
        sheet.lines([(4 * cos(angle), 4 * sin(angle)), (30 * cos(angle), 30 * sin(angle))], pen, at=(31.5, 31.5))
    for index in range(16):
        sweep = 2 * pi * index / 16 + 0.1
        corner = [(0, 0), (7, 0.4), (7 + 6 * cos(sweep), 0.4 + 6 * sin(sweep))]
        sheet.lines(corner, pen, at=(66.3 + 15 * (index % 4), 7.6 + 15 * (index // 4)), closed=index % 2 == 1)
    points = [(3 * i, 8 * (i % 2) + i / 10) for i in range(41)]
    sheet.lines(points, pen, at=(2.5, 66.5))
    sheet.lines(points[:32], pen, at=(2.5, 80.5), closed=True)
    sheet.add(DrawRects(((100.5, 82.5, 20, 8),), pen=pen))
    for color, x in ((BLACK, 0), (HALF_BLUE, 64)):
        pen = sheet.pen(color=color)
        sheet.add(
            DrawEllipse((x + 2.3, 97.2, 20.5, 28.1), pen=pen),
            DrawArc(200.0, 200.0, (x + 25.1, 97.4, 16, 12), pen=pen),
            DrawPie(30.0, 100.0, (x + 25.1, 106.4, 16, 18), pen=pen),
            DrawBeziers(Points.floats([(x + 44, 100), (x + 70, 98), (x + 35, 130), (x + 60, 122)]), pen=pen),
        )


def hairline_dashes(sheet):
    """Dashes of one-pixel pens, opaque and translucent."""
    for row, color in enumerate((BLACK, HALF_RED)):
        for index, style in enumerate(STYLES):
            pen = sheet.pen(color=color, line_style=style, dash_offset=0.6 * index)
            y = 3.5 + 64 * row + 6 * index
            sheet.lines([(3, 0), (60, 2.2)], pen, at=(0, y))
            sheet.lines([(0, 0), (20, 14), (3, 13)], pen, at=(66.2 + 15 * index, y - 4 * index), closed=index % 2 == 1)
        for index, (pattern, offset) in enumerate(
            (((5.0, 2.0, 1.5), 0.0), ((0.3, 0.4), 0.0), ((4.0, 3.0), -2.5), ((4.0, 3.0), 100.25), ((2.0,), 1.0))
        ):
            pen = sheet.pen(color=color, width=1.2, dash_pattern=pattern, dash_offset=offset)
            sheet.lines([(0, 0), (50, 3.3)], pen, at=(3.2, 64 * row + 29.5 + 6 * index))
        pen = sheet.pen(color=color, line_style=LineStyle.DASH, dash_cap=DashCap.ROUND)
        sheet.add(
            DrawEllipse((62.5, 64 * row + 28.5, 24, 20), pen=pen),
            DrawRects(((92.5, 64 * row + 28.5, 30, 12),), pen=pen),
            DrawCurve(
                0.5,
                0,
                3,
                Points.floats([(90, 64 * row + 46), (100, 64 * row + 60), (110, 64 * row + 46), (124, 64 * row + 58)]),
                pen=pen,
            ),
        )
        # A thinner pen has dashes as long as a wider one's. A custom style needs a pattern.
        sheet.lines([(0, 0), (30, 0)], sheet.pen(0.2, color, line_style=LineStyle.DASH), at=(57, 64 * row + 60.5))
        sheet.lines([(0, 0), (30, 0)], sheet.pen(color=color, line_style=LineStyle.CUSTOM), at=(57, 64 * row + 56.5))


def joins(sheet):
    """Each join at turns from slight to sharp, to both sides."""
    for x, y, turn, join in sheet.cells([pi * (i + 0.5) / 4 for i in range(8)], JOINS):
        pen = sheet.pen(4.6, HALF_RED, join=join)
        sheet.lines([(1.5, 8.3), (8, 8.3), (8 + 6 * cos(turn), 8.3 - 6 * sin(turn))], pen, at=(x, y))
        sheet.lines([(2, 24), (9, 24), (5.5, 28 + 3 * turn / pi)], pen, at=(x, y - 2), closed=True)


def miter_limits(sheet):
    """Limits that cut the tip off at some turns, or never."""
    for x, y, limit, join in sheet.cells(
        (0.5, 1.0, 1.2, 1.5, 2.0, 3.0, 5.0, 10.0), (LineJoin.MITER, LineJoin.MITER_CLIPPED)
    ):
        pen = sheet.pen(4.0, HALF_BLUE, join=join, miter_limit=limit)
        for row, reach in enumerate((0.8, 2.5, 5.0)):
            sheet.lines([(3, 0), (12, reach), (3, 2 * reach)], pen, at=(x - 1, y + 5 + 19 * row))


def widths(sheet):
    """Lines in many directions, with widths around the least one and above."""
    for x, y, width, color in sheet.cells((1.45, 1.6, 2.0, 2.5), (BLACK, HALF_RED)):
        pen = sheet.pen(width, color)
        for index in range(12):
            angle = 2 * pi * index / 12 + 0.07
            sheet.lines(
                [(4 * cos(angle), 4 * sin(angle)), (14 * cos(angle), 14 * sin(angle))], pen, at=(x + 16, y + 16)
            )
        sheet.add(
            DrawRects(((x + 2.2, y + 35.6, 12, 9),), pen=pen),
            DrawEllipse((x + 17.4, y + 35.3, 12, 9), pen=pen),
            DrawRects(((x + 3, y + 50, 26, 10),), pen=sheet.pen(width * 2.2, color)),
        )


def caps(sheet):
    for x, y, start, end in sheet.cells(CAPS, CAPS):
        sheet.lines([(8, 5), (23, 12.3)], sheet.pen(6.4, HALF_RED, start_cap=start, end_cap=end), at=(x, y))
        sheet.lines([(26, 18), (14, 25), (6, 18.4)], sheet.pen(3.0, BLACK, start_cap=start, end_cap=end), at=(x, y))


def anchors(sheet):
    """Anchors of every size, also where they are longer than the line."""
    kinds = LineCap.NO_ANCHOR, LineCap.SQUARE_ANCHOR, LineCap.ROUND_ANCHOR, LineCap.DIAMOND_ANCHOR, LineCap.ARROW_ANCHOR
    for x, y, width, kind in sheet.cells((1.0, 3.0, 5.0), kinds):
        pen = sheet.pen(width, HALF_RED, start_cap=kind, end_cap=LineCap.ARROW_ANCHOR)
        sheet.lines([(8, 6), (30, 10.3)], pen, at=(x, y))
        pen = sheet.pen(width, HALF_BLUE, start_cap=LineCap.ROUND, end_cap=kind, line_style=LineStyle.DASH)
        sheet.lines([(6, 16), (20, 21), (26, 19), (32, 16)], pen, at=(x, y))
        sheet.lines([(38, 19), (40, 20)], pen, at=(x, y))


def dashes(sheet):
    """Wide dashes by style, cap and offset, along a corner."""
    for x, y, cap, style in sheet.cells(DASH_CAPS, STYLES):
        for index, offset in enumerate((0.0, 1.7)):
            pen = sheet.pen(3.3, (HALF_RED, HALF_BLUE)[index], line_style=style, dash_cap=cap, dash_offset=offset)
            sheet.lines([(3, 4), (36, 6.2), (30, 13)], pen, at=(x + 2, y + 14 * index))


def closed_dashes(sheet):
    """Dashes around closed figures, with caps at their ends and patterns of odd length."""
    patterns = ((3.0, 1.0), 0.0), ((2.0, 1.0, 0.5), 0.0), ((0.5, 0.7), 0.4), ((4.0, 2.5), -1.3)
    for x, y, (pattern, offset), cap in sheet.cells(patterns, DASH_CAPS):
        pen = sheet.pen(3.0, HALF_RED, dash_pattern=pattern, dash_offset=offset, dash_cap=cap, join=LineJoin.ROUND)
        sheet.add(DrawRects(((x + 3.3, y + 3.2, 24, 14),), pen=pen))
        sheet.add(DrawEllipse((x + 3.3, y + 23.2, 12, 14), pen=pen))
        # The ends of the line have its own caps where a dash reaches them.
        pen = sheet.pen(
            3.0,
            HALF_BLUE,
            dash_pattern=pattern,
            dash_offset=offset,
            dash_cap=cap,
            start_cap=LineCap.SQUARE,
            end_cap=LineCap.ROUND,
        )
        sheet.lines([(20, 25), (28, 25), (28, 37), (19, 37)], pen, at=(x, y))


def compound(sheet):
    arrays = (0.0, 1.0), (0.0, 0.3, 0.7, 1.0), (0.2, 0.5), (0.0, 0.15, 0.4, 0.6, 0.8, 1.0)
    for x, y, array, cap in sheet.cells(arrays, CAPS):
        pen = sheet.pen(
            8.0, HALF_RED, compound=array, start_cap=cap, end_cap=cap, join=LineJoin.ROUND if cap else LineJoin.MITER
        )
        sheet.lines([(6, 5), (25, 7), (10, 15)], pen, at=(x, y))
        pen = sheet.pen(
            4.0,
            BLACK,
            compound=array,
            line_style=LineStyle.DASH,
            dash_cap=cap if cap != LineCap.SQUARE else DashCap.FLAT,
        )
        sheet.add(DrawArc(160.0, -130.0, (x + 5, y + 9.5, 22, 18), pen=pen))


def insets(sheet):
    """Pens inside closed figures. Open ones stay centred, and so do the other alignments."""
    plain = (
        {},
        {"line_style": LineStyle.DASH},
        {"line_style": LineStyle.DASH, "dash_cap": DashCap.ROUND},
        {"join": LineJoin.ROUND},
    )
    for x, y, fields, width in sheet.cells(plain, (1.0, 2.0, 5.0)):
        pen = sheet.pen(width, HALF_RED, alignment=PenAlignment.INSET, **fields)
        sheet.add(
            DrawRects(((x + 2.3, y + 2.2, 12, 14),), pen=pen),
            DrawEllipse((x + 17.2, y + 2.4, 12.5, 14), pen=pen),
        )
        sheet.lines([(x, y) for x, y in star(8, 29, 8)], pen, at=(x, y), closed=True)
        sheet.lines([(18, 22), (28, 24), (20, 34)], pen, at=(x, y))
    pen = sheet.pen(4.0, HALF_BLUE, alignment=PenAlignment.LEFT, compound=(0.0, 0.4, 0.6, 1.0))
    sheet.add(DrawRects(((115.2, 118.3, 9, 6),), pen=pen))


# A square and an angle, joined by a line. The angle's box holds the hole of the square's stroke, but not the
# square, and GDI+ finds holes by such boxes.
MISTAKEN_HOLE = (
    *((10, 4), (30, 4), (30, 24), (10, 24), (8, 27), (8, 8)),
    *((4, 8), (4, 30), (26, 30), (26, 27), (8, 27), (10, 24)),
)


def inset_crossings(sheet):
    """Inset pens along paths whose figures cross, where those that turn in opposite ways cancel out."""
    square, back = [(3, 3), (27, 4), (26, 27), (4, 26)], [(26, 27), (27, 4), (3, 3), (4, 26)]
    closed = (START, LINE, LINE, LINE | CLOSE)
    across, down = [(0, 14), (31, 17)], [(16, 31), (14, 0), (6, 31)]
    inner = [(9, 1), (21, 1), (21, 30), (9, 30)]
    paths = (
        (square + across, (*closed, START, LINE)),
        (square + across[::-1] + down, (*closed, START, LINE, START, LINE, LINE)),
        (square + inner, closed * 2),
        (square + inner[::-1] + across, (*closed * 2, START, LINE)),
        (back + across, (*closed, START, LINE)),
        (MISTAKEN_HOLE, (START, *(LINE,) * 10, LINE | CLOSE)),
        (star(15, 16, 15) + across, (START, *(LINE,) * 3, LINE | CLOSE, START, LINE)),
        ([(16, 1), (40, 1), (40, 30), (16, 30), (-8, 30), (-8, 1), (16, 1)], (START, *(BEZIER,) * 5, BEZIER | CLOSE)),
    )
    for x, y, (points, types), (width, color) in sheet.cells(paths[:4], ((2.0, BLACK), (5.0, HALF_RED))):
        pen = sheet.pen(width, color, alignment=PenAlignment.INSET)
        sheet.add(DrawPath(pen, path=sheet.path(points, types, at=(x, y))))
    for x, y, (points, types), (width, color) in sheet.cells(paths[4:], ((1.0, BLACK), (5.0, HALF_BLUE))):
        pen = sheet.pen(width, color, alignment=PenAlignment.INSET)
        sheet.add(DrawPath(pen, path=sheet.path(points, types, winding=True, at=(x, y + 64))))


def pen_transforms(sheet):
    transforms = (
        (1.0, 0.0, 0.0, 3.0, 0.0, 0.0),
        (0.2, 0.0, 0.0, 1.0, 5.0, 5.0),
        (cos(0.6), sin(0.6), -0.3 * sin(0.6), 0.3 * cos(0.6), 0.0, 0.0),
        (-1.0, 0.0, 0.5, 1.0, 0.0, 0.0),
    )
    fields = (
        {"join": LineJoin.ROUND, "end_cap": LineCap.ROUND},
        {"line_style": LineStyle.DASH},
        {"end_cap": LineCap.ARROW_ANCHOR},
    )
    for x, y, transform, extra in sheet.cells(transforms, fields):
        pen = sheet.pen(2.4, HALF_RED, transform=transform, **extra)
        sheet.lines([(6, 5), (25, 9), (9, 17)], pen, at=(x, y))
    units = UnitType.DISPLAY, UnitType.PIXEL, UnitType.POINT, UnitType.INCH, UnitType.DOCUMENT, UnitType.MILLIMETER
    for index, unit in enumerate(units):
        # Widths of about 1 and 4 pixels, if the unit counts.
        size = {UnitType.POINT: 72, UnitType.INCH: 1, UnitType.DOCUMENT: 300, UnitType.MILLIMETER: 25.4}.get(
            unit, 96
        ) / 96
        sheet.lines([(0, 0), (15, 3)], sheet.pen(size, BLACK, unit), at=(3 + 21 * index, 68))
        sheet.lines([(0, 0), (15, 3)], sheet.pen(size, BLACK, unit, line_style=LineStyle.DASH), at=(3 + 21 * index, 75))
        sheet.lines([(0, 0), (15, 3)], sheet.pen(4 * size, HALF_BLUE, unit), at=(3 + 21 * index, 84))
        sheet.lines(
            [(0, 0), (15, 3)], sheet.pen(4 * size, HALF_BLUE, unit, line_style=LineStyle.DASH), at=(3 + 21 * index, 95)
        )
        sheet.lines(
            [(0, 0), (15, 3)], sheet.pen(0.6, HALF_RED, unit, start_cap=LineCap.ROUND), at=(3 + 21 * index, 106)
        )
    # Trivial and refused fields.
    sheet.lines([(0, 0), (30, 4)], sheet.pen(-5.0), at=(4, 115))
    sheet.lines([(0, 0), (30, 4)], sheet.pen(4.0, dash_pattern=(1.0, 0.0)), at=(45, 115))
    sheet.lines([(0, 0), (30, 4)], sheet.pen(4.0, compound=(0.6, 0.2)), at=(85, 115))


def curves(sheet):
    """Splines by tension and part, and arcs by angle, wide and thin."""
    points = [(3, 18), (9, 4), (15, 20), (21, 5), (28, 16)]
    parts = (0.5, 0, 4), (0.5, 1, 2), (1.2, 0, 4), (-0.8, 2, 2)
    for x, y, (tension, offset, segments), width in sheet.cells(parts, (1.0, 2.7)):
        pen = sheet.pen(width, BLACK)
        placed = Points.floats([(x + u, y + v) for u, v in points])
        sheet.add(
            DrawCurve(tension, offset, segments, placed, pen=pen),
            DrawClosedCurve(tension, placed, pen=sheet.pen(1.0, HALF_RED)),
        )
    for index in range(16):
        x, y = 2.3 + 15.6 * (index % 8), 66.2 + 16 * (index // 8)
        start, sweep = 47.0 * index - 100, 31.0 * index - 230
        sheet.add(DrawArc(start, sweep, (x, y, 12.4, 11.3 + index / 10), pen=sheet.pen((1.0, 2.2)[index // 8])))
    sheet.add(
        DrawArc(0.0, 360.0, (3, 100, 20, 25), pen=sheet.pen(3.0, HALF_BLUE)),
        DrawArc(90.0, -500.0, (28, 100, 20, 25), pen=sheet.pen(3.0, HALF_BLUE)),
        DrawPie(10.0, 80.0, (53, 92, 30, 30), pen=sheet.pen(3.0, HALF_RED)),
        DrawPie(200.0, 400.0, (80, 100, 20, 25), pen=sheet.pen(3.0, HALF_RED)),
        DrawBeziers(
            Points.floats([(102, 100), (140, 100), (90, 125), (124, 125), (124, 118), (118, 112), (112, 118)]),
            pen=sheet.pen(2.6),
        ),
        # An incomplete curve, and an ellipse without area.
        DrawBeziers(Points.floats([(102, 100), (140, 120), (90, 125), (124, 100), (110, 90)]), pen=sheet.pen(2.6)),
        DrawEllipse((104.5, 104, 0, 18), pen=sheet.pen(2.0)),
    )


def draw_records(sheet):
    """Every stroking record in each encoding, and paths with several figures."""
    pen = sheet.pen(2.0, HALF_RED)
    points = [(4, 4), (28, 6), (20, 24), (8, 20)]
    for index, encode in enumerate((Points.floats, Points.integers, Points.relative)):
        placed = encode([(x + 32 * index, y) for x, y in points])
        sheet.add(
            DrawLines(placed, pen=pen, closed=index == 1),
            DrawBeziers(encode([(x + 32 * index, y + 26) for x, y in points]), pen=pen),
            DrawClosedCurve(0.5, encode([(x + 32 * index, y + 52) for x, y in points]), pen=pen),
            DrawCurve(0.5, 0, 3, encode([(x + 32 * index, y + 78) for x, y in points]), pen=pen),
        )
    sheet.add(
        DrawRects(((99, 4, 20, 8), (102, 8, 20, 8)), pen=pen, compressed=True),
        DrawRects(((99.4, 20.3, 20, 8), (105, 24, 0, 8)), pen=pen),
        DrawEllipse((99, 34, 24, 12), pen=pen, compressed=True),
        DrawPie(20.0, 200.0, (99, 50, 24, 12), pen=pen, compressed=True),
        DrawArc(20.0, 200.0, (99, 66, 24, 12), pen=pen, compressed=True),
    )
    figures = [(0, 0), (10, 2), (8, 12), (14, 2), (24, 2), (24, 12), (14, 12), (30, 8), (34, 0), (38, 14), (44, 8)]
    types = [START, LINE, LINE, START, LINE, LINE, LINE | CLOSE, START, BEZIER, BEZIER, BEZIER]
    brush = sheet.define(BRUSH, SolidBrush(0xFFC0E0C0))
    for index, width in enumerate((1.0, 4.0)):
        pen = sheet.pen(width, color=(BLACK, HALF_BLUE)[index], end_cap=LineCap.ROUND)
        path = sheet.path(figures, types, at=(4.2 + 60 * index, 108.3))
        sheet.add(StrokeFillPath(pen, brush, 0xFFFFFFFF, path=path))
    # Figures marked as dashes have the caps of dashes.
    pen = sheet.pen(5.0, start_cap=LineCap.SQUARE, end_cap=LineCap.SQUARE, dash_cap=DashCap.ROUND)
    path = sheet.path([(101, 88), (112, 88), (101, 98), (112, 98)], [START | DASH_MODE, LINE, START, LINE | DASH_MODE])
    sheet.add(DrawPath(pen, path=path))


def far_away(sheet):
    """Shapes that reach far beyond the picture, up to where GDI+ draws nothing."""
    for index, far in enumerate((1e3, 3e4, 1e6, 8e6, 1e8, 2e9)):
        y = 4.5 + 10 * index
        sheet.add(
            FillEllipse(HALF_BLUE, (24 - far, y - 1, far, 7), color_brush=True),
            FillPolygon(
                0xFFFFC080, Points.floats([(32, y), (far, y - 3), (far, y + 1), (32, y + 5)]), color_brush=True
            ),
        )
        sheet.lines([(60, y), (far, y + far / 64)], sheet.pen(1.0, BLACK))
        sheet.lines([(50, y + 2), (-far, y + 4)], sheet.pen(3.0, HALF_RED))
    sheet.add(
        DrawEllipse((-4000.5, 70.2, 8030, 4000), pen=sheet.pen(1.0, RED)),
        DrawEllipse((-40000.5, 66.2, 80090, 40000), pen=sheet.pen(3.0, HALF_RED)),
        DrawBeziers(Points.floats([(-3000, 64), (4000, 90), (-4000, 100), (3000, 128)]), pen=sheet.pen(1.0, BLUE)),
    )


SHEETS = {
    fill_records: (1, 1),
    fill_rounding: (1, 1),
    hairlines: (1, 1),
    outlined_hairlines: (1, 1),
    hairline_dashes: (1, 1),
    widths: (4, 2),
    joins: (8, 4),
    miter_limits: (8, 2),
    caps: (4, 4),
    anchors: (3, 5),
    dashes: (3, 4),
    closed_dashes: (4, 3),
    compound: (4, 4),
    insets: (4, 3),
    inset_crossings: (4, 4),
    pen_transforms: (4, 6),
    curves: (4, 5),
    draw_records: (1, 1),
    far_away: (1, 1),
}


def cases():
    for draw, grid in SHEETS.items():
        sheet = Sheet(*grid)
        draw(sheet)
        yield f"emfplus-shapes-{draw.__name__.replace('_', '-')}", picture(sheet)
