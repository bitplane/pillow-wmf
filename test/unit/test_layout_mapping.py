"""Native-observed RTL state and coordinate-space contracts."""

from dataclasses import replace
from fractions import Fraction

import pytest

from pillow_wmf import RasterContext
from pillow_wmf.ellipse import arc_cubics, ellipse_cubics
from pillow_wmf.mapping import Mapping, ReferenceDevice
from pillow_wmf.numeric import float32
from pillow_wmf.stroke import frame_footprint


@pytest.mark.parametrize("layout,expected", [(0, [0, 0, 1, 40, 81]), (1, [127, 127, 126, 87, 46])])
def test_native_translation_precision(layout, expected):
    # Scale, origin product and addition are rounded separately before
    # the translation becomes 28.4.
    mapping = Mapping(
        window_extent=(6316, 128),
        viewport_extent=(511, 128),
        window_origin=(21707, 0),
        viewport_origin=(138, 0),
        layout=layout,
    )
    assert [mapping.device_point(x, 32)[0] for x in (20006, 20007, 20008, 20500, 21000)] == expected


MAPPING_CHANGES = (
    ("window_origin", (5, -7)),
    ("viewport_origin", (3, 11)),
    ("window_extent", (300, 200)),
    ("viewport_extent", (120, -90)),
    ("layout", 1),
    ("surface_width", 77),
    ("graphics_mode", 2),
    ("world", (1.5, 0.0, 0.0, 0.75, 4.0, 2.5)),
    ("world", (0.0, 1.0, -1.0, 0.0, 0.0, 0.0)),
    ("world", (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)),
    ("mode", 7),
    ("unsquared", True),
    ("metric", True),
    ("mode", 8),
)


def _derived(state):
    mapping = state.mapping
    points = [(13, 29), (-400, 1000)]
    scales = mapping.page_scale, mapping.linear_scale, mapping.device_world, mapping.turn_and_scale
    flags = mapping.rotated, mapping.identity, mapping.translation_only
    pens = state.realize_pen(), state.wide_pen
    return scales, flags, pens, mapping.fixed_points(points), [mapping.point(*point) for point in points]


def test_what_was_worked_out_from_a_mapping_follows_each_change():
    context = RasterContext(8, 8)
    context.select_object(context.create_pen(0, 3, 0))
    state = context._state
    for name, value in MAPPING_CHANGES:
        _derived(state)
        kept = state.snapshot()
        before = _derived(kept)
        setattr(state.mapping, name, value)
        # A mapping made anew has nothing worked out yet.
        assert _derived(state) == _derived(replace(state, mapping=replace(state.mapping))), name
        assert _derived(kept) == before


@pytest.mark.parametrize(
    "viewport,layout,expected",
    (
        (100_000_000, 0, True),
        (100_000_001, 0, True),
        (100_000_010, 0, False),
        (-100_000_000, 0, False),
        (100_000_000, 1, False),
        (-100_000_000, 1, True),
    ),
)
def test_translation_only_uses_realized_precision_and_orientation(viewport, layout, expected):
    mapping = Mapping(window_extent=(100_000_000, 128), viewport_extent=(viewport, 128), layout=layout)
    assert mapping.translation_only is expected


@pytest.mark.parametrize("coordinate,expected", [(19254, 90), (19255, 91), (19256, 91)])
def test_driver_single_precision_boundary(coordinate, expected):
    # his99012's brown PolyPolygon has a vertex at y=19255. The native
    # reference distinguishes its mapped y=91 from double precision's y=90.
    mapping = Mapping(window_extent=(27243, 27243), viewport_extent=(128, 128))
    assert mapping.device_point(coordinate, coordinate) == (expected, expected)


