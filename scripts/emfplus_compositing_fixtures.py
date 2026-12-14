"""EMF+ fixtures for compositing: modes, qualities and alpha.

Most sheets are tables of colours over colours. Rows are painted first, and
each column is one rectangle over all of them, so that two hundred records
compare thousands of pairs.
"""

from emfplus_antialias_fixtures import EIGHT_ROWS, FOUR_ROWS, smooth
from emfplus_clipping_fixtures import Clips, curve, polygon
from emfplus_fixtures import COLORREF_BLUE, picture
from emfplus_shape_fixtures import BLACK, BLUE, GREEN, HALF_BLUE, HALF_RED, RED, star
from emfplus_text_fixtures import Sheet as TextSheet

from pillow_wmf.emf import fixed as gdi
from pillow_wmf.emfplus import Points
from pillow_wmf.emfplus.constants import (
    CombineMode,
    CompositingMode,
    CompositingQuality,
    DriverStringOption,
    LineJoin,
    TextRenderingHint,
)
from pillow_wmf.emfplus.drawing import DrawEllipse, DrawLines, FillEllipse, FillPolygon, FillRects
from pillow_wmf.emfplus.fixed import (
    BeginContainerNoParams,
    Clear,
    EndContainer,
    Restore,
    Save,
    SetClipRect,
    SetCompositingMode,
    SetCompositingQuality,
    SetTextContrast,
    SetTextRenderingHint,
)
from pillow_wmf.emfplus.regions import Region

OVER, COPY = (SetCompositingMode(mode=mode) for mode in CompositingMode)
PLAIN, GAMMA = (
    SetCompositingQuality(quality=q) for q in (CompositingQuality.DEFAULT, CompositingQuality.GAMMA_CORRECTED)
)


def argb(alpha, red, green, blue):
    return alpha << 24 | red << 16 | green << 8 | blue


def rect(color, x, y, width, height):
    return FillRects(color, ((x, y, width, height),), compressed=True, color_brush=True)


def levels(index, count):
    """Three channels that each pass through all levels, but apart."""
    level = index * 255 // (count - 1)
    return level, 255 - level, index * 97 % 256


def table(sheet, left, width, colors, *, alphas=None, rows=64):
    """Rows of ``alphas`` from left on, opaque without them, and columns of colours over them."""
    height = 128 // rows
    sheet.add(COPY)
    for index in range(rows):
        alpha = 255 if alphas is None else alphas[index % len(alphas)]
        sheet.add(rect(argb(alpha, *levels(index, rows)), left, index * height, width, height))
    sheet.add(OVER)
    step = width // len(colors)
    for index, color in enumerate(colors):
        sheet.add(rect(color, left + index * step, 0, step, 128))


