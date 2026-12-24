"""Brushes as sources of pixels, and how their pixels get to the blend.

A source gives the premultiplied pixels of a run and knows nothing of shapes,
coverage, clips or blending::

    run(y, left, right) -> (start, pixels) | None

``pixels`` has four bytes for each pixel, blue, green, red and alpha, from
``start`` on. Path gradients of several colours may leave out pixels at both
ends, or all of them.
"""

from collections.abc import Callable, Iterable, Iterator
from functools import cached_property, lru_cache
from typing import Protocol

from ..gdi import UnsupportedOperation
from . import textures
from .antialias import Grid
from .brushes import Brush, HatchBrush, LinearGradientBrush, PathGradientBrush, TextureBrush
from .constants import WrapMode
from .gradients import InvisibleBrush, brush_colors, linear_blend, linear_gradient
from .hatches import Hatch
from .image_files import load_image
from .images import Bitmap
from .outline import transformed_box, upright_rectangle
from .path_gradients import (
    ManyColorsPathGradient,
    boundary_outline,
    brush_bounds,
    corner_colors,
    path_gradient,
    reversed_blend,
    scaled_brush,
)
from .pixels import REFERENCE_DPI, PixelSource, UnreadableImage
from .single import EPSILON, IDENTITY, Matrix, RectF, add, divide, f32, pixels_around
from .textures import repeated_path_gradient, texture

type Run = tuple[int, bytes]


class Source(Protocol):
    def run(self, y: int, left: int, right: int) -> Run | None: ...


class Painted(Protocol):
    """What ``paint`` takes: a ``PatternInk``, or an image with smooth edges."""

    source: Source

    def copies(self, grid: Grid | None) -> bool: ...


class Nothing:
    """What GDI+ draws with a brush that it fails to prepare."""

    def run(self, y: int, left: int, right: int) -> None:
        return None


NOTHING = Nothing()


class SolidInk:
    """One colour, 0xAARRGGBB. It is the same for every shape, and ``Graphics`` has faster ways to paint it."""

    numbered = False  # Whether pixels depend on where GDI+ starts a run.
    bounded = False  # Whether the bounds of a shape matter, also beyond the clip.

    def __init__(self, color: int):
        self.color = color

    @property
    def walks(self) -> bool:
        """Whether GDI+ draws thin lines from pixel to pixel, and not as narrow shapes."""
        return self.color >> 24 == 255

    def begin(self, box: RectF | None, *, path: bool = False, whole: bool = False) -> None:
        """There is nothing to prepare."""


class PatternInk:
    """Any other brush in the state of a drawing.

    ``aliased`` tells it what is about to be painted, as GDI+ prepares some
    brushes anew for each shape, for its bounds and the way it is drawn. The
    spans that follow are for ``source``.
    """

    bounded, walks = True, False  # As in ``SolidInk``.

    def __init__(
        self,
        brush: Brush,
        matrix: Matrix,
        origin: tuple[int, int] = (0, 0),
        *,
        centered: bool = False,
        dpi: tuple[float, float] = REFERENCE_DPI,
        load: Callable[[Bitmap], PixelSource | None] = load_image,
    ):
        """``origin`` is for hatches. The others are for textures: whether the half-pixel
        offset modes are on, the file's resolution, and what decodes a bitmap, or
        returns None for one that GDI+ cannot read.
        """
        self.brush, self.matrix, self.origin = brush, matrix, origin
        self.centered, self.dpi, self._load = centered, dpi, load
        self.source: Source = NOTHING
        self.copies_aliased = self.copies_smooth = True
        self._prepared: tuple[object, Source] | None = None

    @property
    def numbered(self) -> bool:
        """Whether pixels depend on where GDI+ starts a run."""
        match self.brush:
            case PathGradientBrush():
                return len(self.brush.surround_colors) != 1 or self.brush.wrap_mode != WrapMode.CLAMP
        return isinstance(self.brush, TextureBrush)

    @cached_property
    def opaque(self) -> bool:
        """Whether GDI+ takes the brush for opaque. It then copies whole pixels and blends nothing."""
        return is_opaque(self.brush)

    def copies(self, grid: Grid | None) -> bool:
        """Whether GDI+ copies the pixels of what was prepared last, whatever the compositing mode."""
        return self.opaque and (self.copies_aliased if grid is None else self.copies_smooth)

    def begin(self, box: RectF | None, *, path: bool = False, whole: bool = False) -> tuple[Matrix, Matrix] | None:
        """Prepare for a shape with these bounds in pixels, which GDI+ fills as a ``path`` or in another way.

        ``whole`` tells that it fills whole pixels even with anti-aliasing.
        The glyphs of a text have no bounds, as GDI+ does not tell a brush any.
        Returns the scale that GDI+ gives the path first, and the transform
        that remains, if it does so.
        """
        brush, matrix, scaled = self.brush, self.matrix, None
        self.copies_aliased, self.copies_smooth = box is not None, whole
        if path and isinstance(brush, PathGradientBrush) and (scaled := shrinking(matrix)) is not None:
            scale, matrix = scaled
            brush = scaled_brush(brush, scale)
        repeats = isinstance(brush, PathGradientBrush) and brush.wrap_mode != WrapMode.CLAMP
        repeats = repeats and (box is None or not _within(box, matrix, brush_bounds(brush)))
        key = brush, matrix, repeats
        if self._prepared is None or self._prepared[0] != key or isinstance(self.source, ManyColorsPathGradient):
            self._prepared = key, self._source(brush, matrix, repeats)
        self.source = self._prepared[1]
        return scaled

    def _source(self, brush: Brush, matrix: Matrix, repeats: bool) -> Source:
        try:
            match brush:
                case HatchBrush():
                    return Hatch(brush, self.origin)
                case LinearGradientBrush():
                    return linear_gradient(brush, matrix)
                case PathGradientBrush() if repeats:
                    return repeated_path_gradient(brush, matrix, centered=self.centered)
                case PathGradientBrush():
                    return path_gradient(brush, matrix)
                case TextureBrush():
                    return texture(brush, self._image(brush), matrix, centered=self.centered, dpi=self.dpi)
        except InvisibleBrush:
            return NOTHING
        raise TypeError(f"{type(brush).__name__} has no source of pixels")

    def _image(self, brush: TextureBrush) -> PixelSource:
        try:
            image = self._load(brush.image)
        except UnreadableImage:
            image = None
        except UnsupportedOperation as error:
            raise UnsupportedOperation(f"Texture brushes with {error}") from error
        if image is None:
            raise InvisibleBrush
        return image


