"""Fills and strokes of the EMF+ shape records, as GDI+ draws them on a bitmap.

``fill`` and ``stroke`` take one drawing record and return the pixels that it
covers, as spans in painting order. The caller chooses the objects that the
record names, and paints the spans, which are within the stage's clip already.
Nothing here depends on a colour except whether a pen is an opaque solid one,
because GDI+ then draws thin lines in another way.

That is without anti-aliasing. A stage with a ``grid`` has it: the spans then
tell how much of their pixels is covered, as a fourth item.

Spans of one record overlap only where GDI+ paints twice, as for overlapping
rectangles, so a translucent colour blends once for each span. All geometry
but that of rectangles is done when a function returns, errors included; the
pixels are found as the spans are read.
"""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace

from ..geometry import Polygon, bounded_geometry, charge_geometry_points
from ..numeric import float32
from . import drawing, fixed, hairline, outline
from .anchors import capped
from .antialias import Coverage, Grid, coverage
from .areas import KEEPS, Area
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
from .scan import Clip, Rows, Span, ceiling, flattened, polygons
from .scan import fill as whole_pixels
from .single import EPSILON, IDENTITY, Matrix, PointF, RectF, add, device_length, f32, floor_int, sub
from .widening import widen

DISPLAY_DPI = 96.0  # Of the reference. Files for a much finer device get smaller anchors.
LIMIT = 2.0**30  # GDI+ draws nothing that reaches further, in pixels.
# What GDI+ adds to the bounds of drawn rectangles.
RECTANGLE_MARGIN = float32(1.001)

type Drawn = Span | Coverage


@dataclass(frozen=True)
class Stage:
    """Where a record draws.

    ``matrix`` takes the record's coordinates to pixels. Under the half-pixel
    offset modes it includes the translation by -0.5. ``clip`` is the box of
    the clip within the target, and ``region`` the clip itself if it is not all
    of that box. ``dpi`` is the horizontal resolution, which pens in physical
    units use on both axes. Only the bounds of drawn rectangles also depend on
    the vertical one, ``dpi_y``.

    ``grid`` turns anti-aliasing on; see ``antialias.grid_of``.

    ``ink`` is the brush if it is not a solid one. It learns of each shape
    before that shape's spans.
    """

    matrix: Matrix
    clip: Clip
    dpi: float = 96.0
    region: Area | None = None
    grid: Grid | None = None
    dpi_y: float = 0.0
    ink: Ink | None = None

    def visible(self, spans: Iterator[Drawn]) -> Iterator[Drawn]:
        """The parts of spans within the box that are also in the region."""
        return spans if self.region is None else self.region.clip(spans)


FILLS = (
    drawing.FillRects,
    drawing.FillPolygon,
    drawing.FillEllipse,
    drawing.FillPie,
    drawing.FillClosedCurve,
    fixed.FillPath,
    fixed.FillRegion,
)
STROKES = (
    drawing.DrawRects,
    drawing.DrawLines,
    drawing.DrawEllipse,
    drawing.DrawPie,
    drawing.DrawArc,
    drawing.DrawClosedCurve,
    drawing.DrawCurve,
    drawing.DrawBeziers,
    fixed.DrawPath,
)


def shape(record: Record) -> Outline:
    """The figures of any shape record but those with a path object or a list of rectangles.

    An empty outline stands for parameters that GDI+ refuses.
    """
    match record:
        case drawing.FillEllipse() | drawing.DrawEllipse():
            return outline.ellipse(record.rect)
        case drawing.FillPie() | drawing.DrawPie():
            return outline.pie(record.rect, record.start, record.sweep)
        case drawing.DrawArc():
            return outline.arc(record.rect, record.start, record.sweep)
    points = record.points.coordinates
    count = len(points)
    match record:
        case drawing.FillPolygon():
            return polyline(points, winding=record.winding)
        case drawing.DrawLines():
            # GDI+ makes this path for the winding rule, which shows where an inset pen is cut off.
            return polyline(points, closed=record.closed, winding=True) if count > 1 else Outline()
        case drawing.DrawBeziers():
            return beziers(points)
        case drawing.FillClosedCurve():
            return replace(spline(points, record.tension, 0, count, closed=True), winding=record.winding)
        case drawing.DrawClosedCurve():
            return spline(points, record.tension, 0, count, closed=True)
        case drawing.DrawCurve():
            return spline(points, record.tension, record.offset, record.segments, closed=False)
    raise TypeError(f"{type(record).__name__} has no shape")


