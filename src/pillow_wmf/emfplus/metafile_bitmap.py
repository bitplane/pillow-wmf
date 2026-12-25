"""The bitmap that GDI+ draws GDI records on if their destination is mirrored, or turned for a WMF.

GDI plays the whole metafile upright on it, as large as it is on the target.
GDI+ then takes the pixels that still have its filling colour for transparent
ones, and draws the bitmap as an image, with the modes in force.
"""

from dataclasses import dataclass
from fractions import Fraction
from math import isfinite, sqrt

from ..raster import RasterContext
from .constants import InterpolationMode, UnitType
from .graphics import Graphics
from .image_drawing import draw_image
from .image_geometry import Extent, rounded
from .image_records import Target
from .pixels import REFERENCE_DPI
from .single import Matrix, PointF, add, divide, f32, next_below, sub
from .state import State

LARGEST_SIDE, LARGEST_OTHER_SIDE = 1024, 512


def _length(start: PointF, end: PointF) -> float:
    """In double precision until the result, which is rounded down like everything else."""
    square = sum((Fraction(second) - Fraction(first)) ** 2 for first, second in zip(start, end, strict=True))
    length = f32(sqrt(square))
    return next_below(length) if Fraction(length) ** 2 > square else length


def world_pixel(matrix: Matrix) -> tuple[float, float]:
    """The size that GDI+ takes a device pixel to have in world units.

    It is that of the pixel's diagonal along each axis, which can be nothing
    for a turned matrix.
    """
    inverse = matrix.inverse()
    if inverse is None or not inverse.kind:
        return 1.0, 1.0
    return abs(add(inverse.m21, inverse.m11)), abs(add(inverse.m22, inverse.m12))


def with_margin(area: Extent, matrix: Matrix) -> Extent:
    """A rectangle with a pixel more on each side."""
    across, down = world_pixel(matrix)
    return Extent(
        sub(area.x, across),
        sub(area.y, down),
        add(f32(across * 2), area.width),
        add(f32(down * 2), area.height),
    )


class _Pixels:
    """The premultiplied rows of a finished bitmap."""

    dpi = REFERENCE_DPI

    def __init__(self, width: int, height: int, data: bytes):
        self.width, self.height, self._data = width, height, data

    def row(self, y: int) -> bytes:
        return self._data[4 * self.width * y : 4 * self.width * (y + 1)]


@dataclass(frozen=True)
class MetafileBitmap:
    """Its size in pixels, the rectangle it fills, and the transform from there to the target."""

    size: tuple[int, int]
    area: Extent
    matrix: Matrix

    @classmethod
    def of(cls, area: Extent, matrix: Matrix) -> "MetafileBitmap | None":
        """None if the bitmap would be empty. One with a side over 1024 pixels becomes smaller."""
        start, right, _, below = corners = matrix.transform(area.corners)
        if not all(isfinite(value) for corner in corners for value in corner):
            return None
        size = rounded(_length(start, right)), rounded(_length(start, below))
        if not all(size):
            return None
        if max(size) > LARGEST_SIDE:
            longer, shorter = max(size), min(size)
            if shorter > LARGEST_OTHER_SIDE:
                scaled = f32(shorter * divide(LARGEST_SIDE, f32(longer)))
                shorter = max(rounded(scaled), LARGEST_OTHER_SIDE)
            size = (shorter, LARGEST_SIDE) if size[0] < size[1] else (LARGEST_SIDE, shorter)
        return cls(size, area, matrix)

    def context(self, graphics: Graphics) -> RasterContext:
        return graphics.gdi_context(self.size)

    def draw(self, graphics: Graphics, context: RasterContext, state: State) -> None:
        """Draw what the context holds, and clear it. The transform is that of the metafile's beginning."""
        width, height = self.size
        pixels = _Pixels(width, height, graphics.taken(context))
        mode = state.interpolation
        with graphics.geometry.activate():
            draw_image(
                Target(graphics, state.blend),
                pixels,
                # A margin of nothing around the bitmap, so that its edges are smooth.
                (-1.0, -1.0, width + 2.0, height + 2.0),
                with_margin(self.area, self.matrix),
                unit=UnitType.PIXEL,
                world_to_device=self.matrix,
                interpolation=InterpolationMode.BILINEAR if mode == InterpolationMode.NEAREST_NEIGHBOR else mode,
                pixel_offset=state.coordinates.pixel_offset,
                clip=state.clip.area,
                grid=graphics.image_grid(state.smoothing),
            )
