"""GDI rasterization into a Pillow RGB image."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from fractions import Fraction

from .bitmap import DEFAULT_MAX_BITMAP_PIXELS, RejectedBitmap, encode_dib24, read_dib
from .bitmap16 import read_bitmap16
from .blit import EdgeStretchAxis, StretchAxis
from .clip import RegionMask, region_outlines
from .color_adjustment import ColorAdjustment
from .constants import (
    ALTERNATE,
    BLACKONWHITE,
    BS_HATCHED,
    BS_NULL,
    BS_PATTERN,
    BS_SOLID,
    COLORONCOLOR,
    ETO_CLIPPED,
    ETO_OPAQUE,
    FLOODFILLBORDER,
    FLOODFILLSURFACE,
    GM_ADVANCED,
    GM_COMPATIBLE,
    HALFTONE,
    MM_ANISOTROPIC,
    MM_TEXT,
    PS_ALTERNATE,
    PS_INSIDEFRAME,
    PS_NULL,
    PS_SOLID,
    PS_USERSTYLE,
    R2_BLACK,
    R2_COPYPEN,
    R2_NOP,
    R2_NOT,
    R2_WHITE,
    WHITEONBLACK,
    WINDING,
)
from .ellipse import (
    advanced_arc,
    advanced_ellipse_cubics,
    arc_figure,
    box_corners,
    corner_ellipse_cubics,
    ellipse_cubics,
    inside_frame_bounds,
    null_pen_corners,
    round_rect_figure,
)
from .execution import CREATED_KINDS, ExecutionContext
from .gdi import Call, Handle, InvalidOperation, UnsupportedOperation
from .gdi_math import angle_arc
from .geometry import (
    DEFAULT_MAX_GEOMETRY_POINTS,
    DevicePath,
    GeometryBudget,
    Polygon,
    charge_geometry_points,
    charge_painting,
    coverage_spans,
)
from .gradient import mesh_triangles
from .halftone_alpha import HalftoneBlend, alpha_blend, constant_blend, unpremultiplied
from .limits import BITMAP_WORK_FACTOR, CLIP_MARGIN, DEFAULT_LIMITS, DEFAULT_MAX_PAINTED_PIXELS
from .mapping import IDENTITY_TRANSFORM, Mapping, _int32, _round_half_away
from .numeric import float32
from .objects import FontRequest
from .paint import pattern_rop2
from .palette import DEFAULT_COLORS, LogicalPalette, PaletteIndex
from .raster_paint import RasterPainter
from .raster_state import Brush as Brush
from .raster_state import DrawingState
from .raster_state import Pen as Pen
from .raster_state import SavedDC as SavedDC
from .raster_state import TextState as TextState
from .stroke import frame_footprint, wrapped_frame
from .surface import Surface
from .text import STOCK_FONTS, FontCollection
from .text_preparation import TextPreparation, TurnedRectangle
from .transfer import SourceTransfer as SourceTransfer
from .transfer import TransferAction as TransferAction
from .transfer import TransferPreparation, accepts_dib
from .world import in_range as in_world_range
from .world import modified as modified_world


def rgb(colorref: int) -> tuple[int, int, int]:
    return colorref & 255, (colorref >> 8) & 255, (colorref >> 16) & 255


# Geometric predefined styles, in multiples of the pen width.
GEOMETRIC_DASHES = {1: (3, 1), 2: (1, 1), 3: (3, 1, 1, 1), 4: (3, 1, 1, 1, 1, 1)}
BS_DIBPATTERN, BS_DIBPATTERNPT = 5, 6


DIBINDEX = 0x10FF0000


def logical_color(colorref):
    # PALETTEINDEX is a flag, not an exclusive high-byte value. Other high
    # bits do not cancel it, including sign-extended colours in legacy files.
    if colorref & 0x01000000:
        return PaletteIndex(colorref & 65535)
    # Without it, the DIBINDEX bits name an entry of the target DIB's colour
    # table, whatever else the high byte holds. The 32-bit reference DIB has
    # none, and the logical palette plays no part: the colour is black.
    if colorref & DIBINDEX == DIBINDEX:
        return (0, 0, 0)
    return rgb(colorref)


# Escapes, printer operations and embedded metadata alike, have no effect on
# the native RGB memory device: GDI fails the ones it does not support.


SRCCOPY = 0x00CC0020


@dataclass(frozen=True)
class ParallelogramTransfer:
    """A source rectangle bound for a 28.4 parallelogram, with an optional mask test."""

    source: object
    corners: tuple
    rectangle: tuple[int, int, int, int]
    sample: object = None
    # Set for transfers made under a rotating transform, rather than PlgBlt.
    rop: int | None = None
    background_rop: int | None = None
    # ``blend(sample, destination, x, y)`` replaces the ROP for AlphaBlend and
    # TransparentBlt; ``x, y`` locate the sample and None leaves the pixel.
    blend: object = None


# A preparation for a call that fails natively without effect.
NATIVE_FAILURE = object()


# A region's coordinates are 27-bit, and GDI stores one made from a path in
# less than 2 GB: 24 bytes a row for a single convex outline, at least 32 for others.
REGION_LIMIT = 1 << 27


def _too_tall(contours) -> bool:
    """Whether GDI fails to make a region of 28.4 ``contours``, each taken to be convex."""
    ys = [y for contour in contours for _, y in contour]
    rows = (max(ys) - min(ys) + 15) >> 4 if ys else 0
    return rows * (24 if len(contours) == 1 else 32) >= 2**31 - 32


def div255(value: int) -> int:
    """GDI's rounded division by 255."""
    return (value + 128 + ((value + 128) >> 8)) >> 8


def alpha_pixel(source, destination, source_alpha, constant):
    """AlphaBlend's source-over of one RGB pixel onto a 32-bit destination.

    This is the arithmetic of GDI's blend loops. A constant alone mixes
    each channel with one rounding. With per-pixel alpha a transparent
    sample leaves the destination, and an opaque one is copied or, under a
    partial constant, mixed with one rounding. Other samples are scaled by
    the constant, the destination by the remaining alpha, and the two are
    summed as packed BGR words, so a channel past 255 carries into the next.
    """
    if source_alpha is None:
        return tuple(div255(s * constant + d * (255 - constant)) for s, d in zip(source, destination, strict=True))
    if not source_alpha:
        return destination
    if source_alpha == 255:
        if constant == 255:
            return source
        return tuple(div255(s * constant + d * (255 - constant)) for s, d in zip(source, destination, strict=True))
    if constant != 255:
        source = tuple(div255(s * constant) for s in source)
        source_alpha = div255(source_alpha * constant)
    remaining = 255 - source_alpha
    total = sum(
        (s + div255(d * remaining)) << shift for s, d, shift in zip(source, destination, (16, 8, 0), strict=True)
    )
    return total >> 16 & 255, total >> 8 & 255, total & 255


@dataclass(frozen=True)
class ShapeBox:
    """The device box that a rectangle, an ellipse or an arc is drawn in, its pixel edges exclusive at the far side."""

    left: int
    top: int
    right: int
    bottom: int
    # Under GM_ADVANCED, the 28.4 bounds; and the box from its logical upper-left
    # corner to its lower-right one: curves are built in world orientation, and a
    # mirroring transform reverses the edges rather than the construction.
    advanced: tuple[int, int, int, int] | None = None
    oriented: tuple[int, int, int, int] | None = None
    # The parallelogram a rotating transform makes of it.
    corners: tuple | None = None
    # Whether wrapping 28.4 values turned the box over.
    backward: bool = False

    @property
    def pixels(self) -> tuple[int, int, int, int]:
        return self.left, self.top, self.right, self.bottom


@dataclass(frozen=True)
class MaskedPattern:
    """A source-less MaskBlt's arguments, mask and background ROP."""

    arguments: dict
    mask: object
    background: int


class _PaddedSource:
    """Source samples that are black outside the bitmap, as a clipped read leaves them."""

    def __init__(self, source):
        self.source, self.width, self.height = source, source.width, source.height

    def pixel(self, x, y):
        if 0 <= x < self.width and 0 <= y < self.height:
            return self.source.pixel(x, y)
        return (0, 0, 0)


def _oriented(corners, rectangle):
    """A source rectangle with positive extents and the corners rebound to match.

    A negative extent mirrors the source onto the parallelogram; an empty one
    transfers nothing (None).
    """
    (x, y, width, height), (p0, p1, p2) = rectangle, corners
    if not width or not height:
        return None
    if width < 0:
        x, width = x + width, -width
        p0, p1, p2 = p1, p0, (p2[0] + p1[0] - p0[0], p2[1] + p1[1] - p0[1])
    if height < 0:
        y, height = y + height, -height
        p0, p1, p2 = p2, (p1[0] + p2[0] - p0[0], p1[1] + p2[1] - p0[1]), p0
    return (p0, p1, p2), (x, y, width, height)


def ext_pen_created(a) -> bool:
    """Whether ExtCreatePen makes a pen of these arguments; otherwise it returns NULL.

    It needs known style bits, a user style exactly when one is given, and a
    brush it can hold: a cosmetic pen a solid one (or none) and no inside
    frame; a geometric pen no alternate style, and a positive width unless
    solid. Whether a DIB pattern's bitmap makes a brush is decided apart.
    """
    style, entries = a["style"], tuple(a["entries"])
    kind, line_style = style & 0x000F0000, style & 0x0F
    cap, join = (style >> 8) & 0x0F, (style >> 12) & 0x0F
    if style & ~0x000FFF0F or kind not in (0, 0x00010000) or cap > 2 or join > 2 or line_style > PS_ALTERNATE:
        return False
    if (line_style == PS_USERSTYLE) != bool(entries) or len(entries) > 16:
        return False
    if entries:
        # Cosmetic entries are 1 to 0x3fff and sum below 0x4000; geometric
        # ones may be zero, but not all of them.
        least, total = (0 if kind else 1), _int32(sum(entries))
        if min(entries) < least or total <= 0 or not kind and total >= 0x4000:
            return False
    brush_style = a["brush_style"]
    if brush_style not in (BS_SOLID, BS_NULL, BS_HATCHED, BS_DIBPATTERN, BS_DIBPATTERNPT):
        return False  # Bitmap brushes need a handle a metafile cannot carry.
    if brush_style in (BS_DIBPATTERN, BS_DIBPATTERNPT) and a["bitmap"] is None:
        return False
    if not kind:
        return brush_style in (BS_SOLID, BS_NULL) and line_style != PS_INSIDEFRAME
    return line_style != PS_ALTERNATE and (a["width"] > 0 or line_style == PS_SOLID)


def brush_created(a) -> bool:
    """Whether CreateBrushIndirect makes a brush of these arguments; otherwise it returns NULL.

    Bitmap brushes need a bitmap handle a LOGBRUSH cannot carry here, other
    styles are unknown, and GDI has twelve hatches: creation fails.
    """
    return a["style"] in (BS_SOLID, BS_NULL) or a["style"] == BS_HATCHED and a["hatch"] in range(12)


def text_path_figures(layout, rectangle, options, *, outlines=True):
    """The figures text adds to an open path, in 28.4 device units, in GDI's order.

    The ETO_OPAQUE rectangle comes first, then in OPAQUE background mode the
    run's background, each closed from its top-left corner clockwise; a
    turned rectangle is its parallelogram, from its lower-left corner. Unless
    ``outlines`` is false, as on a recording DC, each glyph follows from its
    pixel origin: an outline font's closed contours, a vector font's open
    strokes; then the underline and strikeout. None where the call fails:
    clipped text, and a raster font's glyphs, which have no outlines.
    Nothing is painted.
    """

    def polygon(points):
        return DevicePath.polyline([(int(16 * x), int(16 * y)) for x, y in points], closed=True)

    if options & ETO_CLIPPED:
        return None
    figures = []
    if options & ETO_OPAQUE and isinstance(rectangle, TurnedRectangle):
        figures.append(DevicePath.polyline(rectangle.corners, closed=True))
    elif options & ETO_OPAQUE and rectangle is not None:
        left, top, right, bottom = rectangle
        figures.append(polygon(((left, top), (right, top), (right, bottom), (left, bottom))))
    if layout.background is not None:
        figures.append(polygon(layout.background))
    if not outlines:
        return figures
    placed = set()
    for left, top, glyph in layout.glyphs:
        x, y = 16 * (left - glyph.bearing[0]), 16 * (top - glyph.bearing[1])
        if (x, y, id(glyph)) in placed:
            continue  # The copies of a glyph drawn in one place are one.
        placed.add((x, y, id(glyph)))
        if glyph.path_source is not None:
            for (sx, sy), commands, closed in glyph.path_source.path_figures(glyph.index):
                moved = tuple(tuple((px + x, py + y) for px, py in command) for command in commands)
                figures.append(DevicePath(moved or (((sx + x, sy + y),) * 2,), closed=closed))
        elif glyph.pixels.strip(b"\0") or glyph.outline:
            return None  # A glyph without outlines fails the call.
    figures += [polygon(contour) for contour in layout.decorations]
    return figures


