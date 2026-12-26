"""Selected drawing objects and the state retained by SaveDC."""

import struct
from copy import copy
from dataclasses import dataclass, field, replace
from itertools import islice

from .bitmap import DIBLayout, IndexedBitmap, RGBBitmap, read_pattern_dib
from .bitmap16 import read_bitmap16
from .budget import hold_memory
from .clip import ClipRegion, Region, RegionMask, outline_region, too_far
from .color_adjustment import NEUTRAL, ColorAdjustment
from .constants import (
    AD_CLOCKWISE,
    AD_COUNTERCLOCKWISE,
    ALTERNATE,
    BLACK_PEN,
    BLACKONWHITE,
    BS_DIBPATTERN,
    BS_DIBPATTERNPT,
    BS_HATCHED,
    BS_NULL,
    BS_PATTERN,
    BS_SOLID,
    COLORONCOLOR,
    DC_PEN,
    GM_ADVANCED,
    GM_COMPATIBLE,
    HALFTONE,
    LAYOUT_ORIENTATIONMASK,
    LAYOUT_RTL,
    MM_ANISOTROPIC,
    MM_ISOTROPIC,
    MM_TEXT,
    NULL_PEN,
    OPAQUE,
    PS_ALTERNATE,
    PS_DASH,
    PS_DASHDOTDOT,
    PS_INSIDEFRAME,
    PS_NULL,
    PS_SOLID,
    PS_USERSTYLE,
    R2_COPYPEN,
    TA_UPDATECP,
    WHITE_PEN,
    WHITEONBLACK,
    WINDING,
)
from .geometry import DevicePath
from .limits import PATH_POINT_BYTES
from .mapping import IDENTITY_TRANSFORM, Mapping
from .numeric import float32, int32
from .objects import FontRequest
from .palette import DEVICE_COLORS, LogicalPalette, PaletteIndex, logical_color
from .position import CurrentPosition
from .stroke import PenGeometry, is_hairline, realize_pen, realize_transformed_pen, stroke_reach
from .transfer import accepts_pattern, monochrome_pattern
from .widen import CAP_ROUND, CAP_SQUARE, JOIN_ROUND, PenShape
from .world import MWT_SET, modified


@dataclass(frozen=True)
class Pen:
    color: tuple[int, int, int] | PaletteIndex
    width: int = 1
    style: int = PS_SOLID
    # ExtCreatePen geometric pens choose their end cap and join (PS_ENDCAP_*
    # and PS_JOIN_* indices). CreatePen pens are never geometric.
    geometric: bool = False
    cap: int = 0
    join: int = 0
    # Extended styles as alternating dash and gap lengths: logical units for
    # geometric pens, device pixels for cosmetic pens. Empty is unstyled.
    pattern: tuple = ()
    # A hatched or pattern brush that fills a geometric pen's footprint.
    brush: "Brush | None" = None
    # An ExtCreatePen PS_COSMETIC pen, which WidenPath cannot widen.
    cosmetic: bool = False

    @property
    def styled(self) -> bool:
        """Whether its lines are dashed, by a pattern or a CreatePen style. A wide CreatePen pen draws them solid."""
        return bool(self.pattern) or self.style in range(PS_DASH, PS_DASHDOTDOT + 1)


STOCK_PENS = {
    WHITE_PEN: Pen((255, 255, 255), 0),
    BLACK_PEN: Pen((0, 0, 0), 0),  # A new DC has it selected.
    NULL_PEN: Pen((0, 0, 0), 0, PS_NULL),
    DC_PEN: Pen((0, 0, 0), 0),
}


@dataclass(frozen=True)
class Brush:
    color: tuple[int, int, int] | PaletteIndex
    style: int = BS_SOLID
    hatch: int = 0
    pattern: RGBBitmap | IndexedBitmap | DIBLayout | None = None
    monochrome: bool = False
    realizable: bool = True


# Geometric predefined styles, in multiples of the pen width.
GEOMETRIC_DASHES = {1: (3, 1), 2: (1, 1), 3: (3, 1, 1, 1), 4: (3, 1, 1, 1, 1, 1)}


