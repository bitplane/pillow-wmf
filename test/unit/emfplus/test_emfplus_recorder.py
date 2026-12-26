"""The recorder makes the files that GDI+ makes of the same calls.

The files in ``recordings`` are those of the scenarios with the same names in
``scripts/probe-windows-emfplus-recording.py`` and ``emfplus_recording_cases.py``.
"""

import subprocess
import sys
from dataclasses import replace
from pathlib import Path as FilePath

import pytest

import pillow_wmf
from pillow_wmf import Metafile, PlaceableHeader, emf, emfplus, render
from pillow_wmf.constants import GM_ADVANCED, LAYOUT_RTL
from pillow_wmf.emf.variable import Comment
from pillow_wmf.emfplus import Recorder, assemble, payloads
from pillow_wmf.emfplus.brushes import HatchBrush, SolidBrush
from pillow_wmf.emfplus.constants import (
    VERSION_1,
    CombineMode,
    LineCap,
    LineJoin,
    LineStyle,
    MetafileType,
    PixelFormat,
    UnitType,
)
from pillow_wmf.emfplus.drawing import DrawImagePoints
from pillow_wmf.emfplus.dual_leftovers import CLOSING, closing_transfer
from pillow_wmf.emfplus.effects import Blur
from pillow_wmf.emfplus.image_geometry import Extent
from pillow_wmf.emfplus.images import Bitmap, MetafileImage
from pillow_wmf.emfplus.metafile_images import whole_pixels
from pillow_wmf.emfplus.objects import Font, StringFormat
from pillow_wmf.emfplus.paths import Path
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.regions import Region
from pillow_wmf.emfplus.system import Object
from pillow_wmf.gdi import InvalidOperation, UnsupportedOperation

RECORDINGS = FilePath(__file__).resolve().parent / "recordings"
FRAME = 0, 0, 3361, 3357
RED, GREEN, BLUE, BLACK, GLASS = 0xFFFF0000, 0xFF00A000, 0xFF0000FF, 0xFF000000, 0x800000FF
PEN = Pen(3.0, SolidBrush(BLACK))
EMPTY = 0, 0, -1, -1


def recorded(name):
    return (RECORDINGS / f"{name}.emf").read_bytes()


def read(data):
    """The EMF+ records, each split object whole."""
    return list(assemble(record for _, payload in payloads(Metafile.from_bytes(data)) for record in payload.records))


def objects(records):
    return [record.interpret() for record in records if isinstance(record, Object)]


def without_slots(records):
    """The records with their objects in place of the slots, which can't be told from a file alone."""
    table, result = {}, []
    for record in records:
        if isinstance(record, Object):
            table[record.object_id] = record.data
            continue
        values = vars(record) | {"kind": type(record)}
        for name in ("brush", "pen", "path", "region", "image", "attributes", "font", "format"):
            if name in values and not (name == "brush" and values.get("color_brush")):
                values[name] = table.get(values[name])
        result.append(values)
    return result


def without_closing(file):
    """A file of Windows without the transfer at its end, by which GDI+ makes GDI find the bounds."""
    end = max(index for index, record in enumerate(file.records) if isinstance(record, Comment))
    for start in range(max(end - CLOSING, 0), end):
        if closing_transfer(file.records[start:end]):
            size = sum(len(record.to_bytes()) for record in file.records[start:end])
            header = replace(
                file.header, size=file.header.size - size, record_count=file.header.record_count - (end - start)
            )
            return replace(file, header=header, records=(*file.records[:start], *file.records[end:]))
    return file


def names(recorder):
    return [type(record).__name__ for record in read(recorder.to_bytes())]


# What Windows writes


def states(r):
    def paint():
        r.fill_rectangle(BLUE, (4, 4, 20, 10))

    first = r.save()
    r.translate_world_transform(20, 10)
    r.rotate_world_transform(30, append=True)
    paint()
    second = r.save()
    r.scale_world_transform(2, 1.5)
    r.multiply_world_transform((1, 0.2, 0, 1, 0, 0), append=True)
    paint()
    r.restore(second)
    r.restore(first)
    container = r.begin_container((10, 10, 100, 50), (0, 0, 50, 50), UnitType.POINT)
    paint()
    inner = r.begin_container()
    r.set_world_transform((0.5, 0, 0, 0.5, 40, 40))
    paint()
    r.reset_world_transform()
    r.end_container(inner)
    r.end_container(container)
    r.set_page_unit(UnitType.MILLIMETER)
    r.set_page_scale(0.5)
    paint()


