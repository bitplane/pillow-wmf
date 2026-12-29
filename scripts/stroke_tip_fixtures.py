"""Strokes thinner than a pixel in the fonts of ``stub_font.py``, whose programs say how dropout control fills them.

``text-smart-strokes`` is GDI's text in the font that asks for smart dropout control. Its letters are 9 to 15 pixels
high and up to 6 across, then smoothed; below them are the small letters, each of which asks for something else: at 12
and 13 pixels to the em, at uneven sizes, in a simulated italic, turned half round, by 30 degrees and by a quarter.
``emfplus-text-strokes``
is unsmoothed EMF+ text, fitted to the grid on the left and not on the right, in all three fonts, and the small
letters again.
``text-slivers`` is GDI's text in the font whose letters can miss every pixel's centre as a whole, and whose arcs meet
between points off the curve: capitals, which ask for smart dropout control, and small letters at 8 to 15 pixels to the
em, then round ones up to 23, at uneven sizes, upside down and smoothed.
``text-asked-strokes`` is GDI's text in the font that asks for dropout control only at some sizes and turns, and whose
letters have parts that ask for something else each: at 9 to 14 pixels to the em, at uneven sizes, turned and smoothed.
``emfplus-text-asked-strokes`` is that font in EMF+, fitted to the grid on the left and not on the right, level and
turned, and below in ClearType and in gray.
"""

import sys
from math import cos, radians, sin
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from emfplus_fixtures import picture
from emfplus_text_fixtures import CHARACTERS, CLEAR, FITTED, SMOOTH, UNFITTED, Sheet
from stub_font import (
    ASKING_PATH,
    FAMILIES,
    FONT_PATH,
    KINDS,
    LETTERS,
    PARTS,
    SIZED_PATH,
    SLIVERS_PATH,
    SMART_PATH,
    TURNS_OFF,
    TURNS_ON,
)
from verbatim_recorder import EagerRecorder as Recorder

from pillow_wmf.wmf.objects import Font

PLAIN, SIZED, SMART, SLIVERS, ASKING = (
    FAMILIES[path] for path in (FONT_PATH, SIZED_PATH, SMART_PATH, SLIVERS_PATH, ASKING_PATH)
)
CAPITALS = "".join(LETTERS)
# Without curves, which are sampled apart.
STRAIGHT = "CDEFH"
# Those whose program tells more than one turn or size from the others.
CONDITIONS = "ijkmnorstvwxyz"
TURNED = "ijkmnowy"
PITCH = 5


def writer(family):
    """A recorder, and what writes text of one ``family`` in it from the left end of a baseline."""
    recorder = Recorder()
    recorder.set_background_mode(1)
    recorder.set_text_alignment(24)

    def text(at, letters, height, width=0, *, quality=3, turn=0, italic=0, advance=None, family=family):
        font = Font(
            height=-height,
            width=width,
            weight=400,
            italic=italic,
            quality=quality,
            escapement=turn,
            orientation=turn,
            face_name=family.encode().ljust(32, b"\0"),
        )
        recorder.select_object(recorder.create_font(font))
        advances = () if advance is None else (advance,) * len(letters)
        recorder.ext_text_out(*at, letters.encode(), advances=advances)

    return recorder, text


