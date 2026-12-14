"""A 32-bit ARGB bitmap that images are drawn on, with GDI+'s default blending.

GDI+ premultiplies the pixels under a drawing, blends, and divides by the
alpha again, each time with rounding. So translucent pixels can change even
where a drawing is transparent.
"""

from PIL import Image

from .pixels import OPAQUE, divide_255, premultiply


def unpremultiplied(pixel: bytes) -> bytes:
    """One premultiplied BGRA pixel with straight colour. It stays premultiplied if fully transparent."""
    alpha = pixel[3]
    if alpha in (0, OPAQUE):
        return pixel
    factor = (255 << 16) // alpha
    return bytes((*(min(color * factor >> 16, 255) for color in pixel[:3]), alpha))


def over(pixel: bytes, under: bytes) -> bytes:
    """Source over destination, both premultiplied."""
    alpha = pixel[3]
    if not alpha:
        return under
    if alpha == OPAQUE:
        return pixel
    # Colours above their alpha carry into the next channel, as in GDI+'s packed sums.
    remaining = bytes(divide_255(color * (OPAQUE - alpha)) for color in under)
    return (int.from_bytes(pixel, "little") + int.from_bytes(remaining, "little") & 0xFFFFFFFF).to_bytes(4, "little")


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
            under = premultiply(bytes(self._pixels[at : at + len(pixels)]))
            pixels = b"".join(
                unpremultiplied(over(pixels[index : index + 4], under[index : index + 4]))
                for index in range(0, len(pixels), 4)
            )
        self._pixels[at : at + len(pixels)] = pixels

    def image(self) -> Image.Image:
        return Image.frombytes("RGBA", (self.width, self.height), bytes(self._pixels), "raw", "BGRA")
