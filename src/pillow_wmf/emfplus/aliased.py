"""Fills and strokes of the EMF+ shape records, as GDI+ draws them on a bitmap.

``fill`` and ``stroke`` take one drawing record and return the pixels that it
covers, as spans in painting order. The caller chooses the objects that the
record names, and paints the spans, which are within the stage's clip already.
The pixels depend on the stage's ink where GDI+ draws in another way with some
brushes.

That is without anti-aliasing. A stage with a ``grid`` has it: the spans then
tell how much of their pixels is covered, as a fourth item.

Spans of one record overlap only where GDI+ paints twice, as for overlapping
rectangles, so a translucent colour blends once for each span. All geometry
but that of rectangles is done when a function returns, errors included; the
pixels are found as the spans are read.
"""

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, replace
from itertools import chain
from operator import attrgetter
from typing import NamedTuple

from ..budget import affords_geometry, bounded_geometry, charge_geometry_points
from ..geometry import Polygon, extent
from ..numeric import float32
from . import drawing, fixed, hairline, outline
from .anchors import capped
from .antialias import Coverage, Grid, coverage
from .areas import EMPTY, KEEPS, Area
from .clipping import UnknownNode, region_area
from .constants import RegionNodeType
from .dashes import dashed
from .inks import Ink
from .outline import (
    Outline,
    beziers,
    bounds,
    path_outline,
    polyline,
    rectangle,
    spline,
    transformed_box,
    upright_rectangle,
)
from .paths import Path
from .pens import Pen
from .penstyle import PenStyle
from .pixel_outlines import pixel_outlines
from .records import Record
from .regions import Region
from .scan import Clip, Span, flattened, polygons
from .scan import fill as whole_pixels
from .single import (
    EPSILON,
    IDENTITY,
    Matrix,
    PointF,
    RectF,
    add,
    device_length,
    f32,
    floor_int,
    pixel_edge,
    pixels_around,
    sub,
)
from .widening import widened

DISPLAY_DPI = 96.0  # Of the reference. Files for a much finer device get smaller anchors.
LIMIT = 2.0**30  # GDI+ draws nothing that reaches further, in pixels.
# The rows on either side of the clip that inset pens look at in figures too large to look at all of them.
NEAR_ROWS = 1024
ROW_POINTS = 8  # About what a row of a figure takes.
# What GDI+ adds to the bounds of drawn rectangles.
RECTANGLE_MARGIN = float32(1.001)

type Drawn = Span | Coverage


@dataclass(frozen=True)
class Stage:
    """Where a record draws.

    ``matrix`` takes the record's coordinates to pixels. Under the half-pixel
    offset modes it includes the translation by -0.5. ``area`` is the clip
    within the target, and ``clip`` its box. ``dpi`` is the horizontal
    resolution, which pens in physical units use on both axes. Only the bounds of drawn rectangles also depend on
    the vertical one, ``dpi_y``.

    ``grid`` turns anti-aliasing on; see ``antialias.grid_of``.

    ``ink`` is the brush. It learns of each shape before that shape's spans.
    """

    matrix: Matrix
    area: Area
    ink: Ink
    dpi: float = 96.0
    grid: Grid | None = None
    dpi_y: float = 0.0

    @property
    def clip(self) -> Clip:
        return self.area.box

    def visible(self, spans: Iterator[Drawn]) -> Iterator[Drawn]:
        """The parts that are in the clip of spans within its box."""
        return spans if self.area.bands is None else self.area.clip(spans)


def drawable(box: RectF) -> bool:
    """Whether GDI+ draws something with these bounds at all, wherever it is."""
    x, y, width, height = box
    return -LIMIT <= x <= LIMIT and -LIMIT <= y <= LIMIT and 0 <= width <= LIMIT and 0 <= height <= LIMIT


def _visible(box: RectF, stage: Stage) -> bool:
    """Whether GDI+ draws something with these bounds at all."""
    x, y, width, height = box
    if width < EPSILON or height < EPSILON or not drawable(box):
        return False
    left, top, right, bottom = stage.clip
    return (
        floor_int(x) < right
        and left <= -floor_int(-add(x, width))
        and floor_int(y) < bottom
        and top <= -floor_int(-add(y, height))
    )


def _enclosed(box: RectF, stage: Stage) -> bool:
    """Whether nothing with these bounds needs clipping. GDI+ adds a pixel on the right and below."""
    return stage.area.encloses(pixels_around(box))


def _fill_figures(figures: Iterable[Polygon], winding: bool, stage: Stage) -> Iterator[Drawn]:
    if stage.grid is None:
        return stage.visible(whole_pixels(figures, winding, stage.clip))
    return stage.visible(coverage(figures, winding, stage.clip, stage.grid, numbered=stage.ink.numbered))


