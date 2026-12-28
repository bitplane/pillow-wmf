"""Rectangle outlines: geometric pens keep their joins, CreatePen pens mitre."""

import pytest

from pillow_wmf import RasterContext
from pillow_wmf.emf import Metafile, Recorder

PS_GEOMETRIC, PS_JOIN_MITER = 0x00010000, 0x2000


def drawn(pen, *, mode=1, clockwise=False, box=(3, 3, 11, 11), world=None):
    context = RasterContext(14, 14, background=(255, 255, 255), trace_calls=False)
    context.set_graphics_mode(mode)
    if world:
        context.set_world_transform(*world)
    context.select_object(pen(context))
    if clockwise:
        context.set_arc_direction(2)
    context.rectangle(*box)
    image = context.image.convert("RGB")
    rows = ["".join(".#"[image.getpixel((x, y)) == (255, 0, 0)] for x in range(14)) for y in range(14)]
    return [row.rstrip(".").lstrip() for row in rows if "#" in row]


def geometric(style=0, width=3):
    return lambda context: context.ext_create_pen(PS_GEOMETRIC | style, width, 0x0000FF)


# Windows' own pixels: it rounds every corner but the left-top one.
ROUND = [
    "..##########",
    "..###########",
    "..###########",
    *["..###.....###"] * 5,
    "..###########",
    "..###########",
    "...#########",
]
SQUARE = [*["..###########"] * 3, *["..###.....###"] * 5, *["..###########"] * 3]


@pytest.mark.parametrize("mode,box", [(1, (3, 3, 12, 12)), (2, (3, 3, 11, 11))])
def test_only_round_joined_geometric_pens_round_the_corners(mode, box):
    # GM_ADVANCED, as EMF playback: the box includes its far edges.
    assert drawn(geometric(), mode=mode, box=box) == ROUND
    assert drawn(geometric(PS_JOIN_MITER), mode=mode, box=box) == SQUARE
    assert drawn(lambda context: context.create_pen(0, 3, 0x0000FF), mode=mode, box=box) == SQUARE


def test_a_page_that_holds_a_world_transform_draws_boxes_as_the_transform_does():
    def rows(in_page):
        context = RasterContext(14, 14, background=(255, 255, 255), trace_calls=False)
        context.set_map_mode(8)
        context.set_window_extent(100, 10)
        context.set_viewport_extent(50, 10)
        context.mapping.world_in_page = in_page
        context.select_object(context.create_pen(0, 2, 0x0000FF))
        context.rectangle(4, 2, 20, 8)
        image = context.image.convert("RGB")
        return ["".join(".#"[image.getpixel((x, y)) == (255, 0, 0)] for x in range(14)) for y in range(14)]

    # The pen is a pixel wide across and two down: a hairline, unless there is a transform.
    hairline, wide = rows(False), rows(True)
    assert [row.count("#") for row in hairline] == [0, 0, 8, 2, 2, 2, 2, 8, *[0] * 6]
    assert [row.count("#") for row in wide] == [0, 9, 9, 2, 2, 2, 2, 9, 9, *[0] * 5]


def test_clockwise_rectangles_start_from_the_opposite_edge():
    turned = drawn(geometric(width=2), mode=2, clockwise=True)
    assert turned != drawn(geometric(width=2), mode=2)
    assert drawn(lambda context: context.create_pen(0, 3, 0x0000FF), mode=2, clockwise=True) == SQUARE


def test_a_mirroring_transform_turns_the_walk():
    # Windows' own pixels.
    assert drawn(geometric(width=4), mode=2, world=(-1, 0, 0, 1, 14, 0)) == [
        "....########",
        *["..###########"] * 2,
        ".############",
        *[".####....####"] * 4,
        *[".############"] * 3,
        "..###########",
    ]


def test_recorded_bounds_take_the_miter_limit_only_for_mitred_frames():
    def bounds(create):
        recorder = Recorder()
        recorder.select_object(create(recorder))
        recorder.rectangle(20, 20, 40, 30)
        return Metafile.from_bytes(recorder.to_bytes()).header.bounds

    round_joined, mitred = bounds(geometric(width=6)), bounds(geometric(PS_JOIN_MITER, 6))
    assert round_joined == (16, 16, 43, 33)
    assert mitred == bounds(lambda recorder: recorder.create_pen(0, 6, 0x0000FF))
    assert mitred[0] < round_joined[0] and mitred[2] > round_joined[2]
