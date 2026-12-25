"""The EMF records of pens, brushes, fonts, palettes and other objects."""

import struct
from dataclasses import replace

from PIL import Image

from ..bitmap import read_pattern_dib
from ..bitmap16 import Bitmap16Layout, monochrome_layout, read_bitmap16
from ..clip import RegionMask, too_far
from ..constants import (
    BS_DIBPATTERN,
    BS_DIBPATTERNPT,
    BS_HATCHED,
    BS_NULL,
    BS_PATTERN,
    BS_SOLID,
    DEVICE_DEFAULT_FONT,
    HS_API_MAX,
    PS_ENDCAP_MASK,
    PS_ENDCAP_SQUARE,
    PS_GEOMETRIC,
    PS_JOIN_MASK,
    PS_JOIN_MITER,
    PS_NULL,
    RGN_COPY,
)
from ..dib_header import dib_header
from ..execution import STOCK_OBJECT_KINDS
from ..gdi import Handle, PaletteUpdate
from ..limits import DEFAULT_MAX_BITMAP_PIXELS
from ..objects import RegionGeometry
from ..palette import PC_EXPLICIT, LogicalPalette
from ..raster_state import (
    LOGCOLORSPACEW_SIZE,
    brush_created,
    color_space_created,
    ext_pen_created,
    make_pattern_brush,
    pen_style,
)
from ..text import STOCK_FONTS
from ..transfer import monochrome_pattern
from . import bitmaps, fixed, system, variable
from .bitmaps import offset_record
from .dib import BRUSH_MARKER, DIB_PAL_INDICES, device_pattern, info_depth, packed_bitmap, pattern_marker
from .objects import FONT_EXTENSION, log_font
from .recorder_regions import Regions
from .recorder_state import NULL_BRUSH, NULL_PEN, RecordedObject


def _dib_brush(slot: int, usage: int, block: tuple[bytes, bytes], marker: bytes):
    """The record of a brush of a DIB."""
    values = {"object_index": slot, "usage": usage}
    return offset_record(bitmaps.CreateDIBPatternBrushPt, values, block, lead=marker)


