"""PostScript outlines as GDI's driver for them scans and smooths them.

Unlike the TrueType driver it does not round their points to 26.6, and gray
smoothing makes up for stems thinner than a pixel.
"""

from fractions import Fraction
from functools import partial
from itertools import pairwise
from math import ceil, floor, hypot
from typing import NamedTuple

from .font_scaler import fix, fix_mul, lines_per_em, rough_length
from .freetype_face import fine_points
from .mapping import rounded
from .numeric import half_away
from .outline_scan import cubic_lines, raw_contours
from .smoothing import GRAY_SAMPLES

# Samples an em up to which lines follow curves the most closely, and from which they don't follow them any less.
SMALL, MIDDLE = 8, 50
# How much further they stray for each sample an em between: a 42nd, in 2.30.
STEEPNESS = (1 << 30) // 42
# Parts of an arc that wait to be halved at most, and the extent of an arc that is halved first, in 65536ths.
MOST_HALVES, WIDEST_ARC = 6, 0x7F0000
# From this many samples an em, outlines paint every sample that they touch, and their curves have fewer lines.
LARGE = 400
# The part of the em, in 16.16, that GDI+ takes as the stem of a font that states none: about a twentieth.
USUAL_STEM = 0xCCD
# Samples across that a stem is wide, and the samples of all the rows of a pixel that DirectWrite's gray text adds.
DARKENING = (0, 8), (2, 8), (4, 5), (7, 5), (9, 0)


def _strayed(size) -> int:
    """How far curves may stray from the lines that they are drawn with, in letters of ``size`` samples an em: in
    256ths of a sample, see ``_arc_lines``."""
    over = (max(0, round(size * 65536) - 0x80000) * STEEPNESS + (1 << 29)) >> 30
    if size >= LARGE:
        flatness = min(0x9000 + over, 0xC0000)
    elif size <= SMALL:
        flatness = 0x9000
    else:
        flatness = 0x19000 + over if size < MIDDLE else 0x19000
    flatness >>= 8
    return max((flatness >> 2) + (flatness >> 3), 8)


def _halves(ends):
    """The parts of a cubic arc along one axis, whose places are integers and rounded down."""
    p0, p1, p2, p3 = ends
    p01, p12, p23 = p0 + p1 >> 1, p1 + p2 >> 1, p2 + p3 >> 1
    before, after = p01 + p12 >> 1, p12 + p23 >> 1
    middle = before + after >> 1
    return (p0, p01, before, middle), (middle, after, p23, p3)


def _is_line(ends, stray):
    """Whether an arc goes one way along an axis, with its control points near the thirds of the way."""
    p0, p1, p2, p3 = ends
    if not (p0 <= p1 <= p2 <= p3 or p0 >= p1 >= p2 >= p3):
        return False
    whole = abs(p3 - p0)
    return abs(whole - 3 * abs(p1 - p0)) <= stray and abs(2 * whole - 3 * abs(p2 - p0)) <= stray


def _arc_lines(stray, p0, p1, p2, p3):
    """The ends of the lines that a cubic arc is drawn with, of points in 65536ths of a sample, y up.

    It is halved, on a grid of 256ths from its least coordinates on, until its parts are nearly lines or
    ``MOST_HALVES`` of them wait for their turn.
    """
    axes = list(zip(p0, p1, p2, p3, strict=True))
    least = [min(axis) for axis in axes]
    if any(max(axis) - low >= WIDEST_ARC for axis, low in zip(axes, least, strict=True)):
        parts = zip(*map(_halves, axes), strict=True)
        return [end for part in parts for end in _arc_lines(stray, *zip(*part, strict=True))]
    waiting, ends = [[[value - low >> 8 for value in axis] for axis, low in zip(axes, least, strict=True)]], []
    while waiting:
        part = waiting.pop()
        if len(waiting) + 1 < MOST_HALVES and not all(_is_line(axis, stray) for axis in part):
            first, second = zip(*map(_halves, part), strict=True)
            waiting += second, first
        else:
            ends.append(tuple((axis[3] << 8) + low for axis, low in zip(part, least, strict=True)) if waiting else p3)
    return ends


def _with_lines(raw, size, matrix):
    """A contour of (point, tag) in 64ths of a sample, y down, with lines for its cubic arcs, on a grid of 65536ths,
    in letters ``size`` samples an em.

    The arcs are halved as the letter stands upright, before the ``matrix`` turns it by quarters or mirrors it, but
    those of large letters as they are in the end.
    """
    turned, right, up = False, 1, 1
    if size < LARGE:
        a, b, c, d = matrix
        turned = not a or not d
        if turned:
            a, d = c, b
        right, up = -1 if a < 0 else 1, -1 if d < 0 else 1

    def upright(point):
        x, y = (round(value * 1024) for value in point)
        return (right * y, up * x) if turned else (right * x, up * y)

    def placed(point):
        x, y = Fraction(right * point[0], 1024), Fraction(up * point[1], 1024)
        return (y, x) if turned else (x, y)

    lines = cubic_lines([(upright(point), tag) for point, tag in raw], partial(_arc_lines, _strayed(size)))
    return [(placed(point), tag) for point, tag in lines]


def paints_touched(matrix, units_per_em, samples) -> bool:
    """Whether a glyph covers the samples that its outline touches, ``samples`` a pixel, and not those whose centres
    are in it."""
    return lines_per_em(matrix, units_per_em, samples) >= LARGE


