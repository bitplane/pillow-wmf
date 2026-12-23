"""TIFF files as GDI+ draws them, where that is not what Pillow reads.

The first directory is read here, and rewritten where Windows takes the file
otherwise; Pillow then decodes the samples.

- Only the first page counts, and the orientation is ignored, also where it is
  not a single number.
- Without a colour space, three samples are RGB.
- A compression that Windows does not know gives samples of zero: black, the
  first colour of a palette, white where zero is white, no ink in CMYK; no
  picture in other colour spaces, such as YCbCr.
- JPEG of the old kind is the file where JPEGInterchangeFormat points, with or
  without its length; there is no picture without it, unless tables in tags
  describe one, which is drawn although Windows draws something else. Of
  YCbCr the first sample takes the first table and the others the second;
  other samples all take the first. Without these tables there is no picture.
- The first value of bits per sample counts for all samples, and without
  values that can be read there is one bit; RGB of single bits has levels 0
  and 255. RGB without samples per pixel has three and CMYK four. Planes of
  one sample are none.
  In fill order 2 the bits of each stored byte are turned, except in CCITT and
  JPEG; another fill order counts as 1.
- Windows reads as many strips or tiles as the image has, and ignores further
  ones; with fewer places or sizes, or compressed strips without sizes, there
  is no picture.
- Each strip or tile is decoded on its own into zeros, and keeps the bytes
  decoded before its data ends or is damaged; without compression it is all
  zeros, and PackBits stops at a run that lacks bytes. Strips of fax codes
  and tiles are decoded as fax_files describes. LZW is damaged where
  its first code is no clear code, or a code is not yet in the table. Only a
  strip that decodes whole has its predictor undone and, in a big-endian file,
  its samples of 16 bits turned; the others are read as little-endian. JPEG
  whose header the decoder refuses draws nothing.
- Of RGB with further samples, the fourth is alpha, also where it is not
  declared, and a first extra sample of 1 declares it premultiplied. Grey
  takes a second sample as alpha if it is declared alpha, premultiplied or
  not, or in planes if it is not declared; alpha beside indexes is ignored, as
  alpha of 16 bits.
- RGB of 16 bits goes through linear light, in steps of 1/8192, as GDI+'s
  pixels of 48 bits do, and greys of 16 bits as those of PNG, signed or not.
  Samples of 4 bits repeat their bits, and have no predictor.
- Greys of 32 bits are floating point numbers of linear light, also where they
  are declared integers, and 1 less the number where zero is white. There is
  no picture of several samples of 32 bits, of JPEG of other than 8 bits, of
  CMYK with extra samples, or of CIELab of other than 8 bits, whose extra
  samples are ignored; nor of ten samples or more, indexes without colours, or
  a predictor other than horizontal differences of 8 or 16 bits or that of
  floating point numbers.
"""

import struct
import sys
from array import array
from dataclasses import dataclass
from fractions import Fraction

from PIL import Image

from ..binary import ResourceLimitError
from ..budget import charge_bitmap_work
from ..limits import DEFAULT_LIMITS
from . import fax_files
from .decoding import inflated, per_centimetre, resolution
from .light import GREY_STEPS, color_level, light_level
from .pixels import UnreadableImage, check_size

