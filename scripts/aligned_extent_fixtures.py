"""Runs without advances aligned right or centred under scales that leave their reference points between pixels.

The same cells are drawn by a WMF and by GM_COMPATIBLE EMF records. Each run
is placed so that the rules for where an aligned run starts disagree: from the
rounded reference point, by the run's logical extent in whole pixels or by its
device advance, or from the precise point, by its logical extent or half of it.
Above 1, a logical unit's device extent and the device advance can round apart.
The face is the layout font of ``test_font.py``, without smoothing.
"""

import struct

from emf_feature_fixtures import ext_text_w
from verbatim_recorder import EagerRecorder as Recorder

from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.emf.objects import LogFont
from pillow_wmf.mapping import REFERENCE_DEVICE
from pillow_wmf.wmf.objects import Font

FACE = "Pillow WMF Test"
TA_RIGHT, TA_CENTER, TA_BASELINE = 2, 6, 24
# The window's extents and font height, then for each alignment the runs and their logical x.
SCALES = {
    "wmf": (
        ((51, 51), -6, ("A", "AB", "AA", "B"), (12, 24, 38, 50), (3, 20, 32, 44)),
        ((80, 51), -6, ("A", "BB", "AA", "B"), (18, 38, 59, 78), (9, 31, 49, 70)),
    ),
    "emf": (
        ((51, 51), -6, ("A", "AB", "AA", "B"), (12, 24, 38, 50), (3, 20, 32, 44)),
        ((80, 51), -6, ("A", "AB", "AA", "B"), (18, 39, 58, 78), (11, 29, 49, 69)),
    ),
}


def rows(kind):
    """(window, font height, alignment, runs, logical x, device y) for each row, top down."""
    row = 0
    for window, em, runs, right, centre in SCALES[kind]:
        for alignment, xs in ((TA_RIGHT, right), (TA_RIGHT | TA_BASELINE, right), (TA_CENTER, centre)):
            # Rows 21 pixels apart; a baseline 14 pixels below the row's top.
            top = 2 + 21 * row + (14 if alignment & TA_BASELINE else 0)
            yield window, em, alignment, runs, xs, top
            row += 1


def wmf():
    recorder = Recorder()
    recorder.set_map_mode(8)
    recorder.set_viewport_extent(128, 128)
    recorder.set_background_mode(1)
    for (width, height), em, alignment, runs, xs, top in rows("wmf"):
        recorder.set_window_extent(width, height)
        recorder.set_text_alignment(alignment)
        recorder.select_object(
            recorder.create_font(
                Font(height=em, width=0, weight=400, quality=3, face_name=FACE.encode().ljust(32, b"\0"))
            )
        )
        for run, x in zip(runs, xs, strict=True):
            recorder.text_out(x, top * height // 128, run.encode())
    return recorder


def emf():
    face = FACE.encode("utf-16-le").ljust(64, b"\0")
    records = [fixed.SetMapMode(8), fixed.SetViewportExtEx(128, 128), fixed.SetBkMode(1)]
    for slot, ((width, height), em, alignment, runs, xs, top) in enumerate(rows("emf"), 1):
        logfont = LogFont(height=em, weight=400, quality=3, face_name=face)
        records += [
            fixed.SetWindowExtEx(width, height),
            fixed.SetTextAlign(alignment),
            variable.ExtCreateFontIndirectW(slot, logfont, bytes(256) + struct.pack("<II", 0x08007664, 0)),
            fixed.SelectObject(slot),
        ]
        records += [ext_text_w(None, x, top * height // 128, run) for run, x in zip(runs, xs, strict=True)]
    pixels, millimetres = REFERENCE_DEVICE.pixels, REFERENCE_DEVICE.millimetres
    # The frame of 128 reference pixels each way plays them one to one.
    frame = (0, 0, *(round(128 * size * 100 / count) for size, count in zip(millimetres, pixels, strict=True)))
    return Metafile.build(records, frame=frame, device=REFERENCE_DEVICE)


def cases():
    yield "emf-text-aligned-extents", emf()
