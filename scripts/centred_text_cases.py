"""Text whose width is an odd number of pixels, moved back by half of it or by all of it.

Where a run starts depends on what is rounded: its length in pixels or in logical units, half of that, or the place that
they lead to. The windows are those on which such rules disagree, from the reference points that ``points`` gives.
"""

from dataclasses import replace

from vertical_text_cases import BASELINE, CENTER, DOWN, OUTLINE, OVER, RASTER, RIGHT, UP, VECTOR, Run, emf, wmf

# A face that is placed by whole pixels (``FontFace.whole_advances``), as text faces are, where ``OUTLINE`` is placed by
# logical units. Each of its letters is five pixels wide.
WHOLE = "Pillow WMF Accent Whole"
ETO_GLYPH_INDEX = 0x10
DOWNWARD, UPWARD, LEFTWARD = (1, 1), (1, -1), (-1, 1)
AB, AA = "\2\0\3\0", "\2\0\2\0"  # As glyph indices.
# The face, the page's signs and the alignment, then the runs and the extents of their windows.
LEVEL = (
    (WHOLE, DOWNWARD, CENTER, (("!", 929), ("!", 76), ("!!!", 90), ("!!!", 63), ("!", 77))),
    (WHOLE, DOWNWARD, RIGHT, (("!", 90), ("!", 117))),
    (WHOLE, UPWARD, CENTER, (("!!!", 929), ("!", 155), ("!", 88), ("!", 64), ("!", 103))),
    (WHOLE, UPWARD, RIGHT, (("!", 88), ("!", 114))),
    (WHOLE, LEFTWARD, CENTER, (("!", 929), ("!!!", 90), ("!", 51), ("!", 63), ("!", 77))),
    (WHOLE, LEFTWARD, RIGHT, (("!", 114), ("!", 88))),
    (OUTLINE, DOWNWARD, CENTER, (("AB", 929), ("AB", 212), ("AB", 47), ("AB", 49), ("AB", 114))),
    (OUTLINE, DOWNWARD, RIGHT, (("AA", 82), ("AA", 81))),
    (OUTLINE, UPWARD, CENTER, (("AB", 929), ("AB", 64), ("AB", 81), ("AB", 47), ("AB", 228))),
    (OUTLINE, UPWARD, RIGHT, (("AB", 49), ("AB", 81))),
    (OUTLINE, DOWNWARD, CENTER, ((AB, 47), (AB, 81), (AB, 64))),
    (OUTLINE, DOWNWARD, RIGHT, ((AA, 82),)),
    (OUTLINE, UPWARD, CENTER, ((AB, 49), (AB, 95))),
    (OUTLINE, UPWARD, RIGHT, ((AA, 82),)),
)
SIZES = {WHOLE: 10, OUTLINE: 8, RASTER: 11, VECTOR: 9}


def _run(family, text, window, **fields):
    options = ETO_GLYPH_INDEX if "\0" in text else 0
    alignment = fields.pop("alignment", CENTER) | BASELINE
    size, window = SIZES[family], window if isinstance(window, tuple) else (window, window)
    return Run(text, family=family, window=window, size=size, alignment=alignment, options=options, **fields)


def _level():
    for family, signs, alignment, texts in LEVEL:
        for text, window in texts:
            yield _run(family, text, window, turn=0, signs=signs, alignment=alignment)
    for signs in (DOWNWARD, UPWARD, LEFTWARD):
        page = {"turn": 0, "signs": signs}
        yield from (_run(RASTER, "AB", window, **page) for window in (300, 90))
        yield from (_run(VECTOR, "A", window, **page) for window in (300, 90))
        yield from (_run(OUTLINE, "AB", window, advances=(8, 7), **page) for window in (300, 90))
        yield _run(WHOLE, "!!", 300, extra=2, **page)


def _turned():
    """Runs turned by each right angle and by a free one, in each kind of face and with advances."""
    for turn in (UP, OVER, DOWN, 300):
        yield _run(WHOLE, "!!!", 300, turn=turn)
        yield _run(OUTLINE, "AB", 300, turn=turn)
        yield _run(VECTOR, "A", 300, turn=turn)
        yield _run(OUTLINE, "AB", 300, turn=turn, advances=(8, 7))
        if turn != 300:
            yield _run(RASTER, "AB", 300, turn=turn)


def _placed(runs, height):
    """The runs in rows of a ``height``, seven to a row."""
    for number, run in enumerate(runs):
        yield replace(run, at=(9 + 18 * (number % 7), 9 + height * (number // 7)))


def runs():
    yield from _placed(_level(), 9)
    for number, run in enumerate(_turned()):
        yield replace(run, at=(8 + 12 * (number % 10), 93 + 22 * (number // 10)))


def _advanced():
    """Level runs in GM_ADVANCED, which stretches the letters with the page or with a world transform."""
    windows = 300, (300, 180), (100, 140), (60, 70)
    for window in windows:
        page = {"turn": 0, "mode": 2}
        yield _run(WHOLE, "!", window, **page)
        yield _run(WHOLE, "!!!", window, **page)
        yield _run(OUTLINE, "AB", window, **page)
        yield _run(OUTLINE, "AB", window, alignment=RIGHT, **page)
        yield _run(OUTLINE, "AB", window, advances=(8, 7), **page)
        yield _run(RASTER, "AB", window, **page)
        yield _run(VECTOR, "A", window, **page)
    pages = [{"window": window, "signs": UPWARD} for window in windows]
    worlds = (1.4, 0, 0, 1), (1, 0, 0, 1.4), (1.4, 0, 0, 1.4), (1, 0, 0, -1)
    for page in (*pages, *({"window": 300, "world": world} for world in worlds)):
        yield _run(WHOLE, "!", turn=0, mode=2, **page)
        yield _run(OUTLINE, "AB", turn=0, mode=2, **page)
        yield _run(OUTLINE, "AB", turn=0, mode=2, advances=(8, 7), **page)
    # GM_COMPATIBLE doesn't stretch them.
    for window in windows[1:3]:
        for signs in (DOWNWARD, UPWARD):
            yield _run(WHOLE, "!", window, turn=0, signs=signs)
            yield _run(OUTLINE, "AB", window, turn=0, signs=signs)


def cases():
    yield "text-centred", wmf(runs())


def emf_cases():
    yield "emf-text-centred", emf(_placed(_advanced(), 13))