def _fill_outline(outline: Outline, matrix: Matrix, stage: Stage) -> Iterator[Drawn]:
    figures = (vertices for vertices, _ in polygons(outline, matrix, stage.clip))
    return _fill_figures(figures, outline.winding, stage)


def _fill_path(outline: Outline, box: RectF, stage: Stage) -> Iterator[Drawn]:
    """Fill an outline with these bounds on the device, as GDI+ fills a path with a brush."""
    matrix = stage.matrix
    if (scaled := stage.ink.begin(box, path=True)) is not None:
        scale, matrix = scaled
        outline = outline.transformed(scale)
    return _fill_outline(outline, matrix, stage)


def _pixels(corners: tuple[PointF, PointF], stage: Stage) -> Iterator[Span]:
    """The pixels of an upright rectangle. GDI+ rounds its edges coarser than those of an outline."""
    (x1, y1), (x2, y2) = stage.matrix.transform(corners)
    left, top, right, bottom = stage.clip
    start, end = max(pixel_edge(min(x1, x2)), left), min(pixel_edge(max(x1, x2)), right)
    if start < end:
        for y in range(max(pixel_edge(min(y1, y2)), top), min(pixel_edge(max(y1, y2)), bottom)):
            yield y, start, end


def rectangles_box(rects: Iterable[RectF], matrix: Matrix, edge: float = 0.0) -> RectF:
    """The bounds on the device of all rectangles together, each with an ``edge`` around it."""
    return transformed_box(
        sub(min(x for x, _, _, _ in rects), edge),
        sub(min(y for _, y, _, _ in rects), edge),
        add(max(add(x, width) for x, _, width, _ in rects), edge),
        add(max(add(y, height) for _, y, _, height in rects), edge),
        matrix,
    )


def forward(rects: Iterable[RectF]) -> list[RectF]:
    """The rectangles that GDI+ fills: not those whose edges are in the wrong order."""
    return [(x, y, width, height) for x, y, width, height in rects if x <= add(x, width) and y <= add(y, height)]


def fill_rectangles(rects: Iterable[RectF], stage: Stage) -> Iterator[Drawn]:
    boxes = forward(rects)
    if not boxes:
        return
    area = rectangles_box(boxes, stage.matrix)
    if stage.matrix.simple and stage.grid is None:
        if drawable(area):
            stage.ink.begin(area, whole=True)
            for x, y, width, height in boxes:
                if width > 0 and height > 0:
                    yield from stage.visible(_pixels(((x, y), (add(x, width), add(y, height))), stage))
    elif _visible(area, stage):
        for box in boxes:
            if box[2] > EPSILON and box[3] > EPSILON:
                yield from _fill_path(rectangle(box), area, stage)


def fill_shape(figures: Outline, stage: Stage) -> Iterator[Drawn]:
    points, matrix = figures.points, stage.matrix
    if len(points) < 3:
        return iter(())
    upright = stage.grid is None and matrix.simple and not figures.curved and upright_rectangle(points, matrix)
    if upright and len(list(figures.figures())) == 1:
        return fill_rectangles((bounds(points, IDENTITY),), stage)
    box = bounds(points, matrix)
    if not _visible(box, stage):
        return iter(())
    with bounded_geometry():
        return _fill_path(figures, box, stage)


def _grown(box: RectF, by: float) -> RectF:
    x, y, width, height = box
    if not (width > EPSILON or height > EPSILON):
        return box
    both = add(by, by)
    return sub(x, by), sub(y, by), add(width, both), add(height, both)


def _near(pen: PenStyle, stage: Stage, *, inset: bool) -> Clip | None:
    """The clip grown by how far the stroke reaches, near which alone its curves need flattening.

    Not where dashes or anchors are measured along them, nor where the stroke's
    pixels or bounds count beyond the clip: an inset pen's, or a brush's.
    """
    if pen.dashed or pen.anchored or inset or stage.ink.bounded:
        return None
    reach = pen.reach(stage.matrix, stage.dpi, 3)
    if not reach < LIMIT:
        return None
    grown = int(reach) + 2
    left, top, right, bottom = stage.clip
    return left - grown, top - grown, right + grown, bottom + grown


