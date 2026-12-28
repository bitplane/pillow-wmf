"""The TrueType font driver's fixed-point arithmetic from notional points to device ones.

The driver keeps the font's transform in 16.16 pixels per notional unit. It
divides a whole em (of points, at 96 to the inch) out of it, folds the em back
in, scales each axis by the larger entry of its matrix column, rounding to
26.6, and maps the result through what is left of the matrix. Each step rounds
to 32 bits, so that a large outline lies up to a few sixteenths of a pixel
from its exact place. An em of 32768 pixels or more wraps.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from fractions import Fraction
from math import floor, hypot, isqrt, radians, tan

from .mapping import rounded
from .numeric import efloat_sqrt, float32, half_away, int32

DPI = 96
# The 16.16 share of y that a simulated italic shears x by, of TrueType outlines.
OBLIQUE = 0x5700
# What the smaller part of a side of the em adds to its larger one, in 65536ths, for PostScript outlines.
SMALLER_PART = 0x561E
# The samples that an em of them needs for hints to move its stems.
LEAST_LINES = 4


def postscript_slant(italic_angle: float) -> int:
    """That share of PostScript outlines: by the angle that the font itself gives, to the tenth of a degree, whichever way
    it leans, or by 10 degrees if it gives none."""
    tenths = rounded(italic_angle * 10)
    return round(tan(radians(-tenths / 10 if 0 < abs(tenths) < 900 else 10)) * 0x10000)


def _saturated(value):
    return max(-(2**31), min(2**31 - 1, value))


def divide(dividend, divisor):
    """Integer division rounded to nearest, halves away from zero."""
    quotient = (2 * abs(dividend) + abs(divisor)) // (2 * abs(divisor))
    return quotient if (dividend < 0) == (divisor < 0) else -quotient


def fix_mul(a, b):
    product = a * b
    return _saturated((product + 0x8000 - (product < 0)) // 65536)


def fix_div(a, b):
    return _saturated(divide(a << 16, b))


def fix(value):
    """A matrix entry as the driver holds it: 16.16, halves away from zero, and none below one unit."""
    value = Fraction(value)
    if abs(value) * 65536 < 1:
        return 0
    return half_away(value * 65536)


def leaned(matrix, slant) -> tuple:
    """A ``matrix`` as in ``OutlineFont`` for letters that simulated italic shears first, by a 16.16 share."""
    a, b, c, d = map(Fraction, matrix)
    if slant:
        b, d = (Fraction(fix(value) + fix_mul(fix(along), slant), 0x10000) for value, along in ((b, a), (d, c)))
    return a, b, c, d


def rough_length(x, y) -> int:
    """The length of a 16.16 vector as the driver for PostScript outlines has it, which needs no square root."""
    x, y = abs(x), abs(y)
    return max(x, y) + (min(x, y) * SMALLER_PART + 0x8000 >> 16)


def em_sides(matrix, units_per_em, samples=1) -> tuple[int, int]:
    """The samples that an em takes along its line and up by a ``matrix`` as in ``OutlineFont``, so many a pixel, in
    16.16 as Windows measures them."""
    a, b, c, d = (samples * fix(value) * units_per_em for value in matrix)
    return rough_length(a, c), rough_length(b, d)


def lines_per_em(matrix, units_per_em, samples=1, *, plus=False) -> float:
    """The samples of the longer of ``em_sides``, or in GDI+ (``plus``) of the shorter."""
    return (min if plus else max)(em_sides(matrix, units_per_em, samples)) / 0x10000


def stem_scales(matrix, units_per_em, *, plus=False, fitted=True) -> tuple[float, float]:
    """The samples that a font unit of an upright stem's width takes, and of a level stem's.

    Those of letters that turn, that aren't ``fitted`` to the pixels, or that are tiny, are both measured along the
    line."""
    a, b, c, d = map(fix, matrix)
    if not a or not d:
        a, b, c, d = c, d, a, b  # On its side.
    if fitted and not (b and c) and lines_per_em(matrix, units_per_em, plus=plus) >= LEAST_LINES:
        return abs(a) / 0x10000, abs(d) / 0x10000
    return (rough_length(a, c) / 0x10000,) * 2


def hypotenuse(a, b):
    """The driver's integer hypotenuse, which keeps sixteen bits and rounds up."""
    a, b = abs(a), abs(b)
    if not a or not b:
        return a or b
    shift = 0
    while max(a, b) > 0x8000:
        a, b, shift = a >> 1, b >> 1, shift + 1
    return isqrt(a * a + b * b - 1) + 1 << shift


