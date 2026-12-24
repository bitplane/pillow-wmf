"""The scripts of the universal engine in GDI text, as Uniscribe shapes them: glyphs, widths and reports."""

import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

from pillow_wmf import FontCollection, FontFace
from pillow_wmf.complex_text import ComplexRun, has_complex
from pillow_wmf.objects import FontRequest, UnicodeText
from pillow_wmf.raster import RasterContext
from pillow_wmf.text_layout import TextRun

FONTS = Path(__file__).resolve().parents[1] / "fonts"
FILES = {
    "Universal Syllables": "universal-syllables.ttf",
    "Plain Universal": "plain-universal.ttf",
}
NKO, MONGOLIAN, PHAGS_PA, TIBETAN = "\u07ca\u07cb", "\u1820\u1821", "\ua840\ua841", "\u0f40\u0f41"
KA, GA, JOINER, SIGN_E, SIGN_ABOVE = "\u1b13\u1b14\u1b44\u1b3e\u1b34"
ALIF, BHE = "\U0001e922\U0001e923"
ZWNJ, ZWJ = "\u200c\u200d"


def context_of(face):
    """What lays out the text of a DC, and the request for a face with the face."""
    fonts = FontCollection(FontFace.from_path(FONTS / name) for name in FILES.values())
    request = FontRequest(height=-1000, charset=1, quality=3, face_name=f"Pillow WMF {face}")
    return RasterContext(1, 1, fonts=fonts)._text_preparation(), (request, fonts.resolve(request))


def run(face, text, advances=(), measuring=False):
    """The laid out text, in units of the font."""
    preparation, request = context_of(face)
    return ComplexRun(replace(preparation, measuring=measuring), TextRun(*request, text, advances=advances), False)


def shown(text, face="Universal Syllables"):
    """The names of the glyphs of each item from left to right."""
    with TTFont(FONTS / FILES[face]) as font:
        names = font.getGlyphOrder()
    return [" ".join(names[glyph] for glyph in item.glyphs) for item in run(face, text).items]


@pytest.mark.parametrize(
    ("text", "glyphs"),
    [
        ("\u0840\u0841", "u0841.isol u0840.isol"),
        (NKO, "u07CB.fina u07CA.init"),
        (NKO[0] + ZWNJ + NKO[1], "u07CB.isol space u07CA.isol"),
        (MONGOLIAN, "u1820.init u1821.fina"),
        (PHAGS_PA + "\ua842", "uA840.init uA841.medi uA842"),
        (ALIF + BHE, "u1E923.fina u1E922.init"),
        # Signs do not come between letters that join.
        (NKO[0] + "\u07eb" + NKO[1], "u07CB.fina u07EB u07CA.init"),
        # One without a letter is on a circle.
        ("\u07eb" + NKO[0], "u07CA.isol u07EB circle"),
        ("\u1885" + MONGOLIAN[0], "circle u1885 u1820.isol"),
        ("\U0001e944" + ALIF, "u1E922.isol u1E944 circle"),
    ],
)
def test_letters_have_the_forms_of_their_places(text, glyphs):
    assert shown(text) == [glyphs]


@pytest.mark.parametrize(
    ("letters", "joiner"),
    [
        ("\ua98f\ua990\ua992", "\ua9c0"),
        ("\uabc0\uabc1\uabc3", "\uaaf6"),
        ("\u2d30\u2d31\u2d33", "\u2d7f"),
        ("\U00011107\U00011108\U0001110a", "\U00011133"),
    ],
)
def test_a_joiner_puts_the_next_letter_below_or_before(letters, joiner):
    letter, second, fourth = letters
    name = f"u{ord(letter):04X}"
    assert shown(letter + joiner + second) == [f"{name} u{ord(second):04X}.below"]
    assert shown(letter + joiner + fourth) == [f"u{ord(fourth):04X}.pre {name}"]
    assert shown(letter + joiner) == [f"{name} u{ord(joiner):04X}"]


@pytest.mark.parametrize(
    ("text", "glyphs"),
    [
        # The font has one glyph for a sign and the letter that it goes before.
        (KA + SIGN_E, "u1B3E_u1B13"),
        ("\u1c00\u1c24\u1c27", "u1C27_u1C00 u1C24"),
        # A sign that comes too late or has no letter is on a circle, which it goes before.
        ("\u1b13\u1b38\u1b3e", "u1B13 u1B38 u1B3E circle"),
        ("\ua9ba\ua98f", "uA9BA circle uA98F"),
        ("\u1c2d", "circle u1C2D"),
        ("\U00010a0c\U00010a10", "u10A0C_u10A10 circle"),
    ],
)
def test_signs_go_with_the_letter_before_them(text, glyphs):
    assert shown(text) == [glyphs]


