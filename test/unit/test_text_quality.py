"""Outline font-matching hints share the default smoothing policy."""

from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest
from PIL import ImageChops

from pillow_wmf import FontCollection, FontFace, RasterContext
from pillow_wmf.cleartype_programs import replaced
from pillow_wmf.face_metrics import ScaledWidths
from pillow_wmf.font_queries import GETINFO, REPLACEMENT, answering
from pillow_wmf.glyph import cleartype_end, cleartype_start
from pillow_wmf.objects import EncodedText
from pillow_wmf.outline_scan import scan_outline
from pillow_wmf.text import FontRun
from pillow_wmf.text_layout import TextAlignment
from pillow_wmf.text_placement import layout_text
from pillow_wmf.wmf.objects import Font

aligned = TextAlignment.read

ROOT = Path(__file__).resolve().parents[2]
LIBERATION_SANS = ROOT / "src/pillow_wmf/fonts/liberation/LiberationSans-Regular.ttf"


@pytest.mark.parametrize("height,width,angle", [(-11, 0, 0), (24, 0, 0), (-24, 15, -27)])
def test_outline_default_draft_and_proof_share_layout(face, height, width, angle):
    layouts = []
    for quality in (0, 1, 2):
        dc = RasterContext(80, 40, fonts=FontCollection([face]))
        request = Font(height=height, width=width, escapement=angle, quality=quality, face_name=face.family.encode())
        dc.select_object(dc.create_font(request))
        dc.set_text_alignment(25)
        dc.move_to(4, 24)
        layout, _ = dc.prepare_text(dict(x=0, y=0, text=EncodedText(b"AB"), advances=(20, 20)))
        assert dc._state.text_state.font.quality == quality
        layouts.append(layout)
    assert layouts[0] == layouts[1] == layouts[2]


def test_qualities_that_draw_alike_share_a_realized_font():
    face = FontFace.from_path(ROOT / "test/fonts/layout.ttf")
    request = Font(height=-24, quality=0)
    fonts = [face.realize(replace(request, quality=quality), (1, 1)) for quality in range(8)]
    assert [font.smoothing for font in fonts] == ["cleartype"] * 3 + [None, "gray"] + ["cleartype"] * 3
    assert [font.glyph("A", 10000).channels for font in fonts] == [3, 3, 3, 1, 1, 3, 3, 3]
    assert len({id(fonts[quality]) for quality in (0, 1, 2, 5, 7)}) == 1
    matrix = (Fraction(24, 1000), 0, 0, Fraction(-24, 1000))
    assert len({id(face.through(matrix, quality=quality)) for quality in (0, 1, 2, 5, 6, 7)}) == 1


def test_natural_widths_are_a_hinted_faces_own():
    """Only instructions can tell them from the widths of ClearType, so any other face has one font for both."""
    request = Font(height=-24, quality=5)
    for name, hinted in (("layout.ttf", False), ("layout-instructed.ttf", True)):
        face = FontFace.from_path(ROOT / "test/fonts" / name)
        plain, natural = (face.realize(replace(request, quality=quality), (1, 1)) for quality in (5, 6))
        assert (plain is not natural) == hinted, name
        assert natural.natural_widths == hinted, name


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


@pytest.mark.parametrize(
    ("em", "across", "widths"),
    [
        # C is longer with as many pixels per em across as down, D by the rasterizer's version less 30.
        (12, 12, [4, 4, 6, 16]),
        (12, 11.985, [4, 4, 6, 16]),  # The same in 1/65536 pixel to a font unit.
        (13, 13, [4, 4, 6, 16]),
        (13, 12.984, [4, 4, 4, 4]),
        (16, 15.98, [5, 5, 5, 5]),
        (13, 19.5, [6, 6, 6, 6]),
    ],
)
def test_instructions_decide_on_widths_only_if_scales_are_equal(em, across, widths):
    face = FontFace.from_path(ROOT / "test/fonts/state.ttf")
    for quality in (0, 3, 4, 5):
        font = face.at_size(em, width=across, quality=quality)
        assert [font.glyph(character, 1000).advance for character in "ABCD"] == widths


def test_instructions_learn_that_glyphs_are_stretched():
    """What the instructions make of the scales, for which GDI does not ask them."""
    face = FontFace.from_path(ROOT / "test/fonts/state.ttf")
    for across, widths in ((None, [4, 4, 6, 16]), (12.984, [12, 4, 6, 16])):
        font = replace(face.at_size(13, width=across), scaled_widths=None, _glyphs={})
        assert [font.glyph(character, 1000).advance for character in "ABCD"] == widths


def test_natural_widths_have_what_a_glyph_moves_across_itself():
    """Windows' widths. FreeType ignores every move across with ClearType, Windows only some."""
    font = FontFace.from_path(ROOT / "test/fonts/state.ttf").at_size(13, width=12.984, quality=6)
    assert [font.glyph(character, 1000).advance for character in "ABCD"] == [12, 4, 6, 16]


