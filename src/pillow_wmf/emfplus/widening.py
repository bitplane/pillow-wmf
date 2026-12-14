"""Wide strokes as outlines, as GDI+ constructs them.

A stroke has two sides, at the distances ``left`` and ``right`` from the path.
Each side is a polyline with a join at every vertex, and the caps connect
them. Nothing removes the loops on the inner side of a corner; filling with
the winding rule covers them.

Round joins and caps are Bezier curves, so the result still needs flattening.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial
from itertools import pairwise

from ..numeric import float32
from .constants import LineCap, LineJoin
from .outline import BEZIER, CLOSE, DASH, LINE, START, Figure, Outline
from .penstyle import ANCHOR, PenStyle
from .single import EPSILON, IDENTITY, TOLERANCE, Matrix, PointF, add, device_length, divide, f32, root, sub

LEAST_WIDTH = 1 + 2.0**-20  # Pixels, with a margin so that the stroke never misses a pixel.
CURVE = float32(0.5522848)  # The handles of a quarter circle.
PARALLEL = float32(0.00001)
STRAIGHT = float32(0.99)
OBTUSE = -float32(0.001)

type Side = tuple[list[PointF], bool]  # The points of one side at a vertex, and whether they are curves.


def _along(point: PointF, vector: PointF, distance: float) -> PointF:
    return add(f32(vector[0] * distance), point[0]), add(f32(vector[1] * distance), point[1])


def _null(vector: PointF) -> bool:
    return abs(vector[0]) < EPSILON and abs(vector[1]) < EPSILON


def _apart(first: PointF, second: PointF) -> float:
    return add(abs(sub(first[0], second[0])), abs(sub(first[1], second[1])))


def _cross(first: PointF, second: PointF) -> float:
    return sub(f32(second[1] * first[0]), f32(first[1] * second[0]))


def _change(first: PointF, second: PointF) -> tuple[float, float, float]:
    """The difference of two directions, and the square of its length."""
    x, y = sub(first[0], second[0]), sub(first[1], second[1])
    return x, y, add(f32(y * y), f32(x * x))


@dataclass(frozen=True)
class Corner:
    """One vertex, with the unit directions and the left normals of the lines before and after it."""

    point: PointF
    before: PointF
    after: PointF
    normal_before: PointF
    normal_after: PointF


def _angular_join(corner: Corner, left: float, right: float, limit: float, *, miter: bool, loops: bool) -> list[Side]:
    """A miter or bevel join. ``limit`` is squared. Only a miter beyond it is cut off.

    With ``loops``, the inner side keeps both of its points even if they are
    beyond their intersection.
    """
    point, before, after = corner.point, corner.before, corner.after
    across, down, squared = _change(before, after)
    if _null(before) or _null(after) or squared < PARALLEL:
        normal = corner.normal_before if any(corner.normal_before) else corner.normal_after
        return [([_along(point, normal, distance)], False) for distance in (left, right)]
    cross = _cross(before, after)
    if abs(cross) <= EPSILON:
        cross = 0.0
    inner = [distance < 0 if cross > 0 else distance > 0 for distance in (left, right)]
    extensions = [(0.0, 0.0), (0.0, 0.0)]
    tip = None
    if miter and limit > 1 and cross:
        if sub(squared, f32(f32(cross * cross) * limit)) > 0:
            for side, distance in enumerate((left, right)):
                if not inner[side]:
                    reach = f32(root(sub(limit, 1)) * (distance if cross > 0 else -distance))
                    extensions[side] = reach, reach
        else:
            tip = divide(across, cross), divide(down, cross)
            outer = 0 if cross > 0 else 1
            sharp = [not inner[side] or not loops or side == outer for side in (0, 1)]
    result: list[Side] = []
    for side, distance in enumerate((left, right)):
        if tip and sharp[side]:
            result.append(([_along(point, tip, distance)], False))
            continue
        ahead, back = extensions[side]
        first = tuple(
            add(add(f32(distance * normal), place), f32(ahead * direction))
            for normal, place, direction in zip(corner.normal_before, point, before, strict=True)
        )
        second = tuple(
            sub(add(f32(distance * normal), place), f32(back * direction))
            for normal, place, direction in zip(corner.normal_after, point, after, strict=True)
        )
        result.append(([first, second] if _apart(second, first) > TOLERANCE else [first], False))
    return result


def _round_parts(corner: Corner, left: float, right: float, cross: float, *, inner: bool, outer: bool, loops: bool):
    """The points of both sides of one round join up to a quarter turn, as (points, curved)."""
    point, before, after = corner.point, corner.before, corner.after
    first, second = corner.normal_before, corner.normal_after
    dot = add(f32(after[1] * before[1]), f32(before[0] * after[0]))
    if dot >= STRAIGHT:
        return [([_along(point, first, distance)] if inner else [], False) for distance in (left, right)]
    size = abs(cross)
    rest = sub(1, dot)
    handle = divide(f32(sub(root(add(rest, rest)), size) * 4), f32(rest * 3))
    distances = left, right
    if cross < 0:
        first, second = (-first[0], -first[1]), (-second[0], -second[1])
        distances = -left, -right
    across, down, squared = _change(before, after)
    meeting = None
    if not loops and size >= EPSILON and not sub(squared, f32(f32(cross * cross) * 9)) > 0:
        meeting = divide(across, size), divide(down, size)
    result = []
    for distance in distances:
        if distance > 0:
            if not outer:
                result.append(([], False))
                continue
            length = f32(distance * handle)
            start, end = _along(point, first, distance), _along(point, second, distance)
            result.append(
                (
                    [
                        start,
                        _along(start, before, length),
                        (sub(end[0], f32(length * after[0])), sub(end[1], f32(length * after[1]))),
                        end,
                    ],
                    True,
                )
            )
        elif not inner:
            result.append(([], False))
        elif distance == 0:
            result.append(([point], False))
        elif meeting:
            result.append(([_along(point, meeting, distance)], False))
        else:
            result.append(([_along(point, first, distance), _along(point, second, distance)], False))
    return result


def _round_join(corner: Corner, left: float, right: float, *, loops: bool) -> list[Side]:
    before, after = corner.before, corner.after
    dot = add(f32(after[1] * before[1]), f32(before[0] * after[0]))
    cross = 0.0
    if not (_null(before) or _null(after)) and _change(before, after)[2] >= PARALLEL:
        cross = _cross(before, after)
        if abs(cross) <= EPSILON:
            cross = 0.0
    if dot > OBTUSE:
        return _round_parts(corner, left, right, cross, inner=True, outer=True, loops=loops)
    # More than a quarter turn takes two curves, which meet halfway.
    sides = _round_parts(corner, left, right, cross, inner=True, outer=False, loops=loops)
    first, second = corner.normal_before, corner.normal_after
    x, y = add(first[0], second[0]), add(first[1], second[1])
    if abs(x) >= EPSILON or abs(y) >= EPSILON:
        length = root(add(f32(y * y), f32(x * x)))
        normal = divide(x, length), divide(y, length)
    else:
        normal = -first[1], first[0]
    middle = -normal[1], normal[0]
    halves = (
        Corner(corner.point, before, middle, first, normal),
        Corner(corner.point, middle, after, normal, second),
    )
    curves = [
        _round_parts(half, left, right, _cross(half.before, half.after), inner=False, outer=True, loops=loops)
        for half in halves
    ]
    result: list[Side] = []
    for (points, _), (start, _), (end, _) in zip(sides, *curves, strict=True):
        # The second curve replaces the end of the first. In a half turn, rounding can put them on different
        # sides. GDI+ then draws lines through what is left of the first, and counts the points of the second
        # from the beginning, where those of the inner side may be.
        points = points + start[:-1]
        count = len(start[:-1]) + len(end)
        result.append(((points + end)[:count], True) if end else (points, False))
    return result


class _Track:
    """One side of a figure, or a cap: points with their types."""

    def __init__(self, points: Sequence[PointF] = (), types: bytes = b""):
        self.points = list(points)
        self.types = bytearray(types)

    def add(self, side: Side) -> None:
        points, curved = side
        if points:
            self.points += points
            self.types += bytes((LINE, *(BEZIER if curved else LINE,) * (len(points) - 1)))

    def backwards(self) -> "_Track":
        # A type belongs to the piece that ends at its point, so each one moves to the piece's other end.
        return _Track(self.points[::-1], bytes((LINE, *self.types[:0:-1])))

    def continue_with(self, other: "_Track") -> None:
        """Connect another track, whose first point may be this one's last."""
        shared = bool(self.points) and bool(other.points) and _apart(self.points[-1], other.points[0]) < TOLERANCE
        self.points += other.points[shared:]
        self.types += other.types[shared:]

    def closed(self) -> Outline:
        types = bytearray(self.types)
        types[0] = START
        types[-1] |= CLOSE
        return Outline(tuple(self.points), bytes(types), True)


