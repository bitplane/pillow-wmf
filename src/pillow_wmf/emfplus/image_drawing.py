"""DrawImage and DrawImagePoints as GDI+ draws them on a bitmap.

``draw_image`` takes a decoded image, its source rectangle, the destination
and the state that matters, and hands rows of pixels to a target. It knows
nothing of records. The parts are separate: ``pixels`` and ``image_files``
decode, ``sampling`` and ``reduction`` filter, and the target blends.
"""

from collections.abc import Iterable, Iterator
from dataclasses import replace
from functools import lru_cache, partial
from math import isfinite
from typing import Protocol

from ..binary import ResourceLimitError
from ..geometry import coverage_spans
from ..numeric import float32
from .areas import Area
from .constants import InterpolationMode, PixelOffsetMode, UnitType, WrapMode
from .effects import Effect
from .image_effects import apply
from .image_geometry import (
    Corners,
    Rect,
    between,
    bounding_box,
    ceiling,
    determinant,
    onto,
    rounded,
    scaled_first,
    translated_first,
    turned,
    whole_translation,
)
from .objects import ImageAttributes
from .pixels import REFERENCE_DPI, ROW_CACHE, BlankPixels, CroppedRows, PixelSource, TurnedPixels, color_bytes
from .red_eye import Memory
from .reduction import ReducedRows
from .sampling import (
    SHARP_CUBIC,
    TENT,
    BicubicSampler,
    BilinearSampler,
    CopySampler,
    NearestSampler,
    Sampler,
    StretchSampler,
    Tiles,
)
from .single import (
    EPSILON,
    IDENTITY,
    Matrix,
    PointF,
    add,
    divide,
    f32,
    floor_int,
    root,
    sub,
)

FARTHEST = 2.0**30  # GDI+ draws nothing at or beyond larger device coordinates.
REDUCED_FROM = 420  # Source pixels on one side.
LARGEST_REDUCTION = 255
SMALLEST_RATIO = float32(1 / LARGEST_REDUCTION)
LARGEST_BITMAP = 0x7FFFF000  # Bytes.
LARGEST_DIMENSION = 0x1FFFFFF
LONGEST_RUN = 1 << 20
PREFILTERED = (InterpolationMode.HIGH_QUALITY_BILINEAR, InterpolationMode.HIGH_QUALITY_BICUBIC)
CENTERED = (PixelOffsetMode.HIGH_QUALITY, PixelOffsetMode.HALF)
# How AnalyzeRotateFlip names them: the linear elements of a matrix, and whether
# the image's axes are exchanged, then mirrored horizontally and vertically.
TURNS = {
    (0, 1, -1, 0): (True, True, False),
    (-1, 0, 0, -1): (False, True, True),
    (0, -1, 1, 0): (True, False, True),
    (-1, 0, 0, 1): (False, True, False),
    (0, 1, 1, 0): (True, False, False),
    (1, 0, 0, -1): (False, False, True),
    (0, -1, -1, 0): (True, True, True),
}

Box = tuple[int, int, int, int]


class Target(Protocol):
    """Where the pixels go. ``blend`` gets a run of premultiplied BGRA pixels within the clip."""

    width: int
    height: int

    def blend(self, x: int, y: int, pixels: bytes) -> None: ...


class Clip(Protocol):
    """The visible region, as an ``Area`` is. The edges of its ``box`` can change how the rows near them are filtered."""

    box: Box  # Left, top, right, bottom.

    def runs(self, y: int, left: int, right: int) -> Iterable[tuple[int, int]]: ...


