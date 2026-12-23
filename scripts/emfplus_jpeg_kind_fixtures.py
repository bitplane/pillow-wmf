"""EMF+ sheets of JPEG files of every kind, alone and in TIFF, of the types that Exif may give a resolution, and of
those that TIFF may give the tables of a JPEG file.

Each sheet begins with a plain file of greys, as a sign that the others were tried.
"""

import struct

from emfplus_image_fixtures import HEIGHT, WIDTH
from emfplus_image_rule_fixtures import DC_SIZES, _entries, flat_jpeg, old_jpeg, replaced
from emfplus_lossy_images import CODED_FILES
from emfplus_lossy_images import FILES as LOSSY_FILES
from emfplus_refused_tiff_fixtures import (
    ASCII,
    BYTE,
    DOUBLE,
    FLOAT,
    FORMS,
    GREY,
    IFD,
    JPEG_AC_TABLES,
    JPEG_DC_TABLES,
    JPEG_Q_TABLES,
    LONG,
    LONG8,
    PAIRS,
    RATIONAL,
    SBYTE,
    SHORT,
    SLONG,
    SRATIONAL,
    SSHORT,
    STRIP_COUNTS,
    STRIP_OFFSETS,
    UNDEFINED,
    WHITE_IS_ZERO,
    YCBCR,
    jpeg_page,
    levels,
    page,
    tiff,
)
from emfplus_tiff_tag_fixtures import ACROSS, DOWN, RESOLUTION_UNIT, cells, one, resolution_cells, sheet_of

SIZE = 24, 20
# Levels of the blocks across, for each sample.
BLOCKS = [(0, 255, 128), (255, 128, 40), (90, 128, 128), (60, 0, 255), (10, 20, 30)]
BASELINE, EXTENDED, LOSSLESS = 0xC0, 0xC1, 0xC3
OTHER_FRAMES = (EXTENDED, LOSSLESS, 0xC5, 0xC6, 0xC7, 0xC8, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF)
UNSPECIFIED, STRAIGHT = 0, 2


def framed(jpeg, marker=BASELINE, precision=8):
    """The baseline file with a header that says it is coded otherwise, or has samples of other bits."""
    at = jpeg.index(b"\xff\xc0\0")
    return jpeg[: at + 1] + bytes((marker,)) + jpeg[at + 2 : at + 4] + bytes((precision,)) + jpeg[at + 5 :]


