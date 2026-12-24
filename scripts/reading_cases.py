"""Controlled right-to-left reading runs in a TrueType face.

The language pack lays out runs that read right to left: neutrals in a run
read against the DC's mirroring, and Hebrew. Each glyph of the face is a
marker: a bar a pixel or less wide at its origin, with its own vertical span,
so the pixels show where each glyph lies and which it is. The advances repeat
the layout font's: 600 units for A, ``|``, 1, ``(`` and alef, 450 for B, 2,
``)`` and bet, 300 for the space.
"""

from io import BytesIO

from verbatim_recorder import EagerRecorder as Recorder

from pillow_wmf import Font

FAMILY = "Pillow WMF Reading"
RASTER_FAMILY = "Pillow WMF Raster"
HEBREW = 177
# Each glyph's character, advance and the bottom and top of its bar.
GLYPHS = {
    "space": (" ", 300, None),
    "A": ("A", 600, (0, 700)),
    "B": ("B", 450, (-200, 450)),
    "bar": ("|", 600, (100, 800)),
    "one": ("1", 600, (0, 300)),
    "two": ("2", 450, (300, 600)),
    "parenleft": ("(", 600, (450, 800)),
    "parenright": (")", 450, (-200, 150)),
    "alef": ("\u05d0", 600, (200, 550)),
    "bet": ("\u05d1", 450, (-100, 250)),
}
BAR = 40


def font_bytes():
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    builder = FontBuilder(1000, isTTF=True)
    names = [".notdef", *GLYPHS]
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap({ord(character): name for name, (character, _, _) in GLYPHS.items()})
    glyphs, metrics = {}, {".notdef": (500, 0)}
    pen = TTGlyphPen(None)
    for x, y in ((0, 0), (0, 500), (400, 500), (400, 0)):
        (pen.lineTo if x or y else pen.moveTo)((x, y))
    pen.closePath()
    glyphs[".notdef"] = pen.glyph()
    for name, (_, advance, span) in GLYPHS.items():
        pen = TTGlyphPen(None)
        if span:
            bottom, top = span
            pen.moveTo((0, bottom))
            pen.lineTo((0, top))
            pen.lineTo((BAR, top))
            pen.lineTo((BAR, bottom))
            pen.closePath()
        glyphs[name] = pen.glyph()
        metrics[name] = (advance, 0)
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=800, descent=-200, lineGap=100)
    builder.setupNameTable(
        {
            "familyName": FAMILY,
            "styleName": "Regular",
            "uniqueFontIdentifier": "PillowWMFReading-Regular-1",
            "fullName": FAMILY,
            "psName": "PillowWMFReading-Regular",
            "version": "Version 1.000",
            "licenseDescription": "Original test geometry dedicated to the public domain under CC0 1.0.",
            "licenseInfoURL": "https://creativecommons.org/publicdomain/zero/1.0/",
        }
    )
    # Windows-1252 and Windows-1255 (Hebrew).
    builder.setupOS2(
        sTypoAscender=800,
        sTypoDescender=-200,
        sTypoLineGap=100,
        usWinAscent=900,
        usWinDescent=300,
        fsType=0,
        fsSelection=0x40,
        ulCodePageRange1=1 | 1 << 5,
        ulCodePageRange2=0,
    )
    builder.setupPost()
    builder.font["head"].created = builder.font["head"].modified = 3786912000
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


def _recorder(charset=0, height=-24, family=FAMILY, weight=400, italic=0):
    r = Recorder()
    r.set_background_mode(1)
    r.set_background_color(0x99CCFF)
    r.select_object(
        r.create_font(
            Font(
                face_name=family.encode().ljust(32, b"\0"),
                charset=charset,
                height=height,
                weight=weight,
                italic=italic,
                quality=3,
            )
        )
    )
    return r


def _rows(r, rows, options=0x80, alignment=24, x=20, spacing=32, stagger=0):
    """Draw each (text, advances) row, marking its reference point and any current position it leaves.

    ``stagger`` moves each row's reference point that many logical units
    further right than the row before.
    """
    r.set_text_alignment(alignment)
    for row, (text, advances) in enumerate(rows):
        y = 30 + row * spacing
        x += stagger if row else 0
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
# Runs in two and three parts, and alone, with leads before glyphs read right to left.
PARTS = (
    (b"A|", (13, 22)),
    (b"|A", (19, 23)),
    (b"A||", (17, 25, 22)),
    (b"|AB|", (28, 16, 15, 24)),
    (b"A| |", (30, 25, 40, 17)),
    (b"AB||", (20, 18, 30, 26)),
)
# Runs of neutrals alone, read right to left in one part.
LONE = ((b"||", ()), (b"| |", ()), (b"|||", ()))
# Runs Uniscribe places in several items: letters around separators and
# neutrals, neutrals of two classes, and a number.
ITEMS = ((b"A|B", ()), (b"| .|", ()), (b"AB.A|", ()), (b"12.3 |", ()))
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
    for name, natural in (("reading-scaled-parts-dx", False), ("reading-scaled-parts-natural", True)):
        r = _recorder()
        r.set_map_mode(8)
        r.set_window_extent(192, 192)
        r.set_viewport_extent(128, 128)
        rows = tuple((text, () if natural else advances) for text, advances in PARTS)
        _rows(r, rows, 0x80, 24, 31, spacing=26, stagger=1)
        yield name, r
    yield from scaled_cases()
    yield from raster_cases()


