"""Arabic joining analysis and the OpenType substitutions Uniscribe applies."""

from io import BytesIO
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

from pillow_wmf import FontFace
from pillow_wmf.joining import joining_type
from pillow_wmf.opentype import Entry
from pillow_wmf.positioning import _Run, _UprightRun
from pillow_wmf.shaping import attaches, clusters, joining_forms, ordered_text

FONT = Path(__file__).resolve().parents[1] / "fonts/arabic.ttf"
MARKS_FONT = FONT.with_name("arabic-marks.ttf")
BEH, ALEF, LAM, FATHA, ZWJ, ZWNJ = "ب", "ا", "ل", "َ", "‍", "‌"


def test_arabic_fonts_are_reproducible(load_script):
    script = load_script("arabic_font.py")
    assert script["font_bytes"]() == FONT.read_bytes()
    assert script["marks_font_bytes"]() == MARKS_FONT.read_bytes()
    assert script["legacy_font_bytes"]() == FONT.with_name("legacy-arabic.ttf").read_bytes()
    assert script["numbers_font_bytes"]() == FONT.with_name("arabic-numbers.ttf").read_bytes()


@pytest.mark.parametrize(
    ("character", "kind"),
    [(BEH, "D"), (ALEF, "R"), ("ـ", "C"), (ZWJ, "C"), (ZWNJ, "U"), (FATHA, "T"), ("́", "T"), ("A", "U")],
)
def test_joining_types(character, kind):
    assert joining_type(character) == kind


@pytest.mark.parametrize(
    ("text", "forms"),
    [
        (BEH * 3, ["init", "medi", "fina"]),
        # Alef joins only to the letter before it.
        (ALEF + BEH, ["isol", "isol"]),
        (BEH + ALEF, ["init", "fina"]),
        # Marks are passed over; the tatweel and ZWJ join, ZWNJ breaks.
        (BEH + FATHA + BEH, ["init", None, "fina"]),
        (BEH + "ـ" + BEH, ["init", None, "fina"]),
        (BEH + ZWJ, ["init", None]),
        (BEH + ZWNJ + BEH, ["isol", None, "isol"]),
        (BEH + " " + BEH, ["isol", None, "isol"]),
    ],
)
def test_joining_forms(text, forms):
    assert joining_forms(text) == forms


def load(path):
    data = path.read_bytes()
    with TTFont(BytesIO(data)) as font:
        order = font.getGlyphOrder()
        cmap = {code: font.getGlyphID(name) for code, name in font.getBestCmap().items()}
    return FontFace(data).shaper("arab"), order, cmap


@pytest.fixture(scope="module")
def font():
    return load(FONT)


@pytest.fixture(scope="module")
def marks_font():
    return load(MARKS_FONT)


# Uniscribe's glyphs for runs in the marker face, in visual order.
@pytest.mark.parametrize(
    ("text", "glyphs"),
    [
        (BEH * 3, "beh.fina beh.medi beh.init"),
        (BEH + ALEF, "alef.fina beh.init"),
        (LAM + ALEF, "lamalef"),
        (BEH + LAM + ALEF, "lamalef.fina beh.init"),
        # A mark between lam and alef prevents their ligature.
        (LAM + FATHA + ALEF, "alef.fina fatha lam.init"),
        (BEH + ZWJ, "space beh.init"),
        (ZWJ + BEH, "beh.fina space"),
        (BEH + ZWNJ + BEH, "beh space beh"),
    ],
)
def test_substitutions(font, text, glyphs):
    shaper, order, cmap = font
    shaped = shaper.shape(text, cmap, cmap[32])
    assert " ".join(order[glyph.glyph] for glyph in reversed(shaped)) == glyphs


@pytest.mark.parametrize(
    ("text", "glyphs"),
    [("\u0751", "noon"), ("\u0750\u0751\u0750", "beh.fina noon.medi beh.init"), ("\u0751" + FATHA, "fatha noon")],
)
def test_letters_that_the_font_deletes_stay(text, glyphs):
    shaper, order, cmap = load(FONT.with_name("turned-deletion.ttf"))
    shaped = shaper.shape(text, cmap, cmap[32])
    assert " ".join(order[glyph.glyph] for glyph in reversed(shaped)) == glyphs


