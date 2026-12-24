"""Bits that Windows turns onto a parallelogram by themselves: a mask of a MaskBlt, or a two-colour picture."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
from itertools import pairwise, repeat
from operator import floordiv

from .bitmap import DIBLayout
from .budget import charge_painting
from .constants import BLACKONWHITE, WHITEONBLACK
from .geometry import coverage_spans

# What one bit costs to place, in painted pixels, or a row of pixels that a line of bits crosses.
BIT_WORK = 8


def parallelogram(corners) -> tuple:
    """All four corners in order, from the upper-left, upper-right and lower-left ones."""
    (x0, y0), (x1, y1), (x2, y2) = corners
    return (x0, y0), (x1, y1), (x1 + x2 - x0, y1 + y2 - y0), (x2, y2)


def _quotients(start: int, step: int, count: int, unit: int):
    """``start // unit``, ``(start + step) // unit`` and so on."""
    return map(floordiv, range(start, start + step * count, step) if step else repeat(start, count), repeat(unit))


@dataclass(frozen=True)
class Strips:
    """The bits of a parallelogram as strips, along the sides on which a bit goes down more.

    ``first`` is the top corner, the left one of two, ``flat`` goes from there
    across the ``count`` strips, and ``steep`` along the ``length`` bits of
    each. All are ``(y, x)`` in 28.4 units, and neither side goes up.
    """

    first: tuple[int, int]
    flat: tuple[int, int]
    steep: tuple[int, int]
    count: int
    length: int
    # Whether a strip is a column of the source, and whether strips and bits count from its far end.
    columns: bool
    reversed: tuple[bool, bool]

    @classmethod
    def of(cls, corners, width: int, height: int) -> Strips:
        (x0, y0), *others = corners
        first, sides = (y0, x0), []
        for (x, y), count, other in zip(others, (width, height), (height, width), strict=True):
            side = y - y0, x - x0
            back = side < (0, 0)
            if back:
                first = first[0] + side[0], first[1] + side[1]
                side = -side[0], -side[1]
            # Compared by what a single bit goes along each.
            sides.append(((side[0] * other, side[1] * other), side, count, back))
        columns = sides[0][0] <= sides[1][0]
        (_, flat, count, back), (_, steep, length, up) = sides if columns else sides[::-1]
        return cls(first, flat, steep, count, length, columns, (back, up))

    @property
    def area(self) -> int:
        """Of the parallelogram, below 0 if the strips count from the right."""
        return self.flat[1] * self.steep[0] - self.flat[0] * self.steep[1]

    def near(self, window) -> range:
        """The strips that may show in a window."""
        left, top, right, bottom = window
        y0, x0 = self.first
        down, across = self.steep
        places = [
            self.count * ((16 * x - x0) * down - (16 * y - y0) * across) // self.area
            for x in (left - 1, right)
            for y in (top - 1, bottom)
        ]
        return range(max(0, min(places) - 1), min(self.count, max(places) + 2))

    def rows(self, strip: int, top: int, bottom: int) -> range:
        """The rows from ``top`` to ``bottom`` that a strip touches, and the one below it."""
        start = self.first[0] * self.count + strip * self.flat[0]
        end = start + self.flat[0] + self.steep[0] * self.count
        unit = 16 * self.count
        return range(max(top, -(-start // unit)), min(bottom, -(-end // unit) + 1))

    def side(self, strip: int, rows: range):
        """Where the near side of a strip crosses rows: the bits there, and the pixels at it or just right of it."""
        (y0, x0), (flat_y, flat_x), (down, across) = self.first, self.flat, self.steep
        count, times = self.count, len(rows)
        along, step = (16 * rows.start - y0) * count - strip * flat_y, 16 * count
        unit = step * down
        place = (x0 * count + strip * flat_x) * down + along * across + unit - 1
        return (
            _quotients(along * self.length, step * self.length, times, count * down),
            _quotients(place, step * across, times, unit),
        )

    def border(self, bit: int, row: int) -> int:
        """The pixel at the near side of this bit of all strips in a row, or just right of it."""
        (y0, x0), (down, across), (steep_y, steep_x) = self.first, self.flat, self.steep
        along = (16 * row - y0) * self.length - bit * steep_y
        return -(-((x0 * self.length + bit * steep_x) * down + along * across) // (16 * self.length * down))


@dataclass(frozen=True)
class TurnedBits:
    """A rectangle of a two-colour DIB, ``(left, top, width, height)``, on a 28.4 parallelogram.

    ``corners`` are where the rectangle's upper-left, upper-right and
    lower-left corners go. A pixel takes the bit that its
    point falls in, but in the stretch modes BLACKONWHITE and WHITEONBLACK it is
    0 or 1 if any bit that touches it is. A bit then touches one pixel more
    than it covers in each row, and at least one row.
    """

    bitmap: DIBLayout
    rectangle: tuple[int, int, int, int]
    corners: tuple
    mode: int

    @property
    def box(self) -> tuple[int, int, int, int]:
        """The pixels that the turned bits are a bitmap of."""
        xs, ys = zip(*parallelogram(self.corners), strict=True)
        return tuple(-(-value // 16) for value in (min(xs), min(ys), max(xs), max(ys)))

    def rows(self, window, shift=(0, 0), *, missing=0) -> list[bytearray]:
        """The bit of each pixel of a window inside the box, row by row, or ``missing`` where there is none.

        They are read ``shift`` pixels further right and down, and start again
        where they run out.
        """
        left, top, right, bottom = window
        combined = self.mode in (BLACKONWHITE, WHITEONBLACK)
        inside, covered, chosen = ([bytearray(right - left) for _ in range(top, bottom)] for _ in range(3))
        # Combined, the bits that win are marked; otherwise those that are 1.
        winning = self.mode != BLACKONWHITE
        strips = Strips.of(self.corners, *self.rectangle[2:])
        charge_painting(BIT_WORK * strips.count * min(strips.length, bottom - top))
        box_left, box_top, box_right, box_bottom = self.box
        # Between two pixels there is nothing to show.
        if strips.area and box_left < box_right and box_top < box_bottom:
            self._fill(inside, window, shift)
            self._cover(covered, window, shift)
            for begin, stop, down in self._copies(box_top, box_bottom, 1, window, shift):
                for near, far, across in self._copies(box_left, box_right, 0, window, shift):
                    part = self._chosen(strips, (near, begin, far, stop), winning=winning, combined=combined)
                    for row, marks in zip(chosen[begin - down - top :], part, strict=False):
                        row[near - across - left : far - across - left] = marks
        # A picture of the bitmap's size counts as all of it, wherever it starts.
        if combined and self.rectangle[2:] == (self.bitmap.width, self.bitmap.height):
            covered = inside
        return [
            bytearray(
                (hit == winning) if within and known else missing for within, known, hit in zip(*row, strict=True)
            )
            for row in zip(inside, covered, chosen, strict=True)
        ]

    @cached_property
    def _known(self) -> tuple[tuple[int, int], tuple[int, int]]:
        """The columns and the rows of the rectangle that are in the bitmap: the first ones, and those after them."""
        left, top, width, height = self.rectangle
        return (max(0, -left), min(width, self.bitmap.width - left)), (
            max(0, -top),
            min(height, self.bitmap.height - top),
        )

    def _strip(self, strips: Strips, strip: int, table: bytes) -> bytes:
        """The bits of a strip, looked up in a table for 0 and 255, and 0 for those outside the bitmap."""
        left, top, *_ = self.rectangle
        columns, rows = self._known
        (first, last), (start, stop) = (columns, rows) if strips.columns else (rows, columns)
        if strips.reversed[0]:
            strip = strips.count - 1 - strip
        if not first <= strip < last or start >= stop:
            return bytes(strips.length)
        if strips.columns:
            bits = self.bitmap.bit_column(left + strip)[top + start : top + stop]
        else:
            bits = self.bitmap.bit_row(top + strip)[left + start : left + stop]
        bits = bytes(start) + bits.translate(table) + bytes(strips.length - stop)
        return bits[::-1] if strips.reversed[1] else bits

    def _chosen(self, strips: Strips, part, *, winning: bool, combined: bool) -> list[bytearray]:
        """Mark the pixels of a part of the box that have a winning bit.

        A row crosses one bit of a strip, or two if it comes in through one and
        leaves through the one before. Combined, the bits that lie between it
        and the row above count too, for all pixels that the row has of the strip.
        """
        left, top, right, bottom = part
        marks = [bytearray(right - left) for _ in range(top, bottom)]
        table = bytes(255 * winning == value for value in range(256))
        # A row above the strip is before its first bit.
        ahead = 16 * strips.length // strips.steep[0] + 3

        def mark(row, start, end):
            start, end = max(left, start), min(right, end + combined)
            if start < end:
                marks[row - top][start - left : end - left] = b"\1" * (end - start)

        for strip in strips.near(part):
            rows = strips.rows(strip, top, bottom)
            bits = bytes(ahead) + self._strip(strips, strip, table) if rows else b""
            if 1 not in bits:
                continue
            above = range(rows.start - 1, rows.stop)
            # The near side of a strip is never at an earlier bit than the far one, which is the next strip's near side.
            crossed = zip(*strips.side(strip, above), *strips.side(strip + 1, above), strict=True)
            for row, ((passed, *_), (last, start, first, end)) in zip(rows, pairwise(crossed), strict=True):
                if start == end and not combined:
                    continue
                between = min(passed + 1, first) if combined else first
                if bits.find(1, ahead + between, ahead + last + 1) < 0:
                    continue
                if start == end or first == last:
                    mark(row, min(start, end), max(start, end))
                    continue
                middle = strips.border(last, row)
                for bit, stop, near, far in (
                    (between, first, start, end),
                    (first, last, middle, end),
                    (last, last + 1, start, middle),
                ):
                    if bits.find(1, ahead + bit, ahead + stop) >= 0:
                        mark(row, min(near, far), max(near, far))
        return marks

    def _copies(self, start, end, axis, window, shift):
        """Where the positions from ``start`` to ``end`` of the box show in the window: what to take from each."""
        low, high = self.box[axis], self.box[axis + 2]
        size = high - low
        for again in (0, size):
            offset = shift[axis] % size - again
            begin, stop = max(start, low, window[axis] + offset), min(end, high, window[axis + 2] + offset)
            if begin < stop:
                yield begin, stop, offset

    def _fill(self, rows, window, shift):
        """Mark the pixels of the parallelogram."""
        left, top = window[:2]
        box_left, box_top, box_right, box_bottom = self.box
        for begin, stop, down in self._copies(box_top, box_bottom, 1, window, shift):
            for row, start, end in coverage_spans((parallelogram(self.corners),), box_left, begin, box_right, stop):
                for near, far, across in self._copies(start, end, 0, window, shift):
                    rows[row - down - top][near - across - left : far - across - left] = b"\1" * (far - near)

    def _cover(self, rows, window, shift):
        """Mark the pixels whose points fall in bits that are in the bitmap."""
        (x0, y0), (x1, y1), (x2, y2) = self.corners
        *_, width, height = self.rectangle
        columns, lines = self._known
        if columns[0] >= columns[1] or lines[0] >= lines[1]:
            return
        left, top = window[:2]
        unit = 16 * width * height

        def corner(u, v):
            return tuple(
                width * height * origin + (across - origin) * u * height + (down - origin) * v * width
                for origin, across, down in ((y0, y1, y2), (x0, x1, x2))
            )

        def edge(start, end, row):
            (y0, x0), (y1, x1) = start, end
            return -(-(x0 * (y1 - y0) + (row * unit - y0) * (x1 - x0)) // ((y1 - y0) * unit))

        corners = first, upper, lower, last = sorted(corner(u, v) for u in columns for v in lines)
        start, turn, other, stop = (-(-y // unit) for y, _ in corners)
        for begin, end, down in self._copies(start, stop, 1, window, shift):
            for row in range(begin, end):
                ends = (
                    edge(first, upper, row) if row < turn else edge(upper, last, row),
                    edge(first, lower, row) if row < other else edge(lower, last, row),
                )
                for near, far, across in self._copies(min(ends), max(ends), 0, window, shift):
                    rows[row - down - top][near - across - left : far - across - left] = b"\1" * (far - near)
