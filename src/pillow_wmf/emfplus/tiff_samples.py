"""The samples of TIFF images: of which Windows opens an image, and the levels that their numbers stand for.

- Samples of less than 8 bits are spread evenly over the levels, and those of
  12 bits are the higher ones of 16.
- Colours of 16 bits go through linear light, in steps of 1/8192, as GDI+'s
  pixels of 48 bits do, and greys of 16 bits as those of PNG. Floating point
  numbers hold linear light, as greys of 32 bits always do.
- The fourth sample of RGB is alpha, also where it is not declared, and the
  second of greys of 5 to 8 bits if it is declared so or not at all. One of
  more bits counts only where it is declared premultiplied, and leaves the
  picture opaque. Alpha beside indexes is ignored.
"""

import math
import struct
import sys
from array import array
from collections.abc import Iterable
from itertools import cycle

from PIL import Image

from ..gdi import UnsupportedOperation
from . import tiff_files
from .light import color_level, grey_level, light_level, value_of_light
from .pixels import UnreadableImage
from .tiff_files import CIELAB, FLOAT, GREY, PALETTE, RGB, SEPARATED, WHITE_IS_ZERO, YCBCR

UNSPECIFIED, PREMULTIPLIED, STRAIGHT = 0, 1, 2
GREYS = (WHITE_IS_ZERO, GREY, None)  # Grey of no colour space is white where it is zero.
PROFILED = {SEPARATED: "CMYK", CIELAB: "LAB"}
COLOUR_SPACES = {
    **dict.fromkeys(GREYS, "grey"),
    RGB: "RGB",
    PALETTE: "indexes",
    SEPARATED: "CMYK",
    YCBCR: "YCbCr",
    CIELAB: "CIELab",
}
DEPTHS = {1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 32}  # The bits of a sample of which Windows opens some image.
PACKED = {3, 5, 6, 7, 12}  # Those that are taken apart here, not by Pillow.
MOST_EXTRA, MOST_UNDECLARED = 5, 5  # The most extra samples, and the most of a pixel if they are not declared.
TURNED = {3, 5, 7}  # Windows reads these from the lowest bit of each byte, but as numbers from their highest.
FULL = 0xFFFF


def colour_space(data: bytes, found: tiff_files.Directory) -> int | None:
    """The photometric interpretation; three samples of 8 bits are RGB also where they are declared as greys or not at
    all, if none is declared as an extra one."""
    photometric = found.value(data, tiff_files.PHOTOMETRIC)
    samples, bits = tiff_files.sample_count(data, found), found.values(data, tiff_files.BITS, [1])[0]
    if photometric in GREYS and (samples, bits) == (3, 8) and not found.values(data, tiff_files.EXTRA_SAMPLES):
        return RGB
    return photometric


def check_samples(data: bytes, found: tiff_files.Directory) -> None:
    """Refuse samples of which Windows opens no image."""
    photometric = colour_space(data, found)
    if photometric not in COLOUR_SPACES:
        raise UnreadableImage(f"Windows does not open TIFF images in colour space {photometric}")
    samples, bits = tiff_files.sample_count(data, found), found.values(data, tiff_files.BITS, [1])[0]
    planar = samples > 1 and found.value(data, tiff_files.PLANAR, 1) == 2
    in_jpeg = found.value(data, tiff_files.COMPRESSION, tiff_files.RAW) == tiff_files.JPEG
    extra = found.values(data, tiff_files.EXTRA_SAMPLES, [])
    if (
        bits not in DEPTHS
        or samples > (_own_samples(photometric) + MOST_EXTRA if extra else MOST_UNDECLARED)
        or in_jpeg
        and (bits != 8 or planar)
    ):
        opens = False
    elif photometric in (SEPARATED, CIELAB, YCBCR):
        opens = _opens_profiled(photometric, samples, bits, in_jpeg)
    elif photometric == PALETTE:
        opens = in_jpeg or bits <= 8 and _opens_beside(samples, bits, planar)
    elif photometric == RGB:
        opens = _opens_rgb(samples, bits, planar, extra, found.value(data, tiff_files.SAMPLE_FORMAT, 1))
    else:
        opens = _opens_grey(samples, bits, planar, extra, in_jpeg)
    if not opens:
        name = f"{COLOUR_SPACES[photometric]} of {samples} samples of {bits} bits"
        raise UnreadableImage(f"Windows does not open TIFF images in {name}")
    if photometric in GREYS and found.value(data, tiff_files.TILE_WIDTH) and not lone_grey(data, found):
        _check_tiles_beside(data, found, bits, planar, in_jpeg)


