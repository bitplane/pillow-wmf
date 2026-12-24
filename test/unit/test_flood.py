from collections import deque
from random import Random

import pytest

from pillow_wmf import Limits, RasterContext
from pillow_wmf.flood import flood_spans


def test_scanlines_match_independent_four_neighbour_search():
    random = Random(721)
    for _ in range(100):
        eligible = {(x, y) for y in range(19) for x in range(23) if random.random() < 0.7}
        seed = random.randrange(-1, 24), random.randrange(-1, 20)
        expected = set()
        pending = deque([seed])
        while pending:
            x, y = pending.popleft()
            if (x, y) not in eligible or (x, y) in expected:
                continue
            expected.add((x, y))
            pending.extend(((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)))
        rows = [bytearray((x, y) in eligible for x in range(24)) for y in range(19)]
        spans = flood_spans(19, seed, rows.__getitem__)
        actual = [(x, y) for y, left, right in spans for x in range(left, right)]
        assert len(actual) == len(set(actual))
        assert set(actual) == expected


def test_tall_fill_does_not_recurse():
    assert len(flood_spans(10000, (0, 0), lambda y: bytearray((1, 0)))) == 10000


@pytest.mark.parametrize("mode", (0, 1))
def test_fill_preserves_current_position_and_selected_state(mode):
    context, control = RasterContext(8, 8), RasterContext(8, 8)
    for dc in (context, control):
        dc.move_to(3, 4)
        dc.select_object(dc.create_pen(0, 0, 0x123456))
        dc.select_object(dc.create_brush(0, 0x654321, 0))
        dc.set_rop2(7)
    context.ext_flood_fill(0, 0, 0 if mode == 0 else 0xFFFFFF, mode)
    # Equalize pixels only; subsequent drawing must still use the original state.
    control.image.paste(context.image)
    for dc in (context, control):
        dc.line_to(7, 4)
        dc.rectangle(0, 0, 3, 3)
    assert context.image.tobytes() == control.image.tobytes()


def test_unknown_mode_fails_without_filling():
    dc = RasterContext(8, 8)
    before = dc.image.tobytes()
    dc.ext_flood_fill(0, 0, 0, 2)
    assert dc.image.tobytes() == before


@pytest.mark.parametrize("mode", (0, 1))
def test_a_fill_costs_by_its_runs(mode):
    dc = RasterContext(100, 100, trace_calls=False, limits=Limits(max_painted_pixels=1_000_000))
    brushes = [dc.create_brush(0, color, 0) for color in (0, 0xFFFFFF)]
    for times in range(50):
        dc.select_object(brushes[times % 2])
        dc.ext_flood_fill(5, 5, 0x123456 if mode == 0 else (0xFFFFFF, 0)[times % 2], mode)
    assert dc.image.getcolors() == [(10000, (255, 255, 255))]


@pytest.mark.parametrize("mode", (0, 1))
def test_a_hatched_fill_reaches_around_corners_and_respects_the_clip(mode):
    """The gaps of the hatch, the pixels beyond the clip and those behind a wall stay."""
    dc = RasterContext(40, 40)
    dc.select_object(dc.create_brush(0, 0x0000FF, 0))
    dc.pat_blt(10, 0, 2, 35, 0xF00021)
    dc.exclude_clip_rect(20, 0, 22, 40)
    before = dc.image.copy()
    dc.set_background_mode(1)
    dc.select_object(dc.create_brush(2, 0, 0))
    dc.ext_flood_fill(0, 0, 0x0000FF if mode == 0 else 0xFFFFFF, mode)
    changed = {(x, y) for x in range(40) for y in range(40) if dc.image.getpixel((x, y)) != before.getpixel((x, y))}
    rows = {y for _, y in changed}
    assert len(rows) == 5 and len({y % 8 for y in rows}) == 1
    assert changed == {(x, y) for y in rows for x in range(20) if x not in (10, 11) or y >= 35}
