"""The objects that the DC of a conversion makes, selects and writes into the WMF."""

from contextlib import contextmanager
from dataclasses import replace
from struct import pack

from ..binary import FieldError
from ..bitmap import RGBBitmap, encode_dib24, read_pattern_dib
from ..bitmap16 import read_bitmap16
from ..constants import (
    BS_DIBPATTERN,
    BS_HATCHED,
    BS_NULL,
    BS_PATTERN,
    BS_SOLID,
    DEFAULT_PALETTE,
    PS_GEOMETRIC,
    PS_INSIDEFRAME,
    PS_NULL,
    PS_SOLID,
    R2_NOP,
)
from ..dib_header import Compression, DIBHeader
from ..emf.dib import DIB_PAL_COLORS
from ..objects import BitmapData
from ..paint import uses_brush
from ..palette import colorref
from ..raster import RasterContext
from ..raster_state import pen_style
from . import bitmaps, fixed, variable
from .adapters import font_record
from .conversion_bitmaps import compact
from .conversion_objects import (
    BLACK_PEN,
    NULL_PEN,
    PEN_STYLES,
    STOCK_FONTS,
    font_form,
    sized,
    stock_font,
    stock_record,
)
from .conversion_reach import LEAST, MOST, low_word
from .conversion_units import FARTHEST, LARGEST_CLIP, Places
from .objects import Palette
from .recorder import _device_pattern

# The one selected for a pen that no pen of a WMF can stand for. Its outlines are filled then.
NO_PEN = fixed.CreatePenIndirect(PS_NULL, 0, 0, 0)
PEN_RECORDS = (
    fixed.LineTo,
    variable.Polyline,
    variable.Polygon,
    variable.PolyPolygon,
    fixed.Rectangle,
    fixed.RoundRect,
    fixed.Ellipse,
    fixed.Arc,
    fixed.Chord,
    fixed.Pie,
)
FILL_RECORDS = tuple(set(PEN_RECORDS) - {fixed.LineTo, variable.Polyline, fixed.Arc}) + (fixed.PaintRegion,)
# Those with a pen or a brush that change nothing else, so that one in the mode R2_NOP does nothing.
ROP2_RECORDS = tuple(set(PEN_RECORDS) - {fixed.LineTo}) + (fixed.PaintRegion, fixed.FillRegion)
TRANSFER_RECORDS = fixed.PatBlt, bitmaps.DibBitBlt, bitmaps.DibStretchBlt, bitmaps.StretchDib
DRAWING_RECORDS = (
    *PEN_RECORDS,
    *FILL_RECORDS,
    *TRANSFER_RECORDS,
    fixed.FillRegion,
    fixed.SetPixel,
    variable.ExtTextOut,
)