BYTE, SHORT, LONG, RATIONAL, UNDEFINED = 1, 3, 4, 5, 7
SBYTE, SSHORT, SLONG, SRATIONAL, DOUBLE, IFD = 6, 8, 9, 10, 12, 13
INTEGERS = {BYTE: "B", SHORT: "H", LONG: "I", SBYTE: "b", SSHORT: "h", SLONG: "i"}
NUMBERS = INTEGERS | {RATIONAL: "II", SRATIONAL: "ii"}
FORMS = NUMBERS | {UNDEFINED: "B"}
SIZES = {kind: struct.calcsize(form) for kind, form in FORMS.items()}
WIDTH, HEIGHT, BITS, COMPRESSION, PHOTOMETRIC = 256, 257, 258, 259, 262
STRIP_OFFSETS, SAMPLES, ROWS_PER_STRIP, STRIP_COUNTS = 273, 277, 278, 279
TILE_WIDTH, TILE_LENGTH, TILE_OFFSETS, TILE_COUNTS, SAMPLE_FORMAT = 322, 323, 324, 325, 339
FILL_ORDER, T4_OPTIONS, T6_OPTIONS = 266, 292, 293
FLOATING, SIGNED, FLOAT = 3, 2, 3  # The predictor of floating point numbers; sample formats.
PLANAR, PREDICTOR, EXTRA_SAMPLES, JPEG_FORMAT, JPEG_LENGTH = 284, 317, 338, 513, 514
JPEG_TABLES, JPEG_RESTART, JPEG_Q_TABLES, JPEG_DC_TABLES, JPEG_AC_TABLES, SUBSAMPLING = 347, 515, 519, 520, 521, 530
ACROSS, DOWN, RESOLUTION_UNIT, CENTIMETRE = 282, 283, 296, 3
WHITE_IS_ZERO, GREY, RGB, PALETTE, SEPARATED, YCBCR, CIELAB, COLORMAP = 0, 1, 2, 3, 5, 6, 8, 320
# Tags of one value.
SINGLE = frozenset(
    (
        WIDTH,
        HEIGHT,
        COMPRESSION,
        PHOTOMETRIC,
        SAMPLES,
        ROWS_PER_STRIP,
        FILL_ORDER,
        PLANAR,
        PREDICTOR,
        TILE_WIDTH,
        TILE_LENGTH,
        ACROSS,
        DOWN,
        RESOLUTION_UNIT,
    )
)
# The types in which Windows reads the tags that matter here.
READ = {
    **dict.fromkeys((WIDTH, HEIGHT, COMPRESSION, PHOTOMETRIC, ROWS_PER_STRIP, TILE_WIDTH, TILE_LENGTH), (SHORT, LONG)),
    **dict.fromkeys((STRIP_OFFSETS, STRIP_COUNTS, TILE_OFFSETS, TILE_COUNTS), (SHORT, LONG)),
    **dict.fromkeys((SAMPLES, PLANAR, PREDICTOR, FILL_ORDER, COLORMAP, RESOLUTION_UNIT, JPEG_RESTART), (SHORT,)),
    **dict.fromkeys((T4_OPTIONS, T6_OPTIONS, JPEG_FORMAT, JPEG_LENGTH), (LONG,)),
    **dict.fromkeys((JPEG_Q_TABLES, JPEG_DC_TABLES, JPEG_AC_TABLES), (LONG,)),
    BITS: NUMBERS,
    SAMPLE_FORMAT: NUMBERS,
    EXTRA_SAMPLES: (BYTE, SHORT),
    ACROSS: (RATIONAL,),
    DOWN: (RATIONAL,),
    JPEG_TABLES: (UNDEFINED,),
    SUBSAMPLING: INTEGERS,  # Known of SHORT and SSHORT.
}
COUNTED_AS_MISSING = (SHORT, LONG, IFD)  # Of sizes of strips that are not read; in other types they end it.
TILE_TAGS = {TILE_WIDTH, TILE_LENGTH, TILE_OFFSETS, TILE_COUNTS}
# Windows draws something unexplained for these, the same each time; this is the picture the tables describe.
REBUILT_JPEG = "JPEG of the old kind in TIFF rebuilt from the tables in its tags, where Windows draws something else"
RAW, LZW, DEFLATE, OLD_DEFLATE, PACKBITS, OLD_JPEG, JPEG = 1, 5, 8, 32946, 32773, 6, 7
LZW_CLEAR, LZW_END, LZW_FIRST, LZW_LONGEST = 256, 257, 258, 12
# The compressions of Windows' decoder: none, CCITT, LZW, JPEG, deflate and PackBits.
KNOWN = {1, 2, 3, 4, 5, 6, 7, 8, 32773, 32946}
CCITT = (2, 3, 4)
MODIFIED_HUFFMAN = 2
DEFAULT_SAMPLES = {RGB: 3, SEPARATED: 4}
DEEPEST = 64  # Bits of a pixel of four samples of 16 bits.
# Of a stored byte of LZW or PackBits, and of a byte and a row of fax codes.
CODE_WORK, FAX_CODE_WORK, FAX_ROW_WORK = 30, 100, 200
STRIP_WORK = 200  # Of a strip or tile, whatever its size.
MOST_VALUES = 3 << 16  # Of a tag, but for the places of strips: the colours for indexes of 16 bits.


@dataclass
class Directory:
    """The tags of a page that Windows reads, all of whose values are there."""

    order: str
    entries: dict[int, tuple[int, int, bytes]]  # Tag: type, count, and the 4 bytes of the entry's value.
    ignored: dict[int, int]  # The types of the other tags, which mostly count as missing.

    def values(self, data: bytes, tag: int, default=None, most: int = MOST_VALUES):
        """The first ``most`` values of a tag; of a fraction, the numerator."""
        if tag not in self.entries:
            return default
        return self._numbers(data, tag, most)[:: len(FORMS[self.entries[tag][0]])]

    def fraction(self, data: bytes, tag: int) -> Fraction | None:
        """The value of a tag of one fraction, or None without one, or if it is one of nothing."""
        above, below = self._numbers(data, tag, 1) if tag in self.entries else (0, 0)
        return Fraction(above, below) if below else None

    def _numbers(self, data: bytes, tag: int, most: int) -> list[int]:
        kind, count, field = self.entries[tag]
        form = FORMS[kind]
        numbers = f"{self.order}{min(count, most) * len(form)}{form[0]}"
        if count * SIZES[kind] <= 4:
            return list(struct.unpack_from(numbers, field))
        return list(struct.unpack_from(numbers, data, struct.unpack(self.order + "I", field)[0]))

    def count(self, tag: int) -> int:
        return self.entries[tag][1] if tag in self.entries else 0

    def value(self, data: bytes, tag: int, default=None):
        values = self.values(data, tag, most=1)
        return values[0] if values else default


