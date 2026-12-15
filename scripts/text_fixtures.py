"""Compact controlled-font regressions for horizontal text layout."""

import runpy
from pathlib import Path

from pillow_wmf import Recorder
from pillow_wmf.wmf.objects import Font


def cases():
    utf8 = runpy.run_path(str(Path(__file__).with_name("utf8_cases.py")))
    for name, recorder in utf8["cases"]():
        if name in {"utf8-natural", "utf8-dx"}:
            yield name, recorder
    yield from runpy.run_path(str(Path(__file__).with_name("reading_cases.py")))["cases"]()
    yield from runpy.run_path(str(Path(__file__).with_name("arabic_cases.py")))["cases"]()
    yield from runpy.run_path(str(Path(__file__).with_name("bidi_cases.py")))["cases"]()
    environment = runpy.run_path(str(Path(__file__).with_name("environment_cases.py")))
    yield from environment["cases"]()
    yield from runpy.run_path(str(Path(__file__).with_name("charset_cases.py")))["cases"]()
    yield from runpy.run_path(str(Path(__file__).with_name("raster_limit_cases.py")))["cases"]()
    dbcs = runpy.run_path(str(Path(__file__).with_name("dbcs_cases.py")))
    yield from dbcs["extended_cases"]()
    for name, recorder in dbcs["spacing_cases"]():
        if name == "dbcs-spacing-run-10-2":
            yield name, recorder
    for name, recorder in dbcs["cases"]():
        if name in {"cp932-natural", "cp932-split", "cp932-pdy"}:
            yield name, recorder
    # Keep the original native probe input unchanged when promoting it.
    namespace = runpy.run_path(str(Path(__file__).with_name("text_probe_cases.py")))
    yield "text-em-height", next(namespace["cases"]())[1]

    recorder = Recorder()
    recorder.select_object(
        recorder.create_font(Font(height=-12, weight=400, quality=3, face_name=b"Pillow WMF Test".ljust(32, b"\0")))
    )
    recorder.set_text_color(0xAA2200)
    recorder.set_background_color(0xAADDEE)
    for row, vertical in enumerate((0, 8, 24)):
        for column, horizontal in enumerate((0, 2, 6)):
            x, y = 18 + column * 43, 17 + row * 33
            recorder.save_dc()
            recorder.set_text_alignment(horizontal | vertical)
            recorder.intersect_clip_rect(x - 10, y - 10, x + 13, y + 11)
            recorder.ext_text_out(
                x,
                y,
                b"A B",
                options=(0, 4, 6)[column],
                rectangle=(x - 8, y - 8, x + 12, y + 8) if column else None,
                advances=(9, 3, 7),
            )
            recorder.restore_dc(-1)
    # ROP2 does not choose text's foreground composition; a clipped call must
    # not leave its ETO rectangle installed as the next operation's DC clip.
    recorder.set_rop2(7)
    recorder.set_text_alignment(24)
    recorder.set_background_mode(1)
    recorder.text_out(7, 122, b"ABA")
    recorder.set_background_color(0x22CC55)
    recorder.ext_text_out(0, 0, b"", options=2, rectangle=(110, 110, 123, 122))
    yield "text-layout-and-clip", recorder

    yield "text-minimum-em", minimum_em()
    yield "text-scaled-positions", scaled_positions()
    yield "text-gray-positions", gray_positions()
    yield "text-cleartype-alignment", cleartype_alignment()
    yield "text-cleartype-placement-probe", cleartype_placement_probe()
    yield "text-aligned-extents", runpy.run_path(str(Path(__file__).with_name("aligned_extent_fixtures.py")))["wmf"]()

    namespace = runpy.run_path(str(Path(__file__).with_name("text_layout_cases.py")))
    promoted = {
        "layout-cell21-PillowWMFTest": "text-cell-height",
        "layout-scaled-spacing-PillowWMFTest": "text-scaled-spacing",
    }
    for name, _, recorder in namespace["cases"]():
        if name in promoted:
            yield promoted[name], recorder

    for name, family, charsets, sample in (
        ("text-codepages", b"Pillow WMF Encoding", (0, 204), b"\xe9\x80\xc6 A B"),
        ("text-symbols", b"Pillow WMF Symbols", (1, 2), b"AB \x80\xe9\xff"),
    ):
        recorder = Recorder()
        recorder.set_background_mode(1)
        recorder.set_text_alignment(24)
        for row, charset in enumerate(charsets):
            recorder.select_object(
                recorder.create_font(
                    Font(height=-16, weight=400, quality=3, charset=charset, face_name=family.ljust(32, b"\0"))
                )
            )
            recorder.text_out(5, 20 + row * 60, sample)
            recorder.ext_text_out(5, 40 + row * 60, sample, advances=tuple(13 + i % 2 for i in range(len(sample))))
            recorder.set_text_justification(sample.count(b" "), 9)
            recorder.text_out(5, 58 + row * 60, sample)
            recorder.set_text_justification(0, 0)
        yield name, recorder

    recorder = Recorder()
    recorder.select_object(
        recorder.create_font(Font(height=-16, weight=400, quality=3, face_name=b"Pillow WMF Encoding".ljust(32, b"\0")))
    )
    recorder.set_background_mode(1)
    recorder.set_text_alignment(24)
    for row, control in enumerate((b"\t", b"\n", b"\r")):
        recorder.text_out(5, 18 + row * 40, b"A" + control + b"B")
        recorder.ext_text_out(5, 35 + row * 40, b"A" + control + b"B", advances=(17, 19, 23))
    yield "text-blank-controls", recorder


