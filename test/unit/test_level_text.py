"""Level text of outline fonts on stretched pages: where its words and its scripts end, as Windows' pictures show."""

from pathlib import Path

import pytest

from pillow_wmf import Font, FontCollection, FontFace, RasterContext
from pillow_wmf.constants import TA_UPDATECP, TRANSPARENT
from pillow_wmf.language_pack_text import script_runs
from pillow_wmf.objects import UnicodeText

FONTS = Path(__file__).parents[1] / "fonts"


@pytest.fixture(scope="module")
def fonts():
    return FontCollection([FontFace.from_path(FONTS / f"{name}.ttf") for name in ("layout", "kerning")])


def _context(fonts, family, window, **font):
    dc = RasterContext(128, 128, fonts=fonts)
    dc.set_map_mode(8)
    dc.set_window_extent(*window)
    dc.set_viewport_extent(128, 128)
    dc.select_object(dc.create_font(Font(height=-9, face_name=family, weight=400, quality=3, **font)))
    dc.set_background_mode(TRANSPARENT)
    return dc


@pytest.mark.parametrize("text,end", ((b"A B AB", 30), (UnicodeText("A B AB"), 28)))
def test_only_code_page_text_moves_the_position_word_by_word(fonts, text, end):
    dc = _context(fonts, b"Pillow WMF Test", (140, 140))
    dc.set_text_alignment(TA_UPDATECP)
    dc.move_to(5, 20)
    dc.ext_text_out(0, 0, text)
    assert dc._state.position == (end, 20)


def test_each_script_of_level_text_has_its_own_line(fonts):
    """The parts start on whole logical units, so there may be a gap between the lines of two of them."""
    dc = _context(fonts, b"Pillow WMF Kerning", (100, 60), underline=1)
    dc.ext_text_out(5, 20, UnicodeText("AB\u0413\u0414"))
    image = dc.image.convert("L").point(lambda value: 255 * (value < 255))
    left, _, right, bottom = image.getbbox()
    line = [image.getpixel((x, bottom - 1)) for x in range(left, right)]
    assert (len(line), line.count(0)) == (44, 1)


@pytest.mark.parametrize(
    ("name", "text", "parts"),
    [
        ("other-scripts", "A\u0431\u03b1A", [(0, 1, 2, 3)]),
        # The font has no rules of Cyrillic's own, so GDI gives that part its glyphs.
        ("kerning", "A\u0413A", [(0,), (1,), (2,)]),
    ],
)
def test_scripts_that_all_have_rules_are_drawn_as_one_part(name, text, parts):
    face = FontFace.from_path(FONTS / f"{name}.ttf")
    assert [run.indices for run in script_runs(face, text)] == parts
