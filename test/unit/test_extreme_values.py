"""Values at the ends of their ranges draw as GDI does, or fail in a documented way, at a bounded cost."""

import math
import random
import struct
from dataclasses import replace
from fractions import Fraction
from functools import reduce
from io import BytesIO
from operator import and_, or_
from pathlib import Path

import pytest
from PIL import Image

import pillow_wmf
from pillow_wmf import (
    Font,
    FontCollection,
    FontFace,
    Limits,
    RasterContext,
    Recorder,
    ResourceLimitError,
    raster_paint,
    render,
)
from pillow_wmf.bitmap import RGBBitmap, bitfield_color, read_dib
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.blit import SampleReducer, StretchAxis, clipped_samples
from pillow_wmf.embolden import postscript_repeats
from pillow_wmf.emf import Header, Metafile, UnknownRecord, fixed
from pillow_wmf.emf.dib import Fails, complete_dib
from pillow_wmf.emf.recorder import Recorder as EMFRecorder
from pillow_wmf.emf.transform import PlaybackTransform
from pillow_wmf.font_scaler import scaler
from pillow_wmf.gdi_math import ArcEnd, angle_arc
from pillow_wmf.geometry import coverage_spans
from pillow_wmf.gradient import triangle_rows
from pillow_wmf.halftone import HalftoneReduction
from pillow_wmf.mapping import Mapping, rounded
from pillow_wmf.mapping import fixed as to_fixed
from pillow_wmf.numeric import float32
from pillow_wmf.objects import BitmapData, FontRequest, PaletteEntries, RegionGeometry, UnicodeText
from pillow_wmf.playback import DrawingError
from pillow_wmf.raster_paint import RasterPainter
from pillow_wmf.stroke import realize_transformed_pen, wrapped_frame
from pillow_wmf.text_math import glyph_rotation
from pillow_wmf.text_transform import escapement_unit
from pillow_wmf.transformed_font import (
    TransformedFont,
    device_box,
    fills_outlines,
    font_transform,
    matrix_column,
    realizes,
    realizes_bitmap,
    unit_vector,
)

NAN, INF = float("nan"), float("inf")
LEAST, MOST = -(2**31), 2**31 - 1
WHITE = (255, 255, 255)
IDENTITY = (1, 0, 0, 1, 0, 0)
UNIT_FRAME = (0, 0, 3388, 3383)
FACE = b"Pillow WMF Test".ljust(32, b"\0")
LAYOUT = Path(__file__).resolve().parents[1] / "fonts/layout.ttf"


@pytest.fixture(scope="module")
def fonts():
    return FontCollection([FontFace.from_path(LAYOUT)])


def ink(dc):
    image = dc.image
    return {(x, y) for y in range(image.height) for x in range(image.width) if image.getpixel((x, y)) != WHITE}


def advanced(*transform, size=32, fonts=None):
    dc = RasterContext(size, size, trace_calls=False, fonts=fonts)
    dc.set_graphics_mode(2)
    dc.set_world_transform(*map(float, transform))
    return dc


def dib(width, height, depth, bits, *, compression=0, size=0, colors=(), planes=1, masks=b""):
    header = struct.pack("<IiiHHIIiiII", 40, width, height, planes, depth, compression, size, 0, 0, len(colors), 0)
    return BitmapData("dib", header + masks + b"".join(struct.pack("<I", color) for color in colors) + bits)


# Arithmetic


def test_conversions_gdi_cannot_make_leave_zero():
    assert float32(1e300) == INF and float32(-(10**400)) == -INF
    assert math.isnan(float32(NAN))
    assert [to_fixed(value) for value in (NAN, INF, -INF, 2.0**28, -(2.0**28))] == [0] * 5
    assert to_fixed(2.0**27) == 2**31
    assert rounded(NAN) == rounded(INF) == 0


@pytest.mark.parametrize("world", [(1e8, 0.0, 0.0, 1.0, 3.0, 0.0), (1e8, 1.0, 0.0, 1.0, 3.0, 0.0)])
def test_a_coordinate_too_large_keeps_the_last_one_converted(world):
    mapping = Mapping(mode=1, window_extent=(1, 1), viewport_extent=(1, 1), graphics_mode=2, world=world)
    xs = [x for x, _ in mapping.fixed_points([(9, 1), (1, 1), (9, 2), (0, 3), (-9, 4)])]
    assert xs == [48, 1600000048, 1600000048, 48, 48]
    # A figure opens with a move, which converts its first point alone.
    dc = advanced(*world)
    points = [(1, 1), (9, 1), (1, 1), (9, 1)]
    assert [x for x, _ in dc._mapped_path(points)] == [1600000048, 48, 1600000048, 1600000048]
    assert [x for x, _ in dc._mapped_path(points, opened=False)] == [1600000048] * 4
    # A solid cosmetic pen's polylines have a call of their own, where it counts as zero.
    assert [x for x, _ in dc._mapped_path(points, polyline=True)] == [1600000048, 48] * 2
    dc.select_object(dc.create_pen(1, 0, 0))
    assert [x for x, _ in dc._mapped_path(points, polyline=True)] == [1600000048, 48, 1600000048, 1600000048]


def test_poly_draw_converts_lines_that_follow_each_other_together():
    dc = advanced(1e8, 0, 0, 1, 3, 0)
    places = dc._poly_draw_places([(1, 1), (9, 1), (1, 1), (9, 1), (9, 1)], bytes((6, 2, 2, 3, 2)))
    assert [x for x, _ in places] == [1600000048, 48, 1600000048, 1600000048, 48]


@pytest.mark.parametrize("style", [0x100, 0x2200, 0x201])  # Square caps, mitres and dashes.
def test_a_pen_that_measures_world_units_draws_no_line_where_the_transform_has_no_inverse(style):
    def drawn(style, *calls):
        dc = advanced(1, 0, 0, 1, 0, 0)
        dc.select_object(dc.ext_create_pen(0x10000 | style, 3, 255))
        dc.select_object(dc.create_brush(0, 0, 0))
        dc.begin_path()
        dc.polyline(((3, 3), (12, 5), (5, 12)))
        dc.end_path()
        dc.set_world_transform(1, 0, 0, 1e-10, 0, 9)
        for call in calls:
            getattr(dc, call)()
        return dc.image.tobytes()

    assert drawn(style, "stroke_path") == drawn(style)
    assert drawn(0x200, "stroke_path") != drawn(0x200)  # With round joins and flat caps nothing is measured.
    fill = drawn(style, "fill_path")
    assert fill != drawn(style)
    assert drawn(style, "stroke_and_fill_path") == fill
    assert drawn(style, "widen_path", "fill_path") == fill


@pytest.mark.parametrize("dx", [0, 0.5])  # GDI draws polylines in whole pixels in a way of their own.
@pytest.mark.parametrize("call", ["poly_polyline", "poly_draw", "stroke_path"])
def test_the_gaps_of_a_style_lie_beneath_the_marks_of_all_figures_of_a_call(call, dx):
    red, figures = (255, 0, 0), (((2, 8), (30, 8)), ((9, 4), (9, 30)))

    def marks(*figures):
        dc = advanced(1, 0, 0, 1, dx, 0)
        dc.set_background_mode(2)
        dc.set_background_color(0x00FF00)
        dc.select_object(dc.create_pen(2, 0, 255))
        if call == "poly_polyline":
            dc.poly_polyline(figures)
        elif call == "poly_draw":
            dc.poly_draw(sum(figures, ()), bytes((6, 2) * len(figures)))
        else:
            dc.begin_path()
            for figure in figures:
                dc.polyline(figure)
            dc.end_path()
            dc.stroke_path()
        size = range(dc.image.width), range(dc.image.height)
        return {(x, y) for x in size[0] for y in size[1] if dc.image.getpixel((x, y)) == red}

    first, second = marks(figures[0]), marks(figures[1])
    assert {(9, 8), (10, 8)} <= first - second  # A mark crosses a gap.
    assert marks(*figures) == marks(*figures[::-1]) == first | second


def test_a_coordinate_is_converted_also_where_the_other_one_is_too_large():
    def xs(world, *ys):
        mapping = Mapping(mode=1, window_extent=(1, 1), viewport_extent=(1, 1), graphics_mode=2, world=world)
        return mapping.fixed_points([(2, y) for y in ys])

    turned, sheared = (1.0, 0.5, 2.0**-20, 1.0, 0.0, 0.0), (1.0, 0.5, 0.0, 1.0, 0.0, 0.0)
    assert xs(turned, 2**28 - 1) == [(4128, 0)]  # Just 2^28 pixels.
    assert xs(turned, 2**28 + 64) == [(4128, 0)]
    assert xs(sheared, 2**28 + 64) == [(32, 0)]


