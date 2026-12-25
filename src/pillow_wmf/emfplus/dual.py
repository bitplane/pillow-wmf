"""The GDI records that GDI+ writes beside its own in a dual file, for programs that know only GDI.

``Fallback`` makes them for one drawing record at a time, from the state and
the objects in force. ``dual`` makes a dual file of one with EMF+ records only.

GDI+ draws the fallback as it draws on any device context, so the calls go to
an ``emf.Recorder``, which writes what GDI does when it records them. A drawing
that this cannot repeat is refused.
"""

from collections.abc import Callable, Iterable, Iterator, Sequence, Set
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import astuple, dataclass, replace
from functools import partial
from itertools import chain, groupby, pairwise
from math import atan2, ceil, degrees, floor, hypot
from operator import or_
from struct import unpack

from ..binary import Limits
from ..budget import charge_bitmap_work
from ..constants import (
    ALTERNATE,
    COLORONCOLOR,
    ETO_RTLREADING,
    GM_ADVANCED,
    SRCCOPY,
    STOCK_OBJECT,
    SYSTEM_FONT,
    TA_BASELINE,
    WINDING,
)
from ..constants import HALFTONE as HALFTONE_MODE
from ..emf import Metafile
from ..emf import RecordType as EmfRecordType
from ..emf.file import Header as EmfHeader
from ..emf.fixed import RestoreDC
from ..emf.objects import region_rectangles
from ..emf.player import calls_of
from ..emf.recorder import BLACK_PEN, NULL_BRUSH, NULL_PEN, Recorder
from ..emf.records import Record as EmfRecord
from ..emf.records import UnknownRecord as EmfUnknownRecord
from ..emf.records import record_type as emf_record_type
from ..emf.variable import Comment
from ..font_scaler import OBLIQUE
from ..gdi import Handle, UnsupportedOperation
from ..mapping import ReferenceDevice
from ..objects import BitmapData, FontRequest, GlyphIndices, RegionGeometry, UnicodeText
from ..system_fonts import SystemFontCollection
from ..text import OUT_TT_ONLY_PRECIS, FontCollection, FontFace
from ..world import MWT_LEFTMULTIPLY
from . import aliased, drawing, fixed, system
from .antialias import grid_of
from .areas import REACH, UNLIMITED, Area, Box
from .brushes import Brush, HatchBrush, LinearGradientBrush, PathGradientBrush, SolidBrush, TextureBrush
from .clipping import Clipping, Figures, Shape, Tree, UnknownNode, region_area
from .constants import (
    CombineMode,
    CompositingMode,
    DriverStringOption,
    FontStyle,
    LineCap,
    LineJoin,
    RecordType,
    RegionNodeType,
    TextRenderingHint,
    UnitType,
    WrapMode,
)
from .coordinates import SHIFTED, Coordinates, Device
from .dashes import dashed
from .driver_strings import placed_driver_string
from .dual_bitmaps import (
    DITHER,
    Rows,
    color_bitmap,
    masked_bitmaps,
    multiplied,
    on_paper,
    on_screen,
    opaque,
    over_paper,
)
from .dual_compact import pixel_parts
from .dual_images import (
    cut_axis,
    dither_start,
    enlarged_visibly,
    image_rows,
    parallelogram,
    same_size,
    shape_region,
    turned_rows,
)
from .dual_leftovers import DEFAULT_MITER_LIMIT, WHITE, Leftovers
from .dual_metafiles import Drawings, DrawnBitmap, DualMetafile, metafile_rows, mirrored_pixels
from .dual_objects import ObjectPlaces
from .dual_shaping import SPACES, Shaper
from .effects import ColorCurve, ColorLookupTable, Effect, read_effect
from .gdi_records import without_runs
from .glyphs import Smoothing
from .gradients import LinearGradient
from .graphics import Graphics
from .hatches import PATTERNS
from .image_effects import apply as apply_effect
from .image_files import load_image, recorded_image
from .image_geometry import Extent, bounding_box, source_to_world
from .image_records import ImagePainter, destination
from .images import Bitmap, Image, MetafileImage
from .inks import NOTHING as NO_PIXELS
from .inks import PatternInk, SolidInk
from .interpreter import interpreted
from .object_table import short_or_float, written
from .objects import Font, ImageAttributes, StringFormat
from .outline import BEZIER, DASH, KIND, Outline, bounds, path_outline, polyline
from .paths import Path
from .pens import Pen
from .penstyle import PenStyle
from .pixel_outlines import pixel_outlines
from .pixels import PixelSource, unpremultiplied
from .player import Player, comment_data
from .png_files import write_png
from .records import Record, UnknownRecord, record_type
from .red_eye import Memory
from .regions import Region, RegionNode
from .scan import flattened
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
    sixteenth,
    sub,
)
from .state import State
from .stream import Payload
from .string_layout import Rule
from .table import ObjectTable
from .text_engine import MEDIUM, Realization, Text, TextEngine, TextMode
from .validation import accepted, file_header
from .writer import DRAWING, Writer

WHITE_BRUSH = 0
SCALE = 16  # GDI gets the shapes in sixteenths of a pixel, with a world transform that divides by it.
XOR_BRUSH = 0x5A0049
MOST_STARTS = 4  # Of a conversion again, each with one more metafile as pixels.
UNPAINTED = 0x220326  # DSna, black where a mask is white.
MASKED_BRUSH = 0xA000C9  # The brush where the picture is set, nothing elsewhere.
NOTHING = 0xAA0029
MASK_PEN, COPY_PEN, MERGE_PEN = 9, 13, 15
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
# The methods behind the records of a program that say where what is drawn after them is.
PLACING = {
    EmfRecordType.ABORTPATH: "abort_path",
    EmfRecordType.BEGINPATH: "begin_path",
    EmfRecordType.ENDPATH: "end_path",
    EmfRecordType.EXCLUDECLIPRECT: "exclude_clip_rect",
    EmfRecordType.INTERSECTCLIPRECT: "intersect_clip_rect",
    EmfRecordType.MODIFYWORLDTRANSFORM: "modify_world_transform",
    EmfRecordType.OFFSETCLIPRGN: "offset_clip_region",
    EmfRecordType.RESTOREDC: "restore_dc",
    EmfRecordType.SAVEDC: "save_dc",
    EmfRecordType.SCALEVIEWPORTEXTEX: "scale_viewport_extent",
    EmfRecordType.SCALEWINDOWEXTEX: "scale_window_extent",
    EmfRecordType.SETLAYOUT: "set_layout",
    EmfRecordType.SETMAPMODE: "set_map_mode",
    EmfRecordType.SETMETARGN: "set_meta_region",
    EmfRecordType.SETVIEWPORTEXTEX: "set_viewport_extent",
    EmfRecordType.SETVIEWPORTORGEX: "set_viewport_origin",
    EmfRecordType.SETWINDOWEXTEX: "set_window_extent",
    EmfRecordType.SETWINDOWORGEX: "set_window_origin",
    EmfRecordType.SETWORLDTRANSFORM: "set_world_transform",
}
STRIPS = 64  # A small gradient along an axis has up to so many, to be smooth when the picture is enlarged.
COLOR_CURVE_SIZE = 12
HATCH = bytes((40, 0, 0, 0, 8, 0, 0, 0, 8, 0, 0, 0, 1, 0, 1, 0, 0, 0, 0, 0, 32)) + bytes(19)
HALFTONE = HATCH + b"\0\0\0\0\xff\xff\xff\0"

type Point = tuple[int, int]
type Paint = int | HatchBrush | PatternInk
type Copied = Callable[[int], int]


def ceiling_int(value: float) -> int:
    return -floor_int(-value)


def gdi_color(argb: int) -> int:
    """What GDI takes for a colour, which has no alpha there."""
    return argb >> 16 & 255 | argb & 0xFF00 | (argb & 255) << 16


def finest_scale(box: Box) -> int:
    """The finest part of a pixel, up to a sixteenth, with which GDI can still have a box in 16 bits."""
    scale = SCALE
    while scale > 1 and not all(-0x8000 <= edge * scale <= 0x7FFF for edge in box):
        scale >>= 1
    return scale


def _pixels_within(box: RectF, *, mirrored: bool = False) -> Box:
    """The pixels of an upright rectangle: from a corner that is rounded towards zero, as many as its size takes."""
    x, y, width, height = box
    parts = (pixel_edge(x * 16), pixel_edge(y * 16)) if mirrored else (sixteenth(x), sixteenth(y))
    left, top = (int(part / 16) for part in parts)
    return left, top, left + ceiling_int(width), top + ceiling_int(height)


OPAQUE = 64
PAPER = 0xFFFFFFFF
TINY = 5  # The em of text whose letters end up elsewhere if they stand on whole pixels.
SMALL = 20  # The em of text whose strokes are about a pixel wide.
MIRRORED = Matrix(-1.0, 0.0, 0.0, 1.0)
SRCPAINT, SRCAND, SRCINVERT = 0x00EE0086, 0x008800C6, 0x00660046
MASK_BEGINS, MASK_ENDS = b"TNPP\x06\1\0\0", b"TNPP\7\1\0\0"


def _reaches_beyond(image: PixelSource, area: Extent) -> bool:
    """Whether the source of an image has pixels beside it, which are what its attributes say."""
    (left, right), (top, bottom) = (
        sorted((rounded(start), rounded(start + size))) for start, size in ((area.x, area.width), (area.y, area.height))
    )
    return left < 0 or top < 0 or right > image.width or bottom > image.height


def _extent(box: Box) -> int:
    return (box[2] - box[0]) * (box[3] - box[1])


def _apart(boxes: list[Box], axis: int) -> list[list[Box]]:
    """Boxes in groups with a gap between them along an axis."""
    result, end = [], None
    for box in sorted(boxes, key=lambda box: box[axis]):
        if end is None or box[axis] >= end:
            result.append([])
        result[-1].append(box)
        end = box[axis + 2] if end is None else max(end, box[axis + 2])
    return result


def pattern_level(color: Paint) -> int:
    """How many of the 64 pixels of the pattern a colour paints. Other brushes don't use the pattern."""
    if not isinstance(color, int):
        return OPAQUE
    return (color >> 24) + 2 >> 2


def halftone_bits(rows: Iterable[Iterable[int]], level: int, start: int) -> bytes:
    """The bits of a pattern that is black in as many of its 64 pixels as a level has."""
    return b"".join(bytes((sum((row[(x + start) % 8] >= level) << 7 - x for x in range(8)), 0, 0, 0)) for row in rows)


def _text_color(brush: Brush) -> int:
    """The one colour that text has in GDI."""
    if isinstance(brush, SolidBrush):
        return gdi_color(brush.color)
    if isinstance(brush, HatchBrush):
        return gdi_color(_mean(brush.foreground, brush.background))
    if isinstance(brush, LinearGradientBrush):
        return gdi_color(brush.colors[0])
    if isinstance(brush, PathGradientBrush):
        return gdi_color(_mean(brush.center_color, (*brush.surround_colors, 0xFFFFFFFF)[0]))
    return 0x808080  # Whatever a texture is.


def _merged(rows: Iterable[tuple[int, int, int]]) -> list[tuple[int, int, int]]:
    """Join sorted parts of rows that touch, as where a line crosses itself."""
    spans: list[tuple[int, int, int]] = []
    for y, start, end in rows:
        if spans and spans[-1][0] == y and start <= spans[-1][2]:
            _, start, last = spans.pop()
            end = max(end, last)
        spans.append((y, start, end))
    return spans


def _colours(brush: Brush) -> tuple[int, ...]:
    """The colours that a brush without an image has."""
    if isinstance(brush, SolidBrush):
        return (brush.color,)
    if isinstance(brush, HatchBrush):
        return brush.foreground, brush.background
    preset = brush.preset_colors.colors if brush.preset_colors else ()
    if isinstance(brush, LinearGradientBrush):
        return *brush.colors, *preset
    return brush.center_color, *brush.surround_colors, *preset


def _fits(family: str, upright: bool) -> bool:
    """Whether GDI has room for the name of a font, which begins with an ``@`` for upright text."""
    return len(("@" * upright + family).encode("utf-16-le")) <= 62


def _along(text: Text) -> Matrix:
    """Font units to pixels, with the first axis along the line."""
    matrix = text.baseline
    return Matrix(matrix.m21, matrix.m22, -matrix.m11, -matrix.m12) if text.vertical else matrix


def _size(text: Text) -> float:
    """The pixels of the em, down."""
    matrix = text.baseline
    return hypot(matrix.m21, matrix.m22) * text.face.units_per_em


def _area(matrix: Matrix) -> float:
    return matrix.m11 * matrix.m22 - matrix.m12 * matrix.m21


def _crooked(matrix: Matrix, units: int) -> int:
    """The em for text that no font of GDI has without a transform, as it is sheared or wider than high, or else 0.

    What moves nothing in the em by half a pixel is left out.
    """
    wide, high = hypot(matrix.m11, matrix.m12) * units, hypot(matrix.m21, matrix.m22) * units
    lean = (matrix.m11 * matrix.m21 + matrix.m12 * matrix.m22) * units * units / wide
    return ceil(max(wide, high)) if max(abs(wide - high), abs(lean)) >= 0.5 else 0


def shut_figure(points: Sequence[Point]) -> Sequence[Point]:
    return points if points[0] == points[-1] else (*points, points[0])


def _mean(one: int, other: int) -> int:
    pairs = zip(one.to_bytes(4, "little"), other.to_bytes(4, "little"), strict=True)
    return int.from_bytes(bytes(first + second + 1 >> 1 for first, second in pairs), "little")


