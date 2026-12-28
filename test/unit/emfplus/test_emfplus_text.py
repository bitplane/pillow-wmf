"""Driver strings: which glyphs GDI+ draws, where, how large, and in which face."""

import math
from dataclasses import replace
from io import BytesIO
from pathlib import Path

import freetype as ft
import pytest
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
from PIL import Image

from pillow_wmf import FontCollection, FontFace, FontSubstitution, SystemFontCollection, play
from pillow_wmf.emfplus import Graphics, Points, Writer, aliased, fixed
from pillow_wmf.emfplus.areas import Area
from pillow_wmf.emfplus.brushes import HatchBrush, LinearGradientBrush, PathGradientBrush, TextureBrush
from pillow_wmf.emfplus.compositing import Compositing
from pillow_wmf.emfplus.constants import (
    CombineMode,
    CompositingQuality,
    DriverStringOption,
    FontStyle,
    TextRenderingHint,
    UnitType,
)
from pillow_wmf.emfplus.drawing import DrawDriverString, DrawString, FillRects
from pillow_wmf.emfplus.driver_strings import _glyphs, driver_string_layers
from pillow_wmf.emfplus.glyphs import (
    CompatibleMeasures,
    GlyphSource,
    Smoothing,
    compatible_advances,
    drawn_cells,
    enlarged,
    grayscale,
    raster_em,
    sideways,
    upright_cell,
)
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.inks import SolidInk
from pillow_wmf.emfplus.objects import Font
from pillow_wmf.emfplus.single import Matrix
from pillow_wmf.emfplus.system import SetTSGraphics
from pillow_wmf.emfplus.text_engine import TextEngine, TextMode, font_scale, resolve
from pillow_wmf.emfplus.text_layers import contrast_alpha, merged_glyphs
from pillow_wmf.emfplus.validation import NO_OBJECT
from pillow_wmf.face_metrics import ScaledWidths
from pillow_wmf.glyph import Glyph
from pillow_wmf.mapping import ReferenceDevice

FAMILY = "Pillow WMF Test"
FITTED, UNFITTED = TextRenderingHint.SINGLE_BIT_PER_PIXEL_GRID_FIT, TextRenderingHint.SINGLE_BIT_PER_PIXEL
CHARACTERS, VERTICAL, ADVANCE = (
    DriverStringOption.CMAP_LOOKUP,
    DriverStringOption.VERTICAL,
    DriverStringOption.REALIZED_ADVANCE,
)
BLACK, WHITE = (0, 0, 0), (255, 255, 255)
SPACE, A, B = 1, 2, 3
FONTS = Path(__file__).resolve().parents[2] / "fonts"


@pytest.fixture
def fonts(face):
    return FontCollection([face])


def sheet(*, hint=FITTED, dpi=(96, 96)):
    writer = Writer(dpi=dpi)
    writer.add(fixed.SetTextRenderingHint(hint=hint))
    return writer


def string(glyphs, at, font, *, options=CHARACTERS, color=0xFF000000, matrix=None, step=(0.0, 0.0)):
    codes = tuple(map(ord, glyphs)) if isinstance(glyphs, str) else tuple(glyphs)
    positions = Points.floats([(at[0] + i * step[0], at[1] + i * step[1]) for i in range(len(codes))])
    return DrawDriverString(color, options, codes, positions, matrix, font=font, color_brush=True)


def draw(writer, fonts, size=64):
    """The picture at 1:1, and the reasons for what is missing."""
    device = ReferenceDevice((1280, 1024), (320, 256))
    far = size - 1
    metafile = writer.metafile(bounds=(0, 0, far, far), frame=(0, 0, 25 * far, 25 * far), device=device)
    graphics = Graphics(size, size, fonts=fonts)
    omissions = play(metafile, graphics)
    return graphics.image, [omission.reason for omission in omissions]


def text(fonts, glyphs, at, em, *, hint=FITTED, unit=UnitType.WORLD, style=0, dpi=(96, 96), size=64, **options):
    writer = sheet(hint=hint, dpi=dpi)
    font = writer.define(0, Font(em, unit, style, FAMILY))
    writer.add(string(glyphs, at, font, **options))
    image, reasons = draw(writer, fonts, size)
    assert reasons == []
    return image


def ink(image):
    """The box of everything that is not white."""
    return Image.eval(image.convert("L"), lambda value: 255 * (value < 255)).getbbox()


def moved(image, dx, dy):
    result = Image.new("RGB", image.size, WHITE)
    result.paste(image, (dx, dy))
    return result


# Positions and glyphs


@pytest.mark.parametrize(("x", "left"), [(10, 11), (10.49, 11), (10.5, 12), (10.99, 12), (9.5, 11)])
def test_unsmoothed_glyphs_start_at_the_nearest_pixel(fonts, x, left):
    # The B of 20 pixels per em has its ink from -1 to 6, the A from 1 to 11.
    assert ink(text(fonts, "A", (x, 30), 20.0)) == (left, 16, left + 10, 30)


def test_every_glyph_has_its_own_position(fonts):
    writer = sheet()
    font = writer.define(0, Font(20.0, 0, 0, FAMILY))
    writer.add(string("A", (4, 30), font), string("B", (30, 33), font))
    apart, _ = draw(writer, fonts)
    assert text(fonts, "AB", (4, 30), 20.0, step=(26, 3)) == apart


def test_glyph_indices_and_characters(fonts):
    by_character = text(fonts, "AB", (4, 30), 20.0, step=(16, 0))
    assert text(fonts, (A, B), (4, 30), 20.0, options=0, step=(16, 0)) == by_character
    # 0xFFFF takes a position, but draws nothing.
    assert text(fonts, (A, 0xFFFF, B), (4, 30), 20.0, options=0, step=(8, 0)) == by_character
    # A missing character is glyph 0.
    assert text(fonts, "Ж", (4, 30), 20.0) == text(fonts, (0,), (4, 30), 20.0, options=0)
    # An index beyond the font draws nothing.
    assert ink(text(fonts, (900,), (4, 30), 20.0, options=0)) is None


def test_overlapping_glyphs_of_one_record_blend_once(fonts):
    once = text(fonts, "BB", (4, 30), 30.0, color=0x80FF0000, step=(3, 0))
    assert {color for _, color in once.getcolors()} == {WHITE, (255, 127, 127)}
    writer = sheet()
    font = writer.define(0, Font(30.0, 0, 0, FAMILY))
    writer.add(string("B", (4, 30), font, color=0x80FF0000), string("B", (7, 30), font, color=0x80FF0000))
    twice, _ = draw(writer, fonts)
    assert len(twice.getcolors()) == 3


