import pytest

from pillow_wmf import Metafile, RasterContext, Recorder, RegionGeometry, play
from pillow_wmf.ellipse import ellipse_cubics
from pillow_wmf.geometry import DevicePath
from pillow_wmf.stroke import cosmetic_line, dash_is_foreground
from pillow_wmf.wmf.fixed import CreatePenIndirect, SelectObject
from pillow_wmf.wmf.variable import Polyline


def test_raster_realizes_negative_pen_width_as_its_magnitude() -> None:
    context = RasterContext(8, 8, trace_calls=True)
    handle = context.create_pen(style=0, width=-1, color=0)
    assert context.calls[-1].kwargs["width"] == -1
    assert context.image.getpixel((0, 0)) == (255, 255, 255)
    explicit = RasterContext(8, 8)
    explicit.select_object(explicit.create_pen(style=0, width=1, color=0))
    context.select_object(handle)
    for dc in (context, explicit):
        dc.polyline(((1, 1), (6, 1), (6, 6)))
    assert context.image.tobytes() == explicit.image.tobytes()


@pytest.mark.parametrize("style", [7, 8, 0x0100, 0x0200, 0x1000, 0x2000, 0x1100, 0x2200, 0x1001, 0x1005, 0xFFFF])
@pytest.mark.parametrize("width", [0, 1, 5])
def test_create_pen_indirect_falls_back_to_a_solid_pen(style, width):
    images = []
    for requested in (0, style):
        points = ((2, 2), (13, 2), (8, 13))
        records = [CreatePenIndirect(requested, width, 0, 0xFF), SelectObject(0), Polyline(points)]
        source = Metafile.build(records).to_bytes()
        parsed = Metafile.from_bytes(source)
        assert parsed.records[0].style == requested
        assert parsed.to_bytes() == source
        recorder = Recorder()
        play(parsed, recorder, strict=True)
        assert recorder.records[0].style == 0
        context = RasterContext(16, 16, trace_calls=True)
        assert play(parsed, context, strict=True) == ()
        assert context.calls[0].kwargs["style"] == requested
        images.append(context.image.tobytes())
    assert images[0] == images[1]


@pytest.mark.parametrize(
    ("style", "pattern"),
    (
        (1, (18, 6)),
        (2, (3, 3)),
        (3, (9, 6, 3, 6)),
        (4, (9, 3, 3, 3, 3, 3)),
    ),
)
def test_cosmetic_pen_pattern_cycle(style: int, pattern: tuple[int, ...]) -> None:
    expected = tuple(on for index, length in enumerate(pattern) for on in (index % 2 == 0,) * length)
    actual = tuple(dash_is_foreground(style, position) for position in range(2 * len(expected)))
    assert actual == expected * 2


def test_styled_pen_gaps_use_background_mode_and_color() -> None:
    context = RasterContext(16, 8, background=(9, 9, 9))
    context.select_object(context.create_pen(2, 1, 0x000000FF))
    context.set_background_mode(1)
    context.move_to(0, 2)
    context.line_to(12, 2)
    context.set_background_mode(2)
    context.set_background_color(0x0000FF00)
    context.move_to(0, 4)
    context.line_to(12, 4)
    assert [context.image.getpixel((x, 2)) for x in range(6)] == [(255, 0, 0)] * 3 + [(9, 9, 9)] * 3
    assert [context.image.getpixel((x, 4)) for x in range(6)] == [(255, 0, 0)] * 3 + [(0, 255, 0)] * 3


