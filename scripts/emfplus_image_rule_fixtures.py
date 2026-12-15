"""EMF+ sheets of TIFF and PNG files that GDI+ mode refused, for Windows to draw.

A black bar follows each image, to show that the rest of the picture is drawn.
Files are written byte by byte, each of ``WIDTH`` by ``HEIGHT`` pixels unless it
says otherwise:

- samples that Pillow does not read as Windows does: grey with premultiplied
  alpha, extra samples beside indexes, planes of a single sample or of two,
  more or fewer values of bits per sample than samples, and the order of bits
  in bytes;
- JPEG of two samples, grey or indexes with alpha;
- strips and tiles of planes that are more or fewer than the image needs, or
  without their sizes;
- damage in one of several strips, tiles or planes, damage with the horizontal
  predictor, and 16-bit samples of big-endian files that are damaged;
- PNG files with damaged chunks after their pixels;
- headers that Windows does not open: JPEG of the old kind without the tables in
  tags that it uses, JPEG in strips that its decoder refuses, ten samples,
  indexes without colours and the predictor of fewer than 8 bits.
"""

import struct

from emfplus_damaged_image_fixtures import lzw_tiff, sheet_of
from emfplus_image_fixtures import HEIGHT, WIDTH, chunk, png, stored
from emfplus_lossy_images import FILES as LOSSY_FILES
from emfplus_refused_tiff_fixtures import (
    BITS,
    CIELAB,
    COLORMAP,
    GREY,
    JPEG_AC_TABLES,
    JPEG_DC_TABLES,
    JPEG_PROC,
    JPEG_Q_TABLES,
    LONG,
    OLD_JPEG,
    PALETTE,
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
    SUBSAMPLING,
    TILE_COUNTS,
    TILE_LENGTH,
    TILE_OFFSETS,
    TILE_WIDTH,
    WHITE_IS_ZERO,
    YCBCR,
    jpeg_page,
    jpeg_parts,
    levels,
    packbits,
    page,
    predicted,
    rows,
    tiff,
)

FILL_ORDER, DEFLATE, LZW, PACKBITS, CCITT_RLE = 266, 8, 5, 32773, 2
BYTE, RATIONAL = 1, 5
UNSPECIFIED, PREMULTIPLIED, STRAIGHT = 0, 1, 2


def reversed_bits(data):
    """Each byte with its bits in the other order, as a fill order of 2 stores them."""
    return bytes(int(f"{byte:08b}"[::-1], 2) for byte in data)


def filled(channels, bits, kind, strip, *, order=2, compression=1, extra=(), entries=()):
    """One strip of ``strip``, its bytes stored in fill order ``order``."""
    stored_strip = reversed_bits(strip) if order == 2 else strip
    fields = {FILL_ORDER: (SHORT, [order])} | dict(entries)
    return tiff(
        [page(channels, bits, kind, compression=compression, strips=[stored_strip], extra=extra, entries=fields)]
    )


def with_bits(channels, bits, kind, values, **options):
    fields, strips = page(channels, bits, kind, **options)
    fields[BITS] = (SHORT, values)
    return tiff([(fields, strips)])


# JPEG of two samples, which encoders do not write: blocks of one level each.
DC_SIZES = bytes((0, 0, 0, 12) + (0,) * 12)  # Twelve codes of four bits, for each size of difference.
AC_SIZES = bytes((1,) + (0,) * 15)  # One code of a bit, for the end of a block.


