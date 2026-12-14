"""The lookup tables that GDI+ calculates for image effects, in single precision.

Each function returns 256 bytes. A value beyond a byte is limited to one
where ``limited`` does it, and loses its higher bits elsewhere.
"""

from math import exp, pi, sin

from ..numeric import float32
from .effects import ColorCurve
from .single import add, divide, f32, floor_int, sub

IDENTITY = bytes(range(256))
ALMOST_ONE = 1 - 2.0**-24 * 17  # What GDI+ takes for the highest contrast.


def limited(value: int) -> int:
    return min(max(value, 0), 255)


def rounded(value: float) -> int:
    return floor_int(add(value, 0.5))


def power(value: float, exponent: float) -> float:
    return f32(value**exponent)


def midtone_gamma(midtone: int) -> float:
    size = divide(abs(midtone), 100)
    if size < 0.5:
        gamma = add(add(size, size), 1)
    else:
        gamma = 10.0
        # Steeper from one step to the next, each half as long as the one before.
        for limit, factor, offset in (
            (0.75, 4, 0),
            (0.875, 8, 3),
            (0.9375, 16, 10),
            (0.96875, 32, 25),
            (0.984375, 64, 56),
            (0.9921875, 128, 119),
        ):
            if size < limit:
                gamma = sub(f32(size * factor), offset)
                break
    return divide(1.0, gamma) if midtone >= 0 else gamma


def brightness_contrast(brightness: int, contrast: int) -> bytes:
    if not (brightness or contrast):
        return IDENTITY
    level = divide(brightness + 255, 510)
    strength = divide(contrast, 100)
    if strength >= 1:
        strength = ALMOST_ONE
    if strength > 0:
        rest = sub(1, strength)
        start = f32(sub(sub(1, level), f32(rest * level)) * 255)
        return bytes(limited(rounded(divide(sub(value, start), rest))) for value in range(256))
    factor = add(strength, 1)
    start = f32(sub(level, f32(sub(1, level) * factor)) * 255)
    return bytes(limited(rounded(add(f32(value * factor), start))) for value in range(256))


def hue_shift(hue: int) -> bytes:
    """A hue has 255 steps to the turn."""
    shift = divide((hue + 360 if hue < 0 else hue) * 255, 360)
    table = []
    for value in range(256):
        moved = add(value, shift)
        if moved > 255:
            moved = sub(moved, 255)
        table.append(rounded(moved) & 255)
    return bytes(table)


def saturation_scale(saturation: int) -> bytes:
    factor = add(divide(saturation, 100), 1)
    return bytes(limited(rounded(f32(factor * value))) for value in range(256))


def lightness_shift(lightness: int) -> bytes:
    shift = f32(divide(lightness, 100) * 255)
    return bytes(limited(rounded(add(shift, value))) for value in range(256))


def balance(percent: int) -> bytes:
    factor = add(divide(percent, 100), 1)
    scaled = (f32(value * factor) for value in range(256))
    return bytes(255 if value >= 255 else rounded(value) for value in scaled)


def levels(highlight: int, midtone: int, shadow: int) -> bytes:
    """The shadow becomes black and the highlight white, or the other way round if it is the darker one."""
    start, end = divide(shadow * 255, 100), divide(highlight * 255, 100)
    gamma = midtone_gamma(midtone)
    base = 0
    if start > end:
        start, end, base = end, start, 255
    elif start == end:
        start = add(start, 1) if end > 127 else sub(start, 1)
        start, end = min(start, end), max(start, end)
    table = []
    while len(table) < 256 and len(table) <= start:
        table.append(base)
    while len(table) < 256 and len(table) < end:
        part = f32(sub(len(table), start) * divide(1.0, sub(end, start)))
        table.append(limited(rounded(abs(sub(base, f32(power(part, gamma) * 255))))))
    return bytes(table) + bytes((255 - base,)) * (256 - len(table))


# Colour curves: 23 points at equal distances, with a natural cubic spline through them.

POINTS = 23
STEP = float32(255 / 22)
WAVE_STEP = 0.28559935092926025  # One single above a turn for the 22 steps.
EXPOSURE, DENSITY, CONTRAST, HIGHLIGHT, SHADOW, MIDTONE, WHITE, BLACK = range(8)


def _accumulated(step: float) -> list[float]:
    values = [0.0]
    while len(values) < POINTS:
        values.append(add(values[-1], step))
    return values


GRID = _accumulated(STEP)


def _waves() -> dict[int, list[float]]:
    """How far each point moves for contrast, highlight and shadow: sines, and bells where those end."""
    width = f32(5.5 * 5.5)
    contrast = [f32(-sin(angle)) for angle in _accumulated(WAVE_STEP)]
    highlight, shadow = [0.0] * POINTS, [0.0] * POINTS
    bell = divide(float32(pi), width)
    for index in range(6):
        highlight[17 - index] = f32(exp(-f32(index * index * bell)))
        shadow[index] = f32(-sin(index * pi / 10))
    for index in range(6, 11):
        highlight[12 + index] = f32(sin(index * pi / 10))
        shadow[index] = f32(-exp(-((index - 6) ** 2 * pi / width)))
    return {CONTRAST: contrast, HIGHLIGHT: highlight, SHADOW: shadow}


