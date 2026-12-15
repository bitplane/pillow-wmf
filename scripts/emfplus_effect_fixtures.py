"""EMF+ fixtures for image effects: grids of small images, drawn pixel for pixel.

Effects with a table for each channel get an image with all 256 values, so
that every cell shows a whole table.
"""

from itertools import product
from math import hypot

from emfplus_fixtures import picture
from emfplus_image_fixtures import HEIGHT, NO_OBJECT, WIDTH, argb, gif, opaque, png, sample, tiff

from pillow_wmf.emfplus import Points, Writer, effects
from pillow_wmf.emfplus.constants import InterpolationMode, PixelFormat, PixelOffsetMode, UnitType, WrapMode
from pillow_wmf.emfplus.drawing import DrawImage, DrawImagePoints, FillRects
from pillow_wmf.emfplus.fixed import SetInterpolationMode, SetPixelOffsetMode, SetWorldTransform
from pillow_wmf.emfplus.images import Bitmap, Palette
from pillow_wmf.emfplus.objects import ImageAttributes
from pillow_wmf.emfplus.records import UnknownRecord
from pillow_wmf.emfplus.system import SerializableObject

YELLOW = 0xFFFFE000


def grays(x, y, *_):
    return (16 * y + x,) * 3 + (255,)


def colors(x, y, *_):
    """Hues from left to right, and from bright to dark, with greys and the values next to each limit."""
    levels = (0, 1, 43, 85, 127, 128, 170, 212, 254, 255)
    index = 16 * y + x
    if index >= 216:
        return *(levels[(index + step) % 10] for step in (0, 3, 7)), 255
    return index % 6 * 51, index // 6 % 6 * 51, index // 36 * 51, 255 if index % 5 else 100


class Sheet(Writer):
    """Draws parts of one image at a time, each with an effect before it."""

    def __init__(self, *images, background=True):
        super().__init__()
        if background:
            self.add(FillRects(YELLOW, ((0, 0, 128, 64), (40, 64, 50, 64)), color_brush=True))
        for index, image in enumerate(images):
            self.define(index, image)

    def effect(self, value):
        self.add(SerializableObject.create(value) if isinstance(value, effects.Effect) else value)

    def image(self, box, at, *, image=0, effect=True, size=None, attributes=NO_OBJECT):
        """``box`` is a source rectangle. It goes to its own size at ``at``, or to ``size``."""
        (x, y), (width, height) = at, size or box[2:]
        points = Points.floats([(x, y), (x + width, y), (x, y + height)])
        self.add(DrawImagePoints(attributes, UnitType.PIXEL, box, points, image=image, effect=effect))