def stroke_area(figures: Outline, pen: PenStyle, stage: Stage, *, inset: bool = False) -> Iterator[Outline] | None:
    """The area of a wide stroke on the device, in pieces to fill together, or None where GDI+ fails and draws nothing."""
    matrix = stage.matrix
    inverse = matrix.inverse()
    if inverse is None:
        return None
    line = flattened(figures, matrix, _near(pen, stage, inset=inset)).transformed(inverse)
    caps = Outline(winding=True)
    if pen.anchored:
        line, caps = capped(line, pen, matrix, 1.0 if stage.dpi > 2 * DISPLAY_DPI else 2.0)
        if any(part.first == part.last for part in line.figures()):
            return None  # A single point left over makes the path invalid.
    if line.points:
        if pen.dashed:
            # Invisible dashes are left out before they are widened.
            reach = pen.reach(matrix, stage.dpi, 3) + 2
            left, top, right, bottom = stage.clip
            # Only a pen in world units is cut in world coordinates.
            mapped = (matrix if pen.world else IDENTITY).mapper()

            def keep(dash):
                xs, ys = zip(*(mapped(x, y) for x, y in dash), strict=True)
                # Written so that a reach that is not a number hides nothing.
                beside = max(xs) < left - reach or min(xs) > right + reach
                return not (beside or max(ys) < top - reach or min(ys) > bottom + reach)

            # GDI+ passes no resolution, as in ``widen``.
            dashes = dashed(line, pen, matrix, 0.0, inset=inset, keep=keep)
            line = line if dashes is None else dashes
        area = widened(line, pen, matrix, inset=inset) if line.points else ()
        if area is None:
            return None
        return (piece.transformed(matrix) for piece in chain(area, (caps,)))
    return iter((caps.transformed(matrix),))


def _filled(area: Iterable[Outline], clip: Clip | None = None) -> Iterator[Polygon]:
    return (vertices for piece in area for vertices, _ in polygons(piece, IDENTITY, clip))


def _inside(figures: Outline, stage: Stage) -> tuple[Clip, Area, bool]:
    """The box of figures, and their pixels in it, and whether that is only the part around the clip.

    What an inset pen draws depends on all pixels of the stroke, also on those outside the clip, as GDI+ smooths the
    steps of its outline from the first one on. They therefore count as generated geometry. Where there are too many,
    those near the clip make an approximation, in place of no picture: a side of the stroke can be half a pixel off.
    """
    clip = stage.clip
    inside = [vertices for vertices, _ in polygons(figures, stage.matrix)]
    if not inside:
        return EMPTY.box, EMPTY, False

    def pixel(end, axis):
        return end(point[axis] for vertices in inside for point in vertices) >> 4

    def beyond(top, bottom):
        return ROW_POINTS * (bottom - top - max(min(bottom, clip[3]) - max(top, clip[1]), 0))

    left, top, right, bottom = pixel(min, 0), pixel(min, 1), pixel(max, 0) + 1, pixel(max, 1) + 1
    if cut := not affords_geometry(beyond(top, bottom)):
        top, bottom = max(top, clip[1] - NEAR_ROWS), min(bottom, clip[3] + NEAR_ROWS)
        if top >= bottom:
            return EMPTY.box, EMPTY, True
    charge_geometry_points(beyond(top, bottom))
    box = left, top, right, bottom
    return box, Area.rows(whole_pixels(inside, figures.winding, box)), cut


def _inner_pixels(area: Iterable[Outline], box: Clip, inside: Area, cut: bool) -> list[Polygon]:
    """The pixels of a wide stroke that are ``inside``, as outlines in sixteenths."""
    outlines = pixel_outlines(inside.clip(whole_pixels(_filled(area), True, box)), cut=cut)
    return [[(16 * x, 16 * y) for x, y in outline] for outline in outlines]


def inset_area(figures: Outline, pen: PenStyle, stage: Stage) -> list[Polygon | Outline] | None:
    """What an inset pen covers, in parts to fill together. None where GDI+ fails.

    It draws the inner half of twice its width, but only along closed figures.
    That comes as polygons in sixteenths, and a line along an open one as its area.
    """
    centered = replace(pen, inset=False, centered=True)
    doubled = replace(centered, width=f32(pen.width * 2))
    # All parts are one path for the winding rule, so that those which turn in opposite ways can cancel out.
    parts: list[Polygon | Outline] = []
    inside = None
    for part in figures.figures():
        area = stroke_area(figures.figure(part), doubled if part.closed else centered, stage, inset=part.closed)
        if area is None:
            return None
        if part.closed:
            inside = inside or _inside(figures, stage)
            parts += _inner_pixels(area, *inside)
        else:
            parts += area
    return parts