def scaled_cases():
    """Natural runs in the reading face on pages scaled by four fifths, eight elevenths and four sevenths."""
    natural = tuple((text, ()) for text, _ in NEUTRALS)
    parts = tuple((text, ()) for text, _ in PARTS)
    for name, rows, alignment, window, weight in (
        ("reading-fifths-natural", natural, 24, 160, 400),
        ("reading-fifths-natural-right", natural, 26, 160, 400),
        ("reading-fifths-lone", LONE, 24, 160, 400),
        ("reading-fifths-bold-natural", natural, 24, 160, 700),
        ("reading-fifths-parts-natural", parts, 24, 160, 400),
        ("reading-elevenths-natural", natural, 24, 176, 400),
        ("reading-sevenths-natural-centre", natural, 30, 224, 400),
        ("reading-sevenths-parts-natural", parts, 24, 224, 400),
    ):
        r = _recorder(weight=weight)
        r.set_map_mode(8)
        r.set_window_extent(window, window)
        r.set_viewport_extent(128, 128)
        x = 100 if alignment & 6 == 2 else 64 if alignment & 6 == 6 else 20
        if rows is parts:
            _rows(r, rows, 0x80, alignment, 31 * window // 128, spacing=26, stagger=1)
        else:
            _rows(r, rows, 0x80, alignment, x * window // 128, spacing=32 * window // 128)
        yield name, r


def raster_cases():
    """The neutral runs in the raster face's 14 pixel strike, whose glyphs are A, B, ``|``, the space and a box."""
    natural = tuple((text, ()) for text, _ in NEUTRALS)
    for name, rows, options, alignment, layout, weight, italic in (
        ("reading-raster-natural", natural, 0x80, 24, 0, 400, 0),
        ("reading-raster-dx", NEUTRALS, 0x80, 24, 0, 400, 0),
        ("reading-raster-dx-right", NEUTRALS, 0x80, 26, 0, 400, 0),
        ("reading-raster-natural-centre", natural, 0x80, 30, 0, 400, 0),
        ("reading-raster-update-right", NEUTRALS, 0x80, 27, 0, 400, 0),
        ("reading-raster-update-left", natural, 0x80, 25, 0, 400, 0),
        ("reading-raster-mirrored-dx-centre", NEUTRALS, 0, 30, 1, 400, 0),
        ("reading-raster-mirrored-natural", natural, 0, 24, 1, 400, 0),
        ("reading-raster-bold-natural", natural, 0x80, 24, 0, 700, 0),
        ("reading-raster-scaled-dx-centre", NEUTRALS, 0x80, 30, 2, 400, 0),
        ("reading-raster-scaled-natural", natural, 0x80, 24, 2, 400, 0),
        ("reading-raster-scaled-bold-natural", natural, 0x80, 24, 2, 700, 0),
        ("reading-raster-scaled-lone", LONE, 0x80, 24, 2, 400, 0),
        ("reading-raster-fifths-natural", natural, 0x80, 24, 3, 400, 0),
        ("reading-raster-scaled-natural-centre", natural, 0x80, 30, 2, 400, 0),
        ("reading-raster-fifths-natural-right", natural, 0x80, 26, 3, 400, 0),
        ("reading-raster-italic-natural", natural, 0x80, 24, 0, 400, 1),
        ("reading-raster-italic-dx", NEUTRALS, 0x80, 24, 0, 400, 1),
        ("reading-raster-italic-natural-centre", natural, 0x80, 30, 0, 400, 1),
        ("reading-raster-scaled-italic-natural", natural, 0x80, 24, 2, 400, 1),
        ("reading-raster-scaled-bold-italic-natural", natural, 0x80, 24, 2, 700, 1),
        ("reading-raster-scaled-italic-lone", LONE, 0x80, 24, 2, 400, 1),
        ("reading-raster-fifths-italic-natural-right", natural, 0x80, 26, 3, 400, 1),
        ("reading-raster-scaled-items", ITEMS, 0x80, 24, 2, 400, 0),
        ("reading-raster-fifths-items-right", ITEMS, 0x80, 26, 3, 400, 0),
    ):
        r = _recorder(height=14, family=RASTER_FAMILY, weight=weight, italic=italic)
        x = 100 if alignment & 6 == 2 else 64 if alignment & 6 == 6 else 20
        if layout in (2, 3):
            # A page scaled by two thirds, or by four fifths.
            window = 192 if layout == 2 else 160
            r.set_map_mode(8)
            r.set_window_extent(window, window)
            r.set_viewport_extent(128, 128)
            layout, x = 0, x * window // 128
        r.set_layout(layout)
        _rows(r, rows, options, alignment, x)
        yield name, r


__all__ = ["FAMILY", "cases", "font_bytes"]
