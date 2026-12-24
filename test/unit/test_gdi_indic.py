"""The scripts of India, Sinhala, Khmer, Myanmar and old Hangul in GDI text, as Uniscribe shapes them, in font units."""

from dataclasses import replace
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

from pillow_wmf import FontCollection, FontFace
from pillow_wmf.complex_text import ComplexRun, has_complex, itemize_letters
from pillow_wmf.objects import FontRequest, UnicodeText
from pillow_wmf.raster import RasterContext
from pillow_wmf.text_layout import TextRun

FONTS = Path(__file__).resolve().parents[1] / "fonts"
FILES = {
    "Devanagari": "devanagari.ttf",
    "Old Devanagari": "old-devanagari.ttf",
    "Both Devanagari": "both-devanagari.ttf",
    "Indic": "indic.ttf",
    "Indic More": "indic-more.ttf",
    "Indic Features": "indic-features.ttf",
    "Old Indic": "old-indic.ttf",
    "Old Indic More": "old-indic-more.ttf",
    "Clusters": "clusters.ttf",
    "Whole Clusters": "whole-clusters.ttf",
    "Syllables": "syllables.ttf",
    "Old Myanmar": "old-myanmar.ttf",
    "Both Myanmar": "both-myanmar.ttf",
    "Hangul": "hangul.ttf",
    "Other Scripts": "other-scripts.ttf",
}
KA, RA, SSA, VIRAMA, SIGN_I, ANUSVARA, DANDA = "\u0915\u0930\u0937\u094d\u093f\u0902\u0964"
SINHALA_KA, SINHALA_RA, SIGN_E, SIGN_O, SIGN_OO, SIGN_AU, LAKUNA = "\u0d9a\u0dbb\u0dd9\u0ddc\u0ddd\u0ddb\u0dca"
KHMER_KA, KHMER_DA, KHMER_RO, COENG, KHMER_E, KHMER_OE, KHMER_I = "\u1780\u178a\u179a\u17d2\u17c1\u17be\u17b7"
MYANMAR_KA, KINZI, STACKER, MYANMAR_E, MEDIAL_RA = "\u1000", "\u1004\u103a\u1039", "\u1039", "\u1031", "\u103c"
OLD, GA, TONE = "\u1113\u1176\u11c3", "\uac00", "\u302e"
CIRCLE, ZWNJ, ZWJ, RLO = "\u25cc\u200c\u200d\u202e"


def context_of(face):
    """What lays out the text of a DC, and the request for a face with the face."""
    fonts = FontCollection(FontFace.from_path(FONTS / name) for name in FILES.values())
    request = FontRequest(height=-1000, charset=1, quality=3, face_name=f"Pillow WMF {face}")
    return RasterContext(1, 1, fonts=fonts)._text_preparation(), (request, fonts.resolve(request))


def run(face, text, advances=()):
    """The laid out text, in units of the font."""
    preparation, request = context_of(face)
    return ComplexRun(preparation, TextRun(*request, text, advances=advances), False)


def shown(face, text, advances=()):
    """The names of the glyphs of each item from left to right, with their widths and offsets."""
    with TTFont(FONTS / FILES[face]) as font:
        names = font.getGlyphOrder()
    return [
        (" ".join(names[glyph] for glyph in item.glyphs), item.advances, item.offsets or [(0, 0)] * len(item.glyphs))
        for item in run(face, text, advances).items
    ]


def places(*marks):
    """The offsets of an item's glyphs, of which most have none."""
    return [mark or (0, 0) for mark in marks]


