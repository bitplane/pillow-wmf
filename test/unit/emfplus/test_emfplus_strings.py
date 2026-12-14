"""Text that GDI+ lays out: places of lines and glyphs, and what makes it an omission.

In the test font the A is 0.6 em wide with its ink from 0.05 to 0.55, B is 0.45
and a space 0.3. At 20 pixels per em the A is a box of 10 by 14 pixels.
"""

import math

import pytest
from PIL import Image, ImageChops

from pillow_wmf import FontCollection, FontFace
from pillow_wmf.emfplus import Graphics, Writer, fixed, play
from pillow_wmf.emfplus.constants import FontStyle, HotkeyPrefix, StringAlignment, StringTrimming, TextRenderingHint
from pillow_wmf.emfplus.constants import StringFormatFlag as Flag
from pillow_wmf.emfplus.drawing import DrawString
from pillow_wmf.emfplus.glyphs import CompatibleMeasures
from pillow_wmf.emfplus.objects import Font, StringFormat
from pillow_wmf.emfplus.shaped_glyphs import Features
from pillow_wmf.emfplus.validation import NO_OBJECT
from pillow_wmf.mapping import ReferenceDevice

FAMILY = "Pillow WMF Test"
FITTED, UNFITTED = TextRenderingHint.SINGLE_BIT_PER_PIXEL_GRID_FIT, TextRenderingHint.SINGLE_BIT_PER_PIXEL
NEAR, CENTER, FAR = StringAlignment.NEAR, StringAlignment.CENTER, StringAlignment.FAR
PLAIN = {"leading_margin": 0.0, "trailing_margin": 0.0, "tracking": 1.0}


@pytest.fixture
def fonts(face):
    return FontCollection([face])


def playing(fonts, text, rect, em=20.0, *, records=(), hint=UNFITTED, style=0, size=128, family=FAMILY, **format):
    """The picture of one string, and the reasons for what is missing."""
    writer = Writer()
    writer.add(fixed.SetTextRenderingHint(hint=hint))
    font = writer.define(0, Font(em, 0, style, family))
    index = writer.define(1, StringFormat(**format)) if format else NO_OBJECT
    writer.add(*records, DrawString(0xFF000000, index, rect, text, font=font, color_brush=True))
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
    # The size of text at a slant is not rounded, and only whole rows of samples count.
    slanted = CompatibleMeasures.create(face, 12.0, (1.0, 0.0, 0.5, 1.0), embolden=False)
    start, end = (value / 65536 for value in slanted.ink(face.cmap[ord("A")]))
    assert start == pytest.approx(0.05, abs=0.06) and end == pytest.approx(0.55, abs=0.06)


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


# What is missing


@pytest.mark.parametrize(
    ("text", "format", "reason"),
    [
        ("א", {}, "these characters are not yet supported in several lines of text"),
        ("A–B\nA", {}, "these characters are not yet supported in several lines of text"),
        ("xyz", {}, "font fallback is not yet supported"),
        ("A", {"flags": Flag.DIRECTION_RIGHT_TO_LEFT}, "right-to-left text is not yet supported"),
        (
            "一",
            {"flags": Flag.DIRECTION_VERTICAL},
            "upright characters in vertical text are not yet supported",
        ),
        ("A AAAAAA A", {"flags": Flag.NO_WRAP, "trimming": 5}, "the ellipsis for paths is not yet supported"),
        (
            "1",
            {"digit_substitution": 2, "digit_language": 0x401, "flags": Flag.NO_FONT_FALLBACK, "ranges": ((0, 1),)},
            "the digits of other scripts are not yet supported",
        ),
    ],
)
def test_omissions(fonts, text, format, reason):
    image, reasons = playing(fonts, text, (10, 10, 50, 50), **format)
    assert ink(image) is None and reasons == [reason]


def test_fonts_of_east_asia(face):
    """Their characters have other classes, which only those of ASCII share."""
    eastern = FontFace(face.data)
    eastern.codepages |= 1 << 17
    options = {"flags": Flag.NO_FONT_FALLBACK}
    for text, reasons in (
        ("A\nB", []),
        ("\u00a7\nB", ["these characters are not yet supported in several lines of text"]),
    ):
        assert playing(FontCollection([eastern]), text, (0, 0, 0, 0), **options)[1] == reasons


def test_ligatures_and_kerning():
    """Nothing but a line of its own goes without them."""
    sans = FontFace.bundled_sans()
    fonts = FontCollection([sans])
    options = {"family": sans.family}
    assert drawn(fonts, "To office", (0, 0, 0, 0), **options)
    assert drawn(fonts, "Hamburg 12\nmin", (0, 0, 0, 0), **options)
    for text in "a\noffice", "a\nTo":
        assert playing(fonts, text, (0, 0, 0, 0), **options)[1] == ["ligatures and kerning are not yet supported"]
    features = Features(sans, 1)
    glyphs = lambda text: [sans.cmap[ord(character)] for character in text]  # noqa: E731
    assert features.change(glyphs("ffi")) and features.change(glyphs("AV")) and not features.change(glyphs("if HA"))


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
                assert reasons in ([], ["font fallback is not yet supported"])


def test_long_text_is_laid_out_once(fonts):
    text = "AB B" * 6000
    assert ink(drawn(fonts, text, (0, 0, 1, 0), 1.0, size=16, flags=Flag.NO_CLIP))
