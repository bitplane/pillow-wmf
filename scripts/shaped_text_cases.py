"""Arabic, Hebrew and Thai where Uniscribe measures letters in whole logical units, on pages stretched more one way.

Text turned and slanted, the positions that centred and right-aligned text leaves, and lines under runs of two scripts.
"""

from dataclasses import replace
from itertools import product
from math import cos, radians, sin

from vertical_text_cases import (
    ARABIC,
    BASELINE,
    BIDI,
    CENTER,
    LEFT,
    OUTLINE,
    OVER,
    READING,
    RIGHT,
    SIDE,
    SLANTS,
    STROKED,
    THAI,
    UPDATE,
    WINDOWS,
    Run,
    emf,
    wmf,
)

from pillow_wmf.constants import TA_RTLREADING

HEBREW_TEXT, ARABIC_TEXT, THAI_TEXT = "A\u05d0\u05d1", "\u0628\u0628 A", "\u0e01\u0e1b"
PAGES = *WINDOWS, (60, 90), (130, 70)
SIGNS = "Pillow WMF Emoji Signs"
UPRIGHT = "Pillow WMF Upright"  # Its rules for Latin move glyphs, but replace none.
CHARSETS = {OUTLINE: 0, UPRIGHT: 0, ARABIC: 178, THAI: 222, BIDI: 177, READING: 177, STROKED: 177, SIGNS: 1}


def _run(text, family, font=None, **fields):
    return Run(text, family=family, font={"charset": CHARSETS[family]} | (font or {}), **fields)


def turned(mode):
    """Upside down and at a slant, with advances and without."""
    scripts = (
        (ARABIC_TEXT, ARABIC, (8, 7, 4, 8)),
        ("\u0e1b\u0e34\u0e01A", THAI, (8, 0, 7, 8)),
        (HEBREW_TEXT + "|", BIDI, (8, 7, 7, 5)),
    )
    # Where the first of four runs starts, down from the top of a script's part.
    places = {OVER: (20, 11), 300: (62, 16), 2000: (19, 29), 600: (66, 40)}
    for (row, (text, family, steps)), (turn, (x, y)) in product(enumerate(scripts), places.items()):
        for column, (window, advances) in enumerate(product(WINDOWS, ((), steps))):
            at = x + column * 16, y + row * 42
            yield _run(text, family, turn=turn, window=window, advances=advances, size=10, mode=mode, at=at)


def _moving():
    """Text that moves the current position, a letter where it leaves it."""
    scripts = (ARABIC_TEXT, ARABIC), (THAI_TEXT, THAI), (HEBREW_TEXT, BIDI)
    for (row, (text, family)), (half, turn) in product(enumerate(scripts), enumerate((0, OVER))):
        for (number, window), alignment in product(enumerate(PAGES), (CENTER, RIGHT)):
            across = (34 if turn else 60) if alignment == RIGHT else (14 if turn else 16)
            at = across + number % 2 * 64, 7 + row * 40 + half * 15 + number // 2 * 10
            yield _run(
                text, family, turn=turn, window=window, alignment=alignment | UPDATE | BASELINE, size=9, mode=2, at=at
            )


def _lines():
    """Lines under, and paper behind, runs of two scripts that leave a gap between them."""
    groups = (HEBREW_TEXT + "|", READING), (HEBREW_TEXT + "|", STROKED), ("A \u0628\u0628 1", ARABIC)
    for number, ((text, family), turn, window) in enumerate(product(groups, (0, OVER), PAGES)):
        alignment = (RIGHT, CENTER, LEFT)[number % 3]
        side = {RIGHT: 18, CENTER: 1, LEFT: -18}[alignment] * (-1 if turn else 1)
        row, column = divmod(number, 3)
        at = 20 + column * 42 + side, 13 + row * 16 - (11 if turn else 0)
        yield _run(
            text,
            family,
            {"strikeout": 1} if number % 2 == 0 else {"underline": 1},
            turn=turn,
            window=window,
            alignment=alignment | BASELINE,
            opaque=alignment == LEFT,
            size=9,
            mode=2,
            at=at,
        )