def _within(box: RectF) -> bool:
    x, y, width, height = box
    return -LIMIT <= x <= LIMIT and -LIMIT <= y <= LIMIT and 0 <= width <= LIMIT and 0 <= height <= LIMIT


def _visible(box: RectF, stage: Stage) -> bool:
    """Whether GDI+ draws something with these bounds at all."""
    x, y, width, height = box
    if width < EPSILON or height < EPSILON or not _within(box):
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
    x, y, width, height = box
    left, top = floor_int(x), floor_int(y)
    right, bottom = 1 - floor_int(-add(x, width)), 1 - floor_int(-add(y, height))
    if stage.region is not None:
        return stage.region.encloses((left, top, right, bottom))
    clip = stage.clip
    return clip[0] <= left and clip[1] <= top and right <= clip[2] and bottom <= clip[3]


def _fill_figures(figures: list[Polygon], winding: bool, stage: Stage) -> Iterator[Drawn]:
    if stage.grid is None:
        return stage.visible(whole_pixels(figures, winding, stage.clip))
    numbered = stage.ink is not None and stage.ink.numbered
    return stage.visible(coverage(figures, winding, stage.clip, stage.grid, numbered=numbered))


def _fill_outline(outline: Outline, matrix: Matrix, stage: Stage) -> Iterator[Drawn]:
    figures = [vertices for vertices, _ in polygons(outline, matrix, stage.clip)]
    return _fill_figures(figures, outline.winding, stage)


def _fill_path(outline: Outline, box: RectF, stage: Stage) -> Iterator[Drawn]:
    """Fill an outline with these bounds on the device, as GDI+ fills a path with a brush."""
    matrix = stage.matrix
    if stage.ink is not None and (scaled := stage.ink.begin(box, path=True)) is not None:
        scale, matrix = scaled
        outline = outline.transformed(scale)
    return _fill_outline(outline, matrix, stage)


def _pixels(corners: tuple[PointF, PointF], stage: Stage) -> Iterator[Span]:
    """The pixels of an upright rectangle. GDI+ rounds its edges coarser than those of an outline."""
    (x1, y1), (x2, y2) = stage.matrix.transform(corners)
    left, top, right, bottom = stage.clip
    start, end = max(ceiling(min(x1, x2)), left), min(ceiling(max(x1, x2)), right)
    if start < end:
        for y in range(max(ceiling(min(y1, y2)), top), min(ceiling(max(y1, y2)), bottom)):
            yield y, start, end


def fill_rectangles(rects: Iterable[RectF], stage: Stage) -> Iterator[Drawn]:
    boxes = [(x, y, width, height) for x, y, width, height in rects if x <= add(x, width) and y <= add(y, height)]
    if not boxes:
        return
    area = transformed_box(
        min(x for x, _, _, _ in boxes),
        min(y for _, y, _, _ in boxes),
        max(add(x, width) for x, _, width, _ in boxes),
        max(add(y, height) for _, y, _, height in boxes),
        stage.matrix,
    )
    if stage.matrix.simple and stage.grid is None:
        if _within(area):
            if stage.ink is not None:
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
    if pen.dashed or pen.anchored or inset or stage.ink is not None:
        return None
    reach = pen.reach(stage.matrix, stage.dpi, 3)
    if not reach < LIMIT:
        return None
    grown = int(reach) + 2
    left, top, right, bottom = stage.clip
    return left - grown, top - grown, right + grown, bottom + grown


