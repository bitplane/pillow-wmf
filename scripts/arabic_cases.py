"""Controlled Arabic runs the language pack shapes, in the Arabic marker face.

Each row is Windows-1256 text drawn with ExtTextOut in ``arabic.ttf``
(``arabic_font.py``), whose glyphs are markers: bars with their own spans
and advances, so the pixels show which contextual form, ligature or mark
was drawn and where. The runs carry no explicit advances.
"""

from pillow_wmf import Font, Recorder

FAMILY = "Pillow WMF Arabic"
ARABIC = 178
ALEF, BEH, LAM, HEH, TATWEEL, FATHA, COMMA = b"\xc7", b"\xc8", b"\xe1", b"\xe5", b"\xdc", b"\xf3", b"\xa1"
ZWNJ, ZWJ = b"\x9d", b"\x9e"
FORMS = (BEH * 3, BEH + ALEF, LAM + ALEF, BEH + LAM + ALEF)
MARKS = (BEH + FATHA + BEH, LAM + FATHA + ALEF, BEH + ZWJ + b"A", BEH + ZWNJ + BEH)
JOINING = (HEH + BEH + HEH, BEH + TATWEEL + BEH, BEH + COMMA + BEH, ALEF + FATHA)
MIXED = (b"A " + BEH * 2, BEH * 2 + b"A", BEH + b" 12", b"1" + BEH)
NUMBERS = (BEH + b"1+2", b"1%" + BEH, b"A1" + BEH, b"1 " + BEH)


def _recorder(height=-24):
    r = Recorder()
    r.set_background_mode(1)
    r.set_background_color(0x99CCFF)
    r.select_object(
        r.create_font(
            Font(face_name=FAMILY.encode().ljust(32, b"\0"), charset=ARABIC, height=height, weight=400, quality=3)
        )
    )
    return r


def _rows(r, rows, options, alignment, x, spacing=30):
    """Draw each run, marking its reference point and any current position it leaves."""
    r.set_text_alignment(alignment)
    for row, text in enumerate(rows):
        y = 30 + row * spacing
        if alignment & 1:
            r.move_to(x, y)
        r.ext_text_out(x, y, text, options=options)
        r.set_pixel(x, y + 2, 0x0000FF)
        if alignment & 1:
            r.line_to(x, y + 10)


def cases():
    for name, rows, options, alignment, layout, background in (
        ("arabic-forms", FORMS, 0, 24, 0, False),
        ("arabic-forms-rtl-right", FORMS, 0x80, 26, 0, False),
        ("arabic-marks", MARKS, 0, 24, 0, False),
        ("arabic-joining-centre", JOINING, 0, 30, 0, False),
        ("arabic-mixed", MIXED, 0, 24, 0, False),
        ("arabic-mixed-rtl", MIXED, 0x80, 24, 0, False),
        ("arabic-mixed-update", MIXED, 0, 25, 0, False),
        ("arabic-numbers", NUMBERS, 0, 24, 0, False),
        ("arabic-numbers-rtl-opaque", NUMBERS, 0x80, 24, 0, True),
        ("arabic-mixed-mirrored", MIXED, 0, 24, 1, False),
        ("arabic-forms-fifths", FORMS, 0, 24, 2, False),
        ("arabic-mixed-fifths-right", MIXED, 0, 26, 2, False),
    ):
        r = _recorder()
        x = 108 if alignment & 6 == 2 else 64 if alignment & 6 == 6 else 12
        spacing = 37 if layout == 2 else 30
        if layout == 2:
            # A page scaled by four fifths.
            r.set_map_mode(8)
            r.set_window_extent(160, 160)
            r.set_viewport_extent(128, 128)
            layout, x = 0, x * 5 // 4
        r.set_layout(layout)
        if background:
            r.set_background_mode(2)
        _rows(r, rows, options, alignment, x, spacing)
        yield name, r


__all__ = ["FAMILY", "cases"]
