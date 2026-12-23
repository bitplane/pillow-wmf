"""CFF-outline and variable faces draw through FreeType like TrueType faces."""

from io import BytesIO
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont, newTable

from pillow_wmf import FontCollection, FontFace, RasterContext
from pillow_wmf.constants import GM_ADVANCED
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


@pytest.mark.parametrize(
    "style",
    [
        {},
        {"quality": 4},
        {"quality": 5},
        {"escapement": 300},
        {"escapement": 900, "weight": 700},
        {"italic": 1},
    ],
)
def test_cff_glyphs_match_the_same_truetype_shapes(style):
    # The CFF A and B repeat the layout font's outlines, so the masks agree but
    # for edge pixels where the two engines round differently.
    cff = ink(draw(FontFace.from_path(FONTS / "cff.otf"), b"AB", **style))
    truetype = ink(draw(FontFace.from_path(FONTS / "layout.ttf"), b"AB", **style))
    assert cff
    assert len(cff ^ truetype) <= 0.05 * len(cff | truetype)


def with_gasp(ranges):
    with TTFont(FONTS / "cff.otf") as font:
        font["gasp"] = newTable("gasp")
        font["gasp"].version, font["gasp"].gaspRange = 1, ranges
        stream = BytesIO()
        font.save(stream)
    return FontFace(stream.getvalue())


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
