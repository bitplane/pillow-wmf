"""The device-independent bitmaps in EMF records: as playback reads them, and as a recording DC writes them."""

import math
import struct
from dataclasses import dataclass, replace

from ..binary import FormatError, ResourceLimitError
from ..bitmap import RejectedBitmap, RGBBitmap, encode_dib24, read_dib, read_pattern_dib
from ..bitmap16 import encode_bitmap16, monochrome_layout
from ..dib_rle import truncate_rle
from ..gdi import UnsupportedOperation
from ..limits import DEFAULT_MAX_BITMAP_PIXELS, largest_bitmap
from ..mapping import CONVERSION_LIMIT, IDENTITY_TRANSFORM
from ..objects import BitmapData
from ..palette import DEFAULT_COLORS
from ..transfer import accepts_dib

DIB_RGB_COLORS = 0
DIB_PAL_COLORS = 1
DIB_PAL_INDICES = 2
# Native recording marks bitmap brushes with this DWORD before their
# BitmapInfo; a DIB pattern pen carries it in place of the header size.
BRUSH_MARKER = struct.pack("<I", 0x20000000)
ANY_SIZE = 1 << 62  # For reading a header alone, whose width and height have 31 bits.
MOST_BITMAP16 = 0x7FFF  # Pixels each way.


class Fails(Exception):
    """Native playback fails the record without drawing; an object it creates is not made."""


def dib_header(width, height, depth, compression=0, image_size=0) -> bytes:
    """A BITMAPINFOHEADER that declares no colours used."""
    return struct.pack("<IiiHHIIiiII", 40, width, height, 1, depth, compression, image_size, 0, 0, 0, 0)


# Playback


def _layout(bitmap: BitmapData, usage: int):
    """The bitmap's layout, whatever its size, or None where it cannot be read."""
    try:
        return read_dib(bitmap, color_usage=usage if usage in (0, 1, 2) else 0, max_pixels=ANY_SIZE)
    except (FormatError, UnsupportedOperation):
        return None


def info_header(info: bytes, usage: int = DIB_RGB_COLORS) -> bytes:
    """A core header widened to a BITMAPINFOHEADER, as EMF playback converts it.

    StretchDIBits, the source blits and DIB pattern brushes and pens convert a core
    header, expanding an RGB table's triples to quads; SetDIBitsToDevice and
    WMF playback reject it. A table shorter than the depth needs is left for
    the reader to reject.
    """
    if len(info) < 12 or struct.unpack_from("<I", info)[0] != 12:
        return info
    width, height, planes, depth = struct.unpack_from("<HHHH", info, 4)
    table = info[12:]
    if depth <= 8:
        count = 1 << depth
        entry = 3 if usage == DIB_RGB_COLORS else 2
        if len(table) < count * entry:
            return info
        table = table[: count * entry]
        if usage == DIB_RGB_COLORS:
            table = b"".join(table[i : i + 3] + b"\0" for i in range(0, len(table), 3))
    else:
        table = b""
    return struct.pack("<IiiHHIIiiII", 40, width, height, planes, depth, 0, 0, 0, 0, 0, 0) + table


def compression_of(info: bytes) -> int:
    """The compression that a BITMAPINFOHEADER names; 0 for any other header."""
    if len(info) < 20 or struct.unpack_from("<I", info)[0] < 40:
        return 0
    return struct.unpack_from("<I", info, 16)[0]


def has_two_bits(info: bytes) -> bool:
    """Whether a header is of 2 bits per pixel, which Windows CE has and GDI fails to draw."""
    at = 10 if info[:4] == b"\x0c\0\0\0" else 14
    return info[at : at + 2] == b"\2\0"


def dib_height(info: bytes) -> int | None:
    """The DIB height from a BITMAPCOREHEADER or BITMAPINFOHEADER, if present."""
    if len(info) >= 12 and struct.unpack_from("<I", info)[0] == 12:
        return struct.unpack_from("<h", info, 6)[0]
    return struct.unpack_from("<i", info, 8)[0] if len(info) >= 12 else None


