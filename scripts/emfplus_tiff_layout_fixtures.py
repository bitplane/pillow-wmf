"""EMF+ sheets of TIFF files in every layout of samples: how many, of how many bits, what they stand for, and whether
they are in planes. Windows opens some of them only.

Each sheet begins with a plain file of greys, as a sign that the others were tried.
"""

import struct

from emfplus_image_fixtures import HEIGHT, WIDTH, stored
from emfplus_image_rule_fixtures import lzw_tiff, predicted_rows, reversed_bits
from emfplus_refused_tiff_fixtures import (
    BITS,
    CIELAB,
    COLORMAP,
    DEFLATE,
    GREY,
    ICCLAB,
    LONG,
    PALETTE,
    PHOTOMETRIC,
    PLANAR,
    PREDICTOR,
    RGB,
    SAMPLE_FORMAT,
    SAMPLES,
    SEPARATED,
    SHORT,
    SUBFILE,
    SUBSAMPLING,
    TILE_LENGTH,
    TILE_WIDTH,
    UNKNOWN,
    WHITE_IS_ZERO,
    WIDTH_TAG,
    YCBCR,
    levels,
    packbits,
    page,
    rows,
    tiff,
)
from emfplus_tiff_tag_fixtures import FILL_ORDER, cells, sheet_of

LZW, PACKBITS, SGI_LOG = 5, 32773, 34676
UNSPECIFIED, PREMULTIPLIED, STRAIGHT = 0, 1, 2
MASK, ITULAB, FILTERS, LOG_L, LOG_LUV, LINEAR_RAW = 4, 10, 32803, 32844, 32845, 34892
SIGNED, FLOATS, NO_FORMAT, COMPLEX_INTEGERS, COMPLEX = 2, 3, 4, 5, 6
WHOLE = (1, 2, 4, 8, 16, 32)
ODD = (3, 5, 6, 7, 9, 10, 11, 12, 13, 14, 15)
TILE = 16


def deep_levels(x, y, channels, bits):
    """``levels`` of 16 bits, cut to ``bits`` or repeated to fill them."""
    values = levels(x, y, channels, 16)
    if bits <= 16:
        return [value >> 16 - bits for value in values]
    return [value << bits - 16 | value >> max(0, 32 - bits) for value in values]


