"""EMF+ sheets of the BMP files and bitmaps of GDI records that GDI+ mode once refused, for Windows to draw.

Files are written byte by byte. Each shows ``sample`` of emfplus_image_fixtures.py,
or the indexes of ``png_row``, in ``WIDTH`` by ``HEIGHT`` pixels.
"""

import struct

from emfplus_fixtures import picture
from emfplus_gdi_fixtures import BOUNDS, GREEN, SRCCOPY, fill
from emfplus_image_fixtures import COLORS, HEIGHT, WIDTH, Bitmap, Mode, Sheet, png_row, sample
from emfplus_image_fixtures import png as plain_png
from emfplus_refused_image_fixtures import sheet_of

from pillow_wmf.emf import bitmaps
from pillow_wmf.emfplus import Writer
from pillow_wmf.emfplus import fixed as state

BI_RGB, BI_RLE8, BI_RLE4, BI_BITFIELDS, BI_JPEG, BI_PNG, BI_ALPHABITFIELDS = 0, 1, 2, 3, 4, 5, 6


def packed(value, mask):
    """An 8-bit ``value`` scaled to the bits of ``mask``."""
    if not mask:
        return 0
    shift = (mask & -mask).bit_length() - 1
    top = mask >> shift
    return value * top // 255 << shift & mask


