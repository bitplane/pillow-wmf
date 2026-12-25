"""Where GDI+ puts the images of a dual file, and the bitmaps, paths and regions that it makes for them."""

from collections.abc import Callable, Iterable
from dataclasses import replace
from struct import unpack

from ..budget import charge_canvas
from .areas import Box
from .clipping import Combined, Figures, Shape, Tree, mapped_rectangle, moved_rectangle
from .constants import InterpolationMode, PathPointFlag, RegionNodeType, WrapMode
from .coordinates import SHIFTED, Coordinates
from .dual_bitmaps import Rows, mapped, opaque, straight
from .encodings import PathTypes, Points
from .image_drawing import draw_image
from .image_geometry import Extent
from .objects import ImageAttributes
from .outline import path_outline, rectangle
from .paths import Path
from .pixels import PixelSource
from .regions import Region
from .single import EPSILON, IDENTITY, Matrix, PointF, RectF, add, divide, f32, rounded, sub

LARGE = 1.05  # Pixels of the target across one of the image, from which GDI's blocks look different.


def cut_axis(length: int, first: int, last: int, size: int) -> tuple[int, int]:
    """What stays of a destination if the source, from ``first`` to ``last``, is cut to an image of a size.

    The length is negative if the image is mirrored. Returns the distance to
    the first pixel that stays, and the length from there on, without the parts
    of a pixel. The singles of GDI+ can be a little less than a whole number.
    """
    whole, before, kept = last - first, max(-first, 0), min(last, size) - max(first, 0)
    if kept == whole:
        return 0, length
    return int(-f32(-before * divide(length, whole))), int(f32(divide(kept, whole) * length))


def same_size(matrix: Matrix) -> bool:
    """Whether a pixel stays a pixel, though the image may be mirrored or turned by quarters."""
    m11, m12, m21, m22 = (abs(factor) for factor in (matrix.m11, matrix.m12, matrix.m21, matrix.m22))
    scales, others = ((m11, m22), (m12, m21)) if m11 > m12 else ((m12, m21), (m11, m22))
    return not any(others) and all(abs(scale - 1) < EPSILON for scale in scales)


def dither_start(
    columns: tuple[int, int, int], across: bool, lines: tuple[int, int, int], down: bool, *, turned: bool
) -> tuple[int, int] | None:
    """The first column and row of the dither of an image that GDI+ has mirrored ``across``, ``down`` or not at all.

    Both axes are the first and the last pixel to show and the size of the
    image. The dither belongs to the whole image. None where its choice is unknown.
    """
    (left, right, width), (top, bottom, height) = columns, lines
    if turned and (left, top, right, bottom) != (0, 0, width, height) or across and top and not down:
        return None
    return width - right if across else left, height - bottom if down else top


class Cells:
    """A bitmap to draw an image on, transparent at first."""

    def __init__(self, width: int, height: int):
        charge_canvas(width * height)
        self.width, self.height = width, height
        self.rows = [[0] * width for _ in range(height)]
        self.runs: list[tuple[int, int, int]] = []  # What the image covers: the row, the first column and the end.

    def blend(self, x: int, y: int, pixels: bytes) -> None:
        end = x + len(pixels) // 4
        self.rows[y][x:end] = unpack(f"<{end - x}I", pixels)
        self.runs.append((y, x, end))

    def copied_rows(self, copied: Callable[[int], int]) -> Rows:
        """What each pixel of the image becomes, and nothing beside it."""
        rows = [[0] * self.width for _ in range(self.height)]
        for y, start, end in self.runs:
            rows[y][start:end] = map(copied, self.rows[y][start:end])
        return rows

    def straight_rows(self) -> Rows:
        if opaque(self.rows):
            return self.rows
        return mapped(lambda pixel: pixel & 0xFF000000 | straight(pixel), self.rows)


def _enlarged(first: float, second: float) -> float:
    """How much larger one axis of an image becomes, or 1 if it doesn't. GDI+ leaves that to GDI."""
    return max(abs(first), abs(second), 1.0)


def enlarged_visibly(matrix: Matrix) -> bool:
    """Whether what GDI+ leaves to GDI in turning an image shows, as edges in steps of its large pixels."""
    return max(_enlarged(matrix.m11, matrix.m12), _enlarged(matrix.m22, matrix.m21)) > LARGE