def record_dib(record, info: bytes | None = None) -> BitmapData:
    """The record's BitmapInfo and bits as one packed DIB.

    The bits sit where the header puts them for the record's colour usage
    (a DIB_PAL_COLORS table holds 16-bit entries), as native playback reads
    them from their own offset whatever the BitmapInfo block's size.
    """
    info, bits = record.bitmap_info if info is None else info, record.bits
    layout = _layout(BitmapData("dib", info + bits), record.usage)
    if layout is None:
        return BitmapData("dib", info + bits)
    return BitmapData("dib", info[: layout.offset].ljust(layout.offset, b"\0") + bits)


# A memory DC's default bitmap: 1x1, monochrome, black.
DEFAULT_MEMORY_BITMAP = BitmapData(
    "dib",
    struct.pack("<IiiHHIIiiII", 40, 1, 1, 1, 1, 0, 4, 0, 0, 0, 0) + bytes((0, 0, 0, 0, 255, 255, 255, 0, 0, 0, 0, 0)),
)
# The same for a transfer that reads no bitmap. It draws, which one that reads the default bitmap does not.
UNREAD_BITMAP = replace(DEFAULT_MEMORY_BITMAP)


@dataclass(frozen=True, eq=False)
class PlayedSource(BitmapData):
    """The source of a transfer that is played, whose call names pixels of the bitmap.

    Windows has it in a device context with a transform, from which a recording DC writes ``bitmap`` with
    the rectangle and the transform of the ``record``.
    """

    bitmap: BitmapData
    record: object

    @classmethod
    def of(cls, record, bitmap: BitmapData, drawn: BitmapData | None = None) -> "PlayedSource":
        """``drawn`` is what the call transfers, if it isn't the bitmap."""
        drawn = drawn or bitmap
        return cls(drawn.format, drawn.data, bitmap, record)

    def __eq__(self, other):
        """It stands for the bitmap that is transferred."""
        return isinstance(other, BitmapData) and (self.format, self.data) == (other.format, other.data)

    __hash__ = BitmapData.__hash__


def source_rectangle(transform, x, y, width, height) -> tuple[int, int, int, int] | None:
    """A logical source rectangle mapped through the transform of its device context.

    Scales and mirrors give a bitmap-pixel rectangle with each edge rounded half up,
    stretching the transfer; GDI refuses a rotated or sheared source DC and a
    scale of 0, so the transfer draws nothing and this returns None.
    """
    m11, m12, m21, m22, dx, dy = transform
    if transform == IDENTITY_TRANSFORM:
        return x, y, width, height
    if m12 or m21 or not (m11 and m22):
        return None
    left, top = _source_edge(m11, x, dx), _source_edge(m22, y, dy)
    right, bottom = _source_edge(m11, x + width, dx), _source_edge(m22, y + height, dy)
    return left, top, right - left, bottom - top


def _source_edge(scale, value, offset):
    """An edge mapped and rounded half up; a term GDI cannot convert to 28.4 counts as zero."""
    product, offset = (term if abs(term) * 16 < CONVERSION_LIMIT else 0.0 for term in (scale * value, offset))
    return math.floor(product + offset + 0.5)


class UnsizedLines(BitmapData):
    """Lines of a bitmap that declares none. GDI draws them, but doesn't record that."""


