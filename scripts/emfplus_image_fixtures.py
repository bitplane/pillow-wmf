"""EMF+ image fixtures: grids of small images by pixel format, file type, filter and transform.

The encoders write only what the fixtures need, without compression, so that
the bytes do not depend on a library's version. ``codecs`` has the files for
probe-windows-emfplus-codecs.py, some of which the library refused at first.
"""

import struct
import zlib
from dataclasses import replace
from io import BytesIO
from math import cos, radians, sin

import emfplus_gdi_fixtures as gdi
import emfplus_wmf_fixtures as wmf
from emfplus_clipping_fixtures import polygon
from emfplus_fixtures import DEVICE, FRAME_UNITS_PER_PIXEL, picture
from emfplus_lossy_images import FILES as LOSSY_FILES
from emfplus_shape_fixtures import star
from PIL import Image
from tip_tie_cases import tip_metafile

from pillow_wmf.emf import Metafile, fixed
from pillow_wmf.emfplus import Points, Writer
from pillow_wmf.emfplus import fixed as state
from pillow_wmf.emfplus.brushes import TextureBrush
from pillow_wmf.emfplus.constants import (
    CombineMode,
    CompositingMode,
    CompositingQuality,
    MetafileType,
    PixelFormat,
    PixelOffsetMode,
    SmoothingMode,
    UnitType,
    WrapMode,
)
from pillow_wmf.emfplus.constants import InterpolationMode as Mode
from pillow_wmf.emfplus.drawing import DrawImage, DrawImagePoints, FillEllipse, FillRects
from pillow_wmf.emfplus.fixed import ResetWorldTransform, SetInterpolationMode, SetPixelOffsetMode, SetWorldTransform
from pillow_wmf.emfplus.images import Bitmap, MetafileImage, Palette, row_size
from pillow_wmf.emfplus.objects import ImageAttributes
from pillow_wmf.emfplus.validation import file_header
from pillow_wmf.mapping import ReferenceDevice

NO_OBJECT = 0xFFFFFFFF
WIDER, NARROWER = 1 + 2**-22, 1 + 2**-23  # Transforms that the frame takes to exactly 1 and -1.
MODES = tuple(Mode)
WRAPS = tuple(WrapMode)


def sample(x, y, width, height):
    """Red and green ramps, blue stripes, and an alpha that has every kind of value; as (b, g, r, a)."""
    alpha = (255, 255, 128, 255, 0, 255, 37, 255)[(x + 3 * y) % 8]
    return 255 * (x + y & 1), 255 * y // max(height - 1, 1), 255 * x // max(width - 1, 1), alpha


def opaque(x, y, width, height):
    return (*sample(x, y, width, height)[:3], 255)


def argb(width, height, color=sample):
    data = b"".join(bytes(color(x, y, width, height)) for y in range(height) for x in range(width))
    return Bitmap.create(width, height, PixelFormat.ARGB_32BPP, data)


def sixteen_colors(width, height, color):
    """A picture of few colours in four bits per pixel, to keep large images small."""
    pixels = [int.from_bytes(bytes(color(x, y, width, height)), "little") for y in range(height) for x in range(width)]
    palette = sorted(set(pixels))
    data = b""
    for at in range(0, len(pixels), width):
        row = "".join(f"{palette.index(pixel):x}" for pixel in pixels[at : at + width])
        data += bytes.fromhex(row.ljust(2 * row_size(width, PixelFormat.INDEXED_4BPP), "0"))
    return Bitmap.create(width, height, PixelFormat.INDEXED_4BPP, data, Palette(tuple(palette)))