@pytest.mark.parametrize(
    "state,expected",
    (
        ({}, (4, 6, 20, 30)),
        ({"viewport_extent": (-1, 1)}, (20, 6, 4, 30)),
        ({"viewport_extent": (1, -1)}, (4, 30, 20, 6)),
        ({"layout": 1}, (20, 6, 4, 30)),
        ({"layout": 1, "viewport_extent": (-1, 1)}, (4, 6, 20, 30)),
        ({"world": (-1, 0, 0, 1, 0, 0)}, (4, 6, 20, 30)),
        ({"graphics_mode": 2, "viewport_extent": (-1, -1)}, (4, 6, 20, 30)),
    ),
)
def test_only_a_mirrored_page_turns_the_box_that_a_figure_is_built_on(state, expected):
    mapping = Mapping(**state)
    left, top, right, bottom = expected
    for box in ((4, 6, 20, 30), (20, 30, 4, 6)):
        assert mapping.shape_box(*box) == expected
        assert mapping.shape_box(*box, clockwise=True) == (left, bottom, right, top)


@pytest.mark.parametrize("path", [False, True])
@pytest.mark.parametrize("pen", [(5, 0, 0), (0, 0, 0xFF)])
@pytest.mark.parametrize(
    "state", [{}, {"layout": 1}, {"graphics_mode": 2}, {"viewport_extent": (-64, 64), "viewport_origin": (64, 0)}]
)
@pytest.mark.parametrize("shape", ["rectangle", "ellipse", "round_rect", "arc", "chord", "pie"])
def test_a_shape_is_the_same_whichever_edges_of_its_box_come_first(shape, state, pen, path):
    def draw(left, top, right, bottom):
        dc = RasterContext(64, 64)
        dc.set_map_mode(8)
        dc.set_window_extent(64, 64)
        dc.set_viewport_extent(64, 64)
        for name, value in state.items():
            getattr(dc, f"set_{name}")(*(value if isinstance(value, tuple) else (value,)))
        dc.select_object(dc.create_pen(*pen))
        dc.select_object(dc.create_brush(0, 0xFF00, 0))
        if path:
            dc.begin_path()
        extra = {"rectangle": (), "ellipse": (), "round_rect": (9, 7)}.get(shape, (60, 5, 2, 50))
        getattr(dc, shape)(left, top, right, bottom, *extra)
        if path:
            dc.end_path()
            dc.stroke_and_fill_path()
        return dc.image.tobytes()

    expected = draw(5, 9, 56, 40)
    assert draw(56, 9, 5, 40) == draw(5, 40, 56, 9) == draw(56, 40, 5, 9) == expected


@pytest.mark.parametrize("width", (3, 4))
def test_an_inside_frame_pen_insets_each_corner_by_itself(width):
    mapping = Mapping(window_extent=(128, 128), viewport_extent=(142, 128))
    plain, inset = (mapping.shape_corners((8, 8, 40, 40), inside_frame=pen) for pen in (0, width))
    across = [corner[0] - outer[0] for corner, outer in zip(inset, plain, strict=True)]
    # An odd inset leaves the left and right edges a sixteenth out of upright.
    assert across == {3: [27, -26, -27, 26], 4: [36, -35, -36, 35]}[width]


@pytest.mark.parametrize(
    "layout,extent,expected", ((0, 48, 4), (1, 48, Fraction(7, 2)), (0, -48, Fraction(7, 2)), (1, -48, 4))
)
def test_pen_and_frame_consumers_share_layout_signed_scale(layout, extent, expected):
    mapping = Mapping(window_extent=(64, 64), viewport_extent=(extent, 72))
    mapping.set_layout(layout)
    sx, sy = mapping.linear_scale
    assert sx == Fraction(extent * (-1 if layout else 1), 64)
    assert sy == Fraction(9, 8)
    assert frame_footprint(5, 1, sx, sy)[0] == expected


@pytest.mark.parametrize(
    "wx,vx,extent,origin",
    ((0, 0, 96, 126), (3, 0, 96, 130.5), (0, 7, 96, 119), (3, 7, 96, 123.5), (3, 7, -96, 114.5), (3, 7, 64, 123)),
)
def test_native_transform_coefficients(wx, vx, extent, origin):
    mapping = Mapping(
        window_origin=(wx, -2), viewport_origin=(vx, 4), window_extent=(64, 128), viewport_extent=(extent, 128)
    )
    mapping.set_layout(1)
    numerator, denominator, translation = next(mapping._axes())
    assert numerator / denominator == -extent / 64
    assert translation == origin