def repeated_states(r):
    unchanged = 1, 0, 0, 1, 0, 0
    for calls in (
        [(r.reset_world_transform,)],
        [(r.set_world_transform, unchanged)],
        [(r.translate_world_transform, 0, 0)],
        [(r.scale_world_transform, 1, 1)],
        [(r.rotate_world_transform, 0)],
        [(r.rotate_world_transform, 360)],
        [(r.multiply_world_transform, unchanged)],
        [(r.set_page_unit, UnitType.DISPLAY), (r.set_page_scale, 1)],
        [*[(r.set_page_unit, UnitType.PIXEL)] * 2, *[(r.set_page_scale, 2)] * 2],
        [(r.set_page_unit, UnitType.POINT)],
        [(r.reset_clip,), (r.offset_clip, 3, 4), (r.set_clip_rect, (1, 2, 3, 4)), (r.reset_clip,), (r.reset_clip,)],
        [(r.set_rendering_origin, 0, 0), *[(r.set_rendering_origin, 1, 1)] * 2],
        [*[(r.set_smoothing_mode, 4)] * 2, (r.set_text_contrast, 4), (r.set_text_contrast, 5)],
        [(r.set_interpolation_mode, 3), (r.set_interpolation_mode, 0), (r.set_compositing_mode, 0)],
        [*[(r.set_pixel_offset_mode, 2)] * 2, (r.set_compositing_quality, 3)],
        [],
    ):
        for call, *arguments in calls:
            call(*arguments)
        r.fill_rectangle(RED, (0, 0, 1, 1))


def modes(r):
    r.clear(0x40FFFF00)
    r.set_rendering_origin(3, 5)
    for call, values in (
        (r.set_smoothing_mode, range(6)),
        (r.set_text_rendering_hint, range(6)),
        (r.set_interpolation_mode, range(8)),
        (r.set_pixel_offset_mode, range(5)),
        (r.set_compositing_mode, (1, 0)),
        (r.set_compositing_quality, range(5)),
        (r.set_text_contrast, (0, 4, 12)),
    ):
        for value in values:
            call(value)
            r.fill_ellipse(GLASS, (10 + value, 10, 60, 40))


def shape_calls(r):
    points = [(10, 10), (30, 20), (50, 10), (70, 40)]
    exact = [(10, 10), (30.5, 20), (50, 10), (70, 40)]
    for start, end in (
        ((1, 2), (3, 4)),
        ((1, 2), (3, 4.5)),
        ((-32768, 0), (32767, 0)),
        ((-32769, 0), (0, 0)),
        ((0, 0), (32768, 0)),
        ((-0.0, 0.0), (5, 5)),
        ((1.0000001, 2), (3, 4)),
    ):
        r.draw_line(PEN, start, end)
    for _ in range(2):
        r.draw_bezier(PEN, (1, 2), (3, 4), (5, 6), (7, 8))
    r.draw_beziers(PEN, points)
    r.draw_arc(PEN, (1, 2, 30, 40), 5, 60)
    r.draw_arc(PEN, (1, 2, 30.5, 40), -725, 400)
    r.draw_pie(PEN, (1, 2, 30, 40), 5, -60)
    r.draw_pie(PEN, (1, 2, 30, 40), 5, 400)
    r.draw_rectangle(PEN, (1, 2, 3, 4))
    r.draw_rectangle(PEN, (1, 2, 3, 4.5))
    r.draw_rectangle(PEN, (1, 2, 40000, 4))
    r.draw_rectangles(PEN, [(1, 2, 3, 4), (5, 6, 7, 8)])
    r.draw_ellipse(PEN, (1, 2, 3, 4))
    r.draw_ellipse(PEN, (1, 2, 3, 4.5))
    r.draw_polygon(PEN, exact)
    r.draw_polygon(PEN, points)
    r.draw_curve(PEN, exact)
    r.draw_curve(PEN, points)
    r.draw_curve(PEN, exact, 0)
    r.draw_curve(PEN, points, 0.25, 1, 2)
    r.draw_closed_curve(PEN, exact)
    r.draw_closed_curve(PEN, points)
    r.fill_closed_curve(RED, exact)
    r.fill_polygon(RED, exact)
    r.fill_ellipse(RED, (1, 2, 3, 4))
    r.fill_ellipse(RED, (1, 2, 3.5, 4))
    r.fill_pie(RED, (1, 2, 30, 40), 5, 60)
    r.fill_rectangles(RED, [(1, 2, 3, 4), (5, 6, 7, 8.5)])


def object_overflow(r):
    brushes = [HatchBrush(index % 53, 0xFF000000 | index, GREEN) for index in range(80)]
    for index in (*range(60), 0, 5, *range(60, 72), 0, 5, 1, 7, 71, 8, 20, *range(72, 80)):
        r.fill_rectangle(brushes[index], (index, 0, 1, 1))


def device_contexts(r):
    with r.get_dc():
        pass
    r.set_smoothing_mode(4)
    r.translate_world_transform(5, 5)
    with r.get_dc() as gdi:
        gdi.select_object(gdi.create_pen(0, 3, 0xFF))
        gdi.set_background_mode(1)
        gdi.move_to(5, 5)
        gdi.line_to(50, 50)
        with pytest.raises(InvalidOperation, match="get_dc is still in use"):
            r.fill_rectangle(RED, (0, 0, 5, 5))
        with pytest.raises(InvalidOperation, match="get_dc is still in use"), r.get_dc():
            pass
    r.fill_rectangle(RED, (0, 0, 5, 5))
    with r.get_dc() as gdi:
        gdi.line_to(90, 50)


