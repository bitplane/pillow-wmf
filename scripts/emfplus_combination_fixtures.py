"""EMF+ values that are each on other sheets, but not together, one combination per small cell.

``emf_cases`` has a sheet for GDI, of bitmaps whose first row is the top one in copies that aren't stretched.
"""

from io import BytesIO

from combination_fixtures import header_dib, stretch_dib, transfer, whole
from emf_drawing import Drawing
from emf_feature_fixtures import BS_SOLID, PS_NULL, SRCCOPY
from emfplus_antialias_fixtures import FOUR_ROWS, smooth
from emfplus_brush_fixtures import COLORS, MANY, SOFT, THREE, Brushes, oval, picture_of, shaded, turned
from emfplus_fixtures import picture
from emfplus_image_fixtures import (
    FILES,
    HEIGHT,
    LOSSY_FILES,
    NESTED,
    WIDTH,
    Sheet,
    embedded,
    icon,
    icon_dib,
    packed,
    placeable_wmf,
    plain_emf,
    plus_emf,
)
from emfplus_shape_fixtures import BLUE, RED
from PIL import Image

from pillow_wmf.emf import fixed
from pillow_wmf.emfplus import Points
from pillow_wmf.emfplus.brushes import BlendFactors, HatchBrush, LinearGradientBrush, TextureBrush
from pillow_wmf.emfplus.constants import (
    HatchStyle,
    LineStyle,
    MetafileType,
    PenAlignment,
    PixelFormat,
    PixelOffsetMode,
    SmoothingMode,
    WrapMode,
)
from pillow_wmf.emfplus.constants import InterpolationMode as Mode
from pillow_wmf.emfplus.drawing import DrawEllipse, DrawLines
from pillow_wmf.emfplus.images import Bitmap, MetafileImage
from pillow_wmf.emfplus.objects import ImageAttributes

HILL = BlendFactors((0.0, 0.4, 1.0), (0.1, 1.0, 0.3))

# Gradients

LINEAR = (
    {"vertical_blend": SOFT},
    {"vertical_blend": HILL, "horizontal_blend": SOFT},
    {"vertical_blend": SOFT, "horizontal_blend": HILL},
    {"preset_colors": THREE},
    {"preset_colors": MANY},
    {"preset_colors": MANY, "vertical_blend": SOFT},
    {"preset_colors": THREE, "horizontal_blend": HILL},
    {"horizontal_blend": SOFT},
)


