"""The hints of PostScript outlines: which stems a glyph names, and its outline with those stems where Windows has them.

The terms are those of Adobe's Technical Note #5177 and of its book on Type 1 fonts. ``stem_locks`` says where the
stems go.
"""

from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from math import floor
from typing import NamedTuple

from .binary import FormatError
from .font_tables import OpenedOutlines, OutlineExtractor, reading_font
from .postscript_outline import PlainOutline
from .smoothing import GRAY_SAMPLES
from .stem_locks import ONE, Axis, Locks, UsualWidths, ZoneRules, Zones

# Letters of fewer lines of samples have no hints. Up to so many more, stems that are close are spread.
LEAST_LINES, SPREAD_LINES = 4 * ONE, (0x68000, 0x118000)


class Stems(NamedTuple):
    """The stems that hold for a point, as pairs of edges in font units: those that lie, and those that stand. Then those
    of either that are to stay evenly spaced in threes."""

    level: tuple = ()
    upright: tuple = ()
    level_group: tuple = ()
    upright_group: tuple = ()


@dataclass(frozen=True)
class FontHints:
    """The usual widths of a font's stems, each listed ones and the standard one, and the heights that it aligns its
    letters to, in 65536ths of a unit."""

    upright: tuple = ((), 0)
    level: tuple = ((), 0)
    zones: ZoneRules = ZoneRules()

    @classmethod
    def read(cls, private) -> "FontHints":
        """Those of a private dictionary; in a variable font, of the default instance."""

        def number(name, usual):
            value = getattr(private, name, None)
            value = value[0] if isinstance(value, list) and value else value
            return _fixed(value) if usable(value) else usual

        def usable(value):
            return isinstance(value, int | float) and abs(value) < 0x8000

        def listed(name):
            values = getattr(private, name, None) or ()
            values = [value[0] if isinstance(value, list) and value else value for value in values]
            return tuple(map(_fixed, values)) if all(map(usable, values)) else ()

        def widths(way):
            standard = number(f"Std{way}W", 0)
            # The standard width counts alone in a font that lists none.
            return listed(f"StemSnap{way}") or (standard,), standard

        def zones(name, others):
            """The first of the zones and all of the others are at the bottom."""
            pairs, below = ([*zip(v[::2], v[1::2], strict=False)] for v in (listed(name), listed(others)))
            ways = [(*pair, not number) for number, pair in enumerate(pairs)] + [(*pair, True) for pair in below]
            return tuple(zone for zone in ways if zone[0] <= zone[1])

        usual = ZoneRules()
        return cls(
            widths("V"),
            widths("H"),
            ZoneRules(
                zones("BlueValues", "OtherBlues"),
                zones("FamilyBlues", "FamilyOtherBlues"),
                number("BlueScale", usual.scale),
                number("BlueShift", usual.shift),
                number("BlueFuzz", usual.fuzz),
            ),
        )


def _fixed(value) -> int:
    return floor(Fraction(value) * ONE + Fraction(1, 2))


@lru_cache(maxsize=64)
def _ways(font: FontHints, across: int, down: int, kind) -> tuple:
    """For upright stems and for level ones, how they move at a scale: an axis, the usual widths and the zones."""
    upright, level = Axis(across, *kind[0]), Axis(down, *kind[1])
    widths, heights = font.upright, font.level
    if level.emf_plus:
        widths, heights = _with_standard(widths, heights[1]), _with_standard(heights, font.upright[1])
    return (
        (upright, UsualWidths(*widths, upright), None),
        (
            level,
            UsualWidths(*heights, level),
            Zones(font.zones, level, level.place(heights[1] or min(heights[0], default=0))),
        ),
    )


def _with_standard(widths, other):
    """The listed and the standard width of stems as GDI+ has them, where a missing one is that of the ``other``
    direction, or the least one listed."""
    listed, standard = widths
    standard = standard or other or min(listed, default=0)
    return listed or ((standard,) if standard else ()), standard