# Sizes


def test_grid_fitting_rounds_the_em(fonts):
    assert text(fonts, "A", (4, 30), 20.6) == text(fonts, "A", (4, 30), 21.4) == text(fonts, "A", (4, 30), 21.0)
    assert text(fonts, "A", (4, 30), 20.6, hint=UNFITTED) != text(fonts, "A", (4, 30), 21.4, hint=UNFITTED)
    # Only an em with equal axes is rounded.
    wide = text(fonts, "A", (4, 30), 19.3, matrix=(1.5, 0, 0, 1, 0, 0))
    assert wide != text(fonts, "A", (4, 30), 19.0, matrix=(1.5, 0, 0, 1, 0, 0))


def test_raster_em():
    assert raster_em(10.5, (1.0, 0.0, 0.0, 1.0), whole=True) == ((11 << 16, 0, 0, 11 << 16), 11)
    assert raster_em(10.5, (1.0, 0.0, 0.0, 1.0), whole=False) == ((21 << 15, 0, 0, 21 << 15), 11)
    assert raster_em(10.4, (0.0, 1.0, -1.0, 0.0), whole=True) == ((0, -10 << 16, 10 << 16, 0), 10)
    (xx, _, _, yy), pixels = raster_em(10.5, (2.0, 0.0, 0.0, 1.0), whole=True)
    assert (xx, yy, pixels) == (21 << 16, 21 << 15, 0)


def test_fonts_have_at_least_two_pixels():
    unit = 1 / 1000
    assert enlarged((3 * unit, 0.0, 0.0, 3 * unit), 1000) == (3 * unit, 0.0, 0.0, 3 * unit)
    m11, _, _, m22 = enlarged((unit, 0.0, 0.0, -unit / 2), 1000)
    assert m22 * 1000 == pytest.approx(-2, rel=0.01) and m11 * 1000 == pytest.approx(4, rel=0.03)
    assert enlarged((unit, 0.0, 0.0, 0.0), 1000) is None


@pytest.mark.parametrize(
    ("unit", "size"),
    [
        (UnitType.WORLD, 20.0),
        (UnitType.DISPLAY, 20.0),
        (UnitType.PIXEL, 20.0),
        (UnitType.POINT, 12.0),
        (UnitType.INCH, 1 / 6),
        (UnitType.DOCUMENT, 50.0),
        (UnitType.MILLIMETER, 25.4 / 6),
    ],
)
def test_font_units_use_the_horizontal_resolution(fonts, unit, size):
    assert text(fonts, "A", (4, 30), size, unit=unit, dpi=(120, 48)) == text(fonts, "A", (4, 30), 20.0)


def test_font_scale_is_relative_to_the_page():
    assert font_scale(UnitType.POINT, 96.0) == pytest.approx(4 / 3)
    assert font_scale(UnitType.POINT, 96.0, page=96.0) == pytest.approx(1 / 72)
    assert font_scale(UnitType.INCH, 144.0, page=2.0) == 72
    for unit in (UnitType.WORLD, UnitType.DISPLAY, UnitType.PIXEL, 7, 0x7FFFFFFF):
        assert font_scale(unit, 144.0, page=2.0) == 1


# Advances


def test_realized_advances_ignore_later_positions(fonts):
    options = CHARACTERS | ADVANCE
    # 600 and 450 units of 1000 at 20 pixels per em.
    expected = text(fonts, "ABA", (4, 30), 20.0, step=(0, 0)), text(fonts, "A", (4, 30), 20.0)
    image = text(fonts, "ABA", (4, 30), 20.0, options=options, step=(50, 50))
    assert expected[0] != image
    writer = sheet()
    font = writer.define(0, Font(20.0, 0, 0, FAMILY))
    writer.add(*(string(glyph, (x, 30), font) for glyph, x in (("A", 4), ("B", 16), ("A", 25))))
    assert draw(writer, fonts)[0] == image


def test_grid_fitting_rounds_advances_to_pixels(face):
    advance = compatible_advances(face, 10.4, (1.0, 0.0, 0.0, 1.0), embolden=False)
    # Ten pixels per em make the advances 6, 4 and 3 pixels, again in font units. The pixels per
    # unit are cut to 655 of 65536, which is why the 4.5 of the B are rounded down.
    assert [advance(index) for index in (A, B, SPACE)] == [600, 400, 300]
    assert compatible_advances(face, 10.4, (1.0, 0.0, 0.0, 1.0), embolden=True)(A) == 700
    # Text at an oblique angle keeps the font's own.
    oblique = compatible_advances(face, 10.4, (0.8, 0.6, -0.6, 0.8), embolden=False)
    assert [oblique(index) for index in (A, B, SPACE)] == [600, 450, 300]


@pytest.mark.parametrize("linear", [(1.0, 0.4, 0.0, 1.0), (0.4, -1.0, 0.0, 1.0), (1.0, 0.4, 1.0, 0.0)])
def test_sheared_baselines_round_advances_to_sixteenths(face, linear):
    """Such a baseline is off the axes of the device, and may be steeper than half a right angle."""
    for embolden, pixels in (False, 6.625), (True, 7.625):
        advance = compatible_advances(face, 11.0, linear, embolden=embolden)
        assert advance(A) == round(pixels / 11 * face.units_per_em)


def test_advances_that_instructions_may_change(face):
    """Then the glyph itself is measured, unless the font has tables that make it needless."""

    def advances(**fields):
        face.scaled_widths = replace(ScaledWidths(False, True, {}, {}), **fields)
        advance = compatible_advances(face, 10.0, (1.0, 0.0, 0.0, 1.0), embolden=False)
        return [advance(index) for index in (A, B, SPACE)]

    assert advances() == [600, 500, 300]
    assert advances(linear_from={B: 10, SPACE: 11}) == [600, 400, 300]
    assert advances(device={10: {A: 7, B: 3}}) == [700, 300, 0]
    assert advances(device={11: {A: 7, B: 3}}) == [600, 500, 300]


