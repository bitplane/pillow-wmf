"""DIB pattern brushes and pens whose DIB has a 12-byte BITMAPCOREHEADER.

Rows are 1-, 4-, 8- and 24-bit 4x4 patterns; the left column carries an RGB
colour table (DIB_RGB_COLORS), the right one indexes the default palette
(DIB_PAL_COLORS). Brush cells fill a rectangle and an ellipse; pen cells
stroke a line and a mitred corner with a geometric pen. A solid cyan control
follows each cell, and stays selected, so a pattern that is not created
draws cyan there instead. No pattern holds cyan.
"""

from struct import pack

from verbatim_recorder import VerbatimRecorder

from pillow_wmf.emf import Metafile, bitmaps, fixed
from pillow_wmf.mapping import REFERENCE_DEVICE
from pillow_wmf.wmf.objects import BitmapData

SIZE = 4
BLACK, RED, LIME, BLUE, YELLOW = (0, 0, 0), (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)
# Default palette indexes of the same colours.
PALETTE = {BLACK: 0, RED: 13, LIME: 14, BLUE: 16, YELLOW: 15}
# Indexed samples address these table slots; every other slot is black.
SLOTS = {1: (0, 1), 4: (0, 5, 10, 15), 8: (0, 100, 200, 255)}
COLORS = {1: (RED, BLUE), 4: (RED, LIME, BLUE, YELLOW), 8: (RED, LIME, BLUE, YELLOW), 24: (RED, LIME, BLUE, YELLOW)}
DIB_RGB_COLORS, DIB_PAL_COLORS = 0, 1
BS_SOLID, BS_PATTERN, BS_DIBPATTERNPT = 0, 3, 6
PS_GEOMETRIC, PS_ENDCAP_FLAT, PS_JOIN_MITER = 0x00010000, 0x200, 0x2000
NULL_PEN = 0x80000008


def sample(depth, x, y):
    """The colour number of top-down pixel (x, y): a triangle at 1 bit, diagonals otherwise."""
    return int(x >= y) if depth == 1 else (x + y) % 4


def core_dib(depth, usage):
    """(header and colour table, bits) of a bottom-up core DIB."""
    head = pack("<IHHHH", 12, SIZE, SIZE, 1, depth)
    if depth <= 8:
        table = [BLACK] * (1 << depth)
        for slot, color in zip(SLOTS[depth], COLORS[depth], strict=True):
            table[slot] = color
        if usage == DIB_PAL_COLORS:
            head += pack(f"<{len(table)}H", *(PALETTE[color] for color in table))
        else:
            head += b"".join(bytes((b, g, r)) for r, g, b in table)
    stride = (SIZE * depth + 31) // 32 * 4
    bits = bytearray()
    for y in range(SIZE - 1, -1, -1):
        row = bytearray(stride)
        for x in range(SIZE):
            value = sample(depth, x, y)
            if depth == 24:
                r, g, b = COLORS[24][value]
                row[3 * x : 3 * x + 3] = bytes((b, g, r))
            else:
                index = SLOTS[depth][value]
                row[x * depth // 8] |= index << (8 - depth - x * depth % 8)
        bits += row
    return head, bytes(bits)


CYAN = 0xFFFF00
CELLS = tuple((depth, usage) for depth in (1, 4, 8, 24) for usage in (DIB_RGB_COLORS, DIB_PAL_COLORS))


def origin(index):
    row, column = divmod(index, 2)
    return 2 + 64 * column, 2 + 32 * row


def wmf_brushes(style=5):
    r = VerbatimRecorder()
    r.set_map_mode(8)
    r.set_window_extent(128, 128)
    r.set_viewport_extent(128, 128)
    r.select_object(r.create_pen(5, 0, 0))
    control = r.create_brush(BS_SOLID, CYAN, 0)
    r.select_object(control)
    for index, (depth, usage) in enumerate(CELLS):
        if style == BS_PATTERN and usage == DIB_PAL_COLORS:
            continue
        x, y = origin(index)
        head, bits = core_dib(depth, usage)
        data = head + bits
        brush = r.create_dib_pattern_brush(style, usage, BitmapData("dib", data + bytes(len(data) % 2)))
        r.select_object(brush)
        r.rectangle(x, y, x + 29, y + 21)
        r.ellipse(x + 31, y, x + 60, y + 21)
        r.select_object(control)
        r.rectangle(x, y + 23, x + 60, y + 29)
        r.delete_object(brush)
    return r


def cases():
    yield "core-dib-pattern-brushes", wmf_brushes()
    # The record's legacy style realizes an RGB DIB as a monochrome bitmap.
    yield "core-dib-pattern-brushes-legacy", wmf_brushes(BS_PATTERN)


def _brush(slot, x, y, depth, usage):
    head, bits = core_dib(depth, usage)
    offset = 8 + 24
    # The table and bits are contiguous, as in a packed DIB, even where that leaves the bits unaligned.
    yield bitmaps.CreateDIBPatternBrushPt(
        slot, usage, offset, len(head), offset + len(head), len(bits), head + bits + bytes(-len(head) % 4)
    )
    yield fixed.SelectObject(slot)
    yield fixed.Rectangle(x, y, x + 29, y + 21)
    yield fixed.Ellipse(x + 31, y, x + 60, y + 21)
    yield fixed.SelectObject(1)
    yield fixed.Rectangle(x, y + 23, x + 60, y + 29)
    yield fixed.DeleteObject(slot)


def _pen(slot, x, y, depth, usage):
    head, bits = core_dib(depth, usage)
    offset = 8 + 40 + 4
    style = PS_GEOMETRIC | PS_ENDCAP_FLAT | PS_JOIN_MITER
    # A DIB pattern pen's LOGBRUSH colour is its colour usage.
    yield bitmaps.ExtCreatePen(
        slot,
        offset,
        len(head),
        offset + len(head),
        len(bits),
        style,
        6,
        BS_DIBPATTERNPT,
        usage,
        0,
        data=head + bits + bytes(-len(head) % 4),
    )
    yield fixed.SelectObject(slot)
    yield fixed.MoveToEx(x, y + 4)
    yield fixed.LineTo(x + 58, y + 4)
    yield fixed.MoveToEx(x + 2, y + 11)
    yield fixed.LineTo(x + 29, y + 20)
    yield fixed.LineTo(x + 56, y + 11)
    yield fixed.SelectObject(1)
    yield fixed.MoveToEx(x, y + 27)
    yield fixed.LineTo(x + 58, y + 27)
    yield fixed.DeleteObject(slot)


def _emf(setup, draw):
    (pixels_x, pixels_y), (mm_x, mm_y) = REFERENCE_DEVICE.pixels, REFERENCE_DEVICE.millimetres
    frame = (0, 0, round(128 * mm_x * 100 / pixels_x), round(128 * mm_y * 100 / pixels_y))
    records = [*setup, fixed.SelectObject(1)]
    for index, (depth, usage) in enumerate(CELLS):
        records.extend(draw(2, *origin(index), depth, usage))
    return Metafile.build(records, frame=frame, bounds=(0, 0, 127, 127))


def emf_cases():
    brushes = (fixed.SelectObject(NULL_PEN), fixed.CreateBrushIndirect(1, BS_SOLID, CYAN, 0))
    yield "emf-core-dib-pattern-brushes", _emf(brushes, _brush)
    control = bitmaps.ExtCreatePen(1, 0, 0, 0, 0, PS_GEOMETRIC | PS_ENDCAP_FLAT, 2, BS_SOLID, CYAN, 0)
    yield "emf-core-dib-pattern-pens", _emf((control,), _pen)
