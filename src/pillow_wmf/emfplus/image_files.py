"""Image files inside EMF+ objects, decoded to the pixels that GDI+ draws.

GDI+ reads them with Windows' own codecs. Only kinds of file whose decoding is
known to give the same pixels are accepted. The others raise
``UnsupportedOperation``, because a picture that is nearly right would not be
noticed.
"""

import struct
import warnings
from fractions import Fraction
from io import BytesIO
from math import inf, nextafter

from PIL import Image, TiffImagePlugin

from ..binary import ResourceLimitError
from ..gdi import UnsupportedOperation
from ..geometry import charge_bitmap_work
from ..limits import DEFAULT_MAX_BITMAP_PIXELS, FILTERED_PIXEL_WORK
from . import gif_files
from .constants import PixelFormat
from .decoders import PNG, PNG_RGB, bmp_run_pixels, complete_png, grey_level, png_chunk, without_chunk
from .images import Bitmap
from .pixels import (
    REFERENCE_DPI,
    ROWS,
    STRAIGHT_ROWS,
    StoredPixels,
    UnreadableImage,
    check_size,
    indexed_rows,
)

METRES_PER_INCH = 0.0254
GREY_WORK, RUN_BYTE_WORK = 40, 20  # Of a 16-bit grey, and of a byte of run-length encoding.
TIFF_BITS, TIFF_PHOTOMETRIC, TIFF_ORIENTATION, TIFF_EXTRA_SAMPLES = 258, 262, 274, 338
TIFF_ACROSS, TIFF_DOWN = 282, 283
PHOTOMETRIC_RGB, PHOTOMETRIC_YCBCR = 2, 6
UNSPECIFIED, PREMULTIPLIED, STRAIGHT = 0, 1, 2
LOSSLESS_TIFF = {"raw", "packbits", "tiff_lzw", "tiff_adobe_deflate", "tiff_deflate", "tiff_ccitt", "group3", "group4"}
BY_PROFILE = "which Windows converts by a colour profile"
BMP_RUNS, BMP_MASKS = {1: 8, 2: 4}, 3  # Bits per index by compression.
BMP_16BPP_MASKS = {
    (0xF800, 0x07E0, 0x001F): PixelFormat.RGB565_16BPP,
    (0x7C00, 0x03E0, 0x001F): PixelFormat.RGB555_16BPP,
}
BMP_LONG_HEADERS = 56, 108, 124
BMP_32BPP_MASKS = (0xFF0000, 0xFF00, 0xFF)
JPEG_END = b"\xff\xd9"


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
    if data.startswith(b"\xff\xd8"):
        return _load_jpeg(data, limit)
    raise UnsupportedOperation("an image file of unknown format")


# What Pillow raises for damaged files.
DAMAGED = (EOFError, IndexError, OSError, SyntaxError, TypeError, ValueError, struct.error)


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
        # GDI+ draws what it could decode of a damaged file.
        raise UnsupportedOperation(f"a damaged {image.format} image: {error}") from None
    return image


def _rgba(
    image: Image.Image,
    dpi: tuple[float, float] = REFERENCE_DPI,
    pixel_format: PixelFormat = PixelFormat.ARGB_32BPP,
    without_alpha: bool | None = None,
) -> StoredPixels:
    pixels = _decoded(image).convert("RGBA")
    data = pixels.tobytes("raw", "BGRA")
    straight = STRAIGHT_ROWS[pixel_format]
    size = *pixels.size, 4 * pixels.width
    return StoredPixels(*size, data, ROWS[pixel_format], dpi, straight=straight, without_alpha=without_alpha)


