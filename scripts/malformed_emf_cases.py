"""EMF records whose sizes or contents disagree, one embedded EMF per cell.

A record that fails GDI's size check ends its metafile, so every case is its
own EMF, embedded in a GDIC multi-format comment. Each draws a red dot, the
record under test and a blue dot: a missing blue dot means playback stopped.
"""

import struct
from dataclasses import replace

from pillow_wmf.emf import Metafile, RecordType, UnknownRecord, fixed, variable
from pillow_wmf.mapping import REFERENCE_DEVICE

RED, BLUE, PATCOPY, SRCCOPY = 0x0000FF, 0xFF0000, 0xF00021, 0xCC0020
R = RecordType


def words(*values):
    return struct.pack(f"<{len(values)}I", *(value & 0xFFFFFFFF for value in values))


def frame(size):
    (px, py), (mx, my) = REFERENCE_DEVICE.pixels, REFERENCE_DEVICE.millimetres
    return 0, 0, round(size * mx * 100 / px), round(size * my * 100 / py)


def dot(x, y, color):
    return fixed.SetPixelV(x, y, color)


def comment(size, x, y, records):
    inner = Metafile.build(records, frame=frame(size), bounds=(0, 0, size - 1, size - 1))
    data = replace(inner, header=replace(inner.header, handle_count=4)).to_bytes()
    prefix = struct.pack("<II4iI", 0x43494447, 0x40000004, x, y, x + size, y + size, 1)
    return variable.Comment(prefix + words(0x464D4520, 0x10000, len(data), len(prefix) + 16) + data)


def sheet(size, cases):
    """Lay out (records under test) lists in cells of ``size`` pixels."""
    columns = 128 // size
    return Metafile.build(
        [
            comment(
                size,
                index % columns * size,
                index // columns * size,
                [dot(1, 1, RED), *records, dot(size - 3, size - 3, BLUE)],
            )
            for index, records in enumerate(cases)
        ],
        frame=frame(128),
        bounds=(0, 0, 127, 127),
    )


# Zero-filled payload sizes in DWORDs that GDI accepts, by record type.
DWORDS = {
    0: "SAVEDC SETMETARGN REALIZEPALETTE BEGINPATH ENDPATH CLOSEFIGURE FLATTENPATH WIDENPATH ABORTPATH",
    1: "SETMAPPERFLAGS SETMAPMODE SETBKMODE SETPOLYFILLMODE SETROP2 SETSTRETCHBLTMODE SETTEXTALIGN SETTEXTCOLOR "
    "SETBKCOLOR RESTOREDC SELECTOBJECT DELETEOBJECT SELECTPALETTE SETARCDIRECTION SETMITERLIMIT SELECTCLIPPATH "
    "SETICMMODE SETCOLORSPACE SETLAYOUT DELETECOLORSPACE COMMENT GLSRECORD",
    2: "SETWINDOWEXTEX SETWINDOWORGEX SETVIEWPORTEXTEX SETVIEWPORTORGEX SETBRUSHORGEX OFFSETCLIPRGN MOVETOEX LINETO "
    "RESIZEPALETTE SETTEXTJUSTIFICATION FORCEUFIMAPPING DRAWESCAPE EXTESCAPE EXTSELECTCLIPRGN CREATEPALETTE",
    3: "SETPIXELV SETPALETTEENTRIES SETLINKEDUFIS",
    4: "EXCLUDECLIPRECT SCALEVIEWPORTEXTEX SCALEWINDOWEXTEX CREATEBRUSHINDIRECT ELLIPSE RECTANGLE EXTFLOODFILL "
    "FILLPATH STROKEANDFILLPATH STROKEPATH COLORCORRECTPALETTE COLORMATCHTOTARGETW",
    5: "CREATEPEN ANGLEARC POLYBEZIER POLYGON POLYLINE POLYBEZIERTO POLYLINETO POLYBEZIER16 POLYGON16 POLYLINE16 "
    "POLYBEZIERTO16 POLYLINETO16 POLYDRAW POLYDRAW16 INVERTRGN PAINTRGN GLSBOUNDEDRECORD",
    6: "ROUNDRECT SETWORLDTRANSFORM POLYPOLYLINE POLYPOLYGON POLYPOLYLINE16 POLYPOLYGON16 FILLRGN",
    7: "MODIFYWORLDTRANSFORM CREATEMONOBRUSH CREATEDIBPATTERNBRUSHPT GRADIENTFILL",
    8: "ARC CHORD PIE ARCTO FRAMERGN POLYTEXTOUTA POLYTEXTOUTW",
    10: "PIXELFORMAT",
    11: "EXTCREATEPEN SMALLTEXTOUT",
    17: "EXTTEXTOUTA EXTTEXTOUTW SETDIBITSTODEVICE",
    18: "STRETCHDIBITS",
    19: "CREATECOLORSPACE",
    23: "BITBLT",
    24: "EXTCREATEFONTINDIRECTW",
    25: "STRETCHBLT ALPHABLEND TRANSPARENTBLT",
    30: "MASKBLT",
    33: "PLGBLT",
    150: "CREATECOLORSPACEW",
}
PAYLOADS = {R[name]: bytes(4 * count) for count, names in DWORDS.items() for name in names.split()} | {
    R.INTERSECTCLIPRECT: words(0, 0, 8, 8),
    R.SETCOLORADJUSTMENT: struct.pack("<HH", 24, 0) + bytes(20),
    R.SETICMPROFILEA: words(0, 4, 0, 0),
    R.SETICMPROFILEW: words(0, 4, 0, 0),
    R.NAMEDESCAPE: words(0, 4, 0, 0),
}