HALF_CIRCLE = (1.0, 0.0), (1.0, CURVE), (CURVE, 1.0), (0.0, 1.0), (-CURVE, 1.0), (-1.0, CURVE), (-1.0, 0.0)


def _round_cap(
    point: PointF, outwards: PointF, left: float, right: float, *, start: bool, double: bool = False
) -> _Track:
    """Half a circle over the end of the stroke, or one over each half of its width for an inset stroke."""
    if _null(outwards):
        return _Track()
    # The sides belong to the direction of the line, which points inwards at its start.
    x, y = (-outwards[0], -outwards[1]) if start else outwards
    total = add(left, right)
    half = f32(sub(left, right) * 0.5)
    centre_x = add(f32(f32(total * y) * 0.5), point[0])
    centre_y = sub(point[1], f32(f32(total * x) * 0.5))
    across, down = f32(half * outwards[1]), f32(-half * outwards[0])
    track = _Track()
    for size, shift in ((0.5, 0.5), (0.5, -0.5)) if double else ((1.0, 0.0),):
        unit = [(add(f32(u * size), shift), f32(v * size)) for u, v in HALF_CIRCLE]
        track.add(
            (
                [
                    (
                        add(sub(f32(u * across), f32(v * down)), centre_x),
                        add(add(f32(v * across), f32(u * down)), centre_y),
                    )
                    for u, v in unit
                ],
                True,
            )
        )
    return track


