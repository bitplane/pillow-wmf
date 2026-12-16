"""Image files inside EMF+ objects, decoded to the pixels that GDI+ draws.

GDI+ reads them with Windows' own codecs. Only kinds of file whose decoding is
known to give the same pixels are accepted. The others raise
``UnsupportedOperation``, because a picture that is nearly right would not be
noticed. CMYK, YCCK and CIELab are the exception: their colours are converted by
free profiles, and the pixels say that they are approximate.

Windows does not read a PNG file past its pixel data, so chunks after it do
not matter, damaged or not.
"""

import struct
import warnings
from fractions import Fraction
from io import BytesIO
from math import inf, nextafter

from PIL import Image

from ..binary import ResourceLimitError
from ..gdi import UnsupportedOperation
from ..geometry import charge_bitmap_work
from ..limits import DEFAULT_MAX_BITMAP_PIXELS, FILTERED_PIXEL_WORK
from . import color_profiles, fax_files, gif_files, tiff_files
from .constants import PixelFormat
from .decoders import (
    PNG,
    PNG_RGB,
    bmp_run_pixels,
    complete_png,
    grey_level,
    png_chunk,
    png_chunks,
    with_right_crcs,
    with_windows_transparency,
    without_chunk,
)
from .images import Bitmap
from .pixels import (
    REFERENCE_DPI,
    ROWS,
    STRAIGHT_ROWS,
    StoredPixels,
    UnreadableImage,
    check_size,
    indexed_rows,
    premultiply,
)

METRES_PER_INCH = 0.0254
GREY_WORK, RUN_BYTE_WORK = 40, 20  # Of a 16-bit grey, and of a byte of run-length encoding.
TIFF_BITS, TIFF_PHOTOMETRIC, TIFF_ORIENTATION, TIFF_EXTRA_SAMPLES = 258, 262, 274, 338
TIFF_ACROSS, TIFF_DOWN = 282, 283
TIFF_MOST_SAMPLES = 10  # Windows opens fewer.
PHOTOMETRIC_RGB, PHOTOMETRIC_YCBCR = 2, 6
UNSPECIFIED, PREMULTIPLIED, STRAIGHT = 0, 1, 2
LOSSLESS_TIFF = {"raw", "packbits", "tiff_lzw", "tiff_adobe_deflate", "tiff_deflate", "tiff_ccitt", "group3", "group4"}
PROFILED_NAMES = {"CMYK": "CMYK", "LAB": "CIELab"}
TIFF_PROFILED = {5: "CMYK", 8: "LAB"}  # Photometric interpretations.
BMP_RUNS, BMP_MASKS = {1: 8, 2: 4}, 3  # Bits per index by compression.
BMP_16BPP_MASKS = {
    (0xF800, 0x07E0, 0x001F): PixelFormat.RGB565_16BPP,
    (0x7C00, 0x03E0, 0x001F): PixelFormat.RGB555_16BPP,
}
BMP_LONG_HEADERS = 56, 108, 124
BMP_CORE = 12  # BITMAPCOREHEADER.
BMP_ALPHA_HEADERS = 108, 124
# What Windows opens; not the headers of 52 bytes and of OS/2's 64, 2 and 64 bits, JPEG, PNG and masks with alpha,
# for instance. A BITMAPCOREHEADER is rewritten as one of 40 bytes before.
BMP_HEADERS, BMP_BITS, BMP_COMPRESSIONS = (40, 56, 108, 124), (1, 4, 8, 16, 24, 32), range(4)
BMP_MASKS_END = 70  # Of the masks after a header of 40 bytes, and the first pixels.
MASKED_PIXEL_WORK = 64
BMP_32BPP_MASKS = (0xFF0000, 0xFF00, 0xFF)
JPEG_END = b"\xff\xd9"
PNG_END = b"\0\0\0\0IEND\xae\x42\x60\x82"
JPEG_SCAN, JPEG_RESTART, JPEG_WITHOUT_LENGTH = 0xDA, 0xD0, (0x01, 0xD8, 0xD9, 0xFF)
# Markers of segments that may follow a scan: tables, restart intervals, comments and applications.
JPEG_SEGMENTS_BETWEEN_SCANS = {0xC4, 0xCC, 0xDA, 0xDB, 0xDD, 0xFE, *range(0xE0, 0xF0)}
ICON = b"\0\0\1\0"
EXIF_DENSITY, EXIF_UNIT = (282, 283), 296
ICON_ENTRY = struct.Struct("<BBBBHHII")
# What Windows draws in icons: DIBs with a header of 40 bytes, of these depths and compressions, and PNG files.
ICON_HEADER, ICON_BITS, ICON_PNG_ALPHA = 40, (1, 4, 8, 16, 24, 32), (4, 6)
ICON_COMPRESSIONS = {0: ICON_BITS, 1: (8,), 2: (4,), BMP_MASKS: (16, 32)}


