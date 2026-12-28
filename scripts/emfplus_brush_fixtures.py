"""EMF+ fixtures for hatches, gradients and textures, in fills, regions and pens.

Each cell of a sheet has a brush of its own, so that one picture compares
dozens of them.
"""

from dataclasses import replace
from math import cos, pi, sin

from emfplus_antialias_fixtures import EIGHT_ROWS, FOUR_ROWS, smooth
from emfplus_clipping_fixtures import Clips, comb, curve, polygon
from emfplus_fixtures import picture
from emfplus_shape_fixtures import BEZIER, BLUE, CLOSE, GREEN, RED, START, star

from pillow_wmf.emfplus import Points
from pillow_wmf.emfplus.brushes import (
    BlendColors,
    BlendFactors,
    HatchBrush,
    LinearGradientBrush,
    PathGradientBrush,
    TextureBrush,
)
from pillow_wmf.emfplus.constants import (
    HatchStyle,
    LineStyle,
    PixelFormat,
    PixelOffsetMode,
    SmoothingMode,
    UnitType,
    WrapMode,
)
from pillow_wmf.emfplus.drawing import DrawEllipse, DrawLines, DrawRects, FillEllipse, FillPolygon, FillRects
from pillow_wmf.emfplus.fixed import (
    BeginContainer,
    BeginContainerNoParams,
    EndContainer,
    FillPath,
    FillRegion,
    ResetWorldTransform,
    Restore,
    RotateWorldTransform,
    Save,
    ScaleWorldTransform,
    SetClipRect,
    SetCompositingMode,
    SetCompositingQuality,
    SetPageTransform,
    SetPixelOffsetMode,
    SetRenderingOrigin,
    SetWorldTransform,
    TranslateWorldTransform,
)
from pillow_wmf.emfplus.images import Bitmap, Palette
from pillow_wmf.emfplus.paths import Path
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.regions import Region

NONE = SmoothingMode.NONE
YELLOW, WHITE, CLEAR = 0xFFFFFF00, 0xFFFFFFFF, 0x00FFFFFF
# Identifiers below those of ``Clips``.
BRUSHES, PATHS, REGIONS, PENS = range(0, 24), range(24, 36), range(36, 44), range(44, 48)


class Brushes(Clips):
    """A sheet whose records name brushes and other objects by their values."""

    def brush(self, brush):
        return self._next(BRUSHES, brush)

    def rect(self, brush, *rects):
        return FillRects(self.brush(brush), tuple(rects))

    def shape(self, brush, path):
        return FillPath(self.brush(brush), path=self._next(PATHS, path))

    def ellipse(self, brush, rect):
        return FillEllipse(self.brush(brush), rect)

    def region(self, brush, region):
        return FillRegion(self.brush(brush), region=self._next(REGIONS, region))

    def stroke(self, brush, width=1.0, unit=UnitType.WORLD, **fields):
        return self._next(PENS, Pen(width, brush, unit, **fields))


def turned(degrees, x=0.0, y=0.0, scale=1.0):
    angle = degrees * pi / 180
    return scale * cos(angle), scale * sin(angle), -scale * sin(angle), scale * cos(angle), x, y


# Hatches


def hatches(sheet):
    """Every style, and two numbers that are none, in colours of every transparency."""
    colors = (RED, 0xFFFFFFC0), (0xFF203080, 0x40FF8000), (0x90008000, CLEAR), (0xFF000000, 0xFFFFFFFF)
    styles = [*HatchStyle, 53, 0x80000000]
    for index, style in enumerate(styles):
        x, y = index % 8 * 16, index // 8 * 18
        sheet.add(sheet.rect(HatchBrush(style, *colors[index % 4]), (x, y, 16, 18)))


