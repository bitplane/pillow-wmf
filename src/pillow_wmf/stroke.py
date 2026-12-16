"""Solid GDI strokes: realized polygonal pens and cosmetic grid lines.

The pen is realized once from the mapping. Every wide segment then uses the
same support-vertex sweep, independent of its slope or the mapping scale.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from math import floor, hypot, isfinite, nan

from .gdi_math import circle_control
from .geometry import Point, Polygon, StrokeSegment, charge_geometry_points, flatten_cubic
from .mapping import CONVERSION_LIMIT, fixed
from .numeric import float32

# Native circular pen silhouettes, in half-pixel units. Only one half is
# stored; each opposite vertex is its exact negation. These are pen shapes,
# shared by all slopes and primitives, not raster masks stamped along a line.
_SMALL_PENS = {
    1: ((1, 0), (0, -1)),
    2: ((2, 0), (1, -2), (-1, -2)),
    3: ((3, -1), (1, -3), (-1, -3), (-3, -1)),
    4: ((4, -1), (3, -3), (1, -4), (-1, -4), (-3, -3), (-4, -1)),
    5: ((5, -1), (4, -3), (3, -4), (1, -5), (-1, -5), (-3, -4), (-4, -3), (-5, -1)),
    6: ((6, -1), (5, -3), (3, -5), (1, -6), (-1, -6), (-3, -5), (-5, -3), (-6, -1)),
}

# Cosmetic CreatePen styles, in device pixels: alternating foreground and gap.
_DASHES = {
    1: (18, 6),
    2: (3, 3),
    3: (9, 6, 3, 6),
    4: (9, 3, 3, 3, 3, 3),
}


def dash_is_foreground(style: int, position: int) -> bool:
    pattern = _DASHES[style]
    phase = position % sum(pattern)
    for index, length in enumerate(pattern):
        if phase < length:
            return index % 2 == 0
        phase -= length
    raise AssertionError("Dash phase outside pattern")


@dataclass(frozen=True)
class PenGeometry:
    vertices: tuple[Point, ...]
    cosmetic: bool
    expanded: bool = False


def realize_pen(width: int, scale_x=1, scale_y=1, *, geometric=False, hairline=True) -> PenGeometry:
    """Realize CreatePen width in device space, including the hairline rule.

    Without ``hairline`` a pen is never cosmetic, as an ExtCreatePen geometric
    one, but otherwise realized as a CreatePen one.
    """
    diameters = tuple(fixed(width * abs(scale)) for scale in (scale_x, scale_y))
    cosmetic = hairline and not geometric and diameters[0] < 24
    circular = abs(scale_x) == abs(scale_y) if geometric else diameters[0] == diameters[1]
    # Hairline eligibility and small circular outlines use the 28.4 diameter;
    # rounding the original scale directly misses the half-sixteenth band
    # immediately below each half-pixel boundary.
    table_width = (diameters[0] + 8) // 16
    table_pen = cosmetic or (circular and table_width <= 6)
    if table_pen:
        half = [(x * 8, y * 8) for x, y in _SMALL_PENS[1 if cosmetic else max(1, table_width)]]
    else:
        # Preserve the orientation of the first transformed basis vector.
        # The other radius has that same sign so the contour stays CCW.
        sign = 1 if scale_x >= 0 else -1
        if geometric:

            def half_fixed(value):
                # Transform the full signed basis to 28.4 first, then halve
                # away from zero. Scaling a positive radius is not equivalent.
                full = floor(value + 0.5) if abs(value) < CONVERSION_LIMIT else 0
                return (full + (full >= 0)) // 2

            rx = half_fixed(width * scale_x * 16)
            ry = sign * abs(half_fixed(-width * scale_y * 16))
        else:
            # Quantize the full diameter before halving outward.
            rx, ry = (sign * ((diameter + 1) // 2) for diameter in diameters)
        # bThicken uses bounded integer products: half-basis components must
        # fit in 12 bits. Larger pens retain their ordinary cubic silhouette,
        # including subpixel minor axes, rather than being thickened.
        thicken = not geometric and max(abs(rx), abs(ry)) < 4096 and min(abs(rx), abs(ry)) <= 4
        if thicken:
            rx, ry = (sign * max(8, abs(radius)) for radius in (rx, ry))
            # A collapsed CreatePen axis selects a diamond, not a cubic
            # ellipse enlarged to the minimum thickness. Retain the same
            # half-contour seam layout used by the ordinary pen constructor.
            half = [(rx, 0), (0, -ry), (-rx, 0)]
        else:
            return ellipse_pen((rx, 0), (0, -ry))
    if not table_pen:
        charge_geometry_points(2 * len(half))
    return PenGeometry(tuple(half + [(-x, -y) for x, y in half]), cosmetic, expanded=not table_pen)


def ellipse_pen(first: Point, second: Point) -> PenGeometry:
    """A cubic elliptical pen on two 28.4 radius vectors, counter-clockwise.

    The semicircle runs from ``first`` through ``second`` to ``-first``. Both
    quarters are flattened outward from the ``first`` axis, the second one
    reversed into place, so the pen is symmetric about that axis.
    """

    def control(vector):
        return tuple(circle_control(value, upward=True) for value in vector)

    def add(a, b):
        return (a[0] + b[0], a[1] + b[1])

    opposite = (-first[0], -first[1])
    first_handle, second_handle = control(first), control(second)
    handle_back = (-first_handle[0], -first_handle[1])
    half = [first]
    half += flatten_cubic((first, add(first, second_handle), add(first_handle, second), second))
    back = flatten_cubic((opposite, add(opposite, second_handle), add(second, handle_back), second))
    half += list(reversed([opposite, *back]))[1:]
    # Keep the semicircle's terminal vertex: reflection duplicates both
    # seam vertices. Native contour traversal visits those duplicates;
    # they matter when rounded body support differs from the pen vertex.
    charge_geometry_points(2 * len(half))
    return PenGeometry(tuple(half + [(-x, -y) for x, y in half]), False, expanded=True)


def turns_left(first: Point, second: Point) -> bool:
    """Whether a direction lies to the left of another one on the screen. Collinear ones do not."""
    if (second[0] ^ first[0] ^ second[1] ^ first[1]) < 0:
        return (first[0] < 0) != (second[1] < 0)
    return first[0] * second[1] < second[0] * first[1]


def _vectors(width: int, matrix) -> tuple[list[int], list[int]] | None:
    """The pen's diameters (width, 0) and (0, -width) in 28.4, where a component cannot convert.

    Each component is the float32 sum of its two float32 products through
    the 28.4 matrix. One that is infinite, NaN or too large keeps its logical
    value, read as 28.4. A row of the matrix that the scale to 28.4 takes
    past float32 leaves neither of its entries usable: a pen under (-1, 0,
    1.7e38, -1) is the least pen, as one through a row of NaNs is. None where
    every component converts.
    """
    rows = [[float32(16 * value) for value in row] for row in (matrix[:2], matrix[2:])]
    (m11, m12), (m21, m22) = (row if all(map(isfinite, row)) else [nan, nan] for row in rows)
    vectors, failed = [], False
    for x, y in ((width, 0), (0, -width)):
        vector = []
        for logical, a, b in ((x, m11, m21), (y, m12, m22)):
            value = float32(float32(y * b) + float32(x * a))
            converts = abs(value) < CONVERSION_LIMIT
            failed |= not converts
            vector.append(fixed(value / 16) if converts else logical)
        vectors.append(vector)
    return tuple(vectors) if failed else None


def _thickened(first, second) -> PenGeometry | None:
    """A pen whose ellipse is a quarter pixel or less across, as GDI thickens it; None for others.

    ``first`` and ``second`` are the pen's 28.4 diameters. Halved, the longer
    one, or half a pixel along x if it is shorter, keeps its length; across
    it the pen is half a pixel, along the device axis nearest its normal.
    """
    halves = [tuple((value + (value >= 0)) >> 1 for value in vector) for vector in (first, second)]
    if any(abs(value) >= 4096 for vector in halves for value in vector):
        return None
    (ax, ay), (bx, by) = halves
    across = ay * bx - by * ax
    lengths = ax * ax + ay * ay, bx * bx + by * by
    major, length = (halves[0], lengths[0]) if lengths[0] > lengths[1] else (halves[1], lengths[1])
    if length * 16 < across * across:
        return None
    if length < 64:
        major = (8, 0)
    mx, my = major
    if abs(my) <= mx:
        minor = (0, -8)
    elif abs(mx) <= -my:
        minor = (-8, 0)
    elif abs(my) <= -mx:
        minor = (0, 8)
    else:
        minor = (8, 0)
    half = [major, minor, (-mx, -my)]
    charge_geometry_points(2 * len(half))
    return PenGeometry(tuple(half + [(-x, -y) for x, y in half]), False, expanded=True)


def realize_transformed_pen(width: int, mapping, *, geometric: bool = False) -> PenGeometry:
    """Realize a pen under a rotating or shearing world transform.

    A uniform rotation keeps the device-aligned small pens, scaled by
    ``mapping.rotated_pen_scale``. Wider pens, and every pen under a
    transform that does not keep circles round, are cubic ellipses on the
    transformed logical radius vectors, each component's full diameter
    rounded to 28.4 and halved outward. Under such a transform a CreatePen
    pen is a hairline when its transformed x diameter is below 1.5 pixels;
    a geometric pen never is. An ellipse a quarter pixel or less across is
    thickened to half a pixel; see ``_thickened``.
    """
    m11, m12, m21, m22 = (float(value) for value in mapping.device_world[:4])
    if not width:
        return realize_pen(0)
    # The diameters (width, 0) and (0, -width) in 28.4. A component that
    # cannot convert, as through an infinite or NaN entry, keeps its logical
    # value, read as 28.4, for GDI converts them in place.
    vectors = _vectors(width, (m11, m12, m21, m22))
    if vectors is not None:
        across, (x, y) = vectors
        down = [-x, -y]
        scale = tuple(Fraction(floor(hypot(*pair)), 16 * width) for pair in zip(across, down, strict=True))
    else:
        # GDI compares the pen's two diameters once they are rounded to 28.4.
        across, down = ([fixed(width * value) for value in row] for row in ((m11, m12), (m21, m22)))
        scale = None
    if across in ([down[1], -down[0]], [-down[1], down[0]]):
        pen = realize_pen(width, *(scale or mapping.rotated_pen_scale(width)))
        if not pen.expanded:
            return pen
    elif not geometric and fixed(width * hypot(m11, m12)) < 24:
        return realize_pen(1)
    elif (thickened := _thickened(across, [-down[0], -down[1]])) is not None:
        return thickened

    def radius(value):
        diameter = fixed(abs(value))
        return (1 if value >= 0 else -1) * ((diameter + 1) // 2)

    def halve(value):
        return (value + (value >= 0)) >> 1

    if vectors is not None:
        first = halve(across[0]), halve(across[1])
        second = halve(-down[0]), halve(-down[1])
    else:
        first = radius(width * m11), radius(width * m12)
        second = radius(-width * m21), radius(-width * m22)
    if not turns_left(first, second):
        # Under a mirroring transform. The vertices of a pen always run the same way round.
        second = -second[0], -second[1]
    return ellipse_pen(first, second)


def wrapped_frame(width, height):
    """The frame sizes GDI draws: it doubles them in 32 bits, where the largest wrap to small ones."""
    return tuple(abs((2 * abs(size) + 2**31) % 2**32 - 2**31) // 2 for size in (width, height))


def frame_footprint(width, height, scale_x, scale_y):
    """Rectangular frame support realized through GDI's geometric pen."""
    width, height = wrapped_frame(width, height)
    if not width or not height:
        return 0, 0

    radius = max(width, height)
    scale_x = float32(float32(width / radius) * float32(scale_x))
    scale_y = float32(float32(height / radius) * float32(scale_y))
    pen = realize_pen(2 * radius, scale_x, scale_y, geometric=True)
    half = pen.vertices[: len(pen.vertices) // 2]
    extreme = min if half[0][0] >= 0 else max
    vertical_index = extreme(range(len(half)), key=lambda index: half[index][1])
    indices = (0, vertical_index)
    supports = []
    for axis, index in enumerate(indices):
        for step in range(1, len(pen.vertices)):
            adjacent = (index + step) % len(pen.vertices)
            if pen.vertices[adjacent] != pen.vertices[index]:
                break
        else:
            return 0, 0
        value = pen.vertices[index][axis]
        delta = value - pen.vertices[adjacent][axis]
        # The native normal/pen-edge intersection rounds its midpoint and
        # interpolation separately. An odd positive edge delta consequently
        # advances the endpoint by one fixed unit.
        value = value - (delta >> 1) + (1 if delta >= 0 else -1) * ((abs(delta) + 1) // 2)
        supports.append(Fraction(abs(_body(value, miter=axis == 0)), 16))
    return tuple(supports)


def _support_index(pen: PenGeometry, dx: int, dy: int) -> int:
    if dx == dy == 0:
        dx = 1
    vertices = pen.vertices
    half = len(vertices) // 2

    # Native support selection bisects edge cross-product signs on a stored
    # semicircle, bracketed by reflected seam neighbours. A global maximum
    # is not equivalent when fixed-point flattening produces collinear edges.
    terminal = int(vertices[half - 1] == vertices[half])
    count = half - terminal

    def point(index):
        return vertices[half + count - 1] if index == 0 else vertices[index - 1]

    def negative_edge(index):
        a, b = point(index), point(index + 1)
        return dx * (b[1] - a[1]) - dy * (b[0] - a[0]) < 0

    negative = negative_edge(0)
    low, high = 0, count
    while high - low > 1:
        middle = (low + high) // 2
        if negative_edge(middle) == negative:
            low = middle
        else:
            high = middle
    return high - 1 + (0 if negative else half)


def _body(value, *, miter=False):
    # Direct GDI mitered frames own horizontal half-step ties inward;
    # other support coordinates own them outward on the half-pixel grid.
    return (1 if value >= 0 else -1) * ((abs(value) + (3 if miter else 4)) // 8) * 8


def _cap(value, origin: Point):
    # Native cap contours inset by one fixed unit only at integer centers.
    # All 255 fractional phases retain the realized pen vertices unchanged.
    inset = origin[0] % 16 == origin[1] % 16 == 0
    return value - (1 if value > 0 else -1 if value < 0 else 0) * inset


def widen_segment(segment: StrokeSegment, pen: PenGeometry, *, cap_start=True, cap_end=True, miter=False) -> Polygon:
    """Construct a stroke body and requested endpoint caps in 28.4 units."""
    vertices = pen.vertices
    half = len(vertices) // 2
    index = _support_index(pen, *segment.direction)

    outline = []
    for origin, cap in ((segment.start, cap_start), (segment.end, cap_end)):
        for offset in range(half + 1) if cap else (0, half):
            position = (index + offset) % len(vertices)
            # Forward cap enumeration excludes each half's terminal sentinel.
            if offset not in (0, half) and vertices[position] == vertices[(position + 1) % len(vertices)]:
                continue
            x, y = vertices[position]
            x, y = (_body(x, miter=miter), _body(y)) if offset in (0, half) else (_cap(x, origin), _cap(y, origin))
            if pen.expanded and offset not in (0, half):
                charge_geometry_points()
            outline.append((origin[0] + x, origin[1] + y))
        index = (index + half) % len(vertices)
    return outline


def join_outline(first: StrokeSegment, second: StrokeSegment, pen: PenGeometry, *, miter=False) -> Polygon:
    """Cover the exterior turn between two incident stroke bodies."""
    vertex = first.end
    dx1, dy1 = first.direction
    dx2, dy2 = second.direction
    turn = dx1 * dy2 - dy1 * dx2
    # Zero cross product can mean straight ahead or a 180-degree reversal.
    # A round reversal walks half the pen contour, just like any other turn.
    if not turn and (dx1 * dx2 + dy1 * dy2 >= 0 or miter):
        return []
    # Compare the signed products before their magnitudes. In particular,
    # a zero product retains the signs of its factors: axial reversals can
    # turn either way despite having the same zero determinant. Choosing
    # that direction also chooses ownership of the half-contour seams.
    negative_first = (dx1 < 0) != (dy2 < 0)
    negative_second = (dy1 < 0) != (dx2 < 0)
    clockwise = negative_first if negative_first != negative_second else turn < 0
    vertices = pen.vertices
    count = len(vertices)
    i = (_support_index(pen, dx1, dy1) + (count // 2 if clockwise else 0)) % count
    j = (_support_index(pen, dx2, dy2) + (count // 2 if clockwise else 0)) % count
    start = tuple(vertex[axis] + _body(vertices[i][axis], miter=miter and axis == 0) for axis in (0, 1))
    end = tuple(vertex[axis] + _body(vertices[j][axis], miter=miter and axis == 0) for axis in (0, 1))
    outline = [vertex, start]
    if miter:
        t = Fraction((end[0] - start[0]) * dy2 - (end[1] - start[1]) * dx2, turn)
        outline.append((start[0] + dx1 * t, start[1] + dy1 * t))
    else:
        step = 1 if clockwise else -1
        while i != j:
            i = (i + step) % count
            if i != j:
                # The reverse walker visits terminal sentinels; the forward
                # walker starts the next half at its head instead.
                if step > 0 and vertices[i] == vertices[(i + 1) % count]:
                    continue
                if pen.expanded:
                    charge_geometry_points()
                outline.append((vertex[0] + _cap(vertices[i][0], vertex), vertex[1] + _cap(vertices[i][1], vertex)))
    outline.append(end)
    return outline


def line_outline(start: Point, end: Point, width: int, scale_x, scale_y) -> Polygon:
    """Device-integer convenience entry point for diagnostic path probes."""
    return widen_segment(
        StrokeSegment.line((start[0] * 16, start[1] * 16), (end[0] * 16, end[1] * 16)),
        realize_pen(width, scale_x, scale_y),
    )


def _inside_diamond(x: int, y: int, dx: int, dy: int, radius: int = 8) -> bool:
    """Legacy GIQ membership, with offsets and diamond radius in the same units."""
    distance = abs(x) + abs(y)
    return distance < radius or (
        distance == radius
        and (
            (x == 0 and y == radius)
            or (y == 0 and x == (-radius if dx == dy else radius))
            or (y > 0 and (dx == dy and x < 0 or dx == -dy and x > 0))
        )
    )


def _cosmetic_pixel(start: Point, end: Point, value: int):
    """Return the GIQ pixel at one major coordinate, without surface clipping."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    if dx == dy == 0:
        return None
    transpose = abs(dy) > abs(dx)
    major, minor = (1, 0) if transpose else (0, 1)
    delta = end[major] - start[major]
    numerator = start[minor] * delta + (value * 16 - start[major]) * (end[minor] - start[minor])
    # Nearest minor pixel, with half ties rounded down: ceil(numerator / (16 * delta) - 1/2).
    other = -((8 * delta - numerator) // (16 * delta))
    x, y = (other, value) if transpose else (value, other)
    offset_x, offset_y = start[0] - x * 16, start[1] - y * 16
    if _inside_diamond(offset_x + dx, offset_y + dy, dx, dy):
        return None

    # In u=x+y and v=x-y the diamond is a square. Express both axes' entry
    # and exit times over one positive denominator so comparisons stay exact.
    du, dv = dx + dy, dx - dy
    u_den, v_den = abs(du) or 1, abs(dv) or 1
    denominator = u_den * v_den
    enter, leave = 0, None
    for origin, change, scale in ((offset_x + offset_y, du, v_den), (offset_x - offset_y, dv, u_den)):
        if not change:
            if abs(origin) > 8:
                return None
            continue
        if change < 0:
            origin = -origin
        lower, upper = (-8 - origin) * scale, (8 - origin) * scale
        enter = max(enter, lower)
        leave = upper if leave is None else min(leave, upper)
    # A nonzero segment crosses at least one axis. Its exit must be on the segment.
    if enter > leave or leave > denominator:
        return None
    # Test the midpoint at time (enter + leave) / (2 * denominator).
    midpoint = enter + leave
    scale = 2 * denominator
    if _inside_diamond(offset_x * scale + dx * midpoint, offset_y * scale + dy * midpoint, dx, dy, 8 * scale):
        return x, y
    return None


def cosmetic_span(start: Point, end: Point) -> range:
    """Unclipped, directed major-axis pixel span, in constant time.

    Only endpoint diamonds can shorten the span; interior grid intersections
    each own a pixel. This counts style steps even when the whole line is off
    screen, without enumerating arbitrarily distant coordinates.
    """
    major = int(abs(end[1] - start[1]) > abs(end[0] - start[0]))
    lower, upper = sorted((start[major] // 16, end[major] // 16))
    first = next((v for v in range(lower - 1, lower + 3) if _cosmetic_pixel(start, end, v) is not None), None)
    last = next((v for v in range(upper + 1, upper - 3, -1) if _cosmetic_pixel(start, end, v) is not None), None)
    if first is None or last is None:
        return range(0)
    return range(first, last + 1) if end[major] >= start[major] else range(last, first - 1, -1)


def cosmetic_line(start: Point, end: Point, width: int, height: int, *, span: range | None = None):
    """GIQ coverage for a 28.4 segment, including fractional curve vertices.

    Choose the closest minor-coordinate pixel at each major grid intersection
    (ties to the smaller coordinate). A pixel is emitted when the segment exits
    its half-pixel diamond. Endpoint ownership uses the legacy GIQ boundary
    rules (including slope +/-1 edges), not a blanket start/end convention.
    Bounds restrict grid enumeration without changing the original line.
    """
    span = cosmetic_span(start, end) if span is None else span
    if not span:
        return
    major = int(abs(end[1] - start[1]) > abs(end[0] - start[0]))
    minor = 1 - major
    major_extent, minor_extent = (height, width) if major else (width, height)
    first = max(0, min(span[0], span[-1]))
    stop = min(major_extent, max(span[0], span[-1]) + 1)

    # The span settles both endpoint diamonds. Every interior grid crossing
    # owns the nearest minor pixel. Keep the denominator positive so adding
    # half a pixel minus one numerator unit rounds exact ties down.
    major_delta = abs(end[major] - start[major])
    minor_delta = span.step * (end[minor] - start[minor])
    denominator = 16 * major_delta
    numerator = (start[minor] + 8) * major_delta - 1 + (16 * first - start[major]) * minor_delta
    increment = 16 * minor_delta
    for value in range(first, stop):
        other = numerator // denominator
        if 0 <= other < minor_extent:
            yield (other, value) if major else (value, other)
        numerator += increment
