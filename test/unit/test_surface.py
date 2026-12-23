"""The surface owns device pixels; clipping and raster operations stay with the painter."""

import random

import pytest
from PIL import Image

from pillow_wmf import RasterContext
from pillow_wmf.clip import ClipRegion, RegionMask
from pillow_wmf.constants import R2_COPYPEN, R2_NOT, RGN_AND, RGN_DIFF
from pillow_wmf.mapping import Mapping
from pillow_wmf.raster_paint import RasterPainter
from pillow_wmf.raster_state import DrawingState
from pillow_wmf.surface import Surface

R2_XORPEN = 7


def _clips():
    generator = random.Random(7)

    def rectangle():
        x0, x1 = sorted(generator.randint(-4, 20) for _ in range(2))
        y0, y1 = sorted(generator.randint(-4, 12) for _ in range(2))
        return x0, y0, x1, y1

    yield ClipRegion()
    yield ClipRegion(RegionMask())
    for _ in range(40):
        clip = (
            ClipRegion(RegionMask.from_rectangles(rectangle() for _ in range(3)))
            if generator.random() < 0.5
            else ClipRegion()
        )
        for _ in range(generator.randint(0, 4)):
            mode = RGN_DIFF if generator.random() < 0.6 else RGN_AND
            clip = clip.combine(RegionMask.from_rectangles((rectangle(),)), mode, (0, 0, 16, 8))
        yield clip


def test_surface_rejects_empty_canvas():
    with pytest.raises(ValueError, match="dimensions must be positive"):
        Surface(0, 4)


def test_context_image_is_the_surface_canvas():
    context = RasterContext(6, 3, background=(1, 2, 3))
    assert context.image is context.surface.image
    assert (context.surface.width, context.surface.height) == (6, 3)


def test_fill_span_is_half_open_and_snapshot_is_detached():
    surface = Surface(5, 2, background=(0, 0, 0))
    surface.fill_span(1, 1, 4, (9, 8, 7))
    snapshot = surface.snapshot()
    surface.fill_span(1, 0, 5, (1, 1, 1))
    assert [snapshot.pixel(x, 1) for x in range(5)] == [(0, 0, 0), (9, 8, 7), (9, 8, 7), (9, 8, 7), (0, 0, 0)]
    assert [snapshot.pixel(x, 0) for x in range(5)] == [(0, 0, 0)] * 5


def test_clip_spans_cover_exactly_the_contained_pixels():
    for clip in _clips():
        for y in range(-2, 10):
            for start, end in ((-3, 18), (2, 9), (5, 5), (9, 2)):
                covered = [x for left, right in clip.spans(y, start, end) for x in range(left, right)]
                assert covered == [x for x in range(start, end) if clip.contains(x, y)]


@pytest.mark.parametrize("operation", [R2_COPYPEN, R2_NOT, R2_XORPEN, None])
def test_painter_spans_match_per_pixel_painting(operation):
    for clip in _clips():
        painters = []
        for _ in range(2):
            state = DrawingState(Mapping(), clip=clip, rop2=R2_XORPEN)
            painters.append(RasterPainter(Surface(16, 8, background=(40, 80, 120)), state))
        by_span, by_pixel = painters
        for y in range(-1, 9):
            by_span.spans([(y, -3, 19)], (200, 10, 60), operation=operation)
            for x in range(-3, 19):
                by_pixel.pixel(x, y, (200, 10, 60), operation=operation)
        assert by_span.surface.image.tobytes() == by_pixel.surface.image.tobytes()


@pytest.mark.parametrize("operation", [R2_COPYPEN, R2_NOT, R2_XORPEN])
@pytest.mark.parametrize("step", [1, 5, 300])
def test_many_spans_match_per_pixel_painting(operation, step):
    generator = random.Random(step)
    runs = [(y, x, x + generator.randint(0, step)) for y in range(-1, 9) for x in range(-3, 640, step + 1)]
    for clip in (ClipRegion(), ClipRegion(RegionMask.from_rectangles([(3, 1, 500, 7), (510, 3, 620, 8)]))):
        by_spans, by_pixel = (
            RasterPainter(Surface(640, 8, background=(40, 80, 120)), DrawingState(Mapping(), clip=clip))
            for _ in range(2)
        )
        by_spans.spans(runs, (200, 10, 60), operation=operation)
        for y, start, end in runs:
            for x in range(start, end):
                by_pixel.pixel(x, y, (200, 10, 60), operation=operation)
        assert by_spans.surface.image.tobytes() == by_pixel.surface.image.tobytes()


