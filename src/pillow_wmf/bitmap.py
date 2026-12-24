"""Packed DIB codecs, separate from WMF record framing and brush sampling."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache, partial, reduce
from itertools import chain
from operator import or_
from struct import iter_unpack, pack, pack_into, unpack_from

from PIL import Image, ImageChops

from .binary import FormatError, ResourceLimitError
from .budget import charge_bitmap_work
from .dib_header import CORE_SIZE, INFO_SIZE, RUNS, Compression, DIBHeader, dib_header, row_bytes
from .limits import DEFAULT_MAX_BITMAP_PIXELS as DEFAULT_MAX_BITMAP_PIXELS
from .limits import LARGE_BITMAP, largest_bitmap
from .objects import BitmapData
from .palette import DEFAULT_COLORS
from .sources import Source

ROW_BAND = 1 << 14  # Pixels of an indexed bitmap that are looked up at once.

# The depths that a bitmap may have by its compression.
DEPTHS = {
    Compression.RGB: (1, 2, 4, 8, 16, 24, 32, 64),
    Compression.RLE8: (8,),
    Compression.RLE4: (4,),
    Compression.BITFIELDS: (16, 32),
    Compression.JPEG: (0,),
    Compression.PNG: (0,),
    Compression.ALPHA_BITFIELDS: (16, 32),
    Compression.CMYK: (32,),
    Compression.CMYK_RLE8: (8,),
    Compression.CMYK_RLE4: (4,),
}
DECODED = Compression.RGB, *RUNS, Compression.BITFIELDS
MASKED = Compression.BITFIELDS, Compression.ALPHA_BITFIELDS
# Those whose size only the header has.
SIZED = *RUNS, Compression.JPEG, Compression.PNG, Compression.CMYK_RLE8, Compression.CMYK_RLE4

# For each bit of a byte from the left, 255 for the bytes that have it and 0 for the others.
BIT_LEVELS = [bytes(255 * (value >> 7 - bit & 1) for value in range(256)) for bit in range(8)]


class RejectedBitmap(FormatError):
    """A packed bitmap native GDI rejects: the call using it fails without effect."""


@dataclass(frozen=True)
class RGBBitmap(Source):
    """Immutable, top-down RGB pixels; storage orientation is a codec concern."""

    width: int
    height: int
    pixels: bytes
    coverage: bytes | None = None

    direct = True

    def __post_init__(self):
        if self.width <= 0 or self.height <= 0:
            raise ValueError("Bitmap dimensions must be positive")
        if not isinstance(self.pixels, bytes):
            raise TypeError("Bitmap pixels must be immutable bytes")
        if len(self.pixels) != self.width * self.height * 3:
            raise ValueError("RGB pixel length does not match bitmap dimensions")
        if self.coverage is not None and (
            not isinstance(self.coverage, bytes) or len(self.coverage) != self.width * self.height
        ):
            raise ValueError("Bitmap coverage must contain one byte per pixel")

    def pixel(self, x: int, y: int) -> tuple[int, int, int]:
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise IndexError("Bitmap pixel outside bounds")
        offset = (y * self.width + x) * 3
        return tuple(self.pixels[offset : offset + 3])

    def rows(self, top: int, stop: int) -> bytes:
        return self.pixels[3 * self.width * top : 3 * self.width * stop]

    def run(self, y: int, left: int, stop: int) -> bytes:
        row = y * self.width
        return self.pixels[3 * (row + left) : 3 * (row + stop)]

    def column(self, x: int, top: int, stop: int) -> list[bytes]:
        stride = 3 * self.width
        return [self.pixels[top * stride + 3 * x + channel : stop * stride : stride] for channel in range(3)]

    def gather(self, places, outside: bytes) -> bytes:
        pixels, width, height = self.pixels, self.width, self.height
        return b"".join(
            [
                pixels[(at := 3 * (y * width + x)) : at + 3] if 0 <= x < width and 0 <= y < height else outside
                for x, y in places
            ]
        )


@dataclass(frozen=True)
class IndexedBitmap(Source):
    """A picture that stays as the indexes in a colour table that a DIB stores, and is RGB only where it is read.

    ``data`` has nothing but its rows, ``stride`` bytes each, the last one
    first if they ``flip``, and ``colors`` one for every value of an index.
    """

    width: int
    height: int
    data: bytes | bytearray | memoryview
    stride: int
    depth: int
    flip: bool
    colors: tuple[tuple[int, int, int], ...]
    coverage: bytes | None = None

    direct = True

    # What these keep has no reference to the bitmap, which would last until the next garbage collection.
    @cached_property
    def _read(self):
        palette = bytes(chain.from_iterable(self.colors))
        return partial(_indexed_rows, self.width, self.height, self.data, self.stride, self.depth, self.flip, palette)

    @cached_property
    def _band(self):
        return lru_cache(maxsize=4)(self._read)

    @cached_property
    def _levels(self):
        return lru_cache(maxsize=8)(partial(_index_levels, self.colors, self.depth))

    @cached_property
    def _entries(self) -> list[bytes]:
        return [bytes(color) for color in self.colors]

    def decoded(self) -> RGBBitmap:
        return RGBBitmap(self.width, self.height, self.rows(0, self.height), self.coverage)

    def pixel(self, x: int, y: int) -> tuple[int, int, int]:
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise IndexError("Bitmap pixel outside bounds")
        bit = x * self.depth
        value = self.data[(self.height - 1 - y if self.flip else y) * self.stride + (bit >> 3)]
        return self.colors[value >> 8 - self.depth - (bit & 7) & (1 << self.depth) - 1]

    def row_pixels(self, columns: range, y: int):
        forward = columns if columns.step > 0 else columns[::-1]
        pixels = iter_unpack("3B", self.run(y, forward.start, forward.stop))
        return pixels if columns.step > 0 else reversed(list(pixels))

    def rows(self, top: int, stop: int) -> bytes:
        return self._read(top, stop)

    def run(self, y: int, left: int, stop: int) -> bytes:
        # Short rows are looked up together, and filters come back to the last few.
        height = max(1, ROW_BAND // self.width)
        top = y - y % height
        start = (y - top) * self.width
        return self._band(top, min(self.height, top + height))[3 * (start + left) : 3 * (start + stop)]

    def column(self, x: int, top: int, stop: int) -> list[bytes]:
        first = self.height - stop if self.flip else top
        start, end = first * self.stride + (x * self.depth >> 3), (first + stop - top) * self.stride
        values = bytes(self.data[start : end : self.stride])
        if self.flip:
            values = values[::-1]
        return [values.translate(levels) for levels in self._levels(x * self.depth & 7)]

    def gather(self, places, outside: bytes) -> bytes:
        data, depth, width, height = self.data, self.depth, self.width, self.height
        first, step = ((height - 1) * self.stride, -self.stride) if self.flip else (0, self.stride)
        colors, last, top = self._entries, 8 - depth, (1 << depth) - 1
        return b"".join(
            [
                colors[data[first + y * step + ((bit := x * depth) >> 3)] >> last - (bit & 7) & top]
                if 0 <= x < width and 0 <= y < height
                else outside
                for x, y in places
            ]
        )


def _indexed_rows(width, height, data, stride, depth, flip, palette, top, stop) -> bytes:
    """The RGB bytes of some rows of an ``IndexedBitmap``."""
    first = (height - stop if flip else top) * stride
    stored = memoryview(data)[first : first + (stop - top) * stride]
    mode = "P" if depth == 8 else f"P;{depth}"
    image = Image.frombuffer("P", (width, stop - top), stored, "raw", mode, stride, -1 if flip else 1)
    image.putpalette(palette)
    return image.convert("RGB").tobytes()


def _index_levels(colors, depth, start) -> list[bytes]:
    """The reds, the greens and the blues of the index at bit ``start``, from the left, for each value of its byte."""
    indexes = [value >> 8 - depth - start & (1 << depth) - 1 for value in range(256)]
    return [bytes(colors[index][channel] for index in indexes) for channel in range(3)]


def encode_dib24(bitmap: RGBBitmap | IndexedBitmap, *, top_down: bool = False) -> BitmapData:
    """Build a 40-byte BITMAPINFOHEADER and DWORD-aligned BGR scanlines."""
    width, height = bitmap.width, bitmap.height
    stride = row_bytes(width, 24)
    data = bytearray(dib_header(width, -height if top_down else height, 24, image_size=stride * height))
    rows = range(height) if top_down else range(height - 1, -1, -1)
    for y in rows:
        row = bytearray(bitmap.run(y, 0, width))
        row[0::3], row[2::3] = row[2::3], row[0::3]
        data.extend(row)
        data.extend(bytes(stride - width * 3))
    return BitmapData("dib", bytes(data))


def encode_dib(
    width, height, samples, *, depth, colors=(), masks=None, header_size=40, top_down=False, rle=False, color_usage=0
):
    """Record exact integer pixels, without quantization or palette selection.

    Indexed samples are table indexes; direct-colour samples are packed words
    in the requested RGB/mask layout. Samples are supplied top-to-bottom.
    For DIB_PAL_COLORS, colors contains WORD logical-palette indexes instead
    of RGB triples. DIB_PAL_INDICES has no table.
    """
    samples = tuple(samples)
    if width <= 0 or height <= 0 or len(samples) != width * height:
        raise ValueError("Invalid DIB dimensions or sample count")
    if depth not in (1, 4, 8, 16, 24, 32) or any(not 0 <= s < 1 << depth for s in samples):
        raise ValueError("Invalid DIB sample depth or value")
    if header_size not in (12, 40, 52, 56, 64, 108, 124):
        raise ValueError("Invalid DIB header size")
    if header_size == CORE_SIZE and (
        top_down or masks or rle or depth not in (1, 4, 8, 24) or max(width, height) > 65535
    ):
        raise ValueError("Unsupported Core DIB representation")
    if color_usage not in (0, 1, 2) or (color_usage and depth > 8) or (color_usage == 2 and colors):
        raise ValueError("Invalid DIB colour usage")
    if (
        depth <= 8
        and color_usage != 2
        and (not 0 < len(colors) <= 1 << depth or any(s >= len(colors) for s in samples))
    ):
        raise ValueError("DIB sample outside colour table")
    if color_usage == 1 and any(not isinstance(c, int) or not 0 <= c <= 65535 for c in colors):
        raise ValueError("Invalid DIB logical-palette index")
    if color_usage == 0 and any(len(c) != 3 or any(not 0 <= v <= 255 for v in c) for c in colors):
        raise ValueError("Invalid DIB colour table")
    if masks is not None and (depth not in (16, 32) or len(masks) != 3):
        raise ValueError("Bitfields require three masks and 16/32-bit pixels")
    if masks is not None:
        validate_masks(masks, depth)
    if header_size == CORE_SIZE and depth == 24 and colors:
        raise ValueError("Core RGB24 has no colour table")
    if rle and (depth not in (4, 8) or top_down or masks):
        raise ValueError("RLE requires bottom-up indexed pixels")
    if rle:
        compression = Compression.RLE8 if depth == 8 else Compression.RLE4
    else:
        compression = Compression.BITFIELDS if masks else Compression.RGB
    payload = bytearray()
    for y in range(height) if top_down else range(height - 1, -1, -1):
        row = samples[y * width : (y + 1) * width]
        if rle:
            # Deterministic encoded runs. More elaborate absolute/delta streams
            # can still be recorded losslessly through BitmapData.
            x = 0
            while x < width:
                end = x + 1
                while end < min(width, x + 255) and row[end] == row[x]:
                    end += 1
                payload.extend((end - x, row[x] if depth == 8 else row[x] * 17))
                x = end
            payload.extend((0, 0))
        else:
            packed = bytearray(row_bytes(width, depth))
            for x, value in enumerate(row):
                if depth < 8:
                    packed[x * depth // 8] |= value << (8 - depth - x * depth % 8)
                else:
                    start = x * (depth // 8)
                    packed[start : start + depth // 8] = value.to_bytes(depth // 8, "little")
            payload.extend(packed)
    if rle:
        payload.extend((0, 1))
    if header_size == CORE_SIZE:
        header = DIBHeader(CORE_SIZE, width, height, 1, depth).pack()
        table = tuple(colors)
        if depth <= 8 and color_usage != 2:
            table += ((0,) if color_usage == 1 else ((0, 0, 0),)) * ((1 << depth) - len(colors))
        packed_table = (
            pack("<" + "H" * len(table), *table)
            if color_usage == 1
            else bytes(v for r, g, b in table for v in (b, g, r))
        )
        return BitmapData("dib", header + packed_table + payload)
    fields = DIBHeader(
        header_size, width, -height if top_down else height, 1, depth, compression, len(payload), colors=len(colors)
    )
    header = bytearray(fields.pack().ljust(header_size, b"\0"))
    if header_size >= 108:
        pack_into("<I", header, 56, 0x73524742)  # LCS_sRGB; no external profile.
    if masks:
        if header_size == INFO_SIZE:
            header.extend(pack("<III", *masks))
        else:
            pack_into("<III", header, 40, *masks)
    table = (
        pack("<" + "H" * len(colors), *colors)
        if color_usage == 1
        else bytes(v for r, g, b in colors for v in (b, g, r, 0))
    )
    return BitmapData("dib", bytes(header) + table + payload)


@dataclass(frozen=True)
class DIBLayout:
    """Validated packed layout, before choosing full-image or scan-band decoding."""

    width: int
    height: int
    top_down: bool
    data: bytes
    offset: int
    depth: int
    compression: int
    image_size: int
    colors: tuple
    masks: tuple
    header_size: int
    color_usage: int = 0
    planes: int = 1

    @property
    def stride(self):
        return row_bytes(self.width, self.depth)

    @property
    def bits_size(self) -> int:
        """The pixel bytes GDI requires; each scan line is sized for every plane."""
        if self.compression in SIZED:
            return self.image_size
        return row_bytes(self.width * self.planes, self.depth) * self.height

    @property
    def complete(self) -> bool:
        """Whether the packed object contains the entire declared image."""
        return len(self.data) >= self.offset + self.bits_size

    def with_palette(self, palette) -> "DIBLayout":
        """The layout with RGB colours for its indexes into a logical palette, if it has those."""
        if not self.color_usage or self.depth > 8:
            return self
        if not palette:
            # Every DC holds a logical palette with entries, so this is a caller's error.
            raise ValueError("DIB palette resolution requires a logical palette with entries")
        indexes = self.colors if self.color_usage == 1 else range(1 << self.depth)
        return replace(self, colors=tuple(palette[i % len(palette)] for i in indexes), color_usage=0)

    def decode(self, rows: int | None = None, **options) -> RGBBitmap:
        """What ``source`` gives for the same arguments, all of it as RGB."""
        bitmap = self.source(rows, **options)
        return bitmap if isinstance(bitmap, RGBBitmap) else bitmap.decoded()

    def source(
        self,
        rows: int | None = None,
        *,
        replicate_channels=True,
        preserve_gaps=False,
        palette=None,
        clip_spans=None,
        gap_color=None,
        whole_bytes=False,
    ) -> RGBBitmap | IndexedBitmap:
        """Decode rows from the beginning of the pixel buffer, not a row offset.

        A large image with a colour table stays as it is stored until it is read.

        For direct RLE scans, ``clip_spans`` provides top-down clip intervals.
        ``gap_color`` selects a realized background instead of palette index 0;
        ``preserve_gaps`` retains coverage so unwritten pixels can be skipped.
        ``whole_bytes`` is that of ``decode_rle``.
        """
        if self.compression not in DECODED:
            raise RejectedBitmap(f"DIB compression {self.compression} has no RGB decoder")
        if self.color_usage and self.depth <= 8:
            return self.with_palette(palette).source(
                rows,
                replicate_channels=replicate_channels,
                preserve_gaps=preserve_gaps,
                clip_spans=clip_spans,
                gap_color=gap_color,
                whole_bytes=whole_bytes,
            )
        if rows is None:
            if not self.complete:
                raise RejectedBitmap("Truncated DIB pixel array")
            rows = self.height
        if not 0 < rows <= self.height:
            raise ValueError("DIB row count outside image")
        charge_bitmap_work(self.width * rows)
        if self.compression in RUNS:
            from .dib_rle import decode_rle

            if not self.complete:
                raise RejectedBitmap("Truncated DIB RLE pixel array")
            indexes, coverage = decode_rle(
                self.data[self.offset : self.offset + self.image_size],
                self.width,
                self.height,
                self.depth,
                clip_spans=None if clip_spans is None else lambda y: clip_spans(rows - 1 - y),
                whole_bytes=whole_bytes,
            )
            shown = None
            if preserve_gaps:
                shown = scan_lines(coverage, self.width, self.width, rows, flip=True).tobytes()
            colors = [*map(self.color, range(1 << self.depth)), *[(0, 0, 0)] * (256 - (1 << self.depth))]
            if gap_color is None or 0 not in coverage:
                return self._indexed(indexes, self.width, 8, rows, True, colors, shown)
            gap = 16 if self.depth == 4 else next((index for index in range(256) if index not in indexes), None)
            if gap is not None:
                _set_gaps(indexes, coverage, gap)
                colors[gap] = tuple(gap_color)
                return self._indexed(indexes, self.width, 8, rows, True, colors, shown)
            # No index is left for the gaps.
            image = Image.frombytes(
                "RGB",
                (self.width, rows),
                IndexedBitmap(self.width, rows, indexes, self.width, 8, True, tuple(colors)).rows(0, rows),
            )
            covered = scan_lines(coverage, self.width, self.width, rows, flip=True)
            image.paste(tuple(gap_color), mask=covered.point(lambda value: 0 if value else 255))
            return RGBBitmap(self.width, rows, image.tobytes(), shown)
        stride = self.stride
        if self.offset + stride * rows > len(self.data):
            raise RejectedBitmap("Truncated DIB pixel array")
        data = memoryview(self.data)[self.offset : self.offset + stride * rows]
        flip = not self.top_down
        if self.depth <= 8:
            return self._indexed(data, stride, self.depth, rows, flip, map(self.color, range(1 << self.depth)))
        size = self.depth // 8
        packed = scan_lines(data, stride, self.width * size, rows, flip=flip).tobytes()
        pixels = bytearray(self.width * rows * 3)
        if self.depth == 24:
            for channel in range(3):
                pixels[channel::3] = packed[2 - channel :: 3]
            return RGBBitmap(self.width, rows, bytes(pixels))
        color = bitfield_color if replicate_channels else _unwidened_color
        for channel, plane in enumerate(bitfield_planes(packed, size, self.masks, color)):
            pixels[channel::3] = plane
        return RGBBitmap(self.width, rows, bytes(pixels))

    def _indexed(self, data, stride, depth, rows, flip, colors, coverage=None) -> RGBBitmap | IndexedBitmap:
        bitmap = IndexedBitmap(self.width, rows, data, stride, depth, flip, tuple(colors), coverage)
        return bitmap if self.width * rows > LARGE_BITMAP else bitmap.decoded()

    def monochrome(self) -> RGBBitmap | IndexedBitmap:
        """Decode as GDI copies the image to a monochrome bitmap: ``white_entries``, or the pixels that are white."""
        if self.depth > 8:
            return self._white_pixels()
        white = self.white_entries()
        if self.compression in RUNS and self.color_usage != 2:
            if self.color_usage == 1:
                white[1:] = [False] * (len(white) - 1)  # Whatever the palette has for the later ones.
            # GDI writes the lowest bit of the other indexes as it is.
            white = [chosen or index & 1 for index, chosen in enumerate(white)]
        colors = tuple((255 * w,) * 3 for w in white)
        return replace(self, colors=colors, color_usage=0).source(gap_color=(0, 0, 0))

    def white_entries(self) -> list[bool]:
        """Which sample values become white in a monochrome bitmap.

        Of a colour table that is one entry: the first that is white or else
        the first that is nearest to it, by the sum of the squares. The other
        entries become black, even those with the same colour. Of palette
        indexes it is each whose colour in the default palette, whatever
        palette is selected, is nearer to white than to black. Without a table
        a monochrome image keeps its bits, and any other turns black.
        """
        count = 1 << self.depth
        if self.color_usage == 2:
            return [self.depth == 1 and index == 1 for index in range(count)]
        if self.color_usage == 1:
            colors = [DEFAULT_COLORS[index % len(DEFAULT_COLORS)] for index in self.colors]
            return [sum(color) > 3 * 127.5 for color in colors] + [False] * (count - len(colors))
        # Entries missing from a short table are black, and count.
        table = [self.color(index) for index in range(count)]
        chosen = min(range(count), key=lambda i: sum((255 - channel) ** 2 for channel in table[i]))
        return [index == chosen for index in range(count)]

    def _white_pixels(self) -> RGBBitmap:
        """White where a pixel of more than 8 bits is what white becomes with its masks, and black elsewhere.

        That has all the bits of its channels and no other, but only the high
        8 of a longer one: the others can't be had from a colour of 8 bits.
        """
        if not self.complete:
            raise RejectedBitmap("Truncated DIB pixel array")
        size, area = self.depth // 8, (self.width, self.height)
        if self.color_usage == 2:
            return RGBBitmap(*area, bytes(3 * self.width * self.height))
        charge_bitmap_work(self.width * self.height)
        data = memoryview(self.data)[self.offset : self.offset + self.stride * self.height]
        packed = scan_lines(data, self.stride, self.width * size, self.height, flip=not self.top_down).tobytes()
        lowest = [max(mask.bit_length() - 8, 0) for mask in self.masks]
        white = reduce(or_, (mask >> low << low for mask, low in zip(self.masks, lowest, strict=True)))
        white = white.to_bytes(4, "little")
        planes = [
            Image.frombytes("L", area, packed[i::size]).point([255 * (value == white[i]) for value in range(256)])
            for i in range(size)
        ]
        return RGBBitmap(*area, Image.merge("RGB", (reduce(ImageChops.darker, planes),) * 3).tobytes())

    def index(self, x, y, *, rows=None):
        """Read an uncompressed indexed sample in top-down coordinates."""
        if self.depth > 8 or self.compression in RUNS:
            raise ValueError("Random indexed access requires an uncompressed indexed DIB")
        rows = self.height if rows is None else rows
        if not (0 <= x < self.width and 0 <= y < rows):
            raise IndexError("DIB sample outside bounds")
        source_y = y if self.top_down else rows - 1 - y
        offset = self.offset + source_y * self.stride + x * self.depth // 8
        if offset >= len(self.data):
            raise RejectedBitmap("Truncated DIB pixel array")
        return (self.data[offset] >> (8 - self.depth - x * self.depth % 8)) & ((1 << self.depth) - 1)

    def bit_row(self, y: int) -> bytes:
        """The pixels of a row of a complete 1-bpp DIB, 0 or 255 each."""
        start = self.offset + (y if self.top_down else self.height - 1 - y) * self.stride
        packed = self.data[start : start + self.stride]
        return Image.frombytes("1", (8 * len(packed), 1), packed).convert("L").tobytes()[: self.width]

    def bits(self) -> Image.Image:
        """The pixels of a complete 1-bpp DIB as a picture, 0 or 255 each."""
        packed = self.data[self.offset : self.offset + self.height * self.stride]
        order = self.stride, 1 if self.top_down else -1
        return Image.frombytes("1", (self.width, self.height), packed, "raw", "1", *order).convert("L")

    def bit_column(self, x: int) -> bytes:
        """The pixels of a column of a complete 1-bpp DIB from the top, 0 or 255 each."""
        packed = self.data[self.offset + x // 8 : self.offset + self.height * self.stride : self.stride]
        return (packed if self.top_down else packed[::-1]).translate(BIT_LEVELS[x % 8])

    def color(self, index):
        # Indexes past a short colour table realize as black.
        return self.colors[index] if index < len(self.colors) else (0, 0, 0)


def scan_lines(data, stride, width, rows, *, flip=False):
    """``width`` bytes of each of ``rows`` scan lines ``stride`` apart, as a top-down "L" image."""
    image = Image.frombuffer("L", (stride, rows), data, "raw", "L", 0, -1 if flip else 1)
    return image if width == stride else image.crop((0, 0, width, rows))


def _set_gaps(indexes: bytearray, coverage: bytes, gap: int) -> None:
    """Give the pixels without coverage, whose index is 0, the index ``gap``."""
    marks = bytes((gap, *bytes(255)))
    for at in range(0, len(indexes), ROW_BAND):
        part = slice(at, at + ROW_BAND)
        indexes[part] = _either(indexes[part], coverage[part].translate(marks))


def _either(first: bytes, second: bytes) -> bytes:
    return (int.from_bytes(first, "little") | int.from_bytes(second, "little")).to_bytes(len(first), "little")


def _mask_field(mask):
    """GDI's shift and width for a channel mask, from its lowest run of set bits."""
    low = (mask & -mask).bit_length() - 1
    run = mask >> low
    bits = (~run & (run + 1)).bit_length() - 1
    return (low if bits <= 8 else low + bits - 8), bits