def _slanted():
    """A WMF's, each way aligned, with advances and without."""
    hebrew, steps = (HEBREW_TEXT + "|", BIDI), (10, 8, 11, 7)
    variants = [(*hebrew, side, advances, 30) for side, advances in product((LEFT, RIGHT, CENTER), (steps, ()))]
    variants += [("A" + THAI_TEXT + "A", THAI, LEFT, (), 30), ("A" + THAI_TEXT + "A", THAI, RIGHT, (10, 9, 8, 6), 30)]
    variants += [("A\u0628\u0628", ARABIC, LEFT, (), 24), ("A\u0628\u0628", ARABIC, CENTER, (10, 9, 8), 24)]
    for row, (window, turn) in enumerate(product(WINDOWS, SLANTS)):
        for column, (text, family, alignment, advances, length) in enumerate(variants):
            side, angle = {LEFT: -1, RIGHT: 1, CENTER: 0}[alignment] * length // 2, radians(turn / 10)
            at = (
                round(column * SIDE // 10 + 6 + side * cos(angle)),
                round((2 * row + 1) * SIDE // 8 - side * sin(angle)),
            )
            alignment |= BASELINE
            yield _run(text, family, turn=turn, window=window, alignment=alignment, advances=advances, size=14, at=at)


GOING_ON = (
    ("AB", OUTLINE),
    ("AB", BIDI),
    ("\u05d0\u05d1", BIDI),
    (HEBREW_TEXT, BIDI),
    ("AB", UPRIGHT),
    (THAI_TEXT, THAI),
    ("\u0628\u0628", ARABIC),
    (ARABIC_TEXT, ARABIC),
)
READ_FROM_THE_RIGHT = (
    ("AB", OUTLINE),
    ("A", OUTLINE),
    ("  ", OUTLINE),
    ("A B", OUTLINE),
    ("AB", UPRIGHT),
    ("  ", UPRIGHT),
    ("AB", BIDI),
    ("BA", OUTLINE),
)


def _going_on(texts, alignment=UPDATE | BASELINE):
    """Each text twice in a row with a letter after it, on pages where these end between units and pixels.

    One that goes as characters goes on from there, and one that goes as glyphs or in parts from a whole unit.
    """
    for (row, (text, family)), (column, (lined, window)) in product(
        enumerate(texts), enumerate(product((0, 1), WINDOWS))
    ):
        run = _run(
            text,
            family,
            {"underline": lined},
            turn=0,
            window=window,
            alignment=alignment,
            size=7,
            at=(2 + column * 32, 10 + row * 16),
        )
        yield run
        yield replace(run, follows=True)


def _signs():
    """Signs that a font kerns: a star is of one kind to Windows, and a sun and a face are of another."""
    texts = (
        "\u2600\u2605\u2600",
        "\u2605\u2600\u2605",
        "\u2600\u2600",
        "\u2605\u2605",
        "\U0001f600\u2600",
        "\U0001f600\u2605",
    )
    texts += ("\u2026\U0001f600", "\u2600 \u2605", "\u2600 \u2600", "A\u2600\u2605")
    for (row, text), (column, (turn, opaque)) in product(
        enumerate(texts), enumerate(((0, False), (0, True), (OVER, False)))
    ):
        at = 4 + column * 42 + 36 * (turn == OVER), 11 + row * 12
        yield _run(text, SIGNS, turn=turn, opaque=opaque, alignment=UPDATE | BASELINE, size=10 + column, at=at)


def emf_cases():
    yield "emf-text-shaped-signs", emf(_signs())
    yield "emf-text-shaped-turned-advanced", emf(turned(mode=2))
    yield "emf-text-shaped-moving", emf(_moving())
    yield "emf-text-shaped-lines", emf(_lines())


def cases():
    yield "text-shaped-slanted", wmf(_slanted())
    yield "text-shaped-going-on", wmf(_going_on(GOING_ON))
    yield "text-shaped-going-on-rtl", wmf(_going_on(READ_FROM_THE_RIGHT, UPDATE | BASELINE | TA_RTLREADING))
