"""Native path widening: the exact outlines WidenPath builds.

Each figure is walked line by line. A Bézier is flattened as it is walked:
its first piece takes the curve's start tangent and its last piece the end
tangent as the direction that chooses pen vectors, and the joints between
its pieces are always round. Every other joint uses the pen's own join.

Two point lists grow on either side of the figure. Each line contributes a
vector on its left (``+``) and right (``-``) side: the pen perpendicular, or,
for round joins and caps of a pen with round joins and round or square caps,
the rounded pen vertex the line's direction selects (its draw vertex). A
closed figure becomes its left side and its reversed right side; an open one
becomes a single outline, its start cap first and its right side reversed
last. Round joins and caps walk pen vertices between draw vertices, moved one
unit toward the vertex when the joint lies on a whole pixel.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from itertools import chain
from math import frexp, ldexp, sqrt

from .budget import charge_geometry_points
from .geometry import Box, Point, StrokeSegment, flatten_cubic, sides
from .numeric import float32, round_away
from .stroke import turns_left
from .widen import (
    CAP_FLAT,
    CAP_ROUND,
    CAP_SQUARE,
    JOIN_BEVEL,
    JOIN_ROUND,
    PenShape,
    miter_in_limit,
    pen_record,
    square_vector,
    world_vector,
)

# Joints, caps and dashed figures count as generated geometry only past these sizes,
# which a large pen or a style that never advances soon reaches.
ORDINARY_JOINT_POINTS = 64  # Also of a cap.
ORDINARY_DASH_STEPS = 1024
# The outline of a longer figure is given away in pieces if it is only to be filled.
PIECE_POINTS = 4096
# A figure as WidenPath reads it: start point, commands (a line's end point,
# or a Bézier's three control points) and whether it is closed.
Figure = tuple[Point, tuple, bool]


def _round8_draw(value: int) -> int:
    return (value - (value < 0) + 4) & ~7


@dataclass(slots=True)
class _Line:
    """One flattened piece: its chord and the direction that chooses pen vectors."""

    chord: Point
    tangent: Point
    vertex: int = 0
    negative: bool = False
    before: int = 0
    after: int = 0
    found: bool = False
    _perp: Point | None = field(default=None, repr=False)
    _draw: Point | None = field(default=None, repr=False)
    _square: Point | None = field(default=None, repr=False)


class _Widener:
    def __init__(self, shape: PenShape, visible: Box | None = None, picture: Box | None = None):
        self.shape = shape
        self.visible = visible
        self.record = pen_record(shape.pen)
        # Only the walks of a large pen are worth culling.
        self.picture = picture if len(self.record) > ORDINARY_JOINT_POINTS else None
        self._ranges: dict[tuple[int, bool], list[list[int]]] = {}
        self.support = shape.join == JOIN_ROUND and shape.cap in (CAP_ROUND, CAP_SQUARE)
        self.left: list[Point] = []
        self.right: list[Point] = []
        self.vertex: Point = (0, 0)

    # Pen vectors

    def _find(self, line: _Line) -> None:
        """The draw vertex: the record vertex where edge cross products change sign."""
        if line.found:
            return
        record = self.record
        tx, ty = line.tangent

        def cross(index):
            start, end = record[index], record[index + 1]
            return (end[1] - start[1]) * tx - (end[0] - start[0]) * ty

        first = cross(0)
        negative = first < 0
        before, after = first, -first
        low, high = 0, len(record) - 2
        while True:
            middle = low + (high - low) // 2
            value = cross(middle)
            if (value < 0) == negative:
                before = value
                if high == middle + 1:
                    break
                low = middle
            else:
                after = value
                high = middle
                if middle == low + 1:
                    break
        line.vertex, line.negative = high, negative
        line.before, line.after, line.found = abs(before), abs(after), True

    def _raw(self, index: int, negative: bool) -> Point:
        x, y = self.record[index]
        return (-x, -y) if negative else (x, y)

    def draw(self, line: _Line) -> Point:
        if line._draw is None:
            self._find(line)
            x, y = self._raw(line.vertex, line.negative)
            line._draw = (_round8_draw(x), _round8_draw(y))
        return line._draw

    def perp(self, line: _Line) -> Point:
        if line._perp is None:
            self._find(line)
            record, index = self.record, line.vertex
            before, after = line.before, line.after
            vertex = record[index]
            if after < before:
                edge = (record[index + 1][0] - vertex[0], record[index + 1][1] - vertex[1])
            else:
                edge = (vertex[0] - record[index - 1][0], vertex[1] - record[index - 1][1])
            total = before + after

            def share(component):
                if not total:
                    return 0
                quotient, remainder = divmod(abs(component) * before, total)
                quotient += remainder >= total >> 1
                return quotient if component >= 0 else -quotient

            x = share(edge[0]) + vertex[0] - (edge[0] >> 1)
            y = share(edge[1]) + vertex[1] - (edge[1] >> 1)
            if line.negative:
                x, y = -x, -y
            line._perp = ((x + 3 + (x < 0)) & ~7, (y + 4 - (y < 0)) & ~7)
        return line._perp

    def square(self, line: _Line) -> Point:
        if line._square is None:
            line._square = square_vector(self.shape, line.tangent)
        return line._square

    # Output

    def add_left(self, vector: Point, sign: int = 1) -> None:
        v = self.vertex
        self.left.append((v[0] + sign * vector[0], v[1] + sign * vector[1]))

    def add_right(self, vector: Point) -> None:
        v = self.vertex
        self.right.append((v[0] - vector[0], v[1] - vector[1]))

    def _nice(self, target: list[Point], raw: Point, negative: bool, sign: int) -> None:
        """A pen vertex, moved one unit toward the joint when it lies on a whole pixel."""
        v = self.vertex
        x, y = (-raw[0], -raw[1]) if negative else raw
        x, y = sign * x, sign * y
        if not (v[0] | v[1]) & 15:
            x -= (x > 0) - (x < 0)
            y -= (y > 0) - (y < 0)
        target.append((v[0] + x, v[1] + y))

    def _walk(self, first: _Line, second: _Line, forward: bool, include_first: bool, include_last: bool) -> int:
        """Pen vertices from one line's draw vertex to another's (cptAddRound)."""
        self._find(first)
        self._find(second)
        if first.vertex == second.vertex and first.negative == second.negative:
            return 0
        last = len(self.record) - 1
        index, negative, count = first.vertex, first.negative, 0
        spans = []
        if forward:
            target, sign = self.left, 1
            if include_first and first.before <= first.after:
                spans.append((negative, index, index + 1, 1))
            index += 1
            while not (index <= second.vertex and negative == second.negative):
                if index < last:
                    spans.append((negative, index, last, 1))
                    count += last - index
                negative, index = not negative, 1
            if index < second.vertex:
                spans.append((negative, index, second.vertex, 1))
                count += second.vertex - index
                index = second.vertex
            if include_last and second.after < second.before:
                spans.append((negative, index, index + 1, 1))
        else:
            target, sign = self.right, -1
            if include_first and first.after < first.before:
                spans.append((negative, index, index - 1, -1))
            index -= 1
            while not (index >= second.vertex and negative == second.negative):
                if index > 1:
                    spans.append((negative, index, 1, -1))
                    count += index - 1
                negative, index = not negative, last
            if index > second.vertex:
                spans.append((negative, index, second.vertex, -1))
                count += index - second.vertex
                index = second.vertex
            if include_last and second.before <= second.after:
                spans.append((negative, index, index - 1, -1))
        self._vertices(target, sign, spans)
        return count

    def _round_cap(self, line: _Line, start: bool) -> None:
        """Half a turn of pen vertices around an end (vAddRoundEndCap)."""
        self._find(line)
        last = len(self.record) - 1
        negative = line.negative != start
        index = line.vertex
        spans = []
        if not self.support and line.before <= line.after:
            spans.append((negative, index, index + 1, 1))
        if index + 1 < last:
            spans.append((negative, index + 1, last, 1))
        negative = not negative
        if line.vertex > 1:
            spans.append((negative, 1, line.vertex, 1))
        if not self.support and line.after < line.before:
            spans.append((negative, line.vertex, line.vertex + 1, 1))
        size = len(self.left)
        self._vertices(self.left, 1, spans)
        if len(self.left) - size > ORDINARY_JOINT_POINTS:
            charge_geometry_points(len(self.left) - size)

    def _vertices(self, target: list[Point], sign: int, spans) -> None:
        """Pen vertices around the joint, ``(negative, start, stop, step)`` ranges of the record in turn.

        Where a run of them lies beyond one side of the ``picture`` box, only
        its first and last are kept, without walking between them: the loop
        the rest of the run makes with the line between those two lies beyond
        that side, so the winding of the outline is unchanged within the box.
        """
        record = self.record
        if self.picture is None:
            for negative, start, stop, step in spans:
                for index in range(start, stop, step):
                    self._nice(target, record[index], negative, sign)
            return
        bounds = self.picture
        vx, vy = self.vertex
        whole = not (vx | vy) & 15

        def at(index, scale):
            x, y = record[index]
            x, y = scale * x, scale * y
            if whole:
                x -= (x > 0) - (x < 0)
                y -= (y > 0) - (y < 0)
            return vx + x, vy + y

        run, pending = 0, None
        for negative, start, stop, step in spans:
            scale = -sign if negative else sign
            index = start
            while index != stop:
                x, y = point = at(index, scale)
                beyond = (x < bounds[0]) | (y < bounds[1]) << 1 | (x > bounds[2]) << 2 | (y > bounds[3]) << 3
                if beyond & run:
                    # The run goes on from the last span.
                    end = self._run_end(index, stop, step, scale, whole, run)
                    pending = at(end, scale)
                else:
                    if pending is not None:
                        target.append(pending)
                        pending = None
                    target.append(point)
                    run, end = 0, index
                    for side in (1, 2, 4, 8):
                        if beyond & side:
                            reach = self._run_end(index, stop, step, scale, whole, side)
                            if not run or (reach - end) * step > 0:
                                run, end = side, reach
                    if end != index:
                        pending = at(end, scale)
                index = end + step
        if pending is not None:
            target.append(pending)

    def _run_end(self, index: int, stop: int, step: int, scale: int, whole: bool, side: int) -> int:
        """The last record index from ``index`` toward ``stop`` up to which every vertex lies beyond ``side``."""
        axis = 0 if side in (1, 4) else 1
        less = side in (1, 2)
        bound = self.picture[side.bit_length() - 1] - self.vertex[axis]
        largest = (scale > 0) == less
        table = self._range_table(axis, largest)

        def holds(low, high):
            level = (high - low + 1).bit_length() - 1
            row = table[level]
            value = scale * (
                max(row[low], row[high - (1 << level) + 1]) if largest else min(row[low], row[high - (1 << level) + 1])
            )
            if whole:
                value -= (value > 0) - (value < 0)
            return value < bound if less else value > bound

        end = index
        for level in range(len(table) - 1, -1, -1):
            size = 1 << level
            if step > 0:
                if end + size < stop and holds(end + 1, end + size):
                    end += size
            elif end - size > stop and holds(end - size, end - 1):
                end -= size
        return end

    def _range_table(self, axis: int, largest: bool) -> list[list[int]]:
        """Each level's largest or smallest record component over the next power of two vertices."""
        key = (axis, largest)
        if key not in self._ranges:
            pick = max if largest else min
            table = [[vertex[axis] for vertex in self.record]]
            size = 1
            while 2 * size <= len(self.record):
                row = table[-1]
                table.append([pick(row[index], row[index + size]) for index in range(len(row) - size)])
                size *= 2
            self._ranges[key] = table
        return self._ranges[key]

    # Joints and ends

    def join(self, incoming: _Line, outgoing: _Line, curve: bool) -> None:
        join = self.shape.join
        if join == JOIN_ROUND or curve:
            self.round_join(incoming, outgoing, curve)
            return
        left = turns_left(incoming.tangent, outgoing.tangent)
        a, b = self.perp(incoming), self.perp(outgoing)
        self.add_right(a)
        self.add_left(a)
        if a == b:
            return
        if join == JOIN_BEVEL:
            (self.right if left else self.left).append(self.vertex)
            self.add_left(b)
            self.add_right(b)
            return
        tip = _intersect(a, incoming.chord, b, outgoing.chord)
        if tip is not None and miter_in_limit(self.shape, (0, 0), tip):
            if left:
                self.add_left(tip)
            else:
                self.add_right(tip)
        (self.right if left else self.left).append(self.vertex)
        self.add_right(b)
        self.add_left(b)

    def round_join(self, incoming: _Line, outgoing: _Line, curve: bool) -> None:
        left = turns_left(incoming.tangent, outgoing.tangent)
        drawn = self.support or curve
        a = self.draw(incoming) if drawn else self.perp(incoming)
        b = self.draw(outgoing) if drawn else self.perp(outgoing)
        ends = not drawn
        self.add_left(a)
        self.add_right(a)
        if a == b:
            return
        if not left:
            count = self._walk(incoming, outgoing, False, ends, ends)
            self.left.append(self.vertex)
            if not self.support:
                self.add_left(b)
                if count:
                    self._walk(outgoing, incoming, True, ends, ends)
                self.add_left(a)
                self.left.append(self.vertex)
        else:
            count = self._walk(incoming, outgoing, True, ends, ends)
            self.right.append(self.vertex)
            if not self.support:
                self.add_right(b)
                if count:
                    self._walk(outgoing, incoming, False, ends, ends)
                self.add_right(a)
                self.right.append(self.vertex)
        self.add_left(b)
        self.add_right(b)

    def start_cap(self, line: _Line) -> None:
        cap = self.shape.cap
        if cap == CAP_ROUND:
            vector = self.draw(line) if self.support else self.perp(line)
            self.add_left(vector, -1)
            self._round_cap(line, True)
            self.add_left(vector)
        elif cap == CAP_SQUARE:
            sx, sy = self.square(line)
            px, py = self.perp(line)
            self.add_left((-sx - px, -sy - py))
            self.add_left((-sx + px, -sy + py))
        elif cap == CAP_FLAT:
            perp = self.perp(line)
            self.add_left(perp, -1)
            self.add_left(perp)

    def end_cap(self, line: _Line) -> None:
        cap = self.shape.cap
        if cap == CAP_ROUND:
            vector = self.draw(line) if self.support else self.perp(line)
            self.add_left(vector)
            self._round_cap(line, False)
            self.add_left(vector, -1)
        elif cap == CAP_SQUARE:
            sx, sy = self.square(line)
            px, py = self.perp(line)
            self.add_left((sx + px, sy + py))
            self.add_left((sx - px, sy - py))
        elif cap == CAP_FLAT:
            perp = self.perp(line)
            self.add_left(perp)
            self.add_left(perp, -1)

    # Figures

    def _beyond(self, vertex: Point) -> int:
        """The sides of the visible box that everything drawn at a vertex lies beyond."""
        return 0 if self.visible is None else sides((vertex,), self.visible)

    def _pieces(self, segments: Iterable[StrokeSegment], closed: bool):
        """Each line that has a length, with its ends and whether its joint lies in a curve, and the closing one."""
        start = position = None
        for segment in segments:
            position = segment.end
            if start is None:
                start = segment.start
            chord = (position[0] - segment.start[0], position[1] - segment.start[1])
            if chord != (0, 0):
                direction = segment.direction if segment.direction != (0, 0) else chord
                yield segment.start, position, _Line(segment.chord or chord, direction), segment.curve
        if closed and position != start:
            chord = (start[0] - position[0], start[1] - position[1])
            yield position, start, _Line(chord, chord), False

    def figure(self, segments: Iterable[StrokeSegment], closed: bool, seam: int = 0, *, dash: bool = False):
        """The outlines of one widened figure of segments carrying native directions and joint kinds.

        A ``seam`` is the closing joint of a closed figure whose last dash runs
        on into its first: the right side up to it is moved to the front. A
        ``dash`` of zero length still has caps, in its segment's direction.
        A long outline for a ``visible`` box comes in pieces that wind as it does.
        """
        segments = iter(segments)
        head = next(segments, None)
        if head is None:
            return
        pieces = self._pieces(chain((head,), segments), closed)
        first = next(pieces, None)
        if first is None:
            if dash and head.direction != (0, 0):
                first = head.start, head.start, _Line((0, 0), head.direction), False
            else:
                # A figure of one point: round caps draw the pen there.
                if self.shape.cap == CAP_ROUND:
                    line = _Line((16, 0), (16, 0))
                    self.vertex, self.left = head.start, []
                    self.start_cap(line)
                    self.end_cap(line)
                    yield self.left, True
                return
        self.left, self.right = [], []
        front = 0
        start, position, previous, _ = first
        before, here = self._beyond(start), self._beyond(position)
        for index, (vertex, position, line, curve) in enumerate(pieces, 1):
            self.vertex = vertex
            size = len(self.left) + len(self.right)
            after = self._beyond(position)
            if before & here & after:
                # A joint whose points and neighbours' points all lie beyond one
                # side of the visible box changes nothing within it as its vertex.
                self.left.append(vertex)
                self.right.append(vertex)
            else:
                self.join(previous, line, curve and index != seam)
            added = len(self.left) + len(self.right) - size
            if added > ORDINARY_JOINT_POINTS:
                charge_geometry_points(added)
            if index == seam:
                front = len(self.right)
            previous, before, here = line, here, after
            if size > PIECE_POINTS and self.visible is not None and not seam:
                # The line between the first and the last point of a piece runs back in what is left of the outline.
                yield self.left, True
                yield self.right[::-1], True
                self.left, self.right = [self.left[0], self.left[-1]], [self.right[0], self.right[-1]]
        if closed:
            self.vertex = start
            self.join(previous, first[2], False)
            yield self.left, True
            yield self.right[::-1], True
            return
        self.vertex = position
        self.end_cap(previous)
        body = self.left + self.right[front:][::-1]
        moved = self.right[:front][::-1]
        self.vertex, self.left = start, []
        self.start_cap(first[2])
        yield moved + self.left + body, True


