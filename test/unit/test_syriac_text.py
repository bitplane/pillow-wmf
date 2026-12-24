"""Syriac in GDI text: the face that shapes it, and the items it makes among other scripts."""

from pathlib import Path

import pytest

from pillow_wmf import FontCollection, FontFace, FontSubstitution, SystemFontCollection
from pillow_wmf.bidi import level_runs
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.complex_text import ARABIC, SYRIAC, ComplexRun, itemize
from pillow_wmf.objects import FontRequest
from pillow_wmf.raster import RasterContext
from pillow_wmf.text_layout import TextRun

FONTS = Path(__file__).resolve().parents[1] / "fonts"
SHAPED, LETTERS = "Pillow WMF Syriac", "Pillow WMF Plain Scripts"
ALAPH, BETH, DALATH, PTHAHA = "\u0710\u0712\u0715\u0730"
BEH, FATHA = "\u0628\u064e"


def collection(*names):
    return FontCollection(FontFace.from_path(FONTS / name) for name in names)


def run(text, face=SHAPED, fonts=None, height=-1000, advances=()):
    """The laid out text, in units of the font."""
    fonts = fonts or collection("syriac.ttf", "plain-scripts.ttf", "arabic-marks.ttf")
    dc = RasterContext(1, 1, fonts=fonts)
    request = FontRequest(height=height, charset=1, quality=3, face_name=face)
    return ComplexRun(dc._text_preparation(), TextRun(request, fonts.resolve(request), text, advances=advances), False)


def test_the_face_asked_for_shapes_its_own_letters():
    laid = run(BETH * 3)
    (item,) = laid.items
    assert item.strike is laid.strike
    assert item.advances == [460, 380, 420]
    assert len(set(item.glyphs)) == 3
    assert not laid.context.fonts.substitutions


def test_a_mark_that_begins_the_text_has_a_circle_and_its_width():
    """The face has no dotted circle, so that its glyph 0 stands there, 500 units wide."""
    (item,) = run(PTHAHA + BETH).items
    assert item.glyphs[-1] == 0
    assert item.advances == [500, 0, 500]
    # The mark's explicit advance goes to the circle's cluster.
    (item,) = run(PTHAHA + BETH, advances=(700, 600)).items
    assert item.width == 1300


def test_arabic_marks_that_begin_a_text_have_a_circle_each():
    laid = run("\u0651" + FATHA + BEH, "Pillow WMF Syriac Arabic", collection("syriac-arabic.ttf"))
    (item,) = laid.items
    assert item.glyphs.count(laid.strike.cmap[0x25CC]) == 2


def test_letters_of_the_supplement_join_nothing():
    """The face has forms of both scripts, but U+0860 beside their letters is an item of its own."""
    fonts = collection("syriac-arabic.ttf")
    for letter in (BETH, BEH):
        alone = run(letter, "Pillow WMF Syriac Arabic", fonts).items[0].glyphs
        beside = run(letter + "\u0860" * 2 + letter, "Pillow WMF Syriac Arabic", fonts)
        nya = beside.strike.cmap[0x860]
        assert [item.glyphs for item in beside.items] == [alone, [nya, nya], alone]


@pytest.mark.parametrize("installed", [False, True])
def test_a_face_without_layout_draws_its_own_letters_and_says_so(installed):
    """Not boxes, nor the letters of the face that stands in for Arabic."""
    names = "plain-scripts.ttf", "arabic-marks.ttf"
    fonts = SystemFontCollection(paths=[FONTS / name for name in names]) if installed else collection(*names)
    laid = run(BETH + PTHAHA + ALAPH, LETTERS, fonts)
    (item,) = laid.items
    assert item.strike is laid.strike
    cmap = laid.strike.cmap
    assert item.glyphs == [cmap[ord(character)] for character in (ALAPH, PTHAHA, BETH)]
    assert fonts.substitutions == [FontSubstitution(LETTERS, LETTERS, "no Syriac layout; Windows draws another font")]


def test_scripts_of_one_text_have_items_of_their_own():
    """Letters that join do so only within a script, whose marks go with them."""
    text = BETH + PTHAHA + BEH + FATHA + ALAPH + BEH
    scripts = [script for _, clusters, _ in level_runs(text, False) for script, _ in itemize(text, clusters)]
    assert scripts == [SYRIAC, ARABIC, SYRIAC, ARABIC]


def test_positions_come_from_the_table_for_the_script(load_script):
    """Kerning of the Syriac script moves its letters, and that of another does not."""
    fonts = load_script("joining_fonts.py")
    widths = {}
    for script in ("syrc", "arab"):
        kern = f"feature kern {{ script {script}; pos beth.init 90; }} kern;"
        data = fonts["_build"](
            SHAPED,
            fonts["SYRIAC_GLYPHS"],
            fonts["SYRIAC_FEATURES"] + kern,
            ranges={"ulUnicodeRange1": 1, "ulUnicodeRange2": 0, "ulUnicodeRange3": 1 << 7},
            pages=1,
        )
        widths[script] = run(BETH * 2, fonts=FontCollection([FontFace(data)])).items[0].advances
    assert widths == {"syrc": [460, 510], "arab": [460, 420]}


def test_a_face_reads_each_script_once_and_bitmaps_have_none():
    face = FontFace.from_path(FONTS / "syriac.ttf")
    assert face.shaper("syrc") is face.shaper("syrc") is not None
    assert face.shaper("arab") is None
    assert BitmapFontFace.from_path(FONTS / "raster.fon")[0].shaper("syrc") is None
