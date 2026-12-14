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
from ..limits import DEFAULT_MAX_BITMAP_PIXELS
from .constants import PixelFormat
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

PNG = b"\x89PNG\r\n\x1a\n"
METRES_PER_INCH = 0.0254
TIFF_BITS, TIFF_PHOTOMETRIC, TIFF_ORIENTATION, TIFF_EXTRA_SAMPLES = 258, 262, 274, 338
TIFF_ACROSS, TIFF_DOWN = 282, 283
PHOTOMETRIC_RGB = 2
UNSPECIFIED, PREMULTIPLIED, STRAIGHT = 0, 1, 2
LOSSLESS_TIFF = {"raw", "packbits", "tiff_lzw", "tiff_adobe_deflate", "tiff_deflate", "tiff_ccitt", "group3", "group4"}
BMP_RUNS, BMP_MASKS = 1, 3
BMP_16BPP_MASKS = {(0xF800, 0x07E0, 0x001F): PixelFormat.RGB565_16BPP}
BMP_32BPP_MASKS = (0xFF0000, 0xFF00, 0xFF)
JPEG_END = b"\xff\xd9"
# Horizontal and vertical samples of the first component for one of the others: 4:4:4, 4:2:2 and 4:2:0.
JPEG_SAMPLING = {(1, 1), (2, 1), (2, 2)}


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


def _rgba(
    image: Image.Image,
    dpi: tuple[float, float] = REFERENCE_DPI,
    pixel_format: PixelFormat = PixelFormat.ARGB_32BPP,
    without_alpha: bool | None = None,
) -> StoredPixels:
    try:
        pixels = image.convert("RGBA")
    except DAMAGED as error:
        # GDI+ draws what it could decode of a damaged file.
        raise UnsupportedOperation(f"a damaged {image.format} image: {error}") from None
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


def _png_chunk(data: bytes, wanted: bytes) -> bytes | None:
    """The first chunk of a type before the image data."""
    at = len(PNG)
    while at + 8 <= len(data):
        size, name = struct.unpack_from(">I4s", data, at)
        if name == wanted:
            return data[at + 8 : at + 8 + size]
        if name == b"IDAT":
            return None
        at += size + 12
    return None


def _load_png(data: bytes, limit: int) -> StoredPixels:
    image = _open(data, "PNG", limit)
    header = _png_chunk(data, b"IHDR")
    if header is None or len(header) < 13:
        raise UnreadableImage("PNG image without a header")
    if header[8] > 8 and (image.mode.startswith("I") or _png_chunk(data, b"tRNS") is not None):
        # The higher byte of a colour counts, but Windows calculates greys in another way.
        raise UnsupportedOperation("PNG images of 16-bit greys, or of 16 bits with a transparent colour")
    resolution = _png_chunk(data, b"pHYs")
    dpi = REFERENCE_DPI
    if resolution is not None and len(resolution) >= 9 and resolution[8] == 1:
        dpi = _dots_per_inch(*struct.unpack_from(">II", resolution))
    return _rgba(image, dpi)


def _load_gif(data: bytes, limit: int) -> StoredPixels:
    image = _open(data, "GIF", limit)
    # An animation shows its first frame. Without delay or loop, GDI+ draws all frames over each other.
    if _several_frames(image) and not image.info.get("duration") and "loop" not in image.info:
        raise UnsupportedOperation("GIF images with several frames that are not an animation")
    canvas = struct.unpack_from("<HH", data, 6)
    if image.size != canvas or image.tile and image.tile[0][1] != (0, 0, *canvas):
        # GDI+ searches the nearest colours of the palette again for these.
        raise UnsupportedOperation("a GIF frame that is not as large as its canvas")
    return _rgba(image)


def _load_jpeg(data: bytes, limit: int) -> StoredPixels:
    # Where the data ends early, the rest of the picture is grey, as if the file had been closed properly.
    image = _open(data + JPEG_END, "JPEG", limit)
    layers = image.layer
    if image.mode == "RGB":
        sampling = {layer[1:3] for layer in layers[1:]}
        known = sampling == {(1, 1)} and layers[0][1:3] in JPEG_SAMPLING
        coded_as_rgb = image.info.get("adobe_transform", 1) != 1 or [layer[0] for layer in layers] == list(b"RGB")
        if not known or coded_as_rgb:
            raise UnsupportedOperation("JPEG images with another sampling, or without conversion to YCbCr")
    elif image.mode != "L":
        raise UnsupportedOperation(f"JPEG images in mode {image.mode}")
    if image.info.get("progressive") and not data.rstrip(b"\0").endswith(JPEG_END):
        raise UnsupportedOperation("a progressive JPEG image that is not complete")
    unit, density = image.info.get("jfif_unit"), image.info.get("jfif_density", (0, 0))
    dpi = REFERENCE_DPI
    if unit in (1, 2) and min(density) > 0:
        dpi = tuple(value * (1.0 if unit == 1 else 2.54) for value in density)
    return _rgba(image, dpi, without_alpha=image.mode == "RGB")


