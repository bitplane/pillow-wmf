"""The bitmaps that GDI+ gives to GDI for what is no single colour."""

from collections.abc import Callable, Iterable, Sequence
from functools import lru_cache
from itertools import chain
from operator import or_
from struct import pack

from PIL import Image, ImageChops

from ..dib_rle import encode_rle
from ..objects import BitmapData
from .compositing import over, premultiplied
from .pixels import unpremultiplied

# How many levels of alpha leave a pixel white, in a square of 8 by 8 that repeats, from below.
DITHER = (
    bytes((0, 32, 8, 40, 2, 34, 10, 42)),
    bytes((48, 16, 56, 24, 50, 18, 58, 26)),
    bytes((12, 44, 4, 36, 14, 46, 6, 38)),
    bytes((60, 28, 52, 20, 62, 30, 54, 22)),
    bytes((3, 35, 11, 43, 1, 33, 9, 41)),
    bytes((51, 19, 59, 27, 49, 17, 57, 25)),
    bytes((15, 47, 7, 39, 13, 45, 5, 37)),
    bytes((63, 31, 55, 23, 61, 29, 53, 21)),
)
# The same for each level of the alpha of a bitmap, in a square of 16 by 16 from the top.
FINE_DITHER = tuple(
    tuple(4 * DITHER[y % 8][x % 8] + ((0, 2), (3, 1))[y // 8][x // 8] for x in range(16)) for y in range(16)
)
COLOR_DITHER = (6, 2, 7, 3), (1, 5, 0, 4), (7, 3, 6, 2), (0, 4, 1, 5)
WHITE, BLACK = 0xFFFFFF, 0
RLE = {4: 2, 8: 1}
MASK_COLORS = pack("<2I", BLACK, WHITE)

type Rows = list[tuple[int, ...]]  # 0xAARRGGBB pixels from the top, premultiplied except for those of an image.


def opaque(rows: Rows) -> bool:
    return all(min(row, default=0xFF000000) >= 0xFF000000 for row in rows)


@lru_cache(maxsize=65536)
def straight(pixel: int) -> int:
    blue, green, red, _ = unpremultiplied(pixel.to_bytes(4, "little"))
    return red << 16 | green << 8 | blue


@lru_cache(maxsize=65536)
def multiplied(color: int) -> int:
    """A colour with its alpha multiplied in."""
    return int.from_bytes(premultiplied(color.to_bytes(4, "little")), "little")


@lru_cache(maxsize=65536)
def on_paper(color: int) -> int:
    """A colour on white, which makes it opaque."""
    return over_paper(multiplied(color))


def on_screen(pixel: int, empty: int = 0) -> int:
    """What a window keeps of a premultiplied pixel that is copied to it, ``empty`` for one without a colour.

    A window has no opacity, so that the colour is as on black.
    """
    return 0xFF000000 | pixel if pixel >> 24 else empty


def over_paper(pixel: int) -> int:
    """A premultiplied pixel on white, which makes it opaque."""
    return int.from_bytes(over(pixel.to_bytes(4, "little"), b"\xff" * 4), "little")


def in_rows(data: bytes, width: int) -> list[bytes]:
    return [data[at : at + width] for at in range(0, len(data), width)]


def mapped(function: Callable[[int], int], rows: Rows) -> Rows:
    """The rows with the result of the function for each pixel, which it is called for once."""
    results = {pixel: function(pixel) for pixel in _different(rows)}
    return [tuple(map(results.__getitem__, row)) for row in rows]


def _different(rows: Rows) -> dict[int, None]:
    return dict.fromkeys(chain.from_iterable(rows))


def colors_of(rows: Rows, *, image: bool = False) -> Rows:
    """The colours of pixels without their alpha, which is multiplied in except for those of an image."""
    if image or opaque(rows):
        return [tuple(map(WHITE.__and__, row)) for row in rows]
    return mapped(straight, rows)


def as_bytes(rows: Rows) -> bytes:
    return b"".join(pack(f"<{len(row)}I", *row) for row in rows)


def rgb_image(rows: Rows) -> Image.Image:
    return Image.frombytes("RGB", (len(rows[0]), len(rows)), as_bytes(rows), "raw", "BGRX")


def alpha_image(rows: Rows) -> Image.Image:
    return Image.frombytes("L", (len(rows[0]), len(rows)), as_bytes(rows)[3::4])


def _repeated(levels: Sequence[Sequence[int]], size: tuple[int, int], start: tuple[int, int]) -> Image.Image:
    """A square of levels again and again, which begins at its column and row ``start``."""
    (width, height), (column, line), count = size, start, len(levels)
    lines = [
        (bytes(row[(column + x) % count] for x in range(count)) * (width // count + 1))[:width]
        for row in (levels[(line + y) % count] for y in range(min(count, height)))
    ]
    return Image.frombytes("L", size, b"".join(lines[y % count] for y in range(height)))


def color_bitmap(rows: Rows, *, image: bool = False, compact: bool = False, exact: bool = False) -> BitmapData:
    """The colours of pixels, with a palette if there are few of them.

    It is written in runs with ``compact`` if those are smaller. With ``exact`` many colours are kept as they are.
    """
    return bitmap_of(colors_of(rows, image=image), image=image, compact=compact, exact=exact)


def masked_bitmaps(
    rows: Rows,
    *,
    image: bool = False,
    start: tuple[int, int] = (0, 0),
    compact: bool = False,
    exact: bool = False,
) -> tuple[BitmapData, BitmapData]:
    """Where to paint pixels that are not opaque, in white, and their colours, with white where not to.

    The dither begins at its column and row ``start``. The rest is as for ``color_bitmap``.
    """
    colors, alphas = colors_of(rows, image=image), alpha_image(rows)
    return masks_of(colors, alphas, image=image, start=start, compact=compact, exact=exact)


def masks_of(
    rows: Rows,
    alphas: Image.Image,
    *,
    image: bool,
    start: tuple[int, int] = (0, 0),
    compact: bool = False,
    exact: bool = False,
) -> tuple[BitmapData, BitmapData]:
    """``masked_bitmaps`` of what ``colors_of`` and ``alpha_image`` return."""
    above = ImageChops.subtract(alphas, _repeated(FINE_DITHER, alphas.size, start)).point(lambda level: level > 0)
    painted = in_rows(ImageChops.lighter(above, alphas.point(lambda alpha: alpha == 0xFF)).tobytes(), alphas.width)
    colors = [
        tuple(map(or_, row, map((WHITE, 0).__getitem__, places))) if 0 in places else row
        for row, places in zip(rows, painted, strict=True)
    ]
    return _indexed(painted, 1, MASK_COLORS, 0, compact), bitmap_of(colors, image=image, compact=compact, exact=exact)


def bitmap_of(rows: Rows, *, image: bool, compact: bool = False, exact: bool = False) -> BitmapData:
    """``color_bitmap`` of what ``colors_of`` returns."""
    width, palette = len(rows[0]), dict.fromkeys((BLACK, WHITE)) | _different(rows)
    if len(palette) > 256 and exact:
        return exact_bitmap(rgb_image(rows))
    if len(palette) > 256:
        first = (3 - len(rows)) % 4 if image else 0  # The dither of an image is counted from its last row.
        return _dib(in_rows(_dithered(rgb_image(rows), first), 2 * width), width, 16)
    places = {color: index for index, color in enumerate(palette)}
    depth = next(bits for bits in (1, 4, 8) if len(palette) <= 1 << bits)
    indices = [bytes(map(places.__getitem__, row)) for row in rows]
    return _indexed(indices, depth, pack(f"<{len(palette)}I", *palette), len(palette), compact)


def exact_bitmap(image: Image.Image) -> BitmapData:
    """The colours of an image in 24 bits, or in 32 with their alpha, which is multiplied in."""
    count, order = (3, "BGR") if image.mode == "RGB" else (4, "BGRa")
    return _dib(in_rows(image.tobytes("raw", order), count * image.width), image.width, 8 * count)


def halftone_bitmap(rows: Iterable[Iterable[int]], level: int, start: int) -> BitmapData:
    """A pattern that is black in as many of its 64 pixels as a level has. The ``rows`` of the dither are from below."""
    bits = [sum((row[(x + start) % 8] >= level) << 7 - x for x in range(8)) for row in rows]
    return pattern_bitmap(reversed(bits), (BLACK, WHITE))


def pattern_bitmap(rows: Iterable[int], colors: Iterable[int]) -> BitmapData:
    """A square of 8 by 8 pixels of two colours, with the bits of each row from the top."""
    return _dib([bytes((row,)) for row in rows], 8, 1, pack("<2I", *colors))


def _dithered(colors: Image.Image, first: int) -> bytes:
    """Five bits of each channel, rounded up if the rest is more than the limit in the dither from row ``first``."""
    raised = _repeated([[7 - limit for limit in row] for row in COLOR_DITHER], colors.size, (0, first))
    red, green, blue = (ImageChops.add(channel, raised) for channel in colors.split())
    high = ImageChops.add(red.point(lambda level: level >> 3 << 2), green.point(lambda level: level >> 6))
    low = ImageChops.add(green.point(lambda level: (level >> 3 & 7) << 5), blue.point(lambda level: level >> 3))
    return Image.merge("LA", (low, high)).tobytes()


def _indexed(rows: list[bytes], depth: int, palette: bytes, used: int, compact: bool) -> BitmapData:
    """A bitmap of indices of colours, one in each byte of the rows."""
    width = len(rows[0])
    if compact:
        runs = max(depth, 4)
        whole = palette.ljust(4 << runs, b"\0")
        size = (width * depth + 31) // 32 * 4
        if data := encode_rle(rows[::-1], runs, size * len(rows) + len(palette) - len(whole)):
            header = pack("<IiiHHIIiiII", 40, width, len(rows), 1, runs, RLE[runs], len(data), 0, 0, 0, 0)
            return BitmapData("dib", header + whole + data)
    return _dib([_packed(row, depth) for row in rows], width, depth, palette, used)


def _dib(rows: list[bytes], width: int, depth: int, palette: bytes = b"", used: int = 0) -> BitmapData:
    header = pack("<IiiHHIIiiII", 40, width, len(rows), 1, depth, 0, 0, 0, 0, used, 0)
    size = (width * depth + 31) // 32 * 4
    return BitmapData("dib", header + palette + b"".join(row.ljust(size, b"\0") for row in rows[::-1]))


def _packed(indices: bytes, depth: int) -> bytes:
    if depth == 8:
        return indices
    digits = indices.hex()[1::2]  # One for each index.
    if depth == 4:
        return bytes.fromhex(digits + "0" * (len(digits) % 2))
    count = -(-len(digits) // 8)
    return int(digits.ljust(8 * count, "0"), 2).to_bytes(count)
