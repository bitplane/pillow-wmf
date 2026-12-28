"""Where Windows takes the stems of a Chinese, Japanese or Korean letter with a PostScript outline: together.

Such letters have many stems, and one that went to a pixel on its own would leave gaps of different widths between
them. So the gaps that the counter masks of a letter name share what the rounding takes and gives: those that lose most
of a pixel by it get a whole one, and gaps of nearly the same width go the same way. Every other stem then goes where it
fits among those that are there, when a hint first asks for it. GDI+ leaves a letter without such masks to the usual way
if it has many stems, or none beside another.

``stem_locks`` has the units and places, and what other letters do.
"""

from fractions import Fraction
from itertools import combinations, pairwise, takewhile
from typing import NamedTuple

from .stem_locks import HALF, LOWER_EDGE, ONE, THINNEST, UPPER_EDGE, Locks, nearest, over, times

# Edges this near to those of another hint are those of the same stem.
SAME = 2 * ONE
# Lines tell how long a stem is that are this long, lean no more, and lie this near to its edge.
LONG, LEAN, BESIDE = 15 * ONE, 2 * ONE, 3 * ONE
# GDI+ leaves letters of more stems and gaps than this to the usual way.
MOST_STEMS, MOST_GAPS = 12, 11
# Gaps are of one width that differ by no more than this many units, or places.
ALIKE_UNITS, ALIKE = 12, 0x999A
# So many gaps in a row are placed.
MOST_NAMED = 300
FARTHEST = 1 << 40


class NoWay(Exception):
    """The stems of a letter can't be placed together, and each goes its own way."""


class Hold(NamedTuple):
    """Stems that hold from here on, as (start, width) in 65536ths of a unit: those that lie and those that stand."""

    level: tuple
    upright: tuple


class Counters(NamedTuple):
    """Stems whose gaps a counter mask names, in the same way."""

    level: tuple
    upright: tuple


class Line(NamedTuple):
    """A straight line, or the start or the end of a curve, between two points in 65536ths of a unit."""

    start: tuple
    end: tuple


class _Stem:
    """A stem in units, where its edges would go, and the lines between pixels that they are given."""

    def __init__(self, low, high, side, kind=0):
        self.low, self.high = low, high
        # The width of a hint for a single edge, or 0.
        self.kind = kind
        low_own, high_own = side.axis.place(low), side.axis.place(high)
        self.own = high_own - low_own
        self.low_own = high_own if kind == UPPER_EDGE else low_own
        self.high_own = low_own if kind == LOWER_EDGE else high_own
        self.taken = self.own if kind else side.widths(high - low, self.own)
        self.low_to = self.high_to = self.half = 0
        self.settled, self.alone = False, True
        # The gap below it that a mask names.
        self.gap = None
        # How far along it lines were seen, and whether it holds for them.
        self.start, self.end, self.active = 16000 * ONE, -16000 * ONE, True

    def beside(self, other):
        """Whether there is a gap between it and another one, along half of the shorter one or more."""
        both = min(self.end, other.end) - max(self.start, other.start)
        apart = self.low > other.high or other.low > self.high
        return apart and both > 0 and min(self.end - self.start, other.end - other.start) <= 2 * both


class _Gap:
    """The white between two stems, and the size that it gets."""

    def __init__(self, above, below):
        self.above, self.below, self.own = above, below, above.low_own - below.high_own
        self.size = self.least = self.greatest = self.group = 0

    def after(self, other, upright):
        """Whether the ``other`` is rounded down before it, because it loses less by it."""
        if self.group != other.group:
            lost, other_lost = self.size & ONE - 1, other.size & ONE - 1
            vanishes, other_vanishes = HALF <= self.size < ONE, HALF <= other.size < ONE
            if vanishes != other_vanishes:
                return vanishes
            if lost != other_lost:
                return lost > other_lost
        # Of equal ones the right or the lower gap is the last.
        if upright:
            return self.below.high > other.below.high
        return self.below.high < other.below.high


