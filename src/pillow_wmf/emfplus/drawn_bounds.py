"""The bounds that GDI+ gives a drawing record in the header of a metafile.

They are the bounds by which it decides whether to draw at all, in whole
pixels, whatever the clip is.
"""

from ..numeric import float32
from . import drawing
from .aliased import SHAPES, Stage, forward, rectangles_box, stroke_box, stroked_rectangles_box
from .areas import Area, Box
from .clipping import region_area
from .constants import RegionNodeType
from .coordinates import Coordinates
from .driver_strings import driver_string_box, realized_positions
from .image_geometry import Extent, bounding_box, onto
from .objects import Font, StringFormat
from .outline import bounds, path_outline, transformed_box
from .paths import Path
from .pens import Pen
from .penstyle import PenStyle
from .records import Record
from .regions import Region
from .single import RectF, add, pixel_edge
from .state import State
from .text_engine import TextEngine


def shape_bounds(
    record: Record, named: Path | Region | Pen | None, pen: Pen | None, where: Coordinates
) -> RectF | None:
    """Of a record that ``aliased`` draws, with the path that it names and its pen if it has one."""
    matrix, device = where.matrix, where.device
    if isinstance(record, drawing.FillRects):
        rects = forward(record.rects)
        return rectangles_box(rects, matrix) if rects else None
    if isinstance(record, drawing.DrawRects):
        return stroked_rectangles_box(record.rects, PenStyle.of(pen), matrix, max(device.dpi_x, device.dpi_y))
    figures = SHAPES[type(record)].figures(record if named is None else named)
    if pen is None:
        return bounds(figures.points, matrix)
    return stroke_box(figures, PenStyle.of(pen), matrix, device.dpi_x)


def region_bounds(region: Region, where: Coordinates, frame: Box) -> Box:
    """Of a filled region, which is the only drawing that ends at the frame."""
    root = region.nodes[0]
    if root.type == RegionNodeType.RECT:
        x, y, width, height = root.value
        return whole(transformed_box(x, y, add(x, width), add(y, height), where.matrix))
    if root.type == RegionNodeType.PATH:
        return whole(bounds(path_outline(root.value).points, where.matrix))
    return (region_area(region, where.matrix, frame) & Area(frame)).box


def image_bounds(record: drawing.DrawImage | drawing.DrawImagePoints, where: Coordinates) -> RectF:
    source = Extent(*map(float32, record.source))
    if isinstance(record, drawing.DrawImage):
        x, y, width, height = record.rect
        return transformed_box(x, y, add(x, width), add(y, height), where.matrix)
    return bounding_box(onto(source, record.points.coordinates) @ where.matrix, source)


def _text_stage(where: Coordinates) -> tuple[Stage, float]:
    device = where.device
    stage = Stage(where.matrix, Area((0, 0, 0, 0)), None, device.dpi_x, dpi_y=device.dpi_y)
    return stage, device.page(where.unit, where.scale)[0]


def advanced_positions(engine: TextEngine, record: drawing.DrawDriverString, font: Font, state: State):
    """The positions in world units that the font's advances give the glyphs. ``None`` if it draws nothing."""
    stage, page = _text_stage(state.coordinates)
    return realized_positions(engine, record, font, stage, state.text, page=page)


def text_bounds(
    engine: TextEngine,
    record: drawing.DrawString | drawing.DrawDriverString,
    font: Font,
    format: StringFormat | None,
    state: State,
) -> RectF | None:
    """What GDI+ measures of a text, whatever is seen of it. ``None`` if it draws nothing."""
    where = state.coordinates
    stage, page = _text_stage(where)
    if isinstance(record, drawing.DrawDriverString):
        return driver_string_box(engine, record, font, stage, state.text, page=page)
    from .strings import string_box  # As in the player: most files have none to lay out.

    box = string_box(engine, record, format, font, stage, state.text, page=page)
    if box is None:
        return None
    x, y, width, height = box
    return transformed_box(x, y, add(x, width), add(y, height), where.matrix)


def whole(box: RectF) -> Box:
    """The pixels of a box. The right and bottom ones are not in it."""
    x, y, width, height = box
    return pixel_edge(x), pixel_edge(y), pixel_edge(add(x, width)), pixel_edge(add(y, height))
