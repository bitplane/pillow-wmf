"""Weighted sums of whole rows of pixels, exact in the 32-bit integers of Pillow's ``I`` images.

Pillow takes a while to start, so short rows are quicker pixel by pixel.
"""

from array import array
from collections.abc import Iterable, Sequence
from functools import reduce
from itertools import batched, chain
from operator import add

from PIL import Image, ImageChops, ImageMath

ROWS = 64  # That are added at a time, to need little memory for very many.


def _weights(terms: Iterable[int], width: int, height: int, size: tuple[int, int]) -> Image.Image:
    """An image of weights, enlarged to ``size``."""
    weights = Image.frombytes("I", (width, height), array("i", terms).tobytes())
    return weights.resize(size, Image.Resampling.NEAREST)


def _added(images: Sequence[Image.Image]) -> Image.Image:
    names = {f"image{index}": image for index, image in enumerate(images)}
    return ImageMath.lambda_eval(lambda known: reduce(add, map(known.get, names)), **names)


def _total(rows: bytes, weights: Image.Image) -> Image.Image:
    """The sum of ``rows``, one after the other, each byte times its weight."""
    width, height = weights.size
    image = Image.frombytes("L", (width, height), rows)
    image = ImageMath.lambda_eval(lambda known: known["rows"] * known["weights"], rows=image, weights=weights)
    single = []
    while height > 1:
        # The lower half is added to the upper one. That leaves the last of an odd number.
        if height % 2:
            single.append(image.crop((0, height - 1, width, height)))
        height //= 2
        image = _added([image.crop((0, top, width, top + height)) for top in (0, height)])
    return _added([image, *single]) if single else image


def weighted(rows: Sequence[bytes], weights: Sequence[int]) -> Image.Image:
    """The sum of the rows, each times its weight."""
    width, total = len(rows[0]), []
    for some, terms in zip(batched(rows, ROWS), batched(weights, ROWS), strict=True):
        part = _total(b"".join(some), _weights(terms, 1, len(terms), (width, len(terms))))
        total = [_added([*total, part])] if total else [part]
    return total[0]


def blended(totals: Sequence[Image.Image], weights: Sequence[int]) -> Image.Image:
    """The sum of rows that are sums already, each times its weight."""
    return _added([row.point(lambda value, by=by: value * by + 0) for row, by in zip(totals, weights, strict=True)])


class PixelWeights:
    """The weights of each pixel of a row, one for every term of a sum, which its four channels share."""

    def __init__(self, terms: Sequence[Sequence[int]]):
        """``terms`` holds a row of weights for each term."""
        width, height = len(terms[0]), len(terms)
        self._weights = _weights(chain.from_iterable(terms), width, height, (4 * width, height))

    def total(self, rows: bytes, begin: int = 0) -> Image.Image:
        """The sum of ``rows``, one after the other, each pixel times its weight. They start at the pixel ``begin``."""
        weights, height = self._weights, self._weights.height
        width = len(rows) // height
        if width != weights.width:
            weights = weights.crop((4 * begin, 0, 4 * begin + width, height))
        return _total(rows, weights)


def shifted(total: Image.Image, bits: int, bias: float = 0.5) -> bytes:
    """A sum over a power of two as bytes: halves rounded up, and what a byte cannot hold cut off."""
    scale = 1 / (1 << bits)
    # The fraction is dropped towards zero, where negative values end up anyway.
    return total.point(lambda value: value * scale + bias).convert("L").tobytes()


def within_alpha(pixels: bytes) -> bytes:
    """Pixels with no colour above their alpha."""
    alphas = pixels[3::4]
    if alphas.count(255) == len(alphas):
        return pixels
    *colors, alpha = Image.frombytes("RGBA", (len(alphas), 1), pixels).split()
    return Image.merge("RGBA", [*(ImageChops.darker(color, alpha) for color in colors), alpha]).tobytes()
