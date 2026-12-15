"""DIB pattern brushes and pens created with DIB_PAL_INDICES, on the RGB reference DIB.

Rows are 1-, 4-, 8-, 16-, 24- and 32-bit 4x4 patterns with BITMAPINFOHEADERs
and no colour table. The left half draws them with the default palette
selected, the right half after selecting a logical palette of four
entries. In each half the brush cell fills a rectangle and the pen cell
strokes a line and a mitred corner with a geometric pen. A solid cyan
control is selected after each cell, so a pattern that is not created draws
cyan instead. No pattern or palette holds cyan. A second sheet is drawn on
orange, which no pattern or palette holds either.

The indexed samples are chosen apart: under the default palette of 20
entries and the logical palette of 4, an index read modulo the palette,
read as out of range, or read as a raw device pixel each draws other colours.
"""

from struct import pack

from pillow_wmf.emf import Metafile, bitmaps, fixed, variable
from pillow_wmf.mapping import REFERENCE_DEVICE

SIZE = 4
DEPTHS = (1, 4, 8, 16, 24, 32)
# Indexed samples address these indexes.
INDEXES = {1: (0, 1), 4: (1, 6, 11, 12), 8: (2, 19, 21, 252)}
RED, LIME, BLUE, YELLOW, MAGENTA = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0), (255, 0, 255)
DIRECT = (RED, LIME, BLUE, YELLOW)
PALETTE = tuple((*color, 0) for color in (RED, BLUE, LIME, MAGENTA))
DIB_PAL_INDICES = 2
BS_SOLID, BS_DIBPATTERNPT = 0, 6
PS_GEOMETRIC, PS_ENDCAP_FLAT, PS_JOIN_MITER = 0x00010000, 0x200, 0x2000
NULL_PEN = 0x80000008
CYAN = 0xFFFF00


def sample(depth, x, y):
    """The sample number of top-down pixel (x, y): a triangle at 1 bit, diagonals otherwise."""
    return int(x >= y) if depth == 1 else (x + y) % 4


def pixel(depth, value):
    """The bytes of one sample, its index or its direct colour, little-endian as in a DIB."""
    if depth == 16:
        red, green, blue = (channel >> 3 for channel in DIRECT[value])
        return pack("<H", red << 10 | green << 5 | blue)
    if depth in (24, 32):
        red, green, blue = DIRECT[value]
        return bytes((blue, green, red)) + bytes(depth == 32)
    return INDEXES[depth][value]


def pattern(depth):
    """(header, bits) of a bottom-up 4x4 DIB without a colour table."""
    head = pack("<IiiHHIIiiII", 40, SIZE, SIZE, 1, depth, 0, 0, 0, 0, 0, 0)
    stride = (SIZE * depth + 31) // 32 * 4
    bits = bytearray()
    for y in range(SIZE - 1, -1, -1):
        row = bytearray(stride)
        for x in range(SIZE):
            value = pixel(depth, sample(depth, x, y))
            if depth <= 8:
                row[x * depth // 8] |= value << (8 - depth - x * depth % 8)
            else:
                width = depth // 8
                row[x * width : (x + 1) * width] = value
        bits += row
    return head, bytes(bits)


def _brush(slot, x, y, depth):
    head, bits = pattern(depth)
    offset = 8 + 24
    yield bitmaps.CreateDIBPatternBrushPt(
        slot, DIB_PAL_INDICES, offset, len(head), offset + len(head), len(bits), head + bits
    )
    yield fixed.SelectObject(slot)
    yield fixed.Rectangle(x, y, x + 29, y + 18)
    yield fixed.SelectObject(1)
    yield fixed.DeleteObject(slot)


def _pen(slot, x, y, depth):
    head, bits = pattern(depth)
    offset = 8 + 40
    style = PS_GEOMETRIC | PS_ENDCAP_FLAT | PS_JOIN_MITER
    # A DIB pattern pen's LOGBRUSH colour is its colour usage.
    yield bitmaps.ExtCreatePen(
        slot,
        offset,
        len(head),
        offset + len(head),
        len(bits),
        style,
        5,
        BS_DIBPATTERNPT,
        DIB_PAL_INDICES,
        0,
        data=head + bits,
    )
    yield fixed.SelectObject(slot)
    yield fixed.MoveToEx(x, y + 3)
    yield fixed.LineTo(x + 29, y + 3)
    yield fixed.MoveToEx(x + 3, y + 16)
    yield fixed.LineTo(x + 14, y + 9)
    yield fixed.LineTo(x + 25, y + 16)
    yield fixed.SelectObject(2)
    yield fixed.DeleteObject(slot)


def sheet(background=None):
    """The sheet, on white or first filled with ``background``, which no pattern holds."""
    (pixels_x, pixels_y), (mm_x, mm_y) = REFERENCE_DEVICE.pixels, REFERENCE_DEVICE.millimetres
    frame = (0, 0, round(128 * mm_x * 100 / pixels_x), round(128 * mm_y * 100 / pixels_y))
    records = [
        fixed.CreateBrushIndirect(1, BS_SOLID, CYAN, 0),
        bitmaps.ExtCreatePen(2, 0, 0, 0, 0, PS_GEOMETRIC | PS_ENDCAP_FLAT, 5, BS_SOLID, CYAN, 0),
        fixed.SelectObject(1),
        fixed.SelectObject(2),
    ]
    if background is not None:
        records += [
            fixed.CreateBrushIndirect(5, BS_SOLID, background, 0),
            fixed.SelectObject(5),
            fixed.SelectObject(NULL_PEN),
            fixed.Rectangle(0, 0, 129, 129),
            fixed.SelectObject(1),
            fixed.DeleteObject(5),
        ]
    for half in range(2):
        if half:
            records += [variable.CreatePalette(4, PALETTE), fixed.SelectPalette(4)]
        for row, depth in enumerate(DEPTHS):
            x, y = 2 + 64 * half, 2 + 21 * row
            records.append(fixed.SelectObject(NULL_PEN))
            records.extend(_brush(3, x, y, depth))
            records.append(fixed.SelectObject(2))
            records.extend(_pen(3, x + 32, y, depth))
    return Metafile.build(records, frame=frame, bounds=(0, 0, 127, 127))


def emf_cases():
    yield "emf-pal-indices-patterns", sheet()
    # On orange, a pattern that paints nothing is told from one that paints white.
    yield "emf-pal-indices-patterns-orange", sheet(0x0080FF)
