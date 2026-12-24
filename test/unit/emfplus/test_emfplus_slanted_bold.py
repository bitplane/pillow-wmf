"""Bold italic of a plain font that GDI+ slants alone, which Windows draws in ``emfplus-string-contrary-ways``."""

from itertools import pairwise
from pathlib import Path

import pytest
from test_emfplus_strings import PLAIN, drawn, ink, spans
from test_emfplus_text import ADVANCE, CHARACTERS, UNFITTED, draw, sheet, string

from pillow_wmf import FontCollection, FontFace
from pillow_wmf.emfplus.constants import StringFormatFlag as Flag
from pillow_wmf.emfplus.objects import Font

FONTS = Path(__file__).resolve().parents[2] / "fonts"
BOLD_ITALIC = 3


@pytest.fixture
def fonts():
    return FontCollection([FontFace.from_path(path) for path in sorted(FONTS.glob("[mf][ai][dn]e-*.ttf"))])


@pytest.mark.parametrize("flags", [Flag.NO_CLIP, Flag.NO_CLIP | Flag.DIRECTION_VERTICAL])
@pytest.mark.parametrize("text", ["BAAAAAAB", "\u05d1" + 6 * "\u05d0" + "\u05d1"])
def test_strings_have_the_widths_of_the_font(fonts, text, flags):
    boxes = [
        ink(drawn(fonts, text, (2, 2, 0, 0), 24.0, family=family, style=BOLD_ITALIC, **PLAIN | {"flags": flags}))
        for family in ("Pillow WMF Made", "Pillow WMF Fine")
    ]
    assert boxes[0] == boxes[1]


@pytest.mark.parametrize("family", ["Pillow WMF Made", "Pillow WMF Fine"])
def test_driver_strings_have_the_widths_of_the_font(fonts, family):
    writer = sheet(hint=UNFITTED)
    font = writer.define(0, Font(40.0, 0, BOLD_ITALIC, family))
    writer.add(string("AAAAA", (2, 50), font, options=CHARACTERS | ADVANCE))
    image, _ = draw(writer, fonts, 128)
    lefts = [left for left, _ in spans(image)]
    assert {after - before for before, after in pairwise(lefts)} == {16}


@pytest.mark.parametrize("name", ["weights.ttf", "weights.otf"])
def test_driver_strings_count_simulated_bold_in_every_outline_of_a_default_design(load_script, name):
    """Windows draws ``emfplus-string-varied-driver-text`` so: a fiftieth of the em for each glyph."""
    fonts, family = (
        FontCollection([FontFace.from_path(FONTS / name)]),
        load_script("style_font.py")["FONTS"][name].family,
    )
    lefts = {}
    for style in (0, 1):
        writer = sheet(hint=UNFITTED)
        writer.add(
            string("AAAA", (2, 90), writer.define(0, Font(100.0, 0, style, family)), options=CHARACTERS | ADVANCE)
        )
        lefts[style] = [left for left, _ in spans(draw(writer, fonts, 512)[0])]
    grown = [bold - plain for plain, bold in zip(*lefts.values(), strict=True)]
    assert [step - grown[0] for step in grown] == [0, 2, 4, 6]