@pytest.mark.parametrize(
    ("text", "glyphs", "widths", "offsets"),
    [
        (KA + SIGN_I, "iMatra ka", [260, 600], places(0, 0)),
        (RA + VIRAMA + KA, "ka reph", [600, 0], places(0, (-190, -20))),
        (KA + VIRAMA + SSA, "k_ssa", [760], places(0)),
        (KA + VIRAMA + RA, "ka ra.below", [600, 0], places(0, (-100, 0))),
        (KA + VIRAMA, "ka virama", [600, 0], places(0, (-100, 0))),
        (KA + VIRAMA + ZWNJ, "ka virama space", [600, 0, 0], places(0, (-100, 0), 0)),
        (KA + VIRAMA + ZWJ, "ka.half space", [380, 0], places(0, 0)),
        (KA + "\u0947" + ANUSVARA, "ka eMatra anusvara", [600, 0, 0], places(0, (-140, -20), (-140, -20))),
        (SIGN_I, "iMatra dottedcircle", [260, 600], places(0, 0)),
        (ANUSVARA, "dottedcircle anusvara", [600, 0], places(0, (-140, -20))),
        (KA + DANDA, "ka danda", [600, 260], places(0, 0)),
        (KA + " " + KA, "ka space ka", [600, 300, 600], places(0, 0, 0)),
    ],
)
def test_devanagari_syllables(text, glyphs, widths, offsets):
    assert shown("Devanagari", text) == [(glyphs, widths, offsets)]


@pytest.mark.parametrize(
    ("face", "conjunct", "with_ra"),
    [
        ("Devanagari", "k_ssa", "ka ra.below"),
        ("Old Devanagari", "k_ssa", "ka ra virama"),
        # The layouts of this one differ, and the newer is taken.
        ("Both Devanagari", "ka.half ssa", "ka ra.below"),
    ],
)
def test_the_newer_layout_of_a_font_comes_before_the_older(face, conjunct, with_ra):
    assert [glyphs for text in (SSA, RA) for glyphs, _, _ in shown(face, KA + VIRAMA + text)] == [conjunct, with_ra]


@pytest.mark.parametrize(
    ("face", "text", "glyphs", "widths", "offsets"),
    [
        ("Indic", "\u0995\u09cb", "be bka baa", [280, 600, 260], places(0, 0, 0)),
        ("Indic", "\u09b0\u09cd\u0995", "bka breph", [600, 0], places(0, (-150, -20))),
        ("Old Indic", "\u0995\u09cd\u09b7", "bk_ssa", [760], places(0)),
        ("Indic", "\u0b95\u0bca", "te tka taa", [300, 620, 280], places(0, 0, 0)),
        ("Indic", "\u0b95\u0bcd\u0bb7", "tk_ssa", [820], places(0)),
        ("Indic", "\u0b95\u0bcd\u0b95", "tka tpulli tka", [620, 0, 620], places(0, (-120, -20), 0)),
        ("Indic", "\u0d15\u0d4a", "me mka maa", [300, 600, 260], places(0, 0, 0)),
        ("Indic", "\u0d30\u0d4d\u0d15", "mka mdotreph", [600, 0], places(0, (-130, -40))),
        ("Old Indic", "\u0d15\u0d4d\u0d30", "mka mra mvirama", [600, 480, 0], places(0, 0, (-10, -40))),
        ("Indic More", "\u0a15\u0a3f", "gi gka", [260, 600], places(0, 0)),
        ("Indic More", "\u0a15\u0a4d\u0a30", "gka gra.below", [600, 0], places(0, (-100, 0))),
        ("Old Indic More", "\u0a15\u0a4d\u0a30", "gka gra.below.old", [600, 0], places(0, (-100, 0))),
        ("Indic More", "\u0ab0\u0acd\u0a95", "jka jreph", [600, 0], places(0, (-130, 0))),
        ("Indic More", "\u0b15\u0b4c", "oe oka oau.length", [280, 600, 260], places(0, 0, 0)),
        ("Old Indic More", "\u0b30\u0b4d\u0b15", "oka oreph", [600, 0], places(0, (-130, 0))),
        ("Indic More", "\u0c15\u0c48", "tka te tai.length", [600, 0, 0], places(0, (-130, 0), (-100, 0))),
        ("Indic More", "\u0c30\u0c4d\u0c15", "tra tka.below", [500, 0], places(0, 0)),
        ("Indic More", "\u0c95\u0ccb", "nka ne nuu nlength", [600, 0, 300, 260], places(0, (-130, 0), 0, 0)),
        ("Old Indic More", "\u0cb0\u0ccd\u0c95", "nka nreph", [600, 280], places(0, 0)),
    ],
)
def test_the_other_scripts_of_india(face, text, glyphs, widths, offsets):
    assert shown(face, text) == [(glyphs, widths, offsets)]


