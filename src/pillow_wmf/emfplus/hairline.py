"""One-pixel strokes, which GDI+ does not widen.

An opaque solid pen without curves draws each line with a Bresenham walk
(``lines``). Any other pen fills a thin outline around the path once, so that
a translucent pen does not blend a pixel twice (``outlines``).
"""

from collections.abc import Iterable, Iterator
from itertools import pairwise

from ..budget import charge_geometry_points
from ..geometry import Point, Polygon
from ..numeric import int32
from .areas import Area
from .outline import Outline
from .scan import Clip, Span, fixed_points, polygons, straight
from .single import Matrix, add, divide, f32, floor_int, sub

BATCH = 32
CONTINUES, OPEN, CLOSED = range(3)


def batches(figures: Iterable[tuple[Polygon, bool]]) -> Iterator[tuple[Polygon, int]]:
    """Runs of at most 32 vertices, each starting with the last of the one before.

    The runs show: an outline has ends at each of them.
    """
    for vertices, closed in figures:
        start = 0
        while len(vertices) - start >= BATCH:
            yield vertices[start : start + BATCH], CONTINUES
            start += BATCH - 1
        rest = list(vertices[start:])
        if closed:
            rest.append(vertices[0])  # Even if that makes a run of two.
        if len(rest) > 1:
            yield rest, CLOSED if closed else OPEN


def lines(
    outline: Outline,
    matrix: Matrix,
    area: Area,
    *,
    cut: bool = True,
    joined: bool = True,
) -> Iterator[Span]:
    """The walked pixels of every line of an outline without curves.

    A path that is not ``joined``, as for dashes, omits the last one.

    Without ``cut`` the whole outline is known to lie within the clip,
    ``area``. That matters, because only a cut line stops at the row of its
    last point.
    """
    points = fixed_points(outline, matrix)
    charge_geometry_points(sum(len(vertices) for vertices, _ in straight(points, outline)))
    if not cut:
        # The bounds of a path leave out coordinates that are not numbers, and those end up far away.
        left, top, right, bottom = (16 * edge for edge in area.box)
        cut = not all(
            left <= x <= right and top <= y <= bottom for vertices, _ in straight(points, outline) for x, y in vertices
        )
    return (
        span
        for vertices, end in batches(straight(points, outline))
        for start, stop in pairwise(vertices)
        for span in _line(start, stop, area, cut=cut, last=joined or end == CLOSED)
    )


def _line(start: Point, stop: Point, area: Area, *, cut: bool, last: bool) -> Iterator[Span]:
    if start == stop:
        return
    run, rise = stop[0] - start[0], stop[1] - start[1]
    horizontal = abs(run) > abs(rise)
    major_axis = 0 if horizontal else 1
    if not horizontal:
        run, rise = rise, run
    # Walk towards larger major coordinates, whichever way the line was drawn.
    flipped = run < 0
    step = 1 if rise >= 0 else -1
    if flipped:
        start, stop = stop, start
        step = -step
    line = _Walk(
        major=start[major_axis],
        major_end=stop[major_axis],
        minor=start[1 - major_axis],
        minor_end=stop[1 - major_axis],
        step=step,
        horizontal=horizontal,
        flipped=flipped,
        omit_last=not last,
        slope=f32(f32(step * f32(float(abs(rise)))) / f32(float(abs(run)))),
    )
    clip = area.box
    low, high = (clip[major_axis], clip[major_axis + 2]), (clip[1 - major_axis], clip[3 - major_axis])
    if not cut:
        if line.set_up():
            yield from line.run()
    elif line.clip(*low, *high) and line.set_up():
        if area.bands is None:
            yield from line.pixels(low[0], low[1] - 1, high[0], high[1] - 1)
        else:
            yield from _through(line, area)