def gdi_drawing(r):
    r.fill_rectangle(RED, (4, 4, 60, 60))
    with r.get_dc() as gdi:
        gdi.rectangle(20, 20, 80, 80)
    r.fill_rectangle(GLASS, (60, 60, 60, 60))
    for size in (4, 5, 6, 7):
        r.comment(bytes(range(1, size + 1)))


def clips(r):
    path, region = objects(read(recorded("clips")))

    def paint():
        r.fill_rectangle(RED, (0, 0, 128, 128))

    r.set_clip_rect((10, 10, 80, 80))
    paint()
    r.set_clip_path(path, CombineMode.INTERSECT)
    paint()
    r.set_clip_region(region, CombineMode.UNION)
    r.offset_clip(3, -2)
    paint()
    r.set_clip_rect((70, 70, 20, 20), CombineMode.EXCLUDE)
    paint()
    r.reset_clip()
    r.set_clip_rect((0, 0, 5, 5), CombineMode.XOR)
    paint()


@pytest.mark.parametrize(
    "draw", (states, repeated_states, modes, shape_calls, object_overflow, device_contexts, gdi_drawing, clips)
)
def test_same_calls_make_the_same_file(draw):
    recorder = Recorder(frame=FRAME)
    draw(recorder)
    name = {"gdi_drawing": "gdi"}.get(draw.__name__, draw.__name__.replace("_", "-"))
    ours, theirs = Metafile.from_bytes(recorder.to_bytes()), without_closing(Metafile.from_bytes(recorded(name)))
    if name == "shape-calls":  # Windows writes a compound line of no parts into the pen there.
        assert ours.header == replace(theirs.header, size=ours.header.size)
        assert read(ours.to_bytes())[2:] == read(theirs.to_bytes())[2:]
    else:
        assert ours == theirs


def draw_again(recorder, records):
    """The drawing records of a file as calls."""
    table, effect = {}, None
    for record in records:
        kind = type(record).__name__
        named = {
            name: table.get(getattr(record, name))
            for name in ("pen", "path", "region", "image", "font", "format", "attributes")
            if hasattr(record, name)
        }
        if hasattr(record, "brush"):
            brush = record.brush if getattr(record, "color_brush", True) else table[record.brush]
        points = record.points.coordinates if hasattr(record, "points") else None
        match kind:
            case "Object":
                table[record.object_id] = record.interpret()
            case "SerializableObject":
                effect = record.effect()
            case "FillRects":
                recorder.fill_rectangles(brush, record.rects)
            case "FillEllipse":
                recorder.fill_ellipse(brush, record.rect)
            case "FillPie":
                recorder.fill_pie(brush, record.rect, record.start, record.sweep)
            case "FillPolygon":
                recorder.fill_polygon(brush, points, record.winding)
            case "FillClosedCurve":
                recorder.fill_closed_curve(brush, points, record.tension, record.winding)
            case "FillPath":
                recorder.fill_path(brush, named["path"])
            case "FillRegion":
                recorder.fill_region(brush, named["region"])
            case "DrawPath":
                recorder.draw_path(named["pen"], named["path"])
            case "DrawLines":
                (recorder.draw_polygon if record.closed else recorder.draw_lines)(named["pen"], points)
            case "DrawRects":
                recorder.draw_rectangles(named["pen"], record.rects)
            case "DrawEllipse":
                recorder.draw_ellipse(named["pen"], record.rect)
            case "DrawArc":
                recorder.draw_arc(named["pen"], record.rect, record.start, record.sweep)
            case "DrawPie":
                recorder.draw_pie(named["pen"], record.rect, record.start, record.sweep)
            case "DrawBeziers":
                recorder.draw_beziers(named["pen"], points)
            case "DrawCurve":
                recorder.draw_curve(named["pen"], points, record.tension, record.offset, record.segments)
            case "DrawClosedCurve":
                recorder.draw_closed_curve(named["pen"], points, record.tension)
            case "DrawImagePoints":
                (left, top), (right, slope), (slant, bottom) = points
                if (slope, slant) == (top, left):  # A program gives a rectangle.
                    points = left, top, right - left, bottom - top
                recorder.draw_image(
                    named["image"],
                    points,
                    record.source,
                    unit=record.unit,
                    attributes=named["attributes"],
                    effect=effect if record.effect else None,
                )
            case "DrawString":
                recorder.draw_string(record.text, named["font"], record.layout, brush, named["format"])
            case "DrawDriverString":
                recorder.draw_driver_string(
                    record.glyphs, named["font"], record.positions.coordinates, brush, record.options, record.matrix
                )
            case _:
                assert kind in ("Header", "EndOfFile"), kind


ALL_DRAWN = (
    "fills",
    "strokes",
    "pens",
    "line-caps",
    "paths",
    "regions",
    "brushes",
    "indexed-image",
    "nested-metafiles",
    "images",
    "effects",
    "text",
)


