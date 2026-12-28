"""Accents lie where GDI puts them."""

from pathlib import Path

import pytest

from pillow_wmf import FontFace
from pillow_wmf.components import offset_grids
from pillow_wmf.emfplus.glyphs import GlyphSource, Smoothing
from pillow_wmf.wmf.objects import Font

FONTS = Path(__file__).resolve().parents[2] / "test/fonts"
NAMES = "accent", "accent-whole", "accent-native"
MOST = 10**6


@pytest.fixture
def kinds(load_script):
    """The letters of the accent fonts for each way of placing an accent, four of each."""
    return load_script("accent_font.py")["LETTERS"]


def places(kinds, name, kind, quality, em=20):
    """Where the origins of a kind's four accents are, in 64ths of a pixel."""
    face = FontFace.from_path(FONTS / f"{name}.ttf")
    font, found = face.at_size(em, quality=quality), []
    for letter in kinds[kind]:
        font._load_placed(face.cmap[ord(letter)])
        found.append(font.font.glyph.outline.points[4])
    return found


# 0.3, 0.4, 0.6 and 0.7 pixels across, and 2.6, 2.7, 2.3 and 2.4 up.
ROUNDED = [(0, 192), (0, 192), (64, 128), (64, 128)]
SIXTEENTHS = [(20, 192), (28, 192), (40, 128), (44, 128)]


@pytest.mark.parametrize("name", NAMES)
def test_accents_are_rounded_before_the_instructions_of_their_letter_run(kinds, name):
    for kind in ("none", "still", "whole"):
        assert places(kinds, name, kind, 3) == ROUNDED
        assert places(kinds, name, kind, 5) == SIXTEENTHS
    # The letter's instructions move them on by a quarter of a pixel.
    assert places(kinds, name, "quarter", 3) == [(x + 16, y + 16) for x, y in ROUNDED]
    # At 18 pixels to the em the font turns its instructions off.
    assert places(kinds, name, "quarter", 3, em=18) == places(kinds, name, "none", 3, em=18)


@pytest.mark.parametrize("letters", ["far", "far-whole"])
def test_offsets_in_stretched_text_are_rounded_from_their_exact_place(kinds, letters):
    """The em is 17.4 pixels wide here, which is not a whole number."""
    face = FontFace.from_path(FONTS / "accent.ttf")
    font = face.realize(Font(height=-20, width=8, quality=5), (1, 1))
    places = []
    for letter in kinds[letters]:
        font._load_placed(face.cmap[ord(letter)])
        places.append(font.font.glyph.outline.points[4][0])
    # The point is 178/64 across in the accent itself.
    assert [x - 178 for x in places] == [964, 968, 980, 984]


def test_emfplus_letters_run_their_instructions_as_cleartype_does():
    """Also in gray."""
    face, em, index = FontFace.from_path(FONTS / "accent.ttf"), 20 * 0x10000, 5
    fitted = {
        smoothing: GlyphSource.create(face, (em, 0, 0, em), 20, smoothing=smoothing)._fitted_glyph(
            index, em, em, offset_grids(cleartype=True)
        )
        for smoothing in (Smoothing.GRAY, Smoothing.CLEAR_TYPE)
    }
    assert fitted[Smoothing.GRAY] == fitted[Smoothing.CLEAR_TYPE] is not None