class _Walk:
    """The state of one line, along its major axis and across it.

    Coordinates are in sixteenths of a pixel until ``set_up`` applies the
    diamond rule and turns them into pixels. ``error`` is negative until the
    next step across is due.
    """

    def __init__(self, *, major, major_end, minor, minor_end, step, horizontal, flipped, omit_last, slope):
        self.major, self.major_end = major, major_end
        self.minor, self.minor_end = minor, minor_end
        self.step = step
        self.horizontal, self.flipped, self.omit_last = horizontal, flipped, omit_last
        self.slope = slope
        self.length = major_end - major
        self.width = (minor_end - minor) * step
        self.fraction = self.fraction_end = 0.0
        self.error = 0

    def clip(self, low: int, high: int, minor_low: int, minor_high: int) -> bool:
        """Cut the line at the edges of the clip, half a pixel before its pixels."""
        low, high, minor_low, minor_high = (16 * value - 8 for value in (low, high, minor_low, minor_high))
        if self.major < low or self.major_end > high:
            if self.major > high or self.major_end < low:
                return False
            if self.major < low:
                cut = add(f32(f32(float(low - self.major)) * self.slope), f32(float(self.minor)))
                self.minor = floor_int(cut)
                self.major = low
                self.fraction = sub(cut, f32(float(self.minor)))
            if self.major_end > high:
                cut = add(f32(f32(float(high - self.major_end)) * self.slope), f32(float(self.minor_end)))
                self.minor_end = floor_int(cut)
                self.major_end = high
                self.fraction_end = sub(cut, f32(float(self.minor_end)))
                self.omit_last = False
        if not self._clip_minor(minor_low, minor_high):
            return False
        if self.fraction_end and self.minor_end & 15 == 8:
            self.minor_end += 1
        if self.fraction:
            self.error = floor_int(f32(f32(float(self.length * 2 * self.step)) * self.fraction))
        return True

    def _clip_minor(self, minor_low: int, minor_high: int) -> bool:
        rising = self.step == 1
        lower, upper = (self.minor, self.minor_end) if rising else (self.minor_end, self.minor)
        if lower >= minor_low and upper <= minor_high:
            return True
        if lower > minor_high or upper < minor_low:
            return False
        inverse = divide(1.0, self.slope) if self.slope else 0.0
        start_moves = end_moves = 0
        if lower < minor_low:
            fraction = self.fraction if rising else self.fraction_end
            distance = sub(f32(float(minor_low)), add(f32(float(lower)), fraction))
            move = floor_int(f32(distance * inverse))
            if rising:
                start_moves, self.minor = move, minor_low
            else:
                end_moves, self.minor_end = move, minor_low
        if upper > minor_high:
            fraction = self.fraction_end if rising else self.fraction
            distance = sub(f32(float(minor_high)), add(f32(float(upper)), fraction))
            move = floor_int(f32(distance * inverse))
            if rising:
                end_moves, self.minor_end = move, minor_high
            else:
                start_moves, self.minor = move, minor_high
            self.omit_last = False
        self.major += start_moves
        self.major_end += end_moves
        return True

    @staticmethod
    def _nearest(major: int, minor: int) -> tuple[int, bool]:
        """The centre of the pixel around a point, and whether the point is in the pixel's diamond."""
        centre, row = (major + 7) & ~15, (minor + 7) & ~15
        offset = major - centre, minor - row
        return centre, abs(offset[0]) + abs(offset[1]) < 8 or offset in ((8, 0), (0, 8))

    def set_up(self) -> bool:
        """Choose the first and the last pixel, and the error at the first."""
        first, starts_inside = self._nearest(self.major, self.minor)
        final, ends_inside = self._nearest(self.major_end, self.minor_end)
        before_centre = self.major & 15 < 9
        if not self.flipped or not self.omit_last:
            skip = before_centre and not starts_inside
        else:
            skip = starts_inside or before_centre
        # The walk starts at the first centre that the line reaches.
        if skip:
            first += 16
        before_centre = self.major_end & 15 < 9
        if not self.flipped and self.omit_last:
            keep = before_centre and not ends_inside
        else:
            keep = ends_inside or before_centre
        if not keep:
            final -= 16
        if first > final:
            return False
        advance = f32(f32(float(first - self.major)) * self.slope)
        minor = floor_int(add(add(advance, f32(float(self.minor))), self.fraction))
        advance = f32(f32(float(final - self.major_end)) * self.slope)
        minor_end = floor_int(add(add(advance, f32(float(self.minor_end))), self.fraction_end))
        offset = (((minor + 7) & ~15) - minor) * self.step + 8
        self.error = int32(self.error - offset * self.length * 2) >> 4
        self.major, self.major_end = first >> 4, final >> 4
        self.minor, self.minor_end = (minor + 7) >> 4, (minor_end + 7) >> 4
        return True

    def _advance(self) -> bool:
        self.major += 1
        self.error += 2 * self.width
        if self.error <= 0:
            return False
        self.minor += self.step
        self.error -= 2 * self.length
        return True

    def run(self) -> Iterator[Span]:
        """The spans of a line that needs no clipping."""
        start, row = self.major, self.minor
        while self.major <= self.major_end:
            if not self.horizontal:
                yield self.major, self.minor, self.minor + 1
            if self._advance() and self.horizontal:
                yield row, start, self.major
                start, row = self.major, self.minor
        if self.horizontal and start < self.major:
            yield row, start, self.major

    def pixels(self, low: int, high: int, minor_low: int, minor_high: int) -> Iterator[Span]:
        """The spans within inclusive bounds. The walk can go on from there."""
        while self.major < low:
            self._advance()
        entry, exit_ = (minor_low, minor_high) if self.step == 1 else (minor_high, minor_low)
        missing = (entry - self.minor) * self.step
        while missing > 0 and self.major <= high:
            missing -= self._advance()
        minor_end, major_end = self.minor_end, min(self.major_end, high)
        if (minor_end - exit_) * self.step > 0:
            if (self.minor - exit_) * self.step > 0:
                return
            minor_end = exit_
        if self.step == -1:
            self.minor = max(self.minor, minor_end)
        steps = (minor_end - self.minor) * self.step
        if not self.horizontal:
            while steps >= 0 and self.major <= major_end:
                yield self.major, self.minor, self.minor + 1
                steps -= self._advance()
            return
        # A run on the first row is drawn even beyond the last one.
        start = self.major
        while self.major <= major_end:
            self.major += 1
            self.error += 2 * self.width
            if self.error <= 0:
                continue
            yield self.minor, start, self.major
            if self.major > major_end:
                return  # GDI+ forgets the step across here. The walk makes it one pixel late, if it goes on.
            self.minor += self.step
            self.error -= 2 * self.length
            start = self.major
            steps -= 1
            if steps < 0:
                return
        if start < self.major:
            yield self.minor, start, self.major


