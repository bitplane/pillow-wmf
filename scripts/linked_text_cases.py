"""Letters that a font lacks and takes from a linked one, on turned and stretched pages and in fonts for vertical text.

Of the fonts, one is western for Windows and one isn't, as Windows lays out their texts in different ways. The reference
workflow links them as ``kerning_font.LINKS`` says.
"""

from dataclasses import replace
from itertools import product
from math import cos, radians, sin

from kerning_font import FALLBACK, LINKED
from level_text_cases import _rows
from vertical_text_cases import CENTER, LEFT, RIGHT, SIDE, Run, emf

UNDERLINED, CLEARTYPE = {"underline": 1}, {"quality": 5}
WIDE, BOLD, BY_CELL = {"width": 6}, {"weight": 700}, {"height": 13}
PAGES = (80, 150), (150, 80), (60, 90), (130, 70), (110, 120), (140, 60)
SQUARE = 128, 128


def _around(runs, columns, rows):
    """The runs in rows, each turned around the middle of its place."""
    for number, run in enumerate(runs):
        row, column = divmod(number, columns)
        angle, side = radians(run.turn / 10), {LEFT: -1, RIGHT: 1, CENTER: 0}[run.alignment & 6] * run.length / 2
        # Half a line up from the middle, where the line hangs from its reference point.
        up = 0 if run.alignment & 24 else 5
        x = (column + 0.5) * SIDE / columns + side * cos(angle) - up * sin(angle)
        y = (row + 0.5) * SIDE / rows - side * sin(angle) - up * cos(angle)
        yield replace(run, at=(round(x), round(y)))


def _turned(families, texts, styles):
    turns = 300, 900, 1550, 2100, 2700, 3300
    for number, (style, turn) in enumerate(product(styles, turns)):
        yield Run(
            texts[number % len(texts)],
            turn=turn,
            family=families[(number + number // 6) % len(families)],
            size=(9, 11)[number % 2],
            window=SQUARE,
            mode=1 + number // 2 % 2,
            opaque=True,
            length=20,
            font=style,
        )


def _stretched(families, texts, styles, turns=(0,)):
    for number, (window, style) in enumerate(product(PAGES, styles)):
        yield Run(
            texts[number % len(texts)],
            turn=turns[number // 2 % len(turns)],
            family=families[(number + number // 4) % len(families)],
            size=10,
            window=window,
            mode=1 + number // 3 % 2,
            alignment=(LEFT, RIGHT, CENTER)[number % 3] | 24 * (number % 2),
            opaque=True,
            length=22,
            font=style,
        )


def emf_cases():
    level, vertical = (LINKED, FALLBACK), ("@" + LINKED,)
    kana, mixed = ("A\u3042A", "\u3042A"), ("\u3042\u4e00", "A\u3042", "\u30fc\u3001", "\u300c\u3042")
    turned, stretched = ({}, CLEARTYPE, UNDERLINED, BY_CELL), ({}, CLEARTYPE, UNDERLINED, WIDE)
    yield "emf-text-linked-turned", emf(_around(_turned(level, kana, turned), 6, 4))
    yield "emf-text-linked-stretched", emf(_rows(_stretched(level, kana, stretched), 4, 0, 21))
    turned, stretched = ({}, CLEARTYPE, UNDERLINED, BOLD), ({}, CLEARTYPE, BY_CELL, WIDE)
    yield "emf-text-linked-vertical", emf(_around(_turned(vertical, mixed, turned), 6, 4))
    runs = _stretched(vertical, mixed, stretched, (0, 2700, 900))
    yield "emf-text-linked-vertical-stretched", emf(_around(runs, 6, 4))
