"""Device paths in 28.4 fixed point, retained through scan conversion."""

from __future__ import annotations

from array import array
from bisect import bisect_left
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from itertools import chain, islice, pairwise, repeat
from operator import attrgetter, eq, itemgetter

from .binary import ResourceLimitError
from .budget import charge_geometry_points, charge_painting, recall
from .limits import BOX_EDGE_WORK, EDGE_WORK, KEPT_POINTS, MAX_CURVE_POINTS
from .points import PointArray

type Point = tuple[int, int]
type Polygon = Sequence[Point]
type Cubic = tuple[Point, Point, Point, Point]
# Left, top, right and bottom, inclusive, in 28.4: beyond them nothing can change a pixel.
type Box = tuple[int, int, int, int]
# The same in whole pixels, right and bottom exclusive.
type Pixels = tuple[int, int, int, int]


@dataclass(frozen=True, slots=True)
class StrokeSegment:
    start: Point
    end: Point
    direction: Point
    # Whether the joint at the start lies inside a flattened curve.
    curve: bool = False
    # The whole line's vector, for a dash that lies along part of it.
    chord: Point | None = None

    @classmethod
    def line(cls, start: Point, end: Point):
        return cls(start, end, (end[0] - start[0], end[1] - start[1]))


def extent(points: Sequence[Point]) -> Box:
    """The box of one or more points, which are gone through four times if they are many."""
    if len(points) <= SHORT_PATH:
        xs, ys = zip(*points, strict=True)
        return min(xs), min(ys), max(xs), max(ys)
    x, y = itemgetter(0), itemgetter(1)
    return min(map(x, points)), min(map(y, points)), max(map(x, points)), max(map(y, points))


def stretch(points: Polygon, first: int, end: int) -> Polygon:
    """A slice of the points, which stays an array if they are one."""
    return points.part(first, end) if isinstance(points, PointArray) else points[first:end]


def kept(points: Iterable, kind: str) -> Sequence:
    """The points as a tuple or, if they are many, as an array of numbers of this ``kind``."""
    if isinstance(points, PointArray) and len(points) > SHORT_PATH:
        return points
    points = iter(points)
    first = tuple(islice(points, SHORT_PATH + 1))
    return first if len(first) <= SHORT_PATH else PointArray(chain(first, points), kind)


def union(boxes: Iterable[Box | None]) -> Box | None:
    """The box of all boxes that there are."""
    result = None
    for box in boxes:
        if result is None:
            result = box
        elif box is not None:
            left, top, right, bottom = result
            result = min(left, box[0]), min(top, box[1]), max(right, box[2]), max(bottom, box[3])
    return result


class _Made(Sequence):
    """What a function makes of each item, made anew each time it is read."""

    __slots__ = ("_make", "_items")

    def __init__(self, make: Callable, items: Sequence):
        self._make, self._items = make, items

    def __len__(self):
        return len(self._items)

    def __iter__(self):
        return map(self._make, self._items)

    def __getitem__(self, index):
        made = self._items[index]
        return tuple(map(self._make, made)) if isinstance(index, slice) else self._make(made)


def made(make: Callable, items: Sequence) -> Sequence:
    """What a function without side effects makes of each item. If they are many, only the items are kept."""
    return _Made(make, items) if len(items) > MANY_FIGURES else tuple(map(make, items))


# So many paths with a few points each take some megabytes.
MANY_FIGURES = 4096


class Lines(Sequence):
    """The lines from each point to the next as pairs, which are only made when they are read."""

    __slots__ = ("points", "closed")

    def __init__(self, points: Polygon, closed: bool = False):
        """With ``closed``, a last line goes back to the first point."""
        self.points = points
        self.closed = closed

    def __len__(self):
        return max(0, len(self.points) - (not self.closed))

    def __iter__(self):
        ends = islice(self.points, 1, None)
        return zip(self.points, chain(ends, self.points[:1]) if self.closed else ends, strict=False)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return tuple(self[at] for at in range(len(self))[index])
        at = range(len(self))[index]
        return self.points[at], self.points[(at + 1) % len(self.points)]

    def __eq__(self, other):
        return tuple(self) == tuple(other) if isinstance(other, Lines | tuple) else NotImplemented

    def __hash__(self):
        return hash(tuple(self))

    def __repr__(self):
        return repr(tuple(self))


