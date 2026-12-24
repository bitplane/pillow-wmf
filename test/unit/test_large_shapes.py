"""A shape has as many points as its file has room for, so each may only take some bytes while it is drawn."""

import copy
import pickle
import random
import tracemalloc
from collections import deque
from functools import partial

import pytest

from pillow_wmf import geometry, render, widener
from pillow_wmf.constants import ALTERNATE, PS_DOT, PS_GEOMETRIC, PS_NULL, PS_SOLID, WINDING
from pillow_wmf.emf import Recorder
from pillow_wmf.emfplus import Points, aliased, antialias, drawing, widening
from pillow_wmf.emfplus.areas import Area
from pillow_wmf.emfplus.brushes import SolidBrush
from pillow_wmf.emfplus.constants import LineCap, LineJoin, LineStyle
from pillow_wmf.emfplus.inks import SolidInk
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.single import Matrix
from pillow_wmf.geometry import Curves, DevicePath, Lines, Outlines, coverage_spans, made
from pillow_wmf.points import PointArray, pack_points

COUNT = 12_000
SIZE = (32, 20)
POINTS = tuple((i % 37 - 2, i % 23 - 1) for i in range(COUNT))
SHAPES = {
    "polyline": POINTS,
    "polygon": POINTS,
    "poly_bezier_to": POINTS,
    "poly_polygon": tuple(POINTS[i : i + 3] for i in range(0, COUNT, 3)),
}
PENS = {
    "thin": lambda gdi: gdi.create_pen(PS_SOLID, 1, 255),
    "dotted": lambda gdi: gdi.create_pen(PS_DOT, 1, 255),
    "wide": lambda gdi: gdi.create_pen(PS_SOLID, 3, 255),
    "dashed": lambda gdi: gdi.ext_create_pen(PS_GEOMETRIC | PS_DOT, 2, 255),
}
# The sizes from which a shape counts as large.
SIZES = {
    geometry: ("SHORT_PATH", "FEW_POINTS", "MANY_FIGURES"),
    widener: ("PIECE_POINTS",),
    widening: ("PIECE_POINTS",),
    antialias: ("FEW_EDGES",),
}


def sizes(monkeypatch, value):
    for module, names in SIZES.items():
        for name in names:
            monkeypatch.setattr(module, name, value)


def bytes_a_point(draw, count=COUNT):
    tracemalloc.start()
    try:
        draw()
        return tracemalloc.get_traced_memory()[1] / count
    finally:
        tracemalloc.stop()


@pytest.mark.parametrize(
    "shape,pen",
    [
        ("polyline", "thin"),
        ("polyline", "dotted"),
        ("polyline", "wide"),
        ("polyline", "dashed"),
        ("polygon", "thin"),
        ("polygon", "wide"),
        ("poly_bezier_to", "wide"),
        ("poly_polygon", "wide"),
    ],
)
def test_a_point_takes_little_memory(shape, pen, monkeypatch):
    sizes(monkeypatch, 500)
    source = Recorder()
    source.select_object(PENS[pen](source))
    getattr(source, shape)(SHAPES[shape])
    data = source.to_bytes()
    render(Recorder().to_bytes(), SIZE)  # Fills what is only made once.
    assert bytes_a_point(lambda: render(data, SIZE)) < 220


GDIPLUS = {
    "lines": partial(drawing.DrawLines, pen=0),
    "polygon": partial(drawing.DrawLines, pen=0, closed=True),
    "beziers": partial(drawing.DrawBeziers, pen=0),
    "spline": partial(drawing.DrawClosedCurve, pen=0, tension=0.5),
}
FILLS = {
    "polygon": partial(drawing.FillPolygon, brush=0),
    "spline": partial(drawing.FillClosedCurve, brush=0, tension=0.5),
}


def spans(record, width=1.0, *, box=(0, 0, *SIZE), smooth=False, walks=True, **fields):
    """How GDI+ draws a record, filled if it has a brush."""
    ink = SolidInk(0xFF000000 if walks else 0x80000000)
    stage = aliased.Stage(Matrix(), Area(box), ink, grid=antialias.EIGHT_BY_FOUR if smooth else None)
    if hasattr(record, "brush"):
        return aliased.fill(record, stage)
    return aliased.stroke(record, Pen(width, SolidBrush(ink.color), **fields), stage)


