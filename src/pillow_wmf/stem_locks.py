"""Where Windows takes the stems that the hints of a glyph with a PostScript outline name, along one axis.

A stem gets a whole number of pixels, as near its own place as they come, and the outline between two stems is
stretched. Windows counts in 16.16, and letters show each of its roundings, so this does so too: ``units`` are
65536ths of a font unit, and ``places`` 65536ths of a pixel, or of a sample of smoothed text. GDI and GDI+ have
versions of one engine, which differ in how they round.

The terms are those of Adobe's Technical Note #5177 and of its book on Type 1 fonts.
"""

from dataclasses import dataclass, field
from itertools import pairwise

ONE, HALF = 0x10000, 0x8000
# The widths of hints for a single edge: the lower of something, or the upper.
LOWER_EDGE, UPPER_EDGE = -21 * ONE, -20 * ONE
# Stems thinner than this move nothing.
THINNEST = 4 * ONE
# The level stem by which GDI+ decides whether tops are raised.
THIN = 35 * ONE
# From this far up or to the right, smoothing keeps the far edge of a stem sharp and not the near one.
FAR = 200 * ONE
# A stem that is wider, or narrower, than a usual width by no more than this is drawn as wide.
WIDER, NARROWER = 0xAE00, 0x5700
# A stem is thinner than its whole pixels by this at least, and by so much more at most, so that its curves don't reach
# the next ones. A single edge is half as far from the line between two pixels.
SPARE, MORE_SPARE, EDGE_SPARE = 0x1FFF, 0x3000, 0xFFF
# The steepest that anything is stretched, and widths and places that are left out for their size.
STEEPEST, WIDEST, MOST_LOCKS = 0x2AE14, 0xFEFFFF, 62


def times(value: int, factor: int) -> int:
    """The product of two 16.16 numbers, halves away from zero."""
    product = value * factor
    return product + HALF >> 16 if product >= 0 else -(-product + HALF >> 16)


def over(value: int, divisor: int) -> int:
    """The quotient of two 16.16 numbers, halves away from zero."""
    quotient, half = divmod(abs(value) * ONE * 2 + abs(divisor), abs(divisor) * 2)
    return quotient if (value < 0) == (divisor < 0) else -quotient


def nearest(place: int, step: int = ONE) -> int:
    return place + step // 2 & -step


class Axis:
    """A way along which stems move: at ``scale`` places a unit, with so many ``samples`` a pixel.

    The rest is for GDI+: whether text is ``smoothed``, in which it doesn't count samples across, and whether its
    letters are ``large_bold``, whose stems are as wide as whole samples.
    """

    def __init__(self, scale: int, samples: int = 1, emf_plus=False, smoothed=False, large_bold=False):
        self.scale, self.samples, self.pixel, self.emf_plus = scale, samples, samples * ONE, emf_plus
        self.smoothed, self.large_bold = smoothed, large_bold
        # In GDI+'s smoothed text, what is nearly a pixel is measured by four samples either way.
        self.reach = 4 * ONE if emf_plus and smoothed else self.pixel
        # Whether stems go to a pixel by the shortest way, each on its own whatever a counter mask says.
        self.shortest = emf_plus and (smoothed or large_bold)
        self._inverse = over(ONE, scale)

    def place(self, units: int) -> int:
        return times(units, self.scale)

    def units(self, place: int) -> int:
        return times(place, self._inverse)


