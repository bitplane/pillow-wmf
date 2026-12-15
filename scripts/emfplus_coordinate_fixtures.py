"""EMF+ fixtures for coordinates: pages, world transforms, containers, saved states and pixel offsets.

Every cell of a sheet asks one question. The shapes are lopsided, so that a
wrong turn or reflection shows, and their coordinates have fractions that a
shift by a small part of a pixel carries over an edge. Most sheets also exist
with anti-aliasing, which shows such a shift everywhere.
"""

import struct
from math import cos, inf, nan, sin

from emfplus_antialias_fixtures import EIGHT_ROWS, FOUR_ROWS, smooth
from emfplus_fixtures import DEVICE, FRAME_UNITS_PER_PIXEL, picture
from emfplus_shape_fixtures import (
    BEZIER,
    BLACK,
    BLUE,
    BRUSH,
    CLOSE,
    GREEN,
    HALF_BLUE,
    HALF_RED,
    LINE,
    RED,
    START,
    Sheet,
    star,
)
from test_font import FAMILY

from pillow_wmf.emfplus import Points, Writer
from pillow_wmf.emfplus.brushes import HatchBrush, LinearGradientBrush, PathGradientBrush, SolidBrush, TextureBrush
from pillow_wmf.emfplus.constants import (
    CombineMode,
    DashCap,
    DriverStringOption,
    HatchStyle,
    InterpolationMode,
    LineCap,
    LineJoin,
    LineStyle,
    PenAlignment,
    PixelOffsetMode,
    TextRenderingHint,
    UnitType,
    WrapMode,
)
from pillow_wmf.emfplus.drawing import (
    DrawArc,
    DrawBeziers,
    DrawClosedCurve,
    DrawCurve,
    DrawDriverString,
    DrawEllipse,
    DrawImage,
    DrawImagePoints,
    DrawLines,
    DrawPie,
    DrawRects,
    FillClosedCurve,
    FillEllipse,
    FillPie,
    FillPolygon,
    FillRects,
)
from pillow_wmf.emfplus.fixed import (
    BeginContainer,
    BeginContainerNoParams,
    EndContainer,
    MultiplyWorldTransform,
    ResetClip,
    ResetWorldTransform,
    Restore,
    RotateWorldTransform,
    Save,
    ScaleWorldTransform,
    SetClipRect,
    SetInterpolationMode,
    SetPageTransform,
    SetPixelOffsetMode,
    SetRenderingOrigin,
    SetTextRenderingHint,
    SetWorldTransform,
    StrokeFillPath,
    TranslateWorldTransform,
)
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.objects import Font
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.mapping import ReferenceDevice

UNITS = UnitType.DISPLAY, UnitType.PIXEL, UnitType.POINT, UnitType.INCH, UnitType.DOCUMENT, UnitType.MILLIMETER
HALF = SetPixelOffsetMode(mode=PixelOffsetMode.HALF)
CELL = 15  # The saved state that every cell restores. Cells themselves use other indexes.
SKEWED = (1.1, 0.3, -0.2, 0.9, 1.3, -0.6)
TURNS = {
    "rotated": (cos(0.6), sin(0.6), -sin(0.6), cos(0.6)),
    "sheared": (1.0, 0.25, -0.6, 0.8),
    "mirrored": (-1.05, 0.0, 0.0, 0.95),
    "exchanged": (0.0, 1.0, 0.9, 0.0),
}


def pixels(unit, scale, dpi, display):
    """About how many pixels there are to a page unit."""
    if unit == UnitType.PIXEL:
        return scale, scale
    if unit == UnitType.DISPLAY and display:
        return 1.0, 1.0
    per_inch = {UnitType.POINT: 72, UnitType.INCH: 1, UnitType.DOCUMENT: 300, UnitType.MILLIMETER: 25.4}.get(unit, 100)
    return tuple(scale * value / per_inch for value in dpi)


class Cells(Sheet):
    """A sheet whose cells have a state of their own, with anti-aliasing in a ``mode`` if there is one."""

    def __init__(self, columns, rows, *, mode=None, **options):
        super().__init__(columns, rows, **options)
        self.mode = mode
        if mode is not None:
            self.add(smooth(mode))

    def add(self, *records):
        for record in records:
            super().add(record)
            # A container starts without anti-aliasing.
            if self.mode is not None and isinstance(record, BeginContainer | BeginContainerNoParams):
                super().add(smooth(self.mode))

    def cell(self, *records):
        """Records that leave the state as it was, even if they leave containers open."""
        self.add(Save(CELL), *records, Restore(CELL))

    def flag(self, color=HALF_RED, size=1.0, by=(1.0, 1.0), line=BLACK):
        """A filled corner and a thin line, about 10 pixels wide with the origin inside, as records."""

        def placed(points):
            return Points.floats([(x * size / by[0], y * size / by[1]) for x, y in points])

        corner = [(-4.3, -4.2), (5.2, -3.6), (4.8, -0.7), (-0.9, -1.2), (-1.4, 4.7), (-4.6, 4.3)]
        thin = self.pen(0.0, line)
        return (
            FillPolygon(color, placed(corner), color_brush=True),
            DrawLines(placed([(-0.2, 4.1), (1.3, 1.2), (5.1, 4.4)]), pen=thin),
        )