def _intersect(a: Point, first: Point, b: Point, second: Point) -> Point | None:
    """The miter tip relative to the joint, in single precision (bComputeIntersect)."""
    f = float32
    denominator = f(f(f(first[1]) * f(second[0])) + f(f(first[0]) * f(-second[1])))
    if denominator == 0:
        return None
    numerator = f(f(f(b[1] - a[1]) * f(second[0])) + f(f(b[0] - a[0]) * f(-second[1])))
    t = f(numerator / denominator)
    x, y = (round_away(f(t * f(component))) for component in first)
    limit = 0x3FFFFFFF
    if not (-limit <= x < limit and -limit <= y < limit):
        return None
    if not (-limit <= a[0] + x < limit and -limit <= a[1] + y < limit):
        return None
    return (a[0] + x, a[1] + y)


def segments(path) -> Iterator[StrokeSegment]:
    """A device path's flattened segments as the native widener walks them.

    A Bézier's first piece takes its start tangent and its last piece its end
    tangent (or the piece's own chord where that is zero), and the joints
    between its pieces are curve joints. The path's ``visible`` box must
    include the reach of the pen.
    """
    for command in path.commands:
        position = command[0]
        if len(command) == 2:
            yield StrokeSegment.line(position, command[1])
            continue
        p0, p1, p2, p3 = command
        points = flatten_cubic(command, visible=path.visible)
        if len(points) == 1:
            yield StrokeSegment.line(p0, p3)
            continue
        for index, point in enumerate(points):
            if index == 0:
                tangent = (p1[0] - p0[0], p1[1] - p0[1])
            elif index == len(points) - 1:
                tangent = (p3[0] - p2[0], p3[1] - p2[1])
            else:
                tangent = (point[0] - position[0], point[1] - position[1])
            yield StrokeSegment(position, point, tangent, index > 0)
            position = point


