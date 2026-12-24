"""The pixels of path gradients, which run from a boundary to a centre.

Each side of the boundary makes a triangle with the centre. With one colour
around, GDI+ finds how far a pixel is from the centre to the boundary, and
looks its colour up in a table as long as the brush is large. With several, it
interpolates the colours of the corners in steps along each triangle's part of
a run, so the pixels depend on where the run starts.

A boundary with curves is flattened on the device. All figures of a path count
as one.
"""

from collections.abc import Iterator
from dataclasses import dataclass, fields, replace
from math import copysign, frexp, hypot, inf, isfinite, ldexp, nan

from ..budget import charge_bitmap_work, charge_geometry_points, hold_memory
from .brushes import PathGradientBrush
from .constants import WrapMode
from .encodings import Points
from .gradients import Blend, Color, between, brush_matrix, light, pixel
from .outline import Outline, path_outline
from .paths import Path
from .scan import flattened
from .single import (
    EPSILON,
    IDENTITY,
    Matrix,
    PointF,
    RectF,
    add,
    divide,
    f32,
    pixel_edge,
    root,
    rounded,
    sixteenth,
    sub,
)

WHITE = 0xFFFFFFFF
LONGEST = 2.0**31 - 128  # The length of a table is a 32-bit integer, and anything longer becomes 1.
BLACK = 0xFF000000
# The work of looking for a side in a row, and of calculating one of its pixels.
SIDE_WORK, PIXEL_WORK = 300, 100
# The same for a pixel of several colours with a blend or gamma correction.
BLENDED_WORK = 400
TRIANGLE_BYTES = 1 << 11  # With its edges.
PREPARED = 4  # How many points it takes as long to generate as to prepare a side.
# From this many pixels on, a run is worth preparing for double precision.
QUICK_RUN = 4
# More than the errors of single precision in a channel of a pixel, with weights below 2.
DOUBT = 0.002
# How far outside its side a solution of a focus scale's equation may be.
LOWEST, HIGHEST = -0.019999999552965164, 1.0199999809265137


def reversed_blend(brush: PathGradientBrush) -> Blend:
    """The blend from the centre outwards. A file has it from the boundary to the centre."""
    blend = Blend()
    colors = brush.preset_colors
    if colors is not None and len(colors.colors) > 1:
        blend = Blend(len(colors.colors), positions=_complements(colors.positions), colors=colors.colors[::-1])
    changed = blend.with_factors(brush.blend)
    if changed is not blend and changed.factors:
        changed = Blend(changed.count, 1.0, _complements(changed.positions), _complements(changed.factors))
    return changed


def _complements(values: tuple[float, ...]) -> tuple[float, ...]:
    return tuple(f32(1 - value) for value in reversed(values))


def _quotient(value: int, by: int) -> float:
    """A quotient of two lengths. Unlike in the rest of GDI+, the divisor can be zero."""
    if not by:
        return copysign(inf, value) if value else nan
    return divide(f32(value), f32(by))


class Boundary:
    """The corners of a brush and its centre, in pixels, and the colours of the corners."""

    def __init__(self, brush: PathGradientBrush, matrix: Matrix):
        self.matrix = brush_matrix(brush.transform, matrix)
        outline = boundary_outline(brush)
        if outline.curved:
            points = flattened(outline, self.matrix).points
        else:
            points = self.matrix.transform(outline.points)
        charge_geometry_points(PREPARED * len(points))
        self.raw, self.points = None if outline.curved else outline.points, points
        self.center = self.matrix.transform((brush.center,))[0]
        # A curve may have got more points, which GDI+ gives the colour of the last one.
        given = corner_colors(brush, len(outline.points))
        added = given[-1] if len(given) > 1 else (*brush.surround_colors, WHITE)[0]
        self.colors = (*given, *(added for _ in range(len(points) - len(given))))[: len(points)]

    def sides(self) -> Iterator[tuple[int, int, int]]:
        """The sides that have a length, and the indexes of their ends."""
        # Corners are compared before the transform.
        points = self.points if self.raw is None else self.raw
        for index, point in enumerate(points):
            following = index + 1 if index + 1 < len(points) else 0
            if point != points[following]:
                yield index, index, following