def lossless_jpeg(samples=1, predictor=1):
    """``levels`` in 11 by 8 pixels, repeated, each as the difference from the one before it."""
    width, height = SIZE
    dc = b"\0" + DC_SIZES + bytes(range(12))
    frame = struct.pack(">BHHB", 8, height, width, samples)
    frame += b"".join(bytes((index + 1, 0x11, 0)) for index in range(samples))
    scan = bytes((samples,)) + b"".join(bytes((index + 1, 0)) for index in range(samples)) + bytes((predictor, 0, 0))
    out = b"\xff\xd8"
    for marker, body in ((LOSSLESS, frame), (0xC4, dc), (0xDA, scan)):
        out += bytes((0xFF, marker)) + struct.pack(">H", len(body) + 2) + body
    pixels = [[levels(x % WIDTH, y % HEIGHT, samples, 8) for x in range(width)] for y in range(height)]
    bits = ""
    for y, row in enumerate(pixels):
        for x, pixel in enumerate(row):
            before = row[x - 1] if x else pixels[y - 1][0] if y else [128] * samples
            for level, last in zip(pixel, before, strict=True):
                difference = level - last
                size = abs(difference).bit_length()
                bits += f"{size:04b}"
                if size:
                    bits += f"{difference if difference > 0 else difference - 1 + (1 << size):0{size}b}"
    bits += "1" * (-len(bits) % 8)
    return out + int(bits, 2).to_bytes(len(bits) // 8, "big").replace(b"\xff", b"\xff\0") + b"\xff\xd9"


def deep_quantisation(jpeg):
    """The same steps of quantisation, in 16 bits."""
    at = jpeg.index(b"\xff\xdb\0\x43\0")
    steps = b"".join(bytes((0, step)) for step in jpeg[at + 5 : at + 69])
    return jpeg[:at] + b"\xff\xdb\0\x83\x10" + steps + jpeg[at + 69 :]


def sampled(jpeg, sampling):
    at = jpeg.index(b"\xff\xc0") + 11
    return jpeg[:at] + bytes((sampling,)) + jpeg[at + 1 :]


def height_files(grey):
    """The height in a marker after the scan, and sizes of zero."""
    at = grey.index(b"\xff\xc0\0")
    sizes, end = slice(at + 5, at + 9), grey.rindex(b"\xff\xd9")
    height, width = grey[sizes][:2], grey[sizes][2:]
    after = b"\xff\xdc\0\x04" + height + b"\xff\xd9"
    without = grey[: at + 5] + b"\0\0" + width + grey[at + 9 :]
    yield without[:end] + after
    yield without
    yield grey[:end] + after
    yield grey[: at + 7] + b"\0\0" + grey[at + 9 :]
    yield grey[:at] + b"\xff\xc0\0\x08\x08" + grey[sizes] + b"\0" + grey[at + 13 :]  # And no samples.


def kind_files():
    grey, color = LOSSY_FILES["jpeg-grey"], LOSSY_FILES["jpeg-444"]
    yield from (grey, color, LOSSY_FILES["jpeg-progressive"])
    for marker in OTHER_FRAMES:
        yield framed(grey, marker)
        yield framed(color, marker)
    one_sample = flat_jpeg(BLOCKS[:1], SIZE)
    yield one_sample
    for marker in (BASELINE, EXTENDED):
        for precision in (12, 16, 4):
            yield framed(one_sample, marker, precision)
            yield framed(flat_jpeg(BLOCKS[:3], SIZE), marker, precision)
    for samples in (2, 5):
        yield flat_jpeg(BLOCKS[:samples], SIZE)
        yield framed(flat_jpeg(BLOCKS[:samples], SIZE), EXTENDED)
    yield from CODED_FILES.values()
    yield from (lossless_jpeg(), lossless_jpeg(3), lossless_jpeg(predictor=4))
    yield from height_files(grey)
    at = grey.index(b"\xff\xc0\0")
    yield grey[:at] + b"\xff\xff\xff" + grey[at:]  # Bytes that fill the space before a marker.
    yield deep_quantisation(grey)
    yield framed(deep_quantisation(grey), EXTENDED)
    for sampling in (0x31, 0x44, 0x51, 0):
        yield sampled(one_sample, sampling)
    yield from tiff_kind_files()


def tiff_kind_files():
    def in_tiff(samples, kind, jpeg, size=SIZE, **options):
        return tiff([jpeg_page(samples, kind, jpeg, size, **options)])

    yield in_tiff(1, GREY, framed(LOSSY_FILES["jpeg-grey"], EXTENDED))
    yield in_tiff(3, YCBCR, CODED_FILES["arithmetic"])
    yield in_tiff(3, YCBCR, LOSSY_FILES["jpeg-progressive"])
    yield in_tiff(1, GREY, lossless_jpeg())
    yield in_tiff(1, GREY, framed(flat_jpeg(BLOCKS[:1], SIZE), EXTENDED, 12), bits=12)
    small = WIDTH, HEIGHT
    two = flat_jpeg([(0, 255), (255, 128)])
    yield in_tiff(2, GREY, two, small, extra=(UNSPECIFIED,))
    yield in_tiff(2, GREY, two, small)
    yield in_tiff(2, WHITE_IS_ZERO, two, small, extra=(STRAIGHT,))
    # Without CMYK and CIELab, whose colours are not exact.
    for kind, counts in ((0, 4), (1, 4), (2, 4), (3, 4), (5, 3), (6, 4), (8, 2)):
        for samples in range(1, counts + 1):
            yield in_tiff(samples, kind, flat_jpeg([row[:2] for row in BLOCKS[:samples]]), small)


def with_exif(entries, *, jfif=False, order="<"):
    """A JPEG file with an Exif segment of these tags, and with or without its JFIF one."""
    jpeg = LOSSY_FILES["jpeg-444"]
    later = 8 + 2 + 12 * len(entries) + 4
    directory, extra = struct.pack(f"{order}H", len(entries)), b""
    for tag, (kind, values) in sorted(entries.items()):
        data = struct.pack(f"{order}{len(values)}{FORMS[kind]}", *values)
        if len(data) > 4:
            data, extra = struct.pack(f"{order}I", later + len(extra)), extra + data + bytes(len(data) % 2)
        count = len(values) // (2 if kind in PAIRS else 1)
        directory += struct.pack(f"{order}HHI", tag, kind, count) + data.ljust(4, b"\0")
    content = (b"II" if order == "<" else b"MM") + struct.pack(f"{order}HI", 42, 8) + directory + bytes(4) + extra
    segment = b"\xff\xe1" + struct.pack(">H", 8 + len(content)) + b"Exif\0\0" + content
    return jpeg[:2] + segment + jpeg[2 if jfif else 4 + int.from_bytes(jpeg[4:6]) :]


def exif_files():
    inch = {RESOLUTION_UNIT: (SHORT, [2])}
    plain = one(RATIONAL, 48)

    def both(value):
        return {ACROSS: value, DOWN: value}

    yield with_exif(inch)
    yield with_exif(inch | both(plain))
    yield with_exif(inch | both(plain), order=">")
    yield with_exif(inch | both(one(RATIONAL, 192)))
    for kind in (SHORT, LONG, SRATIONAL, FLOAT, DOUBLE, BYTE, SLONG, SSHORT, UNDEFINED, SBYTE, IFD):
        yield with_exif(inch | both(one(kind, 48)))
        yield with_exif(inch | {ACROSS: one(kind, 48), DOWN: plain})
    yield with_exif(inch | both((ASCII, b"48\0")))
    yield with_exif(inch | both(one(SHORT, 48)), order=">")
    for value in (
        (SRATIONAL, [-48, 1]),
        (SRATIONAL, [-48, -1]),
        (RATIONAL, [97, 2]),
        (FLOAT, [48.5]),
        (RATIONAL, [48, 1, 72, 1]),
    ):
        yield with_exif(inch | both(value))
    yield with_exif(inch | {ACROSS: plain})
    yield with_exif(inch | {DOWN: plain})
    for kind in (SHORT, LONG, BYTE, SSHORT, UNDEFINED, SLONG, IFD, RATIONAL, FLOAT):
        yield with_exif(both(one(RATIONAL, 20)) | {RESOLUTION_UNIT: one(kind, 3)})
    for unit in (0, 1, 4):
        yield with_exif(both(plain) | {RESOLUTION_UNIT: (SHORT, [unit])})
    yield with_exif(both(plain))
    yield with_exif(inch | both(plain), jfif=True)


def table_files(kinds):
    """JPEG of the old kind whose tables of each sort are in ``kinds``."""
    data = old_jpeg((3, 3, 3))
    tables = (JPEG_Q_TABLES, JPEG_DC_TABLES, JPEG_AC_TABLES)
    places = (STRIP_OFFSETS, STRIP_COUNTS, *tables)
    found = _entries(data)
    fields = {tag: (LONG if tag in places else SHORT, values) for tag, values in found.items()}
    for tag in tables:
        for kind in kinds:
            values = found[tag]
            if kind in PAIRS:
                values = [part for value in values for part in (value, 1)]
            elif kind == UNDEFINED and max(values) > 255:
                values = struct.pack(f"<{len(values)}I", *values)
            elif kind in (BYTE, SBYTE):
                values = [value & 127 for value in values]
            yield replaced(data, fields | {tag: (kind, values)})
    if len(kinds) == 1:
        yield replaced(data, fields | {tag: (*kinds, found[tag]) for tag in tables})


def cases():
    plain = tiff([page(1, 8, GREY)])
    yield "emfplus-images-jpeg-kinds", sheet_of(cells([plain, *kind_files()]))
    yield "emfplus-images-exif-types", sheet_of([*cells([plain]), *resolution_cells(exif_files())])
    others = SSHORT, UNDEFINED, BYTE, SBYTE, FLOAT, DOUBLE, RATIONAL, SRATIONAL, LONG8
    for name, kinds in (("short", (SHORT,)), ("slong", (SLONG,)), ("ifd", (IFD,)), ("others", others)):
        yield f"emfplus-images-old-jpeg-tables-{name}", sheet_of(cells([plain, *table_files(kinds)]))
