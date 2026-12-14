"""How GDI+ blends a solid colour over an opaque picture, pixel by pixel.

This is ``SourceOver`` without gamma correction. Colours have their alpha
multiplied in first, and are then reduced by the coverage, so a pixel is
rounded three times. Any brush is reduced with ``covered`` in the same way.
"""

from collections.abc import Iterable
from functools import cached_property, lru_cache

from PIL import Image

from ..geometry import charge_painting
from .antialias import Coverage, Grid

type Premultiplied = tuple[int, int, int, int]  # Alpha, red, green, blue.

LONG_RUN = 16  # From this many pixels on, Pillow blends a run faster than a loop.


def divide_255(value: int) -> int:
    value += 128
    return value + (value >> 8) >> 8


def premultiplied(color: int) -> Premultiplied:
    """A colour 0xAARRGGBB with its alpha multiplied in."""
    alpha, *channels = color.to_bytes(4)
    red, green, blue = (divide_255(channel * alpha) for channel in channels)
    return alpha, red, green, blue


def covered(color: Premultiplied, coverage: int, grid: Grid) -> Premultiplied:
    """What a partly covered pixel adds. All channels round to the nearest value, halves up."""
    full = grid.full
    alpha, red, green, blue = ((channel * coverage + full // 2) // full for channel in color)
    return alpha, red, green, blue


@lru_cache(256)
def _remains(alpha: int) -> bytes:
    """By value, what an alpha leaves of a channel under it."""
    return bytes(divide_255(value * (255 - alpha)) for value in range(256))


class _Brush:
    """One colour at one coverage."""

    def __init__(self, color: Premultiplied):
        self.alpha, *self.channels = color
        self.remains = _remains(self.alpha)

    @cached_property
    def table(self) -> list[int]:
        """By value, what each channel becomes."""
        return [channel + value for channel in self.channels for value in self.remains]

    def fill(self, image: Image.Image, box: tuple[int, int, int, int]) -> None:
        if self.alpha == 255:
            image.paste(tuple(self.channels), box)
        elif self.alpha:
            image.paste(image.crop(box).point(self.table), box)


def paint(image: Image.Image, spans: Iterable[Coverage], color: int, grid: Grid) -> None:
    """Blend a colour, 0xAARRGGBB, into an RGB picture where spans cover it, in their order.

    Every pixel of every span counts against the painting limit of the active geometry budget.
    """
    whole = premultiplied(color)
    pixels = image.load()
    brushes: dict[int, _Brush] = {}
    # Long runs wait, as the rows of a large shape often continue them.
    waiting: dict[tuple[int, int, int], tuple[int, int]] = {}

    def flush() -> None:
        for (start, end, coverage), (top, bottom) in waiting.items():
            brushes[coverage].fill(image, (start, top, end, bottom))
        waiting.clear()

    row = column = 0
    for y, start, end, coverage in spans:
        brush = brushes.get(coverage)
        if brush is None:
            brush = brushes[coverage] = _Brush(covered(whole, coverage, grid))
        if y < row or (y == row and start < column):
            flush()  # Another outline begins, which may cover the same pixels.
        row, column = y, end
        charge_painting(end - start)
        if end - start >= LONG_RUN:
            top, bottom = waiting.get((start, end, coverage), (y, y))
            if bottom != y:
                brush.fill(image, (start, top, end, bottom))
                top = y
            waiting[start, end, coverage] = top, y + 1
        elif brush.alpha == 255:
            for x in range(start, end):
                pixels[x, y] = tuple(brush.channels)
        elif brush.alpha:
            (red, green, blue), remains = brush.channels, brush.remains
            for x in range(start, end):
                r, g, b = pixels[x, y]
                pixels[x, y] = red + remains[r], green + remains[g], blue + remains[b]
    flush()


SAMPLES = 6  # The coverage of a whole pixel in ClearType text.


@lru_cache(13)
def _contrast_tables(contrast: int) -> tuple[bytes, bytes]:
    """The values between which ClearType blends for a text contrast, and the way back."""
    power = 1 + contrast / 10
    return tuple(
        bytes(int(255 * (value / 255) ** exponent + 0.5) for value in range(256)) for exponent in (power, 1 / power)
    )


def paint_channels(image: Image.Image, spans: Iterable[tuple[int, int, int, bytes]], color: int, contrast: int) -> None:
    """Blend a colour into an RGB picture as ClearType text, whose spans have a coverage for each channel.

    The colour and the picture are raised to a power before they are mixed,
    alpha included, so a translucent colour is not the mean of both even where
    it covers whole pixels.
    """
    alpha, *channels = color.to_bytes(4)
    forth, back = _contrast_tables(contrast)
    pixels, full = image.load(), bytes((SAMPLES,) * 3)
    mixed: dict[tuple[int, int, int], int] = {}

    def mix(channel: int, coverage: int, under: int) -> int:
        key = channel, coverage, under
        if key not in mixed:
            start = forth[under]
            value = (forth[channel] - start) * alpha * coverage / (255 * SAMPLES) + start
            mixed[key] = back[int(value + 0.5)] if coverage else under
        return mixed[key]

    for y, start, end, coverage in spans:
        charge_painting(end - start)
        if alpha == 255 and coverage == full:
            image.paste(tuple(channels), (start, y, end, y + 1))
            continue
        for x in range(start, end):
            pixels[x, y] = tuple(map(mix, channels, coverage, pixels[x, y]))