def _several_frames(image: Image.Image) -> bool:
    try:
        return getattr(image, "is_animated", False)
    except DAMAGED as error:
        raise UnsupportedOperation(f"a damaged {image.format} image: {error}") from None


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
    header = png_chunk(data, b"IHDR")
    resolution, transparent = png_chunk(data, b"pHYs"), png_chunk(data, b"tRNS")
    colors_16 = header is not None and header[8:10] == bytes((16, PNG_RGB))
    if colors_16 and transparent is not None:
        data = without_chunk(data, b"tRNS")  # Its 16-bit colour is compared here, with all its bits.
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
            return _rgba(_grey(image, transparent), dpi)
        if colors_16:
            # Windows ignores a transparent colour of another size than three 16-bit samples.
            return _rgba(_keyed(image, complete, transparent) if transparent and len(transparent) == 6 else image, dpi)
        if transparent is not None:
            raise UnsupportedOperation("a PNG image of 16 bits per sample with a transparent colour")
    return _rgba(image, dpi)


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
    several = _several_frames(image)
    # An animation shows its first frame. Without delay or loop, GDI+ draws all frames over each other.
    animated = several and bool(image.info.get("duration") or "loop" in image.info)
    charge_bitmap_work(image.width * image.height * FILTERED_PIXEL_WORK * (len(gif.frames) if several else 1))
    try:
        if several and not animated:
            return _rgba(gif_files.all_frames(gif))
        first = gif.frames[0]
        whole = (0, 0, *gif.canvas)
        if first.box == whole and first.table and image.size == gif.canvas and image.tile and image.tile[0][1] == whole:
            try:
                return _rgba(image)
            except UnsupportedOperation:
                pass  # Codes without their end, for instance.
        return _rgba(gif_files.one_frame(gif, animated=animated))
    except DAMAGED as error:
        raise UnsupportedOperation(f"a damaged GIF image: {error}") from None


def _load_jpeg(data: bytes, limit: int) -> StoredPixels:
    # Where the data ends early, the rest of the picture is grey, as if the file had been closed properly.
    image = _open(data + JPEG_END, "JPEG", limit)
    if image.mode not in ("L", "RGB"):
        raise UnsupportedOperation(f"JPEG images in {image.mode}, {BY_PROFILE}")
    if image.info.get("progressive") and not data.rstrip(b"\0").endswith(JPEG_END):
        raise UnsupportedOperation("a progressive JPEG image that is not complete")
    unit, density = image.info.get("jfif_unit"), image.info.get("jfif_density", (0, 0))
    dpi = REFERENCE_DPI
    if unit in (1, 2) and min(density) > 0:
        dpi = tuple(value * (1.0 if unit == 1 else 2.54) for value in density)
    return _rgba(image, dpi, without_alpha=image.mode == "RGB")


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


