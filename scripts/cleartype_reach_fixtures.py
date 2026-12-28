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

``fine`` draws single bars at ems whose ink ends 4 to 8 sixty-fourths of a
pixel past the advance, and bars that do not reach past it. ``ahead`` draws
runs under the transform of ``world`` whose blanks' device advances map to
logical units past them, so that the bar's origin in the logical extent
lies after its device origin.

``shapes`` draws, a row for each shape of ``test/fonts/reach-shapes.ttf``,
single glyphs whose rightmost ink is a curve, a slant or a point. ``bold``
draws a bar of each reach in simulated bold, eleven pixels apart. ``turned``
draws them turned a quarter left, in the left three columns, and a quarter
right, in the right three, each run going up or down from its origin.
``turned-styles`` draws such bars, a column for each of simulated bold,
italic and bold italic.

``near`` draws, in rows, bars turned by a half, then bars of
``test/fonts/reach-near.ttf``, whose ink starts before their origins, turned
by a half and upright, and, in columns, those turned a quarter left and right.
``quarter`` draws, in columns, more of these at other ems.
``half-styles`` draws, in rows, bars turned by a half in simulated bold,
italic and bold italic, then bars starting before their origins in bold
and italic.
"""

import struct

from emf_feature_fixtures import TEXT_SCALES, ext_text_w
from reach_font import FAMILY, REACH, letter
from reach_near_font import FAMILY as NEAR_FAMILY
from reach_near_font import NEAR
from reach_near_font import letter as near_letter
from reach_shapes_font import FAMILY as SHAPES_FAMILY
from reach_shapes_font import SHAPES
from reach_shapes_font import letter as shape_letter

from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.emf.objects import LogFont
from pillow_wmf.mapping import REFERENCE_DEVICE, ReferenceDevice

MM_ANISOTROPIC = 8
CLEARTYPE = 5
TA_BASELINE = 24
OPAQUE = 2
GM_ADVANCED = 2
COLORS = (0x0000FF, 0x00FF00, 0xFF0000)
# Blanks before the bar on the page and world sheets, and the bars' reaches.
PAGE = ((0, 1, 3, 5, 7), (0, 8, 16, 32, 56, 64, 72))
WORLD = ((0, 1, 3, 5), (0, 8, 22, 43, 64, 86))
# The fine sheet's columns: for each em, the bars' reaches in its units,
# whose ink then ends that many sixty-fourths of a pixel past the advance:
# (12, 8) by 6, (16, 4) by 4, (16, 8) by 8, (20, 4) by 5, (24, 4) by 6,
# (28, 4) by 7 and (32, 4) by 8.
FINE = (((12, (0, 8)), (16, (4, 8)), (20, (0, 4))), ((24, (0, 4)), (28, (0, 4)), (32, (0, 4))))
# A device as many pixels to the millimetre across as down, whose frame of
# 3200 fills the picture, and records' font scales as large across as down:
# the fine sheet's ems are then exactly as wide as high.
SQUARE = ReferenceDevice((1280, 1024), (320, 256))
EQUAL = (25.0, 25.0)
# The ahead sheet's blanks before the bar, and the bars' reaches.
AHEAD = (("1", "11", "11111", "1111111"), (0, 8, 43, 64))
# The turned-styles sheet's columns: weight, italic and the bars' reaches.
# Italic shears the bar's top 217.6 units along the run.
STYLES = (
    (700, 0, (0, 1, 4, 8, 32, 64, 65, 72)),
    (400, 1, (0, 4, 8, 43, 44, 64, 107, 108)),
    (700, 1, (0, 4, 8, 43, 44, 64, 107, 108)),
)
# The reaches of the bars turned by a half.
HALF = (-8, 0, 1, 4, 8, 32, 64, 65, 72, 128)
# The half-styles sheet's rows: weight, italic, and the bars' reaches or,
# from the face whose ink starts before the origin, how far before.
HALF_STYLES = (
    (700, 0, (0, 1, 4, 8, 64, 65, 72, 128)),
    (400, 1, (0, 8, 43, 44, 64, 107, 108, 128)),
    (700, 1, (0, 8, 43, 44, 64, 107, 108, 128)),
)
HALF_NEAR = ((700, 0, (1, 5, 6, 64, 65, 70)), (400, 1, (1, 5, 6, 64, 65, 70)))

# The quarter sheet's ems, the bars' reaches and whether that is before their origins.
QUARTER = (
    *(
        (em, start, True)
        for em, start in (
            (14, 6),
            (17, 5),
            (11, 8),
            (15, 6),
            (12, 8),
            (16, 70),
            (17, 6),
            (13, 8),
            (14, 8),
            (15, 8),
            (16, 8),
            (17, 8),
            (16, 6),
        )
    ),
    *(
        (em, reach, False)
        for em, reach in (
            (16, 4),
            (15, 22),
            (13, 65),
            (14, 43),
            (9, 96),
            (15, 24),
            (10, 63),
            (17, -8),
            (12, 96),
            (12, 11),
            (10, 65),
        )
    ),
)


def font(height, slot=1, *, family=FAMILY, weight=400, italic=0, escapement=0):
    name = family.encode("utf-16-le").ljust(64, b"\0")
    logfont = LogFont(
        height=-height,
        escapement=escapement,
        orientation=escapement,
        weight=weight,
        italic=italic,
        quality=CLEARTYPE,
        face_name=name,
    )
    extension = bytes(256) + struct.pack("<II", 0x08007664, 0)
    return [variable.ExtCreateFontIndirectW(slot, logfont, extension), fixed.SelectObject(slot)]


def cell(number, x, y, run, mode=1, scales=TEXT_SCALES):
    color = COLORS[number % 3]
    return [fixed.SetTextColor(color), fixed.SetBkColor(color), ext_text_w(None, x, y, run, mode=mode, scales=scales)]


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


def fine():
    """Two columns of ems, each a row of single bars, under MM_TEXT."""
    records = [fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(TA_BASELINE)]
    slot = 0
    for half, rows in enumerate(FINE):
        top = 2
        for em, reaches in rows:
            slot += 1
            records += font(em, slot)
            for column, reach in enumerate(reaches):
                # The baseline lies 13/16 of the em below the cell's top.
                x, y = 2 + 64 * half + 16 * column, top + em * 13 // 16
                records += cell(slot + column, x, y, letter(reach), scales=EQUAL)
            top += em + 4
    return records


def ahead():
    """Rows by the blanks before the bar, columns by its reach, scaled by 3/2 across and 3/4 down."""
    records = [
        fixed.SetBkMode(OPAQUE),
        fixed.SetTextAlign(TA_BASELINE),
        fixed.SetWorldTransform(1.5, 0.0, 0.0, 0.75, 0.0, 0.0),
        *font(16),
    ]
    runs, reaches = AHEAD
    for row, run in enumerate(runs):
        for column, reach in enumerate(reaches):
            # Device pixels 30 apart across and 21 down, in logical units.
            x, y = 2 + 20 * column, 20 + 28 * row
            records += cell(row + column, x, y, run + letter(reach), mode=GM_ADVANCED, scales=EQUAL)
    return records


def shapes():
    """A row for each shape, a glyph of each reach ten pixels apart."""
    records = [fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(TA_BASELINE), *font(16, family=SHAPES_FAMILY)]
    for row, (shape, reaches) in enumerate(SHAPES.items()):
        for column, reach in enumerate(reaches):
            records += cell(row + column, 2 + 10 * column, 15 + 18 * row, shape_letter(shape, reach))
    return records


def bold():
    """A bar of each reach in simulated bold, eleven pixels apart."""
    records = [fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(TA_BASELINE), *font(16, weight=700)]
    for index, reach in enumerate(REACH):
        row, column = divmod(index, 11)
        records += cell(row + column, 2 + 11 * column, 15 + 18 * row, letter(reach))
    return records


def turned():
    """A bar of each reach turned a quarter left, going up, then a quarter right, going down."""
    records = [fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(TA_BASELINE)]
    for half, escapement in enumerate((900, 2700)):
        records += font(16, half + 1, escapement=escapement)
        for index, reach in enumerate(REACH):
            column, row = divmod(index, 9)
            # Cells 20 pixels across, a pixel apart.
            x = 15 + 21 * column if half == 0 else 68 + 21 * column
            y = 9 + 14 * row if half == 0 else 2 + 14 * row
            records += cell(row + column, x, y, letter(reach))
    return records


def turned_styles():
    """Columns of bars turned a quarter left, going up, then right, going down, in bold, italic and both."""
    records = [fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(TA_BASELINE)]
    slot = 0
    for half, escapement in enumerate((900, 2700)):
        for column, (weight, italic, reaches) in enumerate(STYLES):
            slot += 1
            records += font(16, slot, weight=weight, italic=italic, escapement=escapement)
            for row, reach in enumerate(reaches):
                # Cells 20 pixels across, a pixel apart, and up to 12 along the run.
                x = 15 + 21 * column if half == 0 else 68 + 21 * column
                y = 12 + 15 * row if half == 0 else 2 + 15 * row
                records += cell(row + column, x, y, letter(reach))
    return records


def near():
    """Rows of bars turned by a half, and of bars starting before their origins, turned by a half and upright.

    Below, columns of the latter turned a quarter left, going up, and right, going down.
    """
    records = [fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(TA_BASELINE), *font(16, 1, escapement=1800)]
    for column, reach in enumerate(HALF):
        # Each run goes left from its origin, its ascent below the baseline.
        records += cell(column, 10 + 12 * column, 4, letter(reach))
    records += font(16, 2, family=NEAR_FAMILY, escapement=1800)
    for column, start in enumerate(NEAR):
        records += cell(column + 1, 10 + 12 * column, 24, near_letter(start))
    records += font(16, 3, family=NEAR_FAMILY)
    for column, start in enumerate(NEAR):
        records += cell(column + 2, 4 + 12 * column, 54, near_letter(start))
    for half, escapement in enumerate((900, 2700)):
        records += font(16, 4 + half, family=NEAR_FAMILY, escapement=escapement)
        for index, start in enumerate(NEAR):
            column, row = divmod(index, 5)
            x = 15 + 21 * column if half == 0 else 68 + 21 * column
            y = 66 + 12 * row if half == 0 else 64 + 12 * row
            records += cell(row + column, x, y, near_letter(start))
    return records


def quarter():
    """Bars turned a quarter left, going up, then right, going down, whose ink just covers a pixel's first sample or not."""
    records = [fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(TA_BASELINE)]
    slot = 0
    for half, escapement in enumerate((900, 2700)):
        for index, (em, amount, starts) in enumerate(QUARTER):
            slot += 1
            family, name = (NEAR_FAMILY, near_letter) if starts else (FAMILY, letter)
            records += font(em, slot, family=family, escapement=escapement)
            column, row = divmod(index, 8)
            x = 17 + 21 * column if half == 0 else 68 + 21 * column
            y = 12 + 16 * row if half == 0 else 3 + 16 * row
            records += cell(row + column, x, y, name(amount))
    return records


