"""Function words that WMF playback does not dispatch, one 8x8 cell per low byte.

Each undispatched record carries a polygon payload covering its cell, so any
effect is visible, and is followed by a dot showing that playback continued.
Dispatched low bytes leave their cells empty, except that 0x24 and 0x25 hold
polygons and polylines whose high byte is not 3. The cells of 0x26 and 0x27
are controls: the same points under the exact polygon and polyline words.
"""

from itertools import chain
from struct import pack

from verbatim_recorder import EagerRecorder as Recorder

from pillow_wmf.wmf.constants import RecordType
from pillow_wmf.wmf.records import UnknownRecord

HIGH_BYTES = (0x01, 0x05, 0xFF)
EXACT = {0x24: (0x00, 0x02, 0x05, 0xFF), 0x25: (0x00, 0x02, 0x05, 0xFF)}
CONTROLS = {0x26: Recorder.polygon, 0x27: Recorder.polyline}


def drawing():
    dispatched = {int(kind) & 0xFF for kind in RecordType} - {0}
    dc = Recorder()
    dc.select_object(dc.create_pen(0, 0, 0x0000FF))
    dc.select_object(dc.create_brush(0, 0xFFCC88, 0))
    for low in range(256):
        x, y = low % 16 * 8, low // 16 * 8
        points = ((x + 1, y + 1), (x + 6, y + 1), (x + 1, y + 6))
        words = ()
        if low in CONTROLS:
            CONTROLS[low](dc, points)
        elif low in EXACT:
            words = tuple(high << 8 | low for high in EXACT[low])
        elif low in dispatched:
            continue
        else:
            words = (HIGH_BYTES[low % len(HIGH_BYTES)] << 8 | low,)
        # These words have no checked GDI call, so they bypass the recorder.
        payload = pack("<H6h", len(points), *chain(*points))
        dc.records.extend(UnknownRecord(word, payload) for word in words)
        dc.set_pixel(x + 6, y + 6, 0)
    return dc
