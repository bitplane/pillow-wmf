"""Controlled Arabic runs the language pack shapes, in the Arabic marker face.

Each row is Windows-1256 text drawn with ExtTextOut in ``arabic.ttf``
(``arabic_font.py``), whose glyphs are markers: bars with their own spans
and advances, so the pixels show which contextual form, ligature or mark
was drawn and where. The first cases carry no explicit advances. The spaced
ones do: the language pack stretches Arabic words to them with kashidas.
Others turn the run, underline it, set character and break extra, or draw in
the face whose GPOS table joins, kerns and places marks.
"""

from verbatim_recorder import EagerRecorder as Recorder

from pillow_wmf import Font

FAMILY = "Pillow WMF Arabic"
MARKS_FAMILY = "Pillow WMF Arabic Marks"
ARABIC = 178
ALEF, BEH, LAM, HEH, TATWEEL, FATHA, COMMA = b"\xc7", b"\xc8", b"\xe1", b"\xe5", b"\xdc", b"\xf3", b"\xa1"
ZWNJ, ZWJ = b"\x9d", b"\x9e"
FORMS = (BEH * 3, BEH + ALEF, LAM + ALEF, BEH + LAM + ALEF)
MARKS = (BEH + FATHA + BEH, LAM + FATHA + ALEF, BEH + ZWJ + b"A", BEH + ZWNJ + BEH)
JOINING = (HEH + BEH + HEH, BEH + TATWEEL + BEH, BEH + COMMA + BEH, ALEF + FATHA)
MIXED = (b"A " + BEH * 2, BEH * 2 + b"A", BEH + b" 12", b"1" + BEH)
NUMBERS = (BEH + b"1+2", b"1%" + BEH, b"A1" + BEH, b"1 " + BEH)
KASRA, SHADDA = b"\xf6", b"\xf8"
# Rows of explicit advances: kashidas before one letter or several, at a
# space, and round a lam-alef ligature.
SPACED = (
    (BEH * 3, (19, 18, 17)),
    (HEH + BEH + b" " + BEH * 2, (17, 16, 9, 19, 21)),
    (BEH + b" " + BEH, (20, 25, 18)),
    (BEH + LAM + ALEF + HEH, (14, 16, 15, 23)),
)
# Too little room for a kashida, less than none, marks, and a lone letter.
TIGHT = (
    (BEH * 3, (11, 11, 10)),
    (BEH + HEH + b" " + ALEF, (8, 9, 5, 6)),
    (BEH + FATHA + BEH + FATHA + ALEF, (20, 3, 18, 2, 16)),
    (BEH, (30,)),
)
SPACED_MIXED = (
    (b"A" + BEH * 2, (18, 19, 18)),
    (BEH * 2 + b" 12", (19, 18, 9, 14, 13)),
    (b"1+2" + BEH + ALEF, (13, 12, 15, 18, 20)),
    (b"A " + BEH + b" " + BEH, (18, 8, 16, 14, 16)),
)
PLACED = (
    HEH * 3,
    BEH + SHADDA + FATHA + LAM + FATHA + ALEF + KASRA,
    BEH + ALEF + BEH + COMMA + BEH,
    HEH * 2 + KASRA + BEH + FATHA + SHADDA,
)


def _recorder(height=-24, face=FAMILY, **fields):
    r = Recorder()
    r.set_background_mode(1)
    r.set_background_color(0x99CCFF)
    r.select_object(
        r.create_font(
            Font(
                **{
                    "face_name": face.encode().ljust(32, b"\0"),
                    "charset": ARABIC,
                    "height": height,
                    "weight": 400,
                    "quality": 3,
                }
                | fields
            )
        )
    )
    return r


def _rows(r, rows, options, alignment, x, spacing=30):
    """Draw each run, marking its reference point and any current position it leaves.

    A row is a run's text, or the text and its explicit advances.
    """
    r.set_text_alignment(alignment)
    for row, text in enumerate(rows):
        text, advances = text if isinstance(text, tuple) else (text, ())
        y = 30 + row * spacing
        if alignment & 1:
            r.move_to(x, y)
        r.ext_text_out(x, y, text, options=options, advances=advances)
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
        ("arabic-spaced", SPACED, 0, 24, 0, False),
        ("arabic-spaced-rtl-update", SPACED, 0x80, 27, 0, False),
        ("arabic-spaced-fifths-centre", SPACED, 0, 30, 2, False),
        ("arabic-spaced-tight-opaque", TIGHT, 0, 24, 0, True),
        ("arabic-spaced-mixed", SPACED_MIXED, 0, 24, 0, False),
        ("arabic-spaced-mixed-rtl-opaque", SPACED_MIXED, 0x80, 24, 0, True),
        ("arabic-spaced-mixed-fifths-right", SPACED_MIXED, 0, 26, 2, False),
        ("arabic-spaced-mixed-mirrored", SPACED_MIXED, 0, 24, 1, False),
        ("arabic-numbers-local", NUMBERS, 0x400, 24, 0, False),
        ("arabic-placed", PLACED, 0, 24, 0, False),
        ("arabic-placed-fifths-right", PLACED, 0, 26, 2, False),
    ):
        r = _recorder(face=MARKS_FAMILY if rows is PLACED else FAMILY)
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
    # A placed run keeps its marks and joins as kashidas stretch it.
    r = _recorder(face=MARKS_FAMILY)
    spaced = tuple((text, tuple(13 if code < 0xF0 else 2 for code in text)) for text in PLACED)
    _rows(r, spaced, 0, 24, 12)
    yield "arabic-placed-spaced", r
    for name, escapement, rows in (
        ("arabic-turned", 300, (BEH * 3, SPACED[0], b"A " + BEH * 2)),
        ("arabic-turned-quarter", 900, (BEH * 3, SPACED[0], b"A " + BEH * 2)),
        ("arabic-turned-spaced", 3300, (SPACED[3], SPACED_MIXED[0], SPACED_MIXED[1])),
    ):
        # At this size no slanted edge lies within a 64th of a pixel centre.
        r = _recorder(height=-27 if escapement == 300 else -24, escapement=escapement, orientation=escapement)
        r.set_text_alignment(24)
        r.set_background_mode(1 + (escapement == 3300))
        for row, text in enumerate(rows):
            text, advances = text if isinstance(text, tuple) else (text, ())
            x, y = (30 + 35 * row, 115) if escapement == 900 else (14, (60 if escapement == 300 else 20) + 30 * row)
            r.ext_text_out(x, y, text, advances=advances)
            r.set_pixel(x, y + 2, 0x0000FF)
        yield name, r
    r = _recorder(underline=1)
    _rows(r, (MIXED[0], MIXED[3], SPACED[0], SPACED_MIXED[1]), 0, 24, 12)
    yield "arabic-underlined", r
    r = _recorder(strikeout=1)
    r.set_background_mode(2)
    _rows(r, (BEH * 3, SPACED_MIXED[0]), 0, 30, 64)
    yield "arabic-struck-opaque-centre", r
    r = _recorder()
    # Break extra reaches only the items GDI measures; character extra keeps
    # the run from the language pack.
    r.set_text_justification(2, 12)
    _rows(r, (b"A " + BEH + b" " + BEH, b"A A" + BEH), 0, 24, 12)
    r.set_text_justification(0, 0)
    r.set_text_character_extra(3)
    _rows(r, (BEH * 3,), 0, 24, 12 + 70)
    yield "arabic-extra", r


__all__ = ["FAMILY", "cases"]
