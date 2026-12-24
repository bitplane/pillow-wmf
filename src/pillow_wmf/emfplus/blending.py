"""How GDI+ draws a solid colour on a bitmap.

Colours have their alpha multiplied in first, and are then reduced by the
coverage. Any brush is reduced with ``covered`` in the same way. How the result
combines with the picture is in ``compositing``; here are ways to do that to
whole runs of pixels.
"""

from collections.abc import Iterable
from functools import cached_property, lru_cache, partial

from PIL import Image, ImageChops

from ..budget import charge_bitmap_work, charge_painting
from .antialias import Coverage, Grid
from .compositing import OPAQUE, SOURCE_OVER, Compositing, divide_255

type Premultiplied = tuple[int, int, int, int]  # Alpha, red, green, blue.

SPAN = 8  # What a run counts as besides its pixels.
CHANNELS_WORK = 80  # Of a pixel of ClearType text.
LONG_RUN = 16  # From this many pixels on, Pillow blends a run faster than a loop.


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


def blend_run(image: Image.Image, x: int, y: int, pixels: bytes, compositing: Compositing = SOURCE_OVER) -> bool:
    """Blend premultiplied BGRA pixels into an opaque RGB picture, if that is simple.

    Returns False without any change if it is not: where a colour is above its
    alpha, which can carry into another channel, and for translucent pixels
    that do not go over the picture without gamma correction.
    """
    count, alphas = len(pixels) // 4, pixels[3::4]
    size, box = (count, 1), (x, y, x + count, y + 1)
    added = Image.frombytes("RGB", size, pixels, "raw", "BGRX")
    if alphas.count(OPAQUE) != count:
        if compositing != SOURCE_OVER:
            return False
        alpha = Image.frombytes("L", size, alphas)
        if any(ImageChops.subtract(channel, alpha).getbbox() for channel in added.split()):
            return False
        # Pasting black leaves what the alpha does, rounded as GDI+ rounds it.
        under = image.crop(box)
        under.paste((0, 0, 0), mask=alpha)
        added = ImageChops.add(added, under)
    image.paste(added, box)
    return True


RAMP = bytes(range(256)) + bytes(256)


@lru_cache(256)
def _remaining(alpha: int) -> bytes:
    """By value, what a colour with an alpha leaves of the one under it."""
    return bytes(divide_255(value * (OPAQUE - alpha)) for value in range(256))


@lru_cache(256)
def tables(color: Premultiplied, compositing: Compositing) -> tuple[bytes, bytes, bytes]:
    """By value, what the red, green and blue of an opaque pixel become under a colour."""
    alpha, red, green, blue = color
    if compositing == SOURCE_OVER and max(red, green, blue) <= alpha:
        # No sum is above 255, so each channel is on its own.
        return tuple(_remaining(alpha).translate(RAMP[channel : channel + 256]) for channel in (red, green, blue))
    pixel = bytes((blue, green, red, alpha))
    grays = [compositing.combined(pixel, bytes((value, value, value, OPAQUE))) for value in range(256)]
    return tuple(bytes(gray[channel] for gray in grays) for channel in (2, 1, 0))


class _Brush:
    """One colour at one coverage."""

    def __init__(self, color: Premultiplied, compositing: Compositing):
        self.alpha, *self.channels = color
        self.tables = tables(color, compositing)

    @cached_property
    def table(self) -> bytes:
        return b"".join(self.tables)

    def fill(self, image: Image.Image, box: tuple[int, int, int, int]) -> None:
        if self.alpha == 255:
            image.paste(tuple(self.channels), box)
        elif self.alpha:
            image.paste(image.crop(box).point(self.table), box)


def paint(
    image: Image.Image, spans: Iterable[Coverage], color: int, grid: Grid, compositing: Compositing = SOURCE_OVER
) -> None:
    """Blend a colour, 0xAARRGGBB, into an opaque RGB picture where spans cover it, in their order.

    The picture must stay opaque, which rules out copying a translucent pixel.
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
            brush = brushes[coverage] = _Brush(covered(whole, coverage, grid), compositing)
        if y < row or (y == row and start < column):
            flush()  # Another outline begins, which may cover the same pixels.
        row, column = y, end
        charge_painting(SPAN + end - start)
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
            red, green, blue = brush.tables
            for x in range(start, end):
                r, g, b = pixels[x, y]
                pixels[x, y] = red[r], green[g], blue[b]
    flush()


SAMPLES = 6  # The coverage of a whole pixel in ClearType text.


@lru_cache(13)
def _contrast_tables(contrast: int) -> tuple[bytes, bytes]:
    """The values between which ClearType blends for a text contrast, and the way back."""
    power = 1 + contrast / 10
    return tuple(
        bytes(int(255 * (value / 255) ** exponent + 0.5) for value in range(256)) for exponent in (power, 1 / power)
    )


@lru_cache(65536)
def mixed_channel(contrast: int, alpha: int, channel: int, coverage: int, under: int) -> int:
    """One channel of an opaque pixel under ClearType text, which covers it by so many of ``SAMPLES``."""
    if not coverage:
        return under
    forth, back = _contrast_tables(contrast)
    start = forth[under]
    value = (forth[channel] - start) * alpha * coverage / (255 * SAMPLES) + start
    return back[int(value + 0.5)]


def paint_channels(image: Image.Image, spans: Iterable[tuple[int, int, int, bytes]], color: int, contrast: int) -> None:
    """Blend a colour into an RGB picture as ClearType text, whose spans have a coverage for each channel.

    The colour and the picture are raised to a power before they are mixed,
    alpha included, so a translucent colour is not the mean of both even where
    it covers whole pixels.
    """
    alpha, *channels = color.to_bytes(4)
    pixels, full = image.load(), bytes((SAMPLES,) * 3)
    mix = partial(mixed_channel, contrast, alpha)

    for y, start, end, coverage in spans:
        charge_painting(end - start)
        charge_bitmap_work(CHANNELS_WORK * (end - start))
        if alpha == 255 and coverage == full:
            image.paste(tuple(channels), (start, y, end, y + 1))
            continue
        for x in range(start, end):
            pixels[x, y] = tuple(map(mix, channels, coverage, pixels[x, y]))