@pytest.mark.parametrize("name", ALL_DRAWN)
def test_same_drawing_makes_the_same_file(name):
    data = recorded(name)
    recorder = Recorder(frame=FRAME)
    draw_again(recorder, read(data))
    ours, theirs = Metafile.from_bytes(recorder.to_bytes()), without_closing(Metafile.from_bytes(data))
    if name == "images":  # An image there was freed, and the next one took its slot.
        assert ours.header == theirs.header
        assert without_slots(read(ours.to_bytes())) == without_slots(read(data))
    else:
        assert ours == theirs


# The bounds that Windows found, in pixels

FAR = (10000, 10000), (20000, 10000)
CORNER = *FAR, (20000, 20000)
LARGE = 10000, 10000, 6000, 3000
TURNED = 0.8660254, 0.5, -0.5, 0.8660254, 0, 0


def wide(width=1000, unit=UnitType.WORLD, **styles):
    return Pen(width, SolidBrush(BLACK), unit, **styles)


def path(points):
    return Path.create(points, [0, *[1] * (len(points) - 1)])


def pictured(name, *arguments, pen=None, before=(), brush=RED):
    """A drawing after calls that change the state."""

    def draw(r):
        for call, *values in before:
            getattr(r, call)(*values)
        getattr(r, name)(brush if pen is None else pen, *arguments)

    return draw


def lined(expected, points=FAR, before=(), **styles):
    return pictured("draw_path", path(points), pen=wide(**styles), before=before), expected


def region(expected, value, before=()):
    return pictured("fill_region", value, before=before), expected


def combined(mode, second):
    return Region.combined(mode, Region.rect(10, 10, 20, 20), Region.rect(*second))


def image(expected, *place, before=(), **more):
    bitmap = Bitmap.create(10, 20, PixelFormat.ARGB_32BPP, bytes(800))
    return pictured("draw_image", *place, before=before, pen=bitmap, **more), expected


