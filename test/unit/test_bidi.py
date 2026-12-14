"""Right-to-left paragraph layout of runs the language pack reorders."""

import pytest

from pillow_wmf import UnsupportedOperation
from pillow_wmf.bidi import reorders, resolved_levels, right_to_left_runs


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


@pytest.mark.parametrize(
    ("text", "runs"),
    [
        # A European number after an Arabic letter is an Arabic number: it
        # rises above the letter, and counts as right to left for neutrals.
        ("ب 12", [(False, [2, 3]), (True, [1, 0])]),
        # Separators join European numbers, but only common ones Arabic numbers.
        ("א1+2", [(False, [1, 2, 3]), (True, [0])]),
        ("ب1+2", [(False, [3]), (True, [2]), (False, [1]), (True, [0])]),
        # A joiner takes the level of the letter before it.
        ("ب‍A", [(True, [1, 0]), (False, [2])]),
        # A number W7 makes left to right still rises above the paragraph
        # in a run holding a right-to-left letter, so it reads with a
        # right-to-left letter it touches.
        ("1א", [(True, [1]), (False, [0])]),
        ("A1א", [(False, [0]), (True, [2]), (False, [1])]),
        ("1 א", [(False, [0]), (False, [1]), (True, [2])]),
        # Uniscribe takes a run of one repeated separator as one.
        ("א1++2", [(False, [1, 2, 3, 4]), (True, [0])]),
        # Marks take their script's class.
        ("Aְ", [(False, [0]), (True, [1])]),
    ],
)
def test_arabic_letters_and_numbers(text, runs):
    assert right_to_left_runs(text, False) == runs


@pytest.mark.parametrize(
    ("text", "levels"),
    [
        # Neutrals after a tab start afresh; before one, they look past it.
        ("A\t!A", [2, 1, 1, 2]),
        ("A!\tA", [2, 2, 1, 2]),
        # Terminators join numbers across a tab.
        ("%\t1", [2, 1, 2]),
    ],
)
def test_tabs_in_a_right_to_left_paragraph(text, levels):
    assert resolved_levels(text, True) == levels


@pytest.mark.parametrize(
    ("text", "left", "right"),
    [
        ("١", [2], [2]),
        ("A١", [0, 2], [2, 2]),
        ("ب١!ب", [1, 2, 1, 1], [1, 2, 1, 1]),
        # Neutrals after an Arabic number take the direction of the letter before it.
        ("١+ב", [2, 0, 1], [2, 1, 1]),
        ("A١!A", [0, 2, 0, 0], [2, 2, 2, 2]),
        # One directly before a European number counts as European.
        ("%١1", [2, 2, 2], [2, 2, 2]),
        ("١,1", [2, 0, 2], [2, 1, 2]),
    ],
)
def test_arabic_numbers(text, left, right):
    assert resolved_levels(text, False) == left
    assert resolved_levels(text, True) == right


@pytest.mark.parametrize(
    "text",
    [
        # Other boundary neutrals, joiners after neutrals or at the start,
        # and combining marks outside the right-to-left scripts.
        "ب\xadب",
        "‍ب",
        "ب ‍ب",
        "א!̀",
    ],
)
def test_unmodelled_uniscribe_resolutions_are_refused(text):
    with pytest.raises(UnsupportedOperation):
        right_to_left_runs(text, False)
