"""Simulated italic of a western font with PostScript outlines, which slants less than that of TrueType ones."""

import struct

from cff_font import FAMILY
from emf_feature_fixtures import ext_text_w

from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.emf.objects import LogFont

FRAME = (0, 0, 3387, 3383)
PAPER = 0xC0E0F0, 0xF0D0C0
ALIASED, GRAY, CLEARTYPE = 3, 4, 5
BOLD, LINES = {"weight": 700}, {"underline": 1, "strikeout": 1}
# The em, angle, quality, other styles and text of each cell, and where in it the baseline begins.
LEVEL = (
    *((em, 0, ALIASED, {}, text, (4, 25)) for em in (20, 30) for text in "ABC"),
    (10, 0, ALIASED, {}, "ABC", (4, 25)),
    (20, 0, ALIASED, LINES, "A", (4, 25)),
)
SHEETS = {
    "level": LEVEL,
    "smooth": tuple(
        (em, 0, quality, style, text, (4, 25))
        for quality in (GRAY, CLEARTYPE)
        for em, style, text in ((10, {}, "AB"), (20, {}, "A"), (20, {}, "C"), (30, {}, "B"))
    ),
    "bold": tuple(
        (em, 0, quality, BOLD, text, (4, 25))
        for quality in (ALIASED, GRAY)
        for em, text in ((10, "A"), (20, "A"), (20, "C"), (30, "B"))
    ),
    "turned": tuple(
        (20, angle, ALIASED, style, text, place)
        for angle, place in ((900, (20, 28)), (1800, (28, 8)), (2700, (12, 4)))
        for style, text in (({}, "A"), ({}, "C"), (BOLD, "A"))
    ),
}


def cases():
    for name, cells in SHEETS.items():
        records = [fixed.SetBkMode(2), fixed.SetTextAlign(24)]
        for cell, (em, angle, quality, style, text, (x, y)) in enumerate(cells):
            row, column = divmod(cell, 4)
            face = FAMILY.encode("utf-16-le").ljust(64, b"\0")
            style = {"weight": 400, "italic": 1, "escapement": angle, "orientation": angle} | style
            logfont = LogFont(height=-em, charset=0, quality=quality, face_name=face, **style)
            extension = bytes(256) + struct.pack("<II", 0x08007664, 0)
            records += [
                variable.ExtCreateFontIndirectW(1, logfont, extension),
                fixed.SelectObject(1),
                fixed.SetBkColor(PAPER[(row + column) % 2]),
                ext_text_w(None, 32 * column + x, 32 * row + y, text),
                fixed.SelectObject(0x8000000D),
                fixed.DeleteObject(1),
            ]
        yield f"emf-postscript-italic-{name}", Metafile.build(records, frame=FRAME)