def directory(data: bytes) -> Directory | None:
    """The first directory, or None where it cannot be read.

    Windows reads a tag only in some types, one of a single value only where it
    has exactly one, and none whose values go beyond the file. Everything else
    is kept from Pillow, which may read it.
    """
    order = "<" if data[:2] == b"II" else ">"
    entries: dict[int, tuple[int, int, bytes]] = {}
    ignored: dict[int, int] = {}
    try:
        (start,) = struct.unpack_from(order + "I", data, 4)
        (count,) = struct.unpack_from(order + "H", data, start)
        for at in range(start + 2, start + 2 + 12 * count, 12):
            tag, kind, length, field = struct.unpack_from(order + "HHI4s", data, at)
            if tag in entries or tag in ignored:
                continue
            if _readable(tag, kind, length, struct.unpack(order + "I", field)[0], len(data)):
                entries[tag] = kind, length, field
            else:
                ignored[tag] = kind
    except struct.error:
        return None
    return Directory(order, entries, ignored)


def _readable(tag: int, kind: int, count: int, place: int, end: int) -> bool:
    if kind not in READ.get(tag, ()) or tag in SINGLE and count != 1:
        return False
    return count * SIZES[kind] <= 4 or place + count * SIZES[kind] <= end


def dots_per_inch(data: bytes, found: Directory) -> tuple[float, float]:
    """The resolution that the tags declare. Any unit but centimetres is an inch."""
    centimetres = found.value(data, RESOLUTION_UNIT) == CENTIMETRE
    across, down = found.fraction(data, ACROSS), found.fraction(data, DOWN)
    return resolution(across, down, per_centimetre if centimetres else float)


def rewritten(data: bytes, found: Directory, changes: dict) -> bytes:
    """The file with a first directory of other entries and only one page.

    ``changes`` maps tags to None, to leave them out, or to a list of values of
    one number each.
    """
    order = found.order
    out = bytearray(data)
    entries = dict(found.entries)
    later = bytearray()
    placed = {}  # Tags whose values follow the directory, at these places among them.
    for tag, values in changes.items():
        if values is None:
            entries.pop(tag, None)
            continue
        if min(values, default=0) < 0:
            raise UnreadableImage(f"A TIFF image whose tag {tag} is below zero")
        kind = (
            LONG
            if tag
            in (STRIP_OFFSETS, STRIP_COUNTS, TILE_OFFSETS, TILE_COUNTS, WIDTH, HEIGHT, ROWS_PER_STRIP, TILE_WIDTH)
            or max(values, default=0) > 0xFFFF
            else SHORT
        )
        if max(values, default=0) > 0xFFFFFFFF:
            raise ResourceLimitError(f"A TIFF image whose tag {tag} needs more than 32 bits")
        packed = struct.pack(f"{order}{len(values)}{FORMS[kind]}", *values)
        if len(packed) > 4:
            placed[tag] = len(later)
            later += packed
            packed = b""
        entries[tag] = (kind, len(values), packed)
    start = len(out) + len(out) % 2
    out += bytes(len(out) % 2)
    after = start + 2 + 12 * len(entries) + 4
    out += struct.pack(order + "H", len(entries))
    for tag, (kind, count, field) in sorted(entries.items()):
        if tag in placed:
            field = struct.pack(order + "I", after + placed[tag])
        out += struct.pack(order + "HHI", tag, kind, count) + field.ljust(4, b"\0")
    out += bytes(4) + later
    struct.pack_into(order + "I", out, 4, start)
    return bytes(out)


def _packbits(data: bytes, size: int) -> bytes:
    """Runs until ``size`` bytes, or until one that lacks bytes of these."""
    out, at = bytearray(), 0
    while len(out) < size and at < len(data):
        count = data[at]
        if count < 128:
            needed = min(count + 1, size - len(out))
            literal = data[at + 1 : at + 1 + needed]
            if len(literal) < needed:
                break
            out += literal
            at += count + 2
        elif count > 128:
            if at + 1 >= len(data):
                break
            out += data[at + 1 : at + 2] * (257 - count)
            at += 2
        else:
            at += 1
    return bytes(out[:size])


@dataclass
class Layout:
    """The strips or tiles that Windows reads, and the bytes that each decodes to."""

    places: int  # The tags of their offsets and of their sizes.
    sizes_tag: int
    offsets: list[int]
    counts: list[int]
    sizes: list[int]  # Of each decoded.
    row: int  # The bytes of a row of one of them.
    stride: int  # Samples from one to the next of the same kind, for the predictor.
    changes: dict  # What the file's tags need for Pillow to read the same.


def _samples(data: bytes, found: Directory) -> int:
    return found.value(data, SAMPLES, DEFAULT_SAMPLES.get(found.value(data, PHOTOMETRIC), 1))


def _rows_per_strip(data: bytes, found: Directory) -> int:
    height = found.value(data, HEIGHT, 0)
    rows = found.value(data, ROWS_PER_STRIP)
    return height if not rows or rows > height else rows


