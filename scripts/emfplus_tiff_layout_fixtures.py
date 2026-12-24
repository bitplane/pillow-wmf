"""EMF+ sheets of TIFF files in every layout of samples: how many, of how many bits, what they stand for, and whether
they are in planes. Windows opens some of them only.

Each sheet begins with a plain file of greys, as a sign that the others were tried.
"""

import random
import struct

from emfplus_image_fixtures import HEIGHT, WIDTH, Sheet, stored
from emfplus_image_rule_fixtures import flat_jpeg, lzw_tiff, predicted_rows, reversed_bits
from emfplus_refused_tiff_fixtures import (
    BITS,
    CIELAB,
    COLORMAP,
    DEFLATE,
    GREY,
    HEIGHT_TAG,
    ICCLAB,
    LONG,
    PALETTE,
    PHOTOMETRIC,
    PLANAR,
    PREDICTOR,
    RGB,
    ROWS_PER_STRIP,
    SAMPLE_FORMAT,
    SAMPLES,
    SEPARATED,
    SHORT,
    STRIP_COUNTS,
    STRIP_OFFSETS,
    SUBFILE,
    SUBSAMPLING,
    TILE_COUNTS,
    TILE_LENGTH,
    TILE_OFFSETS,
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

from pillow_wmf.emfplus.constants import InterpolationMode as Mode
from pillow_wmf.emfplus.constants import UnitType
from pillow_wmf.emfplus.images import Bitmap

LZW, JPEG, PACKBITS, SGI_LOG = 5, 7, 32773, 34676
UNSPECIFIED, PREMULTIPLIED, STRAIGHT = 0, 1, 2
MASK, ITULAB, FILTERS, LOG_L, LOG_LUV, LINEAR_RAW = 4, 10, 32803, 32844, 32845, 34892
FLOATING = 3  # The predictor of floating point numbers.
SIGNED, FLOATS, NO_FORMAT, COMPLEX_INTEGERS, COMPLEX = 2, 3, 4, 5, 6
WHOLE = (1, 2, 4, 8, 16, 32)
ODD = (3, 5, 6, 7, 9, 10, 11, 12, 13, 14, 15)
TILE = 16
# What the first extra sample is declared to be, or that none is.
FIRST_EXTRA = (None, UNSPECIFIED, PREMULTIPLIED, STRAIGHT)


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


def noise(seed, alpha=None):
    """Any numbers; those before the sample ``alpha`` are premultiplied by it."""
    source = random.Random(seed)

    def values(x, y, channels, bits):
        numbers = [source.getrandbits(bits) for _ in range(channels)]
        if alpha is not None:
            numbers[:alpha] = [number * numbers[alpha] >> bits for number in numbers[:alpha]]
        return numbers

    return values


def lights(seed, *, premultiplied=False, bits=16):
    """Light of any level and alpha of any size in 16-bit floating point numbers, or their higher ``bits``, and
    a few numbers that are none."""
    source = random.Random(seed)

    def values(x, y, channels, _):
        numbers = [source.random() ** 3 for _ in range(channels)]
        if premultiplied:
            numbers[:3] = [number * numbers[3] for number in numbers[:3]]
        if source.random() < 0.1:
            numbers[source.randrange(channels)] = source.choice((0, 1, 1.5, -0.5, float("inf"), float("nan")))
        return [struct.unpack("<H", struct.pack("<e", number))[0] >> 16 - bits for number in numbers]

    return values


def extras(count, first):
    """``count`` extra samples, of which only the first may mean something."""
    return () if first is None or not count else (first, *(UNSPECIFIED,) * (count - 1))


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
    size=(WIDTH, HEIGHT),
    colors=None,
    entries=(),
):
    """A file of samples in any layout, whose photometric interpretation is ``kind``, or none.

    ``pack`` compresses its strips; ``colors`` is the size of its colour table, by default as many as the indexes
    can name, up to 256."""
    width, height = size
    across, down = (-(-width // TILE) * TILE, -(-height // TILE) * TILE) if tiled else size
    pixels = [
        [values(min(x, WIDTH - 1), min(y, HEIGHT - 1), channels, bits) for x in range(across)] for y in range(down)
    ]
    if tiled:
        corners = [(x, y) for y in range(0, down, TILE) for x in range(0, across, TILE)]
        pieces = [[row[x : x + TILE] for row in pixels[y : y + TILE]] for x, y in corners]
    else:
        pieces = [pixels]
    if planes:
        lines = [
            [[pixel[channel] for pixel in row] for row in piece] for channel in range(channels) for piece in pieces
        ]
    else:
        lines = [[[value for pixel in row for value in pixel] for row in piece] for piece in pieces]
    strips = [pack(b"".join(packed(line, bits, order) for line in strip)) for strip in lines]
    entries = dict(entries)
    if planes:
        entries[PLANAR] = SHORT, [2]
    if sample_format is not None:
        entries[SAMPLE_FORMAT] = SHORT, [sample_format] * channels
    if tiled:
        entries |= {TILE_WIDTH: (SHORT, [TILE]), TILE_LENGTH: (SHORT, [TILE])}
    if size != (WIDTH, HEIGHT):
        sizes = {WIDTH_TAG: (SHORT, [width]), HEIGHT_TAG: (SHORT, [height]), ROWS_PER_STRIP: (SHORT, [height])}
        entries = sizes | entries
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


def beside(kind, bits, channels, first=STRAIGHT, *, planes=False, **options):
    """Noise in samples of which the first beside those of the colour space is declared to be ``first``, or not."""
    own = 3 if kind == RGB else 1
    alpha = own if first == PREMULTIPLIED and channels > own else None
    values = noise(f"{kind} {bits} {channels} {first} {planes}", alpha)
    options = {"values": values, "extra": extras(channels - own, first), "planes": planes} | options
    return layout(kind, bits, channels, **options)


def few_bit_files():
    """Greys of a few or of 12 bits with extra samples."""
    for bits in (3, 5, 7, 12):
        for channels in (2, 3, 4, 5):
            for first in FIRST_EXTRA:
                yield beside(GREY, bits, channels, first, planes=True)
                if channels == 2:
                    yield beside(GREY, bits, channels, first)
            if channels > 2:
                yield beside(GREY, bits, channels)
    for first in FIRST_EXTRA:
        yield beside(GREY, 6, 2, first)
    for kind in (WHITE_IS_ZERO, None):
        for bits in (5, 12):
            for first in FIRST_EXTRA:
                yield beside(kind, bits, 2, first)
            for channels in (2, 4):
                yield beside(kind, bits, channels, PREMULTIPLIED, planes=True)


def many_sample_files():
    for kind in (GREY, RGB, PALETTE):
        for bits in (5, 8, 12, 16):
            for planes in (False, True):
                for channels in (6, 7, 8):
                    yield beside(kind, bits, channels, planes=planes)
                yield beside(kind, bits, 6, None, planes=planes)
        for planes in (False, True):
            yield beside(kind, 8, 9, planes=planes)
    for kind in (GREY, WHITE_IS_ZERO, None):
        for bits, channels in ((8, 4), (8, 5), (16, 3), (16, 4), (16, 5)):
            yield beside(kind, bits, channels, PREMULTIPLIED)
        yield beside(kind, 16, 4, PREMULTIPLIED, planes=True)
    for planes in (False, True):
        for channels in (3, 4, 5):
            for bits in (8, 16, 32):
                yield beside(None, bits, channels, None, planes=planes)


def more_rgba_files():
    for planes in (False, True):
        for first in FIRST_EXTRA:
            for channels in (4, 5):
                yield beside(RGB, 12, channels, first, planes=planes)
            for channels in (4, 5, 6):
                values = lights(f"{channels} {first} {planes}", premultiplied=first == PREMULTIPLIED)
                yield beside(RGB, 16, channels, first, planes=planes, values=values, sample_format=FLOATS)
        for bits in (3, 5, 7):
            for channels in (4, 5, 6):
                for first in (PREMULTIPLIED, STRAIGHT):
                    yield beside(RGB, bits, channels, first, planes=planes)
            for channels in (2, 3, 4, 5):
                for first in (None, STRAIGHT):
                    yield beside(PALETTE, bits, channels, first, planes=planes)
    for channels, first in ((3, None), (4, PREMULTIPLIED), (4, STRAIGHT)):
        values = lights(f"12 {first}", premultiplied=first == PREMULTIPLIED, bits=12)
        yield beside(RGB, 12, channels, first, values=values, sample_format=FLOATS)


def float_predicted(channels, bits, order):
    """Compresses rows of samples in the order of a file by the floating point predictor, and stores them."""
    row, size = -(-WIDTH * channels * bits // 8), max(bits // 8, 1)

    def pack(strip):
        out = b""
        for start in range(0, len(strip), row):
            line = strip[start : start + row]
            if bits % 8 == 0:
                highest_first = range(size) if order == ">" else reversed(range(size))
                line = b"".join(line[byte::size] for byte in highest_first)
            before = bytes(channels) + line
            out += bytes(value - last & 0xFF for value, last in zip(line, before, strict=False))
        return stored(out)

    return pack


def float_predictor_files():
    """The predictor of floating point numbers, which Windows undoes for whole bytes; and samples of zero, which it
    draws for a compression that it does not know."""
    entries = {PREDICTOR: (SHORT, [FLOATING])}
    for bits in (2, 3, 5, 6, 7, 8, 12, 16):
        for order in "<>" if bits == 16 else "<":
            for kind, channels, first in (
                (GREY, 1, None),
                (WHITE_IS_ZERO, 1, None),
                (GREY, 2, STRAIGHT),
                (RGB, 3, None),
                (RGB, 4, PREMULTIPLIED),
                (RGB, 4, STRAIGHT),
            ):
                options = {"pack": float_predicted(channels, bits, order), "compression": DEFLATE, "order": order}
                if kind == RGB and bits == 16:
                    options["values"] = lights(f"{channels} {order}", premultiplied=first == PREMULTIPLIED)
                yield beside(kind, bits, channels, first, sample_format=FLOATS, entries=entries, **options)
    for kind, channels in ((GREY, 2), (WHITE_IS_ZERO, 2), (WHITE_IS_ZERO, 4), (None, 2), (RGB, 4)):
        for bits in (5, 8, 12, 16):
            for first in FIRST_EXTRA:
                yield beside(kind, bits, channels, first, compression=UNKNOWN)


def jpeg_files():
    source = random.Random(JPEG)
    for kind in (GREY, WHITE_IS_ZERO, None, RGB, PALETTE):
        own = 3 if kind == RGB else 1
        for channels in range(own + 1, 9):
            blocks = [(source.randrange(256), source.randrange(256)) for _ in range(channels)]
            # A scan has no more than four samples.
            scans = [range(first, min(first + 3, channels)) for first in range(0, channels, 3)]
            strips = [flat_jpeg(blocks, scans=scans if channels > 4 else None)]
            for first in FIRST_EXTRA if channels < 6 else (None, STRAIGHT):
                extra = extras(channels - own, first)
                yield jpeg_page(kind, channels, extra, strips)
        for channels in (2, 3, 4):
            planes = [flat_jpeg([blocks[sample]]) for sample in range(channels)]
            yield jpeg_page(kind, channels, extras(channels - own, STRAIGHT), planes, {PLANAR: (SHORT, [2])})


def rescanned(count, *scans, seed=0):
    """A JPEG file whose scans each have levels of their own, also of samples that an earlier one had."""
    source = random.Random(f"{count} {scans} {seed}")
    parts = [
        flat_jpeg([[source.randrange(40, 256) for _ in "ab"] for _ in range(count)], scans=[scan]) for scan in scans
    ]
    first = parts[0].index(b"\xff\xda")
    return parts[0][:first] + b"".join(part[first:-2] for part in parts) + parts[0][-2:]


def jpeg_scan_cells():
    """JPEG files of many samples, some of which are in several scans, or in other scans in the second strip or tile;
    and of these the part that has both."""
    whole, both = (0, 0, WIDTH, HEIGHT), (0, HEIGHT // 2, WIDTH, HEIGHT)
    for count, *scans in (
        (5, [0, 1, 2], [2, 3, 4]),
        (5, [2, 3, 4], [0, 1, 2]),
        (5, [0, 1, 2, 3], [3, 4]),
        (5, [0, 1], [1, 2], [2, 3, 4]),
        (5, [4], [0, 1, 2, 3], [0, 1, 2, 4]),
        (5, [0, 1, 2, 3], [4], [1]),
        (6, [0, 1, 2, 3], [2, 3, 4, 5]),
        (8, [0, 1, 2, 3], [4, 5, 6, 7], [0, 2, 4, 6], [1, 3, 5, 7]),
    ):
        yield jpeg_page(RGB, count, extras(count - 3, STRAIGHT), [rescanned(count, *scans)]), whole, UnitType.PIXEL
    parts, halves = ([0, 1, 2, 3], [4]), ([0], [1, 2, 3, 4])
    for kind in (RGB, GREY):
        for scans in (halves, ([0, 1], [2, 3, 4]), ([0, 2], [3, 4]), ([4],), ([0, 1, 2], [2, 3, 4])):
            strips = [rescanned(5, *parts), rescanned(5, *scans, seed=1)]
            extra = extras(4 if kind == GREY else 2, STRAIGHT)
            yield jpeg_page(kind, 5, extra, strips, {HEIGHT_TAG: (SHORT, [2 * HEIGHT])}), both, UnitType.PIXEL


def jpeg_page(kind, channels, extra, strips, entries=()):
    fields, _ = page(channels, 8, GREY if kind is None else kind, compression=JPEG, extra=extra, entries=entries)
    if kind is None:
        del fields[PHOTOMETRIC]
    if kind == PALETTE:
        fields[COLORMAP] = SHORT, color_table(256)
    return tiff([(fields, strips)])


def strip_place_files():
    """Samples in planes whose strips have no number of rows, or one that stands for all, beside the right one. Then greys
    of a few bits with extra samples, of which only the strip of the first plane is listed, and both for tiles."""
    kinds = [
        (RGB, 8, 3, None, {}),
        (RGB, 8, 4, STRAIGHT, {}),
        (GREY, 8, 2, STRAIGHT, {}),
        (PALETTE, 8, 2, STRAIGHT, {}),
    ]
    kinds += [(RGB, 16, 3, None, {}), (RGB, 4, 3, None, {}), (RGB, 1, 3, None, {}), (RGB, 8, 3, None, {"order": ">"})]
    kinds += [(RGB, 8, 3, None, {"compression": DEFLATE, "pack": stored}), (GREY, 2, 2, STRAIGHT, {})]
    for in_strip in ((SHORT, [HEIGHT]), None, (LONG, [0xFFFFFFFF]), (SHORT, [0]), (SHORT, [0xFFFF])):
        for kind, bits, channels, first, options in kinds:
            yield beside(kind, bits, channels, first, planes=True, entries={ROWS_PER_STRIP: in_strip}, **options)
    for bits in (1, 2, 3, 4, 8):
        entries = {STRIP_OFFSETS: (LONG, [8]), STRIP_COUNTS: (LONG, [(WIDTH * bits + 7) // 8 * HEIGHT])}
        for first in FIRST_EXTRA:
            yield beside(GREY, bits, 2, first, planes=True, entries=entries)
        for kind, channels in ((WHITE_IS_ZERO, 2), (None, 2), (GREY, 3), (GREY, 4), (PALETTE, 2), (RGB, 3)):
            yield beside(kind, bits, channels, STRAIGHT, planes=True, entries=entries)
    tiles = {"planes": True, "tiled": True, "size": (TILE, TILE)}  # As wide as the picture: Windows reads strips.
    for bits in (1, 2, 3, 4, 8):
        for first in FIRST_EXTRA:
            yield beside(GREY, bits, 2, first, entries={ROWS_PER_STRIP: (SHORT, [HEIGHT])}, **tiles)
    for in_strip in (None, (LONG, [0xFFFFFFFF]), (SHORT, [0]), (SHORT, [0xFFFF])):
        for kind, bits, channels, first in ((RGB, 8, 3, None), (RGB, 4, 3, None), (GREY, 8, 2, STRAIGHT)):
            yield beside(kind, bits, channels, first, entries={ROWS_PER_STRIP: in_strip}, **tiles)


def planes_sheet():
    """On the left, rows of 1 to 8 pixels in samples of 6 bits, of which Windows loses the last in some. On the right,
    tiles of samples in planes and of single ones, each tile wider than the picture; and the light of half steps."""
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    kinds = [(GREY, channels, UNSPECIFIED, True) for channels in (2, 3, 4, 5)]
    kinds += [(GREY, channels, STRAIGHT, True) for channels in (2, 3, 4)]
    kinds += [(GREY, 2, None, True), (GREY, 2, STRAIGHT, False)]
    kinds += [(PALETTE, channels, STRAIGHT, True) for channels in (2, 3, 5, 6)]
    kinds += [(RGB, channels, STRAIGHT, True) for channels in (3, 4, 5, 6)]
    kinds += [(RGB, 4, STRAIGHT, False)]
    for row, (kind, channels, first, planes) in enumerate(kinds):
        x = 0
        for width in range(1, 9):
            data = beside(kind, 6, channels, first, planes=planes, size=(width, 6))
            sheet.image(sheet.define(Bitmap.from_file(data)), (0, 0, width, 6), (x, row * 7 + 1, width, 6))
            x += width + 1
    for index, data in enumerate(tile_files()):
        x, y = index % 7 * (WIDTH + 1) + 45, index // 7 * (HEIGHT + 1) + 1
        sheet.image(sheet.define(Bitmap.from_file(data)), (0, 0, WIDTH, HEIGHT), (x, y, WIDTH, HEIGHT))
    return sheet.finished()


def tile_files():
    for bits in (3, 5, 6, 7, 12):
        yield beside(GREY, bits, 1, None, tiled=True)
        if bits != 12:
            yield beside(PALETTE, bits, 1, None, tiled=True)
    yield beside(WHITE_IS_ZERO, 6, 1, None, tiled=True)
    for bits in (5, 6, 7, 8, 12, 16):
        for first in FIRST_EXTRA:
            yield beside(GREY, bits, 2, first, planes=True, tiled=True)
        for channels, first in ((3, STRAIGHT), (4, PREMULTIPLIED), (5, UNSPECIFIED)):
            yield beside(GREY, bits, channels, first, planes=True, tiled=True)
        yield beside(WHITE_IS_ZERO, bits, 2, PREMULTIPLIED, planes=True, tiled=True)
        yield beside(GREY, bits, 2, PREMULTIPLIED, tiled=True)
        for first in (PREMULTIPLIED, STRAIGHT):
            yield beside(RGB, bits, 4, first, planes=True, tiled=True)
    yield half_steps()


def tile_heights_sheet():
    """Greys with alpha in tiles that are as wide as the picture. In columns, samples of 5, 6, 7, 8, 12 and 16 bits, then
    JPEG files of tiles in several sizes, and in the last rows also samples of 2 and 3 bits first."""
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)

    def show(data, left, top, width, height):
        sheet.image(sheet.define(Bitmap.from_file(data)), (0, 0, width, height), (left, top, width, height))

    def tiles(bits, height, planes):
        first = PREMULTIPLIED if bits > 8 else STRAIGHT
        return beside(GREY, bits, 2, first, planes=planes, tiled=True, size=(TILE, height))

    top = 1
    for planes, height in ((False, 16), (False, 8), (False, 20), (True, 8), (True, 20)):
        for column, bits in enumerate((5, 6, 7, 8, 12, 16)):
            show(tiles(bits, height, planes), column * 16, top, TILE, height)
        top += height + 1
    top = 1
    for width, height in ((16, 16), (16, 8), (16, 20), (32, 16), (11, 8)):
        show(jpeg_tiles(width, height), 96, top, width, height)
        top += height + 1
    left = 0
    for bits in (2, 3):
        for width, height in ((16, 16), (16, 8), (16, 20), (11, 8)):
            data = beside(GREY, bits, 2, STRAIGHT, planes=True, tiled=True, size=(width, height))
            show(data, left, 82, width, height)
            left += width + 1
    show(tiff([page(1, 8, GREY)]), 0, 112, WIDTH, HEIGHT)  # A sign that the others were tried.
    return sheet.finished()


def tile_places_sheet():
    """Greys of 12 and 16 bits, and some of 8, with extra samples in planes, of which only the tiles of the first plane
    have places: first tiles as wide as the picture, whose strips have half its rows, then wider ones."""
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    kinds = [(GREY, bits, 2, first) for bits in (12, 16) for first in FIRST_EXTRA]
    kinds += [(kind, bits, 2, UNSPECIFIED) for bits in (8, 12, 16) for kind in (WHITE_IS_ZERO, None)]
    kinds += [(GREY, bits, channels, UNSPECIFIED) for bits in (8, 16) for channels in (3, 4)]
    files = [(tiff([page(1, 8, GREY)]), WIDTH, HEIGHT)]
    for kind, bits, channels, first in kinds:
        size, half = (TILE, TILE), {ROWS_PER_STRIP: (SHORT, [HEIGHT])}
        files.append((beside(kind, bits, channels, first, planes=True, tiled=True, size=size, entries=half), *size))
    for kind, bits, channels, first in kinds:
        places = {TILE_OFFSETS: (LONG, [8]), TILE_COUNTS: (LONG, [TILE * TILE * bits // 8])}
        files.append((beside(kind, bits, channels, first, planes=True, tiled=True, entries=places), WIDTH, HEIGHT))
    for index, (data, width, height) in enumerate(files):
        place = index % 7 * (TILE + 1), index // 7 * (TILE + 1), width, height
        sheet.image(sheet.define(Bitmap.from_file(data)), (0, 0, width, height), place)
    return sheet.finished()


def jpeg_tiles(width, height, entries=()):
    """Greys with alpha, in a JPEG file for each tile."""
    source = random.Random(f"{width} {height}")
    count = -(-width // TILE) * -(-height // TILE)
    size = {WIDTH_TAG: width, HEIGHT_TAG: height, TILE_WIDTH: TILE, TILE_LENGTH: TILE}
    tiles = [
        flat_jpeg([[source.randrange(30, 226) for _ in range(TILE // 8)] for _ in range(2)], (TILE, TILE))
        for _ in range(count)
    ]
    entries = {tag: (SHORT, [value]) for tag, value in size.items()} | dict(entries)
    return jpeg_page(GREY, 2, (STRAIGHT,), tiles, entries)


def tile_rows_sheet():
    """Tiles as wide as the picture, whose length Windows takes from the rows of a strip. Most tiled files have none, as
    here: in rows of 32, 20 and 8 lines RGB, deflated RGB, greys, RGB in planes, palette, RGB with alpha, deflated
    16-bit RGB, and greys with alpha in a JPEG file for each tile. Then RGB with 4, 16, 20 and 32 rows in a strip, and tiles half as wide."""
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)

    def show(data, left, top, width, height):
        sheet.image(sheet.define(Bitmap.from_file(data)), (0, 0, width, height), (left, top, width, height))

    def tiles(kind, bits, channels, size, in_strip=None, **options):
        name = f"{kind} {bits} {channels} {options.get('planes')}"
        entries = {ROWS_PER_STRIP: in_strip and (SHORT, [in_strip])}
        return layout(kind, bits, channels, values=noise(name), tiled=True, size=size, entries=entries, **options)

    deflated = {"compression": DEFLATE, "pack": stored}
    kinds = [
        (RGB, 8, 3, {}),
        (RGB, 8, 3, deflated),
        (GREY, 8, 1, {}),
        (RGB, 8, 3, {"planes": True}),
        (PALETTE, 8, 1, {}),
        (RGB, 8, 4, {"extra": (STRAIGHT,)}),
        (RGB, 16, 3, deflated),
    ]
    top = 1
    for height in (32, 20, 8):
        for column, (kind, bits, channels, options) in enumerate(kinds):
            show(tiles(kind, bits, channels, (TILE, height), **options), column * 16, top, TILE, height)
        show(jpeg_tiles(TILE, height, {ROWS_PER_STRIP: None}), 112, top, TILE, height)
        top += height + 1
    left = 0
    for in_strip, height in ((4, 8), (4, 16), (16, 20), (16, 32), (20, 20), (32, 32)):
        show(tiles(RGB, 8, 3, (TILE, height), in_strip), left, top, TILE, height)
        left += TILE + 1
    show(tiles(RGB, 8, 3, (2 * TILE - 6, 20)), left, top, 2 * TILE - 6, 20)
    show(tiff([page(1, 8, GREY)]), 0, 112, WIDTH, HEIGHT)  # A sign that the others were tried.
    return sheet.finished()


# Where Windows' levels of light change between two of its 8192 steps, half a step that a sample can hold exactly.
HALF_STEPS = (121, 127, 134, 219, 364, 376, 886)


def half_steps():
    lights = [step + 0.5 for step in HALF_STEPS] + [127.3125, 127.375, 127.4375, 127.5625]

    def values(x, y, channels, _):
        light = [lights[(x + (sample + 1) * y) % len(lights)] for sample in range(channels)]
        return [struct.unpack("<H", struct.pack("<e", number / 8192))[0] for number in light]

    return layout(RGB, 16, 3, values=values, sample_format=FLOATS)


def cases():
    for name, files in (
        ("indexes", index_files),
        ("greys", grey_files),
        ("two-greys", two_grey_files),
        ("more-greys", more_grey_files),
        ("rgba", rgba_files),
        ("spaces", space_files),
        ("few-bits", few_bit_files),
        ("many-samples", many_sample_files),
        ("more-rgba", more_rgba_files),
        ("float-predictor", float_predictor_files),
        ("strip-places", strip_place_files),
        ("jpeg-samples", jpeg_files),
    ):
        further = jpeg_scan_cells() if files is jpeg_files else ()
        yield f"emfplus-images-tiff-{name}", sheet_of([*cells([tiff([page(1, 8, GREY)]), *files()]), *further])
    yield "emfplus-images-tiff-planes", planes_sheet()
    yield "emfplus-images-tiff-tile-heights", tile_heights_sheet()
    yield "emfplus-images-tiff-tile-rows", tile_rows_sheet()
    yield "emfplus-images-tiff-tile-places", tile_places_sheet()
