"""EMF+ fixtures for records that no drawing program writes: private comments, multi-format and terminal-server records.

Each colour stands for one question, so that a picture answers all of them.
"""

from math import cos, pi, sin

from emfplus_fixtures import COLORREF_BLUE, picture
from emfplus_image_fixtures import argb, packed
from emfplus_shape_fixtures import BEZIER, BLACK, BLUE, CLOSE, GREEN, HALF_BLUE, HALF_RED, LINE, RED, START, Sheet, star
from test_font import FAMILY

from pillow_wmf.emf import fixed as gdi
from pillow_wmf.emfplus import Points
from pillow_wmf.emfplus.brushes import HatchBrush, SolidBrush
from pillow_wmf.emfplus.constants import (
    CombineMode,
    CompositingMode,
    CompositingQuality,
    DriverStringOption,
    HatchStyle,
    InterpolationMode,
    PixelFormat,
    PixelOffsetMode,
    RecordType,
    SmoothingMode,
    TextRenderingHint,
    UnitType,
)
from pillow_wmf.emfplus.drawing import (
    DrawDriverString,
    DrawImage,
    DrawImagePoints,
    DrawLines,
    FillEllipse,
    FillPolygon,
    FillRects,
)
from pillow_wmf.emfplus.encodings import ClipRects, PathTypes, PointEncoding, pack_delta
from pillow_wmf.emfplus.fixed import (
    DrawPath,
    FillPath,
    MultiFormatEnd,
    MultiFormatSection,
    ResetClip,
    ResetWorldTransform,
    Restore,
    Save,
    SetAntiAliasMode,
    SetClipRect,
    SetCompositingMode,
    SetCompositingQuality,
    SetInterpolationMode,
    SetPixelOffsetMode,
    SetRenderingOrigin,
    SetTextRenderingHint,
    TranslateWorldTransform,
)
from pillow_wmf.emfplus.objects import Font
from pillow_wmf.emfplus.paths import Path
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.records import UnknownRecord
from pillow_wmf.emfplus.system import Comment, MultiFormatStart, Object, SetTSClip, SetTSGraphics


def fill(sheet, color, *rects):
    sheet.add(FillRects(color, rects, color_brush=True))


def comments(sheet):
    """Private data of several sizes, also with the bytes of a record, between shapes."""
    inner = FillRects(RED, ((4, 4, 120, 120),), color_brush=True).to_bytes()
    for index, data in enumerate((b"", b"a", b"four", inner, bytes(200))):
        fill(sheet, HALF_BLUE, (6 + 20 * index, 10 + 8 * index, 30, 40))
        sheet.add(Comment.create(data))
    fill(sheet, GREEN, (20, 100, 80, 12))


def formats(versions):
    def draw(sheet):
        """A section for each version, and records after them. Before them, those that begin no choice."""
        fill(sheet, BLACK, (4, 4, 50, 10))
        sheet.add(MultiFormatSection(), MultiFormatEnd(), UnknownRecord(RecordType.MULTIFORMATSTART, 0, bytes(4)))
        fill(sheet, GREEN, (60, 4, 50, 10))
        sheet.add(MultiFormatStart(versions))
        fill(sheet, HALF_RED, (4, 20, 110, 10))
        for index, color in enumerate((RED, GREEN, BLUE)[: len(versions)]):
            sheet.add(MultiFormatSection())
            fill(sheet, color, (4 + 36 * index, 40, 30, 20))
        sheet.add(MultiFormatEnd())
        fill(sheet, BLACK, (4, 70, 110, 10))
        # GDI+ lends its device context even so.
        sheet.get_dc(
            gdi.CreateBrushIndirect(1, 0, COLORREF_BLUE, 0), gdi.SelectObject(1), gdi.Rectangle(10, 90, 60, 120)
        )
        fill(sheet, GREEN, (70, 90, 50, 30))

    return draw


