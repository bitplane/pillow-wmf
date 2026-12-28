"""TIFF files as GDI+ draws them, where that is not what Pillow reads.

The first directory is read here, and its strips or tiles are decoded, by
Pillow where it does so faster; what their samples mean is in ``tiff_samples``.

- Only the first page counts, and the orientation is ignored.
- A compression that Windows does not know gives samples of zero: black, the
  first colour of a palette, white where zero is white, no ink in CMYK; no
  picture in other colour spaces, such as YCbCr.
- The first value of bits per sample counts for all samples, and without
  values that can be read there is one bit. RGB without samples per pixel has
  three and CMYK four. Planes of one sample are none.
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
"""

import struct
import sys
from array import array
from collections.abc import Iterator
from dataclasses import dataclass
from fractions import Fraction

from ..binary import ResourceLimitError
from ..budget import charge_bitmap_work
from ..limits import FILTERED_PIXEL_WORK
from . import fax_files
from .decoding import inflated, per_centimetre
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
FLOATING, FLOAT = 3, 3  # The predictor and the sample format of floating point numbers.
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
        JPEG_FORMAT,
        JPEG_LENGTH,
    )
)
# The types in which Windows reads the tags that matter here.
READ = {
    **dict.fromkeys((WIDTH, HEIGHT, COMPRESSION, PHOTOMETRIC, ROWS_PER_STRIP, TILE_WIDTH, TILE_LENGTH), (SHORT, LONG)),
    **dict.fromkeys((STRIP_OFFSETS, STRIP_COUNTS, TILE_OFFSETS, TILE_COUNTS), (SHORT, LONG)),
    **dict.fromkeys((SAMPLES, PLANAR, PREDICTOR, FILL_ORDER, COLORMAP, RESOLUTION_UNIT), (SHORT,)),
    **dict.fromkeys((T4_OPTIONS, T6_OPTIONS, JPEG_FORMAT, JPEG_LENGTH), (LONG,)),
    **dict.fromkeys((JPEG_Q_TABLES, JPEG_DC_TABLES, JPEG_AC_TABLES), (LONG,)),
    BITS: NUMBERS,
    SAMPLE_FORMAT: NUMBERS,
    EXTRA_SAMPLES: (BYTE, SHORT),
    ACROSS: (RATIONAL,),
    DOWN: (RATIONAL,),
    JPEG_TABLES: (UNDEFINED,),
    JPEG_RESTART: (SHORT, LONG),
    SUBSAMPLING: (SHORT, SSHORT, BYTE, SBYTE),
}
COUNTED_AS_MISSING = (SHORT, LONG, IFD)  # Of sizes of strips that are not read; in other types they end it.
# Tags that are written in 32 bits even where fewer are enough.
PLACES = {STRIP_OFFSETS, STRIP_COUNTS, TILE_OFFSETS, TILE_COUNTS, WIDTH, HEIGHT, ROWS_PER_STRIP, TILE_WIDTH}
RAW, LZW, DEFLATE, OLD_DEFLATE, PACKBITS, OLD_JPEG, JPEG = 1, 5, 8, 32946, 32773, 6, 7
LZW_CLEAR, LZW_END, LZW_FIRST, LZW_LONGEST = 256, 257, 258, 12
# The compressions of Windows' decoder: none, CCITT, LZW, JPEG, deflate and PackBits.
KNOWN = {1, 2, 3, 4, 5, 6, 7, 8, 32773, 32946}
CCITT = (2, 3, 4)
MODIFIED_HUFFMAN = 2
DEFAULT_SAMPLES = {RGB: 3, SEPARATED: 4}
REVERSED = bytes(int(f"{byte:08b}"[::-1], 2) for byte in range(256))
DEEPEST = 64  # Bits of a pixel of four samples of 16 bits.
# Of a stored byte of LZW or PackBits, and of a byte and a row of fax codes.
CODE_WORK, FAX_CODE_WORK, FAX_ROW_WORK = 30, 100, 200
STRIP_WORK = 200  # Of a strip or tile, whatever its size.
MOST_VALUES = 1 << 16  # Of a tag, unless more are asked for: strips of a row each in JPEG of the old kind.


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


def picture_size(data: bytes, found: Directory) -> tuple[int, int]:
    return found.value(data, WIDTH, 0), found.value(data, HEIGHT, 0)


def dots(data: bytes, found: Directory) -> tuple:
    """The resolution that the tags declare. Any unit but centimetres is an inch."""
    centimetres = found.value(data, RESOLUTION_UNIT) == CENTIMETRE
    return found.fraction(data, ACROSS), found.fraction(data, DOWN), per_centimetre if centimetres else float