def half_styles():
    """Rows of bars turned by a half in simulated styles, each run going left from its origin."""
    records = [fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(TA_BASELINE)]
    rows = [(FAMILY, *row, letter) for row in HALF_STYLES] + [(NEAR_FAMILY, *row, near_letter) for row in HALF_NEAR]
    for row, (family, weight, italic, values, name) in enumerate(rows):
        records += font(16, row + 1, family=family, weight=weight, italic=italic, escapement=1800)
        for column, value in enumerate(values):
            # The ascent lies below the baseline; cells up to 13 pixels across.
            records += cell(row + column, 13 + 15 * column, 4 + 21 * row, name(value))
    return records


def cases():
    pixels, millimetres = REFERENCE_DEVICE.pixels, REFERENCE_DEVICE.millimetres
    frame = (0, 0, *(round(128 * size * 100 / count) for size, count in zip(millimetres, pixels, strict=True)))
    sheets = ("whole", whole()), ("page", page()), ("world", world())
    sheets += ("shapes", shapes()), ("bold", bold()), ("turned", turned())
    sheets += ("turned-styles", turned_styles()), ("near", near()), ("half-styles", half_styles())
    sheets += (("quarter", quarter()),)
    for name, records in sheets:
        yield f"emf-text-cleartype-reach-{name}", Metafile.build(records, frame=frame, device=REFERENCE_DEVICE)
    for name, records in (("fine", fine()), ("ahead", ahead())):
        yield f"emf-text-cleartype-reach-{name}", Metafile.build(records, frame=(0, 0, 3200, 3200), device=SQUARE)
