"""The font driver's scan converter: outlines as rows of whole or sampled pixels."""

from bisect import bisect_right
from collections import defaultdict
from fractions import Fraction
from functools import cache, lru_cache, partial
from itertools import chain, pairwise, repeat
from math import ceil, floor, lcm, sqrt

from .budget import charge_painting
from .font_scaler import fix_mul
from .geometry import flatten_cubic
from .smoothing import CLEARTYPE_SAMPLES, GRAY_SAMPLES, cleartype_levels, gray_levels, smeared_samples

# Parts of a pixel; see ``_without_edges``.
EDGE_UPRIGHT, EDGE_MOST = Fraction(9, 100), Fraction(35, 100)
# In pixels, what is higher than strokes are thick where they lie or lean.
UPRIGHT = 3


def bold_strength(em) -> int:
    """The whole pixels an em emboldens by vertically; it does by one more horizontally."""
    return (EMBOLDEN_PER_MILLE * em - 10) // 1000


def sign(value) -> int:
    return (value > 0) - (value < 0)


def spread(pixels, direction, distance):
    """Pixels together with their copies up to ``distance`` pixels along a direction."""
    dx, dy = direction
    reached = 0
    while reached < distance:
        step = min(reached + 1, distance - reached)
        pixels = pixels | {(x + step * dx, y + step * dy) for x, y in pixels}
        reached += step
    return pixels


# The horizontal emboldening strength, per mille of the em: a whole pixel
# up to 50 pixels per em.
EMBOLDEN_PER_MILLE = 20
# The most 64ths of a sample from one end of an arc to the other, along an axis, that ClearType's scan takes at once.
# Windows' pictures allow 3190 to 3250.
LONG_ARC = 3200


def raw_contours(outline, pieces=8):
    """Contours of notional (point, on-curve) pairs as the font stores them.

    CFF outlines' cubic arcs become ``pieces`` on-curve lines each, so that every
    later stage sees TrueType's quadratic contours. With 0 they stay arcs, for ``arc_lines``.
    """
    points, tags, ends = outline.points, outline.tags, outline.contours
    start = 0
    for end in ends:
        raw = [(points[i], tags[i] & 3) for i in range(start, end + 1)]
        start = end + 1
        if pieces and any(tag == 2 for _, tag in raw):
            raw = cubic_lines(raw, partial(_even_steps, pieces))
        if raw:
            yield [(point, tag & 1) for point, tag in raw]


def _even_steps(pieces, p0, p1, p2, p3):
    """The ends of that many lines, as far apart on the arc's parameter."""
    for step in range(1, pieces + 1):
        t = Fraction(step, pieces)
        s = 1 - t
        yield tuple(s**3 * p0[k] + 3 * s * s * t * p1[k] + 3 * s * t * t * p2[k] + t**3 * p3[k] for k in (0, 1))


def arc_lines(contour, pieces: int):
    """A contour of (point, on-curve) pairs whose other points are those of cubic arcs, each arc in that many lines."""
    return cubic_lines([(point, 1 if on else 2) for point, on in contour], partial(_even_steps, pieces))


def cubic_lines(raw, divided):
    """A contour of (point, tag) with each cubic arc (tag 2 controls) replaced by lines, to the points that
    ``divided`` gives for its four."""
    first = next((i for i, (_, tag) in enumerate(raw) if tag == 1), None)
    if first is None:
        return []
    raw = raw[first:] + raw[:first]
    contour = [raw[0]]
    i = 1
    while i <= len(raw):
        point, tag = raw[i % len(raw)]
        if tag == 2:
            arc = contour[-1][0], point, raw[(i + 1) % len(raw)][0], raw[(i + 2) % len(raw)][0]
            contour += ((end, 1) for end in divided(*arc))
            i += 3
        else:
            contour.append((point, tag))
            i += 1
    contour.pop()  # the closing copy of the start point
    return contour


def from_on_curve(raw, half, half_down=None):
    """A contour of (point, on-curve) pairs from an on-curve point, with the midpoints implied between offs.

    ``half`` halves the sum of two coordinates, and ``half_down``, if given, that of two coordinates down.
    """
    half_down = half_down or half
    expanded = []
    for i, (point, on) in enumerate(raw):
        previous, previous_on = raw[i - 1]
        if not on and not previous_on:
            expanded.append(((half(point[0] + previous[0]), half_down(point[1] + previous[1])), 1))
        expanded.append((point, on))
    first = next((i for i, (_, on) in enumerate(expanded) if on), None)
    return None if first is None else expanded[first:] + expanded[:first]


class Contours(list):
    """Contours for ``scan_outline``, with all ``points`` of the glyph, for which its bitmap has room."""

    __slots__ = ("points",)

    def __init__(self, contours, points):
        super().__init__(contours)
        self.points = points

    def moved(self, across):
        """These contours ``across`` further to the right."""
        return Contours(
            ([(x + across, *rest) for x, *rest in contour] for contour in self),
            [(x + across, y) for x, y in self.points],
        )


def scan_contours(raw, rows=None, *, gray=False):
    """The ``Contours`` of 26.6 (point, on-curve) pairs, without the empty ones; as ``sampled_arcs`` gives them for ``gray``
    smoothing and for ClearType of ``rows`` of samples a pixel, and as ``turning_arcs`` does without either.
    """
    raw = [list(contour) for contour in raw]
    if gray:
        contours = (sampled_arcs(contour, GRAY_SAMPLES, GRAY_SAMPLES) for contour in raw)
    elif rows is None:
        contours = map(turning_arcs, raw)
    else:
        contours = (sampled_arcs(contour, CLEARTYPE_SAMPLES, rows) for contour in raw)
    points = [point for contour in raw for point, _ in contour]
    return Contours((contour for contour in contours if contour is not None), points)