def source_dib(record) -> BitmapData:
    """The record's DIB with any palette-index colour table resolved.

    Playback realizes DIB_PAL_COLORS sources in a memory DC holding the
    default palette, whatever palette the metafile selected; indexes wrap.
    A compressed source cannot be selected into that DC. One without a row or
    a column makes the bitmap that the DC has at first.
    """
    if compression_of(record.bitmap_info) in (1, 2) or has_two_bits(record.bitmap_info):
        raise Fails
    info = info_header(record.bitmap_info, record.usage)
    if record.usage == DIB_RGB_COLORS:
        if len(info) >= 40 and struct.unpack_from("<I", info)[0] >= 40 and 0 in struct.unpack_from("<ii", info, 4):
            return DEFAULT_MEMORY_BITMAP
        return record_dib(record, info)
    if record.usage != DIB_PAL_COLORS:
        raise Fails  # Other colour usages cannot realize a source bitmap.
    header_size = struct.unpack_from("<I", info)[0] if len(info) >= 4 else 0
    if header_size < 40 or len(info) < header_size:
        raise Fails
    depth, used = struct.unpack_from("<H", info, 14)[0], struct.unpack_from("<I", info, 32)[0]
    if depth > 8:
        return record_dib(record, info)
    count = min(used or 1 << depth, 1 << depth)
    table = info[header_size : header_size + 2 * count]
    if len(table) < 2 * count:
        raise Fails
    names = struct.unpack(f"<{count}H", table)
    colors = b"".join(bytes((*reversed(DEFAULT_COLORS[name % len(DEFAULT_COLORS)]), 0)) for name in names)
    return BitmapData("dib", info[:header_size] + colors + record.bits)


def mask_dib(record, limit: int = DEFAULT_MAX_BITMAP_PIXELS) -> dict:
    """The mask of a MaskBlt or PlgBlt and its usage.

    Playback copies it to a monochrome bitmap. Neither draws anything where that makes none,
    or with a compressed one whose bytes are no multiple of four.
    """
    if not record.mask_size:
        return {"mask": None, "mask_usage": record.mask_usage}
    bitmap = _monochrome(record.mask_info, record.mask_bits, record.mask_usage, limit)
    if len(record.mask_bits) % 4 and struct.unpack_from("<I", record.mask_info, 16)[0] in (1, 2):
        raise Fails
    info, bits = device_pattern(monochrome_layout(bitmap))
    return {"mask": BitmapData("dib", info + bits), "mask_usage": DIB_PAL_INDICES}


def complete_dib(bitmap: BitmapData, usage: int, limit: int = DEFAULT_MAX_BITMAP_PIXELS) -> BitmapData:
    """StretchDIBits playback copies short bits into a zero-filled buffer of the full size.

    That size counts every plane, so a plane count above one also draws; a
    size past 32 bits fails. Only the zeros that decoding can read are added:
    the first plane's scan lines, or an end of line for every row of a
    compressed stream, whose last command they may also complete. A bitmap of
    more than ``limit`` pixels stays as it is, for the backend to refuse.
    """
    layout, largest = _layout(bitmap, usage), largest_bitmap(limit, len(bitmap.data))
    if layout is None or layout.complete or layout.width * layout.height > largest:
        return bitmap
    if layout.bits_size >= 2**32 - 1:
        raise Fails  # The largest 32-bit value is the size function's error.
    data, stored = bytearray(bitmap.data), len(bitmap.data) - layout.offset
    if layout.compression in (1, 2):
        size = min(layout.bits_size, stored + 2 * layout.height + 256)
        struct.pack_into("<I", data, 20, size)
    else:
        size = layout.stride * layout.height
        struct.pack_into("<H", data, 8 if layout.header_size == 12 else 12, 1)
    return BitmapData("dib", bytes(data.ljust(layout.offset + size, b"\0")))


def is_device_header(info: bytes) -> bool:
    """Whether SetDIBitsToDevice draws a bitmap of this header, which is not a core one or for no column."""
    if len(info) < 40 or struct.unpack_from("<I", info)[0] < 40 or has_two_bits(info):
        return False
    return struct.unpack_from("<i", info, 4)[0] > 0


