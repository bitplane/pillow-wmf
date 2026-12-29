"""Compact controlled-font regressions for horizontal text layout."""

from math import cos, radians, sin

import aligned_extent_fixtures
import arabic_cases
import bidi_cases
import charset_cases
import dbcs_cases
import environment_cases
import raster_limit_cases
import reading_cases
import stroke_tip_fixtures
import text_layout_cases
import text_probe_cases
import utf8_cases
from verbatim_recorder import EagerRecorder as Recorder

from pillow_wmf.wmf.objects import Font


def cases():
    for name, recorder in utf8_cases.cases():
        if name in {"utf8-natural", "utf8-dx"}:
            yield name, recorder
    yield from reading_cases.cases()
    yield from arabic_cases.cases()
    yield from bidi_cases.cases()
    yield from environment_cases.cases()
    yield from charset_cases.cases()
    yield from raster_limit_cases.cases()
    yield from dbcs_cases.extended_cases()
    for name, recorder in dbcs_cases.spacing_cases():
        if name == "dbcs-spacing-run-10-2":
            yield name, recorder
    for name, recorder in dbcs_cases.cases():
        if name in {"cp932-natural", "cp932-split", "cp932-pdy"}:
            yield name, recorder
    # Keep the original native probe input unchanged when promoting it.
    yield "text-em-height", next(text_probe_cases.cases())[1]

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
    yield "text-turned-smoothing", turned_smoothing()
    yield "text-turned-gray-bold", turned_gray_bold()
    yield "text-gray-bold-large", large_gray_bold()
    yield "text-gray-colors", gray_colors()
    yield "text-smooth-backgrounds", smooth_backgrounds()
    yield "text-large-curves", large_curves()
    yield "text-smoothed-curves", smoothed_curves()
    yield "text-turned-whole-em", turned_whole_em()
    yield "text-turned-curves", turned_curves()
    yield "text-device-widths", device_widths()
    yield "text-negative-justification", negative_justification()
    yield "text-aligned-extents", aligned_extent_fixtures.wmf()
    yield "text-stubs", stubs()
    yield "text-smart-strokes", stroke_tip_fixtures.wmf()
    yield "text-slivers", stroke_tip_fixtures.slivers()
    yield "text-asked-strokes", stroke_tip_fixtures.asked()

    promoted = {
        "layout-cell21-PillowWMFTest": "text-cell-height",
        "layout-scaled-spacing-PillowWMFTest": "text-scaled-spacing",
    }
    for name, _, recorder in text_layout_cases.cases():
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


def stubs():
    """Letters of ``stub_font.py`` with strokes thinner than a pixel, whose fonts say whether their tips are filled.

    The font without tips at 9 to 15 pixels high and 2.5 to 7.5 to the em across, then the one that asks for them by
    size at 9, 12 and 15; beside that, letters without curves smoothed, and below, turned; last, 34 pixels high.
    Two letters are missing whose curves pass a pixel's centre by less than a 64th of a pixel.
    """
    plain, sized = b"Stubs", b"Stubs Sized"
    letters, straight = b"ABCDEFGH", b"CDEFH"
    baselines = ((9, 8), (10, 17), (11, 26), (12, 36), (13, 46), (14, 57), (15, 69))
    runs = [
        (x, y, plain, height, width, 3, 0, letters)
        for height, y in baselines
        for width, x in ((2, 2), (3, 21), (4, 48), (6, 84))
    ]
    runs += [
        (x, y, sized, height, width, 3, 0, text)
        for height, y, wide in ((9, 78, letters), (12, 88, b"ACDEFGH"), (15, 100, b"BCDEFGH"))
        for width, x, text in ((3, 2, letters), (6, 28, wide))
    ]
    for quality, y in ((4, 80), (5, 90)):
        runs += [(74, y, plain, 9, 2, quality, 0, straight), (94, y, plain, 12, 4, quality, 0, straight)]
    runs += [
        (x, 127, face, height, 3, 3, 900, letters)
        for x, face, height in ((8, plain, 9), (19, plain, 13), (28, sized, 9), (39, sized, 13))
    ]
    runs += [(76, 106, plain, 9, 4, 3, 1800, letters), (76, 116, plain, 13, 4, 3, 1800, letters)]
    runs += [(120, 127, plain, 34, 3, 3, 0, b"AB")]
    recorder = Recorder()
    recorder.set_background_mode(1)
    recorder.set_text_alignment(24)
    for x, y, face, height, width, quality, turn, text in runs:
        font = Font(
            height=-height,
            width=width,
            weight=400,
            quality=quality,
            escapement=turn,
            orientation=turn,
            face_name=(b"Pillow WMF " + face).ljust(32, b"\0"),
        )
        recorder.select_object(recorder.create_font(font))
        recorder.text_out(x, y, text)
    return recorder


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


