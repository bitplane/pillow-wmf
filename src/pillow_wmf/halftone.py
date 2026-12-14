"""Native RGB HALFTONE: 13-bit area weights, sharpening and tent expansion.

Includes the native colour census and fast replication-run enlargement filter.
"""

import weakref
from dataclasses import dataclass
from enum import Enum, auto
from functools import lru_cache, partial
from itertools import repeat

from .bitmap import RGBBitmap
from .gdi import UnsupportedOperation
from .halftone_power import FD6, round_ratio, tent_power
from .halftone_scan import ExpansionSamples, ExpansionWindow, ReductionScanReader, has_source
from .limits import MAX_FILTER_TAPS as MAX_FILTER_TAPS

SCALE = 8192


def _instance_cache(instance, method):
    """Bound a pure method's memo without a reference cycle through ``instance``.

    A cache of a bound method stored on its own instance keeps the instance,
    and every cached value, alive until the cycle collector runs. Binding a
    weak proxy lets each transfer's caches be freed by reference counting.
    """
    return lru_cache(maxsize=2048)(partial(method, weakref.proxy(instance)))


class HalftoneMode(Enum):
    NOOP = auto()
    REPLICATE = auto()


def replication_candidate(sw, sh, width, height):
    """ComputeAABBP's integer eligibility test, before image classification.

    The +500 is literal: it is not half of the source dimension. A decrease
    in total pixel area overrides the small-image replication decision.
    """
    return width * height >= sw * sh and fixup_candidate(sw, sh, width, height)


def fixup_candidate(sw, sh, width, height):
    """Eligibility for the colour census and its buffered source reader."""
    return (width * 1000 + 500) // sw > 667 and (height * 1000 + 500) // sh > 667


@dataclass(frozen=True)
class HalftoneContent:
    fixup: bool
    replicate: bool


def classify_content(bitmap, x, y, width, height, *, depth=24):
    """CheckBMPNeedFixup's bounded colour census of the source rectangle.

    Small images bypass the census. Medium images discount rows introducing
    no new colours; large images sample every sixth row with a 20-colour cap.
    The native key coarsens channels when red equals blue (not just greys).
    """
    remaining = width * height
    if depth in (1, 4) or remaining <= 2304:
        return HalftoneContent(True, True)
    stride = 6 if remaining > 16384 else 1
    limit = 20 if stride == 6 else remaining >> 3
    colours = set()
    replicate = False
    for sy in range(y, y + height, stride):
        before = len(colours)
        for sx in range(x, x + width):
            colour = bitmap.pixel(sx, sy)
            if colour[0] == colour[2]:
                colour = tuple(c & 252 for c in colour)
            colours.add(colour)
            if len(colours) > limit:
                break
        if limit != 20 and len(colours) == before:
            remaining -= width
            if remaining <= 2304:
                replicate = True
                break
            limit = remaining >> 4
        if len(colours) > limit:
            break
    count = len(colours)
    return HalftoneContent(count <= 20 and (limit == 20 or count > limit), replicate or count < 20)


def replication_content(bitmap, x, y, width, height):
    return classify_content(bitmap, x, y, width, height).replicate


def halftone_bitmap(bitmap, x, y, sw, sh, width, height, *, content=None):
    """Return a filtered view, no-op, or explicit request for scan replication.

    A view with valid=False means no output, never replication.
    """
    if min(sw, sh, width, height) <= 0:
        return HalftoneMode.NOOP  # An empty extent transfers nothing.
    if not has_source(bitmap, x, y, sw, sh):
        return HalftoneMode.NOOP
    left, top = max(0, x), max(0, y)
    right, bottom = min(bitmap.width, x + sw), min(bitmap.height, y + sh)
    content = content or classify_content(bitmap, left, top, right - left, bottom - top)
    fixup = fixup_candidate(sw, sh, width, height) and content.fixup
    if content.replicate and replication_candidate(sw, sh, width, height):
        return HalftoneMode.REPLICATE
    reduced = HalftoneReduction(bitmap, x, y, sw, sh, min(sw, width), min(sh, height), fixup=fixup)
    if width <= sw and height <= sh:
        return reduced
    return HalftoneExpansion(reduced, width, height)


