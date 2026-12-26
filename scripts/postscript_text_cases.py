"""Text in a font with PostScript outlines, whose letters keep their exact outlines: smoothed or not, at many sizes."""

from verbatim_recorder import EagerRecorder as Recorder

from pillow_wmf import Font
from pillow_wmf.constants import TA_BASELINE

FAMILY = b"Pillow WMF CFF".ljust(32, b"\0")
BARS = b"Pillow WMF Bars".ljust(32, b"\0")
SIDE = 128
PAPER = 0xC0E0F0, 0xF0D0C0
MONO, GRAY = 3, 4

# The origin, em, width, angle and style of each text.
OUTLINES = (
    (1, 13, 12, 0, 0, {}, MONO, b"ABC"),
    (26, 13, 14, 0, 0, {}, GRAY, b"ABC"),
    (54, 14, 15, 0, 0, {}, GRAY, b"AC"),
    (76, 8, 5, 0, 0, {}, GRAY, b"ABC"),
    (90, 14, 16, 0, 0, {"italic": 1}, MONO, b"AC"),
    (1, 48, 28, 0, 0, {}, GRAY, b"ABC"),
    (54, 56, 41, 0, 0, {}, MONO, b"C"),
    (84, 40, 20, 0, 0, {"weight": 700}, GRAY, b"ABC"),
    (84, 62, 16, 0, 0, {"weight": 700}, MONO, b"ABC"),
    (8, 118, 20, 0, 300, {"weight": 700, "italic": 1}, GRAY, b"ABC"),
    (62, 118, 20, 0, 900, {}, GRAY, b"ABC"),
    (126, 72, 18, 0, 1800, {}, GRAY, b"ABC"),
    (84, 120, 24, 0, 450, {}, MONO, b"AC"),
    (108, 121, 20, 8, 0, {}, GRAY, b"AC"),
)

# The same in letters whose stems have hints.
STEMS = (
    (1, 12, 14, 0, 0, {}, GRAY, b"AGL036"),
    (62, 12, 12, 0, 0, {}, MONO, b"bBYQ45"),
    (114, 14, 17, 0, 0, {}, MONO, b"T"),
    (1, 30, 17, 0, 0, {}, MONO, b"rT467"),
    (62, 30, 20, 0, 0, {}, GRAY, b"dY3S"),
    (1, 58, 36, 0, 0, {}, GRAY, b"GZ"),
    (54, 52, 26, 0, 0, {}, MONO, b"7Lk"),
    (104, 56, 32, 0, 0, {}, GRAY, b"6"),
    (1, 84, 29, 0, 0, {"italic": 1}, GRAY, b"H2"),
    (44, 84, 29, 0, 0, {"weight": 700}, GRAY, b"4r"),
    (86, 82, 29, 12, 0, {}, MONO, b"3g"),
    (112, 82, 22, 9, 0, {}, GRAY, b"b"),
    (26, 124, 29, 0, 900, {}, GRAY, b"L6"),
    (54, 124, 29, 0, 900, {}, MONO, b"3G"),
    (126, 92, 29, 0, 1800, {}, GRAY, b"4RS"),
    (62, 125, 22, 0, 0, {"weight": 700, "italic": 1}, MONO, b"LBn"),
    (110, 125, 23, 0, 0, {}, MONO, b"h"),
)

# Strips of the stem of one letter, around its right edge.
STRIP = 32, 4
EDGE = 20
SIZES = (
    *((em, 400, GRAY) for em in (80, *range(90, 104), *range(108, 400, 8), *range(400, 700, 25))),
    *((em, 400, MONO) for em in (200, 300, *range(360, 408, 4), 500, 700, 1000)),
    *((em, 700, MONO) for low in (26, 63, 100, 137, 174, 211, 248, 285) for em in (low, low + 1)),
    *((em, 700, GRAY) for low in (26, 63, 100, 137, 211, 285) for em in (low, low + 1)),
)

# The upper left of a round letter, around the sizes from which its curves are cut otherwise.
ROUND = 32
CURVES = (
    *((em, GRAY) for em in (8, 12, 13, 28, 60, 99, 100, 110, 120, 200)),
    *((em, MONO) for em in (12, 28, 49, 50, 120, 420)),
)


def _sheet():
    recorder = Recorder()
    recorder.set_window_extent(SIDE, SIDE)
    recorder.set_viewport_extent(SIDE, SIDE)
    recorder.set_text_alignment(TA_BASELINE)
    recorder.set_background_mode(2)
    return recorder


def _text(recorder, x, y, em, width, angle, style, quality, text, family=FAMILY):
    font = Font(
        height=-em, width=width, escapement=angle, orientation=angle, quality=quality, face_name=family, **style
    )
    handle = recorder.create_font(font)
    previous = recorder.select_object(handle)
    recorder.text_out(x, y, text)
    return previous, handle


def _outlines():
    recorder = _sheet()
    for number, cell in enumerate(OUTLINES):
        recorder.set_background_color(PAPER[number % 2])
        _text(recorder, *cell)
    return recorder


def _stems():
    recorder = _sheet()
    recorder.set_background_mode(1)
    for cell in STEMS:
        _text(recorder, *cell, BARS)
    return recorder


def _sizes():
    recorder = _sheet()
    wide, high = STRIP
    for number, (em, weight, quality) in enumerate(SIZES):
        row, column = divmod(number, SIDE // wide)
        x, y = column * wide, row * high
        recorder.set_background_color(PAPER[(row + column) % 2])
        recorder.save_dc()
        recorder.intersect_clip_rect(x, y, x + wide, y + high)
        _, handle = _text(
            recorder, x + EDGE - round(em / 4), y + 2 + em // 2, em, 0, 0, {"weight": weight}, quality, b"A"
        )
        recorder.restore_dc(-1)
        recorder.delete_object(handle)
    return recorder


def _curves():
    recorder = _sheet()
    for number, (em, quality) in enumerate(CURVES):
        row, column = divmod(number, SIDE // ROUND)
        x, y = column * ROUND, row * ROUND
        recorder.set_background_color(PAPER[(row + column) % 2])
        recorder.save_dc()
        recorder.intersect_clip_rect(x, y, x + ROUND, y + ROUND)
        _, handle = _text(recorder, x + 2, y + 2 + em * 3 // 4, em, 0, 0, {}, quality, b"C")
        recorder.restore_dc(-1)
        recorder.delete_object(handle)
    return recorder


def cases():
    yield "text-postscript-curves", _curves()
    yield "text-postscript-outlines", _outlines()
    yield "text-postscript-sizes", _sizes()
    yield "text-postscript-stems", _stems()
