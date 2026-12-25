"""Figures that go farther out than the 16 bits of a WMF's numbers, cut to what those reach."""

from fractions import Fraction
from functools import partial
from itertools import pairwise
from math import floor
from operator import ge, le

LEAST, MOST = -0x8000, 0x7FFF
MANY = 0x7FFF  # The most points that a figure has.
COARSE = 8  # How many units a pixel has at least before what goes too far is drawn in another way.
_HALF = Fraction(1, 2)


def reached(*points):
    """Whether a WMF has numbers for these points."""
    return all(LEAST <= value <= MOST for point in points for value in point)


def low_word(value):
    """What Windows keeps of a number, the low 16 bits with their sign."""
    return (value + 0x8000 & 0xFFFF) - 0x8000


def end_within_reach(end, middle):
    """The end of an arc, moved towards the middle until it has 16 bits: only its direction from there counts."""
    if reached(end) or not reached(middle):
        return end
    moves = [(start, value - start) for start, value in zip(middle, end, strict=True)]
    share = min((((MOST if move > 0 else LEAST) - start) / move for start, move in moves if move), default=1)
    return tuple(round(start + move * share) for start, move in moves)


def cut_area(points):
    """What a WMF reaches of an area. Its outline then runs along the farthest numbers where it left them."""
    return tuple((floor(x + _HALF), floor(y + _HALF)) for x, y in area_within(points, (LEAST, LEAST), (MOST, MOST)))


def area_within(points, low, high):
    """What a box has of an area, whose outline then runs along the edges of the box where it left that."""
    for axis in (0, 1):
        for edge, inside in ((low[axis], partial(le, low[axis])), (high[axis], partial(ge, high[axis]))):
            left = []
            for start, end in pairwise((*points[-1:], *points)):
                if inside(start[axis]) != inside(end[axis]):
                    share = Fraction(edge - start[axis]) / (end[axis] - start[axis])
                    other = start[1 - axis] + share * (end[1 - axis] - start[1 - axis])
                    left.append((other, edge) if axis else (edge, other))
                if inside(end[axis]):
                    left.append(end)
            points = left
    return points


def in_parts(points):
    """A closed figure as areas that have no more points than a WMF has numbers for."""
    points = [point for point, before in zip(points, (None, *points), strict=False) if point != before]
    if len(points) <= MANY:
        return [tuple(points)]
    low, high = (tuple(map(edge, zip(*points, strict=True))) for edge in (min, max))
    axis = int(high[1] - low[1] > high[0] - low[0])
    middle = (low[axis] + high[axis]) // 2
    if middle == low[axis]:
        return []  # It is no wider than the smallest unit.
    first, second = list(high), list(low)
    first[axis] = second[axis] = middle
    halves = area_within(points, low, first), area_within(points, second, high)
    return [part for half in halves for part in in_parts([(floor(x + _HALF), floor(y + _HALF)) for x, y in half])]


def cut_line(points, period=0):
    """The pieces of a line that a WMF reaches.

    With dashes that repeat after ``period`` units, each piece starts where a dash does, for the pattern to go on as it
    would on the whole line.
    """
    pieces, piece, passed = [], [], 0
    for start, end in pairwise(points):
        length = max(abs(end[0] - start[0]), abs(end[1] - start[1]))  # As GDI measures dashes.
        first, last = _share(start, end)
        if not piece and period and first <= last:
            first = max(first, _next_dash(passed + first * length, period, passed, length))
        if first <= last:
            piece = piece or [_between(start, end, first)]
            piece.append(_between(start, end, last))
        if piece and (last < 1 or first > last):
            pieces.append(tuple(piece))
            piece = []
        passed += length
    return [*pieces, tuple(piece)] if piece else pieces


def _next_dash(place, period, passed, length):
    return (-(-place // period) * period - passed) / length if length else 0


def _share(start, end):
    """Which part of a line has numbers that a WMF reaches, as shares of its length. The first is larger for none."""
    first, last = 0, 1
    for near, far in zip(start, end, strict=True):
        if near == far:
            if not LEAST <= near <= MOST:
                return 1, 0
            continue
        shares = sorted((edge - near) / (far - near) for edge in (LEAST, MOST))
        first, last = max(first, shares[0]), min(last, shares[1])
    return first, last


def _between(start, end, share):
    if share in (0, 1):
        return end if share else start
    return tuple(
        max(LEAST, min(round(near + (far - near) * share), MOST)) for near, far in zip(start, end, strict=True)
    )
