"""TrueType faces with embedded bitmap strikes (#301).

The faces are those of scripts/broken_fonts.py: a one-bit strike at 24 pixels
per em has A as a bar 3 wide and 14 high from 2 pixels past the origin, and B
as one 8 wide and 3 high, 8 above the baseline from 1 past it, with the
strike's advances of 18 and 12 where the outlines have 14 and 10. A Windows
sheet drew these bitmaps at 24 pixels per em, advancing by the outlines.
"""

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
