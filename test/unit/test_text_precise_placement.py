"""Where Windows placed the glyphs of runs without advances, read from probes that compared its pixels only with its own.

Each run was drawn beside lone copies of one of its glyphs at the pixel each
rule gives: rounded from the precise 28.4 reference point plus the run's
logical offsets, or whole pixels from the rounded point. Windows' run equalled
the precise copy in every case here: at ClearType qualities, and in the records
of a real file with a controlled face of the same em and advances, whatever
one property of those records changed.
"""

from pathlib import Path

import pytest

from pillow_wmf import FontCollection, FontFace, Recorder, render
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
