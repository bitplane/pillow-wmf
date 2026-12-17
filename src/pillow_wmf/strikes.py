"""Embedded bitmap strikes (EBLC, EBDT and EBSC) as Windows draws them in place of a TrueType face's outlines.

Windows takes a glyph's bitmap from a strike of one bit a pixel where the
font's em, in whole pixels across and down, is the strike's, or one that EBSC
lends the strike to. Text must be NONANTIALIASED, or ANTIALIASED at a size GDI
does not smooth, without simulated italic, and turned by whole quarter turns
without reflection; otherwise, as at every ClearType quality, the outlines are
drawn. Strikes of more bits a pixel are never drawn; where two strikes share
an em, the first of one bit a pixel is. Every index format and image format,
composites included, is read.

The glyph advances as its outline does; the bitmap sits at its own bearings,
and keeps only its rows within the font's cell. A glyph the strike has no
bitmap for is drawn from its outline.

Simulated bold above 50 pixels per em takes about a fiftieth of the matrix's
whole pixels off it (see ``font_scaler``), and the strike is looked up at
what that leaves along each axis, rounded. The axes can round apart, so that
no strike fits and the outlines are drawn.

A lent strike's bitmaps are scaled: their width, height and bearings each by
its ratio of ems, rounded to the nearest pixel (halves away from zero), and
each pixel of the result shows the source pixel under its centre. Simulated
bold widens each row by a pixel to the right and smears it there, each pixel
inked where any of the ``across`` to its left is; the bitmap keeps one
column more than it had, so that from 51 pixels per em, where ``across`` is
2, its last columns are lost. It smears ``down`` rows downward within its
own height in the same way, losing its last rows; ``across`` and ``down``
are a fiftieth of the em less half a hundredth, truncated, one more across
(``font_scaler.bold_reach``). At a lent em it does not: the scaled width, and the left
bearing, each grow by a pixel (away from the origin) where they are not 0,
and the bitmap is scaled into the wider box. What spreads past the font's
ink window is cut off as an outline's is.
"""

import struct
from dataclasses import dataclass
from fractions import Fraction
from math import floor


@dataclass(frozen=True)
class Bitmap:
    """A glyph's bitmap from a strike: its rows of 0 or 255, ``left`` of the origin's column and ``top`` rows above
    the baseline."""

    width: int
    height: int
    left: int
    top: int
    pixels: bytes

    def row(self, row):
        return self.pixels[row * self.width : (row + 1) * self.width]


def strike_sizes(location: bytes) -> dict[tuple[int, int], int]:
    """The ems, in pixels across and down, of an EBLC table's strikes of one bit a pixel, each to the first such
    strike's number in the table."""
    if len(location) < 8:
        return {}
    (count,) = struct.unpack_from(">I", location, 4)
    sizes = {}
    for number in range(count):
        at = 8 + 48 * number + 44
        if at + 3 > len(location):
            break
        across, down, depth = location[at : at + 3]
        if depth == 1:
            sizes.setdefault((across, down), number)
    return sizes


def strike_ems(location: bytes) -> frozenset[tuple[int, int]]:
    """The ems, in pixels across and down, of all an EBLC table's strikes, whatever their depth."""
    if len(location) < 8:
        return frozenset()
    (count,) = struct.unpack_from(">I", location, 4)
    return frozenset(
        (location[at], location[at + 1])
        for at in (8 + 48 * number + 44 for number in range(count))
        if at + 2 <= len(location)
    )


def lent_sizes(scaling: bytes) -> dict[tuple[int, int], tuple[int, int]]:
    """An EBSC table's ems, in pixels across and down, each to the em of the strike it is lent."""
    if len(scaling) < 8:
        return {}
    (count,) = struct.unpack_from(">I", scaling, 4)
    sizes = {}
    for number in range(count):
        at = 8 + 28 * number + 24
        if at + 4 > len(scaling):
            break
        across, down, source_across, source_down = scaling[at : at + 4]
        sizes.setdefault((across, down), (source_across, source_down))
    return sizes


def _nearest(value: Fraction) -> int:
    """To the nearest integer, halves away from zero."""
    magnitude = floor(abs(value) + Fraction(1, 2))
    return magnitude if value >= 0 else -magnitude


