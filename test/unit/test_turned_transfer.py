import random
import struct
from fractions import Fraction
from itertools import chain
from math import ceil, floor

import pytest
from PIL import Image, ImageChops

from pillow_wmf import Limits, RasterContext
from pillow_wmf.bitmap import encode_dib, read_dib
from pillow_wmf.constants import BLACKONWHITE, COLORONCOLOR, HALFTONE, SRCCOPY, WHITEONBLACK
from pillow_wmf.geometry import coverage_spans
from pillow_wmf.objects import BitmapData
from pillow_wmf.turned_bits import TurnedBits, parallelogram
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


def test_a_row_of_a_picture_is_its_sample_at_each_position():
    chosen, coarse, drawn = random.Random(625), 0, 0
    for _ in range(600):
        width, height, most = (
            chosen.randint(1, 256),
            chosen.randint(1, 256),
            chosen.choice((99, 9999, 1 << 20, 1 << 40)),
        )
        # Each pixel says where it is, and only those have a blue.
        places = Image.merge("RGB", [Image.new("L", (width, height), 255)] * 3)
        places.putdata([(x, y, 255) for y in range(height) for x in range(width)])
        corners = tuple((chosen.randint(-most, most), chosen.randint(-most, most)) for _ in range(3))
        placement = Placement(corners, (0, 0, width, height))
        if not placement._sides[-1]:
            continue
        y, start = chosen.randint(-most, most) // 16, chosen.randint(-most, most) // 16
        row = placement.sampled(places, y, start, start + 90)
        if row is None:
            coarse += 1
            continue
        expected = [
            (u, v, 255) if 0 <= u < width and 0 <= v < height else (0, 0, 0)
            for u, v in placement.positions(y, start, start + 90)
        ]
        assert row.tobytes() == bytes(chain.from_iterable(expected))
        drawn += any(map(any, expected))
    assert coarse > 50 and drawn > 50


