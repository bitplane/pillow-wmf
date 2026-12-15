"""EMF+ fixtures for records that no drawing program writes: private comments, multi-format and terminal-server records.

Each colour stands for one question, so that a picture answers all of them.
"""

from math import cos, sin

from emfplus_fixtures import COLORREF_BLUE, picture
from emfplus_shape_fixtures import BLACK, BLUE, GREEN, HALF_BLUE, HALF_RED, RED, Sheet, star

from pillow_wmf.emf import fixed as gdi
from pillow_wmf.emfplus import Points
from pillow_wmf.emfplus.brushes import HatchBrush
from pillow_wmf.emfplus.constants import CombineMode, HatchStyle, PixelOffsetMode, RecordType, SmoothingMode
from pillow_wmf.emfplus.drawing import FillPolygon, FillRects
from pillow_wmf.emfplus.encodings import ClipRects
from pillow_wmf.emfplus.fixed import (
    MultiFormatEnd,
    MultiFormatSection,
    ResetClip,
    ResetWorldTransform,
    Restore,
    Save,
    SetClipRect,
    SetPixelOffsetMode,
    SetRenderingOrigin,
    TranslateWorldTransform,
)
from pillow_wmf.emfplus.records import UnknownRecord
from pillow_wmf.emfplus.system import Comment, MultiFormatStart, SetTSClip, SetTSGraphics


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


SHEETS = {
    "comments": (comments, (1, 1)),
    "multi-format": (formats((0xDBC01003, 0xDBC01002, 0xDBC01001)), (1, 1)),
    "multi-format-single": (formats((0xDBC01002,)), (1, 1)),
    "terminal-clips": (terminal_clips, (4, 2)),
    "terminal-graphics": (terminal_graphics, (3, 2)),
    "terminal-origins": (terminal_origins, (4, 2)),
}


def cases():
    for name, (draw, grid) in SHEETS.items():
        sheet = Sheet(*grid)
        draw(sheet)
        yield f"emfplus-records-{name}", picture(sheet)
