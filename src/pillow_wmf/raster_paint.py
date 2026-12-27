"""Pixel painting against a surface and explicitly supplied drawing state."""

from bisect import bisect_right
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from functools import cache, cached_property, lru_cache, partial, reduce
from itertools import chain, islice, pairwise, repeat, starmap
from operator import and_, attrgetter, itemgetter, or_
from struct import iter_unpack

from PIL import Image, ImageChops, ImageMath

from .bitmap import DIBLayout
from .blit import BlitAxis, SampleReducer, StretchAxis, clipped_samples
from .budget import charge_painting, recall
from .clip import PAINTED_END_WORK, RegionMask
from .constants import (
    ALTERNATE,
    BLACKONWHITE,
    BS_NULL,
    BS_SOLID,
    COLORONCOLOR,
    ETO_CLIPPED,
    ETO_OPAQUE,
    FLOODFILLSURFACE,
    HALFTONE,
    PS_NULL,
    PS_USERSTYLE,
    R2_BLACK,
    R2_COPYPEN,
    R2_NOP,
    R2_NOT,
    R2_WHITE,
    WINDING,
)
from .flood import flood_spans
from .geometry import Box, DevicePath, Outlines, Point, Polygon, made, sides, spans_within, union
from .gradient import triangle_rows
from .halftone_alpha import alpha_image
from .limits import FILTERED_PAINT, FLOOD_WORK, MAX_GATHERED_SAMPLES, MIXED_RUN, RUN_WORK, SOLID_RUN
from .numeric import int32
from .paint import pattern_rop2, rop2, rop2_row, rop3, rop3_row
from .raster_state import Brush, DrawingState
from .smoothing import CLEARTYPE_LEVELS, GRAY_LEVELS, channel_tables, combined_cleartype, combined_gray, smoothed_pixel
from .stroke import (
    cosmetic_line,
    cosmetic_span,
    dash_is_foreground,
    widened_box,
)
from .surface import ZEROS, Surface
from .transfer import AlphaTransfer, SourceTransfer
from .turned_bits import parallelogram
from .turned_transfer import SHOWN, row_mask
from .widen import CAP_FLAT, CAP_ROUND, CAP_SQUARE, JOIN_MITER, JOIN_ROUND, PenShape
from .widener import dashes, widen, widen_dashes
from .widener import segments as widener_segments

# From this many pixels, a glyph bitmap is painted with whole-image operations. They take longer for smaller ones,
# up to five times for gray text.
BULK_GLYPH_PIXELS = 64


# AlphaBlend holds copies of about this many pixels at a time.
BLENDED_PIXELS = 1 << 16


# A band of rows that is computed at once has at most this many, and this many pixels more than twice those it paints.
BAND_ROWS = 64
BAND_PIXELS = 256
# A flood fill looks for its colour in this many rows at once.
SEARCHED_ROWS = 16
# Up to this many pixels of a gradient are faster to paint one by one.
SINGLE_PIXELS = 6
# From how many columns a source with gaps is faster to draw by rows than pixel by pixel.
MASKED_COLUMNS = 24


def _area(box: Box) -> int:
    return (box[2] - box[0]) * (box[3] - box[1])


def _sampled(axis: BlitAxis | StretchAxis, limit: int, size: int) -> tuple[int, int, list[int]]:
    """How many pixels an axis covers before ``limit``, the first with a sample in the source, and those samples.

    The pixels that have a sample there lie next to each other.
    """
    positions = range(max(0, axis.destination), min(limit, axis.destination + axis.length))
    found = [(at, xs[0]) for at in positions if (xs := clipped_samples(axis.samples(at, COLORONCOLOR), size))]
    return len(positions), found[0][0] if found else 0, [sample for _, sample in found]


def _row_reader(run, columns: list[int], size: int):
    """A function from a row to the bytes of its pixels in some columns, of ``size`` each.

    ``run`` gives those of a row from one column up to another.
    """
    first, stop = min(columns), max(columns) + 1
    if columns == list(range(first, stop)):
        return lambda y: run(y, first, stop)
    gather = itemgetter(*(size * (column - first) + part for column in columns for part in range(size)))

    @lru_cache(maxsize=1)  # An enlargement repeats its rows.
    def read(y):
        return bytes(gather(run(y, first, stop)))

    return read


def _mask(runs, box: Box) -> Image.Image:
    """The pixels of ``(y, start, end)`` runs in a box around them."""
    left, top, right, bottom = box
    width = right - left
    mask = bytearray(width * (bottom - top))
    for y, start, end in runs:
        at = (y - top) * width - left
        mask[at + start : at + end] = b"\xff" * (end - start)
    return Image.frombytes("L", (width, bottom - top), bytes(mask))


def _bands(runs):
    """``(y, start, end)`` runs from top to bottom in groups that fill a good part of their boxes, after those boxes."""
    band, box, filled = [], None, 0
    for run in runs:
        y, start, end = run
        filled += end - start
        larger = box and (min(box[0], start), box[1], max(box[2], end), y + 1)
        if not box or y - box[1] >= BAND_ROWS or _area(larger) > 2 * filled + BAND_PIXELS:
            if band:
                yield box, band
            band, larger, filled = [], (start, y, end, y + 1), end - start
        band.append(run)
        box = larger
    if band:
        yield box, band


def _covered(coverage: Image.Image, under: Image.Image, foreground: int) -> Image.Image:
    """``text``'s blend of one channel, ``(f * a + b * (255 - a) + 127) // 255``, for every pixel at once."""
    return ImageMath.lambda_eval(
        lambda m: m["convert"]((m["a"] * foreground + m["b"] * (255 - m["a"]) + 127) / 255, "L"), a=coverage, b=under
    )


# For each level, a table that marks the pixels at that level.
_LEVEL_MASKS = tuple(bytes(255 * (value == level) for value in range(256)) for level in range(GRAY_LEVELS + 1))
# Text over one colour is faster to look up pixel by pixel up to this many.
PLAIN_PIXELS = 1 << 12
# From this many pixels, ``_looked_up`` leaves the lookup to Pillow.
POINTED_PIXELS = 1 << 14


def _looked_up(image: Image.Image, table: bytes) -> Image.Image:
    """``image.point(table)`` for an "L" image. Pillow checks the table entry by entry on every call, which costs a
    small image more than looking its bytes up."""
    if image.width * image.height >= POINTED_PIXELS:
        return image.point(table)
    return Image.frombytes("L", image.size, image.tobytes().translate(table))


@lru_cache(maxsize=64)
def _channel_tables(value: int, smoothing: str) -> tuple[bytes, ...]:
    return tuple(bytes(table) for table in channel_tables(value, smoothing))


class _Ink(dict):
    """``smoothed_pixel`` over one colour, as the bytes for each pixel's levels."""

    def __init__(self, *colors):
        self._colors = colors

    def __missing__(self, levels: tuple[int, ...]) -> bytes:
        foreground, background, smoothing = self._colors
        self[levels] = pixel = bytes(smoothed_pixel(foreground, background, levels, smoothing))
        return pixel


_ink = lru_cache(maxsize=64)(_Ink)


