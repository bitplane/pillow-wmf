"""A face realized through a matrix from its notional units to device pixels.

The matrix is the logical em size, the glyph orientation and the
world-to-device transform together.
"""

from dataclasses import dataclass, field, replace
from fractions import Fraction
from itertools import starmap
from math import ceil, floor, hypot, inf, isfinite, sqrt
from operator import sub

import freetype as ft

from .binary import ResourceLimitError
from .components import offset_grids
from .embolden import postscript_repeats
from .font_scaler import (
    OBLIQUE,
    driver_matrix,
    equal_scales,
    fix,
    fix_mul,
    hypotenuse,
    leaned,
    lines_per_em,
    postscript_cell,
    scaler,
    whole_em,
)
from .glyph import Glyph, GlyphCache, PendingMask, cleartype_end, cleartype_start
from .instructions import FontPrograms, Kind
from .mapping import rounded
from .numeric import efloat_sqrt, float32, half_away
from .outline_font import OutlineFont
from .outline_scan import (
    arc_commands,
    bold_strength,
    command_polygon,
    rounded_over,
    sampled_bold,
    smoothed_mask,
    spread,
)
from .postscript_outline import covering_samples, paints_touched, path_commands, postscript_contours, whole_advance
from .postscript_scan import ScanRules
from .scan_control import UNASKED
from .smoothing import CLEARTYPE_SAMPLES, GRAY_SAMPLES
from .text_math import glyph_rotation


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


