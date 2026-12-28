"""Text that GDI+ lays out: places of lines and glyphs, and what makes it an omission.

In the test font the A is 0.6 em wide with its ink from 0.05 to 0.55, B is 0.45
and a space 0.3. At 20 pixels per em the A is a box of 10 by 14 pixels.
"""

import logging
import math
import runpy
from dataclasses import replace
from io import BytesIO
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont, newTable
from fontTools.ttLib.tables import otTables
from PIL import Image, ImageChops

from pillow_wmf import FontCollection, FontFace, indic, play, render, substitution
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.emfplus import Graphics, Points, Writer, fixed
from pillow_wmf.emfplus.brushes import HatchBrush, PathGradientBrush
from pillow_wmf.emfplus.constants import (
    DigitSubstitution,
    FontStyle,
    HotkeyPrefix,
    StringAlignment,
    StringTrimming,
    TextRenderingHint,
    WrapMode,
)
from pillow_wmf.emfplus.constants import StringFormatFlag as Flag
from pillow_wmf.emfplus.drawing import DrawString, FillRects
from pillow_wmf.emfplus.glyphs import CompatibleMeasures, compatible_advances
from pillow_wmf.emfplus.line_breaking import Paragraphs
from pillow_wmf.emfplus.objects import Font, StringFormat
from pillow_wmf.emfplus.scripts import SURROGATE, code_units, runs
from pillow_wmf.emfplus.strings import THAI_AND_LAO
from pillow_wmf.emfplus.taken_glyphs import before_missing, taken
from pillow_wmf.emfplus.validation import NO_OBJECT
from pillow_wmf.mapping import ReferenceDevice
from pillow_wmf.opentype import Entry
from pillow_wmf.scripts import (
    ARABIC,
    DEVANAGARI,
    HANGUL,
    KHMER,
    LAO,
    LATIN,
    MYANMAR,
    SINHALA,
    SYRIAC,
    THAANA,
    THAI,
    TIBETAN,
)
from pillow_wmf.shaped_glyphs import INDIC, ScriptShaper, Shaping

FAMILY = "Pillow WMF Test"
FONTS = Path(__file__).resolve().parents[2] / "fonts"
with TTFont(FONTS / "kerning.ttf") as font:
    GLYPHS = font.getGlyphOrder()
FITTED, UNFITTED = TextRenderingHint.SINGLE_BIT_PER_PIXEL_GRID_FIT, TextRenderingHint.SINGLE_BIT_PER_PIXEL
NEAR, CENTER, FAR = StringAlignment.NEAR, StringAlignment.CENTER, StringAlignment.FAR
PLAIN = {"leading_margin": 0.0, "trailing_margin": 0.0, "tracking": 1.0}


@pytest.fixture
def fonts(face):
    return FontCollection([face])


def playing(
    fonts, text, rect, em=20.0, *, records=(), hint=UNFITTED, style=0, size=128, family=FAMILY, brush=None, **format
):
    """The picture of one string, and the reasons for what is missing."""
    writer = Writer()
    writer.add(fixed.SetTextRenderingHint(hint=hint))
    font = writer.define(0, Font(em, 0, style, family))
    index = writer.define(1, StringFormat(**format)) if format else NO_OBJECT
    paint = 0xFF000000 if brush is None else writer.define(2, brush)
    writer.add(*records, DrawString(paint, index, rect, text, font=font, color_brush=brush is None))
    far, device = size - 1, ReferenceDevice((1280, 1024), (320, 256))
    metafile = writer.metafile(bounds=(0, 0, far, far), frame=(0, 0, 25 * far, 25 * far), device=device)
    graphics = Graphics(size, size, fonts=fonts)
    return graphics.image, [omission.reason.removeprefix("EMF+ DRAWSTRING: ") for omission in play(metafile, graphics)]


def drawn(*args, **options):
    image, reasons = playing(*args, **options)
    assert reasons == []
    return image


def ink(image):
    return ImageChops.invert(image.convert("L")).getbbox()


def spans(image, axis=0):
    """Where columns, or rows, with anything on them begin and end."""
    size = image.size[axis]
    box = lambda at: (at, 0, at + 1, image.height) if axis == 0 else (0, at, image.width, at + 1)  # noqa: E731
    marked = [ink(image.crop(box(at))) is not None for at in range(size)] + [False]
    edges = [at for at in range(size + 1) if marked[at] != (at > 0 and marked[at - 1])]
    return list(zip(edges[::2], edges[1::2], strict=True))


# One line


def test_default_layout(fonts):
    """Measured on Windows: whole pixels under ClearType, in a line as long as the unrounded advances."""
    image = drawn(fonts, "AB BA", (4.0, 20.0, 120.0, 40.0), 30.0, hint=TextRenderingHint.SYSTEM_DEFAULT)
    # The glyphs begin at 9, 27, 49.5 and 63 with the ink of the A from 1.5 to 16.5, and the baseline is at 47.
    assert ink(image) == (10, 26, 81, 53)
    assert spans(image) == [(10, 37), (48, 60), (65, 81)]


def test_margins_and_tracking(fonts):
    # A sixth of the em before the text, and advances of 1.03 of those in the font.
    assert ink(drawn(fonts, "A", (0, 0, 0, 0), 24.0)) == (5, 5, 17, 22)
    assert spans(drawn(fonts, "AA", (10, 0, 0, 0), **PLAIN)) == [(11, 21), (23, 33)]
    assert spans(drawn(fonts, "AA", (10, 0, 0, 0), **{**PLAIN, "tracking": 1.5})) == [(11, 21), (29, 39)]
    assert spans(drawn(fonts, "AA", (10, 0, 0, 0), **{**PLAIN, "leading_margin": 0.5})) == [(21, 31), (33, 43)]


@pytest.mark.parametrize(("alignment", "left"), [(NEAR, 11), (CENTER, 45), (FAR, 79)])
@pytest.mark.parametrize(("line_alignment", "top"), [(NEAR, 14), (CENTER, 47), (FAR, 80)])
def test_alignment(fonts, alignment, left, line_alignment, top):
    box = {"alignment": alignment, "line_alignment": line_alignment}
    image = drawn(fonts, "A", (10, 10, 80, 90), **PLAIN, **box)
    assert ink(image) == (left, top, left + 10, top + 14)


def test_trailing_blanks(fonts):
    shown = lambda text, flags: ink(drawn(fonts, text, (10, 0, 80, 40), alignment=FAR, flags=flags, **PLAIN))  # noqa: E731
    assert shown("A  ", 0) == shown("A", 0)
    assert shown("A  ", Flag.MEASURE_TRAILING_SPACES)[0] == shown("A", 0)[0] - 12


def test_hinted_lines_hardly_change_their_length(fonts):
    """At 8.8 pixels per em an A is 5 pixels wide, and B is 4, where the font has 5.28 and 3.96.

    The line can become shorter by up to an em, or longer as far as its margin allows.
    """
    for text in "AAAAAAAAAA", "BABABABA AB", "A A A A A A":
        left, _, right, _ = ink(drawn(fonts, text, (4, 4, 120, 40), 8.8, hint=FITTED, **PLAIN))
        other, _, end, _ = ink(drawn(fonts, text, (4, 4, 120, 40), 8.8, **PLAIN))
        assert left == other and 0 <= end - right <= 9


# Several lines


def test_ink_is_measured_in_sixths_of_pixels(face):
    """The A has its ink from 0.05 to 0.55 of the em, so that 9.7 pixels per em, which become 10, put it at 0.5 to 5.5."""
    for linear, expected in (
        ((1.0, 0.0, 0.0, 1.0), (0.05, 0.55)),
        ((-1.0, 0.0, 0.0, 1.0), (0.05, 0.55)),
        # Whole pixels down, and nearly halves go away from the glyph.
        ((0.0, 1.0, -1.0, 0.0), (0.0, 0.6)),
    ):
        measures = CompatibleMeasures.create(face, 9.7, linear, embolden=False)
        assert [value / 65536 for value in measures.ink(face.cmap[ord("A")])] == pytest.approx(expected, abs=1e-4)
    # The size of text at a slant is not rounded, and whole rows of samples count, with the thin ends of its corners.
    slanted = CompatibleMeasures.create(face, 12.0, (1.0, 0.0, 0.5, 1.0), embolden=False)
    ink = [value / 65536 for value in slanted.ink(face.cmap[ord("A")])]
    assert ink == pytest.approx([-1 / 72, 42 / 72], abs=1e-4)


@pytest.mark.parametrize(
    ("em", "bold", "sixths"),
    [
        (9.7, False, (3, 37)),
        # Bold repeats the bitmap a pixel further, and above 50 pixels per em it moves the outline.
        (9.7, True, (3, 43)),
        (60.0, False, (18, 222)),
        (60.0, True, (18, 237)),
    ],
)
def test_the_ink_of_a_simulated_italic_is_slanted(face, em, bold, sixths):
    """The foot of the A ends at 0.55 of the em without a slant, and its top, at 0.2 of the em, reaches further with it."""
    options = {"embolden": bold, "oblique": True}
    index, linear = face.cmap[ord("A")], (1.0, 0.0, 0.0, 1.0)
    measures = CompatibleMeasures.create(face, em, linear, **options)
    assert [value / 65536 * round(em) * 6 for value in measures.ink(index)] == pytest.approx(sixths, abs=0.1)
    assert measures.advance(index) == CompatibleMeasures.create(face, em, linear, embolden=bold).advance(index)


def test_postscript_advances_are_not_rounded_to_pixels():
    """Measured on Windows: ten As of 6.6 pixels are 66 long, where TrueType's would be 70."""
    face = FontFace.from_path(FONTS / "cff.otf")
    a, level = face.cmap[ord("A")], (1.0, 0.0, 0.0, 1.0)
    assert CompatibleMeasures.create(face, 11.0, level, embolden=False) is None
    for bold, advance in (False, 600), (True, 620):
        assert compatible_advances(face, 11.0, level, embolden=bold)(a) == advance


def test_fitted_postscript_outlines_are_placed_by_a_rounded_scale():
    """Measured on Windows: 50 units of 1000 at 10 pixels are 0.4997 of one, not 0.5, so that the B, which
    begins at -50, does not have the pixel before."""
    face = FontFace.from_path(FONTS / "cff.otf")
    options = {**PLAIN, "hint": FITTED, "family": face.family}
    boxes = [ink(drawn(FontCollection([face]), text, (20, 20, 0, 0), 10.0, **options)) for text in "AB"]
    assert [(left, right) for left, _, right, _ in boxes] == [(20, 25), (20, 23)]


@pytest.mark.parametrize("style", [FontStyle.ITALIC, FontStyle.BOLD | FontStyle.ITALIC])
def test_slanted_ink_stays_within_a_line_without_margins(fonts, style):
    """The line is 19.95 pixels long, and its letters move together where the slant would take them out of it."""
    image = drawn(fonts, "BA", (20, 20, 0, 0), 19.0, hint=FITTED, style=style, **PLAIN)
    assert (ink(image)[0], ink(image)[2]) == (20, 40)


def test_hidden_ampersands_take_no_part_in_the_adjustment(fonts):
    """At 6.6 pixels per em a B of 2.97 has 3, and five of them have to be as long as 14.85."""
    for size in (5.6, 6.6, 7.8):
        pictures = [
            drawn(fonts, text, (0, 0, 60, 40), size, hint=FITTED, hotkey_prefix=prefix)
            for text, prefix in (("BBBBB\nA", HotkeyPrefix.NONE), ("B&BB&BB\nA", HotkeyPrefix.HIDE))
        ]
        assert ImageChops.difference(*pictures).getbbox() is None


def test_lines(fonts):
    # 1.2 em from line to line: the sum of ascent and descent in Windows' metrics.
    image = drawn(fonts, "A B A\nB", (10, 10, 40, 100), **PLAIN)
    assert spans(image, 1) == [(14, 32), (38, 52), (66, 80)]
    assert spans(image.crop((0, 34, 128, 60))) == [(11, 21)]


