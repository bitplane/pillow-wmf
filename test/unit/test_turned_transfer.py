import random
from fractions import Fraction
from math import ceil, floor

import pytest

from pillow_wmf import RasterContext
from pillow_wmf.bitmap import encode_dib
from pillow_wmf.constants import BLACKONWHITE, COLORONCOLOR, HALFTONE, SRCCOPY
from pillow_wmf.objects import BitmapData
from pillow_wmf.turned_transfer import Placement

SIZE = 24


def nudged(value, falls):
    """The whole number that a coordinate is in just right of a point where it has this value."""
    return ceil(value) - 1 if falls else floor(value)


def placements():
    """Parallelograms of every orientation, among them quarter turns, with source edges on whole pixels."""
    choice = random.Random(483)
    for step in (1, 8, 16, 32):
        for _ in range(60):
            corners = tuple((step * choice.randint(-9, 9), step * choice.randint(-9, 9)) for _ in range(3))
            left, top = choice.randint(-3, 3), choice.randint(-3, 3)
            (x0, y0), (x1, y1), (x2, y2) = corners
            if (x1 - x0) * (y2 - y0) != (y1 - y0) * (x2 - x0):
                yield Placement(corners, (left, top, choice.randint(1, 9), choice.randint(1, 9)))


@pytest.mark.parametrize("placement", tuple(placements()))
def test_a_row_reads_the_sample_just_right_of_each_point(placement):
    left, top, width, height = placement.rectangle
    (x0, y0), (x1, y1), (x2, y2) = placement.corners
    ax, ay, bx, by = x1 - x0, y1 - y0, x2 - x0, y2 - y0
    area = ax * by - ay * bx
    start, end = -12, 12
    for y in range(-6, 6):
        expected = []
        for x in range(start, end):
            dx, dy = 16 * x - x0, 16 * y - y0
            across, down = Fraction(dx * by - dy * bx, area) * width, Fraction(ax * dy - ay * dx, area) * height
            expected.append((left + nudged(across, by * area < 0), top + nudged(down, ay * area > 0)))
        assert placement.positions(y, start, end) == expected
        inside = [x for x, (u, v) in enumerate(expected, start) if left <= u < left + width and top <= v < top + height]
        first, last = placement.within(y, start, end)
        assert list(range(first, last)) == inside


@pytest.mark.parametrize("mirrored", ((1, 1), (-1, 1), (1, -1), (-1, -1)))
def test_a_negative_extent_mirrors_the_source(mirrored):
    across, down = mirrored
    corners = ((32, 16), (96, 48), (16, 112))
    placement = Placement.oriented(corners, (5, 7, 4 * across, 3 * down))
    assert placement.rectangle == (5 if across > 0 else 1, 7 if down > 0 else 4, 4, 3)
    # The corner that the rectangle starts from stays where it was.
    (x0, y0), (x1, y1), (x2, y2) = placement.corners
    x = x0 + (0 if across > 0 else x1 - x0) + (0 if down > 0 else x2 - x0)
    y = y0 + (0 if across > 0 else y1 - y0) + (0 if down > 0 else y2 - y0)
    assert (x, y) == corners[0]


def picture(depth, colors=()):
    choice = random.Random(depth)
    return encode_dib(12, 12, (choice.randrange(1 << depth) for _ in range(144)), depth=depth, colors=colors)


