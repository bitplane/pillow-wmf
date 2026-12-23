"""Native ArcTo, AngleArc, Arc, Chord and Pie pixels in both graphics modes and directions.

``compatible_arcs.json`` holds the pixels the ``compatible-arcs`` probe read
back: a pen, the stock one-pixel pen unless given, moves to (5, 90), draws one call, then
a line to (90, 90), on a 96x96 surface whose viewport is 96x96 and whose window
is given, or adds them to a path and strokes that.
"""

import json
from pathlib import Path

import pytest
from PIL import ImageChops

from pillow_wmf.raster import RasterContext

CASES = json.loads(Path(__file__).with_name("compatible_arcs.json").read_text())


def name(case):
    words = [case[key] for key in ("call", "mode")] + case["window"] + [case["direction"], case["arguments"][0]]
    return "-".join(map(str, words)) + f"-pen{case.get('pen', 1)}" + "-path" * case.get("path", False)


@pytest.mark.parametrize("case", CASES, ids=name)
def test_arcs_match_native_pixels(case):
    dc = RasterContext(96, 96, trace_calls=False)
    dc.set_map_mode(8)
    dc.set_window_extent(*case["window"])
    dc.set_viewport_extent(96, 96)
    dc.set_viewport_origin(*case.get("origin", (0, 0)))
    dc.set_graphics_mode(case["mode"])
    dc.set_arc_direction(case["direction"])
    if case.get("pen", 1) > 1:
        dc.select_object(dc.create_pen(0, case["pen"], 0))
    if case.get("path"):
        dc.begin_path()
    dc.move_to(5, 90)
    getattr(dc, case["call"])(*case["arguments"])
    dc.line_to(90, 90)
    if case.get("path"):
        dc.end_path()
        dc.stroke_path()
    native = {(x0 + i, y) for y, x0, mask in case["rows"] for i, c in enumerate(mask) if c == "#"}
    image = dc.image
    assert {(x, y) for y in range(96) for x in range(96) if image.getpixel((x, y)) != (255, 255, 255)} == native


def filled_ellipse(pen_style, box, translation=0.0):
    """The box that a GM_ADVANCED ellipse of black covers, right and bottom exclusive."""
    dc = RasterContext(96, 96, trace_calls=False)
    dc.set_map_mode(1)
    dc.set_graphics_mode(2)
    dc.set_world_transform(1.0, 0.0, 0.0, 1.0, translation, 0.0)
    dc.select_object(dc.create_pen(pen_style, 1, 0xFF0000))
    dc.select_object(dc.create_brush(0, 0, 0))
    dc.ellipse(*box)
    return ImageChops.invert(dc.image.convert("L")).getbbox()


def test_null_pens_widen_a_box_of_whole_pixels():
    """The fill then reaches the box's edges, where it otherwise stops short of the right and bottom ones."""
    assert filled_ellipse(5, (32, 40, 80, 60)) == (32, 40, 81, 61)
    assert filled_ellipse(5, (80, 60, 32, 40)) == (32, 40, 81, 61)
    assert filled_ellipse(5, (32, 40, 80, 60), translation=0.25) == (33, 41, 81, 60)
