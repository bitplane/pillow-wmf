"""The bitmap that GDI+ draws a metafile on, and the device context it lends to GDI."""

from collections.abc import Iterable

from PIL import Image, ImageChops

from ..bitmap import DEFAULT_MAX_BITMAP_PIXELS
from ..geometry import DEFAULT_MAX_GEOMETRY_POINTS, GeometryBudget
from ..limits import DEFAULT_LIMITS, DEFAULT_MAX_PAINTED_PIXELS
from ..raster import RasterContext
from ..surface import Surface
from ..text import FontCollection
from .aliased import Drawn
from .antialias import WHOLE_PIXELS, Grid
from .blending import paint, paint_channels
from .driver_strings import Layer, TextEngine

# What GDI+ fills the bitmap of its device context with. It takes a pixel that
# still has this colour for one that GDI has not drawn.
UNTOUCHED = (0x0D, 0x0B, 0x0C)


class Graphics:
    """An opaque 32-bit bitmap, drawn on as by a ``Graphics`` of GDI+.

    ``fonts`` is for the text of GDI records and of EMF+ ones. ``geometry`` is the allowance of
    points that EMF+ shapes may generate and of pixels they may paint; GDI
    records have one of their own.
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
        self.text = TextEngine(self.fonts)
        self.geometry = GeometryBudget(max_geometry_points, painting=max_painted_pixels)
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

    def paint(self, spans: Iterable[Drawn], color: int, grid: Grid | None = None) -> None:
        """Blend a colour, 0xAARRGGBB, over the pixels of each span in turn.

        This is the one place where EMF+ shapes reach the bitmap. It knows
        ``SourceOver`` without gamma correction. ``grid`` is that of the stage
        which the spans come from.
        """
        if grid is None:
            spans, grid = ((*span, 1) for span in spans), WHOLE_PIXELS
        with self.geometry.activate():
            paint(self.image, spans, color, grid)

    def paint_text(self, layers: Iterable[Layer]) -> None:
        """Blend the layers of a text over the picture in turn."""
        with self.geometry.activate():
            for layer in layers:
                if layer.contrast is not None:
                    paint_channels(self.image, layer.runs, layer.color, layer.contrast)
                else:
                    self.paint(layer.runs, layer.color, layer.grid)
