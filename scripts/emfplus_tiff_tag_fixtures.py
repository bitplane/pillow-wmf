"""An EMF+ sheet of TIFF files whose tags have types or values that a reader may not expect.

The picture of each differs between a tag that is read and one that counts as
missing. Those with a resolution are drawn from a rectangle in inches, whose
pixels depend on it.
"""

import struct

from emfplus_damaged_image_fixtures import BLACK, FAX_STRIPS, FILL_ORDER, ccitt_page
from emfplus_image_fixtures import HEIGHT, WIDTH, Sheet, stored
from emfplus_image_rule_fixtures import float_predicted, old_jpeg
from emfplus_lossy_images import FILES as LOSSY_FILES
from emfplus_refused_tiff_fixtures import (
    BITS,
    BYTE,
    COLORMAP,
    COMPRESSION,
    DEFLATE,
    DOUBLE,
    EXTRA_SAMPLES,
    FLOAT,
    FORMS,
    GREY,
    HEIGHT_TAG,
    IFD,
    JPEG_FORMAT,
    JPEG_LENGTH,
    LONG,
    OLD_JPEG,
    PAIRS,
    PALETTE,
    PHOTOMETRIC,
    PLANAR,
    PREDICTOR,
    RATIONAL,
    RGB,
    ROWS_PER_STRIP,
    SAMPLE_FORMAT,
    SAMPLES,
    SHORT,
    SLONG,
    SRATIONAL,
    SSHORT,
    STRIP_COUNTS,
    STRIP_OFFSETS,
    SUBSAMPLING,
    TILE_COUNTS,
    TILE_LENGTH,
    TILE_OFFSETS,
    TILE_WIDTH,
    UNDEFINED,
    UNKNOWN,
    WIDTH_TAG,
    YCBCR,
    jpeg_page,
    page,
    predicted,
    rows,
    tiff,
)

from pillow_wmf.emfplus.constants import InterpolationMode as Mode
from pillow_wmf.emfplus.constants import UnitType
from pillow_wmf.emfplus.drawing import FillRects
from pillow_wmf.emfplus.images import Bitmap

ACROSS, DOWN, RESOLUTION_UNIT, T4_OPTIONS, JPEG_RESTART = 282, 283, 296, 292, 515
NO_UNIT, INCH, CENTIMETRE = 1, 2, 3
COLUMNS = 10
MANY = 0x10000  # More values than a count of 16 bits holds.


def one(kind, *numbers):
    """An entry of one value for each number, of any type."""
    return kind, [part for number in numbers for part in ((number, 1) if kind in PAIRS else (number,))]


def grey(tag, kinds, *numbers, bits=8, **options):
    for kind in kinds:
        yield tiff([page(1, bits, GREY, entries={tag: one(kind, *numbers)}, **options)])


