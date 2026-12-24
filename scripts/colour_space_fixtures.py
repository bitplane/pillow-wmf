"""An EMF sheet of colour spaces whose colours are plainly other than those of the screen: red and blue change
places, and the gamma is 3.

Each row draws the same things after other records of colour management: a brush, a hatch, thin and wide pens,
text, pixels, a gradient, and DIBs, of which two name a colour space themselves.
"""

import struct

from emf_drawing import Drawing
from emf_feature_fixtures import (
    BS_HATCHED,
    BS_SOLID,
    DIB_RGB_COLORS,
    HS_DIAGCROSS,
    PS_NULL,
    PS_SOLID,
    SRCCOPY,
    ext_text_a,
    indexed_dib,
    rgb_dib,
    source_fields,
    text_font,
)

from pillow_wmf.emf import bitmaps, fixed, system, variable

OFF, ON, QUERY, DONE_OUTSIDE = 1, 2, 3, 4  # The modes of SetICMMode.
EMBEDDED = 1
CALIBRATED, PROFILE_EMBEDDED = 0, int.from_bytes(b"DEBM", "little")
RED, GREEN, BLUE = (0.4361, 0.2225, 0.0139), (0.3851, 0.7169, 0.0971), (0.1431, 0.0606, 0.7141)
SWAPPED = BLUE, GREEN, RED
ORANGE = 0x1050E0
CELL, ROW = 9, 10


def color_space(*, wide=False, size=None):
    """A LOGCOLORSPACE of ``SWAPPED`` colours."""
    size = size or (588 if wide else 328)
    fields = struct.pack("<5I", 0x50534F43, 0x400, size, CALIBRATED, 4)
    return (fields + calibration()).ljust(size, b"\0")


def calibration():
    """The end points, of 30 bits after the point, and the gammas, of 16."""
    points = struct.pack("<9i", *(round(value * (1 << 30)) for color in SWAPPED for value in color))
    return points + struct.pack("<3I", *(3 << 16,) * 3)


def profile():
    """An ICC profile of a screen with ``SWAPPED`` colours."""

    def xyz(color):
        return b"XYZ \0\0\0\0" + struct.pack(">3i", *(round(value * 65536) for value in color))

    name = b"Swapped\0"
    description = b"desc\0\0\0\0" + struct.pack(">I", len(name)) + name + bytes(78)
    curve = b"curv\0\0\0\0" + struct.pack(">IH", 1, 3 << 8)
    tags = {b"desc": description, b"cprt": b"text\0\0\0\0None\0", b"wtpt": xyz((0.9642, 1, 0.8249))}
    tags |= {name: xyz(color) for name, color in zip((b"rXYZ", b"gXYZ", b"bXYZ"), SWAPPED, strict=True)}
    tags |= dict.fromkeys((b"rTRC", b"gTRC", b"bTRC"), curve)
    table, body, start = struct.pack(">I", len(tags)), b"", 128 + 4 + 12 * len(tags)
    for tag, data in tags.items():
        table += tag + struct.pack(">II", start + len(body), len(data))
        body += data + bytes(-len(data) % 4)
    head = struct.pack(
        ">I4sI4s4s4s6H4s", start + len(body), b"", 0x02100000, b"mntr", b"RGB ", b"XYZ ", 2020, 1, 1, 0, 0, 0, b"acsp"
    )
    head = head.ljust(68, b"\0") + struct.pack(">3i", 0xF6D6, 0x10000, 0xD32D)  # The white of the exchange space.
    return head.ljust(128, b"\0") + table + body


def color(x, y):
    return 240 - x * 30, 60 + y * 20, 10 + x * 12


def own_space(kind):
    """A DIB whose header names the colour space."""
    info, bits = rgb_dib(8, 8, color)
    if kind == CALIBRATED:
        return struct.pack("<I", 108) + info[4:] + bytes(16) + struct.pack("<I", kind) + calibration(), bits
    data = profile()
    after = struct.pack("<4I", 4, 124 + len(bits), len(data), 0)
    header = struct.pack("<I", 124) + info[4:] + bytes(16) + struct.pack("<I", kind) + bytes(48) + after
    return header, bits + data


def square(left, top):
    """Eight by eight pixels without an outline."""
    return fixed.Rectangle(left, top, left + CELL, top + CELL)