def test_lines_follow_the_transform(fonts):
    turned = fixed.SetWorldTransform((0.0, 1.0, -1.0, 0.0, 128.0, 0.0))
    for style in 0, FontStyle.UNDERLINE:
        upright = drawn(fonts, "AB\nB", (10, 10, 0, 0), style=style, **PLAIN)
        rotated = drawn(fonts, "AB\nB", (10, 10, 0, 0), records=[turned], style=style, **PLAIN)
        assert ink(rotated.transpose(Image.Transpose.ROTATE_90)) == ink(upright)


def test_vertical_text(fonts):
    flags = Flag.DIRECTION_VERTICAL
    image = drawn(fonts, "AA A", (10, 10, 100, 40), flags=flags, **PLAIN)
    # The first line of 40 pixels has both, and the second one is to its right.
    assert spans(image) == [(16, 30), (40, 54)]
    assert spans(image.crop((0, 0, 34, 128)), 1) == [(11, 21), (23, 33)]


def test_clip_and_lines_outside(fonts):
    text, rect = "A\nA\nA", (10, 10, 13, 40)
    assert ink(drawn(fonts, text, rect, **PLAIN)) == (11, 14, 21, 50)
    assert ink(drawn(fonts, text, rect, flags=Flag.NO_CLIP, trimming=0, **PLAIN)) == (11, 14, 21, 76)
    # A line of which three quarters are cut is left out, and with the flag any that does not fit.
    assert ink(drawn(fonts, text, (10, 10, 30, 29), **PLAIN))[3] == 28
    assert ink(drawn(fonts, text, rect, flags=Flag.LINE_LIMIT, **PLAIN))[3] == 28


def test_rectangles_that_gdi_plus_refuses(fonts):
    for rect in (10, 10, -50, 30), (10, 10, 50, -30), (300, 10, 50, 50), (1e30, 0, 9, 9):
        assert ink(drawn(fonts, "A", rect)) is None
    # Without one of the sides there is no clip, and the text of one line has any length.
    assert ink(drawn(fonts, "AAAAAAAA", (10, 10, 0, 30), **PLAIN))[2] > 100


def test_trimming(fonts):
    def widths(trimming, flags=Flag.NO_WRAP | Flag.NO_FONT_FALLBACK):
        return spans(drawn(fonts, "BAB AB", (10, 10, 50, 30), trimming=trimming, flags=flags, **PLAIN))

    whole = widths(StringTrimming.NONE)
    assert whole[-1][1] == 60  # Cut by the clip.
    assert widths(StringTrimming.CHARACTER)[-1][1] <= 60
    assert widths(StringTrimming.WORD)[-1][1] < 45
    # Three dots, which are boxes in this font, need 30 of the 50 pixels. More than half is too much.
    assert widths(StringTrimming.ELLIPSIS_CHARACTER) == widths(StringTrimming.CHARACTER)
    image = drawn(fonts, "BBBBBBBBBBBBBB", (10, 10, 70, 30), trimming=3, flags=Flag.NO_WRAP | 0x400, **PLAIN)
    assert ink(image)[2] <= 80


@pytest.mark.parametrize(
    ("text", "width", "expected"),
    [
        ("C:\\\\AAA\\\\B.t", 400, "C:\\\\AAA\\\\B.t"),
        # As much of the begin as there is room for: 60 or 30, as the end takes 30 and the ellipsis 20.
        ("C:\\\\AAAAAA\\\\B.t", 110, "C:\\\\AA\u2026\\\\B.t"),
        ("C:\\\\AAAAAA\\\\B.t", 80, "C:\\\\\u2026\\\\B.t"),
        # Without a backslash, or with too much behind it, both sides have the same room.
        ("AAAAAAAAAA", 80, "AA\u2026AA"),
        ("A\\\\AAAAAAAAA", 80, "A\\\\\u2026AA"),
        # None where the ellipsis does not fit.
        ("AAAAAAAAAA", 15, "AAAAAAAAAA"),
    ],
)
def test_ellipsis_in_paths(text, width, expected):
    """In Liberation Sans at 20 pixels an A is 13.3 wide, a dot and a backslash 5.6, and C 14.4."""
    text, expected = (value.replace("\\\\", "\\") for value in (text, expected))
    sans = FontFace.bundled_sans()
    options = {"family": sans.family, **PLAIN, "flags": Flag.NO_WRAP | Flag.NO_CLIP, "size": 256}
    fonts, rect = FontCollection([sans]), (2, 2, width, 40)
    image = drawn(fonts, text, rect, trimming=StringTrimming.ELLIPSIS_PATH, **options)
    assert spans(image) == spans(drawn(fonts, expected, (2, 2, 400, 40), **options))


def test_a_path_that_breaks_before_a_mark_is_shortened():
    """The line ends between the space and the mark on it, which are one glyph cluster, so its end is a place to cut."""
    fonts, family = FontCollection([FontFace.from_path(FONTS / "fallback.ttf")]), "Pillow WMF Fallback"
    tabs = {"tab_stops": (10.0, 10.0, -5.0), "first_tab_offset": 7.0}
    rect, text = (3, 3, 20, 120), "\t \u0323"
    assert not playing(fonts, text, rect, 12.0, family=family, trimming=StringTrimming.ELLIPSIS_PATH, **tabs)[1]


def test_decoration(fonts):
    """Lines under text are as long as it is, and at least one pixel wide."""
    plain = drawn(fonts, "AB", (10, 10, 60, 40))
    for text in "AB", "AB  ", "AB\n":
        ruled = ImageChops.difference(plain, drawn(fonts, text, (10, 10, 60, 40), style=FontStyle.UNDERLINE))
        left, top, right, bottom = ruled.getbbox()
        assert left <= 15 and 34 <= right <= 36 and bottom - top == 1


def test_hotkeys(fonts):
    plain = drawn(fonts, "BA", (10, 10, 60, 40))
    assert drawn(fonts, "B&A", (10, 10, 60, 40), hotkey_prefix=2) == plain
    shown = ImageChops.difference(plain, drawn(fonts, "B&A", (10, 10, 60, 40), hotkey_prefix=1)).getbbox()
    assert shown[0] >= 19 and shown[3] - shown[1] == 1
    # The same in a block, where the ampersand keeps a place without a width.
    plain = drawn(fonts, "BA\nA", (10, 10, 60, 60))
    assert drawn(fonts, "B&A\nA", (10, 10, 60, 60), hotkey_prefix=2) == plain


def test_fonts_without_opentype_layout_draw_letters_as_they_are():
    """Neither the presentation forms in the character map nor a lam-alef: as GDI+ draws them in such a font."""
    legacy = FontFace.from_path(FONTS / "legacy-arabic.ttf")
    fonts, family, flags = FontCollection([legacy]), legacy.family, Flag.NO_FONT_FALLBACK
    joined = "\u0628\u0644\u0627"
    forms = "\ufe91\ufefc"  # Of an initial beh and a final lam-alef.
    shown = drawn(fonts, joined, (10, 10, 100, 40), family=family, flags=flags)
    # A space without a width between them, which would part letters that join, changes nothing.
    assert ink(shown) is not None
    assert spans(shown) == spans(
        drawn(fonts, joined[0] + "\u200b" + joined[1:], (10, 10, 100, 40), family=family, flags=flags)
    )
    assert shown != drawn(fonts, forms, (10, 10, 100, 40), family=family, flags=flags)
    # Points stand where they are, beside the letter, without a precomposed character from the map.
    pointed = drawn(fonts, "\u05d1\u05bc", (10, 10, 100, 40), family=family, flags=flags)
    assert pointed != drawn(fonts, "\ufb31", (10, 10, 100, 40), family=family, flags=flags)


# What is missing


def upright_marks(text, family, hint=UNFITTED):
    fonts = FontCollection(
        [FontFace.from_path(FONTS / name) for name in ("upright-positions.ttf", "upright-anchors.ttf")]
    )
    options = {"flags": Flag.DIRECTION_VERTICAL | Flag.NO_FONT_FALLBACK, "family": family, "em": 12.0, "hint": hint}
    return playing(fonts, text, (10, 10, 30, 100), **options)


@pytest.mark.parametrize("hint", [FITTED, UNFITTED])
def test_upright_marks_without_anchors_stand_in_the_cell_of_their_base(hint):
    """Ki lacks the anchor for dakuten that ka has. The mark stands where ki does, and ki keeps its cell."""
    family = "Pillow WMF Upright Anchors"
    alone, reasons = upright_marks("\u30ad\u30ab", family, hint)
    marked, more = upright_marks("\u30ad\u3099\u30ab", family, hint)
    assert reasons == more == []
    assert spans(marked, axis=1)[-1] == spans(alone, axis=1)[-1]
    assert ImageChops.difference(marked, alone).getbbox()[3] <= spans(alone, axis=1)[0][1]
    # GDI+ leaves it out of text that reads from right to left.
    alone, marked = (upright_marks(f"\u202e\u30ad{mark}\u202c\u05d0", family, hint)[0] for mark in ("", "\u3099"))
    assert marked != alone


def vert_fonts(*names):
    return FontCollection([FontFace.from_path(FONTS / name) for name in names])


@pytest.mark.parametrize(
    "name,family,replaced",
    [
        ("upright-vert-gsub.ttf", "Pillow WMF Vert GSUB", True),
        ("upright-vert-gpos.ttf", "Pillow WMF Vert GPOS", True),
        ("upright-vert-gdef.ttf", "Pillow WMF Vert GDEF", False),
        ("upright-vert-unused.ttf", "Pillow WMF Vert Unused", False),
        ("upright-vert-ccmp-last.ttf", "Pillow WMF Vert Ccmp Last", True),
        ("upright-vrt2-gsub.ttf", "Pillow WMF Vrt2 GSUB", False),
    ],
)
def test_vertical_forms_of_vert_beside_another_feature_in_fonts_with_gdef(name, family, replaced):
    """In a font with GDEF, ``vert`` gives its forms only where the script has another feature too. ``vrt2`` gives
    none. The long vowel mark's own form lies across the column, its vertical form along it."""
    flags = Flag.DIRECTION_VERTICAL | Flag.NO_FONT_FALLBACK
    left, top, right, bottom = ink(drawn(vert_fonts(name), "\u30fc", (10, 10, 30, 60), family=family, flags=flags))
    assert (bottom - top > right - left) == replaced


def test_upright_marks_without_anchors_on_vertical_forms_stand_in_their_cells():
    """Dakuten without an anchor after the long vowel mark that ``vert`` replaced stands in its cell, as on others."""
    fonts, family = vert_fonts("upright-vert-first.ttf"), "Pillow WMF Vert First"
    flags = Flag.DIRECTION_VERTICAL | Flag.NO_FONT_FALLBACK
    alone = drawn(fonts, "\u3042\u30fc\u3042", (10, 10, 30, 100), family=family, flags=flags, em=12.0)
    marked = drawn(fonts, "\u3042\u30fc\u3099\u3042", (10, 10, 30, 100), family=family, flags=flags, em=12.0)
    assert spans(marked, axis=1)[-1] == spans(alone, axis=1)[-1]
    assert marked != alone


def test_carriage_returns_without_line_feeds_are_hidden(fonts):
    """They end no line and have neither width nor ink, also where the font has a glyph for them."""
    returns = FontCollection([FontFace.from_path(FONTS / "returns.ttf")])
    for collection, family in ((fonts, FAMILY), (returns, "Pillow WMF Returns")):
        for flags in (0, Flag.DISPLAY_FORMAT_CONTROL):
            options = {"family": family, "flags": flags, "em": 12.0}
            plain = drawn(collection, "ABBA", (10, 10, 100, 100), **options)
            assert drawn(collection, "\rAB\r\rBA\r", (10, 10, 100, 100), **options) == plain