def _inset(figures: Outline, pen: PenStyle, stage: Stage) -> Iterable[Drawn]:
    parts = inset_area(figures, pen, stage)
    if parts is None:
        return ()
    parts = [
        polygon
        for part in parts
        for polygon in (_filled((part,), stage.clip) if isinstance(part, Outline) else (part,))
    ]
    stage.ink.begin(bounds([(f32(x) / 16, f32(y) / 16) for part in parts for x, y in part], IDENTITY))
    return _fill_figures(parts, True, stage)


def _wide(figures: Outline, pen: PenStyle, stage: Stage) -> Iterable[Drawn]:
    if pen.inset:
        return _inset(figures, pen, stage)
    area = stroke_area(figures, pen, stage)
    if area is None:
        return ()
    corners: list[PointF] = []  # Of all points so far, for the brushes that depend on them.

    def measured() -> Iterator[Outline]:
        for piece in area:
            if stage.ink.bounded and piece.points:
                left, top, right, bottom = extent((*corners, *piece.points) if corners else piece.points)
                corners[:] = (left, top), (right, bottom)
            yield piece

    spans = _fill_figures(_filled(measured(), stage.clip), True, stage)
    stage.ink.begin(bounds(corners, IDENTITY))
    return spans


def _stroke(figures: Outline, pen: PenStyle, stage: Stage, box: RectF) -> Iterable[Drawn]:
    """The spans of one figure. ``box`` is the bounds that GDI+ has found for the whole record."""
    matrix, clip = stage.matrix, stage.clip
    walked = stage.ink.walks and stage.grid is None
    if not (pen.plain_caps and pen.hairline(matrix, stage.dpi)):
        return _wide(figures, pen, stage)
    if pen.dashed:
        if not walked:
            return _wide(figures, pen, stage)
        # Cut in the coordinates of the path, where a dash unit is at least one.
        dashes = dashed(flattened(figures, IDENTITY), pen, IDENTITY, stage.dpi, caps=False)
        if dashes is None:
            return ()
        cut = not _enclosed(bounds(figures.points, matrix), stage)
        return hairline.lines(dashes, matrix, stage.area, cut=cut, joined=False)
    if walked and not figures.curved:
        return hairline.lines(figures, matrix, stage.area, cut=not _enclosed(box, stage))
    stage.ink.begin(box)
    return _fill_figures(hairline.outlines(figures, matrix, clip), True, stage)


def stroke_box(figures: Outline, pen: PenStyle, matrix: Matrix, dpi: float) -> RectF:
    return _grown(bounds(figures.points, matrix), pen.reach(matrix, dpi, len(figures.points)))


def stroke_shape(figures: Outline, pen: PenStyle, stage: Stage) -> Iterator[Drawn]:
    box = stroke_box(figures, pen, stage.matrix, stage.dpi)
    if not figures.points or not _visible(box, stage):
        return iter(())
    with bounded_geometry():
        return iter(_stroke(figures, pen, stage, box))


def stroked_rectangles_box(rects: tuple[RectF, ...], pen: PenStyle, matrix: Matrix, dpi: float) -> RectF:
    """The bounds of drawn rectangles. Those of pens in physical units depend on the larger resolution."""
    x, y, width, height = rectangles_box(rects, matrix, pen.width if pen.world else 0.0)
    edge = 0.0 if pen.world else device_length(pen.width, pen.unit, dpi)
    return sub(x, edge), sub(y, edge), add(add(width, edge), edge), add(add(height, edge), edge)


def stroke_rectangles(rects: Iterable[RectF], pen: PenStyle, stage: Stage) -> Iterator[Drawn]:
    rects = tuple(rects)
    if not rects:
        return
    x, y, width, height = stroked_rectangles_box(rects, pen, stage.matrix, max(stage.dpi, stage.dpi_y))
    edge = RECTANGLE_MARGIN
    box = sub(x, edge), sub(y, edge), add(width, 2 * edge), add(height, 2 * edge)
    if not _visible(box, stage):
        return
    for rect in rects:
        if rect[2] > EPSILON and rect[3] > EPSILON:
            with bounded_geometry():
                spans = _stroke(rectangle(rect), pen, stage, box)
            yield from spans


def unmeasured(region: Region, clip: Area) -> bool:
    """Whether GDI+ leaves out a region because of an unknown combination at its root.

    It measures the region as if it were empty, and draws nothing if that box is clipped. The box
    reaches a pixel further than it should, which is the first one of the target.
    """
    root = region.nodes[0]
    return not root.leaf and root.type not in KEEPS and not any(clip.runs(0, 0, 1))


