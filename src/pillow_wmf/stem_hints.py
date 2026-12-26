"""Where GDI's driver for PostScript outlines moves the stems that a glyph's hints name.

A stem gets a whole number of pixels, as near its own place as they come, and the
outline between two stems is stretched. All of it was measured on pictures of
bars from Windows. The terms are those of Adobe's Technical Note #5177 and of
its book on Type 1 fonts.
"""

from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import combinations, pairwise
from math import ceil, floor, inf
from typing import NamedTuple

from .binary import FormatError
from .font_scaler import fix
from .font_tables import OpenedOutlines, OutlineExtractor, reading_font
from .postscript_outline import PlainOutline
from .smoothing import GRAY_SAMPLES

# The widths of hints for a single edge: the lower of something, or the upper.
LOWER_EDGE, UPPER_EDGE = -21, -20
# From this far up or to the right, smoothing keeps the far edge of a stem sharp and not the near one.
FAR = 200
# Where stems are moved, points lie on parts of a pixel.
STEPS = 1024
# Stems that are wider or narrower than a usual width by less than these parts of a pixel are drawn as wide. With
# smoothing, they are parts of a sample. All 1,810 stems measured in Windows' pictures agree with these numbers; those
# for narrower ones may be up to 0.002 off.
WIDER, NARROWER, NARROWER_SMOOTHED = Fraction(27, 40), Fraction(71, 200), Fraction(169, 500)
# Between two usual widths that are both near enough, it is the narrower up to this share of the way to the other.
NARROW_SHARE = Fraction(2, 3)
# A standard stem thinner than a pixel is drawn as wide as one, and tops that go to a zone of the font's family rise by
# half of the difference, but by no more than this.
MOST_RAISED = Fraction(3, 8)
# In level EMF+ text tops rise in every font, by what the least usual width lacks, but by no more than this.
MOST_RAISED_LEVEL = Fraction(7, 20)
# Edges of two stems that overlap are close where less than this share of the wider stem is between them. In Windows'
# pictures 1/9 is close and 2/9 isn't.
CLOSE = Fraction(1, 6)
# As many stems as a Type 2 glyph may have. Those of a damaged font with more are not compared with each other.
MOST_STEMS = 96
# So many parts to a pixel; see ``_beyond``.
WHOLE = 16
# With smoothing, flat and round letters are as high up to a scale larger by this many pixels a unit. From there an
# overshoot shows from this part of a pixel on; without smoothing, from the least.
LATER, SHOWN = Fraction(1, 800), Fraction(3, 8)
# A stem is thinner than its whole pixels, or samples, by this part of one at least and at most, so that its curves don't
# reach the next.
SPARE, MOST_SPARE = Fraction(1, 8), Fraction(5, 16)
# The same for level stems of EMF+ text that isn't gray, and how far their edge in a zone is from the edge of the pixel.
LEVEL_SPARE, MOST_LEVEL_SPARE, OUTER_SPARE = Fraction(1, 16), Fraction(3, 8), Fraction(1, 64)


class Stems(NamedTuple):
    """The stems that hold for a point, as pairs of edges in font units: those that lie, and those that stand. Then the
    groups of either that are to stay evenly spaced."""

    level: tuple = ()
    upright: tuple = ()
    level_groups: tuple = ()
    upright_groups: tuple = ()


