"""Right-to-left paragraph layout of runs the language pack reorders."""

import pytest

from pillow_wmf import UnsupportedOperation
from pillow_wmf.bidi import right_to_left_runs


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


def test_mirrored_characters_reading_right_to_left_are_refused():
    with pytest.raises(UnsupportedOperation):
        right_to_left_runs("A (")
