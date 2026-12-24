"""Dash patterns, cut from flattened outlines in GDI+'s way."""

from array import array
from collections.abc import Callable, Iterator, Sequence
from itertools import chain, islice
from math import ceil, isfinite, sqrt

from ..budget import charge_geometry_points, hold_memory
from ..geometry import kept, stretch
from ..limits import DASH_POINT_BYTES
from ..numeric import float32
from ..points import PointArray
from .constants import DashCap
from .outline import DASH, LINE, Outline
from .penstyle import PenStyle
from .single import EPSILON, Matrix, PointF, add, device_length, divide, f32, root, sub, truncate_int

LEAST_DASH = float32(0.001)  # Of the pen width, for a dash that its caps would consume.


def _remainder(value: float, period: float) -> float:
    rest = abs(value)
    if not rest:
        return 0.0
    rest = sub(rest, f32(float(truncate_int(divide(rest, period))) * period))
    return sub(period, rest) if value < 0 and rest > 0 else rest


def _lengths(points: Sequence[PointF]) -> Sequence[float] | None:
    """The length of the line to each point, the first one from the last, or None without any."""
    if len(points) < 2 or all(point == points[0] for point in points):
        return None
    result = array("f")
    before = next(point for point in reversed(points) if point != points[0])
    for x, y in points:
        across, down = sub(x, before[0]), sub(y, before[1])
        squared = add(f32(down * down), f32(across * across))
        result.append(root(squared) if squared > 0 else squared)
        before = x, y
    return result


def _distance(first: PointF, second: PointF) -> float:
    across, down = sub(first[0], second[0]), sub(first[1], second[1])
    length = sqrt(across * across + down * down)
    return f32(length) if length >= EPSILON else 0.0


class _Pattern:
    """Walks the dash lengths in a circle. Even positions are drawn."""

    def __init__(self, lengths: list[float], offset: float):
        self.lengths = lengths
        period = 0.0
        for length in lengths:
            period = add(period, length)
        left = _remainder(offset, period)
        self.index = 0
        while self.index < len(lengths) and not left < lengths[self.index]:
            left = sub(left, lengths[self.index])
            self.index += 1
        if self.index < len(lengths):
            left = sub(lengths[self.index], left)
        self.left = left
        self.following = 0.0
        self._look_ahead()

    def _next(self) -> float:
        self.index += 1
        if self.index >= len(self.lengths):
            self.index = 0
        return self.lengths[self.index]

    def _look_ahead(self) -> None:
        self.drawn = not self.index & 1
        self.following = self._next()
        if self.following == 0 and self.drawn and self.index == len(self.lengths) - 1:
            # The gap that pads an odd pattern joins the last dash to the first.
            self.left = add(self.left, self._next())
            self.following = self._next()

    def advance(self) -> None:
        self.left = self.following
        self._look_ahead()


def _cut(points: Sequence[PointF], closed: bool, lengths: Sequence[float], pattern: _Pattern) -> Iterator[list[PointF]]:
    count = len(points)
    if closed and points[0] == points[-1]:
        count -= 1
    index = 0 if closed else 1
    x, y = points[count - 1] if closed else points[0]
    length = _distance(points[0], points[count - 1]) if closed else lengths[1]
    dash: list[PointF] = []
    while index < count:
        to_x, to_y = points[index]
        at_vertex = length < pattern.left
        if at_vertex:
            pattern.left = sub(pattern.left, length)
            index += 1
            length = lengths[index % count]
        else:
            part = divide(pattern.left, length)
            length = sub(length, pattern.left)
            to_x = add(f32(sub(to_x, x) * part), x)
            to_y = add(f32(sub(to_y, y) * part), y)
        if pattern.drawn:
            if abs(sub(x, to_x)) >= EPSILON or abs(sub(y, to_y)) >= EPSILON:
                if not dash:
                    dash.append((x, y))
                dash.append((to_x, to_y))
            elif at_vertex and dash:
                yield dash
                dash = []
        if not at_vertex:
            if dash:
                yield dash
                dash = []
            pattern.advance()
        x, y = to_x, to_y
    if dash:
        yield dash


