"""Text in ``test/fonts/composite.ttf``, whose letters place a comb or a post by known offsets.

The device has square pixels and the records' font scales are equal, so each
em is as wide as it is high. At 20 pixels to the em a tenth of a pixel is 5
units: A to J place the comb 10 pixels and that many tenths right and up, a
to j the same without rounding to the grid, K to T and k to t 5 pixels and
tenths left and down.

``offsets-*`` draw those letters without smoothing at an em of 16, 20 and 26
pixels. ``kinds`` draws, at 20, the scaled comb with each way of scaling
its offset, a dot placed by matching points, two combs, composites of
composites and a composite with its comb's metrics. ``turned`` and
``oblique`` turn the offset sheet's letters by a quarter and an eighth;
``wide`` stretches them with a requested width in both graphics modes.
``gray`` and ``cleartype`` draw posts that reach past their advance in the
colour of their opaque cells, which then show where the ink ends.
``styles`` draws simulated bold and italic in the qualities that mean ClearType,
``slanted`` italic in the others, and ClearType in other directions.
``emfplus-composite`` draws the letters with ``DrawDriverString`` and
``DrawString``, grid-fitted and not, ``emfplus-composite-smoothed`` with
``DrawDriverString`` in gray, grid-fitted and not, and in ClearType.
"""

import struct
import sys
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from composite_font import FAMILY
from emf_feature_fixtures import ext_text_w

from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.emf.objects import LogFont
from pillow_wmf.mapping import ReferenceDevice

NONANTIALIASED, ANTIALIASED, CLEARTYPE = 3, 4, 5
TA_BASELINE = 24
TRANSPARENT, OPAQUE = 1, 2
GM_COMPATIBLE, GM_ADVANCED = 1, 2
COLORS = (0x0000FF, 0x00FF00, 0xFF0000)
# Square pixels, 4 to the millimetre, and a frame of 32 millimetres that fills 128 of them.
SQUARE = ReferenceDevice((1280, 1024), (320, 256))
EQUAL = (25.0, 25.0)
# Rounded and not, right and up, then left and down.
SETS = ("ABCDEFGHIJ", "abcdefghij", "KLMNOPQRST", "klmnopqrst")


def font(slot, height, *, width=0, escapement=0, quality=NONANTIALIASED, weight=400, italic=0):
    face = FAMILY.encode("utf-16-le").ljust(64, b"\0")
    logfont = LogFont(
        height=-height,
        width=width,
        escapement=escapement,
        orientation=escapement,
        weight=weight,
        italic=italic,
        quality=quality,
        face_name=face,
    )
    extension = bytes(256) + struct.pack("<II", 0x08007664, 0)
    return [variable.ExtCreateFontIndirectW(slot, logfont, extension), fixed.SelectObject(slot)]


def text(x, y, run, mode=GM_COMPATIBLE):
    return ext_text_w(None, x, y, run, mode=mode, scales=EQUAL)


def ink(*records):
    """Black text over nothing, on its baseline."""
    return [fixed.SetBkMode(TRANSPARENT), fixed.SetTextAlign(TA_BASELINE), fixed.SetTextColor(0), *records]


def rows(em, sets, *, top, pitch, x=2):
    """Each set in runs as long as fit on a row; the sets placing the comb left start 6 pixels further right."""
    per_row = (124 - x) // em
    records, y = [], top
    for letters in sets:
        start = x + 6 * (letters[0] in "Kk")
        for at in range(0, len(letters), per_row):
            records.append(text(start, y, letters[at : at + per_row]))
            y += pitch
    return records


