"""GDI+'s reduction of large images by whole-pixel averages, before any other filter.

Bilinear and bicubic drawing without prefilter look at few source pixels. If
the source rectangle has at least 420 pixels on either side, GDI+ therefore
averages the image first, down to about the size it is drawn at.
"""

from fractions import Fraction
from functools import lru_cache
from math import floor, inf, nextafter, sumprod

from ..geometry import charge_bitmap_work
from ..limits import FILTERED_PIXEL_WORK
from .image_geometry import rounded
from .pixels import ROW_CACHE, PixelSource
from .single import f32

ONE = 0x10000


def _down(value: Fraction) -> float:
    """An exact number as a double. Those are rounded towards minus infinity too."""
    nearest = float(value)
    return nextafter(nearest, -inf) if Fraction(nearest) > value else nearest


class _Axis:
    """The source pixels under each reduced pixel, in 1/65536 of a source pixel."""

    def __init__(self, size: int, reduced: int, offset: int = 0):
        self.equal = size == reduced
        self._step = size * ONE // reduced
        self._scale = reduced * ONE // size
        self._offset = offset
        self.shares = lru_cache(maxsize=None if size <= 0x10000 else ROW_CACHE)(self._shares)

    def _shares(self, index: int) -> tuple[int, list[int]]:
        """The first source pixel and the shares of it and its successors."""
        begin = self._offset + index * self._step
        end = begin + self._step
        first, last = begin // ONE, -(-end // ONE) - 1
        if first == last:
            return first, [end - begin]
        return first, [(first + 1) * ONE - begin, *[ONE] * (last - first - 1), end - last * ONE]

    def average(self, total: int) -> int:
        return ((total & 0xFFFFFFFF) * self._scale >> 16) + 0x8000 >> 16 & 255


class ReducedRows:
    """Rows ``top`` to ``bottom`` of a source reduced to ``width`` by ``height`` pixels.

    GDI+ starts averaging at ``top`` and not at the first row, so the pixels
    of a row can depend on where the rows begin.
    """

    def __init__(self, source: PixelSource, width: int, height: int, top: int, bottom: int):
        self.width, self.height, self.dpi = width, bottom - top, source.dpi
        self._source, self._columns = source, _Axis(source.width, width)
        start = _down(Fraction(_down(Fraction(source.height, height))) * top)
        self._top = floor(f32(start))
        fraction = f32(start - self._top)
        self._lines = _Axis(source.height, height, rounded(f32(fraction * ONE)) if fraction > 0 else 0)
        self._narrowed = lru_cache(maxsize=2)(self._narrow)
        self.row = lru_cache(maxsize=ROW_CACHE)(self._reduced_row)

    def _narrow(self, line: int) -> bytes:
        row, columns = self._source.row(min(self._top + line, self._source.height - 1)), self._columns
        if columns.equal:
            return row
        charge_bitmap_work(self._source.width * FILTERED_PIXEL_WORK)
        planes = [row[channel::4] for channel in range(4)]
        result = bytearray()
        for x in range(self.width):
            first, shares = columns.shares(x)
            for plane in planes:
                result.append(columns.average(sumprod(shares, plane[first : first + len(shares)])))
        return bytes(result)

    def _reduced_row(self, y: int) -> bytes:
        lines = self._lines
        if lines.equal:
            return self._narrowed(y)
        first, shares = lines.shares(y)
        charge_bitmap_work(self.width * len(shares) * FILTERED_PIXEL_WORK)
        totals = [0] * (4 * self.width)
        for at, share in enumerate(shares, first):
            totals = [total + share * value for total, value in zip(totals, self._narrowed(at), strict=True)]
        return bytes(map(lines.average, totals))
