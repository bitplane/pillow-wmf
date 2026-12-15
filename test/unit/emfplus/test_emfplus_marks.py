"""Combining marks as DirectWrite's shaping library takes them: composed, sorted, and on dotted circles."""

import pytest

from pillow_wmf.emfplus.marks import composed, ordered_points, pointed

GRAVE, ACUTE, CIRCUMFLEX, DOT, HORN = "̛̣̀́̂"
BET, SHIN = "בש"
SHIN_DOT, DAGESH, RAFE, HOLAM, SHEVA, PATAH, QAMATS, HATAF, ETNAHTA = "ְֲַָֹּֿׁ֑"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a" + ACUTE, (2, "á")),
        ("a" + ACUTE + "b", (2, "á")),
        ("a" + CIRCUMFLEX + ACUTE, (3, "ấ")),
        # The order of the two matters to Unicode, and not here.
        ("a" + DOT + CIRCUMFLEX, (3, "ậ")),
        ("a" + CIRCUMFLEX + DOT, (3, "ậ")),
        ("a" + ACUTE + HORN, (0, "a")),
        # One more mark without a character for all of them leaves the letter as it is.
        ("a" + ACUTE + ACUTE, (0, "a")),
        ("x" + ACUTE, (0, "x")),
        ("≠", (0, "=")),
        ("a", (0, "a")),
        (ACUTE, (0, ACUTE)),
    ],
)
def test_composition(text, expected):
    assert composed(text, 0) == expected


def test_composition_of_four():
    text = "ᾄ"
    assert composed(text, 0) == (4, "ᾄ") and composed(text + ACUTE, 0) == (4, "ᾄ")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (SHIN + QAMATS + DAGESH + SHIN_DOT, SHIN + SHIN_DOT + DAGESH + QAMATS),
        (BET + PATAH + HOLAM + BET + PATAH + DAGESH, BET + HOLAM + PATAH + BET + DAGESH + PATAH),
        # Equal ones keep their order, and a joiner keeps apart what is beside it.
        (BET + QAMATS + ETNAHTA + PATAH, BET + QAMATS + ETNAHTA + PATAH),
        (BET + PATAH + "‍" + DAGESH, BET + PATAH + "‍" + DAGESH),
        # From a mark that cannot be there on nothing moves.
        (BET + PATAH + SHIN_DOT + DAGESH, BET + PATAH + SHIN_DOT + DAGESH),
        (PATAH + DAGESH, PATAH + DAGESH),
    ],
)
def test_order_of_points(text, expected):
    assert ordered_points(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (SHIN + SHIN_DOT + DAGESH + QAMATS, [False, True, True, True]),
        (BET + SHIN_DOT + PATAH, [False, None, None]),
        (BET + DAGESH + DAGESH, [False, True, None]),
        (BET + PATAH + QAMATS + SHEVA, [False, True, True, None]),
        (BET + PATAH + PATAH, [False, True, None]),
        (BET + HATAF + PATAH, [False, True, None]),
        # A letter with a point of its own has one of two, and a ligature takes no dagesh.
        ("יִ" + PATAH + QAMATS, [False, True, None]),
        ("װ" + DAGESH, [False, None]),
        ("װ" + RAFE, [False, True]),
        # Other characters are no place for points. A holam needs none, nor does a joiner.
        (PATAH + "A" + PATAH, [None, False, None]),
        (HOLAM + PATAH, [False, None]),
        ("A‍" + BET + "‍" + PATAH, [False, True, False, True, True]),
    ],
)
def test_points_that_fit(text, expected):
    assert pointed(text) == expected
