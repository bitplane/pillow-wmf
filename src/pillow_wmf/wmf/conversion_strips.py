"""The outline of a wide line that crosses itself, in parts that don't.

A line between two corners of a contour cuts it into two that wind around each point as often together as it does. If
the triangles that such lines leave all turn the same way, they fill together exactly what the contour does.
"""

from itertools import pairwise

MOST_CORNERS = 2048
MOST_STARTS = 12
MOST_TRIES = 4  # For each corner.
MOST_MEETINGS = 200_000


def crosses(contours):
    """Whether lines of contours meet anywhere but at the ends they share."""
    lines = []
    for number, points in enumerate(contours):
        edges = [(a, b) for a, b in pairwise((*points, points[0])) if a != b]
        last = len(edges) - 1
        lines += [(min(a[1], b[1]), max(a[1], b[1]), a, b, number, at, last) for at, (a, b) in enumerate(edges)]
    if len(lines) > MOST_CORNERS:
        return False
    active, tried = [], 0
    for line in sorted(lines):
        top, _, a, b, number, at, last = line
        active = [other for other in active if other[1] >= top]
        tried += len(active)
        if tried > MOST_MEETINGS:
            return False
        for _, _, c, d, owner, place, _ in active:
            if max(a[0], b[0]) < min(c[0], d[0]) or max(c[0], d[0]) < min(a[0], b[0]):
                continue
            if owner == number and abs(place - at) in (1, last):
                continue
            if _side(a, b, c) * _side(a, b, d) <= 0 and _side(c, d, a) * _side(c, d, b) <= 0:
                return True
        active.append(line)
    return False


def strips(contours):
    """Parts of outlines that fill the same together and don't cross themselves, or None if they aren't found.

    Each is a contour and its triangles. A part starts on the last triangle of the one before, to leave no seam.
    """
    contours = [_corners(points) for points in contours]
    contours = [points for points in contours if len(points) > 2]
    if sum(map(len, contours)) > MOST_CORNERS:
        return None
    way = 1 if sum(map(_area, contours)) > 0 else -1
    # A closed line has two sides, one after the other. From the last contour on, what is known of the rest is enough.
    rest = {len(contours): []}
    for index in reversed(range(len(contours))):
        for count in (1, 2):
            if index + count in rest and (ribbon := _ribbon(contours[index : index + count], way)):
                rest[index] = _simple(*ribbon) + rest[index + count]
                break
    return rest.get(0)


def _area(points):
    return sum(_side((0, 0), a, b) for a, b in pairwise((*points, points[0])))


def apart(first, second):
    """Whether no triangle of one part covers any of another's."""
    return all(_apart(one, other) for one in first for other in second)


def _side(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _corners(points):
    points = tuple(b for a, b in pairwise((None, *points)) if a != b)
    return points[:-1] if points[:1] == points[-1:] else points


def _distance(a, b):
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2


def _ribbon(contours, sign):
    """The corners of an outline, and the steps along its two sides that leave triangles of one sign."""
    if len(contours) == 1:
        (points,) = contours
        # The end of a line is a good place to start.
        starts = sorted(range(len(points)), key=lambda at: _distance(points[at - 1], points[at]), reverse=True)
        half = MOST_STARTS // 2
        tries = (points[at:] + points[:at] for at in dict.fromkeys(starts[:half] + starts[-half:]))
    elif len(contours) == 2:
        outer, inner = contours
        near = [min(range(len(inner)), key=lambda at: _distance(point, inner[at])) for point in outer]
        starts = sorted(range(len(outer)), key=lambda at: _distance(outer[at], inner[near[at]]))[:MOST_STARTS]
        tries = (outer[at:] + outer[: at + 1] + inner[near[at] :] + inner[: near[at] + 1] for at in starts)
    else:
        return None
    for points in tries:
        steps = _steps(points, sign)
        if steps is not None:
            return points, steps
    return None


def _steps(points, sign):
    """The sides of a ribbon to go along in turn, from its first and last corner until they meet, if there is a way."""
    left, right, steps, seen, untried = 0, len(points) - 1, [], set(), []
    for _ in range(MOST_TRIES * len(points)):
        if left + 1 >= right:
            return steps
        a, b, c, d = points[left], points[left + 1], points[right - 1], points[right]
        ways = [step for step, corner in ((True, b), (False, c)) if _side(d, a, corner) * sign >= 0]
        ways = [step for step in ways if (left + step, right - (not step)) not in seen]
        if len(ways) > 1:
            shorter = _distance(b, d) <= _distance(a, c)
            untried.append((left, right, len(steps), not shorter))
            ways = [shorter]
        if ways:
            step = ways[0]
        elif untried:
            left, right, count, step = untried.pop()
            del steps[count:]
        else:
            return None
        steps.append(step)
        left, right = left + step, right - (not step)
        seen.add((left, right))
    return None


def _simple(points, steps):
    """The parts of a ribbon whose triangles don't cover each other."""
    found, left, right = [], 0, len(points) - 1
    for step in steps:
        triangle = points[left], points[right], points[left + 1 if step else right - 1]
        ends = left, right
        left, right = left + step, right - (not step)
        if _side(*triangle):
            found.append((triangle, ends, (left, right), _height(triangle)))
    if not found:
        return []
    parts, start = [], 0
    thick = max(height for *_, height in found) / 16
    for index, (triangle, *_) in enumerate(found):
        if all(_apart(triangle, other) for other, *_ in found[start:index]):
            continue
        # Rounding can turn a thin triangle over, so that a cut beside one shows.
        cut = index - 1
        while cut > start and found[cut][3] < thick and _apart(triangle, found[cut - 1][0]):
            cut -= 1
        parts.append((start, cut))
        start = cut if _apart(triangle, found[cut][0]) else index
    parts.append((start, len(found) - 1))
    result = []
    for start, end in parts:
        first, last = found[start][1] if start else (0, len(points) - 1)
        to, back = found[end][2] if end + 1 < len(found) else (left, right)
        corners = points[first : to + 1] + points[back : last + 1]
        result.append(((*corners, corners[0]), [triangle for triangle, *_ in found[start : end + 1]]))
    return result


def _height(triangle):
    """The square of the height of a triangle on its longest side."""
    longest = max(_distance(a, b) for a, b in pairwise((*triangle, triangle[0])))
    return _side(*triangle) ** 2 / longest


def _apart(first, second):
    """Whether two triangles share no more than an edge."""
    for mine, other in ((first, second), (second, first)):
        way = 1 if _side(*mine) > 0 else -1
        if any(all(_side(a, b, point) * way <= 0 for point in other) for a, b in pairwise((*mine, mine[0]))):
            return True
    return False
