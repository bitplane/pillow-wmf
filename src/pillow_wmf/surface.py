"""Device pixels, separate from the drawing state of the contexts that paint them."""

from collections.abc import Iterator
from functools import cached_property

from PIL import Image, ImageChops

from .bitmap import RGBBitmap

type Box = tuple[int, int, int, int]
# How many rows ``take`` compares at once. Few of them fit the processor's cache, which makes it several times faster.
TAKEN_ROWS = 64
# Marks the bytes that are 0, and those that are not if it is used on its own result.
ZEROS = bytes((1, *(0,) * 255))


def _largest(image: Image.Image) -> Image.Image:
    """The largest channel of each pixel."""
    red, green, blue = image.split()
    return ImageChops.lighter(ImageChops.lighter(red, green), blue)


class Pixels:
    """Access to a canvas by the pixel that notes the rows it paints; callers keep within bounds."""

    __slots__ = ("_access", "_changed")

    def __init__(self, access, changed: bytearray):
        self._access, self._changed = access, changed

    def __getitem__(self, place: tuple[int, int]) -> tuple[int, int, int]:
        return self._access[place]

    def __setitem__(self, place: tuple[int, int], color: tuple[int, int, int]) -> None:
        self._changed[place[1]] = 1
        self._access[place] = color


class Surface:
    """One RGB canvas, shared by every context that draws on it.

    Clipping, mapping and raster operations are drawing state and stay with
    the painting context; the surface only knows its own bounds.

    With ``notes`` it keeps which rows its methods paint, so that ``take`` need
    not search the others. ``image`` is the live canvas rather than a copy, and
    whoever has it can paint anywhere at any time: once it has been asked for,
    every row always counts as painted, as it does without notes. A canvas with
    notes has no pixels until something reads or paints them.
    """

    def __init__(self, width: int, height: int, background=(255, 255, 255), *, notes: bool = False):
        if width <= 0 or height <= 0:
            raise ValueError("Image dimensions must be positive")
        self.width, self.height, self.background = width, height, background
        self._changed = bytearray(height)
        self._notes = notes
        if not notes:
            self._image = self._blank()
        # Whether drawing has looked for a colour in the pixels, as a flood fill does.
        self.searched = False

    def _blank(self) -> Image.Image:
        return Image.new("RGB", (self.width, self.height), self.background)

    _image = cached_property(_blank)

    @property
    def image(self) -> Image.Image:
        self._notes = False
        return self._image

    def forget(self) -> None:
        """Free the pixels. The canvas is blank when it is next used."""
        self.__dict__.pop("_image", None)

    def pixels(self):
        """Access by the pixel for one operation, straight to the canvas if no notes are kept."""
        access = self._image.load()
        return Pixels(access, self._changed) if self._notes else access

    def fill_span(self, y: int, start: int, end: int, color: tuple[int, int, int]) -> None:
        """Set the half-open row run ``[start, end)`` to one colour, within bounds."""
        self._changed[y] = 1
        self._image.paste(color, (start, y, end, y + 1))

    def row(self, y: int, start: int, end: int) -> bytes:
        """The RGB bytes of the half-open row run ``[start, end)``, within bounds."""
        return self._image.crop((start, y, end, y + 1)).tobytes()

    def matches(self, top: int, bottom: int, color: tuple[int, int, int]) -> bytes:
        """For each pixel of some rows, 1 if it has a colour or else 0."""
        size = self.width, bottom - top
        band, plain = self._image.crop((0, top, self.width, bottom)), Image.new("RGB", size, color)
        return _largest(ImageChops.difference(band, plain)).tobytes().translate(ZEROS)

    def put_row(self, y: int, start: int, data: bytes, mask: Image.Image | None = None) -> None:
        """Set a row run to RGB bytes, within bounds."""
        self._changed[y] = 1
        self._image.paste(Image.frombytes("RGB", (len(data) // 3, 1), data), (start, y), mask)

    def crop(self, box: Box) -> Image.Image:
        """A copy of the pixels in a box."""
        return self._image.crop(box)

    def paste(self, source: Image.Image | tuple[int, int, int], box: Box, mask: Image.Image | None = None) -> None:
        """Paint an image or a colour over a box."""
        top, bottom = max(0, box[1]), min(self.height, box[3])
        if top < bottom:
            self._changed[top:bottom] = b"\1" * (bottom - top)
        self._image.paste(source, box, mask)

    def snapshot(self) -> RGBBitmap:
        """Immutable copy, for transfers that read the canvas they paint."""
        return RGBBitmap(self.width, self.height, self._image.tobytes())

    @property
    def painted_rows(self) -> range:
        """The rows that ``take`` may have to search: from the first one painted since it last did to the last."""
        if not self._notes:
            return range(self.height)
        first = self._changed.find(1)
        return range(first, self._changed.rfind(1) + 1) if first >= 0 else range(0)

    def take(self) -> Iterator[tuple[Box, Image.Image, Image.Image]]:
        """Take what differs from the background out of the canvas, leaving the background there, some rows at a time.

        Each part is a box, what is in it, and a mask of the pixels that differ.
        """
        if not self._notes:
            self._changed[:] = b"\1" * self.height
        blank = None
        bottom = 0
        while (top := self._changed.find(1, bottom)) >= 0:
            bottom = self._changed.rfind(1, top, top + TAKEN_ROWS) + 1
            self._changed[top:bottom] = bytes(bottom - top)
            blank = blank or Image.new("RGB", (self.width, TAKEN_ROWS), self.background)
            band = self._image.crop((0, top, self.width, bottom))
            difference = ImageChops.difference(band, blank)  # As large as the smaller one.
            if (found := difference.getbbox()) is None:
                continue
            differs = _largest(difference.crop(found)).point(lambda value: 255 if value else 0)
            box = found[0], top + found[1], found[2], top + found[3]
            self._image.paste(self.background, box)
            yield box, band.crop(found), differs
