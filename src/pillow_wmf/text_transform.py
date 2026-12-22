"""Text under general GM_ADVANCED transforms: transformed glyphs and native placement.

A run is realized from the font's notional outlines through one matrix that
takes notional units to device pixels: the logical em size, the glyph
orientation and the world-to-device transform together. Glyph origins are
placed in 28.4 device units as native general-transform placement does:

- without explicit advances, each glyph's advance vector is the notional
  advance through the matrix, in 32.32 fixed point; the vectors accumulate
  and each origin takes the accumulator's whole part;
- with explicit advances, the running logical sum is scaled to 28.4 along
  the baseline in single precision and rounded, then multiplied by the
  unit baseline vector and rounded again, both half away from zero.

The vertical alignment moves the origin by the ascent or descent vector, the
horizontal alignment by the whole or half total advance (halved toward zero),
and each origin then rounds to a pixel, ``(p + 8) >> 4``.
"""

from collections import defaultdict
from ctypes import byref
from dataclasses import dataclass, field, replace
from fractions import Fraction
from itertools import chain, repeat
from math import floor, isfinite, lcm, sqrt
from threading import Lock

import freetype as ft

from .binary import ResourceLimitError
from .components import UNROUNDED, offset_grids, scaled_offsets, shift_outline
from .embolden import embolden
from .font import (
    _FREETYPE,
    Glyph,
    UnrealizedFont,
    _Face,
    _unpack_bitmap,
    cleartype_end,
    cleartype_start,
    driver_matrix,
    whole_em,
)
from .font_scaler import OBLIQUE as SHEAR
from .font_scaler import _fix_mul, fix, scaler
from .gdi_math import sincos_degrees
from .geometry import charge_painting, flatten_cubic
from .numeric import efloat_sqrt, float32
from .smoothing import CLEARTYPE_SAMPLES, GRAY_SAMPLES, cleartype_levels, gray_levels
from .text_math import glyph_rotation


def _round_half_away(value) -> int:
    magnitude = int(abs(value) + Fraction(1, 2)) if isinstance(value, Fraction) else int(abs(value) + 0.5)
    return magnitude if value >= 0 else -magnitude


def device_box(bounds, matrix) -> tuple[float, float]:
    """The device width and height of a font's notional bounding box (left, bottom, right, top) through a matrix."""
    left, bottom, right, top = bounds
    a, b, c, d = (abs(float(value)) for value in matrix)
    width, height = right - left, top - bottom
    return width * a + height * b, width * c + height * d


def fills_outlines(box, quality) -> bool:
    """Whether GDI fills a font's glyphs as outlines instead of caching bitmaps of them.

    It does once the font-wide box is more than 800 pixels tall or 1600
    wide, or half that where the glyphs would be smoothed. Outlines are
    never smoothed.
    """
    limit = 800 if quality == 3 else 400
    return box[1] > limit or box[0] > 2 * limit


def realizes(bounds, matrix) -> bool:
    """Whether the font driver realizes a notional-to-device matrix; text in a font it refuses draws nothing.

    Device pixels per notional unit are 16.16: each must lie below 32768,
    and they must not all round away along either axis. The bitmap of the
    font-wide box must also stay below 4 GB at one bit per pixel.
    """
    if any(not isfinite(value) or abs(value) >= 32768 for value in matrix):
        return False
    a, b, c, d = (abs(value) >= 2**-16 for value in matrix)
    if not ((a or b) and (c or d) and (a or c) and (b or d)):
        return False
    width, height = device_box(bounds, matrix)
    return width * height < 2**35


def bitmap_extent(bounds, matrix, units_per_em, *, oblique=False) -> list[tuple[int, int]]:
    """The font-wide bitmap's first and past-last device pixels across and down.

    It is the box of the font's bounds (sheared for italic), widened by 1/64
    em up and down, through the matrix: its corners in 28.4, rounded half
    away from zero, then out to whole pixels.
    """
    left, bottom, right, top = bounds
    if oblique:
        left, right = left + _round_half_away(OBLIQUE * bottom), right + _round_half_away(OBLIQUE * top)
    margin = units_per_em >> 6
    corners = [(u, v) for u in (left, right) for v in (bottom - margin, top + margin)]
    extent = []
    for p, q in (matrix[:2], matrix[2:]):
        edges = [_round_half_away((Fraction(p) * u + Fraction(q) * v) * 16) for u, v in corners]
        extent.append((min(edges) >> 4, (max(edges) + 15) >> 4))
    return extent


def realizes_bitmap(face, matrix, *, oblique=False) -> bool:
    """Whether the driver realizes a font whose glyphs it does not only scale, by its font-wide bitmap.

    A matrix that turns the glyphs, or one whose base leaves them blank (see
    ``driver_matrix``), sizes that bitmap first, and the driver refuses the
    font where it rounds to no pixels along an axis. A turn is judged as the
    driver realizes it, enlarged; a scale as asked for. A quarter turn
    bounds the bitmap by the Windows cell. Entries that vanish in 16.16 are
    taken to be gone already.
    """
    realized, _, blank = driver_matrix(matrix, face.units_per_em)
    turned = bool(realized[1] or realized[2])
    if not (turned or blank):
        return True
    bounds = face.bounds
    if not (realized[0] or realized[3]):
        bounds = (bounds[0], -face.descent, bounds[2], face.ascent)
    extent = bitmap_extent(bounds, realized if turned else matrix, face.units_per_em, oblique=oblique)
    return all(low < high for low, high in extent)