@pytest.mark.parametrize(
    ("digits", "language"),
    [
        (DigitSubstitution.USER, 0x0401),
        (DigitSubstitution.NONE, 0x0401),
        (DigitSubstitution.NATIONAL, 0x0409),
        (DigitSubstitution.TRADITIONAL, 0x0407),
        (DigitSubstitution.NATIONAL, 0),
        (DigitSubstitution.NATIONAL, 0x0401),
        (DigitSubstitution.TRADITIONAL, 0x041E),
    ],
)
def test_digits_that_stay(digits, language):
    """DirectWrite draws the digits of the text in any case, though some are in runs of their own then."""
    sans = FontFace.bundled_sans()
    fonts, options = FontCollection([sans]), {"family": sans.family, "digit_language": language}
    plain = drawn(fonts, "a 12\n3", (2, 2, 0, 0), family=sans.family)
    margins = {"leading_margin": 1 / 6, "trailing_margin": 1 / 6, "tracking": 1.03}
    image = drawn(fonts, "a 12\n3", (2, 2, 0, 0), digit_substitution=digits, **options, **margins)
    assert spans(image) == spans(plain)


def test_digits_to_substitute_make_a_block():
    """A line with them is laid out as a block, whose runs of numbers fill the line by themselves."""
    sans = FontFace.bundled_sans()
    fonts = FontCollection([sans])
    options = {"family": sans.family, "hint": FITTED, "digit_language": 0x0401}
    text, rect = "A12+3.4 B", (2, 2, 100, 20)
    line = drawn(fonts, text, rect, digit_substitution=DigitSubstitution.NONE, **options)
    block = drawn(fonts, text, rect, digit_substitution=DigitSubstitution.NATIONAL, **options)
    assert spans(block) != spans(line)


def test_upright_characters_in_vertical_text():
    """They are not turned, and are as far apart as their cells are high: 20 and 18.8 pixels at this size."""
    face = FontFace.from_path(FONTS / "upright.ttf")
    fonts, options = FontCollection([face]), {"family": face.family, "flags": Flag.DIRECTION_VERTICAL, **PLAIN}
    image = drawn(fonts, "\u4e00\u3042\u4e00", (40, 2, 0, 0), em=20.0, hint=FITTED, **options)
    bars = spans(image, axis=1)
    assert len(bars) == 3 and bars[2][0] - bars[0][0] == 39
    # A bar across is still one across, and the letters beside them are turned.
    (left, right), (top, bottom) = spans(image.crop((0, bars[0][0], 128, bars[0][1])))[0], bars[0]
    assert right - left > 4 * (bottom - top)
    turned = drawn(fonts, "AB", (40, 2, 0, 0), em=20.0, hint=FITTED, **options)
    assert ink(turned)[2] - ink(turned)[0] < ink(turned)[3] - ink(turned)[1]


def test_upright_paths_are_centred_by_tracked_widths():
    """Drawn as a path, an upright glyph is centred across its column as if the font's widths had the tracking."""
    face = FontFace.from_path(FONTS / "upright.ttf")
    fonts, options = FontCollection([face]), {"family": face.family, "flags": Flag.DIRECTION_VERTICAL, **PLAIN}
    # So wide that it is a path, and low enough to see.
    records = (fixed.SetWorldTransform((8.2, 0.0, 0.0, 0.09, -10.0, 2.0)),)
    lefts = []
    for tracking in (1.0, 1.5):
        image = drawn(fonts, "\u3042", (0, 0, 100, 600), em=100.0, records=records, **options | {"tracking": tracking})
        lefts.append(ink(image)[0])
    # Its origin is 150 units before the column's baseline, or 225 with the tracking: 0.82 pixels each.
    assert lefts[0] - lefts[1] in (61, 62)


@pytest.fixture
def linked():
    """The fonts for fallback, as the reference workflow links them on Windows."""
    script = runpy.run_path(str(Path(__file__).resolve().parents[3] / "scripts/kerning_font.py"))
    names = ("fallback.ttf", "fallback-link.ttf", "upright.ttf")
    links = {family: tuple(name for _, name in targets) for family, targets in script["LINKS"].items()}
    return FontCollection([FontFace.from_path(FONTS / name) for name in names], fallbacks=links)


def test_characters_that_the_font_lacks_come_from_its_links(linked):
    """Kana from the first link, the ideograph from the second, each as a run of its own."""
    options = {"family": "Pillow WMF Fallback", **PLAIN, "em": 20.0}
    image = drawn(linked, "A\u3042\u4e00", (2, 2, 0, 0), **options)
    lone = drawn(linked, "A\u3042\u4e00", (2, 2, 0, 0), flags=Flag.NO_FONT_FALLBACK, **options)
    assert spans(image) != spans(lone)
    # The ideograph is a bar 0.94 em wide, the kana 0.34 em at a size 1/0.94 larger than the font's.
    columns = spans(image)
    assert columns[1][1] - columns[1][0] == round(0.34 * 20 / 0.94) and columns[2][1] - columns[2][0] in (18, 19)


@pytest.mark.parametrize("backward", [0, Flag.DIRECTION_RIGHT_TO_LEFT])
def test_characters_from_links_turn_in_vertical_text(linked, backward):
    """The digit of the link lies where that font by itself puts it."""
    options = {**PLAIN, "em": 24.0, "flags": Flag.DIRECTION_VERTICAL | backward}
    own, link = (
        ink(drawn(linked, "1", (4, 4, 60, 60), family=f"Pillow WMF {family}", **options))
        for family in ("Upright", "Fallback")
    )
    assert own == link and own is not None


def test_end_user_characters_keep_glyph_0(linked):
    """GDI+ asks only the font of end-user defined characters for them, which nothing links to."""
    options = {"family": "Pillow WMF Fallback", **PLAIN, "em": 20.0}
    image, reasons = playing(linked, "\ue800", (2, 2, 0, 0), **options)
    assert reasons == [] and spans(image) == spans(drawn(linked, "\ue800", (2, 2, 0, 0), flags=0x400, **options))
    assert spans(drawn(linked, "\ue000", (2, 2, 0, 0), **options)) != spans(image)


def test_words_that_the_font_lacks_are_not_shaped_again_for_each_other(linked, monkeypatch):
    """What is left of a run after each of them has the same glyphs as before."""
    shaped, shape = [], Shaping.shape
    monkeypatch.setattr(
        Shaping, "shape", lambda self, face, text, *a, **k: shaped.append(text) or shape(self, face, text, *a, **k)
    )
    text = "\u3042\u3042 " * 200
    drawn(linked, text, (2, 2, 120, 120), family="Pillow WMF Fallback", **PLAIN)
    assert sum(map(len, shaped)) <= 2 * len(text)


def test_shaping_again_counts_as_work(monkeypatch):
    """The features of a font can depend on all that is left of the run."""
    monkeypatch.setattr("pillow_wmf.emfplus.shaped_lines.RESHAPED_WORK", 1_000_000)
    options = {"family": "Pillow WMF Arabic Marks", **PLAIN}
    fonts = FontCollection([FontFace.from_path(FONTS / "arabic-marks.ttf")])
    drawn(fonts, "\u0645 " * 5, (2, 2, 120, 120), **options)
    with pytest.raises(ResourceLimitError):
        drawn(fonts, "\u0645 " * 100, (2, 2, 120, 120), **options)


@pytest.mark.parametrize(
    ("name", "text", "script"),
    [
        ("plain-marks", "A\u0301\u0301 \u0416\u0301 a\u0301\u0323\u0416\u200d\ud83d\ude00\u0301.", LATIN),
        ("marks", "\u0416 \u0416\u200c\u0416 ", LATIN),
        ("upright", "\uac00\ud55c \u1100\u1161\u11a8\u1102\u1161\u1100 \ud55c", HANGUL),
        ("plain-scripts", "\u0915\u094d\u0937 \u0937\u093f\u200d\u0915", DEVANAGARI),
        ("plain-scripts", "\u0628\u064e \u064e\u0628\u200c\u0628", ARABIC),
        # Fonts with features, but not for these letters.
        ("marks", "\u0e01\u0e48 \u0e01\u0e34\u0e01 \u0e01", THAI),
        ("kerning", "\u0780\u07a6\u0781 \u0780\u07a6", THAANA),
        ("universal", "\u1780\u17b7 \u1780\u17b6\u1780", KHMER),
    ],
)
@pytest.mark.parametrize("backward", [False, True])
def test_the_rest_of_a_run_is_what_it_is_by_itself(name, text, script, backward):
    face = FontFace.from_path(FONTS / f"{name}.ttf")
    shape = lambda text: Shaping().shape(face, text, script, characters_of(face), backward=backward)  # noqa: E731
    # The entries tell the shaper what to do. Without one it only matters whether there are any.
    seen = lambda run: run and replace(run, entries=run.entries is None, restarts={})  # noqa: E731
    whole = shape(text)
    assert len(whole.restarts) > 2
    for at in whole.restarts:
        rest = shape(text[at:])
        assert seen(whole.head(len(text) - at, len(whole.glyphs), at)) == seen(rest)
        assert seen(before_missing(whole, at)) == seen(before_missing(rest, 0))


def ruled(fonts, text, style, left, right, **options):
    """The rows of a line along a string from one column to another, which the string alone does not fill."""
    rows = []
    for current in (style, 0):
        image = drawn(fonts, text, (2, 2, 0, 0), style=current, **options)
        rows.append(
            {y for y in range(image.height) if ink(image.crop((left, y, right, y + 1))) == (0, 0, right - left, 1)}
        )
    return sorted(rows[0] - rows[1])


def test_one_underline_for_runs_of_several_faces(linked):
    """Its place is the mean of those of the faces, weighed by the lengths of the runs: the first link's lies lower."""
    options = {"family": "Pillow WMF Fallback", **PLAIN, "em": 20.0}
    rows = [ruled(linked, text, FontStyle.UNDERLINE, 4, 12, **options) for text in ("AA", "A\u3042", "\u3042\u3042")]
    assert rows[0] < rows[1] < rows[2]
    assert ruled(linked, "A\u3042A\u3042", FontStyle.UNDERLINE, 4, 40, **options) == rows[1]


def test_each_run_has_the_strikeout_of_its_face(linked):
    options = {"family": "Pillow WMF Fallback", **PLAIN, "em": 20.0}
    font, link = (ruled(linked, text, FontStyle.STRIKEOUT, 4, 12, **options) for text in ("AA", "\u3042\u3042"))
    assert link < font
    assert ruled(linked, "AA\u3042\u3042", FontStyle.STRIKEOUT, 4, 24, **options) == font
    assert ruled(linked, "AA\u3042\u3042", FontStyle.STRIKEOUT, 28, 50, **options) == link


def test_numbers_take_characters_from_links(linked):
    """Full-width digits come from the first link, also in a number whose digits the format would substitute."""
    options = {"family": "Pillow WMF Fallback", **PLAIN, "digit_language": 0x0401}
    text = "A\uff11.\uff12B"
    substituted = drawn(linked, text, (2, 2, 0, 0), digit_substitution=DigitSubstitution.NATIONAL, **options)
    alone = drawn(linked, text, (2, 2, 0, 0), digit_substitution=DigitSubstitution.NATIONAL, flags=0x400, **options)
    assert spans(substituted) != spans(alone)
    assert spans(substituted) == spans(
        drawn(linked, text, (2, 2, 0, 0), digit_substitution=DigitSubstitution.NONE, **options)
    )


