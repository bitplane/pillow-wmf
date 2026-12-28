"""Pixels of bitmaps in GDI+'s working format, whatever format they are stored in.

The working format is 32-bit premultiplied ARGB: rows of bytes in the order
blue, green, red, alpha. A ``PixelSource`` gives one row at a time, so that a
drawing costs what it shows and not what the image holds.
"""

import weakref
from array import array
from bisect import bisect_left
from collections.abc import Callable, Sequence
from functools import cached_property, lru_cache, partial
from typing import Protocol

from PIL import Image

from ..binary import FormatError, ResourceLimitError
from ..budget import charge_bitmap_work
from ..limits import DEFAULT_MAX_BITMAP_PIXELS
from . import compositing
from .compositing import LIMITS, LINEAR_ONE, OPAQUE
from .constants import PixelFormat
from .images import Bitmap

TRANSPARENT_PIXEL = bytes(4)
ROW_CACHE = 64
REFERENCE_DPI = (96.0, 96.0)
# By the bits of a pixel and the masks for red, green and blue.
MASKED_FORMATS = {
    (16, (0x7C00, 0x03E0, 0x001F)): PixelFormat.RGB555_16BPP,
    (16, (0xF800, 0x07E0, 0x001F)): PixelFormat.RGB565_16BPP,
    (32, (0xFF0000, 0xFF00, 0xFF)): PixelFormat.RGB_32BPP,
}


def instance_cache(instance, method: Callable, maxsize: int | None) -> Callable:
    """A cache of an instance's own method, for the instance to keep.

    It does not hold the instance, which would otherwise stay in memory with all
    cached rows until Python looks for cycles. So keep the instance, not only this.
    """
    return lru_cache(maxsize=maxsize)(partial(method, weakref.proxy(instance)))


class PixelSource(Protocol):
    """Premultiplied rows with random access. ``dpi`` gives source rectangles in inches their size."""

    width: int
    height: int
    dpi: tuple[float, float]

    def row(self, y: int) -> bytes: ...


class UnreadableImage(FormatError):
    """GDI+ cannot convert this image either, and draws nothing in its place."""


premultiplied = lru_cache(maxsize=65536)(compositing.premultiplied)
unpremultiplied = lru_cache(maxsize=65536)(compositing.unpremultiplied)


def premultiply(row: bytes) -> bytes:
    """Straight BGRA pixels, premultiplied: a row, or a whole image at once."""
    alphas = row[3::4]
    if alphas.count(OPAQUE) == len(alphas):
        return bytes(row)
    # Pillow rounds as GDI+ does, and treats all three colours alike, whatever their order.
    pixels = Image.frombuffer("RGBA", (len(alphas), 1), row, "raw", "RGBA", 0, 1)
    return pixels.convert("RGBa").tobytes()


def color_bytes(color: int) -> bytes:
    """A 0xAARRGGBB integer as BGRA bytes, without premultiplication."""
    return (color & 0xFFFFFFFF).to_bytes(4, "little")


def _signed(value: int) -> int:
    return value - 0x10000 if value & 0x8000 else value


@lru_cache(maxsize=65536)
def _level(value: int) -> int:
    """The 8-bit sRGB level of a 16-bit channel, which holds linear light."""
    value = _signed(value)
    if value < 1:
        return 0
    return bisect_left(LIMITS, value) if value < LINEAR_ONE else 255


def _straight64(blue: int, green: int, red: int, alpha: int) -> bytes:
    signed = _signed(alpha)
    level = 0 if signed < 1 else signed * 255 >> 13 if signed < LINEAR_ONE else 255
    return bytes((_level(blue), _level(green), _level(red), level))


def _pixel64(*channels: int) -> bytes:
    return premultiplied(_straight64(*channels))


def _divided(value: int, alpha: int) -> int:
    """The division by alpha truncates towards zero, and its result to 16 bits."""
    quotient = (abs(_signed(value)) << 13) // alpha
    return (quotient if _signed(value) >= 0 else -quotient) & 0xFFFF


def _straight64_premultiplied(blue: int, green: int, red: int, alpha: int) -> bytes:
    if 1 <= alpha <= LINEAR_ONE + 1:
        blue, green, red = (_divided(value, alpha) for value in (blue, green, red))
    return _straight64(blue, green, red, alpha)


def _pixel64_premultiplied(*channels: int) -> bytes:
    return premultiplied(_straight64_premultiplied(*channels))


def _wide(channels: int, convert: Callable[..., bytes]):
    def row(data: bytes, width: int) -> bytes:
        samples = memoryview(data)[: width * channels * 2].tobytes()
        values = [int.from_bytes(samples[at : at + 2], "little") for at in range(0, len(samples), 2)]
        return b"".join(convert(*values[at : at + channels]) for at in range(0, len(values), channels))

    return row