@pytest.mark.parametrize("face", ["Clusters", "Whole Clusters"])
@pytest.mark.parametrize(
    ("text", "glyphs", "widths"),
    [
        (SINHALA_KA + SIGN_E, "e ka", [300, 560]),
        (SINHALA_KA + SIGN_O, "e ka aa", [300, 560, 260]),
        (SIGN_E, "e circle", [300, 500]),
    ],
)
def test_sinhala_syllables(face, text, glyphs, widths):
    assert shown(face, text) == [(glyphs, widths, [(0, 0)] * len(widths))]


@pytest.mark.parametrize(
    ("text", "glyphs", "widths"),
    [
        (SINHALA_KA + LAKUNA, "ka lakuna", [560, 0]),
        # The face lacks the parts of these.
        (SINHALA_KA + SIGN_OO, "e ka space", [300, 560, 0]),
        (SINHALA_KA + SIGN_AU, "space ka", [0, 560]),
        (SINHALA_KA + LAKUNA + SINHALA_RA, "ka lakuna ra", [560, 0, 420]),
        (SINHALA_RA + LAKUNA + ZWJ, "repaya", [250]),
        (LAKUNA + ZWJ + SINHALA_RA, "circle lakuna space ra", [500, 0, 0, 420]),
    ],
)
def test_joined_and_missing_sinhala_letters(text, glyphs, widths):
    ((drawn, advances, _),) = shown("Clusters", text)
    assert (drawn, advances) == (glyphs, widths)


@pytest.mark.parametrize(
    ("text", "glyphs"),
    [
        (SINHALA_KA + SIGN_E + "\u0d82", "kombuva sika sianusvara"),
        (SINHALA_KA + SIGN_O + "\u0d82", "kombuva sika aela sianusvara"),
        (SINHALA_KA + "\u0dcf\u0d83", "sika aela sivisarga"),
        (SINHALA_KA + "\u0dd2\u0dd4", "sika ispilla papilla"),
        (SINHALA_KA + LAKUNA + "\u0dcf", "sika lakuna circle aela"),
        ("\u0d82", "circle sianusvara"),
    ],
)
def test_the_signs_that_a_sinhala_letter_can_have(text, glyphs):
    assert [drawn for drawn, _, _ in shown("Syllables", text)] == [glyphs]


@pytest.mark.parametrize(
    ("text", "glyphs", "widths", "offsets"),
    [
        (KHMER_KA + KHMER_E, "e_ka", [900], places(0)),
        (KHMER_KA + KHMER_OE, "e_ka oe", [900, 320], places(0, 0)),
        (KHMER_KA + COENG + KHMER_RO, "ro.pre ka", [260, 600], places(0, 0)),
        (KHMER_KA + COENG + KHMER_DA, "ka da.post", [600, 300], places(0, 0)),
        (KHMER_KA + KHMER_I, "ka i", [600, 0], places(0, (-140, -20))),
        (
            KHMER_KA + COENG + KHMER_DA + COENG + KHMER_RO + KHMER_OE,
            "e ro.pre ka da.post oe",
            [300, 260, 600, 300, 320],
            places(0, 0, 0, 0, 0),
        ),
        # A third letter below, a second vowel sign and a vowel sign before the letter after another have circles.
        (
            KHMER_KA + 3 * (COENG + KHMER_DA),
            "ka da.post da.post circle da.post",
            [600, 300, 300, 500, 300],
            places(0, 0, 0, 0, 0),
        ),
        (KHMER_KA + 2 * KHMER_I, "ka i circle i", [600, 0, 500, 0], places(0, (-140, -20), 0, (-40, -20))),
        (KHMER_KA + KHMER_I + KHMER_E, "ka i e circle", [600, 0, 300, 500], places(0, (-140, -20), 0, 0)),
        (COENG + KHMER_KA, "circle ka.below", [500, 0], places(0, (-40, 20))),
        (KHMER_KA + ZWNJ + KHMER_E, "e_ka space", [900, 0], places(0, 0)),
        (KHMER_KA + "\u200b" + KHMER_KA, "ka space ka", [600, 300, 600], places(0, 0, 0)),
    ],
)
def test_khmer_syllables(text, glyphs, widths, offsets):
    assert shown("Syllables", text) == [(glyphs, widths, offsets)]


