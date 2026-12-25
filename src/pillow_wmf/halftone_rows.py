"""HALFTONE pictures by whole rows, with the pixels of ``HalftoneReduction.pixel`` and ``HalftoneExpansion.pixel``.

Those give every pixel as a function of its place alone, the history of the
native scan reader included, so the pixels of a part do not depend on what
else is calculated. A part needs its own cells and those next to them.

Weights belong to a whole column or row of the result. Many numbers are
therefore multiplied at once, each in 32 bits of one large integer: for a
reduction first the columns of a band of source rows, then the rows of the result.
"""

import weakref
from functools import lru_cache, partial

from PIL import Image

from .budget import charge_bitmap_work
from .limits import FILTERED_PIXEL_WORK, SAMPLED_PIXEL_WORK

LANE = 4  # Bytes of each number. The sums have at most 26 bits.
SCALE_BITS = 13  # Of the weights, which add up to 8192.
BAND = 128  # Source rows filtered together.
MIN_ROWS = 16  # For less, one pixel after the other is faster.
# What lies above the result's byte: below zero, as it is, or too large. The bias makes up the 1.
KEPT = bytes((0, 255)) + bytes(254)
FULL = bytes((0, 0)) + b"\xff" * 254


def _lanes(numbers: bytes) -> int:
    """One large integer with each byte in its own lane."""
    spread = bytearray(LANE * len(numbers))
    spread[::LANE] = numbers
    return int.from_bytes(spread, "little")


def _every(value: int, count: int) -> int:
    """``value`` in each of ``count`` lanes."""
    return int.from_bytes(value.to_bytes(LANE, "little") * count, "little")


def _saturated(total: int, shift: int, count: int) -> bytes:
    """Each of ``count`` lanes without its last ``shift`` bits, as a byte. They may be below zero or too large."""
    result = (total + _every(256 << shift, count) << 16 - shift).to_bytes(LANE * count, "little")
    above = result[3::LANE]
    kept = int.from_bytes(result[2::LANE], "little") & int.from_bytes(above.translate(KEPT), "little")
    return (kept | int.from_bytes(above.translate(FULL), "little")).to_bytes(count, "little")


def cell_total(cells, sample):
    """The weighted sum of what ``sample`` gives for the scans of some ``cells``."""
    scans, weights, before, after = cells
    total = sum(weight * sample(scan) for scan, weight in zip(scans, weights, strict=True))
    if before:
        total += before * sample(scans.start - 1)
    if after:
        total += after * sample(scans.stop)
    return total


