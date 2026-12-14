"""Bitmaps of GDI records that GDI+ scales by itself, before it gives them to GDI in their final size."""

import struct

from ..geometry import charge_painting
from ..limits import FILTERED_PAINT
from .bitmap_target import unpremultiplied
from .constants import InterpolationMode, PixelFormat, WrapMode
from .image_drawing import draw_image
from .image_files import bmp_runs
from .objects import ImageAttributes
from .pixels import ROWS, StoredPixels, indexed_rows

BI_RGB, BI_RLE8, BI_BITFIELDS = 0, 1, 3
MASKED_FORMATS = {
    (16, (0x7C00, 0x03E0, 0x001F)): PixelFormat.RGB555_16BPP,
    (16, (0xF800, 0x07E0, 0x001F)): PixelFormat.RGB565_16BPP,
    (32, (0xFF0000, 0xFF00, 0xFF)): PixelFormat.RGB_32BPP,
}
PLAIN_FORMATS = {16: PixelFormat.RGB555_16BPP, 24: PixelFormat.RGB_24BPP, 32: PixelFormat.RGB_32BPP}
# The sizes of headers that a colour table may follow.
HEADERS_WITH_TABLE = (40, 108, 124)


def readable(header: bytes, table: bytes) -> bool:
    """Whether GDI+ makes a bitmap of its own from this one. It leaves others to GDI."""
    return _converter(header, table) is not None


def _converter(header: bytes, table: bytes):
    """What converts a row of the bitmap, or None for a format that GDI+ leaves to GDI."""
    depth, compression = struct.unpack_from("<HI", header, 14)
    if compression not in (BI_RGB, BI_RLE8, BI_BITFIELDS):
        return None
    if depth in (1, 4, 8):
        if len(header) not in HEADERS_WITH_TABLE:
            return None
        colors = [0xFF000000 | color for (color,) in struct.iter_unpack("<I", table[: len(table) // 4 * 4])]
        return indexed_rows(depth, colors)
    if compression == BI_RGB or depth == 24:
        pixel_format = PLAIN_FORMATS.get(depth)
    else:
        # A longer header has the masks in it, at the place where they follow a short one.
        data = (header + table)[40:52]
        pixel_format = MASKED_FORMATS.get((depth, struct.unpack("<III", data))) if len(data) == 12 else None
    return ROWS.get(pixel_format)


def read(header: bytes, table: bytes, bits: bytes) -> StoredPixels:
    """The pixels of a ``readable`` bitmap from its top row."""
    width, height = struct.unpack_from("<ii", header, 4)
    depth, compression = struct.unpack_from("<HI", header, 14)
    stride, rows = (width * depth + 31) // 32 * 4, abs(height)
    if compression == BI_RLE8:
        bits = bmp_runs(bits, 0, width, height)
    if height > 0:
        bits = b"".join(bits[at : at + stride] for at in range(stride * (rows - 1), -1, -stride))
    return StoredPixels(width, rows, stride, bits, _converter(header, table))


class _Rows:
    """A bitmap of 24 bits per pixel that drawing replaces. It keeps the colour of a pixel, and not its alpha."""

    def __init__(self, width: int, height: int):
        self.width, self.height = width, height
        self.stride = (width * 3 + 3) // 4 * 4
        self.bits = bytearray(self.stride * height)

    def blend(self, x: int, y: int, pixels: bytes) -> None:
        charge_painting(len(pixels) // 4 * FILTERED_PAINT)
        alphas = pixels[3::4]
        if alphas.count(255) != len(alphas):
            pixels = b"".join(unpremultiplied(pixels[at : at + 4]) for at in range(0, len(pixels), 4))
        at = self.stride * y + 3 * x
        for channel in range(3):
            self.bits[at + channel : at + 3 * len(alphas) : 3] = pixels[channel::4]


def scaled(
    image: StoredPixels, source: tuple[int, int, int, int], flips: tuple[int, int], size: tuple[int, int], mode: int
) -> tuple[bytes, bytes]:
    """The header and the bits of a rectangle of an image in another size.

    ``source`` counts rows from the top. GDI+ takes a pixel off its width and
    height, in the direction that ``flips`` has as 1 or -1.
    """
    x, y, width, height = source
    target = _Rows(*size)
    draw_image(
        target,
        image,
        (x, y, width - flips[0], height - flips[1]),
        (0, 0, *size),
        interpolation=mode,
        attributes=ImageAttributes(WrapMode.TILE_FLIP_XY),
    )
    header = struct.pack("<IiiHHIIiiII", 40, size[0], -size[1], 1, 24, BI_RGB, 0, 0, 0, 0, 0)
    return header, bytes(target.bits)


# GDI's own stretching takes the place of this one's.
LEFT_TO_GDI = InterpolationMode.NEAREST_NEIGHBOR
