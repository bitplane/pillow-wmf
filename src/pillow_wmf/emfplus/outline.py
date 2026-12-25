"""Figures of lines and Bezier curves in single precision, built and measured as GDI+ does.

An ``Outline`` holds the same points and types as a path object, so a path
from a file is one without conversion. The functions below build the other
shapes: rectangles, ellipses, arcs, pies and cardinal splines.
"""

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from functools import cached_property
from itertools import chain, starmap
from math import atan2, cos, isfinite, pi, sin

from ..geometry import extent, kept, stretch
from ..numeric import float32
from ..points import PointArray
from .constants import PathPointFlag, PathPointType
from .paths import Path
from .single import (
    EPSILON,
    TOLERANCE,
    Matrix,
    PointF,
    RectF,
    add,
    divide,
    f32,
    root,
    sixteenth,
    sub,
    truncate_int,
)

START, LINE, BEZIER = PathPointType.START, PathPointType.LINE, PathPointType.BEZIER
# Plain numbers, as it is slow to combine the flags of an enum with every point's type.
CLOSE, DASH = int(PathPointFlag.CLOSE), int(PathPointFlag.DASH_MODE)
KIND = 7

# Constants in the code are the nearest singles; the last one is computed.
HALF, TURN, QUARTER, EIGHTH = float32(pi), float32(2 * pi), float32(pi / 2), float32(pi / 4)
DEGREE = float32(pi / 180)
CURVE = divide(f32(sub(root(2.0), 1) * 4), 3.0)  # The handles of a quarter circle.


@dataclass(frozen=True)
class Figure:
    """The points ``first`` to ``last`` of an outline, inclusive."""

    first: int
    last: int
    closed: bool


@dataclass(frozen=True)
class Outline:
    """The points of a path, all of them singles as in GDI+, and their types."""

    points: Sequence[PointF] = ()
    types: bytes = b""
    winding: bool = False

    @cached_property
    def curved(self) -> bool:
        return any(value & KIND == BEZIER for value in self.types)

    def transformed(self, matrix: Matrix) -> "Outline":
        if not matrix.kind:
            return self
        return Outline(kept(starmap(matrix.mapper(), self.points), "f"), self.types, self.winding)

    def figures(self) -> Iterator[Figure]:
        """Split at the start points, as everything but the validation of a path does."""
        types, first = self.types, 0
        starts = (index for index in range(1, len(types)) if types[index] & KIND == START)
        for after in chain(starts, (len(types),) if types else ()):
            last = after - 1
            yield Figure(first, last, last > first and bool(types[last] & CLOSE))
            first = after

    def figure(self, part: Figure) -> "Outline":
        return Outline(stretch(self.points, part.first, part.last + 1), self.types[part.first : part.last + 1])

    def __add__(self, other: "Outline") -> "Outline":
        """Both, with the fill mode of this one."""
        if not other.points:
            return self
        return Outline(self.points + other.points, self.types + other.types, self.winding)


def path_outline(path: Path) -> Outline:
    return Outline(path.points.coordinates, path.types.values, path.winding)


class Builder:
    """Collects figures. Adding points to an open figure connects them with a line."""

    def __init__(self):
        self.points: list[PointF] = []
        self.types = bytearray()
        self.open = False

    def _add(self, points: list[PointF], kind: int) -> None:
        first = START
        if self.open and self.points:
            x, y = self.points[-1]
            if abs(sub(points[0][0], x)) < EPSILON and abs(sub(points[0][1], y)) < EPSILON:
                points = points[1:]
                first = kind
            else:
                first = LINE
        if points:
            self.points += points
            self.types += bytes((first, *(kind,) * (len(points) - 1)))
        self.open = True

    def lines(self, points: Iterable[PointF]) -> None:
        self._add(list(points), LINE)

    def beziers(self, points: Iterable[PointF]) -> None:
        self._add(list(points), BEZIER)

    def close(self) -> None:
        if self.open and self.types:
            self.types[-1] |= CLOSE
        self.open = False

    def outline(self, *, winding: bool = False) -> Outline:
        return Outline(tuple(self.points), bytes(self.types), winding)


def _joined(count: int, kind: int) -> bytearray:
    """The types of one open figure."""
    return bytearray((START,)) + bytes((kind,)) * (count - 1)


