"""Bitmaps of GDI records that GDI+ scales by itself, before it gives them to GDI in their final size."""

import struct
from functools import partial

from ..geometry import charge_painting
from .areas import Box
from .constants import InterpolationMode, PixelFormat, WrapMode
from .image_drawing import draw_image
from .objects import ImageAttributes
from .pixels import ROWS, StoredPixels, indexed_rows

BI_RGB, BI_RLE8, BI_BITFIELDS = 0, 1, 3
MASKED_FORMATS = {
    (16, (0x7C00, 0x03E0, 0x001F)): PixelFormat.RGB555_16BPP,
    (16, (0xF800, 0x07E0, 0x001F)): PixelFormat.RGB565_16BPP,
    (32, (0xFF0000, 0xFF00, 0xFF)): PixelFormat.RGB_32BPP,
}
PLAIN_FORMATS = {16: PixelFormat.RGB555_16BPP, 24: PixelFormat.RGB_24BPP, 32: PixelFormat.RGB_32BPP}
CENSUS_SIZE, CENSUS_STEP, CENSUS_COLORS = 128 * 128, 6, 20  # Of ``halftone.classify_content``.
COARSE = bytes(value & 252 for value in range(256))
# The sizes of headers that a colour table may follow.
HEADERS_WITH_TABLE = (40, 108, 124)


def readable(header: bytes, table: bytes, bits: bytes) -> bool:
    """Whether GDI+ makes a bitmap of its own from this one. It leaves others to GDI."""
    if _converter(header, table) is None:
        return False
    width, height = struct.unpack_from("<ii", header, 4)
    return struct.unpack_from("<I", header, 16)[0] != BI_RLE8 or _unpacked_runs(bits, width, height) is not None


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
        bits = _unpacked_runs(bits, width, height)
    if height > 0:
        bits = b"".join(bits[at : at + stride] for at in range(stride * (rows - 1), -1, -stride))
    return StoredPixels(width, rows, stride, bits, _converter(header, table))


def _unpacked_runs(data: bytes, width: int, height: int) -> bytes | None:
    """Rows of run-length encoded indexes with their padding, in the order of the file.

    What the runs leave out has the index 0, and what reaches beyond a row is
    cut off. None where GDI+ leaves the bitmap to GDI: without runs, or with
    runs beyond its last row.
    """
    rows = [bytearray(width) for _ in range(abs(height))]
    padding = bytes(-width % 4)
    at = x = y = 0
    if not data:
        return None
    while at + 1 < len(data):
        count, value = data[at : at + 2]
        at += 2
        if count or value > 2:
            if y >= len(rows):
                return None
            indexes = bytes((value,)) * count if count else data[at : at + value]
            if not count:
                at += value + value % 2
            visible = indexes[: max(width - x, 0)]
            rows[y][x : x + len(visible)] = visible
            x += len(indexes)
        elif value == 0:
            x, y = 0, y + 1
        elif value == 1:
            break
        elif at + 1 < len(data):
            x, y = x + data[at], y + data[at + 1]
            at += 2
        else:
            break
    return b"".join(bytes(row) + padding for row in rows)


class _Rows:
    """A bitmap of 24 bits per pixel that drawing replaces.

    GDI+ only divides colours by their alpha if the bitmap has one as well, so
    they stay multiplied by it here. Averages of opaque pixels can fall short
    of full opacity, and are darker than they should be then.
    """

    def __init__(self, width: int, height: int):
        self.width, self.height = width, height
        self.stride = (width * 3 + 3) // 4 * 4
        self.bits = bytearray(self.stride * height)

    def blend(self, x: int, y: int, pixels: bytes) -> None:
        charge_painting(len(pixels) // 4)
        count, at = len(pixels) // 4, self.stride * y + 3 * x
        for channel in range(3):
            self.bits[at + channel : at + 3 * count : 3] = pixels[channel::4]

    def colorful(self, box: Box) -> bool:
        """Whether GDI finds more than a few colors, whichever of the rows in a box it looks at."""
        left, top, right, bottom = max(box[0], 0), max(box[1], 0), min(box[2], self.width), min(box[3], self.height)
        if left >= right or top >= bottom:
            return True  # Nothing shows anyway.
        for first in range(top, top + CENSUS_STEP):
            colors = set()
            for y in range(first, bottom, CENSUS_STEP):
                row = self.bits[self.stride * y + 3 * left : self.stride * y + 3 * right]
                # GDI does not tell greys apart that are nearly the same.
                colors.update(zip(*(bytes(row[channel::3]).translate(COARSE) for channel in range(3)), strict=True))
                if len(colors) > CENSUS_COLORS + 1:
                    break
            else:
                return False
        return True


def scaled(
    image: StoredPixels,
    source: tuple[int, int, int, int],
    flips: tuple[int, int],
    size: tuple[int, int],
    mode: int,
    shown: Box | None = None,
) -> tuple[bytes, bytes]:
    """The header and the bits of a rectangle of an image in another size.

    ``source`` counts rows from the top. GDI+ takes a pixel off its width and
    height, in the direction that ``flips`` has as 1 or -1. Pixels beyond
    ``shown`` stay black where they make no difference. GDI looks at the colors
    of the whole bitmap to choose how it copies it, so some have to be there.
    """
    x, y, width, height = source
    target = _Rows(*size)
    draw = partial(
        draw_image,
        target,
        image,
        (x, y, width - flips[0], height - flips[1]),
        (0, 0, *size),
        interpolation=mode,
        attributes=ImageAttributes(WrapMode.TILE_FLIP_XY),
    )
    if shown is not None and size[0] * size[1] > CENSUS_SIZE:
        draw(shown=shown)
    else:
        shown = None
    if shown is None or not target.colorful(shown):
        draw()
    header = struct.pack("<IiiHHIIiiII", 40, size[0], -size[1], 1, 24, BI_RGB, 0, 0, 0, 0, 0)
    return header, bytes(target.bits)


# GDI's own stretching takes the place of this one's.
LEFT_TO_GDI = InterpolationMode.NEAREST_NEIGHBOR