def type_files():
    """Each tag in types that TIFF does not give it, and in those that readers should accept in their place."""
    yield from grey(COMPRESSION, sorted(FORMS.keys() - {2, SHORT}), DEFLATE, strips=[stored(rows(1, 8))])
    yield from grey(WIDTH_TAG, (BYTE, UNDEFINED, SLONG, FLOAT, IFD), WIDTH)
    yield from grey(HEIGHT_TAG, (BYTE, UNDEFINED, SLONG), HEIGHT)
    yield from grey(BITS, (BYTE, LONG, UNDEFINED, SLONG, RATIONAL, IFD), 4, bits=4)
    yield from grey(PHOTOMETRIC, (BYTE, LONG, UNDEFINED, SLONG, RATIONAL, FLOAT), GREY)
    for kind in (BYTE, LONG, UNDEFINED, SLONG, FLOAT):
        yield tiff([page(4, 8, RGB, entries={SAMPLES: one(kind, 4)})])
    thirds = [rows(1, 8, top=top, height=min(3, HEIGHT - top)) for top in range(0, HEIGHT, 3)]
    yield from grey(ROWS_PER_STRIP, (BYTE, UNDEFINED, SLONG, IFD), 3, strips=thirds)
    yield from grey(STRIP_OFFSETS, (SSHORT, UNDEFINED, SLONG, IFD, FLOAT), 8)
    yield from grey(STRIP_COUNTS, (BYTE, SSHORT, UNDEFINED, SLONG, IFD), WIDTH * HEIGHT)
    for kind in (BYTE, LONG, UNDEFINED):
        yield tiff([page(3, 8, RGB, strips=rows(3, 8, planes=True), entries={PLANAR: one(kind, 2)})])
    for kind in (BYTE, LONG, UNDEFINED, FLOAT):
        entries = {PREDICTOR: one(kind, 2)}
        yield tiff([page(3, 8, RGB, compression=DEFLATE, strips=[predicted(3, 8)], entries=entries)])
    fields, strips = page(1, 4, PALETTE)
    colors = fields[COLORMAP][1]
    for kind, values in (
        (BYTE, [color >> 8 for color in colors]),
        (LONG, colors),
        (SSHORT, [color >> 1 for color in colors]),
        (UNDEFINED, [color >> 8 for color in colors]),
        (UNDEFINED, struct.pack(f"<{len(colors)}H", *colors)),
    ):
        yield tiff([(fields | {COLORMAP: (kind, values)}, strips)])
    for kind in (BYTE, LONG, UNDEFINED):
        yield tiff([page(4, 8, RGB, entries={EXTRA_SAMPLES: one(kind, 1)})])  # Premultiplied alpha.
    tile = rows(1, 8, width=16, height=16)
    sixteen = {TILE_WIDTH: (SHORT, [16]), TILE_LENGTH: (SHORT, [16])}
    for changes in (
        {TILE_WIDTH: (BYTE, [16]), TILE_LENGTH: (BYTE, [16])},
        {TILE_WIDTH: (UNDEFINED, [16])},
        {TILE_LENGTH: (UNDEFINED, [16])},
        {TILE_OFFSETS: (SLONG, [8])},
        {TILE_OFFSETS: (IFD, [8])},
        {TILE_COUNTS: (UNDEFINED, [255])},
    ):
        yield tiff([page(1, 8, GREY, strips=[tile], entries=sixteen | changes)])
    yield from grey(FILL_ORDER, (BYTE, LONG, UNDEFINED), 2)
    floats = float_predicted([((x * 29 + y * 7) % 256) / 255 for y in range(HEIGHT) for x in range(WIDTH)], WIDTH)
    for kind in (BYTE, LONG, UNDEFINED):
        entries = {PREDICTOR: (SHORT, [3]), SAMPLE_FORMAT: one(kind, 3)}
        yield tiff([page(1, 32, GREY, compression=DEFLATE, strips=[stored(floats)], entries=entries)])
    for kind in (BYTE, SHORT, UNDEFINED):
        yield ccitt_page(3, FAX_STRIPS["2d"], t292=(kind, [1]))
    for kind in (SHORT, UNDEFINED, SLONG, IFD):
        yield old_jpeg_file(LOSSY_FILES["jpeg-444"], {JPEG_FORMAT: (kind, [8])})


def old_jpeg_file(jpeg, changes):
    """JPEG of the old kind, as a file that a tag points to."""
    entries = {
        WIDTH_TAG: (SHORT, [24]),
        HEIGHT_TAG: (SHORT, [20]),
        ROWS_PER_STRIP: (SHORT, [20]),
        JPEG_FORMAT: (LONG, [8]),
        JPEG_LENGTH: (LONG, [len(jpeg)]),
    }
    return tiff([page(3, 8, YCBCR, compression=OLD_JPEG, strips=[jpeg], entries=entries | changes)])


def resolutions():
    """Entries of the resolution across and down, and of its unit."""
    seventy = RATIONAL, [72, 1]
    inch = {RESOLUTION_UNIT: (SHORT, [INCH])}
    yield {}
    yield inch | {ACROSS: seventy, DOWN: seventy}
    yield inch | {ACROSS: (RATIONAL, [48, 1]), DOWN: (RATIONAL, [150, 2])}
    yield {ACROSS: (RATIONAL, [20, 1]), DOWN: (RATIONAL, [30, 1]), RESOLUTION_UNIT: (SHORT, [CENTIMETRE])}
    yield {ACROSS: seventy, DOWN: seventy, RESOLUTION_UNIT: (SHORT, [NO_UNIT])}
    yield {ACROSS: seventy, DOWN: seventy}
    yield {ACROSS: seventy, DOWN: seventy, RESOLUTION_UNIT: (SHORT, [0])}
    yield {ACROSS: seventy, DOWN: seventy, RESOLUTION_UNIT: (SHORT, [4])}
    yield {ACROSS: (RATIONAL, [20, 1]), DOWN: (RATIONAL, [20, 1]), RESOLUTION_UNIT: (LONG, [CENTIMETRE])}
    for pair in ((0, 0), (1, 0), (0, 1)):
        yield inch | {ACROSS: (RATIONAL, pair), DOWN: (RATIONAL, pair)}
        yield inch | {ACROSS: (RATIONAL, pair), DOWN: seventy}
        yield inch | {ACROSS: seventy, DOWN: (RATIONAL, pair)}
    yield inch | {ACROSS: (SRATIONAL, [-72, 1]), DOWN: (SRATIONAL, [-72, 1])}
    yield inch | {ACROSS: (SRATIONAL, [72, 1]), DOWN: (SRATIONAL, [72, 1])}
    yield inch | {ACROSS: (RATIONAL, [2**32 - 72, 1]), DOWN: (RATIONAL, [2**32 - 72, 1])}
    yield inch | {ACROSS: seventy}
    yield inch | {DOWN: seventy}
    for kind in (SHORT, LONG, UNDEFINED, FLOAT, DOUBLE):
        yield inch | {ACROSS: (kind, [72]), DOWN: (kind, [72])}
    yield inch | {ACROSS: (RATIONAL, [72, 1, 48, 1]), DOWN: (RATIONAL, [72, 1, 48, 1])}


