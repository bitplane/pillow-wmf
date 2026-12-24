"""The GDI records that GDI+ writes beside its own in a dual file, for programs that know only GDI.

``Fallback`` makes them for one drawing record at a time, from the state and
the objects in force. ``dual`` makes a dual file of one with EMF+ records only.

GDI+ draws the fallback as it draws on any device context, so the calls go to
an ``emf.Recorder``, which writes what GDI does when it records them. A drawing
that this cannot repeat is refused.
"""

from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from itertools import groupby, pairwise
from math import atan2, ceil, degrees, floor, hypot

from ..binary import Limits
from ..constants import (
    ALTERNATE,
    ETO_RTLREADING,
    GM_ADVANCED,
    GM_COMPATIBLE,
    STOCK_OBJECT,
    SYSTEM_FONT,
    TA_BASELINE,
    WINDING,
)
from ..emf import Metafile
from ..emf import RecordType as EmfRecordType
from ..emf.file import Header as EmfHeader
from ..emf.recorder import BLACK_PEN, NULL_BRUSH, NULL_PEN, Recorder
from ..emf.records import UnknownRecord as EmfUnknownRecord
from ..emf.records import record_type as emf_record_type
from ..emf.variable import Comment
from ..gdi import Handle, UnsupportedOperation
from ..mapping import ReferenceDevice
from ..objects import BitmapData, FontRequest, GlyphIndices, RegionGeometry, UnicodeText
from ..text import OUT_TT_ONLY_PRECIS, FontCollection
from ..world import MWT_LEFTMULTIPLY
from . import aliased, drawing, fixed, system
from .areas import UNLIMITED, Area, Box
from .brushes import Brush, HatchBrush, LinearGradientBrush, SolidBrush, TextureBrush
from .clipping import Clipping, Figures, region_area
from .constants import DriverStringOption, FontStyle, LineCap, LineJoin, RecordType, TextRenderingHint, UnitType
from .coordinates import Coordinates, Device
from .driver_strings import placed_driver_string
from .graphics import Graphics
from .hatches import PATTERNS, SOFTENED
from .inks import SolidInk
from .objects import Font, StringFormat
from .outline import BEZIER, KIND, Outline, bounds, polyline
from .pens import Pen
from .penstyle import PenStyle
from .pixel_outlines import pixel_outlines
from .player import Player, comment_data
from .records import Record, UnknownRecord, interpret_record, record_type
from .regions import Region
from .scripts import code_units
from .single import (
    EPSILON,
    IDENTITY,
    Matrix,
    PointF,
    RectF,
    add,
    device_length,
    f32,
    floor_int,
    pixel_edge,
    pixels_around,
    rounded,
)
from .state import State
from .stream import Payload
from .string_layout import Rule
from .table import ObjectTable
from .text_engine import Text, TextEngine
from .validation import accepted, file_header
from .writer import DRAWING, Writer

WHITE_BRUSH = 0
SCALE = 16  # GDI gets the shapes in sixteenths of a pixel, with a world transform that divides by it.
XOR_BRUSH = 0x5A0049
MASKED_BRUSH = 0xA000C9  # The brush where the picture is set, nothing elsewhere.
NOTHING = 0xAA0029
MASK_PEN, COPY_PEN = 9, 13
GEOMETRIC_PEN = 0x10000
PEN_CAPS = {LineCap.SQUARE: 0x100, LineCap.ROUND: 0}  # The others are flat.
PEN_JOINS = {LineJoin.MITER: 0x2000, LineJoin.BEVEL: 0x1000, LineJoin.ROUND: 0, LineJoin.MITER_CLIPPED: 0x2000}
TEXT_QUALITY = {
    TextRenderingHint.SYSTEM_DEFAULT: 0,
    TextRenderingHint.SINGLE_BIT_PER_PIXEL_GRID_FIT: 3,
    TextRenderingHint.SINGLE_BIT_PER_PIXEL: 3,
    TextRenderingHint.ANTIALIAS_GRID_FIT: 4,
    TextRenderingHint.ANTIALIAS: 4,
    TextRenderingHint.CLEAR_TYPE_GRID_FIT: 5,
}
THIN_PEN = 0x10200
ROUND_PEN = 0x11200  # Of the outline around an area that stands for a stroke.
DEFAULT_MITER_LIMIT = 10
WHITE, BLACK = 0xFFFFFF, 0
HATCH = bytes((40, 0, 0, 0, 8, 0, 0, 0, 8, 0, 0, 0, 1, 0, 1, 0, 0, 0, 0, 0, 32)) + bytes(19)
HALFTONE = HATCH + b"\0\0\0\0\xff\xff\xff\0"
UNFINISHED = "The GDI records of a dual file cannot be made yet for {}"

type Point = tuple[int, int]
type Paint = int | HatchBrush


def ceiling_int(value: float) -> int:
    return -floor_int(-value)


def _colour(argb: int) -> int:
    """What GDI takes for a colour, which has no alpha there."""
    return argb >> 16 & 255 | argb & 0xFF00 | (argb & 255) << 16


def _scale(box: Box) -> int:
    """The finest part of a pixel, up to a sixteenth, with which GDI can still have a box in 16 bits."""
    scale = SCALE
    while scale > 1 and not all(-0x8000 <= edge * scale <= 0x7FFF for edge in box):
        scale >>= 1
    return scale


