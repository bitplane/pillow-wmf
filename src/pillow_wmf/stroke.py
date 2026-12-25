"""Solid GDI strokes: realized polygonal pens and cosmetic grid lines.

The pen is realized once from the mapping. Every wide segment then uses the
same support-vertex sweep, independent of its slope or the mapping scale.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from fractions import Fraction
from math import floor, hypot

from .budget import charge_geometry_points
from .gdi_math import circle_control
from .geometry import Point, flatten_cubic
from .mapping import CONVERSION_LIMIT, IDENTITY_TRANSFORM, fixed, round_half_away
from .numeric import float32, int32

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

# The largest 28.4 coordinate of a wide stroke's bounds, just short of a quarter of the 32-bit range.
_MOST_FIXED = 0x3FFFFFFE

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


def is_hairline(width: int, mapping) -> bool:
    """Whether a CreatePen pen of this width draws one-pixel lines.

    It does below a pixel and a half along x, and with a world transform only
    if it is as narrow along y. One too wide along x to convert does too.
    """
    across, down = (width * abs(scale) for scale in mapping.linear_scale)
    if fixed(across) >= 24:
        return False
    return mapping.world == IDENTITY_TRANSFORM or fixed(down) < 24 or across * 16 >= CONVERSION_LIMIT


def realize_pen(width: int, scale_x=1, scale_y=1, *, geometric=False, hairline=True) -> PenGeometry:
    """Realize CreatePen width in device space, including the hairline rule.

    Without ``hairline`` a pen is never cosmetic, as an ExtCreatePen geometric
    one or one that is wide along y in a world transform, but otherwise
    realized as a CreatePen one.
    """
    diameters = tuple(fixed(width * abs(scale)) for scale in (scale_x, scale_y))
    cosmetic = hairline and not geometric and diameters[0] < 24
    circular = abs(scale_x) == abs(scale_y) if geometric else diameters[0] == diameters[1]
    # Hairline eligibility and small circular outlines use the 28.4 diameter;
    # rounding the original scale directly misses the half-sixteenth band
    # immediately below each half-pixel boundary.
    table_width = (diameters[0] + 8) // 16
    if cosmetic or (circular and table_width <= 6):
        half = [(x * 8, y * 8) for x, y in _SMALL_PENS[1 if cosmetic else max(1, table_width)]]
        return PenGeometry(tuple(half + [(-x, -y) for x, y in half]), cosmetic)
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
        return ellipse_pen((rx, 0), (0, -ry))
    # Quantize the full diameter before halving outward.
    rx, ry = (sign * ((diameter + 1) // 2) for diameter in diameters)
    if not _is_thin((rx, 0), (0, -ry)):
        return ellipse_pen((rx, 0), (0, -ry))
    # Unlike a pen that is turned, one that is taller than wide starts on the x axis too, and to the right if mirrored.
    # That shows in lines, for the pen has two vertices where it starts.
    rx, ry = (max(8, abs(radius)) for radius in (rx, ry))
    return _diamond_pen((rx, 0), (0, -ry))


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


def _vectors(logical, matrix) -> tuple[list[list[int]], bool]:
    """Logical vectors in 28.4, and whether every component converts.

    Each component is the float32 sum of its two float32 products through
    the 28.4 matrix. One that is infinite, NaN or too large keeps its logical
    value, read as 28.4: through an infinite entry, a zero component is NaN.
    """
    m11, m12, m21, m22 = (float32(16 * value) for value in matrix)
    vectors, converted = [], True
    for x, y in logical:
        vector = []
        for kept, a, b in ((x, m11, m21), (y, m12, m22)):
            value = float32(float32(y * b) + float32(x * a))
            converts = abs(value) < CONVERSION_LIMIT
            converted &= converts
            vector.append(fixed(value / 16) if converts else kept)
        vectors.append(vector)
    return vectors, converted


def stroke_reach(width: int, mapping, *, square=False, miter_limit: float | None = None) -> tuple[int, int] | None:
    """How far a wide stroke reaches past its figure, per axis in 28.4, as GDI estimates it for its bounds.

    The pen width's (w, w) and (w, -w) vectors are mapped to the device; each
    axis takes the larger magnitude, halved, plus one pixel. Square caps add
    half of that again, and mitred joins take it times the miter limit. None
    where that is too large for GDI, which then fails to stroke at all.
    """
    if mapping.rotated:
        matrix = mapping.device_world[:4]
    else:
        (across, _), (down, _) = mapping._transform
        matrix = across, 0.0, 0.0, down
    vectors, _ = _vectors(((width, width), (width, -width)), matrix)
    reach = [(max(map(abs, components)) >> 1) + 16 for components in zip(*vectors, strict=True)]
    if square:
        reach = [value + (value >> 1) for value in reach]
    if miter_limit is not None:
        mitred = [round_half_away(float32(float32(value) * float32(miter_limit))) for value in reach]
        if any(most < least for most, least in zip(mitred, reach, strict=True)):
            return None  # Too large for single precision, infinite or not a number.
        reach = mitred
    return (reach[0], reach[1]) if max(reach) <= _MOST_FIXED else None


def widened_box(box, reach: tuple[int, int] | None):
    """A figure's 28.4 box with the reach of its stroke, or None where GDI fails to stroke it."""
    if reach is None:
        return None
    left, top, right, bottom = box
    across, down = reach
    wide = left - across, top - down, right + across, bottom + down
    return wide if all(-_MOST_FIXED - 1 <= value <= _MOST_FIXED for value in (*box, *wide)) else None


