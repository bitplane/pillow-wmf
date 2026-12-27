"""GDI rasterization into a Pillow RGB image."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import astuple, replace
from functools import partial
from itertools import chain, pairwise, starmap
from typing import TYPE_CHECKING, Any

from PIL import Image

from .bitmap import RejectedBitmap
from .budget import (
    GeometryBudget,
    charge_bitmap_work,
    charge_geometry_points,
    charge_painting,
    hold_memory,
    recall,
)
from .clip import ClipRegion, PolygonRegion, Region, RegionMask, outline_region, region_outlines, too_far, too_tall
from .constants import (
    BS_HATCHED,
    BS_NULL,
    BS_SOLID,
    DEFAULT_PALETTE,
    DEVICE_DEFAULT_FONT,
    ETO_CLIPPED,
    ETO_OPAQUE,
    FLOODFILLBORDER,
    FLOODFILLSURFACE,
    GM_ADVANCED,
    NULL_BRUSH,
    PS_NULL,
    PS_SOLID,
    R2_BLACK,
    R2_COPYPEN,
    R2_NOP,
    R2_NOT,
    R2_WHITE,
    RGN_AND,
    RGN_COPY,
    RGN_DIFF,
    STOCK_BRUSH_COLORS,
    STOCK_COLOR_SPACE,
    TA_UPDATECP,
    WINDING,
)
from .ellipse import (
    BoxFigures,
    angle_arc_figure,
    box_corners,
    circle_box,
)
from .execution import CREATED_KINDS, ExecutionContext
from .font_requests import STOCK_FONTS, FontsWhenNeeded, no_fonts, ready
from .gdi import Call, Handle, InvalidOperation, PreparedCall, UnsupportedOperation
from .geometry import MANY_FIGURES, Curves, DevicePath, Point, extent, kept, made, union
from .gradient import mesh_triangles
from .limits import (
    DEFAULT_LIMITS,
    POLY_DRAW_BYTES,
    POLYGON_BYTES,
    RECTANGLE_BYTES,
    VERTEX_BYTES,
    WIDENED_POINT_BYTES,
    Limits,
)
from .mapping import Mapping
from .numeric import float32, int32
from .objects import FontRequest, RegionOutline
from .palette import LogicalPalette, logical_color
from .points import PointArray
from .position import CurrentPosition
from .raster_paint import RasterPainter
from .raster_state import (
    STATE_CALLS,
    STOCK_PENS,
    TEXT_CALLS,
    DrawingState,
    RecordedPath,
    color_space_created,
    make_brush,
    make_dib_pattern_brush,
    make_ext_pen,
    make_pattern_brush,
    make_pen,
)
from .raster_state import Brush as Brush
from .raster_state import Pen as Pen
from .raster_state import TextState as TextState
from .stroke import frame_footprint, frame_pen
from .surface import Surface
from .transfer import (
    TRANSFER_CALLS,
    FailedTransfer,
    TransferPreparation,
)

# The modules for text are imported by the methods that need them, as with their libraries they take long to load.
if TYPE_CHECKING:
    from fractions import Fraction

    from .text import FontCollection
    from .text_layout import TextLayout

# Escapes, printer operations and embedded metadata alike, have no effect on
# the native RGB memory device: GDI fails the ones it does not support.


# A preparation for a call that fails natively without effect.
NATIVE_FAILURE = object()


def _overflows(paths) -> bool:
    """Whether the paths' 28.4 extent overflows 32 bits; native drawing then fails."""
    box = union(path.extent for path in paths)
    return box is not None and (box[2] - box[0] > 0x7FFFFFFF or box[3] - box[1] > 0x7FFFFFFF)


