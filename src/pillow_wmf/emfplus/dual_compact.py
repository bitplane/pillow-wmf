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
from .dual_bitmaps import Rows, alpha_image, bitmap_of, color_bitmap, colors_of, mapped, masks_of, multiplied, rgb_image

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


def reduced(colors: Image.Image, shown: Image.Image | None = None, *, repeated: bool = False) -> Image.Image | None:
    """The fewest pixels that look the same once stretched, None if those are too many.

    What is not ``shown`` may have any colour. AlphaBlend only has its pixels ``repeated``: for that, the colours of
    an image in mode RGBa have their alpha multiplied in, which has to look the same, too.
    """
    if shown is not None:
        colors = colors.copy()
        colors.putalpha(shown)
    result, wanted = None, _seen(colors)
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
            if all(
                _alike(_enlarged(one, colors.size, repeated), other, shown)
                for one, other in zip(_seen(small), wanted, strict=True)
            ):
                size, result = fewer, small
                break
    return result


def _seen(image: Image.Image) -> list[Image.Image]:
    """The colours, and apart from them the alpha that is multiplied into them."""
    if image.mode != "RGBa":
        return [image.convert("RGB")]
    red, green, blue, alpha = image.split()
    return [Image.merge("RGB", (red, green, blue)), Image.merge("RGB", (alpha, alpha, alpha))]


def _enlarged(small: Image.Image, size: tuple[int, int], repeated: bool) -> Image.Image:
    """About what GDI makes of an image. It repeats the pixels of small ones and of some with few colours."""
    if repeated:
        return small.resize(size, Image.Resampling.NEAREST)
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
    blended: bool = False  # Whether AlphaBlend draws them, by the alpha of all or else of each.
    alpha: int | None = None  # That of all.


def half_transparent(alphas: Image.Image) -> bool:
    """Whether that is much of what is painted, and not only smoothed edges."""
    levels = alphas.histogram()
    return sum(levels[4:NEARLY]) * 4 > sum(levels[NEARLY:])


def blended(rows: Rows, place: tuple[int, int], *, image: bool) -> tuple[tuple[int, int], BitmapData, int | None]:
    """Pixels for AlphaBlend, no more than those of their place: the size, the bitmap, and the alpha if all have one."""
    size = len(rows[0]), len(rows)
    low, high = alpha_image(rows).getextrema()
    fewer = tuple(map(min, size, place))
    if high - low < 4:
        rows = colors_of(rows, image=image)
        colors, small = bitmap_of(rows, image=image), rgb_image(rows)
    else:
        colors, small = None, _multiplied_image(mapped(multiplied, rows) if image else rows)
    if fewer != size:
        small, size, colors = small.resize(fewer, Image.Resampling.BOX), fewer, None
    if size[0] * size[1] >= SMALL:
        less = reduced(small, repeated=True)
        if less is not None and (colors is None or 3 * less.width * less.height < len(colors.data)):
            small, size, colors = less, less.size, None
    if small.mode == "RGB":
        return size, colors or smooth_bitmap(small), high
    header = pack("<IiiHHIIiiII", 40, *size, 1, 32, 0, 0, 0, 0, 0, 0)
    return size, BitmapData("dib", header + small.tobytes("raw", "BGRa", 0, -1)), None


def _multiplied_image(rows: Rows) -> Image.Image:
    size = len(rows[0]), len(rows)
    return Image.frombytes("RGBa", size, b"".join(pack(f"<{size[0]}I", *row) for row in rows), "raw", "BGRa")


def pixel_parts(rows: Rows, *, image: bool) -> Iterator[Pixels]:
    """Pixels without the empty ones around them, and apart from them those at the edges that are not opaque."""
    alphas = alpha_image(rows)
    if (box := alphas.getbbox()) is None:
        return
    if half_transparent(alphas):
        left, top, right, bottom = box
        place = right - left, bottom - top
        size, colors, alpha = blended([row[left:right] for row in rows[top:bottom]], place, image=image)
        yield Pixels(left, top, *place, size, colors, blended=True, alpha=alpha)
        return
    rows = colors_of(rows, image=image)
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
    alphas = alphas.crop(box)
    mask, colors = masks_of(rows, alphas, image=image, start=(left % 16, top % 16), compact=True)
    smooth = _reduced_bitmap(rows, alphas.point(lambda alpha: 255 * (alpha > 0)))
    if smooth and 2 * len(smooth[1].data) < len(colors.data):
        return Pixels(left, top, *size, *smooth, mask, beyond=True)
    return Pixels(left, top, *size, size, colors, mask)


def _stretched(rows: Rows, image: bool) -> tuple[tuple[int, int], BitmapData]:
    colors = bitmap_of(rows, image=image, compact=True)
    smooth = _reduced_bitmap(rows, None)
    if smooth and len(smooth[1].data) < len(colors.data):
        return smooth
    return (len(rows[0]), len(rows)), colors


def _reduced_bitmap(rows: Rows, shown: Image.Image | None) -> tuple[tuple[int, int], BitmapData] | None:
    if len(rows) * len(rows[0]) < SMALL:
        return None
    small = reduced(rgb_image(rows), shown)
    if small is None:
        return None
    if shown is not None and small.width * small.height * FINE > len(rows) * len(rows[0]):
        # No dither shows among so many details. White is only white with 16 bits if it is not copied.
        width, data = small.width, small.tobytes("raw", "BGRX")
        pixels = unpack(f"<{len(data) // 4}I", data)
        return small.size, color_bitmap([pixels[at : at + width] for at in range(0, len(pixels), width)], image=True)
    return small.size, smooth_bitmap(small)
