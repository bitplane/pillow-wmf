"""The pixels of texture brushes, and of path gradients that repeat.

GDI+ always samples a texture with the filter of its plain bilinear mode,
whatever the interpolation mode, or copies it if it is only moved by whole
pixels. What lies beyond it in the ``CLAMP`` mode is transparent.

For a path gradient beyond the rectangle of its boundary, GDI+ paints that
rectangle on a bitmap of at most 1000 x 1000 pixels, and takes it as a texture.
"""

from dataclasses import replace

from ..budget import charge_bitmap_work
from .brushes import PathGradientBrush, TextureBrush
from .compositing import premultiplied, unpremultiplied
from .constants import WrapMode
from .gradients import InvisibleBrush, brush_matrix
from .image_geometry import Extent, between, onto, whole_translation
from .images import INDEXED
from .path_gradients import brush_bounds, path_gradient
from .pixels import REFERENCE_DPI, PixelSource
from .sampling import BilinearSampler, CopySampler, Tiles
from .single import IDENTITY, Matrix, add, divide, rounded, sub

BORDER = bytes(4)
MAX_REPEATED = 1000  # Pixels of a side.


class Texture:
    """A source of pixels from a bitmap. ``centered`` tells that the half-pixel offset modes are on."""

    def __init__(self, image: PixelSource, wrap: int, matrix: Matrix, *, centered: bool):
        if whole_translation(matrix) and wrap in (WrapMode.TILE, WrapMode.CLAMP):
            self.sampler = CopySampler(image, matrix, wrap == WrapMode.TILE, BORDER)
            return
        if centered:
            matrix = matrix.translated(0.5, 0.5, append=False)
        self.sampler = BilinearSampler(Tiles(image, wrap, BORDER), matrix.inverse() or IDENTITY)

    def run(self, y: int, left: int, right: int) -> tuple[int, bytes]:
        return left, self.sampler.span(y, left, right)


def untransformed(dpi: tuple[float, float]) -> Matrix:
    """The only scale of a brush that ignores the drawing's transform: whole steps of 100 pixels to the inch."""
    across, down = (float(rounded(divide(value, 100.0))) for value in dpi)
    return Matrix(across, 0.0, 0.0, down)


def texture(
    brush: TextureBrush, image: PixelSource, matrix: Matrix, *, centered: bool, dpi: tuple[float, float]
) -> Texture:
    if brush.do_not_transform:
        matrix = untransformed(dpi)
    return Texture(image, brush.wrap_mode, brush_matrix(brush.transform, matrix), centered=centered)


def is_opaque(brush: TextureBrush) -> bool:
    """GDI+ knows this only of bitmaps with a palette."""
    bitmap = brush.image
    if bitmap.compressed or not bitmap.pixel_format & INDEXED:
        return False
    return all(color >> 24 == 255 for color in bitmap.palette.colors)


class _PaintedRows:
    """The bitmap that GDI+ paints a path gradient on, row by row."""

    dpi = REFERENCE_DPI

    def __init__(self, brush: PathGradientBrush, width: int, height: int, matrix: Matrix):
        self.width, self.height = width, height
        self._source = path_gradient(brush, matrix)
        self._rows: dict[int, bytes] = {}

    def row(self, y: int) -> bytes:
        if y not in self._rows:
            charge_bitmap_work(self.width)
            # The source may have to go from the top down, as GDI+ does.
            for above in range(len(self._rows), y + 1):
                self._rows[above] = self._painted(above)
        return self._rows[y]

    def _painted(self, y: int) -> bytes:
        start, pixels = self._source.run(y, 0, self.width) or (0, b"")
        # The bitmap does not hold premultiplied colours, which loses some of their bits.
        opaque = pixels[3::4] == b"\xff" * (len(pixels) // 4)
        found = (
            pixels
            if opaque
            else b"".join(
                premultiplied(unpremultiplied(pixels[at : at + 4])) if pixels[at + 3] else BORDER
                for at in range(0, len(pixels), 4)
            )
        )
        return (bytes(4 * start) + found).ljust(4 * self.width, b"\0")


def repeated_path_gradient(brush: PathGradientBrush, matrix: Matrix, *, centered: bool) -> Texture:
    bounds = Extent(*brush_bounds(brush))
    first, second, _, third = bounds.corners
    corners = tuple(brush_matrix(brush.transform, IDENTITY).transform((first, second, third)))
    sizes = []
    for first, second, third in zip(*matrix.transform(corners), strict=True):
        ends = first, second, third, sub(add(second, third), first)
        sizes.append(min(rounded(max(ends)) - rounded(min(ends)), MAX_REPEATED))
    if min(sizes) < 1 or not 0 <= brush.wrap_mode < WrapMode.CLAMP:
        raise InvisibleBrush
    tile = Extent(0.0, 0.0, *map(float, sizes))
    inside = replace(brush, wrap_mode=WrapMode.CLAMP, transform=None)
    placed = onto(tile, corners)
    if placed.inverse() is None:
        placed = IDENTITY
    return Texture(
        _PaintedRows(inside, *sizes, between(bounds, tile)), brush.wrap_mode, placed @ matrix, centered=centered
    )
