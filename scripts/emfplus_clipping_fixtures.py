"""EMF+ fixtures for clips and region objects.

Every cell sets a clip and draws only within itself, so that clips without
limits do not reach its neighbours. The shapes of clips are ragged, with bands
of one or a few rows, because thin lines find their way through those bands.
Coordinates are never exactly between two sixteenths of a pixel: the placement
of a file scales by very slightly less than 1.
"""

from math import cos, inf, nan, pi, sin

from emfplus_antialias_fixtures import EIGHT_ROWS, FOUR_ROWS
from emfplus_coordinate_fixtures import HALF, TURNS, Cells
from emfplus_fixtures import picture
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
    star,
)

from pillow_wmf.emfplus import Points
from pillow_wmf.emfplus.brushes import SolidBrush
from pillow_wmf.emfplus.constants import (
    CombineMode,
    DashCap,
    LineCap,
    LineJoin,
    LineStyle,
    PenAlignment,
    RegionNodeType,
    SmoothingMode,
    UnitType,
)
from pillow_wmf.emfplus.drawing import (
    DrawBeziers,
    DrawClosedCurve,
    DrawEllipse,
    DrawLines,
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
    Clear,
    DrawPath,
    EndContainer,
    FillPath,
    FillRegion,
    OffsetClip,
    ResetClip,
    ResetWorldTransform,
    Restore,
    RotateWorldTransform,
    Save,
    ScaleWorldTransform,
    SetAntiAliasMode,
    SetClipPath,
    SetClipRect,
    SetClipRegion,
    SetPageTransform,
    SetWorldTransform,
    TranslateWorldTransform,
)
from pillow_wmf.emfplus.paths import Path
from pillow_wmf.emfplus.regions import Region, RegionNode

REPLACE, INTERSECT, UNION, XOR, EXCLUDE, COMPLEMENT = CombineMode
MODES = INTERSECT, UNION, XOR, EXCLUDE, COMPLEMENT
PATHS, REGIONS = range(48, 54), range(54, 62)  # Identifiers beyond those of the pens.


class Clips(Cells):
    """A sheet with clips of every source, and something to see them with."""

    defined = 0

    def _next(self, identifiers, value):
        self.defined += 1
        return self.define(identifiers[self.defined % len(identifiers)], value)

    def by_path(self, path, mode=REPLACE, **fields):
        return SetClipPath(path=self._next(PATHS, path), combine=mode, **fields)

    def by_region(self, region, mode=REPLACE):
        return SetClipRegion(region=self._next(REGIONS, region), combine=mode)

    def filled(self, region, color=HALF_RED):
        return FillRegion(color, region=self._next(REGIONS, region), color_brush=True)

    def layers(self, x, y, width, height):
        """A filled cell, thin lines across it and a wide stroke, as records."""
        x, y, width, height = x + 0.5, y + 0.5, width - 1.0, height - 1.0
        across = [(x, y + height * 0.2), (x + width, y + height * 0.71), (x + width * 0.3, y + height)]
        steep = [(x + width * 0.83, y), (x + width * 0.22, y + height), (x, y + height * 0.4)]
        box = x + width * 0.18, y + height * 0.22, width * 0.63, height * 0.55
        return (
            FillRects(HALF_RED, ((x, y, width, height),), color_brush=True),
            DrawLines(Points.floats(across), pen=self.pen(1.0, BLACK)),
            DrawLines(Points.floats(steep), pen=self.pen(1.0, BLUE)),
            DrawEllipse(box, pen=self.pen(2.4, 0x80008000)),
        )


def polygon(points, *, winding=False):
    return Path.create(points, (START, *(LINE,) * (len(points) - 2), LINE | CLOSE), winding=winding)


def curve(x, y, size):
    """A closed figure of curves whose edge has every slope."""
    points = [(0.1, 0.5), (0.1, -0.1), (0.9, 0.0), (0.85, 0.45), (0.8, 0.95), (0.35, 1.15), (0.1, 0.5)]
    types = START, *(BEZIER,) * 5, BEZIER | CLOSE
    return Path.create([(x + size * u, y + size * v) for u, v in points], types)


def box(x, y, width, height):
    return polygon([(x, y), (x + width, y), (x + width, y + height), (x, y + height)])


def comb(x, y, size, pitch=3.0, *, upright=False):
    """Bars that cross rows or columns, as a path of many figures."""
    points, types = [], []
    for index in range(int(size / pitch)):
        near, far = index * pitch, index * pitch + pitch * 0.6
        corners = [(near, 0.0), (far, 0.0), (far, size), (near, size)]
        points += [(x + u, y + v) if upright else (x + v, y + u) for u, v in corners]
        types += START, LINE, LINE, LINE | CLOSE
    return Path.create(points, types)