def page_units(sheet, *, dpi=(96, 96), display=True):
    """Units across and scales down, with pens in the world and in their own units."""
    for x, y, unit, scale in sheet.cells(UNITS, (1.0, 0.4, 3.3)):
        across, down = pixels(unit, scale, dpi, display)
        page = SetPageTransform(scale, unit=unit)

        def at(*points, across=across, down=down, x=x, y=y):
            return [((x + u) / across, (y + v) / down) for u, v in points]

        def box(u, v, width, height, across=across, down=down, x=x, y=y):
            return (x + u) / across, (y + v) / down, width / across, height / down

        pens = [
            sheet.pen(2.4 / across, HALF_BLUE),
            sheet.pen(2.2, HALF_RED, unit=UnitType.PIXEL),
            sheet.pen(1.0, BLACK, unit=UnitType.POINT),  # One pixel wide at 96 dpi, but not at 120.
            sheet.pen(0.3, GREEN, unit=UnitType.MILLIMETER),
        ]
        sheet.cell(
            page,
            FillRects(HALF_RED, (box(1.3, 1.6, 6.4, 5.9), box(5.2, 4.1, 5.5, 6.7)), color_brush=True),
            FillEllipse(HALF_BLUE, box(11.4, 1.2, 8.3, 9.7), color_brush=True),
            DrawEllipse(box(2.7, 13.3, 8.1, 6.6), pen=pens[0]),
            DrawRects((box(13.2, 13.6, 5.7, 4.2),), pen=pens[1]),
            DrawRects((box(2.1, 23.2, 7.2, 5.4),), pen=pens[2]),
            DrawLines(Points.floats(at((11.8, 22.4), (18.9, 25.1), (12.6, 29.3))), pen=pens[3]),
            # The translation is in page units, and the scale applies to pens as well.
            TranslateWorldTransform(*at((10.0, 36.0))[0]),
            *sheet.flag(GREEN, by=(across, down)),
        )


def world_records(sheet):
    """Each record before and after the transform there is, for several of them."""
    other = (0.8, -0.35, 0.3, 1.15, 0.7, 1.9)
    records = [
        change
        for append in (False, True)
        for change in (
            TranslateWorldTransform(2.3, -1.7, append=append),
            ScaleWorldTransform(1.25, -0.8, append=append),
            RotateWorldTransform(25.0, append=append),
            MultiplyWorldTransform(other, append=append),
        )
    ]
    starts = [
        (),
        (SetWorldTransform(SKEWED),),
        (RotateWorldTransform(90.0),),
        (ScaleWorldTransform(-0.9, 1.1), TranslateWorldTransform(0.7, 0.3)),
        (SetPageTransform(0.8, unit=UnitType.PIXEL), RotateWorldTransform(-40.0)),
        (HALF, TranslateWorldTransform(0.0, 0.0), SetWorldTransform(SKEWED)),
        (SetWorldTransform(SKEWED), ResetWorldTransform()),
        (RotateWorldTransform(200.0), MultiplyWorldTransform(SKEWED, append=True), ScaleWorldTransform(0.9, 0.9)),
    ]
    for x, y, change, start in sheet.cells(records, starts):
        scale = 0.8 if start and isinstance(start[0], SetPageTransform) else 1.0
        place = TranslateWorldTransform((x + 8.2) / scale, (y + 7.9) / scale, append=True)
        sheet.cell(*start, change, place, *sheet.flag())


def rotations(sheet):
    """Quarter turns, whose sine and cosine are not exact, and others. Rectangles stay upright only for some."""
    angles = [0, 90, 180, 270, 360, -90, 45, -45, 30, 89.9, 0.01, 450, 720, -1234.5, 1e5, 3e9]
    pens = sheet.pen(1.0, BLACK), sheet.pen(2.6, HALF_BLUE)
    for x, y, column, row in sheet.cells(range(4), range(4)):
        angle = float(angles[column + 4 * row])
        sheet.cell(
            TranslateWorldTransform(x + 16.0, y + 16.0),
            RotateWorldTransform(angle),
            FillRects(HALF_RED, ((-12, -9, 10, 6), (-6, -5, 9, 5)), compressed=True, color_brush=True),
            FillRects(GREEN, ((3.3, -9.7, 5.4, 4.6),), color_brush=True),
            DrawRects(((-11, 3, 9, 5),), pen=pens[0], compressed=True),
            DrawRects(((1.2, 2.3, 8.6, 6.1),), pen=pens[1]),
        )


def turned_shapes(sheet):
    """Every shape record under a general matrix, with opaque thin pens and translucent wide ones."""
    corners = [(-5.2, -4.7), (4.6, -5.3), (5.4, 2.1), (-0.6, 5.2)]
    figures = [(-5, -5), (1, -5), (1, 1), (-5, 1), (-2, 4), (2, -3), (6, 7), (5, -4)]
    types = (START, LINE, LINE, LINE | CLOSE, START, BEZIER, BEZIER, BEZIER)
    brush = sheet.define(BRUSH, SolidBrush(HALF_RED))
    path = sheet.path(figures, types)
    points = Points.floats(corners)
    box = (-5.8, -4.3, 11.2, 8.9)

    def drawn(kind, pen):
        return (
            (
                FillRects(HALF_RED, ((-5.2, -5.1, 7.3, 6.2), (-1.4, -1.3, 6.1, 6.6)), color_brush=True),
                DrawRects(((-5.6, -3.2, 10.4, 7.1),), pen=pen),
            ),
            (FillPolygon(HALF_RED, points, color_brush=True), DrawLines(points, pen=pen, closed=True)),
            (FillEllipse(HALF_RED, box, color_brush=True), DrawEllipse(box, pen=pen)),
            (FillPie(HALF_RED, 20.0, 235.0, box, color_brush=True), DrawPie(20.0, 235.0, box, pen=pen)),
            (
                FillClosedCurve(HALF_RED, 0.6, Points.floats(star(0, 0, 6)), color_brush=True),
                DrawClosedCurve(0.5, points, pen=pen),
            ),
            (DrawCurve(0.5, 0, 3, points, pen=pen), DrawBeziers(points, pen=pen)),
            (DrawArc(-30.0, 250.0, box, pen=pen), DrawArc(40.0, 80.0, (-3.1, -6.2, 6.4, 5.3), pen=pen)),
            (StrokeFillPath(pen, brush, 0xFFFFFFFF, path=path),),
        )[kind]

    styles = [(matrix, pen) for matrix in TURNS.values() for pen in ((1.0, BLACK), (2.3, HALF_BLUE))]
    pens = {style: sheet.pen(*style[1]) for style in styles[:2]}
    pens = {pen: pens[matrix, pen] for matrix, pen in pens}
    for x, y, kind, (matrix, pen) in sheet.cells(range(8), styles):
        sheet.cell(SetWorldTransform((*matrix, x + 8.1, y + 7.8)), *drawn(kind, pens[pen]))


