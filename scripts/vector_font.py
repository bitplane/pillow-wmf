"""Controlled Windows vector fonts for native probes and exact tests.

The geometry is original and CC0. Every face shares one digitizing grid: a
cell ``HEIGHT`` units high with its baseline ``ASCENT`` units down. Glyphs are
polylines of cell points (x right, y down from the cell's top), written as
the FNT vector format's relative byte moves. They are chosen to show how
native GDI scales, rounds and draws strokes:

- ``A``: diagonals meeting at a point, and a crossbar.
- ``B``: a closed box and a diagonal across it.
- ``|``: a vertical line through the whole cell.
- ``C``: an open polyline and a shallow line.
- ``Z``: drawn without an initial pen-up, so from the cell's origin.
- ``\\xc0``: a zero-length stroke, one-unit strokes, a steep line, and lines
  leaving the cell to the left and past the advance.
- the default character (DEL): a box; any other code: a small cross.
"""

from struct import pack

from raster_font import fon_bytes

FAMILY = "Pillow WMF Vector"
TWO_FAMILY = "Pillow WMF Vector Two"
FIXED_FAMILY = "Pillow WMF Vector Fixed"
HEIGHT, ASCENT, LEADING = 40, 32, 8
FIRST, LAST, DEFAULT, BREAK = 0x20, 0xFF, 0x7F, 0x20
FIXED_WIDTH = 24
RESOLUTION = 96
PEN_UP = 0x80

# Byte code -> (advance, polylines of absolute cell points).
GLYPHS = {
    0x20: (12, ()),
    0x41: (26, (((2, 32), (13, 4), (24, 32)), ((7, 20), (19, 20)))),
    0x42: (24, (((3, 8), (20, 8), (20, 32), (3, 32), (3, 8)), ((3, 8), (20, 32)))),
    0x43: (24, (((21, 10), (5, 10), (5, 30), (21, 30)), ((5, 20), (21, 23)))),
    0x5A: (20, (((0, 0), (18, 12), (18, 24)), ((2, 30), (16, 30)))),
    0x7C: (10, (((5, 0), (5, 40)),)),
    0x7F: (20, (((2, 8), (17, 8), (17, 32), (2, 32), (2, 8)),)),
    0xC0: (
        28,
        (
            ((4, 30), (4, 30)),
            ((10, 30), (11, 30)),
            ((12, 26), (12, 27)),
            ((16, 6), (18, 32)),
            ((2, 2), (-3, 12)),
            ((26, 2), (32, 12)),
        ),
    ),
}
CROSS = (14, (((3, 22), (11, 30)), ((11, 22), (3, 30))))


def glyph(code):
    return GLYPHS.get(code, CROSS)


def encode(strokes, *, implicit_start=False):
    """Relative byte moves for polylines; the first starts at the origin when ``implicit_start``."""
    data = bytearray()
    x = y = 0
    for index, stroke in enumerate(strokes):
        start, *rest = stroke
        if index or not implicit_start:
            data.append(PEN_UP)
            rest = [start, *rest]
        elif start != (0, 0):
            raise ValueError("An implicit start is the origin")
        for px, py in rest:
            dx, dy = px - x, py - y
            if not (-127 <= dx <= 127 and -127 <= dy <= 127):
                raise ValueError("A vector move is one signed byte per axis")
            data += pack("<bb", dx, dy)
            x, y = px, py
    return bytes(data)


def vector_fnt_bytes(*, face=FAMILY, version=0x100, fixed=False, weight=400, italic=False, charset=0):
    """A vector FNT resource holding ``GLYPHS``; fixed-pitch faces advance ``FIXED_WIDTH``."""
    codes = range(FIRST, LAST + 1)
    glyphs = [glyph(code) for code in codes]
    data, offsets = b"", []
    for code, (_, strokes) in zip(codes, glyphs, strict=True):
        offsets.append(len(data))
        data += encode(strokes, implicit_start=code == 0x5A)
    offsets.append(len(data))
    widths = [FIXED_WIDTH] * len(glyphs) if fixed else [width for width, _ in glyphs]
    if fixed:
        table = pack(f"<{len(offsets)}H", *offsets)
    else:
        table = b"".join(pack("<HH", offset, width) for offset, width in zip(offsets, (*widths, 0), strict=True))
    header_size = 117 if version == 0x100 else 118
    bits = header_size + len(table)
    face_offset = bits + len(data)
    size = face_offset + len(face) + 1
    points = (HEIGHT - LEADING) * 72 // RESOLUTION
    header = pack(
        "<HI60sHHHHHHHBBBHBHHBHHBBBBHIIII",
        version,
        size,
        b"CC0 1.0 test geometry",
        1,  # Vector.
        points,
        RESOLUTION,
        RESOLUTION,
        ASCENT,
        LEADING,
        0,
        italic,
        0,
        0,
        weight,
        charset,
        FIXED_WIDTH if fixed else 0,
        HEIGHT,
        0x30 if fixed else 0x21,  # FF_MODERN fixed, or FF_SWISS with the variable-pitch bit.
        round(sum(widths) / len(widths)),
        max(widths),
        FIRST,
        LAST,
        DEFAULT - FIRST,
        BREAK - FIRST,
        0,
        0,
        face_offset,
        0,
        bits,
    )
    if version != 0x100:
        header += b"\0"
    return header + table + data + face.encode("latin-1") + b"\0"


def vector_modules():
    """Module file name -> bytes; native GDI is asked to load each separately."""
    return {
        "vector.fon": fon_bytes([vector_fnt_bytes()], module=FAMILY),
        "vector2.fon": fon_bytes([vector_fnt_bytes(face=TWO_FAMILY, version=0x200)], module=TWO_FAMILY),
        "vectorfixed.fon": fon_bytes([vector_fnt_bytes(face=FIXED_FAMILY, fixed=True)], module=FIXED_FAMILY),
    }