def _load_bmp(data: bytes, limit: int) -> StoredPixels:
    try:
        offset, size, width, height, _, bits, compression, _, across, down, used = struct.unpack_from(
            "<10xIIiiHHIIiiI", data
        )
    except struct.error:
        raise UnreadableImage("Truncated BMP header") from None
    pixel_format = {16: PixelFormat.RGB555_16BPP, 24: PixelFormat.RGB_24BPP, 32: PixelFormat.RGB_32BPP}.get(bits)
    known = compression == 0 and bits in (1, 4, 8, 16, 24, 32) or BMP_RUNS.get(compression) == bits
    if compression == BMP_MASKS and len(data) >= 66:
        masks = struct.unpack_from("<III", data, 54)
        pixel_format = BMP_16BPP_MASKS.get(masks) if bits == 16 else pixel_format
        known = bits == 16 and pixel_format is not None or bits == 32 and masks == BMP_32BPP_MASKS
    if size < 40 or compression and size != 40 or not known:
        raise UnsupportedOperation(f"BMP images with {bits} bits, compression {compression} and header size {size}")
    check_size(width, abs(height), limit)
    offset, used = _bmp_pixels_start(offset, size, bits, compression, used, len(data))
    if bits <= 8:
        count = min(used or 1 << bits, 1 << bits)
        table = data[14 + size : 14 + size + 4 * count]
        palette = [0xFF000000 | color for (color,) in struct.iter_unpack("<I", table[: len(table) // 4 * 4])]
    if compression in BMP_RUNS:
        stride, convert = 4 * width, ROWS[PixelFormat.RGB_32BPP]
        charge_bitmap_work(width * abs(height) + len(data) * RUN_BYTE_WORK)
        pixels = bmp_run_pixels(data, offset, width, abs(height), bits, palette)
    else:
        stride = (width * bits + 31) // 32 * 4
        convert = indexed_rows(bits, palette) if bits <= 8 else ROWS[pixel_format]
        pixels = data[offset : offset + stride * abs(height)]
    if len(pixels) < stride * abs(height):
        raise UnsupportedOperation("a truncated BMP image")
    if height > 0:
        pixels = b"".join(pixels[at : at + stride] for at in range(len(pixels) - stride, -1, -stride))
    dpi = _dots_per_inch(across, down)
    return StoredPixels(width, abs(height), stride, pixels, convert, dpi, without_alpha=bits == 24)


def _with_tags(data: bytes, values: dict[int, int]) -> bytes:
    """A TIFF file with other values for tags of one 16-bit number in its first directory."""
    changed = bytearray(data)
    order = "<" if data.startswith(b"II") else ">"
    (start,) = struct.unpack_from(order + "I", data, 4)
    (count,) = struct.unpack_from(order + "H", data, start)
    for at in range(start + 2, start + 2 + 12 * count, 12):
        tag, field, length = struct.unpack_from(order + "HHI", data, at)
        if tag in values and (field, length) == (3, 1):
            struct.pack_into(order + "H", changed, at + 8, values[tag])
    return bytes(changed)


def _load_tiff(data: bytes, limit: int) -> StoredPixels:
    image = _open(data, "TIFF", limit)
    tags: TiffImagePlugin.ImageFileDirectory_v2 = image.tag_v2
    extra, pixel_format = tags.get(TIFF_EXTRA_SAMPLES), PixelFormat.ARGB_32BPP
    if extra is not None:
        if extra == (PREMULTIPLIED,):
            pixel_format = PixelFormat.PARGB_32BPP
        elif extra not in ((UNSPECIFIED,), (STRAIGHT,)):
            raise UnsupportedOperation("TIFF images with several extra samples")
    # GDI+ does not turn the image, and takes a fourth sample for alpha
    # whatever it is declared as. Read as straight alpha it stays as it is.
    try:
        plain = _with_tags(data, {TIFF_ORIENTATION: 1, TIFF_EXTRA_SAMPLES: STRAIGHT})
    except struct.error:
        raise UnsupportedOperation("a damaged TIFF image") from None
    image = _open(plain, "TIFF", limit)
    tags = image.tag_v2
    compression, lossless = image.info.get("compression"), image.info.get("compression") in LOSSLESS_TIFF
    photometric = tags.get(TIFF_PHOTOMETRIC)
    if photometric == PHOTOMETRIC_YCBCR and lossless:
        raise UnreadableImage("Windows does not open TIFF images with YCbCr colours unless they are in JPEG")
    if image.mode == "CMYK":
        raise UnsupportedOperation(f"TIFF images in CMYK, {BY_PROFILE}")
    modes = ("RGBA",) if extra is not None else ("1", "L", "P", "RGB")
    if image.mode not in modes or max(tags.get(TIFF_BITS, (1,))) > 8:
        raise UnsupportedOperation(f"TIFF images in mode {image.mode}")
    in_jpeg = compression == "jpeg" and image.mode == "RGB" and photometric in (PHOTOMETRIC_RGB, PHOTOMETRIC_YCBCR)
    if not lossless and not in_jpeg:
        raise UnsupportedOperation(f"TIFF images with compression {compression}")
    if tags.get(TIFF_ORIENTATION, 1) != 1 or _several_frames(image):
        raise UnsupportedOperation("TIFF images with several pages or a damaged orientation")
    dpi = REFERENCE_DPI
    if TIFF_ACROSS in tags and TIFF_DOWN in tags:  # Otherwise Pillow takes 1 DPI.
        dpi = tuple(float(value) for value in image.info.get("dpi", REFERENCE_DPI))
    return _rgba(image, dpi, pixel_format)
