"""Line anchors: shapes that replace the ends of open figures.

The line is shortened to where its anchor begins, before any dashes are cut
from it.
"""

from functools import cache
from math import sqrt

from ..numeric import float32
from .constants import LineCap
from .outline import CLOSE, KIND, START, Outline, ellipse, polyline
from .paths import Path
from .penstyle import PenStyle
from .single import EPSILON, Matrix, PointF, add, divide, f32, sub
from .validation import cap_length

TALL, DIAGONAL = float32(sqrt(3)), 0.7071068286895752  # The latter is one step above the nearest single.
# The shape, whose y axis points along the line and away from it, and where the line ends within it.
SHAPES = {
    LineCap.SQUARE_ANCHOR: (
        polyline(
            ((-DIAGONAL, -DIAGONAL), (DIAGONAL, -DIAGONAL), (DIAGONAL, DIAGONAL), (-DIAGONAL, DIAGONAL)), closed=True
        ),
        0.0,
    ),
    LineCap.ROUND_ANCHOR: (ellipse((-1.0, -1.0, 2.0, 2.0)), 0.0),
    LineCap.DIAMOND_ANCHOR: (polyline(((0.0, 1.0), (-1.0, 0.0), (0.0, -1.0), (1.0, 0.0)), closed=True), 0.0),
    LineCap.ARROW_ANCHOR: (polyline(((0.0, 0.0), (-1.0, -TALL), (1.0, -TALL)), closed=True), 1.0),
}


@cache
def _depth(cap: int) -> float:
    shape = SHAPES[cap][0]
    return cap_length(Path.create(shape.points, shape.types))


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


def anchored(outline: Outline, pen: PenStyle, matrix: Matrix, least_size: float) -> tuple[Outline, Outline]:
    """The outline without the parts that anchors replace, and the anchors. Both are in the outline's space.

    An anchor is drawn as for a pen of at least ``least_size`` pixels.
    """
    thickness = min((pen.transform @ matrix if pen.transform.kind else matrix).axes())
    mirrored = sub(f32(pen.transform.m22 * pen.transform.m11), f32(pen.transform.m21 * pen.transform.m12)) < 0
    least = divide(least_size, thickness)
    size = max(pen.width, least)
    anchors = Outline(winding=True)
    points: list[PointF] = []
    types = bytearray()
    for part in outline.figures():
        figure = list(outline.points[part.first : part.last + 1])
        kinds = outline.types[part.first : part.last + 1]
        if not kinds[-1] & CLOSE:
            hidden = [False] * len(figure)
            ends = figure[0], figure[-1]
            for cap, end, order in (
                (pen.start_cap, ends[0], range(len(figure))),
                (pen.end_cap, ends[1], range(len(figure) - 1, -1, -1)),
            ):
                if cap not in SHAPES:
                    continue
                shape, base = SHAPES[cap]
                depth = _depth(cap)
                length = max(pen.width, divide(1.0, thickness))
                squared = f32(f32(f32(depth * length) * depth) * length)
                x, y = _shorten(figure, hidden, order, squared, divide(base, depth))
                x, y = -x, -y
                placed = tuple(
                    (
                        add(add(f32(f32(y * size) * u), f32(f32(x * size) * v)), end[0]),
                        add(add(f32(f32(-size * x) * u), f32(f32(y * size) * v)), end[1]),
                    )
                    for u, v in shape.points
                )
                anchors += Outline(placed[::-1] if mirrored else placed, shape.types)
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
    return Outline(tuple(points), bytes(types), outline.winding), anchors