def flatten(raw):
    """A contour of 26.6 (point, on-curve) pairs with lines for its quadratic arcs: at least eight each, and as many as
    keep within a unit of the arc, as the samples of a large smoothed glyph would show the difference."""
    expanded = from_on_curve(raw, lambda value: Fraction(value, 2))
    if expanded is None:
        return None
    coordinates = [value for point, _ in expanded for value in point]
    # Whole numbers over one denominator, so that each point on an arc is one fraction of their sum.
    common = lcm(*(value.denominator for value in coordinates if type(value) is Fraction))
    whole = [(_times(x, common, common), _times(y, common, common)) for (x, y), _ in expanded]
    contour = []
    for i, (point, on) in enumerate(expanded):
        if on:
            contour.append(point)
            continue
        after = (i + 1) % len(expanded)
        (x0, y0), (x1, y1), (x2, y2) = whole[i - 1], whole[i], whole[after]
        # Lines stray from the arc by a quarter of this over their number squared.
        bend, count = max(abs(x0 - 2 * x1 + x2), abs(y0 - 2 * y1 + y2)), 8
        while bend > 4 * count * count * common and count < 256:
            count *= 2
        whole_arc = count * count * common
        for first, middle, last in _arc_weights(count):
            contour.append(
                (
                    Fraction(first * x0 + middle * x1 + last * x2, whole_arc),
                    Fraction(first * y0 + middle * y1 + last * y2, whole_arc),
                )
            )
    return contour


@lru_cache(maxsize=8)
def _arc_weights(count):
    """(1 - t)², 2 (1 - t) t and t², times ``count`` squared, where each of ``count`` lines but the first starts."""
    return tuple(((count - step) ** 2, 2 * (count - step) * step, step * step) for step in range(1, count))


def _half_right(value):
    """Half of a whole coordinate, rounded to the right."""
    return (value + 1) // 2


def turning_arcs(raw, *, sampled=False):
    """A contour of 64ths of a pixel or of a sample, as (point, on-curve) pairs, y down, for ``scan_outline``: its
    corners as (x, y), and between two of them the control point (x, y, 0) of an arc. Arcs are cut where they turn along
    an axis.

    Another number than 0 is the grain of an arc that is scanned coarsely; see ``_coarse_crossings``.

    The points it adds are whole 64ths too: the midpoints between two points off the curve, a half to the right and up,
    and the points where it cuts an arc, to the nearest. ``sampled`` is for ``sampled_arcs``.
    """
    expanded = from_on_curve(raw, _half_right, _half_up)
    if expanded is None:
        return None
    contour = []
    for i, (point, on) in enumerate(expanded):
        if on:
            contour.append(point)
            continue
        arcs = [(expanded[i - 1][0], point, expanded[(i + 1) % len(expanded)][0])]
        for axis in (1, 0):
            arcs = [piece for arc in arcs for piece in _cut_at_turn(arc, axis)]
        if sampled:
            arcs = [piece for arc in arcs for piece in _halved(arc)]
        for j, arc in enumerate(arcs):
            start, control, _ = arc
            if j:
                contour.append(start)
            if area := _area(arc):
                contour.append((*control, _grain(area, _length(arc)) if sampled else 0))
    return contour


def sampled_arcs(raw, columns, rows):
    """``turning_arcs`` in 64ths of a sample, of which a pixel has ``columns`` by ``rows``, from and to 64ths of a pixel.

    Windows keeps the numbers in its scan of these small: it halves arcs longer than ``LONG_ARC``, and scans coarsely
    those that are still large.
    """
    contour = turning_arcs([((x * columns, y * rows), on) for (x, y), on in raw], sampled=True)
    return contour and [(Fraction(x, columns), Fraction(y, rows), *arc) for x, y, *arc in contour]


def _area(arc):
    """Twice the area of the triangle of an arc's points."""
    start, control, end = arc
    return abs((control[0] - start[0]) * (end[1] - start[1]) - (end[0] - start[0]) * (control[1] - start[1]))


def _length(arc):
    """How far apart an arc's ends are along the axis along which they are further apart."""
    start, _, end = arc
    return max(abs(end[0] - start[0]), abs(end[1] - start[1]))


def _halved(arc):
    """An arc of whole points, y down, as the arcs no longer than ``LONG_ARC`` that Windows scans for it."""
    if _length(arc) <= LONG_ARC:
        return [arc]
    start, control, end = arc
    before, after = _halfway(start, control), _halfway(control, end)
    middle = _halfway(before, after)
    return _halved((start, before, middle)) + _halved((middle, after, end))


def _halfway(first, last):
    # Windows, whose y is up, rounds both down.
    return (first[0] + last[0]) // 2, (first[1] + last[1] + 1) // 2