def test_fonts_that_ask_for_whole_pixels(face, fonts):
    """Such a font has a rounded em without grid fitting too, and with it on each axis by itself."""
    plain = [text(fonts, "A", (4, 30), size, hint=UNFITTED) for size in (20.6, 21.0)]
    wide = {"matrix": (1.5, 0, 0, 1, 0, 0)}
    fitted = text(fonts, "A", (4, 30), 20.6, **wide)
    assert plain[0] != plain[1]
    face.scaled_widths = replace(face.scaled_widths, whole_pixels=True)
    fonts = FontCollection([face])
    assert text(fonts, "A", (4, 30), 20.6, hint=UNFITTED) == plain[1]
    # 30.9 pixels across and 20.6 down.
    assert ink(text(fonts, "A", (4, 30), 20.6, **wide)) == (6, 15, 21, 30) != ink(fitted)


def test_simulated_bold_is_wider_without_grid_fitting(fonts):
    options = {"options": CHARACTERS | ADVANCE, "hint": UNFITTED, "style": FontStyle.BOLD}
    # A fiftieth of the em for the A, and nothing for the space.
    assert ink(text(fonts, "AA", (4, 60), 50.0, size=100, **options))[2] == 4 + 31 + 28 + 1
    assert ink(text(fonts, "  A", (4, 60), 50.0, size=100, **options))[0] == 4 + 30 + 2


# Transforms


def test_record_matrix_turns_glyphs_but_moves_nothing(fonts):
    plain = text(fonts, "A", (30, 30), 20.0)
    assert text(fonts, "A", (30, 30), 20.0, matrix=(1, 0, 0, 1, 9, -5)) == plain
    assert ink(text(fonts, "A", (30, 30), 20.0, matrix=(2, 0, 0, 1, 0, 0))) == (32, 16, 52, 30)
    assert ink(text(fonts, "A", (30, 30), 20.0, matrix=(0, 1, -1, 0, 0, 0))) == (30, 31, 44, 41)
    assert ink(text(fonts, "A", (30, 30), 20.0, matrix=(-1, 0, 0, 1, 0, 0))) == (19, 16, 29, 30)


def test_realized_advances_follow_the_matrix(fonts):
    image = text(fonts, "AA", (30, 4), 20.0, options=CHARACTERS | ADVANCE, matrix=(0, 1, -1, 0, 0, 0))
    assert ink(image) == (30, 5, 44, 4 + 12 + 11)


@pytest.mark.parametrize("hint", [FITTED, TextRenderingHint.ANTIALIAS_GRID_FIT, TextRenderingHint.CLEAR_TYPE_GRID_FIT])
@pytest.mark.parametrize("em", [20.0, 300.0])
def test_clips_cut_whole_pixels_from_text(fonts, hint, em):
    """Outside a clip of two steps the picture stays white, and inside it is that of the whole text."""
    steps = (8, 8, 20, 18), (14, 18, 24, 20)
    pictures = []
    for clipped in (False, True):
        writer = sheet(hint=hint)
        font = writer.define(0, Font(em, UnitType.WORLD, 0, FAMILY))
        if clipped:
            for mode, (x, y, width, height) in zip((CombineMode.REPLACE, CombineMode.UNION), steps, strict=True):
                writer.add(fixed.SetClipRect((x, y, width, height), combine=mode))
        writer.add(string("AB", (6, 34), font, step=(16.0, 0.0)))
        image, reasons = draw(writer, fonts)
        assert reasons == []
        pictures.append(image)
    whole, cut = pictures
    expected = Image.new(whole.mode, whole.size, WHITE)
    for x, y, width, height in steps:
        box = x, y, x + width, y + height
        expected.paste(whole.crop(box), box)
    assert ink(expected) and expected.tobytes() != whole.tobytes()
    assert cut.tobytes() == expected.tobytes()


def test_page_scale_enlarges_fonts_in_world_units_only(fonts):
    """A point stays 1/72 inch, as the page scale is taken out of the font's unit again."""

    def height(unit, em, scale):
        writer = sheet()
        font = writer.define(0, Font(em, unit, 0, FAMILY))
        writer.add(fixed.SetPageTransform(scale, unit=UnitType.PIXEL))
        writer.add(string("A", (8 / scale, 40 / scale), font))
        image, reasons = draw(writer, fonts)
        assert reasons == []
        _, top, _, bottom = ink(image)
        return bottom - top

    assert height(UnitType.WORLD, 10.0, 2.0) == height(UnitType.WORLD, 20.0, 1.0)
    assert height(UnitType.POINT, 15.0, 2.0) == height(UnitType.POINT, 15.0, 1.0) == height(UnitType.WORLD, 20.0, 1.0)


def test_vertical_text_is_turned_and_centred(fonts):
    image = text(fonts, "AA", (30, 4), 20.0, options=CHARACTERS | VERTICAL | ADVANCE)
    # Half the difference of ascent and descent, 600 units, to the left.
    assert ink(image) == (30 - 6, 5, 44 - 6, 4 + 12 + 11)


@pytest.fixture
def upright():
    """The font with characters of East Asia, under the name of the layout font."""
    face = FontFace.from_path(FONTS / "upright.ttf")
    face.family = FAMILY
    return FontCollection([face])


@pytest.mark.parametrize("hint", [FITTED, UNFITTED])
def test_upright_characters_hang_from_the_top_of_their_cells(upright, hint):
    """The ideograph's cell has its top 870 units above the baseline, 850 in whole pixels, and is 1100 units wide.

    Its origin is 200 units, 4 pixels, left of the line, which is 7 left of the position.
    """
    options = {"options": CHARACTERS | VERTICAL | ADVANCE, "hint": hint}
    assert ink(text(upright, "\u4e00", (30, 4), 20.0, **options)) == (21, 13, 39, 15)
    # Letters are turned. After an A of 12.4 pixels, or 12, the ideograph hangs 17.4 pixels down, or 17.
    image = text(upright, "A\u4e00\u3001", (30, 4), 20.0, **options)
    assert ink(image.crop((0, 0, 64, 20))) == (23, 4, 27, 15)
    assert ink(image.crop((0, 20, 64, 30))) == ((21, 5, 39, 7) if hint == FITTED else (21, 6, 39, 8))
    # The comma's vertical form is 960 units wide, 19 pixels, and its top is 860 units, 17 pixels, down.
    assert ink(image.crop((0, 30, 64, 64))) == ((33, 7, 37, 12) if hint == FITTED else (33, 8, 37, 13))