def test_letters_without_rules_keep_their_order_and_the_signs_that_go_before():
    """Windows keeps a font without layout for most of these scripts, and moves the signs in it too."""
    laid = run("Plain Universal", KA + SIGN_E)
    cmap = laid.strike.cmap
    assert [glyph for item in laid.items for glyph in item.glyphs] == [cmap[ord(SIGN_E)], cmap[ord(KA)]]
    assert not laid.context.fonts.substitutions


@pytest.mark.parametrize(
    ("text", "lack"),
    [
        (MONGOLIAN, "no Mongolian layout"),
        (PHAGS_PA, "no Phags-Pa layout"),
        (TIBETAN + "\u0f39", "no Tibetan layout"),
        (NKO, None),
        (KA + SIGN_ABOVE, None),
    ],
)
def test_a_font_without_layout_draws_its_own_letters_and_some_are_reported(text, lack):
    fonts = FontCollection([FontFace.from_path(FONTS / FILES["Plain Universal"])])
    dc = RasterContext(60, 60, fonts=fonts, background="white")
    dc.select_object(dc.create_font(FontRequest(-40, charset=1, quality=3, face_name="Pillow WMF Plain Universal")))
    dc.ext_text_out(0, 0, UnicodeText(text))
    assert [one.reason for one in fonts.substitutions] == ([f"{lack}; Windows draws another font"] if lack else [])
    assert dc.image.convert("L").getextrema()[0] == 0


@pytest.mark.parametrize(("count", "reported"), [(10, False), (9, True)])
def test_a_font_with_some_digits_of_a_script_is_reported(tmp_path, count, reported):
    with TTFont(FONTS / FILES["Universal Syllables"]) as font:
        for table in font["cmap"].tables:
            for digit in range(10):
                table.cmap.pop(0x1C40 + digit, None)
                if digit < count and table.format in (4, 12):
                    table.cmap[0x1C40 + digit] = "u1C00"
        font.save(tmp_path / "digits.ttf")
    face = FontFace.from_path(tmp_path / "digits.ttf")
    fonts = FontCollection([face])
    dc = RasterContext(60, 60, fonts=fonts, background="white")
    dc.select_object(dc.create_font(FontRequest(height=-40, charset=1, quality=3, face_name=face.family)))
    dc.ext_text_out(0, 0, UnicodeText("\u1c41"))
    reasons = [one.reason for one in fonts.substitutions]
    assert reasons == ["not all Lepcha Digits; Windows draws another font"] * reported
    assert dc.image.convert("L").getextrema()[0] == 0


@pytest.mark.parametrize(
    ("text", "expected"),
    [(NKO, True), (KA + GA, False), (KA + SIGN_E, True), (KA + JOINER + GA, True), (KA + ZWJ, True), ("A 1", False)],
)
def test_only_text_that_the_font_changes_is_shaped(text, expected):
    face = FontFace.from_path(FONTS / FILES["Universal Syllables"])
    assert has_complex(text, face) == expected
    # A recording DC, which measures the letters as they are, has no face to give.
    assert not has_complex(text, None)


def test_a_recording_dc_measures_these_letters_as_they_are_beside_arabic_too():
    """A sign shares the width of its letter, and the two units of a character above U+FFFF are measured apart."""
    measured = run("Universal Syllables", "\u0628" + KA + SIGN_E + "\ud804\udf16", measuring=True)
    cmap = measured.strike.cmap
    items = {item.characters[0]: item for item in measured.items}
    assert (items[1].glyphs, items[1].clusters) == ([cmap[ord(KA)], cmap[ord(SIGN_E)]], [0, 0])
    assert (items[3].characters, items[3].glyphs) == ([3, 4], [0, 0])


def test_the_engine_loads_only_for_its_scripts():
    code = f"""
import sys
from pillow_wmf import FontFace, FontCollection
from pillow_wmf.objects import FontRequest, UnicodeText
from pillow_wmf.raster import RasterContext
for name, text, loaded in (
    ("devanagari.ttf", "A \\u0915\\u093f", False), ("universal-syllables.ttf", "\\u1b13\\u1b3e", True)
):
    face = FontFace.from_path({str(FONTS)!r} + "/" + name)
    dc = RasterContext(9, 9, fonts=FontCollection([face]))
    dc.select_object(dc.create_font(FontRequest(-9, charset=1, face_name=face.family)))
    dc.ext_text_out(0, 0, UnicodeText(text))
    assert ("pillow_wmf.gdi_universal" in sys.modules) == loaded, name
"""
    subprocess.run([sys.executable, "-c", code], check=True)


def test_the_fonts_are_reproducible(load_script):
    for name, data in load_script("universal_font.py")["FILES"].items():
        assert data() == (FONTS / name).read_bytes()