class UsualWidths:
    """The widths that a font lists for its stems, the ``standard`` one among them, at a scale."""

    def __init__(self, listed, standard: int, axis: Axis):
        self._least, self._whole = 0xBFFF if axis.emf_plus else 1, axis.large_bold
        whole = 3 * axis.reach // 2
        self._widths = []  # Of each: the units, the places, and what a hidden one stands for and how near it is.
        listed = sorted({width for width in listed if width > 0})
        if not listed or axis.emf_plus and len(listed) > 1 and standard not in listed:
            return
        standard = standard if standard > 0 else listed[0]
        place = axis.place(standard)
        if 0 < place < whole or len(listed) == 1:
            if place <= WIDEST + 1:
                self._widths = [(standard, place, 0, 0)]
            return
        places = list(map(axis.place, listed))
        hidden = self._hidden(listed, places, listed.index(standard) if standard in listed else 0)
        self._widths = [
            (width, place, *near) for width, place, near in zip(listed, places, hidden, strict=True) if place <= WIDEST
        ]
        if not any(near == 0 for _, _, _, near in self._widths):
            self._widths = []

    @staticmethod
    def _hidden(listed, places, standard):
        """What each width stands for and how near it is to one that shows, both 0 for one that shows itself.

        The standard width shows, the least and the greatest unless they are near it, and then between any two the one
        farthest from both unless it is near one of them.
        """

        def near(number, other, most):
            apart = abs(places[number] - places[other])
            if apart > most:
                return 0, 0
            share = over(most, apart) if apart else 0x7FFFFFFF
            return min(times(places[number], share), 0x7FFFFFFE), share

        found = {standard: (0, 0)}
        if standard:
            found[0] = near(0, standard, NARROWER)
        last = len(listed) - 1
        if standard < last:
            found[last] = near(last, standard, WIDER)
        while len(found) < len(listed):
            first = next(number for number in range(len(listed)) if number not in found)
            low, high = first - 1, min(number for number in found if number > first)

            def alone(number, low=low, high=high):
                return min(listed[number] - listed[low], 2 * (listed[high] - listed[number]))

            chosen = max(range(first, high), key=alone)
            above, below = places[high] - places[chosen], places[chosen] - places[low]
            found[chosen] = near(chosen, high, NARROWER) if 2 * above < below else near(chosen, low, WIDER)
        return [found[number] for number in range(len(listed))]

    def __call__(self, width: int, own: int) -> int:
        """The places that a stem takes that is ``width`` units wide and would take ``own``."""
        if not self._widths:
            return own
        taken = max(self._least, self._near(width, own))
        return max(ONE, nearest(taken)) if self._whole else taken

    def _near(self, width, own):
        shown = [number for number, (*_, near) in enumerate(self._widths) if near == 0]
        chosen = None
        for number in shown:
            usual = self._widths[number][0]
            if usual == width:
                return own
            if usual > width:
                if chosen is None or 2 * (usual - width) < width - self._widths[chosen][0]:
                    chosen = number
                break
            chosen = number
        usual, place, *_ = self._widths[chosen]
        apart = abs(usual - width)
        hidden = self._widths[chosen + 1 :] if place < own else self._widths[:chosen][::-1]
        between = []
        for other in hidden:
            if other[3] == 0 or abs(other[0] - width) > apart:
                break
            between.append(other)
        _, beside, stands_for, _ = min(between, key=lambda other: other[3], default=(0, 0, 0x7FFFFFFF, 0))
        if place < own:
            if own - place <= WIDER:
                return place
            return stands_for if stands_for < own and own - beside <= WIDER else own
        if place - own <= NARROWER:
            return min(place, stands_for)
        reached = times(NARROWER, over(own, place - own) + ONE)
        return min(reached, stands_for) if own < reached else own


@dataclass
class _Zone:
    """Heights that a font aligns edges to, in units, and the places of both of its lines."""

    low: int
    high: int
    bottom: bool
    low_place: int = 0
    high_place: int = 0


@dataclass(frozen=True)
class ZoneRules:
    """The zones of a font in units, bottoms before tops before the other bottoms, as (low, high, whether a bottom),
    and those of its family."""

    zones: tuple = ()
    family: tuple = ()
    scale: int = 0xA25
    shift: int = 7 * ONE
    fuzz: int = ONE


