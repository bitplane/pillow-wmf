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
from dataclasses import dataclass
from itertools import cycle

from PIL import Image

from . import tiff_files
from .light import color_level, grey_level, light_level, value_of_light
from .pixels import UnreadableImage
from .tiff_files import CIELAB, FLOAT, GREY, PALETTE, RGB, SAMPLE_FORMAT, SEPARATED, WHITE_IS_ZERO, YCBCR

UNSPECIFIED, PREMULTIPLIED, STRAIGHT = 0, 1, 2
GREYS = (WHITE_IS_ZERO, GREY, None)  # Grey of no colour space is white where it is zero.
PROFILED = {SEPARATED: "CMYK", CIELAB: "LAB"}
NAMES = {RGB: "RGB", PALETTE: "indexes", SEPARATED: "CMYK", YCBCR: "YCbCr", CIELAB: "CIELab"}
COLOURS = {RGB: 3, YCBCR: 3, CIELAB: 3, SEPARATED: 4}  # Samples without extra ones, where there are more than one.
MOST_EXTRA, MOST_UNDECLARED = 5, 5  # The most extra samples, and the most of a pixel if they are not declared.
# The bits of a sample of which Windows opens images: where samples are together, and where each is in a plane.
EVERY = {1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 32}
ALONE = EVERY, EVERY
UP_TO_16 = EVERY - {32}
INDEXES = EVERY - {12, 16, 32}
BYTES = {8, 16}
APART = UP_TO_16 - {1, 4}
NONE: tuple[set, set] = set(), set()
# By colour space, for one sample of a pixel, two, three, four, and five or more.
OPENED = {
    GREY: (ALONE, (APART - {2, 3}, APART), ({16}, APART - {8}), (BYTES, APART), (BYTES, APART)),
    RGB: (NONE, NONE, (UP_TO_16, UP_TO_16), (UP_TO_16, UP_TO_16), (BYTES, UP_TO_16)),
    PALETTE: ((INDEXES, INDEXES), *[({8}, APART & INDEXES)] * 4),
    SEPARATED: (NONE, NONE, NONE, (BYTES, BYTES), NONE),
    YCBCR: (NONE, NONE, ({8}, set()), NONE, NONE),  # In JPEG only.
    CIELAB: (NONE, NONE, *[({8}, {8})] * 3),
}
# The same where the first extra sample is declared to mean nothing.
OPENED_BESIDE_NOTHING = OPENED | {
    GREY: (ALONE, (BYTES, APART | {32}), ({16}, APART - {8} | {32}), *OPENED[GREY][3:]),
    RGB: (NONE, NONE, NONE, *OPENED[RGB][3:]),
}
NOT_IN_COLOUR = {2, 4, 5, 6}  # The formats of more than 8 bits that it has no RGB of. Unknown ones are plain numbers.
PACKED = {3, 5, 6, 7, 12}  # Those that are taken apart here, not by Pillow.
TURNED = {3, 5, 7}  # Windows reads these from the lowest bit of each byte, but as numbers from their highest.
FULL = 0xFFFF
NATIVE = "<" if sys.byteorder == "little" else ">"


@dataclass(frozen=True)
class Samples:
    """What the samples of an image are."""

    space: int
    count: int  # Of a pixel.
    bits: int
    planar: bool
    alone: bool  # A grey, and nothing beside it that Windows takes as alpha.
    halves: bool  # Floating point numbers of 16 bits, or their higher 12.
    alpha: int | None  # Whether the sample after the colours is premultiplied or straight alpha, or is not drawn.

    @property
    def drawn(self) -> int:
        return COLOURS.get(self.space, 1) + (self.alpha is not None)


def sample_format(data: bytes, found: tiff_files.Directory) -> int:
    """That of the first sample, of which Windows has 16 bits whatever the type of the tag."""
    return found.value(data, SAMPLE_FORMAT, 1) & 0xFFFF


