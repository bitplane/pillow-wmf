"""Hebrew with points, Thaana, Thai and Lao in GDI text: glyphs, places and widths, in units of the font."""

import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from pillow_wmf import FontCollection, FontFace
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.complex_text import ComplexRun, has_complex
from pillow_wmf.objects import FontRequest, UnicodeText
from pillow_wmf.raster import RasterContext
from pillow_wmf.text_layout import TextRun

FONTS = Path(__file__).resolve().parents[1] / "fonts"
FILES = {
    "Marks": "marks.ttf",
    "Any Marks": "any-marks.ttf",
    "Hebrew": "hebrew.ttf",
    "Legacy Arabic": "legacy-arabic.ttf",
    "Thai": "thai.ttf",
    "Plain Thai": "plain-thai.ttf",
    "Thaana": "thaana.ttf",
    "Plain Thaana": "plain-thaana.ttf",
}
ALEF, BET, GIMEL, LAMED, SHIN = "\u05d0\u05d1\u05d2\u05dc\u05e9"
SHEVA, PATAH, QAMATS, HOLAM, DAGESH, SHIN_DOT = "\u05b0\u05b7\u05b8\u05b9\u05bc\u05c1"
KO, YO, SARA_AM, NIKHAHIT, SARA_AA, MAI_EK = "\u0e01\u0e0d\u0e33\u0e4d\u0e32\u0e48"
LAO_KO, LAO_MAI_EK = "\u0e81\u0ec8"
HAA, RAA, ABAFILI = "\u0780\u0783\u07a6"
BLANK, CIRCLE, ZWSP, ZWJ, RLM = " \u25cc\u200b\u200d\u200f"


def request_of(face):
    return FontRequest(height=-1000, charset=1, quality=3, face_name=f"Pillow WMF {face}")


def context_of(face):
    """What lays out the text of a DC, and the request for a face with the face."""
    fonts = FontCollection(FontFace.from_path(FONTS / name) for name in FILES.values())
    request = request_of(face)
    return RasterContext(1, 1, fonts=fonts)._text_preparation(), (request, fonts.resolve(request))


def run(face, text, advances=()):
    """The laid out text, in units of the font."""
    preparation, request = context_of(face)
    return ComplexRun(preparation, TextRun(*request, text, advances=advances), False)


def drawn(laid):
    """The glyphs of a text of one item from left to right, as characters, with their widths and offsets."""
    (item,) = laid.items
    characters = {glyph: chr(code) for code, glyph in laid.strike.cmap.items()}
    return "".join(characters[glyph] for glyph in item.glyphs), item.advances, item.offsets


@pytest.mark.parametrize("text", [BET + HOLAM + DAGESH, BET + DAGESH + HOLAM])
def test_hebrew_points_come_in_the_order_of_the_font(text):
    glyphs, advances, _ = drawn(run("Marks", text))
    assert (glyphs, advances) == (HOLAM + DAGESH + BET, [140, 0, 560])


def test_hebrew_points_without_a_letter_have_no_circle():
    assert drawn(run("Marks", QAMATS + BET))[0] == BET + QAMATS


def test_layout_of_the_font_places_hebrew_points():
    _, _, offsets = drawn(run("Marks", ALEF + QAMATS))
    assert offsets == [(330, 20), (0, 0)]


def test_without_layout_presentation_forms_stand_for_letters_with_points():
    """And the first point left is half the letter's width into it."""
    assert drawn(run("Legacy Arabic", BET + QAMATS + DAGESH)) == (QAMATS + "\ufb31", [0, 560], [(280, 0), (0, 0)])
    # The face has shin with its dot, but not with a dagesh as well.
    assert drawn(run("Legacy Arabic", SHIN + SHIN_DOT))[0] == "\ufb2a"


def test_a_form_with_two_points_needs_no_form_with_one_in_the_font():
    assert drawn(run("Any Marks", SHIN + DAGESH + SHIN_DOT))[0] == "\ufb2c"


