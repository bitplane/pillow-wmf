"""EMF+ sheets of TIFF files whose tags have types or values that a reader may not expect.

The picture of each differs between a tag that is read and one that counts as
missing. Those with a resolution are drawn from a rectangle in inches, whose
pixels depend on it.
"""

import struct

from emfplus_damaged_image_fixtures import BLACK, FAX_STRIPS, FILL_ORDER, ccitt_page, lzw_tiff
from emfplus_image_fixtures import HEIGHT, WIDTH, Sheet, bmp, exif, jpeg_marker, png, stored
from emfplus_image_rule_fixtures import float_predicted, old_jpeg, pointed_beyond, replaced
from emfplus_lossy_images import FILES as LOSSY_FILES
from emfplus_refused_tiff_fixtures import (
    ASCII,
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
    LONG8,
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
    SBYTE,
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
    WHITE_IS_ZERO,
    WIDTH_TAG,
    YCBCR,
    floats,
    jpeg_page,
    levels,
    packbits,
    page,
    predicted,
    rows,
    tiff,
)

from pillow_wmf.emfplus.constants import InterpolationMode as Mode
from pillow_wmf.emfplus.constants import UnitType
from pillow_wmf.emfplus.drawing import FillRects
from pillow_wmf.emfplus.images import Bitmap

ACROSS, DOWN, RESOLUTION_UNIT, JPEG_TABLES = 282, 283, 296, 347
LZW, PACKBITS = 5, 32773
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
    yield from grey(ROWS_PER_STRIP, (BYTE, UNDEFINED, SLONG, IFD), 3, strips=thirds())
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
        {TILE_OFFSETS: (SHORT, [8]), TILE_COUNTS: (SHORT, [256])},
        {TILE_OFFSETS: (SLONG, [8])},
        {TILE_OFFSETS: (IFD, [8])},
        {TILE_COUNTS: (UNDEFINED, [255])},
    ):
        yield tiff([page(1, 8, GREY, strips=[tile], entries=sixteen | changes)])
    yield from grey(FILL_ORDER, (BYTE, LONG, UNDEFINED), 2)
    for kind in (BYTE, LONG, UNDEFINED):
        yield tiff([float_page(kind)])
    for kind in (BYTE, SHORT, UNDEFINED):
        yield ccitt_page(3, FAX_STRIPS["2d"], t292=(kind, [1]))
    for kind in (SHORT, UNDEFINED, SLONG, IFD):
        yield old_jpeg_file(LOSSY_FILES["jpeg-444"], {JPEG_FORMAT: (kind, [8])})


def float_page(kind, sample_format=3):
    """Greys of 32 bits whose predictor needs a sample format of floating point numbers."""
    numbers = float_predicted([((x * 29 + y * 7) % 256) / 255 for y in range(HEIGHT) for x in range(WIDTH)], WIDTH)
    entries = {PREDICTOR: (SHORT, [3]), SAMPLE_FORMAT: one(kind, sample_format)}
    return page(1, 32, GREY, compression=DEFLATE, strips=[stored(numbers)], entries=entries)