def size_cases(change):
    """Every record type, its payload passed through ``change``."""
    return sheet(8, [[UnknownRecord(int(kind), change(PAYLOADS[kind]))] for kind in sorted(PAYLOADS)])


BOUNDS = (0, 0, 15, 15)
IDENTITY = struct.pack("<6f", 1, 0, 0, 1, 0, 0)
DIB_INFO = struct.pack("<IiiHHIIiiII", 40, 4, 4, 1, 24, 0, 0, 0, 0, 0, 0)
DIB_BITS = bytes(i * 5 for i in range(48))


def dib(kind, base, fields, info=(0, 40), bits=(40, 48), usage=0, extra=b""):
    """A stretch record of ``base`` bytes with (offset after base, size) pairs for its two blocks."""
    source = words(base + info[0], info[1], base + bits[0], bits[1])
    return UnknownRecord(int(kind), fields(source, usage) + DIB_INFO + DIB_BITS + extra)


def stretch_dib(**changes):
    def fields(source, usage):
        return words(*BOUNDS, 2, 2, 0, 0, 4, 4) + source + words(usage, SRCCOPY, 10, 10)

    return dib(R.STRETCHDIBITS, 0x50, fields, **changes)


def stretch_blt(**changes):
    def fields(source, usage):
        return words(*BOUNDS, 2, 2, 10, 10, SRCCOPY, 0, 0) + IDENTITY + words(0, usage) + source + words(4, 4)

    return dib(R.STRETCHBLT, 0x6C, fields, **changes)


def brush(**changes):
    records = dib(R.CREATEDIBPATTERNBRUSHPT, 0x20, lambda source, usage: words(1, usage) + source, **changes)
    return [records, fixed.SelectObject(1), fixed.Rectangle(2, 2, 11, 11)]


def region(*rectangles, size=32, kind=1, count=None, length=None):
    count = len(rectangles) if count is None else count
    data = words(size, kind, count, 16 * count, 0, 0, 16, 16) + b"".join(words(*r) for r in rectangles)
    length = len(data) if length is None else length
    return length, data + bytes(-len(data) % 4)


def fill(data):
    length, block = data
    return [fixed.CreateBrushIndirect(1, 0, 0x00AA00, 0), raw(R.FILLRGN, words(*BOUNDS, length, 1) + block)]


