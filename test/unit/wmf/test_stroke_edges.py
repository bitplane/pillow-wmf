"""Native-confirmed clipping behaviour for connected styled paths.

All 32 crop pairs were rendered independently by Windows GDI.
See scripts/probe-windows-edge-cases.py for the oracle check.
"""

import pytest

from pillow_wmf import RasterContext


def test_cosmetic_xor_retracing_preserves_repeated_pixel_visits():
    context = RasterContext(128, 128)
    context.select_object(context.create_pen(0, 1, 0x00FFFFFF))
    context.set_rop2(7)
    context.polyline(((8, 16), (80, 16), (8, 16)))
    assert context.image.getpixel((32, 16)) == (255, 255, 255)
    assert context.image.getpixel((8, 16)) == (0, 0, 0)


def test_opaque_style_foreground_has_priority_over_retraced_gap():
    context = RasterContext(128, 128)
    context.select_object(context.create_pen(4, 1, 0))
    context.set_background_color(0x000000FF)
    context.polyline(((8, 16), (80, 16), (8, 16)))
    # Forward phase 8 is foreground, return phase 64 is a gap.
    assert context.image.getpixel((16, 16)) == (0, 0, 0)


@pytest.mark.parametrize("style", (1, 2, 3, 4))
@pytest.mark.parametrize("background", (1, 2))
@pytest.mark.parametrize("transpose", (False, True))
@pytest.mark.parametrize("reverse", (False, True))
def test_connected_dash_clipping_matches_larger_surface_crop(style, background, transpose, reverse):
    points = ((0, -20), (10, -10), (30, 10), (40, 20), (20, 40), (10, 20))
    if transpose:
        points = tuple((y, x) for x, y in points)
    if reverse:
        points = points[::-1]
    small, large = RasterContext(32, 32), RasterContext(96, 96)
    for context in (small, large):
        context.select_object(context.create_pen(style, 1, 0))
        context.set_background_mode(background)
        context.set_background_color(0x0000FF)
    small.polyline(points)
    large.polyline(tuple((x + 32, y + 32) for x, y in points))
    assert small.image.tobytes() == large.image.crop((32, 32, 64, 64)).tobytes()
