"""Right-to-left paragraph layout of runs the language pack reorders."""

import pytest

from pillow_wmf import UnsupportedOperation
from pillow_wmf.bidi import reorders, right_to_left_runs


@pytest.mark.parametrize(
    ("text", "runs"),
    [
        # Letters keep their order; trailing neutrals take the paragraph's direction.
        ("AZB", [(False, [0, 1, 2])]),
        ("A| Z |", [(True, [5, 4]), (False, [0, 1, 2, 3])]),
        # Neutrals between letters join them; leading ones read right to left.
        ("|A |Z |", [(True, [6, 5]), (False, [1, 2, 3, 4]), (True, [0])]),
        # Digits count as right to left for the neutrals between them.
        ("1 2", [(False, [2]), (True, [1]), (False, [0])]),
    ],
)
def test_runs_in_visual_order(text, runs):
    assert right_to_left_runs(text) == runs


@pytest.mark.parametrize(
    ("text", "runs"),
    [
        # Hebrew letters read right to left; the neutral between them joins them.
        ("A\u05d1\u05d0|", [(False, [0]), (True, [2, 1]), (False, [3])]),
        ("\u05d1 \u05d0", [(True, [2, 1, 0])]),
        # Numbers after a right-to-left letter rise above it and keep their order.
        ("\u05d012\u05d1", [(True, [3]), (False, [1, 2]), (True, [0])]),
        # A combining mark takes its letter's direction.
        ("\u05d0\u05b0A", [(True, [1, 0]), (False, [2])]),
    ],
)
def test_left_to_right_paragraph_runs(text, runs):
    assert right_to_left_runs(text, False) == runs


def test_right_to_left_letters_in_a_right_to_left_paragraph():
    assert right_to_left_runs("A \u05d0 21") == [(False, [4, 5]), (True, [3, 2, 1]), (False, [0])]


def test_unpaired_mirrored_characters_reading_right_to_left_are_refused():
    assert right_to_left_runs("A (") == [(True, [2, 1]), (False, [0])]
    with pytest.raises(UnsupportedOperation):
        right_to_left_runs("A \u2211")


@pytest.mark.parametrize(
    ("text", "reversed_reading", "runs"),
    [
        # Brackets around right-to-left text after a right-to-left letter read with it.
        ("ב(א)", False, [(True, [3, 2, 1, 0])]),
        # Brackets holding the paragraph's direction take it.
        ("ב(A)", False, [(True, [0]), (False, [1, 2, 3])]),
        ("A(א)", True, [(True, [3, 2, 1]), (False, [0])]),
    ],
)
def test_bracket_pairs_take_one_direction(text, reversed_reading, runs):
    assert right_to_left_runs(text, reversed_reading) == runs


def test_left_to_right_runs_without_right_to_left_letters_stay_in_order():
    assert not reorders("A 12 (B)\x01", False)
    assert reorders("A א", False)
    assert reorders("A", True)