def clip(data, mode=5):
    length, block = data
    return [raw(R.EXTSELECTCLIPRGN, words(length, mode) + block), fixed.Rectangle(2, 2, 12, 12)]


def raw(kind, payload):
    return UnknownRecord(int(kind), payload)


def content_cases():
    """Accepted and rejected counts, offsets, DIBs, brushes, pens and regions."""
    triangle = (2, 2, 12, 3, 3, 11)
    small = struct.pack("<6h", *triangle)
    quad = struct.pack("<8h", 2, 2, 12, 2, 12, 11, 2, 11)
    poly, polypoly = R.POLYGON16, R.POLYPOLYGON16
    box = (2, 2, 12, 12)
    pen = (1, 0x34, 0, 0x34, 0, 0, 1, 0, RED, 0)
    shape = [fixed.SelectObject(1), fixed.Rectangle(3, 3, 11, 11)]
    yield [raw(poly, words(*BOUNDS, 3) + small)]
    yield [raw(poly, words(*BOUNDS, 4) + small)]
    yield [raw(poly, words(*BOUNDS, 2) + small)]
    yield [raw(R.POLYGON, words(*BOUNDS, 3, *triangle))]
    yield [raw(R.POLYGON, words(*BOUNDS, 0xFFFFFFFF, *triangle))]
    yield [raw(polypoly, words(*BOUNDS, 1, 3, 3) + small)]
    yield [raw(polypoly, words(*BOUNDS, 1, 4, 3) + quad)]  # One point stays unused.
    yield [raw(polypoly, words(*BOUNDS, 1, 3, 4) + small)]
    yield [raw(polypoly, words(*BOUNDS, 2, 4, 2, 2) + quad)]
    yield [raw(polypoly, words(*BOUNDS, 1, 4, 5) + quad)]
    yield [raw(R.POLYDRAW16, words(*BOUNDS, 3) + small + bytes((6, 2, 3, 0)))]
    yield [raw(R.POLYDRAW16, words(*BOUNDS, 3) + small + bytes((6, 2, 3, 0, 0, 0, 0, 0)))]
    yield [stretch_dib()]
    yield [stretch_dib(extra=bytes(8))]
    yield [stretch_dib(bits=(44, 48))]
    yield [stretch_dib(bits=(400, 48))]
    yield [stretch_dib(info=(400, 40))]
    yield [stretch_dib(bits=(40, 400))]
    yield [stretch_dib(info=(0, 20))]
    yield [stretch_blt()]
    yield [stretch_blt(extra=bytes(4))]
    yield [stretch_blt(bits=(44, 48))]
    yield [stretch_blt(info=(4, 40))]
    yield [stretch_blt(bits=(40, 44))]
    yield brush()
    yield brush(extra=bytes(4))
    yield brush(extra=bytes(8))
    yield brush(bits=(60, 48))
    yield brush(info=(60, 40))
    yield [raw(R.EXTCREATEPEN, words(*pen, 0)), *shape]
    yield [raw(R.EXTCREATEPEN, words(*pen)), *shape]
    yield [raw(R.EXTCREATEPEN, words(*pen, 2)), *shape]
    yield [raw(R.EXTCREATEPEN, words(*pen, 0, 7, 7)), *shape]
    yield [raw(R.CREATEPEN, words(1, 0, 3, 0, RED, 99)), *shape]
    yield [raw(R.CREATEPALETTE, struct.pack("<IHH", 1, 0x300, 1) + bytes(12)), dot(5, 5, RED)]
    yield [raw(R.CREATEPALETTE, struct.pack("<IHH", 1, 0x300, 2) + bytes(4)), dot(5, 5, RED)]
    yield [raw(R.SETTEXTALIGN, words(6, 1, 2, 3)), dot(5, 5, RED)]
    yield fill(region(box))
    yield fill(region(box, size=36))
    yield fill(region(box, kind=2))
    yield fill(region(box, count=2))
    yield fill(region(box, length=40))
    yield fill(region(box, length=47))
    yield fill(region(box, length=52))
    yield clip(region((4, 4, 9, 14)))
    yield clip(region((4, 4, 9, 14), count=3))
    yield clip(region((4, 4, 9, 14), size=0))
    yield clip((0, b""))
    yield clip((0, b""), mode=1)
    yield clip(region((4, 4, 9, 14)), mode=9)
    yield clip((16, bytes(16)))
    for size in (31, 33, 64, 0x80000000):
        yield fill(region(box, size=size))
    pair = ((2, 2, 12, 5), (2, 8, 12, 11))
    yield fill(region(box, size=0))
    yield fill(region(*pair, size=36))
    yield fill(region(*pair, kind=2))
    yield fill(region(*pair))
    yield clip(region((4, 4, 9, 14), size=33))
    yield clip(region((4, 4, 9, 14), kind=2))
    yield [fixed.SetMapMode(8), raw(R.SCALEVIEWPORTEXTEX, words(1, 1, 1))]
    yield [fixed.SetMapMode(8), raw(R.SCALEWINDOWEXTEX, words(2, 1, 2, 1))]
    yield [raw(R.EXTFLOODFILL, words(8, 8, 0, 0))]