LOGCOLORSPACEA_SIZE, LOGCOLORSPACEW_SIZE = 328, 588
COLOR_SPACES = 0, 0x73524742, 0x57696E20  # LCS_CALIBRATED_RGB, LCS_sRGB, LCS_WINDOWS_COLOR_SPACE
PATTERN_STYLES = BS_PATTERN, BS_DIBPATTERN, BS_DIBPATTERNPT


def ext_pen_created(a) -> bool:
    """Whether ExtCreatePen makes a pen of these arguments; otherwise it returns NULL.

    It needs known style bits, a user style exactly when one is given, and a
    brush it can hold: a cosmetic pen a solid one and no inside frame, unless
    its lines are not drawn; a geometric pen no alternate style, and a
    positive width unless solid. Whether a pattern's bitmap makes a brush is
    decided apart.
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
        least, total = (0 if kind else 1), int32(sum(entries))
        if min(entries) < least or total <= 0 or not kind and total >= 0x4000:
            return False
    brush_style = a["brush_style"]
    if brush_style not in (BS_SOLID, BS_NULL, BS_HATCHED, *PATTERN_STYLES):
        return False
    if brush_style in PATTERN_STYLES and a["bitmap"] is None:
        return False
    if not kind:
        return line_style == PS_NULL or brush_style == BS_SOLID and line_style != PS_INSIDEFRAME
    return line_style != PS_ALTERNATE and (a["width"] > 0 or line_style == PS_SOLID)


def brush_created(a) -> bool:
    """Whether CreateBrushIndirect makes a brush of these arguments; otherwise it returns NULL.

    Bitmap brushes need a bitmap handle a LOGBRUSH cannot carry here, other
    styles are unknown, and GDI has twelve hatches: creation fails.
    """
    return a["style"] in (BS_SOLID, BS_NULL) or a["style"] == BS_HATCHED and a["hatch"] in range(12)


def color_space_created(data: bytes) -> bool:
    """Whether CreateColorSpace makes a colour space of this LOGCOLORSPACE; otherwise it returns NULL.

    It fails too if the profile that a calibrated one can name isn't there, which is not known here.
    """
    if len(data) not in (LOGCOLORSPACEA_SIZE, LOGCOLORSPACEW_SIZE):
        return False
    signature, version, size, kind = struct.unpack_from("<4I", data)
    return (signature, version, size) == (0x50534F43, 0x400, len(data)) and kind in COLOR_SPACES


def _draws_hairline(width: int, geometric: bool, mapping: Mapping) -> bool:
    return not geometric and is_hairline(width, mapping)


def _pen_outline(width: int, geometric: bool, mapping: Mapping) -> PenGeometry:
    if mapping.rotated:
        pen = realize_transformed_pen(width, mapping, geometric=geometric)
    else:
        pen = realize_pen(width, *mapping.linear_scale, hairline=_draws_hairline(width, geometric, mapping))
    # Geometric pens are widened even below the cosmetic hairline width.
    return replace(pen, cosmetic=False) if geometric else pen


def _pen_shape(width: int, geometric: bool, cap: int, join: int, miter_limit: float, mapping: Mapping) -> PenShape:
    return PenShape(
        mapping.kept(_pen_outline, width, geometric),
        tuple(map(float, mapping.linear_scale)),
        cap,
        join,
        miter_limit,
        tuple(map(float, mapping.device_world[:4])) if mapping.rotated else None,
        width,
    )


def _stroke_reach(width: int, square: bool, miter_limit: float | None, mapping: Mapping) -> tuple[int, int] | None:
    return stroke_reach(width, mapping, square=square, miter_limit=miter_limit)


def pen_style(style: int) -> int:
    """The style that CreatePen gives a pen: a solid one for those that it doesn't know, as with join or cap bits."""
    return style if style in range(PS_SOLID, PS_INSIDEFRAME + 1) else PS_SOLID


def make_pen(a) -> Pen:
    """The pen CreatePenIndirect makes of these arguments."""
    # Normalize the realized object only; preserve the requested call.
    return Pen(logical_color(a["color"]), abs(a["width"]), pen_style(a["style"]))