def turned_pens(sheet):
    """Joins, caps, dashes and the other features of pens under the same matrices."""
    rows = [
        {"width": 3.2, "join": LineJoin.MITER},
        {"width": 3.2, "join": LineJoin.ROUND, "start_cap": LineCap.ROUND, "end_cap": LineCap.TRIANGLE},
        {"width": 2.4, "line_style": LineStyle.DASH_DOT, "dash_cap": DashCap.ROUND, "end_cap": LineCap.ARROW_ANCHOR},
        {"width": 5.0, "compound": (0.0, 0.3, 0.6, 1.0), "join": LineJoin.BEVEL, "end_cap": LineCap.SQUARE},
        {"width": 2.1, "alignment": PenAlignment.INSET, "join": LineJoin.MITER},
        {"width": 1.0, "line_style": LineStyle.CUSTOM, "dash_pattern": (3.0, 2.0), "color": BLACK},
        {"width": 2.6, "unit": UnitType.PIXEL, "line_style": LineStyle.DOT, "start_cap": LineCap.ROUND_ANCHOR},
        {"width": 2.0, "transform": (1.0, 0.0, 0.4, 2.0, 0.0, 0.0)},
    ]
    line = [(2.3, 3.1), (12.6, 2.2), (5.4, 12.3), (13.2, 12.9)]
    for x, y, matrix, style in sheet.cells(TURNS.values(), rows):
        pen = sheet.pen(**{"color": HALF_BLUE, **style})
        middle = [(u - 7.5, v - 7.5) for u, v in line]
        sheet.add(SetWorldTransform((*matrix, x + 8.3, y + 7.9)))
        sheet.lines(middle, pen)
        sheet.add(SetWorldTransform((*matrix, x + 23.7, y + 8.2)))
        sheet.lines([(-4.2, -4.6), (4.9, -3.7), (3.1, 4.8)], pen, closed=True)


def containers(sheet, *, dpi=(96, 96), display=True):
    """Containers with and without rectangles, in every unit and nested."""

    def fitting(unit, destination=(4.0, 4.0, 22.0, 18.0), size=40.0):
        across, down = pixels(unit, 1.0, dpi, display)
        source = -3.0 / across, 2.0 / down, size / across, size / down
        return BeginContainer(destination, source, 1, unit=unit)

    inner = [
        record
        for shift in ((10.5, 12.2), (23.4, 27.1))
        for record in (TranslateWorldTransform(*shift), *sheet.flag(), ResetWorldTransform())
    ]
    bar = FillRects(GREEN, ((1.0, 25.4, 12.0, 2.2),), color_brush=True)
    twice = BeginContainer((0.0, 0.0, 30.0, 30.0), (0.0, 0.0, 15.0, 15.0), 1, unit=UnitType.PIXEL)

    def small(scale):
        return ScaleWorldTransform(scale, scale), *(item for item in inner if not isinstance(item, ResetWorldTransform))

    cells = [
        *((fitting(unit), *inner, EndContainer(1), bar) for unit in UNITS),
        # Neither is a unit. GDI+ takes 100 to the inch then.
        *((fitting(unit), *inner, EndContainer(1), bar) for unit in (0, 9)),
        (RotateWorldTransform(12.0), BeginContainerNoParams(1), ScaleWorldTransform(0.8, 0.8), *inner, EndContainer(1)),
        # The page of the container is one of pixels again.
        (
            SetPageTransform(0.25, unit=UnitType.MILLIMETER),
            TranslateWorldTransform(4.0, 2.0),
            BeginContainerNoParams(1),
            *inner[:3],
            SetPageTransform(8.0, unit=UnitType.POINT),
            FillRects(HALF_BLUE, ((0.6, 1.4, 0.9, 1.1),), color_brush=True),
            EndContainer(1),
            FillRects(GREEN, ((6.0, 20.0, 15.0, 3.0),), color_brush=True),
        ),
        # An offset of half a pixel outside stays, and one inside grows with the container.
        (HALF, twice, *small(0.35), EndContainer(1), bar),
        (twice, HALF, *small(0.35), EndContainer(1), bar),
        (HALF, BeginContainerNoParams(1), HALF, *small(0.6), EndContainer(1), bar),
        # Without an area there is no container, and nothing to end.
        (
            TranslateWorldTransform(3.0, 2.0),
            BeginContainer((0.0, 0.0, 9.0, 9.0), (1.0, 1.0, 0.0, 5.0), 1, unit=UnitType.PIXEL),
            ScaleWorldTransform(0.7, 0.7),
            *inner[:3],
            TranslateWorldTransform(20.0, 24.0),
            EndContainer(1),
            *sheet.flag(HALF_BLUE),
        ),
        # Mirrored by its rectangles, within another one.
        (
            fitting(UnitType.PIXEL, (28.0, 2.0, -24.0, 27.0), 32.0),
            RotateWorldTransform(8.0),
            BeginContainer((2.0, 3.0, 24.0, 20.0), (0.0, 0.0, 30.0, 30.0), 2, unit=UnitType.PIXEL),
            *inner,
            EndContainer(1),  # Also ends the inner one.
            bar,
        ),
        (SetWorldTransform(SKEWED), fitting(UnitType.POINT), SetWorldTransform(SKEWED), *inner, EndContainer(1), bar),
    ]
    across, down = pixels(UnitType.DISPLAY, 1.0, dpi, display)
    for x, y, column, row in sheet.cells(range(sheet.columns), range(sheet.rows)):
        # A container gives the cell its own origin, with a page of pixels.
        sheet.cell(
            SetPageTransform(1.0, unit=UnitType.PIXEL),
            BeginContainer((x, y, 32.0, 32.0), (0.0, 0.0, 32.0 / across, 32.0 / down), 3, unit=UnitType.DISPLAY),
            SetPageTransform(1.0, unit=UnitType.PIXEL),
            *cells[column + sheet.columns * row],
        )