class Curves(Lines):
    """The cubics that join where one ends, each from every third point on."""

    __slots__ = ()

    def __len__(self):
        return max(0, len(self.points) - 1) // 3

    def __iter__(self):
        points = iter(self.points)
        start = next(points, None)
        for first, second, end in zip(points, points, points, strict=False):
            yield start, first, second, end
            start = end

    def __getitem__(self, index):
        if isinstance(index, slice):
            return super().__getitem__(index)
        at = 3 * range(len(self))[index]
        return tuple(self.points[at : at + 4])


@dataclass(frozen=True)
class DevicePath:
    """Connected line/cubic commands, retained until the stroke is realized."""

    commands: Sequence[tuple[Point, Point] | Cubic]
    closed: bool = False
    # Where the path is drawn on a surface: its curves are flattened only near this box.
    visible: Box | None = field(default=None, compare=False)

    @classmethod
    def polyline(cls, points, *, closed=False):
        return cls(Lines(points if isinstance(points, PointArray) else tuple(points), closed), closed)

    @classmethod
    def rectangle(cls, left: int, top: int, right: int, bottom: int):
        """A closed rectangle in fixed device coordinates, starting top-right."""
        return cls.polyline(((right, top), (left, top), (left, bottom), (right, bottom)), closed=True)

    @property
    def straight(self) -> bool:
        """Whether the path is known to have no curves."""
        return type(self.commands) is Lines

    @cached_property
    def extent(self) -> Box | None:
        """The box of all points, those that control a curve included."""
        if not self.commands:
            return None
        joined = isinstance(self.commands, Lines)
        return extent(self.commands.points if joined else [point for command in self.commands for point in command])

    @cached_property
    def vertices(self) -> Polygon:
        """The points between which the path has lines once its curves are flattened."""
        if self.straight and 0 < len(self.commands) <= SHORT_PATH:
            points = [*self.commands.points, *self.commands.points[: self.closed]]
            if not any(map(eq, points, points[1:])):
                return points
        return PointArray(self._vertices(), "q") if len(self.commands) > SHORT_PATH else list(self._vertices())

    def _vertices(self):
        moved = False
        for command in self.commands:
            start, points = command[0], command[1:]
            if len(command) == 4:
                points = flatten_cubic(command, visible=self.visible)
                if len(points) > 1:
                    points[-1] = command[-1]  # The walk along a large curve may end beside it.
            for point in points:
                # Repeated vertices do not interrupt a join or choose an end-cap direction.
                if point != start:
                    if not moved:
                        yield start
                        moved = True
                    yield point
                start = point
        if self.commands and not moved:
            yield from (self.commands[0][0],) * 2  # One line is left of a stroke without any length.

    def flattened(self) -> DevicePath:
        points = self.vertices
        if self.closed:
            if self.straight and len(points) == len(self.commands.points) + 1:
                return self  # No point repeats the one before.
            points = stretch(points, 0, len(points) - 1)
        return DevicePath.polyline(points, closed=self.closed)


# The points of a longer path are kept as an array of numbers. A list is faster for those with some tens of points, as
# most are.
SHORT_PATH = 256
# So few edges take no more than some megabytes, and ``recall`` keeps no larger shapes.
FEW_POINTS = KEPT_POINTS // 2
# About what an edge of a polygon takes while its rows are found, in bytes.
_EDGE_BYTES = 256

_INITIAL_CURVE_PRECISION = 10
_CURVE_PRECISION = 13
_INITIAL_CURVE_ERROR = 0xFFC0
_CURVE_ERROR = _INITIAL_CURVE_ERROR << (_CURVE_PRECISION - _INITIAL_CURVE_PRECISION)
_LARGE_CURVE_PRECISION = 28
_LARGE_CURVE_ERROR = 64 << _LARGE_CURVE_PRECISION
_COARSE_CURVE_ERROR = 196608 << _LARGE_CURVE_PRECISION
_SMALL_CURVE_SPAN = 16384
# Intervals on either side of one left out that must lie beyond the same side
# too: its neighbours' points, and the joints a widener makes at them.
_NEAR = 2