def _halved(value):
    """Half of a number, rounded to 0."""
    return value + (value < 0) >> 1


def _smallest_first(items, after):
    """Sort by looking for the first one again and again, which matters for ties and where ``after`` isn't an order."""
    for place in range(len(items) - 1):
        chosen = place
        for other in range(place + 1, len(items)):
            if after(items[chosen], items[other]):
                chosen = other
        items[place], items[chosen] = items[chosen], items[place]


def _join(gaps, most):
    """Give gaps beside each other one size that differ by no more than ``most`` altogether, the most alike first.

    The ``group`` of a gap is the number of the last one of its size.
    """
    for number, gap in enumerate(gaps):
        gap.group, gap.size, gap.least, gap.greatest = number, gap.own, gap.own, gap.own
    alike = [(abs(gap.own - after.own), number) for number, (gap, after) in enumerate(pairwise(gaps), 1)]
    for _, number in sorted(alike):
        gap, before = gaps[number], gaps[number - 1]
        least, greatest = min(gap.least, before.least), max(gap.greatest, before.greatest)
        if greatest - least > most:
            continue
        first = number - 1
        while first and gaps[first - 1].group == number - 1:
            first -= 1
        for joined in gaps[first : gap.group + 1]:
            joined.group, joined.least, joined.greatest = gap.group, least, greatest
    for number, gap in enumerate(gaps):
        if gap.group > number or number and gaps[number - 1].group == number:
            gap.size = (gap.greatest >> 1) + (gap.least >> 1)


def _regroup(gaps):
    """Number the groups again after sorting."""
    first = 0
    while first < len(gaps):
        last = first
        while last + 1 < len(gaps) and gaps[last + 1].group == gaps[last].group:
            last += 1
        for gap in gaps[first : last + 1]:
            gap.group = last
        first = last + 1


