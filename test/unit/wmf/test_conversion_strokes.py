"""What a wide pen covers more than once, or moves inside of a box, is the same in a WMF made of an EMF."""

import pytest
from PIL import ImageChops

from pillow_wmf import render, wmf
from pillow_wmf.constants import BS_HATCHED, BS_SOLID, PS_GEOMETRIC, PS_INSIDEFRAME, PS_SOLID, R2_COPYPEN, R2_NOT
from pillow_wmf.emf import Recorder

SIDE = 400
CROSSING = [(60, 60), (340, 340)], [(340, 60), (60, 340)]


def angle_arc(dc):
    dc.move_to(200, 200)
    dc.angle_arc(200, 200, 120, 20.0, 250.0)


def poly_polyline(dc):
    dc.poly_polyline(CROSSING)


def poly_draw(dc):
    dc.poly_draw([point for line in CROSSING for point in line], bytes((6, 2, 6, 2)))


def path(dc):
    dc.begin_path()
    poly_polyline(dc)
    dc.end_path()
    dc.stroke_path()


def differing(draw, pen, rop2):
    """How many pixels are others in the WMF."""
    dc = Recorder()
    dc.select_object(dc.ext_create_pen(pen[0] | PS_GEOMETRIC, 30, 0xFF, *pen[1:]))
    dc.set_rop2(rop2)
    draw(dc)
    metafile = dc.metafile(frame=dc.frame((0, 0, SIDE, SIDE)))
    images = [
        render(each.to_bytes(), (SIDE, SIDE)).convert("RGB") for each in (metafile, wmf.from_emf(metafile, embed=False))
    ]
    assert images[0].getextrema() != ((255, 255),) * 3
    return ImageChops.difference(*images).convert("L", (1, 1, 1, 0)).point(bool).histogram()[1]


@pytest.mark.parametrize("rop2", (R2_COPYPEN, R2_NOT))
@pytest.mark.parametrize("style", (PS_SOLID, PS_INSIDEFRAME))
def test_an_angle_arc_stays_on_its_circle_and_meets_its_line_once(style, rop2):
    assert differing(angle_arc, (style, BS_SOLID, 0, ()), rop2) < 500


@pytest.mark.parametrize("brush", ((BS_SOLID, 0), (BS_HATCHED, 4)), ids=("solid", "hatched"))
@pytest.mark.parametrize("draw", (poly_polyline, poly_draw, path))
def test_lines_of_one_call_that_cross_are_inverted_once(draw, brush):
    """The crossing alone has some 900 pixels."""
    assert differing(draw, (PS_SOLID, *brush, ()), R2_NOT) < 700
