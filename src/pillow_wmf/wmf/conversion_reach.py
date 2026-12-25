"""Figures that go farther out than the 16 bits of a WMF's numbers, cut to what those reach."""

from itertools import pairwise

LEAST, MOST = -0x8000, 0x7FFF


def reached(*points):
    """Whether a WMF has numbers for these points."""
    return all(LEAST <= value <= MOST for point in points for value in point)


def end_within_reach(end, middle):
    """The end of an arc, moved towards the middle until it has 16 bits: only its direction from there counts."""
    if reached(end) or not reached(middle):
        return end
    moves = [(start, value - start) for start, value in zip(middle, end, strict=True)]
    share = min((((MOST if move > 0 else LEAST) - start) / move for start, move in moves if move), default=1)
    return tuple(round(start + move * share) for start, move in moves)


def cut_area(points):
    """What a WMF reaches of an area. Its outline then runs along the farthest numbers where it left them."""
    for axis in (0, 1):
        for edge, inside in ((LEAST, lambda value: value >= LEAST), (MOST, lambda value: value <= MOST)):
            left = []
            for start, end in pairwise((*points[-1:], *points)):
                if inside(start[axis]) != inside(end[axis]):
                    left.append(_crossing(start, end, axis, edge))
                if inside(end[axis]):
                    left.append(end)
            points = left
    return tuple(points)


def _crossing(start, end, axis, edge):
    first, last = start[1 - axis], end[1 - axis]
    length = end[axis] - start[axis]
    other = first + (2 * (last - first) * (edge - start[axis]) + length) // (2 * length)
    return (other, edge) if axis else (edge, other)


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
