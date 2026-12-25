"""Record GDI calls into EMF the way a native enhanced-metafile DC does.

Unlike the WMF recorder, which writes one record per call, an EMF recording
DC is emulated: Windows rewrites some calls as it records them, and the
header summarizes the drawing.

- Objects are written lazily. A created pen, brush, font or palette gets its
  creation record and the 1-based slot freed last, or a new one, when it is first
  selected; an object that is never selected never appears, nor does its
  deletion. Stock objects are selected as ``0x80000000 | index``.
- In GM_COMPATIBLE, box shapes become lower-right inclusive: the right and
  bottom edges are mapped to device pixels, moved in by one, and mapped
  back.
- Point records use their 16-bit forms whenever every coordinate fits.
- Records with a bounds field, and the header, carry inclusive device
  bounds. Regions are written inline as region data, never as objects.

The recording DC starts in MM_TEXT and GM_COMPATIBLE on ``device``. Text
records as EMR_EXTTEXTOUTW, measured with the recorder's fonts.
"""

from __future__ import annotations

import contextlib
import re
import struct
from dataclasses import dataclass, field, replace
from fractions import Fraction
from functools import lru_cache
from math import isfinite

from PIL import Image

from ..bitmap import RejectedBitmap, read_dib, read_pattern_dib
from ..bitmap16 import Bitmap16Layout, monochrome_layout, read_bitmap16
from ..budget import GeometryBudget
from ..clip import ClipRegion, PolygonRegion, Region, RegionMask, outline_region, region_outlines, too_far
from ..constants import (
    BS_DIBPATTERN,
    BS_DIBPATTERNPT,
    BS_HATCHED,
    BS_NULL,
    BS_PATTERN,
    BS_SOLID,
    COLORONCOLOR,
    DEVICE_DEFAULT_FONT,
    ETO_CLIPPED,
    ETO_GLYPH_INDEX,
    ETO_IGNORELANGUAGE,
    ETO_OPAQUE,
    ETO_PDY,
    ETO_RTLREADING,
    FLOODFILLBORDER,
    GM_ADVANCED,
    GM_COMPATIBLE,
    HS_API_MAX,
    MM_ANISOTROPIC,
    MM_ISOTROPIC,
    MM_TEXT,
    PS_INSIDEFRAME,
    PS_NULL,
    RGN_AND,
    RGN_COPY,
    RGN_DIFF,
    SRCCOPY,
    STOCK_OBJECT,
    SYSTEM_FONT,
    TA_CENTER,
    TA_RTLREADING,
)
from ..dib_header import RUNS, DIBHeader, dib_header
from ..ellipse import BoxFigures, advanced_arc, angle_arc_figure, circle_box
from ..execution import CREATED_KINDS, STOCK_OBJECT_KINDS
from ..gdi import Call, Handle, InvalidOperation, PaletteUpdate, UnsupportedOperation
from ..limits import (
    DEFAULT_MAX_BITMAP_PIXELS,
    DEFAULT_MAX_GEOMETRY_POINTS,
    DEFAULT_MAX_PAINTED_PIXELS,
)
from ..mapping import (
    CONVERSION_LIMIT,
    IDENTITY_TRANSFORM,
    REFERENCE_DEVICE,
    Mapping,
    ReferenceDevice,
    enlarged,
    round_half_away,
    rounded,
)
from ..numeric import float32, int32, trunc_div
from ..objects import BitmapData, EncodedText, FontRequest, GlyphIndices, PlayedSource, RegionGeometry, UnicodeText
from ..paint import uses_source
from ..palette import PC_EXPLICIT, LogicalPalette, rgb
from ..raster import RasterContext
from ..raster_state import (
    BOX_SHAPES,
    LOGCOLORSPACEW_SIZE,
    STATE_CALLS,
    STOCK_PENS,
    TEXT_CALLS,
    DrawingState,
    Pen,
    RecordedPath,
    brush_created,
    color_space_created,
    ext_pen_created,
    make_ext_pen,
    make_pattern_brush,
    make_pen,
    pen_style,
)
from ..stroke import frame_pen, is_hairline, stroke_reach, widened_box
from ..text import STOCK_FONTS, FontCollection
from ..text_layout import TextAlignment
from ..text_preparation import accepted_texts, text_path_figures
from ..trace import TraceContext
from ..transfer import device_band, is_monochrome, monochrome_pattern
from ..world import MWT_IDENTITY, MWT_SET, multiply
from . import bitmaps, fixed, system, text, variable
from .constants import PublicComment, public_comment
from .dib import (
    BRUSH_MARKER,
    DEFAULT_MEMORY_BITMAP,
    DIB_PAL_INDICES,
    UnsizedLines,
    device_bitmap,
    device_pattern,
    dib_height,
    mask_bitmap,
    packed_bitmap,
    pattern_marker,
    recorded_dib,
    source_rectangle,
    transferred_part,
    with_every_colour,
)
from .file import Metafile
from .objects import FACE_NAME_BYTES, LogFont
from .records import ENVELOPE_SIZE
from .text_fitting import fitted_advances

NULL_PEN = 8
BLACK_PEN = 7


# Native recording writes LOGFONTEXDV: empty full name, style and script,
# then a design vector with no axes.
FONT_EXTENSION = bytes(256) + struct.pack("<II", 0x08007664, 0)
NULL_BRUSH = 5
PT_MOVETO = 6
ICM_MODES = 1, 2, 4  # ICM_OFF, ICM_ON and ICM_DONE_OUTSIDEDC: the others ask, or fail.
# Native recordings on the reference display carry its size at 96 DPI in the
# header's micrometre extension rather than the rounded millimetres.
RECORDING_DEVICE = replace(REFERENCE_DEVICE, micrometres=(270933, 203200))

Rect = tuple[int, int, int, int]
EMPTY_BOX: Rect = (0, 0, -1, -1)
# What IntersectClipRect and ExcludeClipRect change on a recording DC without a clip region.
UNCLIPPED = RegionMask.from_rectangles(((-32768, -32768, 32767, 32767),))


def _source_background(bitmap, state) -> int:
    """The background a transfer records: for an indexed source, the colour
    of its table entry nearest the DC's background colour (the first of any
    equally near), otherwise the background colour itself."""
    layout = read_dib(bitmap)
    background = state.background
    if layout.depth > 8 or not layout.colors:
        return background
    target = (background & 0xFF, background >> 8 & 0xFF, background >> 16 & 0xFF)
    table = list(layout.colors[: 1 << layout.depth])
    table += [(0, 0, 0)] * ((1 << layout.depth) - len(table))
    red, green, blue = min(table, key=lambda colour: sum((a - b) ** 2 for a, b in zip(colour, target, strict=True)))
    return red | green << 8 | blue << 16


def offset_record(cls, values: dict, *blocks, lead: bytes = b""):
    """Place (info, bits) blocks after the fixed fields, as native records do. Each half of one starts
    at a DWORD, and fields without a value are zero.

    ``lead`` is written between the fixed fields and the first block.
    """
    values = dict.fromkeys(cls.fields, 0) | values
    offset = 8 + struct.calcsize("<" + cls.wire_layout) + len(lead)
    names = ((("bitmap_offset", "bitmap_size"), ("bits_offset", "bits_size")),)
    names += ((("mask_offset", "mask_size"), ("mask_bits_offset", "mask_bits_size")),)
    data = b""
    for group, block in zip(names, blocks, strict=False):
        if block is None:
            continue  # Absent blocks keep zero offsets and sizes.
        for (start, size), part in zip(group, block, strict=True):
            values |= {start: offset + len(data), size: len(part)}
            data += part + bytes(-len(part) % 4)
    return cls(**values, data=lead + data)


def _fits16(points) -> bool:
    return all(-32768 <= value <= 32767 for point in points for value in point)


def united(first: Rect | None, second: Rect | None) -> Rect | None:
    if first is None:
        return second
    if second is None:
        return first
    return (min(first[0], second[0]), min(first[1], second[1]), max(first[2], second[2]), max(first[3], second[3]))


def common_box(first: Rect, second: Rect) -> Rect | None:
    box = (max(first[0], second[0]), max(first[1], second[1]), min(first[2], second[2]), min(first[3], second[3]))
    return box if box[0] <= box[2] and box[1] <= box[3] else None


def _world_left(mapping) -> bool:
    """Whether a DC back in GM_COMPATIBLE still has a world transform, which its round shapes take as in GM_ADVANCED."""
    return mapping.graphics_mode == GM_COMPATIBLE and mapping.world != IDENTITY_TRANSFORM


def wrapped_point(point) -> tuple[int, int]:
    x, y = point
    return int32(x), int32(y)


def pixel_at(point) -> tuple[int, int]:
    """A pixel as its 28.4 position gives it, which has 32 bits."""
    x, y = wrapped_point((point[0] * 16, point[1] * 16))
    return x >> 4, y >> 4


def pixels_across(points) -> Rect | None:
    """The pixels that 28.4 points lie across."""
    box = box_around(points)
    return box and (box[0] >> 4, box[1] >> 4, (box[2] + 15) >> 4, (box[3] + 15) >> 4)


def pixels_between(points) -> Rect | None:
    """The pixels whose corners lie between 28.4 points, the far edges left out."""
    left, top, right, bottom = ((edge + 15) >> 4 for edge in box_around(points))
    return (left, top, right - 1, bottom - 1) if left < right and top < bottom else None


