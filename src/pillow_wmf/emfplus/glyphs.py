"""One font size as GDI+ realizes it through DirectWrite: glyph masks, advances and outlines.

A ``GlyphSource`` belongs to a face, a transform and a way of drawing. Unsmoothed
masks come from the same TrueType scan rules as those of GDI's transformed
text, and the others count samples that are scanned like them.
"""

from collections import defaultdict
from ctypes import byref
from dataclasses import dataclass, field, replace
from enum import Enum
from fractions import Fraction
from itertools import accumulate, chain, pairwise
from math import ceil, floor, hypot, isfinite, isqrt

import freetype as ft
from PIL import Image

from ..binary import ResourceLimitError
from ..budget import charge_bitmap_work, charge_painting
from ..components import offset_grids
from ..embolden import embolden, postscript_turned, repeated, thicken, turned_clockwise
from ..font import FontFace
from ..font_scaler import OBLIQUE, em_scaler, fix, fix_div, fix_mul, hypotenuse, lines_per_em
from ..font_tables import StandardStems
from ..freetype_face import UnrealizedFont, load_fitted, load_placed
from ..gdi import UnsupportedOperation
from ..glyph import Glyph, GlyphCache, pixel_mask
from ..instructions import Fitted, FontPrograms, Kind
from ..numeric import float32
from ..outline_font import OutlineFont
from ..outline_scan import bold_strength, from_on_curve, raw_contours, scan_outline, sign, turning_arcs
from ..postscript_outline import LARGE, PlainOutline, bent_lines, stem_darkening
from ..postscript_scan import ScanRules
from ..stem_hints import StemHints
from .outline import Builder, Outline
from .single import Matrix, divide, f32

type Em = tuple[int, int, int, int]  # 16.16 pixels: the em's x and y axes on the device, (xx, xy, yx, yy), y up.
type Linear = tuple[float, float, float, float]  # m11, m12, m21 and m22 of a row-vector transform, y down.

SMALLEST = 2.0**-16  # DirectWrite takes a smaller number of pixels for none.
LARGEST = 32768  # Pixels per em from which a font has no bitmaps.
LARGE_BOLD = 50  # Pixels per em up to which DirectWrite makes PostScript letters bold in their bitmaps.
WIDEST = 5000  # DirectWrite's bitmaps have 16-bit sizes, in samples. Wider ClearType is drawn as a path here.
SIXTHS = 6  # DirectWrite measures the ink of glyphs in such parts of a pixel across, whatever the way of drawing.
MASK_WORK = 3000  # Of a glyph that has to be drawn, besides its pixels.


class Smoothing(Enum):
    """How a glyph covers pixels: the samples of one, across and down, which are also the positions in it."""

    NONE = 1, 1, ft.FT_LOAD_TARGET_MONO
    GRAY = 4, 4, ft.FT_LOAD_TARGET_NORMAL
    CLEAR_TYPE = 6, 1, ft.FT_LOAD_TARGET_LCD

    def __init__(self, across: int, down: int, target: int):
        self.across, self.down, self.target = across, down, target
        self.samples = across, down


def enlarged(linear: Linear, units_per_em: int) -> Linear | None:
    """A transform in pixels per font unit, made larger where its em is less than 2 pixels high.

    None if nothing is left of it. GDI+ turns such tiny text the wrong way.
    """
    if not all(isfinite(value) and abs(value) < LARGEST for value in linear):
        return linear
    m11, m12, m21, m22 = map(fix, linear)
    em = hypotenuse(m22, m21) * units_per_em
    if em + 0x8000 >> 16 >= 2:
        return linear
    if not em:
        return None
    if m12 or m21:
        factor = (2 << 32) / em
        return tuple(floor(value * factor / 65536 + 0.5) / 65536 for value in (m11, -m12, -m21, m22))
    down = floor((2 << 16) / units_per_em + 0.5)
    across = floor(down * abs(m11) / abs(m22) + 0.5)
    return (across if m11 >= 0 else -across) / 65536, 0.0, 0.0, (down if m22 >= 0 else -down) / 65536


