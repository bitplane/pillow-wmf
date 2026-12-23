"""EMF+ sheets of the image files that ``load_image`` once refused, to learn what Windows draws for them.

Each sheet draws its files at twice their size with nearest-neighbour
sampling over the stripes of ``Sheet``, which show what is transparent. Files
are written byte by byte, so that they do not depend on a library's version.
"""

import struct

from emfplus_image_fixtures import COLORS, HEIGHT, WIDTH, Sheet, chunk, png_row, stored
from emfplus_image_fixtures import png as plain_png

from pillow_wmf.emfplus.constants import InterpolationMode as Mode
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.png_files import PNG_PASSES

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def sheet_of(files, *, columns=5):
    """Files of ``WIDTH`` by ``HEIGHT`` pixels in a grid, each at twice its size."""
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    for index, data in enumerate(files):
        x, y = index % columns * 25 + 1, index // columns * 18 + 1
        sheet.image(sheet.define(Bitmap.from_file(data)), (0, 0, WIDTH, HEIGHT), (x, y, 2 * WIDTH, 2 * HEIGHT))
    return sheet.finished()


# PNG of 16-bit RGB with a transparent colour.
KEY = (0x1234, 0x5678, 0x9ABC)


def key_variant(x, y):
    """The key; the key in the higher bytes only, in one or all channels; the key in the lower bytes only; others."""
    red, green, blue = KEY
    match (x + 2 * y) % 7:
        case 0 | 1:
            return KEY
        case 2:
            return red ^ 1, green, blue
        case 3:
            return red, green, blue ^ 0x80
        case 4:
            return red ^ 0x55, green ^ 0x66, blue ^ 0x77
        case 5:
            return red ^ 0x100, green, blue
    return x * 0x1745, y * 0x2001, (x * y * 0x0F0F) & 0xFFFF


def png_16_transparent(*, key=KEY, size=6, interlaced=False, alpha_key=False):
    """16-bit RGB with ``key`` as its transparent colour, in a tRNS chunk of ``size`` bytes."""
    passes = PNG_PASSES if interlaced else ((0, 0, 1, 1),)
    lines = b""
    for left, top, across, down in passes:
        columns = range(left, WIDTH, across)
        if not columns:
            continue
        for y in range(top, HEIGHT, down):
            lines += b"\0" + b"".join(struct.pack(">3H", *key_variant(x, y)) for x in columns)
    header = struct.pack(">IIBBBBB", WIDTH, HEIGHT, 16, 6 if alpha_key else 2, 0, 0, interlaced)
    transparent = struct.pack(">3H", *key)[:size].ljust(size, b"\0")
    if alpha_key:
        lines = b"".join(
            b"\0" + b"".join(struct.pack(">4H", *key_variant(x, y), 0xFFFF) for x in range(WIDTH))
            for y in range(HEIGHT)
        )
    return (
        PNG_SIGNATURE
        + chunk(b"IHDR", header)
        + chunk(b"tRNS", transparent)
        + chunk(b"IDAT", stored(lines))
        + chunk(b"IEND", b"")
    )


def png_16_transparent_files():
    yield png_16_transparent()
    yield png_16_transparent(key=(0x1234, 0x5678, 0x9A00))  # The higher bytes of the key, with other lower ones.
    yield png_16_transparent(key=(0x1200, 0x5600, 0x9A00))
    yield png_16_transparent(key=(0x0034, 0x0078, 0x00BC))  # Only the lower bytes.
    yield png_16_transparent(key=(0x1234, 0x5678, 0x9ABC + 0x100))  # No pixel.
    yield png_16_transparent(interlaced=True)
    yield png_16_transparent(size=2)  # The size of a grey's tRNS.
    yield png_16_transparent(size=8)
    yield plain_png(2, 16, before=[(b"tRNS", struct.pack(">3H", *(v * 257 ^ v * 11 % 256 for v in (255, 0, 0))))])


# Interlaced PNG whose data ends early.
def pass_ends(kind, depth):
    """Where each pass of an interlaced ``png(kind, depth)`` ends in the uncompressed rows."""
    ends, total = [], 0
    for left, top, across, down in PNG_PASSES:
        if columns := range(left, WIDTH, across):
            total += len(range(top, HEIGHT, down)) * (1 + len(png_row(kind, depth, 0, columns)))
        ends.append(total)
    return ends


def interlaced(kind, depth, end, *, filtered=True, cut=False):
    """Rows up to ``end`` of the uncompressed data: a complete stream of them, or a file that ends there."""
    whole = plain_png(kind, depth, interlaced=True, filtered=filtered)
    total = pass_ends(kind, depth)[-1]
    if not cut:
        return plain_png(kind, depth, interlaced=True, filtered=filtered, short=total - end)
    # The stored block begins after the signature, IHDR, any PLTE, the IDAT length and name, and 5 bytes of zlib.
    start = whole.index(b"IDAT") + 4 + 7
    return whole[: start + end]


