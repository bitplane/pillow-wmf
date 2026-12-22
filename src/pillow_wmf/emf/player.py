"""Translate EMF records to backend calls without rasterizing or decoding text.

Playback follows PlayEnhMetaFile: the backend is put in GM_ADVANCED, and the
metafile's mapping records become one world transform that also fits the
picture frame to the target rectangle (see ``transform``). Other records
translate only where their meaning matches an existing GDI call; the rest
are reported as omissions, so a caller can tell a complete rendering from a
partial one. Comments never draw; EMF+ drawing is reported only when a file
has no GDI fallback for it.
"""

import math
import struct
from collections.abc import Callable

from ..binary import FormatError, Limits, ResourceLimitError
from ..bitmap import read_dib
from ..bitmap16 import encode_bitmap16
from ..clip import region_outlines
from ..constants import (
    ALTERNATE,
    BLACKONWHITE,
    ETO_CLIPPED,
    ETO_GLYPH_INDEX,
    ETO_OPAQUE,
    GM_ADVANCED,
    MM_TEXT,
    OPAQUE,
    R2_COPYPEN,
)
from ..dib_rle import truncate_rle
from ..gdi import GDI, Call, Handle, InvalidOperation, UnsupportedOperation
from ..geometry import coverage_spans
from ..limits import CLIP_MARGIN
from ..mapping import CONVERSION_LIMIT, Mapping
from ..mapping import fixed as to_fixed
from ..numeric import float32
from ..objects import (
    BitmapData,
    EncodedText,
    FontRequest,
    GlyphIndices,
    PaletteEntries,
    PaletteUpdate,
    RegionGeometry,
    UnicodeText,
)
from ..palette import DEFAULT_COLORS
from ..playback import DrawingError, Omissions, PlaybackError, PlaybackLimitError, SaveLevels
from ..playback import Omission as Omission
from . import bitmaps, fixed, system, text, variable
from .constants import CREATION_TYPES, CommentIdentifier, RecordType
from .file import Metafile
from .objects import region_rectangles
from .records import UnknownRecord, interpret_record, record_type
from .transform import PlaybackTransform, frame_pixels, natural_size
from .validation import accepted

STOCK_OBJECT = 0x80000000
BS_NULL = 1
BS_DIBPATTERN = 5
DIB_RGB_COLORS = 0
DIB_PAL_COLORS = 1
DIB_PAL_INDICES = 2
SRCCOPY = 0x00CC0020
GM_COMPATIBLE = 1
ETO_NO_RECT = text.ETO_NO_RECT
ETO_PDY = text.ETO_PDY
RGN_COPY = 5
CS_ENABLE = 1
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

# Records with no effect on a bitmap DC's output, established against native
# references: colour management, font linking, OpenGL and escapes.
NO_OP_RECORDS = (
    fixed.SetICMMode,
    fixed.SetColorSpace,
    fixed.DeleteColorSpace,
    fixed.ColorCorrectPalette,
    fixed.ForceUFIMapping,
    system.CreateColorSpace,
    system.CreateColorSpaceW,
    system.SetICMProfileA,
    system.SetICMProfileW,
    system.SetLinkedUFIs,
    system.GlsRecord,
    system.GlsBoundedRecord,
    system.PixelFormat,
    system.DrawEscape,
    system.ExtEscape,
    system.NamedEscape,
)


class Unsupported(Exception):
    """A record with no equivalent GDI call yet; becomes an omission."""


def _rect(record):
    return {"left": record.left, "top": record.top, "right": record.right, "bottom": record.bottom}


def _box_points(record):
    points = {"start_x": record.start_x, "start_y": record.start_y, "end_x": record.end_x, "end_y": record.end_y}
    return _rect(record) | points


def _font(record):
    font = record.font
    return {
        "font": FontRequest(
            font.height,
            font.width,
            font.escapement,
            font.orientation,
            font.weight,
            font.italic,
            font.underline,
            font.strikeout,
            font.charset,
            font.out_precision,
            font.clip_precision,
            font.quality,
            font.pitch_and_family,
            font.face,
        )
    }


def _dib(record, info: bytes | None = None) -> BitmapData:
    """The record's BitmapInfo and bits as one packed DIB.

    The bits sit where the header puts them for the record's colour usage
    (a DIB_PAL_COLORS table holds 16-bit entries), as native playback reads
    them from their own offset whatever the BitmapInfo block's size.
    """
    info, bits = record.bitmap_info if info is None else info, record.bits
    usage = getattr(record, "usage", DIB_RGB_COLORS)
    try:
        offset = read_dib(BitmapData("dib", info + bits), color_usage=usage if usage in (0, 1, 2) else 0).offset
    except (FormatError, UnsupportedOperation, ResourceLimitError):
        return BitmapData("dib", info + bits)
    return BitmapData("dib", info[:offset].ljust(offset, b"\0") + bits)


def _source_blit(record):
    if not record.bitmap_size:
        # A recorded PatBlt is a BitBlt without a source bitmap.
        # As a BitBlt, a source-less StretchBlt fills with the brush.
        return "pat_blt", {
            "x": record.x,
            "y": record.y,
            "width": record.width,
            "height": record.height,
            "rop": record.rop,
        }
    stretch = isinstance(record, bitmaps.StretchBlt)
    width, height = (record.src_width, record.src_height) if stretch else (record.width, record.height)
    source = _source_rectangle(record, record.src_x, record.src_y, width, height)
    if source is None:
        return None, None
    arguments = {
        "x": record.x,
        "y": record.y,
        "width": record.width,
        "height": record.height,
        "src_x": source[0],
        "src_y": source[1],
        "rop": record.rop,
        "source": _source_dib(record),
    }
    if stretch or source[2:] != (record.width, record.height):
        return "dib_stretch_blt", arguments | {"src_width": source[2], "src_height": source[3]}
    return "dib_bit_blt", arguments


def _source_rectangle(record, x, y, width, height):
    """A logical source rectangle mapped through the recorded source transform.

    Playback selects the bitmap into a DC with that world transform. Scales
    and mirrors give a bitmap-pixel rectangle with each edge rounded half up,
    stretching the transfer; GDI refuses a rotated or sheared source DC, so
    the record draws nothing and this returns None.
    """
    m11, m12, m21, m22, dx, dy = (getattr(record, name) for name in bitmaps.SOURCE_XFORM)
    if (m11, m12, m21, m22, dx, dy) == IDENTITY:
        return x, y, width, height
    if m12 or m21:
        return None
    left, top = _source_edge(m11, x, dx), _source_edge(m22, y, dy)
    right, bottom = _source_edge(m11, x + width, dx), _source_edge(m22, y + height, dy)
    return left, top, right - left, bottom - top


