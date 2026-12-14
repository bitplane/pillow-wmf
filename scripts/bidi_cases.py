"""Bidirectional runs beyond letters, numbers and neutrals.

Control and formatting characters, mirrored characters, double-byte text,
transforms and turned vector text, read both ways by the language pack in the
controlled marker faces of ``reading_cases.py`` and ``bidi_font.py``. Byte
text is Windows-1255: 0x81 is a control character, 0xE0 and 0xE1 are alef and
bet, 0xFD and 0xFE the marks LRM and RLM.
"""

import runpy
from pathlib import Path

from pillow_wmf.emf import fixed
from pillow_wmf.wmf.objects import Font

READING = runpy.run_path(str(Path(__file__).with_name("reading_cases.py")))
BIDI = runpy.run_path(str(Path(__file__).with_name("bidi_font.py")))
READING_FAMILY, HEBREW = READING["FAMILY"], READING["HEBREW"]
FAMILY, RASTER_FAMILY, VECTOR_FAMILY = BIDI["FAMILY"], BIDI["RASTER_FAMILY"], BIDI["VECTOR_FAMILY"]
RTL = 0x80

# Control characters between neutrals and letters of either direction.
CONTROLS = (
    (b"A\n|B|", (17, 9, 23, 15, 26)),
    (b"|\x81A\t|", (21, 7, 18, 12, 25)),
    (b"\xe0\r\xe1 A|", (24, 11, 16, 8, 19, 22)),
)
HEBREW_CONTROLS = (
    (b"\xe0\n\xe1|", (24, 9, 17, 21)),
    (b"A\xe0\x81\xe1", (16, 25, 6, 20)),
    (b"1\t2\xe0|", (15, 10, 14, 23, 18)),
)
# LRM and RLM, alone and around brackets.
FORMATS = (
    (b"\xe0|\xfdA", (22, 17, 8, 19)),
    (b"A|\xfe|B", (18, 21, 10, 16, 24)),
    (b"\xfe(A)|", (7, 20, 17, 15, 22)),
)
# A bracket pair around mixed text, and separators that join numbers alone.
LEVELS = (
    (b"\xe01,2|", (21, 16, 9, 14, 19)),
    (b"\xe01,,2", (21, 16, 9, 11, 14)),
    (b"A(\xe0B)\xe1", (17, 19, 22, 15, 16, 20)),
)
BRACKETS = (
    (b"A(|)", (17, 12, 14, 19)),
    (b"(A|B", (13, 18, 10, 16)),
    (b"\xe0(B)1", (19, 14, 16, 11, 20)),
)
# Runs beside each other at one level: a raster-like face draws each western
# run alone, one with OpenType scripts all that lie side by side together.
PARTS = ((b"|\n|A", ()), (b"|AB|", ()), (b"|A||B|A", ()))


def _rows(r, rows, natural, options, alignment, x, spacing=32):
    READING["_rows"](r, tuple((text, () if natural else dx) for text, dx in rows), options, alignment, x, spacing)


def cases():
    """The WMF fixtures."""
    for name, family, rows, options in (
        ("controls", READING_FAMILY, CONTROLS, RTL),
        ("controls-left", READING_FAMILY, HEBREW_CONTROLS, 0),
        ("formats", READING_FAMILY, FORMATS, RTL),
        ("formats-left", READING_FAMILY, FORMATS, 0),
        ("levels", FAMILY, LEVELS, 0),
        ("brackets-raster", RASTER_FAMILY, BRACKETS, RTL),
        ("brackets-vector", VECTOR_FAMILY, BRACKETS, RTL),
    ):
        for mode in ("natural", "dx"):
            r = READING["_recorder"](HEBREW, 14 if family == RASTER_FAMILY else -24, family)
            _rows(r, rows, mode == "natural", options, 24, 16)
            yield f"bidi-{name}-{mode}", r
    for name, family, alignment in (
        ("parts-characters", READING_FAMILY, 24),
        ("parts-characters-right", READING_FAMILY, 26),
        ("parts-glyphs", FAMILY, 24),
        ("parts-glyphs-right", FAMILY, 26),
    ):
        # A page scaled by eight elevenths shows how the parts round.
        r = READING["_recorder"](HEBREW, -24, family)
        r.set_map_mode(8)
        r.set_window_extent(176, 176)
        r.set_viewport_extent(128, 128)
        _rows(r, PARTS, True, RTL, alignment, 137 if alignment & 2 else 27, 44)
        yield f"bidi-{name}", r
    for mode in ("natural", "dx"):
        # Double-byte text, whose advances count bytes.
        r = READING["_recorder"](128, -24, "Pillow WMF CP932")
        rows = (
            ("A\u3042 B".encode("cp932"), (14, 9, 8, 12, 17)),
            ("\u4e00 A ".encode("cp932"), (11, 13, 10, 18, 9)),
            (" A\u3042".encode("cp932"), (12, 19, 8, 14)),
        )
        _rows(r, rows, mode == "natural", RTL, 24, 16)
        yield f"bidi-double-byte-{mode}", r
    for mode in ("natural", "dx"):
        # Vector glyphs turned apart from the run.
        r = READING["_recorder"](HEBREW, 32, VECTOR_FAMILY)
        font = Font(
            face_name=VECTOR_FAMILY.encode().ljust(32, b"\0"),
            charset=HEBREW,
            height=32,
            weight=400,
            escapement=300,
            orientation=750,
        )
        r.select_object(r.create_font(font))
        for y, options, text, dx in (
            (64, 0, b"A\xe0\xe1|1", (22, 25, 16, 14, 20)),
            (96, RTL, b"\xe0(A|", (24, 12, 21, 17)),
            (124, 0, b"A|B", (25, 12, 22)),
        ):
            r.ext_text_out(8, y, text, options=options, advances=dx if mode == "dx" else ())
            r.set_pixel(8, y, 0x0000FF)
        yield f"bidi-vector-turned-{mode}", r


