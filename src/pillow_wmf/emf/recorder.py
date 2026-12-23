"""Record GDI calls into EMF the way a native enhanced-metafile DC does.

Unlike the WMF recorder, which writes one record per call, an EMF recording
DC is emulated: Windows rewrites some calls as it records them, and the
header summarizes the drawing.

- Objects are written lazily. A created pen, brush, font or palette gets its
  creation record and the lowest free 1-based slot when it is first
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
import heapq
import struct
from dataclasses import dataclass, field, replace
from fractions import Fraction
from itertools import batched
from math import copysign, floor

from ..binary import ResourceLimitError
from ..bitmap import read_dib, read_pattern_dib
from ..bitmap16 import monochrome_layout, read_bitmap16
from ..clip import region_outlines
from ..constants import (
    ALTERNATE,
    BS_HATCHED,
    BS_NULL,
    BS_PATTERN,
    BS_SOLID,
    ETO_CLIPPED,
    ETO_GLYPH_INDEX,
    ETO_OPAQUE,
    FLOODFILLBORDER,
    GM_ADVANCED,
    GM_COMPATIBLE,
    MM_ANISOTROPIC,
    MM_ISOTROPIC,
    MM_TEXT,
    PS_INSIDEFRAME,
    PS_NULL,
    RGN_COPY,
    STOCK_OBJECT,
)
from ..ellipse import advanced_arc, angle_arc_figure
from ..execution import CREATED_KINDS, STOCK_OBJECT_KINDS
from ..gdi import Call, Handle, InvalidOperation
from ..geometry import coverage_spans
from ..limits import DEFAULT_LIMITS, MAX_CLIP_PATH_ROWS
from ..mapping import CONVERSION_LIMIT, IDENTITY_TRANSFORM, REFERENCE_DEVICE, Mapping, ReferenceDevice, round_half_away
from ..mapping import fixed as to_fixed
from ..numeric import float32
from ..objects import BitmapData, FontRequest, RegionGeometry
from ..paint import uses_source
from ..raster import RasterContext, brush_created, ext_pen_created, text_path_figures
from ..raster_state import DrawingState, Pen, RecordedPath
from ..stroke import realize_pen
from ..trace import TraceContext
from ..transfer import monochrome_pattern
from ..world import in_range as in_world_range
from ..world import modified as modified_world
from . import bitmaps, fixed, text, variable
from .dib import (
    BRUSH_MARKER,
    device_bitmap,
    device_pattern,
    mask_bitmap,
    packed_bitmap,
    pattern_marker,
    split_dib,
)
from .file import Metafile
from .objects import FACE_NAME_BYTES, LogFont

_RADIAL_ARGUMENTS = ("left", "top", "right", "bottom", "start_x", "start_y", "end_x", "end_y")
NULL_PEN = 8
BLACK_PEN = 7


# Native recording writes LOGFONTEXDV: empty full name, style and script,
# then a design vector with no axes.
FONT_EXTENSION = bytes(256) + struct.pack("<II", 0x08007664, 0)
NULL_BRUSH = 5
# Hatches from here on are GDI's internal solid ones.
HS_API_MAX = 6
PT_MOVETO = 6
# The reference display's size at 96 DPI, which native recordings carry in
# the header's micrometre extension rather than the rounded millimetres.
REFERENCE_MICROMETRES = (270933, 203200)

Rect = tuple[int, int, int, int]
EMPTY_BOX: Rect = (0, 0, -1, -1)


def region_data(rectangles) -> bytes:
    """A RegionData object (MS-EMF 2.2.24) holding ``rectangles`` as given."""
    rectangles = tuple(tuple(rectangle) for rectangle in rectangles)
    if rectangles:
        bound = (
            min(r[0] for r in rectangles),
            min(r[1] for r in rectangles),
            max(r[2] for r in rectangles),
            max(r[3] for r in rectangles),
        )
    else:
        bound = (0, 0, 0, 0)
    header = struct.pack("<4I4i", 32, 1, len(rectangles), 16 * len(rectangles), *bound)
    return header + b"".join(struct.pack("<4i", *rectangle) for rectangle in rectangles)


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


def _offset_record(cls, values: dict, *blocks, lead: bytes = b""):
    """Place (info, bits) blocks after the fixed fields, as native records do. Each half of one starts
    at a DWORD, and fields without a value are zero.

    ``lead`` is written between the fixed fields and the first block.
    """
    values = dict.fromkeys(cls.fields, 0) | values
    offset = 8 + struct.calcsize("<" + cls.wire_layout) + len(lead)
    names = (("bitmap_offset", "bitmap_size", "bits_offset", "bits_size"),)
    names += (("mask_offset", "mask_size", "mask_bits_offset", "mask_bits_size"),)
    data = b""
    for group, block in zip(names, blocks, strict=False):
        if block is None:
            continue  # Absent blocks keep zero offsets and sizes.
        for (start, size), part in zip(batched(group, 2, strict=True), block, strict=True):
            values |= {start: offset + len(data), size: len(part)}
            data += part + bytes(-len(part) % 4)
    return cls(**values, data=lead + data)


def _fits16(points) -> bool:
    return all(-32768 <= value <= 32767 for point in points for value in point)


def _union(first: Rect | None, second: Rect | None) -> Rect | None:
    if first is None:
        return second
    if second is None:
        return first
    return (min(first[0], second[0]), min(first[1], second[1]), max(first[2], second[2]), max(first[3], second[3]))


def _intersection(first: Rect, second: Rect) -> Rect | None:
    box = (max(first[0], second[0]), max(first[1], second[1]), min(first[2], second[2]), min(first[3], second[3]))
    return box if box[0] <= box[2] and box[1] <= box[3] else None


def _across(points) -> Rect | None:
    """The pixels that 28.4 points lie across."""
    box = _box(points)
    return box and (box[0] >> 4, box[1] >> 4, (box[2] + 15) >> 4, (box[3] + 15) >> 4)


def _spanned(points) -> Rect | None:
    """The pixels whose corners lie between 28.4 points, the far edges left out."""
    left, top, right, bottom = ((edge + 15) >> 4 for edge in _box(points))
    return (left, top, right - 1, bottom - 1) if left < right and top < bottom else None


def _box(points) -> Rect | None:
    points = tuple(points)
    if not points:
        return None
    xs, ys = [x for x, _ in points], [y for _, y in points]
    return (min(xs), min(ys), max(xs), max(ys))


def _log_font(request: FontRequest) -> LogFont:
    name = request.face_name
    if not isinstance(name, str):
        # CreateFontIndirectA converts the face name through the ANSI code page.
        data = name.data if hasattr(name, "data") else bytes(name)
        name = data.split(b"\0", 1)[0].decode("cp1252", "replace")
    encoded = name.encode("utf-16-le")[: FACE_NAME_BYTES - 2]
    values = {key: getattr(request, key) for key in LogFont.__dataclass_fields__ if key != "face_name"}
    return LogFont(**values, face_name=encoded.ljust(FACE_NAME_BYTES, b"\0"))


def _fill_box(contours, fill_mode) -> Rect:
    """``_region_box`` of the fill of closed 28.4 contours, scanned row by row."""
    left, top, right, bottom = _box(point for points in contours for point in points)
    left, top, right, bottom = left // 16 - 1, top // 16 - 1, right // 16 + 2, bottom // 16 + 2
    if bottom - top > MAX_CLIP_PATH_ROWS:
        raise ResourceLimitError("Clip path row limit exceeded")
    return _region_box(coverage_spans(contours, left, top, right, bottom, fill_mode=fill_mode), contours)


def _turned_box(contours) -> Rect | None:
    """The box of the pixels that filling a rotated region's 28.4 contours covers."""
    try:
        box = _fill_box(contours, ALTERNATE) if contours else EMPTY_BOX
    except ResourceLimitError:  # Too tall to scan: a pixel more is far out of sight.
        return _spanned(point for points in contours for point in points)
    return box if box != EMPTY_BOX else None


