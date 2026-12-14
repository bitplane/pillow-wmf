"""What Windows' image decoders do where Pillow does something else."""

import struct
import zlib
from collections.abc import Iterator, Sequence
from functools import lru_cache

from PIL import Image

from ..gdi import UnsupportedOperation

Color = tuple[int, int, int, int]  # Red, green, blue and alpha.

PNG = b"\x89PNG\r\n\x1a\n"
# Seven passes of left, top, and steps across and down.
PNG_PASSES = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))
PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
PNG_PIECE = 0xFE00  # Longer rows are inflated in pieces of this size.

# sRGB levels by linear light, and the other way around with the points between which light is interpolated.
LIGHT_STEPS = 3354
BLACK, EMPTY = b"\0\0\0\xff", (0, 0, 0, 0)


def _light(level: float) -> float:
    return level / 12.92 if level <= 0.04045 else ((level + 0.055) / 1.055) ** 2.4


LIGHT = [_light(level / 255) for level in range(256)] + [1.0]


@lru_cache(maxsize=1 << 16)
def grey_level(value: int) -> int:
    """The 8-bit level of a 16-bit grey, which Windows calculates through linear light."""
    index, rest = divmod(value * 0xFF01 >> 8, 1 << 16)
    light = LIGHT[index] + (LIGHT[index + 1] - LIGHT[index]) * rest / (1 << 16)
    light = int(light * LIGHT_STEPS + 0.5) / LIGHT_STEPS
    return int(255 * (12.92 * light if light <= 0.0031308 else 1.055 * light ** (1 / 2.4) - 0.055) + 0.5)


def png_chunks(data: bytes) -> Iterator[tuple[int, bytes, int]]:
    """Position, name and size of each chunk, also of one that the end of the file cuts off."""
    at = len(PNG)
    while at + 8 < len(data):
        size, name = struct.unpack_from(">I4s", data, at)
        yield at, name, size
        at += size + 12


def png_chunk(data: bytes, wanted: bytes) -> bytes | None:
    """The first chunk of a type before the image data."""
    for at, name, size in png_chunks(data):
        if name == wanted:
            return data[at + 8 : at + 8 + size]
        if name == b"IDAT":
            break
    return None