def draw_image(
    target: Target,
    image: PixelSource,
    source: tuple[float, float, float, float],
    destination: tuple[float, float, float, float] | tuple[PointF, PointF, PointF],
    *,
    unit: int = UnitType.PIXEL,
    world_to_device: Matrix = IDENTITY,
    interpolation: int = InterpolationMode.BILINEAR,
    pixel_offset: int = PixelOffsetMode.DEFAULT,
    attributes: ImageAttributes | None = None,
    clip: Clip | None = None,
    effect: Effect | None = None,
    shown: Box | None = None,
    red_eyes: Memory | None = None,
) -> None:
    """Draw part of an image into a rectangle, or into the parallelogram of three points.

    ``destination`` has either a rectangle's x, y, width and height, or the
    points of the source's top left, top right and bottom left corner, in
    world units. ``world_to_device`` includes the page transform and, in the
    pixel offset modes HALF and HIGH_QUALITY, the translation by -0.5 device
    pixels that GDI+ adds. ``interpolation`` is the mode as the record has it.
    ``effect`` is one with valid parameters, for an image with straight rows.
    ``shown`` is for a caller that needs only these pixels of the target. The
    others are not drawn, but unlike a clip this does not affect the filters.
    ``red_eyes`` is what earlier red-eye corrections of the picture left.
    """
    area, matrix = placement(source, destination, unit, image.dpi)
    clip = clip if clip is not None else Area((0, 0, target.width, target.height))
    preparation = _Preparation(clip.box, world_to_device, interpolation, pixel_offset in CENTERED)
    if effect is not None:
        # GDI+ draws the changed part as if it were the image. It finds out twice whether that can be seen.
        area, matrix = preparation.centered(area, matrix)
        if not preparation.visible(area, matrix) or (changed := apply(effect, image, area, red_eyes)) is None:
            return
        image, left, top = changed
        area = area._replace(x=add(area.x, -left), y=add(area.y, -top))
        matrix = translated_first(matrix, float(left), float(top))
    drawing = preparation.prepare(image, area, matrix, attributes)
    if drawing is not None:
        for y, left, right in drawing.rows(clip.box):
            for begin, end in clip.runs(y, left, right):
                if shown is None:
                    target.blend(begin, y, drawing.sampler.span(y, begin, end))
                    continue
                first, last = max(begin, shown[0]), min(end, shown[2])
                if first < last and shown[1] <= y < shown[3]:
                    target.blend(first, y, drawing.sampler.part(y, begin, end, first, last))


def placement(
    source: tuple[float, float, float, float],
    destination: tuple[float, float, float, float] | tuple[PointF, PointF, PointF],
    unit: int = UnitType.PIXEL,
    dpi: tuple[float, float] = REFERENCE_DPI,
) -> tuple[Rect, Matrix]:
    """The source rectangle in pixels, with positive sizes, and its transform to world units.

    It places metafiles as well as bitmaps: GDI+ plays an embedded metafile
    with this transform in front of the world transform, from the source
    rectangle onto itself.
    """
    area = Rect(*map(f32, source))
    if len(destination) == 4:
        matrix = between(area, Rect(*map(f32, destination)))
        x, y, width, height = area
        if width < 0:
            x, width = area.right, -width
        if height < 0:
            y, height = area.bottom, -height
        area = Rect(x, y, width, height)
    else:
        matrix = onto(area, tuple((f32(x), f32(y)) for x, y in destination))
    if unit not in (UnitType.WORLD, UnitType.DISPLAY, UnitType.PIXEL):
        across, down = _units_to_pixels(unit, dpi)
        x, y, width, height = area
        area = Rect(f32(x * across), f32(y * down), f32(width * across), f32(height * down))
        matrix = scaled_first(matrix, divide(1.0, across), divide(1.0, down))
    if area.width < 0:
        matrix = scaled_first(translated_first(matrix, -area.width, 0.0), -1.0, 1.0)
        area = Rect(area.right, area.y, -area.width, area.height)
    if area.height < 0:
        matrix = scaled_first(translated_first(matrix, 0.0, -area.height), 1.0, -1.0)
        area = Rect(area.x, area.bottom, area.width, -area.height)
    return area, matrix


def _border(attributes: ImageAttributes | None) -> tuple[int, bytes]:
    """The wrap mode, and the colour beyond a clamped image, which GDI+ takes as premultiplied."""
    if attributes is None:
        return WrapMode.CLAMP, color_bytes(0)
    return attributes.wrap_mode, color_bytes(attributes.clamp_color)


def _units_to_pixels(unit: int, dpi: tuple[float, float]) -> tuple[float, float]:
    per_inch = {UnitType.POINT: 72.0, UnitType.DOCUMENT: 300.0, UnitType.MILLIMETER: float32(25.4)}.get(unit, 1.0)
    return divide(f32(dpi[0]), per_inch), divide(f32(dpi[1]), per_inch)


def reaches(bounds: Rect, clip: Box) -> bool:
    """Whether an image with these bounds can show. GDI+ draws none that lies too far away."""
    if not all(isfinite(value) and abs(value) <= FARTHEST for value in bounds):
        return False
    left, top = floor_int(bounds.x), floor_int(bounds.y)
    right, bottom = ceiling(bounds.right) + 1, ceiling(bounds.bottom) + 1
    return left < clip[2] and clip[0] < right and top < clip[3] and clip[1] < bottom


