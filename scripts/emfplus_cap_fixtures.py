"""EMF+ fixtures for custom line caps, most of them aliased and anti-aliased.

Colours are translucent, so that a cap which overlaps its line in the other
direction shows as a hole.
"""

from math import cos, pi, sin

from emfplus_antialias_fixtures import EIGHT_ROWS, FOUR_ROWS, smooth
from emfplus_fixtures import picture
from emfplus_shape_fixtures import (
    BEZIER,
    BLACK,
    CLOSE,
    HALF_BLUE,
    HALF_RED,
    JOINS,
    LINE,
    START,
    Sheet,
)

from pillow_wmf.emfplus import Points
from pillow_wmf.emfplus.constants import (
    DashCap,
    HatchStyle,
    LineCap,
    LineJoin,
    LineStyle,
    PenAlignment,
    SmoothingMode,
    UnitType,
)
from pillow_wmf.emfplus.drawing import DrawArc, DrawBeziers, DrawCurve, DrawRects
from pillow_wmf.emfplus.fixed import DrawPath, ResetWorldTransform, SetClipRect, SetWorldTransform
from pillow_wmf.emfplus.paths import AdjustableArrowCap, CustomLineCap, Path

OPEN = (START, LINE, LINE)
TRIANGLE = START, LINE, LINE | CLOSE


def shape(points, types=None, *, winding=False):
    return Path.create(points, types or (START, *(LINE,) * (len(points) - 2), LINE | CLOSE), winding=winding)


def filled(points, types=None, *, inset=0.0, **fields):
    return CustomLineCap(LineCap.FLAT, inset, fill_path=shape(points, types), **fields)


def stroked(points, types=OPEN, *, inset=0.0, **fields):
    return CustomLineCap(LineCap.FLAT, inset, line_path=shape(points, types), **fields)


def capped(sheet, width, color=HALF_RED, *, start=None, end=None, **fields):
    """A pen with custom caps at either end."""
    for name, cap in ("start", start), ("end", end):
        if cap is not None:
            fields |= {f"{name}_cap": LineCap.CUSTOM, f"custom_{name}_cap": cap}
    return sheet.pen(width, color, **fields)


HEAD = [(-2, -3), (0, 0), (2, -3)]
NOTCHED = [(0, 0), (2, -3), (0, -2), (-2, -3)]
DROP = [(0, 1), (3, -1), (2, -4), (0, -4), (-2, -4), (-3, -1), (0, 1)]
DROP_TYPES = START, *(BEZIER,) * 5, BEZIER | CLOSE
TWO = [(0, 0), (2, -2), (-2, -2), (-2, -3), (2, -3), (2, -4), (-2, -4)]
TWO_TYPES = START, LINE, LINE | CLOSE, START, LINE, LINE, LINE | CLOSE


def filled_caps(sheet):
    """Filled paths: in both directions, notched, curved, open, off the axis, and in two parts."""
    caps = (
        (filled(HEAD, inset=3.0), filled(HEAD[::-1], inset=1.0)),
        (filled(NOTCHED, inset=2.0), filled(NOTCHED)),
        (filled(DROP, DROP_TYPES, inset=2.0), filled([(-2, 1), (2, 1), (0, -2)], OPEN, inset=0.5)),
        (filled(TWO, TWO_TYPES, inset=3.5), filled([(1, 1), (4, -1), (1, -3), (-1, -2)], inset=-2.0)),
    )
    for x, y, (start, end), width in sheet.cells(caps, (1.0, 1.7, 3.0)):
        sheet.lines([(7, 8), (25, 14)], capped(sheet, width, start=start, end=end), at=(x, y))
        sheet.lines([(22, 25), (10, 33), (3, 29)], capped(sheet, width, HALF_BLUE, start=end, end=start), at=(x, y))


