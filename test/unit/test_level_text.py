"""Level text of outline fonts on stretched pages: where its words and its scripts end, as Windows' pictures show."""

from dataclasses import replace
from pathlib import Path

import pytest

from pillow_wmf import Font, FontCollection, FontFace, RasterContext
from pillow_wmf.constants import OPAQUE, TA_CENTER, TA_UPDATECP, TRANSPARENT
from pillow_wmf.language_pack_text import script_runs
from pillow_wmf.objects import EncodedText, UnicodeText
from pillow_wmf.text_encoding import mixes_pages

FONTS = Path(__file__).parents[1] / "fonts"


@pytest.fixture(scope="module")
def fonts():
    names = "layout", "kerning", "kerning-whole", "reading", "spaces"
    return FontCollection([FontFace.from_path(FONTS / f"{name}.ttf") for name in names])


def _context(fonts, family, window, *, quality=3, **font):
    dc = RasterContext(128, 128, fonts=fonts)
    dc.set_map_mode(8)
    dc.set_window_extent(*window)
    dc.set_viewport_extent(128, 128)
    dc.select_object(dc.create_font(Font(height=-9, face_name=family, weight=400, quality=quality, **font)))
    dc.set_background_mode(TRANSPARENT)
    return dc


def _layout(fonts, family, window, text, *, mode=OPAQUE, **font):
    dc = _context(fonts, family, window, **font)
    dc.set_background_mode(mode)
    return dc.prepare_text(dict(x=40, y=20, text=text, options=0))[0]


def _paper(*arguments, **font):
    """Where the paper of a run begins and ends."""
    (left, _), (right, _), *_ = _layout(*arguments, **font).background
    return left, right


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


def test_a_stretched_page_rounds_a_half_by_its_whole_matrix(fonts):
    """The line of centred text ends with its last letter, whose place in logical units is a half."""
    dc = _context(fonts, b"Pillow WMF Test", (80, 150), underline=1)
    dc.set_text_alignment(TA_CENTER)
    ((left, *_, right),) = (
        sorted({x for x, _ in line})
        for line in dc.prepare_text(dict(x=40, y=20, text=UnicodeText("A B AB"), options=0))[0].decorations
    )
    assert (left, right) == (54, 73)


@pytest.mark.parametrize(
    ("text", "quality", "paper"), [(EncodedText(b"ABAB"), 3, (64, 82)), (UnicodeText("ABAB"), 5, (63, 83))]
)
def test_paper_goes_by_whole_pixels_with_a_font_that_does(fonts, text, quality, paper):
    """Under code page text and under ClearType, too."""
    assert _paper(fonts, b"Pillow WMF Kerning Whole", (80, 150), text, quality=quality) == paper


@pytest.mark.parametrize(
    ("text", "window", "end"),
    [
        ("AB", (150, 80), 52),
        ("\u0413\u0414", (150, 80), 52),
        ("A\u2000B", (60, 90), 107),
        ("A\u0414", (60, 90), 102),
    ],
)
def test_only_a_mix_of_alphabets_shortens_the_paper(fonts, text, window, end):
    assert _paper(fonts, b"Pillow WMF Spaces", window, UnicodeText(text))[1] == end


@pytest.mark.parametrize(
    ("text", "mixed"),
    [("AB", False), ("\u0413\u2000\u0414", False), ("A\u2000B", False), ("A\u0414", True), ("", False)],
)
def test_spaces_that_a_code_page_lacks_do_not_mix_it_with_others(text, mixed):
    assert mixes_pages(text, 1252) == mixed


@pytest.mark.parametrize(("mode", "lines"), [(TRANSPARENT, 3), (OPAQUE, 4)])
def test_a_gap_between_parts_has_a_line_only_on_paper(fonts, mode, lines):
    text = UnicodeText("A\u05d0\u05d1|")
    layout = _layout(fonts, b"Pillow WMF Reading", (80, 150), text, mode=mode, charset=177, underline=1)
    assert len(layout.decorations) == lines


def test_cleartype_letters_keep_their_proportions_at_a_rounded_em(fonts):
    """An em of 8.53 pixels is drawn 9 pixels high, and as wide."""
    face = fonts.resolve(Font(height=-9, face_name=b"Pillow WMF Kerning Whole", weight=400))
    request = Font(height=-6, face_name=face.family.encode(), weight=400, quality=5)
    scale = 128 / 90
    rounded, whole = (
        face.realize(replace(request, height=height), (by, by)).glyph("A", 10000)
        for height, by in ((-6, scale), (-9, 1))
    )
    assert (rounded.size, rounded.pixels) == (whole.size, whole.pixels)
