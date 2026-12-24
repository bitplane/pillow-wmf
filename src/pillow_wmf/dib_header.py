"""The header of a device-independent bitmap, and the size of its rows. Which bitmaps can be used is up to its readers."""

from enum import IntEnum
from struct import Struct
from typing import NamedTuple

CORE_SIZE = 12  # A BITMAPCOREHEADER. Any other header starts with the fields of a BITMAPINFOHEADER.
INFO_SIZE = 40
CORE, INFO = Struct("<IHHHH"), Struct("<IiiHHIIiiII")


class Compression(IntEnum):
    """What a header names as its compression. GDI+ has other numbers for CMYK."""

    RGB = 0
    RLE8 = 1
    RLE4 = 2
    BITFIELDS = 3
    JPEG = 4
    PNG = 5
    ALPHA_BITFIELDS = 6
    CMYK = 11
    CMYK_RLE8 = 12
    CMYK_RLE4 = 13


RUNS = Compression.RLE8, Compression.RLE4


class DIBHeader(NamedTuple):
    """The fields of a header as they are stored. A BITMAPCOREHEADER ends with the depth, and the others are 0."""

    size: int
    width: int
    height: int  # Negative for a bitmap that starts with its top row.
    planes: int
    depth: int
    compression: int = Compression.RGB
    image_size: int = 0
    across: int = 0  # Pixels per metre.
    down: int = 0
    colors: int = 0  # 0 for as many as the depth has.
    important: int = 0

    @classmethod
    def read(cls, data: bytes, start: int = 0) -> "DIBHeader":
        """The header at ``start``. What the data ends before is 0, so a caller that needs all of it checks the length."""
        stored = data[start : start + INFO_SIZE].ljust(INFO_SIZE, b"\0")
        header = cls(*INFO.unpack(stored))
        return cls(*CORE.unpack_from(stored)) if header.size == CORE_SIZE else header

    def pack(self) -> bytes:
        """The stored header, up to the end of a BITMAPINFOHEADER if it is a longer one."""
        return CORE.pack(*self[:5]) if self.size == CORE_SIZE else INFO.pack(*self)


def dib_header(
    width: int, height: int, depth: int, compression: int = 0, image_size: int = 0, colors: int = 0
) -> bytes:
    """A packed BITMAPINFOHEADER."""
    return DIBHeader(INFO_SIZE, width, height, 1, depth, compression, image_size, colors=colors).pack()


def with_fields(data: bytes, **fields: int) -> bytes:
    """A packed bitmap, or the start of one, with these fields of its header replaced."""
    packed = DIBHeader.read(data)._replace(**fields).pack()
    return packed[: len(data)] + data[len(packed) :]


def row_bytes(width: int, depth: int) -> int:
    """The size of a row, which ends at a multiple of four bytes."""
    return (width * depth + 31) // 32 * 4