@pytest.mark.parametrize("smooth", [False, True])
@pytest.mark.parametrize(
    "shape,width,dashes",
    [
        *((shape, width, LineStyle.SOLID) for shape in GDIPLUS for width in (1.0, 3.0)),
        ("lines", 1.0, LineStyle.DASH),
        ("lines", 3.0, LineStyle.DASH),
    ],
)
def test_a_point_of_gdiplus_takes_little_memory(shape, width, dashes, smooth, monkeypatch):
    sizes(monkeypatch, 200)
    count = 9_001
    record = GDIPLUS[shape](points=Points.integers(POINTS[:count]))
    draw = partial(spans, record, width, smooth=smooth, line_style=dashes)
    assert bytes_a_point(lambda: deque(draw(), 0), count) < (120 if shape == "spline" else 60)


@pytest.mark.parametrize("smooth", [False, True])
@pytest.mark.parametrize("shape", FILLS)
def test_a_point_of_an_area_of_gdiplus_takes_little_memory(shape, smooth, monkeypatch):
    sizes(monkeypatch, 200)
    count = 9_001
    record = FILLS[shape](points=Points.integers(POINTS[:count]))
    assert bytes_a_point(lambda: deque(spans(record, smooth=smooth), 0), count) < (120 if shape == "spline" else 60)


@pytest.mark.parametrize("seed", range(100))
def test_large_shapes_of_gdiplus_are_drawn_as_small_ones(seed, monkeypatch):
    chance = random.Random(seed)
    points = Points.integers([(chance.randint(-20, 50), chance.randint(-20, 40)) for _ in range(3 * 7 + 1)])
    record = chance.choice((*GDIPLUS.values(), *FILLS.values()))(points=points)
    draw = partial(
        spans,
        record,
        chance.choice((1.0, 4.0)),
        box=chance.choice(((0, 0, *SIZE), (5, 3, 20, 11))),
        smooth=chance.random() < 0.6,
        walks=chance.random() < 0.5,
        join=chance.choice(list(LineJoin)),
        start_cap=chance.choice((LineCap.FLAT, LineCap.ROUND, LineCap.ARROW_ANCHOR)),
        end_cap=chance.choice((LineCap.FLAT, LineCap.SQUARE, LineCap.TRIANGLE)),
        line_style=chance.choice((LineStyle.SOLID, LineStyle.DASH, LineStyle.DOT)),
    )
    small = list(draw())
    sizes(monkeypatch, 4)
    monkeypatch.setattr(geometry, "_EDGE_BYTES", 1 << 20)
    monkeypatch.setattr(antialias, "EDGE_BYTES", 1 << 20)
    assert list(draw()) == small and small


@pytest.mark.parametrize("seed", range(30))
def test_large_shapes_are_drawn_as_small_ones(seed, monkeypatch):
    chance = random.Random(seed)

    def points(count):
        return tuple((chance.randint(-20, 50), chance.randint(-20, 40)) for _ in range(count))

    source = Recorder()
    for _ in range(8):
        style = chance.choice(
            (PS_SOLID, PS_DOT, PS_NULL, PS_GEOMETRIC | PS_DOT, PS_GEOMETRIC | chance.choice(range(3)) << 12)
        )
        source.select_object(
            source.ext_create_pen(style, chance.randint(1, 6) if style >> 16 else 1, chance.getrandbits(24))
        )
        source.select_object(source.create_brush(0, chance.getrandbits(24), 0))
        source.set_rop2(chance.choice((13, 13, 10)))
        source.set_polygon_fill_mode(chance.choice((ALTERNATE, WINDING)))
        match chance.randrange(5):
            case 0:
                source.polyline(points(chance.randint(2, 40)))
            case 1:
                source.polygon(points(chance.randint(2, 40)))
            case 2:
                source.poly_polygon(tuple(points(chance.randint(2, 9)) for _ in range(5)))
            case 3:
                source.poly_bezier(points(3 * chance.randint(1, 9) + 1))
            case 4:
                source.poly_polyline(tuple(points(chance.randint(2, 9)) for _ in range(5)))
    data = source.to_bytes()
    small = render(data, SIZE).tobytes()
    sizes(monkeypatch, 4)
    monkeypatch.setattr(geometry, "_EDGE_BYTES", 1 << 20)
    assert render(data, SIZE).tobytes() == small