def _load_bmp(data: bytes, limit: int) -> StoredPixels:
    try:
        offset, size, width, height, _, bits, compression, _, across, down, used = struct.unpack_from(
            "<10xIIiiHHIIiiI", data
        )
    except struct.error:
        raise UnreadableImage("Truncated BMP header") from None
    pixel_format = {16: PixelFormat.RGB555_16BPP, 24: PixelFormat.RGB_24BPP, 32: PixelFormat.RGB_32BPP}.get(bits)
    known = compression == 0 and bits in (1, 4, 8, 16, 24, 32) or (compression, bits) == (BMP_RUNS, 8)
    if compression == BMP_MASKS and len(data) >= 66:
        masks = struct.unpack_from("<III", data, 54)
        pixel_format = BMP_16BPP_MASKS.get(masks) if bits == 16 else pixel_format
        known = bits == 16 and pixel_format is not None or bits == 32 and masks == BMP_32BPP_MASKS
    if size < 40 or compression and size != 40 or not known:
        raise UnsupportedOperation(f"BMP images with {bits} bits, compression {compression} and header size {size}")
    check_size(width, abs(height), limit)
    stride = (width * bits + 31) // 32 * 4
    if compression == BMP_RUNS:
        pixels = bmp_runs(data, offset, width, height)
    else:
        pixels = data[offset : offset + stride * abs(height)]
    if len(pixels) < stride * abs(height):
        raise UnsupportedOperation("a truncated BMP image")
    if height > 0:
        pixels = b"".join(pixels[at : at + stride] for at in range(len(pixels) - stride, -1, -stride))
    if bits > 8:
        convert = ROWS[pixel_format]
    else:
        count = min(used or 1 << bits, 1 << bits)
        table = data[14 + size : 14 + size + 4 * count]
        table = table[: len(table) // 4 * 4]
        convert = indexed_rows(bits, [0xFF000000 | color for (color,) in struct.iter_unpack("<I", table)])
    dpi = _dots_per_inch(across, down)
    return StoredPixels(width, abs(height), stride, pixels, convert, dpi, without_alpha=bits == 24)


def bmp_runs(data: bytes, at: int, width: int, height: int) -> bytes:
    """Rows of run-length encoded indexes with their padding. Runs that leave pixels out are refused."""
    if height < 0:
        raise UnsupportedOperation("a run-length encoded BMP image from top to bottom")
    padding = bytes(-width % 4)
    rows, row = [], bytearray()
    while len(rows) < height:
        pair = data[at : at + 2]
        if len(pair) < 2:
            raise UnsupportedOperation("a truncated BMP image")
        count, value = pair
        at += 2
        if count:
            row += bytes((value,)) * count
        elif value > 2:
            row += data[at : at + value]
            at += value + value % 2
        elif value < 2 and len(row) == width:
            rows.append(bytes(row) + padding)
            row.clear()
            if value == 1:
                break
        else:
            raise UnsupportedOperation("a run-length encoded BMP image with gaps")
        if len(row) > width:
            raise UnsupportedOperation("a run-length encoded BMP image with too long rows")
    return b"".join(rows)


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
    modes = ("RGBA",) if extra is not None else ("1", "L", "P", "RGB")
    if image.mode not in modes or max(tags.get(TIFF_BITS, (1,))) > 8:
        raise UnsupportedOperation(f"TIFF images in mode {image.mode}")
    if not lossless and (compression, image.mode, tags.get(TIFF_PHOTOMETRIC)) != ("jpeg", "RGB", PHOTOMETRIC_RGB):
        raise UnsupportedOperation(f"TIFF images with compression {compression}")
    if tags.get(TIFF_ORIENTATION, 1) != 1 or _several_frames(image):
        raise UnsupportedOperation("TIFF images with several pages or a damaged orientation")
    dpi = REFERENCE_DPI
    if TIFF_ACROSS in tags and TIFF_DOWN in tags:  # Otherwise Pillow takes 1 DPI.
        dpi = tuple(float(value) for value in image.info.get("dpi", REFERENCE_DPI))
    return _rgba(image, dpi, pixel_format)