@dataclass
class TransformedFont:
    """A face realized through a notional-to-device matrix.

    ``matrix`` is (a, b, c, d): a notional point (u, v), y up, lands at
    device (a u + b v, c u + d v), y down, in pixels.
    """

    data: bytes
    index: int
    matrix: tuple
    units_per_em: int
    ascent: int
    descent: int
    design_advances: dict
    quality: int = 3
    # Notional black-box start and end along the baseline, by glyph.
    ink_spans: dict = field(default_factory=dict)
    # Notional black-box bottom and top, by glyph.
    ink_heights: dict = field(default_factory=dict)
    # The matrix advances follow when the baseline (escapement) differs from
    # the glyph orientation; None when they agree.
    advance_matrix: tuple | None = None
    # The float32 matrix GDI hands the font driver, from which the driver
    # takes the glyphs' unit base and side vectors; None where it is the
    # matrix rounded to float32.
    unit_matrix: tuple | None = None
    # Whether the escapement runs opposite the glyph orientation.
    reversed_escapement: bool = False
    # Simulated styles: italic shears the notional outline; bold widens the
    # ink by a pixel along the baseline and adds a pixel to each advance.
    oblique: bool = False
    embolden: bool = False
    # Too narrow a font has glyphs without ink.
    blank: bool = False
    # The notional (left, bottom, right, top) that bounds the font's bitmaps
    # off a plain scale.
    bounds: tuple | None = None
    # Filled as outlines, at sizes GDI makes no glyph bitmaps for.
    outlined: bool = False
    # A face with device metrics (VDMX): its cells by whole pixels per em,
    # and its average character width; None for a face without.
    device_metrics: dict | None = None
    average_width: int = 0
    # Where the components of composite glyphs go, for a TrueType face that has any.
    composites: object = None
    # The face's strike, whose bitmaps stand in for the outlines it has; see ``strikes``.
    strike: object = None
    # Rows of samples a pixel of ClearType ink; see ``FontFace.cleartype_rows``.
    cleartype_rows: int = 1
    _frame: object = field(default=None, repr=False)
    _glyphs: dict = field(default_factory=dict, repr=False)
    _reflections: dict = field(default_factory=dict, repr=False)
    _plain: "TransformedFont | None" = field(default=None, repr=False, compare=False)
    _lock: Lock = field(default_factory=Lock, repr=False, compare=False)
    _face: object = field(default=None, repr=False)

    def _ft_face(self):
        if self._face is None:
            with _FREETYPE:
                self._face = _Face.outlines(self.data, index=self.index)
        return self._face

    def reflected(self, across: bool, down: bool) -> "TransformedFont":
        """The font with its glyphs reflected in the device about their origins."""
        key = across, down
        with self._lock:
            if key not in self._reflections:

                def reflect(matrix):
                    a, b, c, d = matrix
                    return (-a if across else a, -b if across else b, -c if down else c, -d if down else d)

                unit = None if self.unit_matrix is None else reflect(self.unit_matrix)
                self._reflections[key] = replace(
                    self,
                    matrix=reflect(self.matrix),
                    unit_matrix=unit,
                    strike=None,
                    _frame=None,
                    _glyphs={},
                    _lock=Lock(),
                    _reflections={},
                    _plain=None,
                )
            return self._reflections[key]

    def _unstyled(self) -> "TransformedFont":
        """The font without simulated styles."""
        if not self.oblique and not self.embolden:
            return self
        with self._lock:
            if self._plain is None:
                self._plain = replace(
                    self,
                    oblique=False,
                    embolden=False,
                    strike=None,
                    _frame=None,
                    _glyphs={},
                    _lock=Lock(),
                    _reflections={},
                )
            return self._plain

    def glyph(self, index: int, max_pixels: int) -> Glyph:
        with self._lock:
            glyph = self._glyphs.get(index)
            if glyph is None:
                drawn = (
                    None if self.blank or self.strike is None else self.strike.device_bitmap(index, bold=self.embolden)
                )
                if self.blank:
                    glyph = Glyph((0, 0), (0, 0), b"", 0, index, 1)
                elif drawn is not None:
                    glyph = Glyph(*drawn, 0, index, 1)
                else:
                    glyph = self._outline(index) if self.outlined else self._render(index, max_pixels)
                self._glyphs[index] = glyph = replace(glyph, path_source=self)
        if glyph.outline is None and glyph.size[0] * glyph.size[1] > max_pixels:
            raise ResourceLimitError("Glyph pixel limit exceeded")
        return glyph

    def path_figures(self, index: int) -> tuple:
        """The glyph's contours as path figures from its origin, in 28.4: (start, commands, closed) each."""
        if self.blank:
            return ()
        _, contours, _ = self._device_contours(index, arcs=True)
        return tuple((*figure, True) for figure in map(_arc_commands, contours) if figure is not None)

    def _device_matrix(self):
        """The matrix glyph outlines are realized through.

        A scale-only transform realizes the font at a whole pixel em height,
        keeping its horizontal scale; others use the exact matrix. A face
        with device metrics keeps the em's proportions instead, in 16.16,
        unless its average character is as wide either way: then both axes
        take the whole pixel em.
        """
        a, b, c, d = self.matrix
        if b or c or not d:
            return self.matrix
        em = abs(Fraction(d)) * self.units_per_em
        whole = whole_em(em, self.units_per_em)
        if not whole:
            return self.matrix
        if self.device_metrics is None:
            return (a, b, c, d * whole / em)
        down, across = _fixed(abs(Fraction(d))), _fixed(abs(Fraction(a)))
        vertical = _fixed(Fraction(whole, self.units_per_em))
        if across == down or not _round_half_away((across - vertical) * self.average_width):
            across = vertical
        else:
            across = _fixed(across * vertical / down)
        return (across if a >= 0 else -across, b, c, vertical if d > 0 else -vertical)

    def _device_cell(self):
        """The whole pixel ascent and descent that a face's device metrics give a scale-only realization, or None."""
        a, b, c, d = self.matrix
        if self.device_metrics is None or b or c or not d:
            return None
        cell = self.device_metrics.get(whole_em(abs(Fraction(d)) * self.units_per_em, self.units_per_em))
        return None if cell is None else (cell[0], -cell[1])

    def _render(self, index, max_pixels):
        if self.quality == 3:
            return self._scan(index, max_pixels)
        if self.quality != 4:
            return self._sampled(index, max_pixels)
        face = self._ft_face()
        if not 0 <= index < face.num_glyphs:
            index = 0
        try:
            face.load_glyph(index, ft.FT_LOAD_NO_SCALE | ft.FT_LOAD_NO_BITMAP)
            slot = face.glyph
            a, b, c, d = self._device_matrix()
            if self.oblique:
                b, d = b + OBLIQUE * a, d + OBLIQUE * c
            # Notional units become 26.6 device units; FreeType's y is up.
            matrix = ft.Matrix(*(_round_half_away(Fraction(value) * 64 * 65536) for value in (a, b, -c, -d)))
            ft.FT_Outline_Transform(byref(slot.outline._FT_Outline), byref(matrix))
            self._place_components(index, slot.outline)
            if self.embolden:
                ft.FT_Outline_EmboldenXY(byref(slot.outline._FT_Outline), 64, 0)
            bounds = slot.get_glyph().get_cbox(ft.FT_GLYPH_BBOX_PIXELS)
            padding = 0 if self.quality in (3, 4) else 2
            if (max(1, bounds.xMax - bounds.xMin) + padding) * max(1, bounds.yMax - bounds.yMin) > max_pixels:
                raise ResourceLimitError("Glyph pixel limit exceeded")
            slot.render(
                {3: ft.FT_RENDER_MODE_MONO, 4: ft.FT_RENDER_MODE_NORMAL}.get(self.quality, ft.FT_RENDER_MODE_LCD)
            )
        except ft.FT_Exception as error:
            raise UnrealizedFont(f"Glyph {index} has no outline: {error}") from error
        bitmap = slot.bitmap
        channels = 1 if self.quality in (3, 4) else 3
        pixels = _unpack_bitmap(bitmap, mono=self.quality == 3)
        (width, height), (left, top) = (bitmap.width // channels, bitmap.rows), (slot.bitmap_left, -slot.bitmap_top)
        if self.turned_samples() and not self.matrix[0] and height:
            # No sample covers ink along the run before the glyph's sampled start or past its end.
            pitch = len(pixels) // height
            start, end = cleartype_start(self._span(index)[0]), self._sampled_end(index)
            if self.matrix[2] < 0:
                start, end = -end, -start
            first = max(top, start)
            last = max(first, min(top + height, end))
            pixels = pixels[(first - top) * pitch : (last - top) * pitch]
            top, height = first, last - first
        return Glyph((width, height), (left, top), pixels, 0, index, channels)

    def _sampled(self, index, max_pixels):
        """ClearType ink, sampled as upright ink is, along the device's axes: see ``smoothed_mask``."""
        index, contours, closed = self._device_contours(index)
        if not contours:
            return Glyph((0, 0), (0, 0), b"", 0, index, 3, smoothing="cleartype")
        xs, ys = ([point[axis] for contour in contours for point in contour] for axis in (0, 1))
        if ((max(xs) - min(xs)) // 64 + 3) * ((max(ys) - min(ys)) // 64 + 1) > max_pixels:
            raise ResourceLimitError("Glyph pixel limit exceeded")
        scale = self._scaler()
        if scale.diagonal:
            # The scan moves the overscaled outline, so by a 64th of a sample.
            shift = Fraction(1, CLEARTYPE_SAMPLES)
            contours = [[(x + shift, y) for x, y in contour] for contour in contours]
        rows = self.cleartype_rows
        bold = (0, 0)
        if self._smeared():
            bold = sampled_bold(self._strength(), self.matrix)
        a, b, c, d = self.matrix
        across = down = None
        if self.bounds is not None and (b or c):
            # The font-wide bitmap cuts the columns before they are filtered, as ``_cropped`` cuts pixels.
            across, down = self.bitmap_box()
        (width, height), (left, top), pixels, smoothing = smoothed_mask(
            contours,
            self.quality,
            closed=closed,
            dropout=scale.pixels_per_em <= 32,
            rows=rows,
            bold=bold,
            window=across,
        )
        if down is not None and pixels:
            low, high, most = down
            if low - top > most or top + height - high > most:
                return Glyph((0, 0), (0, 0), b"", 0, index, 3, smoothing=smoothing)
            first, last = max(low, top), min(high, top + height)
            if last <= first:
                return Glyph((0, 0), (0, 0), b"", 0, index, 3, smoothing=smoothing)
            pixels = pixels[(first - top) * 3 * width : (last - top) * 3 * width]
            top, height = first, last - first
        if (b or c) and (a or d):
            # Off the axes GDI places the bitmap by its extent's corner over the samples a pixel, rounded.
            first = min(x for contour in contours for x, _ in contour)
            extent = floor((CLEARTYPE_SAMPLES * first + 31) / 64)
            left += _rounded_over(extent, CLEARTYPE_SAMPLES) - extent // CLEARTYPE_SAMPLES
            extent = floor((-rows * min(ys) + 32) / 64)
            top += -(-extent // rows) - _rounded_over(extent, rows)
        return Glyph((width, height), (left, top), pixels, 0, index, 3, smoothing=smoothing)

    def _scan(self, index, max_pixels):
        """A monochrome mask by the native TrueType scan rules; see ``scan_outline``."""
        index, contours, closed = self._device_contours(index)
        if not contours:
            return Glyph((0, 0), (0, 0), b"", 0, index, 1)
        xs, ys = ([point[axis] for contour in contours for point in contour] for axis in (0, 1))
        if (max(xs) - min(xs)) * (max(ys) - min(ys)) > max_pixels << 12:
            # The scan holds every pixel the glyph covers.
            raise ResourceLimitError("Glyph pixel limit exceeded")
        # The rasterizer's default scan control keeps dropout control to 32
        # pixels per em and below.
        wa, wb, wc, wd = self.matrix
        scale = self._scaler()
        if scale.diagonal:
            contours = [[(x + 1, y) for x, y in contour] for contour in contours]
        pixels = scan_outline(contours, closed=closed, dropout=scale.pixels_per_em <= 32)
        if self._smeared():
            strength = self._strength()
            pixels = _spread(pixels, (_sign(wa), _sign(wc)), strength + 1)
            pixels = _spread(pixels, (_sign(wb), _sign(wd)), strength)
        if self.bounds is not None and (wb or wc):
            pixels = self._cropped(pixels)
        return self._mask(pixels, index, max_pixels)

    def _smeared(self) -> bool:
        """Whether the scaler emboldens the finished bitmap instead of the outline: along the device axes."""
        a, b, c, d = self.matrix
        return self.embolden and (not (b or c) or not (a or d))

    def _strength(self) -> int:
        """The whole pixels simulated bold adds vertically; it adds one more horizontally."""
        _, b, _, d = self.matrix
        return _strength(pixels_per_em(b, d, self.units_per_em))

    def _grid_fitted(self) -> bool:
        """Whether simulated bold puts the odd pixel of its strength on the right and top."""
        return True

    def _outline(self, index):
        """The glyph as 28.4 polygons, which only the pixels they show on cost anything to draw."""
        index, contours, _ = self._device_contours(index, arcs=True)
        polygons = tuple(polygon for polygon in map(_arc_polygon, contours) if polygon)
        points = [point for polygon in polygons for point in polygon]
        if not points:
            return Glyph((0, 0), (0, 0), b"", 0, index, 1)
        xs, ys = [x for x, _ in points], [y for _, y in points]
        left, top = min(xs) >> 4, min(ys) >> 4
        size = ((max(xs) + 15) >> 4) - left, ((max(ys) + 15) >> 4) - top
        return Glyph(size, (left, top), b"", 0, index, 1, outline=polygons)

    def black_box_left(self, index) -> int:
        """Where the driver's black box of a glyph through a plain scale starts, in whole pixels from its origin.

        The rasterizer bounds the outline's points from the first pixel
        centre they reach to past the last, at least a pixel each way. The
        driver cuts that to the font's box: the head box's span through the
        scale, 2 pixels wider on the left and 1 on the right, from the
        ascent to the descent. A glyph outside that box, or one it cuts by
        more than the em above or below, or by more than a quarter of its
        width rounded up to 8 (at least 10) across, starts at its origin.
        Past 32767 pixels the em wraps and turns the outline (see
        ``font_scaler``), but the font's box keeps the true scale.
        """
        _, contours, _ = self._device_contours(index, arcs=True)
        points = [point for contour in contours for point, _ in contour]
        if not points:
            return 0
        xs, ys = [x for x, _ in points], [-y for _, y in points]
        left, right = (min(xs) + 31) >> 6, (max(xs) + 32) >> 6
        bottom, top = (min(ys) + 31) >> 6, (max(ys) + 32) >> 6
        right, top = right + (left == right), top + (bottom == top)
        across, down = fix(self.matrix[0]), fix(-self.matrix[3])
        start, _, end, _ = self.bounds
        first, last = (_fix_mul(start << 4, across) >> 4) - 2, ((_fix_mul(end << 4, across) + 15) >> 4) + 1
        high, low = _fix_mul(down, -self.ascent), _fix_mul(down, self.descent)
        if left > last or right < first or -top > low or -bottom < high:
            return 0
        if max(high + top, -bottom - low) > max(10, abs(_fix_mul(down, self.units_per_em))):
            return 0
        cuts = first - left, right - last
        if max(cuts) > max(10, ((last - first + 7) & ~7) >> 2):
            return 0
        return max(left, first)

    def _device_contours(self, index, *, arcs=False):
        """The glyph drawn, its contours in 26.6 device units, and whether they keep the font's orientation.

        Arcs become eight lines each. With ``arcs`` they stay, in contours
        of (point, on-curve) pairs.
        """
        face = self._ft_face()
        if not 0 <= index < face.num_glyphs:
            index = 0
        try:
            face.load_glyph(index, ft.FT_LOAD_NO_SCALE | ft.FT_LOAD_NO_BITMAP)
        except ft.FT_Exception as error:
            raise UnrealizedFont(f"Glyph {index} has no outline: {error}") from error
        outline = face.glyph.outline
        scale = self._scaler()
        if scale is None or not outline.n_contours:
            return index, [], True
        raw = _raw_contours(outline, 64 if arcs else 8)
        stage = _offset_contours(raw, scale, self._component_offsets(index, scale))
        if self.embolden:
            # The points are emboldened between the two steps of their scaling.
            # The strength is 20 per mille of the em on both axes: the
            # horizontal one keeps a minimum pixel, the vertical one does not.
            strength = self._strength()
            if arcs and outline.flags & ft.FT_OUTLINE_REVERSE_FILL:
                # PostScript outlines run the other way round, and would thin.
                stage = [contour[::-1] for contour in stage]
            # A glyph filled as an outline has no bitmap to embolden.
            if arcs or not self._smeared():
                stage = embolden(stage, strength + 1, max(0, strength), grid_fitted=self._grid_fitted())
        mapped = [[(scale.place(x, y), on) for x, y, on in contour] for contour in stage]
        # A mirroring transform reverses the outline's orientation.
        a, b, c, d = (Fraction(value) for value in self.matrix)
        closed = a * d - b * c < 0
        if arcs:
            return index, mapped, closed
        flat = (_flatten(contour, half=lambda value: Fraction(value, 2)) for contour in mapped)
        return index, [contour for contour in flat if contour is not None], closed

    def _scaler(self):
        return scaler(self.matrix, self.units_per_em, oblique=self.oblique, embolden=self.embolden)

    def _place_components(self, index, outline) -> None:
        """Move the components of a composite glyph that FreeType put on the device, y up, to where the scaler does."""
        scale = self._scaler()
        offsets = None if scale is None else self._component_offsets(index, scale)
        if offsets is not None:
            shifts = (scale.place(x - scale.across(ax), y - scale.up(ay)) for ax, ay, x, y in offsets)
            shift_outline(outline, tuple((x, -y) for x, y in shifts))

    def _component_offsets(self, index, scale):
        """For each contour of a composite glyph, its component's offset in font units and as the scaler places it;
        None for a simple glyph."""
        if self.composites is None:
            return None
        # Outlines in font units have no grid.
        grids = (UNROUNDED, UNROUNDED)
        if scale.fitted:
            grids = offset_grids(cleartype=self._cleartype(), slanted=scale.slanted)
        return self.composites.contour_offsets(index, scaled_offsets(scale.scale, grids=grids))

    def _cleartype(self) -> bool:
        return self.quality not in (3, 4)

    def _cropped(self, pixels):
        """The pixels within the font-wide bitmap, which leaves no room for simulated bold.

        It is the box of the font's bounds (sheared for italic), widened by
        1/64 em up and down, through the matrix. A glyph that reaches far
        beyond it is dropped.
        """
        if not pixels:
            return pixels
        limits = []
        for axis, (low, high, most) in enumerate(self.bitmap_box()):
            values = [pixel[axis] for pixel in pixels]
            if low - min(values) > most or max(values) + 1 - high > most:
                return set()
            limits.append((low, high))
        (x0, x1), (y0, y1) = limits
        return {(x, y) for x, y in pixels if x0 <= x < x1 and y0 <= y < y1}

    def bitmap_box(self):
        """The font-wide bitmap's first and past-last pixels across and down, and how far beyond them a glyph may
        reach before it is dropped. See ``_cropped``."""
        em = pixels_per_em(self.matrix[1], self.matrix[3], self.units_per_em)
        box = []
        extent = bitmap_extent(self.bounds, self.matrix, self.units_per_em, oblique=self.oblique)
        for axis, (low, high) in enumerate(extent):
            size = high - low + (max(0, 2 * em - 1) // 100 + 1 if self.embolden else 0)
            box.append((low, high, max(10, em if axis else ((size + 7) & ~7) >> 2)))
        return box

    def _mask(self, pixels, index, max_pixels):
        if not pixels:
            return Glyph((0, 0), (0, 0), b"", 0, index, 1)
        xs, ys = [x for x, _ in pixels], [y for _, y in pixels]
        left, top, width, height = min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
        if width * height > max_pixels:
            raise ResourceLimitError("Glyph pixel limit exceeded")
        mask = bytearray(width * height)
        for x, y in pixels:
            mask[(y - top) * width + x - left] = 255
        return Glyph((width, height), (left, top), bytes(mask), 0, index, 1)

    def advance(self, index: int) -> tuple[int, int]:
        """The glyph's device advance vector in 28.4 units scaled by 2^32.

        A scale-only transform scales the design width by its 16.16 pixels
        per unit and rounds to whole pixels; others round it to whole pixels
        at the transformed x axis's pixels per em and lay it along that axis.
        Runs place glyphs by logical extents instead; see ``TextPreparation``.
        """
        return self._advance(index, self._device_matrix() if self.advance_matrix is None else self.advance_matrix)

    def glyph_advance(self, index: int, *, bold=True) -> tuple[int, tuple[int, int]]:
        """The driver's 28.4 advance length (fxD) and vector (ptqD) along the glyph's own baseline.

        A scale-only realization and a quarter turn round the advance to
        whole pixels; others scale the notional width without rounding. Each
        holds simulated bold's pixel unless ``bold`` is false.
        """
        matrix = self._device_matrix()
        a, b, c, _ = matrix
        if not b and not c:
            vector = tuple(v >> 32 for v in self._advance(index, matrix, bold))
            return 16 * self._advance_pixels(index, matrix, bold), vector
        units = self.design_advances.get(index, 0)
        length = float32(sqrt(float(a) ** 2 + float(c) ** 2) * 16)
        width = _round_half_away(float32(units * length))
        pixel = 16 if bold and self.embolden and units else 0
        if not a and not matrix[3]:
            width = 16 * int(width / 16 + 0.5) + pixel  # A quarter turn keeps whole pixels.
            return width, tuple(width if value > 0 else -width if value else 0 for value in (a, c))
        unit = _unit(*_column(self, 0))[1]
        return width + pixel, tuple(
            floor(float32(units * float32(16 * value))) + _round_half_away(pixel * along)
            for value, along in zip((a, c), unit, strict=True)
        )

    def _advance(self, index, matrix, bold=True):
        a, b, c, _ = matrix
        pixels = self._advance_pixels(index, matrix, bold)
        if not b and not c:
            return ((pixels if a >= 0 else -pixels) * 16 << 32, 0)
        # Whole pixels laid along the transformed x axis.
        length = sqrt(float(a) ** 2 + float(c) ** 2)
        return tuple(_round_half_away(Fraction(pixels * float(value) / length) * 16 * (1 << 32)) for value in (a, c))

    def _advance_pixels(self, index, matrix, bold=True):
        """The whole pixels a glyph advances, with simulated bold's unless ``bold`` is false."""
        a, b, c, _ = matrix
        units = self.design_advances.get(index, 0)
        if not b and not c:
            scale = Fraction(_round_half_away(abs(Fraction(a)) * 65536), 65536)
            pixels = _round_half_away(units * scale)
            return pixels + (1 if bold and self.embolden and pixels else 0)
        bold = 1 if bold and self.embolden and units else 0
        # Rounded half up at the transformed x axis's whole pixels per em.
        em = int(sqrt(float(a) ** 2 + float(c) ** 2) * self.units_per_em + 0.5)
        return int(Fraction(units * em, self.units_per_em) + Fraction(1, 2)) + bold

    def vertical(self, units: int) -> tuple[int, int]:
        """A notional vertical offset as a 28.4 device vector.

        A scale-only transform takes whole pixels at its 16.16 vertical scale,
        from the unrounded em as the horizontal path does.
        """
        a, b, c, d = self._device_matrix()
        if not b and not c:
            d = self.matrix[3]
            scale = Fraction(_round_half_away(abs(Fraction(d)) * 65536), 65536)
            pixels = _round_half_away(abs(units) * scale)
            return (0, pixels * 16 if (d < 0) == (units < 0) else -pixels * 16)
        return tuple(_round_half_away(Fraction(value) * units * 16) for value in (b, d))

    def ink_extent(self, index: int) -> tuple[int, int]:
        """The glyph's 28.4 ink top and bottom along the ascender, in whole pixels.

        A scale-only realization takes them from the glyph's bitmap, and
        without ClearType so does a quarter turn; others round the notional
        black box out along the side vector. An empty glyph reports a top of
        0 and a bottom of one pixel, as the driver does.
        """
        span = self.ink_heights.get(index)
        if span is None:
            return 0, 16
        a, b, c, d = self._device_matrix()
        if not b and not c:
            glyph = self.glyph(index, 1 << 30)
            top = -glyph.bearing[1] if d < 0 else glyph.bearing[1] + glyph.size[1]
            return top * 16, (top - glyph.size[1]) * 16
        if not a and not d and self.quality in (3, 4):
            glyph = self._unstyled().glyph(index, 1 << 30)
            top = -glyph.bearing[0] if b < 0 else glyph.bearing[0] + glyph.size[0]
            return top * 16, (top - glyph.size[0]) * 16
        length = float32(sqrt(float(b) ** 2 + float(d) ** 2) * 16)
        low, high = span
        return (_round_half_away(float32(high * length)) + 15) & ~15, _round_half_away(float32(low * length)) & ~15

    def ink_reach(self, index: int) -> tuple[int, int]:
        """The glyph's 28.4 ink start and end along its baseline, in whole pixels.

        Along the device's axes they are the bitmap's, as it is before any
        reflection, or the pixels that ClearType samples of the outline's
        box. At other angles the box is rounded out. Simulated italic shears
        it and bold widens it by a pixel, except turned by a quarter. An
        empty glyph's ink is one pixel, as the driver has it.
        """
        span = self.ink_spans.get(index)
        if span is None:
            return 0, 16
        a, b, c, d = self._device_matrix()
        quarter = not a and not d
        along_axis = quarter or not b and not c
        if self.quality in (3, 4) and along_axis:
            if quarter:
                glyph = self._unstyled().glyph(index, 1 << 30)
                start, size = glyph.bearing[1], glyph.size[1]
                backward = c < 0
            else:
                glyph = (self.reflected(True, False) if a < 0 else self).glyph(index, 1 << 30)
                start, size, backward = glyph.bearing[0], glyph.size[0], False
            return (-(start + size) * 16, -start * 16) if backward else (start * 16, (start + size) * 16)
        if self.oblique and not quarter:
            span = tuple(float(x + OBLIQUE * y) for x, y in zip(span, self.ink_heights[index], strict=True))
        length, _ = _unit(*_column(self, 0))
        low, high = (_round_half_away(float32(edge * length)) for edge in span)
        bold = 16 if self.embolden and not quarter else 0
        if along_axis:
            return 16 * cleartype_start(Fraction(low, 16)), 16 * cleartype_end(Fraction(high, 16)) + bold
        return low & ~15, (high + bold + 15) & ~15

    def frame(self) -> "Frame":
        """The realized font's unit vectors, cell extents and alignment vectors."""
        if self._frame is None:
            self._frame = self._compute_frame()
        return self._frame

    def unit_matrix_entries(self):
        """The float32 matrix the driver takes the glyphs' unit vectors from."""
        if self.unit_matrix is not None:
            return self.unit_matrix
        return tuple(float32(value) for value in self._device_matrix())

    def _compute_frame(self):
        a, b, c, d = self.unit_matrix_entries()
        if not b and not c:
            up, down = self.vertical(self.ascent), self.vertical(-self.descent)
            if (cell := self._device_cell()) is not None:
                # The device metrics give the cell at the whole pixel em.
                sign = 1 if self.matrix[3] > 0 else -1
                up, down = (0, 16 * sign * cell[0]), (0, -16 * sign * cell[1])
            side = (0.0, 1.0 if d > 0 else -1.0)
            return Frame(
                (1.0 if a >= 0 else -1.0, 0.0),
                side,
                float32(abs(a) * 16),
                abs(up[1]),
                abs(down[1]),
                up,
                down,
            )
        # The driver bounds the em box by the head table's yMax and yMin, each
        # widened by 1/64 em, and rounds each extent out to whole pixels along
        # the side vector.
        if self.advance_matrix is not None:
            a, c = float32(self.advance_matrix[0]), float32(self.advance_matrix[2])
        base_length, base = _unit(a * 16, c * 16)
        side_length, side = _unit(b * 16, d * 16)
        margin = self.units_per_em >> 6
        top = _round_half_away(float32(float32(-(self.ascent + margin)) * side_length))
        bottom = _round_half_away(float32(float32(self.descent + margin) * side_length))
        ascent, descent = ((15 - top) >> 4) * 16, ((bottom + 15) >> 4) * 16
        return Frame(
            base,
            side,
            base_length,
            ascent,
            descent,
            tuple(_round_half_away(float32(ascent * value)) for value in side),
            tuple(_round_half_away(float32(-descent * value)) for value in side),
        )

    def offset(self, units: int) -> tuple[int, int]:
        """A notional vertical offset (y up) as whole device pixels, as the driver places decorations."""
        _, b, c, d = (float32(value) for value in self._device_matrix())
        if not b and not c:
            return (0, -((_y_scale(d) * units >> 15) + 1 >> 1))
        return tuple(((_round_half_away(16 * float32(units * value)) >> 3) + 1) >> 1 for value in (b, d))

    def thickness(self, units: int) -> tuple[int, int]:
        """A decoration's thickness vector; an upright or quarter-turned cell keeps at least one pixel."""
        a, b, c, d = (float32(value) for value in self._device_matrix())
        if not b and not c:
            scale = _y_scale(d)
            pixels = (scale * units >> 15) + 1 >> 1
            return (0, pixels or (1 if scale >= 1 else -1))
        if not a and not d:
            return (self.offset(-units)[0] or (1 if b < 0 else -1), 0)
        return self.offset(-units)

    def turned_samples(self) -> bool:
        """Whether ClearType samples the glyphs along the run as it would upright.

        So it does turned by a quarter or a half. GDI samples each glyph
        CLEARTYPE_SAMPLES times a pixel along the run: see ``cleartype_end``.
        """
        a, b, c, d = self.matrix
        return self.quality not in (3, 4) and (not a and not d or not b and not c and a < 0 < d)

    def _span(self, index: int) -> tuple[Fraction, Fraction]:
        """Where the glyph's ink starts and ends along the run, in pixels from its origin.

        The ink is the outline's control box, sheared for italic. Turned by
        a quarter, its ends are in 28.4, the driver's units; turned by a half,
        they are exact. The caller holds the font's lock.
        """
        face = self._ft_face()
        face.load_glyph(index if 0 <= index < face.num_glyphs else 0, ft.FT_LOAD_NO_SCALE | ft.FT_LOAD_NO_BITMAP)
        shear = OBLIQUE if self.oblique else 0
        xs = [x + shear * y for x, y in face.glyph.outline.points] or [0]
        length = self.frame().base_length
        if self.matrix[0]:
            return min(xs) * Fraction(length) / 16, max(xs) * Fraction(length) / 16
        return tuple(Fraction(_round_half_away(float32(float(x) * length)), 16) for x in (min(xs), max(xs)))

    def _sampled_end(self, index: int) -> int:
        end = self._span(index)[1] + self.embolden
        if self.bounds is not None and not self.matrix[0]:
            # The font-wide bitmap leaves no room for simulated bold.
            right = self.bounds[2] + (_round_half_away(OBLIQUE * self.bounds[3]) if self.oblique else 0)
            end = min(end, Fraction(_round_half_away(abs(Fraction(self.matrix[2])) * right * 16), 16))
        return cleartype_end(end)

    def sampled_end(self, index: int) -> int:
        """The whole pixels along the run from the origin that ClearType's samples of the glyph's ink cover.

        Simulated bold adds a pixel, within the font-wide bitmap.
        """
        with self._lock:
            return self._sampled_end(index)

    def sampled_start(self, index: int) -> int:
        """The first whole pixel along the run from the origin that ClearType's samples of the glyph's ink cover."""
        with self._lock:
            return cleartype_start(self._span(index)[0])

    def ink(self, index: int) -> tuple[int, int]:
        """The glyph's black-box start and end along the baseline, 28.4."""
        left, right = self.ink_spans.get(index, (0, 0))
        length = self.frame().base_length
        return _round_half_away(float32(left * length)), _round_half_away(float32(right * length))


def _fixed(value) -> Fraction:
    """A scale held in 16.16, rounded half away from zero."""
    return Fraction(_round_half_away(Fraction(value) * 65536), 65536)


def _strength(em) -> int:
    """The whole pixels an em emboldens by vertically; it does by one more horizontally."""
    return (EMBOLDEN_PER_MILLE * em - 10) // 1000


def _sign(value) -> int:
    return (value > 0) - (value < 0)


def _spread(pixels, direction, distance):
    """Pixels together with their copies up to ``distance`` pixels along a direction."""
    dx, dy = direction
    reached = 0
    while reached < distance:
        step = min(reached + 1, distance - reached)
        pixels = pixels | {(x + step * dx, y + step * dy) for x, y in pixels}
        reached += step
    return pixels


def pixels_per_em(b, d, units_per_em) -> int:
    """The whole pixels per em along a matrix column (b, d), as the driver rounds them."""
    return int(sqrt(float(b) ** 2 + float(d) ** 2) * units_per_em + 0.5)


def _y_scale(d) -> int:
    """The driver's 16.16 notional-to-device y scale, notional y pointing down."""
    return _round_half_away(-Fraction(d) * 65536)


# The driver's simulated italic shears x by this much of y (0x5700 in 16.16).
OBLIQUE = Fraction(SHEAR, 0x10000)
# The horizontal emboldening strength, per mille of the em: a whole pixel
# up to 50 pixels per em.
EMBOLDEN_PER_MILLE = 20


def _unit(x, y):
    """A vector's single-precision length and unit vector, as the font driver takes them.

    The length is GDI's square root, truncated to 24 bits.
    """
    x, y = float32(x), float32(y)
    length = efloat_sqrt(float32(float32(y * y) + float32(x * x)))
    return length, (float32(x / length), float32(y / length))


def font_transform(height, width, orientation, units_per_em, cell, average_width, world_to_device):
    """The float32 notional-to-device matrix (a, b, c, d) GDI hands the font driver in GM_ADVANCED.

    GDI scales the em by the height over the em (or, for a positive height,
    the cell) and the width over the average character width, each a
    single-precision quotient; turns it by the orientation; then multiplies
    it by the 28.4 world-to-device matrix in single precision and takes a
    sixteenth. ``world_to_device`` is that matrix's linear part in pixels,
    or None where it is the identity, which GDI then leaves out. None for a
    default height, which these do not model.
    """
    f = float32
    if height < 0:
        down = f(f(-height) / f(units_per_em))
    elif height > 0:
        down = f(f(height) / f(cell))
    else:
        return None
    across = f(f(abs(width)) / f(average_width)) if width and average_width > 0 else down
    angle = orientation % 3600
    if angle == 0:
        left = (across, 0.0, 0.0, -down)
    elif angle == 900:
        left = (0.0, -across, -down, 0.0)
    elif angle == 1800:
        left = (-across, 0.0, 0.0, down)
    elif angle == 2700:
        left = (0.0, across, down, 0.0)
    else:
        sine, cosine = (f(value) for value in glyph_rotation(angle))
        left = (f(cosine * across), -f(sine * across), -f(sine * down), -f(cosine * down))
    if world_to_device is None:
        l11, l12, l21, l22 = left
    else:
        r11, r12, r21, r22 = (f(value * 16) for value in world_to_device)
        a11, a12, a21, a22 = left
        if a12 or a21 or r12 or r21:
            product = (
                f(f(r21 * a12) + f(r11 * a11)),
                f(f(r22 * a12) + f(r12 * a11)),
                f(f(r21 * a22) + f(r11 * a21)),
                f(f(r22 * a22) + f(r12 * a21)),
            )
        else:
            product = (f(r11 * a11), 0.0, 0.0, f(r22 * a22))
        l11, l12, l21, l22 = (f(value * 0.0625) for value in product)
    # FD_XFORM rows (eXX, eXY), (eYX, eYY) as columns of (a, b, c, d).
    return l11, l21, l12, l22


def escapement_unit(escapement, world_to_device):
    """GDI's device unit vector along an escapement, and the 28.4 length of a logical unit along it.

    The escapement's world unit vector, its cosine taken as the sine of
    the angle plus 90 degrees, goes through the world-to-device matrix in
    single precision; GDI's truncated square root gives its length. None
    where the transform collapses it.
    """
    f = float32
    m11, m12, m21, m22 = world_to_device
    angle = -escapement % 3600
    if not (m12 or m21) and not angle % 900:
        quarter = angle // 900
        scale = f(m22 * 16) if quarter & 1 else f(m11 * 16)
        if not scale:
            return None
        scale = -scale if quarter & 2 else scale
        sign = -1.0 if scale < 0 else 1.0
        return ((0.0, sign) if quarter & 1 else (sign, 0.0)) + (abs(scale),)
    degrees = f(f(angle) / 10)
    x, y = sincos_degrees(f(degrees + 90))[0], sincos_degrees(degrees)[0]
    x, y = f(f(y * m21) + f(x * m11)), f(f(y * m22) + f(x * m12))
    length = efloat_sqrt(f(f(x * x) + f(y * y)))
    if not length:
        return None
    return f(x / length), f(y / length), f(length * 16)


@dataclass(frozen=True)
class Frame:
    """Unit baseline and ascender vectors, the 28.4 baseline length of a
    notional unit, the 28.4 cell ascent and descent, and the alignment
    vectors from the baseline to the cell's top and bottom."""

    base: tuple[float, float]
    side: tuple[float, float]
    base_length: float
    ascent: int
    descent: int
    ascent_vector: tuple[int, int]
    descent_vector: tuple[int, int]


@dataclass(frozen=True)
class TransformedRun:
    """Glyph pixel origins, the 28.4 total advance and aligned origin, and
    the glyphs' 28.4 baseline offsets. ``length`` is the 28.4 total along the
    baseline that explicit advances reach, before it is split across x and y.
    ``bounds`` is the 28.4 cell, along the glyphs' own baseline and across it, of
    a run placed by its glyphs' centres: left, right, top and bottom."""

    glyphs: tuple
    advance: tuple[int, int]
    origin: tuple[int, int] = (0, 0)
    offsets: tuple = ()
    length: int | None = None
    bounds: tuple[int, int, int, int] | None = None


def place_run(
    font: TransformedFont,
    indices,
    origin,
    alignment,
    *,
    advances=(),
    vertical_advances=(),
    baseline=None,
    side=None,
    extra=0,
    break_extra=0,
    breaks=(),
    max_pixels,
):
    """Place glyphs by native general-transform placement; ``origin`` is 28.4.

    ``baseline`` gives the unit baseline vector and the logical-to-28.4 scale
    along it; ``side`` the same across it, for paired (ETO_PDY) advances.
    ``extra`` and ``break_extra`` are 28.4 spacing along the baseline after
    every glyph and after each glyph whose position is in ``breaks``.
    """
    horizontal, vertical = alignment & 6, alignment & 24
    origin_x, origin_y = origin
    frame = font.frame()
    if vertical == 0:
        up = frame.ascent_vector
        origin_x, origin_y = origin_x - up[0], origin_y - up[1]
    elif vertical == 8:
        down = frame.descent_vector
        origin_x, origin_y = origin_x - down[0], origin_y - down[1]
    positions = [(0, 0)]
    length = bounds = None
    if font.advance_matrix is not None or vertical_advances:
        # Paired advances, too, place each glyph by its centre.
        rises = (vertical_advances, side) if vertical_advances else None
        positions, bounds = _escapement_positions(font, indices, advances, baseline, extra, break_extra, breaks, rises)
    elif advances:
        ux, uy, scale = baseline
        total = 0
        for number, value in enumerate(advances):
            total += value
            along = _round_half_away(float32(float32(total) * float32(scale)))
            along += extra * (number + 1) + break_extra * sum(1 for b in breaks if b <= number)
            x = _round_half_away(float32(ux * float32(along)))
            y = _round_half_away(float32(uy * float32(along)))
            positions.append((x, y))
        length = along
    else:
        sx = sy = 0
        base = font.frame().base
        unit = tuple(int(value * (1 << 32)) for value in base)
        for number, index in enumerate(indices):
            dx, dy = font.advance(index)
            sx, sy = sx + dx, sy + dy
            spacing = extra + (break_extra if number in breaks else 0)
            if spacing:
                sx, sy = sx + unit[0] * spacing, sy + unit[1] * spacing
            positions.append((sx >> 32, sy >> 32))
    total = positions.pop()
    if horizontal == 2:
        shift = total
    elif horizontal == 6:
        shift = tuple(int(value / 2) for value in total)
    else:
        shift = (0, 0)
    glyphs = []
    for index, (px, py) in zip(indices, positions, strict=True):
        glyph = font.glyph(index, max_pixels)
        x = (origin_x + px - shift[0] + 8) >> 4
        y = (origin_y + py - shift[1] + 8) >> 4
        glyphs.append((x + glyph.bearing[0], y + glyph.bearing[1], glyph))
    return TransformedRun(
        tuple(glyphs), total, (origin_x - shift[0], origin_y - shift[1]), tuple(positions), length, bounds
    )


def _gen_widths(alpha, beta, width, top, bottom, height):
    """A glyph's 28.4 extents back and forward along the escapement from its centre.

    The escapement leaves the centre at ``alpha`` along the baseline and
    ``beta`` along the ascender; it meets an ellipse through the half advance
    and the ink top or bottom widened by a sixteenth of the font's ascent.
    """
    if not width:
        return 0, 0
    if not beta:
        back = int(width / 2)
        return back, width - back
    if top == bottom:
        bottom = int(height / -4)
        top = int(height / 2) + bottom
    low, high = min(bottom, 0), max(top, 0)
    if beta < 0:
        low, high = -high, -low
    margin = int(height / 16)
    high += margin
    high = high or 1
    low -= margin
    low = low or -1
    if not alpha:
        return -low, high
    across = float32(float32(alpha) / float32(float32(width) * float32(0.5)))
    across = float32(across * across)

    def extent(limit):
        ratio = float32(float32(beta) / float32(limit))
        return _round_half_away(float32(1 / efloat_sqrt(float32(float32(ratio * ratio) + across))))

    return extent(low), extent(high)


def _escapement_split(font, ux, uy):
    """How far the escapement's unit vector runs along the glyphs' unit base and side: (alpha, beta).

    GDI takes an escapement opposite the orientation as the base reversed.
    Otherwise it crosses the unit vectors in single precision, each product
    rounded before the difference, and draws nothing where the glyphs' base
    and side are parallel.
    """
    if font.reversed_escapement:
        return -1.0, 0.0
    (bx, by), (sx, sy) = _unit(*_column(font, 0))[1], font.frame().side
    f = float32
    cross = f(f(sx * by) - f(bx * sy))
    if not cross:
        raise UnrealizedFont("The glyphs' base and side are parallel")
    return f(f(f(sx * uy) - f(ux * sy)) / cross), f(f(f(ux * by) - f(bx * uy)) / cross)


def _escapement_positions(font, indices, advances, baseline, extra, break_extra, breaks, rises=None):
    """28.4 glyph origins along an escapement that differs from the glyph orientation, and the cell they fill.

    Each glyph's centre (origin plus half its device advance) lies on the
    escapement at the running sum of extents from ``_gen_widths``, or, with
    explicit advances, at the scaled logical sum plus its back extent.
    Paired advances add ``rises``, the logical vertical ones and the vector
    across the baseline, as the sum before the glyph.

    The cell spans, along the glyphs' own baseline, each one's ink from its
    centre less half its advance, and a quarter pixel more at either end; and
    across it the font's cell about each centre.
    """
    ux, uy, scale = baseline
    frame = font.frame()
    alpha, beta = _escapement_split(font, ux, uy) if font.advance_matrix is not None else (1.0, 0.0)
    positions, carry, logical, risen, up, lift = [], 0, 0, 0, 0, (0, 0)
    lefts, rights, heights = [], [], []
    for number, index in enumerate(indices):
        width, (dx, dy) = font.glyph_advance(index)
        top, bottom = font.ink_extent(index)
        back, forward = _gen_widths(alpha, beta, width, top, bottom, frame.ascent)
        if advances:
            centre = carry + back
        else:
            # The running sum is kept in whole logical units.
            centre = (
                _round_half_away(float32(float32(_round_half_away(float32(carry / scale))) * float32(scale))) + back
            )
        positions.append(
            (
                _round_half_away(float32(float32(centre) * ux)) - int(dx / 2) + lift[0],
                _round_half_away(float32(float32(centre) * uy)) - int(dy / 2) + lift[1],
            )
        )
        start = _round_half_away(float32(float32(centre) * alpha)) - int(width / 2)
        left, right = font.ink_reach(index)
        lefts.append(start + left - 4)
        rights.append(start + right + 4)
        heights.append(_round_half_away(float32(float32(centre) * beta)) + up)
        if rises is not None:
            steps, (vx, vy, side_scale) = rises
            risen += steps[number]
            up = _round_half_away(float32(float32(risen) * float32(side_scale)))
            lift = tuple(_round_half_away(float32(value * float32(up))) for value in (vx, vy))
        if advances:
            logical += advances[number]
            carry = _round_half_away(float32(float32(logical) * float32(scale)))
        else:
            carry = carry + back + forward + extra + (break_extra if number in breaks else 0)
    if not advances:
        carry = _round_half_away(float32(float32(_round_half_away(float32(carry / scale))) * float32(scale)))
    end = (_round_half_away(float32(carry * ux)), _round_half_away(float32(carry * uy)))
    positions.append((end[0] + lift[0], end[1] + lift[1]))
    if not heights:
        return positions, None
    return positions, (min(lefts), max(rights), max(heights) + frame.ascent, min(heights) - frame.descent)


def run_length(font, indices, spacing):
    """The 28.4 length GetTextExtentPoint takes for a turned or sheared run.

    It is that of the run's whole advance vector, summed without rounding
    each glyph's, so it can exceed the last partial extent. ``spacing`` is
    the 28.4 space after each glyph.
    """
    a, _, c, d = font._device_matrix()
    _, (ux, uy) = _unit(*_column(font, 0))
    x = y = Fraction(1, 2)
    for index, extra in zip(indices, spacing, strict=True):
        units = font.design_advances.get(index, 0)
        extra += 16 if font.embolden and units else 0
        if a or d:
            dx, dy = (Fraction(float32(units * float32(16 * value))) for value in (a, c))
        else:
            # A quarter turn keeps whole pixels.
            dx, dy = (font.glyph_advance(index, bold=False)[0] * Fraction(value) for value in (ux, uy))
        x, y = x + dx + extra * Fraction(ux), y + dy + extra * Fraction(uy)
    x, y = (float32(floor(value) * 0.0625) for value in (x, y))
    return _round_half_away(16 * float32(sqrt(float32(float32(x * x) + float32(y * y)))))


def escapement_extents(font, indices, baseline, spacing):
    """Each character's 28.4 reach along an escapement apart from the glyph orientation, and the run's length.

    The length is the glyphs' ink along their own baseline rather than the
    escapement, each glyph's rounded out to whole pixels and widened by a
    quarter of one. An empty glyph's ink is one pixel, as the driver has it.
    """
    ux, uy, _ = baseline
    frame = font.frame()
    alpha, beta = _escapement_split(font, ux, uy)
    reach, extents, starts, ends = 0, [], [], []
    for index, extra in zip(indices, spacing, strict=True):
        width, _ = font.glyph_advance(index)
        back, forward = _gen_widths(alpha, beta, width, *font.ink_extent(index), frame.ascent)
        start = _round_half_away(float32(float32(reach + back) * alpha)) - int(width / 2)
        left, right = font.ink_reach(index)
        starts.append(start + left - 4)
        ends.append(start + right + 4)
        reach += back + forward + extra
        extents.append(reach)
    return extents, max(ends) - min(starts)


def _column(font, column):
    a, b, c, d = font.unit_matrix_entries()
    return (float32(a) * 16, float32(c) * 16) if column == 0 else (float32(b) * 16, float32(d) * 16)


def _round_product(value, factor) -> int:
    return _round_half_away(float32(float32(value) * factor))


def _reach(font, run, indices, *, explicit, drawn, recorded_scale, spacing):
    """Where along its baseline the cell of a run that keeps to it starts and ends, in 28.4; see ``opaque_area``."""
    frame = font.frame()
    position = left = right = 0
    for index in indices:
        start, end = font.ink(index)
        if drawn and font.bounds is not None:
            # Ink that the font-wide bitmap leaves out does not widen the cell.
            low, high = (_round_half_away(float32(units * frame.base_length)) for units in font.bounds[::2])
            start, end = max(start, low), min(end, high)
            if start >= end:
                start = end = 0
        left, right = min(left, position + start), max(right, position + end)
        position += _round_half_away(float32(font.design_advances.get(index, 0) * frame.base_length))

    def along(vector):
        x, y = vector
        length = float32(
            sqrt(
                float32(
                    float32(float32(x * 0.0625) * float32(x * 0.0625))
                    + float32(float32(y * 0.0625) * float32(y * 0.0625))
                )
            )
        )
        return _round_half_away(float32(length * 16))

    # Explicit advances reach a length along the baseline, which GDI keeps.
    length = along(run.advance) if run.length is None else run.length
    if recorded_scale:
        # A recorded run without explicit advances spans its whole logical
        # length: the run's notional width through the matrix's x column,
        # each component rounded to 28.4, measured, and rounded to logical
        # units of ``recorded_scale`` (28.4 per logical unit), plus the
        # run's logical character ``spacing``.
        a, _, c, _ = font.matrix
        units = sum(font.design_advances.get(index, 0) for index in indices)
        vector = tuple(_round_half_away(Fraction(units) * Fraction(float32(16 * value))) for value in (a, c))
        logical = _round_half_away(Fraction(along(vector)) / Fraction(recorded_scale)) + spacing
        length = _round_half_away(float32(logical * recorded_scale))
    sampled = drawn and bool(run.offsets) and font.turned_samples()
    if drawn and run.offsets:
        offsets = run.offsets
        bx, by = frame.base
        if not by and bx > 0 and font.quality in (3, 4):
            # Rightward, glyphs without ClearType lie at whole pixels: their
            # ink ends from there, not from their exact origins.
            ox = run.origin[0]
            offsets = [((((ox + x + 8) >> 4) - ((ox + 8) >> 4)) * 16, y) for x, y in offsets]
        if sampled:
            ends = [16 * font.sampled_end(i) for i in indices]
            left = min(0, *(along(o) + 16 * font.sampled_start(i) for o, i in zip(offsets, indices, strict=True)))
        else:
            ends = [(font.ink(i)[1] + 15) & ~15 for i in indices]
        length = max(length, *(along(o) + end for o, end in zip(offsets, ends, strict=True)))
    if sampled:
        # The cell covers the pixels of the glyphs' ClearType samples, which hold all their ink.
        right = length
    else:
        # The cell also reaches as far past the run's end as the ink does past its advances.
        left, right = min(left, position) if explicit else 0, length + max(0, right - position)
        if drawn and all(frame.base):
            left &= ~15  # Along neither axis, protruding ink starts at a whole pixel.
    return left, right


def opaque_area(
    font: TransformedFont, run: TransformedRun, indices, *, explicit=False, drawn=False, recorded_scale=None, spacing=0
):
    """The 28.4 corners of the cell parallelogram an opaque run fills.

    Along the baseline the cell spans from the origin (or, with explicit
    advances, the earliest ink) to the run's length plus any ink protruding
    past its advance; across it, the cell ascent and descent. A recorded
    run without explicit advances passes ``recorded_scale``. A ``drawn``
    cell also reaches each glyph's ink end rounded up to a whole pixel, as
    the glyph bitmaps cover; a metafile's recorded bounds do not.
    """
    frame = font.frame()
    if run.bounds is not None:
        left, right, top, bottom = run.bounds
        _, (bx, by) = _unit(*_column(font, 0))
    else:
        left, right = _reach(
            font, run, indices, explicit=explicit, drawn=drawn, recorded_scale=recorded_scale, spacing=spacing
        )
        top, bottom = frame.ascent, -frame.descent
        bx, by = frame.base
    sx, sy = frame.side
    ox, oy = run.origin
    if not by and not sx or not bx and not sy:
        # An axis-aligned cell is a pixel rectangle, one pixel wider along x.
        cx, cy = (ox + 8) >> 4, (oy + 8) >> 4
        start = left >> 4
        if left < 0 and run.bounds is None and (by or bx < 0):
            # Protruding ink starts at the first pixel centre that it covers.
            start = -((8 - left) >> 4)
        if not by:
            x0, x1 = (cx + start, cx + ((right + 15) >> 4)) if bx >= 0 else (cx - ((right + 15) >> 4), cx - start)
            y0, y1 = (
                (cy + (bottom >> 4), cy + ((top + 15) >> 4))
                if sy >= 0
                else (cy - ((top + 15) >> 4), cy - (bottom >> 4))
            )
            x1 += 1
        else:
            x0, x1 = (
                (cx + (bottom >> 4), cx + ((top + 15) >> 4))
                if sx >= 0
                else (cx - ((top + 15) >> 4), cx - (bottom >> 4))
            )
            y0, y1 = (cy + start, cy + ((right + 15) >> 4)) if by >= 0 else (cy - ((right + 15) >> 4), cy - start)
            y1 += 1
        if drawn and font.quality not in (3, 4):
            # ClearType cells are a pixel wider on both sides.
            x0, x1 = x0 - 1, x1 + 1
        return ((x0 * 16, y0 * 16), (x1 * 16, y0 * 16), (x1 * 16, y1 * 16), (x0 * 16, y1 * 16))
    ax, ay = _round_product(left, bx), _round_product(left, by)
    cx, cy = _round_product(right, bx), _round_product(right, by)
    ex, ey = _round_product(top, sx), _round_product(top, sy)
    gx, gy = _round_product(bottom, sx), _round_product(bottom, sy)
    return (
        (ox + ex + ax, oy + ey + ay),
        (ox + ex + cx, oy + ey + cy),
        (ox + gx + cx, oy + gy + cy),
        (ox + gx + ax, oy + gy + ay),
    )


def decoration_areas(font: TransformedFont, run: TransformedRun, metrics):
    """28.4 parallelograms for each (position, thickness) decoration, from the pixel origin along the run."""
    ox, oy = ((value + 8) & ~15 for value in run.origin)
    ax, ay = run.advance
    areas = []
    for position, thickness in metrics:
        px, py = font.offset(position)
        tx, ty = font.thickness(thickness)
        x, y = ox + px * 16, oy + py * 16
        tx, ty = tx * 16, ty * 16
        areas.append(((x, y), (x + ax, y + ay), (x + ax + tx, y + ay + ty), (x + tx, y + ty)))
    return tuple(areas)


def baseline_vector(matrix, world_baseline):
    """The unit device baseline and the logical-to-28.4 scale along it, in single precision."""
    a, _, c, _ = matrix
    length = float32(sqrt(float32(float32(a) * float32(a)) + float32(float32(c) * float32(c))))
    ux, uy = float32(float32(a) / length), float32(float32(c) / length)
    wx, wy = world_baseline
    scale = float32(float32(sqrt(float32(float32(wx * wx) + float32(wy * wy)))) * 16)
    return ux, uy, scale


def _raw_contours(outline, pieces=8):
    """Contours of notional (point, on-curve) pairs as the font stores them.

    CFF outlines' cubic arcs become ``pieces`` on-curve lines each, so that every
    later stage sees TrueType's quadratic contours.
    """
    points, tags, ends = outline.points, outline.tags, outline.contours
    start = 0
    for end in ends:
        raw = [(points[i], tags[i] & 3) for i in range(start, end + 1)]
        start = end + 1
        if any(tag == 2 for _, tag in raw):
            raw = _cubic_lines(raw, pieces)
        if raw:
            yield [(point, tag & 1) for point, tag in raw]


def _cubic_lines(raw, pieces=8):
    """A contour of (point, tag) with each cubic arc (tag 2 controls) replaced by ``pieces`` lines."""
    first = next((i for i, (_, tag) in enumerate(raw) if tag == 1), None)
    if first is None:
        return []
    raw = raw[first:] + raw[:first]
    contour = [raw[0]]
    i = 1
    while i <= len(raw):
        point, tag = raw[i % len(raw)]
        if tag == 2:
            p0, p1, p2, p3 = contour[-1][0], point, raw[(i + 1) % len(raw)][0], raw[(i + 2) % len(raw)][0]
            for step in range(1, pieces + 1):
                t = Fraction(step, pieces)
                s = 1 - t
                contour.append(
                    (
                        tuple(
                            s**3 * p0[k] + 3 * s * s * t * p1[k] + 3 * s * t * t * p2[k] + t**3 * p3[k] for k in (0, 1)
                        ),
                        1,
                    )
                )
            i += 3
        else:
            contour.append((point, tag))
            i += 1
    contour.pop()  # the closing copy of the start point
    return contour


def _from_on_curve(raw, half):
    """A contour of (point, on-curve) pairs from an on-curve point, with the midpoints implied between offs."""
    expanded = []
    for i, (point, on) in enumerate(raw):
        previous, previous_on = raw[i - 1]
        if not on and not previous_on:
            expanded.append(((half(point[0] + previous[0]), half(point[1] + previous[1])), 1))
        expanded.append((point, on))
    first = next((i for i, (_, on) in enumerate(expanded) if on), None)
    return None if first is None else expanded[first:] + expanded[:first]


def _flatten(raw, half=lambda value: value / 2):
    """A contour of (point, on-curve) pairs with quadratic arcs approximated by eight lines each."""
    expanded = _from_on_curve(raw, half)
    if expanded is None:
        return None
    coordinates = [value for point, _ in expanded for value in point]
    if all(type(value) is int or type(value) is Fraction for value in coordinates):
        # Whole numbers over one denominator, so that each point on an arc is one fraction of their sum.
        common = lcm(*(value.denominator for value in coordinates if type(value) is Fraction))
        whole = [(_times(x, common, common), _times(y, common, common)) for (x, y), _ in expanded]
    else:
        whole = None
    contour = []
    for i, (point, on) in enumerate(expanded):
        if on:
            contour.append(point)
            continue
        after = (i + 1) % len(expanded)
        if whole is None:
            p0, p2 = expanded[i - 1][0], expanded[after][0]
            for step in range(1, 8):
                t = Fraction(step, 8)
                contour.append(tuple((1 - t) ** 2 * p0[k] + 2 * (1 - t) * t * point[k] + t * t * p2[k] for k in (0, 1)))
            continue
        (x0, y0), (x1, y1), (x2, y2) = whole[i - 1], whole[i], whole[after]
        for first, middle, last in _ARC_WEIGHTS[1:]:
            contour.append(
                (
                    Fraction(first * x0 + middle * x1 + last * x2, 64 * common),
                    Fraction(first * y0 + middle * y1 + last * y2, 64 * common),
                )
            )
    return contour


# (1 - t)², 2 (1 - t) t and t² in 64ths, for t in eighths.
_ARC_WEIGHTS = tuple(((8 - step) ** 2, 2 * (8 - step) * step, step * step) for step in range(8))


def _arc_commands(raw):
    """A 26.6 contour of (point, on-curve) pairs as a 28.4 path figure: its start, then lines and cubic curves.

    The driver drops the two lowest bits of each coordinate, y pointing up,
    and turns arcs into cubic curves in integers that truncate toward zero.
    A contour of off-curve points only starts halfway between its last and
    first points, taken before the bits are dropped. None for no points.
    """
    if raw and not any(on for _, on in raw):
        (ax, ay), (bx, by) = raw[-1][0], raw[0][0]
        raw = [((int((ax + bx) / 2), int((ay + by) / 2)), 1), *raw]
    points = [((x >> 2, -(-y >> 2)), on) for (x, y), on in raw]
    expanded = _from_on_curve(points, lambda value: int((value + 1) / 2))
    if not expanded:
        return None
    commands = []
    for i, (point, on) in enumerate(expanded):
        start, after_line = expanded[i - 1]
        if on:
            if i and after_line:
                commands.append((start, point))  # Otherwise the curve before ends here.
            continue
        end = expanded[(i + 1) % len(expanded)][0]
        controls = (tuple(int((2 * point[k] + side[k] + 2) / 3) for k in (0, 1)) for side in (start, end))
        commands.append((start, *controls, end))
    return expanded[0][0], tuple(commands)


def _arc_polygon(raw):
    """A 26.6 contour of (point, on-curve) pairs as a 28.4 polygon, its arcs flattened as a path's curves are."""
    figure = _arc_commands(raw)
    if figure is None:
        return []
    start, commands = figure
    polygon = [start]
    for command in commands:
        polygon += flatten_cubic(command) if len(command) == 4 else [command[1]]
    if len(polygon) > 1 and polygon[-1] == start:
        polygon.pop()
    return polygon


def _integral(contours, scale=(1, 1)):
    """Contours of whole and fractional points, multiplied by ``scale`` across and down, as whole numbers, and how
    many of their units make one of the originals.

    The unit is fine enough for ``_crossings_by_line`` to give each crossing as a whole number: twice the finest
    unit at or below it, plus one if it lies strictly between two. Such numbers keep the crossings' order among
    themselves, against every point and against every pixel centre, so the scan is as exact as with fractions.
    """
    common = 1
    for contour in contours:
        for point in contour:
            for value in point:
                if type(value) is not int:
                    common = lcm(common, value.denominator)
    across, down = scale[0] * common, scale[1] * common
    whole = [[(_times(x, across, common), _times(y, down, common)) for x, y in contour] for contour in contours]
    longest = 0
    for contour in whole:
        for (x, y), (next_x, next_y) in zip(contour, contour[1:] + contour[:1], strict=True):
            longest = max(longest, abs(next_x - x), abs(next_y - y))
    # Unequal crossings of segments no longer than ``longest`` lie at least 1 / longest**2 apart.
    spread = 2 << 2 * longest.bit_length()
    return [[(x * spread, y * spread) for x, y in contour] for contour in whole], spread * common


def _times(value, factor, common):
    """``value`` times ``factor``, a multiple of ``common``, which ``value``'s denominator divides."""
    return value * factor if type(value) is int else value.numerator * (factor // value.denominator)


def _crossings_by_line(segments, axis, unit, *, below=False):
    """Where segments of ``_integral`` points cross the centre lines of ``axis``, with their winding directions:
    lists of them by the line's pixel index. A segment has its lower end and not its upper one, or with ``below``
    the other way round. ``unit`` is the points' to a pixel's 64."""
    other = 1 - axis
    half, whole = 32 * unit, 64 * unit
    found = defaultdict(list)
    for p, q in segments:
        start, end = p[axis], q[axis]
        if start == end:
            continue
        low, high = (start, end) if start < end else (end, start)
        direction = 1 if end > start else -1
        # Lines from the first centre at or past the lower end (past it with ``below``) to the upper end.
        first = (low - half) // whole + 1 if below else -((half - low) // whole)
        stop = (high - half) // whole + 1 if below else -((half - high) // whole)
        position, slope = p[other], q[other] - p[other]
        if not slope:
            for line in range(first, stop):
                found[line].append((position, direction))
            continue
        # The crossing is numerator / span; it is given as the even number at or below it, plus one if inexact.
        span = end - start
        numerator = position * span + (whole * first + half - start) * slope
        step = whole * slope
        if span < 0:
            numerator, step, span = -numerator, -step, -span
        span *= 2
        for line in range(first, stop):
            quotient, remainder = divmod(numerator, span)
            found[line].append((2 * quotient + (remainder != 0), direction))
            numerator += step
    return found


def _vertices_by_line(contours, axis, unit):
    """Each contour's vertices on a centre line of ``axis``, as (contour, index), by the line's pixel index."""
    half, whole = 32 * unit, 64 * unit
    found = defaultdict(list)
    for contour in contours:
        for index, point in enumerate(contour):
            line, remainder = divmod(point[axis] - half, whole)
            if remainder == 0:
                found[line].append((contour, index))
    return found


def _spans(crossings):
    out, winding, start = [], 0, None
    for position, direction in sorted(crossings):
        before = winding
        winding += direction
        if not before and winding:
            start = position
        elif before and not winding:
            out.append((start, position))
    return out


def scan_outline(contours, *, closed, dropout=True, scale=(1, 1)):
    """Pixels a TrueType outline of 26.6 device points covers, y down.

    A pixel is covered when its centre lies inside the outline by the nonzero
    rule. A centre exactly on the outline is covered when ``closed`` (the
    font's own orientation) and not when the outline is mirrored. Dropout
    control then fills, along every row and column centre line, each stretch
    of interior that holds no pixel centre (including vertices that only touch
    the line, and edges that do so unless the outline is mirrored): the pixel to
    the left or below, or the other neighbour when that one lies outside the
    glyph bitmap. A stretch beside a pixel
    already covered is left alone; rows go first, then each column from the
    top. ``dropout`` false skips that step. ``scale`` multiplies the points
    across and down first.
    """
    contours, unit = _integral(contours, scale)
    half, whole = 32 * unit, 64 * unit
    segments = [(p, q) for contour in contours for p, q in zip(contour, contour[1:] + contour[:1], strict=True)]
    if not segments:
        return set()
    xs = [p[0] for p, _ in segments]
    ys = [p[1] for p, _ in segments]
    columns = range(min(xs) // whole - 1, max(xs) // whole + 2)
    rows = range(min(ys) // whole - 1, max(ys) // whole + 2)
    charge_painting(len(rows) * len(segments) // 4)
    covered = set()
    # Exact edge centres are owned according to orientation, even on an edge
    # inside another contour. Record them independently of the winding spans.
    mark_edge = covered.add if closed else covered.discard
    row_crossings = _crossings_by_line(segments, 1, unit)
    for row in rows:
        crossings = row_crossings.get(row, [])
        for start, end in _spans(crossings):
            first = (start - half) // whole + 1
            stop = -((half - end) // whole)
            covered.update((column, row) for column in range(first, stop))
        for position, _ in crossings:
            column, remainder = divmod(position - half, whole)
            if remainder == 0:
                mark_edge((column, row))

    # Crossings use half-open edges and skip horizontals. Include every
    # centre-aligned vertex and the full width of each horizontal edge.
    for (x, y), (next_x, next_y) in segments:
        row, remainder = divmod(y - half, whole)
        if remainder == 0:
            left, right = sorted((x, next_x)) if y == next_y else (x, x)
            for column in range(-((half - left) // whole), (right - half) // whole + 1):
                mark_edge((column, row))
    if not dropout:
        return covered
    # Dropout pixels stay inside the glyph bitmap, whose pixels have centres
    # within the outline's extent (rounded half up in the rasterizer's y-up
    # frame): a choice outside it takes the other neighbour instead.
    left, bottom = (min(xs) + 31 * unit) // whole, (max(ys) + half) // whole - 1
    lines = {
        axis: (
            _crossings_by_line(segments, axis, unit),
            _crossings_by_line(segments, axis, unit, below=True) if not closed else None,
            _vertices_by_line(contours, axis, unit),
        )
        for axis in (0, 1)
    }
    for row in rows:
        for start, end in sorted(_dropout_spans(whole * row + half, 1, *lines[1], row, closed=closed)):
            first = -((half - start) // whole)  # the first pixel whose centre is at or after the start
            if first * whole + half > end and not covered & {(first - 1, row), (first, row)}:
                covered.add((first - 1 if first - 1 >= left else first, row))  # the pixel to the left
    for column in columns:
        for start, end in sorted(_dropout_spans(whole * column + half, 0, *lines[0], column, closed=closed)):
            first = -((half - start) // whole)
            if first * whole + half > end and not covered & {(column, first - 1), (column, first)}:
                covered.add((column, first if first <= bottom else first - 1))  # the pixel below
    return covered


def smoothed_mask(contours, quality, *, closed, dropout, rows=1, bold=(0, 0), window=None):
    """An upright glyph's ClearType or grayscale mask, from its contours of 26.6 device points, y down: its size,
    the offset of its first pixel, its levels and their kind. GDI scans the outline more finely than the pixels
    (see ``smoothing``), by the rules of ``scan_outline``; ClearType ``rows`` times a pixel down, smeared ``bold``
    pixels across and up by simulated bold, and cut to a ``window`` of columns (see ``cleartype_levels``)."""
    across, down = (GRAY_SAMPLES, GRAY_SAMPLES) if quality == 4 else (CLEARTYPE_SAMPLES, rows)
    runs = covered_runs(contours, closed=closed, dropout=dropout, scale=(across, down))
    if quality == 4:
        return (*gray_levels(runs), "gray")
    return (*cleartype_levels(runs, rows, bold, window), "cleartype")


def _rounded_over(extent, samples):
    """A turned glyph's bitmap corner in whole pixels, as the driver gives it to GDI: the extent in finer samples
    over ``samples`` in 16.16 (half added, truncated), then rounded half up.

    The driver's ClearType bitmap starts at the pixel holding the extent's corner: across, its left edge rounded
    down; down, the top edge of the outline's extent, rounded half up, y up, over the rows a pixel rounded up. For a
    glyph turned off the axes GDI places it by this quotient instead, which can put it a pixel to the right or a row
    lower."""
    quotient = extent * 65536 + samples // 2
    quotient = quotient // samples if quotient >= 0 else -(-quotient // samples)
    return ((quotient >> 15) + 1) >> 1


def covered_runs(contours, *, closed, dropout, scale=(1, 1)):
    """``scan_outline``'s pixels as runs along each row: (row, first column, column after the last).

    Without dropout control a closed outline's runs come straight from its
    spans, its centres on edges and its centre-aligned horizontal edges, so
    that a large glyph costs its rows and not its pixels.
    """
    if dropout or not closed:
        covered = sorted(
            scan_outline(contours, closed=closed, dropout=dropout, scale=scale), key=lambda pixel: pixel[::-1]
        )
        runs = []
        for column, row in covered:
            if runs and runs[-1][0] == row and runs[-1][2] == column:
                runs[-1][2] += 1
            else:
                runs.append([row, column, column + 1])
        return [tuple(run) for run in runs]
    contours, unit = _integral(contours, scale)
    half, whole = 32 * unit, 64 * unit
    segments = [(p, q) for contour in contours for p, q in zip(contour, contour[1:] + contour[:1], strict=True)]
    if not segments:
        return []
    ys = [p[1] for p, _ in segments]
    charge_painting((max(ys) - min(ys)) // whole * len(segments) // 4)
    pieces = defaultdict(list)
    for row, line in _crossings_by_line(segments, 1, unit).items():
        for start, end in _spans(line):
            pieces[row].append(((start - half) // whole + 1, -((half - end) // whole)))
        for position, _ in line:
            column, remainder = divmod(position - half, whole)
            if remainder == 0:
                pieces[row].append((column, column + 1))
    for (x, y), (next_x, next_y) in segments:
        row, remainder = divmod(y - half, whole)
        if remainder == 0:
            left, right = sorted((x, next_x)) if y == next_y else (x, x)
            pieces[row].append((-((half - left) // whole), (right - half) // whole + 1))
    runs = []
    for row in sorted(pieces):
        merged = []
        for start, stop in sorted(pieces[row]):
            if stop <= start:
                continue
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], stop)
            else:
                merged.append([start, stop])
        runs += [(row, start, stop) for start, stop in merged]
    return runs


def sampled_bold(strength, matrix=(1, 0, 0, -1)):
    """How far simulated bold smears a ClearType glyph through a ``matrix`` (as ``TransformedFont`` has it) along the
    device axes, as (pixels right, rows of samples down) for ``smoothed_mask``. ``strength`` is the bold's whole
    pixels, from the em. See ``smoothing``.

    The samples are smeared a pixel more than the strength along the glyph's x axis and the strength along its y
    axis, whichever ways they lie on the device: the driver takes those of the nearest quarter turn, so a slant
    such as a simulated italic's smears as upright. Rows of samples, not of pixels, count the reach down.
    """
    a, b, c, d = (0 if not value else 1 if value > 0 else -1 for value in matrix)
    across = a * (strength + 1) if a else b * strength
    down = c * (strength + 1) if c else d * strength
    return across, down


def _offset_contours(contours, scale, offsets):
    """Contours in font units after the first step of ``scale``, as (x, y, on-curve) points.

    The points of a component are scaled without its offset, which is scaled
    by itself and may be rounded: see ``TransformedFont._component_offsets``.
    """
    return [
        [(scale.across(u - ax) + x, scale.up(v - ay) + y, on) for (u, v), on in contour]
        for contour, (ax, ay, x, y) in zip(contours, chain(offsets or (), repeat((0, 0, 0, 0))), strict=False)
    ]


def scaled_contours(outline, scale, offsets=None):
    """A FreeType outline in font units, y up, through the driver's ``scale`` as flattened 26.6 contours, y down:
    see ``_offset_contours`` and ``_flatten``."""
    stage = _offset_contours(_raw_contours(outline), scale, offsets)
    raw = ([(scale.place(x, y), on) for x, y, on in contour] for contour in stage)
    flat = (_flatten(contour, half=lambda value: Fraction(value, 2)) for contour in raw)
    return [contour for contour in flat if contour is not None]


def device_contours(outline):
    """A FreeType outline of 26.6 points, y up, as flattened contours, y down: see ``_flatten``."""
    raw = ([((x, -y), on) for (x, y), on in contour] for contour in _raw_contours(outline))
    flat = (_flatten(contour, half=lambda value: Fraction(value, 2)) for contour in raw)
    return [contour for contour in flat if contour is not None]


def _dropout_spans(value, axis, crossings, crossings_below, vertices, line, *, closed):
    """Interior stretches along the centre line ``value`` of ``axis``, pixel ``line``, with vertices and ``closed``
    edges that only touch it, from the line's crossings (``_crossings_by_line``) and vertices (``_vertices_by_line``).

    A vertex's stretch is empty.
    """
    found = _spans(crossings.get(line, []))
    if not closed:
        # What is on one side of the line only has an edge on it.
        others = _spans(crossings_below.get(line, []))
        if others != found:
            found = [
                (max(start, first), min(end, last))
                for start, end in found
                for first, last in others
                if max(start, first) <= min(end, last)
            ]
    other = 1 - axis
    for contour, index in vertices.get(line, ()):
        point, following = contour[index], contour[(index + 1) % len(contour)]
        before, after = contour[index - 1][axis], following[axis]
        end = point
        if after == value and len(contour) > 2:
            if not closed:
                continue
            end, after = following, contour[(index + 2) % len(contour)][axis]
        if (before - value) * (after - value) > 0:
            found.append(tuple(sorted((point[other], end[other]))))
    return found
