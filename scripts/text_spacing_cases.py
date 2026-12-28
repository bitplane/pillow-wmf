"""Text that is spaced: the character extra and the breaks that a run takes, and where it leaves the current position.

The runs turn freely with paired advances, or are drawn by the language pack in parts. One sheet's runs come on pages
that turn them.
"""

from dataclasses import replace
from itertools import product

from vertical_text_cases import (
    BASELINE,
    BIDI,
    CENTER,
    DOWN,
    KERNED,
    LEFT,
    RASTER,
    READING,
    RIGHT,
    SIDE,
    STROKED,
    TURNS,
    UP,
    UPDATE,
    VECTOR,
    Run,
    emf,
    wmf,
)

from pillow_wmf.constants import ETO_IGNORELANGUAGE

BIDI_RASTER = "Pillow WMF Bidi Raster"
HEBREW = {"charset": 177}
WHOLE = (SIDE, SIDE)
PAIRED = {"text": "AB", "advances": (7, 6), "rises": (2, -1), "window": WHOLE}
# Hebrew among other letters, between two spaces.
MIXED = "A \u05d0\u05d1 |"
SHORT = "A \u05d0|"
BREAKS = (2, 6)


def _slanted():
    """Runs with character extra and paired advances at a free angle, each with a letter where it ends."""
    base = Run(**PAIRED, turn=300, extra=5, alignment=UPDATE | BASELINE)
    parted = Run(text=SHORT, turn=300, window=WHOLE, alignment=BASELINE, justification=(1, 4), font=HEBREW)
    return (
        replace(base, at=(2, 28)),
        replace(base, at=(60, 14), alignment=UPDATE | RIGHT | BASELINE),
        replace(base, at=(80, 20), alignment=CENTER | BASELINE, opaque=True, font={"underline": 1}),
        replace(base, at=(100, 28), window=(100, 100), extra=-2, opaque=True),
        replace(base, at=(28, 36), turn=2000, extra=3, alignment=UPDATE | LEFT),
        replace(base, at=(34, 60), family=VECTOR),
        replace(base, at=(68, 60), advances=(5, 6), rises=(0, 0), text="A "),
        replace(base, at=(124, 40), turn=2000, extra=2, alignment=BASELINE, opaque=True, font={"strikeout": 1}),
        replace(base, at=(70, 40), rises=(), font={"orientation": 0}, extra=2),
        replace(parted, at=(95, 58), family=READING),
    )


def _parts():
    """Runs that the language pack draws, some of Latin letters alone, with breaks and character extra."""
    base = Run(text=MIXED, window=WHOLE, turn=0, size=10, alignment=UPDATE | BASELINE, font=HEBREW)
    outline, plain = replace(base, family=BIDI), replace(base, family=READING)
    raster = replace(base, family=BIDI_RASTER, size=11)
    # No stroke of the vector font falls halfway between two pixels on this page.
    vector = replace(base, family=STROKED, size=11, window=(100, 100))
    return (
        replace(outline, justification=BREAKS),
        replace(plain, justification=BREAKS),
        replace(raster, justification=BREAKS),
        replace(vector, justification=(3, 7)),
        replace(outline, extra=2),
        replace(plain, extra=2),
        replace(raster, extra=2),
        replace(vector, extra=2),
        replace(outline, text="A B \u05d0", justification=BREAKS, opaque=True),
        replace(outline, text="A B |", justification=BREAKS, extra=1),
        replace(outline, justification=(2, 5), window=(100, 100), extra=1),
        replace(plain, justification=(3, 7), window=(100, 100)),
    )


RULES = {"underline": 1, "strikeout": 1}
WORLDS = {UP: (0, -1, 1, 0), DOWN: (0, 1, -1, 0)}


def _boxed():
    """Opaque runs with rules and paired advances, in each kind of font, level and turned."""
    base = Run(**PAIRED, mode=2, opaque=True, font=RULES)
    italic = replace(base, font=RULES | {"italic": 1})
    raster = replace(italic, family=RASTER)
    return (
        replace(italic, turn=0, at=(4, 12)),
        replace(italic, world=WORLDS[UP], at=(48, 22)),
        replace(base, font=RULES | {"weight": 700}, world=WORLDS[DOWN], at=(76, 4)),
        replace(italic, turn=300, at=(100, 20)),
        replace(raster, turn=0, at=(4, 38)),
        replace(raster, world=WORLDS[UP], at=(48, 48)),
        replace(base, family=VECTOR, world=WORLDS[DOWN], at=(76, 30)),
        replace(base, family=VECTOR, mode=1, turn=300, at=(100, 46)),
    )