BOUNDS = {
    "line": lined((9000, 9000, 20999, 10999)),
    "corner": lined((5000, 5000, 24999, 24999), CORNER),
    "arc": (pictured("draw_arc", LARGE, 30, 40, pen=wide()), (8538, 7634, 19963, 17975)),
    "pie": (pictured("draw_pie", LARGE, 30, 40, pen=wide()), (8000, 6500, 19963, 17975)),
    "bezier": (
        pictured("draw_beziers", ((10000, 10000), (14000, 30000), (18000, 2000), (20000, 10000)), pen=wide()),
        (5000, -3000, 24999, 34999),
    ),
    "curve": (pictured("draw_curve", CORNER, 0.7, pen=wide()), (5000, 2667, 27333, 24999)),
    "closed curve": (pictured("draw_closed_curve", CORNER, 0.7, pen=wide()), (5000, 2667, 27333, 24999)),
    "rectangle, turned": (
        pictured("draw_rectangle", LARGE, pen=wide(), before=[("set_world_transform", TURNED)]),
        (795, 12295, 10222, 20624),
    ),
    "ellipse, scaled": (
        pictured("draw_ellipse", LARGE, pen=wide(), before=[("set_world_transform", (2, 0, 0, 0.5, 0, 0))]),
        (10000, -5000, 41999, 16499),
    ),
    "filled pie": (pictured("fill_pie", LARGE, 30, 40), (13000, 11500, 14963, 12975)),
    "filled polygon, slanted": (
        pictured("fill_polygon", CORNER, before=[("set_world_transform", (1, 0.5, 0.25, 1, 0, 0))]),
        (12500, 15000, 24999, 29999),
    ),
    "filled curve": (pictured("fill_closed_curve", CORNER, 0.7), (10000, 7667, 22333, 19999)),
    "filled ellipse, turned": (
        pictured("fill_ellipse", LARGE, before=[("set_world_transform", TURNED)]),
        (2161, 13661, 8856, 19258),
    ),
    "low miter": lined((9000, 9000, 20999, 20999), CORNER, miter_limit=2.0),
    "bevel": lined((9000, 9000, 20999, 20999), CORNER, join=LineJoin.BEVEL),
    "round join": lined((9000, 9000, 20999, 20999), CORNER, join=LineJoin.ROUND),
    "square cap": lined((9000, 9000, 20999, 10999), end_cap=LineCap.SQUARE),
    "square anchor": lined((7996, 7996, 22003, 12003), end_cap=LineCap.SQUARE_ANCHOR),
    "arrow anchor": lined((7996, 7996, 22003, 12003), start_cap=LineCap.ARROW_ANCHOR, end_cap=LineCap.ARROW_ANCHOR),
    "thin arrow": lined((94, 94, 206, 106), ((100, 100), (200, 100)), width=1, end_cap=LineCap.ARROW_ANCHOR),
    "dashes": lined((9000, 9000, 20999, 10999), line_style=LineStyle.DASH),
    "no width": lined((99, 99, 201, 101), ((100, 100), (200, 100)), width=0),
    "small corner": lined((50, 50, 249, 249), ((100, 100), (200, 100), (200, 200)), width=10),
    "shrunk": lined(
        (9, 9, 21, 11), ((100, 100), (200, 100)), [("set_world_transform", (0.1, 0, 0, 0.1, 0, 0))], width=10
    ),
    "pen in documents": lined((9968, 9968, 20031, 10031), width=100, unit=UnitType.DOCUMENT),
    "pen in points, scaled": lined(
        (19867, 29867, 40133, 30133),
        before=[("set_world_transform", (2, 0, 0, 3, 0, 0))],
        width=100,
        unit=UnitType.POINT,
    ),
    "page in millimeters": lined(
        (37418, 37418, 75968, 38173), before=[("set_page_unit", UnitType.MILLIMETER)], width=100
    ),
    "page in points, scaled": lined(
        (6600, 6600, 13399, 6733), before=[("set_page_unit", UnitType.POINT), ("set_page_scale", 0.5)], width=100
    ),
    "page in documents, pen in inches": lined(
        (2240, 2240, 7359, 4159), before=[("set_page_unit", UnitType.DOCUMENT)], width=10, unit=UnitType.INCH
    ),
    "wide nib": lined((7000, 7000, 22999, 12999), transform=(3, 0, 0, 1, 0, 0)),
    "slanted nib": lined((8382, 8382, 21618, 11618), transform=(1, 1, 0, 1, 0, 0)),
    "corner, higher": lined((-5000, 15000, 34999, 74999), CORNER, [("set_world_transform", (1, 0, 0, 3, 0, 0))]),
    "clear": (lambda r: r.clear(RED), (0, 0, 0, 0)),
    "under a pixel": (pictured("fill_rectangle", (50.25, 50.25, 0.25, 0.25)), EMPTY),
    "outside": (pictured("fill_rectangle", (-1e6, -1e6, 3e6, 3e6)), (-1000000, -1000000, 1999999, 1999999)),
    "a sixteenth": (pictured("fill_rectangle", (10.0625, 10.0625, 10, 10)), (11, 11, 20, 20)),
    "less than a sixteenth": (pictured("fill_rectangle", (10.03, 10.03, 10, 10)), (10, 10, 19, 19)),
    "half a pixel": (
        pictured("fill_rectangle", (10.25, 10.75, 10, 10), before=[("set_pixel_offset_mode", 4)]),
        (10, 11, 19, 20),
    ),
    "infinite region": region((0, 0, 127, 128), Region.infinite()),
    "union": region((10, 10, 69, 79), combined(CombineMode.UNION, (50, 60, 20, 20))),
    "intersection": region((15, 17, 29, 29), combined(CombineMode.INTERSECT, (15, 17, 20, 20))),
    "exclusion": region((10, 15, 29, 29), combined(CombineMode.EXCLUDE, (5, 5, 50, 10))),
    "complement": region((5, 5, 54, 54), combined(CombineMode.COMPLEMENT, (5, 5, 50, 50))),
    "nothing left": region(EMPTY, combined(CombineMode.INTERSECT, (50, 50, 10, 10))),
    "region, turned": region((20, 29, 46, 55), Region.rect(40, 10, 20, 20), [("rotate_world_transform", 30)]),
    "path in a region": region((11, 11, 60, 70), Region.path(path([(10.25, 10.75), (60.25, 20.75), (30.25, 70.75)]))),
    "image at a point": image((10, 20, 19, 39), (10, 20)),
    "image between pixels": image((11, 21, 20, 40), (10.25, 20.75)),
    "image, flipped": image((51, 41, 80, 80), (80.25, 80.75, -30, -40)),
    "image on a parallelogram": image((20, 10, 89, 89), ((40, 10), (90, 30), (20, 70))),
    "image, turned": image((10, 29, 55, 78), (40, 10, 30, 40), before=[("rotate_world_transform", 30)]),
}


@pytest.mark.parametrize("name", BOUNDS)
def test_bounds(name):
    draw, expected = BOUNDS[name]
    recorder = Recorder(frame=FRAME)
    draw(recorder)
    assert recorder.bounds == expected


def one_image(kind):
    """An image that covers no whole number of pixels, or has its own units to the inch."""
    if kind == "bitmap":
        return Bitmap.create(10, 20, PixelFormat.ARGB_32BPP, bytes(800))
    if kind == "wmf":
        file = pillow_wmf.Recorder().to_bytes(placeable=PlaceableHeader(-100, 50, 900, 1250, inch=1000))
        return MetafileImage.from_placeable(file)
    file = Recorder(frame=(100, 200, 3100, 2200)).metafile()
    return MetafileImage(MetafileType.EMF, file.to_bytes())


def drawn_images(recorder):
    return [record for record in read(recorder.metafile().to_bytes()) if isinstance(record, DrawImagePoints)]


WHOLE = {"bitmap": (0, 0, 10, 20), "emf": (4, 8, 114, 77), "wmf": (-100, 50, 1000, 1200)}
PART = 0.1, 0.2, 0.3, 0.7