def linear_gradients(sheet):
    """Every wrap mode with each blend, upright and then turned, of which one has gamma correction."""
    for x, y, column, row in sheet.cells(range(8), range(10)):
        wrap, turn = WrapMode(row // 2), row % 2
        transform = turned(37.5, x + 2, y + 1) if turn else (1.0, 0.0, 0.0, 1.0, x + 2, y + 1)
        brush = LinearGradientBrush.create(
            (0.0, 0.0, 6.7, 5.3), 0xFFFF2000, 0x900040FF, wrap_mode=wrap, transform=transform,
            gamma_corrected=(column + turn) % 2 == 1, **LINEAR[column],
        )  # fmt: skip
        sheet.add(sheet.rect(brush, (x, y, 15, 12)))


FOCUS = (0.5, 0.3)
PATH = (
    {"preset_colors": THREE},
    {"preset_colors": MANY},
    {"blend": SOFT},
    {"blend": HILL},
    {"focus_scales": FOCUS},
    {"focus_scales": FOCUS, "blend": HILL},
    {"focus_scales": FOCUS, "preset_colors": THREE},
    {"focus_scales": (0.0, 0.7), "preset_colors": MANY},
)


def path_gradients(sheet):
    """Every wrap mode with each blend, plain and then scaled, of which one has gamma correction."""
    for x, y, column, row in sheet.cells(range(8), range(10)):
        wrap, scaled = WrapMode(row // 2), row % 2
        transform = (0.8, 0.0, 0.0, 1.3, x + 2, y + 1) if scaled else (1.0, 0.0, 0.0, 1.0, x + 1, y + 1)
        corners = [(0.2, 0.1), (6.3, 0.4), (5.1, 6.2), (1.7, 5.6)] if column % 2 else oval(0.3, 0.2, 6.4, 5.3)
        colors = COLORS if column in (2, 5) else COLORS[:1]
        brush = shaded(
            corners, (3.1, 2.7), colors, wrap=wrap, inner=0xFFFFFF80, transform=transform,
            gamma_corrected=(column // 2 + scaled) % 2 == 1, **PATH[column],
        )  # fmt: skip
        sheet.add(sheet.rect(brush, (x, y, 15, 12)))


# Pens


def pens(sheet):
    """Dashes of each kind of brush: thin, thick, smooth, and inside of the outline."""
    brushes = (
        lambda x, y: HatchBrush(HatchStyle.DIAGONAL_CROSS, RED, 0xFFC0E0FF),
        lambda x, y: LinearGradientBrush.create((x, y, 9.0, 7.0), RED, BLUE, preset_colors=THREE),
        lambda x, y: shaded(oval(x, y, 15, 15), (x + 7, y + 8), COLORS[:1], wrap=WrapMode.TILE, inner=0xFFFFC000),
        lambda x, y: TextureBrush(WrapMode.TILE_FLIP_XY, picture_of(5, 4)),
    )
    styles = LineStyle.DOT, LineStyle.DASH_DOT, LineStyle.DASH_DOT_DOT, LineStyle.CUSTOM
    ways = (
        (1.0, PenAlignment.CENTER, SmoothingMode.NONE),
        (3.3, PenAlignment.CENTER, SmoothingMode.NONE),
        (2.6, PenAlignment.CENTER, FOUR_ROWS),
        (2.0, PenAlignment.INSET, SmoothingMode.NONE),
    )
    for x, y, column, row in sheet.cells(range(8), range(8)):
        style, (width, alignment, mode) = styles[column % 4], ways[row % 4]
        brush = brushes[column // 4 + row // 4 * 2](x, y)
        dashes = (2.0, 0.7, 0.5, 1.2) if style == LineStyle.CUSTOM else None
        pen = sheet.stroke(brush, width, line_style=style, dash_pattern=dashes, alignment=alignment)
        sheet.add(smooth(mode))
        if alignment == PenAlignment.INSET:
            sheet.add(DrawEllipse((x + 1.2, y + 1.4, 13.0, 12.6), pen=pen))
        else:
            corners = (x + 2.3, y + 2.1), (x + 13.2, y + 3.4), (x + 11.6, y + 13.3), (x + 3.1, y + 11.8)
            sheet.add(DrawLines(Points.floats(corners), pen=pen, closed=True))


# Images


def pairs(images):
    """A row for each image, larger than its cell shows, with every filter, wrap mode and offset."""
    sheet = Sheet()
    attributes = [sheet.writer.define(48 + wrap, ImageAttributes(wrap, 0x80704020)) for wrap in WrapMode]
    images = list(images)
    height = 128 // len(images)
    for row, (image, (width, tall)) in enumerate(images):
        slot = sheet.writer.define(row, image)
        source = (-0.3 * width, -0.25 * tall, 1.7 * width, 1.6 * tall)
        for column, mode in enumerate(Mode):
            x, y = column * 16, row * height
            half = (column + row // 2) % 2 == 0
            sheet.mode(mode, PixelOffsetMode.HALF if half else PixelOffsetMode.HIGH_SPEED)
            place = x + 0.7, y + 0.4, 14.6, height - 0.8
            sheet.image(slot, source, place, attributes=attributes[(column + row) % 5])
    return sheet.finished()


def formats():
    """CMYK comes first, as nothing shows of it but that the others follow. We draw 16-bit greys, unlike GDI+."""
    for pixel_format in sorted(PixelFormat, key=lambda value: value != PixelFormat.CMYK_32BPP):
        if pixel_format not in (PixelFormat.UNDEFINED, PixelFormat.GRAYSCALE_16BPP):
            yield packed(5, 4, pixel_format), (5, 4)


def kinds():
    files = FILES["bmp-24"], FILES["gif"], FILES["rgba"], FILES["tiff-rgb"]
    for data in (*files, icon([(WIDTH, HEIGHT, icon_dib(WIDTH, HEIGHT, 32))])):
        yield Bitmap.from_file(data), (WIDTH, HEIGHT)
    data = LOSSY_FILES["jpeg-444"]
    yield Bitmap.from_file(data), Image.open(BytesIO(data)).size
    placeable = placeable_wmf((0, 0, *NESTED))
    for data in (plain_emf().to_bytes(), placeable):
        yield Bitmap.from_file(data), NESTED
    for metafile in (placeable, plain_emf(), plus_emf(), plus_emf(dual=True)):
        yield embedded(metafile), NESTED
    yield MetafileImage(MetafileType.WMF, placeable[22:]), NESTED


def cases():
    for name, draw, grid in (
        ("linear-gradients", linear_gradients, (8, 10)),
        ("path-gradients", path_gradients, (8, 10)),
        ("pens", pens, (8, 8)),
    ):
        sheet = Brushes(*grid)
        draw(sheet)
        yield f"emfplus-combined-{name}", picture(sheet)
    yield "emfplus-combined-pixel-formats", pairs(formats())
    yield "emfplus-combined-images", pairs(kinds())


# Bitmaps in GDI

# The first row and the number of rows, of a bitmap that has eight.
ROWS = (0, 8), (3, 5), (1, 5), (0, 9), (0, 12), (1, 8), (3, 9), (6, 11)


def top_down(d):
    """A row for each record and depth, of copies that end before, at and after the last row of the bitmap."""
    d.brush(BS_SOLID, 0xC0E0C0)
    d.pen(PS_NULL, 0, 0)
    d.add(whole(), fixed.SetTextColor(0x202080), fixed.SetBkColor(0x60E0F0), fixed.SetStretchBltMode(3))
    color, indexed, mono = (header_dib(40, depth, top_down=True) for depth in (24, 8, 1))

    def copied(name):
        return lambda source, place, crop: transfer(name, source, place, crop, rop=SRCCOPY)

    lines = (
        (stretch_dib, color),
        (stretch_dib, indexed),
        (stretch_dib, mono),
        (stretch_dib, header_dib(40, 24)),
        (copied("BitBlt"), color),
        (copied("BitBlt"), mono),
        (copied("StretchBlt"), color),
        (copied("StretchBlt"), mono),
    )
    for line, (draw, source) in enumerate(lines):
        for column, (first, count) in enumerate(ROWS):
            d.add(draw(source, (column * 16 + 1, line * 16 + 1, 8, count), (0, first, 8, count)))


def emf_cases():
    d = Drawing(128)
    top_down(d)
    yield "emf-combined-top-down", d.metafile()