@dataclass(frozen=True)
class Lines:
    """The figures of an outline in whole numbers of ``scale`` to a pixel."""

    points: tuple[Point, ...]
    outline: Outline

    @classmethod
    def of(cls, outline: Outline, matrix: Matrix, scale: int) -> "Lines":
        points = matrix.transform(outline.points)
        return cls(tuple((pixel_edge(f32(x * scale)), pixel_edge(f32(y * scale))) for x, y in points), outline)

    def pixels(self, scale: int) -> Box:
        """What a transparent colour covers: from a corner that is rounded towards zero, a pixel more than needed."""
        (left, right), (top, bottom) = ((min(axis), max(axis)) for axis in zip(*self.points, strict=True))
        x, y = int(left / scale), int(top / scale)
        return x, y, x + ceil((right - left) / scale) + 1, y + ceil((bottom - top) / scale) + 1

    def boxes(self, scale: int) -> list[Box]:
        """Boxes that hold all pixels and don't overlap, such as one for each glyph of a line."""
        whole = self.pixels(scale)
        figures = [Lines(points, self.outline).pixels(scale) for points, _, _ in self.figures()]
        result = []
        for line in _apart(figures, 1):
            for part in _apart(line, 0):
                sides = list(zip(*part, strict=True))
                result.append((*map(min, sides[:2]), *map(max, sides[2:])))
        result = cut_boxes(result, whole)
        return result if 2 * sum(map(_extent, result)) < _extent(whole) else [whole]

    @property
    def dots(self) -> bool:
        """Whether a figure is a single point, which a pen of GDI draws by its caps alone."""
        return any(len(set(points)) < 2 for points, _, _ in self.figures())

    @property
    def narrow(self) -> bool:
        """Whether a figure is narrower than a pixel, in lines of ``SCALE``."""
        return any(
            min(max(axis) - min(axis) for axis in zip(*points, strict=True)) < SCALE for points, _, _ in self.figures()
        )

    def figures(self) -> list[tuple[tuple[Point, ...], bytes, bool]]:
        return [
            (self.points[part.first : part.last + 1], self.outline.types[part.first : part.last + 1], part.closed)
            for part in self.outline.figures()
        ]


def cut_boxes(boxes: list[Box], limits: Box) -> list[Box]:
    """The parts of boxes that lie within limits."""
    left, top, right, bottom = limits
    parts = [(max(x, left), max(y, top), min(a, right), min(b, bottom)) for x, y, a, b in boxes]
    return [part for part in parts if part[0] < part[2] and part[1] < part[3]]


def endless(area: Area) -> bool:
    return not all(-REACH < edge < REACH for edge in area.box)


def area_figures(area: Area) -> list:
    """The outline of pixels as polygons. One without limits is traced only around its other edges."""
    far = {}
    if endless(area):
        near: list[int] = []
        for low in range(2):
            edges = {edge for box in area.boxes for edge in box[low::2]} - {-REACH, REACH} or {0}
            near += min(edges) - 2, max(edges) + 2
            far[low] = dict(zip(near[-2:], (-REACH, REACH), strict=True))
        area &= Area((near[0], near[2], near[1], near[3]))
    outlines = pixel_outlines(area, winding=False)
    if far:
        outlines = ([(far[0].get(x, x), far[1].get(y, y)) for x, y in outline] for outline in outlines)
    return [(tuple(outline), b"", True) for outline in outlines]


@dataclass(frozen=True)
class _Written:
    """The glyphs of a run and the characters that they are for, if those are known."""

    glyphs: Sequence[int]
    characters: str | None
    clusters: Sequence[int]  # The first glyph of each character.

    def pieces(self) -> list[tuple[int, int, int, int]]:
        """What stays together: the first glyph and the one after the last, and the same of the characters."""
        starts = [
            at for at, first in enumerate(self.clusters) if not at or self.clusters[at - 1] != first < len(self.glyphs)
        ]
        firsts = [self.clusters[at] for at in starts]
        return list(
            zip(firsts, [*firsts[1:], len(self.glyphs)], starts, [*starts[1:], len(self.clusters)], strict=True)
        )

    def inked(self, face: FontFace) -> set[int]:
        """The places of the glyphs that have any ink."""
        return {place for place, index in enumerate(self.glyphs) if index in face.ink_spans}

    def part(self, first: int, last: int) -> UnicodeText | GlyphIndices:
        if self.characters is None:
            return GlyphIndices(tuple(self.glyphs[first:last]))
        return UnicodeText(self.characters[first:last])


def follow(gdi: Recorder, record: EmfRecord) -> None:
    """Change the state of a recorder as a record does that is not written with one of its methods.

    The bounds of what is drawn after it depend on that where the program's state stays.
    """
    kind = emf_record_type(record)
    if kind not in PLACING and kind != EmfRecordType.EXTSELECTCLIPRGN:
        return
    before, mode = len(gdi.records), gdi.mapping.graphics_mode
    gdi.set_graphics_mode(GM_ADVANCED)
    with suppress(ValueError):  # Of what GDI refuses, too.
        if kind in PLACING:
            arguments = {name: value for name, value in vars(record).items() if name != "trailing"}
            getattr(gdi, PLACING[kind])(*arguments.values())
        elif not record.region:
            gdi.ext_select_clip_region(None, record.mode)
        else:
            region = gdi.create_region(RegionGeometry(region_rectangles(record.region)))
            gdi.ext_select_clip_region(region, record.mode)
            gdi.delete_object(region)
    gdi.set_graphics_mode(mode)
    del gdi.records[before:]


# What a font was asked for, and its handle.
MadeFont = tuple[tuple[FontRequest, float | None], Handle]