class _Drawing:
    """An image ready to draw: which device pixels it covers, and how it is sampled."""

    def __init__(self, image, area: Rect, points: Corners, context: Matrix, mode: int, wrap: int, border: bytes):
        self._area = area
        self._matrix = onto(area, points) @ context
        (x0, y0), _, (x1, y1), _ = self._matrix.transform(area.corners)
        destination = Rect(x0, y0, sub(x1, x0), sub(y1, y0))
        self.sampler = create_sampler(image, area, self._matrix, destination, mode, wrap, border)

    def box(self, width: int, height: int) -> Box:
        """The pixels that an upright drawing covers on a bitmap of this size."""
        xs, ys = zip(*_outline(self._matrix, self._area), strict=True)
        edges = [value + 15 >> 4 for value in (min(xs), min(ys), max(xs), max(ys))]
        return max(edges[0], 0), max(edges[1], 0), min(edges[2], width), min(edges[3], height)

    def rows(self, bounds: Box) -> Iterator[tuple[int, int, int]]:
        return covered_rows(self._matrix, self._area, bounds)


class _Preparation:
    """The state of one drawing, and GDI+'s steps in their order."""

    def __init__(self, clip: Box, world_to_device: Matrix, mode: int, centered: bool):
        self._clip, self._world_to_device = clip, world_to_device
        self._mode, self._centered = mode, centered

    def centered(self, area: Rect, matrix: Matrix) -> tuple[Rect, Matrix]:
        """The source rectangle and its transform, with the pixel offset mode in the former."""
        if not self._centered:
            return area, matrix
        return area.moved(-0.5), replace(
            matrix,
            dx=add(matrix.dx, add(f32(matrix.m21 * 0.5), f32(matrix.m11 * 0.5))),
            dy=add(matrix.dy, add(f32(matrix.m12 * 0.5), f32(matrix.m22 * 0.5))),
        )

    def visible(self, area: Rect, matrix: Matrix) -> bool:
        return reaches(bounding_box(matrix @ self._world_to_device, area), self._clip)

    def prepare(self, image, area: Rect, matrix: Matrix, attributes: ImageAttributes | None) -> _Drawing | None:
        """``matrix`` takes the source rectangle to world units. None if nothing is visible."""
        area, matrix = self.centered(area, matrix)
        if not self.visible(area, matrix):
            return None
        return self._from_points(image, area, _three(matrix.transform(area.corners)), attributes)

    def _from_points(self, image, area: Rect, points: Corners, attributes: ImageAttributes | None) -> _Drawing | None:
        """``points`` are three corners in world units."""
        (x0, y0), (x1, y1), (x2, y2) = points
        surface = sub(f32(sub(x0, x1) * sub(y2, y0)), f32(sub(y0, y1) * sub(x2, x0)))
        if abs(surface) < EPSILON:
            return None
        context = self._world_to_device
        matrix = onto(area, points) @ context
        if abs(determinant(matrix)) < EPSILON:
            return None
        if not whole_translation(matrix) and (turn := _turn(matrix)):
            image, area, matrix = self._turned(image, area, matrix, turn)
            context, points = matrix, _three(area.corners)
        if turned(matrix) and self._mode in PREFILTERED:
            sizes = _prefiltered_sizes(context, points)
            if all(abs(sub(f32(size), old)) > 1 + EPSILON for size, old in zip(sizes, area[2:], strict=True)):
                return self._prefiltered(image, area, points, sizes, attributes)
        wrap, border = _border(attributes)
        area, points = self._visible_lines(area, points, matrix, context)
        offset = self._centered
        if offset:
            matrix = _recentered(matrix)
            area = area.moved(0.5)
        image, area = _loaded_rows(image, area, matrix, self._mode, wrap)
        if offset:
            area = area.moved(-0.5)
        return _Drawing(image, area, points, context, self._mode, wrap, border)

    def _turned(self, image, area: Rect, matrix: Matrix, turn: tuple[bool, bool, bool]):
        """Turn the image instead, so that the drawing has no turn left."""
        if self._centered:
            matrix, area = _recentered(matrix), area.moved(0.5)
        swap, flip_x, flip_y = turn
        result = TurnedPixels(image, swap=swap, flip_x=flip_x, flip_y=flip_y)
        matrix = Matrix(dx=matrix.dx, dy=matrix.dy)
        matrix = translated_first(matrix, float(-result.width * flip_x), float(-result.height * flip_y))
        x, y, width, height = area
        # The mirrored axes of the original image.
        if flip_y if swap else flip_x:
            x = add(x, sub(image.width, add(x * 2, width)))
        if flip_x if swap else flip_y:
            y = add(y, sub(image.height, add(y * 2, height)))
        return result, Rect(y, x, height, width) if swap else Rect(x, y, width, height), matrix

    def _prefiltered(self, image, area: Rect, points: Corners, sizes, attributes) -> _Drawing | None:
        """Scale the image upright to the size it is drawn at, then turn the result with the simple filter."""
        width, height = sizes
        if max(sizes) > LARGEST_DIMENSION or width * 4 * height > LARGEST_BITMAP:
            return None  # GDI+ cannot make a bitmap of this size.
        whole = Rect(0.0, 0.0, f32(width), f32(height))
        upright = _Preparation((0, 0, width, height), IDENTITY, self._mode, centered=False)
        drawing = upright.prepare(image, area, between(area, whole), attributes)
        if drawing is None:
            return None
        left, top, right, bottom = self._clip
        mostly_visible = width * height <= 4 * (right - left) * (bottom - top)
        scaled = _ScaledImage(drawing.sampler, width, height, drawing.box(width, height), mostly_visible)
        return self.prepare(scaled, whole, onto(whole, points), None)

    def _visible_lines(self, area: Rect, points: Corners, matrix: Matrix, context: Matrix):
        """Leave out source lines that the clip hides, with a margin for the filter."""
        to_world = context.inverse()
        if to_world is None:
            return area, points
        left, top, right, bottom = self._clip
        clip = _world_bounds(context, to_world, Rect(*map(float, (left, top, right - left, bottom - top))))
        to_image = (matrix @ to_world).inverse()
        if to_image is None:
            return area, points
        heights = [y for _, y in to_image.transform(clip.corners)]
        start, size, changed = add(area.y, 1), sub(area.height, 2), False
        for index, value in enumerate(heights):
            if not start < value < add(size, start):
                continue
            others = [heights[(index + step) % 4] for step in (1, 2, 3)]
            if all(sub(other, value) > -EPSILON for other in others):
                size, start = sub(size, sub(value, start)), value
            elif all(sub(value, other) > -EPSILON for other in others):
                size = sub(value, start)
            else:
                continue
            changed = True
        if not changed:
            return area, points
        scale = root(add(f32(matrix.m21 * matrix.m21), f32(matrix.m22 * matrix.m22)))
        margin = _margin(self._mode, scale)
        x, y = sub(add(area.x, 1), 1), sub(sub(start, 1), margin)
        right = min(add(add(sub(area.width, 2), 2), x), area.right)
        bottom = min(add(add(add(margin * 2, size), 2), y), area.bottom)
        x, y = max(x, area.x), max(y, area.y)
        area = Rect(x, y, sub(right, x), sub(bottom, y))
        # GDI+ inverts the inverse again instead of using the original.
        from_image = to_image.inverse() or to_image
        return area, _three(from_image.transform(area.corners))


