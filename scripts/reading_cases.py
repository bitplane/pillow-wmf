"""Controlled right-to-left reading runs in a TrueType face.

The language pack lays out runs that read right to left: neutrals in a run
read against the DC's mirroring, and Hebrew. The face maps the neutral ``|``,
the digits 1 and 2, the brackets and the Hebrew letters alef and bet onto the
layout font's asymmetric A and B outlines, so a glyph's placement within its
cell, its direction and a mirrored bracket show.
"""

from io import BytesIO
from pathlib import Path

from fontTools.ttLib import TTFont

from pillow_wmf import Font, Recorder

FAMILY = "Pillow WMF Reading"
HEBREW = 177


def font_bytes():
    with TTFont(Path(__file__).resolve().parents[1] / "test/fonts/layout.ttf", recalcTimestamp=False) as font:
        for record in font["name"].names:
            if record.nameID in (1, 4, 6):
                name = FAMILY.replace(" ", "") if record.nameID == 6 else FAMILY
                record.string = name.encode(record.getEncoding())
        for table in font["cmap"].tables:
            table.cmap.update({ord("|"): "A", ord("1"): "A", ord("2"): "B", ord("("): "A", ord(")"): "B"})
            table.cmap.update({0x05D0: "A", 0x05D1: "B"})
        # Windows-1252 and Windows-1255 (Hebrew).
        font["OS/2"].ulCodePageRange1 = 1 | 1 << 5
        output = BytesIO()
        font.save(output)
        return output.getvalue()


def _recorder(charset=0, height=-24):
    r = Recorder()
    r.set_background_mode(1)
    r.set_background_color(0x99CCFF)
    r.select_object(
        r.create_font(
            Font(face_name=FAMILY.encode().ljust(32, b"\0"), charset=charset, height=height, weight=400, quality=3)
        )
    )
    return r


def _rows(r, rows, options=0x80, alignment=24, x=20):
    """Draw each (text, advances) row, marking its reference point and any current position it leaves."""
    r.set_text_alignment(alignment)
    for row, (text, advances) in enumerate(rows):
        y = 30 + row * 32
        if alignment & 1:
            r.move_to(x, y)
        r.ext_text_out(x, y, text, options=options, advances=advances)
        r.set_pixel(x, y + 2, 0x0000FF)
        if alignment & 1:
            r.line_to(x, y + 12)


NEUTRALS = (
    (b"AB||", (20, 18, 30, 26)),
    (b"|AB|", (28, 16, 15, 24)),
    (b"A| |", (30, 25, 40, 17)),
)
HEBREW_TEXT = (
    (b"\xe0\xe1A", (26, 21, 18)),
    (b"A\xe1\xe0|", (19, 30, 24, 22)),
    (b"\xe1 \xe0", (24, 12, 27)),
)
NUMBERS = (
    (b"\xe012\xe1", (21, 17, 15, 25)),
    (b"A \xe0 21", (16, 6, 19, 9, 18, 23)),
    (b"\xe1(\xe0)", (17, 20, 23, 19)),
)


def cases():
    for name, rows, options, alignment, layout, charset, background in (
        ("reading-neutrals-natural", tuple((t, ()) for t, _ in NEUTRALS), 0x80, 24, 0, 0, False),
        ("reading-neutrals-dx", NEUTRALS, 0x80, 24, 0, 0, False),
        ("reading-neutrals-dx-right", NEUTRALS, 0x80, 26, 0, 0, False),
        ("reading-neutrals-dx-centre", NEUTRALS, 0x80, 30, 0, 0, False),
        ("reading-neutrals-dx-opaque", NEUTRALS, 0x80, 24, 0, 0, True),
        ("reading-mirrored-dx", NEUTRALS, 0, 24, 1, 0, False),
        ("reading-hebrew-natural", tuple((t, ()) for t, _ in HEBREW_TEXT), 0, 24, 0, HEBREW, False),
        ("reading-hebrew-dx", HEBREW_TEXT, 0, 24, 0, HEBREW, False),
        ("reading-hebrew-dx-rtl", HEBREW_TEXT, 0x80, 24, 0, HEBREW, False),
        ("reading-hebrew-dx-right", HEBREW_TEXT, 0x80, 26, 0, HEBREW, True),
        ("reading-hebrew-dx-mirrored", HEBREW_TEXT, 0, 24, 1, HEBREW, False),
        ("reading-mirrored-dx-centre", NEUTRALS, 0, 30, 1, 0, False),
        ("reading-mirrored-dx-right", NEUTRALS, 0, 26, 1, 0, False),
        ("reading-neutrals-natural-centre", tuple((t, ()) for t, _ in NEUTRALS), 0x80, 30, 0, 0, False),
        ("reading-neutrals-update-centre", NEUTRALS, 0x80, 31, 0, 0, False),
        ("reading-neutrals-update-right", NEUTRALS, 0x80, 27, 0, 0, False),
        ("reading-neutrals-update-left", NEUTRALS, 0x80, 25, 0, 0, False),
        ("reading-scaled-dx-centre", NEUTRALS, 0x80, 30, 2, 0, False),
        ("reading-scaled-dx-right", NEUTRALS, 0x80, 26, 2, 0, False),
        ("reading-scaled-natural-centre", tuple((t, ()) for t, _ in NEUTRALS), 0x80, 30, 2, 0, False),
        ("reading-numbers-natural", tuple((t, ()) for t, _ in NUMBERS), 0, 24, 0, HEBREW, False),
        ("reading-numbers-dx", NUMBERS, 0, 24, 0, HEBREW, False),
        ("reading-numbers-dx-rtl", NUMBERS, 0x80, 24, 0, HEBREW, False),
        ("reading-numbers-dx-mirrored-centre", NUMBERS, 0, 30, 1, HEBREW, False),
    ):
        r = _recorder(charset)
        if layout == 2:
            # A page scaled by two thirds.
            r.set_map_mode(8)
            r.set_window_extent(192, 192)
            r.set_viewport_extent(128, 128)
            layout = 0
        r.set_layout(layout)
        if background:
            r.set_background_mode(2)
        x = 100 if alignment & 6 == 2 else 64 if alignment & 6 == 6 else 20
        if name.startswith("reading-scaled"):
            x = x * 3 // 2
        _rows(r, rows, options, alignment, x)
        yield name, r


__all__ = ["FAMILY", "cases", "font_bytes"]