def probe_cases():
    """Runs whose glyphs may come from a fallback face: probed, not kept as fixtures.

    A character whose mirrored partner the face lacks, control characters
    without a glyph, and one with a glyph of its own.
    """
    for family in (READING_FAMILY, FAMILY):
        for options in (0, RTL):
            r = READING["_recorder"](HEBREW, -24, family)
            rows = ((b"A<|", ()), (b"\xe0\x01|", ()), (b"|\x7f\x02A", ()), (b"A\x1f|", ()))
            _rows(r, rows, True, options, 24, 16, 28)
            yield f"{'reading' if family == READING_FAMILY else 'bidi'}-{'right' if options else 'left'}", r


def unicode_text(text, draw_font):
    """An EMF drawing of characters no code page here holds; ``text`` is the EMF fixtures' ``ext_text_w``."""

    def draw(d):
        d.add(fixed.SetBkMode(1), fixed.SetTextAlign(24))
        draw_font(d, -d.u(16), FAMILY, charset=HEBREW)
        rows = (
            ("\u2208A\u2211|", (20, 17, 25, 18)),
            ("A\u200d|\u2060\u220b", (18, 6, 21, 9, 16)),
            ("\u202bA|\u202c B", (5, 19, 22, 7, 9, 15)),
            ("A\u0300|\u0300\u05d0", (19, 8, 20, 6, 23)),
        )
        for row, (string, advances) in enumerate(rows):
            y = d.u(22 + 30 * row)
            for column, (options, steps) in enumerate(((RTL, ()), (0, ()), (RTL, advances))):
                x = d.u((2, 46, 88)[column])
                if steps:
                    # The third column is narrower.
                    steps = tuple(d.u(step // 2) for step in steps)
                d.add(text(d, x, y, string, options=options, advances=steps, mode=2, scales=(0.0, 0.0)))
                d.add(fixed.SetPixelV(x, y + 2, 0x0000FF))

    return draw


def transforms(text, draw_font, family, height, matrices):
    """Runs the language pack reorders, drawn in parts under world transforms."""

    def draw(d):
        d.add(fixed.SetBkMode(1))
        draw_font(d, height if height > 0 else -d.u(-height), family, charset=HEBREW)
        brackets = family == RASTER_FAMILY
        runs = (
            ("A|\u05d0" if not brackets else "A(\u05d0", RTL, (24, 14, 19)),
            ("\u05d1A| ", 0, (17, 20, 13, 9)),
        )
        for row, (matrix, x, y) in enumerate(matrices):
            d.add(fixed.SetWorldTransform(*matrix, float(d.u(x)), float(d.u(y))))
            for index, (string, options, advances) in enumerate(runs):
                for column, steps in enumerate(((), advances)):
                    d.add(fixed.SetTextAlign((24, 26, 30)[(row + column) % 3]))
                    place = d.u(30 + 46 * column), d.u(18 * index)
                    steps = tuple(d.u(step * 3 // 4) for step in steps)
                    d.add(text(d, *place, string, options=options, advances=steps, mode=2, scales=(0.0, 0.0)))
            d.add(fixed.ModifyWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1))

    return draw


ROTATIONS = (
    ((0.95, 0.25, -0.25, 0.95), 18, 16),
    ((1.0, 0.0, 0.5, 1.0), 10, 74),
    ((-1.0, 0.0, 0.0, 1.0), 120, 106),
)
QUARTERS = (
    ((0.0, 1.0, -1.0, 0.0), 40, 14),
    ((0.0, -1.0, 1.0, 0.0), 84, 114),
)


def emf_features(text, draw_font):
    """``(name, draw, extents)`` rows for the EMF feature fixtures."""
    return (
        ("bidi-unicode", unicode_text(text, draw_font), (128,)),
        ("bidi-transforms", transforms(text, draw_font, READING_FAMILY, -14, ROTATIONS), (128, 51)),
        ("bidi-raster-turned", transforms(text, draw_font, RASTER_FAMILY, 14, QUARTERS), (128,)),
    )