def _bolder(pixels: int) -> int:
    """A scaled width or left bearing of a lent strike under simulated bold: a pixel more, away from 0, unless 0."""
    return pixels + (pixels > 0) - (pixels < 0)


def scaled(bitmap: Bitmap, across: Fraction, down: Fraction, *, bold=False) -> Bitmap:
    """The bitmap of a lent strike, scaled by the ratios of its ems across and down, in the box of simulated bold
    where ``bold``; see the module."""
    if across == down == 1:
        return bitmap
    width, height = _nearest(bitmap.width * across), _nearest(bitmap.height * down)
    left = _nearest(bitmap.left * across)
    if bold:
        width, left = _bolder(width), _bolder(left)
    columns = [floor((column + Fraction(1, 2)) * bitmap.width / width) for column in range(width)]
    lines = [floor((line + Fraction(1, 2)) * bitmap.height / height) for line in range(height)]
    rows = (bitmap.row(line) for line in lines)
    pixels = b"".join(bytes(row[column] for column in columns) for row in rows)
    return Bitmap(width, height, left, _nearest(bitmap.top * down), pixels)


def emboldened(bitmap: Bitmap, across: int = 1, down: int = 0) -> Bitmap:
    """The bitmap widened by a pixel to the right, each pixel inked where it or any of the ``across`` to its left
    is, and each row where it or any of the ``down`` above it is, from what fits: see the module."""
    if not bitmap.width:
        return bitmap
    width = bitmap.width + 1
    kept = max(0, width - across)
    rows = [bitmap.row(line)[:kept].ljust(width, b"\0") for line in range(max(0, bitmap.height - down))]
    rows = [bytes(max(row[max(0, column - across) : column + 1]) for column in range(width)) for row in rows]
    blank = bytes(width)
    rows += [blank] * (bitmap.height - len(rows))
    smeared = [
        bytes(max(pixels) for pixels in zip(*rows[max(0, line - down) : line + 1], strict=True))
        for line in range(bitmap.height)
    ]
    return Bitmap(width, bitmap.height, bitmap.left, bitmap.top, b"".join(smeared))


def within_cell(bitmap: Bitmap, ascent: int, descent: int) -> Bitmap:
    """The rows of the bitmap from ``ascent`` above the baseline to ``descent`` below it."""
    first = max(0, bitmap.top - ascent)
    last = min(bitmap.height, bitmap.top + descent)
    if (first, last) == (0, bitmap.height):
        return bitmap
    if last <= first:
        return Bitmap(0, 0, 0, 0, b"")
    pixels = bitmap.pixels[first * bitmap.width : last * bitmap.width]
    return Bitmap(bitmap.width, last - first, bitmap.left, bitmap.top - first, pixels)


def turned(bitmap: Bitmap, unit: tuple[int, int, int, int]) -> tuple[tuple[int, int], tuple[int, int], bytes]:
    """The bitmap's size, bearing and pixels on the device, through ``unit``: (a, b, c, d) of -1, 0 and 1, one of a
    and b nonzero and one of c and d, which take a glyph's point (x, y up) to the device's (a x + b y, c x + d y),
    y down. The bearing is the device offset of the first pixel from the origin."""
    a, b, c, d = unit
    inked = []
    for line in range(bitmap.height):
        bottom = bitmap.top - line - 1
        row = bitmap.row(line)
        for column, value in enumerate(row):
            if value:
                x = bitmap.left + column
                # The pixel's square, (x, bottom) to (x + 1, bottom + 1), lands on one device pixel.
                device = (
                    min(a * x + b * bottom, a * (x + 1) + b * (bottom + 1)),
                    min(c * x + d * bottom, c * (x + 1) + d * (bottom + 1)),
                )
                inked.append(device)
    if not inked:
        return (0, 0), (0, 0), b""
    left, top = min(x for x, _ in inked), min(y for _, y in inked)
    width, height = max(x for x, _ in inked) + 1 - left, max(y for _, y in inked) + 1 - top
    pixels = bytearray(width * height)
    for x, y in inked:
        pixels[(y - top) * width + x - left] = 255
    return (width, height), (left, top), bytes(pixels)