def make_ext_pen(a, palette, max_pixels) -> Pen | None:
    """The pen ExtCreatePen makes of these arguments, or None where it fails."""
    if not ext_pen_created(a):
        return None  # ExtCreatePen fails: a null object.
    style = a["style"]
    kind, line_style = style & 0x000F0000, style & 0x0F
    cap, join = (style >> 8) & 0x0F, (style >> 12) & 0x0F
    entries = tuple(a["entries"])
    color = logical_color(a["color"])
    brush = None
    if a["brush_style"] == BS_HATCHED:
        brush = make_brush({"style": BS_HATCHED, "color": a["color"], "hatch": a["hatch"]})
    elif a["brush_style"] in PATTERN_STYLES:
        # The LOGBRUSH colour of a DIB pattern pen is its colour usage.
        brush_style = BS_PATTERN if a["brush_style"] == BS_PATTERN else BS_DIBPATTERN
        arguments = {"style": brush_style, "color_usage": a["color"], "bitmap": a["bitmap"]}
        brush = make_dib_pattern_brush(arguments, palette, max_pixels)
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


def make_brush(a) -> Brush | None:
    """The brush CreateBrushIndirect makes of these arguments, or None where it fails."""
    if not brush_created(a):
        return None
    if a["style"] == BS_HATCHED and a["hatch"] in (6, 7):
        return Brush(logical_color(a["color"]))  # GDI's internal solid and dithered hatches.
    return Brush(logical_color(a["color"]), a["style"], a["hatch"])


def make_pattern_brush(a, max_pixels) -> Brush | None:
    """The brush of a device bitmap, or None where GDI makes none."""
    layout = read_bitmap16(a["bitmap"], native_pattern=True, max_pixels=max_pixels)
    if layout.device is None:
        return None  # CreateBitmap fails, so no brush is created.
    # A DDB keeps its device format. Only monochrome, the default
    # indexed device palette, and matching RGB32 realize on this DC.
    bitmap = layout.device_bitmap()
    pattern = None
    if bitmap.depth in (1, 8, 32):
        pattern = bitmap.decode(colors=DEVICE_COLORS if bitmap.depth == 8 else None)
    return Brush(
        (0, 0, 0),
        style=BS_PATTERN,
        pattern=pattern,
        monochrome=bitmap.depth == 1,
        realizable=pattern is not None,
    )


def make_dib_pattern_brush(a, palette, max_pixels) -> Brush | None:
    """The brush of a DIB, its colours those of the selected ``palette``, or None where GDI makes none."""
    legacy = a["style"] == BS_PATTERN  # Made through a monochrome bitmap.
    usage = 0 if legacy else a["color_usage"]
    layout = read_pattern_dib(a["bitmap"], color_usage=usage, max_pixels=max_pixels)
    if legacy:
        pattern = monochrome_pattern(layout)
        return Brush((0, 0, 0), style=BS_PATTERN, pattern=pattern, monochrome=True) if pattern is not None else None
    pattern = layout.source(palette=palette.colors()) if accepts_pattern(layout) else None
    if pattern is not None and layout.color_usage == 1 and layout.depth <= 8:
        # Validate the packed samples now, but retain their palette
        # references. Pattern colours are realized against the drawing
        # DC, including subsequent palette edits and selections.
        pattern = layout
    if pattern is None and layout.color_usage == 2 and accepts_pattern(replace(layout, color_usage=0)):
        # Only a 32-bit DIB_PAL_INDICES pattern draws on the RGB device;
        # one of any other depth is created as an RGB one would be, but paints nothing.
        return Brush((0, 0, 0), style=BS_PATTERN, realizable=False)
    return Brush((0, 0, 0), style=BS_PATTERN, pattern=pattern) if pattern is not None else None


@dataclass(frozen=True)
class TextState:
    """Logical font, alignment and spacing retained by SaveDC/RestoreDC."""

    alignment: int = 0
    character_extra: int = 0
    justification: tuple[int, int] = (0, 0)
    mapper_flags: int = 0
    font: FontRequest | None = None  # None uses the caller's configured default, if any.