def tables(values):
    """One effect in each of 64 cells."""
    sheet = Sheet(argb(16, 16, grays), background=False)
    for index, value in enumerate(values):
        sheet.effect(value)
        sheet.image((0, 0, 16, 16), (index % 8 * 16, index // 8 * 16))
    return picture(sheet)


def brightness_contrast():
    return tables(
        effects.BrightnessContrast(*pair)
        for pair in product((-255, -100, -1, 0, 1, 37, 128, 255), (-100, -50, -7, 0, 1, 33, 99, 100))
    )


def levels():
    """Also with the shadow lighter than the highlight, or equal."""
    ends = (100, 0), (100, 30), (63, 12), (20, 80), (50, 50), (49, 49), (0, 0), (0, 100)
    return tables(
        effects.Levels(highlight, midtone, shadow)
        for (highlight, shadow), midtone in product(ends, (-100, -80, -33, 0, 1, 49, 90, 100))
    )


def color_curves():
    """Each adjustment with small, large and refused values, on all channels and on one."""
    intensities = {
        0: (-256, -40, 17, 130, 256, 257),
        1: (-256, -40, 17, 130, 256, -257),
        2: (-100, -41, 8, 63, 100, 101),
        3: (-100, -41, 8, 63, 100, -101),
        4: (-100, -41, 8, 63, 100, 101),
        5: (-100, -41, 8, 63, 100, 101),
        6: (0, 1, 100, 200, 254, 256),
        7: (0, 1, 100, 200, 254, 255),
    }
    return tables(
        effects.ColorCurve(adjustment, channel, intensity)
        for adjustment, values in intensities.items()
        for channel, intensity in zip((0, 0, 0, 0, 0, 0, adjustment % 3 + 1, 9), (*values, *values[2:4]), strict=True)
    )


def color_changes():
    """Colour balance, hue, saturation and lightness, and tint."""
    sheet = Sheet(argb(16, 16, colors), argb(16, 16, grays))
    values = [
        *(effects.ColorBalance(*balance) for balance in ((-100, 0, 100), (33, -7, 1), (0, 0, 0), (99, 50, -50))),
        *(
            effects.HueSaturationLightness(*change)
            for change in (
                *((0, 0, 0), (-180, 0, 0), (180, 0, 0), (-1, 0, 0), (60, 0, 0), (121, 0, 0), (0, -100, 0), (0, 100, 0)),
                *(
                    (0, -33, 0),
                    (0, 57, 0),
                    (0, 0, -100),
                    (0, 0, 100),
                    (0, 0, 21),
                    (0, 0, -40),
                    (33, 44, 5),
                    (-77, -8, 9),
                ),
            )
        ),
        *(
            effects.Tint(*tint)
            for tint in (
                *((0, 0), (0, 100), (0, -100), (60, 50), (-60, 50), (120, 100), (180, 33), (-180, -20)),
                *((-90, 100), (30, 1), (77, -60), (150, 80)),
            )
        ),
        # GDI+ takes the parameters before the first bad one, and the defaults for the rest.
        effects.ColorBalance(50, 200, 50),
        effects.HueSaturationLightness(90, 50, 101),
        effects.Tint(90, 200),
        effects.Tint(200, 90),
    ]
    values += [effects.BrightnessContrast(40, 200), effects.Levels(50, -101, 20), effects.Levels(101, 0, 20)]
    for index, value in enumerate(values):
        sheet.effect(value)
        sheet.image((0, 0, 16, 16), (index % 8 * 16, index // 8 * 16), image=int(index in (2, 3, 32, *range(36, 64))))
    return picture(sheet)


def stored(pixel_format, data, size, palette=None):
    return Bitmap.create(*size, pixel_format, data, palette)


def matrix(*rows):
    return effects.ColorMatrix(tuple(float(value) for row in rows for value in row))


def formats():
    """Matrices and tables on every pixel format, as each is converted for them in its own way."""
    size = 12, 10
    pixels = [sample(x, y, *size) for y in range(size[1]) for x in range(size[0])]
    flat = [pixel[:3] for pixel in pixels]
    five = [sum(value >> 3 << shift for value, shift in zip(pixel, (0, 5, 10), strict=True)) for pixel in flat]

    def packed(values, width):
        step = size[0]
        rows = (values[at : at + step] for at in range(0, len(values), step))
        return b"".join(b"".join(value.to_bytes(width, "little") for value in row).ljust(-(-step * width // 4) * 4, b"\0")
                        for row in rows)  # fmt: skip

    def wide(values):
        return b"".join(min(value * 33, 0x2100).to_bytes(2, "little") for pixel in values for value in pixel)

    palette = Palette(tuple(int.from_bytes(bytes(pixel), "little") for pixel in pixels))
    whole = [int.from_bytes(bytes(pixel), "little") for pixel in pixels]
    images = (
        stored(PixelFormat.ARGB_32BPP, packed(whole, 4), size),
        stored(PixelFormat.PARGB_32BPP, packed(whole, 4), size),
        stored(PixelFormat.RGB_32BPP, packed(whole, 4), size),
        stored(PixelFormat.RGB_24BPP, packed([value & 0xFFFFFF for value in whole], 3), size),
        stored(PixelFormat.ARGB1555_16BPP, packed([v | (x % 3 > 0) << 15 for x, v in enumerate(five)], 2), size),
        stored(PixelFormat.RGB555_16BPP, packed(five, 2), size),
        stored(PixelFormat.INDEXED_8BPP, packed(list(range(len(pixels))), 1), size, palette),
        stored(PixelFormat.ARGB_64BPP, wide(pixels), size),
        stored(PixelFormat.PARGB_64BPP, wide(pixels), size),
    )
    sheet = Sheet(*images)
    up, down = bytes(range(256)), bytes(range(255, -1, -1))
    unit = [[float(row == column) for column in range(5)] for row in range(5)]
    swap = matrix((0, 0, 1, 0, 0), (0.5, 1, 0, 0.1, 0), (1, 0, 0, 0, 0), (0, 0, 0, 0.75, 0), (0.1, -0.2, 0, 0.3, 1))
    values = (
        matrix(*unit),
        swap,
        matrix(*([0.3] * 3 + [0, 0],) * 3, (9, 0, -1, 0, 0), (float("nan"), 1e30, -1e30, 1, 0)),
        effects.ColorLookupTable(up, up, up, up),
        effects.ColorLookupTable(down, up, bytes(value * 7 % 256 for value in range(256)), up),
        effects.ColorLookupTable(up, up, up, bytes(160 - value // 2 for value in range(256))),
        effects.Tint(120, 60),
        effects.Blur(1.5, 0),
        effects.BrightnessContrast(20, 10),
        effects.HueSaturationLightness(20, 10, 0),
    )
    for (column, effect), row in product(enumerate(values), range(len(images))):
        sheet.effect(effect)
        sheet.image((0, 0, *size), (2 + 12.5 * column // 1, 2 + 14 * row), image=row)
    return picture(sheet)


def spots(x, y, width, height):
    """Single pixels, an edge, and soft colours with alpha."""
    if x == width // 2:
        return 0, 0, 0, 255
    if (x + 2 * y) % 11 == 0:
        return 255, 255 * (y % 2), 0, 255
    return 250 - 5 * x % 256, 7 * y % 256, 255 * (x > width // 2), 255 if y > height // 3 else 90 + 9 * x % 160


BLURS = (
    (0.0, 0.3, 1.0, 2.6, 7.0, 10.0, 19.9),
    (20.0, 25.5, 39.9, 40.0, 81.0, 200.0, 256.0),
)


def blurs():
    """Radii up to the largest, which work on fewer pixels, with and without a wider edge."""
    sheet = Sheet(argb(17, 14, spots), argb(3, 14, spots), argb(40, 5, spots))
    for row, (radii, expand) in enumerate(product(BLURS, (0, 1))):
        for column, radius in enumerate(radii):
            sheet.effect(effects.Blur(radius, expand))
            sheet.image((0, 0, 17, 14), (18 * column, 15 * row))
    for column, (radius, expand) in enumerate(((1.0, 0), (5.0, 1), (25.0, 0), (90.0, 1))):
        sheet.effect(effects.Blur(radius, expand))
        sheet.image((-3, -3, 10, 20), (12 * column, 61), image=1)
        sheet.effect(effects.Blur(radius, expand))
        sheet.image((0, 0, 40, 5), (2 + 42 * (column % 3), 84 + 7 * (column // 3)), image=2)
    # Parts of the image, whose edges count as those of the whole, unless they grow.
    for column, (radius, expand) in enumerate(((2.0, 0), (2.0, 1), (2.0, 7), (22.0, 1), (6.0, -1), (300.0, 1))):
        sheet.effect(effects.Blur(radius, expand))
        sheet.image((4, 3, 9, 8), (50 + 13 * column, 64))
        sheet.effect(effects.Blur(radius, expand))
        sheet.image((-5, -4, 21, 24), (21 * column, 100))
    return picture(sheet)


def soft(x, y, *_):
    """Values from the middle, which can move in both directions, and an alpha below some of them."""
    wave = (0, 9, 25, 60, 25, 9)[(x + y // 3) % 6]
    return 90 + wave, 150 - 2 * wave, 70 + 6 * x + wave, 255 if y < 9 else 120 + 3 * x


def sharpened():
    sheet = Sheet(argb(17, 14, soft), argb(16, 16, colors))
    for row, amount in enumerate((0.0, 1.0, 35.0, 77.7, 100.0)):
        for column, radius in enumerate((0.0, 0.7, 2.0, 5.5, 21.0, 100.0, 256.0)):
            sheet.effect(effects.Sharpen(radius, amount))
            sheet.image((0, 0, 17, 14), (18 * column, 15 * row))
    for column, (radius, amount) in enumerate(((1.0, 50.0), (3.0, 101.0), (-1.0, 5.0), (4.0, 90.0), (257.0, 1.0))):
        sheet.effect(effects.Sharpen(radius, amount))
        sheet.image((0, 0, 16, 16), (18 * column, 78), image=1)
        sheet.effect(effects.Sharpen(radius, amount))
        sheet.image((3, 2, 12, 9), (18 * column, 98))
    return picture(sheet)


def eye(center, radius, *, pupil=(30, 25, 210), glint=None, skin=(150, 170, 220)):
    """A red pupil in an iris, with a reflection."""

    def color(x, y, *_):
        distance = hypot(x - center[0], y - center[1])
        if glint and hypot(x - glint[0], y - glint[1]) < 2.1:
            return 240, 245, 250, 255
        shade = (3 * x + 5 * y) % 7
        if distance < radius:
            return *(min(value + shade * 4 + int(distance * 3), 255) for value in pupil), 255
        if distance < 1.7 * radius:
            return 90 + shade, 70 + 2 * shade, 60 + 3 * shade, 255
        return *(value - 2 * shade for value in skin), 255 if y > 1 else 0

    return color


def red_eyes():
    """Pupils in the middle and beside it, dark, light and overexposed, one after the other, and areas that miss."""
    size = 30, 30
    images = (
        argb(*size, eye((15, 15), 7)),
        argb(*size, eye((11, 17), 9, glint=(9, 14))),
        argb(*size, eye((15, 15), 5, pupil=(5, 2, 120))),
        argb(*size, eye((15, 15), 12, pupil=(190, 190, 200), glint=(17, 13))),
        argb(*size, eye((20, 9), 8, pupil=(60, 90, 230), skin=(60, 80, 200))),
        argb(*size, lambda x, y, *_: (40, 40, 40, 255)),
        argb(*size, opaque),
    )
    sheet = Sheet(*images)
    whole = (0, 0, *size)
    areas = (
        *(((index, (whole,))) for index in range(7)),
        (0, ((4, 4, 26, 27),)),
        (1, ((2, 6, 22, 28),)),
        (1, ((0, 0, 15, 30), (15, 0, 30, 30))),
        (3, ((5, 5, 25, 25), (0, 0, 12, 12))),
        (4, ((8, 0, 30, 20),)),
        (0, ((10, 10, 100, 100),)),
        (0, (whole, (30, 30, 40, 40))),
        (0, ((5, 5, 5, 9),)),
        (2, ((-9, -9, 22, 22),)),
    )
    for index, (image, boxes) in enumerate(areas):
        sheet.effect(effects.RedEyeCorrection(boxes))
        sheet.image(whole, (1 + 32 * (index % 4), 1 + 32 * (index // 4)), image=image)
    return picture(sheet)


def pale_eye(center, radius, *, glint=None, hole=0, ring=4):
    """An overexposed pupil: pale but slightly red, in a red ring, with a darker iris and skin around it.

    Pixels nearer than ``hole`` to the centre are transparent.
    """

    def color(x, y, *_):
        distance = hypot(x - center[0], y - center[1])
        shade = (3 * x + 5 * y) % 5
        if distance < hole:
            return 0, 0, 0, 0
        if glint and hypot(x - glint[0], y - glint[1]) < 2.1:
            return 255, 255, 255, 255
        if distance < radius:
            return 205 - shade, 207 - shade, 214 - shade, 255
        if distance < radius + ring:
            return 40 + shade, 30 + 2 * shade, 200 - 3 * shade, 255
        if distance < radius + ring + 4:
            return 60 + shade, 50 + shade, 40 + shade, 255
        return 150 - 2 * shade, 170 - 2 * shade, 220 - shade, 255

    return color


def red_eye_shapes():
    """Overexposed pupils of several sizes, with and without a reflection, and areas that GDI+ passes over.

    A red pupil in an area that is mostly black is left out: GDI+ leaves some of
    its measurements unset there, and draws what follows from memory.
    """
    size = 40, 40
    white = argb(*size, lambda x, y, *_: (255, 255, 255, 255) if x < 26 else (40, 30, 200, 255))
    images = (
        argb(*size, pale_eye((20, 20), 12)),
        argb(*size, pale_eye((20, 20), 12, glint=(21, 21))),
        argb(*size, pale_eye((19, 21), 11, glint=(13, 24), ring=6)),
        argb(*size, pale_eye((20, 20), 5, ring=3)),
        argb(*size, pale_eye((20, 20), 12, hole=12)),
        white,
    )
    sheet = Sheet(*images)
    whole = (0, 0, *size)
    areas = (
        (0, (whole,)),
        (1, (whole,)),
        (2, ((3, 5, 35, 37),)),
        (0, ((6, 18, 34, 23),)),
        (3, ((8, 8, 32, 32),)),
        (4, (whole,)),
        (5, ((0, 0, 24, 40), (20, 0, 40, 40))),
    )
    for index, (image, boxes) in enumerate(areas):
        sheet.effect(effects.RedEyeCorrection(boxes))
        sheet.image(whole, (1 + 42 * (index % 3), 1 + 42 * (index // 3)), image=image)
    return picture(sheet)


BLACK = 0, 0, 0, 255
PUPIL = 30, 20, 200, 255
SKIN = 150, 170, 220, 255
BLUE = 0xFF0000FF


def pupil(centre, radius, color=PUPIL, *, base=BLACK, glint=None, black=0):
    """A round pupil on ``base``, with a white pixel at ``glint``, and ``black`` columns of black on the left."""

    def pixel(x, y, *_):
        if (x, y) == glint:
            return 255, 255, 255, 255
        if x < black:
            return BLACK
        return color if hypot(x - centre[0], y - centre[1]) <= radius else base

    return pixel


def painted(*layers, base=SKIN):
    """``base``, and in each layer's box its colours from the outside in, as many of each as given."""
    pixels = {}
    for (left, top, right, bottom), counts in layers:
        middle_x, middle_y = left + right - 1, top + bottom - 1
        places = sorted(
            product(range(left, right), range(top, bottom)),
            key=lambda place: (-((2 * place[0] - middle_x) ** 2 + (2 * place[1] - middle_y) ** 2), place[1], place[0]),
        )
        pixels.update(zip(places, [color for color, count in counts for _ in range(count)], strict=True))
    return lambda x, y, *_: pixels.get((x, y), base)


def eye_sheet(cells, size=30):
    """Each cell: an image, its areas for one correction, and a blue line after it."""
    sheet = Sheet(*(argb(size, size, image) for image, _ in cells))
    for index, (_, boxes) in enumerate(cells):
        x, y = 1 + 32 * (index % 4), 1 + 32 * (index // 4)
        sheet.effect(effects.RedEyeCorrection(boxes))
        sheet.image((0, 0, size, size), (x, y), image=index)
        sheet.add(FillRects(BLUE, ((x, y + size, size, 1),), color_brush=True))
    return picture(sheet)


def red_eye_black():
    """Black (level 0 without red: also pure red and the darkest blues) around red pupils, where GDI+ needs no level it leaves unset.

    GDI+ sets the levels that 30% and 70% of an area are darker than only
    where fewer of its pixels are black. A later area keeps those of the one
    before. The right half of the cells with two areas starts from the left one's.
    """
    whole, left, right = (0, 0, 30, 30), (0, 0, 15, 30), (17, 10, 27, 20)
    eye = left, ((SKIN, 421), (PUPIL, 29))
    pale = left, (((230, 230, 240, 255), 421), (PUPIL, 29))

    def two(first, black, inside=20, glint=0):
        rest = 100 - black - inside - glint
        layer = right, ((BLACK, black), (SKIN, rest), (PUPIL, inside), ((255, 255, 255, 255), glint))
        return painted(first, layer), (left, right)

    cells = (
        (pupil((15, 15), 7, base=(0, 1, 0, 255)), (whole,)),
        (pupil((15, 15), 7, base=(3, 0, 0, 255)), (whole,)),
        (pupil((15, 15), 9), ((6, 6, 24, 24),)),
        (pupil((15, 15), 8, (0, 0, 255, 255), base=SKIN), (whole,)),
        (pupil((15, 15), 3, (0, 0, 255, 255), base=SKIN), ((10, 10, 21, 21),)),
        (painted((whole, ((BLACK, 270), ((60, 60, 60, 255), 570), (PUPIL, 60)))), (whole,)),
        (pupil((24, 15), 5, base=SKIN, black=14), (whole,)),
        (pupil((24, 24), 4), (whole,)),
        (pupil((15, 15), 7, (20, 120, 30, 255)), (whole,)),
        two(eye, 30),
        two(eye, 31),
        two(eye, 70),
        two(eye, 71, 19),
        two(eye, 75, glint=1),
        two(pale, 75, glint=1),
        (painted((whole, ((BLACK, 261), ((0, 1, 0, 255), 270), (SKIN, 309), (PUPIL, 60)))), (whole,)),
    )
    return eye_sheet(cells)


def red_eye_memory():
    """Red pupils on black, where GDI+ reads levels that it never set, after corrections that set known ones.

    A probe for what GDI+'s memory holds: it is not a reference.
    """
    whole = 0, 0, 30, 30

    def grays(dark, light):
        """A red fifth, then two greys: the levels are below the first grey and below the second."""
        return painted((whole, (((light,) * 3 + (255,), 360), ((dark,) * 3 + (255,), 360), (PUPIL, 180)))), (whole,)

    black = pupil((15, 15), 7), (whole,)
    known = {
        "A": (pupil((15, 15), 7, base=(0, 1, 0, 255)), (whole,)),  # Levels 0 and 0.
        "B": grays(60, 90),  # 59 and 89.
        "C": grays(60, 110),  # 59 and 109.
        "D": (pupil((15, 15), 5, base=(151, 151, 151, 255)), (whole,)),  # 150 and 150.
    }
    red = pupil((15, 15), 3, (0, 0, 255, 255), base=SKIN), ((11, 11, 20, 20),)
    dim = (lambda *_: (0, 0, 90, 255)), ((11, 11, 19, 19),)
    order = (black, "A", black, "B", black, "C", black, black, "D", black, "A", red, "D", red, "B", dim)
    return eye_sheet([known.get(cell, cell) if isinstance(cell, str) else cell for cell in order])


def limits():
    """Colour curves of unknown adjustments, blurs much wider than tiny images, and tables for alpha.

    The tables for alpha are on image files whose decoders may give GDI+ pixels
    without alpha: a PNG without alpha, a GIF and a TIFF without a mask.
    """
    sheet = Sheet(argb(16, 16, grays), argb(1, 2, opaque), argb(3, 1, opaque), argb(9, 1, opaque), background=False)
    curves = (
        effects.ColorCurve(8, 0, 50),
        effects.ColorCurve(9, 1, -50),
        effects.ColorCurve(0xFFFFFFFF, 0, 100),
        effects.ColorCurve(5, 0, 100),
        effects.ColorCurve(5, 0, -100),
        effects.ColorCurve(2, 0, 100),
        effects.ColorCurve(3, 0, -100),
        effects.ColorCurve(4, 0, 100),
    )
    for index, value in enumerate(curves):
        sheet.effect(value)
        sheet.image((0, 0, 16, 16), (index * 16, 0))
    blurs = ((1, (0, 0, 1, 2), 20.0), (2, (0, 0, 3, 1), 40.0), (3, (0, 0, 9, 1), 255.0), (1, (0, 0, 1, 2), 80.0))
    for index, (image, box, radius) in enumerate(blurs):
        for row, expand in enumerate((False, True)):
            sheet.effect(effects.Blur(radius, int(expand)))
            sheet.image(box, (4 + index * 16, 24 + 12 * row), image=image, size=(10, 8))
    files = (png(2, 8), png(3, 4), gif(), tiff(2, 8, 2), png(6, 8))
    up = bytes(range(256))
    half = bytes(value // 2 for value in range(256))
    for index, data in enumerate(files):
        sheet.define(10 + index, Bitmap.from_file(data))
        for row, table in enumerate(
            (effects.ColorLookupTable(up, up, up, half), effects.ColorLookupTable(half, up, up, up))
        ):
            sheet.effect(table)
            sheet.image((0, 0, WIDTH, HEIGHT), (4 + 24 * index, 64 + 12 * row), image=10 + index)
    return picture(sheet)


def waiting():
    """Which record uses an effect, in which part of an image, and what comes after it."""
    sheet = Sheet(argb(16, 16, opaque), argb(30, 12, spots))
    inverted = matrix((-1, 0, 0, 0, 0), (0, -1, 0, 0, 0), (0, 0, -1, 0, 0), (0, 0, 0, 1, 0), (1, 1, 1, 0, 1))
    whole, strong = (0, 0, 16, 16), effects.Tint(120, 100)
    guid = inverted.guid.bytes_le
    steps = (
        (inverted, lambda at: sheet.image(whole, at, effect=False), lambda at: sheet.image(whole, at)),
        (inverted, lambda at: sheet.add(DrawImage(NO_OBJECT, 2, whole, (*at, 16, 16), image=0)), None),
        (strong, lambda at: sheet.image(whole, at), None),
        (inverted, lambda at: sheet.image(whole, at, image=40), lambda at: sheet.image(whole, at)),
        (inverted, lambda at: sheet.effect(strong), lambda at: sheet.image(whole, at)),
        (strong, lambda at: sheet.add(UnknownRecord(0x4038, 0, bytes(20))), lambda at: sheet.image(whole, at)),
        (strong, lambda at: sheet.add(UnknownRecord(0x4038, 0, guid)), lambda at: sheet.image(whole, at)),
        (strong, lambda at: sheet.add(UnknownRecord(0x4038, 0, guid[:9])), lambda at: sheet.image(whole, at)),
    )
    for index, (effect, *after) in enumerate(steps):
        sheet.effect(effect)
        for draw in filter(None, after):
            draw((index * 16, 0))
    # The effect of the second one is still waiting.
    sheet.image(whole, (0, 18))
    sheet.define(50, ImageAttributes(WrapMode.TILE, 0))
    places = (
        dict(box=(2.5, 3.25, 9, 8), size=(18, 18)),
        dict(box=(-4, -4, 24, 24), size=(20, 20)),
        dict(box=(12, 12, 12, 12), size=(18, 18), attributes=50),
        dict(box=(14, 10, -9, -7), size=(18, 14)),
        dict(box=(16, 0, 9, 9), size=(12, 12)),
        dict(box=(17, 0, 9, 9), size=(12, 12)),
    )
    for row, (offset, mode) in enumerate(
        (
            (PixelOffsetMode.DEFAULT, InterpolationMode.BILINEAR),
            (PixelOffsetMode.HALF, InterpolationMode.HIGH_QUALITY_BICUBIC),
            (PixelOffsetMode.HALF, InterpolationMode.NEAREST_NEIGHBOR),
        )
    ):
        sheet.add(SetPixelOffsetMode(mode=offset), SetInterpolationMode(mode=mode))
        for column, place in enumerate(places):
            sheet.effect(effects.Blur(2.0, 1) if column % 2 else inverted)
            sheet.image(at=(20 + 22 * column % 108, 20 + 22 * row), **place)
    sheet.add(SetWorldTransform((0.9, 0.4, -0.3, 1.1, 30, 88)))
    for column, effect in enumerate((effects.Blur(1.0, 1), inverted, effects.Sharpen(2.0, 80.0))):
        sheet.effect(effect)
        sheet.image((-1, -1, 32, 14), (32 * column, -9 * column), image=1)
    return picture(sheet)


SHEETS = (
    brightness_contrast,
    levels,
    color_curves,
    color_changes,
    formats,
    blurs,
    sharpened,
    red_eyes,
    red_eye_shapes,
    red_eye_black,
    red_eye_memory,
    limits,
    waiting,
)


def cases():
    for draw in SHEETS:
        yield f"emfplus-effects-{draw.__name__.replace('_', '-')}", draw()
