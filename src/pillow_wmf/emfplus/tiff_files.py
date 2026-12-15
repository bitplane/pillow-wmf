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
  describe one, which is drawn although Windows draws something else.
- A strip of one of the simple compressions that ends early keeps the bytes
  that it has and is zeros after them; one without compression is zeros, and
  PackBits stops at a run that lacks bytes the image needs. One of deflate or
  LZW whose data is damaged keeps the bytes before the damage. LZW is damaged
  where its first code is no clear code, or a code is not yet in the table.
- Of RGB with further samples, the fourth is alpha, also where it is not
  declared, and a first extra sample of 1 declares it premultiplied. Grey takes a second sample as alpha only if it
  is declared alpha, and alpha beside indexes is ignored, as alpha of 16 bits.
- RGB of 16 bits goes through linear light, in steps of 1/8192, as GDI+'s
  pixels of 48 bits do, and greys of 16 bits as those of PNG, signed or not.
  Samples of 4 bits repeat their bits, and have no predictor.
- Greys of 32 bits are floating point numbers of linear light, also where they
  are declared integers, and 1 less the number where zero is white. There is
  no picture of several samples of 32 bits, of JPEG of other than 8 bits, of
  CMYK with extra samples, or of CIELab of other than 8 bits, whose extra
  samples are ignored.