@pytest.mark.parametrize(
    ("text", "glyphs", "widths", "offsets"),
    [
        (MYANMAR_KA + MYANMAR_E, "me_mka", [900], places(0)),
        (MYANMAR_KA + MEDIAL_RA, "medra_mka", [860], places(0)),
        (MYANMAR_KA + STACKER + MYANMAR_KA, "mka mka.below", [600, 0], places(0, (-140, 20))),
        (KINZI + MYANMAR_KA, "mka kinzi", [600, 0], places(0, (-120, -20))),
        (KINZI + MYANMAR_KA + MYANMAR_E, "me_mka kinzi", [900, 0], places(0, 0)),
        (KINZI, "circle kinzi", [500, 0], places(0, (-20, -20))),
        (MYANMAR_E, "me circle", [300, 500], places(0, 0)),
        # The anusvara goes before a vowel sign below.
        (MYANMAR_KA + "\u102f\u1036", "mka mam mu.sign", [600, 0, 0], places(0, (-120, -20), (-140, 20))),
        # Signs out of their order begin anew, with a circle.
        (MYANMAR_KA + "\u1032" + MYANMAR_E, "mka mai me circle", [600, 0, 300, 500], places(0, (-120, -20), 0, 0)),
        (MYANMAR_KA + "\u103e\u103d", "mka medha circle medwa", [600, 0, 500, 0], places(0, (-140, 20), 0, (-40, 20))),
        (
            MYANMAR_KA + "\u1037\u103a\u102c",
            "mka mdot asat maa",
            [600, 0, 0, 280],
            places(0, (-140, 20), (-120, -20), 0),
        ),
        (MYANMAR_KA + ZWNJ + MYANMAR_E, "mka space me circle", [600, 0, 300, 500], places(0, 0, 0, 0)),
    ],
)
def test_myanmar_syllables(text, glyphs, widths, offsets):
    assert shown("Syllables", text) == [(glyphs, widths, offsets)]


@pytest.mark.parametrize(
    ("face", "text", "glyphs"),
    [
        # The older layout leaves characters in their order, and has no circles.
        ("Old Myanmar", MYANMAR_KA + MYANMAR_E, "mka me"),
        ("Old Myanmar", MYANMAR_E, "me"),
        ("Old Myanmar", MYANMAR_KA + STACKER + MYANMAR_KA, "mka mka.below"),
        ("Old Myanmar", KINZI + MYANMAR_KA, "kinzi mka"),
        # This face has both. The older would join the letters.
        ("Both Myanmar", MYANMAR_KA + MYANMAR_E, "me_mka"),
        ("Both Myanmar", MYANMAR_KA + STACKER + MYANMAR_KA, "mka virama mka"),
        ("Both Myanmar", MYANMAR_E, "me circle"),
    ],
)
def test_the_older_layout_of_myanmar(face, text, glyphs):
    assert [drawn for drawn, _, _ in shown(face, text)] == [glyphs]


@pytest.mark.parametrize(
    ("text", "glyphs", "widths"),
    [
        (OLD, ["old.ljmo oldvowel.vjmo oldtrailing.tjmo"], [480, 300, 440]),
        # The face has no tone marks, so that they show as missing.
        (OLD + TONE, [".notdef old.ljmo oldvowel.vjmo oldtrailing.tjmo"], [500, 480, 300, 440]),
        (GA + TONE, [".notdef ga.kor"], [500, 920]),
        (TONE, [".notdef circle"], [500, 700]),
        (GA + "\u0301", ["ga.kor circle acute"], [920, 700, 0]),
        (GA + "\ufe00" + GA, ["ga.kor ga.kor"], [920, 920]),
        # From right to left it stays as it is.
        (RLO + OLD + GA, ["space", "old.ljmo oldvowel.vjmo oldtrailing.tjmo ga.kor"], [480, 300, 440, 920]),
    ],
)
def test_old_hangul(text, glyphs, widths):
    found = shown("Hangul", text)
    assert ([drawn for drawn, _, _ in found], found[-1][1]) == (glyphs, widths)


