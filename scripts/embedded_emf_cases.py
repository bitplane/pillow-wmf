"""WMFs carrying an enhanced metafile in META_ESCAPE_ENHANCED_METAFILE comments.

The outer WMF fills a red square; the embedded EMF fills a blue ellipse on a
64x64 reference-pixel frame, so playing either representation, or both, is
visible in the pixels. Variants damage the comment sequence, its checksum or
its position relative to drawing. ``native`` reproduces what GetWinMetaFileBits
writes for the embedded EMF with an MM_ANISOTROPIC reference DC.
"""

import struct

from verbatim_recorder import EagerRecorder as Recorder

from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.mapping import REFERENCE_DEVICE

SIZE = 64
CHUNK = 8192
MFCOMMENT = 0x000F
WMFC = 0x43464D57
RED, BLUE = 0x0000FF, 0xFF0000
LONG = 20000  # Comment padding that spreads the EMF over three chunks.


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


def native_records(dc):
    """The records GetWinMetaFileBits converts the embedded EMF to."""
    dc.set_map_mode(8)
    dc.set_window_origin(0, 0)
    dc.set_window_extent(64, 64)
    dc.select_object(dc.create_brush(0, BLUE, 0))
    dc.ellipse(8, 8, 57, 57)


def _record(steps):
    dc = Recorder(trace_calls=True)
    for step in steps:
        if isinstance(step, bytes):
            dc.escape(MFCOMMENT, step)
        else:
            step(dc)
    return dc


def wmf(steps, checksum=0):
    """Record ``steps`` with the first comment's Checksum making the words sum to ``checksum``.

    GetWinMetaFileBits stores the value that makes the 16-bit sum of every
    WORD of the metafile zero.
    """
    steps = list(steps)
    data = _record(steps).to_bytes()
    first = next((i for i, step in enumerate(steps) if isinstance(step, bytes) and step[:4] == b"WMFC"), None)
    if first is None:
        return _record(steps)
    total = sum(struct.unpack(f"<{len(data) // 2}H", data)) & 0xFFFF
    payload = bytearray(steps[first])
    struct.pack_into("<H", payload, 12, (checksum - total) & 0xFFFF)
    steps[first] = bytes(payload)
    return _record(steps)


def cases():
    """(name, Recorder, embedded EMF) for every case."""
    short, long = emf(), emf(LONG)
    one, many = chunks(short), chunks(long)
    gap = lambda dc: dc.set_background_mode(1)  # noqa: E731
    yield "comments-then-drawing", wmf([*one, red_square]), short
    yield "drawing-then-comments", wmf([red_square, *one]), short
    yield "comments-only", wmf(one), short
    yield "multiple-chunks", wmf([*many, red_square]), long
    yield "bad-checksum", wmf([*one, red_square], checksum=1), short
    yield "missing-chunk", wmf([*chunks(long, count=len(many))[:-1], red_square]), long
    yield "interrupted-chunks", wmf([many[0], gap, *many[1:], red_square]), long
    yield "short-total", wmf([*chunks(short, total=len(short) + 4), red_square]), short
    yield "not-an-emf", wmf([*chunks(b"\0" * len(short)), red_square]), b"\0" * len(short)
    yield "native", wmf([*one, native_records]), short


# Compatibility fixtures: replacement across chunks, a fallback, and GDI's own layout.
FIXTURES = {"multiple-chunks", "drawing-then-comments", "native"}


def fixtures():
    for name, recorder, _ in cases():
        if name in FIXTURES:
            yield f"embedded-emf-{name}", recorder
