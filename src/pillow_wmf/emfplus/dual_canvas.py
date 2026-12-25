"""The device context that the GDI records of a dual file draw on, and what all of its drawings use."""

from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import replace
from functools import partial
from itertools import groupby
from struct import unpack

from ..budget import charge_canvas
from ..constants import ALTERNATE, GM_ADVANCED, R2_COPYPEN, R2_NOP, SRCCOPY, WINDING
from ..constants import HALFTONE as HALFTONE_MODE
from ..emf import RecordType as EmfRecordType
from ..emf.objects import region_rectangles
from ..emf.recorder import BLACK_PEN, NULL_PEN, Recorder
from ..emf.records import Record as EmfRecord
from ..emf.records import record_type as emf_record_type
from ..gdi import Handle, UnsupportedOperation
from ..objects import BitmapData, RegionGeometry
from ..saving import AC_SRC_OVER_ALPHA
from ..world import MWT_LEFTMULTIPLY
from .areas import REACH, Area, Box
from .brushes import HatchBrush
from .clipping import Figures, Shape, Tree
from .constants import RegionNodeType
from .dual_bitmaps import (
    DITHER,
    Rows,
    alpha_image,
    color_bitmap,
    exact_bitmap,
    halftone_bitmap,
    masked_bitmaps,
    multiplied,
    on_paper,
    on_screen,
    opaque,
    rgb_image,
)
from .dual_compact import blended, half_transparent, pixel_parts
from .dual_leftovers import KEEP_DESTINATION, WHITE, Leftovers
from .dual_lines import Lines, area_figures, endless, finest_scale, shut_figure
from .dual_metafiles import Drawings
from .dual_refusals import NoRecords
from .gradients import LinearGradient
from .image_files import load_image
from .images import Bitmap
from .inks import NOTHING as NO_PIXELS
from .inks import PatternInk
from .outline import BEZIER, KIND, bounds, path_outline
from .paths import Path
from .pixels import PixelSource
from .regions import Region, RegionNode
from .single import IDENTITY, pixels_around
from .state import State

WHITE_BRUSH = 0
UNPAINTED = 0x220326  # DSna, black where a mask is white.
MASKED_BRUSH = 0xA000C9  # The brush where the picture is set, nothing elsewhere.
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
OPAQUE = 64
PAPER = 0xFFFFFFFF
SRCPAINT, SRCAND, SRCINVERT = 0x00EE0086, 0x008800C6, 0x00660046
MASK_BEGINS, MASK_ENDS = b"TNPP\x06\1\0\0", b"TNPP\7\1\0\0"

type Paint = int | HatchBrush | PatternInk
type Copied = Callable[[int], int]


def gdi_color(argb: int) -> int:
    """What GDI takes for a colour, which has no alpha there."""
    return argb >> 16 & 255 | argb & 0xFF00 | (argb & 255) << 16


def pattern_level(color: Paint) -> int:
    """How many of the 64 pixels of the pattern a colour paints. Other brushes don't use the pattern."""
    if not isinstance(color, int):
        return OPAQUE
    return (color >> 24) + 2 >> 2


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