class Fallback:
    """Draws EMF+ records on a ``Recorder`` as GDI+ does, keeping its brushes from one to the next.

    ``surface`` is the picture in pixels, for what has no other limits. Without
    ``as_windows``, what GDI+ loses on the way is drawn as its EMF+ record shows it.
    """

    def __init__(
        self,
        recorder: Recorder,
        surface: Box,
        engine: TextEngine,
        load: Callable[[Bitmap], PixelSource | None] = load_image,
        as_windows: bool = False,
    ):
        self.gdi, self.as_windows = recorder, as_windows
        self.surface = surface
        self.engine = engine
        self.shaper = Shaper(engine.fonts)
        self._load = self._recorded = load
        self.started = False
        self.within: Drawings | None = None  # The metafile whose drawings are recorded.
        self.saves = 0  # What restores the device context: more than one, if a metafile saves it again.
        self.red_eyes = Memory()
        # The path to which the last drawing was clipped, if GDI+ records that, and the clip before.
        self.clipped: tuple[Path, Region] | None = None
        self._brush: tuple[int, Handle] | None = None
        self._made = False
        self._pattern: tuple[int, Handle] | None = None
        self._patterns, self._moving = 0, True
        self._stock: dict[int, Handle] = {}
        self._font: MadeFont | None = None
        self._fonts: list[MadeFont | None] = []  # Those of the states around, which are saved.
        # Around the texts, whose letters can go beyond the bounds that are recorded for them.
        self._texts: Box | None = None
        # What a drawing selects again when it is done. A program that has had the device context can change them.
        self.pen, self.brush = self.stock(BLACK_PEN), self.stock(WHITE_BRUSH)
        self.font = self.stock(SYSTEM_FONT)
        self.left = Leftovers()

    def draw(self, record: Record, state: State, objects: ObjectTable) -> tuple:
        """The GDI records of a drawing record. ``state`` has a clip without the limits of a target."""
        before = len(self.gdi.records)
        draw = self._DRAW.get(type(record))
        if draw is None:
            raise UnsupportedOperation(f"No GDI records for a dual file yet: EMF+ {record.kind.name}")
        draw(self, record, state, objects)
        return tuple(self.gdi.records[before:])

    def lend(self) -> tuple:
        """The records before a GetDC, after which the program draws with GDI itself."""
        before = len(self.gdi.records)
        if self.started:
            self.gdi.restore_dc(-1)
            self.saves -= 1
            self.started = False
        return tuple(self.gdi.records[before:])

    def finish(self, box: tuple[int, int, int, int]) -> tuple:
        """The records at the end: one without effect for the bounds, x, y, width and height, of the drawing."""
        before = len(self.gdi.records)
        self._start()
        self.gdi.pat_blt(*box, NOTHING)
        return tuple(self.gdi.records[before:]) + self.lend()

    def draw_metafile(self, metafile: DualMetafile) -> tuple:
        """The GDI records of a metafile that is drawn as an image."""
        before = len(self.gdi.records)
        if not metafile.shown:
            return ()
        if metafile.emf_plus:
            self.lend()
        self._start()
        if metafile.turned and not metafile.emf_plus:
            self.gdi.save_dc()
            self.gdi.set_icm_mode(1)
            if not self.as_windows or metafile.played():
                self._drawn_bitmap(metafile.drawn())
            self.clipped = None
            self.gdi.restore_dc(-1)
            return tuple(self.gdi.records[before:])
        metafile.record(self.gdi, self._draw_within, self._limit)
        # What EMF+ records draw in it restores the device context for the file around it, too.
        if metafile.emf_plus:
            self.saves -= 1
            self.started = False
        return tuple(self.gdi.records[before:])

    def draw_rows(self, rows: Rows, state: State, box: Box) -> tuple:
        """The GDI records of pixels that fill a box of the target."""
        if not any(pixel >> 24 for row in rows for pixel in row):
            return ()
        before = len(self.gdi.records)
        self._start()
        with self._clip(state, box):
            self._draw_pixels(rows, *box[:2], image=True)
        self.clipped = None
        return tuple(self.gdi.records[before:])

    def _drawn_bitmap(self, drawn: DrawnBitmap) -> None:
        area = Extent(*drawn.record.source)
        _, matrix = source_to_world(area, destination(drawn.record))
        matrix, pixels = matrix @ drawn.state.coordinates.matrix, drawn.pixels
        if matrix.simple and abs(matrix.m11) == abs(matrix.m22) == 1:
            # GDI+ mirrors it as a whole, before it takes the margin off.
            across, down = matrix.m11 < 0, matrix.m22 < 0
            pixels = mirrored_pixels(pixels, across=across, down=down)
            matrix = Matrix(1.0, 0.0, 0.0, 1.0, matrix.dx - pixels.width * across, matrix.dy - pixels.height * down)
        draw = self._upright_image if matrix.simple else self._turned_image
        draw(pixels, drawn.record, area, matrix, drawn.state, None)

    def _draw_within(self, records: Iterable[Record], player: Drawings) -> tuple[int, Handle | None]:
        """Draw the records of a metafile, with the objects that it begins with.

        Tell how many states they leave saved, and the font that is to be deleted after them.
        """
        before = self.pen, self.brush, self.font, self._font, self.left, self._load, self.saves, self.within
        outer_fonts = self._fonts
        outer, self.surface = self.surface, player.surface or self.surface
        self.within = player
        self._made = True  # GDI+ creates a white brush here, too.
        self.pen, self.brush, self.font = self.stock(BLACK_PEN), self.stock(WHITE_BRUSH), player.gdi.font
        self.started, self.saves, self._font, self.left = False, 0, None, Leftovers()
        self._load = player.images.pixels  # GDI+ decodes images again to play them.
        self._fonts, played = [], False
        for record in records:
            self.started = player.started
            if isinstance(record, fixed.GetDC):
                if played and self.as_windows:
                    continue  # GDI has had the device context for the last drawing, a metafile, already.
                self.lend()
                player.started = False
                continue
            if self.as_windows:
                self._keep_font(len(player.saved))
            if isinstance(record, (fixed.Restore, fixed.EndContainer)):
                continue
            if isinstance(record, DrawnBitmap):
                self._drawn_bitmap(record)
                player.started, self.clipped, played = self.started, None, False
                continue
            chosen = (player.gdi.selected.get(item.kind, item) for item in (self.pen, self.brush, self.font))
            self.pen, self.brush, self.font = chosen
            if isinstance(record, drawing.DrawImagePoints) and (effect := player.effect.take(used=record.effect)):
                image = player.objects.get(record.image, Image)
                if isinstance(image, Bitmap):
                    if changed := self.changed_image(record, image, effect, player.state):
                        self.draw_bitmap(*changed, player.state, player.objects)
                    player.started, self.clipped, played = self.started, None, False
                    continue
            self.draw(record, player.state, player.objects)
            played = isinstance(player.objects.get(getattr(record, "image", None), Image), MetafileImage)
            player.started, self.clipped = self.started, None
        self._keep_font(0)
        made, saves = self._font, self.saves
        self.pen, self.brush, self.font, self._font, self.left, self._load, self.saves, self.within = before
        self.surface, self._fonts = outer, outer_fonts
        return saves, made and made[1]

    def at_depth(self, depth: int) -> tuple:
        """The records when the file itself saves or restores a state, so that this many are saved."""
        before = len(self.gdi.records)
        self._keep_font(depth)
        return tuple(self.gdi.records[before:])

    def _keep_font(self, depth: int) -> None:
        """Go to the font of the state at this depth: each saved state has its own, which Windows deletes with it."""
        while len(self._fonts) < depth:
            self._fonts.append(self._font)
            self._font = None
        while len(self._fonts) > depth:
            if self._font is not None:
                self.gdi.delete_object(self._font[1])
            self._font = self._fonts.pop()

    # The device context

    def _start(self) -> None:
        if not self.started:
            self.gdi.save_dc()
            self.gdi.set_icm_mode(1)
            undone = self.left.undone(self.as_windows)
            if self.as_windows:
                for record in undone:
                    follow(self.gdi, record)
            self.gdi.records += undone
            self.saves += 1
            self.started = True

    @property
    def kept(self) -> Leftovers:
        """What the program left and `_start` does not undo, which GDI+ puts back whenever it has changed it."""
        return self.left if self.as_windows else Leftovers()

    @contextmanager
    def _clip(self, state: State, box: Box, *, always: bool = False, end: Box | None = None) -> Iterator[None]:
        """Clip what is drawn in a box, which some of the clip must overlap.

        A clip without limits ends at the box, or where it is told to ``end``.
        """
        self._start()
        clip = state.clip
        if not always and clip.area.encloses(box):
            yield
            return
        self.gdi.save_dc()
        self._limit(clip.area, clip.shape, end or box)
        yield
        self.gdi.restore_dc(-1)

    def _limit(self, area: Area, shape: Shape | None, box: Box | None = None) -> None:
        """Clip to an area, by its path if it is that of only one, or by its pixels.

        One without limits ends at the box, if there is one, and so does a path
        with points so far away that it is lost in playback. A path whose pixels
        happen to form a rectangle stays a path, as it has another form where
        the file is drawn larger, but Windows writes the rectangle.
        """
        match shape:
            case Tree(Region(nodes=(RegionNode(type=RegionNodeType.PATH, value=path),)), matrix, moves):
                shape = Figures(path_outline(path), matrix, moves)
        if area.bands is None and (self.as_windows or area.empty or not isinstance(shape, Figures)):
            self.gdi.intersect_clip_rect(*area.box)
            return
        points = []
        if isinstance(shape, Figures):
            points = shape.matrix.transform(shape.outline.points)
            for across, down in shape.moves:
                points = [(add(across, x), add(down, y)) for x, y in points]
        far = box is not None and not self.as_windows and any(abs(edge) > REACH for point in points for edge in point)
        if not isinstance(shape, Figures) or far:
            figures = area_figures(area & Area(box) if far or box is not None and endless(area) else area)
            with self._clip_path(False):
                self._polygons(figures)
            return
        outline = replace(shape.outline, points=tuple(points))
        scale = (
            1 if self.as_windows else finest_scale(pixels_around(bounds(points, IDENTITY)))
        )  # Windows writes whole pixels.
        self._clip_lines(Lines.of(outline, IDENTITY, scale), scale)

    @contextmanager
    def _scaled(self, scale: int) -> Iterator[None]:
        if scale == 1:
            yield
            return
        mode = self.gdi.mapping.graphics_mode  # That of a metafile around the drawing stays.
        self.gdi.set_graphics_mode(GM_ADVANCED)
        self.gdi.modify_world_transform(1 / scale, 0, 0, 1 / scale, 0, 0, MWT_LEFTMULTIPLY)
        yield
        self.gdi.modify_world_transform(scale, 0, 0, scale, 0, 0, MWT_LEFTMULTIPLY)
        self.gdi.set_graphics_mode(mode)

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
        self.gdi.set_polygon_fill_mode(self.kept.filling)

    # Brushes

    def _prepare(self, color: int) -> int:
        """Delete the brush of the last drawing if it has another colour. Returns the colour for GDI."""
        colour = gdi_color(color)
        if self._brush is not None and self._brush[0] != colour:
            self._forget_brush()
        return colour

    def _forget_brush(self) -> None:
        if self._brush is not None:
            self.gdi.delete_object(self._brush[1])
            self._brush = None

    def _solid(self, colour: int) -> Handle:
        if self._brush is None:
            self._brush, self._made = (colour, self.gdi.create_brush(0, colour, 0)), True
        return self._brush[1]

    @contextmanager
    def _masked(self, colour: int, level: int, box: Box, *, combined: bool = True) -> Iterator[None]:
        """Paint a part of the pixels of a shape: those where the brush of the pattern is black.

        The colour goes over the ``box`` with XOR twice, and what the shape makes black in between keeps it.
        """
        left, top, right, bottom = box
        place = left, top, right - left, bottom - top
        if self._pattern is not None and (self._moving or self._pattern[0] != level):
            self.gdi.delete_object(self._pattern[1])
            self._pattern = None
        self.gdi.select_object(self._solid(colour))
        self.gdi.pat_blt(*place, XOR_BRUSH)
        if combined:
            self.gdi.set_rop2(MASK_PEN)
        self.gdi.set_text_color(self.kept.paper)
        yield
        self.gdi.set_text_color(self.kept.text)
        if combined:
            self.gdi.set_rop2(COPY_PEN)
        self.gdi.pat_blt(*place, XOR_BRUSH)
        self.gdi.select_object(self.brush)

    def _halftone_brush(self, color: int) -> Handle:
        """A pattern that is black wherever the colour is painted. It moves from one drawing to the next."""
        if self._pattern is not None:
            return self._pattern[1]
        level, count = pattern_level(color), self._patterns
        if self._moving:
            self._patterns += 1
            rows = (DITHER[(y + 1 + (count >> 3)) % 8] for y in range(8))
        else:
            rows, count = DITHER, 0
        bits = halftone_bits(rows, level, count)
        pattern = self.gdi.create_dib_pattern_brush(5, 0, BitmapData("dib", HALFTONE + bits))
        self._pattern = level, pattern
        return pattern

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
        *,
        scale: int | None = None,
    ) -> None:
        """Fill within a box what ``shape`` returns for a scale, after the box that its transparent colour takes.

        The colour ``white`` needs no brush of its own.
        """
        if not pattern_level(color) or not state.clip.area.overlaps(box):
            return
        scale = scale or finest_scale(box)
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
        even = pattern_level(color) == OPAQUE
        with self._clip(state, inner if self.as_windows and not even else box):
            if even:
                with self._scaled(scale):
                    self.gdi.select_object(
                        self.stock(WHITE_BRUSH) if colour == white and not self._made else self._solid(colour)
                    )
                    draw()
                    self.gdi.select_object(self.brush)
                return
            with self._masked(colour, pattern_level(color), inner), self._scaled(scale):
                self.gdi.select_object(self._halftone_brush(color))
                draw()
                self.gdi.select_object(self._solid(colour))

    def _fill_masked_rectangles(self, color: Paint, state: State, box: Box, scale: int, places: list[Box]) -> None:
        """Upright rectangles need no shape."""
        colour = self._prepare(color)
        with (
            self._clip(state, box),
            self._masked(colour, pattern_level(color), box, combined=False),
            self._scaled(scale),
        ):
            self.gdi.select_object(self._halftone_brush(color))
            with self._without_pen():
                for left, top, right, bottom in places:
                    self.gdi.pat_blt(left, top, right - left, bottom - top, MASKED_BRUSH)
            self.gdi.select_object(self._solid(colour))

    # Figures

    def _path(self, figures, *, shut: bool = False) -> None:
        """Draw figures into a path. ``shut`` tells if a line closes the only one."""
        self.gdi.begin_path()
        self._trace(figures, shut=shut)
        self.gdi.end_path()

    def _trace(self, figures, *, shut: bool = False) -> None:
        gdi = self.gdi
        for points, types, closed in figures:
            alone = len(figures) == 1 and len(points) > 1 and not shut
            if alone and all(kind & KIND == BEZIER for kind in types[1:]):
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

    def _filled(self, lines: Lines, parts: int = 1) -> None:
        figures = lines.figures()
        with self._fill_mode(lines.outline.winding):
            if lines.outline.curved:
                self._path(figures)
                self.gdi.fill_path()
            else:
                with self._without_pen():
                    self._polygons(figures, parts)

    def _polygons(self, figures, parts: int = 1) -> None:
        """Fill all figures at once, or many in equal parts of which the last takes the rest."""
        if (count := len(figures) // parts) > 3 and parts > 1:
            for start in range(0, count * parts, count):
                self._polygons(figures[start : None if start == count * (parts - 1) else start + count])
        elif len(figures) == 1:
            self.gdi.polygon(figures[0][0])
        else:
            self.gdi.poly_polygon(tuple(shut_figure(points) for points, _, _ in figures))

    # Pixels

    def _paint_shape(self, ink: PatternInk, state: State, box: Box, outline: Outline, matrix: Matrix) -> None:
        """Paint a box of pixels within the clip of a shape."""
        if not state.clip.area.overlaps(box):
            return
        scale = finest_scale(box)
        lines = Lines.of(outline, matrix, scale)
        with self._clip(state, box):
            if whole := state.clip.area.encloses(box):
                self.gdi.save_dc()
            self._clip_lines(lines, scale)
            seen = None if self.as_windows else cut_boxes(lines.boxes(scale), state.clip.area.box)
            self._paint(ink, state, lines.pixels(scale), seen)
            if whole:
                self.gdi.restore_dc(-1)

    def _clip_lines(self, lines: Lines, scale: int = 1) -> None:
        with self._clip_path(lines.outline.winding), self._scaled(scale):
            if lines.outline.curved:
                self._trace(lines.figures())
            else:
                self._polygons(lines.figures())

    @contextmanager
    def _clip_path(self, winding: bool) -> Iterator[None]:
        self.gdi.begin_path()
        with self._fill_mode(winding):
            yield
            self.gdi.end_path()
            self.gdi.select_clip_path(1)

    def _paint(self, ink: PatternInk, state: State, box: Box, parts: list[Box] | None = None) -> None:
        """Paint a box of pixels, or only some parts of it."""
        left, top, *_ = box
        if not self._prepared(ink, box):
            if not self.as_windows:
                return
            raise UnsupportedOperation("No GDI records for a dual file yet: a brush that paints nothing")
        source, copied = ink.source, self._copied(state, box)
        if not self.as_windows and ink.copies(grid_of(state.smoothing)):
            copied = partial(or_, 0xFF000000)  # Even pixels that turn out to have no opacity.
        strips = isinstance(source, LinearGradient) and not (source.across and source.down)
        rows = [] if strips and self.as_windows else self._rows(source, box)
        if copied:
            rows = [tuple(map(copied, row)) for row in rows]
        if strips and (opaque(rows) or self._strip_scale(source, box) > 1):
            self._paint_strips(source, replace(state, clip=Clipping.within(UNLIMITED)), box, copied)
        elif not self.as_windows:
            for x, y, right, bottom in [box] if parts is None else parts:
                self._draw_pixels([row[x - left : right - left] for row in rows[y - top : bottom - top]], x, y)
        elif isinstance(source, LinearGradient) or any(pixel >> 24 for row in rows for pixel in row):
            self._stretch_pixels(rows, (left, top, len(rows[0]), len(rows)))

    @staticmethod
    def _prepared(ink: PatternInk, box: Box) -> bool:
        """Find what a brush paints in a box. False if that is nothing."""
        left, top, right, bottom = box
        charge_bitmap_work((right - left) * (bottom - top))
        if isinstance(ink.brush, HatchBrush):
            ink.origin = left, top
        ink.begin((left, top, right - left, bottom - top))
        return ink.source is not NO_PIXELS

    @staticmethod
    def _rows(source: PixelSource | LinearGradient, box: Box) -> Rows:
        if isinstance(source, LinearGradient):
            return source.rows(box)
        left, top, right, bottom = box
        rows = []
        for y in range(top, bottom):
            start, data = source.run(y, left, right) or (left, b"")
            row = (*[0] * (start - left), *unpack(f"<{len(data) // 4}I", data))
            rows.append(row + (0,) * (right - left - len(row)))
        return rows

    def _draw_pixels(self, rows: Rows, left: int, top: int, *, image: bool = False) -> None:
        """Give GDI pixels of the target in bitmaps that are as small as can be for the same look."""
        self.gdi.set_stretch_mode(HALFTONE_MODE)
        for part in pixel_parts(rows, image=image):
            box = left + part.left, top + part.top, part.width, part.height
            whole = 0, 0, *part.size
            if part.alpha is not None:
                self._stretch_evenly(part.size, box, pattern_level(part.alpha << 24), part.colors)
            elif part.mask is None:
                self.gdi.stretch_dib(*box, *whole, SRCCOPY, 0, part.colors)
            elif part.beyond:  # What is not painted has colours, too, and takes them twice.
                self.gdi.gdi_comment(MASK_BEGINS)
                self.gdi.stretch_dib(*box, *whole, SRCINVERT, 0, part.colors)
                self.gdi.stretch_dib(*box, 0, 0, *box[2:], UNPAINTED, 0, part.mask)
                self.gdi.stretch_dib(*box, *whole, SRCINVERT, 0, part.colors)
                self.gdi.gdi_comment(MASK_ENDS)
            else:
                self._stretch_masked(part.mask, part.colors, box, part.size)

    def _stretch_pixels(
        self, rows: Rows, place: Box, *, image: bool = False, start: tuple[int, int] | None = (0, 0)
    ) -> None:
        """Give GDI pixels for a place, x, y, width and height, that may be mirrored.

        The dither of those that are not opaque begins at its column and row ``start``, None if that is unknown.
        """
        size = len(rows[0]), len(rows)
        if not self.as_windows and place[2:] == size:
            self._draw_pixels(rows, *place[:2], image=image)
            return
        self.gdi.set_stretch_mode(HALFTONE_MODE)
        self.gdi.set_stretch_mode(HALFTONE_MODE)
        alphas = {pixel >> 24 for row in rows for pixel in row} if image else ()
        if alphas and min(alphas) >= 252 or opaque(rows):  # GDI+ takes a little less for all.
            self.gdi.stretch_dib(*place, 0, 0, *size, SRCCOPY, 0, color_bitmap(rows, image=image))
            return
        if alphas and max(alphas) - min(alphas) < 4:
            self._stretch_evenly(size, place, pattern_level(max(alphas) << 24), color_bitmap(rows, image=True))
            return
        if start is None and self.as_windows:
            raise UnsupportedOperation(
                "No GDI records for a dual file yet: the dither of a cut image that GDI+ mirrors or turns"
            )
        self._stretch_masked(*masked_bitmaps(rows, image=image, start=start or (0, 0)), place, size)

    def _stretch_masked(self, mask: BitmapData, colors: BitmapData, place: Box, size: tuple[int, int]) -> None:
        self.gdi.gdi_comment(MASK_BEGINS)
        self.gdi.stretch_dib(*place, 0, 0, *size, SRCPAINT, 0, mask)
        self.gdi.stretch_dib(*place, 0, 0, *size, SRCAND, 0, colors)
        self.gdi.gdi_comment(MASK_ENDS)

    def _stretch_evenly(self, size: tuple[int, int], place: Box, level: int, colors: BitmapData) -> None:
        """Pixels that are all as transparent go over the place with XOR twice, and a pattern keeps some in between."""
        count, self._patterns = self._patterns, self._patterns + 1  # It moves from one drawing to the next.
        bits = halftone_bits((DITHER[(y + 1 + (count >> 3)) % 8] for y in range(8)), level, count)
        self.gdi.gdi_comment(MASK_BEGINS)
        self.gdi.stretch_dib(*place, 0, 0, *size, SRCINVERT, 0, colors)
        pattern = self.gdi.create_dib_pattern_brush(5, 0, BitmapData("dib", HALFTONE + bits))
        self.gdi.select_object(pattern)
        self.gdi.pat_blt(*place, MASKED_BRUSH)
        self.gdi.select_object(self.brush)
        self.gdi.delete_object(pattern)
        self.gdi.stretch_dib(*place, 0, 0, *size, SRCINVERT, 0, colors)
        self.gdi.gdi_comment(MASK_ENDS)

    def _strip_scale(self, source: LinearGradient, box: Box) -> int:
        """How many strips a gradient along an axis has for each pixel."""
        left, top, right, bottom = box
        size, scale = right - left if source.across else bottom - top, 1
        while not self.as_windows and scale < finest_scale(box) and 2 * scale * size <= STRIPS:
            scale *= 2
        return scale

    def _paint_strips(self, source: LinearGradient, state: State, box: Box, copied: Copied | None) -> None:
        """A gradient along an axis is a rectangle for each pixel, or for each part of one in a small picture."""
        left, top, right, bottom = box
        start, end = (left, right) if source.across else (top, bottom)
        scale = self._strip_scale(source, box)
        if self.as_windows:
            corners = ((at, top) if source.across else (left, at) for at in range(start, end))
            pixels = [source.color(*corner, ended=index > 0) for index, corner in enumerate(corners)]
        else:
            pixels = source.strips(start, end, scale)
        runs, at = [], start * scale
        for pixel, same in groupby(pixels):
            count = len(list(same))
            runs += [(at + index, 1, pixel) for index in range(count)] if self.as_windows else [(at, count, pixel)]
            at += count
        with self._without_pen():
            old, self.pen = self.pen, self.stock(NULL_PEN)
            last, self._brush = self._brush, None
            self._moving = False
            for at, count, pixel in runs:
                if copied:
                    pixel = copied(pixel)
                color = int.from_bytes(unpremultiplied(pixel.to_bytes(4, "little")), "little")
                if pattern_level(color):
                    first, after = at // scale, -(-(at + count) // scale)
                    if source.across:
                        strip, around = (at, top * scale, at + count, bottom * scale), (first, top, after, bottom)
                    else:
                        strip, around = (left * scale, at, right * scale, at + count), (left, first, right, after)
                    self._fill_places([strip], color, state, around, scale)
            self.pen, self._moving = old, True
            self._forget_brush()
            self._brush = last

    # Drawing records

    def _ink(self, brush: Brush, state: State) -> Paint:
        if isinstance(brush, SolidBrush):
            return brush.color
        if (
            isinstance(brush, HatchBrush)
            and pattern_level(brush.foreground) == pattern_level(brush.background) == OPAQUE
            and 8 * brush.style < len(PATTERNS)
        ):
            return brush
        coordinates = state.coordinates
        matrix = coordinates.matrix
        if isinstance(brush, PathGradientBrush | TextureBrush):  # GDI+ asks for the middle of a pixel.
            matrix = replace(matrix, dx=sub(matrix.dx, 0.5), dy=sub(matrix.dy, 0.5))
        dpi = coordinates.device.dpi_x, coordinates.device.dpi_y
        return PatternInk(brush, matrix, state.origin, centered=True, dpi=dpi, load=self._load)

    def _shape(self, record: Record, state: State, objects: ObjectTable) -> None:
        shape, source = aliased.SHAPES[type(record)], record
        if shape.names is not None:
            field, kind = shape.names
            if (source := objects.get(getattr(record, field), kind)) is None:
                return
        figures = shape.figures(source)
        matrix = state.coordinates.matrix
        if shape.fill is not None:
            brush = (
                SolidBrush(record.brush) if getattr(record, "color_brush", False) else objects.get(record.brush, Brush)
            )
            if brush is not None:
                color = self._ink(brush, state)
                if shape.fill is aliased.fill_rectangles:
                    # Brushes with more than a colour paint one rectangle after the other.
                    for rects in [figures] if isinstance(color, int) else [[rect] for rect in figures]:
                        self._fill_rectangles(rects, color, state)
                elif shape.fill is aliased.fill_region:
                    self._fill_region(figures, color, state)
                elif len(figures.points) > 2 and aliased.drawable(box := bounds(figures.points, matrix)):

                    def filled(scale):
                        lines = Lines.of(figures, matrix, scale)
                        return lines.pixels(scale), lambda: self._filled(lines)

                    around = pixels_around(box)
                    if isinstance(color, PatternInk):
                        self._paint_shape(color, state, around, figures, matrix)
                    else:
                        self._fill(self._shown(color, state, around), state, around, filled)
        if shape.stroke is not None and (pen := objects.get(record.pen, Pen)) is not None:
            ink, style = self._ink(pen.brush, state), PenStyle.of(pen)
            if shape.stroke is aliased.stroke_rectangles:
                for rect in figures:
                    if rect[2] > EPSILON and rect[3] > EPSILON:
                        around = aliased.rectangle(rect)
                        x, y, width, height = bounds(around.points, matrix)
                        end = pixels_around((x - 2, y - 2, width + 4, height + 4))
                        self._stroke(ink, around, style, matrix, state, end=end if self.as_windows else None)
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
            if len(outlines) > 1 and isinstance(color, int) and pattern_level(color) < OPAQUE:
                for rect in rects:
                    self._fill_rectangles([rect], color, state)
                return
            if isinstance(color, PatternInk):
                (outline,) = outlines
                self._paint_shape(color, state, pixels_around(around), outline, matrix)
                return

            def turned(scale):
                shapes = [Lines.of(outline, matrix, scale) for outline in outlines]
                whole = Lines(tuple(point for lines in shapes for point in lines.points), outlines[0])
                return whole.pixels(scale), lambda: [self._filled(lines) for lines in shapes]

            box = pixels_around(around)
            self._fill(self._shown(color, state, box), state, box, turned)
            return
        box = _pixels_within(around, mirrored=matrix.m11 < 0 or matrix.m22 < 0)
        self._fill_upright(outlines, matrix, self._shown(color, state, box), state, box)

    def _fill_upright(
        self,
        outlines: list[Outline],
        matrix: Matrix,
        color: int,
        state: State,
        box: Box,
        white: int | None = WHITE,
    ) -> None:
        if not pattern_level(color) or not state.clip.area.overlaps(box):
            return
        if isinstance(color, PatternInk):
            with self._clip(state, box):
                self._paint(color, state, box)
            return
        scale = finest_scale(box)
        places = []
        for outline in outlines:
            (left, top), _, (right, bottom), _ = Lines.of(outline, matrix, scale).points
            places.append((min(left, right), min(top, bottom), max(left, right), max(top, bottom)))
        self._fill_places(places, color, state, box, scale, white)

    def _fill_places(
        self, places: list[Box], color: Paint, state: State, box: Box, scale: int = 1, white: int | None = WHITE
    ) -> None:
        if pattern_level(color) != OPAQUE:
            self._fill_masked_rectangles(color, state, box, scale, places)
            return

        def draw():
            with self._without_pen():
                for left, top, right, bottom in places:
                    self.gdi.polygon(((left, top), (left, bottom), (right, bottom), (right, top), (left, top)))

        self._fill(color, state, box, lambda _: (box, draw), white, scale=scale)

    def _fill_region(self, region: Region, color: Paint, state: State) -> None:
        if aliased.unmeasured(region, state.clip.area):
            return
        # In a metafile that is drawn as an image, Windows fills as far as the device goes.
        far = (0, 0, *self.gdi.device.pixels) if self.as_windows and self.within else self.surface
        try:
            area = region_area(region, state.coordinates.matrix, UNLIMITED.box) & Area(far)
        except UnknownNode:
            return
        self._fill_area(area, color, state)

    def _fill_area(self, area: Area, color: Paint, state: State) -> None:
        if area.empty:
            return
        color = self._shown(color, state, area.box)
        if not pattern_level(color) or not state.clip.area.overlaps(area.box):
            return
        if isinstance(color, PatternInk):
            with self._clip(state, area.box):
                if whole := state.clip.area.encloses(area.box):
                    self.gdi.save_dc()
                with self._clip_path(False):
                    self._polygons(area_figures(area))
                self._paint(color, state, area.box)
                if whole:
                    self.gdi.restore_dc(-1)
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
            if pattern_level(color) == OPAQUE:
                fill(self.stock(WHITE_BRUSH) if colour == WHITE and not self._made else self._solid(colour))
            else:
                with self._masked(colour, pattern_level(color), area.box):
                    fill(self._halftone_brush(color))

    def _clear(self, record: fixed.Clear, state: State, objects: ObjectTable) -> None:
        # On the device context of a metafile, everything is a single pixel.
        box = (0, 0, 1, 1) if self.as_windows else self.surface
        left, top, right, bottom = map(float, box)
        whole = aliased.rectangle((left, top, right - left, bottom - top))
        color = self._shown(record.color, replace(state, compositing=CompositingMode.SOURCE_COPY), box)
        self._fill_upright([whole], IDENTITY, color, state, box, None)

    def _copied(self, state: State, box: Box) -> Copied | None:
        """What a premultiplied pixel becomes if a drawing in a box replaces what is there, as in a window.

        Pixels without a colour take away what is below, for which GDI has to
        paint the paper again. A window has black there, which would hide the
        page of the many pictures that begin with a transparent ``Clear``.
        """
        if self.as_windows or not state.blend.copy:
            return None
        return partial(on_screen, empty=PAPER if self._drawn(box) else 0)

    def _drawn(self, box: Box) -> bool:
        """Whether there may be a drawing in a box."""
        left, top, right, bottom = self.gdi.bounds  # The last pixels included.
        shapes = (left, top, right + 1, bottom + 1) if left <= right else None
        return any(drawn and Area(drawn).meets(box) for drawn in (shapes, self._texts))

    def _shown(self, color: Paint, state: State, box: Box) -> Paint:
        if isinstance(color, int) and (copied := self._copied(state, box)):
            return copied(multiplied(color))
        return color

    def _stroke(
        self,
        ink: Paint,
        outline: Outline,
        style: PenStyle,
        matrix: Matrix,
        state: State,
        *,
        end: Box | None = None,
    ) -> None:
        if len(set(outline.points)) < 2:
            return
        coordinates = state.coordinates
        reach = style.reach(matrix, coordinates.device.dpi_x, len(outline.points))
        x, y, width, height = bounds(outline.points, matrix)
        box = pixels_around((x - reach, y - reach, width + 2 * reach, height + 2 * reach))
        ink = self._shown(ink, state, box)
        if not pattern_level(ink) or not state.clip.area.overlaps(box):
            return
        hairline = style.plain_caps and style.hairline(matrix, coordinates.device.dpi_x)
        opaque_ink = isinstance(ink, int) and pattern_level(ink) == OPAQUE
        scale = finest_scale(box)
        lines = Lines.of(outline, matrix, scale)
        if not self.as_windows and not style.inset and lines.dots:
            # GDI draws the caps of a line without a length, and GDI+ nothing.
            parts = [outline.figure(part) for part in outline.figures()]
            outline = sum((part for part in parts if len(set(part.points)) > 1), Outline(winding=outline.winding))
            if not outline.points:
                return
            lines = Lines.of(outline, matrix, scale)
        # Whether a pen of GDI draws like this one.
        if self.as_windows:
            alike = opaque_ink and self._plain(style)
        else:
            like = not style.dashed if hairline else self._plain(style) and self._even(style, outline, matrix)
            alike = opaque_ink and like and not lines.dots
        if not alike:
            across = _axes(style.transform @ matrix)[1] if style.world else 1.0
            if not self.as_windows and (hairline or across * self._width(style, state) < 2):
                self._stroke_pixels(outline, style, ink, matrix, state)  # GDI leaves gaps in such a thin area.
                return
            if self._stroke_area(outline, style, ink, matrix, state, box, end):
                return
            if not hairline:
                return  # GDI+ draws nothing for the EMF+ record either.
            # Without an area, GDI+ turns to a pen of GDI, which has no dashes and is opaque.
            if style.world or not isinstance(ink, int):
                raise UnsupportedOperation("No GDI records for a dual file yet: a thin line that covers no area")
        size = rounded(self._width(style, state) * (_across(matrix) if style.world else 1.0) * scale)
        thin = size <= 1
        mitered = not thin and style.join in (LineJoin.MITER, LineJoin.MITER_CLIPPED)
        self._start()
        if mitered:
            self.gdi.set_miter_limit(int(style.miter_limit))
        with self._clip(state, box, end=end), self._scaled(scale):
            kind = GEOMETRIC_PEN | PEN_CAPS.get(style.start_cap, 0x200) | (0 if thin else PEN_JOINS[style.join])
            handle = self.gdi.ext_create_pen(kind, max(size, 1), gdi_color(ink))
            self.gdi.select_object(handle)
            self.gdi.select_object(self.stock(NULL_BRUSH))
            self._stroked(lines)
            self.gdi.select_object(self.pen)
            self.gdi.select_object(self.brush)
        self.gdi.delete_object(handle)
        if mitered:
            self.gdi.set_miter_limit(self.kept.miter)

    def _stroke_thin(self, outline: Outline, style: PenStyle, ink: Paint, matrix: Matrix, state: State) -> bool:
        """Draw a line of about a pixel with a pen, which GDI makes no thinner than that at any size.

        False if a pen has no such line.
        """
        dpi = state.coordinates.device.dpi_x
        hairline = style.plain_caps and style.hairline(matrix, dpi)
        if not hairline and (style.inset or style.compound or style.anchored):
            return False
        line: Outline | None = outline
        if style.dashed:
            if hairline:
                line = dashed(flattened(outline, IDENTITY), style, IDENTITY, dpi, caps=False)
            elif inverse := matrix.inverse():
                line = dashed(flattened(outline, matrix).transformed(inverse), style, matrix, 0.0)
            line = line and replace(line, types=bytes(kind & ~DASH for kind in line.types))
        if not line or not line.points:
            return True
        x, y, width, height = bounds(line.points, matrix)
        box = pixels_around((x - 2, y - 2, width + 4, height + 4))
        if not state.clip.area.overlaps(box):
            return True
        scale = finest_scale(box)
        lines = Lines.of(line, matrix, scale)
        size = rounded(self._width(style, state) * (_across(matrix) if style.world else 1.0) * scale)
        kind = GEOMETRIC_PEN | PEN_CAPS.get(style.start_cap, 0x200) | PEN_JOINS[LineJoin.BEVEL]

        def draw(colour: int, mode: int = COPY_PEN) -> None:
            if mode != COPY_PEN:
                self.gdi.set_rop2(mode)
            with self._scaled(scale):
                pen = self.gdi.ext_create_pen(kind, max(size, 1), colour)
                self.gdi.select_object(pen)
                self.gdi.select_object(self.stock(NULL_BRUSH))
                self._stroked(lines)
                self.gdi.select_object(self.pen)
                self.gdi.select_object(self.brush)
                self.gdi.delete_object(pen)
            if mode != COPY_PEN:
                self.gdi.set_rop2(COPY_PEN)

        if isinstance(ink, int):
            self._start()
            with self._clip(state, box):
                if pattern_level(ink) == OPAQUE or not self._drawn(box):
                    draw(gdi_color(on_paper(ink)))
                else:  # This is right on white and on black, and not far from it on others.
                    draw(gdi_color(on_paper(ink)), MASK_PEN)
                    draw(gdi_color(multiplied(ink)), MERGE_PEN)
            return True
        visible = Area(box) & Area(self.surface)
        if visible.empty:
            return True
        # A pen has no pattern where it is that thin. What it makes black takes the colours, with XOR twice.
        left, top, right, bottom = visible.box
        place = left, top, right - left, bottom - top
        seen = None
        if isinstance(ink, HatchBrush):
            hatch = self._hatch(ink)

            def paint():
                self.gdi.select_object(hatch)
                self.gdi.pat_blt(*place, XOR_BRUSH)
                self.gdi.select_object(self.brush)

        else:
            if not self._prepared(ink, visible.box):
                return True
            rows = self._rows(ink.source, visible.box)
            if copied := self._copied(state, box):
                rows = [tuple(map(copied, row)) for row in rows]
            if not opaque(rows):
                if copied or self._drawn(box):
                    seen = [
                        (y, x, x + 1)
                        for y, row in enumerate(rows, top)
                        for x, pixel in enumerate(row, left)
                        if pattern_level(pixel)
                    ]
                    if not seen:
                        return True
                rows = [tuple(map(over_paper, row)) for row in rows]
            bitmap = color_bitmap(rows)

            def paint():
                self.gdi.set_stretch_mode(HALFTONE_MODE)
                self.gdi.stretch_dib(*place, 0, 0, *place[2:], SRCINVERT, 0, bitmap)

        self._start()
        with self._clip(state, box, always=seen is not None):
            if seen is not None:  # Half a pixel back, as a pixel is within a path if its corner is.
                places = [
                    (tuple((x * SCALE - SCALE // 2, y * SCALE - SCALE // 2) for x, y in points), *rest)
                    for points, *rest in area_figures(Area.rows(_merged(seen)))
                ]
                with self._clip_path(False), self._scaled(SCALE):
                    self._polygons(places)
            paint()
            draw(0)
            paint()
        if isinstance(ink, HatchBrush):
            self.gdi.delete_object(hatch)
        return True

    def _stroke_pixels(self, outline: Outline, style: PenStyle, ink: Paint, matrix: Matrix, state: State) -> None:
        """Draw the pixels of a thin line that covers no area."""
        if self._stroke_thin(outline, style, ink, matrix, state):
            return
        device, clip = state.coordinates.device, state.clip.area & Area(self.surface)
        color = ink if isinstance(ink, PatternInk) else SolidInk(0xFF000000 if isinstance(ink, HatchBrush) else ink)
        stage = aliased.Stage(matrix, clip, color, device.dpi_x, dpi_y=device.dpi_y)
        self._fill_area(Area.rows(_merged(sorted(aliased.stroke_shape(outline, style, stage)))), ink, state)

    def _stroke_area(
        self,
        outline: Outline,
        style: PenStyle,
        color: Paint,
        matrix: Matrix,
        state: State,
        box: Box,
        end: Box | None = None,
    ) -> bool:
        """Draw what a pen covers as an area. False if that is nothing.

        GDI+ gives it an outline of a world unit if it is opaque.
        """
        device = state.coordinates.device
        stage = aliased.Stage(matrix, UNLIMITED, SolidInk(0), device.dpi_x, dpi_y=device.dpi_y)
        if style.inset and not (self.as_windows and all(not part.closed for part in outline.figures())):
            if self.as_windows and style.compound:
                raise UnsupportedOperation("No GDI records for a dual file yet: an inset pen with several lines")
            parts = aliased.inset_area(outline, style, stage)
            area = parts and (
                part if isinstance(part, Outline) else polyline(((x / SCALE, y / SCALE) for x, y in part), closed=True)
                for part in parts
            )
        else:
            area = aliased.stroke_area(outline, style, stage)
        whole = sum(area or (), Outline(winding=True))
        if not whole.points:
            return False
        if not self.as_windows and Lines.of(whole, IDENTITY, SCALE).narrow:
            self._stroke_pixels(outline, style, color, matrix, state)
            return True
        if isinstance(color, PatternInk):
            self._paint_shape(color, state, box, whole, IDENTITY)
            return True
        if not self.as_windows or isinstance(color, HatchBrush) or pattern_level(color) != OPAQUE:

            def masked(scale):
                lines = Lines.of(whole, IDENTITY, scale)
                return lines.pixels(scale), lambda: self._filled(lines, 1 if style.inset else 8)

            self._fill(color, state, box, masked)
            return True
        scale = finest_scale(box)
        lines = Lines.of(whole, IDENTITY, scale)
        colour = self._prepare(color)
        with self._clip(state, box, end=end), self._scaled(scale):
            size = rounded(_across(matrix) * scale)
            kind = GEOMETRIC_PEN | 0x200 | PEN_JOINS[LineJoin.BEVEL] if size > 0 else THIN_PEN
            pen = self.gdi.ext_create_pen(kind, max(size, 1), colour)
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
        return True

    @staticmethod
    def _width(style: PenStyle, state: State) -> float:
        """The width in world units, or in pixels for a pen of another unit."""
        if style.world:
            return style.width
        return device_length(style.width, style.unit, state.coordinates.device.dpi_x)

    @staticmethod
    def _plain(style: PenStyle) -> bool:
        """Whether the lines are whole and have ends that GDI knows."""
        return not (style.dashed or style.compound or style.anchored)

    @staticmethod
    def _even(style: PenStyle, outline: Outline, matrix: Matrix) -> bool:
        """Whether a wide line of GDI, which has one width and one kind of end, covers the same."""
        major, minor = _axes(matrix)
        if not style.world or style.transform.kind or (major - minor) * style.width >= 1:
            return False
        closed = {part.closed for part in outline.figures()}
        ends = style.start_cap == style.end_cap and (style.start_cap in PEN_CAPS or style.start_cap == LineCap.FLAT)
        return (ends or False not in closed) and not (style.inset and True in closed)

    def _stroked(self, lines: Lines) -> None:
        figures = lines.figures()
        points, types, closed = figures[0]
        shut = len(figures) == 1 and closed and lines.outline.curved and points[0] != points[-1]
        if len(figures) > 1 and not lines.outline.curved:
            every = tuple(points for points, _, _ in figures)
            if not any(closed for _, _, closed in figures):
                self.gdi.poly_polyline(every)
            elif self._together(figures):
                self.gdi.poly_polygon(tuple(shut_figure(points) if closed else points for points, _, closed in figures))
            else:
                for points, _, closed in figures:
                    self.gdi.polygon(shut_figure(points)) if closed else self.gdi.polyline(points)
        elif len(figures) > 1 or len({kind & KIND for kind in types[1:]}) > 1 or shut:
            self._path(figures, shut=shut)
            self.gdi.stroke_path()
        elif lines.outline.curved:
            self.gdi.poly_bezier(points)
        elif closed:
            self.gdi.polygon(points)
        else:
            self.gdi.polyline(points)

    def _together(self, figures: Sequence) -> bool:
        """Tell if one record of polygons has all these figures, of which some are closed.

        GDI+ has been seen to write an open one there too, which closes it, but none that all repeat their start.
        """
        if all(points[0] == points[-1] for points, _, _ in figures):
            return False
        first, _, begins = figures[0]
        if self.as_windows and begins and first[0] == first[-1]:
            return True  # The figure is a single point.
        return all(closed or len(points) < 3 for points, _, closed in figures)

    # Text

    def _text(self, record: drawing.DrawString | drawing.DrawDriverString, state: State, objects: ObjectTable) -> None:
        brush = SolidBrush(record.brush) if getattr(record, "color_brush", False) else objects.get(record.brush, Brush)
        if brush is None or (font := objects.get(record.font, Font)) is None:
            return
        if not self.as_windows and self._transparent(brush):
            return
        coordinates, mode, boxed = state.coordinates, state.text, state
        device = coordinates.device
        page, _ = device.page(coordinates.unit, coordinates.scale)
        stage = aliased.Stage(coordinates.matrix, state.clip.area, SolidInk(0), device.dpi_x, None, device.dpi_y)
        if isinstance(record, drawing.DrawString):
            from .strings import placed_string  # Most files have none to lay out.

            format = objects.get(record.format, StringFormat)
            characters = record.text
            first, items, box = placed_string(self.engine, record, format, font, stage, mode, page, simple=False)
            if not self.as_windows and any(isinstance(item, Rule) for item in items):
                # The lines as GDI+ draws them, which can be longer than those that it records.
                _, others, _ = placed_string(self.engine, record, format, font, stage, mode, page)
                items = [item for item in items if not isinstance(item, Rule)]
                items += [item for item in others if isinstance(item, Rule)]
            if box is not None:
                clip = state.clip.set_rectangle(box, CombineMode.INTERSECT, coordinates.matrix)
                boxed = replace(state, clip=clip)
            parts = [(item, getattr(item, "realization", None)) for item in items]
        else:
            characters = "".join(map(chr, record.glyphs))
            parts = [*placed_driver_string(self.engine, record, font, stage, mode, page)]
            first = parts[0][0] if parts else None
        paint = self._ink(brush, state)
        for item, realization in parts:
            if isinstance(item, Rule):
                style = PenStyle(item.width, UnitType.PIXEL, miter_limit=DEFAULT_MITER_LIMIT)
                self._stroke(paint, polyline((item.start, item.end)), style, coordinates.matrix, boxed)
                continue
            string = isinstance(record, drawing.DrawString)
            points = item.track if string else item.places(realization)
            if string and realization.source is None:
                points = [item.stage.matrix.mapper()(*point) for point in points]
            if string:
                run = _Written(item.every, item.characters, item.clusters)
            elif record.options & DriverStringOption.CMAP_LOOKUP:
                run = _Written(item.glyphs, characters[: len(item.glyphs)], range(len(item.glyphs)))
                characters = characters[len(item.glyphs) :]
            else:
                run = _Written(item.glyphs, None, range(len(item.glyphs)))
            inked = run.inked(item.face)
            if not _area(_along(item)) or string and not inked:
                continue
            cells = self._cells(item, run.glyphs, points, string)
            family = self._family(item, first)
            if self.as_windows:
                if _fits(family, item.vertical):
                    box, color = self._recorded_box(item, points), _text_color(brush)
                    self._run(item, realization, run, points, box, string, family, color, mode, boxed)
                continue
            if state.blend.copy and mode.smoothing is Smoothing.CLEAR_TYPE:
                continue  # GDI+ draws no such text.
            within = state if boxed.clip.area.encloses(self._ink_box(item, realization)) else boxed
            shown = self._shown(paint, within, cells)
            if isinstance(shown, int) and (_size(item) < SMALL or not self._drawn(cells)) and pattern_level(shown):
                shown = on_paper(shown)  # The pixels of a pattern would leave little of thin strokes.
            if not pattern_level(shown) or not within.clip.area.overlaps(cells):
                continue
            plain = isinstance(shown, int) and pattern_level(shown) == OPAQUE and _fits(family, item.upright)
            shapes = self._other_glyphs(item, run) & inked if plain else inked
            if inked - shapes or not inked:
                color = gdi_color(shown)
                edges = tuple(zip(self._texts or cells, cells, strict=True))
                self._texts = *map(min, edges[:2]), *map(max, edges[2:])
                shapes = self._run(item, realization, run, points, cells, string, family, color, mode, within, shapes)
                shapes &= inked
            if shapes:
                if string:  # GDI+ leaves out some marks.
                    shapes = {place for place, at in enumerate(item.shown) if at in shapes}
                self._glyph_shapes(item, realization, shapes, shown, mode, within)

    def _square(self) -> bool:
        """Whether the pixels are, as GDI draws letters wider or narrower than GDI+ if they are not."""
        device = self.gdi.device
        (wide, high), (across, down) = device.pixels, device.millimetres
        return abs(wide * down / (high * across) - 1) < 0.02

    def _family(self, text: Text, first: Text | None) -> str:
        """The family that GDI is asked for: the file's own where that is missing, and GDI has the same one instead."""
        if not self.as_windows and first is not None and text.face is first.face:
            request = FontRequest(face_name=text.font.family.split("\0", 1)[0][:31], charset=1)
            fonts = self.engine.fonts
            if fonts.supplied_face(request) is None and fonts.resolve(request).family == text.face.family:
                return request.face_name
        return text.face.family

    def _transparent(self, brush: Brush) -> bool:
        if not isinstance(brush, TextureBrush):
            return not any(color >> 24 for color in _colours(brush))
        if not isinstance(brush.image, Bitmap) or (source := self._load(brush.image)) is None:
            return False
        return not any(any(source.straight_row(y)[3 : 4 * source.width : 4]) for y in range(source.height))

    @staticmethod
    def _other_glyphs(text: Text, run: _Written) -> set[int]:
        """The places of the glyphs that GDI has others for in upright text."""
        if not text.upright:
            return set()
        face = text.face.vertical_face
        if face is None or text.italic or text.backward or _crooked(_along(text), text.face.units_per_em):
            return {*range(len(run.glyphs))}
        result = {place for place, index in enumerate(run.glyphs) if index not in face.turned}
        if run.characters is not None:
            for first, last, start, end in run.pieces():
                # GDI puts marks on a character, but joins no characters in upright text.
                known = last - first > 1 or (
                    face.cmap.get(ord(run.characters[start])) == run.glyphs[first] and first not in text.moved
                )
                if last - first < end - start or not known:
                    result.update(range(first, last))
        return result

    def _glyph_shapes(
        self, text: Text, realization: Realization, places: set[int], paint: Paint, mode: TextMode, state: State
    ) -> None:
        """Fill the outlines of the glyphs at these places, or their pixels if they are so small that parts would be lost."""
        outline, pixels = None, None
        if realization.source is not None and _size(text) < SMALL:
            hint = "SINGLE_BIT_PER_PIXEL_GRID_FIT" if mode.fitted else "SINGLE_BIT_PER_PIXEL"
            pixels = self.engine.pixels(text, replace(mode, hint=TextRenderingHint[hint]), places)
        if pixels is None:
            outline, matrix = self.engine.outline(text, realization, places)
        else:
            boxes = pixels.boxes  # The outline of all has slopes, which show when a program enlarges it.
            corners = (((x0, y0), (x1, y0), (x1, y1), (x0, y1)) for x0, y0, x1, y1 in boxes)
            outline, matrix = Outline(tuple(chain(*corners)), b"\0\1\1\x81" * len(boxes)), IDENTITY
        if not outline.points or not aliased.drawable(box := bounds(outline.points, matrix)):
            return

        def filled(scale):
            lines = Lines.of(outline, matrix, scale)
            return lines.pixels(scale), lambda: self._filled(lines)

        around = pixels_around(box)
        if isinstance(paint, PatternInk):
            self._paint_shape(paint, state, around, outline, matrix)
        else:
            self._fill(paint, state, around, filled)

    @staticmethod
    def _advance(text: Text, index: int, mode: TextMode, turned: bool) -> int:
        """How far a glyph goes in whole pixels, which GDI+ has from GDI's font of whole pixels if it fits text."""
        matrix = text.baseline
        wide = text.drawn_design_advance(index) * hypot(matrix.m11, matrix.m12)
        if not mode.fitted:
            return rounded(wide)
        height, face = hypot(matrix.m21, matrix.m22) * text.face.units_per_em, text.face
        em = rounded(height) * (face.units_per_em / (face.ascent + face.descent) if turned else 1)
        return ceil(wide / height * em - 0.5) + text.bold

    @staticmethod
    def _cells(text: Text, glyphs: Sequence[int], points: Sequence[PointF], characters: bool) -> Box:
        """The pixels of the cells of glyphs, with the space beside them that a string has."""
        matrix, metrics = _along(text), text.face.design_metrics
        beside = text.face.units_per_em / 6 if characters else 0
        corners = [
            (x + across * matrix.m11 + down * matrix.m21, y + across * matrix.m12 + down * matrix.m22)
            for index, (x, y) in zip(glyphs, points, strict=True)
            for across in (-beside, text.drawn_design_advance(index) + beside)
            for down in (-metrics.ascent, metrics.descent)
        ]
        (left, right), (top, bottom) = ((min(edges), max(edges)) for edges in zip(*corners, strict=True))
        return pixels_around((left, top, right - left, bottom - top))

    @staticmethod
    def _ink_box(text: Text, realization: Realization) -> Box:
        """The pixels that the ink of glyphs can reach."""
        matrix, face = text.turned, text.face
        if realization.source is None:
            points = text.stage.matrix.transform(text.world_origins(realization))
        else:
            points = text.origins(realization)
        corners = []
        for index, (x, y) in zip(text.glyphs, points, strict=True):
            if index in face.ink_spans:
                (left, right), (bottom, top) = face.ink_spans[index], face.ink_heights[index]
                more = (
                    face.units_per_em / 40 * text.bold + 0.34 * max(map(abs, (left, right, bottom, top))) * text.italic
                )
                corners += [
                    (x + across * matrix.m11 - up * matrix.m21, y + across * matrix.m12 - up * matrix.m22)
                    for across in (left - more, right + more)
                    for up in (bottom - more, top + more)
                ]
        (left, right), (top, bottom) = ((min(edges), max(edges)) for edges in zip(*corners or [(0, 0)], strict=True))
        return pixels_around((left, top, right - left, bottom - top))

    @staticmethod
    def _recorded_box(text: Text, points: Sequence[PointF]) -> Box:
        """The ink of glyphs that stand at some pixels, as Windows takes it to tell whether a clip cuts any off.

        It takes upright glyphs as they are before it turns them.
        """
        matrix, face = text.turned, text.face
        if text.upright:
            whole = text.stage.matrix.times(text.size / face.units_per_em)
            matrix = Matrix(whole.m11, whole.m12, whole.m21, whole.m22)
        corners = [
            (x + across * matrix.m11 - up * matrix.m21, y + across * matrix.m12 - up * matrix.m22)
            for index, (x, y) in zip(text.glyphs, points, strict=False)
            if index in face.ink_spans
            for across in face.ink_spans[index]
            for up in face.ink_heights[index]
        ]
        (left, right), (top, bottom) = ((min(edges), max(edges)) for edges in zip(*corners or points, strict=True))
        return rounded(left), rounded(top), rounded(right), rounded(bottom)

    @staticmethod
    def _drawn_origins(text: Text, realization: Realization, place: Matrix | None) -> dict[int, PointF]:
        """Where the glyphs of a string begin that GDI+ draws, by their places in its run."""
        if realization.source is None:
            points = text.stage.matrix.transform(text.world_origins(realization))
        else:
            points = text.origins(realization)
        if place is not None:
            points = place.inverse().transform(points)
        return dict(zip(text.shown, points, strict=True))

    def _run(
        self,
        text: Text,
        realization: Realization,
        run: _Written,
        points,
        cells: Box,
        string: bool,
        family: str,
        color,
        mode,
        state,
        shapes: Set[int] = frozenset(),
    ) -> Set[int]:
        """Glyphs of one font: together if they stand on a line across, or else one by one.

        It leaves out those at some places, and what GDI would draw other glyphs for, and returns the places of both.
        """
        matrix, place, units = _along(text), None, text.face.units_per_em
        area = _area(matrix)
        # GDI+ writes a font with a positive height for mirrored text, which GDI turns and doesn't mirror.
        turned, leaning = area < 0 and self.as_windows, False
        if turned and text.upright:
            matrix = Matrix(-matrix.m11, -matrix.m12, -matrix.m21, -matrix.m22)
        elif not self.as_windows:
            if leaning := text.italic and not text.face.truetype and not text.upright:
                # GDI makes PostScript letters lean less.
                lean = OBLIQUE / 0x10000
                down = matrix.m21 - lean * matrix.m11, matrix.m22 - lean * matrix.m12
                matrix = Matrix(matrix.m11, matrix.m12, *down)
            em = _crooked(matrix, units)
            if not em and not text.upright and (_size(text) < TINY or not self._square()):
                em = ceil(_size(text))
            if em:
                em *= SCALE  # For the places of small letters.
                place, matrix = matrix.times(units / em), Matrix(em / units, 0.0, 0.0, em / units)
            elif area < 0:
                place, matrix = MIRRORED, matrix @ MIRRORED
            if place is not None:
                points, area = place.inverse().transform(points), _area(matrix)
        angle = rounded(-degrees(atan2(matrix.m12, matrix.m11)) * 10) % 3600
        # A style that the fonts can't have is not asked of GDI, which would make it.
        style, member = text.font.style, text.face.member
        wider = text.wider if self.as_windows else text.bold
        heavy = style & FontStyle.BOLD and (wider or member is not None and member.weight > MEDIUM)
        if self.as_windows:
            sloped = style & FontStyle.ITALIC and not (style & FontStyle.BOLD and text.italic and not text.bold)
        else:
            sloped = style & FontStyle.ITALIC and (text.italic and not leaning or text.face.italic)
        across = (matrix.m21, matrix.m22) if text.upright else (matrix.m11, matrix.m12)
        height = abs(area) / hypot(*across) * units
        request = FontRequest(
            height=floor(f32(height + 0.5)) if turned else -rounded(height),
            escapement=angle,
            orientation=angle,
            weight=700 if heavy else 400,
            italic=int(bool(sloped)),
            charset=2 if self.engine.fonts.symbolic(text.face) else int(not text.face.truetype),
            out_precision=OUT_TT_ONLY_PRECIS,
            quality=TEXT_QUALITY.get(mode.hint, 3),
            face_name="@" * text.upright + family,
        )
        alone = text.vertical or string and (turned or matrix.m11 < 0)
        if place in (None, MIRRORED):
            # Windows keeps a level driver string together, though the font goes on along its own line.
            alone = alone or not state.coordinates.matrix.simple or bool(angle) and not self.as_windows
            wide = {index: self._advance(text, index, mode, turned) for index in {*run.glyphs}}
        else:
            wide = {index: rounded(text.drawn_design_advance(index) * matrix.m11) for index in {*run.glyphs}}
        shared = self.as_windows and string and text.upright
        lines = partial(self._lines, run, points, string, wide, alone=alone, backward=text.backward, shared=shared)
        if string and not self.as_windows and not text.upright:
            drawn = self._drawn_origins(text, realization, place)
            firsts = {start: first for first, _, start, _ in run.pieces()}
            for start, end, *at, steps in lines(shapes, words=True):
                word = range(firsts[start], firsts.get(end, len(run.glyphs)))
                own = [(run.glyphs[index], *drawn[index]) for index in word if index in drawn]
                if not self.shaper.draws(
                    request, text.face, run.characters[start:end], at, steps, own, backward=text.backward
                ):
                    shapes = shapes | {*word}
            if not run.inked(text.face) - shapes:
                return shapes
        gdi = self.gdi
        self._start()
        gdi.set_background_mode(1)
        gdi.set_text_color(color)
        gdi.set_text_alignment(TA_BASELINE)
        asked = request, None
        if self.as_windows:
            # Windows makes one again for another size, even if it comes to the same request, but not for another hint.
            asked = replace(request, quality=0), text.size
        if self._font is None or self._font[0] != asked:
            if self._font is not None:
                gdi.delete_object(self._font[1])
            self._font = asked, gdi.create_font(request)
        gdi.select_object(self._font[1])
        with self._clip(state, cells), self._placed(place) if place is not None else nullcontext():
            for first, last, x, y, steps in lines(shapes):
                options = ETO_RTLREADING if text.backward else 0
                gdi.ext_text_out(x, y, run.part(first, last), options, None, steps)
        gdi.select_object(self.font)
        return shapes

    @staticmethod
    def _lines(
        run: _Written,
        points: Sequence[PointF],
        string: bool,
        wide: dict[int, int],
        shapes: Set[int],
        *,
        alone: bool,
        backward: bool,
        shared: bool = False,
        words: bool = False,
    ) -> Iterator[tuple[int, int, int, int, tuple[int, ...]]]:
        """What of a run goes into a record: from a character to another, where, and how far each goes."""
        pieces = run.pieces()
        places = [points[first] for first, *_ in pieces]
        if backward:
            # The left end of what comes before is the right one of a piece.
            places = [points[last - 1] for _, last, *_ in pieces]
        whole = [(rounded(x), rounded(y)) for x, y in places]
        steps = [abs(rounded(x1 - x0)) for (x0, _), (x1, _) in pairwise(places)]
        own = [sum(wide[index] for index in run.glyphs[first:last]) for first, last, *_ in pieces]
        if shared:  # GDI+ divides what a piece of upright text takes among its glyphs, and then goes that far once.
            own = [rounded(width / (last - first)) for width, (first, last, *_) in zip(own, pieces, strict=True)]
        level = len({rounded(y) for _, y in points}) == 1
        apart = alone or (string and not level)
        if alone and (string or run.characters is None):
            steps = own
        elif backward:
            steps = [own[0], *steps]
        else:
            steps = [*steps, own[-1] if string else 0]
        drawn = [first in shapes for first, *_ in pieces]
        # In a string off the line each cluster is on its own, in a driver string each part that is level.
        breaks = (
            at
            for at in range(1, len(pieces))
            if drawn[at] != drawn[at - 1]
            or words
            and run.characters[pieces[at - 1][2]] in SPACES
            or not backward
            and (apart or (not string and places[at][1] != places[at - 1][1]))
        )
        for start, end in pairwise([0, *breaks, len(pieces)]):
            if drawn[start]:
                continue
            widths = []
            for step, (_, _, first, last) in zip(steps[start:end], pieces[start:end], strict=True):
                each, count = step // (last - first), last - first
                widths += [each] * (count - 1) + [step - each * (count - 1)]
            yield pieces[start][2], pieces[end - 1][3], *whole[end - 1 if backward else start], tuple(widths)

    @contextmanager
    def _placed(self, matrix: Matrix) -> Iterator[None]:
        """Coordinates that a linear transform takes to pixels."""
        self.gdi.save_dc()
        self.gdi.set_graphics_mode(GM_ADVANCED)
        self.gdi.modify_world_transform(*astuple(matrix), MWT_LEFTMULTIPLY)
        yield
        self.gdi.restore_dc(-1)

    def _image(self, record: Record, state: State, objects: ObjectTable) -> None:
        image = objects.get(record.image, Image)
        if image is None:
            return
        if not isinstance(image, Bitmap):
            player = self.within
            metafile = DualMetafile(
                record, image, state, player.graphics, player.limits, player.gdi, as_windows=self.as_windows
            )
            self.draw_metafile(metafile)
            return
        self._bitmap(record, self._load(image), state, objects)

    def changed_image(
        self, record: drawing.DrawImagePoints, image: Bitmap, effect: Effect, state: State
    ) -> tuple[drawing.DrawImagePoints, Bitmap] | None:
        """The image that GDI+ makes of the pixels that an effect changes, and how it draws that, if any of it shows."""
        if (pixels := self._load(image)) is None:
            return None
        shifted = state.coordinates.pixel_offset in SHIFTED
        if self.as_windows and self.within and shifted:
            # Those of a program are recorded with a source that GDI+ has moved. It moves those of a metafile, too.
            x, y, *size = record.source
            moves = (0 if side < 0 else 0.5 for side in size)
            record = replace(record, source=(sub(x, next(moves)), sub(y, next(moves)), *size))
        area, matrix = source_to_world(record.source, destination(record), record.unit, pixels.dpi)
        box = pixels_around(bounding_box(matrix @ state.coordinates.matrix, area))
        if not state.clip.area.overlaps(box) or (changed := apply_effect(effect, pixels, area, self.red_eyes)) is None:
            return None
        if self.red_eyes.guessed and self.as_windows:
            raise UnsupportedOperation("No GDI records for a dual file yet: red eyes corrected by what is in memory")
        part, left, top = changed
        rows = [part.straight_row(y) for y in range(part.height)]
        made = Bitmap.from_file(write_png(part.width, rows, alpha=not part.without_alpha))
        x, y, *size = record.source
        # GDI+ has moved the first source by half a pixel already, and moves that again.
        across = down = 0.5 if shifted else 0
        mirrored = self.as_windows and self.within and min(size) < 0
        if mirrored:
            across, down = (0 if side < 0 else offset for side, offset in zip(size, (across, down), strict=True))
        if not self.as_windows or mirrored:
            # In a mirrored part, or in units other than pixels, Windows' own records do not show what EMF+ records do.
            # In a metafile they do, and a mirrored part is beside its points.
            x, y, *size = area
            top_left, top_right, _, bottom_left = matrix.transform(area.corners)
            points = short_or_float((top_left, top_right, bottom_left))
            record = replace(record, unit=UnitType.PIXEL, points=points)
        return replace(record, effect=False, source=(_within(x, left, across), _within(y, top, down), *size)), made

    def draw_bitmap(self, record: drawing.DrawImagePoints, image: Bitmap, state: State, objects: ObjectTable) -> tuple:
        """The GDI records of a bitmap that GDI+ made, in the place of the one that a record names."""
        before = len(self.gdi.records)
        self._bitmap(record, self._recorded(image), state, objects)
        return tuple(self.gdi.records[before:])

    def _bitmap(self, record: Record, source: PixelSource | None, state: State, objects: ObjectTable) -> None:
        if source is None:
            return
        attributes = objects.get(record.attributes, ImageAttributes)
        area, matrix = source_to_world(record.source, destination(record), record.unit, source.dpi)
        matrix = matrix @ state.coordinates.matrix
        if matrix.simple or same_size(matrix):
            self._upright_image(source, record, area, matrix, state, attributes)
        else:
            self._turned_image(source, record, area, matrix, state, attributes)

    def _upright_image(
        self,
        source: PixelSource,
        record: drawing.DrawImage | drawing.DrawImagePoints,
        area: Extent,
        matrix: Matrix,
        state: State,
        attributes: ImageAttributes | None,
    ) -> None:
        wrapped = attributes is not None and (attributes.wrap_mode != WrapMode.CLAMP or attributes.clamp_color >> 24)
        if not self.as_windows and (enlarged_visibly(matrix) or wrapped and _reaches_beyond(source, area)):
            # GDI+ blends large pixels with those beside them, up to half a pixel from the edges.
            self._image_pixels(source, record, matrix, area, state, attributes)
            return
        (x, y), _, (right, bottom), _ = (
            (pixel_edge(across), pixel_edge(down)) for across, down in matrix.transform(area.corners)
        )
        if not self.as_windows and max(source.width, source.height) > 0x7FFF:  # Whose pixels GDI+ doesn't all reach.
            self._image_pixels(source, record, matrix, area, state, attributes)
            return
        left, top = rounded(area.x), rounded(area.y)
        columns, lines = (left, left + rounded(area.width)), (top, top + rounded(area.height))
        (left, last), (top, end) = (
            (max(edges[0], 0), min(edges[1], size)) for edges, size in ((columns, source.width), (lines, source.height))
        )
        across = down = width = height = 0
        turned = not matrix.simple  # By a quarter, so that columns are lines.
        if left < last and top < end:
            axes = (*columns, source.width), (*lines, source.height)
            across, width = cut_axis(right - x, *axes[turned])
            down, height = cut_axis(bottom - y, *axes[not turned])
        if not width or not height:
            if not self.as_windows and self._image_pixels(source, record, matrix, area, state, attributes):
                return
            if (
                columns[0] < columns[1]
                and lines[0] < lines[1]
                and state.clip.area.overlaps((min(x, right), min(y, bottom), max(x, right), max(y, bottom)))
            ):
                self._start()  # The mode is all that Windows sets then.
                self.gdi.set_stretch_mode(HALFTONE_MODE if left < last and top < end else COLORONCOLOR)
            return
        x, y = x + across, y + down
        box = min(x, x + width), min(y, y + height), max(x, x + width), max(y, y + height)
        if not state.clip.area.overlaps(box):
            return
        charge_bitmap_work((last - left) * (end - top))
        cells = slice(4 * left, 4 * last)
        rows = [unpack(f"<{last - left}I", source.straight_row(line)[cells]) for line in range(top, end)]
        if copied := self._copied(state, box):
            rows = [tuple(copied(multiplied(pixel)) for pixel in row) for row in rows]
        if turned:
            rows = list(zip(*rows, strict=True))
        if any(pixel >> 26 for row in rows for pixel in row):  # GDI+ takes less for nothing.
            across = down = False
            if same_size(matrix) and (abs(width), abs(height)) == (len(rows[0]), len(rows)):
                # GDI+ turns and mirrors such an image as a whole.
                across, down = width < 0, height < 0
                rows = [row[::-1] if across else row for row in (reversed(rows) if down else rows)]
                x, y, width, height = min(x, x + width), min(y, y + height), abs(width), abs(height)
            # The dither takes the even one of two pixels that are as near.
            shown = (max(round(area.x), 0), last, source.width), (max(round(area.y), 0), end, source.height)
            start = dither_start(shown[turned], across, shown[not turned], down, turned=turned)
            left, top, right, bottom = box
            with self._clip(state, box, end=(left, top, right + 1, bottom + 1)):
                self._stretch_pixels(rows, (x, y, width, height), image=True, start=start)

    def _image_pixels(
        self,
        source: PixelSource,
        record: drawing.DrawImage | drawing.DrawImagePoints,
        matrix: Matrix,
        area: Extent,
        state: State,
        attributes: ImageAttributes | None,
    ) -> bool:
        """Draw an image as its record does, pixel by pixel. False if there are none."""
        visible = (
            state.clip.area & Area(self.surface) & Area(pixels_around(bounds(matrix.transform(area.corners), IDENTITY)))
        )
        if visible.empty:
            return False
        rows = image_rows(
            source,
            record.source,
            destination(record),
            visible.box,
            state.coordinates,
            unit=record.unit,
            interpolation=state.interpolation,
            attributes=attributes,
        )
        if copied := self._copied(state, visible.box):
            rows = [tuple(copied(multiplied(pixel)) for pixel in row) for row in rows]
        if not any(pixel >> 26 for row in rows for pixel in row):  # GDI+ takes less for nothing.
            return False
        left, top, right, bottom = visible.box
        with self._clip(state, visible.box):
            self._draw_pixels(rows, left, top, image=True)
        return True

    def _turned_image(
        self,
        source: PixelSource,
        record: drawing.DrawImage | drawing.DrawImagePoints,
        area: Extent,
        matrix: Matrix,
        state: State,
        attributes: ImageAttributes | None,
    ) -> None:
        """GDI only has to stretch the turned image, to which GDI+ clips.

        GDI+ does that with the methods that programs use, which it records, too.
        """
        coordinates = state.coordinates
        box = left, top, right, bottom = _edges(matrix.transform(area.corners))
        if not matrix.determinant:
            return
        limits, shape = state.clip.area, state.clip.shape
        place = destination(record)
        mirrored = len(place) == 3 and min(record.source[2:]) < 0
        beside = mirrored and _edges(coordinates.matrix.transform(_corners(*place))) != box
        exact = beside or enlarged_visibly(matrix) or _reaches_beyond(source, area) or not limits.meets(box)
        if not self.as_windows and exact:
            self._image_pixels(source, record, matrix, area, state, attributes)
            return
        if not limits.overlaps(pixels_around(bounds(matrix.transform(area.corners), IDENTITY))):
            return
        rows = turned_rows(source, area, matrix, attributes, pixel_offset=coordinates.pixel_offset)
        if copied := self._copied(state, box):
            rows = [tuple(copied(multiplied(pixel)) for pixel in row) for row in rows]
        if mirrored:
            # GDI+ doesn't mirror such an image where it is, but beside the three points.
            _, world = source_to_world(record.source, place, record.unit, source.dpi)
            first, second, _, third = world.transform(area.corners)
            place = first, second, third
        path = parallelogram(place, coordinates.matrix, shifted=coordinates.pixel_offset in SHIFTED)
        clip = state.clip.set_path(path, CombineMode.INTERSECT, coordinates.matrix)
        if any(pixel >> 26 for row in rows for pixel in row):
            with self._clip(replace(state, clip=clip), box, always=True):
                self._stretch_pixels(rows, (left, top, right - left, bottom - top), image=True)
        self.clipped = path, shape_region(shape, coordinates.matrix.inverse() or IDENTITY)

    _DRAW = {
        fixed.Clear: _clear,
        **dict.fromkeys(aliased.SHAPES, _shape),
        drawing.DrawString: _text,
        drawing.DrawDriverString: _text,
        drawing.DrawImage: _image,
        drawing.DrawImagePoints: _image,
    }


# Whole files


def _surface(header: EmfHeader) -> Box:
    """The pixels that the picture frame reaches."""
    left, top, right, bottom = (
        edge / 100 * pixels / size
        for edge, pixels, size in zip(header.frame, header.device * 2, header.millimetres * 2, strict=True)
    )
    return floor(left), floor(top), ceil(right) + 1, ceil(bottom) + 1


class Program:
    """Copies the GDI records of a program, whose objects share the handle table with those of the fallback."""

    def __init__(self, fallback: Fallback):
        self.fallback, self.gdi = fallback, fallback.gdi
        self.objects: dict[int, tuple[int, Handle | None]] = {}
        self.creations: dict[Handle, EmfRecord] = {}
        self.saved: list[tuple[Handle, Handle]] = []

    def copy(self, record):
        kind = emf_record_type(record)
        if isinstance(record, EmfUnknownRecord):
            return record
        self.fallback.left = self.fallback.left.after(kind, record)
        if self.fallback.as_windows:
            follow(self.fallback.gdi, record)
        if kind == EmfRecordType.SAVEDC:
            self.saved.append((self.fallback.pen, self.fallback.brush))
        elif kind == EmfRecordType.RESTOREDC:
            self._restore(record.saved_dc)
        elif kind == EmfRecordType.SELECTOBJECT:
            self._select(record.object_index)
        elif kind in CREATIONS:
            self.objects[record.object_index] = slot, handle = self._new(CREATIONS[kind])
            self.creations[handle] = record
        slot, handle = self.objects.get(getattr(record, "object_index", 0), (None, None))
        if kind in (EmfRecordType.DELETEOBJECT, EmfRecordType.DELETECOLORSPACE) and handle is not None:
            del self.objects[record.object_index]
            self.gdi.delete_object(handle)
            self._replace(handle)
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

    def _replace(self, deleted: Handle) -> None:
        """An object that is deleted while it is selected stays so, and is created again when it is put back."""
        creation = self.creations.pop(deleted)
        used = self.fallback.pen, self.fallback.brush, *(handle for pair in self.saved for handle in pair)
        if deleted not in used:
            return
        try:
            ((name, arguments),) = calls_of(creation, self.gdi.limits.max_bitmap_pixels)
        except ValueError:
            raise UnsupportedOperation(
                "No GDI records for a dual file yet: a damaged object that is deleted while it is selected"
            ) from None
        again = getattr(self.gdi, name)(**arguments)
        self.creations[again] = creation
        pen, brush, *saved = (again if handle == deleted else handle for handle in used)
        self.fallback.pen, self.fallback.brush = pen, brush
        self.saved = list(zip(saved[::2], saved[1::2], strict=True))

    def _select(self, index: int) -> None:
        if index & STOCK_OBJECT:
            handle = self.fallback.stock(index & ~STOCK_OBJECT)
        elif (handle := self.objects.get(index, (0, None))[1]) is None:
            return
        self.gdi.select_object(handle)
        creation = self.creations.get(handle)
        if handle.kind == "pen":
            self.fallback.pen = handle
        elif handle.kind == "brush" and (creation is None or emf_record_type(creation) in BRUSHES):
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


BRUSHES = (EmfRecordType.CREATEBRUSHINDIRECT, EmfRecordType.CREATEMONOBRUSH, EmfRecordType.CREATEDIBPATTERNBRUSHPT)
# All slots are alike, so a brush stands for the objects that a drawing of the fallback does not put back.
CREATIONS = {kind: _any_brush for kind in EmfRecordType if "CREATE" in kind.name} | {
    EmfRecordType.CREATEPEN: _any_pen,
    EmfRecordType.EXTCREATEPEN: _any_pen,
}


def _within(place: float, start: int, offset: float) -> float:
    """Where a source rectangle begins in the part of an image from ``start``, with the sign that GDI+ gives a zero."""
    return sub(sub(place, start), offset) or (-0.0 if start else 0.0)


def _across(matrix: Matrix) -> float:
    """The width that a pen of one unit has for GDI+, however the matrix distorts it."""
    return hypot(matrix.m11, matrix.m12)


def _axes(matrix: Matrix) -> tuple[float, float]:
    """The semi-axes of the ellipse that a unit circle becomes, however small, the major one first."""
    total = hypot(matrix.m11 + matrix.m22, matrix.m12 - matrix.m21)
    skew = hypot(matrix.m11 - matrix.m22, matrix.m12 + matrix.m21)
    return (total + skew) / 2, abs(total - skew) / 2


def _corners(first: PointF, second: PointF, third: PointF) -> tuple[PointF, ...]:
    return first, second, third, tuple(sub(add(b, c), a) for a, b, c in zip(first, second, third, strict=True))


def _edges(corners: Iterable[PointF]) -> Box:
    across, down = zip(*corners, strict=True)
    return pixel_edge(min(across)), pixel_edge(min(down)), pixel_edge(max(across)), pixel_edge(max(down))


def _ordered(rect: RectF) -> RectF:
    x, y, width, height = rect
    if width < 0:
        x, width = add(x, width), -width
    if height < 0:
        y, height = add(y, height), -height
    return x, y, width, height


class _NeedsPixels(Exception):
    """A metafile whose records have no equal in GDI, by its ``data``."""

    def __init__(self, data: bytes):
        super().__init__()
        self.data = data


class _Conversion:
    """One file becoming a dual one.

    The metafiles in it that are in ``flat``, or all if that is None, become pixels.
    """

    def __init__(
        self,
        metafile: Metafile,
        fonts: FontCollection | None,
        limits: Limits | None,
        as_windows: bool,
        flat: frozenset[bytes] | None = frozenset(),
    ):
        self.flat = flat
        header = file_header(metafile)
        fonts = SystemFontCollection() if fonts is None else fonts
        if header is None or header.dual:
            raise ValueError("Only a file with EMF+ records alone can become a dual one")
        self.source, self.header, self.as_windows = metafile, header, as_windows
        source = metafile.header
        self.recorder = Recorder(
            device=ReferenceDevice(tuple(source.device), tuple(source.millimetres), micrometres=source.micrometres),
            fonts=fonts,
            as_windows=True,
        )
        left, top, right, bottom = source.frame
        if right < left or bottom < top:  # Of a drawing of nothing, which cannot be played. The frame does not matter.
            metafile = replace(metafile, header=replace(source, frame=(0, 0, 1, 1)))
        self.player = Player(metafile, Graphics(1, 1, fonts=fonts, limits=limits), strict=True, limits=limits)
        self.images = ImagePainter(self.player.graphics, recorded_image)
        self.fallback = Fallback(
            self.recorder,
            _surface(source),
            self.player.graphics.text,
            self.images.pixels,
            as_windows,
        )
        self.program = Program(self.fallback)
        self.player.state = State(Coordinates(device=Device.of(header)), clip=Clipping.within(UNLIMITED))
        self.writer = Writer(dual=True)
        self.places = ObjectPlaces()
        self.effect: system.SerializableObject | None = None  # Until the drawing that it is for.

    def run(self) -> Metafile:
        records, box = self._records()
        for record in records:
            data = comment_data(record)
            if data is not None:
                payload = Payload.from_bytes(data, limits=self.player.limits)
                if not payload.valid:
                    raise ValueError("An EMF+ comment is damaged")
                self.player.lent = False
                for item in self.player.within_budget(payload.records):
                    self._play(item)
                self._write_effect()
            elif self.player.lent and emf_record_type(record) != EmfRecordType.EOF:
                if self.as_windows or not without_runs(record):
                    self.writer.gdi(self.program.copy(record))
        if box is not None:
            self.writer.gdi(*self.fallback.finish(box))
        # Without bounds, GDI+ only notices after the last comment that the device context has to be restored.
        # Closing the metafile undoes the saves that the program left.
        saves = len(self.program.saved)
        return self._file(self.fallback.lend() + ((RestoreDC(-saves),) if saves else ()))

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
        draws = kind in DRAWING or kind == RecordType.STROKEFILLPATH  # Which GDI+ reads and never writes.
        if kind in (RecordType.HEADER, RecordType.ENDOFFILE):
            return
        if kind == RecordType.GETDC:
            self.writer.gdi_before(*self.fallback.lend())
        if player.choosing:  # GDI+ ignores all but the change to GDI.
            player.lent |= kind == RecordType.GETDC
            self.writer.add(record)
            return
        player.lent = False
        if kind != RecordType.DRAWIMAGEPOINTS:
            self._write_effect()
        if kind == RecordType.OBJECT:
            more = player.objects.pending
            player.objects.add(record)
            self.writer.add(self.places.store(record, more=more) if isinstance(record, system.Object) else record)
            return
        read = interpreted(record)
        if isinstance(read, system.SerializableObject):
            self.effect = read
            self._set_effect(read)
            return
        if isinstance(read, UnknownRecord):
            self.writer.add(record)
        else:
            if restores := self.as_windows and isinstance(read, fixed.Restore | fixed.EndContainer) and accepted(read):
                player.play_emf_plus(0, read)
                if deleted := self.fallback.at_depth(len(player.saved)):
                    self.writer.gdi(*deleted)
            *again, changed = self.places.use(read)
            self.writer.add(*again)
            self._write_effect()
            self.writer.add(record if changed is read else changed)
            if restores:
                return
        if not accepted(read):
            player.effect.refused(record)
            if draws:
                raise UnsupportedOperation(
                    f"No GDI records for a dual file yet: an EMF+ record {kind:#x} that GDI+ refuses"
                )
        elif isinstance(image := self._image(read), MetafileImage):
            player.effect.take(used=False)  # GDI+ draws a metafile without it.
            self._draw_metafile(read, image)
        elif isinstance(read, drawing.DrawImagePoints) and (effect := player.effect.take(used=read.effect)):
            if isinstance(image, Bitmap):
                self._draw_changed(read, image, effect)
        elif draws:
            with player.graphics.geometry.activate():
                self.writer.gdi(*self.fallback.draw(read, player.state, player.objects))
                self._record_clip()
        elif not (isinstance(read, fixed.SetClipRect | fixed.SetClipRegion) and self._clip_reversed(read)):
            player.play_emf_plus(0, read)
            if self.as_windows:
                self.fallback.at_depth(len(player.saved))

    def _clip_reversed(self, record: fixed.SetClipRect | fixed.SetClipRegion) -> bool:
        """Clip to rectangles with negative sizes, if there are any.

        GDI+ clips to nothing then, unless there is a transform. A player that
        makes the picture larger or smaller has one.
        """
        state = self.player.state
        if self.as_windows or state.coordinates.matrix.kind:
            return False
        if isinstance(record, fixed.SetClipRect):
            old = Region.rect(*record.rect)
        elif (old := self.player.objects.get(record.region, Region)) is None:
            return False
        nodes = tuple(
            replace(node, value=_ordered(node.value)) if node.type == RegionNodeType.RECT else node
            for node in old.nodes
        )
        if nodes == old.nodes:
            return False
        if isinstance(record, fixed.SetClipRect):
            clip = state.clip.set_rectangle(nodes[0].value, record.combine, IDENTITY)
        else:
            clip = state.clip.set_region(replace(old, nodes=nodes), record.combine, IDENTITY)
        self.player.state = replace(state, clip=clip)
        return True

    def _image(self, record: Record) -> Image | None:
        if not isinstance(record, drawing.DrawImage | drawing.DrawImagePoints):
            return None
        return self.player.objects.get(record.image, Image)

    def _write_effect(self) -> None:
        if self.effect is not None:
            self.writer.add(self.effect)
            self.effect = None

    def _set_effect(self, record: system.SerializableObject) -> None:
        effect, player = record.effect(), self.player
        if record.guid == ColorLookupTable.guid and len(record.data) == COLOR_CURVE_SIZE:
            # GDI+ writes the parameters of a colour curve as if they were a table, which it cannot play then.
            effect = read_effect(ColorCurve.guid, record.data)
            player.effect.set(effect.guid, effect)
        else:
            player.effect.set(record.guid, effect)

    def _draw_changed(self, record: drawing.DrawImagePoints, image: Bitmap, effect: Effect) -> None:
        """GDI+ makes a new image of the pixels that an effect changes, and draws that as any other."""
        player, state = self.player, self.player.state
        with player.graphics.geometry.activate():
            changed = self.fallback.changed_image(record, image, effect, state)
            if changed is None:
                return
            moved, made = changed
            if self.as_windows:  # It writes that drawing, too, so that a player draws both.
                (named,) = self.places.use(moved)
                slot, objects = self.places.add(written(made, self.header.version, as_windows=True))
                self.places.touch(record.image)
                self.writer.add(*objects, replace(named, image=slot))
            self.writer.gdi(*self.fallback.draw_bitmap(moved, made, state, player.objects))
            self._record_clip()

    def _draw_metafile(self, record: drawing.DrawImage | drawing.DrawImagePoints, image: MetafileImage) -> None:
        player = self.player
        if self.flat is None or image.data in self.flat:
            box = (player.state.clip.area & Area(_surface(self.source.header))).box
            if box[0] < box[2] and box[1] < box[3]:
                rows = metafile_rows(record, image, player, box)
                self.writer.gdi(*self.fallback.draw_rows(rows, player.state, box))
            return
        try:
            metafile = DualMetafile(
                record, image, player.state, player.graphics, player.limits, as_windows=self.as_windows
            )
            self.writer.gdi(*self.fallback.draw_metafile(metafile))
        except UnsupportedOperation as error:
            if self.as_windows:
                raise
            raise _NeedsPixels(image.data) from error
        if not metafile.shown:
            return
        matrix = astuple(metafile.matrix)
        if getattr(record, "effect", False):
            matrix = tuple(value + 0.0 for value in matrix)  # GDI+ comes to this one without a negative zero.
        self.writer.add(
            fixed.MultiplyWorldTransform(matrix=matrix, append=False),
            fixed.SetWorldTransform(matrix=astuple(player.state.coordinates.world)),
        )

    def _record_clip(self) -> None:
        """Clip to a path, and undo that, which has no effect on what follows."""
        if self.fallback.clipped is None or not self.as_windows:
            return
        path, region = (written(value, self.header.version, as_windows=True) for value in self.fallback.clipped)
        self.fallback.clipped = None
        slot, objects = self.places.add(path, owner="clip path")
        self.writer.add(*objects, fixed.SetClipPath(path=slot, combine=CombineMode.INTERSECT))
        slot, objects = self.places.add(region, once=True)
        self.writer.add(*objects, fixed.SetClipRegion(region=slot, combine=CombineMode.REPLACE))

    def _file(self, rest: tuple) -> Metafile:
        drawn, source = self.recorder.bounds, self.source.header
        old = source.bounds
        if drawn is None or (old[0] <= old[2] and old[1] <= old[3]):
            drawn = old if drawn is None else (*map(min, old[:2], drawn[:2]), *map(max, old[2:], drawn[2:]))
        made = self.writer.metafile(bounds=drawn, frame=source.frame)
        first = Comment(Payload((replace(self.header, dual=True),)).to_bytes())
        end = replace(made.records[-1], entries=self.recorder.palette_colors)
        added = sum(len(record.to_bytes()) for record in (*rest, end)) - len(made.records[-1].to_bytes())
        header = replace(
            source,
            bounds=drawn,
            size=made.header.size - made.header.record_size + source.record_size + added,
            record_count=made.header.record_count + len(rest),
            handle_count=made.header.handle_count,
            palette_count=len(end.entries),
        )
        return replace(made, header=header, records=(first, *made.records[1:-1], *rest, end), byte_count=header.size)


def dual(
    metafile: Metafile,
    *,
    fonts: FontCollection | None = None,
    limits: Limits | None = None,
    as_windows: bool = False,
) -> Metafile:
    """The file with GDI records beside its EMF+ ones, which must be all that it has.

    The GDI records show what the EMF+ ones do. With ``as_windows`` they are
    those that GDI+ makes, which lose some of it: a ``Clear`` is one pixel, for
    example. Text is laid out with ``fonts``, by default those of the system.

    Raises ``UnsupportedOperation`` for a drawing whose GDI records are not known.
    """
    flat = frozenset()
    while True:
        try:
            return _Conversion(metafile, fonts, limits, as_windows, flat).run()
        except _NeedsPixels as needs:
            # Each time everything starts again, which is too much for many.
            flat = flat | {needs.data} if len(flat) < MOST_STARTS else None