class ExpansionAxis:
    """Integrate a power-adjusted discrete tent over source pixel cells."""

    def __init__(self, source, destination):
        self.source, self.destination = source, destination
        # The filter widens with the expansion ratio, up to the engine's tap limit.
        self.radius = min((destination + source - 1) // source - 1, (MAX_FILTER_TAPS - 1) // 2)
        self.kernel = tuple(
            tent_power(round_ratio((destination - abs(k) * source) * FD6, destination))
            for k in range(-self.radius, self.radius + 1)
        )
        self.prefix = [0]
        for value in self.kernel:
            self.prefix.append(self.prefix[-1] + value)
        self.total = self.prefix[-1] * source
        self.weights = _instance_cache(self, type(self)._weights)

    def integral(self, position):
        position += self.radius * self.source
        if position <= 0:
            return 0
        if position >= len(self.kernel) * self.source:
            return self.total
        cell, remainder = divmod(position, self.source)
        return self.prefix[cell] * self.source + self.kernel[cell] * remainder

    def _weights(self, index):
        return tuple((max(0, min(self.source - 1, scan)), weight) for scan, weight in self._scans(index))

    def first_scan(self, index):
        """The lowest scan with any weight, which is negative where it repeats the first one."""
        return min(scan for scan, weight in self._scans(index) if weight)

    def _scans(self, index):
        left = (index - self.radius) * self.source // self.destination
        right = ((index + self.radius + 1) * self.source - 1) // self.destination
        cumulative = previous = 0
        result = []
        for scan in range(right, left - 1, -1):
            start = scan * self.destination - index * self.source
            cumulative += self.integral(start + self.destination) - self.integral(start)
            boundary = cumulative * SCALE // self.total
            result.append((scan, boundary - previous))
            previous = boundary
        return result


class RunExpansionAxis:
    """Native FastExpAA's five replication-run stencils, in units of 1/32."""

    kernels = (
        (),
        ((5, 22, 5),),
        ((8, 24, 0), (0, 24, 8)),
        ((12, 20, 0), (2, 28, 2), (0, 20, 12)),
        ((12, 20, 0), (6, 24, 2), (2, 24, 6), (0, 20, 12)),
        ((13, 19, 0), (6, 25, 1), (3, 26, 3), (1, 25, 6), (0, 19, 13)),
    )

    def __init__(self, source, destination):
        # Unlike the general builder, clipping does not alter run weights;
        # the consumer clips the run interval and extends its endpoint samples.
        self.source, self.destination = source, destination
        self.weights = _instance_cache(self, type(self)._weights)

    def _weights(self, index):
        source = ((2 * index + 1) * self.source - 1) // (2 * self.destination)
        start = (2 * source * self.destination + self.source) // (2 * self.source)
        end = (2 * (source + 1) * self.destination + self.source) // (2 * self.source)
        return tuple(
            (source + offset - 1, weight * 256)
            for offset, weight in enumerate(self.kernels[end - start][index - start])
        )


class HalftoneExpansion:
    """Source Laplacian, then horizontal and vertical fixed-point expansion."""

    def __init__(self, bitmap, width, height):
        self.bitmap = bitmap
        self.width, self.height = width, height
        self.fast = bitmap.width < width <= 5 * bitmap.width and bitmap.height < height <= 5 * bitmap.height
        self.samples = ExpansionSamples(bitmap, self.fast)
        self.source_left, self.source_top = self.samples.left, self.samples.top
        self.source_right, self.source_bottom = self.samples.right, self.samples.bottom
        self.x_window = ExpansionWindow(self.source_right)
        self.y_window = ExpansionWindow(self.source_bottom)
        axis = RunExpansionAxis if self.fast else ExpansionAxis
        self.x_axis = axis(bitmap.width, width) if width > bitmap.width else None
        self.y_axis = axis(bitmap.height, height) if height > bitmap.height else None
        self.valid = getattr(bitmap, "valid", True) and (
            self.fast or not (self.x_axis and self.source_left > 1 or self.y_axis and self.source_top > 1)
        )
        # The general builder can prime one virtual starting sample, but
        # cannot skip further clipped-away scans. The fast run builder can
        # skip complete runs. Preserve that distinction, including no-op.
        self.left = (2 * self.source_left * width + bitmap.width) // (2 * bitmap.width) if self.fast else 0
        self.top = (2 * self.source_top * height + bitmap.height) // (2 * bitmap.height) if self.fast else 0
        self.right = (2 * self.source_right * width + bitmap.width) // (2 * bitmap.width) if self.fast else width
        self.bottom = (2 * self.source_bottom * height + bitmap.height) // (2 * bitmap.height) if self.fast else height
        if not self.x_axis:
            self.left, self.right = self.source_left, self.source_right
        if not self.y_axis:
            self.top, self.bottom = self.source_top, self.source_bottom
        sharpen = type(self)._sharp
        if (
            self.fast
            and isinstance(bitmap, HalftoneReduction)
            and not bitmap.shrink_x
            and not bitmap.shrink_y
            and type(bitmap.bitmap) is RGBBitmap
        ):
            sharpen = type(self)._sharp_rgb
        self.sharp = _instance_cache(self, sharpen)
        self.horizontal = _instance_cache(self, type(self)._horizontal)
        self.vertical = _instance_cache(self, type(self)._vertical)

    def _sharp_rgb(self, x, y):
        """Apply the two-axis Laplacian directly inside an unreduced RGB source rectangle."""
        if not (self.source_left < x < self.source_right - 1 and self.source_top < y < self.source_bottom - 1):
            return self._sharp(x, y)
        source = self.bitmap
        pixels = source.bitmap.pixels
        stride = 3 * source.bitmap.width
        offset = (source.y + y) * stride + 3 * (source.x + x)
        return tuple(
            max(
                0,
                min(
                    255, (12 * pixels[i] - pixels[i - 3] - pixels[i + 3] - pixels[i - stride] - pixels[i + stride]) >> 3
                ),
            )
            for i in range(offset, offset + 3)
        )

    def _sharp(self, x, y):
        stencil = self.samples.stencil(x, y, self.x_axis is not None, self.y_axis is not None)
        if stencil is None:
            return (0, 0, 0)
        center, neighbours = stencil
        coefficient, shift = (12, 3) if self.x_axis and self.y_axis else (6, 2)
        return tuple(
            max(0, min(255, (coefficient * center[c] - sum(n[c] for n in neighbours)) >> shift)) for c in range(3)
        )

    def _horizontal(self, x, y):
        if not self.x_axis:
            return self.sharp(x, y)
        value = weighted((self.sharp(sx, y), weight) for sx, weight in self._fetch(self.x_axis, self.x_window, x))
        return tuple((v + SCALE // 2) >> 13 for v in value)

    def _vertical(self, x, y):
        red = green = blue = SCALE // 2
        for sy, weight in self.y_axis.weights(y):
            if weight:
                r, g, b = self.sharp(x, sy)
                red += r * weight
                green += g * weight
                blue += b * weight
        return red >> 13, green >> 13, blue >> 13

    def _fetch(self, axis, window, index):
        weights = axis.weights(index)
        return weights if self.fast else window.fetch(weights)

    def pixel(self, x, y):
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise IndexError("Bitmap pixel outside bounds")
        return next(self.row_pixels(range(x, x + 1), y))

    def row_pixels(self, columns: range, y: int):
        """Yield a visible span in source order or mirrored order, with in-bounds coordinates."""
        if not self.valid or not self.top <= y < self.bottom:
            yield from repeat((0, 0, 0), len(columns))
            return
        if self.fast:
            yield from self._fast_row(columns, y)
            return

        # The general builder rounds horizontal results before the vertical pass.
        weights = self._fetch(self.y_axis, self.y_window, y) if self.y_axis else ()
        for x in columns:
            if not self.left <= x < self.right:
                yield (0, 0, 0)
            elif not self.y_axis:
                yield self.horizontal(x, y)
            else:
                red = green = blue = SCALE // 2
                for sy, weight in weights:
                    r, g, b = self.horizontal(x, sy)
                    red += r * weight
                    green += g * weight
                    blue += b * weight
                yield red >> 13, green >> 13, blue >> 13

    def _fast_row(self, columns, y):
        # Each replication run shares three vertically filtered RGB samples.
        # Only their horizontal weights change as the run is traversed.
        previous = None
        for x in columns:
            if not self.left <= x < self.right:
                yield (0, 0, 0)
                continue
            (left, wl), (center, wc), (right, wr) = self.x_axis.weights(x)
            if center != previous:
                rl, gl, bl = self.vertical(max(self.source_left, min(self.source_right - 1, left)), y)
                rc, gc, bc = self.vertical(max(self.source_left, min(self.source_right - 1, center)), y)
                rr, gr, br = self.vertical(max(self.source_left, min(self.source_right - 1, right)), y)
                previous = center
            yield (
                (rl * wl + rc * wc + rr * wr + SCALE // 2) >> 13,
                (gl * wl + gc * wc + gr * wr + SCALE // 2) >> 13,
                (bl * wl + bc * wc + br * wr + SCALE // 2) >> 13,
            )


def area_weights(source_length, destination_length, index):
    """Integrate source cells using quantized *cumulative* boundaries.

    Taking differences after quantization carries the division remainder across
    contributions. Rounding independently computed overlap weights does not.
    Coordinates use the common integer grid: source cells are D units wide,
    destination cells S units wide. Each output's weights sum to exactly 8192.
    """
    left, right = index * source_length, (index + 1) * source_length
    for source in range(left // destination_length, (right - 1) // destination_length + 1):
        start = max(left, source * destination_length)
        end = min(right, (source + 1) * destination_length)
        yield source, end * SCALE // source_length - start * SCALE // source_length


def weighted(samples):
    red = green = blue = 0
    for (r, g, b), weight in samples:
        red += r * weight
        green += g * weight
        blue += b * weight
    return red, green, blue


class HalftoneReduction:
    """Lazy bitmap view; destination clipping does not change filtering phase.

    Bounded per-transfer caches avoid allocating the destination or a potentially
    large source-height intermediate image. Output pixels remain ordinary RGB
    samples consumed by the shared transfer compositor.
    """

    def __init__(self, bitmap, x, y, source_width, source_height, width, height, *, fixup=False):
        if not (0 < width <= source_width and 0 < height <= source_height):
            raise UnsupportedOperation("HALFTONE enlargement or reflected extents")
        self.bitmap = bitmap
        self.x, self.y = x, y
        self.source_width, self.source_height = source_width, source_height
        self.width, self.height = width, height
        # Realized destination-cell interval. Neighbour sharpening clamps
        # to this interval, not the unbounded destination.
        self.left = max(0, -x * width // source_width)
        self.top = max(0, -y * height // source_height)
        # The scan builder appends a closing entry at the source clip edge,
        # even when that edge lands exactly on a destination-cell boundary.
        self.right = min(width, (bitmap.width - x) * width // source_width + int(width < source_width))
        self.bottom = min(height, (bitmap.height - y) * height // source_height + int(height < source_height))
        self.valid = (
            has_source(bitmap, x, y, source_width, source_height) and self.left < self.right and self.top < self.bottom
        )
        self.shrink_x, self.shrink_y = width < source_width, height < source_height
        self.both = self.shrink_x and self.shrink_y
        self.reader = ReductionScanReader(bitmap, x, y, source_height, height, fixup=fixup)
        self.horizontal = _instance_cache(self, type(self)._horizontal)
        self.area = _instance_cache(self, type(self)._area)

    def _horizontal(self, x, y):
        # The native horizontal accumulator starts at zero and closes a
        # trailing partial cell without filling its missing contribution.
        # The vertical scan loader, in contrast, repeats its final row.
        value = weighted(
            (self.reader.pixel(sx, y, closing_horizontal=self.shrink_x), weight)
            for sx, weight in area_weights(self.source_width, self.width, x)
        )
        # Only the two-axis reducer materializes horizontal results as bytes.
        return tuple((v + SCALE // 2) >> 13 for v in value) if self.both else value

    def _area(self, x, y):
        if not self.shrink_y:
            return self.horizontal(x, y)
        return weighted(
            (
                self.horizontal(x, self.reader.row(sy)) if self.both else self.reader.pixel(x, self.reader.row(sy)),
                weight,
            )
            for sy, weight in area_weights(self.source_height, self.height, y)
        )

    @property
    def virtual_rows(self):
        """Whether an unreduced view passes rows outside the source through to it."""
        return not (self.shrink_x or self.shrink_y) and getattr(self.bitmap, "virtual_rows", False)

    def scan(self, x, y):
        """An unreduced source sample, including the source's virtual rows."""
        if not self.valid:
            return (0, 0, 0)
        return self.bitmap.pixel(max(0, min(self.bitmap.width - 1, self.x + x)), self.y + y)

    def pixel(self, x, y):
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise IndexError("Bitmap pixel outside bounds")
        if not self.valid or not (self.left <= x < self.right and self.top <= y < self.bottom):
            return (0, 0, 0)
        center = self.area(x, y)
        neighbours = []
        if self.shrink_x:
            neighbours.extend((self.area(max(self.left, x - 1), y), self.area(min(self.right - 1, x + 1), y)))
        if self.shrink_y:
            neighbours.extend((self.area(x, max(self.top, y - 1)), self.area(x, min(self.bottom - 1, y + 1))))
        if not neighbours:
            return tuple(v >> 13 for v in center)
        # Gain 1/8 for the 2D Laplacian, 1/4 for its 1D counterpart. Preserve
        # the area accumulator's fractional bits through the final arithmetic
        # shift, then saturate. Clamp neighbour addresses, not accumulators.
        coefficient, shift = (12, 16) if self.both else (6, 15)
        return tuple(
            max(0, min(255, (coefficient * center[c] - sum(n[c] for n in neighbours)) >> shift)) for c in range(3)
        )