def _overflows(paths) -> bool:
    """Whether the paths' 28.4 extent overflows 32 bits; native drawing then fails."""
    points = [point for path in paths for command in path.commands for point in command]
    if not points:
        return False
    xs, ys = [x for x, _ in points], [y for _, y in points]
    return max(xs) - min(xs) > 0x7FFFFFFF or max(ys) - min(ys) > 0x7FFFFFFF


# Device space as a mapping, for figures built after the page transform.
DEVICE_MAPPING = Mapping()
ARC_FIELDS = ("left", "top", "right", "bottom", "start_x", "start_y", "end_x", "end_y")


# Drawing calls that invalidate the DC's cached device position (see
# DrawingState.device_position).
POSITION_INVALIDATING_CALLS = frozenset(
    (
        "arc",
        "chord",
        "pie",
        "ellipse",
        "rectangle",
        "round_rect",
        "polygon",
        "poly_polygon",
        "polyline",
        "poly_polyline",
        "poly_bezier",
        "set_pixel",
        "text_out",
        "ext_text_out",
        "pat_blt",
        "fill_path",
        "stroke_path",
        "stroke_and_fill_path",
    )
)


class RasterContext(ExecutionContext[DrawingState]):
    """Draw the currently supported GDI calls into an RGB Pillow image.

    Unsupported modes and primitives raise rather than silently draw an
    approximate image. Playback with ``strict=True`` exposes that boundary.
    """

    def __init__(
        self,
        width: int,
        height: int,
        *,
        background=(255, 255, 255),
        max_bitmap_pixels: int = DEFAULT_MAX_BITMAP_PIXELS,
        max_geometry_points: int = DEFAULT_MAX_GEOMETRY_POINTS,
        max_painted_pixels: int = DEFAULT_MAX_PAINTED_PIXELS,
        max_objects: int = DEFAULT_LIMITS.max_objects,
        max_saved_states: int = DEFAULT_LIMITS.max_saved_states,
        trace_calls: bool = True,
        fonts: FontCollection | None = None,
        geometry: GeometryBudget | None = None,
        surface: Surface | None = None,
    ):
        """``surface`` is a canvas to draw on that exists already, of this size, in place of one in ``background``."""
        super().__init__(max_objects=max_objects, max_saved_states=max_saved_states, trace_calls=trace_calls)
        if max_bitmap_pixels < 0:
            raise ValueError("Bitmap pixel limit must be nonnegative")
        # Contexts of one picture can share an allowance, which then replaces the limits given here.
        self._geometry_budget = geometry or GeometryBudget(
            max_geometry_points, BITMAP_WORK_FACTOR * max_bitmap_pixels, max_painted_pixels
        )
        self.surface = surface if surface is not None else Surface(width, height, background)
        self.max_bitmap_pixels = max_bitmap_pixels
        self.fonts = fonts if fonts is not None else FontCollection()
        self._objects: dict[Handle, Pen | Brush | FontRequest | RegionMask | LogicalPalette | None] = {}
        self._state = DrawingState(
            Mapping(window_extent=(width, height), viewport_extent=(width, height), surface_width=width)
        )
        # The DC starts with the stock default palette selected.
        self._default_palette: LogicalPalette | None = self._state.palette
        self._font_xform = None

    @property
    def geometry(self) -> GeometryBudget:
        """What drawing may still cost, for work that a caller does on behalf of this context."""
        return self._geometry_budget

    @property
    def image(self):
        """The live canvas owned by ``surface``."""
        return self.surface.image

    @property
    def mapping(self):
        return self._state.mapping

    @mapping.setter
    def mapping(self, value):
        self._state.mapping = value

    def _point(self, x: int, y: int) -> tuple[int, int]:
        return self.mapping.device_point(x, y)

    def is_null_object(self, handle: Handle) -> bool:
        return handle.owner is self and handle in self._objects and self._objects[handle] is None

    def _clip_mask(self, region):
        if region is not None and self.mapping.rtl:
            return region.transformed(lambda x, y: (self.surface.width - x, y))
        return region

    def _region_point(self, x: int, y: int) -> tuple[int, int]:
        """Region corners: GM_ADVANCED takes the ceiling of each 28.4 coordinate."""
        if self.mapping.graphics_mode == GM_ADVANCED:
            return tuple((value + 15) // 16 for value in self.mapping.fixed_point(x, y))
        return self._point(x, y)

    def _path_point(self, x: int, y: int) -> tuple[int, int]:
        """A 28.4 path vertex: whole pixels in GM_COMPATIBLE, sixteenths in GM_ADVANCED.

        The 28.4 values are 32-bit and wrap.
        """
        if self.mapping.graphics_mode == GM_ADVANCED:
            return tuple(_int32(value) for value in self.mapping.fixed_point(x, y))
        x, y = self._point(x, y)
        return _int32(x * 16), _int32(y * 16)

    def _mapped_path(self, points, *, polyline=False) -> Polygon:
        mapped = self.mapping.fixed_points
        if polyline and not self._state.recording_path:
            pen = self._painter().realized_pen
            if pen.cosmetic and not (self._state.pen.style in range(1, 5) or self._state.pen.pattern):
                # Solid cosmetic polylines have a call of their own, which
                # leaves each coordinate it cannot convert at zero.
                def mapped(points):
                    return [self.mapping.fixed_point(*point) for point in points]

        points = mapped(points)
        if self.mapping.graphics_mode != GM_ADVANCED:
            points = [(x + 8 & ~15, y + 8 & ~15) for x, y in points]
        return [(_int32(x), _int32(y)) for x, y in points]

    def _prepare_effect(self, call):
        """Preparation lives beside its handler; simple state calls need none."""
        prepare = getattr(self, f"_prepare_{call.name}", None)
        return prepare(call.kwargs) if prepare is not None else None

    def prepare(self, call: Call):
        token = super().prepare(call)
        call = token.call
        handler = getattr(self, f"_apply_{call.name}", None)
        if handler is None:
            raise UnsupportedOperation(call.name)
        try:
            with self._geometry_budget.activate():
                prepared = self._prepare_effect(call)
        except RejectedBitmap:
            # Native GDI rejects the bitmap: creation yields a null object and
            # any other call fails without effect.
            prepared = None if call.name in CREATED_KINDS else NATIVE_FAILURE
        return replace(
            token,
            payload=(handler, prepared),
            # Creation preparation returns the realized object, or None for a native null object.
            null_object=call.name in CREATED_KINDS and prepared is None,
        )

    def _execute(self, token):
        call = token.call
        handler, prepared = token.payload
        result = self._result(call)
        failed = prepared is NATIVE_FAILURE or (isinstance(prepared, tuple) and prepared[:1] == (NATIVE_FAILURE,))
        # Input rejection belongs in prepare; execution failures are fatal.
        with self._geometry_budget.activate():
            if not failed:
                handler(call, prepared, result)
                if call.name in POSITION_INVALIDATING_CALLS:
                    # Drawing leaves the cached device position to be
                    # recomputed from the logical position when next used.
                    self._state.device_position = None
        self._commit(call)
        if isinstance(result, Handle) and self.is_null_object(result):
            # Intern failed creations so file-slot reuse cannot leak handles.
            del self._live[result.serial]
            del self._objects[result]
            result = Handle(0, result.kind, self)
            self._objects[result] = None
        return result

    def _apply_escape(self, call, prepared, result):
        pass  # Printer escapes have no effect on a bitmap DC.

    _apply_realize_palette = _apply_escape
    _apply_gdi_comment = _apply_escape

    def _prepare_text_out(self, a):
        try:
            return self._prepare_text(a)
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
        figures = text_path_figures(layout, rectangle, options)
        if figures is None:
            return
        for figure in figures:
            self._record_figure(figure)
        if layout.position is not None:
            self._state.position = layout.position
            self._state.device_position = None
            self._state.text_position = (
                None if layout.fixed_position is None else (layout.position, layout.fixed_position)
            )

    def _prepare_ext_text_out(self, a):
        try:
            return self._prepare_text(a)
        except UnsupportedOperation as error:
            raise UnsupportedOperation(f"ext_text_out: {error}") from error

    _apply_ext_text_out = _apply_text_out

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

    def _apply_set_map_mode(self, call, prepared, result):
        a = call.kwargs
        if a["mode"] in range(MM_TEXT, MM_ANISOTROPIC + 1):  # Other modes fail natively.
            self.mapping.set_mode(a["mode"])

    def _apply_set_brush_origin(self, call, prepared, result):
        self._state.brush_origin = (call.kwargs["x"], call.kwargs["y"])

    def _prepare_set_arc_direction(self, a):
        if a["direction"] not in (1, 2):
            raise InvalidOperation("Arc direction is AD_COUNTERCLOCKWISE or AD_CLOCKWISE")

    def _apply_set_arc_direction(self, call, prepared, result):
        self._state.arc_direction = call.kwargs["direction"]

    def _advanced_arc(self, box, start, end, closure="open", *, inside_frame=False):
        """A GM_ADVANCED arc figure in world orientation; see ``advanced_arc``.

        With ``inside_frame``, a wide inside-frame pen insets the box, and a
        box narrower than the pen gives None.
        """
        width = 0
        if inside_frame and self._state.pen.style == PS_INSIDEFRAME and not self._painter().realized_pen.cosmetic:
            width = self._state.pen.width
        return advanced_arc(
            self.mapping,
            box,
            start,
            end,
            direction=self._state.arc_direction,
            closure=closure,
            null_pen=self._state.pen.style == PS_NULL,
            inside_frame=width,
        )

    def _stroke_from_position(self, path, end, *, cached=False):
        """Stroke a line from the current position into ``path``; move to ``end``.

        The current position is the exact logical end point, floored, as
        native recording reports it after AngleArc and ArcTo. With ``cached``
        the line starts from the DC's cached device position while it is valid.
        """
        start = self._state.device_position if cached else None
        start = start if start is not None else self._start_point()
        self._stroke_path(DevicePath(((start, path.commands[0][0]), *path.commands)), extend=True)
        self._state.position = (math.floor(end[0]), math.floor(end[1]))
        self._state.device_position = None
        self._state.fixed_position = path.commands[-1][-1]

    def _start_point(self):
        """The 28.4 point a *To call starts from.

        After an arc the current position is the exact 28.4 point it left. A
        GM_ADVANCED DC with a page or world transform draws from it as it is;
        otherwise drawing starts from it floored to a whole device pixel.
        """
        exact = self._state.fixed_position
        if exact is None:
            return self._path_point(*self._state.position)
        transformed = not self.mapping.identity
        if self.mapping.graphics_mode == GM_ADVANCED and transformed:
            return exact
        return exact[0] & ~15, exact[1] & ~15

    def _apply_arc_to(self, call, prepared, result):
        a = call.kwargs
        box = (a["left"], a["top"], a["right"], a["bottom"])
        end = (a["end_x"], a["end_y"])
        if self.mapping.graphics_mode == GM_COMPATIBLE:
            path = self._compatible_arc(a)
        else:
            path = self._advanced_arc(box, (a["start_x"], a["start_y"]), end, inside_frame=True)
        if path is None:
            return  # A box narrower than an inside-frame pen: nothing happens.
        # The current position is the arc's 28.4 end, floored to a logical point.
        # ArcTo starts from the DC's cached device position while it is
        # valid, even if a world transform has changed since it was cached.
        self._stroke_from_position(
            path, self._floor_logical(path.commands[-1][-1]), cached=self._state.fixed_position is None
        )

    def _compatible_arc(self, a):
        """The figure a GM_COMPATIBLE Arc of the same box and radials draws; None if it draws nothing."""
        state = self._state
        saved = state.recording_path, state.path
        state.recording_path, state.path = True, ()
        try:
            self._apply_rectangle(Call.make("arc", **{key: a[key] for key in ARC_FIELDS}), None, None)
            figures = state.path
        finally:
            state.recording_path, state.path = saved
        return DevicePath(figures[0][0]) if figures else None

    def _floor_logical(self, point):
        """The logical point at or below a 28.4 device point, as GetCurrentPositionEx reports it."""
        if self.mapping.rotated:
            m11, m12, m21, m22, dx, dy = self.mapping.device_world
            x, y = point[0] / 16 - dx, point[1] / 16 - dy
            det = m11 * m22 - m12 * m21
            if not det or not all(map(math.isfinite, (x, y, det))):
                return 0, 0  # GDI cannot invert the transform.
            return math.floor((x * m22 - y * m21) / det), math.floor((y * m11 - x * m12) / det)
        return tuple(
            math.floor((Fraction(value, 16) - Fraction(origin)) / Fraction(scale))
            if scale and math.isfinite(scale) and math.isfinite(origin)
            else 0
            for value, (scale, origin) in zip(point, self.mapping._transform(), strict=True)
        )

    def _prepare_angle_arc(self, a):
        if a["radius"] < 0:
            return NATIVE_FAILURE  # A radius past 2^31 fails natively.

    def _apply_angle_arc(self, call, prepared, result):
        if prepared is NATIVE_FAILURE:
            return
        a = call.kwargs
        x, y, radius = a["x"], a["y"], a["radius"]
        mapping, box = self.mapping, (x - radius, y - radius, x + radius, y + radius)
        if mapping.graphics_mode == GM_COMPATIBLE:
            # GM_COMPATIBLE maps the circle's box to whole device pixels and
            # builds the arc in device space, about that box's centre.
            mapping, box = DEVICE_MAPPING, (*mapping.point(*box[:2]), *mapping.point(*box[2:]))
        # AngleArc sweeps counterclockwise for positive angles, whatever the
        # arc direction; a negative sweep is the mirror image of its opposite.
        mirror = -1 if a["sweep"] < 0 else 1
        arcs = angle_arc(mirror * a["start"], mirror * a["sweep"])
        commands = ()
        for sweep in arcs:
            commands += advanced_arc(
                mapping,
                box,
                None,
                None,
                direction=2 if mirror < 0 else 1,
                null_pen=self._state.pen.style == PS_NULL,
                sweep=sweep,
            ).commands
        cosine, sine = arcs[0][1].normal
        end = x + radius * cosine, y - mirror * radius * sine
        self._stroke_from_position(DevicePath(commands), end)

    def _prepare_set_miter_limit(self, a):
        if not a["limit"] >= 1:
            raise InvalidOperation("Miter limits are at least 1")

    def _apply_set_miter_limit(self, call, prepared, result):
        self._state.miter_limit = float(call.kwargs["limit"])

    def _prepare_set_graphics_mode(self, a):
        if a["mode"] not in (GM_COMPATIBLE, GM_ADVANCED):
            raise InvalidOperation(f"Graphics mode {a['mode']}")
        if a["mode"] == GM_COMPATIBLE and self.mapping.world != IDENTITY_TRANSFORM:
            raise InvalidOperation("GM_COMPATIBLE requires an identity world transform")

    def _apply_set_graphics_mode(self, call, prepared, result):
        self.mapping.graphics_mode = call.kwargs["mode"]

    def _prepare_set_world_transform(self, a):
        transform = tuple(float32(a[name]) for name in ("m11", "m12", "m21", "m22", "dx", "dy"))
        if self.mapping.graphics_mode != GM_ADVANCED:
            raise InvalidOperation("World transforms require GM_ADVANCED")
        if not in_world_range(transform):
            raise InvalidOperation("Singular world transform")
        return transform

    def _apply_set_world_transform(self, call, prepared, result):
        self.mapping.world = prepared

    def _prepare_modify_world_transform(self, a):
        matrix = tuple(float32(a[name]) for name in ("m11", "m12", "m21", "m22", "dx", "dy"))
        if self.mapping.graphics_mode != GM_ADVANCED:
            raise InvalidOperation("World transforms require GM_ADVANCED")
        world = modified_world(self.mapping.world, a["mode"], matrix)
        if world is None:
            raise InvalidOperation("ModifyWorldTransform fails for this matrix or mode")
        return world

    _apply_modify_world_transform = _apply_set_world_transform

    def _apply_set_layout(self, call, prepared, result):
        # Only right-to-left layout and bitmap orientation affect drawing.
        self.mapping.set_layout(call.kwargs["layout"] & 9)

    def _apply_set_polygon_fill_mode(self, call, prepared, result):
        # Any value other than WINDING fills as ALTERNATE.
        self._state.polygon_fill_mode = WINDING if call.kwargs["mode"] == WINDING else ALTERNATE

    def _apply_set_rop2(self, call, prepared, result):
        # GDI keeps the low byte and wraps it into the sixteen mixes, so 0 is
        # R2_WHITE and 17 is R2_BLACK.
        self._state.rop2 = (((call.kwargs["mode"] & 0xFF) - 1) & 15) + 1

    def _prepare_set_color_adjustment(self, a):
        adjustment = ColorAdjustment(
            a["flags"],
            a["illuminant"],
            (a["red_gamma"], a["green_gamma"], a["blue_gamma"]),
            a["black"],
            a["white"],
            a["contrast"],
            a["brightness"],
            a["colorfulness"],
            a["tint"],
        )
        if not (
            min(adjustment.gamma) >= 2500
            and max(adjustment.gamma) <= 65000
            and 0 <= adjustment.black <= 4000
            and 6000 <= adjustment.white <= 10000
            and all(
                -100 <= value <= 100
                for value in (adjustment.contrast, adjustment.brightness, adjustment.colorfulness, adjustment.tint)
            )
            and adjustment.illuminant <= 8
            and not adjustment.flags & ~3
        ):
            raise InvalidOperation("COLORADJUSTMENT field out of range")
        return adjustment

    def _apply_set_color_adjustment(self, call, prepared, result):
        self._state.color_adjustment = prepared

    def _apply_set_stretch_mode(self, call, prepared, result):
        # Values outside the four modes stretch as WHITEONBLACK.
        mode = call.kwargs["mode"]
        self._state.stretch_mode = (
            mode if mode in (BLACKONWHITE, WHITEONBLACK, COLORONCOLOR, HALFTONE) else WHITEONBLACK
        )

    def _apply_set_background_mode(self, call, prepared, result):
        # The value is kept as given; drawing paints a background only for OPAQUE.
        self._state.background_mode = call.kwargs["mode"]

    def _apply_set_background_color(self, call, prepared, result):
        a = call.kwargs
        self._state.background_color = logical_color(a["color"])

    def _apply_set_text_color(self, call, prepared, result):
        a = call.kwargs
        self._state.text_color = logical_color(a["color"])

    def _apply_set_text_alignment(self, call, prepared, result):
        a = call.kwargs
        self._state.text_state = replace(self._state.text_state, alignment=a["alignment"])

    def _apply_set_text_character_extra(self, call, prepared, result):
        a = call.kwargs
        self._state.text_state = replace(self._state.text_state, character_extra=a["extra"])

    def _apply_set_text_justification(self, call, prepared, result):
        a = call.kwargs
        self._state.text_state = replace(self._state.text_state, justification=(a["break_count"], a["break_extra"]))

    def _apply_set_mapper_flags(self, call, prepared, result):
        a = call.kwargs
        self._state.text_state = replace(self._state.text_state, mapper_flags=a["flags"])

    def _apply_set_window_origin(self, call, prepared, result):
        a = call.kwargs
        self.mapping.window_origin = a["x"], a["y"]

    def _apply_set_viewport_origin(self, call, prepared, result):
        a = call.kwargs
        self.mapping.viewport_origin = a["x"], a["y"]

    def _apply_set_window_extent(self, call, prepared, result):
        a = call.kwargs
        self.mapping.set_extent(window=True, x=a["x"], y=a["y"])

    def _apply_set_viewport_extent(self, call, prepared, result):
        a = call.kwargs
        self.mapping.set_extent(window=False, x=a["x"], y=a["y"])

    def _apply_offset_window_origin(self, call, prepared, result):
        a = call.kwargs
        x, y = self.mapping.window_origin
        self.mapping.window_origin = x + a["x"], y + a["y"]

    def _apply_offset_viewport_origin(self, call, prepared, result):
        a = call.kwargs
        x, y = self.mapping.viewport_origin
        self.mapping.viewport_origin = x + a["x"], y + a["y"]

    def _apply_scale_window_extent(self, call, prepared, result):
        name = call.name
        a = call.kwargs
        self.mapping.scale_extent(
            window=name == "scale_window_extent",
            xn=a["x_numerator"],
            xd=a["x_denominator"],
            yn=a["y_numerator"],
            yd=a["y_denominator"],
        )

    _apply_scale_viewport_extent = _apply_scale_window_extent

    def _prepare_create_pen(self, a):
        # CreatePenIndirect uses CreatePen, not ExtCreatePen: unrecognized
        # styles become PS_SOLID, including styles with join/cap bits.
        # Normalize the realized object only; preserve the requested call.
        style = a["style"] if a["style"] in range(PS_SOLID, PS_INSIDEFRAME + 1) else PS_SOLID
        return Pen(logical_color(a["color"]), abs(a["width"]), style)

    _apply_create_pen = _store_object

    def _prepare_ext_create_pen(self, a):
        if not ext_pen_created(a):
            return None  # ExtCreatePen fails: a null object.
        style = a["style"]
        kind, line_style = style & 0x000F0000, style & 0x0F
        cap, join = (style >> 8) & 0x0F, (style >> 12) & 0x0F
        entries = tuple(a["entries"])
        color = logical_color(a["color"])
        brush = None
        if a["brush_style"] == BS_HATCHED:
            brush = self._prepare_create_brush({"style": BS_HATCHED, "color": a["color"], "hatch": a["hatch"]})
        elif a["brush_style"] in (BS_DIBPATTERN, BS_DIBPATTERNPT):
            # The LOGBRUSH colour of a DIB pattern pen is its colour usage.
            arguments = {"style": BS_DIBPATTERN, "color_usage": a["color"], "bitmap": a["bitmap"]}
            brush = self._prepare_create_dib_pattern_brush(arguments)
            if brush is None:
                return None  # As a DIB pattern brush, creation fails.
        elif a["brush_style"] == BS_NULL:
            # A hollow brush makes a pen that draws nothing.
            return Pen(color, 0, PS_NULL)
        if not kind:
            # Cosmetic pens are one device pixel wide whatever their width.
            # User style units are three pixels, like the predefined styles.
            pattern = {PS_ALTERNATE: (1, 1), PS_USERSTYLE: tuple(3 * e for e in entries)}.get(line_style, ())
            return Pen(color, 0, PS_SOLID if pattern else line_style, pattern=pattern, cosmetic=True)
        if line_style == PS_USERSTYLE:
            pattern = entries
        else:
            pattern = tuple(a["width"] * factor for factor in GEOMETRIC_DASHES.get(line_style, ()))
        return Pen(color, a["width"], line_style, geometric=True, cap=cap, join=join, pattern=pattern, brush=brush)

    _apply_ext_create_pen = _store_object

    def _prepare_get_stock_object(self, a):
        """Stock brushes and pens are ordinary objects; the default palette is shared."""
        index = a["index"]
        brushes = {0: 0xFFFFFF, 1: 0xC0C0C0, 2: 0x808080, 3: 0x404040, 4: 0, 18: 0xFFFFFF}
        if index in brushes:
            return Brush(logical_color(brushes[index]), BS_SOLID)
        if index == 5:
            return Brush((0, 0, 0), BS_NULL)
        pens = {6: (0xFFFFFF, PS_SOLID), 7: (0, PS_SOLID), 8: (0, PS_NULL), 19: (0, PS_SOLID)}
        if index in pens:
            color, style = pens[index]
            return Pen(logical_color(color), 0, style)
        if index == 15:
            if self._default_palette is None:
                self._default_palette = LogicalPalette.default()
            return self._default_palette
        font = STOCK_FONTS.get(index)
        if font is None:
            raise InvalidOperation(f"Stock object {index}")
        return font

    _apply_get_stock_object = _store_object

    def _prepare_create_brush(self, a):
        if not brush_created(a):
            return None
        if a["style"] == BS_HATCHED and a["hatch"] in (6, 7):
            return Brush(logical_color(a["color"]))  # GDI's internal solid and dithered hatches.
        return Brush(logical_color(a["color"]), a["style"], a["hatch"])

    _apply_create_brush = _store_object

    def _prepare_create_font(self, a):
        return a["font"]

    _apply_create_font = _store_object

    def _prepare_create_pattern_brush(self, a):
        layout = read_bitmap16(a["bitmap"], native_pattern=True, max_pixels=self.max_bitmap_pixels)
        if layout.device is None:
            return None  # CreateBitmap fails, so no brush is created.
        # A DDB keeps its device format. Only monochrome, the default
        # indexed device palette, and matching RGB32 realize on this DC.
        bitmap = layout.device_bitmap()
        pattern = None
        if bitmap.depth in (1, 8, 32):
            colors = DEFAULT_COLORS[:10] + ((0, 0, 0),) * 236 + DEFAULT_COLORS[10:]
            pattern = bitmap.decode(colors=colors if bitmap.depth == 8 else None)
        return Brush(
            (0, 0, 0),
            style=BS_PATTERN,
            pattern=pattern,
            monochrome=bitmap.depth == 1,
            realizable=pattern is not None,
        )

    _apply_create_pattern_brush = _store_object

    def _prepare_create_dib_pattern_brush(self, a):
        layout = read_dib(
            a["bitmap"],
            color_usage=0 if a["style"] == 3 else a["color_usage"],
            max_pixels=self.max_bitmap_pixels,
        )
        if layout.color_usage == 1 and layout.complete:
            # Packed brush storage DWORD-aligns the WORD palette table.
            # The allocation's tail is zero-filled, unlike the separate
            # header/bits pointers used by transfer records.
            padding = -layout.offset % 4
            layout = replace(layout, offset=layout.offset + padding, data=layout.data + bytes(padding))
        pattern = (
            None
            if not accepts_dib(layout)
            or layout.compression in (1, 2)
            or (layout.header_size > 40 and layout.compression == 3)
            else layout.decode(palette=self._state.palette.colors())
        )
        if pattern is not None and layout.color_usage == 1 and layout.depth <= 8:
            # Validate the packed samples now, but retain their palette
            # references. Pattern colours are realized against the drawing
            # DC, including subsequent palette edits and selections.
            pattern = layout
        if a["style"] == 3 and pattern is not None:
            # The legacy record path realizes a monochrome DDB in a
            # compatible memory DC. Its bitmap creation rejects top-down
            # dimensions; failed selection preserves the previous brush.
            pattern = None if layout.top_down else layout.monochrome()
        if pattern is None and layout.color_usage == 2 and a["style"] != 3:
            # Only a 32-bit DIB_PAL_INDICES pattern draws on the RGB device;
            # one of any other depth is created as an RGB one would be, but paints nothing.
            plain = replace(layout, color_usage=0)
            if (
                accepts_dib(plain)
                and plain.compression not in (1, 2)
                and not (plain.header_size > 40 and plain.compression == 3)
            ):
                return Brush((0, 0, 0), style=BS_PATTERN, realizable=False)
        return (
            Brush((0, 0, 0), style=BS_PATTERN, pattern=pattern, monochrome=a["style"] == BS_PATTERN)
            if pattern is not None
            else None
        )

    _apply_create_dib_pattern_brush = _store_object

    def _prepare_create_region(self, a):
        return RegionMask.from_rectangles(a["region"].rectangles) if a["region"] is not None else None

    _apply_create_region = _store_object

    def _apply_select_clip_region(self, call, prepared, result):
        a = call.kwargs
        region = self._objects[a["region"]] if a["region"] is not None else None
        self._state.clip = self._state.clip.select(self._clip_mask(region) if region is not None else None)

    def _prepare_ext_select_clip_region(self, a):
        if a["mode"] not in range(1, 6):
            raise InvalidOperation(f"Region mode {a['mode']}")
        if a["region"] is None and a["mode"] != 5:
            raise InvalidOperation("Only RGN_COPY accepts a null region")

    def _apply_ext_select_clip_region(self, call, prepared, result):
        a = call.kwargs
        region = self._objects[a["region"]] if a["region"] is not None else None
        mask = self._clip_mask(region) if region is not None else None
        if a["mode"] == 5:
            self._state.clip = self._state.clip.select(mask)
        else:
            bounds = (0, 0, self.surface.width, self.surface.height)
            self._state.clip = self._state.clip.combine(mask or RegionMask(), a["mode"], bounds)

    def get_clip_box(self):
        """GetClipBox: the effective clip's bounding box in logical units, or None when empty.

        Each corner of the device box maps back as DPtoLP maps a pixel; a
        rotating or shearing transform bounds all four. A mirrored layout
        moves an unrotated box's left and right one unit on and orders
        them, but otherwise the box keeps its corners' order, so a
        reflecting transform reports left beyond right.
        """
        region = self._state.clip.within((0, 0, self.surface.width, self.surface.height))
        if not region.bands:
            return None
        left = min(endpoints[0] for _, _, endpoints in region.bands)
        right = max(endpoints[-1] for _, _, endpoints in region.bands)
        top, bottom = region.bands[0][0], region.bands[-1][1]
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
        self._state.clip = self._state.clip.with_meta((0, 0, self.surface.width, self.surface.height))

    def _apply_select_object(self, call, prepared, result):
        a = call.kwargs
        obj = self._objects[a["handle"]] if a["handle"] is not None else None
        if isinstance(obj, Pen):
            self._state.pen = obj
        elif isinstance(obj, FontRequest):
            self._state.text_state = replace(self._state.text_state, font=obj)
        elif isinstance(obj, RegionMask):
            self._state.clip = self._state.clip.select(self._clip_mask(obj))
        elif obj is None:
            pass  # Selecting a null object fails without changing state.
        else:
            self._state.brush = obj

    def _apply_delete_object(self, call, prepared, result):
        a = call.kwargs
        if not self.is_null_object(a["handle"]):
            del self._objects[a["handle"]]

    def _apply_move_to(self, call, prepared, result):
        a = call.kwargs
        self._state.position = a["x"], a["y"]
        self._state.device_position = None
        self._state.fixed_position = None

    def _prepare_line_to(self, a):
        # LineTo fails once its device end point's next 28.4 pixel overflows.
        exact = self.mapping.fixed_point(a["x"], a["y"])
        if self.mapping.graphics_mode != GM_ADVANCED:
            exact = tuple(value * 16 for value in self._point(a["x"], a["y"]))
        if any(not -(2**31) <= value + 16 <= 0x7FFFFFFF for value in exact):
            return NATIVE_FAILURE
        return None

    def _apply_line_to(self, call, prepared, result):
        if prepared is NATIVE_FAILURE:
            return
        a = call.kwargs
        start = self._start_point()
        self._stroke_path(DevicePath.polyline((start, self._path_point(a["x"], a["y"]))), extend=True)
        self._state.position = a["x"], a["y"]
        self._state.device_position = self._path_point(*self._state.position)
        self._state.fixed_position = None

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
        lines = [[tuple(value >> 4 for value in mapping.fixed_point(x, y)) for x, y in line] for line in polylines]
        xs = [x for line in lines for x, _ in line]
        ys = [y for line in lines for _, y in line]
        if not xs or any(not -(2**31) <= value <= 0x7FFFFFFF for value in (min(xs), max(xs), min(ys), max(ys))):
            return False
        right, bottom = max(xs), max(ys)
        if 0x7FFFFFFF not in (right, bottom):
            right, bottom = right + 1, bottom + 1
        bounds = (max(min(xs), 0), max(min(ys), 0), min(right, self.surface.width), min(bottom, self.surface.height))
        painter = RasterPainter(self.surface, replace(self._state, clip=self._state.clip.intersect(bounds)))
        for line in lines:
            points = [(_int32(x * 16), _int32(y * 16)) for x, y in line]
            run = points[:1]
            for start, end in zip(points, points[1:], strict=False):
                if abs(end[0] - start[0]) > 0x7FFFFFFF or abs(end[1] - start[1]) > 0x7FFFFFFF:
                    if len(run) > 1:
                        painter.stroke_path(DevicePath.polyline(run))
                    run = [end]
                else:
                    run.append(end)
            if len(run) > 1:
                painter.stroke_path(DevicePath.polyline(run))
        return True

    def _prepare_poly_bezier(self, a):
        if len(a["points"]) % 3 != 1:
            raise InvalidOperation("PolyBezier needs a start point and three points per cubic")

    def _apply_poly_bezier(self, call, prepared, result):
        points = self._mapped_path(call.kwargs["points"])
        self._stroke_path(DevicePath(tuple(tuple(points[i : i + 4]) for i in range(0, len(points) - 1, 3))))

    def _prepare_poly_bezier_to(self, a):
        if len(a["points"]) % 3:
            raise InvalidOperation("PolyBezierTo needs three points per cubic")

    def _apply_poly_bezier_to(self, call, prepared, result):
        logical = (self._state.position, *call.kwargs["points"])
        points = [self._start_point(), *self._mapped_path(logical[1:])]
        if len(points) > 1:
            self._stroke_path(
                DevicePath(tuple(tuple(points[i : i + 4]) for i in range(0, len(points) - 1, 3))), extend=True
            )
            self._state.position, self._state.fixed_position = logical[-1], None
            self._state.device_position = self._path_point(*self._state.position)

    def _apply_polyline_to(self, call, prepared, result):
        logical = (self._state.position, *call.kwargs["points"])
        if len(logical) > 1:
            points = [self._start_point(), *self._mapped_path(logical[1:])]
            self._stroke_path(DevicePath.polyline(points), extend=True)
            self._state.position, self._state.fixed_position = logical[-1], None
            self._state.device_position = self._path_point(*self._state.position)

    def _apply_poly_polyline(self, call, prepared, result):
        if self._fast_polylines([polyline for polyline in call.kwargs["polylines"] if len(polyline) > 1]):
            return
        for polyline in call.kwargs["polylines"]:
            if len(polyline) > 1:
                self._stroke_path(DevicePath.polyline(self._mapped_path(polyline, polyline=True)))

    def _prepare_poly_draw(self, a):
        points, types = a["points"], a["types"]
        if len(types) != len(points):
            raise InvalidOperation("PolyDraw needs one type per point")
        figures, figure, closed = [], [], []
        position = self._state.position
        start = position
        index = 0
        while index < len(points):
            kind = types[index] & ~1
            if kind == 6:  # PT_MOVETO
                if figure:
                    figures.append((tuple(figure), False))
                figure, start, position = [], points[index], points[index]
                index += 1
                continue
            if kind == 2:  # PT_LINETO
                figure.append((position, points[index]))
                position = points[index]
                last = index
                index += 1
            elif kind == 4 and index + 2 < len(points) and all(t & ~1 == 4 for t in types[index : index + 3]):
                figure.append((position, *points[index : index + 3]))
                position = points[index + 2]
                last = index + 2
                index += 3
            elif self._state.recording_path:
                # Inside a path bracket the points before an invalid type stay
                # in the path; the call then fails, leaving the position as it
                # was. Outside one nothing is drawn.
                if figure:
                    figures.append((tuple(figure), False))
                return tuple(figures), self._state.position, True
            else:
                raise InvalidOperation("Invalid PolyDraw point type")
            if types[last] & 1:  # PT_CLOSEFIGURE
                figure.append((position, start))
                figures.append((tuple(figure), True))
                figure, position = [], start
        if figure:
            figures.append((tuple(figure), False))
        del closed
        return tuple(figures), position, False

    def _apply_poly_draw(self, call, prepared, result):
        figures, position, failed = prepared
        for commands, closed in figures:
            mapped = tuple(tuple(self._path_point(*point) for point in command) for command in commands)
            self._stroke_path(DevicePath(mapped, closed=closed))
        if failed:
            return
        if figures or position != self._state.position:
            self._state.fixed_position = None
        self._state.position = position
        self._state.device_position = self._path_point(*self._state.position)

    def _apply_polygon(self, call, prepared, result):
        name = call.name
        a = call.kwargs
        polygons = (a["points"],) if name == "polygon" else a["polygons"]
        # Polygon and PolyPolygon reject contours with fewer than two points.
        # PolyPolygon validates the entire contour list before painting.
        # Dropping short contours would incorrectly draw the valid ones.
        if any(len(points) < 2 for points in polygons):
            return
        paths = tuple(self._mapped_path(points) for points in polygons)
        self._paint_polygons(tuple(DevicePath.polyline(path, closed=True) for path in paths))

    _apply_poly_polygon = _apply_polygon

    def _apply_set_pixel(self, call, prepared, result):
        a = call.kwargs
        self._pixel(*self._point(a["x"], a["y"]), logical_color(a["color"]))

    def _apply_pat_blt(self, call, prepared, result):
        a = call.kwargs
        if prepared is not None:
            self._painter().transform_pat_blt(prepared, a["rop"])
            return
        self._pat_blt(a["x"], a["y"], a["width"], a["height"], a["rop"])

    def _rotated_legacy(self, transfer, a):
        """Under rotation, a destination-DC source fails as native GDI rejects
        a rotated source DC; pattern operations fill the parallelogram."""
        if not self.mapping.rotated:
            return transfer
        if transfer is TransferAction.PATTERN:
            return self._prepare_pat_blt(a)
        return TransferAction.NOOP

    def _prepare_pat_blt(self, a):
        if self.mapping.rotated:
            x, y = a["x"], a["y"]
            points = ((x, y), (x + a["width"], y), (x, y + a["height"]))
            return tuple(self.mapping.fixed_points(points))
        return None

    def _prepare_bit_blt(self, a):
        return self._rotated_legacy(self._prepare_legacy_transfer("bit_blt", a), a)

    def _prepare_stretch_blt(self, a):
        return self._rotated_legacy(self._prepare_legacy_transfer("stretch_blt", a), a)

    def _prepare_dib_bit_blt(self, a):
        if self.mapping.rotated:
            return self._prepare_rotated_transfer("dib_bit_blt", a)
        return self._prepare_transfer("dib_bit_blt", a)

    def _prepare_dib_stretch_blt(self, a):
        if self.mapping.rotated:
            return self._prepare_rotated_transfer("dib_stretch_blt", a)
        return self._prepare_transfer("dib_stretch_blt", a)

    def _prepare_stretch_dib(self, a):
        if self.mapping.rotated:
            return self._prepare_rotated_transfer("stretch_dib", a)
        return self._prepare_transfer("stretch_dib", a)

    def _prepare_set_dib_to_device(self, a):
        return self._prepare_device_transfer(a)

    def _prepare_transparent_blt(self, a):
        # TransparentBlt stretches without combining samples, then skips the key.
        if self.mapping.rotated:
            transfer = self._prepare_rotated_transfer("dib_stretch_blt", {**a, "rop": SRCCOPY})
            if transfer is NATIVE_FAILURE:
                return NATIVE_FAILURE
            key = self._state.palette.colorref(logical_color(a["transparent"]))
            blend = lambda sample, destination, x, y: None if sample == key else sample  # noqa: E731
            return replace(transfer, blend=blend), key
        preparation = replace(self._transfer_preparation(), stretch_mode=COLORONCOLOR)
        transfer = preparation.prepare_dib("dib_stretch_blt", {**a, "rop": SRCCOPY})
        return transfer, self._state.palette.colorref(logical_color(a["transparent"]))

    def _apply_transparent_blt(self, call, prepared, result):
        transfer, transparent = prepared
        if isinstance(transfer, ParallelogramTransfer):
            self._apply_plg_blt(call, transfer, result)
        elif isinstance(transfer, SourceTransfer):
            self._painter().source_blt(
                transfer.bitmap,
                transfer.horizontal,
                transfer.vertical,
                SRCCOPY,
                transparent=transparent,
                mode=COLORONCOLOR,
            )

    def _prepare_alpha_blend(self, a):
        operation, flags, constant, alpha_format = (a["blend"] >> shift & 255 for shift in (0, 8, 16, 24))
        if operation != 0 or alpha_format not in (0, 1):
            raise InvalidOperation("Unsupported BLENDFUNCTION")
        layout = read_dib(a["source"], max_pixels=self.max_bitmap_pixels)
        alpha = None
        if alpha_format:
            # Per-pixel alpha needs a 32-bit source in BGRA order: BI_RGB, or
            # bit fields with the same masks. A header's alpha mask is ignored.
            bgra = layout.compression == 0 or (layout.compression == 3 and layout.masks == (0xFF0000, 0xFF00, 0xFF))
            if layout.depth != 32 or not bgra or not layout.complete:
                return NATIVE_FAILURE
            # The fourth byte of each BGRA sample, in top-down order.
            rows = [
                layout.data[layout.offset + row * layout.stride : layout.offset + (row + 1) * layout.stride][3::4]
                for row in range(layout.height)
            ]
            alpha = b"".join(rows if layout.top_down else reversed(rows))
        if self.mapping.rotated:
            transfer = self._prepare_rotated_transfer("dib_stretch_blt", {**a, "rop": SRCCOPY})
            if transfer is NATIVE_FAILURE:
                return NATIVE_FAILURE
            width, height = transfer.source.width, transfer.source.height

            def blend(sample, destination, x, y):
                opacity = None
                if alpha is not None:
                    # Nothing shows where the rectangle runs past the source.
                    opacity = alpha[y * width + x] if 0 <= x < width and 0 <= y < height else 0
                return alpha_pixel(sample, destination, opacity, constant)

            return replace(transfer, blend=blend), None, None
        preparation = replace(self._transfer_preparation(), stretch_mode=COLORONCOLOR)
        transfer = preparation.prepare_dib("dib_stretch_blt", {**a, "rop": SRCCOPY})
        # BlendFlags bit 0 sends a stretched source through the HALFTONE
        # engine; applications write 0x80, and the other bits are ignored. A
        # mirroring transform, like a rotating one, samples the source onto
        # the device pixels first and then blends those unstretched.
        if isinstance(transfer, SourceTransfer) and transfer.stretched:
            extents = (a["width"], a["height"], a["src_width"], a["src_height"])
            mirrored = transfer.horizontal.mirrored or transfer.vertical.mirrored
            if mirrored and min(extents) >= 0 and not self.mapping.rtl:
                horizontal, vertical = (
                    EdgeStretchAxis(**vars(axis)) for axis in (transfer.horizontal, transfer.vertical)
                )
                transfer = replace(transfer, horizontal=horizontal, vertical=vertical)
            elif flags & 1:
                return self._prepare_halftone_blend(a, transfer, layout, alpha, constant)
        return transfer, alpha, constant

    def _prepare_halftone_blend(self, a, nearest, layout, alpha, constant):
        """Stretch a blend's colours as a HALFTONE copy with a neutral colour adjustment.

        Both rectangles are ordered, so a right-to-left layout does not mirror
        the source. Under a partial constant the source's own alpha is ignored.
        """
        x, y, width, height = source = tuple(a[key] for key in ("src_x", "src_y", "src_width", "src_height"))
        inside = x >= 0 and y >= 0 and x + width <= layout.width and y + height <= layout.height
        if min(a["width"], a["height"], width, height) < 0 or not inside:
            return NATIVE_FAILURE
        per_pixel = alpha is not None and constant == 255
        bitmap = a["source"]
        if per_pixel:
            bitmap = encode_dib24(unpremultiplied(layout.decode(), alpha))
        across, down = nearest.horizontal, nearest.vertical
        device = Mapping(mode=MM_TEXT, window_extent=(1, 1), viewport_extent=(1, 1), surface_width=self.surface.width)
        destination = (across.destination, down.destination, across.length, down.length)
        transfer = replace(
            self._transfer_preparation(), mapping=device, stretch_mode=HALFTONE, color_adjustment=ColorAdjustment()
        ).prepare_dib(
            "dib_stretch_blt",
            dict(zip(("x", "y", "width", "height"), destination, strict=True))
            | dict(zip(("src_x", "src_y", "src_width", "src_height"), source, strict=True))
            | {"source": bitmap, "rop": SRCCOPY},
        )
        if not isinstance(transfer, SourceTransfer):
            return transfer, None, None
        if not per_pixel:
            return HalftoneBlend(transfer, constant_blend(constant))
        blend = alpha_blend(transfer, alpha, layout.width, source, destination, self._state.clip, self.surface)
        return blend or (TransferAction.NOOP, None, None)

    def _apply_alpha_blend(self, call, prepared, result):
        if isinstance(prepared, HalftoneBlend):
            transfer = prepared.transfer
            self._painter().source_blt(
                transfer.bitmap,
                transfer.horizontal,
                transfer.vertical,
                SRCCOPY,
                pad_bounds=transfer.pad_bounds,
                mode=HALFTONE,
                blend=prepared.blend,
            )
            return
        transfer, alpha, constant = prepared
        if isinstance(transfer, ParallelogramTransfer):
            self._apply_plg_blt(call, transfer, result)
        elif isinstance(transfer, SourceTransfer):
            self._painter().alpha_blt(
                transfer.bitmap, alpha, transfer.horizontal, transfer.vertical, constant, alpha_pixel
            )

    def _prepare_gradient_fill(self, a):
        size = {0: 2, 1: 2, 2: 3}.get(a["mode"])
        if size is None:
            raise InvalidOperation(f"Gradient mode {a['mode']}")
        for vertex in a["vertices"]:
            if len(vertex) != 6 or not all(0 <= channel <= 0xFFFF for channel in vertex[2:]):
                raise InvalidOperation("TRIVERTEX needs a position and four 16-bit channels")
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
        clip = list(self._state.clip.within((0, 0, self.surface.width, self.surface.height)).rectangles())
        if clip:
            lefts, tops, rights, bottoms = zip(*clip, strict=True)
            bounds = min(lefts), min(tops), max(rights), max(bottoms)
            for corners in mesh_triangles(vertices, meshes, bounds):
                painter.gradient_triangle(corners)

    def _prepare_plg_blt(self, a):
        corners = tuple(self.mapping.fixed_points(a["points"]))
        (x0, y0), (x1, y1), (x2, y2) = corners
        if y1 == y0 and x2 == x0 and not any(value & 15 for value in (x0, y0, x1, x2, y2)):
            return self._prepare_rectangular_plg_blt(a, x0 >> 4, y0 >> 4, (x1 - x0) >> 4, (y2 - y0) >> 4)
        source = self._parallelogram_source(a["source"])
        rectangle = (a["src_x"], a["src_y"], a["src_width"], a["src_height"])
        sample = None
        if a["mask"] is not None:
            mask = self._plg_mask(a)

            def sample(u, v):
                # A sheared or rotated parallelogram reads the mask at the source pixel.
                mx, my = u - a["src_x"] + a["mask_x"], v - a["src_y"] + a["mask_y"]
                return 0 <= mx < mask.width and 0 <= my < mask.height and mask.index(mx, my) == 1

        normalized = _oriented(corners, rectangle)
        if normalized is None:
            return NATIVE_FAILURE
        corners, rectangle = normalized
        return ParallelogramTransfer(_PaddedSource(source), corners, rectangle, sample)

    def _plg_mask(self, a):
        mask = read_dib(a["mask"], color_usage=a["mask_usage"], max_pixels=self.max_bitmap_pixels)
        if mask.depth != 1 or not mask.complete:
            raise InvalidOperation("Masks are complete 1-bpp DIBs")  # GDI fails the transfer.
        return mask

    def _prepare_rectangular_plg_blt(self, a, x, y, width, height):
        """A parallelogram that is a whole-pixel device rectangle is a stretch.

        It copies (a BitBlt at equal extents outside HALFTONE) or stretches the
        source onto the device rectangle in the DC's stretch mode, a negative
        extent mirroring the source. The mask lies over the destination: a
        mirrored axis reads it mirrored within the source rectangle.
        """
        sw, sh = a["src_width"], a["src_height"]
        arguments = {key: a[key] for key in ("src_x", "src_y", "source")}
        arguments |= {"x": x, "y": y, "width": width, "height": height, "rop": SRCCOPY}
        name = "dib_bit_blt"
        if (width, height) != (sw, sh) or self._state.stretch_mode == HALFTONE:
            name = "dib_stretch_blt"
            arguments |= {"src_width": sw, "src_height": sh}
        device = Mapping(mode=MM_TEXT, window_extent=(1, 1), viewport_extent=(1, 1), surface_width=self.surface.width)
        transfer = replace(self._transfer_preparation(), mapping=device).prepare_dib(name, arguments)
        if not isinstance(transfer, SourceTransfer) or a["mask"] is None:
            return transfer, None
        mask = self._plg_mask(a)
        flip_x, flip_y = width < 0, height < 0

        def sample(u, v):
            u, v = u - a["src_x"], v - a["src_y"]
            if flip_x:
                u = sw - 1 - u
            if flip_y:
                v = sh - 1 - v
            mx, my = u + a["mask_x"], v + a["mask_y"]
            return 0 <= mx < mask.width and 0 <= my < mask.height and mask.index(mx, my) == 1

        return transfer, (sample, 0x00AA0029)

    def _parallelogram_source(self, bitmap, color_usage=0):
        """The source's samples; palette indices resolve through the DC palette and
        unwritten (RLE or truncated) pixels are black."""
        layout = read_dib(bitmap, color_usage=color_usage, max_pixels=self.max_bitmap_pixels)
        if accepts_dib(layout) and layout.complete and not color_usage:
            return layout.decode()
        return layout.decode(palette=self._state.palette.colors(), gap_color=(0, 0, 0))

    def _prepare_rotated_transfer(self, name, a):
        """A rotating or shearing transform maps a destination rectangle to a
        parallelogram; see ``RasterPainter.transform_blt``."""
        x, y = a["x"], a["y"]
        corners = tuple(self.mapping.fixed_points(((x, y), (x + a["width"], y), (x, y + a["height"]))))
        if a["source"] is None:
            # Without a source the brush fills the parallelogram.
            return ParallelogramTransfer(None, corners, (0, 0, 0, 0), rop=a["rop"])
        source = self._parallelogram_source(a["source"], a.get("color_usage", 0))
        width, height = a.get("src_width", a["width"]), a.get("src_height", a["height"])
        top = a["src_y"]
        if name == "stretch_dib" and read_dib(a["source"], max_pixels=self.max_bitmap_pixels).top_down is False:
            # StretchDIBits measures a bottom-up source from its last row.
            top = source.height - a["src_y"] - height
        normalized = _oriented(corners, (a["src_x"], top, width, height))
        if normalized is None:
            return NATIVE_FAILURE
        corners, rectangle = normalized
        return ParallelogramTransfer(_PaddedSource(source), corners, rectangle, rop=a["rop"])

    def _apply_plg_blt(self, call, prepared, result):
        if isinstance(prepared, tuple):
            transfer, mask = prepared
            if isinstance(transfer, SourceTransfer):
                self._painter().source_blt(transfer.bitmap, transfer.horizontal, transfer.vertical, SRCCOPY, mask=mask)
            return
        if prepared.source is None:
            self._painter().transform_pat_blt(prepared.corners, prepared.rop)
            return
        if prepared.rop is not None:
            self._painter().transform_blt(
                prepared.source,
                prepared.corners,
                prepared.rectangle,
                prepared.rop,
                mask=prepared.sample,
                background_rop=prepared.background_rop,
                blend=prepared.blend,
            )
            return
        self._painter().plg_blt(prepared.source, prepared.corners, prepared.rectangle, prepared.sample)

    def _prepare_mask_blt(self, a):
        """MAKEROP4 packs the background ROP3's table in the high byte."""
        foreground = a["rop"] & 0x00FFFFFF
        background = ((a["rop"] >> 24) & 255) << 16
        arguments = {key: a[key] for key in ("x", "y", "width", "height", "src_x", "src_y", "source")}
        source_width, source_height = a.get("src_size") or (a["width"], a["height"])
        name = "dib_bit_blt"
        if (source_width, source_height) != (a["width"], a["height"]):
            name = "dib_stretch_blt"
            arguments |= {"src_width": source_width, "src_height": source_height}
        if a["source"] is None:
            if pattern_rop2(foreground) is None or (a["mask"] is not None and pattern_rop2(background) is None):
                return NATIVE_FAILURE, foreground, None  # A ROP that reads the missing source fails.
            if a["mask"] is None:
                return TransferAction.PATTERN, foreground, None
            mask = read_dib(a["mask"], color_usage=a["mask_usage"], max_pixels=self.max_bitmap_pixels)
            if mask.depth != 1 or not mask.complete:
                return NATIVE_FAILURE, foreground, None
            return (MaskedPattern(a, mask, background), foreground, None)
        if self.mapping.rotated:
            return self._prepare_rotated_mask_blt(a, arguments, foreground, background), foreground, None
        if a["mask"] is None:
            return self._prepare_transfer(name, {**arguments, "rop": foreground}), foreground, None
        # Realize the source as for a copy; each pixel's ROP3 is chosen later.
        transfer = self._prepare_transfer(name, {**arguments, "rop": SRCCOPY})
        if not isinstance(transfer, SourceTransfer):
            return transfer, foreground, None
        scaled = any(isinstance(axis, StretchAxis) for axis in (transfer.horizontal, transfer.vertical))
        if scaled and (foreground >> 16) & 255 != 0xCC:
            # As for other stretches, a foreground other than SRCCOPY pads
            # samples outside the source with black.
            horizontal, vertical = transfer.horizontal, transfer.vertical
            bounds = (horizontal.destination, vertical.destination)
            bounds += (bounds[0] + horizontal.length, bounds[1] + vertical.length)
            transfer = replace(transfer, pad_bounds=bounds)
        mask = read_dib(a["mask"], color_usage=a["mask_usage"], max_pixels=self.max_bitmap_pixels)
        source = read_dib(a["source"], max_pixels=self.max_bitmap_pixels)
        if mask.depth != 1 or not mask.complete:
            return NATIVE_FAILURE, foreground, None
        # Source samples are top-down; place the mask's rectangle over the source's.
        source_top = a["src_y"] if source.top_down else source.height - a["src_y"] - source_height
        mask_top = a["mask_y"] if mask.top_down else mask.height - a["mask_y"] - source_height

        def sample(x, y):
            mx, my = x - a["src_x"] + a["mask_x"], y - source_top + mask_top
            return 0 <= mx < mask.width and 0 <= my < mask.height and mask.index(mx, my) == 1

        return transfer, foreground, (sample, background)

    def _prepare_rotated_mask_blt(self, a, arguments, foreground, background):
        transfer = self._prepare_rotated_transfer("dib_bit_blt", {**arguments, "rop": foreground})
        if a["mask"] is None or transfer is NATIVE_FAILURE:
            return transfer
        mask = read_dib(a["mask"], color_usage=a["mask_usage"], max_pixels=self.max_bitmap_pixels)
        if mask.depth != 1 or not mask.complete:
            raise InvalidOperation("Masks are complete 1-bpp DIBs")  # GDI fails the transfer.
        mask_top = (
            a["mask_y"] if mask.top_down else mask.height - a["mask_y"] - arguments.get("src_height", a["height"])
        )
        left, top = transfer.rectangle[:2]

        def sample(x, y):
            mx, my = x - left + a["mask_x"], y - top + mask_top
            return 0 <= mx < mask.width and 0 <= my < mask.height and mask.index(mx, my) == 1

        return replace(transfer, sample=sample, background_rop=background)

    def _apply_mask_blt(self, call, prepared, result):
        transfer, foreground, mask = prepared
        a = call.kwargs
        if isinstance(transfer, ParallelogramTransfer):
            self._apply_plg_blt(call, transfer, result)
        elif isinstance(transfer, SourceTransfer):
            self._painter().source_blt(
                transfer.bitmap,
                transfer.horizontal,
                transfer.vertical,
                foreground,
                mask=mask,
                pad_bounds=transfer.pad_bounds,
            )
        elif isinstance(transfer, MaskedPattern):
            self._masked_pattern(transfer, foreground)
        elif transfer is TransferAction.PATTERN:
            if self.mapping.rotated:
                self._painter().transform_pat_blt(self._prepare_pat_blt(a), foreground)
                return
            self._pat_blt(a["x"], a["y"], a["width"], a["height"], foreground)

    def _masked_pattern(self, transfer, foreground):
        """A source-less MaskBlt: each mask bit picks the foreground or background pattern ROP."""
        a, mask = transfer.arguments, transfer.mask
        painter = self._painter()
        brush = self._state.brush
        (x0, y0), (x1, y1) = self._point(a["x"], a["y"]), self._point(a["x"] + a["width"], a["y"] + a["height"])
        x0, x1 = sorted((x0, x1))
        y0, y1 = sorted((y0, y1))
        mask_top = a["mask_y"] if mask.top_down else mask.height - a["mask_y"] - (y1 - y0)
        columns = range(max(0, x0), min(self.surface.width, x1))
        for y in range(max(0, y0), min(self.surface.height, y1)):
            charge_painting(len(columns))
            for x in columns:
                mx, my = x - x0 + a["mask_x"], y - y0 + mask_top
                chosen = 0 <= mx < mask.width and 0 <= my < mask.height and mask.index(mx, my) == 1
                operation = pattern_rop2(foreground if chosen else transfer.background)
                if operation is None or not self._state.clip.contains(x, y):
                    continue
                color = painter.brush_color_at(x, y, brush, opaque=True) or (0, 0, 0)
                painter.pixel(x, y, color, operation=operation)

    def _apply_bit_blt(self, call, prepared, result):
        a = call.kwargs
        if isinstance(prepared, tuple):  # A rotated pattern parallelogram.
            self._painter().transform_pat_blt(prepared, a["rop"])
        elif isinstance(prepared, ParallelogramTransfer):
            self._apply_plg_blt(call, prepared, result)
        elif isinstance(prepared, SourceTransfer):
            self._source_blt(
                prepared.bitmap,
                prepared.horizontal,
                prepared.vertical,
                prepared.operation,
                pad_bounds=prepared.pad_bounds,
            )
        elif prepared is TransferAction.PATTERN:
            self._pat_blt(a["x"], a["y"], a["width"], a["height"], a["rop"])

    _apply_stretch_blt = _apply_bit_blt
    _apply_dib_bit_blt = _apply_bit_blt
    _apply_set_dib_to_device = _apply_bit_blt
    _apply_dib_stretch_blt = _apply_bit_blt
    _apply_stretch_dib = _apply_bit_blt

    def _apply_flood_fill(self, call, prepared, result):
        a = call.kwargs
        self._flood_fill(
            self._point(a["x"], a["y"]), self._state.palette.colorref(logical_color(a["color"])), a.get("mode", 0)
        )

    def _prepare_ext_flood_fill(self, a):
        if a["mode"] not in (FLOODFILLBORDER, FLOODFILLSURFACE):
            return NATIVE_FAILURE

    def _apply_ext_flood_fill(self, call, prepared, result):
        if prepared is not NATIVE_FAILURE:
            self._apply_flood_fill(call, prepared, result)

    def _capture_saved_state(self):
        return self._state.snapshot()

    def _restore_saved_state(self, state):
        self._state = state

    def _apply_save_dc(self, call, prepared, result):
        pass  # The execution base commits the snapshot and stack together.

    _apply_restore_dc = _apply_save_dc

    def _polygon_mask(self, contours, *, fill_mode=ALTERNATE, margin=0) -> RegionMask:
        """The pixels a polygon fill of 28.4 ``contours`` covers, as a region.

        The region stops ``margin`` pixels beyond the surface.
        """
        contours = tuple(tuple(contour) for contour in contours if contour)
        if not contours:
            return RegionMask()
        xs = [x for contour in contours for x, _ in contour]
        ys = [y for contour in contours for _, y in contour]
        bounds = (
            max(min(xs) // 16, -margin),
            max(min(ys) // 16, -margin),
            min(max(xs) // 16 + 1, self.surface.width + margin),
            min(max(ys) // 16 + 1, self.surface.height + margin),
        )
        spans = coverage_spans(contours, *bounds, fill_mode=fill_mode)
        return RegionMask.from_rectangles((start, y, end, y + 1) for y, start, end in spans)

    def _apply_intersect_clip_rect(self, call, prepared, result):
        name = call.name
        a = call.kwargs
        if self.mapping.rotated:
            if any(not -REGION_LIMIT <= a[edge] < REGION_LIMIT for edge in ("left", "top", "right", "bottom")):
                return  # The call fails.
            # Under rotation the clip rectangle becomes a filled parallelogram:
            # IntersectClipRect rounds its corners to device pixels first,
            # ExcludeClipRect keeps them in 28.4.
            corners = (
                (a["left"], a["top"]),
                (a["right"], a["top"]),
                (a["right"], a["bottom"]),
                (a["left"], a["bottom"]),
            )
            if name == "intersect_clip_rect":
                polygon = [tuple(16 * value for value in self.mapping.device_point(*point)) for point in corners]
            else:
                polygon = [self.mapping.fixed_point(*point) for point in corners]
            bounds = (0, 0, self.surface.width, self.surface.height)
            mode = 1 if name == "intersect_clip_rect" else 4
            if _too_tall((polygon,)):
                return
            mask = self._polygon_mask((polygon,), margin=CLIP_MARGIN)
            self._state.clip = self._state.clip.combine(mask, mode, bounds)
            return
        left, top = self.mapping.clip_point(a["left"], a["top"])
        right, bottom = self.mapping.clip_point(a["right"], a["bottom"])
        rectangle = (min(left, right), min(top, bottom), max(left, right), max(top, bottom))
        if name == "intersect_clip_rect":
            self._state.clip = self._state.clip.intersect(rectangle)
        else:
            self._state.clip = self._state.clip.exclude(rectangle)

    _apply_exclude_clip_rect = _apply_intersect_clip_rect

    def _apply_offset_clip_region(self, call, prepared, result):
        a = call.kwargs
        dx, dy = self.mapping.clip_displacement(a["x"], a["y"])
        if self.mapping.rotated:
            # The logical offset is mapped by the transform's linear part and rounded.
            m11, m12, m21, m22 = self.mapping.device_world[:4]
            dx, dy = (_round_half_away(value) for value in (a["x"] * m11 + a["y"] * m21, a["x"] * m12 + a["y"] * m22))
        self._state.clip = self._state.clip.offset(dx, dy)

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
        if region is not None and self.mapping.rotated:
            # The region's outline is transformed and filled as a polygon.
            loops = region_outlines(region.rectangles())
            contours = tuple([self.mapping.fixed_point(*point) for point in loop] for loop in loops)
            if _too_tall(contours):
                return
            mask = self._polygon_mask(contours)
            if name == "frame_region":
                mask = self._rotated_frame(contours, mask, abs(a["width"]), abs(a["height"]))
            brush = self._region_brush(a["brush"]) if "brush" in a else self._state.brush
            for left, top, right, bottom in mask.rectangles():
                if name == "invert_region":
                    for y in range(max(0, top), min(self.surface.height, bottom)):
                        painter.span(y, left, right, (0, 0, 0), operation=R2_NOT)
                else:
                    painter.fill_box(left, top, right, bottom, brush)
            return
        if region is not None:
            edges = (region.bands[0][0], region.bands[-1][1]) if region.bands else ()
            unmapped = self.mapping.linear_scale == (1, 1) and self.mapping.fixed_point(0, 0) == (0, 0)
            if not unmapped and _too_tall(([self.mapping.fixed_point(0, y) for y in edges],)):
                return  # An unmapped region is drawn as it is, without a path.
            if name == "frame_region":
                region = region.frame(
                    *frame_footprint(
                        a["width"],
                        a["height"],
                        *self.mapping.linear_scale,
                    ),
                    point=self._region_point,
                )
            else:
                region = region.transformed(self._region_point)
            brush = self._region_brush(a["brush"]) if "brush" in a else self._state.brush
            for left, top, right, bottom in region.rectangles():
                if name == "invert_region":
                    for y in range(max(0, top), min(self.surface.height, bottom)):
                        painter.span(y, left, right, (0, 0, 0), operation=R2_NOT)
                else:
                    painter.fill_box(left, top, right, bottom, brush)

    def _rotated_frame(self, contours, mask, width, height) -> RegionMask:
        """FrameRgn as native GDI draws it: the region's widened outline within the region.

        The outline is widened by a geometric pen with mitred joins and the DC's
        miter limit, twice the larger frame size wide, whose world transform
        squeezes the smaller axis by the sizes' ratio: an ellipse of twice
        the frame sizes in logical units. Its winding fill is intersected with
        the region.
        """
        width, height = wrapped_frame(width, height)
        if width < 1 or height < 1:
            return RegionMask()
        m11, m12, m21, m22, dx, dy = self.mapping.device_world
        ratio = float32(float32(2 * min(width, height)) / float32(2 * max(width, height)))
        if 2 * width < 2 * height:
            m11, m12 = float32(ratio * m11), float32(ratio * m12)
        else:
            m21, m22 = float32(ratio * m21), float32(ratio * m22)
        mapping = replace(self.mapping, world=(m11, m12, m21, m22, dx, dy))
        pen = Pen((0, 0, 0), 2 * max(width, height), PS_SOLID, geometric=True, cap=0, join=2)
        painter = RasterPainter(self.surface, replace(self._state, pen=pen, mapping=mapping))
        figures = tuple(DevicePath.polyline(contour + contour[:1], closed=True) for contour in contours)
        outlines = tuple(painter.widened_outlines(figures))
        frame = self._polygon_mask(outlines, fill_mode=WINDING)
        return frame.intersection(mask)

    _apply_paint_region = _apply_fill_region
    _apply_invert_region = _apply_fill_region
    _apply_frame_region = _apply_fill_region

    def _apply_rectangle(self, call, prepared, result):
        """Rectangle, and the calls that draw in a box as it does: ellipses, arcs, chords, pies and rounded boxes."""
        name, a = call.name, call.kwargs
        painter = self._painter()
        pen = painter.realized_pen
        # Native EBOX decrements RTL logical X edges before transforming.
        # Rectangle's wide-pen path enters EBOX after its own decrement.
        shift = int(self.mapping.rtl) * (1 + (name == "rectangle" and not pen.cosmetic))
        advanced = self.mapping.graphics_mode == GM_ADVANCED
        box = self._advanced_box(name, a, pen) if advanced else self._compatible_box(name, a, shift)
        # In GM_COMPATIBLE an ExtCreatePen pen draws the far edges of an ellipse's box, and a
        # geometric one those of a rectangle's, which CreatePen pens and paths leave out.
        far = self._state.pen.geometric or (name == "ellipse" and self._state.pen.cosmetic)
        if advanced or (far and name in ("rectangle", "ellipse") and not self._state.recording_path):
            box = replace(box, right=box.right + 1, bottom=box.bottom + 1)
        if box.right <= box.left or box.bottom <= box.top:
            return
        bounds, covered = box.advanced, False
        if self._state.pen.style == PS_INSIDEFRAME and not pen.cosmetic:
            covered, inset = inside_frame_bounds(
                (a["left"], a["top"], a["right"], a["bottom"]),
                box.pixels,
                self._state.pen.width,
                self.mapping.linear_scale,
            )
            if box.advanced is None:
                # GM_ADVANCED boxes were inset at their transformed corners.
                bounds = inset
            if covered and name in {"arc", "chord", "pie"}:
                return
        plain = name == "rectangle"
        if plain and not box.corners and not self._state.recording_path and self._draw_wrapped(painter, box):
            return
        if plain:
            path = self._rectangle_path(box, bounds, pen)
        elif name == "ellipse":
            path = self._ellipse_path(box, bounds)
        elif name == "round_rect":
            path, plain = self._round_rect_path(a, box, bounds)
        else:
            path = self._arc_path(name, a, box, bounds, shift)
        if self._state.recording_path:
            # A path keeps the box an inside-frame pen would fill.
            self._record_figure(path if name == "arc" else replace(path, closed=True))
        elif _overflows((path,)):
            return
        elif covered:
            for x, y in painter.contour_pixels((path.vertices,)):
                painter.pen_pixel(x, y)
        elif name == "rectangle" and self._draws_hairline(box, pen):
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

    def _advanced_box(self, name, a, pen) -> ShapeBox:
        """The box of a GM_ADVANCED call.

        Its paths use the transformed 28.4 box itself, lower-right inclusive.
        The integer box takes the ceiling of each edge. The logical box is
        normalized before it is transformed.
        """
        logical_left, logical_right = sorted((a["left"], a["right"]))
        logical_top, logical_bottom = sorted((a["top"], a["bottom"]))
        # Native maps three corners, in this order, and reflects the fourth through them.
        rt, lt, lb = self.mapping.fixed_points(
            ((logical_right, logical_top), (logical_left, logical_top), (logical_left, logical_bottom))
        )
        width = self._state.pen.width
        covered = width > min(logical_right - logical_left, logical_bottom - logical_top)
        if self._state.pen.style == PS_INSIDEFRAME and not pen.cosmetic and not covered:
            lt, rt, lb = self.mapping.inside_frame_corners(lt, rt, lb, width)
        if self._state.pen.style == PS_NULL and name != "rectangle":
            lt, rt, lb = null_pen_corners(lt, rt, lb)
        rb = (rt[0] + lb[0] - lt[0], rt[1] + lb[1] - lt[1])
        corners = (lt, rt, rb, lb) if self.mapping.rotated else None
        xs, ys = zip(*(corners or (lt, rb)), strict=True)
        bounds = min(xs), min(ys), max(xs), max(ys)
        return ShapeBox(*((value + 15) // 16 for value in bounds), bounds, (*lt, *rb), corners)

    def _compatible_box(self, name, a, shift) -> ShapeBox:
        """The box of a GM_COMPATIBLE call, its logical edges moved left by ``shift``."""
        left, top = self._point(a["left"] - shift, a["top"])
        right, bottom = self._point(a["right"] - shift, a["bottom"])
        backward = False
        if name != "rectangle":
            # Curves are built from the 28.4 box, inclusive at the far
            # edges, whose 32-bit values wrap.
            left, top = (_int32(value * 16) >> 4 for value in (left, top))
            right, bottom = ((_int32((value - 1) * 16) >> 4) + 1 for value in (right, bottom))
            # A box the wrap reverses builds its curve reversed.
            backward = right < left
        left, right = sorted((left, right))
        top, bottom = sorted((top, bottom))
        return ShapeBox(left, top, right, bottom, backward=backward)

    def _draw_wrapped(self, painter, box) -> bool:
        """Draw a rectangle whose 28.4 box overflows, and whether it did.

        The outline runs through the 32-bit 28.4 box, which wraps: when that
        overflows or turns the box over, a unit transform (whose integer box
        survives) fills only the interior inside the outline, and any other
        draws nothing; when it merely wraps, the outline is drawn where it
        wrapped to.
        """
        left, top, right, bottom = box.pixels
        exact = box.advanced or tuple(value * 16 for value in (left, top, right - 1, bottom - 1))
        edges = tuple(_int32(value) for value in exact)
        overflows = edges[2] - edges[0] > 0x7FFFFFFF or edges[3] - edges[1] > 0x7FFFFFFF
        turned = overflows or edges[0] > edges[2] or edges[1] > edges[3]
        if not turned and exact == edges:
            return False
        if turned and not self.mapping.translation_only:
            return True
        if self._state.brush.style != BS_NULL and right - left > 2 and bottom - top > 2:
            interior = ((left + 1) * 16, (top + 1) * 16, (right - 1) * 16, (bottom - 1) * 16)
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
            and not state.pen.pattern
            and state.rop2 == R2_COPYPEN
            and state.brush.style in (BS_NULL, BS_SOLID)
            and box.right - box.left > 1
            and box.bottom - box.top > 1
        )

    def _rectangle_path(self, box, bounds, pen) -> DevicePath:
        # Hairline rectangles use the integer box, except in paths.
        if not bounds or pen.cosmetic and box.advanced and not self._state.recording_path:
            left, top, right, bottom = box.pixels
            bounds = left * 16, top * 16, (right - 1) * 16, (bottom - 1) * 16
        # GM_ADVANCED walks the logical box, so a mirroring transform turns the walk.
        x0, y0, x1, y1 = box.oriented if bounds is box.advanced else bounds
        lt, rt, rb, lb = box.corners or ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
        # AD_CLOCKWISE walks the box from its other side, as a right-to-left layout does.
        clockwise = self.mapping.rtl != (self._state.arc_direction == 2)
        return DevicePath.polyline((rb, lb, lt, rt) if clockwise else (rt, lt, lb, rb), closed=True)

    def _ellipse_path(self, box, bounds) -> DevicePath:
        if box.corners:
            return DevicePath(corner_ellipse_cubics(box.corners), closed=True)
        if box.advanced is not None and bounds is box.advanced:
            return DevicePath(advanced_ellipse_cubics(*box.oriented), closed=True)
        commands = ellipse_cubics(
            *box.pixels,
            null_pen=self._state.pen.style == PS_NULL,
            drawing_bounds=bounds,
            clockwise=self.mapping.rtl,
        )
        if box.backward:
            mirror = (box.left + box.right - 1) * 16
            commands = tuple(tuple((mirror - x, y) for x, y in command) for command in commands)
        return DevicePath(commands, closed=True)

    def _round_rect_path(self, a, box, bounds) -> tuple[DevicePath, bool]:
        """A rounded box, and whether it draws as a plain one."""
        advanced = box.advanced is not None and bounds is box.advanced
        # Corner proportions are established before integer device
        # mapping, just like arc radial directions.
        # A box with no logical width or height draws as the plain box.
        logical_width, logical_height = abs(a["right"] - a["left"]), abs(a["bottom"] - a["top"])
        across, down = box.right - box.left, box.bottom - box.top
        width = Fraction(abs(a["ellipse_width"]) * across, logical_width) if logical_width else 0
        height = Fraction(abs(a["ellipse_height"]) * down, logical_height) if logical_height else 0
        path = round_rect_figure(
            *box.pixels,
            width,
            height,
            null_pen=self._state.pen.style == PS_NULL,
            drawing_bounds=box.oriented if advanced else bounds,
            clockwise=self.mapping.rtl,
            advanced=advanced,
            corners=box.corners,
        )
        return path, not width or not height

    def _arc_path(self, name, a, box, bounds, shift) -> DevicePath:
        advanced = box.advanced is not None and bounds is box.advanced
        closure = "open" if name == "arc" else name
        if advanced and self._state.arc_direction == 2:
            return self._advanced_arc(
                (a["left"], a["top"], a["right"], a["bottom"]),
                (a["start_x"], a["start_y"]),
                (a["end_x"], a["end_y"]),
                closure=closure,
                inside_frame=True,
            )
        # GM_COMPATIBLE arcs run counterclockwise in device space, so
        # a mirroring mapping reflects the radials; GM_ADVANCED arcs
        # run counterclockwise in world space.
        sx, sy = (1, 1) if advanced else (1 if value >= 0 else -1 for value in self.mapping.linear_scale)
        x0, x1 = sorted((sx * (a["left"] - shift), sx * (a["right"] - shift)))
        y0, y1 = sorted((sy * a["top"], sy * a["bottom"]))
        return arc_figure(
            *box.pixels,
            (sx * a["start_x"], sy * a["start_y"]),
            (sx * a["end_x"], sy * a["end_y"]),
            closure=closure,
            null_pen=self._state.pen.style == PS_NULL,
            drawing_bounds=box.oriented if advanced else bounds,
            radial_bounds=(x0, y0, x1, y1),
            # AD_CLOCKWISE reverses a GM_COMPATIBLE arc in device space.
            clockwise=self.mapping.rtl != (not advanced and self._state.arc_direction == 2),
            advanced=advanced,
            corners=box.corners,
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

    def _prepare_device_transfer(self, args):
        return self._transfer_preparation().prepare_device(args)

    def _prepare_legacy_transfer(self, name, args):
        return self._transfer_preparation().prepare_legacy(name, args)

    def _prepare_transfer(self, name, args):
        return self._transfer_preparation().prepare_dib(name, args)

    def _painter(self):
        return RasterPainter(self.surface, self._state)

    def _source_blt(self, bitmap, horizontal, vertical, operation, *, pad_bounds=None):
        self._painter().source_blt(bitmap, horizontal, vertical, operation, pad_bounds=pad_bounds)

    def _pat_blt(self, x, y, width, height, rop):
        self._painter().pat_blt(x, y, width, height, rop)

    def _flood_fill(self, seed, color, mode):
        self._painter().flood_fill(seed, color, mode)

    def _text_preparation(self):
        return TextPreparation(self._state, self.fonts, self.max_bitmap_pixels, self._font_xform)

    def _prepare_text(self, args):
        return self._text_preparation().prepare(args)

    def measure_text(self, args):
        """What a recording DC derives from text output; see ``TextPreparation.measure``."""
        return self._text_preparation().measure(args)

    def _apply_set_font_xform(self, call, prepared, result):
        # A DC field, not saved by SaveDC: playback sets and clears it per record.
        a = call.kwargs
        self._font_xform = None if a["x_scale"] is None else (float32(a["x_scale"]), float32(a["y_scale"]))

    def _draw_text(self, layout, rectangle, options):
        if isinstance(rectangle, TurnedRectangle) and options & (ETO_OPAQUE | ETO_CLIPPED):
            # The parallelogram is filled by winding, or becomes a region that
            # clips the run and its opaque box for the call.
            spans = list(self._painter().contour_spans((rectangle.corners,), fill_mode=WINDING))
            clip = self._state.clip
            if options & ETO_CLIPPED:
                region = RegionMask.from_rectangles((start, y, end, y + 1) for y, start, end in spans)
                self._state.clip = clip.combine(region, 1, (0, 0, self.surface.width, self.surface.height))
                options &= ~ETO_CLIPPED
            elif options & ETO_OPAQUE:
                painter = self._painter()
                for y, start, end in spans:
                    painter.span(y, start, end, self._state.background_color, operation=R2_COPYPEN)
                options &= ~ETO_OPAQUE
            try:
                self._draw_text(layout, tuple(rectangle), options)
            finally:
                self._state.clip = clip
            return
        painter = self._painter()
        painter.text(layout, rectangle, options)
        if layout.position is not None:
            self._state.position = layout.position
            self._state.device_position = None
            # A position set without its 28.4 point starts the next run afresh.
            self._state.text_position = (
                None if layout.fixed_position is None else (layout.position, layout.fixed_position)
            )
        painter.decorations(layout, rectangle, options)

    def _pixel(self, x, y, color, *, operation=None):
        self._painter().pixel(x, y, color, operation=operation)

    def _line(self, start: tuple[int, int], end: tuple[int, int]) -> None:
        self._stroke_path(DevicePath.polyline([(start[0] * 16, start[1] * 16), (end[0] * 16, end[1] * 16)]))

    def _stroke_path(self, path, *, miter=False, extend=False):
        """Stroke, or while recording a path add ``path`` as a figure.

        ``extend`` continues the open figure that ends where ``path`` starts,
        as LineTo and the other current-position calls do.
        """
        if self._state.recording_path:
            self._record_figure(path, extend=extend)
            return
        if _overflows((path,)):
            return
        self._painter().stroke_path(path, miter=miter)

    def _record_figure(self, path, *, extend=False):
        if not path.commands:
            return
        figures = list(self._state.path or ())
        if extend and figures and not figures[-1][1] and figures[-1][0][-1][-1] == path.commands[0][0]:
            figures[-1] = (figures[-1][0] + path.commands, path.closed)
        else:
            figures.append((path.commands, path.closed))
        self._state.path = tuple(figures)

    def _stroke_fragments(self, paths, *, miter=False):
        return self._painter().stroke_fragments(paths, miter=miter)

    def _paint_polygons(self, paths, *, miter=False, reserve_outline=False, brush=None):
        if self._state.recording_path:
            for path in paths:
                self._record_figure(replace(path, closed=True))
            return
        if _overflows(paths):
            return
        self._painter().paint_polygons(paths, miter=miter, reserve_outline=reserve_outline, brush=brush)

    def _path_figures(self, *, close):
        """The recorded figures as device paths, explicitly closed when ``close``."""
        result = []
        for commands, closed in self._state.path or ():
            start, end = commands[0][0], commands[-1][-1]
            if (close or closed) and start != end:
                commands = (*commands, (end, start))
            result.append(DevicePath(commands, closed=close or closed))
        return tuple(result)

    def _apply_begin_path(self, call, prepared, result):
        self._state.path, self._state.recording_path = (), True

    def _apply_end_path(self, call, prepared, result):
        self._state.recording_path = False

    def _apply_abort_path(self, call, prepared, result):
        self._state.path, self._state.recording_path = None, False

    def _apply_close_figure(self, call, prepared, result):
        figures = list(self._state.path or ())
        if self._state.recording_path and figures and not figures[-1][1]:
            commands, _ = figures[-1]
            start, end = commands[0][0], commands[-1][-1]
            figures[-1] = ((*commands, (end, start)) if start != end else commands, True)
            self._state.path = tuple(figures)

    def _completed_path(self):
        """Path operations fail natively, drawing nothing, without a completed path."""
        return not self._state.recording_path and self._state.path is not None

    def _apply_fill_path(self, call, prepared, result):
        if not self._completed_path():
            return
        figures = self._path_figures(close=True)
        self._state.path = None
        unpenned = replace(self._state, pen=Pen((0, 0, 0), 0, PS_NULL))
        RasterPainter(self.surface, unpenned).paint_polygons(figures)

    def _apply_stroke_path(self, call, prepared, result):
        if not self._completed_path():
            return
        figures = self._path_figures(close=False)
        self._state.path = None
        painter = self._painter()
        for figure in figures:
            painter.stroke_path(figure)

    def _apply_stroke_and_fill_path(self, call, prepared, result):
        if not self._completed_path():
            return
        figures = self._path_figures(close=True)
        self._state.path = None
        self._painter().paint_polygons(figures)

    def _apply_flatten_path(self, call, prepared, result):
        if not self._completed_path():
            return
        figures = []
        for commands, closed in self._state.path:
            flat = DevicePath(commands).flattened()
            figures.append((flat.commands, closed))
        self._state.path = tuple(figures)

    def _apply_widen_path(self, call, prepared, result):
        # A cosmetic ExtCreatePen pen fails, keeping the path. CreatePen
        # styles are ignored: a styled pen widens as the solid pen does.
        if not self._completed_path() or self._state.pen.cosmetic:
            return
        # Each figure, flattened, becomes the closed outlines its pen strokes.
        outlines = self._painter().widened_outlines(self._path_figures(close=False))
        charge_geometry_points(sum(map(len, outlines)))
        self._state.path = tuple(
            (DevicePath.polyline(outline, closed=True).commands, True) for outline in outlines if outline
        )

    def _prepare_select_clip_path(self, a):
        if a["mode"] not in range(1, 6):
            raise InvalidOperation(f"Region mode {a['mode']}")

    def _apply_select_clip_path(self, call, prepared, result):
        if not self._completed_path():
            return
        figures = self._path_figures(close=True)
        self._state.path = None
        if not figures:
            return  # A path without figures makes no region; the clip is kept.
        spans = self._painter().contour_spans(
            tuple(figure.flattened().vertices for figure in figures), fill_mode=self._state.polygon_fill_mode
        )
        region = RegionMask.from_rectangles((start, y, end, y + 1) for y, start, end in spans)
        if call.kwargs["mode"] == 5:
            self._state.clip = self._state.clip.select(region)
        else:
            bounds = (0, 0, self.surface.width, self.surface.height)
            self._state.clip = self._state.clip.combine(region, call.kwargs["mode"], bounds)
