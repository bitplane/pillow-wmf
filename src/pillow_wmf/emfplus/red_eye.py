"""GDI+'s correction of red eyes: it finds the pupil in each area, and makes its red as weak as the red around it.

The measurements of one area are the start of those for the next, as in GDI+.

GDI+ sets the levels that 30% and 70% of an area are darker than only where
fewer of its pixels are black (level 0, which pure red is too). Otherwise it
keeps those of the area before, and in a correction's first area it reads
memory it never set. That memory is freed after each correction and taken by
the next, so ``Memory`` hands each correction the levels the one before left.
"""

from collections.abc import Iterator
from math import atan, pi, sqrt

from ..numeric import float32
from .areas import Box
from .single import add, divide, f32, rounded, sub

UNSIGNED = 0xFFFFFFFF
SECTORS = 60  # Of 6 degrees, around the pupil.
TWO_THIRDS = float32(0.667)
NEAR = 121.0  # The square of 11 pixels.
FADINGS = (26, -0.25), (41, -0.5), (81, float32(-0.66)), (UNSIGNED + 1, -0.75)  # By contrast.
RED_EYE_MEMORY = "Red eyes on black corrected by the levels the correction before left in GDI+'s memory"


def _distance(across: float, down: float) -> float:
    """Squared."""
    return add(f32(down * down), f32(across * across))


def _length(across: float, down: float) -> float:
    return f32(sqrt(_distance(across, down)))


def _sector(across: float, down: float) -> int:
    if not across:
        angle = 270.0 if down < 0 else 90.0
    else:
        angle = atan(down / across) * 180 / pi
        if down < 0:
            angle += 360 if angle < 0 else 180
        elif angle < 0:
            angle += 180
    return int(divide(f32(angle), 6))


def _brightness(blue: float, green: float) -> float:
    """Of a pixel without its red."""
    return divide(add(add(blue, blue), f32(green * 9)), 11)


def _byte(value: float) -> int:
    return rounded(value) & 255


def _reduced(blue: float, green: float, red: float, base: float, allowed: float) -> bytes | None:
    """The pixel with at most ``allowed`` more red than ``base``, or None if it has no more."""
    if not allowed < sub(red, base):
        return None
    more = f32(f32(sub(sub(red, base), allowed) * 5) * 0.0625)
    return bytes((_byte(add(more, blue)), _byte(add(more, green)), _byte(add(add(more, base), allowed))))


class Memory:
    """The levels that one picture's red-eye corrections leave for the next, from 0 and 0.

    ``guessed`` is whether a pixel depended on levels that GDI+ reads from
    memory: other memory could have changed it, so it is an approximation.
    """

    def __init__(self):
        self.levels = 0, 0
        self.guessed = False