def _widened(figures: Outline, pen: PenStyle, stage: Stage, *, inset: bool = False) -> Outline | None:
    """The area of a wide stroke on the device, or None where GDI+ fails and draws nothing."""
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
        area = widen(line, pen, matrix, inset=inset) if line.points else Outline(winding=True)
        if area is None:
            return None
        caps = area + caps
    return caps.transformed(matrix)


def _inner_pixels(figures: Outline, area: Outline, stage: Stage) -> list[Polygon]:
    """The pixels of a wide stroke inside its figures, as outlines in sixteenths.

    They depend on all pixels of the stroke, also on those outside the clip, which
    therefore count as generated geometry.
    """
    matrix, clip = stage.matrix, stage.clip
    inside = [vertices for vertices, _ in polygons(figures, matrix)]
    stroked = [vertices for vertices, _ in polygons(area, IDENTITY)]
    if not inside or not stroked:
        return []
    xs, ys = zip(*(point for vertices in inside for point in vertices), strict=True)
    box = min(xs) >> 4, min(ys) >> 4, (max(xs) >> 4) + 1, (max(ys) >> 4) + 1
    visible = max(min(box[3], clip[3]) - max(box[1], clip[1]), 0)
    charge_geometry_points(8 * (box[3] - box[1] - visible))  # About what a row takes.
    rows = Rows(whole_pixels(inside, figures.winding, box))
    outlines = pixel_outlines(rows.intersection(whole_pixels(stroked, area.winding, box)))
    return [[(16 * x, 16 * y) for x, y in outline] for outline in outlines]


def _inset(figures: Outline, pen: PenStyle, stage: Stage) -> Iterable[Drawn]:
    """An inset pen draws the inner half of twice its width, but only along closed figures."""
    centered = replace(pen, inset=False, centered=True)
    doubled = replace(centered, width=f32(pen.width * 2))
    # All parts are one path for the winding rule, so that those which turn in opposite ways can cancel out.
    parts: list[Polygon] = []
    for part in figures.figures():
        area = _widened(figures.figure(part), doubled if part.closed else centered, stage, inset=part.closed)
        if area is None:
            return ()
        if part.closed:
            parts += _inner_pixels(figures, area, stage)
        else:
            parts += [vertices for vertices, _ in polygons(area, IDENTITY, stage.clip)]
    if stage.ink is not None:
        stage.ink.begin(bounds([(f32(x) / 16, f32(y) / 16) for part in parts for x, y in part], IDENTITY))
    return _fill_figures(parts, True, stage)


def _wide(figures: Outline, pen: PenStyle, stage: Stage) -> Iterable[Drawn]:
    if pen.inset:
        return _inset(figures, pen, stage)
    area = _widened(figures, pen, stage)
    if area is None:
        return ()
    if stage.ink is not None:
        stage.ink.begin(bounds(area.points, IDENTITY))
    return _fill_outline(area, IDENTITY, stage)


def _stroke(figures: Outline, pen: PenStyle, stage: Stage, box: RectF, *, opaque: bool) -> Iterable[Drawn]:
    """The spans of one figure. ``box`` is the bounds that GDI+ has found for the whole record."""
    matrix, clip = stage.matrix, stage.clip
    walked = opaque and stage.grid is None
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
        return hairline.lines(dashes, matrix, clip, stage.region, cut=cut, joined=False)
    if walked and not figures.curved:
        return hairline.lines(figures, matrix, clip, stage.region, cut=not _enclosed(box, stage))
    if stage.ink is not None:
        stage.ink.begin(box)
    return _fill_figures(hairline.outlines(figures, matrix, clip), True, stage)


def stroke_shape(figures: Outline, pen: PenStyle, stage: Stage, *, opaque: bool) -> Iterator[Drawn]:
    """Stroke an outline with a pen whose brush is one solid, ``opaque`` colour or anything else."""
    count = len(figures.points)
    box = _grown(bounds(figures.points, stage.matrix), pen.reach(stage.matrix, stage.dpi, count))
    if not count or not _visible(box, stage):
        return iter(())
    with bounded_geometry():
        return iter(_stroke(figures, pen, stage, box, opaque=opaque))


