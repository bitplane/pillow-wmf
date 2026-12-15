"""EMF+ sheets of the BMP and PNG files that GDI+ mode refused, for Windows to draw.

A black bar follows each image, to show that the rest of the picture is drawn.
Files are written byte by byte, each of ``WIDTH`` by ``HEIGHT`` pixels:

- BMP bit fields that are empty for some colours, or all three;
- BMP files of the headers, depths and compressions left: bit fields of 1 and 4
  bits, the header of 52 bytes, runs in headers of 52, 56 and 124 bytes, and
  bit fields that the file cuts short;
- 16-bit PNG files of grey or colours with alpha, whose ``tRNS`` chunk is not
  allowed, beside the same files of 8 bits and keys of other sizes;
- PNG files of up to 8 bits whose ``tRNS`` chunk has a size that their colour
  type does not allow, keys out of the range of their bits, and transparencies
  of more entries than the palette or without one.
"""

import struct

from emfplus_damaged_image_fixtures import sheet_of
from emfplus_image_fixtures import chunk, png
from emfplus_refused_bmp_fixtures import BI_BITFIELDS, BI_RLE4, BI_RLE8, bmp, rle8_rows

RGB555, RGB565, RGB888 = (0x7C00, 0x3E0, 0x1F), (0xF800, 0x7E0, 0x1F), (0xFF0000, 0xFF00, 0xFF)
ALPHA = 0xFF000000


def empty_field_files():
    """Bit fields of 16 and 32 bits with one, two or three colours empty, after the header or in it."""
    yield bmp(16, compression=BI_BITFIELDS, masks=(0, 0x3E0, 0x1F))
    yield bmp(16, compression=BI_BITFIELDS, masks=(0x7C00, 0, 0x1F))
    yield bmp(16, compression=BI_BITFIELDS, masks=(0x7C00, 0x3E0, 0))
    yield bmp(16, compression=BI_BITFIELDS, masks=(0, 0, 0x1F))
    yield bmp(32, compression=BI_BITFIELDS, masks=(0, 0xFF00, 0xFF))
    yield bmp(32, compression=BI_BITFIELDS, masks=(0xFF0000, 0xFF00, 0))
    yield bmp(32, compression=BI_BITFIELDS, masks=(0, 0, 0))
    yield bmp(32, compression=BI_BITFIELDS, size=108, header_masks=(0, 0xFF00, 0xFF, ALPHA))
    yield bmp(32, compression=BI_BITFIELDS, size=108, header_masks=(0, 0, 0, ALPHA))
    yield bmp(16, compression=BI_BITFIELDS, size=124, header_masks=(0xF800, 0x7E0, 0))
    yield bmp(16, compression=BI_BITFIELDS, size=56, header_masks=(0, 0x3E0, 0x1F, 0x8000))


def rle4_rows(height=8):
    """A run of two alternating indexes and seven literal ones in each line, from the bottom, and the end."""
    lines = []
    for y in range(height):
        run = bytes((4, (y * 3 % 16) << 4 | (y * 5 + 1) % 16))
        literal = bytes(((y + 2 * x) % 16 << 4 | (y + 2 * x + 1) % 16) for x in range(4))
        lines.append(run + bytes((0, 7)) + literal)
    return b"\0\0".join(lines) + b"\0\1"


def layout_files():
    """Bit fields of indexes, the header of 52 bytes, and runs in headers of other sizes."""
    indexes = (0xE0, 0x1C, 0x03)
    yield bmp(1, compression=BI_BITFIELDS, masks=indexes)  # Masks where the palette begins.
    yield bmp(4, compression=BI_BITFIELDS, masks=indexes)
    yield bmp(4, compression=BI_BITFIELDS, size=108, header_masks=indexes)
    # Headers of 52 bytes, which end with three masks, and pixels right after them.
    yield bmp(24, size=52)
    yield bmp(8, size=52)
    yield bmp(16, size=52, header_masks=RGB565)  # Masks without BI_BITFIELDS.
    yield bmp(16, compression=BI_BITFIELDS, size=52, header_masks=RGB565)
    yield bmp(16, compression=BI_BITFIELDS, size=52, header_masks=(0xF00, 0xF0, 0xF))
    swapped = (0xFF, 0xFF00, 0xFF0000)
    yield bmp(32, compression=BI_BITFIELDS, size=52, header_masks=swapped)
    yield bmp(32, compression=BI_BITFIELDS, size=52, header_masks=swapped, masks=RGB888)  # Three more after it.
    # Runs in headers of other sizes.
    yield bmp(8, compression=BI_RLE8, size=52, pixels=rle8_rows())
    yield bmp(8, compression=BI_RLE8, size=56, pixels=rle8_rows())
    yield bmp(8, compression=BI_RLE8, size=124, pixels=rle8_rows())
    yield bmp(4, compression=BI_RLE4, pixels=rle4_rows())
    yield bmp(4, compression=BI_RLE4, size=52, pixels=rle4_rows())
    yield bmp(4, compression=BI_RLE4, size=56, pixels=rle4_rows())
    yield bmp(4, compression=BI_RLE4, size=124, pixels=rle4_rows())
    # Bit fields that the file cuts short, in the masks and after them.
    whole = bmp(16, compression=BI_BITFIELDS, masks=RGB555)
    yield whole[:64]
    yield whole[:68]


