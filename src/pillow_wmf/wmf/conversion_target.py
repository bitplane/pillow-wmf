"""The DC that an EMF plays into to become a WMF."""

from contextlib import contextmanager, nullcontext
from dataclasses import replace
from fractions import Fraction
from math import ceil, cos, floor, isfinite, radians, sin
from struct import pack

from ..binary import FieldError, ResourceLimitError
from ..bitmap import RGBBitmap, encode_dib24, read_pattern_dib
from ..bitmap16 import read_bitmap16
from ..budget import GeometryBudget
from ..clip import ClipRegion, RegionMask
from ..constants import (
    BS_DIBPATTERN,
    BS_HATCHED,
    BS_NULL,
    BS_PATTERN,
    BS_SOLID,
    GM_ADVANCED,
    PS_GEOMETRIC,
    PS_INSIDEFRAME,
    PS_NULL,
    PS_SOLID,
    R2_NOP,
    RGN_AND,
    RGN_DIFF,
    WINDING,
)
from ..dib_header import Compression, DIBHeader
from ..ellipse import BoxFigures
from ..emf.dib import DIB_PAL_COLORS
from ..gdi import Call
from ..geometry import Curves, DevicePath
from ..limits import DEFAULT_LIMITS
from ..mapping import Mapping, round_half_away
from ..numeric import float32
from ..objects import BitmapData
from ..paint import uses_brush
from ..palette import colorref
from ..raster import RasterContext
from ..raster_state import RecordedPath, pen_style
from ..surface import Surface
from ..transfer import TRANSFER_CALLS
from . import bitmaps, fixed, variable
from .adapters import font_record, region_record
from .bindings import RECORDS
from .conversion_bitmaps import Transfers, compact
from .conversion_clip import ROWS, FineClips
from .conversion_dashes import dashes
from .conversion_objects import (
    BLACK_PEN,
    NULL_PEN,
    PEN_STYLES,
    STOCK_FONTS,
    Slots,
    font_form,
    sized,
    stock_font,
    stock_record,
)
from .conversion_reach import LEAST, MANY, MOST, cut_area, cut_line, end_within_reach, in_parts, low_word, reached
from .conversion_text import Texts
from .conversion_units import FARTHEST, LARGEST_CLIP, Places, Units
from .objects import Palette
from .recorder import _device_pattern, _region

LARGEST_UNIT = 32000
KEPT_STATE = frozenset(
    (
        "set_background_mode",
        "set_polygon_fill_mode",
        "set_rop2",
        "set_stretch_mode",
        "set_text_alignment",
        "set_text_color",
        "set_background_color",
        "set_mapper_flags",
        "set_text_character_extra",
    )
)
FLAT_CAP = 2  # PS_ENDCAP_FLAT, as a pen of the state numbers it.
MITER_JOIN = 2  # PS_JOIN_MITER, likewise.
DASHED = range(PS_SOLID + 1, PS_NULL)  # The pen styles that have dashes.
DASHES = 24  # Their patterns repeat after this many pixels, or a part of it.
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
EXTENDING = "line_to", "polyline_to", "poly_bezier_to", "arc_to", "angle_arc"  # They go on with a pen's dashes.
FILL_RECORDS = tuple(set(PEN_RECORDS) - {fixed.LineTo, variable.Polyline, fixed.Arc}) + (fixed.PaintRegion,)
# Those with a pen or a brush that change nothing else, so that one in the mode R2_NOP does nothing.
ROP2_RECORDS = tuple(set(PEN_RECORDS) - {fixed.LineTo}) + (fixed.PaintRegion, fixed.FillRegion)
TRANSFER_RECORDS = fixed.PatBlt, bitmaps.DibBitBlt, bitmaps.DibStretchBlt, bitmaps.StretchDib


