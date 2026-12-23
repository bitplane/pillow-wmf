"""Bits that Windows turns onto a parallelogram by themselves: a mask of a MaskBlt, or a two-colour picture."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .budget import charge_painting
from .constants import BLACKONWHITE, WHITEONBLACK
from .geometry import coverage_spans

# What one bit costs to place, in painted pixels.
BIT_WORK = 8


def parallelogram(corners) -> tuple:
    """All four corners in order, from the upper-left, upper-right and lower-left ones."""
    (x0, y0), (x1, y1), (x2, y2) = corners
    return (x0, y0), (x1, y1), (x1 + x2 - x0, y1 + y2 - y0), (x2, y2)


@dataclass(frozen=True)
class TurnedBits:
    """A rectangle of bits on a 28.4 parallelogram.

    ``corners`` are where the rectangle's upper-left, upper-right and
    lower-left corners go, and ``bit`` reads it from its upper-left one, with None
    outside the bitmap.
    ``whole`` says that it is all of the bitmap. A pixel takes the bit that its
    point falls in, but in the stretch modes BLACKONWHITE and WHITEONBLACK it is
    0 or 1 if any bit that touches it is. A bit then touches one pixel more
    than it covers in each row, and at least one row.
    """

    bit: Callable[[int, int], int | None]
    corners: tuple
    width: int
    height: int
    whole: bool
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
        self._fill(inside, window, shift)
        # Combined, the bits that win are marked; otherwise those that are 1.
        winning = self.mode != BLACKONWHITE
        for v in range(self.height):
            charge_painting(BIT_WORK * self.width)
            for u in range(self.width):
                bit = self.bit(u, v)
                if bit is None:
                    continue
                quad = self._quad(u, v)
                self._paint(covered, quad, window, shift)
                if bit == winning:
                    self._paint(chosen, quad, window, shift, wide=combined)
        if combined and self.whole:
            covered = inside
        return [
            bytearray(
                (hit == winning) if within and known else missing for within, known, hit in zip(*row, strict=True)
            )
            for row in zip(inside, covered, chosen, strict=True)
        ]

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

    def _quad(self, u, v):
        """A bit's corners from the top one to the bottom one, with ``width * height`` times 16 units to the pixel."""
        (x0, y0), (x1, y1), (x2, y2) = self.corners
        width, height = self.width, self.height

        def corner(u, v):
            return tuple(
                width * height * origin + (across - origin) * u * height + (down - origin) * v * width
                for origin, across, down in ((y0, y1, y2), (x0, x1, x2))
            )

        corners = [corner(u, v), corner(u + 1, v), corner(u + 1, v + 1), corner(u, v + 1)]
        first = corners.index(min(corners))
        upper, lower = sorted((corners[first - 1], corners[(first + 1) % 4]))
        return corners[first], upper, lower, corners[(first + 2) % 4]

    def _paint(self, rows, quad, window, shift, *, wide=False):
        unit = 16 * self.width * self.height
        left, top = window[:2]
        first, upper, lower, last = quad

        def edge(start, end, row):
            (y0, x0), (y1, x1) = start, end
            if y0 == y1:
                return -(-x0 // unit)
            return -(-(x0 * (y1 - y0) + (row * unit - y0) * (x1 - x0)) // ((y1 - y0) * unit))

        start, turn, other, stop = (-(-y // unit) for y, _ in quad)
        thin = wide and start == stop
        for begin, end, down in self._copies(start, stop + thin, 1, window, shift):
            for row in range(begin, end):
                ends = (
                    edge(first, upper, row) if row < turn else edge(upper, last, row),
                    edge(first, lower, row) if row < other or thin else edge(lower, last, row),
                )
                for near, far, across in self._copies(min(ends), max(ends) + wide, 0, window, shift):
                    rows[row - down - top][near - across - left : far - across - left] = b"\1" * (far - near)