def _source_edge(scale, value, offset):
    """An edge mapped and rounded half up; a term GDI cannot convert to 28.4 counts as zero."""
    product, offset = (term if abs(term) * 16 < CONVERSION_LIMIT else 0.0 for term in (scale * value, offset))
    return math.floor(product + offset + 0.5)


def _info_header(info: bytes, usage: int = DIB_RGB_COLORS) -> bytes:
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


def _compression(info: bytes) -> int:
    if len(info) < 20 or struct.unpack_from("<I", info)[0] < 40:
        return 0
    return struct.unpack_from("<I", info, 16)[0]


def _source_dib(record) -> BitmapData:
    """The record's DIB with any palette-index colour table resolved.

    Playback realizes DIB_PAL_COLORS sources in a memory DC holding the
    default palette, whatever palette the metafile selected; indexes wrap.
    A compressed source cannot be selected into that DC.
    """
    if _compression(record.bitmap_info) in (1, 2):
        raise Fails
    if record.usage == DIB_RGB_COLORS:
        return _dib(record, _info_header(record.bitmap_info))
    if record.usage != DIB_PAL_COLORS:
        raise Fails  # Other colour usages cannot realize a source bitmap.
    info = record.bitmap_info
    header_size = struct.unpack_from("<I", info)[0] if len(info) >= 4 else 0
    core = header_size == 12
    if len(info) < header_size or not core and (header_size < 40 or len(info) < 36):
        raise Fails
    depth = struct.unpack_from("<H", info, 10 if core else 14)[0]
    used = 0 if core else struct.unpack_from("<I", info, 32)[0]
    if depth > 8:
        return _dib(record)
    count = min(used or 1 << depth, 1 << depth)
    table = info[header_size : header_size + 2 * count]
    if len(table) < 2 * count:
        raise Fails
    entry = (lambda c: bytes(reversed(c))) if core else (lambda c: bytes((*reversed(c), 0)))
    colors = b"".join(
        entry(DEFAULT_COLORS[index % len(DEFAULT_COLORS)]) for index in struct.unpack(f"<{count}H", table)
    )
    return BitmapData("dib", info[:header_size] + colors + record.bits)


def _transparent_blt(record):
    source = _source_rectangle(record, record.src_x, record.src_y, record.src_width, record.src_height)
    if source is None:
        return None, None
    return "transparent_blt", {
        "x": record.x,
        "y": record.y,
        "width": record.width,
        "height": record.height,
        **dict(zip(("src_x", "src_y", "src_width", "src_height"), source, strict=True)),
        "transparent": record.transparent,
        "source": _source_dib(record),
    }


def _gradient_fill(record):
    return "gradient_fill", {"mode": record.mode, "vertices": record.vertices, "meshes": record.shapes}


def _alpha_blend(record):
    source = _source_rectangle(record, record.src_x, record.src_y, record.src_width, record.src_height)
    if source is None:
        return None, None
    bitmap = _source_dib(record)
    height = _dib_height(record.bitmap_info)
    if not (source[2] and source[3]) and record.src_width and record.src_height and height is not None:
        # The stretch of a source the transform leaves no pixels of paints
        # nothing into the buffer it blends from, which stays black.
        constant, alpha = record.blend >> 16 & 255, record.blend >> 24
        (width,) = struct.unpack_from("<i", _info_header(record.bitmap_info), 4)
        inside = 0 <= source[0] <= width and 0 <= source[1] <= abs(height)
        if record.blend & 0x100 or not inside or (constant == 255 and not alpha):
            return None, None
        source = 0, 0, 1, 1
        bitmap = BitmapData("dib", struct.pack("<IiiHHIIiiII", 40, 1, 1, 1, 32, 0, 0, 0, 0, 0, 0) + bytes(4))
    return "alpha_blend", {
        "x": record.x,
        "y": record.y,
        "width": record.width,
        "height": record.height,
        **dict(zip(("src_x", "src_y", "src_width", "src_height"), source, strict=True)),
        "blend": record.blend,
        "source": bitmap,
    }


def _transfer_mask(record) -> BitmapData | None:
    """The mask of a MaskBlt or PlgBlt. Neither draws anything with one that starts with its top row."""
    if not record.mask_size:
        return None
    if len(record.mask_info) >= 12 and struct.unpack_from("<i", record.mask_info, 8)[0] < 0:
        raise Fails
    return BitmapData("dib", record.mask_info + record.mask_bits)


def _mask_blt(record):
    source = (record.src_x, record.src_y, record.width, record.height)
    if record.bitmap_size:
        source = _source_rectangle(record, *source)
        if source is None:
            return None, None
    # The mask covers the mapped source rectangle and stretches with it.
    sized = {} if source[2:] == (record.width, record.height) else {"src_size": source[2:]}
    mask = _transfer_mask(record)
    return "mask_blt", {
        "x": record.x,
        "y": record.y,
        "width": record.width,
        "height": record.height,
        "src_x": source[0],
        "src_y": source[1],
        "rop": record.rop,
        "source": _source_dib(record) if record.bitmap_size else None,
        "mask": mask,
        "mask_x": record.mask_x,
        "mask_y": record.mask_y,
        "mask_usage": record.mask_usage,
        **sized,
    }


def _color_adjustment(record):
    if record.size != 24:
        raise Fails
    return "set_color_adjustment", {
        "flags": record.values,
        "illuminant": record.illuminant_index,
        "red_gamma": record.red_gamma,
        "green_gamma": record.green_gamma,
        "blue_gamma": record.blue_gamma,
        "black": record.reference_black,
        "white": record.reference_white,
        "contrast": record.contrast,
        "brightness": record.brightness,
        "colorfulness": record.colorfulness,
        "tint": record.red_green_tint,
    }


def _plg_blt(record):
    if not record.bitmap_size:
        raise Fails
    rectangle = (record.src_x, record.src_y, record.src_width, record.src_height)
    source = _source_rectangle(record, *rectangle)
    if source is None:
        return None, None
    mask = _transfer_mask(record)
    return "plg_blt", {
        "points": ((record.x0, record.y0), (record.x1, record.y1), (record.x2, record.y2)),
        **dict(zip(("src_x", "src_y", "src_width", "src_height"), source, strict=True)),
        "source": _source_dib(record),
        "mask": mask,
        "mask_x": record.mask_x,
        "mask_y": record.mask_y,
        "mask_usage": record.mask_usage,
    }