def _pixels_within(box: RectF) -> Box:
    x, y, width, height = box
    return floor_int(x), floor_int(y), ceiling_int(add(x, width)), ceiling_int(add(y, height))


def _joined(outline: Iterable[Point]) -> tuple[Point, ...]:
    """A closed outline without the points on straight lines. Only a slope that it begins with stays apart."""
    points = list(outline)
    return tuple(
        (x, y)
        for i, ((x0, y0), (x, y), (x1, y1)) in enumerate(
            zip(points[-1:] + points[:-1], points, points[1:] + points[:1], strict=True)
        )
        if (x - x0) * (y1 - y) != (x1 - x) * (y - y0) or i == 1 and x0 != x and y0 != y
    )


# How many levels of alpha leave a pixel white, in a square of 8 by 8 that repeats, from below.
DITHER = (
    bytes((0, 32, 8, 40, 2, 34, 10, 42)),
    bytes((48, 16, 56, 24, 50, 18, 58, 26)),
    bytes((12, 44, 4, 36, 14, 46, 6, 38)),
    bytes((60, 28, 52, 20, 62, 30, 54, 22)),
    bytes((3, 35, 11, 43, 1, 33, 9, 41)),
    bytes((51, 19, 59, 27, 49, 17, 57, 25)),
    bytes((15, 47, 7, 39, 13, 45, 5, 37)),
    bytes((63, 31, 55, 23, 61, 29, 53, 21)),
)
OPAQUE = 64


def _level(color: Paint) -> int:
    """How many of the 64 pixels of the pattern a colour paints. The hatches that come here are opaque."""
    if isinstance(color, HatchBrush):
        return OPAQUE
    return (color >> 24) + 2 >> 2


def _text_color(brush: Brush) -> int:
    """The one colour that text has in GDI."""
    if isinstance(brush, SolidBrush):
        return _colour(brush.color)
    if isinstance(brush, HatchBrush):
        pairs = zip(brush.foreground.to_bytes(4, "little"), brush.background.to_bytes(4, "little"), strict=True)
        return _colour(int.from_bytes(bytes(one + other + 1 >> 1 for one, other in pairs), "little"))
    if isinstance(brush, LinearGradientBrush):
        return _colour(brush.colors[0])
    if isinstance(brush, TextureBrush):
        return 0x808080
    raise UnsupportedOperation(UNFINISHED.format(f"text with a {type(brush).__name__}"))


@dataclass(frozen=True)
class _Lines:
    """The figures of an outline in whole numbers of ``scale`` to a pixel."""

    points: tuple[Point, ...]
    outline: Outline

    @classmethod
    def of(cls, outline: Outline, matrix: Matrix, scale: int) -> "_Lines":
        points = matrix.transform(outline.points)
        return cls(tuple((pixel_edge(f32(x * scale)), pixel_edge(f32(y * scale))) for x, y in points), outline)

    def pixels(self, scale: int) -> Box:
        """What a transparent colour covers: from a corner that is rounded towards zero, a pixel more than needed."""
        (left, right), (top, bottom) = ((min(axis), max(axis)) for axis in zip(*self.points, strict=True))
        x, y = int(left / scale), int(top / scale)
        return x, y, x + ceil((right - left) / scale) + 1, y + ceil((bottom - top) / scale) + 1

    def figures(self) -> list[tuple[tuple[Point, ...], bytes, bool]]:
        return [
            (self.points[part.first : part.last + 1], self.outline.types[part.first : part.last + 1], part.closed)
            for part in self.outline.figures()
        ]


