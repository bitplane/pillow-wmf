"""Uniscribe's spacing of an item's glyphs."""

import signal
from dataclasses import replace

import pytest

from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.geometry import GeometryBudget
from pillow_wmf.uniscribe import (
    ALEF,
    BA,
    BARA,
    BLANK,
    CHARACTER,
    KASHIDA,
    NORMAL,
    SEEN,
    Item,
    Kashida,
    fit_advances,
    glyph_output,
    insert_kashidas,
    justification_class,
    justify,
    space_item,
)

TATWEEL = Kashida(glyph=99, least=5, width=5)


def item(advances, kinds, *, marks=None, clusters=None, backward=True, arabic=True, kashida=TATWEEL):
    count = len(advances)
    return Item(
        backward,
        list(range(count)),
        list(range(1, count + 1)),
        list(advances),
        list(kinds),
        list(marks or [False] * count),
        list(clusters or (range(count - 1, -1, -1) if backward else range(count))),
        arabic=arabic,
        kashida=kashida,
        width=sum(advances),
    )


@pytest.mark.parametrize(
    ("character", "form", "kind"),
    [
        ("\u0628", "fina", ALEF),
        ("\u0628", "medi", BA),
        ("\u0628", "init", 0),
        ("\u0633", "init", SEEN),
        ("\u0631", "fina", BARA),
        ("\u0645", "medi", NORMAL),
        ("\u0640", None, KASHIDA),
        (" ", None, BLANK),
        ("A", None, 0),
    ],
)
def test_justification_classes(character, form, kind):
    assert justification_class(character, form) == kind


def test_advances_fit_clusters():
    # Right to left, the first cluster is a letter and its mark, which takes nothing.
    run = item([10, 0, 8], [9, 0, 12], clusters=[2, 2, 0], marks=[False, True, False])
    assert fit_advances([12, 5, 20], run) == [20, 0, 17]
    # What a cluster cannot take passes to the next.
    run = item([10, 8], [9, 0])
    assert fit_advances([11, 20], run) == [23, 8]
    # Left to right, every character takes its own.
    run = item([10, 8], [CHARACTER] * 2, backward=False, arabic=False)
    assert fit_advances([7, 9], run) == [7, 9]


@pytest.mark.parametrize(
    ("advances", "kinds", "extra", "expected"),
    [
        # A kashida goes before the letter to the right of the best final form.
        ([10, 10, 10], [ALEF, BA, 0], 12, [10, 22, 10]),
        # One for each word, the spaces taking nothing, the odd unit first.
        ([10, 10, 5, 10, 10], [ALEF, 0, BLANK, ALEF, 0], 21, [10, 21, 5, 10, 20]),
        # Too little for one in each word goes before the first alone.
        ([10, 10, 5, 10, 10], [ALEF, 0, BLANK, ALEF, 0], 7, [10, 17, 5, 10, 10]),
        # Too little for any widens the space, or failing one every letter from the last.
        ([10, 10, 5, 10, 10], [ALEF, 0, BLANK, ALEF, 0], 4, [10, 10, 9, 10, 10]),
        ([10, 10, 10], [ALEF, BA, 0], 4, [11, 11, 12]),
        # A space takes three average widths, then the rest a unit at a time.
        ([10, 5, 10], [0, BLANK, 0], 40, [10, 45, 10]),
        # A final reh prefers a medial tooth after it.
        ([10, 10, 10], [BARA, BA, 0], 10, [10, 10, 20]),
        # A shortfall shrinks glyphs from the last, if the first can stretch.
        ([10, 10, 10], [ALEF, BA, 0], -4, [9, 9, 8]),
        ([10, 10, 10], [0, BLANK, 0], -4, None),
        ([10, 10], [0, 0], 8, None),
        ([10], [ALEF], 8, [10]),
    ],
)
def test_justify(advances, kinds, extra, expected):
    assert justify(item(advances, kinds), extra) == expected


def test_a_kashida_extends_the_letter_under_its_marks():
    run = item([10, 0, 5, 10], [0, 0, KASHIDA, 0], marks=[False, True, False, False])
    assert justify(run, 10) == [10, 10, 5, 10]


def test_space_nothing_can_take_follows_the_last_glyph():
    run = item([10, 10], [0, 0])
    space_item(run, [14, 13])
    assert (run.advances, run.justified, run.width) == ([10, 17], [10, 17], 27)


def test_lone_glyphs_keep_their_width():
    run = item([10], [ALEF])
    space_item(run, [30])
    assert (run.justified, run.width) == ([10], 30)


def test_kashidas_fill_from_the_left():
    run = item([10, 10], [ALEF, 0])
    run.justified = [10, 23]
    # Two whole ones, then one drawn back two units to fit the last three.
    assert insert_kashidas(run, 32) == (
        [1, 99, 99, 99, 2],
        [10, 5, 5, 3, 10],
        [(0, 0), (0, 0), (0, 0), (-2, 0), (0, 0)],
    )
    run.justified = [10, 20]
    assert insert_kashidas(run, 32)[:2] == ([1, 99, 99, 2], [10, 5, 5, 10])
    # Less than one stays after the glyph; a blank glyph and a face without kashidas take none.
    run.justified = [10, 13]
    assert insert_kashidas(run, 32)[:2] == ([1, 2], [10, 13])
    run.justified = [10, 23]
    assert insert_kashidas(run, 2)[:2] == ([1, 2], [10, 23])
    assert insert_kashidas(replace(run, kashida=Kashida()), 32)[:2] == ([1, 2], [10, 23])


def test_enormous_justification_is_bounded():
    run = item([10, 10], [ALEF, 0])
    run.justified = [10, 2**16]
    with pytest.raises(ResourceLimitError), GeometryBudget(1000).activate():
        insert_kashidas(run, 32)


def test_spaces_share_what_is_left_over_at_once():
    def late(*_):
        raise AssertionError("handed out a unit at a time")

    spaced = item([10, 5, 5, 10], [0, BLANK, BLANK, 0])
    previous = signal.signal(signal.SIGALRM, late)
    signal.alarm(2)
    try:
        # The last one takes the odd unit.
        assert justify(spaced, 2**40 + 1) == [10, 2**39 + 5, 2**39 + 6, 10]
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def test_glyph_output():
    still = [(0, 0)] * 2
    assert glyph_output([1, 2], [10, 8], [10, 8], still, True, 32) == ([1, 2], [10, 8], None)
    # Read right to left, glyphs draw at the far ends of their cells behind a blank lead.
    assert glyph_output([1, 2], [10, 8], [14, 9], still, True, 32) == ([32, 1, 2], [4, 11, 8], None)
    assert glyph_output([1, 2], [10, 8], [14, 9], still, False, 32) == ([1, 2], [14, 9], None)
    # Offsets move glyphs both ways; vertical ones pair the advances.
    moved = [(0, 0), (3, 5)]
    assert glyph_output([1, 2], [10, 8], [10, 8], moved, True, 32) == ([1, 2], [13, 5], [5, 0])
    assert glyph_output([1, 2], [10, 8], [10, 8], moved[::-1], True, 32) == ([32, 1, 2], [3, 7, 8], [5, -5, 0])
