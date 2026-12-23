"""What the readers of image files share: what they return, reading with Pillow, and what it and Windows do with damage."""

import math
import struct
import warnings
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from io import BytesIO
from numbers import Real
from typing import NamedTuple

from PIL import Image

from ..binary import ResourceLimitError
from ..budget import charge_bitmap_work
from ..compressed import inflate
from ..gdi import UnsupportedOperation
from ..limits import FILTERED_PIXEL_WORK
from . import color_profiles
from .constants import PixelFormat
from .light import grey_level
from .pixels import REFERENCE_DPI, ROWS, STRAIGHT_ROWS, StoredPixels, UnreadableImage, check_size
from .single import double_below

METRES_PER_INCH, CENTIMETRES_PER_INCH = 0.0254, 2.54
# Of a pixel in CMYK or CIELab, of a sample that is not read in bulk, and of a byte of run-length encoding.
PROFILED_WORK, SAMPLE_WORK, RUN_BYTE_WORK = 2 * FILTERED_PIXEL_WORK, 40, 20
# What Pillow raises for damaged files.
DAMAGED = (EOFError, IndexError, OSError, OverflowError, SyntaxError, TypeError, ValueError, struct.error)
INFLATED_PIECE = 1 << 16
PROFILED_NAMES = {"CMYK": "CMYK", "LAB": "CIELab"}


class Rows(NamedTuple):
    """Decoded pixels as ``StoredPixels`` takes them."""

    stride: int
    data: bytes
    convert: Callable[[bytes, int], bytes]
    straight: Callable[[bytes, int], bytes] | None = None
    approximation: str | None = None


@dataclass(frozen=True)
class EncodedImage:
    """What a reader finds in a file before it decodes the pixels, which ``decode`` does."""

    size: tuple[int, int]
    decode: Callable[[], Rows]
    dots: tuple = (None, None)  # The resolution as the file declares it, as ``resolution`` takes it.
    without_alpha: bool = False
    work: int = FILTERED_PIXEL_WORK  # Of a pixel; the same for pixels of a kind in every format.

    def pixels(self, limit: int) -> StoredPixels:
        width, height = self.size
        check_size(width, height, limit)
        charge_bitmap_work(width * height * self.work)
        rows, dpi = self.decode(), resolution(*self.dots)
        flags = {"straight": rows.straight, "without_alpha": self.without_alpha}
        picture = StoredPixels(width, height, rows.stride, rows.data, rows.convert, dpi, **flags)
        picture.approximation = rows.approximation
        return picture


class DamagedImage(UnreadableImage):
    """Pillow's decoder stopped inside the pixels of a file.

    Readers that know what Windows keeps of such a file catch it; elsewhere
    nothing is drawn.
    """


def open_image(data: bytes, name: str) -> Image.Image:
    """Read the header. Its size is still to be checked."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            image = Image.open(BytesIO(data), formats=[name])
    except Image.DecompressionBombError as error:
        raise ResourceLimitError(str(error)) from None
    except DAMAGED as error:
        raise UnreadableImage(f"{name} image: {error}") from None
    return image


def decoded(image: Image.Image) -> Image.Image:
    try:
        image.load()
    except DAMAGED as error:
        raise DamagedImage(f"a damaged {image.format} image: {error}") from None
    return image


def stored(width: int, data: bytes, pixel_format: PixelFormat = PixelFormat.ARGB_32BPP) -> Rows:
    """Rows of 32 bits a pixel."""
    return Rows(4 * width, data, ROWS[pixel_format], STRAIGHT_ROWS.get(pixel_format))


def rgba(image: Image.Image, pixel_format: PixelFormat = PixelFormat.ARGB_32BPP) -> Rows:
    return stored(image.width, decoded(image).convert("RGBA").tobytes("raw", "BGRA"), pixel_format)


def check_convertible(mode: str, kind: str) -> None:
    if not color_profiles.convertible(mode):
        raise UnsupportedOperation(f"{kind} images in {PROFILED_NAMES[mode]} without Pillow's ImageCms to convert them")


def profiled(image: Image.Image) -> Rows:
    """An image in CMYK or CIELab, converted to sRGB by a profile that is not Windows' own."""
    rows = rgba(color_profiles.to_srgb(decoded(image)))
    return rows._replace(approximation=color_profiles.APPROXIMATIONS[image.mode])


def grey_image(image: Image.Image, transparent: bytes | None) -> Image.Image:
    """16-bit greys. With a transparent one, Windows uses their higher bytes like those of colours."""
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
        # One more byte than wanted, so that the checksum after the last of them is read too.
        content, damaged = inflate(inflater, stream[at : at + INFLATED_PIECE], size + 1 - len(out))
        out += content
        if damaged:
            return bytes(out[:size]), False, True
        if len(out) > size or inflater.eof:
            break
    return bytes(out[:size]), inflater.eof, False
