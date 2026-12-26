"""Boxes with wide pens draw the same pixels in a WMF made of an EMF, also on a page stretched by a little."""

import pytest
from PIL import ImageChops

from pillow_wmf import render, wmf
from pillow_wmf.constants import MM_ANISOTROPIC, PS_INSIDEFRAME, PS_SOLID
from pillow_wmf.emf import Recorder

PAGE = 400, 400


def differing(name, viewport, style, width):
    """How many pixels of a figure are others in the WMF, and in how many it is drawn."""
    dc = Recorder()
    dc.set_map_mode(MM_ANISOTROPIC)
    dc.set_window_extent(*PAGE)
    dc.set_viewport_extent(*viewport)
    dc.select_object(dc.create_pen(style, width, 0xFF))
    box = 20, 20, 150, 120
    getattr(dc, name)(*box, *((30, 40) if name == "round_rect" else ()))
    metafile = dc.metafile(frame=dc.frame((0, 0, *viewport)))
    drawn, converted = (
        render(each.to_bytes(), viewport).convert("RGB") for each in (metafile, wmf.from_emf(metafile, embed=False))
    )
    pixels = [
        image.convert("L", (1, 1, 1, 0)).point(bool).histogram()[1]
        for image in (ImageChops.difference(drawn, converted), ImageChops.invert(drawn))
    ]
    assert pixels[1]
    return pixels


@pytest.mark.parametrize("width", (2, 3, 5, 8, 12))
@pytest.mark.parametrize("style", (PS_SOLID, PS_INSIDEFRAME))
@pytest.mark.parametrize("viewport", ((400, 400), (401, 400), (430, 430)), ids=str)
def test_a_rectangle_draws_the_same_pixels(viewport, style, width):
    assert differing("rectangle", viewport, style, width)[0] == 0


@pytest.mark.parametrize("width", (2, 5, 8))
@pytest.mark.parametrize("viewport", ((401, 400), (405, 400), (420, 400)), ids=str)
@pytest.mark.parametrize("name", ("ellipse", "round_rect"))
def test_a_curve_lies_as_near_as_whole_pixels_allow(name, viewport, width):
    assert differing(name, viewport, PS_INSIDEFRAME, width)[0] < 200


def test_a_pen_thinner_than_two_pixels_stays_a_hairline():
    """It is one and a half pixels wide across, and one upright. Those of a WMF are round."""
    assert differing("rectangle", (600, 400), PS_SOLID, 1)[0] == 0