class RedEyes:
    """``rows`` are the straight BGRA pixels of the image. ``correct`` returns the new pixels of an area."""

    def __init__(self, rows: list[bytes], memory: Memory | None = None):
        self.rows = rows
        self.memory = memory if memory is not None else Memory()
        self.red_x = self.red_y = 0.0  # The centre of the red pixels,
        self.dark_x = self.dark_y = 0.0  # and of the dark ones.
        self.brightest = 0
        self.glint_x = self.glint_y = 0.0
        # What 30% and 70% of the pixels are darker than, and whether this correction has set them.
        self.middle_dark, self.middle_light = self.memory.levels
        self.dark_set = self.light_set = False

    def _pixels(self, box: Box) -> Iterator[tuple[int, int, float, float, float]]:
        """Position, blue, green and red of everything that is not transparent."""
        left, top, right, bottom = box
        for y in range(top, bottom):
            row = self.rows[y]
            for x in range(left, right):
                blue, green, red, alpha = row[4 * x : 4 * x + 4]
                if alpha:
                    yield x, y, blue, green, red

    def correct(self, box: Box) -> list[bytes]:
        left, top, right, bottom = box
        rows = [bytearray(self.rows[y][4 * left : 4 * right]) for y in range(top, bottom)]
        pale = self._pale(box)
        if self._find_pupil(box, pale):
            red, rest = self._measure_sectors(box, pale)
            for x, y, *pixel in self._pixels(box):
                changed = self._corrected(x, y, *pixel, box, pale, red, rest)
                if changed is not None:
                    rows[y - top][4 * (x - left) : 4 * (x - left) + 3] = changed
        self.memory.levels = self.middle_dark, self.middle_light
        return [bytes(row) for row in rows]

    def _pale(self, box: Box) -> bool:
        """Whether the centre of the area is light and hardly red: a pupil that is overexposed."""
        left, top, right, bottom = box
        middle_x, middle_y = (left + right) * 0.5, (top + bottom) * 0.5
        near = [pixel for x, y, *pixel in self._pixels(box) if _distance(x - middle_x, y - middle_y) < NEAR]
        if not near:
            return False
        blue, green, red = (divide(sum(values), len(near)) for values in zip(*near, strict=True))
        return green > 150 and blue > 150 and red < add(green, 10) and red < add(blue, 10)

    def _find_pupil(self, box: Box, pale: bool) -> bool:
        """Set its centre and radius. False if there is nothing but white or transparent pixels."""
        left, top, right, bottom = box
        total = 0.0
        darkness = count = 0
        histogram = [0] * 256
        for x, y, blue, green, red in self._pixels(box):
            excess = 0.0
            level = _byte(_brightness(blue, green))
            if green < red and blue < red:
                excess = divide(red - max(green, blue), level) if level else 1.0
            histogram[level] += 1
            count += 1
            dark = 255 - level
            darkness += dark
            if excess:
                total = add(total, excess)
                self.red_x = add(f32(x * excess), self.red_x)
                self.red_y = add(f32(y * excess), self.red_y)
            self.dark_x = add(f32(dark * x), self.dark_x)
            self.dark_y = add(f32(dark * y), self.dark_y)
            if level > self.brightest:
                self.brightest, self.glint_x, self.glint_y = level, float(x), float(y)
        if total:
            self.red_x, self.red_y = divide(self.red_x, total), divide(self.red_y, total)
        if not darkness:
            return False
        self.dark_x, self.dark_y = divide(self.dark_x, f32(darkness)), divide(self.dark_y, f32(darkness))
        seen = 0
        for level, pixels in enumerate(histogram):
            seen += pixels
            part = divide(f32(seen), f32(count))
            if part < 0.3:
                self.middle_dark, self.dark_set = level, True
            if part < 0.7:
                self.middle_light, self.light_set = level, True
        half = (bottom - top + right - left) * 0.5
        self.clear = _distance(sub(self.dark_x, self.red_x), sub(self.dark_y, self.red_y)) < divide(f32(half * half), 9)
        self.x, self.y = (self.red_x, self.red_y) if self.clear else (self.dark_x, self.dark_y)
        if pale:
            self.clear = False
            self.x, self.y = (left + right) * 0.5, (top + bottom) * 0.5
        self.radius = self._first_radius(box)
        self.glint = _length(sub(self.x, self.glint_x), sub(self.y, self.glint_y))
        return True

    def _first_radius(self, box: Box) -> float:
        """GDI+ takes the smaller coordinate of the centre, unless the area ends before."""
        left, top, right, bottom = box
        if self.x <= self.y:
            small, large, start, end = self.x, self.y, top, bottom
        else:
            small, large, start, end = self.y, self.x, left, right
        if large <= (start + end) // 2:
            return sub(large, start) if sub(large, small) < start else small
        return sub(end, large) if end < add(large, small) else small

    def _measure_sectors(self, box: Box, pale: bool) -> tuple[list[float], list[float]]:
        """The mean excess of red in each sector of the pupil, and the mean brightness."""
        if pale:
            darkest, distances = [256] * SECTORS, [0.0] * SECTORS
            for x, y, blue, green, red in self._pixels(box):
                across, down = sub(x, self.x), sub(y, self.y)
                squared = _distance(across, down)
                level = _byte((green * 9 + red * 5 + blue + blue) * 0.0625)
                sector = _sector(across, down)
                if level < darkest[sector] and squared >= NEAR:
                    darkest[sector], distances[sector] = level, f32(sqrt(squared))
            total = 0.0
            for distance in distances:
                total = add(total, distance)
            self.radius = min(divide(total, SECTORS), self.radius)
        count = [0] * SECTORS
        excess, brightness = [0.0] * SECTORS, [0.0] * SECTORS
        limit = f32(self.radius * self.radius)
        for x, y, blue, green, red in self._pixels(box):
            across, down = sub(x, self.x), sub(y, self.y)
            if _distance(across, down) < limit:
                sector = _sector(across, down)
                count[sector] += 1
                excess[sector] = add(max(red - max(green, blue), 0.0), excess[sector])
                brightness[sector] = add(_brightness(blue, green), brightness[sector])
        means = [
            (divide(some, many), divide(light, many)) if many else (0.0, 1.0)
            for some, light, many in zip(excess, brightness, count, strict=True)
        ]
        return tuple(map(list, zip(*means, strict=True)))

    def _fadings(self) -> tuple[float, set[float]]:
        """How fast the correction weakens towards the edge of a pupil that stands out, and how fast it might.

        GDI+ compares the two levels as unsigned numbers. With other memory,
        any factor can follow from one that this correction has not set.
        """
        contrast = (self.middle_light - self.middle_dark) & UNSIGNED
        factor = next(factor for limit, factor in FADINGS if contrast < limit)
        return factor, {factor} if self.dark_set and self.light_set else {factor for _, factor in FADINGS}

    def _limits(self, x: int, y: int, radius: float) -> tuple[float, set[float]]:
        """Near a reflection close to the centre, red may stay only as far as it is from the reflection."""
        if not self.glint < f32(radius * TWO_THIRDS):
            return 255.0, {255.0}
        near = f32(_distance(sub(x, self.glint_x), sub(y, self.glint_y)) * 5)
        limit = near if ((self.brightest - self.middle_light) & UNSIGNED) > 40 else 255.0
        return limit, {limit} if self.light_set else {255.0, near}

    def _corrected(
        self, x: int, y: int, blue: float, green: float, red: float, box: Box, pale: bool, excess, brightness
    ) -> bytes | None:
        """None for a pixel that stays."""
        if not pale and not (green < red and blue < red):
            return None
        across, down = sub(x, self.x), sub(y, self.y)
        distance, radius = _length(across, down), self.radius
        if not distance < radius:
            return None
        if pale:
            factor = self._darkening(x, y, box, self.glint)
            blue, green, red = (f32(value * factor) for value in (blue, green, red))
        if not (green < red and blue < red):
            return None
        sector = _sector(across, down)
        mean, usual = excess[sector], brightness[sector]
        allowed = 255.0
        if usual:
            level = _brightness(blue, green)
            allowed = mean
            if level < add(usual, usual):
                apart = sub(level, usual)
                part = divide(f32(apart * apart), f32(f32(usual * -2) * usual))
                allowed = f32(add(part, 1) * mean)
        if self.clear:
            edge = sub(distance, radius)
            square, scale = f32(edge * edge), f32(radius * radius)
            factor, factors = self._fadings()
            weight = add(divide(f32(square * factor), scale), 1)
            weights = {add(divide(f32(square * one), scale), 1) for one in factors}
        else:
            weight = add(divide(divide(distance, radius), 3), TWO_THIRDS)
            weights = {weight}
        highest, limits = self._limits(x, y, radius)
        # The larger one of the others leads.
        base = max(green, blue)
        result = _reduced(blue, green, red, base, min(f32(weight * mean), allowed, highest))
        if not self.memory.guessed and (len(weights) > 1 or len(limits) > 1):
            self.memory.guessed = any(
                _reduced(blue, green, red, base, min(f32(one * mean), allowed, limit)) != result
                for one in weights
                for limit in limits
            )
        return result

    def _darkening(self, x: int, y: int, box: Box, glint: float) -> float:
        """The factor for an overexposed pupil, whose reflection and edge stay light."""
        left, top, right, bottom = box
        radius = self.radius
        size = divide(radius, 5)
        if size < 1:
            size = 2.0
        outside = _length(sub(x, (left + right) * 0.5), sub(y, (top + bottom) * 0.5))
        reflection = outside if divide(radius, 3) <= glint else _length(sub(x, self.glint_x), sub(y, self.glint_y))
        factor = max(sub(1, divide(divide(f32(reflection * reflection), size), size)), 0.0)
        edge = sub(outside, radius)
        return max(factor, sub(1, divide(divide(f32(add(edge, edge) * edge), radius), radius)))