@dataclass(frozen=True)
class Zones:
    """The heights that a font aligns the tops and the bottoms of its glyphs to, and the usual widths of its stems."""

    bottoms: tuple = ()
    tops: tuple = ()
    level_widths: tuple = ()
    upright_widths: tuple = ()
    scale: float = 0.039625
    shift: float = 7
    fuzz: float = 1
    family_bottoms: tuple = ()
    family_tops: tuple = ()
    emf_plus: bool = False
    centred: bool = True

    @classmethod
    def read(cls, private) -> "Zones":
        """Those of a private dictionary; in a variable font, of the default instance."""

        def number(name, usual):
            value = getattr(private, name, None)
            value = value[0] if isinstance(value, list) and value else value
            return value if usable(value) else usual

        def usable(value):
            return isinstance(value, int | float) and abs(value) < 0x8000

        def listed(name):
            values = getattr(private, name, None) or ()
            values = [value[0] if isinstance(value, list) and value else value for value in values]
            return values if all(map(usable, values)) else []

        def widths(way):
            usual = number(f"Std{way}W", 0)
            return tuple(width for width in (usual, *listed(f"StemSnap{way}")) if width > 0)

        def pairs(name):
            values = listed(name)
            return tuple(pair for pair in zip(values[::2], values[1::2], strict=False) if pair[0] <= pair[1])

        blues, family = pairs("BlueValues"), pairs("FamilyBlues")
        return cls(
            blues[:1] + pairs("OtherBlues"),
            blues[1:],
            widths("H"),
            widths("V"),
            number("BlueScale", cls.scale),
            number("BlueShift", cls.shift),
            number("BlueFuzz", cls.fuzz),
            family[:1] + pairs("FamilyOtherBlues"),
            family[1:],
        )

    @property
    def _level(self):
        """The scale up to which flat and round letters are as high: no zone is higher than a pixel then."""
        highest = max((high - low for low, high in self.bottoms + self.tops), default=0)
        level = min(Fraction(self.scale), 1 / Fraction(highest)) if highest else Fraction(self.scale)
        return Fraction(_nearest(level * 0x10000), 0x10000)

    def _shared(self, zone, scale, *, top, smoothed):
        """The zone of the font's family in place of one of its own that is near it, so that all its styles have
        letters of one height. With smoothing, near is less than a sample away and not a pixel."""
        line = 0 if top else 1
        family = min(
            self.family_tops if top else self.family_bottoms,
            key=lambda other: abs(other[line] - zone[line]),
            default=zone,
        )
        near = Fraction(1, GRAY_SAMPLES if smoothed else 1)
        return family if abs(family[line] - zone[line]) * scale < near else zone

    def _raised(self, zone, scale):
        """The part of a pixel that the tops of thin letters are higher by in a zone."""
        if not self.emf_plus and zone not in self.family_tops:
            return 0
        widths = self.level_widths or (0,)
        width, most = (min(widths), MOST_RAISED_LEVEL) if self.emf_plus else (widths[0], MOST_RAISED)
        return min(max(0, (1 - width * scale) / 2), most)

    def aligned(self, edge, scale, *, top, smoothed):
        """The whole pixel that an edge goes to at ``scale`` pixels a unit; None for one outside of the zones."""
        # In EMF+ text smoothed letters are as high as unsmoothed ones.
        smoothed = smoothed and not self.emf_plus
        for low, high in self.tops if top else self.bottoms:
            if not low - self.fuzz <= edge <= high + self.fuzz:
                continue
            level = self._level
            shared = self._shared((low, high), scale, top=top, smoothed=smoothed)
            if scale <= level + LATER if smoothed else scale < level:
                return _nearest(shared[1] * scale + (self._raised(shared, scale) if top else 0))
            flat, beyond = (shared[0], edge - low) if top else (shared[1], high - edge)
            base, further = _nearest(flat * scale), _nearest(beyond * scale)
            if beyond >= self.shift:
                # The first pixels of high overshoots come early, but those as high as a zone have to fill them.
                early = (1 - SHOWN if smoothed else 1) - beyond * level
                further = floor(beyond * scale + max(early, 0))
            return base + further if top else base - further
        return None


def _nearest(value) -> int:
    return floor(value + Fraction(1, 2))


def _used_widths(widths, scale, parts=1, narrower=NARROWER):
    """Those of a font's usual widths, the standard one first, that stems are compared with at a scale, in ``parts`` of
    a pixel.

    They are the standard width, the least and the greatest, and then between any two of them the one farthest from
    being near either, until all others are near one of them. A standard width of one pixel stands alone.
    """
    if not widths:
        return ()
    standard, listed = widths[0], sorted(set(widths))
    used = [standard]
    if _nearest(standard * scale) <= 1:
        return used
    scale *= parts
    if (standard - listed[0]) * scale >= narrower:
        used.insert(0, listed[0])
    if (listed[-1] - standard) * scale >= WIDER:
        used.append(listed[-1])
    place = 1
    while place < len(used):
        low, high = used[place - 1], used[place]
        between = [w for w in listed if (w - low) * scale >= WIDER and (high - w) * scale >= narrower]
        if between:
            used.insert(place, max(between, key=lambda w: min((w - low) / WIDER, (high - w) / narrower)))
        else:
            place += 1
    return used


