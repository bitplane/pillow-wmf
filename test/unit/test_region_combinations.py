"""Combining regions gives what combining their pixels does, in the only form of bands that a region has."""

import random

import pytest

from pillow_wmf.clip import RegionMask


def pixels(region):
    return {
        (x, y)
        for left, top, right, bottom in region.rectangles()
        for y in range(top, bottom)
        for x in range(left, right)
    }


def some_region(source, place):
    """Boxes near a place, of which there can be none."""
    boxes = []
    for _ in range(source.choice((0, 1, 2, 6))):
        x, y = (at + source.randrange(8) for at in place)
        boxes.append((x, y, x + source.randrange(1, 6), y + source.randrange(1, 6)))
    return RegionMask.from_rectangles(boxes)


@pytest.mark.parametrize("seed", range(150))
def test_two_regions_combine_as_their_pixels_do(seed):
    source = random.Random(seed)
    first = some_region(source, (0, 0))
    second = some_region(source, (source.randrange(-12, 13), source.randrange(-12, 13)))
    ours, theirs = pixels(first), pixels(second)
    for name in ("union", "intersection", "difference", "symmetric_difference"):
        found = getattr(first, name)(second)
        wanted = getattr(ours, name)(theirs)
        assert pixels(found) == wanted
        assert found == RegionMask.from_rectangles([(x, y, x + 1, y + 1) for x, y in wanted])
    box = 1, 2, 7, 9
    assert pixels(first.clipped(box)) == {(x, y) for x, y in ours if 1 <= x < 7 and 2 <= y < 9}