def turned_smoothing(rows=((4, 300), (4, 900), (5, 300), (5, 900)), weight=400):
    """Smoothed text at an angle: by row gray at 30 and 90 degrees, then ClearType; by column plain, with instructions,
    composite and italic. ANTIALIASED_QUALITY smooths nothing as small as the ClearType rows."""
    recorder = Recorder()
    recorder.set_background_mode(1)
    recorder.set_text_alignment(24)
    faces = ((b"Test", b"AB", 0), (b"Digits Hinted", b"18", 0), (b"Composite", b"|b", 0), (b"Test", b"AB", 1))
    for row, (quality, turn) in enumerate(rows):
        for column, (face, run, italic) in enumerate(faces):
            font = Font(
                height=-20 if quality == 4 else -16,
                width=0,
                weight=weight,
                quality=quality,
                italic=italic,
                escapement=turn,
                orientation=turn,
                face_name=(b"Pillow WMF " + face).ljust(32, b"\0"),
            )
            recorder.select_object(recorder.create_font(font))
            x, y = {0: (2, 24), 900: (18, 29), 1800: (28, 8)}.get(turn, (4, 29))
            recorder.text_out(x + 32 * column, y + 32 * row, run)
    return recorder


def gray_colors():
    """Every level of gray ink in many colours on others: in runs that paint their background, then over paint.

    Each channel blends on its own, so that a cell tests an ink on three papers.
    """
    inks, papers = (0, 51, 90, 128, 170, 210, 235, 255), (0, 40, 85, 128, 160, 192, 224, 255)
    recorder = Recorder()
    recorder.set_text_alignment(24)
    face = b"Pillow WMF Composite".ljust(32, b"\0")
    recorder.select_object(recorder.create_font(Font(height=-24, weight=400, quality=4, italic=1, face_name=face)))
    for row, column in (divmod(index, 8) for index in range(64)):
        # The upper half paints the background with the text, the lower half before it.
        opaque, paper = row < 4, [papers[(row % 4 + shift) % 8] for shift in (0, 4, 2)]
        recorder.set_text_color(inks[column] * 0x010101)
        recorder.set_background_color(int.from_bytes(paper, "little"))
        left, top = 16 * column, 16 * row
        cell = left, top, left + 16, top + 16
        if not opaque:
            recorder.ext_text_out(left, top, b"", options=2, rectangle=cell)
        recorder.set_background_mode(2 if opaque else 1)
        recorder.ext_text_out(left - 11, top + 13, b"A", options=4, rectangle=cell)
    return recorder


