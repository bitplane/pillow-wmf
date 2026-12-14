"""The bitmap that GDI+ draws a metafile on, and the device context it lends to GDI."""

from collections.abc import Iterable, Iterator

from PIL import Image, ImageChops

from ..bitmap import DEFAULT_MAX_BITMAP_PIXELS
from ..geometry import DEFAULT_MAX_GEOMETRY_POINTS, GeometryBudget, charge_painting
from ..limits import DEFAULT_LIMITS, DEFAULT_MAX_PAINTED_PIXELS
from ..raster import RasterContext
from ..surface import Surface
from ..text import FontCollection
from .scan import Span

# What GDI+ fills the bitmap of its device context with. It takes a pixel that
# still has this colour for one that GDI has not drawn.
UNTOUCHED = (0x0D, 0x0B, 0x0C)


def blended(under: int, over: int, alpha: int) -> int:
    """A channel under one that already has its alpha multiplied in. GDI+ divides by 255 in this way."""
    rest = under * (255 - alpha) + 128
    return over + (rest + (rest >> 8) >> 8)


def boxes(spans: Iterable[Span]) -> Iterator[tuple[int, int, int, int]]:
    """Spans as half-open rectangles, joined where one has the columns of the row before."""
    box = None
    for y, start, end in spans:
        if box and box[3] == y and box[0] == start and box[2] == end:
            box = start, box[1], end, y + 1
            continue
        if box:
            yield box
        box = start, y, end, y + 1
    if box:
        yield box


class Graphics:
    """An opaque 32-bit bitmap, drawn on as by a ``Graphics`` of GDI+.

    ``fonts`` is for the text of GDI records. ``geometry`` is the allowance of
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

    def paint(self, spans: Iterable[Span], color: int) -> None:
        """Blend a colour, 0xAARRGGBB, over the pixels of each span in turn.

        This is the one place where EMF+ shapes reach the bitmap. It knows
        ``SourceOver`` with the default quality and whole pixels.
        """
        alpha, *channels = color.to_bytes(4)
        # Without gamma, a blend with one colour is a table for each channel.
        multiplied = [blended(channel, 0, 255 - alpha) for channel in channels]
        table = [blended(under, over, alpha) for over in multiplied for under in range(256)]
        with self.geometry.activate():
            for box in boxes(spans):
                left, top, right, bottom = box
                charge_painting((right - left) * (bottom - top))
                self.image.paste(tuple(channels) if alpha == 255 else self.image.crop(box).point(table), box)
