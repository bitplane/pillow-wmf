"""The strokes of letters that are too thin for the pixels of a filled polygon.

GDI draws the pixel nearest to a stroke of a letter that passes between two of them. The corners of a polygon go to
whole pixels first, so that a small letter would lose its stems. A hairline in such a stroke has the pixel at the size
that the picture is made for, and can hardly be seen in the larger area at others.
"""

from bisect import bisect_left
from collections import defaultdict
from itertools import accumulate
from math import ceil, floor, inf

THIN = 1.5  # The strokes that may be lost, in pixels.
NEAR = 0.125  # How far from where it should be a hairline may be, in pixels.
LAST = 0.4375  # The last sixteenth that rounds down.
CLOSE = 1e-9  # Slopes nearer than this to a limit are tried on each point.


def hairlines(polygons, reach=inf):
    """Lines through the pixels of thin strokes that filling these polygons leaves out, all in pixels.

    What is farther out than ``reach`` isn't looked at: letters may be drawn millions of pixels wide.
    """
    whole = [[tuple(floor(value + 0.5) for value in point) for point in polygon] for polygon in polygons]
    lines, drawn = [], set()
    for axis in (1, 0):  # First the strokes that rows cross, then those that columns do.
        lost, wide = {}, []
        filled = _crossed(whole, axis, 0, reach)
        for row, spans in _crossed(polygons, axis, 0.5, reach).items():
            solid = [(ceil(end), ceil(start)) for start, end in filled.get(row, ()) if ceil(start) < ceil(end)]
            for start, end in spans:
                if end - start >= THIN:
                    edges = floor(start), floor(start + 0.5), floor(end + 0.5) - 1, floor(end)
                    wide += ((pixel, row, start, end) for pixel in edges if not _has(solid, pixel, 0))
                    continue
                middle = (start + end) / 2
                pixel = floor(middle)
                if _has(solid, pixel, 1):
                    continue
                if not any((row, near) in drawn for near in (pixel - 1, pixel, pixel + 1)):
                    lost[pixel, row] = middle, row
        corners = {}
        for pixel, row, start, end in wide:  # Where a lost stroke meets one along the row.
            for near in (row - 1, row + 1):
                if (middle := lost.get((pixel, near), (inf,))[0]) >= start and middle <= end:
                    corners.setdefault((pixel, row), (middle, row))
        lost = {place: (min(middle, place[0] + LAST), row + LAST) for place, (middle, row) in (corners | lost).items()}
        if axis:
            drawn.update(lost)
        lines += [line if axis else [point[::-1] for point in line] for line in _joined(lost)]
    return lines


def _crossed(polygons, axis, middle, reach):
    """From where to where each row is inside of polygons, counted by their winding, or each column for axis 0.

    They are looked at in the ``middle`` of their pixels.
    """
    crossings = defaultdict(list)
    for polygon in polygons:
        for start, end in zip(polygon, (*polygon[1:], polygon[0]), strict=True):
            low, high = start[axis] - middle, end[axis] - middle
            if low == high:
                continue
            turn = 1 if low < high else -1
            slope = (end[1 - axis] - start[1 - axis]) / (high - low)
            for row in range(ceil(max(min(low, high), -reach)), ceil(min(max(low, high), reach))):
                crossings[row].append((start[1 - axis] + (row - low) * slope, turn))
    rows = {}
    for row, places in crossings.items():
        places.sort()
        spans, start = [], None
        for (place, _), winding in zip(places, accumulate(turn for _, turn in places), strict=True):
            if start is None:
                start = place
            if not winding:
                spans.append((start, place))
                start = None
        rows[row] = spans
    return rows


def _has(solid, pixel, near):
    """Whether one of these spans of pixels, whose ends come first, has a pixel or one so near."""
    place = bisect_left(solid, (pixel + 1 - near,))
    return place < len(solid) and solid[place][1] <= pixel + near


def _joined(lost):
    """Lines through pixels of following rows, each with its place in a stroke."""
    left = dict(sorted(lost.items(), key=lambda item: item[0][1]))
    lines = []
    while left:
        pixel = next(iter(left))
        line = [left.pop(pixel)]
        while near := [
            (pixel[0] + aside, pixel[1] + 1) for aside in (0, -1, 1) if (pixel[0] + aside, pixel[1] + 1) in left
        ]:
            pixel = near[0]
            line.append(left.pop(pixel))
        lines.append(_straight(line))
    return lines


def _straight(line):
    """A line without the points that it passes anyway."""
    kept, first, low, high = [line[0]], 0, -inf, inf
    for last in range(2, len(line)):
        # A tall letter has thousands of points, so the slopes that pass all of them so far decide where they can.
        low, high = _slopes(line[first], line[last - 1], low, high)
        slope = (line[last][0] - line[first][0]) / (line[last][1] - line[first][1])
        if low + CLOSE < slope < high - CLOSE:
            continue
        if not (low - CLOSE < slope < high + CLOSE) or not all(
            _passed(line[first], line[last], point) for point in line[first + 1 : last]
        ):
            first, low, high = last - 1, -inf, inf
            kept.append(line[first])
    return kept + line[-1:] if len(line) > 1 else kept


def _slopes(start, point, low, high):
    """The slopes between these two that a line may have from ``start`` to pass a point as well."""
    down, pixel = point[1] - start[1], floor(point[0] + 0.5)
    near, far = max(point[0] - NEAR, pixel - 0.5), min(point[0] + NEAR, pixel + 0.5)
    return max(low, (near - start[0]) / down), min(high, (far - start[0]) / down)


def _passed(start, end, point):
    share = (point[1] - start[1]) / (end[1] - start[1])
    place = start[0] + (end[0] - start[0]) * share
    return abs(place - point[0]) <= NEAR and floor(place + 0.5) == floor(point[0] + 0.5)