def box_around(points) -> Rect | None:
    points = tuple(points)
    if not points:
        return None
    xs, ys = [x for x, _ in points], [y for _, y in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _terminated(name: str) -> bytes:
    return f"{name}\0".encode("utf-16-le", "surrogatepass")


def _padding(size: int) -> bytes:
    return bytes(-size % 4)


def _log_font(request: FontRequest) -> LogFont:
    name = request.face_name
    if not isinstance(name, str):
        # CreateFontIndirectA converts the face name through the ANSI code page.
        data = name.data if hasattr(name, "data") else bytes(name)
        name = data.split(b"\0", 1)[0].decode("cp1252", "replace")
    encoded = name.encode("utf-16-le")[: FACE_NAME_BYTES - 2]
    values = {key: getattr(request, key) for key in LogFont.__dataclass_fields__ if key != "face_name"}
    return LogFont(**values, face_name=encoded.ljust(FACE_NAME_BYTES, b"\0"))


def _turned_box(contours) -> Rect | None:
    """The box of the pixels that filling a rotated region's 28.4 contours covers."""
    box = _kept_box(PolygonRegion(tuple(contours))) if contours else EMPTY_BOX
    return box if box != EMPTY_BOX else None


def _kept_box(region: Region) -> Rect:
    """The inclusive box that GDI has for a region."""
    left, top, right, bottom = region.box if isinstance(region, PolygonRegion) else region.bounds
    return left, top, right - 1, bottom - 1


def region_pixels(region: Region, box: Rect) -> RegionMask:
    """A region that takes part in a change, at least what of it is in ``box``."""
    if isinstance(region, RegionMask):
        return region
    left, top, right, bottom = box
    return region.clipped((left, top, right + 1, bottom + 1))


def _outlives(region: Region, box: Rect, other: Region, other_box: Rect) -> bool:
    """Whether a path's region stays as it is, box and all, in the RGN_AND with one rectangle around it."""
    return isinstance(region, PolygonRegion) and common_box(box, other_box) == box and other.rectangle is not None


def _poly_draw_valid(types, count) -> bool:
    """Whether PolyDraw accepts these point types: moves, lines and whole cubics."""
    if len(types) != count:
        return False
    index = 0
    while index < count:
        kind = types[index] & ~1
        if kind in (2, 6):  # PT_LINETO, PT_MOVETO
            index += 1
        elif kind == 4 and index + 2 < count and all(t & ~1 == 4 for t in types[index : index + 3]):
            index += 3
        else:
            return False
    return True


@dataclass
class RecordedObject:
    kind: str
    create: object = None  # A function from slot to creation record, for written kinds.
    region: RegionGeometry | None = None
    stock: int | None = None
    slot: int | None = None
    # Pens: width, PS_* style and whether joins are mitred, for bounds.
    width: int = 0
    style: int = 0
    miter: bool = False
    square: bool = False
    # Pens: the creating call's name and arguments, to realize it for WidenPath.
    realize: tuple | None = None
    # A creation that fails natively: selecting it records nothing.
    null: bool = False
    # Fonts: the logical font, to lay out recorded text.
    request: FontRequest | None = None
    # Pens: what raster makes of it, once a path needs it; see ``raster_pen``.
    raster: Pen | None = None
    # Regions: the pixels, once a clip needs them.
    mask: RegionMask | None = None
    # Palettes: the colours, which change with every edit of the palette.
    palette: LogicalPalette | None = None


def raster_pen(entry: RecordedObject) -> Pen:
    """A pen as raster has it, for the shapes of a path that it insets and for WidenPath.

    A path takes only the pen's geometry, so a geometric pattern pen is
    realized with a solid brush: its bitmap, whatever it holds, shapes nothing.
    """
    if entry.raster is None:
        if entry.realize is None:
            entry.raster = STOCK_PENS[entry.stock if entry.stock is not None else BLACK_PEN]
        elif entry.realize[0] == "create_pen":
            entry.raster = make_pen(entry.realize[1])
        else:
            arguments = entry.realize[1]
            if arguments["style"] & 0x00010000 and arguments["bitmap"] is not None:
                arguments = arguments | {"brush_style": 0, "bitmap": None}
            entry.raster = make_ext_pen(arguments, None, 0)  # Only a bitmap needs a palette and a limit.
    return entry.raster


@dataclass(frozen=True)
class RecordedFile:
    """What a recording has come to, which RestoreDC does not take back. Its containers are replaced, never changed."""

    objects: dict[int, RecordedObject] = field(default_factory=dict)
    # Free slots of the handle table below its capacity. Windows takes the last one freed.
    free: tuple[int, ...] = ()
    capacity: int = 1
    bounds: Rect | None = None
    # What was drawn since by calls whose records have no bounds of their own.
    pending: Rect | None = None
    # Every colour written to a palette record, for the EOF palette, in order.
    colours: dict = field(default_factory=dict)
    # The arc direction the file last recorded.
    arc_direction: int = 1


@dataclass
class RecordingState(DrawingState):
    """A recording DC: all of it but ``file`` is what SaveDC saves. Its pen, brush, palette and clip region are its own."""

    file: RecordedFile = field(default_factory=RecordedFile)
    pen_object: RecordedObject = field(default_factory=lambda: RecordedObject("pen"))
    # The selected font as the file names it.
    font_index: int = STOCK_OBJECT | SYSTEM_FONT
    palette_object: RecordedObject | None = None
    brush_null: bool = False
    # The background colour as given, which transfers record.
    background: int = 0xFFFFFF
    # The text colour as given, which a black and white DIB takes when Windows plays a WMF.
    foreground: int = 0
    # The inclusive device bounding box that GDI has for the region of ``clip``; None when unclipped.
    clip_box: Rect | None = None
    # The meta region's, which clips as well and which nothing but RestoreDC widens.
    meta_box: Rect | None = None
    # Whether the DC has held a non-identity world transform. From then on
    # GM_COMPATIBLE curved shapes keep their far edges in their bounds,
    # whatever transform follows, until RestoreDC.
    world_transformed: bool = False

    # With ``Recorder``'s ``page_width``: what the window's origin is written with beside its own, and the alignment
    # as it is written.
    mirror_shift: int = 0
    written_alignment: int = 0
    # Whether the extents are to be written once drawing has used them: those of a page with a ``stretch``, and of
    # MM_ISOTROPIC. A replay makes the latter square after each record, which turns out otherwise if the window's
    # comes after the viewport's.
    extents_due: bool = False

    transform_changed: bool = False
    recording = True

    @property
    def _pen_used(self):
        return self.pen_object

    @property
    def wide_pen(self):
        return self.extent() != (0, 0)

    def set_background_color(self, color):
        self.background = color
        return super().set_background_color(color)

    def set_text_color(self, color):
        self.foreground = color
        return super().set_text_color(color)

    def extent(self, *, frame: bool = False) -> tuple[int, int] | None:
        """How far a stroke reaches past its figure, as ``stroke_reach`` says for a wide one.

        CreatePen's Rectangle frames are mitred, as geometric pens with miter
        joins are. Null and one-pixel pens reach nothing, but a zero-width
        geometric pen reaches its one pixel.
        """
        pen = self.pen_object
        geometric = pen.realize is not None and pen.realize[0] == "ext_create_pen"
        geometric = geometric and bool(pen.realize[1]["style"] & 0x00010000)
        if geometric:
            thin = abs(pen.width * self.mapping.linear_scale[0]) == 1 == abs(pen.width)
        else:
            thin = is_hairline(pen.width, self.mapping)
        if pen.style == PS_NULL or thin:
            return (0, 0)
        miter_limit = self.miter_limit if pen.miter or (frame and not geometric) else None
        return stroke_reach(pen.width, self.mapping, square=pen.square, miter_limit=miter_limit)


class Recorder(TraceContext):
    """A recording DC emulator producing native-shaped EMF records.

    Explicit palette entries, which draw black, stay explicit. With
    ``as_windows`` they don't, as when Windows records, and a replay draws them
    in their colours. It then also leaves out brushes of 16 and 32 bits with
    DIB_PAL_INDICES, and the bounds of such a transfer of 32 bits and of text that
    another font draws in part, and the frame of a huge picture wraps.

    Windows has no record for the texts of ``poly_text_out``: each is one of
    ExtTextOut. With ``as_windows`` they are all written as they were given,
    also those that weren't drawn, and Hebrew and Arabic draw in another order.
    Without it they draw as the call did.

    Of an EMF that is played into it, it copies EMF+ records and those of unknown
    types with ``as_windows``, wherever the picture is placed. Without it they are
    reported as lost.

    A right-to-left layout mirrors the page at ``page_width`` pixels. That is
    the width of the device, where playback mirrors it, unless given: then the
    page is written so that it plays as the calls draw it, which takes another
    origin, arc direction, text alignment and reading order than Windows writes.
    What Windows' records lose is then written another way, such as changes of
    the selected palette, or raises ``UnsupportedOperation``.
    """

    scale_rounding = staticmethod(float32)
    keeps_undrawn = True

    def __init__(
        self,
        *,
        device: ReferenceDevice = RECORDING_DEVICE,
        trace_calls: bool = False,
        fonts: FontCollection | None = None,
        as_windows: bool = False,
        page_width: int | None = None,
    ):
        super().__init__(trace_calls=trace_calls)
        self._as_windows = as_windows
        self.replaying = False  # While GDI+ plays a metafile on it, record by record.
        self._font_xform = None
        self._page_width = page_width
        self._as_drawn = page_width is not None  # Also what Windows' own records lose.
        self.played = IDENTITY_TRANSFORM  # From the recording device to the pixels that the picture is made for.
        # How much larger than those pixels the frame is. The page is written that much larger, unless a mode sets it.
        self.stretch = (1, 1)
        # The size, in pixels of the device, of those that a WMF counts its viewport, clip regions and SetDibToDev in.
        self.picture_pixel = (1, 1)
        # Fonts lay out recorded text: its advances and bounds.
        self.fonts = fonts if fonts is not None else FontCollection()
        self.device = device
        self.micrometres = device.micrometres
        self.records: list = []
        mapping = Mapping.pixels(device=device)
        mapping.surface_width = device.pixels[0] if page_width is None else page_width
        self._state = RecordingState(mapping)
        if device.printer:
            self._state.font_index = STOCK_OBJECT | DEVICE_DEFAULT_FONT
        # What changing the clip region may cost.
        self._budget = GeometryBudget.for_picture(
            *device.pixels, DEFAULT_MAX_GEOMETRY_POINTS, DEFAULT_MAX_BITMAP_PIXELS, DEFAULT_MAX_PAINTED_PIXELS
        )
        self._turned_pixels = lru_cache(4)(region_pixels)  # A loop often sets the same large clip rectangle again.

    # Bookkeeping -----------------------------------------------------------

    def copy_record(self, record) -> bool:
        if self._as_windows:
            self._check_usable()
            self._budget.grow(len(record.to_bytes()))
            self.records.append(record)
        return self._as_windows

    def set_entries_of(self, handle: Handle, update: PaletteUpdate) -> None:
        """What GDI writes for SetPaletteEntries with an object of the file that isn't a palette. The call fails."""
        slot = self._object(self._state, handle).slot
        if self._as_windows and slot is not None:
            self.copy_record(variable.SetPaletteEntries(slot, update.start, self._entries(update)))
            self._state = self._state.snapshot()
            self._collect(self._state, update.entries)

    def prepare(self, call: Call):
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
        self._budget.grow(sum(len(record.to_bytes()) for record in records))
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
            free, capacity = list(state.file.free), state.file.capacity
            if free:
                slot = free.pop()
            else:
                slot, capacity = capacity, capacity + 1
            entry = replace(entry, slot=slot)
            objects = state.file.objects | {handle.serial: entry}
            state.file = replace(state.file, objects=objects, free=tuple(free), capacity=capacity)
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

    # Geometry ----------------------------------------------------------------

    def _device(self, state: RecordingState, x: int, y: int) -> tuple[int, int]:
        return pixel_at(state.mapping.device_point(x, y))

    def _device_box(self, state: RecordingState, points) -> Rect | None:
        """The device pixels points cover; under rotation or shear in
        GM_ADVANCED, the pixels their exact 28.4 positions lie across."""
        if state.mapping.rotated and state.mapping.graphics_mode == GM_ADVANCED:
            return pixels_across(wrapped_point(state.mapping.fixed_point(x, y)) for x, y in points)
        return box_around(self._device(state, x, y) for x, y in points)

    def _path_box(self, state: RecordingState, points) -> Rect | None:
        """The pixels of lines through logical points, which GM_ADVANCED never rounds to whole ones."""
        if state.mapping.graphics_mode == GM_ADVANCED:
            return pixels_across(wrapped_point(state.mapping.fixed_point(x, y)) for x, y in points)
        return self._device_box(state, points)

    def _device_rect(
        self, state: RecordingState, left: int, top: int, right: int, bottom: int, *, rectangle: bool, wide: bool
    ) -> Rect | None:
        """The inclusive device box of a logical box, as bounds count it, or None for one without a pixel.

        Under rotation or shear it spans the pixels its four corners' exact
        positions lie across, the last corner completed from the other three;
        the far edges are exclusive except for a rectangle's. Only a rectangle
        has one otherwise: in GM_COMPATIBLE the device right and bottom edges
        are moved in by one pixel, but not a ``wide`` pen's while the DC has a
        world transform; in GM_ADVANCED the mapped edges are used as they are.
        """
        mapping = state.mapping
        # Without a pen only the interior is drawn.
        inset = int(not rectangle or state.pen_object.style == PS_NULL)
        if mapping.rotated:
            corners = ((left, top), (right, top), (left, bottom))
            exact = first, across, down = [wrapped_point(mapping.figure_point(x, y)) for x, y in corners]
            exact.append(tuple(a + b - c for a, b, c in zip(across, down, first, strict=True)))
            x0, y0, x1, y1 = pixels_across(exact)
            return x0, y0, x1 - inset, y1 - inset
        whole = mapping.translation_only and not wide  # Its pixels have 32 bits, others' their 28.4 positions.
        ends = mapping.region_point(left, top), mapping.region_point(right, bottom)
        x0, y0, x1, y1 = box_around(map(wrapped_point if whole else pixel_at, ends))
        if mapping.graphics_mode == GM_COMPATIBLE and not (wide and _world_left(mapping)):
            x1, y1 = x1 - 1, y1 - 1
            if x1 < x0 or y1 < y0:
                return None
        if inset or not whole:
            return x0, y0, x1 - inset, y1 - inset
        # The outline goes through 28.4, which can wrap, but not the interior within it.
        outline = *pixel_at((x0, y0)), *pixel_at((x1, y1))
        if x1 - x0 < 2 or y1 - y0 < 2 or state.brush_null:
            return outline if outline[0] <= outline[2] and outline[1] <= outline[3] else None
        return united(outline, (x0 + 1, y0 + 1, x1 - 1, y1 - 1))

    @staticmethod
    def _mirrored(state: RecordingState) -> tuple[bool, bool]:
        """Whether the page runs leftward, and whether it runs upward, on the device."""
        across, down = state.mapping.page_scale
        return across < 0, down < 0

    def _reversed(self, state: RecordingState) -> tuple[bool, bool]:
        """Whether logical x runs leftward, and logical y upward, on the device: through the world, then the page."""
        across, down = self._mirrored(state)
        return across != (state.mapping.world[0] < 0), down != (state.mapping.world[3] < 0)

    def _shape_box(self, state: RecordingState, a) -> tuple[Rect, Rect | None]:
        """A shape's logical box, and the box its record holds.

        In GM_COMPATIBLE both have their edges in device order, but under
        rotation or shear only the record's. Those go to 28.4 device units and
        back, the far ones moved in by a pixel. A shape less than a pixel wide
        or high has no record. It still counts in the bounds if it is drawn.
        """
        left, top, right, bottom = (a[key] for key in ("left", "top", "right", "bottom"))
        if state.mapping.graphics_mode != GM_COMPATIBLE:
            return (left, top, right, bottom), (left, top, right, bottom)
        if not state.mapping.rotated:
            across, down = self._reversed(state)
            left, right = sorted((left, right), reverse=across)
            top, bottom = sorted((top, bottom), reverse=down)
        near, far = (wrapped_point(point) for point in state.mapping.fixed_points(((left, top), (right, bottom))))
        x0, y0, x1, y1 = box_around((near, far))  # They are out of order if they wrapped.
        near, far = (x0, y0), (x1 - 16, y1 - 16)
        if far[0] < near[0] or far[1] < near[1]:
            return (left, top, right, bottom), None
        logical = state.mapping.fixed_logical_point
        return (left, top, right, bottom), (*logical(*near), *logical(*far))

    def _stroked(self, state: RecordingState, box: Rect | None, *, frame: bool = False, fixed_points=()) -> Rect | None:
        """A figure's device box, as a stroke reaches past it.

        A wide stroke reaches its 28.4 extent past the figure, here the device
        box with any exact 28.4 points; the low edges round down and the high
        edges up. A figure that only joins the open path has no box yet, and
        one that GDI fails to stroke has none at all.
        """
        if (box is None and not fixed_points) or state.recording_path:
            return None
        reach = state.extent(frame=frame)
        corners = [*(point for point in fixed_points)]
        if box is not None:
            corners += [(box[0] * 16, box[1] * 16), (box[2] * 16, box[3] * 16)]
        if reach == (0, 0):
            if not fixed_points:
                return box
            return united(box, box_around((x >> 4, y >> 4) for x, y in fixed_points))
        wide = widened_box(box_around(corners), reach)
        return wide and (wide[0] >> 4, wide[1] >> 4, -(-wide[2] >> 4), -(-wide[3] >> 4))

    def _wide(self, state: RecordingState) -> bool:
        """Whether lines reach past their figure. A path's are measured before the pen strokes them."""
        return not state.recording_path and state.extent() != (0, 0)

    def _start(self, state: RecordingState, *, line=False) -> tuple[tuple, tuple, tuple]:
        """The current position for a *To call's bounds: logical points, exact
        28.4 points, then device pixels.

        The line starts from the device point drawing last left, if that still
        holds, even when the transform has changed since: for a wide pen the
        exact point, for a one-pixel pen or a path the pixels it lies across.
        A plain ``line`` starts from the logical point instead, but not after a
        figure that PolyDraw closed: there the device point is the figure's first.
        """
        logical, device = state.current.logical, state.current.device
        plain = line and logical is not None and state.plain_line
        if device is None or (plain and device == state.mapping.figure_point(*logical)):
            return (logical,), (), ()
        if self._wide(state):
            return (), (device,), ()
        left, top, right, bottom = pixels_across((device,))
        return (), (), ((left, top), (right, bottom))

    def _line_box(self, state: RecordingState, points, start=((), (), ())) -> Rect | None:
        """The stroked device box of lines or curves through logical points.

        ``start`` is what ``_start`` gives of the current position. In
        GM_ADVANCED a wide stroke reaches out from the exact 28.4 points.
        """
        logical, exact, pixels = start
        points = (*logical, *points)
        if self._wide(state) and state.mapping.graphics_mode == GM_ADVANCED:
            exact += tuple(wrapped_point(point) for point in state.mapping.fixed_points(points))
            return self._stroked(state, box_around(pixels), fixed_points=exact)
        box = self._path_box(state, points)
        if pixels:
            box = united(box, box_around(pixels))
        return self._stroked(state, box, fixed_points=exact)

    def _clipped(self, state: RecordingState, box: Rect | None) -> Rect | None:
        """Record bounds are clipped like the header's."""
        for clip in (state.clip_box, state.meta_box):
            if box is not None and clip is not None:
                box = common_box(box, clip)
        return box and tuple(map(int32, box))

    def _draw(self, state: RecordingState, box: Rect | None) -> None:
        """Account the device box of a figure whose record has no bounds."""
        state.file = replace(state.file, pending=united(state.file.pending, box))

    def _bounds(self, state: RecordingState) -> Rect | None:
        """The header's bounds, which only count what the clip region lets through.

        GDI clips the box around all pending figures, not each of them. One
        that lies outside the clip region can so widen that box within it.
        """
        return united(state.file.bounds, self._clipped(state, state.file.pending))

    def _settle(self, state: RecordingState, bounds: Rect | None = None) -> None:
        """Account a record's own ``bounds``, already clipped, after what is pending."""
        state.file = replace(state.file, bounds=united(self._bounds(state), bounds), pending=None)

    # Translation -------------------------------------------------------------

    def _record(self, call: Call, state: RecordingState) -> list:
        name, a = call.name, call.kwargs
        records: list = []
        if name == "save_dc":
            state.saved_clips += state.clip.beyond(self._saved[-1].clip if self._saved else ClipRegion())
            self._budget.keep(state.saved_clips)
            return [fixed.SaveDC()]
        if name in STATE_CALLS:
            records = self._change_state(name, a, state)
            extents = name in _EXTENT_CALLS and MM_TEXT <= a.get("mode", MM_TEXT) <= MM_ANISOTROPIC
            if extents and (self._stretched(state) or self._as_drawn and state.mapping.mode == MM_ISOTROPIC):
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
        state.use_transform(name)
        if name in TEXT_CALLS:
            state.realize_font()
        if state.recording_path and name in _PATH_CALLS:
            self._follow_path(call, state)
        handler(a, state, records)
        if name == "arc_to":
            state.transform_changed = False  # Used once the line to the arc has its start.
        if records and self._page_width is not None:
            records = self._follow_layout(state, records)
        return records

    def _follow_layout(self, state: RecordingState, records: list) -> list:
        """The records of a drawing call, after what they need written as the layout has changed since it was."""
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
        for record in records:
            if isinstance(record, text.ExtTextOutW):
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

    def _written_extents(self, state: RecordingState) -> tuple[tuple[int, int], tuple[int, int]]:
        """The extents of the page, in units so fine that the viewport can be a part of a pixel larger."""
        window, viewport = state.mapping.extents
        if not self._stretched(state):
            return window, viewport
        return enlarged(window, viewport, self.stretch)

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

    # Objects

    def _created(self, state: RecordingState, entry: RecordedObject) -> None:
        # Preparation and application are sequential, so the next handle
        # serial is the one this creation will receive.
        state.file = replace(state.file, objects=state.file.objects | {self._next_handle: entry})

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

        geometric = bool(style & 0x00010000)
        self._created(
            state,
            RecordedObject(
                "pen",
                create,
                width=width if geometric else 0,
                style=style & 15,
                miter=geometric and style & 0x0000F000 == 0x00002000,
                square=geometric and style & 0x00000F00 == 0x00000100,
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
        font = _log_font(a["font"])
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
        if self._as_windows and usage == DIB_PAL_INDICES and _depth(block[0]) in (16, 32):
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

    def _record_text_out(self, a, state, records):
        self._record_ext_text_out({**a, "options": 0, "rectangle": None, "advances": ()}, state, records)

    def _text_context(self, state: RecordingState) -> RasterContext:
        """A raster DC in the recording DC's text state, to lay out text."""
        context = RasterContext.measuring(replace(state.snapshot(), path=None, recording_path=False), fonts=self.fonts)
        context._font_xform = self._font_xform
        return context

    def _text_scales(self, state: RecordingState) -> tuple[float, float]:
        """A GM_COMPATIBLE record's font transform: 0.01 mm per logical unit on the reference device."""
        if self._font_xform is not None:
            if all(self._font_xform):
                return self._font_xform  # A played record keeps what it has.
        elif state.mapping.graphics_mode == GM_ADVANCED:
            return 0.0, 0.0
        # The page transform alone: a world transform left from GM_ADVANCED
        # still places the text but does not enter the scales.
        mapping = state.mapping
        rounded = self.scale_rounding
        sx, sy = (rounded(Fraction(v, w)) for w, v in zip(*mapping.extents, strict=True))
        if mapping.rtl:
            sx = -sx  # A mirrored DC's page runs leftward.
        (px, py), (mx, my) = self.device.pixels, self.device.millimetres
        if self._as_drawn:
            # Playback stretches letters by the ratio of the scales. A WMF's letters aren't stretched,
            # so the shape of the device's pixels, which aren't quite square, must not enter.
            py, my = px, mx
        across, down = rounded(rounded(sx * 100) * mx), rounded(rounded(sy * 100) * my)
        return rounded(Fraction(across) / px), rounded(Fraction(down) / py)

    def _text_record(self, state, x, y, units, options, rectangle, advances, bounds):
        data = b"".join(ord(unit).to_bytes(2, "little") for unit in units)
        data += bytes(-len(data) % 4)
        dx_offset = 0x4C + len(data)
        data += b"".join(struct.pack("<i", value) for value in advances)
        return text.ExtTextOutW(
            bounds or EMPTY_BOX,
            state.mapping.graphics_mode if self._font_xform is None else GM_COMPATIBLE,
            *self._text_scales(state),
            x,
            y,
            len(units),
            0x4C,
            options,
            tuple(rectangle) if options & (ETO_OPAQUE | ETO_CLIPPED) else EMPTY_BOX,
            dx_offset,
            data,
        )

    def _as_replayed(self, state, a, drawn, units, advances):
        """The options and advances with which a replay, which is in GM_ADVANCED, places the letters as they are
        ``drawn``, and the current position that it leaves."""
        given = a.get("options", 0)
        packed = self._text_context(state).language_pack_draws(a)
        pixels = float(max(map(abs, state.mapping.linear_scale)))
        played = IDENTITY_TRANSFORM if self._stretched(state) else self.played
        world = multiply(tuple(map(float32, state.mapping.device_world)), played)
        if not pixels or world is None:
            return given, advances, drawn.position
        # Playback has the page in its world transform, no layout, and no record of the extra spacing.
        alignment, options = written_reading(state, given)
        lettering = replace(state.text_state, alignment=alignment, character_extra=0)
        mapping = Mapping.pixels(world=world, graphics_mode=GM_ADVANCED, device=state.mapping.device)
        context = RasterContext.measuring(
            replace(state.snapshot(), path=None, recording_path=False, mapping=mapping, text_state=lettering),
            fonts=self.fonts,
        )
        context.set_font_xform(*self._text_scales(state))
        a = a | {"text": UnicodeText(units), "options": options, "advances": advances}
        if context.language_pack_draws(a) and not packed:
            given, a["options"] = given | ETO_IGNORELANGUAGE, options | ETO_IGNORELANGUAGE

        def replay(advances):
            return context.prepare_text(a | {"advances": advances})[0]

        advances = fitted_advances(drawn, replay, advances, pixels, step=2 if options & ETO_PDY else 1)
        return given, advances, replay(advances).position

    def _text_rectangle(self, state, rectangle) -> Rect | None:
        """A text rectangle as the inclusive device box it fills."""
        (x0, y0), (x1, y1) = (state.mapping.device_point(*rectangle[:2]), state.mapping.device_point(*rectangle[2:]))
        left, right, top, bottom = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
        return (left, top, right - 1, bottom - 1) if left < right and top < bottom else None

    def _text_box(self, state, a, box) -> Rect | None:
        """The pixels of a text and its rectangle, of which ``box`` is what the text covers."""
        options, rectangle = a.get("options", 0), a.get("rectangle")
        bounds = None
        if box is not None:
            left, top = pixel_at(box[:2])
            bounds = (left, top, left + box[2] - box[0] - 1, top + box[3] - box[1] - 1)
        if options & ETO_CLIPPED and rectangle is not None:
            clip = self._text_rectangle(state, rectangle)
            bounds = common_box(bounds, clip) if bounds is not None and clip is not None else None
        if options & ETO_OPAQUE and rectangle is not None:
            bounds = united(bounds, self._text_rectangle(state, rectangle))
        return bounds

    def _record_poly_text_out(self, a, state, records):
        """Windows writes a text record for each, and gives the last the bounds of all.

        It writes the texts from a rejected one on too, which a replay draws, and
        has the language pack draw them. They are kept as they were drawn, unless
        it is ``as_windows``.
        """
        accepted, bounds, written = list(accepted_texts(a["texts"])), None, []
        for index, given in enumerate(a["texts"] if self._as_windows else accepted):
            drawn = index < len(accepted)
            # One that is rejected has the measures of a plain text.
            plain = ETO_GLYPH_INDEX | (ETO_PDY if given.advances else 0)
            measured = vars(accepted[index] if drawn else replace(given, options=given.options & plain))
            options = a["texts"][index].options
            state.use_transform("ext_text_out")
            state.realize_font()
            context = self._text_context(state)
            if state.recording_path and drawn:
                self._follow_text(Call("ext_text_out", tuple(measured.items())), state)
            if not self._as_windows and context.language_pack_draws(measured | {"options": options}):
                options |= ETO_IGNORELANGUAGE
            units, advances, box, position, fixed_position, _ = context.measure_text(
                measured, as_windows=self._as_windows
            )
            if self._as_windows and isinstance(given.text, GlyphIndices) and not given.advances:
                # Windows takes the indices for characters here, and keeps their widths, not those that it draws.
                characters = measured | {"text": UnicodeText(units), "options": 0}
                advances = context.measure_text(characters, as_windows=True)[1]
            if options & ETO_PDY and len(advances) < 2 * len(units):
                advances += (0,) * len(units)  # Whatever Windows finds there.
            written.append((given.x, given.y, units, options, given.rectangle or EMPTY_BOX, advances))
            if drawn:
                bounds = united(bounds, self._text_box(state, measured, box))
                state.text_ended(position, fixed_position)
        if not written:
            return
        bounds = None if state.recording_path else self._clipped(state, bounds)
        *others, last = written
        records.extend(self._text_record(state, *arguments, None) for arguments in others)
        records.append(self._text_record(state, *last, bounds))
        self._settle(state, bounds)

    def _record_ext_text_out(self, a, state, records):
        content, options = a["text"], a.get("options", 0)
        rectangle, advances = a.get("rectangle"), tuple(a.get("advances", ()))
        opaque = self._text_rectangle(state, rectangle) if rectangle is not None and options & ETO_OPAQUE else None
        # Windows writes no record of glyphs that a string of bytes names, though its header has their bounds.
        unwritten = self._as_windows and isinstance(content, GlyphIndices) and content.encoded
        records = [] if unwritten else records
        if not content:
            if opaque is not None:
                bounds = self._clipped(state, opaque)
                if not isinstance(content, EncodedText):
                    # GDI records the empty call of a wide string, then fills the rectangle as glyph output.
                    records.append(self._text_record(state, a["x"], a["y"], "", options, rectangle, (), None))
                    options |= ETO_GLYPH_INDEX
                records.append(self._text_record(state, a["x"], a["y"], "", options, rectangle, (), bounds))
                self._settle(state, bounds)  # The rectangle is painted, even inside a path bracket.
            return
        if options & ETO_PDY and not advances:
            return  # The call fails.
        units, advances, box, position, fixed_position, borrowed = self._text_context(state).measure_text(
            a, as_windows=self._as_windows, spaced=self._as_drawn
        )
        end = position
        if self._as_drawn and advances and state.mapping.graphics_mode == GM_COMPATIBLE:
            drawn, _ = self._text_context(state).prepare_text(a)
            options, advances, end = self._as_replayed(state, a, drawn, units, advances)
            position, fixed_position = drawn.position, drawn.fixed_position
        # Text in a path paints nothing and records no bounds.
        bounds = None if state.recording_path else self._clipped(state, self._text_box(state, a, box))
        # Only the header has the bounds of a text that the language pack takes another font for.
        written = None if borrowed else bounds
        records.append(self._text_record(state, a["x"], a["y"], units, options, rectangle, advances, written))
        if position is not None and end not in (None, position):
            records.append(fixed.MoveToEx(*position))
        self._settle(state, bounds)
        self._record_borrowed_fonts(state, borrowed, records)
        state.text_ended(position, fixed_position)

    def _record_borrowed_fonts(self, state, steps, records):
        """Fonts that the language pack makes and deletes itself, in the slots that the file has free."""
        slots, free, capacity = {0: state.font_index}, list(state.file.free), state.file.capacity
        for step in steps:
            if step.request is not None:
                if free:
                    slots[step.number] = free.pop()
                else:
                    slots[step.number], capacity = capacity, capacity + 1
                records.append(
                    variable.ExtCreateFontIndirectW(slots[step.number], _log_font(step.request), FONT_EXTENSION)
                )
            elif step.deleted:
                records.append(fixed.DeleteObject(slots[step.number]))
                free.append(slots[step.number])
            else:
                records.append(fixed.SelectObject(slots[step.number]))
        state.file = replace(state.file, free=tuple(free), capacity=capacity)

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

    def _record_restore_dc(self, a, state, records):
        # A save named by its number is recorded counted back from the last one.
        records.append(fixed.RestoreDC(self._saved_index(a["saved_dc"]) - len(self._saved)))

    def _world_direction(self, state) -> int:
        """The arc direction in world space, where playback takes it.

        GM_COMPATIBLE has it in device space, so a page mirrored along one
        axis reverses it. Where the mode fixes the scale, GDI goes by the mode
        alone: the units of all but MM_TEXT run upward.
        """
        mapping, mode = state.mapping, state.mapping.mode
        if mapping.graphics_mode != GM_COMPATIBLE:
            return state.arc_direction
        across, down = self._mirrored(state)
        if self._page_width is not None:
            across ^= mapping.rtl  # The layout mirrors the page too, which Windows doesn't count.
        elif mode not in (MM_ISOTROPIC, MM_ANISOTROPIC):
            across, down = False, mode != MM_TEXT
        return state.arc_direction if across == down else 3 - state.arc_direction

    def _arc_direction(self, state, records):
        direction = self._world_direction(state)
        if direction != state.file.arc_direction:
            records.append(fixed.SetArcDirection(direction))
            state.file = replace(state.file, arc_direction=direction)

    # Drawing

    @staticmethod
    def _box_figures(state: RecordingState) -> BoxFigures:
        """The figures of the recording DC as they are drawn, by its transform and arc direction."""
        drawn = DrawingState(replace(state.mapping), arc_direction=state.arc_direction, recording_path=True)
        if state.pen_object.style == PS_NULL and state.mapping.graphics_mode != GM_ADVANCED:
            drawn.pen = replace(drawn.pen, style=PS_NULL)  # It makes the shape a little larger.
        elif state.pen_object.style == PS_INSIDEFRAME:
            drawn.pen = raster_pen(state.pen_object)
        return BoxFigures(drawn)

    def _draw_figure(self, state, name, a) -> None:
        """Account a shape by the points of its figure, control points included."""
        figures = self._box_figures(state)
        figure = figures.figure(name, a, figures.state.realize_pen())
        points = [point for command in figure.path.commands for point in command] if figure is not None else ()
        if figure is not None and figure.covered:  # A pen wider than its box fills that, and reaches no further.
            self._draw(state, pixels_across(points))
            return
        box, points = (None, points) if self._wide(state) else (pixels_across(points), ())
        self._draw(state, self._stroked(state, box, frame=name == "rectangle", fixed_points=points))

    def _record_box(self, a, state, records, record_type, *extra):
        outer, inner = self._shape_box(state, a)
        self._arc_direction(state, records)  # Drawn the same either way, but recorded.
        if inner is not None:
            records.append(record_type(*inner, *extra))
        style = state.pen_object.style
        if style == PS_NULL and state.brush_null:
            return  # Neither outline nor interior is drawn.
        rectangle = record_type is fixed.Rectangle or 0 in extra  # Without round corners it is a rectangle.
        wide = state.extent() != (0, 0)
        advanced = state.mapping.graphics_mode == GM_ADVANCED
        left, top, right, bottom = outer
        left, right = state.mapping.shape_edges(left, right, twice=rectangle and wide)
        curve = None
        if not (rectangle or advanced or state.mapping.rotated):
            place = {"left": left, "top": top, "right": right, "bottom": bottom}
            curve = self._box_figures(state).compatible_box("ellipse", place)
        if style == PS_NULL and curve is not None and 1 in (curve.right - curve.left, curve.bottom - curve.top):
            return  # Without an outline it is smaller than its box, which leaves nothing of a pixel.
        if (
            (style == PS_INSIDEFRAME and wide)
            or not rectangle
            and (advanced or style == PS_NULL or curve is not None and curve.corners)
        ):
            curved = "ellipse" if record_type is fixed.Ellipse else "round_rect"
            self._draw_figure(state, "rectangle" if rectangle else curved, a)
            return
        box, points = None, ()
        if curve is not None:
            # Its far edges stay in the bounds once the DC has held a world transform.
            inset = int(not state.world_transformed)
            if not (inset and curve.empty):
                box = curve.left, curve.top, curve.right - inset, curve.bottom - inset
        elif rectangle and advanced and wide:
            # A wide pen reaches out from where the corners are exactly.
            corners = ((left, top), (right, top), (right, bottom), (left, bottom))
            points = tuple(wrapped_point(state.mapping.fixed_point(x, y)) for x, y in corners)
        else:
            box = self._device_rect(state, left, top, right, bottom, rectangle=rectangle, wide=wide)
        self._draw(state, self._stroked(state, box, frame=rectangle, fixed_points=points))

    def _record_rectangle(self, a, state, records):
        self._record_box(a, state, records, fixed.Rectangle)

    def _record_ellipse(self, a, state, records):
        self._record_box(a, state, records, fixed.Ellipse)

    def _record_round_rect(self, a, state, records):
        self._record_box(a, state, records, fixed.RoundRect, a["ellipse_width"], a["ellipse_height"])

    def _radial(self, a, state, records, record_type, name):
        """Arcs, chords and pies count only the drawn sweep, and a pie its centre."""
        _, inner = self._shape_box(state, a)
        self._arc_direction(state, records)
        if inner is not None:
            radials = a["start_x"], a["start_y"], a["end_x"], a["end_y"]
            if self._as_drawn and state.mapping.graphics_mode == GM_COMPATIBLE:
                if inner[0] == inner[2] or inner[1] == inner[3]:
                    self._flat_arc(a, state, records, name)
                    return
                radials = self._moved_radials(a, inner)
            records.append(record_type(*inner, *radials))
        self._draw_figure(state, name, a)

    def _flat_arc(self, a, state, records, name):
        """The part of a line that is drawn in a box a pixel wide, where a replay draws all of it."""
        figures = self._box_figures(state)
        figure = figures.figure(name, a, figures.state.realize_pen())
        if figure is not None:
            curves = figure.path.commands
            corners = curves[0][0], *(curve[-1] for curve in curves)
            line = {"points": tuple(state.mapping.fixed_logical_point(*corner) for corner in corners)}
            (self._record_polyline if name == "arc" else self._record_polygon)(line, state, records)

    @staticmethod
    def _moved_radials(a, box) -> tuple[int, int, int, int]:
        """Points in the same directions from the centre of the recorded ``box`` as those of the call have from its own.

        They are far out, so that rounding turns them little.
        """
        result = []
        for x, y in ((a["start_x"], a["start_y"]), (a["end_x"], a["end_y"])):
            across = Fraction(2 * x - a["left"] - a["right"], abs(a["right"] - a["left"]))
            down = Fraction(2 * y - a["top"] - a["bottom"], abs(a["bottom"] - a["top"]))
            longest = max(abs(across), abs(down)) or 1
            for part, near, far in ((across, box[0], box[2]), (down, box[1], box[3])):
                result.append(rounded(Fraction(near + far, 2) + part / longest * RADIAL_LENGTH * abs(far - near)))
        return tuple(result)

    def _record_arc(self, a, state, records):
        self._radial(a, state, records, fixed.Arc, "arc")

    def _record_chord(self, a, state, records):
        self._radial(a, state, records, fixed.Chord, "chord")

    def _record_pie(self, a, state, records):
        self._radial(a, state, records, fixed.Pie, "pie")

    def _arc_to_path(self, state, a):
        """The arc a metafile DC strokes for ArcTo.

        In GM_COMPATIBLE that is the one Arc draws, until the DC has had a
        world transform. A wide inside-frame pen insets the call's box at its
        corners, as in GM_ADVANCED whatever the mode; one wider than the box
        gives None.
        """
        box, inner = self._shape_box(state, a)
        width, pen = 0, state.pen_object
        if pen.style == PS_INSIDEFRAME:
            geometric = pen.realize is not None and pen.realize[0] == "ext_create_pen"
            if geometric or not is_hairline(pen.width, state.mapping):
                width, inner = pen.width, box
        if state.mapping.graphics_mode == GM_COMPATIBLE and not width:
            if not state.world_transformed:
                return self._box_figures(state).compatible_arc(a)
            inner = box
        box, inner = (
            (*state.mapping.shape_edges(left, right), top, bottom) for left, top, right, bottom in (box, inner)
        )
        return advanced_arc(
            state.mapping,
            inner[0::2] + inner[1::2],
            (a["start_x"], a["start_y"]),
            (a["end_x"], a["end_y"]),
            direction=3 - state.arc_direction if state.mapping.rtl else state.arc_direction,
            inside_frame=width,
            radial_box=box[0::2] + box[1::2],
        )

    def _stroke_from_position(self, state, path):
        """Account a line from the current position into ``path``; move to where it ends."""
        points = [point for command in path.commands for point in command]
        logical, exact, pixels = self._start(state)
        wide = self._wide(state)
        if wide and state.mapping.graphics_mode == GM_ADVANCED:
            logical, exact = (), (*exact, *state.mapping.fixed_points(logical))
        start = united(self._path_box(state, logical), box_around(pixels))
        if not wide:
            # A thin figure spans the pixels its 28.4 points lie across.
            start, exact, points = united(pixels_across(points), start), (), ()
        self._draw(state, self._stroked(state, start, fixed_points=(*exact, *points)))
        state.ended_at(path.commands[-1][-1])

    def _record_arc_to(self, a, state, records):
        outer, inner = self._shape_box(state, a)
        self._arc_direction(state, records)
        if inner is None:
            return
        start, end = (a["start_x"], a["start_y"]), (a["end_x"], a["end_y"])
        records.append(fixed.ArcTo(*inner, *start, *end))
        path = self._arc_to_path(state, a)
        if path is None:
            return  # A box narrower than an inside-frame pen: the call does nothing.
        self._stroke_from_position(state, path)

    def _record_move_to(self, a, state, records):
        records.append(fixed.MoveToEx(a["x"], a["y"]))
        state.move_to(a["x"], a["y"])

    def _record_line_to(self, a, state, records):
        records.append(fixed.LineTo(a["x"], a["y"]))
        self._draw(state, self._line_box(state, ((a["x"], a["y"]),), self._start(state, line=True)))
        state.drawn_to(a["x"], a["y"])

    def _points(self, a, state, records, wide, narrow, *, key="points", to=False):
        points = tuple(tuple(point) for point in a[key])
        # The *To forms start from the current position, unless PolyDraw
        # opens with a move.
        moves = "types" in a and a["types"][:1] == bytes((PT_MOVETO,))
        start = self._start(state) if to and not moves else ((), (), ())
        figure = narrow in (variable.Polyline16, variable.Polygon16)
        if figure and not points:
            return  # The call fails.
        drawn = not figure or len(points) > 1
        bounds = self._clipped(state, self._line_box(state, points, start)) if drawn else None
        record_type = narrow if _fits16(points) else wide
        extra = (a["types"],) if "types" in a else ()
        records.append(record_type(bounds or EMPTY_BOX, points, *extra))
        self._settle(state, bounds)
        if to and points:
            if "types" not in a:
                state.drawn_to(*points[-1])
            elif _poly_draw_valid(a["types"], len(points)):  # An invalid PolyDraw is recorded but moves nothing.
                state.poly_drawn(points, a["types"])

    def _record_polyline(self, a, state, records):
        self._points(a, state, records, variable.Polyline, variable.Polyline16)

    def _record_polygon(self, a, state, records):
        self._points(a, state, records, variable.Polygon, variable.Polygon16)

    def _record_poly_bezier(self, a, state, records):
        self._points(a, state, records, variable.PolyBezier, variable.PolyBezier16)

    def _record_polyline_to(self, a, state, records):
        self._points(a, state, records, variable.PolylineTo, variable.PolylineTo16, to=True)

    def _record_poly_bezier_to(self, a, state, records):
        self._points(a, state, records, variable.PolyBezierTo, variable.PolyBezierTo16, to=True)

    def _record_poly_draw(self, a, state, records):
        self._points(a, state, records, variable.PolyDraw, variable.PolyDraw16, to=True)

    def _figures(self, figures, state, records, wide, narrow):
        figures = tuple(tuple(tuple(point) for point in figure) for figure in figures)
        flat = tuple(point for figure in figures for point in figure)
        closed = narrow is variable.PolyPolygon16
        if closed and len(flat) < 2 and not self.replaying:
            return  # The call fails.
        drawn = not closed or min(map(len, figures)) > 1
        bounds = self._clipped(state, self._line_box(state, flat)) if drawn else None
        record_type = narrow if _fits16(flat) else wide
        records.append(record_type(bounds or EMPTY_BOX, figures))
        self._settle(state, bounds)

    def _record_poly_polygon(self, a, state, records):
        if not a["polygons"]:
            records.append(variable.PolyPolygon16(EMPTY_BOX, ()))  # The call fails.
            return
        self._figures(a["polygons"], state, records, variable.PolyPolygon, variable.PolyPolygon16)

    def _record_poly_polyline(self, a, state, records):
        self._figures(a["polylines"], state, records, variable.PolyPolyline, variable.PolyPolyline16)

    def _record_angle_arc(self, a, state, records):
        x, y, radius = a["x"], a["y"], a["radius"]
        records.append(fixed.AngleArc(x, y, radius & 0xFFFFFFFF, a["start"], a["sweep"]))
        box = circle_box(x, y, radius)
        if box is None:
            return  # The call fails.
        path = angle_arc_figure(state.mapping, box, a["start"], a["sweep"])
        self._stroke_from_position(state, path)

    def _record_set_pixel(self, a, state, records):
        records.append(fixed.SetPixelV(a["x"], a["y"], a["color"]))
        place = wrapped_point if state.mapping.translation_only else pixel_at
        x, y = place(state.mapping.device_point(a["x"], a["y"]))
        self._draw(state, (x, y, x, y) if x < 0x7FFFFFFF and y < 0x7FFFFFFF else None)

    def _record_flood_fill(self, a, state, records):
        self._record_ext_flood_fill(a | {"mode": FLOODFILLBORDER}, state, records)

    def _record_ext_flood_fill(self, a, state, records):
        records.append(fixed.ExtFloodFill(a["x"], a["y"], a["color"], a["mode"]))
        # A flood can reach anywhere: it claims the whole reference device.
        width, height = self.device.pixels
        self._draw(state, (0, 0, width - 1, height - 1))

    # Paths

    def _record_begin_path(self, a, state, records):
        records.append(fixed.BeginPath())
        state.recording_path, state.path = True, RecordedPath()

    def _path_context(self, state: RecordingState) -> RasterContext:
        """A raster DC that holds the path of the recording DC, to add to it or widen it as raster does."""
        own = replace(state.snapshot(), pen=raster_pen(state.pen_object))
        return RasterContext.measuring(own)

    def _follow_path(self, call: Call, state: RecordingState) -> None:
        """Add what a call adds to the path of the recording DC.

        In GM_COMPATIBLE, ArcTo builds its figure as in GM_ADVANCED, but from
        its inclusive box, as the recording DC does.
        """
        if call.name in TEXT_CALLS:
            self._follow_text(call, state)
            return
        if call.name in BOX_SHAPES and self._shape_box(state, call.kwargs)[1] is None:
            return  # It records and draws nothing.
        compatible = state.mapping.graphics_mode != GM_ADVANCED
        path = None
        if call.name == "arc_to" and compatible:
            # The figure the recording DC builds: see _record_arc_to.
            path = self._arc_to_path(state, call.kwargs)
            if path is None:
                return
        try:
            context = self._path_context(state)
            if path is not None:
                context.stroke_from_position(path)
            else:
                context.invoke(call)
        except InvalidOperation:
            return  # The call failed before changing the path, as natively.
        state.path = context.state.path

    def _follow_text(self, call: Call, state: RecordingState) -> None:
        """Add what text adds to a recording DC's path.

        A recording DC adds no glyph outlines: only the ETO_OPAQUE rectangle
        and, in OPAQUE background mode, the run's background. An empty string
        paints its rectangle instead.
        """
        if not call.kwargs["text"]:
            return
        try:
            layout, rectangle = self._text_context(state).prepare_text(call.kwargs)
        except InvalidOperation:
            return  # The call failed before changing the path, as natively.
        for figure in text_path_figures(layout, rectangle, call.kwargs.get("options", 0), outlines=False) or ():
            state.path = state.path.added(figure.commands, figure.closed)

    def _record_close_figure(self, a, state, records):
        records.append(fixed.CloseFigure())

    def _record_flatten_path(self, a, state, records):
        records.append(fixed.FlattenPath())  # It changes neither what the path covers nor its bounds.

    def _record_widen_path(self, a, state, records):
        records.append(fixed.WidenPath())
        if state.path is None:
            return
        with contextlib.suppress(InvalidOperation):  # WidenPath failed and left the path as it was.
            context = self._path_context(state)
            context.widen_path()
            state.path = context.state.path

    def _record_end_path(self, a, state, records):
        records.append(fixed.EndPath())
        state.recording_path = False

    def _record_abort_path(self, a, state, records):
        records.append(fixed.AbortPath())
        state.recording_path, state.path = False, None

    def _consume_path(self, state, records, record_type, *, stroke):
        """Draw the path and discard it. An open one cannot be drawn: the call fails and keeps it."""
        bounds = None
        if not state.recording_path:
            points = [
                point for path in state.path_figures(close=False) for command in path.commands for point in command
            ]
            reach = state.extent() if stroke else (0, 0)
            box = box_around(points)
            if box and reach != (0, 0):
                box = widened_box(box, reach)
            bounds = self._clipped(state, box and pixels_across((box[:2], box[2:])))
            state.path = None
        records.append(record_type(*(bounds or EMPTY_BOX)))
        self._settle(state, bounds)

    def _record_fill_path(self, a, state, records):
        self._consume_path(state, records, fixed.FillPath, stroke=False)

    def _record_stroke_path(self, a, state, records):
        self._consume_path(state, records, fixed.StrokePath, stroke=True)

    def _record_stroke_and_fill_path(self, a, state, records):
        self._consume_path(state, records, fixed.StrokeAndFillPath, stroke=True)

    def _record_select_clip_path(self, a, state, records):
        records.append(fixed.SelectClipPath(a["mode"]))
        if state.recording_path:
            return  # An open path cannot clip: the call fails and keeps it.
        if state.path is not None:
            contours = tuple(list(path.flattened().vertices) for path in state.path_figures(close=True))
            # A path without figures makes no region and keeps the clip. For a very tall one the call fails.
            region = outline_region(contours, state.polygon_fill_mode) if contours else None
            if region is not None:
                self._combine_clip(state, region, a["mode"])
        state.path = None

    # Regions and clipping

    def _region(self, state, handle) -> RegionGeometry:
        return self._object(state, handle).region

    def _drawn_region(self, state, geometry: RegionGeometry) -> Rect | None:
        """The device pixels of a region that is drawn, as its corners map; rotated, its outline is filled."""
        mapping = state.mapping
        if mapping.rotated:
            loops = region_outlines(geometry.rectangles)
            with self._budget.activate():
                return _turned_box([[mapping.figure_point(*point) for point in loop] for loop in loops])
        box = None
        for left, top, right, bottom in geometry.rectangles:
            corners = mapping.region_point(left, top), mapping.region_point(right, bottom)
            x0, y0, x1, y1 = box_around(map(pixel_at, corners))
            if x0 < x1 and y0 < y1:
                box = united(box, (x0, y0, x1 - 1, y1 - 1))
        return box

    def _has_frame(self, state, geometry: RegionGeometry, width: int, height: int) -> bool:
        """Whether GDI can stroke the outline of a region with the pen of this frame."""
        pen = frame_pen(state.mapping, width, height)
        if pen is None or not geometry.rectangles:
            return True
        reach = stroke_reach(*pen, miter_limit=state.miter_limit)
        ends = (((left, top), (right, bottom)) for left, top, right, bottom in geometry.rectangles)
        return (
            widened_box(box_around(state.mapping.figure_point(*end) for pair in ends for end in pair), reach)
            is not None
        )

    def _combine_clip(self, state, region: Region, mode: int) -> None:
        """Change the clip region in one of ExtSelectClipRgn's modes.

        The box of a path's region can hold more than its pixels (``PolygonRegion.box``). It stays with
        the region until a change makes a new one, and so does the outline the region is made of.
        """
        if mode not in range(1, 6):
            return
        clip, clip_box = state.clip.mask, state.clip_box
        if clip is None and mode not in (RGN_AND, RGN_COPY):  # The surface is what changes.
            clip = RegionMask.from_rectangles(((0, 0, *self.device.pixels),))
            clip_box = _kept_box(clip)
        with self._budget.activate():
            box = _kept_box(region)
            if mode == RGN_COPY or clip is None or (mode == RGN_AND and _outlives(region, box, clip, clip_box)):
                state.clip, state.clip_box = state.clip.select(region), box
            elif mode != RGN_AND or not _outlives(clip, clip_box, region, box):
                shared = common_box(clip_box, box) or EMPTY_BOX
                clip = state.clip.select(region_pixels(clip, shared if mode == RGN_AND else clip_box))
                region = region_pixels(region, shared if mode in (RGN_AND, RGN_DIFF) else box)
                state.clip = clip.combine(region, mode, clip_box)
                state.clip_box = _kept_box(state.clip.mask)

    def _record_intersect_clip_rect(self, a, state, records):
        records.append(fixed.IntersectClipRect(**a))
        self._combine_clip_rect(state, "intersect_clip_rect", a, RGN_AND)

    def _record_exclude_clip_rect(self, a, state, records):
        records.append(fixed.ExcludeClipRect(**a))
        self._combine_clip_rect(state, "exclude_clip_rect", a, RGN_DIFF)

    def _combine_clip_rect(self, state, name, a, mode):
        if state.clip.mask is None:
            state.clip, state.clip_box = state.clip.select(UNCLIPPED), _kept_box(UNCLIPPED)
        shape = state.clip_shape(name, **a)
        if isinstance(shape, PolygonRegion):  # A turned rectangle, of which only what the clip reaches counts.
            with self._budget.activate():
                shape = self._turned_pixels(shape, state.clip_box)
                state.clip = state.clip.select(region_pixels(state.clip.mask, state.clip_box))
            state.clip_box = _kept_box(state.clip.mask)
        if shape is not None:  # Or the call fails.
            self._combine_clip(state, shape, mode)

    def _record_offset_clip_region(self, a, state, records):
        records.append(fixed.OffsetClipRgn(a["x"], a["y"]))
        if state.clip.mask is not None:
            dx, dy = state.mapping.clip_displacement(a["x"], a["y"])
            left, top, right, bottom = state.clip_box
            with self._budget.activate():
                moved = state.clip.offset(dx, dy, state.clip_box)
            if moved is not state.clip and state.clip_box != EMPTY_BOX:  # Or the call does nothing.
                state.clip, state.clip_box = moved, (left + dx, top + dy, right + dx, bottom + dy)

    def _record_set_meta_region(self, a, state, records):
        """The clip region narrows the meta region and is then as if never set."""
        records.append(fixed.SetMetaRgn())
        if state.clip_box is not None:
            state.meta_box = self._clipped(state, state.clip_box) or EMPTY_BOX
            state.clip, state.clip_box = ClipRegion(), None

    def _record_select_clip_region(self, a, state, records):
        self._record_ext_select_clip_region({"region": a["region"], "mode": RGN_COPY}, state, records)

    def _record_ext_select_clip_region(self, a, state, records):
        if a["region"] is None:
            if a["mode"] == RGN_COPY:  # Or the call fails, which records nothing.
                records.append(variable.ExtSelectClipRgn(a["mode"], b""))
                state.clip, state.clip_box = ClipRegion(), None
            return
        entry = self._object(state, a["region"])
        if self.picture_pixel != (1, 1):
            self._select_clip(state, records, entry.region.rectangles, a["mode"])
            return
        records.append(variable.ExtSelectClipRgn(a["mode"], entry.region.data))
        if entry.mask is None:
            with self._budget.activate():
                entry.mask = RegionMask.from_rectangles(entry.region.rectangles)
        self._combine_clip(state, entry.mask, a["mode"])

    def _select_clip(self, state, records, rectangles, mode):
        """Clip to rectangles in the pixels of the picture."""
        across, down = self.picture_pixel
        with self._budget.activate():
            mask = RegionMask.from_rectangles(
                (rounded(left * across), rounded(top * down), rounded(right * across), rounded(bottom * down))
                for left, top, right, bottom in rectangles
            )
            region = RegionGeometry(tuple(mask.rectangles()))
        records.append(variable.ExtSelectClipRgn(mode, region.data))
        self._combine_clip(state, mask, mode)

    def _record_fill_region(self, a, state, records):
        geometry = self._region(state, a["region"])
        brush = self._written(state, a["brush"], records)[0]
        bounds = self._clipped(state, self._drawn_region(state, geometry))
        records.append(variable.FillRgn(bounds=bounds or EMPTY_BOX, brush=brush, region=geometry.data))
        self._settle(state, bounds)

    def _record_frame_region(self, a, state, records):
        geometry = self._region(state, a["region"])
        brush = self._written(state, a["brush"], records)[0]
        framed = self._has_frame(state, geometry, a["width"], a["height"])
        bounds = self._clipped(state, self._drawn_region(state, geometry) if framed else None)
        records.append(
            variable.FrameRgn(
                bounds=bounds or EMPTY_BOX,
                brush=brush,
                width=a["width"],
                height=a["height"],
                region=geometry.data,
            )
        )
        self._settle(state, bounds)

    def _record_paint_region(self, a, state, records):
        geometry = self._region(state, a["region"])
        bounds = self._clipped(state, self._drawn_region(state, geometry))
        records.append(variable.PaintRgn(bounds=bounds or EMPTY_BOX, region=geometry.data))
        self._settle(state, bounds)

    def _record_invert_region(self, a, state, records):
        geometry = self._region(state, a["region"])
        bounds = self._clipped(state, self._drawn_region(state, geometry))
        records.append(variable.InvertRgn(bounds=bounds or EMPTY_BOX, region=geometry.data))
        self._settle(state, bounds)

    # Transfers

    def _transfer_bounds(self, state, x, y, width, height, *, mirrored=False) -> Rect | None:
        """The pixels between two opposite corners, without the right and bottom ones.

        A ``mirrored`` transfer leaves out those of its second corner instead,
        which a page that runs backward has on the left or at the top. A
        right-to-left DC always leaves out the left one.
        """
        place = state.mapping.device_point if mirrored else state.mapping.edge_point
        first, last = wrapped_point(place(x, y)), wrapped_point(place(x + width, y + height))
        left, top, right, bottom = box_around((first, last))
        if left == right or top == bottom:
            return None
        dx = int(mirrored and (first[0] > last[0] or state.mapping.rtl))
        dy = int(mirrored and first[1] > last[1])
        return left + dx, top + dy, right - 1 + dx, bottom - 1 + dy

    def _blend_bounds(self, state, x, y, width, height) -> Rect | None:
        if state.mapping.rotated:
            corners = ((x, y), (x + width, y), (x + width, y + height), (x, y + height))
            return pixels_between(state.mapping.fixed_point(*corner) for corner in corners)
        bounds = self._transfer_bounds(state, x, y, width, height)
        ends = state.mapping.device_point(x, y), state.mapping.device_point(x + width, y + height)
        dx, dy = (int(a > b) for a, b in zip(*ends, strict=True))
        return bounds and (bounds[0] + dx, bounds[1] + dy, bounds[2] + dx, bounds[3] + dy)

    def _transfer(self, cls, bounds, values, state, records, *blocks):
        """Record a transfer into the device ``bounds``, as far as the clipping lets it draw."""
        bounds = self._clipped(state, bounds)
        values |= zip(bitmaps.BOUNDS, bounds or EMPTY_BOX, strict=True)
        if self.replaying and blocks and blocks[0]:
            values |= {name: values[name] or -0.0 for name in ("src_dx", "src_dy") if name in values}
        records.append(offset_record(cls, values, *blocks))
        self._settle(state, bounds)

    @staticmethod
    def _source(a, sizes, transform, state) -> tuple[dict, tuple[bytes, bytes] | None]:
        """The fields of a source that isn't a DIB, and the part of its bitmap that is written, if it reads any.

        ``sizes`` names the arguments with the width and the height of what is read.
        """
        source, place = a["source"], ("src_x", "src_y", *sizes)
        x, y, width, height = (a[name] for name in place)
        played = isinstance(source, PlayedSource)
        if played:
            record, source = source.record, source.bitmap
            x, y, width, height = (getattr(record, name) for name in place)
            transform = tuple(getattr(record, name) for name in bitmaps.SOURCE_XFORM)
        part, read = None, source_rectangle(transform, x, y, width, height)  # None for a source without a size.
        if read and (played or all(abs(edge) * 16 < CONVERSION_LIMIT for edge in (x, y, x + width, y + height))):
            part = transferred_part(source, *read)
        # Beside its bitmap a source is black, which some operations draw with. Those keep all of it.
        code = a.get("rop", SRCCOPY) >> 16 & 255
        draws = code & 0x33 != 0x22 and code != SRCCOPY >> 16
        block = device_bitmap(source, part, played=played) if part or draws else None
        part = part or (0, 0)
        *scales, dx, dy = transform
        values = dict(zip(bitmaps.SOURCE_XFORM, (*scales, dx - part[0], dy - part[1]), strict=True))
        values |= dict(zip(place, (x, y, width, height), strict=True))
        values["background"] = a.get("source_background") or _source_background(source, state)
        return values, block

    def _blit(
        self, cls, a, state, records, *, extra, sizes=("width", "height"), transform=IDENTITY_TRANSFORM, mask=None
    ):
        source = "rop" not in a or uses_source(a["rop"])
        if source and a.get("source") is None:
            return  # The call fails.
        values = {key: a[key] for key in ("x", "y", "width", "height")}
        values |= {"src_m11": 1.0, "src_m22": 1.0} | extra
        blocks, draws, bounds_of = (), True, self._transfer_bounds
        if source:
            fields, block = self._source(a, sizes, transform, state)
            values |= fields
            if block is None:
                records = []  # It counts as drawn, but isn't recorded.
            blocks = (block, mask)
        elif mask is not None:  # MaskBlt keeps it, and the place of the source that it doesn't read.
            place = "src_x", "src_y", *bitmaps.SOURCE_XFORM
            if isinstance(a["source"], PlayedSource):
                values |= {name: getattr(a["source"].record, name) for name in place}
            else:
                values |= zip(place, (a["src_x"], a["src_y"], *transform), strict=True)
            blocks = (None, mask)
        if cls in (bitmaps.AlphaBlend, bitmaps.TransparentBlt):
            bounds_of = self._blend_bounds
            draws = min(values[name] for name in ("width", "height", *sizes, "src_m11", "src_m22")) >= 0
            draws &= cls is not bitmaps.AlphaBlend or all(values[name] for name in sizes)
        bounds = bounds_of(state, a["x"], a["y"], a["width"], a["height"])
        self._transfer(cls, bounds if draws else None, values, state, records, *blocks)

    def _record_pat_blt(self, a, state, records):
        self._blit(bitmaps.BitBlt, a, state, records, extra={"rop": a["rop"]})

    def _record_self_copy(self, a, state, records):
        """A transfer from the picture itself, which an EMF has no record for: there it is PatBlt, or fails."""
        if self._as_drawn and uses_source(a["rop"]):
            place, source = (a["x"], a["y"], a["width"], a["height"]), (a["src_x"], a["src_y"])
            if self._clipped(state, self._transfer_bounds(state, *place)) is None:
                return
            if (*source, a.get("src_width", place[2]), a.get("src_height", place[3])) != place:
                raise UnsupportedOperation("An EMF cannot copy a part of its own picture")
            # Copied onto itself, a pixel is both the source and the destination.
            black, white = a["rop"] & 0x110000, a["rop"] & 0x880000
            a = {**a, "rop": black | black << 2 | white | white >> 2}
        self._record_pat_blt(a, state, records)

    def _record_bit_blt(self, a, state, records):
        """A legacy-bitmap BitBlt as a recording DC sees it (see ``_legacy_source``); without a source, PatBlt."""
        if a["source"] is None:
            self._record_self_copy(a, state, records)
            return
        source = _legacy_source(a["source"])
        if source is not None:
            self._record_dib_bit_blt({**a, "source": source}, state, records)

    def _record_stretch_blt(self, a, state, records):
        """A legacy-bitmap StretchBlt as a recording DC sees it (see ``_legacy_source``); without a source, PatBlt."""
        if a["source"] is None:
            self._record_self_copy(a, state, records)
            return
        source = _legacy_source(a["source"])
        if source is not None:
            self._record_dib_stretch_blt({**a, "source": source}, state, records)

    def _record_escape(self, a, state, records):
        pass  # An EMF DC records no escape, MFCOMMENT included; comments come from GdiComment.

    def _record_gdi_comment(self, a, state, records):
        data = a["data"]
        if self._as_windows:
            kind = public_comment(data)
            if kind == PublicComment.WINDOWS_METAFILE:
                return
            if kind == PublicComment.MULTIFORMATS and len(data) >= 28:
                # GDI counts the rectangle that the formats fill as drawn on.
                corners = struct.unpack_from("<4i", data, 8)
                left, top, right, bottom = box_around(self._device(state, *corners[at : at + 2]) for at in (0, 2))
                self._draw(state, (left, top, right - 1, bottom - 1))
        records.append(variable.Comment(data))

    def _record_set_icm_mode(self, a, state, records):
        if a["mode"] in ICM_MODES:
            records.append(fixed.SetICMMode(a["mode"]))

    def _record_set_icm_profile(self, a, state, records):
        profile = a["profile"]
        if not profile:
            return
        if isinstance(profile, str):
            kind, name = system.SetICMProfileW, _terminated(profile)
        else:
            kind, name = system.SetICMProfileA, profile + b"\0"
        records.append(kind(0, name, trailing=_padding(len(name))))

    def _record_set_pixel_format(self, a, state, records):
        if len(a["descriptor"]) != system.PIXELFORMATDESCRIPTOR_SIZE:
            raise ValueError("A PIXELFORMATDESCRIPTOR has 40 bytes")
        records.append(system.PixelFormat(a["descriptor"]))

    def _record_add_gls_record(self, a, state, records):
        bounds, data = a["bounds"], a["data"]
        kind, given = (system.GlsRecord, ()) if bounds is None else (system.GlsBoundedRecord, (bounds,))
        records.append(kind(*given, data, trailing=_padding(len(data))))

    def _record_named_escape(self, a, state, records):
        driver, data = _terminated(a["driver"]), a["data"]
        records.append(
            system.NamedEscape(a["escape_function"], driver, data, trailing=_padding(len(driver) + len(data)))
        )

    def _record_set_mapper_flags(self, a, state, records):
        pass  # A recording DC keeps no mapper flags.

    def _record_set_font_xform(self, a, state, records):
        """Playback's scales for the font of one record. A recording DC derives its own unless it is ``as_windows``."""
        if self._as_windows and a["x_scale"] is not None:
            self._font_xform = float32(a["x_scale"]), float32(a["y_scale"])
        else:
            self._font_xform = None

    def _record_dib_bit_blt(self, a, state, records):
        a = _monochrome_blit(a, state, as_windows=self._as_windows)
        if from_wmf(a):
            self._record_dib_stretch_blt({**a, "src_width": a["width"], "src_height": a["height"]}, state, records)
            return
        self._blit(bitmaps.BitBlt, a, state, records, extra={"rop": a["rop"]})

    def _record_dib_stretch_blt(self, a, state, records):
        a = _monochrome_blit(a, state, as_windows=self._as_windows)
        if from_wmf(a):
            # Windows plays it with StretchDIBits, which counts the rows from the bottom.
            src_y = abs(dib_height(a["source"].data) or 0) - a["src_y"] - a["src_height"]
            self._record_stretch_dib({**a, "src_y": src_y, "color_usage": 0}, state, records)
            return
        if a["source"] is None or not uses_source(a["rop"]):
            self._record_pat_blt(a, state, records)
            return
        if isinstance(a["source"], PlayedSource) and isinstance(a["source"].record, bitmaps.BitBlt):
            self._record_dib_bit_blt(a, state, records)  # Its source is scaled.
            return
        self._blit(bitmaps.StretchBlt, a, state, records, extra={"rop": a["rop"]}, sizes=("src_width", "src_height"))

    def _record_alpha_blend(self, a, state, records):
        extra = {"blend": a["blend"]}
        self._blit(bitmaps.AlphaBlend, a, state, records, extra=extra, sizes=("src_width", "src_height"))

    def _record_transparent_blt(self, a, state, records):
        source = a["source"].record if isinstance(a["source"], PlayedSource) else None
        sizes = (source.src_width, source.src_height) if source else (a["src_width"], a["src_height"])
        if min(a["width"], a["height"], *sizes) <= 0:
            return  # The call fails.
        extra = {"transparent": a["transparent"]}
        self._blit(bitmaps.TransparentBlt, a, state, records, extra=extra, sizes=("src_width", "src_height"))

    def _record_mask_blt(self, a, state, records):
        if a["source"] is None and not self.replaying:
            return  # Native recording writes nothing for a source-less MaskBlt.
        mask = None if a["mask"] is None else mask_bitmap(a["mask"], a["mask_usage"])
        if mask is None and a["mask"] is not None:
            return  # GDI fails a MaskBlt whose mask is not a 1-bpp bitmap.
        extra = {"rop": a["rop"], "mask_x": a["mask_x"], "mask_y": a["mask_y"], "mask_usage": 2}
        transform = IDENTITY_TRANSFORM
        if a.get("src_size") is not None:
            # A stretched source is a scaling source transform, which an empty destination does not give.
            across, down = (
                size / (a[name] or size or 1) for name, size in zip(("width", "height"), a["src_size"], strict=True)
            )
            transform = (across, 0.0, 0.0, down, a["src_x"] * (1 - across), a["src_y"] * (1 - down))
        self._blit(bitmaps.MaskBlt, a, state, records, extra=extra, transform=transform, mask=mask)

    def _record_plg_blt(self, a, state, records):
        (x0, y0), (x1, y1), (x2, y2) = a["points"]
        corners = [state.mapping.fixed_point(x, y) for x, y in a["points"]]
        corners.append(tuple(b + c - a for a, b, c in zip(*corners, strict=True)))
        values = {"x0": x0, "y0": y0, "x1": x1, "y1": y1, "x2": x2, "y2": y2}
        values |= {"mask_x": a["mask_x"], "mask_y": a["mask_y"], "mask_usage": 2}
        fields, block = self._source(a, ("src_width", "src_height"), IDENTITY_TRANSFORM, state)
        if block is None:
            records = []
        mask = None if a["mask"] is None else mask_bitmap(a["mask"], a["mask_usage"])
        if mask is None and a["mask"] is not None:
            return  # GDI fails a PlgBlt whose mask is not a 1-bpp bitmap.
        self._transfer(
            bitmaps.PlgBlt, pixels_between(map(wrapped_point, corners)), values | fields, state, records, block, mask
        )

    def _record_set_dib_to_device(self, a, state, records):
        if self.picture_pixel != (1, 1) and self._record_enlarged_dib(a, state, records):
            return
        usage, first, count = a["color_usage"], a["start_scan"], a["scan_count"]
        height = dib_height(a["source"].data) or 0
        ends = [abs(height)]
        if from_wmf(a):  # Playback stops at the last line that it draws, but not in a bitmap that starts at the top.
            ends = [height, a["src_y"] + a["height"]] if height >= 0 else []
        # GDI subtracts without a sign, so a first line past the last one leaves the count as it is.
        lines = min([count, *((end - first) & 0xFFFFFFFF for end in ends)])
        if from_wmf(a):
            count = lines
        info, bits, faults = recorded_dib(a["source"], usage, lines, compressed=self._as_windows)
        if not lines:
            return
        if not isinstance(a["source"], PlayedSource):
            info, bits = with_every_colour(a["source"], usage, info, bits)
        values = {key: a[key] for key in ("x", "y", "src_x", "src_y", "start_scan")}
        values |= {"src_width": a["width"], "src_height": a["height"], "scan_count": count, "usage": usage}
        x, y = state.mapping.device_point(a["x"], a["y"])  # Its size is in pixels.
        left, top, right, bottom = box_around(map(wrapped_point, ((x, y), (x + a["width"], y + a["height"]))))
        bounds = (left, top, right - 1, bottom - 1)
        stops = {"size", "planes", "order"} | ({"file"} if not self.device.printer else set())
        self._transfer(
            bitmaps.SetDIBitsToDevice,
            None if faults & stops else bounds,
            values,
            state,
            records,
            (info, bits),
        )

    def _record_enlarged_dib(self, a, state, records) -> bool:
        """Record SetDIBitsToDevice with the pixels of the picture, by copying what it draws on a page of such pixels.

        False if it draws nothing.
        """
        try:
            layout = read_dib(a["source"], color_usage=a["color_usage"])
        except RejectedBitmap:
            return False
        band = device_band(layout, a) if a["color_usage"] in (0, 1, 2) else None
        if band is None:
            return False
        rows, top = band
        mapping, clip, clip_box = state.mapping, state.clip, state.clip_box
        window, viewport = mapping.extents
        scales = tuple(1 / scale for scale in self.picture_pixel)
        origin = tuple(rounded(value * scale) for value, scale in zip(mapping.viewport_origin, scales, strict=True))
        window, viewport = enlarged(window, viewport, scales)
        picture = replace(
            mapping,
            mode=MM_ANISOTROPIC,
            window_extent=window,
            viewport_extent=viewport,
            viewport_origin=origin,
            surface_width=rounded(mapping.surface_width * scales[0]),
            pixel=(1, 1),
        )
        x, y = picture.device_point(a["x"], a["y"])
        if mapping.rtl:
            x -= a["width"] - 1
        # The part that is in the bitmap.
        left, right = max(0, -a["src_x"]), min(a["width"], layout.width - a["src_x"])
        first, last = max(0, -top), min(a["height"], rows - top)
        if left >= right or first >= last:
            return True
        x, y, src_x, width, height = x + left, y + first, a["src_x"] + left, right - left, last - first
        page = Mapping.pixels(device=self.device, surface_width=mapping.surface_width)
        page.pixel = self.picture_pixel
        state.mapping = page
        records.append(fixed.SaveDC())
        if mapping.rtl:
            records.append(fixed.SetLayout(0))
        window, viewport = self._written_extents(state)
        records += [
            fixed.SetMapMode(MM_ANISOTROPIC),
            fixed.SetWindowExtEx(*window),
            fixed.SetViewportExtEx(*viewport),
            fixed.SetWindowOrgEx(0, 0),
            fixed.SetViewportOrgEx(0, 0),
            fixed.SetStretchBltMode(COLORONCOLOR),
        ]
        if layout.compression in RUNS:  # What its runs skip stays as it was.
            shown = _covered(layout.source(preserve_gaps=True, palette=state.palette.colors()))
            if shown is not None:
                across, down = x - src_x, y - top - first
                moved = ((x0 + across, y0 + down, x1 + across, y1 + down) for x0, y0, x1, y1 in shown)
                self._select_clip(state, records, moved, RGN_AND)
        copy = {"x": x, "y": y, "width": width, "height": height, "src_x": src_x, "src_width": width}
        copy["src_y"] = top + first if layout.top_down else rows - top - first - height
        copy |= {"src_height": height, "rop": SRCCOPY, "color_usage": a["color_usage"], "source": a["source"]}
        self._record_stretch_dib(copy, state, records)
        records.append(fixed.RestoreDC(-1))
        state.mapping, state.clip, state.clip_box = mapping, clip, clip_box
        return True

    def _record_stretch_dib(self, a, state, records):
        keys = ("x", "y", "width", "height", "src_x", "src_y", "src_width", "src_height", "rop")
        values = {key: a[key] for key in keys} | {"usage": a["color_usage"]}
        block, faults = (b"", b""), set()
        if uses_source(a["rop"]):
            if a["source"] is None or isinstance(a["source"], UnsizedLines):
                return  # The call fails.
            *block, faults = recorded_dib(a["source"], a["color_usage"], compressed=self._as_windows)
            if not isinstance(a["source"], PlayedSource):
                block = with_every_colour(a["source"], a["color_usage"], *block)
            if self._as_windows and a["color_usage"] == DIB_PAL_INDICES and _depth(block[0]) in (1, 32):
                faults ^= {"usage"}  # Windows gives bounds to the one that draws nothing, and none to the other.
        stops = {"size", "planes", "masks", "usage", "order", "file"}
        copies = a["rop"] >> 16 & 255 == SRCCOPY >> 16
        if copies and self.device.printer:
            stops -= {"file"}
        if copies:  # GDI has SetDIBitsToDevice copy a part of the bitmap at its own size.
            stops -= {"masks"} if _copies_part(a, block[0]) else {"order"}
        mirrored = copies and not state.mapping.rotated
        bounds = self._transfer_bounds(state, a["x"], a["y"], a["width"], a["height"], mirrored=mirrored)
        self._transfer(
            bitmaps.StretchDIBits,
            None if faults & stops else bounds,
            values,
            state,
            records,
            block,
        )

    def _record_gradient_fill(self, a, state, records):
        vertices = tuple(tuple(vertex) for vertex in a["vertices"])
        corners = [state.mapping.device_point(x, y) for x, y, *_ in vertices]
        if not all(abs(value) <= 1 << 27 for corner in corners for value in corner):
            box = None  # The call fails so far out, and is recorded all the same.
        elif state.mapping.rotated and state.mapping.graphics_mode == GM_ADVANCED:
            box = self._device_box(state, ((x, y) for x, y, *_ in vertices))
        else:
            box = box_around(corners)
        if box is not None and (box[0] == box[2] or box[1] == box[3]):
            box = None  # Nothing lies between its edges.
        bounds = self._clipped(state, (box[0], box[1], box[2] - 1, box[3] - 1) if box else None)
        meshes = tuple(tuple(mesh) for mesh in a["meshes"])
        records.append(variable.GradientFill(bounds or EMPTY_BOX, a["mode"], vertices, meshes))
        self._settle(state, bounds)

    # Output ------------------------------------------------------------------

    @property
    def mapping(self) -> Mapping:
        return self._state.mapping

    @property
    def bounds(self) -> Rect:
        """The inclusive device bounds of everything recorded, or (0, 0, -1, -1)."""
        return self._bounds(self._state) or EMPTY_BOX

    def frame(self, box: Rect | None = None) -> Rect:
        """The picture frame of an inclusive box of pixels, in 0.01 mm. Native recording derives it from the bounds.

        A frame has 32 bits, and ends there for a box that goes further. With
        ``as_windows`` a hundred times a pixel wraps instead, from 21,474,837 on.
        That can reverse the frame, which then doesn't play.
        """
        frame = []
        for value, size, pixels in zip(
            self.bounds if box is None else box, self.device.millimetres * 2, self.device.pixels * 2, strict=True
        ):
            hundred = int32(value * 100) if self._as_windows else value * 100
            edge = round_half_away(Fraction(hundred * size, pixels))
            frame.append(max(-1 << 31, min(edge, (1 << 31) - 1)))
        return tuple(frame)

    @property
    def palette_colors(self) -> tuple:
        """The entries of all palettes, which the last record has."""
        return tuple(self._state.file.colours)

    def metafile(self, *, frame: Rect | None = None, description: str | None = None) -> Metafile:
        saves = len(self._saved)
        result = Metafile.build(
            (
                *self.records,
                *((fixed.RestoreDC(-saves),) if saves else ()),  # Closing the DC undoes the saves it still holds.
                variable.Eof(self.palette_colors),
            ),
            bounds=self.bounds,
            frame=self.frame() if frame is None else frame,
            device=self.device,
            description=description,
        )
        extra = bytearray(result.header.extra)
        extra[:12] = struct.pack("<3I", *self._opengl_fields(result))
        if self.micrometres is not None:
            extra[12:20] = struct.pack("<2i", *self.micrometres)
        return replace(result, header=replace(result.header, extra=bytes(extra)))

    @staticmethod
    def _opengl_fields(metafile: Metafile) -> tuple[int, int, int]:
        """What the header says of OpenGL: the size and the place of the pixel format, and if there are commands."""
        size = offset = 0
        for index, record in enumerate(metafile.records):
            if isinstance(record, system.PixelFormat):
                before = sum(len(earlier.to_bytes()) for earlier in metafile.records[:index])
                size, offset = len(record.descriptor), metafile.header.record_size + before + ENVELOPE_SIZE
        commands = any(isinstance(record, system.GlsRecord | system.GlsBoundedRecord) for record in metafile.records)
        return size, offset, commands

    def to_bytes(self, *, frame: Rect | None = None, description: str | None = None) -> bytes:
        return self.metafile(frame=frame, description=description).to_bytes()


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
# Calls that build the open path.
_EXTENT_CALLS = frozenset(
    ("set_map_mode", "set_window_extent", "set_viewport_extent", "scale_window_extent", "scale_viewport_extent")
)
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

# The reference display's colour depth.
REFERENCE_BITS = 32
RADIAL_LENGTH = 1024  # In boxes.


def from_wmf(a) -> bool:
    """Whether these are the arguments of a transfer that a WMF record with a DIB asks for."""
    source = a.get("source")
    return isinstance(source, PlayedSource) and source.from_wmf


def _covered(bitmap) -> list[Rect] | None:
    """The runs of pixels that a compressed bitmap has colours for, or None if that is all of them."""
    if bitmap.coverage is None or 0 not in bitmap.coverage:
        return None
    width = bitmap.width
    rows = (bitmap.coverage[y * width : (y + 1) * width] for y in range(bitmap.height))
    return [(run.start(), y, run.end(), y + 1) for y, row in enumerate(rows) for run in re.finditer(rb"[^\0]+", row)]


def _copies_part(a, info: bytes) -> bool:
    """Whether a transfer with a DIB of this header keeps its size, and stays within it."""
    header = DIBHeader.read(info)
    across, down = a["src_width"], a["src_height"]
    within = 0 <= a["src_x"] <= header.width - across and 0 <= a["src_y"] <= abs(header.height) - down
    return within and (a["width"], a["height"]) == (across, down) and min(across, down) > 0


def _monochrome_blit(a, state, *, as_windows: bool) -> dict:
    """The arguments of a transfer, with the bitmap that playback makes of a DIB with a black and white table.

    It takes the colours of the text and the background.
    """
    if not from_wmf(a):
        return a
    try:
        layout = read_dib(a["source"])
    except RejectedBitmap:
        return a
    if not is_monochrome(layout):
        return a
    data = a["source"].bitmap.data
    colours = state.text_color, state.background_color
    if as_windows:  # A recording DC has no bitmap whose colours DIBINDEX could name.
        given = state.foreground, state.background
        colours = (colour if ref & 0x01000000 else rgb(ref) for colour, ref in zip(colours, given, strict=True))
    colours = map(state.palette.colorref, colours)
    entry = "3B" if layout.header_size == 12 else "3Bx"
    table = b"".join(struct.pack(entry, *reversed(colour)) for colour in colours)
    data = data[: layout.header_size] + table + data[layout.header_size + len(table) :]
    if layout.top_down and a["rop"] >> 16 & 255 != SRCCOPY >> 16:  # Playback counts its rows from the bottom.
        a = {**a, "src_y": layout.height - a["src_y"] - a.get("src_height", a["height"])}
    return {**a, "source": BitmapData("dib", data), "source_background": 0xFFFFFF}


def _legacy_source(bitmap: BitmapData) -> BitmapData | None:
    """The source a recording DC transfers from a legacy (Bitmap16) bitmap.

    The bitmap is selected into a memory DC compatible with the recording
    DC. A monochrome or reference-depth bitmap selects, and the transfer then
    records nothing; any other depth fails to select, so the transfer reads
    the memory DC's default bitmap.
    """
    if read_bitmap16(bitmap).device in (1, REFERENCE_BITS):
        return None
    return DEFAULT_MEMORY_BITMAP


def _dib_brush(slot: int, usage: int, block: tuple[bytes, bytes], marker: bytes):
    """The record of a brush of a DIB."""
    values = {"object_index": slot, "usage": usage}
    return offset_record(bitmaps.CreateDIBPatternBrushPt, values, block, lead=marker)


def _depth(info: bytes) -> int:
    """The bits for each pixel of a bitmap with an information header."""
    return int.from_bytes(info[14:16], "little")


def dword(value: int) -> int:
    """A mode as its record holds it, in 32 bits without a sign."""
    return value & 0xFFFFFFFF


def _matrix(a) -> tuple[float, ...]:
    return tuple(float32(a[key]) for key in ("m11", "m12", "m21", "m22", "dx", "dy"))


def _record_world(a, state) -> list:
    """SetWorldTransform, and MWT_SET as well, are written both ways, one after the other."""
    return [fixed.SetWorldTransform(*_matrix(a)), fixed.ModifyWorldTransform(*_matrix(a), MWT_SET)]


def shifted_origin(state) -> fixed.SetWindowOrgEx:
    """The window's origin, as it is written."""
    x, y = state.mapping.window_origin
    return fixed.SetWindowOrgEx(x + state.mirror_shift, y)


def written_reading(state, options: int = 0) -> tuple[int, int]:
    """The alignment and options of a text as they are written.

    A right-to-left layout exchanges the edges to align with and the two
    reading orders, but playback does neither.
    """
    flags = dword(state.text_state.alignment)
    if not state.mapping.rtl:
        return flags, options
    alignment = TextAlignment.read(flags, rtl=True).mirrored(True)
    leftward = alignment.reading or options & ETO_RTLREADING
    flags = flags & ~(TA_CENTER | TA_RTLREADING) | alignment.horizontal | (0 if leftward else TA_RTLREADING)
    return flags, options & ~ETO_RTLREADING


def placed_record(record, state):
    """A record of the page as it is written for a ``page_width``."""
    if isinstance(record, fixed.SetWindowOrgEx):
        return shifted_origin(state)
    if isinstance(record, fixed.SetTextAlign):
        state.written_alignment, _ = written_reading(state)
        return fixed.SetTextAlign(state.written_alignment)
    if isinstance(record, fixed.SetMapMode) and not MM_TEXT <= record.mode <= MM_ANISOTROPIC:
        return fixed.SetLayout(state.mapping.layout)  # The call takes a layout off, but not its record.
    return record


def _record_modified_world(a, state) -> list:
    if a["mode"] == MWT_SET:
        return _record_world(a, state)
    matrix = IDENTITY_TRANSFORM if a["mode"] == MWT_IDENTITY else _matrix(a)
    return [fixed.ModifyWorldTransform(*matrix, dword(a["mode"]))]


# What a recording DC writes for the calls that change its state. The others
# have no record: of the text settings, the advances of recorded text hold
# the effect; the arc direction is written before the next arc that depends
# on it; and playback is always in GM_ADVANCED.
STATE_RECORDS = {
    "set_map_mode": lambda a, state: [fixed.SetMapMode(dword(a["mode"]))],
    "set_window_origin": lambda a, state: [fixed.SetWindowOrgEx(*state.mapping.window_origin)],
    "offset_window_origin": lambda a, state: [fixed.SetWindowOrgEx(*state.mapping.window_origin)],
    "set_viewport_origin": lambda a, state: [fixed.SetViewportOrgEx(*state.mapping.viewport_origin)],
    "offset_viewport_origin": lambda a, state: [fixed.SetViewportOrgEx(*state.mapping.viewport_origin)],
    "set_window_extent": lambda a, state: [fixed.SetWindowExtEx(a["x"], a["y"])],
    "set_viewport_extent": lambda a, state: [fixed.SetViewportExtEx(a["x"], a["y"])],
    "scale_window_extent": lambda a, state: [
        fixed.ScaleWindowExtEx(a["x_numerator"], a["x_denominator"], a["y_numerator"], a["y_denominator"])
    ],
    "scale_viewport_extent": lambda a, state: [
        fixed.ScaleViewportExtEx(a["x_numerator"], a["x_denominator"], a["y_numerator"], a["y_denominator"])
    ],
    "set_layout": lambda a, state: [fixed.SetLayout(dword(a["layout"]))],
    "set_world_transform": _record_world,
    "modify_world_transform": _record_modified_world,
    "set_polygon_fill_mode": lambda a, state: [fixed.SetPolyFillMode(dword(a["mode"]))],
    "set_rop2": lambda a, state: [fixed.SetROP2(dword(a["mode"]))],
    "set_stretch_mode": lambda a, state: [fixed.SetStretchBltMode(dword(a["mode"]))],
    "set_background_mode": lambda a, state: [fixed.SetBkMode(dword(a["mode"]))],
    "set_background_color": lambda a, state: [fixed.SetBkColor(dword(a["color"]))],
    "set_text_color": lambda a, state: [fixed.SetTextColor(dword(a["color"]))],
    "set_text_alignment": lambda a, state: [fixed.SetTextAlign(dword(a["alignment"]))],
    # The limit's whole part, in 32 bits; one that is not finite leaves none.
    "set_miter_limit": lambda a, state: [
        fixed.SetMiterLimit(dword(int(limit)) if isfinite(limit := float32(a["limit"])) else 0)
    ],
    "set_brush_origin": lambda a, state: [fixed.SetBrushOrgEx(a["x"], a["y"])],
    "set_color_adjustment": lambda a, state: [
        fixed.SetColorAdjustment(
            24,
            a["flags"],
            a["illuminant"],
            a["red_gamma"],
            a["green_gamma"],
            a["blue_gamma"],
            a["black"],
            a["white"],
            a["contrast"],
            a["brightness"],
            a["colorfulness"],
            a["tint"],
        )
    ],
}