def terminal_clips(sheet):
    """Rectangles in pixels of the target, which limit the clips that follow, also beyond a reset."""
    boxes = (
        [(2, 2, 30, 20)],
        [(2, 2, 12, 12), (16, 2, 30, 12), (2, 16, 30, 24)],
        # Out of order, empty, of another height than the row, beside each other, and reversed.
        [
            (4, 4, 4, 9),
            (10, 4, 20, 14),
            (2, 4, 8, 14),
            (20, 4, 26, 30),
            (4, 12, 28, 20),
            (6, 18, 26, 26),
            (9, 30, 3, 34),
        ],
        [(-100000, -5, 100000, 22)],
    )
    for x, y, rects, compressed in sheet.cells(boxes, (False, True)):
        placed = [(u + int(x), v + int(y), p + int(x), q + int(y)) for u, v, p, q in rects]
        if compressed:
            placed = [tuple(max(-8000, min(value, 8000)) for value in rect) for rect in placed]
        make = ClipRects.relative if compressed else ClipRects.integers
        sheet.add(Save(1), SetTSClip(make(placed)))
        fill(sheet, HALF_RED, (x, y, 32, 40))
        sheet.add(ResetClip())
        fill(sheet, HALF_BLUE, (x + 1, y + 8, 30, 10))
        sheet.add(SetClipRect((x + 5, y, 20, 60), combine=CombineMode.REPLACE))
        fill(sheet, BLACK, (x, y + 10, 40, 3))
        sheet.add(Restore(1))
        fill(sheet, GREEN, (x + 2, y + 44, 28, 4))
    # One without rectangles, and one with too little data, leave nothing.
    for index, record in enumerate(
        (SetTSClip(ClipRects.integers(())), UnknownRecord(RecordType.SETTSCLIP, 2, bytes(16)))
    ):
        sheet.add(Save(2), record)
        fill(sheet, RED, (4 + 64 * index, 54, 50, 6))
        sheet.add(ResetClip())
        fill(sheet, RED, (4 + 64 * index, 118, 50, 6))
        sheet.add(Restore(2))


def terminal_graphics(sheet):
    """Modes and a matrix to pixels, until a record changes the coordinates."""
    angle = 0.4
    matrices = (1.0, 0.0, 0.0, 1.0), (cos(angle), sin(angle), -sin(angle), cos(angle)), (1.4, 0.0, 0.3, -0.8)
    modes = (
        (SmoothingMode.DEFAULT, PixelOffsetMode.DEFAULT),
        (SmoothingMode.ANTI_ALIAS_8X8, PixelOffsetMode.HALF),
    )
    for x, y, matrix, (smoothing, offset) in sheet.cells(matrices, modes):
        sheet.add(Save(1))
        palette = bytes(range(255, -1, -1)) if smoothing else None
        for moved, color in (14.5, HALF_RED), (24.5, HALF_BLUE):
            place = *matrix, x + 18.3, y + moved
            sheet.add(SetTSGraphics(smoothing, 0, 0, 0, (3, 5), 4, 2, offset, place, palette, 2 if palette else 0))
            polygon = Points.floats(star(0.2, 0.3, 12, points=5, skip=2))
            sheet.add(FillPolygon(color, polygon, color_brush=True, winding=True))
        # The mode there is already does not bring the world transform back, and another one does.
        sheet.add(SetPixelOffsetMode(mode=offset))
        fill(sheet, BLACK, (-9.4, 10.2, 8.1, 3.3))
        sheet.add(SetPixelOffsetMode(mode=PixelOffsetMode.HIGH_QUALITY))
        fill(sheet, GREEN, (x + 4.4, y + 48.2, 8.1, 3.3))
        sheet.add(SetTSGraphics(smoothing, 0, 0, 0, (0, 0), 0, 0, offset, (1, 0, 0, 1, x, y)))
        sheet.add(TranslateWorldTransform(x + 0.3, y + 0.4), SetPixelOffsetMode(mode=PixelOffsetMode.NONE))
        fill(sheet, RED, (18.3, 48.1, 8.2, 3.4))
        sheet.add(ResetWorldTransform(), Restore(1))
        fill(sheet, BLACK, (x + 30.3, y + 48.1, 8.2, 3.4))


def terminal_origins(sheet):
    """Where hatches begin: at the origin that the record sets, until another one or a restored state."""
    origins = (0, 0), (3, 5), (-2, 1), (-32768, 32767)
    for x, y, origin, (smoothing, offset) in sheet.cells(
        origins, ((SmoothingMode.DEFAULT, 0), (SmoothingMode.ANTI_ALIAS_8X4, PixelOffsetMode.HALF))
    ):
        brush = sheet.define(1, HatchBrush(HatchStyle.DIAGONAL_BRICK, BLACK, GREEN))
        sheet.add(SetRenderingOrigin(1, 2), Save(1))
        sheet.add(SetTSGraphics(smoothing, 0, 0, 0, origin, 4, 2, offset, (1, 0, 0, 1, x, y)))
        sheet.add(FillRects(brush, ((1, 2, 26, 16),)), SetRenderingOrigin(5, 7), FillRects(brush, ((1, 21, 26, 16),)))
        sheet.add(Restore(1), FillRects(brush, ((x + 1, y + 40, 26, 16),)))


