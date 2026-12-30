"""Where Windows placed the glyphs of runs without advances, read from probes that compared its pixels only with its own.

Each run was drawn beside lone copies of one of its glyphs at the pixel each
rule gives: rounded from the precise 28.4 reference point plus the run's
offsets through logical units ("precise"), or plus its whole device advances
("whole"). Which one GDI takes depends on the face alone: whole where its
cmap maps '"', 'M', 'd' and 'r', precise otherwise. The faces of the probes
were the controlled ones here and renamed copies of Liberation Serif with
chosen cmaps; the cases below rebuild those cmaps on the digit face.
"""

from fractions import Fraction
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import missing_accent_cases
import pytest
from fontTools.ttLib import TTFont, newTable
from fontTools.ttLib.tables._c_m_a_p import cmap_format_4
from PIL import ImageOps

from pillow_wmf import FontCollection, FontFace, RasterContext, Recorder, render
from pillow_wmf.constants import TA_BASELINE, TA_CENTER
from pillow_wmf.objects import UnicodeText
from pillow_wmf.text_transform import mirrored_advances
from pillow_wmf.wmf.objects import Font

FONTS = Path(__file__).resolve().parents[1] / "fonts"
COLLECTION = FontCollection(
    [FontFace.from_path(FONTS / name) for name in ("reach.ttf", "digits.ttf", "digits-hinted.ttf")]
)
WHITE = (255, 255, 255)


def placement(image, columns, rows, precise_shift, whole_shift):
    """Which copy the run's block equals: the one ``precise_shift`` pixels away, or ``whole_shift``."""

    def block(dx, dy):
        return [image.getpixel((x + dx, y + dy)) for y in rows for x in columns]

    run = block(0, 0)
    assert any(value != WHITE for value in run)
    return {"precise": run == block(*precise_shift), "whole": run == block(*whole_shift)}


# For each row: window, font height, and each run with its logical x and its bar's device x if
# placed from the precise point, and if whole pixels from the rounded point.
CLEARTYPE_ROWS = (
    ((448, 448), -56, ((b"1B", 16, 5, 6), (b"3B", 163, 49, 50), (b"5B", 310, 93, 94))),
    ((80, 80), -10, ((b"1B", 3, 6, 7), (b"3B", 29, 50, 49), (b"5B", 56, 94, 95))),
    ((200, 128), -16, ((b"1B", 10, 8, 7), (b"3B", 74, 51, 50), (b"5B", 146, 99, 98))),
    ((96, 160), -20, ((b"1B", 4, 7, 6), (b"3B", 35, 49, 50), (b"5B", 67, 95, 94))),
)


