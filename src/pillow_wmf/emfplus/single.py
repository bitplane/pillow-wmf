"""GDI+'s single-precision arithmetic, and its affine matrices.

GDI+ sets the processor to round towards minus infinity, and rounds after
every operation. The difference from the usual rounding decides which side of
a pixel an exact tie falls on. It also means that ``-(a * b)`` and
``-a * b`` can differ, so expressions here keep GDI+'s signs and order.

Python computes in double precision. A product of two singles is exact there,
so ``f32(a * b)`` rounds it correctly. Sums, quotients and roots need the
functions below, which correct for what the double has already lost.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from fractions import Fraction
from functools import cached_property
from math import copysign, inf, isfinite, nan, nextafter, sqrt, ulp
from struct import Struct

from ..numeric import float32
from .constants import PER_INCH

type PointF = tuple[float, float]
type RectF = tuple[float, float, float, float]

_FLOAT, _BITS = Struct("<f"), Struct("<i")
_pack, _unpack = _FLOAT.pack, _FLOAT.unpack

EPSILON = 2.0**-23
TOLERANCE = 5000 * 2.0**-23  # GDI+ takes smaller differences of lengths and matrix elements for none.
MIN_INT = -(2**31)
LARGEST = (2 - 2.0**-23) * 2.0**127
LEAST_NORMAL = 2.0**-126
EXTRA = 2.0**29  # A double has 29 bits more than a single.


def next_below(value: float) -> float:
    """The next smaller single."""
    bits = _BITS.unpack(_pack(value))[0]
    if not bits & 0x7FFFFFFF:
        return -(2.0**-149)
    return _unpack(_BITS.pack(bits - 1 if bits > 0 else bits + 1))[0]


def double_below(value: Fraction) -> float:
    """The largest double that is not above an exact number: those are rounded towards minus infinity too."""
    nearest = float(value)
    return nextafter(nearest, -inf) if Fraction(nearest) > value else nearest


def f32(value: float) -> float:
    """The largest single that is not above a value."""
    if LEAST_NORMAL < value < LARGEST or -LARGEST < value < -LEAST_NORMAL:
        # Dekker's way to the nearest single, which takes half the time of packing it.
        scaled = value * (EXTRA + 1)
        result = scaled - (scaled - value)
        return result if result <= value else result - ulp(value) * EXTRA
    try:
        result = _unpack(_pack(value))[0]
    except OverflowError:
        return LARGEST if value > 0 else -inf
    return next_below(result) if result > value else result


def add(first: float, second: float) -> float:
    total = first + second
    result = f32(total)
    if result == total:
        if not total:
            # Numbers that cancel out leave a negative zero when rounding goes down.
            return total if not first and copysign(1.0, first) == copysign(1.0, second) else -0.0
        # The double may have been rounded up to a single. What it lost is a double again.
        part = total - first
        if (first - (total - part)) + (second - part) < 0:
            return next_below(result)
    return result


def sub(first: float, second: float) -> float:
    return add(first, -second)


def root(value: float) -> float:
    """A square root, which is not a number for a negative value."""
    if not value >= 0:
        return nan
    result = f32(sqrt(value))
    return next_below(result) if result * result > value else result


def divide(value: float, by: float) -> float:
    """The quotient of two singles."""
    if not by:
        return copysign(inf, value) * copysign(1.0, by) if value else nan
    result = f32(value / by)
    product = result * by
    return next_below(result) if (product > value if by > 0 else product < value) else result


def floor_int(value: float) -> int:
    """The floor as a 32-bit integer. The processor returns the smallest one for everything out of range."""
    return int(value // 1) if MIN_INT <= value < 2**31 else MIN_INT


def rounded(value: float) -> int:
    """The nearest integer, halves up. The sum is rounded down before its floor is taken."""
    return floor_int(add(value, 0.5))


def truncate_int(value: float) -> int:
    return int(value) if MIN_INT <= value < 2**31 else MIN_INT


def device_length(length: float, unit: int, dpi: float) -> float:
    """A length in page units as pixels. World, display and pixel units keep it."""
    per_inch = PER_INCH.get(unit)
    return length if per_inch is None else f32(divide(dpi, per_inch) * length)


def dots_per_inch(pixels: int, millimetres: int) -> float:
    return f32(divide(f32(pixels), f32(millimetres)) * float32(25.4))


TRANSLATES, SCALES, GENERAL = 1, 2, 4


@dataclass(frozen=True)
class Matrix:
    """A row-vector affine transform, as in ``Pen.transform`` and the transform records.

    GDI+ sorts matrices into kinds, and skips the arithmetic that a kind does
    not need. A matrix very close to a simpler kind counts as one, so ``kind``
    affects results.
    """

    m11: float = 1.0
    m12: float = 0.0
    m21: float = 0.0
    m22: float = 1.0
    dx: float = 0.0
    dy: float = 0.0

    @cached_property
    def kind(self) -> int:
        """Bits: 1 translates, 2 scales, 4 does anything else."""
        m11, m22 = self.m11, self.m22
        across, down, turn, skew = abs(m11), abs(m22), abs(self.m12), abs(self.m21)
        # Written so that a value that is not a number has the same effect as in GDI+.
        straight = across if across > down else down
        crossed = turn if turn > skew else skew
        near = f32((straight if straight > crossed else crossed) * TOLERANCE)
        if turn < near and skew < near:
            unit = abs(sub(m11, 1)) < TOLERANCE and abs(sub(m22, 1)) < TOLERANCE
            kind = 0 if unit else SCALES
        else:
            kind = GENERAL | SCALES
        return kind | (TRANSLATES if self.dx or self.dy else 0)

    @property
    def simple(self) -> bool:
        """Whether axes stay axes, without being exchanged."""
        return self.kind < GENERAL

    def mapper(self) -> Callable[[float, float], PointF]:
        """The function that transforms one point."""
        m11, m12, m21, m22, dx, dy = self.m11, self.m12, self.m21, self.m22, self.dx, self.dy
        if not self.kind:
            return lambda x, y: (x, y)
        if self.kind == TRANSLATES:
            return lambda x, y: (add(x, dx), add(y, dy))
        if self.simple:
            return lambda x, y: (add(f32(x * m11), dx), add(f32(y * m22), dy))
        return lambda x, y: (
            add(add(f32(x * m11), f32(y * m21)), dx),
            add(add(f32(x * m12), f32(y * m22)), dy),
        )

    def transform(self, points: Iterable[PointF]) -> list[PointF]:
        mapped = self.mapper()
        return [mapped(x, y) for x, y in points]

    def __matmul__(self, then: "Matrix") -> "Matrix":
        """This transform followed by another."""
        return Matrix(
            add(f32(self.m11 * then.m11), f32(self.m12 * then.m21)),
            add(f32(self.m11 * then.m12), f32(self.m12 * then.m22)),
            add(f32(self.m21 * then.m11), f32(self.m22 * then.m21)),
            add(f32(self.m21 * then.m12), f32(self.m22 * then.m22)),
            add(add(f32(self.dx * then.m11), f32(self.dy * then.m21)), then.dx),
            add(add(f32(self.dx * then.m12), f32(self.dy * then.m22)), then.dy),
        )

    def times(self, factor: float) -> "Matrix":
        """Every element multiplied, as GDI+ does for fixed-point output."""
        return Matrix(*(f32(value * factor) for value in (self.m11, self.m12, self.m21, self.m22, self.dx, self.dy)))

    def translated(self, across: float, down: float, *, append: bool) -> "Matrix":
        """With a translation before this transform, or after it."""
        if not append:
            across, down = (
                add(f32(across * self.m11), f32(down * self.m21)),
                add(f32(across * self.m12), f32(down * self.m22)),
            )
        return replace(self, dx=add(across, self.dx), dy=add(down, self.dy))

    def scaled(self, across: float, down: float, *, append: bool) -> "Matrix":
        """With a scale before this transform, or after it."""
        m11, m12, m21, m22, dx, dy = self.m11, self.m12, self.m21, self.m22, self.dx, self.dy
        if append:
            across_12, down_21 = down, across
            dx, dy = f32(across * dx), f32(down * dy)
        else:
            across_12, down_21 = across, down
        return Matrix(f32(m11 * across), f32(m12 * across_12), f32(m21 * down_21), f32(m22 * down), dx, dy)

    def rotated(self, cosine: float, sine: float, *, append: bool) -> "Matrix":
        """With a rotation before this transform, or after it."""
        m11, m12, m21, m22, dx, dy = self.m11, self.m12, self.m21, self.m22, self.dx, self.dy
        if not append:
            return Matrix(
                add(f32(m11 * cosine), f32(m21 * sine)),
                add(f32(m22 * sine), f32(m12 * cosine)),
                sub(f32(m21 * cosine), f32(m11 * sine)),
                sub(f32(m22 * cosine), f32(m12 * sine)),
                dx,
                dy,
            )
        return Matrix(
            sub(f32(m11 * cosine), f32(m12 * sine)),
            add(f32(m11 * sine), f32(m12 * cosine)),
            sub(f32(m21 * cosine), f32(m22 * sine)),
            add(f32(m22 * cosine), f32(m21 * sine)),
            sub(f32(dx * cosine), f32(dy * sine)),
            add(f32(dx * sine), f32(dy * cosine)),
        )

    @property
    def x_scale(self) -> float:
        """How long the transform makes a unit along the x axis."""
        return root(add(f32(self.m12 * self.m12), f32(self.m11 * self.m11)))

    def linear(self) -> "Matrix":
        return Matrix(self.m11, self.m12, self.m21, self.m22)

    @property
    def determinant(self) -> float:
        return sub(f32(self.m11 * self.m22), f32(self.m12 * self.m21))

    def inverse(self) -> "Matrix | None":
        if not self.kind:
            return self
        determinant = self.determinant
        if not determinant:
            return None
        scale = divide(1.0, determinant)
        values = (
            f32(self.m22 * scale),
            f32(-self.m12 * scale),
            f32(-self.m21 * scale),
            f32(self.m11 * scale),
            f32(sub(f32(self.dy * self.m21), f32(self.dx * self.m22)) * scale),
            f32(sub(f32(self.dx * self.m12), f32(self.dy * self.m11)) * scale),
        )
        return Matrix(*values) if all(map(isfinite, values)) else None

    def axes(self) -> tuple[float, float]:
        """The semi-axes of the ellipse that a unit circle becomes, the major one first."""
        m11, m12, m21, m22 = self.m11, self.m12, self.m21, self.m22
        first = add(f32(m12 * m12), f32(m11 * m11))
        third, fourth = f32(m21 * m21), f32(m22 * m22)
        skew = add(f32(m12 * m22), f32(m21 * m11))
        half = f32(sub(first, add(third, fourth)) * 0.5)
        spread = add(f32(skew * skew), f32(half * half))
        if spread > 0:
            spread = root(spread)
        middle = f32(add(add(third, first), fourth) * 0.5)
        major, minor = root(add(middle, spread)), root(sub(middle, spread))
        # Written so that a value that is not a number also becomes the tolerance.
        return major if major >= TOLERANCE else TOLERANCE, minor if minor >= TOLERANCE else TOLERANCE


IDENTITY = Matrix()


def sixteenth(value: float) -> int:
    """The nearest sixteenth of a pixel."""
    return rounded(f32(value * 16))


def pixels_around(box: RectF) -> tuple[int, int, int, int]:
    """The pixels that bounds reach. GDI+ adds one on the right and below."""
    x, y, width, height = box
    return floor_int(x), floor_int(y), 1 - floor_int(-add(x, width)), 1 - floor_int(-add(y, height))


def pixel_edge(value: float) -> int:
    """GDI+'s rounding of an edge: to the nearest sixteenth first, then up."""
    return sixteenth(value) + 15 >> 4