def saved_states(sheet):
    """What an index stands for. Every square shows how far the transform has moved by then."""
    colors = RED, GREEN, BLUE, HALF_RED, HALF_BLUE, BLACK

    def shown(index):
        return FillRects(colors[index], ((1.2, 1.3 + 2 * index, 3.4, 2.1),), color_brush=True)

    step = TranslateWorldTransform(4.0, 0.0)
    nothing = BeginContainer((0.0, 0.0, 9.0, 9.0), (0.0, 0.0, 0.0, 0.0), 2, unit=UnitType.PIXEL)
    cells = [
        # An index stands for its last save, and for nothing once restored.
        (Save(1), step, Save(1), step, shown(0), Restore(1), shown(1), Restore(1), shown(2)),
        # A restored state discards the later ones.
        (Save(1), step, Save(2), step, step, Restore(1), shown(0), step, Restore(2), shown(1)),
        # Saves and containers do not end each other, but trying uses up the index.
        (step, BeginContainerNoParams(1), step, Restore(1), shown(0), EndContainer(1), shown(1)),
        (step, Save(1), step, EndContainer(1), shown(0), Restore(1), shown(1)),
        (Save(1), step, BeginContainerNoParams(1), step, Restore(1), shown(0), EndContainer(1), shown(1)),
        # Restoring an outer state leaves containers.
        (Save(1), step, BeginContainerNoParams(2), step, Restore(1), shown(0), EndContainer(2), shown(1)),
        (BeginContainerNoParams(1), step, Save(2), step, EndContainer(1), shown(0), Restore(2), shown(1)),
        # A container that does not begin still takes the index.
        (Save(2), step, nothing, step, shown(0), Restore(2), shown(1), EndContainer(2), shown(2)),
        # There is room for 16 indexes, and for 16 more if one of those is used.
        (Save(32), step, Restore(32), shown(0)),
        (Save(0xFFFFFFFF), step, Restore(0xFFFFFFFF), shown(0)),
        (Save(31), step, Restore(31), shown(0)),
        (Save(47), step, Restore(47), shown(0)),
        (Save(64), step, Restore(64), shown(0)),
        # What a container starts with, and what comes back. Only the ellipse outside is smooth.
        (
            smooth(FOUR_ROWS),
            HALF,
            SetPageTransform(0.5, unit=UnitType.PIXEL),
            ScaleWorldTransform(2.0, 2.0, append=True),
            BeginContainerNoParams(1),
            shown(0),
            FillEllipse(GREEN, (8.2, 5.3, 5.4, 5.1), color_brush=True),
            step,
            EndContainer(1),
            shown(1),
            FillEllipse(GREEN, (8.2, 17.3, 10.8, 10.2), color_brush=True),
            step,
            BeginContainerNoParams(1),
            SetPageTransform(2.0, unit=UnitType.PIXEL),
            FillRects(BLUE, ((1.2, 3.3, 1.4, 1.1),), color_brush=True),
        ),
        (Restore(3), EndContainer(4), Save(0), step, Restore(0), shown(0), ResetWorldTransform(), Restore(0)),
        (
            *(record for index in range(6) for record in (Save(index), step)),
            *(record for index in reversed(range(6)) for record in (shown(index), Restore(index))),
        ),
    ]
    for x, y, column, row in sheet.cells(range(4), range(4)):
        sheet.cell(
            SetWorldTransform((1.0, 0.0, 0.0, 1.0, x, y)),
            FillRects(0xFFE0E0E0, ((0.5, 0.6, 30.2, 30.3),), color_brush=True),
            *cells[column + 4 * row],
        )


def pixel_offsets(sheet):
    """Each mode, and two numbers that are none, for shapes and transforms that are shifted in different ways."""
    modes = [(SetPixelOffsetMode(mode=mode),) for mode in (0, 2, 3, 4, 5, 6)]
    modes.append((HALF, SetPageTransform(0.75, unit=UnitType.POINT)))
    modes.append((HALF, SetPixelOffsetMode(mode=PixelOffsetMode.HIGH_SPEED)))
    thin, wide = sheet.pen(1.0, BLACK), sheet.pen(3.0, HALF_BLUE)
    dashed = sheet.pen(1.0, RED, line_style=LineStyle.DASH)
    rows = [
        (
            FillRects(HALF_RED, ((1.3, 1.7, 5.5, 5.9), (7.46, 3.54, 6.1, 8.0)), color_brush=True),
            FillRects(BLACK, ((1, 10, 5, 3),), compressed=True, color_brush=True),
        ),
        (FillEllipse(HALF_RED, (1.6, 1.2, 12.3, 12.8), color_brush=True),),
        (
            DrawLines(Points.floats([(1.2, 2.4), (13.7, 5.1), (3.3, 13.6)]), pen=thin),
            DrawLines(Points.floats([(2.2, 8.5), (12.9, 11.1)]), pen=dashed),
        ),
        (DrawRects(((3, 3, 9, 8),), pen=wide, compressed=True), DrawRects(((6.3, 6.4, 3, 2),), pen=thin)),
        (ScaleWorldTransform(1.7, 0.9), FillRects(GREEN, ((1.2, 2.3, 6.3, 10.6),), color_brush=True)),
        (TranslateWorldTransform(8.0, 8.0), RotateWorldTransform(30.0), *sheet.flag()),
        (TranslateWorldTransform(8.6, 4.2), ScaleWorldTransform(-1.0, 1.0), *sheet.flag(), DrawRects(((-6, 6, 11, 4),), pen=thin)),
        (BeginContainer((1.0, 1.0, 14.0, 14.0), (0.0, 0.0, 30.0, 20.0), 1, unit=2), FillRects(BLUE, ((5, 3, 17, 11),), color_brush=True)),
    ]  # fmt: skip
    for x, y, mode, shapes in sheet.cells(modes, rows):
        sheet.cell(TranslateWorldTransform(x, y), *mode, *shapes)