def load_image(bitmap: Bitmap, limit: int = DEFAULT_MAX_BITMAP_PIXELS) -> StoredPixels:
    """The pixels of a ``Bitmap`` object, whether raw or a file.

    Raises ``UnreadableImage`` where GDI+ draws nothing, ``UnsupportedOperation``
    where the pixels it would draw are not known, and ``ResourceLimitError``
    before it decodes an image of more pixels than ``limit``.
    """
    if not bitmap.compressed:
        return StoredPixels.from_bitmap(bitmap, limit)
    data = bitmap.data
    if data.startswith(PNG):
        return _load_png(data, limit)
    if data.startswith((b"GIF87a", b"GIF89a")):
        return _load_gif(data, limit)
    if data.startswith(b"BM"):
        return _load_bmp(data, limit)
    if data.startswith((b"II*\0", b"MM\0*")):
        return _load_tiff(data, limit)
    if data.startswith((b"II+\0", b"MM\0+")) and data[4:8] not in (b"\x08\0\0\0", b"\0\x08\0\0"):
        raise UnreadableImage("Windows does not open a TIFF image with BigTIFF's number and another header")
    if data.startswith(b"\xff\xd8"):
        return _load_jpeg(data, limit)
    if data.startswith(ICON):
        return _load_icon(data, limit)
    raise UnreadableImage("Windows has no decoder for an image file of this format")


INVERTED = bytes(range(255, -1, -1))

# What Pillow raises for damaged files.
DAMAGED = (EOFError, IndexError, OSError, SyntaxError, TypeError, ValueError, struct.error)


class DamagedImage(UnreadableImage):
    """Pillow's decoder stopped inside the pixels of a file.

    Readers that know what Windows keeps of such a file catch it; elsewhere
    nothing is drawn.
    """


def _open(data: bytes, name: str, limit: int) -> Image.Image:
    """Read the header. ``limit`` replaces Pillow's own, which is global."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            image = Image.open(BytesIO(data), formats=[name])
    except Image.DecompressionBombError as error:
        raise ResourceLimitError(str(error)) from None
    except DAMAGED as error:
        raise UnreadableImage(f"{name} image: {error}") from None
    check_size(*image.size, limit)
    return image


def _decoded(image: Image.Image) -> Image.Image:
    charge_bitmap_work(image.width * image.height * FILTERED_PIXEL_WORK)
    try:
        image.load()
    except DAMAGED as error:
        raise DamagedImage(f"a damaged {image.format} image: {error}") from None
    return image


def _rgba(
    image: Image.Image,
    dpi: tuple[float, float] = REFERENCE_DPI,
    pixel_format: PixelFormat = PixelFormat.ARGB_32BPP,
    without_alpha: bool = False,
    stored_premultiplied: bool = False,
) -> StoredPixels:
    pixels = _decoded(image).convert("RGBA")
    data = pixels.tobytes("raw", "BGRA")
    if stored_premultiplied:
        data, pixel_format = premultiply(data), PixelFormat.PARGB_32BPP
    straight = STRAIGHT_ROWS[pixel_format]
    size = *pixels.size, 4 * pixels.width
    return StoredPixels(*size, data, ROWS[pixel_format], dpi, straight=straight, without_alpha=without_alpha)


def _profiled(image: Image.Image, dpi: tuple[float, float], **options) -> StoredPixels:
    """An image in CMYK or CIELab, converted to sRGB by a profile that is not Windows' own."""
    charge_bitmap_work(image.width * image.height * FILTERED_PIXEL_WORK)
    picture = _rgba(color_profiles.to_srgb(_decoded(image)), dpi, **options)
    picture.approximation = color_profiles.APPROXIMATIONS[image.mode]
    return picture


def _several_frames(image: Image.Image, frames: int) -> bool:
    """Whether Pillow finds a second frame; where it cannot read on, whether ``frames`` that GDI+ reads are several."""
    try:
        return getattr(image, "is_animated", False)
    except DAMAGED:
        return frames > 1


def _dots_per_inch(across: int, down: int) -> tuple[float, float]:
    """From pixels per metre, in GDI+'s rounding. A resolution of zero counts as missing."""
    if across <= 0 or down <= 0:
        return REFERENCE_DPI
    return _inches(across), _inches(down)