COLORS, BITS = picture(24), picture(1, ((200, 30, 40), (20, 90, 160)))
KINDS = {
    "copy": lambda dc: dc.stretch_dib(0, 0, 14, 14, 0, 0, 12, 12, SRCCOPY, 0, COLORS),
    "smoothed": lambda dc: (
        dc.set_stretch_mode(HALFTONE),
        dc.stretch_dib(0, 0, 14, 14, 0, 0, 12, 12, SRCCOPY, 0, BITS),
    ),
    "bits": lambda dc: (
        dc.set_stretch_mode(BLACKONWHITE),
        dc.stretch_dib(0, 0, 14, 14, 0, 0, 12, 12, SRCCOPY, 0, BITS),
    ),
    "source and brush": lambda dc: dc.stretch_dib(0, 0, 14, 14, 0, 0, 12, 12, 0xB8074A, 0, COLORS),
    "masked copy": lambda dc: dc.mask_blt(0, 0, 12, 12, 0, 0, 0xAACC0020, COLORS, BITS, 0, 0),
    "two operations": lambda dc: dc.mask_blt(0, 0, 12, 12, 0, 0, 0x66CC0020, COLORS, BITS, 0, 0),
    "constant alpha": lambda dc: dc.alpha_blend(0, 0, 14, 14, 0, 0, 12, 12, 0x800000, COLORS),
    "transparent": lambda dc: dc.transparent_blt(0, 0, 14, 14, 0, 0, 12, 12, 0xFFFFFF, COLORS),
    "plg": lambda dc: dc.plg_blt(((0, 0), (14, 0), (0, 14)), 0, 0, 12, 12, COLORS),
    "masked plg": lambda dc: dc.plg_blt(((0, 0), (14, 0), (0, 14)), 0, 0, 12, 12, COLORS, BITS, 0, 0),
}


@pytest.mark.parametrize("kind", KINDS)
def test_a_clip_with_gaps_hides_only_its_own_pixels(kind):
    def drawn(*holes):
        context = RasterContext(SIZE, SIZE)
        context.select_object(context.create_brush(0, 0x3060C0, 0))
        context.set_graphics_mode(2)
        context.set_stretch_mode(COLORONCOLOR)
        for hole in holes:
            context.exclude_clip_rect(*hole)
        context.set_world_transform(0.8, 0.5, -0.5, 0.8, 9, 2)
        KINDS[kind](context)
        return context.image.copy()

    holes = [(x, y, x + 2, y + 5) for x in range(1, SIZE, 5) for y in range(0, SIZE, 7)]
    whole, blank = drawn(), RasterContext(SIZE, SIZE).image
    assert whole != blank
    expected = whole.copy()
    for hole in holes:
        expected.paste(blank.crop(hole), hole)
    assert drawn(*holes) == expected


@pytest.mark.parametrize("turn", ((1, 0, 0, 1, 0, 0), (0.8, 0.5, -0.5, 0.8, 9, 2)))
def test_a_damaged_source_does_not_stop_an_operation_that_ignores_it(turn):
    damaged = BitmapData("dib", COLORS.data[:20])
    calls = (
        lambda dc: dc.pat_blt(0, 0, 14, 14, 0x5A0049),
        lambda dc: dc.stretch_dib(0, 0, 14, 14, 0, 0, 12, 12, 0x5A0049, 0, damaged),
        lambda dc: dc.dib_bit_blt(0, 0, 14, 14, 0, 0, 0x5A0049, damaged),
        lambda dc: dc.dib_stretch_blt(0, 0, 14, 14, 0, 0, 12, 12, 0x5A0049, damaged),
        lambda dc: dc.mask_blt(0, 0, 14, 14, 0, 0, 0x5A0049, damaged),
    )
    drawn = set()
    for call in calls:
        context = RasterContext(SIZE, SIZE)
        context.select_object(context.create_brush(0, 0x3060C0, 0))
        context.set_graphics_mode(2)
        context.set_world_transform(*turn)
        call(context)
        drawn.add(context.image.tobytes())
    assert len(drawn) == 1 and set(drawn.pop()) != {255}


def turned():
    context = RasterContext(SIZE, SIZE)
    context.set_graphics_mode(2)
    context.set_stretch_mode(COLORONCOLOR)
    context.set_world_transform(0.8, 0.5, -0.5, 0.8, 9, 2)
    return context


def ones(width, height):
    """A mask that selects every pixel."""
    return encode_dib(width, height, (1,) * width * height, depth=1, colors=((0, 0, 0), (255, 255, 255)))