def layout(data: bytes, found: Directory) -> Layout:
    """The strips or tiles of the first page as Windows reads them.

    It needs as many places as the image has strips or tiles, and of sizes if
    they are given; further ones are ignored. Without sizes, those of strips
    without compression follow from the rows, and a single one of compressed
    data reaches the end of the file. A place at or beyond the end leaves no
    picture. The places and sizes may be in the tags of strips or of tiles,
    whichever the image has, and those of tiles count if it has both.
    """
    width, height = found.value(data, WIDTH, 0), found.value(data, HEIGHT, 0)
    bits = found.values(data, BITS, [1])[0]
    samples = _samples(data, found)
    planes = samples if found.value(data, PLANAR, 1) == 2 and samples > 1 else 1
    chunky = 1 if planes > 1 else samples
    tile_width, tile_length = found.value(data, TILE_WIDTH), found.value(data, TILE_LENGTH)
    changes: dict = {}
    if tile_width and not tile_length:
        raise UnreadableImage("Windows does not open a TIFF image with a tile width but no tile length")
    stored_places = TILE_OFFSETS if TILE_OFFSETS in found.entries else STRIP_OFFSETS
    stored_sizes = TILE_COUNTS if TILE_COUNTS in found.entries else STRIP_COUNTS
    if tile_width:
        places, sizes_tag = TILE_OFFSETS, TILE_COUNTS
        changes |= dict.fromkeys({STRIP_OFFSETS, STRIP_COUNTS} & found.entries.keys())
        row = (tile_width * bits * chunky + 7) // 8
        each = -(-width // tile_width) * -(-height // tile_length)
    else:
        places, sizes_tag = STRIP_OFFSETS, STRIP_COUNTS
        changes |= dict.fromkeys(TILE_TAGS & found.entries.keys())
        rows = _rows_per_strip(data, found)
        if ROWS_PER_STRIP in found.entries and found.value(data, ROWS_PER_STRIP) != rows:
            changes[ROWS_PER_STRIP] = [rows]  # One strip of all rows, for 0 or more rows than the image.
        row = (width * bits * chunky + 7) // 8
        each = -(-height // rows)
    needed = each * planes
    if any(found.ignored.get(tag, IFD) not in COUNTED_AS_MISSING for tag in (STRIP_COUNTS, TILE_COUNTS)):
        raise UnreadableImage("Windows does not open a TIFF image whose strips' sizes are in a type it does not read")
    if found.count(stored_places) < needed:
        raise UnreadableImage("Windows does not open a TIFF image with fewer strips or tiles than it needs")
    if stored_sizes in found.entries and found.count(stored_sizes) < needed:
        raise UnreadableImage("Windows does not open a TIFF image with fewer sizes of strips or tiles than it needs")
    charge_bitmap_work(needed * STRIP_WORK)
    offsets = found.values(data, stored_places, most=needed)
    counts = found.values(data, stored_sizes, most=needed)
    # Listed only now: a few bytes can declare billions of strips.
    if places == TILE_OFFSETS:
        sizes = [row * tile_length] * needed
    else:
        sizes = [row * min(rows, height - rows * strip) for strip in range(each)] * planes
    if counts is None or needed == 1 and counts[0] == 0:
        if found.value(data, COMPRESSION, RAW) == RAW:
            counts = sizes
        elif needed == 1:
            counts = [max(len(data) - offsets[0], 0)]
        else:
            raise UnreadableImage("Windows does not open a TIFF image of compressed strips without their sizes")
    if any(offset >= len(data) for offset in offsets) or 0 in counts:
        raise UnreadableImage("Windows does not open a TIFF image whose pixels lie beyond it")
    # A file that is rewritten goes on after its end, with tags that are no pixels.
    counts = [min(count, len(data) - offset) for offset, count in zip(offsets, counts, strict=True)]
    if found.count(places) != needed or counts != found.values(data, sizes_tag, most=needed + 1):
        changes |= {places: offsets, sizes_tag: counts}
    stride = samples if planes == 1 else 1
    return Layout(places, sizes_tag, offsets, counts, sizes, row, stride, changes)


def check_decoded(data: bytes, found: Directory, limit: int) -> None:
    """Refuse an image of more pixels than ``limit`` before its strips or tiles are decoded.

    Tiles reach beyond the image, so all of them together may have twice as
    many; a tile can be any size, also for an image of a single pixel. Many
    deep samples may not take more than ``limit`` pixels of ``DEEPEST`` bits.
    """
    width, height = found.value(data, WIDTH, 0), found.value(data, HEIGHT, 0)
    check_size(width, height, limit)
    across, down = found.value(data, TILE_WIDTH), found.value(data, TILE_LENGTH)
    if across and down:
        width, height = -(-width // across) * across, -(-height // down) * down
        check_size(width, height, 2 * limit)
    bits = found.values(data, BITS, [1])[0] * found.value(data, SAMPLES, 1)
    if width * height * bits > limit * DEEPEST:
        raise ResourceLimitError(f"A TIFF image of {width}x{height} pixels of {bits} bits exceeds the limit of {limit}")


def _charge_strips(pieces: Layout, work: int) -> None:
    """Charge reading the stored bytes at ``work`` each, and the bytes they decode to.

    Strips may overlap, and then have more bytes than the file.
    """
    charge_bitmap_work(sum(pieces.counts) * work + sum(pieces.sizes))


def _reversed(byte: int) -> int:
    return int(f"{byte:08b}"[::-1], 2)


REVERSED = bytes(map(_reversed, range(256)))


def normalised(data: bytes, found: Directory) -> bytes:
    """The file with tags that Pillow reads as Windows does, or ``data`` if they are so already.

    Without samples per pixel, RGB has three and CMYK four. Windows takes the
    first value of bits per sample for all samples, ignores
    planes of a single sample, and turns the bits of each byte of strips in fill
    order 2 before decoding them, except for CCITT and JPEG, which read them so
    themselves; another fill order counts as 1. Modified Huffman is read with
    zero as white, also where the file says zero is black.
    """
    bits = found.values(data, BITS, [1])
    compression = found.value(data, COMPRESSION, RAW)
    # Pillow does not read them in all types that Windows does.
    changes: dict = {
        tag: found.values(data, tag)
        for tag in (BITS, EXTRA_SAMPLES, SAMPLE_FORMAT)
        if tag in found.entries and found.entries[tag][0] != SHORT
    }
    if compression == MODIFIED_HUFFMAN and found.value(data, PHOTOMETRIC) == GREY:
        changes[PHOTOMETRIC] = [WHITE_IS_ZERO]
    samples = _samples(data, found)
    if samples != found.value(data, SAMPLES, 1):
        changes[SAMPLES] = [samples]
    if bits != [bits[0]] * samples:
        changes[BITS] = [bits[0]] * samples
    if samples == 1 and PLANAR in found.entries:
        changes[PLANAR] = None
    found_layout = layout(data, found)
    changes |= found_layout.changes
    if compression == RAW and found_layout.places == STRIP_OFFSETS and len(found_layout.offsets) == 1:
        # A single strip without compression is read whole from where it begins, whatever its size, but no tile is.
        whole = min(found_layout.sizes[0], len(data) - found_layout.offsets[0])
        if found_layout.counts != [whole]:
            changes |= {found_layout.places: found_layout.offsets, found_layout.sizes_tag: [whole]}
    fill = found.value(data, FILL_ORDER, 1)
    out = data
    if fill != 1 and not (fill == 2 and compression in CCITT):
        changes[FILL_ORDER] = None
        if fill == 2 and compression not in (OLD_JPEG, JPEG):
            _charge_strips(found_layout, 1)
            turned = bytearray(data)
            for offset, count in zip(found_layout.offsets, found_layout.counts, strict=True):
                turned[offset : offset + count] = data[offset : offset + count].translate(REVERSED)
            out = bytes(turned)
    if not changes:
        return data
    return rewritten(out, found, changes)


def _swapped(values: bytes, bits: int) -> bytes:
    size = bits // 8
    whole = len(values) // size * size
    return b"".join(values[at : at + size][::-1] for at in range(0, whole, size)) + values[whole:]


def _accumulated(values: bytes, row: int, stride: int, bits: int, order: str) -> bytes:
    """Samples of the horizontal predictor added up, in rows of ``row`` bytes."""
    if bits == 8:
        numbers: bytearray | array = bytearray(values)
    else:
        numbers = array("H", values)
        if order != ("<" if sys.byteorder == "little" else ">"):
            numbers.byteswap()
    per_row = row * 8 // bits
    numbers = undifferenced(numbers, per_row, stride, bits)
    if bits == 8:
        return bytes(numbers)
    if order != ("<" if sys.byteorder == "little" else ">"):
        numbers.byteswap()
    return numbers.tobytes()


def _float_accumulated(values: bytes, row: int, stride: int) -> bytes:
    """32-bit floating point numbers of the floating point predictor, as little-endian numbers.

    In each row the bytes are added up ``stride`` apart; they hold the bytes of
    the numbers in planes, the highest first.
    """
    out = bytearray()
    for start in range(0, len(values) - row + 1, row):
        line = bytearray(values[start : start + row])
        for at in range(stride, row):
            line[at] = line[at] + line[at - stride] & 0xFF
        count = row // 4
        out += bytes(line[(3 - byte) * count + number] for number in range(count) for byte in range(4))
    return bytes(out) + values[len(out) :]


def _old_lzw(data: bytes, size: int) -> bytes:
    """Up to ``size`` bytes of LZW of the old kind, until its end or the first damage.

    Codes are read from the lowest bit, and grow a bit when the table is full
    rather than one code early. A code beyond the next entry is damage.
    """
    out = bytearray()
    table: list[bytes] = [bytes((value,)) for value in range(256)] + [b"", b""]
    previous: bytes | None = None
    width, at, bits = 9, 0, 8 * len(data)
    while at + width <= bits and len(out) < size:
        code = int.from_bytes(data[at // 8 : at // 8 + 3], "little") >> at % 8 & (1 << width) - 1
        at += width
        if code == LZW_END:
            break
        if code == LZW_CLEAR:
            table, previous, width = table[:LZW_FIRST], None, 9
            continue
        if previous is None:
            if code > LZW_END:
                break  # A first code that is no index.
            out += table[code]
            previous = table[code]
            continue
        if code > len(table):
            break
        string = table[code] if code < len(table) else previous + previous[:1]
        table.append(previous + string[:1])
        if len(table) > (1 << width) - 1 and width < LZW_LONGEST:
            width += 1
        out += string
        previous = string
    return bytes(out[:size])


def _lzw_of_old_kind(stored: bytes) -> bool:
    return stored[:1] == b"\0" and stored[1:2] != b"" and bool(stored[1] & 1)


def predictor(data: bytes, found: Directory) -> int:
    """The predictor that the decoder undoes: only LZW and deflate have one."""
    if found.value(data, COMPRESSION, RAW) not in (LZW, DEFLATE, OLD_DEFLATE):
        return 1
    return found.value(data, PREDICTOR, 1)


def decoded(data: bytes, found: Directory, *, damaged: bool = False) -> bytes | None:
    """The file with each strip or tile as Windows' decoder leaves it, without compression; or None.

    Windows decodes each into zeros and keeps what its decoder wrote before it
    stopped. Only one that decodes in whole has its predictor undone and, in a
    big-endian file, its samples of 16 or 32 bits turned around; the others
    keep their bytes as they are, read as little-endian.

    Without ``damaged``, None unless a strip ends early, which Pillow reads
    otherwise; strips of fax codes are always decoded here. None too for
    compressions and predictors this does not decode.
    """
    compression = found.value(data, COMPRESSION, RAW)
    if compression in CCITT:
        return _fax_decoded(data, found)
    undone = predictor(data, found)
    bits = found.values(data, BITS, [1])[0]
    if compression not in (RAW, LZW, DEFLATE, OLD_DEFLATE, PACKBITS) or undone not in (1, 2, FLOATING):
        return None
    if undone == 2 and bits not in (8, 16) or undone == FLOATING and bits != 32:
        return None
    if compression == RAW and undone == 1 and damaged:
        return None  # Pillow fails on samples that it does not read; decoding would change nothing.
    pieces = layout(data, found)
    if compression == LZW and not damaged:
        return None
    _charge_strips(pieces, CODE_WORK if compression in (LZW, PACKBITS) else 1)
    strips, whole = [], []
    for offset, count, size in zip(pieces.offsets, pieces.counts, pieces.sizes, strict=True):
        part = data[offset : offset + count]
        if compression == RAW:
            out = part[:size] if len(part) >= size else b""
        elif compression == PACKBITS:
            out = _packbits(part, size)
        elif compression == LZW:
            out = _old_lzw(part, size) if _lzw_of_old_kind(part) else _lzw(part, size)
        else:
            out = inflated(part, size)[0]
        whole.append(len(out) == size)
        strips.append(out.ljust(size, b"\0"))
    if all(whole) and not damaged:
        return None
    order = found.order
    for index, strip in enumerate(strips):
        if whole[index] and undone == 2:
            strip = _accumulated(strip, pieces.row, pieces.stride, bits, order)
        elif whole[index] and undone == FLOATING:
            strip = _float_accumulated(strip, pieces.row, pieces.stride)
        # Strips that do not decode, and floating point numbers undone, are little-endian.
        if order == ">" and bits in (16, 32) and (not whole[index] or undone == FLOATING):
            strip = _swapped(strip, bits)
        strips[index] = strip
    return _with_strips(data, found, pieces, strips, {PREDICTOR: None})


def _with_strips(data: bytes, found: Directory, pieces: Layout, strips: list[bytes], changes: dict) -> bytes:
    """The file with ``strips`` in place of those of ``pieces``, without compression, and ``changes``."""
    out = bytearray(data)
    offsets = []
    for strip in strips:
        out += bytes(len(out) % 2)
        offsets.append(len(out))
        out += strip
    changes = {COMPRESSION: [RAW], pieces.places: offsets, pieces.sizes_tag: list(pieces.sizes), **changes}
    return rewritten(bytes(out), found, changes)


def fax_options(data: bytes, found: Directory) -> int:
    """The options of Group 3 or Group 4; the decoder reads each only for its own compression."""
    tag = {fax_files.GROUP_3: T4_OPTIONS, fax_files.GROUP_4: T6_OPTIONS}.get(found.value(data, COMPRESSION, RAW))
    return found.value(data, tag, 0) if tag else 0


def _fax_decoded(data: bytes, found: Directory) -> bytes:
    """The file with its strips or tiles of fax codes as Windows' decoder leaves them.

    Those in fill order 2 have the bits of each byte turned before they are
    decoded. There is no picture of samples other than a single bit, nor with
    the option of codes that are not compressed.
    """
    compression = found.value(data, COMPRESSION, RAW)
    if found.values(data, BITS, [1])[0] != 1 or found.value(data, SAMPLES, 1) != 1:
        raise UnreadableImage("Windows does not draw fax codes of samples other than a single bit")
    if fax_options(data, found) & fax_files.UNCOMPRESSED:
        raise UnreadableImage("Windows does not draw fax codes with the option of codes that are not compressed")
    pieces = layout(data, found)
    width = found.value(data, TILE_WIDTH if pieces.places == TILE_OFFSETS else WIDTH, 0)
    turned = found.value(data, FILL_ORDER, 1) == 2
    rows = [size // pieces.row for size in pieces.sizes]
    _charge_strips(pieces, FAX_CODE_WORK)
    charge_bitmap_work(sum(rows) * FAX_ROW_WORK)
    strips = []
    for offset, count, height in zip(pieces.offsets, pieces.counts, rows, strict=True):
        strip = data[offset : offset + count]
        strip = strip.translate(REVERSED) if turned else strip
        strips.append(fax_files.decoded([strip], [height], width, compression, fax_options(data, found)))
    return _with_strips(data, found, pieces, strips, {FILL_ORDER: None, T4_OPTIONS: None, T6_OPTIONS: None})


def old_jpeg(data: bytes, found: Directory) -> tuple[bytes, bool]:
    """The JPEG file of a picture in JPEG of the old kind, and whether it was rebuilt from tables in tags.

    It is where JPEGInterchangeFormat points, for its length if there is one.
    Without it, the tables in tags and the entropy-coded data of the strips
    make a baseline file.
    """
    start, size = found.value(data, JPEG_FORMAT), found.value(data, JPEG_LENGTH)
    if start is not None:
        return (data[start : start + size] if size is not None else data[start:]), False
    offsets, counts = found.values(data, STRIP_OFFSETS), found.values(data, STRIP_COUNTS)
    if not found.values(data, JPEG_Q_TABLES) or not offsets or not counts:
        raise UnreadableImage(
            "Windows does not open a TIFF image in JPEG of the old kind without JPEGInterchangeFormat"
        )
    # Windows' decoder takes the first table of each kind for the first sample and the second for the others of
    # YCbCr, and the first for all other samples. Without one of these, it draws nothing.
    samples = found.value(data, SAMPLES, 1)
    needed = 2 if samples > 1 and found.value(data, PHOTOMETRIC, YCBCR) == YCBCR else 1
    tags = (JPEG_Q_TABLES, JPEG_DC_TABLES, JPEG_AC_TABLES)
    if any(len(found.values(data, tag) or []) < needed for tag in tags):
        raise UnreadableImage("Windows does not open a TIFF image in JPEG of the old kind without the tables it uses")
    if sum(min(count, len(data)) for count in counts) > DEFAULT_LIMITS.max_bytes:
        raise ResourceLimitError("A TIFF image whose strips overlap to more bytes than a file may have")
    entropy = b"".join(data[at : at + count] for at, count in zip(offsets, counts, strict=False))
    return _jpeg_of_tables(data, found, entropy, needed), True


def _jpeg_of_tables(data: bytes, found: Directory, entropy: bytes, needed: int) -> bytes:
    """A baseline JPEG file of 8-bit samples from the tables in tags, a table of each kind for each sample.

    With fewer tables than samples, each sample takes the table Windows' decoder gives it: the first for the first
    sample, and the ``needed``th for the others.
    """
    samples = found.value(data, SAMPLES, 1)
    places = []
    for tag in (JPEG_Q_TABLES, JPEG_DC_TABLES, JPEG_AC_TABLES):
        tables = found.values(data, tag)
        places.append(tables if len(tables) >= samples else tables[:1] + tables[needed - 1 : needed] * (samples - 1))
    quantisation, dc, ac = places
    width, height = found.value(data, WIDTH, 0), found.value(data, HEIGHT, 0)
    subsampling = found.values(data, SUBSAMPLING, [])[:2] if samples == 3 else [1, 1]
    across, down = subsampling if len(subsampling) == 2 else (2, 2)
    if not (0 < width <= 0xFFFF and 0 < height <= 0xFFFF and 0 < across <= 0xF and 0 < down <= 0xF):
        raise UnreadableImage(
            "Windows does not draw JPEG of the old kind in TIFF whose sizes a JPEG header cannot hold"
        )

    def segment(marker: int, body: bytes) -> bytes:
        return bytes((0xFF, marker)) + struct.pack(">H", len(body) + 2) + body

    def huffman(kind: int, number: int, at: int) -> bytes:
        counts = data[at : at + 16]
        return bytes((kind << 4 | number,)) + counts + data[at + 16 : at + 16 + sum(counts)]

    out = b"\xff\xd8"
    out += b"".join(
        segment(0xDB, bytes((index,)) + data[at : at + 64]) for index, at in enumerate(quantisation[:samples])
    )
    frame = struct.pack(">BHHB", 8, height, width, samples)
    for index in range(samples):
        sampling = across << 4 | down if index == 0 else 0x11
        frame += bytes((index + 1, sampling, index))
    out += segment(0xC0, frame)
    for index in range(samples):
        out += segment(0xC4, huffman(0, index, dc[index]) + huffman(1, index, ac[index]))
    restart = found.value(data, JPEG_RESTART)
    if restart:
        out += segment(0xDD, struct.pack(">H", restart))
    scan = bytes((samples,)) + b"".join(bytes((index + 1, index << 4 | index)) for index in range(samples))
    return out + segment(0xDA, scan + b"\0\x3f\0") + entropy + b"\xff\xd9"


def _lzw(data: bytes, size: int) -> bytes:
    """Up to ``size`` bytes of TIFF's LZW, until its end or the first damage."""
    out = bytearray()
    table: list[bytes] = []
    previous: bytes | None = None
    width, at, bits = 9, 0, 8 * len(data)
    padded = data + bytes(2)
    while at + width <= bits and len(out) < size:
        code = int.from_bytes(padded[at // 8 : at // 8 + 3]) >> 24 - at % 8 - width & (1 << width) - 1
        at += width
        if code == LZW_CLEAR:
            table, previous, width = [bytes((value,)) for value in range(256)] + [b"", b""], None, 9
            continue
        if code == LZW_END:
            break
        if not table:
            break  # The first code is no clear code.
        if code < len(table):
            string = table[code]
        elif code == len(table) and previous is not None:
            string = previous + previous[:1]
        else:
            break  # Not yet in the table.
        if previous is not None and len(table) < 1 << LZW_LONGEST:
            table.append(previous + string[:1])
        out += string
        previous = string
        if len(table) + 1 >= 1 << width and width < LZW_LONGEST:
            width += 1  # One code early, as TIFF's LZW does.
    return bytes(out[:size])


LINEAR_LEVELS: list[int] = []


def float_levels(image: Image.Image, white_is_zero: bool = False) -> bytes:
    """8-bit levels of greys of floating point numbers, which hold linear light: Windows takes it in steps of
    1/3354, as it does for greys of 16 bits. Where zero is white, the light is 1 less the number."""
    values = array("f", image.tobytes("raw", "F"))
    if white_is_zero:
        values = array("f", (1 - value for value in values))
    levels = bytearray()
    for value in values:
        if not value > 0:  # Not a number too.
            levels.append(0)
        elif value >= 1:
            levels.append(255)
        else:
            levels.append(light_level(value, GREY_STEPS))
    return bytes(levels)


def little_endian(image: Image.Image) -> Image.Image:
    """16-bit greys in the order that the rest of the code reads them."""
    return Image.frombytes("I;16", image.size, image.tobytes("raw", "I;16B"), "raw", "I;16B")


def sample_values(image: Image.Image, bits: int) -> bytearray | array:
    """The samples of a picture read as greys: bytes of 8 or 4 bits, the latter 0 to 15, single bits as 0 or 255,
    or 16-bit numbers."""
    if bits == 1:
        return bytearray(image.convert("L").tobytes())
    if bits != 16:
        values = bytearray(image.tobytes())
        return bytearray(value // 17 for value in values) if bits == 4 else values  # Pillow repeats 4 bits.
    if image.mode == "I;16B":
        image = little_endian(image)
    values = array("H", image.tobytes("raw", "I;16"))
    if sys.byteorder == "big":
        values.byteswap()
    return values


def undifferenced(values: bytearray | array, row: int, stride: int, bits: int) -> bytearray | array:
    """Samples of the horizontal predictor added up: each after the first ``stride`` of a row of ``row`` adds the
    one ``stride`` before it."""
    mask = (1 << bits) - 1
    for start in range(0, len(values), row):
        for at in range(start + stride, start + row):
            values[at] = values[at] + values[at - stride] & mask
    return values


def levels(values: bytearray | array, bits: int, *, linear: bool = True) -> bytes:
    """8-bit levels of samples: 4 bits repeat their bits, and 16 bits go through linear light, or keep the higher
    byte without ``linear``. Single bits are 0 or 255 already."""
    if bits == 4:
        return bytes(value * 17 for value in values)
    if bits != 16:
        return bytes(values)
    if not linear:
        return bytes(value >> 8 for value in values)
    if not LINEAR_LEVELS:
        LINEAR_LEVELS.extend(map(color_level, range(1 << 16)))
    return bytes(LINEAR_LEVELS[value] for value in values)


def unknown_compression(data: bytes, found: Directory) -> tuple[int, int] | None:
    """The size of a picture whose compression Windows does not know, which it draws as zeros; or None."""
    compression = found.value(data, COMPRESSION, RAW)
    if compression in KNOWN:
        return None
    width, height = found.value(data, WIDTH, 0), found.value(data, HEIGHT, 0)
    if not (width and height):
        raise UnreadableImage("A TIFF image without pixels")
    return width, height