class ReducedRows:
    """Rows of RGB bytes for ``columns`` of a reduction, each of ``rows`` at a time.

    ``view`` reduces a bitmap that holds its pixels on at least one axis. Neighbouring
    rows share their work when they are asked for in order, up or down.
    """

    def __init__(self, view, columns: range, rows: range):
        self.view, self.columns = view, columns
        self.left, self.right = max(columns.start, view.left), min(columns.stop, view.right)
        self.empty = not view.valid or self.left >= self.right
        near = int(view.shrink_x)
        self.first, self.stop = max(view.left, self.left - near), min(view.right, self.right + near)
        if view.shrink_y:
            low = view.row_cells(max(view.top, min(view.bottom - 1, rows.start - 1)))[0].start - 1
            high = view.row_cells(max(view.top, min(view.bottom - 1, rows.stop)))[0].stop
        else:
            low, high = rows.start, rows.stop - 1
        self.low, self.high = self._source_row(low), self._source_row(high) + 1
        # Through a weak proxy, so that reference counting frees the caches with the rows.
        self._band = lru_cache(maxsize=2)(partial(type(self)._filtered_band, weakref.proxy(self)))
        self._area = lru_cache(maxsize=4)(partial(type(self)._reduced_area, weakref.proxy(self)))

    def _source_row(self, scan: int) -> int:
        view = self.view
        return max(0, min(view.bitmap.height - 1, view.y + scan))

    def row(self, y: int) -> bytes:
        view = self.view
        if self.empty or not view.top <= y < view.bottom:
            return bytes(3 * len(self.columns))
        count, pixel = 3 * (self.right - self.left), 3 * LANE
        area = self._area(y)
        start, size = pixel * (self.left - self.first), LANE * count
        total = (12 if view.both else 6) * int.from_bytes(area[start : start + size], "little")
        others = 0
        if view.shrink_x:  # The pixels at the left and the right, where the outermost is its own neighbour.
            padded = area[:pixel] + area + area[-pixel:]
            at = pixel if self.first < self.left else 0
            others = int.from_bytes(padded[at : at + size], "little")
            at = 2 * pixel + start
            others += int.from_bytes(padded[at : at + size], "little")
        if view.shrink_y:
            for other in (max(view.top, y - 1), min(view.bottom - 1, y + 1)):
                others += int.from_bytes(self._area(other)[start : start + size], "little")
        result = _saturated(total - others, 16 if view.both else 15, count)
        return bytes(3 * (self.left - self.columns.start)) + result + bytes(3 * (self.columns.stop - self.right))

    def _reduced_area(self, y: int) -> bytes:
        """The weighted sums of row ``y``, in lanes."""
        if not self.view.shrink_y:
            return self._source(y)
        cells = self.view.row_cells(y)
        count = 3 * (self.stop - self.first)
        charge_bitmap_work(count * (len(cells[0]) + 2))

        def sample(scan):
            row = self.view.reader.row(scan)
            return 0 if row is None else int.from_bytes(self._source(row), "little")

        return cell_total(cells, sample).to_bytes(LANE * count, "little")

    def _source(self, scan: int) -> bytes:
        """A source row in lanes, with its columns reduced if they are to be."""
        view, row = self.view, self._source_row(scan)
        count = self.stop - self.first
        lanes = bytearray(3 * LANE * count)
        if not view.shrink_x:
            charge_bitmap_work(count)
            lanes[::LANE] = view.plain.run(row, view.x + self.first, view.x + self.stop)
            return bytes(lanes)
        number, place = divmod(row - self.low, BAND)
        height, band = self._band(number)
        size = 1 if view.both else LANE
        for channel in range(3):
            for part in range(size):
                at = size * (channel * height + place) + part
                lanes[LANE * channel + part :: 3 * LANE] = band[at :: 3 * size * height]
        return bytes(lanes)

    def _filtered_band(self, number: int) -> tuple[int, bytes]:
        """Some source rows with their columns reduced, as their number and all of each column in turn.

        A column has its reds, its greens and its blues, rounded to bytes when
        the rows are reduced next, and otherwise all bits of them.
        """
        view = self.view
        top = self.low + number * BAND
        height = min(BAND, self.high - top)
        count = 3 * height
        half = _every(1 << SCALE_BITS - 1, count)

        @lru_cache(maxsize=2)  # Cells share the source column at their boundary.
        def column(x):
            charge_bitmap_work(SAMPLED_PIXEL_WORK + height * FILTERED_PIXEL_WORK)
            place = max(0, min(view.bitmap.width - 1, view.x + x))
            return _lanes(b"".join(view.plain.column(place, top, top + height)))

        parts = []
        for x in range(self.first, self.stop):
            charge_bitmap_work(SAMPLED_PIXEL_WORK + height * FILTERED_PIXEL_WORK)
            # The native accumulator leaves out what lies beyond the last column.
            total = cell_total((*view.column_cells(x)[:3], 0), column)
            if view.both:
                parts.append((total + half >> SCALE_BITS).to_bytes(LANE * count, "little")[::LANE])
            else:
                parts.append(total.to_bytes(LANE * count, "little"))
        return height, b"".join(parts)


def reduced_rows(view, columns: range, rows: range):
    """``ReducedRows.row`` of a view, or None where only ``view.pixel`` can, or had better, calculate it."""
    if view.plain is None or not (view.shrink_x or view.shrink_y) or not (columns and rows):
        return None
    result = ReducedRows(view, columns, rows)
    return result.row if result.high - result.low >= MIN_ROWS else None


def _turned(pixels: bytes, width: int, height: int) -> bytes:
    """The columns of some RGB rows as rows."""
    return Image.frombytes("RGB", (width, height), pixels).transpose(Image.Transpose.TRANSPOSE).tobytes()


def _mixed(samples, line, count: int) -> bytes:
    """The weighted mean, rounded, of what ``line`` gives in lanes for some ``samples``, as ``count`` bytes."""
    total = sum(weight * line(scan) for scan, weight in samples)
    return (total + _every(1 << SCALE_BITS - 1, count) << 16 - SCALE_BITS).to_bytes(LANE * count, "little")[2::LANE]