def test_marks_and_joiners_do_not_advance(font):
    shaper, _, cmap = font
    shaped = shaper.shape(BEH + FATHA + ZWJ + BEH, cmap, cmap[32])
    assert [glyph.advances for glyph in shaped] == [True, False, False, True]
    assert [glyph.cluster for glyph in shaped] == [0, 1, 2, 3]


def test_ligatures_take_their_first_character(font):
    shaper, _, cmap = font
    assert [glyph.cluster for glyph in shaper.shape(BEH + LAM + ALEF, cmap, cmap[32])] == [0, 1]


def test_faces_without_arabic_layout_have_no_shaper():
    layout = FONT.with_name("layout.ttf").read_bytes()
    assert FontFace(layout).shaper("arab") is None


SHADDA, KASRA, HEH, COMMA = "\u0651", "\u0650", "ه", "،"


@pytest.mark.parametrize(
    ("text", "ordered"),
    [
        # Shadda goes before a vowel mark however they were typed.
        (BEH + FATHA + SHADDA, BEH + SHADDA + FATHA),
        (BEH + FATHA + BEH + SHADDA, BEH + FATHA + BEH + SHADDA),
        # A hamza that modifies its letter comes first; a joiner splits the marks.
        (BEH + FATHA + "\u0654", BEH + "\u0654" + FATHA),
        (BEH + FATHA + "\u0654\u0655", BEH + "\u0655\u0654" + FATHA),
        (BEH + FATHA + "\u034f" + SHADDA, BEH + FATHA + "\u034f" + SHADDA),
    ],
)
def test_marks_take_their_shaping_order(text, ordered):
    assert ordered_text(text) == ordered


def test_marks_join_the_cluster_of_their_letter(font):
    shaper, _, cmap = font
    text = BEH + LAM + FATHA + ALEF + FATHA
    assert clusters(shaper.shape(text, cmap, cmap[32]), map(attaches, text)) == [0, 1, 1, 3, 3]
    # The letters a ligature joins share its glyph.
    text = BEH + LAM + ALEF + FATHA
    assert clusters(shaper.shape(text, cmap, cmap[32]), map(attaches, text)) == [0, 1, 1, 1]


def test_justification_classes_follow_the_native_shapes(font):
    """The classes ScriptShape reports for the marker face's forms."""
    shaper, _, cmap = font
    for text, kinds in (
        (BEH * 3, [0, 12, 9]),
        (HEH + BEH + HEH, [0, 12, 10]),
        (BEH + " " + BEH, [0, 1, 0]),
        (BEH + "ـ" + BEH, [0, 8, 9]),
        (BEH + FATHA + ALEF, [0, 0, 9]),
        (BEH + LAM + ALEF, [0, 7]),
    ):
        assert [glyph.kind for glyph in shaper.shape(text, cmap, cmap[32])] == kinds


def test_contextual_substitution(marks_font):
    shaper, order, cmap = marks_font
    assert [order[glyph.glyph] for glyph in shaper.shape(BEH + HEH, cmap, cmap[32])] == ["beh.alt", "heh.fina"]


@pytest.mark.parametrize(
    ("text", "advances", "offsets"),
    [
        # Cursive joins move each later letter to the exit of the one before;
        # right to left, the earlier letters follow the last one's height.
        (HEH * 3, [440, 280, 480], [(0, -450), (0, -300), (0, 0)]),
        # A pair, with the first letter moved too, and a contextual advance.
        (ALEF + BEH, [180, 500], [(-60, 0), (0, 0)]),
        (COMMA + BEH, [450, 500], [(0, 0), (0, 0)]),
        # Marks on a letter and on each other, and on the halves of a ligature.
        (BEH + SHADDA + FATHA, [500, 0, 0], [(0, 0), (190, 100), (250, 400)]),
        (BEH + KASRA, [500, 0], [(0, 0), (100, -100)]),
        (LAM + FATHA + ALEF, [400, 0, 320], [(0, 0), (0, 0), (0, 0)]),
        (LAM + ALEF + FATHA, [560, 0], [(0, 0), (100, 250)]),
    ],
)
def test_positioning(marks_font, text, advances, offsets):
    """At a pixel a unit, the advances and offsets in logical order."""
    shaper, order, cmap = marks_font
    with TTFont(MARKS_FONT) as source:
        widths = [source["hmtx"][name][0] for name in order]
    shaped = shaper.shape(text, cmap, cmap[32])
    result = shaper.positioner.position(shaped, [widths[glyph.glyph] for glyph in shaped], (1000, 1000))
    assert result == (advances, offsets)


