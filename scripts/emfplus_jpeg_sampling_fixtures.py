"""EMF+ sheets of JPEG whose samples have more blocks together than JPEG allows, or are in scans of their own.

Each file has the drawing of emfplus_old_jpeg_fixtures.py, alone or in TIFF, where a tag points to it or it is a strip.
"""

import struct
from itertools import chain

from emfplus_image_fixtures import Sheet
from emfplus_old_jpeg_fixtures import END, HUFFMAN, MARKERS, OTHER_STEPS, STEPS, block, code
from emfplus_refused_tiff_fixtures import (
    BITS,
    GREY,
    HEIGHT_TAG,
    JPEG,
    PHOTOMETRIC,
    RGB,
    ROWS_PER_STRIP,
    SAMPLES,
    SHORT,
    TILE_LENGTH,
    TILE_WIDTH,
    UNDEFINED,
    WIDTH_TAG,
    YCBCR,
    jpeg_page,
    marked_sheet,
    page,
    tiff,
)
from emfplus_tiff_tag_fixtures import SUBSAMPLING, old_jpeg_file

from pillow_wmf.emfplus.constants import InterpolationMode as Mode
from pillow_wmf.emfplus.drawing import FillRects
from pillow_wmf.emfplus.images import Bitmap

# The samples of each scan.
ALL, ALONE, CHROMA_APART, LAST_APART = ((0, 1, 2),), ((0,), (1,), (2,)), ((0,), (1, 2)), ((0, 1), (2,))
GREY_ALONE = ((0,),)
QUARTERS, HALVES, FULL = (((factor, factor), (1, 1), (1, 1)) for factor in (4, 2, 1))
ALL_HALVES = ((2, 2),) * 3
BASELINE, PROGRESSIVE = 0xC0, 0xC2
SIZE, LARGE, SMALL = (40, 20), (40, 40), (24, 16)
JPEG_TABLES = 347


def by(across, down):
    return (across, down), (1, 1), (1, 1)


WIDE, HIGH = by(2, 1), by(1, 2)


def segment(marker, body):
    return bytes((0xFF, marker)) + struct.pack(">H", len(body) + 2) + body