def combinations(sheet):
    """Both sides of each combination from rectangles, paths and regions, in every mode."""
    size = 128 / 6

    def rectangle(u, v, mode, x, y):
        return SetClipRect((x + u, y + v, 11.2, 10.3), combine=mode)

    def path(u, v, mode, x, y):
        return sheet.by_path(polygon(star(x + u + 6.3, y + v + 5.8, 7.4)), mode)

    def region(u, v, mode, x, y):
        pair = Region.rect(x + u, y + v, 7.3, 11.4), Region.path(curve(x + u + 2, y + v + 1, 9.5))
        return sheet.by_region(Region.combined(XOR, *pair), mode)

    pairs = [(rectangle, rectangle), (rectangle, path), (path, rectangle), (path, region), (region, path)]
    pairs.append((region, region))
    for x, y, (first, second), mode in sheet.cells(pairs, (REPLACE, *MODES)):
        sheet.cell(first(1.7, 1.4, REPLACE, x, y), second(7.8, 7.9, mode, x, y), *sheet.layers(x, y, size, size))


def transforms(sheet):
    """Each source under transforms, which the clip keeps when they change."""
    matrices = [
        (SetWorldTransform((1.0, 0.0, 0.0, 1.0, 0.37, -0.28)),),
        (ScaleWorldTransform(1.31, 0.77),),
        (SetWorldTransform((*TURNS["mirrored"], 0.2, 0.4)),),
        (RotateWorldTransform(90.0),),
        (SetWorldTransform((*TURNS["rotated"], 0.3, 0.1)),),
        (SetWorldTransform((*TURNS["sheared"], -0.2, 0.3)),),
        (SetPageTransform(1.0, unit=UnitType.PIXEL), HALF),
        (SetPageTransform(0.8, unit=UnitType.POINT), RotateWorldTransform(-20.0)),
    ]

    def sources():
        corner = -5.8, -5.3
        bent = Region.combined(XOR, Region.path(curve(*corner, 11.0)), Region.rect(-3.1, -7.2, 5.6, 14.7))
        return [
            lambda: SetClipRect((*corner, 11.3, 9.4), combine=REPLACE),
            lambda: sheet.by_path(polygon(star(0.4, 0.3, 7.2), winding=True)),
            lambda: sheet.by_path(curve(*corner, 12.0)),
            lambda: sheet.by_region(bent),
        ]

    for x, y, change, source in sheet.cells(matrices, sources() * 2):
        scale = 0.8 * 96 / 72 if isinstance(change[0], SetPageTransform) and change[0].scale != 1 else 1.0
        place = TranslateWorldTransform((x + 8) / scale, (y + 8) / scale, append=True)
        again = () if y < 64 else (OffsetClip(1.4, 0.8), SetClipRect((-2.3, -2.6, 4.7, 4.1), combine=XOR))
        sheet.cell(
            *change,
            place,
            source(),
            *again,
            ResetWorldTransform(),
            SetPageTransform(1.0, unit=UnitType.PIXEL),
            *sheet.layers(x, y, 16, 16),
        )


def edges(sheet):
    """Sides a 512th of a pixel apart, as rectangles, paths and curves, next to the same shapes filled."""
    for step in range(64):
        x, y = step % 16 * 8, step // 16 * 32
        by = (step + 0.4) / 512
        rect = x + 1 + by, y + 1 + by, 4.0, 3.0
        # The last corner keeps this from being upright.
        corners = [(x + 1 + by, y + 8 + by), (x + 5 + by, y + 8 + by), (x + 5 + by, y + 12 + by), (x + 1 + by, y + 12)]
        # Straight sides that the presence of a curve rounds like those of a fill.
        u, v = x + 1 + by, y + 15 + by
        bent = [(u, v), (u + 4, v), (u + 4, v + 2), (u + 4, v + 3), (u + 3, v + 3), (u + 1, v + 3), (u, v + 3)]
        types = START, LINE, LINE, BEZIER, BEZIER, BEZIER, LINE | CLOSE
        cover = FillRects(BLACK, ((x, y, 8, 22),), compressed=True, color_brush=True)
        sheet.cell(
            SetClipRect(rect, combine=REPLACE),
            sheet.by_path(polygon(corners), UNION),
            sheet.by_path(Path.create(bent, types), UNION),
            cover,
        )
        below = [(px, py + 14) for px, py in corners]
        sheet.add(
            sheet.filled(Region.path(polygon(below)), RED),
            FillRects(BLUE, ((x + 1 + by, y + 28 + by, 4.0, 2.0),), color_brush=True),
        )