@pytest.mark.parametrize(
    ("kind", "page", "size"),
    (
        ("bitmap", (UnitType.PIXEL, 1.0), (10, 20)),
        ("bitmap", (UnitType.MILLIMETER, 1.0), (2.6458333, 5.2916667)),
        ("bitmap", (UnitType.INCH, 0.3), (0.34722222, 0.69444444)),
        ("emf", (UnitType.PIXEL, 1.0), (114, 77)),
        ("emf", (UnitType.MILLIMETER, 1.0), (30.1625, 20.372917)),
        ("emf", (UnitType.PIXEL, 1.7), (67.058824, 45.294118)),
        ("wmf", (UnitType.PIXEL, 1.0), (96, 115.2)),
        ("wmf", (UnitType.INCH, 0.3), (3.3333333, 4.0)),
    ),
)
def test_an_image_at_a_point_has_its_own_size(kind, page, size):
    recorder = Recorder()
    recorder.set_page_unit(page[0])
    recorder.set_page_scale(page[1])
    recorder.draw_image(one_image(kind), (1.5, 2.25))
    drawn = drawn_images(recorder)[-1]
    corner, right, below = drawn.points.coordinates
    assert (drawn.unit, drawn.source) == (UnitType.PIXEL, WHOLE[kind])
    assert (*corner, right[0] - corner[0], below[1] - corner[1]) == pytest.approx((1.5, 2.25, *size), abs=2e-5)


@pytest.mark.parametrize(
    ("kind", "unit", "source", "size"),
    (
        ("bitmap", UnitType.PIXEL, PART, PART[2:]),
        ("bitmap", UnitType.POINT, (0.13333333, 0.26666667, 0.4, 0.93333334), (0.4, 0.93333334)),
        ("emf", UnitType.PIXEL, PART, PART[2:]),
        ("emf", UnitType.INCH, (9.59763718, 19.218914, 28.7929115, 67.2661972), (28.8, 67.2)),
        ("emf", UnitType.MILLIMETER, (0.377859712, 0.75665015, 1.13357913, 2.64827538), (1.1338583, 2.6456693)),
        ("wmf", UnitType.PIXEL, PART, (0.0288, 0.0672)),
        ("wmf", UnitType.DOCUMENT, (0.33333333, 0.66666667, 1.0, 2.3333333), (0.096, 0.224)),
    ),
)
def test_a_part_at_a_point_is_recorded_in_pixels(kind, unit, source, size):
    recorder = Recorder()
    recorder.draw_image(one_image(kind), (7, 8), PART, unit=unit)
    drawn = drawn_images(recorder)[-1]
    corner, right, below = drawn.points.coordinates
    assert drawn.unit == UnitType.PIXEL and drawn.source == pytest.approx(source, rel=1e-6)
    assert (*corner, right[0] - corner[0], below[1] - corner[1]) == pytest.approx((7, 8, *size), abs=2e-5)


def test_only_a_rectangle_takes_all_of_an_emf_to_the_fraction():
    recorder = Recorder()
    for place in (5, 6, 30, 40.25), ((10, 10), (50.5, 20), (20, 60)):
        recorder.draw_image(one_image("emf"), place)
    assert [record.source for record in drawn_images(recorder)] == [
        pytest.approx((3.77859688, 7.56650114, 114.357903, 76.6650085), rel=1e-7),
        WHOLE["emf"],
    ]


@pytest.mark.parametrize(
    ("size", "pixels"),
    ((0.96, 1), (1.0, 1), (0.0175648, 2), (-0.04, 2), (-0.0, 2), (-1.08, 3), (-99.0, 101), (101, 101)),
)
def test_whole_pixels_of_a_small_or_backward_frame(size, pixels):
    """GdipGetImageWidth and GdipGetImageBounds on Windows."""
    assert whole_pixels(Extent(0.0, 0.0, size, 5.0))[2:] == (pixels, 5)


# Liberation Sans, which is built in, has the metrics of Arial.
@pytest.mark.parametrize(
    ("layout", "format", "expected"),
    (
        ((10, 20), None, (10, 20, 138, 45)),
        ((10, 20, 80, 100), None, (10, 20, 87, 68)),
        ((10, 20, 300, 100), StringFormat(alignment=1, line_alignment=1), (96, 58, 223, 82)),
        ((10, 20, 300, 100), StringFormat(alignment=2, line_alignment=2), (182, 95, 309, 119)),
    ),
)
def test_bounds_of_text(layout, format, expected):
    recorder = Recorder()
    recorder.draw_string("Bounded text", Font(20.0, UnitType.PIXEL, 0, "Arial"), layout, BLACK, format)
    assert recorder.bounds == expected


@pytest.mark.parametrize(
    ("positions", "options", "expected"),
    (([(50, 60), (100, 60), (150, 80)], 1, (50, 42, 155, 84)), ([(50, 60)], 5, (50, 42, 81, 64))),
)
def test_bounds_of_glyphs(positions, options, expected):
    recorder = Recorder()
    recorder.draw_driver_string("AV.", Font(20.0, UnitType.PIXEL, 0, "Arial"), positions, BLACK, options)
    assert recorder.bounds == expected


