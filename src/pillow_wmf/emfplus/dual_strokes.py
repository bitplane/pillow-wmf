"""The GDI records of lines in dual files."""

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import replace
from itertools import pairwise
from math import hypot

from ..clip import outline_region
from ..constants import HALFTONE as HALFTONE_MODE
from ..constants import WINDING
from ..emf.recorder import NULL_BRUSH
from . import aliased
from .areas import UNLIMITED, Area, Box
from .brushes import HatchBrush
from .constants import PER_INCH, LineCap, LineJoin
from .coordinates import Device
from .dashes import dashed
from .dual_bitmaps import color_bitmap, multiplied, on_paper, opaque, over_paper
from .dual_canvas import OPAQUE, SRCINVERT, Paint, gdi_color, pattern_level
from .dual_fills import COPY_PEN, MASK_PEN, MERGE_PEN, XOR_BRUSH, Fills
from .dual_lines import SCALE, Lines, area_figures, finest_scale, shut_figure
from .dual_refusals import NoRecords
from .inks import PatternInk, SolidInk
from .outline import DASH, KIND, Outline, bounds, polyline
from .penstyle import HAIRLINE, PenStyle
from .scan import flattened, polygons
from .single import IDENTITY, Matrix, device_length, pixels_around, rounded
from .state import State
from .widening import LEAST_WIDTH

GEOMETRIC_PEN = 0x10000
MOST_ROWS = 2000  # Enough to see what a line leaves open.
PEN_CAPS = {LineCap.SQUARE: 0x100, LineCap.ROUND: 0}  # The others are flat.
PEN_JOINS = {LineJoin.MITER: 0x2000, LineJoin.BEVEL: 0x1000, LineJoin.ROUND: 0, LineJoin.MITER_CLIPPED: 0x2000}
THIN_PEN = 0x10200


def _merged(rows: Iterable[tuple[int, int, int]]) -> list[tuple[int, int, int]]:
    """Join sorted parts of rows that touch, as where a line crosses itself."""
    spans: list[tuple[int, int, int]] = []
    for y, start, end in rows:
        if spans and spans[-1][0] == y and start <= spans[-1][2]:
            _, start, last = spans.pop()
            end = max(end, last)
        spans.append((y, start, end))
    return spans


def _across(matrix: Matrix) -> float:
    """The width that a pen of one unit has for GDI+, however the matrix distorts it."""
    return hypot(matrix.m11, matrix.m12)


def _axes(matrix: Matrix) -> tuple[float, float]:
    """The semi-axes of the ellipse that a unit circle becomes, however small, the major one first."""
    total = hypot(matrix.m11 + matrix.m22, matrix.m12 - matrix.m21)
    skew = hypot(matrix.m11 - matrix.m22, matrix.m12 + matrix.m21)
    return (total + skew) / 2, abs(total - skew) / 2


def _steps(outline: Outline, matrix: Matrix) -> Iterator[list[tuple]]:
    """Each line of every figure, as its start, its end and its length in pixels. A closed one has its first line twice."""
    lines = flattened(outline, matrix)
    for part in lines.figures():
        points = list(lines.figure(part).points)
        if part.closed:
            points.append(points[0])
        steps = [(start, end, hypot(end[0] - start[0], end[1] - start[1])) for start, end in pairwise(points)]
        steps = [step for step in steps if step[2]]
        yield steps + steps[:1] if part.closed else steps


def _folded(steps: Sequence[tuple], half: float) -> bool:
    """Tell if the inner side of a line runs back somewhere over more than half a pixel."""
    back = 0.0  # Below 0 where the line turns to the other side.
    for ((a, b), (c, d), first), ((e, f), (g, h), second) in pairwise(steps):
        turn = ((c - a) * (h - f) - (d - b) * (g - e)) / first / second
        excess = half * abs(turn) - max(first, second)
        if excess <= 0:
            back = 0.0
            continue
        total = excess + (abs(back) if back * turn > 0 else 0.0)
        if total > 0.5:
            return True
        back = total if turn > 0 else -total
    return False