def _shares(scale, units_per_em) -> tuple[int, int]:
    """The 26.6 pixels of ``scale`` 16.16 pixels per em and the units that take them, without the zeros both end in."""
    shift = min(scale & -scale, (units_per_em << 16) & -(units_per_em << 16)).bit_length() - 1
    numerator, denominator = scale >> shift, (units_per_em << 16) >> shift
    if numerator < 0x2000000:
        numerator <<= 6
    else:
        denominator >>= 6
    return numerator, denominator


def axis_scale(scale, units_per_em) -> Callable[[int], int]:
    """Scaling by ``scale`` 16.16 pixels per em to 26.6, in the narrowest arithmetic that holds it."""
    numerator, denominator = _shares(scale, units_per_em)
    if numerator >= 0x8000:
        factor = fix_div(numerator, denominator)
        return lambda value: fix_mul(value, factor)
    if not denominator & (denominator - 1):
        return lambda value: (value * numerator + (denominator >> 1)) // denominator
    return lambda value: divide(value * numerator, denominator)


def fine_scales(scale, units_per_em, *, nearest=False) -> tuple[Callable[[int], int], Callable[[int], int]]:
    """Scaling from 26.6 pixels back to 64ths of font units, and from these as ``axis_scale`` does from units.

    Where their share is a small number, this rounds down, unless it is to go to the ``nearest``, as in gray text.
    """
    numerator, denominator = _shares(scale, units_per_em)
    factor = fix_div(numerator, denominator) >> 6

    def back(value):
        return fix_div(value, factor)

    whole = denominator & (denominator - 1)
    if numerator < 0x1FF and not whole:
        more = denominator << 5 if nearest else denominator >> 1
        return back, lambda value: (value * numerator + more) // (denominator << 6)
    if numerator < 0x8000 and whole:
        return back, lambda value: divide(value * (numerator >> 6), denominator)
    return back, lambda value: fix_mul(value, factor)


@dataclass(frozen=True)
class Scaler:
    """The two steps from notional points to 26.6 device ones, between which an outline is emboldened."""

    across: Callable
    up: Callable
    turn: tuple[int, int, int, int]
    # The pixels per em that choose dropout control: those of each axis's larger component.
    pixels_across: int
    pixels_per_em: int
    # The 16.16 pixels per em that the first step scales each axis to.
    per_em: tuple[int, int]
    # Whether an axis lies at 45 degrees. The outline then moves right by a 64th
    # of a sample before its bitmap is scanned, off the centres along its edges:
    # of a pixel, or of a ClearType column, once the points are overscaled.
    diagonal: bool = False
    # Whether the first step scales to the grid that instructions see, rather than keeping font units.
    fitted: bool = True

    def scale(self, u, v):
        """A notional point, y up, along each axis by itself."""
        return self.across(u), self.up(v)

    def place(self, x, y):
        """A scaled point through what is left of the matrix, y down."""
        xx, xy, yx, yy = self.turn
        return _saturated(fix_mul(xx, x) + fix_mul(yx, y)), -_saturated(fix_mul(xy, x) + fix_mul(yy, y))

    def __call__(self, u, v):
        return self.place(self.across(u), self.up(v))

    def sideways(self) -> "Scaler":
        """The scaler of an outline that is turned a quarter anticlockwise before all else."""
        xx, xy, yx, yy = self.turn
        return replace(
            self,
            across=self.up,
            up=self.across,
            turn=(yx, yy, -xx, -xy),
            pixels_across=self.pixels_per_em,
            pixels_per_em=self.pixels_across,
            per_em=self.per_em[::-1],
        )


def _diagonal(xx, xy, yx, yy) -> bool:
    """Whether a pair of entries in 16.16 pixels per em is as good as equal."""
    return any(abs(abs(first) - abs(second)) < 0x22 for first, second in ((xx, xy), (yx, yy)))


def _reduced(value):
    """An entry in pixels per em, less about a fiftieth of its whole pixels, in whole pixels."""
    pixels = (abs(value) >> 16) * 0x51E & 0xFFFF0000
    return value + pixels if value < 0 else value - pixels


