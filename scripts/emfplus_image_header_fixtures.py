"""An EMF+ sheet of image files that end in their headers, or whose headers say what readers may not expect.

It begins with a plain file of greys, as a sign that the others were tried.
"""

import struct

from emfplus_image_fixtures import HEIGHT, WIDTH, bmp, chunk, png
from emfplus_refused_tiff_fixtures import GREY, page, tiff
from emfplus_tiff_tag_fixtures import cells, sheet_of


def bmp_files():
    data = bmp(8)
    yield data
    for size in (13, 14, 17, 18, 20, 30, 40, 53, 54, 60):
        yield data[:size]
    core = (
        b"BM" + struct.pack("<IHHI", 50, 0, 0, 26) + struct.pack("<IHHHH", 12, 2, 2, 1, 24) + bytes(range(0, 160, 10))
    )
    yield core
    for size in (18, 20, 25, 26):
        yield core[:size]


def icon_files():
    dib = struct.pack("<IiiHHIIiiII", 40, WIDTH, 2 * HEIGHT, 1, 32, 0, 0, 0, 0, 0, 0)
    dib += bytes(range(256)) + bytes(128)
    for size in (len(dib), 0, 3, 4, 12, 20, 39, 40):
        entry = struct.pack("<BBBBHHII", WIDTH, HEIGHT, 0, 0, 1, 32, size, 22)
        yield b"\0\0\1\0\1\0" + entry + dib[:size]


def gif_files():
    colors = bytes(level for index in range(256) for level in (index * 37 % 256, index, 255 - index))
    codes = [256, *(index * 29 % 256 for index in range(WIDTH * HEIGHT)), 257]
    pixels = sum(code << 9 * index for index, code in enumerate(codes)).to_bytes(-(-9 * len(codes) // 8), "little")
    screen = b"GIF89a" + struct.pack("<HHBBB", WIDTH, HEIGHT, 0xF7, 0, 0) + colors
    frame = b"\x2c" + struct.pack("<HHHHB", 0, 0, WIDTH, HEIGHT, 0) + b"\x08" + bytes((len(pixels),)) + pixels + b"\0"
    yield screen + frame + b";"
    for size in (0, 1, 5, 9, 10, 11, 12):
        yield screen + frame[:size]
    yield screen[:13]
    yield screen + b";"
    yield screen[:12]
    yield screen[:6]


def png_files():
    data = png(2, 8)
    signature, header, rest = data[:8], data[16:29], data[33:]
    yield data
    yield signature
    yield signature + rest
    yield signature + chunk(b"IHDR", header[:-1]) + rest
    yield signature + chunk(b"IHDR", b"") + rest
    yield signature + chunk(b"IHDR", header + b"\0") + rest
    yield signature + chunk(b"tEXt", b"a\0b") + data[8:]
    yield data[:20]
    # Bits, colour type, compression, filter and interlacing.
    for last in (
        (3, 0, 0, 0, 0),
        (4, 2, 0, 0, 0),
        (8, 1, 0, 0, 0),
        (8, 2, 1, 0, 0),
        (8, 2, 0, 1, 0),
        (8, 2, 0, 64, 0),
        (8, 2, 0, 0, 2),
    ):
        yield signature + chunk(b"IHDR", header[:8] + bytes(last)) + rest
    yield signature + chunk(b"IHDR", bytes(4) + header[4:]) + rest


def cases():
    files = [tiff([page(1, 8, GREY)]), *bmp_files(), *icon_files(), *gif_files(), *png_files()]
    yield "emfplus-images-headers", sheet_of(cells(files))