def _is_thin(first, second) -> bool:
    """Whether GDI thickens the pen with these 28.4 radii: its ellipse is a quarter pixel or less across.

    Its integer products are bounded: it leaves a pen alone whose radii don't fit in 12 bits.
    """
    (ax, ay), (bx, by) = first, second
    if any(abs(value) >= 4096 for value in (ax, ay, bx, by)):
        return False
    across = ay * bx - by * ax
    return max(ax * ax + ay * ay, bx * bx + by * by) * 16 >= across * across


def _diamond_pen(first, second) -> PenGeometry:
    """The pen that GDI draws for a thin one: a diamond, not an ellipse of the least thickness."""
    half = [first, second, (-first[0], -first[1])]
    charge_geometry_points(2 * len(half))
    return PenGeometry(tuple(half + [(-x, -y) for x, y in half]), False, expanded=True)


def _thickened(first, second) -> PenGeometry | None:
    """A pen whose ellipse is a quarter pixel or less across, as GDI thickens it; None for others.

    ``first`` and ``second`` are the pen's 28.4 diameters. Halved, the longer
    one, or half a pixel along x if it is shorter, keeps its length; across
    it the pen is half a pixel, along the device axis nearest its normal.
    """
    halves = [tuple((value + (value >= 0)) >> 1 for value in vector) for vector in (first, second)]
    if not _is_thin(*halves):
        return None
    lengths = [x * x + y * y for x, y in halves]
    major, length = (halves[0], lengths[0]) if lengths[0] > lengths[1] else (halves[1], lengths[1])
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
    return _diamond_pen(major, minor)


def realize_transformed_pen(width: int, mapping, *, geometric: bool = False) -> PenGeometry:
    """Realize a pen under a rotating or shearing world transform.

    A uniform rotation keeps the device-aligned small pens, scaled by
    ``mapping.rotated_pen_scale``. Wider pens, and every pen under a
    transform that does not keep circles round, are cubic ellipses on the
    transformed logical radius vectors, each component's full diameter
    rounded to 28.4 and halved outward. Under such a transform a CreatePen
    pen can be a hairline, as ``is_hairline`` says; a geometric pen never is.
    An ellipse a quarter pixel or less across is thickened to half a pixel;
    see ``_thickened``.
    """
    m11, m12, m21, m22 = (float(value) for value in mapping.device_world[:4])
    if not width:
        return realize_pen(0)
    # The diameters (width, 0) and (0, -width) in 28.4. A component that
    # cannot convert, as through an infinite or NaN entry, keeps its logical
    # value, read as 28.4, for GDI converts them in place.
    vectors, converted = _vectors(((width, 0), (0, -width)), (m11, m12, m21, m22))
    if not converted:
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
    elif not geometric and is_hairline(width, mapping):
        return realize_pen(1)
    elif (thickened := _thickened(across, [-down[0], -down[1]])) is not None:
        return thickened

    def radius(value):
        diameter = fixed(abs(value))
        return (1 if value >= 0 else -1) * ((diameter + 1) // 2)

    def halve(value):
        return (value + (value >= 0)) >> 1

    if not converted:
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
    return tuple(abs(int32(2 * abs(size))) // 2 for size in (width, height))


def frame_pen(mapping, width, height):
    """The width of the pen that FrameRgn widens a region's outline with, and the mapping it does that in.

    A geometric pen with mitred joins and the DC's miter limit, twice the
    larger frame size wide, whose world transform squeezes the smaller axis by
    the sizes' ratio: an ellipse of twice the frame sizes in logical units.
    None for an empty size.
    """
    width, height = wrapped_frame(width, height)
    if width < 1 or height < 1:
        return None
    m11, m12, m21, m22, dx, dy = mapping.device_world
    ratio = float32(float32(2 * min(width, height)) / float32(2 * max(width, height)))
    if width < height:
        m11, m12 = float32(ratio * m11), float32(ratio * m12)
    else:
        m21, m22 = float32(ratio * m21), float32(ratio * m22)
    return 2 * max(width, height), replace(mapping, world=(m11, m12, m21, m22, dx, dy))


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


def _body(value, *, miter=False):
    # Direct GDI mitered frames own horizontal half-step ties inward;
    # other support coordinates own them outward on the half-pixel grid.
    return (1 if value >= 0 else -1) * ((abs(value) + (3 if miter else 4)) // 8) * 8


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
    if not (start[0] | start[1] | end[0] | end[1]) & 15:
        # Between the centres of pixels the line leaves the diamond of each but the last.
        return range(start[major] >> 4, end[major] >> 4, 1 if end[major] >= start[major] else -1)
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