def smooth_backgrounds():
    """Smoothed ink on each kind of background: the run's own, an opaque rectangle's, both, and ink that leaves them.

    Below, only the run's own background shows, for a round letter that reaches further than its pixels.
    """
    opaque, clipped, mono, gray, clear_type = 2, 4, 3, 4, 5
    whole, part = (0, 0, 32, 32), (9, 6, 16, 26)
    # The quality, background mode, options, rectangle, advances and more of the font.
    inks = (
        (gray, 2, 0, None, (), {}),
        (gray, 1, opaque, whole, (), {}),
        (gray, 1, opaque, part, (), {}),
        (gray, 2, opaque, part, (), {}),
        (gray, 2, clipped, part, (), {}),
        (gray, 2, 0, None, (), {"escapement": 300, "orientation": 300}),
    )
    boxes = (
        (mono, (), {"escapement": 300, "orientation": 300}),
        (gray, (), {"escapement": 1800, "orientation": 1800}),
        (gray, (7,), {}),
        (clear_type, (), {"escapement": 1800, "orientation": 1800}),
        (gray, (), {"italic": 1}),
        (clear_type, (), {"escapement": 2700, "orientation": 2700}),
        (gray, (), {"escapement": 900, "orientation": 900}),
        (clear_type, (), {"escapement": 900, "orientation": 900}),
        (gray, (), {"escapement": 2700, "orientation": 2700}),
        (clear_type, (), {"escapement": 300, "orientation": 300}),
    )
    cells = [(b"Pillow WMF Composite", 0x203C78, b"A", *cell) for cell in inks]
    cells += [(b"Pillow WMF Curves", 0xC0D8A0, b"O", quality, 2, 0, None, *cell) for quality, *cell in boxes]
    recorder = Recorder()
    recorder.set_text_alignment(24)
    for index, (face, color, string, quality, mode, options, rectangle, advances, font) in enumerate(cells):
        left, top = 32 * (index % 4), 32 * (index // 4)
        recorder.set_background_color(0x60B0E0)
        recorder.ext_text_out(left, top, b"", options=opaque, rectangle=(left, top, left + 32, top + 32))
        recorder.set_background_color(0xC0D8A0)
        recorder.set_text_color(color)
        recorder.set_background_mode(mode)
        font = {"height": -24, "weight": 400, "quality": quality, "face_name": face.ljust(32, b"\0")} | font
        recorder.select_object(recorder.create_font(Font(**font)))
        if rectangle is not None:
            rectangle = tuple(value + (left, top)[place % 2] for place, value in enumerate(rectangle))
        x, y = {0: (5, 24), 300: (12, 24), 900: (22, 24), 1800: (24, 8), 2700: (9, 8)}[font.get("escapement", 0)]
        if face.endswith(b"Composite"):
            x -= 3
        recorder.ext_text_out(left + x, top + y, string, options=options, rectangle=rectangle, advances=advances)
    return recorder


def turned_gray_bold():
    """As ``turned_smoothing``, in simulated bold, gray, upright and at 30, 90 and 180 degrees."""
    return turned_smoothing([(4, turn) for turn in (0, 300, 900, 1800)], weight=700)


def large_gray_bold():
    """Gray simulated bold at ems of 61 and 105 pixels, where it reaches two pixels across and one up, and three and
    two: upright, on its side and upside down."""
    recorder = Recorder()
    recorder.set_background_mode(1)
    recorder.set_text_alignment(24)
    name = b"Pillow WMF Composite".ljust(32, b"\0")
    for height, angle, x, y in ((61, 0, -28, 44), (61, 900, 124, 62), (105, 0, -51, 122), (61, 1800, 154, 76)):
        font = Font(-height, 0, angle, angle, 700, quality=4, face_name=name)
        recorder.select_object(recorder.create_font(font))
        recorder.text_out(x, y, b"b")
    return recorder


def large_curves():
    """A curved glyph at an em of 61 pixels, not smoothed and then in ClearType. In gray a few shades differ."""
    recorder = Recorder()
    recorder.set_background_mode(1)
    recorder.set_text_alignment(24)
    name = b"Pillow WMF Curves".ljust(32, b"\0")
    for quality, x in ((3, 0), (5, 84)):
        recorder.select_object(recorder.create_font(Font(-61, 0, weight=400, quality=quality, face_name=name)))
        recorder.text_out(x, 48, b"D")
    return recorder


def smoothed_curves():
    """Curved glyphs at many sizes, upright and turned: gray, and one in ClearType, which its control points place."""
    recorder = Recorder()
    recorder.set_background_mode(1)
    recorder.set_text_alignment(24)
    name = b"Pillow WMF Curves".ljust(32, b"\0")
    # (glyph, em, angle, quality, x and y)
    cells = (
        *((b"O", 57, 0, 4, -7, 32), (b"D", 57, 0, 4, 20, 36), (b"O", 53, 0, 4, 44, 29), (b"D", 53, 0, 4, 69, 34)),
        *((b"D", 19, 0, 4, 96, 12), (b"O", 48, 0, 4, -6, 64), (b"D", 45, 0, 4, 17, 66), (b"O", 41, 0, 4, 36, 60)),
        *((b"D", 37, 0, 4, 56, 61), (b"O", 33, 0, 4, 72, 55), (b"D", 33, 0, 4, 88, 58), (b"O", 29, 0, 4, -3, 83)),
        *((b"D", 29, 0, 4, 12, 86), (b"O", 27, 0, 4, 25, 82), (b"D", 24, 0, 4, 39, 82), (b"O", 24, 0, 4, 49, 80)),
        *(
            (b"O", 19, 0, 4, 60, 78),
            (b"D", 41, 900, 4, 97, 88),
            (b"D", 33, 3150, 4, 97, 80),
            (b"D", 53, 450, 4, 21, 127),
        ),
        *((b"D", 53, 1350, 5, 75, 104), (b"O", 24, 450, 4, 81, 106), (b"D", 33, 2250, 4, 96, 89)),
    )
    for glyph, em, angle, quality, x, y in cells:
        recorder.select_object(recorder.create_font(Font(-em, 0, angle, angle, 400, quality=quality, face_name=name)))
        recorder.text_out(x, y, glyph)
    return recorder


def turned_curves():
    """ClearType curves at many angles, each about the middle of its cell; their control points place them."""
    recorder = Recorder()
    recorder.set_background_mode(1)
    recorder.set_text_alignment(24)
    name = b"Pillow WMF Curves".ljust(32, b"\0")
    # Glyphs, their ems and their angles in degrees.
    cells = (
        *((b"D", 19, 5), (b"D", 17, 10), (b"D", 18, 20), (b"O", 15, 25), (b"D", 14, 25), (b"D", 25, 35)),
        *((b"O", 25, 55), (b"D", 18, 60), (b"D", 15, 65), (b"O", 18, 80), (b"D", 14, 85), (b"D", 15, 95)),
        *((b"D", 14, 100), (b"D", 16, 110), (b"D", 19, 115), (b"D", 16, 120), (b"D", 22, 140), (b"D", 20, 160)),
        *((b"D", 19, 185), (b"D", 21, 195), (b"O", 15, 205), (b"O", 17, 210), (b"D", 22, 230), (b"O", 25, 235)),
        *((b"D", 15, 245), (b"D", 14, 265), (b"O", 19, 335), (b"O", 17, 355)),
    )
    for index, (glyph, em, angle) in enumerate(cells):
        row, column = divmod(index, 6)
        recorder.select_object(
            recorder.create_font(Font(-em, 0, 10 * angle, 10 * angle, 400, quality=5, face_name=name))
        )
        across, up, turn = em * (320 if glyph == b"O" else 288) / 1024, em * 320 / 1024, radians(angle)
        recorder.text_out(
            round(21 * column + 11 - across * cos(turn) + up * sin(turn)),
            round(21 * row + 11 + across * sin(turn) + up * cos(turn)),
            glyph,
        )
    return recorder


def turned_whole_em():
    """Quarter turns of fonts that ask for whole pixels per em, at ems with a fraction of a pixel: a row to each turn
    and quality, a column to each em, and last a font that does not ask."""
    recorder = Recorder()
    recorder.set_map_mode(8)
    recorder.set_window_extent(1280, 1280)
    recorder.set_viewport_extent(128, 128)
    recorder.set_background_mode(1)
    recorder.set_text_alignment(24)
    places = {900: (15, 13), 1800: (14, 1), 2700: (1, 2)}
    # In tenths of a pixel.
    ems = {
        3: (95, 104, 125, 137, 146, 176, 206, 137),
        4: (176, 185, 194, 206, 215, 218, 224, 185),
        5: (95, 107, 125, 137, 146, 176, 215, 137),
    }
    rounded, digits, plain = b"Test Rounded", b"Digits Hinted", b"Test Instructed"
    rows = (
        *((900, 3, rounded), (2700, 3, rounded), (900, 4, rounded), (2700, 4, rounded)),
        *((900, 5, rounded), (2700, 5, rounded), (900, 5, digits), (1800, 3, rounded)),
    )
    for row, (turn, quality, family) in enumerate(rows):
        for column, em in enumerate(ems[quality]):
            face = b"Pillow WMF " + (family if column < 7 else plain)
            font = Font(-em, 0, turn, turn, 400, quality=quality, face_name=face.ljust(32, b"\0"))
            recorder.select_object(recorder.create_font(font))
            x, y = places[turn]
            recorder.text_out(10 * (x + 16 * column), 10 * (y + 16 * row), b"8" if face.endswith(digits) else b"A")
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


# Copies of the layout font whose advances are whole pixels as a hinted font's are (``test_font.py``).
WIDTH_FACES = (b"Pillow WMF Test Hdmx", b"Pillow WMF Test Ltsh", b"Pillow WMF Test Rounded", b"Pillow WMF Test Widths")


def negative_justification():
    """Justification whose extra or count is negative.

    Rows are as they are at the left, and on a scaled page from its right edge.
    """
    recorder = Recorder()
    fields = {"weight": 400, "quality": 3, "face_name": b"Pillow WMF Test".ljust(32, b"\0")}
    recorder.select_object(recorder.create_font(Font(height=-10, width=0, **fields)))
    recorder.set_background_color(0xAADDEE)
    recorder.set_text_color(0xAA2200)
    rows = (
        *((2, extra) for extra in (-1, -3, -5, -9)),
        *((1, extra) for extra in (-2, -7)),
        *((-1, extra) for extra in (5, -3)),
        *((-2, extra) for extra in (5, 3, -5)),
    )
    recorder.set_map_mode(8)
    for alignment, x, extent in ((0, 2, 128), (2, 100, 104)):
        recorder.set_window_extent(extent, extent)
        recorder.set_viewport_extent(128, 128)
        recorder.set_text_alignment(alignment)
        for row, (count, extra) in enumerate(rows):
            recorder.set_text_justification(count, extra)
            recorder.text_out(x, (2 + 11 * row) * extent // 128, b"A B A B")
    return recorder


def device_widths():
    """The first four rows of ``scaled_positions`` in faces with whole-pixel advances of their own.

    The faces have an hdmx table, an LTSH table, instructions that round each
    advance, or all three.
    """
    recorder = Recorder()
    recorder.set_map_mode(8)
    recorder.set_viewport_extent(128, 128)
    recorder.set_background_mode(1)
    rows = (
        ((448, 448), -52, (9, 121, 233, 345)),
        ((80, 80), -8, (2, 22, 42, 62)),
        ((200, 128), -13, (5, 52, 96, 155)),
        ((96, 160), -16, (2, 26, 50, 74)),
    )
    for row, ((width, height), em, xs) in enumerate(rows):
        recorder.set_window_extent(width, height)
        for face, x in zip(WIDTH_FACES, xs, strict=True):
            fields = {"weight": 400, "quality": 3, "face_name": face.ljust(32, b"\0")}
            recorder.select_object(recorder.create_font(Font(height=em, width=0, **fields)))
            recorder.text_out(x, (2 + 18 * row) * height // 128, b"ABA")
    return recorder