def _three(corners) -> Corners:
    """The top left, top right and bottom left of the clockwise corners."""
    return corners[0], corners[1], corners[3]


def create_sampler(
    image: PixelSource, area: Rect, matrix: Matrix, destination: Rect, mode: int, wrap: int, border: bytes
) -> Sampler:
    """The filter that GDI+ uses for an image with this transform to device pixels.

    ``destination`` is the device rectangle of ``area``, which only upright
    drawings need. ``matrix`` must be invertible.
    """
    Mode = InterpolationMode
    tiles = Tiles(image, wrap, border)
    inverse = matrix.inverse() or matrix
    if whole_translation(matrix):
        if wrap in (WrapMode.TILE, WrapMode.CLAMP):
            return CopySampler(image, matrix, wrap == WrapMode.TILE, border)
        return BilinearSampler(tiles, inverse)
    if mode == Mode.NEAREST_NEIGHBOR:
        return NearestSampler(tiles, inverse)
    if mode == Mode.BICUBIC:
        return BicubicSampler(tiles, inverse)
    kernel = {Mode.HIGH_QUALITY: SHARP_CUBIC, Mode.HIGH_QUALITY_BICUBIC: SHARP_CUBIC, Mode.HIGH_QUALITY_BILINEAR: TENT}
    if mode in kernel:
        if turned(matrix):
            return BilinearSampler(tiles, inverse) if kernel[mode] is TENT else BicubicSampler(tiles, inverse)
        if StretchSampler.accepts(wrap, area, destination):
            sampler = StretchSampler(tiles, area, destination, kernel[mode])
            if sampler.valid:
                return sampler
    return BilinearSampler(tiles, inverse)


