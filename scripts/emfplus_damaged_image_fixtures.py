"""EMF+ sheets of damaged image files, and of files of formats that GDI+ has no codec for.

A black bar follows each image, to show that the rest of the picture is drawn.
Files are written byte by byte, or changed from the fixed files of
emfplus_lossy_images.py, so that they do not depend on a library's version.
"""

import struct
import zlib
from base64 import b85decode

from emfplus_image_fixtures import HEIGHT, WIDTH, Sheet, chunk, placeable_wmf, plain_emf, plus_emf, png, stored
from emfplus_lossy_images import FILES as LOSSY_FILES
from emfplus_refused_bmp_fixtures import bmp
from emfplus_refused_image_fixtures import PART, WHOLE, frame, gif, lzw, pattern
from emfplus_refused_jpeg_fixtures import segments
from emfplus_refused_tiff_fixtures import (
    ASCII,
    BITS,
    COMPRESSION,
    GREY,
    HEIGHT_TAG,
    LONG,
    PHOTOMETRIC,
    PLANAR,
    PREDICTOR,
    RGB,
    ROWS_PER_STRIP,
    SAMPLES,
    SHORT,
    STRIP_COUNTS,
    TILE_WIDTH,
    WHITE_IS_ZERO,
    WIDTH_TAG,
    page,
    rows,
    tiff,
)

from pillow_wmf.emfplus.constants import InterpolationMode as Mode
from pillow_wmf.emfplus.drawing import FillRects
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.png_files import PNG_PASSES

BLACK = 0xFF000000
JPEG_SIZE = 24, 20
FILL_ORDER = 266


def sheet_of(files, *, size=(WIDTH, HEIGHT), scale=2, columns=5):
    """Files of ``size`` in a grid at ``scale`` times their size, each with a black bar after it."""
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    width, height = (scale * side for side in size)
    for index, data in enumerate(files):
        x, y = index % columns * (width + 3) + 1, index // columns * (height + 2) + 1
        sheet.image(sheet.define(Bitmap.from_file(data)), (0, 0, *size), (x, y, width, height))
        sheet.writer.add(FillRects(BLACK, [(x + width, y, 2, height)], compressed=True, color_brush=True))
    return sheet.finished()


# Formats without a codec in GDI+, or files of no format.
WEBP = b85decode(
    "Qb|TeLI3~&S4BclR!}%hHUIzsFABf`0J$<m^gnhH(f@#gwrwPX+4!S;?+6G4QkcdI2nzm>E(j)Rs_hsOUq4{f52GphbN~"
)  # Lossless, of ``sample`` without alpha; Pillow made it.


def noise(size, seed=1):
    values, state = bytearray(), seed
    for _ in range(size):
        state = (state * 1103515245 + 12345) & 0x7FFFFFFF
        values.append(state >> 16 & 0xFF)
    return bytes(values)


def unknown_files():
    yield noise(200)
    yield WEBP
    yield b"II\xbc\x01" + struct.pack("<I", 8) + bytes(6)  # JPEG XR's header, with an empty directory.
    yield b"\0\0\0\x0cjP  \r\n\x87\n" + bytes(20)  # The signature of JPEG 2000.
    emf = plain_emf().to_bytes()
    yield emf
    yield plus_emf(dual=True).to_bytes()
    wmf = placeable_wmf((0, 0, 48, 40))
    yield wmf
    yield wmf[22:]  # Without the placeable header.
    yield b""
    yield bytes(16)
    yield b"8BPS\0\1" + bytes(6) + struct.pack(">HIIHH", 3, HEIGHT, WIDTH, 8, 3)  # A Photoshop header.
    yield struct.pack(">I", 24) + b"ftypheic" + bytes(4) + b"mif1heic"  # The start of a HEIF file.
    yield b'<svg xmlns="http://www.w3.org/2000/svg" width="11" height="8"><rect width="11" height="8"/></svg>'


# PNG.
def with_crc(data, name, change=1):
    """The file with the CRC of its first chunk ``name`` changed."""
    at = data.index(name)
    (length,) = struct.unpack_from(">I", data, at - 4)
    end = at + 4 + length
    return data[:end] + struct.pack(">I", struct.unpack_from(">I", data, end)[0] ^ change) + data[end + 4 :]


def with_idat(data, stream):
    at = data.index(b"IDAT") - 4
    (length,) = struct.unpack_from(">I", data, at)
    return data[:at] + chunk(b"IDAT", stream) + data[at + 12 + length :]


def idat_rows(data):
    """The rows of a file of one stored block."""
    at = data.index(b"IDAT") + 4
    (size,) = struct.unpack_from("<H", data, at + 3)
    return data[at + 7 : at + 7 + size]


def two_blocks(lines, split, second_header=b"\x01", *, wrong_size=False):
    """A zlib stream of two stored blocks, the second with its own header byte."""
    first, second = lines[:split], lines[split:]
    size = len(second) ^ (0x10 if wrong_size else 0)
    return (
        b"\x78\x01\x00"
        + struct.pack("<HH", len(first), len(first) ^ 0xFFFF)
        + first
        + second_header
        + struct.pack("<HH", size, len(second) ^ 0xFFFF)
        + second
        + struct.pack(">I", zlib.adler32(lines))
    )