@pytest.mark.parametrize("name, shown", [("hyphens", False), ("hyphens-notdef", True), ("hyphens-dash", False)])
def test_soft_hyphens_are_measured_as_the_glyph_of_u0001(name, shown):
    """Line Services tries a line that ends at a soft hyphen with the width of the font's glyph for U+0001, which is
    glyph 0 in these faces: half an em, or 0.3 em in the second face. A hyphen-minus plays no part. If the letters and
    that width do not fit, the line ends there without a hyphen.

    Text from right to left places the hyphen at the left of the letters, by its own width (0.2 em), and the letters
    as far from the line's start as that measure, 12 pixels here."""
    face = FontFace.from_path(FONTS / f"{name}.ttf")
    fonts, options = FontCollection([face]), {"em": 40.0, "family": face.family, **PLAIN}
    # The box holds the letters (1.16 em) and 0.3 em, but not half an em.
    hyphenated = drawn(fonts, "\u05d0\u05d1\u00ad\u05d2\u05d0", (2, 2, 62, 0), **options)
    broken = drawn(fonts, "\u05d0\u05d1\n\u05d2\u05d0", (2, 2, 62, 0), **options)
    top, letters = (0, 2, 128, 30), (0, 20, 128, 34)
    if not shown:
        assert hyphenated == broken
        return
    (left, right), ((hyphen, _), (begin, end)) = spans(broken.crop(top))[0], spans(hyphenated.crop(top))
    assert (begin, end) == (left + 12, right + 12)
    # The ink of the hyphen and of the bet both begin 40 units after their places.
    assert spans(hyphenated.crop(letters))[0][0] - hyphen == 8


def test_fonts_of_east_asia(face):
    """In fonts with a code page of East Asia a line can end at either side of more characters."""
    eastern = FontFace(face.data)
    eastern.codepages |= 1 << 17
    options = {"flags": Flag.NO_FONT_FALLBACK, **PLAIN}
    # The font shows glyph 0 for a section sign, which belongs to the word elsewhere.
    for font, expected in ((face, "A\nAA\u00a7B"), (eastern, "A AA\u00a7\nB")):
        fonts = FontCollection([font])
        image = drawn(fonts, "A AA\u00a7B", (2, 2, 60, 0), **options)
        assert spans(image) == spans(drawn(fonts, expected, (2, 2, 0, 0), **options))


# Ligatures and kerning


@pytest.fixture
def kerned():
    return FontFace.from_path(FONTS / "kerning.ttf")


# The number of each script of India by its newer name.
SCRIPT_OF = {tags[0]: number for number, tags in INDIC.items()}


def characters_of(face):
    """The glyphs of single characters."""
    return lambda text: [face.cmap.get(ord(character), 0) for character in text]


def test_kerning_fonts_are_reproducible(load_script):
    files = load_script("kerning_font.py")["FILES"]
    assert len(files) == 77
    for name, data in files.items():
        assert data() == (FONTS / name).read_bytes()


def test_thai_fonts_are_reproducible(load_script):
    files = load_script("thai_font.py")["FILES"]
    assert len(files) == 3
    for name, data in files.items():
        assert data() == (FONTS / name).read_bytes()


@pytest.mark.parametrize(
    ("family", "text", "names"),
    [
        # Sara am comes apart in Thai, and its nikhahit goes before the tone marks.
        ("thai", "\u0e01\u0e33", ["koKai", "nikhahit", "saraAa"]),
        ("thai", "\u0e01\u0e48\u0e33", ["koKai", "nikhahit", "maiEk", "saraAa"]),
        # A mark that begins the text stands on a dotted circle, and a descender goes before a vowel below.
        ("thai", "\u0e48\u0e01", ["dottedcircle", "maiEk", "koKai"]),
        ("thai", "\u0e0d\u0e38", ["yoYing.short", "saraU"]),
        # Not so in Lao, nor in a font without OpenType layout for Thai.
        ("thai", "\u0e81\u0eb3", ["laoKo", "laoSaraAm"]),
        ("plain-thai", "\u0e01\u0e48\u0e33", ["koKai", "maiEk", "saraAm"]),
    ],
)
def test_thai_and_lao(family, text, names):
    assert shaped_names(f"{family}.ttf", text) == names


@pytest.mark.parametrize(
    ("text", "names"),
    [
        # Sara am comes apart, and its nikhahit goes before the marks above.
        ("\u0e81\u0ec8\u0eb3", ["ko", "niggahita", "maiEk", "saraAa"]),
        ("\u0e81\u0eb8\u0eb3", ["ko", "saraU", "niggahita", "saraAa"]),
        # Marks without a letter stand on dotted circles, as do those below after one above.
        ("\u0eb4", ["dottedcircle", "saraI"]),
        ("\u0eb3\u0ec8", ["dottedcircle", "niggahita", "saraAa", "dottedcircle", "maiEk"]),
        ("\u0ec0\u0eb4", ["saraE", "dottedcircle", "saraI"]),
        ("\u0e81\u0eb4\u0eb8", ["ko", "saraI", "dottedcircle", "saraU"]),
        ("\u0e81\u0ec8\u0eb4", ["ko", "maiEk", "saraI"]),
        # A virama goes behind a mark below, and can follow a vowel.
        ("\u0e81\u0eba\u0eb8", ["ko", "saraU", "virama"]),
        ("\u0ec0\u0eba", ["saraE", "virama"]),
        ("A\u0eba", ["A", "dottedcircle", "virama"]),
        ("\u0e82\u0eb8\u0ec8", ["kho.short", "saraU", "maiEk"]),
        # A joiner changes nothing, but after a character of no script a sara am has a blank for its nikhahit.
        ("\u0e81\u200c\u0eb3", ["ko", "niggahita", "space", "saraAa"]),
        (" \u0e81\u0eb3", ["space", "ko", "space", "saraAa"]),
        (" \u0e81\u0ec8\u0eb3", ["space", "ko", "space", "maiEk", "saraAa"]),
    ],
)
def test_lao_in_a_font_with_substitutions_for_it(text, names):
    assert shaped_names("lao.ttf", text) == names


@pytest.mark.parametrize(("tag", "placed"), [("lao", False), ("DFLT", True)])
def test_positions_for_lao_need_substitutions_for_it(load_script, tag, placed):
    """Without these, only positions for the default script count."""
    script = load_script("thai_font.py")
    features = f"languagesystem {tag} dflt;" + "".join(
        line for line in script["LAO_FEATURES"].splitlines() if not line.startswith(("languagesystem", "feature ccmp"))
    )
    face = FontFace(script["font_bytes"]("Lao", script["LAO_GLYPHS"], features, unicode=1 | 1 << 25, pages=1))
    assert (ScriptShaper.create(face, LAO) is not None) == placed


def shaped_names(name, text):
    face = FontFace.from_path(FONTS / name)
    order = face_order(face)
    script = LAO if any("\u0e80" <= character <= "\u0eff" for character in text) else THAI
    run = Shaping().shape(face, text, script, characters_of(face))
    return [order[index] for index in run.glyphs]


@pytest.mark.parametrize(
    ("text", "script", "names"),
    [
        # The font's composition changes the first letter and deletes the second.
        ("\u0e81\u0e82\u0e81\u0e81", LAO, ["formed.lao", "gone.lao", "joined.lao"]),
        ("\u0e01\u0e02\u0e01\u0e01", THAI, ["formed.thai", "gone.thai", "joined.thai"]),
        # Windows doesn't compose the scripts of India.
        ("\u0915\u0924\u0915\u0915", DEVANAGARI, ["kept.dev2", "gone.dev2", "kept.dev2", "kept.dev2"]),
    ],
)
def test_composition_by_the_font(text, script, names):
    face = FontFace.from_path(FONTS / "deletions.ttf")
    order = face_order(face)
    run = Shaping().shape(face, text, script, characters_of(face))
    assert [order[index] for index in run.glyphs] == names


def test_an_abbreviation_mark_by_itself_keeps_its_width():
    face = FontFace.from_path(FONTS / "syriac-arabic.ttf")
    for text, narrow in (("\u070f", set()), ("\u070f\u0712", {0})):
        assert Shaping().shape(face, text, SYRIAC, characters_of(face)).narrow == narrow


def test_syriac_takes_the_vowel_marks_of_arabic():
    beth, fatha, beh = "\u0712\u064e\u0628"
    assert list(runs(beth + fatha + beth)) == [(0, 3, SYRIAC)]
    assert list(runs(beth + beh + beth)) == [(0, 1, SYRIAC), (1, 2, ARABIC), (2, 3, SYRIAC)]


def test_a_thai_font_can_split_a_glyph(load_script):
    script = load_script("thai_font.py")
    lookup = "    sub yoYing' ["
    features = script["FEATURES"].replace(lookup, f"    sub saraAiMaimalai by saraE saraA;\n{lookup}", 1)
    face = FontFace(script["font_bytes"]("Split", script["GLYPHS"] | script["SHORT"], features, **script["BITS"]))
    order = face_order(face)
    run = Shaping().shape(face, "\u0e01\u0e44\u0e01", THAI, characters_of(face))
    assert [order[index] for index in run.glyphs] == ["koKai", "saraE", "saraA", "koKai"]
    assert run.clusters == [0, 1, 3]


def face_order(face):
    with TTFont(BytesIO(face.data)) as font:
        return font.getGlyphOrder()


@pytest.mark.parametrize(
    ("text", "end", "expected"),
    [
        ("\u0e01\u0e33 \u0e1b\u0e34", 3, False),  # Before a word of one consonant.
        ("\u0e01\u0e33 \u0e1b\u0e01", 3, True),  # Before one of two, which a dictionary could split.
        ("\u0e01\u0e33\u0e1b\u0e01", 2, True),  # Inside a word.
        ("AB CD", 3, False),
    ],
)
def test_lines_of_thai_break_only_where_no_dictionary_could(text, end, expected):
    assert Paragraphs(text, [10] * len(text)).by_dictionary(end) == expected


@pytest.fixture
def thai():
    return FontCollection([FontFace.from_path(FONTS / "thai.ttf")])


def thai_lines(fonts, text, width):
    return drawn(fonts, text, (0.0, 0.0, width, 120.0), family="Pillow WMF Thai").tobytes()


def thai_picture(*texts, width):
    """The bytes of a file with strings of Thai one under the other, each in its own rectangle."""
    writer = Writer()
    font = writer.define(0, Font(20.0, 0, 0, "Pillow WMF Thai"))
    for number, text in enumerate(texts):
        writer.add(
            DrawString(0xFF000000, NO_OBJECT, (0.0, 60.0 * number, width, 60.0), text, font=font, color_brush=True)
        )
    far, device = 127, ReferenceDevice((1280, 1024), (320, 256))
    return writer.metafile(bounds=(0, 0, far, far), frame=(0, 0, 25 * far, 25 * far), device=device).to_bytes()


def warnings(caplog):
    return [record.getMessage() for record in caplog.records if record.name == "pillow_wmf"]


def test_lines_break_inside_thai_words_where_icus_dictionary_has_them(thai):
    """ICU has ไป|เก้า|ปี|ปู่, and the line ends after the last of its words that fits."""
    assert thai_lines(thai, "ไปเก้าปีปู่", 50.0) == thai_lines(thai, "ไปเก้า\nปีปู่", 50.0)
    assert thai_lines(thai, "ไปเก้าปีปู่", 50.0) != thai_lines(thai, "ไปเก้าปีปู่", 120.0)


def test_lines_broken_by_icus_dictionary_are_reported_once_for_each_picture(thai, caplog):
    with caplog.at_level(logging.WARNING, logger="pillow_wmf"):
        image = render(thai_picture("ไปเก้าปีปู่", "ไปเก้าปีปู่", width=50.0), (128, 128), fonts=thai)
    assert image.info["wmf_approximations"] == [THAI_AND_LAO]
    assert warnings(caplog) == [f"Approximation: {THAI_AND_LAO}"]


