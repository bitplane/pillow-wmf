"""Native source scan fixup, before HALFTONE resampling.

FixupColorScan detects alternating 2x2 cells. Extended checker runs collapse to
their rounded mean; otherwise the brighter diagonal is blended with its four
surrounding samples. Decisions use original scans, writes accumulate in scan
order. Border lookahead reflects the adjacent row/pixel, not the edge itself.
"""

from functools import lru_cache, partial
from struct import iter_unpack

from .bitmap import RGBBitmap
from .budget import charge_bitmap_work
from .limits import SAMPLED_PIXEL_WORK
from .sources import Source

FIXED_ROWS = 16


def fixup_bitmap(bitmap, left=0, top=0, right=None, bottom=None):
    """The picture with a part of it fixed: all at once, or as it is read if it is too large to be RGB."""
    right = bitmap.width if right is None else right
    bottom = bitmap.height if bottom is None else bottom
    if right - left < 2 or bottom - top < 2:
        return bitmap
    fixed = FixedBitmap(bitmap, left, top, right, bottom)
    if not isinstance(bitmap, RGBBitmap):
        return fixed
    pixels, stride, width = bytearray(bitmap.pixels), 3 * bitmap.width, 3 * (right - left)
    for y in range(top, bottom):
        start = y * stride + 3 * left
        pixels[start : start + width] = fixed.part(y)
    return RGBBitmap(bitmap.width, bitmap.height, bytes(pixels))


class FixedBitmap(Source):
    """A picture that holds its pixels, with those of a rectangle fixed as its rows are read."""

    direct = True

    def __init__(self, bitmap, left, top, right, bottom):
        self.bitmap = bitmap
        self.width, self.height = bitmap.width, bitmap.height
        self.left, self.top, self.right, self.bottom = left, top, right, bottom
        cells = lru_cache(maxsize=2)(partial(_changes, bitmap, left, top, right, bottom))
        self.part = lru_cache(maxsize=FIXED_ROWS)(partial(_fixed_row, bitmap, cells, left, top, right, bottom))
        self._block = lru_cache(maxsize=2)(partial(_fixed_rows, self.part))

    def pixel(self, x, y):
        if self.left <= x < self.right and self.top <= y < self.bottom:
            at = 3 * (x - self.left)
            return tuple(self.part(y)[at : at + 3])
        return self.bitmap.pixel(x, y)

    def run(self, y, left, stop):
        first, last = max(left, self.left), min(stop, self.right)
        if first >= last or not self.top <= y < self.bottom:
            return self.bitmap.run(y, left, stop)
        part = self.part(y)[3 * (first - self.left) : 3 * (last - self.left)]
        if (first, last) == (left, stop):
            return part
        return self.bitmap.run(y, left, first) + part + self.bitmap.run(y, last, stop)

    def rows(self, top, stop):
        return b"".join(self.run(y, 0, self.width) for y in range(top, stop))

    def column(self, x, top, stop):
        first, last = max(top, self.top), min(stop, self.bottom)
        if first >= last or not self.left <= x < self.right:
            return self.bitmap.column(x, top, stop)
        # Filters read every column of the same rows.
        block, at, stride = self._block(first, last), 3 * (x - self.left), 3 * (self.right - self.left)
        above, below = self.bitmap.column(x, top, first), self.bitmap.column(x, last, stop)
        return [above[c] + block[at + c :: stride] + below[c] for c in range(3)]


def _fixed_rows(part, top, stop) -> bytes:
    return b"".join(map(part, range(top, stop)))


def _fixed_row(bitmap, changes, left, top, right, bottom, y) -> bytes:
    """A row of the rectangle, first with what the cells of it and the row above change, then those with the row below."""
    row = bitmap.run(y, left, right)
    changed = [*(changes(y)[1] if y > top else ()), *(changes(y + 1)[0] if y + 1 < bottom else ())]
    if not changed:
        return row
    row = bytearray(row)
    for x, weight, color in changed:
        for at, value in enumerate(color, 3 * x):
            row[at] = (weight * row[at] + value + 8) >> 4
    return bytes(row)


def _changes(bitmap, left, top, right, bottom, y) -> tuple[list, list]:
    """What the cells of rows ``y - 1`` and ``y`` change in each of both.

    That is the column, how many sixteenths of the pixel stay, and what is added to them.
    """
    changed = [], []
    rows = [bitmap.run(row, left, right) for row in (y - 1, y)]
    if rows[0] == rows[1] or rows[0][3:] == rows[0][:-3]:
        return changed  # Neither a repeated row nor a row of one colour alternates.
    charge_bitmap_work((right - left) * SAMPLED_PIXEL_WORK)
    # Reflect lookahead across the boundary sample, not across its edge.
    rows.insert(0, bitmap.run(y - 2, left, right) if y - 2 >= top else rows[1])
    rows.append(bitmap.run(y + 1, left, right) if y + 1 < bottom else rows[1])
    pixels = [list(iter_unpack("3B", row)) for row in rows]
    above, upper, lower, below = ([row[1], *row, row[-2]] for row in pixels)
    for x in range(right - left - 1):
        at = x + 1
        a, b = upper[at], upper[at + 1]
        if a == b or a != lower[at + 1] or b != lower[at]:
            continue
        if (upper[x] == b and lower[x] == a and upper[at + 2] == a and lower[at + 2] == b) or (
            above[at] == b and above[at + 1] == a and below[at] == a and below[at + 1] == b
        ):
            average = tuple((u + v + 1 >> 1) * 16 for u, v in zip(a, b, strict=True))
            for row in changed:
                row += (x, 0, average), (x + 1, 0, average)
        elif 4 * a[0] + 8 * a[1] + a[2] >= 4 * b[0] + 8 * b[1] + b[2]:
            changed[0].append((x, 12, _sum(below[at], upper[at + 2], b, b)))
            changed[1].append((x + 1, 12, _sum(above[at + 1], lower[x], b, b)))
        else:
            changed[0].append((x + 1, 12, _sum(below[at + 1], upper[x], a, a)))
            changed[1].append((x, 12, _sum(above[at], lower[at + 2], a, a)))
    return changed


def _sum(*colors):
    return tuple(map(sum, zip(*colors, strict=True)))