class Objects(Regions):
    """Records objects when they are first selected, and what changes them."""

    def set_entries_of(self, handle: Handle, update: PaletteUpdate) -> None:
        """What GDI writes for SetPaletteEntries with an object of the file that isn't a palette. The call fails."""
        slot = self._object(self._state, handle).slot
        if self._as_windows and slot is not None:
            self.copy_record(variable.SetPaletteEntries(slot, update.start, self._entries(update)))
            self._state = self._state.snapshot()
            self._collect(self._state, update.entries)

    def _record_get_stock_object(self, a, state, records):
        index = a["index"]
        style = PS_NULL if index == NULL_PEN else BS_NULL if index == NULL_BRUSH else 0
        request = STOCK_FONTS.get(index)
        if index == DEVICE_DEFAULT_FONT:
            request = self.fonts.device_default_font
        self._created(state, RecordedObject(STOCK_OBJECT_KINDS[index], stock=index, style=style, request=request))

    def _record_create_pen(self, a, state, records):
        style, width, color = a["style"], abs(a["width"]), a["color"]  # A pen keeps its width without a sign.
        if style & 15 == PS_NULL:
            # CreatePen returns the stock NULL_PEN for PS_NULL.
            self._created(state, RecordedObject("pen", stock=NULL_PEN, style=PS_NULL))
            return
        self._created(
            state,
            RecordedObject(
                "pen",
                lambda slot: fixed.CreatePen(slot, pen_style(style), width, 0, color),
                width=width,
                style=style & 15,
                realize=("create_pen", dict(a)),
            ),
        )

    def _record_ext_create_pen(self, a, state, records):
        style, width, color, brush_style, hatch = (
            a[key] for key in ("style", "width", "color", "brush_style", "hatch")
        )
        entries = tuple(a["entries"])
        if not ext_pen_created(a):
            self._created(state, RecordedObject("pen", null=True))  # ExtCreatePen returns NULL.
            return
        # LOGPENEX always carries one style entry, used or not.
        offset = 8 + struct.calcsize("<" + bitmaps.ExtCreatePen.wire_layout) + 4 + 4 * (len(entries) + 1)
        padding = bytes(4)
        info = bits = b""
        if brush_style == BS_PATTERN:
            pattern = monochrome_pattern(read_pattern_dib(a["bitmap"]))
            if pattern is None:
                self._created(state, RecordedObject("pen", null=True))
                return
            color = DIB_PAL_INDICES  # The bits as they are.
            info, bits = device_pattern(monochrome_layout(pattern))
            if self.replaying:
                info = BRUSH_MARKER + info[4:]
        elif a["bitmap"] is not None:
            if brush_style == BS_DIBPATTERN:
                brush_style = BS_DIBPATTERNPT
            info, bits = packed_bitmap(a["bitmap"], color)
            info = pattern_marker(a["bitmap"], color) + info[4:]  # The marker takes the header size's place.

        def create(slot):
            return bitmaps.ExtCreatePen(
                slot,
                offset,
                len(info),
                offset + len(info),
                len(bits),
                style,
                width,
                brush_style,
                color,
                hatch,
                entries,
                padding + info + bits,
            )

        geometric = bool(style & PS_GEOMETRIC)
        self._created(
            state,
            RecordedObject(
                "pen",
                create,
                width=width if geometric else 0,
                style=style & 15,
                miter=geometric and style & PS_JOIN_MASK == PS_JOIN_MITER,
                square=geometric and style & PS_ENDCAP_MASK == PS_ENDCAP_SQUARE,
                realize=("ext_create_pen", dict(a)),
            ),
        )

    def _record_create_brush(self, a, state, records):
        style, color, hatch = a["style"], a["color"], a["hatch"]
        if not brush_created(a):
            self._created(state, RecordedObject("brush", null=True))  # CreateBrushIndirect returns NULL.
            return
        if style == BS_HATCHED and hatch >= 8 and self._as_drawn:
            # The hatches 8 to 11 are plain in the colour of the text or the background, as a monochrome bitmap is.
            bit = 255 * (hatch >= 10)
            plain = Bitmap16Layout(8, 8, 1, 2, bytes((bit,)) * 16, 0, device=1, complete=True)
            self._created(state, self._device_brush(plain))
            return
        if style == BS_HATCHED and hatch >= HS_API_MAX:
            style = BS_SOLID  # GDI's internal hatches are solid brushes, recorded as such.
        if style == BS_SOLID:
            hatch = 0
        if style == BS_NULL:
            # CreateBrushIndirect returns the stock NULL_BRUSH for BS_NULL.
            self._created(state, RecordedObject("brush", stock=NULL_BRUSH, style=BS_NULL))
            return
        self._created(state, RecordedObject("brush", lambda slot: fixed.CreateBrushIndirect(slot, style, color, hatch)))

    def _record_create_font(self, a, state, records):
        font = log_font(a["font"])
        self._created(
            state,
            RecordedObject(
                "font", lambda slot: variable.ExtCreateFontIndirectW(slot, font, FONT_EXTENSION), request=a["font"]
            ),
        )

    def _record_create_pattern_brush(self, a, state, records):
        layout = read_bitmap16(a["bitmap"], native_pattern=a["bitmap"].format == "pattern16")
        if layout.device is None:
            entry = RecordedObject("brush", null=True)  # CreateBitmap fails, so no brush is created.
        elif (layout := layout.device_bitmap()).device not in (1, 32):
            entry = self._other_brush(a) if self._as_drawn else RecordedObject("brush")  # The display does not take it.
        else:
            entry = self._device_brush(layout)
        self._created(state, entry)

    def _other_brush(self, a) -> RecordedObject:
        """What a brush of a bitmap in another format than the display's draws: that of 8 bits, or nothing."""
        pattern = make_pattern_brush(a, DEFAULT_MAX_BITMAP_PIXELS).pattern
        if pattern is None:
            # One of 24 bits with DIB_PAL_INDICES doesn't draw either.
            block = dib_header(1, 1, 24, image_size=4), bytes(4)
            return RecordedObject("brush", lambda slot: _dib_brush(slot, 2, block, BRUSH_MARKER))
        size = pattern.width, pattern.height
        data = Image.frombytes("RGB", size, pattern.rows(0, pattern.height)).tobytes("raw", "BGRX")
        return self._device_brush(Bitmap16Layout(*size, 32, 4 * size[0], data, 0, device=32, complete=True))

    @staticmethod
    def _device_brush(layout) -> RecordedObject:
        """A brush of a bitmap in a device format; a 32-bit one is recorded as a bit-field DIB pattern."""
        cls, usage = (bitmaps.CreateMonoBrush, 2) if layout.device == 1 else (bitmaps.CreateDIBPatternBrushPt, 0)
        block = device_pattern(layout)
        return RecordedObject(
            "brush", lambda slot: offset_record(cls, {"object_index": slot, "usage": usage}, block, lead=BRUSH_MARKER)
        )

    def _record_create_dib_pattern_brush(self, a, state, records):
        if a["style"] == BS_PATTERN:
            pattern = monochrome_pattern(read_pattern_dib(a["bitmap"]))
            entry = (
                RecordedObject("brush", null=True)
                if pattern is None
                else self._device_brush(monochrome_layout(pattern))
            )
            self._created(state, entry)
            return
        usage = a["color_usage"]
        block = packed_bitmap(a["bitmap"], usage)
        if self._as_windows and usage == DIB_PAL_INDICES and info_depth(block[0]) in (16, 32):
            self._created(state, RecordedObject("brush"))  # Windows keeps no such brush.
            return
        marker = pattern_marker(a["bitmap"], usage)

        self._created(state, RecordedObject("brush", lambda slot: _dib_brush(slot, usage, block, marker)))

    def _entries(self, palette) -> tuple:
        """The entries as GDI writes them, without flags; but an explicit one, which draws black, has to stay one."""
        kept = 0 if self._as_windows else PC_EXPLICIT
        return tuple((r, g, b, flags & kept) for r, g, b, flags in palette.entries)

    def _record_create_palette(self, a, state, records):
        palette = a["palette"]
        if palette is None or not palette.entries:
            self._created(state, RecordedObject("palette", null=True))  # A failed creation.
            return
        entries = self._entries(palette)
        colours = LogicalPalette(palette.entries)
        self._created(
            state, RecordedObject("palette", lambda slot: variable.CreatePalette(slot, entries, 0x300), palette=colours)
        )

    def _record_create_region(self, a, state, records):
        region = a["region"]
        if region is None or isinstance(region, RegionGeometry) and any(map(too_far, region.rectangles)):
            self._created(state, RecordedObject("region", null=True))  # A failed creation.
            return
        mask = None
        if isinstance(region, RegionGeometry):
            with self._budget.activate():
                mask = RegionMask.from_rectangles(region.rectangles)
            region = RegionGeometry(tuple(mask.rectangles()))  # As GDI keeps it, whatever it is given.
        self._created(state, RecordedObject("region", region=region, mask=mask))

    def _record_select_object(self, a, state, records):
        handle = a["handle"]
        if handle is None:
            return  # Selecting a null object fails natively without a record.
        entry = self._object(state, handle)
        if entry.null:
            return  # As a null object selection.
        if entry.kind == "region":
            self._record_ext_select_clip_region({"region": handle, "mode": RGN_COPY}, state, records)
            return
        if entry.kind == "color_space":
            self._record_set_color_space(a, state, records)
            return
        index, entry = self._written(state, handle, records)
        records.append(fixed.SelectObject(index))
        if entry.kind == "pen":
            state.pen_object = entry
        elif entry.kind == "brush":
            state.brush_null = entry.style == BS_NULL
        elif entry.kind == "font":
            state.text_state = replace(state.text_state, font=entry.request)
            state.font_index = index

    def _record_create_color_space(self, a, state, records):
        data = a["color_space"]
        if not color_space_created(data):
            self._created(state, RecordedObject("color_space", null=True))
            return
        create = system.CreateColorSpaceW if len(data) == LOGCOLORSPACEW_SIZE else system.CreateColorSpace
        self._created(state, RecordedObject("color_space", lambda slot: create(slot, data)))

    def _record_set_color_space(self, a, state, records):
        if not self._object(state, a["handle"]).null:
            index, _ = self._written(state, a["handle"], records)
            records.append(fixed.SetColorSpace(index))

    def _record_select_palette(self, a, state, records):
        handle = a["handle"]
        if handle is None or self._object(state, handle).null:
            return  # As a null object selection.
        index, state.palette_object = self._written(state, handle, records)
        if not state.palette_object.null:
            state.palette = state.palette_object.palette or LogicalPalette.default()
        records.append(fixed.SelectPalette(index))

    def _selected_palette_slot(self, state) -> int | None:
        """The slot of the selected palette; None for the stock one, which is not edited through the file."""
        return None if state.palette_object is None else state.palette_object.slot

    def _record_realize_palette(self, a, state, records):
        if self._selected_palette_slot(state) is not None:
            records.append(fixed.RealizePalette())

    def _record_set_palette_entries(self, a, state, records):
        slot = self._selected_palette_slot(state)
        if slot is not None:
            update = a["palette"]
            records.append(variable.SetPaletteEntries(slot, update.start, self._entries(update)))
            self._collect(state, update.entries)

    def _record_resize_palette(self, a, state, records):
        slot = self._selected_palette_slot(state)
        if slot is not None:
            records.append(fixed.ResizePalette(slot, a["count"]))

    def _record_animate_palette(self, a, state, records):
        slot = self._selected_palette_slot(state)
        if slot is None or not self._as_drawn:
            return  # AnimatePalette is not recorded natively.
        before, update = state.palette.entries, a["palette"]
        after = LogicalPalette(before)
        after.update(update.start, update.entries, animate=True)
        changed = [i for i, pair in enumerate(zip(before, after.entries, strict=True)) if pair[0] != pair[1]]
        if changed:
            edit = replace(update, start=changed[0], entries=after.entries[changed[0] : changed[-1] + 1])
            self._record_set_palette_entries({"palette": edit}, state, records)

    def _record_color_correct_palette(self, a, state, records):
        entry = self._object(state, a["palette"])
        if not entry.null and entry.stock is None:
            slot, _ = self._written(state, a["palette"], records)
            records.append(fixed.ColorCorrectPalette(slot, a["first"], a["count"], 0))

    def _record_delete_object(self, a, state, records):
        objects, free = dict(state.file.objects), list(state.file.free)
        entry = objects.pop(a["handle"].serial)
        if entry.slot is not None and entry.kind != "color_space":  # Windows leaves those in the file for good.
            records.append(fixed.DeleteObject(entry.slot))
            free.append(entry.slot)
        state.file = replace(state.file, objects=objects, free=tuple(free))