@pytest.mark.parametrize(
    ("window", "pixels", "expected"),
    [
        # Halves round up at four sevenths, down at two thirds and four fifths.
        (224, (26, 14, 22, 1), (46, 25, 39, 2)),
        (192, (1, 35, 3), (1, 52, 4)),
        (160, (42, 2, 6), (52, 2, 7)),
        (176, (37, 8), (51, 11)),
        (128, (0, 1, 79), (0, 1, 79)),
        (65, (31, 33), (16, 17)),
    ],
)
def test_device_logical_point_inverts_the_float_page_scale(window, pixels, expected):
    mapping = Mapping(window_extent=(window, window), viewport_extent=(128, 128))
    assert tuple(mapping.device_logical_point(pixel, 0)[0] for pixel in pixels) == expected


def test_native_lp_to_dp_samples_at_fractional_scale():
    mapping = Mapping(window_origin=(3, -2), viewport_origin=(7, 4), window_extent=(64, 128), viewport_extent=(96, 128))
    mapping.set_layout(1)
    assert [mapping.point(x, x) for x in (-15, -3, -1, 0, 1, 3, 15, 127)] == [
        (146, -9),
        (128, 3),
        (125, 5),
        (124, 6),
        (122, 7),
        (119, 9),
        (101, 21),
        (-67, 133),
    ]


def test_layout_mode_transitions_retain_anisotropic_mode_until_explicit_reset():
    mapping = Mapping()
    mapping.set_mode(1)
    mapping.set_layout(1)
    assert mapping.mode == 8
    mapping.set_extent(window=True, x=64, y=128)
    assert mapping.window_extent == (64, 128)
    mapping.set_mode(1)
    assert mapping.mode == 8
    assert mapping.window_extent == mapping.viewport_extent == (1, 1)
    mapping.set_layout(0)
    assert mapping.mode == 8
    mapping.set_mode(1)
    assert mapping.mode == 1


@pytest.mark.parametrize("width", (17, 128, 203))
def test_surface_width_not_viewport_extent_defines_identity_reflection(width):
    dc = RasterContext(width, 12)
    dc.set_layout(1)
    dc.set_pixel(0, 0, 0)
    assert dc.image.getpixel((width - 1, 0)) == (0, 0, 0)
    assert dc.image.getpixel((0, 0)) == (255, 255, 255)


def test_layout_is_saved_with_mapping_not_baked_into_extents():
    dc = RasterContext(20, 12)
    dc.set_layout(9)
    dc.save_dc()
    dc.set_layout(0)
    dc.set_map_mode(1)
    dc.restore_dc(-1)
    assert dc.mapping.layout == 9
    assert dc.mapping.mode == 8
    assert dc.mapping.viewport_extent == (20, 12)


def test_the_two_unused_orientation_bits_turn_the_page_over_in_place():
    dc = RasterContext(20, 12)
    dc.set_viewport_origin(5, 0)
    dc.set_layout(0x18)
    assert dc.mapping.layout == 0x18 and dc.mapping.point(2, 3) == (7, 3)
    for layout in (2, 4, 6):
        dc.set_layout(layout)
        assert dc.mapping.point(2, 3) == (-7, 3)
        assert dc.state.arc_direction == 2
        dc.set_layout(0)
        assert dc.mapping.point(2, 3) == (7, 3)
        assert dc.state.arc_direction == 1


def test_points_clip_edges_and_displacements_have_distinct_contracts():
    mapping = Mapping()
    mapping.set_layout(1)
    assert mapping.device_point(8, 5) == (119, 5)
    assert mapping.clip_points([(8, 5)]) == [(120, 5)]
    assert mapping.clip_displacement(3, 2) == (-3, 2)
    assert mapping.vector(3, 2) == (-3, 2)


def test_the_distance_a_turned_clip_moves_is_in_single_precision():
    """The rows of ``emf-far-clips-unit``."""
    mapping = Mapping.pixels(graphics_mode=2, world=tuple(map(float32, (0.8, 0.6, -0.6, 0.8, 0.0, 0.0))))
    assert mapping.clip_displacement(-53687091, 40265318) == (-(2**26), 0)
    mapping = Mapping.pixels(graphics_mode=2, world=(1.0, 0.25, 0.5, 1.0, 0.0, 0.0))
    assert mapping.clip_displacement(-76695845, 19173961) == (-(2**26), -2)