def region_nodes(sheet):
    """Region objects of every node type, filled and as clips."""
    half = 16.0
    unknown = RegionNodeType.RECT + 9

    def trees(x, y):
        first, second = Region.rect(x + 1.3, y + 2.2, 9.1, 7.4), Region.path(polygon(star(x + 8.4, y + 8.1, 7.0)))
        third = Region.path(curve(x + 3.2, y + 4.4, 10.6))
        whole, nothing = Region.infinite(), Region.empty()
        nested = Region.combined(UNION, Region.combined(XOR, first, third), Region.combined(EXCLUDE, second, first))
        chain = first
        for index in range(12):
            bar = Region.rect(x + 1.2 + index, y + 1.3 + index, 2.6, 12.7 - index)
            chain = Region.combined(XOR if index % 3 else UNION, chain, bar)
        backwards = second
        for index in range(6):
            backwards = Region.combined(MODES[index % 5], Region.rect(x + index * 2, y + 1, 5.4, 13.0), backwards)
        return [
            first,
            second,
            third,
            *(Region.combined(mode, first, second) for mode in MODES),
            nothing,
            whole,
            *(Region.combined(mode, whole, third) for mode in MODES),
            *(Region.combined(mode, third, whole) for mode in MODES),
            *(Region.combined(mode, second, nothing) for mode in MODES),
            Region.combined(
                7, first, second
            ),  # Not a way to combine: a clip is the first side, and a fill is not drawn here.
            Region.rect(x + 12.3, y + 11.2, -8.4, -7.1),  # Reversed: empty for a fill, but not for a clip.
            nested,
            chain,
            backwards,
            Region.combined(UNION, first, Region((RegionNode(unknown),))),  # No pixels at all, or no clip.
            Region.path(Path.create([(x + 3, y + 3)], (START,))),
            Region.combined(COMPLEMENT, nested, chain),
        ]

    for index in range(32):
        x, y = index % 8 * half, index // 8 * 2 * half
        # A fill of everything would reach the other cells.
        cell = SetClipRect((x, y, half, half), combine=REPLACE)
        sheet.cell(cell, sheet.filled(trees(x, y)[index]))
        y += half
        cover = FillRects(HALF_BLUE, ((x, y, half, half),), color_brush=True)
        sheet.cell(sheet.by_region(trees(x, y)[index]), cover)