def packed(width, height, pixel_format):
    """The same picture in any of GDI+'s formats. Indexed ones count through a palette with translucent colours."""
    bits = pixel_format >> 8 & 0xFF
    rows = []
    for y in range(height):
        row = 0
        for x in range(width):
            blue, green, red, alpha = sample(x, y, width, height)
            match pixel_format:
                case PixelFormat.INDEXED_1BPP | PixelFormat.INDEXED_4BPP | PixelFormat.INDEXED_8BPP:
                    row = row << bits | (x + y * width) % (1 << bits)
                    continue
                case PixelFormat.RGB565_16BPP:
                    value = red >> 3 << 11 | green >> 2 << 5 | blue >> 3
                case PixelFormat.RGB555_16BPP | PixelFormat.ARGB1555_16BPP:
                    value = (alpha > 127) << 15 | red >> 3 << 10 | green >> 3 << 5 | blue >> 3
                case PixelFormat.PARGB_32BPP:
                    value = alpha << 24 | red * alpha // 255 << 16 | green * alpha // 255 << 8 | blue * alpha // 255
                case PixelFormat.RGB_48BPP | PixelFormat.ARGB_64BPP | PixelFormat.PARGB_64BPP:
                    # Linear light up to 0x2000, and one value beyond it and one below zero.
                    levels = [channel * 0x2000 // 255 for channel in (red, green, blue, alpha)]
                    if (x, y) == (1, 0):
                        levels[:2] = 0x2400, 0xFF00
                    if pixel_format == PixelFormat.PARGB_64BPP:
                        levels[:3] = [level * levels[3] >> 13 for level in levels[:3]]
                    value = levels[3] << 48 | levels[0] << 32 | levels[1] << 16 | levels[2]
                case _:
                    value = alpha << 24 | red << 16 | green << 8 | blue
            row |= (value & (1 << bits) - 1) << bits * x
        size = (width * bits + 7) // 8
        order = "little" if bits >= 16 else "big"
        if bits < 8:
            row <<= -width * bits % 8
        rows.append(row.to_bytes(size, order).ljust(row_size(width, pixel_format), b"\0"))
    palette = None
    if bits <= 8:
        count = min(1 << bits, 200)  # GDI+ takes entries beyond the palette as opaque black.
        colors = [(255, 255, 160, 90)[i % 4] << 24 | (i * 0x3B5D7F + 0x102030) & 0xFFFFFF for i in range(count)]
        palette = Palette(tuple(colors))
    return Bitmap.create(width, height, pixel_format, b"".join(rows), palette)


class Sheet:
    """Records with object slots that count up, and a background that shows what is transparent."""

    def __init__(self):
        self.writer = Writer()
        self.slot = 0
        stripes = [(x, 0, 2, 128) for x in range(0, 128, 8)]
        self.writer.add(FillRects(0xFF8090A0, stripes, compressed=True, color_brush=True))

    def define(self, value):
        self.slot = (self.slot + 1) % 64
        return self.writer.define(self.slot, value)

    def mode(self, mode, offset=PixelOffsetMode.DEFAULT):
        self.writer.add(SetInterpolationMode(mode=mode), SetPixelOffsetMode(mode=offset))

    def image(self, image, source, destination, *, attributes=NO_OBJECT, unit=UnitType.PIXEL):
        source = tuple(map(float, source))
        if len(destination) == 4:
            record = DrawImage(attributes, unit, source, tuple(map(float, destination)), image=image)
        else:
            record = DrawImagePoints(attributes, unit, source, Points.floats(destination), image=image)
        self.writer.add(record)

    def finished(self):
        return picture(self.writer)


def formats():
    """Each pixel format that GDI+ draws at 1:1 and enlarged by the simplest filter and the default one."""
    sheet = Sheet()
    others = PixelFormat.UNDEFINED, PixelFormat.CMYK_32BPP, PixelFormat.GRAYSCALE_16BPP
    names = [name for name in PixelFormat if name not in others]
    for index, pixel_format in enumerate(names):
        x, y = index % 4 * 32, index // 4 * 30
        image = sheet.define(packed(9, 7, pixel_format))
        sheet.mode(Mode.BILINEAR)
        sheet.image(image, (0, 0, 9, 7), (x + 1, y + 1, 9, 7))
        sheet.image(image, (0, 0, 9, 7), (x + 1, y + 10, 13, 17))
        sheet.mode(Mode.NEAREST_NEIGHBOR)
        sheet.image(image, (0, 0, 9, 7), (x + 15, y + 1, 16, 27))
    return sheet.finished()


def filters(offset):
    """Every mode: enlarged at a fraction of a pixel, reduced, stretched one way, sheared and cut from the middle."""
    sheet = Sheet()
    small, large = sheet.define(argb(5, 4)), sheet.define(argb(40, 30))
    for row, mode in enumerate(MODES):
        y = row * 16
        sheet.mode(mode, offset)
        sheet.image(small, (0, 0, 5, 4), (1.3, y + 0.6, 27.4, 14.2))
        sheet.image(large, (0, 0, 40, 30), (31, y + 1, 15, 12.5))
        sheet.image(large, (0, 0, 40, 30), (48.25, y + 1, 8, 14))
        sheet.image(small, (0, 0, 5, 4), ((61.5, y + 3.2), (80.1, y + 0.4), (59.7, y + 15.1)))
        sheet.image(large, (0, 0, 40, 30), ((85.5, y + 9.2), (97.1, y + 0.4), (93.7, y + 15.6)))
        sheet.image(large, (7.5, 3.25, 11, 8.5), (101, y + 0.5, 25.75, 15))
    return sheet.finished()


def wraps():
    """Every wrap mode around a source rectangle larger than the image, in five filters and a copy."""
    sheet = Sheet()
    image = sheet.define(argb(4, 3))
    columns = (
        Mode.NEAREST_NEIGHBOR,
        Mode.BILINEAR,
        Mode.BICUBIC,
        Mode.HIGH_QUALITY_BILINEAR,
        Mode.HIGH_QUALITY_BICUBIC,
    )
    for row, wrap in enumerate((*WRAPS, WrapMode.CLAMP)):
        # GDI+ takes the colour as premultiplied. The last row leaves it out.
        color = 0x80704020 if row < 5 else 0
        attributes = sheet.define(ImageAttributes(wrap, color))
        y = row * 21
        for column, mode in enumerate(columns):
            x = column * 23
            sheet.mode(mode)
            if column % 2:
                points = ((x + 2.5, y + 1.5), (x + 21.5, y + 3.5), (x + 1.5, y + 19.5))
                sheet.image(image, (-3, -2, 11, 8), points, attributes=attributes)
            else:
                sheet.image(image, (-3, -2, 11, 8), (x + 1, y + 1, 21, 19), attributes=attributes)
        sheet.image(image, (-3, -2, 11, 8), (116, y + 1, 11, 8), attributes=attributes)
    return sheet.finished()


def turns():
    """The eight turns and flips at 1:1, which GDI+ draws by turning the image, in each pixel offset mode."""
    sheet = Sheet()
    image = sheet.define(argb(11, 7))
    sheet.mode(Mode.HIGH_QUALITY_BICUBIC)
    for row, offset in enumerate(PixelOffsetMode):
        for column in range(8):
            angle, mirror = 90 * (column % 4), -1 if column > 3 else 1
            across, down = round(cos(radians(angle))), round(sin(radians(angle)))
            x, y = column * 16 + 7.0, row * 25 + 12.0
            x -= (11 * across * mirror - 7 * down) / 2 - 0.5
            y -= (11 * down * mirror + 7 * across) / 2 - 0.5
            sheet.mode(Mode.HIGH_QUALITY_BICUBIC if column % 2 else Mode.BILINEAR, offset)
            # Exact numbers make an exact turn only if the record's transform does not round.
            sheet.writer.add(
                SetWorldTransform((across * mirror, down * mirror, -down, across, float(int(x)), float(int(y))))
            )
            sheet.image(image, (0, 0, 11, 7), (0, 0, 11, 7))
    sheet.writer.add(ResetWorldTransform())
    return sheet.finished()


def quarter_turns():
    """The eight turns and flips of an image with exactly no scale from source to device pixels.

    The frame takes an extent of 128 to slightly less than 128 pixels in single
    precision, as ``turns`` shows, and GDI+ rounds towards minus infinity. A
    world transform a little larger, by ``WIDER`` where it is positive and by
    ``NARROWER`` where it is negative, makes up for that. GDI+ also divides by
    the area of the source, which is exact only for a power of two.

    Five rows have whole offsets, one row for each pixel offset mode. Two rows
    have offsets of fractions of a pixel, and the last draws a source larger
    than the image, clamped in the first four cells and tiled in the others.
    """
    sheet = Sheet()
    image, small = sheet.define(argb(8, 4)), sheet.define(argb(4, 2))
    clamp = sheet.define(ImageAttributes(WrapMode.CLAMP, 0xA0503010))
    tile = sheet.define(ImageAttributes(WrapMode.TILE))
    whole = [(offset, (0.0, 0.0), (Mode.BILINEAR, Mode.HIGH_QUALITY_BICUBIC)) for offset in PixelOffsetMode]
    rows = [
        *whole,
        (PixelOffsetMode.DEFAULT, (0.25, 0.5), (Mode.NEAREST_NEIGHBOR, Mode.HIGH_QUALITY_BILINEAR)),
        (PixelOffsetMode.HALF, (0.75, 0.375), (Mode.BICUBIC, Mode.BILINEAR)),
        (PixelOffsetMode.DEFAULT, (0.0, 0.0), (Mode.BILINEAR, Mode.NEAREST_NEIGHBOR)),
    ]
    for row, (offset, (fx, fy), modes) in enumerate(rows):
        for column in range(8):
            angle, mirror = 90 * (column % 4), -1 if column > 3 else 1
            across, down = round(cos(radians(angle))), round(sin(radians(angle)))
            turn = (across * mirror, down * mirror, -down, across)
            matrix = tuple(value * (WIDER if value > 0 else NARROWER) for value in turn)
            drawn, source, attributes = image, (0, 0, 8, 4), NO_OBJECT
            if row == len(rows) - 1:
                drawn, source, attributes = small, (-2, -1, 8, 4), clamp if column < 4 else tile
            # The top left of the drawing goes to that of the cell.
            x0, y0, width, height = source
            corners = [(x0 + u, y0 + v) for u in (0, width) for v in (0, height)]
            dx = column * 16 + 4 - min(turn[0] * u + turn[2] * v for u, v in corners) + fx
            dy = row * 16 + 4 - min(turn[1] * u + turn[3] * v for u, v in corners) + fy
            sheet.mode(modes[column % 2], offset)
            sheet.writer.add(SetWorldTransform((*matrix, float(dx), float(dy))))
            sheet.image(drawn, source, source, attributes=attributes)
    sheet.writer.add(ResetWorldTransform())
    return sheet.finished()


def sources():
    """Source rectangles in every unit, of fractions, with negative sizes and partly outside of the image."""
    sheet = Sheet()
    image = sheet.define(argb(16, 12))
    rectangles = ((0, 0, 16, 12), (3.5, 2.25, 7, 6.5), (12, 1, -9, 8), (2, 11, 10, -9), (-4, -3, 12, 9), (9, 5, 14, 13))
    for row, mode in enumerate((Mode.NEAREST_NEIGHBOR, Mode.BILINEAR, Mode.HIGH_QUALITY_BICUBIC)):
        sheet.mode(mode)
        for column, source in enumerate(rectangles):
            sheet.image(image, source, (column * 21 + 1, row * 21 + 1, 19, 18.5))
    per_inch = {UnitType.POINT: 72, UnitType.INCH: 1, UnitType.DOCUMENT: 300, UnitType.MILLIMETER: 25.4}
    for index, unit in enumerate(UnitType):
        factor = per_inch.get(unit, 96) / 96
        source = [value * factor for value in (2, 1, 11, 9)]
        sheet.mode(Mode.NEAREST_NEIGHBOR)
        sheet.image(image, source, (index * 18 + 1, 65, 16, 18), unit=unit)
        sheet.mode(Mode.HIGH_QUALITY_BILINEAR)
        sheet.image(image, source, (index * 18 + 1, 85, 11, 9), unit=unit)
    sheet.mode(Mode.BICUBIC)
    sheet.image(image, (0, 0, 16, 12), (40, 127, -38, -30))
    sheet.image(image, (0, 0, 16, 12), ((80, 100), (44, 103), (78, 126)))
    sheet.image(image, (14, 1, -12, 10), ((84, 100), (120, 103), (88, 124)))
    return sheet.finished()


def edges():
    """Images that the picture's edges cut off, where GDI+ leaves out lines, and the buffer of clamped colours."""
    sheet = Sheet()
    image = sheet.define(argb(9, 40))
    attributes = sheet.define(ImageAttributes(WrapMode.CLAMP, 0xA0503010))
    for row, mode in enumerate(MODES[2:]):
        sheet.mode(mode, PixelOffsetMode.HALF if row % 2 else PixelOffsetMode.DEFAULT)
        sheet.image(image, (-2, -3, 13, 46), (-9.5, row * 21 + 0.5, 22, 19), attributes=attributes)
        sheet.image(image, (0, 0, 9, 40), (14 + row * 13, -70.5, 11, 160.25))
        sheet.image(image, (0, 0, 9, 40), (14 + row * 13, 92.25, 11, 211))
        sheet.image(image, (0, 0, 9, 40), ((94, row * 21 - 12), (139, row * 21 + 3), (91, row * 21 + 30)))
    return sheet.finished()


def reductions():
    """Images of 420 pixels or more, which the filters without prefilter average first."""
    sheet = Sheet()

    def bars(x, y, width, height):
        return (*(255 if (x // 3 + y // 2 + shift) % 4 else 40 for shift in range(3)), 255 if x % 7 else 90)

    def white(x, y, width, height):
        return 255, 255, 255, 255

    wide, tall = sheet.define(sixteen_colors(431, 9, bars)), sheet.define(sixteen_colors(6, 420, bars))
    line = sheet.define(sixteen_colors(1100, 1, white))
    below = sheet.define(sixteen_colors(419, 9, bars))
    for row, mode in enumerate((Mode.DEFAULT, Mode.BILINEAR, Mode.BICUBIC)):
        y = row * 42
        sheet.mode(mode, PixelOffsetMode.HALF if mode == Mode.BILINEAR else PixelOffsetMode.DEFAULT)
        sheet.image(wide, (0, 0, 431, 9), (1, y + 1, 90, 9))
        sheet.image(wide, (11, 1, 420, 7), (1.5, y + 12, 61.25, 5))
        sheet.image(below, (0, 0, 419, 9), (1, y + 20, 90, 9))
        sheet.image(wide, (0, 0, 431, 9), (1, y + 31, 260, 4))
        sheet.image(tall, (0, 0, 6, 420), (94 + row * 11, -31.5, 9, 120.75))
        # White stays white only if the sums of more than 128 pixels do not overflow.
        sheet.image(line, (0, 0, 1100, 1), (66 + row * 8, 122, 4.5 + row, 5))
        sheet.image(line, (0, 0, 1100, 1), (2, y + 37, 3, 4))
    return sheet.finished()


# Image files. Every one shows ``sample`` or its levels in 11x8 pixels.
WIDTH, HEIGHT = 11, 8
COLORS = [(i * 37 % 256, i * 91 % 256, i * 151 % 256) for i in range(256)]


def chunk(name, data):
    return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))


def stored(data):
    """A zlib stream of one block without compression."""
    return (
        b"\x78\x01\x01"
        + struct.pack("<HH", len(data), len(data) ^ 0xFFFF)
        + data
        + struct.pack(">I", zlib.adler32(data))
    )


def png_row(kind, depth, y, columns=range(WIDTH)):
    """One line of PNG samples for the colour types 0 grey, 2 RGB, 3 palette, 4 grey with alpha and 6 RGBA."""
    values = []
    for x in columns:
        blue, green, red, alpha = sample(x, y, WIDTH, HEIGHT)
        level = x * 29 + y * 7
        values += {0: [level], 2: [red, green, blue], 3: [x + y * 3], 4: [level, alpha], 6: [red, green, blue, alpha]}[
            kind
        ]
    if depth == 16:
        return b"".join(struct.pack(">H", (value & 255) * 257 ^ value * 11 % 256) for value in values)
    if depth == 8:
        return bytes(value & 255 for value in values)
    number = 0
    for value in values:
        number = number << depth | value % (1 << depth)
    size = -(-len(values) * depth // 8)
    return (number << size * 8 - len(values) * depth).to_bytes(size, "big")


def png(kind, depth, *, before=(), interlaced=False, cut=0, filtered=False, short=0):
    """``cut`` ends the file early, and ``short`` the rows in it. ``filtered`` declares every filter in turn."""
    passes = [(0, 0, 1, 1)]
    if interlaced:
        passes = [(0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)]
    lines = []
    for left, top, across, down in passes:
        if columns := range(left, WIDTH, across):
            lines += [bytes((y % 5 * filtered,)) + png_row(kind, depth, y, columns) for y in range(top, HEIGHT, down)]
    header = struct.pack(">IIBBBBB", WIDTH, HEIGHT, depth, kind, 0, 0, interlaced)
    chunks = [(b"IHDR", header), *before]
    if kind == 3:
        chunks.insert(
            len(chunks) - sum(name == b"tRNS" for name, _ in before), (b"PLTE", bytes(sum(COLORS[: 1 << depth], ())))
        )
    rows = b"".join(lines)
    chunks.append((b"IDAT", stored(rows[: len(rows) - short])))
    data = b"\x89PNG\r\n\x1a\n" + b"".join(chunk(*item) for item in chunks)
    return data[:-cut] if cut else data + chunk(b"IEND", b"")


def grey_ramp():
    """1024 greys of 16 bits in 32 by 32 pixels."""
    levels = [index * 65535 // 1023 for index in range(1024)]
    rows = b"".join(b"\0" + struct.pack(">32H", *levels[at : at + 32]) for at in range(0, 1024, 32))
    header = struct.pack(">IIBBBBB", 32, 32, 16, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", stored(rows)) + chunk(b"IEND", b"")


def gif(*, transparent=None, frame=(0, 0, WIDTH, HEIGHT), frames=1, background=0, shared=True, own=False):
    """Codes of nine bits, and a clear code often enough that they never grow. ``own`` gives frames a palette."""
    data = b"GIF89a" + struct.pack("<HHBBB", WIDTH, HEIGHT, 0xF7 if shared else 0x70, background, 0)
    data += bytes(sum(COLORS, ())) if shared else b""
    left, top, width, height = frame
    for shift in range(frames):
        if transparent is not None or frames > 1:
            data += b"\x21\xf9\x04" + struct.pack("<BHBB", transparent is not None, 10, transparent or 0, 0)
        bits = position = 0
        for index in range(width * height):
            if index % 100 == 0:
                bits |= 256 << position
                position += 9
            bits |= (index * 3 + shift) % 256 << position
            position += 9
        bits |= 257 << position
        codes = bits.to_bytes((position + 16) // 8, "little")
        blocks = b"".join(
            bytes((len(codes[at : at + 255]),)) + codes[at : at + 255] for at in range(0, len(codes), 255)
        )
        data += b"\x2c" + struct.pack("<HHHHB", left, top, width, height, 0x87 if own else 0)
        data += (bytes(sum(COLORS[::-1], ())) if own else b"") + b"\x08" + blocks + b"\0"
    return data + b"\x3b"


def bmp(bits, *, flipped=False, masks=None, alpha=False):
    rows = []
    for y in range(HEIGHT):
        if bits <= 8:
            row = png_row(3, bits, y)
        else:
            pixels = [sample(x, y, WIDTH, HEIGHT) for x in range(WIDTH)]
            if bits == 16:
                shift = 1 if masks and masks[0] > 0x7C00 else 0
                row = b"".join(
                    struct.pack("<H", r >> 3 << 10 + shift | g >> 3 << 5 + shift | b >> 3) for b, g, r, _ in pixels
                )
            else:
                row = b"".join(bytes(pixel[: bits // 8]) for pixel in pixels)
        rows.append(row.ljust(-(-len(row) // 4) * 4, b"\0"))
    pixels = b"".join(rows if flipped else rows[::-1])
    palette = b"".join(bytes((b, g, r, 0)) for r, g, b in COLORS[: 1 << bits]) if bits <= 8 else b""
    extra = struct.pack("<III", *masks) if masks else b""
    info = struct.pack(
        "<IiiHHIIiiII",
        40,
        WIDTH,
        -HEIGHT if flipped else HEIGHT,
        1,
        bits,
        3 if masks else 0,
        len(pixels),
        5000,
        2500,
        0,
        0,
    )
    offset = 14 + len(info) + len(extra) + len(palette)
    return b"BM" + struct.pack("<IHHI", offset + len(pixels), 0, 0, offset) + info + extra + palette + pixels


def tiff(kind, depth, photometric, extra=(), *, deflated=False, jpeg=None):
    """One strip, not really compressed. ``kind`` is a colour type of PNG, whose samples are the same."""
    pixels = jpeg or b"".join(png_row(kind, depth, y) for y in range(HEIGHT))
    width, height = (24, 20) if jpeg else (WIDTH, HEIGHT)
    if deflated:
        pixels = stored(pixels)
    samples = {0: 1, 2: 3, 3: 1, 6: 4}[kind]
    entries = [
        (256, 3, [width]),
        (257, 3, [height]),
        (258, 3, [depth] * samples),
        (259, 3, [7 if jpeg else 8 if deflated else 1]),
        (262, 3, [photometric]),
        (273, 4, [8]),
        (277, 3, [samples]),
        (278, 3, [height]),
        (279, 4, [len(pixels)]),
    ]
    if kind == 3:
        colors = COLORS[: 1 << depth]
        entries.append((320, 3, [color[channel] * 257 for channel in range(3) for color in colors]))
    entries += extra
    body = pixels + bytes(len(pixels) % 2)
    directory, later = struct.pack("<H", len(entries)), b""
    start = 8 + len(body)
    after = start + 2 + 12 * len(entries) + 4
    for tag, field, values in sorted(entries):
        data = struct.pack(f"<{len(values)}{'H' if field == 3 else 'I'}", *values)
        if len(data) > 4:
            data, later = struct.pack("<I", after + len(later)), later + data
        directory += struct.pack("<HHI", tag, field, len(values)) + data.ljust(4, b"\0")
    return b"II*\0" + struct.pack("<I", start) + body + directory + bytes(4) + later


GAMMA = (b"gAMA", struct.pack(">I", 100000))  # Linear light, unlike sRGB.
NARROW = (b"cHRM", struct.pack(">8I", 31270, 32900, 45000, 35000, 35000, 45000, 20000, 15000))
METRES = (b"pHYs", struct.pack(">IIB", 5000, 2500, 1))

FILES = {
    "grey-1": png(0, 1),
    "grey-2": png(0, 2),
    "grey-4": png(0, 4),
    "grey-8": png(0, 8),
    "grey-transparent": png(0, 8, before=[(b"tRNS", struct.pack(">H", 36))]),
    "rgb": png(2, 8),
    "rgb-transparent": png(2, 8, before=[(b"tRNS", struct.pack(">3H", 0, 0, 0))]),
    "palette-1": png(3, 1),
    "palette-2": png(3, 2, before=[(b"tRNS", bytes((0, 100)))]),
    "palette-4": png(3, 4),
    "palette-8": png(3, 8, before=[(b"tRNS", bytes(range(0, 200, 5)))]),
    "grey-alpha": png(4, 8),
    "rgba": png(6, 8),
    "interlaced": png(6, 8, interlaced=True),
    "interlaced-palette": png(3, 4, interlaced=True),
    "gamma": png(2, 8, before=[GAMMA, NARROW]),
    "gif": gif(),
    "gif-transparent": gif(transparent=33),
    "bmp-1": bmp(1),
    "bmp-4": bmp(4),
    "bmp-8": bmp(8),
    "bmp-24": bmp(24),
    "bmp-32": bmp(32),
    "bmp-flipped": bmp(24, flipped=True),
    "tiff-bilevel": tiff(0, 1, 1),
    "tiff-grey": tiff(0, 8, 1),
    "tiff-inverted": tiff(0, 8, 0),
    "tiff-rgb": tiff(2, 8, 2),
    "tiff-palette": tiff(3, 8, 3),
}


def files():
    """Every file type at 1:1 and enlarged, and the resolution that a PNG and a BMP give a source in inches."""
    sheet = Sheet()
    for index, data in enumerate(FILES.values()):
        x, y = index % 5 * 25, index // 5 * 18
        image = sheet.define(Bitmap.from_file(data))
        sheet.mode(Mode.NEAREST_NEIGHBOR)
        sheet.image(image, (0, 0, WIDTH, HEIGHT), (x + 1, y + 1, WIDTH, HEIGHT))
        sheet.mode(Mode.HIGH_QUALITY_BICUBIC)
        sheet.image(image, (0, 0, WIDTH, HEIGHT), (x + 13, y + 1, 11, 16))
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    for x, data in ((1, png(2, 8, before=[METRES])), (44, bmp(24)), (87, FILES["rgb"])):
        image = sheet.define(Bitmap.from_file(data))
        sheet.image(image, (0.02, 0.02, 0.05, 0.07), (x, 110, 40, 17), unit=UnitType.INCH)
    return sheet.finished()


def photograph(width, height):
    """Smooth colours, a coloured edge and a hatched corner, for lossy files."""
    picture = Image.new("RGB", (width, height))
    for y in range(height):
        for x in range(width):
            color = (255 * x // width, 255 * y // height, 128 + int(90 * sin((x + 2 * y) / 9)))
            if (x - width // 2) ** 2 + (y - height // 3) ** 2 < (height // 5) ** 2:
                color = (230, 30, 40)
            elif x > width * 2 // 3 and y > height * 2 // 3:
                color = (255, 255, 255) if (x // 2 + y) % 3 else (0, 40, 120)
            picture.putpixel((x, y), color)
    return picture


def saved(picture, name, **options):
    with BytesIO() as output:
        picture.save(output, name, **options)
        return output.getvalue()


def bmp_runs():
    """Run-length encoding: a run and literal pixels in each line."""
    lines = b""
    for y in range(HEIGHT):
        literal = bytes((y * 7 + x * 31) % 256 for x in range(7))
        lines += bytes((4, y * 20)) + bytes((0, 7)) + literal + b"\0" + b"\0\0"
    pixels = lines[:-2] + b"\0\1"
    plain = bmp(8)
    header = bytearray(plain[:54])
    header[30:34], header[34:38] = struct.pack("<I", 1), struct.pack("<I", len(pixels))
    return bytes(header) + plain[54 : 54 + 1024] + pixels


def bmp_gaps(bits, *, flipped=False):
    """Runs with steps, with pixels left out, and beyond the end of a row."""
    wide = bytes((0, 5, 0x12, 0x34, 0x50, 0)) if bits == 4 else bytes((0, 5, 1, 2, 3, 4, 5, 0))
    lines = (
        bytes((5, 0x3A, 0, 0)),
        bytes((0, 2, 2, 1)) + wide + bytes((9, 0x7C, 2, 0x21, 0, 0)),
        wide + wide + wide + bytes((0, 0)),
        bytes((11, 0x9E, 0, 0, 3, 0x66, 0, 2, 4, 2, 3, 0x5B, 0, 1)),
    )
    plain, pixels = bmp(bits, flipped=flipped), b"".join(lines)
    header = bytearray(plain[:54])
    header[30:34], header[34:38] = struct.pack("<I", 1 if bits == 8 else 2), struct.pack("<I", len(pixels))
    return bytes(header) + plain[54 : 54 + (4 << bits)] + pixels


def jpeg_marker(data, marker):
    """Where the content of a segment begins."""
    return data.index(bytes((0xFF, marker))) + 4


def jpeg_sampled(name, samples, height):
    """A file with other sampling, and as many blocks for each pixel of chroma, which turns the picture to tiles."""
    data = bytearray(LOSSY_FILES[name])
    frame = jpeg_marker(data, 0xC0)
    data[frame + 1 : frame + 3], data[frame + 7] = struct.pack(">H", height), samples
    return bytes(data)


def jpeg_rgb(*, named):
    """Colours that are not converted, because of the components' names or of Adobe's marker. No JFIF marker."""
    data = LOSSY_FILES["jpeg-444"]
    start = jpeg_marker(data, 0xE0) - 4
    data = bytearray(data[:start] + data[start + 2 + int.from_bytes(data[start + 2 : start + 4]) :])
    if not named:
        return bytes(data[:2] + b"\xff\xee\x00\x0eAdobe\x00\x64\0\0\0\0\0" + data[2:])
    frame, scan = jpeg_marker(data, 0xC0) + 6, jpeg_marker(data, 0xDA) + 1
    data[frame : frame + 9 : 3] = data[scan : scan + 6 : 2] = b"RGB"
    return bytes(data)


def codecs():
    """Files whose pixels depend on choices of Windows' decoders, as (name, file)."""
    photo, odd = photograph(96, 80), photograph(45, 37)
    for quality in (50, 90):
        for name, subsampling in (("444", 0), ("422", 1), ("420", 2)):
            yield f"jpeg-{name}-q{quality}", saved(photo, "JPEG", quality=quality, subsampling=subsampling)
    yield "jpeg-420-odd", saved(odd, "JPEG", quality=85, subsampling=2)
    yield "jpeg-422-odd", saved(odd, "JPEG", quality=85, subsampling=1)
    yield "jpeg-grey", saved(photo.convert("L"), "JPEG", quality=80)
    yield "jpeg-progressive", saved(photo, "JPEG", quality=80, subsampling=2, progressive=True)
    yield "jpeg-cmyk", saved(photo.convert("CMYK"), "JPEG", quality=80)
    yield "jpeg-truncated", saved(photo, "JPEG", quality=90)[:-1500]
    for name, kind in (("grey", 0), ("rgb", 2), ("grey-alpha", 4), ("rgba", 6)):
        yield f"png-{name}-16", png(kind, 16)
    yield "png-truncated", png(6, 8, cut=100)
    yield "gif-part", gif(frame=(3, 2, 6, 4))
    yield "gif-part-transparent", gif(frame=(3, 2, 6, 4), transparent=6)
    yield "gif-frames", gif(frames=2)
    yield "gif-frames-transparent", gif(frames=2, transparent=33)
    yield "bmp-555", bmp(16)
    yield "bmp-565", bmp(16, masks=(0xF800, 0x07E0, 0x001F))
    yield "bmp-bitfields", bmp(32, masks=(0xFF0000, 0xFF00, 0xFF))
    yield "bmp-rle", bmp_runs()
    yield "tiff-rgba", tiff(6, 8, 2, [(338, 3, [2])])
    yield "tiff-rgba-premultiplied", tiff(6, 8, 2, [(338, 3, [1])])
    yield "tiff-rgba-unspecified", tiff(6, 8, 2, [(338, 3, [0])])
    yield "tiff-turned", tiff(2, 8, 2, [(274, 3, [6])])
    yield "tiff-grey-4", tiff(0, 4, 1)
    for compression in ("tiff_lzw", "tiff_adobe_deflate", "packbits", "jpeg"):
        yield f"tiff-{compression.removeprefix('tiff_')}", saved(photo, "TIFF", compression=compression)
    yield from DECODER_FILES.items()
    yield "tiff-cmyk", saved(photo.convert("CMYK"), "TIFF")


def codec_pictures():
    """Each file of ``codecs`` without any filter, as (name, EMF bytes, file, position)."""
    for name, data in codecs():
        sheet = Sheet()
        image = sheet.define(Bitmap.from_file(data))
        sheet.mode(Mode.NEAREST_NEIGHBOR)
        with Image.open(BytesIO(data)) as opened:
            size = opened.size
        sheet.image(image, (0, 0, *size), (16, 24, *size))
        yield name, sheet.finished().to_bytes(), data, (16, 24)


WINDOWS_FILES = {
    "png-rgb-16": png(2, 16),
    "png-grey-alpha-16": png(4, 16),
    "png-rgba-16": png(6, 16),
    "gif-frames": gif(frames=2),
    "gif-frames-transparent": gif(frames=2, transparent=33),
    "bmp-555": bmp(16),
    "bmp-565": bmp(16, masks=(0xF800, 0x07E0, 0x001F)),
    "bmp-bitfields": bmp(32, masks=(0xFF0000, 0xFF00, 0xFF)),
    "bmp-rle": bmp_runs(),
    "tiff-rgba": tiff(6, 8, 2, [(338, 3, [2])]),
    "tiff-rgba-premultiplied": tiff(6, 8, 2, [(338, 3, [1])]),
    "tiff-rgba-unspecified": tiff(6, 8, 2, [(338, 3, [0])]),
    "tiff-turned": tiff(2, 8, 2, [(274, 3, [6])]),
    "tiff-grey-4": tiff(0, 4, 1),
    "tiff-deflate": tiff(2, 8, 2, deflated=True),
}


def files_of_windows():
    """Files that Windows' decoders could read in more than one way: above all JPEG, whole and cut short."""
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    photos = LOSSY_FILES | {"jpeg-truncated": LOSSY_FILES["jpeg-420"][:-60]}
    for index, (name, data) in enumerate(photos.items()):
        size = (23, 19) if name.endswith("odd") else (24, 20)
        place = index % 5 * 25 + 1, index // 5 * 21 + 1
        sheet.image(sheet.define(Bitmap.from_file(data)), (0, 0, *size), (*place, *size))
    for index, data in enumerate(WINDOWS_FILES.values()):
        place = index % 10 * 12 + 1, index // 10 * 10 + 45
        sheet.image(sheet.define(Bitmap.from_file(data)), (0, 0, WIDTH, HEIGHT), (*place, WIDTH, HEIGHT))
    # A decoder that averages chroma differently shows it best between enlarged pixels.
    sheet.mode(Mode.HIGH_QUALITY_BICUBIC)
    for x, name in ((1, "jpeg-420"), (64, "jpeg-422")):
        sheet.image(sheet.define(Bitmap.from_file(LOSSY_FILES[name])), (0, 0, 24, 20), (x, 68, 62, 58))
    return sheet.finished()


PART = (3, 2, 6, 4)
TRANSPARENT_GREY = [(b"tRNS", struct.pack(">H", 36 * 257 ^ 36 * 11 % 256))]  # The second pixel of the second row.
DECODER_FILES = {
    "jpeg-440": jpeg_sampled("jpeg-422", 0x12, 20),
    "jpeg-411": jpeg_sampled("jpeg-420", 0x41, 32),
    "jpeg-adobe-rgb": jpeg_rgb(named=False),
    "jpeg-named-rgb": jpeg_rgb(named=True),
    "tiff-ycbcr-jpeg": tiff(2, 8, 6, [(530, 3, [2, 2])], jpeg=LOSSY_FILES["jpeg-420"]),
    "png-grey-ramp": grey_ramp(),
    "png-grey-16-transparent": png(0, 16, before=TRANSPARENT_GREY),
    "png-filtered": png(2, 8, filtered=True),
    "png-cut-rgba": png(6, 8, cut=100),
    "png-cut-rgb": png(2, 8, cut=70, filtered=True),
    "png-cut-grey": png(0, 8, cut=30),
    "png-cut-palette": png(3, 4, cut=20),
    "png-short": png(2, 8, short=50, filtered=True),
    "gif-small": gif(frame=PART),
    "gif-small-transparent": gif(frame=PART, transparent=6),
    "gif-small-black": gif(frame=PART, transparent=0),
    "gif-small-own": gif(frame=PART, own=True, background=9),
    "gif-small-only-own": gif(frame=PART, own=True, shared=False),
    "gif-over": gif(frame=(5, 4, 9, 7), background=77),
    "gif-small-frames": gif(frame=PART, frames=2, background=77),
    "gif-small-frames-transparent": gif(frame=PART, frames=2, transparent=6),
    "gif-over-frames": gif(frame=(5, 4, 9, 7), frames=2, background=77),
    "bmp-555-masks": bmp(16, masks=(0x7C00, 0x03E0, 0x001F)),
    "bmp-rle-gaps": bmp_gaps(8),
    "bmp-rle-4": bmp_gaps(4),
    "bmp-rle-flipped": bmp_gaps(8, flipped=True),
    "tiff-ycbcr": tiff(2, 8, 6),  # Windows does not open it.
}


def decoders():
    """Files where Windows' decoders differ from others, or where it is easy to think that they might."""
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    large = {"jpeg-411": (24, 32), "png-grey-ramp": (32, 32)}
    x = small = 0
    for name, data in DECODER_FILES.items():
        width, height = large.get(name, (24, 20) if "jpeg" in name else (WIDTH, HEIGHT))
        if width == WIDTH:
            place = small % 8 * 16 + 1, small // 8 * 17 + 69
            small += 1
        else:
            place = x % 125 + 1, x // 125 * 34 + 1
            x += 25
        sheet.image(sheet.define(Bitmap.from_file(data)), (0, 0, width, height), (*place, width, height))
    return sheet.finished()


NESTED = 48, 40  # The size of the metafiles in ``metafiles``, in pixels of their device.


def framed(writer, origin=(0, 0)):
    """The file with a frame of ``NESTED`` pixels from ``origin``."""
    box = (*origin, *(near + size - 1 for near, size in zip(origin, NESTED, strict=True)))
    return writer.metafile(bounds=box, frame=tuple(edge * FRAME_UNITS_PER_PIXEL for edge in box), device=DEVICE)


def gdi_drawing():
    """A dashed outline that the frame cuts, a filled shape, and a bitmap that GDI+ scales."""
    return (
        *gdi.brush(1, gdi.COLORREF_ORANGE),
        *gdi.pen(2, gdi.PS_DASH, 1, gdi.COLORREF_BLUE),
        fixed.Rectangle(2, 2, 24, 18),
        fixed.Ellipse(20, 14, 56, 36),
        gdi.dib_bits(4, 21, 14, 17, gdi.rgb_dib(6, 5), (0, 0, 6, 5)),
    )


def plain_emf(origin=(0, 0)):
    box = (*origin, *(near + size - 1 for near, size in zip(origin, NESTED, strict=True)))
    frame = tuple(edge * FRAME_UNITS_PER_PIXEL for edge in box)
    return Metafile.build(gdi_drawing(), bounds=box, frame=frame, device=DEVICE)


def nested_records(writer):
    """Shapes that reach beyond the frame, and an image in an image."""
    writer.add(
        FillRects(0xFFFFE000, ((1.0, 1.0, 22.0, 18.0),), color_brush=True),
        FillEllipse(0x80FF0000, (14.0, 10.0, 40.0, 26.0), color_brush=True),
    )
    writer.define(0, argb(5, 4))
    writer.add(DrawImage(NO_OBJECT, UnitType.PIXEL, (0.0, 0.0, 5.0, 4.0), (3.0, 22.0, 16.0, 15.0), image=0))


def plus_emf(*, dual=False, mixed=False, origin=(0, 0)):
    writer = Writer(dual=dual)
    nested_records(writer)
    if dual:
        writer.gdi(*gdi_drawing())
    if mixed:
        writer.get_dc(*gdi_drawing())
    return framed(writer, origin)


def placeable_wmf(bounds):
    dc = wmf.Drawing(bounds)
    wmf.scene(dc)
    return dc.to_bytes()


def embedded(metafile):
    """A metafile as an image object, by its kind."""
    if isinstance(metafile, bytes):
        return MetafileImage.from_placeable(metafile)
    header = file_header(metafile)
    kind = MetafileType.EMF if header is None else MetafileType.EMF_PLUS_DUAL if header.dual else None
    return MetafileImage(MetafileType.EMF_PLUS_ONLY if kind is None else kind, metafile.to_bytes())


def metafiles():
    """Every kind of metafile as an image: whole, in part, by points, in inches and two deep."""
    sheet = Sheet()
    whole = (0, 0, *NESTED)
    inner = Sheet()
    inner.image(inner.define(embedded(plain_emf())), whole, (4, 4, 80, 60))
    inner.image(inner.define(embedded(plus_emf())), whole, (50, 60, 70, 60))
    plain, plus = sheet.define(embedded(plain_emf())), sheet.define(embedded(plus_emf()))
    wmf_file = sheet.define(embedded(placeable_wmf((10, 10, 140, 120))))
    sheet.mode(Mode.BILINEAR)
    for index, (image, source, size) in enumerate(
        (
            (plain, whole, (40, 30)),
            (plus, whole, (38.4, 31)),
            (sheet.define(embedded(plus_emf(dual=True))), whole, (40, 30)),
            (sheet.define(embedded(plus_emf(mixed=True))), whole, (40.5, 29.3)),
            (wmf_file, (10, 10, 130, 110), (40, 30)),
            # Bounds without a size: GDI+ makes an EMF of this one, which has a frame of its own.
            (sheet.define(embedded(placeable_wmf((10, 10, 10, 120)))), (20, 20, 112, 91), (40, 30)),
            (plain, (10.5, 8, 24, 20), (40, 30)),
            (plus, (10.5, 8, 24, 20), (40, 30)),
            (wmf_file, (40, 30, 60, 50), (40, 30)),
        )
    ):
        x, y = index % 3 * 43, index // 3 * 32
        sheet.image(image, source, (x + 1, y + 1, *size))
    # The mode that GDI+ scales the bitmap in, which is not that of the inner file.
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    sheet.image(plain, whole, ((1, 97), (32, 97), (1, 127)))
    sheet.mode(Mode.HIGH_QUALITY_BICUBIC)
    sheet.image(plain, whole, (34, 97, 30, 30))
    moved = sheet.define(embedded(plus_emf(mixed=True, origin=(8, 6))))
    per_inch = 1280 / 320 * 25.4
    inches = tuple(value / per_inch for value in (8, 6, *NESTED))
    sheet.image(moved, inches, (66, 97, 30, 30), unit=UnitType.INCH)
    sheet.image(sheet.define(embedded(inner.finished())), (0, 0, 128, 128), (98, 97, 30, 30))
    return sheet.finished()


def coordinates():
    """Bitmaps and metafiles under world transforms, page units, containers and half-pixel offsets."""
    sheet = Sheet()
    add, whole = sheet.writer.add, (0, 0, *NESTED)
    small = sheet.define(argb(5, 4))
    plain = sheet.define(embedded(plain_emf()))
    mixed = sheet.define(embedded(plus_emf(mixed=True)))
    wmf_file = sheet.define(embedded(placeable_wmf((10, 10, 140, 120))))
    half = SetPixelOffsetMode(mode=PixelOffsetMode.HALF)
    units = state.SetPageTransform(unit=UnitType.MILLIMETER, scale=1.0)
    pixels = state.SetPageTransform(unit=UnitType.PIXEL, scale=1.0)
    # Each has a cell of 42 by 32 pixels, which the transforms after it are relative to.
    drawings = (
        # A metafile moves by the half pixel, scaled or not, and so do the edges of its clip.
        ((state.ScaleWorldTransform(0.8, 0.7),), mixed, whole, (1, 1, 48, 40)),
        ((half, state.ScaleWorldTransform(0.8, 0.7)), mixed, whole, (1, 1, 48, 40)),
        ((half,), wmf_file, (10, 10, 130, 110), (1, 1, 40, 30)),
        # The pixel that is taken off is a unit of the page here.
        ((units,), mixed, whole, (0.3, 0.3, 10, 7.5)),
        # A destination that is not larger than one unit keeps its size.
        ((state.SetPageTransform(unit=UnitType.PIXEL, scale=30.0),), mixed, whole, (0, 0, 1, 1)),
        # The offset outside of a container reaches a metafile in it once.
        (
            (half, state.BeginContainer((1, 1, 40, 30), (0, 0, 80, 60), 1, unit=UnitType.PIXEL)),
            plain,
            whole,
            (2, 2, 76, 56),
        ),
        ((half, state.BeginContainerNoParams(1)), small, (0, 0, 5, 4), (1, 1, 40, 30)),
        ((state.BeginContainerNoParams(1), half), small, (0, 0, 5, 4), (1, 1, 40, 30)),
        ((units, half, SetInterpolationMode(mode=Mode.HIGH_QUALITY_BICUBIC)), small, (0, 0, 5, 4), (0.3, 0.3, 10, 7.5)),
        ((half, state.RotateWorldTransform(12.0)), small, (0, 0, 5, 4), (6, 1, 30, 20)),
        (
            (SetInterpolationMode(mode=Mode.HIGH_QUALITY_BICUBIC), half, state.RotateWorldTransform(12.0)),
            small,
            (0, 0, 5, 4),
            (6, 1, 30, 20),
        ),
        # A container in a container, with part of a metafile in inches of its own.
        (
            (
                state.BeginContainer((1, 1, 40, 30), (0, 0, 20, 15), 1, unit=UnitType.PIXEL),
                state.TranslateWorldTransform(2.0, 1.5),
                state.BeginContainerNoParams(2),
                state.ScaleWorldTransform(0.5, 0.5),
            ),
            mixed,
            (4, 4, 40, 32),
            (0, 0, 34, 25),
        ),
    )
    for index, (records, image, source, destination) in enumerate(drawings):
        add(state.Save(9), pixels, state.TranslateWorldTransform(index % 3 * 43.0, index // 3 * 32.0))
        # The place of the cell is that of a container, so that page units do not scale it.
        add(state.BeginContainerNoParams(8), *records)
        sheet.image(image, source, destination)
        add(state.EndContainer(8), state.Restore(9))
    return sheet.finished()


def clips():
    """Each kind of sampling under a rectangular and a ragged clip, upright and turned, and each kind of metafile."""
    sheet = Sheet()
    add, whole = sheet.writer.add, (0, 0, *NESTED)
    ragged = sheet.define(polygon(star(10.5, 10.25, 10.5), winding=True))
    large = sheet.define(polygon(star(21.0, 15.75, 19.0, 7, 3), winding=False))
    image, small = sheet.define(argb(9, 8)), sheet.define(argb(5, 4))
    border = sheet.define(ImageAttributes(WrapMode.CLAMP, 0xFF00A000))
    metafiles = tuple(
        sheet.define(embedded(metafile))
        for metafile in (plain_emf(), plus_emf(mixed=True), placeable_wmf((10, 10, 140, 120)))
    )
    sampled = (
        Mode.NEAREST_NEIGHBOR,
        Mode.BILINEAR,
        Mode.BICUBIC,
        Mode.HIGH_QUALITY_BILINEAR,
        Mode.HIGH_QUALITY_BICUBIC,
    )
    for row in range(3):
        for column, mode in enumerate((*sampled, None)):
            add(state.Save(1), state.TranslateWorldTransform(column * 21.0, row * 21.0))
            if row:
                add(state.SetClipPath(path=ragged, combine=CombineMode.REPLACE))
            else:
                add(state.SetClipRect((3.4, 2.6, 13.0, 15.0), combine=CombineMode.REPLACE))
            if mode is None:
                # Copied pixels, then a border that the clip hides in part.
                sheet.mode(Mode.HIGH_QUALITY_BICUBIC)
                if row < 2:
                    sheet.image(image, (0, 0, 9, 8), (1, 1, 9, 8))
                sheet.image(
                    small, (-1, -1, 7, 6), (1, 9 if row < 2 else 1, 19, 11 if row < 2 else 19), attributes=border
                )
            else:
                sheet.mode(mode, PixelOffsetMode.HALF if column % 2 else PixelOffsetMode.DEFAULT)
                points = (0.5, 0.25, 20, 20) if row < 2 else ((5, -1), (22, 5), (-1, 15))
                sheet.image(image, (0, 0, 9, 8), points)
            add(state.Restore(1))
    sheet.mode(Mode.BILINEAR)
    for row in range(2):
        for column, metafile in enumerate(metafiles):
            add(state.Save(1), state.TranslateWorldTransform(column * 42.5, 64.0 + row * 32.0))
            if row:
                add(state.SetClipPath(path=large, combine=CombineMode.REPLACE))
            else:
                add(state.SetClipRect((5.0, 3.0, 29.5, 21.0), combine=CombineMode.REPLACE))
            source = (10, 10, 130, 110) if column == 2 else whole
            sheet.image(metafile, source, (1, 1, 40, 30))
            add(state.Restore(1))
    return sheet.finished()


def averaged_emf():
    """White bitmaps so wide that GDI+ averages them, to a little less than white."""
    info = gdi.header(600, 12, 1, 2) + bytes(4) + b"\xff\xff\xff\0"
    source = info, b"\xff" * (76 * 12)
    records = [gdi.dib_bits(2 + 10 * index, 4, 7 + index, 30, source, (0, 0, 600, 12)) for index in range(3)]
    box = (0, 0, NESTED[0] - 1, NESTED[1] - 1)
    frame = tuple(edge * FRAME_UNITS_PER_PIXEL for edge in box)
    return Metafile.build((*gdi_drawing(), *records), bounds=box, frame=frame, device=DEVICE)


def composited():
    """Images in each mode and quality, over opaque pixels and over translucent ones with stripes of each opacity."""
    writer = Writer()
    writer.add(state.Clear(0xFF8090A0), state.SetCompositingMode(mode=CompositingMode.SOURCE_COPY))
    for row in range(1, 6, 2):
        stripes = [
            ((x * 9 + 3) % 256 << 24 | 0x60C0F0 - x * 0x010203, (4.0 * x, row * 21.0, 4.0, 21.0)) for x in range(32)
        ]
        writer.add(*(FillRects(color, (rect,), color_brush=True) for color, rect in stripes))
    # What gamma correction leaves changes even under transparent pixels.
    writer.add(
        state.SetCompositingMode(mode=CompositingMode.SOURCE_OVER),
        state.SetCompositingQuality(quality=CompositingQuality.GAMMA_CORRECTED),
        *(FillRects(0x40E03010, ((0.0, 21.0 * row + 4, 128.0, 6.0),), color_brush=True) for row in range(6)),
    )
    image, clear = writer.define(1, argb(9, 8)), writer.define(2, argb(9, 8, lambda *at: bytes(4)))
    above = writer.define(3, packed(9, 7, PixelFormat.PARGB_32BPP))
    border = writer.define(4, ImageAttributes(WrapMode.CLAMP, 0x60204030))
    nested = writer.define(5, embedded(averaged_emf())), writer.define(6, embedded(plus_emf()))
    states = (
        (CompositingMode.SOURCE_OVER, CompositingQuality.DEFAULT),
        (CompositingMode.SOURCE_OVER, CompositingQuality.GAMMA_CORRECTED),
        (CompositingMode.SOURCE_COPY, CompositingQuality.GAMMA_CORRECTED),
    )
    whole, plain = (0.0, 0.0, 9.0, 8.0), NO_OBJECT

    def draw(mode, image, source, place, attributes=plain):
        writer.add(SetInterpolationMode(mode=mode))
        if len(place) == 4:
            writer.add(DrawImage(attributes, UnitType.PIXEL, source, place, image=image))
        else:
            writer.add(DrawImagePoints(attributes, UnitType.PIXEL, source, Points.floats(place), image=image))

    for row in range(6):
        mode, quality = states[row // 2]
        writer.add(
            state.SetCompositingMode(mode=mode),
            state.SetCompositingQuality(quality=quality),
            SetWorldTransform((1.0, 0.0, 0.0, 1.0, 0.0, 21.0 * row)),
        )
        draw(Mode.NEAREST_NEIGHBOR, image, whole, (1.0, 1.0, 18.0, 19.0))
        # The source rectangle is larger than the image, and a copy stores what is beside it.
        draw(Mode.BILINEAR, image, (-2.0, -2.0, 12.0, 12.0), (21.0, 1.0, 19.0, 19.0))
        draw(Mode.BICUBIC, image, whole, ((47.0, 0.5), (61.0, 6.0), (42.0, 13.0)))
        draw(Mode.HIGH_QUALITY_BICUBIC, image, (-1.0, -1.0, 11.0, 10.0), (63.0, 1.0, 19.0, 19.0), border)
        draw(Mode.BILINEAR, image, whole, (84.0, 1.0, 9.0, 8.0))
        draw(Mode.BILINEAR, above, (0.0, 0.0, 9.0, 7.0), (94.0, 1.0, 9.0, 7.0))
        draw(Mode.BILINEAR, clear, whole, (84.0, 10.0, 19.0, 10.0))
        draw(Mode.BILINEAR, nested[row % 2], (0.0, 0.0, *map(float, NESTED)), (105.0, 1.0, 22.0, 19.0))
    return picture(writer)


def moved_bmp(bits, offset, *, used=0, size=40, colors=None):
    """A BMP file that gives another place for its pixels than where they are, after ``colors`` colors."""
    plain = bmp(bits)
    colors = (1 << bits if bits <= 8 else 0) if colors is None else colors
    info = bytearray(plain[14:54].ljust(size, b"\0"))
    info[:4], info[32:36] = struct.pack("<I", size), struct.pack("<I", used)
    palette = b"".join(bytes((b, g, r, 0)) for r, g, b in COLORS[:colors])
    pixels = plain[struct.unpack_from("<I", plain, 10)[0] :]
    start = 14 + size + len(palette)
    return b"BM" + struct.pack("<IHHI", start + len(pixels), 0, 0, offset) + bytes(info) + palette + pixels


def bmp_offsets():
    """Offsets into the headers and the palette, which Windows corrects, and in a palette that only may be there."""
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    files = (
        *(moved_bmp(bits, 0) for bits in (1, 4, 8, 16, 24, 32)),
        moved_bmp(4, 54),
        moved_bmp(4, 14 + 40 + 63),
        moved_bmp(4, 54, used=9, colors=9),
        moved_bmp(4, 54, used=99),
        moved_bmp(4, 14 + 108, size=108, used=3),
        moved_bmp(4, 10, size=124, used=3, colors=3),
        moved_bmp(24, 54, used=5),
        moved_bmp(24, 0, used=5, colors=5),
        moved_bmp(24, 53, used=5, colors=5),
        moved_bmp(24, 60, used=5, colors=5),
    )
    for index, data in enumerate(files):
        x, y = index % 5 * 25, index // 5 * 20
        sheet.image(sheet.define(Bitmap.from_file(data)), (0, 0, WIDTH, HEIGHT), (x + 1, y + 1, 2 * WIDTH, 2 * HEIGHT))
    return sheet.finished()


def icon(entries):
    """An ICO file of ``(width, height, data)`` entries: PNG files or DIBs, whose height counts the mask too."""
    head = struct.pack("<HHH", 0, 1, len(entries))
    offset, table, body = 6 + 16 * len(entries), b"", b""
    for width, height, data in entries:
        bits = 32 if data.startswith(b"\x89PNG") else struct.unpack_from("<H", data, 14)[0]
        table += struct.pack("<BBBBHHII", width % 256, height % 256, 0, 0, 1, bits, len(data), offset + len(body))
        body += data
    return head + table + body


def icon_dib(width, height, bits, *, mask=lambda x, y: (x + y) % 5 == 0):
    """A DIB of an icon: colours from ``sample``, and an AND mask that leaves out some pixels."""
    colors = [sample(x, y, width, height) for y in range(height) for x in range(width)]
    table = b""
    if bits <= 8:
        palette = [(i * 37 % 256, i * 91 % 256, i * 53 % 256, 0) for i in range(1 << bits)]
        table = b"".join(bytes(entry) for entry in palette)
        colors = [(x + 3 * y) % (1 << bits) for y in range(height) for x in range(width)]
    rows = []
    for y in reversed(range(height)):
        line = colors[y * width : (y + 1) * width]
        match bits:
            case 32:
                data = b"".join(bytes(pixel) for pixel in line)
            case 24:
                data = b"".join(bytes(pixel[:3]) for pixel in line)
            case _:
                value = 0
                for index in line:
                    value = value << bits | index
                value <<= -width * bits % 8
                data = value.to_bytes((width * bits + 7) // 8, "big")
        rows.append(data.ljust(-(-len(data) // 4) * 4, b"\0"))
    for y in reversed(range(height)):
        value = 0
        for x in range(width):
            value = value << 1 | mask(x, y)
        value <<= -width % 8
        data = value.to_bytes((width + 7) // 8, "big")
        rows.append(data.ljust(-(-len(data) // 4) * 4, b"\0"))
    header = struct.pack("<IiiHHIIiiII", 40, width, 2 * height, 1, bits, 0, 0, 0, 0, 0, 0)
    return header + table + b"".join(rows)


def exif(jpeg, *, dpi=None, orientation=None, jfif=True):
    """A JPEG file with an Exif segment of a resolution and an orientation, and with or without its JFIF one."""
    entries = []
    if dpi is not None:
        entries += [(0x011A, 5, 1, "x"), (0x011B, 5, 1, "y"), (0x0128, 3, 1, 2)]
    if orientation is not None:
        entries.append((0x0112, 3, 1, orientation))
    entries.sort()
    start = 8 + 2 + 12 * len(entries) + 4
    ifd, extra = struct.pack("<H", len(entries)), b""
    for tag, kind, count, value in entries:
        if kind == 5:
            ifd += struct.pack("<HHII", tag, kind, count, start + len(extra))
            extra += struct.pack("<II", dpi[value == "y"], 1)
        else:
            ifd += struct.pack("<HHIHH", tag, kind, count, value, 0)
    tiff = b"II*\0" + struct.pack("<I", 8) + ifd + struct.pack("<I", 0) + extra
    segment = b"\xff\xe1" + struct.pack(">H", 2 + 6 + len(tiff)) + b"Exif\0\0" + tiff
    rest = jpeg[2:]
    if not jfif:
        rest = rest[2 + struct.unpack_from(">H", rest, 2)[0] :]
    return jpeg[:2] + segment + rest


def options():
    """Object clamps, palette flags, icons and Exif files.

    The first two rows enlarge the middle of an image, and a source larger than
    it, with each object clamp. The third has indexed images with each palette
    flag, and the last icons and JPEG files with Exif data, drawn without a scale.
    """
    sheet = Sheet()
    image = sheet.define(argb(8, 6))
    clamps = [sheet.define(ImageAttributes(WrapMode.CLAMP, 0xC0209040, object_clamp)) for object_clamp in (0, 1, 2)]
    tiled = sheet.define(ImageAttributes(WrapMode.TILE_FLIP_X, 0, 1))
    inner, outer = (2, 1.5, 4, 3), (-2, -2, 12, 10)
    cells = (
        (Mode.BILINEAR, inner, clamps[0]),
        (Mode.BILINEAR, inner, clamps[1]),
        (Mode.HIGH_QUALITY_BICUBIC, inner, clamps[0]),
        (Mode.HIGH_QUALITY_BICUBIC, inner, clamps[1]),
        (Mode.BILINEAR, outer, clamps[0]),
        (Mode.HIGH_QUALITY_BILINEAR, outer, clamps[1]),
        (Mode.BILINEAR, outer, tiled),
        (Mode.BICUBIC, inner, clamps[2]),
    )
    for index, (mode, source, attributes) in enumerate(cells):
        x, y = index % 4 * 32, index // 4 * 32
        sheet.mode(mode)
        sheet.image(image, source, (x + 2, y + 2, 28, 26), attributes=attributes)
    for column, flags in enumerate((1, 2, 4, 7)):
        formats = PixelFormat.INDEXED_1BPP, PixelFormat.INDEXED_4BPP, PixelFormat.INDEXED_8BPP
        for row, pixel_format in enumerate(formats):
            bitmap = packed(9, 9, pixel_format)
            bitmap = sheet.define(replace(bitmap, palette=replace(bitmap.palette, flags=flags)))
            sheet.mode(Mode.NEAREST_NEIGHBOR)
            sheet.image(bitmap, (0, 0, 9, 9), (column * 32 + 2 + 10 * row, 66, 9, 9))
            if row:
                sheet.mode(Mode.HIGH_QUALITY_BICUBIC)
                sheet.image(bitmap, (0, 0, 9, 9), (column * 32 + 15 * row - 13, 77, 14, 17))
    icons = (
        icon([(14, 14, icon_dib(14, 14, 32, mask=lambda x, y: 0))]),
        icon([(14, 14, icon_dib(14, 14, 24))]),
        icon([(14, 14, icon_dib(14, 14, 8))]),
        icon([(14, 14, icon_dib(14, 14, 4))]),
        icon([(14, 14, icon_dib(14, 14, 1))]),
        icon([(WIDTH, HEIGHT, png(6, 8)), (14, 14, icon_dib(14, 14, 32))]),
    )
    for index, data in enumerate(icons):
        file = sheet.define(Bitmap.from_file(data))
        sheet.image(file, (0, 0, 14, 14), (index * 16 + 1, 97, 14, 14))
    jpeg = LOSSY_FILES["jpeg-444"]
    photographs = (
        (exif(jpeg, orientation=6), UnitType.PIXEL),
        (exif(jpeg, dpi=(48, 192)), UnitType.INCH),
        (exif(jpeg, dpi=(48, 192), jfif=False), UnitType.INCH),
    )
    for index, (data, unit) in enumerate(photographs):
        file = sheet.define(Bitmap.from_file(data))
        # Twelve by ten pixels at 96 to the inch.
        source = (2, 3, 12, 10) if unit == UnitType.PIXEL else (2 / 96, 3 / 96, 12 / 96, 10 / 96)
        sheet.image(file, source, (97 + index % 2 * 16, 97 + index // 2 * 16, 12, 10), unit=unit)
    return sheet.finished()


def squares_emf():
    """Sixteen squares of their own colours with black edges, which show where a picture goes, at any scale."""
    records = []
    for index in range(16):
        column, row = index % 4, index // 4
        color = (index * 0x3F1D57 + 0x203040) & 0xFFFFFF
        records += [
            *gdi.brush(1 + index % 2, color),
            fixed.Rectangle(12 * column, 10 * row, 12 * column + 13, 10 * row + 11),
        ]
    box = (0, 0, NESTED[0] - 1, NESTED[1] - 1)
    return Metafile.build(records, bounds=box, frame=tuple(edge * FRAME_UNITS_PER_PIXEL for edge in box), device=DEVICE)


def large_metafiles():
    """Metafiles drawn through a bitmap of more than 1024 pixels, which GDI+ makes smaller, and other metafiles.

    Three mirrored EMFs and a turned WMF are much larger than their cells,
    which clip them, with the point ``at`` of the metafile in the middle. The
    last row has a WMF without a placeable header, and texture brushes of each
    kind of metafile.
    """
    sheet = Sheet()
    add, whole = sheet.writer.add, (0, 0, *NESTED)
    squares = sheet.define(embedded(squares_emf()))
    placeable = placeable_wmf((10, 10, 140, 120))
    wmf_file = sheet.define(embedded(placeable))

    def clipped(cell, draw):
        add(state.SetClipRect((*map(float, cell), 64.0, 48.0), combine=CombineMode.REPLACE))
        draw()
        add(state.ResetClip())

    def mirrored(cell, size, at, *, flip_x=True):
        """The corners of a destination of ``size`` mirrored on one axis, with the point ``at`` of the metafile in the middle."""
        (width, height), (u, v) = size, at
        x, y = cell[0] + 32 - u * width / NESTED[0], cell[1] + 24 - v * height / NESTED[1]
        if flip_x:
            x = cell[0] + 32 - (NESTED[0] - u) * width / NESTED[0]
            return ((x + width, y), (x, y), (x + width, y + height))
        y = cell[1] + 24 - (NESTED[1] - v) * height / NESTED[1]
        return ((x, y + height), (x + width, y + height), (x, y))

    sheet.mode(Mode.BILINEAR)
    clipped((0, 0), lambda: sheet.image(squares, whole, mirrored((0, 0), (1600, 300), (12.2, 10.3))))
    clipped((64, 0), lambda: sheet.image(squares, whole, mirrored((64, 0), (1400, 1000), (24.3, 20.4))))
    sheet.mode(Mode.HIGH_QUALITY_BICUBIC)
    clipped((0, 48), lambda: sheet.image(squares, whole, mirrored((0, 48), (300, 1300), (35.8, 29.7), flip_x=False)))
    turn = radians(20)
    (width, height), (u, v) = (1500, 1270), (72.0, 42.0)
    # The point (u, v) of the WMF's source rectangle at the middle of the cell.
    along, across = (u - 10) / 130, (v - 10) / 110
    corner = (
        96 - along * width * cos(turn) + across * height * sin(turn),
        72 - along * width * sin(turn) - across * height * cos(turn),
    )
    points = (
        corner,
        (corner[0] + width * cos(turn), corner[1] + width * sin(turn)),
        (corner[0] - height * sin(turn), corner[1] + height * cos(turn)),
    )
    clipped((64, 48), lambda: sheet.image(wmf_file, (10, 10, 130, 110), points))
    # A WMF without its placeable header, and textures.
    sheet.mode(Mode.BILINEAR)
    bare = sheet.define(MetafileImage(MetafileType.WMF, placeable[22:]))
    sheet.image(bare, (10, 10, 130, 110), (2, 98, 13, 28))
    sheet.image(bare, (0, 0, 1, 1), (16, 98, 13, 28), unit=UnitType.INCH)
    for column, metafile in enumerate((squares_emf(), plus_emf(mixed=True), placeable), 1):
        brush = sheet.define(TextureBrush(WrapMode.TILE_FLIP_XY, embedded(metafile)))
        add(FillRects(brush, ((column * 32 + 2.0, 98.0, 28.0, 28.0),)))
    return sheet.finished()


# Cells of ``wmf_pens``: a pen's style and width, and the scale of the WMF in x and y.
PEN_CELLS = (
    (0, 1, 0.48, 0.66),
    (0, 1, 0.5, 0.5),
    (0, 10, 0.069, 0.44),
    (0, 10, 0.44, 0.069),
    (0, 2, 0.48, 0.66),
    (0, 2, 0.66, 0.48),
    (0, 3, 0.3, 0.32),
    (0, 0, 0.48, 0.66),
    (1, 1, 0.48, 0.66),
    (1, 10, 0.069, 0.44),
    (6, 10, 0.44, 0.069),
    (0, 1, 2.5, 1.5),
    (0, 1, 1.5, 3.0),
    (0, 3, 0.48, 0.66),
    (0, 10, 0.3, 0.3),
    (0, 10, 0.3, 0.303),
)


def pen_wmf(style, width, scale_x, scale_y, *, inch=1440, window=None):
    """Small and larger ellipses and rectangles, and lines, as many pixels apart at any scale.

    ``window`` is ``bounds`` for a file that sets its own mapping, as office suites write them, and
    ``tenth`` for one that sets a window a tenth as large before that.
    """
    bounds = round(30 / scale_x), round(30 / scale_y)
    dc = wmf.Drawing((0, 0, *bounds, inch))
    if window is not None:
        dc.set_map_mode(8)
        if window == "tenth":
            dc.set_window_origin(0, 0)
            dc.set_window_extent(bounds[0] // 10, bounds[1] // 10)
        dc.set_window_origin(0, 0)
        dc.set_window_extent(*bounds)

    def at(*pixels):
        return tuple(round(value * bounds[index % 2] / 30) for index, value in enumerate(pixels))

    dc.brush(0x00FF00)
    dc.pen(style, width, wmf.BLUE)
    dc.ellipse(*at(3, 3, 6, 6))
    dc.ellipse(*at(9, 3, 13, 6))
    dc.rectangle(*at(17, 3, 21, 6))
    dc.ellipse(*at(3, 10, 14, 18))
    dc.rectangle(*at(17, 10, 27, 18))
    dc.move_to(*at(24, 4))
    dc.line_to(*at(28, 4))
    dc.move_to(*at(4, 22))
    dc.line_to(*at(4, 28))
    dc.move_to(*at(9, 22))
    dc.line_to(*at(16, 28))
    dc.polyline((at(20, 22), at(27, 22), at(27, 28)))
    return dc.to_bytes()


def wmf_pens():
    """Placeable WMFs drawn upright at scales of their own in x and y, with pens of each width and style.

    Each cell is one row of ``PEN_CELLS``, from the left and then down.
    """
    writer = Writer()
    writer.add(FillRects(0xFFFFFFFF, ((0.0, 0.0, 128.0, 128.0),), color_brush=True))
    for index, (style, width, scale_x, scale_y) in enumerate(PEN_CELLS):
        writer.define(index, embedded(pen_wmf(style, width, scale_x, scale_y)))
        source = (0.0, 0.0, float(round(30 / scale_x)), float(round(30 / scale_y)))
        x, y = index % 4 * 32 + 1.0, index // 4 * 32 + 1.0
        corners = Points.floats(((x, y), (x + 30, y), (x, y + 30)))
        writer.add(DrawImagePoints(NO_OBJECT, UnitType.PIXEL, source, corners, image=index))
    return picture(writer)


# Cells of ``wmf_pens_in_world``: a world transform's scales in x and y, and a cell of ``PEN_CELLS``.
STRETCHED, UNIFORM, NEARLY = (1.0, 0.75), (0.8, 0.8), (1.0, 0.999)
WORLD_CELLS = (
    *((STRETCHED, cell) for cell in (0, 2, 3, 4, 5, 7, 8, 9, 1, 6, 11, 13)),
    (UNIFORM, 0),
    (UNIFORM, 2),
    (NEARLY, 0),
    (NEARLY, 2),
)


def wmf_pens_in_world():
    """Cells of ``wmf_pens`` as large on the page, under world transforms that scale x and y alike or not.

    Each cell is one row of ``WORLD_CELLS``, from the left and then down.
    """
    writer = Writer()
    writer.add(FillRects(0xFFFFFFFF, ((0.0, 0.0, 128.0, 128.0),), color_brush=True))
    for index, ((across, down), cell) in enumerate(WORLD_CELLS):
        style, width, scale_x, scale_y = PEN_CELLS[cell]
        writer.define(index, embedded(pen_wmf(style, width, scale_x, scale_y)))
        source = (0.0, 0.0, float(round(30 / scale_x)), float(round(30 / scale_y)))
        x, y = index % 4 * 32 + 1.0, index // 4 * 32 + 1.0
        corners = ((x, y), (x + 30, y), (x, y + 30))
        writer.add(SetWorldTransform((across, 0.0, 0.0, down, 0.0, 0.0)))
        points = Points.floats((u / across, v / down) for u, v in corners)
        writer.add(DrawImagePoints(NO_OBJECT, UnitType.PIXEL, source, points, image=index))
    writer.add(ResetWorldTransform())
    return picture(writer)


PRINTER = ReferenceDevice((4800, 6896), (203, 292))  # 600 dots per inch, as files of office suites have.


def corpus_state(writer, attributes):
    """What office suites set before they draw an image: half-pixel offsets, smoothing, pixel units,
    nearest-neighbour filtering and image attributes ``attributes``."""
    writer.add(
        SetPixelOffsetMode(mode=PixelOffsetMode.HALF),
        state.SetAntiAliasMode(anti_alias=True, mode=SmoothingMode.ANTI_ALIAS_8X4),
        state.SetPageTransform(unit=UnitType.PIXEL, scale=1.0),
        SetInterpolationMode(mode=Mode.HIGH_QUALITY_BICUBIC),
        state.GetDC(),
        SetWorldTransform((1.0, 0.0, 0.0, 1.0, 0.0, 0.0)),
        SetInterpolationMode(mode=Mode.NEAREST_NEIGHBOR),
    )
    writer.define(attributes, ImageAttributes(WrapMode.TILE_FLIP_XY))


def printed(wmf_file, size, *, preamble=False, drawn=None, dpi=600, display=False):
    """A file for a device of ``dpi`` dots per inch, a printer unless ``display``, that draws a WMF ``size``
    pixels large from its top left corner, or ``drawn`` pixels large if that is given."""
    drawn = drawn or size
    writer = Writer(dpi=(dpi, dpi), display=display)
    if preamble:
        corpus_state(writer, 1)
    else:
        writer.add(state.SetPageTransform(unit=UnitType.PIXEL, scale=1.0))
    writer.define(0, embedded(wmf_file))
    source = (0.0, 0.0, *map(float, size))
    corners = Points.floats(((0.0, 0.0), (float(drawn[0]), 0.0), (0.0, float(drawn[1]))))
    writer.add(DrawImagePoints(1 if preamble else NO_OBJECT, UnitType.PIXEL, source, corners, image=0))
    # The frame reaches beyond the drawing, so that the cell takes the drawing alone.
    box = (0, 0, drawn[0] + 9, drawn[1] + 9)
    if dpi == 600:
        frame, device = tuple(round(edge * 2540 / 600) for edge in box), PRINTER
    else:
        frame, device = tuple(edge * FRAME_UNITS_PER_PIXEL for edge in box), DEVICE
    return writer.metafile(bounds=box, frame=frame, device=device)


# What ``wmf_pens_in_state`` changes for each pair of cells: the WMF's own mapping and units per inch, the state
# of the file before the draw, and whether the WMF is in a file of its own that the cell stretches.
STATES = (
    ("plain", {}, False, False),
    ("window", {"window": "bounds"}, False, False),
    ("inch", {"inch": 152}, False, False),
    ("preamble", {}, True, False),
    ("printed", {}, False, True),
    ("printed-preamble", {}, True, True),
    ("replica", {"window": "bounds", "inch": 152}, True, True),
    ("tenth", {"window": "tenth"}, False, False),
)


def wmf_pens_in_state():
    """The markers and the arrow of ``wmf_pens`` (its cells 1 and 3) in each of ``STATES``, two cells each."""
    writer = Writer()
    writer.add(FillRects(0xFFFFFFFF, ((0.0, 0.0, 128.0, 128.0),), color_brush=True))
    for index in range(16):
        _, options, preamble, nested = STATES[index // 2]
        style, width, scale_x, scale_y = PEN_CELLS[index % 2 * 2]
        size = round(30 / scale_x), round(30 / scale_y)
        wmf_file = pen_wmf(style, width, scale_x, scale_y, **options)
        x, y = index % 4 * 32 + 1.0, index // 4 * 32 + 1.0
        corners = Points.floats(((x, y), (x + 30, y), (x, y + 30)))
        writer.add(state.Save(stack_index=index))
        if nested:
            writer.define(index, embedded(printed(wmf_file, size, preamble=preamble)))
            source = (0.0, 0.0, *map(float, size))
            writer.add(DrawImagePoints(NO_OBJECT, UnitType.PIXEL, source, corners, image=index))
        else:
            attributes = NO_OBJECT
            if preamble:
                attributes = 50
                corpus_state(writer, attributes)
            writer.define(index, embedded(wmf_file))
            source = (0.0, 0.0, *map(float, size))
            writer.add(DrawImagePoints(attributes, UnitType.PIXEL, source, corners, image=index))
        writer.add(state.Restore(stack_index=index))
    return picture(writer)


# Cells of ``wmf_pens_in_files``: a cell of ``PEN_CELLS``, the resolution of the file that draws it and whether
# that is a printer's, and whether the file draws the WMF as large in x as in y, so that the cell stretches it.
FILE_CELLS = (
    (0, 96, True, True),
    (0, 96, False, True),
    (0, 600, True, True),
    (0, 600, False, False),
    (1, 600, False, True),
    (1, 96, False, True),
    (2, 96, False, True),
    (2, 600, True, True),
    (4, 600, False, True),
    (5, 600, False, True),
    (7, 600, False, True),
    (0, 96, True, False),
    (9, 600, False, True),
    (10, 600, False, True),
    (6, 600, False, True),
    (0, 96, False, False),
)


def wmf_pens_in_files():
    """Cells of ``wmf_pens``, each drawn by a file of its own: for a display or a printer, at 96 or 600 dots per
    inch, and stretched by the cell or drawn by the file at the cell's scale. Each cell is one row of
    ``FILE_CELLS``, from the left and then down."""
    writer = Writer()
    writer.add(FillRects(0xFFFFFFFF, ((0.0, 0.0, 128.0, 128.0),), color_brush=True))
    for index, (cell, dpi, display, stretched) in enumerate(FILE_CELLS):
        style, width, scale_x, scale_y = PEN_CELLS[cell]
        size = round(30 / scale_x), round(30 / scale_y)
        drawn = size if stretched else (30, 30)
        inner = printed(pen_wmf(style, width, scale_x, scale_y), size, drawn=drawn, dpi=dpi, display=display)
        writer.define(index, embedded(inner))
        x, y = index % 4 * 32 + 1.0, index // 4 * 32 + 1.0
        corners = Points.floats(((x, y), (x + 30, y), (x, y + 30)))
        source = (0.0, 0.0, *map(float, drawn))
        writer.add(DrawImagePoints(NO_OBJECT, UnitType.PIXEL, source, corners, image=index))
    return picture(writer)


def tip_tie():
    """A metafile played into 256 by 253 pixels, with a vertex on a tie of 28.4 (see ``tip_tie_cases``).

    By points from part of it as a real file has it, from all of it, and into a rectangle from part of it.
    """
    writer = Writer()
    image = writer.define(1, MetafileImage(MetafileType.EMF, tip_metafile().to_bytes()))
    part = (0.0, 0.0, 330.9371643066406, 242.93414306640625)
    whole = (0.0, 0.0, 330.9371032714844, 242.93411254882812)
    for left, source in ((-132.0, part), (-92.0, whole)):
        corners = ((left, -85.0), (left + 256, -85.0), (left, 168.0))
        writer.add(DrawImagePoints(NO_OBJECT, UnitType.PIXEL, source, Points.floats(corners), image=image))
    writer.add(DrawImage(NO_OBJECT, UnitType.PIXEL, part, (-52.0, -85.0, 256.0, 253.0), image=image))
    return picture(writer)


def cases():
    yield "emfplus-images-formats", formats()
    yield "emfplus-images-filters", filters(PixelOffsetMode.DEFAULT)
    yield "emfplus-images-filters-half", filters(PixelOffsetMode.HALF)
    yield "emfplus-images-wraps", wraps()
    yield "emfplus-images-turns", turns()
    yield "emfplus-images-quarter-turns", quarter_turns()
    yield "emfplus-images-sources", sources()
    yield "emfplus-images-edges", edges()
    yield "emfplus-images-reductions", reductions()
    yield "emfplus-images-files", files()
    yield "emfplus-images-codecs", files_of_windows()
    yield "emfplus-images-decoders", decoders()
    yield "emfplus-images-bmp-offsets", bmp_offsets()
    yield "emfplus-images-metafiles", metafiles()
    yield "emfplus-images-coordinates", coordinates()
    yield "emfplus-images-clips", clips()
    yield "emfplus-images-compositing", composited()
    yield "emfplus-images-options", options()
    yield "emfplus-images-large-metafiles", large_metafiles()
    yield "emfplus-images-wmf-pens", wmf_pens()
    yield "emfplus-images-wmf-pens-in-world", wmf_pens_in_world()
    yield "emfplus-images-wmf-pens-in-state", wmf_pens_in_state()
    yield "emfplus-images-wmf-pens-in-files", wmf_pens_in_files()
    yield "emfplus-images-tip-tie", tip_tie()
