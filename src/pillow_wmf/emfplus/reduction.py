"""GDI+'s reduction of large images by whole-pixel averages, before any other filter.

Bilinear and bicubic drawing without prefilter look at few source pixels. If
the source rectangle has at least 420 pixels on either side, GDI+ therefore
averages the image first, down to about the size it is drawn at.
"""

from collections.abc import Iterator
from fractions import Fraction
from itertools import accumulate
from math import floor
from struct import pack

from ..budget import charge_bitmap_work
from ..limits import FILTERED_PIXEL_WORK
from .pixels import ROW_CACHE, PixelSource, instance_cache
from .single import double_below, f32, rounded

ONE = 0x10000


class _Axis:
    """The source pixels under each reduced pixel, in 1/65536 of a source pixel."""

    def __init__(self, size: int, reduced: int, offset: int = 0):
        self.equal = size == reduced
        self.step = size * ONE // reduced
        self._scale = reduced * ONE // size
        self._offset = offset
        self.shares = instance_cache(self, _Axis._shares, None if size <= 0x10000 else ROW_CACHE)

    def _shares(self, index: int) -> tuple[int, list[int]]:
        """The first source pixel and the shares of it and its successors."""
        begin = self._offset + index * self.step
        end = begin + self.step
        first, last = begin // ONE, -(-end // ONE) - 1
        if first == last:
            return first, [end - begin]
        return first, [(first + 1) * ONE - begin, *[ONE] * (last - first - 1), end - last * ONE]

    def edges(self, count: int) -> Iterator[tuple[int, int]]:
        """The borders of ``count`` reduced pixels: the source pixel each lies in, and the part of that before it."""
        return (divmod(self._offset + index * self.step, ONE) for index in range(count + 1))

    def averages(self, totals: int, count: int) -> bytes:
        """The averages for ``count`` sums of bytes by share, all in one number with 64 bits for each.

        GDI+ keeps 32 bits of a sum.
        """
        ones = int.from_bytes(b"\1\0\0\0\0\0\0\0" * count, "little")
        totals = (totals & ones * 0xFFFFFFFF) * self._scale >> 16 & ones * 0xFFFFFFFFFFFF
        totals = totals + ones * 0x8000 >> 16
        return totals.to_bytes(8 * count + 8, "little")[: 8 * count : 8]


class ReducedRows:
    """Rows ``top`` to ``bottom`` of a source reduced to ``width`` by ``height`` pixels.

    GDI+ starts averaging at ``top`` and not at the first row, so the pixels
    of a row can depend on where the rows begin.
    """

    def __init__(self, source: PixelSource, width: int, height: int, top: int, bottom: int):
        self.width, self.height, self.dpi = width, bottom - top, source.dpi
        self._source, self._columns = source, _Axis(source.width, width)
        start = double_below(Fraction(double_below(Fraction(source.height, height))) * top)
        self._top = floor(f32(start))
        fraction = f32(start - self._top)
        self._lines = _Axis(source.height, height, rounded(f32(fraction * ONE)) if fraction > 0 else 0)
        # A very wide row works them out again each time.
        self._edges = tuple(self._columns.edges(width)) if width <= 0x10000 and not self._columns.equal else None
        self._narrowed = instance_cache(self, ReducedRows._narrow, 2)
        self.row = instance_cache(self, ReducedRows._reduced_row, ROW_CACHE)

    def _narrow(self, line: int) -> bytes:
        row, columns = self._source.row(min(self._top + line, self._source.height - 1)), self._columns
        if columns.equal:
            return row
        charge_bitmap_work(self._source.width * FILTERED_PIXEL_WORK)
        result = bytearray(4 * self.width)
        for channel in range(4):
            result[channel::4] = self._narrow_plane(row[channel::4])
        return bytes(result)

    def _narrow_plane(self, plane: bytes) -> bytes:
        count, columns = self.width, self._columns
        if plane.count(plane[0]) == len(plane):  # As the alpha of an opaque image.
            return columns.averages(plane[0] * columns.step, 1) * count
        before = list(accumulate(plane, initial=0))
        plane += b"\0"  # An edge can lie at the end of the row.
        # The sum up to each edge. Each pixel has the difference of its two, and they never fall, so all
        # are subtracted at once as one number. The bytes are packed in the order that ``averages`` reads.
        edges = self._edges or columns.edges(count)
        sums = pack(f"<{count + 1}Q", *[(before[at] << 16) + part * plane[at] for at, part in edges])
        totals = int.from_bytes(sums[8:], "little") - int.from_bytes(sums[:-8], "little")
        return columns.averages(totals, count)

    def _reduced_row(self, y: int) -> bytes:
        lines = self._lines
        if lines.equal:
            return self._narrowed(y)
        first, shares = lines.shares(y)
        charge_bitmap_work(self.width * len(shares) * FILTERED_PIXEL_WORK)
        # All sums of the row in one number, 64 bits for each.
        total, lanes = 0, bytearray(32 * self.width)
        for at, share in enumerate(shares, first):
            lanes[::8] = self._narrowed(at)
            total += share * int.from_bytes(lanes, "little")
        return lines.averages(total, 4 * self.width)