def complete_png(data: bytes, header: bytes) -> bytes:
    """A file whose rows end early, with zeros for the missing ones; others unchanged.

    Windows drops the row in which the file ends, or the piece of a long one.
    If only the compressed data ends, it keeps what it has of the last row.
    """
    width, height, depth, kind, _, _, interlaced = struct.unpack(">IIBBBBB", header[:13])
    bits = depth * PNG_CHANNELS.get(kind, 0)

    def row_size(columns: int) -> int:
        return 1 + (columns * bits + 7) // 8 if columns > 0 else 0

    size = row_size(width)
    expected = size * height
    if interlaced:
        expected = sum(
            row_size((width - left + across - 1) // across) * max((height - top + down - 1) // down, 0)
            for left, top, across, down in PNG_PASSES
        )
    start, parts = 0, []
    for at, name, length in png_chunks(data):
        if name == b"IEND" or parts and at + 12 + length > len(data):
            break
        if name == b"IDAT" and length:
            start = start or at
            parts.append(data[at + 8 : at + 8 + length])
    inflater = zlib.decompressobj()
    try:
        rows = inflater.decompress(b"".join(parts), expected)
    except zlib.error:
        return data
    if not parts or not bits or len(rows) == expected:
        return data
    if interlaced:
        raise UnsupportedOperation("an interlaced PNG image that is not complete")
    if not inflater.eof:
        rest = len(rows) % size
        rows = rows[: len(rows) - rest + rest // PNG_PIECE * PNG_PIECE]
    body = b"IDAT" + zlib.compress(rows.ljust(expected, b"\0"), 1)
    end = b"\0\0\0\0IEND\xae\x42\x60\x82"
    return data[:start] + struct.pack(">I", len(body) - 4) + body + struct.pack(">I", zlib.crc32(body)) + end


def _table(data: bytes, at: int, flags: int) -> bytes:
    return data[at : at + (3 << (flags & 7) + 1)] if flags & 0x80 else b""


def _gif_frame(data: bytes) -> tuple[tuple[int, ...], bytes, int | None]:
    """The first frame's box, its own or the common color table, and its transparent index."""
    table = _table(data, 13, data[10])
    at, transparent = 13 + len(table), None
    while data[at] != 0x2C:
        if data[at] != 0x21:
            raise UnsupportedOperation("a damaged GIF image")
        if data[at + 1] == 0xF9:
            transparent = data[at + 6] if data[at + 3] & 1 else None
        at += 2
        while data[at]:
            at += data[at] + 1
        at += 1
    left, top, width, height, flags = struct.unpack_from("<HHHHB", data, at + 1)
    return (left, top, left + width, top + height), _table(data, at + 10, flags) or table, transparent


def _opaque(table: bytes) -> list[Color]:
    return [(*color, 255) for color in struct.iter_unpack("3B", table)]


def _nearest(palette: Sequence[Color], wanted: Color) -> Color:
    """The first of the nearest colors, where alpha counts as a fourth channel."""
    return min(palette, key=lambda color: sum((a - b) ** 2 for a, b in zip(color, wanted, strict=True)))


def partial_gif(data: bytes, image: Image.Image, *, animated: bool) -> Image.Image:
    """A first frame that does not fill its canvas.

    GDI+ draws it over the transparent color or else the background color. An
    image that is no animation then gets the frame's palette again: of each
    color, only the higher four bits of the channels count in the search, and
    transparent pixels take the color nearest to transparent black, which need
    not be a transparent one.
    """
    box, table, transparent = _gif_frame(data)
    canvas = struct.unpack_from("<HH", data, 6)
    palette, common = _opaque(table), _opaque(_table(data, 13, data[10]))
    if not all(canvas) or not palette or image.mode not in ("P", "L") or image.tile[0][1] != box:
        raise UnsupportedOperation("a damaged GIF image")
    if transparent is not None:
        palette += [(0, 0, 0, 255)] * (transparent + 1 - len(palette))
        palette[transparent] = (*palette[transparent][:3], 0)
        background = palette[transparent]
    else:
        background = common[data[11]] if data[11] < len(common) else EMPTY
    frame = image.crop(box)
    frame = Image.frombytes("L", frame.size, frame.tobytes())
    if frame.getextrema()[1] >= len(palette):
        raise UnsupportedOperation("a GIF image with indexes beyond its palette")
    colors = [color if color[3] else background for color in palette]
    if animated:
        canvas = max(canvas[0], box[2]), max(canvas[1], box[3])
    else:

        def settled(color: Color) -> Color:
            return _nearest(palette, (*(level // 16 * 17 for level in color[:3]), 255) if color[3] else EMPTY)

        colors, background = [settled(color) for color in colors], settled(background)
    colors += [EMPTY] * (256 - len(colors))
    result = Image.new("RGBA", canvas, background)
    result.paste(Image.merge("RGBA", [frame.point(channel) for channel in zip(*colors, strict=True)]), box[:2])
    return result


def bmp_run_pixels(data: bytes, at: int, width: int, height: int, bits: int, palette: Sequence[int]) -> bytes:
    """Rows of 32-bit pixels from run-length encoded indexes of 4 or 8 bits.

    What the runs leave out is black, and what reaches beyond a row is cut off.
    """
    colors = [(color | 0xFF000000).to_bytes(4, "little") for color in palette[: 1 << bits]]
    colors += [BLACK] * ((1 << bits) - len(colors))
    pixels = bytearray(BLACK * (width * height))
    x = y = 0
    if at > len(data):
        raise UnsupportedOperation("a run-length encoded BMP image without pixels")
    while y < height and at + 1 < len(data):
        count, value = data[at : at + 2]
        at += 2
        visible = min(count or value, max(width - x, 0))
        place = 4 * (y * width + x)
        if count:
            pair = colors[value] if bits == 8 else colors[value >> 4] + colors[value & 15]
            pixels[place : place + 4 * visible] = (pair * visible)[: 4 * visible]
            x += count
        elif value == 0:
            x, y = 0, y + 1
        elif value == 1:
            break
        elif value == 2:
            if at + 1 >= len(data):
                raise UnsupportedOperation("a run-length encoded BMP image that ends in a step")
            x, y = x + data[at], y + data[at + 1]
            at += 2
        else:
            size = (value * bits + 7) // 8
            if visible:
                indexes = data[at : at + size]
                if len(indexes) < size:
                    raise UnsupportedOperation("a run-length encoded BMP image that ends in literal pixels")
                if bits == 4:
                    indexes = [index for byte in indexes for index in (byte >> 4, byte & 15)]
                pixels[place : place + 4 * visible] = b"".join(colors[index] for index in indexes[:visible])
                at += size
            else:
                at += value  # Windows skips a byte for every pixel here, also with 4 bits.
            x += value
            at += size % 2
    return bytes(pixels)
