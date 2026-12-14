"""Table-based angular arithmetic used by the native GDI Arc constructor.

These are mathematical lookup tables, not drawing-specific correction data.
Angular arithmetic rounds each stage to binary32 before device-coordinate conversion.
"""

from dataclasses import dataclass
from math import atan, floor, isfinite, pi, sin

from .numeric import float32


def circle_control(radius: int, *, upward: bool) -> int:
    """GDI's signed 0.32 circle-inset multiply, expressed as a handle length.

    The complement of the usual cubic circle coefficient is stored as
    0x729d7775, not recomputed from sqrt(2). Arithmetic shifts preserve the
    oriented rounding used by ellipse, rounded-rectangle and pen constructors.
    """
    inset = ((radius if upward else -radius) * 0x729D7775) >> 32
    return radius - inset if upward else radius + inset


_FLOAT_PI = 3.141592502593994  # Native FP_PI (0x40490fda).
_ATAN = tuple(float32(atan(index / 32) * 180 / pi) for index in range(33))
_SIN = tuple(float32(sin(index * pi / 64)) for index in range(33))
ANGLE_STEP = 90 / 32
_ANGLE_TO_TABLE = float32(1 / ANGLE_STEP)
# The lookup position is a 32-bit integer.
_ANGLE_LIMIT = 2**32 * ANGLE_STEP
# Native endpoint evaluation switches at three degrees, not one table cell.
# Boundary regressions distinguish 2.9999, 3.0 and 3.0001 degree sweeps.
SHORT_ANGLE = 3.0

# Angle origin and direction for each sign/major-axis octant. Restoring an
# octant in one addition avoids rounding twice at quadrant boundaries.
_OCTANTS = ((0, 1), (180, -1), (360, -1), (180, 1), (90, -1), (90, 1), (270, 1), (270, -1))


def _interpolate(table: tuple[float, ...], position: float) -> float:
    index = min(len(table) - 2, floor(position))
    fraction = position - index
    difference = float32(table[index + 1] - table[index])
    offset = float32(difference * fraction)
    return float32(table[index] + offset)


def atan2_degrees(y: float, x: float) -> float:
    """Reduce to the arctangent table's [0, 1] ratio interval."""
    x, y = float32(x), float32(y)
    major, minor = max(abs(x), abs(y)), min(abs(x), abs(y))
    if major == 0:
        return 0.0
    angle = _interpolate(_ATAN, float32(float32(minor * 32) / major))
    # Restore the octant with one FLOAT addition, not successive quadrant
    # subtractions (which introduce a different intermediate rounding).
    octant = (x < 0) + 2 * (y < 0) + 4 * (abs(y) > abs(x))
    origin, sign = _OCTANTS[octant]
    return float32(origin + sign * angle)


def _sincos_series(radians: float) -> tuple[float, float]:
    """Degree-12 Taylor evaluation, retaining each binary32 arithmetic step."""
    sine, cosine = radians, 1.0
    power, factorial = radians, 2.0
    for exponent in range(2, 13):
        power = float32(power * radians)
        term = float32(power / factorial)
        if exponent % 4 in (2, 3):
            term = -term
        if exponent % 2:
            sine = float32(sine + term)
        else:
            cosine = float32(cosine + term)
        factorial = float32(factorial * (exponent + 1))
    return sine, cosine


def sincos_degrees(angle: float, *, accurate=False) -> tuple[float, float]:
    """Return (sine, cosine), with quadrant signs and FLOAT results.

    An angle too large to look up, or not finite, counts as zero.
    """
    if not isfinite(angle) or abs(angle) >= _ANGLE_LIMIT:
        return 0.0, 1.0
    sine_sign = -1 if angle < 0 else 1
    cosine_sign = 1
    angle = abs(float32(angle))
    if accurate:
        turns = float32(angle / 360)
        angle = float32((turns - floor(turns)) * 360)
        if angle > 180:
            angle = 360 - angle
            sine_sign *= -1
        if angle > 90:
            angle = 180 - angle
            cosine_sign = -1
        radians = float32(float32(angle * _FLOAT_PI) / 180)
        sine, cosine = _sincos_series(radians)
    else:
        # GDI quantizes the angle and full-circle lookup position as FLOATs
        # before quadrant reduction. Folding in double precision first loses
        # the native spacing near cardinal angles and changes tangent handles.
        position = float32(float32(angle) * _ANGLE_TO_TABLE)
        quadrant, index = divmod(floor(position), 32)
        fraction = position - floor(position)
        rising = _interpolate(_SIN, index + fraction)
        high, low = _SIN[32 - index], _SIN[31 - index]
        falling = float32(high - float32(float32(high - low) * fraction))
        sine, cosine = (falling, rising) if quadrant & 1 else (rising, falling)
        sine_sign *= -1 if quadrant & 2 else 1
        cosine_sign = -1 if (quadrant + 1) & 2 else 1
    return sine_sign * float32(sine), cosine_sign * float32(cosine)