def stroked_caps(sheet):
    """Stroked paths, with the joins and caps of their own and any width."""
    ends = LineCap.FLAT, LineCap.SQUARE, LineCap.ROUND, LineCap.TRIANGLE
    for x, y, (join, cap), width in sheet.cells(list(zip(JOINS, ends, strict=True)), (1.0, 1.8, 2.6)):
        head = stroked(HEAD, join=join, start_cap=cap, end_cap=LineCap.ROUND, inset=1.0)
        box = stroked([(-1.5, 0), (1.5, 0), (1.5, -2), (-1.5, -2)], TRIANGLE[:2] + TRIANGLE[1:], join=join, inset=2.0)
        sheet.lines([(5, 8), (28, 12)], capped(sheet, width, start=box, end=head), at=(x, y))
        bow = stroked([(-2, -2), (-1, 1), (1, 1), (2, -2)], (START, *(BEZIER,) * 3), start_cap=cap, end_cap=cap)
        sheet.lines(
            [(5, 35), (12, 26), (24, 30)],
            capped(sheet, width, HALF_BLUE, start=bow, end=stroked([(-2, 0), (2, 0)], (START, LINE), end_cap=cap)),
            at=(x, y),
        )


def arrow_caps(sheet):
    """Adjustable arrows by size, filled and not, with their middles moved in both directions."""
    sizes = (2.0, 2.0), (3.0, 5.0), (6.0, 3.0), (4.0, 4.0)
    insets = 0.0, 0.0, 2.0, -1.0
    for x, y, (size, inset), width in sheet.cells(list(zip(sizes, insets, strict=True)), (1.0, 1.6, 2.5, 4.0)):
        for index, fill in enumerate((1, 0)):
            cap = AdjustableArrowCap(*size, inset, fill, join=index * LineJoin.ROUND)
            pen = capped(sheet, width, (HALF_RED, HALF_BLUE)[index], end=cap, start=cap if width < 2 else None)
            sheet.lines([(4, 5), (27, 9 + index)], pen, at=(x, y + 14 * index))


def cap_fields(sheet):
    """Scales and hot spots, both paths at once, an arrow's unused fields, and what has no effect."""
    head, spots = [(-2, -3), (0, 1), (2, -3)], ((0.0, 0.0), (2.0, 0.0), (0.0, -2.0), (1.0, 1.5))
    for x, y, spot, (width, scale) in sheet.cells(spots, ((1.0, 2.0), (2.5, 1.0), (3.0, 0.4), (2.0, 1.6))):
        start = filled(head, inset=1.0, width_scale=scale, fill_hot_spot=spot, line_hot_spot=(9, 9))
        end = stroked(head, inset=1.0, width_scale=scale, line_hot_spot=spot, fill_hot_spot=(9, 9))
        sheet.lines([(8, 7), (25, 7.6)], capped(sheet, width, start=start, end=end), at=(x, y))
        both = CustomLineCap(
            LineCap.TRIANGLE, 2.0, shape(HEAD), shape(HEAD, OPEN), start_cap=LineCap.ARROW_ANCHOR, width_scale=scale
        )
        arrow = AdjustableArrowCap(3, 3, 0, 1, start_cap=2, end_cap=1, width_scale=scale, fill_hot_spot=spot)
        sheet.lines([(8, 21), (25, 24)], capped(sheet, width, HALF_BLUE, start=both, end=arrow), at=(x, y))


def cap_insets(sheet):
    """Where the line ends within its cap: along corners and curves, beyond the cap, and on lines that it covers."""
    for x, y, inset, width in sheet.cells((0.0, 1.5, 4.0, -2.0), (1.6, 3.0)):
        cap, outline = filled(HEAD, inset=inset), stroked(HEAD, inset=inset)
        pen = capped(sheet, width, start=cap, end=outline)
        sheet.lines([(5, 5), (8, 6), (9, 9), (20, 10), (25, 8), (26, 5)], pen, at=(x, y))
        placed = Points.floats([(x + u, y + v) for u, v in ((6, 27), (6, 12), (24, 14), (25, 29))])
        sheet.add(DrawBeziers(placed, pen=capped(sheet, width, HALF_BLUE, start=outline, end=cap)))
        sheet.add(DrawArc(200.0, 250.0, (x + 10, y + 33, 14, 10), pen=pen))
        # Shorter than the cap, and without a length.
        sheet.lines([(3, 52), (5, 53)], pen, at=(x, y))
        sheet.lines([(14, 55), (14, 55)], pen, at=(x, y))
        sheet.lines([(20, 50), (21, 51), (22, 53), (21, 54)], pen, at=(x, y))


