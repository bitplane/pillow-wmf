"""Laid out text: glyphs with their places, background cells and decorations."""

from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import accumulate
from math import ceil, floor

from .constants import ETO_IGNORELANGUAGE, TA_BASELINE, TA_BOTTOM, TA_CENTER, TA_RIGHT, TA_RTLREADING, TA_UPDATECP
from .glyph import Glyph
from .objects import FontRequest


@dataclass(frozen=True)
class TextAlignment:
    """Which point of a run lies at its reference point, and whether that is the current position."""

    horizontal: int = 0  # TA_LEFT, TA_RIGHT or TA_CENTER.
    vertical: int = 0  # TA_TOP, TA_BOTTOM or TA_BASELINE.
    updates: bool = False
    # Whether the run reads right to left.
    reading: bool = False
    # Whether it is TA_CENTER without the bit it shares with TA_RIGHT. The language pack knows no such alignment. It
    # places the parts of a run as for TA_LEFT, over the box GDI draws by its own reading, and TA_UPDATECP leaves the
    # current position where it measured the run: at the end of one that starts from the logical origin.
    half_centered: bool = False

    @property
    def of_parts(self):
        """The alignment by which the language pack places the parts of a run."""
        return replace(self, horizontal=0) if self.half_centered else self

    def back(self, end):
        """How far a run with an ``end`` moves back from its reference point: by half, toward zero, if centred."""
        if self.horizontal == TA_RIGHT:
            return tuple(end)
        return tuple(int(value / 2) for value in end) if self.horizontal == TA_CENTER else (0, 0)

    def onward(self, end):
        """How far such a run takes the current position from its reference point: to its other end, a centred one not.

        Still, that leaves the position as a point of the device, which reads back as a whole pixel's.
        """
        if self.horizontal == TA_CENTER:
            return 0, 0
        return tuple(-value for value in end) if self.horizontal == TA_RIGHT else tuple(end)

    @classmethod
    def read(cls, flags, rtl=False):
        """The alignment that SetTextAlign's ``flags`` give, in a layout that is ``rtl``.

        TA_CENTER and TA_BASELINE are two bits each. Without the one it shares with TA_BOTTOM, TA_BASELINE stays what
        it is; without the one it shares with TA_RIGHT, TA_CENTER becomes TA_RIGHT, except in an RTL layout.
        """
        horizontal, vertical = flags & TA_CENTER, flags & TA_BASELINE
        half = horizontal == TA_CENTER ^ TA_RIGHT
        if half:
            horizontal = TA_CENTER if rtl else TA_RIGHT
        if vertical == TA_BASELINE ^ TA_BOTTOM:
            vertical = TA_BASELINE
        return cls(horizontal, vertical, bool(flags & TA_UPDATECP), bool(flags & TA_RTLREADING), half)

    def mirrored(self, rtl):
        """The alignment with its left and right edges swapped in a layout that is ``rtl``, which undoes itself."""
        return replace(self, horizontal=self.horizontal ^ TA_RIGHT) if rtl and self.horizontal != TA_CENTER else self


@dataclass(frozen=True)
class TextRun:
    """A run of characters or of glyph indices in a realized font, as each way to lay it out takes it."""

    request: FontRequest
    face: object
    characters: str | None
    glyph_indices: tuple[int, ...] | None = None
    alignment: TextAlignment = TextAlignment()
    # The reference point, in logical units and in sixteenths of a device pixel.
    origin: tuple[int, int] = (0, 0)
    fixed_origin: tuple[int, int] = (0, 0)
    advances: tuple[int, ...] = ()
    vertical_advances: tuple[int, ...] = ()
    options: int = 0
    # Whether the text is of a WMF, in bytes of a code page. That of an EMF counts as Unicode text.
    coded: bool = False
    # The quarter turns a raster run takes on the page, or None.
    turns: int | None = None
    # The runs the language pack finds in it, from left to right, unless they keep their order, and the
    # positions of the characters that draw the font's blank glyph.
    runs: tuple = ()
    blanks: frozenset[int] = frozenset()
    # Whether GDI hands the run to the language pack, which draws it item by item.
    by_item: bool = False

    @property
    def whole_advances(self):
        """Whether the letters of an outline font go by their own device advances: in a face that goes by whole pixels
        when level, and in a text that skips the language pack."""
        return self.face.outline and (self.face.whole_advances or bool(self.options & ETO_IGNORELANGUAGE))

    @property
    def pixel(self):
        """The device pixel of the reference point."""
        return tuple((value + 8) >> 4 for value in self.fixed_origin)

    @property
    def precise_origin(self):
        """The reference point in device pixels, not rounded to a whole one."""
        return tuple(Fraction(value, 16) for value in self.fixed_origin)


@dataclass(frozen=True)
class TextLayout:
    # Each with the pixel of its origin, which its bearing goes from.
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
        starts = [(entry[baseline] + entry[2].bearing[baseline], entry[2].size[baseline]) for entry in covered]
        low[baseline] = min([low[baseline], *(start for start, _ in starts)])
        high[baseline] = max([high[baseline], *(start + size for start, size in starts)])
    for x, y, glyph in whole:
        left, top = x + glyph.bearing[0], y + glyph.bearing[1]
        low = [min(edge, start) for edge, start in zip(low, (left, top), strict=True)]
        ends = (left + glyph.size[0], top + glyph.size[1])
        high = [max(edge, end) for edge, end in zip(high, ends, strict=True)]
    box, cut = (*low, *high), {}
    # The copies of one glyph stay one object, which is drawn once in a place.
    return tuple((x, y, cut.setdefault(id(glyph), glyph.changed(clip=box))) for x, y, glyph in glyphs)
