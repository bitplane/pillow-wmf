"""AlphaBlend through the HALFTONE engine: BlendFlags bit 0 with a stretched source.

Colours are stretched as any HALFTONE copy, with a neutral colour adjustment.
A premultiplied source is divided by its alpha first, and its alpha channel is
never filtered: enlargements replicate it and reductions average it.
"""

from functools import cache

from PIL import Image

from .bitmap import RGBBitmap
from .blit import StretchAxis
from .halftone import ExpansionAxis, HalftoneExpansion

# 255 / alpha as a rounded-up 8.24 fraction; a transparent sample is black.
RECIPROCALS = (0, *((0xFF000000 + alpha - 1) // alpha for alpha in range(1, 256)))
# Constant blends weigh both sides by shares of 255 in 8.8 fixed point.
WHOLE = 255 << 8
# More clip rectangles than this leave the engine's output rectangle loose.
TIGHT_CLIP_RECTANGLES = 9


def unpremultiplied(bitmap: RGBBitmap, alpha: bytes) -> RGBBitmap:
    """Divide each sample by its alpha in 32-bit arithmetic, which wraps for channels above it."""
    pixels = bytearray(bitmap.pixels)
    for index, value in enumerate(alpha):
        if value != 255:
            reciprocal = RECIPROCALS[value]
            for i in range(3 * index, 3 * index + 3):
                pixels[i] = (pixels[i] * reciprocal + 0x800000 & 0xFFFFFFFF) >> 24
    return RGBBitmap(bitmap.width, bitmap.height, bytes(pixels))


def div255(value: int) -> int:
    """GDI's rounded division by 255."""
    return (value + 128 + ((value + 128) >> 8)) >> 8


def alpha_pixel(source, destination, source_alpha, constant):
    """AlphaBlend's source-over of one RGB pixel onto a 32-bit destination.

    This is the arithmetic of GDI's blend loops. A constant alone mixes
    each channel with one rounding. With per-pixel alpha a transparent
    sample leaves the destination, and an opaque one is copied or, under a
    partial constant, mixed with one rounding. Other samples are scaled by
    the constant, the destination by the remaining alpha, and the two are
    summed as packed BGR words, so a channel past 255 carries into the next.
    """
    if source_alpha is None:
        return tuple(div255(s * constant + d * (255 - constant)) for s, d in zip(source, destination, strict=True))
    if not source_alpha:
        return destination
    if source_alpha == 255:
        if constant == 255:
            return source
        return tuple(div255(s * constant + d * (255 - constant)) for s, d in zip(source, destination, strict=True))
    if constant != 255:
        source = tuple(div255(s * constant) for s in source)
        source_alpha = div255(source_alpha * constant)
    remaining = 255 - source_alpha
    total = sum(
        (s + div255(d * remaining)) << shift for s, d, shift in zip(source, destination, (16, 8, 0), strict=True)
    )
    return total >> 16 & 255, total >> 8 & 255, total & 255


# By alpha: 255 where a sample changes the destination, and where it is opaque.
_SHOWN, _OPAQUE = bytes((0, *(255,) * 255)), bytes((*(0,) * 255, 255))


@cache
def _scaled_by(constant: int) -> bytes:
    return bytes(div255(value * constant) for value in range(256))


def alpha_image(source: bytes, under: Image.Image, alpha: bytes | None, constant: int) -> Image.Image:
    """``alpha_pixel`` for every pixel of an RGB picture at once. ``under`` may be changed too.

    Pasting through a mask is Pillow's ``div255`` of both sides' shares.
    """
    size = under.size
    colors = Image.frombytes("RGB", size, source)
    if alpha is None:
        under.paste(colors, None, Image.new("L", size, constant))
        return under
    if constant != 255:
        table = _scaled_by(constant)
        source, opacity = source.translate(table), alpha.translate(table)
        added = Image.frombytes("RGB", size, source)
    else:
        added, opacity = colors, alpha
    dimmed = under.copy()
    dimmed.paste((0, 0, 0), None, Image.frombytes("L", size, opacity))
    # Added as numbers of 32 bits a pixel, a channel carries into the next one, and red into the unused byte.
    total = sum(int.from_bytes(image.tobytes("raw", "XRGB")) for image in (added, dimmed))
    result = Image.frombytes("RGB", size, total.to_bytes(4 * len(alpha)), "raw", "XRGB")
    if constant != 255 and 255 in alpha:
        mixed = under.copy()
        mixed.paste(colors, None, Image.new("L", size, constant))
        result.paste(mixed, None, Image.frombytes("L", size, alpha.translate(_OPAQUE)))
    if 0 in alpha:
        under.paste(result, None, Image.frombytes("L", size, alpha.translate(_SHOWN)))
        return under
    return result


def constant_blend(constant: int):
    """Mix by a constant alpha: two tables of truncated 8.8 products, summed and truncated."""
    share = (WHOLE * constant + 127) // 255
    source_table, destination_table = (
        tuple((level * weight + 127) // 255 for level in range(256)) for weight in (share, WHOLE - share)
    )

    def blend(source, destination, x, y):
        return tuple((source_table[s] + destination_table[d]) >> 8 for s, d in zip(source, destination, strict=True))

    return blend


def alpha_mix(source, destination, alpha):
    """Mix a sample that is not premultiplied: one rounding of a 16-bit alpha fraction."""
    if alpha == 255:
        return source
    weight = alpha * 257
    return tuple(d + ((s - d) * weight + 0x8000 >> 16) for s, d in zip(source, destination, strict=True))


def output_bounds(clip, surface, destination):
    """The rectangle the engine draws, whose low corner sets the phase of clipped alpha.

    It is the extent of the clip inside the destination, unless more than nine
    of the clip's rectangles meet the destination: then the engine uses the
    extent of the whole clip, cut to the destination.
    """
    left, top, right, bottom = destination
    rectangles = list(clip.within((0, 0, surface.width, surface.height)).rectangles())
    visible = [r for r in rectangles if r[0] < right and left < r[2] and r[1] < bottom and top < r[3]]
    if not visible:
        return None
    if len(visible) <= TIGHT_CLIP_RECTANGLES:
        rectangles = visible
    return (
        max(left, min(r[0] for r in rectangles)),
        max(top, min(r[1] for r in rectangles)),
        min(right, max(r[2] for r in rectangles)),
        min(bottom, max(r[3] for r in rectangles)),
    )


def _first_filtered_scan(source, destination, start):
    """The first source scan the colour reduction reads for output from ``start``.

    It also computes the output before ``start``, for sharpening.
    """
    if start < 2:
        return 0
    boundary = (start - 1) * source
    scan = (boundary - 1) // destination
    # A scan ending less than a filter step past the boundary adds nothing.
    return scan + (((scan + 1) * destination - boundary) * 8192 < source)


def alpha_scans(source, destination, start, stop, filtering, *, columns=False):
    """The source scans whose alpha is read at each output in ``start..stop``; none repeats the last.

    Both directions follow the replication runs. ``filtering`` is None when
    the colours are replicated too. Otherwise the colour filter ("fast" or
    "general") starts reading before the first output's own scan, when there
    are earlier ones, and the alpha reader starts from the same scan without
    allowing for that: clipping the low edges shifts alpha against colour.
    The fast filter also restarts the first column's run, so that alpha
    lags by the clipped part of that run.
    """

    def scan(index):
        return ((2 * index + 1) * source - 1) // (2 * destination)

    def run(index):
        # The scans whose own nearest output is ``index``.
        return (2 * index * source + destination) // (2 * destination)

    if source == destination:
        return [(index,) for index in range(start, stop)]
    if source > destination:
        shift = _first_filtered_scan(source, destination, start) - run(start) if filtering else 0
        return [tuple(range(run(i) + shift, run(i + 1) + shift)) for i in range(start, stop)]
    first, phase, shift = scan(start), 0, 0
    if filtering == "fast":
        shift = -min(2, first)
        if columns:
            phase = start - (2 * first * destination + source) // (2 * source)
    elif filtering:
        shift = max(0, ExpansionAxis(source, destination).first_scan(start) - 1) - first
    scans = [scan(index - phase) + shift for index in range(start, stop)]
    return [(s,) if i == 0 or s != scans[i - 1] else () for i, s in enumerate(scans)]


class HalftoneAlpha:
    """Alpha of each output pixel of one transfer, computed row by row from the top.

    Averages are running: each new sample is averaged with the result so far,
    rounding up. While columns are reduced but rows are not, every source row
    read is also averaged with the output row before it, starting from a
    transparent one.
    """

    def __init__(self, alpha: bytes, stride: int, origin, columns, rows, *, reduce_x: bool, reduce_y: bool):
        self.alpha, self.stride, self.origin = alpha, stride, origin
        self.columns, self.rows = columns, rows
        self.reduce_x, self.reduce_y = reduce_x, reduce_y

    def _read(self, y, previous):
        left, top = self.origin
        offset = (top + y) * self.stride + left
        result = bytearray()
        value = 255
        for index, scans in enumerate(self.columns):
            for position, x in enumerate(scans):
                sample = self.alpha[offset + x]
                if position:
                    value = value + 1 + sample >> 1
                elif previous is not None:
                    value = sample + 1 + previous[index] >> 1
                else:
                    value = sample
            result.append(value)
        return bytes(result)

    def __iter__(self):
        row = bytes(len(self.columns))
        for scans in self.rows:
            for position, y in enumerate(scans):
                fresh = not self.reduce_x or (self.reduce_y and position == 0)
                row = self._read(y, None if fresh else row)
            yield row


def alpha_blend(transfer, alpha, stride, source, destination, clip, surface):
    """A function that mixes samples of a stretched, unpremultiplied ``transfer`` by its replicated or averaged alpha,
    or None if nothing of it shows.

    ``source`` and ``destination`` are (x, y, width, height) with the source
    rectangle inside the bitmap.
    """
    x, y, width, height = destination
    bounds = output_bounds(clip, surface, (x, y, x + width, y + height))
    if bounds is None:
        return None
    left, top, right, bottom = bounds
    filtering = None
    if not isinstance(transfer.horizontal, StretchAxis):
        filtering = "fast" if isinstance(transfer.bitmap, HalftoneExpansion) and transfer.bitmap.fast else "general"
    source_x, source_y, source_width, source_height = source
    rows = tuple(
        HalftoneAlpha(
            alpha,
            stride,
            (source_x, source_y),
            alpha_scans(source_width, width, left - x, right - x, filtering, columns=True),
            alpha_scans(source_height, height, top - y, bottom - y, filtering),
            reduce_x=width < source_width,
            reduce_y=height < source_height,
        )
    )

    def blend(sample, under, px, py):
        return alpha_mix(sample, under, rows[py - top][px - left])

    return blend
