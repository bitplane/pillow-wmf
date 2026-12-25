"""Smaller bitmaps for pixels as large as those of the target, which GDI stretches back to about the same."""

from collections.abc import Iterator
from dataclasses import dataclass
from math import ceil
from struct import pack, unpack

from PIL import Image, ImageChops, ImageFilter, ImageStat

from ..bitmap import RGBBitmap
from ..halftone import classify_content
from ..objects import BitmapData
from .areas import Box
from .dual_bitmaps import Rows, color_bitmap, masked_bitmaps, straight

# How many target pixels a stored one may stand for in each direction.
REDUCTIONS = 16, 12, 8, 6, 5, 4, 3, 2, 1.5, 1.25
EDGE = 4  # How many pixels at each edge may be drawn apart from the opaque ones between them.
NEARLY = 252  # GDI+ takes a little less for all.
FINE = 10  # Pixels for each stored one, from which those have 24 bits.
SMALL = 1024  # Pixels, of which fewer are kept as they are.
# How far stretched pixels may be from those that they stand for: on average, and all but some of them.
AVERAGE, MOST, SHARE = 2, 10, 0.03
# A loss that can be seen in as many pixels may only be a part of all that differs from an even colour.
DETAIL, SEEN, PART = 4, 32, 0.25


def color_image(rows: Rows, *, image: bool) -> Image.Image:
    """The colours of pixels, premultiplied except for those of an image."""
    if not image:
        rows = [tuple(map(straight, row)) for row in rows]
    size = len(rows[0]), len(rows)
    return Image.frombytes("RGB", size, b"".join(pack(f"<{size[0]}I", *row) for row in rows), "raw", "BGRX")


def reduced(colors: Image.Image, shown: Image.Image | None = None) -> Image.Image | None:
    """The fewest pixels that look the same once stretched, None if those are too many.

    What is not ``shown`` may have any colour.
    """
    if shown is not None:
        colors = colors.copy()
        colors.putalpha(shown)
    result, wanted = None, colors.convert("RGB")
    size = colors.size
    for axes in ((0, 1), (0,), (1,)):  # Both, and then more in only one.
        for reduction in REDUCTIONS:
            fewer = tuple(
                min(size[axis], ceil(length / reduction)) if axis in axes else size[axis]
                for axis, length in enumerate(colors.size)
            )
            if fewer == size:
                break
            small = colors.resize(fewer, Image.Resampling.BOX)
            if shown is not None:
                small = _filled(small)
            if _alike(_enlarged(small, colors.size), wanted, shown):
                size, result = fewer, small
                break
    return result


def _enlarged(small: Image.Image, size: tuple[int, int]) -> Image.Image:
    """About what GDI makes of an image. It repeats the pixels of small ones and of some with few colours."""
    content = classify_content(RGBBitmap(*small.size, small.tobytes()), 0, 0, *small.size)
    return small.resize(size, Image.Resampling.NEAREST if content.replicate else Image.Resampling.BILINEAR)


def _filled(small: Image.Image) -> Image.Image:
    """Give pixels that stand for nothing the colours beside them, which stretching blends with theirs."""
    beside = small.convert("RGBa").filter(ImageFilter.BoxBlur(1)).convert("RGBA").convert("RGB")
    return Image.composite(small.convert("RGB"), beside, small.getchannel("A").point(lambda level: 255 * (level > 0)))


def _alike(one: Image.Image, other: Image.Image, shown: Image.Image | None) -> bool:
    count = one.width * one.height if shown is None else shown.histogram()[255]
    difference = ImageChops.difference(one, other)
    if shown is not None:
        difference = Image.composite(difference, Image.new("RGB", one.size), shown)
    if max(high for _, high in difference.reduce(DETAIL).getextrema()) > SEEN:
        even = Image.new("RGB", other.size, tuple(map(round, ImageStat.Stat(other, shown).mean)))
        uneven = ImageStat.Stat(ImageChops.difference(other, even), shown).sum
        if sum(ImageStat.Stat(difference, shown).sum) > PART * sum(uneven):
            return False
    for band in difference.split():
        levels = band.histogram(shown)
        if sum(levels[MOST + 1 :]) > SHARE * count or sum(map(int.__mul__, levels, range(256))) > AVERAGE * count:
            return False
    return True


def smooth_bitmap(small: Image.Image) -> BitmapData:
    """The colours of an image in 24 bits, as a dither would show once it is stretched."""
    width, height = small.size
    line = -(3 * width) % 4 + 3 * width
    header = pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0, 0, 0, 0, 0, 0)
    return BitmapData("dib", header + small.tobytes("raw", "BGR", line, -1))


