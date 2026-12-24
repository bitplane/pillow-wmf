"""Device outlines in 28.4 fixed point, and their aliased coverage.

Every fill and every stroke but the opaque one-pixel lines ends here. The
anti-aliased rasteriser starts from the same ``polygons``.
"""

from collections.abc import Iterable, Iterator
from itertools import starmap

from ..budget import charge_geometry_points, hold_memory
from ..constants import ALTERNATE, WINDING
from ..geometry import CurveRules, Point, Polygon, coverage_spans, flatten_cubic, kept, stretch
from .outline import BEZIER, CLOSE, KIND, LINE, START, Figure, Outline
from .single import Matrix, f32, pixel_edge

type Clip = tuple[int, int, int, int]  # Left, top, right, bottom in pixels, the last two exclusive.
type Span = tuple[int, int, int]  # Row, first pixel, end.

# GDI+ flattens finer than GDI, and leaves a margin before it changes to 64-bit arithmetic.
CURVES = CurveRules(initial_error=0x6000, small_span=0x4000 - 16)
FLAT_POINT_BYTES = 32  # Of each that curves are flattened to.


def fixed_points(outline: Outline, matrix: Matrix) -> Polygon:
    """Points in sixteenths of a pixel, rounded as ``pixel_edge`` does."""
    mapped = matrix.times(16).mapper()
    return kept(((pixel_edge(x), pixel_edge(y)) for x, y in starmap(mapped, outline.points)), "i")


def _visible(control: Polygon, clip: Clip) -> bool:
    return all(
        min(point[axis] for point in control) - 16 < 16 * clip[axis + 2]
        and 16 * clip[axis] < max(point[axis] for point in control) + 16
        for axis in (0, 1)
    )


def polygons(outline: Outline, matrix: Matrix, clip: Clip | None = None) -> Iterator[tuple[Polygon, bool]]:
    """Each figure's vertices, and whether the path closes it. A curve outside ``clip`` is one line, and a large one is walked only near it."""
    points = fixed_points(outline, matrix)
    if outline.curved:
        figures = (
            (kept(_vertices(points, outline.types, part, clip), "i"), part.closed)
            for part in outline.figures()
            if part.first != part.last
        )
    else:
        figures = straight(points, outline)
    for vertices, closed in figures:
        charge_geometry_points(len(vertices))
        yield vertices, closed


def straight(points: Polygon, outline: Outline) -> Iterator[tuple[Polygon, bool]]:
    """The ``polygons`` of an outline without curves, from its ``fixed_points``."""
    for part in outline.figures():
        if part.first != part.last:
            yield stretch(points, part.first, part.last + 1), part.closed


def _vertices(points: Polygon, types: bytes, part: Figure, clip: Clip | None) -> Iterator[Point]:
    box = None if clip is None else (16 * clip[0] - 32, 16 * clip[1] - 32, 16 * clip[2] + 32, 16 * clip[3] + 32)
    yield points[part.first]
    index = part.first + 1
    while index <= part.last:
        if types[index] & KIND != BEZIER:
            yield points[index]
            index += 1
            continue
        control = points[index - 1 : index + 3]
        if clip is None or _visible(control, clip):
            yield from flatten_cubic(control, CURVES, visible=box)
        else:
            yield control[-1]
        index += 3


def flattened(outline: Outline, matrix: Matrix, clip: Clip | None = None) -> Outline:
    """The transformed outline without curves. Flattening rounds every point to a sixteenth of a pixel.

    Curves are flattened only near ``clip``, as for ``polygons``.
    """
    if not outline.curved:
        return outline.transformed(matrix)
    types = bytearray()

    def points():
        held = 0
        for vertices, closed in polygons(outline, matrix, clip):
            held += len(vertices)
            hold_memory(FLAT_POINT_BYTES * held)
            types.append(START)
            types.extend(bytes((LINE,)) * (len(vertices) - 1))
            if closed:
                types[-1] |= CLOSE
            yield from ((f32(x) / 16, f32(y) / 16) for x, y in vertices)

    return Outline(kept(points(), "f"), bytes(types), outline.winding)


def fill(figures: Iterable[Polygon], winding: bool, clip: Clip) -> Iterator[Span]:
    """Spans of the pixels whose top left corner, or centre under a half-pixel offset, is inside."""
    return coverage_spans(figures, *clip, fill_mode=WINDING if winding else ALTERNATE)
