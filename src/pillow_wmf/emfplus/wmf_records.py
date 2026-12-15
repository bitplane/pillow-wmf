"""WMF records as GDI+ hands them to GDI.

GDI+ plays a placeable WMF record by record into a device context of its own,
as it does the GDI records of an EMF (``gdi_records``), but changes other
things about them. A WMF without placeable bounds becomes an EMF first; see
``wmf_picture``.
"""

import heapq
import struct
from dataclasses import fields, replace

from ..constants import BS_HATCHED, BS_NULL, BS_SOLID, MM_ANISOTROPIC, PS_DASHDOTDOT, PS_INSIDEFRAME, PS_NULL, PS_SOLID
from ..gdi import Call, InvalidOperation, UnsupportedOperation
from ..numeric import float32 as single
from ..objects import FontRequest
from ..palette import DEFAULT_COLORS
from ..text import OUT_TT_ONLY_PRECIS, STOCK_FONTS
from ..wmf import RecordType, UnknownRecord, bitmaps, fixed, variable
from ..wmf.player import Playback
from .constants import InterpolationMode
from .gdi_records import (
    PS_GEOMETRIC,
    SYSTEM_FONT,
    Dib,
    GdiRecords,
    _round,
    no_operation,
    read_header,
    uses_source,
)
from .placement import Rect

BS_DIBPATTERN = 5
PATTERN_BITMAP_DEPTH = 9  # The offset of the depth in a CreatePatternBrush bitmap.
MONOCHROME_TABLE = bytes(4) + bytes((255, 255, 255, 0))
# GDI+ knows records by their exact function word. These it drops, and palette
# selection it only notes.
DROPPED = (RecordType.REALIZEPALETTE, RecordType.SETRELABS)


def packed_dib(data: bytes, usage: int) -> tuple[Dib | None, bool]:
    """The bitmap in a record, and whether GDI gets the record instead.

    GDI+ refuses a bitmap whose table and bits the record does not hold, and
    leaves one that it does not know to GDI. It takes every bitmap of 16 or 32
    bits to have three masks, even if its header says that it has none.
    """
    found = read_header(data, 0)
    if found is None or not found[3]:
        return None, True
    header, compression, count, size = found
    depth = struct.unpack_from("<H", header, 14)[0]
    if depth in (16, 32):
        count = 3 if len(header) <= 40 else 0
    entry = 2 if usage == 1 and depth <= 8 and compression not in (3, 10) else 4
    start = len(header)
    if start + entry * count + size > len(data):
        return None, False
    bits = start + (entry * count + 3 & ~3)
    return Dib(header, data[start : start + entry * count], data[bits : bits + size], usage), False


def infer_axis(target: tuple[int, int], source: tuple[int, int]) -> tuple[float, float] | None:
    """Scale and offset that take one (origin, extent) to another, or None for an empty source."""
    near, far = single(source[0]), single(source[0] + source[1])
    if near == far:
        return None
    end = single(target[0] + target[1])
    scale = single(single(end - target[0]) / single(far - near))
    return scale, single(end - single(scale * far))


def _int16(value: int) -> int:
    return (value + 0x8000 & 0xFFFF) - 0x8000