def _five(value: int) -> int:
    return value << 3 | value >> 2


@lru_cache(maxsize=65536)
def _pixel565(value: int) -> bytes:
    green = value >> 5 & 63
    return bytes((_five(value & 31), green << 2 | green >> 4, _five(value >> 11), OPAQUE))


@lru_cache(maxsize=65536)
def _pixel555(value: int) -> bytes:
    return bytes((_five(value & 31), _five(value >> 5 & 31), _five(value >> 10 & 31), OPAQUE))


def _pixel1555(value: int) -> bytes:
    """Zero without the alpha bit, as the colour is premultiplied."""
    return _pixel555(value) if value & 0x8000 else TRANSPARENT_PIXEL


def _high(convert: Callable[[int], bytes]):
    def row(data: bytes, width: int) -> bytes:
        return b"".join(convert(data[at] | data[at + 1] << 8) for at in range(0, 2 * width, 2))

    return row


def _row24(data: bytes, width: int) -> bytes:
    row = bytearray(b"\xff" * (4 * width))
    for channel in range(3):
        row[channel::4] = data[channel : 3 * width : 3]
    return bytes(row)


def _row32(data: bytes, width: int) -> bytes:
    row = bytearray(data[: 4 * width])
    row[3::4] = b"\xff" * width
    return bytes(row)


ROWS: dict[int, Callable[[bytes, int], bytes]] = {
    PixelFormat.RGB555_16BPP: _high(_pixel555),
    PixelFormat.RGB565_16BPP: _high(_pixel565),
    PixelFormat.ARGB1555_16BPP: _high(_pixel1555),
    # GDI+ does not draw these. We do, on purpose. They have 65536 shades by its documentation, unlike the channels of
    # 16 bits below, of which 1.0 is 0x2000.
    PixelFormat.GRAYSCALE_16BPP: _high(lambda value: bytes((value >> 8,) * 3 + (OPAQUE,))),
    PixelFormat.RGB_24BPP: _row24,
    PixelFormat.RGB_32BPP: _row32,
    PixelFormat.ARGB_32BPP: lambda data, width: premultiply(data[: 4 * width]),
    PixelFormat.PARGB_32BPP: lambda data, width: data[: 4 * width],
    PixelFormat.RGB_48BPP: _wide(3, lambda *colors: _pixel64(*colors, LINEAR_ONE)),
    PixelFormat.ARGB_64BPP: _wide(4, _pixel64),
    PixelFormat.PARGB_64BPP: _wide(4, _pixel64_premultiplied),
}


# The formats with alpha again, as straight BGRA pixels, which image effects work on.
STRAIGHT_ROWS: dict[int, Callable[[bytes, int], bytes]] = {
    PixelFormat.ARGB1555_16BPP: _high(lambda value: _pixel555(value)[:3] + (b"\xff" if value & 0x8000 else b"\0")),
    PixelFormat.ARGB_32BPP: lambda data, width: bytes(data[: 4 * width]),
    PixelFormat.PARGB_32BPP: lambda data, width: b"".join(
        unpremultiplied(data[at : at + 4]) for at in range(0, 4 * width, 4)
    ),
    PixelFormat.ARGB_64BPP: _wide(4, _straight64),
    PixelFormat.PARGB_64BPP: _wide(4, _straight64_premultiplied),
}


def turned_over(rows: bytes, stride: int, height: int) -> bytes:
    """The rows of a bitmap in the opposite order."""
    return b"".join(rows[at : at + stride] for at in range(stride * (height - 1), -1, -stride))