def _nearest_start(first, samples) -> int:
    """The pixels from the edge before a ClearType bitmap's first sample to the edge nearest to it. The ink starts
    ``first`` 64ths of a pixel from the origin."""
    start = Fraction(first) / 64
    return cleartype_start(start + Fraction(samples // 2, samples), samples) - cleartype_start(start, samples)


def device_box(bounds, matrix) -> tuple[float, float]:
    """The device width and height of a font's notional bounding box (left, bottom, right, top) through a matrix."""
    left, bottom, right, top = bounds
    a, b, c, d = (abs(float(value)) for value in matrix)
    width, height = right - left, top - bottom
    return width * a + height * b, width * c + height * d


def fills_outlines(box, smoothing) -> bool:
    """Whether GDI fills a font's glyphs as outlines instead of caching bitmaps of them.

    It does once the font-wide box is more than 800 pixels tall or 1600
    wide, or half that where the glyphs would be smoothed. Outlines are
    never smoothed.
    """
    limit = 400 if smoothing else 800
    return box[1] > limit or box[0] > 2 * limit


def most_pixels(smoothing) -> int:
    """The pixels of the largest glyph that is drawn as a bitmap: the most that ``fills_outlines`` leaves, and a quarter
    more for a slant. The box that a damaged font states can be far smaller than its glyphs, and each of their pixels
    takes kilobytes."""
    return 800 * 500 if smoothing else 1600 * 1000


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


def bitmap_extent(bounds, matrix, units_per_em, *, slant=0) -> list[tuple[int, int]]:
    """The font-wide bitmap's first and past-last device pixels across and down.

    It is the box of the font's bounds (sheared for italic), widened by 1/64
    em up and down, through the matrix: its corners in 28.4, rounded half
    away from zero, then out to whole pixels.
    """
    left, bottom, right, top = bounds
    if slant:
        left, right = (x + half_away(Fraction(slant * y, 0x10000)) for x, y in ((left, bottom), (right, top)))
    margin = units_per_em >> 6
    corners = [(u, v) for u in (left, right) for v in (bottom - margin, top + margin)]
    extent = []
    for p, q in (matrix[:2], matrix[2:]):
        edges = [half_away((Fraction(p) * u + Fraction(q) * v) * 16) for u, v in corners]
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
    realized, _, blank = driver_matrix(matrix, face.units_per_em, postscript=not face.truetype)
    turned = bool(realized[1] or realized[2])
    if not (turned or blank):
        return True
    bounds = face.bounds
    if not (realized[0] or realized[3]):
        bounds = (bounds[0], -face.descent, bounds[2], face.ascent)
    slant = face.simulated_slant if oblique else 0
    extent = bitmap_extent(bounds, realized if turned else matrix, face.units_per_em, slant=slant)
    return all(low < high for low, high in extent)


# How often at most the ink of a glyph off the axes is made longer.
MOST_LONGER = 2000


@dataclass
class TransformedFont(OutlineFont):
    """A face realized through a notional-to-device matrix, as GDI draws and measures it."""

    ascent: int
    descent: int
    design_advances: dict
    # How glyphs are smoothed: None, "gray" or "cleartype".
    smoothing: str | None = None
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
    # Too narrow a font has glyphs without ink.
    blank: bool = False
    # The notional (left, bottom, right, top) that bounds the font's bitmaps
    # off a plain scale.
    bounds: tuple | None = None
    # Filled as outlines, at sizes GDI makes no glyph bitmaps for.
    outlined: bool = False
    # The slant of simulated italic: see ``FontFace.simulated_slant``.
    simulated_slant: int = OBLIQUE
    # A face with device metrics (VDMX): its cells by whole pixels per em,
    # and its average character width; None for a face without.
    device_metrics: dict | None = None
    average_width: int = 0
    # The face's strike, whose bitmaps stand in for the outlines it has; see ``strikes``.
    strike: object = None
    # The stems of a face with PostScript outlines, by glyph; see ``StandardStems``.
    standard_stems: object = None
    # The hints of such a face; see ``StemHints``.
    stem_hints: object = None
    # Rows of samples a pixel of ClearType ink; see ``FontFace.cleartype_rows``.
    cleartype_rows: int = 1
    # Whether instructions fit ClearType ink.
    fits_cleartype: bool = True
    # Whether the face asks for whole pixels per em; see ``ScaledWidths``.
    whole_pixels: bool = False
    # Whether text along the rows has the widths of text without smoothing.
    compatible_widths: bool = False
    # What fits the glyphs, for a TrueType face.
    instructions: FontPrograms | None = field(default=None, repr=False, compare=False)
    _frame: object = field(default=None, repr=False)
    _glyphs: GlyphCache = field(default_factory=GlyphCache, repr=False)
    _reflections: dict = field(default_factory=dict, repr=False)
    _slants: dict = field(default_factory=dict, repr=False, compare=False)
    _plain: "TransformedFont | None" = field(default=None, repr=False, compare=False)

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
                    _glyphs=GlyphCache(),
                    _reflections={},
                    _slants={},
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
                    _glyphs=GlyphCache(),
                    _reflections={},
                    _slants={},
                )
            return self._plain

    def glyph(self, index: int, max_pixels: int) -> Glyph:
        with self._lock:
            glyph = self._glyphs.lookup(index)
            if glyph is None:
                drawn = (
                    None if self.blank or self.strike is None else self.strike.device_bitmap(index, bold=self.embolden)
                )
                if self.blank:
                    glyph = Glyph((0, 0), (0, 0), b"", 0, index, 1)
                elif drawn is not None:
                    glyph = Glyph(*drawn, 0, index, 1)
                else:
                    glyph = self._draw(index, max_pixels)
                glyph = glyph.changed(path_source=self)
                self._glyphs.store(index, glyph)
        if not glyph.fits(max_pixels):
            raise ResourceLimitError("Glyph pixel limit exceeded")
        return glyph

    def path_figures(self, index: int) -> tuple:
        """The glyph's contours as path figures from its origin, in 28.4: (start, commands, closed) each."""
        return () if self.blank else tuple((*figure, True) for figure in self._commands(index))

    def _commands(self, index) -> list:
        """The start of each contour and its lines and cubic curves, in 28.4 from the glyph's origin."""
        if not self.postscript:
            _, contours = self._device_contours(index, arcs=True)
            return [figure for figure in map(arc_commands, contours) if figure is not None]
        _, outline, through, shift = self._driver_outline(index)
        return path_commands(outline, through, shift=shift)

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
        if equal_scales(across, down, vertical, self.average_width, half_away):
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

    def _draw(self, index, max_pixels):
        if self.outlined:
            return self._outline(index)
        return self._sampled(index, max_pixels) if self.smoothing else self._scan(index, max_pixels)

    def _scan(self, index, max_pixels):
        return super()._scan(index, min(max_pixels, most_pixels(None)))

    def _driver_matrix(self, index):
        """The matrix of a glyph with a PostScript outline, simulated italic included, before it is turned on its
        side."""
        # A glyph on its side is turned in a level run too, so its em keeps its fraction.
        return leaned(self.matrix if self._sideways(index) else self._device_matrix(), self.slant)

    def _touched(self) -> bool:
        if not self.postscript:
            return False
        return paints_touched(self._driver_matrix(None), self.units_per_em, GRAY_SAMPLES if self.smoothing else 1)

    def _scan_contours(self, index, rows=None, *, gray=False):
        if not self.postscript:
            return super()._scan_contours(index, rows, gray=gray)
        samples = GRAY_SAMPLES if self.smoothing else 1
        index, outline, through, shift = self._driver_outline(index, samples, self._touched())
        return index, postscript_contours(outline, through, self.units_per_em, samples, shift=shift)

    def _driver_outline(self, index, samples=1, touched=False) -> tuple:
        """A glyph's number, its PostScript outline with the stems where they belong for that many ``samples`` a pixel,
        the matrix that it goes through, and the pixels that it then moves by. The stems of a bitmap that covers all
        that they ``touched`` stay; those of a path go to the pixels at any size."""
        through, shift, corner = self._driver_matrix(index), (0, 0), (0, 0)
        if self._sideways(index):
            through, shift = self.turned.matrix(through), self._shift(index)
            corner = self.turned.descent, self.turned.ascent
        a, b, c, d = map(Fraction, through)
        with self._lock:
            index, outline = self._loaded_outline(index)
            if not a or not d:
                a, b, c, d = c, d, a, b  # On its side.
            if not touched and not (b and c):
                # The hints are for the glyph as it stands, also where it lies on its side, and before it is sheared.
                outline = self.stem_hints.fitted(
                    index,
                    outline,
                    abs(a),
                    abs(d),
                    lines=lines_per_em(through, self.units_per_em, samples),
                    smoothed=samples > 1,
                    corner=corner,
                    level=not c,
                    leaning=bool(b or c),
                    slope=b if a > 0 else -b,
                )
            return index, outline, through, shift

    def _sampled(self, index, max_pixels):
        """Smoothed ink, sampled as upright ink is, along the device's axes: see ``smoothed_mask``."""
        gray = self.smoothing == "gray"
        samples, rows = (GRAY_SAMPLES, GRAY_SAMPLES) if gray else (CLEARTYPE_SAMPLES, self.cleartype_rows)
        index, contours = self._scan_contours(index, None if gray else rows, gray=gray)
        empty = Glyph((0, 0), (0, 0), b"", 0, index, 1 if gray else 3, smoothing=self.smoothing)
        if not contours:
            return empty
        xs, ys = ([point[axis] for contour in contours for point in contour] for axis in (0, 1))
        width, height = (max(xs) - min(xs)) // 64, (max(ys) - min(ys)) // 64
        if (width + 3) * (height + 1) > min(max_pixels, most_pixels(self.smoothing)):
            raise ResourceLimitError("Glyph pixel limit exceeded")
        # Text in PostScript outlines is gray, never ClearType.
        repeats = self._repeats() if self.postscript and self._smeared() else 0
        bold = (0, 0)
        if self._smeared() and not self.postscript:
            bold = sampled_bold(self._strength(), self._glyph_matrix(index))
        most = (width + 4 + repeats + 2 * abs(bold[0])) * (height + 4 + 2 * abs(bold[1]))

        def draw():
            with self._lock:
                return self._sampled_mask(index, contours, xs, ys, bold, repeats)

        return Glyph.pending(
            PendingMask(draw, most, 64 * len(xs)),
            advance=0,
            index=index,
            channels=empty.channels,
            smoothing=self.smoothing,
        )

    def _sampled_mask(self, index, contours, xs, ys, bold, repeats):
        """The size, bearing and pixels of ``_sampled``'s glyph, whose ``contours`` have points at ``xs`` and ``ys``."""
        gray = self.smoothing == "gray"
        samples, rows = (GRAY_SAMPLES, GRAY_SAMPLES) if gray else (CLEARTYPE_SAMPLES, self.cleartype_rows)
        empty = (0, 0), (0, 0), b""
        scale = self._glyph_scaler(index)
        if scale.diagonal and not self.postscript:
            # ClearType's scan moves the overscaled outline, so by a 64th of a sample; gray moves by a pixel's.
            contours = contours.moved(1 if gray else Fraction(1, samples))
        a, b, c, d = self.matrix
        across = down = None
        if self.bounds is not None and (self.postscript or b or c or self._sideways(index)):
            # The font-wide bitmap cuts the columns before they are filtered, as ``_cropped`` cuts pixels.
            across, down = self.bitmap_box(index)
        (width, height), (left, top), pixels = smoothed_mask(
            contours,
            self.smoothing,
            **self._dropout_control(index),
            rows=rows,
            bold=bold,
            window=across,
            covering=self._covering(index),
            repeats=repeats,
        )
        if down is not None and pixels:
            low, high, most = down
            if low - top > most or top + height - high > most:
                return empty
            first, last = max(low, top), min(high, top + height)
            if last <= first:
                return empty
            pitch = (1 if gray else 3) * width
            pixels = pixels[(first - top) * pitch : (last - top) * pitch]
            top, height = first, last - first
            if not self._off_axes():
                left += self._raised(index, 0, floor(min(xs) / 64), across[0])
                if not gray and self._placed_sideways(index):
                    # The bitmap starts at the pixel edge nearest to its first sample, not at the one before it.
                    if self.matrix[0]:
                        left += _nearest_start(min(xs), samples)
                    else:
                        top += _nearest_start(min(ys), rows)
                top += self._raised(index, 1, first, low)
        if self._off_axes():
            left, top = (at + by for at, by in zip((left, top), self._slanted(index)[0], strict=True))
        return (width, height), (left, top), pixels

    def _outline_box(self, index, *, level):
        """The pixels that PostScript outlines keep, as ``bitmap_box`` gives them.

        A glyph is cut at the font's box, as long as it is along the text and as high as the cell in whole pixels, turned
        and widened to the whole pixels nearest to its bounds. Off the axes it is cut at the same box of its own ink too.
        """
        frame, scale = self.frame(), hypot(*map(_fixed, self.matrix[::2]))
        left, bottom, right, top = self.bounds
        if self._sideways(index):
            left, right = self.turned.ascent - top, self.turned.ascent - bottom
        boxes = []
        for (first, last), lean in (
            ((left * scale, right * scale), self.slant / 0x10000),
            *(() if level else ((self._ink_along(index), 0),)),
        ):
            corners = [
                (rounded(x) + lean * y, y) for x in (first, last) for y in (-frame.descent / 16, frame.ascent / 16)
            ]
            edges = [[x * along + y * up for x, y in corners] for along, up in zip(frame.base, frame.side, strict=True)]
            boxes.append([(rounded(min(axis)), rounded(max(axis))) for axis in edges])
        return [
            (max(lows), min(highs), inf)
            for lows, highs in (zip(*axis, strict=True) for axis in zip(*boxes, strict=True))
        ]

    def _ink_along(self, index) -> tuple[float, float]:
        """Where the ink of PostScript outlines starts and ends along the text, in pixels from the glyph's origin."""
        a, b, c, d = map(_fixed, self.matrix)
        across, down = Fraction(hypot(a, c)), Fraction(hypot(b, d))
        through, shift = (across, across * Fraction(self.slant, 0x10000), 0, -down), (0, 0)
        if self._sideways(index):
            through, shift = self.turned.matrix(through), self._corner((across, 0, 0, -down))
        with self._lock:
            _, outline = self._loaded_outline(index)
            contours = postscript_contours(outline, through, self.units_per_em, shift=shift, thin=True)
        ends = [x for contour in contours for x, _ in contour] or [0]
        return min(ends) / 64, max(ends) / 64

    def _covering(self, index) -> int | None:
        if not self.postscript:
            return None
        a, b, c, d = self._driver_matrix(index)
        # The driver measures stems along the letter's own line, which goes across the text where it lies on its side.
        return covering_samples(self.standard_stems[index], *((b, d) if self._sideways(index) else (a, c)))

    def _scan_rules(self, index):
        matrix = self._driver_matrix(index)
        if self._sideways(index):
            matrix = self.turned.matrix(matrix)
        return ScanRules(matrix, self.units_per_em, self.standard_stems.stated(index))

    def _smeared(self) -> bool:
        """The scaler emboldens the finished bitmap along the device axes, and that of PostScript outlines always."""
        a, b, c, d = self.matrix
        return self.embolden and (self.postscript or not (b or c) or not (a or d))

    def _strength(self) -> int:
        _, b, _, d = self.matrix
        return bold_strength(pixels_per_em(b, d, self.units_per_em))

    def _bolder(self, contours):
        # PostScript outlines are bold as bitmaps only.
        return contours if self.postscript else super()._bolder(contours)

    def _finished(self, pixels, index):
        if not self.postscript:
            return self._cropped(super()._finished(pixels, index), index)
        return self._cropped(spread(pixels, (1, 0), self._repeats()) if self._smeared() else pixels, index)

    def _repeats(self) -> int:
        """How many pixels to the right simulated bold repeats the bitmaps of PostScript outlines, whichever way the
        text runs."""
        _, b, _, d = self.matrix
        return postscript_repeats(pixels_per_em(b, d, self.units_per_em))

    def _outline(self, index):
        """The glyph as 28.4 polygons, which only the pixels they show on cost anything to draw."""
        polygons = tuple(polygon for polygon in starmap(command_polygon, self._commands(index)) if polygon)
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
        _, contours = self._device_contours(index, arcs=True)
        points = [point for contour in contours for point, _ in contour]
        if not points:
            return 0
        xs, ys = [x for x, _ in points], [-y for _, y in points]
        left, right = (min(xs) + 31) >> 6, (max(xs) + 32) >> 6
        bottom, top = (min(ys) + 31) >> 6, (max(ys) + 32) >> 6
        right, top = right + (left == right), top + (bottom == top)
        across, down = fix(self.matrix[0]), fix(-self.matrix[3])
        start, _, end, _ = self.bounds
        first, last = (fix_mul(start << 4, across) >> 4) - 2, ((fix_mul(end << 4, across) + 15) >> 4) + 1
        high, low = fix_mul(down, -self.ascent), fix_mul(down, self.descent)
        if left > last or right < first or -top > low or -bottom < high:
            return 0
        if max(high + top, -bottom - low) > max(10, abs(fix_mul(down, self.units_per_em))):
            return 0
        cuts = first - left, right - last
        if max(cuts) > max(10, ((last - first + 7) & ~7) >> 2):
            return 0
        return max(left, first)

    @property
    def slant(self) -> int:
        """The 16.16 share of y that a simulated italic shears x by."""
        return self.simulated_slant if self.oblique else 0

    def _scaler(self):
        return scaler(
            self._device_matrix() if self.device_metrics is not None else self.matrix,
            self.units_per_em,
            slant=self.slant,
            # Only the bold of TrueType outlines has room made for it.
            embolden=self.embolden and not self.postscript,
            whole=self.whole_pixels,
        )

    def _instructed(self, index, scale, contours, *, arcs):
        """The driver runs a font's instructions on the upright outline, whichever way the text runs, and turns what
        they make of it.
        """
        fitted = None if arcs or self.instructions is None else self._fitted_contours(index, scale)
        return contours if fitted is None else fitted

    def _turned_origin(self, index, scale) -> int:
        # Fitted glyphs have it on the grid.
        if not self._cleartype() or self.fits_cleartype or self.composites is None:
            return 0
        return scale.scale(self.composites.origin(index), 0)[0]

    def _stripes_along(self, index) -> bool:
        """Whether a glyph on its side has the parts of ClearType's pixels, in one row of samples, up its height."""
        a, _, _, d = self._glyph_matrix(index)
        return self._cleartype() and self.cleartype_rows == 1 and not (a or d)

    def _kind(self, index) -> dict:
        """What instructions can learn of a glyph."""
        a, b, c, d = map(Fraction, self._glyph_matrix(index))
        # Simulated italic stretches only glyphs that a transform turns or leans off the axes.
        lean = Fraction(self.slant, 0x10000) if (a or d) and (b or c) else 0
        return {
            # As the baseline runs: glyphs that only lean from it are stretched.
            "rotated": bool(a and c),
            "stretched": hypotenuse(fix(a), fix(c)) != hypotenuse(fix(b + a * lean), fix(d + c * lean)),
        }

    def _fitted_contours(self, index, scale) -> list | None:
        """The upright outline as instructions fit it, None where they don't run."""
        if self._cleartype() and not self.fits_cleartype:
            return None
        fitted = self.instructions.fitted(index, *self._fitting(index, scale), bold=self.embolden)
        return None if fitted is None else fitted.contours()

    def _asked(self, index):
        if self.instructions is None:
            return UNASKED
        own = None if self._cleartype() and not self.fits_cleartype else index
        return self.instructions.asked(own, *self._fitting(index, self._glyph_scaler(index)), bold=self.embolden)

    def _fitting(self, index, scale) -> tuple:
        """The size, the kind and the grids that instructions fit a glyph for."""
        cleartype = self._cleartype()
        kind = Kind(
            cleartype=cleartype,
            gray=self.smoothing == "gray",
            compatible=cleartype and self.compatible_widths and not self._glyph_matrix(index)[2],
            vertical=self._stripes_along(index),
            symmetric=cleartype and self.cleartype_rows > 1,
            **self._kind(index),
        )
        return scale.per_em, kind, offset_grids(scale.turn, cleartype=cleartype)

    def _shift(self, index) -> tuple:
        """By the height of the glyph's cell above its baseline, and the font's descent across the run.

        Off the axes every glyph starts at the font's ascent, and the sum is rounded instead of its parts. PostScript
        outlines are not moved by whole pixels.
        """
        if self.postscript or self._off_axes():
            right, down = self._corner(self.matrix)
            return (right, down) if self.postscript else (rounded(right), -rounded(-down))
        a, b, c, d = map(_fixed, self.matrix)
        descent = self.turned.descent
        # Halves of the descent go to the right and to the top.
        return self._top(index, a) + rounded(-b * descent), self._top(index, c) - rounded(d * descent)

    def _top(self, index, along) -> int:
        """The pixels from a glyph's top to its origin, along one of the page's axes.

        The driver scales it to 64ths of a pixel first, as it does the outline's points.
        """
        _, top = self.turned.cell(index)
        return half_away(Fraction(rounded(along * top * self._room() * 64), 64))

    def _room(self) -> Fraction:
        """The share of its em that a glyph on its side is drawn at, which leaves room for simulated bold."""
        em = pixels_per_em(self.matrix[1], self.matrix[3], self.units_per_em)
        return Fraction(em - bold_strength(em), em) if self.embolden and em > 50 else Fraction(1)

    def _corner(self, matrix) -> tuple:
        """Where the em of PostScript outlines on their side starts through a ``matrix``, held in 16.16.

        Simulated italic shears them about the baseline, below which the descent lies.
        """
        a, b, c, d = map(_fixed, leaned(matrix, self.slant if self.postscript else 0))
        return a * self.turned.ascent - b * self.turned.descent, c * self.turned.ascent - d * self.turned.descent

    def _cleartype(self) -> bool:
        return self.smoothing == "cleartype"

    def _cropped(self, pixels, index):
        """The pixels within the font-wide bitmap, which has room for the simulated bold of PostScript outlines only.

        It is the box of the font's bounds (sheared for italic), widened by
        1/64 em up and down, through the matrix. A glyph that reaches far
        beyond it is dropped.
        """
        if not pixels or self.bounds is None:
            return pixels
        if not (self.postscript or self.matrix[1] or self.matrix[2] or self._sideways(index)):
            return pixels
        limits, moves = [], []
        for axis, (low, high, most) in enumerate(self.bitmap_box(index)):
            values = [pixel[axis] for pixel in pixels]
            first = min(values)
            if low - first > most or max(values) + 1 - high > most:
                return set()
            limits.append((low, high))
            moves.append(self._raised(index, axis, first, low))
        ((x0, x1), (y0, y1)), (dx, dy) = limits, self._slanted(index)[0] if self._off_axes() else moves
        return {(x + dx, y + dy) for x, y in pixels if x0 <= x < x1 and y0 <= y < y1}

    def _placed_sideways(self, index) -> bool:
        """Whether a glyph lies on its side and is placed by its bitmap, as TrueType outlines are."""
        return not self.postscript and self._sideways(index)

    def _raised(self, index, axis, first, low) -> int:
        """How far across or down a glyph on its side along the axes is moved, whose ink starts at ``first`` and is cut
        at ``low``: what the cut leaves starts where the whole glyph would."""
        if not self._placed_sideways(index):
            return 0
        return min(0, first - low) if low > -inf else 0

    def _off_axes(self) -> bool:
        """Whether the outlines are TrueType's and run along neither the rows nor the columns."""
        a, b, c, d = self.matrix
        return not self.postscript and bool(b or c) and bool(a or d)

    def _bitmap_edges(self, index) -> list[tuple[int, int, int]]:
        """The driver's bitmap of a glyph off the axes, across and down: its first pixel, the one past its last, and the
        pixel that it is placed at.

        The bitmap is that of the outline's points, those off its curves too, in samples, and then of the whole pixels
        around them. ClearType is placed by the exact corner and shift, rounded together.
        """
        _, contours = self._device_contours(index)
        cleartype = self._cleartype()
        if cleartype:
            scales = CLEARTYPE_SAMPLES, self.cleartype_rows
        else:
            scales = (GRAY_SAMPLES if self.smoothing == "gray" else 1,) * 2
        diagonal = self._glyph_scaler(index).diagonal  # Moved right before it is scanned.
        shift = self._corner(self.matrix) if self._sideways(index) else (0, 0)
        whole = self._shift(index) if self._sideways(index) else (0, 0)
        edges = []
        for axis, samples in enumerate(scales):
            up = -1 if axis else 1  # Rounded with y up.
            nudge = 0 if axis else diagonal
            values = [up * samples * point[axis] + nudge for contour in contours for point, _ in contour]
            first, last = floor((min(values) + 31) / 64), floor((max(values) + 32) / 64)
            last += first == last
            corner, place = (last, -(-last // samples)) if axis else (first, first // samples)
            if cleartype:
                place = rounded_over(corner - up * samples * whole[axis], samples, up * shift[axis])
            pixels = first // samples, -(-last // samples)
            edges.append((-pixels[1], -pixels[0], -place) if axis else (*pixels, place))
        return edges

    def _slanted(self, index) -> tuple[tuple[int, int], tuple[int, int]]:
        """How far the bitmap of a glyph off the axes is moved from where its pixels lie, and where its ink counts as
        starting and ending along the run, 28.4.

        The glyph's black box along the run and the font's cell across it make a box on the device, its corners cut off
        to 28.4. The bitmap starts no sooner than a pixel before that box. While it goes more than a pixel past the
        box's end, the ink is made a pixel longer both ways.
        """
        if index not in self._slants:
            self._slants[index] = self._computed_slant(index)
        return self._slants[index]

    def _computed_slant(self, index):
        if not self._device_contours(index)[1]:
            return (0, 0), (0, 16)
        starts, sizes, places = [], [], []
        limits = [(-inf, inf, inf)] * 2 if self.bounds is None else self.bitmap_box(index)
        for (first, last, place), (low, high, _) in zip(self._bitmap_edges(index), limits, strict=True):
            starts.append(max(first, low))
            sizes.append(min(last, high) - starts[-1])
            places.append(place)
        if min(sizes) <= 0:
            return (0, 0), (0, 16)
        # Along the glyph's own baseline, which the run need not follow.
        a, _, c, _ = self.unit_matrix_entries()
        base, length = self.unit(a, c), unit_vector(16 * a, 16 * c)[0]
        span = self.ink_spans.get(index, (0, 0))
        if self.oblique and index in self.ink_spans and not self._sideways(index):
            span = (
                x + int(Fraction(self.slant * y, 0x10000)) for x, y in zip(span, self.ink_heights[index], strict=True)
            )
        start, end = (half_away(float32(edge * length)) for edge in span)
        if self.embolden:
            end += 16 * (self._strength() + 1)
        start, end = start & ~15, (end + 15) & ~15
        frame = self.frame()
        sides = [[int(float32(up * across)) for across in (frame.ascent, -frame.descent)] for up in frame.side]
        for _ in range(MOST_LONGER):
            fits = True
            for axis, (along, side) in enumerate(zip(base, sides, strict=True)):
                corners = [int(float32(along * reach)) + across for reach in (start, end) for across in side]
                places[axis] = max(places[axis], (min(corners) >> 4) - 1)
                fits &= places[axis] + sizes[axis] <= ((max(corners) + 15) >> 4) + 1
            if fits:
                break
            start, end = start - 16, end + 16
        return tuple(map(sub, places, starts)), (start, end)

    def slanted_ink(self, index) -> tuple[int, int] | None:
        """Where the ink of a glyph of TrueType outlines starts and ends along a run off the axes, 28.4 (see
        ``_slanted``); None for other glyphs."""
        if index not in self.ink_spans or not self._off_axes():
            return None
        return self._slanted(index)[1]

    def bitmap_box(self, index):
        """The font-wide bitmap's first and past-last pixels across and down, and how far beyond them a glyph may
        reach before it is dropped. See ``_cropped``."""
        em = pixels_per_em(self.matrix[1], self.matrix[3], self.units_per_em)
        a, b, c, d = self.matrix
        level = not (b or c) or not (a or d)
        if self.postscript:
            (low, high, most), rows = self._outline_box(index, level=level)
            return (low, high + self._repeats() * self.embolden, most), rows
        box = []
        if level and self._placed_sideways(index):
            return self._level_box(index)
        extent = bitmap_extent(self.bounds, self.matrix, self.units_per_em, slant=self.slant)
        for axis, (low, high) in enumerate(extent):
            size = high - low + (max(0, 2 * em - 1) // 100 + 1 if self.embolden else 0)
            box.append((low, high, max(10, em if axis else ((size + 7) & ~7) >> 2)))
        return box

    def _level_box(self, index):
        """``bitmap_box`` for a glyph on its side in a run along the rows or columns, which the run cuts across.

        The font's box stands upright there too, a pixel wider and in a level run two on the left, around the glyph as
        it lies at the font's ascent.
        """
        left, _, right, _ = self.bounds
        box = []
        for axis, along in enumerate(map(Fraction, self.matrix[::2])):
            if not along:
                box.append((-inf, inf, inf))
                continue
            low, high = sorted((along * left, along * right))
            # The glyph's own top is as in ``_shift``, the ascent at its scale only in a level run.
            ascent = (along if axis else _fixed(along)) * self.turned.ascent
            by = half_away(ascent) - self._top(index, _fixed(along))
            box.append((floor(low) - (1 if axis else 2) - by, ceil(high) + 1 - by, inf))
        return box

    def advance(self, index: int) -> tuple[int, int]:
        """The glyph's device advance vector in 28.4 units scaled by 2^32.

        A scale-only transform scales the design width by its 16.16 pixels
        per unit and rounds to whole pixels; others round it to whole pixels
        at the transformed x axis's pixels per em and lay it along that axis.
        Runs place glyphs by logical extents instead; see ``TextPreparation``.
        """
        return self._advance(index, self._device_matrix() if self.advance_matrix is None else self.advance_matrix)

    @property
    def widened(self) -> bool:
        """Whether simulated bold adds a pixel to the advances, which with PostScript outlines are wider already."""
        return self.embolden and not self.postscript

    def advance_column(self):
        """How far a unit of the font runs along the page's axes. PostScript outlines' driver holds that in 16.16."""
        a, _, c, _ = self._device_matrix()
        return (_fixed(a), _fixed(c)) if self.postscript else (a, c)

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
        a, c = self.advance_column()
        length = float32(sqrt(float(a) ** 2 + float(c) ** 2) * 16)
        width = half_away(float32(units * length))
        pixel = 16 if bold and self.widened and units else 0
        if not matrix[0] and not matrix[3]:
            # A quarter turn keeps whole pixels.
            if self.widened and self._sideways(index):
                width = float(width * self._room())
            whole = self._advance_pixels(index, matrix) if self.postscript else int(width / 16 + 0.5)
            width = 16 * whole + pixel
            return width, tuple(width if value > 0 else -width if value else 0 for value in (a, c))
        unit = unit_vector(*matrix_column(self, 0))[1]
        return width + pixel, tuple(
            floor(float32(units * float32(16 * value))) + half_away(pixel * along)
            for value, along in zip((a, c), unit, strict=True)
        )

    def advance_length(self, index: int) -> float:
        """The length ``glyph_advance`` gives, but not rounded to 28.4 units where the notional width only scales."""
        a, b, c, d = self._device_matrix()
        if not b and not c or not a and not d:
            return self.glyph_advance(index)[0]
        units = self.design_advances.get(index, 0)
        a, c = self.advance_column()
        length = float32(sqrt(float(a) ** 2 + float(c) ** 2) * 16)
        return float32(units * length) + (16 if self.widened and units else 0)

    def _advance(self, index, matrix, bold=True):
        a, b, c, _ = matrix
        pixels = self._advance_pixels(index, matrix, bold)
        if not b and not c:
            return ((pixels if a >= 0 else -pixels) * 16 << 32, 0)
        # Whole pixels laid along the transformed x axis.
        length = sqrt(float(a) ** 2 + float(c) ** 2)
        return tuple(half_away(Fraction(pixels * float(value) / length) * 16 * (1 << 32)) for value in (a, c))

    def _advance_pixels(self, index, matrix, bold=True):
        """The whole pixels a glyph advances, with simulated bold's unless ``bold`` is false."""
        a, b, c, _ = matrix
        units = self.design_advances.get(index, 0)
        if not b and not c and not self.postscript:
            scale = Fraction(half_away(abs(Fraction(a)) * 65536), 65536)
            if self._sideways(index) and not (self.matrix[1] or self.matrix[2]):
                # A glyph on its side is turned in a level run too, and advances as at an em of whole pixels.
                scale = _fixed(Fraction(half_away(scale * self.units_per_em), self.units_per_em) * self._room())
            pixels = half_away(units * scale)
            return pixels + (1 if bold and self.widened and pixels else 0)
        bold = 1 if bold and self.widened and units else 0
        # Rounded half up at the transformed x axis's whole pixels per em, for PostScript outlines always.
        em = int(sqrt(float(a) ** 2 + float(c) ** 2) * self.units_per_em + 0.5)
        if self.postscript:
            return whole_advance(units, em, self.units_per_em)
        return int(Fraction(units * em, self.units_per_em) + Fraction(1, 2)) + bold

    def vertical(self, units: int) -> tuple[int, int]:
        """A notional vertical offset as a 28.4 device vector.

        A scale-only transform takes whole pixels at its 16.16 vertical scale,
        from the unrounded em as the horizontal path does.
        """
        a, b, c, d = self._device_matrix()
        if not b and not c:
            d = self.matrix[3]
            scale = Fraction(half_away(abs(Fraction(d)) * 65536), 65536)
            pixels = half_away(abs(units) * scale)
            return (0, pixels * 16 if (d < 0) == (units < 0) else -pixels * 16)
        return tuple(half_away(Fraction(value) * units * 16) for value in (b, d))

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
        if not a and not d and not self._cleartype():
            glyph = self._unstyled().glyph(index, 1 << 30)
            top = -glyph.bearing[0] if b < 0 else glyph.bearing[0] + glyph.size[0]
            return top * 16, (top - glyph.size[0]) * 16
        length = float32(sqrt(float(b) ** 2 + float(d) ** 2) * 16)
        low, high = span
        return (half_away(float32(high * length)) + 15) & ~15, half_away(float32(low * length)) & ~15

    def ink_reach(self, index: int) -> tuple[int, int]:
        """The glyph's 28.4 ink start and end along its baseline, in whole pixels.

        Along the device's axes they are the bitmap's, as it is before any
        reflection, or the pixels that ClearType samples of the outline's
        box. At other angles the box is rounded out. Simulated italic shears
        the box and bold widens it by a pixel, except turned by a quarter. An
        empty glyph's ink is one pixel, as the driver has it.
        """
        span = self.ink_spans.get(index)
        if span is None:
            return 0, 16
        a, b, c, d = self._device_matrix()
        quarter = not a and not d
        along_axis = quarter or not b and not c
        if along_axis and not self._cleartype():
            if quarter:
                glyph = self.glyph(index, 1 << 30)
                start, size = glyph.bearing[1], glyph.size[1]
                if not size:
                    return 0, 16  # The font's box leaves nothing of a thin letter.
                backward = c < 0
            else:
                # A glyph on its side has its own place in whole pixels each way.
                backward = a < 0 and self._sideways(index)
                glyph = (self.reflected(True, False) if a < 0 and not backward else self).glyph(index, 1 << 30)
                start, size = glyph.bearing[0], glyph.size[0]
            return (-(start + size) * 16, -start * 16) if backward else (start * 16, (start + size) * 16)
        if self.oblique and not quarter:
            span = tuple(
                float(x + Fraction(self.slant * y, 0x10000)) for x, y in zip(span, self.ink_heights[index], strict=True)
            )
        length, _ = unit_vector(*matrix_column(self, 0))
        low, high = (half_away(float32(edge * length)) for edge in span)
        bold = 16 if self.embolden and not quarter else 0
        if along_axis:
            return 16 * cleartype_start(Fraction(low, 16)), 16 * cleartype_end(Fraction(high, 16)) + bold
        return low & ~15, (high + bold + 15) & ~15

    def _columns(self, index: int) -> tuple[int, int]:
        """The columns of pixels whose centres an outline spans, before simulated bold: the first, and past the last."""
        _, contours = self._scan_contours(index)
        xs = [x for contour in contours for x, *_ in contour] or [0]
        if self._touched():
            return min(xs) // 64, -(-max(xs) // 64)
        return (min(xs) + 31) // 64, (max(xs) + 32) // 64

    def mirrored_reach(self, index: int) -> tuple[int, int]:
        """``ink_reach`` on a page mirrored across, where the bitmap is that of the reflected outline.

        Unsmoothed, the bitmap has a column even for an outline that spans no
        pixel centre, and simulated bold widens it to the left.
        """
        if self._cleartype() or index not in self.ink_spans:
            return self.ink_reach(index)
        if self.smoothing:
            glyph = self.glyph(index, 1 << 30)
            first, last = glyph.bearing[0], glyph.bearing[0] + glyph.size[0]
        else:
            first, last = self._columns(index)
            last = max(last, first + 1)
            if self._smeared():
                first -= self._repeats() if self.postscript else 1 + self._strength()
        return -last * 16, -first * 16

    def frame(self) -> "Frame":
        """The realized font's unit vectors, cell extents and alignment vectors."""
        if self._frame is None:
            self._frame = self._compute_frame()
        return self._frame

    def unit_matrix_entries(self):
        """The float32 matrix the driver takes the glyphs' unit vectors from: in 16.16, that of PostScript outlines."""
        matrix = self._device_matrix() if self.unit_matrix is None else self.unit_matrix
        return tuple(float32(_fixed(value) if self.postscript else value) for value in matrix)

    def unit(self, x, y) -> tuple[float, float]:
        """The unit vector along a column of the font's matrix, as the font driver gives it: in 16.16 for PostScript
        outlines, from the column in 16.16."""
        if self.postscript:
            x, y = _fixed(x), _fixed(y)
        if not x or not y:
            return tuple(float((value > 0) - (value < 0)) for value in (x, y))
        _, unit = unit_vector(x, y)
        return tuple(float32(_fixed(value)) for value in unit) if self.postscript else unit

    def _compute_frame(self):
        a, b, c, d = self.unit_matrix_entries()
        if not b and not c:
            up, down = self.vertical(self.ascent), self.vertical(-self.descent)
            cell = self._postscript_cell(b, d) if self.postscript else self._device_cell()
            if cell is not None:
                # In whole pixels, by the outlines' driver or by the device metrics at the whole pixel em.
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
        base_length, side_length = (unit_vector(*(16 * value for value in column))[0] for column in ((a, c), (b, d)))
        base, side = self.unit(a, c), self.unit(b, d)
        margin = self.units_per_em >> 6
        top = half_away(float32(float32(-(self.ascent + margin)) * side_length))
        bottom = half_away(float32(float32(self.descent + margin) * side_length))
        ascent, descent = ((15 - top) >> 4) * 16, ((bottom + 15) >> 4) * 16
        if self.postscript:
            # These keep their upright cell.
            ascent, descent = (16 * pixels for pixels in self._postscript_cell(b, d))
        return Frame(
            base,
            side,
            base_length,
            ascent,
            descent,
            tuple(half_away(float32(ascent * value)) for value in side),
            tuple(half_away(float32(-descent * value)) for value in side),
        )

    def _postscript_cell(self, across, down):
        """The whole pixel ascent and descent of a font with PostScript outlines, by its side vector a unit."""
        sides = (value * self.units_per_em for value in (across, down))
        return postscript_cell(self.ascent, self.descent, self.units_per_em, *sides)

    def offset(self, units: int) -> tuple[int, int]:
        """A notional vertical offset (y up) as whole device pixels, as the driver places decorations."""
        _, b, c, d = (float32(value) for value in self._device_matrix())
        if not b and not c:
            return (0, -((_y_scale(d) * units >> 15) + 1 >> 1))
        return tuple(((half_away(16 * float32(units * value)) >> 3) + 1) >> 1 for value in (b, d))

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

    def blank_begins_before(self, index: int) -> bool:
        """Whether a blank glyph has its pixel before its start, in a run that goes back over the page's axes.

        PostScript outlines without ink have the page's first pixel from the origin that lies in the font's box.
        """
        frame = self.frame()
        if not self.postscript or self.bounds is None or index in self.ink_spans or min(frame.base) >= 0:
            return False
        low, high, _ = self.bitmap_box(index)[0 if frame.base[0] else 1]
        return max(low, min(0, high - 1)) >= 0

    def turned_samples(self) -> bool:
        """Whether ClearType samples the glyphs along the run as it would upright.

        So it does turned by a quarter or a half: see ``cleartype_end``. A quarter turn takes the run down the page,
        where a pixel has as many samples as the ink has rows of them.
        """
        a, b, c, d = self.matrix
        return self._cleartype() and (not a and not d or not b and not c and a < 0 < d)

    def _samples_along(self) -> int:
        """How many samples ClearType takes of a pixel along a run on the page's axes."""
        return CLEARTYPE_SAMPLES if self.matrix[0] else self.cleartype_rows

    def _span(self, index: int) -> tuple[Fraction, Fraction]:
        """Where the glyph's ink starts and ends along the run, in pixels from its origin.

        The ink is the outline's control box, sheared for italic. Turned by
        a quarter, its ends are in 26.6, as the rasterizer has them; turned by
        a half, they are exact. The caller holds the font's lock.
        """
        face = self._ft_face()
        face.load_glyph(index if 0 <= index < face.num_glyphs else 0, ft.FT_LOAD_NO_SCALE | ft.FT_LOAD_NO_BITMAP)
        shear = Fraction(self.slant, 0x10000)
        points = face.glyph.outline.points
        if self._sideways(index):
            _, top = self.turned.cell(index)
            points = [(top - y, x - self.turned.descent) for x, y in points]
        xs = [x + shear * y for x, y in points] or [0]
        length = self.frame().base_length
        if self.matrix[0]:
            return min(xs) * Fraction(length) / 16, max(xs) * Fraction(length) / 16
        return tuple(Fraction(half_away(float32(float(x) * length * 4)), 64) for x in (min(xs), max(xs)))

    def _sampled_end(self, index: int) -> int:
        end = self._span(index)[1] + self.embolden
        if self.bounds is not None and not self.matrix[0]:
            # The font-wide bitmap leaves no room for simulated bold.
            right = self.bounds[2] + half_away(Fraction(self.slant * self.bounds[3], 0x10000))
            end = min(end, Fraction(half_away(abs(Fraction(self.matrix[2])) * right * 16), 16))
        return cleartype_end(end, self._samples_along())

    def sampled_end(self, index: int) -> int:
        """The whole pixels along the run from the origin that ClearType's samples of the glyph's ink cover.

        Simulated bold adds a pixel, within the font-wide bitmap.
        """
        with self._lock:
            return self._sampled_end(index)

    def sampled_start(self, index: int) -> int:
        """The first whole pixel along the run from the origin that ClearType's samples of the glyph's ink cover."""
        with self._lock:
            return cleartype_start(self._span(index)[0], self._samples_along())

    def ink(self, index: int) -> tuple[int, int]:
        """The glyph's black-box start and end along the baseline, 28.4."""
        left, right = self.ink_spans.get(index, (0, 0))
        length = self.frame().base_length
        return half_away(float32(left * length)), half_away(float32(right * length))

    def outline_ink(self, index: int) -> tuple[int, int] | None:
        """Where along a baseline off the axes PostScript outlines start and end, both rounded down in 28.4: with their
        simulated italic, but without the columns that simulated bold adds. None for other glyphs.

        A glyph without ink has a pixel within the font's box. The driver measures it along the page's rows, not the
        baseline, and so puts it before the start of a text that goes back over the page where the box ends there."""
        if not self.postscript or not all(self.frame().base):
            return None
        if self.bounds is not None and index not in self.ink_spans:
            (low, high, _), _ = self._outline_box(index, level=True)
            left = max(low, min(0, high - 1))
            return 16 * left, 16 * left + 16
        start, end = self._ink_along(index)
        return floor(16 * start), floor(16 * end)


def _fixed(value) -> Fraction:
    """A scale held in 16.16, rounded half away from zero."""
    return Fraction(half_away(Fraction(value) * 65536), 65536)


def pixels_per_em(b, d, units_per_em) -> int:
    """The whole pixels per em along a matrix column (b, d), as the driver rounds them."""
    return int(sqrt(float(b) ** 2 + float(d) ** 2) * units_per_em + 0.5)


def _y_scale(d) -> int:
    """The driver's 16.16 notional-to-device y scale, notional y pointing down."""
    return half_away(-Fraction(d) * 65536)


def unit_vector(x, y):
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


def matrix_column(font, column):
    a, b, c, d = font.unit_matrix_entries()
    return (float32(a) * 16, float32(c) * 16) if column == 0 else (float32(b) * 16, float32(d) * 16)
