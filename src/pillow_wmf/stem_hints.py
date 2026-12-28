"""The hints of PostScript outlines: which stems a glyph names, and its outline with those stems where Windows has them.

The terms are those of Adobe's Technical Note #5177 and of its book on Type 1 fonts. ``stem_locks`` says where the
stems go.
"""

from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from math import ceil, floor
from typing import NamedTuple

from .binary import FormatError
from .font_scaler import LEAST_LINES
from .font_tables import OpenedOutlines, OutlineExtractor, reading_font
from .postscript_outline import PlainOutline
from .smoothing import GRAY_SAMPLES
from .stem_groups import Counters, Hold, Line, placed
from .stem_locks import HALF, ONE, Axis, Locks, UsualWidths, ZoneRules, Zones, times

# Letters of fewer lines of samples have no hints. Up to so many more, stems that are close are spread.
SPREAD_LINES = 6.5, 17.5
# In hundredths of a pixel, how deep a pair of curves is at most that is drawn straight, where they don't say.
FLEX_DEPTH = 50
# The middle of such a pair stays where it is unless it is more units than this away.
FLEX_MOVES = Fraction(0x42, ONE)
# The box of a font counts as larger by no more than this.
MOST_SPARE = 31 * ONE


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
    letters to, in 65536ths of a unit. Then whether it says that its letters are Chinese, Japanese or Korean, whose stems
    are placed ``together``, the part by which those may get wider for that, and the ``box`` that all letters lie in."""

    upright: tuple = ((), 0)
    level: tuple = ((), 0)
    zones: ZoneRules = ZoneRules()
    together: bool = False
    spare: int = 0xF5C
    box: tuple = (0, 0, 0, 0)

    @classmethod
    def read(cls, private, box=(0, 0, 0, 0)) -> "FontHints":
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
            number("LanguageGroup", 0) == ONE,
            number("ExpansionFactor", cls.spare),
            tuple(map(_fixed, box)) if len(box) == 4 and all(map(usable, box)) else cls.box,
        )

    def bounds(self, units_per_em) -> tuple:
        """Where stems may go: the lower left and the upper right corner of the box and a little more, in 65536ths of a
        unit."""
        left, low, right, high = self.box
        if not any(self.box):
            right = high = units_per_em * 5 * ONE // 2
            left = low = -right
        more, higher = (min(times(size, self.spare) + HALF & -ONE, MOST_SPARE) for size in (right - left, high - low))
        return (left - more, low - higher), (right + more, high + higher)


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
        self.pen.hold()
        return mask, index

    def op_flex(self, index):
        self.pen.flex = self.operandStack[-1]
        super().op_flex(index)

    def op_hflex(self, index):
        self.pen.flex = FLEX_DEPTH
        super().op_hflex(index)

    def op_hflex1(self, index):
        self.pen.flex = FLEX_DEPTH
        super().op_hflex1(index)

    def op_flex1(self, index):
        self.pen.flex = FLEX_DEPTH
        super().op_flex1(index)

    def op_cntrmask(self, index):
        mask, index = self._mask(index)
        self._groups = self._named(mask)
        self._hold(self._held)
        self.pen.count(*self._groups)
        return mask, index


class _Points:
    """A pen that has the points of an outline, each with its stems, and whether masks choose among those. Its ``path`` is
    its lines and the stems that hold for them, and those that counter masks name.

    The first of the six points of two shallow curves has their ``flex`` as well: how deep they are at most that they
    are drawn straight, in hundredths of a pixel. Other points have None."""

    def __init__(self, draw):
        self._draw, self._nested, self._moved, self._own = draw, False, (0, 0), None
        self.points, self.stems, self.masked = [], Stems(), False
        self.path, self._holding, self._at = [], False, (0, 0)
        self.flex = None

    def _add(self, *points, flex=None):
        right, up = self._moved
        for x, y in points:
            self.points.append(((x + right, y + up), self.stems, flex))
            flex = None
        self._at = points[-1]

    def _line(self, start, end):
        right, up = self._moved
        self.path.append(Line((start[0] + right, start[1] + up), (end[0] + right, end[1] + up)))

    def moveTo(self, point):
        if not self._holding:
            self.hold()
        self._add(point)

    def lineTo(self, point):
        self._line(self._at, point)
        self._add(point)

    def curveTo(self, first, second, point):
        self._line(self._at, first)
        self._line(second, point)
        self._add(first, second, point, flex=self.flex)
        self.flex = None

    def closePath(self):
        pass

    def hold(self):
        """The stems hold from here on."""
        self._holding = True
        self.path.append(Hold(*self._here(self.stems.level, self.stems.upright)))

    def count(self, level, upright):
        """A counter mask names stems."""
        self.path.append(Counters(*self._here(level, upright)))

    def _here(self, level, upright):
        right, up = self._moved
        return _shifted(level, up), _shifted(upright, right)

    def addComponent(self, name, transform):
        """A letter or an accent that the end of a charstring adds, with stems of its own."""
        if self._nested:
            return
        self._nested, self._moved = True, transform[4:]
        start, self.stems, self._holding = len(self.points), Stems(), False
        self._draw(name, self)
        right, up = self._moved
        if self._own is None:
            self._own = start
        added = [
            (point, Stems(*(_shifted(some, by) for some, by in zip(stems, (up, right, up, right), strict=True))), flex)
            for point, stems, flex in self.points[start:]
        ]
        del self.points[start:]
        self.points[self._own : self._own] = added  # FreeType draws the accent, which comes last, first.
        self._nested, self._moved = False, (0, 0)


def _shifted(stems, by):
    return tuple((low + by, high + by) for low, high in stems)


def _hints(stems, shift):
    """Stems as (start, width) in 65536ths of a unit."""
    return tuple((_fixed(low) - shift, _fixed(high) - _fixed(low)) for low, high in stems)


def _placed(path, ways, shifts, font, bounds, level, upright):
    """The stems of a letter placed together, as locks across and along by what holds; None where each goes its own way.

    ``bounds`` are the corners that ``FontHints.bounds`` has, in places. Those along an axis without hints are left out.
    """
    if ways[1][0].shortest:
        return None
    across, along = shifts
    parts = []
    for part in path:
        if isinstance(part, Line):
            parts.append(Line(*((_fixed(x) - across, _fixed(y) - along) for x, y in part)))
        else:
            # Windows forgets the stems that counter masks name when it moves the glyph to where it starts.
            right, up = (0, 0) if isinstance(part, Counters) else shifts
            stems = _hints(part.level, up) if level else (), _hints(part.upright, right) if upright else ()
            parts.append(type(part)(*stems))
    return placed(parts, ways, font.spare, tuple(zip(*bounds, strict=True)))


def _held(way, stems, group, shift, spread, scale):
    """What moves the coordinates of points along one axis while a glyph's stems hold, to units at a ``scale``."""
    axis, widths, zones = way
    locks, three = Locks(axis, widths, zones), []
    for (low, high), stem in zip(stems, _hints(stems, shift), strict=True):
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
        """A pen that drew a glyph, and what the font says of its stems."""
        with self._outlines.lock:
            names, glyphs, _ = self._outlines.read()

            def draw(name, pen):
                outline = glyphs.charStrings[name]
                outline.outlineExtractor = _Hints
                outline.draw(pen, glyphs.blender)
                return outline.private

            pen = _Points(draw)
            return pen, FontHints.read(draw(names[index], pen), self._outlines.box())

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
        lines,
        upright=True,
        leaning=False,
        slope=0,
        emf_plus=False,
        large_bold=False,
        on_side=False,
    ) -> PlainOutline:
        """The ``outline`` of a glyph in font units, its stems moved to where they belong at ``across`` and ``down``
        pixels a unit. One without hints, or with ones that cannot be read, is as it was.

        ``lines`` are the samples that an em takes: see ``lines_per_em``.
        ``corner`` is the point of a glyph on its side that lies where the glyph starts. Without ``level`` or
        ``upright`` stems, those stay. Points of ``leaning`` letters go to whole 16.16 units, before the slant, which is
        ``slope`` pixels across for each unit up. In GDI+'s
        text, ``across`` and ``down`` are samples, ``large_bold`` letters are those that it emboldens by a way of their
        own, and those ``on_side`` have their level stems across the pixels.
        """
        try:
            with reading_font():
                pen, font = self._drawn(index)
        except FormatError:
            return outline
        samples = GRAY_SAMPLES if smoothed else 1
        # GDI+ rounds the size of a sample, and GDI that of a pixel. GDI+ doesn't count the samples across.
        counts = (1, samples) if emf_plus else (samples, samples)
        scales = tuple(_fixed(scale) * (1 if emf_plus else samples) for scale in (across, down))
        if not all(scales):
            return outline
        if lines < LEAST_LINES:
            return outline
        spread = SPREAD_LINES[0] < lines <= SPREAD_LINES[1] and not pen.masked
        ways = _ways(
            font,
            *scales,
            tuple((count, emf_plus, smoothed, large_bold) for count in (counts[::-1] if on_side else counts)),
        )
        shifts = tuple(map(_fixed, corner))
        together = None
        if font.together:
            (across_way, *_), (along_way, *_) = ways
            lean = _fixed(slope) * samples
            # Of the box of a font that leans Windows takes two corners, so that it is narrow in letters that lean left.
            # It doesn't move the box with a glyph on its side, whose stems can lose a pixel at an end by that.
            bounds = tuple(
                (across_way.place(x) + times(y, lean), along_way.place(y)) for x, y in font.bounds(self._units_per_em)
            )
            together = _placed(pen.path, ways, shifts, font, bounds, level, upright)
        if leaning:
            scales = ONE, ONE
        held = {}

        def lines_of(stems):
            if together:
                hold = Hold(
                    _hints(stems.level, shifts[1]) if level else (), _hints(stems.upright, shifts[0]) if upright else ()
                )
                if locks := together.get(hold):
                    return tuple(
                        lock.lines(scale) if moves else None
                        for lock, scale, moves in zip(locks, scales, (upright, level), strict=True)
                    )
            groups = ((), ()) if font.together else (stems.upright_group, stems.level_group)
            return (
                _held(ways[0], stems.upright, groups[0], shifts[0], spread, scales[0]) if upright else None,
                _held(ways[1], stems.level, groups[1], shifts[1], spread, scales[1]) if level else None,
            )

        def moved(point, stems):
            lines = held.get(stems)
            if lines is None:
                lines = held[stems] = lines_of(stems)
            return tuple(
                Fraction(line(_fixed(value) - shift), scale) + Fraction(shift, ONE) if line else value
                for value, line, scale, shift in zip(point, lines, scales, shifts, strict=True)
            )

        def flexed(place):
            pixels = None if leaning else tuple(Fraction(axis.scale, ONE) for axis, *_ in ways)
            return _flexed(pen.points[place - 1 : place + 6], moved, pixels)

        return _matched(outline, pen.points, moved, flexed)