def _check_tiles_beside(data: bytes, found: tiff_files.Directory, bits: int, planar: bool, in_jpeg: bool) -> None:
    """Refuse greys with alpha, or a sample in its place, in tiles. Windows draws a picture that is one whole tile."""
    width, height = found.value(data, tiff_files.WIDTH, 0), found.value(data, tiff_files.HEIGHT, 0)
    tile = found.value(data, tiff_files.TILE_WIDTH), found.value(data, tiff_files.TILE_LENGTH)
    if width != tile[0] and bits > 3 and not in_jpeg:
        raise UnreadableImage("Windows does not draw TIFF images of greys with alpha in tiles of another width")
    whole = planar and bits > 3 and (width, height) == tile
    # What Windows does with the others is not known. Those of 2, 8 and 16 bits, and of 6 and 12 bits in one plane, are
    # read as they are in strips.
    if bits in PACKED and not whole and (planar or bits not in (6, 12)):
        raise UnsupportedOperation(f"TIFF images of {width}x{height} {bits}-bit greys with alpha in such tiles")


def _own_samples(space: int | None) -> int:
    return {RGB: 3, YCBCR: 3, CIELAB: 3, SEPARATED: 4}.get(space, 1)


def _opens_beside(samples: int, bits: int, planar: bool) -> bool:
    """Whether Windows opens numbers of so many bits with other samples beside those that it draws."""
    return samples == 1 or bits in (8, 16) or planar and bits not in (1, 4, 32)


def _opens_profiled(photometric: int, samples: int, bits: int, in_jpeg: bool) -> bool:
    if photometric == CIELAB:
        return samples >= 3 and bits == 8
    if photometric == YCBCR:
        return in_jpeg and samples == 3
    return samples == 4 and bits in (8, 16)


def _opens_rgb(samples: int, bits: int, planar: bool, extra: list, sample_format: int) -> bool:
    if samples < 3 or bits == 32 or bits in (12, 16) and sample_format not in (1, FLOAT):
        return False
    if samples == 3 and extra[:1] == [UNSPECIFIED]:
        return False
    return samples <= 4 or planar or bits in (8, 16)


def _opens_grey(samples: int, bits: int, planar: bool, extra: list, in_jpeg: bool) -> bool:
    if samples == 3 and bits == 8:
        return False  # With extra samples; without, they are RGB.
    if samples == 2 and not planar and bits in (5, 6, 7, 12):
        return extra[:1] != [UNSPECIFIED]
    if bits == 32 and samples in (2, 3):
        return planar and extra[:1] == [UNSPECIFIED]
    return _opens_beside(samples, bits, planar)


def lone_grey(data: bytes, found: tiff_files.Directory) -> bool:
    """Whether Windows takes a grey as one alone: those beside it are declared to mean nothing, and are not many."""
    samples = tiff_files.sample_count(data, found)
    return samples == 1 or samples < 4 and found.values(data, tiff_files.EXTRA_SAMPLES, [])[:1] == [UNSPECIFIED]


def alpha(data: bytes, found: tiff_files.Directory) -> int | None:
    """What the sample is declared as that Windows takes as alpha, straight unless premultiplied; None without one."""
    space, samples = colour_space(data, found), tiff_files.sample_count(data, found)
    bits = found.values(data, tiff_files.BITS, [1])[0]
    declared = [*found.values(data, tiff_files.EXTRA_SAMPLES, []), STRAIGHT][0]
    if space == RGB:
        counts = samples > 3 and (bits <= 8 or declared == PREMULTIPLIED)
    elif space in GREYS and not lone_grey(data, found):
        # The second of many samples is alpha even where it is declared to mean nothing.
        declared = declared or STRAIGHT
        counts = 5 <= bits <= 8 or bits in (12, 16) and declared == PREMULTIPLIED
    else:
        counts = False
    return declared if counts else None


