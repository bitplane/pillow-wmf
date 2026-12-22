"""EMF records as GDI+ hands them to GDI.

GDI+ plays the GDI records of a metafile into a device context of its own
(``graphics.Graphics.open_dc``). It enumerates the file with EnumEnhMetaFile
and gives most records back to GDI, but changes some, carries out others with
different calls, and drops a few. These rules are those for a bitmap, whose
device context is a memory DC.
"""

import math
import struct
from contextlib import nullcontext
from dataclasses import dataclass, fields, replace

from ..constants import BS_NULL, COLORONCOLOR, GM_ADVANCED, HALFTONE, MM_TEXT, PS_ALTERNATE, PS_INSIDEFRAME, PS_NULL
from ..emf import bitmaps, fixed, variable
from ..emf.constants import RecordType
from ..emf.player import BS_DIBPATTERN, SRCCOPY, STOCK_OBJECT, Playback
from ..emf.records import ENVELOPE_SIZE, UnknownRecord, interpret_record, record_type
from ..mapping import Mapping, _int32
from ..numeric import float32 as single
from ..objects import BitmapData, FontRequest
from ..palette import DEFAULT_COLORS
from ..text import OUT_TT_ONLY_PRECIS, STOCK_FONTS
from . import dib_scaling
from .areas import Box
from .constants import InterpolationMode

DEFAULT_PALETTE = STOCK_OBJECT | 15
SYSTEM_FONT = 13
PALETTEINDEX = 1  # The high byte of a COLORREF that names a palette entry.
PS_GEOMETRIC = 0x10000
PS_DASHDOTDOT = 4
# GDI stretches bitmaps that become larger.
MAX_SCALED_PIXELS = 0x7FFFFF
MARGIN = 8  # Pixels that GDI may take from beside the place that a bitmap has on paper.

# Records that GDI+ reads itself do nothing if they are shorter than this,
# where the same record would end the playback if GDI checked it.
MINIMUM_SIZES = {
    RecordType.BITBLT: 100,
    RecordType.CREATEBRUSHINDIRECT: 24,
    RecordType.CREATEDIBPATTERNBRUSHPT: 32,
    RecordType.CREATEPEN: 28,
    RecordType.EXTCREATEFONTINDIRECTW: 104,
    RecordType.EXTCREATEPEN: 52,
    RecordType.RECTANGLE: 24,
    RecordType.RESTOREDC: 12,
    RecordType.SELECTOBJECT: 12,
    RecordType.SETROP2: 12,
    RecordType.STRETCHBLT: 100,
    RecordType.STRETCHDIBITS: 80,
}


def uses_source(rop: int) -> bool:
    """Whether a ternary raster operation reads the source bitmap."""
    return bool((rop << 2 ^ rop) & 0xCCCC0000)


def no_operation(rop: int) -> bool:
    """Whether GDI+ drops a transfer because its raster operation keeps the destination."""
    return rop & 0xFFFF0000 == 0x00AA0000


def _round(value: float) -> int:
    """The nearest integer, or what a conversion to a 32-bit one gives out of range."""
    value = single(value + 0.5)
    return math.floor(value) if -(2**31) <= value < 2**31 else -(2**31)


def _clamp(position: int, extent: int, size: int) -> tuple[int, int]:
    """One axis of a source rectangle within the bitmap. The destination stays as it is."""
    position = min(max(position, 0), size)
    if position + extent < 0:
        extent = -position
    if position + extent > size:
        extent = size - position
    return position, extent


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


def _compression(record) -> int | None:
    """The compression in a record's bitmap header, if the header is there."""
    data, start = record.to_bytes(), record.bitmap_offset
    return struct.unpack_from("<I", data, start + 16)[0] if start >= 32 and start + 20 <= len(data) else None


def read_packed_dib(record) -> Dib | None:
    """The bitmap of a pattern brush, whose table and bits follow its header."""
    data = record.to_bytes()
    start = record.bitmap_offset
    if min(start, record.bits_offset) < 32 or record.bitmap_size < 40 or start + record.bitmap_size > len(data):
        return None
    if record.bits_offset + record.bits_size > len(data):
        return None
    found = read_header(data, start)
    if found is None or len(found[0]) > record.bitmap_size:
        return None
    header, compression, count, size = found
    depth = struct.unpack_from("<H", header, 14)[0]
    entry = 2 if record.usage == 1 and depth <= 8 and compression not in (3, 10) else 4
    table = start + len(header)
    if not size or table + entry * count + size > len(data):
        return None
    bits = table + (entry * count + 3 & ~3)
    return Dib(header, data[table : table + entry * count], data[bits : bits + size], record.usage)


