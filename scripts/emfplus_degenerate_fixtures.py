"""EMF+ fixtures for degenerate geometry: shapes, pens, brushes and images where sizes, turns or transforms vanish.

One sheet, ``emfplus-shapes-degenerate``. Each band is a group:

- path gradients with a path for a boundary under transforms that shrink, and repeated ones with a singular or
  tiny transform;
- a clip rectangle that begins far above the picture;
- joins and caps where segments have no length, turn back or barely turn, a thin compound pen, a singular pen
  transform and an inset dashed pen;
- arcs, pies and curves without a size or with too few points, anchors on short lines, and custom caps without a
  size;
- ClearType text over translucent pixels, in brushes that leave some of it out;
- images wider than the sampler's rows, and a clamped source beyond the image's rows.
"""

from emfplus_brush_fixtures import shaded
from emfplus_fixtures import picture
from emfplus_image_fixtures import NO_OBJECT, sixteen_colors
from emfplus_text_fixtures import CLEAR, FITTED, Sheet

from pillow_wmf.emfplus import Points
from pillow_wmf.emfplus.brushes import SolidBrush, TextureBrush
from pillow_wmf.emfplus.constants import (
    CompositingMode,
    DashCap,
    InterpolationMode,
    LineCap,
    LineJoin,
    LineStyle,
    PathPointFlag,
    PathPointType,
    PenAlignment,
    PixelFormat,
    UnitType,
    WrapMode,
)
from pillow_wmf.emfplus.drawing import (
    DrawArc,
    DrawClosedCurve,
    DrawCurve,
    DrawImage,
    DrawLines,
    DrawPie,
    FillPie,
    FillRects,
)
from pillow_wmf.emfplus.fixed import (
    DrawPath,
    FillPath,
    ResetWorldTransform,
    Restore,
    Save,
    SetClipRect,
    SetCompositingMode,
    SetInterpolationMode,
    SetWorldTransform,
)
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.objects import ImageAttributes
from pillow_wmf.emfplus.paths import CustomLineCap, Path
from pillow_wmf.emfplus.pens import Pen

BLACK, RED, BLUE, GREEN = 0xFF000000, 0xFFFF0000, 0xFF0000FF, 0xFF008000
HALF_RED, HALF_BLUE = 0x80FF0000, 0x800000FF
START, LINE, CLOSE = PathPointType.START, PathPointType.LINE, PathPointFlag.CLOSE
FIRST_SLOT = 10  # Fonts take the slots before.


class Degenerate(Sheet):
    """The text sheet, with slots for other objects that count up past those of its fonts."""

    def __init__(self):
        super().__init__(FITTED)
        self.slot = FIRST_SLOT

    def object(self, value):
        self.slot = FIRST_SLOT + (self.slot + 1 - FIRST_SLOT) % (64 - FIRST_SLOT)
        return self.define(self.slot, value)

    def pen(self, width, color=BLACK, **fields):
        return self.object(Pen(width, SolidBrush(color), UnitType.WORLD, **fields))

    def lines(self, points, pen, *, closed=False):
        self.add(DrawLines(Points.floats(points), pen=pen, closed=closed))


def boundary(points):
    return Path.create(points, (START, *(LINE,) * (len(points) - 2), LINE | CLOSE))


def path_gradients(sheet):
    """Path gradients with a path for a boundary, filled under scales that shrink, and repeated ones."""
    colors = (RED, BLUE, GREEN, BLACK)
    for index, (across, down) in enumerate(((0.5, 0.5), (1.0, 0.4), (0.99999, 0.99999))):
        x, y = 2 + 21 * index, 2
        corners = [(x / across, y / down), ((x + 18) / across, (y + 3) / down), ((x + 15) / across, (y + 17) / down)]
        corners.append((x / across, (y + 14) / down))
        brush = sheet.object(shaded(boundary(corners), ((x + 7) / across, (y + 8) / down), colors))
        path = sheet.object(boundary(corners))
        sheet.add(
            Save(0), SetWorldTransform((across, 0.0, 0.0, down, 0.0, 0.0)), FillPath(brush, path=path), Restore(0)
        )
    # Repeated: a singular placement, and one that is smaller than a pixel.
    for index, transform in enumerate(((2.0, 1.0, 2.0, 1.0, 66.0, 2.0), (0.01, 0.0, 0.0, 0.01, 88.0, 2.0))):
        x = 66 + 22 * index
        corners = [(0.0, 0.0), (8.0, 1.0), (6.0, 7.0), (1.0, 6.0)]
        brush = shaded(corners, (4.0, 3.5), colors, wrap=WrapMode.TILE, transform=transform)
        sheet.add(FillRects(sheet.object(brush), [(x, 2, 20, 18)]))