BEYOND = {"left": (-1, 0, 5, 5), "top": (0, -1, 5, 5), "right": (8, 0, 5, 5), "bottom": (0, 8, 5, 5)}


@pytest.mark.parametrize("source", BEYOND.values(), ids=BEYOND)
def test_a_copy_leaves_alone_what_lies_beyond_the_picture(source):
    left, top, width, height = source
    black = encode_dib(12, 12, (0,) * 144, depth=24)
    whole = ones(12, 12)
    calls = (
        lambda dc, *place: dc.dib_stretch_blt(0, 0, 10, 10, *place, SRCCOPY, black),
        lambda dc, *place: dc.plg_blt(((0, 0), (10, 0), (0, 10)), *place, black),
        lambda dc, *place: dc.mask_blt(0, 0, 10, 10, *place[:2], 0xAACC0020, black, whole, 0, 0, src_size=place[2:]),
    )
    for call in calls:
        inside, partly = turned(), turned()
        call(inside, 0, 0, width, height)
        call(partly, *source)
        full, part = (dc.image.convert("L").histogram()[0] for dc in (inside, partly))
        assert 0 < part < full


def blank(context):
    return set(context.image.tobytes()) == {255}


BLENDS = {
    "alpha": lambda dc, *places: dc.alpha_blend(*places, 0x800000, COLORS),
    "transparent": lambda dc, *places: dc.transparent_blt(*places, 0xFFFFFF, COLORS),
}


@pytest.mark.parametrize("blend", BLENDS.values(), ids=BLENDS)
def test_a_blend_needs_all_of_its_source_and_no_negative_size(blend):
    context = turned()
    for source in BEYOND.values():
        blend(context, 0, 0, 10, 10, *source)
    for place in ((10, 0, -10, 10, 0, 0, 5, 5), (0, 10, 10, -10, 0, 0, 5, 5)):
        blend(context, *place)
    for source in ((5, 0, -5, 5), (0, 5, 5, -5)):
        blend(context, 0, 0, 10, 10, *source)
    assert blank(context)
    blend(context, 0, 0, 10, 10, 7, 7, 5, 5)
    assert not blank(context)


@pytest.mark.parametrize("rop", (0xAACC0020, 0x66CC0020))
def test_a_mask_is_as_large_as_the_source(rop):
    def draw(columns, across, down):
        context = turned()
        context.mask_blt(0, 0, across, down, 2, 2, rop, COLORS, ones(columns, 6), 0, 0, src_size=(6, 6))
        return context

    assert not blank(draw(6, 12, 12))
    assert blank(draw(5, 5, 6))


@pytest.mark.parametrize("rop", (0xF0550009, 0x5A5A0049))
def test_a_masked_operation_may_ignore_its_source(rop):
    drawn = set()
    for source in (None, COLORS, BitmapData("dib", COLORS.data[:20])):
        context = turned()
        context.select_object(context.create_brush(0, 0x3060C0, 0))
        context.mask_blt(0, 0, 12, 12, 0, 0, rop, source, BITS, 0, 0)
        drawn.add(context.image.tobytes())
    assert len(drawn) == 1 and set(drawn.pop()) != {255}


def test_a_null_brush_draws_nothing_where_an_operation_reads_it():
    calls = (
        lambda dc: dc.stretch_dib(0, 0, 12, 12, 0, 0, 12, 12, 0xB8074A, 0, COLORS),
        lambda dc: dc.mask_blt(0, 0, 12, 12, 0, 0, 0xCCF00021, COLORS, BITS, 0, 0),
        lambda dc: dc.mask_blt(0, 0, 12, 12, 0, 0, 0xF0CC0020, COLORS, BITS, 0, 0),
        lambda dc: dc.mask_blt(0, 0, 12, 12, 0, 0, 0x55F00021, None, BITS, 0, 0),
    )
    for call in calls:
        context = turned()
        context.select_object(context.create_brush(1, 0, 0))
        call(context)
        assert blank(context)
        context.select_object(context.create_brush(0, 0x3060C0, 0))
        call(context)
        assert not blank(context)