class RecordedPath:
    """The figures of a DC path, each its device commands and whether it is closed.

    A path never changes: adding to it makes another. The two share one list
    of pieces and each reads only as many as it has, so a long path grows
    without copying it, and one that SaveDC kept stays as it was.
    """

    def __init__(self, figures=()):
        # The last item of a piece is whether it continues the figure of the piece before.
        self._pieces = [(tuple(commands), closed, False) for commands, closed in figures]
        self._length = len(self._pieces)
        self._bytes = sum(_path_bytes(commands) for commands, _, _ in self._pieces)

    def __bool__(self):
        return self._length > 0

    def __eq__(self, other):
        return tuple(self) == tuple(other) if isinstance(other, RecordedPath) else NotImplemented

    def __iter__(self):
        figure, closed = [], False
        for commands, piece_closed, continues in islice(self._pieces, self._length):
            if figure and not continues:
                yield tuple(figure), closed
                figure = []
            figure += commands
            closed = piece_closed
        if figure:
            yield tuple(figure), closed

    def added(self, commands, closed, *, extend=False):
        """With a figure, which ``extend`` joins to an open one that ends where it starts."""
        if not commands:
            return self
        last, last_closed, _ = self._pieces[self._length - 1] if self else ((), True, False)
        return self._with(commands, closed, extend and not last_closed and last[-1][-1] == commands[0][0])

    def with_closed_figure(self):
        """With the open figure closed, by a line if it does not end where it starts."""
        if not self or self._pieces[self._length - 1][1]:
            return self
        first = self._length - 1
        end = self._pieces[first][0][-1][-1]
        while self._pieces[first][2]:
            first -= 1
        start = self._pieces[first][0][0][0]
        return self._with(((end, start),) if start != end else (), True, True)

    def _with(self, *piece):
        path = RecordedPath()
        # Another path may have gone on from this one, after RestoreDC: then the rest of the list is not ours.
        path._pieces = self._pieces if len(self._pieces) == self._length else self._pieces[: self._length]
        path._pieces.append(piece)
        path._length = self._length + 1
        path._bytes = self._bytes + _path_bytes(piece[0])
        hold_memory(path._bytes)
        return path


def _path_bytes(commands) -> int:
    """About how much memory lines or curves take in a path."""
    return PATH_POINT_BYTES * (1 + (len(commands) * len(commands[0]) if commands else 0))


# The calls that only change the DC's state. ``DrawingState`` has a method for
# each, with the call's arguments, which returns whether it took effect: GDI
# fails one it does not accept and leaves the DC as it was.
STATE_CALLS = frozenset(
    (
        "set_map_mode",
        "set_window_origin",
        "set_viewport_origin",
        "offset_window_origin",
        "offset_viewport_origin",
        "set_window_extent",
        "set_viewport_extent",
        "scale_window_extent",
        "scale_viewport_extent",
        "set_layout",
        "set_graphics_mode",
        "set_world_transform",
        "modify_world_transform",
        "set_polygon_fill_mode",
        "set_rop2",
        "set_stretch_mode",
        "set_color_adjustment",
        "set_background_mode",
        "set_background_color",
        "set_text_color",
        "set_text_alignment",
        "set_text_justification",
        "set_text_character_extra",
        "set_mapper_flags",
        "set_arc_direction",
        "set_miter_limit",
        "set_brush_origin",
    )
)