def clip_corner(sheet):
    """A clip rectangle that begins far above the picture and ends inside it."""
    sheet.add(Save(0), SetClipRect((110.0, -5.0e6, 16.0, 5.0e6 + 20.0), combine=0))
    sheet.add(FillRects(HALF_BLUE, [(104, 0, 24, 30)], color_brush=True), Restore(0))


def joins_and_caps(sheet):
    """Segments without length, turning back or barely turning; thin compound, singular and inset dashed pens."""
    y = 26
    for index, cap in enumerate((LineCap.ROUND, LineCap.TRIANGLE, LineCap.SQUARE)):
        pen = sheet.pen(5.0, HALF_RED, start_cap=cap, end_cap=cap)
        sheet.lines([(6 + 12 * index, y + 4)] * 3, pen)
        pen = sheet.pen(4.0, HALF_BLUE, start_cap=cap, end_cap=cap, join=LineJoin.MITER)
        sheet.lines([(3 + 12 * index, y + 12), (3 + 12 * index, y + 12), (11 + 12 * index, y + 14)], pen)
    # Figures of equal points beside one with a length, which stroke as a whole.
    for index, cap in enumerate((LineCap.ROUND, LineCap.TRIANGLE)):
        x = 30 + 5 * index
        points = [(x, y + 2), (x, y + 2), (x, y + 2), (x, y + 8), (x + 2, y + 9)]
        path = sheet.object(Path.create(points, (START, LINE, LINE, START, LINE)))
        sheet.add(DrawPath(sheet.pen(3.0, HALF_BLUE, start_cap=cap, end_cap=cap), path=path))
    # Dashes without a length.
    for index, cap in enumerate((DashCap.ROUND, DashCap.TRIANGLE)):
        pen = sheet.pen(3.0, HALF_RED, dash_pattern=(0.0, 2.0), dash_cap=cap)
        sheet.lines([(2, y + 18 + 3 * index), (36, y + 18 + 3 * index)], pen)
    # Turns back on themselves, a zero-length segment between turns, and a turn of a millionth.
    pen = sheet.pen(4.0, HALF_RED, join=LineJoin.MITER, start_cap=LineCap.ROUND)
    sheet.lines([(40, y + 2), (56, y + 6), (44, y + 3)], pen)
    sheet.lines([(40, y + 7), (56, y + 7), (46, y + 7)], sheet.pen(3.0, BLACK, join=LineJoin.ROUND))
    sheet.lines([(40, y + 10), (48, y + 14), (48, y + 14), (56, y + 10)], sheet.pen(3.0, HALF_BLUE))
    sheet.lines([(40, y + 18), (48, y + 18), (56, y + 18.000008)], sheet.pen(3.0, BLACK, join=LineJoin.ROUND))
    # A compound pen thinner than half a pixel, one with an edge on the line, and a singular pen transform.
    sheet.lines([(62, y + 2), (78, y + 6), (64, y + 10)], sheet.pen(0.3, BLACK, compound=(0.0, 0.4, 0.6, 1.0)))
    compound = {"compound": (0.0, 0.0, 0.5, 1.0), "join": LineJoin.ROUND}
    sheet.lines([(62, y + 12), (78, y + 16), (64, y + 20)], sheet.pen(5.0, HALF_RED, **compound))
    for index, transform in enumerate(((1.0, 1.0, 1.0, 1.0), (3.0, 0.0, 3.0, 0.0), (0.0, 3.0, 0.0, 3.0))):
        pen = sheet.pen(3.0, BLACK, transform=(*transform, 0.0, 0.0))
        sheet.lines([(82, y + 2 + 7 * index), (98, y + 4 + 7 * index), (84, y + 7 + 7 * index)], pen)
    # Inset dashes around a closed figure, with triangle and square caps.
    for index, cap in enumerate((DashCap.TRIANGLE, LineCap.SQUARE)):
        fields = {"alignment": PenAlignment.INSET, "line_style": LineStyle.DASH}
        fields |= {"dash_cap": cap} if index == 0 else {"start_cap": cap, "end_cap": cap}
        x = 100 + 14 * index
        sheet.lines(
            [(x, y + 4), (x + 11, y + 4), (x + 11, y + 18), (x, y + 18)],
            sheet.pen(3.0, HALF_BLUE, **fields),
            closed=True,
        )