@pytest.mark.parametrize(
    ("text", "width"),
    [
        ("ไปเก้าปีปู่", 120.0),  # It fits.
        ("ไป ปู่", 30.0),  # It breaks at a blank, before a word of one consonant.
    ],
)
def test_thai_that_no_dictionary_breaks_is_not_reported(thai, caplog, text, width):
    with caplog.at_level(logging.WARNING, logger="pillow_wmf"):
        image = render(thai_picture(text, width=width), (128, 128), fonts=thai)
    assert "wmf_approximations" not in image.info and warnings(caplog) == []


def test_thai_still_breaks_at_blanks_as_before(thai):
    assert thai_lines(thai, "ไป ปู่", 30.0) == thai_lines(thai, "ไป\nปู่", 30.0)
    assert thai_lines(thai, "ไป ปู่", 30.0) != thai_lines(thai, "ไป ปู่", 120.0)


def test_devanagari_font_is_reproducible(load_script):
    for name, data in load_script("indic_font.py")["FILES"].items():
        assert data() == (FONTS / name).read_bytes()


@pytest.mark.parametrize(
    ("text", "names"),
    [
        # The vowel sign i goes before its consonants, also before half forms and after a reph.
        ("\u0915\u093f", ["iMatra", "ka"]),
        ("\u0915\u094d\u0924\u093f", ["iMatra", "ka.half", "ta"]),
        ("\u0930\u094d\u0915\u093f", ["iMatra", "ka", "reph"]),
        # A reph goes after the base, and ra after a virama takes its form below.
        ("\u0930\u094d\u0915\u0902", ["ka", "reph", "anusvara"]),
        ("\u0915\u094d\u0930", ["ka", "ra.below"]),
        ("\u0930\u094d\u0930", ["ra", "reph"]),
        # A conjunct, a half form that a joiner keeps, and a virama that a non-joiner keeps.
        ("\u0915\u094d\u0937", ["k_ssa"]),
        ("\u0915\u094d\u200d\u0937", ["ka.half", "space", "ssa"]),
        ("\u0915\u094d\u200c\u0937", ["ka", "virama", "space", "ssa"]),
        ("\u0924\u094d\u0924", ["t_ta"]),
        # A sign without a consonant stands on a dotted circle, and the vowel sign i goes before that, too.
        ("\u094d\u0915", ["dottedcircle", "virama", "ka"]),
        ("\u093f", ["iMatra", "dottedcircle"]),
    ],
)
def test_devanagari(text, names):
    face = FontFace.from_path(FONTS / "devanagari.ttf")
    order = face_order(face)
    run = Shaping().shape(face, text, DEVANAGARI, characters_of(face))
    assert [order[index] for index in run.glyphs] == names


@pytest.mark.parametrize("name", ["indic-positions.ttf", "indic-alternates.ttf"])
def test_devanagari_without_its_substitutions_is_not_positioned(name):
    """A font with marks and kerning for ``dev2`` but no substitutions for it is shaped as one without any layout."""
    face = FontFace.from_path(FONTS / name)
    cmap = characters_of(face)
    run = Shaping().shape(face, "\u0915\u093f \u0915\u0915\u0941\u0902 \u093f", DEVANAGARI, cmap)
    assert run.glyphs == cmap("\u0915\u093f \u0915\u0915\u0941\u0902 \u093f")
    assert run.shaper is None


@pytest.mark.parametrize("backward", [False, True])
@pytest.mark.parametrize("text", ["\u0750\u064e\u0751", "A\u0750\u0751\u0750", "\u0751\u0750\u064e", "\u0751"])
def test_arabic_letters_keep_what_substitution_deletes(text, backward):
    """The composition of the font deletes noon, which GDI+ keeps; one that replaces noon does replace it."""
    noons = []
    for name in ("turned-deletion.ttf", "turned-alternate.ttf"):
        face = FontFace.from_path(FONTS / name)
        order = face_order(face)
        run = Shaping().shape(face, text, ARABIC, characters_of(face), backward=backward)
        noons.append([order[index] for index in run.glyphs if order[index].startswith("noon")])
    assert len(noons[0]) == text.count("\u0751") and "noon.alt" not in noons[0]
    assert noons[1] == ["noon.alt"] * text.count("\u0751")


def test_devanagari_without_its_layout_keeps_its_glyphs():
    """No vowel sign moves before its consonant, and a sign without one gets no dotted circle."""
    face = FontFace.from_path(FONTS / "plain-scripts.ttf")
    cmap = characters_of(face)
    run = Shaping().shape(face, "\u0915\u093f \u093f", DEVANAGARI, cmap)
    assert run.glyphs == cmap("\u0915\u093f \u093f")
    assert run.clusters == [0, 0, 2, 2]  # A mark belongs to what is before it.


@pytest.mark.parametrize(
    ("text", "script", "names", "clusters"),
    [
        ("affio", 1, ["a", "ffi", "o"], [0, 1, 1, 1, 2]),
        ("xxx", 1, ["x.alt", "x.alt", "x"], [0, 1, 2]),
        ("o\u00e6o", 1, ["o", "a.half", "e.half", "o"], [0, 1, 3]),
        # Nothing of other languages or by choice alone, and Latin features without those of the script.
        ("Boo", 1, ["B", "o", "o"], [0, 1, 2]),
        ("ffi", 4, ["ffi"], [0, 0, 0]),
    ],
)
def test_substitutions(kerned, text, script, names, clusters):
    order = GLYPHS
    run = Shaping().shape(kerned, text, script, characters_of(kerned))
    assert run.clusters == clusters
    assert [order[index] for index in run.glyphs] == [name if name in order else ".notdef" for name in names]


@pytest.mark.parametrize(
    ("text", "script", "advances", "offsets"),
    [
        ("To", 1, [-180, 0], None),
        ("TA", 1, [-90, -20], [(0, 0), (-30, 40)]),
        ("VAV", 1, [-170, -170, 0], None),
        ("ll", 1, [0, 0], [(0, 120), (0, 0)]),
        ("\u0413\u0414", 4, [-230, 0], None),
        # The table ``kern`` has -300 for these, and no script but Cyrillic has the last two.
        ("AB", 1, None, None),
        ("\u0413\u0414", 1, None, None),
    ],
)
def test_kerning(kerned, text, script, advances, offsets):
    run = Shaping().shape(kerned, text, script, characters_of(kerned))
    if advances is None:
        assert run.entries is None
        return
    count = len(run.glyphs)
    assert run.positioned(0, count, [0] * count, 1000) == (advances, offsets or [(0, 0)] * count)
    # Whole pixels are rounded one by one, and halves to the right and up.
    assert run.positioned(0, count, [5] * count, 10)[0] == [5 + math.floor(value / 100 + 0.5) for value in advances]


def test_kerning_in_blocks(kerned):
    fonts, options = FontCollection([kerned]), {"family": kerned.family, "flags": Flag.NO_CLIP, **PLAIN}
    # A line of its own goes without kerning, and a block has it: 180, 90 and 20 thousandths of an em.
    for text, less in ("To", 9), ("TA", 6), ("AB", 0):
        line, block = (spans(drawn(fonts, text + end, (2, 2, 0, 0), 50.0, **options)) for end in ("", "\n "))
        last = -1 if text != "TA" else None
        assert [line[0][0], line[last or -1][1] - less] == [block[0][0], block[last or -1][1]]
    # The offset of the A after a T goes up too.
    assert ink(drawn(fonts, "A\n ", (2, 2, 0, 0), 50.0, **options))[3] == 45
    assert ink(drawn(fonts, "TA\n ", (2, 2, 0, 0), 50.0, **options))[3] == 43


def test_kerning_makes_room(kerned):
    """VAVAV is 3.1 em wide without kerning and 2.42 with it, but the first line ends before what is not measured."""
    fonts, options = FontCollection([kerned]), {"family": kerned.family, **PLAIN}
    rows = lambda width: len(spans(drawn(fonts, "VAVAV", (2, 2, width, 120), 20.0, **options), axis=1))  # noqa: E731
    assert rows(49) < rows(48)


def test_ligatures_stay_together(kerned):
    fonts, options = FontCollection([kerned]), {"family": kerned.family, **PLAIN, "flags": Flag.NO_FONT_FALLBACK}
    # A line that is too narrow for the ligature has all of it.
    assert ink(drawn(fonts, "ffi\nA", (2, 2, 6, 120), 20.0, **options, trimming=StringTrimming.NONE))[2] == 8
    wide = drawn(fonts, "offi", (2, 2, 14, 60), 20.0, **options)
    assert len(spans(wide, axis=1)) == 2
    # A hotkey in its middle underlines all of it.
    marked = drawn(fonts, "f&fi\n ", (2, 2, 0, 0), 20.0, hotkey_prefix=HotkeyPrefix.SHOW, **options)
    plain = drawn(fonts, "ffi\n ", (2, 2, 0, 0), 20.0, **options)
    assert ink(ImageChops.difference(marked, plain).point(lambda value: 255 - value)) == (2, 21, 19, 22)


# Right-to-left text. In its font alef has a box from -0.08 to 0.52 in an advance of 0.6 em, vav one from 0.08 to 0.2
# in 0.26, gimel one from 0.06 to 0.36 in 0.44, and A one from 0.02 to 0.56 in 0.62.

HEBREW = "Pillow WMF Hebrew"
ALEF, GIMEL, VAV = "\u05d0\u05d2\u05d5"
RIGHTWARD = {**PLAIN, "flags": 0}
LEFTWARD = {**PLAIN, "flags": Flag.DIRECTION_RIGHT_TO_LEFT}


@pytest.fixture(scope="module")
def hebrew():
    return FontCollection([FontFace.from_path(FONTS / "hebrew.ttf")])


def hebrew_spans(fonts, text, rect=(10, 10, 100, 60), **options):
    return spans(drawn(fonts, text, rect, 50.0, family=HEBREW, **options))


@pytest.mark.parametrize(
    ("text", "from_left", "from_right"),
    [
        # The text is 58 wide. Alef begins at 10 + 28 or at 80, and vav at 10 or at 52.
        (f"{ALEF} {VAV}", [(14, 20), (34, 64)], [(56, 62), (76, 106)]),
        (f"A {ALEF}", [(11, 38), (52, 82)], [(30, 60), (80, 107)]),
        # The bracket belongs to the direction of the paragraph, and to the other side it is another glyph.
        (f"{ALEF}(A", [(10, 36), (46, 55), (59, 86)], [(34, 61), (65, 74), (76, 106)]),
        # Vav is 0.09 em closer to gimel, 0.06 further to the left, and the line is 0.12 shorter.
        (f"{GIMEL}{VAV}", [(11, 17), (24, 39)], [(82, 88), (95, 110)]),
    ],
)
def test_places_from_right_to_left(hebrew, text, from_left, from_right):
    assert hebrew_spans(hebrew, text, **RIGHTWARD) == from_left
    assert hebrew_spans(hebrew, text, **LEFTWARD) == from_right


def test_lines_from_right_to_left(hebrew):
    """The blank at the end of a line stays beside text that goes on, but not on a line of its own."""
    options = {**RIGHTWARD, "flags": Flag.NO_CLIP}
    image = drawn(hebrew, f"A {ALEF} {ALEF}", (10, 10, 100, 60), 50.0, family=HEBREW, **options)
    # The second alef is 45 before the end of the first line, which is 91 long with its blank.
    assert spans(image.crop((0, 0, 128, 60))) == [(11, 38), (67, 97)]
    image = drawn(hebrew, f"{ALEF} {ALEF}", (10, 10, 50, 60), 50.0, family=HEBREW, **options)
    assert spans(image) == [(6, 36)]


def test_vertical_lines_from_the_right(hebrew):
    """A column is 50 wide, and the baseline of the first one 0.15 em from its left or 0.85 from its right."""
    rect, vertical = (10, 10, 100, 100), {**PLAIN, "flags": Flag.DIRECTION_VERTICAL}
    for flags, first, second in ((0, 17, 67), (Flag.DIRECTION_RIGHT_TO_LEFT, 67, 17)):
        options = {**vertical, "flags": vertical["flags"] | flags}
        image = drawn(hebrew, "B\nA", rect, 50.0, family=HEBREW, **options)
        assert spans(image) == sorted([(first, first + 35), (second, second + 10)])


