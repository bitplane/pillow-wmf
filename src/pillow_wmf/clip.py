"""Immutable region algebra and application clipping.

The bitmap bounds are applied when pixels are written. They must not trim an
application clip: a later OffsetClipRgn can move an off-surface clip into view.
"""

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from functools import cached_property
from itertools import groupby, pairwise
from math import ceil, floor
from operator import and_, gt, itemgetter, or_, xor

from .binary import ResourceLimitError
from .budget import charge_painting
from .constants import ALTERNATE, RGN_AND, RGN_COPY, RGN_DIFF, RGN_OR, RGN_XOR
from .geometry import Polygon, coverage_box, coverage_spans
from .limits import MAX_OUTLINE_CELLS, MAX_REGION_ROWS, MOVED_OUTLINE_ROWS
from .numeric import int32

# What making a band of a region, making an end of a span in one, moving one through a
# mapping, painting up to one, only visiting a band, scanning a row of polygons and
# combining a region of a clip again take, in painted pixels.
BAND_WORK = 12
END_WORK = 4
MAPPED_END_WORK = 50
PAINTED_END_WORK = 16
VISIT_WORK = 4
ROW_WORK = 32
PART_WORK = 128
# The memory of a region for what copying it takes, in bytes.
WORK_BYTES = 44

# A region's coordinates are 27-bit. The most rows that GDI makes one of outlines with, where that is a single
# outline that has two sides in every row, and otherwise, however many sides there are.
REGION_LIMIT = 1 << 27
MOST_ROWS_OF_TWO_SIDES, MOST_ROWS = 107_374_182, 14_913_070

type Rectangle = tuple[int, int, int, int]


def too_tall(contours) -> bool:
    """Whether GDI fails to make a region of 28.4 ``contours``."""
    ys = [y for contour in contours for _, y in contour]
    rows = (max(ys) - min(ys) + 15) >> 4 if ys else 0
    return rows > MOST_ROWS and (rows > MOST_ROWS_OF_TWO_SIDES or len(contours) > 1 or not _two_sided(contours[0]))


def _two_sided(contour) -> bool:
    """Whether an outline goes down once and up once."""
    ys = [y for _, y in contour]
    ways = [end > start for start, end in zip(ys, ys[1:] + ys[:1], strict=True) if start != end]
    return sum(way != other for way, other in zip(ways, ways[1:] + ways[:1], strict=True)) <= 2


def too_far(edges) -> bool:
    """Whether GDI fails to make a region with these edges."""
    return any(not -REGION_LIMIT <= edge < REGION_LIMIT for edge in edges)


def _combined_row(first, second, keep) -> tuple[int, ...]:
    """The endpoints of what ``keep`` chooses from two rows. Each endpoint changes whether its row has what follows."""
    if len(first) < len(second):
        return _spliced(second, first, lambda long, short: keep(short, long))
    return _spliced(first, second, keep)


def _spliced(long, short, keep):
    """``_combined_row`` for a row with no fewer endpoints than the other, which only changes it from its first one to
    its last one."""
    i, end = bisect_left(long, short[0]), bisect_right(long, short[-1])
    alone = keep(True, False)
    head, tail = (long[:i], long[end:]) if alone else ((), ())
    endpoints = []
    inside = alone and i % 2 == 1
    j, count = 0, len(short)
    while i < end or j < count:
        if j == count or (i < end and long[i] <= short[j]):
            x = long[i]
        else:
            x = short[j]
        i += i < end and long[i] == x
        j += j < count and short[j] == x
        if keep(i % 2 == 1, j % 2 == 1) != inside:
            endpoints.append(x)
            inside = not inside
    return (*head, *endpoints, *tail)


def _runs(region: "RegionMask | None", y: int, start: int, end: int, charged: bool = True):
    """The half-open runs of ``[start, end)`` in a region on one scan line, none of them empty."""
    if region is None:
        if start < end:
            yield start, end
        return
    for left, right in region.spans(y, start, end, charged=charged):
        left, right = max(left, start), min(right, end)
        if left < right:
            yield left, right


