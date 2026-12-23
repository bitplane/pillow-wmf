"""Laid out text: glyphs with their places, background cells and decorations."""

from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import accumulate
from math import ceil, floor

from .glyph import Glyph


@dataclass(frozen=True)
class TextLayout:
    glyphs: tuple[tuple[int, int, Glyph], ...] = ()
    background: tuple[tuple[int | Fraction, int | Fraction], ...] | None = None
    position: tuple[int | Fraction | float, int | Fraction | float] | None = None
    decorations: tuple[tuple[tuple[int, int], ...], ...] = ()
    # The 28.4 device current position a TA_UPDATECP run leaves.
    fixed_position: tuple[int, int] | None = None
    # Logical partial extents of the run, as GetTextExtentExPoint reports
    # them; empty when explicit advances place the glyphs.
    extents: tuple[int, ...] = ()
    # The run's logical size as GetTextExtentExPoint reports it, where it
    # differs from the last partial extent.
    size: tuple[int, int] | None = None
    # Each glyph's exact logical advance, where a general transform draws the run.
    widths: tuple[Fraction, ...] = ()
    # The exact logical ascent and descent of the font's cell there.
    cell: tuple[Fraction, Fraction] | None = None
    # How many glyphs each call draws, where they are drawn by calls of their own over the background.
    parts: tuple[int, ...] = ()


def carried_space(x, total, widths, advances, margin=0):
    """Where the space that carries a run's background and rules starts, and its advance: from ``x``, the run's ``total``.

    ``widths`` are the glyphs' own, ``advances`` those they were given. Where
    the total is negative the space instead covers the glyph cells: from the pen
    before the last glyph, if that lies behind the start, to ``margin`` past
    the furthest cell end.
    """
    if total >= 0:
        return x, total
    pens = list(accumulate(advances, initial=0))[:-1]
    behind = min(0, pens[-1])
    return x + behind, max(pen + width for pen, width in zip(pens, widths, strict=True)) - behind + margin


def shown_within(glyphs, covered, cell, baseline, whole=()):
    """The glyphs, cut off at the box GDI gives the text call: the bounds of the run's cell.

    ``cell`` holds the corners of the run's cell. Along ``baseline``, the
    device axis the run follows, the box also takes in the ``covered``
    glyphs. With None the run follows neither axis: the cell holds the
    glyphs' nominal ink, and the box is two pixels larger all round. Either
    way it takes in the ``whole`` glyphs.
    """
    edges = list(zip(*cell, strict=True))
    margin = 2 if baseline is None else 0
    low, high = [floor(min(edge)) - margin for edge in edges], [ceil(max(edge)) + margin for edge in edges]
    if baseline is not None:
        low[baseline] = min([low[baseline], *(entry[baseline] for entry in covered)])
        high[baseline] = max([high[baseline], *(entry[baseline] + entry[2].size[baseline] for entry in covered)])
    for left, top, glyph in whole:
        low = [min(edge, start) for edge, start in zip(low, (left, top), strict=True)]
        ends = (left + glyph.size[0], top + glyph.size[1])
        high = [max(edge, end) for edge, end in zip(high, ends, strict=True)]
    box, cut = (*low, *high), {}
    # The copies of one glyph stay one object, which is drawn once in a place.
    return tuple((left, top, cut.setdefault(id(glyph), replace(glyph, clip=box))) for left, top, glyph in glyphs)
