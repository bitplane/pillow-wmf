"""An EMF+ sheet of image files at the edges of what GDI+ mode's decoders read, for Windows to draw.

Files are written byte by byte, each of ``WIDTH`` by ``HEIGHT`` pixels:

- TIFF files whose directory, the values that do not fit in it and the strip lie
  in other orders, also files that are rewritten before Pillow reads them;
- TIFF strips in PackBits with runs of 128 bytes, over the ends of rows and beyond
  the image, and with the code that does nothing;
- GIF files that end inside a frame: a later frame of an animation, and the first
  one after its last whole sub-block; and GIF files with tables of greys;
- BMP files of 4 and 8 bits whose run-length steps go beyond a row, followed by
  literal pixels that lie beyond it, of every length from 3 to 8.
"""

import struct

from emfplus_image_fixtures import COLORS, HEIGHT, WIDTH, png_row
from emfplus_refused_bmp_fixtures import bmp
from emfplus_refused_image_fixtures import sheet_of

BI_RLE8, BI_RLE4 = 1, 2
SHORT, LONG = 3, 4


def tiff(kind, depth, photometric, *, order=("pixels", "directory", "values"), strip=None, extra=(), cut=0):
    """One strip of the samples of PNG's colour type ``kind``, with the parts of the file in ``order``.

    ``strip`` replaces the samples with others, of the compression in ``extra``; ``cut`` takes bytes off the strip.
    """
    samples = {0: 1, 2: 3, 3: 1}[kind]
    pixels = strip if strip is not None else b"".join(png_row(kind, depth, y) for y in range(HEIGHT))
    pixels = pixels[: len(pixels) - cut]
    entries = {
        256: (SHORT, [WIDTH]),
        257: (SHORT, [HEIGHT]),
        258: (SHORT, [depth] * samples),
        259: (SHORT, [1]),
        273: (LONG, [0]),
        277: (SHORT, [samples]),
        278: (SHORT, [HEIGHT]),
        279: (LONG, [len(pixels) + cut]),
    }
    if photometric is not None:
        entries[262] = (SHORT, [photometric])
    if kind == 3:
        entries[320] = (SHORT, [color[channel] * 257 for channel in range(3) for color in COLORS[: 1 << depth]])
    for tag, kind_of, values in extra:
        entries[tag] = (kind_of, values)
    packed = {
        tag: struct.pack(f"<{len(values)}{'H' if kind_of == SHORT else 'I'}", *values)
        for tag, (kind_of, values) in entries.items()
    }
    values = b"".join(packed[tag] + bytes(len(packed[tag]) % 2) for tag in sorted(entries) if len(packed[tag]) > 4)
    sizes = {"pixels": len(pixels) + len(pixels) % 2, "directory": 2 + 12 * len(entries) + 4, "values": len(values)}
    starts, at = {}, 8
    for part in order:
        starts[part] = at
        at += sizes[part]
    packed[273] = struct.pack("<I", starts["pixels"])
    directory, later = struct.pack("<H", len(entries)), starts["values"]
    for tag in sorted(entries):
        data = packed[tag]
        if len(data) > 4:
            data, later = struct.pack("<I", later), later + len(data) + len(data) % 2
        directory += struct.pack("<HHI", tag, entries[tag][0], len(entries[tag][1])) + data.ljust(4, b"\0")
    parts = {"pixels": pixels + bytes(len(pixels) % 2), "directory": directory + bytes(4), "values": values}
    return b"II*\0" + struct.pack("<I", starts["directory"]) + b"".join(parts[part] for part in order)


PACKBITS = (259, SHORT, [32773])


def packbits(*runs):
    """Runs of (count, bytes): literal for a positive count, repeated for a negative one, and 0 the code for nothing."""
    out = b""
    for count, data in runs:
        if count == 0:
            out += b"\x80"
        elif count > 0:
            out += bytes((count - 1,)) + data[:count]
        else:
            out += bytes((257 + count,)) + data[:1]
    return out


