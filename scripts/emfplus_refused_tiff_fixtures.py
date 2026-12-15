"""EMF+ sheets of the TIFF files that GDI+ mode refuses, for Windows to draw.

The files are written field by field, with compressed data that is stored
rather than compressed, so that their bytes do not depend on a library. Each
shows ``sample`` of emfplus_image_fixtures.py, or its levels, in ``WIDTH`` by
``HEIGHT`` pixels, unless it says otherwise.
"""

import struct

from emfplus_image_fixtures import COLORS, HEIGHT, WIDTH, Sheet, sample, stored
from emfplus_lossy_images import FILES as LOSSY_FILES

from pillow_wmf.emfplus.constants import InterpolationMode as Mode
from pillow_wmf.emfplus.images import Bitmap


def sheet_of(files, *, columns=5):
    """Files of ``WIDTH`` by ``HEIGHT`` pixels in a grid, each at twice its size."""
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    for index, data in enumerate(files):
        x, y = index % columns * 25 + 1, index // columns * 18 + 1
        sheet.image(sheet.define(Bitmap.from_file(data)), (0, 0, WIDTH, HEIGHT), (x, y, 2 * WIDTH, 2 * HEIGHT))
    return sheet.finished()


BYTE, ASCII, SHORT, LONG = 1, 2, 3, 4
SIZES = {BYTE: 1, ASCII: 1, SHORT: 2, LONG: 4}
FORMS = {BYTE: "B", ASCII: "B", SHORT: "H", LONG: "I"}
(
    WIDTH_TAG,
    HEIGHT_TAG,
    BITS,
    COMPRESSION,
    PHOTOMETRIC,
    STRIP_OFFSETS,
    ORIENTATION,
    SAMPLES,
    ROWS_PER_STRIP,
    STRIP_COUNTS,
    PLANAR,
    PREDICTOR,
    COLORMAP,
    TILE_WIDTH,
    TILE_LENGTH,
    TILE_OFFSETS,
    TILE_COUNTS,
    EXTRA_SAMPLES,
    SAMPLE_FORMAT,
    JPEG_FORMAT,
    JPEG_LENGTH,
    SUBFILE,
) = (256, 257, 258, 259, 262, 273, 274, 277, 278, 279, 284, 317, 320, 322, 323, 324, 325, 338, 339, 513, 514, 254)
GREY, RGB, PALETTE, CMYK = 1, 2, 3, 5


def levels(x, y, channels, bits):
    """Samples of ``sample``: grey, RGB, RGBA, and further channels of other ramps, up to ``bits`` bits."""
    blue, green, red, alpha = sample(x, y, WIDTH, HEIGHT)
    values = {1: [(x * 29 + y * 7) % 256], 2: [(x * 29 + y * 7) % 256, alpha]}.get(channels)
    if values is None:
        values = [red, green, blue, alpha, (x * 40 + y * 11) % 256, (255 - x * 23) % 256][:channels]
    if bits == 16:
        return [value * 257 ^ (x * 37 + y * 11) % 256 for value in values]
    return [value >> 8 - bits for value in values]


