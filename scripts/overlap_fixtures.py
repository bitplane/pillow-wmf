"""Letters of one text that reach into each other's pixels.

The bars of ``samples_font.py`` touch, overlap or lie a little apart, and its curves lie two and three deep, over
nothing and over the text's own background, slanted and in simulated bold. A few letters differ from Windows' by a
sample also where they stand alone, and are left out as spaces.
"""

import sys
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from composite_fixtures import ANTIALIASED, CLEARTYPE, EQUAL, NONANTIALIASED, SQUARE, ink
from emf_feature_fixtures import ext_text_w
from samples_fixtures import CURVES, LEANING, PLAIN, ROW, font

from pillow_wmf.emf import Metafile, fixed

NATURAL = 6  # ClearType with widths of its own.
# Each letter's bars are a quarter of a pixel or less wider than those of the one before, at 16 pixels. At the letters'
# own advances the bar of Q begins a pixel right of that before it.
PAIRS = "".join(letter + "Q" for letter in "KLMNOP")
NARROW = "KMOLNP" * 2  # At a small size and a step of a pixel, for several bars within one.


def without(letters, left_out):
    return "".join(" " if letter in left_out else letter for letter in letters)


def overlaps():
    records, slot = [], 0

    def row(at, letters, height, step=None, *, family=PLAIN, **options):
        """Letters a ``step`` apart, or at their own advances."""
        nonlocal slot
        slot += 1
        records.extend(font(slot, family, height, **options))
        advances = () if step is None else (step,) * len(letters)
        records.append(ext_text_w(None, *at, letters, advances=advances, scales=EQUAL))

    kinds = (
        # With the letters left out at 14 and 11 pixels, and of those that lean.
        (PLAIN, CLEARTYPE, "", "", "e"),
        (ROW, CLEARTYPE, "", "", ""),
        (PLAIN, NATURAL, "", "", "e"),
        (ROW, ANTIALIASED, "m", "d", "ad"),
    )
    for index, (family, quality, large, small, leaning) in enumerate(kinds):
        y, face = 10 + 28 * index, {"family": family, "quality": quality}
        # Bars that begin at, before and after the edge of a pixel.
        row((1, y), PAIRS, 16, 4, **face)
        row((51, y), PAIRS, 14, 4, **face)
        row((100, y), PAIRS[4:10], 15, **face)
        row((1, y + 9), without(CURVES, large), 14, 3, **face)
        row((52, y + 9), without(CURVES, small), 11, 2, **face)
        row((89, y + 9), NARROW, 9, 1, **face)
        row((105, y + 9), NARROW, 13, 1, **face)
        records.extend((fixed.SetBkColor(0xC0E0FF), fixed.SetBkMode(2), fixed.SetTextColor(0x802000)))
        row((1, y + 17), CURVES, 12, 3, **face)
        records.extend((fixed.SetBkMode(1), fixed.SetTextColor(0)))
        row((55, y + 17), without(LEANING, leaning), 12, 3, italic=1, **face)
        row((97, y + 17), CURVES[:9], 12, 3, weight=700, **face)
    row((1, 124), CURVES, 14, 3, quality=NONANTIALIASED)
    return Metafile.build(ink(*records), frame=(0, 0, 3200, 3200), device=SQUARE)


def cases():
    yield "emf-text-overlaps", overlaps()
