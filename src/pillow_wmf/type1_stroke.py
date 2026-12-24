"""The letters of a PostScript Type 1 font that are lines along their outlines, as outlines to fill.

FreeType's stroker does it. GDI's and GDI+'s in this package are for pens in pixels, with the roundings of Windows.
"""

from collections.abc import Iterator, Sequence
from ctypes import byref
from itertools import pairwise
from math import hypot

import freetype as ft
from fontTools.misc.roundTools import otRound

from .binary import FormatError
from .budget import WorkClock
from .freetype_face import FREETYPE
from .type1_outlines import POINTS, REACH, Point, Type1Glyph

# Of a part of an outline or of a border, in units of about 10 nanoseconds as a ``WorkClock`` counts.
PART_WORK = 500
FINE = 256  # In how many parts of a font unit FreeType works.
# The font does not say how lines are joined and end, so that is as PostScript starts a page: corners go to a point
# unless that is ten times as far out as the line is wide, and ends are cut off square where the outline ends.
JOIN, MITER_LIMIT = 3, 10 << 16  # FT_STROKER_LINEJOIN_MITER_FIXED, which freetype-py leaves out.
LEAST = 2  # What goes less far in those parts has no direction to speak of.
ON_CURVE = 1
ASIDE = 2  # In font units: more than half of the narrowest line.
NO_STEMS = frozenset(), frozenset()


def stroked(glyph: Type1Glyph, width: float, clock: WorkClock) -> Type1Glyph:
    """The glyph with lines of a width in font units along its outlines instead. It advances as far as before.

    It has no stems for hints, as those lie between the outlines rather than where the lines are.
    """
    if width > REACH or any(abs(number) > REACH for number in glyph.box or ()):
        raise FormatError("Its glyphs are too large")
    clock.spend(PART_WORK * len(glyph.parts))
    parts, count = [], 0
    try:
        with FREETYPE:
            stroker = ft.Stroker()
            stroker.set(otRound(width / 2 * FINE), ft.FT_STROKER_LINECAP_BUTT, JOIN, MITER_LIMIT)
            for start, end in _outlines(glyph):
                for border in _borders(stroker, glyph.parts[start:end], end in glyph.closed):
                    clock.spend(PART_WORK * len(border))
                    parts += border
                    count += sum(len(points) for _, points, _ in border)
                    if count > POINTS:
                        raise FormatError("Its glyphs have too many points")
    except ft.FT_Exception as error:
        raise FormatError(f"Its glyphs cannot be drawn with strokes: {error}") from error
    return Type1Glyph(glyph.width, parts, accent=glyph.accent)


def thinly_stroked(glyph: Type1Glyph, scale: Sequence[float], pixels: float, clock: WorkClock) -> Type1Glyph:
    """The glyph with lines that are so many ``pixels`` wide each way once ``scale`` has made it larger.

    ``scale`` is how many pixels a font unit across goes to the right, and one up to the right and up. A turn on the
    device changes nothing for a round pen, so there is none in it.

    Lines that lie or stand on a boundary of pixels would be in both or in none of them where text is not smoothed, as
    the points of a font are at whole units. So all of them are off by ``ASIDE``, which has them in one.
    """
    across, lean, up = scale
    pixel = 1 / max(across, hypot(lean, up))  # Outlines stay about as large as they are, as there are limits.
    across, lean, up = across * pixel, lean * pixel, up * pixel
    lines = stroked(glyph.placed((across, 0, lean, up, 0, 0)), pixels * pixel, clock)
    lines = lines.placed((1 / across, 0, -lean / across / up, 1 / up, ASIDE, ASIDE))
    parts = [(kind, tuple((otRound(x), otRound(y)) for x, y in points), stems) for kind, points, stems in lines.parts]
    return Type1Glyph(glyph.width, parts, accent=glyph.accent)


def _outlines(glyph: Type1Glyph) -> Iterator[tuple[int, int]]:
    """Where each outline of a glyph has its parts, from the move to its start."""
    starts = [place for place, (kind, _, _) in enumerate(glyph.parts) if kind == "rmoveto"]
    yield from pairwise([*starts, len(glyph.parts)])


def _apart(one: Point, other: Point) -> bool:
    return any(abs(a - b) >= LEAST for a, b in zip(one, other, strict=True))


def _borders(stroker: ft.Stroker, parts: Sequence, closed: bool) -> Iterator[list]:
    """What bounds the line along an outline: both of its sides, or one way around it if the outline has ends."""
    (start,), *ways = [
        [tuple(otRound(number * FINE) for number in point) for point in points] for _, points, _ in parts
    ]
    drawn, here = [], start
    for way in ways:
        if closed and not _apart(way[-1], start):
            way[-1] = start  # Not a step that a division left, which would be a side with corners of its own.
        # FreeType passes over such parts too, and crashes where there is nothing else.
        if any(_apart(*ends) for ends in pairwise([here, *way])):
            drawn.append(way)
            here = way[-1]
    if not drawn:
        return
    stroker.rewind()
    stroker.begin_subpath(byref(ft.FT_Vector(*start)), not closed)
    for way in drawn:
        (stroker.line_to if len(way) == 1 else stroker.cubic_to)(*(byref(ft.FT_Vector(*point)) for point in way))
    stroker.end_subpath()
    points, contours = stroker.get_counts()
    outline, library = ft.FT_Outline(), ft.get_handle()
    if ft.FT_Outline_New(library, points, contours, byref(outline)):
        raise FormatError("Its glyphs have too many points")
    try:
        outline.n_points = outline.n_contours = 0  # What is exported is added to them.
        ft.FT_Stroker_Export(stroker._FT_Stroker, byref(outline))
        ends = [-1, *outline.contours[: outline.n_contours]]
        places = [(point.x / FINE, point.y / FINE) for point in outline.points[: outline.n_points]]
        tags = [tag & 3 for tag in bytes(outline.tags[: outline.n_points])]
    finally:
        ft.FT_Outline_Done(library, byref(outline))
    for before, last in pairwise(ends):
        yield _drawn(places[before + 1 : last + 1], tags[before + 1 : last + 1])


def _drawn(points: list[Point], tags: list[int]) -> list:
    """The parts that draw a border. It is turned round, as PostScript has ink to the left of its outlines."""
    points = [points[0], *reversed(points)]
    on_curve = [tag == ON_CURVE for tag in (tags[0], *reversed(tags))]
    parts, at = [("rmoveto", (points[0],), NO_STEMS)], 1
    while at < len(points):
        size = 1 if on_curve[at] else 3
        drawn = tuple(points[at : at + size])
        # The last line would only close it, and FreeType leaves some where the corners of a side meet in a point.
        if size == 3 or drawn[0] != points[at - 1] and at + 1 < len(points):
            parts.append(("rlineto" if size == 1 else "rrcurveto", drawn, NO_STEMS))
        at += size
    return parts