def refused_changes(sheet):
    """Changes that GDI+ refuses leave the transform before them, which places each flag in its cell."""
    back = ScaleWorldTransform(1e-25, 1e-25)
    cells = [
        (SetWorldTransform((1.0, 2.0, 2.0, 4.0, 0.0, 0.0)),),
        (SetWorldTransform((nan, 0.0, 0.0, 1.0, 0.0, 0.0)),),
        (SetWorldTransform((1.0, 0.0, 0.0, 1.0, nan, 0.0)),),
        (SetWorldTransform((1.0, 0.0, 0.0, 1.0, 0.0, inf)),),
        (SetWorldTransform((inf, 0.0, 0.0, 1.0, 0.0, 0.0)),),
        (MultiplyWorldTransform((0.0, 0.0, 0.0, 0.0, 5.0, 5.0)),),
        (MultiplyWorldTransform((1.0, nan, 0.0, 1.0, 0.0, 0.0), append=True),),
        (ScaleWorldTransform(0.0, 1.0),),
        (ScaleWorldTransform(1.0, nan),),
        (RotateWorldTransform(nan),),
        (RotateWorldTransform(inf),),
        (SetPageTransform(0.0, unit=UnitType.PIXEL),),
        (SetPageTransform(-1.0, unit=UnitType.PIXEL),),
        (SetPageTransform(9e-10, unit=UnitType.PIXEL),),
        (SetPageTransform(2e9, unit=UnitType.PIXEL),),
        (SetPageTransform(2.0, unit=0),),
        (SetPageTransform(2.0, unit=7),),
        # A translation is not checked, so that nothing is drawn until the transform is set.
        (TranslateWorldTransform(nan, 0.0), *sheet.flag(RED), Restore(1)),
        (TranslateWorldTransform(inf, 0.0), *sheet.flag(RED), ScaleWorldTransform(2.0, 2.0), Restore(1)),
        (
            TranslateWorldTransform(nan, 0.0),
            ResetWorldTransform(),
            TranslateWorldTransform(60.3, 6.2),
            *sheet.flag(BLUE),
            Restore(1),
        ),
        # Neither is a page scale that is not a number, which a display's own unit ignores.
        (SetPageTransform(nan, unit=UnitType.PIXEL), *sheet.flag(RED), SetPageTransform(1.0, unit=UnitType.PIXEL)),
        (SetPageTransform(nan, unit=UnitType.DISPLAY),),
        # Very large and very small scales are accepted.
        (ScaleWorldTransform(1e25, 1e25), *sheet.flag(RED), back),
        (ScaleWorldTransform(1e25, -1e25), *sheet.flag(RED), back),
        (ScaleWorldTransform(1e-18, 1e-18), *sheet.flag(RED), ScaleWorldTransform(1e18, 1e18)),
        (ScaleWorldTransform(1e-25, 1e-25), *sheet.flag(RED), ScaleWorldTransform(1e25, 1e25)),
        (MultiplyWorldTransform((1.0, 1.0, 1.0, 1.0000001, 0.0, 0.0)), ScaleWorldTransform(0.5, 0.5)),
        (MultiplyWorldTransform((1.0, 0.0, 0.0, 1.0, 1e12, 0.0)), *sheet.flag(RED), Restore(1)),
        (ScaleWorldTransform(1e4, 1e4), *sheet.flag(GREEN, 1e-4), Restore(1)),
        (BeginContainer((0.0, 0.0, nan, 5.0), (0.0, 0.0, 5.0, 5.0), 2, unit=2), *sheet.flag(RED), EndContainer(2)),
        (BeginContainer((0.0, 0.0, 0.0, 5.0), (0.0, 0.0, 5.0, 5.0), 2, unit=2), *sheet.flag(RED), EndContainer(2)),
        (BeginContainer((0.0, 0.0, 1.0, 5.0), (0.0, 0.0, nan, 5.0), 2, unit=2), *sheet.flag(RED), EndContainer(2)),
    ]
    for x, y, column, row in sheet.cells(range(8), range(4)):
        place = TranslateWorldTransform(x + 8.1, y + 15.8)
        sheet.cell(place, RotateWorldTransform(20.0), Save(1), *cells[column + 8 * row], *sheet.flag())


