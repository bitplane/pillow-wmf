"""The bitmaps that GDI+ gives to GDI for what is no single colour."""

from functools import lru_cache
from struct import pack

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
    return all(pixel >= 0xFF000000 for row in rows for pixel in row)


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
    return int.from_bytes(over(multiplied(color).to_bytes(4, "little"), b"\xff" * 4), "little")


def on_screen(pixel: int, empty: int = 0) -> int:
    """What a window keeps of a premultiplied pixel that is copied to it, ``empty`` for one without a colour.

    A window has no opacity, so that the colour is as on black.
    """
    return 0xFF000000 | pixel if pixel >> 24 else empty


def over_paper(pixel: int) -> int:
    """A premultiplied pixel on white, which makes it opaque."""
    return int.from_bytes(over(pixel.to_bytes(4, "little"), b"\xff" * 4), "little")


def _color(pixel: int) -> int:
    return pixel & WHITE


def color_bitmap(rows: Rows, *, image: bool = False, compact: bool = False, exact: bool = False) -> BitmapData:
    """The colours of pixels, with a palette if there are few of them, and as runs if those are smaller.

    With ``exact`` many colours are kept as they are.
    """
    color = _color if image else straight
    return _bitmap([[color(pixel) for pixel in row] for row in rows], image, compact, exact)


def masked_bitmaps(
    rows: Rows,
    *,
    image: bool = False,
    start: tuple[int, int] = (0, 0),
    compact: bool = False,
    exact: bool = False,
) -> tuple[BitmapData, BitmapData]:
    """Where to paint pixels that are not opaque, in white, and their colours, with white where not to.

    The dither begins at its column and row ``start``. With ``exact`` many colours are kept as they are.
    """
    column, line = start
    painted = [
        [pixel >> 24 > limits[x % 16] or pixel >= 0xFF000000 for x, pixel in enumerate(row, column)]
        for limits, row in ((FINE_DITHER[y % 16], row) for y, row in enumerate(rows, line))
    ]
    color = _color if image else straight
    colors = [
        [color(pixel) if kept else WHITE for pixel, kept in zip(row, places, strict=True)]
        for row, places in zip(rows, painted, strict=True)
    ]
    return _dib(painted, 1, MASK_COLORS, 0, compact), _bitmap(colors, image, compact, exact)


def _bitmap(rows: list[list[int]], image: bool, compact: bool, exact: bool) -> BitmapData:
    palette = dict.fromkeys((BLACK, WHITE)) | dict.fromkeys(color for row in rows for color in row)
    if len(palette) > 256 and exact:
        return _dib(rows, 24, b"", 0)
    if len(palette) > 256:
        first = (3 - len(rows)) % 4 if image else 0  # The dither of an image is counted from its last row.
        return _dib(
            [
                [_color16(color, limits[x % 4]) for x, color in enumerate(row)]
                for limits, row in ((COLOR_DITHER[(y + first) % 4], row) for y, row in enumerate(rows))
            ],
            16,
            b"",
            0,
        )
    places = {color: index for index, color in enumerate(palette)}
    depth = next(bits for bits in (1, 4, 8) if len(palette) <= 1 << bits)
    indices = [[places[color] for color in row] for row in rows]
    return _dib(indices, depth, pack(f"<{len(palette)}I", *palette), len(palette), compact)


def _color16(color: int, limit: int) -> int:
    """Five bits of each channel, rounded up if the rest is more than the limit."""
    red, green, blue = (min((color >> shift & 0xFF) + 7 - limit >> 3, 31) for shift in (16, 8, 0))
    return red << 10 | green << 5 | blue


def _dib(rows: list[list[int]], depth: int, palette: bytes, used: int, compact: bool = False) -> BitmapData:
    width = len(rows[0])
    header = pack("<IiiHHIIiiII", 40, width, len(rows), 1, depth, 0, 0, 0, 0, used, 0)
    size = (width * depth + 31) // 32 * 4
    if compact and depth <= 8:
        runs = max(depth, 4)
        whole = palette.ljust(4 << runs, b"\0")
        if data := encode_rle(rows[::-1], runs, size * len(rows) + len(palette) - len(whole)):
            header = pack("<IiiHHIIiiII", 40, width, len(rows), 1, runs, RLE[runs], len(data), 0, 0, 0, 0)
            return BitmapData("dib", header + whole + data)
    return BitmapData("dib", header + palette + b"".join(_packed(row, depth).ljust(size, b"\0") for row in rows[::-1]))


def _packed(row: list[int], depth: int) -> bytes:
    if depth == 16:
        return pack(f"<{len(row)}H", *row)
    if depth == 24:
        return b"".join(color.to_bytes(3, "little") for color in row)
    count = 8 // depth
    row = [*row, *[0] * (-len(row) % count)]
    parts = (row[start::count] for start in range(count))
    shifts = range(8 - depth, -1, -depth)
    return bytes(
        sum(index << shift for index, shift in zip(pixels, shifts, strict=True)) for pixels in zip(*parts, strict=True)
    )
