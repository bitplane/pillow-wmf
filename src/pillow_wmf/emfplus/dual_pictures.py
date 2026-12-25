"""The GDI records of bitmaps in dual files."""

from collections.abc import Callable, Iterable
from dataclasses import replace
from struct import unpack

from ..budget import charge_bitmap_work
from ..constants import COLORONCOLOR
from ..constants import HALFTONE as HALFTONE_MODE
from ..emf.recorder import Recorder
from . import drawing
from .areas import Area, Box
from .constants import CombineMode, UnitType, WrapMode
from .coordinates import SHIFTED
from .dual_bitmaps import as_bytes, exact_bitmap
from .dual_canvas import Canvas
from .dual_compact import multiplied_image
from .dual_images import (
    cut_axis,
    dither_start,
    enlarged_visibly,
    image_cells,
    parallelogram,
    same_size,
    shape_region,
    turned_rows,
)
from .dual_metafiles import DrawnBitmap, mirrored_pixels
from .dual_refusals import NoRecords
from .effects import Effect
from .image_effects import apply as apply_effect
from .image_files import load_image
from .image_geometry import Extent, bounding_box, source_to_world
from .image_records import destination
from .images import Bitmap
from .object_table import short_or_float
from .objects import ImageAttributes
from .outline import bounds
from .pixels import PixelSource
from .png_files import write_png
from .records import Record
from .red_eye import Memory
from .row_sums import within_alpha
from .single import IDENTITY, Matrix, PointF, add, pixel_edge, pixels_around, rounded, sub
from .state import State
from .table import ObjectTable


def _reaches_beyond(image: PixelSource, area: Extent) -> bool:
    """Whether the source of an image has pixels beside it, which are what its attributes say."""
    (left, right), (top, bottom) = (
        sorted((rounded(start), rounded(start + size))) for start, size in ((area.x, area.width), (area.y, area.height))
    )
    return left < 0 or top < 0 or right > image.width or bottom > image.height


def _within(place: float, start: int, offset: float) -> float:
    """Where a source rectangle begins in the part of an image from ``start``, with the sign that GDI+ gives a zero."""
    return sub(sub(place, start), offset) or (-0.0 if start else 0.0)


def _corners(first: PointF, second: PointF, third: PointF) -> tuple[PointF, ...]:
    """With the last one, whose rounding is not that of ``parallelogram``."""
    return first, second, third, tuple(sub(add(b, c), a) for a, b, c in zip(first, second, third, strict=True))


def _edges(corners: Iterable[PointF]) -> Box:
    across, down = zip(*corners, strict=True)
    return pixel_edge(min(across)), pixel_edge(min(down)), pixel_edge(max(across)), pixel_edge(max(down))


class Pictures(Canvas):
    """Draws bitmaps upright as they are, and turned ones by their pixels."""

    def __init__(
        self,
        recorder: Recorder,
        surface: Box,
        load: Callable[[Bitmap], PixelSource | None] = load_image,
        as_windows: bool = False,
    ):
        super().__init__(recorder, surface, load, as_windows)
        self._recorded = load
        self.red_eyes = Memory()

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
            raise NoRecords("red eyes corrected by what is in memory")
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
        rows = self._shown_rows(rows, state, box)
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
        visible = state.clip.area & (
            Area(self.surface) & Area(pixels_around(bounds(matrix.transform(area.corners), IDENTITY)))
        )
        if visible.empty:
            return False
        cells = image_cells(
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
            rows = cells.copied_rows(copied)
        else:
            rows = cells.straight_rows()
        if not any(pixel >> 26 for row in rows for pixel in row):  # GDI+ takes less for nothing.
            return False
        left, top, right, bottom = visible.box
        with self._clip(state, visible.box):
            if not copied and within_alpha(data := as_bytes(cells.rows)) != data:
                size = right - left, bottom - top
                self._mix(size, (left, top, *size), exact_bitmap(multiplied_image(cells.rows)), None)
            else:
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
        rows = self._shown_rows(rows, state, box)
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
