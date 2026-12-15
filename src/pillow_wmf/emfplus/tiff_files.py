"""TIFF files as GDI+ draws them, where that is not what Pillow reads.

The first directory is read here, and rewritten where Windows takes the file
otherwise; Pillow then decodes the samples.

- Only the first page counts, and the orientation is ignored, also where it is
  not a single number.
- Without a colour space, three samples are RGB.
- A compression that Windows does not know gives a black picture.
- A strip of one of the simple compressions that ends early keeps the bytes
  that it has and is zeros after them; one without compression is zeros, and
  PackBits stops at a run that lacks bytes the image needs.
- Of RGB with further samples, the fourth is alpha, which a first extra sample
  of 1 declares premultiplied. Grey takes a second sample as alpha only if it
  is declared alpha, and alpha beside indexes is ignored, as alpha of 16 bits.
- RGB of 16 bits goes through linear light, in steps of 1/8192, as GDI+'s
  pixels of 48 bits do, and greys of 16 bits as those of PNG. Samples of 4
  bits repeat their bits.
"""

import struct
import zlib
from dataclasses import dataclass

from PIL import Image

from ..gdi import UnsupportedOperation
from .decoders import LIGHT
from .pixels import UnreadableImage

SHORT, LONG = 3, 4
FORMS = {1: "B", 2: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i"}
SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}
WIDTH, HEIGHT, BITS, COMPRESSION, PHOTOMETRIC = 256, 257, 258, 259, 262
STRIP_OFFSETS, ORIENTATION, SAMPLES, ROWS_PER_STRIP, STRIP_COUNTS = 273, 274, 277, 278, 279
TILE_WIDTH, SAMPLE_FORMAT = 322, 339
FLOATING, FLOAT = 3, 3  # The predictor of floating point numbers, and their sample format.
PLANAR, PREDICTOR, EXTRA_SAMPLES, JPEG_FORMAT, JPEG_LENGTH = 284, 317, 338, 513, 514
GREY, RGB, PALETTE = 1, 2, 3
PREMULTIPLIED, STRAIGHT = 1, 2
RAW, DEFLATE, OLD_DEFLATE, PACKBITS, OLD_JPEG = 1, 8, 32946, 32773, 6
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
        kind = LONG if tag in (STRIP_OFFSETS, STRIP_COUNTS, WIDTH, HEIGHT) else SHORT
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


def linear_level(value: int) -> int:
    """The 8-bit level of a 16-bit sample of RGB, which Windows calculates through linear light."""
    index, rest = divmod(value * 0xFF01 >> 8, 1 << 16)
    light = LIGHT[index] + (LIGHT[index + 1] - LIGHT[index]) * rest / (1 << 16)
    light = int(light * LINEAR_STEPS + 0.5) / LINEAR_STEPS
    return int(255 * (12.92 * light if light <= 0.0031308 else 1.055 * light ** (1 / 2.4) - 0.055) + 0.5)


LINEAR_LEVELS: list[int] = []


def little_endian(image: Image.Image) -> Image.Image:
    """16-bit greys in the order that the rest of the code reads them."""
    return Image.frombytes("I;16", image.size, image.tobytes("raw", "I;16B"), "raw", "I;16B")


def channels(image: Image.Image, count: int, bits: int) -> list[bytes]:
    """The samples of a picture read as greys ``count`` times as wide, as one plane of 8-bit levels each."""
    if image.mode == "I;16B":
        image = little_endian(image)
    if bits == 16:
        if not LINEAR_LEVELS:
            LINEAR_LEVELS.extend(map(linear_level, range(1 << 16)))
        values = image.tobytes("raw", "I;16")
        levels = bytes(LINEAR_LEVELS[value] for (value,) in struct.iter_unpack("<H", values))
    else:
        levels = image.tobytes()
    return [levels[channel::count] for channel in range(count)]


def undrawn_or_black(data: bytes, found: Directory) -> tuple[int, int] | None:
    """The size of a black picture for a compression that Windows does not know, or None."""
    compression = found.value(data, COMPRESSION, RAW)
    if compression in KNOWN:
        return None
    photometric = found.value(data, PHOTOMETRIC, RGB)
    if photometric not in (GREY, RGB):
        raise UnsupportedOperation(f"TIFF images of compression {compression} in colour space {photometric}")
    width, height = found.value(data, WIDTH, 0), found.value(data, HEIGHT, 0)
    if not (width and height):
        raise UnreadableImage("A TIFF image without pixels")
    return width, height