def _through(line: _Walk, region: Area) -> Iterator[Span]:
    """The pixels of a line within a region that is not one rectangle.

    GDI+ goes through the region's bands and estimates where the line enters
    and leaves each. Where that is within one rectangle, it draws the line
    through all such bands in one piece, limited by the box around them. Else
    it draws the part in each rectangle that the line can touch.
    """
    horizontal, step = line.horizontal, line.step
    if horizontal:
        # Bands are rows, which such a line crosses slowly.
        at, across, last = line.minor, line.major, line.minor_end
        along, sideways, slope = step, 1, abs(divide(1.0, line.slope)) if line.slope else 0.0
    else:
        at, across, last = line.major, line.minor, line.major_end
        along, sideways, slope = 1, step, line.slope
    at, across = f32(float(at)), f32(float(across))

    def ends(near: int, beyond: int, direction: int) -> tuple[float, float]:
        """The first and the last pixel of a range, in the direction of the line."""
        first, final = f32(float(near)), f32(float(beyond - 1))
        return (first, final) if direction == 1 else (final, first)

    def drawn(box: Clip) -> Iterator[Span]:
        left, top, right, bottom = box
        bounds = (left, right - 1, top, bottom - 1) if horizontal else (top, bottom - 1, left, right - 1)
        return line.pixels(*bounds)

    leaving = leaves = None  # Where the line leaves a band: its last row, and the estimate across.
    whole = None  # The box around the rectangles that contain the line so far.
    for top, bottom, spans in region.bands_from(floor_int(at), upwards=along == -1, leftwards=sideways == -1):
        enters, final = ends(top, bottom, along)
        if leaving is None:
            if horizontal and not line.width:
                if not top <= at <= bottom - 1:
                    return
                leaves = f32(float(line.major_end))
            else:
                if at < top or at > bottom - 1:
                    across = add(across, f32(sub(enters, at) * slope))
                    at = enters
                passed = divide(f32(float(line.error)), f32(float(2 * line.length)))
                leaves = add(f32(sub(f32(sub(final, at) * along), passed) * slope), across)
        else:
            if (enters - last) * along > 0:
                break
            if sub(enters, leaving) * along == 1.0:
                across = leaves
            else:
                if whole is not None:
                    yield from drawn(whole)
                    if line.major > line.major_end:
                        return
                    whole = None
                across = add(across, f32(f32(sub(enters, at) * along) * slope))
            at = enters
            leaves = add(f32(add(f32(sub(final, at) * along), 1.0) * slope), across)
        leaving = final
        for index, (left, right) in enumerate(spans):
            near, far = ends(left, right, sideways)
            if sub(across, far) * sideways > 0:
                continue
            if sub(across, near) * sideways > 0 and sub(far, leaves) * sideways > 0:
                if whole is None:
                    whole = left, top, right, bottom
                else:
                    whole = min(whole[0], left), min(whole[1], top), max(whole[2], right), max(whole[3], bottom)
                break
            if whole is not None:
                yield from drawn(whole)
                whole = None
            for left, right in spans[index:]:
                near, _ = ends(left, right, sideways)
                if sub(leaves, near) * sideways < 0:
                    break
                yield from drawn((left, top, right, bottom))
                if line.major > line.major_end:
                    return
            break
    if whole is not None:
        yield from drawn(whole)