def _turn(matrix: Matrix) -> tuple[bool, bool, bool] | None:
    """The quarter turn or flip that a matrix is, whatever its translation."""
    linear = matrix.m11, matrix.m12, matrix.m21, matrix.m22
    nearest = tuple(1 if value > 0.5 else -1 if value < -0.5 else 0 for value in linear)
    exact = all(abs(sub(value, whole)) < EPSILON for value, whole in zip(linear, nearest, strict=True))
    return TURNS.get(nearest) if exact else None


def _recentered(matrix: Matrix) -> Matrix:
    """Undo the half pixels of the pixel offset mode, on both sides of the transform."""
    dx = add(add(matrix.dx, 0.5), sub(f32(matrix.m11 * -0.5), f32(matrix.m21 * 0.5)))
    dy = add(add(matrix.dy, 0.5), sub(f32(matrix.m22 * -0.5), f32(matrix.m12 * 0.5)))
    return replace(matrix, dx=dx, dy=dy)


def _prefiltered_sizes(context: Matrix, points: Corners) -> tuple[int, int]:
    """The lengths of both sides of a parallelogram in device pixels, rounded up."""
    (x0, y0), *ends = context.transform(points)
    sides = [(sub(x, x0), sub(y, y0)) for x, y in ends]
    width, height = (ceiling(root(add(f32(y * y), f32(x * x)))) for x, y in sides)
    return width, height


def _margin(mode: int, scale: float) -> float:
    """Source pixels that a filter needs beyond an edge, at a scale in device pixels."""
    Mode = InterpolationMode
    margin = {
        Mode.BILINEAR: 1.0,
        Mode.BICUBIC: 2.0,
        Mode.HIGH_QUALITY_BILINEAR: 1.0,
        Mode.HIGH_QUALITY_BICUBIC: 2.0,
    }.get(mode, 0.0)
    return divide(margin, scale) if mode in PREFILTERED and scale < 1 else margin


def _world_bounds(context: Matrix, to_world: Matrix, rect: Rect) -> Rect:
    """DeviceToWorldTransformRect: unlike other transforms, it ignores the class of an upright matrix."""
    if not context.kind:
        return rect
    if turned(to_world):
        xs, ys = zip(*to_world.transform(rect.corners), strict=True)
    else:
        opposite = (rect.x, rect.y), (rect.right, rect.bottom)
        xs = [add(add(f32(to_world.m21 * y), f32(to_world.m11 * x)), to_world.dx) for x, y in opposite]
        ys = [add(add(f32(to_world.m12 * x), f32(to_world.m22 * y)), to_world.dy) for x, y in opposite]
    return Rect(min(xs), min(ys), sub(max(xs), min(xs)), sub(max(ys), min(ys)))


def _loaded_rows(image, area: Rect, matrix: Matrix, mode: int, wrap: int) -> tuple[PixelSource, Rect]:
    """The lines of the image that GDI+ loads to draw ``area``, reduced first if it is large.

    A tiled image repeats these lines alone, not the whole image.
    """
    x, y, width, height = area
    bounds = bounding_box(matrix, area)
    across, down = sub(bounds.right, bounds.x), sub(bounds.bottom, bounds.y)
    sizes = None
    if mode not in (InterpolationMode.NEAREST_NEIGHBOR, *PREFILTERED) and _shrinks(matrix):
        detail = 2 if mode == InterpolationMode.BICUBIC else 1
        reduced = min(width, across * detail), min(height, down * detail)
        if max(width, height) >= REDUCED_FROM and not (
            width <= add(reduced[0], EPSILON) and height <= add(reduced[1], EPSILON)
        ):
            new_width, ratio_x = _reduced_size(image.width, divide(reduced[0], width))
            new_height, ratio_y = _reduced_size(image.height, divide(reduced[1], height))
            sizes = new_width, new_height
            x, y, width, height = f32(x * ratio_x), f32(y * ratio_y), f32(width * ratio_x), f32(height * ratio_y)
    lines = sizes[1] if sizes else image.height
    margin = ceiling(_margin(mode, divide(down, height)))
    top, bottom = floor_int(y) - margin, ceiling(add(height, y)) + margin
    if wrap == WrapMode.CLAMP:
        if top > lines or bottom < 0:
            top = bottom = 0
        top, bottom = max(top, 0), min(bottom, lines)
    else:
        top = top if 0 <= top <= lines else 0
        bottom = bottom if 0 <= bottom <= lines else lines
    area = Rect(x, sub(y, top), width, height)
    if top == bottom:
        return BlankPixels(), area
    if sizes:
        return ReducedRows(image, *sizes, top, bottom), area
    return (image if (top, bottom) == (0, lines) else CroppedRows(image, top, bottom)), area