@dataclass(frozen=True)
class ArcEnd:
    """An end of an arc: its angle in degrees, its cosine and sine, and the quadrant it counts in."""

    angle: float
    normal: tuple[float, float]
    quadrant: int

    @classmethod
    def at(cls, angle, *, accurate):
        sine, cosine = sincos_degrees(angle, accurate=accurate)
        if abs(angle) > 3600:
            # Past ten turns the angle is taken back from the sine and cosine.
            return cls(atan2_degrees(sine, cosine), (cosine, sine), (0, 1, 3, 2)[(cosine < 0) + 2 * (sine < 0)])
        if sine < 0:
            quadrant = 3 if cosine >= 0 else 2
        elif cosine <= 0:
            quadrant = 1 if sine else 2
        else:
            quadrant = 0
        return cls(angle, (cosine, sine), quadrant)


def angle_arc(start: float, sweep: float) -> list[tuple[ArcEnd, ArcEnd, bool]]:
    """The arcs AngleArc draws for a start angle and a sweep that is not negative, in degrees.

    Each is its two ends and whether it runs through the axes between them;
    one that does not is a single curve. A sweep of a turn or more draws the
    remainder, then for each turn, eight at most, the arc from the
    remainder's end round to the start and the remainder again. The sweep's
    quadrants count as none where they do not convert to an integer.
    """
    start, sweep = float32(start), float32(sweep)
    count = float32(sweep * float32(1 / 90))
    quadrants = int(count) if count < 2**32 else 0
    turns = min(8, (quadrants + 2**31) % 2**32 - 2**31 >> 2)
    stop = float32(start + sweep)
    extent = float32(stop - start)
    accurate = not (float32(extent - SHORT_ANGLE) >= 0 or extent == 0)
    first, last = ArcEnd.at(start, accurate=accurate), ArcEnd.at(stop, accurate=accurate)
    if abs(stop) > 3600:
        quadrants = last.quadrant - first.quadrant & 3 or (3 if last.angle < first.angle else 0)
    partial = quadrants & 3
    return [
        (first, last, bool(partial)),
        *[(last, first, partial != 3), (first, last, bool(partial))] * max(0, turns),
    ]


def arc_control_normals(first: float, last: float, start, end):
    """Intersect endpoint tangents and blend their FLOAT control normals."""
    start_cos, start_sin = start
    end_cos, end_sin = end
    forward = float32(start_cos * end_sin)
    backward = float32(end_cos * start_sin)
    determinant = abs(float32(forward - backward))
    if not determinant > 2**-16:  # Native FP_EPSILON; also for NaN.
        return start, start, end, end

    tangent = (
        float32(float32(end_sin - start_sin) / determinant),
        float32(float32(start_cos - end_cos) / determinant),
    )
    half_angle = float32(float32(last - first) * 0.5)
    # efCos calls efSin(angle + 90), which rounds before table lookup.
    # Selecting vCosSin's cosine result loses that distinct angle spacing.
    half_cosine, _ = sincos_degrees(float32(half_angle + 90))
    half_cosine = abs(half_cosine)
    numerator = float32(float32(4 / 3) * half_cosine)
    denominator = float32(1 + half_cosine)
    weight = float32(numerator / denominator)
    remainder = float32(1 - weight)

    def control(normal):
        # Native evaluates a weighted sum, not n + weight*(tangent - n).
        return tuple(
            float32(float32(remainder * n) + float32(weight * t)) for n, t in zip(normal, tangent, strict=False)
        )

    return start, control(start), control(end), end
