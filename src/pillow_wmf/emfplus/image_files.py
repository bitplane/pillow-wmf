"""Image files inside EMF+ objects, decoded to the pixels that GDI+ draws.

Only files with a single possible decoding are accepted: lossless formats with
at most 8 bits per channel, and a palette or straight alpha. For the others
GDI+ relies on choices of Windows' own codecs, such as the inverse cosine
transform and the chroma filter of JPEG. They raise ``UnsupportedOperation``,
because a picture that is nearly right would not be noticed.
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
from .pixels import REFERENCE_DPI, ROWS, StoredPixels, UnreadableImage, check_size, indexed_rows

PNG = b"\x89PNG\r\n\x1a\n"
METRES_PER_INCH = 0.0254
TIFF_ORIENTATION, TIFF_EXTRA_SAMPLES, TIFF_BITS = 274, 338, 258
LOSSLESS_TIFF = {"raw", "packbits", "tiff_lzw", "tiff_adobe_deflate", "tiff_deflate", "tiff_ccitt", "group3", "group4"}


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
        raise UnsupportedOperation("JPEG images depend on the arithmetic of Windows' decoder")
    raise UnsupportedOperation("an image file of unknown format")


def _open(data: bytes, name: str, limit: int) -> Image.Image:
    """Read the header. ``limit`` replaces Pillow's own, which is global."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            image = Image.open(BytesIO(data), formats=[name])
    except Image.DecompressionBombError as error:
        raise ResourceLimitError(str(error)) from None
    except (OSError, SyntaxError, ValueError, struct.error) as error:
        raise UnreadableImage(f"{name} image: {error}") from None
    check_size(*image.size, limit)
    return image


def _rgba(image: Image.Image, dpi: tuple[float, float] = REFERENCE_DPI) -> StoredPixels:
    try:
        pixels = image.convert("RGBA")
    except (OSError, SyntaxError, ValueError, struct.error) as error:
        raise UnreadableImage(f"{image.format} image: {error}") from None
    data = pixels.tobytes("raw", "BGRA")
    return StoredPixels(*pixels.size, 4 * pixels.width, data, ROWS[PixelFormat.ARGB_32BPP], dpi)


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
    if header[8] > 8:
        raise UnsupportedOperation("PNG images with 16 bits per channel depend on the rounding of Windows' decoder")
    resolution = _png_chunk(data, b"pHYs")
    dpi = REFERENCE_DPI
    if resolution is not None and len(resolution) >= 9 and resolution[8] == 1:
        dpi = _dots_per_inch(*struct.unpack_from(">II", resolution))
    return _rgba(image, dpi)


def _load_gif(data: bytes, limit: int) -> StoredPixels:
    image = _open(data, "GIF", limit)
    if getattr(image, "is_animated", False):
        raise UnsupportedOperation("GIF images with several frames")
    if image.tile and image.tile[0][1] != (0, 0, *image.size):
        raise UnsupportedOperation("a GIF frame smaller than its canvas")
    return _rgba(image)


def _load_bmp(data: bytes, limit: int) -> StoredPixels:
    try:
        offset, size, width, height, _, bits, compression, _, across, down, used = struct.unpack_from(
            "<10xIIiiHHIIiiI", data
        )
    except struct.error:
        raise UnreadableImage("Truncated BMP header") from None
    if size < 40 or compression or bits not in (1, 4, 8, 24, 32):
        raise UnsupportedOperation(f"BMP images with {bits} bits, compression {compression} and header size {size}")
    check_size(width, abs(height), limit)
    stride = (width * bits + 31) // 32 * 4
    pixels = data[offset : offset + stride * abs(height)]
    if len(pixels) < stride * abs(height):
        raise UnreadableImage("Truncated BMP pixels")
    if height > 0:
        pixels = b"".join(pixels[at : at + stride] for at in range(len(pixels) - stride, -1, -stride))
    if bits > 8:
        convert = ROWS[PixelFormat.RGB_24BPP if bits == 24 else PixelFormat.RGB_32BPP]
    else:
        count = min(used or 1 << bits, 1 << bits)
        table = data[14 + size : 14 + size + 4 * count]
        convert = indexed_rows(bits, [0xFF000000 | color for (color,) in struct.iter_unpack("<I", table)])
    return StoredPixels(width, abs(height), stride, pixels, convert, _dots_per_inch(across, down))


def _load_tiff(data: bytes, limit: int) -> StoredPixels:
    image = _open(data, "TIFF", limit)
    tags: TiffImagePlugin.ImageFileDirectory_v2 = image.tag_v2
    compression = image.info.get("compression")
    if image.mode not in ("1", "L", "P", "RGB") or max(tags.get(TIFF_BITS, (1,))) > 8 or TIFF_EXTRA_SAMPLES in tags:
        raise UnsupportedOperation(f"TIFF images in mode {image.mode}")
    if compression not in LOSSLESS_TIFF or tags.get(TIFF_ORIENTATION, 1) != 1:
        raise UnsupportedOperation(f"TIFF images with compression {compression} or another orientation")
    if getattr(image, "n_frames", 1) > 1:
        raise UnsupportedOperation("TIFF images with several pages")
    return _rgba(image, tuple(float(value) for value in image.info.get("dpi", REFERENCE_DPI)))
