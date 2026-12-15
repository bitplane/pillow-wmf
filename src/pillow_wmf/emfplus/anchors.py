"""Anchors and custom caps: shapes that replace the ends of open figures.

The line is shortened to where its cap begins, before any dashes are cut
from it.
"""

from math import sqrt

from ..gdi import UnsupportedOperation
from ..geometry import charge_geometry_points
from .linecaps import ANCHORS, CapShape, placed, reversed_outline
from .outline import CLOSE, KIND, START, Outline
from .penstyle import PenStyle
from .scan import flattened
from .single import EPSILON, IDENTITY, Matrix, PointF, add, divide, f32, sub
from .widening import widen

WIDENED = 8  # About how many points a stroke has for each one of its path.


def _leave(centre: PointF, squared: float, outside: PointF, inside: PointF) -> PointF | None:
    """Where the line from ``outside`` to ``inside`` meets the circle around ``centre``."""
    across, down = sub(inside[0], outside[0]), sub(inside[1], outside[1])
    length = sqrt(add(f32(down * down), f32(across * across)))
    if not length >= EPSILON:
        return None
    scale = f32(1 / length)
    across, down = f32(across * scale), f32(down * scale)
    to_x, to_y = sub(centre[0], outside[0]), sub(centre[1], outside[1])
    apart = add(f32(to_y * to_y), f32(to_x * to_x))
    along = add(f32(to_y * down), f32(to_x * across))
    rest = squared - apart + along * along
    if not (along >= EPSILON or apart < squared) or not rest >= EPSILON:
        return None
    half = sqrt(rest)
    distance = along - half
    if not (squared <= apart and distance > EPSILON):
        distance = half + along
        if not distance > EPSILON:
            return None
    distance = f32(distance)
    return add(f32(distance * across), outside[0]), add(f32(distance * down), outside[1])


def _shorten(points: list[PointF], hidden: list[bool], order: range, squared: float, ratio: float) -> PointF:
    """Hide the part of a line within a cap, and return the direction from its end to where it leaves the cap."""
    end = points[order[0]]
    already = False
    beyond = None
    position = order[0]
    for index in order:
        x, y = points[index]
        across, down = sub(x, end[0]), sub(y, end[1])
        if squared < add(f32(across * across), f32(down * down)):
            beyond = points[index]
            break
        position = index
        already = hidden[index]
        hidden[index] = True
    if beyond is not None and not already:
        hidden[position] = False
    last = points[position]
    exit_ = (_leave(end, squared, beyond, last) if beyond is not None else None) or last
    across, down = sub(exit_[0], end[0]), sub(exit_[1], end[1])
    length = sqrt(across * across + down * down)
    direction = (divide(across, f32(length)), divide(down, f32(length))) if length >= EPSILON else (0.0, 0.0)
    part = sub(1, ratio)
    points[position] = tuple(add(f32(sub(a, b) * part), b) for a, b in zip(end, exit_, strict=True))
    return direction


class _Capper:
    """Puts the caps of a pen on figures. ``least_size`` is the least width in pixels for which it draws filled ones."""

    def __init__(self, pen: PenStyle, matrix: Matrix, least_size: float):
        self.pen = pen
        self.matrix = pen.transform @ matrix if pen.transform.kind else matrix
        thickness = min(self.matrix.axes())
        self.pixel = divide(1.0, thickness)
        self.least = divide(least_size, thickness)
        mirrored = sub(f32(pen.transform.m22 * pen.transform.m11), f32(pen.transform.m21 * pen.transform.m12)) < 0
        pen.caps.turned ^= mirrored
        self.shapes = [
            (ANCHORS[kind], mirrored) if kind in ANCHORS else (custom, pen.caps.turned)
            for kind, custom in ((pen.start_cap, pen.caps.start), (pen.end_cap, pen.caps.end))
        ]

    def _fill(self, shape: CapShape, outline: Outline, end: PointF, *line) -> Outline:
        depth = shape.fill_depth
        size = f32(shape.scale * self.pen.width)
        ratio = divide(shape.inset, depth) if abs(depth) >= EPSILON else 0.0
        x, y = _shorten(*line, _square(depth, self.pixel if size <= self.pixel else size), ratio)
        spot = tuple(f32(self.least * value) for value in shape.fill_spot)
        return placed(outline, end, (-x, -y), self.least if self.least > size else size, spot)

    def _stroke(self, shape: CapShape, outline: Outline, end: PointF, *line) -> Outline:
        size = f32(shape.scale * self.pen.width)
        if not size:
            return Outline()  # A pen without a width has no stroked caps.
        if size < 0:
            # A cap that a negative scale turns. GDI+ strokes points that it finds in memory then.
            raise UnsupportedOperation("Stroked caps of a negative size")
        depth = shape.stroke_depth if abs(shape.stroke_depth) >= EPSILON else 1.0
        x, y = _shorten(*line, _square(depth, size), divide(shape.inset, depth))
        spot = tuple(f32(size * value) for value in shape.stroke_spot)
        path = flattened(placed(outline, end, (-x, -y), size, spot), IDENTITY)
        charge_geometry_points(WIDENED * len(path.points))
        # GDI+ leaves out the miter limit. The pen's transform counts twice, as the matrix already has it.
        pen = PenStyle(size, self.pen.unit, self.pen.transform, shape.start_cap, shape.end_cap, join=shape.join)
        return widen(path, pen, self.matrix) or Outline()

    def caps(self, figure: list[PointF], hidden: list[bool]) -> list[Outline]:
        """The caps of an open figure, whose points are moved, or marked as hidden, where they are in the way."""
        ends = (figure[0], range(len(figure))), (figure[-1], range(len(figure) - 1, -1, -1))
        result = [Outline(), Outline()]
        for build, kind in (self._fill, "fill"), (self._stroke, "stroke"):
            for index, ((shape, turned), (end, order)) in enumerate(zip(self.shapes, ends, strict=True)):
                outline = getattr(shape, kind, None)
                if outline is not None and outline.points:
                    outline = reversed_outline(outline) if turned else outline
                    result[index] = build(shape, outline, end, figure, hidden, order)
        return result


def _square(depth: float, size: float) -> float:
    reach = f32(depth * size)
    return f32(reach * reach)


def capped(outline: Outline, pen: PenStyle, matrix: Matrix, least_size: float) -> tuple[Outline, Outline]:
    """The outline without the parts that caps replace, and the caps. Both are in the outline's space.

    A filled cap is drawn as for a pen of at least ``least_size`` pixels.
    """
    capper = _Capper(pen, matrix, least_size)
    cap_points: list[PointF] = []
    cap_types = bytearray()
    points: list[PointF] = []
    types = bytearray()
    for part in outline.figures():
        figure = list(outline.points[part.first : part.last + 1])
        kinds = outline.types[part.first : part.last + 1]
        if not kinds[-1] & CLOSE:
            hidden = [False] * len(figure)
            for cap in capper.caps(figure, hidden):
                if cap.points:
                    cap_points += cap.points
                    cap_types += bytes((cap.types[0] & ~KIND, *cap.types[1:]))
            starting = False
            kept = [], bytearray()
            for point, kind, gone in zip(figure, kinds, hidden, strict=True):
                starting |= gone and kind & KIND == START
                if not gone:
                    kept[0].append(point)
                    kept[1].append(kind & ~KIND if starting else kind)
                    starting = False
            figure, kinds = kept
        points += figure
        types += kinds
    caps = Outline(tuple(cap_points), bytes(cap_types), True)
    return Outline(tuple(points), bytes(types), outline.winding), caps