def unknown_modes(sheet):
    """Numbers that are no mode, right after a mode that shows: from its own record, and from ``SetTSGraphics``."""
    small, large = sheet.define(41, argb(5, 4)), sheet.define(42, packed(440, 6, PixelFormat.INDEXED_4BPP))
    font, pen = sheet.define(43, Font(14.0, UnitType.WORLD, 0, FAMILY)), sheet.pen(1.0, BLACK)
    whole, turned = (0.0, 0.0, 5.0, 4.0), Points.floats([(14.2, 0.8), (22.3, 5.1), (11.4, 9.6)])
    enlarged = DrawImage(NO_ATTRIBUTES, UnitType.PIXEL, whole, (0.6, 0.7, 10.4, 14.2), image=small)
    images = [
        enlarged,
        DrawImagePoints(NO_ATTRIBUTES, UnitType.PIXEL, whole, turned, image=small),
        # So much smaller that it can be reduced first.
        DrawImage(NO_ATTRIBUTES, UnitType.PIXEL, (0.0, 0.0, 440.0, 6.0), (23.4, 1.2, 7.9, 13.5), image=large),
    ]
    blended = [
        FillRects(GREEN, ((2, 2, 14, 12),), compressed=True, color_brush=True),
        FillRects(HALF_RED, ((8, 5, 20, 6),), compressed=True, color_brush=True),
    ]
    edges = [
        FillEllipse(HALF_RED, (14.3, 1.4, 10.2, 12.7), color_brush=True),
        DrawLines(Points.floats([(16.2, 2.3), (30.4, 7.1), (21.7, 14.6)]), pen=pen),
    ]
    flag = FillPolygon(BLUE, Points.floats(star(8, 8, 7)), color_brush=True, winding=True)
    places = Points.floats([(2, 13), (16, 13)])
    text = [DrawDriverString(BLACK, DriverStringOption.CMAP_LOOKUP, tuple(b"AB"), places, font=font, color_brush=True)]
    # The record and its field, the other record's field, the mode, the first number beyond the modes, and what shows it.
    rows = [
        (SetInterpolationMode, "mode", "filter_type", InterpolationMode.NEAREST_NEIGHBOR, 8, images),
        (SetInterpolationMode, "mode", "filter_type", InterpolationMode.BICUBIC, 8, images),
        (SetPixelOffsetMode, "mode", "pixel_offset_mode", PixelOffsetMode.HALF, 5, [enlarged, *edges]),
        (SetCompositingMode, "mode", "compositing_mode", CompositingMode.SOURCE_COPY, 2, blended),
        (SetCompositingQuality, "quality", "compositing_quality", CompositingQuality.GAMMA_CORRECTED, 5, blended),
        (SetTextRenderingHint, "hint", "text_rendering_hint", TextRenderingHint.ANTIALIAS, 6, text),
        (SetTextRenderingHint, "hint", "text_rendering_hint", TextRenderingHint.CLEAR_TYPE_GRID_FIT, 6, text),
        (SetAntiAliasMode, "mode", "smoothing_mode", SmoothingMode.ANTI_ALIAS_8X8, 6, [flag, *edges]),
    ]
    plain = {
        "smoothing_mode": SmoothingMode.DEFAULT,
        "text_rendering_hint": TextRenderingHint.SYSTEM_DEFAULT,
        "compositing_mode": CompositingMode.SOURCE_OVER,
        "compositing_quality": CompositingQuality.DEFAULT,
        "origin": (0, 0),
        "text_contrast": 4,
        "filter_type": InterpolationMode.BILINEAR,
        "pixel_offset_mode": PixelOffsetMode.DEFAULT,
    }
    columns = [(terminal, last) for terminal in (False, True) for last in (False, True)]
    for x, y, (terminal, last), (change, name, field, mode, beyond, shapes) in sheet.cells(columns, rows):
        number = 255 if last else beyond
        sheet.add(Save(1), change(**{name: mode}))
        if terminal:
            sheet.add(SetTSGraphics(**plain | {field: number}, matrix=(1.0, 0.0, 0.0, 1.0, x, y)))
        else:
            # The record for smoothing has four bits for its mode.
            sheet.add(
                TranslateWorldTransform(x, y), change(**{name: number & (15 if change is SetAntiAliasMode else 255)})
            )
        sheet.add(*shapes, Restore(1))