def test_upright_characters_take_their_vertical_forms(upright):
    """The comma has one in the font's ``vert`` feature, to the top right of its cell. Glyphs never stand upright."""
    options = {"options": CHARACTERS | VERTICAL | ADVANCE}
    vertical, horizontal = (text(upright, "\u3001", (30, 4), 20.0, **flags) for flags in (options, {}))
    assert ink(vertical) != ink(horizontal)
    glyph = FontFace.from_path(FONTS / "upright.ttf").cmap[0x3001]
    assert ink(text(upright, (glyph,), (30, 4), 20.0, options=VERTICAL)) != ink(vertical)


# Faces and styles


def test_simulated_styles(fonts):
    plain, bold, italic = (text(fonts, "A", (10, 30), 20.0, style=style) for style in (0, 1, 2))
    assert ink(plain) == (11, 16, 21, 30)
    assert ink(bold) == (11, 16, 22, 30)
    left, top, right, bottom = ink(italic)
    assert (left, top, right, bottom) == (11, 16, 22, 30)
    assert italic.getpixel((11, 16)) == WHITE and italic.getpixel((16, 16)) == BLACK


@pytest.mark.parametrize("smoothing", Smoothing)
@pytest.mark.parametrize(("across", "down", "upright"), [(100, 20, False), (20, 100, True), (40, 40, True)])
def test_instructions_do_not_change_the_lean(face, smoothing, across, down, upright):
    """The size that they work at has the lean in it, which makes it larger in a font stretched this far."""
    em = across << 16, 0, 0, down << 16
    options = {"smoothing": smoothing, "oblique": True, "upright": upright}
    masks = [GlyphSource.create(face, em, hinted=hinted, **options).mask(A, 0, 0, 1 << 20) for hinted in (True, False)]
    # Without smoothing, the sharp corners show less of a glyph without instructions.
    instructed, plain = ((*mask.size, *mask.bearing) for mask in masks)
    assert all(abs(value - other) <= 2 for value, other in zip(instructed, plain, strict=True))


@pytest.mark.parametrize("style", [FontStyle.UNDERLINE, FontStyle.STRIKEOUT, FontStyle.BOLD | FontStyle.UNDERLINE])
def test_decorated_fonts_draw_nothing(fonts, style):
    assert ink(text(fonts, "A", (10, 30), 20.0, style=style)) is None


@pytest.mark.parametrize("size", [0.0, -20.0, math.nan, math.inf, 0.07, 1e-30, 1e38])
def test_sizes_that_draw_nothing(fonts, size):
    assert ink(text(fonts, "A", (10, 30), size)) is None


def test_missing_objects_draw_nothing(fonts):
    writer = sheet()
    writer.add(string("A", (10, 30), 5))
    assert draw(writer, fonts) == (Image.new("RGB", (64, 64), WHITE), [])


def test_missing_family_takes_the_generic_one(face, fonts):
    sans = FontFace.bundled_sans()
    sans.family = "Arial"
    other = Font(20.0, 0, 0, "No Such Family")
    assert resolve(FontCollection([face, sans]), other)[1] is sans
    assert resolve(FontCollection([sans], aliases={"No Such Family": "Arial"}), other)[1] is sans
    # Without any of them, a bundled face stands in, and that is reported.
    writer = sheet()
    writer.add(string("A", (10, 30), writer.define(0, other)))
    supplied = FontCollection([face])
    image, reasons = draw(writer, supplied)
    assert ink(image) is not None and reasons == []
    assert supplied.substitutions == [FontSubstitution("No Such Family", "Liberation Sans", "bundled font")]


def test_system_fonts_report_substitutes(face, tmp_path):
    path = tmp_path / "font.ttf"
    path.write_bytes(face.data)
    fonts = SystemFontCollection(paths=[path])
    # A serif family, as the bundled Liberation Sans comes before other families for sans serif text.
    request, found = resolve(fonts, Font(20.0, 0, 0, "Times New Roman"))
    fonts.report_missing(request, found)
    assert [(entry.requested, entry.selected, entry.reason) for entry in fonts.substitutions] == [
        ("Times New Roman", FAMILY, "family"),
        ("Times New Roman", FAMILY, "missing glyph"),
    ]


def test_symbol_faces_take_both_kinds_of_codes():
    face = FontFace.bundled_symbol()
    fonts = FontCollection([face])
    engine = TextEngine(fonts)
    request, _ = resolve(fonts, Font(20.0, 0, 0, face.family))
    codes = string((0x61, 0xF061), (0, 0), 0)
    assert len(set(_glyphs(engine, codes, request, face))) == 1


# Smoothing


def shades(image, y):
    return [image.getpixel((x, y)) for x in range(image.width)]


def test_default_hint_is_clear_type(fonts):
    """The edges that Windows draws for this font at 30 pixels, half a pixel covered on either side."""
    image = text(fonts, "A", (9, 47), 30.0, hint=TextRenderingHint.SYSTEM_DEFAULT)
    assert image == text(fonts, "A", (9, 47), 30.0, hint=TextRenderingHint.CLEAR_TYPE_GRID_FIT)
    row = shades(image, 30)
    assert row[9:18] == [WHITE, (224, 156, 72), *(BLACK,) * 5, (72, 156, 224), WHITE]
    assert ink(image) == (10, 26, 26, 47)


@pytest.mark.parametrize(
    ("letters", "expected"),
    [
        # They add to 6, 6 and 2, which the filter over the samples cannot give.
        ([(4, 2, 0), (2, 4, 2)], (6, 5, 3)),
        ([(4, 6, 6), (6, 6, 4)], (6, 6, 6)),
        # The third adds to what the first two became. All at once would become 1, 1 and 3.
        ([(0, 0, 1), (0, 0, 2), (1, 1, 0)], (1, 1, 2)),
        ([(0, 0, 0), (4, 2, 0), (0, 0, 0)], (4, 2, 0)),
    ],
)
def test_cleartype_letters_over_one_pixel_add_to_what_the_filter_can_give(letters, expected):
    glyphs = [
        (0, 0, Glyph((1, 1), (0, 0), bytes(round(level * 255 / 6) for level in levels), 0, 0, 3)) for levels in letters
    ]
    left, top, mask = merged_glyphs(glyphs, (0, 0, 1, 1), Smoothing.CLEAR_TYPE)
    assert (left, top, mask.size) == (0, 0, (1, 1))
    assert tuple(round(share * 6 / 255) for share in mask.tobytes()) == expected