@dataclass
class _CurveAxis:
    """One axis of an adaptive forward-difference cubic.

    Curvature terms describe the end and start of the current interval.
    Keeping them alongside position and advance lets us walk the curve or
    change interval size without repeatedly evaluating its polynomial.
    """

    position: int
    advance: int
    end_curvature: int
    start_curvature: int
    precision: int = _INITIAL_CURVE_PRECISION

    @classmethod
    def from_controls(cls, a: int, b: int, c: int, d: int, *, precision: int = _INITIAL_CURVE_PRECISION):
        scale = 1 << precision
        return cls(a * scale, (d - a) * scale, 6 * (b - 2 * c + d) * scale, 6 * (a - 2 * b + c) * scale, precision)

    @property
    def error(self) -> int:
        return max(abs(self.start_curvature), abs(self.end_curvature))

    @property
    def parent_error(self) -> int:
        return 4 * max(abs(self.start_curvature), abs(2 * self.end_curvature - self.start_curvature))

    @property
    def rounded_position(self) -> int:
        return (self.position + (1 << (self.precision - 1))) >> self.precision

    def controls(self) -> tuple[int, int, int, int]:
        """Recover rounded controls for one coarse interval of a large curve."""
        common = 6 * self.advance - self.end_curvature
        numerators = (common - 2 * self.start_curvature, 2 * common - self.start_curvature)
        # The inverse basis divides towards zero, before fixed-point rounding.
        handles = tuple(value // 18 if value >= 0 else -(-value // 18) for value in numerators)
        rounding = 1 << (self.precision - 1)
        return tuple((self.position + delta + rounding) >> self.precision for delta in (0, *handles, self.advance))

    def step(self):
        self.position += self.advance
        self.advance += self.end_curvature
        self.end_curvature, self.start_curvature = 2 * self.end_curvature - self.start_curvature, self.end_curvature

    def halve_initial(self, deferred_shift: int):
        # Delay rescaling the curvature terms while finding the first step.
        self.end_curvature = (self.end_curvature + self.start_curvature) >> 1
        self.advance = (self.advance - (self.end_curvature >> deferred_shift)) >> 1

    def finish_initializing(self, deferred_shift: int):
        extra_bits = _CURVE_PRECISION - _INITIAL_CURVE_PRECISION
        self.precision = _CURVE_PRECISION
        self.position <<= extra_bits
        self.advance <<= extra_bits
        shift = deferred_shift - extra_bits
        if shift >= 0:
            self.end_curvature >>= shift
            self.start_curvature >>= shift
        else:
            self.end_curvature <<= -shift
            self.start_curvature <<= -shift

    def halve(self):
        self.end_curvature = (self.end_curvature + self.start_curvature) >> 3
        self.advance = (self.advance - self.end_curvature) >> 1
        self.start_curvature >>= 2

    def double(self):
        self.advance = 2 * self.advance + self.end_curvature
        self.start_curvature *= 4
        self.end_curvature = 8 * self.end_curvature - self.start_curvature


def _advance_curve(x: _CurveAxis, y: _CurveAxis, steps: int, error: int) -> int:
    """Walk one interval, then adapt the next interval on the dyadic grid."""
    x.step()
    y.step()
    steps -= 1
    if not steps:
        return 0
    if max(x.error, y.error) > error:
        x.halve()
        y.halve()
        steps *= 2
    while steps % 2 == 0 and max(x.parent_error, y.parent_error) <= error:
        x.double()
        y.double()
        steps //= 2
    return steps


def _initial_curve_steps(x: _CurveAxis, y: _CurveAxis, error: int) -> int:
    steps = 1
    while max(x.error, y.error) > error:
        x.halve()
        y.halve()
        steps *= 2
    return steps


def sides(points, box: Box) -> int:
    """The sides of ``box`` that all ``points`` lie beyond, as bits: left, top, right, bottom."""
    xs, ys = [point[0] for point in points], [point[1] for point in points]
    left, top, right, bottom = box
    return (max(xs) < left) | (max(ys) < top) << 1 | (min(xs) > right) << 2 | (min(ys) > bottom) << 3


def _flatten_large_cubic(control: Cubic, visible: Box | None = None) -> Polygon:
    """GDI's two-level walk: round coarse controls, then flatten each interval.

    Each interval starts again from its own rounded controls. One that lies
    beyond a side of ``visible``, with the two intervals on either side of
    it, is its end point alone: the outline then differs only beyond that
    side, also once it is widened by a pen whose reach the box includes.
    """
    x, y = (_CurveAxis.from_controls(*(p[axis] for p in control), precision=_LARGE_CURVE_PRECISION) for axis in (0, 1))
    steps = _initial_curve_steps(x, y, _COARSE_CURVE_ERROR)
    intervals = []
    while steps:
        if len(intervals) >= MAX_CURVE_POINTS:
            raise ResourceLimitError("Curve point limit exceeded")
        intervals.append((x.controls(), y.controls()))
        steps = _advance_curve(x, y, steps, _COARSE_CURVE_ERROR)
    beyond = [0] * len(intervals)
    if visible is not None:
        # Points of a walk stay within a unit of its controls.
        margin = (visible[0] - 16, visible[1] - 16, visible[2] + 16, visible[3] + 16)
        beyond = [sides(tuple(zip(xs, ys, strict=True)), margin) for xs, ys in intervals]
    points: Polygon = []
    for index, (xs, ys) in enumerate(intervals):
        common = 0 if index < _NEAR or index >= len(intervals) - _NEAR else 15
        for near in beyond[max(0, index - _NEAR) : index + _NEAR + 1]:
            common &= near
        if common:
            charge_geometry_points()
            points.append((xs[3], ys[3]))
            continue
        inner_x = _CurveAxis.from_controls(*xs, precision=_LARGE_CURVE_PRECISION)
        inner_y = _CurveAxis.from_controls(*ys, precision=_LARGE_CURVE_PRECISION)
        inner_steps = _initial_curve_steps(inner_x, inner_y, _LARGE_CURVE_ERROR)
        while inner_steps:
            if len(points) >= MAX_CURVE_POINTS:
                raise ResourceLimitError("Curve point limit exceeded")
            charge_geometry_points()
            inner_steps = _advance_curve(inner_x, inner_y, inner_steps, _LARGE_CURVE_ERROR)
            points.append((inner_x.rounded_position, inner_y.rounded_position))
    return points


@dataclass(frozen=True)
class CurveRules:
    """What differs between GDI's and GDI+'s versions of one curve walk."""

    initial_error: int = _INITIAL_CURVE_ERROR
    small_span: int = _SMALL_CURVE_SPAN


GDI_CURVES = CurveRules()


def flatten_cubic(control: Cubic, rules: CurveRules = GDI_CURVES, visible: Box | None = None) -> Polygon:
    """Flatten using GDI's integer adaptive curve walk.

    Arithmetic shifts during step changes are observable. Exact recursive
    subdivision can choose identical sample parameters but different vertices.
    Each curve is limited to MAX_CURVE_POINTS generated vertices; exceeding
    this allocation policy aborts rendering. ``visible`` is the box in which
    the vertices can change a pixel: a large curve is walked only near it.
    """
    if any(max(p[axis] for p in control) - min(p[axis] for p in control) >= rules.small_span for axis in (0, 1)):
        return _flatten_large_cubic(control, visible)
    x, y = (_CurveAxis.from_controls(*(point[axis] for point in control)) for axis in (0, 1))
    deferred_shift = 0
    steps = 1
    while max(x.error, y.error) > (rules.initial_error << deferred_shift):
        deferred_shift += 2
        x.halve_initial(deferred_shift)
        y.halve_initial(deferred_shift)
        steps *= 2
    x.finish_initializing(deferred_shift)
    y.finish_initializing(deferred_shift)

    points: Polygon = []
    while steps:
        if len(points) >= MAX_CURVE_POINTS:
            raise ResourceLimitError("Curve point limit exceeded")
        charge_geometry_points()
        steps = _advance_curve(x, y, steps, rules.initial_error << (_CURVE_PRECISION - _INITIAL_CURVE_PRECISION))
        points.append((x.rounded_position, y.rounded_position))
    return points


def contains(polygons: tuple[Polygon, ...], x: int, y: int, *, fill_mode: int = 1) -> bool:
    """Evaluate alternate or winding coverage at a device-pixel coordinate."""
    px, py = x * 16, y * 16
    winding = 0
    for polygon in polygons:
        for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1], strict=False):
            if (y1 > py) == (y2 > py):
                continue
            cross = (px - x1) * (y2 - y1) - (py - y1) * (x2 - x1)
            direction = 1 if y2 > y1 else -1
            if cross * direction < 0:
                winding += direction
    return winding != 0 if fill_mode == 2 else winding % 2 != 0