def rewritten(data: bytes, found: Directory, changes: dict) -> bytes:
    """The file with a first directory of other entries and only one page.

    ``changes`` maps tags to None, to leave them out, or to a list of values of
    one number each.
    """
    entries = {tag: (kind, count, field) for tag, (kind, count, field) in found.entries.items() if tag not in changes}
    for tag, values in changes.items():
        if values is None:
            continue
        if max(values, default=0) > 0xFFFFFFFF:
            raise ResourceLimitError(f"A TIFF image whose tag {tag} needs more than 32 bits")
        kind = LONG if tag in PLACES or max(values, default=0) > 0xFFFF else SHORT
        entries[tag] = kind, len(values), struct.pack(f"{found.order}{len(values)}{FORMS[kind]}", *values)
    out = bytearray(data) + bytes(len(data) % 2)
    start = len(out)
    after, later = start + 2 + 12 * len(entries) + 4, b""
    out += struct.pack(found.order + "H", len(entries))
    for tag, (kind, count, field) in sorted(entries.items()):
        if len(field) > 4:
            later, field = later + field, struct.pack(found.order + "I", after + len(later))
        out += struct.pack(found.order + "HHI", tag, kind, count) + field.ljust(4, b"\0")
    out += bytes(4) + later
    struct.pack_into(found.order + "I", out, 4, start)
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

    data: bytes  # What the offsets are in.
    offsets: list[int]
    counts: list[int]
    sizes: list[int]  # Of each decoded.
    tiled: bool
    width: int
    rows: int
    columns: int  # How many are beside each other.
    in_plane: int  # How many each plane has.
    row: int  # The bytes of a row of one of them.
    stride: int  # Samples from one to the next of the same kind.

    @property
    def stored(self) -> Iterator[bytes]:
        return (self.data[at : at + size] for at, size in zip(self.offsets, self.counts, strict=True))

    def joined(self, strips: list[bytes], plane: int) -> bytes:
        """The decoded rows of a plane, each with those of all tiles that are beside each other."""
        strips = strips[plane * self.in_plane : (plane + 1) * self.in_plane]
        if self.columns == 1:
            return b"".join(strips)
        beside = (strips[first : first + self.columns] for first in range(0, len(strips), self.columns))
        rows = range(0, self.rows * self.row, self.row)
        return b"".join(tile[at : at + self.row] for tiles in beside for at in rows for tile in tiles)

    def tags(self, plane: int, width: int) -> dict:
        """Those of a file with only this plane, in which each strip or tile is ``width`` samples wide."""
        tiles = {TILE_WIDTH: [width], TILE_LENGTH: [self.rows]}, (TILE_OFFSETS, TILE_COUNTS)
        lines = {ROWS_PER_STRIP: [self.rows]}, (STRIP_OFFSETS, STRIP_COUNTS)
        (shape, places), (_, others) = (tiles, lines) if self.tiled else (lines, tiles)
        part = slice(plane * self.in_plane, (plane + 1) * self.in_plane)
        pixels = dict(zip(places, (self.offsets[part], self.counts[part]), strict=True))
        missing = dict.fromkeys((TILE_WIDTH, TILE_LENGTH, ROWS_PER_STRIP, *others))
        return missing | shape | pixels | {WIDTH: [self.columns * width]}


def sample_count(data: bytes, found: Directory) -> int:
    """Samples per pixel; none count as not declared."""
    return found.value(data, SAMPLES) or DEFAULT_SAMPLES.get(found.value(data, PHOTOMETRIC), 1)