def test_page_scales_come_from_the_viewport_extent_in_wrapped_sixteenths():
    def scale(viewport, window=1):
        return Mapping(window_extent=(window, 1), viewport_extent=(viewport, 1)).linear_scale[0]

    assert scale(2**27 - 1) == 2**27 - 1
    assert scale(2**27) == -(2**27)
    assert scale(2**28) == 0
    assert scale(2**28 + 3) == 3
    assert scale(MOST, MOST) == 1  # Equal extents are a unit scale.


# Transforms


@pytest.mark.parametrize("scale", [NAN, INF, -INF, 1e30])
def test_figures_collapse_onto_the_translation_where_no_product_converts(scale):
    dc = advanced(scale, 0, 0, 1, 5, 0)
    dc.rectangle(3, 3, 12, 11)
    assert ink(dc) == {(5, y) for y in range(3, 12)}


@pytest.mark.parametrize("transform", [(NAN,) * 6, (1, NAN, 0, 1, 0, 0), (INF, INF, -INF, INF, 0, 0), (3e38,) * 6])
def test_every_kind_of_drawing_survives_a_transform_that_is_not_finite(transform, fonts):
    dc = advanced(1, 0, 0, 1, 0, 0, fonts=fonts)
    dc.mapping.world = tuple(map(float32, transform))
    dc.select_object(dc.create_font(FontRequest(-12, quality=3, face_name=FACE)))
    for width, style in ((0, 1), (5, 0), (5, 6)):
        dc.select_object(dc.create_pen(style, width, 255))
        dc.rectangle(2, 2, 20, 20)
        dc.ellipse(2, 2, 20, 20)
        dc.round_rect(2, 2, 20, 20, 5, 5)
        dc.pie(2, 2, 20, 20, 2, 2, 20, 4)
        dc.polygon(((2, 2), (20, 3), (4, 20)))
        dc.move_to(1, 1)
        dc.line_to(20, 20)
        dc.angle_arc(9, 9, 5, 10.0, 100.0)
        dc.arc_to(2, 2, 20, 20, 2, 2, 20, 4)
    dc.ext_text_out(2, 12, UnicodeText("AB"), 0, None)
    dc.gradient_fill(2, ((0, 0, 1, 2, 3, 0), (9, 1, 4, 5, 6, 0), (3, 9, 7, 8, 9, 0)), ((0, 1, 2),))
    dc.stretch_dib(0, 0, 9, 9, 0, 0, 1, 1, 0xCC0020, 0, dib(1, 1, 24, bytes(4)))
    dc.intersect_clip_rect(1, 1, 9, 9)
    dc.offset_clip_region(3, 3)
    assert dc.get_clip_box() is None or len(dc.get_clip_box()) == 4


# Text


def draw_text(fonts, height, *, size=16, at=(0, 0), opaque=None, characters="A", transform=None, **font):
    dc = RasterContext(size, size, trace_calls=False, fonts=fonts)
    if transform:
        dc.set_graphics_mode(2)
        dc.set_world_transform(*map(float, transform))
    dc.select_object(dc.create_font(FontRequest(height, quality=font.pop("quality", 3), face_name=FACE, **font)))
    dc.set_text_alignment(24)
    dc.set_background_mode(1)
    dc.set_background_color(0x00FF00)
    dc.ext_text_out(*at, UnicodeText(characters), 2 if opaque else 0, opaque)
    return dc


def test_the_font_driver_holds_scales_in_16_16():
    box = (0, 0, 1000, 1000)
    assert realizes(box, (32767.9, 0, 0, -0.5))
    assert not realizes(box, (32768.0, 0, 0, -0.5))
    assert not realizes(box, (NAN, 0, 0, -1))
    assert not realizes(box, (1.0, 0, 0, 2**-17))
    assert realizes(box, (1.0, 0, 0, 2**-16))
    assert not realizes(box, (190.0, 0, 0, 190.0))  # A bitmap of 2**35 pixels or more.
    assert not fills_outlines(device_box(box, (1.6, 0, 0, 0.8)), None)
    assert fills_outlines(device_box(box, (0.1, 0, 0, 0.801)), None)
    assert fills_outlines(device_box(box, (1.601, 0, 0, 0.1)), None)
    assert fills_outlines(device_box(box, (0.1, 0, 0, 0.401)), "cleartype")


@pytest.mark.parametrize("height", [MOST, LEAST, -400_000_000])
def test_text_in_a_font_gdi_cannot_realize_draws_nothing(fonts, height):
    assert not ink(draw_text(fonts, height, opaque=(2, 2, 9, 9)))
    assert ink(draw_text(fonts, -12, opaque=(2, 2, 9, 9), at=(3, 9)))
    for scale in (NAN, INF, 1e30, 1e-30):
        assert not ink(draw_text(fonts, -12, transform=(scale, 0, 0, 1, 0, 0), at=(3, 9)))
        assert not ink(draw_text(fonts, -12, transform=(1, scale, 0, 1, 0, 0), at=(3, 9))) or scale == 1e-30


@pytest.mark.parametrize("scales", [(NAN, 1.0), (1.0, NAN), (INF, 1.0), (1.0, INF), (1e-30, 1.0), (1e30, 1.0)])
def test_text_records_with_unusable_font_scales_draw_nothing(fonts, scales):
    dc = draw_text(fonts, -12, transform=(1, 0, 0, 1, 0, 0), characters="")
    dc.set_font_xform(*scales)
    dc.ext_text_out(3, 9, UnicodeText("A"), 0, None)
    assert not ink(dc)
    dc.set_font_xform(1.0, 1.0)
    dc.ext_text_out(3, 9, UnicodeText("A"), 0, None)
    assert ink(dc)


