"""A 32-bit ARGB bitmap in memory that images are drawn on, with GDI+'s default blending."""

from PIL import Image

from .compositing import OPAQUE, SOURCE_OVER


class BitmapTarget:
    """Straight ARGB pixels in memory, opaque white at first like the reference's."""

    def __init__(self, width: int, height: int, background: int = 0xFFFFFFFF):
        self.width, self.height = width, height
        self._pixels = bytearray(background.to_bytes(4, "little") * (width * height))

    def blend(self, x: int, y: int, pixels: bytes) -> None:
        """Draw a run of premultiplied BGRA pixels, which must lie within the bitmap."""
        at = 4 * (y * self.width + x)
        alphas = pixels[3::4]
        if alphas.count(OPAQUE) != len(alphas):
            under = bytes(self._pixels[at : at + len(pixels)])
            pixels = b"".join(
                SOURCE_OVER.combined(pixels[index : index + 4], under[index : index + 4])
                for index in range(0, len(pixels), 4)
            )
        self._pixels[at : at + len(pixels)] = pixels

    @property
    def image(self) -> Image.Image:
        """A copy of the pixels, with their opacity."""
        return Image.frombytes("RGBA", (self.width, self.height), bytes(self._pixels), "raw", "BGRA")