def corner_colors(brush: PathGradientBrush, count: int) -> tuple[int, ...]:
    """The colours of a number of corners. One colour is for all, and otherwise those without one are white."""
    colors = brush.surround_colors
    if len(colors) == 1:
        return colors * count
    return (*colors[:count], *(WHITE for _ in range(count - len(colors))))


def boundary_outline(brush: PathGradientBrush) -> Outline:
    if isinstance(brush.boundary, Path):
        return path_outline(brush.boundary)
    points = brush.boundary.coordinates
    x, y, width, height = extent(points)
    valid = 0 <= brush.wrap_mode <= WrapMode.CLAMP and width > 0 and height > 0
    return Outline(tuple(points) if valid else ())


def extent(points) -> tuple[float, float, float, float]:
    """The rectangle around a boundary. Control points of curves count as well."""
    if not points:
        return 0.0, 0.0, 0.0, 0.0
    xs, ys = zip(*points, strict=True)
    return min(xs), min(ys), sub(max(xs), min(xs)), sub(max(ys), min(ys))


@dataclass(frozen=True, kw_only=True)
class ScaledBrush(PathGradientBrush):
    """A brush whose rectangle was scaled by itself, which rounds in another way than its points."""

    bounds: RectF


def brush_bounds(brush: PathGradientBrush) -> RectF:
    """The rectangle that a brush covers before its own transform."""
    return brush.bounds if isinstance(brush, ScaledBrush) else extent(boundary_outline(brush).points)


