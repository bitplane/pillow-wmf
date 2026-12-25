"""What an EMF recording knows of its device context, its objects and its file."""

from dataclasses import dataclass, field, replace

from ..clip import RegionMask
from ..constants import PS_GEOMETRIC, PS_NULL, STOCK_OBJECT, SYSTEM_FONT
from ..objects import FontRequest, RegionGeometry
from ..palette import LogicalPalette
from ..raster_state import STOCK_PENS, DrawingState, Pen, make_ext_pen, make_pen
from ..stroke import is_hairline, stroke_reach

NULL_PEN = 8
BLACK_PEN = 7
NULL_BRUSH = 5
Rect = tuple[int, int, int, int]
EMPTY_BOX: Rect = (0, 0, -1, -1)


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

    @property
    def geometric(self) -> bool:
        """Whether it is a geometric pen, which only ExtCreatePen makes."""
        return (
            self.realize is not None
            and self.realize[0] == "ext_create_pen"
            and bool(self.realize[1]["style"] & PS_GEOMETRIC)
        )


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
            if entry.geometric and arguments["bitmap"] is not None:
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

    def slot_taken(self) -> tuple[int, "RecordedFile"]:
        """The slot of the next object that is written, and the file without it."""
        if self.free:
            return self.free[-1], replace(self, free=self.free[:-1])
        return self.capacity, replace(self, capacity=self.capacity + 1)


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
    # The same of the viewport's, while what is drawn counts in edges.
    edge_shift: int = 0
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
        if pen.geometric:
            thin = abs(pen.width * self.mapping.linear_scale[0]) == 1 == abs(pen.width)
        else:
            thin = is_hairline(pen.width, self.mapping)
        if pen.style == PS_NULL or thin:
            return (0, 0)
        miter_limit = self.miter_limit if pen.miter or (frame and not pen.geometric) else None
        return stroke_reach(pen.width, self.mapping, square=pen.square, miter_limit=miter_limit)