def coverage_spans(
    polygons: Iterable[Polygon], left: int, top: int, right: int, bottom: int, *, fill_mode: int = 1, counts=None
) -> list[tuple[int, int, int]]:
    """The ``(y, start, end)`` runs where ``contains`` holds within bounds.

    This is exactly ``contains`` evaluated at every pixel, computed per row,
    each polygon repeated as many times as ``counts`` gives, by default once.
    An edge crossing sample row ``py`` satisfies ``cross * direction < 0``
    precisely for ``16 * x * |dy| < t``, so it contributes its direction to
    every pixel left of the integer cutoff ``ceil(t / (16 * |dy|))``.
    Runs are ordered by row, then column, and adjacent runs are merged.
    Polygons that are only made when they are read are not kept if they are many.
    """
    if left >= right or top >= bottom:
        return []
    box = left, top, right, bottom
    polygons, many = gathered(polygons, few_edges(box))
    if many:
        winding = Winding(box)
        for polygon, count in zip(polygons, counts or repeat(1), strict=False):
            winding.add(polygon, count)
        return list(winding.runs(fill_mode))
    points = sum(map(len, polygons))
    charge_painting(points)
    polygons = tuple(map(tuple, polygons))
    return recall(
        (polygons, left, top, right, bottom, fill_mode, counts),
        lambda: list(_runs(_scanned(polygons, top, bottom, counts), left, right, fill_mode)),
        lambda runs: points + len(runs),
    )