def rows(channels, bits, *, order="<", width=WIDTH, height=HEIGHT, top=0, planes=False, values=levels):
    """Pixel rows, each padded to a byte; with ``planes``, a list of one block of rows for each channel."""

    def packed(numbers):
        if bits == 16:
            return struct.pack(f"{order}{len(numbers)}H", *numbers)
        if bits == 8:
            return bytes(numbers)
        value = 0
        for number in numbers:
            value = value << bits | number
        size = -(-len(numbers) * bits // 8)
        return (value << size * 8 - len(numbers) * bits).to_bytes(size, "big")

    pixels = [[values(x, y, channels, bits) for x in range(width)] for y in range(top, top + height)]
    if planes:
        return [b"".join(packed([pixel[channel] for pixel in row]) for row in pixels) for channel in range(channels)]
    return b"".join(packed([value for pixel in row for value in pixel]) for row in pixels)


def tiff(pages, order="<", *, magic=42, tail=b""):
    """A file of ``pages``, each (entries, strips): ``entries`` maps tags to (type, values), and the
    offsets and sizes of ``strips`` go to the tags of strips, or of tiles with a tile width."""
    out = bytearray(order.replace("<", "II").replace(">", "MM").encode() + struct.pack(f"{order}HI", magic, 0))
    link = 4
    for entries, strips in pages:
        entries = dict(entries)
        offsets = []
        for strip in strips:
            offsets.append(len(out))
            out += strip + bytes(len(strip) % 2)
        tiled = TILE_WIDTH in entries
        entries.setdefault(TILE_OFFSETS if tiled else STRIP_OFFSETS, (LONG, offsets))
        entries.setdefault(TILE_COUNTS if tiled else STRIP_COUNTS, (LONG, [len(strip) for strip in strips]))
        start = len(out) + len(out) % 2
        out += bytes(len(out) % 2)
        struct.pack_into(f"{order}I", out, link, start)
        later = start + 2 + 12 * len(entries) + 4
        directory, extra = struct.pack(f"{order}H", len(entries)), b""
        for tag, (kind, values) in sorted(entries.items()):
            data = struct.pack(f"{order}{len(values)}{FORMS[kind]}", *values)
            if len(data) > 4:
                data, extra = struct.pack(f"{order}I", later + len(extra)), extra + data + bytes(len(data) % 2)
            directory += struct.pack(f"{order}HHI", tag, kind, len(values)) + data.ljust(4, b"\0")
        out += directory
        link = len(out)
        out += bytes(4) + extra
    return bytes(out) + tail


def page(channels, bits, photometric, *, compression=1, strips=None, extra=(), entries=(), order="<"):
    """One page of one strip of ``rows``, unless ``strips`` are given."""
    fields = {
        WIDTH_TAG: (SHORT, [WIDTH]),
        HEIGHT_TAG: (SHORT, [HEIGHT]),
        BITS: (SHORT, [bits] * channels),
        COMPRESSION: (SHORT, [compression]),
        PHOTOMETRIC: (SHORT, [photometric]),
        SAMPLES: (SHORT, [channels]),
        ROWS_PER_STRIP: (SHORT, [HEIGHT]),
    }
    if extra:
        fields[EXTRA_SAMPLES] = (SHORT, list(extra))
    if photometric == PALETTE:
        colors = COLORS[: 1 << bits]
        fields[COLORMAP] = (SHORT, [color[channel] * 257 for channel in range(3) for color in colors])
    fields.update(dict(entries))
    return fields, strips if strips is not None else [rows(channels, bits, order=order)]


def sample_files():
    """Extra samples, depths and colour spaces."""
    yield tiff([page(5, 8, RGB, extra=(2, 0))])  # Alpha and a sample of no meaning.
    yield tiff([page(5, 8, RGB, extra=(1, 0))])  # Premultiplied alpha first.
    yield tiff([page(5, 8, RGB, extra=(0, 2))])
    yield tiff([page(2, 8, GREY, extra=(2,))])  # Grey with alpha.
    yield tiff([page(2, 8, GREY, extra=(0,))])
    yield tiff([page(3, 16, RGB)])
    yield tiff([page(3, 16, RGB, order=">")], ">")
    yield tiff([page(1, 16, GREY)])
    yield tiff([page(4, 16, RGB, extra=(2,))])
    yield tiff([page(3, 4, RGB)])
    yield tiff([page(1, 2, GREY)])
    yield tiff([page(4, 8, CMYK, entries={})])
    yield tiff([page(3, 8, 8)])  # CIELab.
    yield tiff([page(1, 8, GREY, entries={SAMPLE_FORMAT: (SHORT, [2])})])  # Signed samples.
    yield tiff([page(2, 8, PALETTE, extra=(2,))])


def zstd_frame(data):
    """A Zstandard frame of one raw block, as the format describes it."""
    header = b"\x28\xb5\x2f\xfd" + bytes((0x20,)) + bytes((len(data),)) if len(data) < 256 else None
    if header is None:
        header = b"\x28\xb5\x2f\xfd" + bytes((0x60,)) + struct.pack("<H", len(data) - 256)
    block = (len(data) << 3 | 1).to_bytes(3, "little")  # Raw, and the last block.
    return header + block + data


def packbits(data):
    """Literal runs of at most 128 bytes."""
    return b"".join(bytes((len(data[at : at + 128]) - 1,)) + data[at : at + 128] for at in range(0, len(data), 128))


def compression_files():
    """Compressions and their companions."""
    plain = rows(3, 8)
    yield tiff([page(3, 8, RGB, compression=50000, strips=[zstd_frame(plain)])])  # Zstandard.
    yield tiff([page(3, 8, RGB, compression=12345)])  # Unknown.
    jpeg = LOSSY_FILES["jpeg-444"]
    old = {
        JPEG_FORMAT: (LONG, [8]),
        JPEG_LENGTH: (LONG, [len(jpeg)]),
        WIDTH_TAG: (SHORT, [24]),
        HEIGHT_TAG: (SHORT, [20]),
    }
    old[ROWS_PER_STRIP] = (SHORT, [20])
    yield tiff([page(3, 8, 6, compression=6, strips=[jpeg], entries=old)])  # JPEG of the old kind.
    grey = LOSSY_FILES["jpeg-grey"]
    yield tiff(
        [
            page(
                1,
                8,
                GREY,
                compression=7,
                strips=[grey],
                entries={WIDTH_TAG: (SHORT, [24]), HEIGHT_TAG: (SHORT, [20]), ROWS_PER_STRIP: (SHORT, [20])},
            )
        ]
    )
    yield tiff([page(3, 8, RGB, compression=8, strips=[stored(plain)], entries={PREDICTOR: (SHORT, [2])})])
    yield tiff([page(3, 8, RGB, compression=8, strips=[stored(plain)], entries={PREDICTOR: (SHORT, [3])})])
    yield tiff([page(3, 8, RGB, compression=32773, strips=[packbits(plain)])])
    tiles = {TILE_WIDTH: (SHORT, [16]), TILE_LENGTH: (SHORT, [16])}
    tile = rows(
        3, 8, width=16, height=16, values=lambda x, y, c, b: levels(min(x, WIDTH - 1), min(y, HEIGHT - 1), c, b)
    )
    yield tiff([page(3, 8, RGB, strips=[tile], entries=tiles)])
    halves = [rows(3, 8, height=4), rows(3, 8, height=4, top=4)]
    yield tiff([page(3, 8, RGB, strips=halves, entries={ROWS_PER_STRIP: (SHORT, [4])})])
    planes = rows(3, 8, planes=True)
    yield tiff([page(3, 8, RGB, strips=planes, entries={PLANAR: (SHORT, [2])})])


def page_files():
    """Several pages, and orientations that are not a single number."""
    one, two = page(3, 8, RGB), page(1, 8, GREY)
    yield tiff([one, two])
    yield tiff([two, one])
    small = page(3, 8, RGB, entries={WIDTH_TAG: (SHORT, [4]), HEIGHT_TAG: (SHORT, [3]), ROWS_PER_STRIP: (SHORT, [3])})
    small = small[0], [rows(3, 8, width=4, height=3)]
    yield tiff([small, one])
    reduced = page(1, 8, GREY, entries={SUBFILE: (LONG, [1])})
    yield tiff([one, reduced])
    for kind, values in ((LONG, [6]), (SHORT, [6, 6]), (SHORT, [0]), (SHORT, [9])):
        yield tiff([page(3, 8, RGB, entries={ORIENTATION: (kind, values)})])


def damaged_files():
    good = tiff([page(3, 8, RGB)])
    plain = rows(3, 8)
    yield good[: len(good) - 60]  # Cut short in the directory, which follows the pixels.
    yield tiff([page(3, 8, RGB, strips=[plain[:100]])])  # Fewer bytes than rows.
    yield tiff([page(3, 8, RGB, entries={STRIP_COUNTS: (LONG, [len(plain) + 500])})])  # A count beyond the file.
    yield tiff([page(3, 8, RGB, entries={STRIP_OFFSETS: (LONG, [100000])})])  # An offset beyond it.
    fields, strips = page(3, 8, RGB)
    del fields[ROWS_PER_STRIP]
    yield tiff([(fields, strips)])  # No rows per strip.
    fields, strips = page(3, 8, RGB)
    fields[BITS] = (SHORT, [8])
    yield tiff([(fields, strips)])  # One depth for three samples.
    fields, strips = page(3, 8, RGB)
    del fields[PHOTOMETRIC]
    yield tiff([(fields, strips)])
    yield tiff([page(3, 8, 7)])  # An unknown colour space.
    yield tiff([page(3, 8, RGB, compression=8, strips=[stored(plain)[:60]])])  # Deflated data that ends early.
    yield tiff([page(3, 8, RGB, compression=32773, strips=[packbits(plain)[:120]])])
    yield tiff([page(3, 8, RGB, entries={ROWS_PER_STRIP: (SHORT, [3])})])  # One strip for three rows each.
    yield tiff([page(3, 8, RGB, entries={WIDTH_TAG: (SHORT, [0])})])
    yield good + b"\0" * 7  # Bytes after the end.
    yield tiff([page(3, 8, RGB)], magic=43)  # BigTIFF's number.


def cases():
    yield "emfplus-images-tiff-samples", sheet_of(sample_files())
    yield "emfplus-images-tiff-compressions", sheet_of(compression_files())
    yield "emfplus-images-tiff-pages", sheet_of(page_files())
    yield "emfplus-images-tiff-damaged", sheet_of(damaged_files())
