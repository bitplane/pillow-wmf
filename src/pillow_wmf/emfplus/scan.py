"""Device outlines in 28.4 fixed point, and their aliased coverage.

Every fill and every stroke but the opaque one-pixel lines ends here. The
anti-aliased rasteriser starts from the same ``polygons``.
"""

from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Iterator

from ..geometry import CurveRules, Point, Polygon, charge_geometry_points, coverage_spans, flatten_cubic
from .outline import BEZIER, KIND, Builder, Outline
from .single import Matrix, add, f32, floor_int

type Clip = tuple[int, int, int, int]  # Left, top, right, bottom in pixels, the last two exclusive.
type Span = tuple[int, int, int]  # Row, first pixel, end.

# GDI+ flattens finer than GDI, and leaves a margin before it changes to 64-bit arithmetic.
CURVES = CurveRules(initial_error=0x6000, small_span=0x4000 - 16)
WINDING, ALTERNATE = 2, 1


def ceiling(value: float) -> int:
    """GDI+'s rounding: to the nearest sixteenth first, then up."""
    return (floor_int(add(f32(value * 16), 0.5)) + 15) >> 4


def fixed_points(outline: Outline, matrix: Matrix) -> list[Point]:
    """Points in sixteenths of a pixel, rounded as ``ceiling`` does."""
    mapped = matrix.times(16).mapper()
    return [(ceiling(x), ceiling(y)) for x, y in (mapped(*point) for point in outline.points)]


def _visible(control: list[Point], clip: Clip) -> bool:
    return all(
        min(point[axis] for point in control) - 16 < 16 * clip[axis + 2]
        and 16 * clip[axis] < max(point[axis] for point in control) + 16
        for axis in (0, 1)
    )


def polygons(outline: Outline, matrix: Matrix, clip: Clip | None = None) -> Iterator[tuple[Polygon, bool]]:
    """Each figure's vertices, and whether the path closes it. A curve outside ``clip`` is one line."""
    points = fixed_points(outline, matrix)
    for part in outline.figures():
        if part.first == part.last:
            continue
        vertices = [points[part.first]]
        index = part.first + 1
        while index <= part.last:
            if outline.types[index] & KIND != BEZIER:
                vertices.append(points[index])
                index += 1
                continue
            control = points[index - 1 : index + 3]
            if clip is None or _visible(control, clip):
                vertices += flatten_cubic(tuple(control), CURVES)
            else:
                vertices.append(control[-1])
            index += 3
        charge_geometry_points(len(vertices))
        yield vertices, part.closed


def flattened(outline: Outline, matrix: Matrix) -> Outline:
    """The transformed outline without curves. Flattening rounds every point to a sixteenth of a pixel."""
    if not outline.curved:
        return outline.transformed(matrix)
    builder = Builder()
    for vertices, closed in polygons(outline, matrix):
        builder.lines((f32(x) / 16, f32(y) / 16) for x, y in vertices)
        if closed:
            builder.close()
        builder.open = False
    return builder.outline(winding=outline.winding)


def fill(figures: Iterable[Polygon], winding: bool, clip: Clip) -> Iterator[Span]:
    """Spans of the pixels whose top left corner, or centre under a half-pixel offset, is inside."""
    return coverage_spans(tuple(figures), *clip, fill_mode=WINDING if winding else ALTERNATE)


def fill_outline(outline: Outline, matrix: Matrix, clip: Clip) -> Iterator[Span]:
    return fill([vertices for vertices, _ in polygons(outline, matrix, clip)], outline.winding, clip)


class Rows:
    """Spans that were ordered and without overlaps, to look up by row."""

    def __init__(self, spans: Iterable[Span]):
        self.rows: dict[int, tuple[list[int], list[int]]] = {}
        for y, start, end in spans:
            starts, ends = self.rows.setdefault(y, ([], []))
            starts.append(start)
            ends.append(end)

    def intersection(self, spans: Iterable[Span]) -> Iterator[Span]:
        for y, start, end in spans:
            starts, ends = self.rows.get(y, ((), ()))
            for index in range(bisect_right(ends, start), bisect_left(starts, end)):
                yield y, max(start, starts[index]), min(end, ends[index])


def union(parts: Iterable[Iterable[Span]]) -> Iterator[Span]:
    """All pixels of several span lists once, ordered."""
    pending = None
    for y, start, end in sorted(span for part in parts for span in part):
        if pending and pending[0] == y and start <= pending[2]:
            pending = y, pending[1], max(pending[2], end)
            continue
        if pending:
            yield pending
        pending = y, start, end
    if pending:
        yield pending
