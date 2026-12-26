"""An EMF recording device context, without the records of its drawings."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from fractions import Fraction
from functools import lru_cache
from math import floor
from typing import TYPE_CHECKING

from ..binary import FieldError
from ..bitmap import RejectedBitmap
from ..budget import GeometryBudget, Recent
from ..clip import ClipRegion
from ..constants import DEVICE_DEFAULT_FONT, MM_ANISOTROPIC, MM_ISOTROPIC, MM_TEXT, STOCK_OBJECT
from ..execution import CREATED_KINDS
from ..font_requests import FontsWhenNeeded, no_fonts, ready
from ..gdi import Call, Handle, PreparedCall, UnsupportedOperation
from ..limits import Limits
from ..mapping import IDENTITY_TRANSFORM, REFERENCE_DEVICE, Mapping, ReferenceDevice, enlarged, rounded
from ..numeric import float32, trunc_div
from ..objects import PlayedSource
from ..options import check_options
from ..paint import uses_source
from ..raster import RasterContext
from ..raster_state import STATE_CALLS, TEXT_CALLS
from ..trace import TraceContext
from . import fixed, text, variable
from .dib import recorded_dib
from .recorder_bounds import clipped_box, region_pixels, united
from .recorder_boxes import finer_page
from .recorder_fineness import refined
from .recorder_paths import follow_path
from .recorder_state import RecordedObject, RecordingState, Rect
from .recorder_state_records import STATE_RECORDS, placed_record, shifted_origin, shifted_viewport, written_reading
from .records import Record, UnknownRecord

if TYPE_CHECKING:
    from ..text import FontCollection

# Native recordings on the reference display carry its size at 96 DPI in the
# header's micrometre extension rather than the rounded millimetres.
RECORDING_DEVICE = replace(REFERENCE_DEVICE, micrometres=(270933, 203200))
# The object arguments of calls that fail, recording nothing, when given NULL.
_NULL_FAILS = {
    "fill_region": ("region", "brush"),
    "frame_region": ("region", "brush"),
    "paint_region": ("region",),
    "invert_region": ("region",),
}
# Calls that can change the clip region.
_CLIP_CALLS = frozenset(
    (
        "intersect_clip_rect",
        "exclude_clip_rect",
        "offset_clip_region",
        "select_clip_region",
        "ext_select_clip_region",
        "select_clip_path",
        "set_meta_region",
        "restore_dc",
    )
)
# Calls that change the extents of the page.
_EXTENT_CALLS = frozenset(
    ("set_map_mode", "set_window_extent", "set_viewport_extent", "scale_window_extent", "scale_viewport_extent")
)
# Calls whose places are edges between pixels, where a layout mirrors the page.
_EDGE_CALLS = frozenset(("intersect_clip_rect", "exclude_clip_rect", "pat_blt"))
_TRANSFERS = frozenset(("bit_blt", "stretch_blt", "dib_bit_blt", "dib_stretch_blt", "stretch_dib"))
# Calls that build the open path.
_PATH_CALLS = frozenset(
    (
        "move_to",
        "line_to",
        "polyline",
        "polyline_to",
        "polygon",
        "poly_polygon",
        "poly_polyline",
        "poly_bezier",
        "poly_bezier_to",
        "poly_draw",
        "rectangle",
        "ellipse",
        "round_rect",
        "arc",
        "arc_to",
        "chord",
        "pie",
        "angle_arc",
        "close_figure",
        "text_out",
        "ext_text_out",
    )
)


def from_wmf(a) -> bool:
    """Whether these are the arguments of a transfer that a WMF record with a DIB asks for."""
    source = a.get("source")
    return isinstance(source, PlayedSource) and source.from_wmf


def _counts_in_edges(call: Call, record, state: RecordingState) -> bool:
    """Whether what a call draws with its ``record`` has edges as its place, on a page that a layout mirrors."""
    if not state.mapping.rtl or call.name not in _TRANSFERS:
        return state.mapping.rtl and call.name in _EDGE_CALLS
    if not uses_source(record.rop):
        return True
    # A bitmap that runs along with the page keeps its pixels, and so does what StretchBlt copies from the page itself.
    itself = call.name == "stretch_blt" and call.kwargs["source"] is None
    return not itself and (state.mapping.page_scale[0] < 0) == (record.width < 0)


class RecorderBase(TraceContext):
    """Turns calls into records by its ``_record_*`` methods, and keeps the state, the handle table and the bounds."""

    scale_rounding = staticmethod(float32)
    keeps_undrawn = True

    def __init__(
        self,
        *,
        device: ReferenceDevice = RECORDING_DEVICE,
        trace_calls: bool = False,
        fonts: "FontCollection | None" = None,
        as_windows: bool = False,
        page_width: int | None = None,
        fineness: int = 1,
    ) -> None:
        check_options(device=device, fonts=fonts, page_width=page_width)
        super().__init__(trace_calls=trace_calls)
        self._as_windows = as_windows
        self.replaying = False  # While GDI+ plays a metafile on it, record by record.
        self.marks_pens = False  # What Windows does in a replay to the pattern of a pen, which GDI then cannot read.
        self.keeps_font_scales = as_windows  # Those that a played record has. Otherwise each text gets its own.
        self._font_xform = None
        self._page_width = page_width
        self._as_drawn = page_width is not None  # Also what Windows' own records lose.
        self.played = IDENTITY_TRANSFORM  # From the recording device to the pixels that the picture is made for.
        # How much larger than those pixels the frame is. The page is written that much larger, unless a mode sets it.
        self.stretch = (1, 1)
        self.needed = 1  # The fineness of a page that has boxes as they were, if this one's isn't enough.
        self.needed_by_letters = 1
        self.resized = 0  # How many letters a replay has in another size.
        self._missed_end = None  # The 28.4 point where the last text ended, if no unit of the page lies there.
        # The size, in pixels of the device, of those that a WMF counts its viewport, clip regions and SetDibToDev in.
        self.picture_pixel = (1, 1)
        self.ground = None  # What a WMF that is converted has drawn, for its copies of that.
        # Fonts lay out recorded text: its advances and bounds.
        self.fonts = fonts
        self.device = device
        self.micrometres = device.micrometres
        self.records: list[Record | UnknownRecord] = []
        mapping = Mapping.pixels(device=device)
        mapping.fineness = fineness  # A page of a WMF with units finer than its own.
        mapping.surface_width = device.pixels[0] if page_width is None else page_width
        self._state = RecordingState(mapping)
        if device.printer:
            self._state.font_index = STOCK_OBJECT | DEVICE_DEFAULT_FONT
        self.hold_to(self.limits)
        self._budget.memory = None  # What a program draws itself may take what it likes.
        self._recent = Recent()
        self._turned_pixels = lru_cache(4)(region_pixels)  # A loop often sets the same large clip rectangle again.

    def hold_to(self, limits: Limits) -> None:
        """Set what a file that is about to be played here may cost."""
        self.limits = limits
        self._budget = GeometryBudget.within(limits, *self.device.pixels)  # For changes of the clip region.

    @property
    def fonts(self) -> "FontCollection":
        return ready(self._given_fonts)

    @fonts.setter
    def fonts(self, fonts: "FontCollection | FontsWhenNeeded | None") -> None:
        self._given_fonts = fonts if fonts is not None else FontsWhenNeeded(no_fonts)

    def copy_record(self, record: Record | UnknownRecord) -> bool:
        if self._as_windows:
            self._check_usable()
            self._budget.grow(len(record.to_bytes()))
            self.records.append(record)
        return self._as_windows

    @contextmanager
    def trial(self) -> Iterator[None]:
        """Take back what is recorded within, once its records and the bounds have been read."""
        count, state, saved = len(self.records), self._state, list(self._saved)
        try:
            yield
        finally:
            del self.records[count:]
            self._state, self._saved[:] = state, saved

    @contextmanager
    def attempt(self) -> Iterator[None]:
        """Take back what is recorded within if it is refused, with the objects that it made and deleted."""
        count, state, saved, live = len(self.records), self._state, list(self._saved), dict(self._live)
        try:
            yield
        except UnsupportedOperation:
            del self.records[count:]
            self._state, self._saved[:], self._live = state, saved, live
            raise

    def prepare(self, call: Call) -> PreparedCall:
        token = super().prepare(call)
        state = self._state.snapshot()
        try:
            records = self._record(token.call, state)
        except RejectedBitmap:
            # The call fails and has no record; what it creates is null.
            records, state = [], self._state.snapshot()
            if token.call.name in CREATED_KINDS:
                self._created(state, RecordedObject(CREATED_KINDS[token.call.name], null=True))
        if token.call.name == "restore_dc":
            saved = self._saved[self._saved_index(token.call.kwargs["saved_dc"])]
            state = replace(saved.snapshot(), file=state.file)
        # Validate before anything is committed.
        try:
            size = sum(len(record.to_bytes()) for record in records)
        except FieldError as error:
            raise UnsupportedOperation(
                f"An EMF has only 32 bits for a number, and one of this {token.call.name} needs more"
            ) from error
        self._budget.grow(size)
        created = state.file.objects.get(self._next_handle) if token.call.name in CREATED_KINDS else None
        return replace(token, payload=(records, state), null_object=created is not None and created.null)

    def _execute(self, prepared):
        records, state = prepared.payload
        result = self._commit(prepared.call)
        self._state = state
        self.records.extend(records)
        self._edit_palette(prepared.call)
        return result

    def _edit_palette(self, call: Call) -> None:
        """Change the colours of the selected palette, which RestoreDC does not take back."""
        if call.name in ("set_palette_entries", "animate_palette"):
            update = call.kwargs["palette"]
            self._state.palette.update(update.start, update.entries, animate=call.name == "animate_palette")
        elif call.name == "resize_palette" and 1 <= call.kwargs["count"] <= 1024:
            self._state.palette.resize(call.kwargs["count"])

    def _capture_saved_state(self):
        return self._state  # Calls change a copy of the state, so it stays as it is.

    def _object(self, state: RecordingState, handle: Handle) -> RecordedObject:
        return state.file.objects[handle.serial]

    def fail(self, call: Call) -> None:
        a = call.kwargs
        if call.name in ("stretch_dib", "set_dib_to_device") or from_wmf(a):
            try:
                *_, faults = recorded_dib(a["source"], a.get("color_usage", 0), compressed=self._as_windows)
            except RejectedBitmap:
                return
            if faults:  # Otherwise it is only the player that makes nothing of the bitmap.
                self.invoke(call)
        elif isinstance(a.get("source"), PlayedSource):
            self.invoke(call)

    def is_null_object(self, handle: Handle) -> bool:
        entry = self._state.file.objects.get(handle.serial)
        return entry is not None and entry.null

    def _collect(self, state: RecordingState, entries) -> None:
        colours = dict.fromkeys((red, green, blue, 0) for red, green, blue, _ in entries)
        state.file = replace(state.file, colours=state.file.colours | colours)

    def _written(self, state: RecordingState, handle: Handle, records: list) -> tuple[int, RecordedObject]:
        """The index that names an object in the file, and the object, writing its creation record on first use."""
        entry = self._object(state, handle)
        if entry.stock is not None:
            return STOCK_OBJECT | entry.stock, entry
        if entry.create is None:
            return STOCK_OBJECT, entry  # GDI writes the first stock object for one that it cannot write.
        if entry.slot is None:
            slot, file = state.file.slot_taken()
            entry = replace(entry, slot=slot)
            state.file = replace(file, objects=file.objects | {handle.serial: entry})
            record = entry.create(slot)
            if isinstance(record, variable.CreatePalette):
                self._collect(state, record.entries)
            records.append(record)
        return entry.slot, entry

    def follow_table(self, slots: dict[int, int], capacity: int) -> None:
        """Take over the handle table of records that stand in the file in place of this recorder's own.

        ``slots`` has the slot of each handle that is still in it, by serial number.
        """
        state = self._state = self._state.snapshot()
        objects = {serial: replace(entry, slot=slots.get(serial)) for serial, entry in state.file.objects.items()}
        for serial, entry in state.file.objects.items():
            if entry is state.palette_object:
                state.palette_object = objects[serial]
        state.file = replace(state.file, objects=objects, free=(), capacity=max(capacity, state.file.capacity))

    def _draw(self, state: RecordingState, box: Rect | None) -> None:
        """Account the device box of a figure whose record has no bounds."""
        state.file = replace(state.file, pending=united(state.file.pending, box))

    def _bounds(self, state: RecordingState) -> Rect | None:
        """The header's bounds, which only count what the clip region lets through.

        GDI clips the box around all pending figures, not each of them. One
        that lies outside the clip region can so widen that box within it.
        """
        return united(state.file.bounds, clipped_box(state, state.file.pending))

    def _settle(self, state: RecordingState, bounds: Rect | None = None) -> None:
        """Account a record's own ``bounds``, already clipped, after what is pending."""
        state.file = replace(state.file, bounds=united(self._bounds(state), bounds), pending=None)

    def _record(self, call: Call, state: RecordingState) -> list:
        name, a = call.name, refined(call, state.mapping.fineness)
        records: list = []
        if name == "save_dc":
            state.saved_clips += state.clip.beyond(self._saved[-1].clip if self._saved else ClipRegion())
            self._budget.keep(state.saved_clips)
            return [fixed.SaveDC()]
        if name in STATE_CALLS:
            records = self._change_state(name, a, state)
            extents = name in _EXTENT_CALLS and MM_TEXT <= a.get("mode", MM_TEXT) <= MM_ANISOTROPIC
            other = self._stretched(state) or state.mapping.fineness > 1
            if extents and (other or self._as_drawn and state.mapping.mode == MM_ISOTROPIC):
                state.extents_due = True
                records = [fixed.SetMapMode(MM_ANISOTROPIC)] if name == "set_map_mode" else []
            return records if self._page_width is None else [placed_record(record, state) for record in records]
        handler = getattr(self, f"_record_{name}", None)
        if handler is None:
            # Every GDI operation has a recording; preparation rejects other names.
            raise ValueError(f"No EMF recording for {name}")
        if any(a.get(key) is not None and self._object(state, a[key]).null for key in _NULL_FAILS.get(name, ())):
            return records  # A NULL region or brush fails the call, which records nothing.
        clip_region = name in ("select_clip_region", "ext_select_clip_region") and a["region"] is not None
        if clip_region and self._object(state, a["region"]).null:
            a = a | {"region": None}  # As NULL: RGN_COPY resets the clip.
        if name in _CLIP_CALLS:
            self._settle(state)
        moved = state.current.logical is None
        state.use_transform(name, as_recorded=not self._as_drawn)
        if self._as_drawn and moved and state.current.logical is not None:
            # GDI makes another point of where a text or an arc ended, which a page with other units has to be told.
            fineness = state.mapping.fineness
            state.move_to(*(rounded(Fraction(value, fineness)) * fineness for value in state.current.logical))
            there = self._move_near(state, state.mapping.figure_point(*state.current.logical), records)
            self._fine_enough(state, there or name != "line_to")  # The only one of a WMF that draws from there.
        if name in TEXT_CALLS:
            state.realize_font()
        if state.recording_path and name in _PATH_CALLS:
            follow_path(call, state, self._text_context)
        handler(a, state, records)
        if name == "arc_to":
            state.transform_changed = False  # Used once the line to the arc has its start.
        if records and self._page_width is not None:
            records = self._follow_layout(state, records, edges=_counts_in_edges(call, records[-1], state))
        return records

    def _follow_layout(self, state: RecordingState, records: list, *, edges: bool) -> list:
        """The records of a drawing call, after what they need written as the layout has changed since it was.

        Between pixels a mirrored page is one further than at them, which playback leaves out.
        """
        mapping, result = state.mapping, []
        if state.extents_due and not (mapping.unsquared and mapping.mode == MM_ISOTROPIC):
            state.extents_due = False
            window, viewport = self._written_extents(state)
            result += fixed.SetWindowExtEx(*window), fixed.SetViewportExtEx(*viewport)
        shift = 0
        if mapping.rtl:
            (window, _), (viewport, _) = self._written_extents(state)
            mirrored = trunc_div((self.device.pixels[0] - 1) * window, viewport) if viewport else 0
            shift = mapping.last_unit(self._page_width) - mirrored
        if shift != state.mirror_shift:
            state.mirror_shift = shift
            result.append(shifted_origin(state))
        if edges != -state.edge_shift:
            state.edge_shift = -edges
            result.append(shifted_viewport(state))
        saved = 0  # A text between these has a page of its own.
        for record in records:
            saved += isinstance(record, fixed.SaveDC) - isinstance(record, fixed.RestoreDC)
            if isinstance(record, text.ExtTextOutW) and not saved:
                alignment, options = written_reading(state, record.options)
                if alignment != state.written_alignment:
                    state.written_alignment = alignment
                    result.append(fixed.SetTextAlign(alignment))
                record = replace(record, options=options)
            result.append(record)
        return result

    def _stretched(self, state: RecordingState) -> bool:
        """Whether the page is written with other extents, which one in millimetres or inches is not."""
        return not self.stretch == state.mapping.pixel == (1, 1) and not state.mapping.upward

    def _fine_enough(self, state, fine: bool) -> None:
        if not fine:
            self.needed = max(self.needed, state.mapping.fineness * finer_page(state))

    def _place_near(self, state, point) -> tuple[tuple[int, int], bool]:
        """The logical point that playback has nearest to a 28.4 one, and whether it is there."""
        mapping = state.mapping
        m11, m12, m21, m22, dx, dy = map(Fraction, mapping.device_world)
        x, y = (Fraction(value, 16) - offset for value, offset in zip(point, (dx, dy), strict=True))
        if not (area := m11 * m22 - m12 * m21):
            return state.position, False
        x, y = floor((x * m22 - y * m21) / area), floor((y * m11 - x * m12) / area)

        def distance(place):
            return sum(abs(value - wanted) for value, wanted in zip(mapping.fixed_point(*place), point, strict=True))

        nearest = min(((x + right, y + down) for right in (0, 1) for down in (0, 1)), key=distance)
        return nearest, not distance(nearest)

    def _move_near(self, state, point, records) -> bool:
        """Record a move to a 28.4 point, and return whether playback has it there."""
        place, there = self._place_near(state, point)
        records.append(fixed.MoveToEx(*place))
        return there

    def _start_line(self, state, records, *, line=False) -> None:
        """Have a line start where a text or an arc ended, for which this page may not be fine enough."""
        device = state.current.device
        if not self._as_drawn or state.current.logical is not None:
            return
        if line and state.plain_line:  # From the pixel that the end lies in, but a page that scales would take the end.
            self._fine_enough(state, self._move_near(state, tuple(value & ~15 for value in device), records))
        elif device == self._missed_end:
            self._fine_enough(state, False)

    def _place_letters_finer(self, state, missed: float) -> None:
        """Ask for a finer page if its units can be why letters are ``missed`` by so many pixels."""
        unit = max(map(abs, state.mapping.linear_scale))
        if unit > 1 and 1 <= missed <= unit + 1:
            self.needed_by_letters = max(self.needed_by_letters, state.mapping.fineness * finer_page(state))

    def _written_extents(self, state: RecordingState) -> tuple[tuple[int, int], tuple[int, int]]:
        """The extents of the page, in units so fine that the viewport can be a part of a pixel larger.

        Played, the page then has its own scale to the last bit, if a unit or two can bring it about. One bit more or
        less moves what lies between two pixels, such as words that are read from the right.
        """
        window, viewport = state.mapping.extents
        if not self._stretched(state):
            return window, viewport
        units, larger = enlarged(window, viewport, self.stretch)
        result = []
        for side, unit, large, fit in zip(
            viewport, zip(window, units, strict=True), larger, self.played[::3], strict=True
        ):
            wanted, across = float32(side / unit[0]) if unit[0] else None, unit[1]
            tries = (large + step for step in (0, 1, -1, 2, -2) if 0 < abs(large + step) < 2**31)
            same = (each for each in tries if float32(float32(each / across) * fit) == wanted)
            result.append(next(same, large))
        return units, tuple(result)

    def _change_state(self, name: str, a: dict, state: RecordingState) -> list:
        """Change the DC, and record that as GDI does: also a call that fails, with its arguments as given."""
        if name == "set_map_mode" and a["mode"] == state.mapping.mode != MM_ISOTROPIC:
            return []  # Nothing changes, and only MM_ISOTROPIC is written again.
        if self.picture_pixel != (1, 1):
            a = self._in_picture_pixels(name, a, state.mapping)
        getattr(state, name)(**a)
        state.world_transformed |= state.mapping.world != IDENTITY_TRANSFORM
        record = STATE_RECORDS.get(name)
        return record(a, state) if record is not None else []

    def _in_picture_pixels(self, name: str, a: dict, mapping: Mapping) -> dict:
        """The arguments of a call for the device, and in the mapping the size of the pixels that it counts in."""
        if name in ("set_viewport_origin", "offset_viewport_origin"):
            return {key: rounded(a[key] * scale) for key, scale in zip("xy", self.picture_pixel, strict=True)}
        sized = mapping.mode in (MM_ISOTROPIC, MM_ANISOTROPIC)
        if (
            name == "set_map_mode"
            and MM_TEXT <= a["mode"] < MM_ISOTROPIC
            or name == "set_viewport_extent"
            and sized
            and a["x"]
            and a["y"]
        ):
            mapping.pixel = self.picture_pixel
        return a

    def _created(self, state: RecordingState, entry: RecordedObject) -> None:
        # Preparation and application are sequential, so the next handle
        # serial is the one this creation will receive.
        state.file = replace(state.file, objects=state.file.objects | {self._next_handle: entry})

    def _text_context(self, state: RecordingState) -> RasterContext:
        """A raster DC in the recording DC's text state, to lay out text."""
        context = RasterContext.measuring(replace(state.snapshot(), path=None, recording_path=False), fonts=self.fonts)
        context._font_xform = self._font_xform
        return context

    def _record_restore_dc(self, a, state, records):
        # A save named by its number is recorded counted back from the last one.
        records.append(fixed.RestoreDC(self._saved_index(a["saved_dc"]) - len(self._saved)))