def test_gray_text_has_quarter_pixels(fonts):
    image = text(fonts, "A", (9.25, 47), 20.0, hint=TextRenderingHint.ANTIALIAS)
    # 14 pixels of the A, its stem from 10.25 to 14.25.
    assert shades(image, 35)[9:16] == [WHITE, *((255 - contrast_alpha(12, 15, 4),) * 3,), *(BLACK,) * 3,
                                       (255 - contrast_alpha(4, 15, 4),) * 3, WHITE]  # fmt: skip
    assert text(fonts, "A", (9.2, 47), 20.0, hint=TextRenderingHint.ANTIALIAS) == image


def test_contrast(fonts):
    assert [contrast_alpha(level, 15, 4) for level in (0, 1, 8, 15)] == [0, 12, 107, 255]
    assert [contrast_alpha(level, 15, 0) for level in (0, 1, 8, 15)] == [0, 17, 136, 255]
    assert contrast_alpha(8, 15, 12) == 75
    # GDI+ refuses a value above 12.
    assert TextMode(contrast=7).with_contrast(12) == TextMode(contrast=12) == TextMode(contrast=12).with_contrast(13)


@pytest.mark.parametrize(
    ("hint", "same"), [(TextRenderingHint.CLEAR_TYPE_GRID_FIT, 12), (TextRenderingHint.ANTIALIAS, 4)]
)
def test_terminal_graphics_set_the_hint_and_any_contrast(fonts, hint, same):
    def image(*records):
        writer = sheet()
        font = writer.define(0, Font(30.0, 0, 0, FAMILY))
        writer.add(*records, string("A", (9, 47), font, color=0x800000FF))
        result, reasons = draw(writer, fonts)
        assert reasons == []
        return result

    def terminal(contrast):
        return SetTSGraphics(0, hint, 0, 0, (0, 0), contrast, 0, 0, (1, 0, 0, 1, 0, 0))

    def usual(contrast):
        return fixed.SetTextRenderingHint(hint=hint), fixed.SetTextContrast(contrast=contrast)

    images = {contrast: image(*usual(contrast)) for contrast in (0, 4, 12)}
    assert images == {contrast: image(terminal(contrast)) for contrast in images}
    assert images[4] != images[12]
    assert image(terminal(13)) == image(terminal(65535)) == images[same]
    # A record for the contrast alone is still refused, and keeps this one.
    assert image(terminal(13), fixed.SetTextContrast(contrast=13)) == images[same]


def test_translucent_clear_type_is_mixed_by_the_contrast(fonts):
    """Half of a colour is less than half where it covers whole pixels, as on Windows."""
    image = text(fonts, "A", (9, 47), 30.0, hint=TextRenderingHint.CLEAR_TYPE_GRID_FIT, color=0x800000FF)
    assert image.getpixel((13, 40)) == (155, 155, 255)
    gray = text(fonts, "A", (9, 47), 30.0, hint=TextRenderingHint.ANTIALIAS, color=0x800000FF)
    assert gray.getpixel((13, 40)) == (127, 127, 255)


def test_fitted_gray_text_follows_the_font(face, fonts):
    """Without a gasp table, 9 to 17 pixels per em are not smoothed."""
    assert [size for size in range(1, 30) if not grayscale(face, size, bold=False)] == list(range(9, 18))
    assert all(grayscale(face, size, bold=True) for size in range(1, 30))
    hint = TextRenderingHint.ANTIALIAS_GRID_FIT
    assert len(text(fonts, "A", (9.3, 47), 17.4, hint=hint).getcolors()) == 2
    assert len(text(fonts, "A", (9.3, 47), 17.6, hint=hint).getcolors()) > 2
    face._gasp = {8: 2, 20: 1, 0xFFFF: 3}, 1
    assert [grayscale(face, size, bold=False) for size in (8, 9, 20, 21)] == [True, False, False, True]


def test_text_rendering_state(fonts):
    """Saved with the rest of the state, and not taken into containers."""
    writer = sheet()
    font = writer.define(0, Font(20.0, 0, 0, FAMILY))
    writer.add(
        fixed.Save(0),
        fixed.SetTextRenderingHint(hint=TextRenderingHint.ANTIALIAS),
        string("A", (2.3, 20), font),
        fixed.Restore(0),
        string("A", (30.3, 20), font),
    )
    image, _ = draw(writer, fonts)
    assert len(image.crop((0, 0, 28, 64)).getcolors()) > 2
    assert len(image.crop((28, 0, 64, 64)).getcolors()) == 2


# Large glyphs


def test_large_glyphs_are_shapes(fonts):
    """The box of the font decides: 1200 units at more than 800 pixels, or 200 for smoothed text."""
    inner = (40 - 175, 40 + 140)  # The inner corner of the A, at (250, 200).
    image = text(fonts, "A", inner, 700.0)
    assert image.getpixel((39, 39)) == image.getpixel((40, 40)) == BLACK and image.getpixel((40, 39)) == WHITE
    smooth = text(fonts, "A", (40.25 - 50, 40.5 + 40), 200.0, hint=TextRenderingHint.ANTIALIAS)
    assert smooth.getpixel((40, 20)) not in (BLACK, WHITE)
    # ClearType has no outlines, and GDI+ then does not smooth at all.
    assert len(text(fonts, "A", (40.5 - 50, 40.5 + 40), 200.0, hint=0).getcolors()) == 2


def test_large_glyphs_of_one_record_are_one_path(fonts):
    image = text(fonts, "AA", (-20, 300), 800.0, color=0x80000000, step=(5, 0))
    assert len(image.getcolors()) <= 2


# What is not drawn


@pytest.mark.usefixtures("refusing")
def test_omissions(fonts):
    writer = sheet(hint=TextRenderingHint.ANTIALIAS)
    font = writer.define(0, Font(20.0, 0, 0, FAMILY))
    unknown = Bitmap.from_file(b"BM" + bytes(66))
    texture = writer.define(1, TextureBrush(0, unknown))
    plain = string("A", (10, 30), font)
    writer.add(
        replace(plain, brush=texture, color_brush=False),
        DrawString(texture, NO_OBJECT, (0, 0, 50, 50), "A", font=font),
    )
    image, reasons = draw(writer, fonts)
    assert ink(image) is None
    assert reasons == [
        "EMF+ DRAWDRIVERSTRING: Texture brushes with images whose pixels are not known",
        "EMF+ DRAWSTRING: Texture brushes with images whose pixels are not known",
    ]