@pytest.mark.parametrize("em", [900, 1000, 4000, 32_000])
@pytest.mark.parametrize("transform", [None, (-1, 0, 0, 1, 0, 0)])
@pytest.mark.parametrize("quality", [3, 5])
def test_glyphs_of_any_size_fill_their_outline_where_it_shows(fonts, em, transform, quality):
    # The face's A is an L: filled left of x 250 and below y 200 on a 1000 unit em.
    # A mirrored one lies left of its origin, at negative logical positions.
    at = (-8 - em // 4 if transform else 8 - em // 4, 8 + em // 5)
    dc = draw_text(fonts, -em, at=at, transform=transform, quality=quality)
    columns = range(8) if transform is None else range(8, 16)
    expected = {(x, y) for x in range(16) for y in range(16) if x in columns or y >= 8}
    assert ink(dc) == expected


def test_the_font_drivers_em_wraps_at_32768_pixels(fonts):
    def corner(em, turned=False):
        return scaler((0, -em, -em, 0) if turned else (em, 0, 0, -em), 1000)(250, 200)

    assert corner(32) == (8000 * 64, -6400 * 64)
    assert scaler((65.536, 0, 0, -65.536), 1000) is None  # Nothing is left of it.
    # 33000 pixels wrap to -32536, which turns the glyph half round.
    assert corner(33) == (-8134 * 64, 416461) and corner(70)[0] == 1116 * 64
    assert corner(33, turned=True) == (416461, 8134 * 64)
    # The font is realized all the same, so its background shows.
    dc = draw_text(fonts, -40_000, at=(8 - 10_000, 8 + 8000), opaque=(3, 3, 13, 13))
    assert ink(dc) == {(x, y) for x in range(3, 13) for y in range(3, 13)}


@pytest.mark.parametrize(("across", "left"), [(2, 0), (10, -2), (40, 0)])
def test_a_squeezed_glyph_past_the_wrap_starts_its_black_box_where_the_wrapped_em_turns_it(across, left):
    """At 100000 pixels the em wraps to -31072, which turns the glyph half round: A, from 50 to 550 of a 1000
    unit em, lies left of its origin, cut to the font's box, which starts 2 pixels left of the head box."""
    face = FontFace.from_path(Path(__file__).resolve().parents[1] / "fonts/broken/intact.ttf")
    assert face.at_size(100_000, width=across).glyph("A", 1).first_column == left


@pytest.mark.parametrize(("em", "corner", "drawn"), [(33_000, (-6884, 7825), False), (43_000, (-4770, 5422), True)])
def test_a_turned_glyph_shows_within_the_bounds_of_its_cell(fonts, em, corner, drawn):
    """The wrapped em turns the glyph half round, towards the cell's far corner and past it."""
    dc = draw_text(fonts, -em, characters="", escapement=100, transform=(1, 0, 0, 1, 1, 0))
    dc.set_font_xform(1.0, 1.0)
    dc.ext_text_out(8 - corner[0], 8 - corner[1], UnicodeText("A"), 0, None)
    assert bool(ink(dc)) == drawn


def scaled_record(fonts, scales, alignment=24, characters="A"):
    dc = draw_text(fonts, -12, characters="", size=64, transform=(1, 0, 0, 1, 0, 0))
    dc.set_text_alignment(alignment)
    dc.set_font_xform(*scales)
    dc.ext_text_out(8, 32, UnicodeText(characters), 0, None)
    return ink(dc)


def test_text_records_stretch_by_scales_however_small(fonts):
    """Charts store whole numbers there, whose bits are floats that only just differ from zero."""

    def bits(value):
        return struct.unpack("<f", struct.pack("<I", value))[0]

    plain = scaled_record(fonts, (1.0, 1.0))
    assert scaled_record(fonts, (bits(2540), bits(4572))) == scaled_record(fonts, (1.0, 1.8)) != plain
    assert scaled_record(fonts, (bits(2540), bits(2540))) == plain
    # The font's own scale times these leaves nothing of a float.
    assert not scaled_record(fonts, (bits(10), bits(18)))
    # Only zero leaves the page's scales in force.
    for zero in (0.0, -0.0):
        assert scaled_record(fonts, (zero, 5.0)) == scaled_record(fonts, (5.0, zero)) == plain


@pytest.mark.parametrize("alignment", [0, 8, 24])
def test_an_upended_record_has_its_baseline_across_the_reference_point(fonts, alignment):
    upright, upended = (scaled_record(fonts, (1.0, scale), alignment) for scale in (1.0, -1.0))
    # A stands on the baseline, or hangs from it, cut to the cells of its run.
    assert min(y for _, y in upended) == 63 - max(y for _, y in upright)


def test_a_record_turns_by_the_signs_of_its_font_scales(fonts):
    def ends(scales):
        dc = draw_text(fonts, -12, characters="", size=64, escapement=300, transform=(1, 0, 0, -1, 0, 64))
        dc.set_font_xform(*scales)
        dc.ext_text_out(8, 32, UnicodeText("AAAA"), 0, None)
        points = sorted(ink(dc))
        return points[0][1], points[-1][1]

    start, end = ends((1.0, -1.0))
    assert end > start
    start, end = ends((1.0, 1.0))
    assert end < start


def test_glyphs_past_the_pixel_limit_are_not_scanned(monkeypatch):
    monkeypatch.setattr("pillow_wmf.outline_font.scan_outline", lambda *a, **k: pytest.fail("scanned"))
    face = FontFace.from_path(LAYOUT)
    font = TransformedFont(face.data, 0, (20, 1, 1, -20), 1000, 800, 200, face.design_advances)
    with pytest.raises(ResourceLimitError):
        font.glyph(face.cmap[ord("A")], 1 << 20)


def test_turned_glyphs_are_as_small_as_the_sine_table_makes_them():
    sine, cosine = glyph_rotation(100)
    assert 0.0002 < 1 - math.hypot(sine, cosine) < 0.0003
    assert glyph_rotation(900) == (1, 0) and glyph_rotation(-900) == (-1, 0)


def test_compatible_text_ignores_a_width_far_beyond_its_height(fonts):
    natural, stretched = (ink(draw_text(fonts, -12, at=(3, 12), width=width)) for width in (0, 60))
    assert natural and natural != stretched
    # The average width is 5.5 pixels, which round to 6.
    assert ink(draw_text(fonts, -12, at=(3, 12), width=6 * 256)) == natural
    assert ink(draw_text(fonts, -12, at=(3, 12), width=6 * 256 - 1)) != natural
    advanced_mode = [ink(draw_text(fonts, -12, at=(3, 12), width=width, transform=IDENTITY)) for width in (0, 6 * 256)]
    assert advanced_mode[0] == natural != advanced_mode[1]


@pytest.mark.parametrize(("world", "scales"), [((1, 1), (1, 1)), ((1, -1), (1, -1)), ((-1, 1), (1, 1))])
def test_font_scales_reflect_glyphs_within_the_cells_of_their_run(fonts, world, scales):
    def drawn(scales, characters="A"):
        dc = draw_text(fonts, -12, characters="", transform=(world[0], 0, 0, world[1], 16, 16), size=40)
        dc.set_font_xform(*map(float, scales))
        dc.ext_text_out(0, 0, UnicodeText(characters), 0, None)
        return ink(dc)

    upright = drawn(scales)
    tall = [y for x, y in upright if sum(column == x for column, _ in upright) > 2]
    assert min(tall) < 16 and max(y for _, y in upright) <= 16
    if world == (1, 1):
        # Mirrored, a glyph lies before its origin, outside the run; the next one lies in the first one's cell.
        assert not drawn((-1, 1))
        assert 0 < len(drawn((-1, 1), "AA")) <= len(upright)
        assert all(y >= 16 for _, y in drawn((1, -1)))


@pytest.mark.parametrize("name", ["layout.ttf", "cff.otf", "liberation"])
@pytest.mark.parametrize("font", [{}, {"escapement": 300}, {"synthetic_bold": True, "synthetic_italic": True}])
def test_outlines_agree_with_bitmaps_on_either_side_of_the_size_that_chooses(name, font):
    path = LAYOUT.with_name(name)
    if name == "liberation":
        path = Path(pillow_wmf.__file__).parent / "fonts/liberation/LiberationSans-Regular.ttf"
    face = FontFace.from_path(path)
    # Simulated bold repeats the bitmaps of PostScript outlines so many times, and leaves the outlines alone.
    repeats = postscript_repeats(300) if font.get("synthetic_bold") and not face.truetype else 0
    for character in "AB":
        bitmap, outline = (face.at_size(em, **font).glyph(character, 1 << 24) for em in (300, 1000))
        assert bitmap.outline is None and outline.outline and not outline.pixels
        assert abs(outline.advance * 0.3 - bitmap.advance) < 2
        # The bitmap may be larger than its ink.
        left, top, right, bottom = Image.frombytes("L", bitmap.size, bitmap.pixels).getbbox()
        x, y = outline.bearing
        corners = bitmap.bearing[0] + left, bitmap.bearing[1] + top, right - left - repeats, bottom - top
        assert corners == pytest.approx([value * 0.3 for value in (x, y, *outline.size)], abs=8)
        polygons = [[(px - 16 * x, py - 16 * y) for px, py in polygon] for polygon in outline.outline]
        area = sum(end - start for _, start, end in coverage_spans(polygons, 0, 0, *outline.size, fill_mode=2))
        growth = area * 0.09 / sum(map(bool, bitmap.pixels))
        # The outline driver emboldens by a share of the em, and bitmaps by whole pixels, a little more.
        if repeats:
            assert 0.8 < growth < 0.97
        else:
            assert (0.9 < growth < 1) if font.get("synthetic_bold") else growth == pytest.approx(1, abs=0.01)


def test_stacked_copies_of_a_large_glyph_draw_once(fonts, monkeypatch):
    filled = []
    monkeypatch.setattr(RasterPainter, "text_contours", lambda self, *a, **k: filled.append(a))
    dc = draw_text(fonts, -5000, characters="")
    dc.ext_text_out(0, 9, UnicodeText("A" * 500), 0, None, (0,) * 500)
    assert len(filled) == 1


FONTS = Path(__file__).resolve().parents[1] / "fonts"


def faces(*names):
    collection = []
    for name in names:
        path = FONTS / name
        collection += BitmapFontFace.from_path(path) if path.suffix == ".fon" else [FontFace.from_path(path)]
    return FontCollection([*collection, FontFace.bundled_sans()])


def face_text(
    collection, face, height, characters, *, transform=None, options=2, charset=0, page=None, at=(2, 12), escapement=0
):
    dc = RasterContext(16, 16, trace_calls=False, fonts=collection)
    if page:
        dc.set_map_mode(8)
        dc.set_window_extent(*page[0])
        dc.set_viewport_extent(*page[1])
    if transform:
        dc.set_graphics_mode(2)
        dc.set_world_transform(*map(float, transform))
    request = FontRequest(height, escapement=escapement, quality=3, charset=charset, face_name=face)
    dc.select_object(dc.create_font(request))
    dc.set_text_alignment(24)
    dc.set_background_color(0x00FFFF)
    dc.ext_text_out(*at, UnicodeText(characters), options, (3, 3, 13, 13))
    return dc


def test_the_issue_294_file_plays():
    """A shear at float32's range ahead of text in a raster face that an outline face stands in for."""
    data = bytearray((Path(__file__).resolve().parents[1] / "compatibility/emf/emf-font-paired.emf").read_bytes())
    data[825], data[827], data[829] = 0x6C, 0x7F, 0x01
    assert struct.unpack_from("<6f", data, 816)[2] > 1e38
    collection = faces("raster.fon")
    assert render(bytes(data), (128, 128), fonts=collection).getbbox()


@pytest.mark.parametrize(
    "transform", [(-1, 0, 1.7e38, -1.00003, 12, 12), (1, 1e30, 0, 1, 0, 0), (-3e38, 0, 0, 3e38, 0, 0)]
)
def test_an_outline_face_standing_in_for_a_raster_one_is_realized_or_draws_nothing(transform):
    collection = faces("raster.fon")
    assert not ink(face_text(collection, "Pillow WMF Raster", 11, "AB", transform=transform))
    # Where it can be realized, it draws.
    assert ink(face_text(collection, "Pillow WMF Raster", 11, "AB", transform=(1, 0.3, 0, 1, 0, 0)))


def test_raster_widths_too_large_to_convert_back_to_the_page_play():
    """The language pack's widths under a vanishing scale overflow float32 on the way back to the page."""
    collection = faces("bidi-raster.fon")
    tiny = (1e-38, 0, 0, 1e-38, 8, 8)
    face_text(collection, "Pillow WMF Bidi Raster", 14, "A(\u05d0", transform=tiny, options=0x82, charset=177)


@pytest.mark.parametrize("page", [((1, -1), (32767, 1)), ((-1, 1), (1, 32767)), ((1, -1), (4000, 4000))])
def test_vector_glyphs_kept_as_strokes_play_on_a_reflected_page(page):
    collection = faces("vector.fon")
    face_text(collection, "Pillow WMF Several", 12, "A", page=page, at=(0, 0))


@pytest.mark.parametrize("escapement", [450, 900, 2700])
def test_a_run_along_an_escapement_draws_nothing_where_its_glyph_axes_are_parallel(escapement):
    collection = faces("arabic-marks.ttf")

    def drawn(down):
        transform = (1, 0.999, 1, down, 4, 4)
        dc = face_text(
            collection,
            "Pillow WMF Arabic Marks",
            12,
            "A1",
            transform=transform,
            options=0,
            at=(0, 0),
            escapement=escapement,
        )
        return ink(dc)

    assert not drawn(0.9990001)
    assert drawn(0.99901)
    # Nor does an Arabic run, which the language pack lays out in parts.
    arabic = "\u0627\u0644\u0628"
    singular = (1, 0.999, 1, 0.9990001, 4, 4)
    dc = face_text(
        collection, "Pillow WMF Arabic Marks", 12, arabic, transform=singular, options=0, escapement=escapement
    )
    assert not ink(dc)


def turned_text(
    transform, height, width, escapement, orientation, *, underline=0, characters="A", face=FACE, fonts=None
):
    """A run in an opaque box whose corners the transform maps to (3, 3) and (13, 13)."""
    m11, m12, m21, m22, dx, dy = transform
    determinant = m11 * m22 - m12 * m21

    def logical(x, y):
        x, y = x - dx, y - dy
        return round((m22 * x - m21 * y) / determinant), round((m11 * y - m12 * x) / determinant)

    fonts = fonts or FontCollection([FontFace.from_path(LAYOUT)])
    dc = RasterContext(16, 16, trace_calls=False, fonts=fonts)
    dc.set_graphics_mode(2)
    dc.set_world_transform(*map(float, transform))
    request = FontRequest(-height, width, escapement, orientation, 400, underline=underline, quality=3, face_name=face)
    dc.select_object(dc.create_font(request))
    dc.set_text_alignment(24)
    dc.set_background_mode(1)
    dc.set_background_color(0x00FFFF)
    dc.ext_text_out(*logical(4, 12), UnicodeText(characters), 2, (*logical(3, 3), *logical(13, 13)))
    return dc


FLAT, NARROW = (1, 0, 0, 0.001, 0, 0), (0.001, 0, 0, 1, 0, 0)
BOX = {(x, y) for x in range(3, 13) for y in range(3, 13)}


@pytest.mark.parametrize(
    "transform,height,width,escapement",
    [
        (FLAT, 40, 5, 900),  # The glyphs' base, which places a run along them.
        (NARROW, 12, 10, 900),  # Their side, across which a run is aligned.
        (FLAT, 40, 5, 2700),  # The base, where the run follows its own escapement.
    ],
)
def test_glyphs_their_orientation_turns_out_of_an_axis_are_not_realized(transform, height, width, escapement):
    """Turned, the font driver's matrix loses a row and column in 16.16; not even the opaque box is drawn."""
    for underline in (0, 1):
        assert not ink(turned_text(transform, height, width, escapement, 900, underline=underline, characters="A B"))


@pytest.mark.parametrize(
    "transform,height,width,turn",
    [
        (FLAT, 40, 5, 850),  # Only the row down the device.
        ((0.008, 0, 0, 0.008, 0, 0), 1000, 1, 450),  # Only the glyphs' base.
        ((-10, 2, -10, 1.9999998, 5.8, 1.3), 12, 2, 450),  # A shear #306's fuzz found.
    ],
)
def test_a_turned_matrix_without_a_row_or_column_is_not_realized(transform, height, width, turn):
    for escapement in (turn, 2700):
        assert not ink(turned_text(transform, height, width, escapement, turn, underline=1))


@pytest.mark.parametrize(
    "face,refused,drawn",
    [
        # The box is -50 to 550 units across, so 550 units must round to a
        # 28.4 sixteenth of a pixel: from 3.7236 16.16 units per unit.
        (("layout.ttf", "Pillow WMF Test", 463), 3.7, 3.73),
        # 128 to 512 of 2048 units: from 4.
        (("state.ttf", "Pillow WMF State", 640), 3.99, 4.01),
    ],
)
def test_a_blank_upright_font_needs_a_bitmap_a_pixel_across(face, refused, drawn):
    """A base so short that the glyphs are blank sizes the font-wide bitmap, which must keep a pixel across.

    Windows refuses bases of 3.7 units and draws 3.8 in the test face, and
    refuses 3.75 and draws 4 in the state face; the side needs far less.
    """
    name, family, average = face
    collection = FontCollection([FontFace.from_path(FONTS / name)])
    for units, shown in ((refused, False), (drawn, True)):
        upright = (units * average / 65536, 0, 0, 1, 0, 0)
        dc = turned_text(upright, 12, 1, 0, 0, face=family.encode(), fonts=collection)
        assert (ink(dc) >= BOX) is shown
    # Turned a quarter, the base lies down the device, at 2.5 and 4 units.
    assert not ink(turned_text((1, 0, 0, 0.0001, 0, 0), 1000, 176, 900, 900))
    assert ink(turned_text((1, 0, 0, 0.0001, 0, 0), 1000, 282, 900, 900)) >= BOX
    # A side of 1.44 units, which the driver enlarges.
    assert ink(turned_text(NARROW, 22, 10, 900, 900)) >= BOX


def test_the_font_wide_bitmap_is_judged_where_glyphs_turn_or_blank():
    sliver = FontFace.from_path(FONTS / "broken/clip-sliver.ttf")  # 100 to 101 units across
    em = Fraction(20, 1000)
    # Turned a quarter, 2 to 2.02 pixels down the device: no pixel.
    assert not realizes_bitmap(sliver, (0, -em, -em, 0))
    assert realizes_bitmap(sliver, (0, -em * 26, -em * 26, 0))
    # Only scaled, the glyphs are drawn whatever their box.
    assert realizes_bitmap(sliver, (em, 0, 0, -em))
    # Blank ones, with a base em of half a pixel or less, while the box keeps a pixel.
    assert realizes_bitmap(sliver, (Fraction(1, 2000), 0, 0, -em))
    assert not realizes_bitmap(sliver, (Fraction(1, 20000), 0, 0, -em))
    # The driver enlarges an em that short, base and all, which leaves the glyphs unblank.
    assert realizes_bitmap(sliver, (Fraction(1, 20000), 0, 0, Fraction(-1, 20000)))


@pytest.mark.parametrize(
    "transform,height,width,family,name",
    [
        # #335: the sliver face's em of 20 pixels unstretched keeps no pixel down the device.
        (IDENTITY, 20, 16, "Pillow WMF Clip Sliver", "broken/clip-sliver.ttf"),
        # #341: an em of 0.055 pixels unstretched keeps none either; the base is 28 units.
        ((1, 0, 0, 0.055 / 40, 0, 0), 40, 144, "Pillow WMF Test", "layout.ttf"),
    ],
)
def test_a_stretched_font_is_refused_with_its_unstretched_counterpart(transform, height, width, family, name):
    """GDI realizes a font asked for with a width alongside the same font without one, and draws nothing where the
    driver refuses that one, however it realizes the stretched font."""
    collection = FontCollection([FontFace.from_path(FONTS / name)])

    def drawn(width, escapement, orientation):
        dc = turned_text(transform, height, width, escapement, orientation, face=family.encode(), fonts=collection)
        return ink(dc) >= BOX

    # The orientation turns the glyphs, not the escapement.
    for escapement in (900, 0):
        assert not drawn(width, escapement, 900)
        assert not drawn(0, escapement, 900)
        assert drawn(width, escapement, 0)


def test_a_stretched_font_is_drawn_while_its_unstretched_counterpart_keeps_a_pixel():
    # At an em of 0.057 pixels, the box's 550 units come to 0.5016 of a 28.4
    # sixteenth, which rounds to one; the base is 28 units.
    assert ink(turned_text((1, 0, 0, 0.057 / 40, 0, 0), 40, 139, 900, 900)) >= BOX


def test_an_upright_em_is_realized_however_short_while_its_entries_keep_16_16_units():
    for pixels in (0.0385, 0.041, 0.05):
        assert ink(turned_text((1, 0, 0, pixels / 40, 0, 0), 40, 1, 0, 0)) >= BOX
    # 0.79 of a unit down the device rounds away.
    assert not ink(turned_text((1, 0, 0, 0.001, 0, 0), 12, 600, 0, 0))


def test_a_turned_entry_past_16_16_is_not_realized():
    """A default em through a vanishing y scale, which the orientation turns across the device."""
    assert not ink(turned_text((1, 0, 0, 2e-7, 0, 0), 0, 100, 450, 450))
    assert ink(turned_text((1, 0, 0, 1e-6, 0, 0), 0, 100, 450, 450)) == BOX
    # As #306's fuzz found it, which overflowed float32.
    found = (-1.65, -10000, -1e-38, 1e-20, 3.8, 8.4)
    dc = advanced(*found, size=16, fonts=FontCollection([FontFace.from_path(LAYOUT)]))
    dc.select_object(dc.create_font(FontRequest(0, 1, 0, 100, 400, quality=3, face_name=FACE)))
    dc.ext_text_out(0, 0, UnicodeText("A B"))
    assert not ink(dc)


@pytest.mark.parametrize(
    "transform,height,width,turn",
    [
        ((1.707154, -1484.8663, -0.10571405, 2.61e-08, 1.29, -8.08), -364, 1506, (450, 900)),
        ((1.0, -1e-06, -0.015391045, -1.3943897e-05, 8.7, 6.26), 10, 8759, (900, 900)),
    ],
)
def test_arabic_runs_whose_fallback_face_is_not_realized_play(transform, height, width, turn):
    """The fuzz found these: the face is realized, the face standing in for the fallback is not, so nothing is drawn."""
    dc = advanced(*transform, size=16, fonts=FontCollection([FontFace.from_path(LAYOUT), FontFace.bundled_sans()]))
    dc.select_object(dc.create_font(FontRequest(height, width, *turn, 400, quality=3, face_name=FACE)))
    dc.set_background_mode(2)
    dc.ext_text_out(0, 0, UnicodeText("\u0628\u0628"), 6, (0, 0, 10, 10))
    assert not ink(dc)


def test_sheared_points_convert_each_coordinate_alone_and_overflowing_sums_convert_nothing():
    def mapped(world, points):
        mapping = Mapping(mode=1, window_extent=(1, 1), viewport_extent=(1, 1), graphics_mode=2, world=world)
        return [(x >> 4, y >> 4) for x, y in mapping.fixed_points(points)]

    figure = [(2, 2), (12, 3), (3, 12)]
    # A coordinate that cannot convert keeps the last one; the other one converts all the same.
    assert mapped((1.0, 0.0, 1e30, 1.0, 0.0, 0.0), figure) == [(0, 2), (0, 3), (0, 12)]
    assert mapped((1.0, 1e30, 0.0, 1.0, 0.0, 0.0), figure) == [(2, 0), (12, 0), (3, 0)]
    # A float32 sum that overflows leaves every point at the translation.
    shear = tuple(map(float32, (-1.0, 0.0, 1.7e38, -1.00003, 12.0, 12.0)))
    assert mapped(shear, figure) == [(12, 12)] * 3


def test_world_transforms_are_judged_in_single_precision_whatever_their_products():
    dc = advanced(1, 0, 0, 1, 0, 0)
    # Products that overflow to infinity leave a determinant of NaN, which GDI takes.
    dc.set_world_transform(2e19, 2e19, 2e19, 2e19, 0.0, 0.0)
    assert dc.mapping.world[0] == float32(2e19)
    dc.set_world_transform(1e-23, 1e-23, -1e-23, 1e-23, 0.0, 0.0)  # Singular.
    assert dc.mapping.world[0] == float32(2e19)
    dc.set_world_transform(1e-21, 1e-21, -1e-21, 1e-21, 0.0, 0.0)
    assert dc.mapping.world[0] == float32(1e-21)


# Pens and arcs


@pytest.mark.parametrize(
    ("style", "entries", "made"),
    [
        (0x00007, (1, 1), True),
        (0x00007, (0, 3), False),
        (0x00007, (0x3FFE, 1), True),
        (0x00007, (0x3FFF, 1), False),
        (0x10007, (0, 3), True),
        (0x10007, (0, 0), False),
        (0x10007, (3, -1), False),
        (0x10007, (MOST, MOST), False),  # The sum wraps.
    ],
)
def test_user_style_entries_gdi_accepts(style, entries, made):
    # ExtCreatePen returns NULL for entries it refuses.
    dc = RasterContext(8, 8)
    assert dc.is_null_object(dc.ext_create_pen(style, 1, 0, entries=entries)) is not made


def test_angle_arcs_draw_at_most_eight_turns():
    def curves(sweep):
        dc = RasterContext(32, 32, trace_calls=False)
        dc.begin_path()
        dc.angle_arc(16, 16, 9, 10.0, sweep)
        return sum(len(figure[0]) for figure in dc._state.path)

    assert curves(360.0 * 8 + 45) == curves(360.0 * 5000 + 45) > curves(360.0 * 7 + 45)
    assert curves(-360.0 * 5000 - 45) <= 9 * 2 + 8 * 5


def test_angle_arcs_take_angles_they_cannot_look_up_as_zero():
    zero = ArcEnd(0.0, (1.0, 0.0), 0)
    for sweep in (INF, 1e30, 4e12):
        ((first, last, through),) = angle_arc(0.0, sweep)
        assert (first, last, through) == (zero, zero, False)
    ((first, last, through),) = angle_arc(0.0, NAN)
    assert first == zero and last.normal == (1.0, 0.0) and not through
    # A sweep from nowhere still counts its quadrants: a full ring.
    ((first, last, through),) = angle_arc(NAN, 90.0)
    assert math.isnan(first.angle) and through and (first.quadrant, last.quadrant) == (0, 0)
    assert len(angle_arc(10.0, 360.0 * 3 + 45)) == 7


def test_pens_are_round_if_their_rounded_diameters_are():
    def pen(scale):
        world = (0.8, 0.6, -0.6 * scale, 0.8 * scale, 0.0, 0.0)
        return realize_transformed_pen(
            2, Mapping(mode=1, window_extent=(1, 1), viewport_extent=(1, 1), graphics_mode=2, world=world)
        )

    assert not pen(1).expanded and pen(1.002) == pen(1)
    assert pen(1.1).expanded


def test_dashes_far_off_the_surface_cost_only_those_that_show():
    dc = RasterContext(32, 32, trace_calls=False, limits=Limits(max_geometry_points=20_000))
    dc.select_object(dc.ext_create_pen(0x10207, 2, 0, entries=(1, 1)))
    dc.move_to(0, 5)
    dc.line_to(40_000, 6)
    assert {x for x, y in ink(dc) if y == 5} == {x for x in range(32) if x % 2 == 0}


@pytest.mark.parametrize("entries", [(5,), (3, 2, 1), (2, 3, 4, 1, 2), (4, 4)])
def test_dashes_skipped_off_the_surface_keep_their_phase(entries, monkeypatch):
    """An odd number of entries swaps dashes and gaps each round, so the style repeats after two."""

    def line():
        dc = RasterContext(32, 32, trace_calls=False)
        dc.select_object(dc.ext_create_pen(0x10207, 2, 0, entries=entries))
        dc.move_to(-3599, 5)
        dc.line_to(40, 23)
        return dc.image.tobytes()

    skipped = line()
    dashes = raster_paint.dashes
    monkeypatch.setattr(raster_paint, "dashes", lambda *args, visible, **options: dashes(*args, **options))
    assert line() == skipped


def test_dashes_that_pile_up_on_one_point_are_widened_once(monkeypatch):
    """A nearly singular transform makes a line thousands of world units long for each pixel of it."""
    recorder = EMFRecorder()
    recorder.set_graphics_mode(2)
    recorder.set_world_transform(1.0, 1.0, 1.0, 1.0000001, 0.0, 0.0)
    recorder.select_object(recorder.ext_create_pen(0x10001, 1, 0))
    recorder.move_to(1, 1)
    recorder.line_to(20, 20)
    data = recorder.to_bytes(frame=(0, 0, 1000, 1000))
    counted = render(data, (64, 64), limits=Limits(max_geometry_points=5000))
    dashes = raster_paint.dashes
    monkeypatch.setattr(raster_paint, "dashes", lambda *args, visible, **options: dashes(*args, **options))
    with pytest.raises(ResourceLimitError):
        render(data, (64, 64), limits=Limits(max_geometry_points=5000))
    assert render(data, (64, 64)).tobytes() == counted.tobytes()


def test_dashes_off_the_surface_are_not_widened(monkeypatch):
    widened = []
    widen = raster_paint.widen_dashes
    monkeypatch.setattr(
        raster_paint,
        "widen_dashes",
        lambda shape, dashes, *boxes: widened.extend(dashes) or widen(shape, widened, *boxes),
    )
    dc = RasterContext(32, 32, trace_calls=False)
    dc.select_object(dc.ext_create_pen(0x10207, 2, 0, entries=(2, 2)))
    dc.move_to(0, 5)
    dc.line_to(40_000, 6)
    assert 8 <= len(widened) < 40
    assert {x for x, y in ink(dc) if y == 5} == {x for x in range(32) if x % 4 < 2}


def test_repeated_widening_is_a_resource_error():
    dc = RasterContext(32, 32, trace_calls=False, limits=Limits(max_geometry_points=20_000))
    dc.select_object(dc.ext_create_pen(0x10000, 9, 0))
    dc.begin_path()
    dc.poly_bezier(((1, 1), (9, 30), (20, 2), (30, 30)))
    dc.end_path()
    with pytest.raises(ResourceLimitError):
        for _ in range(12):
            dc.widen_path()


def stretched_pen(shape, width):
    """A pen 32767 times wider than high: its joints walk hundreds of vertices, nearly all off the picture."""
    recorder = Recorder()
    recorder.set_map_mode(8)
    recorder.set_window_extent(1, -1)
    recorder.set_viewport_extent(32767, 1)
    recorder.set_window_origin(11, 0)
    recorder.set_viewport_origin(0, 40)
    recorder.select_object(recorder.create_pen(0, width, 0))
    getattr(recorder, shape)(2, 2, 20, 20, *(() if shape == "ellipse" else (2, 2, 20, 4)))
    return recorder.to_bytes()


@pytest.mark.parametrize(("shape", "width"), [("ellipse", 200), ("ellipse", 40), ("pie", 40)])
def test_pen_vertices_beyond_the_picture_are_not_walked(shape, width, monkeypatch):
    data = stretched_pen(shape, width)
    culled = render(data, (64, 64))
    monkeypatch.setattr(RasterPainter, "_picture_box", None)
    assert render(data, (64, 64), limits=Limits(max_geometry_points=10**9)).tobytes() == culled.tobytes()
    if width == 200:
        with pytest.raises(ResourceLimitError):
            render(data, (64, 64))


@pytest.mark.parametrize("shape", ["rectangle", "ellipse", "round_rect"])
def test_an_inside_frame_pen_too_wide_to_convert_insets_nothing_in_recorded_bounds(shape):
    recorder = EMFRecorder()
    recorder.set_graphics_mode(2)
    recorder.set_world_transform(1.0, 1e30, 0.0, 1.0, 0.0, 0.0)
    recorder.select_object(recorder.create_pen(6, 5, 0))
    getattr(recorder, shape)(2, 2, 20, 20, *((5, 5) if shape == "round_rect" else ()))
    data = recorder.to_bytes(frame=(0, 0, 1000, 1000))
    left, top, right, bottom = struct.unpack_from("<4i", data, 8)
    assert -64 < left <= right < 64 and -64 < top <= bottom < 64
    render(data, (64, 64))


# Gradients and regions


def test_gradient_rows_above_the_surface_are_skipped_exactly():
    rng = random.Random(61)
    for _ in range(60):
        extent = rng.choice((30, 400, 3000))
        corners = [[rng.randrange(-extent, extent) for _ in range(2)] for _ in range(3)]
        corners = [(*point, *(rng.randrange(65536) for _ in range(3))) for point in corners]

        def rows(top, corners=corners):
            spans, shading = triangle_rows(corners, top, 40)
            color = shading and shading.color
            return [(y, left, right, color(left, y), color(right - 1, y)) for y, left, right in spans if y >= 0]

        assert rows(0) == rows(-4000)


def test_enormous_figures_cost_only_the_pixels_that_show():
    dark, light = (0, 0, 0, 0), (0xFF00, 0xFF00, 0xFF00, 0)
    box = (LEAST // 128, LEAST // 128, MOST // 128, MOST // 128)
    for transform in ((1, 0, 0, 1, 0, 0), (0.8, 0.6, -0.6, 0.8, 0, 0)):
        dc = advanced(*transform)
        left, top, right, bottom = box
        for mode in (0, 1):
            dc.gradient_fill(mode, ((left, top, *dark), (right, bottom, *light)), ((0, 1),))
        dc.gradient_fill(2, ((left, top, *dark), (right, 0, *light), (0, bottom, *dark)), ((0, 1, 2),))
        region, brush = dc.create_region(RegionGeometry((box,))), dc.create_brush(0, 0xFF, 0)
        dc.fill_region(region, brush)
        assert len(ink(dc)) == 32 * 32
        dc.frame_region(region, dc.create_brush(0, 0, 0), 3, 3)
        dc.invert_region(region)
        dc.exclude_clip_rect(*box)
        assert dc.get_clip_box() is None


def test_regions_taller_than_two_gigabytes_are_not_made():
    tall = (4, -(2**26), 11, 2**26)
    for transform in ((1, 0, 0, 1, 1, 0), (0.8, 0.6, -0.6, 0.8, 0, 0)):
        dc = advanced(*transform)
        region, brush = dc.create_region(RegionGeometry((tall,))), dc.create_brush(0, 0xFF, 0)
        dc.fill_region(region, brush)
        dc.frame_region(region, brush, 1, 1)
        assert not ink(dc)
    dc.intersect_clip_rect(*tall)
    dc.intersect_clip_rect(4, LEAST, 11, MOST)
    assert dc._state.clip.mask is None
    assert wrapped_frame(MOST, -3) == (1, 3) and wrapped_frame(LEAST, 2**30) == (0, 2**30)


def test_wide_gradients_step_in_40_fractional_bits():
    dc = RasterContext(8, 8, trace_calls=False)
    dark, light = (0x2000, 0x8000, 0x4000, 0), (0xFF00, 0x4000, 0xC000, 0)
    dc.gradient_fill(0, ((-30_000_000, 0, *dark), (10_000_000, 8, *light)), ((0, 1),))
    assert dc.image.getpixel((0, 0)) == (199, 79, 159)
    dc.gradient_fill(0, ((-(2**31), 0, *dark), (4, 8, *light)), ((0, 1),))
    assert dc.image.getpixel((0, 0)) == (199, 79, 159)  # The extent does not fit 32 bits.


# Bitmaps


def test_whole_bitmaps_decode_as_their_samples_do():
    rng = random.Random(62)
    for _ in range(300):
        depth = rng.choice((1, 4, 8, 16, 24, 32))
        width, height = rng.randrange(1, 20), rng.randrange(1, 6)
        stride = (width * depth + 31) // 32 * 4
        masks, compression = None, 0
        if depth in (16, 32) and rng.random() < 0.7:
            masks, compression = tuple(rng.getrandbits(depth) or 1 for _ in range(3)), 3
        colors = [rng.getrandbits(24) for _ in range(rng.randrange(1, (1 << depth) + 1))] if depth <= 8 else ()
        signed = height * rng.choice((1, -1))
        packed = struct.pack("<III", *masks) if masks else b""
        source = dib(
            width, signed, depth, rng.randbytes(stride * height), compression=compression, colors=colors, masks=packed
        )
        layout, replicate = read_dib(source), rng.random() < 0.5
        decoded = layout.decode(replicate_channels=replicate)
        for y in range(height):
            row = layout.offset + (y if signed < 0 else height - 1 - y) * stride
            for x in range(width):
                if depth <= 8:
                    expected = layout.color(layout.index(x, y))
                else:
                    size = depth // 8
                    value = int.from_bytes(layout.data[row + x * size :][:size], "little")
                    expected = bitfield_color(value, layout.masks, replicate=replicate)
                assert decoded.pixel(x, y) == expected


@pytest.mark.parametrize("operation", [and_, or_])
def test_rows_and_columns_combine_as_their_samples_do(operation):
    rng = random.Random(63)
    bitmap = RGBBitmap(7, 40, rng.randbytes(7 * 40 * 3))
    reducer = SampleReducer(bitmap, operation)
    for rows in (range(3, 4), range(2, 9), range(39, 1, -1), range(0)):
        for columns in (range(0, 7), range(5, 2, -1), range(4, 5), range(0)):
            samples = [bitmap.pixel(x, y) for y in rows for x in columns]
            expected = tuple(reduce(operation, channel) for channel in zip(*samples, strict=True)) if samples else None
            assert reducer.pixel(columns, rows) == expected


def test_sample_ranges_are_clipped_without_being_enumerated():
    assert clipped_samples((-1, 3, 9), 5) == (3,)
    for samples in (range(-3, 9), range(8, -4, -1), range(6, 9), range(-5, -1), range(-2, -9, -1), range(9, 5, -1)):
        assert list(clipped_samples(samples, 5)) == [value for value in samples if 0 <= value < 5]
    axis = StretchAxis.create(0, 10, 0, MOST, 1 << 30)
    assert len(axis.samples(4, 1)) > 2**27


def test_a_source_rectangle_far_larger_than_its_bitmap_filters_only_the_bitmap():
    colour = (17, 128, 255)
    view = HalftoneReduction(RGBBitmap(3, 3, bytes(colour) * 9), -10, -10, MOST, MOST, 2, 2)
    assert view.valid and view.pixel(0, 0) == (0, 0, 0)
    tall = HalftoneReduction(RGBBitmap(3, 3, bytes(colour) * 9), 0, -5, 3, 2**30, 3, 2)
    assert tall.pixel(1, 0) == colour  # The vertical reader repeats its edge rows.


@pytest.mark.parametrize(
    ("planes", "compression", "size"), [(65535, 0, 0), (1, 1, 0x7FFFFFFF), (1, 1, 4096 * 4096), (3, 0, 0)]
)
def test_short_bits_are_completed_without_allocating_the_declared_size(planes, compression, size):
    depth, height = (8, 64) if compression else (24, 64)
    bits = b"\x03\x01\x00\x00\x02\x01" if compression else b"\xff" * 5
    source = dib(
        64, height, depth, bits, compression=compression, size=size, colors=(1, 2) if compression else (), planes=planes
    )
    complete = complete_dib(source, 0)
    assert len(complete.data) < 20_000
    layout = read_dib(complete)
    assert layout.complete
    decoded = layout.decode()
    assert [decoded.pixel(x, 63) for x in (0, 2, 3)] == (
        [(0, 0, 2), (0, 0, 2), (0, 0, 1)] if compression else [WHITE, (0, 0, 0), (0, 0, 0)]
    )


def test_the_size_that_reads_as_an_error_fails():
    stream = dib(4, 4, 8, bytes((4, 1, 0, 0)), compression=1, size=2**32 - 1, colors=(1, 2))
    with pytest.raises(Fails):
        complete_dib(stream, 0)


def test_source_bitmaps_have_a_cumulative_allowance():
    dc = RasterContext(16, 16, trace_calls=False)
    dc._geometry_budget.bitmap_work = 1000
    source = dib(16, 16, 24, bytes(16 * 48))
    for _ in range(3):
        dc.stretch_dib(0, 0, 16, 16, 0, 0, 16, 16, 0xCC0020, 0, source)
    with pytest.raises(ResourceLimitError, match="Bitmap work"):
        dc.stretch_dib(0, 0, 16, 16, 0, 0, 16, 16, 0xCC0020, 0, source)


def test_palettes_resize_to_at_most_1024_entries():
    dc = RasterContext(4, 4)
    palette = dc.create_palette(PaletteEntries(((1, 2, 3, 0),) * 4))
    dc.select_palette(palette)
    for count, length in ((1024, 1024), (1025, 1024), (0, 1024), (2**32 - 1, 1024), (2, 2)):
        dc.resize_palette(count)
        assert len(dc._state.palette.entries) == length


# Errors through Pillow


def emf(*records, frame=UNIT_FRAME):
    metafile = Metafile.build(records, frame=frame, bounds=(0, 0, 127, 127))
    return replace(metafile, header=replace(metafile.header, handle_count=4)).to_bytes()


def test_resource_limits_reach_pillow_as_oserror():
    info = dib(1 << 20, 1 << 20, 24, b"").data
    stretch = (0, 0, 127, 127, 0, 0, 0, 0, 9, 9, 80, len(info), 120, 4, 0, 0xCC0020, 9, 9)
    data = emf(UnknownRecord(81, struct.pack("<18i", *stretch) + info + bytes(4)))
    with pytest.raises(ResourceLimitError):
        render(data, (128, 128))
    with Image.open(BytesIO(data)) as image, pytest.raises(OSError, match="limit exceeded") as caught:
        image.load()
    assert isinstance(caught.value.__cause__, ResourceLimitError)


def test_a_drawing_effect_that_fails_reaches_pillow_as_oserror(monkeypatch):
    def fail(self, call, prepared, result):
        raise ArithmeticError("unforeseen")

    monkeypatch.setattr(RasterContext, "_apply_line_to", fail)
    recorder = Recorder()
    recorder.line_to(3, 3)
    for data in (recorder.to_bytes(), emf(fixed.LineTo(3, 3))):
        with pytest.raises(DrawingError, match="Failed drawing effect: line_to"):
            render(data, (16, 16))
        with Image.open(BytesIO(data)) as image, pytest.raises(OSError, match="Failed drawing effect") as caught:
            image.load()
        assert isinstance(caught.value.__cause__.__cause__, ArithmeticError)


def test_wmf_text_scaled_past_the_fixed_point_range_draws_nothing(fonts):
    recorder = Recorder()
    recorder.set_map_mode(8)
    recorder.set_window_extent(1, 1)
    recorder.set_viewport_extent(32767, 32767)
    recorder.select_object(recorder.create_font(Font(height=-32767, quality=3, face_name=FACE)))
    recorder.text_out(0, 0, b"AB")
    assert set(render(recorder.to_bytes(), (16, 16), fonts=fonts).get_flattened_data()) == {WHITE}


def test_painting_has_a_cumulative_allowance():
    dc = RasterContext(64, 64, trace_calls=False, limits=Limits(max_painted_pixels=64 * 64 * 3))
    dc.select_object(dc.create_brush(2, 0, 3))
    dc.pat_blt(0, 0, 64, 64, 0xF00021)
    dc.pat_blt(0, 0, 64, 64, 0xF00021)
    with pytest.raises(ResourceLimitError, match="Painted pixel"):
        for _ in range(3):
            dc.pat_blt(0, 0, 64, 64, 0xF00021)
    solid = RasterContext(64, 64, trace_calls=False, limits=Limits(max_painted_pixels=64 * 64 * 3))
    for _ in range(14):
        solid.pat_blt(0, 0, 64, 64, 0xF00021)  # Rows of one colour take less.


def test_the_width_of_a_pen_in_32_bits_decides_whether_its_line_fits():
    """Windows fills a picture with a dot a little wider than 2**27 pixels. One a little narrower is too wide for it."""

    def drawn(pixels):
        dc = RasterContext(8, 8)
        dc.set_graphics_mode(2)
        dc.set_world_transform(pixels, 0.0, 0.0, pixels, 4.0, 4.0)
        dc.select_object(dc.create_pen(0, 1, 0x0000FF))
        dc.move_to(0, 0)
        dc.line_to(0, 0)
        return dc.image.convert("RGB").getcolors()

    assert drawn(2.0**26) == drawn(2.0**27 + 138816) == [(64, (255, 0, 0))]
    assert drawn(2.0**27 - 8) == [(64, (255, 255, 255))]


def test_pens_a_quarter_pixel_across_or_less_are_thickened_to_half_a_pixel():
    def pen(world, width=3, geometric=True):
        mapping = Mapping(mode=1, window_extent=(1, 1), viewport_extent=(1, 1), graphics_mode=2, world=world)
        return realize_transformed_pen(width, mapping, geometric=geometric).vertices

    # Through (1, 1, 1, 1.0000001) the pen is a segment along the diagonal;
    # across it the pen is half a pixel along the device axis nearest its normal.
    assert pen((1.0, 1.0, 1.0, 1.0000001, 0.0, 0.0)) == ((-24, -24), (-8, 0), (24, 24), (24, 24), (8, 0), (-24, -24))
    assert len(pen((1.0, 1.0, 1.0, 1.0000001, 0.0, 0.0), geometric=False)) == 6
    # Wider than a quarter pixel, the ellipse is kept.
    assert len(pen((1.0, 1.0, 1.0, 1.5, 0.0, 0.0))) > 6


@pytest.mark.parametrize("world", [(1.0, 0.0, 3e37, 1.0, 8.0, 8.0), (1.0, 3e37, 0.0, 1.0, 8.0, 8.0)])
def test_a_played_pen_through_a_row_that_overflows_converts_in_place_as_sixteenths(world):
    """Playback reads the world back from 28.4, where sixteen times 3e37 is infinite; times
    the frame fit, the rest of that row is NaN, and no component of the pen converts."""

    def pen(world):
        played = PlaybackTransform(Header.create((0, 0, -1, -1), (0, 0, 3387, 3387)), (0, 0, 128, 128))
        played.apply(fixed.SetWorldTransform(*world))
        mapping = Mapping(mode=1, window_extent=(1, 1), viewport_extent=(1, 1), graphics_mode=2, world=played.device)
        return realize_transformed_pen(3, mapping, geometric=True).vertices

    # Width 3 read as 28.4 is three sixteenths: the least pen, a pixel.
    assert pen(world) == ((8, 0), (0, -8), (-8, 0), (0, 8))
    # Sixteen times 2e37 still fits float32: the pen is 3 pixels across.
    assert max(x for x, _ in pen(tuple(2e37 if value == 3e37 else value for value in world))) == 24


@pytest.mark.parametrize(
    "world,drawn",
    [
        # A turned rectangle is filled as its parallelogram.
        ((0.8660254, 0.5, -0.5, 0.8660254, 5.0717969, -2.9282032), {(6, 2), (2, 9), (14, 6), (9, 14)}),
        # One along the diagonal has no area.
        ((1.0, 1.0, 1.0, 1.0000001, -6.0, -6.0), set()),
    ],
)
def test_an_opaque_rectangle_under_a_turning_transform_is_its_parallelogram(world, drawn):
    dc = advanced(*world, size=16)
    dc.set_background_color(0x00FFFF)
    dc.ext_text_out(4, 12, UnicodeText(""), 2, (3, 3, 13, 13))
    assert drawn <= ink(dc)
    if not drawn:
        assert not ink(dc)
    else:
        # A box around the corners would fill these.
        assert not {(3, 3), (12, 3), (3, 12), (12, 12)} & ink(dc)


@pytest.mark.parametrize(
    "world,inverts",
    [
        ((4e-6, 0.0, 0.0, 4e-6, 36.0, 10.0), True),
        # The inverted translation, 52 pixels over 1e-8, is past 2**32.
        ((1e-8, 0.0, 0.0, 1e-8, 52.0, 10.0), False),
        ((1e-8, 0.0, 0.0, 1e-8, 0.0, 0.0), True),
        # The determinant underflows.
        ((1e-38, 0.0, 0.0, 1e-38, 0.0, 0.0), False),
        ((1.0, 1.0, 1.0, 1.0000001, 4.0, 4.0), True),
    ],
)
def test_gdi_inverts_the_transform_in_single_precision(world, inverts):
    mapping = Mapping(mode=1, window_extent=(1, 1), viewport_extent=(1, 1), graphics_mode=2, world=world)
    assert mapping.inverts is inverts


# The singular text sheet's transform as a cell of the sheet composes it with the playback transform.
SHEET_SINGULAR = (1.0010342597961426, 0.9988031387329102, 1.0010342597961426, 0.9988031983375549, 4.0, 4.0)


def test_the_font_driver_takes_its_unit_vectors_from_gdis_single_precision_matrix():
    """GDI multiplies the em scale into the 28.4 world-to-device matrix in float32; the driver
    normalizes its columns with a truncated square root. Under a nearly singular world the
    glyphs' base and side then come out exactly parallel, where the exact matrix leaves them
    a float32 step apart."""
    f = float32
    matrix = font_transform(-12, 0, 0, 1000, 1000, 500, SHEET_SINGULAR[:4])
    scale = f(f(12.0) / f(1000.0))
    m11, m12, m21, m22 = (f(value * 16) for value in SHEET_SINGULAR[:4])
    assert matrix == tuple(f(f(m * s) / 16) for m, s in ((m11, scale), (m21, -scale), (m12, scale), (m22, -scale)))
    font = TransformedFont(b"", 0, matrix, 1000, 800, 200, {}, unit_matrix=matrix)
    (bx, by), (sx, sy) = unit_vector(*matrix_column(font, 0))[1], font.frame().side
    assert f(f(sx * by) - f(bx * sy)) == 0
    # Rounded once from the exact product, the entries leave a cross product.
    m11, m12, m21, m22 = (Fraction(12, 1000) * Fraction(value) for value in SHEET_SINGULAR[:4])
    exact = TransformedFont(b"", 0, (m11, -m21, m12, -m22), 1000, 800, 200, {})
    (bx, by), (sx, sy) = unit_vector(*matrix_column(exact, 0))[1], exact.frame().side
    assert f(f(sx * by) - f(bx * sy)) != 0


@pytest.mark.parametrize("escapement,drawn", [(0, True), (1800, True), (150, False), (900, False), (2700, False)])
def test_an_escapement_needs_the_glyph_axes_apart_unless_it_follows_the_orientation(fonts, escapement, drawn):
    """An escapement along the orientation or opposite it takes the glyphs' base as it is."""
    dc = advanced(*SHEET_SINGULAR, size=16, fonts=fonts)
    dc.select_object(dc.create_font(FontRequest(-12, 0, escapement, 0, 400, quality=3, face_name="Pillow WMF Test")))
    dc.set_text_alignment(24)
    dc.ext_text_out(0, 0, UnicodeText("A"), 0, None)
    assert bool(ink(dc)) is drawn


def stroke_text(text, world, advances=(), escapement=0):
    dc = advanced(*world, 30, 30, size=60, fonts=faces("vector.fon"))
    dc.select_object(dc.create_font(FontRequest(-12, 0, escapement, quality=3, face_name="Pillow WMF Several")))
    dc.set_text_alignment(24)
    dc.set_background_mode(1)
    dc.ext_text_out(0, 0, UnicodeText(text), 0, None, advances)
    return ink(dc)


def test_advances_of_stroke_letters_that_a_world_makes_infinite_count_for_nothing():
    """The inverse of a nearly singular world can lose the direction of the letters, whose logical unit then has
    no end. GDI makes zero of what is too large for an integer."""
    world = -0.5076350569725037, 0.6841818690299988, -1.2071986198425293, 1.6270418167114258
    run = stroke_text("AB", world, advances=(40, 40))
    assert run and run == stroke_text("A", world) | stroke_text("B", world)


def test_an_escapement_needs_the_axes_of_stroke_letters_apart():
    world = -1.9580247402191162, 0.7246902585029602, -1.9580247402191162, 0.7246901988983154
    assert stroke_text("A", world)
    assert not stroke_text("A", world, escapement=300)


@pytest.mark.parametrize(
    "escapement,transform,unit",
    [
        (0, (1, 0, 0, 1), (1.0, 0.0, 16.0)),
        (900, (1, 0, 0, 1), (0.0, -1.0, 16.0)),
        (1800, (2, 0, 0, -3), (-1.0, 0.0, 32.0)),
        (2700, (2, 0, 0, -3), (0.0, -1.0, 48.0)),
    ],
)
def test_escapements_along_the_axes_of_a_scale_take_its_entries(escapement, transform, unit):
    assert escapement_unit(escapement, transform) == unit


def test_gdi_inverts_the_transform_only_where_it_is_not_the_identity():
    """Realizing a font skips the inverse where world-to-page and page-to-device are both the identity."""
    page = Mapping(mode=1, window_extent=(1, 1), viewport_extent=(1, 1), graphics_mode=2)
    assert page.identity
    assert not replace(page, world=(1.0, 0.0, 0.0, 1.0, 0.0, 1.0)).identity
    assert not replace(page, viewport_origin=(0, 1)).identity
    assert not replace(page, window_extent=(2, 2), viewport_extent=(1, 1)).identity