@pytest.mark.parametrize(
    ("draw", "bounds", "frame"),
    (
        (lambda r: None, EMPTY, (0, 0, -26, -26)),
        (lambda r: r.clear(RED), (0, 0, 0, 0), (0, 0, 0, 0)),
        (lambda r: r.fill_region(RED, Region.infinite()), (0, 0, 1023, 767), (0, 0, 27074, 20274)),
    ),
)
def test_frame_from_the_bounds(draw, bounds, frame):
    recorder = Recorder()
    draw(recorder)
    header = recorder.metafile().header
    assert (header.bounds, header.frame) == (bounds, frame)


def test_equal_objects_share_a_slot():
    recorder = Recorder()
    for color in (RED, RED, BLUE, RED):
        recorder.draw_line(Pen(2.0, SolidBrush(color)), (0, 0), (5, 5))
    assert len(objects(read(recorder.to_bytes()))) == 2


def test_a_changed_object_keeps_its_slot():
    recorder, first, second = Recorder(), Pen(2.0, SolidBrush(RED)), Pen(3.0, SolidBrush(RED))
    recorder.draw_line(first, (0, 0), (5, 5))
    recorder.draw_line(PEN, (0, 0), (5, 5))
    recorder.replace_object(first, second)
    recorder.draw_line(second, (0, 0), (5, 5))
    assert [record.object_id for record in read(recorder.to_bytes()) if isinstance(record, Object)] == [0, 1, 0]
    with pytest.raises(InvalidOperation, match="same type"):
        recorder.replace_object(first, Region.infinite())


def test_raw_bitmaps_are_kept():
    bitmap = Bitmap.create(1, 1, PixelFormat.ARGB_32BPP, bytes((1, 2, 3, 255)))
    recorder = Recorder()
    recorder.draw_image(bitmap, (0, 0, 8, 8))
    assert objects(read(recorder.to_bytes())) == [bitmap]


def test_the_description_is_kept():
    assert Recorder().metafile(description="Tool\0Title").header.description == "Tool\0Title"


def test_advances_of_the_font_stay_so_beside_their_positions():
    recorder = Recorder()
    recorder.draw_driver_string("AV.", Font(20.0, UnitType.PIXEL, 0, "Arial"), [(50, 60)], BLACK, 5)
    (record,) = (r for r in read(recorder.to_bytes()) if type(r).__name__ == "DrawDriverString")
    assert record.options == 5
    assert record.positions.coordinates[:2] == ((50.0, 60.0), (pytest.approx(63, abs=0.01), 60.0))


def test_a_dual_metafile_as_image_is_kept():
    data = recorded("nested-metafiles")
    inner = objects(read(data))[0].data
    writer = emfplus.Writer(dual=True, dpi=(96, 96), display=True)
    for payload in (payload for _, payload in payloads(Metafile.from_bytes(inner))):
        for record in payload.records:
            if type(record).__name__ == "FillRects":
                writer.add(record)
                writer.gdi(emf.fixed.Rectangle(1, 2, 3, 4))
    dual = MetafileImage(5, writer.metafile(bounds=(0, 0, 9, 9), frame=(0, 0, 300, 300)).to_bytes())

    recorder = Recorder()
    recorder.draw_image(dual, (0, 0, 20, 20), (0, 0, 10, 10))
    assert objects(read(recorder.to_bytes())) == [dual]


def test_what_draws_nothing_has_no_record():
    recorder = Recorder()
    token = recorder.save()
    recorder.restore(token)
    recorder.restore(token)
    recorder.fill_polygon(RED, [(1, 1), (2, 2)])
    recorder.fill_path(RED, Path.create([], []))
    recorder.draw_path(PEN, Path.create([], []))
    recorder.draw_driver_string("", Font(20.0, UnitType.PIXEL, 0, "Arial"), [], BLACK)
    assert names(recorder) == ["Header", "Save", "Restore", "EndOfFile"]


def test_a_large_image_goes_into_several_records():
    recorder = Recorder()
    bitmap = Bitmap.create(200, 100, PixelFormat.ARGB_32BPP, bytes(range(250)) * 320)
    recorder.draw_image(bitmap, (0, 0, 100, 50))
    file = Metafile.from_bytes(recorder.to_bytes())
    assert sum(isinstance(record, Object) for _, p in payloads(file) for record in p.records) == 2
    assert objects(read(recorder.to_bytes())) == [bitmap]


def test_more_can_be_recorded_after_a_file():
    recorder = Recorder()
    recorder.fill_rectangle(RED, (0, 0, 5, 5))
    first = recorder.to_bytes()
    assert recorder.to_bytes() == first
    recorder.fill_rectangle(RED, (0, 0, 50, 5))
    assert names(recorder) == ["Header", "FillRects", "FillRects", "EndOfFile"]
    assert Metafile.from_bytes(recorder.to_bytes()).header.bounds == (0, 0, 49, 4)


def test_the_file_draws():
    recorder = Recorder(frame=(0, 0, 529, 529))  # 20 pixels at the 96 DPI of the device
    recorder.fill_rectangle(RED, (0, 0, 10, 20))
    with recorder.get_dc() as gdi:
        gdi.select_object(gdi.create_brush(0, 0x00FF00, 0))
        gdi.rectangle(10, 0, 20, 20)
    image = render(recorder.to_bytes(), (20, 20))
    assert (image.getpixel((5, 5)), image.getpixel((15, 5))) == ((255, 0, 0), (0, 255, 0))


