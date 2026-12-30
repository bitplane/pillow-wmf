"""The fonts of what the text's own font lacks."""

from pathlib import Path

import pytest

from pillow_wmf import FontCollection, SystemFontCollection
from pillow_wmf.objects import FontRequest, UnicodeText
from pillow_wmf.raster import RasterContext

FONTS = Path(__file__).resolve().parents[1] / "fonts"


def drawn(text, family, fonts):
    """The box of a text's ink."""
    context = RasterContext(200, 80, fonts=fonts, background="white")
    request = FontRequest(height=-32, weight=400, charset=1, quality=3, face_name=family)
    context.select_object(context.create_font(request))
    context.ext_text_out(40, 20, UnicodeText(text), options=0, advances=())
    return context.image.convert("L").point(lambda level: 255 - level).getbbox()


def test_an_installed_font_of_the_script_draws_letters_with_their_marks():
    fonts = SystemFontCollection(paths=[FONTS / "layout.ttf", FONTS / "thai.ttf"])
    assert drawn("\u0e01\u0e48", "Pillow WMF Test", fonts)
    assert "Pillow WMF Thai" in [each.selected for each in fonts.substitutions]


@pytest.mark.parametrize("letter", ["\U00011103", "\U00011005", "\U00010a10"])
def test_a_letter_that_no_font_has_leaves_a_box(letter):
    assert drawn(letter, "Arial", FontCollection())