def key_files():
    """Transparent colours in tRNS where PNG does not allow them, and keys of other sizes than a colour's."""
    grey, colour = 65, (51, 36, 255)  # The levels of the opaque pixel (2, 1) of ``png_row``.

    def wide(*levels):
        return struct.pack(f">{len(levels)}H", *(value * 257 ^ value * 11 % 256 for value in levels))

    def keyed(kind, depth, key):
        return png(kind, depth, before=[(b"tRNS", key)])

    yield png(4, 16)
    yield keyed(4, 16, wide(grey))
    yield keyed(4, 16, wide(grey, grey, grey))
    yield png(6, 16)
    yield keyed(6, 16, wide(*colour))
    yield keyed(6, 16, wide(*colour, 255))
    yield keyed(6, 16, wide(grey))
    yield keyed(4, 8, struct.pack(">H", grey))
    yield keyed(6, 8, struct.pack(">3H", *colour))
    yield keyed(0, 16, wide(grey, grey, grey))
    yield keyed(0, 16, wide(grey)[:1])
    yield keyed(2, 16, b"")


IHDR_END = 33  # Of the signature and the header chunk.


def key_sizes():
    """8-bit greys and colours with transparent colours of every size, and keys beyond 8 bits."""
    grey, colour = 36, (51, 36, 255)  # The levels of the pixel (1, 1) of grey, and (2, 1) of colour.
    for kind, key in ((0, struct.pack(">H", grey)), (2, struct.pack(">3H", *colour))):
        longer = key * 4
        for size in (0, 1, 2, 5, 6, 7, 8):
            yield png(kind, 8, before=[(b"tRNS", longer[:size])])
        yield png(kind, 8, before=[(b"tRNS", bytes(byte | 1 - at % 2 for at, byte in enumerate(key)))])  # High bytes 1.


def low_grey_keys():
    """Greys of 1, 2 and 4 bits with their own key, one out of range, and keys of one and three bytes."""
    for depth in (1, 2, 4):
        key = 1 << depth - 1  # The levels of ``png_row`` take every value of the bits.
        for data in (struct.pack(">H", key), struct.pack(">H", key | 1 << depth), bytes((key,)), bytes((0, key, 0))):
            yield png(0, depth, before=[(b"tRNS", data)])


def palette_keys():
    """Transparencies of as many entries as the palette, more, none, and before or without the palette."""
    alphas = bytes((0, 255, 128, 37, 200) * 52)  # Enough for the 256 colours of 8 bits, and one more.
    yield png(3, 2, before=[(b"tRNS", alphas[:4])])
    yield png(3, 2, before=[(b"tRNS", alphas[:5])])
    yield png(3, 1, before=[(b"tRNS", alphas[:3])])
    yield png(3, 8, before=[(b"tRNS", alphas[:257])])
    yield png(3, 2, before=[(b"tRNS", b"")])
    data, transparent = png(3, 2), chunk(b"tRNS", alphas[:4])
    palette = IHDR_END + 12 + 3 * 4  # The palette of 4 colours after the header.
    yield data[:IHDR_END] + transparent + data[IHDR_END:]  # Before the palette.
    yield data[:IHDR_END] + transparent + data[palette:]  # Without the palette.


def cases():
    yield "emfplus-images-bmp-empty-fields", sheet_of(empty_field_files())
    yield "emfplus-images-bmp-layouts", sheet_of(layout_files())
    yield "emfplus-images-png-16-keys", sheet_of(key_files())
    yield "emfplus-images-png-8-keys", sheet_of([*key_sizes(), *low_grey_keys(), *palette_keys()])
