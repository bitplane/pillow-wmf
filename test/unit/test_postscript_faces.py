"""CFF-outline and variable faces draw through FreeType like TrueType faces."""

from io import BytesIO
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont, newTable
from fontTools.ttLib.scaleUpem import scale_upem

from pillow_wmf import FontCollection, FontFace, RasterContext
from pillow_wmf.constants import GM_ADVANCED, TA_BASELINE
from pillow_wmf.wmf.objects import Font

FONTS = Path(__file__).resolve().parents[2] / "test/fonts"


def draw_in_color(face, text, *, height=-40, escapement=0, quality=3, weight=400, italic=0, matrix=None):
    dc = RasterContext(160, 120, fonts=FontCollection([face]))
    if matrix is not None:
        dc.set_graphics_mode(GM_ADVANCED)
        dc.set_world_transform(*matrix)
    request = Font(
        height=height,
        escapement=escapement,
        weight=weight,
        italic=italic,
        quality=quality,
        face_name=face.family.encode(),
    )
    dc.select_object(dc.create_font(request))
    dc.set_text_alignment(TA_BASELINE)  # The cells of the two kinds of outlines are not always equally high.
    dc.text_out(60, 60, text)
    return dc.image.convert("RGB")


def draw(face, text, **style):
    return draw_in_color(face, text, **style).convert("L")


def colored(image):
    return sum(len(set(pixel)) > 1 for pixel in image.get_flattened_data())


def ink(image):
    return {(x, y) for y in range(image.height) for x in range(image.width) if image.getpixel((x, y)) < 128}


def test_cff_face_metrics_follow_the_font():
    face = FontFace.from_path(FONTS / "cff.otf")
    assert face.family == "Pillow WMF CFF"
    assert face.hinted
    # A's black box: 50..550 along the baseline, 0..700 across it.
    a = face.cmap[ord("A")]
    assert face.ink_spans[a] == (50, 550) and face.ink_heights[a] == (0, 700)


def test_the_outline_leans_in_whole_units_outwards():
    """Measured on Windows. The box of the A would lean to 788, but its outline is narrow at the top."""
    face = FontFace.from_path(FONTS / "cff.otf")
    assert [face.leaned_spans[face.cmap[ord(letter)]] for letter in "AB"] == [(50, 618), (-118, 470)]
    with TTFont(FONTS / "cff.otf") as font:
        advance, bearing = font["hmtx"]["A"]
        font["hmtx"]["A"] = advance, bearing + 7
        font.save(file := BytesIO())
    # A bearing that the font's tables state moves the box of GDI, but not DirectWrite's.
    moved = FontFace(file.getvalue())
    assert moved.ink_spans[moved.cmap[ord("A")]] == (57, 557)
    assert moved.design_spans[moved.cmap[ord("A")]] == (50, 550)
    assert moved.leaned_spans[moved.cmap[ord("A")]] == (50, 618)


def test_the_slanted_box_of_a_letter_holds_the_control_points_of_its_curves():
    """Measured on Windows with a line in a tight box that ends with the letter."""
    face = FontFace.from_path(FONTS / "hinted.otf")
    m = face.cmap[ord("m")]
    assert face.design_spans[m] == (40, 620)
    assert face.leaned_spans[m] == (40, 780)


@pytest.mark.parametrize(
    "style",
    [
        {},
        {"quality": 4},
        {"quality": 5},
        {"escapement": 300},
        {"escapement": 900},
    ],
)
def test_cff_glyphs_match_the_same_truetype_shapes(style):
    # The CFF A and B repeat the layout font's outlines, so the masks agree but
    # for edge pixels where the two engines round differently.
    cff = ink(draw(FontFace.from_path(FONTS / "cff.otf"), b"AB", **style))
    truetype = ink(draw(FontFace.from_path(FONTS / "layout.ttf"), b"AB", **style))
    assert cff
    assert len(cff ^ truetype) <= 0.05 * len(cff | truetype)


def changed(change):
    with TTFont(FONTS / "cff.otf") as font:
        change(font)
        stream = BytesIO()
        font.save(stream)
    return FontFace(stream.getvalue())


def with_gasp(ranges):
    def change(font):
        font["gasp"] = newTable("gasp")
        font["gasp"].version, font["gasp"].gaspRange = 1, ranges

    return changed(change)


CLEARTYPE_QUALITIES = 0, 1, 2, 5, 6


@pytest.mark.parametrize("height", [-8, -14, -32])
@pytest.mark.parametrize(
    "style",
    [
        {},
        {"weight": 700},
        {"italic": 1},
        {"escapement": 300},
        {"escapement": 900, "weight": 700},
        {"matrix": (1.5, 0, 0, 1, -30, 0)},
        {"matrix": (0.875, 0.5, -0.5, 0.875, 40, -20)},
    ],
)
def test_postscript_outlines_draw_gray_where_truetype_draws_cleartype(height, style):
    cff, truetype = FontFace.from_path(FONTS / "cff.otf"), FontFace.from_path(FONTS / "layout.ttf")
    gray = draw_in_color(cff, b"ABC", height=height, quality=4, **style)
    assert not colored(gray)
    assert gray.tobytes() != draw_in_color(cff, b"ABC", height=height, quality=3, **style).tobytes()
    for quality in CLEARTYPE_QUALITIES:
        assert draw_in_color(cff, b"ABC", height=height, quality=quality, **style).tobytes() == gray.tobytes()
        assert colored(draw_in_color(truetype, b"AB", height=height, quality=quality, **style))