def rows_of(bits, masks=None, *, width=WIDTH):
    """Rows from the top, each padded to four bytes."""
    rows = []
    for y in range(HEIGHT):
        if bits <= 8:
            row = png_row(3, bits, y, range(width))
        else:
            values = []
            for x in range(width):
                blue, green, red, alpha = sample(x, y, WIDTH, HEIGHT)
                if masks:
                    channels = (red, green, blue, alpha)
                    value = sum(packed(level, mask) for level, mask in zip(channels, masks, strict=False))
                elif bits == 16:
                    value = red >> 3 << 10 | green >> 3 << 5 | blue >> 3
                else:
                    value = alpha << 24 | red << 16 | green << 8 | blue
                values.append(value)
            row = b"".join((value & (1 << bits) - 1).to_bytes(bits // 8, "little") for value in values)
        rows.append(row.ljust(-(-len(row) // 4) * 4, b"\0"))
    return rows


def bmp(
    bits,
    *,
    compression=BI_RGB,
    size=40,
    masks=None,
    pixels=None,
    height=HEIGHT,
    colors=None,
    cut=0,
    header_masks=None,
):
    """A BMP file. ``masks`` follow the header, ``header_masks`` lie in a longer one; ``pixels`` replace the rows."""
    if pixels is None:
        rows = rows_of(bits, masks or header_masks)
        pixels = b"".join(rows if height < 0 else rows[::-1])
    count = (1 << bits if bits <= 8 else 0) if colors is None else colors
    if size == 12:
        info = struct.pack("<IHHHH", 12, WIDTH, height, 1, bits)
        table = b"".join(bytes((b, g, r)) for r, g, b in COLORS[:count])
    else:
        info = struct.pack("<IiiHHIIiiII", size, WIDTH, height, 1, bits, compression, len(pixels), 3780, 3780, count, 0)
        if header_masks:
            info += struct.pack(f"<{len(header_masks)}I", *header_masks)
        info = info.ljust(size, b"\0")
        if size >= 108:
            info = info[:56] + b"BGRs" + info[60:]  # LCS_sRGB.
        table = b"".join(bytes((b, g, r, 0)) for r, g, b in COLORS[:count])
    extra = struct.pack(f"<{len(masks)}I", *masks) if masks else b""
    offset = 14 + len(info) + len(extra) + len(table)
    data = b"BM" + struct.pack("<IHHI", offset + len(pixels), 0, 0, offset) + info + extra + table + pixels
    return data[:-cut] if cut else data


def header_files():
    """Headers, depths and compressions that ``load_image`` does not know."""
    yield bmp(24, size=12)  # BITMAPCOREHEADER.
    yield bmp(8, size=12)
    yield bmp(4, size=12)
    yield bmp(1, size=12)
    yield bmp(8, size=64)  # OS/2 2.x, uncompressed.
    yield bmp(1, size=64, compression=3, pixels=b"".join(rows_of(1)[::-1]))  # Huffman in OS/2, masks in Windows.
    yield bmp(2)
    yield bmp(64)
    yield bmp(8, size=108, compression=BI_RLE8, pixels=rle8_rows())
    yield bmp(8, compression=BI_RLE4, pixels=rle8_rows())  # Run-length encoded 4-bit indexes in an 8-bit file.
    yield bmp(4, compression=BI_RLE8, pixels=rle8_rows())
    yield bmp(0, compression=BI_PNG, pixels=plain_png(2, 8), colors=0)
    yield bmp(24, compression=BI_PNG, pixels=plain_png(2, 8))
    yield bmp(8, compression=BI_BITFIELDS, masks=(0xE0, 0x1C, 0x03))


def mask_files():
    """Bit fields of other channels, sizes and headers."""
    yield bmp(32, compression=BI_BITFIELDS, size=108, header_masks=(0xFF0000, 0xFF00, 0xFF, 0xFF000000))
    yield bmp(32, compression=BI_BITFIELDS, size=124, header_masks=(0xFF0000, 0xFF00, 0xFF, 0xFF000000))
    yield bmp(32, compression=BI_BITFIELDS, size=124, header_masks=(0xFF0000, 0xFF00, 0xFF, 0))
    yield bmp(16, compression=BI_BITFIELDS, size=124, header_masks=(0xF800, 0x07E0, 0x001F))
    yield bmp(32, compression=BI_BITFIELDS, size=56, header_masks=(0xFF0000, 0xFF00, 0xFF, 0xFF000000))
    yield bmp(32, compression=BI_ALPHABITFIELDS, masks=(0xFF0000, 0xFF00, 0xFF, 0xFF000000))
    yield bmp(32, compression=BI_BITFIELDS, masks=(0xFF, 0xFF00, 0xFF0000))  # Red and blue swapped.
    yield bmp(32, compression=BI_BITFIELDS, masks=(0x3FF00000, 0xFFC00, 0x3FF))  # 10 bits each.
    yield bmp(16, compression=BI_BITFIELDS, masks=(0xF00, 0xF0, 0xF))
    yield bmp(16, compression=BI_BITFIELDS, masks=(0xFC00, 0x3E0, 0x1F))
    yield bmp(16, compression=BI_BITFIELDS, masks=(0x7C00, 0x3E0, 0x1F, 0x8000), size=56)
    yield bmp(16, compression=BI_BITFIELDS, masks=(0xFFFF, 0xFFFF, 0xFFFF))
    yield bmp(16, compression=BI_BITFIELDS, masks=(0, 0, 0))
    yield bmp(24, compression=BI_BITFIELDS, masks=(0xFF0000, 0xFF00, 0xFF))


def rle8_rows(height=HEIGHT, *, top_down=False):
    """A run and literal pixels in each line, from the bottom, and the end of the bitmap."""
    lines = []
    for y in range(height):
        literal = bytes((y * 7 + x * 31) % 256 for x in range(7))
        lines.append(bytes((4, y * 20 % 256)) + bytes((0, 7)) + literal + b"\0")
    if top_down:
        lines.reverse()
    return b"\0\0".join(lines) + b"\0\1"


def rle(pixels, bits=8, *, height=HEIGHT):
    return bmp(bits, compression=BI_RLE8 if bits == 8 else BI_RLE4, pixels=pixels, height=height)


def truncated_files():
    yield bmp(24, cut=40)  # In the middle of a row.
    yield bmp(24, cut=3 * 36)  # At the end of a row.
    yield bmp(24, height=-HEIGHT, cut=40)  # From top to bottom.
    yield bmp(8, cut=30)
    yield bmp(1, cut=10)
    yield bmp(32, cut=100)
    yield bmp(16, compression=BI_BITFIELDS, masks=(0xF800, 0x07E0, 0x001F), cut=50)
    yield bmp(8, cut=8 * 12 + 700)  # In the palette.
    # Files are padded to four bytes in EMF+, so these end there.
    yield rle(rle8_rows()[:-30])  # Runs that end early, in a complete pair.
    empty = bytearray(bmp(8, compression=BI_RLE8, pixels=b""))
    yield bytes(empty)  # No pixels: the offset is the end of the file.
    empty[10:14] = struct.pack("<I", len(empty) + 40)
    yield bytes(empty)  # The offset lies beyond it.
    yield rle(rle8_rows()[:-2] + b"\1\5\0\2")  # Ends in a step.
    yield rle(rle8_rows(HEIGHT - 1)[:-2] + b"\0\0\0\x0a\1\2")  # In literal pixels at the start of the last row.
    yield rle(b"\0\x0b\x12\x34\x56", 4)


# Bitmaps of GDI records that GDI+ scales by itself.
def run_dib(bits, width=10, height=12, *, depth=8):
    """Stripes of four colours, as (info, bits); ``bits`` are the runs."""
    table = bytes((40, 40, 200, 0, 60, 160, 40, 0, 220, 60, 60, 0, 250, 250, 210, 0))
    compression = BI_RLE8 if depth == 8 else BI_RLE4
    info = struct.pack("<IiiHHIIiiII", 40, width, height, 1, depth, compression, len(bits), 0, 0, 4, 0)
    return info + table, bits


def stripes(width=10, height=12, *, top_down=False):
    lines = [bytes((width // 2, y % 4, width - width // 2, (y + 1) % 4)) for y in range(height)]
    if top_down:
        lines.reverse()
    return b"\0\0".join(lines) + b"\0\1"


def dib_bits(x, y, width, height, source, src, *, beyond=b"\0"):
    """StretchDIBits whose record has room for the bits up to four bytes, which their size leaves out."""
    info, bits = source
    offsets = (80, len(info), 80 + len(info), len(bits))
    payload = (info + bits).ljust(-(-len(info + bits) // 4) * 4, beyond)
    return bitmaps.StretchDIBits(*BOUNDS, x, y, *src, *offsets, 0, SRCCOPY, width, height, payload)


def gdi_runs():
    """Run-length encoded bitmaps of StretchDIBits after GetDC, larger than their source rectangle."""
    whole = stripes()
    dibs = [
        run_dib(whole),  # Complete, which GDI+ reads.
        run_dib(stripes(top_down=True), height=-12),
        run_dib(whole.replace(b"\0\0", b"\0\2\2\1", 1)),  # A step.
        run_dib(bytes((3, 1)) + whole[4:]),  # The first row ends early.
        run_dib(bytes((5, 2, 8, 3)) + whole[4:]),  # The first row is too long.
        run_dib(whole[: len(whole) // 2] + b"\0\1"),  # The bitmap ends early.
        run_dib(whole[:-2]),  # No end.
        run_dib(whole[: len(whole) // 2]),
        run_dib(b""),
        run_dib(bytes((0, 3, 1, 2, 3, 0)) + whole[6:]),  # Literal pixels, with one too few.
        run_dib(bytes((0, 12)) + bytes(range(12)) + whole[4:]),  # Literal pixels beyond the row.
        run_dib(whole.replace(b"\0\0", b"\0\0\0\0", 1)),  # An empty row.
    ]
    writer = Writer()
    writer.add(fill(GREEN, (0, 0, 128, 128)), state.SetInterpolationMode(mode=5))
    records = []
    for index, dib in enumerate(dibs):
        x, y = index % 4 * 32 + 2, index // 4 * 40 + 2
        records.append(dib_bits(x, y, 28, 36, dib, (0, 0, 10, 12)))
    writer.get_dc(*records)
    return picture(writer)


def cut_literal_files():
    """Runs that end in literal pixels: without the byte that pads them, or without some of the pixels."""

    def ending(count, literal, bits=8, *, after=b"", size=None):
        """The last row as ``literal``; ``size`` is what the header says of all rows, ``after`` lies beyond them."""
        pixels = rle8_rows(HEIGHT - 1)[:-2] + b"\0\0" if bits == 8 else b"\x0b\x12\0\0" * (HEIGHT - 1)
        pixels += bytes((0, count)) + bytes.fromhex(literal)
        data = bytearray(rle(pixels + after, bits))
        data[34:38] = struct.pack("<I", len(pixels) if size is None else size)
        # Data is padded to four bytes in EMF+: a gap before the rows puts their end there.
        offset, gap = struct.unpack_from("<I", data, 10)[0], -len(data) % 4
        data[10:14] = struct.pack("<I", offset + gap)
        return bytes(data[:offset] + bytes(gap) + data[offset:])

    yield ending(7, "20 60 a0 e0 24 64 a4")
    yield ending(7, "20 60 a0 e0 24 64")
    yield ending(8, "20 60 a0 e0 24 64 a4")
    yield ending(9, "20 60 a0 e0 24 64 a4", after=b"\x33\x44\x55\0\1")  # Cut by the size in the header only.
    yield ending(9, "20 60 a0 e0 24 64 a4", after=b"\x33\x44\x55\0\1", size=0)
    yield ending(10, "34 56 79 ab c1", 4)
    yield ending(10, "34 56 79 ab", 4)
    yield ending(9, "34 56 79 ab c0", 4)
    yield ending(3, "34", 4)
    yield ending(5, "34 56", 4, after=b"\x79\0\0\1")


def sized_files():
    """Two rows of runs, of which the header's size leaves some out, or counts more than there are."""
    pixels = bytes((WIDTH, 0x12, 0, 0, 5, 0x35, 5, 0x79))
    for size in (6, 5, 200, 1, 0xFFFFFFFF):
        data = bytearray(rle(pixels, height=2))
        data[34:38] = struct.pack("<I", size)
        yield bytes(data)


def cut_literal_dibs():
    """The same in bitmaps of GDI records, as (DIB, source height, size in the picture)."""
    start = stripes()[:30]
    small = b"\x0a\x12\0\0" * 5
    enlarged = 18, 20
    ends = (
        "0005 0102030102 00",
        "0005 0102030102",
        "0005 01020301",
        "0006 0102030102",
        "0006 01",
        "0006",
        "000a 0102030102030102",
        "05",
        "0002 0203 02",
        "0002 02",
        "0002",
    )
    for end in ends:
        yield run_dib(start + bytes.fromhex(end)), 12, enlarged
    yield run_dib(start + bytes.fromhex("0006 01020301"), height=-12), 12, enlarged
    yield run_dib(start + bytes.fromhex("0006 01020301")), 12, (10, 12)
    yield run_dib(start + bytes.fromhex("0006 01020301")), 9, enlarged
    for end in ("0005 123120", "0005 1231", "0006 1231", "0009 12312312"):
        yield run_dib(small + bytes.fromhex(end), depth=4), 12, enlarged


def cut_literals():
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    for index, data in enumerate(cut_literal_files()):
        x, y = index % 5 * 25 + 1, index // 5 * 18 + 1
        sheet.image(sheet.define(Bitmap.from_file(data)), (0, 0, WIDTH, HEIGHT), (x, y, 2 * WIDTH, 2 * HEIGHT))
    for index, data in enumerate(sized_files()):
        sheet.image(sheet.define(Bitmap.from_file(data)), (0, 0, WIDTH, 2), (index * 25 + 1, 37, 2 * WIDTH, 4))
    records = []
    for index, (dib, rows, (width, height)) in enumerate(cut_literal_dibs()):
        x, y = index % 6 * 21 + 2, index // 6 * 28 + 42
        records.append(dib_bits(x, y, width, height, dib, (0, 0, 10, rows), beyond=b"\3"))
    sheet.writer.get_dc(*records)
    return sheet.finished()


def cases():
    yield "emfplus-images-bmp-headers", sheet_of(header_files())
    yield "emfplus-images-bmp-masks", sheet_of(mask_files())
    yield "emfplus-images-bmp-truncated", sheet_of(truncated_files())
    yield "emfplus-images-bmp-gdi-runs", gdi_runs()
    yield "emfplus-images-bmp-cut-literals", cut_literals()
