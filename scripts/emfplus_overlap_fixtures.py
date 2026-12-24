"""Letters of one EMF+ text that reach into each other's pixels.

The bars of ``samples_font.py`` overlap by none to six samples, touch, or lie a sample apart, and its curves lie two
and three deep. An opaque colour shows how much of a pixel Windows takes for covered, and a translucent one whether it
paints it once.
"""

import sys
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from emfplus_fixtures import picture
from emfplus_text_fixtures import (
    BLACK,
    CHARACTERS,
    CLEAR,
    FITTED,
    HALF_BLUE,
    HALF_RED,
    ITALIC,
    SMOOTH,
    SMOOTH_FITTED,
    UNFITTED,
    Sheet,
    turn,
)
from overlap_fixtures import NARROW, PAIRS, without
from samples_fixtures import CURVES, PLAIN, ROW

from pillow_wmf.emfplus.brushes import BlendColors, LinearGradientBrush
from pillow_wmf.emfplus.drawing import DrawString
from pillow_wmf.emfplus.objects import StringFormat

WIDER = PAIRS[::2]


def run(sheet, at, letters, size, step, **options):
    sheet.text(letters, at, size, options=CHARACTERS, step=step, **options)


def bars(sheet, at, step, **options):
    """Pairs of bars 5 pixels apart."""
    for index, letter in enumerate(WIDER):
        run(sheet, (at[0] + 5 * index, at[1]), letter + "Q", 16.0, step, **options)


def string(sheet, at, text, size, *, family):
    """``DrawString``, whose letters stand at their own advances."""
    font = sheet.font(size, family=family)
    sheet.add(DrawString(BLACK, sheet.define(50, StringFormat()), (*at, 0.0, 0.0), text, font=font, color_brush=True))


def overlaps():
    sheet = Sheet(CLEAR)
    for index in range(6):
        bars(sheet, (1 + index / 6 + 31 * (index % 4), 10 + 10 * (index // 4)), (4, 0), family=PLAIN)
    bars(sheet, (63, 20), (4 + 1 / 6, 0), family=PLAIN)
    bars(sheet, (94.5, 20), (3.5, 0), family=PLAIN)
    run(sheet, (1, 30), CURVES, 14.0, (3, 0), family=PLAIN)
    run(sheet, (50, 30), CURVES, 11.0, (1.83, 0), family=PLAIN)
    for index in range(3):
        run(sheet, (83 + 15 * index + index / 3, 30), NARROW, 9.0, (0.83, 0), family=PLAIN)
    for half, (hint, family) in enumerate(((SMOOTH, PLAIN), (SMOOTH_FITTED, ROW))):
        sheet.hint(hint)
        y = 41 + 21 * half
        for index in range(8):
            # Those of the second row also end within a row of pixels, each of a pair at a height of its own.
            down, apart = divmod(index, 4)
            at = 1 + apart / 4 + 31 * apart, y + 10 * down + down * apart / 4
            bars(sheet, at, (4 - 0.25 * (apart == 3), 0.25 * down), family=family)
        run(sheet, (1 + 62 * half, 82), CURVES, 14.0, (3.25, 0.25), family=family)
    for index, (hint, family) in enumerate(((CLEAR, PLAIN), (SMOOTH, PLAIN), (SMOOTH_FITTED, ROW), (UNFITTED, PLAIN))):
        sheet.hint(hint)
        string(sheet, (62 * (index % 2), 85 + 10 * (index // 2)), PAIRS, 16.0 - 2.6 * (index % 2), family=family)
    stops = BlendColors((0.0, 0.5, 1.0), (BLACK, 0xFFFF0000, 0xFF0000A0))
    brush = LinearGradientBrush.create((0.0, 0.0, 13.0, 9.0), 0, 0, preset_colors=stops, transform=turn(35))
    for index, (hint, family) in enumerate(((CLEAR, PLAIN), (SMOOTH, PLAIN), (SMOOTH_FITTED, ROW), (FITTED, PLAIN))):
        sheet.hint(hint)
        x, color = 1 + 32 * index, (HALF_BLUE, HALF_RED)[index % 2]
        # ``odd_letters`` has the other two without smoothing.
        letters = without(CURVES, "bl" if hint == FITTED else "")
        run(sheet, (x, 116), letters[:9], 11.0, (2.75, 0), family=family, color=color)
        run(sheet, (x, 126), letters[5:], 11.0, (2.75, 0), family=family, brush=sheet.define(60, brush))
    return picture(sheet)


# Letters by size, upright and slanted, in which an arc passes a pixel's centre so closely that the midpoint of two points
# off the curve decides, which Windows rounds to the right and up.
ODD = (
    ((11, "bl"), (13, "i"), (17, "h"), (18, "g"), (19, "l"), (20, "ai"), (21, "ln")),
    ((10, "d"), (14, "hk"), (17, "afm"), (19, "cfh"), (21, "ek")),
)


def odd_letters():
    sheet = Sheet(FITTED)
    x, y = 2, 18
    for style, sizes in enumerate(ODD):
        for size, letters in sizes:
            for letter in letters:
                if x + size * 0.8 > 128:
                    x, y = 2, y + 24
                sheet.text(letter, (x, y), float(size), style=style * ITALIC, family=PLAIN)
                x += int(size * 0.8) + 2
    return picture(sheet)


def cases():
    yield "emfplus-text-overlaps", overlaps()
    yield "emfplus-text-odd-letters", odd_letters()