def _turned_parts():
    """Runs with breaks that the language pack draws, turned by their font or by the page."""
    base = Run(text=MIXED, window=WHOLE, alignment=BASELINE, justification=(2, 4), font=HEBREW)
    outline, raster, vector = (replace(base, family=family) for family in (BIDI, BIDI_RASTER, STROKED))
    # Each column's run and the pixel column of its baseline.
    columns = (
        (outline, 9),
        (replace(raster, mode=2, world=WORLDS[UP]), 47),
        (replace(raster, mode=2, world=WORLDS[DOWN]), 51),
        (vector, 76),
        (replace(vector, turn=DOWN, mode=2), 79),
        (replace(outline, text="A B \u05d0"), 97),
    )
    for run, x in columns:
        down = run.turn == DOWN or run.world == WORLDS[DOWN]
        yield replace(run, at=(x, 54 if down else 91))
    yield replace(outline, turn=300, at=(99, 73))
    yield replace(vector, turn=300, at=(99, 91))


def _centred():
    """Runs that the language pack centres where another run ended, between two logical points."""
    # Breaks without an extra take the sheet's earlier ones back.
    first = Run(text="A", turn=0, size=9, alignment=UPDATE | BASELINE, justification=(1, 0))
    base = replace(first, text="\u05d0 A", alignment=UPDATE | CENTER | BASELINE, font=HEBREW, follows=True)
    # On this page the letter after them shows whether the position keeps its fraction.
    page = {"window": (49, 49)}
    for column, family in enumerate((BIDI, READING, BIDI_RASTER)):
        for mode, y in ((1, 106), (2, 122)):
            yield replace(first, at=(6 + 32 * column, y), mode=mode, **page)
            yield replace(base, family=family, mode=mode, **page)


def _thin():
    """The paper of unsmoothed letters, on pages turned by a right angle, that are thinner than a pixel."""
    letters = ("Pillow WMF Digits", "1"), ("Pillow WMF Turned Curves", "i")
    for row, ((family, text), turn) in enumerate(product(letters, TURNS)):
        base = Run(text=text, family=family, advances=(2,), rises=(-1,), window=WHOLE, mode=2, opaque=True)
        for column in range(8):
            at = (16 * column + (11 if turn == UP else 3), 24 * row + (16 if turn == UP else 6))
            yield replace(base, world=WORLDS[turn], size=3 + column, at=at)


def _unread():
    """Runs with Hebrew letters that skip the language pack, level and upright, on a page stretched across."""
    base = Run(
        text="A\u05d0\u05d1", family=BIDI, window=(80, 150), options=ETO_IGNORELANGUAGE, opaque=True, font=HEBREW
    )
    for column, size in enumerate((9, 10, 11, 12)):
        yield replace(
            base,
            size=size,
            turn=UP if column % 2 else 0,
            at=(3 + 32 * column + 10 * (column % 2), 124 if column % 2 else 112),
        )


def _unread_latin():
    """Latin runs that skip the language pack, level above and upright below, in either graphics mode."""
    base = Run(text="ABCHe", family="Pillow WMF Composite", window=(80, 150), options=ETO_IGNORELANGUAGE)
    smart = replace(base, family="Pillow WMF Stubs Smart")
    kerned = replace(base, family=KERNED, text="ABoxABl")
    level = (base, 9), (base, 11), (kerned, 12), (smart, 13)
    upright = (base, 12), (base, 14), (kerned, 13), (smart, 14)
    for place, ((run, size), mode) in enumerate(zip(level, (1, 2, 1, 2), strict=True)):
        yield replace(run, size=size, turn=0, mode=mode, opaque=True, at=(3 + 64 * (place % 2), 16 + 20 * (place // 2)))
    for place, ((run, size), mode) in enumerate(zip(upright, (1, 2, 2, 1), strict=True)):
        yield replace(run, size=size, mode=mode, opaque=True, at=(18 + 30 * place, 125))


def cases():
    lines = [replace(run, at=(4 + 64 * (n % 2), 70 + 11 * (n // 2))) for n, run in enumerate(_parts())]
    yield "text-spacing", wmf((*_slanted(), *lines))


def emf_cases():
    yield "emf-text-spacing", emf((*_boxed(), *_turned_parts(), *_centred()))
    yield "emf-text-thin", emf((*_thin(), *_unread()))
    yield "emf-text-unread-latin", emf(_unread_latin())
