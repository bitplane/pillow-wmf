"""Rectangles, and the transforms that GDI+ derives from them to place an image.

Everything is calculated as ``single`` describes, in GDI+'s order.
"""

from math import isfinite
from typing import NamedTuple

from .areas import Box
from .constants import PER_INCH, UnitType
from .coordinates import rectangle_transform
from .outline import transformed_box
from .pixels import REFERENCE_DPI
from .single import (
    EPSILON,
    IDENTITY,
    TRANSLATES,
    Matrix,
    PointF,
    add,
    divide,
    f32,
    floor_int,
    pixels_around,
    root,
    rounded,
    sub,
)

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
    """The scale and translation of an image. That of an empty source is the identity, where a container is not begun."""
    return rectangle_transform(source, destination) or IDENTITY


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


def whole_translation(matrix: Matrix) -> bool:
    return not matrix.kind & ~TRANSLATES and all(
        abs(sub(f32(rounded(offset)), offset)) <= WHOLE for offset in (matrix.dx, matrix.dy)
    )


def bounding_box(matrix: Matrix, rect: Extent) -> Extent:
    """Of a transformed rectangle."""
    return Extent(*transformed_box(rect.x, rect.y, rect.right, rect.bottom, matrix))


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
    per_inch = PER_INCH.get(unit, 1.0)  # A number that is no unit counts as inches here, unlike for a page.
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
        matrix = matrix.scaled(divide(1.0, across), divide(1.0, down), append=False)
    if area.width < 0:
        matrix = matrix.translated(-area.width, 0.0, append=False).scaled(-1.0, 1.0, append=False)
        area = Extent(area.right, area.y, -area.width, area.height)
    if area.height < 0:
        matrix = matrix.translated(0.0, -area.height, append=False).scaled(1.0, -1.0, append=False)
        area = Extent(area.x, area.bottom, area.width, -area.height)
    return area, matrix


def reaches(bounds: Extent, clip: Box) -> bool:
    """Whether an image with these bounds can show. GDI+ draws none that lies too far away."""
    if not all(isfinite(value) and abs(value) <= FARTHEST for value in bounds):
        return False
    left, top, right, bottom = pixels_around(bounds)
    return left < clip[2] and clip[0] < right and top < clip[3] and clip[1] < bottom
