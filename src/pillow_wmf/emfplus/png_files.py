"""PNG files as Windows decodes them, where Pillow does something else.

Windows does not read a PNG file past its pixel data, so chunks after it do
not matter, damaged or not.
"""

import struct
import zlib
from collections.abc import Iterator
from functools import reduce
from io import BytesIO

from PIL import Image, ImageChops

from ..budget import charge_bitmap_work
from ..limits import FILTERED_PIXEL_WORK
from .constants import PixelFormat
from .decoding import SAMPLE_WORK, EncodedImage, Rows, decoded, grey_image, inflated, open_image, per_metre, rgba
from .pixels import UnreadableImage, check_size, premultiply

PNG = b"\x89PNG\r\n\x1a\n"
# Seven passes of left, top, and steps across and down.
PNG_PASSES = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))
PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
PNG_DEPTHS = 1, 2, 4, 8, 16
PNG_GREY, PNG_RGB, PNG_PALETTE = 0, 2, 3  # Colour types.
PNG_RGB_KEY = 6  # The size of a transparent colour.
PNG_PIECE = 0xFE00  # Longer rows are inflated in pieces of this size.
PNG_FILTERS = 5
PNG_BAND = 256  # Of a damaged stream, Windows keeps whole bands of rows that take at least these many bytes.
PNG_CHUNK_WORK = 200  # Of each one, however short.
PNG_DOTS, PNG_GAMMA = 3779, 45455  # 96 dots per inch, by the metre, and that of sRGB.
PNG_END = b"\0\0\0\0IEND\xae\x42\x60\x82"


def read_png(data: bytes, limit: int, *, straight: bool = False) -> EncodedImage:
    """``straight`` keeps the colours that the file has where its pixels are transparent, which GDI+ rounds."""
    data = _without_chunks_after_pixels(data)
    charge_bitmap_work(sum(PNG_CHUNK_WORK for _ in png_chunks(data)))
    data = with_right_crcs(_with_known_filters(data))
    header = png_chunk(data, b"IHDR")
    if header is not None and len(header) >= 13 and header[12] > 1:
        raise UnreadableImage(f"Windows does not open a PNG image of interlace method {header[12]}")
    physical, transparent = png_chunk(data, b"pHYs"), png_chunk(data, b"tRNS")
    if header is not None and header[8:9] == b"\x10" and transparent is not None:
        # Its 16-bit colour is compared here, with all its bits; with alpha, or of another size, it is ignored.
        data = without_chunk(data, b"tRNS")
    elif header is not None and len(header) >= 13 and transparent is not None:
        data = with_windows_transparency(data, header[8], header[9])
    image = open_image(data, "PNG")
    if header is None or len(header) < 13:
        raise UnreadableImage("PNG image without a header")
    grey = header[8] > 8 and image.mode == "I;16"
    # Windows ignores a transparent colour of another size than three 16-bit samples.
    keyed = header[8:10] == bytes((16, PNG_RGB)) and transparent is not None and len(transparent) == PNG_RGB_KEY

    def rows() -> Rows:
        # Pillow reads the last of several headers, and the rows are those of the first.
        width, height = struct.unpack_from(">II", header)
        if width * height > limit:
            check_size(width, height, limit)
        complete = complete_png(data, header)
        found = image if complete is data else open_image(complete, "PNG")
        if grey:
            found = grey_image(found, transparent)
        elif keyed:
            found = _keyed(found, complete, transparent)
        if straight:
            return rgba(found)
        # GDI+ keeps the pixels premultiplied, which effects take apart again.
        kept = rgba(found, PixelFormat.PARGB_32BPP)
        return kept._replace(data=premultiply(kept.data))

    dots: tuple = (None, None)
    if physical is not None and len(physical) >= 9 and physical[8] == 1:
        dots = *struct.unpack_from(">II", physical), per_metre
    work = SAMPLE_WORK if grey or keyed else FILTERED_PIXEL_WORK
    without_alpha = straight and header[8:10] == bytes((8, PNG_RGB)) and transparent is None
    return EncodedImage(image.size, rows, dots, without_alpha=without_alpha, work=work)


def write_png(width: int, rows: list[bytes], *, alpha: bool) -> bytes:
    """Straight BGRA pixels as GDI+ writes them, but for how they are compressed."""
    kind, mode = (6, "RGBA") if alpha else (PNG_RGB, "RGB")
    image = Image.frombuffer("RGBA", (width, len(rows)), b"".join(rows), "raw", "BGRA", 0, 1).convert(mode)
    pixels, stride = image.tobytes(), width * len(mode)
    lines = b"".join(b"\0" + pixels[at : at + stride] for at in range(0, len(pixels), stride))
    dots = struct.pack(">IIB", PNG_DOTS, PNG_DOTS, 1)
    chunks = (
        (b"IHDR", struct.pack(">IIBBBBB", width, len(rows), 8, kind, 0, 0, 0)),
        (b"sRGB", b"\0"),
        (b"gAMA", struct.pack(">I", PNG_GAMMA)),
        (b"pHYs", dots),
        (b"IDAT", zlib.compress(lines)),
        (b"IEND", b""),
    )
    return PNG + b"".join(
        struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body)) for name, body in chunks
    )


def _without_chunks_after_pixels(data: bytes) -> bytes:
    """The file ended after its pixel data: Windows does not read on, so damage there does not matter."""
    pixels = False
    for at, name, _ in png_chunks(data):
        if name == b"IDAT":
            pixels = True
        elif pixels:
            return data[:at] + PNG_END
    return data


def _with_known_filters(data: bytes) -> bytes:
    """The file with filter method 0, the only one there is: Windows does not look at the number, but Pillow does."""
    out = bytearray(data)
    for at, name, size in png_chunks(data):
        if name == b"IHDR" and size >= 13 and at + 8 + 13 <= len(data):
            out[at + 8 + 11] = 0
    return bytes(out)


def _keyed(image: Image.Image, data: bytes, key: bytes) -> Image.Image:
    """16-bit colours by their higher bytes, transparent where all bits are those of ``key``."""
    low = Image.open(BytesIO(data), formats=["PNG"])
    # Read as little-endian samples, the lower bytes become the higher ones that Pillow keeps.
    low.tile = [tile._replace(args="RGB;16L") for tile in low.tile]
    planes = zip((*decoded(image).split(), *decoded(low).split()), key[0::2] + key[1::2], strict=True)
    result = image.convert("RGBA")
    others = (plane.point([255 * (byte != value) for byte in range(256)]) for plane, value in planes)
    result.putalpha(reduce(ImageChops.lighter, others))
    return result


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
    kept, start = [], 0
    for at, name, size in png_chunks(data):
        if name == b"IDAT":
            break
        if name == wanted:
            kept.append(data[start:at])
            start = at + size + 12
    return b"".join((*kept, data[start:]))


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
    out = bytearray(data)
    for at, name, size in png_chunks(data):
        end = at + 8 + size
        if name == b"IDAT" or end + 4 > len(data):
            break
        struct.pack_into(">I", out, end, zlib.crc32(data[at + 4 : end]))
    return bytes(out)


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
    bits = depth * PNG_CHANNELS.get(kind, 0) if depth in PNG_DEPTHS else 0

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
    return data[:start] + struct.pack(">I", len(body) - 4) + body + struct.pack(">I", zlib.crc32(body)) + PNG_END