class Zones:
    """The zones of a font at a scale. ``stem`` is the place of its standard level stem."""

    def __init__(self, rules: ZoneRules, axis: Axis, stem: int):
        self._rules, self._axis = rules, axis
        self._zones = [_Zone(low, high, bottom, axis.place(low), axis.place(high)) for low, high, bottom in rules.zones]
        if rules.family:
            self._follow_family()
        if axis.emf_plus:
            stem = axis.place(THIN)
        if stem < 2 * axis.pixel and (rules.family or axis.emf_plus):
            self._raise_tops(stem)
        if stem < 2 * axis.pixel or not axis.emf_plus:
            self._lower_bottoms()
        self._scale = rules.scale
        most = max((high - low for low, high, _ in rules.zones), default=0)
        if most > 0:
            # At that scale the tallest zone is at most a pixel high, and in GDI+ at least half of one.
            filled = times(most, rules.scale)
            if filled >= ONE:
                self._scale = over(ONE, most) - 1
            elif filled < HALF and axis.emf_plus:
                self._scale = over(HALF, most) - 1

    def _follow_family(self):
        """A line goes where that of the family is that is nearest, if that is near enough, which in GDI is less than a
        sample away."""
        axis = self._axis
        near_enough = axis.reach if axis.emf_plus else ONE
        for zone in self._zones:
            family = [(low, high) for low, high, bottom in self._rules.family if bottom == zone.bottom]
            for line, name in enumerate(("low_place", "high_place")):
                place = getattr(zone, name)
                near = min((axis.place(other[line]) for other in family), key=lambda at: abs(at - place), default=None)
                if near is not None and abs(near - place) < near_enough:
                    setattr(zone, name, near)

    def _raise_tops(self, stem):
        """Tops rise to the next pixel where the middle of a thin stem below them is in the pixel that they end in."""
        pixel = self._axis.pixel
        for zone in self._zones[1:]:
            if zone.bottom:
                break
            top = zone.high_place
            middle = (top + (stem if top <= zone.low_place else -stem) >> 1) + (top >> 1)
            if middle // pixel == top // pixel and abs(top - nearest(top, pixel)) > pixel // 8:
                zone.high_place = top // pixel * pixel + pixel

    def _lower_bottoms(self):
        """What reaches more than a pixel below the baseline is two pixels high."""
        pixel = self._axis.pixel
        if len(self._zones) < 3 or self._zones[0].high_place:
            return
        for zone in self._zones[1:]:
            if zone.bottom and pixel < abs(zone.high_place) < 3 * pixel // 2:
                zone.high_place = -(3 * pixel // 2) - 1

    def __call__(self, low: int, high: int, width: int) -> tuple[bool, int] | None:
        """Whether the lower of two edges is in a zone, and where that or the upper one goes; None if neither is."""
        for fuzz in (0, self._rules.fuzz):
            for zone in self._zones:
                edge = low if zone.bottom else high
                other = UPPER_EDGE if zone.bottom else LOWER_EDGE
                if width != other and zone.low - fuzz <= edge <= zone.high + fuzz:
                    return zone.bottom, self._aligned(zone, edge)
        return None

    def _aligned(self, zone, edge):
        axis, rules = self._axis, self._rules
        flat = zone.high if zone.bottom else zone.low
        if abs(edge - flat) <= rules.fuzz:
            edge = flat
        if zone.bottom:
            place, beyond = zone.high_place, flat - edge
        elif abs(nearest(times(self._scale * axis.samples, zone.high))) > nearest(axis.place(zone.low)):
            return nearest(zone.high_place, axis.pixel)  # Round letters are as high as flat ones.
        else:
            place, beyond = zone.low_place, edge - flat
        place = nearest(place, axis.pixel)
        if not beyond:
            return place
        further = axis.place(beyond)
        if beyond >= rules.shift:
            # High overshoots show from the scale on up to which they are kept from it.
            most, early = axis.pixel // 2 - 1, axis.pixel // 2 if axis.emf_plus else HALF
            further -= max(-most, min(most, times(beyond, axis.samples * self._scale) - early))
        further = nearest(further, axis.pixel)
        return place - further if zone.bottom else place + further


@dataclass
class _Lock:
    """A stem that is held: its edges, where they go, in units as well, and whether they are in a zone."""

    low: int
    low_to: int
    high: int
    high_to: int
    aligned: bool = False
    edge: bool = False

    @property
    def middle(self):
        return self.low + self.high >> 1

    @property
    def middle_to(self):
        return self.low_to + self.high_to >> 1

    def move(self, by):
        self.low_to += by
        self.high_to += by


@dataclass
class Locks:
    """The stems held along an axis, and where all that lies between them goes."""

    axis: Axis
    widths: UsualWidths
    zones: Zones | None = None
    held: list[_Lock] = field(default_factory=list)
    in_units: bool = False  # Whether points are moved in units and scaled after that.

    def add(self, start: int, width: int):
        """Hold a stem that a hint gives in units, which one of few units is not."""
        if abs(width) < THINNEST:
            return
        low, high = min(start, start + width), max(start, start + width)
        aligned = self.zones and self.zones(low, high, width)
        if width in (LOWER_EDGE, UPPER_EDGE):
            self._add_edge(low if width == LOWER_EDGE else high, width == LOWER_EDGE, aligned)
            return
        own = self.axis.place(high - low)
        taken = self.widths(high - low, own)
        if aligned:
            pixels = max(ONE, nearest(taken))
            middle = aligned[1] + (pixels >> 1 if aligned[0] else -(pixels >> 1))
            if self.axis.samples > 1 or self.axis.emf_plus:
                middle = self.centred(start, width, taken, middle, -1 if aligned[0] else 1)
        else:
            middle = self.centred(start, width, taken, self.axis.place((high - low >> 1) + low))
        middle, half = self.axis.units(middle), self.half(high - low >> 1, own, taken)
        self._insert(_Lock(low, middle - half, high, middle + half, bool(aligned)))

    def _add_edge(self, edge, lower, aligned):
        """An edge without a stem goes to the nearest line between pixels, and just into the letter from there."""
        if self.axis.emf_plus:
            self._add_plus_edge(edge, lower, aligned)
            return
        place = aligned[1] if aligned else nearest(self.axis.place(edge))
        inward = self.axis.units(EDGE_SPARE)
        place = self.axis.units(place) + (inward if lower else -inward)
        self._insert(_Lock(edge, place, edge, place, bool(aligned), True))

    def _add_plus_edge(self, edge, lower, aligned):
        """The same in GDI+, which goes by the middle of a stem of so many units, to a line between pixels."""
        axis, side, width = self.axis, -1 if lower else 1, -LOWER_EDGE if lower else -UPPER_EDGE
        low, half, own = edge if lower else edge - width, width >> 1, axis.place(width)
        taken = own if self.zones else self.widths(width, own)
        middle = aligned[1] - side * (own >> 1) if aligned else axis.place(half + low)
        middle = axis.units(self._plus_centred(low, taken, middle, side))
        spare = axis.units(EDGE_SPARE)
        # What a stem lacks in its pixels is given back to an upright edge.
        half = half - spare if self.zones else self.half(half, own, taken) + spare
        place = middle + side * half
        self._insert(_Lock(edge, place, edge, place, bool(aligned), True))

    def add_three(self, stems):
        """Hold three stems that a counter mask names, the middle one as far from either of the others."""
        found = []
        for start, width in stems:
            low, high = min(start, start + width), max(start, start + width)
            own = self.axis.place(high - low)
            taken, middle = self.widths(high - low, own), (high - low >> 1) + low
            placed = self.axis.units(self.centred(start, width, taken, self.axis.place(middle)))
            half = high - low >> 1
            found.append((middle, placed, half, self.half(half, own, taken) or half))
        found.sort(key=lambda stem: stem[0])
        places = [stem[1] for stem in found]
        gaps = [after - before for before, after in pairwise(places)]
        wider = found[2][0] - found[0][0] < places[2] - places[0]
        gap = min(gaps) if wider else max(gaps)
        for number, (middle, _, half, half_to) in enumerate(found):
            place = places[0] + number * gap
            self._insert(_Lock(middle - half, place - half_to, middle + half, place + half_to, True))

    def centred(self, start, width, taken, middle, side=0):
        """Where the middle of a stem goes, so that its edges are on the lines between pixels.

        With smoothing one edge is, and the other as near as whole samples come. That is the one nearer to the
        origin in thin stems low down, and in others the farther.
        """
        pixel, half = self.axis.pixel, taken >> 1
        if self.axis.emf_plus:
            return self._plus_centred(start, taken, middle, side or (width == UPPER_EDGE) - (width == LOWER_EDGE))
        if self.axis.samples == 1:
            pixels = nearest(taken) >> 16
            return nearest(middle) if pixels and pixels % 2 == 0 else (middle & -ONE) + HALF
        whole, near = nearest(taken, pixel), start < FAR
        if start == 0 or width == LOWER_EDGE or whole < 2 * pixel and near:
            return nearest(middle - half, pixel) + half
        if width == UPPER_EDGE:
            return nearest(middle + half, pixel) - half
        line = nearest(middle, pixel) if whole // pixel % 2 == 0 else (middle & -pixel) + pixel // 2
        edge = line - half if near else line + half
        return line + nearest(edge, pixel) - edge

    def _plus_centred(self, start, taken, middle, side):
        """The same in GDI+. ``side`` is -1 where the lower edge is in a zone or alone, and 1 where the upper one is.

        With smoothing, an edge goes to a line between pixels by the shortest way that there is, unless the stem is
        thinner than a pixel and covers no more pixels than it has to where it is.
        """
        pixel, half = self.axis.pixel, taken >> 1
        low, high = middle - half, middle + half
        if start == 0 or side < 0:
            return nearest(low, pixel) + half
        if side > 0:
            return nearest(high, pixel) - half
        if not self.axis.shortest:
            middle = nearest(middle) if (nearest(taken) >> 16) % 2 == 0 else (middle & -ONE) + HALF
            middle += (
                nearest(middle - half) - (middle - half) if start < FAR else nearest(middle + half) - (middle + half)
            )
        else:
            below, above = low // pixel * pixel, -(-high // pixel) * pixel
            fewest = -(-nearest(taken) // pixel) * pixel
            if above - below > fewest or nearest(taken) >= pixel and not self.axis.large_bold:
                ways = above - high, above - pixel - high, below + pixel - low, below - low
                middle += min(ways, key=abs)
        return nearest(middle) if nearest(taken) > ONE and not nearest(taken) & ONE else (middle & -ONE) + HALF

    def half(self, half, own, taken):
        """Half the width of a stem in units, which is a little less than its whole pixels."""
        pixels = nearest(taken)
        most = ONE - SPARE
        if pixels > ONE:
            most, least = pixels - SPARE, pixels - SPARE - MORE_SPARE
            if least <= own <= most:
                return half
            if taken <= most:
                most = max(taken, least)
        return self.axis.units(most) >> 1

    def hold(self, low: int, high: int, middle: int, half: int, edge=False):
        """Hold a stem that was placed: the units where its middle goes, and half of its width there."""
        self._insert(_Lock(low, middle - half, high, middle + half, True, edge))

    def _insert(self, lock):
        """Hold a stem unless it would cross another. Of two that go to one place, one in a zone is held, or the
        farther one."""
        place = next((i for i, held in enumerate(self.held) if held.middle >= lock.middle), len(self.held))
        after = self.held[place] if place < len(self.held) else None
        before = self.held[place - 1] if place else None
        if after and after.middle == lock.middle or len(self.held) == MOST_LOCKS:
            return
        for number, other, crossed in ((place, after, 1), (place - 1, before, -1)):
            if other is None:
                continue
            if (lock.middle_to - other.middle_to) * crossed > 0:
                return
            if lock.middle_to == other.middle_to:
                if lock.aligned > other.aligned or lock.aligned == other.aligned and lock.middle > other.middle:
                    self.held[number] = lock
                return
        self.held.insert(place, lock)

    def spread(self):
        """Move stems a pixel apart that small letters would run together, where there is room for it."""
        pixel = self.axis.units(ONE)
        least, held = (pixel >> 1) + pixel, self.held
        for number, (stem, above) in enumerate(pairwise(held)):
            if stem.edge or above.edge or above.middle_to - stem.middle_to >= least:
                continue
            next_up = held[number + 2].middle_to if number + 2 < len(held) else None
            next_down = held[number - 1].middle_to if number else None
            if not above.aligned and (next_up is None or next_up > above.middle_to + least + pixel):
                above.move(pixel)
            elif not stem.aligned and (next_down is None or next_down < stem.middle_to - least - pixel):
                stem.move(-pixel)

    def lines(self, scale: int) -> "Lines":
        """What moves the points of an outline while these stems are held, to units at a ``scale`` of 1 in 16.16."""
        edges = [edge for lock in self.held for edge in ((lock.low, lock.low_to), (lock.high, lock.high_to))]
        return Lines(edges, ONE, scale) if self.in_units else Lines(edges, scale)


class Lines:
    """Straight lines between the edges of stems, by which points go to their places.

    Their slope has a limit, which thin stems of small letters only reach where the lines are worked out in units and
    places are scaled ``after`` that.
    """

    def __init__(self, edges, scale: int, after: int = ONE):
        self._starts, self._slopes, self._after = [], [], after
        edges = [list(edge) for edge in edges]
        if not edges:
            self._first = scale, 0
            return
        (low, low_to), (high, high_to) = edges[0], edges[-1]
        self._first = scale, times(low_to - low, scale)
        for edge, after in pairwise(edges):
            apart = after[0] - edge[0]
            if apart < 1:
                edge[0] = after[0] = after[0] + edge[0] >> 1
                edge[1] += apart >> 1
                after[1] -= apart >> 1
                slope, offset = 0, times(edge[1], scale)
            elif after[1] <= edge[1]:
                after[1] = edge[1]
                slope, offset = 0, times(edge[1], scale)
            else:
                slope = min(times(scale, over(after[1] - edge[1], apart)), STEEPEST)
                offset = times(edge[1], scale) - times(edge[0], slope)
            self._starts.append(edge[0])
            self._slopes.append((slope, offset))
        self._starts.append(edges[-1][0])
        self._slopes.append((scale, times(high_to - high, scale)))

    def __call__(self, units: int) -> int:
        """The place of a coordinate in units."""
        slope, offset = self._first
        for start, line in zip(self._starts, self._slopes, strict=True):
            if start > units:
                break
            slope, offset = line
        # What is a half of a font unit or many, and not below 0, is rounded down.
        if units >= 0 and not units & 0x7FFF:
            place = ((units >> 15) * slope >> 1) + offset
        else:
            place = times(slope, units) + offset
        return times(place, self._after)