class StemGrid:
    """Where the points of an outline go along one axis: ``scale`` is in 16.16 pixels a font unit, and a pixel begins
    at the coordinate ``origin``. ``touched`` is for letters that paint every pixel they touch."""

    def __init__(self, stems, scale, zones, widths, groups, smoothed, origin=0, touched=False):
        self._scale, self._smoothed, self._touched = Fraction(scale, 0x10000), smoothed, touched
        # With smoothing, widths are compared in samples.
        self._parts, self._narrower = (GRAY_SAMPLES, NARROWER_SMOOTHED) if smoothed else (1, NARROWER)
        self._widths = _used_widths(widths, self._scale, self._parts, self._narrower)
        self._origin = origin
        self._stems = sorted(filter(None, (self._placed(low, high, zones) for low, high in stems)))
        for group in groups:
            self._space(sorted(group))
        self._separate()
        self._overlaps = [
            (stem, other)
            for stem, other in combinations(self._stems if len(self._stems) <= MOST_STEMS else (), 2)
            if stem[0] < other[0] < min(stem[1], other[1]) and other[1] - other[0] <= stem[1] - stem[0]
        ]

    def _nearest(self, place, parts=1):
        """The edge of a pixel, or of one of the ``parts`` of it, that is nearest to a place."""
        begin = self._origin * self._scale
        return Fraction(_nearest((place - begin) * parts), parts) + begin

    def _placed(self, low, high, zones):
        """A stem's edges in font units, and where they go."""
        scale, bottom, top = self._scale, None, None
        if high - low in (LOWER_EDGE, UPPER_EDGE):
            return self._lone(high, zones, top=False) if high - low == LOWER_EDGE else self._lone(low, zones, top=True)
        if high <= low:
            return None
        if zones is not None:
            bottom = zones.aligned(low, scale, top=False, smoothed=self._smoothed)
            top = zones.aligned(high, scale, top=True, smoothed=self._smoothed)
        width = self._usual(high - low) * scale
        pixels = _nearest(width)
        if not self._smoothed:
            pixels = max(1, pixels)
        far = low - self._origin >= FAR
        if bottom is not None:
            start = bottom
        elif top is not None:
            start = top - pixels
        else:
            # With smoothing, a stem of one pixel goes by its sharp edge.
            across = width if self._smoothed and pixels <= 1 and not far else pixels
            start = self._nearest(((low + high) * scale - across) / 2)
        end = start + pixels
        if self._touched:
            # It keeps its width, from the edge that is in a zone, or else in the middle of its pixels. An edge in a zone
            # is just beyond it and touches the next row, unless the stem fills its pixels.
            way = (bottom is None and top is not None) - (bottom is not None)
            beyond = Fraction(way, STEPS) if width <= pixels - SPARE else 0
            middle, half = Fraction(start + end + way * (pixels - width)) / 2, min(width, pixels - SPARE) / 2
            return low, high, middle - half + min(beyond, 0), middle + half + max(beyond, 0)
        whole = max(1, _nearest(width * self._parts))
        drawn = min(max(width, (whole - MOST_SPARE) / self._parts), (whole - SPARE) / self._parts)
        emf_plus = zones is not None and zones.emf_plus
        if not self._smoothed:
            middle = Fraction(start + end) / 2
            if emf_plus and not zones.centred:
                drawn = min(max(width, pixels - MOST_LEVEL_SPARE), pixels - LEVEL_SPARE)
                if bottom is not None:
                    middle = start + OUTER_SPARE + drawn / 2
                elif top is not None:
                    middle = end - OUTER_SPARE - drawn / 2
            return low, high, middle - drawn / 2, middle + drawn / 2
        if emf_plus:
            # GDI+ keeps the edge sharp that moves less.
            far = abs(high * scale - end) < abs(low * scale - start)
        # The edge that is kept sharp is that of the stem at its own width, in whose middle it lies.
        middle = end - width / 2 if bottom is None and (top is not None or far) else start + width / 2
        return low, high, middle - drawn / 2, middle + drawn / 2

    def _lone(self, edge, zones, *, top):
        """An edge without a stem goes to the nearest row of pixels, or of samples with smoothing."""
        place = zones and zones.aligned(edge, self._scale, top=top, smoothed=self._smoothed)
        if place is None:
            place = self._nearest(edge * self._scale, GRAY_SAMPLES if self._smoothed else 1)
        return edge, edge, Fraction(place), Fraction(place)

    def _usual(self, width):
        """The usual width that a stem is wider or narrower than by little enough, or its own."""
        below = max((usual for usual in self._widths if usual <= width), default=-inf)
        above = min((usual for usual in self._widths if usual > width), default=inf)
        scale = self._scale * self._parts
        wider = (width - below) * scale < WIDER
        narrower = (above - width) * scale < self._narrower
        if wider and narrower:
            return below if width - below <= (above - below) * NARROW_SHARE else above
        return below if wider else above if narrower else width

    def _space(self, group):
        """Three stems of one width that are evenly spaced stay so, a whole number of pixels apart as far as may be."""
        places = [i for i, stem in enumerate(self._stems) if stem[:2] in group]
        if len(places) != 3 or len(group) != 3:
            return
        stems = [self._stems[i] for i in places]
        lows, widths = [stem[0] for stem in stems], {stem[1] - stem[0] for stem in stems}
        if len(widths) != 1 or lows[1] - lows[0] != lows[2] - lows[1]:
            return
        apart, start, across = (lows[1] - lows[0]) * self._scale, stems[0][2], stems[0][3] - stems[0][2]
        step = Fraction(ceil(apart - Fraction(1, 2)))
        if self._smoothed:
            step = min(step, stems[1][2] - start, key=lambda step: abs(step - apart))
        for number, i in enumerate(places):
            begin = start + number * step
            self._stems[i] = (*self._stems[i][:2], begin, begin + across)

    def _separate(self):
        """A stem begins no lower than where the one before it ends, if that is so in the font."""
        for i, (before, stem) in enumerate(pairwise(self._stems), 1):
            if before[1] <= stem[0] and stem[2] < before[3] < stem[3]:
                self._stems[i] = (*stem[:2], before[3], stem[3])

    def __call__(self, value):
        """Where a coordinate goes, in font units still."""
        if not self._stems:
            return value
        return Fraction(floor(self._place(value) * STEPS), STEPS) / self._scale

    def _place(self, value):
        """Where a coordinate goes, in pixels. Close edges of two stems that overlap share a place if each stem alone
        would have its edge there and the later isn't wider."""
        for (low, high, start, end), (inner, until, inner_start, inner_end) in self._overlaps:
            close = (high - low) * CLOSE
            upper = min(high, until)
            starts = self._together(start, inner_start) and inner - low < close
            ends = self._together(end, inner_end) and 0 <= high - until < close
            if starts and low <= value <= inner:
                return start
            if ends and until <= value <= high:
                return end
            if (starts or ends) and inner < value < upper:
                begin = start if starts else self._placed_in_first(inner)
                stop = end if ends else self._placed_in_first(upper)
                return begin + (value - inner) * (stop - begin) / Fraction(upper - inner)
        return self._placed_in_first(value)

    def _together(self, edge, other):
        """Whether two edges are those of the same pixel, or sample."""
        return abs(edge - other) * self._parts < Fraction(1, 2)

    def _placed_in_first(self, value):
        """Where the first of the stems that has a coordinate takes it, or those nearest to it."""
        before = after = None
        for stem in self._stems:
            low, high, start, end = stem
            if low <= value < high:
                return start + (value - low) * (end - start) / Fraction(high - low)
            if high <= value and (before is None or high >= before[1]):
                before = stem
            elif low > value and after is None:
                after = stem
        if before is None or after is None:
            return self._beyond(value, before or after)
        (_, low, _, start), (high, _, end, _) = before, after
        return start + (value - low) * (end - start) / Fraction(high - low)

    def _beyond(self, value, stem):
        """Where a point goes that has stems on one side only, of which this is the nearest."""
        low, high, start, end = stem
        if low == high and not self._touched:
            # From an edge alone, points are whole parts of a pixel or sample away, and just below.
            parts = WHOLE * self._parts
            return start + Fraction(floor((value - low) * self._scale * parts), parts) - Fraction(1, 2 * STEPS)
        return end + (value - high) * self._scale if value >= high else start - (low - value) * self._scale