def _driver_matrix(matrix, units_per_em, *, slant=0, embolden=False):
    """The driver's 16.16 matrix in pixels per em, (xx, xy, yx, yy), and its em in 16.16 pixels before any room
    is made for simulated bold; None where it cannot scale. See ``scaler``."""
    a, b, c, d = matrix
    xx, xy, yx, yy = fix(a), -fix(c), fix(b), -fix(d)
    upem = units_per_em
    if not xy and not yx:
        pixels = abs(fix_mul(yy, upem))
        points = int32(divide(int32(pixels << 16) * 72, DPI))
        if not pixels:
            return None
        one = 0x10000 if yy > 0 else -0x10000
        rest = [one if xx == yy else fix_mul(xx, int32(divide(upem << 16, pixels))), 0, 0, one]
    else:
        points = int32(hypotenuse(*(int32(divide(value * upem * 72, DPI)) for value in (yx, yy))))
        if not points:
            return None
        whole = ((points >> 15) + 1) >> 1
        if not xx and not yy and xy == -yx:
            rest = [0, 0x10000 if xy > 0 else -0x10000, -0x10000 if xy > 0 else 0x10000, 0]
        else:
            if (whole + 1) * DPI < 0x8001:
                per_em = divide((upem << 16) * 0x480000, DPI * points)
            else:
                # Too large to divide by exactly, the em rounds to whole points.
                per_em = divide((upem << 16) * 72, DPI * whole)
            rest = [fix_mul(value, int32(per_em)) for value in (xx, xy, yx, yy)]
    if slant:
        rest[2] += fix_mul(rest[0], slant)
        rest[3] += fix_mul(rest[1], slant)
    em = int32(divide(points * DPI, 72))
    rest = [fix_mul(value, em) for value in rest]
    if embolden and em + 0x8000 >> 16 > 50:
        rest = [_reduced(value) for value in rest]
    return rest, em


def strike_em(matrix, units_per_em, *, embolden=False) -> tuple[int, int] | None:
    """The whole pixels per em across and down that the driver looks a strike up at, from its matrix after any
    room made for simulated bold: each axis's larger entry, rounded. None where it cannot scale."""
    driver = _driver_matrix(matrix, units_per_em, embolden=embolden)
    if driver is None:
        return None
    rest = driver[0]
    return max(map(abs, rest[:2])) + 0x8000 >> 16, max(map(abs, rest[2:])) + 0x8000 >> 16


def bold_reach(matrix, units_per_em) -> tuple[int, int]:
    """How many columns right and rows down the driver smears a strike's bitmap for simulated bold.

    Both come from the whole pixels per em before any room is made for bold: a fiftieth of them less half a
    hundredth, truncated; one more across."""
    driver = _driver_matrix(matrix, units_per_em)
    pixels = 0 if driver is None else driver[1] + 0x8000 >> 16
    down = int(Fraction(20 * pixels - 10, 1000))
    return down + 1, down


def scaler(matrix, units_per_em, *, slant=0, embolden=False, whole=False) -> Scaler | None:
    """How the driver scales through a notional-to-device matrix; None where it cannot.

    ``matrix`` is as for ``transformed_font.TransformedFont``. ``slant``
    is the shear of a simulated italic in 16.16, and ``embolden`` makes room for simulated
    bold above 50 pixels per em. ``whole`` is as for ``em_scaler``.
    """
    driver = _driver_matrix(matrix, units_per_em, slant=slant, embolden=embolden)
    if driver is None:
        return None
    return _fitted_scaler(driver[0], units_per_em, whole)


def _fitted_scaler(rest, units_per_em, whole):
    """The scaler of (xx, xy, yx, yy) in 16.16 pixels per em; None where nothing is left along an axis.

    What a ``whole`` em gains or loses by rounding, the outline does too: the turn is that of the unrounded one.
    """
    scale_x, scale_y = max(map(abs, rest[:2])), max(map(abs, rest[2:]))
    if not scale_x or not scale_y:
        return None
    pixels = scale_x + 0x8000 >> 16, scale_y + 0x8000 >> 16
    turn = *(fix_div(value, scale_x) for value in rest[:2]), *(fix_div(value, scale_y) for value in rest[2:])
    if whole:
        scale_x, scale_y = (value + 0x8000 & ~0xFFFF for value in (scale_x, scale_y))
        if not scale_x or not scale_y:
            return None
    ems = scale_x, scale_y
    return Scaler(*(axis_scale(em, units_per_em) for em in ems), turn, *pixels, ems, _diagonal(*rest))