def cap_dashes(sheet):
    """Caps on dashed, compound and inset pens, and on figures of which only some are closed."""
    styles = (
        {"line_style": LineStyle.DASH},
        {"line_style": LineStyle.DOT, "dash_cap": DashCap.ROUND, "dash_offset": 0.7},
        {"compound": (0.0, 0.3, 0.7, 1.0)},
        {"alignment": PenAlignment.INSET},
    )
    figures = [(4, 34), (12, 36), (9, 42), (16, 34), (26, 34), (26, 42), (16, 42), (4, 47), (18, 53), (27, 48)]
    types = START, LINE, LINE, START, LINE, LINE, LINE | CLOSE, START, LINE, LINE
    for x, y, fields, width in sheet.cells(styles, (1.3, 3.5)):
        arrow, head = AdjustableArrowCap(3, 3), stroked(HEAD, inset=1.0, end_cap=LineCap.ROUND)
        pen = capped(sheet, width, start=head, end=arrow, **fields)
        sheet.lines([(5, 6), (26, 8), (12, 16)], pen, at=(x, y))
        curve = Points.floats([(x + u, y + v) for u, v in ((4, 24), (12, 18), (20, 28), (28, 20))])
        sheet.add(DrawCurve(0.5, 0, 3, curve, pen=capped(sheet, width, HALF_BLUE, start=arrow, **fields)))
        sheet.add(DrawPath(pen, path=sheet.path(figures, types, at=(x, y))))
        sheet.add(DrawRects(((x + 6, y + 56, 18, 4),), pen=pen))


