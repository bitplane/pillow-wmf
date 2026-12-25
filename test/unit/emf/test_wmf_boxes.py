"""The boxes that ``emf.from_wmf`` records, which a replay has to draw as the WMF does."""

import io

import pytest
from PIL import Image, ImageChops, ImageOps

from pillow_wmf.emf import from_wmf
from pillow_wmf.emf.fixed import Rectangle, SetWindowExtEx
from pillow_wmf.objects import BitmapData, EncodedText, FontRequest, RegionGeometry
from pillow_wmf.rendering import render
from pillow_wmf.wmf import Recorder


def drawing(draw, window, origin=(0, 0)):
    recorder = Recorder()
    recorder.set_map_mode(8)
    recorder.set_window_origin(*origin)
    recorder.set_window_extent(*window)
    draw(recorder)
    return recorder.metafile()


def off(source, enlarged=1) -> int:
    """How many pixels differ at the size of the picture itself, or so many times that."""
    with Image.open(io.BytesIO(source.to_bytes())) as image:
        size = image.width * enlarged, image.height * enlarged
    pictures = (render(x.to_bytes(), size, playback="gdi").convert("RGB") for x in (source, from_wmf(source)))
    difference = ImageChops.difference(*pictures).convert("L")
    return sum(difference.histogram()[1:])


SHAPES = {
    "rectangle": lambda r, *box: r.rectangle(*box),
    "ellipse": lambda r, *box: r.ellipse(*box),
    "round": lambda r, *box: r.round_rect(*box, 7, 5),
    "pie": lambda r, *box: r.pie(*box, box[2], box[1], box[0], box[1]),
}
SMALL = BitmapData.from_image(Image.frombytes("RGB", (2, 2), bytes(range(0, 240, 20))))
PENS = {"thin": (0, 0), "none": (5, 0), "wide": (0, 3), "inside": (6, 3)}


@pytest.mark.parametrize("window", [(100, 75), (292, 292), (1232, 816), (1024, 768), (300, -200), (9000, 7000)])
@pytest.mark.parametrize("pen", PENS)
@pytest.mark.parametrize("shape", SHAPES)
def test_a_shape_covers_the_pixels_that_the_wmf_does(shape, pen, window):
    wide, high = window

    def draw(r):
        r.select_object(r.create_pen(PENS[pen][0], PENS[pen][1] * max(1, abs(wide) // 300), 0x2040A0))
        r.select_object(r.create_brush(0, 0x30C060, 0))
        for i in range(3):
            left, top = wide * (5 + 31 * i) // 100, high * (7 + 29 * i) // 100
            SHAPES[shape](r, left, top, left + wide * 23 // 100, top + high * 21 // 100)

    assert off(drawing(draw, window)) == 0


def test_an_enlarged_rectangle_stays_near():
    """An edge is at most half a pixel of the WMF from where it was rounded to, and the last one is left out."""

    def draw(r):
        r.select_object(r.create_pen(5, 0, 0))
        r.select_object(r.create_brush(0, 0x30C060, 0))
        r.rectangle(10, 10, 90, 60)

    source = drawing(draw, (100, 75))
    for scale in (2, 5):
        size = 1024 * scale, 768 * scale
        boxes = (
            ImageOps.invert(render(x.to_bytes(), size, playback="gdi").convert("RGB")).getbbox()
            for x in (source, from_wmf(source))
        )
        assert max(abs(edge - other) for edge, other in zip(*boxes, strict=True)) <= 1.5 * scale


def test_a_curve_without_an_outline_a_pixel_wide_is_nothing():
    def draw(r):
        r.select_object(r.create_pen(5, 0, 0))
        r.select_object(r.create_brush(0, 0x30C060, 0))
        r.ellipse(100, 100, 101, 140)
        r.ellipse(200, 100, 203, 140)

    assert off(drawing(draw, (1024, 768))) == 0


def everything(r):
    r.select_object(r.create_brush(2, 0xC03020, 4))
    r.rectangle(10, 8, 40, 30)
    r.offset_window_origin(-2, 3)
    r.scale_window_extent(2, 1, 2, 1)
    r.select_object(r.create_font(FontRequest(-9, 4, 0, 0, 400, face_name="Liberation Sans")))
    r.text_out(60, 20, EncodedText(b"Seven"))
    r.ext_text_out(60, 40, EncodedText(b"Far"), 2, (55, 35, 120, 55), (9, 12, 9))
    r.move_to(5, 60)
    r.line_to(60, 65)
    r.polygon(((70, 60), (100, 62), (80, 90)))
    r.poly_polygon((((110, 60), (130, 62), (115, 90)), ((120, 65), (125, 66), (121, 70))))
    r.pat_blt(140, 20, 20, 15, 0xF00021)
    r.stretch_dib(140, 50, 30, 20, 0, 0, 2, 2, 0xCC0020, 0, SMALL)
    r.paint_region(r.create_region(RegionGeometry(((10, 100, 60, 120), (20, 120, 50, 130)))))
    r.save_dc()
    r.intersect_clip_rect(80, 100, 120, 120)
    r.offset_clip_region(2, 3)
    r.ellipse(70, 90, 130, 125)
    r.restore_dc(-1)
    r.set_pixel(150, 120, 0x0000FF)


def test_a_finer_page_moves_nothing_else():
    """A unit is eight pixels, and an edge of the rectangle is one pixel before that of the WMF."""
    source = drawing(everything, (128, 96))
    assert max(r.cx for r in from_wmf(source).records if isinstance(r, SetWindowExtEx)) >= 128 * 8
    assert off(source) == 0


def test_a_page_as_fine_as_the_pixels_stays():
    records = from_wmf(drawing(lambda r: r.rectangle(100, 100, 300, 200), (16384, 12288))).records
    assert {r.cx for r in records if isinstance(r, SetWindowExtEx)} <= {1024, 16384}
    assert sum(isinstance(r, Rectangle) for r in records) == 1


def test_windows_keeps_the_page_of_the_wmf():
    records = from_wmf(drawing(everything, (128, 96)), as_windows=True).records
    assert {r.cx for r in records if isinstance(r, SetWindowExtEx)} <= {1024, 128, 256}