def _region_box(spans, contours) -> Rect:
    """The inclusive box GDI gives the region a path's fill coverage makes.

    GDI scans the rows from the first edge to the end of the last. Rows whose
    edges cancel out, as a figure drawn twice leaves with alternate fill,
    cover nothing but still count, all but those at the top: the box starts
    at the first row that is covered or that no edge reaches. A path of one
    figure counts only what it covers. With no coverage the region is empty.
    """
    box = _box(point for y, start, end in spans for point in ((start, y), (end - 1, y)))
    if box is None:
        return EMPTY_BOX
    if len(contours) == 1:
        return box
    left, first, right, _ = box
    # The rows whose centres each edge passes, its end exclusive.
    edges = sorted(
        tuple(sorted((-(-y0 // 16), -(-y1 // 16))))
        for points in contours
        for (_, y0), (_, y1) in zip(points, points[1:] + points[:1], strict=True)
    )
    edges = [(top, end) for top, end in edges if top < end]
    reached = edges[0][0]
    for top, end in edges:
        if top > reached:
            break
        reached = max(reached, end)
    return left, min(first, reached), right, max(end for _, end in edges) - 1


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
class _Object:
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
    # Pens: what raster makes of it, once a path needs it; see ``_raster_pen``.
    raster: Pen | None = None


def _raster_pen(entry: _Object) -> Pen:
    """A pen as raster has it, for the shapes of a path that it insets and for WidenPath.

    A path takes only the pen's geometry, so a geometric pattern pen is
    realized with a solid brush: its bitmap, whatever it holds, shapes nothing.
    """
    if entry.raster is None:
        context = RasterContext.measuring(DrawingState(Mapping()))
        if entry.realize is not None:
            name, arguments = entry.realize
            if name == "ext_create_pen" and arguments["style"] & 0x00010000 and arguments["bitmap"] is not None:
                arguments = arguments | {"brush_style": 0, "bitmap": None}
            handle = context.invoke(Call.make(name, **arguments))
        else:
            handle = context.get_stock_object(entry.stock if entry.stock is not None else BLACK_PEN)
        context.select_object(handle)
        entry.raster = context.state.pen
    return entry.raster


@dataclass(frozen=True)
class _File:
    """What a recording has come to, which RestoreDC does not take back. Its containers are replaced, never changed."""

    objects: dict[int, _Object] = field(default_factory=dict)
    # Free slots of the handle table below its capacity, as a heap.
    free: tuple[int, ...] = ()
    capacity: int = 1
    bounds: Rect | None = None
    # Every colour written to a palette record, for the EOF palette, in order.
    colours: dict = field(default_factory=dict)
    # The arc direction the file last recorded.
    arc_direction: int = 1
    # Whether the DC has ever held a non-identity world transform. From then
    # on GM_COMPATIBLE curved shapes keep their far edges in their bounds,
    # whatever transform follows.
    world_transformed: bool = False


@dataclass
class _State(DrawingState):
    """A recording DC: all of it but ``file`` is what SaveDC saves.

    Of raster's state it keeps the mapping, the current position, the fill
    mode, the miter limit, the arc direction, the background mode, the text
    state and the path. On a recording DC drawing refreshes the cached device
    position under the current transform.
    """

    file: _File = field(default_factory=_File)
    pen_object: _Object = field(default_factory=lambda: _Object("pen"))
    palette_object: _Object | None = None
    brush_null: bool = False
    background: int = 0xFFFFFF
    # The clip region's inclusive device bounding box; None when unclipped.
    clip_box: Rect | None = None
    # The meta region's, which clips as well and which nothing but RestoreDC widens.
    meta_box: Rect | None = None
    # The DC layout (SetLayout); the recorder does not mirror its mapping.
    layout: int = 0
    # Where the last figure of the path ended (position, device_position and
    # fixed_position), from which raster continues it across curves.
    path_position: tuple = ((0, 0), (0, 0), None)
    # Whether a call changed the transform and none has used it since: until
    # then the positions stand as the old transform left them.
    transform_changed: bool = False
    # The mapping GDI last inverted, by which an arc's end becomes a logical
    # position when the transform changes. Few calls invert it.
    inverted: Mapping | None = None
    # The 28.4 point text last left the current position at, which a changed
    # transform leaves alone, unlike an arc's.
    text_end: tuple[int, int] | None = None
    # The pen that drawing last used. A new one uses the transform too.
    drawn_pen: _Object | None = None

    def __post_init__(self):
        self.drawn_pen = self.drawn_pen or self.pen_object


class Recorder(TraceContext):
    """A recording DC emulator producing native-shaped EMF records."""

    scale_rounding = staticmethod(float32)

    def __init__(
        self,
        *,
        device: ReferenceDevice = REFERENCE_DEVICE,
        micrometres: tuple[int, int] | None = REFERENCE_MICROMETRES,
        max_objects: int = DEFAULT_LIMITS.max_objects,
        max_saved_states: int = DEFAULT_LIMITS.max_saved_states,
        trace_calls: bool = True,
        fonts=None,
    ):
        super().__init__(max_objects=max_objects, max_saved_states=max_saved_states, trace_calls=trace_calls)
        # Fonts lay out recorded text: its advances and bounds.
        self.fonts = fonts
        self.device = device
        self.micrometres = micrometres
        self.records: list = []
        mapping = Mapping(mode=MM_TEXT, window_extent=(1, 1), viewport_extent=(1, 1), device=device)
        mapping.surface_width = device.pixels[0]
        self._state = _State(mapping)

    # Bookkeeping -----------------------------------------------------------

    def prepare(self, call: Call):
        token = super().prepare(call)
        state = self._state.snapshot()
        records = self._record(token.call, state)
        if token.call.name == "restore_dc":
            saved = self._saved[self._saved_index(token.call.kwargs["saved_dc"])]
            state = replace(saved.snapshot(), file=state.file)
        for record in records:
            record.to_bytes()  # Validate before anything is committed.
        created = state.file.objects.get(self._next_handle) if token.call.name in CREATED_KINDS else None
        return replace(token, payload=(records, state), null_object=created is not None and created.null)

    def _execute(self, prepared):
        records, state = prepared.payload
        result = self._commit(prepared.call)
        self._state = state
        self.records.extend(records)
        return result

    def _capture_saved_state(self):
        return self._state  # Calls change a copy of the state, so it stays as it is.

    def _object(self, state: _State, handle: Handle) -> _Object:
        return state.file.objects[handle.serial]

    def is_null_object(self, handle: Handle) -> bool:
        entry = self._state.file.objects.get(handle.serial)
        return entry is not None and entry.null

    def _collect(self, state: _State, entries) -> None:
        colours = dict.fromkeys((red, green, blue, 0) for red, green, blue, _ in entries)
        state.file = replace(state.file, colours=state.file.colours | colours)

    def _written(self, state: _State, handle: Handle, records: list) -> tuple[int, _Object]:
        """The index that names an object in the file, and the object, writing its creation record on first use."""
        entry = self._object(state, handle)
        if entry.stock is not None:
            return STOCK_OBJECT | entry.stock, entry
        if entry.slot is None:
            free, capacity = list(state.file.free), state.file.capacity
            if free:
                slot = heapq.heappop(free)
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

    # Geometry ----------------------------------------------------------------

    def _device(self, state: _State, x: int, y: int) -> tuple[int, int]:
        return state.mapping.device_point(x, y)

    def _device_box(self, state: _State, points) -> Rect | None:
        """The device pixels points cover; under rotation or shear in
        GM_ADVANCED, the pixels their exact 28.4 positions lie across."""
        if state.mapping.rotated and state.mapping.graphics_mode == GM_ADVANCED:
            return _across(state.mapping.fixed_point(x, y) for x, y in points)
        return _box(self._device(state, x, y) for x, y in points)

    def _device_point(self, state: _State, x: int, y: int) -> tuple[int, int]:
        """The 28.4 device point drawing leaves the position at: in GM_COMPATIBLE, a whole pixel."""
        if state.mapping.graphics_mode == GM_ADVANCED:
            return state.mapping.fixed_point(x, y)
        x, y = self._device(state, x, y)
        return x * 16, y * 16

    def _path_box(self, state: _State, points) -> Rect | None:
        """The pixels of lines through logical points, which GM_ADVANCED never rounds to whole ones."""
        if state.mapping.graphics_mode == GM_ADVANCED:
            return _across(state.mapping.fixed_point(x, y) for x, y in points)
        return self._device_box(state, points)

    def _device_rect(
        self, state: _State, left: int, top: int, right: int, bottom: int, *, closed=False, curved=False
    ) -> Rect:
        """The inclusive device box of a logical box, as bounds count it.

        In GM_COMPATIBLE the device right and bottom edges are moved in by
        one pixel; in GM_ADVANCED the mapped edges are used as they are. Once
        the DC has held a non-identity world transform, a ``curved`` shape's
        box keeps its GM_COMPATIBLE edges. Under rotation or shear the box spans the pixels its four corners'
        exact positions lie across; the far edges are exclusive except for a
        ``closed`` box (a GM_ADVANCED rectangle includes its lower-right edges).
        """
        if state.mapping.rotated:
            corners = ((left, top), (right, top), (right, bottom), (left, bottom))
            exact = [state.mapping.fixed_point(x, y) for x, y in corners]
            xs, ys = [x for x, _ in exact], [y for _, y in exact]
            inset = 0 if closed else 1
            return min(xs) >> 4, min(ys) >> 4, ((max(xs) + 15) >> 4) - inset, ((max(ys) + 15) >> 4) - inset
        place = state.mapping.region_point if closed else state.mapping.device_point
        (x0, y0), (x1, y1) = place(left, top), place(right, bottom)
        if state.mapping.graphics_mode == GM_COMPATIBLE and not (curved and state.file.world_transformed):
            x1, y1 = x1 - 1, y1 - 1
        return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))

    @staticmethod
    def _mirrored(state: _State) -> tuple[bool, bool]:
        """Whether the page runs leftward, and whether it runs upward, on the device."""
        mapping = state.mapping
        return tuple((w < 0) != (v < 0) for w, v in zip(*mapping.extents, strict=True))

    def _shape_box(self, state: _State, a) -> tuple[Rect, Rect]:
        """A shape's logical box, and the box its record holds.

        In GM_COMPATIBLE both have their edges in device order. The record's
        go to 28.4 device units and back, the far ones moved in by a pixel.
        """
        left, top, right, bottom = (a[key] for key in ("left", "top", "right", "bottom"))
        if state.mapping.graphics_mode != GM_COMPATIBLE:
            return (left, top, right, bottom), (left, top, right, bottom)
        across, down = self._mirrored(state)
        left, right = sorted((left, right), reverse=across)
        top, bottom = sorted((top, bottom), reverse=down)
        near, far = state.mapping.fixed_points(((left, top), (right, bottom)))
        near = state.mapping.fixed_logical_point(*near)
        far = state.mapping.fixed_logical_point(far[0] - 16, far[1] - 16)
        return (left, top, right, bottom), (*near, *far)

    def _extent(self, state: _State, *, frame: bool = False) -> tuple[int, int]:
        """How far a wide stroke reaches past its figure, per axis in 28.4.

        The pen width's (w, w) and (w, -w) vectors are mapped to the device;
        each axis takes the larger magnitude, halved, plus one pixel. Square
        caps add half of that again; mitred strokes (CreatePen Rectangle frames,
        and geometric pens with miter joins) take it times the miter limit. Null
        and one-pixel pens reach nothing, but a zero-width geometric pen reaches
        its one pixel.
        """
        pen = state.pen_object
        geometric = pen.realize is not None and pen.realize[0] == "ext_create_pen"
        geometric = geometric and bool(pen.realize[1]["style"] & 0x00010000)
        width = abs(pen.width * state.mapping.linear_scale[0])
        # A plain pen narrower than a pixel and a half draws a one-pixel line.
        thin = 0 < width <= 1 if geometric else to_fixed(width) < 24
        if pen.style == PS_NULL or thin:
            return (0, 0)
        mapping, width = state.mapping, pen.width
        if mapping.rotated:
            m11, m12, m21, m22 = mapping.device_world[:4]
        else:
            (m11, _), (m22, _) = mapping._transform()
            m12 = m21 = 0.0
        vectors = [
            tuple(to_fixed(float32(float32(x * a) + float32(y * b))) for a, b in ((m11, m21), (m12, m22)))
            for x, y in ((width, width), (width, -width))
        ]
        extent = [(max(abs(vector[axis]) for vector in vectors) >> 1) + 16 for axis in (0, 1)]
        if pen.square:
            extent = [value + (value >> 1) for value in extent]
        if pen.miter or (frame and not geometric):
            extent = [round_half_away(float32(float32(value) * float32(state.miter_limit))) for value in extent]
        return extent[0], extent[1]

    def _stroked(self, state: _State, box: Rect | None, *, frame: bool = False, fixed_points=()) -> Rect | None:
        """A figure's device box, as a stroke reaches past it.

        A wide stroke reaches its 28.4 extent past the figure, here the device
        box with any exact 28.4 points; the low edges round down and the high
        edges up. A figure that only joins the open path has no box yet.
        """
        if (box is None and not fixed_points) or state.recording_path:
            return None
        ex, ey = self._extent(state, frame=frame)
        corners = [*(point for point in fixed_points)]
        if box is not None:
            corners += [(box[0] * 16, box[1] * 16), (box[2] * 16, box[3] * 16)]
        if not (ex or ey):
            if not fixed_points:
                return box
            return _union(box, _box((x >> 4, y >> 4) for x, y in fixed_points))
        xs, ys = [x for x, _ in corners], [y for _, y in corners]
        return ((min(xs) - ex) >> 4, (min(ys) - ey) >> 4, -((-(max(xs) + ex)) >> 4), -((-(max(ys) + ey)) >> 4))

    def _wide(self, state: _State) -> bool:
        """Whether lines reach past their figure. A path's are measured before the pen strokes them."""
        return not state.recording_path and self._extent(state) != (0, 0)

    def _start(self, state: _State) -> tuple[tuple, tuple, tuple]:
        """The current position for a *To call's bounds: logical points, exact
        28.4 points, then device pixels.

        The line starts from the device point drawing last left, if that still
        holds, even when the transform has changed since: for a wide pen the
        exact point, for a one-pixel pen or a path the pixels it lies across.
        """
        device = state.fixed_position or state.device_position
        if device is None:
            return (state.position,), (), ()
        if self._wide(state):
            return (), (device,), ()
        left, top, right, bottom = _across((device,))
        return (), (), ((left, top), (right, bottom))

    def _line_box(self, state: _State, points, start=((), (), ())) -> Rect | None:
        """The stroked device box of lines or curves through logical points.

        ``start`` is what ``_start`` gives of the current position. In
        GM_ADVANCED a wide stroke reaches out from the exact 28.4 points.
        """
        logical, exact, pixels = start
        points = (*logical, *points)
        if self._wide(state) and state.mapping.graphics_mode == GM_ADVANCED:
            return self._stroked(state, _box(pixels), fixed_points=(*exact, *state.mapping.fixed_points(points)))
        box = self._path_box(state, points)
        if pixels:
            box = _union(box, _box(pixels))
        return self._stroked(state, box, fixed_points=exact)

    def _clipped(self, state: _State, box: Rect | None) -> Rect | None:
        """Record bounds are clipped like the header's."""
        for clip in (state.clip_box, state.meta_box):
            if box is not None and clip is not None:
                box = _intersection(box, clip)
        return box

    def _draw(self, state: _State, box: Rect | None) -> None:
        """Account a drawn device box in the header bounds, which only count what the clip region lets through."""
        box = self._clipped(state, box)
        if box is not None:
            state.file = replace(state.file, bounds=_union(state.file.bounds, box))

    # Translation -------------------------------------------------------------

    def _record(self, call: Call, state: _State) -> list:
        name, a = call.name, call.kwargs
        records: list = []
        simple = _SIMPLE.get(name)
        if simple is not None:
            records.append(simple(a))
            return records
        handler = getattr(self, f"_record_{name}", None)
        if handler is None:
            # Every GDI operation has a recording; preparation rejects other names.
            raise ValueError(f"No EMF recording for {name}")
        if any(a.get(key) is not None and self._object(state, a[key]).null for key in _NULL_FAILS.get(name, ())):
            return records  # A NULL region or brush fails the call, which records nothing.
        clip_region = name in ("select_clip_region", "ext_select_clip_region") and a["region"] is not None
        if clip_region and self._object(state, a["region"]).null:
            a = a | {"region": None}  # As NULL: RGN_COPY resets the clip.
        self._use_transform(state, name)
        if state.recording_path and name in _PATH_CALLS:
            self._follow_path(call, state)
        handler(a, state, records)
        if name == "arc_to":
            state.transform_changed = False  # Used once the line to the arc has its start.
        return records

    def _use_transform(self, state: _State, name: str) -> None:
        """Bring the current position up to date with a changed transform, as calls that use it do first.

        ArcTo finds the start of its line before that, but for a new pen or
        in GM_COMPATIBLE, where shapes map their boxes both ways first. On a
        page whose extents can be set, those use the change up and leave the
        position where it was.
        """
        compatible = state.mapping.graphics_mode == GM_COMPATIBLE
        shape = compatible and name in _BOX_SHAPES
        inverts = shape or name in _TEXT_CALLS
        pen = name in _PEN_CALLS and state.pen_object is not state.drawn_pen
        if pen:
            state.drawn_pen = state.pen_object
        if not (inverts or pen or name in _TRANSFORM_CALLS):
            return
        if state.transform_changed and not (shape and state.mapping.mode in (MM_ISOTROPIC, MM_ANISOTROPIC)):
            current = state.position, state.device_position, state.fixed_position
            state.position, state.device_position, state.fixed_position = self._moved(state, *current)
            state.path_position = self._moved(state, *state.path_position)
        state.transform_changed = False
        if state.device_position is None and state.fixed_position is None and self._draws_path(state, name):
            state.device_position = self._device_point(state, *state.position)
        if inverts:
            state.inverted = replace(state.mapping)

    def _draws_path(self, state: _State, name: str) -> bool:
        """Whether GDI draws a shape as a path, which maps the current position to the device too."""
        if name in ("rectangle", "polyline", "poly_polyline"):
            return self._extent(state) != (0, 0) or (name == "rectangle" and state.mapping.rotated)
        return name in _PATH_SHAPES

    def _moved(self, state: _State, position, device_position, fixed_position) -> tuple:
        """A position under a changed transform: the logical point, to be mapped anew at its next use.

        An arc leaves only the device point it ends at, in sixteenths of a
        pixel. GDI maps those back as if they were whole pixels, and by the
        transform it last inverted, at first none.
        """
        if fixed_position is not None:
            if fixed_position == state.text_end:
                return position, None, fixed_position
            inverted = state.inverted
            position = fixed_position if inverted is None else inverted.device_logical_point(*fixed_position)
        return position, None, None

    # Objects

    def _created(self, state: _State, entry: _Object) -> None:
        # Preparation and application are sequential, so the next handle
        # serial is the one this creation will receive.
        state.file = replace(state.file, objects=state.file.objects | {self._next_handle: entry})

    def _record_get_stock_object(self, a, state, records):
        index = a["index"]
        style = PS_NULL if index == NULL_PEN else BS_NULL if index == NULL_BRUSH else 0
        self._created(state, _Object(STOCK_OBJECT_KINDS[index], stock=index, style=style))

    def _record_create_pen(self, a, state, records):
        style, width, color = a["style"], a["width"], a["color"]
        if style & 15 == PS_NULL:
            # CreatePen returns the stock NULL_PEN for PS_NULL.
            self._created(state, _Object("pen", stock=NULL_PEN, style=PS_NULL))
            return
        self._created(
            state,
            _Object(
                "pen",
                lambda slot: fixed.CreatePen(slot, style, width, 0, color),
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
            self._created(state, _Object("pen", null=True))  # ExtCreatePen returns NULL.
            return
        # LOGPENEX always carries one style entry, used or not.
        offset = 8 + struct.calcsize("<" + bitmaps.ExtCreatePen.wire_layout) + 4 + 4 * max(1, len(entries))
        padding = b"" if entries else bytes(4)
        info = bits = b""
        if a["bitmap"] is not None:
            if read_dib(a["bitmap"], color_usage=color).compression in (1, 2):
                # As for DIB pattern brushes, creation from an RLE DIB fails.
                self._created(state, _Object("pen", null=True))
                return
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
            _Object(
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
            self._created(state, _Object("brush", null=True))  # CreateBrushIndirect returns NULL.
            return
        if style == BS_HATCHED and hatch >= HS_API_MAX:
            # GDI's internal hatches are solid brushes, recorded as such.
            style, hatch = BS_SOLID, 0
        if style == BS_NULL:
            # CreateBrushIndirect returns the stock NULL_BRUSH for BS_NULL.
            self._created(state, _Object("brush", stock=NULL_BRUSH, style=BS_NULL))
            return
        self._created(state, _Object("brush", lambda slot: fixed.CreateBrushIndirect(slot, style, color, hatch)))

    def _record_create_font(self, a, state, records):
        font = _log_font(a["font"])
        self._created(
            state,
            _Object(
                "font", lambda slot: variable.ExtCreateFontIndirectW(slot, font, FONT_EXTENSION), request=a["font"]
            ),
        )

    def _record_create_pattern_brush(self, a, state, records):
        layout = read_bitmap16(a["bitmap"])
        if layout.device is not None:
            layout = layout.device_bitmap()
        if layout.device not in (1, 32):
            # Native CreateBitmap only makes 1-bpp and display-depth bitmaps:
            # creation fails.
            self._created(state, _Object("brush", null=True))
            return
        self._created(state, self._device_brush(layout))

    @staticmethod
    def _device_brush(layout) -> _Object:
        """A brush of a bitmap in a device format; a 32-bit one is recorded as a bit-field DIB pattern."""
        cls, usage = (bitmaps.CreateMonoBrush, 2) if layout.device == 1 else (bitmaps.CreateDIBPatternBrushPt, 0)
        block = device_pattern(layout)
        return _Object(
            "brush", lambda slot: _offset_record(cls, {"object_index": slot, "usage": usage}, block, lead=BRUSH_MARKER)
        )

    def _record_create_dib_pattern_brush(self, a, state, records):
        if a["style"] == BS_PATTERN:
            pattern = monochrome_pattern(read_pattern_dib(a["bitmap"]))
            entry = _Object("brush", null=True) if pattern is None else self._device_brush(monochrome_layout(pattern))
            self._created(state, entry)
            return
        if read_dib(a["bitmap"], color_usage=a["color_usage"]).compression in (1, 2):
            # Native creation from an RLE DIB fails, leaving nothing to record.
            self._created(state, _Object("brush", null=True))
            return
        usage = a["color_usage"]
        block = packed_bitmap(a["bitmap"], usage)
        marker = pattern_marker(a["bitmap"], usage)

        def create(slot):
            values = {"object_index": slot, "usage": usage}
            return _offset_record(bitmaps.CreateDIBPatternBrushPt, values, block, lead=marker)

        self._created(state, _Object("brush", create))

    def _record_create_palette(self, a, state, records):
        # Native recording clears the palette entry flags.
        palette = a["palette"]
        entries = tuple((r, g, b, 0) for r, g, b, _ in palette.entries) if palette is not None else ()
        self._created(state, _Object("palette", lambda slot: variable.CreatePalette(slot, entries, 0x300)))

    def _record_create_region(self, a, state, records):
        if a["region"] is None:
            self._created(state, _Object("region", null=True))  # A failed creation.
            return
        self._created(state, _Object("region", region=a["region"]))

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
        index, entry = self._written(state, handle, records)
        records.append(fixed.SelectObject(index))
        if entry.kind == "pen":
            state.pen_object = entry
        elif entry.kind == "brush":
            state.brush_null = entry.style == BS_NULL
        elif entry.kind == "font":
            state.text_state = replace(state.text_state, font=entry.request)

    def _record_set_text_justification(self, a, state, records):
        justification = (a["break_count"], a["break_extra"])
        state.text_state = replace(state.text_state, justification=justification)  # Not recorded; advances include it.

    def _record_set_text_character_extra(self, a, state, records):
        # EMF has no record; recorded advances include it.
        state.text_state = replace(state.text_state, character_extra=a["extra"])

    def _record_set_text_alignment(self, a, state, records):
        records.append(fixed.SetTextAlign(a["alignment"]))
        state.text_state = replace(state.text_state, alignment=a["alignment"])

    def _record_set_background_mode(self, a, state, records):
        records.append(fixed.SetBkMode(a["mode"]))
        state.background_mode = a["mode"]

    def _record_set_layout(self, a, state, records):
        records.append(fixed.SetLayout(a["layout"]))
        state.layout = a["layout"]

    def _record_text_out(self, a, state, records):
        self._record_ext_text_out({**a, "options": 0, "rectangle": None, "advances": ()}, state, records)

    def _text_context(self, state: _State) -> RasterContext:
        """A raster DC in the recording DC's text state, to lay out text."""
        own = replace(state.snapshot(), path=None, recording_path=False)
        if state.layout & 1:
            # Text records the box it covers on the mirrored reference device.
            own.mapping.set_layout(state.layout & 9)
        return RasterContext.measuring(own, fonts=self.fonts)

    def _text_scales(self, state: _State) -> tuple[float, float]:
        """A GM_COMPATIBLE record's font transform: 0.01 mm per logical unit on the reference device."""
        if state.mapping.graphics_mode == GM_ADVANCED:
            return 0.0, 0.0
        # The page transform alone: a world transform left from GM_ADVANCED
        # still places the text but does not enter the scales.
        mapping = state.mapping
        rounded = self.scale_rounding
        sx, sy = (rounded(Fraction(v, w)) for w, v in zip(*mapping.extents, strict=True))
        if state.layout & 1:
            sx = -sx  # A mirrored DC's page runs leftward.
        (px, py), (mx, my) = self.device.pixels, self.device.millimetres
        # GDI multiplies by the 100 last across and first down.
        across, down = rounded(rounded(mx * sx) * 100), rounded(rounded(sy * 100) * my)
        return rounded(Fraction(across) / px), rounded(Fraction(down) / py)

    def _text_record(self, state, x, y, units, options, rectangle, advances, bounds):
        data = b"".join(ord(unit).to_bytes(2, "little") for unit in units)
        data += bytes(-len(data) % 4)
        dx_offset = 0x4C + len(data)
        data += b"".join(struct.pack("<i", value) for value in advances)
        return text.ExtTextOutW(
            bounds or EMPTY_BOX,
            state.mapping.graphics_mode,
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

    def _text_rectangle(self, state, rectangle) -> Rect | None:
        """A text rectangle as the inclusive device box it fills."""
        (x0, y0), (x1, y1) = (state.mapping.device_point(*rectangle[:2]), state.mapping.device_point(*rectangle[2:]))
        left, right, top, bottom = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
        return (left, top, right - 1, bottom - 1) if left < right and top < bottom else None

    def _record_ext_text_out(self, a, state, records):
        content, options = a["text"], a.get("options", 0)
        rectangle, advances = a.get("rectangle"), tuple(a.get("advances", ()))
        opaque = self._text_rectangle(state, rectangle) if rectangle is not None and options & ETO_OPAQUE else None
        if not content:
            if opaque is not None:
                # GDI records the empty call, then fills the rectangle as glyph output.
                records.append(self._text_record(state, a["x"], a["y"], "", options, rectangle, (), None))
                bounds = self._clipped(state, opaque)
                records.append(
                    self._text_record(state, a["x"], a["y"], "", options | ETO_GLYPH_INDEX, rectangle, (), bounds)
                )
                self._draw(state, bounds)  # The rectangle is painted, even inside a path bracket.
            return
        units, measured, box, position, fixed_position = self._text_context(state).measure_text(a)
        recorded = advances or measured
        bounds = None
        if box is not None:
            bounds = (box[0], box[1], box[2] - 1, box[3] - 1)
        if options & ETO_CLIPPED and rectangle is not None:
            clip = self._text_rectangle(state, rectangle)
            bounds = _intersection(bounds, clip) if bounds is not None and clip is not None else None
        if opaque is not None:
            bounds = _union(bounds, opaque)
        # Text in a path paints nothing and records no bounds.
        bounds = None if state.recording_path else self._clipped(state, bounds)
        records.append(self._text_record(state, a["x"], a["y"], units, options, rectangle, recorded, bounds))
        self._draw(state, bounds)
        if position is not None:
            state.position = position
            state.device_position = None
            state.fixed_position = state.text_end = fixed_position

    def _record_select_palette(self, a, state, records):
        handle = a["handle"]
        if handle is None:
            return  # As a null object selection.
        index, state.palette_object = self._written(state, handle, records)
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
            records.append(variable.SetPaletteEntries(slot, update.start, tuple(update.entries)))
            self._collect(state, update.entries)

    def _record_resize_palette(self, a, state, records):
        slot = self._selected_palette_slot(state)
        if slot is not None:
            records.append(fixed.ResizePalette(slot, a["count"]))

    def _record_animate_palette(self, a, state, records):
        pass  # AnimatePalette is not recorded natively.

    def _record_delete_object(self, a, state, records):
        objects, free = dict(state.file.objects), list(state.file.free)
        entry = objects.pop(a["handle"].serial)
        if entry.slot is not None:
            records.append(fixed.DeleteObject(entry.slot))
            heapq.heappush(free, entry.slot)
        state.file = replace(state.file, objects=objects, free=tuple(free))

    # Mapping

    def _record_set_map_mode(self, a, state, records):
        if a["mode"] == state.mapping.mode != MM_ISOTROPIC:
            return  # Nothing changes, and only MM_ISOTROPIC is written again.
        state.transform_changed |= a["mode"] not in (state.mapping.mode, MM_ANISOTROPIC)
        state.mapping.set_mode(a["mode"])
        records.append(fixed.SetMapMode(a["mode"]))

    def _record_set_window_origin(self, a, state, records):
        state.transform_changed |= state.mapping.window_origin != (a["x"], a["y"])
        state.mapping.window_origin = (a["x"], a["y"])
        records.append(fixed.SetWindowOrgEx(a["x"], a["y"]))

    def _record_set_viewport_origin(self, a, state, records):
        state.transform_changed |= state.mapping.viewport_origin != (a["x"], a["y"])
        state.mapping.viewport_origin = (a["x"], a["y"])
        records.append(fixed.SetViewportOrgEx(a["x"], a["y"]))

    def _record_offset_window_origin(self, a, state, records):
        x, y = state.mapping.window_origin
        self._record_set_window_origin({"x": x + a["x"], "y": y + a["y"]}, state, records)

    def _record_offset_viewport_origin(self, a, state, records):
        x, y = state.mapping.viewport_origin
        self._record_set_viewport_origin({"x": x + a["x"], "y": y + a["y"]}, state, records)

    def _set_extent(self, a, state, *, window):
        mapping, extent = state.mapping, (a["x"], a["y"])
        old = mapping.window_extent if window else mapping.viewport_extent
        if mapping.mode in (MM_ISOTROPIC, MM_ANISOTROPIC) and all(extent):
            state.transform_changed |= extent != old
        mapping.set_extent(window=window, x=a["x"], y=a["y"])

    def _record_set_window_extent(self, a, state, records):
        self._set_extent(a, state, window=True)
        records.append(fixed.SetWindowExtEx(a["x"], a["y"]))

    def _record_set_viewport_extent(self, a, state, records):
        self._set_extent(a, state, window=False)
        records.append(fixed.SetViewportExtEx(a["x"], a["y"]))

    def _scale(self, a, state, records, *, window):
        values = (a["x_numerator"], a["x_denominator"], a["y_numerator"], a["y_denominator"])
        scales = state.mapping.scale_extent(window=window, xn=values[0], xd=values[1], yn=values[2], yd=values[3])
        state.transform_changed |= scales  # Even to the extents it had.
        records.append((fixed.ScaleWindowExtEx if window else fixed.ScaleViewportExtEx)(*values))

    def _record_scale_window_extent(self, a, state, records):
        self._scale(a, state, records, window=True)

    def _record_scale_viewport_extent(self, a, state, records):
        self._scale(a, state, records, window=False)

    def _record_set_graphics_mode(self, a, state, records):
        # There is no EMF record; playback is always in GM_ADVANCED.
        if a["mode"] not in (GM_COMPATIBLE, GM_ADVANCED):
            raise InvalidOperation(f"Graphics mode {a['mode']}")
        state.mapping.graphics_mode = a["mode"]

    def _record_set_polygon_fill_mode(self, a, state, records):
        records.append(fixed.SetPolyFillMode(a["mode"]))
        state.polygon_fill_mode = a["mode"]

    def _record_set_background_color(self, a, state, records):
        records.append(fixed.SetBkColor(a["color"]))
        state.background = a["color"]

    def _record_restore_dc(self, a, state, records):
        # A save named by its number is recorded counted back from the last one.
        records.append(fixed.RestoreDC(self._saved_index(a["saved_dc"]) - len(self._saved)))

    def _record_set_arc_direction(self, a, state, records):
        # Recorded lazily, before the next arc that depends on it.
        state.arc_direction = a["direction"]

    def _world_direction(self, state) -> int:
        """The arc direction in world space, where playback takes it.

        GM_COMPATIBLE has it in device space, so a page mirrored along one
        axis reverses it.
        """
        across, down = self._mirrored(state)
        reversed_ = state.mapping.graphics_mode == GM_COMPATIBLE and across != down
        return 3 - state.arc_direction if reversed_ else state.arc_direction

    def _arc_direction(self, state, records):
        direction = self._world_direction(state)
        if direction != state.file.arc_direction:
            records.append(fixed.SetArcDirection(direction))
            state.file = replace(state.file, arc_direction=direction)

    def _record_set_miter_limit(self, a, state, records):
        # Native recording truncates the float limit to the record's integer.
        if not a["limit"] >= 1:
            raise InvalidOperation("Miter limits are at least 1")
        records.append(fixed.SetMiterLimit(int(a["limit"])))
        state.miter_limit = float(a["limit"])

    def _record_set_world_transform(self, a, state, records):
        values = tuple(a[key] for key in ("m11", "m12", "m21", "m22", "dx", "dy"))
        # Native recording follows SetWorldTransform with MWT_SET of the same
        # matrix, even in GM_COMPATIBLE, where the call itself then fails.
        records.append(fixed.SetWorldTransform(*values))
        records.append(fixed.ModifyWorldTransform(*values, 4))
        world = tuple(map(float32, values))
        if state.mapping.graphics_mode == GM_ADVANCED and in_world_range(world):
            self._transform_world(state, world)

    def _record_modify_world_transform(self, a, state, records):
        values = tuple(a[key] for key in ("m11", "m12", "m21", "m22", "dx", "dy"))
        records.append(fixed.ModifyWorldTransform(*values, a["mode"]))
        if state.mapping.graphics_mode == GM_ADVANCED:
            world = modified_world(state.mapping.world, a["mode"], tuple(float32(v) for v in values))
            if world is not None:
                self._transform_world(state, world)

    def _transform_world(self, state, world):
        state.transform_changed |= not world == state.mapping.world == IDENTITY_TRANSFORM
        state.mapping.world = world
        if world != IDENTITY_TRANSFORM:
            state.file = replace(state.file, world_transformed=True)

    # Drawing

    def _turned_over(self, state, box) -> bool:
        """Whether GM_COMPATIBLE's inclusive edges turn a shape's box over, as one without a width or height.

        The recording DC then records nothing but a pending arc direction,
        and nothing is drawn.
        """
        if state.mapping.graphics_mode != GM_COMPATIBLE:
            return False
        left, top, right, bottom = box
        across, down = self._mirrored(state)
        return (right > left if across else right < left) or (bottom > top if down else bottom < top)

    @staticmethod
    def _shape_context(state: _State) -> RasterContext:
        """A raster DC with the recording DC's transform and arc direction, to build shapes as they are drawn."""
        return RasterContext.measuring(DrawingState(replace(state.mapping), arc_direction=state.arc_direction))

    def _draw_figure(self, state, call) -> None:
        """Account a curved shape by the points of its figure, control points included.

        The shape is built as it is drawn, on a raster DC with the recording
        DC's transform.
        """
        context = self._shape_context(state)
        context.begin_path()
        context.invoke(call)
        points = [
            point for path in context.state.path_figures(close=False) for command in path.commands for point in command
        ]
        box, points = (None, points) if self._wide(state) else (_across(points), ())
        self._draw(state, self._stroked(state, box, fixed_points=points))

    def _record_box(self, a, state, records, record_type, *extra):
        outer, inner = self._shape_box(state, a)
        self._arc_direction(state, records)  # Drawn the same either way, but recorded.
        if self._turned_over(state, inner):
            return
        records.append(record_type(*inner, *extra))
        rectangle = record_type is fixed.Rectangle or 0 in extra  # Without round corners it is a rectangle.
        advanced = state.mapping.graphics_mode == GM_ADVANCED
        if advanced and not rectangle and state.pen_object.style not in (PS_NULL, PS_INSIDEFRAME):
            name = "ellipse" if record_type is fixed.Ellipse else "round_rect"
            arguments = {k: a[k] for k in ("left", "top", "right", "bottom")}
            if extra:
                arguments |= {"ellipse_width": extra[0], "ellipse_height": extra[1]}
            self._draw_figure(state, Call.make(name, **arguments))
            return
        box = self._device_rect(state, *outer, closed=rectangle, curved=not rectangle)
        if state.pen_object.style == PS_NULL:
            if state.brush_null:
                return  # Neither outline nor interior is drawn.
            # Without a pen only the interior is drawn.
            box = (box[0], box[1], box[2] - 1, box[3] - 1)
        elif state.pen_object.style == PS_INSIDEFRAME:
            width = abs(state.pen_object.width * state.mapping.linear_scale[0])
            # A width too large to convert to 28.4 insets nothing.
            width = round(width) if width * 16 < CONVERSION_LIMIT else 0
            box = (box[0] + width // 2, box[1] + width // 2, box[2] - (width - 1) // 2, box[3] - (width - 1) // 2)
        elif rectangle and advanced and self._extent(state) != (0, 0):
            # A wide pen reaches out from where the corners are exactly.
            left, top, right, bottom = outer
            corners = ((left, top), (right, top), (right, bottom), (left, bottom))
            exact = tuple(state.mapping.fixed_point(x, y) for x, y in corners)
            self._draw(state, self._stroked(state, None, frame=True, fixed_points=exact))
            return
        self._draw(state, self._stroked(state, box, frame=rectangle))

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
        if self._turned_over(state, inner):
            return
        records.append(record_type(*inner, a["start_x"], a["start_y"], a["end_x"], a["end_y"]))
        self._draw_figure(state, Call.make(name, **{k: a[k] for k in _RADIAL_ARGUMENTS}))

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
            if not realize_pen(pen.width, *state.mapping.linear_scale, geometric=geometric).cosmetic:
                width, inner = pen.width, box
        if state.mapping.graphics_mode == GM_COMPATIBLE and not width:
            if not state.file.world_transformed:
                return self._shape_context(state).compatible_arc(a)
            inner = box
        return advanced_arc(
            state.mapping,
            inner,
            (a["start_x"], a["start_y"]),
            (a["end_x"], a["end_y"]),
            direction=self._world_direction(state),
            inside_frame=width,
            radial_box=box,
        )

    def _stroke_from_position(self, state, path, end):
        """Account a line from the current position into ``path``; move to ``end``."""
        points = [point for command in path.commands for point in command]
        logical, exact, pixels = self._start(state)
        wide = self._wide(state)
        if wide and state.mapping.graphics_mode == GM_ADVANCED:
            logical, exact = (), (*exact, *state.mapping.fixed_points(logical))
        start = _union(self._path_box(state, logical), _box(pixels))
        if not wide:
            # A thin figure spans the pixels its 28.4 points lie across.
            start, exact, points = _union(_across(points), start), (), ()
        self._draw(state, self._stroked(state, start, fixed_points=(*exact, *points)))
        state.position = (floor(end[0]), floor(end[1]))
        state.device_position = None
        state.fixed_position = path.commands[-1][-1]
        state.text_end = None

    def _record_arc_to(self, a, state, records):
        outer, inner = self._shape_box(state, a)
        self._arc_direction(state, records)
        if self._turned_over(state, inner):
            return
        start, end = (a["start_x"], a["start_y"]), (a["end_x"], a["end_y"])
        records.append(fixed.ArcTo(*inner, *start, *end))
        path = self._arc_to_path(state, a)
        if path is None:
            return  # A box narrower than an inside-frame pen: the call does nothing.
        # The current position is the arc's 28.4 end, floored to a logical point.
        self._stroke_from_position(state, path, state.mapping.floor_logical(path.commands[-1][-1]))

    def _record_move_to(self, a, state, records):
        records.append(fixed.MoveToEx(a["x"], a["y"]))
        state.position, state.fixed_position = (a["x"], a["y"]), None
        state.device_position = None

    def _record_line_to(self, a, state, records):
        records.append(fixed.LineTo(a["x"], a["y"]))
        self._draw(state, self._line_box(state, ((a["x"], a["y"]),), self._start(state)))
        state.position, state.fixed_position = (a["x"], a["y"]), None
        state.device_position = self._device_point(state, a["x"], a["y"])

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
        self._draw(state, bounds)
        if to and points and ("types" not in a or _poly_draw_valid(a["types"], len(points))):
            # A PolyDraw that fails validation is recorded but moves nothing.
            state.position, state.fixed_position = points[-1], None
            state.device_position = self._device_point(state, *points[-1])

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
        if closed and len(flat) < 2:
            return  # The call fails.
        drawn = not closed or min(map(len, figures)) > 1
        bounds = self._clipped(state, self._line_box(state, flat)) if drawn else None
        record_type = narrow if _fits16(flat) else wide
        records.append(record_type(bounds or EMPTY_BOX, figures))
        self._draw(state, bounds)

    def _record_poly_polygon(self, a, state, records):
        self._figures(a["polygons"], state, records, variable.PolyPolygon, variable.PolyPolygon16)

    def _record_poly_polyline(self, a, state, records):
        self._figures(a["polylines"], state, records, variable.PolyPolyline, variable.PolyPolyline16)

    def _record_angle_arc(self, a, state, records):
        x, y, radius = a["x"], a["y"], a["radius"]
        records.append(fixed.AngleArc(x, y, radius & 0xFFFFFFFF, a["start"], a["sweep"]))
        if radius < 0:
            return  # A radius past 2^31 fails natively.
        box = (x - radius, y - radius, x + radius, y + radius)
        path, (cosine, sine) = angle_arc_figure(state.mapping, box, a["start"], a["sweep"])
        self._stroke_from_position(state, path, (x + radius * cosine, y + radius * sine))

    def _record_set_pixel(self, a, state, records):
        records.append(fixed.SetPixelV(a["x"], a["y"], a["color"]))
        x, y = self._device(state, a["x"], a["y"])
        self._draw(state, (x, y, x, y))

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

    def _path_context(self, state: _State) -> RasterContext:
        """A raster DC that holds the path of the recording DC, to add to it or widen it as raster does."""
        own = replace(state.snapshot(), pen=_raster_pen(state.pen_object))
        if state.path:
            # The path starts at the DC's current position. Afterwards it
            # keeps its own, so figures continue across curves.
            own.position, own.device_position, own.fixed_position = state.path_position
        return RasterContext.measuring(own)

    def _take_path(self, state: _State, context: RasterContext) -> None:
        own = context.state
        state.path = own.path
        state.path_position = own.position, own.device_position, own.fixed_position

    def _follow_path(self, call: Call, state: _State) -> None:
        """Add what a call adds to the path of the recording DC.

        In GM_COMPATIBLE, ArcTo builds its figure as in GM_ADVANCED, but from
        its inclusive box, as the recording DC does.
        """
        if call.name in _TEXT_CALLS:
            self._follow_text(call, state)
            return
        if call.name in _BOX_SHAPES and self._turned_over(state, self._shape_box(state, call.kwargs)[1]):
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
                end = state.mapping.floor_logical(path.commands[-1][-1])
                context.stroke_from_position(path, end, cached=state.fixed_position is None)
            else:
                context.invoke(call)
        except InvalidOperation:
            return  # The call failed before changing the path, as natively.
        self._take_path(state, context)

    def _follow_text(self, call: Call, state: _State) -> None:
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

    def _clip_path_box(self, state) -> Rect | None:
        """The bounding box of the region SelectClipPath makes from the path, filled by the polygon fill mode.

        None for a path without figures, which makes no region and keeps the clip.
        """
        contours = tuple(list(path.flattened().vertices) for path in state.path_figures(close=True))
        return _fill_box(contours, state.polygon_fill_mode) if contours else None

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
            ex, ey = self._extent(state) if stroke else (0, 0)
            bounds = self._clipped(
                state, _across((x + dx, y + dy) for x, y in points for dx, dy in ((-ex, -ey), (ex, ey)))
            )
            state.path = None
        records.append(record_type(*(bounds or EMPTY_BOX)))
        self._draw(state, bounds)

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
        box = self._clip_path_box(state) if state.path is not None else None
        if box is not None:
            self._combine_clip(state, box, a["mode"])
        state.path = None

    # Regions and clipping

    def _region(self, state, handle) -> RegionGeometry:
        return self._object(state, handle).region

    def _region_bounds(self, geometry: RegionGeometry) -> Rect:
        box = _union(None, None)
        for left, top, right, bottom in geometry.rectangles:
            box = _union(box, (left, top, right - 1, bottom - 1))
        return box or EMPTY_BOX

    def _drawn_region(self, state, geometry: RegionGeometry) -> Rect | None:
        """The device pixels of a region that is drawn, as its corners map; rotated, its outline is filled."""
        mapping = state.mapping
        if mapping.rotated:
            loops = region_outlines(geometry.rectangles)
            return _turned_box([[mapping.fixed_point(*point) for point in loop] for loop in loops])
        box = None
        for left, top, right, bottom in geometry.rectangles:
            x0, y0, x1, y1 = _box((mapping.region_point(left, top), mapping.region_point(right, bottom)))
            if x0 < x1 and y0 < y1:
                box = _union(box, (x0, y0, x1 - 1, y1 - 1))
        return box

    def _filled_corners(self, state, left, top, right, bottom) -> Rect | None:
        """The pixels that filling a rotated rectangle covers, from the pixels its corners fall on."""
        corners = ((left, top), (right, top), (right, bottom), (left, bottom))
        return _turned_box([[(16 * x, 16 * y) for x, y in (self._device(state, *corner) for corner in corners)]])

    def _clip_rect(self, state, a) -> Rect:
        """The inclusive box of a clip rectangle: its corners' pixels, the far edges left out."""
        left, top, right, bottom = a["left"], a["top"], a["right"], a["bottom"]
        if state.mapping.rotated:
            return self._filled_corners(state, left, top, right, bottom) or EMPTY_BOX
        x0, y0, x1, y1 = _box((self._device(state, left, top), self._device(state, right, bottom)))
        return x0, y0, x1 - 1, y1 - 1

    def _record_intersect_clip_rect(self, a, state, records):
        records.append(fixed.IntersectClipRect(a["left"], a["top"], a["right"], a["bottom"]))
        rect = self._clip_rect(state, a)
        state.clip_box = rect if state.clip_box is None else (_intersection(state.clip_box, rect) or EMPTY_BOX)

    def _record_exclude_clip_rect(self, a, state, records):
        """The clip box becomes the bounding box of what the exclusion leaves."""
        records.append(fixed.ExcludeClipRect(a["left"], a["top"], a["right"], a["bottom"]))
        if state.clip_box is None:
            return  # What a hole leaves of an unclipped DC has no bounds.
        box = state.clip_box
        hole = self._clip_rect(state, a)
        left, top, right, bottom = box
        pieces = (
            (left, top, right, hole[1] - 1),
            (left, hole[3] + 1, right, bottom),
            (left, max(top, hole[1]), hole[0] - 1, min(bottom, hole[3])),
            (hole[2] + 1, max(top, hole[1]), right, min(bottom, hole[3])),
        )
        remaining = None
        for piece in pieces:
            piece = _intersection(piece, box) if piece[0] <= piece[2] and piece[1] <= piece[3] else None
            remaining = _union(remaining, piece)
        state.clip_box = remaining or EMPTY_BOX

    def _record_offset_clip_region(self, a, state, records):
        records.append(fixed.OffsetClipRgn(a["x"], a["y"]))
        if state.clip_box is not None:
            dx, dy = (round(value) for value in state.mapping.clip_displacement(a["x"], a["y"]))
            left, top, right, bottom = state.clip_box
            state.clip_box = (left + dx, top + dy, right + dx, bottom + dy)

    def _record_set_meta_region(self, a, state, records):
        """The clip region narrows the meta region and is then as if never set."""
        records.append(fixed.SetMetaRgn())
        if state.clip_box is not None:
            state.meta_box = self._clipped(state, state.clip_box) or EMPTY_BOX
            state.clip_box = None

    def _combine_clip(self, state, box: Rect | None, mode: int) -> None:
        if mode == RGN_COPY:
            state.clip_box = box
        elif mode == 1:  # RGN_AND
            if state.clip_box is None:
                state.clip_box = box
            elif box is not None:
                state.clip_box = _intersection(state.clip_box, box) or EMPTY_BOX
        elif mode in (2, 3) and state.clip_box is not None:  # RGN_OR, RGN_XOR
            if box is None or state.clip_box == EMPTY_BOX:
                state.clip_box = box
            elif box != EMPTY_BOX:
                state.clip_box = _union(state.clip_box, box)

    def _record_select_clip_region(self, a, state, records):
        self._record_ext_select_clip_region({"region": a["region"], "mode": RGN_COPY}, state, records)

    def _record_ext_select_clip_region(self, a, state, records):
        if a["region"] is None:
            records.append(variable.ExtSelectClipRgn(a["mode"], b""))
            if a["mode"] == RGN_COPY:
                state.clip_box = None
            return
        geometry = self._region(state, a["region"])
        records.append(variable.ExtSelectClipRgn(a["mode"], region_data(geometry.rectangles)))
        bounds = self._region_bounds(geometry)
        self._combine_clip(state, bounds if bounds[0] <= bounds[2] else EMPTY_BOX, a["mode"])

    def _record_fill_region(self, a, state, records):
        geometry = self._region(state, a["region"])
        brush = self._written(state, a["brush"], records)[0]
        bounds = self._clipped(state, self._drawn_region(state, geometry))
        records.append(
            variable.FillRgn(bounds=bounds or EMPTY_BOX, brush=brush, region=region_data(geometry.rectangles))
        )
        self._draw(state, bounds)

    def _record_frame_region(self, a, state, records):
        geometry = self._region(state, a["region"])
        brush = self._written(state, a["brush"], records)[0]
        bounds = self._clipped(state, self._drawn_region(state, geometry))
        records.append(
            variable.FrameRgn(
                bounds=bounds or EMPTY_BOX,
                brush=brush,
                width=a["width"],
                height=a["height"],
                region=region_data(geometry.rectangles),
            )
        )
        self._draw(state, bounds)

    def _record_paint_region(self, a, state, records):
        geometry = self._region(state, a["region"])
        bounds = self._clipped(state, self._drawn_region(state, geometry))
        records.append(variable.PaintRgn(bounds=bounds or EMPTY_BOX, region=region_data(geometry.rectangles)))
        self._draw(state, bounds)

    def _record_invert_region(self, a, state, records):
        geometry = self._region(state, a["region"])
        bounds = self._clipped(state, self._drawn_region(state, geometry))
        records.append(variable.InvertRgn(bounds=bounds or EMPTY_BOX, region=region_data(geometry.rectangles)))
        self._draw(state, bounds)

    # Transfers

    def _transfer_bounds(self, state, x, y, width, height, *, mirrored=False) -> Rect | None:
        """The pixels between two opposite corners, without the right and bottom ones.

        A ``mirrored`` transfer leaves out those of its second corner instead,
        which a page that runs backward has on the left or at the top.
        """
        first, last = self._device(state, x, y), self._device(state, x + width, y + height)
        left, top, right, bottom = _box((first, last))
        if left == right or top == bottom:
            return None
        dx, dy = (int(mirrored and a > b) for a, b in zip(first, last, strict=True))
        return left + dx, top + dy, right - 1 + dx, bottom - 1 + dy

    def _blend_bounds(self, state, x, y, width, height) -> Rect | None:
        if state.mapping.rotated:
            corners = ((x, y), (x + width, y), (x + width, y + height), (x, y + height))
            return _spanned(state.mapping.fixed_point(*corner) for corner in corners)
        return self._transfer_bounds(state, x, y, width, height, mirrored=True)

    def _transfer(self, cls, bounds, values, state, records, *blocks):
        """Record a transfer into the device ``bounds``, as far as the clipping lets it draw."""
        bounds = self._clipped(state, bounds)
        values |= zip(bitmaps.BOUNDS, bounds or EMPTY_BOX, strict=True)
        records.append(_offset_record(cls, values, *blocks))
        self._draw(state, bounds)

    def _blit(self, cls, a, state, records, *, source=True, extra=None, mask=None, place=None):
        source = source and a.get("source") is not None
        if not source and uses_source(a["rop"]):
            return  # The call fails.
        values = {key: a[key] for key in ("x", "y", "width", "height")}
        values |= {"src_m11": 1.0, "src_m22": 1.0}
        values |= extra or {}
        blocks = ()
        if source:
            values |= {"src_x": a["src_x"], "src_y": a["src_y"], "background": _source_background(a["source"], state)}
            blocks = (device_bitmap(a["source"]), mask)
        bounds = (place or self._transfer_bounds)(state, a["x"], a["y"], a["width"], a["height"])
        self._transfer(cls, bounds, values, state, records, *blocks)

    def _record_pat_blt(self, a, state, records):
        self._blit(bitmaps.BitBlt, a, state, records, source=False, extra={"rop": a["rop"]})

    def _record_bit_blt(self, a, state, records):
        """A legacy-bitmap BitBlt as a recording DC sees it (see ``_legacy_source``); without a source, PatBlt."""
        if a["source"] is None:
            self._record_pat_blt(a, state, records)
            return
        source = _legacy_source(a["source"])
        if source is not None:
            self._record_dib_bit_blt({**a, "source": source}, state, records)

    def _record_stretch_blt(self, a, state, records):
        """A legacy-bitmap StretchBlt as a recording DC sees it (see ``_legacy_source``); without a source, PatBlt."""
        if a["source"] is None:
            self._record_pat_blt(a, state, records)
            return
        source = _legacy_source(a["source"])
        if source is not None:
            self._record_dib_stretch_blt({**a, "source": source}, state, records)

    def _record_escape(self, a, state, records):
        pass  # An EMF DC records no escape, MFCOMMENT included; comments come from GdiComment.

    def _record_gdi_comment(self, a, state, records):
        records.append(variable.Comment(a["data"]))

    def _record_set_mapper_flags(self, a, state, records):
        pass  # A recording DC keeps no mapper flags.

    def _record_set_font_xform(self, a, state, records):
        pass  # Playback's per-record font scales; a recording DC derives its own.

    def _record_dib_bit_blt(self, a, state, records):
        self._blit(bitmaps.BitBlt, a, state, records, extra={"rop": a["rop"]})

    def _record_dib_stretch_blt(self, a, state, records):
        if a["source"] is None:
            self._record_pat_blt(a, state, records)
            return
        sizes = {"src_width": a["src_width"], "src_height": a["src_height"], "rop": a["rop"]}
        self._blit(bitmaps.StretchBlt, a, state, records, extra=sizes)

    def _record_alpha_blend(self, a, state, records):
        sizes = {"src_width": a["src_width"], "src_height": a["src_height"], "blend": a["blend"]}
        self._blit(bitmaps.AlphaBlend, a, state, records, extra=sizes, place=self._blend_bounds)

    def _record_transparent_blt(self, a, state, records):
        sizes = {"src_width": a["src_width"], "src_height": a["src_height"], "transparent": a["transparent"]}
        self._blit(bitmaps.TransparentBlt, a, state, records, extra=sizes, place=self._blend_bounds)

    def _record_mask_blt(self, a, state, records):
        if a["source"] is None:
            return  # Native recording writes nothing for a source-less MaskBlt.
        mask = None if a["mask"] is None else mask_bitmap(a["mask"])
        if mask is None and a["mask"] is not None:
            return  # GDI fails a MaskBlt whose mask is not a 1-bpp bitmap.
        extra = {"rop": a["rop"], "mask_x": a["mask_x"], "mask_y": a["mask_y"], "mask_usage": 2}
        if a.get("src_size") is not None:
            # A stretched source is a scaling source transform.
            extra |= {"src_m11": a["src_size"][0] / a["width"], "src_m22": a["src_size"][1] / a["height"]}
        self._blit(bitmaps.MaskBlt, a, state, records, extra=extra, mask=mask)

    def _record_plg_blt(self, a, state, records):
        (x0, y0), (x1, y1), (x2, y2) = a["points"]
        corners = [state.mapping.fixed_point(x, y) for x, y in a["points"]]
        corners.append(tuple(b + c - a for a, b, c in zip(*corners, strict=True)))
        values = {"x0": x0, "y0": y0, "x1": x1, "y1": y1, "x2": x2, "y2": y2}
        values |= {key: a[key] for key in ("src_x", "src_y", "src_width", "src_height", "mask_x", "mask_y")}
        values |= {"src_m11": 1.0, "src_m22": 1.0, "mask_usage": 2}
        values["background"] = _source_background(a["source"], state)
        mask = None if a["mask"] is None else mask_bitmap(a["mask"])
        if mask is None and a["mask"] is not None:
            return  # GDI fails a PlgBlt whose mask is not a 1-bpp bitmap.
        self._transfer(bitmaps.PlgBlt, _spanned(corners), values, state, records, device_bitmap(a["source"]), mask)

    def _record_set_dib_to_device(self, a, state, records):
        values = {key: a[key] for key in ("x", "y", "src_x", "src_y", "start_scan", "scan_count")}
        values |= {"src_width": a["width"], "src_height": a["height"]}
        x, y = self._device(state, a["x"], a["y"])  # Its size is in pixels.
        bounds = (x, y, x + a["width"] - 1, y + a["height"] - 1)
        self._packed_transfer(bitmaps.SetDIBitsToDevice, bounds, a, values, state, records)

    def _record_stretch_dib(self, a, state, records):
        if a["source"] is None and uses_source(a["rop"]):
            return  # The call fails.
        keys = ("x", "y", "width", "height", "src_x", "src_y", "src_width", "src_height", "rop")
        mirrored = not state.mapping.rotated
        bounds = self._transfer_bounds(state, a["x"], a["y"], a["width"], a["height"], mirrored=mirrored)
        self._packed_transfer(bitmaps.StretchDIBits, bounds, a, {key: a[key] for key in keys}, state, records)

    def _packed_transfer(self, cls, bounds, a, values, state, records):
        """Record a transfer of a packed DIB, which is written as given; one without a bitmap has no blocks."""
        usage = a["color_usage"]
        blocks = () if a["source"] is None else (split_dib(a["source"], usage),)
        self._transfer(cls, bounds, values | {"usage": usage}, state, records, *blocks)

    def _record_gradient_fill(self, a, state, records):
        vertices = tuple(tuple(vertex) for vertex in a["vertices"])
        box = self._device_box(state, ((x, y) for x, y, *_ in vertices))
        bounds = self._clipped(state, (box[0], box[1], box[2] - 1, box[3] - 1) if box else None)
        meshes = tuple(tuple(mesh) for mesh in a["meshes"])
        records.append(variable.GradientFill(bounds or EMPTY_BOX, a["mode"], vertices, meshes))
        self._draw(state, bounds)

    # Output ------------------------------------------------------------------

    @property
    def bounds(self) -> Rect:
        """The inclusive device bounds of everything recorded, or (0, 0, -1, -1)."""
        return self._state.file.bounds or EMPTY_BOX

    def frame(self, box: Rect | None = None) -> Rect:
        """The picture frame of an inclusive box of pixels, in 0.01 mm. Native recording derives it from the bounds."""
        (width, height), (mm_x, mm_y) = self.device.pixels, self.device.millimetres
        left, top, right, bottom = self.bounds if box is None else box
        scale_x, scale_y = mm_x * 100 / width, mm_y * 100 / height
        return tuple(
            int(value * scale + copysign(0.5, value))  # A half goes away from zero.
            for value, scale in zip((left, top, right, bottom), (scale_x, scale_y, scale_x, scale_y), strict=True)
        )

    def metafile(self, *, frame: Rect | None = None, description: str | None = None) -> Metafile:
        saves = len(self._saved)
        result = Metafile.build(
            (
                *self.records,
                *((fixed.RestoreDC(-saves),) if saves else ()),  # Closing the DC undoes the saves it still holds.
                variable.Eof(tuple(self._state.file.colours)),
            ),
            bounds=self.bounds,
            frame=self.frame() if frame is None else frame,
            device=self.device,
            description=description,
        )
        if self.micrometres is None:
            return result
        extra = bytearray(result.header.extra)
        extra[12:20] = struct.pack("<2i", *self.micrometres)
        return replace(result, header=replace(result.header, extra=bytes(extra)))

    def to_bytes(self, *, frame: Rect | None = None, description: str | None = None) -> bytes:
        return self.metafile(frame=frame, description=description).to_bytes()


# The object arguments of calls that fail, recording nothing, when given NULL.
_NULL_FAILS = {
    "fill_region": ("region", "brush"),
    "frame_region": ("region", "brush"),
    "paint_region": ("region",),
    "invert_region": ("region",),
}
_BOX_SHAPES = frozenset(("rectangle", "ellipse", "round_rect", "arc", "arc_to", "chord", "pie"))
# Shapes that GDI draws as paths whatever the pen, unlike Arc, Chord and Pie.
_PATH_SHAPES = frozenset(
    (
        "ellipse",
        "round_rect",
        "polygon",
        "poly_polygon",
        "poly_bezier",
        "fill_path",
        "stroke_path",
        "stroke_and_fill_path",
    )
)
_TEXT_CALLS = frozenset(("text_out", "ext_text_out"))
# Calls that stroke with the pen.
_PEN_CALLS = _BOX_SHAPES | {
    "line_to",
    "polyline",
    "polyline_to",
    "polygon",
    "poly_polygon",
    "poly_polyline",
    "poly_bezier",
    "poly_bezier_to",
    "poly_draw",
    "angle_arc",
    "stroke_path",
    "stroke_and_fill_path",
}
# Calls that use the transform before anything else; ArcTo does so later.
_TRANSFORM_CALLS = (_PEN_CALLS - {"arc_to"}) | {
    "set_pixel",
    "pat_blt",
    "bit_blt",
    "stretch_blt",
    "dib_bit_blt",
    "dib_stretch_blt",
    "alpha_blend",
    "transparent_blt",
    "flood_fill",
    "ext_flood_fill",
    "fill_region",
    "frame_region",
    "invert_region",
    "paint_region",
    "intersect_clip_rect",
    "exclude_clip_rect",
    "fill_path",
    "widen_path",
}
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

# The reference display's colour depth.
REFERENCE_BITS = 32
# A memory DC's default bitmap: 1x1, monochrome, black.
DEFAULT_MEMORY_BITMAP = BitmapData(
    "dib",
    struct.pack("<IiiHHIIiiII", 40, 1, 1, 1, 1, 0, 4, 0, 0, 0, 0) + bytes((0, 0, 0, 0, 255, 255, 255, 0, 0, 0, 0, 0)),
)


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


_SIMPLE = {
    "save_dc": lambda a: fixed.SaveDC(),
    "set_rop2": lambda a: fixed.SetROP2(a["mode"]),
    "set_stretch_mode": lambda a: fixed.SetStretchBltMode(a["mode"]),
    "set_text_color": lambda a: fixed.SetTextColor(a["color"]),
    "set_brush_origin": lambda a: fixed.SetBrushOrgEx(a["x"], a["y"]),
    "set_color_adjustment": lambda a: fixed.SetColorAdjustment(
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
    ),
}