def slivers():
    recorder, text = writer(SLIVERS)
    y = 0
    for height in range(8, 16):
        y += height - 1
        text((1, y), "ABDEFabdef", height, advance=3)
        text((33, y), "CcGg", height, advance=8)
        text((66, y), "OPQNU", height, advance=9)
    for height, x in ((16, 1), (18, 32), (19, 66)):
        text((x, 101), "OPQ", height, advance=height * 2 // 3)
    text((102, 101), "PQ", 23, advance=13)
    text((1, 113), "OPQ", 12, 8, advance=8)
    text((27, 113), "OPQ", 14, 10, advance=9)
    text((82, 105), "OPQ", 12, turn=1800, advance=9)
    text((1, 126), "OPQ", 13, quality=4, advance=9)
    text((30, 126), "OPQ", 14, quality=5, advance=9)
    text((58, 126), "ABDEF", 9, quality=4, advance=4)
    text((79, 126), "ABDEF", 9, quality=5, advance=4)
    text((122, 118), "ABDEF", 9, turn=1800, advance=4)
    text((101, 126), "ABDEF", 10, 5, advance=4)
    return recorder


def asked():
    recorder, text = writer(ASKING)
    letters, parts = CAPITALS, "".join(PARTS)
    # Of which 800 parts of 1000 are the average width.
    for height, width, y in ((9, 0, 9), (13, 0, 21), (14, 7, 34), (9, 12, 43)):
        text((2, y), letters, height, width, advance=8)
        text((68, y), parts[:7], height, width, advance=8)
    text((2, 54), parts, 9, advance=6)
    text((2, 65), parts, 12, advance=8)
    text((98, 73), "AD", 34, 7, advance=9)
    for turn, height, x, y in ((300, 13, 14, 122), (300, 9, 72, 122), (900, 13, 126, 124)):
        text((x, y), letters, height, turn=turn, advance=8)
    text((30, 124), parts, 12, turn=300, advance=8)
    text((4, 92), "ADGxy", 13, turn=300, quality=4, advance=8)
    text((46, 84), "ADG", 13, turn=300, quality=5, advance=8)
    return recorder


def wmf():
    recorder, text = writer(SMART)
    for height, y in ((9, 8), (11, 17), (12, 27), (14, 38), (15, 50)):
        for width, x in ((2, 2), (3, 20), (4, 43), (5, 74)):
            text((x, y), CAPITALS, height, width)
    for quality, x in ((4, 2), (5, 24)):
        text((x, 61), STRAIGHT, 12, 4, quality=quality)
        text((x + 44, 61), STRAIGHT, 15, 3, quality=quality, family=SIZED)
    text((86, 61), CAPITALS, 15, 5, family=SIZED)
    text((1, 70), "".join(KINDS), 12, advance=4)
    text((35, 70), "".join((*TURNS_ON, *TURNS_OFF)), 12, advance=PITCH)
    for height, width, y in ((13, 0, 80), (12, 8, 89), (14, 8, 99), (10, 12, 107)):
        text((2, y), CONDITIONS, height, width, advance=PITCH)
    text((76, 80), TURNED, 12, italic=1, advance=PITCH)
    text((42, 111), TURNED, 12, turn=1800, advance=PITCH)
    text((127, 127), TURNED, 12, turn=900, advance=PITCH)
    text((52, 126), "ADGH", 13, 4, turn=300, family=PLAIN)
    for index, (height, letter) in enumerate((*((12, one) for one in CONDITIONS), *((14, one) for one in TURNED))):
        text((78 + 7 * (index % 6), 91 + 11 * (index // 6)), letter, height, turn=300)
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

    letters, narrow = "".join(KINDS) + CONDITIONS, (0.8, 0.0, 0.0, 1.0, 0.0, 0.0)
    small((2, 75), letters, FITTED, 12.0)
    small((2, 83), letters, UNFITTED, 12.0)
    small((2, 91), letters, FITTED, 13.0)
    small((2, 99), letters, FITTED, 12.0, narrow)
    small((2, 107), letters, UNFITTED, 12.0, narrow)
    small((112, 109), letters, FITTED, 12.0, turned(180), (-PITCH, 0))
    for index, letter in enumerate(CONDITIONS):
        small((4 + 7 * index, 126), letter, (FITTED, UNFITTED)[index % 2], 12.0, turned(30))
    small((127, 127), CONDITIONS, FITTED, 12.0, turned(90), (0, -PITCH))
    return picture(sheet)


def emfplus_asked():
    sheet, letters = Sheet(), "ACDFG"

    def text(at, characters, size, hint, turn=0, step=8):
        sheet.hint(hint)
        sheet.text(characters, at, size, options=CHARACTERS, matrix=turned(turn), step=(step, 0), family=ASKING)

    for hint, x in ((FITTED, 2), (UNFITTED, 66)):
        text((x, 9), letters, 9.0, hint)
        text((x, 21), letters, 13.0, hint)
        text((x, 31), "".join(PARTS), 9.0, hint, step=5)
        text((x, 43), "".join(PARTS)[:7], 12.0, hint)
        text((x + 2, 57), letters, 13.0, hint, turn=30)
        text((x + 2, 74), "".join(PARTS)[2:7], 12.0, hint, turn=30)
    for hint, x in ((CLEAR, 2), (SMOOTH, 66)):
        text((x, 88), letters, 9.0, hint)
        text((x + 2, 103), letters, 13.0, hint, turn=30)
        text((x + 2, 121), "0269x", 13.0, hint, turn=30)
    return picture(sheet)


def emf_cases():
    yield "emfplus-text-strokes", emfplus()
    yield "emfplus-text-asked-strokes", emfplus_asked()
