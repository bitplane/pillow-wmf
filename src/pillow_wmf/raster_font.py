"""A face at a size: its glyphs as GDI draws and measures them, upright or at an escapement."""

from ctypes import byref
from dataclasses import dataclass, field
from fractions import Fraction
from functools import partial
from math import ceil, floor, inf
from threading import Lock

import freetype as ft

from .binary import ResourceLimitError
from .components import offset_grids, scaled_offsets
from .embolden import postscript_repeats
from .face_metrics import ScaledWidths, character_glyph
from .font_scaler import OBLIQUE, lines_per_em, scaler
from .freetype_face import (
    FREETYPE,
    Face,
    UnrealizedFont,
    design_contours,
    dropout_control,
    halves_up,
    hinting_target,
    load_fitted,
    load_glyph,
    load_placed,
    unpack_bitmap,
)
from .gdi import UnsupportedOperation
from .glyph import Glyph, GlyphCache, PendingMask, RealizedFont, cleartype_end, cleartype_start, pixel_mask
from .instructions import Fitted, FontPrograms, Kind
from .mapping import rounded
from .numeric import float32, half_away
from .outline_scan import (
    bold_strength,
    device_contours,
    sampled_bold,
    scaled_contours,
    scan_outline,
    sign,
    smoothed_mask,
    spread,
)
from .postscript_outline import (
    PlainOutline,
    covering_samples,
    paints_touched,
    postscript_contours,
    whole_advance,
)
from .postscript_scan import ScanRules
from .smoothing import GRAY_SAMPLES
from .strikes import Bitmap, emboldened, scaled, turned, within_cell
from .transformed_font import most_pixels


class Strike:
    """A face's strike of one bit a pixel, lent or not, whose bitmaps Windows draws in place of the outlines; see
    ``strikes``. ``unit`` turns the glyphs onto the device (see ``turned``), and ``cell`` is the font's ascent
    and descent in whole pixels, which bounds their rows."""

    def __init__(self, data, index, number, *, scale=(1, 1), unit=(1, 0, 0, -1), cell=(0, 0), reach=(1, 0)):
        with FREETYPE:
            self.face = Face.from_bytes(data, index=index)
        try:
            self.face.select_size(number)
        except ft.FT_Exception as error:
            raise UnsupportedOperation(f"FreeType cannot read the font's bitmaps: {error}") from error
        self.scale, self.unit, self.cell, self.reach = scale, unit, cell, reach
        self._lock = Lock()

    def bitmap(self, index, *, bold=False) -> Bitmap | None:
        """The glyph's bitmap, scaled where the strike is lent, and emboldened where ``bold``; None where the
        strike has none."""
        with self._lock:
            try:
                self.face.load_glyph(index, ft.FT_LOAD_DEFAULT)
            except ft.FT_Exception:
                return None
            slot = self.face.glyph
            if slot.format != ft.FT_GLYPH_FORMAT_BITMAP or slot.bitmap.pixel_mode != ft.FT_PIXEL_MODE_MONO:
                return None
            bitmap = slot.bitmap
            pixels = unpack_bitmap(bitmap)
            drawn = Bitmap(bitmap.width, bitmap.rows, slot.bitmap_left, slot.bitmap_top, pixels)
        if self.scale != (1, 1):
            return scaled(drawn, *self.scale, bold=bold)
        return emboldened(drawn, *self.reach) if bold else drawn

    def device_bitmap(self, index, *, bold=False):
        """The glyph's size, bearing from its origin and pixels on the device; None where the strike has none."""
        bitmap = self.bitmap(index, bold=bold)
        if bitmap is None:
            return None
        return turned(within_cell(bitmap, *self.cell), self.unit)


# The longest advance of a glyph, in device pixels, that Windows draws: a signed 16-bit number; see RasterFont.
LONGEST_ADVANCE = 32767