def more_type_files():
    """The other types of the tags that Windows reads in some that TIFF does not give them, and of a few more."""
    yield from grey(BITS, (SBYTE, SSHORT, SRATIONAL, FLOAT, DOUBLE, LONG8), 4, bits=4)
    fields, strips = page(1, 4, GREY)
    yield tiff([(fields | {BITS: (RATIONAL, [8, 2])}, strips)])
    for kind in (SBYTE, SSHORT, SLONG, RATIONAL, SRATIONAL, FLOAT, DOUBLE, IFD):
        yield tiff([float_page(kind)])
    for kind in (SBYTE, SSHORT, SLONG, RATIONAL, IFD):
        yield tiff([page(4, 8, RGB, entries={EXTRA_SAMPLES: one(kind, 1)})])
    yield from grey(PHOTOMETRIC, (IFD, SSHORT), GREY)
    yield from grey(ROWS_PER_STRIP, (LONG, SSHORT, RATIONAL), 3, strips=thirds())
    for kind in (SSHORT, IFD):
        yield tiff([page(4, 8, RGB, entries={SAMPLES: one(kind, 4)})])
    yield tiff([page(3, 8, RGB, strips=rows(3, 8, planes=True), entries={PLANAR: one(IFD, 2)})])
    entries = {PREDICTOR: one(IFD, 2)}
    yield tiff([page(3, 8, RGB, compression=DEFLATE, strips=[predicted(3, 8)], entries=entries)])
    yield from grey(FILL_ORDER, (IFD,), 2)
    for kind in (SLONG, IFD):
        yield ccitt_page(3, FAX_STRIPS["2d"], t292=(kind, [1]))
    yield tiff([page(1, 8, GREY, entries={WIDTH_TAG: (LONG, [WIDTH]), HEIGHT_TAG: (LONG, [HEIGHT])})])
    entries = {TILE_WIDTH: (LONG, [16]), TILE_LENGTH: (LONG, [16])}
    yield tiff([page(1, 8, GREY, strips=[rows(1, 8, width=16, height=16)], entries=entries)])


def sample_format_files():
    """Sample formats below zero in the types that have such numbers, of samples whose picture depends on the format
    and of others; and floating point numbers in the byte orders and compressions."""
    for kind in (SBYTE, SSHORT, SLONG, SRATIONAL):
        yield from grey(SAMPLE_FORMAT, (kind,), -1)
    yield from grey(SAMPLE_FORMAT, (SHORT,), 0xFFFF)
    yield from grey(SAMPLE_FORMAT, (LONG,), 0xFFFFFFFF)
    yield from grey(SAMPLE_FORMAT, (SSHORT,), -3, bits=4)
    yield from grey(SAMPLE_FORMAT, (SSHORT,), -1, bits=16)
    yield from grey(SAMPLE_FORMAT, (SSHORT,), -1, compression=DEFLATE, strips=[stored(rows(1, 8))])
    yield from grey(SAMPLE_FORMAT, (SSHORT,), -1, compression=UNKNOWN)
    yield from grey(SAMPLE_FORMAT, (SSHORT,), -3, bits=32, strips=[floats(1)])
    for bits, *formats in (
        (8, -1, -1, -1),
        (8, 1, -1, 1),
        (16, -1, -1, -1),
        (16, 1, -1, 1),
        (16, 0xFFFF, 0xFFFF, 0xFFFF),
        (16, 0, 0, 0),
        (16, 7, 7, 7),
        (16, -2, -2, -2),
        (16, 0xFFFE, 0xFFFE, 0xFFFE),
        (16, 0x10001, 0x10001, 0x10001),
        (16, 0x10002, 0x10002, 0x10002),
        (16, 0x10003, 0x10003, 0x10003),
        (16, 2 - 0x10000, 2 - 0x10000, 2 - 0x10000),
        (16, 3 - 0x10000, 3 - 0x10000, 3 - 0x10000),
        (16, -1, 3, 3),
        (16, 3, -1, -1),
        (16, 1, 2, 2),
    ):
        entries = {SAMPLE_FORMAT: one(SLONG, *formats)}
        yield tiff([page(3, bits, RGB, entries=entries)])
    strips = [rows(3, 12, values=lambda x, y, *_: [level >> 4 for level in levels(x, y, 3, 16)])]
    yield tiff([page(3, 12, RGB, strips=strips, entries={SAMPLE_FORMAT: one(SLONG, -1, -1, -1)})])
    yield tiff([page(1, 8, PALETTE, entries={SAMPLE_FORMAT: one(SSHORT, -1)})])
    jpeg = LOSSY_FILES["jpeg-444"]
    entries = {SAMPLE_FORMAT: one(SSHORT, -1, -1, -1)}
    fields, strips = jpeg_page(3, YCBCR, jpeg, (24, 20))
    yield tiff([(fields | entries, strips)])
    yield old_jpeg_file(jpeg, entries)
    yield tiff([float_page(SSHORT, -3)])
    little = floats(1)
    big = b"".join(little[at : at + 4][::-1] for at in range(0, len(little), 4))
    for order, plain in (("<", little), (">", big)):
        for compression, strip in (
            (1, plain),
            (DEFLATE, stored(plain)),
            (LZW, lzw_tiff(plain)),
            (PACKBITS, packbits(plain)),
            (DEFLATE, stored(plain)[:200]),  # Cut short.
        ):
            entries = {SAMPLE_FORMAT: (SHORT, [3])}
            fields = page(1, 32, GREY, compression=compression, strips=[strip], entries=entries, order=order)
            yield tiff([fields], order)
        yield tiff([float_page(SHORT)], order)  # The predictor has the highest bytes first in any file.
    yield tiff([page(1, 32, WHITE_IS_ZERO, compression=DEFLATE, strips=[stored(big)], entries=entries)], ">")