def packed(numbers, bits, order):
    """Numbers of any size, those of whole bytes in the order of the file."""
    if bits >= 8 and bits % 8 == 0:
        return b"".join(number.to_bytes(bits // 8, "little" if order == "<" else "big") for number in numbers)
    digits = "".join(f"{number:0{bits}b}" for number in numbers)
    size = -(-len(digits) // 8)
    return int(digits.ljust(8 * size, "0"), 2).to_bytes(size, "big")


def color_table(count):
    """``count`` colours of 16 bits, all different, as a tag has them: the reds first."""
    colors = [
        ((index * 40503 + 9000) & 0xFFFF, (index * 257 + 300) & 0xFFFF, (65535 - index * 25717) & 0xFFFF)
        for index in range(count)
    ]
    return [color[channel] for channel in range(3) for color in colors]


def indexes(count):
    """Indexes that reach over ``count`` colours, and two further samples."""

    def values(x, y, channels, bits):
        index = (x + y * WIDTH) * max(count // (WIDTH * HEIGHT), 1) % count
        further = (x * 40 + y * 11) % 256 * (257 if bits == 16 else 1)
        return [index, further & (1 << bits) - 1, 7 & (1 << bits) - 1][:channels]

    return values


def floats(form):
    """The 8-bit levels as floating point numbers of a struct format."""

    def values(x, y, channels, bits):
        return [int.from_bytes(struct.pack("<" + form, level / 255), "little") for level in levels(x, y, channels, 8)]

    return values


def layout(
    kind,
    bits,
    channels=1,
    *,
    values=deep_levels,
    planes=False,
    extra=(),
    sample_format=None,
    order="<",
    compression=1,
    pack=bytes,
    tiled=False,
    colors=None,
    entries=(),
):
    """A file of samples in any layout, whose photometric interpretation is ``kind``, or none.

    ``pack`` compresses its strips; ``colors`` is the size of its colour table, by default as many as the indexes
    can name, up to 256."""
    width, height = (TILE, TILE) if tiled else (WIDTH, HEIGHT)
    pixels = [
        [values(min(x, WIDTH - 1), min(y, HEIGHT - 1), channels, bits) for x in range(width)] for y in range(height)
    ]
    if planes:
        lines = [[[pixel[channel] for pixel in row] for row in pixels] for channel in range(channels)]
    else:
        lines = [[[value for pixel in row for value in pixel] for row in pixels]]
    strips = [pack(b"".join(packed(line, bits, order) for line in strip)) for strip in lines]
    entries = dict(entries)
    if planes:
        entries[PLANAR] = SHORT, [2]
    if sample_format is not None:
        entries[SAMPLE_FORMAT] = SHORT, [sample_format] * channels
    if tiled:
        entries |= {TILE_WIDTH: (SHORT, [TILE]), TILE_LENGTH: (SHORT, [TILE])}
    if kind == PALETTE:
        entries.setdefault(COLORMAP, (SHORT, color_table(colors or min(1 << bits, 256))))
    entries[BITS] = SHORT, [bits] * channels
    options = {"strips": strips, "extra": extra, "order": order, "compression": compression, "entries": entries}
    fields, _ = page(channels, 8, GREY if kind is None else kind, **options)
    if kind is None:
        del fields[PHOTOMETRIC]
    return tiff([(fields, strips)], order)


def index_files():
    for bits in (1, 2, 4, 8):
        yield layout(PALETTE, bits, values=indexes(1 << bits))
    sixteen = {"values": indexes(256), "colors": 256}
    for count in (256, 200):
        for order in "<>":
            yield layout(PALETTE, 16, values=indexes(count), order=order, colors=count)
    yield layout(PALETTE, 16, values=indexes(4096), colors=4096)
    yield layout(PALETTE, 16, values=indexes(65536), colors=256)  # Indexes beyond the colours.
    yield layout(PALETTE, 16, values=lambda x, y, *_: [(x + y * WIDTH) % 256 * 256], colors=256)
    yield layout(PALETTE, 16, compression=DEFLATE, pack=stored, **sixteen)
    yield layout(PALETTE, 16, compression=LZW, pack=lzw_tiff, **sixteen)
    differences = {"pack": lambda strip: stored(predicted_rows(strip, 1, 16, WIDTH))}
    yield layout(PALETTE, 16, compression=DEFLATE, entries={PREDICTOR: (SHORT, [2])}, **differences, **sixteen)
    yield layout(PALETTE, 16, 2, extra=(UNSPECIFIED,), **sixteen)
    yield layout(PALETTE, 16, 2, extra=(STRAIGHT,), **sixteen)
    yield layout(PALETTE, 16, 2, extra=(STRAIGHT,), planes=True, **sixteen)
    yield layout(PALETTE, 16, tiled=True, **sixteen)
    for sample_format in (1, SIGNED, FLOATS, NO_FORMAT):
        yield layout(PALETTE, 16, sample_format=sample_format, **sixteen)
        yield layout(PALETTE, 8, sample_format=sample_format, values=indexes(256))
    # Tables of fewer or of more colours than the indexes can name.
    for bits, reach, colors in (
        (8, 16, 16),
        (8, 256, 16),
        (8, 256, 300),
        (4, 16, 10),
        (2, 4, 3),
        (2, 4, 256),
        (1, 2, 1),
        (1, 2, 256),
    ):
        yield layout(PALETTE, bits, values=indexes(reach), colors=colors)
    for bits in (*ODD, 24, 32):
        yield layout(PALETTE, bits, values=indexes(min(1 << bits, 256)))
    for bits in (9, 10):
        yield layout(PALETTE, bits, values=indexes(1 << bits), colors=1 << bits)
    for channels in (2, 3):
        for bits in (1, 2, 4, 8, 16):
            for planes in (False, True):
                extra = (UNSPECIFIED,) * (channels - 1)
                yield layout(PALETTE, bits, channels, values=indexes(min(1 << bits, 256)), extra=extra, planes=planes)
    for bits in (1, 2, 4, 8):
        for planes in (False, True):
            yield layout(PALETTE, bits, 2, values=indexes(1 << bits), planes=planes)
    for bits in (1, 2):
        few = {"values": indexes(1 << bits)}
        for compression, pack in ((DEFLATE, stored), (LZW, lzw_tiff), (PACKBITS, packbits)):
            yield layout(PALETTE, bits, compression=compression, pack=pack, **few)
        yield layout(PALETTE, bits, tiled=True, **few)
        yield layout(PALETTE, bits, order=">", **few)
        yield layout(PALETTE, bits, entries={FILL_ORDER: (SHORT, [2])}, pack=reversed_bits, **few)
        yield layout(PALETTE, bits, entries={COLORMAP: (LONG, color_table(1 << bits))}, **few)


def grey_files():
    for kind in (GREY, WHITE_IS_ZERO, None):
        for bits in (*WHOLE, *ODD, 24, 64, 48):
            yield layout(kind, bits)
    for bits in (12, 24, 14, 10, 6):
        yield layout(GREY, bits, order=">")
        yield layout(GREY, bits, compression=DEFLATE, pack=stored)
    for kind in (GREY, WHITE_IS_ZERO):
        for sample_format in (SIGNED, FLOATS, NO_FORMAT, COMPLEX_INTEGERS, COMPLEX):
            for bits in (1, 4, 8, 12, 16, 32):
                yield layout(kind, bits, sample_format=sample_format)
    halves = {"sample_format": FLOATS, "values": floats("e")}
    yield layout(GREY, 16, **halves)
    yield layout(WHITE_IS_ZERO, 16, **halves)
    yield layout(GREY, 32, order=">")
    yield layout(GREY, 16, order=">", **halves)
    yield layout(GREY, 64, sample_format=FLOATS, values=floats("d"))


def two_grey_files():
    for kind in (GREY, WHITE_IS_ZERO):
        for bits in WHOLE:
            for extra in ((), (UNSPECIFIED,), (PREMULTIPLIED,), (STRAIGHT,)):
                for planes in (False, True):
                    yield layout(kind, bits, 2, extra=extra, planes=planes)
    for bits in (8, 16):
        for extra in ((), (UNSPECIFIED,), (STRAIGHT,)):
            yield layout(None, bits, 2, extra=extra)
    for bits in (6, 12):
        for extra in ((), (STRAIGHT,)):
            yield layout(GREY, bits, 2, extra=extra)
    for sample_format in (SIGNED, FLOATS):
        for bits in (8, 16):
            yield layout(GREY, bits, 2, extra=(STRAIGHT,), sample_format=sample_format)
    yield layout(GREY, 16, 2, extra=(STRAIGHT,), order=">")
    yield layout(GREY, 16, 2, extra=(STRAIGHT,), compression=DEFLATE, pack=stored)


def more_grey_files():
    for kind in (GREY, WHITE_IS_ZERO):
        for channels in (3, 4, 5):
            for bits in (1, 2, 4, 8, 16):
                meaningless = (UNSPECIFIED,) * (channels - 1)
                if kind == GREY or bits not in (2, 4):
                    for extra in ((), meaningless, (STRAIGHT, *meaningless[1:])):
                        yield layout(kind, bits, channels, extra=extra)
                yield layout(kind, bits, channels, extra=meaningless, planes=True)


def rgba_files():
    for bits in WHOLE:
        for extra in ((), (UNSPECIFIED,), (PREMULTIPLIED,), (STRAIGHT,)):
            for planes in (False, True):
                yield layout(RGB, bits, 4, extra=extra, planes=planes)
    for bits in ODD:
        yield layout(RGB, bits, 4, extra=(STRAIGHT,))
    for sample_format in (SIGNED, NO_FORMAT, COMPLEX_INTEGERS, COMPLEX):
        for bits in (8, 16, 32):
            yield layout(RGB, bits, 4, extra=(STRAIGHT,), sample_format=sample_format)
    for channels in (5, 6):
        for bits in (1, 2, 4, 8, 16, 12):
            for planes in (False, True):
                yield layout(RGB, bits, channels, extra=(STRAIGHT, *(UNSPECIFIED,) * (channels - 4)), planes=planes)
            yield layout(RGB, bits, channels)


def space_files():
    """Colour spaces with other samples than theirs, and those that Windows does not know."""
    for bits in (1, 8):
        yield layout(MASK, bits)
        yield layout(MASK, bits, entries={SUBFILE: (LONG, [4])})
    for channels in range(1, 7):
        for bits in (1, 2, 4, 12):
            yield layout(SEPARATED, bits, channels)
    for channels in (1, 2, 3):
        for bits in (8, 16):
            yield layout(SEPARATED, bits, channels)
        yield layout(SEPARATED, 8, channels, planes=True)
    whole = {"entries": {SUBSAMPLING: (SHORT, [1, 1])}}
    for channels in (1, 2, 3, 4):
        yield layout(YCBCR, 8, channels)
        yield layout(YCBCR, 8, channels, **whole)
    yield layout(YCBCR, 8, 3, planes=True, **whole)
    yield layout(YCBCR, 16, 3, **whole)
    for channels in (1, 2, 3, 4):
        for bits in (4, 16):
            yield layout(CIELAB, bits, channels)
    yield layout(CIELAB, 8)
    for kind in (ICCLAB, ITULAB):
        for channels in (1, 3, 4):
            for bits in (8, 16):
                yield layout(kind, bits, channels)
        yield layout(kind, 8, 3, planes=True)
    for kind, channels, bits in (
        (FILTERS, 1, 8),
        (FILTERS, 1, 16),
        (FILTERS, 3, 8),
        (LOG_L, 1, 16),
        (LOG_LUV, 3, 16),
        (LOG_LUV, 3, 8),
        (LINEAR_RAW, 3, 16),
        (LINEAR_RAW, 1, 16),
        (7, 1, 8),
        (7, 3, 8),
        (11, 1, 8),
        (12, 3, 8),
        (65535, 1, 8),
        (65535, 3, 8),
        (FILTERS, 1, 12),
    ):
        yield layout(kind, bits, channels)
    yield layout(LOG_L, 16, compression=SGI_LOG, sample_format=SIGNED)
    yield tiff([page(1, 8, GREY, entries={SAMPLES: (SHORT, [0])})])
    for bits in (0, 33, 48, 64, 128, 65535):
        yield tiff([page(1, 8, GREY, entries={BITS: (SHORT, [bits])}, strips=[rows(1, 8) * 16])])
    yield tiff([page(1, 8, GREY, compression=UNKNOWN, entries={WIDTH_TAG: (SHORT, [0])})])


def cases():
    for name, files in (
        ("indexes", index_files),
        ("greys", grey_files),
        ("two-greys", two_grey_files),
        ("more-greys", more_grey_files),
        ("rgba", rgba_files),
        ("spaces", space_files),
    ):
        yield f"emfplus-images-tiff-{name}", sheet_of(cells([tiff([page(1, 8, GREY)]), *files()]))