def polyline(points: Iterable[PointF], *, closed: bool = False, winding: bool = False) -> Outline:
    points = points if isinstance(points, PointArray) else tuple(points)
    types = _joined(len(points), LINE) if points else bytearray()
    if closed and types:
        types[-1] |= CLOSE
    return Outline(points, bytes(types), winding)


def rectangle(rect: RectF, *, closed: bool = True) -> Outline:
    x, y, width, height = rect
    right, bottom = add(x, width), add(y, height)
    return polyline(((x, y), (right, y), (right, bottom), (x, bottom)), closed=closed)


def beziers(points: Iterable[PointF]) -> Outline:
    """Joined curves. GDI+ draws nothing unless the points are complete."""
    points = points if isinstance(points, PointArray) else tuple(points)
    if len(points) < 4 or len(points) % 3 != 1:
        return Outline()
    return Outline(points, bytes(_joined(len(points), BEZIER)))


def ellipse(rect: RectF) -> Outline:
    x, y, width, height = rect
    across, down = f32(width * 0.5), f32(height * 0.5)
    quarter = ((1.0, 0.0), (1.0, CURVE), (CURVE, 1.0), (0.0, 1.0), (-CURVE, 1.0), (-1.0, CURVE))
    unit = (*quarter, *((-u, -v) for u, v in quarter), quarter[0])
    left, top = add(x, across), add(y, down)
    points = tuple((add(f32(across * u), left), add(f32(down * v), top)) for u, v in unit)
    return Outline(points, bytes((START, *(BEZIER,) * 11, BEZIER | CLOSE)))


def _ellipse_angle(degrees: float, width: float, height: float) -> float:
    """The parameter of the ellipse, in radians, where a ray at an angle leaves it."""
    angle = degrees
    size = abs(angle)
    if size:
        size = sub(size, f32(float(truncate_int(divide(size, 360.0))) * 360))
        angle = sub(360, size) if angle < 0 and size > 0 else size
    if not 0 <= angle <= 360:
        angle = 0.0
    if width == height:
        return f32(angle * pi / 180)
    quadrant = 1 if angle <= 90 else 2 if angle <= 180 else 3 if angle <= 270 else 4
    angle = (angle, sub(180, angle), sub(angle, 180), sub(360, angle))[quadrant - 1]
    radians = f32(angle * pi / 180)
    radians = f32(atan2(sin(radians) * width, cos(radians) * height))
    return (radians, sub(HALF, radians), add(radians, HALF), sub(TURN, radians))[quadrant - 1]


def arc_points(rect: RectF, start: float, sweep: float) -> list[PointF] | None:
    """An elliptical arc as at most four curves, or None for a rectangle without area."""
    x, y, width, height = rect
    if not (width > EPSILON and height > EPSILON):
        return None
    if sweep == 0 or not isfinite(width + height):
        return []
    forward = sweep > 0
    # Read before the start, because the sum is rounded in degrees.
    end = _ellipse_angle(add(start, sweep), width, height)
    angle = _ellipse_angle(start, width, height)
    if abs(sweep) >= 360:
        left = TURN
    else:
        left = sub(end, angle) if forward else sub(angle, end)
        if left < 0:
            left = add(left, TURN)
    count = min(max(int(left / (pi / 2)) + (left > int(left / (pi / 2)) * (pi / 2)), 1), 4)
    across, down = f32(width * 0.5), f32(height * 0.5)
    centre_x = add(add(across, x), f32(add(down, y) * 0.0))
    centre_y = add(f32(add(across, x) * 0.0), add(down, y))
    points: list[PointF] = []
    for remaining in reversed(range(count)):
        half = EIGHTH if left > pi / 2 else f32(left * 0.5)
        cosine, sine = f32(cos(half)), f32(sin(half))
        control_x = divide(sub(4, cosine), 3.0)
        control_y = divide(f32(sub(3, cosine) * sine), add(f32(cosine * 3), 3))
        first, control = (-sine, -control_y) if forward else (sine, control_y)
        unit = (cosine, first), (control_x, control), (control_x, -control), (cosine, -first)
        middle = f32((1 if forward else -1) * half)
        # Through degrees and back.
        turn = f32(f32(f32(add(middle, angle) * 180) / pi) * DEGREE)
        cosine, sine = f32(cos(turn)), f32(sin(turn))
        matrix = Matrix(
            add(f32(sine * 0.0), f32(cosine * across)),
            add(f32(down * sine), f32(0.0 * cosine)),
            sub(f32(0.0 * cosine), f32(sine * across)),
            sub(f32(down * cosine), f32(0.0 * sine)),
            centre_x,
            centre_y,
        )
        points += matrix.transform(unit[: 3 if remaining else 4])
        angle = add(angle, (QUARTER if forward else -QUARTER))
        left = sub(left, QUARTER)
    return points