def tiff_files():
    rgb = b"".join(png_row(2, 8, y) for y in range(HEIGHT))
    grey = b"".join(png_row(0, 8, y) for y in range(HEIGHT))
    # Directory first, then the values that do not fit in it, then the samples.
    yield tiff(2, 8, 2, order=("directory", "values", "pixels"))
    yield tiff(3, 8, 3, order=("directory", "values", "pixels"))
    # The values before the directory, the samples between them, and the samples last.
    yield tiff(2, 8, 2, order=("values", "pixels", "directory"))
    yield tiff(3, 4, 3, order=("values", "directory", "pixels"))
    # Rewritten: no colour space, a strip cut short, and RGB of 16 bits.
    yield tiff(2, 8, None, order=("directory", "values", "pixels"))
    yield tiff(2, 8, 2, order=("directory", "values", "pixels"), cut=100)
    yield tiff(2, 16, 2, order=("directory", "values", "pixels"))
    # PackBits: repeated runs of 128 bytes over the ends of rows, a literal one of 128, and the code that does nothing.
    yield tiff(2, 8, 2, strip=packbits((-128, b"\x40"), (0, b""), (128, rgb[128:]), (8, rgb[256:])), extra=[PACKBITS])
    yield tiff(0, 8, 1, strip=packbits((128, grey + grey[:40]), (-128, b"\x90")), extra=[PACKBITS])
    # Runs beyond the samples of the image, and a literal one cut short at the end.
    yield tiff(0, 8, 1, strip=packbits((-128, b"\x30"), (-128, b"\xc0")), extra=[PACKBITS])
    cut_short = packbits((60, grey), (128, grey[60:] + grey[:100]))
    yield tiff(0, 8, 1, order=("directory", "values", "pixels"), strip=cut_short, extra=[PACKBITS], cut=70)


def gif(table, *, frames=1, cut=None, transparent=None, into=None):
    """Codes of nine bits that count through the indexes. ``cut`` bytes are taken off the end, or the file ends
    ``into`` bytes after the last frame's descriptor begins.
    """
    flags = 0x80 | (max(len(table).bit_length() - 2, 0))
    data = b"GIF89a" + struct.pack("<HHBBB", WIDTH, HEIGHT, flags, 0, 0)
    data += b"".join(bytes((level, level, level)) for level in table)
    data += bytes(3 * ((2 << (flags & 7)) - len(table)))
    for shift in range(frames):
        if transparent is not None or frames > 1:
            data += b"\x21\xf9\x04" + struct.pack("<BHBB", transparent is not None, 10, transparent or 0, 0)
        bits = position = 0
        for index in range(WIDTH * HEIGHT):
            if index % 100 == 0:
                bits |= 256 << position
                position += 9
            bits |= (index * 3 + shift) % len(table) << position
            position += 9
        bits |= 257 << position
        codes = bits.to_bytes((position + 16) // 8, "little")
        blocks = b"".join(bytes((len(codes[at : at + 40]),)) + codes[at : at + 40] for at in range(0, len(codes), 40))
        descriptor = len(data)
        data += b"\x2c" + struct.pack("<HHHHB", 0, 0, WIDTH, HEIGHT, 0) + b"\x08" + blocks + b"\0"
    data += b"\x3b"
    if into is not None:
        return data[: descriptor + into]
    return data if cut is None else data[:-cut]


def gif_files():
    colors = [level for level in range(0, 256, 2)] + [255 - level for level in range(0, 256, 2)]
    ramp = list(range(256))
    # An animation that ends inside its second frame's data.
    yield gif(colors, frames=2, into=30)
    # One frame whose last whole sub-block ends the file, without the end of the blocks and the trailer.
    yield gif(colors, cut=2)
    # Tables of greys: all of them, sixteen, and two with a transparent one.
    yield gif(ramp)
    yield gif(ramp[::17])
    yield gif([0, 255], transparent=1)
    yield gif(ramp[::-1], transparent=40)


def runs(bits, lengths):
    """Each row: a run, a step beyond the row, literal pixels there and a run after them; one row steps down."""
    out = b""
    for row, length in enumerate(lengths):
        out += bytes((2, row * 3 + 1 if bits == 8 else 0x12 + row))
        out += bytes((0, 2, WIDTH - 2 + row % 3, 0))
        size = length if bits == 8 else (length + 1) // 2
        # If they are read as anything but literal pixels, these are runs of three pixels.
        literal = bytes((3, 0x2A) * size)[:size]
        out += bytes((0, length)) + literal + bytes(size % 2)
        out += bytes((2, 200 if bits == 8 else 0x9C)) + b"\0\0"
    out += bytes((3, 7 if bits == 8 else 0x77)) + bytes((0, 2, 2, 1)) + bytes((3, 99 if bits == 8 else 0x5A)) + b"\0\1"
    return out


def bmp_files():
    for bits, compression in ((8, BI_RLE8), (4, BI_RLE4)):
        yield bmp(bits, compression=compression, pixels=runs(bits, (3, 4, 5, 6)))
        yield bmp(bits, compression=compression, pixels=runs(bits, (7, 8, 3, 5)))


def cases():
    files = [*tiff_files(), *gif_files(), *bmp_files()]
    yield "emfplus-images-decoder-edges", sheet_of(files)
