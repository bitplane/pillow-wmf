"""Linear light: how Windows' image decoders and GDI+'s gamma correction take the levels of sRGB."""

from bisect import bisect_right
from functools import lru_cache
from math import ceil, inf

GREY_STEPS, COLOR_STEPS = 3354, 8192  # Of the light of a grey, and of a sample of RGB.


def linear_light(level: float) -> float:
    """The light of an sRGB level, both from 0 to 1."""
    return level / 12.92 if level <= 0.04045 else ((level + 0.055) / 1.055) ** 2.4


LIGHT = [linear_light(level / 255) for level in range(256)] + [1.0]  # The last is only for interpolating.


def value_of_light(light: float) -> int:
    """The 16-bit value of sRGB for linear light: 256 steps between two 8-bit levels, spread over 16 bits."""
    if not 0 < light < inf:  # Infinite light is none, as what is not a number.
        return 0
    if light >= 1:
        return 0xFFFF
    level = bisect_right(LIGHT, light) - 1
    part = (light - LIGHT[level]) / (LIGHT[level + 1] - LIGHT[level])
    return (level * 256 + int(part * 256 + 0.5)) * 0x10101 >> 16


def light_level(light: float, steps: int) -> int:
    """The 8-bit level of linear light, which counts in whole steps."""
    step = light * steps
    # Half a step is not enough for the next. Windows took 127.5 for 128 all the same, alone of the 99 whose level tells;
    # this was seen, and is not explained.
    light = (128 if step == 127.5 else ceil(step - 0.5)) / steps
    return int(255 * (12.92 * light if light <= 0.0031308 else 1.055 * light ** (1 / 2.4) - 0.055) + 0.5)


def _level_of_16_bits(value: int, steps: int) -> int:
    index, rest = divmod(value * 0xFF01 >> 8, 1 << 16)
    return light_level(LIGHT[index] + (LIGHT[index + 1] - LIGHT[index]) * rest / (1 << 16), steps)


@lru_cache(maxsize=1 << 16)
def grey_level(value: int) -> int:
    """The 8-bit level of a 16-bit grey, which Windows calculates through linear light."""
    return _level_of_16_bits(value, GREY_STEPS)


@lru_cache(maxsize=1 << 16)
def color_level(value: int) -> int:
    """The 8-bit level of a 16-bit sample of RGB, which has finer steps."""
    return _level_of_16_bits(value, COLOR_STEPS)