def test_a_fill_leaves_out_what_the_outline_covers():
    generator = random.Random(3)
    for _ in range(200):
        rows = [sorted(generator.sample(range(20), 8)) for _ in range(2)]
        fill, outline = ([(0, *row[at : at + 2]) for at in range(0, 8, 2)] for row in rows)
        covered = {x for _, start, end in outline for x in range(start, end)}
        left = [x for _, start, end in RasterPainter._unreserved(fill, outline) for x in range(start, end)]
        assert left == [x for _, start, end in fill for x in range(start, end) if x not in covered]


def test_two_painters_share_one_surface():
    surface = Surface(4, 1, background=(0, 0, 0))
    first = RasterPainter(surface, DrawingState(Mapping()))
    clip = ClipRegion(RegionMask.from_rectangles(((2, 0, 4, 1),)))
    second = RasterPainter(surface, DrawingState(Mapping(), clip=clip))
    first.spans([(0, 0, 4)], (5, 5, 5))
    second.spans([(0, 0, 4)], (9, 9, 9))
    assert list(surface.image.get_flattened_data()) == [(5, 5, 5), (5, 5, 5), (9, 9, 9), (9, 9, 9)]


def _set_pixel(surface):
    surface.pixels()[3, 5] = (9, 8, 7)


PAINTING = {
    "pixel": (_set_pixel, 5, 6),
    "run": (lambda surface: surface.fill_span(5, 2, 4, (9, 8, 7)), 5, 6),
    "row": (lambda surface: surface.put_row(5, 2, bytes((9, 8, 7) * 2)), 5, 6),
    "colour": (lambda surface: surface.paste((9, 8, 7), (1, 4, 3, 7)), 4, 7),
    "picture": (lambda surface: surface.paste(Image.new("RGB", (2, 3), (9, 8, 7)), (1, 4, 3, 7)), 4, 7),
    "over the top": (lambda surface: surface.paste((9, 8, 7), (0, -3, 2, 2)), 0, 2),
    "over the bottom": (lambda surface: surface.paste((9, 8, 7), (0, 198, 2, 210)), 198, 200),
    "outside": (lambda surface: surface.paste((9, 8, 7), (0, 200, 2, 210)), 0, 0),
}


@pytest.mark.parametrize("paint,top,bottom", PAINTING.values(), ids=PAINTING)
def test_painting_is_noted_and_taken(paint, top, bottom):
    surface = Surface(8, 200, background=(1, 2, 3), notes=True)
    blank = surface.snapshot()
    paint(surface)
    painted = surface.snapshot()
    assert surface.painted_rows == range(top, bottom)
    assert _taken(surface) == painted
    assert surface.painted_rows == range(0) and surface.snapshot() == blank
    assert list(surface.take()) == []


def _taken(surface):
    """What ``take`` gives, on a canvas with the same background."""
    other = Surface(surface.width, surface.height, surface.background)
    for box, pixels, mask in surface.take():
        other.paste(pixels, box, mask)
    return other.snapshot()


def test_rows_far_apart_are_taken_in_parts():
    surface = Surface(8, 1000, notes=True)
    for y in (0, 1, 63, 64, 500, 999):
        surface.fill_span(y, y % 5, y % 5 + 2, (y % 256, 0, 0))
    surface.fill_span(700, 0, 8, surface.background)
    painted = surface.snapshot()
    parts = list(surface.take())
    assert [(box[1], box[3]) for box, _, _ in parts] == [(0, 64), (64, 65), (500, 501), (999, 1000)]
    assert surface.snapshot() == Surface(8, 1000).snapshot()
    other = Surface(8, 1000)
    for box, pixels, mask in parts:
        other.paste(pixels, box, mask)
    assert other.snapshot() == painted


@pytest.mark.parametrize("notes", [True, False])
def test_a_canvas_that_was_handed_out_counts_as_painted_for_good(notes):
    surface = Surface(8, 200, notes=notes)
    held = surface.image
    for _ in range(2):
        assert surface.painted_rows == range(200)
        held.putpixel((7, 150), (9, 8, 7))
        assert [box for box, _, _ in surface.take()] == [(7, 150, 8, 151)]
        assert held.getpixel((7, 150)) == (255, 255, 255)


def test_without_notes_every_row_counts_as_painted():
    surface = Surface(8, 200)
    _set_pixel(surface)
    assert surface.painted_rows == range(200)
    assert [box for box, _, _ in surface.take()] == [(3, 5, 4, 6)]
