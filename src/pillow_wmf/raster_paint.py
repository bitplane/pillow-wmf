"""Pixel painting against a surface and explicitly supplied drawing state."""

from dataclasses import dataclass, replace
from functools import cached_property, lru_cache, reduce
from itertools import pairwise
from operator import and_, itemgetter, or_
from struct import iter_unpack

from PIL import Image, ImageChops, ImageMath

from .bitmap import DIBLayout, RGBBitmap
from .blit import BlitAxis, SampleReducer, clipped_samples
from .constants import (
    ALTERNATE,
    BLACKONWHITE,
    BS_NULL,
    BS_SOLID,
    COLORONCOLOR,
    ETO_CLIPPED,
    ETO_OPAQUE,
    HALFTONE,
    OPAQUE,
    PS_NULL,
    PS_USERSTYLE,
    R2_COPYPEN,
    WINDING,
)
from .flood import flood_spans
from .geometry import Box, DevicePath, Polygon, charge_painting, coverage_spans, sides
from .gradient import triangle_spans
from .limits import FILTERED_PAINT, MAX_GATHERED_SAMPLES, SOLID_RUN
from .mapping import _int32
from .paint import pattern_rop2, rop2, rop2_row, rop3, rop3_row
from .raster_state import Brush, DrawingState
from .smoothing import CLEARTYPE_LEVELS, GRAY_LEVELS, channel_tables, combined_cleartype, combined_gray, smoothed_pixel
from .stroke import (
    cosmetic_line,
    cosmetic_span,
    dash_is_foreground,
    join_outline,
    realize_pen,
    realize_transformed_pen,
    widen_segment,
)
from .surface import Surface
from .widen import CAP_FLAT, CAP_ROUND, JOIN_MITER, JOIN_ROUND, PenShape, perpendicular
from .widen import outline as widen_outline
from .widener import dashes, widen, widen_dashes
from .widener import segments as widener_segments

# From this many pixels, a glyph bitmap is painted with whole-image operations. They take longer for smaller ones,
# up to five times for gray text.
BULK_GLYPH_PIXELS = 64


def _covered(coverage: Image.Image, under: Image.Image, foreground: int) -> Image.Image:
    """``text``'s blend of one channel, ``(f * a + b * (255 - a) + 127) // 255``, for every pixel at once."""
    return ImageMath.lambda_eval(
        lambda m: m["convert"]((m["a"] * foreground + m["b"] * (255 - m["a"]) + 127) / 255, "L"), a=coverage, b=under
    )


# For each level, a table that marks the pixels at that level.
_LEVEL_MASKS = tuple(bytes(255 * (value == level) for value in range(256)) for level in range(GRAY_LEVELS + 1))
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


def _smoothed(levels: Image.Image, under: Image.Image, foreground, smoothing: str) -> Image.Image:
    """``smoothed_pixel`` for every pixel at once: ``levels`` of ClearType ("RGB") or gray ("L") ink over ``under``."""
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


@lru_cache(maxsize=64)
def _rop2_table(operation: int, color: tuple[int, int, int]) -> tuple[int, ...]:
    """What ``rop2`` with a constant colour does to each value of each channel, as an RGB point table."""
    return tuple(rop2(operation, color, (value, value, value))[channel] for channel in range(3) for value in range(256))


def _nudged_index(numerator, det, step):
    """Floor of ``numerator / det`` at x + epsilon, where ``step`` is the
    numerator's change per device pixel along x: an exact boundary falls to
    the lower index only when the coordinate decreases along device x."""
    index, remainder = divmod(numerator, det)
    return index - (remainder == 0 and step * det < 0)