def described(data: bytes, found: tiff_files.Directory) -> Samples:
    """The samples that the tags describe, if Windows opens an image of them."""
    space, count = found.value(data, tiff_files.PHOTOMETRIC), tiff_files.sample_count(data, found)
    bits, extra = found.values(data, tiff_files.BITS, [1])[0], found.values(data, tiff_files.EXTRA_SAMPLES, [])
    compression, numbers_as = found.value(data, tiff_files.COMPRESSION, 1), sample_format(data, found)
    planar = count > 1 and found.value(data, tiff_files.PLANAR) == 2
    in_jpeg = compression == tiff_files.JPEG
    if space in GREYS:
        # Modified Huffman is read with zero as white, also where the file says zero is black.
        white = space != GREY or compression == tiff_files.MODIFIED_HUFFMAN
        space = RGB if (count, bits) == (3, 8) and not extra else WHITE_IS_ZERO if white else GREY
    grey = space in GREYS
    if not grey and space not in OPENED:
        raise UnreadableImage(f"Windows does not open TIFF images in colour space {space}")
    first = extra[0] if extra else STRAIGHT
    table = OPENED_BESIDE_NOTHING if first == UNSPECIFIED else OPENED
    if (
        bits not in table[GREY if grey else space][min(count, 5) - 1][planar]
        or count > (COLOURS.get(space, 1) + MOST_EXTRA if extra else MOST_UNDECLARED)
        or (planar or bits != 8 if in_jpeg else space == YCBCR)
        or (space == RGB and bits > 8 and numbers_as in NOT_IN_COLOUR)
    ):
        name = f"{NAMES.get(space, 'grey')} of {count} samples of {bits} bits"
        raise UnreadableImage(f"Windows does not open TIFF images in {name}")
    # The second of many samples is alpha even where it is declared to mean nothing.
    alone = grey and (count == 1 or count < 4 and first == UNSPECIFIED)
    tile_width = found.value(data, tiff_files.TILE_WIDTH)
    another_width = tile_width not in (None, 0, found.value(data, tiff_files.WIDTH, 0))
    if another_width and grey and bits > 3 and not alone:
        raise UnreadableImage("Windows does not draw TIFF images of greys with alpha in tiles of another width")
    alpha = PREMULTIPLIED if first == PREMULTIPLIED else STRAIGHT
    beside = count > 3 if space == RGB else grey and not alone
    if not beside or (alpha == STRAIGHT if bits > 8 else grey and bits < 5):
        alpha = None
    halves = space == RGB and bits > 8 and numbers_as == FLOAT
    return Samples(space, count, bits, planar, alone, halves, alpha)


def numbers(rows: bytes, row: int, across: int, each: int, kind: Samples, order: str) -> bytes | array:
    """The samples in rows of ``across``, which are stored as pieces of ``each`` in ``row`` bytes. Those of 12 bits are
    the higher ones of 16."""
    bits, length = kind.bits, row * 8 // kind.bits
    if bits in PACKED:
        return _unpacked(rows, row, across, each, kind)
    values: bytes | array = rows
    if bits > 8:
        values = array("f" if bits == 32 else "H", rows)
        if order != NATIVE:
            values.byteswap()
    elif bits < 8:
        # Pillow spreads them over the levels.
        modes = ("1", "1") if bits == 1 else ("L", f"L;{bits}")
        spread = Image.frombytes(modes[0], (len(rows) * 8 // bits, 1), rows, "raw", modes[1]).convert("L")
        values = spread.tobytes().translate(bytes(level >> 8 - bits for level in range(256)))
    if length == each and across % each == 0:
        return values
    counts = cycle([min(each, across - first) for first in range(0, across, each)])
    parts = (values[at : at + count] for at, count in zip(range(0, len(values), length), counts, strict=False))
    return array(values.typecode, b"".join(parts)) if isinstance(values, array) else b"".join(parts)


def _unpacked(rows: bytes, row: int, across: int, each: int, kind: Samples) -> bytes | array:
    bits, planes = kind.bits, kind.count if kind.planar else 1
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
        if bits == 6 and each == across and not (kind.drawn == 2 and rest == 3):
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