class Target(RasterContext):
    """The DC that the EMF plays into. It follows the DC's state, and drawing writes records."""

    def __init__(self, mode, device, header, *, as_windows, fonts, fineness, origin=(0, 0)):
        self._start(
            Surface(1, 1, (255, 255, 255)),
            DEFAULT_LIMITS,
            GeometryBudget.within(DEFAULT_LIMITS, *device.pixels),
            fonts,
            False,
        )
        self.units = Units(mode, device, header, as_windows=as_windows, fineness=fineness, origin=origin)
        self.as_windows = as_windows
        self._ended = False  # What a comment held has just been played.
        self.unwritten = ()  # Kinds of records that Windows leaves out here.
        self.nested = 0  # How many metafiles within one another play at the moment.
        self._outer_clips = []  # The meta regions of metafiles within the EMF, as they start.
        self._outer_stretch = self._outer_origin = None  # Of the transform that the last of them starts in.
        self.device_bits = False  # The bitmap comes from SetDIBitsToDevice.
        self.lose = None  # Set by the player.
        self.lost = None  # The first thing that it was told.
        self.too_far = False  # Some number was too large for a WMF.
        self._page_box = None  # The pixels of the picture.
        self.ground = None  # What it shows so far.
        self.place = None  # The number of the record that is played, unless that is in a metafile within the EMF.
        self._state.mapping = Mapping.pixels(
            device=self.units.screen, graphics_mode=GM_ADVANCED, surface_width=self.units.screen.pixels[0]
        )
        self.records = []
        self.slots = Slots(self.write)
        self.transfers = Transfers(self)
        self.texts = Texts(self)
        self._stock = {}
        self._palette, self._unsized, self.changes_palette = None, [], False
        self._pen = None  # The handle of the pen that is selected.
        self._own_objects = False  # The WMF has others selected than the EMF.
        self._brush = None  # Likewise, but None for a stock brush, which has no pattern.
        self._font = None
        self._makers = {}  # What gives the record for the pen of a handle under the transform of the moment.
        self._pens = {}  # The arguments that they were made of.
        self._fonts = {}  # The fonts of handles in logical units.
        self._first = {}  # The records that they were made with.
        self._shown = {}  # The records of the pen and the font that the WMF has selected.
        self._drawing = None  # The name of the call.
        self._flat = False  # The figure is a line.
        self.fine_clips = FineClips(self) if fineness >= 2 * ROWS else None
        self._clip_edges = {}, {}  # Where the edges of clips are in 28.4, by the pixels they became.
        self._outlined = False  # The WMF can't have the pen that the last record needs, so it takes its outlines.
        self.position = None  # The current position that the records so far give the WMF.

    @property
    def places(self):
        """Where the points of the EMF are now."""
        return Places(self.units, self.mapping)

    def show_page(self, header):
        """The clip box that a picture of the frame has as it starts. It is None for an empty one."""
        self._page_box = self.units.page_box(header)
        return self.get_clip_box()

    @property
    def _bounds(self):
        return self._page_box or LARGEST_CLIP

    def invoke(self, call):
        self._outlined = self._flat = False
        self._drawing = call.name
        before = None if self.as_windows or self._pen not in self._makers else self._state.snapshot()
        start = len(self.records)
        result = super().invoke(call)
        if self._outlined:
            self._outlined = False
            if not self._outline(call, before):  # GDI doesn't fill it either.
                self.records[start:] = [each for each in self.records[start:] if not isinstance(each, PEN_RECORDS)]
        return result

    def _outline(self, call, state):
        """Fill the outlines of what a pen draws that no pen of a WMF does. False where it reaches too far for GDI."""
        if call.name in ("stroke_path", "stroke_and_fill_path"):
            calls = ()
            if call.name == "stroke_and_fill_path" and state.path:
                state.path = RecordedPath((commands, True) for commands, _ in state.path)
        else:
            calls = Call("begin_path", ()), call, Call("end_path", ())
        if not state.pen.geometric and state.pen.pattern:
            self._draw_dashes(calls, state, extend=call.name in EXTENDING)
            return True
        if call.name == "rectangle" and not state.pen.geometric:
            state.pen = replace(state.pen, geometric=True, join=MITER_JOIN)  # Only a path rounds its corners.
        if self._flat:
            state.pen = replace(state.pen, cap=FLAT_CAP)
        context = RasterContext.measuring(state, fonts=self.fonts)
        try:
            for each in calls:
                context.invoke(each)
            painter = context._painter()
            if not painter.strokes(state.path_figures(close=False)):
                return False
            if not painter.widens():
                return True
            context.invoke(Call("widen_path", ()))
        except ResourceLimitError:
            self.lose("The outline that this pen draws has too many points")
            return True
        figures = [self.places.figure(figure, close=True) for figure in state.path_figures(close=True)]
        # The same one again adds nothing, and tiny dashes have thousands of them.
        figures = [figure for figure in dict.fromkeys(figures) if len(figure) > 2]
        if not figures:
            return True
        self.write(fixed.SaveDC())
        self.write(fixed.SetPolyFillMode(WINDING))
        moved = state.pen.brush and self._moved(state.pen.brush, opaque=False)
        self._show(self._pen, moved or self._pen_brush(self._pen))
        if self._flat:
            self.write(fixed.SelectObject(self._stock_slot(NULL_PEN)))
        with self.own_objects():
            self._polygons(figures)
        self.write(fixed.RestoreDC(-1))
        return True

    def _draw_dashes(self, calls, state, *, extend):
        """Draw the dashes of a thin pen one by one."""
        context = RasterContext.measuring(state, fonts=self.fonts)
        for each in calls:
            context.invoke(each)
        position = self._state.use_pen() if extend else 0
        lines = []
        for path in state.path_figures(close=False):
            pieces, position = dashes(path.flattened().vertices, state.pen.pattern, position, self._bounds)
            lines += pieces
            self._state.dash, position = (self._state.pen, position), 0
        if not lines:
            return
        self.write(fixed.SaveDC())
        self._show(self._pen, fixed.CreatePenIndirect(PS_SOLID, 0, 0, self._pens[self._pen]["color"]))
        with self.own_objects():
            for line in lines:
                self._polyline(map(self.places.whole, line))
        self.write(fixed.RestoreDC(-1))

    # Writing

    def write(self, record):
        """Add a record. Windows leaves out what is too far away for one."""
        try:
            if isinstance(record, self.unwritten):
                return False
            if not self.as_windows and self._state.rop2 == R2_NOP and isinstance(record, ROP2_RECORDS):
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
        return True

    def _prepare_effect(self, call):
        if call.name in TRANSFER_CALLS:
            return None
        return super()._prepare_effect(call)

    def _apply_state_call(self, call, prepared, result):
        super()._apply_state_call(call, prepared, result)
        if call.name in KEPT_STATE and (self.as_windows or call.name != "set_text_character_extra"):
            record = RECORDS[call.name]
            value, *_ = call.kwargs.values()
            if self.as_windows and self.nested and record is fixed.SetMapperFlags:
                return
            size = 0xFFFFFFFF if call.name in ("set_text_color", "set_background_color", "set_mapper_flags") else 0xFFFF
            self.write(record(value & size))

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
        yield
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

    def _moved(self, brush, *, opaque):
        """A record for a brush with its pattern moved to its origin, or None if it is the same without that."""
        if not any(self._state.brush_origin) or brush.style in (BS_SOLID, BS_NULL) or not brush.realizable:
            return None
        width, height = (8, 8) if brush.pattern is None else (brush.pattern.width, brush.pattern.height)
        if width * height > self.max_bitmap_pixels:
            self.lose("A WMF has no origin for the pattern of a brush, and it is too large to be moved")
            return None
        places = [(x, y) for y in range(height) for x in range(width)]
        color_at = self._painter().brush_color_at
        here = [color_at(*place, brush, opaque=opaque) for place in places]
        x, y = self._state.brush_origin
        if here == [color_at(across + x, down + y, brush, opaque=opaque) for across, down in places]:
            return None
        if None in here:
            self.lose("A WMF has no origin for the pattern of a brush, and none without a background can be moved")
            return None
        pixels = RGBBitmap(width, height, b"".join(map(bytes, here)))
        return self._dib_brush(BS_DIBPATTERN, compact(pixels), 0)

    def _show(self, handle, record):
        self.write(fixed.SelectObject(self._slot_for(handle, record)))

    def _slot_for(self, handle, record):
        """The slot of what stands for an object at the moment."""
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
                    self.places.warped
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
                        and not self.places.warped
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
        self._made(result, prepared, self._dib_brush(a["style"], a["bitmap"], a["color_usage"]))

    def _dib_brush(self, style, bitmap, usage):
        layout = read_pattern_dib(bitmap, color_usage=usage)
        if layout.depth in (16, 32):
            bitmap, usage = encode_dib24(layout.decode()), 0
        return variable.DibCreatePatternBrush(style, usage, bitmap)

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
        if index == 15 and fixed.SelectPalette not in self.unwritten:
            record = variable.CreatePalette(Palette(entries=self._default_palette.entries))
        else:
            stretch = self._outer_stretch if self.unwritten else self.places.stretch if self.as_windows else (1, 1)
            record = stock_record(index, self.units, stretch, as_windows=self.as_windows)
        return None if record is None else self.slots.make(index, record)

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
            slot = self.slots.make(15, variable.CreatePalette(Palette(entries=self._default_palette.entries)))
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

    # Saved DCs

    def _capture_saved_state(self):
        return super()._capture_saved_state(), self._pen, self._brush, self._font, self._shown, self.position

    def _restore_saved_state(self, state):
        state, self._pen, self._brush, self._font, self._shown, self.position = state
        super()._restore_saved_state(state)

    @property
    def clip_bytes(self):
        return 0

    def start_nested(self):
        """A metafile within the EMF starts from a state of its own. Windows doesn't write all of it."""
        self.place = None
        self.nested += 1
        if self.as_windows:
            self.write(fixed.SetMapMode(self.units.mode))
            self.write(fixed.SaveDC())
            self.slots.forget_stock()
            self._outer_stretch, self._outer_origin = self.places.stretch, self.places.at(0, 0)
            self.unwritten = (
                fixed.SelectClipRegion,
                fixed.IntersectClipRect,
                variable.CreatePalette,
                fixed.SelectPalette,
                fixed.SetTextCharExtra,
                fixed.SetMapperFlags,
            )

    def end_nested(self, handles):
        self._ended = self.as_windows
        self.nested -= 1
        if self.as_windows:
            self.write(fixed.RestoreDC(-1))
        for handle in handles:
            self._forget(handle)

    def _apply_save_dc(self, call, prepared, result):
        self.write(fixed.SaveDC())

    def _apply_restore_dc(self, call, prepared, result):
        level = call.kwargs["saved_dc"]
        # From the last one, as the DC of whoever plays the WMF can have saved states already.
        level -= len(self._saved) + 1 if level > 0 else 0
        if self._ended:
            level = -1
        self._ended = False
        self.write(fixed.RestoreDC(level))

    # Lines and figures

    def _places(self, points, **how):
        """Where the points of a figure go. One that GDI can't convert takes numbers of the point before it."""
        if self.mapping.converts(points):
            return self.places.all(points)
        return tuple(map(self.places.whole, self._mapped_path(points, **how)))

    def _polyline(self, points):
        points = tuple(points)
        if self.as_windows or reached(*points):
            if len(points) > MANY and not self.as_windows and self._state.pen.style not in DASHED:
                for first in range(0, len(points) - 1, MANY - 1):
                    self.write(variable.Polyline(points[first : first + MANY]))
                return
            self.write(variable.Polyline(points))
            return
        if not self._cuts(points):
            return
        dashed = self._state.pen.style in DASHED and self._has_room(DASHES)
        for piece in cut_line(points, float(DASHES * self.units.per_pixel[0]) if dashed else 0):
            self.write(variable.Polyline(piece))

    def _cuts(self, *figures):
        """Whether figures can be cut to what a WMF reaches. It asks for coarser units if the pen would show where."""
        most = FARTHEST * max(self.units.per_pixel)
        if any(abs(value) >= most for figure in figures for point in figure for value in point):
            self.lose("This figure goes farther out than GDI has numbers for")
            return False
        if not self._has_room(self.places.widest(self._pens.get(self._pen, {}).get("width", 0)) // 2 + 1):
            self.too_far = True
        return True

    def _has_room(self, pixels):
        """Whether a WMF has numbers for places this far outside the picture."""
        left, top, right, bottom = self._bounds
        box = self.units.box(left - pixels, top - pixels, right + pixels, bottom + pixels)
        return reached(box)

    def _recorded(self, call, prepared, result):
        """Whether an open path takes the figure."""
        if not self._state.recording_path:
            return False
        getattr(RasterContext, f"_apply_{call.name}")(self, call, prepared, result)
        return True

    def _move(self, x, y):
        if self.write(fixed.MoveTo(y=y, x=x)):
            self.position = x, y

    def _apply_move_to(self, call, prepared, result):
        super()._apply_move_to(call, prepared, result)
        # Windows starts a metafile within the EMF at the origin of what surrounds it.
        place = self._outer_origin if self.unwritten else self.places.at(**call.kwargs)
        # What draws from a place too far away writes it, or loses it.
        reached = self.as_windows or all(-0x8000 <= value <= 0x7FFF for value in place)
        if not self._state.recording_path and place != self.position and reached:
            self._move(*place)

    def _start_place(self):
        logical = self._state.current.logical
        return self.places.end(self._start_point()) if logical is None else self.places.at(*logical)

    def _starts_or_goes_too_far(self, *points):
        return not self.as_windows and not reached(self._start_place(), *points)

    def started(self, start=None):
        """Move the WMF's position to where the EMF's is, unless it is there."""
        start = start or self._start_place()
        if start != self.position:
            self._move(*start)
        return start

    def _apply_line_to(self, call, prepared, result):
        if self._recorded(call, prepared, result):
            return
        a = call.kwargs
        x, y = self.places.at(a["x"], a["y"])
        if self._starts_or_goes_too_far((x, y)):
            self._polyline((self._start_place(), (x, y)))
        else:
            self.started()
            if self.write(fixed.LineTo(y=y, x=x)):
                self.position = x, y
        self._state.drawn_to(a["x"], a["y"])

    def _apply_polyline(self, call, prepared, result):
        if not self._recorded(call, prepared, result):
            self._polyline(self._places(call.kwargs["points"], polyline=True))

    def _apply_poly_polyline(self, call, prepared, result):
        if not self._recorded(call, prepared, result):
            for points in call.kwargs["polylines"]:
                self._polyline(self._places(points, polyline=True))

    def _apply_polygon(self, call, prepared, result):
        if not self._recorded(call, prepared, result):
            points = self._places(call.kwargs["points"])
            if self.as_windows or len(points) < MANY and reached(*points):
                self.write(variable.Polygon(points))
            else:
                self._polygons((points,))

    def _apply_poly_polygon(self, call, prepared, result):
        if not self._recorded(call, prepared, result):
            self._polygons(map(self._places, call.kwargs["polygons"]))

    def _polygons(self, figures):
        figures = tuple(
            figure if figure[:1] == figure[-1:] and len(figure) > 1 else figure + figure[:1]
            for figure in figures
            if figure
        )
        within = self.as_windows or all(reached(*figure) for figure in figures)
        if self.as_windows or within and all(len(figure) <= MANY for figure in figures):
            if figures:
                self.write(variable.PolyPolygon(figures))
            return
        # The area is cut, and then the outline, which has no line along the cut.
        if not within and not self._cuts(*figures):
            return
        areas = [part for area in map(cut_area, figures) for part in in_parts(area) if len(part) > 2]
        outlined = not self._own_objects and self._state.pen.style != PS_NULL
        if areas:
            with self._no_pen() if outlined else nullcontext():
                self.write(variable.PolyPolygon(tuple((*area, area[0]) for area in areas)))
        for figure in figures if outlined else ():
            self._polyline(figure)

    def _apply_poly_bezier(self, call, prepared, result):
        if not self._recorded(call, prepared, result):
            self._polyline(self.places.figure(DevicePath(Curves(self._mapped_path(call.kwargs["points"])))))

    def _apply_polyline_to(self, call, prepared, result):
        points = call.kwargs["points"]
        if self._recorded(call, prepared, result) or not points:
            return
        places = self._places(points, opened=False)
        if self._starts_or_goes_too_far(*places):
            self._polyline((self._start_place(), *places))
            self._state.drawn_to(*points[-1])
            return
        start = self.started()
        if self.as_windows and start != self.position:  # It is too far away.
            return
        self.write(fixed.LineTo(y=places[0][1], x=places[0][0]))
        self._polyline(places)
        self._move(*places[-1])
        self._state.drawn_to(*points[-1])

    def _apply_poly_bezier_to(self, call, prepared, result):
        points = call.kwargs["points"]
        if self._recorded(call, prepared, result) or not points:
            return
        curve = DevicePath(Curves((self._start_point(), *self._mapped_path(points))))
        places = self.places.figure(curve)
        self._polyline(places)
        self._state.drawn_to(*points[-1])

    def _apply_poly_draw(self, call, prepared, result):
        """``_stroke_paths`` gets the figures."""
        super()._apply_poly_draw(call, prepared, result)
        points = call.kwargs["points"]
        if self.as_windows and not self._state.recording_path and points:
            self._state.drawn_to(*points[-1])  # Also where GDI is back at the start of a closed figure.

    def _stroke_paths(self, paths, *, miter=False, extend=False):
        if self._state.recording_path:
            super()._stroke_paths(paths, miter=miter, extend=extend)
            return
        for path in paths:
            self._polyline(self.places.figure(path))

    def _apply_set_pixel(self, call, prepared, result):
        a = call.kwargs
        x, y = self.places.at(a["x"], a["y"])
        if self.as_windows or reached((x, y)):
            self.write(fixed.SetPixel(a["color"], y=y, x=x))

    def _apply_ext_flood_fill(self, call, prepared, result):
        a = call.kwargs
        x, y = self.places.at(a["x"], a["y"])
        if self.as_windows or reached((x, y)):  # It fills nothing from outside.
            self.write(fixed.ExtFloodFill(a["mode"], a["color"], y=y, x=x))

    # Boxes

    def _thin_box(self, name, a):
        """The box of a figure whose edges are not simply the nearest pixels, or None.

        They are rounded up with a pen of one pixel around a rectangle and without a pen. A pen that stays inside
        the box draws the pixels whose middle its line reaches.
        """
        pen = self._painter().realized_pen
        inside = self._state.pen.style == PS_INSIDEFRAME and not pen.cosmetic
        thin = pen.cosmetic and (name == "rectangle" or self._state.pen.style == PS_NULL)
        figure = BoxFigures(self._state).figure(name, a, pen) if (thin or inside) and not self.as_windows else None
        if figure is None:
            return None
        edges = figure.box.pixels
        if inside:
            if figure.covered or not figure.box.advanced:
                return None
            left, top, right, bottom = figure.box.advanced
            across, down = (max(axis) for axis in zip(*pen.vertices, strict=True))
            edges = -(across - left >> 4), -(down - top >> 4), (right + across >> 4) + 1, (bottom + down >> 4) + 1
        if inside or self.units.fineness == 1:
            box = self.units.box(*edges)
        else:
            meant = figure.box.advanced
            if meant is None:
                corners = self.mapping.fixed_points(((a["left"], a["top"]), (a["right"], a["bottom"])))
                (left, right), (top, bottom) = map(sorted, zip(*corners, strict=True))
                meant = left, top, right, bottom
            box = [self.units.near(edge, place) for edge, place in zip(edges, meant, strict=True)]
        return dict(zip(("left", "top", "right", "bottom"), box, strict=True))

    @property
    def _clockwise(self):
        m11, m12, m21, m22 = self.mapping.device_world[:4]
        return (self._state.arc_direction == 2) != (m11 * m22 - m12 * m21 < 0)

    @property
    def _dashed_clockwise(self):
        """Whether dashes would start elsewhere around a figure of a WMF, as those run counterclockwise."""
        return not self.as_windows and self._clockwise and self._state.pen.style in DASHED

    def _radials(self, a, box):
        """The ends of an arc in a box of the WMF, which always draws it counterclockwise."""
        ends = [self.places.at(a[f"{end}_x"], a[f"{end}_y"]) for end in ("start", "end")]
        if not self.as_windows:
            middle = Fraction(box["left"] + box["right"], 2), Fraction(box["top"] + box["bottom"], 2)
            ends = [end_within_reach(end, middle) for end in ends]
        return self._ordered(ends)

    def _ordered(self, ends):
        if self._clockwise:
            ends.reverse()
        (start_x, start_y), (end_x, end_y) = ends
        return {"start_x": start_x, "start_y": start_y, "end_x": end_x, "end_y": end_y}

    def _apply_rectangle(self, call, prepared, result):
        if self._recorded(call, prepared, result):
            return
        name, a = call.name, call.kwargs
        pen, wide = self._state.pen, not self._painter().realized_pen.cosmetic
        flat = name == "rectangle" and (a["left"] == a["right"]) != (a["top"] == a["bottom"])
        if flat and wide and pen.style != PS_NULL and not self.as_windows and (self.mapping.rotated or self._outlined):
            self._outlined = self._flat = True  # A line without the round ends that a pen of a WMF has.
            return
        fields = {} if self.mapping.rotated else self._thin_box(name, a) or self.places.figure_box(a)
        far = not self.as_windows and not reached(fields.values())
        # Without its pen, a box is filled up to the edges that the pen was to stay inside of.
        inside = pen.style == PS_INSIDEFRAME and self._pen in self._makers and self._makers[self._pen]() is NO_PEN
        if self.mapping.rotated or far or inside or self._dashed_clockwise:
            self._state.recording_path = True  # A figure of a path is not cut to a pen's width.
            figure = BoxFigures(self._state).figure(name, a, self._painter().realized_pen)
            self._state.recording_path = False
            if figure is None:
                return
            if name == "arc":
                self._polyline(self.places.figure(figure.path))
            else:
                self._polygons((self.places.figure(figure.path, close=True),))
            return
        if name == "round_rect":
            world = self.mapping.device_world
            scales = (Fraction(world[index]) * unit for index, unit in zip((0, 3), self.units.per_pixel, strict=True))
            for field, scale in zip(("ellipse_width", "ellipse_height"), scales, strict=True):
                fields[field] = round_half_away(abs(a[field] * Fraction(scale)))
        elif name in ("arc", "chord", "pie"):
            fields |= self._radials(a, fields)
        self.write(RECORDS[name](**fields))

    _apply_ellipse = _apply_rectangle

    _apply_round_rect = _apply_rectangle

    _apply_arc = _apply_rectangle

    _apply_chord = _apply_rectangle

    _apply_pie = _apply_rectangle

    def _apply_arc_to(self, call, prepared, result):
        if self._recorded(call, prepared, result):
            return
        path = BoxFigures(self._state).arc_to_path(call.kwargs)
        if path is not None:
            self._arc_from_position(path, call.kwargs)

    def _arc_from_position(self, path, a, *, swept=False):
        """A line to an arc and the arc, which a WMF has no single record for."""
        box = {} if self.mapping.rotated else self.places.figure_box(a)
        radials = {}
        if box and swept and not self.as_windows:  # Those of the angles can be far from whole logical points.
            ends = [self.places.whole(end) for end in (path.commands[0][0], path.commands[-1][-1])]
            if ends[0] != ends[1] and abs(self._angle["sweep"]) < 360:
                radials = self._ordered(ends)
            else:
                box = {}  # The ends of an arc don't say how often it goes around, or whether it does.
        elif box:
            radials = self._radials(a, box)
        if not box or self._dashed_clockwise or self._starts_or_goes_too_far(box.values()):
            start = self._start_place() if box else self.started()
            figure = self.places.figure(path)
            if self.as_windows and not swept:
                x, y = self.places.end(path.commands[0][0])
                self.write(fixed.LineTo(y=y, x=x))
                self._polyline(figure)
            else:
                self._polyline((start, *figure))
        else:
            self.started()
            if swept and self.as_windows:  # It draws the arc between whole logical points, as ArcTo does.
                path = BoxFigures(self._state).arc_to_path(a) or path
            x, y = self.places.end(path.commands[0][0])
            self.write(fixed.LineTo(y=y, x=x))
            self.write(fixed.Arc(**box, **radials))
        self._state.ended_at(path.commands[-1][-1])
        if self.as_windows:
            self._state.drawn_to(*self.mapping.text_end(path.commands[-1][-1]))
            self._move(*self.places.at(*self._state.current.logical))

    def _apply_angle_arc(self, call, prepared, result):
        if not self._recorded(call, prepared, result):
            self._angle = call.kwargs
            super()._apply_angle_arc(call, prepared, result)

    def stroke_from_position(self, path):
        if self._state.recording_path:
            super().stroke_from_position(path)
            return
        a = self._angle
        x, y, radius = a["x"], a["y"], a["radius"]
        ends = {}
        for name, angle in (("start", a["start"]), ("end", a["start"] + a["sweep"])):
            angle = radians(angle) if isfinite(angle) else 0.0
            across, up = cos(angle), sin(angle)
            if self.as_windows:  # One more than the nearest where that is negative, for some reason.
                across, up = (floor(radius * float32(ratio) + 0.5) for ratio in (across, up))
                across, up = across + (across < 0), up + (up < 0)
            else:
                across, up = ceil(radius * across), ceil(radius * up)
            ends[f"{name}_x"], ends[f"{name}_y"] = x + across, y - up
        box = {"left": x - radius, "top": y - radius, "right": x + radius, "bottom": y + radius}
        direction, self._state.arc_direction = self._state.arc_direction, 1 if a["sweep"] >= 0 else 2
        self._arc_from_position(path, box | ends, swept=True)
        self._state.arc_direction = direction

    # Paths

    def _apply_stroke_path(self, call, prepared, result):
        if self._completed_path():
            figures, self._state.path = self._state.path_figures(close=False), None
            self._stroke_paths(figures)

    def _apply_stroke_and_fill_path(self, call, prepared, result):
        if self._completed_path():
            figures, self._state.path = self._state.path_figures(close=True), None
            self._polygons(self.places.figure(figure, close=True) for figure in figures)

    def _apply_fill_path(self, call, prepared, result):
        if not self._completed_path():
            return
        if not self._state.path:
            self._state.path = None
            return
        with self._no_pen():
            self._apply_stroke_and_fill_path(call, prepared, result)

    @contextmanager
    def _no_pen(self):
        """Draw without the pen that is selected."""
        selected, self._pen = self._pen, None
        self.write(fixed.SelectObject(self._stock_slot(NULL_PEN)))
        yield
        slot = self._slot_of(selected) if selected is not None else None
        self.write(fixed.SelectObject(self._stock_slot(BLACK_PEN) if slot is None else slot))
        self._pen = selected
        self._shown = self._shown | {"pen": self._first.get(selected)}

    # The clip

    def write_clip(self, clip=None):
        """Write a whole clip, or the one there is, as rectangles: a WMF has no other region that it could combine."""
        clip = self._state.clip if clip is None else clip
        self.write(fixed.SelectClipRegion(0))
        for record in self._clip_records(clip):
            self.write(record)

    def _own_clip(self, clip):
        """The clip that Windows writes: in a metafile within the EMF, without the clip it was started in."""
        return replace(clip, meta=None) if any(clip.meta is outer for outer in self._outer_clips) else clip

    def _clip_records(self, clip):
        if self.as_windows:
            clip = self._own_clip(clip)
            if self.units.ahead is not None and clip.whole_box(LARGEST_CLIP) is not None:
                # Its rows and columns can become fewer on the device of the WMF.
                boxes = (self.units.box(*box) for box in clip.within(LARGEST_CLIP).rectangles())
                clip = ClipRegion(RegionMask.from_rectangles(tuple(boxes)))
            box = clip.whole_box(LARGEST_CLIP)
            if box is None:
                return [fixed.IntersectClipRect(0, 0, 0, 0)]
            # The far edges of a clip that lies beyond the numbers of a WMF come before the near ones then.
            box = *map(max, box[:2], LARGEST_CLIP[:2]), *map(min, box[2:], LARGEST_CLIP[2:])
            (left, right), (top, bottom) = sorted(box[::2]), sorted(box[1::2])
            region = clip.offset(0, 0, (left, top, right, bottom)).within((left, top, right, bottom))
        else:
            region = clip.within(LARGEST_CLIP)
            left, top, right, bottom = box = region.bounds
            if self.fine_clips is not None:
                gaps = self.fine_clips.gaps(clip, region, self.clip_units(box))
                if gaps is not None:
                    whole = fixed.IntersectClipRect(
                        **dict(zip(("left", "top", "right", "bottom"), self.clip_units(box), strict=True))
                    )
                    return [whole, *(fixed.ExcludeClipRect(left=a, top=b, right=c, bottom=d) for a, b, c, d in gaps)]
        records = [self._clip_record(fixed.IntersectClipRect, box)]
        if not self.as_windows and not region.bands:
            return records
        bands = [
            (band_top, band_bottom, (left, *endpoints, right)) for band_top, band_bottom, endpoints in region.bands
        ]
        rows = (top, *(row for band in region.bands for row in band[:2]), bottom)
        gaps = [(start, end, (left, right)) for start, end in zip(rows[::2], rows[1::2], strict=True) if start < end]
        for band_top, band_bottom, edges in sorted((*bands, *gaps), reverse=self.units.page is not None):
            records += [
                self._clip_record(fixed.ExcludeClipRect, (start, band_top, end, band_bottom))
                for start, end in zip(edges[::2], edges[1::2], strict=True)
                if start < end
            ]
        return records

    def note_clip_edges(self, points, *, path=False):
        """Remember where the corners of a clip are in 28.4, as it only keeps their pixels.

        A box has the nearest pixels, but a path those whose middles are in it, and these are at whole numbers.
        """
        rounding = 15 if path else 8
        for edges, places in zip(self._clip_edges, zip(*points, strict=True), strict=True):
            edges.update((place + rounding >> 4, place) for place in places)

    def clip_units(self, box):
        """The box of a clip in units, near to where its corners were, that still rounds to its pixels."""
        places = (edges.get(edge, 16 * edge) for edge, edges in zip(box, self._clip_edges * 2, strict=True))
        box = (self.units.near(edge, place) for edge, place in zip(box, places, strict=True))
        return tuple(max(-0x8000, min(0x7FFF, edge)) for edge in box)  # The farthest have no numbers this small.

    def _clip_record(self, record, box):
        if self.units.fineness > 1:
            box = self.clip_units(box)
        elif self.units.page is not None or self.units.ahead is not None and not self.as_windows:
            box = (max(-30000, min(30000, edge)) for edge in self.units.box(*box))
        left, top, right, bottom = map(low_word, box)
        return record(left=left, top=top, right=right, bottom=bottom)

    def _apply_intersect_clip_rect(self, call, prepared, result):
        clip, a = self._state.clip, call.kwargs
        corners = None
        if self.units.fineness > 1 and not self.mapping.rotated:
            corners = self.mapping.fixed_points(((a["left"], a["top"]), (a["right"], a["bottom"])))
            self.note_clip_edges(corners)
        RasterContext._apply_intersect_clip_rect(self, call, prepared, result)
        if self._state.clip is not clip:
            if self.fine_clips is not None and corners:
                corners = [tuple(value * self.units.fineness >> 4 for value in corner) for corner in corners]
                mode = RGN_AND if call.name == "intersect_clip_rect" else RGN_DIFF
                self.fine_clips.cut(clip, self._state.clip, corners, mode)
            self.write_clip()

    _apply_exclude_clip_rect = _apply_intersect_clip_rect

    def _apply_ext_select_clip_region(self, call, prepared, result):
        super()._apply_ext_select_clip_region(call, prepared, result)
        if call.kwargs["region"] is not None:
            self.write_clip()
        elif not self.as_windows:
            if self._state.clip.meta is None:
                self.write(fixed.SelectClipRegion(0))
            else:
                self.write_clip()

    def _apply_select_clip_path(self, call, prepared, result):
        clip, figures = self._state.clip, ()
        if self.units.fineness > 1 and self._completed_path():
            figures = self._state.path_figures(close=True)
            for figure in figures:
                self.note_clip_edges(figure.flattened().vertices, path=True)
        super()._apply_select_clip_path(call, prepared, result)
        if self._state.clip is not clip:
            if self.fine_clips is not None:
                contours = [self.places.figure(figure, close=True) for figure in figures]
                self.fine_clips.add(clip, self._state.clip, contours, call.kwargs["mode"])
            self.write_clip()

    def _apply_set_meta_region(self, call, prepared, result):
        changed = self._state.clip.mask is not None
        super()._apply_set_meta_region(call, prepared, result)
        if self.unwritten:  # A metafile within the EMF starts.
            self._outer_clips.append(self._state.clip.meta)
        if changed or not self.as_windows:
            self.write_clip()

    def _apply_offset_clip_region(self, call, prepared, result):
        super()._apply_offset_clip_region(call, prepared, result)
        if not self.as_windows:
            self.write_clip()  # A part of it can stay where it is, or lie beyond the numbers of a WMF till now.
            return
        if self._own_clip(self._state.clip).meta is not None:  # This stays where it is.
            self.write_clip()
            return
        x, y = self.units.direct(*self.places.displacement(**call.kwargs))
        self.write(fixed.OffsetClipRgn(y=y, x=x))

    # Bitmaps

    def _apply_transfer(self, call, prepared, result):
        self.transfers.write(call)

    def _apply_gradient_fill(self, call, prepared, result):
        self.transfers.write_gradient(call)

    # Regions

    def _apply_fill_region(self, call, prepared, result):
        a = call.kwargs
        region = self._objects[a["region"]]
        if region is None:
            return
        region = region.whole()
        if not self.as_windows:
            frame = (a["width"], a["height"]) if "width" in a else None
            brush = None
            if "brush" in a:
                pattern = self._objects[a["brush"]]
                moved = pattern and self._moved(pattern, opaque=True)
                brush = self._slot_for(a["brush"], moved) if moved else self._slot_of(a["brush"])
            self._draw_region(call.name, self._drawn_region(region, frame), brush)
            return
        drawn = self._far_region(region) if self.mapping.rotated else region.transformed(self.places.far.device_point)
        rectangles = (
            drawn.rectangles() if self.units.page is None else tuple(self.units.box(*b) for b in drawn.rectangles())
        )
        geometry = region_record(
            _Rectangles(rectangles if self.units.page is None else tuple(sorted(rectangles, key=_row)))
        )
        slot = self.slots.make("region", variable.CreateRegion(_region(geometry, True)))
        fields = {"region": slot}
        if "brush" in a:
            fields["brush"] = self._slot_of(a["brush"])
        if "width" in a:
            world = self.places.far.device_world
            fields["width"] = round_half_away(abs(a["width"] * Fraction(world[0])))
            fields["height"] = round_half_away(abs(a["height"] * Fraction(world[3])))
        self.write(RECORDS[call.name](**fields))
        self.slots.delete("region")

    def _far_region(self, region):
        """The pixels of a turned region on the device of the WMF."""
        state, self._state = self._state, replace(self._state, mapping=self.places.far)
        try:
            return self._drawn_region(region, None)
        finally:
            self._state = state

    def _draw_region(self, name, drawn, brush=None):
        """Draw pixels with the brush of a slot, with the one that is selected or by inverting them."""
        rectangles = (
            tuple(max(-LARGEST_UNIT, min(LARGEST_UNIT, edge)) for edge in self.units.box(*box))
            for box in drawn.rectangles()
        )
        rectangles = sorted((box for box in rectangles if box[0] < box[2] and box[1] < box[3]), key=_row)
        if not rectangles:
            return
        slot = self.slots.make(
            "region", variable.CreateRegion(_region(region_record(_Rectangles(tuple(rectangles))), True))
        )
        if name == "invert_region":
            self.write(fixed.InvertRegion(slot))
        elif brush is None:
            self.write(fixed.PaintRegion(slot))
        else:
            self.write(fixed.FillRegion(region=slot, brush=brush))
        self.slots.delete("region")

    _apply_paint_region = _apply_fill_region

    _apply_invert_region = _apply_fill_region

    _apply_frame_region = _apply_fill_region

    # Text

    def _prepare_ext_text_out(self, a):
        return super()._prepare_ext_text_out(a) if self._state.recording_path else None

    def _apply_ext_text_out(self, call, prepared, result):
        a = call.kwargs
        if self._state.recording_path and a["text"]:
            self._text_to_path(*prepared, a["options"])
        elif self.as_windows:
            self.texts.write_as_windows(a)
        else:
            self.texts.write(a)

    _apply_text_out = _apply_ext_text_out

    def fill_pixels(self, drawn, color):
        slot = self.slots.make("filling", fixed.CreateBrushIndirect(BS_SOLID, colorref(color), 0))
        self._draw_region("fill_region", drawn, slot)
        self.slots.delete("filling")


def _row(box):
    return box[1], box[0]


class _Rectangles:
    def __init__(self, rectangles):
        self.rectangles = rectangles
