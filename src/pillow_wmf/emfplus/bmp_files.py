"""BMP files, and icons, as Windows decodes them."""

import struct
from collections.abc import Sequence

from ..budget import charge_bitmap_work
from ..limits import FILTERED_PIXEL_WORK
from .constants import PixelFormat
from .decoding import RUN_BYTE_WORK, per_metre, resolution
from .pixels import (
    MASKED_FORMATS,
    ROWS,
    STRAIGHT_ROWS,
    StoredPixels,
    UnreadableImage,
    check_size,
    indexed_rows,
    turned_over,
)
from .png_files import PNG, load_png, png_chunk

BMP_RUNS, BMP_MASKS = {1: 8, 2: 4}, 3  # Bits per index by compression.
BMP_LONG_HEADERS = 56, 108, 124
BMP_CORE = 12  # BITMAPCOREHEADER.
BMP_ALPHA_HEADERS = 108, 124
# What Windows opens; not the headers of 52 bytes and of OS/2's 64, 2 and 64 bits, JPEG, PNG and masks with alpha,
# for instance. A BITMAPCOREHEADER is rewritten as one of 40 bytes before.
BMP_HEADERS, BMP_BITS, BMP_COMPRESSIONS = (40, 56, 108, 124), (1, 4, 8, 16, 24, 32), range(4)
BMP_MASKS_END = 70  # Of the masks after a header of 40 bytes, and the first pixels.
MASKED_PIXEL_WORK = 64
ICON = b"\0\0\1\0"
ICON_ENTRY = struct.Struct("<BBBBHHII")
# What Windows draws in icons: DIBs with a header of 40 bytes, of these depths and compressions, and PNG files.
ICON_HEADER, ICON_BITS, ICON_PNG_ALPHA = 40, (1, 4, 8, 16, 24, 32), (4, 6)
ICON_COMPRESSIONS = {0: ICON_BITS, 1: (8,), 2: (4,), BMP_MASKS: (16, 32)}
BLACK = b"\0\0\0\xff"


