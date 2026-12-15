"""EMF+ sheets of the icons that GDI+ mode refused, for Windows to draw.

Each icon is drawn at twice its size with nearest-neighbour sampling over the
stripes of ``Sheet``, which show what is transparent, and a small black square
after it shows that the rest of the picture is drawn. Pictures are PNG files,
or DIBs of ``sample`` or of the indexes of ``png_row`` whose AND mask leaves
out the pixels of ``EVERY_FIFTH``; all of 11x8 pixels unless they say otherwise.
"""

import struct

from emfplus_image_fixtures import HEIGHT, WIDTH, Sheet, icon_dib
from emfplus_image_fixtures import png as plain_png
from emfplus_lossy_images import FILES as LOSSY_FILES
from emfplus_refused_bmp_fixtures import (
    BI_ALPHABITFIELDS,
    BI_BITFIELDS,
    BI_JPEG,
    BI_PNG,
    BI_RLE4,
    BI_RLE8,
    bmp,
    rle8_rows,
    rows_of,
)

from pillow_wmf.emfplus.constants import InterpolationMode as Mode
from pillow_wmf.emfplus.drawing import FillRects
from pillow_wmf.emfplus.images import Bitmap


def EVERY_FIFTH(x, y):
    return (x + y) % 5 == 0


def COLUMNS(x, y):
    return x % 3 == 1


def icon(entries):
    """An ICO file of ``(width, height, data)`` or ``(width, height, data, bits)`` entries."""
    head = struct.pack("<HHH", 0, 1, len(entries))
    offset, table, body = 6 + 16 * len(entries), b"", b""
    for width, height, data, *declared in entries:
        bits = declared[0] if declared else 32 if data.startswith(b"\x89PNG") else struct.unpack_from("<H", data, 14)[0]
        table += struct.pack("<BBBBHHII", width % 256, height % 256, 0, 0, 1, bits, len(data), offset + len(body))
        body += data
    return head + table + body