def _stretch_dib(record):
    if not record.bitmap_size:
        raise Fails
    return "stretch_dib", {
        "x": record.x,
        "y": record.y,
        "width": record.width,
        "height": record.height,
        "src_x": record.src_x,
        "src_y": record.src_y,
        "src_width": record.src_width,
        "src_height": record.src_height,
        "rop": record.rop,
        "color_usage": record.usage,
        "source": _complete_dib(_dib(record, _info_header(record.bitmap_info, record.usage)), record.usage),
    }


def _complete_dib(bitmap: BitmapData, usage: int) -> BitmapData:
    """StretchDIBits playback copies short bits into a zero-filled buffer of the full size.

    That size counts every plane, so a plane count above one also draws; a
    size past 32 bits fails. Only the zeros that decoding can read are added:
    the first plane's scan lines, or an end of line for every row of a
    compressed stream, whose last command they may also complete.
    """
    try:
        layout = read_dib(bitmap, color_usage=usage if usage in (0, 1, 2) else 0)
    except (FormatError, UnsupportedOperation, ResourceLimitError):
        return bitmap
    if layout.complete:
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


def _dib_height(info: bytes) -> int | None:
    """The DIB height from a BITMAPCOREHEADER or BITMAPINFOHEADER, if present."""
    if len(info) >= 12 and struct.unpack_from("<I", info)[0] == 12:
        return struct.unpack_from("<h", info, 6)[0]
    return struct.unpack_from("<i", info, 8)[0] if len(info) >= 12 else None


def _set_dib_to_device(record):
    """Native playback scales the transfer with the playback transform.

    A record carrying every scan line plays exactly as a SRCCOPY stretch of
    the whole source rectangle. A partial band carries only its own scan
    lines; see ``_scan_band``.
    """
    if not record.bitmap_size:
        raise Fails
    height = _dib_height(record.bitmap_info)
    if record.start_scan == 0 and height is not None and record.scan_count >= abs(height):
        info = record.bitmap_info
        if _compression(info) in (1, 2):
            if height < 0:
                raise Fails  # GDI cannot realize a top-down compressed DIB.
            if not struct.unpack_from("<I", info, 20)[0]:
                # An unsized stream is sized by the record's bits.
                info = info[:20] + struct.pack("<I", len(record.bits)) + info[24:]
        return "stretch_dib", {
            "x": record.x,
            "y": record.y,
            "width": record.src_width,
            "height": record.src_height,
            "src_x": record.src_x,
            "src_y": record.src_y,
            "src_width": record.src_width,
            "src_height": record.src_height,
            "rop": SRCCOPY,
            "color_usage": record.usage,
            "source": _dib(record, info),
        }
    return _scan_band(record)


def _scan_band(record):
    """A partial scan band as a stretch of the whole source rectangle.

    The band's lines form a bitmap of their own whose top row is a bottom-up
    band's last line or a top-down band's first. The source rectangle's top
    is row ``start + count - src_y - src_height`` of that bitmap, with a
    bottom-up count limited to the lines the DIB has. The
    rectangle stretches as a whole; its rows outside the band draw nothing.
    """
    info = record.bitmap_info
    if len(info) < 40 or struct.unpack_from("<I", info)[0] < 40:
        raise Fails
    width, height, _, depth, compression = struct.unpack_from("<iiHHI", info, 4)
    rle = compression in (1, 2)
    if not (compression in (0, 3) or (rle and height > 0)) or width <= 0 or height == 0:
        raise Fails  # GDI cannot realize a top-down compressed or empty DIB.
    top_down, lines = height < 0, abs(height)
    if record.start_scan >= lines or not record.scan_count:
        return None, None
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
    offset = record.start_scan + count - record.src_y - record.src_height
    if not (-record.src_height < offset < rows):
        return None, None
    # A compressed band keeps its stream's size; an uncompressed one is sized by its lines.
    size = len(band) if rle else 0
    header = info[:4] + struct.pack("<ii", width, rows) + info[12:20] + struct.pack("<I", size) + info[24:]
    # Rows of the rectangle beyond the band have no source scan and are skipped.
    return "stretch_dib", {
        "x": record.x,
        "y": record.y,
        "width": record.src_width,
        "height": record.src_height,
        "src_x": record.src_x,
        "src_y": rows - offset - record.src_height,
        "src_width": record.src_width,
        "src_height": record.src_height,
        "rop": SRCCOPY,
        "color_usage": record.usage,
        "source": BitmapData("dib", header + band),
    }