@dataclass
class RasterFont(RealizedFont):
    """Glyph generation is independent of GDI alignment and DC state."""

    font: ft.Face
    ascent: int
    descent: int
    hinted: bool = True
    design_advances: dict[int, int] = field(default_factory=dict)
    advance_scale: float = 1
    # How glyphs are smoothed: None, "gray" or "cleartype".
    smoothing: str | None = None
    break_character: int = 32
    cmap: dict[int, int] = field(default_factory=dict)
    symbol: bool = False
    missing_glyph: str = "notdef"
    # Whether instructions decide on every width, smoothed as the glyphs are.
    natural_widths: bool = False
    em_width: float = 0
    escapement: int = 0
    synthetic_bold: bool = False
    synthetic_italic: bool = False
    # The 16.16 share of y that a simulated italic shears x by.
    slant: int = OBLIQUE
    postscript: bool = False
    # The stems of a face with PostScript outlines, by glyph; see ``StandardStems``.
    standard_stems: object = None
    # The hints of such a face; see ``StemHints``.
    stem_hints: object = None
    decorations: tuple[tuple[int, int], ...] = ()
    background_cell: tuple[int, int] = (0, 0)
    # What TA_TOP and TA_BOTTOM move a quarter-turned run by.
    alignment_cell: tuple[int, int] | None = None
    # An opaque run widens to cover ink protruding from its advance cells;
    # a raster font instead extends it by a fixed overhang in pixels.
    background_overhang: int | None = None
    # The horizontal pixels per design unit as the scaler quantizes it, 16.16.
    advance_fixed: Fraction = Fraction(1)
    # What settles the widths of most glyphs without their instructions, for
    # TrueType; and the pixels per em for it, or 0 for unequal scales.
    scaled_widths: "ScaledWidths | None" = None
    square_em: int = 0
    # The scaler's whole pixels per em, which FreeType's size does not hold
    # where the glyphs are drawn from outlines.
    pixels_per_em: int = 0
    # Monochrome glyphs of an unhinted face are drawn by the TrueType scan
    # rules (and simulated styles by the scaler's emboldening): a transformed
    # font supplies the mask.
    scan_masks: object = None
    # The same for a face whose instructions may turn themselves off.
    plain_masks: object = None
    # What FreeType multiplies design units by there, in 1/64 pixel across and down.
    plain_scale: tuple[float, float] = (0.0, 0.0)
    # Too narrow a font has glyphs without ink.
    blank: bool = False
    outlines: object = None
    # Upright glyphs keep only the columns from the origin of the font-wide bitmap that head's box sizes: the first
    # and the one past the last, and how far beyond them a glyph may reach before it is dropped instead.
    ink_window: tuple[int, int, int] | None = None
    # The same for the glyphs of PostScript outlines.
    gray_window: tuple[int, int, int] | None = None
    # The same for only the glyphs that lie on their side, in an upright font of a vertical face.
    turned_masks: object = None
    # The transformed font whose outlines text adds to a path.
    path_outlines: object = None
    # Glyphs with more points or contours than maxp allows; see ``FontFace``.
    overflowing: frozenset = frozenset()
    # Where the components of composite glyphs go, for a TrueType face that has any.
    composites: object = None
    # What fits the glyphs of ClearType text, for a TrueType face with instructions.
    instructions: FontPrograms | None = None
    # The strike whose bitmaps the glyphs are drawn from, where it has them; see ``Strike``.
    strike: Strike | None = None
    # Rows of samples a pixel of ClearType ink; see ``FontFace.cleartype_rows``.
    cleartype_rows: int = 1
    _glyphs: dict[int, Glyph] = field(default_factory=GlyphCache)
    # One FreeType face has one glyph slot: glyph realization is serialized.
    # Copies made with dataclasses.replace share the face, cache and lock.
    _lock: Lock = field(default_factory=Lock, repr=False, compare=False)

    def __post_init__(self):
        if not isinstance(self._glyphs, GlyphCache):
            self._glyphs = GlyphCache(self._glyphs)

    def shape(self, characters, max_pixels, *, raw=False):
        return tuple(self.glyph(character, max_pixels) for character in characters)

    def glyph(self, character, max_pixels):
        return self.glyph_index(character_glyph(self, character, self.missing_glyph), max_pixels)

    def is_break(self, index):
        """Whether a glyph index is the break character's."""
        return bool(index) and index == self.cmap.get(self.break_character)

    def glyph_index(self, index, max_pixels):
        """Realize a physical glyph without character mapping or font linking."""
        try:
            with self._lock:
                return self._glyph_index(index, max_pixels)
        except ft.FT_Exception as error:
            # Windows draws no text with a glyph whose outline it cannot read.
            raise UnrealizedFont(f"Glyph {index} has no outline: {error}") from error

    def _glyph_index(self, index, max_pixels):
        # The copy of a font that ClearType uses may have more glyphs than the font.
        if not 0 <= index < (self.composites.count if self.composites else self.font.num_glyphs):
            index = 0
        if index in self.overflowing:
            raise UnrealizedFont(f"Glyph {index} has more points or contours than maxp allows")
        glyph = self._glyphs.lookup(index)
        if glyph is None:
            glyph = self._drawn(index, max_pixels)
            self._glyphs.store(index, glyph)
        if not glyph.fits(max_pixels):
            raise ResourceLimitError("Glyph pixel limit exceeded")
        if abs(glyph.advance) > LONGEST_ADVANCE:
            # Past it the run's background is one pixel wide, and covers none of the ink that it covers
            # otherwise; the ink is drawn.
            return glyph.changed(advance=1, background_ink_span=(0, 0), overflow=0, covered=False)
        return glyph

    def _drawn(self, index, max_pixels):
        source = self.outlines
        if source is None and self.turned_masks is not None and index in self.turned_masks.turned:
            source = self.turned_masks
        if source is not None:
            return self._outline(index, max_pixels, source).changed(path_source=self.path_outlines)
        advance, masks = self._advance(index)
        glyph = self._strike_glyph(index, advance, max_pixels)
        return self._hinted_glyph(index, advance, masks, max_pixels) if glyph is None else glyph

    @property
    def _target(self):
        """FreeType's way of hinting for the smoothing."""
        return hinting_target(self.smoothing)

    def _scaled_advance(self, index) -> int:
        scale, units = self.advance_fixed, self.design_advances.get(index, 0)
        if self.postscript:
            # Other than the outlines, the advances are those of an em that is a whole number of pixels wide.
            em = self.font.units_per_EM
            return whole_advance(units, rounded(scale * em), em)
        return rounded(units * scale)

    def _advance(self, index):
        """A glyph's advance in pixels without simulated styles, and the transformed font that draws it unsmoothed,
        or None where FreeType does."""
        if not self.hinted or self.postscript:
            return self._scaled_advance(index), self.scan_masks
        # Text keeps its width however it is smoothed. If instructions
        # decide on that, they do so without smoothing. Only with
        # CLEARTYPE_NATURAL_QUALITY they always decide, and by its own rules.
        advance = None if self.natural_widths else self._settled_advance(index)
        if advance is not None and self.plain_masks is None:
            return advance, self.scan_masks
        if self.natural_widths:
            width, masks = self._load_placed(index, self._target), self.scan_masks
        else:
            load_glyph(self.font, index, ft.FT_LOAD_TARGET_MONO | ft.FT_LOAD_NO_AUTOHINT | ft.FT_LOAD_NO_BITMAP)
            width, masks = self.font.glyph.advance.x, self.scan_masks
        instructed = (width + 32) // 64
        if self.plain_masks is not None and not self._instructed(index, instructed):
            instructed, masks = self._scaled_advance(index), self.plain_masks
        return instructed if advance is None else advance, masks

    def _driver_scaler(self, *, whole=False):
        """The driver's scaler with simulated styles, None where nothing is left; ``whole`` is as for ``em_scaler``."""
        units = self.font.units_per_EM
        across, down = Fraction(self.advance_fixed), Fraction(self.pixels_per_em, units)
        if self.smoothing == "cleartype" and self.square_em:
            # Letters keep their proportions where the em was rounded. No picture tells for gray smoothing.
            across = down
        return scaler(
            (across, 0, 0, -down),
            units,
            slant=self.slant * self.synthetic_italic,
            embolden=bool(self.synthetic_bold),
            whole=whole,
        )

    @property
    def _stretched_slant(self) -> int:
        """The 16.16 slope of simulated italic in a stretched outline, cut off: glyphs lean before they are stretched."""
        if self.postscript or self.square_em or not self.pixels_per_em:
            return self.slant
        return floor(self.slant * Fraction(self.advance_fixed) * self.font.units_per_EM / self.pixels_per_em)

    def _load_reduced(self, index, scale, design) -> None:
        """Load a glyph as instructions fit it at the em that the driver's ``scale`` makes a little smaller for bold."""
        if self.smoothing == "cleartype":
            self._load_placed(index, self._target)
            return
        size, units = self.font.size, self.font.units_per_EM
        usual = size.x_scale, size.y_scale
        self.font.scale(*(half_away(Fraction(em * 64, units)) for em in scale.per_em))
        try:
            self._load_placed(index, self._target)
            halves_up(self.font.glyph.outline, design, self.font.size)
        finally:
            self.font.scale(*usual)

    def _driver_samples(self, index):
        """The contours that the driver smooths an unhinted glyph from, and how far simulated bold smears its samples.

        Smoothing samples the driver's own 26.6 points, not FreeType's, which can lie a unit away; simulated
        italic is the driver's shear. Simulated bold smears the samples, not the outline (see
        ``smoothing``), and scales the outline as for any bold: above 50 pixels per em, a little smaller.
        """
        scale = self._driver_scaler()
        if scale is None:
            return None
        load_glyph(self.font, index, ft.FT_LOAD_NO_SCALE | ft.FT_LOAD_NO_BITMAP)
        offsets = None
        if self.composites is not None:
            grids = offset_grids(scale.turn, cleartype=self.smoothing == "cleartype")
            offsets = self.composites.contour_offsets(index, scaled_offsets(scale.scale, grids=grids))
        rows = self.cleartype_rows if self.smoothing == "cleartype" else None
        raw, _ = design_contours(self.font, index, self.composites, offsets)
        contours = scaled_contours(raw, scale, offsets, rows=rows, gray=rows is None)
        return contours, sampled_bold(bold_strength(self.pixels_per_em)) if self.synthetic_bold else (0, 0)

    def _hinted_glyph(self, index, advance, masks, max_pixels):
        """A glyph from its outline, honouring its instructions without inventing hints for a glyph that has none.

        ``advance`` and ``masks`` are ``_advance``'s.
        """
        bold, italic, cleartype = self.synthetic_bold, self.synthetic_italic, self.smoothing == "cleartype"
        ppem = self.pixels_per_em or self.font.size.y_ppem
        sampled_end = samples = None
        if cleartype and not bold:
            # Instructions that turn themselves off leave the plain outline, but not the ink of a stretched glyph.
            off = masks is not None and masks is self.plain_masks and self.square_em
            sampled_end = self._sampled_end(index, self.hinted and not off)
        if self.smoothing and not (bold and italic) and self.pixels_per_em and not self.hinted:
            samples = self._driver_samples(index)
        plain = PlainOutline.load(self.font, index) if self.postscript else None
        design = self._design_points(index) if self.smoothing == "gray" and self.hinted else ()
        slot, slant, scale = self.font.glyph, self._stretched_slant, None
        if bold and self.hinted and not self.postscript and self.pixels_per_em:
            scale = self._driver_scaler(whole=self.scaled_widths is not None and self.scaled_widths.whole_pixels)
        if scale is not None:
            # The driver's shear, which follows what each axis lost.
            slant = scale.turn[2]
        if scale is not None and ppem > 50:
            self._load_reduced(index, scale, design)
        else:
            self._load_placed(index, self._target)
            halves_up(slot.outline, design, self.font.size)
        if plain is not None:
            samples = self._postscript_samples(plain, index), (0, 0)
        # The pixels that the glyph touches before bold is simulated.
        slope = slant / 0x10000 * italic
        xs = [x + slope * y for x, y in slot.outline.points] or [0]
        plain_start, plain_end = floor(min(xs) / 64), ceil(max(xs) / 64)
        if bold and cleartype:
            # With ClearType, those that its samples cover.
            plain_end = cleartype_end(Fraction(max(xs)) / 64)
        # Of PostScript outlines, simulated bold repeats the finished bitmap.
        repeats = postscript_repeats(ppem) if bold and self.postscript else 0
        if bold and samples is None and not repeats:
            # Instructions have fitted the outline whose samples or pixels simulated bold smears.
            rows = self.cleartype_rows if cleartype else None
            samples = (
                device_contours(slot.outline, slant * italic, rows=rows, gray=self.smoothing == "gray"),
                sampled_bold(bold_strength(ppem)),
            )
        if bold and not repeats:
            ft.FT_Outline_EmboldenXY(byref(slot.outline._FT_Outline), 64, 0)
            advance += bool(self.widened and advance)  # An advance that rounds to nothing stays so.
        if italic:
            # Measured native outline shear, distinct from FreeType's
            # default oblique angle. Real-font masks remain approximate.
            shear = ft.Matrix(65536, slant, 0, 65536)
            ft.FT_Outline_Transform(byref(slot.outline._FT_Outline), byref(shear))
        ink_bounds = slot.get_glyph().get_cbox(ft.FT_GLYPH_BBOX_SUBPIXELS)
        bounds = slot.get_glyph().get_cbox(ft.FT_GLYPH_BBOX_PIXELS)
        padding = 2 if cleartype else 0  # LCD filtering can extend the mask horizontally.
        if (max(1, bounds.xMax - bounds.xMin) + padding) * max(1, bounds.yMax - bounds.yMin) > max_pixels:
            raise ResourceLimitError("Glyph pixel limit exceeded")
        channels = 3 if cleartype else 1
        cell = channels, self.ascent, self.descent, inf if self.postscript else max(10, ppem)
        window = pending = None
        if cleartype and not self.postscript and not self.blank:
            # Nothing that follows needs the mask itself.
            draw, (across, down) = (
                self._smoothed(index, samples, ppem, max_pixels, repeats),
                samples[1] if samples else (0, 0),
            )
            width, height = bounds.xMax - bounds.xMin, bounds.yMax - bounds.yMin
            most = (width + 4 + 2 * abs(across)) * (height + 4 + 2 * abs(down))
            pending = PendingMask(lambda: _within_cell(*draw(), *cell), most, 64 * len(xs))
        else:
            size, bearing, pixels = self._mask(index, samples, masks, ppem, max_pixels, repeats)
            size, bearing, pixels = _within_cell(size, bearing, pixels, *cell)
            window = self.ink_window if channels == 1 and pixels else None
            if window is not None:
                size, bearing, pixels = _windowed(size, bearing, pixels, *window)
        ink_span = rounded(Fraction(ink_bounds.xMin, 64)), rounded(Fraction(ink_bounds.xMax, 64)) + repeats
        if not self.smoothing:
            # GDI's monochrome bitmap starts at the first pixel centre
            # that the ink strictly covers, FreeType's may start earlier.
            first_column = (ink_bounds.xMin + 32) // 64
        else:
            # With ClearType it starts at the first pixel that samples of the plain ink cover.
            first_column = cleartype_start(Fraction(min(xs)) / 64) if cleartype else bearing[0]
        if bold:
            # Simulated bold has room for a pixel more than the pixels that the plain glyph covers.
            last_column = max(plain_start, 0) + plain_end - plain_start + 1
        else:
            last_column = bearing[0] + size[0] - 1 if sampled_end is None else sampled_end
        # The points between the ends of PostScript curves don't count.
        reach = 0 if bold or self.postscript else rounded(Fraction(max(xs)) / 64)
        if window is not None:
            # What the bitmap leaves out is no ink to the background either.
            start, end, _ = window
            ink_span = _within(ink_span, start, end)
            first_column, last_column = min(max(first_column, start), end - 1), max(min(last_column, end - 1), start)
        made = Glyph.pending if pending else partial(Glyph, size, bearing)
        return made(
            pending or pixels,
            advance=advance,
            index=index,
            channels=channels,
            source=None if self.smoothing else masks,
            ink_span=ink_span,
            background_ink_span=ink_span,
            first_column=first_column,
            last_column=last_column,
            reach=reach if window is None else min(reach, window[1]),
            path_source=self.path_outlines,
            smoothing=self.smoothing,
        )

    def _design_points(self, index):
        """The points in font units of a glyph with a TrueType outline of its own; none of others."""
        if self.postscript or self.composites is not None and self.composites.components(index):
            return ()
        load_glyph(self.font, index, ft.FT_LOAD_NO_SCALE | ft.FT_LOAD_NO_BITMAP)
        return self.font.glyph.outline.points

    def _mask(self, index, samples, masks, ppem, max_pixels, repeats):
        """The size, bearing and pixels of the glyph in the slot; ``samples`` stand in for its outline. ``repeats``
        are of simulated bold."""
        if self.blank:
            return (0, 0), (0, 0), b""
        slot = self.font.glyph
        if not self.smoothing and masks is not None:
            styled = masks.glyph(index, max_pixels)
            return styled.size, styled.bearing, styled.pixels
        if self.smoothing:
            return self._smoothed(index, samples, ppem, max_pixels, repeats)()
        control = self._scan_control(index, ppem, max_pixels)
        contours, (right, down) = samples or (device_contours(slot.outline), (0, 0))
        covered = scan_outline(
            contours, closed=True, oriented=not self.postscript, room=(sign(right), sign(down)), **control
        )
        if self.postscript:
            start, end, _ = self.gray_window
            covered = {(column, row) for column, row in spread(covered, (1, 0), repeats) if start <= column < end}
        # Bold widens the finished bitmap.
        covered = spread(spread(covered, (1, 0), right), (0, sign(down)), abs(down))
        mask = pixel_mask(covered, index, max_pixels)
        return mask.size, mask.bearing, mask.pixels

    def _scan_control(self, index, ppem, max_pixels):
        """How the glyph in the slot is scanned, if it isn't too large for that."""
        box = self.font.glyph.outline.get_bbox()
        if (box.xMax - box.xMin) * (box.yMax - box.yMin) > min(max_pixels, most_pixels(self.smoothing)) << 12:
            # The scan holds every pixel the glyph covers.
            raise ResourceLimitError("Glyph pixel limit exceeded")
        source = self.path_outlines
        across, italic = self.font.size.x_ppem, self.synthetic_italic
        stretched = italic or not self.square_em
        if self.postscript:
            stems = self.standard_stems.stated(index)
            rules = ScanRules(self._driver_matrix(), self.font.units_per_EM, stems)
            return {"postscript": rules, "touched": self._touched()}
        return dropout_control(source.data, source.index, index, across, ppem, rotated=italic, stretched=stretched)

    def _smoothed(self, index, samples, ppem, max_pixels, repeats):
        """What draws the smoothed mask of the glyph in the slot, which it doesn't need any more."""
        control = self._scan_control(index, ppem, max_pixels)
        # Smoothed ink is sampled as GDI samples it.
        rows = self.cleartype_rows if self.smoothing == "cleartype" else None
        contours, bold = samples or (device_contours(self.font.glyph.outline, rows=rows, gray=rows is None), (0, 0))
        return partial(
            smoothed_mask,
            contours,
            self.smoothing,
            closed=True,
            oriented=not self.postscript,
            **control,
            rows=self.cleartype_rows,
            bold=bold,
            window=self._smoothed_window(),
            covering=covering_samples(self.standard_stems[index], self.advance_fixed) if self.postscript else None,
            repeats=repeats,
        )

    def _driver_matrix(self):
        """The matrix from font units to pixels, as in ``OutlineFont``, of a face with PostScript outlines."""
        down = Fraction(self.font.size.y_scale, 0x400000)
        return Fraction(self.advance_fixed), down * Fraction(self.slant * self.synthetic_italic, 0x10000), 0, -down

    def _postscript_samples(self, plain, index):
        """The contours that a glyph with a PostScript outline is scanned from, its stems moved as hints ask for."""
        matrix, units = self._driver_matrix(), self.font.units_per_EM
        across, slope, _, up = matrix
        samples = GRAY_SAMPLES if self.smoothing else 1
        if not self._touched():
            plain = self.stem_hints.fitted(
                index,
                plain,
                across,
                -up,
                lines=lines_per_em(matrix, units, samples),
                smoothed=self.smoothing is not None,
                leaning=bool(slope),
                slope=slope,
            )
        return postscript_contours(plain, matrix, units, samples)

    def _touched(self) -> bool:
        """Whether glyphs with PostScript outlines cover all that they touch."""
        return paints_touched(self._driver_matrix(), self.font.units_per_EM, GRAY_SAMPLES if self.smoothing else 1)

    def _smoothed_window(self):
        """The columns that smoothed glyphs are cut to before they become levels."""
        if self.postscript:
            return self.gray_window
        # ClearType's columns are cut before they are filtered.
        return self.ink_window if self.smoothing == "cleartype" else None

    def _strike_glyph(self, index, advance, max_pixels) -> Glyph | None:
        """The glyph as the strike has it, advancing by ``advance``; None where the font has no strike or the
        strike no bitmap of it."""
        if self.strike is None or self.blank:
            return None
        drawn = self.strike.device_bitmap(index, bold=self.synthetic_bold)
        if drawn is None:
            return None
        (width, height), (left, top), pixels = drawn
        if self.ink_window is not None and pixels:
            (width, height), (left, top), pixels = _windowed((width, height), (left, top), pixels, *self.ink_window)
        if width * height > max_pixels:
            raise ResourceLimitError("Glyph pixel limit exceeded")
        return Glyph(
            (width, height),
            (left, top),
            pixels,
            advance + bool(self.widened and advance),
            index,
            ink_span=(left, left + width),
            background_ink_span=(left, left + width),
            first_column=left,
            last_column=left + width - 1,
            path_source=self.path_outlines,
        )

    def _sampled_end(self, index, hinted) -> int:
        """How many pixels past its origin an upright ClearType glyph's ink covers: see ``cleartype_end``.

        The outline is the one that the instructions leave without smoothing,
        which also settles widths.
        """
        self._load_placed(index, ft.FT_LOAD_TARGET_MONO | (0 if hinted else ft.FT_LOAD_NO_HINTING))
        outline = self.font.glyph.outline
        if not outline.points:
            return 0
        if self.synthetic_italic:
            shear = ft.Matrix(65536, self._stretched_slant, 0, 65536)
            ft.FT_Outline_Transform(byref(outline._FT_Outline), byref(shear))
        return cleartype_end(Fraction(self.font.glyph.get_glyph().get_cbox(ft.FT_GLYPH_BBOX_SUBPIXELS).xMax, 64))

    def _fitted(self, index) -> Fitted | None:
        """A glyph as its instructions fit it for ClearType; None without any that run."""
        whole = self.scaled_widths is not None and self.scaled_widths.whole_pixels
        scale = self._driver_scaler(whole=whole) if self.instructions is not None else None
        if scale is None:
            return None
        kind = Kind(
            compatible=not self.natural_widths,
            symmetric=self.cleartype_rows > 1,
            stretched=not self.square_em,
            grids=offset_grids((1, 0, int(self.synthetic_italic), 1), cleartype=True),
        )
        return self.instructions.fitted(index, scale.per_em, kind, bold=self.synthetic_bold)

    def _load_placed(self, index, flags) -> int:
        """Load a glyph with its components where GDI's scaler puts them, and return its advance in 26.6 pixels."""
        flags |= ft.FT_LOAD_NO_AUTOHINT | ft.FT_LOAD_NO_BITMAP
        if self.smoothing == "cleartype" and flags >> 16 & 15 == ft.FT_RENDER_MODE_LCD:
            fitted = self._fitted(index)
            if fitted is not None and load_fitted(self.font, index, flags, fitted):
                return fitted.advance
            flags |= ft.FT_LOAD_NO_HINTING
        grids = offset_grids((1, 0, int(self.synthetic_italic), 1), cleartype=self.smoothing == "cleartype")
        whole = self.scaled_widths is not None and self.scaled_widths.whole_pixels
        load_placed(self.font, index, flags, self.composites, grids, whole=whole)
        return self.font.glyph.advance.x

    def _settled_advance(self, index) -> int | None:
        """The advance of an upright glyph of a TrueType font, or None if its instructions have to tell.

        They do if the scales are equal, unless a table of the font has the
        advance or says that it is the scaled one. With unequal scales it
        always is the scaled one.
        """
        widths = self.scaled_widths
        if widths is None:
            return None
        if self.square_em:
            if self.square_em in widths.device:
                return widths.device[self.square_em].get(index, 0)
            if widths.instructed and self.square_em < widths.linear_from.get(index, inf):
                return None
        return self._scaled_advance(index)

    def _instructed(self, index, advance) -> bool:
        """Whether instructions have moved anything in the glyph that was loaded last, with this advance."""
        if advance != floor(self.design_advances.get(index, 0) * self.plain_scale[0] / 64 + 0.5):
            return True
        points = list(self.font.glyph.outline.points)
        self.font.load_glyph(index, ft.FT_LOAD_NO_SCALE | ft.FT_LOAD_NO_BITMAP)
        return any(
            abs(value - units * scale) > 1.5  # Points are in 1/64 pixel, and round more than once.
            for point, design in zip(points, self.font.glyph.outline.points, strict=True)
            for value, units, scale in zip(point, design, self.plain_scale, strict=True)
        )

    @property
    def widened(self) -> bool:
        """Whether simulated bold adds a pixel to the advances, which with PostScript outlines are wider already."""
        return self.synthetic_bold and not self.postscript

    def _outline(self, index, max_pixels, source):
        glyph = source.glyph(index, max_pixels)
        units = self.design_advances.get(index, 0)
        if self.escapement % 900:
            advance = units * Fraction(self.advance_scale)
        elif not self.postscript and source.turned is not None and index in source.turned:
            # A glyph on its side is turned in a level run too, and advances there as at an em of whole pixels.
            em, scale = self.font.units_per_EM, Fraction(self.advance_scale)
            pixels = rounded(scale * em)
            # Simulated bold has room made for it.
            room = bold_strength(pixels) if self.synthetic_bold and pixels > 50 else 0
            if self.escapement % 1800:
                advance = rounded(units * Fraction(rounded((scale - Fraction(room, em)) * 0x10000), 0x10000))
            else:
                # Halves go down.
                advance = ceil(Fraction(units * (pixels - room), em) - Fraction(1, 2))
        elif self.escapement % 1800 and not self.postscript:
            # A quarter turn takes whole pixels of the advance in 28.4, as ``TransformedFont.glyph_advance`` does.
            advance = (half_away(float32(units * float32(16 * self.advance_scale))) + 8) >> 4
        else:
            advance = self._scaled_advance(index)
        start, end = (Fraction(self.advance_scale) * value for value in source.ink_spans.get(index, (0, 0)))
        ink_span = rounded(start), rounded(end)
        if source.turned is None and (self.escapement or self.synthetic_bold or self.synthetic_italic):
            # Through a plain scale, the column where the driver's black box starts.
            first_column = floor(start + Fraction(1, 2))
        elif source.turned is not None and self.postscript:
            # The bitmap is cut to the font's box as it lies.
            first_column = glyph.bearing[0]
        else:
            first_column = source.black_box_left(index)
        return glyph.changed(
            advance=advance + bool(self.widened and advance),
            ink_span=ink_span,
            background_ink_span=ink_span,
            first_column=first_column,
            source=source,
        )