def coded(units, coder, restart=0):
    """The bits that ``coder`` makes of each block of each unit, after the level before it of the same sample."""
    restart, pieces = restart or len(units), []
    for at in range(0, len(units), restart):
        bits, before = "", {}
        for sample, level, *slopes in chain.from_iterable(units[at : at + restart]):
            bits += coder(level, before.get(sample, 0), slopes)
            before[sample] = level
        bits += "1" * (-len(bits) % 8)
        pieces.append(int(bits, 2).to_bytes(len(bits) // 8).replace(b"\xff", b"\xff\0"))
    return pieces[0] + b"".join(MARKERS[at % 8] + piece for at, piece in enumerate(pieces[1:]))


def _whole(level, before, slopes):
    return code(level - before) + "".join(map(code, slopes)) + "0000"


def _halved(level, before, slopes):
    return code((level >> 1) - (before >> 1))


def _last_bit(level, before, slopes):
    return str(level & 1)


def _slopes(level, before, slopes):
    return "".join(map(code, slopes)) + "0000"


def units_of(scan, samplings, size):
    """The blocks that a scan of these samples has together, one after another."""
    most = [max(found) for found in zip(*samplings, strict=True)]
    if len(scan) == 1:
        (sample,) = scan
        columns, rows = (
            -(-length * factor // (8 * largest))
            for length, factor, largest in zip(size, samplings[sample], most, strict=True)
        )
        return [[block(sample, x, y, (5, 3))] for y in range(rows) for x in range(columns)]
    columns, rows = (-(-length // (8 * largest)) for length, largest in zip(size, most, strict=True))
    return [
        [
            block(sample, x * across + h, y * down + v, (5, 3))
            for sample in scan
            for across, down in (samplings[sample],)
            for v in range(down)
            for h in range(across)
        ]
        for y in range(rows)
        for x in range(columns)
    ]


def tables(numbers=(0, 1)):
    """The steps and codes of the first sample, and of the others."""
    steps = STEPS, OTHER_STEPS
    return b"".join(
        segment(0xDB, bytes((number,)) + steps[number])
        + segment(0xC4, bytes((number,)) + HUFFMAN[0])
        + segment(0xC4, bytes((0x10 | number,)) + HUFFMAN[1])
        for number in numbers
    )


def jpeg(samplings=QUARTERS, scans=ALL, size=SIZE, *, refined=None, restart=0, with_tables=True):
    """A JPEG file of so many blocks across and down of each sample, with the samples of each of its scans.

    With the samples of the scans that have the last bit of each level, it is progressive.
    """
    frame = struct.pack(">BHHB", 8, size[1], size[0], len(samplings))
    for sample, (across, down) in enumerate(samplings):
        frame += bytes((sample + 1, across << 4 | down, int(sample > 0)))
    out = b"\xff\xd8" + (tables() if with_tables else b"")
    out += segment(BASELINE if refined is None else PROGRESSIVE, frame)
    out += segment(0xDD, struct.pack(">H", restart)) if restart else b""

    def scan(samples, spectrum, coder):
        listed = b"".join(bytes((sample + 1, 0x11 * (sample > 0))) for sample in samples)
        header = segment(0xDA, bytes((len(samples),)) + listed + spectrum)
        return header + coded(units_of(samples, samplings, size), coder, restart)

    if refined is None:
        out += b"".join(scan(samples, b"\0\x3f\0", _whole) for samples in scans)
    else:
        out += b"".join(scan(samples, b"\0\0\x01", _halved) for samples in scans)
        out += b"".join(scan((sample,), b"\x01\x3f\0", _slopes) for sample in range(len(samplings)))
        out += b"".join(scan(samples, b"\0\0\x10", _last_bit) for samples in refined)
    return out + END


def pointed(data, kind=YCBCR, samples=3, size=SIZE):
    """A TIFF file with a tag that points to the JPEG file."""
    entries = {
        WIDTH_TAG: (SHORT, [size[0]]),
        HEIGHT_TAG: (SHORT, [size[1]]),
        ROWS_PER_STRIP: (SHORT, [size[1]]),
        PHOTOMETRIC: (SHORT, [kind]),
        SAMPLES: (SHORT, [samples]),
        BITS: (SHORT, [8] * samples),
    }
    return old_jpeg_file(data, entries)


def strip(data, kind=YCBCR, samples=3, size=SIZE, extra=()):
    """A TIFF file whose only strip is the JPEG file."""
    return tiff([jpeg_page(samples, kind, data, size, extra=extra)])


def pieces(rows, *, apart=False, tile=None, sampling=None, **details):
    """A TIFF file of strips or tiles that each begin the drawing anew, with their tables in a tag if ``apart``."""
    width, height = LARGE
    if tile:
        count = -(-width // tile[0]) * -(-height // tile[1])
        parts = [jpeg(size=tile, with_tables=not apart, **details)] * count
        entries = {TILE_WIDTH: (SHORT, [tile[0]]), TILE_LENGTH: (SHORT, [tile[1]]), ROWS_PER_STRIP: None}
    else:
        tops = range(0, height, rows)
        parts = [jpeg(size=(width, min(rows, height - top)), with_tables=not apart, **details) for top in tops]
        entries = {ROWS_PER_STRIP: (SHORT, [rows])}
    entries |= {WIDTH_TAG: (SHORT, [width]), HEIGHT_TAG: (SHORT, [height])}
    entries |= {JPEG_TABLES: (UNDEFINED, list(b"\xff\xd8" + tables() + END))} if apart else {}
    entries |= {SUBSAMPLING: (SHORT, sampling)} if sampling else {}
    return tiff([page(3, 8, YCBCR, compression=JPEG, strips=parts, entries=entries)])


def jpeg_files():
    """Windows draws no more than ten blocks together, however many scans there are."""
    yield jpeg()
    yield jpeg(scans=ALONE)
    yield jpeg(scans=CHROMA_APART)
    yield jpeg(refined=ALL)
    yield jpeg(scans=ALONE, refined=ALONE)
    yield jpeg(scans=ALONE, refined=ALL)
    yield jpeg(ALL_HALVES)
    yield jpeg(ALL_HALVES, ALONE)
    yield jpeg(by(3, 3))
    yield jpeg(by(3, 3), ALONE)
    yield jpeg(ALL_HALVES, refined=ALL)
    yield jpeg(scans=LAST_APART)
    yield jpeg(((4, 4), (2, 2), (2, 2)), ALONE)
    yield jpeg(by(4, 2))
    yield jpeg(((4, 4),), GREY_ALONE)
    yield jpeg(((3, 3),), GREY_ALONE)
    yield jpeg(by(4, 3), ALONE)
    yield jpeg(by(3, 4), ALONE)


def pointed_files():
    yield pointed(jpeg())
    yield pointed(jpeg(restart=1))
    yield pointed(jpeg(refined=ALL))
    yield pointed(jpeg(scans=ALONE, refined=ALONE))
    yield pointed(jpeg(FULL, ALONE))
    yield pointed(jpeg(HALVES, ALONE))
    yield pointed(jpeg(HALVES, CHROMA_APART))
    yield pointed(jpeg(HALVES, LAST_APART))
    yield pointed(jpeg(ALL_HALVES))
    yield pointed(jpeg(by(3, 3)))
    yield pointed(jpeg(by(4, 3)))
    yield pointed(jpeg(by(3, 4)))
    yield pointed(jpeg(((4, 4), (2, 2), (2, 2))))
    yield pointed(jpeg(HALVES, refined=ALL))
    yield pointed(jpeg(FULL, refined=ALL))
    yield pointed(jpeg(((1, 1),), GREY_ALONE, refined=GREY_ALONE), GREY, 1)
    yield pointed(jpeg(), RGB)
    yield pointed(jpeg(FULL), RGB)


def colour_files():
    """Each colour sample is repeated, whatever the size of the picture, and so are samples that are RGB."""
    for size in (SIZE, (37, 19)):
        for sampling in (WIDE, HIGH, HALVES):
            yield pointed(jpeg(sampling, size=size), size=size), size
    for sampling in (WIDE, HIGH, HALVES):
        yield pointed(jpeg(sampling), RGB), SIZE
    for sampling, size in ((WIDE, (5, 20)), (HIGH, (40, 1)), (HALVES, (1, 20)), (HALVES, (40, 1)), (HALVES, (1, 1))):
        yield pointed(jpeg(sampling, size=size), size=size), size
    for sampling in (by(4, 1), by(1, 4), by(4, 2), by(2, 4)):
        yield pointed(jpeg(sampling)), SIZE


def strip_files():
    yield strip(jpeg())
    yield strip(jpeg(restart=1))
    yield strip(jpeg(refined=ALL))
    yield strip(jpeg(scans=ALONE, refined=ALONE))
    yield strip(jpeg(scans=CHROMA_APART))
    yield strip(jpeg(scans=LAST_APART))
    yield strip(jpeg(ALL_HALVES))
    yield strip(jpeg(by(3, 3)))
    yield strip(jpeg(by(4, 3)))
    yield strip(jpeg(by(3, 4)))
    yield strip(jpeg(((4, 4), (2, 2), (2, 2))))
    yield strip(jpeg(((2, 2), (2, 1), (2, 1))))
    yield strip(jpeg(), RGB)
    yield strip(jpeg(HALVES), RGB)
    yield strip(jpeg(ALL_HALVES), RGB)
    yield strip(jpeg(ALL_HALVES, ALONE))
    yield strip(jpeg(((1, 1), (4, 4), (1, 1))))
    yield strip(jpeg(HALVES, refined=ALL))


def piece_files():
    yield pieces(32)
    yield pieces(40, apart=True)
    yield pieces(32, apart=True)
    yield pieces(0, tile=(32, 32))
    yield pieces(0, apart=True, tile=(32, 32), refined=ALL)
    yield pieces(32, refined=ALL, restart=1)
    yield pieces(16)
    yield pieces(40, sampling=(4, 4))
    yield pieces(40, sampling=(2, 2))


def ratio_files():
    """Ratios of the colour samples that the other sheets have in fewer kinds of files, or not at all, each with the
    place to draw from. Windows blends them where no tag points to the file. In TIFF, colour of half the height is
    rounded otherwise than in a JPEG file."""
    by_three = by(3, 1), by(1, 3), by(3, 2), by(2, 3)
    larger = by(1, 4), by(2, 4)
    # The samples of colour have a ratio of their own, or as many blocks as the first or more.
    others = (
        ((2, 2), (2, 1), (2, 1)),
        ((2, 2), (1, 2), (1, 2)),
        ((2, 2), (1, 1), (2, 1)),
        ((1, 1), (2, 1), (2, 1)),
    )
    for sampling in (WIDE, HIGH, by(4, 1), by(4, 2), *larger, *by_three):
        yield strip(jpeg(sampling, size=SMALL), size=SMALL), (0, 0)
    yield strip(jpeg(WIDE, size=SMALL), RGB, size=SMALL), (0, 0)
    yield strip(jpeg(WIDE, size=SMALL, refined=ALL), size=SMALL), (0, 0)
    # Where one row of units follows another, and at the end of a picture.
    tall, odd = (24, 40), (23, 35)
    yield strip(jpeg(HIGH, size=tall), RGB, size=tall), (0, 8)
    yield strip(jpeg(HIGH, size=tall, refined=ALL), size=tall), (0, 24)
    yield strip(jpeg(((1, 2), *((1, 1),) * 3), ((0, 1, 2, 3),), size=tall), RGB, 4, tall, extra=(2,)), (0, 8)
    entries = {
        WIDTH_TAG: (SHORT, [odd[0]]),
        HEIGHT_TAG: (SHORT, [odd[1]]),
        ROWS_PER_STRIP: (SHORT, [32]),
        SUBSAMPLING: (SHORT, [1, 2]),
    }
    strips = [jpeg(HIGH, size=(odd[0], rows)) for rows in (32, 3)]
    yield tiff([page(3, 8, YCBCR, compression=JPEG, strips=strips, entries=entries)]), (0, 19)
    for sampling in (*by_three, *others):
        yield pointed(jpeg(sampling, size=SMALL), size=SMALL), (0, 0)
    for sampling in (*by_three, *larger, *others, ((3, 1), (2, 1), (2, 1))):
        yield jpeg(sampling, size=SMALL), (0, 0)


def ratios_sheet():
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    width, height = SMALL
    for index, (data, place) in enumerate(ratio_files()):
        x, y = index % 5 * (width + 1) + 1, index // 5 * (height + 2) + 1
        sheet.image(sheet.define(Bitmap.from_file(data)), (*place, *SMALL), (x, y, *SMALL))
        bar = x + width, y + 2, 1, height - 4
        sheet.writer.add(FillRects(0xFF00FF00, [bar], compressed=True, color_brush=True))
    return sheet.finished()


def cases():
    for name, files in (
        ("jpeg-sampling", jpeg_files()),
        ("old-jpeg-file-sampling", pointed_files()),
        ("tiff-jpeg-sampling", strip_files()),
    ):
        yield (
            f"emfplus-images-{name}",
            marked_sheet(((data, SIZE) for data in files), columns=3, size=SIZE, step=(42, 21)),
        )
    yield "emfplus-images-old-jpeg-file-colour", marked_sheet(colour_files(), columns=3, size=SIZE, step=(42, 21))
    cells = ((data, LARGE) for data in piece_files())
    yield "emfplus-images-tiff-jpeg-pieces", marked_sheet(cells, columns=3, size=LARGE, step=(42, 42))
    yield "emfplus-images-jpeg-ratios", ratios_sheet()
