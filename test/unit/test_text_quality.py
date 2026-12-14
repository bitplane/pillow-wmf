"""Outline font-matching hints share the default smoothing policy."""

from dataclasses import replace
from pathlib import Path

import pytest
from PIL import ImageChops

from pillow_wmf import FontCollection, FontFace, RasterContext
from pillow_wmf.objects import EncodedText
from pillow_wmf.text_transform import scan_outline
from pillow_wmf.wmf.objects import Font

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("height,width,angle", [(-11, 0, 0), (24, 0, 0), (-24, 15, -27)])
def test_outline_default_draft_and_proof_share_layout(face, height, width, angle):
    layouts = []
    for quality in (0, 1, 2):
        dc = RasterContext(80, 40, fonts=FontCollection([face]))
        request = Font(height=height, width=width, escapement=angle, quality=quality, face_name=face.family.encode())
        dc.select_object(dc.create_font(request))
        dc.set_text_alignment(25)
        dc.move_to(4, 24)
        layout, _ = dc._prepare_text(dict(x=0, y=0, text=EncodedText(b"AB"), advances=(20, 20)))
        assert dc._state.text_state.font.quality == quality
        layouts.append(layout)
    assert layouts[0] == layouts[1] == layouts[2]


def test_outline_quality_retains_request_and_explicit_monochrome():
    face = FontFace.from_path(ROOT / "test/fonts/layout.ttf")
    request = Font(height=-24, quality=0)
    masks = []
    for quality in range(4):
        realized = face.realize(replace(request, quality=quality), (1, 1))
        assert realized.quality == quality
        glyph = realized.glyph("A", 10000)
        assert glyph.channels == (1 if quality == 3 else 3)
        masks.append(glyph)
    assert masks[0] == masks[1] == masks[2]


def test_outline_default_draft_and_proof_compose_identically(face):
    images = []
    for quality in (0, 1, 2):
        dc = RasterContext(24, 24, fonts=FontCollection([face]))
        dc.select_object(dc.create_font(Font(height=-16, quality=quality, face_name=face.family.encode())))
        dc.text_out(2, 2, b"A")
        images.append(dc.image.tobytes())
    assert images[0] == images[1] == images[2]


def test_explicit_grayscale_and_cleartype_masks():
    face = FontFace.from_path(ROOT / "test/fonts/layout.ttf")
    gray = face.at_size(24, quality=4).glyph("A", 10000)
    assert gray.channels == 1
    assert any(0 < coverage < 255 for coverage in gray.pixels)
    default = face.at_size(24, quality=0).glyph("A", 10000)
    assert face.at_size(24, quality=5).glyph("A", 10000) == default
    assert face.at_size(24, quality=6).glyph("A", 10000) == default


def test_grayscale_coverage_is_composited_not_thresholded():
    face = FontFace.from_path(ROOT / "test/fonts/layout.ttf")
    dc = RasterContext(80, 60, fonts=FontCollection([face]))
    dc.select_object(dc.create_font(Font(height=-24, quality=4, face_name=face.family.encode())))
    dc.set_background_mode(1)
    dc.text_out(10, 10, b"A")
    pixels = set(dc.image.get_flattened_data())
    assert any(0 < r < 255 and r == g == b for r, g, b in pixels)


@pytest.mark.parametrize("em", [11, 13, 16])
def test_smoothed_text_keeps_the_widths_of_text_that_is_not(em):
    face = FontFace.bundled_sans()
    widths = lambda quality, **options: [  # noqa: E731
        face.at_size(em, quality=quality, **options).glyph(character, 1 << 16).advance for character in "Hamburg Wux"
    ]
    plain, natural = widths(3), widths(6)
    assert all(widths(quality) == plain for quality in (0, 1, 2, 4, 5))
    assert natural != plain
    # Unequal scales have the widths that instructions do not change.
    assert widths(0, width=2 * em) == widths(6, width=2 * em)


def test_widths_of_smoothed_text_are_those_on_windows():
    """Measured there: "Blue text" at 16 pixels per em, in default quality and with natural widths."""
    face = FontFace.bundled_sans()
    for quality, width in ((0, 59), (6, 62)):
        font = face.at_size(16, quality=quality)
        assert sum(font.glyph(character, 1 << 16).advance for character in "Blue text") == width


def test_fonts_choose_the_sizes_that_are_smoothed_in_gray():
    plain, with_table = FontFace.from_path(ROOT / "test/fonts/layout.ttf"), FontFace.bundled_sans()
    assert with_table.grayscale_ranges == {8: 2, 17: 1, 65535: 3}
    for face in (plain, with_table):
        for em in (8, 9, 17, 18):
            glyph, unsmoothed = (face.at_size(em, quality=quality).glyph("A", 10000) for quality in (4, 3))
            assert (glyph.pixels == unsmoothed.pixels) == (9 <= em <= 17)


def test_clear_type_cells_reach_a_pixel_further():
    """Text in the colour of its background leaves just the cell."""
    cells = []
    for quality in (3, 5):
        dc = RasterContext(80, 40, fonts=FontCollection([FontFace.bundled_sans()]))
        dc.select_object(dc.create_font(Font(height=-16, quality=quality, face_name=b"Liberation Sans")))
        dc.set_background_color(0)
        dc.text_out(10, 5, b"Hm")
        cells.append(ImageChops.invert(dc.image.convert("L")).getbbox())
    (left, top, right, bottom), clear_type = cells
    assert clear_type == (left - 1, top, right + 1, bottom)


def test_monochrome_centres_on_an_internal_outline_follow_edge_ownership():
    # Both boxes have the same winding. Interior winding stays nonzero even
    # on the inner box, whose horizontal edges and vertices hit pixel centres.
    outer = [(0, 0), (320, 0), (320, 320), (0, 320)]
    inner = [(96, 96), (224, 96), (224, 224), (96, 224)]
    filled = {(x, y) for x in range(5) for y in range(5)}
    inner_edge = {(x, y) for x in range(1, 4) for y in range(1, 4) if (x, y) != (2, 2)}
    assert scan_outline([outer, inner], closed=True, dropout=False) == filled
    assert scan_outline([outer, inner], closed=False, dropout=False) == filled - inner_edge


def test_dropout_fills_a_narrow_edge_on_a_centre_line():
    # A bar 20/64 pixel wide, between pixel centres; its ends lie on row
    # centres. The column to its left lies outside the glyph bitmap.
    bar = [(40, 32), (60, 32), (60, 160), (40, 160)]
    assert scan_outline([bar], closed=True) == {(1, 0), (1, 1), (1, 2)}


def test_dropout_at_the_edges_of_a_mirrored_outline():
    """A thin bar from one row of centres to another has both rows only in the font's own orientation."""
    bar = [(70, 32), (90, 32), (90, 224), (70, 224)]
    assert scan_outline([bar], closed=True) == {(1, 0), (1, 1), (1, 2), (1, 3)}
    assert scan_outline([bar[::-1]], closed=False) == {(1, 1), (1, 2)}
    # A vertex that only touches a row counts in both.
    tip = [(70, 32), (90, 224), (50, 224)]
    assert (1, 0) in scan_outline([tip], closed=True) & scan_outline([tip[::-1]], closed=False)
