"""The background colour in the gaps of styled pens one pixel wide."""

import pytest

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
