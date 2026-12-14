"""The bitmap that GDI+ draws a metafile on, and the device context it lends to GDI."""

import math

from PIL import Image, ImageChops

from ..bitmap import DEFAULT_MAX_BITMAP_PIXELS
from ..geometry import DEFAULT_MAX_GEOMETRY_POINTS
from ..limits import DEFAULT_LIMITS, DEFAULT_MAX_PAINTED_PIXELS
from ..numeric import float32 as f
from ..raster import RasterContext
from ..surface import Surface
from ..text import FontCollection
from ..world import Transform

# What GDI+ fills the bitmap of its device context with. It takes a pixel that
# still has this colour for one that GDI has not drawn.
UNTOUCHED = (0x0D, 0x0B, 0x0C)
MAX_COORDINATE = 2.0**30


def raster_ceiling(value: float) -> int:
    """The first pixel whose integer point is at or after a coordinate, which is rounded to 1/16 first."""
    return math.floor(f(f(f(value) * 16) + 0.5)) + 15 >> 4


class Graphics:
    """An opaque 32-bit bitmap, drawn on as by a ``Graphics`` of GDI+.

    ``fonts`` and the limits are for text and drawing of GDI records.
    """

    def __init__(
        self,
        width: int,
        height: int,
        *,
        background=(255, 255, 255),
        fonts: FontCollection | None = None,
        max_bitmap_pixels: int = DEFAULT_MAX_BITMAP_PIXELS,
        max_geometry_points: int = DEFAULT_MAX_GEOMETRY_POINTS,
        max_painted_pixels: int = DEFAULT_MAX_PAINTED_PIXELS,
        max_objects: int = DEFAULT_LIMITS.max_objects,
        max_saved_states: int = DEFAULT_LIMITS.max_saved_states,
    ):
        self.surface = Surface(width, height, background)
        self.fonts = fonts if fonts is not None else FontCollection()
        self._options = {
            "max_bitmap_pixels": max_bitmap_pixels,
            "max_geometry_points": max_geometry_points,
            "max_painted_pixels": max_painted_pixels,
            "max_objects": max_objects,
            "max_saved_states": max_saved_states,
        }

    @property
    def image(self) -> Image.Image:
        """The live canvas."""
        return self.surface.image

    def gdi_context(self) -> RasterContext:
        """A device context for GDI records, on a bitmap of its own in the colour ``UNTOUCHED``."""
        size = self.surface.width, self.surface.height
        return RasterContext(*size, background=UNTOUCHED, fonts=self.fonts, trace_calls=False, **self._options)

    def composite(self, context: RasterContext) -> None:
        """Copy what GDI has drawn since the last call, and clear it from the context's bitmap.

        GDI never sees the picture itself, so whatever combines with the
        destination, such as a raster operation, combines with ``UNTOUCHED``.
        """
        drawn = context.image
        empty = Image.new(drawn.mode, drawn.size, UNTOUCHED)
        red, green, blue = ImageChops.difference(drawn, empty).split()
        mask = ImageChops.lighter(ImageChops.lighter(red, green), blue).point(lambda value: 255 if value else 0)
        self.image.paste(drawn, mask=mask)
        drawn.paste(empty)

    def fill_rectangles(self, rectangles, color: tuple[int, int, int], transform: Transform, clip) -> None:
        """Fill (x, y, width, height) rectangles with an opaque colour, without anti-aliasing.

        ``transform`` must not turn or mirror, and ``clip`` is in device pixels.
        """
        areas = []
        for rectangle in rectangles:
            near = rectangle[:2]
            far = [f(start + size) for start, size in zip(near, rectangle[2:], strict=True)]
            if near[0] <= far[0] and near[1] <= far[1]:  # Neither negative nor not a number.
                areas.append(
                    [f(f(transform[3 * (i % 2)] * v) + transform[4 + i % 2]) for i, v in enumerate((*near, *far))]
                )
        if not areas:
            return
        for axis in range(2):
            low, high = min(area[axis] for area in areas), max(area[axis + 2] for area in areas)
            if not (abs(low) <= MAX_COORDINATE and high - low <= MAX_COORDINATE):
                return  # One rectangle far away stops the whole record.
        for area in areas:
            left, top, right, bottom = map(raster_ceiling, area)
            left, top = max(left, clip[0]), max(top, clip[1])
            right, bottom = min(right, clip[2]), min(bottom, clip[3])
            if left < right and top < bottom:
                self.image.paste(color, (left, top, right, bottom))