def test_old_hangul_with_a_face_that_does_not_know_it():
    """Tone marks still go before their syllable. A typed circle is an item of its own."""
    face, syllable = FontFace.from_path(FONTS / FILES["Other Scripts"]), OLD[:2]
    assert has_complex(syllable, face, spaced=True)
    assert not has_complex(GA, face, spaced=True)
    assert [glyphs for glyphs, _, _ in shown("Other Scripts", syllable + TONE + CIRCLE + syllable)] == [
        "u302E u1113 u1176",
        "circle",
        "u1113 u1176",
    ]


@pytest.mark.parametrize("letter", (SINHALA_KA, KHMER_KA, MYANMAR_KA))
def test_variation_selectors_go_with_the_letter(letter):
    ((glyph, _, _),) = shown("Syllables", letter)
    assert [glyphs for glyphs, _, _ in shown("Syllables", letter + "\ufe01" + letter)] == [f"{glyph} {glyph}"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("A" + ZWJ + "A", [("A space A", [620, 0, 620])]),
        ("A\u0301A", [("A .notdef A", [620, 500, 620])]),
        ("A" + ZWJ + KHMER_KA, [("A space", [620, 0]), ("ka", [600])]),
    ],
)
def test_joiners_and_marks_beside_western_letters(text, expected):
    assert [(glyphs, widths) for glyphs, widths, _ in shown("Syllables", text)] == expected


@pytest.mark.parametrize(
    ("face", "text", "glyphs"),
    [
        ("Devanagari", KA + "A" + KA, ["ka", "A", "ka"]),
        ("Devanagari", "A" + DANDA, ["A", "danda"]),
        ("Devanagari", "A" + SIGN_I, ["A", "iMatra dottedcircle"]),
        # A space or a typed circle before a sign goes with it, and takes the place of the circle.
        ("Devanagari", "A" + CIRCLE + SIGN_I, ["A", "iMatra dottedcircle"]),
    ],
)
def test_items_among_other_text(face, text, glyphs):
    assert [drawn for drawn, _, _ in shown(face, text)] == glyphs


@pytest.mark.parametrize(
    ("text", "scripts"),
    [
        # A danda goes with the script of India before it, or else with Devanagari.
        ("\u0995" + DANDA, ["BENGALI"]),
        ("\u0995 " + DANDA, ["BENGALI"]),
        (SINHALA_KA + DANDA, ["SINHALA", "DEVANAGARI"]),
        (KA + "\u0967" + KA, ["DEVANAGARI", "DEVANAGARI DIGITS", "DEVANAGARI"]),
    ],
)
def test_dandas_and_digits(text, scripts):
    assert [script for script, _ in itemize_letters(text, list(range(len(text))))] == scripts


def test_from_right_to_left_a_sign_comes_before_its_letter():
    """Marks of Devanagari then have other places, as they lie from the letter's far side."""
    assert shown("Devanagari", RLO + "\u0905\u0947")[-1] == ("eMatra a", [0, 640], [(500, 20), (0, 0)])
    assert shown("Clusters", RLO + SINHALA_KA + SIGN_O)[-1][:2] == ("aa ka e", [260, 560, 300])


@pytest.mark.parametrize(
    ("text", "advances", "expected"),
    [
        (RA + VIRAMA + KA + KA, [100, 200, 600, 700], ("ka reph ka", [600, 0, 1000])),
        # What is over before a space goes to the space.
        (KA + KA + " " + KA, [700, 700, 400, 700], ("ka ka space ka", [600, 600, 600, 700])),
    ],
)
def test_explicit_widths_do_not_part_the_letters(text, advances, expected):
    assert has_complex(text, FontFace.from_path(FONTS / FILES["Devanagari"]), spaced=True)
    (item,) = run("Devanagari", text, advances).items
    assert (shown("Devanagari", text, advances)[0][0], item.justified) == expected


@pytest.mark.parametrize(
    ("face", "text", "advances", "expected"),
    [
        ("Syllables", KHMER_KA + COENG + KHMER_DA + KHMER_KA, [700, 200, 300, 900], [600, 300, 1200]),
        ("Syllables", KHMER_KA + KHMER_E + KHMER_KA, [700, 200, 900], [900, 900]),
        ("Syllables", MYANMAR_KA + MYANMAR_E + MYANMAR_KA, [700, 200, 900], [900, 900]),
        ("Hangul", 2 * OLD[:2], [500, 400, 500, 400], [480, 420, 480, 420]),
    ],
)
def test_explicit_widths_go_to_the_end_of_a_cluster(face, text, advances, expected):
    (item,) = run(face, text, advances).items
    assert item.justified == expected


