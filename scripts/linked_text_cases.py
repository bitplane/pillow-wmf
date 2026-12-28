"""Letters that a font lacks and takes from a linked one, level, turned, on stretched pages and in fonts for vertical text.

The cells of the fonts are lower than the em, as high and higher. The reference workflow links them as
``kerning_font.LINKS`` says. Windows' language pack takes such letters of level fonts from a font of its own without
looking at the links, so those texts skip it.
"""

from dataclasses import replace
from itertools import product
from math import cos, radians, sin

from kerning_font import FALLBACK, LEADED, LINKED
from vertical_text_cases import CENTER, LEFT, RIGHT, SIDE, Run, emf

from pillow_wmf.constants import ETO_IGNORELANGUAGE

UNDERLINED, CLEARTYPE = {"underline": 1}, {"quality": 5}
WIDE, BOLD, BY_CELL = {"width": 6}, {"weight": 700}, {"height": 13}
FAMILIES = LINKED, FALLBACK, LEADED
PAGES = (80, 150), (150, 80), (60, 90), (130, 70), (110, 120), (140, 60)
SQUARE = 128, 128


def _around(runs, columns, rows):
    """The runs in rows, each turned around the middle of its place; one that is None leaves it empty."""
    for number, run in enumerate(runs):
        if run is None:
            continue
        row, column = divmod(number, columns)
        angle, side = radians(run.turn / 10), {LEFT: -1, RIGHT: 1, CENTER: 0}[run.alignment & 6] * run.length / 2
        # Half a line up from the middle, where the line hangs from its reference point.
        up = 0 if run.alignment & 24 else 5
        x = (column + 0.5) * SIDE / columns + side * cos(angle) - up * sin(angle)
        y = (row + 0.5) * SIDE / rows - side * sin(angle) - up * cos(angle)
        yield replace(run, at=(round(x), round(y)))


def _sizes():
    """The sizes from 8 to 24 pixels, each once in every font."""
    places = {8: (2, 9), 9: (24, 9), 10: (2, 23), 12: (24, 23), 13: (2, 40), 15: (24, 40), 11: (2, 56), 16: (24, 58)}
    places |= {18: (2, 80), 24: (2, 108)}
    for column, family in enumerate(FAMILIES):
        for size, (x, y) in places.items():
            text = "A\u3042" if size < 11 else "\u3042"
            at, direct = (x + 42 * column, y), ETO_IGNORELANGUAGE
            yield Run(text, family=family, size=size, window=SQUARE, opaque=True, at=at, turn=0, options=direct)


def _turned():
    styles = {}, CLEARTYPE, UNDERLINED, BOLD
    for number, (turn, family) in enumerate(product((300, 900, 1550, 2700), FAMILIES)):
        yield Run(
            ("A\u3042", "\u3042A")[number % 2],
            turn=turn,
            family=family,
            size=(9, 11, 12, 14)[number // 3],
            window=SQUARE,
            mode=1 + number % 2,
            opaque=True,
            options=ETO_IGNORELANGUAGE,
            length=20,
            font=styles[(number + number // 3) % 4],
        )


def _stretched():
    for number, (window, family) in enumerate(product(PAGES[:4], FAMILIES)):
        yield Run(
            ("A\u3042", "\u3042A")[number % 2],
            turn=0,
            family=family,
            size=(9, 10, 12, 11)[number // 3],
            window=window,
            mode=1 + number % 2,
            alignment=(LEFT, RIGHT, CENTER)[number // 2 % 3] | 24,
            opaque=True,
            options=ETO_IGNORELANGUAGE,
            length=22,
            font=({}, WIDE)[number // 3 % 2],
        )


def _vertical():
    styles, turns = ({}, CLEARTYPE, UNDERLINED, BOLD), (300, 900, 1550, 2100, 2700, 3300)
    texts = "\u3042\u4e00", "A\u3042", "\u30fc\u3001", "\u300c\u3042"
    for number, (style, turn) in enumerate(product(styles, turns)):
        run = Run(
            texts[number % 4],
            turn=turn,
            family="@" + LINKED,
            size=(9, 11)[number % 2],
            window=SQUARE,
            mode=1 + number // 2 % 2,
            opaque=True,
            length=20,
            font=style,
        )
        # Up the page, ClearType lacks the first letter's last row in Windows, which isn't explained yet.
        yield None if (style, turn) == (CLEARTYPE, 900) else run


def _vertical_stretched():
    texts = "\u3042\u4e00", "A\u3042", "\u30fc\u3001", "\u300c\u3042"
    for number, (window, style) in enumerate(product(PAGES, ({}, CLEARTYPE, BY_CELL, WIDE))):
        turn = (0, 2700, 900)[number // 2 % 3]
        run = Run(
            texts[number % 4],
            turn=turn,
            family="@" + LINKED,
            size=10,
            window=window,
            mode=1 + number // 3 % 2,
            alignment=(LEFT, RIGHT, CENTER)[number % 3] | 24 * (number % 2),
            opaque=True,
            length=22,
            font=style,
        )
        # Level ones begin a pixel to the side in Windows. In turned ones without advanced graphics, it takes the size of
        # the linked letters from the wrong axis, which we don't.
        yield run if turn and run.mode == 2 else None


def emf_cases():
    yield "emf-text-linked-sizes", emf(_sizes())
    yield "emf-text-linked-turned", emf(_around(_turned(), 3, 4))
    yield "emf-text-linked-stretched", emf(_around(_stretched(), 3, 4))
    yield "emf-text-linked-vertical", emf(_around(_vertical(), 6, 4))
    yield "emf-text-linked-vertical-stretched", emf(_around(_vertical_stretched(), 6, 4))
