"""GDI+'s anti-aliased rasteriser: how much of each pixel an outline covers.

Every pixel has a grid of samples, 8 across and 4 or 8 down, and its coverage
is the number of them inside the outline. Samples follow the rules of whole
pixels in ``scan``, on coordinates moved by half a pixel: a pixel whose
position is whole reaches half a pixel to each side of it.

``coverage`` gives counts, never colours or alpha values; ``blending`` turns
them into pixels.
"""

from array import array
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from itertools import chain
from operator import itemgetter

from ..budget import charge_bitmap_work
from ..geometry import Polygon, gathered
from .constants import SmoothingMode
from .scan import Clip, fill

type Coverage = tuple[int, int, int, int]  # Row, first pixel, end, and how many samples are covered.
type NumberedCoverage = tuple[int, int, int, int, int]  # The same, and the number of its run.
type Edge = list[int]


@dataclass(frozen=True)
class Grid:
    """The samples of one pixel."""

    columns: int
    rows: int

    @property
    def full(self) -> int:
        """The coverage of a pixel that is wholly inside."""
        return self.columns * self.rows


EIGHT_BY_FOUR, EIGHT_BY_EIGHT = Grid(8, 4), Grid(8, 8)
# One sample at the pixel's own position, as without anti-aliasing.
WHOLE_PIXELS = Grid(1, 1)
NO_CUTS: set[int] = set()
EDGE_WORK = 25  # Of an edge in a row of samples.
FEW_EDGES = 1 << 14  # So few take no more than some megabytes.


def grid_of(mode: int) -> Grid | None:
    """The grid of a smoothing mode, or None for the modes that turn anti-aliasing off.

    A mode that does not exist, which a file can have, samples whole pixels
    but draws shapes in the ways that belong to anti-aliasing.
    """
    match mode:
        case SmoothingMode.DEFAULT | SmoothingMode.HIGH_SPEED | SmoothingMode.NONE:
            return None
        case SmoothingMode.HIGH_QUALITY | SmoothingMode.ANTI_ALIAS_8X4:
            return EIGHT_BY_FOUR
        case SmoothingMode.ANTI_ALIAS_8X8:
            return EIGHT_BY_EIGHT
    return WHOLE_PIXELS


def _edges(figures: Iterable[Polygon], first: int, end: int, grid: Grid) -> Iterator[tuple[int, ...]]:
    """The edges that cross the rows of samples from ``first`` to ``end``.

    Each is the first and the last row, the second exclusive, the x and y of its upper end, how
    far it falls, how far to the right it goes meanwhile, and 1 or, if it is drawn upwards, -1.
    """
    across, down = grid.columns, grid.rows
    for polygon in figures:
        x1, y1 = polygon[-1]
        x1, y1 = (x1 + 8) * across, (y1 + 8) * down
        for x, y in polygon:
            x2, y2 = (x + 8) * across, (y + 8) * down
            if y1 < y2:
                start, stop = max(y1 + 15 >> 4, first), min(y2 + 15 >> 4, end)
                if start < stop:
                    yield start, stop, x1, y1, y2 - y1, x2 - x1, 1
            else:
                start, stop = max(y2 + 15 >> 4, first), min(y1 + 15 >> 4, end)
                if start < stop:
                    yield start, stop, x2, y2, y1 - y2, x1 - x2, -1
            x1, y1 = x2, y2