def accumulated(sheet):
    """Long chains of records, where the rounding of every step adds up."""
    thin = sheet.pen(1.0, HALF_BLUE)
    sheet.add(Save(0))
    for _ in range(50):
        sheet.add(
            FillRects(BLACK, ((1.0, 1.0, 1.4, 5.0),), color_brush=True), TranslateWorldTransform(7 / 9 + 1.75, 1 / 9)
        )
    sheet.add(Restore(0), Save(0), TranslateWorldTransform(64.0, 64.0))
    for step in range(96):
        sheet.add(
            FillRects((HALF_RED, GREEN, BLACK)[step % 3], ((36.0, 9.0, 12.0, 4.0),), color_brush=True),
            RotateWorldTransform(7.3),
            ScaleWorldTransform(0.985, 0.985),
        )
    # Each container shrinks a little, and gives its page of pixels another unit.
    sheet.add(Restore(0), Save(0), TranslateWorldTransform(1.3, 98.6))
    for step in range(24):
        sheet.add(
            BeginContainer((1.1, 0.7, 121.0, 28.0), (0.0, 0.0, 122.5, 29.3), step, unit=UnitType.PIXEL),
            DrawRects(((0.0, 0.0, 122.0, 28.0),), pen=thin),
            SetPageTransform(0.75, unit=UnitType.POINT),
        )
    sheet.add(Restore(0))


def placement(sheet):
    """Turned shapes in a frame with an origin that is stretched to the picture."""
    sheet.add(TranslateWorldTransform(8.0, -4.0))
    pens = sheet.pen(1.0, BLACK), sheet.pen(2.3, HALF_BLUE)
    for x, y, matrix, offset in sheet.cells(TURNS.values(), (0, 2, 3, 4)):
        # The sheet is drawn at 96 units for 128 pixels.
        sheet.cell(
            MultiplyWorldTransform((*(value * 0.9 for value in matrix), x * 0.75 + 12.3, y * 0.75 + 11.6)),
            SetPixelOffsetMode(mode=offset),
            *sheet.flag(size=1.2),
            DrawEllipse((-3.2, -8.1, 10.4, 9.6), pen=pens[0]),
            DrawRects(((-8.3, 2.2, 12.1, 5.6),), pen=pens[1]),
        )


FINE = {"dpi": (120, 72), "display": False}
SHEETS = {
    "page-units": (page_units, (6, 3), {}),
    "page-units-device": (page_units, (6, 3), FINE),
    "world-records": (world_records, (8, 8), {}),
    "rotations": (rotations, (4, 4), {}),
    "turned-shapes": (turned_shapes, (8, 8), {}),
    "turned-pens": (turned_pens, (4, 8), {}),
    "containers": (containers, (4, 4), {}),
    "containers-device": (containers, (4, 4), FINE),
    "saved-states": (saved_states, (4, 4), {}),
    "pixel-offsets": (pixel_offsets, (8, 8), {}),
    "refused-changes": (refused_changes, (8, 4), {}),
    "accumulated": (accumulated, (1, 1), {}),
    "placement": (placement, (4, 4), {}),
}


SMOOTHED = {
    "page-units": FOUR_ROWS,
    "rotations": EIGHT_ROWS,
    "turned-shapes": FOUR_ROWS,
    "turned-pens": EIGHT_ROWS,
    "containers": FOUR_ROWS,
    "pixel-offsets": FOUR_ROWS,
    "accumulated": EIGHT_ROWS,
    "placement": EIGHT_ROWS,
}


# A frame that GDI+ makes smaller, and by another scale across than down.
DESTINATION_FRAME = 299, 169