class Fallback:
    """Draws EMF+ records on a ``Recorder`` as GDI+ does, keeping its brushes from one to the next.

    ``surface`` is the picture in pixels, for what has no other limits.
    """

    def __init__(self, recorder: Recorder, surface: Box, engine: TextEngine):
        self.gdi = recorder
        self.surface = surface
        self.engine = engine
        self.started = False
        self._brush: tuple[int, Handle] | None = None
        self._pattern: Handle | None = None
        self._patterns = 0
        self._stock: dict[int, Handle] = {}
        self._font: tuple[FontRequest, Handle] | None = None
        # What a drawing selects again when it is done. A program that has had the device context can change them.
        self.pen, self.brush = self.stock(BLACK_PEN), self.stock(WHITE_BRUSH)

    def draw(self, record: Record, state: State, objects: ObjectTable) -> tuple:
        """The GDI records of a drawing record. ``state`` has a clip without the limits of a target."""
        before = len(self.gdi.records)
        draw = self._DRAW.get(type(record))
        if draw is None:
            raise UnsupportedOperation(UNFINISHED.format(f"EMF+ {record.kind.name}"))
        draw(self, record, state, objects)
        return tuple(self.gdi.records[before:])

    def lend(self) -> tuple:
        """The records before a GetDC, after which the program draws with GDI itself."""
        before = len(self.gdi.records)
        if self.started:
            self.gdi.restore_dc(-1)
            self.started = False
        return tuple(self.gdi.records[before:])

    def finish(self, box: tuple[int, int, int, int]) -> tuple:
        """The records at the end: one without effect for the bounds, x, y, width and height, of the drawing."""
        before = len(self.gdi.records)
        self._start()
        self.gdi.pat_blt(*box, NOTHING)
        return tuple(self.gdi.records[before:]) + self.lend()

    # The device context

    def _start(self) -> None:
        if not self.started:
            self.gdi.save_dc()
            self.gdi.set_icm_mode(1)
            self.started = True

    @contextmanager
    def _clip(self, state: State, box: Box) -> Iterator[None]:
        """Clip what is drawn in a box, which some of the clip must overlap."""
        self._start()
        clip = state.clip
        if clip.area.encloses(box):
            yield
            return
        self.gdi.save_dc()
        if clip.area.bands is None:
            self.gdi.intersect_clip_rect(*clip.area.box)
        else:
            if isinstance(clip.shape, Figures):
                figures = self._path_clip(clip.shape)
            else:
                outlines = pixel_outlines(clip.area & Area(box), winding=False)
                figures = [(_joined(outline), b"", True) for outline in outlines]
            self.gdi.begin_path()
            with self._fill_mode(False):
                self._polygons(figures)
                self.gdi.end_path()
                self.gdi.select_clip_path(1)
        yield
        self.gdi.restore_dc(-1)

    @staticmethod
    def _path_clip(shape: Figures) -> list:
        if shape.outline.curved or shape.outline.winding:
            raise UnsupportedOperation(UNFINISHED.format("a clip of one path with curves or the winding rule"))
        points = shape.matrix.transform(shape.outline.points)
        for across, down in shape.moves:
            points = [(add(across, x), add(down, y)) for x, y in points]
        return _Lines.of(replace(shape.outline, points=tuple(points)), IDENTITY, 1).figures()

    @contextmanager
    def _scaled(self, scale: int) -> Iterator[None]:
        if scale == 1:
            yield
            return
        self.gdi.set_graphics_mode(GM_ADVANCED)
        self.gdi.modify_world_transform(1 / scale, 0, 0, 1 / scale, 0, 0, MWT_LEFTMULTIPLY)
        yield
        self.gdi.modify_world_transform(scale, 0, 0, scale, 0, 0, MWT_LEFTMULTIPLY)
        self.gdi.set_graphics_mode(GM_COMPATIBLE)

    def stock(self, index: int) -> Handle:
        if index not in self._stock:
            self._stock[index] = self.gdi.get_stock_object(index)
        return self._stock[index]

    @contextmanager
    def _without_pen(self) -> Iterator[None]:
        self.gdi.select_object(self.stock(NULL_PEN))
        yield
        self.gdi.select_object(self.pen)

    @contextmanager
    def _fill_mode(self, winding: bool) -> Iterator[None]:
        self.gdi.set_polygon_fill_mode(WINDING if winding else ALTERNATE)
        yield
        self.gdi.set_polygon_fill_mode(ALTERNATE)

    # Brushes

    def _prepare(self, color: int) -> int:
        """Delete the brush of the last drawing if it has another colour. Returns the colour for GDI."""
        colour = _colour(color)
        if self._brush is not None and self._brush[0] != colour:
            self.gdi.delete_object(self._brush[1])
            self._brush = None
        return colour

    def _solid(self, colour: int) -> Handle:
        if self._brush is None:
            self._brush = colour, self.gdi.create_brush(0, colour, 0)
        return self._brush[1]

    @contextmanager
    def _masked(self, colour: int, box, *, combined: bool = True) -> Iterator[None]:
        """Paint a part of the pixels of a shape: those where the brush of the pattern is black.

        The colour goes over the ``box`` with XOR twice, and what the shape makes black in between keeps it.
        """
        left, top, right, bottom = box
        place = left, top, right - left, bottom - top
        if self._pattern is not None:
            self.gdi.delete_object(self._pattern)
            self._pattern = None
        self.gdi.select_object(self._solid(colour))
        self.gdi.pat_blt(*place, XOR_BRUSH)
        if combined:
            self.gdi.set_rop2(MASK_PEN)
        self.gdi.set_text_color(WHITE)
        yield
        self.gdi.set_text_color(BLACK)
        if combined:
            self.gdi.set_rop2(COPY_PEN)
        self.gdi.pat_blt(*place, XOR_BRUSH)
        self.gdi.select_object(self.brush)

    def _halftone_brush(self, color: int) -> Handle:
        """A pattern that is black wherever the colour is painted. It moves from one drawing to the next."""
        level, count = _level(color), self._patterns
        self._patterns += 1
        rows = (DITHER[(y + 1 + (count >> 3)) % 8] for y in range(8))
        bits = b"".join(
            bytes((sum((row[(x + count) % 8] >= level) << 7 - x for x in range(8)), 0, 0, 0)) for row in rows
        )
        self._pattern = self.gdi.create_dib_pattern_brush(5, 0, BitmapData("dib", HALFTONE + bits))
        return self._pattern

    def _hatch(self, brush: HatchBrush) -> Handle:
        """The two colours of a hatch in a square of 8 by 8, which starts at the origin of the device."""
        rows = PATTERNS[8 * brush.style :][:8]
        colors = b"".join((color & 0xFFFFFF).to_bytes(4, "little") for color in (brush.background, brush.foreground))
        bits = b"".join(bytes((row, 0, 0, 0)) for row in reversed(rows))
        return self.gdi.create_dib_pattern_brush(5, 0, BitmapData("dib", HATCH + colors + bits))

    def _fill(
        self,
        color: Paint,
        state: State,
        box: Box,
        shape: Callable[[int], tuple[Box, Callable[[], None]]],
        white: int | None = WHITE,
    ) -> None:
        """Fill within a box what ``shape`` returns for a scale, after the box that its transparent colour takes.

        The colour ``white`` needs no brush of its own.
        """
        if not _level(color) or not state.clip.area.overlaps(box):
            return
        scale = _scale(box)
        inner, draw = shape(scale)
        if isinstance(color, HatchBrush):
            with self._clip(state, box):
                with self._scaled(scale):
                    hatch = self._hatch(color)
                    self.gdi.select_object(hatch)
                    draw()
                    self.gdi.select_object(self.brush)
                self.gdi.delete_object(hatch)
            return
        colour = self._prepare(color)
        with self._clip(state, box):
            if _level(color) == OPAQUE:
                with self._scaled(scale):
                    self.gdi.select_object(self.stock(WHITE_BRUSH) if colour == white else self._solid(colour))
                    draw()
                    self.gdi.select_object(self.brush)
                return
            with self._masked(colour, inner), self._scaled(scale):
                self.gdi.select_object(self._halftone_brush(color))
                draw()
                self.gdi.select_object(self._solid(colour))

    def _fill_masked_rectangles(self, color: Paint, state: State, box: Box, scale: int, places: list[Box]) -> None:
        """Upright rectangles need no shape."""
        colour = self._prepare(color)
        with self._clip(state, box), self._masked(colour, box, combined=False), self._scaled(scale):
            self.gdi.select_object(self._halftone_brush(color))
            with self._without_pen():
                for left, top, right, bottom in places:
                    self.gdi.pat_blt(left, top, right - left, bottom - top, MASKED_BRUSH)
            self.gdi.select_object(self._solid(colour))

    # Figures

    def _path(self, figures) -> None:
        """Draw figures into a path."""
        gdi = self.gdi
        gdi.begin_path()
        for points, types, closed in figures:
            if len(figures) == 1 and len(points) > 1 and all(kind & KIND == BEZIER for kind in types[1:]):
                gdi.poly_bezier(points)
                break
            gdi.move_to(*points[0])
            rest = iter(points[1:])
            for curved, run in groupby(types[1:], lambda kind: kind & KIND == BEZIER):
                part = tuple(next(rest) for _ in run)
                if curved:
                    gdi.poly_bezier_to(part)
                elif len(part) == 1:
                    gdi.line_to(*part[0])
                else:
                    gdi.polyline_to(part)
            if closed:
                gdi.close_figure()
        gdi.end_path()

    def _filled(self, lines: _Lines) -> None:
        figures = lines.figures()
        with self._fill_mode(lines.outline.winding):
            if lines.outline.curved:
                self._path(figures)
                self.gdi.fill_path()
            else:
                with self._without_pen():
                    self._polygons(figures)

    def _polygons(self, figures) -> None:
        if len(figures) == 1:
            self.gdi.polygon(figures[0][0])
        else:
            self.gdi.poly_polygon(tuple((*points, points[0]) for points, _, _ in figures))

    # Drawing records

    def _ink(self, brush: Brush, record: Record) -> Paint:
        if isinstance(brush, SolidBrush):
            return brush.color
        if (
            isinstance(brush, HatchBrush)
            and _level(brush.foreground) == _level(brush.background) == OPAQUE
            and brush.style not in SOFTENED
            and 8 * brush.style < len(PATTERNS)
        ):
            return brush
        raise UnsupportedOperation(UNFINISHED.format(f"EMF+ {record.kind.name} with a {type(brush).__name__}"))

    def _shape(self, record: Record, state: State, objects: ObjectTable) -> None:
        shape, source = aliased.SHAPES[type(record)], record
        if shape.names is not None:
            field, kind = shape.names
            if (source := objects.get(getattr(record, field), kind)) is None:
                return
        figures = shape.figures(source)
        matrix = state.coordinates.matrix
        if shape.fill is not None:
            brush = SolidBrush(record.brush) if record.color_brush else objects.get(record.brush, Brush)
            if brush is not None:
                color = self._ink(brush, record)
                if shape.fill is aliased.fill_rectangles:
                    # Brushes with more than a colour paint one rectangle after the other.
                    for rects in [figures] if isinstance(color, int) else [[rect] for rect in figures]:
                        self._fill_rectangles(rects, color, state)
                elif shape.fill is aliased.fill_region:
                    self._fill_region(figures, color, state)
                elif len(figures.points) > 2 and aliased.drawable(box := bounds(figures.points, matrix)):

                    def filled(scale):
                        lines = _Lines.of(figures, matrix, scale)
                        return lines.pixels(scale), lambda: self._filled(lines)

                    self._fill(color, state, pixels_around(box), filled)
        if shape.stroke is not None and (pen := objects.get(record.pen, Pen)) is not None:
            ink, style = self._ink(pen.brush, record), PenStyle.of(pen)
            if shape.stroke is aliased.stroke_rectangles:
                for rect in figures:
                    if rect[2] > EPSILON and rect[3] > EPSILON:
                        self._stroke(ink, aliased.rectangle(rect), style, matrix, state)
            elif figures.points and aliased.drawable(bounds(figures.points, matrix)):
                self._stroke(ink, figures, style, matrix, state)

    def _fill_rectangles(self, rects: Iterable[RectF], color: Paint, state: State) -> None:
        matrix = state.coordinates.matrix
        outlines = [aliased.rectangle(rect) for rect in rects if rect[2] > 0 and rect[3] > 0]
        if not outlines:
            return
        around = bounds([point for outline in outlines for point in outline.points], matrix)
        if not aliased.drawable(around):
            return
        if not matrix.simple:

            def turned(scale):
                shapes = [_Lines.of(outline, matrix, scale) for outline in outlines]
                whole = _Lines(tuple(point for lines in shapes for point in lines.points), outlines[0])
                return whole.pixels(scale), lambda: [self._filled(lines) for lines in shapes]

            self._fill(color, state, pixels_around(around), turned)
            return
        self._fill_upright(outlines, matrix, color, state, _pixels_within(around))

    def _fill_upright(
        self,
        outlines: list[Outline],
        matrix: Matrix,
        color: int,
        state: State,
        box: Box,
        white: int | None = WHITE,
    ) -> None:
        if not _level(color) or not state.clip.area.overlaps(box):
            return
        scale = _scale(box)
        places = []
        for outline in outlines:
            (left, top), _, (right, bottom), _ = _Lines.of(outline, matrix, scale).points
            places.append((left, top, right, bottom))
        if _level(color) != OPAQUE:
            self._fill_masked_rectangles(color, state, box, scale, places)
            return

        def draw():
            with self._without_pen():
                for left, top, right, bottom in places:
                    self.gdi.polygon(((left, top), (left, bottom), (right, bottom), (right, top), (left, top)))

        self._fill(color, state, box, lambda scale: (box, draw), white)

    def _fill_region(self, region: Region, color: Paint, state: State) -> None:
        area = region_area(region, state.coordinates.matrix, UNLIMITED.box) & Area(self.surface)
        if area.empty:
            raise UnsupportedOperation(UNFINISHED.format("an empty region"))
        if not _level(color) or not state.clip.area.overlaps(area.box):
            return
        geometry = RegionGeometry(area.boxes)

        def fill(brush):
            region = self.gdi.create_region(geometry)
            self.gdi.fill_region(region, brush)
            self.gdi.delete_object(region)

        colour = WHITE if isinstance(color, HatchBrush) else self._prepare(color)
        with self._clip(state, area.box):
            if isinstance(color, HatchBrush):
                fill(hatch := self._hatch(color))
                self.gdi.delete_object(hatch)
                return
            if _level(color) == OPAQUE:
                fill(self.stock(WHITE_BRUSH) if colour == WHITE else self._solid(colour))
            else:
                with self._masked(colour, area.box):
                    fill(self._halftone_brush(color))

    def _clear(self, record: fixed.Clear, state: State, objects: ObjectTable) -> None:
        # On the device context of a metafile, everything is a single pixel.
        self._fill_upright([aliased.rectangle((0.0, 0.0, 1.0, 1.0))], IDENTITY, record.color, state, (0, 0, 1, 1), None)

    def _stroke(self, ink: Paint, outline: Outline, style: PenStyle, matrix: Matrix, state: State) -> None:
        coordinates = state.coordinates
        reach = style.reach(matrix, coordinates.device.dpi_x, len(outline.points))
        x, y, width, height = bounds(outline.points, matrix)
        box = pixels_around((x - reach, y - reach, width + 2 * reach, height + 2 * reach))
        if not _level(ink) or not state.clip.area.overlaps(box):
            return
        if isinstance(ink, HatchBrush) or _level(ink) != OPAQUE or not self._plain(style):
            self._stroke_area(outline, style, ink, matrix, state, box)
            return
        scale = _scale(box)
        lines = _Lines.of(outline, matrix, scale)
        width = style.width
        if not style.world:
            width = device_length(width, style.unit, coordinates.device.dpi_x)
        elif matrix.kind > 1:
            width *= matrix.axes()[0]
        size = rounded(width * scale)
        thin = size <= 0
        mitered = not thin and style.join in (LineJoin.MITER, LineJoin.MITER_CLIPPED)
        self._start()
        if mitered:
            self.gdi.set_miter_limit(int(style.miter_limit))
        with self._clip(state, box), self._scaled(scale):
            kind = THIN_PEN if thin else GEOMETRIC_PEN | PEN_CAPS.get(style.start_cap, 0x200) | PEN_JOINS[style.join]
            handle = self.gdi.ext_create_pen(kind, max(size, 1), _colour(ink))
            self.gdi.select_object(handle)
            self.gdi.select_object(self.stock(NULL_BRUSH))
            self._stroked(lines)
            self.gdi.select_object(self.pen)
            self.gdi.select_object(self.brush)
        self.gdi.delete_object(handle)
        if mitered:
            self.gdi.set_miter_limit(DEFAULT_MITER_LIMIT)

    def _stroke_area(
        self, outline: Outline, style: PenStyle, color: Paint, matrix: Matrix, state: State, box: Box
    ) -> None:
        """Draw what a pen covers as an area, with an outline of a pixel if it is opaque."""
        device = state.coordinates.device
        stage = aliased.Stage(matrix, UNLIMITED, SolidInk(0), device.dpi_x, dpi_y=device.dpi_y)
        if style.inset and any(part.closed for part in outline.figures()):
            if style.dashed or style.compound:
                raise UnsupportedOperation(UNFINISHED.format("an inset pen with dashes or several lines"))
            polygons = aliased.inset_area(outline, style, stage)
            area = polygons and (
                polyline(((x / SCALE, y / SCALE) for x, y in _joined(points)), closed=True) for points in polygons
            )
        else:
            area = aliased.stroke_area(outline, style, stage)
        if area is None:
            raise UnsupportedOperation(UNFINISHED.format("a pen that covers nothing"))
        whole = sum(area, Outline(winding=True))
        if isinstance(color, HatchBrush) or _level(color) != OPAQUE:

            def masked(scale):
                lines = _Lines.of(whole, IDENTITY, scale)
                return lines.pixels(scale), lambda: self._filled(lines)

            self._fill(color, state, box, masked)
            return
        scale = _scale(box)
        lines = _Lines.of(whole, IDENTITY, scale)
        colour = self._prepare(color)
        with self._clip(state, box), self._scaled(scale):
            pen = self.gdi.ext_create_pen(ROUND_PEN, scale, colour)
            self.gdi.select_object(pen)
            self.gdi.select_object(self._solid(colour))
            with self._fill_mode(True):
                figures = lines.figures()
                if lines.outline.curved:
                    self._path(figures)
                    self.gdi.stroke_and_fill_path()
                else:
                    self._polygons(figures)
            self.gdi.select_object(self.brush)
            self.gdi.select_object(self.pen)
        self.gdi.delete_object(pen)

    @staticmethod
    def _plain(style: PenStyle) -> bool:
        """Whether a pen of GDI draws like this one."""
        return not (style.dashed or style.compound or style.anchored or style.transform.kind)

    def _stroked(self, lines: _Lines) -> None:
        figures = lines.figures()
        points, types, closed = figures[0]
        if len(figures) > 1 or len({kind & KIND for kind in types[1:]}) > 1:
            self._path(figures)
            self.gdi.stroke_path()
        elif lines.outline.curved:
            self.gdi.poly_bezier(points)
        elif closed:
            self.gdi.polygon(points)
        else:
            self.gdi.polyline(points)

    # Text

    def _text(self, record: drawing.DrawString | drawing.DrawDriverString, state: State, objects: ObjectTable) -> None:
        brush = SolidBrush(record.brush) if record.color_brush else objects.get(record.brush, Brush)
        if brush is None or (font := objects.get(record.font, Font)) is None:
            return
        coordinates, mode = state.coordinates, state.text
        device = coordinates.device
        page, _ = device.page(coordinates.unit, coordinates.scale)
        stage = aliased.Stage(coordinates.matrix, state.clip.area, SolidInk(0), device.dpi_x, None, device.dpi_y)
        if isinstance(record, drawing.DrawString):
            from .strings import placed_string  # Most files have none to lay out.

            format = objects.get(record.format, StringFormat)
            characters = record.text
            _, items, _ = placed_string(self.engine, record, format, font, stage, mode, page, simple=False)
            parts = [(item, getattr(item, "realization", None)) for item in items]
        else:
            characters = "".join(map(chr, record.glyphs))
            parts = placed_driver_string(self.engine, record, font, stage, mode, page)
        color = _text_color(brush)
        for item, realization in parts:
            if isinstance(item, Rule):
                style = PenStyle(item.width, UnitType.PIXEL, miter_limit=DEFAULT_MITER_LIMIT)
                self._stroke(self._ink(brush, record), polyline((item.start, item.end)), style, IDENTITY, state)
                continue
            if realization.source is None:
                points = [item.stage.matrix.mapper()(*point) for point in item.world_origins(realization)]
            else:
                points = item.origins(realization)
            string, texts = isinstance(record, drawing.DrawString), None
            if string:
                texts = self._characters(item, characters)
            elif record.options & DriverStringOption.CMAP_LOOKUP:
                texts = characters
            self._run(item, texts, points, string, color, mode, state)

    def _characters(self, text: Text, characters: str) -> str:
        """The characters that a run of glyphs is for."""
        units = code_units(characters)
        known = dict(zip(self.engine.character_glyphs(text.face, units), units, strict=True))
        if any(index not in known for index in text.glyphs):
            raise UnsupportedOperation(UNFINISHED.format("glyphs that are not those of single characters"))
        return "".join(known[index] for index in text.glyphs)

    @staticmethod
    def _advance(text: Text, index: int) -> int:
        """How far a glyph goes in whole pixels."""
        matrix = text.baseline
        return rounded(text.drawn_design_advance(index) * hypot(matrix.m11, matrix.m12)) + text.bold

    @staticmethod
    def _cells(text: Text, points: Sequence[PointF], characters: bool) -> Box:
        """The pixels of the cells of glyphs, with the space beside them that a string has."""
        matrix, metrics = text.baseline, text.face.design_metrics
        beside = text.face.units_per_em / 6 if characters else 0
        corners = [
            (x + across * matrix.m11 + down * matrix.m21, y + across * matrix.m12 + down * matrix.m22)
            for index, (x, y) in zip(text.glyphs, points, strict=True)
            for across in (-beside, text.drawn_design_advance(index) + beside)
            for down in (-metrics.ascent, metrics.descent)
        ]
        (left, right), (top, bottom) = ((min(edges), max(edges)) for edges in zip(*corners, strict=True))
        return pixels_around((left, top, right - left, bottom - top))

    def _run(self, text: Text, characters: str | None, points: Sequence[PointF], string: bool, color, mode, state):
        """Glyphs of one font: together if they stand on a line across, or else one by one."""
        matrix = text.baseline
        determinant = matrix.m11 * matrix.m22 - matrix.m12 * matrix.m21
        if determinant <= 0:
            raise UnsupportedOperation(UNFINISHED.format("mirrored text"))
        if text.vertical:
            raise UnsupportedOperation(UNFINISHED.format("vertical text"))
        backward = getattr(text, "backward", False)
        if backward and len(points) > 1:
            raise UnsupportedOperation(UNFINISHED.format("text from right to left"))
        height = rounded(hypot(matrix.m21, matrix.m22) * text.face.units_per_em)
        angle = rounded(-degrees(atan2(matrix.m12, matrix.m11)) * 10) % 3600
        request = FontRequest(
            height=-height,
            escapement=angle,
            orientation=angle,
            weight=700 if text.font.style & FontStyle.BOLD else 400,
            italic=int(bool(text.font.style & FontStyle.ITALIC)),
            out_precision=OUT_TT_ONLY_PRECIS,
            quality=TEXT_QUALITY[mode.hint],
            face_name=text.face.family,
        )
        gdi = self.gdi
        self._start()
        gdi.set_background_mode(1)
        gdi.set_text_color(color)
        gdi.set_text_alignment(TA_BASELINE)
        if self._font is None or self._font[0] != request:
            if self._font is not None:
                gdi.delete_object(self._font[1])
            self._font = request, gdi.create_font(request)
        gdi.select_object(self._font[1])
        world, last = state.coordinates.matrix, self._advance(text, text.glyphs[-1]) if string else 0
        alone = world.m12 or world.m21
        whole = [(rounded(x), rounded(y)) for x, y in points]
        starts = [0, *(i for i in range(1, len(points)) if alone or whole[i][1] != whole[i - 1][1]), len(points)]
        steps = [abs(rounded(x1 - x0)) for (x0, _), (x1, _) in pairwise(points)] + [last]
        if alone and string:
            steps = [self._advance(text, index) for index in text.glyphs]
        with self._clip(state, self._cells(text, points, string)):
            for start, end in pairwise(starts):
                if characters is None:
                    run = GlyphIndices(tuple(text.glyphs[start:end]))
                else:
                    run = UnicodeText(characters[start:end])
                options = ETO_RTLREADING if backward else 0
                gdi.ext_text_out(*whole[start], run, options, None, tuple(steps[start:end]))
        gdi.select_object(self.stock(SYSTEM_FONT))

    _DRAW = {
        fixed.Clear: _clear,
        **dict.fromkeys(aliased.SHAPES, _shape),
        drawing.DrawString: _text,
        drawing.DrawDriverString: _text,
    }


