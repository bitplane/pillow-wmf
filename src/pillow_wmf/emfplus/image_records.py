"""The image records of a file, drawn on a ``Graphics``."""

from collections import OrderedDict
from collections.abc import Callable
from functools import partial

from ..gdi import UnsupportedOperation
from ..limits import largest_bitmap
from .antialias import Grid
from .areas import Area
from .compositing import Compositing
from .drawing import DrawImage, DrawImagePoints
from .effects import Effect
from .graphics import Graphics
from .image_drawing import draw_image
from .image_files import load_image
from .images import Bitmap
from .objects import ImageAttributes
from .pixels import PixelSource, StoredPixels, UnreadableImage
from .red_eye import RED_EYE_MEMORY
from .single import Matrix


def destination(record: DrawImage | DrawImagePoints):
    """The rectangle or the three points of a record."""
    return record.points.coordinates if isinstance(record, DrawImagePoints) else record.rect


class Target:
    """The bitmap of a ``Graphics`` under one mode and quality."""

    def __init__(self, graphics: Graphics, compositing: Compositing):
        self.width, self.height = graphics.width, graphics.height
        self.blend = partial(graphics.blend, compositing=compositing)


def _pixels(entry: tuple[Bitmap, PixelSource | UnsupportedOperation | None]) -> int:
    return getattr(entry[1], "width", 0) * getattr(entry[1], "height", 0)


class ImagePainter:
    """Draws bitmap objects, and keeps those decoded last, up to the pixels that one may have."""

    def __init__(self, graphics: Graphics, load: Callable[[Bitmap, int], StoredPixels] | None = None):
        self._graphics, self._load_image = graphics, load
        self._decoded: OrderedDict[int, tuple[Bitmap, PixelSource | UnsupportedOperation | None]] = OrderedDict()

    def pixels(self, bitmap: Bitmap) -> PixelSource | None:
        """The decoded image; None if GDI+ cannot read it either."""
        key = id(bitmap)  # Objects are replaced, never changed, and the entry keeps this one.
        if key in self._decoded:
            self._decoded.move_to_end(key)
        else:
            self._decoded[key] = bitmap, self._load(bitmap)
        image = self._decoded[key][1]
        if isinstance(image, UnsupportedOperation):
            raise UnsupportedOperation(str(image))
        return image

    def _load(self, bitmap: Bitmap) -> PixelSource | UnsupportedOperation | None:
        """Decode an image, or find out why it cannot be, and make room for it."""
        limit = self._graphics.limits.max_bitmap_pixels
        try:
            image = (self._load_image or load_image)(bitmap, largest_bitmap(limit, len(bitmap.data)))
        except UnreadableImage:
            return None
        except UnsupportedOperation as error:
            return error
        if image.approximation is not None:
            self._graphics.approximate(image.approximation)
        self.trim(limit - image.width * image.height)
        return image

    def trim(self, most: int) -> int:
        """Forget the images used longest ago until the others have at most this many pixels. Returns how many."""
        kept = sum(map(_pixels, self._decoded.values()))
        while kept > most and self._decoded:
            kept -= _pixels(self._decoded.popitem(last=False)[1])
        return kept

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
        grid: Grid | None = None,
    ) -> str | None:
        """Draw a record, or return why it cannot be drawn exactly."""
        with self._graphics.geometry.activate():
            try:
                image = self.pixels(bitmap)
                if image is not None:
                    draw_image(
                        Target(self._graphics, compositing),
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
                        grid=grid,
                        red_eyes=self._graphics.red_eyes,
                    )
                    if self._graphics.red_eyes.guessed:
                        self._graphics.approximate(RED_EYE_MEMORY)
            except UnsupportedOperation as error:
                return str(error)  # Before anything is drawn.
        return None
