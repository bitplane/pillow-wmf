"""How GDI+ samples an image, or the bitmap of a texture brush, along a row of device pixels.

A sampler returns the premultiplied pixels ``left`` to ``right`` of a row. GDI+
calculates the ends of each run on their own and steps between them, so one
long run and two short ones need not have equal pixels. Split a row only where
GDI+ does: at the edges of the clip's rectangles.

All arithmetic is that of the plain code of GDI+. The variants for processors
with vector instructions round differently, but GDI+ started as version 1 never
selects them, and version 2 has given the same pixels.
"""

from array import array
from collections import OrderedDict
from functools import lru_cache
from math import sumprod
from operator import itemgetter
from typing import Protocol

from PIL import Image

from ..budget import charge_bitmap_work
from ..limits import FILTERED_PIXEL_WORK
from ..numeric import int32
from .constants import WrapMode
from .image_geometry import Extent
from .pixels import ROW_CACHE, TRANSPARENT_PIXEL, PixelSource, instance_cache
from .row_sums import PixelWeights, blended, shifted, weighted, within_alpha
from .single import Matrix, add, divide, f32, floor_int, rounded, sub

ONE = 0x10000  # Positions are 16.16 fixed point.
HALF = 0x8000
# The work of sampling a pixel, by filter. A prefiltered one costs this much and
# more for each pixel under the filter, once along rows and once along columns.
NEAREST_WORK, LEVEL_WORK, BILINEAR_WORK, BICUBIC_WORK = 45, 50, 190, 420
ROW_FILTER_WORK, COLUMN_FILTER_WORK = 100, 40
# Rows of as many pixels as this are filtered as a whole: some work for each row, and for each pixel
# very little, times the pixels under the filter. A bilinear one has several steps for its few.
LONG_ROW = 80
LONG_ROW_WORK, LONG_LEVEL_WORK = 3500, 7
LONG_COPY, COPY_WORK = 16, 4  # The same for pixels that are only copied, which takes no more for each row.
START_WORK = 1500  # Of a run, before its pixels.
KEPT_BYTES = 1 << 26
LONGER_ROWS = 8  # How much longer than a run a row may be, to be read as a whole for it.
MAX_STRETCHED_WIDTH = 0x8000  # The fixed point ends here, and GDI+ leaves its rows transparent.


class Sampler(Protocol):
    def span(self, y: int, left: int, right: int) -> bytes: ...

    def part(self, y: int, left: int, right: int, begin: int, end: int) -> bytes:
        """The pixels ``begin`` to ``end`` of the run from ``left`` to ``right``."""


def wrapped(position: int, size: int, mirrored: bool) -> int:
    """The index within a tile of ``size`` that repeats, and is mirrored in every other repetition."""
    tile, index = divmod(position, size)
    return size - 1 - index if mirrored and tile & 1 else index