def test_positions_round_to_pixels_a_half_up(marks_font):
    shaper, _, cmap = marks_font
    shaped = shaper.shape(BEH + SHADDA, cmap, cmap[32])
    # 250 and 60 units at 10 pixels an em are 2.5 and 0.6: 3 less 1.
    assert shaper.positioner.position(shaped, [5, 2], (10, 10)) == ([5, 0], [(0, 0), (2, 1)])


def test_syriac_and_nko_fonts_are_reproducible(load_script):
    script = load_script("joining_fonts.py")
    fonts = Path(__file__).parents[1] / "fonts"
    assert script["syriac_font_bytes"]() == (fonts / "syriac.ttf").read_bytes()
    assert script["syriac_arabic_font_bytes"]() == (fonts / "syriac-arabic.ttf").read_bytes()
    assert script["nko_font_bytes"]() == (fonts / "nko.ttf").read_bytes()


def test_marks_that_begin_a_text_stand_on_circles():
    """The clusters of such a text are those of its own characters. The abbreviation mark is not one of the marks."""
    from pillow_wmf.shaping import CIRCLE, circled, uncircled

    beth, pthaha, zqapha, abbreviation = "\u0712\u0730\u0733\u070f"
    text = pthaha + zqapha + beth + pthaha
    assert circled(text) == CIRCLE + pthaha + CIRCLE + zqapha + beth + pthaha
    assert uncircled([0, 0, 2, 2, 4, 4], circled(text), text) == [0, 2, 4, 4]
    for text in (beth + pthaha, abbreviation + beth, CIRCLE + pthaha):
        assert circled(text) == text
        assert uncircled([0, 1], text, text) == [0, 1]


def test_syriac_forms():
    """No isolated forms, and Alaph's own forms where it does not join or another letter follows it."""
    from pillow_wmf.shaping import syriac_forms

    alaph, beth, dalath, rish, waw, sam = "ܐܒܕܪܘ܏"
    assert syriac_forms(beth + beth + beth + " " + beth) == ["init", "medi", "fina", None, None]
    assert syriac_forms(alaph + " " + beth + alaph + " " + dalath + alaph + " " + rish + alaph) == [
        None, None, "init", "fina", None, None, "fin3", None, None, "fin3",
    ]  # fmt: skip
    assert syriac_forms(alaph + beth + " " + beth + alaph + beth + " " + dalath + alaph + beth) == [
        None, None, None, "init", "med2", None, None, None, None, None,
    ]  # fmt: skip
    assert syriac_forms(waw + alaph) == [None, "fin2"]
    assert syriac_forms(beth + alaph + alaph + " " + alaph + alaph) == ["init", "med2", "fin2", None, None, None]
    assert syriac_forms(beth + sam + beth) == ["init", None, "fina"]


def test_scripts_of_syriac_and_nko():
    from pillow_wmf.emfplus.scripts import RIGHT_TO_LEFT, script
    from pillow_wmf.scripts import LATIN, SYRIAC

    assert [script(character)[0] for character in "ܐ܏ܰߊ"] == [SYRIAC, SYRIAC, SYRIAC, LATIN]
    assert RIGHT_TO_LEFT.match("ܐ") and not RIGHT_TO_LEFT.match("ߊ")