def _entry(numerator: int, denominator: int) -> int:
    """The entry of a matrix in 16.16: a quotient to the nearest whole number."""
    return (2 * numerator // denominator + 1) // 2


def _nearest(value) -> int:
    """The nearest whole number, away from 0 for one between two."""
    part, whole = value.numerator, value.denominator
    size = (2 * abs(part) + whole) // (2 * whole)
    return size if part >= 0 else -size


def _aligned(linear: Linear) -> bool:
    """Whether the device axes stay axes, also when they are exchanged."""
    if not all(abs(value) < LARGEST for value in linear):
        return False
    m11, m12, m21, m22 = map(fix, linear)
    return not (m12 or m21) or not (m11 or m22)


def _level(em: Em) -> bool:
    """Whether an em only scales the letters, without a turn or a reflection."""
    xx, xy, yx, yy = em
    return xx > 0 and yy > 0 and not xy and not yx


def _off_axes(em: Em) -> bool:
    """Whether an em's axes are not the device's."""
    xx, xy, yx, yy = em
    return bool((xx or yy) and (xy or yx))


def raster_em(size: float, linear: Linear, *, whole: bool) -> tuple[Em, int]:
    """The em that DirectWrite rasterises for a size and a transform, and its whole pixels if its axes are equal.

    ``whole`` rounds equal axes to these pixels. DirectWrite computes in
    single precision too, but rounds to the nearest value.
    """
    xx, xy, yx, yy = (float32(value * size) for value in linear)
    pixels = 0
    if abs(xy) < SMALLEST and abs(yx) < SMALLEST:
        across, down = abs(xx), abs(yy)
    elif abs(xx) < SMALLEST and abs(yy) < SMALLEST:
        across, down = abs(xy), abs(yx)
    else:
        across, down = 0.0, 1.0
    if abs(across - down) < SMALLEST:
        pixels = floor(across + 0.5)
        if whole and across >= SMALLEST:
            factor = float32(pixels / across)
            xx, xy, yx, yy = (float32(value * factor) for value in (xx, xy, yx, yy))
    return tuple(floor(value * 65536 + 0.5) for value in (xx, -xy, -yx, yy)), pixels


def _widened(mask: Glyph, down: int, parts: int) -> Glyph:
    """Samples with ``parts`` more at the right edges in each ``down`` rows, which are a pixel's.

    The upper rows of a pixel get one more than the others where the number does not divide.
    """
    samples = Image.frombytes("L", mask.size, mask.pixels)
    each, more = divmod(parts, down)
    upper = repeated(samples, each + 1)
    lower = Image.new("L", upper.size)
    lower.paste(repeated(samples, each))
    rows = Image.new("L", (1, upper.height))
    rows.putdata([255 * ((mask.bearing[1] + row) % down < more) for row in range(upper.height)])
    widened = Image.composite(upper, lower, rows.resize(upper.size))
    return replace(mask, size=widened.size, pixels=widened.tobytes())


def _repeated_samples(pixels: float, samples: int) -> int:
    """How many samples of so many a pixel smaller PostScript letters get wider in bold, by their pixels per em."""
    return ceil(Fraction(min(max(pixels, 8) + 4, 24)) / 24 * samples - Fraction(1, 2))


def _reduced(samples: Image.Image, left: int, top: int, smoothing: Smoothing, index: int) -> Glyph:
    """How much of each pixel is covered, from 0 to 255, from samples that begin at ``left`` and ``top``.

    ClearType has a coverage for each channel: that of an area as wide as a
    pixel, centred on the channel's third of the pixel.
    """
    across, down = smoothing.across, smoothing.down
    shifts = (-2, 0, 2) if smoothing is Smoothing.CLEAR_TYPE else (0,)
    margin = max(shifts)
    x, y = (left - margin) // across, top // down
    width = -((x * across - left - samples.width - margin) // across)
    height = -((y * down - top - samples.height) // down)
    bands = []
    for shift in shifts:
        band = Image.new("L", (width * across, height * down))
        band.paste(samples, (left - x * across - shift, top - y * down))
        bands.append(band.reduce((across, down)))
    image = Image.merge("RGB", bands) if len(bands) == 3 else bands[0]
    return Glyph((width, height), (x, y), image.tobytes(), 0, index, len(bands))


def _extent(contours) -> tuple[tuple[int, int], tuple[int, int]]:
    """The least and the most of the points of contours, across and down."""
    across, down = zip(*(point for contour in contours for point, _ in contour), strict=True)
    return (min(across), max(across)), (min(down), max(down))


# Parts of a 64th of a sample in which bold outlines are moved.
FINER = 256

# How much bolder PostScript letters get at an angle, and upwards if they are slanted, in thousandths of the em. Found by
# measuring.
TURNED_PER_MILLE = 21
SLANTED_PER_MILLE = 22

# How much bolder those of ClearType get along the axis of an em, of which it has six samples a pixel across and one
# down, and by how much of a sample a pixel along the other axis. Found by measuring, too.
AXIS_STRENGTH = Fraction(6, 50)
CROSS_STRENGTH = Fraction(1, 150)


def _contours(outline) -> list[list[tuple[int, int, int]]]:
    """The points of a FreeType outline, and whether each is on its curves."""
    starts = 0, *(end + 1 for end in outline.contours)
    points = [(x, y, tag & 1) for (x, y), tag in zip(outline.points, outline.tags, strict=True)]
    return [points[start:end] for start, end in pairwise(starts)]


def _redraw(outline, contours) -> None:
    """Move the points of a FreeType outline, in place, to those of ``contours``."""
    raw = outline._FT_Outline.points
    for at, (x, y, *_) in enumerate(chain.from_iterable(contours)):
        raw[at].x, raw[at].y = round(x), round(y)


def _transform(outline, matrix) -> None:
    """Move the points of a FreeType outline through (xx, xy, yx, yy) in 16.16, y up, in place."""
    xx, xy, yx, yy = matrix
    ft.FT_Outline_Transform(byref(outline._FT_Outline), byref(ft.Matrix(xx, yx, xy, yy)))


@dataclass
class GlyphSource(OutlineFont):
    """Glyphs of a face for one em."""

    design_advances: dict = field(default_factory=dict)
    ink_spans: dict = field(default_factory=dict)
    em: Em = (0, 0, 0, 0)
    # Whole pixels per em if both axes have the same, else 0.
    pixels: int = 0
    fitted: bool = True
    smoothing: Smoothing = Smoothing.NONE
    # Whether the face has instructions for the grid.
    hinted: bool = False
    # Whether the face asks for whole pixels per em.
    whole: bool = False
    # Whether the glyphs stand upright in vertical text. A simulated italic slants them along it then.
    upright: bool = False
    # The widths of a PostScript font's upright stems, by glyph.
    standard_stems: StandardStems | None = None
    stem_hints: StemHints | None = None
    # What fits the glyphs of smoothed text, for a TrueType face with instructions.
    instructions: FontPrograms | None = field(default=None, repr=False, compare=False)
    _masks: GlyphCache = field(default_factory=GlyphCache, repr=False)
    _samples: GlyphCache = field(default_factory=GlyphCache, repr=False)

    @classmethod
    def create(cls, face: FontFace, em: Em, pixels: int = 0, **options) -> "GlyphSource":
        units = face.units_per_em
        xx, xy, yx, yy = (value / 65536 / units for value in em)
        return cls(
            face.data,
            face.index,
            (xx, yx, -xy, -yy),
            units,
            face.design_advances,
            face.ink_spans,
            em=em,
            pixels=pixels,
            hinted=options.pop("hinted", face.hinted),
            whole=face.scaled_widths.whole_pixels,
            composites=face.composites,
            postscript=not face.truetype,
            standard_stems=face.standard_stems,
            stem_hints=face.stem_hints,
            instructions=face.instructions,
            **options,
        )

    # The differences from GDI's text

    def _ft_face(self):
        try:
            return super()._ft_face()
        except UnsupportedOperation:
            self.ink_spans.get(0)  # Reading PostScript outlines names their table, if that is what is damaged.
            raise

    def _fits_smoothed(self) -> bool:
        return self.instructions is not None and self.fitted and self.hinted and self.smoothing is not Smoothing.NONE

    def _fitted_glyph(self, index: int, width: int, height: int, grids) -> Fitted | None:
        """A glyph as its instructions fit it, which they do for gray text as in ClearType; None without any that run.

        They hear nothing of a size that is not the same across and up.
        """
        if not self._fits_smoothed():
            return None
        xx, xy, _, yy = self.em
        kind = Kind(rotated=bool(xx and xy), vertical=not (xx or yy), grids=grids)
        # Their size is in whole 64ths of a pixel.
        return self.instructions.fitted(index, (max(1, width >> 10) << 10, max(1, height >> 10) << 10), kind)

    def _offset_grids(self, turn) -> tuple[int, int]:
        # However the letters are turned, their parts go where they do in level text.
        return offset_grids(cleartype=self._cleartype())

    def _leaned(self) -> Em:
        """The em as the glyphs are drawn, with the lean of a simulated italic."""
        xx, xy, yx, yy = self.em
        if not self.oblique:
            return self.em
        if self.upright:
            # The x axis leans along the y axis, as that of the text turned sideways would lean along its x axis.
            return xx - fix_mul(yx, OBLIQUE), xy - fix_mul(yy, OBLIQUE), yx, yy
        return xx, xy, yx + fix_mul(xx, OBLIQUE), yy + fix_mul(xy, OBLIQUE)

    def _scaler(self):
        return em_scaler(self._leaned(), self.units_per_em, fitted=self.fitted, whole=self.whole)

    def _smeared(self) -> bool:
        """Up to 50 pixels per em, bold repeats the bitmap, but not in the gray text of TrueType outlines."""
        if self._grows_by_axes():
            right, up = self._axis_growth()
            # Measured between 7.92 and 7.9993 rows, so Windows seems to round to 64ths.
            return right <= SIXTHS and round(up * 64) < 8 * 64
        if self.postscript:
            return self.embolden and 0 < self._pixels_up() <= 50
        return self.embolden and 0 < self.pixels <= 50 and self.smoothing is not Smoothing.GRAY

    def _widens(self) -> bool:
        """Whether letters are made bolder to their right on the device, by parts of a pixel, however they are turned."""
        return self.postscript and self.smoothing is not Smoothing.NONE

    def _widening(self, index: int) -> int:
        """How many samples in all the rows of a pixel are added to the right edges of a glyph."""
        if not self._widens():
            return 0
        smoothing, pixels = self.smoothing, self._pixels_up()
        samples = smoothing.across * smoothing.down
        if self._smeared():
            return _repeated_samples(self._em_across() if self._grows_by_axes() else pixels, samples)
        if smoothing is Smoothing.GRAY and not self.embolden:
            darkening = stem_darkening(self.standard_stems.darkening(index), self.units_per_em, pixels)
            return floor(darkening * samples + Fraction(1, 2))
        return 0

    def _cleartype(self) -> bool:
        """Whether offsets keep ClearType's fractions of pixels, as they do in gray text too, unlike GDI's."""
        return self.smoothing is not Smoothing.NONE

    def _strength(self) -> int:
        if self._smeared():
            return 0
        return bold_strength(self._pixels_down() if self.fitted else self.units_per_em)

    def _grid_fitted(self) -> bool:
        return self.fitted

    def _touched(self) -> bool:
        """Larger PostScript letters paint every sample that they touch, bold ones before others."""
        if self.postscript and not self.embolden:
            xx, xy, yx, yy = (abs(value) for value in self._leaned())
            across, down = self.smoothing.samples
            samples = max(across * xx + down * xy, across * yx + down * yy)
            # Not yet at the size where GDI's letters start to, which turned text may miss by the last bits of its matrix.
            return samples + 0x200 >> 10 > LARGE << 6
        return self.postscript and not self._smeared()

    @property
    def touched_samples(self) -> int:
        """The samples a pixel, both ways, of letters that paint all that they touch at their own weight; else 0."""
        across, down = self.smoothing.samples
        return across if across == down and self._touched() and not self.embolden else 0

    def _placed_first(self) -> bool:
        """Whether PostScript letters are turned or slanted before they get bolder."""
        return self.postscript and (self.oblique or not _level(self.em))

    def _turned_oddly(self) -> bool:
        """Whether the em's axes are not the device's."""
        return _off_axes(self.em)

    def _grows_by_axes(self) -> bool:
        """Whether each axis of the em says how much bolder letters get: PostScript ones in ClearType."""
        return self.embolden and self._cleartype_postscript()

    def _cleartype_postscript(self) -> bool:
        return self.postscript and self.smoothing is Smoothing.CLEAR_TYPE

    def _em_across(self) -> float:
        """The pixels of the em along the baseline, where one down counts for as much as a sample across."""
        xx, xy, _, _ = self._leaned()
        return hypot(xx, xy / SIXTHS) / 65536

    def _bolder(self, contours):
        """Upright PostScript outlines fitted to the grid get bolder by whole samples, by half on each side."""
        if not (self._touched() and self.fitted):
            return super()._bolder(contours)
        across, down = (FINER * samples for samples in self.smoothing.samples)
        contours = [[(round(x * across), round(y * down), on) for x, y, on in contour] for contour in contours]
        right, up = (bold_strength(self._pixels_down() * samples) for samples in self.smoothing.samples)
        turned = postscript_turned(contours)
        bold = embolden(contours, FINER * (right + 1), FINER * max(0, up), grid_fitted=False, turned=turned)
        return [[(Fraction(x, across), Fraction(y, down), on) for x, y, on in contour] for contour in bold]

    def _bolder_on_device(self, index: int, contours, across: int, down: int):
        """PostScript outlines get bolder to the right of the device and up, wherever the top of the letters is.

        ``contours`` have so many samples a pixel ``across`` and ``down``. Which way they run is that of the letter as it is designed.
        """
        xx, xy, yx, yy = self.em
        pixels = self._pixels_up()
        if self._turned_oddly() or not self.fitted:
            right, up = (Fraction(TURNED_PER_MILLE * pixels * samples, 1000) for samples in (across, down))
        else:
            right, up = bold_strength(pixels * across) + 1, max(0, bold_strength(pixels * down))
            if self.oblique and xx > 0 and yy > 0:
                up = SLANTED_PER_MILLE * pixels * down // 1000
        with self._lock:
            design = raw_contours(PlainOutline.load(self._ft_face(), index), self.pieces)
        against = postscript_turned([[(*point, on) for point, on in contour] for contour in design])[:1]
        if xx * yy < xy * yx:
            against = [not way for way in against]
        finer = [[(round(x * FINER), round(-y * FINER), on) for (x, y), on in contour] for contour in contours]
        strengths = round(FINER * right), round(FINER * up)
        bold = embolden(finer, *strengths, grid_fitted=False, turned=against * len(finer))
        return [[((Fraction(x, FINER), Fraction(-y, FINER)), on) for x, y, on in contour] for contour in bold]

    def _thickened(self, index: int, across: int, down: int):
        """The ``_sample_contours`` of letters that grow by their axes, whose curves get bolder by their control points."""
        contours = [
            [(round(x * FINER), round(-y * FINER), on) for (x, y), on in contour]
            for contour in self._sample_contours(index, across, down, bold=False, cubic=True)
        ]
        strengths = (round(64 * FINER * strength) for strength in self._axis_strengths())
        clockwise = turned_clockwise(contours)
        return [
            self._lines([((Fraction(x, FINER), Fraction(-y, FINER)), on) for x, y, on in contour])
            for contour in thicken(contours, *strengths, clockwise=clockwise)
        ]

    def _axis_growth(self) -> tuple[Fraction, Fraction]:
        """How many samples wider and higher the em asks for, at least a fiftieth of its height."""
        xx, xy, yx, yy = (Fraction(abs(value), 65536) for value in self._leaned())
        higher = max(AXIS_STRENGTH * yx + CROSS_STRENGTH * yy, yy / 50)
        return AXIS_STRENGTH * xx + CROSS_STRENGTH * xy, higher

    def _axis_strengths(self) -> tuple[Fraction, Fraction]:
        """How many samples these letters get wider and higher: whole ones along the axes of the device."""
        if not (self.em[0] or self.em[3]):
            return _repeated_samples(self._em_across(), SIXTHS), 0
        right, up = self._axis_growth()
        if self._turned_oddly():
            return right, up
        return bold_strength(round(self._em_across()) * SIXTHS) + 1, floor(up)

    def _pixels_down(self) -> int:
        return max(abs(self.em[2]), abs(self.em[3])) + 0x8000 >> 16

    def _pixels_up(self) -> int:
        """The height of the em along itself."""
        return hypotenuse(*self.em[2:]) + 0x8000 >> 16

    @property
    def pieces(self) -> int:
        """Enough lines for a PostScript arc to stay within a fraction of a sample of it."""
        return max(super().pieces, isqrt(self._pixels_down() * max(self.smoothing.samples)))

    # Glyphs

    def extents(self, index: int) -> list[tuple[int, int, int, int]]:
        """What DirectWrite takes for the bounds of a glyph: left, right, bottom and top, in sixths of pixels across.

        Upright and vertical text has one box for all of an outline, other text one for each row of
        its samples, from the top. GDI+ counts these only to the begin of the last one.
        """
        # A simulated italic counts as turned too, but not that of ordinary letters.
        em = self._leaned() if self.upright else self.em
        smeared = self._smeared() and _level(em)
        contours = self._sample_contours(index, SIXTHS, 1, bold=self.embolden and not smeared)
        if not contours:
            return []
        (left, right), (top, bottom) = _extent(contours)
        left, right = (left + 31) // 64, (right + 32) // 64
        bottom, top = (31 - bottom) // 64, (32 - top) // 64
        if _off_axes(em):
            charge_painting((right - left + 1) * (top - bottom + 1))
            rows = defaultdict(list)
            for column, row in self._covered(index, contours):
                rows[row].append(column)
            return [(min(columns), max(columns), -row - 1, -row) for row, columns in sorted(rows.items())]
        return [(left, max(right, left + 1) + SIXTHS * smeared, bottom, max(top, bottom + 1))]

    def mask(self, index: int, across: int, down: int, max_pixels: int) -> Glyph:
        """A glyph at a position within its pixel, counted in the steps of the smoothing."""
        key = index, across, down
        with self._lock:
            mask = self._masks.lookup(key)
            if mask is None:
                mask = self._draw(index, across, down, max_pixels)
                charge_painting(mask.size[0] * mask.size[1])
                charge_bitmap_work(MASK_WORK)
                self._masks.store(key, mask)
        return mask

    def _device_contours(self, index, *, arcs=False, bold=None):
        try:
            return super()._device_contours(index, arcs=arcs, bold=bold)
        except UnrealizedFont:
            return index, [], True  # GDI+ leaves out a glyph whose outline it cannot read.

    def _load(self, index: int, *, bold: bool = False):
        """The advance and the outline of a glyph as its instructions fitted them, in 26.6 pixels, or None without them.

        GDI+ leaves out a glyph whose outline it cannot read, and keeps its advance.
        """
        scale = self._scaler()
        if scale is None:
            return None
        width, height = self._em_size()
        try:
            advance, outline, plain = self._hinted_outline(index, width, height, scale.turn)
        except ft.FT_Exception:
            return None
        if plain is not None:
            if bold:
                # Its curves are lines before it gets bolder.
                pixels = Fraction(max(1, width >> 10), self.units_per_em)
                across, down = self.smoothing.samples
                lines = [
                    [
                        (x / across, -y / down, on)
                        for (x, y), on in self._lines(((x * pixels * across, -y * down), on) for (x, y), on in contour)
                    ]
                    for contour in raw_contours(plain, 0)
                ]
                moved = self._bolder(lines)
                points = [(x / pixels, y) for x, y, _ in chain.from_iterable(moved)]
                plain = PlainOutline(points, [1] * len(points), [end - 1 for end in accumulate(map(len, moved))])
            return advance, plain._replace(points=self._placed(plain.points, width, height, scale.turn))
        if bold:
            _redraw(outline, self._bolder(_contours(outline)))
        _transform(outline, scale.turn)
        return advance, outline

    def _hinted_outline(self, index: int, width: int, height: int, turn: Em):
        """A glyph's advance and outline from FreeType, and its PostScript outline as hints have moved it."""
        face = self._ft_face()
        flags = self.smoothing.target | ft.FT_LOAD_NO_AUTOHINT | ft.FT_LOAD_NO_BITMAP
        grids = self._offset_grids(turn)
        plain = PlainOutline.load(face, index) if self.postscript else None
        face.set_char_size(max(1, width >> 10), max(1, height >> 10), 72, 72)
        fitted = self._fitted_glyph(index, width, height, grids)
        if fitted is not None and load_fitted(face, index, flags, fitted):
            return fitted.advance, face.glyph.outline, None
        if self._fits_smoothed():
            flags |= ft.FT_LOAD_NO_HINTING
        load_placed(face, index, flags, self.composites, grids)
        advance, outline = face.glyph.advance.x, face.glyph.outline
        if plain is None or len(plain.points) != len(outline.points):
            return advance, outline, None
        if self._stems_move():
            moved, up = self._with_stems(index, plain, width, height), 64 * self._sample_scales(width, height)[1]
            # Letters that they leave alone need the rounding that FreeType gives them, or an edge on the centres of
            # pixels paints them.
            if moved.points != plain.points:
                return advance, outline, moved._replace(points=[(x, y * up) for x, y in moved.points])
        # As in GDI, nothing rounds these. Hints have moved them up and down alone.
        fitted = [(x, y) for (x, _), (_, y) in zip(plain.points, outline.points, strict=True)]
        return advance, outline, plain._replace(points=fitted)

    def _em_size(self) -> tuple[int, int]:
        """The pixels of the em along its axes, in 16.16."""
        xx, xy, yx, yy = self._leaned()
        size = max(abs(xx), abs(xy)), max(abs(yx), abs(yy))
        return tuple(value + 0x8000 & ~0xFFFF for value in size) if self.whole else size

    def _lines(self, contour):
        """A contour in 64ths of samples, y down, with lines for its cubic arcs."""
        xx, xy, yx, yy = self._leaned()
        return bent_lines(contour, self._lines_per_em(), (xx, yx, -xy, -yy))

    def _sample_matrix(self):
        """That from font units to samples, as in ``OutlineFont``."""
        (xx, xy, yx, yy), (across, down) = self._leaned(), self.smoothing.samples
        unit = self.units_per_em << 16
        return tuple(
            Fraction(*part) for part in ((xx * across, unit), (yx * across, unit), (xy * down, unit), (yy * down, unit))
        )

    def _lines_per_em(self) -> Fraction:
        return lines_per_em(self._sample_matrix(), self.units_per_em, plus=True)

    def _exact(self, index: int) -> PlainOutline | None:
        """The outline of a PostScript glyph, in 26.6 pixels that are not rounded, with its stems moved."""
        scale = self._scaler()
        if scale is None:
            return None
        width, height = self._em_size() if self.fitted else (0x10000, 0x10000)
        turn = scale.turn if self.fitted else self._leaned()
        try:
            with self._lock:
                index, _ = self._loaded_outline(index)
                plain = PlainOutline.load(self._ft_face(), index)
        except UnrealizedFont:
            return None
        if self._stems_move():
            plain = self._with_stems(index, plain, width, height)
        return plain._replace(points=self._placed(plain.points, width, height, turn, hinted=False))

    def _with_stems(self, index: int, plain: PlainOutline, width: int, height: int) -> PlainOutline:
        """A PostScript outline in font units, its stems moved, but not those that lean."""
        across, down = self._sample_scales(width, height)
        samples = self.smoothing.across
        return self.stem_hints.fitted(
            index,
            plain,
            across,
            down,
            lines=self._lines_per_em(),
            smoothed=self.smoothing is Smoothing.GRAY,
            upright=not self.oblique,
            leaning=self.oblique,
            emf_plus=True,
            large_bold=self.embolden and floor(across * self.units_per_em + Fraction(1, 2)) > LARGE_BOLD * samples,
        )

    def _sample_scales(self, width: int, height: int) -> tuple[Fraction, Fraction]:
        """The samples across and the pixels up that a font unit takes, in an em of so many pixels in 16.16."""
        units, (across, down) = self.units_per_em, self.smoothing.samples
        return Fraction(_entry(width * across, units), 0x10000), Fraction(_entry(height * down, units), down << 16)

    def _stems_move(self) -> bool:
        """Whether the font's hints move the stems of level PostScript letters."""
        if not (self.postscript and self.hinted and self.fitted) or self.em[1] or self.em[2]:
            return False
        # They move nothing in gray and unsmoothed letters that paint all that they touch.
        return self._cleartype_postscript() or self.embolden or not self._touched()

    def _placed(self, points, width: int, height: int, turn: Em, *, hinted=True) -> list[tuple[Fraction, Fraction]]:
        """Points of PostScript outlines, across in font units and up in 26.6 pixels, through a turn or a slant.

        Those that are not ``hinted`` have font units both ways, and each of their parts is rounded to 16.16 samples.

        The entries of the matrix from font units to samples are rounded to 16.16. ``width`` and ``height`` are the
        em's in pixels, in 16.16 too.
        """
        xx, xy, yx, yy = turn
        units = self.units_per_em << 16

        def entry(part: int, em: int, samples: int) -> int:
            return _entry(part * em * samples, units)

        ways = list(zip(((xx, yx), (xy, yy)), self.smoothing.samples, strict=True))
        if not hinted:
            entries = [(entry(along, width, n), entry(up, height, n), n << 10) for (along, up), n in ways]
            return [tuple(Fraction(_nearest(a * x) + _nearest(b * y), n) for a, b, n in entries) for x, y in points]
        axes = [
            (
                Fraction(entry(along, width, samples), samples << 10),
                Fraction(entry(up, height, samples), max(1, entry(0x10000, height, samples))),
            )
            for (along, up), samples in ways
        ]
        return [tuple(across * x + up * y for across, up in axes) for x, y in points]

    def _sample_contours(self, index: int, across: int, down: int, *, bold: bool, cubic: bool = False):
        """A glyph's contours of (point, on-curve) pairs, y down, in 64ths of samples, so many a pixel.

        ``cubic`` arcs keep their control points.
        """
        if bold and self._grows_by_axes() and not self._smeared():
            return self._thickened(index, across, down)
        if bold and not self._smeared() and self._placed_first():
            contours = self._sample_contours(index, across, down, bold=False)
            return self._bolder_on_device(index, contours, across, down) if contours else []
        instructed = self.hinted and self.fitted
        exact = self.postscript and not self.embolden and (self._touched() or not instructed)
        exact = exact or self._cleartype_postscript() or self._stems_move() and not self.embolden
        if exact or instructed:
            outline = self._exact(index) if exact else (self._load(index, bold=bold) or (0, None))[1]
            if outline is None:
                return []
            halved = self.postscript and not bold and not cubic
            contours = raw_contours(outline, 0 if cubic or halved else self.pieces)
            contours = [[((x * across, -y * down), on) for (x, y), on in contour] for contour in contours]
            return list(map(self._lines, contours)) if halved else contours
        _, contours, _ = self._device_contours(index, bold=bold)
        return [[((x * across, y * down), on) for (x, y), on in contour] for contour in contours]

    def _scan_rules(self, index):
        stems = self.standard_stems
        return ScanRules(
            self._sample_matrix(),
            self.units_per_em,
            stems.stated(index),
            plus=True,
            holes=not stems.overlapping,
            fitted=self.hinted and self.fitted,
        )

    def _covered(self, index: int, contours) -> set[tuple[int, int]]:
        """The samples that a glyph covers, from its ``_sample_contours``.

        They are scanned as the pixels of unsmoothed text are, with the font's dropout control in both directions,
        in a bitmap with room for the points off the outline's curves.
        """
        points = [point for contour in contours for point, _ in contour]
        arcs = [contour for contour in map(turning_arcs, contours) if contour]
        if self._scaler().diagonal and not self.postscript:
            arcs = [[(x + 1, *rest) for x, *rest in contour] for contour in arcs]
        # Two of GDI+'s own pictures have wide arcs whose crossings are not those that halving finds.
        return scan_outline(
            arcs,
            closed=self._closed(),
            points=points,
            halved=False,
            **self._dropout_control(index),
        )

    def _sampled(self, index: int, max_pixels: int) -> Glyph:
        """A glyph as a mask of samples, which its positions within a pixel share."""
        mask = self._samples.lookup(index)
        if mask is None:
            bold = self.embolden and not self._smeared()
            contours = self._sample_contours(index, *self.smoothing.samples, bold=bold)
            covered = set()
            if contours:
                (left, right), (top, bottom) = _extent(contours)
                if ((right + 63) // 64 - left // 64) * ((bottom + 63) // 64 - top // 64) > max_pixels:
                    raise ResourceLimitError("Glyph pixel limit exceeded")
                covered = self._covered(index, contours)
            mask = pixel_mask(covered, index, max_pixels)
            if mask.pixels and (widening := self._widening(index)):
                mask = _widened(mask, self.smoothing.down, widening)
            self._samples.store(index, mask)
        return mask

    def _draw(self, index: int, across: int, down: int, max_pixels: int) -> Glyph:
        smoothing = self.smoothing
        mask = self._sampled(index, max_pixels)
        if not mask.pixels:
            return Glyph((0, 0), (0, 0), b"", 0, index, 1)
        (left, top), samples = mask.bearing, Image.frombytes("L", mask.size, mask.pixels)
        left, top = left + across, top + down
        if self._smeared() and not self._widens():
            # It does so for a pixel along the baseline, or to the right if the outline is PostScript.
            xx, xy, _, _ = (1, 0, 0, 0) if self.postscript else self.em
            reach = sign(xx) * smoothing.across, -sign(xy) * smoothing.down
            samples, left, top = repeated(samples, *reach), left + min(0, reach[0]), top + min(0, reach[1])
        if smoothing is not Smoothing.NONE:
            return _reduced(samples, left, top, smoothing, index)
        return Glyph(samples.size, (left, top), samples.tobytes(), 0, index, 1)

    def figures(self, index: int) -> list[tuple[list[tuple[float, float]], bool]]:
        """The outline in pixels, y down: runs of points, and whether a run is a curve from the last point."""
        _, contours, _ = self._device_contours(index, arcs=True)
        result = []
        for contour in contours:
            points = from_on_curve([((float(x), float(y)), on) for (x, y), on in contour], lambda value: value / 2)
            if not points:
                continue
            runs = [([points[0][0]], False)]
            for at, (point, on) in enumerate(points[1:], 1):
                if on:
                    if points[at - 1][1]:
                        runs.append(([point], False))
                    continue
                start, end = points[at - 1][0], points[(at + 1) % len(points)][0]
                handles = [
                    tuple(p + (c - p) * 2 / 3 for p, c in zip(near, point, strict=True)) for near in (start, end)
                ]
                runs.append(([*handles, end], True))
            result.append([([(x / 64, y / 64) for x, y in run], curved) for run, curved in runs])
        return result


def design_outline(source: GlyphSource, index: int, place) -> Outline:
    """A glyph's figures with each point placed by a function, for GDI+ to fill as a path."""
    builder = Builder()
    for figure in source.figures(index):
        for run, curved in figure:
            points = [place(float32(x), float32(y)) for x, y in run]
            (builder.beziers if curved else builder.lines)([*builder.points[-1:], *points] if builder.open else points)
        builder.close()
    return builder.outline(winding=True)


def compatible_advances(
    face: FontFace, size: float, linear: Linear, *, embolden: bool, natural: bool = False, drawn: bool = False
):
    """The function from a glyph to its advance in font units, after rounding to pixels as GDI does.

    ``natural`` gives the widths of ClearType, which do not come from the font's tables, and ``drawn`` those of the
    font that draws the glyphs, which differ from the ones for layout in variable fonts.
    """
    measures = CompatibleMeasures.create(face, size, linear, embolden=embolden, natural=natural, drawn=drawn)
    if measures is None:
        return lambda index: design_advance(face, index, embolden=embolden)
    return lambda index: face.units_per_em * measures.advance(index) + 0x8000 >> 16


@dataclass(frozen=True)
class CompatibleMeasures:
    """Advances and ink along the baseline as parts of the em in 16.16, after rounding to pixels as GDI does."""

    face: FontFace
    source: GlyphSource
    # The same glyphs with the slant of a simulated italic, which changes their ink alone.
    slanted: GlyphSource
    # Whole pixels per em where the font's tables can have advances for them, else 0.
    tabled: int
    # How much of the em, along the baseline, lies between pixels side by side and above each other.
    across: float
    up: float

    @classmethod
    def create(
        cls,
        face: FontFace,
        size: float,
        linear: Linear,
        *,
        embolden: bool,
        natural: bool = False,
        drawn: bool = False,
        oblique: bool = False,
        upright: bool = False,
    ):
        """None for text at an angle and for PostScript outlines, which keep the font's own measures."""
        if not face.truetype:
            return None
        em, whole = raster_em(size, linear, whole=True)
        if all(em):
            return None
        smoothing = Smoothing.CLEAR_TYPE if natural else Smoothing.NONE
        source = slanted = GlyphSource.create(face, em, whole, smoothing=smoothing, embolden=embolden)
        if oblique:
            slanted = GlyphSource.create(
                face, em, whole, smoothing=smoothing, embolden=embolden, oblique=True, upright=upright
            )
        xx, xy, yx, yy = (float32(value / 65536) for value in em)
        determinant = float32(float32(yy * xx) - float32(xy * yx))
        across = up = 0.0
        if source._scaler() is not None and determinant:
            factor = float32(1 / determinant)
            across, up = float32(factor * yy), float32(-yx * factor)
        tabled = not natural and not em[1] and not em[2] and 0 < whole < 256
        if face.variable and (drawn or face.truetype and not embolden):
            # Exact halves are rounded up in a varied glyph's width.
            tabled = False
        return cls(face, source, slanted, whole if tabled else 0, across, up)

    def advance(self, index: int) -> int:
        source = self.source
        (xx, xy, _, _), across, up = source.em, self.across, self.up
        if not across and not up:
            return 0
        width, em = source.design_advances.get(index, 0), abs(xx)
        if self.tabled and (pixels := _scaled_width(self.face, index, self.tabled, em)) is not None:
            pixels += bool(source.embolden and pixels)
            return fix_div(pixels << 16, em)
        if source.hinted and width and (loaded := source._load(index)) is not None:
            pixels = loaded[0] + 32 >> 6
        else:
            pixels = source._scaler().across(width) + 32 >> 6
        pixels += bool(source.embolden and width)
        return floor(float32(pixels * abs(across if em > abs(xy) else up)) * 65536 + 0.5)

    def cell(self, index: int) -> tuple[int, int]:
        """The height of an upright glyph's cell in vertical text, and how far its top is above the baseline.

        The measures are those of a transform for such glyphs, see ``sideways``. Both edges of the cell are at
        whole pixels, and one between two pixels goes up.
        """
        xx, xy, yx, yy = (value / 65536 for value in self.source.em)
        determinant = float32(float32(yy * xx) - float32(xy * yx))
        if not self.across and not self.up:
            return 0, 0
        factor = float32(1 / determinant)
        back = abs(float32(factor * xx) if abs(yy) > abs(yx) else float32(-xy * factor))
        height, top = upright_cell(self.face, index)
        units, em = self.face.units_per_em, max(abs(value) for value in self.source.em[2:])
        above = (2 * top * em + (units << 10)) // (units << 11) + 32 & -64
        below = above + (-((height * em - units // 2) // units) + 0x200 >> 10) + 32 & -64
        tall = above - below >> 6
        tall += bool(self.source.embolden and tall)
        return tuple(floor(float32(pixels * back) * 65536 + 0.5) for pixels in (tall, above >> 6))

    def ink(self, index: int) -> tuple[int, int]:
        """Where a glyph begins and ends. DirectWrite looks at sixths of a pixel across, and whole ones down."""
        across, up = self.across, self.up
        if not across and not up:
            return 0, 0
        ends = [
            float32(float32(up * y) + float32(float32(x * float32(1 / SIXTHS)) * across))
            for left, right, bottom, top in self.slanted.extents(index)
            for x in (left, right)
            for y in (bottom, top)
        ]
        return (floor(min(ends) * 65536 + 0.5), floor(max(ends) * 65536 + 0.5)) if ends else (0, 0)


def _scaled_width(face: FontFace, index: int, pixels: int, em: int) -> int | None:
    """The advance in whole pixels that DirectWrite finds in the font's tables, or None if a glyph has to tell.

    ``em`` is 16.16. The pixels per unit lose what is beyond that, so that exact halves are rounded down.
    """
    widths = face.scaled_widths
    if pixels in widths.device:
        return widths.device[pixels].get(index, 0)
    if widths.instructed and not widths.linear_from.get(index, 256) <= pixels:
        return None
    return em // face.units_per_em * face.design_advances.get(index, 0) + 0x8000 >> 16


def bold_width(face: FontFace) -> int:
    """How much wider and higher simulated bold makes a glyph in font units: a fiftieth of the em."""
    return (face.units_per_em + 25) // 50


def design_advance(face: FontFace, index: int, *, embolden: bool) -> int:
    """The advance in font units. Simulated bold adds a fiftieth of the em to a glyph with an outline."""
    width = face.design_advances.get(index, 0)
    if embolden and width and index in face.ink_spans:
        width += bold_width(face)
    return width


def upright_cell(face: FontFace, index: int, *, embolden: bool = False) -> tuple[int, int]:
    """The height of a glyph's cell in vertical text, and how far its top is above the baseline, in font units."""
    height, top = face.upright_metrics.cell(index, face.design_heights.get(index, (0, 0))[1])
    if embolden and height and index in face.ink_spans:
        wider = bold_width(face)
        height, top = height + wider, top + wider
    return height, top


def sideways(linear: Linear) -> Linear:
    """The transform by which DirectWrite measures upright glyphs: it takes them for turned against the text."""
    m11, m12, m21, m22 = linear
    return -m21, -m22, m11, m12


@dataclass(frozen=True)
class Realization:
    """What GDI+ decides once for all glyphs of a size."""

    # None where the glyphs are filled as paths.
    source: GlyphSource | None
    # The way of drawing that the hint asked for; a path has no other.
    smoothing: Smoothing
    # Whether advances are those of whole pixels.
    compatible: bool
    # Glyphs so large that each is blended by itself.
    separate: bool = False


def grayscale(face: FontFace, pixels: int, *, bold: bool) -> bool:
    """Whether a face wants smoothing at a size, by its ``gasp`` table or DirectWrite's default."""
    return face.smoothed_in_gray(pixels, bold=bold or face.weight >= 600)


def font_box(face: FontFace, linear: Linear, *, oblique: bool) -> tuple[int, int] | None:
    """The width and height in pixels that all glyphs of a font need, or None for a font without any."""
    left, bottom, right, top = face.bounds
    straight = _aligned(linear)
    metrics = face.design_metrics
    above, below = (metrics.ascent, metrics.descent) if straight else (top, -bottom)
    if below <= -above:
        return None
    if oblique:
        slant = OBLIQUE / 0x10000
        # The outlines' own bounds are slanted, though the height is that of the lines.
        left, right = left + slant * bottom, right + slant * top
    if right <= left:
        return None
    m11, m12, m21, m22 = linear
    margin = 0
    if not straight or m12 or m21:
        margin = face.units_per_em >> 6
    xs = [x * m11 + y * m21 for x in (left, right) for y in (-above - margin, below + margin)]
    ys = [x * m12 + y * m22 for x in (left, right) for y in (-above - margin, below + margin)]
    if not all(abs(value) < 2**27 for value in (*xs, *ys)):
        return None
    if margin:
        return floor(max(xs) + 15 / 16) - floor(min(xs)), floor(max(ys) + 15 / 16) - floor(min(ys))
    return floor(max(xs) + 15 / 16) - floor(min(xs)) + 3, floor(max(ys) + 0.5) - floor(min(ys) + 0.5)


def realize(
    face: FontFace,
    size: float,
    matrix: Matrix,
    smoothing: Smoothing,
    hint_fitted: bool,
    *,
    bold: bool,
    italic: bool,
    upright: bool = False,
) -> Realization | None:
    """How glyphs of a size are drawn through ``matrix``, from font units to pixels.

    None for a font that GDI+ cannot realize, whose text is not drawn.
    """
    linear = enlarged((matrix.m11, matrix.m12, matrix.m21, matrix.m22), face.units_per_em)
    if linear is None or (box := font_box(face, linear, oblique=italic)) is None:
        return None
    # ``hint_fitted`` is false for the hints without grid fitting, whose advances are the font's own.
    if smoothing is Smoothing.CLEAR_TYPE:
        large = box[1] > 100 or box[0] > WIDEST
    else:
        large = max(box) > (800 if smoothing is Smoothing.NONE else 200)
    if large:
        return Realization(None, smoothing, False)
    drawn = smoothing
    if smoothing is Smoothing.GRAY and hint_fitted and not grayscale(face, floor(size + 0.5), bold=bold):
        drawn = Smoothing.NONE
    fitted = _aligned(linear) and (hint_fitted or smoothing is not Smoothing.NONE)
    per_unit = divide(float(face.units_per_em), size)
    whole = fitted or face.scaled_widths.whole_pixels
    em, pixels = raster_em(size, tuple(f32(per_unit * value) for value in linear), whole=whole)
    # PostScript outlines that a simulated italic slants upright are drawn without their hints.
    hinted = face.hinted and not (italic and upright and not face.truetype)
    options = {"fitted": fitted, "smoothing": drawn, "oblique": italic, "embolden": bold, "upright": upright}
    source = GlyphSource.create(face, em, pixels, hinted=hinted, **options)
    width, height = (box[0] + bold + 7) & ~7, box[1] + bold
    bits = {Smoothing.NONE: 1, Smoothing.GRAY: 4 if hint_fitted else 8, Smoothing.CLEAR_TYPE: 8}[smoothing]
    return Realization(source, drawn, hint_fitted, separate=2 * (width * bits // 8 * height + 24) > 0x20000)