def test_tables_decide_on_widths_before_instructions():
    face = FontFace.from_path(ROOT / "test/fonts/state.ttf")
    a, b = (face.cmap[ord(character)] for character in "AC")
    # Without instructions C has 4 pixels at 13 pixels per em, and with them 6.
    for tables, across, expected in (
        (ScaledWidths(False, True, {}, {}), None, [4, 6]),
        (ScaledWidths(False, False, {}, {}), None, [4, 4]),  # ``head`` says that instructions do not matter.
        (ScaledWidths(False, True, {b: 13}, {}), None, [4, 4]),
        (ScaledWidths(False, True, {b: 14}, {}), None, [4, 6]),
        (ScaledWidths(False, True, {b: 13}, {13: {a: 9, b: 8}}), None, [9, 8]),
        (ScaledWidths(False, True, {b: 14}, {13: {a: 9, b: 8}}), 12.984, [4, 4]),
        (ScaledWidths(False, True, {b: 14}, {12: {a: 9, b: 8}}), None, [4, 6]),
    ):
        font = replace(face.at_size(13, width=across), scaled_widths=tables, _glyphs={})
        assert [font.glyph_index(index, 1000).advance for index in (a, b)] == expected


def test_fonts_with_a_vdmx_table_make_nearly_equal_scales_equal():
    face = FontFace.from_path(ROOT / "test/fonts/state.ttf")

    def scales(size, width):
        return face._scales(face._sized(size, None, width, 3, 0, False, False))

    assert face.average_width == 640 and scales(13, 12.984)[0] != scales(13, 12.984)[1]
    face.rounds_scales = True
    whole = scales(13, None)
    assert scales(13, 12.984) == whole and scales(13.2, 13.1) == whole
    # From half a pixel for the average character, scales keep their proportion.
    across, down = scales(13, 16)
    assert down == whole[1] and across == face._per_unit(16)
    across, down = scales(12.8, 16)
    assert down == whole[1] and abs(across / down - 16 / 12.8) < 1e-2


@pytest.mark.parametrize(
    ("scale", "position", "cell"),
    [
        (Fraction(3, 2), Fraction(57, 2), 8),  # 4 2/3 units become 5, of 7 1/2 pixels
        (Fraction(7021, 10000), 21 + Fraction(7021, 1000), 7),  # 10 units of 7.021 pixels: 7 in 28.4
    ],
)
def test_text_under_unequal_scales_ends_on_a_logical_unit(scale, position, cell):
    font = FontFace.from_path(ROOT / "test/fonts/state.ttf").at_size(11.25, width=22.5)
    layout = layout_text(
        FontRun(font), "A", 21, 0, aligned(1), (), opaque=True, max_pixels=1000, scale=scale, device_run=True
    )
    assert font.glyph("A", 1000).advance == 7 and layout.position[0] == position
    xs = [x for x, _ in layout.background]
    assert (min(xs), max(xs)) == (21, 21 + cell)


def test_state_font_is_reproducible(load_script):
    script = load_script("state_font.py")
    assert script["font_bytes"]() == script["FONT_PATH"].read_bytes()


def test_fonts_turn_their_instructions_off_when_stretched():
    """Measured on Windows: H, m and u at 14 and 16 pixels per em, with a horizontal scale of 0.99877."""
    face = FontFace.bundled_sans()
    for em, square, stretched in ((14, [9, 11, 8], [10, 12, 8]), (16, [11, 13, 8], [12, 13, 9])):
        for across, widths in ((None, square), (em * 0.99877, stretched)):
            font = face.at_size(em, width=across, quality=0)
            assert [font.glyph(character, 1 << 16).advance for character in "Hmu"] == widths


def test_numbers_like_getinfo_stay_in_programs():
    # PUSHB[2], NPUSHB, PUSHW[1] and NPUSHW with 0x88 as data, and one GETINFO after each.
    parts = b"\xb1\x88\x88", b"\x40\x03\x88\x88\x88", b"\xb8\x88\x88", b"\x41\x01\x88\x88"
    program = b"".join(part + b"\x88" for part in parts)
    others = {GETINFO: REPLACEMENT}
    assert replaced(program, others) == b"".join(part + bytes([REPLACEMENT]) for part in parts)
    assert replaced(b"\x40", others) == b"\x40"
    assert answering((ROOT / "test/fonts/layout.ttf").read_bytes(), stretched=True) is None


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


@pytest.mark.parametrize("escapement", [0, 900, 1800, 2700])
def test_clear_type_cells_are_wider_on_both_sides(escapement):
    """Text in the colour of its background leaves just the cell. It grows sideways whichever way the text runs."""
    cells = []
    for quality in (3, 5):
        dc = RasterContext(80, 80, fonts=FontCollection([FontFace.bundled_sans()]))
        dc.select_object(
            dc.create_font(Font(height=-16, quality=quality, escapement=escapement, face_name=b"Liberation Sans"))
        )
        dc.set_background_color(0)
        dc.text_out(40, 40, b"Hm")
        cells.append(ImageChops.invert(dc.image.convert("L")).getbbox())
    (left, top, right, bottom), clear_type = cells
    assert clear_type == (left - 1, top, right + 1, bottom)