def fixed_huffman(literals, *, far=None):
    """A zlib stream of one block of fixed codes: ``literals``, then a copy from ``far`` bytes back, then the rest."""
    bits, count = 0, 0

    def put(value, size, reverse=True):
        nonlocal bits, count
        if reverse:
            value = int(f"{value:0{size}b}"[::-1], 2)
        bits |= value << count
        count += size

    put(1, 1, False)  # The last block.
    put(1, 2, False)  # Of fixed codes.
    for at, value in enumerate(literals):
        if far is not None and at == far[0]:
            put(0b0000001, 7)  # A length of 3.
            put(far[1], 5)  # A distance code; 29 is up to 32768 bytes back, and more bits follow.
            put(0, 13, False)
        if value < 144:
            put(0x30 + value, 8)
        else:
            put(0x190 + value - 144, 9)
    put(0, 7)  # The end of the block.
    body = bits.to_bytes((count + 7) // 8, "little")
    return b"\x78\x01" + body + struct.pack(">I", zlib.adler32(literals))


def with_filter(data, row, value=5):
    """A file of one stored block whose ``row`` has the filter ``value``."""
    lines = bytearray(idat_rows(data))
    size = len(lines) // HEIGHT
    lines[row * size] = value
    return with_idat(data, stored(bytes(lines)))


def png_files():
    rgb, rgba, palette = png(2, 8), png(6, 8), png(3, 4)
    lines = idat_rows(rgb)
    size = len(lines) // HEIGHT
    yield with_crc(rgb, b"IDAT")
    yield with_crc(rgb, b"IHDR")
    yield with_crc(png(2, 8, before=[(b"tEXt", b"Comment\0damaged")]), b"tEXt")
    yield with_crc(palette, b"PLTE")
    yield with_crc(palette, b"IDAT")
    yield with_idat(rgb, stored(lines)[:-4] + bytes(4))  # A wrong Adler-32.
    yield with_idat(rgba, stored(idat_rows(rgba))[:-4] + bytes(4))
    yield with_idat(rgb, two_blocks(lines, 4 * size, b"\x07"))  # A block of the reserved type after four rows.
    yield with_idat(rgb, two_blocks(lines, 4 * size, wrong_size=True))
    yield with_idat(rgb, fixed_huffman(lines, far=(4 * size, 29)))  # A copy from before the start.
    yield with_idat(rgb, fixed_huffman(lines, far=(4 * size, 30)))  # A distance code that does not exist.
    yield with_idat(rgb, fixed_huffman(lines))  # Undamaged, to compare.
    yield with_idat(rgb, b"\x78\x02" + stored(lines)[2:])  # A wrong check of the zlib header.
    yield with_filter(rgb, 4)  # A filter that does not exist.
    yield with_filter(rgb, 0)
    yield with_filter(rgba, 4)
    yield with_filter(png(3, 4), 4)
    interlaced = png(6, 8, interlaced=True)
    yield with_idat(interlaced, stored(idat_rows(interlaced))[:-4] + bytes(4))
    whole = stored(lines)
    halves = chunk(b"IDAT", whole[:150]), chunk(b"IDAT", whole[150:])
    yield rgb.replace(chunk(b"IDAT", whole), with_crc(halves[0], b"IDAT") + halves[1])  # The first of two chunks.
    yield rgb.replace(chunk(b"IDAT", whole), halves[0] + with_crc(halves[1], b"IDAT"))
    yield with_idat(rgb, whole + b"junk after the stream")
    yield rgb[: -len(chunk(b"IEND", b""))]  # Without IEND.


def jpeg_without(data, marker):
    """The file without its segments of ``marker``."""
    out, last = b"", 0
    for found, start, end in segments(data):
        if found == marker:
            out, last = out + data[last:start], end
    return out + data[last:]


def changed(data, at, value):
    return data[:at] + bytes((value,)) + data[at + 1 :]


def jpeg_files():
    rgb, subsampled, grey = LOSSY_FILES["jpeg-444"], LOSSY_FILES["jpeg-420"], LOSSY_FILES["jpeg-grey"]
    progressive = LOSSY_FILES["jpeg-progressive"]
    middle = (rgb.rindex(b"\xff\xda") + len(rgb)) // 2
    yield changed(rgb, middle, rgb[middle] ^ 0x10)  # Entropy-coded data with a wrong bit.
    yield changed(changed(rgb, middle, 0xFF), middle + 1, 0x77)  # A marker of no meaning inside the scan.
    yield rgb[:middle] + b"\xff\xd0" + rgb[middle:]  # A restart marker without restarts.
    yield rgb[:middle] + b"\xff\xd8" + rgb[middle:]  # The start of another image.
    sub_middle = (subsampled.rindex(b"\xff\xda") + len(subsampled)) // 2
    yield changed(subsampled, sub_middle, subsampled[sub_middle] ^ 0x10)
    yield changed(changed(subsampled, sub_middle, 0xFF), sub_middle + 1, 0x77)
    grey_middle = (grey.rindex(b"\xff\xda") + len(grey)) // 2
    yield changed(grey, grey_middle, grey[grey_middle] ^ 0x10)
    yield changed(changed(grey, grey_middle, 0xFF), grey_middle + 1, 0x77)
    scans = [at for at in range(len(progressive)) if progressive[at : at + 2] == b"\xff\xda"]
    second = (scans[1] + scans[2]) // 2
    yield changed(progressive, second, progressive[second] ^ 0x10)
    fifth = (scans[4] + scans[5]) // 2
    yield changed(changed(progressive, fifth, 0xFF), fifth + 1, 0x77)
    yield jpeg_without(rgb, 0xC4)  # No Huffman tables.
    yield jpeg_without(rgb, 0xDB)  # No quantization tables.
    sos = rgb.rindex(b"\xff\xda")
    yield changed(rgb, sos + 5, 9)  # A scan of a component that the frame does not have.
    dht = rgb.index(b"\xff\xc4")
    yield changed(rgb, dht + 5 + 8, 0xFF)  # A Huffman table of more codes than there can be.
    yield rgb[: sos - 5]  # Cut in the tables.
    yield rgb[: sos + 10]  # Cut in the header of the scan.
    yield rgb[: middle + 1] + bytes(100)  # Cut in the scan, with zeros after it.


# TIFF.
def lzw_tiff(data, *, wrong_at=None):
    """TIFF LZW of literal codes, with a clear code often enough that they stay at nine bits."""
    codes = []
    for at, value in enumerate(data):
        if at % 200 == 0:
            codes.append(256)
        codes.append(400 if at == wrong_at else value)
    codes.append(257)
    number = 0
    for code in codes:
        number = number << 9 | code
    size = -(-len(codes) * 9 // 8)
    return (number << size * 8 - len(codes) * 9).to_bytes(size, "big")


def tiff_files():
    plain = rows(3, 8)
    good = tiff([page(3, 8, RGB)])
    (start,) = struct.unpack_from("<I", good, 4)
    yield good[:start] + b"\xff\x00" + good[start + 2 :]  # More directory entries than the file has.
    yield good[:start] + b"\0\0" + good[start + 2 :]  # None at all.
    yield struct.pack("<2sHI", b"II", 42, len(good) + 100) + good[8:]  # A directory beyond the file.
    fields, strips = page(3, 8, RGB)
    fields[BITS] = (SHORT, [])
    yield tiff([(fields, strips)])  # Bits per sample of no values.
    yield tiff([page(3, 8, RGB, entries={ROWS_PER_STRIP: (LONG, [0])})])
    yield tiff([page(3, 8, RGB, compression=8, strips=[two_blocks(plain, 4 * 33, b"\x07")])])
    yield tiff([page(3, 8, RGB, compression=8, strips=[stored(plain)[:-4] + bytes(4)])])  # A wrong Adler-32.
    yield tiff([page(3, 8, RGB, compression=5, strips=[lzw_tiff(plain)])])  # Undamaged, to compare.
    yield tiff([page(3, 8, RGB, compression=5, strips=[lzw_tiff(plain)[:150]])])  # Cut short.
    yield tiff(
        [page(3, 8, RGB, compression=5, strips=[lzw_tiff(plain, wrong_at=4 * 33)])]
    )  # A code not yet in the table.
    yield tiff([page(3, 8, RGB, entries={COMPRESSION: (SHORT, [5])})])  # Raw pixels read as LZW.


# GIF.
def gif_files():
    first, second = frame(WHOLE, pattern(WHOLE)), frame(PART, pattern(PART, 7))
    descriptor = second.index(b"\x2c")
    yield gif([first, second[: descriptor + 5]], end=b"")  # Cut in the descriptor of the second frame.
    yield gif([first, second[: descriptor + 10] + b"\xff" + second[descriptor + 11 :]])  # Codes of 255 bits.
    yield gif([first], end=b"\x55")  # A byte of no meaning instead of the trailer.
    yield gif([first, b"\x55", second])  # And before the second frame.
    codes = bytearray(lzw(pattern(PART, 7)))
    codes[6] |= 0xF0
    yield gif([first, frame(PART, (), data=bytes(codes))])  # A second frame of codes not yet in the table.
    yield gif([b"\x21\x99\x03abc\0" + first])  # An extension of unknown type.
    animated = (0, 10, None)
    yield gif([frame(WHOLE, pattern(WHOLE), control=animated), frame(PART, (), data=bytes(codes), control=animated)])


# BMP.
def bmp_files():
    good = bmp(24)
    yield good[:14] + struct.pack("<I", 0) + good[18:]  # A header of no size.
    yield good[:14] + struct.pack("<I", 41) + good[18:]
    yield good[:28] + struct.pack("<H", 0) + good[30:]  # No bits per pixel.
    yield good[:30] + struct.pack("<I", 7) + good[34:]  # A compression that does not exist.
    yield good[:28] + struct.pack("<H", 255) + good[30:]


# Bands of damaged PNG files, and details of the rules above.
BAND_SIZE = 22, 24


def levels(kind, depth, x, y):
    """Samples of a pixel that are nowhere zero, and opaque."""
    top = (1 << min(depth, 8)) - 1
    grey = 1 + (x * 13 + y * 7) % top
    values = {
        0: [grey],
        2: [40 + x * 9, 60 + y * 8, 200 - (x + y) * 3],
        3: [1 + (x + y) % top],
        4: [grey, 255],
        6: [40 + x * 9, 60 + y * 8, 200 - (x + y) * 3, 255],
    }[kind]
    return [value * 257 for value in values] if depth == 16 else values


def band_rows(kind, depth, width, height):
    lines = []
    for y in range(height):
        number, count = 0, 0
        for x in range(width):
            for value in levels(kind, depth, x, y):
                number, count = number << depth | value, count + depth
        lines.append(b"\0" + (number << -count % 8).to_bytes(-(-count // 8)))
    return b"".join(lines)


def band_png(kind, depth, width, stream=None, *, height=BAND_SIZE[1]):
    """A file whose zlib stream is ``stream`` of its rows, or else the rows with a wrong Adler-32."""
    lines = band_rows(kind, depth, width, height)
    header = struct.pack(">IIBBBBB", width, height, depth, kind, 0, 0, 0)
    chunks = chunk(b"IHDR", header)
    if kind == 3:
        chunks += chunk(b"PLTE", b"".join(bytes((50 + i * 3 % 200, 100, 255 - i)) for i in range(1 << depth)))
    data = stream(lines) if stream else stored(lines)[:-4] + bytes(4)
    return b"\x89PNG\r\n\x1a\n" + chunks + chunk(b"IDAT", data) + chunk(b"IEND", b"")


def band_files():
    """Wrong checksums after all rows, and damage after 16 rows and in the 18th, which show whole bands kept."""
    for kind, depth, width in (
        (2, 8, 11),
        (2, 8, 20),
        (2, 8, 6),
        (6, 8, 11),
        (6, 8, 5),
        (0, 8, 20),
        (0, 8, 13),
        (3, 8, 20),
        (3, 4, 20),
        (3, 1, 22),
        (4, 8, 11),
        (4, 8, 20),
        (2, 16, 11),
        (6, 16, 8),
        (0, 16, 11),
        (0, 4, 20),
    ):
        yield band_png(kind, depth, width)
    size = 1 + 3 * 11
    yield band_png(2, 8, 11, lambda lines: fixed_huffman(lines, far=(16 * size, 30)))
    yield band_png(2, 8, 11, lambda lines: two_blocks(lines, 16 * size, b"\x07"))
    yield band_png(2, 8, 11, lambda lines: fixed_huffman(lines, far=(17 * size + 10, 30)))


def rule_files():
    filtered = png(2, 8, filtered=True)  # Rows that declare each filter in turn.
    yield with_filter(filtered, 3)
    yield with_filter(filtered, 1, 255)
    plain = rows(3, 8)
    middle = 4 * 33 + 10  # In the fifth row.
    yield tiff([page(3, 8, RGB, compression=8, strips=[two_blocks(plain, middle, b"\x07")])])
    yield tiff([page(3, 8, RGB, compression=8, strips=[fixed_huffman(plain, far=(middle, 30))])])
    yield tiff([page(3, 8, RGB, compression=5, strips=[lzw_tiff(plain, wrong_at=middle)])])
    yield tiff([page(3, 8, RGB, compression=5, strips=[lzw_tiff(plain)[:155]])])
    first, second = frame(WHOLE, pattern(WHOLE)), frame(PART, pattern(PART, 7))
    at = second.index(b"\x2c") + 10
    third = frame((6, 4, 5, 4), pattern((6, 4, 5, 4), 40))
    yield gif([first, second[:at] + b"\xff" + second[at + 1 :], third])  # A frame of 255 bits between two.
    codes = bytearray(lzw(pattern(WHOLE)))
    codes[6] |= 0xF0  # A code beyond the table in the first frame.
    yield gif([frame(WHOLE, (), data=bytes(codes))])
    good = bmp(24)
    yield good[:14] + struct.pack("<I", 52) + good[18:]
    yield good[:14] + struct.pack("<I", 16) + good[18:]
    yield bmp(24, compression=4, pixels=LOSSY_FILES["jpeg-444"])
    yield png(2, 8, interlaced=True)
    cut = png(2, 8, interlaced=True, cut=200)  # Before its last pass, after a whole one of the same size.
    yield cut
    yield cut


# Headers of no pixels, and interlaced files whose compressed data ends early.
def pass_rows(kind, depth, width, height):
    """The rows of each pass of an interlaced file, each with a filter byte."""
    passes = []
    for left, top, across, down in PNG_PASSES:
        columns = range(left, width, across)
        lines = b""
        for y in range(top, height, down) if columns else ():
            number, count = 0, 0
            for x in columns:
                for value in levels(kind, depth, x, y):
                    number, count = number << depth | value, count + depth
            lines += b"\0" + (number << -count % 8).to_bytes(-(-count // 8))
        passes.append(lines)
    return passes


def interlaced_png(kind, passes, extra=0):
    """An interlaced file whose compressed data ends properly after ``passes`` passes and ``extra`` bytes."""
    lines = pass_rows(kind, 8, WIDTH, HEIGHT)
    rows = b"".join(lines[:passes]) + b"".join(lines[passes:])[:extra]
    header = struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, kind, 0, 0, 1)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", stored(rows)) + chunk(b"IEND", b"")


def header_files():
    good = bmp(24)
    yield good[:18] + struct.pack("<i", 0) + good[22:]  # No width.
    yield good[:22] + struct.pack("<i", 0) + good[26:]  # No height.
    rgb = png(2, 8)
    yield rgb.replace(chunk(b"IHDR", rgb[16:29]), chunk(b"IHDR", bytes(4) + rgb[20:29]))
    at = rgb.index(b"IDAT")
    yield rgb[:at] + b"YDAT" + rgb[at + 4 :]  # No pixels, but a chunk of unknown type.
    text = png(2, 8, before=[(b"tEXt", b"Comment\0text")])
    at = text.index(b"tEXt") - 4
    yield text[:at] + struct.pack(">I", 0xFFFFFF00) + text[at + 4 :]  # A chunk longer than the file.
    jpeg = LOSSY_FILES["jpeg-444"]
    sof = jpeg.index(b"\xff\xc0")
    yield jpeg[: sof + 7] + bytes(2) + jpeg[sof + 9 :]  # A frame of no width.
    for kind, passes, extra in ((2, 1, 0), (2, 2, 0), (2, 4, 0), (2, 5, 20), (6, 3, 0), (2, 0, 2), (2, 4, 0)):
        yield interlaced_png(kind, passes, extra)
    yield gif([frame(WHOLE, pattern(WHOLE))], canvas=(0, 0))


# GIF files that end inside the data of a frame, codes of unusual sizes, and frames beyond the canvas.
ANIMATED = (0, 10, None)


def interlaced_order(indexes, height=HEIGHT):
    """The rows of ``indexes`` in the order of an interlaced frame."""
    width = len(indexes) // height
    order = [*range(0, height, 8), *range(4, height, 8), *range(2, height, 4), *range(1, height, 2)]
    return [value for y in order for value in indexes[y * width : (y + 1) * width]]


def gif_cut_files():
    """The same cut files several times, some right after a whole file of the same size, to see whether memory shows."""
    good = gif([frame(WHOLE, pattern(WHOLE, 7))])
    whole = frame(WHOLE, pattern(WHOLE))
    data = whole.index(b"\x2c") + 11  # After the code size.
    inside = gif([whole[: data + 41]], end=b"")  # 40 bytes into the first sub-block.
    yield inside
    yield good
    yield inside
    yield inside
    yield good
    yield gif([whole[: data - 1]], end=b"")  # At the code size.
    yield good
    yield gif([whole[: data + 1]], end=b"")  # After the size of the first sub-block.
    small = frame(WHOLE, pattern(WHOLE), block=16)
    start = small.index(b"\x2c") + 11
    yield gif([small[: start + 2 * 17 + 9]], end=b"")  # In the third of sub-blocks of 16 bytes.
    yield good
    yield gif([small[: start + 2 * 17 + 9]], end=b"")
    yield gif([small[: start + 3 * 17]], end=b"")  # After three whole sub-blocks.
    three = gif([frame(WHOLE, pattern(WHOLE, count=8), size=3)[:-12]], colors=8, end=b"")
    yield three
    yield gif([frame(WHOLE, pattern(WHOLE, 5, count=8), size=3)], colors=8)
    yield three
    part = frame(PART, pattern(PART))
    yield gif([part[: part.index(b"\x2c") + 11 + 12]], end=b"", background=77)  # A part of the canvas.
    yield gif([whole, frame(PART, pattern(PART, 7))[:-30]], end=b"")  # A later frame.
    later = gif([whole, frame(WHOLE, pattern(WHOLE, 7))[:-40]], end=b"")
    yield later
    yield good
    yield later
    animated = frame(WHOLE, pattern(WHOLE), control=ANIMATED)
    yield gif([animated[: animated.index(b"\x2c") + 11 + 41]], end=b"")  # The first frame of an animation.
    own = frame(WHOLE, pattern(WHOLE, count=4), own=4)
    yield gif([own[: own.index(b"\x2c") + 11 + 3 * 4 + 21]], end=b"")  # Index 0 is not black here.
    yield gif([own[: own.index(b"\x2c") + 10 + 5]], end=b"")  # In the local color table.
    interlaced = frame(WHOLE, interlaced_order(pattern(WHOLE)), interlaced=True)
    yield gif([interlaced[: data + 61]], end=b"")
    yield gif([frame(WHOLE, interlaced_order(pattern(WHOLE, 7)), interlaced=True)])
    yield gif([interlaced[: data + 61]], end=b"")


def gif_code_size_files():
    """Codes of sizes beyond 2 to 8 bits, in the first frame and in a later one."""
    yield gif([frame(WHOLE, [0] * 88, size=0)])
    yield gif([frame(WHOLE, pattern(WHOLE, count=2), size=1)])
    yield gif([frame(WHOLE, pattern(WHOLE), size=9)])
    yield gif([frame(WHOLE, pattern(WHOLE, count=512), size=9)])
    yield gif([frame(WHOLE, pattern(WHOLE), size=10)])
    yield gif([frame(WHOLE, pattern(WHOLE), size=11)])
    yield gif([frame(WHOLE, pattern(WHOLE, count=2048), size=11)])
    first = frame(WHOLE, pattern(WHOLE))
    for size, count in ((0, 1), (1, 2), (9, 256), (11, 256)):
        yield gif([first, frame(PART, pattern(PART, 7, count=count), size=size)])
    yield gif([frame(WHOLE, pattern(WHOLE), size=9, control=ANIMATED), frame(PART, pattern(PART, 7), control=ANIMATED)])
    yield gif([frame(PART, pattern(PART), size=9)], background=77)


DISTINCT = [index + 1 for index in range(WIDTH * HEIGHT)]  # Indexes whose colors tell where each pixel came from.


def cut(data, start, block, whole, part=None):
    """``data`` cut after ``whole`` sub-blocks of ``block`` bytes from ``start``, then the size and ``part`` bytes of the next.

    Without ``part``, the file ends where the size of the next sub-block would be.
    """
    return data[: start + whole * (block + 1) + (0 if part is None else part + 1)]


def gif_cut_offset_files():
    """Where the pixels of a file cut inside its data go, by sub-blocks of several sizes."""

    def cut_gif(block, whole, part=None, *, before=b"", **options):
        data = frame(WHOLE, DISTINCT, block=block, **options)
        start = data.index(b"\x2c") + 10 + 3 * options.get("own", 0) + 1  # The size of the first sub-block.
        return gif([before + cut(data, start, block, whole, part)], end=b"")

    for whole, part in ((1, None), (1, 0), (1, 8), (2, 8), (3, 8), (4, 8), (5, 8), (2, 15), (2, 1)):
        yield cut_gif(16, whole, part)
    for part in (20, 60, 101):
        yield cut_gif(255, 0, part)
    yield cut_gif(255, 1)  # Without the terminator.
    yield cut_gif(32, 1, 16)
    yield cut_gif(32, 2, 16)
    yield cut_gif(8, 4, 4)
    yield cut_gif(8, 8, 4)
    three = gif([frame(WHOLE, pattern(WHOLE, count=8), size=3)[:-12]], colors=8, end=b"")
    yield three
    comment = b"\x21\xfe" + (b"\xff" + bytes(255)) * 2 + b"\x5a" + bytes(90) + b"\0"  # 600 bytes of a comment.
    at = three.index(b"\x2c")
    yield three[:at] + comment + three[at:]
    yield cut_gif(16, 2, 8, before=comment)
    yield cut_gif(255, 0, 82)
    yield cut_gif(16, 2, 8, own=4)  # Index 0 is not black here.
    yield cut_gif(16, 2, 8, interlaced=True)
    yield cut_gif(16, 4, 8, interlaced=True)
    later = frame(WHOLE, DISTINCT, block=16)
    start = later.index(b"\x2c") + 11
    yield gif([frame(WHOLE, pattern(WHOLE)), cut(later, start, 16, 2, 8)], end=b"")
    small = frame(PART, DISTINCT[:24], block=16)
    yield gif([frame(WHOLE, pattern(WHOLE)), cut(small, small.index(b"\x2c") + 11, 16, 1, 8)], end=b"")
    animated = frame(WHOLE, DISTINCT, block=16, control=ANIMATED)
    yield gif([cut(animated, animated.index(b"\x2c") + 11, 16, 2, 8)], end=b"")
    yield gif([cut(small, small.index(b"\x2c") + 11, 16, 1, 8)], end=b"", background=77)
    yield cut_gif(16, 6)  # All but the last sub-block, which is shorter.


def gif_code_size_rule_files():
    """Codes of 1 bit and of none, in more places."""
    yield gif([frame(WHOLE, pattern(WHOLE, count=2), size=1, own=4)])  # Index 0 is not black here.
    size_2 = frame(WHOLE, pattern(WHOLE, count=4), size=2)
    at = size_2.index(b"\x2c") + 10
    yield gif([size_2[:at] + b"\x01" + size_2[at + 1 :]])  # Codes of 3 bits, with a code size of 1.
    yield gif([frame(PART, pattern(PART, count=2), size=1)], background=77)
    yield gif([frame(WHOLE, pattern(WHOLE), control=ANIMATED), frame(PART, [0] * 24, size=0, control=ANIMATED)])
    first, second = frame(WHOLE, pattern(WHOLE)), frame(PART, pattern(PART, 7))
    at = second.index(b"\x2c") + 10
    yield gif([first, second[:at] + b"\x0c" + second[at + 1 :], frame(PART, [0] * 24, size=0)])  # After 12 bits.
    yield gif([frame(PART, [0] * 24, size=0)], background=77)
    yield gif([first, frame(PART, pattern(PART, 7, count=2), size=1, own=4)])


BEYOND = 20, 14  # The source rectangle, larger than the canvas of 11 by 8 pixels.


def gif_beyond_files():
    """Frames that reach beyond the canvas to the right, below and both, in still files and animations."""
    whole = frame(WHOLE, pattern(WHOLE))
    right, below, both, far = (7, 2, 6, 4), (2, 5, 6, 4), (7, 5, 6, 4), (200, 100, 6, 4)
    over, wide, tall, outside = (5, 4, 9, 7), (6, 0, 9, 8), (0, 3, 11, 8), (12, 0, 4, 4)
    # One still frame.
    for box in (over, wide, tall, outside):
        yield gif([frame(box, pattern(box))], background=77)
    yield gif([frame(over, pattern(over, every=3, transparent=5), control=(0, 0, 5))], background=77)
    # Several still frames, drawn over each other.
    for box in (right, below, both, far, outside):
        yield gif([whole, frame(box, pattern(box, 7))], background=77)
    yield gif([frame(over, pattern(over)), frame(PART, pattern(PART, 7))], background=77)
    yield gif([whole, frame(right, pattern(right, 7)), frame(below, pattern(below, 40))], background=77)
    yield gif(
        [frame(WHOLE, pattern(WHOLE, every=3, transparent=5), control=(0, 0, 5)), frame(both, pattern(both, 7))],
        background=77,
    )
    yield gif([frame(PART, pattern(PART)), frame(both, pattern(both, 7))], background=77)
    yield gif([frame(WHOLE, pattern(WHOLE, count=4), own=4), frame(both, pattern(both, 7, count=4), own=4)], colors=0)
    # Animations, which show their first frame.
    for first, second in ((over, PART), (wide, PART), (tall, PART), (outside, PART), (WHOLE, both), (WHOLE, far)):
        yield gif([frame(first, pattern(first), control=ANIMATED), frame(second, pattern(second, 7), control=ANIMATED)])
    yield gif(
        [frame(PART, pattern(PART), control=ANIMATED), frame(both, pattern(both, 7), control=ANIMATED)], background=77
    )
    yield gif(
        [frame(over, pattern(over), control=ANIMATED), frame((12, 9, 4, 4), pattern(PART, 7), control=ANIMATED)],
        background=77,
    )
    yield gif(
        [
            frame(over, pattern(over, every=3, transparent=5), control=(0, 10, 5)),
            frame(PART, pattern(PART, 7), control=ANIMATED),
        ],
        background=77,
    )
    yield gif([frame(over, pattern(over)), frame(PART, pattern(PART, 7))], background=77, loop=0)  # A loop only.


def before_code_size(frames, last, *, own=0, padded=False, cut=None, **options):
    """``frames``, then ``last`` up to its code size, in a file of whole words that a comment after the header makes.

    EMF+ pads a file to whole words with zeros, which GDI+ reads as part of it; ``padded`` leaves one byte of
    padding, read as a code size of 0. ``cut`` is a number of bytes of the descriptor and color table instead.
    """
    data = gif([*frames, last[: last.index(b"\x2c") + (10 + 3 * own if cut is None else cut)]], end=b"", **options)
    at = 13 + 3 * options.get("colors", 256)
    size = (-len(data) - padded) % 4 or 4
    return data[:at] + b"\x21\xfe" + bytes((size,)) + b"z" * size + b"\0" + data[at:]


def gif_code_size_byte_files():
    """Files that end just before the code size of a first or a later frame, still and animated."""
    whole, part = frame(WHOLE, pattern(WHOLE)), frame(PART, pattern(PART, 7))
    for padded in (False, True):
        yield before_code_size([], whole, padded=padded)
    yield before_code_size([], frame(WHOLE, pattern(WHOLE, count=4), own=4), own=4)  # Index 0 is not black here.
    yield before_code_size([], part, background=77)
    animated = frame(WHOLE, pattern(WHOLE, count=4), own=4, control=ANIMATED)
    yield before_code_size([], animated, own=4)
    own = frame(PART, pattern(PART, 7, count=4), own=4)
    for padded in (False, True):
        yield before_code_size([whole], own, own=4, padded=padded)  # A later frame.
    yield before_code_size([whole], part)
    yield before_code_size([whole, part], frame((6, 4, 5, 4), pattern((6, 4, 5, 4), 40, count=4), own=4), own=4)
    first = frame(WHOLE, pattern(WHOLE), control=ANIMATED)
    yield before_code_size([first], frame(PART, pattern(PART, 7, count=4), own=4, control=ANIMATED), own=4)
    # The descriptor of the first frame, or the color table it announces, cut off.
    own = frame(WHOLE, pattern(WHOLE, count=4), own=4)
    for cut in (1, 5, 9):
        yield before_code_size([], whole, cut=cut)
    for cut in (10, 15):
        yield before_code_size([], own, cut=cut)
    yield before_code_size([], frame(WHOLE, pattern(WHOLE), control=ANIMATED), cut=5)
    yield before_code_size([], animated, cut=15)
    yield before_code_size([], frame(PART, pattern(PART)), cut=9, background=77)


# Damaged CCITT files, and tags damaged so that the decoder or the layout cannot read them (#287).
CCITT_SIZE = 32, 24
# One strip of a 1-bit picture of stripes and a box, as libtiff wrote it: Modified Huffman, Group 3 in one
# dimension and Group 4, of black where zero.
CCITT_STRIPS = {
    2: b85decode(
        "HGci@HU0ba_wV4x@7Umn@7w?#`}cq~z5DPrUj6>y$FQ(pn}Bd4-GDW24)1_9><IMWU*N~@*x-ln+yEW>_kcCM`|veh{r>0g*thT7fOqfRf"
        "Hi*o@HPGW^Z"
    ),
    3: b85decode(
        "025d5-v9}(@86&S_wV2V$M4wS0}tQ001@B6cmO81zkUEFtKYxC2ZJ8K2El%A04@YuumLr04)1^j*RUhd0PrvH0OR-UZ~=$!+yDsg-@E`5"
        "Ti?F`6IJiu-~-R!umQL4+kgwde(V5EU%z|+CcnRafB"
    ),
    4: b85decode(
        "Can8D@PY^+ltKs~f`kx31fc{FK?MjPf(R-IAc6}BAc6=egdqh91QaMiLM`D1g%Ffs1x5HlC_w}eK|%;1f(n8NAcDdOAc6`Z1Q0<&2q1zA"
        "5J3bGP=W{`g2D(Of=~ef5C"
    ),
}


# More strips of the same picture as libtiff wrote them: Group 3 in two dimensions and with fill bits before
# each EOL, and the top and bottom halves of the picture in Modified Huffman and Group 4.
FAX_STRIPS = {
    "2d": b85decode(
        "02!<I?|=meAc6@%2k+m&0tg_22|x!A-?#t}K?D#%Kn81j_uvAA5J3bK0DKts03eV-KnCDNy8sYHyda<hHS7rV03n1F0C@fT8~{NC5J3e1"
        "81LV_01^lwf(igLRqx;60uX`-AfN-c@7sU~Ac6=WpaV62{qO*x1Q0<e"
    ),
    "fill": b85decode(
        "00A|A{qO(*HU0ba00H;!-~q?)*x&(&@7w?Z9sBoy0X4n*@BuYm{r&&};K#55uwR>i0dOMSfB`jb4)1^gHS7rV00H1%-~q?)*x&(&@7w?Z"
        "9sBoy0X4n*@BuYm{r&&}=kM460k`klfB|>!-GBi#e*N$O0X6;m^Z"
    ),
    2: [
        b85decode("HGci@HU0ba_wV4x@7Umn@7w?#`}cq~z5DPrUj6>y$FQ(pn}Bd4-GDW24)1^"),
        b85decode("HS7rV;9ua!@7Umn@7w?#`}cq~z5DPrUj6>(@7TBR+kkiP-GDWI{qQyY`}6"),
    ],
    4: [
        b85decode("Can8D@PY^+ltKs~f`kx31fc{FK?MjPf(R-IAc6}BAc6=egdqh91QaMiLM`D101yE"),
        b85decode("Cb_U7Mi5kAgc5`hK?D>af(Rg}Ac6=iAc6=Wq7Xp@6d-~KAfW^hK?MjPf(R@if(Ru55CH"),
    ],
    # Tiles of 16 by 16 in Group 4, across and then down; the picture goes on below the image.
    "tiles": [
        b85decode("Can9y2q=UUAfW^lAcCNR3kV>h5eRA&C`G;&IxoTqC;)&6"),
        b85decode("JmCbP1QZ~GSV094f`k+xf`SMw1Q!S{5Lkq;g2D-51QY;31O"),
        b85decode("BeU%U5LiJ45Q2mfgb+}I31I{jLJAO2f(j5pP(cNR5K#yyK_~!#2m"),
        b85decode("KH&ujAfW^m1Q1w31rUOS5`+*?f(c;+6haCRP=X2&K~O;j01yE"),
    ],
}


def ccitt_page(compression, strip=None, **changes):
    """A page of ``CCITT_STRIPS``, or of ``strip`` or a list of strips; ``changes`` map tags, as ``t`` and their
    number, to entries or None."""
    width, height = CCITT_SIZE
    strip = CCITT_STRIPS[compression] if strip is None else strip
    fields, strips = page(1, 1, GREY, compression=compression, strips=strip if isinstance(strip, list) else [strip])
    fields |= {WIDTH_TAG: (SHORT, [width]), HEIGHT_TAG: (SHORT, [height]), ROWS_PER_STRIP: (SHORT, [height])}
    for name, entry in changes.items():
        if entry is None:
            del fields[int(name[1:])]
        else:
            fields[int(name[1:])] = entry
    return tiff([(fields, strips)])


def ccitt_files(compression):
    """Damaged CCITT files: Windows keeps the rows before the damage, and those after are black in fax codes."""
    width, _ = CCITT_SIZE
    strip = CCITT_STRIPS[compression]
    middle = len(strip) // 2
    yield ccitt_page(compression)  # Undamaged, to compare.
    yield ccitt_page(compression, strip[:middle])  # Cut short.
    # Codes that do not exist.
    yield ccitt_page(compression, strip[:middle] + b"\xff\xff\0\0" + strip[middle + 4 :])
    yield ccitt_page(compression, strip[:middle] + bytes(len(strip) - middle))  # Zeros, as of a lost end.
    yield ccitt_page(compression, t256=(SHORT, [width + 8]))  # Rows wider than the codes.
    yield ccitt_page(compression, t256=(SHORT, [width - 5]))  # Narrower.
    yield ccitt_page(compression, t279=(LONG, [len(strip) + 300]))  # A size beyond the file.


def fax_kind_files():
    """Fax codes in white where zero, in two dimensions, with the option of codes that are not compressed,
    which Windows does not draw, and in two strips."""
    strip = CCITT_STRIPS[4]
    yield ccitt_page(3, t262=(SHORT, [WHITE_IS_ZERO]))
    yield ccitt_page(4, t262=(SHORT, [WHITE_IS_ZERO]))
    yield ccitt_page(4, strip[: len(strip) // 2], t262=(SHORT, [WHITE_IS_ZERO]))  # Cut short.
    planes = FAX_STRIPS["2d"]
    yield ccitt_page(3, planes, t292=(LONG, [1]))
    yield ccitt_page(3, planes[: len(planes) // 2], t292=(LONG, [1]))
    yield ccitt_page(3, planes)  # Read in one dimension.
    yield ccitt_page(3, FAX_STRIPS["fill"], t292=(LONG, [4]))
    yield ccitt_page(3, t292=(LONG, [2]))  # Codes that are not compressed may follow.
    yield ccitt_page(4, t293=(LONG, [2]))
    top, bottom = FAX_STRIPS[2]
    yield ccitt_page(2, [top[: len(top) // 2], bottom], t278=(SHORT, [12]))  # The first cut short.
    yield ccitt_page(4, FAX_STRIPS[4], t278=(SHORT, [12]))
    turned = bytes(int(f"{byte:08b}"[::-1], 2) for byte in range(256))
    yield ccitt_page(4, strip.translate(turned), t266=(SHORT, [2]))  # In fill order 2.


def fax_other_files():
    """Fax codes in tiles, whole and cut short, of samples that are not single bits, and of rows far too wide."""
    tiles = FAX_STRIPS["tiles"]
    sixteen = {"t322": (SHORT, [16]), "t323": (SHORT, [16])}
    yield ccitt_page(4, tiles, **sixteen)
    yield ccitt_page(4, [tiles[0][: len(tiles[0]) // 2], *tiles[1:]], **sixteen)
    yield ccitt_page(4, [tiles[0], tiles[1][: len(tiles[1]) // 2], *tiles[2:]], **sixteen)
    yield ccitt_page(4, t258=(SHORT, [8]))
    yield ccitt_page(2, t258=(SHORT, [8]))
    yield ccitt_page(4, t277=(SHORT, [2]), t258=(SHORT, [1, 1]))
    yield ccitt_page(2, t256=(SHORT, [21771]))  # Rows far wider than the codes.


def retagged(data, old, new, count=None):
    """A file whose entry of tag ``old`` is ``new``, and of ``count`` values if given, as damage leaves it."""
    (start,) = struct.unpack_from("<I", data, 4)
    (entries,) = struct.unpack_from("<H", data, start)
    for at in range(start + 2, start + 2 + 12 * entries, 12):
        if struct.unpack_from("<H", data, at)[0] == old:
            kind, values = struct.unpack_from("<HI", data, at + 2)
            entry = struct.pack("<HHI", new, kind, values if count is None else count)
            return data[:at] + entry + data[at + 8 :]
    raise ValueError(f"No tag {old}")


def tag_count_files():
    """Tags of one value with several, or of a kind that is not a number, where the readings draw apart."""
    plain = rows(3, 8)
    yield tiff([page(3, 8, RGB, entries={PHOTOMETRIC: (SHORT, [GREY, RGB])})])
    yield tiff([page(3, 8, RGB, entries={WIDTH_TAG: (SHORT, [WIDTH, 5])})])
    yield tiff([page(3, 8, RGB, entries={HEIGHT_TAG: (SHORT, [HEIGHT, 4])})])
    yield tiff([page(3, 8, RGB, entries={COMPRESSION: (SHORT, [1, 8])})])
    yield tiff([page(3, 8, RGB, entries={SAMPLES: (SHORT, [3, 1])})])
    yield tiff([page(3, 8, RGB, entries={PLANAR: (SHORT, [2, 1])})])
    yield tiff([page(3, 8, RGB, entries={FILL_ORDER: (SHORT, [2, 1])})])
    yield tiff([page(3, 8, RGB, compression=8, strips=[stored(plain)], entries={PREDICTOR: (SHORT, [2, 1])})])
    thirds = [plain[at : at + 3 * 33] for at in range(0, len(plain), 3 * 33)]
    yield tiff([page(3, 8, RGB, strips=thirds, entries={ROWS_PER_STRIP: (SHORT, [3, 8])})])
    yield tiff([page(3, 8, RGB, entries={BITS: (ASCII, [8, 8, 8])})])
    yield tiff([page(3, 8, RGB, entries={SAMPLES: (ASCII, [3])})])
    yield tiff([page(3, 8, RGB, entries={PHOTOMETRIC: (ASCII, [RGB])})])
    # Modified Huffman where zero is black, beside where zero is white.
    yield ccitt_page(2)
    yield ccitt_page(2, t262=(SHORT, [WHITE_IS_ZERO]))


def tag_files():
    yield ccitt_page(2, t277=(ASCII, [1]))  # Samples of a kind that is not a number.
    yield ccitt_page(2, t258=(ASCII, [1]))  # Bits per sample so.
    planes = tiff([page(2, 8, GREY, strips=rows(2, 8, planes=True), entries={PLANAR: (SHORT, [2])})])
    yield retagged(planes, STRIP_COUNTS, TILE_WIDTH)  # A tile width of two values instead of sizes of strips.
    yield retagged(tiff([page(3, 8, RGB)]), STRIP_COUNTS, TILE_WIDTH)
    yield tiff([page(3, 8, RGB, entries={PHOTOMETRIC: (SHORT, [RGB, GREY])})])  # Two colour spaces.
    yield retagged(tiff([page(3, 8, RGB)]), PHOTOMETRIC, PHOTOMETRIC, count=160)  # Values that lie beyond the file.
    yield retagged(planes, PHOTOMETRIC, PHOTOMETRIC, count=160)
    # Strips without compression whose sizes fall short, where the pixels go on in the file: without rows per
    # strip and with a single size, and with rows per strip and more sizes than strips.
    plain = rows(3, 8)
    fields, strips = page(3, 8, RGB, strips=[plain], entries={STRIP_COUNTS: (LONG, [99])})
    del fields[ROWS_PER_STRIP]
    yield tiff([(fields, strips)])
    thirds = [plain[at : at + 3 * 33] for at in range(0, len(plain), 3 * 33)]
    sizes = {ROWS_PER_STRIP: (SHORT, [3]), STRIP_COUNTS: (LONG, [50, 99, 66, 7])}
    yield tiff([page(3, 8, RGB, strips=thirds, entries=sizes)])
    # A BITMAPCOREHEADER file that ends in its colours, and one whose pixels begin beyond its end.
    yield bmp(8, size=12)[:200]
    core = bmp(1, size=12)
    yield core[:10] + struct.pack("<I", len(core) + 100) + core[14:]


# Rows of Group 4 in 32 pixels; ``THROUGH`` ends its row by a pass alone, after a row of three runs or fewer.
VERTICAL, THROUGH = "1", "0001"
FOUR_FOUR, TEN_SIX = "00110110111", "0010011100101"  # White and black runs, and white to the end.
FIVE_SEVEN = "001110000011"  # Runs of 5 and 7, without an end.


def fax_pass_files():
    """Rows of Group 4 that end in a pass, and what the rows after them refer to."""
    passes = THROUGH * 2  # Past the black run, and to the end.
    for codes in (
        (FOUR_FOUR, TEN_SIX, passes),
        (THROUGH,),
        (FOUR_FOUR, passes),
        (FOUR_FOUR, TEN_SIX, passes, THROUGH * 30),
        (FOUR_FOUR, TEN_SIX, passes, TEN_SIX),
        (FOUR_FOUR, TEN_SIX, FIVE_SEVEN + THROUGH),
        (TEN_SIX, FOUR_FOUR, FIVE_SEVEN + THROUGH),
        (FOUR_FOUR, TEN_SIX, FIVE_SEVEN + THROUGH, FOUR_FOUR),
        (FOUR_FOUR, TEN_SIX, FOUR_FOUR, passes, FOUR_FOUR, passes),
    ):
        bits = "".join(codes) + VERTICAL * 100
        bits += "0" * (-len(bits) % 8)
        yield ccitt_page(4, int(bits, 2).to_bytes(len(bits) // 8))


def cases():
    yield "emfplus-images-unknown-formats", sheet_of(unknown_files())
    yield "emfplus-images-png-damaged", sheet_of(png_files())
    yield "emfplus-images-jpeg-damaged", sheet_of(jpeg_files(), size=JPEG_SIZE, scale=1, columns=4)
    yield "emfplus-images-damaged-others", sheet_of([*tiff_files(), *gif_files(), *bmp_files()])
    yield "emfplus-images-png-damaged-bands", sheet_of(band_files(), size=BAND_SIZE, scale=1, columns=5)
    yield "emfplus-images-damaged-rules", sheet_of(rule_files())
    yield "emfplus-images-damaged-headers", sheet_of(header_files())
    yield "emfplus-images-gif-cut", sheet_of(gif_cut_files())
    yield "emfplus-images-gif-code-sizes", sheet_of(gif_code_size_files())
    yield "emfplus-images-gif-beyond", sheet_of(gif_beyond_files(), size=BEYOND, scale=1)
    yield "emfplus-images-gif-cut-offsets", sheet_of(gif_cut_offset_files())
    yield "emfplus-images-gif-code-size-rules", sheet_of(gif_code_size_rule_files())
    yield "emfplus-images-gif-code-size-byte", sheet_of(gif_code_size_byte_files())
    yield "emfplus-images-damaged-tags", sheet_of(tag_files())
    yield "emfplus-images-tiff-tag-counts", sheet_of(tag_count_files())
    for compression, name in ((2, "mh"), (3, "group3"), (4, "group4")):
        yield (
            f"emfplus-images-tiff-ccitt-damaged-{name}",
            sheet_of(ccitt_files(compression), size=CCITT_SIZE, scale=1, columns=3),
        )
    yield "emfplus-images-tiff-fax-kinds", sheet_of(fax_kind_files(), size=CCITT_SIZE, scale=1, columns=3)
    yield "emfplus-images-tiff-fax-others", sheet_of(fax_other_files(), size=CCITT_SIZE, scale=1, columns=3)
    yield "emfplus-images-tiff-fax-passes", sheet_of(fax_pass_files(), size=CCITT_SIZE, scale=1, columns=3)