WAVES = _waves()
FACTORS = {CONTRAST: float32(0.41141), HIGHLIGHT: float32(0.360624), SHADOW: -float32(0.360624)}


def _bends(heights: list[float], step: float) -> list[float]:
    """The second derivatives of the spline."""
    diagonal = [f32(step * 4)] * POINTS
    rest = [0.0] * POINTS
    for index in range(1, POINTS - 1):
        curve = add(sub(sub(heights[index + 1], heights[index]), heights[index]), heights[index - 1])
        rest[index] = divide(f32(curve * 6), step)
    for index in range(2, POINTS - 1):
        before = diagonal[index - 1]
        diagonal[index] = sub(diagonal[index], divide(f32(step * step), before))
        rest[index] = sub(rest[index], divide(f32(step * rest[index - 1]), before))
    bends = [0.0] * POINTS
    bends[21] = divide(rest[21], diagonal[21])
    for index in range(20, 0, -1):
        bends[index] = divide(sub(rest[index], f32(step * bends[index + 1])), diagonal[index])
    return bends


def _cubic(part: float) -> float:
    return sub(part, f32(f32(part * part) * part))


def _spline(heights: list[float]) -> list[float]:
    """The curve at 0 to 255. It never falls."""
    step = sub(GRID[1], GRID[0])
    bends = _bends(heights, step)
    scale = divide(f32(step * step), 6)
    curve: list[float] = []
    end = 1
    for value in range(256):
        while GRID[end] <= value and end < POINTS - 1:
            end += 1
        start = GRID[end - 1]
        after, before = divide(sub(value, start), step), divide(sub(add(start, step), value), step)
        line = add(f32(after * heights[end]), f32(before * heights[end - 1]))
        bend = add(f32(_cubic(after) * bends[end]), f32(_cubic(before) * bends[end - 1]))
        height = sub(line, f32(bend * scale))
        height = min(max(height, 0.0), 255.0)
        curve.append(max(height, curve[-1]) if curve else height)
    return curve


def _bent(heights: list[float], wave: list[float], amount: float) -> list[float]:
    """Move the points across the diagonal, and find the heights at the old positions again."""
    across, up = [], []
    for x, y, part in zip(GRID, heights, wave, strict=True):
        middle = f32(add(y, x) * 0.5)
        half = add(f32(amount * part), f32(sub(y, x) * 0.5))
        up.append(min(max(add(half, middle), 0.0), 255.0))
        across.append(sub(middle, half))
        if len(across) > 1 and sub(across[-1], across[-2]) < 0:
            return heights  # It would turn back.
    result = heights[:1]
    end = 1
    for x in GRID[1:]:
        while x > across[end] and end < POINTS - 1:
            end += 1
        beyond, rise = sub(across[end], x), sub(up[end], up[end - 1])
        height = up[end]
        if beyond >= 0.001 and rise >= 0.001:
            height = sub(height, f32(divide(beyond, sub(across[end], across[end - 1])) * rise))
        result.append(height)
    middle = result[11]
    return [min(y, middle) for y in result[:11]] + [max(y, middle) for y in result[11:]]


def _gamma_heights(heights: list[float], gamma: float) -> list[float]:
    result: list[float] = []
    for y in heights:
        height = min(f32(power(f32(y * float32(1 / 255)), gamma) * 255), 255.0)
        if result and height <= result[-1]:
            height = add(result[-1], float32(0.01))
        result.append(height)
    return result


def _stretched(heights: list[float], low: int, high: int) -> list[float]:
    scale = divide(255, high - low)
    return [0.0 if y <= low else 255.0 if y >= high else f32(sub(y, low) * scale) for y in heights]


def _adjusted(adjustment: int, value: int) -> list[float]:
    """The heights of the points. A value out of range changes nothing."""
    if adjustment in (WHITE, BLACK):
        low, high = (value, 255) if adjustment == BLACK else (0, value)
        return _stretched(GRID, low, high) if 0 <= low < high <= 255 and (low, high) != (0, 255) else GRID
    limit = 256 if adjustment in (EXPOSURE, DENSITY) else 100
    if not value or abs(value) > limit:
        return GRID
    if adjustment == EXPOSURE:
        curve = _spline(GRID)
        return [curve[limited(rounded(sub(x, -value)))] for x in GRID]
    if adjustment == DENSITY:
        return [min(max(add(y, value), 0.0), 255.0) for y in GRID]
    if adjustment == MIDTONE:
        return _gamma_heights(GRID, midtone_gamma(value))
    if adjustment in WAVES:
        return _bent(GRID, WAVES[adjustment], f32(value * FACTORS[adjustment]))
    return GRID


def color_curve(effect: ColorCurve) -> tuple[bytes, bytes, bytes]:
    """The tables for blue, green and red. An unknown channel stands for all of them."""
    changed, plain = (
        bytes(rounded(height) & 255 for height in _spline(heights))
        for heights in (_adjusted(effect.adjustment, effect.intensity), GRID)
    )
    chosen = {1: 2, 2: 1, 3: 0}.get(effect.channel)
    return tuple(changed if chosen in (None, index) else plain for index in range(3))
