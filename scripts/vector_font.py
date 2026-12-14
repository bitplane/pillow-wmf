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
- ``W``: the widest glyph, so the font's maximum width.
- ``Z``: drawn from the cell's origin (without an initial pen-up when
  ``implicit_start``).
- ``\\xc0``: a zero-length stroke, one-unit strokes, a steep line, and lines
  leaving the cell to the left and past the advance.
- the default character (DEL): a box; any other code: a small cross.

Windows' own vector fonts start every glyph with a pen-up and keep every
point within the font's maximum width and cell height.
"""

from struct import pack

from raster_font import fon_bytes

FAMILY = "Pillow WMF Vector"
HEIGHT, ASCENT, LEADING, EXTERNAL_LEADING = 40, 32, 8, 2
FIRST, LAST, DEFAULT, BREAK = 0x20, 0xFF, 0x7F, 0x20
FIXED_WIDTH = 36
# Windows' own vector fonts record an aspect, not a resolution, and name no
# point sizes in their module description.
RESOLUTION = (2, 3)
DESCRIPTION = b"FONTRES CONTINUOUSSCALING : %s (All res)"
PEN_UP = 0x80

# Byte code -> (advance, polylines of absolute cell points).
GLYPHS = {
    0x20: (12, ()),
    0x41: (26, (((2, 32), (13, 4), (24, 32)), ((7, 20), (19, 20)))),
    0x42: (24, (((3, 8), (20, 8), (20, 32), (3, 32), (3, 8)), ((3, 8), (20, 32)))),
    0x43: (24, (((21, 10), (5, 10), (5, 30), (21, 30)), ((5, 20), (21, 23)))),
    0x57: (36, (((2, 8), (9, 32), (18, 16), (27, 32), (34, 8)),)),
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


# The zero-length stroke of \xc0.
ZERO_LENGTH = ((4, 30), (4, 30))
# The lines of \xc0 that leave its cell, ended at its edges.
INSIDE = {((2, 2), (-3, 12)): ((2, 2), (0, 12)), ((26, 2), (32, 12)): ((26, 2), (28, 12))}


def glyph(code, *, wide=True, inside=False, zero_length=True, special=True):
    """``wide`` keeps ``W``; ``inside`` keeps every point within the glyph's cell;
    ``zero_length`` keeps the zero-length stroke of \\xc0; without ``special``
    \\xc0 is a cross."""
    if code == 0x57 and not wide or code == 0xC0 and not special:
        return CROSS
    width, strokes = GLYPHS.get(code, CROSS)
    if not zero_length:
        strokes = tuple(stroke for stroke in strokes if stroke != ZERO_LENGTH)
    if inside:
        strokes = tuple(INSIDE.get(stroke, stroke) for stroke in strokes)
    return width, strokes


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


def vector_fnt_bytes(
    *,
    face=FAMILY,
    version=0x100,
    fixed=False,
    weight=400,
    italic=False,
    charset=0,
    resolution=RESOLUTION,
    face_first=True,
    implicit_start=False,
    empty=bytes((PEN_UP, 0, 0)),
    wide=True,
    inside=False,
    zero_length=True,
    special=True,
    widths=None,
    sentinel=0,
    average=None,
    pitch_and_family=None,
    terminator=b"",
    unique=False,
    padding=b"",
    tail=b"",
):
    """A vector FNT resource holding ``GLYPHS``; fixed-pitch faces advance ``FIXED_WIDTH``.

    Laid out as Windows' own vector fonts are (``face_first``): the face name
    follows the character table and the glyph data starts at the next even
    offset, ending the resource. Otherwise the face name follows the data.
    ``implicit_start`` draws ``Z`` from the origin without a pen-up, and
    ``empty`` is the data of a glyph without strokes. ``wide`` and
    ``inside`` choose the glyphs (``glyph``). ``widths`` ("equal": every
    glyph ``FIXED_WIDTH``; "covering": at least one past each glyph's
    rightmost point), ``sentinel`` (the width of the entry ending the
    table), ``average`` and ``pitch_and_family`` override a proportional
    font's defaults; ``terminator`` ends each glyph's data. ``unique``
    moves each cross by its code so no two glyphs share data; ``padding``
    follows each glyph's data and ``tail`` the last glyph's.
    """
    codes = range(FIRST, LAST + 1)
    glyphs = [glyph(code, wide=wide, inside=inside, zero_length=zero_length, special=special) for code in codes]
    if unique:
        glyphs = [
            (width, (((3, 2 + code // 8 % 28), (11 + code % 8, 30)), *strokes[1:]))
            if (width, strokes) == CROSS
            else (width, strokes)
            for code, (width, strokes) in zip(codes, glyphs, strict=True)
        ]
    data, offsets = b"", []
    for code, (_, strokes) in zip(codes, glyphs, strict=True):
        offsets.append(len(data))
        data += (encode(strokes, implicit_start=implicit_start and code == 0x5A) if strokes else empty) + terminator
        data += padding + (tail if code == LAST else b"")
    offsets.append(len(data))
    if fixed or widths == "equal":
        advances = [FIXED_WIDTH] * len(glyphs)
    elif widths == "covering":
        advances = [
            max(width, 1 + max((x for stroke in strokes for x, _ in stroke), default=0)) for width, strokes in glyphs
        ]
    else:
        advances = [width for width, _ in glyphs]
    if fixed:
        table = pack(f"<{len(offsets)}H", *offsets)
    else:
        table = b"".join(
            pack("<HH", offset, width) for offset, width in zip(offsets, (*advances, sentinel), strict=True)
        )
    header_size = 117 if version == 0x100 else 118
    name = face.encode("latin-1") + b"\0"
    if face_first:
        face_offset = header_size + len(table)
        bits = (face_offset + len(name) + 1) & ~1
        size = bits + len(data)
    else:
        bits = header_size + len(table)
        face_offset = bits + len(data)
        size = face_offset + len(name)
    vertical, horizontal = resolution
    points = (HEIGHT - LEADING) * 72 // 96
    header = pack(
        "<HI60sHHHHHHHBBBHBHHBHHBBBBHIIII",
        version,
        size,
        b"CC0 1.0 test geometry",
        1,  # Vector.
        points,
        vertical,
        horizontal,
        ASCENT,
        LEADING,
        EXTERNAL_LEADING,
        italic,
        0,
        0,
        weight,
        charset,
        FIXED_WIDTH if fixed else 0,
        HEIGHT,
        # FF_MODERN fixed, or FF_SWISS with the variable-pitch bit.
        pitch_and_family if pitch_and_family is not None else 0x30 if fixed else 0x21,
        average if average is not None else round(sum(advances) / len(advances)),
        max(advances),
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
    if face_first:
        return (header + table + name).ljust(bits, b"\0") + data
    return header + table + data + name


# Probe variants: face name -> what differs from the default face.
VARIANTS = {
    FAMILY: {},
    "Pillow WMF Vector Equal": {"widths": "equal"},
    "Pillow WMF Vector Covering": {"widths": "covering"},
    "Pillow WMF Vector Sentinel": {"sentinel": 36},
    "Pillow WMF Vector Average": {"average": 36},
    "Pillow WMF Vector Modern": {"pitch_and_family": 0x31},
    "Pillow WMF Vector Ended": {"terminator": bytes((PEN_UP,))},
    "Pillow WMF Vector Nonzero": {"zero_length": False, "empty": b""},
    "Pillow WMF Vector Unique": {"unique": True, "empty": b""},
    "Pillow WMF Vector Padded": {"padding": bytes((PEN_UP, 0, 0)) * 3, "empty": b""},
    "Pillow WMF Vector Tail": {"tail": bytes((PEN_UP, 0, 0)) * 1300, "empty": b""},
    "Pillow WMF Vector Plain": {"special": False, "empty": b""},
    "Pillow WMF Vector OEM": {"charset": 255},
    "Pillow WMF Vector Fixed": {"fixed": True},
}


# GDI's driver counts a character table's entries twice over: it refuses a
# proportional font smaller than its header and sixteen bytes for each
# character, which these few strokes are. With this padding the font loads.
LOADABLE = VARIANTS["Pillow WMF Vector Padded"]


def vector_modules():
    """Module file name -> bytes, one face each; native GDI is asked to load each separately."""
    modules = {}
    for face, changes in VARIANTS.items():
        changes = dict(changes)
        description = changes.pop("description", DESCRIPTION % face.encode())
        font = vector_fnt_bytes(face=face, **changes)
        modules[face.lower().replace(" ", "-") + ".fon"] = fon_bytes([font], module=face, description=description)
    return modules
