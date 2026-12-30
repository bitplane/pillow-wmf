"""Uniscribe's bidirectional analysis of the runs the language pack lays out.

``bidi_levels.json`` maps strings to the levels Uniscribe's itemizer gives
their UTF-16 units in a left-to-right and in a right-to-left paragraph, one
base-36 digit each: the rules by hand-picked example, every character class
beside letters, numbers and brackets, and random mixtures.
"""

import json
import unicodedata
from pathlib import Path

import pytest

from pillow_wmf import FontFace
from pillow_wmf.bidi import combining, mirrored, reorders, resolved_levels, zero_width
from pillow_wmf.bidi_classes import KINDS, SELF, Trait, kind_of
from pillow_wmf.bidi_mirrors import MIRRORS
from pillow_wmf.language_pack_text import drawn_runs

LEVELS = json.loads(Path(__file__).with_name("bidi_levels.json").read_text())


@pytest.mark.parametrize("reversed_reading", (False, True))
def test_levels_match_native(reversed_reading):
    wrong = {}
    for text, native in LEVELS.items():
        # The analysis sees UTF-16 units; JSON joins surrogate pairs.
        data = text.encode("utf-16-le", "surrogatepass")
        units = "".join(chr(int.from_bytes(data[i : i + 2], "little")) for i in range(0, len(data), 2))
        levels = resolved_levels(units, reversed_reading)
        if levels != [int(digit, 36) for digit in native[reversed_reading]]:
            wrong[ascii(text)] = levels
    assert not wrong


@pytest.mark.parametrize(
    ("text", "left", "right"),
    [
        # Control characters take the paragraph's level and end its embeddings; neutrals look past them.
        ("\u05d0\x01\u05d1", [1, 0, 1], [1, 1, 1]),
        ("A \x01 B", [0, 0, 0, 0, 0], [2, 2, 1, 2, 2]),
        ("\u202bA\x01B", [0, 2, 0, 0], [1, 4, 1, 2]),
        # Number separators join numbers once, or repeated but for these.
        ("\u05d01,2", [1, 2, 2, 2], [1, 2, 2, 2]),
        ("\u05d01,,2", [1, 2, 1, 1, 2], [1, 2, 1, 1, 2]),
        ("\u05d01++2", [1, 2, 2, 2, 2], [1, 2, 2, 2, 2]),
        # A number after an Arabic letter is an Arabic number.
        ("\u06281+2", [1, 2, 1, 2], [1, 2, 1, 2]),
        # Neutrals after an Arabic number take the direction of the letter before it.
        ("\u0661", [2], [2]),
        ("\u0661+\u05d1", [2, 0, 1], [2, 1, 1]),
        ("A\u0661!A", [0, 2, 0, 0], [2, 2, 2, 2]),
        # One directly before a European number counts as European.
        ("%\u06611", [2, 2, 2], [2, 2, 2]),
        ("\u0661,1", [2, 0, 2], [2, 1, 2]),
        ("\u0661,%1", [2, 2, 2, 2], [2, 2, 2, 2]),
        # A combining mark takes the direction of the last strong character.
        ("\u05d0!\u0300", [1, 1, 1], [1, 1, 1]),
        # The marks and an override.
        ("A\u200f!", [0, 1, 0], [2, 1, 1]),
        ("\u202eAB\u202cC", [0, 1, 1, 1, 0], [1, 3, 3, 3, 2]),
    ],
)
def test_departures_from_the_unicode_algorithm(text, left, right):
    assert (resolved_levels(text, False), resolved_levels(text, True)) == (left, right)


def test_an_unpaired_bracket_ends_pairing():
    text = "\u05d0(B\u05d0)\u05d1"
    assert resolved_levels(text, False) == [1, 0, 0, 1, 0, 1]
    # The second bracket no longer pairs, so the neutral after the alef joins it.
    assert resolved_levels("(" + text, False)[1:] == [1, 0, 0, 1, 1, 1]


def test_empty_text_has_no_levels():
    assert resolved_levels("", True) == []


def test_classes_cover_every_code_point():
    assert kind_of(0x10FFFF) == kind_of(0x10FFFE)
    assert all(kind.base == SELF or 0 <= kind.base < len(KINDS) for kind in KINDS)
    assert KINDS[kind_of(ord("\n"))].traits & Trait.CONTROL
    assert KINDS[kind_of(0x05D0)].direction == "R"
    # A soft hyphen is a neutral, and an isolate left to right.
    assert KINDS[kind_of(0xAD)].direction == "ON"
    assert KINDS[kind_of(0x2067)].direction == "L"