class Steps:
    """The sums of 0 and a number of equal steps, each rounded down.

    Between two powers of two every step adds the same, so that any sum follows
    from a few of them.
    """

    def __init__(self, step: float, count: int):
        self.parts: list[tuple[int, float, float]] = []
        index, total = 0, 0.0
        while index <= count:
            following = add(total, step)
            added = following - total
            self.parts.append((index, total, added))
            if not added:
                break
            bound = ldexp(1.0, frexp(total)[1]) if total else 0.0
            steps = max(int((bound - step - total) // added), 1) if following < bound else 1
            index, total = index + steps, total + steps * added

    def __getitem__(self, index: int) -> float:
        for start, total, added in reversed(self.parts):
            if index >= start:
                return total + (index - start) * added
        return 0.0


class Ramp(dict):
    """The pixels of a table from the centre to the boundary, calculated when they are first used."""

    def __init__(self, brush: PathGradientBrush, matrix: Matrix, inner: int, outer: int):
        x, y, width, height = brush_bounds(brush)
        linear = matrix.linear() if matrix.kind else IDENTITY
        corners = ((0.0, 0.0), (width, 0.0), (width, height), (0.0, height))
        a, b, c, d = (
            (
                add(f32(y * linear.m21), f32(x * linear.m11)),
                add(f32(y * linear.m22), f32(x * linear.m12)),
            )
            for x, y in corners
        )

        def length(start: PointF, end: PointF) -> float:
            x, y = sub(start[0], end[0]), sub(start[1], end[1])
            return root(add(f32(x * x), f32(y * y)))

        size = add(length(b, d), length(a, c))
        self.size = max(float(-(-size // 1)), 1.0) if size < LONGEST else 1.0
        self.gamma, self.blend = brush.gamma_corrected, reversed_blend(brush)
        self.inner, self.outer = light(inner, self.gamma), light(outer, self.gamma)
        self.steps = Steps(divide(1.0, f32(self.size)), int(self.size))

    def __missing__(self, index: int) -> bytes:
        part = self.steps[index]
        if self.blend.preset:
            color = self.blend.color(part, self.gamma)
        else:
            color = between(self.inner, self.outer, self.blend.adjust(part))
        value = self[index] = pixel(color, self.gamma) if abs(color[3]) >= EPSILON else bytes(4)
        return value

    def entry(self, part: float) -> int:
        """Where a position is in the table. Those beyond the ends are at them."""
        part = 0.0 if part < 0 else part if part < 1 else 1.0
        return rounded(f32(f32(self.size) * part))


class Side:
    """The quadrilateral between two corners and what lies inwards of them, as a bilinear map of a square.

    ``fixed`` is the position of all its pixels, for the area within the focus scales.
    """

    def __init__(self, points: tuple[PointF, PointF, PointF, PointF], fixed: float | None = None):
        (x0, y0), (x1, y1), (x2, y2), (x3, y3) = points
        self.fixed = fixed
        self.origin = x0, y0
        self.twist = twist = add(sub(sub(x0, x1), x2), x3), add(sub(sub(y0, y1), y2), y3)
        self.outward = outward = sub(x1, x0), sub(y1, y0)
        self.along = along = sub(x2, x0), sub(y2, y0)
        self.square = 0.0
        if twist != along:
            self.square = sub(f32(along[1] * twist[0]), f32(along[0] * twist[1]))
        self.area = sub(f32(outward[0] * along[1]), f32(outward[1] * along[0]))
        self.distance = _distance(outward, twist)
        xs, ys = zip(*points, strict=True)
        self.left, self.top = min(xs), min(ys)
        self.right = add(self.left, sub(max(xs), self.left))
        self.low, self.high = self.top, min(max(ys), add(self.top, sub(max(ys), self.top)))
        self.edges = []
        corners = points[0], points[1], points[3], points[2]
        for (xa, ya), (xb, yb) in zip(corners, corners[1:] + corners[:1], strict=True):
            if ya != yb:
                slope = divide(sub(xb, xa), sub(yb, ya))
                self.edges.append((ya, yb, xa, slope) if ya < yb else (yb, ya, xb, slope))

    def spans(self, y: int, left: int, right: int) -> list[tuple[int, int]]:
        """The pixels of a row between ``left`` and ``right`` that are inside."""
        row = float(y)
        if not (self.low <= row < self.high) or right < self.left or self.right <= left:
            return []
        crossings = [add(f32(sub(row, start) * slope), x) for start, end, x, slope in self.edges if start <= row < end]
        del crossings[len(crossings) & ~1 :]
        crossings.sort()
        found = []
        for start, end in zip(crossings[::2], crossings[1::2], strict=True):
            if start < right and left < end:
                start, end = -int(-max(start, left) // 1), -int(-min(end, right) // 1)
                if start < end:
                    found.append((start, end))
        return found

    def positions(self, y: int, start: int, end: int, before: float) -> Iterator[float]:
        """How far outwards each pixel of a row is. One without a solution is where the one before is."""
        if self.fixed is not None:
            yield from (self.fixed for _ in range(start, end))
            return
        down = sub(self.origin[1], float(y))
        twist_x, twist_y = self.twist
        outward_x, outward_y = self.outward
        first, level = add(f32(twist_x * down), self.area), f32(outward_x * down)
        for x in range(start, end):
            across = sub(self.origin[0], float(x))
            found = self._solve(across, down, sub(first, f32(twist_y * across)), sub(level, f32(outward_y * across)))
            if found is not None:
                before = found
            yield before

    def entries(self, y: int, start: int, end: int, size: float) -> list[int | None]:
        """The table entries of the pixels of a row, where double precision is enough to tell them.

        An entry is None if it is so near to the next one that the errors of
        single precision decide between them. The bound on those errors is for
        sides that meet in the centre, and nothing is known of others.
        """
        unknown = [None] * (end - start)
        if self.fixed is not None or any(self.along) or end - start < QUICK_RUN:
            return unknown
        (x0, y0), (twist_x, twist_y), (outward_x, outward_y) = self.origin, self.twist, self.outward
        down = y0 - y
        first, level = twist_x * down, outward_x * down
        beside = max(abs(x0 - start), abs(x0 - end))
        ends = first - twist_y * (x0 - start), first - twist_y * (x0 - end + 1)
        divisor = min(map(abs, ends))
        if ends[0] * ends[1] <= 0 or not self.distance:
            return unknown
        # Every operation adds at most an EPSILON of its result.
        reach = abs(twist_x) + abs(twist_y), abs(outward_x) + abs(outward_y)
        far = beside + abs(down)
        along_error = 3 * EPSILON * far * (reach[0] + reach[1]) / divisor + 2 * EPSILON
        error = 2 * size * ((reach[0] * along_error + 3 * EPSILON * sum(reach)) / self.distance + 5 * EPSILON)
        if not error < 0.1:
            return unknown
        found = []
        for x in range(start, end):
            across = x0 - x
            along = (outward_y * across - level) / (first - twist_y * across)
            width, height = twist_x * along + outward_x, twist_y * along + outward_y
            part = -across / width if abs(width) > abs(height) else -down / height
            place = part * size + 0.5
            entry = int(place)
            found.append(entry if error < place - entry < 1 - error and 0 < part < 1 else None)
        return found

    def _solve(self, across: float, down: float, linear: float, constant: float) -> float | None:
        square = self.square
        if not square:
            if not linear:
                return None
            return self._outwards(divide(-constant, linear), across, down)
        part = sub(f32(linear * linear), f32(f32(square * 4) * constant))
        double = add(square, square)
        if not part > 0:
            return self._outwards(divide(-linear, double), across, down) if part == 0 else None
        part = root(part)
        part = sub(-linear, part) if linear >= 0 else sub(part, linear)
        first, second = divide(add(constant, constant), part), divide(part, double)
        if (first < 0 or first > 1) and 0 <= second <= 1:
            first, second = second, first
        found = self._outwards(first, across, down)
        if found is not None and not (found < LOWEST or found > HIGHEST or first < LOWEST or first > HIGHEST):
            return found
        other = self._outwards(second, across, down)
        if other is not None and LOWEST <= other <= HIGHEST and LOWEST <= second <= HIGHEST:
            return other
        return found

    def _outwards(self, along: float, across: float, down: float) -> float | None:
        """The distance from the inner side of a pixel, from where it is along the side."""
        x = add(f32(self.twist[0] * along), self.outward[0])
        y = add(f32(self.twist[1] * along), self.outward[1])
        if abs(x) > abs(y):
            return divide(-add(f32(along * self.along[0]), across), x)
        if abs(y) > 0:
            return divide(-add(f32(along * self.along[1]), down), y)
        return None


def _distance(start: PointF, along: PointF) -> float:
    """How near a line from ``start`` comes to the origin, in the larger coordinate, or less."""
    (x, y), (dx, dy) = start, along
    length = dx * dx + dy * dy
    part = min(max(-(x * dx + y * dy) / length, 0.0), 1.0) if 0 < length < inf else 0.0
    return hypot(x + part * dx, y + part * dy) * 0.7 if isfinite(length) else 0.0


def sixteenths(point: PointF) -> PointF:
    return tuple(f32(f32(sixteenth(value)) * 0.0625) for value in point)


class OneColorPathGradient:
    """A path gradient with one colour around."""

    def __init__(self, brush: PathGradientBrush, matrix: Matrix):
        boundary = Boundary(brush, matrix)
        self.ramp = Ramp(brush, boundary.matrix, brush.center_color, boundary.colors[0] if boundary.colors else BLACK)
        center = sixteenths(boundary.center)
        scales = brush.focus_scales or (0.0, 0.0)
        focused = any(scales)
        points = [sixteenths(point) for point in boundary.points]

        def inwards(point: PointF) -> PointF:
            if not focused:
                return center
            return tuple(
                add(f32(sub(value, middle) * scale), middle)
                for value, middle, scale in zip(point, center, scales, strict=True)
            )

        around, within = [], []
        for _, start, end in boundary.sides():
            inner, outer = inwards(points[start]), inwards(points[end])
            around.append(Side((inner, points[start], outer, points[end])))
            if focused:
                within.append(Side((center, inner, center, outer), fixed=0.0))
        self.sides = around + within

        self.rows: dict[int, list[Side]] = {}  # In painting order.

    def _row(self, y: int) -> list[Side]:
        if y not in self.rows:
            charge_bitmap_work(8 * len(self.sides))
            self.rows[y] = [side for side in self.sides if side.low <= y < side.high]
        return self.rows[y]

    def run(self, y: int, left: int, right: int) -> tuple[int, bytes]:
        pixels = [bytes(4)] * (right - left)
        for side in self._row(y):
            before = 0.0
            charge_bitmap_work(SIDE_WORK)
            for start, end in side.spans(y, left, right):
                charge_bitmap_work(PIXEL_WORK * (end - start))
                entries = side.entries(y, start, end, self.ramp.size)
                if None in entries:
                    for index, entry in enumerate(entries):
                        if entry is None:
                            before = next(side.positions(y, start + index, start + index + 1, before))
                            entries[index] = self.ramp.entry(before)
                pixels[start - left : end - left] = map(self.ramp.__getitem__, entries)
        return left, b"".join(pixels)


class _Edge:
    """One side of a triangle in GDI+'s aliased rasteriser, and how far along it each row is."""

    def __init__(self, index: int, start: tuple[int, int], end: tuple[int, int]):
        self.index = index
        (x, y), (x2, y2) = start, end
        width, height = x2 - x, y2 - y
        self.upright = abs(width) <= abs(height)
        self.origin = (y if self.upright else x) >> 4
        self.length = max(abs(width), abs(height)) >> 4
        if height < 0:
            x, y, y2, width, height = x2, y2, y, -width, -height
        self.first, self.end = y + 15 >> 4, y2 + 15 >> 4
        if self.first >= self.end:
            return
        self.height = height
        self.step, self.part = divmod(width, height)
        rows = -y & 15
        carried, rest = divmod(rows * self.part + height - 1, height)
        x += rows * self.step + carried
        error = rest - height
        if x & 15:
            error -= (16 - (x & 15)) * height
            x += 15
        self.x, self.error = x >> 4, error >> 4

    def at(self, row: int) -> int:
        """The first pixel on the right of the edge."""
        rows = row - self.first
        return self.x + rows * self.step + (self.error + rows * self.part + self.height) // self.height

    def weights(self, x: int, y: int) -> PointF:
        """The weights of the two corners that are not the centre."""
        part = _quotient(abs((y if self.upright else x) - self.origin), self.length)
        match self.index:
            case 0:
                return part, 0.0
            case 1:
                return sub(1.0, part), part
        return 0.0, sub(1.0, part)


class Triangle:
    """The triangle of a side and the centre, with a colour in each corner."""

    def __init__(self, corners: tuple[PointF, PointF, PointF], colors: tuple[Color, Color, Color], ramp: Blend, gamma):
        center, start, end = ((pixel_edge(f32(x * 16)), pixel_edge(f32(y * 16))) for x, y in corners)
        edges = (_Edge(0, center, start), _Edge(1, start, end), _Edge(2, end, center))
        self.edges = [edge for edge in edges if edge.first < edge.end]
        self.first = min((edge.first for edge in self.edges), default=0)
        self.end = max((edge.end for edge in self.edges), default=0)
        xs = center[0], start[0], end[0]
        self.left, self.right = min(xs) >> 4, max(xs) >> 4
        self.reached = self.first  # GDI+ never steps back up, but a brush for several rectangles must.
        self.blend, self.gamma = ramp, gamma
        self.plain = ramp.plain and not gamma
        (self.center, first, last), self.ends = colors, None
        self.differences = tuple(
            (middle, sub(one, middle), sub(two, middle))
            for middle, one, two in zip(self.center, first, last, strict=True)
        )

    def extent(self, y: int) -> tuple[int, int] | None:
        """Where a row starts and ends in the triangle."""
        if not self.first <= y < self.end:
            return None
        self.reached = max(self.reached, y)
        active = [edge for edge in self.edges if edge.first <= self.reached < edge.end]
        if len(active) < 2:
            return None
        ends = sorted(((edge.at(self.reached), edge) for edge in active[:2]), key=lambda item: item[0])
        (start, left), (end, right) = ends
        self.ends = start, end, left.weights(start, y), right.weights(end, y)
        return start, end

    def paint(self, pixels: list[bytes | None], y: int, left: int, right: int) -> None:
        """Put the pixels of the row that ``extent`` was called for where there is none yet from ``left`` to ``right``."""
        start, end, (first, second), (first_end, second_end) = self.ends
        if start == end or left > self.right or self.left > right:
            return
        begin, stop = max(left, start), min(right, end)
        if begin >= stop or None not in pixels[begin - left : stop - left]:
            return
        width = f32(end - start)
        across, along = first, second
        if begin != start:
            part = divide(f32(begin - start), width)
            across = add(f32(sub(first_end, first) * part), first)
            along = add(f32(sub(second_end, second) * part), second)
        if stop != end:
            part = divide(f32(end - stop), width)
            first_end = sub(first_end, f32(sub(first_end, first) * part))
            second_end = sub(second_end, f32(sub(second_end, second) * part))
        count = f32(stop - begin)
        step_across, step_along = divide(sub(first_end, across), count), divide(sub(second_end, along), count)
        quick = self.plain and all(abs(end) < 2 for end in (across, along, first_end, second_end))
        for index in range(begin - left, stop - left):
            if pixels[index] is None:
                pixels[index] = (quick and self.quick_pixel(across, along)) or self.pixel(across, along)
            across, along = add(across, step_across), add(along, step_along)

    def quick_pixel(self, across: float, along: float) -> bytes | None:
        """The pixel if double precision is enough to tell it, as for ``Side.entries``."""
        found = []
        for middle, one, two in self.differences:
            value = one * across + middle + two * along + 0.5
            level = int(value)
            if not DOUBT < value - level < 1 - DOUBT:
                return None
            found.append(level)
        alpha = found[3]
        return bytes(found) if min(found) >= 0 and max(found) == alpha <= 255 else None

    def pixel(self, across: float, along: float) -> bytes:
        if self.blend.preset:
            color = self.blend.color(sub(sub(1.0, across), along), self.gamma)
        else:
            if not self.blend.plain:
                rest = self.blend.adjust(sub(sub(1.0, across), along))
                if total := add(along, across):
                    factor = divide(sub(1.0, rest), total)
                    across, along = f32(across * factor), f32(along * factor)
            color = tuple(
                add(add(f32(one * across), middle), f32(two * along)) for middle, one, two in self.differences
            )
        return pixel(color, self.gamma) if abs(color[3]) >= EPSILON else bytes(4)


class ManyColorsPathGradient:
    """A path gradient with a colour for each corner."""

    def __init__(self, brush: PathGradientBrush, matrix: Matrix):
        boundary = Boundary(brush, matrix)
        blend, gamma = reversed_blend(brush), brush.gamma_corrected
        center = light(brush.center_color, gamma)
        colors = {color: light(color, gamma) for color in set(boundary.colors)}
        hold_memory(TRIANGLE_BYTES * len(boundary.points))
        self.triangles = [
            Triangle(
                (boundary.center, boundary.points[start], boundary.points[end]),
                (center, colors[boundary.colors[start]], colors[boundary.colors[end]]),
                blend,
                gamma,
            )
            for _, start, end in boundary.sides()
        ]
        self.rows: dict[int, list[Triangle]] = {}

    def _row(self, y: int) -> list[Triangle]:
        if y not in self.rows:
            charge_bitmap_work(8 * len(self.triangles))
            self.rows[y] = [triangle for triangle in self.triangles if triangle.first <= y < triangle.end]
        return self.rows[y]

    def run(self, y: int, left: int, right: int) -> tuple[int, bytes] | None:
        """The pixels from the first triangle in the run to the last one, or None without any."""
        triangles = [(triangle, ends) for triangle in self._row(y) if (ends := triangle.extent(y)) is not None]
        charge_bitmap_work(SIDE_WORK * len(triangles))
        start = max(min((start for _, (start, _) in triangles), default=right), left)
        end = min(max((end for _, (_, end) in triangles), default=left), right)
        if start >= end:
            return None
        pixels: list[bytes | None] = [None] * (end - start)
        for triangle, (first, last) in reversed(triangles):  # The last one is on top, and hides the others.
            work = PIXEL_WORK if triangle.plain else BLENDED_WORK
            charge_bitmap_work(work * max(min(last, end) - max(first, start), 0))
            triangle.paint(pixels, y, start, end)
        return start, b"".join(pixel or bytes(4) for pixel in pixels)


def scaled_brush(brush: PathGradientBrush, scale: Matrix) -> ScaledBrush:
    """A brush with its boundary, its rectangle and its centre scaled.

    GDI+ does this before it fills a path under such a transform. It multiplies every
    number but the points of a path, for which a scale of almost 1 has no effect.
    """
    scaled = lambda point: (f32(point[0] * scale.m11), f32(point[1] * scale.m22))  # noqa: E731
    x, y, width, height = brush_bounds(brush)
    bounds = *scaled((x, y)), *scaled((width, height))
    boundary, center = brush.boundary, scaled(brush.center)
    if isinstance(boundary, Path):
        points = Points.floats(scale.transform(boundary.points.coordinates))
        boundary = replace(boundary, points=points, points_padding=None)
    else:
        boundary = Points.floats(map(scaled, boundary.coordinates))
    changed = {"boundary": boundary, "center": center, "bounds": bounds}
    return ScaledBrush(**{field.name: getattr(brush, field.name) for field in fields(PathGradientBrush)} | changed)


def path_gradient(brush: PathGradientBrush, matrix: Matrix) -> OneColorPathGradient | ManyColorsPathGradient:
    """The source of pixels of a brush within its boundary. ``matrix`` takes the drawing's coordinates to pixels."""
    kind = OneColorPathGradient if len(brush.surround_colors) == 1 else ManyColorsPathGradient
    return kind(brush, matrix)