def outlines(sheet):
    """Arcs, pies and curves without a size or points enough, anchors on short lines, and caps without a size."""
    y, pen = 50, sheet.pen(2.0, HALF_RED, start_cap=LineCap.ROUND, end_cap=LineCap.ROUND)
    sheet.add(DrawArc(0.0, 90.0, (2.0, y, 12.0, 0.0), pen=pen))
    sheet.add(DrawArc(30.0, 0.0, (16.0, y, 12.0, 10.0), pen=pen))
    sheet.add(DrawArc(float("inf"), 120.0, (2.0, y + 4, 12.0, 10.0), pen=pen))
    sheet.add(DrawArc(float("nan"), 120.0, (16.0, y + 4, 12.0, 10.0), pen=pen))
    sheet.add(DrawPie(10.0, 200.0, (30.0, y, 12.0, 0.0), pen=pen))
    sheet.add(FillPie(HALF_BLUE, 10.0, 200.0, (30.0, y + 4, 0.0, 10.0), color_brush=True))
    curve = sheet.pen(2.0, BLACK)
    sheet.add(DrawClosedCurve(0.5, Points.floats([(46.0, y + 2.0), (58.0, y + 8.0)]), pen=curve))
    sheet.add(DrawCurve(0.5, 2, 1, Points.floats([(46.0, y + 10.0), (52.0, y + 14.0), (58.0, y + 10.0)]), pen=curve))
    # Arrows on lines shorter than they are, and on a line of no length.
    arrows = {"start_cap": LineCap.ARROW_ANCHOR, "end_cap": LineCap.ARROW_ANCHOR}
    sheet.lines([(64, y + 2), (65, y + 2.5)], sheet.pen(3.0, HALF_RED, **arrows))
    sheet.lines([(72, y + 4), (72, y + 4)], sheet.pen(3.0, HALF_BLUE, **arrows))
    sheet.lines([(64, y + 10), (66.5, y + 13)], sheet.pen(5.0, BLACK, **arrows))
    sheet.lines([(68, y + 10), (76, y + 12), (76, y + 12)], sheet.pen(3.0, HALF_RED, **arrows))
    sheet.lines([(66, y + 16), (76, y + 16), (75, y + 15.5), (75.5, y + 16.2)], sheet.pen(4.0, HALF_BLUE, **arrows))
    # Custom caps: a stroked path of one point and of equal points, and a pen without a width.
    single = Path.create([(0.0, -1.0)], (START,))
    same = Path.create([(0.5, -1.0), (0.5, -1.0), (0.5, -1.0)], (START, LINE, LINE))
    hook = Path.create([(-1.0, 0.0), (0.0, -2.0), (1.0, 0.0), (-0.5, -0.5)], (START, LINE, LINE, LINE))
    for index, (cap, width) in enumerate(((single, 3.0), (same, 3.0), (hook, 0.0), (hook, 2.0))):
        fields = {"end_cap": LineCap.CUSTOM, "custom_end_cap": CustomLineCap(LineCap.FLAT, 0.0, line_path=cap)}
        x = 82 + 11 * index
        sheet.lines([(x, y + 2), (x + 6, y + 12)], sheet.pen(width, HALF_BLUE, **fields))


