"""Contours that overlap, in groups for programs that fill any of them by turns.

Many readers of WMF files don't know SetPolyFillMode, and leave holes where contours of one record overlap.
"""

from fractions import Fraction
from itertools import accumulate, combinations, pairwise, product

from .conversion_strips import apart, crosses, strips

MOST_CONTOURS = 256
MOST_POINTS = 96  # Of a contour that isn't convex.


def paints_again(rop2):
    """Whether it changes nothing if a mode paints a place a second time."""
    bits = rop2 - 1
    return all(bits >> pen & 3 != 1 for pen in (0, 2))


def paints_over(rop2):
    """Whether it doesn't matter to a mode what is there before."""
    bits = rop2 - 1
    return all(bits >> pen & 3 in (0, 3) for pen in (0, 2))


def layers(contours):
    """Contours that wind, in as few groups as it takes that filling each by turns gives the same, if possible.

    The groups one after the other fill what they do together: contours that could cancel each other out stay in one.
    """
    contours = tuple(contours)
    if len(contours) > MOST_CONTOURS:
        return [contours]
    boxes = list(map(_box, contours))
    if not any(_overlap(*pair) for pair in combinations(boxes, 2)) and not any(crosses([each]) for each in contours):
        return [contours]
    turns = list(map(_turn, contours))
    groups = [{index} for index in range(len(contours))]
    for first, second in combinations(range(len(contours)), 2):
        if turns[first] * turns[second] <= 0 and _overlap(boxes[first], boxes[second]):
            both = groups[first] | groups[second]
            for index in both:
                groups[index] = both
    found = []
    for group in {min(each): each for each in groups}.values():
        whole = [contours[index] for index in sorted(group)]
        parts = strips(whole) if crosses(whole) else None
        if parts is None or len(parts) < 2:
            _put(found, whole, [boxes[index] for index in group], None)
        else:
            for contour, triangles in parts:
                _put(found, [contour], [_box(contour)], triangles)
    return (
        [tuple(contour for each, *_ in layer for contour in each) for layer in found] if len(found) > 1 else [contours]
    )


def _put(found, contours, boxes, triangles):
    """Add contours to the first layer where they cover nothing, or to a new one."""

    def free(layer):
        near = (covered for _, others, covered in layer if any(_overlap(*pair) for pair in product(boxes, others)))
        return all(triangles and covered and apart(triangles, covered) for covered in near)

    layer = next(filter(free, found), None)
    if layer is None:
        found.append(layer := [])
    layer.append((contours, boxes, triangles))


def _box(points):
    across, down = zip(*points, strict=True)
    return min(across), min(down), max(across), max(down)


def _overlap(first, second):
    return first[0] < second[2] and second[0] < first[2] and first[1] < second[3] and second[1] < first[3]


def crowded(lines, reach):
    """Whether the boxes of any two lines meet, where pens reach this far from them across and upright."""
    if len(lines) > MOST_CONTOURS:
        return True
    boxes = [
        (left - reach[0], top - reach[1], right + reach[0], bottom + reach[1])
        for left, top, right, bottom in map(_box, lines)
    ]
    return any(_overlap(*pair) for pair in combinations(boxes, 2))


def _turn(points):
    """1 or -1 if a contour winds that way around everything that it holds, or else 0."""
    edges = [(a, b) for a, b in zip(points, points[1:] + points[:1], strict=True) if a != b]
    ways = [(b[0] - a[0], b[1] - a[1]) for a, b in edges]
    bends = [a[0] * b[1] - a[1] * b[0] for a, b in zip(ways, ways[1:] + ways[:1], strict=True)]
    sign = 1 if sum(a[0] * b[1] - a[1] * b[0] for a, b in edges) > 0 else -1
    rising = [way[1] > 0 for way in ways if way[1]]
    if all(bend * sign >= 0 for bend in bends) and sum(a != b for a, b in pairwise(rising)) <= 2:
        return sign
    if len(edges) > MOST_POINTS:
        return 0
    slanted = [(a, b) if a[1] < b[1] else (b, a) for a, b in edges if a[1] != b[1]]
    levels = {point[1] for point in points} | {level for pair in combinations(slanted, 2) for level in _crossing(*pair)}
    lines = [(a, b, 1 if a[1] < b[1] else -1) for a, b in edges if a[1] != b[1]]
    found = set()
    for above, below in pairwise(sorted(levels)):
        level = Fraction(above + below) / 2
        met = sorted(
            (a[0] + (b[0] - a[0]) * (level - a[1]) / (b[1] - a[1]), way)
            for a, b, way in lines
            if min(a[1], b[1]) < level < max(a[1], b[1])
        )
        found.update(
            count > 0
            for count, (at, following) in zip(
                accumulate(way for _, way in met), pairwise(at for at, _ in met), strict=False
            )
            if count and at != following
        )
        if len(found) > 1:
            return 0
    return sign if found else 0


def _crossing(first, second):
    """The level where two lines that go down cross, if they do."""
    (ax, ay), (bx, by) = first
    (cx, cy), (dx, dy) = second
    if max(ay, cy) >= min(by, dy) or max(ax, bx) < min(cx, dx) or max(cx, dx) < min(ax, bx):
        return
    across = (bx - ax) * (dy - cy) - (dx - cx) * (by - ay)
    if not across:
        return
    part = Fraction((cx - ax) * (dy - cy) - (dx - cx) * (cy - ay), across)
    level = ay + part * (by - ay)
    if max(ay, cy) < level < min(by, dy):
        yield level