def em_scaler(em, units_per_em, *, fitted=True, whole=False) -> Scaler | None:
    """How DirectWrite scales through 16.16 pixels per em; None where nothing is left along an axis.

    ``em`` holds the images of the em's x and y axes, (xx, xy, yx, yy), y up. A
    ``fitted`` outline is scaled before it is turned, for its instructions to
    move. Any other stays in notional units until the one step through the matrix.
    ``whole`` is for a font that asks for whole pixels per em, along each axis.
    """
    if fitted:
        return _fitted_scaler(em, units_per_em, whole)
    xx, xy, yx, yy = em
    if not (xx or xy) or not (yx or yy):
        return None
    turn = tuple(fix_div(value, units_per_em << 16) for value in (xx, xy, yx, yy))
    ems = tuple(max(map(abs, axis)) for axis in ((xx, xy), (yx, yy)))
    pixels = (value + 0x8000 >> 16 for value in ems)
    return Scaler(_notional, _notional, turn, *pixels, ems, _diagonal(xx, xy, yx, yy), fitted=False)


def _notional(value):
    """A coordinate in font units as 26.6. A flattened cubic curve has fractions of a unit."""
    return (value * 128 + 1) // 2


def equal_scales(across, down, whole, average_width, nearest) -> bool:
    """Whether both axes take the scale ``whole`` of a whole pixel em: where the average character is as wide with it.

    ``nearest`` rounds the difference in width. Half a pixel less is none to an upright font, but one to a
    transformed font; no picture tells whether Windows makes that difference.
    """
    return across == down or not nearest((across - whole) * average_width)


def whole_em(size, units_per_em) -> int:
    """The scaler's whole-pixel em: the pixels per notional unit held in
    16.16, times the em square, rounded."""
    per_unit = Fraction(floor(Fraction(size) * 65536 / units_per_em + Fraction(1, 2)), 65536)
    return floor(per_unit * units_per_em + Fraction(1, 2))


def postscript_cell(ascent, descent, units_per_em, across, down) -> tuple[int, int]:
    """The ascent and descent in pixels of a font with PostScript outlines, whose em is this high along each device axis.

    The driver makes the em whole pixels high first, also off the axes. It
    then rounds what the em has above the baseline, and the cell's rest over it.
    """
    whole = rounded(
        Fraction(hypot(*(fix(Fraction(side) / units_per_em) * units_per_em for side in (across, down)))) / 65536
    )
    if not whole:
        return 0, 0
    unit = fix_div(units_per_em << 16, whole << 16)
    above, leading = (
        fix_div(units << 16, unit) + 0x8000 >> 16 for units in (units_per_em - descent, ascent + descent - units_per_em)
    )
    return above + leading, whole - above


def without_traces(matrix):
    """A matrix without the entries that vanish in the font driver's 16.16.

    A quarter turn that is not quite exact still lies along the axes then.
    """
    return tuple(value if fix(value) else 0 for value in matrix)


def driver_matrix(matrix, units_per_em, *, postscript=False) -> tuple[tuple, Fraction, bool]:
    """The notional-to-device matrix GDI's font driver realizes for a requested one.

    Returns the matrix, how far it is enlarged and whether the font's glyphs
    are blank. The driver of TrueType outlines realizes no em shorter than 2 pixels: where the
    vertical scale rounds below that, it enlarges the whole matrix to it, so
    that text squashed flat grows wider in proportion. Glyphs whose em is
    then at most half a pixel wide are blank, and those of PostScript
    outlines whose em is less than half a pixel high.
    """
    a, b, c, d = (fix(value) for value in matrix)

    def em(x, y):
        """The 16.16 pixels per em along a matrix column."""
        return hypotenuse(x, y) * units_per_em

    height, enlargement = em(b, d), Fraction(1)
    if not height:
        return matrix, enlargement, True  # Nothing is left to enlarge.
    if (height + 0x8000) >> 16 < 2 and not postscript:
        if b or c:
            enlargement = Fraction(half_away(Fraction(2 << 32, height)), 65536)
            a, b, c, d = (half_away(value * enlargement) for value in (a, b, c, d))
        else:
            # A scale keeps the exact ratio of its axes.
            vertical = half_away(Fraction(2 << 16, units_per_em))
            enlargement = Fraction(vertical, abs(d))
            a, d = half_away(a * enlargement), vertical if d > 0 else -vertical
        matrix = tuple(Fraction(value, 65536) for value in (a, b, c, d))
    return matrix, enlargement, em(a, c) <= 0x8000 or em(b, d) < 0x8000


def default_em_height(m21, m22) -> Fraction:
    """The logical em of a zero font height: the device's 16 pixel default
    through the world y axis (whose device image is (m21, m22)), rounded to
    whole logical units with GDI's single-precision arithmetic."""
    a, b = float32(16 * m21), float32(16 * m22)
    length = efloat_sqrt(float32(float32(a * a) + float32(b * b)))
    if not length:
        return Fraction(24)
    value = float32(float32(1 / length) * 256)
    return Fraction(rounded(abs(value)) or 24)
