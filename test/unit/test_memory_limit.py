"""A record may only take hundreds of times its size in memory while that is not much."""

import struct
from functools import partial
from pathlib import Path

import pytest

from pillow_wmf import FontCollection, FontFace, Limits, budget, limits, render
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.constants import PS_SOLID
from pillow_wmf.emf import Recorder
from pillow_wmf.emfplus import Points, Writer, drawing, fixed
from pillow_wmf.emfplus.brushes import PathGradientBrush, SolidBrush
from pillow_wmf.emfplus.constants import CombineMode, LineStyle
from pillow_wmf.emfplus.objects import Font
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.regions import Region
from pillow_wmf.objects import BitmapData, RegionGeometry

COUNT = 3000
SIZE = 60, 40
RED = 0xFFFF0000
POINTS = tuple((i * 7 % 60, i * 5 % 40) for i in range(COUNT))
FONTS = FontCollection([FontFace.from_path(Path(__file__).parents[1] / "fonts/layout.ttf")])


def text(gdi):
    gdi.text_out(0, 0, "a" * COUNT)


def outline(gdi):
    gdi.begin_path()
    gdi.polyline(POINTS)
    gdi.end_path()


def widened(gdi):
    gdi.select_object(gdi.create_pen(PS_SOLID, 3, 255))
    outline(gdi)
    gdi.widen_path()


def saves(gdi):
    for _ in range(COUNT):
        gdi.save_dc()


def poly_draw(gdi):
    gdi.poly_draw(POINTS, b"\x06" + b"\x02" * (COUNT - 1))


def poly_polygon(gdi):
    gdi.poly_polygon((POINTS[:3],) * COUNT)


def gradient(gdi):
    gdi.gradient_fill(0, tuple((*point, 0, 0, 0, 0) for point in POINTS), ((0, 1),))


def region(gdi):
    boxes = RegionGeometry(tuple((0, 2 * i, 9, 2 * i + 1) for i in range(COUNT)))
    gdi.fill_region(gdi.create_region(boxes), gdi.create_brush(0, 255, 0))


def string(writer):
    font = writer.define(0, Font(9.0, 2, 0, "Arial"))
    writer.add(drawing.DrawString(RED, 0xFFFFFFFF, (0, 0, 60, 40), "a" * COUNT, font=font, color_brush=True))


def glyphs(writer):
    font, at = writer.define(0, Font(9.0, 2, 0, "Arial")), Points.floats(POINTS)
    writer.add(drawing.DrawDriverString(RED, 5, (97,) * COUNT, at, None, font=font, color_brush=True))


def rectangles(writer):
    writer.add(drawing.FillRects(RED, tuple((*point, 1, 1) for point in POINTS), color_brush=True))


def path_gradient(writer):
    brush = PathGradientBrush(0, RED, (30, 20), (RED, 0xFF0000FF) * (COUNT // 2), Points.floats(POINTS))
    writer.add(drawing.FillRects(writer.define(0, brush), ((0, 0, 60, 40),)))


def plus_region(writer):
    area = Region.infinite()
    for _ in range(9):
        area = Region.combined(CombineMode.UNION, area, area)
    writer.add(fixed.FillRegion(RED, region=writer.define(0, area), color_brush=True))


def compound(writer):
    parts = tuple(i / (COUNT - 1) for i in range(COUNT))
    writer.define(0, Pen(9.0, SolidBrush(RED), compound=parts))
    writer.add(drawing.DrawLines(Points.floats(POINTS[:2]), pen=0))


def dashes(writer):
    writer.define(0, Pen(3.0, SolidBrush(RED), line_style=LineStyle.DOT))
    writer.add(drawing.DrawLines(Points.floats(POINTS), pen=0))


def containers(writer):
    writer.add(*[fixed.Save(1)] * COUNT)


def wide_curve(writer):
    writer.define(0, Pen(5.0, SolidBrush(RED)))
    writer.add(drawing.DrawClosedCurve(0.5, Points.floats(POINTS), pen=0))


GDI = [text, outline, widened, saves, poly_draw, poly_polygon, gradient, region]
GDIPLUS = [string, glyphs, rectangles, path_gradient, plus_region, compound, dashes, containers, wide_curve]


def data_of(draw) -> bytes:
    if draw in GDI:
        source = Recorder()
        source.rectangle(0, 0, *SIZE)
        draw(source)
        return source.to_bytes()
    writer = Writer()
    draw(writer)
    return writer.metafile(bounds=(0, 0, 59, 39), frame=(0, 0, 1500, 1000)).to_bytes()


@pytest.mark.parametrize("draw", [*GDI, *GDIPLUS])
def test_what_takes_much_memory_is_limited_by_the_largest_file(draw, monkeypatch):
    data = data_of(draw)
    drawn = partial(render, data, SIZE, fonts=FONTS)
    expected = drawn()
    monkeypatch.setattr(budget, "MAX_MEMORY", 1 << 16)
    monkeypatch.setattr(budget, "MEMORY_SHARE", 0)
    with pytest.raises(ResourceLimitError, match="a larger max_bytes raises"):
        drawn()
    monkeypatch.setattr(budget, "MEMORY_SHARE", limits.MEMORY_SHARE)
    assert drawn().tobytes() == expected.tobytes()


def test_a_bitmap_of_many_bytes_may_not_have_any_number_of_pixels(monkeypatch):
    header = struct.pack("<IiiHHIIiiII", 40, 4096, 1024, 1, 1, 0, 0, 0, 0, 2, 0)
    source = Recorder()
    pixels = BitmapData("dib", header + bytes(8 + 4096 * 1024 // 8))
    source.stretch_dib(0, 0, *SIZE, 0, 0, 4096, 1024, 0xCC0020, 0, pixels)
    drawn = partial(render, source.to_bytes(), SIZE)
    small, enough = Limits(max_bitmap_pixels=1 << 21), Limits(max_bitmap_pixels=1 << 22)
    monkeypatch.setattr(limits, "BITMAP_SHARE", 1 << 18)
    drawn(limits=small)
    monkeypatch.setattr(limits, "MAX_GROWN_BITMAP", 1 << 21)
    with pytest.raises(ResourceLimitError, match="a larger max_bitmap_pixels raises"):
        drawn(limits=small)
    drawn(limits=enough)