def gamma(sheet):
    """Colours of 64 alphas over 64 opaque ones."""
    colors = [argb(index * 255 // 63, *levels((index * 29 + 7) % 64, 64)) for index in range(64)]
    sheet.add(GAMMA)
    table(sheet, 0, 128, colors)


def plain(sheet):
    """The same without gamma correction, by each of the qualities that have none."""
    colors = [argb(index * 255 // 63, *levels((index * 29 + 7) % 64, 64)) for index in range(64)]
    for index, quality in enumerate((0, 1, 4, 5)):
        sheet.add(SetCompositingQuality(quality=quality))
        table(sheet, 32 * index, 32, colors[index::4])


def translucent(sheet):
    """Colours over translucent pixels, without gamma correction and with it."""
    alphas = [0, 1, 2, 3, 5, 9, 16, 31, 64, 100, 127, 128, 160, 200, 233, 254]
    colors = [
        argb(alpha, *levels((index * 11 + 3) % 32, 32))
        for index, alpha in enumerate([*range(0, 8), *range(15, 256, 10)])
    ]
    for index, quality in enumerate((PLAIN, GAMMA)):
        sheet.add(quality)
        table(sheet, 64 * index, 64, colors[:32], alphas=alphas)


def scene(sheet, x, y, size):
    """Something of everything: fills, thin and wide strokes, alone and over one another."""
    points = [(x + size * u, y + size * v) for u, v in ((0.08, 0.1), (0.9, 0.31), (0.4, 0.93))]
    return (
        rect(0xFFE0C040, int(x), int(y + size * 0.4), int(size), int(size * 0.2)),
        FillPolygon(HALF_RED, Points.floats(points), color_brush=True),
        FillEllipse(GREEN, (x + size * 0.45, y + size * 0.4, size * 0.4, size * 0.45), color_brush=True),
        DrawLines(Points.floats(points[::-1]), pen=sheet.pen(1.0, BLACK)),
        DrawLines(
            Points.floats([(x + size * 0.1, y + size * 0.8), (x + size * 0.93, y + size * 0.14)]),
            pen=sheet.pen(1.0, HALF_BLUE),
        ),
        DrawEllipse(
            (x + size * 0.15, y + size * 0.2, size * 0.5, size * 0.6),
            pen=sheet.pen(size * 0.12, 0xA000A0FF, join=LineJoin.ROUND),
        ),
    )


def modes(sheet):
    """Both modes and a number that is neither, in every quality, with and without anti-aliasing."""
    for x, y, quality, (mode, smoothing) in sheet.cells(
        (0, 1, 2, 3, 4, 200), [(mode, smoothing) for smoothing in (0, FOUR_ROWS, EIGHT_ROWS) for mode in (0, 1, 2)][:9]
    ):
        size = 128 / 9
        sheet.cell(
            SetCompositingMode(mode=mode),
            SetCompositingQuality(quality=quality),
            smooth(smoothing),
            *scene(sheet, x, y, size),
        )


def coverage(sheet):
    """Parts of pixels in opaque and translucent colours, over opaque and over translucent stripes."""
    for x, y, (quality, mode), (smoothing, under) in sheet.cells(
        ((PLAIN, OVER), (GAMMA, OVER), (GAMMA, COPY), (PLAIN, COPY)),
        [(smoothing, under) for under in (255, 90) for smoothing in (FOUR_ROWS, EIGHT_ROWS)],
    ):
        stripes = [rect(argb(under, *levels(i, 8)), int(x), int(y) + 4 * i, 32, 4) for i in range(8)]
        fans = [
            FillPolygon(
                color,
                Points.floats([(x + 1.1 + by, y + 1), (x + 8.3 + by, y + 30.7), (x + 2.2 + by, y + 31)]),
                color_brush=True,
            )
            for by, color in ((0, BLACK), (7.1, RED), (14.3, 0x80FFFFFF), (21.2, 0x2000A0FF))
        ]
        sheet.cell(COPY, *stripes, quality, mode, smooth(smoothing), *fans)


def copies(sheet):
    """``SourceCopy`` and a translucent ``Clear`` in clips, states and containers, and drawing over what they leave."""
    for x, y, column, row in sheet.cells(range(4), range(4)):
        cell = SetClipRect((x, y, 32, 32), combine=CombineMode.REPLACE)
        shape = sheet.by_path(polygon(star(x + 16, y + 16, 15.4)), CombineMode.INTERSECT)
        hole = SetClipRect((x + 10.2, y + 9.4, 9, 12), combine=CombineMode.EXCLUDE)
        color = (0x00FFFFFF, 0x40FF0000, 0xC000FF40, 0x010000FF)[column]
        ellipse = FillEllipse(color, (x + 2.3, y + 3.1, 25.4, 22.7), color_brush=True)
        records = [
            (cell, shape, Clear(color)),
            (cell, COPY, sheet.filled(Region.path(curve(x + 2, y + 2, 26.0)), color), OVER, ellipse),
            (cell, hole, Clear(0x60FFFF00), COPY, smooth(FOUR_ROWS), ellipse),
            (cell, COPY, Save(0), OVER, Restore(0), ellipse, BeginContainerNoParams(1), ellipse, EndContainer(1)),
        ][row]
        line = [(x + 1.5, y + 29.2), (x + 30.2, y + 5.4)]
        after = [
            OVER,
            (PLAIN, GAMMA)[column % 2],
            DrawLines(Points.floats(line), pen=sheet.pen(3.0, HALF_BLUE)),
            DrawLines(Points.floats([(v - y + x, u - x + y) for u, v in line]), pen=sheet.pen(1.0, BLUE)),
        ]
        sheet.cell(*records, *after)
    # What GDI draws is opaque, whatever was there.
    sheet.get_dc(gdi.CreateBrushIndirect(1, 0, COLORREF_BLUE, 0), gdi.SelectObject(1), gdi.Rectangle(4, 12, 124, 18))


def text(sheet):
    """Every kind of text, where smoothing cannot show.

    All sides of the glyphs are on whole pixels: 50 units of the font are one
    or two. ClearType filters across them, so clips leave those sides out.
    """
    sheet.font(20.0), sheet.font(40.0)
    sheet.add(COPY)
    for y in range(128):
        size = 16 if y < 64 else 32
        translucent = argb((3, 9, 1, 30, 100, 17, 5, 200)[y % 8], *levels(y * 37 % 64, 64))
        opaque = argb(255, *levels(y * 11 % 64, 64))
        for color, first in (opaque, 0), (translucent, size):
            rects = tuple((x, y, size, 1) for x in range(first, 128, 2 * size))
            sheet.add(FillRects(color, rects, compressed=True, color_brush=True))
    ways = [(PLAIN, OVER), (GAMMA, OVER), (GAMMA, COPY), (PLAIN, COPY)]
    for index in range(32):
        x, y = index % 8 * 16, index // 8 * 16
        hint = (TextRenderingHint.SINGLE_BIT_PER_PIXEL, TextRenderingHint.ANTIALIAS)[index // 8 % 2]
        color = (0xFF2060A0, 0x60F0A020)[index // 16]
        clip = [SetClipRect((x, y, 16, 16), combine=CombineMode.REPLACE)]
        if index % 8 // 2 == 3:
            # GDI+ then looks for runs of pixels, as the text is not wholly visible.
            clip = [SetClipRect((x + 4, y, 12, 16), combine=CombineMode.REPLACE)]
            clip.append(SetClipRect((x + 9, y + 11, 2, 2), combine=CombineMode.EXCLUDE))
        sheet.add(Save(0), *clip, *ways[index % 8 // 2], SetTextRenderingHint(hint=hint))
        # The box of the second glyph reaches over the first one.
        sheet.text("AB", (x + 2, y + 15), 20.0, options=DriverStringOption.CMAP_LOOKUP, step=(7, -5), color=color)
        sheet.add(Restore(0))
    for index in range(8):
        x, y = index % 4 * 32, 64 + index // 4 * 32
        inside = (8, 2, 4, 28), (8, 23, 16, 6), (17, 4, 8, 16), (29, 0, 3, 32)
        clip = [
            SetClipRect((x + u, y + v, *size), combine=CombineMode.UNION if at else CombineMode.REPLACE)
            for at, (u, v, *size) in enumerate(inside)
        ]
        color = (0xFF2060A0, 0x60F0A020)[index % 4 // 2]
        hint = SetTextRenderingHint(hint=TextRenderingHint.CLEAR_TYPE_GRID_FIT)
        sheet.add(
            Save(0), *clip, hint, (PLAIN, GAMMA)[index // 4], SetTextContrast(contrast=4 + 5 * (index // 4)), OVER
        )
        sheet.text("A", (x + 4, y + 30), 40.0, color=color)
        # GDI+ refuses to copy ClearType, also where the glyphs are too large for it.
        sheet.add(COPY)
        sheet.text("A", (x + 4, y + 30), 40.0, color=RED)
        sheet.text("A", (x - 150, y + 150), 900.0, color=RED)
        sheet.add(Restore(0))


SHEETS = {
    "gamma": (gamma, (1, 1)),
    "plain": (plain, (1, 1)),
    "translucent": (translucent, (1, 1)),
    "modes": (modes, (6, 9)),
    "coverage": (coverage, (4, 4)),
    "copies": (copies, (4, 4)),
    "text": (text, None),
}


def cases():
    for name, (draw, grid) in SHEETS.items():
        sheet = Clips(*grid) if grid else TextSheet()
        draw(sheet)
        yield f"emfplus-compositing-{name}", picture(sheet)