def hatch_states(sheet):
    """What moves a hatch, and what does not."""
    smooth_styles = HatchStyle.FORWARD_DIAGONAL, HatchStyle.BACKWARD_DIAGONAL, HatchStyle.DIAGONAL_CROSS
    softened = [HatchBrush(style, 0xC0FF4010, 0x603060FF) for style in smooth_styles]
    grid = HatchBrush(HatchStyle.SMALL_GRID, BLUE, 0xFFFFE0A0)
    shingle = HatchBrush(HatchStyle.SHINGLE, 0xFF600060, 0xFFC0FFC0)
    ball = HatchBrush(HatchStyle.SPHERE, 0xFF800000, CLEAR)
    for x, y, column, row in sheet.cells(range(4), range(4)):
        cell = x + 1.4, y + 1.3, 28.9, 28.7
        star_path = polygon(star(x + 16, y + 17, 15))
        sheet.add(Save(0))
        match row, column:
            case 0, _:
                brush = (*softened, shingle)[column]
                sheet.add(SetRenderingOrigin(3 - 7 * column, 11 * column - 5), sheet.rect(brush, cell))
            case 1, 0:
                sheet.add(smooth(FOUR_ROWS), sheet.shape(softened[2], star_path))
            case 1, 1:
                sheet.add(smooth(EIGHT_ROWS), sheet.ellipse(shingle, cell))
            case 1, 2:
                # A transform moves the shape but not the pattern.
                sheet.add(SetWorldTransform(turned(30, x + 16, y + 16, 0.5)), sheet.rect(grid, (-20, -20, 40, 40)))
            case 1, 3:
                sheet.add(SetRenderingOrigin(2, 3), Save(1), SetRenderingOrigin(5, 5), BeginContainerNoParams(2))
                sheet.add(sheet.rect(grid, (x, y, 16, 16)), SetRenderingOrigin(1, 0))
                sheet.add(sheet.rect(grid, (x + 16, y, 16, 16)), EndContainer(2))
                sheet.add(sheet.rect(grid, (x, y + 16, 16, 16)), Restore(1))
                sheet.add(sheet.rect(grid, (x + 16, y + 16, 16, 16)))
            case 2, 0:
                sheet.add(sheet.region(ball, Region.path(star_path)), smooth(FOUR_ROWS))
                sheet.add(sheet.region(ball, Region.path(curve(x + 12, y + 12, 18))))
            case 2, 1:
                sheet.add(SetClipRect((x + 4, y + 4, 23, 9), combine=0), sheet.rect(softened[0], cell))
                sheet.add(smooth(FOUR_ROWS), SetClipRect((x, y + 16, 20.6, 16), combine=0))
                sheet.add(sheet.shape(softened[1], star_path))
            case 2, _:
                # Thin lines of a hatch are areas, not walks.
                sheet.add(smooth(FOUR_ROWS if column == 3 else NONE))
                pens = [sheet.stroke(shingle, width) for width in (1.0, 4.7)]
                pens.append(sheet.stroke(HatchBrush(HatchStyle.HORIZONTAL, RED, BLUE), 1.0, line_style=LineStyle.DASH))
                for index, pen in enumerate(pens):
                    at = y + 4 + 9 * index
                    sheet.add(DrawLines(Points.floats([(x + 2, at), (x + 28.3, at + 3.2), (x + 5, at + 6)]), pen=pen))
            case 3, _:
                mode, quality = [(0, 1), (0, 2), (1, 0), (1, 2)][column]
                sheet.add(SetCompositingMode(mode=mode), SetCompositingQuality(quality=quality))
                sheet.add(smooth(FOUR_ROWS), sheet.shape(softened[column % 3], star_path))
        sheet.add(Restore(0), SetRenderingOrigin(0, 0))


# Linear gradients