def widen(
    shape: PenShape, paths: Iterable, visible: Box | None = None, picture: Box | None = None
) -> Iterator[tuple[list[Point], bool]]:
    """WidenPath's figures for device paths (``DevicePath``) widened by ``shape``.

    Given the ``visible`` box, grown by the pen's reach, or the ``picture``
    box, the figures wind the same way within ``picture`` but are not the same.
    """
    widener = _Widener(shape, visible, picture)
    for path in paths:
        yield from widener.figure(segments(path), path.closed)


def _world_length(shape: PenShape, chord: Point) -> float:
    """A line's length in world units: its vector in whole world units, in single precision."""
    wx, wy = world_vector(shape, chord)
    if not wx and not wy:
        return 0.0
    f = float32
    return f(sqrt(f(f(f(wy) * f(wy)) + f(f(wx) * f(wx)))))


def _fraction(line: StrokeSegment, chord: Point, length: float, distance: float) -> Point:
    """The point ``distance`` world units along a line, by its single-precision unit vector."""
    if not length:
        return line.start
    f = float32
    inverse = f(1.0 / length)
    return tuple(line.start[axis] + round_away(f(f(inverse * f(chord[axis])) * f(distance))) for axis in (0, 1))


def _exact_periods(distance, left, period) -> int:
    """How many whole periods of a style a line has room for after ``distance``, with exact sums.

    Their single-precision sums are exact: whole lengths added to a distance
    that stays below its next power of two, and taken from what is left of
    the line, both below 2^24.
    """
    if not 0 < distance < 1 << 24 or not left < 1 << 24:
        return 0
    power = ldexp(1.0, frexp(distance)[1])
    most = int(min(power - distance, left) // period)
    while most > 0 and (distance + most * period >= power or most * period >= left):
        most -= 1
    return most


def _most_periods(most: int, holds) -> int:
    """The largest count up to ``most`` that ``holds``, which holds for each count below one that it holds for."""
    low, high = 0, most
    while low < high:
        middle = (low + high + 1) // 2
        if holds(middle):
            low = middle
        else:
            high = middle - 1
    return low


def _skipped_periods(line, chord, length, distance, left, period, visible) -> int:
    """How many whole periods of a style, from a dash's start, draw only dashes beyond a side of ``visible``.

    Dash ends move monotonically along the line, so ends beyond the same side
    as the first one show that all between are.
    """
    most = _exact_periods(distance, left, period)
    first = sides((_fraction(line, chord, length, distance),), visible) if most else 0
    if not first:
        return 0
    return _most_periods(
        most, lambda count: first & sides((_fraction(line, chord, length, distance + count * period),), visible)
    )


def _repeated_periods(line, chord, length, distance, left, period) -> int:
    """How many whole periods of a style, from a dash's start, end every dash at the point where that dash starts.

    Dash ends move monotonically along the line, so an end at the first
    one's point shows that all between are there.
    """
    most = _exact_periods(distance, left, period)
    if not most:
        return 0
    point = _fraction(line, chord, length, distance)
    return _most_periods(most, lambda count: _fraction(line, chord, length, distance + count * period) == point)


def dashes(shape: PenShape, figure: Iterable[StrokeSegment], pattern, *, closed=False, visible: Box | None = None):
    """A styled pen's dashes of one figure, as the native styler walks it.

    Each line is measured in whole world units, in single precision; style
    lengths are consumed along it, a dash ending where its length runs out
    (at the line's end included) and a gap only strictly inside the line.
    Dash ends lie on the line by its unit vector. A dash keeps the direction,
    chord and joint kinds of the lines it covers.

    Returns ``(segments, closed, seam, dash, count)`` figures, each drawn
    ``count`` times over. A closed figure drawn as one dash stays closed; one
    whose last dash is still drawing at the close runs that dash on into its
    first, ``seam`` being the closing joint. Given the ``visible`` box, grown
    by the pen's reach, whole periods after the first dash whose ends lie
    beyond a side of it may be left out, and those whose dashes all start and
    end at one point are one figure, counted once for each dash. The first
    dash of a closed figure then comes last, when it is known what runs on
    into it.
    """
    found = _each_dash(shape, _lines(figure, closed), pattern, closed, visible)
    if visible is not None:
        return found
    found = list(found)
    return found[-1:] + found[:-1] if closed else found


def _lines(figure: Iterable[StrokeSegment], closed: bool) -> Iterator[StrokeSegment]:
    """The lines of a figure that have a length, and the one that closes it."""
    first = last = None
    for segment in figure:
        if segment.start != segment.end:
            first, last = first or segment, segment
            yield segment
    if closed and first is not None and last.end != first.start:
        yield StrokeSegment.line(last.end, first.start)


def _each_dash(shape: PenShape, lines: Iterator[StrokeSegment], pattern, closed: bool, visible: Box | None):
    """The figures of ``dashes``, those of a closed figure with the first one at the end."""
    f = float32
    entries = [f(value) for value in pattern]
    # Dashes and gaps alternate, so an odd number of entries repeats only after two rounds.
    period = sum(entries) * (1 + len(entries) % 2)
    if not all(entry.is_integer() for entry in entries) or not period > 0:
        visible = None
    per_period = len(entries) if len(entries) % 2 else len(entries) // 2
    index, remaining, drawing, steps = 0, entries[0], True, 0
    held: list[StrokeSegment] | None = None
    current: list[StrokeSegment] = []
    cursor, joint = None, False
    for line in lines:
        chord = line.chord or (line.end[0] - line.start[0], line.end[1] - line.start[1])
        length = _world_length(shape, chord)
        left, distance = length, f(0.0)
        if drawing:
            cursor, joint = line.start, line.curve and bool(current)
        while True:
            steps += 1
            if steps > ORDINARY_DASH_STEPS:
                charge_geometry_points()
            if drawing:
                if remaining <= left:
                    left, distance = f(left - remaining), f(distance + remaining)
                    point = _fraction(line, chord, length, distance)
                    current.append(replace(line, start=cursor, end=point, curve=joint, chord=chord))
                    if closed and held is None:
                        held = current
                    else:
                        yield _drawn(current), False, 0, True, 1
                    current = []
                    index = (index + 1) % len(entries)
                    remaining, drawing = entries[index], False
                    continue
                remaining = f(remaining - left)
                current.append(replace(line, start=cursor, curve=joint, chord=chord))
                break
            if remaining < left:
                left, distance = f(left - remaining), f(distance + remaining)
                index = (index + 1) % len(entries)
                remaining, drawing = entries[index], True
                if visible is not None and not index:
                    skipped = _skipped_periods(line, chord, length, distance, left, period, visible)
                    if not skipped:
                        skipped = _repeated_periods(line, chord, length, distance, left, period)
                        if skipped:
                            point = _fraction(line, chord, length, distance)
                            dot = replace(line, start=point, end=point, curve=False, chord=chord)
                            yield (dot,), False, 0, True, skipped * per_period
                    left, distance = f(left - skipped * period), f(distance + skipped * period)
                cursor, joint = _fraction(line, chord, length, distance), False
                continue
            remaining = f(remaining - left)
            break
    if not (drawing and current):
        current = []
    if closed:
        if held is None:
            if current:
                yield tuple(current), True, 0, False, 1
            return
        yield _drawn(current + held), False, len(_drawn(current)), True, 1
    elif current:
        yield _drawn(current), False, 0, True, 1


def _drawn(dash: list[StrokeSegment]) -> tuple[StrokeSegment, ...]:
    """A dash's pieces of nonzero length, or its single zero-length piece."""
    pieces = tuple(piece for piece in dash if piece.start != piece.end)
    return pieces or tuple(dash[:1])


def widen_dashes(shape: PenShape, figures, visible: Box | None = None, picture: Box | None = None):
    """WidenPath's figures for dashed figures from ``dashes``, each with its dash's count.

    ``visible`` and ``picture`` are as for ``widen``.
    """
    widener = _Widener(shape, visible, picture)
    for segments, closed, seam, dash, count in figures:
        for points, ends in widener.figure(segments, closed, seam, dash=dash):
            yield points, ends, count
