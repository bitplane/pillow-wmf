"""BMP files, and icons, as Windows decodes them."""

import struct
from collections.abc import Sequence
from operator import mul

from PIL import Image

from ..bitmap import bitfield_planes, scan_lines
from ..budget import charge_bitmap_work
from ..dib_header import CORE_SIZE, INFO_SIZE, RUNS, Compression, DIBHeader, dib_header, row_bytes
from ..dib_rle import decode_rle
from .constants import PixelFormat
from .decoding import RUN_BYTE_WORK, EncodedImage, Rows, per_metre, stored
from .pixels import MASKED_FORMATS, ROWS, UnreadableImage, indexed_rows, turned_over
from .png_files import PNG, png_chunk, read_png

BMP_RUNS = {Compression.RLE8: 8, Compression.RLE4: 4}  # Bits per index.
BMP_LONG_HEADERS = 56, 108, 124
BMP_ALPHA_HEADERS = 108, 124
# What Windows opens; not the headers of 52 bytes and of OS/2's 64, 2 and 64 bits, JPEG, PNG and masks with alpha,
# for instance. A BITMAPCOREHEADER is rewritten as one of 40 bytes before.
BMP_HEADERS, BMP_BITS = (INFO_SIZE, *BMP_LONG_HEADERS), (1, 4, 8, 16, 24, 32)
BMP_COMPRESSIONS = Compression.RGB, *RUNS, Compression.BITFIELDS
BMP_MASKS_END = 70  # Of the masks after a header of 40 bytes, and the first pixels.
BGRA = 0xFF, 0xFF00, 0xFF0000, 0xFF000000
ICON = b"\0\0\1\0"
ICON_ENTRY = struct.Struct("<BBBBHHII")
# What Windows draws in icons: DIBs with a header of 40 bytes, of these depths and compressions, and PNG files.
ICON_BITS, ICON_PNG_ALPHA = (1, 4, 8, 16, 24, 32), (4, 6)
ICON_COMPRESSIONS = {
    Compression.RGB: ICON_BITS,
    Compression.RLE8: (8,),
    Compression.RLE4: (4,),
    Compression.BITFIELDS: (16, 32),
}
BLACK = b"\0\0\0\xff"