@pytest.mark.parametrize("height", [-8, -14, -32])
def test_a_gasp_table_does_not_keep_postscript_outlines_from_smoothing(height):
    plain = FontFace.from_path(FONTS / "cff.otf")
    for ranges in ({0xFFFF: 0}, {20: 1, 0xFFFF: 3}):
        for quality in (4, 5):
            image = draw(with_gasp(ranges), b"ABC", height=height, quality=quality)
            assert image.tobytes() == draw(plain, b"ABC", height=height, quality=quality).tobytes()
            assert len(image.getcolors()) > 2


def test_cubic_arcs_draw_under_rotation():
    face = FontFace.from_path(FONTS / "cff.otf")
    upright, rotated = ink(draw(face, b"C")), ink(draw(face, b"C", escapement=450))
    assert rotated and abs(len(rotated) - len(upright)) <= 0.05 * len(upright)


def test_variable_face_draws_its_default_instance():
    with TTFont(FONTS / "layout.ttf") as font:
        font["fvar"] = newTable("fvar")
        font["fvar"].axes, font["fvar"].instances = [], []
        stream = BytesIO()
        font.save(stream)
    variable, static = FontFace(stream.getvalue()), FontFace.from_path(FONTS / "layout.ttf")
    assert draw(variable, b"AB").tobytes() == draw(static, b"AB").tobytes()


def boxes(face, height, *, escapement=0, weight=400, italic=0):
    """The boxes of the ink of "AC" and of the paper behind it, from the start of its baseline."""
    dc = RasterContext(400, 400, fonts=FontCollection([face]))
    turn = {"escapement": escapement, "orientation": escapement}
    request = Font(height=-height, weight=weight, italic=italic, quality=3, face_name=face.family.encode(), **turn)
    dc.select_object(dc.create_font(request))
    dc.set_text_alignment(TA_BASELINE)
    dc.set_background_mode(2)
    dc.set_background_color(0x808080)
    dc.text_out(200, 200, b"AC")
    image = dc.image.convert("L")
    return tuple(
        tuple(edge - 200 for edge in image.point(lambda value, below=below: 255 * (value < below)).getbbox())
        for below in (64, 255)
    )


@pytest.mark.parametrize(
    "height, style, ink, paper",
    [
        # The cell's height is rounded as a whole, 57.6 pixels here.
        (48, {}, (2, -34, 59, 0), (0, -44, 60, 14)),
        (30, {"italic": 1}, (1, -21, 38, 0), (0, -27, 38, 9)),
        (100, {"italic": 1}, (5, -70, 128, 0), (0, -90, 128, 30)),
        (48, {"weight": 700}, (2, -34, 62, 0), (0, -44, 62, 14)),
        (48, {"weight": 700, "italic": 1}, (2, -34, 65, 0), (0, -44, 65, 14)),
        # Turned text has the cell of level text.
        (30, {"escapement": 300}, (-9, -31, 28, -1), (-13, -41, 37, 8)),
        (30, {"escapement": 300, "weight": 700, "italic": 1}, (-6, -33, 31, -1), (-13, -42, 39, 8)),
        (100, {"escapement": 900, "italic": 1}, (-70, -128, 0, -5), (-90, -128, 30, 1)),
        (48, {"escapement": 900, "weight": 700, "italic": 1}, (-34, -63, 2, -2), (-44, -63, 14, 1)),
    ],
)
def test_ink_and_paper_of_western_text(height, style, ink, paper):
    # Measured in Windows' pictures of a font with these glyphs, for Latin 1 and without tables for vertical text.
    assert boxes(FontFace.from_path(FONTS / "cff.otf"), height, **style) == (ink, paper)


def lean(font, *, post=0, outlines=0):
    font["post"].italicAngle = post
    font["CFF "].cff.topDictIndex[0].ItalicAngle = outlines


@pytest.mark.parametrize("angles, right", [({}, 128), ({"outlines": -12}, 128), ({"post": -12}, 130)])
def test_simulated_italic_leans_by_the_angle_of_the_font(angles, right):
    # Measured like those above. An angle of 0 stands for 10 degrees, and the one beside the outlines doesn't count.
    (_, _, ink, _), (_, _, paper, _) = boxes(changed(lambda font: lean(font, **angles)), 100, italic=1)
    assert (ink, paper) == (right, right)


@pytest.mark.parametrize("units, regular, bold", [(1000, (60, 64), (63, 67)), (2048, (60, 64), (61, 65))])
def test_simulated_bold_widens_advances_by_units_of_the_font(units, regular, bold):
    # GetGlyphOutline gave these.
    face = changed(lambda font: scale_upem(font, units))
    for weight, expected in ((False, regular), (True, bold)):
        font = face.at_size(100, synthetic_bold=weight)
        assert tuple(font.glyph(character, 1 << 24).advance for character in "AC") == expected