"""

import struct
import sys
import zlib
from array import array
from dataclasses import dataclass

from PIL import Image

from ..gdi import UnsupportedOperation
from .decoders import LIGHT, LIGHT_STEPS, inflated
from .pixels import UnreadableImage

SHORT, LONG = 3, 4
FORMS = {1: "B", 2: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i"}
SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}
WIDTH, HEIGHT, BITS, COMPRESSION, PHOTOMETRIC = 256, 257, 258, 259, 262
STRIP_OFFSETS, ORIENTATION, SAMPLES, ROWS_PER_STRIP, STRIP_COUNTS = 273, 274, 277, 278, 279
TILE_WIDTH, TILE_OFFSETS, TILE_COUNTS, SAMPLE_FORMAT = 322, 324, 325, 339
FLOATING, SIGNED, FLOAT = 3, 2, 3  # The predictor of floating point numbers; sample formats.
PLANAR, PREDICTOR, EXTRA_SAMPLES, JPEG_FORMAT, JPEG_LENGTH = 284, 317, 338, 513, 514
JPEG_RESTART, JPEG_Q_TABLES, JPEG_DC_TABLES, JPEG_AC_TABLES, SUBSAMPLING = 515, 519, 520, 521, 530
# Windows draws something unexplained for these, the same each time; this is the picture the tables describe.
REBUILT_JPEG = "JPEG of the old kind in TIFF rebuilt from the tables in its tags, where Windows draws something else"
WHITE_IS_ZERO, GREY, RGB, PALETTE, SEPARATED, YCBCR, CIELAB, COLORMAP = 0, 1, 2, 3, 5, 6, 8, 320
PREMULTIPLIED, STRAIGHT = 1, 2
RAW, LZW, DEFLATE, OLD_DEFLATE, PACKBITS, OLD_JPEG, JPEG = 1, 5, 8, 32946, 32773, 6, 7
LZW_CLEAR, LZW_END, LZW_FIRST, LZW_LONGEST = 256, 257, 258, 12
# The compressions of Windows' decoder: none, CCITT, LZW, JPEG, deflate and PackBits.
KNOWN = {1, 2, 3, 4, 5, 6, 7, 8, 32773, 32946}
LINEAR_STEPS = 8192


@dataclass
class Directory:
    order: str
    entries: dict[int, tuple[int, int, bytes]]  # Tag: type, count, and the 4 bytes of the entry's value.

    def values(self, data: bytes, tag: int, default=None):
        if tag not in self.entries:
            return default
        kind, count, field = self.entries[tag]
        if kind not in FORMS or count > 1 << 16:
            return default
        size = SIZES[kind] * count
        raw = field[:size] if size <= 4 else data[struct.unpack(self.order + "I", field)[0] :][:size]
        if len(raw) < size:
            return default
        return list(struct.unpack(f"{self.order}{count}{FORMS[kind]}", raw))

    def value(self, data: bytes, tag: int, default=None):
        values = self.values(data, tag)
        return values[0] if values else default


def directory(data: bytes) -> Directory | None:
    """The first directory, or None where it cannot be read."""
    order = "<" if data[:2] == b"II" else ">"
    try:
        (start,) = struct.unpack_from(order + "I", data, 4)
        (count,) = struct.unpack_from(order + "H", data, start)
        entries = {}
        for at in range(start + 2, start + 2 + 12 * count, 12):
            tag, kind, length = struct.unpack_from(order + "HHI", data, at)
            entries.setdefault(tag, (kind, length, data[at + 8 : at + 12]))
            if len(data[at + 8 : at + 12]) < 4:
                return None
    except struct.error:
        return None
    return Directory(order, entries)


def rewritten(data: bytes, found: Directory, changes: dict, strip: bytes | None = None) -> bytes:
    """The file with a first directory of other entries and only one page.

    ``changes`` maps tags to None, to leave them out, or to a list of values of
    one number each; ``strip`` replaces the pixels with one strip of them.
    """
    order = found.order
    out = bytearray(data)
    entries = dict(found.entries)
    if strip is not None:
        changes = {**changes, STRIP_OFFSETS: [len(out)], STRIP_COUNTS: [len(strip)], COMPRESSION: [RAW]}
        changes[ROWS_PER_STRIP] = [found.value(data, HEIGHT, 1)]
        out += strip + bytes(len(strip) % 2)
    later = bytearray()
    placed = {}  # Tags whose values follow the directory, at these places among them.
    for tag, values in changes.items():
        if values is None:
            entries.pop(tag, None)
            continue
        kind = (
            LONG
            if tag in (STRIP_OFFSETS, STRIP_COUNTS, TILE_OFFSETS, TILE_COUNTS, WIDTH, HEIGHT, ROWS_PER_STRIP)
            else SHORT
        )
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


def _row_size(data: bytes, found: Directory, width: int) -> int:
    bits = found.values(data, BITS, [1])
    samples = found.value(data, SAMPLES, 1)
    return (width * bits[0] * samples + 7) // 8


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


def complete_strip(data: bytes, found: Directory) -> bytes | None:
    """One strip of a simple compression that ends early, as the bytes Windows reads; None if it does not."""
    offsets, counts = found.values(data, STRIP_OFFSETS), found.values(data, STRIP_COUNTS)
    compression = found.value(data, COMPRESSION, RAW)
    width, height = found.value(data, WIDTH, 0), found.value(data, HEIGHT, 0)
    rows = found.value(data, ROWS_PER_STRIP, height) or height
    planes = found.value(data, SAMPLES, 1) if found.value(data, PLANAR, 1) == 2 else 1
    expected = -(-height // min(rows, height or 1)) * planes
    if offsets and len(offsets) != expected and TILE_WIDTH not in found.entries:
        raise UnreadableImage("Windows does not open a TIFF image with too few or too many strips")
    if offsets and any(offset >= len(data) for offset in offsets):
        raise UnreadableImage("Windows does not open a TIFF image whose pixels lie beyond it")
    if not offsets or not counts or len(offsets) != 1 or compression not in (RAW, DEFLATE, OLD_DEFLATE, PACKBITS):
        return None
    size = _row_size(data, found, width) * height
    stored = data[offsets[0] : offsets[0] + counts[0]]
    if compression == RAW:
        return bytes(size) if len(stored) < size else None
    if compression == PACKBITS:
        decoded = _packbits(stored, size)
    else:
        inflater = zlib.decompressobj()
        try:
            decoded = inflater.decompress(stored, size)
        except zlib.error:
            return None
    return decoded.ljust(size, b"\0") if len(decoded) < size else None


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
    entropy = b"".join(data[at : at + count] for at, count in zip(offsets, counts, strict=False))
    rebuilt = _jpeg_of_tables(data, found, entropy)
    if rebuilt is None:
        raise UnsupportedOperation("TIFF images in JPEG of the old kind without a table for each sample")
    return rebuilt, True


def _jpeg_of_tables(data: bytes, found: Directory, entropy: bytes) -> bytes | None:
    """A baseline JPEG file of 8-bit samples from the tables in tags, with each table's place as its number."""
    places = [found.values(data, tag) for tag in (JPEG_Q_TABLES, JPEG_DC_TABLES, JPEG_AC_TABLES)]
    samples = found.value(data, SAMPLES, 1)
    if any(not tables or len(tables) < samples for tables in places):
        return None
    quantisation, dc, ac = places
    width, height = found.value(data, WIDTH, 0), found.value(data, HEIGHT, 0)
    across, down = (found.values(data, SUBSAMPLING) or [2, 2])[:2] if samples == 3 else (1, 1)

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


