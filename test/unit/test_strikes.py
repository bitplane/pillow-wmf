"""TrueType faces with embedded bitmap strikes (#301).

The faces are those of scripts/broken_fonts.py: a one-bit strike at 24 pixels
per em has A as a bar 3 wide and 14 high from 2 pixels past the origin, and B
as one 8 wide and 3 high, 8 above the baseline from 1 past it, with the
strike's advances of 18 and 12 where the outlines have 14 and 10. A Windows
sheet drew these bitmaps at 24 pixels per em, advancing by the outlines.
"""

from fractions import Fraction
from pathlib import Path

import pytest

from pillow_wmf import FontFace

BROKEN = Path(__file__).resolve().parents[1] / "fonts/broken"


def _glyphs(name, size, text="AB", **font):
    face = FontFace.from_path(BROKEN / name)
    return [face.at_size(size, **font).glyph(character, 10**6) for character in text]


def _ink(glyph):
    """The glyph's ink as (left, top, right, bottom) from its origin, or None."""
    width, height = glyph.size
    rows = [glyph.pixels[row * width : (row + 1) * width] for row in range(height)]
    columns = [column for column in range(width) if any(row[column] for row in rows)]
    lines = [line for line, row in enumerate(rows) if any(row)]
    if not columns:
        return None
    left, top = glyph.bearing
    return left + columns[0], top + lines[0], left + columns[-1] + 1, top + lines[-1] + 1


@pytest.mark.parametrize("name", ["strikes.ttf", "strikes-drawn.ttf", "strikes-unlent.ttf"])
def test_the_strike_draws_at_its_em_with_the_outlines_advances(name):
    a, b = _glyphs(name, 24)
    assert (a.size, a.bearing, a.pixels) == ((3, 14), (2, -14), b"\xff" * 42)
    assert (b.size, b.bearing, b.pixels) == ((8, 3), (1, -8), b"\xff" * 24)
    assert (a.advance, b.advance) == (14, 10)


def test_an_em_a_little_unequal_draws_the_strike_both_round_to():
    # A text record's font transform scales the em across by a little less than down, as in the Windows sheet.
    a, b = _glyphs("strikes.ttf", 24, width=23.97)
    assert (_ink(a), _ink(b)) == ((2, -14, 5, 0), (1, -8, 9, -5))


@pytest.mark.parametrize(("size", "font"), [(16, {}), (18, {}), (24, {"width": 40})])
def test_other_ems_and_requested_widths_draw_the_outlines(size, font):
    drawn = _glyphs("strikes-drawn.ttf", size, **font)
    plain = [FontFace.from_path(BROKEN / "intact.ttf").at_size(size, **font).glyph(c, 10**6) for c in "AB"]
    assert [(g.size, g.bearing, g.pixels) for g in drawn] == [(g.size, g.bearing, g.pixels) for g in plain]


def test_the_strike_and_lent_sizes_come_from_eblc_and_ebsc():
    from fontTools.ttLib import TTFont  # noqa: PLC0415 - only this test reads the tables

    from pillow_wmf.strikes import lent_sizes, strike_sizes  # noqa: PLC0415

    font = TTFont(BROKEN / "strike-qualities.ttf")
    assert strike_sizes(font.getTableData("EBLC")) == {(12, 12): 0, (20, 20): 1}
    assert lent_sizes(font.getTableData("EBSC")) == {(15, 15): (12, 12), (16, 12): (12, 12), (18, 18): (20, 20)}


def test_a_lent_strike_samples_the_source_pixel_under_each_centre():
    from pillow_wmf.strikes import Bitmap, scaled  # noqa: PLC0415

    # 3 pixels at 20/12 are 5, from columns 0, 0, 1, 2 and 2; at a half, 2 (1.5 rounded away from zero).
    row = Bitmap(3, 1, -3, 1, bytes((255, 0, 255)))
    up = scaled(row, Fraction(20, 12), Fraction(1))
    assert (up.width, up.left, up.pixels) == (5, -5, bytes((255, 255, 0, 255, 255)))
    down = scaled(row, Fraction(1, 2), Fraction(1, 2))
    assert (down.width, down.height, down.left, down.top, down.pixels) == (2, 1, -2, 1, bytes((255, 255)))


def test_strike_bitmaps_keep_the_cell_rows_turn_by_quarters_and_embolden_rightwards():
    from pillow_wmf.strikes import Bitmap, emboldened, turned, within_cell  # noqa: PLC0415

    bar = Bitmap(1, 4, 1, 3, b"\xff" * 4)
    assert within_cell(bar, 2, 1) == Bitmap(1, 3, 1, 2, b"\xff" * 3)
    assert turned(bar, (1, 0, 0, -1)) == ((1, 4), (1, -3), b"\xff" * 4)
    # A quarter turn left takes the glyph's x up and its y left.
    assert turned(bar, (0, -1, -1, 0)) == ((4, 1), (-3, -2), b"\xff" * 4)
    assert emboldened(Bitmap(2, 1, 0, 1, b"\xff\0")).pixels == b"\xff\xff\0"


def test_simulated_bold_on_a_lent_strike_widens_its_box_and_left_bearing_not_its_ink():
    from pillow_wmf.strikes import Bitmap, scaled  # noqa: PLC0415

    # At 18 lent from 20 a row 8 wide from 2 scales to 7 from 2; bold makes those 8 from 3, and the 8 source
    # pixels fill the 8 unchanged. A bearing that scales to 0 stays 0, and a negative one moves left.
    row = Bitmap(8, 1, 2, 1, bytes((255, 0) * 4))
    bold = scaled(row, Fraction(18, 20), Fraction(18, 20), bold=True)
    assert (bold.width, bold.left, bold.pixels) == (8, 3, row.pixels)
    assert scaled(Bitmap(1, 1, 0, 1, b"\xff"), Fraction(1, 2), Fraction(1), bold=True).left == 0
    assert scaled(Bitmap(1, 1, -3, 1, b"\xff"), Fraction(1, 2), Fraction(1), bold=True).left == -3
    assert scaled(Bitmap(0, 0, 0, 0, b""), Fraction(1, 2), Fraction(1), bold=True).width == 0


def test_simulated_bold_at_a_lent_em_draws_the_source_columns_within_the_ink_window():
    # The qualities face's B (an F 8 wide from 2 at 20) at 18: unscaled across in a box from 3, cut at the ink
    # window's 10 pixels; A, 10 wide from 0, whole.
    b, a = _glyphs("strike-qualities.ttf", 18, "BA", quality=3, synthetic_bold=True)
    assert (_ink(b)[0], _ink(b)[2], _ink(a)[0], _ink(a)[2]) == (3, 10, 0, 10)
    assert b.pixels[: b.size[0]] == b"\xff" * 7