def fill_region(region: Region, stage: Stage) -> Iterator[Drawn]:
    """The pixels of a region, whole ones even with anti-aliasing."""
    root = region.nodes[0]
    if unmeasured(region, stage.area):
        return iter(())
    if root.type == RegionNodeType.RECT:
        x, y, width, height = root.value
        box = transformed_box(x, y, add(x, width), add(y, height), stage.matrix)
    elif root.type == RegionNodeType.PATH:
        box = bounds(path_outline(root.value).points, stage.matrix)
    else:
        box = 0.0, 0.0, 0.0, 0.0  # GDI+ measures the pixels of the others, which are always within its limits.
    if not drawable(box):
        return iter(())
    with bounded_geometry():
        try:
            area = region_area(region, stage.matrix, stage.clip) & Area(stage.clip)
        except UnknownNode:
            return iter(())
    stage.ink.begin(box, whole=True)
    if stage.grid is None:
        return stage.visible(iter(area))
    return stage.visible((*span, stage.grid.full) for span in area)


# Records


class Shape(NamedTuple):
    """How a record draws: its figures, and what fills and strokes them.

    ``figures`` takes the record or, if it ``names`` one, the object in that
    field. An empty outline stands for parameters that GDI+ refuses.
    """

    figures: Callable
    fill: Callable[..., Iterator[Drawn]] | None = None
    stroke: Callable[..., Iterator[Drawn]] | None = None
    names: tuple[str, type[Path] | type[Region]] | None = None


PATH = ("path", Path)


def _ellipse(record: Record) -> Outline:
    return outline.ellipse(record.rect)


def _pie(record: Record) -> Outline:
    return outline.pie(record.rect, record.start, record.sweep)


def _polygon(record: Record) -> Outline:
    return polyline(record.points.coordinates, winding=record.winding)


def _lines(record: Record) -> Outline:
    points = record.points.coordinates
    # GDI+ makes this path for the winding rule, which shows where an inset pen is cut off.
    return polyline(points, closed=record.closed, winding=True) if len(points) > 1 else Outline()


def _closed_curve(record: Record) -> Outline:
    points = record.points.coordinates
    return spline(points, record.tension, 0, len(points), closed=True)


def _curve(record: Record) -> Outline:
    return spline(record.points.coordinates, record.tension, record.offset, record.segments, closed=False)


SHAPES = {
    drawing.FillRects: Shape(attrgetter("rects"), fill=fill_rectangles),
    drawing.DrawRects: Shape(attrgetter("rects"), stroke=stroke_rectangles),
    drawing.FillPolygon: Shape(_polygon, fill=fill_shape),
    drawing.DrawLines: Shape(_lines, stroke=stroke_shape),
    drawing.FillEllipse: Shape(_ellipse, fill=fill_shape),
    drawing.DrawEllipse: Shape(_ellipse, stroke=stroke_shape),
    drawing.FillPie: Shape(_pie, fill=fill_shape),
    drawing.DrawPie: Shape(_pie, stroke=stroke_shape),
    drawing.DrawArc: Shape(lambda record: outline.arc(record.rect, record.start, record.sweep), stroke=stroke_shape),
    drawing.FillClosedCurve: Shape(
        lambda record: replace(_closed_curve(record), winding=record.winding), fill=fill_shape
    ),
    drawing.DrawClosedCurve: Shape(_closed_curve, stroke=stroke_shape),
    drawing.DrawCurve: Shape(_curve, stroke=stroke_shape),
    drawing.DrawBeziers: Shape(lambda record: beziers(record.points.coordinates), stroke=stroke_shape),
    fixed.FillPath: Shape(path_outline, fill=fill_shape, names=PATH),
    fixed.DrawPath: Shape(path_outline, stroke=stroke_shape, names=PATH),
    fixed.StrokeFillPath: Shape(path_outline, fill=fill_shape, stroke=stroke_shape, names=PATH),
    fixed.FillRegion: Shape(lambda region: region, fill=fill_region, names=("region", Region)),
}


def fill(record: Record, stage: Stage, named: Path | Region | None = None) -> Iterator[Drawn]:
    """The pixels that a filling record paints with its brush. ``named`` is the object that it names, if any."""
    shape = SHAPES[type(record)]
    return shape.fill(shape.figures(record if named is None else named), stage)


def stroke(record: Record, pen: Pen, stage: Stage, named: Path | None = None) -> Iterator[Drawn]:
    """The pixels that a drawing record paints with the brush of its pen, which is that of the stage."""
    shape, style = SHAPES[type(record)], PenStyle.of(pen)
    return shape.stroke(shape.figures(record if named is None else named), style, stage)


def clear(stage: Stage) -> Iterator[Span]:
    """Every pixel of the clip. ``Clear`` replaces them, alpha included, and ignores the transform."""
    return iter(stage.area)