def linear_wraps(sheet):
    """Every wrap mode under turns, skews and scales of the brush, over more than one repetition."""
    transforms = [
        None,
        (1.0, 0.0, 0.0, 1.0, 3.3, 1.7),
        turned(90),
        turned(37.5, 2.0, 1.0),
        turned(200.3, 11.0, 4.0, 0.63),
        (0.31, 0.2, -1.4, 0.9, 5.0, 0.0),
        (-1.0, 0.0, 0.0, 1.0, 8.0, 0.0),
        (0.02, 0.0, 0.0, 0.02, 0.0, 0.0),
    ]
    for x, y, transform, wrap in sheet.cells(transforms, (*WrapMode, 7)):
        a, b, c, d, dx, dy = transform or (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        placed = None if transform is None else (a, b, c, d, dx + x, dy + y)
        rect = (x + 2, y + 3, 6.7, 11.3) if transform is None else (2.0, 3.0, 6.7, 11.3)
        brush = LinearGradientBrush.create(rect, 0xFFFF2000, 0xFF0040FF, wrap_mode=wrap, transform=placed)
        sheet.add(sheet.rect(brush, (x, y, 15, 20)))


THREE = BlendColors((0.0, 0.3, 1.0), (RED, 0xFFFFFF00, 0xFF0000A0))
MANY = BlendColors(
    (0.0, 0.11, 0.35, 0.35, 0.6, 1.0), (0xFF00FF00, 0x80FF00FF, 0xFFFFFFFF, 0xFF000000, 0x20FF8000, 0xC00080FF)
)
SOFT = BlendFactors((0.0, 0.2, 0.7, 1.0), (0.0, 0.9, 0.1, 1.0))
BELL = BlendFactors(tuple(i / 16 for i in range(17)), tuple(round(sin(i * pi / 32) ** 2, 4) for i in range(17)))


def linear_blends(sheet):
    """Factors and preset colours in tables of 32, 128 and 512 entries, with and without gamma correction."""
    options = [
        {},
        {"preset_colors": THREE},
        {"preset_colors": MANY},
        {"horizontal_blend": SOFT},
        {"horizontal_blend": BELL},
        {"horizontal_blend": BlendFactors((0.0,), (2.5,))},  # One factor is an exponent.
        # These do not run from 0 to 1, or lose to the one that follows.
        {"horizontal_blend": BlendFactors((0.1, 1.0), (0.5, 0.6))},
        {"preset_colors": BlendColors((0.2, 0.5, 0.7, 0.9), (RED, GREEN, BLUE, YELLOW))},
        {"preset_colors": MANY, "horizontal_blend": SOFT},
        {"preset_colors": MANY, "vertical_blend": SOFT},
        {"preset_colors": BlendColors((0.0,), (RED,))},
        {"vertical_blend": BELL},
    ]
    for index, fields in enumerate(options):
        y = index * 32 / 3
        for column, gamma in enumerate((False, True)):
            x = 64 * column
            # The table depends on the size of the rectangle, before the brush's transform.
            for row, scale in enumerate((1.0, 4.0, 16.0)):
                height = 3.5
                brush = LinearGradientBrush.create(
                    (0.0, 0.0, 60.0 * scale, scale),
                    0xFFE06010,
                    0x400060FF,
                    transform=(1 / scale, 0.0, 0.0, 1 / scale, x + 1.0, 0.0),
                    gamma_corrected=gamma,
                    **fields,
                )
                sheet.add(sheet.rect(brush, (x, y + row * height, 62, 3)))


def linear_states(sheet):
    """Gradients in every kind of drawing, and under what a state holds."""
    plain = {"preset_colors": THREE}
    clear = {"horizontal_blend": SOFT}
    for x, y, column, row in sheet.cells(range(5), range(5)):
        size = 128 / 5
        area = x + 1.3, y + 1.6, size - 3.1, size - 2.8
        path = polygon(star(x + size / 2, y + size / 2, size / 2))
        # Vertical, so that rows differ.
        opaque = LinearGradientBrush.create((0.0, 0.0, 9.0, 5.0), RED, BLUE, transform=(0, 1, -1, 0, x, y), **plain)
        faint = LinearGradientBrush.create((x, y, 11.0, 9.0), 0xE0FF0080, 0x2000C000, wrap_mode=3, **clear)
        brush = faint if column % 2 else opaque
        sheet.add(Save(0))
        match row:
            case 0:
                sheet.add(smooth((NONE, FOUR_ROWS, EIGHT_ROWS, FOUR_ROWS, SmoothingMode.HIGH_QUALITY)[column]))
                sheet.add(SetPixelOffsetMode(mode=PixelOffsetMode.HALF if column > 2 else PixelOffsetMode.NONE))
                sheet.add(sheet.shape(brush, path))
            case 1:
                pen = sheet.stroke(brush, (1.0, 1.0, 5.5, 3.0, 0.4)[column], line_style=(0, 1, 0, 2, 0)[column])
                sheet.add(smooth(FOUR_ROWS if column in (1, 2) else NONE))
                sheet.add(DrawEllipse(area, pen=pen), DrawLines(Points.floats(star(x + 12, y + 12, 8)), pen=pen))
            case 2:
                # The brush follows every transform of the drawing.
                sheet.add(SetClipRect((x, y, size, size), combine=0))
                sheet.add(
                    (
                        TranslateWorldTransform(0.0, 0.0),
                        SetPageTransform(0.7, unit=UnitType.POINT),
                        SetWorldTransform(turned(25, x + size / 2, y + size / 2)),
                        SetWorldTransform((-0.8, 0.0, 0.0, 1.3, x + size, y)),
                        BeginContainer((x, y, 25, 25), (0, 0, 40, 30), 1, unit=UnitType.PIXEL),
                    )[column]
                )
                inner = LinearGradientBrush.create(
                    (1.0, 2.0, 12.0, 7.0), RED, 0x800000FF, transform=turned(50), **plain
                )
                box = ((x, y, 25, 25), (x, y, 25, 25), (-11, -11, 22, 22), (0, 0, 30, 19), (0, 0, 40, 30))[column]
                sheet.add(sheet.rect(inner, box))
            case 3:
                if column < 2:
                    sheet.add(smooth(FOUR_ROWS if column else NONE), sheet.region(brush, Region.path(path)))
                else:
                    sheet.add(sheet.by_path(comb(x, y, size, upright=column == 3)), smooth(FOUR_ROWS))
                    sheet.add(sheet.ellipse(brush, area))
            case 4:
                quality = (0, 2, 0, 2, 2)[column]
                sheet.add(SetCompositingMode(mode=(0, 0, 1, 1, 0)[column]), SetCompositingQuality(quality=quality))
                sheet.add(smooth(FOUR_ROWS if column != 4 else NONE), sheet.shape(brush, path))
        sheet.add(Restore(0), ResetWorldTransform())


def linear_corners(sheet):
    """Rectangles whose reserved colours are not copies, and ones that are not valid.

    Windows draws nothing with the first, second and fourth of the colours, unless there are preset ones.
    """
    presets = ((1, {"preset_colors": THREE}),)
    every = (0, {}), *presets, (2, {"horizontal_blend": SOFT, "wrap_mode": 4})
    colors = [
        ((RED, BLUE, GREEN, YELLOW), presets),
        ((RED, BLUE, 0, 0), presets),
        ((RED, RED, BLUE, BLUE), every),
        ((RED, BLUE, RED, GREEN), presets),
    ]
    for index, (corners, rows) in enumerate(colors):
        for row, fields in rows:
            x, y = 32 * index, 20 * row
            fields = {"wrap_mode": 0} | fields
            sheet.add(
                sheet.rect(LinearGradientBrush(rect=(x, y, 20.0, 12.0), colors=corners, **fields), (x, y, 30, 18))
            )
    rects = (0, 64, 0.0, 10.0), (32, 64, -12.0, 10.0), (64, 64, 12.0, 0.0), (96, 64, 12.0, -10.0)
    for index, rect in enumerate(rects):
        brush = LinearGradientBrush.create(tuple(map(float, rect)), RED, BLUE)
        sheet.add(sheet.rect(brush, (32 * index, 64, 30, 18)))
    for index, wrap in enumerate((5, -1)):
        brush = LinearGradientBrush.create((32.0 * index, 86.0, 12.0, 9.0), RED, BLUE, wrap_mode=wrap)
        sheet.add(sheet.rect(brush, (32 * index, 86, 30, 18)))
    # Factors beyond 0 and 1 run over from one channel to the next.
    for index, factors in enumerate(((-0.4, 1.7), (2.0, -1.0), (0.0, 1.3), (-0.2, 1.0))):
        blend = BlendFactors((0.0, 1.0), factors)
        for row, (start, end) in enumerate(((0xFF804020, 0xFF2090C0), (0x80804020, 0x602090C0))):
            x, y = 32 * index, 108 + 10 * row
            brush = LinearGradientBrush.create((x, y, 30.0, 9.0), start, end, horizontal_blend=blend)
            sheet.add(sheet.rect(brush, (x, y, 30, 9)))


# Path gradients


def shaded(boundary, center, surround, *, wrap=WrapMode.CLAMP, inner=WHITE, **fields):
    boundary = Points.floats(boundary) if isinstance(boundary, list) else boundary
    return PathGradientBrush(wrap, inner, center, surround, boundary, **fields)


def oval(x, y, width, height):
    """An ellipse of four curves."""
    k = 0.2761424
    points = [(1, 0.5), (1, 0.5 + k), (0.5 + k, 1), (0.5, 1), (0.5 - k, 1), (0, 0.5 + k), (0, 0.5)]
    points += [(0, 0.5 - k), (0.5 - k, 0), (0.5, 0), (0.5 + k, 0), (1, 0.5 - k), (1, 0.5)]
    types = START, *(BEZIER,) * 11, BEZIER | CLOSE
    return Path.create([(x + width * u, y + height * v) for u, v in points], types)


COLORS = 0xFF0040C0, 0xFFE02000, 0xFF10A020, 0x80FFC000, 0xFF8000FF


def path_gradients(sheet):
    """One colour around: boundaries, centres, focus scales, blends and gamma correction."""
    options = [
        {},
        {"focus_scales": (0.5, 0.3)},
        {"focus_scales": (0.0, 0.8), "gamma_corrected": True},
        {"focus_scales": (1.4, 0.7), "preset_colors": MANY},
        {"preset_colors": THREE},
        {"blend": SOFT, "gamma_corrected": True},
        {"blend": BlendFactors((0.0,), (0.5,))},
        {"transform": (0.8, 0.3, -0.1, 0.7, 0.0, 0.0)},
    ]
    for x, y, fields, shape in sheet.cells(options, range(8)):
        boundary = [
            [(x + 1.2, y + 1.7), (x + 14.6, y + 2.3), (x + 13.1, y + 14.4), (x + 2.9, y + 12.8)],
            star(x + 8, y + 8.5, 8),
            oval(x + 0.7, y + 1.1, 14.3, 13.9),
            [(x, y), (x + 15, y), (x + 15, y + 15), (x, y + 15)],
            curve(x + 0.5, y + 0.8, 13),
            star(x + 8, y + 8, 7.5, points=3, skip=1),
            [(x + 2.0, y + 2.0), (x + 14.0, y + 12.0), (x + 14.0, y + 12.0), (x + 2.5, y + 14.0)],
            oval(x + 1, y + 4, 13, 7),
        ][shape]
        center = [(x + 8, y + 8), (x + 5.3, y + 9.1), (x + 13.7, y + 2.2), (x + 20.0, y + 8.0)][shape % 4]
        if "transform" in fields:
            a, b, c, d, _, _ = fields["transform"]
            middle = x + 8, y + 8
            offset = middle[0] - a * middle[0] - c * middle[1], middle[1] - b * middle[0] - d * middle[1]
            fields = fields | {"transform": (a, b, c, d, *offset)}
        color = (0xFF0040C0, 0x60C00000)[shape % 2]
        sheet.add(sheet.rect(shaded(boundary, center, (color,), inner=0xFFFFF0A0, **fields), (x, y, 16, 16)))


def path_colors(sheet):
    """A colour for each corner, for too few and for too many."""
    options = [
        {},
        {"blend": SOFT},
        {"preset_colors": MANY},
        {"gamma_corrected": True},
        {"focus_scales": (0.5, 0.5), "blend": BlendFactors((0.0,), (2.0,))},
    ]
    for x, y, fields, shape in sheet.cells(options, range(5)):
        size = 128 / 5
        boundary, colors = [
            (star(x + size / 2, y + size / 2, size / 2 - 1), COLORS),
            ([(x + 1.3, y + 2.2), (x + 23.9, y + 1.1), (x + 21.4, y + 24.6)], COLORS[:2]),
            (oval(x + 1.2, y + 1.6, size - 3, size - 5), COLORS),
            ([(x, y), (x + 25, y), (x + 25, y + 25), (x, y + 25)], (*COLORS, RED, RED)),
            (curve(x + 1, y + 2, size * 0.8), ()),
        ][shape]
        center = [(x + 13, y + 13), (x + 17.2, y + 8.1), (x + 3.0, y + 22.0)][shape % 3]
        brush = shaded(boundary, center, colors, inner=0xFFF0F0F0, **fields)
        sheet.add(sheet.rect(brush, (x, y, size, size)))


def path_runs(sheet):
    """Colours of several corners where GDI+'s runs start within the triangles, or beyond them."""
    for x, y, column, row in sheet.cells(range(4), range(4)):
        corners = star(x + 16, y + 16, 14.3, points=5, skip=1, turn=0.3)
        brush = shaded(corners, (x + 14.2, y + 17.6), COLORS, inner=YELLOW)
        sheet.add(Save(0), smooth((NONE, FOUR_ROWS, EIGHT_ROWS, FOUR_ROWS)[column]))
        offset = PixelOffsetMode.HALF if column == 3 else PixelOffsetMode.NONE
        sheet.add(SetPixelOffsetMode(mode=offset))
        match row:
            case 0:
                sheet.add(FillPolygon(sheet.brush(brush), Points.floats(corners)))
            case 1:
                # Beyond the boundary there is nothing to paint, but coverage still counts.
                sheet.add(sheet.ellipse(brush, (x + 0.6, y + 0.7, 30.3, 30.6)))
            case 2:
                # Thin bars start and end runs, and some touch in one pixel.
                sheet.add(sheet.by_path(comb(x, y, 32.0, 5.0, upright=True)) if column == 0 else smooth(FOUR_ROWS))
                sheet.add(
                    sheet.shape(brush, comb(x + 0.4, y + 0.2, 31.0, (4.0, 1.75, 2.3, 1.45)[column], upright=True))
                )
            case 3:
                # Several rectangles share one brush, which steps down its triangles.
                rects = (x + 1.0, y + 12.0, 12.5, 18.0), (x + 12.0, y + 3.0, 9.0, 20.0), (x + 18.0, y + 20.0, 12.0, 9.0)
                sheet.add(sheet.rect(brush, *rects))
        sheet.add(Restore(0))


def path_scales(sheet):
    """Transforms of the drawing, some of which GDI+ applies to the path and the brush first."""
    transforms = [
        (0.37, 0.0, 0.0, 0.41, 0.0, 0.0),
        (0.83, 0.0, 0.0, 1.21, 0.0, 0.0),
        (-0.45, 0.0, 0.0, 0.5, 28.0, 0.0),
        (2.3, 0.0, 0.0, 1.9, 0.0, 0.0),
        turned(33, 12.0, -3.0, 0.6),
    ]
    for x, y, (a, b, c, d, dx, dy), row in sheet.cells(transforms, range(5)):
        size = 25.6
        # What covers the cell in the coordinates of the drawing.
        width, height = (size / abs(a) * 0.9, size / abs(d) * 0.9) if not b else (24.0, 24.0)
        corners = [(0.1, 0.2), (0.95, 0.0), (0.8, 0.9), (0.3, 1.0)]
        points = [(width * u, height * v) for u, v in corners]
        moved = {"transform": (1.0, 0.0, 0.0, 1.0, width * 0.1, -height * 0.07)} if row in (1, 3) else {}
        colors = COLORS if row == 3 else COLORS[:1]
        brush = shaded(points, (width * 0.45, height * 0.55), colors, **moved)
        sheet.add(Save(0), SetWorldTransform((a, b, c, d, dx + x, dy + y)))
        sheet.add(smooth(FOUR_ROWS if row in (1, 3) else NONE))
        if row == 2:
            sheet.add(sheet.rect(brush, (0.0, 0.0, width, height)))
        elif row == 4:
            sheet.add(sheet.region(brush, Region.path(oval(0.0, 0.0, width, height * 0.6))))
            pen = sheet.stroke(brush, 3.0)
            sheet.add(DrawRects(((width * 0.3, height * 0.65, width * 0.5, height * 0.25),), pen=pen))
        else:
            sheet.add(FillPolygon(sheet.brush(brush), Points.floats(points)))
        sheet.add(Restore(0))


def path_wraps(sheet):
    """Path gradients that repeat: within their bounds, where the mode makes no difference, and beyond them."""
    transforms = None, (0.7, 0.2, -0.3, 0.8, 3.0, 2.0)
    for x, y, wrap, row in sheet.cells(WrapMode, range(5)):
        size = 25.6
        corners = [(2.2, 1.1), (9.3, 2.4), (8.1, 10.2), (3.7, 8.6)]
        colors = COLORS if row % 2 else COLORS[:1]
        brush = shaded(corners, (6.1, 5.2), colors, wrap=wrap, inner=0xC0FFFF80, transform=transforms[row == 2])
        sheet.add(Save(0), TranslateWorldTransform(x, y))
        if row == 4:
            sheet.add(ScaleWorldTransform(1.7, 1.4), smooth(FOUR_ROWS))
            sheet.add(sheet.ellipse(brush, (0.0, 0.0, 14.0, 16.0)))
        elif row == 3:
            sheet.add(FillPolygon(sheet.brush(brush), Points.floats(corners)))
            # Wholly inside, so that it does not repeat.
            inside = sheet.rect(brush, (3.5, 3.0, 4.0, 4.5))
            sheet.add(TranslateWorldTransform(13.0, 0.0), inside, TranslateWorldTransform(-13.0, 0.0))
            sheet.add(RotateWorldTransform(20.0), sheet.rect(brush, (10.0, 8.0, 12.0, 8.0)))
        else:
            sheet.add(sheet.rect(brush, (0.0, 0.0, size - 1, size - 1)))
        sheet.add(Restore(0))


# Textures


PALETTE = Palette((0xFFFF0000, 0xFF00C000, 0xFF0000FF, 0xFFFFFF00))


def picture_of(width, height, pixel_format=PixelFormat.ARGB_32BPP, palette=None):
    """A bitmap without symmetry, with an opaque frame around translucent pixels."""
    data = b""
    for y in range(height):
        row = b""
        for x in range(width):
            alpha = 255 if x in (0, width - 1) or y in (0, height - 1) else 60 + 37 * (x + 2 * y) % 190
            color = bytes((255 * x // width, 255 * y // height, 200 if (x // 2 + y) % 2 else 20))
            if palette is not None:
                row += bytes(((x + y * y) % len(palette.colors),))
            else:
                row += color if pixel_format == PixelFormat.RGB_24BPP else color + bytes((alpha,))
        data += row.ljust(-(-len(row) // 4) * 4, b"\0")
    return Bitmap.create(width, height, pixel_format, data, palette)


def textures(sheet):
    """Every wrap mode of a texture that is moved, scaled and turned."""
    transforms = [
        None,
        (1.0, 0.0, 0.0, 1.0, 5.0, -3.0),
        (1.0, 0.0, 0.0, 1.0, 2.4, 1.7),
        (0.6, 0.0, 0.0, 0.8, 1.0, 1.0),
        (2.3, 0.0, 0.0, 1.9, 3.0, 2.0),
        turned(30, 9.0, 2.0, 1.2),
    ]
    image = picture_of(7, 9)
    for x, y, transform, wrap in sheet.cells(transforms, (*WrapMode, 6)):
        place = TranslateWorldTransform(float(round(x)), float(round(y)))
        sheet.add(Save(0), place, sheet.rect(TextureBrush(wrap, image, transform), (0.0, 0.0, 20.0, 20.0)), Restore(0))


def texture_states(sheet):
    """Textures in every kind of drawing, under the states that matter to them."""
    image, small = picture_of(8, 8), picture_of(5, 4)
    opaque = picture_of(6, 5, PixelFormat.RGB_24BPP)
    indexed = picture_of(6, 5, PixelFormat.INDEXED_8BPP, PALETTE)
    moved = 1.0, 0.0, 0.0, 1.0, 4.0, 5.0
    for x, y, column, row in sheet.cells(range(5), range(5)):
        x, y = round(x), round(y)
        path = polygon(star(13, 13, 12))
        brush = TextureBrush((0, 3, 1, 0, 4)[column], (image, small, opaque, image, small)[column], moved)
        sheet.add(Save(0), TranslateWorldTransform(float(x), float(y)))
        match row:
            case 0:
                sheet.add(smooth((NONE, FOUR_ROWS, EIGHT_ROWS, FOUR_ROWS, FOUR_ROWS)[column]), sheet.shape(brush, path))
            case 1:
                offset = PixelOffsetMode.HALF if column % 2 else PixelOffsetMode.HIGH_QUALITY
                sheet.add(SetPixelOffsetMode(mode=offset), smooth(FOUR_ROWS if column > 2 else NONE))
                brush = replace(brush, transform=(moved, (1.5, 0.0, 0.0, 1.2, 3.0, 1.0))[column % 2])
                sheet.add(sheet.rect(brush, (1.0, 1.0, 22.0, 22.0)))
            case 2:
                pen = sheet.stroke(brush, (1.0, 6.0, 1.0, 4.0, 3.0)[column])
                sheet.add(smooth(FOUR_ROWS if column > 1 else NONE), DrawEllipse((2.2, 3.1, 20.0, 17.0), pen=pen))
            case 3:
                # What an opaque bitmap does not reach in the CLAMP mode.
                brush = TextureBrush(4, (indexed, opaque, image, indexed, indexed)[column], moved)
                if column == 4:
                    brush = replace(brush, image=picture_of(6, 5, PixelFormat.INDEXED_8BPP, Palette((0x80FF0000, RED))))
                sheet.add(smooth(FOUR_ROWS if column == 3 else NONE), sheet.rect(brush, (1.0, 1.0, 21.0, 21.0)))
            case 4:
                match column:
                    case 0:
                        sheet.add(ScaleWorldTransform(0.45, 0.55), sheet.shape(brush, polygon(star(26, 22, 23))))
                    case 1:
                        sheet.add(
                            ScaleWorldTransform(1.6, 1.3), smooth(FOUR_ROWS), sheet.rect(brush, (0.5, 0.5, 14.0, 17.0))
                        )
                    case 2:
                        brush = replace(brush, do_not_transform=True)
                        sheet.add(ScaleWorldTransform(2.0, 2.0), sheet.rect(brush, (0.0, 0.0, 12.0, 12.0)))
                    case 3:
                        sheet.add(sheet.by_path(comb(0.0, 0.0, 25.0, 4.0)), RotateWorldTransform(12.0))
                        sheet.add(sheet.rect(brush, (3.0, 0.0, 20.0, 20.0)))
                    case 4:
                        sheet.add(sheet.region(replace(brush, wrap_mode=0), Region.path(path)))
        sheet.add(Restore(0))


SHEETS = {
    "hatches": (hatches, (1, 1)),
    "hatch-states": (hatch_states, (4, 4)),
    "linear-wraps": (linear_wraps, (8, 6)),
    "linear-blends": (linear_blends, (1, 1)),
    "linear-states": (linear_states, (5, 5)),
    "linear-corners": (linear_corners, (1, 1)),
    "path-gradients": (path_gradients, (8, 8)),
    "path-colors": (path_colors, (5, 5)),
    "path-runs": (path_runs, (4, 4)),
    "path-scales": (path_scales, (5, 5)),
    "path-wraps": (path_wraps, (5, 5)),
    "textures": (textures, (6, 6)),
    "texture-states": (texture_states, (5, 5)),
}


def cases():
    for name, (draw, grid) in SHEETS.items():
        sheet = Brushes(*grid)
        draw(sheet)
        yield f"emfplus-brushes-{name}", picture(sheet)