def _combined_bands(first, second, keep):
    """The bands that ``keep`` chooses from those of two regions."""
    alone, other_alone = keep(True, False), keep(False, True)
    rows = sorted({y for each in (first, second) for band in each for y in band[:2]})
    first, second = iter(first), iter(second)
    upper, lower = next(first, None), next(second, None)
    bands = []
    for top, bottom in pairwise(rows):
        while upper and upper[1] <= top:
            upper = next(first, None)
        while lower and lower[1] <= top:
            lower = next(second, None)
        ours = upper[2] if upper and upper[0] <= top else ()
        theirs = lower[2] if lower and lower[0] <= top else ()
        charge_painting(BAND_WORK)
        if ours and theirs:
            charge_painting(END_WORK * (len(ours) + len(theirs)))
            endpoints = _combined_row(ours, theirs, keep)
        elif ours:
            endpoints = ours if alone else ()
        else:
            endpoints = theirs if other_alone else ()
        if not endpoints:
            continue
        if bands and bands[-1][1] == top and bands[-1][2] == endpoints:
            bands[-1] = (bands[-1][0], bottom, endpoints)
        else:
            bands.append((top, bottom, endpoints))
    return bands


@dataclass(frozen=True)
class RegionMask:
    """Finite union of half-open rectangles, indexed as disjoint y bands."""

    bands: tuple[tuple[int, int, tuple[int, ...]], ...] = ()

    @classmethod
    def from_rectangles(cls, rectangles):
        events = defaultdict(list)
        for left, top, right, bottom in rectangles:
            left, right = sorted((left, right))
            top, bottom = sorted((top, bottom))
            if left != right and top != bottom:
                events[top].append(((left, right), 1))
                events[bottom].append(((left, right), -1))
        active = Counter()
        bands = []
        previous = None
        for y in sorted(events):
            charge_painting(BAND_WORK + END_WORK * len(events[y]) + len(active))
            if active and previous is not None:
                endpoints = []
                for left, right in sorted(active):
                    if endpoints and left <= endpoints[-1]:
                        endpoints[-1] = max(endpoints[-1], right)
                    else:
                        endpoints.extend((left, right))
                endpoints = tuple(endpoints)
                if bands and bands[-1][1] == previous and bands[-1][2] == endpoints:
                    bands[-1] = (bands[-1][0], y, endpoints)
                else:
                    bands.append((previous, y, endpoints))
            for interval, change in events[y]:
                active[interval] += change
                if not active[interval]:
                    del active[interval]
            previous = y
        return cls(tuple(bands))

    @classmethod
    def from_runs(cls, runs):
        """The region of ``(y, start, end)`` runs that are in order and neither overlap nor touch in a row."""
        bands = []
        for y, row in groupby(runs, key=itemgetter(0)):
            endpoints = []
            for _, start, end in row:
                endpoints += start, end
            endpoints = tuple(endpoints)
            charge_painting(BAND_WORK + len(endpoints))
            if bands and bands[-1][1] == y and bands[-1][2] == endpoints:
                bands[-1] = (bands[-1][0], y + 1, endpoints)
            else:
                bands.append((y, y + 1, endpoints))
        return cls(tuple(bands))

    @cached_property
    def tops(self):
        return tuple(top for top, _, _ in self.bands)

    @cached_property
    def work(self) -> int:
        """What copying the region takes, in painted pixels."""
        return sum(VISIT_WORK + len(endpoints) for _, _, endpoints in self.bands)

    @cached_property
    def bounds(self) -> Rectangle:
        """The smallest rectangle around a region."""
        rows = [endpoints for _, _, endpoints in self.bands if endpoints]
        if not rows:
            return 0, 0, 0, 0
        tops = [(top, bottom) for top, bottom, endpoints in self.bands if endpoints]
        return min(row[0] for row in rows), tops[0][0], max(row[-1] for row in rows), tops[-1][1]

    @property
    def rectangle(self) -> Rectangle | None:
        """The region if it is one rectangle."""
        if len(self.bands) != 1 or len(self.bands[0][2]) != 2:
            return None
        ((top, bottom, (left, right)),) = self.bands
        return left, top, right, bottom

    def whole(self) -> "RegionMask":
        """Itself, as other regions have to be scanned for theirs."""
        return self

    def contains(self, x, y):
        index = bisect_right(self.tops, y) - 1
        if index < 0:
            return False
        _, bottom, endpoints = self.bands[index]
        return y < bottom and bisect_right(endpoints, x) % 2 == 1

    def spans(self, y, start=None, end=None, *, charged=True):
        """Disjoint half-open intervals on a scan line, or only those that reach into ``[start, end)``."""
        index = bisect_right(self.tops, y) - 1
        if index >= 0:
            _, bottom, endpoints = self.bands[index]
            if y < bottom:
                first = 0 if start is None else bisect_right(endpoints, start) & ~1
                last = len(endpoints) if end is None else (bisect_left(endpoints, end) + 1) & ~1
                if charged and last - first > 2:  # The caller's own charge is for a whole run.
                    charge_painting(PAINTED_END_WORK * (last - first))
                yield from zip(endpoints[first:last:2], endpoints[first + 1 : last : 2], strict=True)

    def offset(self, dx, dy):
        charge_painting(self.work)
        return RegionMask(
            tuple((top + dy, bottom + dy, tuple(x + dx for x in endpoints)) for top, bottom, endpoints in self.bands)
        )

    def rectangles(self):
        for top, bottom, endpoints in self.bands:
            for left, right in zip(endpoints[::2], endpoints[1::2], strict=True):
                yield left, top, right, bottom

    def transformed(self, point):
        charge_painting(MAPPED_END_WORK * sum(len(endpoints) for _, _, endpoints in self.bands))
        return RegionMask.from_rectangles(
            (*point(left, top), *point(right, bottom)) for left, top, right, bottom in self.rectangles()
        )

    def difference(self, other):
        return self._combined(other, gt)  # True > False: only this region has the pixel.

    def intersection(self, other):
        return self._combined(other, and_)

    def union(self, other):
        return self._combined(other, or_)

    def symmetric_difference(self, other):
        return self._combined(other, xor)

    def _combined(self, other, keep):
        """The pixels that ``keep`` chooses by whether each region has them. It must not choose those in neither.

        One walk down both lists of bands, whose result has ``from_rectangles``'
        canonical form: no empty bands and no equal adjacent bands.
        """
        alone, other_alone = keep(True, False), keep(False, True)
        above, ours, below = self._around(other)
        other_above, theirs, other_below = other._around(self)
        head = [*(above if alone else ()), *(other_above if other_alone else ())]
        tail = [*(below if alone else ()), *(other_below if other_alone else ())]
        charge_painting(BAND_WORK * (len(above) + len(other_above) + len(below) + len(other_below)))
        middle = _combined_bands(ours, theirs, keep)
        # What was apart can have become alike.
        for bands in middle, tail:
            if head and bands and head[-1][1] == bands[0][0] and head[-1][2] == bands[0][2]:
                head[-1] = (head[-1][0], *bands[0][1:])
                bands = bands[1:]
            head += bands
        return RegionMask(tuple(head))

    def _around(self, other):
        """The bands that lie above another region, those between, and those below. Either is empty if that is."""
        if not self.bands or not other.bands:
            return (), self.bands, ()
        start = bisect_right(self.tops, other.bands[0][0])
        start -= start > 0 and self.bands[start - 1][1] > other.bands[0][0]
        end = max(start, bisect_left(self.tops, other.bands[-1][1]))
        return self.bands[:start], self.bands[start:end], self.bands[end:]

    def _edit_rows(self, top, bottom, edit):
        """Apply ``edit`` to the endpoints of each covered row in ``[top, bottom)``.

        Rows outside the range are shared unchanged. The result keeps
        ``from_rectangles``' canonical form: no empty bands and no equal
        adjacent bands.
        """
        bands = self.bands
        start = max(0, bisect_right(self.tops, top) - 1)
        if start < len(bands) and bands[start][1] <= top:
            start += 1
        end = start
        edited = []
        while end < len(bands) and bands[end][0] < bottom:
            band_top, band_bottom, endpoints = bands[end]
            if band_top < top:
                edited.append((band_top, top, endpoints))
                band_top = top
            edited.append((band_top, min(band_bottom, bottom), edit(endpoints)))
            if band_bottom > bottom:
                edited.append((bottom, band_bottom, endpoints))
            end += 1
        # The other bands are copied at once, which takes far less than looking at each.
        charge_painting(BAND_WORK * len(edited) + len(bands) // 2)
        # Re-merge with one unchanged neighbour on each side.
        head, tail = bands[: max(0, start - 1)], bands[end + 1 :]
        merged = []
        for band in (*bands[max(0, start - 1) : start], *edited, *bands[end : end + 1]):
            if not band[2] or band[0] == band[1]:
                continue
            if merged and merged[-1][1] == band[0] and merged[-1][2] == band[2]:
                merged[-1] = (merged[-1][0], band[1], band[2])
            else:
                merged.append(band)
        return RegionMask((*head, *merged, *tail))

    def without_rectangle(self, rectangle: Rectangle):
        """Difference with one ordered, non-empty half-open rectangle."""
        left, top, right, bottom = rectangle

        def edit(endpoints):
            low = bisect_right(endpoints, left)
            high = bisect_left(endpoints, right)
            head = endpoints[:low]
            if low % 2:
                head = head[:-1] if head[-1] == left else (*head, left)
            tail = endpoints[high:]
            if high % 2:
                tail = tail[1:] if tail[0] == right else (right, *tail)
            return (*head, *tail)

        return self._edit_rows(top, bottom, edit)

    def clipped(self, rectangle: Rectangle):
        """Intersection with one ordered, non-empty half-open rectangle."""
        left, top, right, bottom = rectangle
        charge_painting(VISIT_WORK * len(self.bands))
        if not self.bands or self.bands[0][0] >= top and self.bands[-1][1] <= bottom and self._between(left, right):
            return self
        merged = []
        for band_top, band_bottom, endpoints in self.bands:
            band_top, band_bottom = max(band_top, top), min(band_bottom, bottom)
            if band_top >= band_bottom:
                continue
            low = bisect_right(endpoints, left)
            high = bisect_left(endpoints, right)
            endpoints = (*((left,) if low % 2 else ()), *endpoints[low:high], *((right,) if high % 2 else ()))
            if not endpoints:
                continue
            if merged and merged[-1][1] == band_top and merged[-1][2] == endpoints:
                merged[-1] = (merged[-1][0], band_bottom, endpoints)
            else:
                merged.append((band_top, band_bottom, endpoints))
        return RegionMask(tuple(merged))

    def _between(self, left, right):
        """Whether no row reaches beyond these columns."""
        return all(endpoints[0] >= left and endpoints[-1] <= right for _, _, endpoints in self.bands)

    def frame(self, width, height, *, point=None):
        """Inner rectangular border: subtract the rectangular erosion.

        Dilating the complement includes holes and concave corners, without
        exposing the artificial boundaries between a region's scan bands.
        Half-integral device thickness represents an odd full footprint;
        the extra pixel belongs to the left/top side of the inner border.
        """
        if not self.bands or not width or not height:
            return RegionMask()
        width, height = abs(width), abs(height)
        x0, x1, y0, y1 = floor(width), ceil(width), floor(height), ceil(height)
        left = min(e[0] for _, _, e in self.bands)
        right = max(e[-1] for _, _, e in self.bands)
        top, bottom = self.bands[0][0], self.bands[-1][1]
        outside = RegionMask.from_rectangles(((left - 1, top - 1, right + 1, bottom + 1),))
        complement = outside.difference(self)
        rectangles = []
        for left, top, right, bottom in complement.rectangles():
            if point is not None:
                charge_painting(2 * MAPPED_END_WORK)
                left, top = point(left, top)
                right, bottom = point(right, bottom)
                left, right = sorted((left, right))
                top, bottom = sorted((top, bottom))
            # Widen even collapsed gaps: native framing transforms the source
            # boundary path, retaining seams that disappear from a device union.
            # A collapsed area is a retraced segment with flat ends, not an
            # area to dilate beyond those ends. A collapsed point has no edge.
            if left == right and top == bottom:
                continue
            rectangles.append(
                (
                    left - (x0 if top != bottom else 0),
                    top - (y0 if left != right else 0),
                    right + (x1 if top != bottom else 0),
                    bottom + (y1 if left != right else 0),
                )
            )
        expanded = RegionMask.from_rectangles(rectangles)
        region = self.transformed(point) if point is not None else self
        return region.intersection(expanded)


@dataclass(frozen=True)
class PolygonRegion:
    """The pixels that filling polygons in 28.4 coordinates covers, and how far these have moved since.

    There may be a hundred million rows of them, so they are found only where they are needed.
    """

    contours: tuple[Polygon, ...]
    fill_mode: int = ALTERNATE
    moved: tuple[int, int] = (0, 0)
    # Whether the box can hold more than the pixels, as that of a path's region does.
    loose: bool = True

    @cached_property
    def bounds(self) -> Rectangle:
        """A rectangle around the polygons."""
        xs, ys = ([point[axis] for contour in self.contours for point in contour] or [0] for axis in (0, 1))
        dx, dy = self.moved
        return min(xs) // 16 + dx, min(ys) // 16 + dy, max(xs) // 16 + 1 + dx, max(ys) // 16 + 1 + dy

    @cached_property
    def keeps_rows(self) -> bool:
        """Whether rows that the fill leaves empty count in the box."""
        return self.loose and (len(self.contours) > 1 or not _two_sided(self.contours[0]))

    @cached_property
    def box(self) -> Rectangle:
        """The box that GDI keeps for the region, which can hold more than its pixels.

        GDI scans the rows from the first edge to the end of the last. Rows whose
        edges cancel out, as a figure drawn twice leaves with alternate fill,
        cover nothing but still count, all but those at the top: the box starts
        at the first row that is covered or that no edge reaches. A path of one
        figure that goes down and up once counts only what it covers. With no
        coverage the region is empty.
        """
        (left, top, right, bottom), pixels = coverage_box(self.contours, fill_mode=self.fill_mode)
        if not pixels:
            return 0, 0, 0, 0
        if self.keeps_rows:
            # The rows whose centres each edge passes, its end exclusive.
            edges = sorted(
                tuple(sorted((-(-y0 // 16), -(-y1 // 16))))
                for points in self.contours
                for (_, y0), (_, y1) in zip(points, points[1:] + points[:1], strict=True)
            )
            edges = [(first, end) for first, end in edges if first < end]
            reached = edges[0][0]
            for first, end in edges:
                if first > reached:
                    break
                reached = max(reached, end)
            top, bottom = min(top, reached), max(end for _, end in edges)
        dx, dy = self.moved
        return left + dx, top + dy, right + dx, bottom + dy

    def whole(self) -> RegionMask:
        """All the pixels, for uses that need them at once."""
        if self.bounds[3] - self.bounds[1] > MAX_REGION_ROWS:
            raise ResourceLimitError("Clip region row limit exceeded")
        return self.clipped(self.bounds)

    @cached_property
    def rectangle(self) -> Rectangle | None:
        """The region if it is one rectangle, and none of the rows that GDI counts is empty."""
        left, top, right, bottom = self.box
        _, pixels = coverage_box(self.contours, fill_mode=self.fill_mode)
        return self.box if pixels and pixels == (right - left) * (bottom - top) else None

    def fits(self, rectangle: Rectangle) -> bool:
        """Whether a rectangle holds the box."""
        return _overlap(self.box, rectangle) == self.box

    @property
    def work(self) -> int:
        """What copying the polygons takes, in painted pixels."""
        return sum(map(len, self.contours))

    def offset(self, dx, dy):
        return replace(self, moved=(self.moved[0] + dx, self.moved[1] + dy))

    def clipped(self, rectangle: Rectangle) -> RegionMask:
        charge_painting(sum(map(len, self.contours)))
        (left, top, right, bottom), (dx, dy) = _overlap(self.bounds, rectangle), self.moved
        if left >= right or top >= bottom:
            return RegionMask()
        charge_painting(ROW_WORK * (bottom - top))
        window = left - dx, top - dy, right - dx, bottom - dy
        spans = coverage_spans(self.contours, *window, fill_mode=self.fill_mode)
        return RegionMask.from_runs((y + dy, start + dx, end + dx) for y, start, end in spans)


type Region = RegionMask | PolygonRegion


def outline_region(contours, fill_mode: int = ALTERNATE, *, loose: bool = True) -> PolygonRegion | None:
    """The region that GDI makes of outlines in 28.4 coordinates, or None if it fails to."""
    contours = tuple(contours)
    if too_tall(contours):
        return None
    xs = [x for contour in contours for x, _ in contour]
    if not xs or max(xs) - min(xs) < 2**31 or len(contours) > 1 or not _two_sided(contours[0]):
        # On Windows the sides of several outlines, or of one that turns back, do not wrap however wide they are.
        return PolygonRegion(contours, fill_mode, loose=loose)
    region = PolygonRegion((_walked(contours[0]),), fill_mode, loose=loose)
    return None if too_far(coverage_box(region.contours, fill_mode=fill_mode)[0]) else region


def _walked(contour) -> list[tuple[int, int]]:
    """An outline with sides where GDI has them if their width does not fit 32 bits.

    It walks each side from the top, so such a one runs the other way and ends elsewhere.
    """
    result = []
    for start, end in zip(contour, [*contour[1:], contour[0]], strict=True):
        result.append(start)
        (x, top), (last, bottom) = sorted((start, end), key=lambda point: point[1])
        width = int32(last - x)
        if width == last - x or top == bottom:
            continue
        if width == -(2**31):
            # This has no magnitude in 32 bits. The error of the walk overflows in every other row, a pixel each time.
            x, width = x - 8, (top - bottom) // 2
        walked = (x, top), (x + width, bottom)
        result += walked if start[1] < end[1] else walked[::-1]
    return result


_COMBINED = {
    RGN_AND: RegionMask.intersection,
    RGN_OR: RegionMask.union,
    RGN_XOR: RegionMask.symmetric_difference,
    RGN_DIFF: RegionMask.difference,
}
# The same for a region that is one rectangle, with less work.
_EDITED = {RGN_AND: RegionMask.clipped, RGN_DIFF: RegionMask.without_rectangle}


def _overlap(first: Rectangle, second: Rectangle) -> Rectangle:
    """What two rectangles share, with an edge beyond the opposite one if that is nothing."""
    return *map(max, first[:2], second[:2]), *map(min, first[2:], second[2:])


@dataclass(frozen=True)
class ClipRegion:
    """The clip that an application sets, if any, and the region of SetMetaRgn, which limits it.

    What is applied is folded into the bands of ``mask``, so that pixel tests
    never go through the clip's history. Polygons that reach beyond the
    surface make the mask only what the surface shows of the clip. ``history``
    then has the regions it is made of, to make the mask again when the clip
    moves: the last one, after its mode, after the history before it.

    A path's region keeps its ``box`` until a change makes a new region. An
    intersection with one rectangle around that box makes none. ``path`` is
    such a path and the rectangle its box must fit into, if there is one, and
    ``meta_path`` the same for the meta region.
    """

    mask: RegionMask | None = None
    meta: RegionMask | None = None
    history: tuple | None = field(default=None, repr=False, compare=False)
    path: "tuple[PolygonRegion, Rectangle | None] | None" = field(default=None, repr=False, compare=False)
    meta_path: "tuple[PolygonRegion, Rectangle | None] | None" = field(default=None, repr=False, compare=False)

    def within(self, bounds: Rectangle) -> RegionMask:
        """Resolve the effective clip, meta region included, inside device bounds on the surface."""
        left, top, right, bottom = bounds
        if left >= right or top >= bottom:
            return RegionMask()
        region = RegionMask.from_rectangles((bounds,)) if self.mask is None else self.mask.clipped(bounds)
        return region if self.meta is None else region.intersection(self.meta)

    def rectangle_within(self, bounds: Rectangle) -> Rectangle | None:
        """What ``within`` gives if all the regions are single rectangles, or else None. An empty one ends before it starts."""
        for region in (self.mask, self.meta):
            if region is not None:
                if region.rectangle is None:
                    return None
                bounds = _overlap(bounds, region.rectangle)
        return bounds

    def _whole_path(self, surface: Rectangle):
        """The path that the effective clip on the surface is, and what its box must fit into, or None."""
        if self.path and (self.meta is None or self.meta.rectangle):
            path, window = self.path
            others = window, self.meta and self.meta.rectangle
        elif self.meta_path and not self.history and (self.mask is None or self.mask.rectangle):
            path, window = self.meta_path
            others = window, self.mask and self.mask.rectangle
        else:
            return None
        for other in others:
            surface = _overlap(surface, other) if other else surface
        return path, surface

    def box(self, surface: Rectangle) -> Rectangle | None:
        """The box that GDI has for the effective clip on the surface, or None if that is empty."""
        region = self.within(surface)
        if not region.bands:
            return None
        if whole := self._whole_path(surface):
            path, window = whole
            if path.fits(window):
                return path.box
        return region.bounds

    def whole_box(self, surface: Rectangle) -> Rectangle | None:
        """The bounds of the effective clip, off the surface too, or None if it is empty.

        Only a clip that was made of several polygons ends at the surface.
        """
        if self.mask is None:
            bounds = surface
        elif self.history and self.history[0] is None:
            bounds = self.history[2].box
        else:
            bounds = self.mask.bounds
        if self.meta is not None:
            bounds = _overlap(bounds, self.meta.bounds)
            bounds = self.offset(0, 0, bounds).within(bounds).bounds
        return bounds if bounds[0] < bounds[2] and bounds[1] < bounds[3] else None

    def beyond(self, other: "ClipRegion") -> int:
        """About how many bytes the regions take that are not those of another clip."""
        pairs = (self.mask, other.mask), (self.meta, other.meta)
        work = sum(region.work for region, theirs in pairs if region is not None and region is not theirs)
        history = self.history
        while history is not None and history is not other.history:
            charge_painting(VISIT_WORK)
            history, _, region = history
            work += region.work
        for path, others in (self.path, other.path), (self.meta_path, other.meta_path):
            if path and not (others and path[0] is others[0]):
                work += path[0].work
        return WORK_BYTES * work

    def contains(self, x: int, y: int) -> bool:
        return all(region is None or region.contains(x, y) for region in (self.meta, self.mask))

    def spans(self, y: int, start: int, end: int, *, charged: bool = True):
        """Visible half-open runs of ``[start, end)`` on one scan line, none of them empty.

        Not ``charged``, the caller pays for each pixel, hidden ones too, what
        looking it up in the clip takes.
        """
        if self.meta is None:
            return _runs(self.mask, y, start, end, charged)
        within = _runs(self.meta, y, start, end, charged)
        return (run for part in within for run in _runs(self.mask, y, *part, charged))

    def select(self, region: RegionMask | None) -> "ClipRegion":
        """Replace the clip, keeping the meta region; None selects no clip."""
        return ClipRegion(region, self.meta, meta_path=self.meta_path)

    def combine(self, region: Region, mode: int, surface: Rectangle) -> "ClipRegion":
        """Change the clip in one of ExtSelectClipRgn's modes.

        If there is none, RGN_AND selects the region, all of it, and the other
        modes change the region that is the surface.
        """
        return replace(self._combined(region, mode, surface), path=self._path_after(region, mode))

    def _path_after(self, region: Region, mode: int):
        """What ``path`` is after a change."""
        path = isinstance(region, PolygonRegion) and region.keeps_rows
        if mode == RGN_COPY or (mode == RGN_AND and self.mask is None):
            return (region, None) if path else None
        if mode == RGN_AND and self.path and (window := region.rectangle):
            kept, other = self.path
            return kept, _overlap(window, other) if other else window
        if mode == RGN_AND and path and (window := self._rectangle()):
            return region, window
        return None

    def _rectangle(self) -> Rectangle | None:
        """The clip region, off the surface too, if it is one rectangle. None too for one that polygons were cut to."""
        if self.path and (self.path[1] is None or self.path[0].fits(self.path[1])):
            return self.path[0].rectangle
        if self.history is None:
            return self.mask.rectangle
        before, _, region = self.history
        return region.rectangle if before is None else None

    def _combined(self, region: Region, mode: int, surface: Rectangle) -> "ClipRegion":
        if isinstance(region, PolygonRegion) and _overlap(region.bounds, surface) == region.bounds:
            region = region.clipped(surface)
        if mode == RGN_COPY or (mode == RGN_AND and self.mask is None):
            if isinstance(region, RegionMask):
                return self.select(region)
            return replace(self, mask=region.clipped(surface), history=(None, RGN_COPY, region))
        mask = RegionMask.from_rectangles((surface,)) if self.mask is None else self.mask
        if not self.history and mode in _EDITED and isinstance(region, RegionMask):
            if region.rectangle:
                return self.select(_EDITED[mode](mask, region.rectangle))
            if mode == RGN_AND and mask.rectangle:
                inside = _overlap(region.bounds, mask.rectangle) == region.bounds
                return self.select(region if inside else region.clipped(mask.rectangle))
        history = None
        if self.history or isinstance(region, PolygonRegion):
            history = (self.history or (None, RGN_COPY, mask), mode, region)
            mask, region = mask.clipped(surface), region.clipped(surface)
        return replace(self, mask=_COMBINED[mode](mask, region), history=history)

    def offset(self, dx: int, dy: int, surface: Rectangle) -> "ClipRegion":
        """Move the clip, if there is one and GDI can. The meta region stays where it is."""
        if self.mask is None:
            return self
        left, top, right, bottom = self.mask.bounds
        if too_far((left + dx, top + dy, right + dx, bottom + dy)):
            return self
        if self.history is None:
            moved = self.select(self.mask.offset(dx, dy))
            if self.path is None:
                return moved
            path, window = self.path
            window = window and (window[0] + dx, window[1] + dy, window[2] + dx, window[3] + dy)
            return replace(moved, path=(path.offset(dx, dy), window))
        parts, history = [], self.history
        while history is not None:
            charge_painting(PART_WORK)
            history, *part = history
            parts.append(part)
        clip = self
        for mode, region in reversed(parts):
            region = pixels = region.offset(dx, dy)
            # Without outlines the clip has no history to go through again when it moves next.
            if isinstance(region, PolygonRegion) and region.bounds[3] - region.bounds[1] <= MOVED_OUTLINE_ROWS:
                pixels = region.whole()
            clip = replace(clip._combined(pixels, mode, surface), path=clip._path_after(region, mode))
        return clip

    def with_meta(self, surface: Rectangle) -> "ClipRegion":
        """SetMetaRgn: the effective clip becomes the meta region; the clip is reset."""
        return ClipRegion(meta=self.within(surface), meta_path=self._whole_path(surface))


def region_outlines(rectangles) -> list[list[tuple[int, int]]]:
    """The boundary loops of a union of rectangles, corner vertices only.

    Native GDI paints a region under a rotating transform by transforming
    this outline and filling it, so collinear vertices must be dropped: each
    vertex is mapped and rounded on its own.
    """
    rectangles = [r for r in rectangles if r[0] < r[2] and r[1] < r[3]]
    if not rectangles:
        return []
    xs = sorted({value for r in rectangles for value in (r[0], r[2])})
    ys = sorted({value for r in rectangles for value in (r[1], r[3])})
    column, row = {x: i for i, x in enumerate(xs)}, {y: i for i, y in enumerate(ys)}
    if sum((column[r[2]] - column[r[0]]) * (row[r[3]] - row[r[1]]) for r in rectangles) > MAX_OUTLINE_CELLS:
        raise ResourceLimitError("Region outline limit exceeded")
    cells = set()
    for left, top, right, bottom in rectangles:
        for i in range(column[left], column[right]):
            for j in range(row[top], row[bottom]):
                cells.add((i, j))
    edges = {}
    for i, j in cells:
        corners = ((i, j), (i, j + 1), (i + 1, j + 1), (i + 1, j))
        for a, b in zip(corners, corners[1:] + corners[:1], strict=True):
            if (b, a) in edges:
                del edges[(b, a)]
            else:
                edges[(a, b)] = True
    following: dict = {}
    for a, b in edges:
        following.setdefault(a, []).append(b)
    loops = []
    while following:
        start = next(iter(following))
        loop, current = [start], start
        while True:
            nxt = following[current].pop()
            if not following[current]:
                del following[current]
            if nxt == start:
                break
            loop.append(nxt)
            current = nxt
        corners = [
            (xs[x], ys[y])
            for k, (x, y) in enumerate(loop)
            if (loop[k - 1][0] - x) * (loop[(k + 1) % len(loop)][1] - y)
            != (loop[k - 1][1] - y) * (loop[(k + 1) % len(loop)][0] - x)
        ]
        loops.append(corners)
    return loops
