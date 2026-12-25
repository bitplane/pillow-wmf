"""The dashes of pens that a WMF has none for, as lines of their own."""

from bisect import bisect_right
from fractions import Fraction
from itertools import accumulate, pairwise

from ..mapping import round_half_away
from ..stroke import cosmetic_span


def dashes(vertices, pattern, position, bounds):
    """The dashes along a line of one pixel in 28.4, from ``position`` pixels along its pattern, and where that is after.

    Each starts and ends on the pixels where GDI starts and ends it. Only those within the bounds count.
    """
    lines, line = [], []
    ends = tuple(accumulate(pattern))
    for start, end in pairwise(vertices):
        span = cosmetic_span(start, end)
        if not span:
            continue
        major = int(abs(end[1] - start[1]) > abs(end[0] - start[0]))
        slope = Fraction(end[1 - major] - start[1 - major], end[major] - start[major])

        def point(step, start=start, end=end, span=span, major=major, slope=slope):
            if step in (0, len(span)):
                return end if step else start
            along = 16 * (span.start + span.step * step)
            across = round_half_away(start[1 - major] + (along - start[major]) * slope)
            return (across, along) if major else (along, across)

        near, far = sorted((edge - span.start) * span.step for edge in (bounds[major] - 1, bounds[major + 2] + 1))
        step, last = max(0, near), min(len(span), far)
        if step:
            line = []  # What went before is out of sight.
        while step < last:
            phase = (position + step) % ends[-1]
            index = bisect_right(ends, phase)
            until = min(last, step + ends[index] - phase)
            if index % 2:
                line = []
            else:
                if not line:
                    line = [point(step)]
                    lines.append(line)
                line.append(point(until))
            step = until
        position += len(span)
        if last < len(span):
            line = []
    return lines, position