def offsets(em):
    """Each set in rows; at 26 pixels to the em only the rounded ones fit."""
    sets = SETS if em < 26 else SETS[::2]
    return ink(*font(1, em), *rows(em, sets, top=em // 2 + 2, pitch=em // 2 + 3 if em < 26 else 17))


def kinds():
    """Rows: the scaled combs U to Y; the dot matched with and without rounding; two combs and the composites of
    composites; the comb with its own metrics, then the plain comb, twice."""
    return ink(
        *font(1, 20),
        text(2, 12, "UVWXY"),
        text(2, 26, "Zz"),
        text(46, 26, "0"),
        text(2, 40, "123"),
        text(2, 54, "44|44|"),
    )


def turned():
    """Each set going up in two runs of five, a column each."""
    records = font(1, 20, escapement=900)
    for column, run in enumerate(letters[at : at + 5] for letters in SETS for at in (0, 5)):
        records.append(text(14 + 14 * column, 121, run))
    return ink(*records)


def oblique():
    """The rounded and unrounded sets going up to the right, each in two runs of five."""
    records = font(1, 20, escapement=450)
    for row, run in enumerate(("ABCDE", "abcde", "FGHIJ", "fghij")):
        records.append(text(4 + 14 * row, 82 + 14 * row, run))
    return ink(*records)


def wide():
    """Rows: the rounded and unrounded sets 7 pixels wide in GM_COMPATIBLE, then 13 wide in GM_ADVANCED."""
    records = [*font(1, 20, width=7)]
    y = 12
    for letters in SETS[:2]:
        for at in (0, 5):
            records.append(text(2, y, letters[at : at + 5]))
            y += 12
    records += font(2, 20, width=13)
    for letters in SETS[:2]:
        for at in (0, 4, 8):
            records.append(text(2, y, letters[at : at + 4], mode=GM_ADVANCED))
            y += 12
    return ink(*records)


def reaches(quality):
    """A row for each tenth, a column for each kind of post: one in each cell, opaque in the colour of its ink."""
    records = [fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(TA_BASELINE), *font(1, 20, quality=quality)]
    for row in range(10):
        for column in range(5):
            color = COLORS[(row + column) % 3]
            records += fixed.SetTextColor(color), fixed.SetBkColor(color)
            records.append(text(2 + 24 * column, 11 + 12 * row, chr(0xC0 + 5 * row + column)))
    return records


def styles():
    """A row for each of plain, italic, bold and bold italic in default, proof and ClearType quality."""
    records, slot = [], 0
    for row, (weight, italic) in enumerate(((400, 0), (400, 1), (700, 0), (700, 1))):
        for column, quality in enumerate((0, 2, CLEARTYPE)):
            slot += 1
            records += font(slot, 20, quality=quality, weight=weight, italic=italic)
            for line, run in enumerate(("BM", "d1")):
                records.append(text(1 + 42 * column, 14 + 32 * row + 15 * line, run))
    return ink(*records)


def slanted():
    """Italic, bilevel then gray, and ClearType upside down; going up, plain and italic; and a diagonal."""
    letters = "BMd1"
    return ink(
        *font(1, 20, italic=1),
        text(2, 14, letters),
        *font(2, 20, quality=ANTIALIASED, italic=1),
        text(2, 30, letters),
        *font(3, 20, quality=CLEARTYPE, escapement=1800),
        text(126, 36, letters),
        *font(4, 20, quality=CLEARTYPE, escapement=900),
        text(14, 124, letters),
        *font(5, 20, quality=CLEARTYPE, escapement=900, italic=1),
        text(34, 124, letters),
        *font(6, 20, quality=CLEARTYPE, escapement=450),
        text(56, 124, letters),
    )


def emfplus():
    """Rows by hint: the rounded and unrounded sets with DrawDriverString, then CDEc with DrawString, unclipped."""
    from emfplus_fixtures import picture
    from emfplus_text_fixtures import BLACK, FITTED, UNFITTED, Sheet

    from pillow_wmf.emfplus.constants import StringFormatFlag
    from pillow_wmf.emfplus.drawing import DrawString
    from pillow_wmf.emfplus.objects import StringFormat

    sheet = Sheet()
    layout = sheet.define(60, StringFormat(flags=StringFormatFlag.NO_CLIP))
    y = 11
    for hint in (UNFITTED, FITTED):
        sheet.hint(hint)
        for letters in SETS[:2]:
            for at in (0, 5):
                sheet.text(letters[at : at + 5], (2, y), 20.0, family=FAMILY)
                y += 11
        # The first baseline lies the ascent, 10 pixels, below the top.
        font = sheet.font(20.0, family=FAMILY)
        sheet.add(DrawString(BLACK, layout, (2, y - 10, 124, 12), "CDEc", font=font, color_brush=True))
        y += 13
    return picture(sheet)


def emfplus_smoothed():
    """The rounded and unrounded sets for each hint."""
    from emfplus_fixtures import picture
    from emfplus_text_fixtures import CLEAR, SMOOTH, Sheet

    from pillow_wmf.emfplus.constants import TextRenderingHint

    sheet = Sheet()
    y = 11
    for hint in (SMOOTH, TextRenderingHint.ANTIALIAS_GRID_FIT, CLEAR):
        sheet.hint(hint)
        for letters in SETS[:2]:
            for at in (0, 5):
                sheet.text(letters[at : at + 5], (2, y), 20.0, family=FAMILY)
                y += 10
    return picture(sheet)


def cases():
    sheets = {f"offsets-{em}": offsets(em) for em in (16, 20, 26)}
    sheets |= {
        "kinds": kinds(),
        "turned": turned(),
        "oblique": oblique(),
        "wide": wide(),
        "styles": styles(),
        "slanted": slanted(),
    }
    sheets |= {"gray": reaches(ANTIALIASED), "cleartype": reaches(CLEARTYPE)}
    for name, records in sheets.items():
        yield f"emf-composite-{name}", Metafile.build(records, frame=(0, 0, 3200, 3200), device=SQUARE)
    yield "emfplus-composite", emfplus()
    yield "emfplus-composite-smoothed", emfplus_smoothed()