def _triangle_cap(point: PointF, outwards: PointF, left: float, right: float, *, start: bool) -> _Track:
    if _null(outwards):
        return _Track()
    x, y = (-outwards[0], -outwards[1]) if start else outwards
    sides = [(add(f32(y * distance), point[0]), add(f32(-x * distance), point[1])) for distance in (left, right)]
    width = abs(sub(left, right))
    (left_x, left_y), (right_x, right_y) = sides
    tip = (
        f32(add(add(right_x, left_x), f32(width * outwards[0])) * 0.5),
        f32(add(add(right_y, left_y), f32(width * outwards[1])) * 0.5),
    )
    points = [sides[1], tip, sides[0]] if start else [sides[0], tip, sides[1]]
    return _Track(points, bytes((LINE,) * 3))


def _distinct(outline: Outline) -> Outline:
    """The outline without points that repeat the one before, and without figures of a single point."""
    points: list[PointF] = []
    types = bytearray()
    for part in outline.figures():
        kept = [outline.points[part.first]]
        for point in outline.points[part.first + 1 : part.last + 1]:
            if abs(sub(point[0], kept[-1][0])) > EPSILON or abs(sub(point[1], kept[-1][1])) > EPSILON:
                kept.append(point)
        if len(kept) < 2:
            continue
        marks = bytearray((START, *(LINE,) * (len(kept) - 1)))
        marks[0] |= outline.types[part.first] & DASH
        marks[-1] |= outline.types[part.last] & DASH | (CLOSE if part.closed else 0)
        points += kept
        types += marks
    return Outline(tuple(points), bytes(types))