def scan_band(record) -> tuple[BitmapData, int, int] | None:
    """The lines of a partial SetDIBitsToDevice band as a bitmap of their own, how many there are, and the DIB's line,
    counted from its start, that they end before. None if the band holds no line.

    The bitmap's top row is a bottom-up band's last line or a top-down band's
    first. A bottom-up count is limited to the lines the DIB has.
    """
    info = record.bitmap_info
    width, height, _, depth, compression = struct.unpack_from("<iiHHI", info, 4)
    rle = compression in (1, 2)
    if not (compression in (0, 3) or (rle and height > 0)):
        raise Fails  # GDI cannot realize a top-down compressed DIB.
    # A bitmap that declares no line is one of those the record has, from the top.
    top_down, lines = height <= 0, abs(height) or record.start_scan + record.scan_count
    if record.start_scan >= lines or not record.scan_count:
        return None
    count = record.scan_count if top_down else min(record.scan_count, lines - record.start_scan)
    rows = min(count, lines)
    bits = record.bits
    if rle:
        # A compressed band is the stream from its start, decoded into the
        # band's own lines.
        band = truncate_rle(bits, depth, rows)
    else:
        stride = (width * depth + 31) // 32 * 4
        if len(bits) < stride * rows:
            raise Fails
        scans = [bits[row * stride : (row + 1) * stride] for row in range(rows)]
        # Stored bottom-up, where StretchDIBits measures rows from the last line.
        band = b"".join(reversed(scans) if top_down else scans)
    # A compressed band keeps its stream's size; an uncompressed one is sized by its lines.
    size = len(band) if rle else 0
    header = info[:4] + struct.pack("<ii", width, rows) + info[12:20] + struct.pack("<I", size) + info[24:]
    kind = BitmapData if height else UnsizedLines
    return kind("dib", header + band), rows, record.start_scan + count


def _monochrome(info: bytes, bits: bytes, usage: int, limit: int) -> RGBBitmap:
    """A record's DIB in black and white, as playback copies it to the monochrome bitmap of a brush, a pen or a mask.

    The bits are at their own offset, whatever the size of the BitmapInfo.
    A core header, the marker of another pattern in place of the header size,
    a table that is cut short and a bitmap that starts with its top row make none.
    It is black if the copy fails, and has one pixel if the DIB has no row or no column.
    """
    data, faults = _repaired(info + bits)
    layout = _layout(BitmapData("dib", data), usage if usage in (0, 1) else DIB_PAL_INDICES)
    if layout is None or layout.offset > len(info) or layout.top_down:
        raise Fails
    if not accepts_dib(replace(layout, color_usage=0)):
        raise Fails
    layout = replace(layout, data=bits, offset=0)
    if not layout.complete and not faults & {"size", "planes"}:  # Such a one has no bits.
        raise Fails
    width, height = layout.width, layout.height
    if 0 in struct.unpack_from("<ii", info, 4):
        width = height = 1
    if width * height > largest_bitmap(limit, len(bits)):
        raise ResourceLimitError(f"A monochrome bitmap of {width}x{height} pixels exceeds the limit of {limit}")
    if usage > DIB_PAL_INDICES or faults:
        return RGBBitmap(width, height, bytes(3 * width * height))  # The bitmap is there, but nothing is copied.
    if usage and layout.compression in (1, 2):
        raise UnsupportedOperation("A monochrome copy of a compressed bitmap of palette indexes")
    return layout.monochrome()


def mono_pattern(record, limit: int = DEFAULT_MAX_BITMAP_PIXELS) -> BitmapData:
    """The bitmap of a CreateMonoBrush, in the native pattern storage that a WMF pattern brush uses.

    It is drawn in the text and background colours, black in the first.
    """
    bitmap = _monochrome(record.bitmap_info, record.bits, record.usage, limit)
    if max(bitmap.width, bitmap.height) > MOST_BITMAP16:
        size = f"{bitmap.width}x{bitmap.height}"
        raise ResourceLimitError(f"A pattern of {size} pixels, which may have {MOST_BITMAP16} each way")
    samples = (value & 1 for value in bitmap.pixels[::3])
    return encode_bitmap16(bitmap.width, bitmap.height, samples, pattern=True, native_pattern=True)


def mono_pen_dib(record, limit: int = DEFAULT_MAX_BITMAP_PIXELS) -> BitmapData:
    """The bitmap of a BS_PATTERN pen, whose colours come from the DC as those of a CreateMonoBrush do."""
    return encode_dib24(_monochrome(record.bitmap_info, record.bits, record.color, limit))


