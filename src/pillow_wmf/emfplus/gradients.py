"""The colours along a gradient, and the pixels of linear gradients.

GDI+ looks the pixels of a linear gradient up in a table of 32 to 512 colours
for two repetitions of the brush, at positions in 16.16 fixed point. A pixel
depends only on its coordinates then, and not on where its run starts.

Colours are four singles in the order of the bytes of a pixel, blue, green, red
and alpha, with the alpha multiplied in.
"""

from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import cached_property
from itertools import accumulate
from math import ceil, floor, inf, pow
from struct import pack

from ..budget import charge_bitmap_work
from ..numeric import float32
from .blending import premultiplied
from .brushes import BlendColors, BlendFactors, LinearGradientBrush
from .constants import WrapMode
from .single import EPSILON, IDENTITY, Matrix, add, divide, f32, rounded, sub

type Color = tuple[float, float, float, float]

CLEAR: Color = (0.0, 0.0, 0.0, 0.0)
PIXEL_WORK = 10  # Of looking up a color.
# Gamma correction interpolates in light, with an exponent of 2.2, and returns by a table of 1024 steps.
LIGHT = tuple(float32(round(255 * (value / 255) ** 2.2, 9)) for value in range(256))
STEPS = 1023
FROM_LIGHT = bytes(int(255 * (step / STEPS) ** (1 / 2.2) + 0.5) for step in range(STEPS + 1))
STEPS_PER_VALUE = float32(STEPS / 255)


