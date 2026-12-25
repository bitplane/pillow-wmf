"""Record GDI+ calls into EMF+, as a ``Graphics`` on a new metafile does.

The calls are those of GDI+'s ``Graphics``. Pens, brushes and the other
objects are those of this package, which hold what goes into the file.
``object_table`` decides which slots of the file they get, and ``drawn_bounds``
finds the bounds in its header.
"""

from bisect import bisect_left
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, fields, replace
from functools import wraps
from inspect import signature
from math import isfinite
from operator import attrgetter

from ..arguments import Check, group, instance, integer, located, number, octets, optional, several
from ..binary import FormatError
from ..constants import GM_ADVANCED, MM_TEXT
from ..emf import bitmaps as gdi_bitmaps
from ..emf import fixed as gdi_fixed
from ..emf.file import Metafile
from ..emf.recorder import EMPTY_BOX, RECORDING_DEVICE
from ..emf.recorder import Recorder as GdiRecorder
from ..emf.recorder_bounds import united
from ..emf.records import record_type as emf_record_type
from ..gdi import InvalidOperation, UnsupportedOperation
from ..limits import DEFAULT_LIMITS, Limits
from ..mapping import ReferenceDevice
from ..numeric import float32
from ..options import check_options
from ..playback import Omission, PlaybackError
from ..system_fonts import SystemFontCollection
from ..text import FontCollection
from . import drawing, fixed
from .brushes import Brush, SolidBrush
from .clipping import UnknownNode
from .constants import (
    PER_INCH,
    VERSION_1,
    VERSION_1_1,
    CombineMode,
    CompositingMode,
    CompositingQuality,
    DriverStringOption,
    FontStyle,
    InterpolationMode,
    MetafileType,
    PixelOffsetMode,
    SmoothingMode,
    TextRenderingHint,
    UnitType,
)
from .coordinates import Coordinates, Device
from .drawn_bounds import advanced_positions, image_bounds, region_bounds, shape_bounds, text_bounds, whole
from .dual import frame_pixels, with_origins
from .dual_canvas import follow
from .dual_leftovers import KEEP_DESTINATION, Leftovers
from .effects import Effect
from .encodings import Points
from .image_files import image_size
from .image_geometry import Extent, source_to_world
from .images import Bitmap, Image, MetafileImage
from .metafile_images import own_extent, whole_pixels
from .object_table import ObjectTable, short_or_float, written
from .objects import Font, GraphicsObject, ImageAttributes, StringFormat
from .paths import Path
from .pens import Pen
from .recolor import Recoloring, in_pixels
from .records import Record
from .regions import Region
from .single import Matrix, divide, f32
from .state import State
from .system import MAX_RECORD_SIZE, Comment, SerializableObject
from .text_engine import HIGHEST_CONTRAST, TextEngine
from .validation import NO_OBJECT, effect_accepted, object_accepted
from .writer import Writer

type Point = tuple[float, float]
type Rect = tuple[float, float, float, float]
type Transform = tuple[float, float, float, float, float, float]
type Box = tuple[int, int, int, int]

SMOOTH = (SmoothingMode.HIGH_QUALITY, SmoothingMode.ANTI_ALIAS_8X4, SmoothingMode.ANTI_ALIAS_8X8)
INTERPOLATIONS = {
    InterpolationMode.DEFAULT: InterpolationMode.BILINEAR,
    InterpolationMode.LOW_QUALITY: InterpolationMode.BILINEAR,
    InterpolationMode.HIGH_QUALITY: InterpolationMode.HIGH_QUALITY_BICUBIC,
}
FARTHEST = 0x3FFFFFF  # How far the bounds can go, in pixels, for the frame to fit its 32 bits.


# Arguments


def _real(value) -> float:
    """A number as GDI+ takes it, in single precision."""
    value = float32(number(value))
    if not isfinite(value):
        raise ValueError(" must be finite, also in single precision")
    return value


def _above_zero(value) -> float:
    if not (value := _real(value)) > 0:
        raise ValueError(" must be above zero")
    return value


def _one_of(kind) -> Check:
    """A value of an enumeration."""
    check, names = integer(32, signed=True), ", ".join(f"{int(member)} ({member.name})" for member in kind)

    def member(value):
        if (value := check(value)) not in iter(kind):
            raise ValueError(f" must be one of {names}")
        return int(value)

    return member


def _object(kind: type[GraphicsObject], *, empty: bool = False) -> Check:
    """An object that GDI+ can create. ``empty`` allows a path without points."""
    is_one = instance({kind: {}})

    def check(value):
        value = is_one(value)
        if not (object_accepted(value) or (empty and isinstance(value, Path) and not value.points.count)):
            raise ValueError(" is not an object that GDI+ creates")
        return value

    return check


def _at_least(least: int) -> Check:
    def check(value):
        if len(points := _points(value)) < least:
            raise ValueError(f" must have at least {least} points")
        return points

    return check


def _brush(value) -> int | Brush:
    return _any_brush(value) if isinstance(value, GraphicsObject) else _color(value)


def _pen(value) -> Pen:
    if (pen := _any_pen(value)).unit not in iter(UnitType) or pen.unit == UnitType.DISPLAY:
        raise ValueError(" must have a width in the units of the world or a physical one")
    return pen


def _matrix(value) -> Transform:
    matrix = _six(value)
    if Matrix(*matrix).inverse() is None:
        raise ValueError(" must have an inverse")
    return matrix