# Whole files


def _surface(header: EmfHeader) -> Box:
    """The pixels that the picture frame reaches."""
    left, top, right, bottom = (
        edge / 100 * pixels / size
        for edge, pixels, size in zip(header.frame, header.device * 2, header.millimetres * 2, strict=True)
    )
    return floor(left), floor(top), ceil(right) + 1, ceil(bottom) + 1


class _Program:
    """Copies the GDI records of a program, whose objects share the handle table with those of the fallback."""

    def __init__(self, fallback: Fallback):
        self.fallback, self.gdi = fallback, fallback.gdi
        self.objects: dict[int, tuple[int, Handle | None]] = {}
        self.saved: list[tuple[Handle, Handle]] = []

    def copy(self, record):
        kind = emf_record_type(record)
        if isinstance(record, EmfUnknownRecord):
            return record
        if kind == EmfRecordType.SAVEDC:
            self.saved.append((self.fallback.pen, self.fallback.brush))
        elif kind == EmfRecordType.RESTOREDC:
            self._restore(record.saved_dc)
        elif kind == EmfRecordType.SELECTOBJECT:
            self._select(record.object_index)
        elif kind in CREATIONS:
            self.objects[record.object_index] = self._new(CREATIONS[kind])
        slot, handle = self.objects.get(getattr(record, "object_index", 0), (None, None))
        if kind in (EmfRecordType.DELETEOBJECT, EmfRecordType.DELETECOLORSPACE) and handle is not None:
            del self.objects[record.object_index]
            self.gdi.delete_object(handle)
        if slot is not None:
            record = replace(record, object_index=slot)
        if getattr(record, "brush", 0) in self.objects:
            record = replace(record, brush=self.objects[record.brush][0])
        return record

    def _new(self, create: Callable[[Recorder], Handle]) -> tuple[int, Handle]:
        """An object that stands for the program's, and its slot, which it gets when it is selected first."""
        handle = create(self.gdi)
        before = len(self.gdi.records)
        self.gdi.select_object(handle)
        slot = self.gdi.records[before].object_index
        self.gdi.select_object(self.fallback.pen)
        self.gdi.select_object(self.fallback.brush)
        return slot, handle

    def _select(self, index: int) -> None:
        if index & STOCK_OBJECT:
            handle = self.fallback.stock(index & ~STOCK_OBJECT)
        elif (handle := self.objects.get(index, (0, None))[1]) is None:
            return
        self.gdi.select_object(handle)
        if handle.kind == "pen":
            self.fallback.pen = handle
        elif handle.kind == "brush":
            self.fallback.brush = handle

    def _restore(self, level: int) -> None:
        level = len(self.saved) + level if level < 0 else level - 1
        if 0 <= level < len(self.saved):
            self.fallback.pen, self.fallback.brush = self.saved[level]
            del self.saved[level:]
            self.gdi.select_object(self.fallback.pen)
            self.gdi.select_object(self.fallback.brush)