class _Hints(OutlineExtractor):
    """Draws a PostScript outline and tells the pen which stems hold for each part of it."""

    def reset(self):
        super().reset()
        self._level, self._upright, self._level_groups, self._upright_groups, self._held = [], [], (), (), None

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
        return (
            tuple(
                (low, high)
                for number, low, high in stems
                if mask is None or number // 8 < len(mask) and mask[number // 8] & 0x80 >> number % 8
            )
            for stems in (self._level, self._upright)
        )

    def _hold(self, mask):
        self._held = mask
        self.pen.stems = Stems(*self._named(mask), self._level_groups, self._upright_groups)

    def op_hstem(self, index):
        self._count(self._level)

    def op_vstem(self, index):
        self._count(self._upright)

    op_hstemhm, op_vstemhm = op_hstem, op_vstem

    def _mask(self, index):
        if not self.hintMaskBytes:
            self._count(self._upright)
        return super().op_hintmask(index)

    def op_hintmask(self, index):
        mask, index = self._mask(index)
        self._hold(mask)
        return mask, index

    def op_cntrmask(self, index):
        mask, index = self._mask(index)
        level, upright = self._named(mask)
        self._level_groups += (level,) * bool(level)
        self._upright_groups += (upright,) * bool(upright)
        self._hold(self._held)
        return mask, index