def _oval(value) -> Rect:
    """The rectangle of an arc or a pie."""
    rect = _rect(value)
    if not (rect[2] > 0 and rect[3] > 0):
        raise ValueError(" must have a width and a height above zero")
    return rect


def _place(value) -> Point | Rect | tuple[Point, Point, Point]:
    """Of an image: a point, a rectangle, or the three points of a parallelogram."""
    items = several(lambda item: item)(value)
    if len(items) == 3:
        return _points(items)
    if len(items) not in (2, 4):
        raise ValueError(" must be a point, a rectangle (x, y, width, height) or three points")
    return tuple(several(_real)(items))


def _layout(value) -> Rect:
    """Of a text: a rectangle, or the point of one without an end."""
    items = several(_real)(value)
    if len(items) not in (2, 4):
        raise ValueError(" must be a point or a rectangle (x, y, width, height)")
    return items if len(items) == 4 else (*items, 0.0, 0.0)


def _string(value) -> str:
    if not isinstance(value, str):
        raise TypeError(f" must be a string, not {type(value).__name__}")
    return value


def _glyphs(value) -> tuple[int, ...]:
    """Glyph indexes, or text by its UTF-16 code units."""
    if isinstance(value, str):
        data = value.encode("utf-16-le", "surrogatepass")
        return tuple(memoryview(data).cast("H")) if data else ()
    return several(integer(16))(value)


def _effect(value) -> Effect:
    if not effect_accepted(value := instance({Effect: {}})(value)):
        raise ValueError(" has a parameter out of its range")
    return value


def _private(value) -> bytes:
    if not (value := octets(value)):
        raise ValueError(" must not be empty")
    return value


_color = integer(32)
_int32 = integer(32, signed=True)
_point, _rect, _six = group(_real, _real), group(*[_real] * 4), group(*[_real] * 6)
_points, _rects = several(_point), several(_rect)
_any_pen, _any_brush, _region = map(_object, (Pen, Brush, Region))
_combine = _one_of(CombineMode)
_physical = _one_of([unit for unit in UnitType if unit not in (UnitType.WORLD, UnitType.DISPLAY)])
_frame = optional(group(*[_int32] * 4))
_dpi = group(*[integer(31)] * 2)


def _call[Method: Callable[..., object]](**checks: Check) -> Callable[[Method], Method]:
    """A call with the checks of its arguments. None is possible while GDI has the picture."""

    def decorate(method):
        parameters = signature(method)

        @wraps(method)
        def checked(self, *args, **kwargs):
            bound = parameters.bind(self, *args, **kwargs)
            for name, check in checks.items():
                if name in bound.arguments:
                    try:
                        bound.arguments[name] = check(bound.arguments[name])
                    except (TypeError, ValueError) as error:
                        raise located(error, f"{method.__name__}: {name}") from None
            self._ready(method.__name__)
            return method(*bound.args, **bound.kwargs)

        return checked

    return decorate


# Encodings


def _short(value: float) -> bool:
    return -0x8000 <= value < 0x8000 and value == int(value)


def _boxes(rects: tuple[Rect, ...]) -> dict:
    if all(_short(value) for rect in rects for value in rect):
        return {"rects": tuple(tuple(map(int, rect)) for rect in rects), "compressed": True}
    return {"rects": rects}


def _box(rect: Rect) -> dict:
    boxes = _boxes((rect,))
    return {"rect": boxes.pop("rects")[0]} | boxes


def _finite(matrix: Matrix) -> bool:
    return all(isfinite(getattr(matrix, field.name)) for field in fields(matrix))


def _corners(rect: Rect) -> tuple[Point, Point, Point]:
    x, y, width, height = rect
    return (x, y), (f32(x + width), y), (x, f32(y + height))


# Recording


@dataclass(frozen=True)
class _Saved:
    token: int
    container: bool
    state: State


def _option(name, check, value):
    try:
        return check(value)
    except (TypeError, ValueError) as error:
        raise located(error, name) from None


