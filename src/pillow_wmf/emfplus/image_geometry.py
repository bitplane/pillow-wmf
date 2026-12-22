"""Rectangles, and the transforms that GDI+ derives from them to place an image.

Everything is calculated as ``single`` describes, in GDI+'s order.
"""

from dataclasses import replace
from math import isfinite
from typing import NamedTuple

from .areas import Box
from .constants import PER_INCH, UnitType
from .pixels import REFERENCE_DPI
from .single import EPSILON, TOLERANCE, TRANSLATES, Matrix, PointF, add, divide, f32, floor_int, root, rounded, sub

WHOLE = 2.0**-6  # How far a whole translation may be from an integer.

FARTHEST = 2.0**30  # GDI+ draws nothing at or beyond larger device coordinates.

type Corners = tuple[PointF, PointF, PointF]


class Extent(NamedTuple):
    """Position and size, as GDI+ stores rectangles. Right and bottom edges are rounded sums."""

    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return add(self.x, self.width)

    @property
    def bottom(self) -> float:
        return add(self.y, self.height)

    @property
    def corners(self) -> tuple[PointF, PointF, PointF, PointF]:
        """Clockwise from the top left."""
        right, bottom = self.right, self.bottom
        return (self.x, self.y), (right, self.y), (right, bottom), (self.x, bottom)

    def moved(self, distance: float) -> "Extent":
        return self._replace(x=add(self.x, distance), y=add(self.y, distance))


def ceiling(value: float) -> int:
    return -floor_int(-value)


def between(source: Extent, destination: Extent) -> Matrix:
    """The scale and translation from one rectangle to another; the identity if the source is empty."""
    right, bottom = source.right, source.bottom
    if source.x == right or source.y == bottom:
        return Matrix()
    end_x, end_y = destination.right, destination.bottom
    m11 = divide(sub(end_x, destination.x), sub(right, source.x))
    m22 = divide(sub(end_y, destination.y), sub(bottom, source.y))
    return Matrix(m11=m11, m22=m22, dx=sub(end_x, f32(m11 * right)), dy=sub(end_y, f32(m22 * bottom)))


def onto(source: Extent, points: Corners) -> Matrix:
    """Takes the top left, top right and bottom left corner to three points; the identity if the source is empty.

    Products with both sizes occur before anything cancels out, so the result for one axis depends on the other one.
    """
    x, y, width, height = source
    constant = sub(f32(source.right * source.bottom), f32(y * x))
    determinant = add(constant, sub(f32(-height * x), f32(y * width)))
    if abs(determinant) < EPSILON:
        return Matrix()
    scale = divide(1.0, determinant)
    right, down = f32(-x * height), f32(-y * width)
    elements = []
    for first, second, third in zip(*points, strict=True):
        across = f32(add(f32(second * height), f32(first * -height)) * scale)
        along = f32(add(f32(third * width), f32(first * -width)) * scale)
        offset = f32(add(add(f32(second * right), f32(first * constant)), f32(third * down)) * scale)
        elements.append((across, along, offset))
    (m11, m21, dx), (m12, m22, dy) = elements
    return Matrix(m11, m12, m21, m22, dx, dy)


def turned(matrix: Matrix) -> bool:
    """Whether upright rectangles do not stay so."""
    return not matrix.simple


def determinant(matrix: Matrix) -> float:
    return sub(f32(matrix.m22 * matrix.m11), f32(matrix.m21 * matrix.m12))


def whole_translation(matrix: Matrix) -> bool:
    return not matrix.kind & ~TRANSLATES and all(
        abs(sub(f32(rounded(offset)), offset)) <= WHOLE for offset in (matrix.dx, matrix.dy)
    )


def translated_first(matrix: Matrix, x: float, y: float) -> Matrix:
    """A translation followed by a transform."""
    dx = add(matrix.dx, add(f32(x * matrix.m11), f32(y * matrix.m21)))
    dy = add(matrix.dy, add(f32(x * matrix.m12), f32(y * matrix.m22)))
    return replace(matrix, dx=dx, dy=dy)


