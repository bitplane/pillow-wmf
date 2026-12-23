"""The mask of a MaskBlt on a turned page, which Windows turns into a bitmap of its own to draw through."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .budget import charge_painting
from .constants import BLACKONWHITE, WHITEONBLACK

# What one mask bit costs to place, in painted pixels.
BIT_WORK = 8


@dataclass(frozen=True)
class TurnedMask:
    """A rectangle of mask bits on a 28.4 parallelogram.

    ``corners`` are where the rectangle's upper-left, upper-right and
    lower-left corners go, and ``bit`` reads it from its upper-left one.
    ``whole`` says that it is all of the mask. A pixel takes the bit that its
    point falls in, but in the stretch modes BLACKONWHITE and WHITEONBLACK it is
    0 or 1 if any bit that touches it is. A bit then touches one pixel more
    than it covers in each row, and at least one row.
    """

    bit: Callable[[int, int], bool]
    corners: tuple
    width: int
    height: int
    whole: bool
    mode: int

    @property
    def box(self) -> tuple[int, int, int, int]:
        """The pixels that the turned mask is a bitmap of."""
        (x0, y0), (x1, y1), (x2, y2) = self.corners
        xs, ys = (x0, x1, x2, x1 + x2 - x0), (y0, y1, y2, y1 + y2 - y0)
        return tuple(-(-value // 16) for value in (min(xs), min(ys), max(xs), max(ys)))

    def rows(self, window, shift=(0, 0)) -> list[bytearray]:
        """Whether the mask is 1 for each pixel of a window inside the box, row by row.

        It is read ``shift`` pixels further right and down, and starts again
        where it runs out.
        """
        left, top, right, bottom = window
        combined = self.mode in (BLACKONWHITE, WHITEONBLACK)
        touching = self.mode == WHITEONBLACK
        covered = [bytearray(right - left) for _ in range(top, bottom)]
        touched = [bytearray(right - left) for _ in range(top, bottom)]
        for v in range(self.height):
            charge_painting(BIT_WORK * self.width)
            for u in range(self.width):
                bit = self.bit(u, v)
                quad = self._quad(u, v)
                if combined or bit:
                    self._paint(covered, quad, window, shift)
                if combined and bit == touching:
                    self._paint(touched, quad, window, shift, wide=True)
        if not combined:
            return covered
        if self.whole:
            covered = [bytearray(b"\1" * (right - left)) for _ in range(top, bottom)]
        return [
            bytearray(inside & (hit == touching) for inside, hit in zip(*pair, strict=True))
            for pair in zip(covered, touched, strict=True)
        ]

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
        left, top, right, bottom = window
        box_left, box_top, box_right, box_bottom = self.box
        across, down = box_right - box_left, box_bottom - box_top
        first, upper, lower, last = quad

        def edge(start, end, row):
            (y0, x0), (y1, x1) = start, end
            if y0 == y1:
                return -(-x0 // unit)
            return -(-(x0 * (y1 - y0) + (row * unit - y0) * (x1 - x0)) // ((y1 - y0) * unit))

        start, turn, other, stop = (-(-y // unit) for y, _ in quad)
        thin = wide and start == stop
        for again_y in (0, down):
            offset_y = shift[1] % down - again_y
            for y in range(
                max(top, max(start, box_top) - offset_y), min(bottom, min(stop + thin, box_bottom) - offset_y)
            ):
                row = y + offset_y
                ends = (
                    edge(first, upper, row) if row < turn else edge(upper, last, row),
                    edge(first, lower, row) if row < other or thin else edge(lower, last, row),
                )
                near, far = max(min(ends), box_left), min(max(ends) + wide, box_right)
                for again_x in (0, across):
                    offset_x = shift[0] % across - again_x
                    begin, end = max(near - offset_x, left) - left, min(far - offset_x, right) - left
                    if begin < end:
                        rows[y - top][begin:end] = b"\1" * (end - begin)