def _smoothed(levels: Image.Image, under: Image.Image, foreground, smoothing: str) -> Image.Image:
    """``smoothed_pixel`` for every pixel at once: ``levels`` of ClearType ("RGB") or gray ("L") ink over ``under``."""
    if levels.width * levels.height <= PLAIN_PIXELS:
        darkest, lightest = zip(*under.getextrema(), strict=True)
        if darkest == lightest:
            ink, count, pixels = _ink(tuple(foreground), darkest, smoothing), len(levels.getbands()), levels.tobytes()
            pixels = zip(*(pixels[channel::count] for channel in range(count)), strict=True)
            return Image.frombytes("RGB", levels.size, b"".join(map(ink.__getitem__, pixels)))
    planes = levels.split() if levels.mode == "RGB" else (levels,) * 3
    bands = []
    for plane, band, value in zip(planes, under.split(), foreground, strict=True):
        result = band.copy()
        present = plane.histogram()
        for level, table in enumerate(_channel_tables(value, smoothing)):
            if present[level] and (level or smoothing == "cleartype"):
                result.paste(_looked_up(band, table), None, _looked_up(plane, _LEVEL_MASKS[level]))
        bands.append(result)
    result = Image.merge("RGB", bands)
    if smoothing == "cleartype":
        # A pixel without ink keeps the destination, and one all ink takes the text colour.
        none = _looked_up(reduce(ImageChops.lighter, planes), _LEVEL_MASKS[0])
        full = _looked_up(reduce(ImageChops.darker, planes), _LEVEL_MASKS[CLEARTYPE_LEVELS])
        result.paste(under, None, none)
        result.paste(tuple(foreground), None, full)
    return result


def _string_ink(glyphs, width, height):
    """The glyphs, with those of smoothed ink combined into one, as GDI combines a string's before it blends.

    Those that miss the surface of ``width`` by ``height`` pixels are left out, however far apart they lie.
    """
    chosen = [
        index
        for index, (_, _, glyph) in enumerate(glyphs)
        if glyph.smoothing is not None and glyph.outline is None and glyph.pixels
    ]
    if len(chosen) < 2 or len({(glyphs[index][2].clip, glyphs[index][2].smoothing) for index in chosen}) > 1:
        return glyphs
    rest = set(range(len(glyphs))) - set(chosen)
    chosen = [
        index
        for index in chosen
        for left, top, glyph in (glyphs[index],)
        if left < width and top < height and left + glyph.size[0] > 0 and top + glyph.size[1] > 0
    ]
    if len(chosen) < 2:
        return [glyphs[index] for index in (*chosen, *sorted(rest))]
    combine = combined_gray if glyphs[chosen[0]][2].smoothing == "gray" else combined_cleartype
    left, top, size, pixels = combine(
        (glyphs[index][0], glyphs[index][1], glyphs[index][2].size, glyphs[index][2].pixels) for index in chosen
    )
    combined = replace(glyphs[chosen[0]][2], size=size, bearing=(0, 0), pixels=pixels)
    return [(left, top, combined), *(glyphs[index] for index in sorted(rest))]