def clamped(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


def light(color: int, gamma: bool) -> Color:
    """A colour 0xAARRGGBB as GDI+ interpolates it."""
    alpha, *channels = color.to_bytes(4)
    if not alpha:
        return CLEAR
    red, green, blue = (LIGHT[value] if gamma else float(value) for value in channels)
    if alpha != 255:
        part = divide(float(alpha), 255.0)
        red, green, blue = f32(part * red), f32(part * green), f32(part * blue)
    return blue, green, red, float(alpha)


def pixel(color: Color, gamma: bool) -> bytes:
    """An interpolated colour as the bytes of a pixel, with the alpha cut to its range and the others to the alpha."""
    *channels, alpha = color
    alpha = clamped(alpha, 0.0, 255.0)
    blue, green, red = (clamped(value, 0.0, alpha) for value in channels)
    if gamma:
        return from_light((blue, green, red, alpha))
    # A value that is not a number becomes 0.
    return bytes(rounded(value) & 0xFF for value in (blue, green, red, alpha))


def from_light(color: Color) -> bytes:
    *channels, alpha = color
    whole = min(max(rounded(alpha), 0), 255)
    if not whole:
        return bytes(4)
    factor = STEPS_PER_VALUE if whole == 255 else divide(float(STEPS), alpha)
    blue, green, red = (FROM_LIGHT[min(max(rounded(f32(value * factor)), 0), STEPS)] for value in channels)
    alpha, red, green, blue = premultiplied(whole << 24 | red << 16 | green << 8 | blue)
    return bytes((blue, green, red, alpha))


def between(first: Color, last: Color, part: float) -> Color:
    """``first`` plus a part of the difference, which is not the same as a sum of two products."""
    return tuple(add(f32(sub(end, start) * part), start) for start, end in zip(first, last, strict=True))


def _ends(positions: Sequence[float]) -> bool:
    """Whether positions go from 0 to 1, which GDI+ requires only of blend factors."""
    return abs(positions[0]) <= EPSILON and abs(sub(1.0, positions[-1])) <= EPSILON


@dataclass(frozen=True)
class Blend:
    """How the colours or their proportions run along a gradient, as GDI+ keeps it in a brush.

    One factor alone is an exponent.
    """

    count: int = 1
    exponent: float = 1.0
    positions: tuple[float, ...] = ()
    factors: tuple[float, ...] = ()
    colors: tuple[int, ...] = ()

    def with_colors(self, blend: BlendColors | None) -> "Blend":
        if blend is None or not blend.colors:
            return self
        return replace(self, count=len(blend.colors), positions=blend.positions, colors=blend.colors, factors=())

    def with_factors(self, blend: BlendFactors | None) -> "Blend":
        if blend is None or not blend.factors:
            return self
        if len(blend.factors) == 1:
            return Blend(exponent=blend.factors[0])
        if not _ends(blend.positions):
            return self
        return Blend(len(blend.factors), positions=blend.positions, factors=blend.factors)

    @cached_property
    def _highest(self) -> list[float]:
        """The highest position so far, from the second one on. The first that reaches a value is the one GDI+ finds."""
        return [-inf, *accumulate(self.positions[1:], max)]

    @property
    def preset(self) -> bool:
        return len(self.colors) > 1

    @property
    def plain(self) -> bool:
        return self.count == 1 and self.exponent == 1

    def adjust(self, part: float) -> float:
        """The proportion of the last colour at a position from 0 to 1. Others are not changed."""
        if self.plain or not 0 <= part <= 1:
            return part
        if self.count == 1:
            return f32(pow(part, self.exponent)) if self.exponent > 0 else part
        if not self.factors:
            return part
        positions, factors = self.positions, self.factors
        index = bisect_left(self._highest, True, key=lambda position: not sub(part, position) > EPSILON)
        if index == len(positions):
            return part
        start, width = positions[index - 1], sub(positions[index], positions[index - 1])
        low, high = factors[index - 1], factors[index]
        if width <= 0:
            return f32(add(high, low) * 0.5)
        return add(f32(divide(sub(part, start), width) * sub(high, low)), low)

    def color(self, part: float, gamma: bool) -> Color:
        """The preset colour at a position."""
        positions, colors = self.positions, self.colors
        if part < 0 or part > 1:
            return light(colors[0 if part < 0 else -1], gamma)
        index = bisect_left(self._highest, part)
        if index == len(colors) or not part <= self._highest[index]:
            return light(colors[-1], gamma)
        first, last = light(colors[index - 1], gamma), light(colors[index], gamma)
        start, width = positions[index - 1], sub(positions[index], positions[index - 1])
        if width <= 0:
            return tuple(f32(add(high, low) * 0.5) for low, high in zip(first, last, strict=True))
        return between(first, last, divide(sub(part, start), width))


def brush_matrix(transform, matrix: Matrix) -> Matrix:
    """From the coordinates of a brush to pixels."""
    return (IDENTITY if transform is None else Matrix(*transform)) @ matrix


class _Colors(dict):
    """The pixels at the positions of a table, calculated when they are first used.

    An entry of the table is a pixel with 16 bits for each channel. The products
    are sums of whole entries, so a channel beyond 255 runs into the next.
    """

    def __init__(self, entries: list[int], following: list[int]):
        self.entries, self.following = entries, following

    def __missing__(self, position: int) -> int:
        index, part = position >> 8, position & 0xFF
        total = (256 - part) * self.entries[index] + part * self.following[index] + 0x0080008000800080
        value = self[position] = (total >> 32 & 0xFF00FF00) | (total >> 8 & 0x00FF00FF)
        return value


class LinearGradient:
    """The pixels of a gradient along the horizontal axis of its rectangle."""

    def __init__(self, brush: LinearGradientBrush, blend: Blend, matrix: Matrix):
        x, y, width, height = brush.rect
        size = 32
        if blend.count > 3 and (blend.colors or not blend.plain):
            extent = add(height, width)
            size = 512 if extent > 512 else 128 if extent > 128 else 32
        # From the positions in the table to pixels, and back.
        half = float(size << 15)
        right, bottom = add(x, width), add(y, height)
        across, down = divide(sub(right, x), half), divide(sub(bottom, y), half)
        placed = Matrix(across, 0.0, 0.0, down, sub(right, f32(across * half)), sub(bottom, f32(down * half)))
        inverse = (placed @ matrix).inverse()
        if inverse is None:
            raise InvisibleBrush
        self.across, self.down, self.offset = rounded(inverse.m11), rounded(inverse.m21), saturated(inverse.dx)
        self.place = inverse.m11, inverse.m21, inverse.dx
        self.mask = (size << 8) - 1

        entries = self._entries(brush, blend, size // 2)
        first, following = entries[:-1], entries[1:]
        if brush.wrap_mode in (WrapMode.TILE_FLIP_X, WrapMode.TILE_FLIP_XY):
            self.colors = _Colors(first + following[::-1], following + first[::-1])
        else:
            self.colors = _Colors(first * 2, following * 2)
        self._row: tuple[tuple[int, int], bytes] = (0, 0), b""

    def rows(self, box: tuple[int, int, int, int]) -> list[list[int]]:
        """The colours in the middle of the pixels of a box, in whole steps from its corner."""
        left, top, right, bottom = box
        across, down, offset = self.place
        corner = rounded((left + 0.5) * across + (top + 0.5) * down + offset)
        columns = range(right - left)
        return [
            [self.colors[corner + x * self.across + y * self.down >> 8 & self.mask] for x in columns]
            for y in range(bottom - top)
        ]

    def color(self, x: float, y: float, *, ended: bool = False) -> int:
        """The colour of a point.

        If ``ended``, it is the last colour and not the first where a repetition starts.
        """
        across, down, offset = self.place
        at = rounded(x * across + y * down + offset)
        if ended and at % (self.mask + 1 << 7) == 0:
            at -= 1
        return self.colors[at >> 8 & self.mask]

    def strips(self, start: int, end: int, scale: int) -> list[int]:
        """The colours of a gradient along an axis from one pixel to another, in ``scale`` strips for each pixel.

        A repetition that starts within the pixels at both ends is not looked at, as what is painted ends there.
        """
        step = self.place[0] if self.across else self.place[1]
        ends = sorted((start * step + self.place[2], end * step + self.place[2]))
        length, pixel = self.mask + 1 << 7, abs(step)
        first, last = ceil(ends[0] / length) * length, floor(ends[1] / length) * length
        low = first if first < ends[0] + pixel else ends[0]
        high = last - 1 if last > ends[1] - pixel else ends[1]
        if scale == 1:  # As Windows does it, which asks for the edges of the pixels.
            places = [rounded(at * step + self.place[2]) for at in range(start, end)]
            places[1:] = [place - (place % length == 0) for place in places[1:]]
        else:
            places = [(start + (index + 0.5) / scale) * step + self.place[2] for index in range((end - start) * scale)]
        if low < high:
            places = [min(max(place, low), high) for place in places]
        return [self.colors[rounded(place) >> 8 & self.mask] for place in places]

    @staticmethod
    def _entries(brush: LinearGradientBrush, blend: Blend, half: int) -> list[int]:
        """The colours from the start of the rectangle to its end, both included."""
        gamma = brush.gamma_corrected
        start, end = (light(color, gamma) for color in brush_colors(brush)[:2])
        color, entries = CLEAR, []
        for index in range(half + 1):
            part = index / half
            if blend.colors:
                color = blend.color(part, gamma) if blend.preset else color
            else:
                part = blend.adjust(part)
                rest = sub(1.0, part)
                color = tuple(add(f32(low * rest), f32(high * part)) for low, high in zip(start, end, strict=True))
            blue, green, red, alpha = from_light(color) if gamma else map(rounded, color)
            # Numbers beyond a byte, which wild factors give, reach into the next channel.
            upper, lower = (alpha << 16 | green) & 0xFFFFFFFF, (red << 16 | blue) & 0xFFFFFFFF
            entries.append(upper << 32 | lower)
        return entries

    def run(self, y: int, left: int, right: int) -> tuple[int, bytes]:
        count, step, mask = right - left, self.across, self.mask
        start = left * step + y * self.down + self.offset & (mask << 8 | 0xFF)
        if self._row[0] != (start, count):
            charge_bitmap_work(count * PIXEL_WORK)
            colors = self.colors
            values = [colors[at >> 8 & mask] for at in range(start, start + count * step, step)] if step else ()
            row = pack(f"<{count}I", *values) if step else pack("<I", colors[start >> 8]) * count
            self._row = (start, count), row
        return left, self._row[1]


def linear_blend(brush: LinearGradientBrush) -> Blend:
    """A linear gradient takes no notice of a vertical blend, although a file can hold one."""
    return Blend().with_colors(brush.preset_colors).with_factors(brush.horizontal_blend)


class InvisibleBrush(Exception):
    """GDI+ fails to prepare a brush and draws nothing with it."""


def saturated(value: float) -> int:
    """The nearest 32-bit integer, also for values beyond them."""
    if value < -(2.0**31):
        return -(2**31)
    return 2**31 - 1 if value >= 2.0**31 else rounded(value)


def brush_colors(brush: LinearGradientBrush) -> tuple[int, int, int, int]:
    """The colours of the corners. GDI+ leaves them black if the rectangle or the wrap mode is not valid."""
    valid = 0 <= brush.wrap_mode <= WrapMode.CLAMP and brush.rect[2] > 0 and brush.rect[3] > 0
    return brush.colors if valid else (0xFF000000,) * 4


def linear_gradient(brush: LinearGradientBrush, matrix: Matrix) -> LinearGradient:
    """The source of pixels of a brush. ``matrix`` takes the coordinates of the drawing to pixels.

    GDI+ fails to draw with four different corners. It never writes such a
    brush, but a file has one if the two reserved colours are not copies.
    """
    blend = linear_blend(brush)
    first, second, third, fourth = brush_colors(brush)
    if not blend.preset and (first != second or third != fourth) and (first != third or second != fourth):
        raise InvisibleBrush
    return LinearGradient(brush, blend, brush_matrix(brush.transform, matrix))