BOX_SHAPES = frozenset(("rectangle", "ellipse", "round_rect", "arc", "arc_to", "chord", "pie"))
# Shapes that GDI draws as paths whatever the pen, unlike Arc, Chord and Pie.
PATH_SHAPES = frozenset(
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
TEXT_CALLS = frozenset(("text_out", "ext_text_out"))
# Calls that stroke with the pen.
PEN_CALLS = BOX_SHAPES | {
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
TRANSFORM_CALLS = (PEN_CALLS - {"arc_to"}) | {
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


@dataclass
class DrawingState:
    """Live DC state, also used for snapshots of its selected objects.

    The one place that changes it for a state call, on a DC that draws and on
    one that records: see ``STATE_CALLS``.

    Snapshotting copies the mutable mapping. Immutable pens, brushes, clips
    and text settings retain their identity. Palettes deliberately remain
    shared: their entries belong to the object, not to the saved DC.
    Images, font caches and handle allocation are owned by the context.
    """

    mapping: Mapping
    pen: Pen = STOCK_PENS[BLACK_PEN]
    brush: Brush = field(default_factory=lambda: Brush((255, 255, 255)))
    current: CurrentPosition = CurrentPosition()
    # Whether a call changed the transform and none has used it since: until
    # then the current position stands as the old transform left it. Nothing
    # has used the transform of a new DC either, but for one that records.
    transform_changed: bool = True
    # The mapping GDI last inverted. Few calls do.
    inverted: Mapping | None = None
    # The pen that drawing last used. A new one uses the transform too.
    drawn_pen: object = None
    # Each font that text was drawn in, with what turned it into pixels. RestoreDC doesn't bring an older set back.
    realized_fonts: set = field(default_factory=set)
    recording = False  # Whether this is the DC of a metafile that is being recorded.
    # The pen lines were last drawn with and how far, in pixels, they have
    # come along its style, from where the next LineTo or other *To call
    # carries on. Another pen, MoveTo or a new scale starts the style again.
    dash: tuple[Pen | None, int] = (None, 0)
    clip: ClipRegion = field(default_factory=ClipRegion)
    # The bytes that the clips in the saved levels below this one take.
    saved_clips: int = 0
    polygon_fill_mode: int = ALTERNATE
    rop2: int = R2_COPYPEN
    background_mode: int = OPAQUE
    background_color: tuple[int, int, int] | PaletteIndex = (255, 255, 255)
    text_color: tuple[int, int, int] | PaletteIndex = (0, 0, 0)
    stretch_mode: int = BLACKONWHITE
    color_adjustment: ColorAdjustment = NEUTRAL
    miter_limit: float = 10.0
    brush_origin: tuple[int, int] = (0, 0)
    arc_direction: int = AD_COUNTERCLOCKWISE
    # The DC path, and whether drawing calls are being recorded into it
    # rather than painted.
    path: RecordedPath | None = None
    recording_path: bool = False
    palette: LogicalPalette = field(default_factory=LogicalPalette.default)
    text_state: TextState = field(default_factory=TextState)

    @property
    def opaque_background(self):
        """Whether text, hatches and the gaps of a pen's style get the background colour."""
        return self.background_mode == OPAQUE

    def path_figures(self, *, close):
        """The recorded figures as device paths, explicitly closed when ``close``."""
        result = []
        for commands, closed in self.path or ():
            start, end = commands[0][0], commands[-1][-1]
            if (close or closed) and start != end:
                commands = (*commands, (end, start))
            result.append(DevicePath(commands, closed=close or closed))
        return tuple(result)

    def use_pen(self):
        """Start the pen's style again if lines were last drawn with another; the way along it so far."""
        if self.dash[0] is not self.pen:
            self.dash = (self.pen, 0)
        return self.dash[1]

    def realize_pen(self) -> PenGeometry:
        """The pen's outline under the mapping."""
        return self.mapping.kept(_pen_outline, self.pen.width, self.pen.geometric)

    def pen_shape(self) -> PenShape:
        """The pen as the native widener sees it: round caps and joins unless extended."""
        pen = self.pen
        style = (pen.cap, pen.join) if pen.geometric else (CAP_ROUND, JOIN_ROUND)
        return self.mapping.kept(_pen_shape, pen.width, pen.geometric, *style, self.miter_limit)

    def stroke_reach(self, *, miter: bool) -> tuple[int, int] | None:
        """``stroke_reach`` for the pen, with joins that are mitred or not."""
        shape = self.pen_shape()
        limit = shape.miter_limit if miter else None
        return self.mapping.kept(_stroke_reach, shape.width, shape.cap == CAP_SQUARE, limit)

    def snapshot(self):
        return replace(self, mapping=copy(self.mapping))

    def clip_shape(self, name: str, left: int, top: int, right: int, bottom: int) -> Region | None:
        """What IntersectClipRect or ExcludeClipRect changes the clip by, or None if the call fails."""
        mapping = self.mapping
        if not mapping.rotated:
            first, second = mapping.clip_points(((left, top), (right, bottom)))
            edges = *first, *second
            return None if too_far(edges) else RegionMask.from_rectangles((edges,))
        if too_far((left, top, right, bottom)):
            return None
        # Under rotation the clip rectangle becomes a filled parallelogram:
        # IntersectClipRect rounds its corners to device pixels first,
        # ExcludeClipRect keeps them in 28.4.
        corners = ((left, top), (right, top), (right, bottom), (left, bottom))
        if name == "intersect_clip_rect":
            polygon = [(16 * x, 16 * y) for x, y in mapping.clip_points(corners)]
        else:
            polygon = [(int32(x), int32(y)) for x, y in mapping.fixed_points(corners)]
        region = outline_region((tuple(polygon),))
        if region is None:
            return None
        sides = zip(polygon, polygon[1:] + polygon[:1], strict=True)
        if name == "intersect_clip_rect" and all((x0 == x1) != (y0 == y1) for (x0, y0), (x1, y1) in sides):
            xs, ys = ({value // 16 for value in values} for values in zip(*polygon, strict=True))
            return RegionMask.from_rectangles(((min(xs), min(ys), max(xs), max(ys)),))  # Turned by a right angle.
        return region

    # The current position

    def __post_init__(self):
        self.drawn_pen = self.drawn_pen or self._pen_used

    @property
    def position(self) -> tuple[int, int]:
        """The current position as GetCurrentPositionEx gives it."""
        return self.current.reported(self.mapping)

    def move_to(self, x: int, y: int) -> None:
        self.current = CurrentPosition((x, y), None)

    def drawn_to(self, x: int, y: int) -> None:
        """Move to where a line or curve ends."""
        self.current = CurrentPosition((x, y), self.mapping.figure_point(x, y))

    def poly_drawn(self, points, types) -> None:
        """Move to the last of PolyDraw's points. If that closes a figure, the device point goes back to its start."""
        start = self.current.start(self.mapping)
        self.drawn_to(*points[-1])
        if types[-1] in (3, 5):  # PT_LINETO or PT_BEZIERTO, with PT_CLOSEFIGURE
            moves = [point for point, kind in zip(points, types, strict=True) if kind & ~1 == 6]
            device = self.mapping.figure_point(*moves[-1]) if moves else start
            self.current = CurrentPosition(points[-1], device)

    def ended_at(self, point: tuple[int, int]) -> None:
        """Move to the 28.4 point where an arc or text ends."""
        self.current = CurrentPosition(None, point)

    def text_ended(self, logical: tuple[int, int] | None, point: tuple[int, int] | None) -> None:
        """Move to where a run ends if it moves the position. Of a run in a language pack's hands only the
        ``logical`` point is known."""
        if point is not None:
            self.ended_at(point)
        elif logical is not None:
            self.move_to(*logical)

    def use_transform(self, name: str, *, as_recorded: bool = True) -> None:
        """Bring the current position up to date with a changed transform, as the calls that use it do first.

        ArcTo finds the start of its line before that, but for a new pen or
        on a GM_COMPATIBLE recording DC, where shapes map their boxes both
        ways first. On a page whose extents can be set, those use the change
        up and leave the position where it was. A recording that isn't to
        look ``as_recorded`` does what any other DC does.
        """
        shape = as_recorded and self.recording and self.mapping.graphics_mode == GM_COMPATIBLE and name in BOX_SHAPES
        pen = name in PEN_CALLS and self._pen_used is not self.drawn_pen
        if pen:
            self.drawn_pen = self._pen_used
        if not (shape or pen or name in TRANSFORM_CALLS or name in TEXT_CALLS):
            return
        if self.transform_changed and not (shape and self.mapping.mode in (MM_ISOTROPIC, MM_ANISOTROPIC)):
            self.current = self.current.mapped_anew(self.inverted, self.mapping.fineness)
        self.transform_changed = False
        if self.current.device is None and self._draws_path(name):
            self.drawn_to(*self.current.logical)
        if shape or (name in TEXT_CALLS and self.current.logical is None and self.text_state.alignment & TA_UPDATECP):
            self.invert_transform()

    def realize_font(self, font_xform=None) -> None:
        """Note that text is drawn. A font that is new at this size inverts the transform.

        GDI keeps the fonts it has realized for as long as the process lives. A context stands for a new process.
        """
        mapping, text_state = self.mapping, self.text_state
        moved = mapping.graphics_mode == GM_COMPATIBLE and not mapping.identity  # There an origin makes it new too.
        font = text_state.font, mapping.device_world[:4], moved, mapping.graphics_mode, font_xform
        if font not in self.realized_fonts:
            self.realized_fonts.add(font)
            self.invert_transform()

    def invert_transform(self) -> None:
        """Note that GDI maps device points back with the present transform."""
        self.inverted = copy(self.mapping)

    @property
    def _pen_used(self):
        return self.pen

    def _draws_path(self, name: str) -> bool:
        """Whether GDI draws a shape as a path, which maps the current position to the device too."""
        if name in ("rectangle", "polyline", "poly_polyline"):
            return self.wide_pen or (name == "rectangle" and self.mapping.rotated)
        return name in PATH_SHAPES

    @property
    def _hairline(self) -> bool:
        """Whether the pen draws one-pixel lines, which a geometric one never does, however thin it is across."""
        return self.mapping.kept(_draws_hairline, self.pen.width, self.pen.geometric)

    @property
    def wide_pen(self) -> bool:
        """Whether lines reach past their figure."""
        return self.pen.style != PS_NULL and not self._hairline

    @property
    def plain_line(self) -> bool:
        """Whether LineTo draws a solid one-pixel line by itself: not in a path nor on a GM_ADVANCED page that scales.

        Such a line starts at the logical point, not where drawing left off.
        """
        mapping = self.mapping
        scaled = mapping.graphics_mode == GM_ADVANCED and (mapping.rotated or not mapping.translation_only)
        return not (self.recording_path or scaled or self.pen.styled or self.wide_pen)

    # The page and the world

    def _transform(self, changed: bool, *, scale: bool = True) -> bool:
        """Follow a change of the transform: a new ``scale`` starts the pen's style again, a moved origin does not."""
        self.transform_changed |= changed
        if changed and scale:
            self.dash = (self.dash[0], 0)
        return changed

    def set_map_mode(self, mode: int) -> bool:
        layout = self.mapping.layout
        changed = self.mapping.set_mode(mode)
        self._transform(changed and mode != MM_ANISOTROPIC)
        self._turned(layout)
        return mode in range(MM_TEXT, MM_ANISOTROPIC + 1)

    def set_layout(self, layout: int) -> bool:
        old = self.mapping.layout
        self.mapping.set_layout(layout)
        self._turned(old)
        return True

    def _turned(self, layout: int) -> None:
        """Follow a change from this ``layout``: arcs run the other way where the page turned over but is not mirrored."""
        turned = (layout ^ self.mapping.layout) & LAYOUT_ORIENTATIONMASK
        if turned and not turned & LAYOUT_RTL:
            self.arc_direction = AD_CLOCKWISE + AD_COUNTERCLOCKWISE - self.arc_direction
        self._transform(bool(turned))

    def set_window_origin(self, x: int, y: int) -> bool:
        self._transform(self.mapping.set_origin(window=True, x=x, y=y), scale=False)
        return True

    def set_viewport_origin(self, x: int, y: int) -> bool:
        self._transform(self.mapping.set_origin(window=False, x=x, y=y), scale=False)
        return True

    def offset_window_origin(self, x: int, y: int) -> bool:
        self._transform(self.mapping.offset_origin(window=True, x=x, y=y), scale=False)
        return True

    def offset_viewport_origin(self, x: int, y: int) -> bool:
        self._transform(self.mapping.offset_origin(window=False, x=x, y=y), scale=False)
        return True

    def set_window_extent(self, x: int, y: int) -> bool:
        return self._transform(self.mapping.set_extent(window=True, x=x, y=y))

    def set_viewport_extent(self, x: int, y: int) -> bool:
        return self._transform(self.mapping.set_extent(window=False, x=x, y=y))

    def scale_window_extent(self, x_numerator: int, x_denominator: int, y_numerator: int, y_denominator: int) -> bool:
        ratios = {"xn": x_numerator, "xd": x_denominator, "yn": y_numerator, "yd": y_denominator}
        return self._transform(self.mapping.scale_extent(window=True, **ratios))

    def scale_viewport_extent(self, x_numerator: int, x_denominator: int, y_numerator: int, y_denominator: int) -> bool:
        ratios = {"xn": x_numerator, "xd": x_denominator, "yn": y_numerator, "yd": y_denominator}
        return self._transform(self.mapping.scale_extent(window=False, **ratios))

    def set_graphics_mode(self, mode: int) -> bool:
        """Back in GM_COMPATIBLE a world transform stays, and only GM_ADVANCED can change it."""
        if mode not in (GM_COMPATIBLE, GM_ADVANCED):
            return False
        self.mapping.graphics_mode = mode
        return True

    def set_world_transform(self, m11: float, m12: float, m21: float, m22: float, dx: float, dy: float) -> bool:
        return self.modify_world_transform(m11, m12, m21, m22, dx, dy, MWT_SET)

    def modify_world_transform(
        self, m11: float, m12: float, m21: float, m22: float, dx: float, dy: float, mode: int
    ) -> bool:
        if self.mapping.graphics_mode != GM_ADVANCED:
            return False
        world = modified(self.mapping.world, mode, tuple(map(float32, (m11, m12, m21, m22, dx, dy))))
        if world is None:
            return False
        self._transform(not self.mapping.world == world == IDENTITY_TRANSFORM)
        self.mapping.world = world
        return True

    # How things are drawn

    def set_polygon_fill_mode(self, mode: int) -> bool:
        """Any value other than WINDING fills as ALTERNATE."""
        self.polygon_fill_mode = WINDING if mode == WINDING else ALTERNATE
        return True

    def set_rop2(self, mode: int) -> bool:
        """GDI keeps the low byte and wraps it into the sixteen mixes, so 0 is R2_WHITE and 17 is R2_BLACK."""
        self.rop2 = (((mode & 0xFF) - 1) & 15) + 1
        return True

    def set_stretch_mode(self, mode: int) -> bool:
        """Values outside the four modes stretch as WHITEONBLACK."""
        known = mode in (BLACKONWHITE, WHITEONBLACK, COLORONCOLOR, HALFTONE)
        self.stretch_mode = mode if known else WHITEONBLACK
        return True

    def set_color_adjustment(self, flags, illuminant, red_gamma, green_gamma, blue_gamma, black, white, **rest) -> bool:
        gamma = (red_gamma, green_gamma, blue_gamma)
        adjustment = ColorAdjustment(flags & 3, illuminant, gamma, black, white, **rest)
        if adjustment.valid:
            self.color_adjustment = adjustment
        return adjustment.valid

    def set_background_mode(self, mode: int) -> bool:
        """The value is kept as given; drawing paints a background only for OPAQUE."""
        self.background_mode = mode
        return True

    def set_background_color(self, color: int) -> bool:
        self.background_color = logical_color(color)
        return True

    def set_text_color(self, color: int) -> bool:
        self.text_color = logical_color(color)
        return True

    def set_text_alignment(self, alignment: int) -> bool:
        self.text_state = replace(self.text_state, alignment=alignment)
        return True

    def set_text_justification(self, break_count: int, break_extra: int) -> bool:
        self.text_state = replace(self.text_state, justification=(break_count, break_extra))
        return True

    def set_text_character_extra(self, extra: int) -> bool:
        if extra == -(2**31):
            return False
        self.text_state = replace(self.text_state, character_extra=extra)
        return True

    def set_mapper_flags(self, flags: int) -> bool:
        if flags not in (0, 1):
            return False
        self.text_state = replace(self.text_state, mapper_flags=flags)
        return True

    def set_arc_direction(self, direction: int) -> bool:
        if direction not in (AD_COUNTERCLOCKWISE, AD_CLOCKWISE):
            return False
        self.arc_direction = direction
        return True

    def set_miter_limit(self, limit: float) -> bool:
        limit = float32(limit)
        if limit < 1:  # A limit that is not a number passes.
            return False
        self.miter_limit = limit
        return True

    def set_brush_origin(self, x: int, y: int) -> bool:
        self.brush_origin = (x, y)
        return True