def _bounds(contour):
    xs, ys = zip(*contour, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def _upright(contour):
    """Whether a run's cell lies along the device axes."""
    left, top, right, bottom = _bounds(contour)
    return set(contour) <= {(left, top), (right, top), (right, bottom), (left, bottom)}


def _within(glyph, left, top, box):
    """Whether a glyph's bitmap at ``left`` and ``top`` lies in a box."""
    return box[0] <= left and box[1] <= top and left + glyph.size[0] <= box[2] and top + glyph.size[1] <= box[3]


BATCHED_PIXELS = 1 << 22  # The most pixels of one band that ``spans`` changes at once.
FEW_PIXELS = 128  # Up to so many are painted sooner one by one than a mask is made.
MASKED_PIXELS = 128  # Copying a colour through a mask of up to this many pixels for each run is faster than run by run.


@lru_cache(maxsize=64)
def _rop2_table(operation: int, color: tuple[int, int, int]) -> tuple[int, ...]:
    """What ``rop2`` with a constant colour does to each value of each channel, as an RGB point table."""
    return tuple(rop2(operation, color, (value, value, value))[channel] for channel in range(3) for value in range(256))


class _Gathered:
    """The source columns that a transfer reads for each of its columns.

    Those that it reads any for are ``chosen``, from the one numbered ``near``
    on. ``simple`` is False if they are not in one run, or too many to gather.
    """

    def __init__(self, columns: range, samples: list, left: int, right: int):
        self.samples = samples
        inside = [
            number for number, (x, xs) in enumerate(zip(columns, samples, strict=True)) if xs and left <= x < right
        ]
        self.chosen = chosen = [samples[number] for number in inside]
        self.most = most = max(map(len, chosen), default=0)
        self.near = inside[0] if inside else len(columns)
        self.first = first = chosen[0][0] if chosen else 0
        self.in_order = most == 1 and all(xs[0] == first + number for number, xs in enumerate(chosen))
        self.simple = len(columns) * max(most, 1) <= MAX_GATHERED_SAMPLES and (
            not inside or len(inside) == inside[-1] + 1 - inside[0]
        )

    @cached_property
    def gather(self) -> list[itemgetter]:
        """Pick the first sample of each chosen column, the second, and so on."""
        if self.in_order:
            return [itemgetter(slice(3 * self.first, 3 * (self.first + len(self.chosen))))]
        # A column with fewer samples than others repeats its last one.
        return [
            itemgetter(*(3 * xs[min(depth, len(xs) - 1)] + channel for xs in self.chosen for channel in range(3)))
            for depth in range(self.most)
        ]

    @classmethod
    def of(cls, columns: range, axis: BlitAxis | StretchAxis, mode: int, width: int) -> "_Gathered":
        samples = [clipped_samples(axis.samples(x, mode), width) for x in columns]
        return cls(columns, samples, axis.destination, axis.destination + axis.length)


def _colored(row: bytes, levels: list[bytes]) -> bytes:
    """The colours of a row of indices, each of which it has three times."""
    result, indices = bytearray(len(row)), row[::3]
    for channel, table in enumerate(levels):
        result[channel::3] = indices.translate(table)
    return bytes(result)


def _mirrored(row: bytes) -> bytes:
    """RGB pixels, the last one first."""
    result = bytearray(row[::-1])
    result[::3], result[2::3] = result[2::3], result[::3]
    return bytes(result)


@dataclass
class RasterPainter:
    """Paint one operation against stable pen/mapping state; never retain across calls."""

    surface: Surface
    state: DrawingState

    def __post_init__(self):
        self._pixels = self.surface.pixels()
        self._width, self._height = self.surface.width, self.surface.height

    def source_blt(self, transfer: SourceTransfer):
        """Apply a realized source."""
        bitmap, horizontal, vertical = transfer.bitmap, transfer.horizontal, transfer.vertical
        operation, mode, pad_bounds = transfer.operation, transfer.mode, transfer.pad_bounds
        mask, blend, colors = transfer.mask, transfer.blend, transfer.colors
        coverage = bitmap.coverage
        table = (operation >> 16) & 255
        if (
            table == 0xCC
            and coverage is None
            and mask is None
            and pad_bounds is None
            and isinstance(horizontal, BlitAxis)
            and abs(horizontal.step) == 1
            and isinstance(vertical, BlitAxis)
            and abs(vertical.step) == 1
        ):
            self._copy_source(bitmap, horizontal, vertical, blend)
            return
        # EngStretchBltROP downgrades HALFTONE for ternary operations. Keep
        # this per-transfer; the saved DC stretch mode must remain unchanged.
        if mode is None:
            mode = COLORONCOLOR if self.state.stretch_mode == HALFTONE and table != 0xCC else self.state.stretch_mode
        tables = (table, (mask[1] >> 16) & 255) if mask is not None else (table,)
        needs_pattern = any((t & 15) != (t >> 4) for t in tables)
        combine = and_ if self.state.stretch_mode == BLACKONWHITE else or_
        reducer = SampleReducer(bitmap, combine) if bitmap.direct else None
        left, top, right, bottom = pad_bounds or (
            horizontal.destination,
            vertical.destination,
            horizontal.destination + horizontal.length,
            vertical.destination + vertical.length,
        )
        source_left, source_right = horizontal.destination, horizontal.destination + horizontal.length
        source_top, source_bottom = vertical.destination, vertical.destination + vertical.length
        width, height = bitmap.width, bitmap.height
        clip, pixels = self.state.clip, self._pixels
        # Sample selection depends on one axis only; resolve each column once.
        columns = range(max(0, left), min(self._width, right))
        # Mask positions extrapolate past the source bitmap; sources are padded.
        marks = background = None
        if mask is not None:
            background = mask[1]
            mask_horizontal, mask_vertical = (axis.unlimited() for axis in transfer.mask_axes or (horizontal, vertical))

            def read_by(axis, position):
                return tuple(axis.run(position) if transfer.mask_axes else axis.samples(position, mode))

            read_mask = mask[0].row_reader(
                (read_by(mask_horizontal, x) for x in columns), or_ if transfer.mask_axes else combine
            )
        # A picture in strips reads the same columns for each of them.
        gathered = recall(
            ("gathered", horizontal, mode, width, columns),
            lambda: _Gathered.of(columns, horizontal, mode, width),
            lambda gathered: len(columns) * (1 + 3 * gathered.most),
        )
        column_samples = gathered.samples
        cost = len(columns) * (1 if bitmap.direct else FILTERED_PAINT)
        rows = None
        levels = colors and [bytes(level).ljust(256, b"\0") for level in zip(*colors, strict=True)]
        if reducer is not None and blend is None:
            rows = self._source_rows(reducer, columns, gathered, pad_bounds is not None)
        for y in range(max(0, top), min(self._height, bottom)):
            charge_painting(cost)
            if mask is not None:
                marks = read_mask(read_by(mask_vertical, y))
            row_samples = clipped_samples(vertical.samples(y, mode), height)
            in_rows = source_top <= y < source_bottom
            if rows is not None and (coverage is None or len(row_samples) < 2):
                line = rows(row_samples if in_rows and row_samples else None)
                if line is not None:
                    first, source, shown = line
                    part = marks and marks[first - columns.start :]
                    if levels:
                        source = _colored(source, levels)
                    self._combine_row(y, first, source, operation, part, background, shown)
                continue
            shown = [coverage[sy * width : (sy + 1) * width] for sy in row_samples] if coverage is not None else ()
            for start, end in clip.spans(y, columns.start, columns.stop):
                for x in range(start, end):
                    xs = column_samples[x - columns.start]
                    op, op_table = operation, table
                    # The mask covers the transfer rectangle; outside it, its bits are 0.
                    if marks is not None and not marks[x - columns.start]:
                        op = background
                        op_table = (op >> 16) & 255
                    if len(xs) == 1 and len(row_samples) == 1:
                        sx, sy = xs[0], row_samples[0]
                        source = bitmap.pixel(sx, sy) if coverage is None or shown[0][sx] else None
                    elif reducer is not None and coverage is None:
                        source = reducer.pixel(xs, row_samples)
                    else:
                        samples = (
                            bitmap.pixel(sx, sy)
                            for row, sy in enumerate(row_samples)
                            for sx in xs
                            if coverage is None or shown[row][sx]
                        )
                        source = next(samples, None)
                        for sample in samples:
                            source = tuple(combine(a, b) for a, b in zip(source, sample, strict=True))
                    in_source = source is not None and in_rows and source_left <= x < source_right
                    if not in_source and pad_bounds is None:
                        continue
                    source = source if in_source else (0, 0, 0)
                    if colors is not None:
                        source = colors[source[0]]
                    if op_table == 0xCC:
                        # SRCCOPY's truth table selects the source in every channel.
                        r, g, b = source if blend is None else blend(source, pixels[x, y], x, y)
                        pixels[x, y] = r & 255, g & 255, b & 255
                        continue
                    if op_table == 0xAA:
                        continue  # The destination is unchanged.
                    pattern = self.brush_color_at(x, y, self.state.brush, opaque=True) if needs_pattern else (0, 0, 0)
                    if pattern is not None:
                        pixels[x, y] = rop3(op, pattern, source, pixels[x, y])

    @staticmethod
    def _source_rows(reducer, columns, gathered, padded):
        """A function from source rows, or None, to what a transfer reads of them: (first column, RGB bytes, mask).

        ``gathered`` is what it reads for each of ``columns``, and ``padded``
        puts black around the source. The mask is for a source with gaps, or
        None. None for columns that only a pixel by pixel transfer can do.
        """
        if not gathered.simple:
            return None
        bitmap, chosen, most = reducer.bitmap, gathered.chosen, gathered.most
        coverage = bitmap.coverage
        if coverage is not None and (padded or most > 1 or len(columns) < MASKED_COLUMNS):
            return None
        near, first, in_order, gather = gathered.near, gathered.first, gathered.in_order, gathered.gather
        before, after = bytes(3 * near), bytes(3 * (len(columns) - near - len(chosen)))

        def shown(y):
            if coverage is None:
                return None
            if in_order:
                marks = coverage[y * bitmap.width + first : y * bitmap.width + first + len(chosen)]
            else:
                row = coverage[y * bitmap.width : (y + 1) * bitmap.width]
                marks = bytes([row[xs[0]] for xs in chosen])
            return marks.translate(SHOWN)

        @lru_cache(maxsize=1)  # An enlargement repeats its rows.
        def read(rows):
            if rows is None or not chosen:
                return (columns.start, bytes(3 * len(columns)), None) if padded else None
            if len(rows) > 1 or most > 1:
                data = reducer.combined_row(rows)
            else:
                data = bitmap.run(rows[0], 0, bitmap.width)
            lines = [bytes(part(data)) for part in gather]
            if most > 1:
                joined = reduce(reducer.operation, (int.from_bytes(line) for line in lines))
                lines = [joined.to_bytes(3 * len(chosen))]
            if padded:
                return columns.start, before + lines[0] + after, None
            return columns.start + near, lines[0], shown(rows[0])

        return read

    def _combine_row(self, y, left, source, operation, marks=None, background=None, shown=None) -> None:
        """Transfer what the clip shows of a row of RGB bytes as ``rop_run`` does."""
        if marks is None and (operation >> 16) & 255 == 0xAA or not source:
            return  # The destination is unchanged.
        for start, end in self.state.clip.spans(y, left, left + len(source) // 3):
            part, there = (each and each[start - left : end - left] for each in (marks, shown))
            self.rop_run(y, start, source[3 * (start - left) : 3 * (end - left)], operation, part, background, there)

    def rop_run(self, y, left, source, operation, marks=None, background=None, shown=None) -> None:
        """Transfer a run of RGB bytes through a ROP3, or a ``background`` one for the pixels whose ``marks`` are 0.

        The brush is one that ``has_brush_for`` these, and other marks are 255.
        So is what is ``shown``, if not all is: the pixels where that is 0 stay.
        """
        data = self.rop_row(y, left, source, operation)
        if marks is not None and (background >> 16) & 255 != 0xAA:
            self.surface.put_row(y, left, self.rop_row(y, left, source, background), row_mask(shown))
        self.surface.put_row(y, left, data, row_mask(marks, shown))

    def _copy_source(self, bitmap, horizontal, vertical, blend=None):
        left, right = horizontal.visible(bitmap.width, self._width)
        top, bottom = vertical.visible(bitmap.height, self._height)
        if left >= right or top >= bottom:
            return
        visible = tuple(self.state.clip.within((left, top, right, bottom)).rectangles())
        if not visible:
            return
        (left, top), (right, bottom) = (
            (min(r[i] for r in visible) for i in (0, 1)),
            (max(r[i] for r in visible) for i in (2, 3)),
        )
        columns, rows = (
            axis.source_range(start, stop) for axis, start, stop in ((horizontal, left, right), (vertical, top, bottom))
        )
        reduced = bitmap.reduced_rows(columns, rows)
        cost = max(0, right - left) * (1 if bitmap.direct else FILTERED_PAINT)
        for y in range(top, bottom):
            charge_painting(cost)
            sy = vertical.source + (y - vertical.destination) * vertical.step
            if reduced is not None:
                data = reduced(sy)
                if horizontal.step < 0:
                    data = _mirrored(data)
            for start, end in self.state.clip.spans(y, left, right):
                if reduced is not None:
                    part = data[3 * (start - left) : 3 * (end - left)]
                    if blend is None:
                        self.surface.put_row(y, start, part)
                        continue
                    for x, color in zip(range(start, end), iter_unpack("3B", part), strict=True):
                        self._pixels[x, y] = blend(color, self._pixels[x, y], x, y)
                    continue
                sx = horizontal.source + (start - horizontal.destination) * horizontal.step
                columns = range(sx, sx + (end - start) * horizontal.step, horizontal.step)
                if blend is None and bitmap.direct:
                    if horizontal.step == 1:
                        data = bitmap.run(sy, columns.start, columns.stop)
                    else:
                        data = _mirrored(bitmap.run(sy, columns[-1], sx + 1))
                    self.surface.put_row(y, start, data)
                    continue
                for x, color in zip(range(start, end), bitmap.row_pixels(columns, sy), strict=True):
                    self._pixels[x, y] = color if blend is None else blend(color, self._pixels[x, y], x, y)

    def alpha_blt(self, transfer: AlphaTransfer):
        """Composite a stretched source."""
        bitmap, alpha, stride = transfer.bitmap, transfer.alpha, transfer.bitmap.width
        across, x, columns = _sampled(transfer.horizontal, self._width, stride)
        _, y, rows = _sampled(transfer.vertical, self._height, bitmap.height)
        charge_painting(across * len(rows))
        if not columns or not rows:
            return
        region = self.state.clip.within((x, y, x + len(columns), y + len(rows)))
        if not region.bands:
            return
        left, right = min(ends[0] for _, _, ends in region.bands), max(ends[-1] for _, _, ends in region.bands)
        chosen = columns[left - x : right - x]
        color_row, alpha_row = _row_reader(bitmap.run, chosen, 3), None
        if alpha is not None:
            alpha_row = _row_reader(lambda y, first, stop: alpha[y * stride + first : y * stride + stop], chosen, 1)
        height = max(1, BLENDED_PIXELS // (right - left))
        for top in range(region.bands[0][0], region.bands[-1][1], height):
            box = left, top, right, min(top + height, region.bands[-1][1])
            samples = rows[top - y : box[3] - y]
            blended = alpha_image(
                b"".join(map(color_row, samples)),
                self.surface.crop(box),
                b"".join(map(alpha_row, samples)) if alpha_row is not None else None,
                transfer.constant,
            )
            for part in region.clipped(box).rectangles():
                x0, y0, x1, y1 = part
                inside = blended if part == box else blended.crop((x0 - left, y0 - top, x1 - left, y1 - top))
                self.surface.paste(inside, part)

    def pat_blt(self, x, y, width, height, rop):
        operation = pattern_rop2(rop)
        if operation is None:
            return  # Native PatBlt rejects operations requiring a source.
        if self.state.mapping.rotated:
            corners = self.state.mapping.fixed_points(((x, y), (x + width, y), (x, y + height)))
            self._pattern_runs(self.contour_spans((parallelogram(corners),)), operation)
            return
        left, top = self.state.mapping.edge_point(x, y)
        # The far edges are 32-bit sums, which wrap.
        right, bottom = self.state.mapping.edge_point(int32(x + width), int32(y + height))
        # PatBlt orders mapped rectangle edges (unlike mirrored source blits).
        left, right = sorted((left, right))
        top, bottom = sorted((top, bottom))
        left, right = max(0, left), min(self._width, right)
        rows = range(max(0, top), min(self._height, bottom))
        self._pattern_runs(((y, left, right) for y in rows), operation)

    def _pattern_runs(self, runs, operation) -> None:
        """Paint row runs with a ROP2 of the brush, which counts as opaque in its gaps.

        Functions that do not depend on the pattern do not need a brush: they
        also paint with a null one, and between the marks of a hatched one.
        """
        brush = Brush((0, 0, 0)) if operation in (R2_BLACK, R2_NOT, R2_NOP, R2_WHITE) else self.state.brush
        self.brush_spans(runs, brush, operation=operation, opaque=True)

    def flood_fill(self, seed, color, mode):
        if self.state.brush.style == BS_NULL:
            return
        self.surface.searched = True
        width, height = self._width, self._height

        @cache
        def eligible(top):
            found = self.surface.matches(top, min(top + SEARCHED_ROWS, height), color)
            return found if mode == FLOODFILLSURFACE else found.translate(ZEROS)

        def eligible_row(y):
            top = y - y % SEARCHED_ROWS
            start = (y - top) * width
            found = eligible(top)[start : start + width]
            row = bytearray(width + 1)
            for left, right in self.state.clip.spans(y, 0, width, charged=False):
                row[left:right] = found[left:right]
            return row

        # Finish discovery before applying the brush/ROP: neither transparent
        # gaps nor a result equal to the source may affect connectivity.
        spans = flood_spans(height, seed, eligible_row)
        charge_painting(sum(min(3 * (right - left), FLOOD_WORK) for _, left, right in spans))
        self.brush_spans(spans, self.state.brush)

    def text_contour(self, contour, color, rectangle, options):
        self.text_contours(([(int(x * 16), int(y * 16)) for x, y in contour],), color, rectangle, options)

    def text_contours(self, contours, color, rectangle, options, *, fill_mode=ALTERNATE):
        runs = self.contour_spans(contours, fill_mode=fill_mode)
        if options & ETO_CLIPPED:
            left, top, right, bottom = rectangle
            runs = ((y, max(start, left), min(end, right)) for y, start, end in runs if top <= y < bottom)
        self.spans(runs, color, operation=R2_COPYPEN)

    def text_strokes(self, strokes, rectangle, options):
        for stroke in strokes:
            for start, end in pairwise(stroke):
                for x, y in cosmetic_line(start, end, self._width, self._height):
                    if options & ETO_CLIPPED and not (
                        rectangle[0] <= x < rectangle[2] and rectangle[1] <= y < rectangle[3]
                    ):
                        continue
                    self.pixel(x, y, self.state.text_color, operation=R2_COPYPEN)

    def text(self, layout, rectangle, options):
        def fill(bounds):
            if bounds is not None:
                left, top, right, bottom = bounds
                rows = range(max(0, top), min(self._height, bottom))
                self.spans(((y, left, right) for y in rows), self.state.background_color, operation=R2_COPYPEN)

        if options & ETO_OPAQUE:
            fill(rectangle)
        if layout.background is not None:
            self.text_contour(layout.background, self.state.background_color, rectangle, options)
        # Painting goes by the corner of each mask.
        glyphs = tuple((x + glyph.bearing[0], y + glyph.bearing[1], glyph) for x, y, glyph in layout.glyphs)
        surface = (0, 0, self._width, self._height)
        given, limited = rectangle if options & ETO_CLIPPED else surface, options
        drawn = set()
        backgrounds = [rectangle] * bool(options & ETO_OPAQUE)
        if layout.background is not None and _upright(layout.background):
            backgrounds.append(_bounds(layout.background))
        if layout.parts:
            # Calls of their own paint no background, so their ink blends as over anything else.
            backgrounds, glyphs = [], iter(glyphs)
            strings = [tuple(islice(glyphs, count)) for count in layout.parts]
        else:
            strings = [glyphs]
        for left, top, glyph in chain.from_iterable(
            _string_ink(string, self._width, self._height) for string in strings
        ):
            rectangle, options = given, limited
            if glyph.smoothing == "gray" and any(_within(glyph, left, top, box) for box in backgrounds):
                glyph = replace(glyph, smoothing="opaque gray")
            if glyph.clip is not None:
                near, far = zip(*((box[:2], box[2:]) for box in (surface, given, glyph.clip)), strict=True)
                rectangle = (*map(max, *near), *map(min, *far))
                options |= ETO_CLIPPED
            if glyph.outline is not None:
                # Drawing one again in the same place changes nothing.
                x, y = left - glyph.bearing[0], top - glyph.bearing[1]
                if (x, y, id(glyph)) not in drawn:
                    drawn.add((x, y, id(glyph)))
                    contours = tuple([(px + 16 * x, py + 16 * y) for px, py in polygon] for polygon in glyph.outline)
                    if glyph.stroked:
                        self.text_strokes(contours, rectangle, options)
                    else:
                        self.text_contours(contours, self.state.text_color, rectangle, options, fill_mode=WINDING)
                continue
            width, height = glyph.size
            columns = range(max(0, left), min(self._width, left + width))
            rows = range(max(0, top), min(self._height, top + height))
            if len(columns) * len(rows) >= BULK_GLYPH_PIXELS:
                charged = rows.start
                try:
                    for _ in rows:
                        charge_painting(len(columns))
                        charged += 1
                finally:
                    clipped = rectangle if options & ETO_CLIPPED else None
                    self._glyph_bitmap(glyph, left, top, columns, range(rows.start, charged), clipped)
                continue
            for y in rows:
                charge_painting(len(columns))
                for x in columns:
                    if options & ETO_CLIPPED and not (
                        rectangle[0] <= x < rectangle[2] and rectangle[1] <= y < rectangle[3]
                    ):
                        continue
                    index = ((y - top) * width + x - left) * glyph.channels
                    if glyph.smoothing is not None:
                        levels = glyph.pixels[index : index + glyph.channels]
                        if any(levels) and self.state.clip.contains(x, y):
                            foreground = self.state.palette.colorref(self.state.text_color)
                            self._pixels[x, y] = smoothed_pixel(foreground, self._pixels[x, y], levels, glyph.smoothing)
                        continue
                    if glyph.channels == 1 and glyph.pixels[index] in (0, 255):
                        if glyph.pixels[index]:
                            self.pixel(x, y, self.state.text_color, operation=13)
                    else:
                        coverage = (
                            (glyph.pixels[index],) * 3 if glyph.channels == 1 else glyph.pixels[index : index + 3]
                        )
                        foreground = self.state.palette.colorref(self.state.text_color)
                        background = self._pixels[x, y]
                        color = tuple(
                            (f * a + b * (255 - a) + 127) // 255
                            for f, b, a in zip(foreground, background, coverage, strict=True)
                        )
                        if self.state.clip.contains(x, y):
                            self._pixels[x, y] = color

    def _glyph_bitmap(self, glyph, left, top, columns, rows, rectangle):
        """Paint the part of a glyph bitmap in ``columns`` and ``rows`` as ``text`` does each pixel, all at once.

        ``rectangle``, if any, clips it too.
        """
        x0, x1, y0, y1 = columns.start, columns.stop, rows.start, rows.stop
        if rectangle is not None:
            x0, x1 = max(x0, rectangle[0]), min(x1, rectangle[2])
            y0, y1 = max(y0, rectangle[1]), min(y1, rectangle[3])
        if x0 >= x1 or y0 >= y1:
            return
        width, height = x1 - x0, y1 - y0
        box = (x0, y0, x1, y1)
        coverage = Image.frombytes("L" if glyph.channels == 1 else "RGB", glyph.size, glyph.pixels)
        coverage = coverage.crop((x0 - left, y0 - top, x1 - left, y1 - top))
        visible = bytearray(width * height)
        for y in range(y0, y1):
            at = (y - y0) * width - x0
            for start, end in self.state.clip.spans(y, x0, x1):
                visible[at + start : at + end] = b"\xff" * (end - start)
        visible = Image.frombytes("L", (width, height), bytes(visible))
        foreground = self.state.palette.colorref(self.state.text_color)
        surface = self.surface
        if glyph.smoothing is not None:
            under = surface.crop(box)
            surface.paste(_smoothed(coverage, under, foreground, glyph.smoothing), box, visible)
            return
        if glyph.channels == 1:
            plane = ImageChops.darker(coverage, visible)
            if not any(plane.histogram()[1:255]):
                surface.paste(foreground, box, plane)
                return
            planes = (plane,) * 3
        else:
            planes = tuple(ImageChops.darker(plane, visible) for plane in coverage.split())
        under = surface.crop(box).split()
        bands = [_covered(plane, band, f) for plane, band, f in zip(planes, under, foreground, strict=True)]
        surface.paste(Image.merge("RGB", bands), box)

    def decorations(self, layout, rectangle, options):
        for contour in layout.decorations:
            self.text_contour(contour, self.state.text_color, rectangle, options)

    def pixel(self, x: int, y: int, color: tuple[int, int, int], *, operation: int | None = None) -> None:
        if 0 <= x < self._width and 0 <= y < self._height and self.state.clip.contains(x, y):
            color = self.state.palette.colorref(color)
            operation = self.state.rop2 if operation is None else operation
            if operation == R2_COPYPEN:
                self._pixels[x, y] = color
                return
            destination = self._pixels[x, y]
            self._pixels[x, y] = rop2(operation, color, destination)

    def spans(self, runs, color: tuple[int, int, int], *, operation: int | None = None) -> None:
        """Paint ``(y, start, end)`` runs in one colour, as ``pixel`` would each pixel. They must not overlap."""
        operation = self.state.rop2 if operation is None else operation
        clip, height = self.state.clip, self._height
        # Within a single rectangle no run needs a search.
        shown = clip.rectangle_within((0, 0, self._width, height))
        left, top, right, bottom = shown or (0, 0, self._width, height)
        solid = SOLID_RUN if operation == R2_COPYPEN else MIXED_RUN
        pieces = []
        try:
            for y, start, end in runs:
                if not top <= y < bottom:
                    continue
                start, end = max(left, start), min(right, end)
                charge_painting(RUN_WORK + max(0, end - start) // solid)
                if shown is None:
                    pieces += [(y, *part) for part in clip.spans(y, start, end)]
                elif start < end:
                    pieces.append((y, start, end))
        finally:
            # What was charged is painted, even if the limit stops the rest.
            self._paint_pieces(pieces, operation, self.state.palette.colorref(color))

    def _paint_pieces(self, pieces, operation, color) -> None:
        """Paint visible runs. Starting to paint takes longer than most of them, so they share a mask if it is small."""
        if operation == R2_COPYPEN and sum(end - start for _, start, end in pieces) <= FEW_PIXELS:
            pixels = self._pixels
            for y, start, end in pieces:
                for x in range(start, end):
                    pixels[x, y] = color
            return
        table = operation != R2_COPYPEN and _rop2_table(operation, tuple(channel & 255 for channel in color))
        rows = max(1, BATCHED_PIXELS // self._width)
        bands: dict[int, list[tuple[int, int, int]]] = {}
        for piece in pieces:
            bands.setdefault(piece[0] // rows, []).append(piece)
        for band in bands.values():
            top, bottom = min(piece[0] for piece in band), max(piece[0] for piece in band) + 1
            left, right = min(piece[1] for piece in band), max(piece[2] for piece in band)
            width = right - left
            if not table and width * (bottom - top) > MASKED_PIXELS * len(band):
                for piece in band:
                    self.surface.fill_span(*piece, color)
                continue
            box = (left, top, right, bottom)
            self.surface.paste(self.surface.crop(box).point(table) if table else color, box, _mask(band, box))

    def hairline_rectangle(self, left, top, right, bottom):
        """Copy a solid one-pixel frame and optional fill inside half-open device bounds."""
        self.state.use_pen()
        bounds = max(left, 0), max(top, 0), min(right, self._width), min(bottom, self._height)
        if bounds[0] >= bounds[2] or bounds[1] >= bounds[3]:
            return
        fill = self._solid_color(self.state.brush)
        pen = self.state.palette.colorref(self.state.pen.color)
        paste = self.surface.paste
        for x0, y0, x1, y1 in self.state.clip.within(bounds).rectangles():
            charge_painting(2 * PAINTED_END_WORK)
            if fill is not None:
                paste(fill, (x0, y0, x1, y1))
            # A clipped piece has an outline only where it touches an original edge.
            if x0 == left:
                paste(pen, (x0, y0, x0 + 1, y1))
            if x1 == right:
                paste(pen, (x1 - 1, y0, x1, y1))
            if y0 == top:
                paste(pen, (x0, y0, x1, y0 + 1))
            if y1 == bottom:
                paste(pen, (x0, y1 - 1, x1, y1))

    def fill_box(self, left: int, top: int, right: int, bottom: int, brush: Brush | None) -> None:
        """Brush a half-open device rectangle with the current ROP2."""
        rows = range(max(0, top), min(self._height, bottom))
        self.brush_spans(((y, left, right) for y in rows), brush)

    def stroke_path(self, path: DevicePath, *, miter=False, extend=False) -> None:
        """Stroke a figure. One that ``extend``s the last line carries its pen's style on; others start it again."""
        self.stroke_paths((path,), miter=miter, extend=extend)

    def stroke_paths(self, paths, *, miter=False, extend=False) -> None:
        """Stroke the figures of one call, of which the first may ``extend`` the last line.

        The gaps of an opaque style are painted beneath the marks of all the
        figures, each as often as a figure passes it.
        """
        travelled = self.state.use_pen()
        starts = chain((travelled if extend else 0,), repeat(0))
        drawn = (
            (self._near_surface(path, miter=miter), start)
            for path, start in zip(paths, starts, strict=False)
            if self.strokes((path,), miter=miter)
        )
        if not self.realized_pen.cosmetic:
            # Geometric pens have no style gaps; the footprint of all the figures is painted once.
            self.pen_spans(self._stroke_spans(tuple(path for path, _ in drawn), miter=miter))
            return
        if not self.state.pen.styled:
            self._plain_pixels(chain.from_iterable(starmap(self._cosmetic_pixels, drawn)))
            return
        fragments = chain.from_iterable(starmap(self._cosmetic_fragments, drawn))
        beneath = self._opaque_gaps
        marks: dict[Point, int] = {}
        for pixel, mark in fragments:
            if not mark:
                self.pixel(*pixel, self.state.background_color)
            elif beneath:
                marks[pixel] = marks.get(pixel, 0) + 1
            else:
                self.pixel(*pixel, self.state.pen.color)
        for pixel, times in marks.items():
            for _ in range(times):
                self.pixel(*pixel, self.state.pen.color)

    def _plain_pixels(self, pixels) -> None:
        """Paint pixels in the colour of the pen, each as often as it comes."""
        shown = self.state.clip.rectangle_within((0, 0, self._width, self._height))
        if not shown or self.state.rop2 != R2_COPYPEN:
            for pixel in pixels:
                self.pixel(*pixel, self.state.pen.color)
            return
        left, top, right, bottom = shown
        color, canvas = self.state.palette.colorref(self.state.pen.color), self._pixels
        for pixel in pixels:
            if left <= pixel[0] < right and top <= pixel[1] < bottom:
                canvas[pixel] = color

    def shown(self, runs):
        """What the clip shows of row runs on the surface: rows, starts, ends, and masks if there are gaps between.

        The caller has charged them, each of their pixels.
        """
        for y, start, end in runs:
            parts = tuple(self.state.clip.spans(y, start, end, charged=False))
            if not parts:
                continue
            start, end, mask = parts[0][0], parts[-1][1], None
            if len(parts) > 1:
                mask = bytearray(end - start)
                for left, right in parts:
                    mask[left - start : right - start] = b"\xff" * (right - left)
            yield y, start, end, mask

    def has_brush_for(self, *operations) -> bool:
        """Whether the brush has colours, if any of some ROP3s reads it. A null one has none."""
        tables = [operation >> 16 & 255 for operation in operations if operation is not None]
        if all(table >> 4 == table & 15 for table in tables):
            return True
        return self.brush_color_at(0, 0, self.state.brush, opaque=True) is not None

    def rop_row(self, y, left, source, operation) -> bytes:
        """What a ROP3 makes of a row of RGB bytes, with a brush that ``has_brush_for`` it."""
        table = (operation >> 16) & 255
        if table == 0xCC:
            return source
        right = left + len(source) // 3
        pattern = self._pattern_row(y, left, right) if table >> 4 != table & 15 else bytes(len(source))
        return rop3_row(operation, pattern, source, self.surface.row(y, left, right))

    def _pattern_row(self, y, start, end) -> bytes:
        """The brush's colours for a row run, as RGB bytes."""
        brush = self.state.brush
        if (solid := self._solid_color(brush)) is not None:
            return bytes(channel & 255 for channel in solid) * (end - start)
        return self._opaque_brush_row(y, start, end)[0]

    @cached_property
    def _opaque_brush_row(self):
        return self._brush_row_reader(self.state.brush, opaque=True)

    def gradient_rectangle(self, corners, *, vertical: bool) -> None:
        """Shade a device rectangle between two corner colours along one axis.

        Each 16-bit channel advances by a floored step per pixel of 40
        fractional bits from the leading edge, and the top 8 bits are kept.
        An extent past 32 bits draws nothing.
        """
        first, second = corners
        axis = 1 if vertical else 0
        if first[axis] > second[axis]:
            first, second = second, first
        left, right = sorted((first[0], second[0]))
        top, bottom = sorted((first[1], second[1]))
        start, length = first[axis], second[axis] - first[axis]
        if not (0 < right - left < 2**31 and 0 < bottom - top < 2**31):
            return
        steps = tuple(((second[2 + c] - first[2 + c]) << 40) // length for c in range(3))

        def color(position):
            return tuple((first[2 + c] << 40) + (position - start) * steps[c] >> 48 & 255 for c in range(3))

        rows = range(max(top, 0), min(bottom, self._height))
        if vertical:
            for y in rows:
                self.spans(((y, left, right),), color(y), operation=R2_COPYPEN)
            return
        left, right = max(left, 0), min(right, self._width)
        if left >= right or not rows:
            return
        charge_painting((right - left) * len(rows))
        row = bytes(chain.from_iterable([color(x) for x in range(left, right)]))

        def pixels(boxes):
            return (row[3 * (start - left) : 3 * (end - left)] * (below - above) for start, above, end, below in boxes)

        shown = self.state.clip.rectangle_within((left, rows.start, right, rows.stop))
        if shown is None:
            self._paint_bands(((y, left, right) for y in rows), pixels)
            return
        start, above, end, below = shown
        if start < end:
            boxes = [(start, y, end, min(y + BAND_ROWS, below)) for y in range(above, below, BAND_ROWS)]
            for box, data in zip(boxes, pixels(boxes), strict=True):
                self.surface.paste(Image.frombytes("RGB", (end - start, box[3] - box[1]), data), box)

    def gradient_triangle(self, corners) -> None:
        """Shade a device triangle as native GradientFill does (see ``gradient.py``)."""
        rows, shading = triangle_rows(corners, 0, self._height)
        rows = [(y, max(left, 0), min(right, self._width)) for y, left, right in rows]
        size = sum([max(0, right - left) for _, left, right in rows])
        charge_painting(size)
        if size > SINGLE_PIXELS:
            self._paint_bands(rows, shading.pixels)
            return
        for y, left, right in rows:
            for x in range(left, right):
                self.pixel(x, y, shading.color(x, y), operation=R2_COPYPEN)

    def _paint_bands(self, rows, pixels) -> None:
        """Copy what the clip shows of ``(y, left, right)`` rows from boxes, whose RGB bytes ``pixels`` gives for a list.

        The caller has charged them, each of their pixels.
        """
        bands = list(_bands((y, *run) for y, *row in rows for run in self.state.clip.spans(y, *row, charged=False)))
        if bands:
            boxes, parts = zip(*bands, strict=True)
            for box, runs, data in zip(boxes, parts, pixels(boxes), strict=True):
                mask = _mask(runs, box)
                self.surface.paste(Image.frombytes("RGB", mask.size, data), box, mask)

    def pen_spans(self, runs) -> None:
        """Paint row runs of a geometric pen's footprint, through its brush if any."""
        pen = self.state.pen
        if pen.brush is None:
            self.spans(runs, pen.color)
        else:
            self.brush_spans(runs, pen.brush)

    @cached_property
    def realized_pen(self):
        return self.state.realize_pen()

    @property
    def _opaque_gaps(self) -> bool:
        """Whether the gaps of a style get the background colour. Those of an ExtCreatePen pen never do."""
        return self.state.opaque_background and not self.state.pen.cosmetic

    def _cosmetic_lines(self, path, position):
        """The lines of a one-pixel stroke that can show, each with its ``cosmetic_span`` and where that starts along
        the pen's style, which the figure starts at ``position``."""
        if self.state.pen.style == PS_NULL:
            return
        # The style counts from the first emitted GIQ pixel, not from the
        # floor of the figure's fractional geometric starting point.
        # Advance through unclipped spans so clipping never resets style.
        vertices = path.vertices
        plain = not self.state.pen.styled
        width, height = 16 * self._width + 16, 16 * self._height + 16
        charge_painting(4 * RUN_WORK * len(vertices))
        for start, end in pairwise(vertices):
            if plain and (
                (start[0] < -16 and end[0] < -16)
                or (start[1] < -16 and end[1] < -16)
                or (start[0] > width and end[0] > width)
                or (start[1] > height and end[1] > height)
            ):
                continue  # Wholly off the surface, and no style to advance.
            span = cosmetic_span(start, end)
            if span:
                charge_painting(RUN_WORK * min(len(span), self._width + self._height))
                yield start, end, span, position
                position += len(span)
        self.state.dash = (self.state.pen, position)

    def _cosmetic_pixels(self, path, position):
        """The pixels of a one-pixel line without a style."""
        lines = self._cosmetic_lines(path, position)
        return chain.from_iterable(
            cosmetic_line(start, end, self._width, self._height, span=span) for start, end, span, _ in lines
        )

    def _cosmetic_fragments(self, path, position):
        """The pixels of a one-pixel line and whether each is in a dash, from ``position`` pixels along its style."""
        opaque_gaps = self._opaque_gaps
        for start, end, span, first in self._cosmetic_lines(path, position):
            major = 1 if abs(end[1] - start[1]) > abs(end[0] - start[0]) else 0
            for pixel in cosmetic_line(start, end, self._width, self._height, span=span):
                if self._cosmetic_mark(first + span.step * (pixel[major] - span.start)):
                    yield pixel, True
                elif opaque_gaps:
                    yield pixel, False

    def _cosmetic_mark(self, phase: int) -> bool:
        pen = self.state.pen
        if pen.pattern:
            phase %= sum(pen.pattern)
            for index, length in enumerate(pen.pattern):
                if phase < length:
                    return index % 2 == 0
                phase -= length
            return False
        return not pen.styled or dash_is_foreground(pen.style, phase)

    @property
    def _dashed(self) -> bool:
        """Whether a wide pen has dashes, which only one from ExtCreatePen can have."""
        return self.state.pen.geometric and bool(self.state.pen.pattern)

    def widens(self, *, miter=False) -> bool:
        """Whether GDI can widen lines with the pen.

        Dashes, square caps and mitres are measured in world units, for which
        the transform needs an inverse.
        """
        shape = self.widen_shape
        measures = self._dashed or shape.cap == CAP_SQUARE or miter or shape.join == JOIN_MITER
        return not measures or self.state.mapping.inverts

    def strokes(self, paths: tuple[DevicePath, ...], *, miter=False) -> bool:
        """Whether the figures lie within a wide pen's bounds, past which GDI does not draw even their fill."""
        if self.state.pen.style == PS_NULL or self.realized_pen.cosmetic:
            return True
        box = union(path.extent for path in paths)
        if box is None:
            return True
        shape = self.widen_shape
        miter = miter or shape.join == JOIN_MITER
        return widened_box(box, self.state.stroke_reach(miter=miter)) is not None

    def stroke_region(self, paths: Iterable[DevicePath], *, miter=False) -> RegionMask:
        """The pixels that a stroke covers."""
        return RegionMask.from_runs(self._stroke_spans(tuple(paths), miter=miter))

    def _stroke_spans(self, paths: tuple[DevicePath, ...], *, miter=False) -> list[tuple[int, int, int]]:
        """The row runs that a stroke covers, in the order of their rows and columns."""
        if self.state.pen.style == PS_NULL:
            return []
        if self.realized_pen.cosmetic:
            lines = (line for path in paths for line in pairwise(path.vertices))
            pixels = {(y, x) for line in lines for x, y in cosmetic_line(*line, self._width, self._height)}
            return [(y, x, x + 1) for y, x in sorted(pixels)]
        if not self.widens(miter=miter):
            return []
        # Wide pens fill the widened outlines by winding.
        outlines = Outlines(self._width, self._height)
        self._widen_visible(paths, outlines, miter=miter)
        return outlines.runs()

    def _surface_box(self, miter=False) -> Box:
        """Beyond this box nothing that a stroke or fill of a figure marks reaches the surface.

        Round joins and caps stay within the pen's own extent on each axis.
        """
        pen = self.state.pen
        if pen.style == PS_NULL:
            across = down = 16
        elif self.realized_pen.cosmetic:
            across = down = 32
        elif miter or (self.widen_shape.join, self.widen_shape.cap) not in (
            (JOIN_ROUND, CAP_ROUND),
            (JOIN_ROUND, CAP_FLAT),
        ):
            across = down = self.widen_shape.dash_reach
        else:
            across, down = self.widen_shape.reach
        return -across, -down, 16 * self._width + across, 16 * self._height + down

    def _near_surface(self, path: DevicePath, *, miter=False) -> DevicePath:
        """The path, to be drawn on the surface: its curves flattened only near it.

        Not where a style runs along them, since every piece moves the style on.
        """
        pen = self.state.pen
        if path.straight or pen.styled and (pen.geometric or self.realized_pen.cosmetic):
            return path
        return replace(path, visible=self._surface_box(miter))

    def _reaches_surface(self, segments) -> bool:
        """Whether a dash could mark the surface."""
        points = [point for segment in segments for point in (segment.start, segment.end)]
        return not sides(points, self._dash_box)

    @cached_property
    def _dash_box(self) -> Box:
        reach = self.widen_shape.dash_reach
        return -reach, -reach, 16 * self._width + reach, 16 * self._height + reach

    def _dashes(self, segments, closed, visible=None):
        """A patterned geometric pen's dashes of one figure; see ``widener.dashes``."""
        pen = self.state.pen
        pattern = list(pen.pattern)
        if pen.cap != CAP_FLAT and pen.style != PS_USERSTYLE:
            # Predefined styles pull capped dash ends back; user styles do not.
            for index in range(0, len(pattern) - 1, 2):
                dash = max(0, pattern[index] - pen.width)
                pattern[index], pattern[index + 1] = dash, pattern[index + 1] + pattern[index] - dash
        return dashes(self.widen_shape, segments, pattern, closed=closed, visible=visible)

    @cached_property
    def widen_shape(self) -> PenShape:
        return self.state.pen_shape()

    def widened_outlines(self, paths: tuple[DevicePath, ...]) -> Iterator[Polygon]:
        """WidenPath's closed outlines, as the native widener builds them."""
        if self._dashed:
            dashes = (dash for path in paths for dash in self._dashes(widener_segments(path), path.closed))
            return (points for points, _, _ in widen_dashes(self.widen_shape, dashes))
        return (points for points, _ in widen(self.widen_shape, paths))

    def _widen_visible(self, paths: tuple[DevicePath, ...], outlines: Outlines, *, miter=False) -> None:
        """Add outlines that wind as WidenPath's do on the surface.

        Dashes that lie off the surface are left out. CreatePen's frames of
        rectangles are ``miter``, whatever the pen's joins.
        """
        box, picture = self._dash_box, self._picture_box
        if self._dashed:
            dashes = (dash for path in paths for dash in self._dashes(widener_segments(path), path.closed, box))
            dashes = (dash for dash in dashes if dash[0] and self._reaches_surface(dash[0]))
            for points, _, count in widen_dashes(self.widen_shape, dashes, box, picture):
                outlines.add(points, count)
            return
        shape = self.widen_shape.mitred if miter else self.widen_shape
        for points, _ in widen(shape, paths, self._surface_box(miter), picture):
            outlines.add(points)

    @cached_property
    def _picture_box(self) -> Box:
        """The box of the surface's pixel samples."""
        return 0, 0, 16 * (self._width - 1), 16 * (self._height - 1)

    def contour_spans(self, contours: tuple[Polygon, ...], *, fill_mode=ALTERNATE, counts=None):
        """The ``(y, start, end)`` covered runs, clipped to the image; ``counts`` as for ``coverage_spans``."""
        return spans_within(contours, self._width, self._height, fill_mode=fill_mode, counts=counts)

    def paint_polygons(self, paths: tuple[DevicePath, ...], *, miter=False, reserve_outline=False, brush=None) -> None:
        self.state.use_pen()
        if not self.strokes(paths, miter=miter):
            return
        brush = self.state.brush if brush is None else brush
        paths = made(partial(self._near_surface, miter=miter), paths)
        if not all(path.commands for path in paths):
            paths = tuple(path for path in paths if path.commands)
        contours = made(attrgetter("vertices"), paths)
        # Native copy-mode combined fill/stroke consumes the flattened contour.
        # Other ROP2 modes and stroke-only paths retain cubic tangents.
        if brush.style != BS_NULL and self.state.rop2 == R2_COPYPEN:
            paths = made(DevicePath.flattened, paths)
        fill = (
            ()
            if brush.style == BS_NULL
            else tuple(self.contour_spans(contours, fill_mode=self.state.polygon_fill_mode))
        )
        if self.realized_pen.cosmetic:
            # Cosmetic paths fill first, then emit the outline (including
            # repeated pixels). Only their styles need a solid outline for
            # the fill to leave out.
            outline = self._stroke_spans(paths, miter=miter) if fill and reserve_outline else ()
            self.brush_spans(self._unreserved(fill, outline) if outline else fill, brush)
            self.stroke_paths(paths)
            return
        # Wide combined paths exclude stroke coverage.
        outline = self._stroke_spans(paths, miter=miter)
        self.brush_spans(self._unreserved(fill, outline), brush)
        self.pen_spans(outline)

    @staticmethod
    def _unreserved(fill, outline):
        """What the runs of an outline leave of those of a fill."""
        reserved: dict[int, list[tuple[int, int]]] = {}
        for y, start, end in outline if fill else ():
            reserved.setdefault(y, []).append((start, end))
        for y, start, end in fill:
            row = reserved.get(y, ())
            at = bisect_right(row, start, key=itemgetter(1))
            while at < len(row) and row[at][0] < end:
                left, right = row[at]
                if start < left:
                    yield y, start, left
                start = right
                at += 1
            if start < end:
                yield y, start, end

    def brush_spans(self, runs, brush: Brush | None, *, operation: int | None = None, opaque: bool = False) -> None:
        """Paint row runs that do not overlap with a brush, as ``pixel`` would each pixel.

        ``operation`` replaces the current ROP2, and ``opaque`` the background
        mode that decides about the gaps of a hatch.
        """
        if brush is None or brush.style == BS_NULL:
            return
        solid = self._solid_color(brush)
        if solid:
            self.spans(runs, solid, operation=operation)
        else:
            pieces = []
            try:
                for y, start, end in runs:
                    start, end = max(0, start), min(self._width, end)
                    charge_painting(max(0, end - start))
                    if 0 <= y < self._height:
                        pieces += [(y, *part) for part in self.state.clip.spans(y, start, end)]
            finally:
                # What was charged is painted, even if the limit stops the rest.
                read = self._brush_row_reader(brush, opaque=opaque)
                self._paint_brush(pieces, read, self.state.rop2 if operation is None else operation)

    def _paint_brush(self, pieces, read, operation: int) -> None:
        """Paint visible runs with a brush that is not solid, whose rows ``read`` gives."""
        for box, runs in _bands(sorted(pieces, key=itemgetter(0))):
            left, top, right, bottom = box
            colors, shown = map(b"".join, zip(*(read(y, left, right) for y in range(top, bottom)), strict=True))
            mask = _mask(runs, box)
            if 0 in shown:
                mask = ImageChops.darker(mask, Image.frombytes("L", mask.size, shown))
            if operation != R2_COPYPEN:
                colors = rop2_row(operation, colors, self.surface.crop(box).tobytes())
            self.surface.paste(Image.frombytes("RGB", mask.size, colors), box, mask)

    def _solid_color(self, brush: Brush | None) -> tuple[int, int, int] | None:
        """The constant colour of a solid brush; otherwise None."""
        if brush is not None and brush.style == BS_SOLID:
            return self.state.palette.colorref(brush.color)
        return None

    def _brush_row_reader(self, brush, *, opaque=False):
        """A function from a row run to the brush there: RGB bytes, and 255 for each pixel, or 0 in transparent gaps."""
        pattern = brush.pattern
        width, height = (pattern.width, pattern.height) if pattern is not None else (8, 8)

        @lru_cache(maxsize=256)
        def tile(x, y, count):
            colors = [self.brush_color_at(x + column, y, brush, opaque=opaque) for column in range(count)]
            return (
                bytes(channel & 255 for color in colors for channel in color or (0, 0, 0)),
                bytes(0 if color is None else 255 for color in colors),
            )

        def read(y, start, end):
            # Device coordinates repeat at the tile period even with a nonzero origin.
            count = end - start
            colors, shown = tile(start % width, y % height, min(width, count))
            times = count // len(shown) + 1
            return (colors * times)[: 3 * count], (shown * times)[:count]

        return read

    def brush_color_at(
        self, x: int, y: int, brush: Brush | None, *, opaque: bool = False
    ) -> tuple[int, int, int] | None:
        if brush is None:
            return None
        if brush.style == BS_SOLID:
            return self.state.palette.colorref(brush.color)
        if brush.style == BS_NULL or not brush.realizable:
            return None
        # Patterns and hatches tile from the device brush origin.
        x, y = x - self.state.brush_origin[0], y - self.state.brush_origin[1]
        if brush.pattern is not None:
            px, py = x % brush.pattern.width, y % brush.pattern.height
            if isinstance(brush.pattern, DIBLayout):
                color = brush.pattern.color(brush.pattern.index(px, py))
                if not isinstance(color, tuple):  # Samples past a short table have no palette index.
                    color = self.state.palette.color(color)
            else:
                color = brush.pattern.pixel(px, py)
            if brush.monochrome:
                return self.state.palette.colorref(
                    self.state.background_color if color == (255, 255, 255) else self.state.text_color
                )
            return color
        if brush.hatch >= 8:
            # GDI's internal hatches 8 to 11 are solid in the current text or background colour.
            return self.state.palette.colorref(
                self.state.text_color if brush.hatch < 10 else self.state.background_color
            )
        # The six public hatches tile in device space. These phase offsets are
        # shared by all shapes, mapping modes and brush selections.
        horizontal = y % 8 == 3
        vertical = x % 8 == 4
        forward = (x - y) % 8 == 0
        backward = (x + y) % 8 == 7
        mark = (horizontal, vertical, forward, backward, horizontal or vertical, forward or backward)[brush.hatch]
        if mark:
            return self.state.palette.colorref(brush.color)
        return (
            self.state.palette.colorref(self.state.background_color) if opaque or self.state.opaque_background else None
        )