def _inches(per_metre: int) -> float:
    exact = Fraction(METRES_PER_INCH) * per_metre
    nearest = float(exact)
    return nextafter(nearest, -inf) if Fraction(nearest) > exact else nearest


def _load_png(data: bytes, limit: int) -> StoredPixels:
    data = with_right_crcs(_without_chunks_after_pixels(data))
    header = png_chunk(data, b"IHDR")
    resolution, transparent = png_chunk(data, b"pHYs"), png_chunk(data, b"tRNS")
    colors_16 = header is not None and header[8:10] == bytes((16, PNG_RGB))
    if header is not None and header[8:9] == b"\x10" and transparent is not None:
        # Its 16-bit colour is compared here, with all its bits; with alpha, or of another size, it is ignored.
        data = without_chunk(data, b"tRNS")
    elif header is not None and len(header) >= 13 and transparent is not None:
        data = with_windows_transparency(data, header[8], header[9])
    image = _open(data, "PNG", limit)
    if header is None or len(header) < 13:
        raise UnreadableImage("PNG image without a header")
    charge_bitmap_work(image.width * image.height * FILTERED_PIXEL_WORK)  # To see whether all rows are there.
    complete = complete_png(data, header)
    if complete is not data:
        image = _open(complete, "PNG", limit)
    dpi = REFERENCE_DPI
    if resolution is not None and len(resolution) >= 9 and resolution[8] == 1:
        dpi = _dots_per_inch(*struct.unpack_from(">II", resolution))
    if header[8] > 8:
        if image.mode == "I;16":
            return _rgba(_grey(image, transparent), dpi, stored_premultiplied=True)
        if colors_16:
            # Windows ignores a transparent colour of another size than three 16-bit samples.
            keyed = _keyed(image, complete, transparent) if transparent and len(transparent) == 6 else image
            return _rgba(keyed, dpi, stored_premultiplied=True)
    # GDI+ keeps the pixels premultiplied, which effects take apart again.
    return _rgba(image, dpi, stored_premultiplied=True)


def _without_chunks_after_pixels(data: bytes) -> bytes:
    """The file ended after its pixel data: Windows does not read on, so damage there does not matter."""
    pixels = False
    for at, name, _ in png_chunks(data):
        if name == b"IDAT":
            pixels = True
        elif pixels:
            return data[:at] + PNG_END
    return data


def _keyed(image: Image.Image, data: bytes, key: bytes) -> Image.Image:
    """16-bit colours by their higher bytes, transparent where all bits are those of ``key``."""
    low = Image.open(BytesIO(data), formats=["PNG"])
    # Read as little-endian samples, the lower bytes become the higher ones that Pillow keeps.
    low.tile = [tile._replace(args="RGB;16L") for tile in low.tile]
    high, low = _decoded(image).tobytes(), _decoded(low).tobytes()
    wanted = (bytes(key[0::2]), bytes(key[1::2]))
    alpha = bytes(0 if (high[at : at + 3], low[at : at + 3]) == wanted else 255 for at in range(0, len(high), 3))
    result = image.convert("RGBA")
    result.putalpha(Image.frombytes("L", image.size, alpha))
    return result


def _grey(image: Image.Image, transparent: bytes | None) -> Image.Image:
    """16-bit greys. With a transparent one, Windows uses their higher bytes like those of colours."""
    charge_bitmap_work(image.width * image.height * GREY_WORK)
    values = [value for (value,) in struct.iter_unpack("<H", _decoded(image).tobytes("raw", "I;16"))]
    if transparent is None or len(transparent) != 2:
        return Image.frombytes("L", image.size, bytes(map(grey_level, values)))
    key = int.from_bytes(transparent)
    pixels = b"".join(bytes((value >> 8, 255 * (value != key))) for value in values)
    return Image.frombytes("LA", image.size, pixels)


