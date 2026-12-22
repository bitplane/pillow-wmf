"""The bitmaps in GDI records, as GDI+ reads them."""

import struct
from dataclasses import dataclass

from ..objects import BitmapData


@dataclass(frozen=True)
class Dib:
    """A bitmap as GDI+ reads it: its header, its colour table or masks, and its bits."""

    header: bytes
    table: bytes
    bits: bytes
    usage: int

    @property
    def width(self) -> int:
        return struct.unpack_from("<i", self.header, 4)[0]

    @property
    def height(self) -> int:
        return struct.unpack_from("<i", self.header, 8)[0]

    @property
    def depth(self) -> int:
        return struct.unpack_from("<H", self.header, 14)[0]

    @property
    def packed(self) -> BitmapData:
        return BitmapData("dib", self.header + self.table + self.bits)


def table_size(depth: int, compression: int, used: int, header_size: int) -> int | None:
    """The colours or masks after a bitmap header; None if GDI+ refuses the format."""
    if compression == 3:
        if depth not in (16, 32):
            return None
        return 3 if header_size <= 40 else 0
    if compression in (0, 10):
        if depth in (1, 4, 8):
            return min(used or 1 << depth, 256)
        return 0 if depth in ((16, 24, 32) if compression == 0 else (32,)) else None
    if compression in (4, 5):
        return 0
    runs = {1: (8, 256), 11: (8, 256), 2: (4, 16), 12: (4, 16)}.get(compression)
    if runs is None or depth != runs[0]:
        return None
    return min(used, runs[1]) or runs[1]


def read_header(data: bytes, start: int) -> tuple[bytes, int, int, int] | None:
    """A bitmap header, its compression, and the sizes of its table and bits; None if GDI+ refuses it."""
    if len(data) < start + 40:
        return None
    header_size, width, height, planes, depth, compression, image_size = struct.unpack_from("<IiiHHII", data, start)
    used = struct.unpack_from("<I", data, start + 32)[0]
    count = table_size(depth, compression, used, header_size)
    if header_size < 40 or len(data) < start + header_size or width < 1 or planes != 1 or count is None:
        return None
    header = bytearray(data[start : start + header_size])
    struct.pack_into("<I", header, 32, min(used, count))
    size = (width * depth + 31) // 32 * 4 * abs(height) if compression in (0, 3, 10) else image_size
    return bytes(header), compression, count, size


def read_dib(record) -> Dib | None:
    """The bitmap that a transfer addresses, or None where GDI+ refuses it and draws nothing."""
    data = record.to_bytes()
    start, bits = record.bitmap_offset, record.bits_offset
    found = read_header(data, start) if start <= len(data) - 44 and bits <= len(data) else None
    if found is None:
        return None
    header, _, count, size = found
    table = start + len(header)
    if table + 4 * count > len(data) or size > len(data) - bits:
        return None
    return Dib(header, data[table : table + 4 * count], data[bits : bits + size] if size else data[bits:], record.usage)


def header_compression(record) -> int | None:
    """The compression in a record's bitmap header, if the header is there."""
    data, start = record.to_bytes(), record.bitmap_offset
    return struct.unpack_from("<I", data, start + 16)[0] if start >= 32 and start + 20 <= len(data) else None


def _packed(data: bytes, start: int, found: tuple[bytes, int, int, int], usage: int) -> Dib | None:
    """The bitmap at ``start`` whose table and bits follow its header; None if the data ends before they do."""
    header, compression, count, size = found
    depth = struct.unpack_from("<H", header, 14)[0]
    entry = 2 if usage == 1 and depth <= 8 and compression not in (3, 10) else 4
    table = start + len(header)
    if table + entry * count + size > len(data):
        return None
    bits = table + (entry * count + 3 & ~3)
    return Dib(header, data[table : table + entry * count], data[bits : bits + size], usage)


def read_packed_dib(record) -> Dib | None:
    """The bitmap of a pattern brush, whose table and bits follow its header."""
    data = record.to_bytes()
    start = record.bitmap_offset
    if min(start, record.bits_offset) < 32 or record.bitmap_size < 40 or start + record.bitmap_size > len(data):
        return None
    if record.bits_offset + record.bits_size > len(data):
        return None
    found = read_header(data, start)
    if found is None or len(found[0]) > record.bitmap_size or not found[3]:
        return None
    return _packed(data, start, found, record.usage)


def read_wmf_dib(data: bytes, usage: int) -> tuple[Dib | None, bool]:
    """The bitmap in a WMF record, and whether GDI gets the record instead.

    GDI+ refuses a bitmap whose table and bits the record does not hold, and
    leaves one that it does not know to GDI. It takes every bitmap of 16 or 32
    bits to have three masks, even if its header says that it has none.
    """
    found = read_header(data, 0)
    if found is None or not found[3]:
        return None, True
    header, compression, count, size = found
    if struct.unpack_from("<H", header, 14)[0] in (16, 32):
        count = 3 if len(header) <= 40 else 0
    return _packed(data, 0, (header, compression, count, size), usage), False
