"""The GDI records of filled shapes in dual files."""

from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from functools import partial
from itertools import groupby
from operator import or_

from ..emf.recorder import NULL_PEN
from ..gdi import Handle, UnsupportedOperation
from ..objects import BitmapData, RegionGeometry
from . import aliased, fixed
from .antialias import grid_of
from .areas import UNLIMITED, Area, Box
from .brushes import Brush, HatchBrush, PathGradientBrush, SolidBrush, TextureBrush
from .clipping import Clipping, UnknownNode, region_area
from .constants import CompositingMode
from .dual_bitmaps import DITHER, opaque
from .dual_canvas import (
    HALFTONE,
    HATCH,
    MASKED_BRUSH,
    OPAQUE,
    WHITE_BRUSH,
    Canvas,
    Copied,
    Paint,
    halftone_bits,
    pattern_level,
)
from .dual_leftovers import WHITE
from .dual_lines import Lines, area_figures, cut_boxes, finest_scale
from .gradients import LinearGradient
from .hatches import PATTERNS
from .inks import PatternInk
from .outline import Outline, bounds
from .pixels import unpremultiplied
from .regions import Region
from .single import IDENTITY, Matrix, RectF, floor_int, pixel_edge, pixels_around, sixteenth, sub
from .state import State
from .table import ObjectTable

XOR_BRUSH = 0x5A0049
MASK_PEN, COPY_PEN, MERGE_PEN = 9, 13, 15
STRIPS = 64  # A small gradient along an axis has up to so many, to be smooth when the picture is enlarged.


def ceiling_int(value: float) -> int:
    return -floor_int(-value)


def _pixels_within(box: RectF, *, mirrored: bool = False) -> Box:
    """The pixels of an upright rectangle: from a corner that is rounded towards zero, as many as its size takes."""
    x, y, width, height = box
    parts = (pixel_edge(x * 16), pixel_edge(y * 16)) if mirrored else (sixteenth(x), sixteenth(y))
    left, top = (int(part / 16) for part in parts)
    return left, top, left + ceiling_int(width), top + ceiling_int(height)


class Fills(Canvas):
    """Fills shapes with the brushes that GDI has, or with the pixels of those that it lacks."""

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
        shape: Callable[[int], list[Lines]],
        parts: int = 1,
    ) -> None:
        """Fill within a box the lines that ``shape`` returns for a scale, those with many figures in ``parts``."""
        if not pattern_level(color) or not state.clip.area.overlaps(box):
            return
        scale = finest_scale(box)
        shapes = shape(scale)

        def draw():
            for lines in shapes:
                self._filled(lines, parts)

        def draw_one(lines):
            with self._scaled(scale):
                self._filled(lines, parts)

        if self.as_windows or pattern_level(color) == OPAQUE:
            whole = Lines(tuple(point for lines in shapes for point in lines.points), shapes[0].outline)
            self._fill_inside(color, state, box, scale, whole.pixels(scale), draw)
            return
        with self._clip(state, box):
            for lines in shapes:
                shown, clip = partial(draw_one, lines), partial(self._clip_lines, lines, scale)
                self._blend(color, [lines.pixels(scale)], shown, clip)

    def _fill_inside(
        self,
        color: Paint,
        state: State,
        box: Box,
        scale: int,
        inner: Box,
        draw: Callable[[], None],
        white: int | None = WHITE,
    ) -> None:
        """Fill within a box what is drawn in a scale, in the ``inner`` box if its colour is transparent.

        The colour ``white`` needs no brush of its own.
        """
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
        if strips and opaque(rows):
            self._paint_strips(source, replace(state, clip=Clipping.within(UNLIMITED)), box, copied)
        elif strips:
            start, end = (left, box[2]) if source.across else (top, box[3])
            pixels = tuple(source.strips(start, end, self._strip_scale(source, box)))
            rows = [pixels] if source.across else [(pixel,) for pixel in pixels]
            self._blend_pixels(rows, (left, top, box[2] - left, box[3] - top))
        elif not self.as_windows:
            for x, y, right, bottom in [box] if parts is None else parts:
                self._draw_pixels([row[x - left : right - left] for row in rows[y - top : bottom - top]], x, y)
        elif isinstance(source, LinearGradient) or any(pixel >> 24 for row in rows for pixel in row):
            self._stretch_pixels(rows, (left, top, len(rows[0]), len(rows)))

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
                return [Lines.of(outline, matrix, scale) for outline in outlines]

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
            if box[0] == box[2] or box[1] == box[3]:  # Too thin for a single pixel.
                return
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
        if not pattern_level(color) or not state.clip.area.overlaps(box):
            return
        if self.as_windows and pattern_level(color) != OPAQUE:
            self._fill_masked_rectangles(color, state, box, scale, places)
            return

        def draw():
            with self._without_pen():
                for left, top, right, bottom in places:
                    self.gdi.polygon(((left, top), (left, bottom), (right, bottom), (right, top), (left, top)))

        if pattern_level(color) == OPAQUE:
            self._fill_inside(color, state, box, scale, box, draw, white)
            return
        with self._clip(state, box), self._scaled(scale):
            self._blend(color, places, draw)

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
            elif not self.as_windows:

                def draw():
                    with self._without_pen():
                        self._polygons(figures)

                def clip():
                    with self._clip_path(False):
                        self._polygons(figures)

                figures = area_figures(area)
                self._blend(color, [area.box], draw, clip)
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