def cap_transforms(sheet):
    """Pens and worlds that stretch, turn and mirror.

    Each line has a pen of its own, and none that is made thin has a stroked cap: Windows
    turns the caps of a mirrored pen at each use, and takes thin ones for even thinner.
    """
    angle = 0.6
    pens = (
        (1.0, 0.0, 0.0, 3.0, 0.0, 0.0),
        (cos(angle), sin(angle), -0.4 * sin(angle), 0.4 * cos(angle), 5.0, 5.0),
        (-1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
        (1.0, 0.0, 0.5, -1.3, 0.0, 0.0),
    )
    start, end = filled(HEAD, inset=1.0), stroked([*HEAD, (0, -2)], (*OPEN, LINE), inset=1.0, join=LineJoin.ROUND)
    for x, _, (transform, last), row in sheet.cells(list(zip(pens, (end, start, end, end), strict=True)), range(3)):
        pen = capped(sheet, 2.2, start=start, end=last, transform=transform)
        sheet.lines([(8, 7), (24, 9 + row)], pen, at=(x, 14 * row))
    worlds = (
        (1.7, 0.0, 0.0, 0.8),
        (0.8, 0.5, -0.5, 0.8),
        (-1.0, 0.2, 0.0, 1.0),
        (0.3, 0.0, 0.4, 1.9),
    )
    for index, (world, transform) in enumerate(zip(worlds, (None, *pens[1:]), strict=True)):
        sheet.add(SetWorldTransform((*world, 16 + 32 * index, 62)))
        last = start if index % 2 else end
        sheet.lines([(-7, -6), (6, 2)], capped(sheet, 1.8, start=start, end=last, transform=transform))
        sheet.lines([(5, 8), (-6, 13)], capped(sheet, 1.0, BLACK, end=AdjustableArrowCap(3, 4, 1)))
    sheet.add(ResetWorldTransform())
    units = UnitType.DISPLAY, UnitType.PIXEL, UnitType.POINT, UnitType.INCH, UnitType.DOCUMENT, UnitType.MILLIMETER
    for index, unit in enumerate(units):
        size = {UnitType.POINT: 72, UnitType.INCH: 1, UnitType.DOCUMENT: 300, UnitType.MILLIMETER: 25.4}.get(unit, 96)
        size /= 96
        x = 3 + 21 * index
        sheet.lines([(2, 88), (15, 91)], capped(sheet, 3 * size, unit=unit, start=start, end=end), at=(x, 0))
        sheet.lines([(2, 105), (15, 108)], capped(sheet, size, BLACK, unit=unit, start=end, end=start), at=(x, 0))


def cap_edges(sheet):
    """Lines beside a clip, whose caps may reach into it.

    GDI+ estimates how far a cap extends, and not well for one that lies to
    one side, so that some lines do not show at all.
    """
    sideways = [(0, 0), (9, -1), (9, -3), (0, -2)]
    caps = (
        filled([(-9, -3), (0, 1), (9, -3)], inset=1.0),
        filled(sideways, inset=1.0),
        stroked(sideways, (START, LINE, LINE, LINE), inset=1.0, join=LineJoin.BEVEL),
        stroked([(-u, v) for u, v in sideways], (START, LINE, LINE, LINE), inset=1.0, miter_limit=3.0),
        AdjustableArrowCap(18, 3, 0, 0),
    )
    for x, y, cap, beside in sheet.cells(caps, (2.0, 7.0, 11.0, 15.0)):
        sheet.add(SetClipRect((x + 2, y + 2, 20, 28), combine=0))
        for index, side in enumerate((x + 2 - beside, x + 22 + beside)):
            for color, start, end in (HALF_RED, 5, 10), (HALF_BLUE, 27, 22):
                sheet.lines([(side, y + start), (side + 0.3, y + end + index)], capped(sheet, 2.0, color, end=cap))


def many_directions(sheet):
    """One arrow of each kind at 24 angles, as charts and diagrams have them."""
    caps = AdjustableArrowCap(5, 5), AdjustableArrowCap(4, 5, 0, 0), filled(HEAD, inset=2.0)
    for x, y, cap, width in sheet.cells(caps, (1.0, 2.0)):
        for index in range(24):
            angle = 2 * pi * index / 24 + 0.05
            inner, outer = 8 + 2 * width, 17 + width
            sheet.lines(
                [(inner * cos(angle), inner * sin(angle)), (outer * cos(angle), outer * sin(angle))],
                capped(sheet, width, BLACK if index % 2 else HALF_RED, end=cap),
                at=(x + 21.3, y + 31.6),
            )


def pen_options(sheet):
    """Outset and right pens, plain and compound; custom caps on square and round base caps;
    and pens of brushes that are not solid, smooth and dashed."""
    from emfplus_brush_fixtures import oval, picture_of, shaded  # noqa: PLC0415 - they build on this module

    from pillow_wmf.emfplus.brushes import HatchBrush, LinearGradientBrush, TextureBrush  # noqa: PLC0415
    from pillow_wmf.emfplus.pens import Pen  # noqa: PLC0415

    alignments = (PenAlignment.OUTSET, PenAlignment.RIGHT)
    for index in range(8):
        alignment, compound, width = (
            alignments[index // 2 % 2],
            (None, (0.0, 0.3, 0.7, 1.0))[index % 2],
            (1.5, 4.0)[index // 4],
        )
        x, y = 32 * (index % 4), 32 * (index // 4)
        pen = sheet.pen(width, HALF_RED, alignment=alignment, compound=compound)
        sheet.lines([(5, 4), (27, 6), (23, 17), (7, 15)], pen, at=(x, y), closed=True)
        sheet.lines([(5, 27), (15, 22), (28, 29)], pen, at=(x, y))
    # Custom caps on square and round base caps, filled and stroked.
    for index, base in enumerate((LineCap.SQUARE, LineCap.ROUND, LineCap.SQUARE, LineCap.ROUND)):
        x, y = 32 * index, 64
        cap = (
            CustomLineCap(base, 1.0, fill_path=shape(HEAD))
            if index < 2
            else CustomLineCap(base, 0.5, line_path=shape(HEAD, OPEN))
        )
        for row, width in enumerate((1.6, 3.4)):
            sheet.lines([(7, 7 + 15 * row), (25, 10 + 15 * row)], capped(sheet, width, start=cap, end=cap), at=(x, y))
    # Pens of a hatch, a gradient, a texture and a path gradient, smooth and dashed.
    brushes = (
        HatchBrush(HatchStyle.DIAGONAL_CROSS, 0xFF0000C0, 0x80FFFF00),
        LinearGradientBrush.create((0.0, 0.0, 9.0, 7.0), 0xFFFF0000, 0x800000FF, wrap_mode=0),
        TextureBrush(0, picture_of(5, 4), None),
        shaded(oval(96.0, 92.0, 30.0, 30.0), (111.0, 107.0), (0xFF0040C0, 0xFFE02000), inner=0xFF008000),
    )
    sheet.add(smooth(FOUR_ROWS))
    for index, brush in enumerate(brushes):
        x, y = 32 * index, 94
        pen = sheet.define(
            40 + index, Pen(3.2, brush, UnitType.WORLD, line_style=LineStyle.DASH, dash_cap=DashCap.ROUND)
        )
        sheet.lines([(3, 4), (28, 8), (6, 18)], pen, at=(x, y))
        plain = sheet.define(44 + index, Pen(5.0, brush, UnitType.WORLD, join=LineJoin.ROUND))
        sheet.lines([(18, 28), (29, 17)], plain, at=(x, y))
    sheet.add(smooth(SmoothingMode.NONE))


def zero_widths(sheet):
    """Stroked caps of pens of no width, or less. The same cell twice shows whether Windows draws the same each time."""
    for x, y, width, row in sheet.cells((0.0, 0.0, -1.0, -1.0), range(2)):
        cap = stroked(HEAD, inset=0.5) if row == 0 else CustomLineCap(LineCap.FLAT, 0.0, shape(HEAD), shape(HEAD, OPEN))
        pen = capped(sheet, width, BLACK, start=cap, end=cap)
        sheet.lines([(6, 10), (26, 14), (12, 40)], pen, at=(x, y))


def turned_caps(sheet):
    """Caps that a negative width scale turns, stroked and filled and stroked, each cell twice."""
    for x, y, _, row in sheet.cells(range(2), range(2)):
        cap = stroked(HEAD, inset=0.5, width_scale=-1.0)
        if row:
            cap = CustomLineCap(LineCap.FLAT, 0.0, shape(HEAD), shape(HEAD, OPEN), width_scale=-1.0)
        pen = capped(sheet, 1.0, BLACK, start=cap, end=cap)
        sheet.lines([(12, 14), (52, 22), (24, 56)], pen, at=(x, y))


SHEETS = {
    filled_caps: ((4, 3), FOUR_ROWS),
    stroked_caps: ((4, 3), EIGHT_ROWS),
    arrow_caps: ((4, 4), FOUR_ROWS),
    cap_fields: ((4, 4), None),
    cap_insets: ((4, 2), EIGHT_ROWS),
    cap_dashes: ((4, 2), FOUR_ROWS),
    cap_transforms: ((4, 1), EIGHT_ROWS),
    cap_edges: ((5, 4), None),
    many_directions: ((3, 2), EIGHT_ROWS),
}
OTHER_SHEETS = {
    "emfplus-custom-turned-caps": (turned_caps, (2, 2)),
    "emfplus-shapes-pen-options": (pen_options, (4, 2)),
    "emfplus-custom-zero-widths": (zero_widths, (4, 2)),
}


def cases():
    for draw, (grid, mode) in SHEETS.items():
        name = draw.__name__.replace("_", "-")
        for prefix, smoothing in ("custom", None), ("custom-smooth", mode):
            if prefix == "custom" or smoothing is not None:
                sheet = Sheet(*grid)
                if smoothing is not None:
                    sheet.add(smooth(smoothing))
                draw(sheet)
                yield f"emfplus-{prefix}-{name}", picture(sheet)
    for name, (draw, grid) in OTHER_SHEETS.items():
        sheet = Sheet(*grid)
        draw(sheet)
        yield name, picture(sheet)