def _directions(points: Sequence[PointF]) -> list[PointF]:
    """Unit vectors to each point from the one before, and one more for the line that closes the figure."""
    first = points[0]
    before = next(point for point in reversed(points) if point != first)
    result = []
    for point in (*points, first):
        x, y = sub(point[0], before[0]), sub(point[1], before[1])
        squared = add(f32(y * y), f32(x * x))
        if squared > 0:
            length = root(squared)
            x, y = divide(x, length), divide(y, length)
        result.append((x, y))
        before = point
    if result[-1] == (0, 0):
        result[-1] = next((vector for vector in result[1:-1] if vector != (0, 0)), result[-1])
    return result


class _Widener:
    """Widens figures in one space: the pen's own, or pixels for a pen that the minimum width makes wider."""

    def __init__(self, pen: PenStyle, matrix: Matrix, *, inset: bool):
        self.pen = pen
        self.inset = inset
        self.entry = self.exit = IDENTITY
        self.usable = True
        least = LEAST_WIDTH * (1 if not inset else 4 if pen.dashed else 2)
        if pen.world:
            full = pen.transform @ matrix if pen.transform.kind else matrix
            scale = full.axes()[1]
            self.width = self.nominal = pen.width
            self.in_pixels = f32(pen.width * scale) < least
            if self.in_pixels:
                self.width = least
        else:
            full = matrix
            scale = device_length(1.0, pen.unit, 0.0)  # GDI+ passes no resolution.
            self.width = self.nominal = f32(pen.width * scale)
            self.in_pixels = True
        self.scale = scale
        if self.in_pixels:
            full = matrix
        inverse = full.inverse()
        if inverse is None:
            self.usable = False
        elif self.in_pixels:
            self.entry, self.exit = matrix, inverse
        elif pen.transform.kind:
            self.entry, self.exit = pen.transform.inverse() or pen.transform, pen.transform

    def _strips(self) -> list[float]:
        """Pairs of distances from the left edge that the stroke covers."""
        if not self.pen.compound:
            return [0.0, self.width]
        if f32(self.nominal * self.scale) < 0.5:
            return [0.0, 0.5]
        return [f32(self.nominal * value) for value in self.pen.compound]

    def _cap(self, cap: int, kind: int) -> int:
        if kind & DASH or cap & ANCHOR:
            cap = self.pen.dash_cap
        if self.inset and cap not in (LineCap.FLAT, LineCap.ROUND):
            return LineCap.FLAT
        return cap

    def widen(self, outline: Outline) -> Outline | None:
        """The stroke of an outline without curves, in the space of the outline, or None if GDI+ fails."""
        if not self.usable:
            return None
        outline = outline.transformed(self.entry)
        if all(first == second for first, second in pairwise(outline.points)):
            return None
        outline = _distinct(outline)
        strips = self._strips()
        middle = f32(self.width * 0.5)
        points: list[PointF] = []
        types = bytearray()
        for part in outline.figures():
            figure = outline.points[part.first : part.last + 1]
            directions = _directions(figure)
            caps = (
                self._cap(self.pen.start_cap, outline.types[part.first]),
                self._cap(self.pen.end_cap, outline.types[part.last]),
            )
            single = len(strips) <= 2
            for start, end in zip(strips[::2], strips[1::2], strict=True):
                left, right = sub(middle, start), sub(middle, end)
                if not abs(sub(left, right)) > EPSILON:
                    continue
                for piece in self._figure(figure, directions, part, left, right, caps, single=single):
                    points += piece.points
                    types += piece.types
            if not single and not part.closed:
                ends = self._caps(figure, directions, caps, middle, sub(middle, self.width))
                for piece in (track.closed() for track in ends if track.points):
                    points += piece.points
                    types += piece.types
        return Outline(tuple(points), bytes(types), True).transformed(self.exit)

    def _caps(self, points, directions, caps, left: float, right: float) -> tuple[_Track, _Track]:
        builders = {LineCap.ROUND: partial(_round_cap, double=self.inset), LineCap.TRIANGLE: _triangle_cap}
        backwards = -directions[1][0], -directions[1][1]
        tracks = []
        for cap, point, outwards, start in (
            (caps[0], points[0], backwards, True),
            (caps[1], points[-1], directions[len(points) - 1], False),
        ):
            builder = builders.get(cap)
            tracks.append(builder(point, outwards, left, right, start=start) if builder else _Track())
        return tuple(tracks)

    def _join(self, corner: Corner, left: float, right: float, *, loops: bool) -> list[Side]:
        kind, limit = self.pen.join, f32(self.pen.miter_limit * self.pen.miter_limit)
        if kind == LineJoin.ROUND:
            return _round_join(corner, left, right, loops=loops)
        miter = kind == LineJoin.MITER
        if kind == LineJoin.MITER_CLIPPED:
            # A bevel beyond the limit, where the other kind cuts the tip off.
            cross = sub(f32(corner.before[0] * corner.after[1]), f32(corner.before[1] * corner.after[0]))
            squared = _change(corner.before, corner.after)[2]
            miter = abs(cross) > EPSILON and sub(squared, f32(f32(cross * cross) * limit)) <= 0
        return _angular_join(corner, left, right, limit, miter=miter, loops=loops)

    def _figure(self, points, directions, part: Figure, left, right, caps, *, single: bool) -> list[Outline]:
        normals = [(y, -x) for x, y in directions]

        def corner(index, incoming, outgoing):
            return Corner(
                points[index], directions[incoming], directions[outgoing], normals[incoming], normals[outgoing]
            )

        sides = _Track(), _Track()
        count = len(points)
        if part.closed:
            whole = points[0] == points[-1]
            # The last point repeats the first one's join.
            for index in range(count - whole):
                joined = self._join(corner(index, index, index + 1), left, right, loops=single)
                for track, side in zip(sides, joined, strict=True):
                    track.add(side)
            return [sides[0].closed(), sides[1].backwards().closed()]
        ends = _angular_join(corner(0, 0, 1), left, right, 0.0, miter=False, loops=single)
        self._end(sides, [side[0][-1] for side in ends], directions[1], caps[0], 1)
        for index in range(1, count - 1):
            joined = self._join(corner(index, index, index + 1), left, right, loops=single)
            for track, side in zip(sides, joined, strict=True):
                track.add(side)
        ends = _angular_join(corner(count - 1, count - 1, count), left, right, 0.0, miter=False, loops=single)
        self._end(sides, [side[0][0] for side in ends], directions[count - 1], caps[1], -1)
        for track in sides:
            self._straighten(track.points, directions[1], directions[count - 1])
        first, last = self._caps(points, directions, caps, left, right) if single else (_Track(), _Track())
        outline = sides[0]
        for track in last, sides[1].backwards(), first:
            if track.points:
                outline.continue_with(track)
        return [outline.closed()]

    def _end(self, sides, points: list[PointF], direction: PointF, cap: int, sign: int) -> None:
        """Add the end of both sides. A square cap moves them outwards by half the width."""
        inset = f32(self.width * -0.5) if cap == LineCap.SQUARE else 0.0
        for track, (x, y) in zip(sides, points, strict=True):
            if inset:
                x, y = add(x, sign * f32(inset * direction[0])), add(y, sign * f32(inset * direction[1]))
            track.add(([(x, y)], False))

    @staticmethod
    def _straighten(points: list[PointF], first: PointF, last: PointF) -> None:
        """Drop an end that lies behind the join next to it."""

        def against(start, end, direction):
            across, down = sub(end[0], start[0]), sub(end[1], start[1])
            return add(f32(down * direction[1]), f32(across * direction[0])) < 0

        if len(points) > 2:
            if against(points[0], points[1], first):
                points[0] = points[1]
            if against(points[-2], points[-1], last):
                points[-1] = points[-2]


def widen(outline: Outline, pen: PenStyle, matrix: Matrix, *, inset: bool = False) -> Outline | None:
    """The outline that a stroke covers, to fill with the winding rule.

    ``outline`` has no curves. ``inset`` is for one closed figure, whose pen
    already has twice its width: only the part inside the figure shows.
    """
    return _Widener(pen, matrix, inset=inset).widen(outline)
