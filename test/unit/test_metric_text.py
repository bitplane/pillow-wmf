"""Native text drawn directly on the pages in metric units, which run upward.

``metric_text.json`` holds the pixels the ``glyph-transforms`` probe read
back: "AB" (#) on its opaque background (+), from the middle of a 96x96
surface. A metafile cannot show these, as its playback scales such pages.
"""

import json
from pathlib import Path

import pytest

from pillow_wmf import FontCollection, FontFace, RasterContext
from pillow_wmf.objects import FontRequest

CASES = json.loads(Path(__file__).with_name("metric_text.json").read_text())
FONT = Path(__file__).parents[1] / "fonts/layout.ttf"


def name(case):
    keys = ("map_mode", "graphics_mode", "alignment", "angle", "underline")
    return "-".join(str(value) for value in (*(case[key] for key in keys), *case["world"]))


@pytest.mark.parametrize("case", CASES, ids=name)
def test_metric_pages_keep_text_upright(case):
    dc = RasterContext(96, 96, fonts=FontCollection([FontFace.from_path(FONT)]), trace_calls=False)
    dc.set_graphics_mode(case["graphics_mode"])
    dc.set_map_mode(case["map_mode"])
    dc.set_viewport_origin(48, 48)
    if case["graphics_mode"] == 2:
        dc.set_world_transform(*case["world"], 0.0, 0.0)
    request = FontRequest(
        height=case["height"],
        escapement=case["angle"],
        orientation=case["angle"],
        weight=400,
        underline=case["underline"],
        quality=3,
        face_name="Pillow WMF Test",
    )
    dc.select_object(dc.create_font(request))
    dc.set_text_alignment(case["alignment"])
    dc.set_background_mode(2)
    dc.set_background_color(0x00FF00)
    dc.text_out(0, 0, "AB")
    colours = {(0, 0, 0): "#", (0, 255, 0): "+"}
    image = dc.image.convert("RGB")
    drawn = {(x, y): image.getpixel((x, y)) for y in range(96) for x in range(96)}
    native = {(x0 + i, y): c for y, x0, mask in case["rows"] for i, c in enumerate(mask) if c != " "}
    assert {point: colours[colour] for point, colour in drawn.items() if colour != (255, 255, 255)} == native