def things(d, top):
    """What each row draws, in cells of 8 by 8 pixels."""
    lefts = iter(range(2, 128, CELL))
    d.add(fixed.SetBkColor(0x40C0F0), fixed.SetTextColor(ORANGE))
    d.pen(PS_NULL, 0, 0)
    for style in (BS_SOLID, BS_HATCHED):
        d.brush(style, ORANGE, HS_DIAGCROSS)
        d.add(square(next(lefts), top))
    left = next(lefts)
    d.pen(PS_SOLID, 0, ORANGE)
    for y in (1, 3, 5):
        d.add(fixed.MoveToEx(left, top + y), fixed.LineTo(left + 8, top + y))
    left = next(lefts)
    d.pen(PS_SOLID, 5, ORANGE)
    d.add(fixed.MoveToEx(left + 2, top + 4), fixed.LineTo(left + 6, top + 4))
    text_font(d, -9)
    d.add(ext_text_a(d, next(lefts), top - 1, b"A"))
    left = next(lefts)
    d.add(*(fixed.SetPixelV(left + x, top + y, ORANGE) for y in range(0, 8, 2) for x in range(0, 8, 2)))
    left = next(lefts)
    ends = (left, top, 0xE000, 0x5000, 0x1000, 0), (left + 8, top + 8, 0x1000, 0xF000, 0xA000, 0)
    d.add(variable.GradientFill((0, 0, 0, 0), 0, ends, ((0, 1),)))
    palette = [(240 - 12 * i, 60 + 9 * i, 10 + 5 * i) for i in range(16)]
    plain = rgb_dib(8, 8, color)
    for info, bits in (
        plain,
        indexed_dib(8, 8, 8, lambda x, y: (x + 2 * y) % 16, palette),
        own_space(CALIBRATED),
        own_space(PROFILE_EMBEDDED),
    ):
        offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
        place = next(lefts), top, 0, 0, 8, 8, offset, len(info), offset + len(info), len(bits)
        d.add(bitmaps.StretchDIBits(0, 0, 0, 0, *place, DIB_RGB_COLORS, SRCCOPY, 8, 8, info + bits))
    fields, data = source_fields(bitmaps.BitBlt, plain)
    place = {"x": next(lefts), "y": top, "width": 8, "height": 8, "rop": SRCCOPY}
    d.add(bitmaps.BitBlt(**fields | place, data=data))
    offset = 8 + struct.calcsize("<" + bitmaps.CreateDIBPatternBrushPt.wire_layout)
    info, bits = plain
    parts = offset, len(info), offset + len(info), len(bits), info + bits
    d.select(lambda slot: bitmaps.CreateDIBPatternBrushPt(slot, DIB_RGB_COLORS, *parts))
    d.pen(PS_NULL, 0, 0)
    d.add(square(next(lefts), top))


def states(d):
    """The records before each row."""
    d.slot += 1
    narrow = d.slot
    d.add(system.CreateColorSpace(narrow, color_space()))
    d.slot += 1
    wide = d.slot
    d.add(system.CreateColorSpaceW(wide, color_space(wide=True)))
    d.slot += 1
    with_profile = d.slot
    d.add(system.CreateColorSpaceW(with_profile, color_space(wide=True), EMBEDDED, profile()))
    chosen, name = fixed.SetColorSpace(narrow), "swapped.icm\0".encode("utf-16-le")
    yield ()
    yield (chosen,)
    yield from ((fixed.SetICMMode(mode), chosen) for mode in (OFF, ON, QUERY, DONE_OUTSIDE))
    yield fixed.SetICMMode(ON), fixed.SetColorSpace(wide)
    yield fixed.SetICMMode(ON), fixed.SetColorSpace(with_profile)
    yield fixed.SetICMMode(ON), system.SetICMProfileA(EMBEDDED, b"swapped.icm\0", profile())
    yield fixed.SetICMMode(ON), system.SetICMProfileW(EMBEDDED, name, profile())
    yield fixed.SetICMMode(ON), chosen, system.ColorMatchToTargetW(1, EMBEDDED, name, profile())


def colour_spaces(d):
    for index, records in enumerate(states(d)):
        d.add(fixed.SaveDC(), *records)
        things(d, 2 + ROW * index)
        d.add(fixed.RestoreDC(-1))


def cases():
    drawing = Drawing(128)
    colour_spaces(drawing)
    yield "emf-colour-spaces", drawing.metafile()