# Compositing. At 20 pixels per em the A is an L of 10 by 14 whole pixels.

STROKE, NOTCH = (6, 8), (12, 8)  # One pixel inside it, and one in its box without ink.
GRAY, CLEAR_TYPE = TextRenderingHint.ANTIALIAS, TextRenderingHint.CLEAR_TYPE_GRID_FIT
COPIES = fixed.SetCompositingMode(mode=1)
GAMMA = fixed.SetCompositingQuality(quality=CompositingQuality.GAMMA_CORRECTED)


def composited(fonts, *records, hint, color, under=0xFFFFFFFF, glyphs="A", step=(0.0, 0.0)):
    """The colours 0xAARRGGBB of a picture with text at (3, 17), by pixel."""
    writer = sheet(hint=hint)
    font = writer.define(0, Font(20.0, 0, 0, FAMILY))
    writer.add(fixed.Clear(under), *records, string(glyphs, (3, 17), font, color=color, step=step))
    far = 31
    device = ReferenceDevice((1280, 1024), (320, 256))
    metafile = writer.metafile(bounds=(0, 0, far, far), frame=(0, 0, 25 * far, 25 * far), device=device)
    graphics = Graphics(32, 32, fonts=fonts)
    assert not play(metafile, graphics)
    image = graphics.image.convert("RGBA")
    if graphics.alpha is not None:
        image.putalpha(graphics.alpha)
    return lambda at: int.from_bytes(bytes(image.getpixel(at)[index] for index in (3, 0, 1, 2)))


@pytest.mark.parametrize("hint", [UNFITTED, GRAY])
def test_text_composites_like_shapes(fonts, hint):
    half = 0x80FF0000
    assert composited(fonts, hint=hint, color=half)(STROKE) == 0xFFFF7F7F
    assert composited(fonts, GAMMA, hint=hint, color=half)(STROKE) == 0xFFFFBBBB
    assert composited(fonts, COPIES, hint=hint, color=half)(STROKE) == half


@pytest.mark.parametrize("hint", [UNFITTED, GRAY, CLEAR_TYPE])
def test_the_whole_box_of_a_text_is_blended(fonts, hint):
    """With gamma correction that changes translucent pixels, also where no glyph is."""
    for quality, corrected in ((), False), ((GAMMA,), hint != CLEAR_TYPE):  # ClearType has none.
        at = composited(fonts, *quality, hint=hint, color=0xFF000000, under=0x80FF8030)
        outside = at((20, 8))
        blended = Compositing(gamma=corrected).combined(bytes(4), outside.to_bytes(4, "little"))
        assert at(NOTCH) == int.from_bytes(blended, "little")
        assert (at(NOTCH) != outside) == corrected


def test_copied_gray_text_replaces_the_boxes_of_its_glyphs(fonts):
    at = composited(fonts, COPIES, hint=GRAY, color=0xFF0000FF)
    assert (at(STROKE), at(NOTCH), at((20, 8))) == (0xFF0000FF, 0, 0xFFFFFFFF)
    assert composited(fonts, COPIES, hint=UNFITTED, color=0xFF0000FF)(NOTCH) == 0xFFFFFFFF
    # A clip that cuts any of the text leaves what no glyph covers.
    cut = fixed.SetClipRect((5.0, 0.0, 20.0, 20.0), combine=CombineMode.REPLACE)
    at = composited(fonts, COPIES, cut, hint=GRAY, color=0xFF0000FF)
    assert (at(STROKE), at(NOTCH)) == (0xFF0000FF, 0xFFFFFFFF)
    # The B is on the A, and has a corner without ink where the A has some.
    at = composited(fonts, COPIES, hint=GRAY, color=0xFF0000FF, glyphs="AB", step=(7.0, -5.0))
    assert at((13, 15)) == 0


def test_copied_unsmoothed_text_is_in_pieces(fonts):
    """GDI+ has 5 bytes to each row of these 10 pixels, and takes the next row to begin after 2."""
    blue = 0xFF0000FF
    whole, pieces = (composited(fonts, *mode, hint=UNFITTED, color=blue) for mode in ((), (COPIES,)))
    rows = [[at((x, y)) == blue for x in range(4, 14)] for at in (whole, pieces) for y in range(3, 17)]
    whole, pieces = rows[:14], rows[14:]
    data = [bit for row in whole for bit in row + [False] * 30]
    assert pieces == [data[16 * y : 16 * y + 10] for y in range(14)]
    assert [any(row) for row in pieces] == [True, False, True, False, False] * 2 + [True, False, True, False]


def test_clear_type_is_not_copied(fonts):
    for hint in CLEAR_TYPE, TextRenderingHint.SYSTEM_DEFAULT:
        at = composited(fonts, COPIES, hint=hint, color=0xFF0000FF)
        assert at(STROKE) == at(NOTCH) == 0xFFFFFFFF
    # That does not even need a font.
    stage = aliased.Stage(Matrix(), Area((0, 0, 32, 32)), SolidInk(0xFF000000))
    missing = Font(20.0, 0, 0, "No such font")
    engine = TextEngine(FontCollection([]))
    assert driver_string_layers(engine, string("A", (0, 0), 0), missing, stage, TextMode(), copy=True) == []


def test_clear_type_makes_pixels_opaque(fonts):
    """It blends with the colours that were multiplied by the opacity, as if they were on black."""
    at = composited(fonts, hint=CLEAR_TYPE, color=0xFF102030, under=0x40FFFFFF)
    assert at(STROKE) == 0xFF102030
    over = composited(fonts, hint=CLEAR_TYPE, color=0x80FF0000, under=0x40FFFFFF)(STROKE)
    assert over == composited(fonts, hint=CLEAR_TYPE, color=0x80FF0000, under=0xFF404040)(STROKE)
    # The multiplication rounds to the nearest value: 175 * 100 / 255 is 68.6.
    over = composited(fonts, hint=CLEAR_TYPE, color=0x80FF0000, under=0x64AFAFAF)(STROKE)
    assert over == composited(fonts, hint=CLEAR_TYPE, color=0x80FF0000, under=0xFF454545)(STROKE)
    # Nothing is drawn in a transparent colour.
    assert composited(fonts, hint=CLEAR_TYPE, color=0x00FF0000, under=0xFF123456)(STROKE) == 0xFF123456


