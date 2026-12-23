"""EMF records as GDI+ hands them to GDI.

GDI+ plays the GDI records of a metafile into a device context of its own
(``graphics.Graphics.open_dc``). It enumerates the file with EnumEnhMetaFile
and gives most records back to GDI, but changes some, carries out others with
different calls, and drops a few. These rules are those for a bitmap, whose
device context is a memory DC.
"""

import math
from dataclasses import replace

from ..constants import (
    BS_DIBPATTERN,
    BS_NULL,
    GM_ADVANCED,
    MM_TEXT,
    PS_ALTERNATE,
    PS_DASHDOTDOT,
    PS_GEOMETRIC,
    PS_INSIDEFRAME,
    PS_NULL,
    STOCK_OBJECT,
    SYSTEM_FONT,
)
from ..emf import bitmaps, fixed, variable
from ..emf.constants import RecordType
from ..emf.player import Playback
from ..emf.records import ENVELOPE_SIZE, UnknownRecord, interpret_record, record_type
from ..mapping import Mapping
from ..numeric import float32 as single
from ..numeric import float32_down, int32
from ..paint import uses_source
from ..palette import DEFAULT_COLORS
from ..text import STOCK_FONTS
from . import dib_scaling
from .dib import header_compression, read_dib, read_packed_dib
from .shared_records import GdiPlusRecords, no_operation, rounded, true_type_stock_font

DEFAULT_PALETTE = STOCK_OBJECT | 15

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


class GdiRecords(GdiPlusRecords, Playback):
    """Plays the records that GDI+ leaves to GDI, fitting the frame onto ``rect`` under ``parent``.

    ``rect`` is GDI+'s rectangle less its last row and column. While GDI+
    draws, GDI's arithmetic for the fit rounds down, so a fit of 85/64 comes
    out a little smaller and a line on a tie lands a row higher.
    """

    fit_rounding = staticmethod(float32_down)

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self.rect, self.parent = options["rect"], options.get("parent")
        self.true_type_stock: dict[int, object] = {}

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

    # Palettes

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

    def dropped(self, index, record):
        pass

    # Objects

    def select_object(self, index, record):
        """Stock fonts give way to TrueType ones of the same description."""
        stock = record.object_index & ~STOCK_OBJECT
        if not record.object_index & STOCK_OBJECT or stock not in STOCK_FONTS:
            return record
        self._select(index, record.kind, self._stock_font(index, record.kind, stock))
        return None

    def _stock_font(self, index, kind, stock):
        if stock not in self.true_type_stock:
            self.true_type_stock[stock] = self.invoke(
                index, kind, "create_font", {"font": true_type_stock_font(stock)}
            )[1]
        return self.true_type_stock[stock]

    def _select(self, index, kind, handle):
        if handle is not None and handle is not self.UNAVAILABLE:
            self.invoke(index, kind, "select_object", {"handle": handle})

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
        if self.cosmetic(int32(record.width)):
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
            if (
                record.bitmap_size >= 20
                and header_compression(record) == dib_scaling.BI_RLE8
                and uses_source(record.rop)
            ):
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
        return rounded(x), rounded(y), record.width, record.height

    def _stretch_blt_source(self, record, dib):
        """Rows count from the top here, unlike in BitBlt, and so are turned for a bottom-up bitmap."""
        corner = record.src_x + record.src_width, record.src_y + record.src_height
        (x, y), (right, bottom) = self._source_points(record, (record.src_x, record.src_y), corner)
        width, height = right - x, bottom - y
        if dib.height > 0 and height < dib.height:
            y = dib.height - height - y
        return rounded(x), rounded(y), rounded(width), rounded(height)

    def _device_points(self, *points) -> list[tuple[int, int]]:
        return [self._mapping.device_point(*point) for point in points]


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