type Ink = SolidInk | PatternInk


def is_opaque(brush: Brush) -> bool:
    """GDI+'s own test of a brush, which says no to anything that may leave pixels out."""
    match brush:
        case HatchBrush():
            colors = brush.foreground, brush.background
        case LinearGradientBrush():
            colors = linear_blend(brush).colors or brush_colors(brush)
        case PathGradientBrush():
            points = boundary_outline(brush).points
            colors = brush.center_color, *(reversed_blend(brush).colors or corner_colors(brush, len(points)))
            if not upright_rectangle(points, IDENTITY):
                return False
        case TextureBrush():
            return textures.is_opaque(brush)
        case _:
            return False
    return getattr(brush, "wrap_mode", None) != WrapMode.CLAMP and all(color >> 24 == 255 for color in colors)


def shrinking(matrix: Matrix) -> tuple[Matrix, Matrix] | None:
    """The scale of a transform that makes paths smaller without turning them, and the rest of it.

    GDI+ applies the scale to the path and the boundary of a path gradient, but
    not to the brush's own transform.
    """
    across, down = abs(matrix.m11), abs(matrix.m22)
    if not matrix.simple or across <= EPSILON or down <= EPSILON or (across >= 1 and down >= 1):
        return None
    first, second = divide(1.0, across), divide(1.0, down)
    rest = Matrix(
        f32(first * matrix.m11),
        f32(first * matrix.m12),
        f32(second * matrix.m21),
        f32(second * matrix.m22),
        matrix.dx,
        matrix.dy,
    )
    return Matrix(across, 0.0, 0.0, down), rest


def _within(box: RectF, matrix: Matrix, bounds: RectF) -> bool:
    """Whether a shape stays in the rectangle of a path gradient, as it was before the brush's own transform."""
    inverse = matrix.inverse()
    if inverse is None:
        return False
    left, top, right, bottom = pixels_around(box)
    x, y, width, height = transformed_box(f32(left), f32(top), f32(right), f32(bottom), inverse)
    left, top, across, down = bounds
    return left <= x and add(x, width) <= add(left, across) and top <= y and add(y, height) <= add(top, down)


@lru_cache(256)
def _reduction(coverage: int, full: int) -> bytes:
    """By value, what a coverage leaves of a channel."""
    return bytes((value * coverage + full // 2) // full for value in range(256))


type Parts = list[tuple[int, int, int]]


def _runs(spans: Iterable[tuple[int, ...]], ink: Painted) -> Iterator[tuple[Source, int, int, int, Parts]]:
    """The runs that GDI+ asks a source for: (source, row, start, end, parts of one coverage)."""
    run = None
    for y, start, end, *rest in spans:
        coverage, number = rest[0] if rest else None, rest[1] if len(rest) > 1 else None
        key = ink.source, y, number
        if run is not None and coverage is not None and run[0] == key and run[2] == start:
            run[2] = end
            run[3].append((start, end, coverage))
            continue
        if run is not None:
            yield *run[0][:2], *run[1:]
        run = [key, start, end, [] if coverage is None else [(start, end, coverage)]]
    if run is not None:
        yield *run[0][:2], *run[1:]


def paint(
    spans: Iterable[tuple[int, ...]], ink: Painted, grid: Grid | None, blend: Callable[[int, int, bytes, bool], None]
) -> None:
    """Give the pixels of an ink to ``blend`` where spans cover them.

    It gets the first pixel, the row, the pixels and whether they only replace
    what is there, in any compositing mode.
    """
    waiting: tuple[int, int, bytearray] | None = None
    last = None

    def flush() -> None:
        if waiting is not None:
            x, y, pixels = waiting
            blend(x, y, bytes(pixels), ink.copies(grid))

    for source, y, left, right, parts in _runs(spans, ink):
        if source is not last:
            flush()
            waiting, last = None, source
        found = source.run(y, left, right)
        if found is not None:
            flush()
            waiting = found[0], y, bytearray(found[1])
        if grid is None or waiting is None:
            continue
        # GDI+ reduces the pixels in its buffer from the first one on, even where
        # the source began later than the run. Without new pixels, those of the
        # run before are reduced once more.
        pixels = waiting[2]
        for start, end, coverage in parts:
            if coverage != grid.full:
                part = slice(4 * (start - left), 4 * (end - left))
                pixels[part] = pixels[part].translate(_reduction(coverage, grid.full))
    flush()
