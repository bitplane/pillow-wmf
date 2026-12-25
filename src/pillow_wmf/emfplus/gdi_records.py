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
    DEFAULT_PALETTE,
    GM_ADVANCED,
    PS_ALTERNATE,
    PS_DASHDOTDOT,
    PS_GEOMETRIC,
    PS_INSIDEFRAME,
    PS_NULL,
    STOCK_OBJECT,
    SYSTEM_FONT,
)
from ..dib_header import Compression
from ..emf import bitmaps, fixed, variable
from ..emf.constants import RecordType
from ..emf.player import Playback
from ..emf.records import ENVELOPE_SIZE, UnknownRecord, interpret_record, record_type
from ..font_requests import STOCK_FONTS
from ..mapping import Mapping
from ..numeric import float32 as single
from ..numeric import float32_down, int32
from ..paint import uses_source
from ..palette import DEFAULT_COLORS
from .dib import header_compression, read_dib, read_packed_dib
from .shared_records import GdiPlusRecords, no_operation, rounded, true_type_stock_font

STOCK_PALETTE = STOCK_OBJECT | DEFAULT_PALETTE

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


def too_short(record) -> bool:
    """Whether GDI+ passes over a record that would end the playback of GDI."""
    if not isinstance(record, UnknownRecord):
        return False
    return ENVELOPE_SIZE + len(record.data) < MINIMUM_SIZES.get(record_type(record), 0)


BITMAPS = bitmaps.BitBlt, bitmaps.StretchBlt, bitmaps.StretchDIBits


def without_runs(record) -> bool:
    """Whether it is a bitmap of runs without any, of which GDI+ draws nothing."""
    empty = (
        isinstance(record, BITMAPS) and not record.bits_size and record.bitmap_size >= 20 and uses_source(record.rop)
    )
    return empty and header_compression(record) == Compression.RLE8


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
            mapping = Mapping.pixels(graphics_mode=GM_ADVANCED, world=self.parent)
            x, y = mapping.device_point(x, y)
        self.invoke(-1, RecordType.HEADER, "set_brush_origin", {"x": x, "y": y})
        self._select(-1, RecordType.HEADER, self._stock_font(-1, RecordType.HEADER, SYSTEM_FONT))
        return True

    def play_record(self, index: int, record) -> bool:
        if too_short(record):
            return True
        if isinstance(record, UnknownRecord):
            record = interpret_record(record_type(record), record.data) or record
        handler = HANDLERS.get(type(record))
        if handler is not None:
            record = getattr(self, handler)(index, record)
            if record is None:
                return True
        return super().play_record(index, record)

    # Palettes

    def create_palette(self, index, record):
        self.palettes[record.object_index] = [entry[:3] for entry in record.entries]
        return record

    def _palette_colors(self, record) -> list:
        """The colours that a record changes. There are none if its slot now has another object."""
        slot = record.object_index
        made = slot in self.palettes and getattr(self.slots[slot], "kind", None) == "palette"
        return self.palettes[slot] if made else []

    def set_palette_entries(self, index, record):
        entries = self._palette_colors(record)
        for position, entry in enumerate(record.entries[: max(len(entries) - record.start, 0)], record.start):
            entries[position] = entry[:3]
        return record

    def resize_palette(self, index, record):
        """GDI refuses a size of no entries or of more than 1024, and the palette stays as it was."""
        entries = self._palette_colors(record)
        if entries and 1 <= record.count <= 1024:
            entries[:] = entries[: record.count] + [(0, 0, 0)] * (record.count - len(entries))
        return record

    def select_palette(self, index, record):
        if record.object_index == STOCK_PALETTE:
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

    @property
    def _mapping(self) -> Mapping:
        return Mapping.pixels(graphics_mode=GM_ADVANCED, world=self.transform.device)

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
            return None if without_runs(record) else record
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
        rows = dib.fields.height
        if rows > 0 and height < rows:
            y = rows - height - y
        return rounded(x), rounded(y), rounded(width), rounded(height)

    def _device_points(self, *points) -> list[tuple[int, int]]:
        return [self._mapping.device_point(*point) for point in points]


# What GDI+ does with a record before GDI sees it. A handler returns the record
# for GDI to play, or None if there is nothing left to do.
HANDLERS = {
    fixed.SetTextColor: "text_color",
    fixed.SetBkColor: "background_color",
    fixed.SetPixelV: "recolored",
    fixed.ExtFloodFill: "recolored",
    fixed.RestoreDC: "restore_dc",
    fixed.SelectObject: "select_object",
    fixed.DeleteObject: "delete_object",
    fixed.CreatePen: "create_pen",
    fixed.CreateBrushIndirect: "create_brush",
    fixed.SelectPalette: "select_palette",
    fixed.ResizePalette: "resize_palette",
    fixed.RealizePalette: "dropped",
    fixed.Rectangle: "rectangle",
    variable.CreatePalette: "create_palette",
    variable.SetPaletteEntries: "set_palette_entries",
    variable.ExtCreateFontIndirectW: "create_font",
    bitmaps.ExtCreatePen: "ext_create_pen",
    bitmaps.CreateDIBPatternBrushPt: "create_pattern_brush",
    bitmaps.BitBlt: "bit_blt",
    bitmaps.StretchBlt: "stretch_blt",
    bitmaps.StretchDIBits: "stretch_dib_bits",
}