@pytest.mark.parametrize(
    "right,end", [(4, 4), (Fraction(4 * 64 + 5, 64), 4), (Fraction(4 * 64 + 6, 64), 5), (Fraction(5 * 64 + 6, 64), 6)]
)
def test_clear_type_samples_cover_ink_six_64ths_past_a_pixel_edge(right, end):
    """Six samples a pixel at their centres: ink 5/64 past an edge covers none, 6/64 covers one."""
    assert cleartype_end(right) == end


@pytest.mark.parametrize("left,start", [(0, 0), (Fraction(-5, 64), 0), (Fraction(-6, 64), -1), (Fraction(-70, 64), -2)])
def test_clear_type_samples_cover_ink_six_64ths_before_a_pixel_edge(left, start):
    """Ink that starts before an edge covers a sample of the pixel before it from 6/64 on, as at its end."""
    assert cleartype_start(left) == start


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


def test_bold_loses_a_thin_stroke_that_belongs_beyond_the_plain_letter():
    box = [(0, 0), (70, 0), (70, 64), (0, 64)]
    stroke = [(130, 0), (150, 0), (150, 64), (130, 64)]
    assert scan_outline([box, stroke], closed=True, smart=True) == {(0, 0), (1, 0)}
    assert scan_outline([box, stroke], closed=True, smart=True, room=(1, 0)) == {(0, 0)}
    # One nearer to the last column stays.
    stroke = [(100, 0), (120, 0), (120, 64), (100, 64)]
    assert scan_outline([box, stroke], closed=True, smart=True, room=(1, 0)) == {(0, 0), (1, 0)}
    # And the same on the other three sides, if bold widens the letter that way.
    for turn in (lambda x, y: (-x, y), lambda x, y: (y, x), lambda x, y: (y, -x)):
        turned = [[turn(*point) for point in contour] for contour in (box, [(130, 0), (150, 0), (150, 64), (130, 64)])]
        way = turn(1, 0)
        kept, lost, other = (
            scan_outline(turned, closed=True, smart=True, room=room) for room in ((0, 0), way, (-way[0], -way[1]))
        )
        assert len(kept) == 2 and len(lost) == 1 and kept == other


def test_a_thin_stroke_is_placed_from_where_its_edges_start():
    """The left edge crosses the row's centre at 116.5, which goes to 117 on the way down and to 116 on the way up."""
    stroke = [(116, 0), (117, 64), (140, 64), (140, 0)]
    sides = [[(x, 0), (x + 64, 0), (x + 64, 64), (x, 64)] for x in (0, 192)]
    assert scan_outline([stroke, *sides], closed=True, smart=True) == {(0, 0), (2, 0), (3, 0)}
    assert scan_outline([stroke[::-1], *sides], closed=True, smart=True) == {(0, 0), (1, 0), (3, 0)}


def _inked(face, em, character, **style):
    """The pixels of a glyph and their levels."""
    glyph = face.at_size(em, **style).glyph(character, 1 << 16)
    (left, top), width = glyph.bearing, glyph.size[0]
    return {(left + at % width, top + at // width): value for at, value in enumerate(glyph.pixels) if value}


@pytest.mark.parametrize("italic", [False, True])
@pytest.mark.parametrize("em", [8, 9, 11, 14, 20, 40])
def test_bold_repeats_the_pixels_of_a_plain_letter(em, italic):
    face = FontFace.from_path(LIBERATION_SANS)
    for character in "HEaosg":
        plain, bold = (
            _inked(face, em, character, quality=3, synthetic_bold=bold, synthetic_italic=italic).keys()
            for bold in (False, True)
        )
        assert bold == plain | {(x + 1, y) for x, y in plain}


@pytest.mark.parametrize("em, drawn, up", [(50, 50, 0), (51, 50, 1), (52, 51, 1), (101, 99, 2)])
@pytest.mark.parametrize("quality", [3, 4])
def test_bold_letters_above_50_pixels_are_smaller_ones_smeared(em, drawn, up, quality):
    face = FontFace.from_path(LIBERATION_SANS)
    for character in "HEaogk":
        (left, top, right, bottom), bold = (
            (min(xs), min(ys), max(xs), max(ys))
            for xs, ys in (
                zip(*_inked(face, size, character, quality=quality, synthetic_bold=thick), strict=True)
                for size, thick in ((drawn, False), (em, True))
            )
        )
        assert bold == (left, top - up, right + up + 1, bottom)


@pytest.mark.parametrize(
    "em, character, up, thirds", [(51, "n", 15, 82), (80, "r", 15, 44), (90, "a", 20, 134), (100, "e", 30, 156)]
)
def test_large_bold_letters_are_as_narrow_as_windows_draws_them(em, character, up, thirds):
    """Where the ink ends in a row above the baseline of Windows' pictures, in thirds of a pixel."""
    dc = RasterContext(80, 1, fonts=FontCollection([FontFace.from_path(LIBERATION_SANS)]))
    dc.select_object(dc.create_font(Font(height=-em, weight=700, quality=5, face_name=b"Liberation Sans")))
    dc.set_text_alignment(24)
    dc.ext_text_out(0, up, EncodedText(character.encode()))
    assert len(dc.image.convert("RGB").tobytes().rstrip(b"\xff")) == thirds