def read_bmp(data: bytes, limit: int) -> EncodedImage:
    if DIBHeader.read(data, 14).size == CORE_SIZE:
        data = _from_core(data)
    if len(data) < 50:  # Up to the number of colours.
        raise UnreadableImage("Truncated BMP header")
    offset = int.from_bytes(data[10:14], "little")
    size, width, height, _, bits, compression, image_size, across, down, used, _ = DIBHeader.read(data, 14)
    if size not in BMP_HEADERS or bits not in BMP_BITS or compression not in BMP_COMPRESSIONS:
        raise UnreadableImage(
            f"Windows does not open BMP images with {bits} bits, compression {compression} and header size {size}"
        )
    if compression in BMP_RUNS and BMP_RUNS[compression] != bits:
        raise UnreadableImage(f"Windows does not open BMP images of {bits} bits with runs of other indexes")
    pixel_format = {16: PixelFormat.RGB555_16BPP, 24: PixelFormat.RGB_24BPP, 32: PixelFormat.RGB_32BPP}.get(bits)
    masks = None
    if compression == Compression.BITFIELDS and bits not in (16, 32):
        compression = Compression.RGB  # Windows ignores the masks; with indexes, their place is the palette's.
    elif compression == Compression.BITFIELDS:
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
            compression = Compression.RGB
    if width < 1 or not height:
        raise UnreadableImage(f"A BMP image of {width}x{abs(height)} pixels")

    def rows() -> Rows:
        start, count = _bmp_pixels_start(offset, size, bits, compression, used, len(data))
        if bits <= 8:
            table = data[14 + size : 14 + size + 4 * min(count or 1 << bits, 1 << bits)]
            palette = [0xFF000000 | color for (color,) in struct.iter_unpack("<I", table[: len(table) // 4 * 4])]
        if compression in BMP_RUNS:
            charge_bitmap_work(len(data) * RUN_BYTE_WORK)
            if start > len(data):
                raise UnreadableImage("Windows does not open a run-length encoded BMP image whose pixels lie beyond it")
            runs = data[start : start + image_size if image_size else None]
            pixels = bmp_run_pixels(runs, width, abs(height), bits, palette)
            found = stored(width, pixels, PixelFormat.RGB_32BPP)
        else:
            stride = row_bytes(width, bits)
            pixels = data[start : start + stride * abs(height)]
            if len(pixels) < stride * abs(height):
                raise UnreadableImage("Windows does not open a truncated BMP image")
            if masks is not None:
                found = stored(width, _masked(pixels, width, abs(height), bits, masks))
            else:
                found = Rows(stride, pixels, indexed_rows(bits, palette) if bits <= 8 else ROWS[pixel_format])
        if height > 0:
            found = found._replace(data=turned_over(found.data, found.stride, height))
        return found

    without_alpha = bits == 24 or masks is not None and not masks[3]
    return EncodedImage((width, abs(height)), rows, (across, down, per_metre), without_alpha)


def _bmp_pixels_start(offset: int, size: int, bits: int, compression: int, used: int, end: int) -> tuple[int, int]:
    """Where the pixels of a BMP file begin, and the number of colors in its palette or 0 for all.

    An offset into the headers is replaced by the place after them. A file of
    more than 8 bits can have a palette too, which may be missing in fact.
    """
    needed = hints = 0
    if bits <= 8:
        needed = used = used if 0 < used <= 1 << bits else 1 << bits
    elif compression == Compression.BITFIELDS:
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
    if len(data) < 14 + CORE_SIZE:
        raise UnreadableImage("Truncated BMP header")
    header = DIBHeader.read(data, 14)
    count = 1 << header.depth if header.depth <= 8 else 0
    table = data[14 + CORE_SIZE : 14 + CORE_SIZE + 3 * count]
    count = len(table) // 3
    colors = b"".join(table[at : at + 3] + b"\0" for at in range(0, 3 * count, 3))
    offset = max(int.from_bytes(data[10:14], "little"), 14 + CORE_SIZE + 3 * count)
    info = dib_header(header.width, header.height, header.depth, colors=count)
    start = 14 + len(info) + len(colors)
    pixels = data[offset:]  # None where they would begin beyond the end.
    return b"BM" + struct.pack("<IHHI", start + len(pixels), 0, 0, start) + info + colors + pixels


def _straight_color(value: int, masks: tuple[int, ...]) -> list[int]:
    """The level of each bit field. A narrow one repeats its bits; of a wide one the higher 8 count.

    A channel without a mask is full.
    """
    levels = []
    for mask in masks:
        if not mask:
            levels.append(255)
            continue
        low = (mask & -mask).bit_length() - 1
        width = filled = (mask >> low).bit_length()
        level = field = (value & mask) >> low
        while filled < 8:
            level = level << width | field
            filled += width
        levels.append(level >> filled - 8)
    return levels


def _masked(pixels: bytes, width: int, height: int, bits: int, masks: tuple[int, ...]) -> bytes:
    """Straight BGRA from rows of bit fields, whose ``masks`` are for red, green, blue and alpha."""
    red, green, blue, alpha = masks
    masks = blue, green, red, alpha
    if bits == 32 and masks == BGRA:
        return pixels
    size = bits // 8
    if width * size % 4:
        pixels = scan_lines(pixels, len(pixels) // height, width * size, height).tobytes()
    result = bytearray(4 * width * height)
    for channel, plane in enumerate(bitfield_planes(pixels, size, masks, _straight_color)):
        result[channel::4] = plane
    return bytes(result)


def bmp_run_pixels(data: bytes, width: int, height: int, bits: int, palette: Sequence[int]) -> bytes:
    """Rows of 32-bit pixels from run-length encoded indexes of 4 or 8 bits. What the runs leave out is black."""
    indexes, coverage = decode_rle(data, width, height, bits)
    colors = [(color | 0xFF000000).to_bytes(4, "little") for color in palette[: 1 << bits]]
    pixels = bytearray(BLACK * (width * height))
    for channel, levels in enumerate(zip(*colors, strict=True)):
        plane = indexes.translate(bytes(levels).ljust(256, BLACK[channel : channel + 1]))
        pixels[channel::4] = bytes(map(mul, plane, coverage)) if channel < 3 else plane
    return bytes(pixels)


def read_icon(data: bytes, limit: int) -> EncodedImage:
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
        return read_png(picture, limit)
    return _icon_dib(picture, width or 256, height or 256, limit)


def _icon_dib(picture: bytes, width: int, height: int, limit: int) -> EncodedImage:
    """A DIB of the larger of the sizes that the directory and its header give, whose AND mask ends its data.

    The mask is there also where that is not after the pixels: in a picture
    that ends early, or that has more bytes than it needs.
    """
    if len(picture) < 36:  # Up to the number of colours.
        raise UnreadableImage("A truncated icon picture")
    size, own_width, own_height, _, bits, compression, _, _, _, used, _ = DIBHeader.read(picture)
    if size != INFO_SIZE or bits not in ICON_BITS:
        raise UnreadableImage(f"Windows does not draw icons of {bits}-bit pictures with a header of {size} bytes")
    if compression == Compression.BITFIELDS and bits not in (16, 32):
        compression = Compression.RGB  # The masks are ignored, and their place is the palette's or the pixels'.
    if bits not in ICON_COMPRESSIONS.get(compression, ()):
        raise UnreadableImage(f"Windows does not draw icons of {bits}-bit pictures with compression {compression}")
    width, height = max(width, own_width), max(height, own_height // 2)
    masks = ()
    if compression == Compression.BITFIELDS and len(picture) >= size + 12:
        masks = struct.unpack_from("<III", picture, size)
    if 0 in masks:
        raise UnreadableImage("Windows does not draw icons of bit fields with an empty colour")

    def rows() -> Rows:
        colors = min(used or 1 << bits, 1 << bits) if bits <= 8 else 0
        start = size + 4 * colors + 4 * len(masks)
        stride, mask_stride = row_bytes(width, bits), row_bytes(width, 1)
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
        if bits == 32 and (not masks or (bits, masks) in MASKED_FORMATS):
            colours = picture[start : start + stride * height]
            if any(colours[3::4]):
                # Alpha, and without the AND mask.
                return stored(width, turned_over(colours, stride, height))
        head = dib_header(width, height, bits, compression, colors=used)
        file = b"BM" + struct.pack("<IHHI", 14 + len(pixels), 0, 0, 14 + start) + head + pixels[size:]
        found = read_bmp(file, limit).decode()
        convert = found.straight or found.convert
        starts = range(0, height * found.stride, found.stride)
        shown = b"".join(convert(found.data[at : at + found.stride], width) for at in starts)
        result = Image.frombytes("RGBA", (width, height), shown)
        result.paste((0, 0, 0, 0), mask=Image.frombytes("1", (width, height), mask, "raw", "1", mask_stride, -1))
        return stored(width, result.tobytes())

    return EncodedImage((width, height), rows)
