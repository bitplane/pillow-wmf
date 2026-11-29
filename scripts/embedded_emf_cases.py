"""WMFs carrying an enhanced metafile in META_ESCAPE_ENHANCED_METAFILE comments.

The outer WMF fills a red square; the embedded EMF fills a blue ellipse on a
64x64 reference-pixel frame. Playing either representation, or both, is
visible in the pixels. Variants damage the comment sequence, its checksum or
its position relative to drawing.
"""

import struct

from pillow_wmf import Recorder
from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.mapping import REFERENCE_DEVICE

SIZE = 64
CHUNK = 8192
MFCOMMENT = 0x000F
WMFC = 0x43464D57
RED, BLUE = 0x0000FF, 0xFF0000


def emf(padding=0):
    """A blue ellipse; ``padding`` bytes of comment make the stream longer."""
    (pixels_x, pixels_y), (mm_x, mm_y) = REFERENCE_DEVICE.pixels, REFERENCE_DEVICE.millimetres
    frame = (0, 0, round(SIZE * mm_x * 100 / pixels_x), round(SIZE * mm_y * 100 / pixels_y))
    records = [variable.Comment(b"PWMF" + bytes(padding))] if padding else []
    records += [
        fixed.CreateBrushIndirect(1, 0, BLUE, 0),
        fixed.SelectObject(1),
        fixed.Ellipse(8, 8, 56, 56),
    ]
    return Metafile.build(records, frame=frame, bounds=(0, 0, SIZE - 1, SIZE - 1)).to_bytes()


def chunks(data, count=None, total=None):
    """Comment payloads as GetWinMetaFileBits splits them, checksum zero."""
    pieces = [data[start : start + CHUNK] for start in range(0, len(data), CHUNK)]
    count = len(pieces) if count is None else count
    total = len(data) if total is None else total
    payloads, remaining = [], len(data)
    for piece in pieces:
        remaining -= len(piece)
        header = struct.pack("<IIIHIIIII", WMFC, 1, 0x10000, 0, 0, count, len(piece), remaining, total)
        payloads.append(header + piece)
    return payloads


def red_square(dc):
    dc.select_object(dc.create_brush(0, RED, 0))
    dc.rectangle(4, 4, 28, 28)


def wmf(steps, checksum=0):
    """Record ``steps``, then make the WMF words sum to ``checksum``.

    GetWinMetaFileBits stores in the first comment's Checksum field the value
    that makes the 16-bit sum of every WORD of the metafile zero.
    """
    dc = Recorder()
    for step in steps:
        if isinstance(step, bytes):
            dc.escape(MFCOMMENT, step)
        else:
            step(dc)
    data = bytearray(dc.to_bytes())
    marker = struct.pack("<I", WMFC)
    position = data.find(marker)
    if position >= 0:
        struct.pack_into("<H", data, position + 12, 0)
        total = sum(struct.unpack(f"<{len(data) // 2}H", data)) & 0xFFFF
        struct.pack_into("<H", data, position + 12, (checksum - total) & 0xFFFF)
    return bytes(data)


def _cases():
    single, multiple = emf(), emf(20000)
    one, many = chunks(single), chunks(multiple)
    gap = lambda dc: dc.set_background_mode(1)  # noqa: E731
    return {
        "comments-then-drawing": wmf([*one, red_square]),
        "drawing-then-comments": wmf([red_square, *one]),
        "comments-only": wmf(one),
        "multiple-chunks": wmf([*many, red_square]),
        "bad-checksum": wmf([*one, red_square], checksum=1),
        "missing-chunk": wmf([*chunks(multiple, count=len(many))[:-1], red_square]),
        "interrupted-chunks": wmf([many[0], gap, *many[1:], red_square]),
        "short-total": wmf([*chunks(single, total=len(single) + 4), red_square]),
        "not-an-emf": wmf([*chunks(b"\0" * len(single)), red_square]),
    }


CASES = _cases()
EMBEDDED = {"multiple-chunks": emf(20000), "missing-chunk": emf(20000), "interrupted-chunks": emf(20000)}


def embedded(name):
    """The EMF a case embeds."""
    return EMBEDDED.get(name, emf())