def load_bmp(data: bytes, limit: int) -> StoredPixels:
    try:
        (size,) = struct.unpack_from("<I", data, 14)
    except struct.error:
        raise UnreadableImage("Truncated BMP header") from None
    if size == BMP_CORE:
        data = _from_core(data)
    try:
        offset, size, width, height, _, bits, compression, _, across, down, used = struct.unpack_from(
            "<10xIIiiHHIIiiI", data
        )
    except struct.error:
        raise UnreadableImage("Truncated BMP header") from None
    if size not in BMP_HEADERS or bits not in BMP_BITS or compression not in BMP_COMPRESSIONS:
        raise UnreadableImage(
            f"Windows does not open BMP images with {bits} bits, compression {compression} and header size {size}"
        )
    if compression in BMP_RUNS and BMP_RUNS[compression] != bits:
        raise UnreadableImage(f"Windows does not open BMP images of {bits} bits with runs of other indexes")
    pixel_format = {16: PixelFormat.RGB555_16BPP, 24: PixelFormat.RGB_24BPP, 32: PixelFormat.RGB_32BPP}.get(bits)
    masks = None
    if compression == BMP_MASKS and bits not in (16, 32):
        compression = 0  # Windows ignores the masks; with indexes, their place is the palette's.
    elif compression == BMP_MASKS:
        if len(data) < BMP_MASKS_END:
            raise UnreadableImage("Windows does not open a truncated BMP image")
        masks = (
            *struct.unpack_from("<III", data, 54),
            struct.unpack_from("<I", data, 66)[0] if size in BMP_ALPHA_HEADERS else 0,
        )
        if 0 in masks[:3]:
            raise UnreadableImage("Windows does not open BMP images with a bit field of a colour that is empty")
        if not masks[3] and (bits, masks[:3]) in MASKED_FORMATS:
            pixel_format, masks = MASKED_FORMATS[bits, masks[:3]], None  # Read as before, without bit fields.
            compression = 0
    if width < 1 or not height:
        raise UnreadableImage(f"A BMP image of {width}x{abs(height)} pixels")
    check_size(width, abs(height), limit)
    offset, used = _bmp_pixels_start(offset, size, bits, compression, used, len(data))
    if bits <= 8:
        count = min(used or 1 << bits, 1 << bits)
        table = data[14 + size : 14 + size + 4 * count]
        palette = [0xFF000000 | color for (color,) in struct.iter_unpack("<I", table[: len(table) // 4 * 4])]
    straight, without_alpha = None, bits == 24
    if compression in BMP_RUNS:
        stride, convert = 4 * width, ROWS[PixelFormat.RGB_32BPP]
        charge_bitmap_work(width * abs(height) + len(data) * RUN_BYTE_WORK)
        pixels = bmp_run_pixels(data, offset, width, abs(height), bits, palette)
    else:
        stride = (width * bits + 31) // 32 * 4
        convert = indexed_rows(bits, palette) if bits <= 8 else ROWS[pixel_format]
        pixels = data[offset : offset + stride * abs(height)]
        if len(pixels) < stride * abs(height):
            raise UnreadableImage("Windows does not open a truncated BMP image")
        if masks is not None:
            charge_bitmap_work(width * abs(height) * MASKED_PIXEL_WORK)
            pixels, stride = _masked(pixels, width, abs(height), bits, masks), 4 * width
            convert, straight = ROWS[PixelFormat.ARGB_32BPP], STRAIGHT_ROWS[PixelFormat.ARGB_32BPP]
            without_alpha = not masks[3]
    if height > 0:
        pixels = turned_over(pixels, stride, height)
    dpi = resolution(across, down, per_metre)
    return StoredPixels(
        width, abs(height), stride, pixels, convert, dpi, straight=straight, without_alpha=without_alpha
    )


def _bmp_pixels_start(offset: int, size: int, bits: int, compression: int, used: int, end: int) -> tuple[int, int]:
    """Where the pixels of a BMP file begin, and the number of colors in its palette or 0 for all.

    An offset into the headers is replaced by the place after them. A file of
    more than 8 bits can have a palette too, which may be missing in fact.
    """
    needed = hints = 0
    if bits <= 8:
        needed = used = used if 0 < used <= 1 << bits else 1 << bits
    elif compression == BMP_MASKS:
        needed = 3
    else:
        hints = min(used, 256)
    after = 14 + size + 4 * (needed + hints)
    # Windows takes three colors in a file with a longer header for masks, which that has room for.
    least = after - (12 if needed == 3 and size in BMP_LONG_HEADERS else 4 * hints)
    if offset < after and offset < end:
        return (after, used) if offset < least else (offset, 0)
    return offset, used


def _from_core(data: bytes) -> bytes:
    """A file with a BITMAPCOREHEADER, rewritten with the header of 40 bytes that has the same meaning."""
    try:
        offset, _, width, height, _, bits = struct.unpack_from("<10xIIHHHH", data)
    except struct.error:
        raise UnreadableImage("Truncated BMP header") from None
    count = 1 << bits if bits <= 8 else 0
    table = data[14 + BMP_CORE : 14 + BMP_CORE + 3 * count]
    count = len(table) // 3
    colors = b"".join(table[at : at + 3] + b"\0" for at in range(0, 3 * count, 3))
    offset = max(offset, 14 + BMP_CORE + 3 * count)
    info = struct.pack("<IiiHHIIiiII", 40, width, height, 1, bits, 0, 0, 0, 0, count, 0)
    start = 14 + len(info) + len(colors)
    pixels = data[offset:]  # None where they would begin beyond the end.
    return b"BM" + struct.pack("<IHHI", start + len(pixels), 0, 0, start) + info + colors + pixels


def _masked(pixels: bytes, width: int, height: int, bits: int, masks: tuple[int, ...]) -> bytes:
    """Straight BGRA from pixels of bit fields. A narrow field repeats its bits; of a wide one the higher 8 count."""

    def level(mask: int) -> list[int] | None:
        if not mask:
            return None
        shift = (mask & -mask).bit_length() - 1
        width = (mask >> shift).bit_length()
        if width >= 8:
            return None
        values = []
        for value in range(1 << width):
            repeated, filled = 0, 0
            while filled < 8:
                repeated = repeated << width | value
                filled += width
            values.append(repeated >> filled - 8)
        return values

    def channel(value: int, mask: int, table: list[int] | None) -> int:
        if not mask:
            return 255
        field = (value & mask) >> (mask & -mask).bit_length() - 1
        return table[field] if table else field >> (mask >> (mask & -mask).bit_length() - 1).bit_length() - 8

    red, green, blue, alpha = masks
    tables = [level(mask) for mask in masks]
    stride = (width * bits + 31) // 32 * 4
    form = f"<{width}{'H' if bits == 16 else 'I'}"
    result = bytearray()
    for y in range(height):
        for value in struct.unpack_from(form, pixels, y * stride):
            result += bytes(
                (
                    channel(value, blue, tables[2]),
                    channel(value, green, tables[1]),
                    channel(value, red, tables[0]),
                    channel(value, alpha, tables[3]),
                )
            )
    return bytes(result)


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


def load_icon(data: bytes, limit: int) -> StoredPixels:
    """The last picture of an icon, whatever the sizes: a PNG file, or a DIB whose AND mask leaves pixels out."""
    count = int.from_bytes(data[4:6], "little")
    if count == 0:
        raise UnreadableImage("An icon without pictures")
    at = 6 + ICON_ENTRY.size * (count - 1)
    if at + ICON_ENTRY.size > len(data):
        raise UnreadableImage("A truncated icon directory")
    width, height, _, _, _, _, size, offset = ICON_ENTRY.unpack_from(data, at)
    if offset + size > len(data):
        raise UnreadableImage("Windows does not draw an icon whose picture lies beyond it")
    picture = data[offset : offset + size]
    if picture.startswith(PNG):
        header = png_chunk(picture, b"IHDR")
        if header is None or len(header) < 13 or header[8] != 8 or header[9] not in ICON_PNG_ALPHA:
            raise UnreadableImage("Windows draws only PNG pictures of 8-bit samples with alpha in icons")
        return load_png(picture, limit)
    return _icon_dib(picture, width or 256, height or 256, limit)


def _icon_dib(picture: bytes, width: int, height: int, limit: int) -> StoredPixels:
    """A DIB of the larger of the sizes that the directory and its header give, whose AND mask ends its data.

    The mask is there also where that is not after the pixels: in a picture
    that ends early, or that has more bytes than it needs.
    """
    try:
        size, own_width, own_height, _, bits, compression, _, _, _, used = struct.unpack_from("<IiiHHIIiiI", picture)
    except struct.error:
        raise UnreadableImage("A truncated icon picture") from None
    if size != ICON_HEADER or bits not in ICON_BITS:
        raise UnreadableImage(f"Windows does not draw icons of {bits}-bit pictures with a header of {size} bytes")
    if compression == BMP_MASKS and bits not in (16, 32):
        compression = 0  # The masks are ignored, and their place is the palette's or the pixels'.
    if bits not in ICON_COMPRESSIONS.get(compression, ()):
        raise UnreadableImage(f"Windows does not draw icons of {bits}-bit pictures with compression {compression}")
    width, height = max(width, own_width), max(height, own_height // 2)
    masks = struct.unpack_from("<III", picture, size) if compression == BMP_MASKS and len(picture) >= size + 12 else ()
    if 0 in masks:
        raise UnreadableImage("Windows does not draw icons of bit fields with an empty colour")
    check_size(width, height, limit)
    colors = min(used or 1 << bits, 1 << bits) if bits <= 8 else 0
    start = size + 4 * colors + 4 * len(masks)
    stride, mask_stride = (width * bits + 31) // 32 * 4, (width + 31) // 32 * 4
    end = len(picture) - mask_stride * height
    if compression in BMP_RUNS:
        if end < start:
            raise UnreadableImage("Windows does not draw an icon of runs that are shorter than its AND mask")
        pixels = picture[:end]  # The runs end where the mask begins.
    elif len(picture) < start + stride * height:
        raise UnreadableImage("Windows does not draw an icon whose pixels end early")
    else:
        pixels = picture
    mask = picture[end:]
    charge_bitmap_work(width * height * FILTERED_PIXEL_WORK)
    if bits == 32 and (not masks or (bits, masks) in MASKED_FORMATS):
        rows = picture[start : start + stride * height]
        if any(rows[3::4]):
            # Alpha, and without the AND mask.
            rows = turned_over(rows, stride, height)
            straight = STRAIGHT_ROWS[PixelFormat.ARGB_32BPP]
            return StoredPixels(width, height, stride, rows, ROWS[PixelFormat.ARGB_32BPP], straight=straight)
    head = struct.pack("<IiiHHIIiiII", size, width, height, 1, bits, compression, 0, 0, 0, used, 0)
    decoded = load_bmp(b"BM" + struct.pack("<IHHI", 14 + len(pixels), 0, 0, 14 + start) + head + pixels[size:], limit)
    result = bytearray()
    for y in range(height):
        row = bytearray(decoded.straight_row(y))
        bits_of_mask = int.from_bytes(mask[(height - 1 - y) * mask_stride : (height - y) * mask_stride], "big")
        for x in range(width):
            if bits_of_mask >> (8 * mask_stride - 1 - x) & 1:
                row[4 * x : 4 * x + 4] = bytes(4)
        result += row
    straight = STRAIGHT_ROWS[PixelFormat.ARGB_32BPP]
    return StoredPixels(width, height, 4 * width, bytes(result), ROWS[PixelFormat.ARGB_32BPP], straight=straight)