def _shrinks(matrix: Matrix) -> bool:
    return matrix.simple and any(sub(scale, 1) < -EPSILON for scale in (matrix.m11, matrix.m22))


def _reduced_size(size: int, ratio: float) -> tuple[int, float]:
    """The reduced size of a whole image, and the ratio that applies to the source rectangle."""
    reduced = rounded(f32(size * ratio))
    if not reduced or divide(size, reduced) > LARGEST_REDUCTION:
        return ceiling(f32(size * SMALLEST_RATIO)), SMALLEST_RATIO
    return reduced, ratio


def covered_rows(matrix: Matrix, area: Rect, bounds: Box) -> Iterator[tuple[int, int, int]]:
    """Row, left and right of the device pixels whose centres the transformed rectangle covers.

    Aliased, as GDI+ draws the edges of images if it was started as version
    1, whatever the smoothing mode. As version 2 it would fill the same
    polygon with the smoothing mode of the drawing.
    """
    return coverage_spans((_outline(matrix, area),), *bounds)


def _outline(matrix: Matrix, area: Rect) -> list[tuple[int, int]]:
    """The corners in sixteenths of a pixel."""
    corners = matrix.times(16).transform(area.corners)
    return [tuple(rounded(f32(value * 16)) + 15 >> 4 for value in corner) for corner in corners]


class _ScaledImage:
    """What a sampler draws on a bitmap of its own, of which only the pixels that are looked at are calculated."""

    dpi = REFERENCE_DPI

    def __init__(self, sampler: StretchSampler | BilinearSampler, width: int, height: int, box: Box, whole: bool):
        """With ``whole``, calculate and keep more pixels at a time than are looked at."""
        self.width, self.height = width, height
        if box[2] - box[0] > LONGEST_RUN and isinstance(sampler, BilinearSampler):
            # Its steps accumulate from the start of the row.
            raise ResourceLimitError(f"A filtered row of {width} pixels")
        if whole and isinstance(sampler, StretchSampler):
            sampler.keep_lines()
        self.row = lru_cache(maxsize=None if whole else ROW_CACHE)(
            partial(_ScaledRow, sampler, box, 64 if whole else 8)
        )


class _ScaledRow:
    """Slices of whole pixels from a row that is calculated in blocks. It is transparent outside of ``box``."""

    def __init__(self, sampler: StretchSampler | BilinearSampler, box: Box, size: int, y: int):
        self._sampler, self._size, self._y = sampler, size, y
        self._left, self._right = (box[0], box[2]) if box[1] <= y < box[3] else (0, 0)
        self._blocks: dict[int, bytes] = {}

    def _block(self, index: int) -> bytes:
        block = self._blocks.get(index)
        if block is None:
            begin, end = index * self._size, (index + 1) * self._size
            first, last = max(begin, self._left), min(end, self._right)
            block = bytes(4 * self._size)
            if first < last:
                pixels = self._sampler.part(self._y, self._left, self._right, first, last)
                block = bytes(4 * (first - begin)) + pixels + bytes(4 * (end - last))
            self._blocks[index] = block
        return block

    def __getitem__(self, pixel: slice) -> bytes:
        begin, end = pixel.start // 4, pixel.stop // 4
        first, last = begin // self._size, (end - 1) // self._size
        if first == last:
            begin -= first * self._size
            return self._block(first)[4 * begin : 4 * (end - first * self._size)]
        blocks = b"".join(self._block(index) for index in range(first, last + 1))
        return blocks[4 * (begin - first * self._size) : 4 * (end - first * self._size)]