class WmfRecords(Playback):
    """Plays the records of a WMF whose ``bounds`` (left, top, width, height) fill ``rect``.

    ``extended`` is whether its pens become ExtCreatePen pens.
    """

    def __init__(
        self,
        *args,
        rect: Rect,
        bounds: tuple[int, int, int, int],
        interpolation: int = InterpolationMode.BILINEAR,
        extended: bool = False,
        **options,
    ):
        super().__init__(*args, **options)
        self.interpolation = interpolation
        self.extended = extended
        self.bounds = bounds
        left, top, right, bottom = rect
        # The viewport that the file's own is mapped to, once it has set an
        # origin and an extent.
        self.target = [left, top, right - left, bottom - top]
        self.viewport_origin: tuple[int, int] | None = None
        self.viewport_extent: tuple[int, int] | None = None
        self.axes = ((1.0, 0.0), (1.0, 0.0))
        self.window_origin_set = False
        self.palettes: dict[int, list] = {}
        self.palette = list(DEFAULT_COLORS)
        self.saved = 0
        self.background, self.foreground = 0xFFFFFF, 0

    # What GDI+ changes alike about the records of both formats.
    color = GdiRecords.color
    recolored = GdiRecords.recolored
    text_color = GdiRecords.text_color
    background_color = GdiRecords.background_color
    restore_dc = GdiRecords.restore_dc
    save_dc = GdiRecords.save_dc
    create_font = GdiRecords.create_font
    resolve_palette = GdiRecords.resolve_palette
    _draw_dib = GdiRecords._draw_dib
    _scale_dib = GdiRecords._scale_dib
    _shown = GdiRecords._shown
    _device_extent = GdiRecords._device_extent
    _stretch_dib = GdiRecords._stretch_dib

    def invoke(self, index, kind, name, arguments):
        """Whether a call beside the file's own took effect, and its result."""
        try:
            return True, self.backend.invoke(Call.make(name, **arguments))
        except InvalidOperation:
            return False, None
        except UnsupportedOperation as error:
            self.omissions.omit(index, kind, str(error))
            return False, None

    def begin(self) -> None:
        """Map the bounds to the target, and select the TrueType font that stands in for the DC's own."""
        left, top, width, height = self.bounds
        x, y, across, down = self.target
        for name, arguments in (
            ("set_map_mode", {"mode": MM_ANISOTROPIC}),
            ("set_window_origin", {"x": left, "y": top}),
            ("set_window_extent", {"x": width, "y": height}),
            ("set_viewport_origin", {"x": x, "y": y}),
            ("set_viewport_extent", {"x": across, "y": down}),
        ):
            self.invoke(-1, 0, name, arguments)
        values = {item.name: getattr(STOCK_FONTS[SYSTEM_FONT], item.name) for item in fields(FontRequest)}
        font = FontRequest(**values | {"out_precision": OUT_TT_ONLY_PRECIS})
        ok, handle = self.invoke(-1, 0, "create_font", {"font": font})
        if ok:
            self.invoke(-1, 0, "select_object", {"handle": handle})

    def play_record(self, index: int, record) -> bool:
        if isinstance(record, UnknownRecord):
            # Too short for a transfer, which ends the playback, unless it would do nothing.
            transfer = record.function in (RecordType.DIBBITBLT, RecordType.DIBSTRETCHBLT) and len(record.data) >= 4
            return not transfer or no_operation(struct.unpack_from("<I", record.data)[0])
        if record.function() != record.kind or record.kind in DROPPED:
            return True
        handler = HANDLERS.get(type(record))
        if handler is not None:
            record = handler(self, index, record)
            if isinstance(record, bool):
                return record
            if record is None:
                return True
        return super().play_record(index, record)

    # Mapping

    def set_window_origin(self, index, record):
        self.window_origin_set = True
        return record

    def set_window_extent(self, index, record):
        """Without an origin of its own before it, a window starts at zero, not at the bounds."""
        if not self.window_origin_set:
            self.invoke(index, record.kind, "set_window_origin", {"x": 0, "y": 0})
        return record

    def _viewport_known(self) -> bool:
        return self.viewport_origin is not None and self.viewport_extent is not None

    def _map_viewport(self) -> None:
        """The file's first viewport stands for the target. Later ones move with it."""
        if not self._viewport_known():
            return
        axes = tuple(
            infer_axis(self.target[axis::2], (self.viewport_origin[axis], self.viewport_extent[axis]))
            for axis in range(2)
        )
        self.axes = ((1.0, 0.0), (1.0, 0.0)) if None in axes else axes

    def set_viewport_origin(self, index, record):
        known = self._viewport_known()
        self.viewport_origin = record.x, record.y
        if not known:
            self._map_viewport()
            return None
        x, y = (
            _round(single(single(scale * value) + offset))
            for value, (scale, offset) in zip((record.x, record.y), self.axes, strict=True)
        )
        self.target[:2] = x, y
        return replace(record, x=_int16(x), y=_int16(y))

    def set_viewport_extent(self, index, record):
        known = self._viewport_known()
        self.viewport_extent = record.x, record.y
        if not known:
            self._map_viewport()
            return None
        x, y = (
            _int16(_round(single(scale * value)))
            for value, (scale, _) in zip((record.x, record.y), self.axes, strict=True)
        )
        return replace(record, x=x, y=y)

    # Objects

    def create_palette(self, index, record):
        if self.free:
            self.palettes[self.free[0]] = [entry[:3] for entry in record.palette.entries]
        return record

    def select_palette(self, index, record):
        self.palette = self.palettes.get(record.palette, self.palette)

    def delete_object(self, index, record):
        if entries := self.palettes.pop(record.object_index, None):
            entries.clear()
        return record

    def create_pen(self, index, record):
        """Pens of unknown styles keep their colour as it is.

        With ``extended``, a solid or dashed pen becomes an ExtCreatePen pen:
        a cosmetic one of its style if it is under one and a half pixels wide
        in x and in y, and otherwise a solid geometric one.
        """
        if record.style == PS_NULL or record.style > PS_INSIDEFRAME:
            return record
        record = self.recolored(index, record)
        if not self.extended or record.style > PS_DASHDOTDOT:
            return record
        style, width = (record.style, 1) if self._thin(record.width) else (PS_GEOMETRIC | PS_SOLID, record.width)
        arguments = {"style": style, "width": width, "color": record.color, "brush_style": BS_SOLID, "hatch": 0}
        self._create(index, record.kind, "ext_create_pen", arguments | {"entries": (), "bitmap": None})
        return None

    def _thin(self, width: int) -> bool:
        """Whether a pen is under one and a half pixels wide in x and in y, measured over 128 pixels."""
        mapping = self.backend.mapping
        near = mapping.device_logical_point(0, 0)
        ends = mapping.device_logical_point(128, 0), mapping.device_logical_point(0, 128)
        return all(2 * width * 128 < 3 * abs(end[axis] - near[axis]) for axis, end in enumerate(ends))

    def _create(self, index, kind, name, arguments) -> None:
        """Fill the next slot with an object that another call than the record's makes."""
        if not self.free:
            return
        slot = heapq.heappop(self.free)
        self.free_slots.remove(slot)
        ok, handle = self.invoke(index, kind, name, arguments)
        self.slots[slot] = handle if ok else self.UNAVAILABLE

    def create_brush(self, index, record):
        if record.style == BS_NULL:
            return record
        if record.style not in (BS_SOLID, BS_HATCHED):
            return replace(record, style=BS_SOLID, color=0, hatch=0)
        return self.recolored(index, record)

    def create_pattern_brush(self, index, record):
        """Only a monochrome bitmap makes a pattern. Any other makes a solid black brush."""
        if record.bitmap.data[PATTERN_BITMAP_DEPTH] == 1:
            return record
        return fixed.CreateBrushIndirect(BS_SOLID, 0, 0)

    def create_dib_pattern_brush(self, index, record):
        """Palette-index colours are resolved now. Without a usable bitmap there is no object, nor a slot for one."""
        data = record.bitmap.data
        if len(data) < 40:
            return None
        if record.style == 3:
            return record
        dib, native = packed_dib(data, record.color_usage)
        if dib is None:
            return record if native else None
        resolved = self.resolve_palette(dib)
        if resolved is dib or dib.depth > 8:
            return record
        return replace(record, style=BS_DIBPATTERN, color_usage=0, bitmap=resolved.packed)

    # Drawing

    def bitmap_transfer(self, index, record):
        return None if no_operation(record.rop) else record

    def dib_transfer(self, index, record):
        """A DIBBITBLT or DIBSTRETCHBLT; False if it ends the playback."""
        if no_operation(record.rop):
            return None
        if not uses_source(record.rop):
            names = ("x", "y", "width", "height", "rop")
            self.invoke(index, record.kind, "pat_blt", {name: getattr(record, name) for name in names})
            return None
        data = record.source.data if record.source is not None else b""
        if len(data) < 40 or not 40 <= struct.unpack_from("<I", data)[0] <= len(data):
            return False
        dib, native = packed_dib(data, 0)
        if dib is None:
            return record if native else None
        if dib.depth == 1 and dib.table[:8] == MONOCHROME_TABLE:
            return self._play_with_recorded_colors(index, record)
        stretch = isinstance(record, bitmaps.DibStretchBlt)
        width, height = (record.src_width, record.src_height) if stretch else (record.width, record.height)
        # Rows count from the top here, and from the last row of the bitmap in StretchDIBits.
        return self._transfer(index, record, dib, (record.src_x, dib.height - height - record.src_y, width, height))

    def stretch_dib(self, index, record):
        if no_operation(record.rop):
            return None
        data = record.source.data
        if not uses_source(record.rop) or len(data) < 40 or not 40 <= struct.unpack_from("<I", data)[0] <= len(data):
            return record
        dib, native = packed_dib(data, record.color_usage)
        if dib is None:
            return record if native else None
        return self._transfer(index, record, dib, (record.src_x, record.src_y, record.src_width, record.src_height))

    def _transfer(self, index, record, dib, source):
        declared = struct.unpack_from("<I", dib.header, 20)[0]
        if dib.usage <= 1 and not 0 < declared < len(dib.bits):
            self._draw_dib(index, record, dib, source)

    def _play_with_recorded_colors(self, index, record) -> bool:
        """A black and white bitmap goes to GDI, with the colours of the records so far."""
        self.invoke(index, record.kind, "save_dc", {})
        self.invoke(index, record.kind, "set_background_color", {"color": self.background})
        self.invoke(index, record.kind, "set_text_color", {"color": self.foreground})
        more = super().play_record(index, record)
        self.invoke(index, record.kind, "restore_dc", {"saved_dc": -1})
        return more

    def _device_points(self, *points) -> list[tuple[int, int]]:
        return [self.backend.mapping.point(*point) for point in points]