class GdiRecords(Playback):
    """Plays the records that GDI+ leaves to GDI, fitting the frame onto ``rect`` under ``parent``.

    For a metafile drawn upright these are the frame itself and ``placement.frame_world``;
    for one turned or on a bitmap, GDI+'s rectangle less its last row and column.

    ``interpolation`` is the mode of the target when playback starts. GDI+
    scales bitmaps in it.
    """

    def __init__(self, *args, interpolation: int = InterpolationMode.BILINEAR, **options):
        super().__init__(*args, **options)
        self.interpolation = interpolation
        self.rect, self.parent = options["rect"], options.get("parent")
        self.true_type_stock: dict[int, object] = {}
        # GDI+ looks colours up in the selected palette, but never selects it
        # into the DC. Each slot's entries are shared, as palettes are.
        self.palettes: dict[int, list] = {}
        self.palette = list(DEFAULT_COLORS)
        self.saved = 0
        self.background, self.foreground = 0xFFFFFF, 0  # As recorded, whatever RestoreDC does.

    def begin(self) -> bool:
        m11, m12, m21, m22 = self.transform.fit[:4]
        if m11 * m22 == m12 * m21:
            return False  # GDI cannot set the transform for a picture one pixel wide, which GDI+ makes empty.
        if not super().begin():
            return False
        x, y = self.rect[:2]
        if self.parent is not None:
            x, y = self._mapped(self.parent).device_point(x, y)
        self.invoke(-1, RecordType.HEADER, "set_brush_origin", {"x": x, "y": y})
        self._select(-1, RecordType.HEADER, self._stock_font(-1, RecordType.HEADER, SYSTEM_FONT))
        return True

    def play_record(self, index: int, record) -> bool:
        kind = record_type(record)
        if isinstance(record, UnknownRecord):
            if ENVELOPE_SIZE + len(record.data) < MINIMUM_SIZES.get(kind, 0):
                return True
            record = interpret_record(kind, record.data, self.limits) or record
        handler = HANDLERS.get(type(record))
        if handler is not None:
            record = handler(self, index, record)
            if record is None:
                return True
        return super().play_record(index, record)

    # Colours

    def color(self, value: int) -> int:
        """A COLORREF as GDI+ passes it on: always RGB, palette entries looked up."""
        high = value >> 24
        if high != PALETTEINDEX:
            return value & 0xFFFFFF
        entry = value & 0xFF
        red, green, blue = self.palette[entry][:3] if entry < len(self.palette) else (0, 0, 0)
        return red | green << 8 | blue << 16

    def recolored(self, index, record):
        return replace(record, color=self.color(record.color))

    def text_color(self, index, record):
        self.foreground = record.color
        return self.recolored(index, record)

    def background_color(self, index, record):
        self.background = record.color
        return self.recolored(index, record)

    def create_palette(self, index, record):
        self.palettes[record.object_index] = [entry[:3] for entry in record.entries]
        return record

    def set_palette_entries(self, index, record):
        entries = self.palettes.get(record.object_index, [])
        for position, entry in enumerate(record.entries[: max(len(entries) - record.start, 0)], record.start):
            entries[position] = entry[:3]
        return record

    def resize_palette(self, index, record):
        """GDI refuses a size of no entries or of more than 1024, and the palette stays as it was."""
        entries = self.palettes.get(record.object_index)
        if entries and 1 <= record.count <= 1024:
            entries[:] = entries[: record.count] + [(0, 0, 0)] * (record.count - len(entries))
        return record

    def select_palette(self, index, record):
        if record.object_index == DEFAULT_PALETTE:
            self.palette = list(DEFAULT_COLORS)
        elif record.object_index in self.palettes and self.slots[record.object_index] is not None:
            self.palette = self.palettes[record.object_index]

    def delete_object(self, index, record):
        if entries := self.palettes.pop(record.object_index, None):
            entries.clear()
        return record

    def dropped(self, index, record):
        pass

    # State and objects

    def save_dc(self, index, record):
        self.saved += 1
        return record

    def restore_dc(self, index, record):
        """An absolute level restores the last one, and a level never saved the first."""
        if not self.saved:
            return None
        level = -1 if record.saved_dc >= 0 else max(record.saved_dc, -self.saved)
        self.saved += level
        return replace(record, saved_dc=level)

    def select_object(self, index, record):
        """Stock fonts give way to TrueType ones of the same description."""
        stock = record.object_index & ~STOCK_OBJECT
        if not record.object_index & STOCK_OBJECT or stock not in STOCK_FONTS:
            return record
        self._select(index, record.kind, self._stock_font(index, record.kind, stock))
        return None

    def _stock_font(self, index, kind, stock):
        if stock not in self.true_type_stock:
            values = {item.name: getattr(STOCK_FONTS[stock], item.name) for item in fields(FontRequest)}
            font = FontRequest(**values | {"out_precision": OUT_TT_ONLY_PRECIS})
            self.true_type_stock[stock] = self.invoke(index, kind, "create_font", {"font": font})[1]
        return self.true_type_stock[stock]

    def _select(self, index, kind, handle):
        if handle is not None and handle is not self.UNAVAILABLE:
            self.invoke(index, kind, "select_object", {"handle": handle})

    def create_font(self, index, record):
        return replace(record, font=replace(record.font, out_precision=OUT_TT_ONLY_PRECIS))

    def _create(self, index, record, name, arguments):
        """Fill the record's slot with the result of another call than GDI would make for it."""
        if 0 < record.object_index < len(self.slots):
            self.slots[record.object_index] = self.invoke(index, record.kind, name, arguments)[1]

    @staticmethod
    def _mapped(world) -> Mapping:
        return Mapping(
            mode=MM_TEXT, window_extent=(1, 1), viewport_extent=(1, 1), graphics_mode=GM_ADVANCED, world=world
        )

    @property
    def _mapping(self) -> Mapping:
        return self._mapped(self.transform.device)

    def cosmetic(self, width: int) -> bool:
        """Whether a pen is at most one pixel wide, measured over 128 pixels of a row.

        Any pen is, if GDI cannot map the points back: if its transform in 28.4 units has no inverse in binary32.
        """
        mapping = self._mapping
        m11, m12, m21, m22 = (single(value * 16) for value in mapping.device_world[:4])
        determinant = single(single(m11 * m22) - single(m12 * m21))
        if not (math.isfinite(determinant) and determinant):
            return True
        near, far = mapping.device_logical_point(0, 0), mapping.device_logical_point(128, 0)
        return width * 128 <= abs(far[0] - near[0])

    def create_pen(self, index, record):
        """CreatePen becomes ExtCreatePen, whose wide pens keep their dashes."""
        style, width = record.style, record.width
        if style == PS_NULL:
            return record
        if self.cosmetic(width):
            style, width = style if style in (*range(PS_DASHDOTDOT + 1), PS_ALTERNATE) else 0, 1
        else:
            style = PS_GEOMETRIC | (style if style in (*range(PS_DASHDOTDOT + 1), PS_INSIDEFRAME) else 0)
        arguments = {
            "style": style,
            "width": width,
            "color": self.color(record.color),
            "brush_style": 0,
            "hatch": 0,
            "entries": (),
            "bitmap": None,
        }
        self._create(index, record, "ext_create_pen", arguments)
        return None

    def ext_create_pen(self, index, record):
        """A pen of at most one pixel becomes a cosmetic one, which only a solid brush can draw."""
        if record.brush_style == BS_NULL or not 0 < record.object_index < len(self.slots):
            return record
        if record.brush_style in (0, 2):
            record = self.recolored(index, record)
        if self.cosmetic(_int32(record.width)):
            style = record.style & 15
            record = replace(record, style=0 if style == PS_INSIDEFRAME else style, width=1)
        return record

    def create_brush(self, index, record):
        return record if record.style == BS_NULL else self.recolored(index, record)

    def create_pattern_brush(self, index, record):
        """Palette-index colours are resolved when the brush is created, not when it is drawn."""
        if not 0 < record.object_index < len(self.slots):
            return record
        dib = read_packed_dib(record)
        if dib is None:
            return None
        resolved = self.resolve_palette(dib)
        if resolved is dib:
            return record
        arguments = {"style": BS_DIBPATTERN, "color_usage": 0, "bitmap": resolved.packed}
        self._create(index, record, "create_dib_pattern_brush", arguments)
        return None

    def resolve_palette(self, dib: Dib) -> Dib:
        """A bitmap with palette-index colours as one with RGB colours, and any other as it is."""
        if dib.usage != 1:
            return dib
        compression = struct.unpack_from("<I", dib.header, 16)[0]
        if dib.depth > 8 or compression == 3:
            return replace(dib, usage=0)
        if compression in (10, 11, 12):
            return dib
        count = table_size(dib.depth, compression, struct.unpack_from("<I", dib.header, 32)[0], len(dib.header))
        header = bytearray(dib.header)
        struct.pack_into("<I", header, 32, count)
        colors = (self.color(PALETTEINDEX << 24 | entry) for entry in struct.unpack_from(f"<{count}H", dib.table))
        table = b"".join(color.to_bytes(3, "big") + b"\0" for color in colors)
        return Dib(bytes(header), table, dib.bits, 0)

    # Drawing

    def rectangle(self, index, record):
        """A polygon of the four corners, where Rectangle would leave or add a pixel."""
        left, top, right, bottom = record.left, record.top, record.right, record.bottom
        points = ((left, top), (right, top), (right, bottom), (left, bottom))
        self.invoke(index, record.kind, "polygon", {"points": points})

    def bit_blt(self, index, record):
        """The source rectangle keeps the size of the destination, and counts rows from the DIB's first."""
        return self._transfer(index, record, self._bit_blt_source)

    def stretch_blt(self, index, record):
        return self._transfer(index, record, self._stretch_blt_source)

    def stretch_dib_bits(self, index, record):
        source = record.src_x, record.src_y, record.src_width, record.src_height
        return self._transfer(index, record, lambda record, dib: source)

    def _transfer(self, index, record, source):
        if no_operation(record.rop):
            return None
        if not record.bits_size or not record.bitmap_size or not uses_source(record.rop):
            if record.bitmap_size >= 20 and _compression(record) == dib_scaling.BI_RLE8 and uses_source(record.rop):
                return None  # Runs without any draw nothing.
            return record
        dib = read_dib(record)
        if dib is not None and dib.usage <= 1:
            self._draw_dib(index, record, dib, source(record, dib))
        return None

    @staticmethod
    def _source_points(record, *points):
        """Source points under the transform that the source DC had, unrounded."""
        m11, m12, m21, m22, dx, dy = (getattr(record, name) for name in bitmaps.SOURCE_XFORM)
        if (m11, m12, m21, m22, dx, dy) == (1, 0, 0, 1, 0, 0):
            return points
        return tuple((single(x * m11 + y * m21 + dx), single(x * m12 + y * m22 + dy)) for x, y in points)

    def _bit_blt_source(self, record, dib):
        ((x, y),) = self._source_points(record, (record.src_x, record.src_y))
        return _round(x), _round(y), record.width, record.height

    def _stretch_blt_source(self, record, dib):
        """Rows count from the top here, unlike in BitBlt, and so are turned for a bottom-up bitmap."""
        corner = record.src_x + record.src_width, record.src_y + record.src_height
        (x, y), (right, bottom) = self._source_points(record, (record.src_x, record.src_y), corner)
        width, height = right - x, bottom - y
        if dib.height > 0 and height < dib.height:
            y = dib.height - height - y
        return _round(x), _round(y), _round(width), _round(height)

    def _device_points(self, *points) -> list[tuple[int, int]]:
        return [self._mapping.device_point(*point) for point in points]

    def _device_extent(self, record) -> tuple[int, int] | None:
        """The lengths of a transfer's top and left edge, in whole pixels; None if GDI cannot map them."""
        width, height = abs(record.width), abs(record.height)
        corners = (record.x, record.y), (record.x + width, record.y), (record.x, record.y + height)
        try:
            origin, *ends = self._device_points(*corners)
        except (ArithmeticError, ValueError):
            return None
        return tuple(_round(single(math.dist(origin, end))) for end in ends)

    def _shown(self, record, size) -> Box | None:
        """Which pixels of a bitmap in its final size can show, with a margin; None if that is not known.

        The bitmap's own pixels are those of the destination but for GDI's rounding.
        """
        surface = getattr(self.backend, "surface", None)
        x, y = record.x, record.y
        corners = (x, y), (x + record.width, y), (x, y + record.height)
        try:
            (left, top), across, down = self._device_points(*corners)
        except (ArithmeticError, ValueError):
            return None
        a, b, c, d = across[0] - left, across[1] - top, down[0] - left, down[1] - top
        area = a * d - b * c
        if not area or surface is None:
            return None
        edges = [
            (x - left, y - top) for x in (-MARGIN, surface.width + MARGIN) for y in (-MARGIN, surface.height + MARGIN)
        ]
        columns = [(x * d - y * c) * size[0] // area for x, y in edges]
        rows = [(y * a - x * b) * size[1] // area for x, y in edges]
        return min(columns) - MARGIN, min(rows) - MARGIN, max(columns) + MARGIN, max(rows) + MARGIN

    def _draw_dib(self, index, record, dib, source):
        """Every transfer with a source is a StretchDIBits, after GDI+ has scaled the bitmap itself."""
        kind, rop = record.kind, record.rop
        x, y, width, height = source
        resolved = self.resolve_palette(dib)
        declared = struct.unpack_from("<I", dib.header, 20)[0]
        if resolved is not dib and dib.depth <= 8 and 0 < declared < len(dib.bits):
            return
        if dib.depth == 1 and rop != SRCCOPY:
            self.invoke(index, kind, "save_dc", {})
            self.invoke(index, kind, "set_background_color", {"color": self.background})
            self.invoke(index, kind, "set_text_color", {"color": self.foreground})
            self._stretch_dib(index, record, resolved, source)
            self.invoke(index, kind, "restore_dc", {"saved_dc": -1})
            self.invoke(index, kind, "set_stretch_mode", {"mode": COLORONCOLOR})
            return
        rows = abs(dib.height)
        size = abs(width), abs(height)
        if 0 in size:
            return
        extent = self._device_extent(record)
        if extent is not None:
            x, width = _clamp(x, width, dib.width)
            y, height = _clamp(y, height, rows)
        if (
            extent not in (None, size)
            and min(size) > 1
            and 0 < extent[0] * extent[1] <= MAX_SCALED_PIXELS
            and self.interpolation != dib_scaling.LEFT_TO_GDI
            and dib_scaling.readable(resolved.header, resolved.table, resolved.bits)
        ):
            flips = math.copysign(1, source[2]), math.copysign(1, source[3])
            self._scale_dib(index, record, resolved, (x, rows - y - height, width, height), flips, extent)
            return
        self._stretch_dib(index, record, resolved, (x, y, width, height))

    def _scale_dib(self, index, record, dib, source, flips, size):
        """Draw the bitmap as an image of the size that it has on the device."""
        # Recording backends have no allowance.
        budget = getattr(self.backend, "geometry", None)
        with budget.activate() if budget is not None else nullcontext():
            image = dib_scaling.read(dib.header, dib.table, dib.bits)
            shown = self._shown(record, size)
            header, bits = dib_scaling.scaled(image, source, flips, size, self.interpolation, shown)
        self._stretch_dib(index, record, Dib(header, b"", bits, 0), (0, 0, *size))

    def _stretch_dib(self, index, record, dib, source):
        mode = HALFTONE if record.rop == SRCCOPY else COLORONCOLOR
        self.invoke(index, record.kind, "set_stretch_mode", {"mode": mode})
        arguments = {
            "x": record.x,
            "y": record.y,
            "width": record.width,
            "height": record.height,
            **dict(zip(("src_x", "src_y", "src_width", "src_height"), source, strict=True)),
            "rop": record.rop,
            "color_usage": dib.usage,
            "source": dib.packed,
        }
        self.invoke(index, record.kind, "stretch_dib", arguments)


# What GDI+ does with a record before GDI sees it. A handler returns the record
# for GDI to play, or None if there is nothing left to do.
HANDLERS = {
    fixed.SetTextColor: GdiRecords.text_color,
    fixed.SetBkColor: GdiRecords.background_color,
    fixed.SetPixelV: GdiRecords.recolored,
    fixed.ExtFloodFill: GdiRecords.recolored,
    fixed.SaveDC: GdiRecords.save_dc,
    fixed.RestoreDC: GdiRecords.restore_dc,
    fixed.SelectObject: GdiRecords.select_object,
    fixed.DeleteObject: GdiRecords.delete_object,
    fixed.CreatePen: GdiRecords.create_pen,
    fixed.CreateBrushIndirect: GdiRecords.create_brush,
    fixed.SelectPalette: GdiRecords.select_palette,
    fixed.ResizePalette: GdiRecords.resize_palette,
    fixed.RealizePalette: GdiRecords.dropped,
    fixed.Rectangle: GdiRecords.rectangle,
    variable.CreatePalette: GdiRecords.create_palette,
    variable.SetPaletteEntries: GdiRecords.set_palette_entries,
    variable.ExtCreateFontIndirectW: GdiRecords.create_font,
    bitmaps.ExtCreatePen: GdiRecords.ext_create_pen,
    bitmaps.CreateDIBPatternBrushPt: GdiRecords.create_pattern_brush,
    bitmaps.BitBlt: GdiRecords.bit_blt,
    bitmaps.StretchBlt: GdiRecords.stretch_blt,
    bitmaps.StretchDIBits: GdiRecords.stretch_dib_bits,
}
