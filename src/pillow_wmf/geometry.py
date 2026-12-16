"""Device paths in 28.4 fixed point, retained through scan conversion."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import cached_property
from itertools import pairwise

from .binary import ResourceLimitError
from .limits import (
    BITMAP_WORK_FACTOR,
    DEFAULT_MAX_BITMAP_PIXELS,
    DEFAULT_MAX_PAINTED_PIXELS,
    PAINTED_PIXEL_WORK,
    POINT_WORK,
)
from .limits import DEFAULT_MAX_GEOMETRY_POINTS as DEFAULT_MAX_GEOMETRY_POINTS
from .limits import MAX_CURVE_POINTS as MAX_CURVE_POINTS

_active_budget = ContextVar("geometry_budget", default=None)


@dataclass
class WorkClock:
    """The time that all drawing of a picture may take, in units of about 10 nanoseconds.

    Each allowance of a ``GeometryBudget`` bounds one kind of work. Budgets that share
    a clock also count every kind of it here, so that using most of each one in turn
    takes no longer than using all of one.
    """

    left: int

    def spend(self, units: int) -> None:
        if units > self.left:
            raise ResourceLimitError("Work limit exceeded")
        self.left -= units


@dataclass
class GeometryBudget:
    """Cumulative allowances owned by one raster context: generated points, source pixels read and pixels painted."""

    remaining: int
    bitmap_work: int = BITMAP_WORK_FACTOR * DEFAULT_MAX_BITMAP_PIXELS
    painting: int = DEFAULT_MAX_PAINTED_PIXELS
    clock: WorkClock | None = None

    def __post_init__(self):
        if self.remaining < 0:
            raise ValueError("Geometry point limit must be nonnegative")
        if self.painting < 0:
            raise ValueError("Painted pixel limit must be nonnegative")

    @contextmanager
    def activate(self):
        token = _active_budget.set(self)
        try:
            yield
        finally:
            _active_budget.reset(token)


def charge_geometry_points(count=1):
    """Charge before generating vertices, including copies used by strokes.

    Scoped context state lets low-level curve and pen helpers share the same
    allowance without attaching mutable render state to immutable paths.
    Standalone helpers retain their per-curve limit.
    """
    budget = _active_budget.get()
    if budget is not None:
        if count > budget.remaining:
            raise ResourceLimitError("Generated geometry point limit exceeded")
        budget.remaining -= count
        if budget.clock is not None:
            budget.clock.spend(count * POINT_WORK)


def charge_bitmap_work(units: int):
    """Charge reading source pixels: one unit to decode a pixel, more to filter it.

    A few bytes can declare or compress to millions of pixels, which a
    file can then transfer again and again.
    """
    budget = _active_budget.get()
    if budget is not None:
        if units > budget.bitmap_work:
            raise ResourceLimitError("Bitmap work limit exceeded")
        budget.bitmap_work -= units
        if budget.clock is not None:
            budget.clock.spend(units)


def charge_painting(pixels: int):
    """Charge a row of pixels before visiting each of them.

    A short record can cover the whole surface, and a short header ask for
    a very large one.
    """
    budget = _active_budget.get()
    if budget is not None:
        if pixels > budget.painting:
            raise ResourceLimitError("Painted pixel limit exceeded")
        budget.painting -= pixels
        if budget.clock is not None:
            budget.clock.spend(pixels * PAINTED_PIXEL_WORK)


@contextmanager
def bounded_geometry():
    """Charge the active allowance, or a default one for a caller that has none."""
    if _active_budget.get() is not None:
        yield
    else:
        with GeometryBudget(DEFAULT_MAX_GEOMETRY_POINTS).activate():
            yield


type Point = tuple[int, int]
type Polygon = list[Point]
type Cubic = tuple[Point, Point, Point, Point]
# Left, top, right and bottom, inclusive, in 28.4: beyond them nothing can change a pixel.
type Box = tuple[int, int, int, int]


@dataclass(frozen=True)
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


@dataclass(frozen=True)
class DevicePath:
    """Connected line/cubic commands, retained until the stroke is realized."""

    commands: tuple[tuple[Point, Point] | Cubic, ...]
    closed: bool = False
    # Where the path is drawn on a surface: its curves are flattened only near this box.
    visible: Box | None = field(default=None, compare=False)

    @classmethod
    def polyline(cls, points, *, closed=False):
        points = tuple(points)
        return cls(tuple(zip(points, points[1:] + (points[:1] if closed else ()), strict=False)), closed)

    @classmethod
    def rectangle(cls, left: int, top: int, right: int, bottom: int):
        """A closed rectangle in fixed device coordinates, starting top-right."""
        return cls.polyline(((right, top), (left, top), (left, bottom), (right, bottom)), closed=True)

    @cached_property
    def segments(self) -> tuple[StrokeSegment, ...]:
        segments = []
        for command in self.commands:
            points = [command[0]] + (
                flatten_cubic(command, visible=self.visible) if len(command) == 4 else [command[1]]
            )
            for start, end in pairwise(points):
                segments.append(StrokeSegment.line(start, end))
            if len(command) == 4 and len(points) > 2:
                # A subdivided cubic retains its endpoint tangents for pen
                # support; a cubic reduced to one chord has no tangent joins.
                start = command[0]
                after = next((point for point in command[1:] if point != start), start)
                first = len(segments) - len(points) + 1
                segments[first] = StrokeSegment(start, segments[first].end, (after[0] - start[0], after[1] - start[1]))
                end = command[-1]
                before = next((point for point in reversed(command[:-1]) if point != end), end)
                segments[-1] = StrokeSegment(segments[-1].start, end, (end[0] - before[0], end[1] - before[1]))
        # Repeated vertices do not interrupt a join or choose an end-cap
        # direction. Retain one segment for a wholly zero-length stroke.
        nonzero = tuple(segment for segment in segments if segment.start != segment.end)
        return nonzero or tuple(segments[:1])

    @cached_property
    def vertices(self) -> Polygon:
        return [self.segments[0].start, *(segment.end for segment in self.segments)] if self.segments else []

    def flattened(self) -> DevicePath:
        points = self.vertices[:-1] if self.closed else self.vertices
        return DevicePath.polyline(points, closed=self.closed)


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
    """Flatten using GDI's integer adaptive curve walk; see gdi-curves.md.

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
    polygons: tuple[Polygon, ...], left: int, top: int, right: int, bottom: int, *, fill_mode: int = 1, counts=None
):
    """Yield ``(y, start, end)`` runs where ``contains`` holds within bounds.

    This is exactly ``contains`` evaluated at every pixel, computed per row,
    each polygon repeated as many times as ``counts`` gives, by default once.
    An edge crossing sample row ``py`` satisfies ``cross * direction < 0``
    precisely for ``16 * x * |dy| < t``, so it contributes its direction to
    every pixel left of the integer cutoff ``ceil(t / (16 * |dy|))``.
    Runs are ordered by row, then column, and adjacent runs are merged.
    """
    if left >= right or top >= bottom:
        return
    first_sample, last_sample = 16 * top, 16 * (bottom - 1)
    edges = []
    for polygon, count in zip(polygons, counts or (1,) * len(polygons), strict=True):
        for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1], strict=False):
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
    for y in range(top, bottom):
        py = y * 16
        while pending < len(edges) and edges[pending][0] <= py:
            active.append(edges[pending])
            pending += 1
        active = [edge for edge in active if edge[1] > py]
        if not active:
            if pending == len(edges):
                return
            continue
        charge_painting(len(active))
        cutoffs = sorted((-((-(base + py * run)) // scale), direction) for _, _, base, run, scale, direction in active)
        winding = sum(direction for _, direction in cutoffs)
        start = None
        position = left
        # The sentinel closes the final interval at the right bound.
        for cutoff, direction in (*cutoffs, (right, 0)):
            if cutoff > position:
                inside = winding != 0 if fill_mode == 2 else winding % 2 != 0
                if inside and start is None:
                    start = position
                elif not inside and start is not None:
                    yield y, start, position
                    start = None
                position = min(cutoff, right)
                if position == right:
                    break
            winding -= direction
        if start is not None:
            yield y, start, position