def test_decoration_from_right_to_left(hebrew):
    shown = lambda **options: hebrew_spans(hebrew, f"{ALEF}&{VAV}", hotkey_prefix=HotkeyPrefix.SHOW, **options)  # noqa: E731
    # The line under vav begins at 110 - 42.99.
    assert shown(**LEFTWARD) == [(68, 106)]
    image = drawn(hebrew, f"A{ALEF} ", (10, 10, 100, 60), 50.0, style=FontStyle.UNDERLINE, family=HEBREW, **LEFTWARD)
    # A has a line of its own, right beside that of alef.
    assert spans(image.crop((0, 56, 128, 60))) == [(49, 110)]


def test_hebrew_hides_what_is_missing():
    """A GSUB table without one of four formatting characters makes glyph 0 one of them, in Hebrew only."""
    for name, hidden in (("bidi.ttf", True), ("reading.ttf", False)):
        face = FontFace.from_path(FONTS / name)
        fonts, rect = FontCollection([face]), (10, 10, 100, 40)
        options = {**PLAIN, "family": face.family, "em": 30.0}
        plain = drawn(fonts, ALEF, rect, flags=0, **options)
        image = drawn(fonts, f"{ALEF}*", rect, flags=Flag.NO_FONT_FALLBACK | Flag.DIRECTION_RIGHT_TO_LEFT, **options)
        right = drawn(fonts, ALEF, rect, flags=Flag.DIRECTION_RIGHT_TO_LEFT, **options)
        assert (spans(image) == spans(right)) == hidden
        # Without a font to fall back on, the rest is glyph 0.
        fallen = drawn(fonts, f"{ALEF}*", rect, flags=Flag.DIRECTION_RIGHT_TO_LEFT, **options)
        assert spans(fallen) == spans(image) and spans(plain)


# Marks. The font has a from 0.04 to 0.48 in 0.54, A from 0.02 to 0.56 in 0.62, and an acute of 0.12 that is 0.06
# left of its anchor and 0.06 right of it. Both letters have theirs above, at 0.26 and at 0.3.


def marked(text, *, font="marks.ttf", em=50.0, rect=(10, 10, 0, 0), **options):
    face = FontFace.from_path(FONTS / font)
    fonts, options = FontCollection([face]), {**PLAIN, "flags": Flag.NO_CLIP, **options}
    return drawn(fonts, text, rect, em, family=face.family, **options)


def test_marks_by_anchors():
    image = marked("A\u0301a")
    assert spans(image.crop((0, 50 - 28, 128, 60))) == [(11, 38), (43, 65)]
    # The top of the A is at 0.6, where the mark begins at 0.64, and that of the one above at 0.92.
    assert spans(image.crop((0, 0, 128, 21))) == [(22, 28)]
    higher = marked("A\u0301\u0300a")
    assert ink(higher)[1] < ink(image)[1]
    # One character of the font has another width, and the mark is not drawn.
    assert spans(marked("a\u0301a")) == spans(marked("\u00e1a")) != spans(marked("aa"))


def test_marks_without_layout():
    """The acute has 0.24 of the line and its ink from 0.1 to 0.22, but belongs to the letter for line ends."""
    assert spans(marked("A\u0301A\n", font="plain-marks.ttf")) == [(11, 38), (46, 52), (54, 81)]
    face = FontFace.from_path(FONTS / "plain-marks.ttf")
    fonts = FontCollection([face])
    image = drawn(fonts, "AA\u0301", (10, 10, 70, 110), 50.0, family=face.family, **PLAIN)
    assert spans(image.crop((0, 0, 128, 60))) == [(11, 38)]


def test_formatting_characters():
    """They have boxes in the font, which show only if the format asks for them."""
    plain = marked("AA a\n")
    for character in "\u200b\u200c\u200d\u200e\ufeff":
        assert ImageChops.difference(plain, marked(f"A{character}A a\n")).getbbox() is None
    assert spans(marked("A\u200eA a\n", flags=Flag.DISPLAY_FORMAT_CONTROL)) != spans(plain)
    # A non-joiner stands between the letters of a ligature, and a mark to the right makes the bracket Hebrew's.
    assert spans(marked("fi\n")) != spans(marked("f\u200ci\n"))
    assert spans(marked("\u05d0(\u200f")) != spans(marked("\u05d0("))


def test_control_characters():
    """In a block U+2029 ends no line, and a soft hyphen shows only where one ends after it."""
    controls = lambda text, width=100: marked(text, font="controls.ttf", em=20.0, rect=(10, 10, width, 0))  # noqa: E731
    line = lambda image: ink(image.crop((0, 0, 128, 30)))  # noqa: E731
    # A is 12.4 pixels wide, B 10.8 and the separator of paragraphs 11.
    assert line(controls("AB\u2029BA\nA"))[2] > 10 + 12.4 + 10.8 + 11 + 10.8
    assert controls("AAA\u00adBBB\nA") == controls("AAABBB\nA")
    # After 37.2 pixels of A the hyphen has ink from 0.8 to 6.4.
    assert line(controls("AAA\u00adBBB", 50))[2] == 53


def test_marks_on_dashes_and_joiners():
    """The mark is all that is added to the text. GDI+ draws nothing of it."""
    image = lambda text: marked(f"{text}B\nA", font="controls.ttf", em=20.0, rect=(10, 10, 100, 60))  # noqa: E731
    for text, mark, box in (("A\u2013", "\u0301", (25, 12, 27, 16)), ("A\u00a0", "\u0323", (26, 29, 27, 31))):
        assert ImageChops.difference(image(text), image(text + mark)).getbbox() == box


def test_points_without_a_letter():
    """A dotted circle is 0.6 em wide, with a box from 0.1 to 0.5."""
    assert spans(marked("\u05b8")) == [(15, 35)]
    # The point is 0.12 wide, around 0.12 in the circle.
    assert spans(marked("\u05d0\u05c1")) == [(13, 35), (38, 66)]


def test_arabic_from_left_to_right():
    """GDI+ does not know the letters from U+0750 on as Arabic ones, and the shaping library turns their forms around."""
    face = FontFace.from_path(FONTS / "arabic.ttf")
    glyphs = lambda text: [face.cmap[0x628 if character == "\u0750" else ord(character)] for character in text]  # noqa: E731
    with TTFont(FONTS / "arabic.ttf") as font:
        names = font.getGlyphOrder()
    run = Shaping().shape(face, "\u0750\u0750\u0750", ARABIC, glyphs)
    assert [names[index] for index in run.glyphs] == ["beh.fina", "beh.medi", "beh.init"]
    assert run.clusters == [0, 1, 2]
    run = Shaping().shape(face, "\u0750\u0627\u0644", ARABIC, glyphs)
    assert [names[index] for index in run.glyphs] == ["beh", "lamalef"] and run.clusters == [0, 1, 1]


def test_arabic_from_left_to_right_after_marks_and_with_positions():
    """A mark before these letters stands on a dotted circle of its own; without marks they are positioned turned."""
    face = FontFace.from_path(FONTS / "turned-arabic.ttf")
    with TTFont(FONTS / "turned-arabic.ttf") as font:
        names = font.getGlyphOrder()
    run = Shaping().shape(face, "\u064e\u0750\u0751", ARABIC, characters_of(face))
    assert [names[index] for index in run.glyphs] == ["fatha", "circle", "beh.fina", "noon.init"]
    assert run.clusters == [0, 2, 3]
    run = Shaping().shape(face, "\u0750\u0751\u0750\u0751", ARABIC, characters_of(face))
    assert [names[index] for index in run.glyphs] == ["beh.fina", "noon.medi", "beh.medi", "noon.init"]
    # The kerning between beh and noon goes to beh in the turned text.
    assert run.positioned(0, 4, [100] * 4, 1000)[0] == [100, 100, -50, 100]
    # The letter of the last cluster comes after its mark, where GDI+ does not look for it.
    run = Shaping().shape(face, "\u0750\u0751\u064e", ARABIC, characters_of(face))
    assert [names[index] for index in run.glyphs] == ["beh.fina", "fatha", "noon.init"]
    assert [names[index] for index in taken(run).glyphs] == ["beh.fina", "fatha"]


def test_arabic_forms():
    """The letters join as in GDI's text."""
    face = FontFace.from_path(FONTS / "arabic.ttf")
    text = "\u0628\u0628\u0644\u0627\u0661"
    shaped = Shaping().shape(face, text, ARABIC, characters_of(face), backward=True)
    with TTFont(FONTS / "arabic.ttf") as font:
        names = font.getGlyphOrder()
    assert [names[index] for index in shaped.glyphs] == ["beh.init", "beh.medi", "lamalef.fina", "one"]
    assert shaped.clusters == [0, 1, 2, 2, 3]


def test_reading_direction_turns_alignment(hebrew):
    shown = lambda alignment, options: hebrew_spans(hebrew, "A", alignment=alignment, **options)  # noqa: E731
    for before, after in ((NEAR, FAR), (CENTER, CENTER), (FAR, NEAR)):
        assert shown(before, LEFTWARD) == shown(after, RIGHTWARD)


def test_combining_marks_by_class(kerned):
    """A character that the font has as a mark has no width, whatever it is."""
    data = BytesIO()
    with TTFont(FONTS / "kerning.ttf") as font:
        table = font["GDEF"] = newTable("GDEF")
        table.table = definitions = otTables.GDEF()
        definitions.Version = 0x10000
        definitions.AttachList = definitions.LigCaretList = definitions.MarkAttachClassDef = None
        definitions.GlyphClassDef = otTables.GlyphClassDef()
        definitions.GlyphClassDef.classDefs = {"o": 3}
        font.save(data)
    fonts = FontCollection([FontFace(data.getvalue())])
    # The line is 1.16 em long: o begins at 0.62 as i does, and has ink from 0.05 to 0.45, and i from 0.06 to 0.18.
    shown = lambda text: spans(drawn(fonts, text + "\n", (2, 2, 0, 0), 50.0, family=kerned.family, **PLAIN))  # noqa: E731
    assert shown("Aoi") == [(3, 30), (35, 56)] and shown("Ai") == [(3, 30), (36, 42)]


# Extreme values


EXTREMES = (0.0, 1e-40, 1e-7, 0.3, -2.5, 4e3, -7e4, 3e9, 1e20, 3e38, math.inf, -math.inf, math.nan)


@pytest.mark.parametrize("hint", [FITTED, UNFITTED, TextRenderingHint.SYSTEM_DEFAULT])
def test_extreme_values_stay_within_the_picture(fonts, hint):
    for at, value in enumerate(EXTREMES):
        other = EXTREMES[at - 4]
        for text, flags in ("AB BA", 0), ("AB\tB A\nA&B", Flag.NO_FONT_FALLBACK), ("A A", Flag.DIRECTION_VERTICAL):
            records = [fixed.SetWorldTransform((value, 0.0, 0.0, other, 5.0, 5.0))]
            for rect, em, more in (
                ((5, 5, value, other), 9.0, {}),
                ((value, other, 60, 60), 9.0, {}),
                ((5, 5, 60, 60), value, {}),
                ((5, 5, 60, 60), 9.0, {"records": records}),
                ((5, 5, 60, 60), 9.0, {"leading_margin": value, "tracking": other, "trimming": 3}),
                ((5, 5, 60, 60), 9.0, {"tab_stops": (value, other), "first_tab_offset": other, "hotkey_prefix": 1}),
            ):
                more.setdefault("flags", flags)
                # GDI+ ignores a format without a valid tracking, and then looks for other fonts.
                _, reasons = playing(fonts, text, rect, em, hint=hint, size=64, **more)
                assert reasons == []