def slanted(name, size, clipped):
    """A page with a random source of this size that a turned or slanted call draws."""
    chosen, (width, height) = random.Random(size[0]), size
    header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 32, 0, 0, 0, 0, 0, 0)
    pixels = b"".join(chosen.choice((b"\0\0\0\0", b"\x10\x20\x30\x40", b"\xff" * 4)) for _ in range(width * height))
    source = BitmapData("dib", header + b"\x10\x20\x30\x40" + pixels[4:])  # One pixel has to be seen, too.
    header = struct.pack("<IiiHHIIiiIIII", 40, width + 3, height + 2, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0xFFFFFF)
    mask = BitmapData("dib", header + b"\x35" * ((width + 34) // 32 * 4 * (height + 2)))
    context = RasterContext(150, 90, background=(250, 160, 90), trace_calls=False)
    if clipped:
        context.exclude_clip_rect(50, 20, 70, 60)
        context.intersect_clip_rect(9, 5, 140, 80)
    context.set_stretch_mode(HALFTONE if name == "smooth" else COLORONCOLOR)
    corners = ((20, 3), (145, 21), (-9, 70))
    if name in ("slant", "mask"):
        across = (0, 0, width, height) if name == "mask" else (-1, -1, width + 3, height + 2)
        context.plg_blt(corners, *across, source, *((mask, 2, 1) if name == "mask" else (None, 0, 0)))
        return context.image.tobytes()
    context.set_graphics_mode(2)
    context.set_world_transform(0.95, 0.3, -0.4, 1.1, 25, -9)
    if name == "transparent":
        context.transparent_blt(0, 0, 120, 60, 0, 0, width, height, 0xFFFFFF, source)
    elif name == "blend":
        context.alpha_blend(0, 0, 120, 60, 0, 0, width, height, 0x01FF0000, source)
    else:
        rectangle = (-1, -1, width + 3, height + 2) if name == "beyond" else (0, 0, width, height)
        context.stretch_dib(0, 0, 120, 60, *rectangle, 0x660046 if name == "invert" else SRCCOPY, 0, source)
    return context.image.tobytes()


@pytest.mark.parametrize("clipped", (False, True))
@pytest.mark.parametrize("size", ((1, 1), (5, 4), (40, 30), (300, 200)))
@pytest.mark.parametrize("name", ("copy", "invert", "beyond", "smooth", "transparent", "blend", "slant", "mask"))
def test_wide_rows_are_what_each_pixel_gives(monkeypatch, name, size, clipped):
    asked, positions = [], Placement.positions
    monkeypatch.setattr(Placement, "positions", lambda *a: asked.append(a[3] - a[2]) or positions(*a))
    pages = []
    for least in (1, 1 << 30):
        monkeypatch.setattr("pillow_wmf.turned_transfer.SAMPLED_RUN", least)
        pages.append((slanted(name, size, clipped), sum(asked)))
        asked.clear()
    (rows, few), (single, many) = pages
    assert rows == single and rows != RasterContext(150, 90, background=(250, 160, 90)).image.tobytes()
    assert few < many / 5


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


def placed_bits(bits, corners, width, height, wide):
    """Where each bit lies, one by one: its pixels, given its corners as fractions of a pixel."""
    (x0, y0), (x1, y1), (x2, y2) = corners

    def corner(u, v):
        u, v = Fraction(u, 16 * width), Fraction(v, 16 * height)
        return (
            Fraction(y0, 16) + u * (y1 - y0) + v * (y2 - y0),
            Fraction(x0, 16) + u * (x1 - x0) + v * (x2 - x0),
        )

    def crossing(start, end, row):
        return ceil(start[1] + (row - start[0]) * (end[1] - start[1]) / (end[0] - start[0]))

    for u, v in bits:
        first, upper, lower, last = sorted(corner(u + i, v + j) for i in (0, 1) for j in (0, 1))
        start, stop = ceil(first[0]), ceil(last[0])
        # Bits between two rows of pixels show in the lower one.
        thin = wide and start == stop
        for row in range(start, stop + thin):
            ends = (
                crossing(first, upper, row) if row < upper[0] and not thin else crossing(upper, last, row),
                crossing(first, lower, row) if row < lower[0] or thin else crossing(lower, last, row),
            )
            yield from ((x, row) for x in range(min(ends), max(ends) + wide))


@pytest.mark.parametrize("mode", (BLACKONWHITE, WHITEONBLACK, COLORONCOLOR))
def test_turned_bits_go_where_each_of_them_lies(mode):
    choice = random.Random(mode)
    for _ in range(150):
        width, height = choice.randint(1, 30), choice.randint(1, 30)
        marks = [int(choice.random() < choice.choice((0.05, 0.5, 0.95))) for _ in range(width * height)]
        bitmap = read_dib(encode_dib(width, height, marks, depth=1, colors=((0, 0, 0), (255, 255, 255))))
        corners = tuple((choice.randint(-150, 150), choice.randint(-150, 150)) for _ in range(3))
        turned = TurnedBits(bitmap, (0, 0, width, height), corners, mode)
        left, top, right, bottom = window = turned.box
        winning = int(mode != BLACKONWHITE)
        bits = [(i % width, i // width) for i, mark in enumerate(marks) if mark == winning]
        chosen = set(placed_bits(bits, corners, width, height, mode != COLORONCOLOR))
        inside = {
            (x, y) for y, start, stop in coverage_spans((parallelogram(corners),), *window) for x in range(start, stop)
        }
        rows = turned.rows(window, missing=2)
        for y in range(top, bottom):
            for x in range(left, right):
                expected = (winning if (x, y) in chosen else 1 - winning) if (x, y) in inside else 2
                assert rows[y - top][x - left] in (expected, 2 if mode == COLORONCOLOR else expected)


def test_a_picture_that_falls_between_two_pixels_draws_nothing():
    context = RasterContext(9, 9)
    context.set_graphics_mode(2)
    context.set_stretch_mode(BLACKONWHITE)
    context.set_world_transform(0.01, 0.02, 0.02, 0.01, 4.3, 4.3)
    context.plg_blt(((0, 0), (9, 1), (1, 9)), 0, 0, 12, 12, BITS)
    assert not ImageChops.invert(context.image).getbbox()


@pytest.mark.parametrize("mode", (BLACKONWHITE, WHITEONBLACK))
def test_a_large_turned_picture_costs_by_the_rows_it_reaches(mode):
    size = 512
    context = RasterContext(40, 40, trace_calls=False, limits=Limits(max_painted_pixels=500_000))
    context.set_stretch_mode(mode)
    picture = encode_dib(size, size, (1,) * size * size, depth=1, colors=((255, 0, 0), (0, 0, 255)))
    context.plg_blt(((5, 0), (39, 5), (0, 34)), 0, 0, size, size, picture)
    assert context.image.getpixel((20, 20)) == (0, 0, 255)
