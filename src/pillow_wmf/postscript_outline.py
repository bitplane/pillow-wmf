"""PostScript outlines as GDI's driver for them scans and smooths them.

Unlike the TrueType driver it does not round their points to 26.6, and gray
smoothing makes up for stems thinner than a pixel.
"""

from fractions import Fraction
from itertools import pairwise
from math import ceil, floor
from typing import NamedTuple

from .font_scaler import fix
from .font_tables import STANDARD_STEM
from .freetype_face import fine_points
from .mapping import rounded
from .outline_scan import cubic_lines
from .smoothing import GRAY_SAMPLES

# Halved as often, points still are exact in a float.
MOST_HALVINGS = 8
# In letters of fewer samples an em the lines of curves are longer; see ``_strayed``.
SMALL = 50
# From this many samples an em, outlines paint every sample that they touch, and their curves have fewer lines.
LARGE = 400
BENT = Fraction(99, 4)  # 64ths of a sample; see ``_bent``.
# Thousandths of a pixel that a stem is wide, and the part of a pixel that DirectWrite's gray text adds. Found by
# measuring too.
DARKENING = (0, Fraction(1, 2)), (500, Fraction(1, 2)), (1000, Fraction(5, 16)), (1750, Fraction(5, 16)), (2250, 0)


def _middle(a, b):
    return (a[0] + b[0]) / 2, (a[1] + b[1]) / 2


def _lower_middle(a, b):
    """The middle of two points in 64ths of a sample, y down, to the left and down on a grid of 256ths."""
    return Fraction(floor(2 * (a[0] + b[0])), 4), Fraction(ceil(2 * (a[1] + b[1])), 4)


def _strayed(size) -> float:
    """How far curves may stray from the lines that they are drawn with, in letters of ``size`` samples an em: see
    ``_halved``. Windows' pictures of free fonts put it here at every size from 8 to 200 pixels, for smoothed and
    unsmoothed letters alike."""
    if size < SMALL:
        return 0.52 + 0.00875 * float(size)
    return min(0.22 + 0.00875 * float(size), 4.5) if size >= LARGE else 0.59


def _halved(arc, stray, depth=0):
    """The ends of the lines that a cubic arc is drawn with.

    It is halved until both control points of each part are close to the thirds of its line, taken along the axes: at
    most a third of ``stray`` away.
    """
    p0, p1, p2, p3 = arc
    if depth == MOST_HALVINGS or all(
        abs(3 * b - 2 * a - d) <= stray and abs(3 * c - a - 2 * d) <= stray
        for a, b, c, d in zip(p0, p1, p2, p3, strict=True)
    ):
        return [p3]
    return [end for part in _halves(*arc, _middle) for end in _halved(part, stray, depth + 1)]


def _halves(p0, p1, p2, p3, middle_of):
    p01, p12, p23 = middle_of(p0, p1), middle_of(p1, p2), middle_of(p2, p3)
    before, after = middle_of(p01, p12), middle_of(p12, p23)
    middle = middle_of(before, after)
    return (p0, p01, before, middle), (middle, after, p23, p3)


def paints_touched(pixels_per_em, samples) -> bool:
    """Whether a glyph covers the samples that its outline touches, ``samples`` a pixel, and not those whose centres
    are in it."""
    return pixels_per_em * samples >= LARGE


def loses_edges(stem, across) -> bool:
    """Whether unsmoothed letters are drawn without the pixels just inside their edges, by the wider of the font's
    standard stems, ``stem``, at ``across`` pixels per font unit. In fonts that state none they never are. Windows'
    pictures put the border between 1.44 and 1.6 pixels."""
    return stem != STANDARD_STEM and stem * across < 1.5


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


def _bent(*arc, depth=0):
    """The ends of the lines that GDI+ draws a cubic arc with, in 64ths of a sample, y down.

    It is halved until each part bends by little, however long it is. Middles are rounded down, y up. The amounts are
    those with the fewest wrong pixels in Windows' pictures of round strokes, 60 to 592 samples an em; a few remain.
    """
    bend = max(abs(start - a - b + end) for start, a, b, end in zip(*arc, strict=True))
    if depth == MOST_HALVINGS or bend <= BENT:
        return [arc[3]]
    return [end for part in _halves(*arc, _lower_middle) for end in _bent(*part, depth=depth + 1)]


def bent_lines(contour):
    """A contour of (point, on-curve) pairs in 64ths of a sample, y down, whose cubic arcs GDI+ draws as lines."""
    return cubic_lines([(point, 1 if on else 2) for point, on in contour], _bent)


def postscript_contours(outline, matrix, ppem, samples=1, *, shift=(0, 0)):
    """The contours of an outline in font units as ``scan_outline`` takes them, through a ``matrix`` as in
    ``OutlineFont`` and moved by ``shift`` pixels, for that many ``samples`` a pixel across and down.
    """
    a, b, c, d = (fix(value) / 1024 for value in matrix)
    right, down = (64 * float(pixels) for pixels in shift)
    points = [(a * u + b * v + right, c * u + d * v + down) for u, v in outline.points]
    touched = paints_touched(ppem, samples)
    stray = 64 / samples * _strayed(ppem * samples)
    contours, start = [], 0
    for end in outline.contours:
        raw = [(points[i], outline.tags[i] & 3) for i in range(start, end + 1)]
        start = end + 1
        lines = cubic_lines(raw, lambda *arc: _halved(arc, stray))
        if lines and (touched or reaches_a_row([y for (_, y), _ in lines], samples / 64)):
            contours.append([(Fraction(x), Fraction(y)) for (x, y), _ in lines])
    return contours


def covering_samples(stem, across) -> int:
    """How many of a pixel's samples make it as good as covered: as many as the font's standard ``stem`` covers, at
    ``across`` pixels per font unit. See ``gray_levels``."""
    return max(1, min(GRAY_SAMPLES**2, floor(GRAY_SAMPLES**2 * stem * Fraction(fix(across), 65536))))


def stem_darkening(stem, units_per_em: int, pixels: int) -> Fraction:
    """The part of a pixel by which DirectWrite makes letters wider in gray text, by the font's standard ``stem``."""
    width = Fraction(stem) * pixels * 1000 / units_per_em
    for (start, high), (end, low) in pairwise(DARKENING):
        if width <= end:
            return high + (low - high) * max(width - start, 0) / (end - start)
    return Fraction(0)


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