def numbers(image: Image.Image, bits: int) -> bytes | array:
    """The samples of 1, 2, 4, 8, 16 or 32 bits of a picture that Pillow read as greys."""
    if bits == 32:
        return array("f", image.tobytes("raw", "F"))
    if bits == 16:
        values = array("H", image.tobytes("raw", image.mode))
        if (image.mode == "I;16B") != (sys.byteorder == "big"):
            values.byteswap()
        return values
    # Pillow spreads samples of fewer bits over the levels.
    return image.convert("L").tobytes().translate(bytes(level >> 8 - bits for level in range(256)))


def unpacked(
    rows: bytes, row: int, across: int, each: int, bits: int, planes: int = 1, *, grey_alpha: bool = False
) -> bytes | array:
    """Samples of rows of ``across``, which are stored as pieces of ``each`` in ``row`` bytes, in one of ``planes``.
    Those of 12 bits are the higher ones of 16. ``grey_alpha`` says that the planes are of a grey and its alpha."""
    if bits in TURNED:
        rows = rows.translate(tiff_files.REVERSED)
    shift = 4 if bits == 12 else 0
    values = {f"{value:0{bits}b}": value << shift for value in range(1 << bits)}
    counts = cycle([min(each, across - first) for first in range(0, across, each)])
    out: bytearray | array = array("H") if bits > 8 else bytearray()
    for start, count in zip(range(0, len(rows), row), counts, strict=False):
        digits = f"{int.from_bytes(rows[start : start + row]):0{8 * row}b}"
        out.extend([values[digits[at : at + bits]] for at in range(0, count * bits, bits)])
        rest = count % 4
        if bits == 6 and each == across and not (grey_alpha and rest == 3):
            # Windows reads four at a time, and of the rest as many as if those of all planes were in the row. Rows of
            # tiles, whose widths are multiples of 16, have no rest.
            last = count * planes % 4
            for missing in range(last, rest):
                out[missing - rest] = 0
            if rest == last == 3 and out[-2] & 3:
                out[-1] = 0  # It takes the lowest bits of the number before for higher ones of the last.
    return out if bits > 8 else bytes(out)


def inverted(values: bytes | array, bits: int) -> bytes | array:
    if bits == 32:
        return array("f", (1 - value for value in values))
    if bits > 8:
        return array("H", (FULL - value for value in values))
    top = (1 << bits) - 1
    return values.translate(bytes(max(top - value, 0) for value in range(256)))


def undivided(values: array, alpha: array) -> array:
    """Samples of 16 bits as they were before they were premultiplied."""
    pairs = zip(values, alpha, strict=True)
    return array("H", (min((value << 16) // part, FULL) if part else 0 for value, part in pairs))


def levels(values: bytes | array, bits: int, *, grey: bool = False) -> bytes:
    """8-bit levels of samples. Those of more bits go through linear light, in larger steps for ``grey``."""
    if bits == 8:
        return bytes(values)
    if bits > 8:
        return bytes(map(grey_level if grey else color_level, values))
    top = (1 << bits) - 1
    spread = [value * 255 / top for value in range(top + 1)]
    if grey and bits == 3:
        spread = [17 * round(value * 15 / top) for value in range(top + 1)]  # Windows makes them greys of 4 bits.
    return values.translate(bytes(map(round, spread)).ljust(256, b"\0"))


def float_levels(values: Iterable[float], steps: int) -> bytes:
    """8-bit levels of floating point numbers, which hold linear light in as many ``steps``."""
    # Not a number is 0 too.
    return bytes(0 if not value > 0 else 255 if value >= 1 else light_level(value, steps) for value in values)


def half_floats(values: array) -> list[float]:
    """Floating point numbers of 16 bits, where infinity is 0 unlike in those of 32."""
    return [0.0 if value == math.inf else value for value in struct.unpack(f"={len(values)}e", values.tobytes())]


def values_of_light(values: Iterable[float]) -> array:
    """The samples of 16 bits that floating point numbers become before Windows divides them by alpha."""
    return array("H", map(value_of_light, values))


def colour_tables(data: bytes, found: tiff_files.Directory, bits: int) -> list[bytes]:
    """The levels of red, of green and of blue for each index."""
    count = 1 << bits
    stored = found.values(data, tiff_files.COLORMAP, [])
    if len(stored) < 3 * count:
        raise UnreadableImage("Windows does not open a TIFF image of indexes with fewer colours than they can name")
    reds_first = bytes(value // 257 for value in stored[: 3 * count])
    return [reds_first[at : at + count].ljust(256, b"\0") for at in range(0, 3 * count, count)]
