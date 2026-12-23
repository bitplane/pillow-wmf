"""Immutable region algebra and application clipping.

The bitmap bounds are applied when pixels are written. They must not trim an
application clip: a later OffsetClipRgn can move an off-surface clip into view.
"""

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from functools import cached_property
from itertools import pairwise
from math import ceil, floor
from operator import and_, gt, or_, xor

from .binary import ResourceLimitError
from .limits import MAX_OUTLINE_CELLS

type Rectangle = tuple[int, int, int, int]


def _combined_row(first, second, keep) -> tuple[int, ...]:
    """The endpoints of what ``keep`` chooses from two rows. Each endpoint changes whether its row has what follows."""
    endpoints = []
    i = j = 0
    inside = False
    while i < len(first) or j < len(second):
        if j == len(second) or (i < len(first) and first[i] <= second[j]):
            x = first[i]
        else:
            x = second[j]
        i += i < len(first) and first[i] == x
        j += j < len(second) and second[j] == x
        if keep(i % 2 == 1, j % 2 == 1) != inside:
            endpoints.append(x)
            inside = not inside
    return tuple(endpoints)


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

    @cached_property
    def tops(self):
        return tuple(top for top, _, _ in self.bands)

    @cached_property
    def bounds(self) -> Rectangle:
        """The smallest rectangle around a region that has any pixels."""
        rows = [endpoints for _, _, endpoints in self.bands if endpoints]
        tops = [(top, bottom) for top, bottom, endpoints in self.bands if endpoints]
        return min(row[0] for row in rows), tops[0][0], max(row[-1] for row in rows), tops[-1][1]

    def contains(self, x, y):
        index = bisect_right(self.tops, y) - 1
        if index < 0:
            return False
        _, bottom, endpoints = self.bands[index]
        return y < bottom and bisect_right(endpoints, x) % 2 == 1

    def spans(self, y):
        """Disjoint half-open intervals on a scan line."""
        index = bisect_right(self.tops, y) - 1
        if index >= 0:
            _, bottom, endpoints = self.bands[index]
            if y < bottom:
                yield from zip(endpoints[::2], endpoints[1::2], strict=True)

    def offset(self, dx, dy):
        return RegionMask(
            tuple((top + dy, bottom + dy, tuple(x + dx for x in endpoints)) for top, bottom, endpoints in self.bands)
        )

    def rectangles(self):
        for top, bottom, endpoints in self.bands:
            for left, right in zip(endpoints[::2], endpoints[1::2], strict=True):
                yield left, top, right, bottom

    def transformed(self, point):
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
        first, second = iter(self.bands), iter(other.bands)
        upper, lower = next(first, None), next(second, None)
        bands = []
        for top, bottom in pairwise(sorted({y for region in (self, other) for band in region.bands for y in band[:2]})):
            while upper and upper[1] <= top:
                upper = next(first, None)
            while lower and lower[1] <= top:
                lower = next(second, None)
            ours = upper[2] if upper and upper[0] <= top else ()
            theirs = lower[2] if lower and lower[0] <= top else ()
            if ours and theirs:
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
        return RegionMask(tuple(bands))

    def _edit_rows(self, top, bottom, edit, fill=None):
        """Apply ``edit`` to each row's endpoints in ``[top, bottom)``.

        Rows outside the range are shared unchanged. Uncovered rows in range
        receive ``fill`` when given. The result keeps ``from_rectangles``'
        canonical form: no empty bands and no equal adjacent bands.
        """
        bands = self.bands
        start = max(0, bisect_right(self.tops, top) - 1)
        if start < len(bands) and bands[start][1] <= top:
            start += 1
        end = start
        edited = []
        cursor = top
        while end < len(bands) and bands[end][0] < bottom:
            band_top, band_bottom, endpoints = bands[end]
            if band_top < top:
                edited.append((band_top, top, endpoints))
                band_top = top
            if fill is not None and cursor < band_top:
                edited.append((cursor, band_top, fill))
            edited.append((band_top, min(band_bottom, bottom), edit(endpoints)))
            if band_bottom > bottom:
                edited.append((bottom, band_bottom, endpoints))
            cursor = band_bottom
            end += 1
        if fill is not None and cursor < bottom:
            edited.append((cursor, bottom, fill))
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

    def with_rectangle(self, rectangle: Rectangle):
        """Union with one ordered, non-empty half-open rectangle."""
        left, top, right, bottom = rectangle

        def edit(endpoints):
            low = bisect_left(endpoints, left)
            high = bisect_right(endpoints, right)
            # Touching intervals merge, as in ``from_rectangles``.
            start = endpoints[low - 1] if low % 2 else left
            end = endpoints[high] if high % 2 else right
            return (*endpoints[: low - low % 2], start, end, *endpoints[high + high % 2 :])

        return self._edit_rows(top, bottom, edit, (left, right))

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
class ClipRegion:
    """Application clip: ``mask`` (``None`` is unbounded) less ``excluded``.

    Intersect and exclude rectangles are folded into the band representation
    when applied, so pixel tests never rescan the clip's history. Clipping is
    conjunctive, so the folded region is independent of application order.
    Once ``mask`` is finite, exclusions are subtracted from it directly.
    Rectangles are half-open; an empty or reversed one contains no pixels.
    """

    mask: RegionMask | None = None
    excluded: RegionMask = RegionMask()
    # SetMetaRgn's region, intersected with every subsequent clip.
    meta: RegionMask | None = None

    def within(self, bounds: Rectangle) -> RegionMask:
        """Resolve the effective clip, meta region included, inside device bounds."""
        region = self.intersect(bounds).mask
        return region if self.meta is None else region.intersection(self.meta)

    def contains(self, x: int, y: int) -> bool:
        if self.meta is not None and not self.meta.contains(x, y):
            return False
        if self.mask is not None:
            return self.mask.contains(x, y)
        return not self.excluded.bands or not self.excluded.contains(x, y)

    def spans(self, y: int, start: int, end: int):
        """Visible half-open runs of ``[start, end)`` on one scan line, none of them empty."""
        if start >= end:
            return
        if self.meta is not None:
            for left, right in self.meta.spans(y):
                left, right = max(left, start), min(right, end)
                if left < right:
                    yield from replace(self, meta=None).spans(y, left, right)
            return
        if self.mask is not None:
            for left, right in self.mask.spans(y):
                left, right = max(left, start), min(right, end)
                if left < right:
                    yield left, right
            return
        for left, right in self.excluded.spans(y):
            if start < left:
                yield start, min(left, end)
            start = max(start, right)
            if start >= end:
                return
        if start < end:
            yield start, end

    def intersect(self, rectangle: Rectangle) -> "ClipRegion":
        left, top, right, bottom = rectangle
        if left >= right or top >= bottom:
            return ClipRegion(RegionMask(), meta=self.meta)
        if self.mask is None:
            return ClipRegion(RegionMask.from_rectangles((rectangle,)).difference(self.excluded), meta=self.meta)
        return ClipRegion(self.mask.clipped(rectangle), meta=self.meta)

    def exclude(self, rectangle: Rectangle) -> "ClipRegion":
        left, top, right, bottom = rectangle
        if left >= right or top >= bottom:
            return self
        if self.mask is None:
            return ClipRegion(None, self.excluded.with_rectangle(rectangle), self.meta)
        return ClipRegion(self.mask.without_rectangle(rectangle), meta=self.meta)

    def offset(self, dx: int, dy: int) -> "ClipRegion":
        """Move the clip; the meta region stays where it is."""
        return ClipRegion(
            self.mask.offset(dx, dy) if self.mask is not None else None,
            self.excluded.offset(dx, dy),
            self.meta,
        )

    def select(self, region: RegionMask | None) -> "ClipRegion":
        """Replace the clip, keeping the meta region; None selects no clip."""
        return ClipRegion(region, meta=self.meta)

    def combine(self, region: RegionMask, mode: int, bounds: Rectangle) -> "ClipRegion":
        """ExtSelectClipRgn's RGN_AND, RGN_OR, RGN_XOR and RGN_DIFF.

        Without a clip, the current region is the whole device surface.
        """
        current = replace(self, meta=None).within(bounds)
        combined = {
            1: current.intersection,
            2: current.union,
            3: current.symmetric_difference,
            4: current.difference,
        }[mode](region)
        return ClipRegion(combined, meta=self.meta)

    def with_meta(self, bounds: Rectangle) -> "ClipRegion":
        """SetMetaRgn: the effective clip becomes the meta region; the clip is reset."""
        return ClipRegion(meta=self.within(bounds))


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