def test_spaces_among_sinhala_letters_keep_their_width():
    (item,) = run("Clusters", SINHALA_KA + " " + SINHALA_KA, [600, 400, 700]).items
    assert item.justified == [560, 300, 840]


@pytest.mark.parametrize(
    ("script", "letter", "face"),
    [
        ("Devanagari", KA, "Devanagari"),
        ("Bengali", "\u0995", "Indic"),
        ("Gurmukhi", "\u0a15", "Indic More"),
        ("Gujarati", "\u0a95", "Indic More"),
        ("Oriya", "\u0b15", "Indic More"),
        ("Tamil", "\u0b95", "Indic"),
        ("Telugu", "\u0c15", "Indic More"),
        ("Kannada", "\u0c95", "Indic More"),
        ("Malayalam", "\u0d15", "Indic"),
        ("Sinhala", SINHALA_KA, "Clusters"),
        ("Khmer", KHMER_KA + KHMER_E, "Syllables"),
        ("Myanmar", MYANMAR_KA + MYANMAR_E, "Syllables"),
    ],
)
def test_a_font_without_layout_draws_its_own_letters_and_that_is_reported(tmp_path, script, letter, face):
    whole = FontFace.from_path(FONTS / FILES[face])
    with TTFont(FONTS / FILES[face]) as font:
        for tag in {"GSUB", "GPOS", "GDEF"} & set(font.keys()):
            del font[tag]
        font.save(tmp_path / "plain.ttf")
    plain = FontFace.from_path(tmp_path / "plain.ttf")
    for face, reasons in ((whole, []), (plain, [f"no {script} layout; Windows draws another font"])):
        fonts = FontCollection([face])
        dc = RasterContext(60, 60, fonts=fonts, background="white")
        dc.select_object(dc.create_font(FontRequest(height=-40, charset=1, quality=3, face_name=face.family)))
        dc.ext_text_out(0, 0, UnicodeText(letter))
        assert [one.reason for one in fonts.substitutions] == reasons
        assert dc.image.convert("L").getextrema()[0] == 0


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        ("Devanagari", KA + SSA, False),
        ("Devanagari", KA + "A 1", False),
        ("Devanagari", KA + SIGN_I, True),
        ("Devanagari", KA + ZWJ, True),
        ("Devanagari", "A" + ZWJ, False),
        ("Clusters", SINHALA_KA + SINHALA_RA, False),
        ("Clusters", SINHALA_KA + LAKUNA, True),
        ("Syllables", 2 * KHMER_KA + 2 * MYANMAR_KA, False),
        ("Syllables", KHMER_KA + KHMER_E, True),
        ("Syllables", MYANMAR_KA + MYANMAR_E, True),
        ("Hangul", OLD, True),
    ],
)
def test_only_text_that_the_font_changes_is_shaped(name, text, expected):
    face = FontFace.from_path(FONTS / FILES[name])
    assert has_complex(text, face) == expected
    # A recording DC, which measures the letters as they are, has no face to give.
    assert not has_complex(text, None)


def test_rules_of_the_font_for_letters_alone_count():
    """This face has forms for letters that no sign or virama goes with."""
    face = FontFace.from_path(FONTS / FILES["Indic Features"])
    letters = [chr(code) for code in face.cmap if 0x0900 <= code < 0x0E00 and chr(code).isalpha()]
    assert any(has_complex(letter, face) for letter in letters)


def test_a_recording_dc_measures_these_letters_as_they_are_beside_arabic_too():
    preparation, request = context_of("Devanagari")
    measured = ComplexRun(replace(preparation, measuring=True), TextRun(*request, "\u0628" + KA + SIGN_I), False)
    drawn = [glyph for item in measured.items if 0 not in item.characters for glyph in item.glyphs]
    cmap = measured.strike.cmap
    assert drawn == [cmap[ord(KA)], cmap[ord(SIGN_I)]]


def test_the_fonts_are_reproducible(load_script):
    for name, data in load_script("syllable_font.py")["FILES"].items():
        assert data() == (FONTS / name).read_bytes()