def test_diamond_touches_are_resolved_by_segment_coverage() -> None:
    for bounds, index, expected in (
        ((66, 16, 121, 69), 3, 2),  # Exit then re-enter: two style steps.
        ((64, 12, 102, 61), 8, 0),  # Grazing an excluded edge: no step.
        ((12, 12, 40, 43), 2, 1),  # Crossing: one step.
        ((8, 8, 57, 43), 3, 1),  # Ordinary shared vertex: one step.
    ):
        path = DevicePath(ellipse_cubics(*bounds)).vertices
        pixel = tuple((coordinate + 8) // 16 for coordinate in path[index])
        first = set(cosmetic_line(path[index - 1], path[index], 128, 128))
        second = set(cosmetic_line(path[index], path[index + 1], 128, 128))
        assert int(pixel in first) + int(pixel in second) == expected


def test_fully_offscreen_segment_still_advances_connected_dash_phase() -> None:
    context = RasterContext(32, 8)
    context.set_background_mode(1)
    context.select_object(context.create_pen(1, 1, 0x000000FF))
    context.polyline(((-80, 3), (-32, 3), (24, 3)))
    assert context.image.getpixel((0, 3)) == (255, 0, 0)  # Phase 80 of 24.
    assert context.image.getpixel((10, 3)) == (255, 255, 255)  # Phase 90 is a gap.


def test_raster_requires_positive_image_size() -> None:
    with pytest.raises(ValueError, match="positive"):
        RasterContext(0, 8)


def test_zero_length_wide_line_draws_the_native_pen_footprint() -> None:
    context = RasterContext(16, 16)
    context.select_object(context.create_pen(0, 3, 0))
    context.move_to(8, 8)
    context.line_to(8, 8)
    pixels = {(x, y) for y in range(16) for x in range(16) if context.image.getpixel((x, y)) == (0, 0, 0)}
    assert pixels == {(8, 8), (7, 8), (9, 8), (8, 7), (8, 9)}


def test_save_restore_keeps_device_clip_without_copying_or_trimming_it() -> None:
    context = RasterContext(16, 16)
    context.intersect_clip_rect(32, 32, 40, 40)
    context.save_dc()
    context.offset_clip_region(-32, -32)
    context.set_pixel(4, 4, 0)
    context.restore_dc(-1)
    context.set_pixel(5, 5, 0)
    assert context.image.getpixel((4, 4)) == (0, 0, 0)
    assert context.image.getpixel((5, 5)) == (255, 255, 255)


def test_polygon_fill_mode_is_saved_and_restored() -> None:
    context = RasterContext(20, 8)
    context.select_object(context.create_pen(5, 0, 0))
    context.select_object(context.create_brush(0, 0, 0))
    contour = ((1, 1), (7, 1), (7, 7), (1, 7))
    context.set_polygon_fill_mode(2)
    context.save_dc()
    context.set_polygon_fill_mode(1)
    context.polygon(contour + contour)
    context.restore_dc(-1)
    shifted = tuple((x + 10, y) for x, y in contour)
    context.polygon(shifted + shifted)
    assert context.image.getpixel((3, 3)) == (255, 255, 255)
    assert context.image.getpixel((13, 3)) == (0, 0, 0)


def test_out_of_range_modes_take_native_meanings() -> None:
    # GDI stores these values; drawing reads them as below (native references
    # in emf-invalid-modes and emf-background-mode-values).
    context = RasterContext(8, 8)
    context.set_polygon_fill_mode(2)
    context.set_polygon_fill_mode(3)
    assert context._state.polygon_fill_mode == 1  # Anything but WINDING is ALTERNATE.
    context.set_rop2(0x107)
    assert context._state.rop2 == 7  # The low byte, wrapped into the sixteen mixes.
    context.set_rop2(0)
    assert context._state.rop2 == 16
    context.set_stretch_mode(5)
    assert context._state.stretch_mode == 2  # Out-of-range modes stretch as WHITEONBLACK.


@pytest.mark.parametrize(("pen_style", "pen_width"), [(0, 1), (0, 5), (1, 1), (5, 0)])
@pytest.mark.parametrize("fill_mode", [1, 2])
def test_recorded_empty_polygon_leaves_pixels_and_subsequent_drawing_unchanged(pen_style, pen_width, fill_mode):
    images = []
    for insert_empty in (False, True):
        recorder = Recorder()
        recorder.select_object(recorder.create_pen(pen_style, pen_width, 0x000000FF))
        recorder.select_object(recorder.create_brush(0, 0x0000FF00, 0))
        recorder.set_polygon_fill_mode(fill_mode)
        recorder.move_to(2, 3)
        if insert_empty:
            recorder.polygon(())
        recorder.line_to(13, 3)
        recorder.polygon(((2, 7), (13, 7), (8, 13)))
        if insert_empty:
            recorder.polygon(())
        context = RasterContext(16, 16, background=(20, 30, 40))
        assert play(Metafile.from_bytes(recorder.to_bytes()), context, strict=True) == ()
        images.append(context.image.tobytes())
    assert images[0] == images[1]


@pytest.mark.parametrize("short", ((), ((4, 4),)))
@pytest.mark.parametrize("position", (0, 1, 2))
@pytest.mark.parametrize("fill_mode", (1, 2))
@pytest.mark.parametrize("width", (0, 7))
def test_polypolygon_rejects_all_contours_if_any_has_fewer_than_two_points(short, position, fill_mode, width):
    dc = RasterContext(32, 32)
    dc.select_object(dc.create_pen(0, width, 0))
    dc.select_object(dc.create_brush(0, 0x335577, 0))
    dc.set_polygon_fill_mode(fill_mode)
    dc.move_to(3, 29)
    before = dc.image.tobytes()
    valid = ((8, 8), (24, 8), (24, 24), (8, 24))
    polygons = [valid, valid]
    polygons.insert(position, short)
    dc.poly_polygon(tuple(polygons))
    assert dc.image.tobytes() == before
    dc.line_to(29, 29)
    assert dc.image.getpixel((16, 29)) == (0, 0, 0)


def test_nonstandard_background_mode_is_retained() -> None:
    context = RasterContext(8, 8, trace_calls=True)
    context.set_background_mode(3)
    assert context._state.background_mode == 3
    assert context.calls[-1].kwargs["mode"] == 3


def test_invalid_hatch_creates_a_null_object() -> None:
    context = RasterContext(8, 8)
    assert context.is_null_object(context.create_brush(2, 0, 12))


@pytest.mark.parametrize(
    ("hatch", "color"),
    [(6, (255, 0, 0)), (7, (255, 0, 0)), (8, (0, 255, 0)), (9, (0, 255, 0)), (10, (0, 0, 255)), (11, (0, 0, 255))],
)
def test_internal_hatches_are_solid_in_the_brush_text_or_background_colour(hatch, color) -> None:
    context = RasterContext(8, 8)
    context.set_background_mode(1)
    context.select_object(context.create_brush(2, 0x0000FF, hatch))
    context.set_text_color(0x00FF00)
    context.set_background_color(0xFF0000)
    context.pat_blt(0, 0, 8, 8, 0xF00021)
    assert set(context.image.get_flattened_data()) == {color}


@pytest.mark.parametrize(("style", "color"), [(0, (255, 0, 0)), (2, (255, 0, 0)), (5, (255, 255, 255))])
def test_region_fills_accept_a_pen_as_their_brush(style, color) -> None:
    context = RasterContext(8, 8)
    region = context.create_region(RegionGeometry(((0, 0, 8, 8),)))
    context.fill_region(region, context.create_pen(style, 3, 0x0000FF))
    assert set(context.image.get_flattened_data()) == {color}


def test_hatch_background_mode_and_color_are_saved_and_restored() -> None:
    context = RasterContext(24, 8, background=(9, 9, 9))
    context.select_object(context.create_pen(5, 0, 0))
    context.select_object(context.create_brush(2, 0x000000FF, 0))
    context.set_background_mode(1)
    context.save_dc()
    context.set_background_mode(2)
    context.set_background_color(0x0000FF00)
    context.rectangle(0, 0, 8, 8)
    context.restore_dc(-1)
    context.rectangle(8, 0, 16, 8)
    assert context.image.getpixel((1, 1)) == (0, 255, 0)
    assert context.image.getpixel((9, 1)) == (9, 9, 9)
    assert context.image.getpixel((1, 3)) == (255, 0, 0)
    assert context.image.getpixel((9, 3)) == (255, 0, 0)


def test_null_brush_leaves_fill_untouched_even_when_background_is_opaque() -> None:
    context = RasterContext(8, 8, background=(9, 9, 9))
    context.select_object(context.create_pen(5, 0, 0))
    context.select_object(context.create_brush(1, 0x000000FF, 0))
    context.set_background_mode(2)
    context.set_background_color(0x0000FF00)
    context.rectangle(0, 0, 8, 8)
    assert context.image.getpixel((3, 3)) == (9, 9, 9)


def test_polyline_does_not_change_current_position() -> None:
    context = RasterContext(10, 6)
    context.move_to(1, 1)
    context.polyline(((3, 3), (4, 3)))
    context.line_to(8, 1)
    assert context.image.getpixel((2, 1)) == (0, 0, 0)
    assert context.image.getpixel((5, 3)) == (255, 255, 255)
