"""Selected drawing objects and the state retained by SaveDC."""

from dataclasses import dataclass, field, replace
from itertools import islice

from .bitmap import DIBLayout, RGBBitmap
from .clip import ClipRegion
from .color_adjustment import NEUTRAL, ColorAdjustment
from .constants import ALTERNATE, BLACKONWHITE, BS_SOLID, OPAQUE, PS_DASH, PS_DASHDOTDOT, PS_SOLID, R2_COPYPEN
from .geometry import DevicePath
from .mapping import Mapping
from .objects import FontRequest
from .palette import LogicalPalette, PaletteIndex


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


@dataclass
class DrawingState:
    """Live DC state, also used for snapshots of its selected objects.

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
    arc_direction: int = 1  # AD_COUNTERCLOCKWISE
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