@pytest.mark.parametrize(
    ("text", "glyphs", "widths", "places"),
    [
        (BET + PATAH, PATAH + BET, [0, 560], [150, 0]),
        # The point after a dagesh that has no form with its letter is a first one as well, any other keeps its width.
        (BET + DAGESH + PATAH, PATAH + DAGESH + BET, [0, 0, 560], [150, 280, 0]),
        (BET + HOLAM + PATAH, PATAH + HOLAM + BET, [260, 0, 560], [0, 210, 0]),
        (PATAH, PATAH, [260], [0]),
    ],
)
def test_without_layout_the_first_point_is_in_the_middle_of_its_letter(text, glyphs, widths, places):
    drawing, advances, offsets = drawn(run("Any Marks", text))
    assert (drawing, advances) == (glyphs, widths)
    assert [right for right, _ in offsets or [(0, 0)] * len(glyphs)] == places


def test_a_point_after_a_typed_presentation_form_stays_where_it_is():
    laid = run("Legacy Arabic", f"\ufb2a{QAMATS}")
    assert not any(any(offset) for item in laid.items for offset in item.offsets or ())


def test_a_letter_goes_to_another_font_with_the_point_that_its_own_lacks():
    laid = run("Marks", BET + SHEVA + ALEF)
    assert [item.strike is laid.strike for item in laid.items] == [True, False]
    assert len(laid.items[1].glyphs) == 2


def test_a_point_that_the_font_lacks_goes_to_another_font_alone_too():
    laid = run("Marks", SHEVA + ALEF)
    assert [item.strike is laid.strike for item in laid.items] == [True, False]


def test_thai_sara_am_is_two_glyphs_of_one_cluster():
    assert drawn(run("Thai", KO + SARA_AM))[:2] == (KO + NIKHAHIT + SARA_AA, [560, 0, 420])
    assert run("Thai", KO + SARA_AM, (1000, 1000)).items[0].width == 2000


@pytest.mark.parametrize(
    ("text", "glyphs"),
    [
        (MAI_EK + KO, CIRCLE + MAI_EK + KO),
        (KO + ZWSP + MAI_EK, KO + BLANK + CIRCLE + MAI_EK),
        (KO + MAI_EK + MAI_EK, KO + MAI_EK + MAI_EK),
        (SARA_AM + KO, CIRCLE + NIKHAHIT + SARA_AA + KO),
        (KO + BLANK + SARA_AM, KO + BLANK + CIRCLE + NIKHAHIT + SARA_AA),
    ],
)
def test_thai_marks_without_a_letter_stand_on_circles(text, glyphs):
    assert drawn(run("Thai", text))[0] == glyphs


def test_a_zero_width_space_in_thai_is_as_wide_as_a_blank():
    assert drawn(run("Thai", KO + ZWSP + KO + MAI_EK))[1] == [560, 300, 560, 0]


@pytest.mark.parametrize("face", ["Thai", "Plain Thai"])
def test_lao_has_no_circles_and_needs_no_layout(face):
    laid = run(face, LAO_MAI_EK + LAO_KO)
    assert drawn(laid)[:2] == (LAO_MAI_EK + LAO_KO, [0, 560])
    assert not laid.context.fonts.substitutions


def test_thaana_signs_without_a_letter_stand_on_circles():
    assert drawn(run("Thaana", ABAFILI + HAA))[0] == HAA + ABAFILI + CIRCLE


@pytest.mark.parametrize(
    ("text", "advances", "expected"),
    [
        # What is left over passes the letters that have signs, up to the end or to the next letter or mark without.
        (HAA + ABAFILI + RAA + ABAFILI, [1000] * 4, [3000, 440, 0, 560]),
        (RAA + HAA + ABAFILI, [1000] * 3, [1440, 560, 1000]),
        (HAA + ZWJ + ABAFILI + RAA, [1000] * 4, [3440, 0, 0, 560]),
        (HAA + ABAFILI + RLM + RAA, [1000] * 4, [1000, 2440, 0, 560]),
    ],
)
def test_explicit_advances_do_not_widen_thaana_signs_and_letters_with_them(text, advances, expected):
    (item,) = run("Thaana", text, advances).items
    assert item.justified == expected