def bitfield_color(value, masks, *, replicate=True):
    """A bit-field sample as GDI converts it to RGB.

    Each channel keeps every bit its mask selects, shifted by the mask's
    lowest run of set bits. A field narrower than 8 bits is widened by
    copying it into its low bits. The channels are combined without
    clamping, so a mask whose bits extend past that run carries into the
    following channel. GDI copies a narrow field only once, so a very narrow
    one leaves the rest of the byte empty.
    """
    combined = 0
    for position, mask in enumerate(masks):
        shift, bits = _mask_field(mask)
        field = (value & mask) >> shift
        if bits < 8:
            field <<= 8 - bits
            if replicate:
                field |= field >> bits
        combined |= field << (8 * position)
    return combined & 255, combined >> 8 & 255, combined >> 16 & 255


_unwidened_color = partial(bitfield_color, replicate=False)


def bitfield_planes(packed: bytes, size: int, masks: tuple[int, ...], color: Callable) -> Iterator[bytes]:
    """One channel after the other of samples of ``size`` bytes, as ``color(sample, masks)`` converts each of them.

    GDI and GDI+ have a ``color`` each, as they widen narrow fields differently.
    Every bit that it gives must be constant or come from one bit of the sample,
    so that the bytes of a sample convert apart and combine by OR.
    """
    for tables in _field_tables(size, masks, color):
        plane = None
        for place, table in tables:
            part = packed[place::size].translate(table)
            plane = part if plane is None else _either(plane, part)
        yield bytes(len(packed) // size) if plane is None else plane


@lru_cache(maxsize=32)
def _field_tables(size, masks, color):
    """For each channel, what each byte of a ``size`` byte sample adds to it: (byte, 256-entry table) pairs."""
    none, bits = color(0, masks), [color(1 << bit, masks) for bit in range(8 * size)]
    channels = []
    for channel, constant in enumerate(none):
        tables = []
        for place in range(size):
            table = [constant]
            for bit in bits[8 * place : 8 * place + 8]:
                table += [level | bit[channel] for level in table]
            if any(table):
                tables.append((place, bytes(table)))
        channels.append(tuple(tables))
    return tuple(channels)


def valid_masks(masks):
    """Whether channel masks are nonzero, disjoint and contiguous, as HALFTONE requires."""
    used = 0
    for mask in masks:
        run = mask // (mask & -mask) if mask else 0
        if not mask or mask & used or run & (run + 1):
            return False
        used |= mask
    return True


def validate_masks(masks, depth):
    """Check channel masks that a caller supplies: each nonzero, contiguous and apart from the others."""
    used = 0
    for mask in masks:
        if not 0 < mask < 1 << depth or mask & used:
            raise ValueError("Invalid or overlapping DIB channel masks")
        field = mask // (mask & -mask)
        if field & (field + 1):
            raise ValueError("Non-contiguous DIB channel mask")
        used |= mask


def read_pattern_dib(
    bitmap: BitmapData, *, color_usage: int = 0, max_pixels: int = DEFAULT_MAX_BITMAP_PIXELS
) -> DIBLayout:
    """The layout of a DIB pattern, whose bits follow a table of palette indices at the next DWORD.

    The allocation's tail is zero-filled, unlike the separate header and bits
    pointers used by transfer records.
    """
    layout = read_dib(bitmap, color_usage=color_usage, max_pixels=max_pixels)
    padding = -layout.offset % 4 if color_usage == 1 and layout.complete else 0
    return replace(layout, offset=layout.offset + padding, data=layout.data + bytes(padding)) if padding else layout


def read_dib(bitmap: BitmapData, *, color_usage: int = 0, max_pixels: int = DEFAULT_MAX_BITMAP_PIXELS) -> DIBLayout:
    """Validate the supported packed DIB layout without allocating pixels.

    Core, Info, V2, V3, OS/2 2.x, V4 and V5 headers; RGB tables, direct RGB,
    bitfields and RLE4/RLE8. JPEG, PNG, alpha bit fields, CMYK and 2- or
    64-bit layouts parse, but transfers do not draw them, as natively.
    Logical-palette references remain unresolved until decoding.
    The decoder checks the required pixel extent; bands may omit other rows.
    """
    if max_pixels < 0:
        raise ValueError("Bitmap pixel limit must be nonnegative")
    if bitmap.format != "dib":
        # Players give every DIB call a packed DIB; Bitmap16 goes to read_bitmap16.
        raise ValueError(f"Expected a packed DIB, not {bitmap.format}")
    if color_usage not in (0, 1, 2):
        raise RejectedBitmap(f"DIB colour usage {color_usage}")
    data = bitmap.data
    header_size, width, signed_height, planes, depth, compression, image_size, _, _, colors, _ = DIBHeader.read(data)
    # GDI reads a 12-byte core header, or any larger header from 40 to 248
    # bytes through its BITMAPINFOHEADER fields; OS/2 short headers fail.
    if header_size != CORE_SIZE and not INFO_SIZE <= header_size <= 248:
        raise RejectedBitmap(f"DIB header size {header_size}")
    if len(data) < header_size:
        raise RejectedBitmap("Truncated DIB header")
    if width <= 0 or signed_height == 0 or not planes:
        raise RejectedBitmap("Invalid DIB dimensions or plane count")
    if (
        depth not in DEPTHS.get(compression, ())
        or (header_size == CORE_SIZE and depth not in (1, 4, 8, 24))
        # Channel masks follow a 40-byte header or lie within a V2 or later one.
        or (compression in MASKED and INFO_SIZE < header_size < 52)
    ):
        raise RejectedBitmap(f"DIB depth {depth}, compression {compression}")
    height = abs(signed_height)
    if width * height > largest_bitmap(max_pixels, len(data)):
        raise ResourceLimitError("Decoded bitmap pixel limit exceeded, which a larger max_bitmap_pixels raises")
    offset = header_size
    masks = (0x7C00, 0x03E0, 0x001F) if depth == 16 else (0xFF0000, 0xFF00, 0xFF)
    if compression in MASKED and header_size != 64:  # OS/2 compression 3 is Huffman, not masks.
        if len(data) < 52:
            raise RejectedBitmap("Truncated DIB channel masks")
        masks = unpack_from("<III", data, 40)
        if not all(masks):
            raise RejectedBitmap("Empty DIB channel mask")
        if header_size == INFO_SIZE:
            # BI_ALPHABITFIELDS carries an alpha mask after the colour masks.
            offset += 16 if compression == Compression.ALPHA_BITFIELDS else 12
    # Colour-space/profile fields are retained but not interpreted. The RGB
    # playback device has ICM disabled; in particular, linked paths are never
    # opened. Packed V5 profiles follow the pixel array, not the colour table.
    if 0 < depth <= 8:
        # A larger colour count is clamped: the bits follow a full table.
        colors = min(colors, 1 << depth) or 1 << depth
    if color_usage == 0:
        entry_size = 3 if header_size == CORE_SIZE else 4
    else:
        entry_size = 2 if color_usage == 1 else 0
    table_start = offset
    offset += colors * entry_size
    # biSizeImage may be zero for BI_RGB. Compute the required extent rather
    # than trusting it as an allocation size or assuming a BMP file header.
    if offset > len(data):
        raise RejectedBitmap("Truncated DIB colour table")
    table = ()
    if depth <= 8 and entry_size:
        table = tuple(
            tuple(data[i : i + 3][::-1]) if color_usage == 0 else unpack_from("<H", data, i)[0]
            for i in range(table_start, offset, entry_size)
        )
    return DIBLayout(
        width,
        height,
        signed_height < 0,
        data,
        offset,
        depth,
        compression,
        image_size,
        table,
        masks,
        header_size,
        color_usage,
        planes,
    )


def decode_dib(
    bitmap: BitmapData, *, color_usage: int = 0, max_pixels: int = DEFAULT_MAX_BITMAP_PIXELS, palette=None
) -> RGBBitmap:
    """Decode a complete packed DIB into immutable top-down RGB pixels."""
    return read_dib(bitmap, color_usage=color_usage, max_pixels=max_pixels).decode(palette=palette)