def rows_per_strip(data: bytes, found: Directory) -> int:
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

    Tiles as wide as the image have the rows of its strips, whatever their
    length. A file may leave out how many a strip has, or give the default of
    2**32 - 1 or 0. That is all rows of the image, and then all planes are read
    from the first one's place.
    """
    width, height = picture_size(data, found)
    bits, samples = found.values(data, BITS, [1])[0], sample_count(data, found)
    compression = found.value(data, COMPRESSION, RAW)
    planes = samples if found.value(data, PLANAR, 1) == 2 else 1
    tile_width, tile_length = found.value(data, TILE_WIDTH), found.value(data, TILE_LENGTH)
    if tile_width and not tile_length:
        raise UnreadableImage("Windows does not open a TIFF image with a tile width but no tile length")
    by_strips = not tile_width or tile_width == width
    rows = rows_per_strip(data, found) if by_strips else tile_length
    across = tile_width or width
    columns = -(-width // across)
    each = columns * -(-height // rows)
    needed = each * planes
    row = (across * bits * (samples // planes) + 7) // 8
    places = TILE_OFFSETS if TILE_OFFSETS in found.entries else STRIP_OFFSETS
    sizes_tag = TILE_COUNTS if TILE_COUNTS in found.entries else STRIP_COUNTS
    if any(found.ignored.get(tag, IFD) not in COUNTED_AS_MISSING for tag in (STRIP_COUNTS, TILE_COUNTS)):
        raise UnreadableImage("Windows does not open a TIFF image whose strips' sizes are in a type it does not read")
    grey = found.value(data, PHOTOMETRIC) in (GREY, WHITE_IS_ZERO, None)
    no_alpha = bits < 4 or found.values(data, EXTRA_SAMPLES, [])[:1] == [0]
    required = needed
    if tile_width and planes > 1 and grey and no_alpha:
        # Windows counts the tiles by their own length where it takes no sample for alpha.
        # The first plane still needs all of its own.
        required = max(each, min(needed, columns * -(-height // tile_length) * planes))
    if found.count(places) < required:
        raise UnreadableImage("Windows does not open a TIFF image with fewer strips or tiles than it needs")
    if sizes_tag in found.entries and found.count(sizes_tag) < required:
        raise UnreadableImage("Windows does not open a TIFF image with fewer sizes of strips or tiles than it needs")
    charge_bitmap_work(needed * STRIP_WORK)
    offsets, counts = (found.values(data, tag, most=needed) for tag in (places, sizes_tag))
    one_place = by_strips and planes > 1 and found.value(data, ROWS_PER_STRIP) in (None, 0, 2**32 - 1)
    if one_place:
        offsets, counts = offsets[:each] * planes, counts and counts[:each] * planes
    elif len(offsets) < needed or counts and len(counts) < needed:
        # Nothing that is drawn comes from the planes without places.
        offsets = (offsets + offsets[:each] * planes)[:needed]
        counts = counts and (counts + counts[:each] * planes)[:needed]
    # Listed only now: a few bytes can declare billions of strips.
    if by_strips:
        sizes = [row * min(rows, height - rows * strip) for strip in range(each)] * planes
    else:
        sizes = [row * rows] * needed
    if compression == RAW and (counts is None or needed == 1 and not (tile_width and counts[0])):
        counts = sizes  # A single strip is read whole from where it begins, whatever its size, but no tile is.
    elif needed == 1 and not (counts and counts[0]):
        counts = [max(len(data) - offsets[0], 0)]
    elif counts is None:
        raise UnreadableImage("Windows does not open a TIFF image of compressed strips without their sizes")
    if any(offset >= len(data) for offset in offsets) or 0 in counts:
        raise UnreadableImage("Windows does not open a TIFF image whose pixels lie beyond it")
    # A file that is rewritten goes on after its end, with tags that are no pixels.
    counts = [min(count, len(data) - offset) for offset, count in zip(offsets, counts, strict=True)]
    if compression == JPEG and tile_width:
        rows = max(rows, tile_length)  # Pillow reads no JPEG file of more rows than its tile.
    if found.value(data, FILL_ORDER, 1) == 2 and compression not in (*CCITT, OLD_JPEG, JPEG):
        # The strips move to a copy of the file after its end, as they may lie over its tags.
        offsets = [len(data) + offset for offset in offsets]
        data += data.translate(REVERSED)
    return Layout(data, offsets, counts, sizes, bool(tile_width), across, rows, columns, each, row, samples // planes)


def check_decoded(size: tuple[int, int], tile: tuple[int, int] | None, bits: int, limit: int) -> None:
    """Refuse an image of more pixels than ``limit`` before its strips or tiles are decoded.

    Tiles reach beyond the image, so all of them together may have twice as
    many; a tile can be any size, also for an image of a single pixel. Only
    their pixels beyond the image are charged here. Many deep samples may not
    take more than ``limit`` pixels of ``DEEPEST`` bits.
    """
    width, height = size
    check_size(width, height, limit)
    if tile:
        across, down = tile
        width, height = -(-width // across) * across, -(-height // down) * down
        check_size(width, height, 2 * limit)
    if width * height * bits > limit * DEEPEST:
        raise ResourceLimitError(f"A TIFF image of {width}x{height} pixels of {bits} bits exceeds the limit of {limit}")
    charge_bitmap_work((width * height - size[0] * size[1]) * FILTERED_PIXEL_WORK)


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


def _float_accumulated(values: bytes, row: int, stride: int, bits: int) -> bytes:
    """Samples of the floating point predictor, as little-endian numbers.

    In each row the bytes are added up ``stride`` apart; they hold the bytes of
    the numbers in planes, the highest first.
    """
    size = bits // 8
    out = bytearray()
    for start in range(0, len(values) - row + 1, row):
        line = bytearray(values[start : start + row])
        for at in range(stride, row):
            line[at] = line[at] + line[at - stride] & 0xFF
        count = row // size
        out += bytes(line[(size - 1 - byte) * count + number] for number in range(count) for byte in range(size))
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


def strips(found: Directory, pieces: Layout, *, damaged: bool = False) -> list[bytes] | None:
    """Each strip or tile as Windows' decoder leaves it; or None where Pillow is to read them, which is faster.

    Windows decodes each into zeros and keeps what its decoder wrote before it
    stopped. Only one that decodes in whole has its predictor undone and, in a
    big-endian file, its samples of 16 or 32 bits turned around; the others
    keep their bytes as they are, read as little-endian.

    Pillow reads LZW, and undoes predictors. Where it fails, or a strip ends
    early, which it reads otherwise, that is done here too: with ``damaged``.
    """
    data, order = pieces.data, found.order
    compression, undone = found.value(data, COMPRESSION, RAW), predictor(data, found)
    bits = found.values(data, BITS, [1])[0]
    if compression in CCITT:
        return _fax_strips(found, pieces, compression)
    damaged = damaged or undone == FLOATING and bits != 32  # Pillow does not undo it for other numbers.
    if compression == LZW and not damaged:
        return None
    if compression in (LZW, PACKBITS):
        charge_bitmap_work(sum(pieces.counts) * CODE_WORK)
    out, whole = [], []
    for part, size in zip(pieces.stored, pieces.sizes, strict=True):
        if compression == RAW:
            strip = part[:size] if len(part) >= size else b""
        elif compression == PACKBITS:
            strip = _packbits(part, size)
        elif compression == LZW:
            strip = _old_lzw(part, size) if _lzw_of_old_kind(part) else _lzw(part, size)
        else:
            strip = inflated(part, size)[0]
        whole.append(len(strip) == size)
        out.append(strip.ljust(size, b"\0"))
    if all(whole) and undone != 1 and not damaged:
        return None
    for index, strip in enumerate(out):
        if whole[index] and undone == 2:
            strip = _accumulated(strip, pieces.row, pieces.stride, bits, order)
        elif whole[index] and undone == FLOATING and bits in (8, 16, 32):
            strip = _float_accumulated(strip, pieces.row, pieces.stride, bits)
        # Strips that do not decode, and floating point numbers undone, are little-endian.
        if order == ">" and bits in (16, 32) and (not whole[index] or undone == FLOATING):
            strip = _swapped(strip, bits)
        out[index] = strip
    return out


def _fax_strips(found: Directory, pieces: Layout, compression: int) -> list[bytes]:
    """Strips or tiles of fax codes as Windows' decoder leaves them.

    Those in fill order 2 have the bits of each byte turned before they are
    decoded. There is no picture of samples other than a single bit, nor with
    the option of codes that are not compressed.
    """
    data = pieces.data
    if found.values(data, BITS, [1])[0] != 1 or sample_count(data, found) != 1:
        raise UnreadableImage("Windows does not draw fax codes of samples other than a single bit")
    # The decoder reads the options of each group only for its own compression.
    tag = {fax_files.GROUP_3: T4_OPTIONS, fax_files.GROUP_4: T6_OPTIONS}.get(compression)
    options = found.value(data, tag, 0) if tag else 0
    if options & fax_files.UNCOMPRESSED:
        raise UnreadableImage("Windows does not draw fax codes with the option of codes that are not compressed")
    rows = [size // pieces.row for size in pieces.sizes]
    charge_bitmap_work(sum(pieces.counts) * FAX_CODE_WORK + sum(rows) * FAX_ROW_WORK)
    turned = found.value(data, FILL_ORDER, 1) == 2
    stored = (strip.translate(REVERSED) if turned else strip for strip in pieces.stored)
    return [
        fax_files.decoded([strip], [height], pieces.width, compression, options)
        for strip, height in zip(stored, rows, strict=True)
    ]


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


def undifferenced(values: bytes | bytearray | array, row: int, stride: int, bits: int, piece: int = 0):
    """Samples of the horizontal predictor added up: in each ``piece`` of a row of ``row``, which is the whole row
    unless given, each after the first ``stride`` adds the one ``stride`` before it."""
    values = bytearray(values) if bits == 8 else values
    mask = (1 << bits) - 1
    for start in range(0, len(values), row):
        for first in range(start, start + row, piece or row):
            for at in range(first + stride, min(first + (piece or row), start + row)):
                values[at] = values[at] + values[at - stride] & mask
    return values