def pen_dib(record) -> BitmapData:
    """The pen's packed DIB; like a DIB pattern brush, it converts a core header. The colour usage is the LOGBRUSH colour."""
    info = record.bitmap_info
    if info[:4] == BRUSH_MARKER:
        info = struct.pack("<I", 40) + info[4:]
    return BitmapData("dib", info_header(info, record.color) + record.bits)


def _repaired(stored: bytes) -> tuple[bytes, set[str]]:
    """A packed DIB with a one for what its header has as zero and must not, so that its bits can be found.

    Those are the faults: a "size", a count of "planes" or channel "masks". A header too short for its
    masks counts as a fault of its size.
    """
    data, faults = bytearray(stored), set()
    if len(data) >= 16:
        header_size = struct.unpack_from("<I", data)[0]
        fields = (("<H", 4), ("<H", 6), ("<H", 8)) if header_size == 12 else (("<i", 4), ("<i", 8), ("<H", 12))
        for (form, at), fault in zip(fields, ("size", "size", "planes"), strict=True):
            if not struct.unpack_from(form, data, at)[0]:
                struct.pack_into(form, data, at, 1)
                faults.add(fault)
        if compression_of(stored) == 3:
            if 40 < header_size < 52:
                struct.pack_into("<I", data, 16, 0)
                faults.add("size")
            elif len(data) >= 52 and not all(struct.unpack_from("<3I", data, 40)):
                struct.pack_into("<3I", data, 40, 4, 2, 1)
                faults.add("masks")
    return bytes(data), faults


# Recording


def recorded_dib(bitmap: BitmapData, color_usage: int, lines: int | None = None) -> tuple[bytes, bytes, set[str]]:
    """The (BitmapInfo, bits) of a packed DIB that is recorded as given, and its faults.

    A core header is widened. The bits are as many as the header asks for, or
    ``lines`` of them. A fault is a "size" of zero or a header too short for
    its channel masks, a count of "planes" that is zero, "masks" that are, a
    compressed bitmap in top-down "order", or a "usage" that no transfer to a
    display takes. A recording DC writes such a bitmap, whether or not the call
    then draws; with anything else wrong it writes nothing, and this raises
    RejectedBitmap.
    """
    data, faults = _repaired(bitmap.data)
    layout = read_dib(replace(bitmap, data=data), color_usage=color_usage)
    if layout.compression == 6 or not layout.complete:
        raise RejectedBitmap("A DIB that no transfer takes")
    if layout.compression in (1, 2) and layout.top_down:
        faults.add("order")
    if color_usage == DIB_PAL_INDICES and layout.depth != 32:
        faults.add("usage")
    info, size = bytearray(bitmap.data[: layout.offset]), layout.bits_size
    if layout.compression not in (1, 2):
        width, height, planes = struct.unpack_from("<HHH" if layout.header_size == 12 else "<iiH", info, 4)
        size = (width * planes * layout.depth + 31) // 32 * 4 * (abs(height) if lines is None else lines)
    if layout.header_size >= 40 and 0 < layout.depth <= 8:
        colors = struct.unpack_from("<I", info, 32)[0]
        struct.pack_into("<I", info, 32, min(colors, 1 << layout.depth))
    return info_header(bytes(info), color_usage), bitmap.data[layout.offset : layout.offset + size], faults