def _any_pen(gdi: Recorder) -> Handle:
    return gdi.create_pen(0, 1, 0)


def _any_brush(gdi: Recorder) -> Handle:
    return gdi.create_brush(0, 0, 0)


# All slots are alike, so a brush stands for the objects that a drawing of the fallback does not put back.
CREATIONS = {kind: _any_brush for kind in EmfRecordType if "CREATE" in kind.name} | {
    EmfRecordType.CREATEPEN: _any_pen,
    EmfRecordType.EXTCREATEPEN: _any_pen,
}


class _Conversion:
    """One file becoming a dual one."""

    def __init__(self, metafile: Metafile, fonts: FontCollection | None, limits: Limits | None):
        header = file_header(metafile)
        if header is None or header.dual:
            raise ValueError("Only a file with EMF+ records alone can become a dual one")
        self.source, self.header = metafile, header
        source = metafile.header
        self.recorder = Recorder(
            device=ReferenceDevice(tuple(source.device), tuple(source.millimetres), micrometres=source.micrometres),
            fonts=fonts,
            as_windows=True,
        )
        self.player = Player(metafile, Graphics(1, 1, fonts=fonts, limits=limits), strict=True, limits=limits)
        self.fallback = Fallback(self.recorder, _surface(source), self.player.graphics.text)
        self.program = _Program(self.fallback)
        self.player.state = State(Coordinates(device=Device.of(header)), clip=Clipping.within(UNLIMITED))
        self.writer = Writer(dual=True)

    def run(self) -> Metafile:
        records, box = self._records()
        for record in records:
            data = comment_data(record)
            if data is not None:
                payload = Payload.from_bytes(data, limits=self.player.limits)
                if not payload.valid:
                    raise ValueError("An EMF+ comment is damaged")
                for item in self.player.within_budget(payload.records):
                    self._play(item)
            elif self.player.lent and emf_record_type(record) != EmfRecordType.EOF:
                self.writer.gdi(self.program.copy(record))
        if box is not None:
            self.writer.gdi(*self.fallback.finish(box))
        # Without bounds, GDI+ only notices after the last comment that the device context has to be restored.
        return self._file(self.fallback.lend())

    def _records(self) -> tuple[tuple, tuple[int, int, int, int] | None]:
        """The records without those of the end, which have the bounds of the drawing if there is one."""
        records = self.source.records
        for index in range(len(records) - 1, 1, -1):
            record = records[index]
            if emf_record_type(record) == EmfRecordType.BITBLT and getattr(record, "rop", None) == NOTHING:
                box = record.x, record.y, record.width, record.height
                return records[: index - 2] + records[index + 2 :], box
        return records, None

    def _play(self, record: Record | UnknownRecord) -> None:
        player, kind = self.player, record_type(record)
        if kind in (RecordType.HEADER, RecordType.ENDOFFILE):
            return
        if kind == RecordType.GETDC and (waiting := self.fallback.lend()):
            self.writer.gdi(*waiting)
        self.writer.add(record)
        player.lent = False
        if kind == RecordType.OBJECT:
            player.objects.add(record)
            return
        read = interpret_record(record.type, record.flags, record.data) if isinstance(record, UnknownRecord) else record
        if not accepted(read):
            if kind in DRAWING:
                raise UnsupportedOperation(UNFINISHED.format(f"an EMF+ record {kind:#x} that GDI+ refuses"))
        elif isinstance(read, system.SerializableObject | system.MultiFormatStart):
            raise UnsupportedOperation(UNFINISHED.format(f"EMF+ {read.kind.name}"))
        elif kind in DRAWING:
            with player.graphics.geometry.activate():
                self.writer.gdi(*self.fallback.draw(read, player.state, player.objects))
        else:
            player.play_emf_plus(0, read)

    def _file(self, rest: tuple) -> Metafile:
        drawn, source = self.recorder.bounds, self.source.header
        old = source.bounds
        if drawn is None or (old[0] <= old[2] and old[1] <= old[3]):
            drawn = old if drawn is None else (*map(min, old[:2], drawn[:2]), *map(max, old[2:], drawn[2:]))
        made = self.writer.metafile(bounds=drawn, frame=source.frame)
        first = Comment(Payload((replace(self.header, dual=True),)).to_bytes())
        header = replace(
            source,
            bounds=drawn,
            size=made.header.size - made.header.record_size + source.record_size + sum(len(r.to_bytes()) for r in rest),
            record_count=made.header.record_count + len(rest),
            handle_count=made.header.handle_count,
        )
        return replace(
            made, header=header, records=(first, *made.records[1:-1], *rest, made.records[-1]), byte_count=header.size
        )


def dual(metafile: Metafile, *, fonts: FontCollection | None = None, limits: Limits | None = None) -> Metafile:
    """The file with GDI records beside its EMF+ ones, which must be all that it has.

    Raises ``UnsupportedOperation`` for a drawing whose GDI records cannot be made as GDI+ makes them.
    """
    return _Conversion(metafile, fonts, limits).run()