def damaged_strip(data: bytes, found: Directory) -> bytes | None:
    """The one strip of deflate or LZW whose decoder fails, as the bytes it wrote before then and zeros.

    None for others, and for samples with a predictor, which the bytes would need.
    """
    offsets, counts = found.values(data, STRIP_OFFSETS), found.values(data, STRIP_COUNTS)
    compression = found.value(data, COMPRESSION, RAW)
    if not offsets or not counts or len(offsets) != 1 or found.value(data, PREDICTOR, 1) != 1:
        return None
    size = _row_size(data, found, found.value(data, WIDTH, 0)) * found.value(data, HEIGHT, 0)
    stored = data[offsets[0] : offsets[0] + counts[0]]
    if compression in (DEFLATE, OLD_DEFLATE):
        decoded = inflated(stored, size)[0]
    elif compression == LZW and not (stored[:1] == b"\0" and stored[1:2] and stored[1] & 1):  # Not the old kind.
        decoded = _lzw(stored, size)
    else:
        return None
    return decoded.ljust(size, b"\0")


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
        if code < len(table) and code != LZW_CLEAR and code != LZW_END:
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


def linear_level(value: int) -> int:
    """The 8-bit level of a 16-bit sample of RGB, which Windows calculates through linear light."""
    index, rest = divmod(value * 0xFF01 >> 8, 1 << 16)
    light = LIGHT[index] + (LIGHT[index + 1] - LIGHT[index]) * rest / (1 << 16)
    light = int(light * LINEAR_STEPS + 0.5) / LINEAR_STEPS
    return int(255 * (12.92 * light if light <= 0.0031308 else 1.055 * light ** (1 / 2.4) - 0.055) + 0.5)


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
            light = int(value * LIGHT_STEPS + 0.5) / LIGHT_STEPS
            levels.append(
                int(255 * (12.92 * light if light <= 0.0031308 else 1.055 * light ** (1 / 2.4) - 0.055) + 0.5)
            )
    return bytes(levels)


def little_endian(image: Image.Image) -> Image.Image:
    """16-bit greys in the order that the rest of the code reads them."""
    return Image.frombytes("I;16", image.size, image.tobytes("raw", "I;16B"), "raw", "I;16B")


def sample_values(image: Image.Image, bits: int) -> bytearray | array:
    """The samples of a picture read as greys: bytes of 8 or 4 bits, the latter 0 to 15, or 16-bit numbers."""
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
    byte without ``linear``."""
    if bits == 4:
        return bytes(value * 17 for value in values)
    if bits != 16:
        return bytes(values)
    if not linear:
        return bytes(value >> 8 for value in values)
    if not LINEAR_LEVELS:
        LINEAR_LEVELS.extend(map(linear_level, range(1 << 16)))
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