class _Side:
    """The stems of a letter along one axis."""

    def __init__(self, way, upright, spare, bounds=(-FARTHEST, FARTHEST)):
        self.axis, self.widths, _ = way
        self.upright, self._spare, self._bounds = upright, spare, bounds
        self.stems = []
        self._locks = Locks(*way)

    def _found(self, low, high):
        return next((s for s in self.stems if abs(s.low - low) < SAME and abs(s.high - high) < SAME), None)

    def _edge(self, at):
        """An edge of a hint, or that of a stem near it."""
        return next((edge for s in self.stems for edge in (s.low, s.high) if abs(edge - at) < SAME), at)

    def _hint(self, start, width):
        start, end = self._edge(start), self._edge(start + width)
        return min(start, end), max(start, end)

    # How long they are.

    def enter(self, stems):
        """Count the stems that hold from here on. A single edge is no stem."""
        for stem in self.stems:
            stem.active = False
        for start, width in stems:
            if abs(width) < THINNEST or width in (LOWER_EDGE, UPPER_EDGE):
                continue
            low, high = self._hint(start, width)
            if stem := self._found(low, high):
                stem.active = True
            else:
                self.stems.append(_Stem(low, high, self))

    def see(self, start, end, lower):
        """A line between two points, the place along the axis first, that would run along the ``lower`` edge or the
        other one of a stem."""
        (near, begin), (to, finish) = start, end
        if abs(to - near) > LEAN or abs(finish - begin) < LONG:
            return
        near += to - near >> 1

        def far(stem):
            return abs((stem.low if lower else stem.high) - near)

        stem = min((stem for stem in self.stems if stem.active), key=far, default=None)
        if stem and far(stem) <= BESIDE:
            stem.start, stem.end = min(stem.start, begin, finish), max(stem.end, begin, finish)

    # Where they go.

    def _centre(self, stem, hint=(0, 0)):
        """Give a stem the pixels nearest to its own place, unless it is a single edge.

        GDI's smoothing goes by the ``hint`` that it holds a stem for, and by none before it holds any.
        """
        if stem.kind:
            stem.low_to = stem.high_to = nearest(stem.low_own)
            stem.half = 0
            return
        middle = (stem.low_own >> 1) + (stem.high_own >> 1)
        start, width = (stem.low, 0) if self.axis.emf_plus else hint
        self._put(stem, self._locks.centred(start, width, stem.taken, middle) - middle)

    def _put(self, stem, by):
        half = max(HALF, stem.taken + HALF >> 1 & -HALF)
        middle = (stem.low_own + stem.high_own >> 1) + by
        stem.low_to = middle - half + HALF & -ONE
        stem.high_to = max((middle + half - HALF & -ONE) + ONE, stem.low_to + ONE)
        stem.half = self._locks.half(stem.high - stem.low >> 1, stem.own, stem.taken)

    def _bound(self, stem):
        """Keep a stem in the order of the others: within those that are around it, and between settled ones."""
        if stem.settled and self.axis.emf_plus:
            return
        lows, highs = [-FARTHEST, FARTHEST], [-FARTHEST, FARTHEST]
        for other in self.stems:
            if other is stem:
                continue
            if other.settled:
                before = lows[:], highs[:]
                for bounds, apart, to in (
                    (lows, other.low_own - stem.low_own, other.low_to),
                    (highs, other.high_own - stem.high_own, other.high_to),
                ):
                    if apart <= 0:
                        bounds[0] = max(bounds[0], to)
                    if apart >= 0:
                        bounds[1] = min(bounds[1], to)
                if stem.settled or before == (lows, highs):
                    continue
            self._untangle(stem, other)
        stem.low_to = min(max(stem.low_to, lows[0]), lows[1])
        stem.high_to = min(max(stem.high_to, highs[0]), highs[1])

    @staticmethod
    def _untangle(stem, other):
        """Of two stems one of which may lie within the other, move the one that isn't settled."""
        if stem.low_own < other.low_own and other.high_own <= stem.high_own:
            outer, inner = stem, other
        elif stem.low_own >= other.low_own and other.high_own >= stem.high_own:
            outer, inner = other, stem
        elif stem.low_own == other.low_own and other.high_own <= stem.high_own:
            outer, inner = stem, other
        else:
            if stem.high_own <= other.low_own and other.low_to < stem.high_to:
                stem.low_to, stem.high_to = stem.low_to + other.low_to - stem.high_to, other.low_to
            if stem.low_own <= other.high_own and other.high_to < stem.low_to:
                stem.low_to, stem.high_to = other.high_to, stem.high_to + other.high_to - stem.low_to
            return
        if inner.low_to < outer.low_to:
            by, moved = inner.low_to - outer.low_to, outer
        elif outer.high_to < inner.high_to:
            by, moved = inner.high_to - outer.high_to, outer
        else:
            return
        if outer.settled:
            by, moved = -by, inner
        moved.low_to += by
        moved.high_to += by

    def name(self, stems):
        """Place the stems between which a counter mask names the gaps."""
        below = None
        for start, width in stems:
            stem = self._found(start, start + width)
            if stem is None:
                stem = _Stem(start, start + width, self)
                self.stems.append(stem)
                self._centre(stem)
            if below:
                if stem.low_own < below.high_own and not self.axis.emf_plus:
                    raise NoWay
                stem.gap = _Gap(stem, below)
            below = stem
        return below

    def order(self):
        """Keep the stems in order. GDI moves settled ones as well."""
        for stem in self.stems:
            self._bound(stem)
        for stem in self.stems:
            stem.taken = abs(stem.high_to - stem.low_to)

    def settle(self, top):
        """Settle a stem and those below it, down to one that is settled."""
        gaps, stems, low = [], 0, top
        while low.gap and (low is top or not low.settled):
            stems += low.taken >> 16
            gaps.append(low.gap)
            low = low.gap.below
            if len(gaps) > MOST_NAMED:
                raise NoWay  # They go round in a circle.
        if not gaps:
            raise NoWay
        stems += low.taken >> 16
        if len(gaps) > 2:
            for gap in gaps:
                gap.above.alone = gap.below.alone = False
        _join(gaps, min(over(abs(top.high_own - top.low_own) * ALIKE_UNITS, top.high - top.low), ALIKE))
        _smallest_first(gaps, lambda one, other: one.after(other, self.upright))
        _regroup(gaps)
        low_end = low.low_to if low.settled else low.low_own
        span = (top.high_to if top.settled else top.high_own) - low_end
        # The pixels that a letter may get wider so that equal gaps stay equal, fewer where its ends are settled.
        room = times(span, self._spare - (low.settled + top.settled) * (self._spare >> 1)) + HALF >> 16
        whole = (stems + self._round(gaps, stems, span, room)) * ONE
        if not top.settled:
            width = abs(top.high_to - top.low_to)
            if low.settled:
                top.high_to = low.low_to + whole
            else:
                top.high_to = self._shared(top, low, whole, whole - span)
            top.low_to = top.high_to - width
            top.settled = True
        while top.gap:
            gap, below = top.gap, top.gap.below
            if below.settled:
                break
            width = below.high_to - below.low_to
            below.high_to = top.low_to - gap.size
            below.low_to = below.high_to - width
            below.settled = True
            top = below

    @staticmethod
    def _round(gaps, stems, span, room):
        """Round the sizes of the gaps, so that they fill the ``span`` with the stems, and return their sum."""
        count = len(gaps)
        down = sum(gap.size >> 16 for gap in gaps) + stems - (span + HALF >> 16) + count
        by = 0
        if down < 0:
            by = -(down // count)
        elif down > count:
            by = -((down - 1) // count)
        down += by * count
        for gap in gaps:
            gap.size += by * ONE
        if room > 0 and down > 0:
            last = gaps[down - 1].group
            if last != down - 1:  # Some of a group would be smaller than the others.
                first = next(number for number, gap in enumerate(gaps) if gap.group >= last)
                if room >= down - first:
                    down = first
                elif last - down < room:
                    down = last + 1
        for number, gap in enumerate(gaps):
            if gap.size == ONE - 1:
                gap.size = ONE
                down += 1
            else:
                gap.size = (gap.size & -ONE) + (number >= down) * ONE
        return sum(gap.size >> 16 for gap in gaps)

    @staticmethod
    def _shared(top, low, whole, more):
        """Where the upper edge goes by what is nearest for either end, whichever is better for both."""
        width, low_width = abs(top.high_to - top.low_to), low.high_to - low.low_to
        above, below = top.high_own + top.low_own, low.high_own + low.low_own
        by_top = nearest(_halved(above + more + width))
        by_low = whole + nearest(_halved(below - more - low_width))
        off_low = abs(below - low_width - 2 * (by_low - whole + by_low) + above + width)
        off_top = abs(2 * (whole - 2 * by_top) + below - low_width + above + width)
        return by_top if off_top < off_low else by_low

    def finish(self):
        """Place the stems again that are on no long way across, and widen the others by what their pixels lack."""
        ordered = self.stems[:]
        _smallest_first(ordered, lambda one, other: one.low > other.low)
        for stem in ordered:
            if stem.alone:
                self._fit(stem)
            else:
                by = (self.axis.place(2 * stem.half) & -ONE) - stem.taken + ONE >> 1
                stem.low_to, stem.high_to = stem.low_to - by & -ONE, stem.high_to + by & -ONE

    def _fit(self, stem):
        """Place a stem by its own place and the others: in proportion within one that holds it, and never across."""
        stem.gap = None
        self._centre(stem)
        self._bound(stem)
        low_done = high_done = False
        for other in self.stems:
            if other is stem:
                continue
            if (
                (other.low_own < stem.low_own and stem.high_own <= other.high_own)
                or other.low_own == stem.low_own
                or (stem.low_own < other.low_own and other.high_own <= stem.high_own)
            ):
                self._divide(stem, other, low_done, high_done)
            for moving in (True, False):
                if not low_done:
                    self._uncross(stem, other, "low", moving and not high_done)
                if not high_done:
                    self._uncross(stem, other, "high", moving and not low_done)
            low_was_done, high_was_done = low_done, high_done
            if stem.high == other.high and not high_was_done:
                high_done, stem.high_to = True, other.high_to
            if stem.low == other.low and not low_was_done:
                low_done, stem.low_to = True, other.low_to
            if low_done and high_done:
                break
        self._keep(stem)

    @staticmethod
    def _divide(stem, other, low_done, high_done):
        """Leave as much on either side of the inner one of two stems as there is in proportion."""
        apart = other.low_to - stem.low_to
        wider = (stem.high_to - stem.low_to) - (other.high_to - other.low_to)
        both = stem.high_to - other.high_to + apart
        share = nearest(_product(wider, apart, both))
        if not low_done:
            stem.low_to = other.low_to - share
        if not high_done:
            stem.high_to = other.high_to - share + wider

    @staticmethod
    def _uncross(stem, other, edge, moving):
        """Bring an edge back to those of another stem that it went across, and the other edge as well if ``moving``."""
        name, opposite = f"{edge}_to", "high_to" if edge == "low" else "low_to"
        mine = getattr(stem, edge)
        for theirs, to in ((other.low, other.low_to), (other.high, other.high_to)):
            at = getattr(stem, name)
            if mine <= theirs and at > to or mine >= theirs and at < to:
                if moving:
                    setattr(stem, opposite, getattr(stem, opposite) + to - at)
                setattr(stem, name, to)

    def _keep(self, stem):
        stem.settled = True
        stem.half = self.axis.units(stem.high_to - stem.low_to) >> 1

    def _late(self, low, high, kind, hint):
        """Place a stem that no mask named, between those that are there."""
        stem = _Stem(low, high, self, kind)
        self.stems.append(stem)
        self._centre(stem, hint)
        lows, highs = [*self._bounds], [*self._bounds]

        def least(bounds, to):
            bounds[0] = max(bounds[0], to)

        def most(bounds, to):
            bounds[1] = min(bounds[1], to)

        for other in self.stems[:-1]:
            if kind and other.kind:
                continue
            has_low, has_high = other.kind != UPPER_EDGE, other.kind != LOWER_EDGE
            if kind != UPPER_EDGE:
                if low < other.low and has_low:
                    most(lows, other.low_to)
                else:
                    if other.low < low and has_low:
                        least(lows, other.low_to)
                    if low < other.high and has_high:
                        most(lows, other.high_to)
            if kind != LOWER_EDGE:
                if other.high < high and has_high:
                    least(highs, other.high_to)
                else:
                    if other.low < high and has_low:
                        least(highs, other.low_to)
                    if high < other.high and has_high:
                        most(highs, other.high_to)
            if low == other.low and lows[0] <= other.low_to <= lows[1]:
                lows = [other.low_to] * 2
            if high == other.high and highs[0] <= other.high_to <= highs[1]:
                highs = [other.high_to] * 2
            if lows[1] <= lows[0] and highs[1] <= highs[0]:
                break
        self._limit(stem, lows, highs)
        if not kind and (lacks := ONE - (stem.high_to - stem.low_to)) > 0:
            stem.low_to -= lacks >> 1
            stem.high_to += lacks >> 1
        self._keep(stem)
        return stem

    @staticmethod
    def _limit(stem, lows, highs):
        """Keep the edges of a stem within bounds, with its width where there is room."""
        at = stem.low_to
        if at < lows[0]:
            stem.low_to = lows[0]
        elif at > lows[1]:
            stem.low_to = lows[1]
        stem.high_to += stem.low_to - at
        at = stem.high_to
        if at < highs[0]:
            stem.high_to = highs[0]
            stem.low_to = min(stem.low_to + highs[0] - at, lows[1])
        elif at > highs[1]:
            stem.high_to = highs[1]
            stem.low_to = max(stem.low_to + highs[1] - at, lows[0])

    def hold(self, locks, start, width):
        """Hold a stem of a hint where it was placed."""
        if abs(width) < THINNEST:
            return
        low, high = self._hint(start, width)
        kind = width if width in (LOWER_EDGE, UPPER_EDGE) else 0
        stem = self._found(low, high) or self._late(low, high, kind, (start, width))
        if stem.kind:
            edge, to = (low, stem.low_to) if stem.kind == LOWER_EDGE else (high, stem.high_to)
            locks.hold(edge, edge, self.axis.units(to), 0, True)
        else:
            middle = self.axis.units((stem.high_to >> 1) + (stem.low_to >> 1))
            locks.hold(low, high, middle, stem.half)


def _product(wider, apart, both):
    """``wider`` times the quotient of the others, which Windows counts to 30 binary places and no farther than 2."""
    if not both:
        share = 0x7FFFFFFF if apart >= 0 else -0x80000000
    else:
        share = Fraction(apart * (1 << 30), both)
        share = max(-0x80000000, min(0x7FFFFFFF, int(share + (Fraction(1, 2) if share >= 0 else Fraction(-1, 2)))))
    product = abs(wider * share)
    product = product + (1 << 29) >> 30
    return product if (wider < 0) == (share < 0) else -product


def placed(path, ways, spare, bounds) -> dict | None:
    """The stems that hold for each part of a letter's ``path``, as locks across and along, by its ``Hold``.

    ``ways`` are the axis, the usual widths and the zones across and along, and ``spare`` the part by which a letter may
    get wider. ``bounds`` are the least and the greatest place across, and those along, that a stem goes to which no mask
    names. None where each stem goes the usual way.
    """
    # Masks that come after the first stems that hold don't count.
    masks = list(takewhile(lambda part: isinstance(part, Counters), path))
    emf_plus = ways[1][0].emf_plus
    if emf_plus and not any(map(any, masks)) and not _has_few_gaps(path, ways, spare):
        return None
    try:
        across, along = _named(masks, ways, spare, bounds)
    except NoWay:
        return None
    holds = {}
    for part in path:
        if isinstance(part, Hold) and part not in holds:
            # Where a mask names stems, Windows moves points in units. Its limit on slopes then flattens thin stems.
            locks = holds[part] = tuple(Locks(*way, in_units=any(map(any, masks))) for way in ways)
            for stem in part.level:
                along.hold(locks[1], *stem)
            for stem in part.upright:
                across.hold(locks[0], *stem)
    return holds


def _has_few_gaps(path, ways, spare):
    """Whether a letter has gaps between its stems, but not too many."""
    across, along = sides = _Side(ways[0], True, spare), _Side(ways[1], False, spare)
    for part in path:
        if isinstance(part, Hold):
            along.enter(part.level)
            across.enter(part.upright)
            if len(along.stems) + len(across.stems) > MOST_STEMS:
                return False
        elif isinstance(part, Line):
            (x, y), (to_x, to_y) = part
            across.see((x, y), (to_x, to_y), to_y < y)
            along.see((y, x), (to_y, to_x), to_x >= x)
    return 0 < sum(one.beside(other) for side in sides for one, other in combinations(side.stems, 2)) <= MOST_GAPS


def _named(masks, ways, spare, bounds):
    """The stems that ``masks`` name, across and along."""
    across, along = (_Side(way, not number, spare, bounds[number]) for number, way in enumerate(ways))
    for mask in masks:
        for side, stems in ((along, mask.level), (across, mask.upright)):
            if top := side.name(stems):
                along.order()
                across.order()
                side.settle(top)
    across.finish()
    along.finish()
    return across, along