def whole_advance(units, em: int, units_per_em: int) -> int:
    """The pixels of an advance at an em of whole pixels. The font units a pixel and the quotient by them, both in
    16.16, decide what is halfway."""
    if not em:
        return 0
    per_pixel = rounded(Fraction(units_per_em << 16, em))
    quotient = Fraction(units << 16, per_pixel) if per_pixel else Fraction(units * em, units_per_em)
    return rounded(Fraction(rounded(quotient * 65536), 65536))


def reaches_a_row(heights, scale) -> bool:
    """Whether a contour has sample centres between its top and bottom. If not, dropout control doesn't save it."""
    return ceil(min(heights) * scale - 0.5) < ceil(max(heights) * scale - 0.5)


def bent_lines(contour, size, matrix):
    """A contour of (point, on-curve) pairs in 64ths of a sample, y down, whose cubic arcs GDI+ draws as lines, in
    letters ``size`` samples high that a ``matrix`` as in ``OutlineFont`` turns.

    It does so as GDI does, but takes no longer lines in the largest letters.
    """
    if size >= LARGE:
        size, matrix = LARGE - 1, (1, 0, 0, -1)
    return _with_lines([(point, 1 if on else 2) for point, on in contour], size, matrix)


def postscript_contours(outline, matrix, units_per_em, samples=1, *, shift=(0, 0), thin=False):
    """The contours of an outline in font units as ``scan_outline`` takes them, through a ``matrix`` as in
    ``OutlineFont`` and moved by ``shift`` pixels, for that many ``samples`` a pixel across and down.
    Small ones that lie between two rows of samples are left out, unless ``thin`` ones count.
    """
    a, b, c, d = (Fraction(samples * fix(value), 1024) for value in matrix)
    right, down = (64 * samples * pixels for pixels in shift)
    points = [(a * u + b * v + right, c * u + d * v + down) for u, v in outline.points]
    size = lines_per_em(matrix, units_per_em, samples)
    contours, start = [], 0
    for end in outline.contours:
        raw = [(points[i], outline.tags[i] & 3) for i in range(start, end + 1)]
        start = end + 1
        lines = _with_lines(raw, size, (a, b, c, d))
        if lines and (thin or size >= LARGE or reaches_a_row([y for (_, y), _ in lines], Fraction(1, 64))):
            contours.append([(x / samples, y / samples) for (x, y), _ in lines])
    return contours


def path_commands(outline, matrix, *, shift=(0, 0)):
    """The contours of an outline in font units as figures of a path in 28.4: the start, then lines and cubic curves.

    It goes through a ``matrix`` as in ``OutlineFont`` and moves by ``shift`` pixels. The points are in 65536ths of a
    pixel, y down, as is each product, and lose what is below a 16th.
    """
    a, b, c, d = map(fix, matrix)
    right, down = (half_away(65536 * Fraction(pixels)) for pixels in shift)
    figures = []
    for contour in raw_contours(outline, 0):
        points = [
            (
                (
                    half_away(a * u) + half_away(b * v) + right >> 12,
                    half_away(c * u) + half_away(d * v) + down >> 12,
                ),
                on,
            )
            for (u, v), on in contour
        ]
        start = at = points[0][0]
        rest, commands = iter(points[1:] + points[: not points[-1][1]]), []
        for point, on in rest:
            command = (at, point) if on else (at, point, next(rest)[0], next(rest)[0])
            at = command[-1]
            commands.append(command)
        figures.append((start, tuple(commands)))
    return figures


def covering_samples(stem, *along) -> int:
    """How many of a pixel's samples make it as good as covered: as many as the font's standard ``stem`` covers, but at
    least two. ``along`` is how far a font unit of its width goes on the device, along both axes if the text slants.
    See ``gray_levels``."""
    width = round(stem * hypot(*map(fix, along)))
    return max(2, min(GRAY_SAMPLES**2, GRAY_SAMPLES**2 * width >> 16))


def stem_width(stem, units_per_em: int, x, y) -> int:
    """The 16.16 width that a font's standard ``stem``, or the usual one if it is None, has in GDI+'s text.

    ``x`` and ``y`` are how far a font unit of its width goes. The usual one is a part of the em, whose length
    ``rough_length`` measures."""
    x, y = fix(x), fix(y)
    if stem is None:
        return fix_mul(rough_length(x * units_per_em, y * units_per_em), USUAL_STEM)
    return int(stem * hypot(x, y))


def stem_darkening(width: int) -> int:
    """How many samples in all the rows of a pixel DirectWrite adds to the right edges of gray letters, by the
    ``stem_width`` of their standard stem in samples."""
    width = Fraction(width, 0x10000)
    for (start, high), (end, low) in pairwise(DARKENING):
        if width <= end:
            return floor(high + (low - high) * max(width - start, 0) / (end - start) + Fraction(1, 2))
    return 0


class PlainOutline(NamedTuple):
    """An outline that outlasts the glyph slot it was loaded to."""

    points: list
    tags: list
    contours: list

    @classmethod
    def load(cls, face, index):
        """That of a glyph, in font units and parts of them."""
        points = fine_points(face, index)
        return cls(points, face.glyph.outline.tags, face.glyph.outline.contours)
