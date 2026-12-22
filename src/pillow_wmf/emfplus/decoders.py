"""What Windows' image decoders do where Pillow does something else."""

import struct
import zlib
from collections.abc import Iterator, Sequence
from functools import lru_cache

from .pixels import UnreadableImage

Color = tuple[int, int, int, int]  # Red, green, blue and alpha.

PNG = b"\x89PNG\r\n\x1a\n"
# Seven passes of left, top, and steps across and down.
PNG_PASSES = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))
PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
PNG_GREY, PNG_RGB, PNG_PALETTE = 0, 2, 3  # Colour types.
PNG_RGB_KEY = 6  # The size of a transparent colour.
PNG_PIECE = 0xFE00  # Longer rows are inflated in pieces of this size.
PNG_FILTERS = 5
PNG_BAND = 256  # Of a damaged stream, Windows keeps whole bands of rows that take at least these many bytes.
INFLATED_PIECE = 1 << 16

# sRGB levels by linear light, and the other way around with the points between which light is interpolated.
LIGHT_STEPS = 3354
BLACK = b"\0\0\0\xff"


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


def inflated(stream: bytes, size: int) -> tuple[bytes, bool, bool]:
    """Up to ``size`` bytes of a zlib stream; whether it ends properly, and whether it is damaged.

    Of a damaged stream, the bytes before the damage count.
    """
    inflater, out = zlib.decompressobj(), bytearray()
    for at in range(0, len(stream), INFLATED_PIECE):
        piece = stream[at : at + INFLATED_PIECE]
        before = inflater.copy()
        try:
            # One more byte than wanted, so that the checksum after the last of them is read too.
            out += inflater.decompress(piece, size + 1 - len(out))
        except zlib.error:
            inflater = before
            for byte in range(len(piece)):
                try:
                    out += inflater.decompress(piece[byte : byte + 1], size + 1 - len(out))
                except zlib.error:
                    return bytes(out[:size]), False, True
                if len(out) > size or inflater.eof:
                    break
        if len(out) > size or inflater.eof:
            break
    return bytes(out[:size]), inflater.eof, False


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


def without_chunk(data: bytes, wanted: bytes) -> bytes:
    """The file without the chunks of a type before the image data."""
    found = []
    for at, name, size in png_chunks(data):
        if name == b"IDAT":
            break
        if name == wanted:
            found.append((at, at + size + 12))
    for start, end in reversed(found):
        data = data[:start] + data[end:]
    return data