def text_cases():
    """String and advance extents of ExtTextOut, PolyTextOut and SmallTextOut."""
    string = "AB".encode("utf-16-le")
    spaced = string + words(9, 9)
    scales = struct.pack("<Iff", 1, 1.0, 1.0)
    name = "Pillow WMF Test".encode("utf-16-le").ljust(64, b"\0")
    font = struct.pack("<I5i8B", 1, -12, 0, 0, 0, 400, 0, 0, 0, 0, 0, 0, 3, 0) + name

    def ext(chars=2, offset=0x4C, options=0, dx=0x50, data=spaced):
        head = words(*BOUNDS) + scales
        return raw(R.EXTTEXTOUTW, head + words(1, 3, chars, offset, options, 0, 0, 0, 0, dx) + data)

    def poly(chars=2, offset=0x50, dx=0x54, count=1, data=spaced):
        return raw(
            R.POLYTEXTOUTW,
            words(*BOUNDS) + scales + words(count) + words(1, 3, chars, offset, 0, 0, 0, 0, 0, dx) + data,
        )

    def small(chars=2, options=0x100, data=string):
        return raw(R.SMALLTEXTOUT, words(1, 3, chars, options) + scales + data)

    for record in (
        ext(),
        ext(dx=0),
        ext(chars=3),
        ext(offset=0x60),
        ext(dx=0x54),
        ext(options=0x2000),
        ext(chars=0, offset=0x900, dx=0x900),
        ext(chars=0x80000000),
        ext(data=string + words(9, 9, 1)),
        ext(data=string + words(9)),
        poly(),
        poly(dx=0),
        poly(chars=9),
        poly(offset=0x200),
        poly(count=2),
        poly(count=0),
        poly(count=0xFFFFFFFF),
        small(),
        small(data=string + bytes(4)),
        small(chars=3),
        small(chars=0x7FFFFFFF),
        small(options=0x300, data=b"AB\0\0"),
        small(options=0x300, chars=3, data=b"ABA\0"),
        small(options=0),
    ):
        yield [raw(R.EXTCREATEFONTINDIRECTW, font + bytes(228)), fixed.SelectObject(1), record]
    for extension in (0, 4, 228, 232, 264, 268):
        sized = font + bytes(extension)
        yield [raw(R.EXTCREATEFONTINDIRECTW, sized), fixed.SelectObject(1), ext()]


def cases():
    yield "emf-malformed-sizes-exact", size_cases(lambda payload: payload)
    yield "emf-malformed-sizes-long", size_cases(lambda payload: payload + bytes(4))
    yield "emf-malformed-sizes-short", size_cases(lambda payload: payload[:-4])
    yield "emf-malformed-contents", sheet(16, content_cases())
    yield "emf-malformed-text", sheet(20, text_cases())
