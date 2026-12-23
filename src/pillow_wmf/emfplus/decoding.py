"""What the readers of image files share: reading with Pillow, and what it and Windows do with damage."""

import math
import struct
import warnings
import zlib
from fractions import Fraction
from io import BytesIO
from numbers import Real

from PIL import Image

from ..binary import ResourceLimitError
from ..budget import charge_bitmap_work
from ..gdi import UnsupportedOperation
from ..limits import FILTERED_PIXEL_WORK
from . import color_profiles
from .constants import PixelFormat
from .light import grey_level
from .pixels import REFERENCE_DPI, ROWS, STRAIGHT_ROWS, StoredPixels, UnreadableImage, check_size, premultiply
from .single import double_below

METRES_PER_INCH, CENTIMETRES_PER_INCH = 0.0254, 2.54
GREY_WORK, RUN_BYTE_WORK = 40, 20  # Of a 16-bit grey, and of a byte of run-length encoding.
# What Pillow raises for damaged files.
DAMAGED = (EOFError, IndexError, OSError, OverflowError, SyntaxError, TypeError, ValueError, struct.error)
INFLATED_PIECE = 1 << 16
PROFILED_NAMES = {"CMYK": "CMYK", "LAB": "CIELab"}


class DamagedImage(UnreadableImage):
    """Pillow's decoder stopped inside the pixels of a file.

    Readers that know what Windows keeps of such a file catch it; elsewhere
    nothing is drawn.
    """


def open_image(data: bytes, name: str, limit: int) -> Image.Image:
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


def decoded(image: Image.Image) -> Image.Image:
    charge_bitmap_work(image.width * image.height * FILTERED_PIXEL_WORK)
    try:
        image.load()
    except DAMAGED as error:
        raise DamagedImage(f"a damaged {image.format} image: {error}") from None
    return image


def rgba(
    image: Image.Image,
    dpi: tuple[float, float] = REFERENCE_DPI,
    pixel_format: PixelFormat = PixelFormat.ARGB_32BPP,
    without_alpha: bool = False,
    stored_premultiplied: bool = False,
) -> StoredPixels:
    pixels = decoded(image).convert("RGBA")
    data = pixels.tobytes("raw", "BGRA")
    if stored_premultiplied:
        data, pixel_format = premultiply(data), PixelFormat.PARGB_32BPP
    straight = STRAIGHT_ROWS[pixel_format]
    size = *pixels.size, 4 * pixels.width
    return StoredPixels(*size, data, ROWS[pixel_format], dpi, straight=straight, without_alpha=without_alpha)


def check_convertible(mode: str, kind: str) -> None:
    if not color_profiles.convertible(mode):
        raise UnsupportedOperation(f"{kind} images in {PROFILED_NAMES[mode]} without Pillow's ImageCms to convert them")


def profiled(image: Image.Image, dpi: tuple[float, float], **options) -> StoredPixels:
    """An image in CMYK or CIELab, converted to sRGB by a profile that is not Windows' own."""
    charge_bitmap_work(image.width * image.height * FILTERED_PIXEL_WORK)
    picture = rgba(color_profiles.to_srgb(decoded(image)), dpi, **options)
    picture.approximation = color_profiles.APPROXIMATIONS[image.mode]
    return picture


def grey_image(image: Image.Image, transparent: bytes | None) -> Image.Image:
    """16-bit greys. With a transparent one, Windows uses their higher bytes like those of colours."""
    charge_bitmap_work(image.width * image.height * GREY_WORK)
    values = [value for (value,) in struct.iter_unpack("<H", decoded(image).tobytes("raw", "I;16"))]
    if transparent is None or len(transparent) != 2:
        return Image.frombytes("L", image.size, bytes(map(grey_level, values)))
    key = int.from_bytes(transparent)
    pixels = b"".join(bytes((value >> 8, 255 * (value != key))) for value in values)
    return Image.frombytes("LA", image.size, pixels)


def resolution(across, down, to_inches=float) -> tuple[float, float]:
    """What a file declares, in dots per inch by ``to_inches``; as if it declared none unless both are above zero.

    The values may be of any type that a tag holds, so also text, or a fraction of nothing.
    """
    if all(isinstance(value, Real) and math.isfinite(value) and value > 0 for value in (across, down)):
        return to_inches(across), to_inches(down)
    return REFERENCE_DPI


def per_metre(value: int) -> float:
    """Dots per inch from dots per metre, in GDI+'s rounding."""
    return double_below(Fraction(METRES_PER_INCH) * value)


def per_centimetre(value) -> float:
    return float(value) * CENTIMETRES_PER_INCH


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