def _near(first: PointF, second: PointF, squared: float) -> bool:
    across, down = sub(first[0], second[0]), sub(first[1], second[1])
    return add(f32(across * across), f32(down * down)) < squared


type Keep = Callable[[list[PointF]], bool]


def dashed(
    outline: Outline,
    pen: PenStyle,
    matrix: Matrix,
    dpi: float,
    *,
    inset: bool = False,
    caps: bool = True,
    keep: Keep = lambda dash: True,
) -> Outline | None:
    """The dashes of an outline without curves, as open figures in the space of the outline.

    Their ends are marked as dash ends, except where the stroke really begins
    or ends. ``caps`` leaves room for the dash caps within the dashes.
    ``keep`` drops dashes that cannot show. None stands for an outline that
    GDI+ cannot dash, and whose every dash is empty.
    """
    if not pen.dashes:
        return None
    least = 4.0 if inset else 1.0
    width = pen.width
    if pen.world:
        major = matrix.axes()[0]
        unit = divide(least, major) if f32(major * width) < least else width
    else:
        width = device_length(width, pen.unit, dpi)
        unit = max(width, least)
    if inset:
        unit = f32(unit * 0.5)
    inverse = matrix.inverse()
    if inverse is None:
        return None
    lengths = [f32(unit * dash) for dash in pen.dashes]
    if len(lengths) & 1:
        lengths.append(0.0)
    period = 0.0
    for length in lengths:
        period = add(period, length)
    cap = f32(f32(unit * 0.5) * 2) if caps and pen.dash_cap in (DashCap.ROUND, DashCap.TRIANGLE) else 0.0
    if cap > 0:
        shortest = f32(unit * LEAST_DASH)
        lengths = [
            add(length, cap) if index & 1 else max(sub(length, cap), shortest) for index, length in enumerate(lengths)
        ]
    placed = outline.transformed(matrix)
    if pen.world:
        placed = placed.transformed(inverse)
    points = array("f")
    types = bytearray()
    drawn = False
    for part in placed.figures():
        figure = stretch(placed.points, part.first, part.last + 1)
        sides = _lengths(figure)
        if sides is None:
            continue
        total = 0.0
        for side in islice(sides, 1, None):
            total = add(total, side)
        offset = f32(width * pen.dash_offset)
        if part.closed:
            total = add(total, sides[0])
            offset = sub(offset, cap)
        expected = divide(f32(len(lengths) * total), period)
        if not expected < 2**31 or not isfinite(offset) or not isfinite(period):
            # GDI+ soon exceeds the space that it reserved, unless it makes no progress at all.
            return None
        reserved = 2 * (ceil(expected) + len(placed.points))
        charge_geometry_points(reserved * (4 if caps else 1))  # About what widening makes of them.
        first = last = None
        for dash in _cut(figure, part.closed, sides, _Pattern(lengths, offset)):
            reserved -= len(dash)
            if reserved < 0:
                return None
            shown = keep(dash)
            if first is None:
                first = dash[0], len(types) if shown else None
            last = dash[-1], len(types) + len(dash) - 1 if shown else None
            if shown:
                points.extend(chain.from_iterable(dash))
                types += bytes((DASH, *(LINE | DASH,) * (len(dash) - 1)))
        hold_memory(DASH_POINT_BYTES * len(types))
        if first is None:
            continue
        drawn = True
        if not part.closed:
            squared = f32(f32(width * width) * 0.25)
            for (end, position), vertex in (last, figure[-1]), (first, figure[0]):
                if position is not None and _near(vertex, end, squared):
                    types[position] &= ~DASH
    if not drawn:
        return None
    result = Outline(kept(PointArray.of(points), "f"), bytes(types), outline.winding)
    return result if pen.world else result.transformed(inverse)
