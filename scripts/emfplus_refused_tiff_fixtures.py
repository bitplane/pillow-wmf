"""EMF+ sheets of the TIFF files that GDI+ mode refused, for Windows to draw.

Windows converts CMYK and CIELab by its colour management, which this library
only approximates, so they are not on the sheets; ``colour_files`` has them for
unit tests.

The files are written field by field, with compressed data that is stored
rather than compressed, so that their bytes do not depend on a library. Each
shows ``sample`` of emfplus_image_fixtures.py, or its levels, in ``WIDTH`` by
``HEIGHT`` pixels, unless it says otherwise.
"""

import struct
from base64 import b85decode

from emfplus_image_fixtures import COLORS, HEIGHT, WIDTH, Sheet, sample, stored
from emfplus_lossy_images import FILES as LOSSY_FILES
from emfplus_refused_image_fixtures import sheet_of

from pillow_wmf.emfplus.constants import InterpolationMode as Mode
from pillow_wmf.emfplus.drawing import FillRects
from pillow_wmf.emfplus.images import Bitmap

UNKNOWN_KIND, BYTE, ASCII, SHORT, LONG, RATIONAL, SBYTE, UNDEFINED, SSHORT, SLONG, SRATIONAL, FLOAT, DOUBLE = range(13)
IFD, LONG8 = 13, 16
FORMS = dict(enumerate("IBBHIIbBhiifd")) | {IFD: "I", LONG8: "Q"}
PAIRS = RATIONAL, SRATIONAL  # Two numbers a value.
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
JPEG_PROC, JPEG_Q_TABLES, JPEG_DC_TABLES, JPEG_AC_TABLES, SUBSAMPLING = 512, 519, 520, 521, 530
WHITE_IS_ZERO, GREY, RGB, PALETTE, SEPARATED, YCBCR, CIELAB, ICCLAB = 0, 1, 2, 3, 5, 6, 8, 9
OLD_JPEG, JPEG, DEFLATE, UNKNOWN = 6, 7, 8, 12345
# Inks of eight blocks of 8 by 8 pixels: CMYK, where 255 is full ink, or read as RGBA.
INKS = [
    (0, 0, 0, 0),
    (255, 0, 0, 0),
    (0, 255, 0, 0),
    (0, 0, 255, 0),
    (0, 0, 0, 255),
    (255, 255, 255, 255),
    (53, 218, 94, 128),
    (214, 140, 70, 255),
]
# Pillow made it with quality 100 from 255 minus ``INKS``, with Adobe's segment; its samples are ``INKS``.
FOUR_SAMPLE_JPEG = b85decode(
    "|JeWT01iQ9Z(?NtWB>pF0095n07C!)0RaI40RaI40RaI40RaI40RaI40RaI40RaI40RaI40RaI40RaI40RaI40RaI40RaI40RaI4"
    "0RaI40RaL3zyK5o00;m;1Va%3O%VWD5dcdO0RO}Q9{>OW1pxs80RaI300000000010s{mE1_uZU3Jd?l0JRVR0s#X90t5pE1q1{D"
    "00Dgg0s{a95d{(<F+m0sQDFxnaTGFvk)a49Lb1UWQqk}vGh%Xr2?`b$7#SKRCMPH<Dl|1VH#j*uLqtVJM@UIZQ&d$}S6EqEV`OD!"
    "XJ~0^b98lfcX)YvgM@{Khlq)al9QB`mY0~BnxdnmrKYE-sj9NGw6(UkxVgH*!^FkL$H>Xb($mz{*4NnC+Tr5k<mKk)=;`Y5^7Hid"
    "_V@Vt`v2Mh4g^C0O#oQ{O8@{r0RI3#`u_kw`u_kw`u_kw`u_lbiYTJLz#hNf;)*D*@CUE=_@as{`~mCz{ww|dEB*c}{r)Jg@vpDV"
    "dj9|~dj0|H{X#4GkFSsG`}nW_*#"
)
# CIELab: L* and signed a* and b*.
LAB_COLORS = [
    (100, 0, 0),
    (0, 0, 0),
    (50, 50, -30),
    (50, -50, 30),
    (75, 0, 60),
    (25, 20, -60),
    (60, 80, 0),
    (40, -30, -30),
]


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
    offsets and sizes of ``strips`` go to the tags of strips, or of tiles with a tile width. Tags that are mapped to
    None are left out."""
    out = bytearray(order.replace("<", "II").replace(">", "MM").encode() + struct.pack(f"{order}HI", magic, 0))
    link = 4
    for entries, strips in pages:
        entries = {tag: entry for tag, entry in dict(entries).items() if entry is not None}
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
            count = len(values) // 2 if kind in PAIRS else len(values)
            directory += struct.pack(f"{order}HHI", tag, kind, count) + data.ljust(4, b"\0")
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


def marked_sheet(cells, *, columns=5, size=(2 * WIDTH, 2 * HEIGHT), step=(25, 18)):
    """Files drawn from (file, source size) in a grid, each followed by a green bar that shows playback went on."""
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    for index, (data, source) in enumerate(cells):
        x, y = index % columns * step[0] + 1, index // columns * step[1] + 1
        sheet.image(sheet.define(Bitmap.from_file(data)), (0, 0, *source), (x, y, *size))
        sheet.writer.add(
            FillRects(0xFF00FF00, [(x + size[0], y + 2, 2, size[1] - 4)], compressed=True, color_brush=True)
        )
    return sheet.finished()


def without_segment(data, marker):
    at = data.index(bytes((0xFF, marker)))
    return data[:at] + data[at + 2 + int.from_bytes(data[at + 2 : at + 4]) :]


def jpeg_parts(data):
    """Quantisation and Huffman tables by number, components as (Tq, Td, Ta), and the entropy-coded data."""
    quantisation, dc, ac, components, at = {}, {}, {}, [], 2
    while data[at + 1] != 0xDA:
        marker, length = data[at + 1], int.from_bytes(data[at + 2 : at + 4])
        body, at = data[at + 4 : at + 2 + length], at + 2 + length
        while marker == 0xDB and body:
            quantisation[body[0] & 15], body = body[1:65], body[65:]
        while marker == 0xC4 and body:
            size = 17 + sum(body[1:17])
            (ac if body[0] >> 4 else dc)[body[0] & 15], body = body[1:size], body[size:]
        if marker == 0xC0:
            components = [body[6 + 3 * index + 2] for index in range(body[5])]
    length = int.from_bytes(data[at + 2 : at + 4])
    scan = data[at + 5 : at + 2 + length]
    tables = [
        (quantity, scan[2 * index + 1] >> 4, scan[2 * index + 1] & 15) for index, quantity in enumerate(components)
    ]
    return quantisation, dc, ac, tables, data[at + 2 + length : data.rindex(b"\xff\xd9")]


def old_jpeg_tables(jpeg, size):
    """JPEG of the old kind with tables in tags and only the entropy-coded data in its strip."""
    quantisation, dc, ac, components, entropy = jpeg_parts(jpeg)
    blob, places = b"", {}
    for kind, tables in (("q", quantisation), ("dc", dc), ("ac", ac)):
        for number, table in tables.items():
            places[kind, number] = 8 + len(blob)
            blob += table + bytes(len(table) % 2)
    width, height = size
    entries = {
        WIDTH_TAG: (SHORT, [width]),
        HEIGHT_TAG: (SHORT, [height]),
        ROWS_PER_STRIP: (SHORT, [height]),
        STRIP_OFFSETS: (LONG, [8 + len(blob)]),
        STRIP_COUNTS: (LONG, [len(entropy)]),
        JPEG_PROC: (SHORT, [1]),
        JPEG_Q_TABLES: (LONG, [places["q", q] for q, _, _ in components]),
        JPEG_DC_TABLES: (LONG, [places["dc", d] for _, d, _ in components]),
        JPEG_AC_TABLES: (LONG, [places["ac", a] for _, _, a in components]),
        SUBSAMPLING: (SHORT, [1, 1]),
    }
    return tiff([page(3, 8, YCBCR, compression=OLD_JPEG, strips=[blob, entropy], entries=entries)])


def jpeg_page(channels, photometric, jpeg, size, *, extra=(), bits=8, compression=JPEG):
    width, height = size
    entries = {WIDTH_TAG: (SHORT, [width]), HEIGHT_TAG: (SHORT, [height]), ROWS_PER_STRIP: (SHORT, [height])}
    return page(channels, bits, photometric, compression=compression, strips=[jpeg], extra=extra, entries=entries)


def floats(channels):
    """Samples of 32-bit floating point numbers: ``levels`` in 255ths of 1, then one beyond 1 and one below 0."""

    def values(x, y, count, bits):
        numbers = [value / 255 for value in levels(x, y, count, 8)]
        if (x, y) == (1, 0):
            numbers[0] = 1.5
        if (x, y) == (2, 0):
            numbers[0] = -0.25
        return numbers

    pixels = [[values(x, y, channels, 8) for x in range(WIDTH)] for y in range(HEIGHT)]
    return b"".join(struct.pack(f"<{WIDTH * channels}f", *(v for pixel in row for v in pixel)) for row in pixels)


def predicted(channels, bits):
    """Deflated rows with the horizontal predictor: each sample less the same sample of the pixel before it."""
    data = rows(channels, bits)
    if bits == 8:
        numbers, form = list(data), "B"
    elif bits == 16:
        numbers, form = list(struct.unpack(f"<{len(data) // 2}H", data)), "H"
    else:
        numbers = [byte >> shift & 15 for byte in data for shift in (4, 0)]
    stride = len(numbers) // HEIGHT
    mask = (1 << bits) - 1
    out = [
        (numbers[at] - (numbers[at - channels] if at % stride >= channels else 0)) & mask for at in range(len(numbers))
    ]
    if bits == 4:
        return stored(bytes(out[at] << 4 | out[at + 1] for at in range(0, len(out), 2)))
    return stored(struct.pack(f"<{len(out)}{form}", *out))


def layout_files():
    """Layouts that GDI+ mode refused, besides CMYK and CIELab, as (file, size)."""
    small, photo = (WIDTH, HEIGHT), (24, 20)
    jpeg, grey = LOSSY_FILES["jpeg-444"], LOSSY_FILES["jpeg-grey"]
    old = jpeg_page(3, YCBCR, jpeg, photo, compression=OLD_JPEG)
    with_start = dict(old[0]) | {JPEG_FORMAT: (LONG, [8])}
    yield tiff([(with_start, old[1])]), photo  # The start of the JPEG file, but not its length.
    yield tiff([old]), photo  # Neither: the strip is a whole JPEG file.
    with_length = dict(old[0]) | {JPEG_LENGTH: (LONG, [len(jpeg)])}
    yield tiff([(with_length, old[1])]), photo
    # Samples read as greys, with planes or the horizontal predictor.
    planar = {PLANAR: (SHORT, [2])}
    for channels, bits, kind, extra in ((3, 16, RGB, ()), (5, 8, RGB, (2, 0)), (3, 4, RGB, ()), (2, 8, GREY, (0,))):
        yield (
            tiff([page(channels, bits, kind, extra=extra, strips=rows(channels, bits, planes=True), entries=planar)]),
            small,
        )
        strip = predicted(channels, bits)
        yield (
            tiff(
                [
                    page(
                        channels,
                        bits,
                        kind,
                        extra=extra,
                        compression=DEFLATE,
                        strips=[strip],
                        entries={PREDICTOR: (SHORT, [2])},
                    )
                ]
            ),
            small,
        )
    yield (
        tiff(
            [
                page(
                    4,
                    16,
                    RGB,
                    extra=(2,),
                    compression=DEFLATE,
                    strips=[predicted(4, 16)],
                    entries={PREDICTOR: (SHORT, [2])},
                )
            ]
        ),
        small,
    )
    # Other samples.
    yield tiff([page(4, 8, RGB)]), small  # Four samples without extra ones.
    signed = {SAMPLE_FORMAT: (SHORT, [2])}
    yield tiff([page(1, 16, GREY, entries=signed)]), small
    for channels, kind, extra in ((3, RGB, ()), (4, RGB, (2,))):
        formats = {SAMPLE_FORMAT: (SHORT, [3] * channels)}
        yield tiff([page(channels, 32, kind, extra=extra, strips=[floats(channels)], entries=formats)]), small
    # JPEG beside alpha, indexes and single bits.
    four = without_segment(FOUR_SAMPLE_JPEG, 0xEE)
    yield tiff([jpeg_page(4, RGB, four, (64, 8), extra=(2,))]), (64, 8)
    yield tiff([jpeg_page(1, PALETTE, grey, photo)]), photo
    yield tiff([jpeg_page(1, GREY, grey, photo, bits=1)]), photo
    # A compression that Windows does not know, in other colour spaces.
    for kind, channels in ((PALETTE, 1), (WHITE_IS_ZERO, 1), (YCBCR, 3)):
        yield tiff([page(channels, 8, kind, compression=UNKNOWN)]), small


ALPHAS = (255, 0, 128, 37, 255, 200, 255, 64)


def colour_page(kind, samples, *, bits=8, extra=(), order="<", planes=False, entries=()):
    """One row of the eight ``samples``, each a tuple of values of ``bits``, with ``ALPHAS`` for extra samples."""
    scale = 257 if bits == 16 else 1
    pixels = [list(values) + [ALPHAS[x] * scale] * len(extra) for x, values in enumerate(samples)]
    count = len(pixels[0])
    form = f"{order}{{}}{'H' if bits == 16 else 'B'}"
    if planes:
        strips = [struct.pack(form.format(8), *(pixel[channel] for pixel in pixels)) for channel in range(count)]
    else:
        strips = [struct.pack(form.format(8 * count), *(value for pixel in pixels for value in pixel))]
    size = {WIDTH_TAG: (SHORT, [8]), HEIGHT_TAG: (SHORT, [1]), ROWS_PER_STRIP: (SHORT, [1])}
    if planes:
        size[PLANAR] = (SHORT, [2])
    return page(count, bits, kind, strips=strips, extra=extra, entries=size | dict(entries), order=order)


def lab(colors, *, bits=8, icc=False):
    """CIELab as TIFF stores it: L* in 255ths of 100, a* and b* signed (in 256ths in 16 bits) or from 128 in ICCLab."""
    if bits == 16:
        return [(round(light * 2.55) * 257, a * 256 & 0xFFFF, b * 256 & 0xFFFF) for light, a, b in colors]
    return [
        (round(light * 2.55), (a + 128 if icc else a) & 0xFF, (b + 128 if icc else b) & 0xFF) for light, a, b in colors
    ]


def colour_files():
    """CMYK and CIELab layouts, as (file, size), each a row of ``INKS`` or ``LAB_COLORS``."""
    one = (8, 1)
    yield tiff([colour_page(SEPARATED, INKS)]), one
    yield tiff([colour_page(SEPARATED, INKS, extra=(0,))]), one
    yield tiff([colour_page(SEPARATED, INKS, extra=(2,))]), one
    yield tiff([colour_page(SEPARATED, INKS, extra=(1,))]), one
    wide = [tuple(value * 257 for value in ink) for ink in INKS]
    yield tiff([colour_page(SEPARATED, wide, bits=16)]), one
    yield tiff([colour_page(SEPARATED, wide, bits=16, order=">")], ">"), one
    yield tiff([colour_page(SEPARATED, wide, bits=16, planes=True)]), one
    yield tiff([colour_page(SEPARATED, wide, bits=16, extra=(2,))]), one
    yield tiff([jpeg_page(4, SEPARATED, without_segment(FOUR_SAMPLE_JPEG, 0xEE), (64, 8))]), (64, 1)
    yield tiff([jpeg_page(4, SEPARATED, FOUR_SAMPLE_JPEG, (64, 8))]), (64, 1)  # With Adobe's segment.
    yield tiff([colour_page(SEPARATED, INKS, planes=True)]), one
    yield tiff([colour_page(SEPARATED, INKS, extra=(2,), planes=True)]), one
    yield tiff([colour_page(CIELAB, lab(LAB_COLORS))]), one
    yield tiff([colour_page(CIELAB, lab(LAB_COLORS, bits=16), bits=16)]), one
    yield tiff([colour_page(CIELAB, lab(LAB_COLORS), extra=(2,))]), one
    yield tiff([colour_page(CIELAB, lab(LAB_COLORS), extra=(0,))]), one
    yield tiff([colour_page(ICCLAB, lab(LAB_COLORS, icc=True))]), one
    unknown = {COMPRESSION: (SHORT, [UNKNOWN])}
    yield tiff([colour_page(SEPARATED, INKS, entries=unknown)]), one
    yield tiff([colour_page(CIELAB, lab(LAB_COLORS), entries=unknown)]), one
    tiles = {TILE_WIDTH: (SHORT, [16]), TILE_LENGTH: (SHORT, [16]), PLANAR: (SHORT, [2])}
    planes = [bytes(ink[channel] for ink in INKS).ljust(16 * 16, b"\0") for channel in range(4)]
    yield tiff([page(4, 8, SEPARATED, strips=planes, entries=colour_page(SEPARATED, INKS)[0] | tiles)]), one
    yield tiff([jpeg_page(3, CIELAB, LOSSY_FILES["jpeg-444"], (24, 20))]), (24, 20)  # The samples of the JPEG file.


def light(level):
    """The linear light of an sRGB level from 0 to 1."""
    return level / 12.92 if level <= 0.04045 else ((level + 0.055) / 1.055) ** 2.4


def float_ramp(width=128, height=96, each=48, reach=0.1):
    """Greys of floating point numbers, ``each`` around the light where each 8-bit level begins, to ``reach`` of a
    level either side, in rows of ``width``."""
    values = [
        light((level - 0.5 + reach * (2 * step / (each - 1) - 1)) / 255)
        for level in range(1, 256)
        for step in range(each)
    ]
    values = (values + [1.0] * (width * height))[: width * height]
    entries = {WIDTH_TAG: (SHORT, [width]), HEIGHT_TAG: (SHORT, [height]), ROWS_PER_STRIP: (SHORT, [height])}
    entries[SAMPLE_FORMAT] = (SHORT, [3])
    return tiff([page(1, 32, GREY, strips=[struct.pack(f"<{len(values)}f", *values)], entries=entries)])


SPECIAL_FLOATS = (
    float("nan"),
    float("inf"),
    float("-inf"),
    -0.0,
    1e-40,  # Subnormal.
    0.5,
    1.0000001,
    0.99999994,
)


def float_files():
    """Greys of 32 bits: special numbers, the same bits as integers, integers and numbers of ``levels``; and a
    palette's first colour for samples that a compression unknown to Windows leaves at zero."""
    entries = {WIDTH_TAG: (SHORT, [8]), HEIGHT_TAG: (SHORT, [1]), ROWS_PER_STRIP: (SHORT, [1])}
    numbers = struct.pack("<8f", *SPECIAL_FLOATS)
    yield tiff([page(1, 32, GREY, strips=[numbers], entries=entries | {SAMPLE_FORMAT: (SHORT, [3])})]), (8, 1)
    yield tiff([page(1, 32, GREY, strips=[numbers], entries=entries)]), (8, 1)  # The same bits, as integers.
    wide = [v * 0x1010101 for y in range(HEIGHT) for x in range(WIDTH) for v in levels(x, y, 1, 8)]
    yield tiff([page(1, 32, GREY, strips=[struct.pack(f"<{len(wide)}I", *wide)])]), (WIDTH, HEIGHT)
    formats = {SAMPLE_FORMAT: (SHORT, [3])}
    yield tiff([page(1, 32, GREY, strips=[floats(1)], entries=formats)]), (WIDTH, HEIGHT)
    colormap = [value * 257 for channel in range(3) for value in [(200, 100, 50)[channel]] + [0] * 255]
    unknown = {COMPRESSION: (SHORT, [UNKNOWN]), COLORMAP: (SHORT, colormap)}
    yield tiff([page(1, 8, PALETTE, entries=unknown)]), (WIDTH, HEIGHT)


