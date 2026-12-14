"""Blur and sharpening as GDI+ calculates them.

GDI+ has a path with MMX instructions too, but none of its 64-bit versions
takes it. The filter is a bell curve, first along the rows and then along the
columns, with whole numbers for each weight and value. A larger radius works
on a line reduced by a power of two, which is then drawn out again.
"""

from array import array
from functools import lru_cache
from math import exp, floor, log

from ..numeric import float32
from .single import add, divide, f32, sub

REACH, REDUCTION = float32(1.4), float32(0.1)
LARGEST_SHIFT = 8
SCALE = 2.0**18
REPEATED, TRANSPARENT = 0, 1  # What is beyond the edges. GDI+ takes every other number for the first.


class _Bell:
    """The products of each value and weight, in 256ths, for one half of the filter."""

    def __init__(self, radius: float):
        self.shift = 0
        if radius >= 1:
            octaves = max(log(f32(radius * REDUCTION)) / log(2.0), 0.0)
            self.shift = min(floor(f32(octaves)), LARGEST_SHIFT)
        radius = divide(radius, 1 << self.shift)
        step = divide(REACH, radius)
        weights: list[float] = []
        total = position = 0.0
        for index in range(-int(-radius // 1) + 1):
            weights.append(f32(exp(-f32(position * position))))
            position = add(position, step)
            total = add(total, f32(weights[-1] * (2 if index else 1)))
        scale = divide(1.0, total)
        weights = [f32(scale * weight) for weight in weights]
        weights[0] = f32(weights[0] * 0.5)  # It counts for both halves.
        products = [
            [int(add(f32(f32(value * weight) * SCALE), 512.0)) >> 10 for value in range(256)] for weight in weights
        ]
        self.low = [bytes(product & 255 for product in row) for row in products]
        self.high = [bytes(product >> 8 & 255 for product in row) for row in products]
        # GDI+ takes the weights in pairs.
        self.margin = (len(weights) + 1) // 2 * 2 - 1

    def filtered(self, line: bytes, edges: int) -> bytes:
        """A line of pixels, without reduction."""
        count = len(line) // 4
        padded = _padded(line, self.margin, edges)
        total = int.from_bytes(b"\x80\0\0\0" * len(line), "little")
        lanes = bytearray(4 * len(line))
        for distance, (low, high) in enumerate(zip(self.low, self.high, strict=True)):
            for start in (self.margin - distance, self.margin + distance):
                part = padded[4 * start : 4 * (start + count)]
                lanes[0::4], lanes[1::4] = part.translate(low), part.translate(high)
                total += int.from_bytes(lanes, "little")
        return total.to_bytes(len(lanes) + 1, "little")[1 : len(lanes) : 4]

    def __call__(self, line: bytes, edges: int, below: bytes) -> bytes:
        """``below`` is the pixel where the last one of the result goes, which GDI+ does not always draw."""
        if not self.shift:
            return self.filtered(line, edges)
        reduced = _reduced(line, 1 << self.shift)
        # GDI+ looks one pixel beyond a line of one, into what it has put next to it before.
        beyond = bytes(4) if edges == TRANSPARENT else reduced[:4]
        return _drawn_out(self.filtered(reduced, edges), self.shift, len(line) // 4, beyond, below)


def _padded(line: bytes, margin: int, edges: int) -> bytes:
    count = len(line) // 4
    if edges == TRANSPARENT:
        return bytes(4 * margin) + line + bytes(4 * margin)
    if margin >= count:
        return line[:4] * margin + line + line[-4:] * margin
    pixels = [line[at : at + 4] for at in range(0, len(line), 4)]
    return b"".join((*pixels[margin:0:-1], line, *pixels[-2 : -2 - margin : -1]))


def _reduced(line: bytes, size: int) -> bytes:
    result = bytearray()
    for start in range(0, len(line), 4 * size):
        block = line[start : start + 4 * size]
        count = len(block) // 4
        result += bytes(sum(block[channel::4]) // count for channel in range(4))
    return bytes(result)


def _half(difference: int) -> int:
    """C's division by two."""
    return difference // 2 if difference >= 0 else -(-difference // 2)


def _short(value: int) -> int:
    return (value + 0x8000) % 0x10000 - 0x8000


def _ramp(value: int, slope: int, count: int) -> bytes:
    """Steps from a value in 128ths that end at 0 and 255, as 16-bit numbers that turn negative do."""
    result = bytearray()
    value = _short(value * 128 + _half(slope))
    if value < 0:
        value = 0 if _half(slope) < 0 else 0x7F80
    for _ in range(count):
        result.append(value >> 7 & 255)
        value = _short(value + slope)
        if value < 0:
            value = 0 if slope < 0 else 0x7F80
    return bytes(result)


@lru_cache(maxsize=65536)
def _between(first: int, second: int, shift: int) -> bytes:
    slope = _short(second - first << 7 - shift)
    start = _short(_half(slope) + first * 128)
    return bytes(_short(start + step * slope) >> 7 & 255 for step in range(1 << shift))


def _drawn_out(line: bytes, shift: int, count: int, beyond: bytes, below: bytes) -> bytes:
    """A reduced line in its old length, with straight lines between the centres of its pixels."""
    half, last = 1 << shift - 1, count - 1
    result = bytearray(4 * count)
    for channel in range(4):
        values = line[channel::4]
        after = values[1] if len(values) > 1 else beyond[channel]
        slope = -_short(after - values[0] << 7 - shift)
        start = half if half - 1 <= last else count
        drawn = bytearray(_ramp(values[0], slope, start)[::-1])
        if start - 1 < last:
            drawn = drawn[: min(half, last)]
            for first, second in zip(values, values[1:], strict=False):
                drawn += _between(first, second, shift)
                slope = _short(second - first << 7 - shift)
            del drawn[count:]
            if min(half, last) < last:
                drawn += _ramp(values[-1], slope, count - len(drawn))
            elif len(drawn) < count:
                drawn.append(below[channel])
        result[channel::4] = drawn
    return bytes(result)


def blur(rows: list[bytes], radius: float, edges: int = REPEATED, *, in_place: bool = False) -> list[bytes]:
    """Rows of straight BGRA pixels, whose alpha is blurred like a colour.

    ``in_place`` is for a copy that GDI+ blurs where it is, and not onto a new, transparent bitmap.

    GDI+ stores the columns wrongly unless it has reduced them. It steps from
    row to row, but stops as many pixels after the start as the column is long.
    So only the first rows are blurred in both directions, as many as the
    height divided by the width, rounded up.
    """
    bell = _Bell(radius)
    width, height = len(rows[0]) // 4, len(rows)
    pixels = array("I", b"".join(bell(row, edges, row[-4:] if in_place else bytes(4)) for row in rows))
    stored = height if bell.shift else (height + width - 1) // width
    for x in range(width):
        column = pixels[x::width].tobytes()
        blurred = array("I", bell(column, edges, column[-4:]))
        pixels[x : x + stored * width : width] = blurred[:stored]
    return [pixels[start : start + width].tobytes() for start in range(0, width * height, width)]


def sharpen(rows: list[bytes], radius: float, amount: float) -> list[bytes]:
    """Move each value away from the blurred one. Alpha grows to the largest of the colours at least."""
    strength = float(add(sub(float32(0.4), divide(f32(amount * float32(0.4)), 100)), float32(0.6)))
    whole = strength + strength - 1
    kept, taken = (int(add(f32(f32(part / whole) * SCALE), 2048.0)) >> 12 for part in (strength, 1 - strength))
    keep = [value * kept + 32 for value in range(256)]
    take = [value * taken for value in range(256)]
    result = []
    for row, blurred in zip(rows, blur(rows, radius), strict=True):
        values = bytearray(
            min(max(keep[value] - take[mean] >> 6, 0), 255) for value, mean in zip(row, blurred, strict=True)
        )
        values[3::4] = map(max, values[0::4], values[1::4], values[2::4], values[3::4])
        result.append(bytes(values))
    return result