def scaled_first(matrix: Matrix, x: float, y: float) -> Matrix:
    """A scale followed by a transform."""
    return replace(
        matrix, m11=f32(matrix.m11 * x), m12=f32(matrix.m12 * x), m21=f32(matrix.m21 * y), m22=f32(matrix.m22 * y)
    )


def bounding_box(matrix: Matrix, rect: Extent) -> Extent:
    """Of a transformed rectangle. Sizes below ``TOLERANCE`` become zero."""
    xs, ys = zip(*matrix.transform(rect.corners), strict=True)
    left, top = min(xs), min(ys)
    sizes = sub(max(xs), left), sub(max(ys), top)
    return Extent(left, top, *(size if size > TOLERANCE else 0.0 for size in sizes))


def without_last_pixel(source: Extent, matrix: Matrix) -> Matrix:
    """A transform of ``source`` that leaves a pixel off its right and bottom, before and after."""
    if source.width <= 1 or source.height <= 1:
        return matrix
    start, right, _, below = matrix.transform(source.corners)
    ends = []
    for corner in (right, below):
        across, down = sub(corner[0], start[0]), sub(corner[1], start[1])
        length = root(add(f32(across * across), f32(down * down)))
        if not length > 1:
            return matrix
        part = divide(sub(length, 1), length)
        ends.append((add(f32(part * across), start[0]), add(f32(part * down), start[1])))
    return onto(source._replace(width=sub(source.width, 1), height=sub(source.height, 1)), (start, *ends))


def _units_to_pixels(unit: int, dpi: tuple[float, float]) -> tuple[float, float]:
    per_inch = PER_INCH.get(unit, 1.0)
    return divide(f32(dpi[0]), per_inch), divide(f32(dpi[1]), per_inch)


def source_to_world(
    source: tuple[float, float, float, float],
    destination: tuple[float, float, float, float] | tuple[PointF, PointF, PointF],
    unit: int = UnitType.PIXEL,
    dpi: tuple[float, float] = REFERENCE_DPI,
) -> tuple[Extent, Matrix]:
    """The source rectangle in pixels, with positive sizes, and its transform to world units.

    It places metafiles as well as bitmaps: GDI+ plays an embedded metafile
    with this transform in front of the world transform, from the source
    rectangle onto itself.
    """
    area = Extent(*map(f32, source))
    if len(destination) == 4:
        matrix = between(area, Extent(*map(f32, destination)))
        x, y, width, height = area
        if width < 0:
            x, width = area.right, -width
        if height < 0:
            y, height = area.bottom, -height
        area = Extent(x, y, width, height)
    else:
        matrix = onto(area, tuple((f32(x), f32(y)) for x, y in destination))
    if unit not in (UnitType.WORLD, UnitType.DISPLAY, UnitType.PIXEL):
        across, down = _units_to_pixels(unit, dpi)
        x, y, width, height = area
        area = Extent(f32(x * across), f32(y * down), f32(width * across), f32(height * down))
        matrix = scaled_first(matrix, divide(1.0, across), divide(1.0, down))
    if area.width < 0:
        matrix = scaled_first(translated_first(matrix, -area.width, 0.0), -1.0, 1.0)
        area = Extent(area.right, area.y, -area.width, area.height)
    if area.height < 0:
        matrix = scaled_first(translated_first(matrix, 0.0, -area.height), 1.0, -1.0)
        area = Extent(area.x, area.bottom, area.width, -area.height)
    return area, matrix


def reaches(bounds: Extent, clip: Box) -> bool:
    """Whether an image with these bounds can show. GDI+ draws none that lies too far away."""
    if not all(isfinite(value) and abs(value) <= FARTHEST for value in bounds):
        return False
    left, top = floor_int(bounds.x), floor_int(bounds.y)
    right, bottom = ceiling(bounds.right) + 1, ceiling(bounds.bottom) + 1
    return left < clip[2] and clip[0] < right and top < clip[3] and clip[1] < bottom
