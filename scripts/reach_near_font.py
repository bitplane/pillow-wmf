"""Build ``test/fonts/reach-near.ttf``, whose bars start before their origins by known amounts.

Like ``reach.ttf``, at 16 pixels to the em a pixel is 64 units, each letter
advances 4 pixels, its ink is 10 pixels high, and the digits 1 to 9 are
blanks. Each letter is a bar from ``NEAR`` units before its origin to its
advance. The font has no instructions. The geometry is original and
dedicated to the public domain under CC0 1.0.
"""

from pathlib import Path

from reach_font import ADVANCE, bar, build

FAMILY = "Pillow WMF Reach Near"
FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/reach-near.ttf"
# How far each letter's ink starts before its origin, in units, from A on.
NEAR = (1, 4, 5, 6, 8, 16, 63, 64, 65, 70)
LETTERS = {chr(ord("A") + index): near for index, near in enumerate(NEAR)}


def letter(near):
    """The letter whose ink starts ``near`` units before its origin."""
    return next(name for name, value in LETTERS.items() if value == near)


def font_bytes():
    return build(FAMILY, {name: bar(ADVANCE, -near) for name, near in LETTERS.items()})


if __name__ == "__main__":
    FONT_PATH.write_bytes(font_bytes())
    print(FONT_PATH)