class _Edges:
    """The edges of a shape while its rows of samples are gone through from the top."""

    def __init__(self, edges: Iterable[tuple[int, ...]], winding: bool, first: int, last: int):
        """``first`` and ``last`` are where the rows start and end."""
        self._winding, self._first, self._last = winding, first, last
        # Where each starts, its negated crossing with the next row, the divisor and step of that, its direction and end.
        self._pending: list[tuple[int, Edge]] = [
            (start, [-(x * fall + (16 * start - y) * run), 16 * fall, 16 * run, direction, stop])
            for start, stop, x, y, fall, run, direction in edges
        ]
        self._pending.sort(key=itemgetter(0), reverse=True)
        self._active: list[Edge] = []

    def following(self, row: int) -> int | None:
        """The first row from ``row`` on that has edges, or None."""
        if any(edge[4] > row for edge in self._active):
            return row
        return self._pending[-1][0] if self._pending else None

    def cross(self, row: int) -> tuple[list[tuple[int, int]], int]:
        """The parts of a row that are inside, and the first row below that may have others."""
        active, pending = [edge for edge in self._active if edge[4] > row], self._pending
        while pending and pending[-1][0] == row:
            active.append(pending.pop()[1])
        self._active = active
        charge_bitmap_work(EDGE_WORK * len(active))
        below = row + 1
        if active and not any(edge[2] for edge in active):
            # Nothing but upright edges: the next rows are like this one.
            below = min(edge[4] for edge in active)
            if pending:
                below = min(below, pending[-1][0])
        if self._winding and len(active) > 2:
            parts = _inside(sorted((-(edge[0] // edge[1]), edge[3]) for edge in active))
        else:
            ends = sorted([-(edge[0] // edge[1]) for edge in active])
            parts = zip(ends[::2], ends[1::2], strict=True)
        first, last = self._first, self._last
        for edge in active:
            edge[0] -= edge[2]
        return [
            (max(start, first), min(end, last)) for start, end in parts if start < end and start < last and end > first
        ], below


class _ManyEdges(_Edges):
    """The same for a shape that may have millions of edges, each kept as four numbers in a row of them.

    They are its x and y, how far it falls, negative for one that is drawn upwards, and how far to the right it goes.
    """

    def __init__(self, edges: Iterable[tuple[int, ...]], winding: bool, first: int, last: int):
        self._winding, self._first, self._last = winding, first, last
        self._active = array("q")
        self._starting: dict[int, array] = {}
        self._ends: set[int] = set()
        for start, stop, x, y, fall, run, direction in edges:
            if start not in self._starting:
                self._starting[start] = array("q")
            self._starting[start].extend((x, y, fall * direction, run))
            self._ends.add(stop)
        self._starts = sorted(self._starting, reverse=True)
        self._end = max(self._ends, default=0)

    def _leave(self, row: int) -> None:
        """Forget the edges that end above a row."""
        if row in self._ends:
            self._ends.remove(row)
            edges = _fours(self._active) if row < self._end else ()
            self._active = array(
                "q", chain.from_iterable(edge for edge in edges if edge[1] + abs(edge[2]) + 15 >> 4 > row)
            )

    def following(self, row: int) -> int | None:
        self._leave(row)
        if self._active:
            return row
        return self._starts[-1] if self._starts else None

    def cross(self, row: int) -> tuple[list[tuple[int, int]], int]:
        self._leave(row)
        if self._starts and self._starts[-1] == row:
            self._active += self._starting.pop(self._starts.pop())
        active, first, last = self._active, self._first, self._last
        charge_bitmap_work(EDGE_WORK * (len(active) // 4))
        turns: dict[int, int] = {}  # What the winding changes by at each place.
        for x, y, fall, run in _fours(active):
            direction = 1
            if fall < 0:
                fall, direction = -fall, -1
            at = -((-x * fall - (16 * row - y) * run) // (16 * fall))
            if at < first:
                at = first
            elif at > last:
                at = last
            turns[at] = turns.get(at, 0) + direction
        counted = -1 if self._winding else 1  # The bits of a winding number that count.
        parts = []
        winding = start = 0
        for at in sorted(turns):
            inside = winding & counted
            winding += turns[at]
            if not inside:
                start = at
            elif not winding & counted:
                parts.append((start, at))
        upright = active and not any(active[3::4])
        return parts, min(chain(self._ends, self._starts[-1:])) if upright else row + 1


def _fours(numbers: array) -> Iterator[tuple[int, int, int, int]]:
    values = iter(numbers)
    return zip(values, values, values, values, strict=True)


def _inside(crossings: list[tuple[int, int]]) -> Iterator[tuple[int, int]]:
    """The parts of a row inside by the winding rule, between crossings that are in order."""
    winding = start = 0
    for x, direction in crossings:
        if not winding:
            start = x
        winding += direction
        if not winding and start < x:
            yield start, x


def _cuts(parts: list[tuple[int, int]]) -> set[int]:
    """The pixels between which GDI+ ends one run and starts the next, though both are covered.

    It does where no row of samples reaches the edge between them.
    """
    cuts, reached = set(), None
    for start, end in sorted(parts):
        if reached is not None and start > reached and start >> 3 != reached >> 3:
            cuts.add(start >> 3)
        reached = end if reached is None else max(reached, end)
    return cuts


def coverage(
    figures: Iterable[Polygon], winding: bool, clip: Clip, grid: Grid, *, numbered: bool = False
) -> Iterator[Coverage | NumberedCoverage]:
    """Runs of pixels with one coverage, by row and column. Pixels without any are left out.

    GDI+ asks a brush for longer runs, of different coverage. With ``numbered``
    each item ends with the number of the run in its row that it is a part of.
    The figures are read at once, and the runs found as they are read.
    """
    if grid == WHOLE_PIXELS:
        rows = ((*span, 1, NO_CUTS) for span in fill(figures, winding, clip))
    elif clip[0] >= clip[2]:
        rows = iter(())
    else:
        left, top, right, bottom = clip
        figures, many = gathered(figures, FEW_EDGES)
        edges = _edges(figures, top * grid.rows, bottom * grid.rows, grid)
        across = left * grid.columns, right * grid.columns
        edges = _ManyEdges(edges, winding, *across) if many else _Edges(edges, winding, *across)
        rows = _rows(edges, top * grid.rows, grid.rows, cuts=numbered)
    return _numbered(rows) if numbered else (item[:4] for item in rows)


type Row = tuple[int, int, int, int, set[int]]  # An item of ``coverage``, and the cuts of its row.


def _numbered(rows: Iterator[Row]) -> Iterator[NumberedCoverage]:
    number = row = column = 0
    for y, start, end, covered, cuts in rows:
        if y != row or start != column:
            number += 1
        row, column = y, end
        for cut in sorted(cut for cut in cuts if start <= cut < end):
            if cut > start:
                yield y, start, cut, covered, number
            start = cut
            number += 1
        yield y, start, end, covered, number


def _rows(edges: _Edges, row: int, down: int, *, cuts: bool) -> Iterator[Row]:
    """The items from a row of samples on, of which each pixel has ``down``. Without ``cuts`` those are left out."""
    runs: list[tuple[int, int, int]] = []
    row_cuts = NO_CUTS
    steady = row  # The runs stay the same for rows of samples before this one.
    while (following := edges.following(row)) is not None:
        row = max(row, following // down * down)
        if row + down > steady:
            # How the covered part of a pixel differs from that of the one before.
            changes: dict[int, int] = {}
            covered_parts: list[tuple[int, int]] = []
            sample = row
            while sample < row + down:
                parts, below = edges.cross(sample)
                count = min(below, row + down) - sample
                if count == down:
                    steady = below
                for start, end in parts:
                    pixel, part = start >> 3, (start & 7) * count
                    changes[pixel] = changes.get(pixel, 0) + 8 * count - part
                    changes[pixel + 1] = changes.get(pixel + 1, 0) + part
                    pixel, part = end >> 3, (end & 7) * count
                    changes[pixel] = changes.get(pixel, 0) - 8 * count + part
                    changes[pixel + 1] = changes.get(pixel + 1, 0) - part
                if cuts:
                    covered_parts += parts
                sample += count
            runs = []
            covered = start = 0
            for pixel in sorted(changes):
                if change := changes[pixel]:
                    if covered:
                        runs.append((start, pixel, covered))
                    covered += change
                    start = pixel
            if cuts:
                row_cuts = _cuts(covered_parts)
        y = row // down
        for start, end, covered in runs:
            yield y, start, end, covered, row_cuts
        row += down