def thirds(depth=8):
    return [rows(1, depth, top=top, height=min(3, HEIGHT - top)) for top in range(0, HEIGHT, 3)]


def place_files():
    """Sizes of strips that are not read, and places of strips beside those of tiles."""
    three = {ROWS_PER_STRIP: (SHORT, [3])}
    plain, packed = thirds(), [stored(strip) for strip in thirds()]
    sizes = [len(strip) for strip in packed]
    for kind in (IFD, ASCII, RATIONAL):
        entries = three | {STRIP_COUNTS: one(kind, *map(len, plain))}
        yield tiff([page(1, 8, GREY, strips=plain, entries=entries)])
        whole = stored(rows(1, 8))
        entries = {STRIP_COUNTS: one(kind, len(whole))}
        yield tiff([page(1, 8, GREY, compression=DEFLATE, strips=[whole], entries=entries)])
        entries = three | {STRIP_COUNTS: one(kind, *sizes)}
        yield tiff([page(1, 8, GREY, compression=DEFLATE, strips=packed, entries=entries)])
    yield pointed_beyond(tiff([page(1, 8, GREY, strips=plain, entries=three)]), STRIP_COUNTS, kind=LONG, count=3)
    yield pointed_beyond(tiff([page(1, 8, GREY, strips=plain, entries=three)]), STRIP_OFFSETS, kind=LONG, count=3)
    # The places of strips and of tiles are different ones of the same bytes.
    tile = rows(1, 8, width=16, height=16)
    size = {TILE_WIDTH: (SHORT, [16]), TILE_LENGTH: (SHORT, [16])}
    strips = {STRIP_OFFSETS: (LONG, [8]), STRIP_COUNTS: (LONG, [WIDTH * HEIGHT])}
    tiles = {TILE_OFFSETS: (LONG, [40]), TILE_COUNTS: (LONG, [216])}
    for entries in (strips | tiles, size | strips, size | strips | tiles, tiles, {TILE_LENGTH: (SHORT, [16])} | tiles):
        fields, _ = page(1, 8, GREY, entries=entries)
        yield replaced(tiff([(fields, [tile])]), fields)  # With no places but those given.


def split_jpeg(jpeg):
    """The tables of a JPEG file, and the rest of it, as TIFF keeps them."""
    tables, rest, at = b"", b"", 2
    while jpeg[at + 1] != 0xDA:
        end = at + 2 + int.from_bytes(jpeg[at + 2 : at + 4])
        if jpeg[at + 1] in (0xDB, 0xC4):
            tables += jpeg[at:end]
        else:
            rest += jpeg[at:end]
        at = end
    return b"\xff\xd8" + tables + b"\xff\xd9", b"\xff\xd8" + rest + jpeg[at:]