def minimum_em():
    """Text squashed below the font driver's 2 pixel em, which it enlarges, and to glyphs too narrow to draw."""
    recorder = Recorder()
    recorder.set_map_mode(8)
    recorder.set_viewport_extent(128, 128)
    recorder.set_text_color(0xAA2200)
    recorder.set_background_color(0xAADDEE)
    regular, bold, both = {}, {"weight": 700}, {"weight": 700, "italic": 1}
    # (window width and height, font height and width, styles, background mode)
    rows = (
        ((160, 12000), -24, 0, (regular, bold, both), 2),  # A quarter of a pixel.
        ((160, 6000), 24, 0, (regular, bold, both), 2),
        ((128, 128), -1, 0, (regular, bold, both), 2),
        ((128, 12000), -24, 1, (regular, bold, both), 2),  # An explicit width is enlarged too.
        ((128, 2060), -24, 6, (regular, bold, both), 2),  # Either side of 1.5 pixels.
        ((128, 2030), -24, 6, (regular, bold, both), 2),
        ((32000, 128), -12, 40, (regular, bold, both), 1),  # Under half a pixel wide: blank.
        ((32000, 128), -12, 100, (regular, bold, both), 1),
        ((32000, 12000), -24, 40, (regular, bold, both), 1),  # Wide enough once enlarged.
        ((128, 12000), -24, 1, ({"underline": 1}, {"strikeout": 1}, {"underline": 1, "strikeout": 1}), 2),
    )
    for row, ((width, height), em, average, styles, mode) in enumerate(rows):
        recorder.set_window_extent(width, height)
        recorder.set_background_mode(mode)
        for column, style in enumerate(styles):
            fields = {"weight": 400, "quality": 3, "face_name": b"Pillow WMF Test".ljust(32, b"\0")} | style
            recorder.select_object(recorder.create_font(Font(height=em, width=average, **fields)))
            recorder.text_out((2 + 42 * column) * width // 128, (2 + 12 * row) * height // 128, b"AB A")
    return recorder


# The layout font and its copies that differ only in what says they are hinted (``test_font.py``).
HINTING_FACES = (
    b"Pillow WMF Test",
    b"Pillow WMF Test Instructed",
    b"Pillow WMF Test Advances",
    b"Pillow WMF Test Hinted",
)


def scaled_positions():
    """Runs without advances under scales that leave reference points between pixels, in faces hinted or not.

    Each glyph lands either at its whole pixels from the rounded reference
    point, or where its offset from the precise point rounds to.
    """
    recorder = Recorder()
    recorder.set_map_mode(8)
    recorder.set_viewport_extent(128, 128)
    recorder.set_background_mode(1)
    plain, hinted = HINTING_FACES[0], HINTING_FACES[3]
    # (window width and height, font height, alignment, and the faces at their logical x)
    rows = (
        ((448, 448), -52, 0, zip(HINTING_FACES, (9, 121, 233, 345), strict=True)),  # Smaller alike.
        ((80, 80), -8, 0, zip(HINTING_FACES, (2, 22, 42, 62), strict=True)),  # Larger alike.
        ((200, 128), -13, 0, zip(HINTING_FACES, (5, 52, 96, 155), strict=True)),  # Narrower.
        ((96, 160), -16, 0, zip(HINTING_FACES, (2, 26, 50, 74), strict=True)),  # Wider.
        ((160, 12000), -24, 0, zip(HINTING_FACES, (3, 43, 82, 123), strict=True)),  # Squashed below the 2 pixel em.
        ((200, 128), -13, 2, ((plain, 49), (hinted, 96))),  # TA_RIGHT
        ((200, 128), -13, 6, ((plain, 124), (hinted, 174))),  # TA_CENTER
    )
    for row, ((width, height), em, alignment, cells) in enumerate(rows):
        recorder.set_window_extent(width, height)
        recorder.set_text_alignment(alignment)
        for face, x in cells:
            fields = {"weight": 400, "quality": 3, "face_name": face.ljust(32, b"\0")}
            recorder.select_object(recorder.create_font(Font(height=em, width=0, **fields)))
            recorder.text_out(x, (2 + 18 * row) * height // 128, b"ABA")
    return recorder


def gray_positions():
    """The runs of ``scaled_positions`` at ANTIALIASED_QUALITY, in bars that gray smoothing leaves sharp.

    The face is that of ``gray_reach_font.py``, at 16 pixels to the em, where
    its blanks advance whole pixels and its bars' edges lie on them. Each run is
    blanks, then a bar three pixels wide, on its baseline. The aligned runs
    start where every rule for aligning them agrees.
    """
    recorder = Recorder()
    recorder.set_map_mode(8)
    recorder.set_viewport_extent(128, 128)
    recorder.set_background_mode(1)
    # (window width and height, font height, alignment, and each run with its logical x)
    rows = (
        ((448, 448), -56, 24, ((b"1B", 16), (b"3B", 163), (b"5B", 310))),  # Smaller alike.
        ((80, 80), -10, 24, ((b"1B", 3), (b"3B", 29), (b"5B", 56))),  # Larger alike.
        ((200, 128), -16, 24, ((b"1B", 10), (b"3B", 74), (b"5B", 146))),  # Narrower.
        ((96, 160), -20, 24, ((b"1B", 4), (b"3B", 35), (b"5B", 67))),  # Wider.
        ((200, 128), -16, 26, ((b"1B", 60), (b"3B", 121), (b"5B", 196))),  # TA_RIGHT
        ((200, 128), -16, 30, ((b"11B", 32), (b"11B", 93), (b"11B", 157))),  # TA_CENTER
    )
    face = b"Pillow WMF Gray Reach".ljust(32, b"\0")
    for row, ((width, height), em, alignment, runs) in enumerate(rows):
        recorder.set_window_extent(width, height)
        recorder.set_text_alignment(alignment)
        recorder.select_object(recorder.create_font(Font(height=em, width=0, weight=400, quality=4, face_name=face)))
        for run, x in runs:
            recorder.text_out(x, (14 + 20 * row) * height // 128, run)
    return recorder


def cleartype_alignment():
    """Right-aligned and centred runs without advances at CLEARTYPE_QUALITY and CLEARTYPE_NATURAL_QUALITY.

    Text in the colour of its opaque background shows only its cell, whose
    edges are whole pixels however the glyphs are smoothed. The face is that of
    ``reach_font.py``, whose bars do not reach past their advances here.
    """
    recorder = Recorder()
    recorder.set_map_mode(8)
    recorder.set_viewport_extent(128, 128)
    recorder.set_background_mode(2)
    # For each column: window width and height, font height, then the run and its logical x
    # right-aligned, and centred.
    columns = (
        ((51, 51), -6, (b"BB", 12), (b"1B", 6)),
        ((51, 51), -6, (b"3B", 24), (b"2B", 20)),
        ((200, 128), -16, (b"1B", 143), (b"1B", 124)),
        ((200, 128), -16, (b"13B", 195), (b"13B", 176)),
    )
    face = b"Pillow WMF Reach".ljust(32, b"\0")
    colors = (0x0000FF, 0x00FF00, 0xFF0000)
    row = 0
    for quality in (5, 6):
        for alignment in (2, 26, 6):
            recorder.set_text_alignment(alignment)
            top = 2 + 21 * row + (13 if alignment & 24 else 0)
            for column, ((width, height), em, right, centre) in enumerate(columns):
                recorder.set_window_extent(width, height)
                recorder.select_object(
                    recorder.create_font(Font(height=em, width=0, weight=400, quality=quality, face_name=face))
                )
                color = colors[(row + column) % 3]
                recorder.set_text_color(color)
                recorder.set_background_color(color)
                run, x = centre if alignment == 6 else right
                recorder.text_out(x, top * height // 128, run)
            row += 1
    return recorder


def cleartype_placement_probe():
    """A probe, never a reference: ClearType runs without advances, each with copies of its bar at candidate pixels.

    Each run is blanks and a bar of ``reach_font.py`` at 16 pixels to the em,
    under the scales of ``gray_positions``. Below it, in MM_TEXT and the same
    font, the bar is drawn alone where it would land rounded from the precise
    reference point, and 14 pixels further right where it would land whole
    pixels from the rounded one. Windows' run equals one of its own copies.
    """
    recorder = Recorder()
    recorder.set_background_mode(1)
    recorder.set_text_alignment(24)
    face = b"Pillow WMF Reach".ljust(32, b"\0")
    # (window width and height, font height, and each run with its logical x and its bar's device x if precise, if not)
    rows = (
        ((448, 448), -56, ((b"1B", 16, 5, 6), (b"3B", 163, 49, 50), (b"5B", 310, 93, 94))),
        ((80, 80), -10, ((b"1B", 3, 6, 7), (b"3B", 29, 50, 49), (b"5B", 56, 94, 95))),
        ((200, 128), -16, ((b"1B", 10, 8, 7), (b"3B", 74, 51, 50), (b"5B", 146, 99, 98))),
        ((96, 160), -20, ((b"1B", 4, 7, 6), (b"3B", 35, 49, 50), (b"5B", 67, 95, 94))),
    )
    for row, ((width, height), em, runs) in enumerate(rows):
        baseline = 16 + 32 * row
        for column, (run, x, precise, whole) in enumerate(runs):
            quality = 6 if column == 1 else 5  # CLEARTYPE_NATURAL_QUALITY in the middle
            recorder.set_map_mode(8)
            recorder.set_window_extent(width, height)
            recorder.set_viewport_extent(128, 128)
            recorder.select_object(
                recorder.create_font(Font(height=em, width=0, weight=400, quality=quality, face_name=face))
            )
            recorder.text_out(x, baseline * height // 128, run)
            recorder.set_map_mode(1)
            recorder.select_object(
                recorder.create_font(Font(height=-16, width=0, weight=400, quality=quality, face_name=face))
            )
            recorder.text_out(precise, baseline + 13, b"B")
            recorder.text_out(whole + 14, baseline + 13, b"B")
    return recorder