def stroke_rectangles(rects: Iterable[RectF], pen: PenStyle, stage: Stage, *, opaque: bool) -> Iterator[Drawn]:
    rects = tuple(rects)
    if not rects:
        return
    edge = pen.width if pen.world else 0.0
    x, y, width, height = transformed_box(
        sub(min(x for x, _, _, _ in rects), edge),
        sub(min(y for _, y, _, _ in rects), edge),
        add(max(add(x, width) for x, _, width, _ in rects), edge),
        add(max(add(y, height) for _, y, _, height in rects), edge),
        stage.matrix,
    )
    edge = 0.0 if pen.world else device_length(pen.width, pen.unit, max(stage.dpi, stage.dpi_y))
    x, y, width, height = sub(x, edge), sub(y, edge), add(add(width, edge), edge), add(add(height, edge), edge)
    edge = RECTANGLE_MARGIN
    box = sub(x, edge), sub(y, edge), add(width, 2 * edge), add(height, 2 * edge)
    if not _visible(box, stage):
        return
    for rect in rects:
        if rect[2] > EPSILON and rect[3] > EPSILON:
            with bounded_geometry():
                spans = _stroke(rectangle(rect), pen, stage, box, opaque=opaque)
            yield from spans


def fill_region(region: Region, stage: Stage) -> Iterator[Drawn]:
    """The pixels of a region, whole ones even with anti-aliasing."""
    root = region.nodes[0]
    if not root.leaf and root.type not in KEEPS and not any((stage.region or Area(stage.clip)).runs(0, 0, 1)):
        # GDI+ measures a tree with such a root as if it were empty, and draws nothing if that box is
        # clipped. The box reaches a pixel further than it should, which is the first one of the target.
        return iter(())
    if root.type == RegionNodeType.RECT:
        x, y, width, height = root.value
        box = transformed_box(x, y, add(x, width), add(y, height), stage.matrix)
    elif root.type == RegionNodeType.PATH:
        box = bounds(path_outline(root.value).points, stage.matrix)
    else:
        box = 0.0, 0.0, 0.0, 0.0  # GDI+ measures the pixels of the others, which are always within its limits.
    if not _within(box):
        return iter(())
    with bounded_geometry():
        try:
            area = region_area(region, stage.matrix, stage.clip) & Area(stage.clip)
        except UnknownNode:
            return iter(())
    if stage.ink is not None:
        stage.ink.begin(box, whole=True)
    if stage.grid is None:
        return stage.visible(iter(area))
    return stage.visible((*span, stage.grid.full) for span in area)


def fill(record: Record, stage: Stage, path: Path | None = None, region: Region | None = None) -> Iterator[Drawn]:
    """The pixels that a filling record paints with its brush. ``path`` or ``region`` is the object that it names."""
    match record:
        case fixed.FillRegion():
            return fill_region(region, stage)
        case fixed.FillPath() | fixed.StrokeFillPath():
            return fill_shape(path_outline(path), stage)
        case drawing.FillRects():
            return fill_rectangles(record.rects, stage)
    return fill_shape(shape(record), stage)


def stroke(record: Record, pen: Pen, stage: Stage, *, opaque: bool, path: Path | None = None) -> Iterator[Drawn]:
    """The pixels that a drawing record paints with the brush of its pen.

    ``opaque`` tells whether that brush is a solid colour with an alpha of 255,
    which makes no difference with anti-aliasing.
    """
    style = PenStyle.of(pen)
    match record:
        case fixed.DrawPath() | fixed.StrokeFillPath():
            return stroke_shape(path_outline(path), style, stage, opaque=opaque)
        case drawing.DrawRects():
            return stroke_rectangles(record.rects, style, stage, opaque=opaque)
    return stroke_shape(shape(record), style, stage, opaque=opaque)


def clear(stage: Stage) -> Iterator[Span]:
    """Every pixel of the clip. ``Clear`` replaces them, alpha included, and ignores the transform."""
    return iter(stage.region or Area(stage.clip))