def _grain(area, length):
    """The 64ths of a sample to which an arc is rounded for its scan, or 0 for one that is scanned as it is.

    Twice the grain makes the product of the two an eighth. Windows doubles it until their bits are 28 at most.
    """
    excess = area.bit_length() + length.bit_length() - 28
    return 1 << -(-excess // 3) if excess > 0 else 0


def _cut_at_turn(arc, axis):
    """A quadratic arc as one or two that do not turn along an axis."""
    start, control, end = arc
    first, last = control[axis] - start[axis], end[axis] - control[axis]
    if first * last >= 0:
        return [arc]
    other = 1 - axis
    t = Fraction(first, first - last)
    turn = _nearest(start[axis] + first * t, axis)
    before = _nearest(start[other] + (control[other] - start[other]) * t, other)
    after = _nearest(control[other] + (end[other] - control[other]) * t, other)
    points = (
        (turn, value) if axis == 0 else (value, turn)
        for value in (before, _nearest(before + (after - before) * t, other), after)
    )
    before, corner, after = points
    return [(start, before, corner), (corner, after, end)]


def _half_up(value):
    """Half of a whole coordinate, y down, rounded up."""
    return value // 2


def _nearest(value, axis):
    """A coordinate, y down, rounded to the nearest unit, a half to the right or up."""
    half = Fraction(1, 2)
    return ceil(value - half) if axis else floor(value + half)


def arc_commands(raw):
    """A 26.6 contour of (point, on-curve) pairs as a 28.4 path figure: its start, then lines and cubic curves.

    The driver drops the two lowest bits of each coordinate, y pointing up,
    and turns arcs into cubic curves in integers that truncate toward zero.
    A contour of off-curve points only starts halfway between its last and
    first points, taken before the bits are dropped. None for no points.
    """
    if raw and not any(on for _, on in raw):
        (ax, ay), (bx, by) = raw[-1][0], raw[0][0]
        raw = [((int((ax + bx) / 2), int((ay + by) / 2)), 1), *raw]
    points = [((x >> 2, -(-y >> 2)), on) for (x, y), on in raw]
    expanded = from_on_curve(points, lambda value: int((value + 1) / 2))
    if not expanded:
        return None
    commands = []
    for i, (point, on) in enumerate(expanded):
        start, after_line = expanded[i - 1]
        if on:
            if i and after_line:
                commands.append((start, point))  # Otherwise the curve before ends here.
            continue
        end = expanded[(i + 1) % len(expanded)][0]
        controls = (tuple(int((2 * point[k] + side[k] + 2) / 3) for k in (0, 1)) for side in (start, end))
        commands.append((start, *controls, end))
    return expanded[0][0], tuple(commands)


def arc_polygon(raw):
    """A 26.6 contour of (point, on-curve) pairs as a 28.4 polygon, its arcs flattened as a path's curves are."""
    figure = arc_commands(raw)
    if figure is None:
        return []
    start, commands = figure
    polygon = [start]
    for command in commands:
        polygon += flatten_cubic(command) if len(command) == 4 else [command[1]]
    if len(polygon) > 1 and polygon[-1] == start:
        polygon.pop()
    return polygon


def _integral(contours, scale=(1, 1)):
    """Contours of whole and fractional points, multiplied by ``scale`` across and down, as whole numbers, and how
    many of their units make one of the originals.

    The unit is fine enough for ``_crossings_by_line`` to give each crossing as a whole number: twice the finest
    unit at or below it, plus one if it lies strictly between two. Such numbers keep the crossings' order among
    themselves, against every point and against every pixel centre, so the scan is as exact as with fractions.
    """
    common = 1
    for contour in contours:
        for point in contour:
            for value in point[:2]:
                if type(value) is not int:
                    common = lcm(common, value.denominator)
    across, down = scale[0] * common, scale[1] * common
    whole = [
        [(_times(x, across, common), _times(y, down, common), *arc) for x, y, *arc in contour] for contour in contours
    ]
    longest = 0
    for contour in whole:
        for (x, y, *_), (next_x, next_y, *_) in zip(contour, contour[1:] + contour[:1], strict=True):
            longest = max(longest, abs(next_x - x), abs(next_y - y))
    # Unequal crossings of segments no longer than ``longest`` lie at least 1 / longest**2 apart.
    spread = 2 << 2 * longest.bit_length()
    return [[(x * spread, y * spread, *arc) for x, y, *arc in contour] for contour in whole], spread * common


def _times(value, factor, common):
    """``value`` times ``factor``, a multiple of ``common``, which ``value``'s denominator divides."""
    return value * factor if type(value) is int else value.numerator * (factor // value.denominator)


def _segments(contours):
    """The lines (start, end) and arcs (start, control, end) between the corners of contours; see ``turning_arcs``."""
    segments = []
    for contour in contours:
        for i, (point, following) in enumerate(zip(contour, contour[1:] + contour[:1], strict=True)):
            if len(point) == 3:
                segments.append((contour[i - 1], point, following))
            elif len(following) == 2:
                segments.append((point, following))
    return segments


def _arc_crossings(arc, axis, unit, lines):
    """Where an arc of ``_integral`` points crosses centre ``lines`` of ``axis``, as ``_crossings_by_line`` has them.

    An arc's own end is where it is. In between, a crossing on a pixel centre goes just past it to the hollow side,
    as on Windows: the centre is outside a bowl and inside a notch.
    """
    other = 1 - axis
    start, control, end = arc
    origin, position = start[axis], start[other]
    first, along = control[axis] - origin, control[other] - position
    bend, sweep = end[axis] - control[axis] - first, end[other] - control[other] - along
    rises = end[axis] > origin
    bulges = along * (end[axis] - origin) > (end[other] - position) * first
    if control[2]:
        yield from _coarse_crossings(arc, axis, unit, lines, control[2] * unit)
        return
    # Far more than the error of the square root, and far less than any sample shows.
    aside = max(1, unit >> 20) * (-1 if bulges == rises else 1)
    for line in lines:
        centre = 64 * unit * line + 32 * unit
        if centre in (origin, end[axis]):
            yield position if centre == origin else end[other]
            continue
        root = sqrt(first * first + bend * (centre - origin))
        t = (centre - origin) / (first + (root if rises else -root))
        yield position + round(t * (2 * along + sweep * t)) + aside | 1


def _halved_crossing(arc, axis, unit, line):
    """Where an arc of ``_integral`` points crosses the centre ``line`` of ``axis``, in whole 64ths.

    Windows halves the arc, y up, down to a point on the line, or to one that no half gets closer. It rounds the
    halves' control points down, and the point between them to the nearest, a half down.
    """
    other = 1 - axis
    # Points are along the axis and across it.
    along, across = (-1, 1) if axis else (1, -1)
    start, control, end = (
        (along * ((2 * point[axis] + unit) // (2 * unit)), across * ((2 * point[other] + unit) // (2 * unit)))
        for point in arc
    )
    centre = along * (64 * line + 32)
    while centre not in (start[0], end[0]):
        middle = tuple((a + 2 * b + c + 1) >> 2 for a, b, c in zip(start, control, end, strict=True))
        if middle in (start, end):
            break
        if min(start[0], middle[0]) <= centre <= max(start[0], middle[0]):
            control, end = tuple((a + b) >> 1 for a, b in zip(start, control, strict=True)), middle
        else:
            start, control = middle, tuple((b + c) >> 1 for b, c in zip(control, end, strict=True))
    return across * (end if centre == end[0] else start)[1]


def _stepped_crossing(line, axis, unit, centre):
    """Where a straight ``line`` of ``_integral`` points crosses the ``centre`` line of ``axis``, in whole 64ths.

    Windows steps from the line's start: a half goes away from it.
    """
    start, end = ([(2 * value + unit) // (2 * unit) for value in point] for point in line)
    rise, run = end[axis] - start[axis], end[1 - axis] - start[1 - axis]
    if not rise:
        return start[1 - axis]
    steps = 2 * abs(run * (64 * centre + 32 - start[axis])) + abs(rise)
    return start[1 - axis] + sign(run) * (steps // (2 * abs(rise)))


def _coarse_crossings(arc, axis, unit, lines, grain):
    """``_arc_crossings`` where Windows rounds the arc and the pixel centres to the nearest ``grain`` from the arc's
    start, a half away from it. A centre that is then on the arc is on its outer side, as without."""
    other = 1 - axis
    start, control, end = arc
    signs = [1 if end[k] >= start[k] else -1 for k in (0, 1)]

    def rounded(value, k):
        return (2 * signs[k] * (value - start[k]) + grain) // (2 * grain)

    first, along = rounded(control[axis], axis), rounded(control[other], other)
    rise, run = rounded(end[axis], axis), rounded(end[other], other)
    twice = along * rise - run * first
    bulges = twice > 0
    for line in lines:
        centre = 64 * unit * line + 32 * unit
        if centre in (start[axis], end[axis]):
            yield start[other] if centre == start[axis] else end[other]
            continue
        height = rounded(centre, axis)
        bend = rise - 2 * first
        t = height / (first + sqrt(first * first + bend * height)) if height else 0
        near = round(t * (2 * along + (run - 2 * along) * t))
        # The arc's points have middle**2 == 4 * before * after, as weights of its start, control and end.
        middle, after = near * rise - run * height, along * height - near * first
        outside = middle * middle >= 4 * (twice - middle - after) * after
        reached = near + (outside != bulges)
        yield start[other] + signs[other] * (reached * grain - (grain + unit) // 2)


def _crossings_by_line(segments, axis, unit, *, below=False):
    """Where segments of ``_integral`` points cross the centre lines of ``axis``, with their winding directions:
    lists of them by the line's pixel index. A segment has its lower end and not its upper one, or with ``below``
    the other way round. ``unit`` is the points' to a pixel's 64."""
    other = 1 - axis
    half, whole = 32 * unit, 64 * unit
    found = defaultdict(list)
    for segment in segments:
        p, q = segment[0], segment[-1]
        start, end = p[axis], q[axis]
        if start == end:
            continue
        low, high = (start, end) if start < end else (end, start)
        direction = 1 if end > start else -1
        # Lines from the first centre at or past the lower end (past it with ``below``) to the upper end.
        first = (low - half) // whole + 1 if below else -((half - low) // whole)
        stop = (high - half) // whole + 1 if below else -((half - high) // whole)
        if len(segment) == 3:
            lines = range(first, stop)
            for line, position in zip(lines, _arc_crossings(segment, axis, unit, lines), strict=True):
                found[line].append((position, direction))
            continue
        position, slope = p[other], q[other] - p[other]
        if not slope:
            for line in range(first, stop):
                found[line].append((position, direction))
            continue
        # The crossing is numerator / span; it is given as the even number at or below it, plus one if inexact.
        span = end - start
        numerator = position * span + (whole * first + half - start) * slope
        step = whole * slope
        if span < 0:
            numerator, step, span = -numerator, -step, -span
        span *= 2
        for line in range(first, stop):
            quotient, remainder = divmod(numerator, span)
            found[line].append((2 * quotient + (remainder != 0), direction))
            numerator += step
    return found


def _vertices_by_line(contours, axis, unit):
    """Each contour's vertices on a centre line of ``axis``, as (contour, index), by the line's pixel index."""
    half, whole = 32 * unit, 64 * unit
    found = defaultdict(list)
    for contour in contours:
        for index, point in enumerate(contour):
            line, remainder = divmod(point[axis] - half, whole)
            if remainder == 0:
                found[line].append((contour, index))
    return found


def _touches(vertices, axis):
    """Where contours come to a centre line of ``axis`` and turn back, from the line's ``_vertices_by_line`` with the
    arcs' control points: the first and last position there, whether the contour is at greater coordinates than the
    line, and whether it turns clockwise, y down, or straight back."""
    for contour, index in vertices:
        before, first = contour[index - 1], contour[index]
        if before[axis] == first[axis]:
            continue
        reached = [first]
        for step in range(1, len(contour)):
            after = contour[(index + step) % len(contour)]
            if after[axis] != first[axis]:
                break
            reached.append(after)
        greater = before[axis] > first[axis]
        if greater != (after[axis] > first[axis]):
            continue
        turn = next((point for point in reached if point[:2] != first[:2]), after)
        clockwise = (first[0] - before[0]) * (turn[1] - first[1]) >= (first[1] - before[1]) * (turn[0] - first[0])
        corners = [point[1 - axis] for point in reached if len(point) == 2]
        yield corners[0], corners[-1], greater, clockwise


def _spans(crossings, alternate=False):
    out, winding, start = [], 0, None
    for position, direction in sorted(crossings):
        before = winding
        winding = 1 - winding if alternate else winding + direction
        if not before and winding:
            start = position
        elif before and not winding:
            out.append((start, position))
    return out


def _area(contour):
    """The signed area of a contour of corners and control points: positive if it turns clockwise, y down."""
    return sum(
        x * next_y - next_x * y
        for (x, y, *_), (next_x, next_y, *_) in zip(contour, contour[1:] + contour[:1], strict=True)
    )


def _cut_apart(boxes, axis):
    """Boxes, (least x, least y, greatest x, greatest y, ...), in the groups that gaps along ``axis`` part."""
    groups, reach = [], None
    for box in sorted(boxes, key=lambda box: box[axis]):
        if reach is None or box[axis] > reach:
            groups.append([])
            reach = box[axis + 2]
        groups[-1].append(box)
        reach = max(reach, box[axis + 2])
    return groups


def _by_orientation(contours, closed):
    """An outline's contours in the parts that ``scan_outline`` takes, each with whether it is closed.

    A contour that turns against those around it is a hole in them. One that lies by itself is not.
    """
    areas = [_area(contour) for contour in contours]
    if not any(area < 0 if closed else area > 0 for area in areas):
        return [(contours, closed)]
    boxes = []
    for number, contour in enumerate(contours):
        xs, ys = ([point[axis] for point in contour] for axis in (0, 1))
        boxes.append((min(xs), min(ys), max(xs), max(ys), number))
    parts, groups = {True: [], False: []}, [(boxes, 0, False)]
    while groups:
        group, axis, whole = groups.pop()
        found = _cut_apart(group, axis)
        if len(found) > 1 or not whole:
            # Cut across the other axis next, until neither has a gap.
            groups += [(piece, 1 - axis, len(found) == 1) for piece in found]
            continue
        numbers = [box[-1] for box in group]
        area = sum(areas[number] for number in numbers)
        parts[area > 0 if area else closed] += numbers
    return [([contours[number] for number in sorted(numbers)], way) for way, numbers in parts.items() if numbers]


def _centres(segments, crossed, unit, *, closed, alternate=False):
    """The pixels whose centres are inside ``segments``, or on them if they are ``closed``: the columns by row.
    ``crossed`` is where the segments cross the rows' centres, from ``_crossings_by_line``."""
    half, whole = 32 * unit, 64 * unit
    covered = defaultdict(set)
    # Exact edge centres are owned according to orientation, even on an edge
    # inside another contour. Record them independently of the winding spans.
    mark = set.update if closed else set.difference_update
    for row, crossings in crossed.items():
        for start, end in _spans(crossings, alternate):
            first = (start - half) // whole + 1
            stop = -((half - end) // whole)
            covered[row].update(range(first, stop))
        for position, _ in crossings:
            column, remainder = divmod(position - half, whole)
            if remainder == 0:
                mark(covered[row], (column,))

    # Crossings use half-open edges and skip horizontals. Include every
    # centre-aligned vertex and the full width of each horizontal edge.
    for (x, y, *_), *_, (next_x, next_y, *_) in segments:
        row, remainder = divmod(y - half, whole)
        if remainder == 0:
            left, right = sorted((x, next_x)) if y == next_y else (x, x)
            mark(covered[row], range(-((half - left) // whole), (right - half) // whole + 1))
    return covered


def _without_edges(covered, segments, unit):
    """The ``covered`` pixels without those whose centres are only just inside lines, as unsmoothed text in thin
    PostScript outlines has it. A stretch of a row that would lose all of them keeps the one at its middle, and so does
    one of a column unless it runs along an upright edge. The pixels along level edges all stay.

    An edge takes more the further it leans. What it takes is fitted to Windows' pictures of circles and slanted
    strokes of 8 to 48 pixels; round letters come out a pixel or two off.
    """
    half, whole = 32 * unit, 64 * unit
    rows = _crossings_by_line(segments, 1, unit)
    takes = {}
    for segment in segments:
        (x, y, *_), *_, (next_x, next_y, *_) = segment
        if y != next_y:
            take = min(EDGE_UPRIGHT + Fraction(abs(next_x - x), abs(next_y - y)), EDGE_MOST)
            for row, ((position, _),) in _crossings_by_line([segment], 1, unit).items():
                takes[row, position] = max(take, takes.get((row, position), 0))
    before = {(column, row) for row, columns in covered.items() for column in columns}
    covered = set(before)
    for row, crossings in rows.items():
        for start, end in _spans(crossings):
            first, stop = (start - half) // whole + 1, -((half - end) // whole)
            held = {(column, row) for column in range(first - 1, stop + 1)} & covered
            left, right = start + takes[row, start] * whole, end - takes[row, end] * whole
            kept = {(column, row) for column, _ in held if left <= column * whole + half < right}
            if held and not kept:
                kept = {(floor((left + right) / (2 * whole)), row)}
            covered -= held
            covered |= kept
    for column, crossings in _crossings_by_line(segments, 0, unit).items():
        for start, end in _spans(crossings):
            first, stop = (start - half) // whole + 1, -((half - end) // whole)
            held = {(column, row) for row in range(first - 1, stop + 1)} & before
            if end - start < UPRIGHT * whole and held and not held & covered:
                covered.add((column, floor((start + end) / (2 * whole))))
    for (x, y, *_), *_, (next_x, next_y, *_) in segments:
        if y == next_y:
            left, right, below = min(x, next_x), max(x, next_x), -((half - y) // whole)
            for column in range(-((half - left) // whole), (right - half) // whole + 1):
                sides = {(column, below - 1), (column, below)} & before
                covered |= sides if len(sides) == 1 else set()
    result = defaultdict(set)
    for column, row in covered:
        result[row].add(column)
    return result


def scan_outline(contours, **control):
    """The pixels of ``scan_rows``, as pairs of a column and a row."""
    return {(column, row) for row, columns in scan_rows(contours, **control).items() for column in columns}


def scan_rows(
    contours,
    *,
    closed,
    oriented=False,
    dropout=True,
    stubs=True,
    smart=False,
    postscript=False,
    touched=False,
    thin=False,
    alternate=False,
    scale=(1, 1),
    points=(),
    halved=True,
    room=(0, 0),
):
    """The columns of the pixels in each row that a TrueType outline of 26.6 device points covers, y down.

    Its contours are as in ``turning_arcs``.

    A pixel is covered when its centre lies inside the outline by the nonzero
    rule. A centre exactly on the outline is covered when ``closed`` (the
    font's own orientation) and not when the outline is mirrored. With
    ``oriented`` that is by itself for each part of the outline that turns the
    other way; dropout control goes by the whole outline. It then fills, along
    every row and column centre line, each stretch of interior that holds no
    pixel centre (including vertices that only touch the line, and edges that
    do so unless the outline is mirrored): the pixel to the left or below, or
    the other neighbour when that one lies outside the
    glyph bitmap. A stretch beside a pixel
    already covered is left alone; rows go first, then each column from the
    top. ``dropout`` false skips that step, and ``stubs`` false leaves out the
    stretches at a tip of the glyph (see ``dropout_control``). With ``smart`` the
    pixel is the one whose centre is nearer to the middle of the stretch; "rows"
    leaves the columns' stretches as they are without it. ``postscript``
    is the dropout control of the driver for such outlines, which is smart with exact
    middles, in a glyph bitmap of all pixels that the outline's extent reaches.
    ``scale`` multiplies the points across and down first. ``touched`` is for ``touched_runs`` instead.
    ``thin`` leaves out what ``_without_edges`` does. ``alternate`` goes by the even-odd rule instead.
    ``points`` are more that the glyph bitmap has room for: those off the outline's curves, which ``Contours`` bring.
    A glyph whose bitmap would have no column or no row keeps the stretches at its tips whatever ``stubs`` says.
    ``halved`` is whether ``smart`` finds the ends of stretches as ``_halved_crossing`` and ``_stepped_crossing`` do.
    ``room`` is which way along each axis simulated bold widens the finished glyph, as signs: its bitmap has room there,
    but a pixel that dropout control puts in it is lost.
    """
    points = points or getattr(contours, "points", ())
    if touched:
        covered = defaultdict(set)
        for row, start, stop in touched_runs(contours, scale):
            covered[row].update(range(start, stop))
        return covered
    contours, unit = _integral(contours, scale)
    half, whole = 32 * unit, 64 * unit
    segments = _segments(contours)
    if not segments:
        return {}
    xs = [p[0] for p, *_ in segments]
    ys = [p[1] for p, *_ in segments]
    columns = range(min(xs) // whole - 1, max(xs) // whole + 2)
    rows = range(min(ys) // whole - 1, max(ys) // whole + 2)
    charge_painting(len(rows) * len(segments) // 4)
    covered = defaultdict(set)
    crossed_rows = _crossings_by_line(segments, 1, unit)
    for part, way in _by_orientation(contours, closed) if oriented else [(contours, closed)]:
        if part is contours:
            inside = _centres(segments, crossed_rows, unit, closed=way, alternate=alternate)
        else:
            turned = _segments(part)
            inside = _centres(turned, _crossings_by_line(turned, 1, unit), unit, closed=way, alternate=alternate)
        for row, found in inside.items():
            covered[row] |= found
    if thin:
        covered = _without_edges(covered, segments, unit)
    if not dropout:
        return covered
    # Dropout pixels stay inside the glyph bitmap, whose pixels have centres
    # within the outline's extent (rounded half up in the rasterizer's y-up
    # frame): a choice outside it takes the other neighbour instead.
    xs += (x * scale[0] * unit for x, _ in points)
    ys += (y * scale[1] * unit for _, y in points)
    left, bottom = (min(xs) + 31 * unit) // whole, (max(ys) + half) // whole - 1
    right, top = (max(xs) + half) // whole - 1, (min(ys) + 31 * unit) // whole
    stubs = stubs or right < left or bottom < top
    right, top = max(left, right), min(bottom, top)
    if postscript:
        smart = True
        left, top = min(xs) // whole, min(ys) // whole
        right, bottom = max(left, (max(xs) - 1) // whole), max(top, (max(ys) - 1) // whole)
    corners = [[point for point in contour if len(point) == 2] for contour in contours]
    lines = {
        axis: (
            crossed_rows if axis else _crossings_by_line(segments, axis, unit),
            _crossings_by_line(segments, axis, unit, below=True) if not closed else None,
            _vertices_by_line(corners, axis, unit),
        )
        for axis in (0, 1)
    }

    turns = None if stubs else [_vertices_by_line(contours, axis, unit) for axis in (0, 1)]

    def after(start, end):
        """The pixel after a stretch that holds no pixel centre; None if it holds one.

        On the edge of a mirrored outline a centre is not covered, so a stretch does not hold one at its ends.
        """
        if start < end and not closed:
            pixel = (start - half) // whole + 1
            return None if pixel * whole + half < end else pixel
        pixel = -((half - start) // whole)
        return None if pixel * whole + half <= end else pixel

    @cache
    def crossed(axis, line):
        """Where the outline crosses the centre ``line`` of ``axis``, with the ends of what only touches it if the
        contour turns clockwise there."""
        found = [position for position, _ in lines[axis][0].get(line, ())]
        for first, last, greater, clockwise in _touches(turns[axis].get(line, ()), axis):
            # The crossings have those whose contour is at greater coordinates.
            for position in (first, last):
                if greater and not clockwise:
                    found.remove(position)
                elif clockwise and not greater:
                    found.append(position)
        return found

    def crossings_between(axis, line, pixel):
        """How often the outline crosses the centre ``line`` of ``axis`` between the centres of a pixel and the one
        before it, or on one of them."""
        return sum((pixel - 1) * whole + half <= position <= pixel * whole + half for position in crossed(axis, line))

    def stub(axis, line, pixel):
        """Whether the glyph ends beside a stretch on ``line``: of the square between its two pixel centres and those
        of the next line either way, the outline crosses the other three sides less than twice."""
        return any(
            crossings_between(axis, beside, pixel)
            + sum(crossings_between(1 - axis, side, max(line, beside)) for side in (pixel - 1, pixel))
            < 2
            for beside in (line - 1, line + 1)
        )

    @cache
    def whole_crossings(axis):
        """Where segments cross centre lines of ``axis``, by the line and the position, in the whole 64ths that smart
        dropout control has for it."""
        found = {}
        for segment in segments:
            for line, crossings in _crossings_by_line([segment], axis, unit).items():
                for position, _ in crossings:
                    if halved:
                        crossing = _halved_crossing if len(segment) == 3 else _stepped_crossing
                        found[line, position] = crossing(segment, axis, unit, line)
                    else:
                        found[line, position] = (position + (unit // 2 if len(segment) == 2 else 0)) // unit
        return found

    def beyond(axis, line, start, end, pixel):
        """Twice how far the middle of a stretch on ``line`` is beyond the border of a pixel and the one before it, in
        64ths. The ends are whole ones, as ``whole_crossings`` has them."""
        if postscript:
            return start + end - 2 * whole * pixel
        ends = whole_crossings(axis)
        return sum(ends.get((line, end), (end + unit // 2) // unit) for end in (start, end)) - 128 * pixel

    for row in rows:
        for start, end in sorted(
            _dropout_spans(whole * row + half, 1, *lines[1], row, closed=closed, alternate=alternate)
        ):
            first = after(start, end)
            if first is None or not stubs and stub(1, row, first):
                continue
            if covered[row].isdisjoint((first - 1, first)):
                chosen = first if smart and beyond(1, row, start, end, first) > 0 else first - 1
                if chosen < left:
                    chosen = first if room[0] >= 0 else None
                elif chosen > right:
                    chosen = first - 1 if room[0] <= 0 else None
                if chosen is not None:
                    covered[row].add(chosen)
    for column in columns:
        for start, end in sorted(
            _dropout_spans(whole * column + half, 0, *lines[0], column, closed=closed, alternate=alternate)
        ):
            first = after(start, end)
            if first is None or not stubs and stub(0, column, first):
                continue
            if column not in covered[first - 1] and column not in covered[first]:
                chosen = first - 1 if smart is True and beyond(0, column, start, end, first) < 0 else first
                if chosen < top:
                    chosen = first if room[1] >= 0 else None
                elif chosen > bottom:
                    chosen = first - 1 if room[1] <= 0 else None
                if chosen is not None:
                    covered[chosen].add(column)
    return covered


def smoothed_mask(
    contours,
    smoothing,
    *,
    closed,
    rows=1,
    bold=(0, 0),
    window=None,
    covering=None,
    repeats=0,
    **control,
):
    """An upright glyph's mask in "cleartype" or "gray" ``smoothing``, from its contours of 26.6 device points, y down:
    its size, the offset of its first pixel and its levels. GDI scans the outline more finely than the pixels (see
    ``smoothing``), by the rules of ``scan_outline``; ClearType ``rows`` times a pixel down. Simulated bold smears it by
    ``bold`` (see ``sampled_bold``), that of PostScript outlines by ``repeats`` pixels to the right, and it is cut to
    a ``window`` of columns (see ``cleartype_levels``). ``covering`` is for ``gray_levels``."""
    across, down = (GRAY_SAMPLES, GRAY_SAMPLES) if smoothing == "gray" else (CLEARTYPE_SAMPLES, rows)
    if smoothing == "cleartype" and control.get("smart"):
        control["smart"] = "rows"  # As the small ClearType text of real files has it.
    runs = covered_runs(contours, closed=closed, scale=(across, down), **control)
    if repeats:
        runs, window = smeared_samples(runs, repeats, window), None
    if smoothing == "gray":
        return gray_levels(runs, bold, window, covering)
    return cleartype_levels(runs, rows, bold, window)


def rounded_over(extent, samples):
    """A turned glyph's bitmap corner in whole pixels, as the driver gives it to GDI: the extent in finer samples
    over ``samples`` in 16.16 (half added, truncated), then rounded half up.

    The driver's ClearType bitmap starts at the pixel holding the extent's corner: across, its left edge rounded
    down; down, the top edge of the outline's extent, rounded half up, y up, over the rows a pixel rounded up. For a
    glyph turned off the axes GDI places it by this quotient instead, which can put it a pixel to the right or a row
    lower."""
    quotient = extent * 65536 + samples // 2
    quotient = quotient // samples if quotient >= 0 else -(-quotient // samples)
    return ((quotient >> 15) + 1) >> 1


def touched_runs(contours, scale=(1, 1)):
    """The pixels that any of an outline of lines lies in, as the runs of ``covered_runs``."""
    contours, unit = _integral(contours, scale)
    whole = 64 * unit
    edges = [
        (*start[::-1], *end[::-1], 1) if start[1] < end[1] else (*end[::-1], *start[::-1], -1)
        for start, end in _segments(contours)
        if start[1] != end[1]
    ]
    if not edges:
        return []
    top, bottom = min(edge[0] for edge in edges), max(edge[2] for edge in edges)
    charge_painting((bottom - top) // whole * len(edges) // 4)
    # Between two of these heights no edge starts or ends, and all of it is in one row.
    heights = {height for edge in edges for height in (edge[0], edge[2])}
    heights.update(range((top // whole + 1) * whole, bottom, whole))
    edges.sort(reverse=True)
    active, pieces = [], defaultdict(list)
    for high, low in pairwise(sorted(heights)):
        active = [edge for edge in active if edge[2] > high]
        while edges and edges[-1][0] == high:
            active.append(edges.pop())
        crossings = []
        for y, x, next_y, next_x, direction in active:
            down = next_y - y
            ends = [x * down + (next_x - x) * (height - y) for height in (high, low)]
            crossings.append(
                (sum(ends) / down, min(ends) // (down * whole), -(-max(ends) // (down * whole)), direction)
            )
        winding = 0
        for _, first, stop, direction in sorted(crossings):
            if not winding:
                start = first
            winding += direction
            if not winding:
                pieces[high // whole].append((start, stop))
    return _merged(pieces)


def covered_runs(contours, *, closed, oriented=False, dropout=True, touched=False, scale=(1, 1), **control):
    """``scan_outline``'s pixels as runs along each row: (row, first column, column after the last).

    Without dropout control a closed outline's runs come straight from its
    spans, its centres on edges and its centre-aligned horizontal edges, so
    that a large glyph costs its rows and not its pixels.
    """
    if touched:
        return touched_runs(contours, scale)
    if oriented and not dropout:
        parts = _by_orientation(contours, closed)
        if len(parts) > 1:
            pieces = defaultdict(list)
            for part, way in parts:
                for row, start, stop in covered_runs(part, closed=way, dropout=False, scale=scale):
                    pieces[row].append((start, stop))
            return _merged(pieces)
        ((contours, closed),) = parts
    if dropout or not closed:
        rows = scan_rows(contours, closed=closed, oriented=oriented, dropout=dropout, scale=scale, **control)
        runs = []
        for row in sorted(rows):
            found, at = sorted(rows[row]), 0
            while at < len(found):
                # Along a run a column is as far ahead of its place in the row.
                start = found[at]
                at = bisect_right(range(len(found)), start - at, at, key=lambda place: found[place] - place)  # noqa: B023
                runs.append((row, start, found[at - 1] + 1))
        return runs
    contours, unit = _integral(contours, scale)
    half, whole = 32 * unit, 64 * unit
    segments = _segments(contours)
    if not segments:
        return []
    ys = [p[1] for p, *_ in segments]
    charge_painting((max(ys) - min(ys)) // whole * len(segments) // 4)
    pieces = defaultdict(list)
    for row, line in _crossings_by_line(segments, 1, unit).items():
        for start, end in _spans(line):
            pieces[row].append(((start - half) // whole + 1, -((half - end) // whole)))
        for position, _ in line:
            column, remainder = divmod(position - half, whole)
            if remainder == 0:
                pieces[row].append((column, column + 1))
    for (x, y, *_), *_, (next_x, next_y, *_) in segments:
        row, remainder = divmod(y - half, whole)
        if remainder == 0:
            left, right = sorted((x, next_x)) if y == next_y else (x, x)
            pieces[row].append((-((half - left) // whole), (right - half) // whole + 1))
    return _merged(pieces)


def _merged(pieces):
    """The runs of ``covered_runs`` from the pieces of them in each row, which can overlap or be empty."""
    runs = []
    for row in sorted(pieces):
        merged = []
        for start, stop in sorted(pieces[row]):
            if stop <= start:
                continue
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], stop)
            else:
                merged.append([start, stop])
        runs += [(row, start, stop) for start, stop in merged]
    return runs


def sampled_bold(strength, matrix=(1, 0, 0, -1)):
    """How far simulated bold smears a smoothed glyph through a ``matrix`` (as ``TransformedFont`` has it) along the
    device axes, as (pixels right, rows of samples down) for ``smoothed_mask``. ``strength`` is the bold's whole
    pixels, from the em. See ``smoothing``.

    The samples are smeared a pixel more than the strength along the glyph's x axis and the strength along its y
    axis, whichever ways they lie on the device: the driver takes those of the nearest quarter turn, so a slant
    such as a simulated italic's smears as upright. Rows of samples, not of pixels, count the reach down.
    """
    a, b, c, d = (0 if not value else 1 if value > 0 else -1 for value in matrix)
    across = a * (strength + 1) if a else b * strength
    down = c * (strength + 1) if c else d * strength
    return across, down


def offset_contours(contours, scale, offsets):
    """Contours in font units after the first step of ``scale``, as (x, y, on-curve) points.

    The points of a component are scaled without its offset, which is scaled
    by itself and may be rounded: see ``TransformedFont._component_offsets``.
    """
    return [
        [(scale.across(u - ax) + x, scale.up(v - ay) + y, on) for (u, v), on in contour]
        for contour, (ax, ay, x, y) in zip(contours, chain(offsets or (), repeat((0, 0, 0, 0))), strict=False)
    ]


def scaled_contours(raw, scale, offsets=None, *, rows=None, gray=False):
    """Contours in font units, y up, through the driver's ``scale`` as 26.6 contours, y down: see ``offset_contours``
    and ``scan_contours``."""
    stage = offset_contours(raw, scale, offsets)
    raw = ([(scale.place(x, y), on) for x, y, on in contour] for contour in stage)
    return scan_contours(raw, rows, gray=gray)


def device_contours(outline, slant=0, *, rows=None, gray=False):
    """A FreeType outline of 26.6 points, y up, as contours, y down: see ``scan_contours``.

    ``slant`` is the 16.16 slope of simulated italic, where the outline is still upright.
    """
    raw = ([((x + fix_mul(y, slant), -y), on) for (x, y), on in contour] for contour in raw_contours(outline))
    return scan_contours(raw, rows, gray=gray)


def _dropout_spans(value, axis, crossings, crossings_below, vertices, line, *, closed, alternate=False):
    """Interior stretches along the centre line ``value`` of ``axis``, pixel ``line``, with vertices and ``closed``
    edges that only touch it, from the line's crossings (``_crossings_by_line``) and vertices (``_vertices_by_line``).

    A vertex's stretch is empty.
    """
    found = _spans(crossings.get(line, []), alternate)
    if not closed:
        # What is on one side of the line only has an edge on it.
        others = _spans(crossings_below.get(line, []), alternate)
        if others != found:
            found = [
                (max(start, first), min(end, last))
                for start, end in found
                for first, last in others
                if max(start, first) <= min(end, last)
            ]
    other = 1 - axis
    for contour, index in vertices.get(line, ()):
        point, following = contour[index], contour[(index + 1) % len(contour)]
        before, after = contour[index - 1][axis], following[axis]
        end = point
        if after == value and len(contour) > 2:
            if not closed:
                continue
            end, after = following, contour[(index + 2) % len(contour)][axis]
        if (before - value) * (after - value) > 0:
            found.append(tuple(sorted((point[other], end[other]))))
    return found