def indexed_rows(bits: int, palette: Sequence[int], convert=premultiplied) -> Callable[[bytes, int], bytes]:
    """The conversion of rows with this palette, whose missing entries are opaque black."""
    colors = [convert(color_bytes(color)) for color in palette[: 1 << bits]]
    colors += [b"\x00\x00\x00\xff"] * ((1 << bits) - len(colors))
    per_byte, mask = 8 // bits, (1 << bits) - 1
    shifts = range(8 - bits, -1, -bits)
    groups = [b"".join(colors[byte >> shift & mask] for shift in shifts) for byte in range(256)]

    def row(data: bytes, width: int) -> bytes:
        count = -(-width // per_byte)
        return b"".join(map(groups.__getitem__, data[:count]))[: 4 * width]

    return row


INDEX_BITS = {PixelFormat.INDEXED_1BPP: 1, PixelFormat.INDEXED_4BPP: 4, PixelFormat.INDEXED_8BPP: 8}


def check_size(width: int, height: int, limit: int = DEFAULT_MAX_BITMAP_PIXELS) -> None:
    if width < 1 or height < 1:
        raise FormatError(f"An image of {width}x{height} pixels")
    if width * height > limit:
        raise ResourceLimitError(f"An image of {width}x{height} pixels exceeds the limit of {limit}")


class StoredPixels:
    """Rows of one of GDI+'s pixel formats, converted when they are read.

    ``straight`` converts them without premultiplication, where that differs.
    ``without_alpha`` tells whether GDI+ has the image as 24-bit RGB, which
    a table for alpha leaves opaque. Its PNG, GIF and TIFF decoders give
    pixels with alpha even where a file has none. ``approximation`` says how
    the colours differ from those of GDI+, if they do.
    """

    def __init__(
        self,
        width,
        height,
        stride,
        data,
        convert,
        dpi=REFERENCE_DPI,
        *,
        straight=None,
        without_alpha: bool = False,
    ):
        if len(data) < stride * height:
            raise FormatError("Truncated bitmap data")
        self.width, self.height, self.dpi = width, height, dpi

        @lru_cache(maxsize=ROW_CACHE)
        def row(y: int) -> bytes:
            charge_bitmap_work(width)
            return convert(data[y * stride : (y + 1) * stride], width)

        def straight_row(y: int) -> bytes:
            charge_bitmap_work(width)
            return straight(data[y * stride : (y + 1) * stride], width)

        self.row = row
        self.straight_row = straight_row if straight is not None else row
        self.without_alpha = without_alpha
        self.approximation: str | None = None

    @classmethod
    def from_bitmap(cls, bitmap: Bitmap, limit: int = DEFAULT_MAX_BITMAP_PIXELS) -> "StoredPixels":
        """An uncompressed ``Bitmap`` object."""
        check_size(bitmap.width, bitmap.height, limit)
        pixel_format = bitmap.pixel_format & 0xFFFFFF
        if pixel_format in INDEX_BITS:
            bits, colors = INDEX_BITS[pixel_format], bitmap.palette.colors
            convert, straight = indexed_rows(bits, colors), indexed_rows(bits, colors, bytes)
        else:
            convert, straight = ROWS.get(pixel_format), STRAIGHT_ROWS.get(pixel_format)
        if convert is None:
            raise UnreadableImage(f"GDI+ does not convert pixel format {bitmap.pixel_format:#x}")
        without_alpha = pixel_format == PixelFormat.RGB_24BPP
        size = bitmap.width, bitmap.height, bitmap.row_size
        return cls(*size, bitmap.data, convert, straight=straight, without_alpha=without_alpha)


class BlankPixels:
    """One transparent pixel, which GDI+ samples where a source rectangle misses its image."""

    width = height = 1
    dpi = REFERENCE_DPI

    def row(self, y: int) -> bytes:
        return TRANSPARENT_PIXEL


class CroppedRows:
    """The rows ``top`` to ``bottom`` of a source as an image of its own."""

    def __init__(self, source: PixelSource, top: int, bottom: int):
        self.width, self.height, self.dpi = source.width, bottom - top, source.dpi
        self._source, self._top = source, top

    def row(self, y: int) -> bytes:
        return self._source.row(y + self._top)


class TurnedPixels:
    """A source after one of the seven turns and flips of ``RotateFlipType``.

    ``swap`` exchanges the axes first. Then ``flip_x`` and ``flip_y`` mirror the result.
    """

    def __init__(self, source: PixelSource, *, swap: bool, flip_x: bool, flip_y: bool):
        self._source, self._swap, self._flip_x, self._flip_y = source, swap, flip_x, flip_y
        self.width, self.height, self.dpi = source.width, source.height, source.dpi
        if swap:
            self.width, self.height = self.height, self.width
            self.dpi = self.dpi[::-1]
        self.row = instance_cache(self, TurnedPixels._turned_row, ROW_CACHE)

    def _source_row(self, y: int) -> array:
        """Whole pixels, which only move, so the order of their bytes does not matter."""
        # Some sources calculate what is sliced, and have no rows of bytes.
        return array("I", self._source.row(y)[0 : 4 * self._source.width])

    @cached_property
    def _pixels(self) -> array:
        charge_bitmap_work(self.width * self.height)
        pixels = array("I")
        for y in range(self._source.height):
            pixels += self._source_row(y)
        return pixels

    def _turned_row(self, y: int) -> bytes:
        if self._flip_y:
            y = self.height - 1 - y
        row = self._pixels[y :: self._source.width] if self._swap else self._source_row(y)
        if self._flip_x:
            row.reverse()
        return row.tobytes()