class _Points:
    """A pen that has the points of an outline, each with its stems."""

    def __init__(self, draw):
        self._draw, self._nested, self._moved, self._own = draw, False, (0, 0), None
        self.points, self.stems = [], Stems()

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
            (
                point,
                Stems(
                    _shifted(stems.level, up),
                    _shifted(stems.upright, right),
                    tuple(_shifted(group, up) for group in stems.level_groups),
                    tuple(_shifted(group, right) for group in stems.upright_groups),
                ),
            )
            for point, stems in self.points[start:]
        ]
        del self.points[start:]
        self.points[self._own : self._own] = added  # FreeType draws the accent, which comes last, first.
        self._nested, self._moved = False, (0, 0)


def _shifted(stems, by):
    return tuple((low + by, high + by) for low, high in stems)


class StemHints:
    """The stems of the glyphs of a font with PostScript outlines, which are read when a glyph is drawn."""

    def __init__(self, outlines: OpenedOutlines):
        self._outlines = outlines

    def _drawn(self, index):
        """The points of a glyph with their stems, and the font's zones for it."""
        with self._outlines.lock:
            names, glyphs, _ = self._outlines.read()

            def draw(name, pen):
                outline = glyphs.charStrings[name]
                outline.outlineExtractor = _Hints
                outline.draw(pen, glyphs.blender)
                return outline.private

            pen = _Points(draw)
            private = draw(names[index], pen)
            return pen.points, Zones.read(private)

    def fitted(
        self, index, outline, across, down, *, smoothed, corner=None, emf_plus=False, touched=False, centred=True
    ):
        """The ``outline`` of a glyph in font units, its stems moved to where they belong at ``across`` and ``down``
        pixels a unit. One without hints, or with ones that cannot be read, is as it was. ``corner`` is the point of a
        glyph on its side that lies where the glyph starts. ``emf_plus`` is for its level text, whose units are samples
        ``across``, and ``touched`` as in ``StemGrid``. Unless ``centred``, its stems lie against an edge in a zone."""
        try:
            with reading_font():
                drawn, zones = self._drawn(index)
        except FormatError:
            return outline
        across, down = (scale * 0x10000 if emf_plus else fix(scale) for scale in (across, down))
        if not across or not down:
            return outline
        zones = replace(zones, emf_plus=emf_plus, centred=centred)
        grids, held, grid, at, points = {}, None, None, 0, []
        for x, y in outline.points:
            # FreeType leaves out the points of lines without a length, and parts of units.
            for place in range(at, len(drawn)):
                (u, v), stems = drawn[place]
                if abs(u - x) < 1 and abs(v - y) < 1:
                    at = place + 1
                    break
            else:
                return outline  # Not the outline that the hints were written for, as with a matrix of the font's own.
            if stems is not held:
                held = stems
                if held not in grids:
                    grids[held] = self._grids(held, zones, across, down, smoothed, corner, touched)
                grid = grids[held]
            points.append((grid[0](x), grid[1](y)))
        return PlainOutline(points, outline.tags, outline.contours)

    @staticmethod
    def _grids(stems, zones, across, down, smoothed, corner, touched):
        """Where points go across and up while these stems hold."""
        right, up = corner or (0, 0)
        heights = None if corner else zones  # Glyphs on their side are not aligned with each other.
        softened = smoothed and not zones.emf_plus
        return (
            StemGrid(stems.upright, across, None, zones.upright_widths, stems.upright_groups, softened, right, touched),
            StemGrid(stems.level, down, heights, zones.level_widths, stems.level_groups, smoothed, up, touched),
        )