def test_version_1():
    recorder = Recorder(version=VERSION_1)
    recorder.draw_line(PEN, (0, 0), (5, 5))
    records = read(recorder.to_bytes())
    assert records[0].version == objects(records)[0].version == VERSION_1
    bitmap = Bitmap.create(1, 1, PixelFormat.ARGB_32BPP, bytes(4))
    with pytest.raises(UnsupportedOperation, match="has no effects"):
        recorder.draw_image(bitmap, (0, 0, 8, 8), effect=Blur(3.0, False))
    with pytest.raises(UnsupportedOperation, match="one kind of anti-aliasing"):
        recorder.set_smoothing_mode(5)


# What is refused


@pytest.mark.parametrize(
    ("call", "arguments", "error", "message"),
    (
        ("draw_line", (RED, (0, 0), (1, 1)), TypeError, "draw_line: pen"),
        ("draw_line", (wide(unit=UnitType.DISPLAY), (0, 0), (1, 1)), ValueError, "draw_line: pen"),
        ("draw_line", (PEN, (0, float("nan")), (1, 1)), ValueError, "draw_line: start"),
        ("draw_lines", (PEN, [(0, 0)]), ValueError, "at least 2 points"),
        ("draw_beziers", (PEN, [(0, 0)] * 5), InvalidOperation, "3 more for each"),
        ("draw_curve", (PEN, [(0, 0), (1, 1)], 0.5, 1), InvalidOperation, "choose segments"),
        ("draw_arc", (PEN, (0, 0, 0, 5), 0, 90), ValueError, "draw_arc: rect"),
        ("draw_rectangles", (PEN, []), InvalidOperation, "must not be empty"),
        ("fill_rectangles", (RED, []), InvalidOperation, "must not be empty"),
        ("fill_rectangle", (-1, (0, 0, 1, 1)), ValueError, "fill_rectangle: brush"),
        ("fill_rectangle", (RED, (0, 0, 1e30, 1)), InvalidOperation, "too far away"),
        ("fill_polygon", (RED, [(index, 0.5) for index in range(9000)]), InvalidOperation, "too long for a record"),
        ("draw_image", (MetafileImage(4, b""), (0, 0)), InvalidOperation, "no size of its own"),
        ("draw_string", (b"x", Font(9.0, 2, 0, "Arial"), (0, 0), RED), TypeError, "draw_string: text"),
        ("draw_driver_string", ("ab", Font(9.0, 2, 0, "Arial"), [(0, 0)], RED), InvalidOperation, "for each glyph"),
        ("draw_driver_string", ("a", Font(9.0, 2, 4, "Arial"), [(0, 0)], RED), InvalidOperation, "under or through"),
        ("set_world_transform", ((0, 0, 0, 0, 0, 0),), ValueError, "must have an inverse"),
        ("set_page_unit", (UnitType.WORLD,), ValueError, "set_page_unit: unit"),
        ("set_page_scale", (0,), ValueError, "must be above zero"),
        ("set_smoothing_mode", (9,), ValueError, "must be one of"),
        ("set_text_contrast", (13,), InvalidOperation, "from 0 to 12"),
        ("set_clip_rect", ((0, 0, 1, 1), 6), ValueError, "set_clip_rect: combine"),
        ("restore", (7,), InvalidOperation, "restore"),
        ("comment", (b"",), ValueError, "must not be empty"),
    ),
)
def test_bad_arguments(call, arguments, error, message):
    recorder = Recorder()
    with pytest.raises(error, match=message):
        getattr(recorder, call)(*arguments)
    assert names(recorder) == ["Header", "EndOfFile"]


def test_saves_and_containers_are_not_mixed_up():
    recorder = Recorder()
    saved, container = recorder.save(), recorder.begin_container()
    with pytest.raises(InvalidOperation):
        recorder.restore(container)
    with pytest.raises(InvalidOperation):
        recorder.end_container(saved)
    recorder.end_container(container)
    recorder.restore(saved)
    assert names(recorder) == ["Header", "Save", "BeginContainerNoParams", "EndContainer", "Restore", "EndOfFile"]


def test_the_library_does_not_load_emf_plus():
    code = "import sys, pillow_wmf; sys.exit(any('emfplus' in name for name in sys.modules))"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


@pytest.mark.parametrize(
    "change",
    (
        lambda dc: (dc.set_graphics_mode(GM_ADVANCED), dc.set_world_transform(3, 0, 0, 3, 7, 7)),
        lambda dc: dc.set_layout(LAYOUT_RTL),
    ),
    ids=("world", "layout"),
)
def test_a_recorder_gives_the_same_file_again(change):
    recorder = Recorder()
    recorder.fill_rectangle(0xFF112233, (10, 10, 50, 40))
    with recorder.get_dc() as gdi:
        gdi.rectangle(5, 5, 20, 20)
        change(gdi)
    recorder.fill_rectangle(0xFF112233, (100, 10, 50, 40))
    once = recorder.to_bytes()
    assert recorder.to_bytes() == once
