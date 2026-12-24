"""Strokes thinner than a pixel in the fonts of ``stub_font.py``, whose programs say how dropout control fills them.

``text-smart-strokes`` is GDI's text in the font that asks for smart dropout control. Its letters are 9 to 15 pixels
high and up to 6 across, then smoothed; below them are the small letters, each of which asks for something else: at 12
and 13 pixels to the em, at uneven sizes, turned half round, by 30 degrees and by a quarter. ``emfplus-text-strokes``
is unsmoothed EMF+ text, fitted to the grid on the left and not on the right, in all three fonts, and the small
letters again.
"""

import sys
from math import cos, radians, sin
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from emfplus_fixtures import picture
from emfplus_text_fixtures import CHARACTERS, FITTED, UNFITTED, Sheet
from stub_font import ASKED, FAMILIES, FONT_PATH, LETTERS, SIZED_PATH, SMART_PATH

from pillow_wmf import Recorder
from pillow_wmf.wmf.objects import Font

PLAIN, SIZED, SMART = (FAMILIES[path] for path in (FONT_PATH, SIZED_PATH, SMART_PATH))
CAPITALS, SMALL = "".join(LETTERS), "".join(ASKED)
# Without curves, which are sampled apart.
STRAIGHT = "CDEFH"
# Those that ask whether the glyph is turned or stretched.
CONDITIONS = "ijkmnstvw"
PITCH = 5


def wmf():
    recorder = Recorder()
    recorder.set_background_mode(1)
    recorder.set_text_alignment(24)

    def text(at, letters, height, width=0, *, quality=3, turn=0, advance=None):
        font = Font(
            height=-height,
            width=width,
            weight=400,
            quality=quality,
            escapement=turn,
            orientation=turn,
            face_name=SMART.encode().ljust(32, b"\0"),
        )
        recorder.select_object(recorder.create_font(font))
        advances = () if advance is None else (advance,) * len(letters)
        recorder.ext_text_out(*at, letters.encode(), advances=advances)

    for height, y in ((9, 8), (10, 17), (12, 28), (13, 40), (15, 53)):
        for width, x in ((2, 2), (3, 20), (4, 43), (5, 74)):
            text((x, y), CAPITALS, height, width)
    for quality, x in ((4, 2), (5, 24)):
        text((x, 64), STRAIGHT, 12, 4, quality=quality)
    for height, width, y in ((12, 0, 73), (13, 0, 81), (12, 8, 89), (12, 12, 97), (14, 8, 106), (10, 12, 113)):
        text((2, y), SMALL, height, width, advance=PITCH)
    text((117, 118), SMALL, 12, turn=1800, advance=PITCH)
    for index, letter in enumerate(CONDITIONS):
        text((49 + 8 * index, 65), letter, 12, turn=300)
    text((127, 127), SMALL, 12, turn=900, advance=PITCH)
    return recorder


def turned(degrees):
    cosine, sine = cos(radians(degrees)), sin(radians(degrees))
    return cosine, -sine, sine, cosine, 0.0, 0.0


def emfplus():
    sheet = Sheet()
    rows = ((PLAIN, 9.0, 8), (PLAIN, 12.0, 18), (SIZED, 9.0, 26), (SIZED, 12.0, 36), (SIZED, 15.0, 48))
    for family, size, y in (*rows, (SMART, 9.0, 56), (SMART, 12.0, 66)):
        for hint, x in ((FITTED, 2), (UNFITTED, 61)):
            sheet.hint(hint)
            for scale, left, step in ((0.3, x, 2.5 if size < 15 else 3), (0.5, x + 24, 4)):
                matrix = scale, 0.0, 0.0, 1.0, 0.0, 0.0
                sheet.text(CAPITALS, (left, y), size, options=CHARACTERS, matrix=matrix, step=(step, 0), family=family)

    def small(at, letters, hint, size, matrix=None, step=(PITCH, 0)):
        sheet.hint(hint)
        sheet.text(letters, at, size, options=CHARACTERS, matrix=matrix, step=step, family=SMART)

    narrow, wide = (0.8, 0.0, 0.0, 1.0, 0.0, 0.0), (1.2, 0.0, 0.0, 1.0, 0.0, 0.0)
    small((2, 75), SMALL, FITTED, 12.0)
    small((2, 83), SMALL, UNFITTED, 12.0)
    small((2, 91), SMALL, FITTED, 13.0)
    small((2, 99), SMALL, FITTED, 12.0, narrow)
    small((2, 107), SMALL, UNFITTED, 12.0, wide)
    small((117, 109), SMALL, FITTED, 12.0, turned(180), (-PITCH, 0))
    for index, letter in enumerate(CONDITIONS):
        small((4 + 12 * index, 126), letter, (FITTED, UNFITTED)[index % 2], 12.0, turned(30))
    small((127, 127), SMALL, FITTED, 12.0, turned(90), (0, -PITCH))
    return picture(sheet)


def emf_cases():
    yield "emfplus-text-strokes", emfplus()