def cleartype(sheet):
    """ClearType text over translucent pixels, in brushes that are transparent wherever they reach.

    GDI+ asks such a brush for whole rows of the box around the glyphs, and multiplies the pixels below by their
    alpha and divides them by it again, whatever the coverage: so only that arithmetic shows, not the glyphs'
    edges. The path gradient leaves out rows of the box.
    """
    y = 72
    sheet.add(SetCompositingMode(mode=CompositingMode.SOURCE_COPY))
    sheet.add(FillRects(0x30472B9D, [(0, y, 128, 22)], color_brush=True))
    sheet.add(FillRects(0x00C08041, [(96, y, 32, 22)], color_brush=True))
    sheet.add(SetCompositingMode(mode=CompositingMode.SOURCE_OVER))
    # Blends whose colours a second multiplication by the alpha changes.
    for index, color in enumerate((0x2A8C31F7, 0x51D9065B, 0x17FF80C3)):
        sheet.add(FillRects(color, [(0, y + 7 * index, 96, 7)], color_brush=True))
    sheet.hint(CLEAR)
    corners = [(4.0, y + 4.0), (30.0, y + 6.0), (24.0, y + 9.0)]
    clear = 0x00FF0000, 0x000000FF, 0x0000FF00
    gradient = sheet.object(shaded(corners, (18.0, y + 6.0), clear, inner=0x00FFFFFF))
    sheet.text("ABBA", (2, y + 14), 13.0, brush=gradient)
    texture = sheet.object(TextureBrush(WrapMode.TILE, Bitmap.create(2, 2, PixelFormat.ARGB_32BPP, bytes(16))))
    sheet.text("ABBA", (40, y + 14), 13.0, brush=texture)
    sheet.text("AB", (100, y + 14), 13.0, brush=texture)
    sheet.hint(FITTED)


def images(sheet):
    """An image wider than the sampler's rows, drawn shrunk and as it is, and a clamped source beyond its rows."""
    y = 98
    wide = sheet.object(
        sixteen_colors(0x8010, 2, lambda x, _y, _w, _h: (x // 2052 * 17, 90, 255 - x // 2052 * 17, 255))
    )
    for index, mode in enumerate((InterpolationMode.HIGH_QUALITY_BILINEAR, InterpolationMode.HIGH_QUALITY_BICUBIC)):
        sheet.add(SetInterpolationMode(mode=mode))
        source = (0.0, 0.0, 30000.0, 2.0)
        sheet.add(DrawImage(NO_OBJECT, UnitType.PIXEL, source, (2.0, y + 6.0 * index, 60.0, 5.0), image=wide))
        source = (32700.0, 0.0, 60.0, 2.0)
        sheet.add(DrawImage(NO_OBJECT, UnitType.PIXEL, source, (64.0, y + 6.0 * index, 60.0, 5.0), image=wide))
    small = sheet.object(Bitmap.create(3, 2, PixelFormat.ARGB_32BPP, bytes(range(40, 64))))
    clamp = sheet.object(ImageAttributes(WrapMode.CLAMP, 0xC0208040))
    for index, source in enumerate(((0.0, 5.0, 3.0, 2.0), (0.0, -6.0, 3.0, 2.0), (0.0, 1.0, 3.0, 0.0))):
        rect = (2.0 + 14 * index, y + 14.0, 12.0, 12.0)
        sheet.add(DrawImage(clamp, UnitType.PIXEL, source, rect, image=small))
    sheet.add(SetInterpolationMode(mode=InterpolationMode.DEFAULT), ResetWorldTransform())


def cases():
    sheet = Degenerate()
    for draw in (path_gradients, clip_corner, joins_and_caps, outlines, cleartype, images):
        draw(sheet)
    yield "emfplus-shapes-degenerate", picture(sheet)