def read(font, text, reversed_reading=True):
    """The runs of a text in a font whose Latin letters go alone (``spaces``), or in one that has rules for them."""
    face = FontFace.from_path(Path(__file__).parents[1] / "fonts" / f"{font}.ttf")
    return drawn_runs(face, text, reversed_reading)


@pytest.mark.parametrize(
    ("text", "runs"),
    [
        # Letters keep their order; trailing neutrals take the paragraph's direction.
        ("AZB", [(False, (0, 1, 2), 0)]),
        ("A| Z |", [(True, (5, 4), 1), (False, (0, 1, 2, 3), 0)]),
        # Neutrals between letters join them; leading ones read right to left.
        ("|A |Z |", [(True, (6, 5), 2), (False, (1, 2, 3, 4), 1), (True, (0,), 0)]),
        # A surrogate pair stays in order.
        ("\ud802" + "\udc00\u05d0", [(True, (2, 0, 1), 0)]),
    ],
)
def test_runs_in_visual_order(text, runs):
    assert [(run.backward, run.indices, run.part) for run in read("spaces", text)[0]] == runs


def test_glyph_runs_side_by_side_share_a_part():
    assert [run.part for run in read("kerning", "|AB|")[0]] == [0, 0, 0]
    assert [run.part for run in read("spaces", "|AB|")[0]] == [2, 1, 0]
    # Read leftward from the first run, the run after the number lies past it.
    assert [run.part for run in read("kerning", "A|B\u05d0", False)[0]] == [0, 0]


def test_a_parts_first_run_tells_which_end_of_their_cells_its_glyphs_take():
    # Drawn in one call from a run read left to right, or each run alone.
    text = "A(\u05d0B)\u05d1"
    assert [run.far for run in read("kerning", text, False)[0]] == [False] * 4
    assert [run.far for run in read("spaces", text, False)[0]] == [False, True, False, True]
    assert [run.glyphs for run in read("spaces", text, False)[0]] == [False, True, False, True]


@pytest.mark.parametrize(
    ("font", "text", "reversed_reading", "whole"),
    [
        ("spaces", "AB", True, True),
        ("spaces", "||", True, True),
        ("spaces", "A|", True, False),
        ("spaces", "A\u05d0\u05d1", False, False),
        ("kerning", "A\u05d0\u05d1", False, True),
        # The level changes after every character.
        ("kerning", "A\u05d0", False, False),
        ("kerning", "A\u05d0B\u05d1", False, False),
        # One shares its neighbour's level, or the paragraph's at the end.
        ("kerning", "A\u05d0B", False, True),
        ("kerning", "AB\u05d0", False, True),
        ("kerning", "A \u05d0", False, True),
        ("kerning", "A\u05d0 ", False, True),
    ],
)
def test_one_call_draws_runs_that_follow_the_first_rightward(font, text, reversed_reading, whole):
    assert read(font, text, reversed_reading)[1] == whole


def test_runs_that_can_hold_right_to_left_text():
    assert not reorders("A 12 (B)\x01", False)
    assert reorders("A \u05d0", False)
    assert reorders("A\u200f", False)
    assert reorders("\u0661", False)
    assert reorders("A", True)


def test_mirrored_characters_take_their_partners():
    assert [mirrored(character) for character in "(]<\xab\u2208"] == [")", "[", ">", "\xbb", "\u220b"]
    # Mirrored in Unicode, but without a partner.
    assert unicodedata.mirrored("\u2211") and mirrored("\u2211") == "\u2211"
    assert all(MIRRORS[partner] == character for character, partner in MIRRORS.items())


def test_formatting_characters_have_no_width():
    assert all(zero_width(character) for character in "\u200b\u200d\u200e\u202b\u202c\u2061\u206a\ufeff")
    assert not any(zero_width(character) for character in "A \n\x7f\x80\xad\u2060\u2066")


def test_marks_join_clusters():
    assert combining("\u0300") and combining("\u093e")
    assert not combining("A")
    # Hebrew points have an engine of their own.
    assert not combining("\u05b0")