@pytest.mark.parametrize("quality", [5, 6])  # CLEARTYPE_QUALITY, CLEARTYPE_NATURAL_QUALITY
def test_cleartype_runs_round_from_the_precise_reference_point(quality):
    """Runs of blanks and a bar of the reach font, at 16 pixels to the em, with copies of the bar in MM_TEXT below."""
    recorder = Recorder()
    recorder.set_background_mode(1)
    recorder.set_text_alignment(24)
    face = b"Pillow WMF Reach".ljust(32, b"\0")
    cells = []
    for row, ((width, height), em, runs) in enumerate(CLEARTYPE_ROWS):
        baseline = 16 + 32 * row
        for run, x, precise, whole in runs:
            recorder.set_map_mode(8)
            recorder.set_window_extent(width, height)
            recorder.set_viewport_extent(128, 128)
            recorder.select_object(recorder.create_font(Font(height=em, weight=400, quality=quality, face_name=face)))
            recorder.text_out(x, baseline * height // 128, run)
            recorder.set_map_mode(1)
            recorder.select_object(recorder.create_font(Font(height=-16, weight=400, quality=quality, face_name=face)))
            recorder.text_out(precise, baseline + 13, b"B")
            recorder.text_out(whole + 14, baseline + 13, b"B")
            cells.append((baseline, precise, whole))
    image = render(recorder.to_bytes(), (128, 128), fonts=COLLECTION).convert("RGB")
    for baseline, precise, whole in cells:
        # Both candidate bars, a pixel after their origins and 3 wide, with ClearType's columns either side.
        columns = range(min(precise, whole), max(precise, whole) + 6)
        found = placement(image, columns, range(baseline - 12, baseline + 1), (0, 13), (14, 13))
        assert found == {"precise": True, "whole": False}


# What each row of the real file's records changes, and the 8's device x if placed from the
# precise point, and if whole pixels from the rounded point.
FILE_ROWS = (
    ("copy", 59, 60),
    ("mapper flags 0", 59, 60),
    ("TextOut", 59, 60),
    ("default precisions and family", 59, 60),
    ("NONANTIALIASED_QUALITY", 59, 60),
    ("height -52", 11, 12),
    ("height -105", 19, 20),
    ("height -231", 37, 38),
    ("hinted face", 59, 60),
)
HEIGHTS = {"height -52": -52, "height -105": -105, "height -231": -231}


@pytest.mark.parametrize("change,precise,whole", FILE_ROWS)
def test_a_real_files_records_round_from_the_precise_reference_point(change, precise, whole):
    """ExtTextOut "18" at (16, y), TA_BASELINE, SetMapperFlags(1), height -384, in a 448 window shown at 128.

    The face is ``digits_font.py``'s: a 2048 em whose 1 and 8 advance half an
    em, as Times New Roman's do. The 8 is drawn alone 18 pixels right of where
    rounding from the precise point puts it, and 36 right of the other.
    """
    recorder = Recorder()
    recorder.set_background_mode(1)
    recorder.set_text_alignment(24)
    recorder.set_mapper_flags(0 if change == "mapper flags 0" else 1)
    recorder.set_window_origin(0, 0)
    recorder.set_window_extent(448, 448)
    default = change.startswith("default")
    font = Font(
        height=HEIGHTS.get(change, -384),
        weight=400,
        out_precision=0 if default else 4,
        clip_precision=0 if default else 2,
        quality=3 if change.startswith("NONANTIALIASED") else 0,
        pitch_and_family=0 if default else 16,
        face_name=(b"Pillow WMF Digits Hinted" if change == "hinted face" else b"Pillow WMF Digits").ljust(32, b"\0"),
    )
    recorder.select_object(recorder.create_font(font))
    draw = recorder.text_out if change == "TextOut" else recorder.ext_text_out
    draw(16, 42, b"18")  # The baseline at device row 12.
    for pen, shift in ((precise, 18), (whole, 36)):
        draw((pen + shift) * 7 // 2, 42, b"8")
    image = render(recorder.to_bytes(), (128, 128), fonts=COLLECTION).convert("RGB")
    em = -HEIGHTS.get(change, -384) * 2 / 7
    # The bar runs from 0.177 to 0.255 em after the origin, and 0.107 em up from the baseline.
    columns = range(precise + int(0.17 * em) - 2, whole + int(0.26 * em) + 3)
    rows = range(max(0, 12 - int(0.108 * em) - 2), 14)
    assert placement(image, columns, rows, (18, 0), (36, 0)) == {"precise": True, "whole": False}


ASCII = set(range(0x20, 0x7F))
LATIN1 = ASCII | set(range(0xA0, 0x100))
CP1252 = {
    ord(bytes([byte]).decode("cp1252"))
    for byte in range(0x20, 0x100)
    if byte not in (0x7F, 0x81, 0x8D, 0x8F, 0x90, 0x9D)
}
RUN = {0x20, ord("1"), ord("8")}
SPACE_TO_R = set(range(0x20, 0x73))


def mapping(characters):
    """The digit face's bytes with a cmap of ``characters``: space and 1 to their glyphs, the rest to the 8."""
    with TTFont(FONTS / "digits.ttf") as font:
        names = {code: {0x20: "space", ord("1"): "one"}.get(code, "eight") for code in characters}
        tables = []
        for platform, encoding in ((0, 3), (3, 1)):
            table = cmap_format_4(4)
            table.platformID, table.platEncID, table.language, table.cmap = platform, encoding, 0, dict(names)
            tables.append(table)
        font["cmap"] = newTable("cmap")
        font["cmap"].tableVersion, font["cmap"].tables = 0, tables
        stream = BytesIO()
        font.save(stream)
        return stream.getvalue()


# Each cmap the probes tried, and whether Windows placed the run by whole device advances.
CMAPS = [
    ("the run's characters", RUN, False),
    ("ASCII", ASCII, True),
    ("Latin-1", LATIN1, True),
    ("Windows-1252", CP1252, True),
    ("1252 without the run's 1", CP1252 - {ord("1")}, True),
    ("ASCII without the run's 1", ASCII - {ord("1")}, True),
    ("Latin-1 without !", LATIN1 - {ord("!")}, True),
    *((f"ASCII without {letter}", ASCII - {ord(letter)}, letter != "r") for letter in "!A~raemqsxz"),
    *((f"the run with {code:02X}", RUN | {code}, False) for code in (0x50, 0x60, 0x7E, 0xFF)),
    ("the run with r", RUN | {ord("r")}, False),
    ("the run with a to r", RUN | set(range(0x61, 0x73)), False),
    ("the run with a to z", RUN | set(range(0x61, 0x7B)), False),
    ("space, digits and a to z", {0x20} | set(range(0x30, 0x3A)) | set(range(0x61, 0x7B)), False),
    *((f"space to {last:02X}", set(range(0x20, last + 1)), last >= 0x72) for last in range(0x38, 0x79)),
    *(
        (f"space to p and {extra} from A0", set(range(0x20, 0x71)) | set(range(0xA0, 0xA0 + extra)), False)
        for extra in range(1, 9)
    ),
    *(
        (f"space to r without {code:02X}", SPACE_TO_R - {code}, code not in (0x22, 0x4D, 0x64))
        for code in sorted(SPACE_TO_R - {ord("1"), ord("8"), 0x72})
    ),
    ("space to r without 21 to 2F", SPACE_TO_R - set(range(0x21, 0x30)), False),
    ("space to r without 3A to 40", SPACE_TO_R - set(range(0x3A, 0x41)), True),
    ("space to r without 41 to 5A", SPACE_TO_R - set(range(0x41, 0x5B)), False),
    ("space to r without 5B to 60", SPACE_TO_R - set(range(0x5B, 0x61)), True),
]


@pytest.mark.parametrize("characters,whole", [case[1:] for case in CMAPS], ids=[case[0] for case in CMAPS])
def test_whole_device_advances_need_four_characters_in_the_cmap(characters, whole):
    assert FontFace(mapping(characters)).whole_advances is whole


@pytest.mark.parametrize("characters,pen", [(RUN, 59), (CP1252, 60)])
def test_a_face_that_maps_the_test_characters_steps_by_device_advances(characters, pen):
    """The real file's run: its 8 at 4.5625 plus 55 device pixels, or through 192 logical units."""
    face = FontFace(mapping(characters))
    recorder = Recorder()
    recorder.set_background_mode(1)
    recorder.set_text_alignment(24)
    recorder.set_window_extent(448, 448)
    font = Font(height=-384, weight=400, quality=3, face_name=b"Pillow WMF Digits".ljust(32, b"\0"))
    recorder.select_object(recorder.create_font(font))
    recorder.ext_text_out(16, 42, b"18")
    recorder.ext_text_out(pen * 7 // 2 + 63, 42, b"8")  # The lone 8, 18 pixels right of the expected pen.
    image = render(recorder.to_bytes(), (128, 128), fonts=FontCollection([face])).convert("RGB")
    # The 8's bar runs 19 to 28 pixels after its origin, up to 12 above the baseline at row 12.
    columns, rows = range(pen + 18, pen + 29), range(0, 14)
    assert placement(image, columns, rows, (18, 0), (19, 0)) == {"precise": True, "whole": False}


# Each has the run's x and extra in logical units, then the 8's device x from the precise point, and from the
# rounded point by whole pixels.
@pytest.mark.parametrize("x,extra,precise,whole", [(15, 1, 60, 59), (16, 2, 60, 61)])
def test_character_extra_adds_to_the_precise_reference_point(x, extra, precise, whole):
    """4.3125 and 55.3125 pixels make 60, and so do 4.5625 and 55.5625: only the sum rounds, as in real files."""
    recorder = Recorder()
    recorder.set_background_mode(1)
    recorder.set_text_alignment(24)
    recorder.set_window_extent(448, 448)
    font = Font(height=-384, weight=400, quality=3, face_name=b"Pillow WMF Digits".ljust(32, b"\0"))
    recorder.select_object(recorder.create_font(font))
    recorder.set_text_character_extra(extra)
    recorder.ext_text_out(x, 42, b"18")
    recorder.set_text_character_extra(0)
    for pen, shift in ((precise, 18), (whole, 37)):
        recorder.set_map_mode(1)
        recorder.select_object(recorder.create_font(Font(height=-110, weight=400, quality=3, face_name=font.face_name)))
        recorder.ext_text_out(pen + shift, 12, b"8")
    image = render(recorder.to_bytes(), (128, 128), fonts=FontCollection([FontFace(mapping(CP1252))])).convert("RGB")
    columns, rows = range(precise + 17, precise + 31), range(0, 14)
    assert placement(image, columns, rows, (18, 0), (37, 0)) == {"precise": True, "whole": False}


def test_a_centred_run_goes_back_by_half_its_device_length():
    """Three advances of 5 pixels, where 36 logical units would be 15.36: half of 15, rounded up, as in text-centred."""
    fonts = FontCollection([FontFace(mapping(CP1252))])

    def start(alignment):
        recorder = Recorder()
        recorder.set_background_mode(1)
        recorder.set_text_alignment(alignment)
        recorder.set_window_extent(300, 300)
        font = Font(height=-24, weight=400, quality=3, face_name=b"Pillow WMF Digits".ljust(32, b"\0"))
        recorder.select_object(recorder.create_font(font))
        recorder.ext_text_out(100, 150, b"111")
        return ImageOps.invert(render(recorder.to_bytes(), (128, 128), fonts=fonts).convert("L")).getbbox()[0]

    assert start(TA_BASELINE) - start(TA_BASELINE | TA_CENTER) == 8


@pytest.mark.parametrize("whole,expected", [(False, ((12, 11), None)), (True, ((0, 0), [80, 80]))])
def test_a_mirrored_run_goes_by_whole_device_advances_too(whole, expected):
    """5 pixels are 12 logical units of 0.4267 pixels, but 5.12 pixels again."""
    letters = [(SimpleNamespace(advance=lambda index: (80 << 32, 0)), 1)] * 2
    assert mirrored_advances(letters, (0, 0), 128 / 300, whole) == expected


@pytest.mark.parametrize("height,width,square", [(8.2286, 8.2184, True), (10.0396, 10.0247, False)])
def test_an_em_whose_scales_the_driver_holds_alike_is_square(height, width, square):
    """Both are 539/65536 pixels to a unit, but the others 658 and 657: as in emf-text-centred and emf-text-path."""
    across, _, _, down = FontFace.from_path(FONTS / "layout.ttf").at_size(height, width=width).scan_masks.matrix
    whole = Fraction(round(height), 1000)
    assert -down == whole and (across == whole) is square


@pytest.mark.parametrize(
    ("world", "height", "extra", "native"),
    [
        *((world, -40, 0, (22, 25, 22, 25)) for world in ((1, 0, 0, -1), (-1, 0, 0, 1), (-1, 0, 0, -1))),
        *((world, -40, 3, (25, 28, 25, 28)) for world in ((1, 0, 0, -1), (-1, 0, 0, 1), (-1, 0, 0, -1))),
        ((1, 0, 0, -1), -9, 0, (5, 6, 5, 6)),
        ((1, 0, 0, -1), -14, 0, (8, 9, 8, 9)),
        ((1, 0, 0, -1), -21, 0, (11, 13, 11, 13)),
        ((1, 0, 0, -1), -47, 3, (28, 32, 28, 32)),
    ],
)
def test_mirrored_letters_are_measured_in_whole_pixels(world, height, extra, native):
    """As Windows records them, with a font whose letters are as wide."""
    face = FontFace(missing_accent_cases.fonts()[f"{missing_accent_cases.NAME} Bare"])
    context = RasterContext(320, 320, fonts=FontCollection([face]))
    context.set_graphics_mode(2)
    context.set_world_transform(*world, 160, 160)
    context.select_object(context.create_font(Font(face_name=face.family.encode(), height=height, weight=400)))
    context.set_text_character_extra(extra)
    assert context.measure_text({"x": 0, "y": 0, "text": UnicodeText("BABA"), "options": 0})[1] == native