def _columns(size, bearing, pixels, start, end):
    """A one-channel mask cut to the columns from ``start`` to before ``end``, from the origin."""
    (width, height), (left, top) = size, bearing
    first, last = max(start, left), min(end, left + width)
    if (first, last) == (left, left + width) or not height:
        return size, bearing, pixels
    if last <= first:
        return (0, 0), (0, 0), b""
    rows = (pixels[row * width + first - left : row * width + last - left] for row in range(height))
    return (last - first, height), (first, top), b"".join(rows)


def _windowed(size, bearing, pixels, start, end, reach):
    """A one-channel mask cut to the columns from ``start`` to before ``end``, from the origin; nothing if its ink
    lies more than ``reach`` columns beyond either."""
    (width, height), (left, _) = size, bearing
    inked = [column for column in range(width) if any(pixels[row * width + column] for row in range(height))]
    if not inked or start - (left + inked[0]) > reach or left + inked[-1] + 1 - end > reach:
        return (0, 0), (0, 0), b""
    return _columns(size, bearing, pixels, start, end)


def _within_cell(size, bearing, pixels, channels, ascent, descent, reach):
    """An upright glyph's mask without its rows above the cell's ascent or from its descent down, as the font
    driver cuts them: unless more rows than its ``reach`` lie beyond either, when it keeps them all."""
    (width, height), (left, top) = size, bearing
    above, below = max(-ascent - top, 0), max(top + height - descent, 0)
    if not (above or below) or above > reach or below > reach:
        return size, bearing, pixels
    height = max(height - above - below, 0)
    stride = width * channels
    if not height:
        return (0, 0), (0, 0), b""
    return (width, height), (left, top + above), pixels[above * stride : (above + height) * stride]


def _within(span, start, end):
    return min(max(span[0], start), end), max(min(span[1], end), start)