@pytest.mark.parametrize(
    ("face", "text", "script"), [("Plain Thai", KO + MAI_EK, "Thai"), ("Plain Thaana", HAA + ABAFILI, "Thaana")]
)
def test_a_face_without_layout_draws_its_own_letters_and_says_so(face, text, script):
    laid = run(face, text)
    assert sorted(drawn(laid)[0]) == sorted(text)
    (report,) = laid.context.fonts.substitutions
    assert report.reason == f"no {script} layout; Windows draws another font"


@pytest.mark.parametrize(
    ("face", "text", "scripts"),
    [("Plain Thai", "A " + KO, ["Thai"]), ("Plain Thaana", HAA, ["Thaana"]), ("Plain Thai", HAA, []), ("Thai", KO, [])],
)
def test_letters_without_marks_are_reported_too_and_drawn_like_any_others(face, text, scripts):
    fonts = FontCollection(FontFace.from_path(FONTS / name) for name in FILES.values())
    dc = RasterContext(1, 1, fonts=fonts)
    assert not has_complex(text, fonts.resolve(request_of(face)))
    dc.select_object(dc.create_font(request_of(face)))
    dc.ext_text_out(0, 0, UnicodeText(text))
    assert [one.reason.split()[1] for one in fonts.substitutions if "layout" in one.reason] == scripts


@pytest.mark.parametrize(("name", "face"), [("bidi-raster.fon", "Bidi Raster"), ("bidi-vector.fon", "Bidi Vector")])
def test_no_layout_is_missed_in_bitmap_and_vector_fonts(name, face):
    fonts = FontCollection(BitmapFontFace.from_bytes((FONTS / name).read_bytes()))
    dc = RasterContext(9, 9, fonts=fonts)
    dc.select_object(dc.create_font(replace(request_of(face), height=-20)))
    dc.ext_text_out(0, 0, UnicodeText("A" + KO + HAA))
    assert not any("layout" in one.reason for one in fonts.substitutions)


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        ("Marks", BET + ALEF, False),
        ("Marks", BET + QAMATS, True),
        ("Hebrew", BET + ALEF, False),
        ("Hebrew", ALEF + LAMED, True),  # The face has a ligature of the two.
        ("Thai", KO + YO, False),
        ("Thai", KO + SARA_AM, True),
        ("Thai", KO + ZWSP + YO, True),
        ("Thaana", HAA, False),
    ],
)
def test_only_text_that_the_font_changes_is_shaped(name, text, expected):
    face = FontFace.from_path(FONTS / FILES[name])
    assert has_complex(text, face) == expected
    # A recording DC, which measures the letters as they are, has no face to give.
    assert not has_complex(text, None)


@pytest.mark.parametrize(
    ("face", "text", "widths"),
    [
        ("Hebrew", BET + GIMEL, [560, 440]),  # The face kerns the two.
        ("Marks", BET + QAMATS, None),
        ("Thai", KO + SARA_AM, None),
    ],
)
def test_a_recording_dc_measures_these_letters_as_they_are_beside_arabic_too(face, text, widths):
    preparation, request = context_of(face)
    measured = ComplexRun(replace(preparation, measuring=True), TextRun(*request, "\u0628" + text), False)
    (item,) = [item for item in measured.items if 0 not in item.characters]
    cmap = item.strike.cmap
    assert sorted(item.glyphs) == sorted(cmap[ord(character)] for character in text)
    assert item.offsets is None
    assert widths is None or sorted(item.advances) == sorted(widths)


def test_the_engines_load_only_for_text_that_needs_them():
    code = (
        "import sys, pillow_wmf; assert not {'pillow_wmf.gdi_engines', 'pillow_wmf.shaped_glyphs'} & set(sys.modules)"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