class Objects(RasterContext):
    """Writes records, and the pens, brushes, fonts and palettes that they need just before them."""

    @property
    def places(self):
        """Where the points of the EMF are now."""
        return Places(self.units, self.mapping)

    @property
    def _bounds(self):
        return self._page_box or LARGEST_CLIP

    # Writing

    def _corners(self, a):
        """Two corners of the box that a call has, in sixteenths of a pixel."""
        return self.mapping.fixed_points(((a["left"], a["top"]), (a["right"], a["bottom"])))

    def write(self, record):
        """Add a record. Windows leaves out what is too far away for one."""
        try:
            if isinstance(record, self.unwritten):
                return False
            nothing = self._state.rop2 == R2_NOP and not self._own_objects  # Which come with an operation of their own.
            if not self.as_windows and nothing and isinstance(record, ROP2_RECORDS):
                return False
            record.to_bytes()
            if isinstance(record, PEN_RECORDS) and not self.as_windows:
                self._fit_pen(self._pen)
            if self._brush is not None and not self.as_windows:
                painted = isinstance(record, TRANSFER_RECORDS) and uses_brush(record.rop)
                if painted or isinstance(record, FILL_RECORDS):
                    self._fit_brush(opaque=painted or isinstance(record, fixed.PaintRegion))
        except FieldError:
            self.too_far = True
            if not self.as_windows:
                self.lose(f"A WMF has only 16 bits for a number, and one of this {type(record).__name__} needs more")
            return False
        self.records.append(record)
        if not self.as_windows:
            self._follow_clip(record)
        return True

    def _follow_clip(self, record):
        """Tell the clip of many rectangles that the WMF has, if any, what is drawn under it."""
        kind = type(record)
        clip, pen_width = self._levels[-1]
        if kind is fixed.SaveDC:
            self._levels.append((clip, pen_width))
        elif kind is fixed.RestoreDC:
            self._leave_levels(len(self._levels) + record.saved_dc)
        elif kind is fixed.SelectClipRegion:
            self._change_clip(None)
        elif kind is fixed.SelectObject:
            self._levels[-1] = clip, self.slots.pen_widths.get(record.object_index, pen_width)
        elif clip is not None and isinstance(record, DRAWING_RECORDS):
            clip.draw(record, self.records[-2] if len(self.records) > 1 else None, pen_width)

    def _change_clip(self, clip):
        _, pen_width = self._levels[-1]
        self._leave_levels(len(self._levels) - 1)
        self._levels.append((clip, pen_width))

    def _leave_levels(self, count):
        """Go back to so many of the saved DCs. The clips of the others are over if these don't have them too."""
        left, self._levels[count:] = self._levels[count:], ()
        for clip, _ in left:
            if clip is not None and all(clip is not each for each, _ in self._levels):
                clip.close()

    # Objects

    def _made(self, result, prepared, record):
        self._objects[result] = prepared
        if prepared is None and not self.as_windows:
            return
        self.slots.make(result, record)

    def _fit_pen(self, handle):
        """Select a pen of the size that it has now.

        Windows writes it once, in the size that it has where it is made. A WMF has no transforms, so it takes another
        object after each that changes the size.
        """
        maker = self._makers.get(handle)
        if maker is None:
            return
        record = maker()
        self._outlined = record is NO_PEN
        if record == self._shown.get("pen"):
            return
        self._show(handle, record)
        self._shown = self._shown | {"pen": record}

    @contextmanager
    def own_objects(self):
        """Draw with what the WMF has selected, whatever the pen and the brush of the EMF are."""
        kept = self._pen, self._brush, self._own_objects
        self._pen, self._brush, self._own_objects = None, None, True
        try:
            yield
        finally:
            self._pen, self._brush, self._own_objects = kept

    def _fit_brush(self, *, opaque):
        """Select a brush whose pattern starts where that of the EMF does now. A WMF can't set its origin."""
        record = self._moved(self._state.brush, opaque=opaque)
        if record == self._shown.get("brush"):
            return
        if record is None:
            self.write(fixed.SelectObject(self.slots[self._brush]))
        else:
            self._show(self._brush, record)
        self._shown = self._shown | {"brush": record}

    def overflows(self, points):
        """Whether GDI has no numbers for one of these points, so that it draws something else, or a part of it."""
        m11, m12, m21, m22, dx, dy = self.mapping.device_world
        return any(max(abs(x * m11 + y * m21 + dx), abs(x * m12 + y * m22 + dy)) >= FARTHEST for x, y in points)

    def _moved(self, brush, *, opaque):
        """A record for a brush with its pattern moved to its origin, or None if it is the same without that."""
        indexed = self._indexed(brush.pattern)
        if not (indexed or any(self._state.brush_origin)) or brush.style in (BS_SOLID, BS_NULL) or not brush.realizable:
            return None
        width, height = (8, 8) if brush.pattern is None else (brush.pattern.width, brush.pattern.height)
        if width * height > self.max_bitmap_pixels:
            self.lose("A WMF has no origin for the pattern of a brush, and it is too large to be moved")
            return None
        places = [(x, y) for y in range(height) for x in range(width)]
        color_at = self._painter().brush_color_at
        here = [color_at(*place, brush, opaque=opaque) for place in places]
        x, y = self._state.brush_origin
        if not indexed and here == [color_at(across + x, down + y, brush, opaque=opaque) for across, down in places]:
            return None
        if None in here:
            self._pictured = True  # No brush of a WMF has a pattern of some pixels only.
            return None
        pixels = RGBBitmap(width, height, b"".join(map(bytes, here)))
        return self._dib_brush(BS_DIBPATTERN, compact(pixels), 0)

    def _show(self, handle, record):
        if (slot := self._slot_for(handle, record)) is not None:
            self.write(fixed.SelectObject(slot))

    def _slot_for(self, handle, record):
        """The slot of what stands for an object at the moment."""
        if handle is not None and handle.kind == "brush" and record == self._first.get(handle):
            return self.slots[handle]
        slot = self.slots.get((handle, record))
        return self.slots.make((handle, record), record) if slot is None else slot

    def _apply_create_pen(self, call, prepared, result):
        a = call.kwargs
        style = PEN_STYLES.get(a["style"], pen_style(a["style"]))

        def maker():
            width = self.places.pen_width(a["width"])
            if (
                not self.as_windows
                and self.places.widest(a["width"]) > 1
                and style != PS_NULL
                and (
                    self.places.distorts(a["width"])
                    and style != PS_INSIDEFRAME
                    # What stands for a turned rectangle has round corners with the pens of a WMF.
                    or self.mapping.rotated
                    and self._drawing == "rectangle"
                )
            ) or (width > MOST and not self.as_windows and style != PS_NULL):
                return NO_PEN
            return fixed.CreatePenIndirect(style, width, 0, a["color"])

        self._make(result, prepared, maker, call.kwargs)

    def _make(self, result, prepared, maker, arguments):
        if not self.as_windows:
            self._makers[result] = maker
            self._pens[result] = arguments
            self._first[result] = maker()
        self._made(result, prepared, maker())

    def _pen_brush(self, handle):
        """The brush that draws as a pen does."""
        a = self._pens[handle]
        style = a.get("brush_style", BS_SOLID)
        if a.get("bitmap") is not None:
            return self._dib_brush(BS_PATTERN if style == BS_PATTERN else BS_DIBPATTERN, a["bitmap"], a["color"])
        return fixed.CreateBrushIndirect(style, a["color"], a.get("hatch", 0) & 0xFFFF)

    def _apply_ext_create_pen(self, call, prepared, result):
        a = call.kwargs
        geometric = a["style"] & PS_GEOMETRIC
        style = PEN_STYLES.get(a["style"] & 0xF, a["style"] & 0xF)
        color = a["color"]
        if a["brush_style"] == BS_NULL:
            style, color = PS_NULL, 0
        elif a["brush_style"] not in (BS_SOLID, BS_HATCHED):
            color = colorref(self._state.text_color) if self.as_windows else 0
        own_dashes = (
            not (geometric or self.as_windows)
            and style != a["style"] & 0xF
            and prepared is not None
            and prepared.pattern
        )
        solid = a["style"] & 0xF in (PS_SOLID, PS_INSIDEFRAME) and a["brush_style"] == BS_SOLID
        round_ends = not a["style"] & 0xFF00

        def maker():
            width = self.places.pen_width(a["width"]) if geometric else 0
            if own_dashes and style != PS_NULL:
                return NO_PEN
            if (
                not self.as_windows
                and geometric
                and style != PS_NULL
                and not (
                    solid
                    and (
                        self.places.widest(a["width"]) < 2
                        # The corners of a rectangle are round only with an extended pen.
                        or (round_ends and self._drawing != "rectangle" or self._drawing == "ellipse")
                        and not self.places.distorts(a["width"])
                    )
                )
            ):
                return NO_PEN
            if width > MOST and not self.as_windows:
                return NO_PEN
            return fixed.CreatePenIndirect(style, low_word(width) if self.as_windows else width, 0, color)

        self._make(result, prepared, maker, call.kwargs)

    def _apply_create_brush(self, call, prepared, result):
        a = call.kwargs
        style, hatch = a["style"], a["hatch"]
        # Those from 8 on take the colour of the text or of the background when they are used.
        if style == BS_HATCHED and (hatch in (6, 7) or self.as_windows and hatch > 7):
            style = BS_SOLID
        self._made(result, prepared, fixed.CreateBrushIndirect(style, a["color"], hatch & 0xFFFF))

    def _apply_create_dib_pattern_brush(self, call, prepared, result):
        a = call.kwargs
        if prepared is None:
            self._objects[result] = None
            return
        header = DIBHeader.read(self.record.bitmap_info) if self.as_windows else None
        if self.as_windows and header.size < 40:
            self._objects[result] = prepared
            return
        if self.as_windows and self.record.usage == DIB_PAL_COLORS and header.compression == Compression.BITFIELDS:
            self._made(result, prepared, None)  # It has a place, but nothing makes it.
            return
        if not (prepared.realizable or self.as_windows):
            self._made(result, prepared, fixed.CreateBrushIndirect(BS_NULL, 0, 0))  # It paints nothing.
            return
        record = self._dib_brush(a["style"], a["bitmap"], a["color_usage"])
        if self._indexed(prepared.pattern):
            self._first[result] = record
        self._made(result, prepared, record)

    def _dib_brush(self, style, bitmap, usage):
        layout = read_pattern_dib(bitmap, color_usage=usage)
        if self._indexed(layout) and style != BS_PATTERN:
            # Other readers take the indices for colours, and LibreOffice then draws nothing of the whole file.
            bitmap, usage = compact(layout.with_palette(self._state.palette.colors()).decode()), 0
        elif layout.depth in (16, 32):
            bitmap, usage = encode_dib24(layout.decode()), 0
        return variable.DibCreatePatternBrush(style, usage, bitmap)

    def _indexed(self, pattern):
        """Whether the colours of a pattern are those that the palette has when it is drawn."""
        return not self.as_windows and getattr(pattern, "color_usage", 0) == DIB_PAL_COLORS and pattern.depth <= 8

    def _apply_create_pattern_brush(self, call, prepared, result):
        if self.as_windows:
            # It keeps the bits as they are, whatever their depth is, and gives them two colours.
            info, bits = self.record.bitmap_info, self.record.bits
            size = DIBHeader.read(info).image_size or len(bits)
            sizes = pack("<I", 40) + info[4:20] + pack("<I", size) + info[24:40]
            data = b"".join((sizes, bytes(4), b"\xff\xff\xff\0", bits))
            self._made(result, prepared, variable.DibCreatePatternBrush(3, 0, BitmapData("dib", data)))
            return
        layout = read_bitmap16(call.kwargs["bitmap"], native_pattern=True, max_pixels=self.max_bitmap_pixels)
        self._made(result, prepared, _device_pattern(layout.device_bitmap()))

    def _apply_create_font(self, call, prepared, result):
        font = font_record(call.kwargs["font"])
        form = sized(font, self.places, as_windows=self.as_windows)
        if not self.as_windows:  # A text selects another font if this one doesn't fit it.
            height, width = (max(LEAST, min(size, MOST)) for size in (form.height, form.width))
            form = replace(form, height=height, width=width)
        record = variable.CreateFontIndirect(form)
        if not self.as_windows:
            self._fonts[result] = font
            self._first[result] = record
        self._made(result, prepared, record)

    def fitting_font(self):
        """The font that has the size and the turn of the selected one under the transform of the moment.

        The second result is that of ``font_form``, and the third tells what this font lacks.
        """
        font = self._fonts.get(self._font) or stock_font(self._stock.get(self._font), self.units)
        own = self._font not in self._stock and self._font is not None
        simple = sized(font, self.places, as_windows=self.as_windows) if own else font
        lost = []
        form, along = font_form(font, simple, self._text_preparation(), self.places, lost.append)
        return form, along, lost

    def show_font(self, form):
        """Select this font in the WMF for the one that the DC has."""
        first = self._first.get(self._font) or variable.CreateFontIndirect(stock_font(None, self.units))
        record = variable.CreateFontIndirect(form)
        if record != self._shown.get("font", first):
            self._show(self._font, record)
            self._shown = self._shown | {"font": record}

    def _apply_create_palette(self, call, prepared, result):
        palette = call.kwargs["palette"]
        if self.as_windows:  # It is written when it is selected.
            self._objects[result] = prepared
            if prepared is not None:
                self._unsized.append(prepared)
            return
        entries = palette.entries if palette is not None else ()
        self._made(result, prepared, variable.CreatePalette(Palette(entries=entries)))

    def _apply_get_stock_object(self, call, prepared, result):
        self._objects[result] = prepared
        self._stock[result] = index = call.kwargs["index"]
        if index in STOCK_FONTS and not self.as_windows:
            self._first[result] = variable.CreateFontIndirect(stock_font(index, self.units))

    def _stock_slot(self, index):
        """The slot of a stock object, which the file has to make as any other."""
        if index in self.slots:
            return self.slots[index]
        if index == DEFAULT_PALETTE and fixed.SelectPalette not in self.unwritten:
            record = self._default_palette_record()
        else:
            stretch = self._outer_stretch if self.unwritten else self.places.stretch if self.as_windows else (1, 1)
            record = stock_record(index, self.units, stretch, as_windows=self.as_windows)
        return None if record is None else self.slots.make(index, record)

    def _default_palette_record(self):
        return variable.CreatePalette(Palette(entries=self._default_palette.entries))

    def _slot_of(self, handle):
        return self._stock_slot(self._stock[handle]) if handle in self._stock else self.slots.get(handle)

    def _apply_select_object(self, call, prepared, result):
        super()._apply_select_object(call, prepared, result)
        handle = call.kwargs["handle"]
        if not self.as_windows and self.is_null_object(handle):
            return  # What was selected before stays, as GDI couldn't make this one.
        slot = self._slot_of(handle)
        if slot is not None:
            self.write(fixed.SelectObject(slot))
        if handle.kind == "pen":
            self._pen = handle
            self._shown = self._shown | {"pen": self._first.get(handle)}
        elif handle.kind == "brush":
            self._brush = None if handle in self._stock else handle
            self._shown = self._shown | {"brush": None}
        elif handle.kind == "font":
            self._font = handle
            self._shown = self._shown | {"font": self._first.get(handle)}

    def _apply_select_palette(self, call, prepared, result):
        before, handle = self._state.palette, call.kwargs["handle"]
        super()._apply_select_palette(call, prepared, result)
        if self.as_windows:
            if not self._show_palette(handle) and not self.changes_palette:
                self._state.palette = before  # The last one written isn't selected again, even after a RestoreDC.
            return
        slot = self._slot_of(handle)
        if slot is not None:
            self.write(fixed.SelectPalette(slot))

    def _show_palette(self, handle):
        """Windows makes a palette each time that it takes the place of another, and deletes that one.

        It does nothing for the last one that it wrote.
        """
        key = None if self._stock.get(handle) == 15 else handle
        if self.changes_palette or key == self._palette or self._objects.get(handle) is None:
            return False
        before, self._palette = self._palette, key
        if key is None:
            slot = self.slots.make(DEFAULT_PALETTE, self._default_palette_record())
        elif key in self.slots:
            slot = self.slots[key]
        else:
            slot = self.slots.make(
                key, variable.CreatePalette(Palette(entries=self.written_entries(self._objects[handle])))
            )
        self.write(fixed.SelectPalette(slot))
        old = self.slots.pop(15 if before is None else before, None)
        if old is not None:
            self.slots.free(old)
        return True

    def written_entries(self, palette):
        entries = tuple(palette.entries)
        if any(other is palette for other in self._unsized):
            entries += (255, 255, 255, 0), (0, 0, 0, 0)  # For some reason, but not if its size has changed.
        return entries

    @property
    def _palette_shown(self):
        return not self.as_windows or self._state.palette is self._objects.get(self._palette)

    def _apply_realize_palette(self, call, prepared, result):
        self.write(fixed.RealizePalette())

    def _apply_set_palette_entries(self, call, prepared, result):
        super()._apply_set_palette_entries(call, prepared, result)
        update = call.kwargs["palette"]
        if self._palette_shown:
            self.write(variable.SetPalEntries(Palette(update.start, update.entries)))

    def _apply_resize_palette(self, call, prepared, result):
        super()._apply_resize_palette(call, prepared, result)
        self._unsized = [palette for palette in self._unsized if palette is not self._state.palette]
        if self._palette_shown:
            self.write(fixed.ResizePalette(call.kwargs["count"]))

    def _forget(self, handle):
        for known in (self._makers, self._first, self._pens, self._fonts):
            known.pop(handle, None)
        self.slots.delete_all(handle)

    def _apply_delete_object(self, call, prepared, result):
        self._forget(call.kwargs["handle"])
        super()._apply_delete_object(call, prepared, result)

    @contextmanager
    def _no_pen(self):
        """Draw without the pen that is selected."""
        selected, self._pen, self._penless = self._pen, None, True
        self.write(fixed.SelectObject(self._stock_slot(NULL_PEN)))
        try:
            yield
        finally:
            slot = self._slot_of(selected) if selected is not None else None
            self.write(fixed.SelectObject(self._stock_slot(BLACK_PEN) if slot is None else slot))
            self._pen, self._penless = selected, False
            self._shown = self._shown | {"pen": self._first.get(selected)}
