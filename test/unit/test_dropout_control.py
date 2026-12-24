"""Dropout control as a font's programs ask for it, and what it leaves out at the tips of strokes."""

from fractions import Fraction
from pathlib import Path

import pytest

from pillow_wmf import FontFace
from pillow_wmf.font_queries import controls_scan
from pillow_wmf.freetype_face import dropout_control
from pillow_wmf.outline_scan import scan_outline

FONTS = Path(__file__).resolve().parents[2] / "test/fonts"
PLAIN, SIZED, SMART = ((FONTS / name).read_bytes() for name in ("stubs.ttf", "stubs-sized.ttf", "stubs-smart.ttf"))
# Glyphs of both: .notdef and a space come first.
A, E, F, G, H = (2 + "ABCDEFGH".index(letter) for letter in "AEFGH")
TIPS, NO_TIPS, OFF = (
    {"dropout": drop, "stubs": stubs, "smart": False} for drop, stubs in ((True, True), (True, False), (False, True))
)
SMART_TIPS, SMART_NO_TIPS = ({**control, "smart": True} for control in (TIPS, NO_TIPS))


def rows(glyph):
    """A glyph's pixels as text, a line for each row."""
    width, height = glyph.size
    return ["".join(".#"[glyph.pixels[y * width + x] > 0] for x in range(width)) for y in range(height)]


@pytest.mark.parametrize("em", [(12, 12), (4, 13), (3, 9), (12, 40)])
def test_a_font_can_leave_out_the_tips_at_every_size(em):
    for glyph in (A, E, F, G):
        assert dropout_control(PLAIN, 0, glyph, *em) == NO_TIPS


@pytest.mark.parametrize(
    ("em", "control"), [((10, 10), TIPS), ((11, 11), NO_TIPS), ((13, 13), NO_TIPS), ((14, 14), OFF), ((40, 40), OFF)]
)
def test_a_font_can_choose_by_size(em, control):
    assert dropout_control(SIZED, 0, A, *em) == control


def test_a_font_is_asked_at_the_pixels_of_each_axis():
    # The program compares the pixels per em across with 11.
    assert dropout_control(SIZED, 0, A, 4, 12) == TIPS
    assert dropout_control(SIZED, 0, A, 12, 12) == NO_TIPS


@pytest.mark.parametrize("em", [(4, 12), (12, 12), (15, 15), (40, 40)])
def test_a_glyphs_own_program_comes_last(em):
    assert dropout_control(SIZED, 0, F, *em) == TIPS
    assert dropout_control(SIZED, 0, G, *em) == NO_TIPS


def test_a_glyphs_own_program_is_not_the_next_ones():
    for em, control in (((7, 12), TIPS), ((12, 12), NO_TIPS), ((21, 21), OFF)):
        for own in (F, G):
            dropout_control.cache_clear()
            dropout_control(SIZED, 0, own, *em)
            assert dropout_control(SIZED, 0, H, *em) == control


@pytest.mark.parametrize("name", ["layout.ttf", "cff.otf"])
def test_a_font_that_does_not_ask_has_it_up_to_32_pixels(name):
    data = (FONTS / name).read_bytes()
    assert not controls_scan(data)
    assert dropout_control(data, 0, 1, 40, 32) == TIPS
    assert dropout_control(data, 0, 1, 12, 33) == OFF


def test_a_number_that_a_program_pushes_does_not_ask(load_script):
    from io import BytesIO

    from fontTools.ttLib import TTFont

    factory = load_script("stub_font.py")
    assert controls_scan(PLAIN)
    with TTFont(BytesIO(PLAIN)) as font:
        # SCANCTRL is 0x85.
        font["prep"].program = factory["program"]("PUSHB[] 133 POP[] PUSHW[] 133 POP[]")
        stream = BytesIO()
        font.save(stream)
    assert not controls_scan(stream.getvalue())
    assert dropout_control(stream.getvalue(), 0, A, 12, 12) == TIPS


def test_upright_letters_lose_the_tips_that_their_font_leaves_out():
    """The arch's own program leaves out its top, the drop above it and the ends of its legs; the bars' keeps all."""
    font = FontFace(SIZED).at_size(12, width=Fraction(15, 4))
    legs = font.glyph("G", 1000)
    assert (rows(legs), legs.bearing[1]) == (["##"] * 4, -5)
    assert rows(font.glyph("F", 1000)) == ["##"] * 8


@pytest.mark.parametrize("quality", [4, 5])
def test_smoothed_letters_have_the_dropout_control_of_their_font(quality):
    """The two fonts' letters are the same, but one has no dropout control at 15 pixels."""
    plain, sized = (FontFace(data).at_size(15, width=3, quality=quality).glyph("E", 1000) for data in (PLAIN, SIZED))
    assert plain.pixels != sized.pixels


def test_a_narrow_font_keeps_the_scale_of_its_width():
    """3.75 pixels to 1000 units are 246 parts in 65536 of a pixel to one, and that is a little more of them."""
    font = FontFace(SIZED).at_size(15, width=Fraction(15, 4)).font
    assert font.size.x_scale == 246 * 64


def test_a_stroke_that_reaches_the_next_line_has_no_tip_there():
    stem = [(150, 20), (170, 20), (170, 300), (150, 300), (150, 70)]
    filled = {(2, row) for row in range(5)}
    # Two flags that slant down to the left. Neither gets to the next column's centres, but one passes the
    # next row's.
    short, long = [(96, 120), (60, 130), (60, 125), (96, 100)], [(96, 120), (60, 170), (50, 165), (96, 100)]
    assert scan_outline([stem + short], closed=True, stubs=False) == filled
    assert scan_outline([stem + long], closed=True, stubs=False) == filled | {(1, 2)}
    for flag in (short, long):
        assert scan_outline([stem + flag], closed=True) == filled | {(1, 2)}


def test_an_edge_on_the_next_line_counts_where_the_outline_turns_clockwise():
    # The bar's top edge lies on the centres of row 1.
    bar = [(40, 96), (60, 96), (60, 300), (40, 300)]
    assert scan_outline([bar], closed=True, stubs=False) == {(1, 2), (1, 3)}
    assert scan_outline([bar[::-1]], closed=True, stubs=False) == {(1, 3)}


def test_a_stroke_without_any_width_loses_only_its_tips():
    down, across = [(40, 20), (40, 236)], [(20, 40), (236, 40)]
    assert scan_outline([down], closed=True, stubs=False) == {(1, 1), (1, 2)}
    assert scan_outline([across], closed=True, stubs=False) == {(1, 0), (2, 0)}