def _load_gif(data: bytes, limit: int) -> StoredPixels:
    image = _open(data, "GIF", limit)
    gif = gif_files.parse(data)
    if not all(gif.canvas):
        raise UnreadableImage(f"Windows does not draw a GIF image of {gif.canvas[0]}x{gif.canvas[1]} pixels")
    several = _several_frames(image, len(gif.frames))
    # An animation shows its first frame. Without delay or loop, GDI+ draws all frames over each other.
    animated = several and bool(image.info.get("duration") or "loop" in image.info)
    canvas = gif.canvas  # One still frame is cut off at its edges.
    if several:
        canvas = gif_files.covering(gif.frames[:1] if animated else gif.frames, canvas)
    check_size(*canvas, limit)
    charge_bitmap_work(canvas[0] * canvas[1] * FILTERED_PIXEL_WORK * (len(gif.frames) if several else 1))
    try:
        if several and not animated:
            return _rgba(gif_files.all_frames(gif))
        first = gif.frames[0]
        whole = (0, 0, *gif.canvas)
        plain = first.code_size >= 2 and not first.cut
        if (
            plain
            and first.box == whole
            and first.table
            and image.size == gif.canvas
            and image.tile
            and image.tile[0][1] == whole
        ):
            try:
                return _rgba(image)
            except DamagedImage:
                pass  # Codes without their end, for instance.
        return _rgba(gif_files.one_frame(gif, animated=animated))
    except UnreadableImage:
        raise
    except DAMAGED as error:
        raise ValueError(f"GIF decoding failed where no file is known to reach: {error}") from error


def _load_jpeg(data: bytes, limit: int) -> StoredPixels:
    data = _closed(data)
    image = _open(data, "JPEG", limit)
    if image.mode == "CMYK":
        _convertible(image.mode, "JPEG")
    elif image.mode not in ("L", "RGB"):
        raise ValueError(f"Pillow reads JPEG files only as L, RGB and CMYK, not {image.mode}")
    unit, density = image.info.get("jfif_unit"), image.info.get("jfif_density", (0, 0))
    if "jfif" not in image.info:
        # Without a JFIF segment, the resolution of an Exif one counts.
        exif = image.getexif()
        unit, density = {2: 1, 3: 2}.get(exif.get(EXIF_UNIT, 2)), tuple(exif.get(tag, 0) for tag in EXIF_DENSITY)
    dpi = REFERENCE_DPI
    if unit in (1, 2) and min(density) > 0:
        dpi = tuple(float(value) * (1.0 if unit == 1 else 2.54) for value in density)
    try:
        return _jpeg_pixels(image, dpi)
    except DamagedImage:
        # The scans that are there make a progressive picture, unless the decoder stops in one.
        if image.info.get("progressive"):
            raise UnreadableImage("Windows does not draw a progressive JPEG image whose decoding fails") from None
        # A sequential one ends at a marker that does not belong in it; the error that follows comes too late.
        end = _stray_marker(data)
        if end is not None:
            try:
                return _jpeg_pixels(_open(data[:end] + JPEG_END, "JPEG", limit), dpi)
            except DamagedImage:
                pass
        raise UnreadableImage("Windows does not draw a JPEG image whose decoder fails before its pixels") from None


def _jpeg_pixels(image: Image.Image, dpi: tuple[float, float]) -> StoredPixels:
    if image.mode == "CMYK":
        # YCCK too, which the decoder turns into CMYK.
        return _profiled(image, dpi, without_alpha=True)
    return _rgba(image, dpi, without_alpha=image.mode == "RGB")