def flat_jpeg(blocks, size=(WIDTH, HEIGHT)):
    """A baseline JPEG file of samples that are each block's level, given for each block across of each sample.

    Every quantisation step is 1 and every block has only its DC coefficient, which any decoder turns into the
    same level.
    """
    width, height = size
    count = len(blocks)
    out = b"\xff\xd8"
    out += b"\xff\xdb" + struct.pack(">HB", 67, 0) + bytes([1] * 64)
    frame = struct.pack(">BHHB", 8, height, width, count) + b"".join(
        bytes((index + 1, 0x11, 0)) for index in range(count)
    )
    out += b"\xff\xc0" + struct.pack(">H", len(frame) + 2) + frame
    dc = bytes((0x00,)) + DC_SIZES + bytes(range(12))
    ac = bytes((0x10,)) + AC_SIZES + b"\x00"
    out += b"\xff\xc4" + struct.pack(">H", len(dc) + len(ac) + 2) + dc + ac
    scan = bytes((count,)) + b"".join(bytes((index + 1, 0x00)) for index in range(count)) + b"\x00\x3f\x00"
    out += b"\xff\xda" + struct.pack(">H", len(scan) + 2) + scan
    bits, previous = "", [0] * count
    across, down = -(-width // 8), -(-height // 8)
    for _ in range(down):
        for column in range(across):
            for index, levels_across in enumerate(blocks):
                value = (levels_across[column] - 128) * 8
                difference, previous[index] = value - previous[index], value
                size_bits = abs(difference).bit_length()
                bits += f"{size_bits:04b}"
                if size_bits:
                    bits += f"{difference if difference > 0 else difference - 1 + (1 << size_bits):0{size_bits}b}"
                bits += "0"  # The end of the block.
    bits += "1" * (-len(bits) % 8)
    entropy = int(bits, 2).to_bytes(len(bits) // 8, "big").replace(b"\xff", b"\xff\x00")
    return out + entropy + b"\xff\xd9"


def sample_files():
    """Samples, depths and orders of bits that Pillow reads otherwise than Windows."""
    planar = {PLANAR: (SHORT, [2])}
    yield tiff([page(2, 8, GREY, extra=(PREMULTIPLIED,))])  # Grey with premultiplied alpha.
    yield tiff([page(2, 8, GREY, extra=(PREMULTIPLIED,), strips=rows(2, 8, planes=True), entries=planar)])
    yield tiff([page(2, 8, GREY, extra=(STRAIGHT,), strips=rows(2, 8, planes=True), entries=planar)])
    yield tiff([page(2, 8, PALETTE, extra=(UNSPECIFIED,))])  # Indexes and a sample of no meaning.
    yield tiff([page(2, 8, PALETTE, extra=(STRAIGHT,), strips=rows(2, 8, planes=True), entries=planar)])
    yield tiff([page(1, 16, GREY, entries=planar)])  # Planes of one sample.
    yield tiff([page(1, 16, GREY, entries=planar | {SAMPLE_FORMAT: (SHORT, [2])})])
    # More values of bits per sample than samples, values that differ, and fewer values than samples.
    yield with_bits(1, 8, GREY, [8, 16])
    yield with_bits(3, 8, RGB, [8, 8, 8, 16])
    yield with_bits(3, 8, RGB, [8, 8, 16])
    yield with_bits(3, 8, RGB, [8, 8])
    yield with_bits(1, 4, PALETTE, [4, 16])
    # Bytes whose bits are in the other order, without compression and before it.
    grey, rgb = rows(1, 8), rows(3, 8)
    yield filled(1, 8, GREY, grey)
    yield filled(1, 4, PALETTE, rows(1, 4))
    yield filled(3, 8, RGB, stored(rgb), compression=DEFLATE)
    yield filled(1, 8, GREY, packbits(grey), compression=PACKBITS)
    yield filled(3, 8, RGB, lzw_tiff(rgb), compression=LZW)
    yield filled(1, 1, GREY, rows(1, 1))
    jpeg_grey = jpeg_page(1, GREY, LOSSY_FILES["jpeg-grey"], (24, 20))
    jpeg_grey[0][FILL_ORDER] = (SHORT, [2])
    yield tiff([jpeg_grey])  # JPEG, whose bits are not turned.
    yield filled(1, 8, GREY, grey, order=3)  # A fill order of no meaning.
    # JPEG of two samples: grey and indexes with alpha, and grey with premultiplied alpha.
    two = flat_jpeg([(0, 255), (255, 128)])
    yield tiff([jpeg_page(2, GREY, two, (WIDTH, HEIGHT), extra=(STRAIGHT,))])
    yield tiff([jpeg_page(2, PALETTE, two, (WIDTH, HEIGHT), extra=(STRAIGHT,))])
    yield tiff([jpeg_page(2, GREY, flat_jpeg([(128, 255), (255, 128)]), (WIDTH, HEIGHT), extra=(PREMULTIPLIED,))])


def plane_page(*, bits=16, offsets=None, counts=None, compression=1, tiles=None):
    """RGB in planes; ``offsets`` and ``counts`` pick the strips' places and sizes by number, None leaves them
    out. ``tiles`` is how many tiles of 16 by 16 pixels there are, each plane or extra one."""
    if tiles is None:
        strips = rows(3, bits, planes=True)
    else:

        def clamped(x, y, channels, depth):
            return levels(min(x, WIDTH - 1), min(y, HEIGHT - 1), channels, depth)

        strips = rows(3, bits, width=16, height=16, planes=True, values=clamped)
        strips = [strips[index % 3] for index in range(tiles)]
    if compression == DEFLATE:
        strips = [stored(strip) for strip in strips]
    strips = strips + [bytes(len(strips[0]))] * ((offsets or 0) - len(strips))
    places, sizes = (TILE_OFFSETS, TILE_COUNTS) if tiles is not None else (STRIP_OFFSETS, STRIP_COUNTS)
    fields, _ = page(3, bits, RGB, compression=compression, entries={PLANAR: (SHORT, [2])})
    if tiles is not None:
        fields |= {TILE_WIDTH: (SHORT, [16]), TILE_LENGTH: (SHORT, [16])}
        del fields[ROWS_PER_STRIP]
    data = tiff([(fields, strips)])
    found = _entries(data)
    starts, lengths = found[places], found[sizes]
    fields[places] = (LONG, starts[: offsets or len(starts)]) if offsets != 0 else None
    fields[sizes] = (LONG, lengths[: counts or len(lengths)]) if counts != 0 else None
    fields = {tag: value for tag, value in fields.items() if value is not None}
    return _replaced(data, fields)


def _entries(data):
    """Tags of the first directory with their values, of a little-endian file of SHORT and LONG values."""
    (start,) = struct.unpack_from("<I", data, 4)
    (count,) = struct.unpack_from("<H", data, start)
    found = {}
    for at in range(start + 2, start + 2 + 12 * count, 12):
        tag, kind, length = struct.unpack_from("<HHI", data, at)
        form = "H" if kind == SHORT else "I"
        size = length * (2 if kind == SHORT else 4)
        place = at + 8 if size <= 4 else struct.unpack_from("<I", data, at + 8)[0]
        found[tag] = list(struct.unpack_from(f"<{length}{form}", data, place))
    return found


def _replaced(data, fields):
    """The file with a new directory of ``fields`` after it, in place of the first."""
    out = bytearray(data)
    out += bytes(len(out) % 2)
    start = len(out)
    later = start + 2 + 12 * len(fields) + 4
    directory, extra = struct.pack("<H", len(fields)), b""
    for tag, (kind, values) in sorted(fields.items()):
        form = {BYTE: "B", SHORT: "H", RATIONAL: "I"}.get(kind, "I")
        packed = struct.pack(f"<{len(values)}{form}", *values)
        if kind == RATIONAL:
            values = values[::2]
        if len(packed) > 4:
            packed, extra = struct.pack("<I", later + len(extra)), extra + packed + bytes(len(packed) % 2)
        directory += struct.pack("<HHI", tag, kind, len(values)) + packed.ljust(4, b"\0")
    out += directory + bytes(4) + extra
    struct.pack_into("<I", out, 4, start)
    return bytes(out)


def strip_files():
    """Strips and tiles that are more or fewer than the image has, or without their places or sizes."""
    yield plane_page(offsets=4)  # One strip more than the planes need.
    yield plane_page(counts=0)  # No sizes of strips, without compression.
    yield plane_page(counts=0, compression=DEFLATE)
    yield plane_page(offsets=0)  # No places of strips.
    yield plane_page(offsets=2)
    yield plane_page(counts=2)
    yield plane_page(tiles=4)
    yield plane_page(tiles=2)
    fields, strips = page(3, 8, RGB)
    yield tiff([(fields, strips + [bytes(len(strips[0]))])])  # Two strips of all rows each.
    yield plane_page(bits=8, offsets=4)
    single = tiff([page(3, 8, RGB, compression=DEFLATE, strips=[stored(rows(3, 8))])])
    found = _entries(single)
    yield _replaced(
        single,
        {
            tag: (LONG if tag == STRIP_OFFSETS else SHORT, values)
            for tag, values in found.items()
            if tag != STRIP_COUNTS
        },
    )


def rules_cases():
    yield from sample_files()
    yield from strip_files()


# Damage in one of several strips, tiles or planes.
def halves(channels=3, bits=8, order="<"):
    return [rows(channels, bits, height=4, order=order), rows(channels, bits, height=4, top=4, order=order)]


def two_strips(strips, compression, channels=3, bits=8, kind=RGB, entries=(), order="<"):
    fields = {ROWS_PER_STRIP: (SHORT, [4])} | dict(entries)
    return tiff(
        [page(channels, bits, kind, compression=compression, strips=strips, entries=fields, order=order)], order
    )


def predicted_rows(data, channels, bits, row):
    """Rows of samples less the one ``channels`` before, as the horizontal predictor stores them."""
    form = "B" if bits == 8 else "H"
    numbers = list(struct.unpack(f"<{len(data) * 8 // bits}{form}", data))
    mask = (1 << bits) - 1
    out = [(numbers[at] - (numbers[at - channels] if at % row >= channels else 0)) & mask for at in range(len(numbers))]
    return struct.pack(f"<{len(out)}{form}", *out)


def damaged_strip_files():
    first, second = halves()
    yield two_strips([stored(first)[:60], stored(second)], DEFLATE)  # The first of two strips cut short.
    yield two_strips([stored(first), stored(second)[:60]], DEFLATE)
    yield two_strips([lzw_tiff(first, wrong_at=40), lzw_tiff(second)], LZW)  # A code not yet in the table.
    yield two_strips([packbits(first)[:70], packbits(second)], PACKBITS)
    yield two_strips([first[:70], second], 1)  # Without compression.
    # The horizontal predictor: rows that are decoded before damage, in one strip or the first of two.
    predictor = {PREDICTOR: (SHORT, [2])}
    yield tiff([page(3, 8, RGB, compression=DEFLATE, strips=[predicted(3, 8)[:150]], entries=predictor)])
    whole = predicted_rows(rows(3, 8), 3, 8, 3 * WIDTH)
    yield tiff([page(3, 8, RGB, compression=LZW, strips=[lzw_tiff(whole, wrong_at=120)], entries=predictor)])
    parts = [predicted_rows(part, 3, 8, 3 * WIDTH) for part in (first, second)]
    yield two_strips([stored(parts[0])[:60], stored(parts[1])], DEFLATE, entries=predictor)
    # 16-bit samples of each byte order, damaged.
    big = rows(3, 16, order=">")
    yield tiff([page(3, 16, RGB, compression=DEFLATE, strips=[stored(big)[:300]], order=">")], ">")
    yield tiff([page(3, 16, RGB, compression=DEFLATE, strips=[stored(rows(3, 16))[:300]])])
    # A plane cut short, a tile cut short, and the second of two tiles.
    planes = rows(3, 8, planes=True)
    strips = [stored(planes[0]), stored(planes[1])[:40], stored(planes[2])]
    yield tiff([page(3, 8, RGB, compression=DEFLATE, strips=strips, entries={PLANAR: (SHORT, [2])})])

    def clamped(x, y, channels, depth):
        return levels(min(x, WIDTH - 1), min(y, HEIGHT - 1), channels, depth)

    tile = rows(3, 8, width=16, height=16, values=clamped)
    tiles = {TILE_WIDTH: (SHORT, [16]), TILE_LENGTH: (SHORT, [16])}
    yield tiff([page(3, 8, RGB, compression=DEFLATE, strips=[stored(tile)[:150]], entries=tiles)])
    tiled_planes = rows(3, 8, width=16, height=16, planes=True, values=clamped)
    strips = [stored(tiled_planes[0]), stored(tiled_planes[1])[:60], stored(tiled_planes[2])]
    yield tiff([page(3, 8, RGB, compression=DEFLATE, strips=strips, entries=tiles | {PLANAR: (SHORT, [2])})])
    yield tiff([page(1, 16, GREY, compression=DEFLATE, strips=[stored(rows(1, 16, order=">"))[:100]], order=">")], ">")
    planes = [predicted_rows(plane, 1, 16, WIDTH) for plane in rows(3, 16, planes=True)]
    strips = [stored(planes[0]), stored(planes[1])[:80], stored(planes[2])]
    entries = {PLANAR: (SHORT, [2]), PREDICTOR: (SHORT, [2])}
    yield tiff([page(3, 16, RGB, compression=DEFLATE, strips=strips, entries=entries)])


def png_files():
    """Damaged chunks after the pixels: cut short, and whole but of contents that cannot be read."""
    whole = png(2, 8)
    pixels = whole[: whole.index(b"IEND") - 4]
    for name in (b"tEXt", b"abCD", b"tIME"):
        yield pixels + struct.pack(">I", 500) + name + b"Title\0cut short"
    yield pixels + chunk(b"zTXt", b"Title\0\x07not deflated") + chunk(b"IEND", b"")
    yield pixels + chunk(b"iCCP", b"Profile\0\x07not deflated") + chunk(b"IEND", b"")
    yield pixels + chunk(b"fdAT", struct.pack(">I", 5) + stored(bytes(8))) + chunk(b"IEND", b"")
    yield pixels + chunk(b"fcTL", bytes(10)) + chunk(b"IEND", b"")


def damaged_cases():
    yield from damaged_strip_files()
    yield from png_files()


def old_jpeg(counts, *, jpeg=LOSSY_FILES["jpeg-444"], size=(24, 20)):
    """JPEG of the old kind with its tables in tags, of ``counts`` quantisation, DC and AC tables."""
    quantisation, dc, ac, components, entropy = jpeg_parts(jpeg)
    blob, places = b"", {}
    for kind, tables in (("q", quantisation), ("dc", dc), ("ac", ac)):
        for number, table in tables.items():
            places[kind, number] = 8 + len(blob)
            blob += table + bytes(len(table) % 2)
    width, height = size
    tables = [
        [places[kind, component[at]] for component in components][:count]
        for at, (kind, count) in enumerate(zip(("q", "dc", "ac"), counts, strict=True))
    ]
    entries = {
        256: (SHORT, [width]),
        257: (SHORT, [height]),
        ROWS_PER_STRIP: (SHORT, [height]),
        STRIP_OFFSETS: (LONG, [8 + len(blob)]),
        STRIP_COUNTS: (LONG, [len(entropy)]),
        JPEG_PROC: (SHORT, [1]),
        JPEG_Q_TABLES: (LONG, tables[0]),
        JPEG_DC_TABLES: (LONG, tables[1]),
        JPEG_AC_TABLES: (LONG, tables[2]),
    }
    channels = len(components)
    if channels == 3:
        entries[SUBSAMPLING] = (SHORT, [1, 1])
    kind = YCBCR if channels == 3 else GREY
    return tiff([page(channels, 8, kind, compression=OLD_JPEG, strips=[blob, entropy], entries=entries)])


def header_files():
    """Headers that Windows does not open, and samples that it reads otherwise than Pillow."""
    yield old_jpeg((1, 3, 3))  # One quantisation table for three samples of YCbCr, which use two.
    yield old_jpeg((3, 1, 3))
    yield old_jpeg((3, 3, 1))
    grey = LOSSY_FILES["jpeg-grey"]
    yield tiff([jpeg_page(1, GREY, grey[2:], (24, 20))])  # JPEG in a strip without its start.
    yield tiff([jpeg_page(1, GREY, grey.replace(b"\xff\xdb\x00\x43\x00", b"\xff\xdb\x00\x43\x0f", 1), (24, 20))])
    fields, strips = page(3, 8, RGB)
    del fields[SAMPLES]
    yield tiff([(fields, strips)])  # RGB without samples per pixel, which are three.
    yield tiff([page(9, 8, RGB, extra=(STRAIGHT, 0, 0, 0, 0))])
    yield tiff([page(10, 8, RGB, extra=(STRAIGHT, 0, 0, 0, 0, 0))])  # Ten samples.
    fields, strips = page(1, 8, PALETTE)
    del fields[COLORMAP]
    yield tiff([(fields, strips)])  # Indexes without colours.
    predictor = {PREDICTOR: (SHORT, [2])}
    for bits in (2, 1):
        yield tiff([page(1, bits, GREY, compression=DEFLATE, strips=[stored(rows(1, bits))], entries=predictor)])
    yield tiff([page(2, 8, PALETTE, extra=(PREMULTIPLIED,))])
    yield tiff([page(2, 8, GREY, strips=rows(2, 8, planes=True), entries={PLANAR: (SHORT, [2])})])  # No extra.


# Rules of Windows' TIFF decoder that no other sheet shows.
def without(fields_and_strips, *tags):
    fields, strips = fields_and_strips
    return {tag: value for tag, value in fields.items() if tag not in tags}, strips


def ccitt_rows():
    """Modified Huffman rows, each a byte: white, three black, white."""
    white = ["00110101", "000111", "0111", "1000", "1011", "1100", "1110", "1111", "10011"]
    out = b""
    for y in range(HEIGHT):
        bits = white[y] + "10" + white[8 - y]
        bits += "0" * (-len(bits) % 8)
        out += int(bits, 2).to_bytes(len(bits) // 8, "big")
    return out


def old_lzw(data):
    """LZW of the old kind: codes of nine bits from the lowest bit, with a clear code often enough."""
    codes = []
    for at, value in enumerate(data):
        if at % 200 == 0:
            codes.append(256)
        codes.append(value)
    codes.append(257)
    number = sum(code << 9 * index for index, code in enumerate(codes))
    return number.to_bytes(-(-len(codes) * 9 // 8), "little")


def float_predicted(values, width):
    """32-bit floating point numbers as the floating point predictor stores them: in each row the bytes of every
    number from the highest, in planes, each byte less the one before it."""
    out = b""
    for at in range(0, len(values), width):
        numbers = struct.pack(f">{width}f", *values[at : at + width])
        planes = bytes(numbers[plane::4][x] for plane in range(4) for x in range(width))
        out += bytes((planes[x] - (planes[x - 1] if x else 0)) & 0xFF for x in range(len(planes)))
    return out


def decompile_files():
    """Rules read from Windows' decoder: predictors, kinds of tags, samples and tags it cannot read."""
    rgb, grey = rows(3, 8), rows(1, 8)
    deflated = {PREDICTOR: (SHORT, [4])}
    yield tiff([page(3, 8, RGB, compression=DEFLATE, strips=[stored(rgb)], entries=deflated)])  # Predictor 4.
    yield tiff([page(3, 8, RGB, compression=DEFLATE, strips=[stored(rgb)], entries={PREDICTOR: (SHORT, [0xFFFF])})])
    floats = [((x * 29 + y * 7) % 256) / 255 for y in range(HEIGHT) for x in range(WIDTH)]
    numbers = struct.pack(f"<{len(floats)}f", *floats)
    predictor = {PREDICTOR: (SHORT, [2]), SAMPLE_FORMAT: (SHORT, [3])}
    yield tiff([page(1, 32, GREY, compression=DEFLATE, strips=[stored(numbers)], entries=predictor)])
    # A predictor beside compressions that have none: it is ignored.
    two = {PREDICTOR: (SHORT, [2])}
    yield tiff([page(3, 8, RGB, entries=two)])
    yield tiff([page(1, 8, GREY, compression=PACKBITS, strips=[packbits(grey)], entries=two)])
    yield tiff([page(1, 1, WHITE_IS_ZERO, compression=CCITT_RLE, strips=[ccitt_rows()])])
    yield tiff([page(1, 1, WHITE_IS_ZERO, compression=CCITT_RLE, strips=[ccitt_rows()], entries=two)])
    # Places and sizes of strips that are not integers of 16 or 32 bits.
    plain = tiff([page(3, 8, RGB)])
    found = _entries(plain)
    fields = {tag: (LONG if tag in (STRIP_OFFSETS, STRIP_COUNTS) else SHORT, values) for tag, values in found.items()}
    yield _replaced(plain, fields | {STRIP_OFFSETS: (BYTE, found[STRIP_OFFSETS])})
    yield _replaced(plain, fields | {STRIP_COUNTS: (RATIONAL, [found[STRIP_COUNTS][0], 1])})
    # CMYK and CIELab of too few samples.
    yield tiff([page(3, 8, SEPARATED)])
    yield tiff([page(2, 8, CIELAB)])
    # White as zero, in planes, beside a sample of no meaning.
    yield tiff([page(2, 8, WHITE_IS_ZERO, extra=(0,), strips=rows(2, 8, planes=True), entries={PLANAR: (SHORT, [2])})])
    yield tiff([page(5, 2, RGB, extra=(2, 0))])  # RGB and alpha of 2 bits, and a sample of no meaning.
    # Bits per sample and rows per strip whose values lie beyond the file.
    fields = {tag: (LONG if tag in (STRIP_OFFSETS, STRIP_COUNTS) else SHORT, values) for tag, values in found.items()}
    beyond = _replaced(plain, fields)
    yield _pointed_beyond(beyond, BITS)
    yield _pointed_beyond(beyond, ROWS_PER_STRIP, kind=LONG, count=3)
    # Damage that is still refused: LZW of the old kind, and the floating point predictor, cut short.
    yield tiff([page(3, 8, RGB, compression=LZW, strips=[old_lzw(rgb)[:150]])])
    predicted_floats = float_predicted(floats, WIDTH)
    float_predictor = {PREDICTOR: (SHORT, [3]), SAMPLE_FORMAT: (SHORT, [3])}
    yield tiff(
        [page(1, 32, GREY, compression=DEFLATE, strips=[stored(predicted_floats)[:150]], entries=float_predictor)]
    )
    yield tiff([page(3, 8, RGB, compression=LZW, strips=[old_lzw(rgb)])])  # Whole, to compare.
    yield tiff([page(1, 32, GREY, compression=DEFLATE, strips=[stored(predicted_floats)], entries=float_predictor)])


def _pointed_beyond(data, tag, *, kind=SHORT, count=None):
    """The file with the entry of ``tag`` pointing at values beyond its end."""
    (start,) = struct.unpack_from("<I", data, 4)
    (entries,) = struct.unpack_from("<H", data, start)
    out = bytearray(data)
    for at in range(start + 2, start + 2 + 12 * entries, 12):
        if struct.unpack_from("<H", out, at)[0] == tag:
            values = count or struct.unpack_from("<I", out, at + 4)[0]
            struct.pack_into("<HII", out, at + 2, kind, max(values, 3), len(data) + 1000)
    return bytes(out)


def probe_files():
    """CMYK without samples per pixel, whose colours Windows converts by its own profile: drawn or not."""
    fields, strips = page(4, 8, SEPARATED)
    yield tiff([without((fields, strips), SAMPLES)])


def cases():
    yield "emfplus-images-tiff-sample-rules", sheet_of(rules_cases())
    yield "emfplus-images-damaged-strips", sheet_of(damaged_cases())
    yield "emfplus-images-tiff-header-rules", sheet_of(header_files())
    yield "emfplus-images-tiff-decompile-rules", sheet_of(decompile_files())
    yield "emfplus-images-tiff-decompile-probe", sheet_of(probe_files())