@pytest.mark.parametrize("seed", range(20))
def test_many_outlines_cover_what_few_do(seed, monkeypatch):
    chance = random.Random(seed)
    outlines = [[(chance.randint(-99, 500), chance.randint(-99, 400)) for _ in range(5)] for _ in range(6)]
    counts = tuple(chance.randint(1, 3) for _ in outlines)

    def runs():
        together = Outlines(*SIZE)
        for points, count in zip(outlines, counts, strict=True):
            together.add(points, count)
        box = (3, 2, 30, 19)
        return together.runs(), *(coverage_spans(outlines, *box, fill_mode=mode, counts=counts) for mode in (1, 2))

    few = runs()
    sizes(monkeypatch, 8)
    monkeypatch.setattr(geometry, "_EDGE_BYTES", 1 << 20)
    assert runs() == few and few[0]


def test_an_array_of_points_serves_as_a_tuple():
    expected = ((1, 2), (-3, 4), (5, -6), (7, 8))
    points = PointArray(expected)
    assert points == expected and expected == points and points == PointArray(expected, "h")
    assert points != expected[:-1] and points != list(expected)
    assert len({points, expected}) == 1
    assert (len(points), points[0], points[-1]) == (4, (1, 2), (7, 8))
    assert points[1:] == expected[1:] and points[::-2] == expected[::-2] and points.part(1, 3) == expected[1:3]
    assert points + expected == expected + points == points + points == expected * 2
    assert [*reversed(points)] == [*reversed(expected)] and (5, -6) in points and points.index((-3, 4)) == 1
    assert repr(points) == repr(expected)
    assert copy.deepcopy(points) == pickle.loads(pickle.dumps(points)) == expected
    together = [(0, 0)]
    together += points
    assert together == [(0, 0), *expected]
    with pytest.raises(IndexError):
        points[4]


def test_points_are_read_and_written_with_the_lowest_byte_first():
    data = bytes((1, 0, 2, 0, 0xFF, 0xFF, 0, 1))
    points = PointArray.from_bytes(data, "h")
    assert points == ((1, 2), (-1, 256))
    assert pack_points(points, "hh") == pack_points(tuple(points), "hh") == data
    assert pack_points(points, "ii") == pack_points(PointArray(points), "ii")


@pytest.mark.parametrize("closed", [False, True])
def test_the_lines_and_curves_of_points_serve_as_tuples(closed):
    points = tuple((i, i * i) for i in range(7))
    lines = Lines(points, closed)
    expected = tuple(zip(points, points[1:] + points[:closed], strict=False))
    assert (tuple(lines), len(lines), lines[-1], lines[1:3]) == (expected, len(expected), expected[-1], expected[1:3])
    assert lines == expected and hash(lines) == hash(expected) and not Lines(())
    curves = Curves(points)
    assert tuple(curves) == (points[:4], points[3:]) == (curves[0], curves[-1]) and len(curves) == 2


def test_many_items_are_made_when_they_are_read(monkeypatch):
    monkeypatch.setattr(geometry, "MANY_FIGURES", 3)
    paths = made(DevicePath.polyline, [POINTS[:3]] * 4)
    assert paths[0] is not paths[0] and len(paths) == 4
    assert tuple(paths) == made(DevicePath.polyline, [POINTS[:3]] * 2) * 2 == paths[:]


def test_a_path_whose_points_all_differ_is_flat():
    path = DevicePath.polyline(POINTS[:4], closed=True)
    assert path.flattened() is path
    again = DevicePath.polyline((*POINTS[:4], POINTS[3]), closed=True)
    assert again.flattened() == path
