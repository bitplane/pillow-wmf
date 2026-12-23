"""Selected drawing objects and the state retained by SaveDC."""

from dataclasses import dataclass, field, replace
from itertools import islice

from .bitmap import DIBLayout, RGBBitmap
from .clip import ClipRegion
from .color_adjustment import NEUTRAL, ColorAdjustment
from .constants import (
    AD_CLOCKWISE,
    AD_COUNTERCLOCKWISE,
    ALTERNATE,
    BLACKONWHITE,
    BS_SOLID,
    COLORONCOLOR,
    GM_ADVANCED,
    GM_COMPATIBLE,
    HALFTONE,
    LAYOUT_ORIENTATIONMASK,
    LAYOUT_RTL,
    MM_ANISOTROPIC,
    MM_TEXT,
    OPAQUE,
    PS_DASH,
    PS_DASHDOTDOT,
    PS_SOLID,
    R2_COPYPEN,
    WHITEONBLACK,
    WINDING,
)
from .geometry import DevicePath
from .mapping import IDENTITY_TRANSFORM, Mapping
from .numeric import float32
from .objects import FontRequest
from .palette import LogicalPalette, PaletteIndex, logical_color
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


@dataclass(frozen=True)
class Brush:
    color: tuple[int, int, int] | PaletteIndex
    style: int = BS_SOLID
    hatch: int = 0
    pattern: RGBBitmap | DIBLayout | None = None
    monochrome: bool = False
    realizable: bool = True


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
        return path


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
    pen: Pen = field(default_factory=lambda: Pen((0, 0, 0), width=0))
    brush: Brush = field(default_factory=lambda: Brush((255, 255, 255)))
    position: tuple[int, int] = (0, 0)
    # The exact 28.4 current point after ArcTo, AngleArc or text that moved
    # the current position, which the next *To call or such text starts
    # from; None otherwise.
    fixed_position: tuple[int, int] | None = None
    # The DC's cached 28.4 device position, which ArcTo starts from: the
    # device origin on a fresh DC and the device end point after LineTo,
    # PolylineTo, PolyBezierTo or PolyDraw; None (recomputed from the
    # logical position) after MoveTo, arcs, text and other drawing. A world
    # transform change does not update it.
    device_position: tuple[int, int] | None = (0, 0)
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

    def snapshot(self):
        return replace(self, mapping=replace(self.mapping))

    # The page and the world

    def _transform(self, changed: bool, *, scale: bool = True) -> bool:
        """Follow a change of the transform: a new ``scale`` starts the pen's style again, a moved origin does not."""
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