class _Hints(OutlineExtractor):
    """Draws a PostScript outline and tells the pen which stems hold for each part of it."""

    def reset(self):
        super().reset()
        self._level, self._upright, self._groups, self._held = [], [], ((), ()), None

    def _count(self, stems):
        before = self.hintCount
        values = self.operandStack[-2 * (len(self.operandStack) // 2) :] if self.operandStack else []
        self.countHints()
        end = 0
        for start, width in zip(values[::2], values[1::2], strict=True):
            low = end + start
            end = low + width
            stems.append((before, low, end))
            before += 1
        self._hold(None)

    def _named(self, mask):
        """The stems, lying and standing, that a mask names; None names all."""
        return tuple(
            tuple(
                (low, high)
                for number, low, high in stems
                if mask is None or number // 8 < len(mask) and mask[number // 8] & 0x80 >> number % 8
            )
            for stems in (self._level, self._upright)
        )

    def _hold(self, mask):
        self._held = mask
        self.pen.stems = Stems(*self._named(mask), *self._groups)

    def op_hstem(self, index):
        self._count(self._level)

    def op_vstem(self, index):
        self._count(self._upright)

    def op_hstemhm(self, index):
        self.pen.masked = True
        self._count(self._level)

    def op_vstemhm(self, index):
        self.pen.masked = True
        self._count(self._upright)

    def _mask(self, index):
        self.pen.masked = True
        if not self.hintMaskBytes:
            self._count(self._upright)
        return super().op_hintmask(index)

    def op_hintmask(self, index):
        mask, index = self._mask(index)
        self._hold(mask)
        return mask, index

    def op_cntrmask(self, index):
        mask, index = self._mask(index)
        self._groups = self._named(mask)
        self._hold(self._held)
        return mask, index


class _Points:
    """A pen that has the points of an outline, each with its stems, and whether masks choose among those."""

    def __init__(self, draw):
        self._draw, self._nested, self._moved, self._own = draw, False, (0, 0), None
        self.points, self.stems, self.masked = [], Stems(), False

    def curveTo(self, *points):
        right, up = self._moved
        self.points += (((x + right, y + up), self.stems) for x, y in points)

    moveTo = lineTo = curveTo

    def closePath(self):
        pass

    def addComponent(self, name, transform):
        """A letter or an accent that the end of a charstring adds, with stems of its own."""
        if self._nested:
            return
        self._nested, self._moved = True, transform[4:]
        start, self.stems = len(self.points), Stems()
        self._draw(name, self)
        right, up = self._moved
        if self._own is None:
            self._own = start
        added = [
            (point, Stems(*(_shifted(some, by) for some, by in zip(stems, (up, right, up, right), strict=True))))
            for point, stems in self.points[start:]
        ]
        del self.points[start:]
        self.points[self._own : self._own] = added  # FreeType draws the accent, which comes last, first.
        self._nested, self._moved = False, (0, 0)


def _shifted(stems, by):
    return tuple((low + by, high + by) for low, high in stems)


def _held(way, stems, group, shift, spread, scale):
    """What moves the coordinates of points along one axis while a glyph's stems hold, to units at a ``scale``."""
    axis, widths, zones = way
    locks, three = Locks(axis, widths, zones), []
    for low, high in stems:
        stem = _fixed(low) - shift, _fixed(high) - _fixed(low)
        if (low, high) not in group or axis.shortest:
            locks.add(*stem)
            continue
        three.append(stem)
        if len(three) == 3:
            locks.add_three(three)
            three = []
    # Of two upright ones that are left Windows forgets the second.
    for stem in three if zones else three[:1]:
        locks.add(*stem)
    if spread:
        locks.spread()
    return locks.lines(scale)


class StemHints:
    """The stems of the glyphs of a font with PostScript outlines, which are read when a glyph is drawn."""

    def __init__(self, outlines: OpenedOutlines, units_per_em: int):
        self._outlines, self._units_per_em = outlines, units_per_em

    def _drawn(self, index):
        """The points of a glyph with their stems, whether masks choose among those, and what the font says of them."""
        with self._outlines.lock:
            names, glyphs, _ = self._outlines.read()

            def draw(name, pen):
                outline = glyphs.charStrings[name]
                outline.outlineExtractor = _Hints
                outline.draw(pen, glyphs.blender)
                return outline.private

            pen = _Points(draw)
            private = draw(names[index], pen)
            return pen.points, pen.masked, FontHints.read(private)

    def fitted(
        self,
        index,
        outline,
        across,
        down,
        *,
        smoothed,
        corner=(0, 0),
        level=True,
        upright=True,
        leaning=False,
        emf_plus=False,
        large_bold=False,
    ) -> PlainOutline:
        """The ``outline`` of a glyph in font units, its stems moved to where they belong at ``across`` and ``down``
        pixels a unit. One without hints, or with ones that cannot be read, is as it was.

        ``corner`` is the point of a glyph on its side that lies where the glyph starts. Without ``level`` or
        ``upright`` stems, those stay. Points of ``leaning`` letters go to whole 16.16 units, before the slant. In GDI+'s
        text, a unit takes ``across`` samples, and ``large_bold`` letters are
        those that it emboldens by a way of their own.
        """
        try:
            with reading_font():
                drawn, masked, font = self._drawn(index)
        except FormatError:
            return outline
        samples = GRAY_SAMPLES if smoothed else 1
        sideways = 1 if emf_plus else samples
        # GDI+ rounds the size of a sample, and GDI that of a pixel.
        scales = (
            (_fixed(across), _fixed(down * samples))
            if emf_plus
            else (_fixed(across) * sideways, _fixed(down) * samples)
        )
        if not all(scales):
            return outline
        # Lines of samples in an em. GDI goes by the larger number, and GDI+ by the smaller.
        lines = (min if emf_plus else max)(scales) * self._units_per_em
        if lines < LEAST_LINES:
            return outline
        spread = SPREAD_LINES[0] < lines <= SPREAD_LINES[1] and not masked
        ways = _ways(font, *scales, tuple((count, emf_plus, smoothed, large_bold) for count in (sideways, samples)))
        shifts = tuple(map(_fixed, corner))
        if leaning:
            scales = ONE, ONE
        held = {}

        def moved(point, stems):
            lines = held.get(stems)
            if lines is None:
                lines = held[stems] = (
                    _held(ways[0], stems.upright, stems.upright_group, shifts[0], spread, scales[0])
                    if upright
                    else None,
                    _held(ways[1], stems.level, stems.level_group, shifts[1], spread, scales[1]) if level else None,
                )
            return tuple(
                Fraction(line(_fixed(value) - shift), scale) + Fraction(shift, ONE) if line else value
                for value, line, scale, shift in zip(point, lines, scales, shifts, strict=True)
            )

        return _matched(outline, drawn, moved)


def _matched(outline, drawn, moved) -> PlainOutline:
    """An outline whose points went to where ``moved`` says for each of them and its stems, which ``drawn`` lists.

    FreeType leaves out the points of lines without a length, and parts of units.
    """

    def same(place, x, y):
        (u, v), _ = drawn[place]
        return abs(u - x) < 1 and abs(v - y) < 1

    points, tags, ends, at, begin = [], [], [], 0, 0
    for end in outline.contours:
        first = len(points)
        for number in range(begin, end + 1):
            x, y = outline.points[number]
            at = next((place + 1 for place in range(at, len(drawn)) if same(place, x, y)), None)
            if at is None:
                return outline  # Not the outline that the hints were written for, as with a matrix of the font's own.
            points.append(moved((x, y), drawn[at - 1][1]))
            tags.append(outline.tags[number])
        # A contour ends where it begins, but by then other stems may hold, which move that point elsewhere.
        stems = None
        while begin <= end and at < len(drawn) and same(at, *outline.points[begin]):
            stems, at = drawn[at][1], at + 1
        if stems is not None and (last := moved(outline.points[begin], stems)) != points[first]:
            points.append(last)
            tags.append(1)
        ends.append(len(points) - 1)
        begin = end + 1
    return PlainOutline(points, tags, ends)