def _add_arc(builder: Builder, rect: RectF, start: float, sweep: float) -> None:
    whole = sweep >= 360 or sweep <= -360
    points = arc_points(rect, start, sweep)
    if points:
        builder.beziers(points)
        if whole:
            builder.close()


def arc(rect: RectF, start: float, sweep: float) -> Outline:
    builder = Builder()
    _add_arc(builder, rect, start, sweep)
    return builder.outline()


def pie(rect: RectF, start: float, sweep: float) -> Outline:
    """An arc joined to the centre. Like GDI+, nothing for a rectangle without area."""
    x, y, width, height = rect
    if not (width > EPSILON and height > EPSILON):
        return Outline()
    builder = Builder()
    builder.lines(((add(f32(width * 0.5), x), add(f32(height * 0.5), y)),))
    _add_arc(builder, rect, start, sweep)
    builder.close()
    return builder.outline()


def spline(points: Sequence[PointF], tension: float, offset: int, segments: int, *, closed: bool) -> Outline:
    """Segments of a cardinal spline as Bezier curves.

    A curve with as many segments as points is cyclic. Otherwise the end
    points stand in for their missing neighbours, which ``offset`` and
    ``segments`` do not cut off.
    """
    count = len(points)
    if closed:
        if count < 3:
            return Outline()
    elif count < 2 or not 0 <= offset < count or not 0 < segments < count - offset:
        return Outline()
    weight = divide(tension, 3.0)

    def controls():
        yield points[offset]
        for index in range(offset, offset + segments):
            around = range(index - 1, index + 3)
            if segments == count:
                before, first, second, after = (points[neighbour % count] for neighbour in around)
            else:
                before, first, second, after = (points[min(max(neighbour, 0), count - 1)] for neighbour in around)
            yield tuple(
                add(sub(b, f32(weight * a)), f32(weight * c)) for a, b, c in zip(before, first, second, strict=True)
            )
            yield tuple(
                sub(add(f32(weight * b), c), f32(weight * d)) for b, c, d in zip(first, second, after, strict=True)
            )
            yield second

    types = _joined(3 * segments + 1, BEZIER)
    if closed:
        types[-1] |= CLOSE
    return Outline(kept(controls(), "f"), bytes(types))


def bounds(points: Sequence[PointF], matrix: Matrix) -> RectF:
    """The box of the points, transformed as a box. Sizes within the tolerance are zero."""
    if len(points) < 2:
        return 0.0, 0.0, 0.0, 0.0
    left, top, right, bottom = extent(points)
    width, height = sub(right, left), sub(bottom, top)
    if width < TOLERANCE and height < TOLERANCE:
        return 0.0, 0.0, 0.0, 0.0
    return transformed_box(left, top, add(left, width), add(top, height), matrix)


def transformed_box(left: float, top: float, right: float, bottom: float, matrix: Matrix) -> RectF:
    corners = (left, top), (right, bottom)
    if not matrix.simple:
        corners += (left, bottom), (right, top)
    xs, ys = zip(*matrix.transform(corners), strict=True)
    left, top = min(xs), min(ys)
    width, height = sub(max(xs), left), sub(max(ys), top)
    return left, top, 0.0 if width <= TOLERANCE else width, 0.0 if height <= TOLERANCE else height


def upright_rectangle(points: tuple[PointF, ...], matrix: Matrix) -> bool:
    """Whether four points, or five with the first one repeated, are an upright rectangle on the device."""
    if len(points) not in (4, 5):
        return False
    a, b, c, d, *rest = ((sixteenth(x), sixteenth(y)) for x, y in matrix.transform(points))
    if rest and rest != [a]:
        return False
    if a[1] == b[1]:
        return c[1] == d[1] and a[0] == d[0] and b[0] == c[0]
    return a[0] == b[0] and c[0] == d[0] and a[1] == d[1] and b[1] == c[1]