def float_sheet():
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    sheet.image(sheet.define(Bitmap.from_file(float_ramp())), (0, 0, 128, 96), (0, 0, 128, 96))
    for index, (data, size) in enumerate(float_files()):
        x = index * 25 + 1
        sheet.image(sheet.define(Bitmap.from_file(data)), (0, 0, *size), (x, 100, 2 * WIDTH, 2 * HEIGHT))
        sheet.writer.add(FillRects(0xFF00FF00, [(x + 22, 102, 2, 12)], compressed=True, color_brush=True))
    return sheet.finished()


def remaining_files():
    """Layouts left after the others, as (file, size)."""
    small, photo = (WIDTH, HEIGHT), (24, 20)
    tiles = {TILE_WIDTH: (SHORT, [16]), TILE_LENGTH: (SHORT, [16])}

    def clamped(x, y, channels, bits):
        return levels(min(x, WIDTH - 1), min(y, HEIGHT - 1), channels, bits)

    # Samples read as greys, in tiles: of planes, and one RGB of 16 bits of samples side by side.
    for channels, bits, kind, extra in (
        (3, 16, RGB, ()),
        (5, 8, RGB, (2, 0)),
        (2, 8, GREY, (0,)),
    ):
        planes = rows(channels, bits, width=16, height=16, planes=True, values=clamped)
        entries = tiles | {PLANAR: (SHORT, [2])}
        yield tiff([page(channels, bits, kind, extra=extra, strips=planes, entries=entries)]), small
    tile = rows(3, 16, width=16, height=16, values=clamped)
    yield tiff([page(3, 16, RGB, strips=[tile], entries=tiles)]), small
    # Integers of 32 bits in several samples.
    for channels, extra in ((3, ()), (4, (2,))):
        wide = [v * 0x1010101 for y in range(HEIGHT) for x in range(WIDTH) for v in levels(x, y, channels, 8)]
        yield tiff([page(channels, 32, RGB, extra=extra, strips=[struct.pack(f"<{len(wide)}I", *wide)])]), small
    # JPEG in other colour spaces: white as zero, and greys declared of 16 bits.
    yield tiff([jpeg_page(1, WHITE_IS_ZERO, LOSSY_FILES["jpeg-grey"], photo)]), photo
    yield tiff([jpeg_page(1, GREY, LOSSY_FILES["jpeg-grey"], photo, bits=16)]), photo
    # A compression that Windows does not know, in the other colour spaces: a mask, ICCLab, ITULab, LogL and none.
    for kind, channels in ((4, 1), (ICCLAB, 3), (10, 3), (32844, 1), (7, 3)):
        yield tiff([page(channels, 8, kind, compression=UNKNOWN)]), small
    # Greys of 32 bits where zero is white: floating point numbers, and integers.
    yield tiff([page(1, 32, WHITE_IS_ZERO, strips=[floats(1)], entries={SAMPLE_FORMAT: (SHORT, [3])})]), small
    wide = [v * 0x1010101 for y in range(HEIGHT) for x in range(WIDTH) for v in levels(x, y, 1, 8)]
    yield tiff([page(1, 32, WHITE_IS_ZERO, strips=[struct.pack(f"<{len(wide)}I", *wide)])]), small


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
    yield "emfplus-images-tiff-layouts", marked_sheet(layout_files())
    yield "emfplus-images-tiff-floats", float_sheet()
    yield "emfplus-images-tiff-remaining", marked_sheet(remaining_files())