def _extended(row: bytes, begin: int, end: int, border: bytes | None, mirrored: bool = False) -> bytes:
    """The columns ``begin`` to ``end`` of a row, which its ``border`` surrounds, or repetitions of it without one."""
    size = len(row) // 4
    if begin >= 0 and end <= size:
        return row[4 * begin : 4 * end]
    if border is not None:
        before, after = min(max(-begin, 0), end - begin), min(max(end - size, 0), end - begin)
        return border * before + row[4 * max(begin, 0) : 4 * max(end, 0)] + border * after
    if mirrored:
        row += memoryview(row).cast("I")[::-1].tobytes()
        size *= 2
    start = begin % size
    return (row * -(-(start + end - begin) // size))[4 * start : 4 * (start + end - begin)]


class Tiles:
    """What lies at each coordinate beyond an image: repetitions, or with CLAMP the border's colour."""

    def __init__(self, source: PixelSource, wrap: int, border: bytes):
        self.source, self.border = source, border
        self.width, self.height = source.width, source.height
        self.repeats = 0 <= wrap <= WrapMode.TILE_FLIP_XY
        self.flip_x = wrap in (WrapMode.TILE_FLIP_X, WrapMode.TILE_FLIP_XY)
        self.flip_y = wrap in (WrapMode.TILE_FLIP_Y, WrapMode.TILE_FLIP_XY)

    def column(self, x: int) -> int | None:
        if self.repeats:
            return wrapped(x, self.width, self.flip_x)
        return x if 0 <= x < self.width else None

    def line(self, y: int) -> int | None:
        if self.repeats:
            return wrapped(y, self.height, self.flip_y)
        return y if 0 <= y < self.height else None

    def row(self, y: int) -> bytes | None:
        line = self.line(y)
        return None if line is None else self.source.row(line)

    def columns(self, row: bytes, begin: int, end: int) -> bytes:
        return _extended(row, begin, end, None if self.repeats else self.border, self.flip_x)

    def pixel(self, row: bytes | None, column: int | None) -> bytes:
        return self.border if row is None or column is None else row[4 * column : 4 * column + 4]


class CopySampler:
    """An image that a whole number of pixels moves, without any filter."""

    def __init__(self, source: PixelSource, matrix: Matrix, tiled: bool, border: bytes):
        self._source, self._tiled, self._border = source, tiled, border
        self._dx, self._dy = -rounded(matrix.dx), -rounded(matrix.dy)

    def span(self, y: int, left: int, right: int) -> bytes:
        source, count = self._source, right - left
        x, y = left + self._dx, y + self._dy
        if self._tiled:
            return _extended(source.row(y % source.height), x, x + count, None)
        if not 0 <= y < source.height or x >= source.width or x + count <= 0:
            return self._border * count
        return _extended(source.row(y), x, x + count, self._border)

    def part(self, y: int, left: int, right: int, begin: int, end: int) -> bytes:
        return self.span(y, begin, end)


class _SteppedSampler:
    """Both ends of a run are taken back to the image, and GDI+ steps between them."""

    def __init__(self, tiles: Tiles, inverse: Matrix):
        self._tiles, self._inverse = tiles, inverse

    def span(self, y: int, left: int, right: int) -> bytes:
        return self.part(y, left, right, left, right)


def _stepped(at: int, step: int, begin: int, end: int) -> list[int]:
    return [int32(at + index * step) for index in range(begin, end)]


def _positions(axes: list[tuple[int, int]], begin: int, end: int):
    return zip(*(_stepped(*axis, begin, end) for axis in axes), strict=True)


class _Columns:
    """The pixels of a row at some positions."""

    def __init__(self, positions: list[int]):
        columns = [at >> 16 for at in positions]
        self._begin, self._end = min(columns), max(columns) + 1
        self._chosen = itemgetter(*(column - self._begin for column in columns))
        self.scattered = self._end - self._begin > LONGER_ROWS * len(columns)

    def of(self, row: bytes, tiles: Tiles) -> bytes:
        pixels = memoryview(tiles.columns(row, self._begin, self._end)).cast("I")
        return array("I", self._chosen(pixels)).tobytes()


@lru_cache(maxsize=4)
def _columns(at: int, step: int, begin: int, end: int) -> _Columns:
    return _Columns(_stepped(at, step, begin, end))


class _FixedPointSampler(_SteppedSampler):
    bias = 0

    def positions(self, y: int, left: int, right: int, begin: int, end: int):
        """Image coordinates of the pixels ``begin`` to ``end`` of a run, as (x, y) in 16.16."""
        return _positions(self.steps(y, left, right), begin - left, end - left)

    def steps(self, y: int, left: int, right: int) -> list[tuple[int, int]]:
        """Where a run starts along each axis, and its step from pixel to pixel."""
        start, stop = self._inverse.transform(((float(left), float(y)), (float(right), float(y))))
        return [
            (rounded(f32(first * ONE)) + self.bias, rounded(divide(f32(sub(last, first) * ONE), right - left)))
            for first, last in zip(start, stop, strict=True)
        ]


class NearestSampler(_FixedPointSampler):
    bias = HALF

    def part(self, y: int, left: int, right: int, begin: int, end: int) -> bytes:
        tiles, count, axes = self._tiles, end - begin, self.steps(y, left, right)
        if count >= LONG_COPY and tiles.width <= LONGER_ROWS * count:
            across, (at, step) = axes
            ends = at + (begin - left) * step, at + (end - left - 1) * step
            if ends[0] >> 16 == ends[1] >> 16 == int32(ends[0]) >> 16:
                row = tiles.row(ends[0] >> 16)
                columns = _columns(*across, begin - left, end - left)
                if row is None or isinstance(row, bytes) and not columns.scattered:
                    charge_bitmap_work(START_WORK + count * COPY_WORK)
                    return tiles.border * count if row is None else columns.of(row, tiles)
        charge_bitmap_work(START_WORK + count * NEAREST_WORK)
        pixels = []
        rows = lru_cache(maxsize=1)(tiles.row)
        for column, line in _positions(axes, begin - left, end - left):
            pixels.append(tiles.pixel(rows(line >> 16), tiles.column(column >> 16)))
        return b"".join(pixels)


def cubic(x: float, a: float) -> float:
    """The cubic convolution kernel with the free parameter ``a``."""
    x = abs(x)
    if x <= 1:
        return (a + 2) * x**3 - (a + 3) * x**2 + 1
    return a * (x**3 - 5 * x**2 + 8 * x - 4) if x < 2 else 0.0


_CUBIC = tuple(round(ONE * cubic(index / 64, -0.5)) for index in range(129))
CUBIC_WEIGHTS = tuple(
    (_CUBIC[64 + index], _CUBIC[index], _CUBIC[64 - index], _CUBIC[128 - index]) for index in range(64)
)


def _cubic_blend(weights: tuple[int, ...], pixels: list[bytes]) -> bytes:
    """Four pixels by weight. Results are truncated, and no colour may exceed the alpha."""
    blue, green, red, alpha = (sumprod(weights, channel) >> 16 for channel in zip(*pixels, strict=True))
    alpha = min(max(alpha, 0), 255)
    return bytes((*(min(max(color, 0), alpha) for color in (blue, green, red)), alpha))


def _cubic_blend_inside(down: tuple[int, ...], across: tuple[int, ...], lines: list[bytes]) -> bytes:
    """``_cubic_blend`` for the four columns and then across them, of four lines with four pixels each."""
    w0, w1, w2, w3 = down
    columns = [w0 * a + w1 * b + w2 * c + w3 * d >> 16 for a, b, c, d in zip(*lines, strict=True)]
    limit = min(columns[3::4])
    if min(columns) < 0 or max(columns) > min(limit, 255):
        for at in range(0, 16, 4):
            alpha = min(max(columns[at + 3], 0), 255)
            columns[at : at + 4] = *(min(max(color, 0), alpha) for color in columns[at : at + 3]), alpha
    w0, w1, w2, w3 = across
    blue, green, red, alpha = (
        w0 * columns[at] + w1 * columns[at + 4] + w2 * columns[at + 8] + w3 * columns[at + 12] >> 16 for at in range(4)
    )
    alpha = min(max(alpha, 0), 255)
    return bytes((*(min(max(color, 0), alpha) for color in (blue, green, red)), alpha))


class _Quads:
    """The four neighbours along a row of the pixels at some positions, and their weights."""

    def __init__(self, positions: list[int]):
        columns = [(at >> 16) - 1 for at in positions]
        self.begin, self.end = min(columns), max(columns) + 4
        self._first = itemgetter(*(column - self.begin for column in columns))
        self._weights = PixelWeights(list(zip(*(CUBIC_WEIGHTS[at >> 10 & 63] for at in positions), strict=True)))
        self.scattered = self.end - self.begin > LONGER_ROWS * len(columns)

    def blend(self, row: bytes) -> bytes:
        """``row`` has the columns from ``begin`` to ``end``."""
        pixels = memoryview(row).cast("I")
        picked = b"".join(array("I", self._first(pixels[index:])).tobytes() for index in range(4))
        return _truncated(self._weights.total(picked))


@lru_cache(maxsize=4)
def _quads(at: int, step: int, begin: int, end: int) -> _Quads:
    return _Quads(_stepped(at, step, begin, end))


def _truncated(total: Image.Image) -> bytes:
    """``_cubic_blend`` for a whole row."""
    return within_alpha(shifted(total, 16, 0))


class BicubicSampler(_FixedPointSampler):
    """A Catmull-Rom kernel over 4x4 pixels, in steps of 1/64 pixel; columns first."""

    def part(self, y: int, left: int, right: int, begin: int, end: int) -> bytes:
        tiles, axes = self._tiles, self.steps(y, left, right)
        level = end - begin >= LONG_ROW and not axes[1][1] and tiles.width <= LONGER_ROWS * (end - begin)
        if level:
            row = self._level(axes[1][0], _quads(*axes[0], begin - left, end - left), end - begin)
            if row is not None:
                return row
        charge_bitmap_work(START_WORK + (end - begin) * BICUBIC_WORK)
        rows = lru_cache(maxsize=8)(tiles.row)
        pixels = []
        last = tiles.width - 3
        for at_x, at_y in _positions(axes, begin - left, end - left):
            column, line = at_x >> 16, at_y >> 16
            lines = [rows(line + index) for index in range(-1, 3)]
            weights = CUBIC_WEIGHTS[at_y >> 10 & 63]
            if 1 <= column <= last and None not in lines:
                inside = slice(4 * column - 4, 4 * column + 12)
                pixels.append(
                    _cubic_blend_inside(weights, CUBIC_WEIGHTS[at_x >> 10 & 63], [row[inside] for row in lines])
                )
                continue
            across = []
            for index in range(-1, 3):
                at = tiles.column(column + index)
                across.append(_cubic_blend(weights, [tiles.pixel(row, at) for row in lines]))
            pixels.append(_cubic_blend(CUBIC_WEIGHTS[at_x >> 10 & 63], across))
        return b"".join(pixels)

    def _level(self, at: int, quads: _Quads, pixels: int) -> bytes | None:
        """A run of many pixels that stays on one line of the image, by whole rows. Not all sources have them."""
        tiles, at = self._tiles, int32(at)
        rows = [tiles.row((at >> 16) + index) for index in range(-1, 3)]
        if quads.scattered or not all(row is None or isinstance(row, bytes) for row in rows):
            return None
        count = quads.end - quads.begin
        charge_bitmap_work(2 * (LONG_ROW_WORK + (count + pixels) * LONG_LEVEL_WORK))
        lines = [tiles.border * count if row is None else tiles.columns(row, quads.begin, quads.end) for row in rows]
        return quads.blend(_truncated(weighted(lines, CUBIC_WEIGHTS[at >> 10 & 63])))


@lru_cache(maxsize=64)
def _bilinear_positions(start: float, step: float, begin: int, end: int) -> list[tuple[int, int]]:
    """Whole position and fraction in 1/2048 of the pixels ``begin`` to ``end`` of a run along one axis.

    The position is stepped in single precision from the start of the run, so errors add up.
    """
    if not step and add(start, step) == start:
        whole = floor_int(start)
        return [(whole, rounded(f32(sub(start, f32(whole)) * 2048)))] * (end - begin)
    positions = []
    for index in range(end):
        if index >= begin:
            whole = floor_int(start)
            positions.append((whole, rounded(f32(sub(start, f32(whole)) * 2048))))
        start = add(start, step)
    return positions


class _Pairs:
    """Both neighbours along a row of the pixels at some positions, and their weights."""

    def __init__(self, positions: list[tuple[int, int]]):
        columns, weights = zip(*positions, strict=True)
        self._begin, self._end = min(columns), max(columns) + 1
        self._left = itemgetter(*(column - self._begin for column in columns))
        self._weights = PixelWeights([[2048 - weight for weight in weights], weights])
        self.scattered = self._end - self._begin > LONGER_ROWS * len(columns)

    def total(self, row: bytes, tiles: Tiles) -> Image.Image:
        """Their weighted sum, times 2048."""
        pixels = memoryview(tiles.columns(row, self._begin, self._end + 1)).cast("I")
        return self._weights.total(b"".join(array("I", self._left(some)).tobytes() for some in (pixels, pixels[1:])))


@lru_cache(maxsize=4)
def _pairs(start: float, step: float, begin: int, end: int) -> _Pairs:
    return _Pairs(_bilinear_positions(start, step, begin, end))


class BilinearSampler(_SteppedSampler):
    """Four neighbours, with weights of 1/2048. Not prefiltered, so enlargements only."""

    def __init__(self, tiles: Tiles, inverse: Matrix):
        super().__init__(tiles, inverse)
        # Two lines stay the neighbours of several rows of an enlargement.
        self._totals = instance_cache(self, BilinearSampler._line_total, 4)
        self._last: tuple | None = None

    def part(self, y: int, left: int, right: int, begin: int, end: int) -> bytes:
        tiles, count = self._tiles, right - left
        start, stop = self._inverse.transform(((float(left), float(y)), (float(right), float(y))))
        steps = [
            (first, divide(sub(last, first), count), begin - left, end - left)
            for first, last in zip(start, stop, strict=True)
        ]
        across, down = (_bilinear_positions(*axis) for axis in steps)
        rows = lru_cache(maxsize=4)(tiles.row)
        if tiles.width <= LONGER_ROWS * len(down) and down.count(down[0]) == len(down):
            line, weight = down[0]
            lines = rows(line), rows(line + 1)
            if all(row is None or isinstance(row, bytes) for row in lines):
                # Whole rows only pay where the next ones have the same columns.
                repeated, self._last = steps[0] == self._last, steps[0]
                if repeated and len(down) >= LONG_ROW and not _pairs(*steps[0]).scattered:
                    charge_bitmap_work(LONG_ROW_WORK + (end - begin) * LONG_LEVEL_WORK)
                    return self._long_level(steps[0], line, weight)
                charge_bitmap_work(START_WORK + (end - begin) * LEVEL_WORK)
                return self._level(across, *lines, weight)
        charge_bitmap_work(START_WORK + (end - begin) * BILINEAR_WORK)
        width, height, border = tiles.width, tiles.height, tiles.border
        pixels = bytearray()
        for (x, right_weight), (y, lower_weight) in zip(across, down, strict=True):
            if not tiles.repeats and (x + 1 < 0 or x >= width or y + 1 < 0 or y >= height):
                pixels += border
                continue
            upper, lower = rows(y), rows(y + 1)
            left_weight, upper_weight = 2048 - right_weight, 2048 - lower_weight
            a, b = left_weight * upper_weight, right_weight * upper_weight
            c, d = left_weight * lower_weight, right_weight * lower_weight
            if 0 <= x < width - 1:
                pair = slice(4 * x, 4 * x + 8)
                above = border * 2 if upper is None else upper[pair]
                below = border * 2 if lower is None else lower[pair]
            else:
                x0, x1 = tiles.column(x), tiles.column(x + 1)
                above = tiles.pixel(upper, x0) + tiles.pixel(upper, x1)
                below = tiles.pixel(lower, x0) + tiles.pixel(lower, x1)
            a0, a1, a2, a3, b0, b1, b2, b3 = above
            c0, c1, c2, c3, d0, d1, d2, d3 = below
            pixels.append(a0 * a + b0 * b + c0 * c + d0 * d + 0x200000 >> 22 & 255)
            pixels.append(a1 * a + b1 * b + c1 * c + d1 * d + 0x200000 >> 22 & 255)
            pixels.append(a2 * a + b2 * b + c2 * c + d2 * d + 0x200000 >> 22 & 255)
            pixels.append(a3 * a + b3 * b + c3 * c + d3 * d + 0x200000 >> 22 & 255)
        return bytes(pixels)

    def _long_level(self, across: tuple[float, float, int, int], line: int, lower_weight: int) -> bytes:
        """``_level`` for a run of many pixels, by whole rows."""
        lines = [self._totals(index, *across) for index in (line, line + 1)]
        return shifted(blended(lines, (2048 - lower_weight, lower_weight)), 22)

    def _line_total(self, line: int, *across) -> Image.Image:
        tiles, pairs = self._tiles, _pairs(*across)
        row = tiles.row(line)
        return pairs.total(tiles.border * tiles.width if row is None else row, tiles)

    def _level(
        self, across: list[tuple[int, int]], above: bytes | None, below: bytes | None, lower_weight: int
    ) -> bytes:
        """A run that stays on one line of the image. Both lines are blended first, which gives the same sums."""
        tiles = self._tiles
        edge = tiles.width  # The column of the border's colour.
        upper, lower = ((tiles.border * edge if row is None else row) + tiles.border for row in (above, below))
        upper_weight = 2048 - lower_weight
        places = []
        for x, right_weight in across:
            x0, x1 = tiles.column(x), tiles.column(x + 1)
            places.append((edge if x0 is None else x0, edge if x1 is None else x1, 2048 - right_weight, right_weight))
        result = bytearray(4 * len(places))
        for channel in range(4):
            blended = [
                first * upper_weight + second * lower_weight
                for first, second in zip(upper[channel::4], lower[channel::4], strict=True)
            ]
            result[channel::4] = bytes(
                blended[x0] * left_weight + blended[x1] * right_weight + 0x200000 >> 22 & 255
                for x0, x1, left_weight, right_weight in places
            )
        return bytes(result)


def _cumulated(weights) -> tuple[int, ...]:
    total, sums = 0.0, []
    for weight in weights:
        total += weight
        sums.append(round(total))
    return tuple(sums)


class Kernel:
    """The integral of a filter, from which GDI+ takes the weight of a whole source pixel by differences."""

    def __init__(self, radius: int, shift: int, integral: tuple[int, ...]):
        self.radius, self._shift, self._integral = radius, shift, integral
        self._last = len(integral) // 2

    def at(self, position: int) -> int:
        index = position >> self._shift
        return self._integral[min(max(index, -self._last), self._last) + self._last]


def _tent_integral(x: float) -> float:
    return (1 + x) ** 2 / 2 if x < 0 else 1 - (1 - x) ** 2 / 2


TENT = Kernel(1, 9, tuple(round(ONE * _tent_integral(index / 128)) for index in range(-128, 129)))
# A sharper cubic than that of BicubicSampler.
SHARP_CUBIC = Kernel(2, 8, _cumulated(512 * cubic(index / 128, -1.0) for index in range(-512, 513)))


class _Axis:
    """Source positions and filter weights of one axis of a stretch."""

    def __init__(self, start: float, step: int, source: float, destination: float, kernel: Kernel):
        """``start`` is the source position of the first device pixel."""
        self.step, self.start = step, rounded(f32(start * ONE))
        support = abs(rounded(f32(divide(kernel.radius * source, destination) * ONE)))
        self.support = max(support, kernel.radius * ONE)
        self.scale = rounded(f32(divide(ONE, f32(self.support)) * ONE))
        self.kernel = kernel

    @property
    def taps(self) -> int:
        """About how many source pixels lie under the filter."""
        return (2 * self.support >> 16) + 1

    @property
    def valid(self) -> bool:
        low, high = self.start - HALF, 1 << 31
        return (
            bool(self.step)
            and -high + 0x8000 <= self.start < high
            and -high <= low - self.support
            and low + self.support < high
        )

    def first(self, index: int) -> float:
        """Where the filter of device pixel ``index`` begins: at the pixel that this lies in."""
        return (self.start - HALF + index * self.step - self.support + 0xFFFF) / ONE

    def reaches(self, end: int) -> bool:
        """Whether the positions up to device pixel ``end`` fit the fixed point, and do not wrap."""
        return -(1 << 31) <= self.start - HALF + (end - 1) * self.step < 1 << 31

    def window(self, index: int, size: int | None = None) -> list[tuple[int, int]]:
        """Pairs of source position and weight for device pixel ``index`` from the first.

        With the ``size`` of an image, GDI+ evaluates the pixels before, in and
        after it as runs of their own, and their weights round differently.
        """
        center = int32(self.start - HALF + index * self.step)
        first, end = center - self.support + 0xFFFF >> 16, (center + self.support + 0xFFFF >> 16) + 1
        runs = [(first, end)]
        if size is not None:
            inside, outside = max(first, 0), min(end, size)
            runs = [(first, min(inside, end)), (inside, outside), (max(outside, first), end)]
        weights, previous = [], 0
        for begin, end in runs:
            position = (begin * ONE - center) * self.scale >> 16
            for at in range(begin, end):
                value = self.kernel.at(position)
                weights.append((at, value - previous))
                previous = value
                position += self.scale
        return weights


class _RowFilter:
    """The filter along a row for the device columns from ``begin`` to ``end``, all at once."""

    def __init__(self, axis: _Axis, begin: int, end: int, size: int):
        """``size`` is as for ``_Axis.window``."""
        self.begin, self.end, self._step = begin, end, axis.step / ONE
        windows = [axis.window(index, size) for index in range(begin, end)]
        self._firsts = [window[0][0] for window in windows]
        self._taps = max(map(len, windows))
        rows = ([weight for _, weight in window] + [0] * (self._taps - len(window)) for window in windows)
        self._weights = PixelWeights(list(zip(*rows, strict=True)))
        self._start = axis.first(begin)

    def total(self, row: bytes, tiles: Tiles, begin: int, end: int) -> Image.Image:
        """The filtered pixels ``begin`` to ``end``, still times 0x10000."""
        begin, count = begin - self.begin, end - begin
        edges = self._firsts[begin], self._firsts[begin + count - 1]
        origin = min(edges)
        source = tiles.columns(row, origin, max(edges) + self._taps)
        # The positions are whole numbers of 16.16, as are Pillow's, which it takes at the middle of each pixel.
        offset = self._start + begin * self._step - origin - self._step / 2 - 0.5
        picked = (
            Image.frombytes("RGBA", (len(source) // 4, 1), source)
            .transform((count, self._taps), Image.Transform.AFFINE, (self._step, 1, offset, 0, 0, 0))
            .tobytes()
        )
        return self._weights.total(picked, begin)


def _device_edges(position: float, length: float, size: float) -> tuple[int, int]:
    """Both ends of a destination in 1/16 pixel, in ascending order."""
    end = add(f32(size * divide(length, size)), position)
    low, high = sorted((rounded(position * 16), rounded(end * 16)))
    return low, high


class _BorderRows:
    """GDI+'s buffer of filtered lines, which shows where a coloured border surrounds a clamped image.

    The buffer has a slot for each line under the filter. A line beyond the
    image fills its slot with the border's colour, but only as many pixels as
    the run has, counted from the left edge of the whole drawing. If the clip
    hides that edge, the pixels after them keep what the slot held before.
    """

    def __init__(self, size: int, backwards: bool):
        self._slots: list[tuple[int, int | None]] = [(0, None)] * size  # Border pixels, and the line after them.
        self._backwards, self._start, self._edge = backwards, 0, None

    def lines(self, first: int, last: int, count: int, height: int) -> list[tuple[int, int | None]]:
        """For each line from ``first``, how many pixels have the border's colour and which line shows after them."""
        size, edge = len(self._slots), self._edge
        if edge is not None:
            overlaps = last >= edge if self._backwards else edge >= first
            start = self._start - edge + first - (not self._backwards) if overlaps else 0
            self._start = max(start if start >= 0 else start + size, 0)
        result = []
        for index in range(size):
            slot, line = (self._start + index) % size, first + index
            if not 0 <= line < height:
                border, shown = self._slots[slot]
                self._slots[slot] = max(border, count), shown
            elif edge is None or (line < edge if self._backwards else line > edge):
                self._slots[slot] = 0, line
            result.append(self._slots[slot])
        self._edge = first if self._backwards else first + size - 1
        return result


class StretchSampler:
    """A prefiltered stretch of upright rectangles: rows first, then columns."""

    def __init__(self, tiles: Tiles, source: Extent, destination: Extent, kernel: Kernel):
        self._tiles = tiles
        self._clamped_alpha = kernel is SHARP_CUBIC
        x0, x1 = _device_edges(destination.x, destination.width, source.width)
        y0, y1 = _device_edges(destination.y, destination.height, source.height)
        self.left, self.top = x0 + 15 >> 4, y0 >> 4
        self.width = (x1 + 15 >> 4) - (x0 >> 4) + 1
        step = rounded(f32(divide(source.width, destination.width) * ONE))
        if step < 0:
            away = sub(destination.right, x1 + 15 >> 4)
        else:
            away = sub(destination.x, x0 >> 4)
        start = add(f32(away * f32(step)) / ONE, source.x)
        self._across = _Axis(start, step, source.width, destination.width, kernel)
        # Down the image, the first pixel lies on the other side of the edge.
        step = rounded(f32(divide(source.height, destination.height) * ONE))
        if step < 0:
            start = sub(source.y, f32(sub(y1 + 15 >> 4, destination.bottom) * f32(step)) / ONE)
        else:
            start = add(f32(sub(y0 >> 4, destination.y) * f32(step)) / ONE, source.y)
        self._down = _Axis(start, step, source.height, destination.height, kernel)
        self._columns: dict[int, tuple] = {}
        self._rows: OrderedDict[int, tuple[bytearray, bytearray]] = OrderedDict()
        self._row_filter: _RowFilter | None = None
        size = 2 * (self._down.support + 0xFFFF >> 16) + 1
        self._kept = max(size, ROW_CACHE)
        bordered = not tiles.repeats and tiles.border != TRANSPARENT_PIXEL
        self._border_rows = _BorderRows(size, self._down.step < 0) if bordered else None

    @staticmethod
    def accepts(wrap: int, source: Extent, destination: Extent) -> bool:
        """Whether positions fit GDI+'s fixed point. Otherwise it samples as ``BilinearSampler`` does."""
        numbers = (*source, *destination)
        return 0 <= wrap <= WrapMode.CLAMP and all(-32768 <= number <= 32767 for number in numbers)

    @property
    def valid(self) -> bool:
        return self._across.valid and self._down.valid

    def _column(self, x: int):
        """The weights of one device column: a run within the image, then pixels beyond it."""
        column = self._columns.get(x)
        if column is None:
            tiles = self._tiles
            run, begin, beyond, border = [], 0, [], 0
            for at, weight in self._across.window(x - self.left, tiles.width):
                if 0 <= at < tiles.width:
                    if not run:
                        begin = at
                    run.append(weight)
                elif tiles.repeats:
                    beyond.append((tiles.column(at), weight))
                else:
                    border += weight
            self._columns[x] = column = begin, begin + len(run), run, beyond, border
        return column

    def _charge_pixels(self, count: int) -> None:
        charge_bitmap_work(count * (ROW_FILTER_WORK + self._across.taps * FILTERED_PIXEL_WORK))

    def _filtered_row(self, row: bytes, begin: int, end: int, missing: int) -> bytes:
        """``_filtered`` for all device columns from ``begin`` to ``end`` of the drawing, some of them ``missing``."""
        whole = self._row_filter
        if whole is not None and whole.begin <= begin and end <= whole.end:
            charge_bitmap_work(LONG_ROW_WORK + (end - begin) * self._across.taps)
        else:
            # The weights take about as long as a row pixel by pixel.
            self._charge_pixels(missing)
            low, high = begin, end
            if whole is not None:
                # Rows that grow longer line by line do not all need a longer filter.
                low, high = min(begin, whole.begin), max(end, whole.end)
                spare = (high - low) // 4
                low, high = max(low - spare, 0), min(high + spare, self.width)
            whole = self._row_filter = _RowFilter(self._across, low, high, self._tiles.width)
        return self._rounded(whole.total(row, self._tiles, begin, end))

    def _rounded(self, total: Image.Image) -> bytes:
        """``_limited`` for the sums of a row."""
        pixels = shifted(total, 16)
        return within_alpha(pixels) if self._clamped_alpha else pixels

    def _filtered(self, x: int, planes: list[bytes]) -> bytes:
        begin, end, run, beyond, border = self._column(x)
        channels = []
        for plane, edge in zip(planes, self._tiles.border, strict=True):
            total = sumprod(run, plane[begin:end]) + border * edge
            for at, weight in beyond:
                total += plane[at] * weight
            channels.append(total + HALF >> 16)
        return self._limited(channels)

    def _limited(self, channels: list[int]) -> bytes:
        """As bytes. The cubic filter overshoots, and then no colour may exceed the alpha."""
        if min(channels) >= 0 and max(channels) <= (channels[3] if self._clamped_alpha else 255) <= 255:
            return bytes(channels)
        alpha = min(max(channels[3], 0), 255)
        ceiling = alpha if self._clamped_alpha else 255
        return bytes((*(min(max(color, 0), ceiling) for color in channels[:3]), alpha))

    def keep_lines(self) -> None:
        """Remember as many filtered lines as reasonable, for a caller that does not go from top to bottom."""
        self._kept = max(self._kept, min(self._tiles.height, KEPT_BYTES // (5 * self.width)))

    def _row(self, line: int, left: int, right: int) -> bytes:
        """Device columns ``left`` to ``right`` of one source line."""
        entry = self._rows.get(line)
        if entry is None:
            self._rows[line] = entry = bytearray(4 * self.width), bytearray(self.width)
            while len(self._rows) > self._kept:
                self._rows.popitem(last=False)
        pixels, known = entry
        begin, end = left - self.left, right - self.left
        if missing := end - begin - known.count(1, begin, end):
            charge_bitmap_work(self._tiles.width // FILTERED_PIXEL_WORK)
            first, last = known.find(0, begin, end), known.rfind(0, begin, end) + 1
            data = self._tiles.source.row(line)
            if self._tiles.width > MAX_STRETCHED_WIDTH:
                data = bytes(len(data))
            if missing >= max(LONG_ROW, (last - first) // 2) and self._across.reaches(self.width):
                pixels[4 * first : 4 * last] = self._filtered_row(data, first, last, missing)
            else:
                self._charge_pixels(missing)
                planes = [data[channel::4] for channel in range(4)]
                for at in range(first, last):
                    if not known[at]:
                        pixels[4 * at : 4 * at + 4] = self._filtered(at + self.left, planes)
            known[begin:end] = b"\1" * (end - begin)
        return bytes(pixels[4 * begin : 4 * end])

    def _beside_border(self, border: int, line: int | None, left: int, right: int) -> bytes:
        """A slot of ``_BorderRows``: ``border`` pixels of its colour from the drawing's left edge, then a line."""
        edge = min(max(self.left + border, left), right)
        pixels = self._tiles.border * (edge - left)
        if edge < right:
            rest = right - edge
            pixels += TRANSPARENT_PIXEL * rest if line is None else self._row(line, edge, right)
        return pixels

    def span(self, y: int, left: int, right: int) -> bytes:
        if self._border_rows is None:
            return self.part(y, left, right, left, right)
        window = self._down.window(y - self.top)
        begin, end = max(left, self.left), min(right, self.left + self.width)
        if begin >= end:
            return TRANSPARENT_PIXEL * (right - left)
        lines = self._border_rows.lines(window[0][0], window[-1][0], end - begin, self._tiles.height)
        rows = [self._beside_border(*lines[index], begin, end) for index in range(len(window))]
        return TRANSPARENT_PIXEL * (begin - left) + self._blended(window, rows) + TRANSPARENT_PIXEL * (right - end)

    def part(self, y: int, left: int, right: int, begin: int, end: int) -> bytes:
        """Only for an image without a coloured border. Rows can come in any order."""
        first, last = max(begin, self.left), min(end, self.left + self.width)
        if first >= last:
            return TRANSPARENT_PIXEL * (end - begin)
        window = self._down.window(y - self.top)
        pixels = self._blended(window, [self._line(at, first, last) for at, _ in window])
        return TRANSPARENT_PIXEL * (first - begin) + pixels + TRANSPARENT_PIXEL * (end - last)

    def _line(self, at: int, left: int, right: int) -> bytes:
        line = self._tiles.line(at)
        return self._tiles.border * (right - left) if line is None else self._row(line, left, right)

    def _blended(self, window: list[tuple[int, int]], rows: list[bytes]) -> bytes:
        weights = [weight for _, weight in window]
        width = len(rows[0]) // 4
        if width >= LONG_ROW:
            charge_bitmap_work(LONG_ROW_WORK + width * len(weights))
            return self._rounded(weighted(rows, weights))
        charge_bitmap_work((COLUMN_FILTER_WORK + len(weights) * FILTERED_PIXEL_WORK) * width)
        sums = [sumprod(weights, column) + HALF >> 16 for column in zip(*rows, strict=True)]
        return b"".join(self._limited(sums[at : at + 4]) for at in range(0, len(sums), 4))