def _mono_brush(record):
    """CreateMonoBrush is CreatePatternBrush on a monochrome bitmap.

    Its colours come from the text and background colours when drawn, so the
    DIB's own colour table is ignored. The samples become the same native
    pattern storage a WMF pattern brush uses.
    """
    info = record.bitmap_info
    if len(info) < 16 or struct.unpack_from("<I", info)[0] < 40:
        raise Fails
    width, height, _, depth = struct.unpack_from("<iiHH", info, 4)
    if depth != 1 or width <= 0 or height == 0:
        raise Fails
    stride = (width + 31) // 32 * 4
    bits = record.bits
    rows = abs(height)
    if len(bits) < stride * rows:
        raise Fails
    order = range(rows) if height < 0 else range(rows - 1, -1, -1)
    samples = [bits[y * stride + x // 8] >> (7 - x % 8) & 1 for y in order for x in range(width)]
    return "create_pattern_brush", {"bitmap": encode_bitmap16(width, rows, samples, pattern=True, native_pattern=True)}


# Native recording writes this DWORD in place of a DIB pattern pen's
# BitmapInfo size; the header is otherwise an ordinary BITMAPINFOHEADER.
PEN_DIB_MARKER = 0x20000000


def _pen_dib(record) -> BitmapData:
    """The pen's packed DIB; like a DIB pattern brush, it converts a core header. The colour usage is the LOGBRUSH colour."""
    info = record.bitmap_info
    if len(info) >= 4 and struct.unpack_from("<I", info)[0] == PEN_DIB_MARKER:
        info = struct.pack("<I", 40) + info[4:]
    return BitmapData("dib", _info_header(info, record.color) + record.bits)


def _ext_create_pen(record):
    """A pen with its LOGBRUSH; DIB pattern pens carry the record's bitmap.

    Playback creates no DIB_PAL_INDICES pattern pen, whatever its depth.
    """
    pattern = record.brush_style in (BS_DIBPATTERN, BS_DIBPATTERN + 1)
    if pattern and record.color == DIB_PAL_INDICES:
        raise Fails
    return "ext_create_pen", {
        "style": record.style,
        "width": record.width,
        "color": record.color,
        "brush_style": record.brush_style,
        "hatch": record.hatch,
        "entries": tuple(record.style_entries),
        "bitmap": _pen_dib(record) if pattern and record.bitmap_size else None,
    }


# Text records carrying a graphics mode and font transform scales.
TEXT_RECORDS = (text.ExtTextOutA, text.ExtTextOutW, text.PolyTextOutA, text.PolyTextOutW, text.SmallTextOut)


class Fails(Exception):
    """Native playback fails the record without drawing; an object it creates is not made."""


def _text_arguments(x, y, value, options, rectangle, advances):
    # Playback passes ETO_NO_RECT through; GDI ignores it.
    options &= ~ETO_NO_RECT
    return {
        "x": x,
        "y": y,
        "text": value,
        "options": options,
        "rectangle": rectangle if options & (ETO_OPAQUE | ETO_CLIPPED) else None,
        "advances": advances,
    }


def _ext_text_out(record):
    options = record.options
    advances = record.advances
    if isinstance(record, text.ExtTextOutW):
        data = record.text
        if options & ETO_GLYPH_INDEX:
            value = GlyphIndices(struct.unpack(f"<{len(data) // 2}H", data))
        else:
            value = UnicodeText.from_utf16(data)
    elif options & ETO_GLYPH_INDEX:
        # ExtTextOutA reads WORD glyph indices, as many as the record holds.
        size = len(record.to_bytes())
        count = min(record.chars, max(0, size - record.string_offset) // 2)
        data = record.record_bytes(record.string_offset, 2 * count)
        value = GlyphIndices(struct.unpack(f"<{count}H", data))
        advances = advances[: count * (2 if options & ETO_PDY else 1)]
    else:
        value = EncodedText(record.text)
    return "ext_text_out", _text_arguments(record.x, record.y, value, options, record.rectangle, advances)


# Options GDI neither interprets nor ignores fail text output; ExtTextOut
# records pass ETO_NO_RECT through without failing, but PolyTextOut entries do not.
POLY_TEXT_FAILING_OPTIONS = ~(ETO_OPAQUE | ETO_CLIPPED | 0x3C90) & 0xFFFFFFFF


def _poly_text_out(record):
    """PolyTextOut draws each entry as ExtTextOut, always with its advances."""
    calls = []
    for index, entry in enumerate(record.texts):
        if entry.options & POLY_TEXT_FAILING_OPTIONS:
            break  # GDI rejects the entry and draws none after it.
        data = record.text(index) if entry.chars else b""
        if isinstance(record, text.PolyTextOutW):
            if entry.options & ETO_GLYPH_INDEX:
                value = GlyphIndices(struct.unpack(f"<{len(data) // 2}H", data))
            else:
                value = UnicodeText.from_utf16(data)
        elif entry.options & ETO_GLYPH_INDEX:
            value = GlyphIndices(tuple(data))
        else:
            value = EncodedText(data)
        advances = record.advances(index) if entry.chars else ()
        calls.append(_text_arguments(entry.x, entry.y, value, entry.options, entry.rectangle, advances))
    return "poly_text_out", calls


def _small_text_out(record):
    """8-bit SmallTextOut characters widen to UTF-16 code units, not through a code page."""
    if record.options & text.SMALLTEXT_TYPE_ANSI:
        value = UnicodeText("".join(chr(byte) for byte in record.text))
    else:
        value = UnicodeText.from_utf16(record.text)
    options = record.options & ~(ETO_NO_RECT | text.SMALLTEXT_TYPE_ANSI)
    return "ext_text_out", _text_arguments(record.x, record.y, value, options, record.bounds, ())


def _direct(name, *fields, **renamed):
    def translate(record):
        return name, {field: getattr(record, field) for field in fields} | {
            key: getattr(record, value) for key, value in renamed.items()
        }

    return translate


TRANSLATIONS: dict[type, Callable] = {
    fixed.SetPixelV: _direct("set_pixel", "x", "y", "color"),
    fixed.SetMapperFlags: _direct("set_mapper_flags", "flags"),
    fixed.SetBkMode: _direct("set_background_mode", "mode"),
    fixed.SetPolyFillMode: _direct("set_polygon_fill_mode", "mode"),
    fixed.SetROP2: _direct("set_rop2", "mode"),
    fixed.SetStretchBltMode: _direct("set_stretch_mode", "mode"),
    fixed.SetTextAlign: _direct("set_text_alignment", "alignment"),
    fixed.SetTextColor: _direct("set_text_color", "color"),
    fixed.SetBkColor: _direct("set_background_color", "color"),
    fixed.OffsetClipRgn: _direct("offset_clip_region", "x", "y"),
    fixed.MoveToEx: _direct("move_to", "x", "y"),
    fixed.LineTo: _direct("line_to", "x", "y"),
    fixed.ExcludeClipRect: lambda r: ("exclude_clip_rect", _rect(r)),
    fixed.IntersectClipRect: lambda r: ("intersect_clip_rect", _rect(r)),
    fixed.CreatePen: _direct("create_pen", "style", "width", "color"),
    fixed.CreateBrushIndirect: _direct("create_brush", "style", "color", "hatch"),
    fixed.Ellipse: lambda r: ("ellipse", _rect(r)),
    fixed.Rectangle: lambda r: ("rectangle", _rect(r)),
    fixed.RoundRect: lambda r: (
        "round_rect",
        _rect(r) | {"ellipse_width": r.corner_width, "ellipse_height": r.corner_height},
    ),
    fixed.Arc: lambda r: ("arc", _box_points(r)),
    fixed.Chord: lambda r: ("chord", _box_points(r)),
    fixed.Pie: lambda r: ("pie", _box_points(r)),
    fixed.RealizePalette: _direct("realize_palette"),
    fixed.BeginPath: _direct("begin_path"),
    fixed.EndPath: _direct("end_path"),
    fixed.AbortPath: _direct("abort_path"),
    fixed.CloseFigure: _direct("close_figure"),
    fixed.FillPath: _direct("fill_path"),
    fixed.StrokePath: _direct("stroke_path"),
    fixed.StrokeAndFillPath: _direct("stroke_and_fill_path"),
    fixed.FlattenPath: _direct("flatten_path"),
    fixed.WidenPath: _direct("widen_path"),
    fixed.SelectClipPath: _direct("select_clip_path", "mode"),
    # Native SetArcDirection fails for other values.
    fixed.SetArcDirection: lambda r: (
        ("set_arc_direction", {"direction": r.direction}) if r.direction in (1, 2) else (None, None)
    ),
    fixed.ArcTo: lambda r: ("arc_to", _box_points(r)),
    fixed.AngleArc: lambda r: (
        "angle_arc",
        {"x": r.x, "y": r.y, "radius": r.radius, "start": r.start_angle, "sweep": r.sweep_angle},
    ),
    fixed.SetMetaRgn: _direct("set_meta_region"),
    fixed.SetBrushOrgEx: _direct("set_brush_origin", "x", "y"),
    # Native recording truncates the limit to an integer; playback reads it back.
    fixed.SetMiterLimit: lambda r: ("set_miter_limit", {"limit": float(r.limit)}),
    fixed.SetTextJustification: _direct("set_text_justification", "break_count", "break_extra"),
    variable.Polygon: _direct("polygon", "points"),
    variable.Polygon16: _direct("polygon", "points"),
    variable.Polyline: _direct("polyline", "points"),
    variable.Polyline16: _direct("polyline", "points"),
    variable.PolyPolygon: _direct("poly_polygon", polygons="figures"),
    variable.PolyBezier: _direct("poly_bezier", "points"),
    variable.PolyBezier16: _direct("poly_bezier", "points"),
    variable.PolyBezierTo: _direct("poly_bezier_to", "points"),
    variable.PolyBezierTo16: _direct("poly_bezier_to", "points"),
    variable.PolylineTo: _direct("polyline_to", "points"),
    variable.PolylineTo16: _direct("polyline_to", "points"),
    variable.PolyPolyline: _direct("poly_polyline", polylines="figures"),
    variable.PolyPolyline16: _direct("poly_polyline", polylines="figures"),
    variable.PolyDraw: _direct("poly_draw", "points", "types"),
    variable.PolyDraw16: _direct("poly_draw", "points", "types"),
    variable.PolyPolygon16: _direct("poly_polygon", polygons="figures"),
    variable.CreatePalette: lambda r: ("create_palette", {"palette": PaletteEntries(r.entries) if r.entries else None}),
    variable.ExtCreateFontIndirectW: lambda r: ("create_font", _font(r)),
    bitmaps.BitBlt: _source_blit,
    bitmaps.StretchBlt: _source_blit,
    bitmaps.StretchDIBits: _stretch_dib,
    bitmaps.SetDIBitsToDevice: _set_dib_to_device,
    bitmaps.TransparentBlt: _transparent_blt,
    bitmaps.MaskBlt: _mask_blt,
    bitmaps.PlgBlt: _plg_blt,
    fixed.SetColorAdjustment: _color_adjustment,
    bitmaps.AlphaBlend: _alpha_blend,
    variable.GradientFill: _gradient_fill,
    bitmaps.CreateMonoBrush: _mono_brush,
    bitmaps.CreateDIBPatternBrushPt: lambda r: (
        "create_dib_pattern_brush",
        # The brush reads one packed DIB from the BitmapInfo block onwards.
        {
            "style": BS_DIBPATTERN,
            "color_usage": r.usage,
            "bitmap": BitmapData("dib", _info_header(r.bitmap_info, r.usage) + r.bits),
        },
    ),
    bitmaps.ExtCreatePen: _ext_create_pen,
    text.ExtTextOutA: _ext_text_out,
    text.ExtTextOutW: _ext_text_out,
    text.PolyTextOutA: _poly_text_out,
    text.PolyTextOutW: _poly_text_out,
    text.SmallTextOut: _small_text_out,
}


# Records native playback skips when their bounds miss the clip box it reads
# before the first record.
CULLED_RECORDS = (
    bitmaps.AlphaBlend,
    bitmaps.BitBlt,
    bitmaps.MaskBlt,
    bitmaps.PlgBlt,
    bitmaps.SetDIBitsToDevice,
    bitmaps.StretchBlt,
    bitmaps.StretchDIBits,
    bitmaps.TransparentBlt,
    variable.FillRgn,
    variable.FrameRgn,
    variable.InvertRgn,
    variable.PaintRgn,
)
# The reference display's resolution in pixels per millimetre.
REFERENCE_DENSITY = (float32(1024 / 271), float32(768 / 203))
AD_COUNTERCLOCKWISE = 1
# Attributes native playback resets before the first record, after selecting
# the white brush, black pen and default palette. The device default font
# is also selected; that waits for the text work.
RESET_ATTRIBUTES = (
    ("set_background_color", {"color": 0xFFFFFF}),
    ("set_text_color", {"color": 0}),
    ("set_text_character_extra", {"extra": 0}),
    ("set_background_mode", {"mode": OPAQUE}),
    ("set_polygon_fill_mode", {"mode": ALTERNATE}),
    ("set_rop2", {"mode": R2_COPYPEN}),
    ("set_stretch_mode", {"mode": BLACKONWHITE}),
    ("set_text_alignment", {"alignment": 0}),
    ("set_mapper_flags", {"flags": 0}),
    ("set_brush_origin", {"x": 0, "y": 0}),
    ("set_miter_limit", {"limit": 10.0}),
    ("set_text_justification", {"break_count": 0, "break_extra": 0}),
    ("set_arc_direction", {"direction": AD_COUNTERCLOCKWISE}),
    ("move_to", {"x": 0, "y": 0}),
)


def record_bounds(record):
    if isinstance(record, variable.RegionRecord):
        return record.bounds
    return record.bounds_left, record.bounds_top, record.bounds_right, record.bounds_bottom


def culling_box(box, header):
    """The clip box, ordered, widened by the margin native playback allows for rounding.

    Each axis widens by one logical unit, or by one more than the whole
    number of reference-display pixels per metafile device pixel when the
    metafile's device is denser.
    """
    left, right = sorted(box[0::2])
    top, bottom = sorted(box[1::2])
    margins = []
    for axis in range(2):
        density = float32(float32(header.device[axis]) / float32(header.millimetres[axis]))
        reference = REFERENCE_DENSITY[axis]
        margins.append(int(float32(density / reference)) + 1 if reference < density else 1)
    return left - margins[0], top - margins[1], right + margins[0], bottom + margins[1]


def culled(record, box) -> bool:
    """Whether a record's non-empty bounds lie wholly outside the culling box."""
    left, top, right, bottom = record_bounds(record)
    if right < left or bottom < top:
        return False
    return right < box[0] or box[2] < left or bottom < box[1] or box[3] < top


def whole_pixels(offset) -> int:
    """The translation of ExtCreateRegion's transform, which GDI rounds before it scales it to 28.4."""
    magnitude = abs(offset)
    if not magnitude < CONVERSION_LIMIT:
        return 0
    magnitude = math.floor(magnitude + 0.5)
    return -magnitude if offset < 0 else magnitude


def fitted_rectangles(rectangles, fit):
    """Region rectangles are reference-device pixels; fit them like points, but with a whole translation."""
    scale_x, _, _, scale_y, origin_x, origin_y = fit

    def edge(value, scale, origin):
        return (to_fixed(float32(value * scale)) + 16 * whole_pixels(origin) + 8) // 16

    result = []
    for left, top, right, bottom in rectangles:
        x0, x1 = sorted((edge(left, scale_x, origin_x), edge(right, scale_x, origin_x)))
        y0, y1 = sorted((edge(top, scale_y, origin_y), edge(bottom, scale_y, origin_y)))
        result.append((x0, y0, x1, y1))
    return tuple(result)


def turned_rectangles(rectangles, fit, size):
    """Region rectangles under a fit that turns or shears: their transformed outline, filled like a polygon.

    Each corner goes to a whole pixel first.

    The result ends ``CLIP_MARGIN`` pixels beyond a surface of ``size``, or beyond the origin if there is none.
    """
    world = *fit[:4], *map(float, map(whole_pixels, fit[4:]))
    mapping = Mapping(
        mode=MM_TEXT, window_extent=(1, 1), viewport_extent=(1, 1), graphics_mode=GM_ADVANCED, world=world
    )
    contours = tuple(
        [tuple(16 * value for value in mapping.device_point(*point)) for point in loop]
        for loop in region_outlines(rectangles)
    )
    if not contours:
        return ()
    edges = []
    for axis in range(2):
        values = [point[axis] for contour in contours for point in contour]
        edges.append((max(min(values) // 16, -CLIP_MARGIN), min(max(values) // 16 + 1, size[axis] + CLIP_MARGIN)))
    (left, right), (top, bottom) = edges
    spans = coverage_spans(contours, left, top, right, bottom, fill_mode=ALTERNATE)
    return tuple((start, y, end, y + 1) for y, start, end in spans)


def record_name(kind: int) -> str:
    try:
        return RecordType(kind).name
    except ValueError:
        return f"Record type 0x{kind:X}"


def emf_plus_only(metafile) -> bool:
    """Whether the file draws with EMF+ and gives GDI no fallback for it."""
    from ..emfplus.validation import file_header

    header = file_header(metafile)
    return header is not None and not header.dual


GDICOMMENT_MULTIFORMATS = 0x40000004
ENHMETA_SIGNATURE = 0x464D4520
# Embedded metafiles can embed others; native recursion has no such cap.
MAX_EMBEDDED_DEPTH = 8


def embedded_metafile(record: variable.Comment):
    """The output rectangle and EMF bytes of a GDIC multi-format comment, or None.

    The first format with the enhanced-metafile signature is used; offsets
    count from the start of the comment data.
    """
    data = record.data
    if len(data) < 28:
        return None
    identifier, kind, *output, count = struct.unpack_from("<II4iI", data)
    if identifier != CommentIdentifier.PUBLIC or kind != GDICOMMENT_MULTIFORMATS:
        return None
    for index in range(min(count, (len(data) - 28) // 16)):
        signature, _version, size, offset = struct.unpack_from("<4I", data, 28 + 16 * index)
        if signature == ENHMETA_SIGNATURE and offset + size <= len(data):
            return tuple(output), data[offset : offset + size]
    return None


class Playback:
    """One enhanced metafile playing into a DC, with the state that lasts between its records.

    ``run`` plays it as PlayEnhMetaFile does. A player that takes the records
    itself, as EnumEnhMetaFile callers do, calls ``begin`` and then
    ``play_record`` for those it wants played.
    """

    # Distinguishes an object the backend could not create from an empty slot.
    UNAVAILABLE = object()

    def __init__(
        self,
        metafile: Metafile,
        backend: GDI,
        *,
        strict: bool = False,
        limits: Limits | None = None,
        rect: tuple[int, int, int, int] | None = None,
        comment: Callable[[int, variable.Comment], None] | None = None,
        parent: tuple[float, float, float, float, float, float] | None = None,
        depth: int = 0,
    ):
        self.limits = limits if limits is not None else Limits()
        if metafile.header.handle_count > self.limits.max_objects or len(metafile.records) > self.limits.max_records:
            raise PlaybackLimitError("Playback resource limit exceeded")
        self.metafile = metafile
        self.backend = backend
        self.strict = strict
        self.comment = comment
        self.depth = depth
        # Slot 0 refers to the metafile itself and is never an object.
        self.slots: list[object] = [None] * metafile.header.handle_count
        self.stock: dict[int, Handle] = {}
        self.omissions = Omissions(strict=strict)
        self.levels = SaveLevels()
        self.transform = PlaybackTransform(
            metafile.header, rect if rect is not None else (0, 0, *natural_size(metafile.header)), parent=parent
        )
        self.selected_palette = None  # None is the stock default palette the DC starts with.
        self.saved_palettes = []  # The palette selected at each save level.
        self.cull = None  # The culling box, once ``begin`` knows the clip.

    def invoke(self, index, kind, name, arguments):
        """Whether the call took effect, and its result or the slot value that replaces it."""
        try:
            return True, self.backend.invoke(Call.make(name, **arguments))
        except InvalidOperation:
            return False, None  # GDI fails the call, and playback continues.
        except UnsupportedOperation as error:
            self.omissions.omit(index, kind, str(error))
            return False, self.UNAVAILABLE

    def lookup(self, index, kind, object_index):
        """The backend object for a file reference; None when the lookup fails natively."""
        if object_index & STOCK_OBJECT:
            # EMF has no record to change the DC brush or pen colour, so those
            # stock objects keep their default colours.
            if object_index not in self.stock:
                ok, handle = self.invoke(index, kind, "get_stock_object", {"index": object_index & ~STOCK_OBJECT})
                if not ok:
                    return self.UNAVAILABLE
                self.stock[object_index] = handle
            return self.stock[object_index]
        if not 0 < object_index < len(self.slots) or self.slots[object_index] is None:
            return None
        return self.slots[object_index]

    def set_transform(self, index, kind):
        matrix = self.transform.device
        names = ("m11", "m12", "m21", "m22", "dx", "dy")
        self.invoke(index, kind, "set_world_transform", dict(zip(names, matrix, strict=True)))

    def edit_palette(self, index, kind, record):
        """EMF names the palette to edit; the shared calls edit the selected one."""
        target = self.lookup(index, kind, record.object_index)
        if target is None or target is self.UNAVAILABLE or target.kind != "palette":
            return  # Native palette functions fail on other objects.
        if isinstance(record, variable.SetPaletteEntries):
            name, arguments = "set_palette_entries", {"palette": PaletteUpdate(record.start, record.entries)}
        else:
            name, arguments = "resize_palette", {"count": record.count}
        previous = self.selected_palette
        if target is not previous:
            self.invoke(index, kind, "select_palette", {"handle": target})
        self.invoke(index, kind, name, arguments)
        if target is not previous:
            if previous is None:
                previous = self.lookup(index, kind, STOCK_OBJECT | 15)
            self.invoke(index, kind, "select_palette", {"handle": previous})

    def paint_region(self, index, kind, record):
        """Region painting records carry their region; the brush is a file slot."""
        try:
            geometry = RegionGeometry(region_rectangles(record.region))
        except FormatError:
            return  # GDI cannot create the region.
        arguments = {}
        if isinstance(record, (variable.FillRgn, variable.FrameRgn)):
            brush = self.lookup(index, kind, record.brush)
            if brush is None or brush is self.UNAVAILABLE:
                if brush is self.UNAVAILABLE:
                    self.omissions.omit(index, kind, "Object creation was unsupported")
                return  # A missing brush fails natively.
            arguments["brush"] = brush
        if isinstance(record, variable.FrameRgn):
            arguments |= {"width": record.width, "height": record.height}
        name = {
            variable.FillRgn: "fill_region",
            variable.FrameRgn: "frame_region",
            variable.InvertRgn: "invert_region",
            variable.PaintRgn: "paint_region",
        }[type(record)]
        ok, region = self.invoke(index, kind, "create_region", {"region": geometry})
        if ok:
            self.invoke(index, kind, name, {"region": region, **arguments})
            self.invoke(index, kind, "delete_object", {"handle": region})

    def flood_fill(self, index, kind, record):
        """A flood stays within the metafile's picture frame."""
        ok, _ = self.invoke(index, kind, "save_dc", {})
        if not ok:
            return
        names = ("m11", "m12", "m21", "m22", "dx", "dy")
        self.invoke(index, kind, "set_world_transform", dict(zip(names, self.transform.fit, strict=True)))
        left, top, right, bottom = frame_pixels(self.metafile.header)
        box = {"left": left, "top": top, "right": right + 1, "bottom": bottom + 1}
        self.invoke(index, kind, "intersect_clip_rect", box)
        self.set_transform(index, kind)
        fields = ("x", "y", "color", "mode")
        self.invoke(index, kind, "ext_flood_fill", {field: getattr(record, field) for field in fields})
        self.invoke(index, kind, "restore_dc", {"saved_dc": -1})

    def play_embedded(self, index, kind, output, data):
        if self.depth >= MAX_EMBEDDED_DEPTH:
            self.omissions.omit(index, kind, "Embedded metafiles nest too deeply")
            return
        try:
            nested = Metafile.from_bytes(data, limits=self.limits, stop_at_invalid_size=True)
        except ResourceLimitError:
            raise
        except (FormatError, PlaybackError) as error:
            self.omissions.omit(index, kind, f"Embedded metafile: {error}")
            return
        ok, saved = self.invoke(index, kind, "save_dc", {})
        if not ok:
            return
        try:
            inner = play(
                nested,
                self.backend,
                strict=self.strict,
                limits=self.limits,
                rect=output,
                comment=None,
                parent=self.transform.device,
                depth=self.depth + 1,
            )
        except (DrawingError, ResourceLimitError):
            raise
        except PlaybackError as error:
            inner = (Omission(index, kind, f"Embedded metafile: {error}"),)
        for omission in inner:
            self.omissions.omit(index, kind, f"Embedded metafile: {omission.reason}")
        self.invoke(index, kind, "restore_dc", {"saved_dc": -1})
        self.set_transform(index, kind)

    def begin(self) -> bool:
        """Prepare the DC before the first record; False when nothing is visible, and so no record plays."""
        # Attributed to the header record, which native playback starts from.
        self.invoke(-1, RecordType.HEADER, "set_graphics_mode", {"mode": GM_ADVANCED})
        self.set_transform(-1, RecordType.HEADER)
        self.invoke(-1, RecordType.HEADER, "set_meta_region", {})
        for stock_index, name in ((0, "select_object"), (7, "select_object"), (15, "select_palette")):
            handle = self.lookup(-1, RecordType.HEADER, STOCK_OBJECT | stock_index)
            if handle is not None and handle is not self.UNAVAILABLE:
                self.invoke(-1, RecordType.HEADER, name, {"handle": handle})
        for name, arguments in RESET_ATTRIBUTES:
            self.invoke(-1, RecordType.HEADER, name, arguments)
        try:
            box = self.backend.get_clip_box()
        except UnsupportedOperation:
            return True
        if box is None:
            return False  # Nothing is visible; native playback plays no records.
        self.cull = culling_box(box, self.metafile.header)
        return True

    def play_record(self, index: int, record) -> bool:
        """Play one record; False where native playback ends."""
        kind = record_type(record)
        if kind == RecordType.EOF:
            return False
        if not accepted(record, self.transform.page.mode):
            return False  # Native playback stops here; earlier drawing remains.
        if isinstance(record, UnknownRecord):
            # Native playback ignores types it does not know, and fails valid
            # records whose contents it cannot use.
            record = interpret_record(kind, record.data, self.limits)
            if record is None:
                return True
        if isinstance(record, NO_OP_RECORDS):
            return True
        if isinstance(record, system.ColorMatchToTargetW):
            return True  # Colour matching has no effect on a bitmap DC.
        if isinstance(record, variable.Comment):
            if self.comment is not None:
                self.comment(index, record)
            if index == 0 and emf_plus_only(self.metafile):
                self.omissions.omit(index, kind, 'EMF+ drawing without a GDI fallback needs playback="gdi+"')
            embedded = embedded_metafile(record)
            if embedded is not None:
                self.play_embedded(index, kind, *embedded)
            return True
        if isinstance(record, fixed.SaveDC):
            if self.levels.depth >= self.limits.max_saved_states:
                raise PlaybackLimitError(f"Record {index}: saved-state limit exceeded")
            self.levels.save()
            self.transform.save()
            self.saved_palettes.append(self.selected_palette)
            ok, result = self.invoke(index, kind, "save_dc", {})
            if ok and not self.levels.saved(result):
                raise PlaybackError(f"Record {index}: save did not return a valid saved DC identifier")
            return True
        if isinstance(record, fixed.RestoreDC):
            level = record.saved_dc
            if level >= 0:
                return True  # Native playback ignores absolute levels.
            native_saved = self.levels.restore(level)
            if native_saved is not SaveLevels.MISSING:
                self.transform.restore(level)
                palette = self.saved_palettes[level]
                del self.saved_palettes[level:]
            if native_saved is SaveLevels.MISSING:
                return True  # A failed native restore leaves the DC unchanged.
            if native_saved is None:
                self.omissions.omit(index, kind, "Saved DC was unsupported")
                return True
            ok, _ = self.invoke(index, kind, "restore_dc", {"saved_dc": self.levels.backend_level(native_saved, level)})
            if ok:
                self.levels.restored(native_saved)
                self.selected_palette = palette
            return True
        if isinstance(record, (fixed.SelectObject, fixed.SelectPalette)):
            handle = self.lookup(index, kind, record.object_index)
            if handle is None or handle is self.UNAVAILABLE:
                if handle is self.UNAVAILABLE and not record.object_index & STOCK_OBJECT:
                    self.omissions.omit(index, kind, "Object creation was unsupported")
                return True
            name = "select_palette" if isinstance(record, fixed.SelectPalette) else "select_object"
            ok, _ = self.invoke(index, kind, name, {"handle": handle})
            if ok and name == "select_palette":
                self.selected_palette = handle
            return True
        if isinstance(record, (variable.SetPaletteEntries, fixed.ResizePalette)):
            self.edit_palette(index, kind, record)
            return True
        if isinstance(record, fixed.DeleteObject):
            if record.object_index & STOCK_OBJECT or not 0 < record.object_index < len(self.slots):
                return True  # Stock objects are never deleted; bad slots fail natively.
            handle = self.slots[record.object_index]
            self.slots[record.object_index] = None
            if isinstance(handle, Handle):
                self.invoke(index, kind, "delete_object", {"handle": handle})
            return True
        if isinstance(record, PlaybackTransform.MAPPING_RECORDS):
            before = self.transform.device
            self.transform.apply(record)
            if self.transform.device != before:
                self.set_transform(index, kind)
            return True
        if isinstance(record, variable.ExtSelectClipRgn):
            if not record.region:
                if record.mode == RGN_COPY:
                    self.invoke(index, kind, "ext_select_clip_region", {"region": None, "mode": RGN_COPY})
                return True  # Native playback rejects other modes without a region.
            try:
                rectangles, fit = region_rectangles(record.region, transformed=True), self.transform.fit
                if fit[1] or fit[2]:
                    surface = getattr(self.backend, "surface", None)
                    size = (surface.width, surface.height) if surface is not None else (0, 0)
                    rectangles = turned_rectangles(rectangles, fit, size)
                else:
                    rectangles = fitted_rectangles(rectangles, fit)
                geometry = RegionGeometry(rectangles)
            except FormatError:
                return True  # GDI cannot create the region.
            # ExtSelectClipRgn copies the region, so a temporary one suffices.
            ok, region = self.invoke(index, kind, "create_region", {"region": geometry})
            if ok:
                self.invoke(index, kind, "ext_select_clip_region", {"region": region, "mode": record.mode})
                self.invoke(index, kind, "delete_object", {"handle": region})
            return True
        if self.cull is not None and isinstance(record, CULLED_RECORDS) and culled(record, self.cull):
            return True
        if isinstance(record, variable.RegionRecord):
            self.paint_region(index, kind, record)
            return True
        if isinstance(record, fixed.ExtFloodFill):
            self.flood_fill(index, kind, record)
            return True
        translate = TRANSLATIONS.get(type(record))
        creation = kind in CREATION_TYPES
        if creation and not 0 < record.object_index < len(self.slots):
            return True  # Native playback cannot store the object.
        try:
            if translate is None:
                raise Unsupported(f"{record_name(kind)} is not yet supported")
            name, arguments = translate(record)
        except ResourceLimitError:
            raise
        except (Fails, FormatError):
            # FormatError: offset-addressed data lies outside the record.
            if creation:
                self.slots[record.object_index] = None
            return True
        except Unsupported as reason:
            if creation:
                self.slots[record.object_index] = self.UNAVAILABLE
            self.omissions.omit(index, kind, str(reason))
            return True
        if name is None:
            return True  # The record fails natively without drawing.
        font_xform = isinstance(record, TEXT_RECORDS) and record.graphics_mode != GM_ADVANCED
        if font_xform:
            # Native playback sizes a GM_COMPATIBLE record's font by the
            # scales it was recorded with, then clears them.
            self.invoke(index, kind, "set_font_xform", {"x_scale": record.ex_scale, "y_scale": record.ey_scale})
        if name == "poly_text_out":
            ok, result = True, None
            for call in arguments:
                self.invoke(index, kind, "ext_text_out", call)
        else:
            ok, result = self.invoke(index, kind, name, arguments)
        if font_xform:
            self.invoke(index, kind, "set_font_xform", {"x_scale": None, "y_scale": None})
        if creation:
            if ok and not isinstance(result, Handle):
                raise PlaybackError(f"Record {index}: object creation did not return a handle")
            # Replacing an occupied slot leaves the earlier object alive, as natively.
            self.slots[record.object_index] = result
        return True

    def run(self) -> tuple[Omission, ...]:
        """Play every record; return diagnostics for unsupported work."""
        records = enumerate(self.metafile.records)
        if self.begin() and all(self.play_record(index, record) for index, record in records):
            self.stopped()
        return self.omissions.result()

    def stopped(self) -> None:
        """Report an invalid record size that ends the file early; earlier drawing remains."""
        if self.metafile.stopped_at is not None:
            message = f"Invalid record size at byte {self.metafile.stopped_at}; playback stops"
            self.omissions.omit(len(self.metafile.records), 0, message)


def play(
    metafile: Metafile,
    backend: GDI,
    *,
    strict: bool = False,
    limits: Limits | None = None,
    rect: tuple[int, int, int, int] | None = None,
    comment: Callable[[int, variable.Comment], None] | None = None,
    parent: tuple[float, float, float, float, float, float] | None = None,
    depth: int = 0,
) -> tuple[Omission, ...]:
    """Play into a supplied context; return diagnostics for unsupported work.

    The picture frame is fitted to ``rect`` in the backend's device pixels;
    the default is the frame's own size in header device pixels at the
    origin. Playback starts as natively: the clip becomes the meta region,
    stock objects and attributes are reset, and when the backend answers
    ``get_clip_box``, transfers and region painting whose record bounds miss
    the widened clip box are skipped. ``comment``
    receives every EMR_COMMENT record with its index, for a front-end that
    interprets EMF+ or other comment payloads.

    A GDIC multi-format comment carrying an enhanced metafile plays it as
    PlayEnhMetaFile would: its frame is fitted to the comment's output
    rectangle in this metafile's logical units, under the current world
    transform (``parent``), inside a saved DC.
    """
    return Playback(
        metafile,
        backend,
        strict=strict,
        limits=limits,
        rect=rect,
        comment=comment,
        parent=parent,
        depth=depth,
    ).run()