def coverage_bands(
    polygons: Sequence[Polygon], left: int, top: int, right: int, bottom: int, *, fill_mode: int = 1
) -> Iterator[tuple[int, int, list[tuple[int, int]]]]:
    """``coverage_spans`` as ``(top, bottom, runs)``, for polygons that reach far: rows that are alike are one band."""
    for first, end, cutoffs in _scanned(polygons, top, bottom, None, whole=True):
        yield first, end, list(_row_runs(cutoffs, left, right, fill_mode))


def gathered(polygons: Iterable[Polygon], most: int) -> tuple[Iterable[Polygon], bool]:
    """The polygons, and whether they have more points than ``most``. Then the others are only made when they are read."""
    polygons = iter(polygons)
    first, points = [], 0
    for polygon in polygons:
        first.append(polygon)
        points += len(polygon)
        if points > most:
            return chain(first, polygons), True
    return first, False


def few_edges(box: Pixels) -> int:
    """The most points of outlines whose edges take no more memory than a ``Winding``, or little."""
    left, top, right, bottom = box
    return max(FEW_POINTS, 8 * (right - left + 1) * (bottom - top) // _EDGE_BYTES)


class Winding:
    """How often outlines wind around each pixel of a box, which takes 8 bytes a pixel however many edges they have."""

    def __init__(self, box: Pixels):
        self._left, self._top, self._right, self._bottom = box
        # What the winding changes by at the pixels of each row that an edge crosses, from its left end on.
        self._rows: dict[int, array] = {}

    def add(self, outline: Polygon, count: int = 1) -> None:
        """Add a closed outline ``count`` times."""
        charge_painting(len(outline))
        left, right, rows = self._left, self._right, self._rows
        for (x1, y1), (x2, y2) in Lines(outline, True):
            low, high, direction = (y1, y2, count) if y1 < y2 else (y2, y1, -count)
            first, end = max(self._top, -(-low // 16)), min(self._bottom, -(-high // 16))
            if first >= end:
                continue
            charge_painting(EDGE_WORK * (end - first))
            rise = high - low
            run = x2 - x1 if y1 < y2 else x1 - x2
            place, step, scale = x1 * rise - y1 * run + 16 * first * run, 16 * run, 16 * rise
            for y in range(first, end):
                row = rows.get(y)
                if row is None:
                    charge_painting(2 * EDGE_WORK)
                    row = rows[y] = array("q", bytes(8 * (right - left + 1)))
                cutoff = -(-place // scale)
                if cutoff > left:
                    row[min(cutoff, right) - left] += direction
                place += step

    def runs(self, fill_mode: int):
        """The ``(y, start, end)`` runs of ``coverage_spans``."""
        left = self._left
        rows = (
            (y, y + 1, [(left + at, change) for at, change in enumerate(row) if change])
            for y, row in sorted(self._rows.items())
        )
        return _runs(rows, left, self._right, fill_mode)


def spans_within(polygons: Sequence[Polygon], width: int, height: int, *, fill_mode: int = 1, counts=None):
    """``coverage_spans`` of a surface of this size, of which only the box of the polygons is looked at."""
    box = union(extent(polygon) for polygon in polygons if polygon)
    if box is None:
        return []
    left, top = max(0, box[0] // 16), max(0, box[1] // 16)
    right, bottom = min(width, box[2] // 16 + 1), min(height, box[3] // 16 + 1)
    return coverage_spans(polygons, left, top, right, bottom, fill_mode=fill_mode, counts=counts)


class Outlines:
    """Closed outlines that fill a surface by winding, of which only a ``Winding`` is kept if they are many."""

    def __init__(self, width: int, height: int):
        self._size = width, height
        self._polygons: list[Polygon] = []
        self._counts: list[int] = []
        self._points = 0
        self._winding: Winding | None = None

    def add(self, outline: Polygon, count: int = 1) -> None:
        """Add an outline ``count`` times."""
        if self._winding is not None:
            self._winding.add(outline, count)
            return
        self._polygons.append(outline)
        self._counts.append(count)
        self._points += len(outline)
        if self._points > few_edges((0, 0, *self._size)):
            self._winding = Winding((0, 0, *self._size))
            for polygon, times in zip(self._polygons, self._counts, strict=True):
                self._winding.add(polygon, times)
            self._polygons, self._counts = [], []

    def runs(self) -> list[tuple[int, int, int]]:
        if self._winding is not None:
            return list(self._winding.runs(2))
        return spans_within(self._polygons, *self._size, fill_mode=2, counts=tuple(self._counts))


def _scanned(polygons, top, bottom, counts, *, whole=False):
    """Bands of rows, each with the first pixel right of each edge and what the winding is less by from there.

    Rows are only in one band if their edges are upright, or with ``whole``
    wherever they are alike. Then a band counts as much work as a row.
    """
    first_sample, last_sample = 16 * top, 16 * (bottom - 1)
    edges = []
    for polygon, count in zip(polygons, counts or (1,) * len(polygons), strict=True):
        for (x1, y1), (x2, y2) in Lines(polygon, True):
            if y1 == y2:
                continue
            low, high = (y1, y2) if y1 < y2 else (y2, y1)
            if high <= first_sample or low > last_sample:
                continue
            direction = 1 if y2 > y1 else -1
            rise = high - low
            run = (x2 - x1) * direction
            edges.append((low, high, x1 * rise - y1 * run, run, 16 * rise, direction * count))
    edges.sort(key=lambda edge: edge[0])
    active = []
    pending = 0
    y = top
    while y < bottom:
        py = y * 16
        while pending < len(edges) and edges[pending][0] <= py:
            active.append(edges[pending])
            pending += 1
        active = [edge for edge in active if edge[1] > py]
        if not active:
            if pending == len(edges):
                return
            y = -(-edges[pending][0] // 16)  # The rows up to the next edge are empty.
            continue
        lines = [(-base, -run, scale, direction) for _, _, base, run, scale, direction in active]
        upright = not any(edge[3] for edge in active)
        # Up to here the same edges cross each row, and with upright ones in the same places.
        steady = min(_steady(edge, py) for edge in active) if whole else min(edge[1] for edge in active)
        if pending < len(edges):
            steady = min(steady, edges[pending][0])
        end = min(bottom, -(-steady // 16))
        charge_painting(EDGE_WORK * (len(active) + 2) * (1 if whole else end - y))
        if whole or upright:
            yield y, end, sorted([(-((base + py * run) // scale), direction) for base, run, scale, direction in lines])
        else:
            for row in range(y, end):
                py = row * 16
                cutoffs = [(-((base + py * run) // scale), direction) for base, run, scale, direction in lines]
                cutoffs.sort()
                yield row, row + 1, cutoffs
        y = end


def _steady(edge, py):
    """Up to where the first pixel right of an edge is the same as at ``py``."""
    _, high, base, run, scale, _ = edge
    if not run:
        return high
    cutoff = -(-(base + py * run) // scale)
    if run > 0:
        return min(high, (cutoff * scale - base) // run + 1)
    return min(high, -(((cutoff - 1) * scale - base) // -run))


def _runs(bands, left, right, fill_mode):
    for top, bottom, cutoffs in bands:
        runs = list(_row_runs(cutoffs, left, right, fill_mode))
        for y in range(top, bottom):
            for start, end in runs:
                yield y, start, end


def _row_runs(cutoffs, left, right, fill_mode):
    if len(cutoffs) == 2:
        (start, direction), (end, other) = cutoffs
        if direction == -other and (direction if fill_mode == 2 else direction % 2):
            start, end = max(start, left), min(end, right)
            if start < end:
                yield start, end
            return
    winding = sum([direction for _, direction in cutoffs])
    start = None
    position = left
    # The sentinel closes the final interval at the right bound.
    for cutoff, direction in (*cutoffs, (right, 0)):
        if cutoff > position:
            inside = winding != 0 if fill_mode == 2 else winding % 2 != 0
            if inside and start is None:
                start = position
            elif not inside and start is not None:
                yield start, position
                start = None
            position = min(cutoff, right)
            if position == right:
                break
        winding -= direction
    if start is not None:
        yield start, position


# So few rows are looked at one by one, which takes less than comparing the order of the edges.
_FEW_ROWS = 16


def _floor_sum(count: int, divisor: int, slope: int, start: int) -> int:
    """The sum of ``(slope * i + start) // divisor`` for each ``i`` in ``range(count)``."""
    total = 0
    while True:
        whole, slope = divmod(slope, divisor)
        total += whole * (count * (count - 1) // 2)
        whole, start = divmod(start, divisor)
        total += whole * count
        count, start = divmod(slope * count + start, divisor)
        if not count:
            return total
        divisor, slope = slope, divisor


@dataclass(frozen=True, slots=True)
class _Edge:
    """An edge of a polygon, by the rows of pixels whose centres it passes."""

    top: int
    bottom: int  # Exclusive.
    base: int
    run: int
    rise: int
    direction: int

    def cutoff(self, y: int) -> int:
        """The first pixel of a row that is not left of the edge."""
        return -((-self.base - y * self.run) // self.rise)

    def cutoffs(self, top: int, count: int) -> int:
        """The sum of the cutoffs of ``count`` rows."""
        return -_floor_sum(count, self.rise, -self.run, -self.base - top * self.run)


def _edges(polygons) -> list[_Edge]:
    edges = []
    for polygon in polygons:
        for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1], strict=True):
            direction = 1 if y2 > y1 else -1
            top, bottom = sorted((-(-y1 // 16), -(-y2 // 16)))
            if top < bottom:
                run, rise = (x2 - x1) * direction, abs(y2 - y1)
                edges.append(_Edge(top, bottom, x1 * rise - y1 * run, 16 * run, 16 * rise, direction))
    return sorted(edges, key=attrgetter("top"))


def _inside(edges, fill_mode: int):
    """The neighbours among edges, in their order from the left, that have the inside between them."""
    winding = 0
    for first, second in pairwise(edges):
        winding += first.direction
        if winding if fill_mode == 2 else winding % 2:
            yield first, second


def _common_order(edges, first: int, last: int) -> list[_Edge] | None:
    """The edges from left to right if that is the same on two rows, and so on all rows between them."""
    # Fractions with such divisors that differ still do in units of this size.
    unit = 2 * max(edge.rise for edge in edges).bit_length()
    places = [
        ((edge.base + first * edge.run << unit) // edge.rise, (edge.base + last * edge.run << unit) // edge.rise)
        for edge in edges
    ]
    order = sorted(range(len(edges)), key=places.__getitem__)
    ends = [places[i][1] for i in order]
    return [edges[i] for i in order] if all(a <= b for a, b in pairwise(ends)) else None


def _gap(left: _Edge, right: _Edge, top: int, bottom: int) -> tuple[Pixels, int] | None:
    """The box of the pixels between two edges that don't cross, and how many there are."""

    def pixels(rows):
        return right.cutoffs(top, rows) - left.cutoffs(top, rows)

    count = pixels(bottom - top)
    if not count:
        return None
    first, last = top, bottom - 1
    if left.cutoff(first) == right.cutoff(first):
        first = top + bisect_left(range(bottom - top), 1, key=pixels) - 1
    if left.cutoff(last) == right.cutoff(last):
        last = top + bisect_left(range(bottom - top), count, key=pixels) - 1
    # An edge is straight, so it is farthest out on one of the two rows.
    x0 = min(left.cutoff(first), left.cutoff(last))
    x1 = max(right.cutoff(first), right.cutoff(last))
    return (x0, first, x1, last + 1), count


def coverage_box(polygons: tuple[Polygon, ...], *, fill_mode: int = 1) -> tuple[Pixels, int]:
    """The box of all the pixels where ``contains`` holds, and how many there are.

    This doesn't go through the rows, of which there may be a hundred million.
    Between two rows where edges start or end, edges that have the same order
    on the first and the last row never cross. What lies between neighbours
    is then a matter of arithmetic. Otherwise the rows are halved.
    """
    polygons = tuple(map(tuple, polygons))
    points = sum(map(len, polygons))
    charge_painting(points)
    return recall(
        (coverage_box, polygons, fill_mode), lambda: _measured(polygons, fill_mode), lambda measured: points + 1
    )


def _measured(polygons, fill_mode: int) -> tuple[Pixels, int]:
    edges = _edges(polygons)
    boxes, area = [], 0
    active, pending = [], 0
    for stretch in pairwise(sorted({row for edge in edges for row in (edge.top, edge.bottom)})):
        active = [edge for edge in active if edge.bottom > stretch[0]]
        while pending < len(edges) and edges[pending].top == stretch[0]:
            active.append(edges[pending])
            pending += 1
        parts = [stretch] if active else []
        while parts:
            top, bottom = parts.pop()
            if bottom - top <= _FEW_ROWS:
                charge_painting(EDGE_WORK * (len(active) + 2) * (bottom - top))
                lines = [(-edge.base, -edge.run, edge.rise, edge.direction) for edge in active]
                for y in range(top, bottom):
                    order = sorted([(-((base + y * run) // rise), direction) for base, run, rise, direction in lines])
                    ends = []
                    winding = 0
                    for (start, direction), (end, _) in pairwise(order):
                        winding += direction
                        if start < end and (winding if fill_mode == 2 else winding % 2):
                            ends += start, end
                            area += end - start
                    if ends:
                        boxes.append((ends[0], y, ends[-1], y + 1))
                continue
            charge_painting(BOX_EDGE_WORK * len(active))
            order = _common_order(active, top, bottom - 1)
            if order is None:
                middle = (top + bottom) // 2
                parts += (top, middle), (middle, bottom)
                continue
            for pair in _inside(order, fill_mode):
                if gap := _gap(*pair, top, bottom):
                    boxes.append(gap[0])
                    area += gap[1]
    return union(boxes) or (0, 0, 0, 0), area
