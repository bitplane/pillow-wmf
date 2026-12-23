"""The background colour in the gaps of styled pens one pixel wide."""

import pytest

from pillow_wmf.constants import MM_ANISOTROPIC, MM_TEXT
from pillow_wmf.raster import RasterContext

RED, WHITE, YELLOW = (255, 0, 0), (255, 255, 255), (255, 255, 0)


@pytest.mark.parametrize("extended", [False, True])
@pytest.mark.parametrize("mode, opaque", [(1, False), (2, True)])
def test_only_create_pen_has_opaque_gaps(extended, mode, opaque):
    context = RasterContext(40, 4, trace_calls=False)
    context.set_background_mode(mode)
    context.set_background_color(0x00FFFF)
    context.select_object(context.ext_create_pen(1, 1, 0x0000FF) if extended else context.create_pen(1, 0, 0x0000FF))
    context.polyline(((0, 2), (40, 2)))
    colors = {context.image.getpixel((x, 2)) for x in range(40)}
    assert colors == {RED, YELLOW if opaque and not extended else WHITE}


def moved_on(page):
    """How far along its style a dashed pen is, after a line of nine pixels and then a call."""
    context = RasterContext(40, 40, trace_calls=False)
    context.set_graphics_mode(2)
    context.set_map_mode(MM_ANISOTROPIC)
    context.set_window_extent(1, 1)
    context.set_viewport_extent(1, 1)
    context.select_object(context.create_pen(1, 0, 0))
    context.move_to(2, 2)
    context.line_to(11, 2)
    page(context)
    return context._state.dash[1]


@pytest.mark.parametrize(
    "page",
    [
        lambda dc: dc.move_to(11, 2),
        lambda dc: dc.set_map_mode(MM_TEXT),
        lambda dc: dc.set_window_extent(2, 1),
        lambda dc: dc.set_viewport_extent(2, 1),
        lambda dc: dc.scale_window_extent(1, 1, 1, 1),
        lambda dc: dc.scale_viewport_extent(1, 1, 1, 1),
        lambda dc: dc.set_world_transform(1, 0, 0, 1, 5, 0),
        lambda dc: dc.modify_world_transform(1, 0, 0, 1, 5, 0, 2),
        lambda dc: dc.set_layout(1),
    ],
)
def test_a_new_scale_or_position_starts_the_dashes_again(page):
    assert moved_on(page) == 0


@pytest.mark.parametrize(
    "page",
    [
        lambda dc: dc.set_map_mode(MM_ANISOTROPIC),
        lambda dc: dc.set_map_mode(99),
        lambda dc: dc.set_window_extent(1, 1),
        lambda dc: dc.set_viewport_extent(0, 1),
        lambda dc: dc.scale_window_extent(1, 0, 1, 1),
        lambda dc: dc.set_world_transform(1, 0, 0, 1, 0, 0),
        lambda dc: dc.modify_world_transform(1, 0, 0, 1, 0, 0, 2),
        lambda dc: dc.set_layout(8),
        lambda dc: dc.set_window_origin(3, 3),
        lambda dc: dc.set_viewport_origin(3, 3),
        lambda dc: dc.offset_window_origin(3, 3),
        lambda dc: dc.offset_viewport_origin(3, 3),
        lambda dc: dc.set_brush_origin(3, 3),
        lambda dc: (dc.begin_path(), dc.move_to(11, 2), dc.abort_path()),
    ],
)
def test_the_dashes_carry_on_over_what_changes_no_scale(page):
    assert moved_on(page) == 9