@dataclass(frozen=True, slots=True)
class Pixels:
    """Pixels of the target, as bitmaps for GDI."""

    left: int
    top: int
    width: int
    height: int
    size: tuple[int, int]  # Of the colours, which GDI stretches.
    colors: BitmapData
    mask: BitmapData | None = None  # White for what is painted, unless that is all.
    beyond: bool = False  # Whether what the mask leaves out has colours, too, rather than white.
    alpha: int | None = None  # That of all, unless they are opaque.


def pixel_parts(rows: Rows, *, image: bool) -> Iterator[Pixels]:
    """Pixels without the empty ones around them, and apart from them those at the edges that are not opaque."""
    size = width, height = len(rows[0]), len(rows)
    alphas = Image.frombytes("L", size, bytes(pixel >> 24 for row in rows for pixel in row))
    low, high = alphas.getextrema()
    if image and high - low < 4 and low < NEARLY:
        yield Pixels(0, 0, width, height, *_stretched(rows, image), alpha=high)
        return
    if (box := alphas.getbbox()) is None:
        return
    solid = alphas.point(lambda alpha: 255 * (alpha >= (NEARLY if image else 255)))
    core = _core(solid, box)
    if core is None:
        yield _masked(rows, alphas, box, image)
        return
    left, top, right, bottom = core
    yield Pixels(
        left, top, right - left, bottom - top, *_stretched([row[left:right] for row in rows[top:bottom]], image)
    )
    for part in (
        (box[0], box[1], box[2], top),
        (box[0], bottom, box[2], box[3]),
        (box[0], top, left, bottom),
        (right, top, box[2], bottom),
    ):
        if part[0] < part[2] and part[1] < part[3] and (inner := alphas.crop(part).getbbox()):
            x, y = part[:2]
            yield _masked(rows, alphas, (x + inner[0], y + inner[1], x + inner[2], y + inner[3]), image)


def _core(solid: Image.Image, box: Box) -> Box | None:
    """The opaque rectangle that is left without a few pixels at the edges, None if there is none."""
    left, top, right, bottom = box
    for _ in range(EDGE + 1):
        if right - left < 1 or bottom - top < 1:
            return None
        if solid.crop((left, top, right, bottom)).getextrema()[0]:
            return left, top, right, bottom
        sides = (left, top, left + 1, bottom), (left, top, right, top + 1)
        ends = (right - 1, top, right, bottom), (left, bottom - 1, right, bottom)
        first = [_mostly_clear(solid.crop(side)) for side in sides]
        last = [_mostly_clear(solid.crop(side)) for side in ends]
        if not any(first + last):
            return None
        left, top, right, bottom = left + first[0], top + first[1], right - last[0], bottom - last[1]
    return None


def _mostly_clear(solid: Image.Image) -> bool:
    return solid.histogram()[0] * 2 > solid.width * solid.height


def _masked(rows: Rows, alphas: Image.Image, box: Box, image: bool) -> Pixels:
    left, top, right, bottom = box
    rows = [row[left:right] for row in rows[top:bottom]]
    size = right - left, bottom - top
    mask, colors = masked_bitmaps(rows, image=image, start=(left % 16, top % 16), compact=True)
    smooth = _reduced_bitmap(rows, alphas.crop(box).point(lambda alpha: 255 * (alpha > 0)), image)
    if smooth and 2 * len(smooth[1].data) < len(colors.data):
        return Pixels(left, top, *size, *smooth, mask, beyond=True)
    return Pixels(left, top, *size, size, colors, mask)


def _stretched(rows: Rows, image: bool) -> tuple[tuple[int, int], BitmapData]:
    colors = color_bitmap(rows, image=image, compact=True)
    smooth = _reduced_bitmap(rows, None, image)
    if smooth and len(smooth[1].data) < len(colors.data):
        return smooth
    return (len(rows[0]), len(rows)), colors


def _reduced_bitmap(rows: Rows, shown: Image.Image | None, image: bool) -> tuple[tuple[int, int], BitmapData] | None:
    if len(rows) * len(rows[0]) < SMALL:
        return None
    small = reduced(color_image(rows, image=image), shown)
    if small is None:
        return None
    if shown is not None and small.width * small.height * FINE > len(rows) * len(rows[0]):
        # No dither shows among so many details. White is only white with 16 bits if it is not copied.
        width, data = small.width, small.tobytes("raw", "BGRX")
        pixels = unpack(f"<{len(data) // 4}I", data)
        return small.size, color_bitmap([pixels[at : at + width] for at in range(0, len(pixels), width)], image=True)
    return small.size, smooth_bitmap(small)
