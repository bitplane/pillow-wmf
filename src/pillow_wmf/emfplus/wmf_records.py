"""WMF records as GDI+ hands them to GDI.

GDI+ plays a placeable WMF record by record into a device context of its own,
as it does the GDI records of an EMF (``gdi_records``), but changes other
things about them. A WMF without placeable bounds becomes an EMF first; see
``wmf_picture``.
"""

import struct
from dataclasses import replace

from ..constants import (
    BS_DIBPATTERN,
    BS_HATCHED,
    BS_NULL,
    BS_PATTERN,
    BS_SOLID,
    MM_ANISOTROPIC,
    PS_INSIDEFRAME,
    PS_NULL,
    SYSTEM_FONT,
)
from ..dib_header import INFO_SIZE, DIBHeader
from ..emf.dib import with_info_header
from ..numeric import float32 as single
from ..paint import uses_source
from ..wmf import RecordType, UnknownRecord, bitmaps, fixed, variable
from ..wmf.player import Playback
from .dib import read_wmf_dib
from .placement import Rect
from .shared_records import GdiPlusRecords, no_operation, rounded, true_type_stock_font

PATTERN_BITMAP_DEPTH = 9  # The offset of the depth in a CreatePatternBrush bitmap.
MONOCHROME_TABLE = bytes(4) + bytes((255, 255, 255, 0))
# GDI+ knows records by their exact function word. These it drops, and palette
# selection it only notes.
DROPPED = (RecordType.REALIZEPALETTE, RecordType.SETRELABS)
WITH_DIB = variable.DibCreatePatternBrush, bitmaps.DibBitBlt, bitmaps.DibStretchBlt, bitmaps.StretchDib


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


def _has_header(data: bytes) -> bool:
    return INFO_SIZE <= DIBHeader.read(data).size <= len(data)


def _with_info_header(record):
    """The record with a longer header for a bitmap that has a core one, with which GDI+ ends the playback or draws nothing.

    We draw such a bitmap, on purpose.
    """
    name = "bitmap" if isinstance(record, variable.DibCreatePatternBrush) else "source"
    old = getattr(record, name)
    if old is None:
        return record
    new = with_info_header(
        old, 0 if getattr(record, "style", None) == BS_PATTERN else getattr(record, "color_usage", 0)
    )
    return record if new is old else replace(record, **{name: new})


class WmfRecords(GdiPlusRecords, Playback):
    """Plays the records of a WMF whose ``bounds`` (left, top, width, height) fill ``rect``.

    ``transformed`` is whether the device context has a world transform, which ``rect`` has taken in already.
    """

    def __init__(
        self,
        *args,
        rect: Rect,
        bounds: tuple[int, int, int, int],
        transformed: bool = False,
        **options,
    ):
        super().__init__(*args, **options)
        self.backend.mapping.world_in_page = transformed
        self.bounds = bounds
        left, top, right, bottom = rect
        # The viewport that the file's own is mapped to, once it has set an
        # origin and an extent.
        self.target = [left, top, right - left, bottom - top]
        self.viewport_origin: tuple[int, int] | None = None
        self.viewport_extent: tuple[int, int] | None = None
        self.axes = ((1.0, 0.0), (1.0, 0.0))
        self.window_origin_set = False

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
        ok, handle = self.invoke(-1, 0, "create_font", {"font": true_type_stock_font(SYSTEM_FONT)})
        if ok:
            self.invoke(-1, 0, "select_object", {"handle": handle})

    def play_record(self, index: int, record) -> bool:
        if isinstance(record, UnknownRecord):
            # Too short for a transfer, which ends the playback, unless it would do nothing.
            transfer = record.function in (RecordType.DIBBITBLT, RecordType.DIBSTRETCHBLT) and len(record.data) >= 4
            return not transfer or no_operation(struct.unpack_from("<I", record.data)[0])
        if record.function() != record.kind or record.kind in DROPPED:
            return True
        if isinstance(record, WITH_DIB):
            record = _with_info_header(record)
        handler = HANDLERS.get(type(record))
        if handler is not None:
            record = getattr(self, handler)(index, record)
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
            rounded(single(single(scale * value) + offset))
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
            _int16(rounded(single(scale * value)))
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

    def create_pen(self, index, record):
        """Pens of unknown styles keep their colour as it is."""
        return record if record.style == PS_NULL or record.style > PS_INSIDEFRAME else self.recolored(index, record)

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
        dib, native = read_wmf_dib(data, record.color_usage)
        if dib is None:
            return record if native else None
        resolved = self.resolve_palette(dib)
        if resolved is dib or dib.fields.depth > 8:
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
        if not _has_header(data):
            return False
        dib, native = read_wmf_dib(data, 0)
        if dib is None:
            return record if native else None
        if dib.fields.depth == 1 and dib.table[:8] == MONOCHROME_TABLE:
            # A black and white bitmap goes to GDI, with the colours of the records so far.
            with self.recorded_colors(index, record.kind):
                return super().play_record(index, record)
        stretch = isinstance(record, bitmaps.DibStretchBlt)
        width, height = (record.src_width, record.src_height) if stretch else (record.width, record.height)
        # Rows count from the top here, and from the last row of the bitmap in StretchDIBits.
        src_y = dib.fields.height - height - record.src_y
        return self._transfer(index, record, dib, (record.src_x, src_y, width, height))

    def stretch_dib(self, index, record):
        if no_operation(record.rop):
            return None
        data = record.source.data
        if not uses_source(record.rop) or not _has_header(data):
            return record
        dib, native = read_wmf_dib(data, record.color_usage)
        if dib is None:
            return record if native else None
        return self._transfer(index, record, dib, (record.src_x, record.src_y, record.src_width, record.src_height))

    def _transfer(self, index, record, dib, source):
        if dib.usage <= 1 and not 0 < dib.fields.image_size < len(dib.bits):
            self._draw_dib(index, record, dib, source)

    def _device_points(self, *points) -> list[tuple[int, int]]:
        return [self.backend.mapping.point(*point) for point in points]


# What GDI+ does with a record before GDI sees it. A handler, named here, returns the record
# for GDI to play, None if there is nothing left to do, or whether to go on.
HANDLERS = {
    fixed.SetTextColor: "text_color",
    fixed.SetBkColor: "background_color",
    fixed.SetPixel: "recolored",
    fixed.FloodFill: "recolored",
    fixed.ExtFloodFill: "recolored",
    fixed.RestoreDC: "restore_dc",
    fixed.SetWindowOrg: "set_window_origin",
    fixed.SetWindowExt: "set_window_extent",
    fixed.SetViewportOrg: "set_viewport_origin",
    fixed.SetViewportExt: "set_viewport_extent",
    fixed.SelectPalette: "select_palette",
    fixed.DeleteObject: "delete_object",
    fixed.CreatePenIndirect: "create_pen",
    fixed.CreateBrushIndirect: "create_brush",
    variable.CreatePalette: "create_palette",
    variable.CreateFontIndirect: "create_font",
    variable.CreatePatternBrush: "create_pattern_brush",
    variable.DibCreatePatternBrush: "create_dib_pattern_brush",
    bitmaps.BitBlt: "bitmap_transfer",
    bitmaps.StretchBlt: "bitmap_transfer",
    bitmaps.DibBitBlt: "dib_transfer",
    bitmaps.DibStretchBlt: "dib_transfer",
    bitmaps.StretchDib: "stretch_dib",
}