class RasterContext(ExecutionContext[DrawingState]):
    """Draw GDI calls into an RGB Pillow image.

    What cannot be drawn raises ``UnsupportedOperation``. Playback leaves the
    record out and reports it, or raises with ``strict=True``.
    """

    def __init__(
        self,
        width: int,
        height: int,
        *,
        background: str | tuple[int, ...] = (255, 255, 255),
        limits: Limits | None = None,
        trace_calls: bool = False,
        fonts: FontCollection | FontsWhenNeeded | None = None,
    ) -> None:
        limits = limits if limits is not None else DEFAULT_LIMITS
        self._start(
            Surface(width, height, background), limits, GeometryBudget.within(limits, width, height), fonts, trace_calls
        )

    def _start(self, surface: Surface, limits: Limits, geometry: GeometryBudget, fonts, trace_calls: bool) -> None:
        super().__init__(trace_calls=trace_calls)
        self.surface = surface
        self.limits = limits
        self._geometry_budget = geometry
        self._given_fonts = fonts if fonts is not None else FontsWhenNeeded(no_fonts)
        width, height = surface.width, surface.height
        self._objects: dict[Handle, Pen | Brush | FontRequest | Region | LogicalPalette | None] = {}
        self._state = DrawingState(
            Mapping(window_extent=(width, height), viewport_extent=(width, height), surface_width=width)
        )
        # The DC starts with the stock default palette selected.
        self._default_palette: LogicalPalette | None = self._state.palette
        self._font_xform = None

    @classmethod
    def lent(
        cls, surface: Surface, *, limits: Limits, geometry: GeometryBudget, fonts: FontCollection | None = None
    ) -> RasterContext:
        """A context to draw on a surface that exists already, within an allowance that contexts of a picture share."""
        context = cls.__new__(cls)
        context._start(surface, limits, geometry, fonts, trace_calls=False)
        return context

    @classmethod
    def measuring(cls, state: DrawingState, *, fonts: FontCollection | FontsWhenNeeded | None = None) -> RasterContext:
        """A context without a picture for the DC state given, which its calls change: to build a path or lay out text."""
        context = cls(1, 1, trace_calls=False, fonts=fonts)
        context._state = state
        return context

    @property
    def max_bitmap_pixels(self) -> int:
        return self.limits.max_bitmap_pixels

    def extend_limits(self, size: int) -> None:
        self._geometry_budget.grow(size)

    def charge_work(self, units: int) -> None:
        with self._geometry_budget.activate():
            charge_bitmap_work(units)

    @property
    def state(self) -> DrawingState:
        """The live DC state."""
        return self._state

    @property
    def geometry(self) -> GeometryBudget:
        """What drawing may still cost, for work that a caller does on behalf of this context."""
        return self._geometry_budget

    @property
    def image(self) -> Image.Image:
        """The live canvas owned by ``surface``."""
        return self.surface.image

    @property
    def clip_bytes(self) -> int:
        """About how many bytes the clip takes, with those of the saved states."""
        last = self._saved[-1].clip if self._saved else ClipRegion()
        return self._state.saved_clips + self._state.clip.beyond(last)

    @property
    def size(self) -> tuple[int, int]:
        """Of the canvas, in pixels."""
        return self.surface.width, self.surface.height

    @property
    def mapping(self) -> Mapping:
        return self._state.mapping

    @mapping.setter
    def mapping(self, value: Mapping) -> None:
        self._state.mapping = value

    def _point(self, x: int, y: int) -> tuple[int, int]:
        return self.mapping.device_point(x, y)

    def is_null_object(self, handle: Handle) -> bool:
        return handle.owner is self and handle in self._objects and self._objects[handle] is None

    @property
    def _bounds(self) -> tuple[int, int, int, int]:
        """The surface, as a rectangle of pixels."""
        return 0, 0, self.surface.width, self.surface.height

    def _select_region(self, region: Region | None, mode: int = RGN_COPY):
        """ExtSelectClipRgn. Without a region, which only RGN_COPY accepts, there is no clip."""
        if region is None:
            self._state.clip = self._state.clip.select(None)
            return
        if self.mapping.rtl:
            region = region.whole().transformed(lambda x, y: (self.surface.width - x, y))
        self._state.clip = self._state.clip.combine(region, mode, self._bounds)

    def _path_point(self, x: int, y: int) -> tuple[int, int]:
        """A 28.4 path vertex: whole pixels in GM_COMPATIBLE, sixteenths in GM_ADVANCED.

        The 28.4 values are 32-bit and wrap.
        """
        if self.mapping.graphics_mode == GM_ADVANCED:
            return tuple(int32(value) for value in self.mapping.fixed_point(x, y))
        x, y = self._point(x, y)
        return int32(x * 16), int32(y * 16)

    def _mapped_path(self, points, *, polyline=False, opened=True, many=False) -> Sequence[Point]:
        """The 28.4 vertices of a figure, as an array if the figure is one of ``many`` or is kept in a path."""
        mapped = partial(self.mapping.each_fixed_point, opened=opened)
        if polyline and not self._state.recording_path:
            pen = self._painter().realized_pen
            if pen.cosmetic and not self._state.pen.styled:
                # Solid cosmetic polylines have a call of their own, which
                # leaves each coordinate it cannot convert at zero.
                def mapped(points):
                    return starmap(self.mapping.fixed_point, points)

        points = mapped(points)
        if self.mapping.graphics_mode != GM_ADVANCED:
            points = ((int32(x + 8 & ~15), int32(y + 8 & ~15)) for x, y in points)
        else:
            points = ((int32(x), int32(y)) for x, y in points)
        return PointArray(points) if many or self._state.recording_path else kept(points, "i")

    def _prepare_effect(self, call):
        """Preparation lives beside its handler; simple calls need none."""
        if call.name in TRANSFER_CALLS:
            return getattr(self._transfer_preparation(), call.name)(call.kwargs)
        prepare = getattr(self, f"_prepare_{call.name}", None)
        return prepare(call.kwargs) if prepare is not None else None

    def prepare(self, call: Call) -> PreparedCall:
        self._check_usable()
        call = self._prepare(call)
        if call.name in STATE_CALLS:
            handler = self._apply_state_call
        elif call.name in TRANSFER_CALLS:
            handler = self._apply_transfer
        else:
            handler = getattr(self, f"_apply_{call.name}", None)
        if handler is None:
            raise UnsupportedOperation(call.name)
        try:
            with self._geometry_budget.activate():
                prepared = self._prepare_effect(call)
        except (RejectedBitmap, FailedTransfer):
            # Native GDI rejects the bitmap or the transfer: creation yields a
            # null object and any other call fails without effect.
            prepared = None if call.name in CREATED_KINDS else NATIVE_FAILURE
        # Creation preparation returns the realized object, or None for a native null object.
        null = call.name in CREATED_KINDS and prepared is None
        return PreparedCall(self, self._revision, call, (handler, prepared), null)

    def _execute(self, token):
        call = token.call
        handler, prepared = token.payload
        result = self._result(call)
        # Input rejection belongs in prepare; execution failures are fatal.
        with self._geometry_budget.activate():
            if prepared is not NATIVE_FAILURE:
                self._state.use_transform(call.name)
                if call.name in TEXT_CALLS:
                    self._state.realize_font(self._font_xform)
                    if self._state.text_state.alignment & TA_UPDATECP and self.language_pack_draws(call.kwargs):
                        self._state.invert_transform()  # It asks for the current position.
                handler(call, prepared, result)
                if call.name == "arc_to":
                    self._state.transform_changed = False  # Used once the line to the arc has its start.
        self._commit(call)
        if isinstance(result, Handle) and self.is_null_object(result):
            # Intern failed creations so file-slot reuse cannot leak handles.
            del self._live[result.serial]
            del self._objects[result]
            result = Handle(0, result.kind, self)
            self._objects[result] = None
        return result

    def _apply_state_call(self, call, prepared, result):
        getattr(self._state, call.name)(**call.kwargs)

    def _apply_escape(self, call, prepared, result):
        pass  # Printer escapes have no effect on a bitmap DC.

    _apply_realize_palette = _apply_escape
    _apply_gdi_comment = _apply_escape
    _apply_named_escape = _apply_escape
    # Colours stay as they are, and nothing plays OpenGL.
    _apply_set_icm_mode = _apply_escape
    _apply_set_icm_profile = _apply_escape
    _apply_set_color_space = _apply_escape
    _apply_color_correct_palette = _apply_escape
    _apply_set_pixel_format = _apply_escape
    _apply_add_gls_record = _apply_escape

    @property
    def fonts(self) -> FontCollection:
        return ready(self._given_fonts)

    @fonts.setter
    def fonts(self, fonts: FontCollection | FontsWhenNeeded) -> None:
        self._given_fonts = fonts

    def _prepare_text_out(self, a):
        try:
            return self.prepare_text(a)
        except UnsupportedOperation as error:
            raise UnsupportedOperation(f"text_out: {error}") from error

    def _apply_text_out(self, call, prepared, result):
        a = call.kwargs
        if self._state.recording_path and a["text"]:
            self._text_to_path(*prepared, a.get("options", 0))
            return
        # Without a string, the ETO_OPAQUE rectangle is painted, even inside a path bracket.
        self._draw_text(*prepared, a.get("options", 0))

    def _text_to_path(self, layout, rectangle, options):
        """Add text to the open path instead of painting it; see ``text_path_figures``."""
        from .text_preparation import text_path_figures

        figures = text_path_figures(layout, rectangle, options)
        if figures is None:
            return
        for figure in figures:
            self._record_figure(figure)
        self._state.text_ended(layout.position, layout.fixed_position)

    def _prepare_ext_text_out(self, a):
        try:
            return self.prepare_text(a)
        except UnsupportedOperation as error:
            raise UnsupportedOperation(f"ext_text_out: {error}") from error

    _apply_ext_text_out = _apply_text_out

    def _prepare_poly_text_out(self, a):
        """Lay out the texts in turn on a copy of the DC, as each can start where the last one ended."""
        context = type(self).measuring(self._state.snapshot(), fonts=self._given_fonts)
        context._font_xform = self._font_xform
        context._state.realized_fonts = set(self._state.realized_fonts)
        calls = []
        from .text_preparation import accepted_texts

        for text in accepted_texts(a["texts"]):
            layout, _ = prepared = context._prepare_ext_text_out(vars(text))
            context._state.use_transform("ext_text_out")
            context._state.realize_font(self._font_xform)
            context._state.text_ended(layout.position, layout.fixed_position)
            calls.append((Call("ext_text_out", tuple(vars(text).items())), prepared))
        return calls

    def _apply_poly_text_out(self, call, prepared, result):
        for text, layout in prepared:
            self._state.use_transform(text.name)
            self._state.realize_font(self._font_xform)
            self._apply_ext_text_out(text, layout, None)

    def _store_object(self, call, prepared, result):
        # Store native null creations too; execution normalizes their handles.
        self._objects[result] = prepared

    def _prepare_create_palette(self, a):
        palette = a["palette"]
        return LogicalPalette(palette.entries) if palette is not None and palette.entries else None

    _apply_create_palette = _store_object

    def _apply_select_palette(self, call, prepared, result):
        a = call.kwargs
        if a["handle"] is not None and self._objects[a["handle"]] is not None:
            self._state.palette = self._objects[a["handle"]]

    def _apply_set_palette_entries(self, call, prepared, result):
        name = call.name
        a = call.kwargs
        self._state.palette.update(a["palette"].start, a["palette"].entries, animate=name == "animate_palette")

    _apply_animate_palette = _apply_set_palette_entries

    def _prepare_resize_palette(self, a):
        if not 1 <= a["count"] <= 1024:
            return NATIVE_FAILURE

    def _apply_resize_palette(self, call, prepared, result):
        a = call.kwargs
        self._state.palette.resize(a["count"])

    def stroke_from_position(self, path: DevicePath) -> None:
        """Stroke a line from the current position into ``path``; move to where it ends."""
        self._stroke_path(DevicePath(((self._start_point(), path.commands[0][0]), *path.commands)), extend=True)
        self._state.ended_at(path.commands[-1][-1])

    def _start_point(self, *, line=False):
        """The 28.4 point a *To call starts from: for a plain ``line``, the logical point, or the whole pixel an arc
        or text ended in.
        """
        start = tuple(int32(value) for value in self._state.current.start(self.mapping))
        if not line or not self._state.plain_line:
            return start
        logical = self._state.current.logical
        return self._path_point(*logical) if logical is not None else (start[0] & ~15, start[1] & ~15)

    def _apply_arc_to(self, call, prepared, result):
        path = BoxFigures(self._state).arc_to_path(call.kwargs)
        if path is None:
            return  # A box narrower than an inside-frame pen: nothing happens.
        self.stroke_from_position(path)

    def _prepare_angle_arc(self, a):
        return circle_box(a["x"], a["y"], a["radius"]) or NATIVE_FAILURE

    def _apply_angle_arc(self, call, prepared, result):
        a = call.kwargs
        path = angle_arc_figure(
            self.mapping, prepared, a["start"], a["sweep"], null_pen=self._state.pen.style == PS_NULL
        )
        self.stroke_from_position(path)

    def _prepare_create_pen(self, a):
        return make_pen(a)

    _apply_create_pen = _store_object

    def _prepare_ext_create_pen(self, a):
        return make_ext_pen(a, self._state.palette, self.max_bitmap_pixels)

    _apply_ext_create_pen = _store_object

    def _prepare_get_stock_object(self, a):
        """Stock brushes are ordinary objects; there is one of each pen and of the default palette."""
        index = a["index"]
        if index in STOCK_BRUSH_COLORS:
            return Brush(logical_color(STOCK_BRUSH_COLORS[index]), BS_SOLID)
        if index == NULL_BRUSH:
            return Brush((0, 0, 0), BS_NULL)
        if index in STOCK_PENS:
            return STOCK_PENS[index]
        if index == DEFAULT_PALETTE:
            if self._default_palette is None:
                self._default_palette = LogicalPalette.default()
            return self._default_palette
        if index == STOCK_COLOR_SPACE:
            return b""  # Selecting it changes nothing.
        if index == DEVICE_DEFAULT_FONT:
            return self._given_fonts.device_default_font
        font = STOCK_FONTS.get(index)
        if font is None:
            raise InvalidOperation(f"Stock object {index}")
        return font

    _apply_get_stock_object = _store_object

    def _prepare_create_brush(self, a):
        return make_brush(a)

    _apply_create_brush = _store_object

    def _prepare_create_color_space(self, a):
        return a["color_space"] if color_space_created(a["color_space"]) else None

    _apply_create_color_space = _store_object

    def _prepare_create_font(self, a):
        return a["font"]

    _apply_create_font = _store_object

    def _prepare_create_pattern_brush(self, a):
        return make_pattern_brush(a, self.max_bitmap_pixels)

    _apply_create_pattern_brush = _store_object

    def _prepare_create_dib_pattern_brush(self, a):
        return make_dib_pattern_brush(a, self._state.palette, self.max_bitmap_pixels)

    _apply_create_dib_pattern_brush = _store_object

    def _prepare_create_region(self, a):
        region = a["region"]
        if isinstance(region, RegionOutline):
            return region.polygons
        if region is None or any(map(too_far, region.rectangles)):
            return None
        hold_memory(RECTANGLE_BYTES * len(region.rectangles))
        return RegionMask.from_rectangles(region.rectangles)

    _apply_create_region = _store_object

    def _apply_select_clip_region(self, call, prepared, result):
        a = call.kwargs
        self._select_region(self._objects[a["region"]] if a["region"] is not None else None)

    def _prepare_ext_select_clip_region(self, a):
        if a["mode"] not in range(1, 6):
            raise InvalidOperation(f"Region mode {a['mode']}")
        if a["region"] is None and a["mode"] != 5:
            raise InvalidOperation("Only RGN_COPY accepts a null region")

    def _apply_ext_select_clip_region(self, call, prepared, result):
        a = call.kwargs
        self._select_region(self._objects[a["region"]] if a["region"] is not None else None, a["mode"])

    def get_clip_box(self) -> tuple[int, int, int, int] | None:
        """GetClipBox: the effective clip's bounding box in logical units, or None when empty.

        Each corner of the device box maps back as DPtoLP maps a pixel; a
        rotating or shearing transform bounds all four. A mirrored layout
        moves an unrotated box's left and right one unit on and orders
        them, but otherwise the box keeps its corners' order, so a
        reflecting transform reports left beyond right.
        """
        box = self._state.clip.box(self._bounds)
        if box is None:
            return None
        self._state.invert_transform()
        left, top, right, bottom = box
        point = self.mapping.device_logical_point
        if self.mapping.rotated:
            corners = [point(x, y) for x in (left, right) for y in (top, bottom)]
            xs, ys = [x for x, _ in corners], [y for _, y in corners]
            left, top, right, bottom = min(xs), min(ys), max(xs), max(ys)
        else:
            (left, top), (right, bottom) = point(left, top), point(right, bottom)
            if self.mapping.rtl:
                left, right = left + 1, right + 1
        if self.mapping.rtl and left > right:
            left, right = right, left
        return left, top, right, bottom

    def _apply_set_meta_region(self, call, prepared, result):
        self._state.clip = self._state.clip.with_meta(self._bounds)

    def _apply_select_object(self, call, prepared, result):
        a = call.kwargs
        obj = self._objects[a["handle"]] if a["handle"] is not None else None
        if isinstance(obj, Pen):
            self._state.pen = obj
        elif isinstance(obj, FontRequest):
            self._state.text_state = replace(self._state.text_state, font=obj)
        elif isinstance(obj, RegionMask | PolygonRegion):
            self._select_region(obj)
        elif obj is None or isinstance(obj, bytes):
            pass  # Selecting a null object fails without changing state, and a colour space does not show.
        else:
            self._state.brush = obj

    def _apply_delete_object(self, call, prepared, result):
        a = call.kwargs
        # What is selected stays so. Windows loses a brush or pen that is deleted before anything was drawn with it,
        # and draws with the one that was used last, or nothing. We differ on purpose.
        if not self.is_null_object(a["handle"]):
            del self._objects[a["handle"]]

    def _apply_move_to(self, call, prepared, result):
        a = call.kwargs
        self._state.move_to(a["x"], a["y"])
        if not self._state.recording_path:
            self._state.dash = (self._state.dash[0], 0)

    def _prepare_line_to(self, a):
        # LineTo fails once its device end point's next 28.4 pixel overflows.
        end = self.mapping.figure_point(a["x"], a["y"])
        if any(not -(2**31) <= value + 16 <= 0x7FFFFFFF for value in end):
            return NATIVE_FAILURE
        return end

    def _apply_line_to(self, call, prepared, result):
        a = call.kwargs
        end = tuple(map(int32, prepared))
        self._stroke_path(DevicePath.polyline((self._start_point(line=True), end)), extend=True)
        self._state.current = CurrentPosition((a["x"], a["y"]), prepared)

    def _apply_polyline(self, call, prepared, result):
        a = call.kwargs
        if not self._fast_polylines((a["points"],)):
            self._stroke_path(DevicePath.polyline(self._mapped_path(a["points"], polyline=True)))

    def _fast_polylines(self, polylines) -> bool:
        """Cosmetic polylines through a unit transform, as GDI's integer fast path draws them.

        The points stay whole device pixels and the stroke is clipped to
        their bounds, one past the far edges unless either far edge is the
        largest 32-bit value (then neither is extended). The 28.4 points
        then wrap, and a segment whose 28.4 span overflows is dropped.
        Returns False when the path does not apply (bounds past 32 bits
        take the general path).
        """
        mapping = self.mapping
        if (
            self._state.recording_path
            or mapping.rotated
            or not mapping.translation_only
            or any(value % 16 for value in mapping.fixed_point(0, 0))
            or not self._painter().realized_pen.cosmetic
        ):
            return False
        lines = [
            PointArray(((x >> 4, y >> 4) for x, y in starmap(mapping.fixed_point, line)), "q")
            for line in polylines
            if line
        ]
        box = union(map(extent, lines))
        if box is None or any(not -(2**31) <= value <= 0x7FFFFFFF for value in box):
            return False
        left, top, right, bottom = box
        if 0x7FFFFFFF not in (right, bottom):
            right, bottom = right + 1, bottom + 1
        bounds = (max(left, 0), max(top, 0), min(right, self.surface.width), min(bottom, self.surface.height))
        painter = RasterPainter(self.surface, replace(self._state, clip=ClipRegion(self._state.clip.within(bounds))))
        painter.stroke_paths(chain.from_iterable(map(self._whole_pixel_lines, lines)))
        self._state.dash = painter.state.dash
        return True

    @staticmethod
    def _whole_pixel_lines(line):
        """The parts of a polyline between the segments whose 28.4 spans overflow."""
        points = PointArray((int32(x * 16), int32(y * 16)) for x, y in line)
        breaks = [
            index
            for index, (start, end) in enumerate(pairwise(points), 1)
            if abs(end[0] - start[0]) > 0x7FFFFFFF or abs(end[1] - start[1]) > 0x7FFFFFFF
        ]
        for first, last in pairwise((0, *breaks, len(points))):
            if last - first > 1:
                yield DevicePath.polyline(points[first:last] if breaks else points)

    def _prepare_poly_bezier(self, a):
        if len(a["points"]) % 3 != 1:
            raise InvalidOperation("PolyBezier needs a start point and three points per cubic")

    def _apply_poly_bezier(self, call, prepared, result):
        self._stroke_path(DevicePath(Curves(self._mapped_path(call.kwargs["points"]))))

    def _prepare_poly_bezier_to(self, a):
        if len(a["points"]) % 3:
            raise InvalidOperation("PolyBezierTo needs three points per cubic")

    def _apply_poly_bezier_to(self, call, prepared, result):
        logical = call.kwargs["points"]
        if logical:
            points = PointArray(chain((self._start_point(),), self._mapped_path(logical, opened=False)))
            self._stroke_path(DevicePath(Curves(points)), extend=True)
            self._state.drawn_to(*logical[-1])

    def _apply_polyline_to(self, call, prepared, result):
        logical = call.kwargs["points"]
        if logical:
            points = PointArray(chain((self._start_point(),), self._mapped_path(logical, opened=False)))
            self._stroke_path(DevicePath.polyline(points), extend=True)
            self._state.drawn_to(*logical[-1])

    def _apply_poly_polyline(self, call, prepared, result):
        if self._fast_polylines([polyline for polyline in call.kwargs["polylines"] if len(polyline) > 1]):
            return
        polylines = (polyline for polyline in call.kwargs["polylines"] if len(polyline) > 1)
        self._stroke_paths(DevicePath.polyline(self._mapped_path(polyline, polyline=True)) for polyline in polylines)

    def _prepare_poly_draw(self, a):
        points, types = a["points"], a["types"]
        if len(types) != len(points):
            raise InvalidOperation("PolyDraw needs one type per point")
        hold_memory(POLY_DRAW_BYTES * len(points))
        figures, figure = [], []
        # These are indexes of points, and None is the current position, which the transform may still move.
        position = start = None
        index = 0
        while index < len(points):
            kind = types[index] & ~1
            if kind == 6:  # PT_MOVETO
                if figure:
                    figures.append((tuple(figure), False))
                figure, start, position = [], index, index
                index += 1
                continue
            if kind == 2:  # PT_LINETO
                figure.append((position, index))
                position = last = index
                index += 1
            elif kind == 4 and index + 2 < len(points) and all(t & ~1 == 4 for t in types[index : index + 3]):
                figure.append((position, index, index + 1, index + 2))
                position = last = index + 2
                index += 3
            elif self._state.recording_path:
                # Inside a path bracket the points before an invalid type stay
                # in the path; the call then fails, leaving the position as it
                # was. Outside one nothing is drawn.
                if figure:
                    figures.append((tuple(figure), False))
                return tuple(figures), True
            else:
                raise InvalidOperation("Invalid PolyDraw point type")
            if types[last] & 1:  # PT_CLOSEFIGURE
                figure.append((position, start))
                figures.append((tuple(figure), True))
                figure, position = [], start
        if figure:
            figures.append((tuple(figure), False))
        return tuple(figures), False

    def _poly_draw_places(self, points, types) -> PointArray:
        """The mapped points. Those of lines, or of curves, that follow each other are converted together."""

        def runs():
            start = 0
            for index, kind in enumerate(types):
                if kind & 1 or kind == 6 or types[index + 1 : index + 2] not in (bytes((kind,)), bytes((kind | 1,))):
                    yield self._mapped_path(points[start : index + 1], opened=False)
                    start = index + 1

        return PointArray(chain.from_iterable(runs()))

    def _apply_poly_draw(self, call, prepared, result):
        figures, failed = prepared
        started = self._start_point()
        # Points before the first PT_MOVETO go on from the current position, and from its last line.
        extend = call.kwargs["types"][:1] != b"\x06"
        places = self._poly_draw_places(call.kwargs["points"], call.kwargs["types"])

        def mapped(commands):
            return tuple(
                tuple(started if point is None else places[point] for point in command) for command in commands
            )

        self._stroke_paths((DevicePath(mapped(commands), closed=closed) for commands, closed in figures), extend=extend)
        if not failed and call.kwargs["points"]:
            self._state.poly_drawn(call.kwargs["points"], call.kwargs["types"])

    def _apply_polygon(self, call, prepared, result):
        name = call.name
        a = call.kwargs
        polygons = (a["points"],) if name == "polygon" else a["polygons"]
        # Polygon and PolyPolygon reject contours with fewer than two points.
        # PolyPolygon validates the entire contour list before painting.
        # Dropping short contours would incorrectly draw the valid ones.
        if any(len(points) < 2 for points in polygons):
            return
        hold_memory(POLYGON_BYTES * len(polygons))
        paths = tuple(self._mapped_path(points, many=len(polygons) > MANY_FIGURES) for points in polygons)
        self._paint_polygons(made(partial(DevicePath.polyline, closed=True), paths))

    _apply_poly_polygon = _apply_polygon

    def _apply_set_pixel(self, call, prepared, result):
        a = call.kwargs
        self._pixel(*self._point(a["x"], a["y"]), logical_color(a["color"]))

    def _apply_transfer(self, call, prepared, result):
        prepared.draw(self._painter())

    def _prepare_gradient_fill(self, a):
        size = {0: 2, 1: 2, 2: 3}.get(a["mode"])
        if size is None:
            raise InvalidOperation(f"Gradient mode {a['mode']}")
        hold_memory(VERTEX_BYTES * len(a["vertices"]))
        for mesh in a["meshes"]:
            if len(mesh) != size or not all(0 <= index < len(a["vertices"]) for index in mesh):
                raise InvalidOperation("Gradient mesh index out of range")

    def _apply_gradient_fill(self, call, prepared, result):
        a = call.kwargs
        painter = self._painter()
        vertices, meshes = list(a["vertices"]), a["meshes"]
        if a["mode"] != 2 and self.mapping.rotated:
            # A rotated rectangle is shaded as two triangles that meet along
            # the corners it does not name, coloured as the edges they lie on.
            triangles = []
            for first, second in meshes:
                (x0, y0, *start), (x1, y1, *end) = vertices[first], vertices[second]
                corners = ((x1, y0), (x0, y1)), (start, end) if a["mode"] == 1 else (end, start)
                shared = len(vertices), len(vertices) + 1
                vertices += [(*point, *colour) for point, colour in zip(*corners, strict=True)]
                triangles += [(first, *shared), (second, *shared)]
            meshes = triangles
        elif a["mode"] != 2:
            corners = [(*self._point(x, y), red, green, blue) for x, y, red, green, blue, _ in vertices]
            for first, second in meshes:
                painter.gradient_rectangle((corners[first], corners[second]), vertical=a["mode"] == 1)
            return
        vertices = tuple((*self._point(x, y), red, green, blue) for x, y, red, green, blue, _ in vertices)
        clip = list(self._state.clip.within(self._bounds).rectangles())
        if clip:
            lefts, tops, rights, bottoms = zip(*clip, strict=True)
            bounds = min(lefts), min(tops), max(rights), max(bottoms)
            for corners in mesh_triangles(vertices, meshes, bounds):
                painter.gradient_triangle(corners)

    def _apply_flood_fill(self, call, prepared, result):
        a = call.kwargs
        self._flood_fill(
            self._point(a["x"], a["y"]), self._state.palette.colorref(logical_color(a["color"])), a.get("mode", 0)
        )

    def _prepare_ext_flood_fill(self, a):
        if a["mode"] not in (FLOODFILLBORDER, FLOODFILLSURFACE):
            return NATIVE_FAILURE

    _apply_ext_flood_fill = _apply_flood_fill

    def _capture_saved_state(self):
        self._state.use_pen()
        saved = self._state.snapshot()
        self._state.saved_clips = self.clip_bytes
        self._geometry_budget.keep(self._state.saved_clips, len(self._saved))
        return saved

    def _restore_saved_state(self, state):
        self._state = state

    def _apply_save_dc(self, call, prepared, result):
        pass  # The execution base commits the snapshot and stack together.

    _apply_restore_dc = _apply_save_dc

    def _apply_intersect_clip_rect(self, call, prepared, result):
        shape = self._state.clip_shape(call.name, **call.kwargs)
        if shape is not None:  # Or the call fails.
            mode = RGN_AND if call.name == "intersect_clip_rect" else RGN_DIFF
            self._state.clip = self._state.clip.combine(shape, mode, self._bounds)

    _apply_exclude_clip_rect = _apply_intersect_clip_rect

    def _apply_offset_clip_region(self, call, prepared, result):
        displacement = self.mapping.clip_displacement(**call.kwargs)
        self._state.clip = self._state.clip.offset(*displacement, self._bounds)

    def _region_brush(self, handle):
        """The brush a region fill uses: a pen fills with its own colour or brush."""
        brush = self._objects[handle]
        if isinstance(brush, Pen):
            return brush.brush or Brush(brush.color, BS_NULL if brush.style == PS_NULL else BS_SOLID)
        return brush

    def _apply_fill_region(self, call, prepared, result):
        name = call.name
        a = call.kwargs
        painter = self._painter()
        region = self._objects[a["region"]]
        if region is None:
            return
        region = region.whole()
        frame = (a["width"], a["height"]) if name == "frame_region" else None
        charge_painting(region.work)
        # Using the extents settles them, so they come before the rest of the mapping.
        used = self.mapping.extents, *astuple(self.mapping)
        known = region, frame, self._state.miter_limit, self._bounds, *used
        drawn = recall(known, lambda: self._drawn_region(region, frame), lambda drawn: region.work + drawn.work)
        brush = self._region_brush(a["brush"]) if "brush" in a else self._state.brush
        # A few bytes can draw a large region again, so what each of its runs takes counts.
        height = self.surface.height
        runs = (
            (y, left, right)
            for left, top, right, bottom in drawn.rectangles()
            for y in range(max(0, top), min(height, bottom))
        )
        if name == "invert_region":
            painter.spans(runs, (0, 0, 0), operation=R2_NOT)
        else:
            painter.brush_spans(runs, brush)

    def _drawn_region(self, region: RegionMask, frame: tuple[int, int] | None) -> RegionMask:
        """The pixels of a region, or of its frame of this size, as calls that draw it map them. Empty if GDI fails."""

        def wrapped(point):
            return tuple(map(int32, self.mapping.figure_point(*point)))  # GDI keeps 28.4 positions in 32 bits.

        def outlines():
            return tuple(list(map(wrapped, loop)) for loop in region_outlines(region.rectangles()))

        # An unmapped region is drawn as it is. Any other's outline is transformed and filled as a polygon,
        # which is only found where it differs from the region's own rectangles.
        left, top, right, bottom = region.bounds
        ends = self.mapping.fixed_point(left, top), self.mapping.fixed_point(right, bottom)
        unmapped = self.mapping.linear_scale == (1, 1) and self.mapping.fixed_point(0, 0) == (0, 0)
        far = not unmapped and any(int32(x) != x for x, _ in ends)
        if self.mapping.rotated or far or not unmapped and too_tall((ends, ends)):
            contours = outlines()
            if too_tall(contours):
                return RegionMask()
            if self.mapping.rotated or far:
                drawn = PolygonRegion(contours).clipped(self._bounds)
                return self._rotated_frame(contours, drawn, *map(abs, frame)) if frame else drawn
        if frame:
            corners = tuple(self.mapping.figure_point(x, y) for x, y in ((left, top), (right, bottom)))
            painter = self._frame_painter(*map(abs, frame))
            if painter is None or not painter.strokes((DevicePath.polyline(corners),)):
                return RegionMask()
            footprint = frame_footprint(*frame, *self.mapping.linear_scale)
            return region.frame(*footprint, point=self.mapping.region_point)
        return region.transformed(self.mapping.region_point)

    def _rotated_frame(self, contours, mask, width, height) -> RegionMask:
        """FrameRgn as native GDI draws it: the region's widened outline within the region.

        Its winding fill is intersected with the region.
        """
        painter = self._frame_painter(width, height)
        figures = tuple(DevicePath.polyline(contour + contour[:1], closed=True) for contour in contours)
        if painter is None or not painter.strokes(figures):
            return RegionMask()
        outlines = tuple(painter.widened_outlines(figures))
        return PolygonRegion(outlines, WINDING).clipped(self._bounds).intersection(mask)

    def _frame_painter(self, width, height) -> RasterPainter | None:
        """What widens a region's outline to its frame, which fails where a stroke does. None for an empty size."""
        found = frame_pen(self.mapping, width, height)
        if found is None:
            return None
        width, mapping = found
        pen = Pen((0, 0, 0), width, PS_SOLID, geometric=True, cap=0, join=2)
        painter = RasterPainter(self.surface, replace(self._state, pen=pen, mapping=mapping))
        return painter if painter.widens() else None

    _apply_paint_region = _apply_fill_region
    _apply_invert_region = _apply_fill_region
    _apply_frame_region = _apply_fill_region

    def _apply_rectangle(self, call, prepared, result):
        """Rectangle, and the calls that draw in a box as it does: ellipses, arcs, chords, pies and rounded boxes."""
        painter = self._painter()
        figure = BoxFigures(self._state).figure(call.name, call.kwargs, painter.realized_pen)
        if figure is None:
            return
        name, box, path, plain = figure.name, figure.box, figure.path, figure.plain
        recording = self._state.recording_path
        if name == "rectangle" and not self.mapping.rotated and not recording and self._draw_wrapped(painter, box):
            return
        if recording:
            # A path keeps the box an inside-frame pen would fill.
            self._record_figure(path if name == "arc" else replace(path, closed=True))
        elif _overflows((path,)):
            return
        elif figure.covered:
            painter.pen_spans(painter.contour_spans((path.vertices,)))
        elif name == "rectangle" and self._draws_hairline(box, painter.realized_pen):
            painter.hairline_rectangle(*box.pixels)
        elif name == "arc":
            painter.stroke_path(path)
        else:
            brush = self._state.brush
            # Rectangle's block-fill realization simplifies ROPs
            # independent of the pattern before applying hatch
            # transparency. Region/path fills retain the hatch mask.
            if plain and brush.style == BS_HATCHED and self._state.rop2 in (R2_BLACK, R2_NOT, R2_NOP, R2_WHITE):
                brush = replace(brush, style=0)
            # CreatePen frames are mitred; geometric pens keep their own joins.
            miter = plain and not self._state.pen.geometric
            painter.paint_polygons((path,), miter=miter, reserve_outline=plain, brush=brush)

    def _draw_wrapped(self, painter, box) -> bool:
        """Draw a rectangle whose 28.4 box overflows, and whether it did.

        The outline runs through the 32-bit 28.4 box, which wraps: when that
        overflows or turns the box over, only the interior inside the outline
        is filled, and nothing with a wide pen or on a scaled page of
        GM_COMPATIBLE; when it merely wraps, the outline is drawn where it
        wrapped to.
        """
        left, top, right, bottom = box.pixels
        exact = box.advanced or tuple(value * 16 for value in (left, top, right - 1, bottom - 1))
        edges = tuple(int32(value) for value in exact)
        overflows = edges[2] - edges[0] > 0x7FFFFFFF or edges[3] - edges[1] > 0x7FFFFFFF
        turned = overflows or edges[0] > edges[2] or edges[1] > edges[3]
        if not turned and exact == edges:
            return False
        if turned and not (painter.realized_pen.cosmetic and (box.advanced or self.mapping.translation_only)):
            return True
        outline = int(self._state.pen.style != PS_NULL)
        if self._state.brush.style != BS_NULL and right - left > 1 + outline and bottom - top > 1 + outline:
            interior = ((left + outline) * 16, (top + outline) * 16, (right - 1) * 16, (bottom - 1) * 16)
            no_pen = replace(self._state, pen=replace(self._state.pen, style=PS_NULL))
            RasterPainter(self.surface, no_pen).paint_polygons(
                (DevicePath.polyline(box_corners(interior), closed=True),), brush=self._state.brush
            )
        if not turned:
            painter.stroke_path(DevicePath.polyline(box_corners(edges), closed=True))
        return True

    def _draws_hairline(self, box, pen) -> bool:
        """Whether a rectangle has a plain solid hairline for its outline."""
        state = self._state
        return (
            box.corners is None
            and pen.cosmetic
            and state.pen.style == PS_SOLID
            and not state.pen.styled
            and state.rop2 == R2_COPYPEN
            and state.brush.style in (BS_NULL, BS_SOLID)
            and box.right - box.left > 1
            and box.bottom - box.top > 1
        )

    _apply_ellipse = _apply_rectangle
    _apply_arc = _apply_rectangle
    _apply_chord = _apply_rectangle
    _apply_pie = _apply_rectangle
    _apply_round_rect = _apply_rectangle

    def _transfer_preparation(self):
        return TransferPreparation(
            surface=self.surface,
            mapping=self.mapping,
            palette=self._state.palette,
            clip=self._state.clip,
            stretch_mode=self._state.stretch_mode,
            color_adjustment=self._state.color_adjustment,
            text_color=self._state.text_color,
            background_color=self._state.background_color,
            max_bitmap_pixels=self.max_bitmap_pixels,
        )

    def _painter(self):
        return RasterPainter(self.surface, self._state)

    def _flood_fill(self, seed, color, mode):
        self._painter().flood_fill(seed, color, mode)

    def _text_preparation(self):
        from .text_preparation import TextPreparation

        return TextPreparation(self._text_state(), self.fonts, self.max_bitmap_pixels, self._font_xform)

    def _text_state(self) -> DrawingState:
        """The DC as text finds it, which is laid out before the call uses the transform."""
        state = replace(self._state)
        state.use_transform("text_out")
        return state

    def prepare_text(
        self, args: dict[str, Any], *, cutting: bool = True
    ) -> tuple[TextLayout, tuple[int, int, int, int] | None]:
        """See ``TextPreparation.prepare``; not ``cutting`` is for the places of the glyphs only."""
        return replace(self._text_preparation(), cutting=cutting).prepare(args)

    def language_pack_draws(self, args: dict[str, Any]) -> bool:
        return self._text_preparation().language_pack_draws(args)

    def measure_text(
        self, args: dict[str, Any], *, spaced: bool = False
    ) -> tuple[
        str,
        tuple[int, ...],
        tuple[int, int, int, int] | None,
        tuple[float | Fraction, float | Fraction] | None,
        tuple[int, int] | None,
    ]:
        """What a recording DC derives from text output; see ``TextPreparation.measure``."""
        return self._text_preparation().measure(args, spaced=spaced)

    def _apply_set_font_xform(self, call, prepared, result):
        # A DC field, not saved by SaveDC: playback sets and clears it per record.
        a = call.kwargs
        self._font_xform = None if a["x_scale"] is None else (float32(a["x_scale"]), float32(a["y_scale"]))

    def _draw_text(self, layout, rectangle, options):
        from .text_preparation import TurnedRectangle

        if isinstance(rectangle, TurnedRectangle) and options & (ETO_OPAQUE | ETO_CLIPPED):
            # The parallelogram is filled by winding, or becomes a region that
            # clips the run and its opaque box for the call.
            spans = list(self._painter().contour_spans((rectangle.corners,), fill_mode=WINDING))
            clip = self._state.clip
            if options & ETO_CLIPPED:
                region = RegionMask.from_runs(spans)
                self._state.clip = clip.combine(region, RGN_AND, self._bounds)
                options &= ~ETO_CLIPPED
            elif options & ETO_OPAQUE:
                self._painter().spans(spans, self._state.background_color, operation=R2_COPYPEN)
                options &= ~ETO_OPAQUE
            try:
                self._draw_text(layout, tuple(rectangle), options)
            finally:
                self._state.clip = clip
            return
        painter = self._painter()
        painter.text(layout, rectangle, options)
        self._state.text_ended(layout.position, layout.fixed_position)
        painter.decorations(layout, rectangle, options)

    def _pixel(self, x, y, color, *, operation=None):
        self._painter().pixel(x, y, color, operation=operation)

    def _stroke_path(self, path, *, miter=False, extend=False):
        self._stroke_paths((path,), miter=miter, extend=extend)

    def _stroke_paths(self, paths, *, miter=False, extend=False):
        """Stroke, or while recording a path add ``paths`` as figures.

        ``extend`` continues the open figure that ends where the first one
        starts, as LineTo and the other current-position calls do.
        """
        if self._state.recording_path:
            for path in paths:
                self._record_figure(path, extend=extend)
                extend = False
            return
        if extend:
            paths = tuple(paths)
            extend = not _overflows(paths[:1])
        self._painter().stroke_paths((path for path in paths if not _overflows((path,))), miter=miter, extend=extend)

    def _record_figure(self, path, *, extend=False):
        self._state.use_pen()
        self._state.path = self._state.path.added(path.commands, path.closed, extend=extend)

    def _paint_polygons(self, paths, *, miter=False, reserve_outline=False, brush=None):
        if self._state.recording_path:
            for path in paths:
                self._record_figure(replace(path, closed=True))
            return
        if _overflows(paths):
            return
        self._painter().paint_polygons(paths, miter=miter, reserve_outline=reserve_outline, brush=brush)

    def _apply_begin_path(self, call, prepared, result):
        self._state.path, self._state.recording_path = RecordedPath(), True

    def _apply_end_path(self, call, prepared, result):
        self._state.recording_path = False

    def _apply_abort_path(self, call, prepared, result):
        self._state.path, self._state.recording_path = None, False

    def _apply_close_figure(self, call, prepared, result):
        if self._state.recording_path:
            self._state.path = self._state.path.with_closed_figure()

    def _completed_path(self):
        """Path operations fail natively, drawing nothing, without a completed path."""
        return not self._state.recording_path and self._state.path is not None

    def _apply_fill_path(self, call, prepared, result):
        if not self._completed_path():
            return
        figures = self._state.path_figures(close=True)
        self._state.path = None
        unpenned = replace(self._state, pen=Pen((0, 0, 0), 0, PS_NULL))
        RasterPainter(self.surface, unpenned).paint_polygons(figures)

    def _apply_stroke_path(self, call, prepared, result):
        if not self._completed_path():
            return
        figures = self._state.path_figures(close=False)
        self._state.path = None
        painter = self._painter()
        if painter.strokes(figures):
            painter.stroke_paths(figures)

    def _apply_stroke_and_fill_path(self, call, prepared, result):
        if not self._completed_path():
            return
        figures = self._state.path_figures(close=True)
        self._state.path = None
        self._painter().paint_polygons(figures)

    def _apply_flatten_path(self, call, prepared, result):
        if not self._completed_path():
            return
        figures = []
        for commands, closed in self._state.path:
            flat = DevicePath(commands).flattened()
            figures.append((flat.commands, closed))
        self._state.path = RecordedPath(figures)

    def _apply_widen_path(self, call, prepared, result):
        # A cosmetic ExtCreatePen pen fails, keeping the path. CreatePen
        # styles are ignored: a styled pen widens as the solid pen does.
        if not self._completed_path() or self._state.pen.cosmetic:
            return
        painter = self._painter()
        if not painter.widens():
            return
        # Each figure, flattened, becomes the closed outlines its pen strokes.
        figures = self._state.path_figures(close=False)
        # Each line has at least the corners of a rectangle.
        hold_memory(4 * WIDENED_POINT_BYTES * sum(len(figure.commands) for figure in figures))
        outlines, points = [], 0
        for outline in painter.widened_outlines(figures):
            points += len(outline)
            hold_memory(WIDENED_POINT_BYTES * points)
            outlines.append(outline)
        charge_geometry_points(points)
        self._state.path = RecordedPath(
            (DevicePath.polyline(outline, closed=True).commands, True) for outline in outlines if outline
        )

    def _prepare_select_clip_path(self, a):
        if a["mode"] not in range(1, 6):
            raise InvalidOperation(f"Region mode {a['mode']}")

    def _apply_select_clip_path(self, call, prepared, result):
        if not self._completed_path():
            return
        figures = self._state.path_figures(close=True)
        self._state.path = None
        if not figures:
            return  # A path without figures makes no region; the clip is kept.
        contours = tuple(figure.flattened().vertices for figure in figures)
        region = outline_region(contours, self._state.polygon_fill_mode)
        if region is not None:  # Or the call fails.
            self._state.clip = self._state.clip.combine(region, call.kwargs["mode"], self._bounds)