# Extreme values


EXTREMES = (0.0, 1e-40, 1e-7, 0.3, -2.5, 4e3, -7e4, 3e9, 1e20, 3e38, math.inf, -math.inf, math.nan)


@pytest.mark.parametrize("hint", [FITTED, UNFITTED, TextRenderingHint.ANTIALIAS, TextRenderingHint.SYSTEM_DEFAULT])
def test_extreme_values_stay_within_the_picture(fonts, hint):
    writer = sheet(hint=hint)
    slot = 0
    for at, value in enumerate(EXTREMES):
        others = EXTREMES[at:] + EXTREMES[:at]
        slot = (slot + 1) % 60
        font = writer.define(slot, Font(value, at % 8, at % 4, FAMILY))
        normal = writer.define((slot + 1) % 60, Font(12.0, 0, at % 4, FAMILY))
        for options in (CHARACTERS, CHARACTERS | ADVANCE | VERTICAL, ADVANCE):
            writer.add(string((A, B, 65, 66), (10, 30), font, options=options))
            writer.add(string((A, B, 65, 66), (value, others[1]), normal, options=options))
            writer.add(string((A, B, 65), (10, 30), normal, options=options, matrix=others[:6]))
            writer.add(string((A, B, 65), (10, 30), normal, options=options, matrix=(value, 0.5, 0.5, value, 0, 0)))
    _, reasons = draw(writer, fonts)
    assert reasons == []


def test_masks_in_memory_are_limited(face):
    source = GlyphSource.create(face, (700 << 16, 0, 0, 700 << 16), 700)
    for across in range(40):
        source.mask(A, across, 0, 1 << 24)
    assert source._masks.size <= source._masks.limit + 700 * 700


def test_positions_within_a_pixel_share_the_samples_of_a_glyph(face, monkeypatch):
    drawn = []
    covered = GlyphSource._covered
    monkeypatch.setattr(GlyphSource, "_covered", lambda *args: drawn.append(1) or covered(*args))
    source = GlyphSource.create(face, (20 << 16, 0, 0, 20 << 16), 20, smoothing=Smoothing.GRAY)
    masks = {source.mask(A, across, down, 1 << 20).pixels for across in range(4) for down in range(4)}
    assert len(masks) > 1 and drawn == [1]


# FreeType's rasterizer

SMOOTHED = TextRenderingHint.ANTIALIAS, TextRenderingHint.CLEAR_TYPE_GRID_FIT


@pytest.mark.parametrize("hint", SMOOTHED)
def test_masks_do_not_come_from_freetype(fonts, face, hint, monkeypatch):
    """Its versions round differently, and refuse large glyphs or those of many edges."""
    slanted = (0.98, 0.17, -0.17, 0.98, 0, 0)

    def refuse(*_):
        raise ft.FT_Exception(0x62)

    monkeypatch.setattr(ft.GlyphSlot, "render", refuse)
    monkeypatch.setattr(ft, "FT_Outline_Get_Bitmap", refuse)
    for matrix in None, slanted:
        assert ink(text(fonts, "AB", (10, 40), 20.0, hint=hint, matrix=matrix, step=(20.0, 0.0)))
    measures = CompatibleMeasures.create(face, 12.0, (1.0, 0.0, 0.5, 1.0), embolden=False)
    assert measures.ink(A) != (0, 0)