def unknown_nodes(sheet):
    """Nodes of unknown types at every depth, filled and as clips.

    Whether a region with such a root is filled depends on the pixel at the
    origin of the picture, which is in the clip of all cells but the second.
    """
    leaf = Region((RegionNode(RegionNodeType.RECT + 9),))

    def unknown(first, second, kind=7):
        return Region((RegionNode(kind), *first.nodes, *second.nodes))

    def trees(x, y):
        first, second = Region.rect(x + 1.3, y + 2.2, 9.1, 7.4), Region.path(polygon(star(x + 8.4, y + 8.1, 7.0)))
        third, whole, nothing = Region.path(curve(x + 3.2, y + 4.4, 10.6)), Region.infinite(), Region.empty()
        return [
            unknown(first, second),
            unknown(first, second),
            unknown(second, first, 0),
            unknown(third, first, 0x20000005),
            Region.combined(UNION, unknown(first, second), third),
            Region.combined(UNION, third, unknown(first, second)),
            Region.combined(EXCLUDE, second, unknown(first, third)),
            unknown(unknown(second, first), third),
            Region.combined(INTERSECT, unknown(first, second), third),
            unknown(first, leaf),
            Region.combined(UNION, first, Region.combined(XOR, leaf, second)),
            Region.combined(XOR, Region.combined(UNION, leaf, first), second),
            unknown(whole, first),
            unknown(nothing, first),
            Region.combined(COMPLEMENT, unknown(first, second), whole),
            leaf,
        ]

    for x, y, column, row in sheet.cells(range(8), range(4)):
        index = column + 8 * (row // 2)
        region = trees(x, y)[index]
        if row % 2:
            cover = FillRects(HALF_BLUE, ((x, y, 16.0, 32.0),), color_brush=True)
            sheet.cell(sheet.by_region(region), cover)
        else:
            origin = SetClipRect((float(index == 1), 0.0, 1.0, 1.0), combine=UNION)
            cell = SetClipRect((x, y, 16.0, 32.0), combine=REPLACE)
            sheet.cell(cell, origin, sheet.filled(region))


def region_fills(sheet):
    """Regions filled under transforms, with a translucent colour over clips of their own."""
    rows = (
        list(TURNS.values()),
        [(1.3, 0.0, 0.0, 0.8), (0.0, -1.0, 1.0, 0.0), (1.0, 0.0, 0.0, 1.0), (1.2, 0.0, 0.0, -1)],
    )
    for x, y, column, row in sheet.cells(range(4), range(4)):
        matrix = rows[row % 2][column]
        parts = Region.rect(-9.2, -7.7, 13.1, 12.4), Region.path(curve(-6.1, -6.8, 18.0))
        region = Region.combined(MODES[column % 3 + 1], *parts) if row < 2 else parts[column % 2]
        records = [SetWorldTransform((*matrix, x + 16.2, y + 15.7)), sheet.filled(region)]
        if column % 2:
            records.insert(0, sheet.by_path(polygon(star(x + 16, y + 16, 15.3))))
        sheet.cell(*records, DrawRects(((-10.3, -8.8, 15.4, 14.7),), pen=sheet.pen(1.0, BLACK)))


def containers(sheet):
    """What containers and saved states keep of a clip, and what cannot extend it."""

    def rect(*values, mode=REPLACE):
        return lambda x, y: SetClipRect((x + values[0], y + values[1], *values[2:]), combine=mode)

    def path(mode=REPLACE, by=0.0):
        return lambda x, y: sheet.by_path(polygon(star(x + 15.8 + by, y + 16.3, 14.6)), mode)

    def begin(index):
        return lambda x, y: BeginContainerNoParams(index)

    def scaled(index):
        return lambda x, y: BeginContainer((x, y, 24.0, 28.0), (x, y, 32.0, 32.0), index, unit=UnitType.PIXEL)

    def only(record):
        return lambda x, y: record

    inner, reset, wide = rect(6.2, 5.4, 12.6, 15.3), only(ResetClip()), rect(-20.0, -20.0, 80.0, 80.0)
    across = rect(0.4, 11.3, 31.2, 8.4, mode=XOR)
    steps = [
        (inner, begin(0), reset),
        (inner, begin(0), wide),
        (inner, begin(0), across),
        (path(), begin(0), rect(9.2, 3.1, 8.8, 26.2, mode=EXCLUDE)),
        (path(), begin(0), path(UNION, 4.0), begin(1), across, reset),
        (path(), scaled(0), inner, only(OffsetClip(5.2, 3.3))),
        (scaled(0), path(), only(EndContainer(0)), across),
        (inner, begin(0), path(), only(EndContainer(0))),
        (path(), only(Save(0)), inner, only(Restore(0))),
        (path(), only(Save(0)), across, only(Save(1)), reset, only(Restore(1))),
        (inner, only(Save(0)), reset, begin(1), path(), only(Restore(0))),
        (rect(3, 3, 0.0, 9.0), begin(0), reset),
        (begin(0), rect(6.2, 5.4, 12.6, 15.3, mode=EXCLUDE), begin(1), reset),
        (path(XOR), begin(0), across),
        (inner, across, begin(0), only(OffsetClip(4.0, 4.0)), reset),
        (path(), begin(0), only(OffsetClip(6.0, 0.0)), rect(2.2, 2.4, 22.0, 9.0, mode=UNION)),
    ]
    for x, y, column, row in sheet.cells(range(4), range(4)):
        sheet.cell(*(step(x, y) for step in steps[column + 4 * row]), *sheet.layers(x, y, 32, 32))


def offsets(sheet):
    """Clips moved by fractions, whose pixels are found anew from the shape."""
    distances = [(0.0, 0.0), (0.52, 0.52), (-3.3, 2.7), (1e-3, 0.0), (40.0, 0.0), (1e9, 0.0), (nan, 0.0), (0.4, inf)]

    def sources(x, y):
        rect = x + 3.6, y + 3.3, 8.7, 8.2
        tree = Region.combined(XOR, Region.rect(*rect), Region.path(polygon(star(x + 8, y + 8, 7.6))))
        return [
            (SetClipRect(rect, combine=REPLACE),),
            (sheet.by_path(curve(x + 2.1, y + 1.8, 11.4)),),
            (sheet.by_region(tree),),
            (SetClipRect(rect, combine=EXCLUDE), sheet.by_path(polygon(star(x + 9, y + 9, 6.4)), UNION)),
            (sheet.by_path(polygon(star(x + 8, y + 8, 7.6))), SetClipRect(rect, combine=COMPLEMENT)),
            (SetClipRect((x + 2, y + 2, 0.3, 11.0), combine=REPLACE),),  # It has pixels only in some places.
            (SetClipRect((x - 37.6, y + 2.2, 10.3, 11.4), combine=REPLACE),),
            (ScaleWorldTransform(-0.7, 1.2), sheet.by_path(curve(-(x + 14) / 0.7, (y + 2) / 1.2, 11.0))),
        ]

    for x, y, column, row in sheet.cells(range(8), range(8)):
        by = distances[column]
        # Twice half the distance is not always the whole.
        moves = (OffsetClip(*by),) if row % 2 else (OffsetClip(by[0] / 2, by[1] / 2),) * 2
        sheet.cell(*sources(x, y)[row], *moves, ResetWorldTransform(), *sheet.layers(x, y, 16, 16))


def limits(sheet):
    """Rectangles that are reversed, without a size or far too large, and what no file should have."""
    cases = [
        ((2.2, 3.1, 1e7, 8.4), REPLACE),  # So wide that it has no height either.
        ((2.2, 3.1, 8388600.0, 8.4), REPLACE),
        ((-4194310.0, 3.1, 4194330.0, 8.4), REPLACE),
        ((-1e7, 3.1, 1e7 + 10, 8.4), REPLACE),
        ((12.3, 13.1, -8.2, -7.7), REPLACE),
        ((12.3, 13.1, -8.2, -7.7), XOR),
        ((4.1, 4.2, 1e-8, 5.0), EXCLUDE),
        ((4.1, 4.2, 0.0, 5.0), COMPLEMENT),
        ((-1e9, -1e9, 2e9, 2e9), EXCLUDE),
        ((-1e9, -1e9, 2e9, 2e9), INTERSECT),
        ((nan, 4.0, 5.0, 5.0), REPLACE),
        ((4.0, 4.0, nan, 5.0), INTERSECT),
        ((inf, 4.0, 5.0, 5.0), UNION),
        ((-inf, 4.0, inf, 5.0), REPLACE),
        ((3e8, 4.0, 5.0, 5.0), UNION),
        ((4.4, 4.6, 5.5, 5.5), 6),
        ((4.4, 4.6, 5.5, 5.5), 15),
    ]
    far = [(-3e5, -2e5), (3e5, 4.3), (-2e5, 3e5)]
    others = [
        lambda x, y: sheet.by_path(polygon([(x + 5 + u, y + v) for u, v in far])),
        lambda x, y: sheet.by_path(box(-1e7, y + 3.2, 2e7, 8.1)),
        lambda x, y: sheet.by_path(Path.create([(x + 4, y + 4)], (START,))),
        lambda x, y: sheet.by_path(Path.create([(x + 2, y + 2), (x + 14, y + 9)], (START, LINE))),
        lambda x, y: sheet.by_path(curve(x + 1, y + 1, 12.0), device_units=True),
        lambda x, y: SetClipPath(path=BRUSH, combine=REPLACE),  # The object has another type.
        lambda x, y: SetClipRegion(region=47, combine=REPLACE),
    ]
    sheet.define(BRUSH, SolidBrush(GREEN))
    for x, y, column, row in sheet.cells(range(8), range(6)):
        index = column + 8 * (row // 2)
        if index < len(cases):
            (u, v, width, height), mode = cases[index]
            sized = abs(u) < 100
            clip = SetClipRect((x + u if sized else u, y + v if abs(v) < 100 else v, width, height), combine=mode)
        else:
            clip = others[index - len(cases)](x, y)
        # Once with a transform that is close to the identity, and once with another.
        turned = () if row % 2 == 0 else (SetPageTransform(1.0, unit=UnitType.PIXEL), RotateWorldTransform(0.02))
        before = SetClipRect((x + 1.4, y + 1.6, 13.3, 12.6), combine=REPLACE)
        sheet.cell(*turned, before, clip, ResetWorldTransform(), *sheet.layers(x, y, 16, 128 / 6))


def clears(sheet):
    """``Clear`` keeps to the clip, and ignores the transform."""
    colors = [0xFFFFE0C0, 0xFFC0E0FF, 0xFFC0FFC0, 0xFFE0C0FF]
    for x, y, column, row in sheet.cells(range(4), range(4)):
        shape = [
            SetClipRect((x + 3.4, y + 4.1, 20.7, 18.2), combine=REPLACE),
            sheet.by_path(polygon(star(x + 16, y + 16, 15.2), winding=True)),
            sheet.by_region(Region.combined(XOR, Region.rect(x + 2, y + 9, 27, 8), Region.path(curve(x + 4, y, 26.0)))),
            sheet.by_path(comb(x + 2.2, y + 1.4, 28.0)),
        ][row]
        twice = (SetClipRect((x + 9.1, y + 0.3, 11.2, 30.5), combine=MODES[column % 4]),) if column else ()
        sheet.cell(RotateWorldTransform(1.0), ResetWorldTransform(), shape, *twice, Clear(colors[column]))


def shapes(sheet):
    """Every way to fill and stroke, through ragged clips."""
    clips = [
        lambda x, y: sheet.by_path(polygon(star(x + 15.7, y + 16.1, 15.4))),
        lambda x, y: sheet.by_path(comb(x + 1.3, y + 1.2, 29.0, 4.0)),
        lambda x, y: sheet.by_path(comb(x + 1.4, y + 1.3, 29.0, 4.0, upright=True)),
        lambda x, y: sheet.by_region(
            Region.combined(XOR, Region.path(curve(x + 2, y + 2, 27.0)), Region.rect(x + 11.3, y + 8.8, 9.4, 14.2))
        ),
    ]

    def drawings(x, y):
        points = Points.floats(star(x + 16, y + 15, 14.2, turn=0.4))
        outline = sheet._next(PATHS, curve(x + 3, y + 4, 22.0))
        dashed = sheet.pen(1.0, BLACK, line_style=LineStyle.DASH_DOT)
        wide = sheet.pen(3.3, HALF_BLUE, join=LineJoin.ROUND, start_cap=LineCap.ROUND, end_cap=LineCap.ARROW_ANCHOR)
        dots = sheet.pen(2.6, HALF_BLUE, line_style=LineStyle.DASH, dash_cap=DashCap.ROUND)
        inset = sheet.pen(4.0, HALF_BLUE, alignment=PenAlignment.INSET)
        compound = sheet.pen(5.0, GREEN, compound=(0.0, 0.3, 0.6, 1.0))
        glass = sheet.pen(1.0, HALF_BLUE)
        return [
            (
                FillRects(HALF_RED, ((x + 2, y + 3, 17, 15), (x + 11, y + 9, 18, 19)), color_brush=True),
                DrawRects(((x + 4.3, y + 5.2, 22.4, 20.1),), pen=dashed),
                DrawLines(Points.floats([(x + 2, y + 28), (x + 15, y + 3), (x + 27, y + 22)]), pen=wide),
            ),
            (
                FillPolygon(HALF_RED, points, color_brush=True, winding=True),
                FillEllipse(HALF_BLUE, (x + 4, y + 8, 23, 13), color_brush=True),
                DrawClosedCurve(0.5, points, pen=glass),
            ),
            (
                FillPie(HALF_RED, 30.0, 250.0, (x + 2, y + 2, 27, 26), color_brush=True),
                DrawPath(inset, path=outline),
                DrawEllipse((x + 7, y + 5, 17, 21), pen=dots),
            ),
            (
                FillClosedCurve(HALF_RED, 0.7, points, color_brush=True),
                FillPath(0x40008000, path=outline, color_brush=True),
                DrawBeziers(
                    Points.floats([(x + 2, y + 3), (x + 40, y + 9), (x - 8, y + 21), (x + 29, y + 28)]), pen=compound
                ),
            ),
        ]

    for x, y, clip, kind in sheet.cells(clips, range(4)):
        sheet.cell(clip(x, y), *drawings(x, y)[kind])


def fan(sheet, x, y, size, count, color=BLACK, *, turn=0.0, **fields):
    """Lines in all directions, each with a record and so with bounds of its own."""
    pen = sheet.pen(1.0, color, **fields)
    middle = size / 2
    for index in range(count):
        angle = turn + pi * index / count
        u, v = middle * 0.97 * cos(angle), middle * 0.97 * sin(angle)
        ends = [(x + middle - u, y + middle - v), (x + middle + u, y + middle + v)]
        yield DrawLines(Points.floats(ends[:: -1 if index % 2 else 1]), pen=pen)


def thin_lines(sheet):
    """Walked lines through bands, columns, curves and corners."""
    size = 42.0
    clips = [
        lambda x, y: sheet.by_path(comb(x + 1.2, y + 1.3, 40.0, 5.0)),
        lambda x, y: sheet.by_path(comb(x + 1.3, y + 1.2, 40.0, 5.0, upright=True)),
        lambda x, y: sheet.by_path(polygon(star(x + 21.2, y + 20.9, 20.4))),
        lambda x, y: sheet.by_path(curve(x + 1, y + 2, 38.0)),
        lambda x, y: SetClipRect((x + 14.2, y + 13.1, 12.4, 15.3), combine=EXCLUDE),
        lambda x, y: sheet.by_region(
            Region.combined(
                XOR,
                Region.path(comb(x + 1, y + 1, 40.0, 7.0)),
                Region.path(comb(x + 1, y + 1, 40.0, 7.0, upright=True)),
            )
        ),
        lambda x, y: sheet.by_region(
            Region.combined(UNION, Region.rect(x + 2, y + 2, 19, 18), Region.rect(x + 22, y + 21, 18, 19))
        ),
        lambda x, y: sheet.by_path(polygon([(x + 1, y + 1), (x + 41, y + 17.3), (x + 3, y + 22.2), (x + 41, y + 40)])),
        lambda x, y: sheet.by_path(polygon(star(x + 21.2, y + 20.9, 20.4, 9, 4))),
    ]
    for x, y, column, row in sheet.cells(range(3), range(3)):
        index = column + 3 * row
        sheet.cell(clips[index](x, y), *fan(sheet, x, y, size, 24, turn=0.013 * (index + 1)))


def thin_octants(sheet):
    """Single lines in small clips, in every octant and both ways."""
    for x, y, column, row in sheet.cells(range(8), range(8)):
        turn = 2 * pi * (column + 8 * row) / 64 + 0.017
        shape = [
            sheet.by_path(polygon(star(x + 7.8, y + 8.1, 7.7, 7, 3, turn=0.1 * row))),
            sheet.by_path(curve(x + 1.3, y + 0.8, 13.0)),
            sheet.by_path(comb(x + 0.8, y + 1.1, 15.0, 3.0, upright=True)),
            sheet.by_region(
                Region.combined(XOR, Region.path(comb(x, y, 16.0, 4.0)), Region.path(curve(x + 1, y + 1, 13.5)))
            ),
        ][column % 4]
        cell = [shape]
        for color, by in (BLACK, -3.1), (RED, 0.2), (BLUE, 3.4):
            u, v = 7.4 * cos(turn), 7.4 * sin(turn)
            middle = x + 8 - by * sin(turn), y + 8 + by * cos(turn)
            ends = [(middle[0] - u, middle[1] - v), (middle[0] + u, middle[1] + v)]
            cell.append(DrawLines(Points.floats(ends), pen=sheet.pen(1.0, color)))
        sheet.cell(*cell)


# Lines whose walk is a row or column beyond their last point at the end, unless GDI+ cuts them at the clip.
ENDS = [
    ((10.0, 5.5625), (10.5625, 8.0625)),
    ((6.8125, 10.375), (12.6875, 10.5625)),
    ((12.5625, 9.1875), (12.0625, 6.3125)),
    ((13.3125, 8.75), (8.8125, 5.6875)),
    ((6.25, 5.0625), (11.8125, 10.3125)),
    ((6.0, 7.4375), (11.375, 7.5625)),
    ((13.5, 7.9375), (11.0625, 6.0)),
    ((13.3125, 5.75), (13.5625, 9.3125)),
    ((13.25, 6.5625), (7.25, 6.4375)),
    ((12.625, 10.875), (6.0, 7.0625)),
    ((9.4375, 7.75), (13.4375, 10.875)),
    ((7.9375, 9.6875), (12.6875, 10.6875)),
    ((7.625, 8.3125), (6.6875, 5.0)),
    ((5.5625, 9.0625), (5.1875, 5.375)),
    ((5.875, 6.8125), (7.75, 10.375)),
    ((13.75, 10.25), (9.25, 5.0)),
]


def thin_ends(sheet):
    """Lines wholly within a clip: one rectangle, one band of several, across two bands, and beside another span."""
    clips = [
        lambda x, y: SetClipRect((x - 4, y - 4, 24.0, 24.0), combine=UNION),
        lambda x, y: SetClipRect((x - 4, y + 20, 3.0, 3.0), combine=UNION),
        lambda x, y: SetClipRect((x - 5, y + 8, 24.0, 13.0), combine=UNION),
        lambda x, y: SetClipRect((x + 22, y - 4, 3.0, 24.0), combine=UNION),
    ]
    pen = sheet.pen(1.0, BLACK)
    for x, y, column, row in sheet.cells(range(8), range(8)):
        line = [(x + u, y + v) for u, v in ENDS[column + 8 * (row % 2)]]
        sheet.cell(
            SetClipRect((x - 4, y - 4, 24.0, 24.0), combine=REPLACE),
            clips[row // 2](x, y),
            DrawLines(Points.floats(line), pen=pen),
        )


def thin_figures(sheet):
    """Dashes, closed figures and long paths of thin lines, also at the edge of the picture."""
    styles = [{}, {"line_style": LineStyle.DASH}, {"line_style": LineStyle.DOT}, {"line_style": LineStyle.DASH_DOT}]
    for x, y, style, row in sheet.cells(styles, range(4)):
        pen = sheet.pen(1.0, BLACK, **style)
        clip = [
            sheet.by_path(polygon(star(x + 16, y + 16, 15.7, 6, 1, turn=0.2), winding=True)),
            sheet.by_path(comb(x + 1, y + 1, 30.0, 6.0)),
            SetClipRect((x + 9.2, y + 8.3, 12.0, 13.0), combine=EXCLUDE),
            sheet.by_region(
                Region.combined(XOR, Region.rect(x + 1, y + 1, 30, 30), Region.path(curve(x + 5, y + 4, 22.0)))
            ),
        ][row]
        spiral = [(x + 16 + i * 0.36 * cos(i * 0.7), y + 16 + i * 0.36 * sin(i * 0.7)) for i in range(40)]
        sheet.cell(
            clip,
            DrawLines(Points.floats(spiral), pen=pen),
            DrawLines(Points.floats(star(x + 16, y + 16, 15.0)), pen=pen, closed=True),
            DrawRects(((x + 3.3, y + 4.4, 25.0, 22.7),), pen=pen),
        )


def corners(sheet):
    """Clips of everything and of nothing combined in every mode, and smooth paths in pixels of the target.

    Each cell is a container that begins with the cell as its clip, so that everything reaches no further.
    The clip before is everything, nothing, a rectangle too large to have limits, or a rectangle; the one
    combined with it everything, nothing or a star.
    """
    size = 16.0

    def befores(x, y):
        return (
            sheet.by_region(Region.infinite()),
            sheet.by_region(Region.empty()),
            SetClipRect((x - 2.0**24, y - 2.0**24, 2.0**25, 2.0**25), combine=REPLACE),
            SetClipRect((x + 1.4, y + 1.6, 9.2, 8.3), combine=REPLACE),
        )

    def lasts(x, y, mode):
        return (
            sheet.by_region(Region.infinite(), mode),
            sheet.by_region(Region.empty(), mode),
            sheet.by_path(polygon(star(x + 10.2, y + 9.7, 6.1)), mode),
        )

    cells = iter((index % 8 * size, index // 8 * size) for index in range(64))
    for before in range(4):
        for last in range(3):
            for mode in MODES:
                x, y = next(cells)
                sheet.cell(
                    SetClipRect((x, y, size, size), combine=REPLACE),
                    BeginContainerNoParams(1),
                    befores(x, y)[before],
                    lasts(x, y, mode)[last],
                    FillRects(HALF_BLUE, ((x, y, size, size),), color_brush=True),
                    EndContainer(1),
                )
    # Smooth clip paths with curves, in pixels of the target or in the world, under a turn and a scale.
    for index in range(4):
        x, y = next(cells)
        device = index % 2 == 1
        shape = curve(x + 1.3, y + 1.7, 12.6) if device else curve(1.3, 1.7, 12.6)
        sheet.cell(
            SetClipRect((x, y, size, size), combine=REPLACE),
            SetAntiAliasMode(anti_alias=True, mode=SmoothingMode.ANTI_ALIAS_8X8),
            SetWorldTransform((0.9 * cos(0.4), 0.9 * sin(0.4), -1.1 * sin(0.4), 1.1 * cos(0.4), x + 3.0, y - 1.0)),
            sheet.by_path(shape, INTERSECT if index < 2 else EXCLUDE, device_units=device),
            ResetWorldTransform(),
            FillRects(HALF_RED, ((x, y, size, size),), color_brush=True),
        )


SHEETS = {
    "corners": (corners, (8, 8)),
    "combinations": (combinations, (6, 6)),
    "transforms": (transforms, (8, 8)),
    "edges": (edges, (16, 4)),
    "region-nodes": (region_nodes, (8, 8)),
    "unknown-nodes": (unknown_nodes, (8, 4)),
    "region-fills": (region_fills, (4, 4)),
    "containers": (containers, (4, 4)),
    "offsets": (offsets, (8, 8)),
    "limits": (limits, (8, 6)),
    "clears": (clears, (4, 4)),
    "shapes": (shapes, (4, 4)),
    "thin-lines": (thin_lines, (3, 3)),
    "thin-octants": (thin_octants, (8, 8)),
    "thin-ends": (thin_ends, (8, 8)),
    "thin-figures": (thin_figures, (4, 4)),
}
SMOOTHED = {
    "combinations": FOUR_ROWS,
    "transforms": EIGHT_ROWS,
    "region-fills": EIGHT_ROWS,
    "containers": FOUR_ROWS,
    "shapes": FOUR_ROWS,
    "thin-figures": EIGHT_ROWS,
}


def cases():
    sheets = [(name, name, None) for name in SHEETS]
    sheets += [(f"smooth-{name}", name, mode) for name, mode in SMOOTHED.items()]
    for title, name, mode in sheets:
        draw, grid = SHEETS[name]
        sheet = Clips(*grid, mode=mode)
        draw(sheet)
        yield f"emfplus-clipping-{title}", picture(sheet)
