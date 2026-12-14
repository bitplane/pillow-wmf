"""How GDI+ combines one pixel with the one under it on a 32-bit ARGB bitmap.

A drawing gives premultiplied pixels, already reduced by their coverage. The
bitmap holds straight ones, so every blend starts with a multiplication by the
alpha under the drawing and ends with a division by the new one. All steps
round, and translucent pixels can change even where a drawing is transparent.

Pixels are four bytes in the order blue, green, red, alpha.
"""

from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

from .constants import CompositingMode, CompositingQuality

OPAQUE = 0xFF
# Gamma correction blends linear light, with 1.0 at this number.
LINEAR_ONE = 0x2000


def divide_255(value: int) -> int:
    value += 128
    return value + (value >> 8) >> 8


def premultiplied(pixel: bytes) -> bytes:
    alpha = pixel[3]
    return bytes((*(divide_255(color * alpha) for color in pixel[:3]), alpha))


def unpremultiplied(pixel: bytes) -> bytes:
    alpha = pixel[3]
    if alpha in (0, OPAQUE):
        return pixel
    factor = (OPAQUE << 16) // alpha
    return bytes((*(min(color * factor >> 16, OPAQUE) for color in pixel[:3]), alpha))


def over(pixel: bytes, under: bytes) -> bytes:
    """``SourceOver``, with both premultiplied."""
    alpha = pixel[3]
    if not alpha:
        return under
    if alpha == OPAQUE:
        return pixel
    # Colours above their alpha carry into the next channel, as in GDI+'s packed sums.
    remaining = bytes(divide_255(value * (OPAQUE - alpha)) for value in under)
    return (int.from_bytes(pixel, "little") + int.from_bytes(remaining, "little") & 0xFFFFFFFF).to_bytes(4, "little")


# Gamma correction


def _light(level: float) -> float:
    """The linear light of an sRGB level from 0 to 255."""
    value = level / 255
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


LINEAR = tuple(round(LINEAR_ONE * _light(level)) for level in range(256))
# Up to which linear value each level is the nearest. The last level has no limit.
LIMITS = tuple(int(LINEAR_ONE * _light(level + 0.5)) for level in range(255))


def _linear(pixel: bytes) -> tuple[int, ...]:
    """A straight pixel as premultiplied linear light."""
    alpha = LINEAR_ONE if pixel[3] == OPAQUE else (pixel[3] << 5) + (pixel[3] >> 3)
    return (*(LINEAR[color] * alpha >> 13 for color in pixel[:3]), alpha)


def _levels(pixel: tuple[int, ...]) -> bytes:
    """The straight pixel of premultiplied linear light."""
    *colors, alpha = pixel
    if not alpha:
        return bytes(4)
    colors = [bisect_left(LIMITS, (color << 13) // alpha) for color in colors]
    return bytes((*colors, min(alpha * OPAQUE >> 13, OPAQUE)))


def gamma_over(pixel: bytes, under: bytes) -> bytes:
    """``SourceOver`` of a premultiplied pixel on a straight one, in linear light."""
    # GDI+ divides by the alpha in 8 bits before it makes the colours linear.
    added, lower = _linear(unpremultiplied(pixel)), _linear(under)
    alpha = added[3]
    if alpha == LINEAR_ONE:
        return _levels(added)
    if not alpha:
        return _levels(lower)
    remains = LINEAR_ONE - alpha
    return _levels(tuple((value * remains + 0x1000 >> 13) + new for value, new in zip(lower, added, strict=True)))


@dataclass(frozen=True)
class Compositing:
    """What a state's compositing mode and quality come to.

    ``copy`` stores what a drawing gives, and leaves nothing of what was
    there. ``gamma`` blends in linear light, which matters only without ``copy``.
    """

    copy: bool = False
    gamma: bool = False

    @classmethod
    def of(cls, mode: int, quality: int) -> "Compositing":
        """Any other number in a file counts as ``SOURCE_OVER`` or as a quality without gamma correction."""
        return cls(
            mode == CompositingMode.SOURCE_COPY,
            quality in (CompositingQuality.HIGH_QUALITY, CompositingQuality.GAMMA_CORRECTED),
        )

    def combined(self, pixel: bytes, under: bytes) -> bytes:
        """A premultiplied pixel put on a straight one, as a straight one."""
        return _combined(_COMBINE[self.copy, self.gamma and not self.copy], pixel, under)


_COMBINE: dict[tuple[bool, bool], Callable[[bytes, bytes], bytes]] = {
    (False, False): lambda pixel, under: unpremultiplied(over(pixel, premultiplied(under))),
    (False, True): gamma_over,
    (True, False): lambda pixel, under: unpremultiplied(pixel),
}


@lru_cache(maxsize=65536)
def _combined(combine: Callable[[bytes, bytes], bytes], pixel: bytes, under: bytes) -> bytes:
    return combine(pixel, under)


SOURCE_OVER = Compositing()
SOURCE_COPY = Compositing(copy=True)