class Recorder:
    """A ``Graphics`` whose drawing goes into a metafile of EMF+ records.

    A brush may also be a colour, as 0xAARRGGBB. Points are pairs, rectangles
    are (x, y, width, height) and matrices (m11, m12, m21, m22, dx, dy).

    ``version`` is the one of GDI+ in the file, ``VERSION_1`` or ``VERSION_1_1``.
    ``dpi`` and ``display`` say of the device what ``Writer`` says of them.
    ``frame`` is the picture frame in 0.01 mm, and is found from the bounds if
    there is none, for ``as_windows`` from those of the GDI records too. It is
    given first since a region without an end stops there.
    ``fonts`` lay out texts, for their bounds and the GDI records of a ``dual``
    file, which has those of the system by default. ``limits`` are for the
    metafiles that it has to read, and for making those GDI records.

    With ``as_windows`` the file is what Windows writes. Without it, equal
    objects share a slot, points and bitmaps keep the form they are given in,
    and what only makes GDI find the bounds is left out.

    A ``dual`` file also has GDI records of the drawing, for programs that don't
    know EMF+. ``metafile`` makes them, and refuses a drawing for which it can't,
    or puts it into a list of ``omissions`` and leaves it without them.
    They show what the EMF+ records do, also where those of Windows don't.

    What GDI+ takes but does not draw, like an empty path or the restoring of
    what is restored already, has no record and is no error.
    """

    def __init__(
        self,
        *,
        version: int = VERSION_1_1,
        dpi: tuple[int, int] = (96, 96),
        display: bool = True,
        device: ReferenceDevice = RECORDING_DEVICE,
        frame: Box | None = None,
        dual: bool = False,
        as_windows: bool = False,
        fonts: FontCollection | None = None,
        limits: Limits | None = None,
    ) -> None:
        check_options(device=device, fonts=fonts, limits=limits)
        if version not in (VERSION_1, VERSION_1_1):
            raise InvalidOperation("version must be VERSION_1 or VERSION_1_1")
        if as_windows and version != VERSION_1_1:
            raise UnsupportedOperation("Windows writes version 1.1 alone, also for a program that asks for 1.0")
        self._frame = _option("frame", _frame, frame)
        if self._frame is not None:
            left, top, right, bottom = self._frame
            if right < left or bottom < top:
                raise InvalidOperation("frame must not be reversed")
            if as_windows and (right == left or bottom == top):
                raise InvalidOperation("frame must have a width and a height, or Windows writes no file")
        across, down = _option("dpi", _dpi, dpi)
        if not (across and down):
            raise InvalidOperation("dpi must be above zero")
        self.version, self.device, self._as_windows = version, device, as_windows
        self._dual = dual
        self._writer = Writer(dual=False, dpi=(across, down), display=display, version=version)
        self._table = ObjectTable(by_value=not as_windows)
        self._state = State(Coordinates(Device(across, down, bool(display))))
        self._saved: list[_Saved] = []
        self._token = 0  # The last one given
        self._drawn: Box | None = None  # The right and bottom edges are not in it.
        self.limits = limits if limits is not None else DEFAULT_LIMITS
        if dual and fonts is None:
            fonts = SystemFontCollection()
        self.fonts = fonts
        self.text = TextEngine(fonts if fonts is not None else FontCollection())
        self._gdi: GdiRecorder | None = None
        self._left = Leftovers()
        self._lent = False
        self._no_clip = Region.empty()

    # The file

    @property
    def bounds(self) -> Box:
        """The pixels that the drawing may reach, the last ones included, whatever the clip is."""
        box = None if self._gdi is None or self._gdi.bounds == EMPTY_BOX else self._gdi.bounds
        if self._drawn is not None:
            left, top, right, bottom = self._drawn
            box = united(box, (left, top, right - 1, bottom - 1))
        return EMPTY_BOX if box is None else box

    @_call()
    def metafile(self, *, description: str | None = None, omissions: list[Omission] | None = None) -> Metafile:
        """The file so far. More can be recorded afterwards, for another one.

        Each of the ``omissions`` names the comment in this file that has the EMF+ record.
        """
        check_options(omissions=omissions)
        gdi = self._gdi if self._gdi is not None else GdiRecorder(device=self.device)
        # What the GDI recorder adds to its own records at the end closes this file too.
        ending = gdi.metafile().records[len(gdi.records) :]
        reaching, bounds = self._reaching()
        frame = self._frame if self._frame is not None else gdi.frame(bounds)
        records = (*self._writer.records(reaching), *ending)
        if self._as_windows:
            description = None  # GDI+ takes one and forgets it.
        result = Metafile.build(records, bounds=bounds, frame=frame, device=self.device, description=description)
        if not self._dual:
            return result
        made = with_origins(
            result, fonts=self.fonts, limits=self.limits, as_windows=self._as_windows, strict=omissions is None
        )
        result = made.metafile
        if omissions is not None:
            omissions.extend(made.omissions_within())
        if self._frame is None and self._as_windows:  # GDI's records can reach further, without anything to see there.
            result = replace(result, header=replace(result.header, frame=gdi.frame(result.header.bounds)))
        return result

    def to_bytes(self, *, description: str | None = None, omissions: list[Omission] | None = None) -> bytes:
        return self.metafile(description=description, omissions=omissions).to_bytes()

    def _reaching(self) -> tuple[tuple, Box]:
        """A transfer that changes nothing, by which GDI+ makes GDI find the bounds, and what they are with it."""
        bounds = self.bounds
        if not self._as_windows or self._drawn is None:
            return (), bounds
        left, top, right, bottom = self._drawn
        values = dict.fromkeys(gdi_bitmaps.BitBlt.fields, 0) | {
            "bounds_left": left,
            "bounds_top": top,
            "bounds_right": right - 1,
            "bounds_bottom": bottom - 1,
            "x": left,
            "y": top,
            "width": right - left,
            "height": bottom - top,
            "rop": KEEP_DESTINATION,
            "src_m11": 1.0,
            "src_m22": 1.0,
        }
        transfer = gdi_bitmaps.BitBlt(**values, data=b"")
        undone = self._left.undone(as_windows=True)
        if self._gdi is not None:
            transfer, bounds = self._placed(transfer, undone)
        return (gdi_fixed.SaveDC(), gdi_fixed.SetICMMode(1), *undone, transfer, gdi_fixed.RestoreDC(-1)), bounds

    def _placed(self, transfer: gdi_bitmaps.BitBlt, undone: tuple) -> tuple[gdi_bitmaps.BitBlt, Box]:
        """The transfer with its bounds under the clip, the layout and the world transform that the program left.

        They come from its records, as a replayed file is drawn with a state of its own. The other
        bounds are those of the header, which count it. They are not kept for a later file.
        """
        gdi = self._gdi
        with gdi.trial():
            for record in undone:
                follow(gdi, record)
            gdi.set_layout(self._left.layout)
            gdi.set_graphics_mode(GM_ADVANCED)
            gdi.set_world_transform(*self._left.world)
            gdi.set_map_mode(MM_TEXT)
            gdi.set_viewport_origin(0, 0)
            gdi.set_window_origin(0, 0)
            gdi.pat_blt(transfer.x, transfer.y, transfer.width, transfer.height, transfer.rop)
            bounds = {name: value for name, value in vars(gdi.records[-1]).items() if name.startswith("bounds_")}
            return replace(transfer, **bounds), self.bounds

    def _ready(self, call: str = "play") -> None:
        if self._lent:
            raise InvalidOperation(f"{call}: the GDI recorder of get_dc is still in use")

    # Records and objects

    def _slot(self, value: GraphicsObject) -> int:
        """Where an object is in the table, for the record that uses it next."""
        slot, new = self._table.use(value)
        if new:
            self._writer.define(slot, written(value, self.version, as_windows=self._as_windows))
        return slot

    def _check(self, objects: dict[str, object]) -> None:
        """Refuse what cannot be written before anything is."""
        for value in objects.values():
            if isinstance(value, GraphicsObject) and value not in self._table:
                written(value, self.version, as_windows=self._as_windows)

    def _add(self, record: Record, objects: dict[str, object]) -> Record:
        """Store the objects that a record names, and the record after them. They are in the order of GDI+."""
        self._check(objects)
        if len(record.to_bytes()) > MAX_RECORD_SIZE:
            raise InvalidOperation(
                f"{type(record).__name__}: too long for a record. GDI+ writes one that it cannot read itself; "
                "points and rectangles can go into a path, and a text into several"
            )
        slots: dict[str, object] = {}
        for name, value in objects.items():
            if isinstance(value, Effect):
                self._writer.add(SerializableObject.create(value))
                slots[name] = True
            elif isinstance(value, SolidBrush) or not isinstance(value, GraphicsObject):
                slots |= {name: value.color if isinstance(value, SolidBrush) else value, "color_brush": True}
            else:
                slots[name] = self._slot(value)
        record = replace(record, **slots)
        self._writer.add(record)
        return record

    def _draw(self, record: Record, box: Rect | Box | None, *, limited: bool = False, **objects) -> None:
        """Every drawing ends here. ``box`` is in pixels: whole ones, or a rectangle still to be rounded.

        One that is out of reach is refused, or cut off if it is to be ``limited``.
        """
        objects = {name: value for name, value in objects.items() if value is not None}
        if box is not None:
            box = self._joined(record, box, limited)
        record = self._add(record, objects)
        if box is not None:
            self._drawn = box

    def _joined(self, record: Record, box: Rect | Box, limited: bool) -> Box | None:
        if any(isinstance(value, float) for value in box):
            x, y, width, height = box
            edges = x, y, x + width, y + height
            if not all(isfinite(edge) and abs(edge) <= FARTHEST for edge in edges):
                if not limited:
                    raise InvalidOperation(f"{type(record).__name__}: draws too far away for the bounds of a file")
                if not all(map(isfinite, edges)):
                    return self._drawn
                left, top, right, bottom = (min(max(edge, -float(FARTHEST)), float(FARTHEST)) for edge in edges)
                box = left, top, right - left, bottom - top
            box = whole(box)
        if box[0] >= box[2] or box[1] >= box[3]:
            return self._drawn
        return united(self._drawn, box)

    def _shape(self, record: Record, **objects) -> None:
        """Draw what ``aliased`` does."""
        named = objects.get("path")
        box = shape_bounds(record, named, objects.get("pen"), self._state.coordinates)
        self._draw(record, box, **objects)

    def _change(self, state: State, record: Record, **objects) -> None:
        """Every other record ends here, with the state after it."""
        self._add(record, objects)
        self._state = state

    @_call(old=_object(GraphicsObject, empty=True), new=_object(GraphicsObject, empty=True))
    def replace_object(self, old: GraphicsObject, new: GraphicsObject) -> None:
        """Say that ``new`` is what a change has made of ``old``, whose slot it then takes at its next use.

        The objects here do not change, those of GDI+ do. An object that is
        simply another one needs no call.
        """
        if type(old).object_type != type(new).object_type:
            raise InvalidOperation("replace_object: both objects must be of the same type")
        self._table.replace(old, new)

    # Strokes

    @_call(pen=_pen, start=_point, end=_point)
    def draw_line(self, pen: Pen, start: Point, end: Point) -> None:
        self.draw_lines(pen, (start, end))

    @_call(pen=_pen, points=_at_least(2))
    def draw_lines(self, pen: Pen, points: Iterable[Point]) -> None:
        self._shape(drawing.DrawLines(short_or_float(points), pen=0), pen=pen)

    @_call(pen=_pen, points=_at_least(2))
    def draw_polygon(self, pen: Pen, points: Iterable[Point]) -> None:
        self._shape(drawing.DrawLines(short_or_float(points), pen=0, closed=True), pen=pen)

    @_call(pen=_pen, rect=_rect)
    def draw_rectangle(self, pen: Pen, rect: Rect) -> None:
        self.draw_rectangles(pen, (rect,))

    @_call(pen=_pen, rects=_rects)
    def draw_rectangles(self, pen: Pen, rects: Iterable[Rect]) -> None:
        if not rects:
            raise InvalidOperation("draw_rectangles: rects must not be empty")
        self._shape(drawing.DrawRects(**_boxes(rects), pen=0), pen=pen)

    @_call(pen=_pen, rect=_rect)
    def draw_ellipse(self, pen: Pen, rect: Rect) -> None:
        self._shape(drawing.DrawEllipse(**_box(rect), pen=0), pen=pen)

    @_call(pen=_pen, rect=_oval, start=_real, sweep=_real)
    def draw_arc(self, pen: Pen, rect: Rect, start: float, sweep: float) -> None:
        """Part of an ellipse, clockwise by degrees."""
        self._shape(drawing.DrawArc(start, sweep, **_box(rect), pen=0), pen=pen)

    @_call(pen=_pen, rect=_oval, start=_real, sweep=_real)
    def draw_pie(self, pen: Pen, rect: Rect, start: float, sweep: float) -> None:
        self._shape(drawing.DrawPie(start, sweep, **_box(rect), pen=0), pen=pen)

    @_call(pen=_pen, start=_point, first=_point, second=_point, end=_point)
    def draw_bezier(self, pen: Pen, start: Point, first: Point, second: Point, end: Point) -> None:
        self.draw_beziers(pen, (start, first, second, end))

    @_call(pen=_pen, points=_at_least(4))
    def draw_beziers(self, pen: Pen, points: Iterable[Point]) -> None:
        """Curves that each begin where the one before ends."""
        if len(points) % 3 != 1:
            raise InvalidOperation("draw_beziers: points must be 4, or 3 more for each further curve")
        self._shape(drawing.DrawBeziers(short_or_float(points), pen=0), pen=pen)

    @_call(pen=_pen, points=_at_least(2), tension=_real, offset=integer(31), segments=optional(integer(31)))
    def draw_curve(
        self, pen: Pen, points: Iterable[Point], tension: float = 0.5, offset: int = 0, segments: int | None = None
    ) -> None:
        """A spline through the points, or so many of its segments from that at ``offset`` on."""
        most = len(points) - 1 - offset
        segments = most if segments is None else segments
        if not 1 <= segments <= most:
            raise InvalidOperation("draw_curve: offset and segments must choose segments between the points")
        self._shape(drawing.DrawCurve(tension, offset, segments, short_or_float(points), pen=0), pen=pen)

    @_call(pen=_pen, points=_at_least(3), tension=_real)
    def draw_closed_curve(self, pen: Pen, points: Iterable[Point], tension: float = 0.5) -> None:
        self._shape(drawing.DrawClosedCurve(tension, short_or_float(points), pen=0), pen=pen)

    @_call(pen=_pen, path=_object(Path, empty=True))
    def draw_path(self, pen: Pen, path: Path) -> None:
        if path.points.count:
            self._shape(fixed.DrawPath(0, path=0), pen=pen, path=path)

    # Fills

    @_call(color=_color)
    def clear(self, color: int) -> None:
        """Fill all with a colour. For the bounds that is only the first pixel."""
        self._draw(fixed.Clear(color), (0, 0, 1, 1))

    @_call(brush=_brush, rect=_rect)
    def fill_rectangle(self, brush: int | Brush, rect: Rect) -> None:
        self.fill_rectangles(brush, (rect,))

    @_call(brush=_brush, rects=_rects)
    def fill_rectangles(self, brush: int | Brush, rects: Iterable[Rect]) -> None:
        """Those with a negative size are left out."""
        if not rects:
            raise InvalidOperation("fill_rectangles: rects must not be empty")
        if rects := tuple(rect for rect in rects if rect[2] >= 0 and rect[3] >= 0):
            self._shape(drawing.FillRects(0, **_boxes(rects)), brush=brush)

    @_call(brush=_brush, points=_points)
    def fill_polygon(self, brush: int | Brush, points: Iterable[Point], winding: bool = False) -> None:
        if len(points) > 2:
            self._shape(drawing.FillPolygon(0, short_or_float(points), winding=bool(winding)), brush=brush)

    @_call(brush=_brush, rect=_rect)
    def fill_ellipse(self, brush: int | Brush, rect: Rect) -> None:
        self._shape(drawing.FillEllipse(0, **_box(rect)), brush=brush)

    @_call(brush=_brush, rect=_oval, start=_real, sweep=_real)
    def fill_pie(self, brush: int | Brush, rect: Rect, start: float, sweep: float) -> None:
        self._shape(drawing.FillPie(0, start, sweep, **_box(rect)), brush=brush)

    @_call(brush=_brush, points=_points, tension=_real)
    def fill_closed_curve(
        self, brush: int | Brush, points: Iterable[Point], tension: float = 0.5, winding: bool = False
    ) -> None:
        if len(points) > 2:
            record = drawing.FillClosedCurve(0, tension, short_or_float(points), winding=bool(winding))
            self._shape(record, brush=brush)

    @_call(brush=_brush, path=_object(Path, empty=True))
    def fill_path(self, brush: int | Brush, path: Path) -> None:
        if path.points.count:
            self._shape(fixed.FillPath(0, path=0), brush=brush, path=path)

    @_call(brush=_brush, region=_region)
    def fill_region(self, brush: int | Brush, region: Region) -> None:
        self._fill_region(fixed.FillRegion(0, region=0), brush, region)

    def _fill_region(self, record: fixed.FillRegion, brush: int | Brush, region: Region) -> None:
        try:
            box = region_bounds(region, self._state.coordinates, self._area)
        except UnknownNode:
            box = None  # GDI+ fills nothing.
        if self._as_windows and box is not None and not (box[0] < box[2] and box[1] < box[3]):
            return
        self._draw(record, box, brush=brush, region=region)

    @property
    def _area(self) -> Box:
        """The pixels of the frame, or of the device, where regions end."""
        if self._frame is None:
            return 0, 0, *self.device.pixels
        return frame_pixels(self._frame, self.device.pixels, self.device.millimetres)

    # Images

    @_call(
        image=_object(Image),
        place=_place,
        source=optional(_rect),
        unit=_physical,
        attributes=optional(_object(ImageAttributes)),
        recolor=optional(instance({Recoloring: {}})),
        effect=optional(_effect),
    )
    def draw_image(
        self,
        image: Image,
        place: Point | Rect | tuple[Point, Point, Point],
        source: Rect | None = None,
        *,
        unit: int = UnitType.PIXEL,
        attributes: ImageAttributes | None = None,
        recolor: Recoloring | None = None,
        effect: Effect | None = None,
    ) -> None:
        """Draw an image, or the ``source`` part of it, whose rectangle is in ``unit``.

        ``place`` is a rectangle, the top left, top right and bottom left
        corner of a parallelogram, or a point, for an image in its own size.
        ``recolor`` changes its colours before an ``effect`` does. The file
        gets the image that has the new ones, as from GDI+.
        """
        if effect is not None and self.version == VERSION_1:
            raise UnsupportedOperation("draw_image: version 1.0 has no effects")
        if recolor is not None and self._as_windows:
            raise UnsupportedOperation(
                "draw_image: recolor: Windows writes a bitmap with new colours as a PNG file of its own encoder, "
                "and records a metafile again; give an image that has them, or record without as_windows"
            )
        matrix = None
        if source is None or len(place) == 2:
            extent, dpi = self._extent_of(image)
            of_device = isinstance(image, MetafileImage) and image.metafile_type != MetafileType.WMF_PLACEABLE
            if source is None:
                if of_device and len(place) != 4:
                    extent = whole_pixels(extent)
                source, unit = tuple(extent), UnitType.PIXEL
            if len(place) == 2:
                place = (*place, *self._own_size(source, unit, None if of_device else dpi))
                extent, matrix = source_to_world(source, place, unit, dpi)
                source, unit = tuple(extent), UnitType.PIXEL  # GDI+ records the part in pixels here.
        if effect is not None:
            corners = place if len(place) == 3 else _corners(place)  # GDI+ takes a matrix here, not a place.
        else:
            to_world = (matrix or source_to_world(source, place)[1]).mapper()
            corners = tuple(to_world(*corner) for corner in _corners(source))
        if not all(isfinite(value) for corner in corners for value in corner):
            raise InvalidOperation("draw_image: place is too large")
        if recolor is not None:
            image, before = recolor.image(image, self.limits), image
            if isinstance(before, Bitmap) and image is not before:
                source, unit = in_pixels(source, unit, before)
        record = drawing.DrawImagePoints(NO_OBJECT, unit, source, short_or_float(corners), image=0)
        box = image_bounds(record, self._state.coordinates)
        self._draw(record, box, image=image, attributes=attributes, effect=effect)

    def _extent_of(self, image: Image) -> tuple[Extent, tuple[float, float]]:
        """All of an image in its pixels, and how many of those make an inch."""
        if isinstance(image, Bitmap):
            size, dpi = image_size(image)
            return Extent(0.0, 0.0, *map(float, size)), dpi
        try:
            return own_extent(image, image.metafile(self.limits))
        except (FormatError, PlaybackError) as error:
            raise InvalidOperation(f"draw_image: this metafile has no size of its own: {error}") from None

    def _own_size(self, source: Rect, unit: int, dpi: tuple[float, float] | None) -> tuple[float, float]:
        """The size on the page of a part of an image, whose pixels are those of the device without a ``dpi``."""
        where = self._state.coordinates
        device, page = (where.device.dpi_x, where.device.dpi_y), where.device.page(where.unit, where.scale)
        per_inch = (dpi or device) if unit == UnitType.PIXEL else (PER_INCH[unit],) * 2
        axes = zip(source[2:], device, per_inch, page, strict=True)
        return tuple(divide(f32(size * dots), f32(inch * scale)) for size, dots, inch, scale in axes)

    # Text

    @_call(text=_string, font=_object(Font), layout=_layout, brush=_brush, format=optional(_object(StringFormat)))
    def draw_string(
        self,
        text: str,
        font: Font,
        layout: Point | Rect,
        brush: int | Brush,
        format: StringFormat | None = None,
    ) -> None:
        """Text in a rectangle, or from a point on."""
        if not text:
            return
        record = drawing.DrawString(0, NO_OBJECT, layout, text, font=0)
        box = text_bounds(self.text, record, font, format, self._state)
        self._draw(record, box, font=font, brush=brush, format=format)

    @_call(
        glyphs=_glyphs,
        font=_object(Font),
        positions=_points,
        brush=_brush,
        options=integer(4),
        matrix=optional(_matrix),
    )
    def draw_driver_string(
        self,
        glyphs: str | Iterable[int],
        font: Font,
        positions: Iterable[Point],
        brush: int | Brush,
        options: int = DriverStringOption.CMAP_LOOKUP,
        matrix: Transform | None = None,
    ) -> None:
        """Glyphs, each at its position on the baseline: characters with ``CMAP_LOOKUP``, else indexes in the font.

        With ``REALIZED_ADVANCE`` only the first position counts. The others come from the font.
        """
        realized = options & DriverStringOption.REALIZED_ADVANCE
        if len(positions) != len(glyphs) and not (realized and positions):
            raise InvalidOperation("draw_driver_string: there must be a position for each glyph")
        if font.style & (FontStyle.UNDERLINE | FontStyle.STRIKEOUT):
            raise InvalidOperation("draw_driver_string: GDI+ refuses fonts with lines under or through the text")
        if not glyphs:
            return
        if realized:
            positions = (*positions[:1], *[(0.0, 0.0)] * (len(glyphs) - 1))
        record = drawing.DrawDriverString(0, options, glyphs, Points.floats(positions), matrix, font=0)
        if realized:
            if (positions := advanced_positions(self.text, record, font, self._state)) is None:
                raise InvalidOperation("draw_driver_string: the font has no size here, so no advances")
            # Windows writes these positions as if they had been given.
            options ^= DriverStringOption.REALIZED_ADVANCE if self._as_windows else 0
            record = replace(record, options=options, positions=Points.floats(positions))
        box = text_bounds(self.text, record, font, None, self._state)
        self._draw(record, box, font=font, brush=brush)

    # Transforms

    def _transform(self, record: Record, change: Callable[..., Coordinates], *args, **how) -> None:
        coordinates = change(*args, **how)
        world = coordinates.world
        if coordinates is self._state.coordinates or not _finite(world) or world.inverse() is None:
            raise InvalidOperation(f"{type(record).__name__}: the world transform would have no inverse")
        self._change(replace(self._state, coordinates=coordinates), record)

    @_call(matrix=_matrix)
    def set_world_transform(self, matrix: Transform) -> None:
        self._transform(fixed.SetWorldTransform(matrix), self._state.coordinates.with_world, Matrix(*matrix))

    @_call()
    def reset_world_transform(self) -> None:
        self._transform(fixed.ResetWorldTransform(), self._state.coordinates.with_world, Matrix())

    @_call(matrix=_matrix)
    def multiply_world_transform(self, matrix: Transform, append: bool = False) -> None:
        """``append`` puts it after the transform in force instead of before, here and in the next three."""
        record = fixed.MultiplyWorldTransform(matrix, append=bool(append))
        self._transform(record, self._state.coordinates.multiply, Matrix(*matrix), append=append)

    @_call(dx=_real, dy=_real)
    def translate_world_transform(self, dx: float, dy: float, append: bool = False) -> None:
        record = fixed.TranslateWorldTransform(dx, dy, append=bool(append))
        self._transform(record, self._state.coordinates.translate, dx, dy, append=append)

    @_call(sx=_real, sy=_real)
    def scale_world_transform(self, sx: float, sy: float, append: bool = False) -> None:
        record = fixed.ScaleWorldTransform(sx, sy, append=bool(append))
        self._transform(record, self._state.coordinates.scale_world, sx, sy, append=append)

    @_call(angle=_real)
    def rotate_world_transform(self, angle: float, append: bool = False) -> None:
        """Clockwise by degrees."""
        record = fixed.RotateWorldTransform(angle, append=bool(append))
        self._transform(record, self._state.coordinates.rotate, angle, append=append)

    def _set_page(self, unit: int, scale: float) -> None:
        before = self._state.coordinates
        if (before.unit, before.scale) == (unit, scale):
            return
        coordinates = before.with_page(unit, scale)
        if coordinates is before:
            raise InvalidOperation("set_page_scale: scale must be from 1e-9 to 1e9")
        self._change(replace(self._state, coordinates=coordinates), fixed.SetPageTransform(scale, unit=unit))

    @_call(unit=_one_of([unit for unit in UnitType if unit != UnitType.WORLD]))
    def set_page_unit(self, unit: int) -> None:
        self._set_page(unit, self._state.coordinates.scale)

    @_call(scale=_above_zero)
    def set_page_scale(self, scale: float) -> None:
        self._set_page(self._state.coordinates.unit, scale)

    # The clip, which the bounds take no notice of

    @_call(rect=_rect, combine=_combine)
    def set_clip_rect(self, rect: Rect, combine: int = CombineMode.REPLACE) -> None:
        if rect[2] and rect[3]:
            self._change(self._state, fixed.SetClipRect(rect, combine=combine))
            return
        if self._as_windows:
            self._table.replace(self._no_clip, self._no_clip)  # Windows makes another region each time.
        self._change(self._state, fixed.SetClipRegion(region=0, combine=combine), region=self._no_clip)

    @_call(path=_object(Path, empty=True), combine=_combine)
    def set_clip_path(self, path: Path, combine: int = CombineMode.REPLACE) -> None:
        self._change(self._state, fixed.SetClipPath(path=0, combine=combine), path=path)

    @_call(region=_region, combine=_combine)
    def set_clip_region(self, region: Region, combine: int = CombineMode.REPLACE) -> None:
        self._change(self._state, fixed.SetClipRegion(region=0, combine=combine), region=region)

    @_call()
    def reset_clip(self) -> None:
        self._change(self._state, fixed.ResetClip())

    @_call(dx=_real, dy=_real)
    def offset_clip(self, dx: float, dy: float) -> None:
        self._change(self._state, fixed.OffsetClip(dx, dy))

    # Modes, which have a record only if they change

    def _set(self, record: Record, **values) -> None:
        state = replace(self._state, **values)
        if state != self._state:
            self._change(state, record)

    @_call(mode=_one_of(SmoothingMode))
    def set_smoothing_mode(self, mode: int) -> None:
        smooth = mode in SMOOTH
        if self.version == VERSION_1 and mode in SMOOTH[1:]:
            raise UnsupportedOperation("set_smoothing_mode: version 1.0 has only one kind of anti-aliasing")
        self._set(fixed.SetAntiAliasMode(anti_alias=smooth, mode=mode), smoothing=mode)

    @_call(hint=_one_of(TextRenderingHint))
    def set_text_rendering_hint(self, hint: int) -> None:
        self._set(fixed.SetTextRenderingHint(hint=hint), text=replace(self._state.text, hint=hint))

    @_call(contrast=integer(32))
    def set_text_contrast(self, contrast: int) -> None:
        if contrast > HIGHEST_CONTRAST:
            raise InvalidOperation(f"set_text_contrast: contrast must be from 0 to {HIGHEST_CONTRAST}")
        self._set(fixed.SetTextContrast(contrast=contrast), text=self._state.text.with_contrast(contrast))

    @_call(mode=_one_of(InterpolationMode))
    def set_interpolation_mode(self, mode: int) -> None:
        mode = int(INTERPOLATIONS.get(mode, mode))
        self._set(fixed.SetInterpolationMode(mode=mode), interpolation=mode)

    @_call(mode=_one_of(PixelOffsetMode))
    def set_pixel_offset_mode(self, mode: int) -> None:
        coordinates = self._state.coordinates.with_pixel_offset(mode)
        self._set(fixed.SetPixelOffsetMode(mode=mode), coordinates=coordinates)

    @_call(mode=_one_of(CompositingMode))
    def set_compositing_mode(self, mode: int) -> None:
        self._set(fixed.SetCompositingMode(mode=mode), compositing=mode)

    @_call(quality=_one_of(CompositingQuality))
    def set_compositing_quality(self, quality: int) -> None:
        self._set(fixed.SetCompositingQuality(quality=quality), quality=quality)

    @_call(x=_int32, y=_int32)
    def set_rendering_origin(self, x: int, y: int) -> None:
        """Where hatches begin, in pixels."""
        self._set(fixed.SetRenderingOrigin(x, y), origin=(x, y))

    # Saved states

    def _save(self, record: Record, state: State, *, container: bool) -> int:
        before = self._state
        self._change(state, record)
        self._token += 1
        self._saved.append(_Saved(self._token, container, before))
        return self._token

    def _restore(self, token: int, kind: type[Record]) -> None:
        """Nothing happens for what is restored already, by itself or with something saved before it."""
        found = bisect_left(self._saved, token, key=attrgetter("token"))
        found = found if found < len(self._saved) and self._saved[found].token == token else None
        if found is None and token <= self._token:
            return
        if found is None or self._saved[found].container != (kind is fixed.EndContainer):
            raise InvalidOperation("restore and end_container: token must come from save or begin_container")
        self._change(self._saved[found].state, kind(found))
        del self._saved[found:]

    @_call()
    def save(self) -> int:
        """Keep the state for ``restore``, which wants the token that this returns."""
        return self._save(fixed.Save(len(self._saved)), self._state, container=False)

    @_call(token=integer(32))
    def restore(self, token: int) -> None:
        """Take the state back that ``save`` kept, and forget those kept after it."""
        self._restore(token, fixed.Restore)

    @_call(destination=optional(_rect), source=optional(_rect), unit=_physical)
    def begin_container(
        self, destination: Rect | None = None, source: Rect | None = None, unit: int = UnitType.PIXEL
    ) -> int:
        """Begin a picture in the picture, with modes of its own, and return the token for ``end_container``.

        The rectangle ``source``, in ``unit``, comes to ``destination``. Without
        both the coordinates stay as they are. GDI+ begins none for a source
        without an area, and returns 0.
        """
        if (destination is None) != (source is None):
            raise InvalidOperation("begin_container: destination and source go together")
        index, before = len(self._saved), self._state.coordinates
        if destination is None:
            inside, record = before.contain(), fixed.BeginContainerNoParams(index)
        else:
            inside = before.contain_rectangle(destination, source, unit)
            record = fixed.BeginContainer(destination, source, index, unit=unit)
        if inside is None:
            return 0
        if not _finite(inside.container):
            raise InvalidOperation("begin_container: destination and source are too different in size")
        return self._save(record, State(inside, origin=self._state.origin), container=True)

    @_call(token=integer(32))
    def end_container(self, token: int) -> None:
        self._restore(token, fixed.EndContainer)

    # Private data and GDI

    @_call(data=_private)
    def comment(self, data: bytes) -> None:
        self._writer.add(Comment.create(data))

    @contextmanager
    def get_dc(self) -> Iterator[GdiRecorder]:
        """A GDI recorder for the time being, whose records come next in the file: ``with recorder.get_dc() as dc:``.

        It is the same one each time, so that its state stays. Its coordinates
        are the pixels of the device. No other call is possible until the end.
        """
        self._begin_gdi()
        begin = len(self._gdi.records)
        try:
            yield self._gdi
        finally:
            self._end_gdi(self._gdi.records[begin:])

    @_call()
    def _begin_gdi(self) -> None:
        if self._gdi is None:
            self._gdi = GdiRecorder(device=self.device, as_windows=self._as_windows)
        self._gdi.fonts = self.fonts
        self._lent = True

    def _end_gdi(self, records: list) -> None:
        self._lent = False
        for record in records:
            self._left = self._left.after(emf_record_type(record), record)
        self._writer.get_dc(*records)