def with_windows_transparency(data: bytes, depth: int, kind: int) -> bytes:
    """A file of up to 8 bits with its ``tRNS`` chunk as Windows reads it, in the form Pillow reads.

    The key of a grey is its first two bytes, or one byte as the higher;
    that of a colour is used only with all six. Only the bits of a sample are
    compared. A palette takes as many transparencies as it has colours, also
    from a chunk before it. A palette file without a palette is not drawn.
    """
    found, colours = None, None
    for at, name, size in png_chunks(data):
        if name == b"IDAT":
            break
        if name == b"PLTE" and colours is None:
            colours = size // 3
        if name == b"tRNS" and found is None:
            found = at, size
    if found is None or depth not in (1, 2, 4, 8):
        return data
    at, size = found
    body = data[at + 8 : at + 8 + size]
    top = (1 << depth) - 1
    if kind == PNG_GREY and body or kind == PNG_RGB and len(body) == PNG_RGB_KEY:
        key = body[:2].ljust(2, b"\0") if kind == PNG_GREY else body
        # Pillow compares samples of fewer bits as 8-bit levels.
        levels = [(value & top) * (255 // top) for (value,) in struct.iter_unpack(">H", key)]
        body = struct.pack(f">{len(levels)}H", *levels)
    elif kind == PNG_PALETTE:
        if colours is None:
            raise UnreadableImage("Windows does not draw a PNG image of indexes without a palette")
        body = body[:colours]
    else:
        body = b""
    rest = data[at + 12 + size :]
    if not body:
        return data[:at] + rest
    return (
        data[:at] + struct.pack(">I", len(body)) + b"tRNS" + body + struct.pack(">I", zlib.crc32(b"tRNS" + body)) + rest
    )


def with_right_crcs(data: bytes) -> bytes:
    """The file with right checksums in the chunks before its pixels, which Windows does not check."""
    found = []
    for at, name, size in png_chunks(data):
        if name == b"IDAT" or at + 12 + size > len(data):
            break
        right = struct.pack(">I", zlib.crc32(data[at + 4 : at + 8 + size]))
        if data[at + 8 + size : at + 12 + size] != right:
            found.append((at + 8 + size, right))
    for at, right in found:
        data = data[:at] + right + data[at + 4 :]
    return data


def complete_png(data: bytes, header: bytes) -> bytes:
    """A file whose rows end early or are damaged, with the rows Windows reads; others unchanged.

    Windows drops the row in which the file ends, or the piece of a long one.
    If only the compressed data ends, it keeps what it has of the last row.
    An interlaced file is read so only if its data reaches the last pass, which
    has whole rows. If the file ends earlier, its pixels are all zeros; if only
    the compressed data does, the bytes it has of the first pass stay.

    Where the compressed data is damaged, also in its checksum, Windows keeps
    the bands of rows that it finished before the row in which it found the
    damage, each the fewest rows that take ``PNG_BAND`` bytes with their filter
    bytes; of an interlaced file none. A filter it does not know counts as none.
    """
    width, height, depth, kind, _, _, interlaced = struct.unpack(">IIBBBBB", header[:13])
    bits = depth * PNG_CHANNELS.get(kind, 0)

    def row_size(columns: int) -> int:
        return 1 + (columns * bits + 7) // 8 if columns > 0 else 0

    size = row_size(width)
    expected = size * height
    last_pass = 0  # Where the rows of the last pass begin.
    passes = [(width, height)]
    if interlaced:
        passes = [
            ((width - left + across - 1) // across, max((height - top + down - 1) // down, 0))
            for left, top, across, down in PNG_PASSES
        ]
        expected = sum(row_size(columns) * count for columns, count in passes)
        last_pass = expected - size * (height // 2)
    start, parts = 0, []
    for at, name, length in png_chunks(data):
        if name == b"IEND" or parts and at + 12 + length > len(data):
            break
        if name == b"IDAT" and length:
            start = start or at
            parts.append(data[at + 8 : at + 8 + length])
    if not parts:
        raise UnreadableImage("Windows does not draw a PNG image without pixel data")
    if not bits:
        return data
    rows, ended, damaged = inflated(b"".join(parts), expected)
    complete = len(rows) == expected
    if damaged:
        # Rows are inflated one at a time, and the damage counts in the row whose inflating finds it.
        finished = max(-(-len(rows) // size) - 1, 0)
        band = -(-PNG_BAND // size)  # Rows with their filter bytes.
        rows = b"" if interlaced else rows[: finished // band * band * size]
    elif not complete:
        if len(rows) < last_pass:
            # Where only the compressed data ends, what it has of the first pass stays.
            rows = rows[: row_size(passes[0][0]) * passes[0][1]] if ended else b""
        elif not ended:
            rest = (len(rows) - last_pass) % size
            rows = rows[: len(rows) - rest + rest // PNG_PIECE * PNG_PIECE]
    starts, at = [], 0
    for columns, count in passes:
        step = row_size(columns)
        starts += range(at, at + step * count, step) if step else ()
        at += step * count
    unknown = [row for row in starts if row < len(rows) and rows[row] >= PNG_FILTERS]
    if complete and not damaged and not unknown:
        return data
    rows = bytearray(rows.ljust(expected, b"\0"))
    for row in unknown:
        rows[row] = 0
    body = b"IDAT" + zlib.compress(bytes(rows), 1)
    end = b"\0\0\0\0IEND\xae\x42\x60\x82"
    return data[:start] + struct.pack(">I", len(body) - 4) + body + struct.pack(">I", zlib.crc32(body)) + end


def bmp_run_pixels(data: bytes, at: int, width: int, height: int, bits: int, palette: Sequence[int]) -> bytes:
    """Rows of 32-bit pixels from run-length encoded indexes of 4 or 8 bits.

    What the runs leave out is black, and what reaches beyond a row is cut off.
    Literal pixels beyond a row are skipped by their bytes, as many as they take.
    Literal pixels that the file cuts short are left out, and a step without its
    offsets ends the pixels as well.
    """
    colors = [(color | 0xFF000000).to_bytes(4, "little") for color in palette[: 1 << bits]]
    colors += [BLACK] * ((1 << bits) - len(colors))
    pixels = bytearray(BLACK * (width * height))
    x = y = 0
    if at > len(data):
        raise UnreadableImage("Windows does not open a run-length encoded BMP image whose pixels lie beyond it")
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
                break  # A step without its offsets ends the pixels.
            x, y = x + data[at], y + data[at + 1]
            at += 2
        else:
            size = (value * bits + 7) // 8
            if visible:
                indexes = data[at : at + size]
                if len(indexes) < size:
                    break  # Windows leaves out literal pixels that the file cuts short, and stops.
                if bits == 4:
                    indexes = [index for byte in indexes for index in (byte >> 4, byte & 15)]
                pixels[place : place + 4 * visible] = b"".join(colors[index] for index in indexes[:visible])
                at += size
            else:
                at += size
            x += value
            at += size % 2
    return bytes(pixels)