def test_the_distance_a_scaled_clip_moves_is_in_single_precision():
    world = tuple(map(float32, (1.1, 0.0, 0.0, 0.7, 0.0, 0.0)))
    mapping = Mapping.pixels(graphics_mode=2, world=world)
    assert mapping.clip_displacement(3453723, -2325955) == (3799096, -1628169)


def test_clockwise_ellipse_matches_native_fixed_controls_not_reversed_ccw():
    curves = ellipse_cubics(76, 28, 117, 45, clockwise=True)
    assert curves[0] == ((1856, 576), (1856, 647), (1713, 704), (1536, 704))
    assert curves[1] == ((1536, 704), (1359, 704), (1216, 647), (1216, 576))
    ccw = ellipse_cubics(76, 28, 117, 45)
    assert curves != tuple(tuple(reversed(curve)) for curve in reversed(ccw))


def test_clockwise_arc_matches_native_28_4_controls():
    assert arc_cubics(76, 76, 117, 93, (-40, 70), (-3, 101), radial_bounds=(-33, 76, -6, 93), clockwise=True) == (
        ((1323, 1248), (1382, 1228), (1458, 1216), (1536, 1216)),
        ((1536, 1216), (1713, 1216), (1856, 1273), (1856, 1344)),
        ((1856, 1344), (1856, 1388), (1800, 1429), (1706, 1452)),
    )


@pytest.mark.parametrize(
    "mode,window",
    [
        (2, (2709, 2032)),
        (3, (27093, 20320)),
        (4, (1067, 800)),
        (5, (10667, 8000)),
        (6, (15360, 11520)),
        (7, (2709, 2032)),
    ],
)
def test_physical_modes_use_the_reference_bitmap_device(mode, window):
    mapping = Mapping()
    mapping.set_mode(mode)
    assert (mapping.window_extent, mapping.viewport_extent) == (window, (1024, -768))


def test_physical_modes_follow_the_mapping_device():
    device = ReferenceDevice(pixels=(1920, 1200), millimetres=(508, 318), dpi=(96, 96))
    mapping = Mapping(device=device)
    mapping.set_mode(2)
    assert (mapping.window_extent, mapping.viewport_extent) == ((5080, 3175), (1920, -1200))
    saved = replace(mapping)
    assert saved.device is device


@pytest.mark.parametrize(
    "device, viewport",
    (
        # A DC's device has the shape of its resolution, whatever its size.
        (dict(dpi=(96, 96)), (100, 100)),
        (dict(dpi=(96, 48)), (100, 50)),
        # Pixels twice as tall as wide: the same viewport is twice as tall physically.
        (dict(dpi=None), (100, 50)),
        (dict(dpi=None, micrometres=(250000, 200000)), (100, 63)),
    ),
)
def test_isotropic_fit_uses_the_device_pixel_shape(device, viewport):
    device = ReferenceDevice(pixels=(1000, 500), millimetres=(250, 250), **device)
    mapping = Mapping(mode=7, window_extent=(1, 1), viewport_extent=(1, 1), device=device)
    mapping.set_extent(window=False, x=100, y=100)
    assert mapping.viewport_extent == (100, 100)  # Not before the page is used.
    assert mapping.extents == ((1, 1), viewport)


def test_device_capabilities_must_be_positive():
    with pytest.raises(ValueError, match="must be positive"):
        ReferenceDevice(pixels=(0, 768))


def test_page_mapping_follows_a_rotating_world_transform():
    dc = RasterContext(40, 40)
    dc.set_graphics_mode(2)
    dc.set_world_transform(0.0, 1.0, -1.0, 0.0, 10.0, 0.0)
    dc.set_map_mode(8)
    dc.set_window_extent(1, 1)
    dc.set_viewport_extent(2, 2)
    # World first: (3, 1) -> (9, 3); then the page doubles it.
    assert dc.mapping.fixed_point(3, 1) == (18 * 16, 6 * 16)