def interlaced_files():
    """Files whose data reaches the last pass. Where it ends earlier, Windows shows what was in memory."""
    ends = pass_ends(2, 8)  # Where each pass ends.
    yield interlaced(2, 8, ends[5] + 34)  # The first row of the last pass.
    yield interlaced(2, 8, ends[6] - 5)  # All but the end of the last row.
    yield interlaced(2, 8, ends[5] + 34, filtered=False)
    yield interlaced(2, 8, ends[5] + 34, cut=True)  # The file itself ends there.
    yield interlaced(2, 8, ends[5] + 50, cut=True)  # In the middle of a row.
    yield interlaced(2, 8, ends[5] + 50)
    yield interlaced(2, 8, ends[5])  # Nothing of the last pass.
    yield interlaced(2, 8, ends[5], cut=True)
    yield interlaced(6, 8, pass_ends(6, 8)[5] + 46)
    yield interlaced(6, 8, pass_ends(6, 8)[5] + 46, cut=True)
    yield interlaced(3, 4, pass_ends(3, 4)[5] + 9)
    yield interlaced(0, 8, pass_ends(0, 8)[5] + 13)
    yield interlaced(0, 16, pass_ends(0, 16)[5] + 25)
    yield interlaced(0, 16, pass_ends(0, 16)[5] + 25, cut=True)