SHEETS = {
    "comments": (comments, (1, 1)),
    "multi-format": (formats((0xDBC01003, 0xDBC01002, 0xDBC01001)), (1, 1)),
    "multi-format-single": (formats((0xDBC01002,)), (1, 1)),
    "terminal-clips": (terminal_clips, (4, 2)),
    "terminal-graphics": (terminal_graphics, (3, 2)),
    "terminal-origins": (terminal_origins, (4, 2)),
    "unknown-modes": (unknown_modes, (4, 8)),
}


NO_ATTRIBUTES = 0xFFFFFFFF
ORANGE, PURPLE, TEAL, OLIVE = 0xFFFF8000, 0xFF8000C0, 0xFF008080, 0xFF808000


def parts(object_id, value, sizes, *, total=None, last_continued=True, surplus=b""):
    """The parts of an object of these sizes, each with the size of the whole, or ``total`` instead."""
    data, records, start = value.to_bytes(), [], 0
    kind = int(value.object_type)
    for number, size in enumerate(sizes):
        piece = data[start : start + size] + (surplus if number == len(sizes) - 1 else b"")
        continued = last_continued or number < len(sizes) - 1
        size_field = (len(data) if total is None else total) if continued else None
        records.append(Object(piece, size_field, object_id=object_id, object_type=kind, continued=continued))
        start += size
    return records


def split_objects(sheet):
    """Solid brushes split into parts, each in a cell of its own: a lost brush leaves its cell empty."""
    cells = iter([(4 + 32 * column, 4 + 32 * row) for row in range(4) for column in range(4)])

    def fill(object_id):
        x, y = next(cells)
        sheet.add(FillRects(object_id, ((x, y, 24, 24),)))

    def brush(color):
        return SolidBrush(color)

    # Two parts, with the flag on the last one or not, and bytes beyond the size.
    sheet.add(*parts(1, brush(RED), (5, 7)))
    fill(1)
    sheet.add(*parts(2, brush(GREEN), (5, 7), last_continued=False))
    fill(2)
    sheet.add(*parts(3, brush(BLUE), (8, 4), surplus=bytes((0x80, 0, 0xFF, 0xFF))))
    fill(3)
    sheet.add(*parts(4, brush(ORANGE), (4, 4, 4)))
    fill(4)
    # Other records between the parts play as usual. The object takes its place with its last part.
    sheet.define(5, brush(PURPLE))
    first, second = parts(5, brush(TEAL), (6, 6))
    sheet.add(first)
    fill(5)
    sheet.add(second)
    fill(5)

    def clear():
        """A whole object of a slot that nothing uses, which loses a part that waits for the rest."""
        sheet.define(40, brush(BLACK))

    # A part of another object, and a whole one, lose themselves and the parts before them.
    sheet.add(parts(6, brush(RED), (6, 6))[0], parts(7, brush(GREEN), (6, 6))[0], parts(6, brush(RED), (6, 6))[1])
    clear()
    fill(6)
    fill(7)
    sheet.add(parts(8, brush(BLUE), (6, 6))[0], Object.create(9, brush(OLIVE)), parts(8, brush(BLUE), (6, 6))[1])
    clear()
    fill(8)
    fill(9)
    # A part as large as the object it declares, with the parts before it.
    sheet.add(parts(10, brush(ORANGE), (6, 6))[0], *parts(10, brush(ORANGE), (12,), total=12))
    fill(10)
    # Only the first part's size counts.
    first, second = parts(11, brush(PURPLE), (6, 6))
    sheet.add(first, Object(second.data, 100, object_id=11, object_type=second.object_type, continued=True))
    fill(11)
    # A part of the same object and another type.
    first = parts(12, brush(TEAL), (6, 6))
    sheet.add(first[0], Object(first[1].data, 12, object_id=12, object_type=2, continued=True))
    fill(12)
    # An image larger than one record, as GDI+ splits it.
    image = argb(110, 100)
    sheet.define(13, image)
    x, y = next(cells)
    sheet.add(DrawImage(NO_ATTRIBUTES, UnitType.PIXEL, (0.0, 0.0, 110.0, 100.0), (x, y, 24.0, 24.0), image=13))


