"""Device metric tables control font cells independently of outline geometry."""

import runpy
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest

from pillow_wmf import FontCollection, FontFace
from pillow_wmf.wmf.objects import Font


@pytest.fixture(scope="module")
def builder():
    return runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts/test_font.py"))


@pytest.fixture
def face(builder):
    return FontFace(builder["device_font_bytes"]())


@pytest.mark.parametrize(
    "height,em,metrics",
    [
        (-16, 16, (15, 4)),
        (20, 16, (15, 4)),
        (21, 17, (16, 5)),
        (22, 18, (16, 5)),
        (23, 20, (17, 6)),
        (29, 24, (23, 6)),
        # The table has no em between 20 and 24.
        (25, 21, (19, 6)),
        (26, 22, (20, 7)),
        (28, 23, (21, 7)),
    ],
)
def test_device_cells_choose_outline_size_and_line_metrics(face, height, em, metrics):
    raster = face.realize(Font(height=height, quality=3), (1, 1))
    assert raster.font.size.y_ppem == em
    assert (raster.ascent, raster.descent) == metrics


# The em, ascent and descent that Windows' GetTextMetrics gave (the
# ``face-metrics`` probe) for heights that these tables don't have.
UNLISTED_CELLS = {
    "Pillow WMF High Start": {
        **{9: (7, 7, 2), 10: (7, 7, 2), 11: (7, 8, 3), 14: (11, 11, 4), 15: (11, 11, 4)},
        **{16: (13, 12, 4), 18: (15, 13, 4)},
    },
    "Pillow WMF High Gap": {
        **{9: (7, 7, 2), 11: (9, 8, 3), 16: (13, 12, 4), 17: (13, 13, 4), 18: (13, 13, 4)},
        **{19: (13, 14, 5), 20: (17, 15, 5), 23: (19, 17, 6), 25: (21, 19, 6)},
    },
    "Pillow WMF Low Gap": {
        **{10: (8, 7, 2), 12: (10, 9, 3), 13: (11, 10, 3), 14: (12, 9, 2), 15: (12, 9, 2)},
        **{16: (13, 12, 4), 17: (13, 13, 4), 18: (15, 13, 4), 20: (17, 15, 5)},
    },
}


@pytest.mark.parametrize("family", UNLISTED_CELLS)
def test_a_cell_that_the_table_lacks_takes_no_em_with_a_higher_one(builder, family):
    face = FontFace(builder["device_font_bytes"](family, builder["UNEVEN_DEVICE_CELLS"][family]))
    for height, expected in UNLISTED_CELLS[family].items():
        font = face.realize(Font(height=height, quality=3), (1, 1))
        assert (font.pixels_per_em, font.ascent, font.descent) == expected, height
        assert font.font.size.y_ppem == expected[0], height


@pytest.mark.parametrize("height,em", [(2, 2), (3, 2), (5, 4), (8, 7), (9, 7), (15, 12), (16, 13)])
def test_below_the_table_the_em_is_the_last_whose_cell_rounds_to_no_more(face, height, em):
    assert face.realize(Font(height=height, quality=3), (1, 1)).pixels_per_em == em
    higher = Fraction((em + 1) * (face.ascent + face.descent), face.units_per_em)
    assert higher >= height + Fraction(1, 2)


def test_a_scaled_cell_is_looked_up_in_whole_pixels(face):
    listed, missing = (face.realize(Font(height=height, quality=3), (1.5, 1.5)) for height in (15, 17))
    assert (listed.pixels_per_em, listed.ascent, listed.descent) == (20, 17, 6)
    # The line keeps the exact 25.5 pixels where the em is that of 26.
    assert (missing.pixels_per_em, missing.ascent, missing.descent) == (22, 19, 6)


@pytest.mark.parametrize("escapement", [900, 1800, 300])
def test_turned_text_takes_the_em_from_the_proportions(face, escapement):
    turned = face.realize(Font(height=23, quality=3, escapement=escapement), (1, 1))
    exact = face.em_height(23)
    assert float(exact) == pytest.approx(23 * face.units_per_em / (face.ascent + face.descent), abs=1e-4)
    assert turned.em_width == exact != face.realize(Font(height=23, quality=3), (1, 1)).em_width == 20


@pytest.mark.parametrize("height", [-19, 15, 30])
def test_missing_device_sizes_retain_linear_scaling(face, height):
    request = Font(height=height, quality=3)
    raster = face.realize(request, (1, 1))
    plain = FontFace((Path(__file__).resolve().parents[1] / "fonts/layout.ttf").read_bytes())
    expected = plain.realize(request, (1, 1))
    assert (raster.ascent, raster.descent) == (expected.ascent, expected.descent)
    assert raster.glyph("A", 1000) == expected.glyph("A", 1000)


def test_device_metrics_use_device_aspect_not_requested_glyph_width(face):
    request = Font(height=-24, quality=3)
    natural = face.realize(request, (1, 1))
    stretched = face.realize(replace(request, width=15), (1, 1))
    assert (natural.ascent, natural.descent) == (stretched.ascent, stretched.descent) == (23, 6)
    assert natural.glyph("A", 1000).advance != stretched.glyph("A", 1000).advance


@pytest.mark.parametrize("height,scale", [(-18, (1, 1)), (-9, (2, 2))])
def test_control_fallback_preserves_cell_then_links_at_replacement_em(face, height, scale):
    root = Path(__file__).resolve().parents[1] / "fonts"
    base = FontFace.from_path(root / "layout.ttf")
    link = FontFace.from_path(root / "encoding.ttf")
    fonts = FontCollection([base, face, link], fallbacks={base.family: (face.family, link.family)})
    run = fonts.realize(Font(height=height, quality=3), base, scale)
    assert run.primary.font.size.y_ppem == 18
    # The link's cell is as high as the base's em, and its own em 5/6 of that.
    assert run.fallbacks[0].font.size.y_ppem == 15
    assert run.control_fallback.primary.font.size.y_ppem == 17
    assert run.control_fallback.fallbacks[0].font.size.y_ppem == 17
    assert (run.ascent, run.descent) == (16, 5)


def test_cell_fitting_scales_both_axes_and_linking_preserves_em_aspect(face):
    root = Path(__file__).resolve().parents[1] / "fonts"
    base = FontFace.from_path(root / "layout.ttf")
    link = FontFace.from_path(root / "encoding.ttf")
    fonts = FontCollection([base, face, link], fallbacks={base.family: (face.family, link.family)})
    request = Font(height=-18, width=10, quality=3)
    run = fonts.realize(request, base, (1, 1))
    raw = run.control_fallback.primary
    linear_em = 21 * face.units_per_em / (face.ascent + face.descent)
    expected_width = 10 * face.units_per_em / face.average_width * 17 / linear_em
    assert raw.em_width == pytest.approx(expected_width)
    assert run.control_fallback.fallbacks[0].em_width == raw.em_width