def _leaves_open(outline: Outline, style: PenStyle, matrix: Matrix, device: Device) -> bool:
    """Tell if GDI+ leaves a part of a wide line open, as it can where the pen is wider than the figure.

    GDI leads the inner side of a line through every corner, and so fills all of it.
    """
    half = style.width * _axes(matrix)[0] / 2
    if half < 1:
        return False
    figures = [steps for steps in _steps(outline, matrix) if _folded(steps, half)]
    if not figures:
        return False
    x, y, width, height = bounds(outline.points, matrix)
    scale = min(1.0, MOST_ROWS / (max(width, height) + 2 * half))
    place = Matrix(scale, 0.0, 0.0, scale, -x * scale, -y * scale)
    strips = []
    for (a, b), (c, d), length in (step for steps in figures for step in steps):
        across, down = (b - d) / length * half, (c - a) / length * half
        strip = (a + across, b + down), (c + across, d + down), (c - across, d - down), (a - across, b - down)
        strips.append([(round(16 * scale * (u - x)), round(16 * scale * (v - y))) for u, v in strip])
    area = (
        aliased.stroke_area(
            outline, style, aliased.Stage(matrix, UNLIMITED, SolidInk(0), device.dpi_x, dpi_y=device.dpi_y)
        )
        or ()
    )
    covered = outline_region((points for piece in area for points, _ in polygons(piece, place)), WINDING)
    left = outline_region(strips, WINDING)
    if covered is None or left is None:
        return False
    left = left.whole().difference(covered.whole())
    for aside in (1, 0), (0, 1):  # Edges differ by a pixel.
        left = left.intersection(left.offset(*aside))
    return bool(left.bands)


class Strokes(Fills):
    """Draws lines with the pens that GDI has, or fills the areas of those that it lacks."""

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
            like = like and (hairline or not _leaves_open(outline, style, matrix, coordinates.device))
            alike = opaque_ink and like and not lines.dots
        if not alike:
            if not self.as_windows and (hairline or self._thin(style, matrix, state)):
                self._stroke_pixels(outline, style, ink, matrix, state)  # GDI leaves gaps in such a thin area.
                return
            if self._stroke_area(outline, style, ink, matrix, state, box, end):
                return
            if not hairline:
                return  # GDI+ draws nothing for the EMF+ record either.
            # Without an area, GDI+ turns to a pen of GDI, which has no dashes and is opaque.
            if style.world or not isinstance(ink, int):
                raise NoRecords("a thin line that covers no area")
        size = rounded(self._pixels(style, matrix, state) * scale)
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
        if not hairline and (style.inset or style.compound or style.anchored or not self._thin(style, matrix, state)):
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
        size = rounded(self._pixels(style, matrix, state) * scale)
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
                else:  # This is right on white, also where a reader has no such modes, and not far from it on others.
                    draw(gdi_color(multiplied(ink)), MERGE_PEN)
                    draw(gdi_color(on_paper(ink)), MASK_PEN)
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
                raise NoRecords("an inset pen with several lines")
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
                return [Lines.of(whole, IDENTITY, scale)]

            self._fill(color, state, box, masked, 1 if style.inset else 8)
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

    def _widths(self, style: PenStyle, matrix: Matrix, state: State) -> tuple[float, float]:
        """How wide a line is in pixels where it is widest and where it is narrowest, before GDI+ widens it to one."""
        major, minor = _axes(style.transform @ matrix) if style.world else (1.0, 1.0)
        width = self._width(style, state)
        return major * width, minor * width

    def _thin(self, style: PenStyle, matrix: Matrix, state: State) -> bool:
        """Whether a line is about a pixel wide in every direction, as all of it is if it is narrower in one."""
        if style.unit in PER_INCH:
            return False  # GDI+ widens such a line to nothing.
        major, minor = self._widths(style, matrix, state)
        return minor < LEAST_WIDTH or major < 2

    def _pixels(self, style: PenStyle, matrix: Matrix, state: State) -> float:
        """The width in pixels of a pen of GDI, which has the same in every direction."""
        if self.as_windows:
            return self._width(style, state) * (_across(matrix) if style.world else 1.0)
        major, minor = self._widths(style, matrix, state)
        width = (major + minor) / 2
        if not style.world and width <= HAIRLINE:
            return min(width, 1.0)  # It has that many pixels in a picture of any size.
        return min(width, 1.0) if minor < LEAST_WIDTH else width  # Up to a pixel, wider only in a larger picture.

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
