"""Opaque ClearType cells of upright text whose last glyph's ink reaches past its advance.

Each cell is a run in ``test/fonts/reach.ttf``, ending in a bar whose ink
reaches past its advance by a known number of 1/64 pixels. Opaque text is
drawn in the colour of its background, so each cell shows only its length.

``whole`` draws one bar per cell at 16 pixels to the em under MM_TEXT, one
cell for each reach the font has. ``page`` draws a blank of 1, 3, 5 or 7
pixels before the bar, or none, at the same em under a page scale of 4/5;
the blank's advance lands between logical units, so the bar's origin
within the run's logical extent lies between pixels. ``world`` draws such
runs under a GM_ADVANCED transform that scales by 3/2 across and 3/4 down.
"""

import struct

from emf_feature_fixtures import ext_text_w
from reach_font import FAMILY, REACH, letter

from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.emf.objects import LogFont
from pillow_wmf.mapping import REFERENCE_DEVICE

MM_ANISOTROPIC = 8
CLEARTYPE = 5
TA_BASELINE = 24
OPAQUE = 2
GM_ADVANCED = 2
COLORS = (0x0000FF, 0x00FF00, 0xFF0000)
# Blanks before the bar on the page and world sheets, and the bars' reaches.
PAGE = ((0, 1, 3, 5, 7), (0, 8, 16, 32, 56, 64, 72))
WORLD = ((0, 1, 3, 5), (0, 8, 22, 43, 64, 86))


def font(height):
    name = FAMILY.encode("utf-16-le").ljust(64, b"\0")
    logfont = LogFont(height=-height, weight=400, quality=CLEARTYPE, face_name=name)
    extension = bytes(256) + struct.pack("<II", 0x08007664, 0)
    return [variable.ExtCreateFontIndirectW(1, logfont, extension), fixed.SelectObject(1)]


def cell(number, x, y, run, mode=1):
    color = COLORS[number % 3]
    return [fixed.SetTextColor(color), fixed.SetBkColor(color), ext_text_w(None, x, y, run, mode=mode)]


def whole():
    """A bar of each reach, ten pixels apart."""
    records = [fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(TA_BASELINE), *font(16)]
    for index, reach in enumerate(REACH):
        row, column = divmod(index, 12)
        records += cell(row + column, 2 + 10 * column, 15 + 18 * row, letter(reach))
    return records


def blanks(width):
    return str(width) if width else ""


def page():
    """Rows by the blank before the bar, columns by its reach, at a page scale of 4/5."""
    records = [
        fixed.SetBkMode(OPAQUE),
        fixed.SetTextAlign(TA_BASELINE),
        fixed.SetMapMode(MM_ANISOTROPIC),
        fixed.SetWindowExtEx(5, 5),
        fixed.SetViewportExtEx(4, 4),
        *font(20),
    ]
    widths, reaches = PAGE
    for row, width in enumerate(widths):
        for column, reach in enumerate(reaches):
            # Device pixels 16 apart across and 20 down, in logical units.
            x, y = (4 + 16 * column) * 5 // 4, (16 + 20 * row) * 5 // 4
            records += cell(row + column, x, y, blanks(width) + letter(reach))
    return records


def world():
    """Rows by the blank before the bar, columns by its reach, scaled by 3/2 across and 3/4 down."""
    records = [
        fixed.SetBkMode(OPAQUE),
        fixed.SetTextAlign(TA_BASELINE),
        fixed.SetWorldTransform(1.5, 0.0, 0.0, 0.75, 0.0, 0.0),
        *font(16),
    ]
    widths, reaches = WORLD
    for row, width in enumerate(widths):
        for column, reach in enumerate(reaches):
            # Device pixels 21 apart across and 21 down, in logical units.
            x, y = 2 + 14 * column, 20 + 28 * row
            records += cell(row + column, x, y, blanks(width) + letter(reach), mode=GM_ADVANCED)
    return records


def cases():
    pixels, millimetres = REFERENCE_DEVICE.pixels, REFERENCE_DEVICE.millimetres
    frame = (0, 0, *(round(128 * size * 100 / count) for size, count in zip(millimetres, pixels, strict=True)))
    for name, records in (("whole", whole()), ("page", page()), ("world", world())):
        yield f"emf-text-cleartype-reach-{name}", Metafile.build(records, frame=frame, device=REFERENCE_DEVICE)
