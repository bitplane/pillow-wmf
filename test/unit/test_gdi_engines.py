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
ALEF, BET, GIMEL, LAMED, SHIN, YOD = "\u05d0\u05d1\u05d2\u05dc\u05e9\u05d9"
SHEVA, PATAH, QAMATS, HOLAM, DAGESH, SHIN_DOT = "\u05b0\u05b7\u05b8\u05b9\u05bc\u05c1"
RAFE, SIN_DOT = "\u05bf\u05c2"
KO, YO, SARA_AM, NIKHAHIT, SARA_AA, MAI_EK = "\u0e01\u0e0d\u0e33\u0e4d\u0e32\u0e48"
LAO_KO, LAO_MAI_EK = "\u0e81\u0ec8"
HAA, RAA, ABAFILI = "\u0780\u0783\u07a6"
ACUTE = "\u0301"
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
        # The font has forms with a dagesh, but not of this letter: the point after it is a first one again.
        (BET + DAGESH + PATAH, PATAH + DAGESH + BET, [0, 0, 560], [-130, 0, 0]),
        # It has none with a holam, after which a point keeps its width.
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


@pytest.mark.parametrize(
    ("text", "codes", "raster", "vector"),
    [
        # A dagesh and the dots of shin stand beside a letter, and a point after one is in its middle.
        (ALEF + DAGESH, b"\xcc\xe0", ([4, 5], [0, 0]), ([15, 6], [0, 0])),
        (ALEF + DAGESH + PATAH, b"\xc7\xcc\xe0", ([0, 4, 5], [0, 0, 0]), ([0, 15, 6], [1, 0, 0])),
        ("A" + DAGESH, b"A\xcc", ([9, 4], [0, 0]), ([11, 15], [0, 0])),
        (BET + SHIN_DOT, b"\xd1\xe1", ([1, 10], [0, 0]), ([10, 12], [0, 0])),
        # But not after a rafe, and the dots turn into a dagesh before one.
        (ALEF + RAFE + DAGESH, b"\xcc\xcf\xe0", ([4, 0, 5], [0, 0, 0]), ([15, 0, 6], [0, 1, 0])),
        (YOD + SHIN_DOT + DAGESH, b"\xcc\xcc\xe9", ([4, 4, 5], [0, 0, 0]), ([15, 15, 6], [0, 0, 0])),
        # Letters with points have codes, which few fonts have characters for. Those of alef have none.
        (BET + DAGESH, b"\x0a", ([6], [0]), ([8], [0])),
        (SHIN + SHIN_DOT, b"\x06", ([6], [0]), ([8], [0])),
        (SHIN + SIN_DOT, b"\x07", ([6], [0]), ([8], [0])),
        (SHIN + SHIN_DOT + DAGESH, b"\x08", ([6], [0]), ([8], [0])),
        (SHIN + DAGESH, b"\x1d", ([6], [0]), ([8], [0])),
        # Other points lie on the letter. Holam has the code after its own.
        (ALEF + PATAH, b"\xc7\xe0", ([0, 5], [0, 0]), ([0, 6], [-3, 0])),
        (BET + RAFE, b"\xcf\xe1", ([0, 10], [3, 0]), ([0, 12], [4, 0])),
        (YOD + HOLAM, b"\xca\xe9", ([0, 5], [0, 0]), ([0, 6], [0, 0])),
    ],
)
def test_hebrew_points_in_bitmap_and_vector_fonts(text, codes, raster, vector):
    """Windows' own codes, widths and places."""
    for kind, height, expected in (("raster", 24, raster), ("vector", -20, vector)):
        fonts = FontCollection(BitmapFontFace.from_bytes((FONTS / f"hebrew-{kind}.fon").read_bytes()))
        request = replace(request_of(f"Hebrew {kind.title()}"), height=height, charset=177)
        preparation = RasterContext(1, 1, fonts=fonts)._text_preparation()
        items = ComplexRun(preparation, TextRun(request, fonts.resolve(request), text), False).items
        glyphs = [glyph for item in items for glyph in item.glyphs]
        widths = [width for item in items for width in item.advances]
        places = [right for item in items for right, _ in item.offsets or [(0, 0)] * len(item.glyphs)]
        assert (bytes(glyphs), widths, places) == (codes, *expected)


@pytest.mark.parametrize("kind", ["raster", "vector"])
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("A" + ACUTE + "AA", [(False, 22), (True, 27)]),
        ("AA" + ACUTE * 2, [(True, 12), (False, 37)]),
        (ACUTE + "A", [(False, 12), (True, 10)]),
    ],
)
def test_an_accent_that_a_bitmap_or_vector_font_lacks_takes_its_letter_to_another_font(kind, text, expected):
    """As Windows draws it, where the letters that keep their font stand after the advances of those before."""
    fonts = FontCollection(BitmapFontFace.from_bytes((FONTS / f"hebrew-{kind}.fon").read_bytes()))
    request = replace(request_of(f"Hebrew {kind.title()}"), height=-20, charset=177)
    preparation = RasterContext(1, 1, fonts=fonts)._text_preparation()
    assert has_complex(text, fonts.resolve(request), spaced=True)
    run = TextRun(request, fonts.resolve(request), text, advances=(12, 10, 14, 13)[: len(text)])
    laid = ComplexRun(preparation, run, False)
    assert [(item.strike is laid.strike, item.width) for item in laid.items] == expected


@pytest.mark.parametrize("name", ["hebrew-raster.fon", "hebrew-vector.fon"])
def test_the_hebrew_bitmap_fonts_are_reproducible(load_script, name):
    assert load_script("hebrew_bitmap_font.py")["FILES"][name]() == (FONTS / name).read_bytes()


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


@pytest.mark.parametrize(("given", "drawn_as"), [((400, 400), [400, 560]), ((700, 700), [700, 700])])
def test_the_last_letter_of_thai_keeps_its_width_in_a_narrower_advance(given, drawn_as):
    """So what follows starts later. The text as a whole is as wide as its advances."""
    text = KO + KO
    assert has_complex(text, FontFace.from_path(FONTS / FILES["Thai"]), spaced=True)
    (item,) = run("Thai", text, given).items
    assert (list(item.drawn), item.width) == (drawn_as, sum(given))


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
    assert drawn(run("Thaana", ABAFILI))[0] == ABAFILI + CIRCLE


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
    ("face", "text", "shown", "script"),
    [
        # This face has no U+0E02, but the older form of the mark.
        ("Plain Thai", KO + MAI_EK, KO + "\uf70a", "Thai"),
        ("Plain Thaana", HAA + ABAFILI, HAA + ABAFILI, "Thaana"),
    ],
)
def test_a_face_without_layout_draws_its_own_letters_and_says_so(face, text, shown, script):
    laid = run(face, text)
    assert sorted(drawn(laid)[0]) == sorted(shown)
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


def test_the_engines_load_only_for_text_that_needs_them():
    code = (
        "import sys, pillow_wmf; assert not {'pillow_wmf.gdi_engines', 'pillow_wmf.shaped_glyphs'} & set(sys.modules)"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