def _flexed(drawn, moved, pixels):
    """Where the six points of two shallow curves go, the seams of a hollow serif or stem, by the point before them and
    them; None for the first five where they are drawn as a line.

    ``pixels`` are those a unit, or samples, across and up; None in letters that lean, whose curves stay as deep as they
    are.
    """
    (start, *_), (_, stems, depth), *_ = drawn
    points = [point for point, *_ in drawn[1:]]
    middle, end = points[2], points[5]
    # The point beside the middle that is as high as the curves start.
    level = abs(end[0] - start[0]) >= abs(end[1] - start[1])
    flat = (middle[0], start[1]) if level else (start[0], middle[1])
    places = [list(moved(point, stems)) for point in points]
    to, last = moved(flat, stems), places[5]
    way = int(abs(to[0] - places[2][0]) < abs(to[1] - places[2][1]))
    if pixels and places[2][way] != last[way]:
        pixel, half = pixels[way], Fraction(1, 2)
        deep = floor(middle[way] - flat[way] + half) * pixel
        if abs(deep) < Fraction(abs(depth), 100):
            part = abs((to[way] - last[way]) / (places[2][way] - last[way]))
            for place in (places[0], places[1], places[3], places[4]):
                place[way] = (place[way] - last[way]) * part + last[way]
            places[2] = [*to]
        gap = places[2][way] - to[way]
        if abs(gap) > FLEX_MOVES:
            by = floor(gap + half) * pixel
            # Whole pixels away, and as far from a line between pixels as the start is, but on its other side.
            at = to[way] * pixel - half + (floor(by + half) or (1 if by >= 0 else -1))
            by = (floor(at) + ceil(at) - at + half) / pixel - places[2][way]
            for place in places[1:4]:
                place[way] += by
    straight = places[2][0] == last[0] or places[2][1] == last[1]
    return [None] * 5 + [tuple(last)] if straight else [tuple(place) for place in places]


def _matched(outline, drawn, moved, flexed) -> PlainOutline:
    """An outline whose points went to where ``moved`` says for each of them and its stems, which ``drawn`` lists, and
    ``flexed`` for those of two shallow curves from a place on.

    FreeType leaves out the points of lines without a length, and parts of units.
    """

    def same(place, x, y):
        (u, v), *_ = drawn[place]
        return abs(u - x) < 1 and abs(v - y) < 1

    points, tags, ends, at, begin = [], [], [], 0, 0
    for end in outline.contours:
        first, bent = len(points), []
        for number in range(begin, end + 1):
            x, y = outline.points[number]
            at = next((place + 1 for place in range(at, len(drawn)) if same(place, x, y)), None)
            if at is None:
                return outline  # Not the outline that the hints were written for, as with a matrix of the font's own.
            if drawn[at - 1][2] is not None:
                bent = flexed(at - 1)
            point = bent.pop(0) if bent else moved((x, y), drawn[at - 1][1])
            if point is not None:
                points.append(point)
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
