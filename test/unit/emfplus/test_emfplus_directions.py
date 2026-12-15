"""Levels of mixed text, as GDI+'s own analysis has them. Capitals stand for Hebrew, and "<" and ">" for overrides."""

import pytest

from pillow_wmf.bidi import resolved_levels
from pillow_wmf.emfplus.directions import KINDS, Kind, kind_of, levels

HEBREW = str.maketrans({**{letter: chr(0x5D0 + at) for at, letter in enumerate("ABCDEF")}, "X": "ا"})
CONTROLS = str.maketrans("<>{}^", "‪‫‭‮‬")


def spell(text, *, right_to_left=False):
    return "".join(map(str, levels(text.translate(HEBREW).translate(CONTROLS), right_to_left=right_to_left)))


@pytest.mark.parametrize(
    ("text", "left", "right"),
    [
        ("", "", ""),
        ("ab", "00", "22"),
        ("AB", "11", "11"),
        ("a B", "001", "211"),
        ("A b", "100", "112"),
        ("A a B", "10001", "11211"),
        # Numbers belong to the letter before them, and have the direction of neither.
        ("a 12", "0000", "2222"),
        ("A 12", "1122", "1122"),
        ("12 A", "0001", "2211"),
        ("A 1,2", "11222", "11222"),
        ("A 1,,2", "112112", "112112"),
        ("A 1+2", "11222", "11222"),
        ("A %1", "1122", "1122"),
        ("A 1%a", "11220", "11222"),
        # After an Arabic letter they are Arabic numbers, which only a comma or full stop can join.
        ("X 1,2", "11222", "11222"),
        ("X 1+2", "11212", "11212"),
        ("X %1", "1112", "1112"),
        # Neutrals between two directions have that of the text.
        ("A! a", "1000", "1112"),
        ("A (b) C", "1000001", "1112111"),
        ("a (B) c", "0001000", "2111112"),
        ("AB!", "110", "111"),
        # Blanks before a tab and before the end of a paragraph have the level of the text, and those at its end not.
        ("A \tB", "1001", "1111"),
        ("a \tb", "0000", "2112"),
        ("A \nb", "1000", "1112"),
        ("A B ", "1110", "1111"),
        # Embeddings and overrides, each up to the matching end.
        ("a>Ab^c", "021210", "233432"),
        ("a{AB^c", "022220", "222222"),
        ("A}ab^B", "111111", "133331"),
        ("a^b", "000", "222"),
    ],
)
def test_levels(text, left, right):
    assert (spell(text), spell(text, right_to_left=True)) == (left, right)


def test_embeddings_have_a_limit():
    """What is beyond level 61 is not counted, though its end is."""
    deep = "‫‪" * 40
    result = levels(deep + "a" + "‬" * 80 + "א")
    assert max(result) == 62 and result[-1] == 1


def test_kinds():
    assert [kind_of(character) for character in "aא١1ا+,$"] == list(range(8))
    assert kind_of("́") == Kind.MARK and kind_of("(") == Kind.OTHER and kind_of("\xa0") == Kind.SEPARATOR
    assert len(KINDS) == len(Kind) - 2


@pytest.mark.parametrize("text", ["a(b)א", "1€א", "א ́a", "‮ab‬c", "א​ a"])
def test_gdi_has_another_analysis(text):
    """Examples of where Uniscribe, which GDI asks, has other levels."""
    both = [
        (levels(text, right_to_left=rtl), list(resolved_levels(text, reversed_reading=rtl))) for rtl in (False, True)
    ]
    assert any(one != other for one, other in both)