def _closed(data: bytes) -> bytes:
    """The file with as many ends of the image after it as are read, as Windows' decoder reads at its end.

    Where the data ends early, the rest of the picture is grey.
    """
    return data + JPEG_END * (max(_after_headers(data) - len(data), 0) // 2 + 2)


def _after_headers(data: bytes) -> int:
    """Where the segments before the pixels end: after the header of the first scan."""
    at = 2
    while at + 4 <= len(data) and data[at] == 0xFF and data[at + 1] not in JPEG_WITHOUT_LENGTH:
        marker = data[at + 1]
        at += 2 + int.from_bytes(data[at + 2 : at + 4])
        if marker == JPEG_SCAN:
            break
    return at


def _stray_marker(data: bytes) -> int | None:
    """Where the first marker lies among the pixels that the decoder does not take there."""
    at = _after_headers(data)
    while at < len(data) - 1:
        if data[at] != 0xFF or data[at + 1] in (0, 0xFF) or JPEG_RESTART <= data[at + 1] < JPEG_RESTART + 8:
            at += 1
            continue
        marker = data[at + 1]
        if marker == JPEG_END[1]:
            return None
        if marker not in JPEG_SEGMENTS_BETWEEN_SCANS:
            return at
        at += 2 + int.from_bytes(data[at + 2 : at + 4])
    return None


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


def _load_bmp(data: bytes, limit: int) -> StoredPixels:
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
        usual = BMP_16BPP_MASKS if bits == 16 else {BMP_32BPP_MASKS: PixelFormat.RGB_32BPP}
        if not masks[3] and masks[:3] in usual:
            pixel_format, masks = usual[masks[:3]], None  # Read as before, without bit fields.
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
        pixels = b"".join(pixels[at : at + stride] for at in range(len(pixels) - stride, -1, -stride))
    dpi = _dots_per_inch(across, down)
    return StoredPixels(
        width, abs(height), stride, pixels, convert, dpi, straight=straight, without_alpha=without_alpha
    )


def _load_icon(data: bytes, limit: int) -> StoredPixels:
    """The last picture of an icon, whatever the sizes: a PNG file, or a DIB whose AND mask leaves pixels out."""
    (count,) = struct.unpack_from("<H", data, 4)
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
        return _load_png(picture, limit)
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
    if bits == 32 and masks in ((), BMP_32BPP_MASKS):
        rows = picture[start : start + stride * height]
        if any(rows[3::4]):
            # Alpha, and without the AND mask.
            rows = b"".join(rows[at : at + stride] for at in range(len(rows) - stride, -1, -stride))
            straight = STRAIGHT_ROWS[PixelFormat.ARGB_32BPP]
            return StoredPixels(width, height, stride, rows, ROWS[PixelFormat.ARGB_32BPP], straight=straight)
    head = struct.pack("<IiiHHIIiiII", size, width, height, 1, bits, compression, 0, 0, 0, used, 0)
    decoded = _load_bmp(b"BM" + struct.pack("<IHHI", 14 + len(pixels), 0, 0, 14 + start) + head + pixels[size:], limit)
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


def _load_tiff(data: bytes, limit: int) -> StoredPixels:
    found = tiff_files.directory(data)
    if found is None:
        raise UnreadableImage("Windows does not open a TIFF image whose directory goes beyond the file")
    if not (found.value(data, tiff_files.WIDTH, 0) and found.value(data, tiff_files.HEIGHT, 0)):
        raise UnreadableImage("A TIFF image without pixels")
    if not found.values(data, TIFF_BITS, [1]):  # Without values that can be read, there is one bit.
        raise UnreadableImage("Windows does not open a TIFF image whose bits per sample have no value")
    if found.value(data, tiff_files.SAMPLES, 1) >= TIFF_MOST_SAMPLES:
        raise UnreadableImage(f"Windows does not open a TIFF image of {TIFF_MOST_SAMPLES} samples or more")
    photometric = found.value(data, TIFF_PHOTOMETRIC)
    if photometric == tiff_files.PALETTE and not found.values(data, tiff_files.COLORMAP):
        raise UnreadableImage("Windows does not open a TIFF image of indexes without colours for them")
    size = tiff_files.unknown_compression(data, found)
    if size is not None:
        return _tiff_zeros(data, found, size, limit)
    compression = found.value(data, tiff_files.COMPRESSION, tiff_files.RAW)
    if compression == tiff_files.OLD_JPEG:
        jpeg, rebuilt = tiff_files.old_jpeg(data, found)
        picture = _load_jpeg(jpeg, limit)
        picture.without_alpha = False  # The decoder of TIFF gives alpha for a table to change.
        if rebuilt:
            picture.approximation = tiff_files.REBUILT_JPEG
        return picture
    if compression in tiff_files.CCITT and tiff_files.fax_options(data, found) & fax_files.UNCOMPRESSED:
        # Windows draws a pattern of grey pixels at every eighth pair of the device's columns, not the picture.
        raise UnsupportedOperation("Fax codes with the option of codes that are not compressed")
    bits = found.values(data, TIFF_BITS, [1])
    predictor = tiff_files.predictor(data, found)
    sample_format = found.value(data, tiff_files.SAMPLE_FORMAT, 1)
    # Only LZW and deflate have a predictor; Windows refuses one that it does not know or cannot undo.
    if predictor not in (1, 2, tiff_files.FLOATING):
        raise UnreadableImage(f"Windows does not open a TIFF image of predictor {predictor}")
    if predictor == tiff_files.FLOATING and sample_format != tiff_files.FLOAT:
        raise UnreadableImage("Windows does not open a TIFF image whose predictor is for floating point numbers")
    if predictor == 2 and bits[0] not in (8, 16):
        raise UnreadableImage(f"Windows does not open a TIFF image of {bits[0]}-bit samples with the predictor")
    normal = tiff_files.normalised(data, found)
    if normal is data:
        normal = tiff_files.decoded(data, found)
    if normal is not None and normal is not data:
        return _load_tiff(normal, limit)
    try:
        return _tiff_pixels(data, found, limit)
    except DamagedImage:
        if compression == tiff_files.JPEG:
            # Pillow fails where the decoder refuses the header of a strip, and Windows draws nothing.
            raise UnreadableImage("Windows does not draw a TIFF image in JPEG whose decoder fails") from None
        # Windows draws what the decoder wrote before it stopped, and zeros after it.
        normal = tiff_files.decoded(data, found, damaged=True)
        if normal is None:
            raise
        return _load_tiff(normal, limit)


def _tiff_pixels(data: bytes, found: tiff_files.Directory, limit: int) -> StoredPixels:
    """The pixels of a file whose tags and strips are as Windows reads them."""
    samples, bits = found.value(data, tiff_files.SAMPLES, 1), found.values(data, TIFF_BITS, [1])
    compression = found.value(data, tiff_files.COMPRESSION, tiff_files.RAW)
    photometric, extra = found.value(data, TIFF_PHOTOMETRIC), found.values(data, TIFF_EXTRA_SAMPLES, [])
    planar = found.value(data, tiff_files.PLANAR, 1) == 2
    width = found.value(data, tiff_files.WIDTH, 0)
    changes: dict = {TIFF_ORIENTATION: None}  # GDI+ does not turn the image.
    if photometric is None and samples == 3:
        changes[TIFF_PHOTOMETRIC] = [PHOTOMETRIC_RGB]
        photometric = PHOTOMETRIC_RGB
    ignored = extra[:1] == [UNSPECIFIED] and photometric in (tiff_files.WHITE_IS_ZERO, None)
    if samples > 1 and planar and (photometric == tiff_files.PALETTE or ignored and samples == 2):
        # Further samples beside indexes, and one of no meaning beside grey where zero is white, are ignored: the
        # first plane alone. Grey where zero is black reads its samples as greys.
        pieces = tiff_files.layout(data, found)
        first = len(pieces.offsets) // samples
        alone = {tiff_files.SAMPLES: [1], TIFF_BITS: bits[:1], TIFF_EXTRA_SAMPLES: None, tiff_files.PLANAR: None}
        alone |= {pieces.places: pieces.offsets[:first], pieces.sizes_tag: pieces.counts[:first]}
        return _load_tiff(tiff_files.rewritten(data, found, alone), limit)
    sample_format = found.value(data, tiff_files.SAMPLE_FORMAT, 1)
    if sample_format == tiff_files.SIGNED and bits[0] == 16:
        changes[tiff_files.SAMPLE_FORMAT] = None  # Read as unsigned.
    if bits[0] == 32 and samples > 1:
        raise UnreadableImage("Windows does not open TIFF images of several samples of 32 bits")
    if compression == tiff_files.JPEG and bits[0] != 8:
        raise UnreadableImage(f"Windows does not open TIFF images in JPEG of {bits[0]} bits per sample")
    if bits[0] == 32 and photometric in (tiff_files.GREY, tiff_files.WHITE_IS_ZERO, None):
        changes[tiff_files.SAMPLE_FORMAT] = [tiff_files.FLOAT]  # Windows reads integers as such numbers too.
    if photometric == PHOTOMETRIC_RGB and samples == 4 and not extra:
        extra = [UNSPECIFIED]  # The fourth sample is alpha all the same.
    if photometric == tiff_files.SEPARATED and samples > 4:
        raise UnreadableImage("Windows does not open TIFF images in CMYK with extra samples")
    if photometric in TIFF_PROFILED and samples < len(TIFF_PROFILED[photometric]):
        raise UnreadableImage(
            f"Windows does not open TIFF images in {PROFILED_NAMES[TIFF_PROFILED[photometric]]} of {samples} samples"
        )
    if photometric == tiff_files.CIELAB and bits[0] != 8:
        raise UnreadableImage(f"Windows does not open TIFF images in CIELab of {bits[0]} bits")
    profiled = photometric in TIFF_PROFILED and compression != tiff_files.JPEG and bits[0] in (8, 16)
    # Planes of grey where zero is white, which is also grey of no colour space, and alpha.
    white_alpha = photometric in (tiff_files.WHITE_IS_ZERO, None) and samples == 2 and bits[0] == 8 and planar
    wide = (
        photometric == PHOTOMETRIC_RGB
        and (samples > 4 or bits[0] in (4, 16) or bits[0] == 1 and samples == 3)
        or (
            photometric == tiff_files.GREY
            and samples == 2
            and bits[0] in (8, 16)
            and (extra[:1] == [UNSPECIFIED] or planar)
        )
        or white_alpha
        or profiled
    )
    if extra and (not wide and samples == 4 or samples == 2 and photometric in (tiff_files.GREY, tiff_files.PALETTE)):
        # The fourth sample of RGB is alpha, whatever it is declared as, and premultiplied colours stay as they
        # are; so is a second one of grey that is declared alpha. Beside indexes it is ignored.
        changes[TIFF_EXTRA_SAMPLES] = [STRAIGHT]
    pixel_format = PixelFormat.PARGB_32BPP if extra[:1] == [PREMULTIPLIED] else PixelFormat.ARGB_32BPP
    if wide and bits[0] not in (4, 8, 16) and not (bits[0] == 1 and samples == 3):
        raise UnreadableImage(f"Windows does not open TIFF images of several samples of {bits[0]} bits")
    if wide:
        image, values = _tiff_samples(data, found, changes, samples, bits[0], limit)
        size, dpi = (width, image.height), _tiff_dpi(image, image.tag_v2)
        if profiled:
            return _profiled_samples(TIFF_PROFILED[photometric], values, bits[0], size, dpi)
        planes = [tiff_files.levels(plane, bits[0]) for plane in values]
        if white_alpha:
            planes[0] = planes[0].translate(INVERTED)
        if photometric == tiff_files.GREY or white_alpha:
            if extra[:1] == [UNSPECIFIED]:
                return _rgba(Image.frombytes("L", size, planes[0]), dpi)
            grey, alpha = (Image.frombytes("L", size, plane) for plane in planes[:2])
            return _rgba(Image.merge("RGBA", (grey, grey, grey, alpha)), dpi, pixel_format)
        alpha = planes[3] if samples >= 4 and bits[0] != 16 else b"\xff" * len(planes[0])
        picture = Image.merge("RGBA", [Image.frombytes("L", size, plane) for plane in (*planes[:3], alpha)])
        return _rgba(picture, dpi, pixel_format)
    image = _open(tiff_files.rewritten(data, found, changes), "TIFF", limit)
    tags = image.tag_v2
    compression, lossless = image.info.get("compression"), image.info.get("compression") in LOSSLESS_TIFF
    if photometric == PHOTOMETRIC_YCBCR and lossless:
        raise UnreadableImage("Windows does not open TIFF images with YCbCr colours unless they are in JPEG")
    if image.mode in ("CMYK", "LAB"):
        _convertible(image.mode, "TIFF")
        if max(tags.get(TIFF_BITS, (1,))) > 8:
            # Bits per sample are those of the first sample, and 16 bits without JPEG are read as greys before.
            raise ValueError(f"TIFF images in {PROFILED_NAMES[image.mode]} of more than 8 bits with {compression}")
        return _profiled(image, _tiff_dpi(image, tags))
    if image.mode == "PA":
        image = _decoded(image).convert("RGB")  # Alpha beside indexes is ignored.
    elif image.mode == "F":
        charge_bitmap_work(image.width * image.height * GREY_WORK)
        levels = tiff_files.float_levels(_decoded(image), photometric == tiff_files.WHITE_IS_ZERO)
        return _rgba(Image.frombytes("L", image.size, levels), _tiff_dpi(image, tags))
    elif image.mode in ("I;16", "I;16B"):
        image = tiff_files.little_endian(_decoded(image)) if image.mode == "I;16B" else image
        return _rgba(_grey(image, None), _tiff_dpi(image, tags))
    # Pillow leaves out extra samples of no meaning in planes, as Windows ignores them beside grey.
    modes = ("RGBA", "LA") if extra and image.mode not in ("RGB", "L") else ("1", "L", "P", "RGB")
    if image.mode not in modes or max(tags.get(TIFF_BITS, (1,))) > 8:
        raise ValueError(f"TIFF images in mode {image.mode}, which no sample layout that reaches here gives")
    if not lossless and compression != "jpeg":
        raise ValueError(f"TIFF images with compression {compression}, which Windows does not know")
    return _rgba(image, _tiff_dpi(image, tags), pixel_format)


def _tiff_zeros(data: bytes, found: tiff_files.Directory, size: tuple[int, int], limit: int) -> StoredPixels:
    """The picture of samples of zero, which Windows draws for a compression that it does not know."""
    photometric = found.value(data, TIFF_PHOTOMETRIC, PHOTOMETRIC_RGB)
    check_size(*size, limit)
    charge_bitmap_work(size[0] * size[1])
    if photometric == PHOTOMETRIC_YCBCR:
        raise UnreadableImage("Windows does not open TIFF images in YCbCr of a compression that it does not know")
    if photometric in TIFF_PROFILED:
        mode = TIFF_PROFILED[photometric]
        _convertible(mode, "TIFF")
        return _profiled(Image.new(mode, size, (0, 128, 128) if mode == "LAB" else 0), REFERENCE_DPI)
    if photometric == tiff_files.PALETTE:
        colormap = found.values(data, tiff_files.COLORMAP, [])
        third = len(colormap) // 3
        color = tuple(colormap[at] >> 8 for at in (0, third, 2 * third)) if third else (0, 0, 0)
    elif photometric in (tiff_files.GREY, tiff_files.RGB, tiff_files.WHITE_IS_ZERO):
        color = (255, 255, 255) if photometric == tiff_files.WHITE_IS_ZERO else (0, 0, 0)
    else:
        raise UnreadableImage(
            f"Windows does not open TIFF images in colour space {photometric} of an unknown compression"
        )
    return _rgba(Image.new("RGB", size, color))


def _tiff_samples(
    data: bytes, found: tiff_files.Directory, changes: dict, samples: int, bits: int, limit: int
) -> tuple[Image.Image, list]:
    """Each sample of a TIFF image read as greys, from planes or not, without the horizontal predictor.

    Gives the picture of the first plane, for its tags, and the values of each sample.
    """
    width = found.value(data, tiff_files.WIDTH, 0)
    predictor = found.value(data, tiff_files.PREDICTOR, 1) == 2
    grey = changes | {
        tiff_files.SAMPLES: [1],
        TIFF_BITS: [bits],
        TIFF_PHOTOMETRIC: [tiff_files.GREY],
        TIFF_EXTRA_SAMPLES: None,
        tiff_files.PLANAR: None,
        tiff_files.PREDICTOR: None,
    }
    tile_width = found.value(data, tiff_files.TILE_WIDTH)
    if found.value(data, tiff_files.PLANAR, 1) != 2:
        grey[tiff_files.WIDTH] = [width * samples]
        if tile_width:
            grey[tiff_files.TILE_WIDTH] = [tile_width * samples]
        image = _open(tiff_files.rewritten(data, found, grey), "TIFF", limit)
        values = _tiff_values(image, bits, predictor and samples)
        return image, [values[channel::samples] for channel in range(samples)]
    places, sizes = (
        (tiff_files.TILE_OFFSETS, tiff_files.TILE_COUNTS)
        if tile_width
        else (tiff_files.STRIP_OFFSETS, tiff_files.STRIP_COUNTS)
    )
    offsets, counts = found.values(data, places), found.values(data, sizes)
    if not offsets or not counts or len(counts) != len(offsets) or len(offsets) % samples:
        raise ValueError("TIFF images whose planes have different numbers of strips or tiles, which layout refuses")
    each, planes, first = len(offsets) // samples, [], None
    for channel in range(samples):
        part = slice(channel * each, (channel + 1) * each)
        plane = grey | {places: offsets[part], sizes: counts[part]}
        image = _open(tiff_files.rewritten(data, found, plane), "TIFF", limit)
        first = first or image
        planes.append(_tiff_values(image, bits, predictor and 1))
    return first, planes


def _tiff_values(image: Image.Image, bits: int, stride: int) -> bytearray:
    """The samples of a picture read as greys, the horizontal predictor of ``stride`` samples undone if not 0."""
    charge_bitmap_work(image.width * image.height * (GREY_WORK if bits == 16 or stride else FILTERED_PIXEL_WORK))
    values = tiff_files.sample_values(_decoded(image), bits)
    return tiff_files.undifferenced(values, image.width, stride, bits) if stride else values


def _profiled_samples(mode: str, values: list, bits: int, size: tuple[int, int], dpi) -> StoredPixels:
    """CMYK or CIELab from samples read as greys, by their higher bytes. Further samples are ignored."""
    _convertible(mode, "TIFF")
    planes = [tiff_files.levels(plane, bits, linear=False) for plane in values]
    if mode == "LAB":
        # Pillow keeps a* and b* from 128, where TIFF has them signed.
        planes[1:3] = [bytes(level ^ 0x80 for level in plane) for plane in planes[1:3]]
    count = len(mode)
    colours = Image.merge(mode, [Image.frombytes("L", size, plane) for plane in planes[:count]])
    return _profiled(colours, dpi)


def _convertible(mode: str, kind: str) -> None:
    if not color_profiles.convertible(mode):
        raise UnsupportedOperation(f"{kind} images in {PROFILED_NAMES[mode]} without Pillow's ImageCms to convert them")


def _tiff_dpi(image: Image.Image, tags) -> tuple[float, float]:
    if TIFF_ACROSS in tags and TIFF_DOWN in tags:  # Otherwise Pillow takes 1 DPI.
        return tuple(float(value) for value in image.info.get("dpi", REFERENCE_DPI))
    return REFERENCE_DPI