def test_long_text_is_laid_out_once(fonts):
    text = "AB B" * 6000
    assert ink(drawn(fonts, text, (0, 0, 1, 0), 1.0, size=16, flags=Flag.NO_CLIP))


# Brushes


@pytest.mark.parametrize("hint", [FITTED, TextRenderingHint.ANTIALIAS, TextRenderingHint.CLEAR_TYPE_GRID_FIT])
@pytest.mark.parametrize("rect", [(10, 10, 0, 0), (10, 10, 60, 50)])
def test_patterns_have_the_glyphs_and_lines_of_a_solid_colour(fonts, hint, rect):
    """Both for one line and for a block, which the rectangle clips."""
    options = {"hint": hint, "style": FontStyle.STRIKEOUT, "tracking": 1.5}  # Edges that meet blend twice.
    solid = drawn(fonts, "AB BA", rect, **options)
    black = drawn(fonts, "AB BA", rect, brush=HatchBrush(0, 0xFF000000, 0xFF000000), **options)
    assert max(high for _, high in ImageChops.difference(solid, black).getextrema()) <= 1  # Coverage rounds twice.
    assert ink(black) == ink(solid)


def test_lines_are_strokes_of_the_pattern(fonts):
    """Unlike glyphs they tell a path gradient their bounds, so that it need not go through a bitmap."""
    corners = Points.floats([(-900.5, -800.0), (1200.2, -790.0), (1100.0, 1200.5), (-700.0, 900.0)])
    gradient = PathGradientBrush(WrapMode.TILE, 0xFF00FF00, (60.3, 40.6), (0xFFFF0000,), corners)
    options = {"em": 80.0, "brush": gradient, **PLAIN}
    both = drawn(fonts, "A", (4, 4, 0, 0), style=FontStyle.UNDERLINE, **options)
    glyph = drawn(fonts, "A", (4, 4, 0, 0), **options)
    whole = [FillRects(2, ((0, 0, 128, 128),))]
    filled = drawn(fonts, " ", (4, 4, 0, 0), records=whole, **options)
    left, top, right, bottom = ink(glyph)
    under = (ink(both)[0], bottom, *ink(both)[2:])
    assert under[0] < left and under[3] > bottom
    assert both.crop(under).tobytes() == filled.crop(under).tobytes()
    stem = left, top, left + 9, top + 30
    assert both.crop(stem).tobytes() == glyph.crop(stem).tobytes() != filled.crop(stem).tobytes()


def test_universal_engine():
    """Pre-base vowel signs move before their letter and a dotted circle, split vowel signs come apart, and marks
    without a letter stand on a circle."""
    face = FontFace.from_path(FONTS / "universal.ttf")
    with TTFont(FONTS / "universal.ttf") as font:
        names = font.getGlyphOrder()
    cmap = lambda text: [face.cmap.get(ord(character), 0) for character in text]  # noqa: E731
    shaped = lambda text, script: Shaping().shape(face, text, script, cmap)  # noqa: E731
    run = shaped("කොකා", 19)
    assert [names[glyph] for glyph in run.glyphs] == ["kombuva_sika", "aela.psts", "sika", "aela.psts"]
    assert run.clusters == [0, 0, 2, 2]
    run = shaped("ෙA", 19)
    assert [names[glyph] for glyph in run.glyphs][:2] == ["kombuva", "circle"]
    run = shaped("ᠠᠡᠠ", 31)
    assert [names[glyph] for glyph in run.glyphs] == ["mona.init", "mone.medi", "mona.fina"]


def test_a_conjunct_is_one_cluster():
    """A ligature with the letter after a joiner takes that letter into the cluster before it, as in HarfBuzz."""
    face = FontFace.from_path(FONTS / "conjuncts.ttf")
    order = face_order(face)
    run = Shaping().shape(face, "\u0d9a\u0dca\u200d\u0dbb\u0d9a", SINHALA, characters_of(face))
    assert [order[index] for index in run.glyphs] == ["ka", "rakar", "ka"]
    assert run.clusters == [0, 0, 0, 0, 2]


@pytest.mark.parametrize(
    ("font", "script", "text", "names", "clusters"),
    [
        # Letters that a joiner joins are one letter for the vowel sign that goes before it, unless the font leaves
        # their lakuna alone.
        ("clusters", SINHALA, "\u0d9a\u0dca\u200d\u0dbb\u0dd9", "e ka rakar", [0, 0, 0, 0, 0]),
        ("clusters", SINHALA, "\u0d9a\u0dca\u200d\u0db4\u0dd9", "ka lakuna space e pa", [0, 0, 0, 0, 0]),
        ("clusters", SINHALA, "\u0d9a\u0dca\u0dbb\u0dd9", "ka lakuna e ra", [0, 0, 0, 0]),
        ("clusters", SINHALA, "\u0d9a\u0dca\u200c\u0dbb\u0dd9", "ka lakuna space e ra", [0, 0, 0, 3, 3]),
        # A repaya goes after its letter only if the feature for it has made it.
        ("clusters", SINHALA, "\u0db4\u0dbb\u0dca\u200d\u0d9a\u0dd9", "pa e ka repaya", [0, 1, 1, 1, 1, 1]),
        ("whole-clusters", SINHALA, "\u0db4\u0dbb\u0dca\u200d\u0d9a\u0dd9", "pa e repaya ka", [0, 1, 1, 1, 1, 1]),
        ("whole-clusters", SINHALA, "\u0dbb\u0dca\u200d\u0dcf", "repaya circle aa", [0, 0, 0, 1]),
        # Early features join within a cluster, late ones across clusters, too.
        ("clusters", SINHALA, "\u0d9c\u0da2", "sinh.x sinh.y", [0, 1]),
        ("clusters", SINHALA, "\u0da2\u0d9c", "sinh.yx", [0, 0]),
        ("whole-clusters", SINHALA, "\u0d9d\u0dcf", "sign_after", [0, 0]),
        ("clusters", MYANMAR, "\u1002\u1003", "mym2.x mym2.y", [0, 1]),
        ("clusters", MYANMAR, "\u1003\u1002", "mym2.yx", [0, 0]),
        ("clusters", TIBETAN, "\u0f42\u0f44", "tibt.x tibt.y", [0, 1]),
        ("clusters", TIBETAN, "\u0f44\u0f42", "tibt.yx", [0, 0]),
        ("whole-clusters", TIBETAN, "\u0f42\u0f84\u0f44", "tibt.x halanta tibt.y", [0, 0, 2]),
        # Kinzi and the letter below another end with their cluster. Kinzi needs a letter before a vowel sign.
        ("khmer-myanmar", MYANMAR, "\u1004\u103a\u1039\u1000\u1000", "mka kinzi mka", [0, 0, 0, 0, 2]),
        ("whole-clusters", MYANMAR, "\u1004\u103a\u1039\u102c", "circle nga asat virama mym2.aa", [0, 0, 0, 0]),
        # Medials have an order, and each is there once.
        ("whole-clusters", MYANMAR, "\u1005\u103b\u103d\u103e", "mym2.0 medya medwa medha", [0, 0, 0, 0]),
        ("whole-clusters", MYANMAR, "\u1005\u103d\u103b", "mym2.0 medwa circle medya", [0, 0, 2]),
        ("whole-clusters", MYANMAR, "\u1005\u103b\u103b", "mym2.0 medya circle medya", [0, 0, 2]),
        ("whole-clusters", MYANMAR, "\u1005\u102c\u103d", "mym2.0 mym2.aa circle medwa", [0, 0, 2]),
        # Ha may follow aa but not asat, except that of a kinzi.
        ("whole-clusters", MYANMAR, "\u1005\u102c\u103e", "mym2.0 mym2.aa medha", [0, 0, 0]),
        ("whole-clusters", MYANMAR, "\u1005\u103a\u103e", "mym2.0 asat circle medha", [0, 0, 2]),
        ("whole-clusters", MYANMAR, "\u1005\u103a\u103d", "mym2.0 asat medwa", [0, 0, 0]),
        ("whole-clusters", MYANMAR, "\u1004\u103a\u1039\u1005\u103e", "mym2.0 nga asat virama medha", [0, 0, 0, 0, 0]),
        # Khmer's features all apply across clusters, but cfar only after a coeng and ro, and rlig does not at all.
        ("khmer-with-gdef", KHMER, "\u1783\u17d2\u1784\u17c1", "khmr.e khmr.0 coeng khmr.1", [0, 0, 0, 0]),
        ("khmer-with-gdef", KHMER, "\u1781\u1782", "khmr.xy", [0, 0]),
        ("khmer-with-gdef", KHMER, "\u1782\u1781", "khmr.yx", [0, 0]),
        ("khmer-with-gdef", KHMER, "\u1787\u17b6", "sign_after", [0, 0]),
        ("khmer-with-gdef", KHMER, "\u178b\u17b6", "khmr.8 khmr.aa", [0, 0]),
        (
            "khmer-with-gdef",
            KHMER,
            "\u1783\u17d2\u179a\u17d2\u178b\u17b6",
            "coeng space khmr.0 coeng sign_after",
            [0, 0, 0, 0, 0, 0],
        ),
        ("khmer-with-gdef", KHMER, "\u1791\u17b6", "khmr.14 khmr.aa", [0, 0]),
        # Khmer is not shaped in a font that lacks a GDEF table.
        ("khmer-without-gdef", KHMER, "\u1783\u17d2\u1784\u17c1", "khmr.0 coeng khmr.1 khmr.e", [0, 0, 2, 2]),
        ("khmer-myanmar", KHMER, "\u1780\u17d2\u1780\u17c1", "ke_kka kka.sub", [0, 0, 0, 0]),
    ],
)
def test_features_and_signs_in_clusters(font, script, text, names, clusters):
    face = FontFace.from_path(FONTS / f"{font}.ttf")
    order = face_order(face)
    run = Shaping().shape(face, text, script, characters_of(face))
    assert " ".join(order[glyph] for glyph in run.glyphs) == names
    assert run.clusters == clusters


@pytest.mark.parametrize("script", INDIC)
def test_the_scripts_of_india_need_a_table_beside_gsub(load_script, script):
    """In a font with substitutions alone each character keeps its glyph and place, and joiners are blank."""
    face, signs = FontFace.from_path(FONTS / "indic-signs.ttf"), load_script("indic_font.py")
    characters, shape = characters_of(face), Shaping().shape
    tag = INDIC[script][0]
    before = chr(signs["SIGNS"][tag][1])
    texts = signs["sign_texts"]("k kvk rvk kvr kvrva", tag).split()
    for text in (*texts, before, texts[0] + before):
        assert shape(face, text, script, characters).glyphs == characters(text)
    joined = signs["sign_texts"]("kvJk", tag)
    assert shape(face, joined, script, characters).glyphs == characters(joined.replace("\u200d", " "))


def forms_face(load_script, tag, features):
    """A font with a few letters of a script of India and forms of a letter with the virama before it."""
    fonts = load_script("indic_font.py")
    block, before, _ = fonts["SIGNS"][tag]
    box = (40, 0, 400, 400)
    glyphs = {
        ".notdef": (None, 500, box),
        "space": (0x20, 300, None),
        "circle": (0x25CC, 500, box),
        "zwj": (0x200D, 160, box),
        "ka": (block + 0x15, 500, box),
        "ya": (block + 0x2F, 500, box),
        "ra": (block + 0x30, 500, box),
        "before": (before, 300, box),
        "virama": (block + 0x4D, 200, box),
        **{feature: (None, 300, box) for feature in ("pref", "blwf", "pstf")},
    }
    letters = {"pref": "ra", "blwf": "ra", "pstf": "ya"}
    rules = f"languagesystem DFLT dflt; languagesystem {tag} dflt;"
    for name in features.split():
        rules += f"feature {name} {{ script {tag}; sub virama {letters[name]} by {name}; }} {name};"
    marks = "[before virama pref blwf pstf]"
    rules += f"table GDEF {{ GlyphClassDef [ka ya ra circle], , {marks}, ; }} GDEF;"
    rules += "feature kern { pos space space -100; } kern;"
    return FontFace(fonts["font_bytes"]("Forms", glyphs, rules, unicode=1, pages=1))