# What GDI+ does with a record before GDI sees it. A handler returns the record
# for GDI to play, None if there is nothing left to do, or whether to go on.
HANDLERS = {
    fixed.SetTextColor: WmfRecords.text_color,
    fixed.SetBkColor: WmfRecords.background_color,
    fixed.SetPixel: WmfRecords.recolored,
    fixed.FloodFill: WmfRecords.recolored,
    fixed.ExtFloodFill: WmfRecords.recolored,
    fixed.SaveDC: WmfRecords.save_dc,
    fixed.RestoreDC: WmfRecords.restore_dc,
    fixed.SetWindowOrg: WmfRecords.set_window_origin,
    fixed.SetWindowExt: WmfRecords.set_window_extent,
    fixed.SetViewportOrg: WmfRecords.set_viewport_origin,
    fixed.SetViewportExt: WmfRecords.set_viewport_extent,
    fixed.SelectPalette: WmfRecords.select_palette,
    fixed.DeleteObject: WmfRecords.delete_object,
    fixed.CreatePenIndirect: WmfRecords.create_pen,
    fixed.CreateBrushIndirect: WmfRecords.create_brush,
    variable.CreatePalette: WmfRecords.create_palette,
    variable.CreateFontIndirect: WmfRecords.create_font,
    variable.CreatePatternBrush: WmfRecords.create_pattern_brush,
    variable.DibCreatePatternBrush: WmfRecords.create_dib_pattern_brush,
    bitmaps.BitBlt: WmfRecords.bitmap_transfer,
    bitmaps.StretchBlt: WmfRecords.bitmap_transfer,
    bitmaps.DibBitBlt: WmfRecords.dib_transfer,
    bitmaps.DibStretchBlt: WmfRecords.dib_transfer,
    bitmaps.StretchDib: WmfRecords.stretch_dib,
}