# Corners of the thin pen around a vertex, in sixteenths, and which of them leads for each octant.
CORNERS = ((0, -8), (-8, 0), (0, 8), (8, 0))
LEADING = (0, 2, 0, 2, 3, 3, 1, 1)


def _leading(start: Point, stop: Point) -> int:
    run, rise = stop[0] - start[0], stop[1] - start[1]
    return LEADING[(run < 0) | (rise < 0) << 1 | (abs(rise) > abs(run)) << 2]


def _thin(vertices: Iterable[Point]) -> Polygon:
    """The outline that a diamond half a pixel in size sweeps along one run."""
    vertices = list(vertices)

    def corner(point, index, sign=1):
        x, y = CORNERS[index & 3]
        return point[0] + sign * x, point[1] + sign * y

    first = vertices[0]
    leading = _leading(first, vertices[1])
    left, right = [corner(first, leading, -1), corner(first, leading + 1)], []
    for index, (start, stop) in enumerate(pairwise(vertices), 1):
        left += corner(start, leading), corner(stop, leading)
        right += corner(start, leading, -1), corner(stop, leading, -1)
        if index == len(vertices) - 1:
            break
        after = vertices[index + 1]
        following = _leading(stop, after)
        if following == leading:
            continue
        if (stop[0] - start[0]) * (after[1] - stop[1]) < (stop[1] - start[1]) * (after[0] - stop[0]):
            if following != (leading + 1) & 3:
                right.append(corner(stop, leading + 1, -1))
            left.append(stop)
        else:
            if following != (leading - 1) & 3:
                left.append(corner(stop, leading - 1))
            right.append(stop)
        leading = following
    left += corner(vertices[-1], leading - 1), corner(vertices[-1], leading, -1)
    return left + right[::-1]


def outlines(outline: Outline, matrix: Matrix, clip: Clip) -> Iterator[Polygon]:
    """Outlines to fill with the winding rule, for a stroke that is one pixel wide. Each is made when it is read."""
    return (_thin(vertices) for vertices, _ in batches(polygons(outline, matrix, clip)))