def and_mask(mask=EVERY_FIFTH, width=WIDTH, height=HEIGHT):
    """The rows of an AND mask from the bottom, each padded to four bytes."""
    rows = b""
    for y in reversed(range(height)):
        value = 0
        for x in range(width):
            value = value << 1 | mask(x, y)
        data = (value << -width % 8).to_bytes((width + 7) // 8, "big")
        rows += data.ljust(-(-len(data) // 4) * 4, b"\0")
    return rows


def dib(bits, *, mask=EVERY_FIFTH, cut=0, **options):
    """A DIB of ``bmp`` for an icon: its height counts the AND mask, which follows the pixels."""
    data = bytearray(bmp(bits, **options)[14:])
    if data[:4] == struct.pack("<I", 12):
        data[6:8] = struct.pack("<H", 2 * HEIGHT)
    else:
        data[8:12] = struct.pack("<i", 2 * HEIGHT)
    data = bytes(data) + and_mask(mask)
    return data[:-cut] if cut else data


def without_alpha(mask=EVERY_FIFTH):
    """A 32-bit DIB of ``sample`` whose alpha is 0 everywhere."""
    data = bytearray(icon_dib(WIDTH, HEIGHT, 32, mask=mask))
    data[40 + 3 : 40 + 4 * WIDTH * HEIGHT : 4] = bytes(WIDTH * HEIGHT)
    return bytes(data)


def entry(data, bits=None, width=WIDTH, height=HEIGHT):
    return (width, height, data) if bits is None else (width, height, data, bits)


def largest_files():
    """Several pictures of the largest size."""
    yield icon([entry(icon_dib(WIDTH, HEIGHT, 8)), entry(icon_dib(WIDTH, HEIGHT, 24))])
    yield icon([entry(icon_dib(WIDTH, HEIGHT, 24)), entry(icon_dib(WIDTH, HEIGHT, 8))])
    yield icon([entry(icon_dib(WIDTH, HEIGHT, 24)), entry(icon_dib(WIDTH, HEIGHT, 24, mask=COLUMNS))])
    # The directory gives each picture the depth of the other.
    yield icon([entry(icon_dib(WIDTH, HEIGHT, 24), 8), entry(icon_dib(WIDTH, HEIGHT, 8), 24)])
    yield icon([entry(icon_dib(WIDTH, HEIGHT, 32)), entry(icon_dib(WIDTH, HEIGHT, 24))])
    yield icon([entry(icon_dib(WIDTH, HEIGHT, 4)), entry(icon_dib(WIDTH, HEIGHT, 1))])
    yield icon([entry(icon_dib(4, 4, 32), width=4, height=4), *(entry(icon_dib(WIDTH, HEIGHT, b)) for b in (24, 8))])


def png_files():
    """Pictures in PNG files."""
    yield icon([entry(plain_png(6, 8))])
    yield icon([entry(plain_png(3, 4))])
    yield icon([entry(plain_png(0, 16))])
    yield icon([entry(icon_dib(4, 4, 8), width=4, height=4), entry(plain_png(6, 8))])
    yield icon([entry(icon_dib(WIDTH, HEIGHT, 24)), entry(plain_png(6, 8))])


def depth_files():
    """Depths, compressions and headers of DIBs."""
    yield icon([entry(dib(16))])
    yield icon([entry(dib(16, compression=BI_BITFIELDS, masks=(0xF800, 0x07E0, 0x001F)))])
    yield icon([entry(dib(32, compression=BI_BITFIELDS, masks=(0xFF0000, 0xFF00, 0xFF)))])
    yield icon([entry(dib(8, compression=BI_RLE8, pixels=rle8_rows()))])
    yield icon([entry(dib(4, compression=BI_RLE4, pixels=b"\0\0".join([b"\x0b\x12"] * HEIGHT) + b"\0\1"))])
    yield icon([entry(dib(2))])
    yield icon([entry(dib(8, size=12))])
    yield icon([entry(dib(32, size=108))])
    yield icon([entry(dib(24, size=124))])


def truncated_files():
    """Icons that end early. EMF+ pads files to four bytes."""
    yield icon([entry(dib(24, cut=4 * HEIGHT))])  # Without an AND mask.
    yield icon([entry(dib(24, cut=4 * HEIGHT // 2))])  # Half of it.
    yield icon([entry(dib(8, cut=4 * HEIGHT + 40))])  # In the pixels.
    yield icon([entry(dib(32, cut=4 * HEIGHT + 100))])
    yield icon([entry(dib(8, cut=4 * HEIGHT + 40))])  # Again, to see whether it depends on memory.
    many = bytearray(icon([entry(icon_dib(WIDTH, HEIGHT, 24))]))
    many[4:6] = struct.pack("<H", 200)
    yield bytes(many)  # A directory that goes beyond the file.
    yield icon([])
    beyond = bytearray(icon([entry(icon_dib(WIDTH, HEIGHT, 24))]))
    beyond[18:22] = struct.pack("<I", 4000)
    yield bytes(beyond)  # A picture beyond the end.


def alpha_files():
    """32-bit pictures whose alpha is 0 everywhere."""
    yield icon([entry(without_alpha())])
    yield icon([entry(without_alpha(lambda x, y: 0))])
    yield icon([entry(without_alpha(lambda x, y: 1))])


def choice_files():
    """Pictures of other sizes, drawn in their first 11x7 pixels."""
    yield icon([entry(icon_dib(WIDTH, HEIGHT, 24)), entry(icon_dib(WIDTH, 7, 8), height=7)])
    yield icon([entry(icon_dib(WIDTH, 7, 8), height=7), entry(icon_dib(WIDTH, HEIGHT, 24))])
    # The directory gives the smaller picture a larger size.
    yield icon([entry(icon_dib(WIDTH, 7, 8), height=9), entry(icon_dib(WIDTH, HEIGHT, 24))])
    yield icon([entry(icon_dib(WIDTH, HEIGHT, 24)), entry(icon_dib(WIDTH, 7, 8), height=9)])
    sizes = ((32, 24), (48, 8), (16, 4))
    yield icon([entry(icon_dib(size, size, bits), width=size, height=size) for size, bits in sizes])
    yield icon([entry(plain_png(6, 8)), entry(icon_dib(WIDTH, HEIGHT, 24))])


def png_kind_files():
    """PNG pictures of other kinds."""
    yield icon([entry(plain_png(2, 8))])
    yield icon([entry(plain_png(6, 16))])
    yield icon([entry(plain_png(3, 8))])
    yield icon([entry(plain_png(0, 8))])
    yield icon([entry(plain_png(4, 8))])
    yield icon([entry(plain_png(6, 8, interlaced=True))])
    yield icon([entry(plain_png(6, 8), 8)])  # The directory says 8 bits.
    yield icon([entry(plain_png(6, 8), width=16, height=16)])


def sized(data, change):
    """An icon whose only directory entry gives ``change`` more bytes than its picture has."""
    data = bytearray(data)
    data[14:18] = struct.pack("<I", struct.unpack_from("<I", data, 14)[0] + change)
    return bytes(data)


def end_files():
    """Where the AND mask is, and other headers and masks."""
    yield icon([entry(dib(24, cut=4 * HEIGHT + 4))])  # Without the mask and the last 4 bytes of pixels.
    yield icon([entry(dib(24) + b"\xff" * 8)])  # 8 bytes after the mask.
    yield sized(icon([entry(dib(24))]), -8)  # The directory leaves out 8 bytes of the mask.
    yield icon([entry(dib(8, cut=4 * HEIGHT + 4))])
    yield icon([entry(dib(8, compression=BI_RLE8, pixels=rle8_rows(), cut=4 * HEIGHT))])
    yield sized(icon([entry(dib(24))]), 64)  # The directory gives the picture more bytes than the file has.
    yield icon([entry(dib(24, size=56))])
    with_alpha = b"".join(rows_of(32)[::-1])
    yield icon([entry(dib(32, compression=BI_BITFIELDS, masks=(0xFF0000, 0xFF00, 0xFF), pixels=with_alpha))])


def compression_files():
    """Compressions at other depths, and compressions that the sheets above do not have."""
    yield icon([entry(dib(4, compression=BI_RLE8, pixels=rle8_rows()))])
    yield icon([entry(dib(8, compression=BI_RLE4, pixels=b"\0\0".join([b"\x0b\x12"] * HEIGHT) + b"\0\1"))])
    yield icon([entry(dib(8, compression=BI_BITFIELDS, masks=(0xE0, 0x1C, 0x03)))])
    yield icon([entry(dib(24, compression=BI_BITFIELDS, masks=(0xFF0000, 0xFF00, 0xFF)))])
    yield icon([entry(dib(4, compression=BI_BITFIELDS, masks=(0xE0, 0x1C, 0x03)))])
    yield icon([entry(dib(24, compression=BI_JPEG, pixels=LOSSY_FILES["jpeg-444"]))])
    yield icon([entry(dib(32, compression=BI_PNG, pixels=plain_png(6, 8)))])
    yield icon([entry(dib(32, compression=BI_ALPHABITFIELDS, masks=(0xFF0000, 0xFF00, 0xFF, 0xFF000000)))])
    yield icon([entry(dib(24, compression=7))])


def bit_field_files():
    """Bit fields of other sizes and places."""
    yield icon([entry(dib(16, compression=BI_BITFIELDS, masks=(0x1F, 0x7E0, 0xF800)))])  # Red and blue swapped.
    yield icon([entry(dib(16, compression=BI_BITFIELDS, masks=(0xF00, 0xF0, 0xF)))])
    yield icon([entry(dib(32, compression=BI_BITFIELDS, masks=(0xFF, 0xFF00, 0xFF0000)))])
    swapped = (0xFF, 0xFF00, 0xFF0000, 0xFF000000)
    with_alpha = b"".join(rows_of(32, swapped)[::-1])
    yield icon([entry(dib(32, compression=BI_BITFIELDS, masks=swapped[:3], pixels=with_alpha))])
    yield icon([entry(dib(32, compression=BI_BITFIELDS, masks=(0x3FF00000, 0xFFC00, 0x3FF)))])


def width_files():
    """DIBs of another width than the directory gives, drawn in their first 8x8 pixels."""
    wide = bytearray(dib(8))
    wide[4:8] = struct.pack("<i", 8)
    yield icon([entry(bytes(wide))])  # Rows of 11 pixels, whose header says 8.
    narrow = bytearray(icon_dib(8, HEIGHT, 8))
    narrow[4:8] = struct.pack("<i", WIDTH)
    yield icon([entry(bytes(narrow), width=8)])  # Rows of 8 pixels, whose header says 11.


def short_run_files():
    """Runs of fewer bytes than the AND mask."""
    yield icon([entry(dib(8, compression=BI_RLE8, pixels=b"\0\1", cut=4 * HEIGHT - 4))])


def tall_files():
    """Pictures of 8 rows whose directory gives fewer, each drawn in as many rows as its directory gives."""
    for bits, rows in ((24, 6), (8, 4), (32, 5)):
        yield icon([entry(dib(bits), height=rows)]), WIDTH, rows


def empty_field_files():
    """Bit fields of which one colour, or all, are empty."""
    for masks in ((0, 0x7E0, 0x1F), (0xF800, 0, 0x1F), (0, 0, 0)):
        yield icon([entry(dib(16, compression=BI_BITFIELDS, masks=masks))])
    for masks in ((0, 0xFF00, 0xFF), (0, 0, 0)):
        yield icon([entry(dib(32, compression=BI_BITFIELDS, masks=masks))])
    with_alpha = b"".join(rows_of(32)[::-1])
    yield icon([entry(dib(32, compression=BI_BITFIELDS, masks=(0, 0xFF00, 0xFF), pixels=with_alpha))])


def sheet_of_icons(files):
    """Files, or ``(file, width, height)`` drawn in that many pixels; by default ``WIDTH`` by ``HEIGHT``."""
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    for index, data in enumerate(files):
        data, width, height = data if isinstance(data, tuple) else (data, WIDTH, HEIGHT)
        x, y = index % 5 * 25 + 1, index // 5 * 18 + 1
        sheet.image(sheet.define(Bitmap.from_file(data)), (0, 0, width, height), (x, y, 2 * width, 2 * height))
        sheet.writer.add(FillRects(0xFF000000, ((x + 22.0, y, 2.0, 2.0),), color_brush=True))
    return sheet.finished()


def cases():
    yield (
        "emfplus-images-icons",
        sheet_of_icons((*largest_files(), *png_files(), *depth_files(), *truncated_files(), *alpha_files())),
    )
    choices = ((data, WIDTH, 7) for data in choice_files())
    yield "emfplus-images-icon-pictures", sheet_of_icons((*choices, *png_kind_files(), *end_files()))
    widths = ((data, 8, 8) for data in width_files())
    yield (
        "emfplus-images-icon-compressions",
        sheet_of_icons((*compression_files(), *bit_field_files(), *widths, *short_run_files())),
    )
    yield "emfplus-images-icon-fields", sheet_of_icons((*tall_files(), *empty_field_files()))