@pytest.mark.parametrize(
    ("tag", "features", "text", "names"),
    [
        # Telugu and Kannada have a form before the base in any font that has it, also instead of one below.
        ("tel2", "pref", "kvr", "pref ka"),
        ("knd2", "pref", "kvr", "pref ka"),
        ("tel2", "pref blwf", "kvr", "pref ka"),
        ("tel2", "blwf", "kvr", "ka blwf"),
        # Elsewhere it takes a form below, which then goes before the base.
        ("dev2", "pref", "kvr", "ka virama ra"),
        ("dev2", "pref pstf", "kvr", "ka virama ra"),
        ("dev2", "pref blwf", "kvr", "blwf ka"),
        ("dev2", "blwf", "kvr", "ka blwf"),
        ("tml2", "pref blwf", "kvr", "ka virama ra"),
        # In Malayalam it takes any form below or after. A font without those has the virama after the letters.
        ("mlm2", "pref", "kvr", "ka ra virama"),
        ("mlm2", "pref", "kvyi", "before ka ya virama"),
        ("mlm2", "pref blwf", "kvr", "pref ka"),
        ("mlm2", "pref pstf", "kvr", "pref ka"),
        ("mlm2", "pref pstf", "kvyi", "before ka pstf"),
        ("mlm2", "blwf", "kvyi", "ka virama before ya"),
        # A joiner alone makes no form.
        ("mlm2", "pref pstf", "kJr", "ka space ra"),
    ],
)
def test_forms_before_the_base(load_script, tag, features, text, names):
    """Whether a ra goes before the base depends on the script and on the other forms that the font has."""
    face = forms_face(load_script, tag, features)
    order = face_order(face)
    text = load_script("indic_font.py")["sign_texts"](text, tag)
    run = Shaping().shape(face, text, SCRIPT_OF[tag], characters_of(face))
    assert " ".join(order[glyph] for glyph in run.glyphs) == names


@pytest.mark.parametrize("tag", SCRIPT_OF)
def test_signs_letters_and_joiners_of_india(load_script, tag):
    """Vowel signs and forms that are marks keep their widths. Oriya's wa is a consonant, an avagraha a letter that takes
    no sign, and a joiner after a letter is blank."""
    face, script = FontFace.from_path(FONTS / "indic-widths.ttf"), load_script("indic_font.py")
    order = [name.partition(".")[2] or name for name in face_order(face)]
    with TTFont(FONTS / "indic-widths.ttf") as font:
        widths = [font["hmtx"][name][0] for name in font.getGlyphOrder()]

    def shaped(text):
        run = Shaping().shape(face, script["sign_texts"](text, tag), SCRIPT_OF[tag], characters_of(face))
        count, wanted = len(run.glyphs), [widths[glyph] for glyph in run.glyphs]
        assert run.positioned(0, count, wanted, 1000) == (
            [0 if at in run.narrow else width for at, width in enumerate(wanted)],
            [(0, 0)] * count,
        )
        return " ".join(order[glyph] for glyph in run.glyphs)

    assert shaped("kak") == "ka aa ka"
    south = tag in ("tel2", "knd2")
    assert shaped("kik") == ("ka before ka" if south else "before ka ka")
    orders = {"mlm2": "below ka aa ka", "tml2": "ka virama ra aa ka"}
    assert shaped("kvrak") == orders.get(tag, "ka aa below ka" if south else "ka below aa ka")
    assert shaped("kJk") == shaped("kjk") == "ka space ka"
    assert shaped("kja") == "ka space aa"
    if tag in script["AVAGRAHAS"]:
        assert shaped("kgk") == "ka avagraha ka"
        assert shaped("kgak") == "ka avagraha dottedcircle aa ka"
    if tag == "ory2":
        assert shaped("wak") == "0B71 aa ka"


@pytest.mark.parametrize("missing", ["GDEF", "GPOS"])
def test_khmer_needs_tables(missing):
    """Khmer is shaped only in a font with both tables, whatever scripts they are for. Myanmar needs neither."""
    data = BytesIO()
    with TTFont(FONTS / "khmer-with-gdef.ttf") as font:
        del font[missing]
        font.save(data)
    face = FontFace(data.getvalue())
    order = face_order(face)
    shaped = lambda text, script: [order[at] for at in Shaping().shape(face, text, script, characters_of(face)).glyphs]  # noqa: E731
    assert shaped("\u1783\u17c1", KHMER) == ["khmr.0", "khmr.e"]
    assert shaped("\u1005\u1031", MYANMAR) == ["mym2.e", "mym2.0"]


@pytest.mark.parametrize(
    "font,script,text,shown",
    [
        ("khmer-with-gdef", KHMER, "\u1783\u1798", ["khmr.0", "space"]),
        ("whole-clusters", MYANMAR, "\u1005\u1036", ["mym2.0", "space"]),
        # An unshaped script has the box, and so does Sinhala.
        ("whole-clusters", KHMER, "\u1783\u1798", ["khmr.0", ".notdef"]),
        ("whole-clusters", SINHALA, "\u0d9a\u0dc6", ["ka", ".notdef"]),
    ],
)
def test_khmer_and_myanmar_leave_out_what_the_font_lacks(font, script, text, shown):
    face = FontFace.from_path(FONTS / f"{font}.ttf")
    order = face_order(face)
    run = Shaping().shape(face, text, script, characters_of(face))
    assert [order[glyph] for glyph in run.glyphs] == shown


def test_characters_beyond_the_basic_plane():
    """Each is two code units of one cluster with one glyph, as a ligature or a mark would be, and glyph 0 where
    the font lacks it. A surrogate without its other half is a character of its own."""
    face = FontFace.from_path(FONTS / "astral.ttf")
    with TTFont(FONTS / "astral.ttf") as font:
        names = font.getGlyphOrder()
    shaped = lambda text: Shaping().shape(face, code_units(text), SURROGATE, characters_of(face))  # noqa: E731
    run = shaped("\U00010330\U00010331\U00020000\U0001d167")
    assert [names[glyph] for glyph in run.glyphs] == ["ahsa_bairkan", "ideograph", "tremolo"]
    assert run.clusters == [0, 0, 0, 0, 1, 1, 1, 1]
    run = shaped("\U0001f601\udc00\ud800")
    assert [names[glyph] for glyph in run.glyphs] == [".notdef"] * 3
    assert run.clusters == [0, 0, 1, 2]


def test_khmer_and_myanmar():
    """Vowel signs and medials move before the letter, kinzi after it, and a second Khmer vowel sign stands on a
    dotted circle."""
    face = FontFace.from_path(FONTS / "khmer-myanmar.ttf")
    with TTFont(FONTS / "khmer-myanmar.ttf") as font:
        names = font.getGlyphOrder()
    cmap = lambda text: [face.cmap.get(ord(character), 0) for character in text]  # noqa: E731
    shaped = lambda text, script: [names[glyph] for glyph in Shaping().shape(face, text, script, cmap).glyphs]  # noqa: E731
    assert shaped("ក្រា", 30) == ["kro.pre", "kka", "kaa"]
    assert shaped("កោ", 30) == ["ke_kka", "koo"]
    assert shaped("កិុ", 30) == ["kka", "ki", "circle", "ku"]
    assert shaped("ကြ", 23) == ["medra_mka"]
    assert shaped("င်္ကိ", 23) == ["mka", "kinzi", "mi"]


def test_bengali_tamil_and_malayalam():
    """Vowel signs before the consonant and of two parts, forms after the base and the reph before them, and
    Malayalam's virama after a ra."""
    face = FontFace.from_path(FONTS / "indic.ttf")
    with TTFont(FONTS / "indic.ttf") as font:
        names = font.getGlyphOrder()
    cmap = lambda text: [face.cmap.get(ord(character), 0) for character in text]  # noqa: E731
    shaped = lambda text, script: [names[glyph] for glyph in Shaping().shape(face, text, script, cmap).glyphs]  # noqa: E731
    assert shaped("কো", 11) == ["be", "bka", "baa"]
    assert shaped("র্ক্যি", 11) == ["bi", "bka", "breph", "bya.post"]
    assert shaped("க்ஷெ", 15) == ["te", "tk_ssa"]
    assert shaped("ക്രെ", 18) == ["me", "mka", "mra", "mvirama"]
    assert shaped("ന്‍", 18)[0] == "mna.chillu"


@pytest.mark.parametrize(
    ("rules", "names"),
    [
        # The font merges the joiner after the basic forms, and the next letter's entry takes its place in memory.
        ("feature psts { script dev2; sub ka.half zwj by ka.half; } psts;", ["ka.half", "ka", "ta"]),
        # Or among the basic forms, before another rule of the font adds a glyph.
        (
            """feature cjct {
                script dev2;
                lookup merge { sub ka.half zwj by ka.half; } merge;
                lookup add { sub ka.half by ka.half ga; } add;
            } cjct;""",
            ["ka.half", "ga", "ka", "ta"],
        ),
    ],
)
def test_no_letter_is_taken_for_a_joiner_that_the_font_merged(monkeypatch, load_script, rules, names):
    spare = []

    class Recycled(Entry):
        """An entry that always begins where the last one was deleted, as memory may be used again at any time."""

        def __new__(cls, *_, **__):
            return spare.pop() if spare else super().__new__(cls)

        def __del__(self):
            spare.append(self)

    for module in (indic, substitution):
        monkeypatch.setattr(module, "Entry", Recycled)
    fonts = load_script("indic_font.py")
    data = fonts["font_bytes"]("Joiners", fonts["GLYPHS"] | fonts["FORMS"], fonts["FEATURES"] + rules, **fonts["BITS"])
    face = FontFace(data)
    run = Shaping().shape(face, "\u0915\u094d\u200d\u0915\u0924", DEVANAGARI, characters_of(face))
    assert [face_order(face)[glyph] for glyph in run.glyphs] == names


def test_gurmukhi_gujarati_oriya_telugu_and_kannada():
    """A reph only where the font has one for ra and virama, and Kannada's forms below the base after the vowel
    signs, before the reph."""
    face = FontFace.from_path(FONTS / "indic-more.ttf")
    with TTFont(FONTS / "indic-more.ttf") as font:
        names = font.getGlyphOrder()
    cmap = lambda text: [face.cmap.get(ord(character), 0) for character in text]  # noqa: E731
    shaped = lambda text, script: [names[glyph] for glyph in Shaping().shape(face, text, script, cmap).glyphs]  # noqa: E731
    assert shaped("ਕਿ", 12) == ["gi", "gka"]
    assert shaped("କୌ", 14) == ["oe", "oka", "oau.length"]
    assert shaped("ర్క", 16) == ["tra", "tka.below"]
    assert shaped("ರ್ಕ್ಕೊ", 17) == ["nka", "ne", "nuu", "nka.below", "nreph"]


def test_thaana():
    """A vowel sign without a letter stands on a dotted circle, and the engine for Hebrew hides glyph 0 where the
    font has none for the formatting characters."""
    face = FontFace.from_path(FONTS / "thaana.ttf")
    with TTFont(FONTS / "thaana.ttf") as font:
        names = font.getGlyphOrder()
    cmap = lambda text: [face.cmap.get(ord(character), 0) for character in text]  # noqa: E731
    run = Shaping().shape(face, "ަރހް 1", 9, cmap)
    assert [names[glyph] for glyph in run.glyphs] == ["circle", "abafili", "raa", "haa_sukun", "space", "space"]
    assert 5 in run.narrow