@pytest.fixture
def comb(face, tmp_path):
    """The A as a thousand separate teeth over 0.05 to 0.55 of the em."""
    with TTFont(BytesIO(face.data)) as font:
        pen, em = TTGlyphPen(None), font["head"].unitsPerEm
        for tooth in range(1000):
            x = round((0.05 + tooth / 2000) * em)
            pen.moveTo((x, 0))
            for point in (x, em // 2), (x + 1, em // 2), (x + 1, 0):
                pen.lineTo(point)
            pen.closePath()
        font["glyf"][font.getBestCmap()[ord("A")]] = pen.glyph()
        font.save(path := tmp_path / "comb.ttf")
    return FontFace.from_path(path)


@pytest.mark.parametrize("hint", SMOOTHED)
def test_glyphs_of_many_edges_are_drawn(comb, hint):
    image = text(FontCollection([comb]), "A", (10, 50), 40.0, hint=hint)
    left, top, right, bottom = ink(image)
    assert abs(left - 12) <= 1 and abs(right - 32) <= 1 and (top, bottom) == (30, 50)
    measures = CompatibleMeasures.create(comb, 12.0, (1.0, 0.0, 0.5, 1.0), embolden=False)
    assert [value / 65536 for value in measures.ink(A)] == pytest.approx([0.05, 0.55], abs=0.06)


# Brushes


def inked(fonts, brush, glyphs, at, em, *before, hint=FITTED, step=(0.0, 0.0), size=32):
    """Text in a brush, on a picture of its own with its opacity."""
    writer = sheet(hint=hint)
    font = writer.define(0, Font(em, 0, 0, FAMILY))
    text = string(glyphs, at, font, step=step)
    if isinstance(brush, int):
        text = replace(text, brush=brush)
    else:
        text = replace(text, brush=writer.define(1, brush), color_brush=False)
    writer.add(*before, text)
    far = size - 1
    device = ReferenceDevice((1280, 1024), (320, 256))
    graphics = Graphics(size, size, fonts=fonts)
    assert not play(writer.metafile(bounds=(0, 0, far, far), frame=(0, 0, 25 * far, 25 * far), device=device), graphics)
    image = graphics.image.convert("RGBA")
    if graphics.alpha is not None:
        image.putalpha(graphics.alpha)
    return image


def filled(brush, size=32):
    writer = Writer()
    writer.add(FillRects(writer.define(0, brush), ((0, 0, size, size),)))
    far = size - 1
    device = ReferenceDevice((1280, 1024), (320, 256))
    graphics = Graphics(size, size)
    assert not play(writer.metafile(bounds=(0, 0, far, far), frame=(0, 0, 25 * far, 25 * far), device=device), graphics)
    return graphics.image.convert("RGBA")


GRADIENT = LinearGradientBrush.create((0.0, 0.0, 30.0, 20.0), 0xFFFF0000, 0xFF0000FF)


def plain(color):
    """A brush of one colour that is not a solid one."""
    return HatchBrush(1, color, color)


def test_unsmoothed_text_shows_the_brush_where_it_has_ink(fonts):
    text, whole = inked(fonts, GRADIENT, "AB", (3, 20), 20.0, step=(14, 0)), filled(GRADIENT)
    mask = inked(fonts, 0xFF000000, "AB", (3, 20), 20.0, step=(14, 0))
    for x in range(32):
        for y in range(32):
            covered = mask.getpixel((x, y)) == (0, 0, 0, 255)
            assert text.getpixel((x, y)) == (whole.getpixel((x, y)) if covered else (255, 255, 255, 255))


@pytest.mark.parametrize("hint", TextRenderingHint)
def test_one_opaque_colour_is_the_same_as_a_brush(fonts, hint):
    """Coverage and contrast are those of a solid colour, for each kind of smoothing."""
    glyphs = "AB", (3.3, 20.4), 21.0
    brushed, solid = (
        inked(fonts, brush, *glyphs, hint=hint, step=(14, 0)) for brush in (plain(0xFF3060A0), 0xFF3060A0)
    )
    assert brushed == solid


@pytest.mark.parametrize("hint", [FITTED, TextRenderingHint.ANTIALIAS])
def test_overlapping_glyphs_blend_twice_in_a_brush_only(fonts, hint):
    glyphs = "AA", (3, 20), 20.0
    once, twice = (
        inked(fonts, brush, *glyphs, hint=hint).getpixel((6, 8)) for brush in (0x80000000, plain(0x80000000))
    )
    assert once == (127, 127, 127, 255) and twice == (63, 63, 63, 255)


def test_clear_type_mixes_colours_that_have_their_alpha_multiplied_in(fonts):
    hint, contrast = TextRenderingHint.CLEAR_TYPE_GRID_FIT, fixed.SetTextContrast(contrast=0)
    solid, brushed = (
        inked(fonts, brush, "A", (3, 20), 20.0, contrast, hint=hint).getpixel((6, 8))
        for brush in (0x80FF8000, plain(0x80FF8000))
    )
    assert solid[:3] == (255, 191, 127)
    # 0x80 of 255 is 128, and 64 of 128. Both are mixed in by the alpha again.
    assert brushed[:3] == tuple(int((level - 255) * 128 / 255 + 255 + 0.5) for level in (128, 64, 0))


@pytest.mark.parametrize("hint", [FITTED, TextRenderingHint.ANTIALIAS])
def test_source_copy_takes_only_covered_pixels_of_a_brush(fonts, hint):
    """Unlike a solid colour, whose unsmoothed glyphs are cut to pieces and whose smooth ones have boxes."""
    image = inked(fonts, plain(0x80000000), "A", (3, 20), 20.0, COPIES, hint=hint)
    assert image.getpixel((6, 8)) == image.getpixel((6, 15)) == (0, 0, 0, 128)
    assert image.getpixel((12, 8)) == (255, 255, 255, 255)
    assert inked(fonts, plain(0x80000000), "A", (3, 20), 20.0, COPIES, hint=CLEAR_TYPE) == inked(
        fonts, 0, "", (0, 0), 9.0
    )


def test_clear_type_in_a_brush_over_a_translucent_picture(fonts):
    under = fixed.Clear(0x80FFFFFF)
    brushed, solid = (
        inked(fonts, brush, "A", (3, 20), 20.0, under, hint=CLEAR_TYPE) for brush in (plain(0xFF204060), 0xFF204060)
    )
    assert brushed == solid


def test_a_path_gradient_repeats_in_text_even_within_its_bounds(fonts):
    """GDI+ tells no brush the bounds of glyphs, so the gradient always goes through a bitmap."""
    corners = Points.floats([(0.0, 0.0), (31.0, 0.0), (28.3, 30.2), (2.4, 29.0)])
    clamped, tiled = (PathGradientBrush(wrap, 0xFFFFFF00, (14.2, 15.1), (0xFF0000A0,), corners) for wrap in (4, 0))
    fill = [filled(brush).crop((5, 7, 8, 10)) for brush in (clamped, tiled)]
    text = [inked(fonts, brush, "A", (3, 20), 20.0).crop((5, 7, 8, 10)) for brush in (clamped, tiled)]
    assert text == fill and text[0] != text[1]


def test_glyphs_too_large_for_bitmaps_are_filled_with_the_brush(fonts):
    image = inked(fonts, GRADIENT, "A", (-100, 400), 900.0)
    assert image == filled(GRADIENT)


@pytest.mark.parametrize(
    ("bold", "italic", "cell"),
    [(True, False, (940, 1120, 919)), (False, True, (920, 1120, 860)), (True, True, (943, 1120, 879))],
)
def test_upright_postscript_glyphs_are_measured_as_drawn(bold, italic, cell):
    """In simulated styles, by whole pixels of the glyph at a pixel for each font unit. Its own cell is 920, 1120, 900."""
    face = FontFace.from_path(FONTS / "upright-cff.otf")
    assert drawn_cells(face, embolden=bold, oblique=italic)(face.cmap[0xAC00]) == cell


def test_cells_of_upright_glyphs():
    """From the font's vertical metrics, or else from its typographic ascender and descender."""
    face, plain = (FontFace.from_path(FONTS / name) for name in ("upright.ttf", "dbcs.ttf"))
    ideograph, kana = face.cmap[0x4E00], face.cmap[0x3042]
    assert upright_cell(face, ideograph) == (1000, 870)
    assert upright_cell(face, ideograph, embolden=True) == (1020, 890)
    metrics = plain.upright_metrics
    assert upright_cell(plain, plain.cmap[0x4E00]) == (metrics.ascent + metrics.descent, metrics.ascent)
    # Whole pixels of 18 to the em, the size that 17.5 rounds to: the height of 16.92 goes to 17, the top of 14.94 to 15.
    measures = CompatibleMeasures.create(face, 17.5, sideways((1.0, 0.0, 0.0, 1.0)), embolden=False)
    assert [1000 * value + 0x8000 >> 16 for value in measures.cell(kana)] == [944, 833]
    forms = ((0x3001, 7), (0x300C, 9), (0x30FC, 12))
    assert face.upright_metrics.variants == {face.cmap[code]: index for code, index in forms}