def jpeg_files():
    """JPEG with its tables in a tag, and JPEG of the old kind with numbers that a JPEG header cannot hold."""
    tables, rest = split_jpeg(LOSSY_FILES["jpeg-grey"])
    for kind in (UNDEFINED, BYTE):
        fields, strips = jpeg_page(1, GREY, rest, (24, 20))
        yield tiff([(fields | {JPEG_TABLES: (kind, tables)}, strips)])
    for kind in (LONG, SHORT, UNDEFINED, SLONG, IFD):  # A length that leaves no picture.
        yield old_jpeg_file(LOSSY_FILES["jpeg-444"], {JPEG_LENGTH: (kind, [2])})
    for changes in (
        {WIDTH_TAG: (LONG, [70000])},
        {HEIGHT_TAG: (LONG, [70000])},
        {SUBSAMPLING: (SHORT, [300, 1])},
        {SUBSAMPLING: (SHORT, [0, 0])},
        {SUBSAMPLING: (SSHORT, [-1, 1])},
    ):
        yield old_jpeg((3, 3, 3), changes=changes)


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
    for kind in (BYTE, IFD):
        yield {ACROSS: (RATIONAL, [20, 1]), DOWN: (RATIONAL, [20, 1]), RESOLUTION_UNIT: (kind, [CENTIMETRE])}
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


def other_resolution_files():
    """Resolutions of nothing or below zero in the other kinds of files."""
    some = 2835  # A metre, 72 an inch.
    for pair in ((some, some), (0, some), (some, 0), (-some, some), (some, -some), (-some, -some)):
        data = bytearray(bmp(8))
        struct.pack_into("<ii", data, 38, *pair)
        yield bytes(data)
    for pair in ((some, some, 1), (0, some, 1), (some, 0, 1), (some, some, 0)):
        yield png(0, 8, before=[(b"pHYs", struct.pack(">IIB", *pair))])
    jpeg = LOSSY_FILES["jpeg-444"]
    for unit, *pair in ((1, 72, 72), (1, 0, 72), (1, 72, 0), (0, 72, 72), (3, 72, 72)):
        data = bytearray(jpeg)
        struct.pack_into(">BHH", data, jpeg_marker(data, 0xE0) + 7, unit, *pair)
        yield bytes(data)
    tagged = exif(jpeg, dpi=(48, 192), jfif=False)
    yield tagged
    for old, new in ((48, (0, 0)), (192, (0, 0)), (192, (1, 0)), (48, (0, 1))):
        yield tagged.replace(struct.pack("<II", old, 1), struct.pack("<II", *new))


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
    }
    fields, _ = page(4, 8, RGB, extra=(2,), entries=entries)
    return replaced(tiff([page(1, 8, GREY, strips=[ramp])]), fields), height  # Without their sizes, to save space.


def cells(files):
    for data in files:
        yield data, (0, 0, WIDTH, HEIGHT), UnitType.PIXEL


def place_cells():
    yield from cells(place_files())
    data, height = many_strips()
    yield data, (0, height - HEIGHT, 1, HEIGHT), UnitType.PIXEL


def resolution_cells(files):
    for data in files:
        yield data, (0, 0, WIDTH / 96, HEIGHT / 96), UnitType.INCH


def sheet_of(cells):
    """The files in a grid at their size, each with a black bar after it."""
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    for index, (data, source, unit) in enumerate(cells):
        x, y = index % COLUMNS * (WIDTH + 1) + 4, index // COLUMNS * (HEIGHT + 1) + 1
        sheet.image(sheet.define(Bitmap.from_file(data)), source, (x, y, WIDTH, HEIGHT), unit=unit)
        sheet.writer.add(FillRects(BLACK, [(x + WIDTH, y, 1, HEIGHT)], compressed=True, color_brush=True))
    return sheet.finished()


def sheets():
    """The cells of each sheet by the end of its name."""
    return {
        "tiff-tag-types": cells(type_files()),
        "tiff-more-tag-types": cells(more_type_files()),
        "tiff-tag-places": place_cells(),
        "tiff-sample-formats": cells(sample_format_files()),
        "tiff-tag-jpeg": cells(jpeg_files()),
        "tiff-resolutions": resolution_cells(resolution_files()),
        "odd-resolutions": resolution_cells(other_resolution_files()),
    }


def cases():
    for name, found in sheets().items():
        yield f"emfplus-images-{name}", sheet_of(found)