@dataclass
class RasterPainter:
    """Paint one operation against stable pen/mapping state; never retain across calls."""

    surface: Surface
    state: DrawingState

    def __post_init__(self):
        self._pixels = self.surface.pixels()
        self._width, self._height = self.surface.width, self.surface.height

    def source_blt(
        self,
        bitmap,
        horizontal,
        vertical,
        operation,
        *,
        pad_bounds=None,
        transparent=None,
        mask=None,
        mode=None,
        blend=None,
    ):
        """Apply a realized source. ``transparent`` skips source pixels of that colour.

        ``mask`` is ``(sample, background)``: where ``sample(sx, sy)`` is false
        the ``background`` ROP3 applies instead of ``operation``. A copy's
        ``blend(source, destination, x, y)`` gives each pixel written.
        """
        coverage = getattr(bitmap, "coverage", None)
        table = (operation >> 16) & 255
        if (
            table == 0xCC
            and coverage is None
            and mask is None
            and transparent is None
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
        reducer = SampleReducer(bitmap, combine) if coverage is None and type(bitmap) is RGBBitmap else None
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
        if mask is not None:
            mask_horizontal = replace(horizontal, limit=1 << 30) if hasattr(horizontal, "limit") else horizontal
            mask_vertical = replace(vertical, limit=1 << 30) if hasattr(vertical, "limit") else vertical
            raw_columns = [mask_horizontal.samples(x, mode) for x in columns]
        column_samples = [clipped_samples(horizontal.samples(x, mode), width) for x in columns]
        cost = len(columns) * (1 if type(bitmap) is RGBBitmap else FILTERED_PAINT)
        rows = None
        if reducer is not None and mask is None and transparent is None and blend is None:
            rows = self._source_rows(
                reducer, columns, column_samples, source_left, source_right, pad_bounds is not None
            )
        for y in range(max(0, top), min(self._height, bottom)):
            charge_painting(cost)
            if mask is not None:
                raw_rows = mask_vertical.samples(y, mode)
            row_samples = clipped_samples(vertical.samples(y, mode), height)
            in_rows = source_top <= y < source_bottom
            if rows is not None:
                line = rows(row_samples if in_rows and row_samples else None)
                if line is None or self._combine_row(y, *line, operation, needs_pattern):
                    continue
            for start, end in clip.spans(y, columns.start, columns.stop):
                for x in range(start, end):
                    xs = column_samples[x - columns.start]
                    op, op_table = operation, table
                    # The mask covers the transfer rectangle; outside it, its bits are 0.
                    if mask is not None:
                        raw_xs = raw_columns[x - columns.start]
                        if not (raw_rows and raw_xs and mask[0](raw_xs[0], raw_rows[0])):
                            op = mask[1]
                            op_table = (op >> 16) & 255
                    if len(xs) == 1 and len(row_samples) == 1:
                        sx, sy = xs[0], row_samples[0]
                        source = bitmap.pixel(sx, sy) if coverage is None or coverage[sy * width + sx] else None
                    elif reducer is not None:
                        source = reducer.pixel(xs, row_samples)
                    else:
                        samples = (
                            bitmap.pixel(sx, sy)
                            for sy in row_samples
                            for sx in xs
                            if coverage is None or coverage[sy * width + sx]
                        )
                        source = next(samples, None)
                        for sample in samples:
                            source = tuple(combine(a, b) for a, b in zip(source, sample, strict=True))
                    in_source = source is not None and in_rows and source_left <= x < source_right
                    if not in_source and pad_bounds is None:
                        continue
                    source = source if in_source else (0, 0, 0)
                    if transparent is not None and tuple(channel & 255 for channel in source) == transparent:
                        continue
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
    def _source_rows(reducer, columns, samples, left, right, padded):
        """A function from source rows, or None, to what a transfer reads of them: (first column, RGB bytes).

        ``samples`` are the source columns of each of ``columns``, and the
        source lies from ``left`` to ``right``; ``padded`` puts black around
        it. None for columns that only a pixel by pixel transfer can do.
        """
        inside = [
            number for number, (x, xs) in enumerate(zip(columns, samples, strict=True)) if xs and left <= x < right
        ]
        bitmap, chosen = reducer.bitmap, [samples[number] for number in inside]
        most = max(map(len, chosen), default=0)
        if len(columns) * max(most, 1) > MAX_GATHERED_SAMPLES or inside and len(inside) != inside[-1] + 1 - inside[0]:
            return None
        near = inside[0] if inside else len(columns)
        before, after = bytes(3 * near), bytes(3 * (len(columns) - near - len(inside)))
        stride, first = 3 * bitmap.width, chosen[0][0] if chosen else 0
        if most == 1 and all(xs[0] == first + number for number, xs in enumerate(chosen)):
            gather = [itemgetter(slice(3 * first, 3 * (first + len(chosen))))]
        else:
            # A column with fewer samples than others repeats its last one.
            gather = [
                itemgetter(*(3 * xs[min(depth, len(xs) - 1)] + channel for xs in chosen for channel in range(3)))
                for depth in range(most)
            ]

        @lru_cache(maxsize=1)  # An enlargement repeats its rows.
        def read(rows):
            if rows is None or not inside:
                return (columns.start, bytes(3 * len(columns))) if padded else None
            if len(rows) > 1 or most > 1:
                data = reducer.combined_row(rows)
            else:
                data = bitmap.pixels[rows[0] * stride : (rows[0] + 1) * stride]
            lines = [bytes(part(data)) for part in gather]
            if most > 1:
                joined = reduce(reducer.operation, (int.from_bytes(line) for line in lines))
                lines = [joined.to_bytes(3 * len(chosen))]
            return (columns.start, before + lines[0] + after) if padded else (columns.start + near, lines[0])

        return read

    def _combine_row(self, y, left, source, operation, needs_pattern) -> bool:
        """Transfer a row of RGB bytes through a ROP3. False if a pixel has no pattern, with nothing done."""
        table = (operation >> 16) & 255
        if table == 0xAA or not source:
            return True  # The destination is unchanged.
        brush, spans = self.state.brush, tuple(self.state.clip.spans(y, left, left + len(source) // 3))
        solid = self._solid_color(brush) if needs_pattern else (0, 0, 0)
        patterns = []
        for start, end in spans if table != 0xCC else ():
            if solid is not None:
                patterns.append(bytes(channel & 255 for channel in solid) * (end - start))
                continue
            colors = [self.brush_color_at(x, y, brush, opaque=True) for x in range(start, end)]
            if None in colors:
                return False
            patterns.append(bytes(channel & 255 for color in colors for channel in color))
        for number, (start, end) in enumerate(spans):
            data = source[3 * (start - left) : 3 * (end - left)]
            if table != 0xCC:
                data = rop3_row(operation, patterns[number], data, self.surface.row(y, start, end))
            self.surface.put_row(y, start, data)
        return True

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
        read = bitmap.pixel
        read_row = getattr(bitmap, "row_pixels", None)
        columns, rows = (
            axis.source_range(start, stop) for axis, start, stop in ((horizontal, left, right), (vertical, top, bottom))
        )
        reduced = getattr(bitmap, "reduced_rows", lambda *_: None)(columns, rows)
        cost = max(0, right - left) * (1 if type(bitmap) is RGBBitmap else FILTERED_PAINT)
        for y in range(top, bottom):
            charge_painting(cost)
            sy = vertical.source + (y - vertical.destination) * vertical.step
            if reduced is not None:
                data = reduced(sy)
                if horizontal.step < 0:
                    data = b"".join(data[at : at + 3] for at in range(len(data) - 3, -1, -3))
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
                if blend is None and type(bitmap) is RGBBitmap and horizontal.step == 1:
                    at = 3 * (sy * bitmap.width + sx)
                    self.surface.put_row(y, start, bitmap.pixels[at : at + 3 * (end - start)])
                    continue
                if read_row is not None:
                    columns = range(sx, sx + (end - start) * horizontal.step, horizontal.step)
                    for x, color in zip(range(start, end), read_row(columns, sy), strict=True):
                        self._pixels[x, y] = color if blend is None else blend(color, self._pixels[x, y], x, y)
                    continue
                for x in range(start, end):
                    r, g, b = read(sx, sy) if blend is None else blend(read(sx, sy), self._pixels[x, y], x, y)
                    self._pixels[x, y] = r & 255, g & 255, b & 255
                    sx += horizontal.step

    def alpha_blt(self, bitmap, alpha, horizontal, vertical, constant, blend):
        """Composite a stretched source; ``alpha`` is per-pixel or None for ``constant`` only.

        ``blend(source, destination, source_alpha, constant)`` combines one pixel.
        """
        width, height = bitmap.width, bitmap.height
        pixels, clip = self._pixels, self.state.clip
        left, right = horizontal.destination, horizontal.destination + horizontal.length
        top, bottom = vertical.destination, vertical.destination + vertical.length
        columns = range(max(0, left), min(self._width, right))
        column_samples = [
            next((sx for sx in horizontal.samples(x, COLORONCOLOR) if 0 <= sx < width), None) for x in columns
        ]
        for y in range(max(0, top), min(self._height, bottom)):
            sy = next((sy for sy in vertical.samples(y, COLORONCOLOR) if 0 <= sy < height), None)
            if sy is None:
                continue
            charge_painting(len(columns))
            for x, sx in zip(columns, column_samples, strict=True):
                if sx is None or not clip.contains(x, y):
                    continue
                source = bitmap.pixel(sx, sy)
                source_alpha = alpha[sy * width + sx] if alpha is not None else None
                destination = pixels[x, y]
                pixels[x, y] = blend(source, destination, source_alpha, constant)

    def pat_blt(self, x, y, width, height, rop):
        operation = pattern_rop2(rop)
        if operation is None:
            return  # Native PatBlt rejects operations requiring a source.
        left, top = self.state.mapping.edge_point(x, y)
        # The far edges are 32-bit sums, which wrap.
        right, bottom = self.state.mapping.edge_point(_int32(x + width), _int32(y + height))
        # PatBlt orders mapped rectangle edges (unlike mirrored source blits).
        left, right = sorted((left, right))
        top, bottom = sorted((top, bottom))
        # Pattern-independent functions do not need a brush, including a null
        # brush or transparent hatch gaps. A solid brush is one colour.
        constant = (0, 0, 0) if operation in (1, 6, 11, 16) else self._solid_color(self.state.brush)
        rows = range(max(0, top), min(self._height, bottom))
        if constant is not None:
            for py in rows:
                self.span(py, left, right, constant, operation=operation)
            return
        sample = self._brush_sampler(self.state.brush, opaque=True)
        columns = range(max(0, left), min(self._width, right))
        for py in rows:
            charge_painting(len(columns))
            for px in columns:
                paint = sample(px, py)
                if paint is not None:
                    self.pixel(px, py, paint, operation=operation)

    def flood_fill(self, seed, color, mode):
        if self.state.brush.style == BS_NULL:
            return
        pixels = self._pixels

        def eligible(x, y):
            return self.state.clip.contains(x, y) and ((pixels[x, y] == color) == (mode == 1))

        # Finish discovery before applying the brush/ROP: neither transparent
        # gaps nor a result equal to the source may affect connectivity.
        spans = flood_spans(self._width, self._height, seed, eligible)
        solid = self._solid_color(self.state.brush)
        for y, left, right in spans:
            charge_painting(3 * (right - left))  # Discovery looked at each pixel and its neighbours.
            if solid:
                self.span(y, left, right, solid)
                continue
            for x in range(left, right):
                paint = self.brush_color_at(x, y, self.state.brush)
                if paint is not None:
                    self.pixel(x, y, paint)

    def text_contour(self, contour, color, rectangle, options):
        self.text_contours(([(int(x * 16), int(y * 16)) for x, y in contour],), color, rectangle, options)

    def text_contours(self, contours, color, rectangle, options, *, fill_mode=ALTERNATE):
        for y, start, end in self.contour_spans(contours, fill_mode=fill_mode):
            if options & ETO_CLIPPED:
                if not rectangle[1] <= y < rectangle[3]:
                    continue
                start, end = max(start, rectangle[0]), min(end, rectangle[2])
                if start >= end:
                    continue
            self.span(y, start, end, color, operation=R2_COPYPEN)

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
                for y in range(max(0, top), min(self._height, bottom)):
                    self.span(y, left, right, self.state.background_color, operation=R2_COPYPEN)

        if options & ETO_OPAQUE:
            fill(rectangle)
        if layout.background is not None:
            self.text_contour(layout.background, self.state.background_color, rectangle, options)
        surface = (0, 0, self._width, self._height)
        given = rectangle if options & ETO_CLIPPED else surface
        drawn = set()
        backgrounds = [rectangle] * bool(options & ETO_OPAQUE)
        if layout.background is not None and _upright(layout.background):
            backgrounds.append(_bounds(layout.background))
        for left, top, glyph in _string_ink(layout.glyphs, self._width, self._height):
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
        image = self.surface.image
        if glyph.smoothing is not None:
            under = image.crop(box)
            image.paste(_smoothed(coverage, under, foreground, glyph.smoothing), box, visible)
            return
        if glyph.channels == 1:
            plane = ImageChops.darker(coverage, visible)
            if not any(plane.histogram()[1:255]):
                image.paste(foreground, box, plane)
                return
            planes = (plane,) * 3
        else:
            planes = tuple(ImageChops.darker(plane, visible) for plane in coverage.split())
        under = image.crop(box).split()
        bands = [_covered(plane, band, f) for plane, band, f in zip(planes, under, foreground, strict=True)]
        image.paste(Image.merge("RGB", bands), box)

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

    def span(self, y: int, start: int, end: int, color: tuple[int, int, int], *, operation: int | None = None) -> None:
        """Paint the row run ``[start, end)`` in one colour, as ``pixel`` would each pixel."""
        if not 0 <= y < self._height:
            return
        start, end = max(0, start), min(self._width, end)
        operation = self.state.rop2 if operation is None else operation
        charge_painting(1 + max(0, end - start) // SOLID_RUN)
        if operation != R2_COPYPEN:
            charge_painting(max(0, end - start))
            if start >= end:
                return
            color = bytes(channel & 255 for channel in self.state.palette.colorref(color))
            for left, right in self.state.clip.spans(y, start, end):
                under = self.surface.row(y, left, right)
                self.surface.put_row(y, left, rop2_row(operation, color * (right - left), under))
            return
        color = self.state.palette.colorref(color)
        for left, right in self.state.clip.spans(y, start, end):
            self.surface.fill_span(y, left, right, color)

    def spans(self, runs, color: tuple[int, int, int]) -> None:
        """Paint row runs in one colour with the current ROP2, as ``span`` would each.

        The runs must not overlap. A raster operation other than copying
        changes each pixel through a table of what it does to each value of
        a channel, which Pillow applies to the runs of many rows at once.
        """
        operation = self.state.rop2
        if operation == R2_COPYPEN:
            for y, start, end in runs:
                self.span(y, start, end, color)
            return
        pieces = []
        try:
            for y, start, end in runs:
                if not 0 <= y < self._height:
                    continue
                start, end = max(0, start), min(self._width, end)
                charge_painting(1 + max(0, end - start) // SOLID_RUN)
                charge_painting(max(0, end - start))
                if start < end:
                    pieces.extend((y, left, right) for left, right in self.state.clip.spans(y, start, end))
        finally:
            # What was charged is painted, even if the limit stops the rest.
            if pieces:
                self._rop2_pieces(pieces, operation, self.state.palette.colorref(color))

    def _rop2_pieces(self, pieces, operation, color) -> None:
        table = _rop2_table(operation, tuple(channel & 255 for channel in color))
        image = self.surface.image
        rows = max(1, BATCHED_PIXELS // self._width)
        bands: dict[int, list[tuple[int, int, int]]] = {}
        for piece in pieces:
            bands.setdefault(piece[0] // rows, []).append(piece)
        for band in bands.values():
            top, bottom = min(piece[0] for piece in band), max(piece[0] for piece in band) + 1
            left, right = min(piece[1] for piece in band), max(piece[2] for piece in band)
            width = right - left
            mask = bytearray(width * (bottom - top))
            for y, start, end in band:
                at = (y - top) * width - left
                mask[at + start : at + end] = b"\xff" * (end - start)
            box = (left, top, right, bottom)
            image.paste(image.crop(box).point(table), box, Image.frombytes("L", (width, bottom - top), bytes(mask)))

    def hairline_rectangle(self, left, top, right, bottom):
        """Copy a solid one-pixel frame and optional fill inside half-open device bounds."""
        bounds = max(left, 0), max(top, 0), min(right, self._width), min(bottom, self._height)
        if bounds[0] >= bounds[2] or bounds[1] >= bounds[3]:
            return
        fill = self._solid_color(self.state.brush)
        pen = self.state.palette.colorref(self.state.pen.color)
        paste = self.surface.image.paste
        for x0, y0, x1, y1 in self.state.clip.within(bounds).rectangles():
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
        solid = self._solid_color(brush)
        for y in range(max(0, top), min(self._height, bottom)):
            if solid:
                self.span(y, left, right, solid)
                continue
            charge_painting(max(0, min(self._width, right) - max(0, left)))
            period = brush.pattern.width if brush is not None and brush.pattern is not None else 8
            self._brush_row(y, left, right, lambda x, y: self.brush_color_at(x, y, brush), period)

    def stroke_path(self, path: DevicePath, *, miter=False) -> None:
        path = self._near_surface(path, miter=miter)
        if self.realized_pen.cosmetic:
            # Opaque style gaps are painted beneath foreground marks, even
            # when the figure retraces itself. Keep multiplicity in each pass.
            passes = (
                (False, True)
                if (self.state.pen.style in range(1, 5) or self.state.pen.pattern) and self._opaque_gaps
                else (True,)
            )
            fragments = self._cosmetic_fragments((path,))
            if len(passes) > 1:
                fragments = list(fragments)
            for foreground in passes:
                for (x, y), mark in fragments:
                    if mark == foreground:
                        self.pixel(x, y, self.state.pen.color if foreground else self.state.background_color)
            return
        # Geometric pens have no style gaps; their footprint is one set.
        for x, y in self._stroke_pixels((path,), miter=miter):
            self.pen_pixel(x, y)

    def plg_blt(self, source, corners, rectangle, sample=None) -> None:
        """Copy a source rectangle onto a 28.4 parallelogram.

        ``corners`` are the destination of the source's upper-left,
        upper-right and lower-left corners. Each pixel inverts the mapping
        at its integer point nudged right along device x, so a source
        column or row on an exact boundary is the one just to the right of
        the point. ``sample`` decides per source pixel whether a mask lets
        it through.
        """
        (x0, y0), (x1, y1), (x2, y2) = corners
        ax, ay, bx, by = x1 - x0, y1 - y0, x2 - x0, y2 - y0
        det = ax * by - ay * bx
        if not det:
            return
        left, top, width, height = rectangle
        xs, ys = (x0, x1, x2, x1 + x2 - x0), (y0, y1, y2, y1 + y2 - y0)
        columns = range(max(0, min(xs) // 16), min(self._width, max(xs) // 16 + 1))
        for y in range(max(0, min(ys) // 16), min(self._height, max(ys) // 16 + 1)):
            charge_painting(len(columns))
            for x in columns:
                dx, dy = 16 * x - x0, 16 * y - y0
                u = _nudged_index((dx * by - dy * bx) * width, det, by)
                v = _nudged_index((ax * dy - ay * dx) * height, det, -ay)
                if not (0 <= u < width and 0 <= v < height):
                    continue
                u, v = left + u, top + v
                if sample is None or sample(u, v):
                    self.pixel(x, y, source.pixel(u, v), operation=R2_COPYPEN)

    def _parallelogram_spans(self, corners):
        (x0, y0), (x1, y1), (x2, y2) = corners
        polygon = ((x0, y0), (x1, y1), (x1 + x2 - x0, y1 + y2 - y0), (x2, y2))
        return self.contour_spans((polygon,))

    def transform_blt(self, source, corners, rectangle, rop, *, mask=None, background_rop=None, blend=None) -> None:
        """A transfer under a rotating or shearing transform.

        It covers the polygon fill of its 28.4 destination parallelogram,
        and each pixel takes the source sample at the floor of its inverted
        integer point, nudged right along device x to break ties; samples
        clamp into the source rectangle. ``mask`` chooses ``rop`` or ``background_rop`` per
        source pixel, as MaskBlt does.
        """
        (x0, y0), (x1, y1), (x2, y2) = corners
        ax, ay, bx, by = x1 - x0, y1 - y0, x2 - x0, y2 - y0
        det = ax * by - ay * bx
        if not det:
            return
        left, top, width, height = rectangle
        brush = self.state.brush

        for y, start, end in self._parallelogram_spans(corners):
            charge_painting(end - start)
            for x in range(start, end):
                if not self.state.clip.contains(x, y):
                    continue
                dx, dy = 16 * x - x0, 16 * y - y0
                u = _nudged_index((dx * by - dy * bx) * width, det, by)
                v = _nudged_index((ax * dy - ay * dx) * height, det, -ay)
                u, v = min(width - 1, max(0, u)), min(height - 1, max(0, v))
                sample = source.pixel(left + u, top + v)
                if blend is not None:
                    paint = blend(sample, self._pixels[x, y], left + u, top + v)
                    if paint is not None:
                        self._pixels[x, y] = paint
                    continue
                operation = rop if mask is None or mask(left + u, top + v) else background_rop
                if (operation >> 16) & 255 == 0xCC:
                    self._pixels[x, y] = sample
                    continue
                pattern = self.brush_color_at(x, y, brush, opaque=True) or (0, 0, 0)
                self._pixels[x, y] = rop3(operation, pattern, sample, self._pixels[x, y])

    def transform_pat_blt(self, corners, rop) -> None:
        """PatBlt under a rotating transform: the brush fills the parallelogram."""
        operation = pattern_rop2(rop)
        if operation is None:
            return
        constant = (0, 0, 0) if operation in (1, 6, 11, 16) else None
        for y, start, end in self._parallelogram_spans(corners):
            charge_painting(end - start)
            for x in range(start, end):
                paint = constant or self.brush_color_at(x, y, self.state.brush, opaque=True)
                if paint is not None:
                    self.pixel(x, y, paint, operation=operation)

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
        rows = range(max(top, 0), min(bottom, self._height))
        for position in rows if vertical else range(max(left, 0), min(right, self._width)):
            offset = position - start
            color = tuple((first[2 + c] << 40) + offset * steps[c] >> 48 & 255 for c in range(3))
            if vertical:
                self.span(position, left, right, color, operation=R2_COPYPEN)
            else:
                charge_painting(len(rows))
                for y in rows:
                    self.pixel(position, y, color, operation=R2_COPYPEN)

    def gradient_triangle(self, corners) -> None:
        """Shade a device triangle as native GradientFill does (see ``gradient.py``)."""
        for y, left, right, colour in triangle_spans(corners, 0, self._height):
            columns = range(max(left, 0), min(right, self._width))
            charge_painting(len(columns))
            for x in columns:
                self.pixel(x, y, colour(x), operation=R2_COPYPEN)

    def pen_pixel(self, x: int, y: int) -> None:
        """Paint one pixel of a geometric pen footprint, through its brush if any."""
        brush = self.state.pen.brush
        if brush is None:
            self.pixel(x, y, self.state.pen.color)
            return
        color = self.brush_color_at(x, y, brush)
        if color is not None:
            self.pixel(x, y, color)

    @cached_property
    def realized_pen(self):
        mapping = self.state.mapping
        if mapping.rotated:
            pen = realize_transformed_pen(self.state.pen.width, mapping, geometric=self.state.pen.geometric)
        else:
            # A geometric pen is never a hairline, however thin it is across.
            pen = realize_pen(self.state.pen.width, *mapping.linear_scale, hairline=not self.state.pen.geometric)
        # Geometric pens are widened even below the cosmetic hairline width.
        return replace(pen, cosmetic=False) if self.state.pen.geometric else pen

    @cached_property
    def pen_shape(self) -> PenShape | None:
        """Outline construction for geometric caps and joins other than round."""
        pen = self.state.pen
        if not pen.geometric or (pen.cap == CAP_ROUND and pen.join == JOIN_ROUND):
            return None
        sx, sy = self.state.mapping.linear_scale
        return PenShape(
            self.realized_pen,
            (8 * pen.width * sx, 8 * pen.width * sy),
            (float(sx), float(sy)),
            pen.cap,
            pen.join,
            self.state.miter_limit,
            tuple(float(value) for value in self.state.mapping.device_world[:4])
            if self.state.mapping.rotated
            else None,
            pen.width,
        )

    @property
    def _opaque_gaps(self) -> bool:
        """Whether the gaps of a style get the background colour. Those of an ExtCreatePen pen never do."""
        return self.state.background_mode == OPAQUE and not self.state.pen.cosmetic

    def _cosmetic_fragments(self, paths):
        if self.state.pen.style == PS_NULL:
            return
        opaque_gaps = self._opaque_gaps
        for path in paths:
            # A figure starts at phase zero on its first emitted GIQ pixel,
            # not at the floor of its fractional geometric starting point.
            # Advance through unclipped spans so clipping never resets style.
            position = 0
            segments = zip(path.vertices, path.vertices[1:], strict=False)
            plain = not self.state.pen.pattern and self.state.pen.style in (0, 6)
            width, height = 16 * self._width + 16, 16 * self._height + 16
            for start, end in segments:
                if plain and (
                    (start[0] < -16 and end[0] < -16)
                    or (start[1] < -16 and end[1] < -16)
                    or (start[0] > width and end[0] > width)
                    or (start[1] > height and end[1] > height)
                ):
                    continue  # Wholly off the surface, and no style to advance.
                span = cosmetic_span(start, end)
                major = 1 if abs(end[1] - start[1]) > abs(end[0] - start[0]) else 0
                if not span:
                    continue
                charge_painting(min(len(span), self._width + self._height))
                for pixel in cosmetic_line(start, end, self._width, self._height, span=span):
                    phase = position + span.step * (pixel[major] - span.start)
                    if self._cosmetic_mark(phase):
                        yield pixel, True
                    elif opaque_gaps:
                        yield pixel, False
                position += len(span)

    def _cosmetic_mark(self, phase: int) -> bool:
        pen = self.state.pen
        if pen.pattern:
            phase %= sum(pen.pattern)
            for index, length in enumerate(pen.pattern):
                if phase < length:
                    return index % 2 == 0
                phase -= length
            return False
        return pen.style in (0, 6) or dash_is_foreground(pen.style, phase)

    def _stroke_pixels(self, paths: tuple[DevicePath, ...], *, miter=False) -> set[tuple[int, int]]:
        if self.state.pen.style == PS_NULL:
            return set()
        pixels: set[tuple[int, int]] = set()
        if not self.realized_pen.cosmetic and not miter:
            # Wide pens fill the widened outlines by winding.
            contours, counts = self._visible_outlines(paths)
            return set(self.contour_pixels(contours, fill_mode=WINDING, counts=counts))
        for path in paths:
            pixels.update(self._figure_pixels(path.segments, path.closed, miter=miter))
        return pixels

    @cached_property
    def _dash_reach(self):
        """How far a dash can mark pixels beyond its line, for its width, caps and miters."""
        reach = max(abs(value) for vertex in self.realized_pen.vertices for value in vertex)
        return reach * max(2, self.state.miter_limit) + 64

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
            across = down = self._dash_reach
        else:
            vertices = self.realized_pen.vertices
            across, down = (max(abs(vertex[axis]) for vertex in vertices) + 64 for axis in (0, 1))
        return -across, -down, 16 * self._width + across, 16 * self._height + down

    def _near_surface(self, path: DevicePath, *, miter=False) -> DevicePath:
        """The path, to be drawn on the surface: its curves flattened only near it.

        Not where a style runs along them, since every piece moves the style on.
        """
        pen = self.state.pen
        if pen.style != PS_NULL and (
            pen.geometric and pen.pattern if not self.realized_pen.cosmetic else pen.pattern or pen.style not in (0, 6)
        ):
            return path
        return replace(path, visible=self._surface_box(miter))

    def _reaches_surface(self, segments) -> bool:
        """Whether a dash could mark the surface."""
        points = [point for segment in segments for point in (segment.start, segment.end)]
        return not sides(points, self._dash_box)

    @cached_property
    def _dash_box(self) -> Box:
        reach = self._dash_reach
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
        """The pen as the native widener sees it: round caps and joins unless extended."""
        if self.pen_shape is not None:
            return self.pen_shape
        sx, sy = self.state.mapping.linear_scale
        return PenShape(
            self.realized_pen,
            (8 * self.state.pen.width * sx, 8 * self.state.pen.width * sy),
            (float(sx), float(sy)),
            CAP_ROUND,
            JOIN_ROUND,
            self.state.miter_limit,
            tuple(float(value) for value in self.state.mapping.device_world[:4])
            if self.state.mapping.rotated
            else None,
            self.state.pen.width,
        )

    def widened_outlines(self, paths: tuple[DevicePath, ...]) -> list[Polygon]:
        """WidenPath's closed outlines, as the native widener builds them."""
        if self.state.pen.geometric and self.state.pen.pattern:
            dashes = [dash for path in paths for dash in self._dashes(widener_segments(path), path.closed)]
            return [points for points, _, _ in widen_dashes(self.widen_shape, dashes)]
        return [points for points, _ in widen(self.widen_shape, paths)]

    def _visible_outlines(self, paths: tuple[DevicePath, ...]) -> tuple[tuple[Polygon, ...], tuple[int, ...]]:
        """Outlines that wind as WidenPath's do on the surface, and how many times each one counts.

        Dashes that lie off the surface are left out.
        """
        box, picture = self._dash_box, self._picture_box
        if self.state.pen.geometric and self.state.pen.pattern:
            dashes = [dash for path in paths for dash in self._dashes(widener_segments(path), path.closed, box)]
            dashes = [dash for dash in dashes if dash[0] and self._reaches_surface(dash[0])]
            figures = widen_dashes(self.widen_shape, dashes, box, picture)
            return tuple(points for points, _, _ in figures), tuple(count for _, _, count in figures)
        figures = widen(self.widen_shape, paths, self._surface_box(), picture)
        return tuple(points for points, _ in figures), (1,) * len(figures)

    @cached_property
    def _picture_box(self) -> Box:
        """The box of the surface's pixel samples."""
        return 0, 0, 16 * (self._width - 1), 16 * (self._height - 1)

    def _figure_pixels(self, segments, closed, *, miter=False):
        # A wholly collapsed figure still has a pen footprint. There is
        # no nonzero tangent with which to form a closed-path join.
        collapsed = len(segments) == 1 and segments[0].start == segments[0].end
        widened = self.state.mapping.rotated or self.realized_pen.expanded and not collapsed
        if miter and widened and not self.realized_pen.cosmetic:
            # Mitred CreatePen frames of an elliptical pen, or under rotation,
            # place their bodies on the pen perpendicular, as geometric pens
            # with non-round joins do.
            scale = tuple(float(value) for value in self.state.mapping.rotated_pen_scale(self.state.pen.width))
            width = self.state.pen.width
            shape = PenShape(
                self.realized_pen,
                (8 * width * scale[0], 8 * width * scale[1]),
                scale,
                CAP_ROUND,
                JOIN_MITER,
                self.state.miter_limit,
                tuple(float(value) for value in self.state.mapping.device_world[:4]),
                width,
            )
            perps = None
            if closed and len(segments) == 4:
                # A box frame takes one perpendicular per box axis, from the
                # left-top corner, for both of its parallel edges.
                top, left, bottom, right = segments
                # The two edges leaving that corner give the vectors.
                horizontal = perpendicular(shape.pen, top.direction)
                vertical = perpendicular(shape.pen, left.direction)
                perps = [horizontal, vertical, (-horizontal[0], -horizontal[1]), (-vertical[0], -vertical[1])]
            outline = widen_outline(shape, segments, closed, perps=perps)
            return set(self.contour_pixels(tuple(outline), fill_mode=WINDING))
        pen = self.realized_pen
        pixels: set[tuple[int, int]] = set()
        for index, segment in enumerate(segments):
            start, end = segment.start, segment.end
            if pen.cosmetic:
                pixels.update(cosmetic_line(start, end, self._width, self._height))
            else:
                outline = widen_segment(
                    segment,
                    pen,
                    cap_start=collapsed or not closed and index == 0,
                    cap_end=collapsed or not closed and index == len(segments) - 1,
                    miter=miter and not collapsed,
                )
                pixels.update(self.contour_pixels((outline,)))
        if not pen.cosmetic:
            pairs = zip(segments, segments[1:] + (segments[:1] if closed else ()), strict=False)
            for first, second in pairs:
                join = join_outline(first, second, pen, miter=miter)
                if join:
                    pixels.update(self.contour_pixels((join,)))
        return pixels

    def contour_spans(self, contours: tuple[Polygon, ...], *, fill_mode=ALTERNATE, counts=None):
        """Yield ``(y, start, end)`` covered runs, clipped to the image; ``counts`` as for ``coverage_spans``."""
        if not contours:
            return
        left = max(0, min(p[0] for contour in contours for p in contour) // 16)
        top = max(0, min(p[1] for contour in contours for p in contour) // 16)
        right = min(self._width, max(p[0] for contour in contours for p in contour) // 16 + 1)
        bottom = min(self._height, max(p[1] for contour in contours for p in contour) // 16 + 1)
        yield from coverage_spans(contours, left, top, right, bottom, fill_mode=fill_mode, counts=counts)

    def contour_pixels(self, contours: tuple[Polygon, ...], *, fill_mode=ALTERNATE, counts=None):
        for y, start, end in self.contour_spans(contours, fill_mode=fill_mode, counts=counts):
            charge_painting(end - start)
            for x in range(start, end):
                yield x, y

    def paint_polygons(self, paths: tuple[DevicePath, ...], *, miter=False, reserve_outline=False, brush=None) -> None:
        brush = self.state.brush if brush is None else brush
        paths = tuple(self._near_surface(path, miter=miter) for path in paths)
        paths = tuple(path for path in paths if path.segments)
        contours = tuple(path.vertices for path in paths)
        # Native copy-mode combined fill/stroke consumes the flattened contour.
        # Other ROP2 modes and stroke-only paths retain cubic tangents.
        if brush.style != BS_NULL and self.state.rop2 == R2_COPYPEN:
            paths = tuple(path.flattened() for path in paths)
        # Fill coverage stays as row runs; only stroke coverage is a pixel set.
        fill_spans = (
            ()
            if brush.style == BS_NULL
            else tuple(self.contour_spans(contours, fill_mode=self.state.polygon_fill_mode))
        )
        pen = self.realized_pen
        # Cosmetic strokes are emitted below with pixel multiplicity intact;
        # their deduplicated coverage sets would not be used.
        outline = set() if pen.cosmetic else self._stroke_pixels(paths, miter=miter)
        # Only cosmetic styles need a separate solid outline for fill reservation.
        stroke_pixels = (
            self._stroke_pixels(paths, miter=miter) if fill_spans and reserve_outline and pen.cosmetic else outline
        )
        if pen.cosmetic and not reserve_outline:
            # Cosmetic paths fill first, then emit the outline (including
            # repeated pixels). Wide combined paths exclude stroke coverage.
            stroke_pixels = set()
        solid = self._solid_color(brush)
        if fill_spans and solid is None:
            sample = self._brush_sampler(brush)
            period = brush.pattern.width if brush.pattern is not None else 8
            reserved: dict[int, list[int]] = {}
            for x, y in stroke_pixels:
                reserved.setdefault(y, []).append(x)
        if solid and fill_spans:
            self.spans(self._unreserved(fill_spans, stroke_pixels), solid)
        for y, start, end in fill_spans if not solid else ():
            charge_painting(end - start)
            self._brush_row(y, start, end, sample, period, reserved.get(y, ()))
        if pen.cosmetic:
            for path in paths:
                self.stroke_path(path)
            return
        for x, y in outline:
            self.pen_pixel(x, y)

    @staticmethod
    def _unreserved(fill_spans, stroke_pixels):
        """The runs of ``fill_spans`` between reserved stroke pixels."""
        for y, start, end in fill_spans:
            run = start
            for x in range(start, end) if stroke_pixels else ():
                if (x, y) in stroke_pixels:
                    yield y, run, x
                    run = x + 1
            yield y, run, end

    def _brush_row(self, y: int, start: int, end: int, sample, period: int, reserved=()) -> None:
        """Paint ``[start, end)`` of a row with a brush that is not solid, as ``pixel`` would each pixel.

        ``sample`` gives the colour at a pixel, or None where the brush leaves it, and repeats
        every ``period`` pixels across. The pixels in ``reserved`` stay as they are.
        """
        if not 0 <= y < self._height:
            return
        colorref, operation = self.state.palette.colorref, self.state.rop2
        image = self.surface.image
        for left, right in self.state.clip.spans(y, max(0, start), min(self._width, end)):
            count = right - left
            colors = [sample(x, y) for x in range(left, left + min(period, count))]
            tile = b"".join(
                bytes(channel & 255 for channel in colorref(color)) if color is not None else bytes(3)
                for color in colors
            )
            shown = bytes(0 if color is None else 255 for color in colors)
            data = (tile * (count // len(colors) + 1))[: 3 * count]
            mask = bytearray((shown * (count // len(colors) + 1))[:count])
            for x in reserved:
                if left <= x < right:
                    mask[x - left] = 0
            if operation != R2_COPYPEN:
                data = rop2_row(operation, data, self.surface.row(y, left, right))
            whole = mask.count(255) == count
            image.paste(
                Image.frombytes("RGB", (count, 1), data),
                (left, y),
                None if whole else Image.frombytes("L", (count, 1), bytes(mask)),
            )

    def _solid_color(self, brush: Brush | None) -> tuple[int, int, int] | None:
        """The constant colour of a solid brush; otherwise None."""
        if brush is not None and brush.style == BS_SOLID:
            return self.state.palette.colorref(brush.color)
        return None

    def _brush_sampler(self, brush, *, opaque=False):
        """Reuse sampled tile colours within one fill, including transparent hatch gaps."""
        pattern = brush.pattern
        width, height = (pattern.width, pattern.height) if pattern is not None else (8, 8)

        @lru_cache(maxsize=256)
        def sample(px, py):
            return self.brush_color_at(px, py, brush, opaque=opaque)

        # Device coordinates repeat at the tile period even with a nonzero origin.
        return lambda x, y: sample(x % width, y % height)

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
            self.state.palette.colorref(self.state.background_color)
            if opaque or self.state.background_mode == OPAQUE
            else None
        )