def destinations():
    """A frame scaled to 128 pixels from 300 across and 170 down: shapes, pens, images, gradients, textures, GDI."""
    import emfplus_brush_fixtures as brushes  # noqa: PLC0415 - it builds on this module
    import emfplus_gdi_fixtures as gdi  # noqa: PLC0415

    from pillow_wmf.emfplus.brushes import TextureBrush  # noqa: PLC0415
    from pillow_wmf.emfplus.drawing import DrawImage  # noqa: PLC0415

    sheet = brushes.Brushes(1, 1)
    # Whole pixels of the frame, half and thin pens, and a pen in pixels of the target.
    for index in range(10):
        sheet.add(FillRects((RED, GREEN, BLUE)[index % 3], ((2 + 6 * index, 2, 5, 5 + index),), color_brush=True))
    for index, (width, unit) in enumerate(
        ((1.0, UnitType.WORLD), (0.4, UnitType.WORLD), (0.0, UnitType.WORLD), (2.0, UnitType.PIXEL))
    ):
        pen = sheet.stroke(SolidBrush(BLACK), width, unit)
        sheet.add(DrawRects(((64.5 + 14 * index, 2.5, 11.0, 18.0),), pen=pen))
    sheet.add(
        DrawLines(Points.floats([(122.0, 2.0), (178.0, 30.0), (140.0, 40.0)]), pen=sheet.stroke(SolidBrush(BLUE), 0.0))
    )
    sheet.add(smooth(FOUR_ROWS), FillEllipse(HALF_BLUE, (182.3, 3.4, 52.0, 34.0), color_brush=True), smooth(3))
    image = sheet.define(60, brushes.picture_of(12, 10))
    sheet.add(DrawImage(0xFFFFFFFF, UnitType.PIXEL, (0.0, 0.0, 12.0, 10.0), (240.0, 2.0, 56.0, 38.0), image=image))
    # Path gradients with a boundary of points and of a path, on brushes that their own transform scales,
    # and focus scales after counts other than the 2 that GDI+ writes.
    for index, count in enumerate((2, 0, 1, 7, 2)):
        x = 2 + 60 * index
        corners = [(x + 4.0, 46.0), (x + 54.0, 50.0), (x + 46.0, 92.0), (x + 8.0, 86.0)]
        boundary = brushes.oval(x + 2.0, 46.0, 54.0, 44.0) if index % 2 else Points.floats(corners)
        scale = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0) if index == 0 else (0.8, 0.0, 0.0, 1.3, x * 0.2, -14.0)
        brush = brushes.shaded(
            boundary, (x + 30.0, 68.0), brushes.COLORS[:3], transform=scale, focus_scales=(0.4, 0.6), focus_count=count
        )
        sheet.add(sheet.rect(brush, (float(x), 44.0, 58.0, 50.0)))
    # Textures whose transform cannot be inverted, beside one that can.
    picture = brushes.picture_of(7, 9)
    for index, transform in enumerate(
        (
            (1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
            (0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
            (1.0, 0.0, 0.0, 0.0, 3.0, 0.0),
            (1.0, 2.0, 0.5, 1.0, 0.0, 0.0),
            (0.0, 1.5, 0.0, 0.0, 0.0, 4.0),
        )
    ):
        brush = TextureBrush(0, picture, transform)
        sheet.add(sheet.rect(brush, (2.0 + 60 * index, 98.0, 56.0, 30.0)))
    # GDI records get the same scale.
    sheet.get_dc(
        *gdi.brush(1, gdi.COLORREF_ORANGE),
        *gdi.pen(2, 0, 3, 0),
        gdi.fixed.Rectangle(4, 134, 60, 166),
        gdi.fixed.Ellipse(66, 134, 130, 166),
        gdi.dib_bits(140, 134, 48, 32, gdi.rgb_dib(24, 20), (0, 0, 24, 20)),
        gdi.blit(196, 134, 24, 20, gdi.SRCCOPY, gdi.rgb_dib(24, 20)),
        *gdi.line(230, 134, 296, 166),
    )
    width, height = DESTINATION_FRAME
    frame = (0, 0, width * FRAME_UNITS_PER_PIXEL, height * FRAME_UNITS_PER_PIXEL)
    return sheet.metafile(bounds=(0, 0, width, height), frame=frame, device=DEVICE)


def cases():
    yield "emfplus-coordinates-destinations", destinations()
    sheets = [(name, name, None) for name in SHEETS]
    sheets += [(f"smooth-{name}", name, mode) for name, mode in SMOOTHED.items()]
    for title, name, mode in sheets:
        draw, grid, device = SHEETS[name]
        sheet = Cells(*grid, mode=mode, **device)
        draw(sheet, **device)
        options = {"extent": 96, "origin": (8, -4)} if name == "placement" else {}
        yield f"emfplus-coordinates-{title}", picture(sheet, **options)
    yield "emfplus-coordinates-dpi", printer_dpi()


# A file recorded for a printer of 300 dots to the inch, as GDI+ writes one.
PRINTER = ReferenceDevice((3000, 3000), (254, 254))
PRINTER_UNITS_PER_PIXEL = 2540 / 300  # Hundredths of a millimetre.


def printer_dpi():
    """What depends on the resolution of the file: 300 to the inch, drawn at a third of the size.

    Without a page transform a unit is a hundredth of an inch on a printer, so
    world coordinates are about one pixel of the picture each, in cells of 32.
    Each cell restores the state. The text is only in the last cell.
    """
    # The image fixtures import this module.
    from emfplus_image_fixtures import NO_OBJECT, argb, png

    writer = Writer(dpi=(300, 300), display=False)
    slots = iter(range(64))

    def define(value):
        return writer.define(next(slots), value)

    def cell(column, row, *records):
        x, y = 32 * column, 32 * row
        writer.add(Save(CELL), TranslateWorldTransform(float(x), float(y)), *records, Restore(CELL))

    texture = argb(5, 4)
    inches = Bitmap.from_file(png(2, 8, before=[(b"pHYs", struct.pack(">IIB", 2835, 2835, 1))]))
    # Brushes, whose patterns and images have sizes in device pixels or in their own units.
    cell(0, 0, FillRects(define(HatchBrush(HatchStyle.DIAGONAL_CROSS, BLACK, 0xFFFFE0A0)), ((2, 2, 28, 28),)))
    cell(
        1,
        0,
        SetRenderingOrigin(5, 3),
        FillRects(define(HatchBrush(HatchStyle.SMALL_CHECKER_BOARD, BLUE, 0xFFC0FFC0)), ((2, 2, 28, 13),)),
        FillEllipse(define(HatchBrush(HatchStyle.HORIZONTAL, RED, 0)), (3.4, 16.2, 25.1, 13.3)),
    )
    cell(2, 0, FillRects(define(TextureBrush(WrapMode.TILE, texture)), ((2, 2, 28, 28),)))
    cell(3, 0, FillRects(define(TextureBrush(WrapMode.TILE_FLIP_XY, inches)), ((2, 2, 28, 28),)))
    # Gradients and images.
    linear = LinearGradientBrush.create((3.0, 3.0, 26.0, 9.0), 0xFF804020, 0xFF2090C0, wrap_mode=WrapMode.TILE_FLIP_X)
    shaded = PathGradientBrush(
        WrapMode.CLAMP, 0xFFFFFFFF, (16.0, 16.0), (RED, GREEN, BLUE), Points.floats([(16, 2), (30, 29), (2, 26)])
    )
    cell(1, 1, FillEllipse(define(linear), (2.3, 3.1, 27.4, 25.2)))
    cell(0, 1, FillPolygon(define(shaded), Points.floats([(16, 2), (30, 29), (2, 26)])))
    image, file = define(argb(9, 6)), define(inches)
    cell(
        2,
        1,
        SetInterpolationMode(mode=InterpolationMode.NEAREST_NEIGHBOR),
        DrawImage(NO_OBJECT, UnitType.PIXEL, (0.0, 0.0, 9.0, 6.0), (2.0, 2.0, 9.0, 6.0), image=image),
        SetInterpolationMode(mode=InterpolationMode.BILINEAR),
        DrawImage(NO_OBJECT, UnitType.PIXEL, (0.0, 0.0, 9.0, 6.0), (12.3, 2.6, 17.1, 12.4), image=image),
        DrawImagePoints(
            NO_OBJECT, UnitType.PIXEL, (1.0, 1.0, 7.0, 4.0), Points.floats([(3, 18), (28, 21), (5, 30)]), image=image
        ),
    )
    cell(
        3,
        1,
        SetInterpolationMode(mode=InterpolationMode.NEAREST_NEIGHBOR),
        DrawImage(NO_OBJECT, UnitType.INCH, (0.02, 0.02, 0.1, 0.08), (2.0, 2.0, 27.0, 12.0), image=file),
        DrawImage(NO_OBJECT, UnitType.POINT, (1.0, 1.0, 7.0, 5.0), (2.0, 16.0, 27.0, 13.0), image=file),
    )
    # Pens in each unit, and dashes, which scale with the width.
    pens = [
        define(Pen(0.0, SolidBrush(BLACK))),
        define(Pen(2.4, SolidBrush(HALF_BLUE))),
        define(Pen(1.0, SolidBrush(BLACK), UnitType.PIXEL)),
        define(Pen(1.0, SolidBrush(RED), UnitType.POINT)),
        define(Pen(0.3, SolidBrush(GREEN), UnitType.MILLIMETER)),
        define(Pen(2.0, SolidBrush(HALF_RED), UnitType.DISPLAY)),
    ]
    cell(
        0,
        2,
        DrawRects(((2.5, 2.5, 12.0, 9.0),), pen=pens[0]),
        DrawEllipse((16.2, 2.8, 12.6, 9.4), pen=pens[1]),
        DrawLines(Points.floats([(3, 15), (28, 17)]), pen=pens[2]),
        DrawLines(Points.floats([(3, 20), (28, 22)]), pen=pens[3]),
        DrawLines(Points.floats([(3, 25), (28, 27)]), pen=pens[4]),
        DrawLines(Points.floats([(3, 30), (28, 30)]), pen=pens[5]),
    )
    dashed = define(Pen(2.2, SolidBrush(BLUE), line_style=LineStyle.DASH_DOT, dash_cap=DashCap.ROUND))
    custom = define(Pen(1.0, SolidBrush(RED), UnitType.POINT, line_style=LineStyle.CUSTOM, dash_pattern=(3.0, 1.5)))
    cell(
        1,
        2,
        DrawLines(Points.floats([(3, 4), (29, 6), (27, 14)]), pen=dashed),
        DrawEllipse((3.3, 16.4, 24.6, 12.7), pen=custom),
    )
    # Page transforms: pixels of the file's device, points and the display unit with a scale. The world
    # transform is in page units, so each part moves to the cell again: 64 hundredths of an inch.
    thin = define(Pen(1.0, SolidBrush(BLACK), UnitType.PIXEL))
    writer.add(
        Save(CELL),
        SetPageTransform(1.0, unit=UnitType.PIXEL),
        TranslateWorldTransform(192.0, 192.0),
        FillRects(HALF_RED, ((7.0, 7.0, 40.0, 30.0),), color_brush=True),
        DrawRects(((50.0, 8.0, 36.0, 30.0),), pen=thin),
        ResetWorldTransform(),
        SetPageTransform(1.0, unit=UnitType.POINT),
        TranslateWorldTransform(46.08, 46.08),
        FillEllipse(HALF_BLUE, (2.2, 30.4, 19.3, 9.1), color_brush=True),
        ResetWorldTransform(),
        SetPageTransform(0.5, unit=UnitType.DISPLAY),
        TranslateWorldTransform(128.0, 128.0),
        DrawLines(Points.floats([(6, 46), (60, 58)]), pen=pens[1]),
        Restore(CELL),
    )
    cell(
        3,
        2,
        smooth(4),
        FillPolygon(HALF_RED, Points.floats(star(16, 15, 13)), color_brush=True),
        DrawEllipse((5.6, 4.3, 20.9, 22.1), pen=pens[0]),
    )
    # Clips, which GDI+ rounds in device pixels of the picture.
    cell(
        0,
        3,
        SetClipRect((4.3, 3.6, 18.1, 14.4), combine=CombineMode.REPLACE),
        FillEllipse(BLUE, (2.0, 2.0, 28.0, 28.0), color_brush=True),
        ResetClip(),
    )
    cell(
        1,
        3,
        smooth(4),
        SetClipRect((4.3, 3.6, 18.1, 14.4), combine=CombineMode.REPLACE),
        SetClipRect((12.2, 10.7, 15.5, 17.6), combine=CombineMode.UNION),
        FillRects(define(HatchBrush(HatchStyle.LARGE_GRID, RED, 0x40000000)), ((2, 2, 28, 28),)),
        ResetClip(),
    )
    # Records with whole coordinates.
    cell(
        2,
        3,
        FillRects(HALF_BLUE, ((3, 3, 11, 9), (9, 6, 17, 12)), compressed=True, color_brush=True),
        DrawEllipse((4, 17, 23, 11), compressed=True, pen=pens[1]),
    )
    # Text at given positions, in world units and in points, which depend on the resolution.
    writer.add(SetTextRenderingHint(hint=TextRenderingHint.SINGLE_BIT_PER_PIXEL_GRID_FIT))
    fonts = define(Font(9.0, UnitType.WORLD, 0, FAMILY)), define(Font(7.0, UnitType.POINT, 0, FAMILY))
    glyphs = tuple(memoryview("ABBA".encode("utf-16-le")).cast("H"))
    options = DriverStringOption.CMAP_LOOKUP | DriverStringOption.REALIZED_ADVANCE
    for line, font in enumerate(fonts):
        positions = Points.floats([(3 + 6.5 * index, 12 + 13 * line) for index in range(4)])
        cell(3, 3, DrawDriverString(BLACK, options, glyphs, positions, None, font=font, color_brush=True))
    return picture(writer, extent=384, device=PRINTER, units=PRINTER_UNITS_PER_PIXEL)