class ExpandedRows:
    """Rows of RGB bytes for ``columns`` of an expansion, each of ``rows`` at a time.

    ``view`` expands a bitmap that holds its pixels, or a reduction of one on the other axis. The
    fast expansion weighs the rows of the sharpened source first, and the general one its columns.
    """

    def __init__(self, view, columns: range, rows: range):
        self.view, self.columns = view, columns
        self.left, self.right = max(columns.start, view.left), min(columns.stop, view.right)
        top, bottom = max(rows.start, view.top), min(rows.stop, view.bottom)
        self.empty = not view.valid or self.left >= self.right or top >= bottom
        if self.empty:
            return
        self.first, self.stop, low, high = self.left, self.right, top, bottom
        if view.x_axis:
            self.across = [view.column_samples(x) for x in range(self.left, self.right)]
            self.first, self.stop = self._extent(self.across)
        if view.y_axis:
            low, high = self._extent(view.row_samples(y) for y in range(top, bottom))
        # What is weighed across together: rows of the result, or of the source.
        self.low, self.high = (top, bottom) if view.fast else (low, high)
        self.begin, self.end = max(view.source_left, self.first - 1), min(view.source_right, self.stop + 1)
        source, wanted = view.bitmap, range(self.begin, self.end)
        if source.shrink_x or source.shrink_y:
            self._read = ReducedRows(source, wanted, range(self._source_row(low - 1), self._source_row(high) + 1)).row
        else:
            self._read = lambda y: source.plain.run(source.y + y, source.x + wanted.start, source.x + wanted.stop)
        # Through a weak proxy, so that reference counting frees the caches with the rows.
        proxy = weakref.proxy(self)
        self._neighbourhood = lru_cache(maxsize=4)(partial(type(self)._source_neighbourhood, proxy))
        self._sharp = lru_cache(maxsize=8)(lambda y: _lanes(proxy._sharpened(y)))
        self._band = lru_cache(maxsize=2)(partial(type(self)._filtered_band, proxy))
        self._line = lru_cache(maxsize=8)(lambda y: _lanes(proxy._filtered(y)))

    @staticmethod
    def _extent(samples) -> tuple[int, int]:
        """The first source scan that any of these need, and the one after the last."""
        scans = {scan for each in samples for scan, _ in each}
        return min(scans, default=0), max(scans, default=0) + 1

    def _source_row(self, y: int) -> int:
        return max(self.view.source_top, min(self.view.source_bottom - 1, y))

    def row(self, y: int) -> bytes:
        view = self.view
        if self.empty or not view.top <= y < view.bottom:
            return bytes(3 * len(self.columns))
        if view.fast or not view.y_axis:
            result = self._filtered(y)
        else:
            result = _mixed(view.row_samples(y), self._line, 3 * (self.right - self.left))
        return bytes(3 * (self.left - self.columns.start)) + result + bytes(3 * (self.columns.stop - self.right))

    def _filtered(self, y: int) -> bytes:
        """A row whose columns are those of the result."""
        number, place = divmod(y - self.low, BAND)
        size = 3 * (self.right - self.left)
        return self._band(number)[place * size : (place + 1) * size]

    def _filtered_band(self, number: int) -> bytes:
        view, width = self.view, self.stop - self.first
        top = self.low + number * BAND
        band = range(top, min(top + BAND, self.high))
        if view.fast:
            pixels = b"".join(_mixed(view.row_samples(y), self._sharp, 3 * width) for y in band)
        else:
            pixels = b"".join(map(self._sharpened, band))
        if not view.x_axis:
            return pixels
        size = 3 * len(band)
        turned = _turned(pixels, width, len(band))

        @lru_cache(maxsize=8)  # Neighbours share most of their samples.
        def column(x):
            at = (x - self.first) * size
            return _lanes(turned[at : at + size])

        return _turned(b"".join(_mixed(each, column, size) for each in self.across), len(band), len(self.across))

    def _source_neighbourhood(self, y: int) -> tuple[int, int]:
        """The pixels of a source row in lanes, and the sums of those next to them."""
        row = self._read(y)
        # An outermost pixel is its own neighbour.
        row = row[:3] * (self.begin - self.first + 1) + row + row[-3:] * (self.stop + 1 - self.end)
        return _lanes(row[3:-3]), _lanes(row[:-6]) + _lanes(row[6:]) if self.view.x_axis else 0

    def _sharpened(self, y: int) -> bytes:
        """A source row after the Laplacian, which rows outside the source repeat an edge for."""
        view = self.view
        center, others = self._neighbourhood(self._source_row(y))
        if view.y_axis:
            others += self._neighbourhood(self._source_row(y - 1))[0] + self._neighbourhood(self._source_row(y + 1))[0]
        both = view.x_axis and view.y_axis
        total = (12 if both else 6) * center - others
        return _saturated(total, 3 if both else 2, 3 * (self.stop - self.first))


def expanded_rows(view, columns: range, rows: range):
    """``ExpandedRows.row`` of a view, or None where its source has to be read pixel by pixel."""
    if view.bitmap.plain is None or not (columns and rows):
        return None
    return ExpandedRows(view, columns, rows).row
