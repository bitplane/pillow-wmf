"""Text in stock fonts, and with no font selected, on pages that scale, mirror, turn and slant.

The test fonts have the names of the faces that the stock fonts ask for, so
both renderers draw outlines, which follow the page like any font's.
"""

from emf_feature_fixtures import ext_text_w
from verbatim_recorder import EagerRecorder as Recorder

from pillow_wmf.emf import Metafile, fixed

STOCK_OBJECT = 0x80000000
# A row's stock font, or None for the font a DC starts with, the graphics mode it was recorded in, and its colour.
ROWS = ((None, 1, 0xFFFF00), (10, 2, 0xFF00FF), (11, 1, 0x00FFFF), (12, 2, 0xC0C0C0))
# A column's world transform, but for its translation, and where in a cell of 32 pixels its text starts.
COLUMNS = (
    ((1.25, 0.0, 0.0, 1.5), (2, 4)),
    ((-1.25, 0.0, 0.0, 1.5), (30, 4)),
    ((0.0, 1.25, -1.5, 0.0), (28, 2)),
    ((0.75, 0.5, -0.5, 1.0), (10, 2)),
)
# The window extents of the WMF's quarters, over a viewport of 128 pixels: at, above and below its size, and mirrored.
WINDOWS = ((128, 128), (64, 80), (-80, 160), (100, -64))


def emf_cases():
    records = []
    for row, (stock, mode, color) in enumerate(ROWS):
        if stock is not None:
            records.append(fixed.SelectObject(STOCK_OBJECT | stock))
        records.append(fixed.SetBkColor(color))
        for column, (world, (x, y)) in enumerate(COLUMNS):
            records.append(fixed.SetWorldTransform(*world, 32.0 * column + x, 32.0 * row + y))
            records.append(ext_text_w(None, 0, 0, "AB", mode=mode))
    yield "emf-stock-fonts", Metafile.build(records, frame=(0, 0, 3387, 3383))


def wmf_cases():
    r = Recorder()
    r.set_map_mode(8)
    r.set_background_color(0xFFFF00)
    for index, extent in enumerate(WINDOWS):
        r.set_window_extent(*extent)
        r.set_viewport_extent(128, 128)
        r.set_viewport_origin(4 + 64 * (index % 2), 4 + 64 * (index // 2))
        r.text_out(0, 0, b"AB")
    yield "text-without-font", r