# GIF.
def lzw(indexes, size=8):
    """Codes of ``size`` + 1 bits, with a clear code often enough that they never grow.

    The end code of codes of 1 bit does not fit, and is left out.
    """
    clear = 1 << size
    bits = position = 0
    for index, value in enumerate(indexes):
        if index % (100 if size >= 8 else max(clear - 2, 1)) == 0:
            bits |= clear << position
            position += size + 1
        bits |= value << position
        position += size + 1
    if size:
        bits |= clear + 1 << position
    return bits.to_bytes((position + size + 8) // 8, "little")


def blocks(data, size=255):
    """Sub-blocks of up to ``size`` bytes, and the terminator."""
    return (
        b"".join(bytes((len(data[at : at + size]),)) + data[at : at + size] for at in range(0, len(data), size)) + b"\0"
    )


def table(count, colors=COLORS):
    """A color table of ``count`` entries, a power of two, and the bits of its size in the flags."""
    return bytes(sum(colors[:count], ())), (count.bit_length() - 2) & 7


def frame(box, indexes, *, control=None, own=None, size=8, data=None, block=255, interlaced=False):
    """``control`` is (disposal, delay, transparent index or None); ``own`` a number of colors in a local table.

    ``block`` is the most bytes in a sub-block. ``interlaced`` sets the flag; ``indexes`` are in the file's order.
    """
    left, top, width, height = box
    result = b""
    if control is not None:
        disposal, delay, transparent = control
        flags = disposal << 2 | (transparent is not None)
        result += b"\x21\xf9\x04" + struct.pack("<BHB", flags, delay, transparent or 0) + b"\0"
    local, flags = b"", 0x40 if interlaced else 0
    if own:
        local, bits = table(own, COLORS[::-1])
        flags |= 0x80 | bits
    codes = lzw(indexes, size) if data is None else data
    return (
        result
        + b"\x2c"
        + struct.pack("<HHHHB", left, top, width, height, flags)
        + local
        + bytes((size,))
        + blocks(codes, block)
    )


def pattern(box, shift=0, *, every=None, transparent=None, count=256):
    """Indexes that change with each pixel; every ``every``th of them is ``transparent``."""
    width, height = box[2:]
    values = [(x * 3 + y * 17 + shift) % count for y in range(height) for x in range(width)]
    if every:
        values = [transparent if at % every == 0 else value for at, value in enumerate(values)]
    return values


def gif(frames, *, colors=256, background=0, loop=None, canvas=(WIDTH, HEIGHT), end=b"\x3b"):
    shared, bits = table(colors) if colors else (b"", 0)
    data = b"GIF89a" + struct.pack("<HHBBB", *canvas, (0x80 | 0x70 | bits) if colors else 0x70, background, 0)
    data += shared
    if loop is not None:
        data += b"\x21\xff\x0bNETSCAPE2.0\x03\x01" + struct.pack("<H", loop) + b"\0"
    return data + b"".join(frames) + end


WHOLE = (0, 0, WIDTH, HEIGHT)
PART = (3, 2, 6, 4)


def gif_frame_files():
    """Several frames without a delay or a loop."""
    yield gif([frame(WHOLE, pattern(WHOLE)), frame(WHOLE, pattern(WHOLE, 7))])  # Without controls.
    transparent = (0, 0, 5)
    yield gif(
        [
            frame(WHOLE, pattern(WHOLE), control=(0, 0, None)),
            frame(WHOLE, pattern(WHOLE, 7, every=3, transparent=5), control=transparent),
        ]
    )
    yield gif([frame(WHOLE, pattern(WHOLE)), frame(PART, pattern(PART, 7))])
    yield gif(
        [frame(WHOLE, pattern(WHOLE)), frame(PART, pattern(PART, 7, every=2, transparent=5), control=transparent)]
    )
    yield gif([frame(WHOLE, pattern(WHOLE), control=(2, 0, None)), frame(PART, pattern(PART, 7))], background=77)
    yield gif([frame(WHOLE, pattern(WHOLE), control=(3, 0, None)), frame(PART, pattern(PART, 7))], background=77)
    yield gif(
        [frame((0, 0, 6, 4), pattern((0, 0, 6, 4))), frame((5, 4, 6, 4), pattern((5, 4, 6, 4), 7))], background=77
    )
    yield gif(
        [
            frame(WHOLE, pattern(WHOLE)),
            frame((1, 1, 5, 5), pattern((1, 1, 5, 5), 9)),
            frame((4, 3, 6, 5), pattern((4, 3, 6, 5), 40)),
        ]
    )
    yield gif([frame(WHOLE, pattern(WHOLE)), frame(PART, pattern(PART, 7, count=16), own=16)])
    yield gif(
        [
            frame(PART, pattern(PART), control=(0, 0, 9)),
            frame(WHOLE, pattern(WHOLE, 7, every=4, transparent=9), control=(0, 0, 9)),
        ],
        background=77,
    )
    # The same with a delay, which makes an animation that shows its first frame.
    yield gif(
        [frame(WHOLE, pattern(WHOLE), control=(0, 10, None)), frame(PART, pattern(PART, 7), control=(0, 10, None))]
    )


def gif_palette_files():
    """Indexes beyond the color table."""
    yield gif([frame(WHOLE, pattern(WHOLE))], colors=4)
    yield gif([frame(WHOLE, pattern(WHOLE))], colors=16)
    yield gif([frame(WHOLE, pattern(WHOLE, every=3, transparent=200), control=(0, 0, 200))], colors=4)
    yield gif([frame(WHOLE, pattern(WHOLE, every=3, transparent=2), control=(0, 0, 2))], colors=4)
    yield gif([frame(WHOLE, pattern(WHOLE), own=2)], colors=0)
    yield gif([frame(WHOLE, pattern(WHOLE), own=4)], colors=16)
    yield gif([frame(PART, pattern(PART))], colors=4, background=1)
    yield gif([frame(PART, pattern(PART))], colors=4, background=9)
    yield gif([frame(PART, pattern(PART), control=(0, 0, 3))], colors=4)
    yield gif([frame(WHOLE, pattern(WHOLE, count=8), size=3)], colors=4)
    yield gif([frame(PART, pattern(PART), own=4)], colors=16, background=2)
    yield gif([frame(PART, pattern(PART, every=2, transparent=40), control=(0, 0, 40))], colors=4, background=1)
    animated = (0, 10, None)
    yield gif([frame(PART, pattern(PART), control=animated), frame(WHOLE, pattern(WHOLE), control=animated)], colors=4)


def gif_damaged_files():
    """Damage. Where the file ends inside the data of a frame that is drawn, Windows shows what was in memory."""
    whole = frame(WHOLE, pattern(WHOLE))
    data = whole.index(b"\x2c") + 11  # After the code size.
    yield gif([whole[:data]], end=b"")  # No data at all.
    yield gif([whole[:-1]], end=b"")  # Without the last block's end and the trailer.
    codes = lzw(pattern(WHOLE))
    yield gif([frame(WHOLE, (), data=codes[: len(codes) // 2])])  # Without the end code.
    yield gif([frame(WHOLE, (), data=codes[: len(codes) // 2], own=4)])  # Index 0 is not black here.
    yield gif([frame(PART, (), data=lzw(pattern(PART))[:9], own=16)], background=77)
    yield gif([frame(WHOLE, (), data=codes[: len(codes) // 3])], colors=16)
    wrong = bytearray(codes)
    wrong[20] |= 0xF0  # Codes that are not in the table yet.
    yield gif([frame(WHOLE, (), data=bytes(wrong))])
    yield gif([frame(WHOLE, (), data=codes + codes)])  # More pixels than the frame has.
    yield gif([b"\x99" + whole])  # A block of unknown type before the image.
    yield gif([frame(WHOLE, pattern(WHOLE), size=12)])
    yield gif([frame(WHOLE, pattern(WHOLE))], colors=0)  # No color table at all.
    yield gif([frame((0, 0, 0, HEIGHT), [])])
    animated = (0, 10, None)
    second = frame(WHOLE, pattern(WHOLE, 7), control=animated)
    yield gif([frame(WHOLE, pattern(WHOLE), control=animated), second[:-40]], end=b"")  # Not drawn.
    yield gif([frame(WHOLE, (), data=lzw(pattern(WHOLE, count=8), 3)[:20], size=3)], colors=8)


def cases():
    yield "emfplus-images-png-16-transparent", sheet_of(png_16_transparent_files())
    yield "emfplus-images-png-interlaced-cut", sheet_of(interlaced_files())
    yield "emfplus-images-gif-frames", sheet_of(gif_frame_files())
    yield "emfplus-images-gif-palettes", sheet_of(gif_palette_files())
    yield "emfplus-images-gif-damaged", sheet_of(gif_damaged_files())
