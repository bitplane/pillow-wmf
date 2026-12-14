"""Arabic joining analysis and the OpenType substitutions Uniscribe applies."""

from io import BytesIO
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

from pillow_wmf.joining import joining_type
from pillow_wmf.shaping import ArabicShaper, joining_forms

FONT = Path(__file__).resolve().parents[1] / "fonts/arabic.ttf"
BEH, ALEF, LAM, FATHA, ZWJ, ZWNJ = "ب", "ا", "ل", "َ", "‍", "‌"


def test_arabic_font_is_reproducible(load_script):
    assert load_script("arabic_font.py")["font_bytes"]() == FONT.read_bytes()


@pytest.mark.parametrize(
    ("character", "kind"),
    [(BEH, "D"), (ALEF, "R"), ("ـ", "C"), (ZWJ, "C"), (ZWNJ, "U"), (FATHA, "T"), ("́", "T"), ("A", "U")],
)
def test_joining_types(character, kind):
    assert joining_type(character) == kind


@pytest.mark.parametrize(
    ("text", "forms"),
    [
        (BEH * 3, ["init", "medi", "fina"]),
        # Alef joins only to the letter before it.
        (ALEF + BEH, ["isol", "isol"]),
        (BEH + ALEF, ["init", "fina"]),
        # Marks are passed over; the tatweel and ZWJ join, ZWNJ breaks.
        (BEH + FATHA + BEH, ["init", None, "fina"]),
        (BEH + "ـ" + BEH, ["init", None, "fina"]),
        (BEH + ZWJ, ["init", None]),
        (BEH + ZWNJ + BEH, ["isol", None, "isol"]),
        (BEH + " " + BEH, ["isol", None, "isol"]),
    ],
)
def test_joining_forms(text, forms):
    assert joining_forms(text) == forms


@pytest.fixture(scope="module")
def font():
    data = FONT.read_bytes()
    with TTFont(BytesIO(data)) as font:
        order = font.getGlyphOrder()
        cmap = {code: font.getGlyphID(name) for code, name in font.getBestCmap().items()}
    return ArabicShaper.from_bytes(data), order, cmap


# Uniscribe's glyphs for runs in the marker face, in visual order.
@pytest.mark.parametrize(
    ("text", "glyphs"),
    [
        (BEH * 3, "beh.fina beh.medi beh.init"),
        (BEH + ALEF, "alef.fina beh.init"),
        (LAM + ALEF, "lamalef"),
        (BEH + LAM + ALEF, "lamalef.fina beh.init"),
        # A mark between lam and alef prevents their ligature.
        (LAM + FATHA + ALEF, "alef.fina fatha lam.init"),
        (BEH + ZWJ, "space beh.init"),
        (ZWJ + BEH, "beh.fina space"),
        (BEH + ZWNJ + BEH, "beh space beh"),
    ],
)
def test_substitutions(font, text, glyphs):
    shaper, order, cmap = font
    shaped = shaper.shape(text, cmap, cmap[32])
    assert " ".join(order[glyph.glyph] for glyph in reversed(shaped)) == glyphs


def test_marks_and_joiners_do_not_advance(font):
    shaper, _, cmap = font
    shaped = shaper.shape(BEH + FATHA + ZWJ + BEH, cmap, cmap[32])
    assert [glyph.advances for glyph in shaped] == [True, False, False, True]
    assert [glyph.cluster for glyph in shaped] == [0, 1, 2, 3]


def test_ligatures_take_their_first_character(font):
    shaper, _, cmap = font
    assert [glyph.cluster for glyph in shaper.shape(BEH + LAM + ALEF, cmap, cmap[32])] == [0, 1]


def test_faces_without_arabic_layout_have_no_shaper():
    layout = FONT.with_name("layout.ttf").read_bytes()
    assert ArabicShaper.from_bytes(layout) is None