def wave(x, y, count, radius=12):
    return [(x + radius * cos(2 * pi * i / count), y + radius * sin(2 * pi * i / count)) for i in range(count)]


def encodings(sheet):
    """Images placed by 16-bit and relative coordinates, and paths of every encoding of points and types."""
    image = sheet.define(20, argb(12, 10))
    source = (0.0, 0.0, 12.0, 10.0)
    sheet.add(DrawImage(NO_ATTRIBUTES, UnitType.PIXEL, source, (4, 4, 28, 24), compressed=True, image=image))
    sheet.add(DrawImage(NO_ATTRIBUTES, UnitType.PIXEL, source, (60, 28, -24, -20), compressed=True, image=image))
    corners = ((68, 4), (92, 10), (62, 26))
    sheet.add(DrawImagePoints(NO_ATTRIBUTES, UnitType.PIXEL, source, Points.integers(corners), image=image))
    shifted = [(x + 32, y) for x, y in corners]
    sheet.add(DrawImagePoints(NO_ATTRIBUTES, UnitType.PIXEL, source, Points.relative(shifted), image=image))
    pen = sheet.define(21, Pen(1.0, SolidBrush(BLACK), UnitType.WORLD))
    brushes = (RED, GREEN, BLUE, ORANGE, PURPLE, TEAL, OLIVE, HALF_BLUE)
    shapes = []
    # 16-bit and relative points, with steps of one and two bytes, back and forth, and one past 16 bits.
    triangle = [(4, 40), (28, 40), (16, 60)]
    shapes.append(Path(Points.integers(triangle), PathTypes.plain((START, LINE, LINE | CLOSE))))
    shapes.append(
        Path(
            Points.relative([(36, 40), (60, 44), (56, 58), (40, 60)]),
            PathTypes.plain((START, LINE, LINE, LINE | CLOSE)),
        )
    )
    shapes.append(
        Path(
            Points.relative([(68, 40), (368, 50), (92, 60), (68, 60)]),
            PathTypes.plain((START, LINE, LINE, LINE | CLOSE)),
        )
    )
    # Steps that add up beyond 16 bits, which GDI+ keeps in 16 bits.
    steps = ((100, 112), (16383, 0), (16383, 0), (16383, 4), (16383, 4), (28, 6))
    wrapped = Points(
        PointEncoding.RELATIVE, len(steps), b"".join(pack_delta(value) for step in steps for value in step)
    )
    shapes.append(Path(wrapped, PathTypes.plain((START, LINE, LINE, LINE, LINE, LINE | CLOSE))))
    # Run-length types: a run of lines longer than one byte holds, Bezier runs, and single types with flags.
    ring = wave(16, 84, 70)
    shapes.append(Path(Points.floats(ring), PathTypes.runs((START, *(LINE,) * 68, LINE | CLOSE))))
    curve = [(36, 76), (44, 64), (52, 104), (60, 76), (62, 90), (56, 100), (40, 98)]
    shapes.append(
        Path(Points.floats(curve), PathTypes.runs((START, BEZIER, BEZIER, BEZIER, BEZIER, BEZIER, BEZIER | CLOSE)))
    )
    tokens = bytes((START, 0x40 | 2, LINE | CLOSE, START, 0xC0 | 3, LINE | 0x80))
    figures = [(68, 72), (92, 72), (92, 84), (68, 84), (70, 88), (80, 110), (90, 80), (94, 104), (72, 104)]
    shapes.append(Path(Points.floats(figures), PathTypes(9, tokens, True)))
    # The marker flag, which ends a section of the path, does not change its shape.
    marked = [(100, 70), (124, 70), (124, 90), (100, 90), (104, 96), (120, 96), (112, 112)]
    shapes.append(
        Path(
            Points.compact(marked),
            PathTypes.plain((START, LINE, LINE | 0x20, LINE | CLOSE, START, LINE | 0x20, LINE | CLOSE)),
        )
    )
    for index, (path, color) in enumerate(zip(shapes, brushes, strict=True)):
        slot = sheet.define(22 + index, path)
        sheet.add(FillPath(color, path=slot, color_brush=True), DrawPath(pen, path=slot))


SHEETS = {"split-objects": (split_objects, (4, 4)), "encodings": (encodings, (4, 4)), **SHEETS}


def cases():
    for name, (draw, grid) in SHEETS.items():
        sheet = Sheet(*grid)
        draw(sheet)
        yield f"emfplus-records-{name}", picture(sheet)