def _rows(layout) -> list[bytes]:
    """Uncompressed DIB rows top-down, each trimmed to its samples and
    re-padded to a DWORD with zeros."""
    used = (layout.width * layout.depth + 7) // 8
    stride = ((layout.width * layout.depth + 31) // 32) * 4
    rows = []
    for row in range(layout.height):
        start = layout.offset + row * layout.stride
        data = bytearray(layout.data[start : start + used].ljust(stride, b"\0"))
        if layout.depth < 8 and layout.width * layout.depth % 8:
            data[used - 1] &= 0xFF << (8 - layout.width * layout.depth % 8) & 0xFF
        rows.append(bytes(data))
    return rows if layout.top_down else rows[::-1]


def _cut(rows, depth, left, right) -> list[bytes]:
    """The columns of packed rows from ``left`` up to ``right``, each row padded to a DWORD."""
    used, stride, end = (right - left) * depth, ((right - left) * depth + 31) // 32 * 4, right * depth
    size = (used + 7) // 8
    return [
        ((int.from_bytes(row) >> len(row) * 8 - end & (1 << used) - 1) << size * 8 - used)
        .to_bytes(size)
        .ljust(stride, b"\0")
        for row in rows
    ]


def _remap_indices(row: bytes, depth: int, width: int, remap) -> bytes:
    data = bytearray(row)
    per_byte, mask = 8 // depth, (1 << depth) - 1
    for x in range(width):
        shift = 8 - depth * (x % per_byte + 1)
        index = data[x // per_byte] >> shift & mask
        data[x // per_byte] = data[x // per_byte] & ~(mask << shift) & 0xFF | remap[index] << shift
    return bytes(data)


def transferred_part(bitmap, transform, x, y, width, height) -> tuple[int, int, int, int]:
    """The left, top, right and bottom of what a recording DC keeps of a source DC's bitmap: the
    columns and rows that a transfer reads, with one before them and two after."""
    layout = read_dib(bitmap)
    x, y, width, height = source_rectangle(transform, x, y, width, height)
    (left, right), (top, bottom) = sorted((x, x + width)), sorted((y, y + height))
    return max(0, left - 1), max(0, top - 1), min(layout.width, right + 2), min(layout.height, bottom + 2)


def device_bitmap(bitmap, part: tuple[int, int, int, int] | None = None) -> tuple[bytes, bytes]:
    """The (BitmapInfo, bits) a recording DC writes for a source DC's bitmap, or a part of it.

    GetDIBits re-encodes it bottom-up with zero padding and its image size.
    Indexed bitmaps carry a full 2^depth colour table, padded with zeros,
    and declare none used; 16- and 32-bit samples are written as
    BI_BITFIELDS with their masks (5-5-5 and 8-8-8 by default).
    """
    layout = read_dib(bitmap)
    if layout.compression not in (0, 3) or not layout.complete or layout.depth not in (1, 4, 8, 16, 24, 32):
        # The source DC holds the decoded bitmap: unwritten pixels are black.
        return device_bitmap(encode_dib24(layout.decode(gap_color=(0, 0, 0))), part)
    left, top, right, bottom = part or (0, 0, layout.width, layout.height)
    width, height = right - left, bottom - top
    rows = _rows(layout)[top:bottom]
    if width != layout.width:
        rows = _cut(rows, layout.depth, left, right)
    if layout.depth <= 8:
        count = 1 << layout.depth
        colours = list(layout.colors[:count])
        padded = colours + [(0, 0, 0)] * (count - len(colours))
        if layout.depth == 4:
            # 4-bpp sources are re-matched by colour: indices past a short
            # table read as black, and each colour takes the first nearest
            # entry of the zero-padded table. 1- and 8-bpp indices are kept.
            def nearest(colour):
                return min(
                    range(count), key=lambda i: sum((a - b) ** 2 for a, b in zip(padded[i], colour, strict=True))
                )

            remap = [nearest(padded[i] if i < len(colours) else (0, 0, 0)) for i in range(count)]
            rows = [_remap_indices(row, layout.depth, width, remap) for row in rows]
        bits = b"".join(reversed(rows))
        table = b"".join(bytes((blue, green, red, 0)) for red, green, blue in padded)
        return dib_header(width, height, layout.depth, 0, len(bits)) + table, bits
    bits = b"".join(reversed(rows))
    if layout.depth == 24:
        return dib_header(width, height, 24, 0, len(bits)), bits
    header = dib_header(width, height, layout.depth, 3, len(bits))
    return header + struct.pack("<3I", *layout.masks), bits


def mask_bitmap(bitmap, color_usage: int = DIB_PAL_INDICES) -> tuple[bytes, bytes] | None:
    """A 1-bpp mask as written: no colour table, bottom-up, DIB_PAL_INDICES. None if it is not a 1-bpp bitmap."""
    layout = read_dib(bitmap, color_usage=color_usage)
    if layout.depth != 1 or layout.compression != 0 or not layout.complete:
        return None
    bits = b"".join(reversed(_rows(layout)))
    return dib_header(layout.width, layout.height, 1, 0, len(bits)), bits


def device_pattern(layout) -> tuple[bytes, bytes]:
    """The (BitmapInfo, bits) of a pattern brush made from a monochrome or 32-bit device bitmap, given its layout."""
    depth = layout.device
    used, stride = (layout.width * depth + 7) // 8, (layout.width * depth + 31) // 32 * 4
    starts = (layout.offset + row * layout.stride for row in reversed(range(layout.height)))
    bits = b"".join(layout.data[start : start + used].ljust(stride, b"\0") for start in starts)
    if depth == 32:
        masks = struct.pack("<3I", 0xFF0000, 0x00FF00, 0x0000FF)
        return dib_header(layout.width, layout.height, 32, 3, len(bits)) + masks, bits
    return dib_header(layout.width, layout.height, depth, 0, len(bits)), bits


def _monochrome_pattern(bitmap, color_usage: int) -> bool:
    """Whether GDI keeps a DIB pattern as a monochrome bitmap: 1bpp, with RGB colours.

    Whatever its header, its BITMAPINFOHEADER is written afresh, declaring
    no colours used, with both table entries.
    """
    data = bitmap.data
    if color_usage != 0 or len(data) < 16:
        return False
    size = struct.unpack_from("<I", data)[0]
    if size != 12 and not 40 <= size <= 248:
        return False
    depth_offset = 10 if size == 12 else 14
    return data[depth_offset : depth_offset + 2] == b"\x01\x00"


def pattern_marker(bitmap, color_usage: int) -> bytes:
    """What precedes a DIB pattern's BITMAPINFO.

    A monochrome pattern whose colours are each black or white, in any
    order or both the same, has no marker; any other colours, like every
    other pattern, have one.
    """
    if _monochrome_pattern(bitmap, color_usage):
        colours = read_dib(bitmap).colors[:2]
        colours = (*colours, *((0, 0, 0),) * (2 - len(colours)))
        if set(colours) <= {(0, 0, 0), (255, 255, 255)}:
            return bytes(4)
    return BRUSH_MARKER


def packed_bitmap(bitmap, color_usage: int = 0) -> tuple[bytes, bytes]:
    """A packed DIB re-encoded as CreateDIBPatternBrushPt records it. RejectedBitmap is of one that makes no pattern.

    One with a colour table or a core header gets a new BITMAPINFOHEADER that
    declares no colours used, and a table of full length, padded with zeros.
    So does one of 16 or 32 bits without channel masks, which gets the masks.
    """
    layout = read_pattern_dib(bitmap, color_usage=color_usage)
    masks_inside = layout.compression == 3 and layout.header_size > 40
    if not layout.complete or layout.compression in (1, 2, 6) or masks_inside:
        raise RejectedBitmap("A DIB that makes no pattern")
    bits = b"".join(reversed(_rows(layout)))
    if layout.depth in (16, 32) and not layout.compression:
        header = dib_header(layout.width, layout.height, layout.depth, 3, len(bits))
        return header + struct.pack("<3I", *layout.masks), bits
    if layout.depth <= 8 or layout.header_size == 12:
        if color_usage == 0:
            table = b"".join(bytes((blue, green, red, 0)) for red, green, blue in layout.colors)
        else:
            table = struct.pack(f"<{len(layout.colors)}H", *layout.colors)
        size = (4 if color_usage == 0 else 2) << layout.depth if layout.colors else 0
        return dib_header(layout.width, layout.height, layout.depth, 0, len(bits)) + table.ljust(size, b"\0"), bits
    info = bytearray(bitmap.data[: layout.offset])
    struct.pack_into("<i", info, 8, abs(layout.height))
    struct.pack_into("<I", info, 20, len(bits))
    return bytes(info), bits
