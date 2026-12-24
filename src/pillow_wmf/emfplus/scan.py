"""Device outlines in 28.4 fixed point, and their aliased coverage.

Every fill and every stroke but the opaque one-pixel lines ends here. The
anti-aliased rasteriser starts from the same ``polygons``.
"""

from collections.abc import Iterable, Iterator
from itertools import starmap

from ..budget import charge_geometry_points
from ..constants import ALTERNATE, WINDING
from ..geometry import SHORT_PATH, CurveRules, Point, Polygon, coverage_spans, flatten_cubic, stretch
from ..points import PointArray
from .outline import BEZIER, KIND, Builder, Outline
from .single import Matrix, f32, pixel_edge

type Clip = tuple[int, int, int, int]  # Left, top, right, bottom in pixels, the last two exclusive.
type Span = tuple[int, int, int]  # Row, first pixel, end.

# GDI+ flattens finer than GDI, and leaves a margin before it changes to 64-bit arithmetic.
CURVES = CurveRules(initial_error=0x6000, small_span=0x4000 - 16)


def fixed_points(outline: Outline, matrix: Matrix) -> Polygon:
    """Points in sixteenths of a pixel, rounded as ``pixel_edge`` does."""
    mapped = matrix.times(16).mapper()
    points = ((pixel_edge(x), pixel_edge(y)) for x, y in starmap(mapped, outline.points))
    return PointArray(points, "q") if len(outline.points) > SHORT_PATH else list(points)


def _visible(control: list[Point], clip: Clip) -> bool:
    return all(
        min(point[axis] for point in control) - 16 < 16 * clip[axis + 2]
        and 16 * clip[axis] < max(point[axis] for point in control) + 16
        for axis in (0, 1)
    )


def polygons(outline: Outline, matrix: Matrix, clip: Clip | None = None) -> Iterator[tuple[Polygon, bool]]:
    """Each figure's vertices, and whether the path closes it. A curve outside ``clip`` is one line, and a large one is walked only near it."""
    points = fixed_points(outline, matrix)
    curved = outline.curved
    for part in outline.figures():
        if part.first == part.last:
            continue
        if not curved:
            charge_geometry_points(part.last + 1 - part.first)
            yield stretch(points, part.first, part.last + 1), part.closed
            continue
        vertices = [points[part.first]]
        index = part.first + 1
        while index <= part.last:
            if outline.types[index] & KIND != BEZIER:
                vertices.append(points[index])
                index += 1
                continue
            control = points[index - 1 : index + 3]
            if clip is None:
                vertices += flatten_cubic(tuple(control), CURVES)
            elif _visible(control, clip):
                box = (16 * clip[0] - 32, 16 * clip[1] - 32, 16 * clip[2] + 32, 16 * clip[3] + 32)
                vertices += flatten_cubic(tuple(control), CURVES, visible=box)
            else:
                vertices.append(control[-1])
            index += 3
        charge_geometry_points(len(vertices))
        yield vertices, part.closed


def flattened(outline: Outline, matrix: Matrix, clip: Clip | None = None) -> Outline:
    """The transformed outline without curves. Flattening rounds every point to a sixteenth of a pixel.

    Curves are flattened only near ``clip``, as for ``polygons``.
    """
    if not outline.curved:
        return outline.transformed(matrix)
    builder = Builder()
    for vertices, closed in polygons(outline, matrix, clip):
        builder.lines((f32(x) / 16, f32(y) / 16) for x, y in vertices)
        if closed:
            builder.close()
        builder.open = False
    return builder.outline(winding=outline.winding)


def fill(figures: Iterable[Polygon], winding: bool, clip: Clip) -> Iterator[Span]:
    """Spans of the pixels whose top left corner, or centre under a half-pixel offset, is inside."""
    return coverage_spans(tuple(figures), *clip, fill_mode=WINDING if winding else ALTERNATE)