def turned_rows(
    image: PixelSource,
    area: Extent,
    matrix: Matrix,
    attributes: ImageAttributes | None,
    *,
    pixel_offset: int,
) -> Rows:
    """The pixels of an image that is turned but not enlarged, which GDI only has to stretch.

    ``area`` is in pixels and has positive sizes.
    """
    across, down = _enlarged(matrix.m11, matrix.m12), _enlarged(matrix.m22, matrix.m21)
    small = Matrix(matrix.m11 / across, matrix.m12 / across, matrix.m21 / down, matrix.m22 / down)
    corners = small.transform(area.corners)
    left, top = (min(axis) for axis in zip(*corners, strict=True))
    right, bottom = (max(axis) for axis in zip(*corners, strict=True))
    cells = Cells(rounded(right - left) + 1, rounded(bottom - top) + 1)
    move = 0.5 if pixel_offset in SHIFTED else 0.0
    first, second, _, last = corners
    # GDI+ moves the image to its place and back, in single precision.
    places = Matrix(small.m11, small.m12, small.m21, small.m22, matrix.dx, matrix.dy).transform(area.corners)
    moved = (
        sub(sub(at, min(axis)), move)
        for at, axis in zip((matrix.dx, matrix.dy), zip(*places, strict=True), strict=True)
    )
    # GDI+ mirrors the image beyond its edges, whatever the attributes say.
    attributes = replace(attributes or ImageAttributes(WrapMode.CLAMP), wrap_mode=WrapMode.TILE_FLIP_XY)
    draw_image(
        cells,
        image,
        area,
        (first, second, last),
        world_to_device=Matrix(1.0, 0.0, 0.0, 1.0, *moved),
        interpolation=InterpolationMode.BILINEAR,
        attributes=attributes,
        pixel_offset=pixel_offset,
    )
    return cells.straight_rows()


def image_cells(
    image: PixelSource,
    source: RectF,
    place: RectF | tuple[PointF, PointF, PointF],
    box: Box,
    coordinates: Coordinates,
    **how,
) -> Cells:
    """The pixels of an image as its record draws them, in a box of the target."""
    left, top, right, bottom = box
    cells = Cells(right - left, bottom - top)
    matrix = coordinates.matrix.translated(-left, -top, append=True)
    draw_image(cells, image, source, place, world_to_device=matrix, pixel_offset=coordinates.pixel_offset, **how)
    return cells


# The clip around a turned image


def parallelogram(destination: RectF | tuple[PointF, PointF, PointF], matrix: Matrix, *, shifted: bool) -> Path:
    """The destination as GDI+ clips to it, ``shifted`` by half a pixel in the modes that also move the drawing."""
    if len(destination) == 4:
        x, y, width, height = destination
        first, second, third = (x, y), (add(x, width), y), (x, add(y, height))
    else:
        first, second, third = destination
    corners = [
        first,
        second,
        tuple(add(b, sub(c, a)) for a, b, c in zip(first, second, third, strict=True)),
        third,
    ]
    if shifted and (back := replace(matrix, dx=0.0, dy=0.0).inverse()) is not None:
        ((across, down),) = back.transform([(-0.5, -0.5)])
        corners = [(add(x, across), add(y, down)) for x, y in corners]
    return _path(corners, (0, 1, 1, 1 | PathPointFlag.CLOSE))


def _path(points: Iterable[PointF], types: Iterable[int], winding: bool = False) -> Path:
    return Path(Points.floats(points), PathTypes.plain(types), winding=winding)


def shape_region(shape: Shape, back: Matrix) -> Region:
    """A clip as a region object, whose coordinates ``back`` takes from pixels."""
    later = []
    while isinstance(shape, Combined):
        later.append((shape.mode, shape.last))
        shape = shape.before
    region = _part(shape, back)
    for mode, last in reversed(later):
        region = Region.combined(mode, region, _part(last, back))
    return region


def _part(shape: Shape, back: Matrix) -> Region:
    match shape:
        case RegionNodeType.EMPTY:
            return Region.empty()
        case RegionNodeType.INFINITE:
            return Region.infinite()
        case Figures():
            return _figures(shape, back)
        case Tree(region, matrix, moves):
            nodes = [_leaf(node, matrix, moves, back) if node.leaf else (node,) for node in region.nodes]
            return Region(tuple(node for part in nodes for node in part))
    return _rectangle(shape, back)


def _leaf(node, matrix: Matrix, moves: tuple[PointF, ...], back: Matrix) -> tuple:
    if node.type == RegionNodeType.PATH:
        return _figures(Figures(path_outline(node.value), matrix, moves), back).nodes
    if node.type != RegionNodeType.RECT:
        return (node,)
    if not matrix.simple:
        return _figures(Figures(rectangle(node.value, closed=False), matrix, moves), back).nodes
    rect = mapped_rectangle(node.value, matrix)
    for move in moves:
        rect = moved_rectangle(rect, move)
    return _rectangle(rect, back).nodes


def _rectangle(rect: RectF, back: Matrix) -> Region:
    if back.simple:
        return Region.rect(*mapped_rectangle(rect, back))
    return _figures(Figures(rectangle(rect, closed=False), IDENTITY), back)


def _figures(figures: Figures, back: Matrix) -> Region:
    outline = figures.outline
    return Region.path(_path(back.transform(figures.points()), outline.types, outline.winding))