def resolution_files():
    for entries in resolutions():
        yield tiff([page(1, 8, GREY, entries=entries)])
    entries = {ACROSS: (RATIONAL, [48, 1]), DOWN: (RATIONAL, [48, 1]), RESOLUTION_UNIT: (SHORT, [INCH])}
    jpeg = LOSSY_FILES["jpeg-444"]
    yield old_jpeg_file(jpeg, entries)
    fields, strips = jpeg_page(1, GREY, LOSSY_FILES["jpeg-grey"], (24, 20))
    yield tiff([(fields | entries, strips)])
    yield tiff([page(1, 8, GREY, compression=UNKNOWN, entries=entries)])


def many_strips():
    """More strips than 16 bits count, of a pixel each in planes, all from one ramp of greys."""
    height = MANY // 4 + HEIGHT
    ramp = bytes((9 * step) % 256 for step in range(256))
    places = [8 + (row * (plane + 1)) % 256 for plane in range(4) for row in range(height)]
    entries = {
        WIDTH_TAG: (SHORT, [1]),
        HEIGHT_TAG: (SHORT, [height]),
        ROWS_PER_STRIP: (SHORT, [1]),
        PLANAR: (SHORT, [2]),
        STRIP_OFFSETS: (SHORT, places),
        STRIP_COUNTS: (SHORT, [1] * len(places)),
    }
    return tiff([page(4, 8, RGB, strips=[ramp], extra=(2,), entries=entries)]), height


def old_table_files():
    """JPEG of the old kind with tables in tags, and numbers that the header of a JPEG file cannot hold."""
    for changes in (
        {WIDTH_TAG: (LONG, [70000])},
        {HEIGHT_TAG: (LONG, [70000])},
        {JPEG_RESTART: (LONG, [70000])},
        {SUBSAMPLING: (SHORT, [300, 1])},
        {SUBSAMPLING: (SHORT, [2])},
        {SUBSAMPLING: (SHORT, [0, 0])},
        {SUBSAMPLING: (SSHORT, [-1, 1])},
    ):
        yield old_jpeg((3, 3, 3), changes=changes)


def cells():
    """Files with the rectangle to draw of each, and its unit."""
    whole = (0, 0, WIDTH, HEIGHT), UnitType.PIXEL
    for data in type_files():
        yield data, *whole
    for data in resolution_files():
        yield data, (0, 0, WIDTH / 96, HEIGHT / 96), UnitType.INCH
    data, height = many_strips()
    yield data, (0, height - HEIGHT, 1, HEIGHT), UnitType.PIXEL
    for data in old_table_files():
        yield data, *whole


def sheet():
    """The files in a grid at their size, each with a black bar after it."""
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    for index, (data, source, unit) in enumerate(cells()):
        x, y = index % COLUMNS * (WIDTH + 1) + 4, index // COLUMNS * (HEIGHT + 1) + 1
        sheet.image(sheet.define(Bitmap.from_file(data)), source, (x, y, WIDTH, HEIGHT), unit=unit)
        sheet.writer.add(FillRects(BLACK, [(x + WIDTH, y, 1, HEIGHT)], compressed=True, color_brush=True))
    return sheet.finished()


def cases():
    yield "emfplus-images-tiff-tag-types", sheet()
