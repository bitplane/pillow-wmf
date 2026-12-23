"""The samples of TIFF images: of which Windows opens an image, and the levels that their numbers stand for.

- Samples of less than 8 bits are spread evenly over the levels, and those of
  12 bits are the higher ones of 16.
- Colours of 16 bits go through linear light, in steps of 1/8192, as GDI+'s
  pixels of 48 bits do, and greys of 16 bits as those of PNG. Floating point
  numbers hold linear light, as greys of 32 bits always do.
- The fourth sample of RGB is alpha, also where it is not declared, but one of
  more than 8 bits counts only where it is declared premultiplied. The second
  sample of a grey is alpha if it is declared so or not at all. Alpha beside
  indexes is ignored.
"""

import struct
import sys
from array import array
from collections.abc import Iterable
from itertools import cycle

from PIL import Image

from ..gdi import UnsupportedOperation
from . import tiff_files
from .light import color_level, grey_level, light_level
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
    """Refuse samples of which Windows opens no image, and report those that are not read here."""
    photometric = colour_space(data, found)
    if photometric not in COLOUR_SPACES:
        raise UnreadableImage(f"Windows does not open TIFF images in colour space {photometric}")
    samples, bits = tiff_files.sample_count(data, found), found.values(data, tiff_files.BITS, [1])[0]
    extra = found.values(data, tiff_files.EXTRA_SAMPLES, [])
    extra = extra[0] if extra else None
    planar = samples > 1 and found.value(data, tiff_files.PLANAR, 1) == 2
    if found.value(data, tiff_files.COMPRESSION, tiff_files.RAW) == tiff_files.JPEG:
        read = _reads_jpeg(photometric, samples, bits, planar)
    elif bits not in DEPTHS or photometric == YCBCR:
        read = False
    elif photometric in PROFILED:
        read = _reads_profiled(photometric, samples, bits)
    elif photometric == PALETTE:
        read = _reads_indexes(samples, bits, planar)
    elif photometric == RGB:
        read = _reads_rgb(samples, bits, planar, extra, found.value(data, tiff_files.SAMPLE_FORMAT, 1))
        if planar and found.value(data, tiff_files.PHOTOMETRIC) != RGB:
            read = None
    else:
        read = _reads_greys(samples, bits, planar, extra)
    if photometric is None and samples > 2 and read:
        read = None  # Not known.
    name = f"{COLOUR_SPACES[photometric]} of {samples} samples of {bits} bits"
    if read is False:
        raise UnreadableImage(f"Windows does not open TIFF images in {name}")
    if read is None:
        raise UnsupportedOperation(f"TIFF images in {name}, which are not read as Windows reads them")


# Whether samples are read here. False only where Windows was seen to open no image, and None where it opens one that
# cannot be drawn as it does, or where that is not known.


def _reads_jpeg(photometric: int | None, samples: int, bits: int, planar: bool) -> bool | None:
    if bits != 8:
        return False
    if photometric in (YCBCR, SEPARATED):
        return samples == (3 if photometric == YCBCR else 4)
    if photometric in (RGB, CIELAB) and samples < 3:
        return False
    if photometric in GREYS and samples == 3:
        return None  # With extra samples; without, they are RGB.
    return samples <= 4 and (photometric == RGB or not planar) or None


def _reads_profiled(photometric: int, samples: int, bits: int) -> bool:
    if photometric == CIELAB:
        return samples >= 3 and bits == 8
    return samples == 4 and bits in (8, 16)


def _reads_indexes(samples: int, bits: int, planar: bool) -> bool | None:
    if bits > 8:
        return False
    if bits in PACKED:
        return samples == 1 or None
    return samples == 1 or bits == 8 or bits == 2 and planar


def _reads_rgb(samples: int, bits: int, planar: bool, extra: int | None, sample_format: int) -> bool | None:
    floats = bits == 16 and sample_format == FLOAT
    if samples < 3 or bits == 32 or bits == 16 and sample_format not in (1, FLOAT):
        return False
    if samples > 4 and not planar and (bits not in (8, 16) or samples > 5 and extra is None):
        return False
    if samples > 3 and extra == PREMULTIPLIED and (bits == 12 or floats):
        return None  # Of floating point numbers a few levels differ; 12 bits are not known.
    return samples <= 4 or bits not in (3, 5, 6, 7) and not floats or None


def _reads_greys(samples: int, bits: int, planar: bool, extra: int | None) -> bool | None:
    if samples == 1:
        return True
    if bits == 8 and samples == 3:
        return False
    if bits in (8, 16):
        return samples == 2 or extra != PREMULTIPLIED or None
    if bits == 6 and samples == 2 and not planar:
        return extra in (None, STRAIGHT) or None
    if bits == 12 and samples == 2 and not planar:
        return extra != PREMULTIPLIED or None
    if bits == 32:
        return samples == 2 and planar and extra == UNSPECIFIED
    if bits in (1, 2, 4):
        return bits == 2 and planar
    return None


def alpha(data: bytes, found: tiff_files.Directory) -> int | None:
    """What the sample is declared as that Windows takes as alpha, straight unless premultiplied; None without one."""
    space, samples = colour_space(data, found), tiff_files.sample_count(data, found)
    bits = found.values(data, tiff_files.BITS, [1])[0]
    declared = [*found.values(data, tiff_files.EXTRA_SAMPLES, []), STRAIGHT][0]
    if space == RGB:
        counts = samples > 3 and (bits <= 8 or declared == PREMULTIPLIED)
    elif space in GREYS and samples > 3 and bits == 8:
        return STRAIGHT  # The second sample is alpha, even where it is declared to mean nothing.
    elif space in GREYS and samples == 2:
        counts = bits in (6, 8) and declared != UNSPECIFIED or bits == 16 and declared == PREMULTIPLIED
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


def unpacked(rows: bytes, row: int, across: int, each: int, bits: int) -> bytes | array:
    """Samples of rows of ``across``, which are stored as pieces of ``each`` in ``row`` bytes. Those of 12 bits are
    the higher ones of 16."""
    if bits in TURNED:
        rows = rows.translate(tiff_files.REVERSED)
    shift = 4 if bits == 12 else 0
    values = {f"{value:0{bits}b}": value << shift for value in range(1 << bits)}
    counts = cycle([min(each, across - first) for first in range(0, across, each)])
    out: bytearray | array = array("H") if bits > 8 else bytearray()
    for start, count in zip(range(0, len(rows), row), counts, strict=False):
        digits = f"{int.from_bytes(rows[start : start + row]):0{8 * row}b}"
        out.extend([values[digits[at : at + bits]] for at in range(0, count * bits, bits)])
        if bits == 6 and count % 4 == 3 and out[-2] & 3:
            out[-1] = 0  # Windows takes the lowest bits of the number before for higher ones of the last.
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
    # Without any alpha, what is not zero is full.
    return array(
        "H", (min((value * FULL + part // 2) // part if part else value * FULL, FULL) for value, part in pairs)
    )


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


def half_floats(values: array) -> tuple[float, ...]:
    return struct.unpack(f"={len(values)}e", values.tobytes())


def colour_tables(data: bytes, found: tiff_files.Directory, bits: int) -> list[bytes]:
    """The levels of red, of green and of blue for each index."""
    count = 1 << bits
    stored = found.values(data, tiff_files.COLORMAP, [])
    if len(stored) < 3 * count:
        raise UnreadableImage("Windows does not open a TIFF image of indexes with fewer colours than they can name")
    reds_first = bytes(value // 257 for value in stored[: 3 * count])
    return [reds_first[at : at + count].ljust(256, b"\0") for at in range(0, 3 * count, count)]
