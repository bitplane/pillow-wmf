"""Storage precision shared by GDI arithmetic, not a universal rounding rule."""

from fractions import Fraction
from math import copysign, floor, inf, isfinite
from struct import Struct
from struct import error as StructError

_BINARY32 = Struct("<f")
_WORD = Struct("<I")


def float32(value: float) -> float:
    """Round one arithmetic result to IEEE-754 binary32, overflowing to infinity."""
    try:
        return _BINARY32.unpack(_BINARY32.pack(value))[0]
    except (OverflowError, StructError):  # StructError: an integer past binary64.
        return copysign(inf, value) if isinstance(value, float) else inf if value > 0 else -inf


def unscaled(value, scale) -> float:
    """A device length in logical units, by the single-precision inverse of the ``scale``, as GDI takes it.

    One too large to convert, under a vanishing scale, converts to nothing.
    """
    scale = float32(float(scale))
    length = float32(float(value) * float32(1 / scale)) if scale else inf
    return length if isfinite(length) else 0.0


def efloat_sqrt(value: float) -> float:
    """GDI's single-precision square root: the mantissa's root truncated to 24 bits."""
    if value <= 0:
        return 0.0
    bits = _WORD.unpack(_BINARY32.pack(value))[0]
    exponent = bits >> 23 & 0xFF
    odd = (exponent - 1) & 1
    mantissa = (bits & 0x7FFFFF | 0x800000) << (8 if odd else 7)
    exponent = (exponent + 0x7E + (odd ^ 1)) >> 1
    root = remainder = 0
    for _ in range(24):
        remainder = remainder << 2 | mantissa >> 30 & 3
        mantissa = mantissa << 2 & 0xFFFFFFFF
        trial = root << 2 | 1
        root <<= 1
        if trial <= remainder:
            root |= 1
            remainder -= trial
    return _BINARY32.unpack(_WORD.pack(exponent << 23 | root & 0x7FFFFF))[0]


def round_away(value: float) -> int:
    """To the nearest integer, halves away from zero, adding the half in double precision."""
    return int(floor(abs(value) + 0.5)) * (1 if value >= 0 else -1)


def signed_round(value: Fraction) -> int:
    """To the nearest integer, halves away from zero, exactly."""
    magnitude = floor(abs(value) + Fraction(1, 2))
    return magnitude if value >= 0 else -magnitude


def half_away(value) -> int:
    """To the nearest integer, halves away from zero: exactly for a Fraction, and in double precision for a float."""
    magnitude = int(abs(value) + Fraction(1, 2)) if isinstance(value, Fraction) else int(abs(value) + 0.5)
    return magnitude if value >= 0 else -magnitude


def int32(value: int) -> int:
    """The low 32 bits as a signed integer, as C's arithmetic wraps."""
    return (value + 2**31) % 2**32 - 2**31


def trunc_div(value: int, divisor: int) -> int:
    """C's integer division, towards zero."""
    quotient = abs(value) // abs(divisor)
    return quotient if (value < 0) == (divisor < 0) else -quotient


def mul_div(number: int, numerator: int, denominator: int) -> int:
    """Windows MulDiv: the product over the denominator, rounded half away from zero; -1 over zero."""
    if not denominator:
        return -1
    product = number * numerator
    quotient = (abs(product) + abs(denominator) // 2) // abs(denominator)
    return quotient if product * denominator >= 0 else -quotient