def test_what_a_design_adds_is_rounded_by_itself():
    """A distance of -100 of 1000 and a change of -120, in whole pixels: -1 and -1 at 12, not -3."""
    entries = [Entry(glyph, glyph, frozenset(), 1, (glyph,)) for glyph in range(2)]
    for size, moved in ((12, -2), (35, -7), (38, -9)):
        run = _Run(entries, [50, 50], (size, size), 1000)
        run.adjust(0, ((0, None, 0), (0, None, 0), (-100, None, -120)))
        assert run.settled()[0] == [50 + moved, 50]


def test_upright_glyphs_move_as_they_stand():
    """A value's placements move an upright glyph down the column and across it, its advances change nothing."""
    entries = [Entry(glyph, glyph, frozenset(), 1, (glyph,)) for glyph in range(2)]
    run = _UprightRun(entries, [8, 8], (8, 8), 1000)
    run.adjust(1, ((250, None, 0), (-80, None, 0), (500, None, 0)))
    assert run.settled() == ([8, 8], [(0, 0), (1, 2)])


@pytest.mark.parametrize(
    ("backward", "wide", "advances"),
    [(False, False, [5, 0, 8]), (False, True, [2, 3, 8]), (True, False, [8, 0, -5]), (True, True, [8, 3, -8])],
)
def test_cursive_joins_and_marks_with_widths(backward, wide, advances):
    """A join gives the glyph further left the width that makes them meet, less that of a mark between them, which
    has none unless the engine keeps it."""
    entries = [Entry(at, at, frozenset(), 3 if at == 1 else 1, (at,)) for at in range(3)]
    run = _Run(entries, [8, 3, 8], (8, 8), 1000, backward=backward, wide_marks=wide)
    point = lambda x: ((x, None, 0), (0, None, 0))  # noqa: E731
    run.join(0, 2, point(750), point(125), 2)
    assert list(run.settled()[0]) == advances


def test_upright_marks_and_cursive_joins():
    """A mark lies from its base's origin; a join moves the later glyph down and gives the earlier one a width."""
    entries = [Entry(0, 0, frozenset(), 1, (0,)), Entry(1, 1, frozenset(), 3, (1,)), Entry(2, 2, frozenset(), 1, (2,))]
    run = _UprightRun(entries, [8, 0, 8], (8, 8), 1000, backward=False)
    point = lambda x, y: ((x, None, 0), (y, None, 0))  # noqa: E731
    run.attach(1, 0, point(500, 250), point(-125, 750))
    run.join(0, 2, point(700, -125), point(200, 875), 2)
    assert run.settled() == ([8, 0, 8], [(0, 0), (-4, 5), (8, 0)])
    assert run.attached == {1: 0} and run.widths == {0: 500}


def test_upright_joins_under_the_right_to_left_flag_and_from_right_to_left():
    """Under the flag the earlier glyph levels with the later one, taking those joined to it along. From right to left
    the later glyph takes the width, and a mark's place is its base's, a pen further along, by their anchors."""
    entries = [Entry(at, at, frozenset(), 1, (at,)) for at in range(3)]
    point = lambda x, y: ((x, None, 0), (y, None, 0))  # noqa: E731
    run = _UprightRun(entries, [8, 8, 8], (8, 8), 1000, backward=False)
    run.join(0, 1, point(650, 200), point(250, 820), 0)
    run.join(1, 2, point(650, 200), point(250, 820), 1)
    assert run.settled() == ([8, 8, 8], [(-10, 0), (-5, 0), (0, 0)])
    assert run.widths == {0: 400, 1: 400}
    run = _UprightRun(entries, [8, 8, 8], (8, 8), 1000, backward=True)
    run.join(0, 1, point(700, -100), point(200, 900), 1)
    assert run.places[1] == [8, 0] and run.widths == {1: -500}
    marked = [entries[0], Entry(1, 1, frozenset(), 3, (1,))]
    run = _UprightRun(marked, [8, 0], (8, 8), 1000, backward=True)
    run.attach(1, 0, point(500, 250), point(-125, 750))
    assert run.settled() == ([8, 0], [(0, 0), (12, 5)]) and run.attached == {1: 0}
