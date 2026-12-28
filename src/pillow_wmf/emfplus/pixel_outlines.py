"""The path that GDI+ makes of a region's pixels.

An inset pen draws within its figure, for which GDI+ intersects the pixels of
two areas and turns the result back into a path. It does not only follow the
pixels: where an outline goes in steps of one pixel, it cuts their corners.
Only anti-aliasing shows that.
"""

from collections.abc import Iterable, Iterator
from itertools import groupby

from ..binary import ResourceLimitError
from ..budget import charge_painting
from ..geometry import Point, Polygon
from ..limits import DEFAULT_MAX_GEOMETRY_POINTS
from .areas import Area
from .scan import Span


class _Tracer:
    """Follows the boundaries of pixels that are given as ordered (top, bottom, spans)."""

    def __init__(self, bands: Iterable[tuple[int, int, Iterable[tuple[int, int]]]]):
        # Rows that are alike are one, as a boundary passes them without a corner.
        self.rows: list[tuple[int, int, list[int]]] = []
        count = 0
        for top, bottom, spans in bands:
            edges: list[int] = []
            for start, end in spans:
                if edges and edges[-1] == start:
                    edges[-1] = end
                else:
                    edges += start, end
            if self.rows and self.rows[-1][1] == top and self.rows[-1][2] == edges:
                self.rows[-1] = self.rows[-1][0], bottom, edges
                continue
            count += len(edges)
            if count > DEFAULT_MAX_GEOMETRY_POINTS:
                raise ResourceLimitError("Too many pixels in the outline of an inset pen")
            self.rows.append((top, bottom, edges))
        self.seen = [bytearray(len(edges)) for *_, edges in self.rows]

    @property
    def rectangle(self) -> bool:
        """Whether the pixels are one rectangle."""
        return len(self.rows) == 1 and len(self.rows[0][2]) == 2

    def outlines(self, *, turned: bool = False) -> Iterator[Polygon]:
        """The boundaries in the order of their first edges. Holes turn the same way as what is around them, unless they
        are ``turned``."""
        for row in range(len(self.rows)):
            for index in range(len(self.seen[row])):
                if not self.seen[row][index]:
                    outline = self._outline(row, index)
                    yield outline[::-1] if turned and index & 1 else outline

    def _joined(self, row: int, other: int) -> list[int] | None:
        """The edges of a row above or below, if there is one without a gap."""
        if 0 <= other < len(self.rows) and self.rows[min(row, other)][1] == self.rows[max(row, other)][0]:
            return self.rows[other][2]
        return None

    def _outline(self, first: int, start: int) -> Polygon:
        """One boundary, down its left side first. The inside of a hole counts as its left side."""
        side = start & 1
        row, index = first, start
        self.seen[row][index] = 1
        points = [(self.rows[row][2][index], self.rows[row][0])]

        def across(to: int, level: int) -> None:
            x = self.rows[row][2][index]
            if x != to:
                points.extend(((x, level), (to, level)))

        while True:
            step = 1
            while (below := self._joined(row, row + 1)) is not None:
                edges = self.rows[row][2]
                x, last = edges[index], len(below) - side - 1
                # The first edge further right, which belongs to the same side or to the other.
                found = side
                if below[side] <= x:
                    if x >= below[last]:
                        break
                    low = side
                    while (middle := last + low >> 1) != low:
                        if below[middle] <= x:
                            low = middle
                        else:
                            last = middle
                    found = last
                if found & 1 == side:
                    if edges[index + 1] <= below[found]:
                        break
                else:
                    if index > 0 and below[found - 1] < edges[index - 1]:
                        step = -1
                        break
                    found -= 1
                across(below[found], self.rows[row][1])
                row, index = row + 1, found
                self.seen[row][index] = 1
            _, y, edges = self.rows[row]
            points += (edges[index], y), (edges[index + step], y)
            index += step
            self.seen[row][index] = 1

            step = -1
            while row > first and (above := self._joined(row, row - 1)) is not None:
                edges = self.rows[row][2]
                x, last = edges[index], len(above) - side - 1
                # The last edge further left.
                found = last
                if x <= above[last]:
                    if x <= above[side]:
                        break
                    found = side
                    while (middle := last + found >> 1) != found:
                        if above[middle] < x:
                            found = middle
                        else:
                            last = middle
                if found & 1 != side:
                    if above[found] <= edges[index - 1]:
                        break
                elif index >= len(edges) - 1 or above[found + 1] <= edges[index + 1]:
                    found += 1
                else:
                    step = 1
                    break
                across(above[found], self.rows[row][0])
                row, index = row - 1, found
                self.seen[row][index] = 1
            y, _, edges = self.rows[row]
            points.append((edges[index], y))
            if row == first and index - 1 == start:
                return points
            points.append((edges[index + step], y))
            index += step
            self.seen[row][index] = 1