class Canvas:
    """A ``Recorder`` with its state, clip and brushes, on which figures and pixels are drawn as GDI+ does."""

    def __init__(
        self,
        recorder: Recorder,
        surface: Box,
        load: Callable[[Bitmap], PixelSource | None] = load_image,
        as_windows: bool = False,
    ):
        self.gdi, self.as_windows = recorder, as_windows
        self.surface = surface
        self._load = load
        self.started = False
        self.within: Drawings | None = None  # The metafile whose drawings are recorded.
        self.saves = 0  # What restores the device context: more than one, if a metafile saves it again.
        # The path to which the last drawing was clipped, if GDI+ records that, and the clip before.
        self.clipped: tuple[Path, Region] | None = None
        self._brush: tuple[int, Handle] | None = None
        self._made = False
        self._pattern: tuple[int, Handle] | None = None
        self._patterns, self._moving = 0, True
        self._stock: dict[int, Handle] = {}
        # Around the texts, whose letters can go beyond the bounds that are recorded for them.
        self._texts: Box | None = None
        # What a drawing selects again when it is done. A program that has had the device context can change them.
        self.pen, self.brush = self.stock(BLACK_PEN), self.stock(WHITE_BRUSH)
        self.left = Leftovers()

    @contextmanager
    def attempt(self) -> Iterator[None]:
        """Go back to what is selected and saved here now if a drawing within is refused."""
        before = {name: value.copy() if isinstance(value, dict | list) else value for name, value in vars(self).items()}
        try:
            with self.gdi.attempt():
                yield
        except UnsupportedOperation:
            vars(self).update(before)
            raise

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
        self.gdi.pat_blt(*box, KEEP_DESTINATION)
        return tuple(self.gdi.records[before:]) + self.lend()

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

    # The device context

    def _start(self) -> None:
        if not self.started:
            self.gdi.save_dc()
            self.gdi.set_icm_mode(1)
            undone = self.left.undone(self.as_windows, within=self.within is not None)
            if self.as_windows:
                for record in undone:
                    follow(self.gdi, record)
            self.gdi.records += undone
            if self.within and not self.as_windows:
                self.within.gdi.undo()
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
        try:
            yield
        finally:
            self.gdi.restore_dc(-1)

    @contextmanager
    def _saved(self, state: State, box: Box) -> Iterator[None]:
        """Save the device context for one more clip in a box, unless ``_clip`` has done so."""
        if whole := state.clip.area.encloses(box):
            self.gdi.save_dc()
        try:
            yield
        finally:
            if whole:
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
            points = shape.points()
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
        try:
            yield
        finally:
            self.gdi.modify_world_transform(scale, 0, 0, scale, 0, 0, MWT_LEFTMULTIPLY)
            self.gdi.set_graphics_mode(mode)

    def stock(self, index: int) -> Handle:
        if index not in self._stock:
            self._stock[index] = self.gdi.get_stock_object(index)
        return self._stock[index]

    @contextmanager
    def _without_pen(self) -> Iterator[None]:
        self.gdi.select_object(self.stock(NULL_PEN))
        try:
            yield
        finally:
            self.gdi.select_object(self.pen)

    @contextmanager
    def _fill_mode(self, winding: bool) -> Iterator[None]:
        self.gdi.set_polygon_fill_mode(WINDING if winding else ALTERNATE)
        try:
            yield
        finally:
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

    def _solid_or_white(self, colour: int, white: int | None = WHITE) -> Handle:
        """The brush of a colour, for which ``white`` has that of the system until GDI+ makes the first one."""
        return self.stock(WHITE_BRUSH) if colour == white and not self._made else self._solid(colour)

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

    # Mixing with what is below

    def _blend(
        self,
        color: int,
        places: Iterable[Box],
        draw: Callable[[], None],
        clip: Callable[[], None] | None = None,
    ) -> None:
        """Mix a colour with what is below in some boxes, or in the part of them that a ``clip`` leaves.

        Readers without AlphaBlend may show what ``draw`` does, as on white paper. GDI draws nothing in this mode.
        """
        self.gdi.select_object(self._solid(self._prepare(on_paper(color))))
        self.gdi.set_rop2(R2_NOP)  # After the brush, as LibreOffice shows one that is selected later.
        draw()
        self.gdi.set_rop2(R2_COPYPEN)
        self.gdi.select_object(self.brush)
        if clip is not None:
            self.gdi.save_dc()
            clip()
        for left, top, right, bottom in places:
            if left < right and top < bottom:
                place = left, top, right - left, bottom - top
                self._mix((1, 1), place, exact_bitmap(rgb_image([(color,)])), color >> 24)
        if clip is not None:
            self.gdi.restore_dc(-1)

    def _mix(self, size: tuple[int, int], place: Box, colors: BitmapData, alpha: int | None) -> None:
        """Mix pixels with what is below, by the alpha of all or else of each."""
        blend = AC_SRC_OVER_ALPHA if alpha is None else alpha << 16
        self.gdi.alpha_blend(*place, 0, 0, *size, blend=blend, source=colors)

    def _blend_pixels(self, rows: Rows, place: Box, *, image: bool = False) -> None:
        """Mix pixels with what is below in a place, x, y, width and height, that may be mirrored."""
        x, y, width, height = place
        if width < 0:  # AlphaBlend mirrors nothing.
            x, width, rows = x + width, -width, [row[::-1] for row in rows]
        if height < 0:
            y, height, rows = y + height, -height, rows[::-1]
        size, colors, alpha = blended(rows, (width, height), image=image)
        self._mix(size, (x, y, width, height), colors, alpha)

    # Pixels

    def _shown_rows(self, rows: Rows, state: State, box: Box) -> Rows:
        """The pixels of an image as they are drawn, which a window has without their opacity if they are copied."""
        if copied := self._copied(state, box):
            return [tuple(copied(multiplied(pixel)) for pixel in row) for row in rows]
        return rows

    @staticmethod
    def _prepared(ink: PatternInk, box: Box) -> bool:
        """Find what a brush paints in a box. False if that is nothing."""
        left, top, right, bottom = box
        charge_canvas((right - left) * (bottom - top))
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
            if part.blended:
                self._mix(part.size, box, part.colors, part.alpha)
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
        if not self.as_windows and half_transparent(alpha_image(rows)):
            self._blend_pixels(rows, place, image=image)
            return
        self.gdi.set_stretch_mode(HALFTONE_MODE)
        if self.as_windows:  # GDI+ sets it twice.
            self.gdi.set_stretch_mode(HALFTONE_MODE)
        alphas = {pixel >> 24 for row in rows for pixel in row} if image else ()
        if alphas and min(alphas) >= 252 or opaque(rows):  # GDI+ takes a little less for all.
            self.gdi.stretch_dib(*place, 0, 0, *size, SRCCOPY, 0, color_bitmap(rows, image=image))
            return
        if alphas and max(alphas) - min(alphas) < 4:
            self._stretch_evenly(size, place, pattern_level(max(alphas) << 24), color_bitmap(rows, image=True))
            return
        if start is None and self.as_windows:
            raise NoRecords("the dither of a cut image that GDI+ mirrors or turns")
        self._stretch_masked(*masked_bitmaps(rows, image=image, start=start or (0, 0)), place, size)

    def _stretch_masked(self, mask: BitmapData, colors: BitmapData, place: Box, size: tuple[int, int]) -> None:
        self.gdi.gdi_comment(MASK_BEGINS)
        self.gdi.stretch_dib(*place, 0, 0, *size, SRCPAINT, 0, mask)
        self.gdi.stretch_dib(*place, 0, 0, *size, SRCAND, 0, colors)
        self.gdi.gdi_comment(MASK_ENDS)

    def _stretch_evenly(self, size: tuple[int, int], place: Box, level: int, colors: BitmapData) -> None:
        """Pixels that are all as transparent go over the place with XOR twice, and a pattern keeps some in between."""
        count, self._patterns = self._patterns, self._patterns + 1  # It moves from one drawing to the next.
        rows = (DITHER[(y + 1 + (count >> 3)) % 8] for y in range(8))
        self.gdi.gdi_comment(MASK_BEGINS)
        self.gdi.stretch_dib(*place, 0, 0, *size, SRCINVERT, 0, colors)
        pattern = self.gdi.create_dib_pattern_brush(5, 0, halftone_bitmap(rows, level, count))
        self.gdi.select_object(pattern)
        self.gdi.pat_blt(*place, MASKED_BRUSH)
        self.gdi.select_object(self.brush)
        self.gdi.delete_object(pattern)
        self.gdi.stretch_dib(*place, 0, 0, *size, SRCINVERT, 0, colors)
        self.gdi.gdi_comment(MASK_ENDS)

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
