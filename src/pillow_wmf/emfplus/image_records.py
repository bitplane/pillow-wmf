"""The image records of a file, drawn on a ``Graphics``."""

from collections import OrderedDict
from functools import partial

from ..gdi import UnsupportedOperation
from .areas import Area
from .compositing import Compositing
from .drawing import DrawImage, DrawImagePoints
from .effects import Effect
from .graphics import Graphics
from .image_drawing import draw_image
from .image_files import load_image
from .images import Bitmap
from .objects import ImageAttributes
from .pixels import PixelSource, UnreadableImage
from .single import Matrix

IMAGES = (DrawImage, DrawImagePoints)


def destination(record: DrawImage | DrawImagePoints):
    """The rectangle or the three points of a record."""
    return record.points.coordinates if isinstance(record, DrawImagePoints) else record.rect


class _Target:
    """The bitmap of a ``Graphics`` under one mode and quality."""

    def __init__(self, graphics: Graphics, compositing: Compositing):
        self.width, self.height = graphics.width, graphics.height
        self.blend = partial(graphics.blend, compositing=compositing)


class ImagePainter:
    """Draws bitmap objects, and keeps those decoded last, up to the pixels that one may have."""

    def __init__(self, graphics: Graphics):
        self._graphics = graphics
        self._decoded: OrderedDict[int, tuple[Bitmap, PixelSource | None]] = OrderedDict()

    def _pixels(self, bitmap: Bitmap) -> PixelSource | None:
        """The decoded image; None if GDI+ cannot read it either."""
        key = id(bitmap)  # Objects are replaced, never changed, and the entry keeps this one.
        if key in self._decoded:
            self._decoded.move_to_end(key)
            return self._decoded[key][1]
        limit = self._graphics.max_bitmap_pixels
        try:
            image = load_image(bitmap, limit)
        except UnreadableImage:
            image = None
        self._decoded[key] = bitmap, image
        kept = sum(image.width * image.height for _, image in self._decoded.values() if image)
        while kept > limit and len(self._decoded) > 1:
            _, (_, oldest) = self._decoded.popitem(last=False)
            kept -= oldest.width * oldest.height if oldest else 0
        return image

    def draw(
        self,
        record: DrawImage | DrawImagePoints,
        bitmap: Bitmap,
        attributes: ImageAttributes | None,
        *,
        world_to_device: Matrix,
        interpolation: int,
        pixel_offset: int,
        clip: Area,
        compositing: Compositing,
        effect: Effect | None = None,
    ) -> str | None:
        """Draw a record, or return why it cannot be drawn exactly."""
        with self._graphics.geometry.activate():
            try:
                image = self._pixels(bitmap)
                if image is not None:
                    draw_image(
                        _Target(self._graphics, compositing),
                        image,
                        record.source,
                        destination(record),
                        unit=record.unit,
                        world_to_device=world_to_device,
                        interpolation=interpolation,
                        pixel_offset=pixel_offset,
                        attributes=attributes,
                        clip=clip,
                        effect=effect,
                    )
            except UnsupportedOperation as error:
                return str(error)  # Before anything is drawn.
        return None