def _cut(points: Polygon) -> Polygon:
    """Leave out the corners of steps that are one pixel long, and points between equal steps."""
    count = len(points)

    def at(index: int) -> Point:
        return points[index] if index < count else points[0]

    kept = [points[0]]
    first = last = None
    index = 0  # Of the point before the step in question.
    upright = points[1][1] == points[2][1]  # Whether that step is.
    while index != count - 1:
        (x1, y1), (x2, y2), (x3, y3) = at(index), at(index + 1), at(index + 2)
        if upright:
            cut = y2 - y1 == 1 or (y2 - y1 > 1 and x3 - x2 == -1)
        else:
            cut = y3 < y2 and (x2 - x1 == 1 or y3 - y2 == -1)
        if cut and index + 1 == count - 1:
            break
        if cut:
            index += 2
        else:
            index += 1
            upright = not upright
        point = at(index)
        if first is None:
            first = point
        elif last is None:
            last = point
        else:
            if (point[0] - last[0], point[1] - last[1]) != (last[0] - first[0], last[1] - first[1]):
                kept.append(first)
                first = last
            last = point
    return [*kept, first, last]


def _joined(outline: Polygon) -> Polygon:
    """A closed outline without the points on straight lines. Only a slope that it begins with stays apart."""
    points = [point for point, _ in groupby(outline)]
    if len(points) > 1 and points[0] == points[-1]:
        points.pop()
    return [
        (x, y)
        for i, ((x0, y0), (x, y), (x1, y1)) in enumerate(
            zip(points[-1:] + points[:-1], points, points[1:] + points[:1], strict=True)
        )
        if (x - x0) * (y1 - y) != (x1 - x) * (y - y0) or i == 1 and x0 != x and y0 != y
    ]


def _turned(figures: list[Polygon]) -> list[Polygon]:
    """Reverse holes, for the winding rule. GDI+ finds them by the boxes around the figures.

    The figures come in the order of their upper edges, so only those that reach
    down to the next one can contain it, or be in it.
    """
    boxes = []
    for figure in figures:
        xs, ys = zip(*figure, strict=True)
        boxes.append((min(xs), min(ys), max(xs), max(ys)))

    def contains(outer, inner):
        return outer[0] <= inner[0] and outer[1] <= inner[1] and inner[2] <= outer[2] and inner[3] <= outer[3]

    hole = [False] * len(figures)
    active: list[int] = []
    for index, box in enumerate(boxes):
        active = [other for other in active if boxes[other][3] > box[1]]
        charge_painting(len(active))
        for other in active:
            if contains(box, boxes[other]):
                hole[other] = not hole[other]
            elif contains(boxes[other], box):
                hole[index] = not hole[index]
        active.append(index)
    return [figure[::-1] if turn else figure for figure, turn in zip(figures, hole, strict=True)]


def pixel_outlines(pixels: Area | Iterable[Span], *, winding: bool = True, cut: bool = False) -> list[Polygon]:
    """The figures in whole pixels, whose holes turn the other way for the winding rule.

    Of pixels that are ``cut`` off somewhere, the boxes don't tell which figures are holes, but their first edges do.
    """
    if isinstance(pixels, Area):
        tracer = _Tracer(pixels.bands_from(pixels.box[1]))
    else:
        rows = groupby(pixels, lambda span: span[0])
        tracer = _Tracer((y, y + 1, [(start, end) for _, start, end in row]) for y, row in rows)
    if not tracer.rows:
        return []
    if tracer.rectangle:
        top, bottom, (left, right) = tracer.rows[0]
        return [[(left, top), (right, top), (right, bottom), (left, bottom)]]
    figures = [_joined(_cut(outline)) for outline in tracer.outlines(turned=winding and cut)]
    return _turned(figures) if winding and not cut else figures
