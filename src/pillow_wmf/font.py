"""Pinned font bytes, device metrics, FreeType realization and glyph masks."""

from ctypes import byref, string_at
from dataclasses import dataclass, field, replace
from fractions import Fraction
from functools import lru_cache
from importlib.resources import files
from io import BytesIO
from itertools import pairwise
from math import ceil, floor, inf
from pathlib import Path
from threading import Lock, RLock

import freetype as ft
from fontTools.ttLib import TTFont, TTLibError
from PIL import Image

from .binary import FormatError, ResourceLimitError
from .components import offset_grids, scaled_offsets, shift_outline, sized_offsets
from .font_queries import answering
from .font_scaler import bold_reach, fix, hypotenuse, scaler, strike_em
from .font_tables import Extents, NumberedFont, OutlineBoxes, TrueTypeBoxes, post_header
from .gdi import UnsupportedOperation
from .mapping import fixed, rounded
from .numeric import efloat_sqrt, float32
from .opentype import script_tags
from .smoothing import CLEARTYPE_ROWS, CLEARTYPE_SAMPLES
from .strikes import Bitmap, emboldened, lent_sizes, scaled, strike_ems, strike_sizes, turned, within_cell
from .symbol import WINDOWS_SYMBOL_BYTES
from .text_math import glyph_rotation

# freetype-py shares one FT_Library, whose face list is not thread-safe:
# creating and destroying faces is serialized. Faces are destroyed by the
# garbage collector in whichever thread releases them, hence re-entrancy.
_FREETYPE = RLock()


# FreeType's errors from running TrueType instructions, Invalid_Opcode to Too_Many_Instruction_Defs.
INSTRUCTION_ERRORS = range(0x80, 0x8E)


class UnrealizedFont(UnsupportedOperation):
    """A font GDI selects but cannot realize, or a glyph whose outline it cannot read; text in it draws nothing."""


class _Face(ft.Face):
    def __del__(self):
        with _FREETYPE:
            super().__del__()

    @classmethod
    def outlines(cls, data, index=0):
        """The face whose outlines FreeType scales, whatever bitmap strikes it has."""
        face = cls.from_bytes(data, index=index)
        if face.is_scalable:
            return face
        return cls.from_bytes(_without_strikes(data, index))


def load_glyph(face, index, flags):
    """Load a glyph, without hinting where the font program or the control value program fails: Windows then
    draws the outlines as they are."""
    try:
        face.load_glyph(index, flags)
    except ft.FT_Exception as error:
        if flags & ft.FT_LOAD_NO_HINTING or error.errcode not in INSTRUCTION_ERRORS:
            raise
        face.load_glyph(index, flags | ft.FT_LOAD_NO_HINTING)


@lru_cache(maxsize=8)
def _without_strikes(data, index):
    """A face without its bitmap strikes, whose outlines FreeType then scales.

    FreeType scales no glyph of a face with strikes whose only outline is
    .notdef's, as FontForge writes a bitmap font. Windows draws the outlines
    of such a face where no strike fits.
    """
    with TTFont(BytesIO(data), fontNumber=index, recalcBBoxes=False, recalcTimestamp=False) as font:
        for tag in ("EBLC", "EBDT", "EBSC", "CBLC", "CBDT", "sbix"):
            if tag in font:
                del font[tag]
        stream = BytesIO()
        font.save(stream)
    return stream.getvalue()


class Strike:
    """A face's strike of one bit a pixel, lent or not, whose bitmaps Windows draws in place of the outlines; see
    ``strikes``. ``unit`` turns the glyphs onto the device (see ``turned``), and ``cell`` is the font's ascent
    and descent in whole pixels, which bounds their rows."""

    def __init__(self, data, index, number, *, scale=(1, 1), unit=(1, 0, 0, -1), cell=(0, 0), reach=(1, 0)):
        with _FREETYPE:
            self.face = _Face.from_bytes(data, index=index)
        self.face.select_size(number)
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
            pixels = _unpack_bitmap(bitmap, mono=True)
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


# The most pixels per em that FreeType sizes a face to.
MOST_PIXELS_PER_EM = 0xFFFF
# The longest advance of a glyph, in device pixels, that Windows draws: a signed 16-bit number; see RasterFont.
LONGEST_ADVANCE = 32767


@dataclass(frozen=True)
class Glyph:
    size: tuple[int, int]
    bearing: tuple[int, int]
    pixels: bytes
    advance: int | Fraction
    index: int = 0
    channels: int = 1
    ink_span: tuple[int, int] = (0, 0)
    background_ink_span: tuple[int, int] = (0, 0)
    # The first column of GDI's bitmap for the glyph, from the origin.
    first_column: int = 0
    # Where a ClearType glyph's ink ends from its origin, without the column
    # that the filter adds.
    last_column: int = 0
    # How far an opaque run's background must reach past this glyph's
    # advance; None measures the mask.
    overflow: int | None = None
    # A glyph too large for a bitmap: 28.4 polygons from its origin, filled
    # by winding where they show; ``pixels`` is then empty.
    outline: tuple | None = None
    # The outline holds open lines, drawn one pixel wide, instead of polygons.
    stroked: bool = False
    # The device box the glyph shows in, where it may leave it.
    clip: tuple[int, int, int, int] | None = None
    # The transformed font that drew the mask or outline, which can draw its reflection.
    source: object = field(default=None, repr=False, compare=False)
    # The transformed font whose outlines text adds to a path; None where it adds none.
    path_source: object = field(default=None, repr=False, compare=False)
    # Whether an opaque run's background widens over the glyph's ink.
    covered: bool = True
    # How ``pixels`` blend: None for coverage, 0 to 255 a channel; "cleartype" or "gray" for GDI's levels of that
    # ink (see ``smoothing``).
    smoothing: str | None = None

    @property
    def cost(self) -> int:
        """Roughly the bytes held for drawing."""
        return len(self.pixels) + 64 * sum(map(len, self.outline or ()))

    def reflected(self, across, down):
        """The glyph reflected about its origin along either axis.

        The scan rules are not symmetric, so a glyph they drew is drawn anew.
        """
        path_source = self.path_source and self.path_source.reflected(across, down)
        if self.source is not None:
            drawn = self.source.reflected(across, down).glyph(self.index, 4 * self.size[0] * self.size[1] + 1024)
            return replace(
                self,
                size=drawn.size,
                bearing=drawn.bearing,
                pixels=drawn.pixels,
                outline=drawn.outline,
                source=None,
                path_source=path_source,
            )
        (width, height), (left, top) = self.size, self.bearing
        pitch = max(1, width * self.channels)
        rows = [self.pixels[start : start + pitch] for start in range(0, len(self.pixels), pitch)]
        if across:
            left, rows = -left - width, [row[::-1] for row in rows]
        if down:
            top, rows = -top - height, rows[::-1]
        outline = self.outline and tuple(
            [(-x if across else x, -y if down else y) for x, y in polygon] for polygon in self.outline
        )
        return replace(self, bearing=(left, top), pixels=b"".join(rows), outline=outline, path_source=path_source)


@dataclass(frozen=True)
class StrokedPath:
    """A vector glyph's strokes, which text adds to a path as open figures; 28.4 from the glyph origin."""

    strokes: tuple

    def path_figures(self, index):
        return tuple((stroke[0], tuple(pairwise(stroke)), False) for stroke in self.strokes if len(stroke) > 1)

    def reflected(self, across, down):
        return StrokedPath(
            tuple(tuple((-x if across else x, -y if down else y) for x, y in stroke) for stroke in self.strokes)
        )


GLYPH_CACHE_BYTES = 4 << 20
# The gasp flag that asks ClearType to smooth vertically too.
GASP_SYMMETRIC_SMOOTHING = 8


def cleartype_end(right) -> int:
    """The pixel after the last that ClearType samples cover of ink ending ``right`` pixels from the origin.

    GDI samples ClearType ink CLEARTYPE_SAMPLES times a pixel across, at the
    samples' centres (see ``smoothing``), so ink that passes a pixel's edge by less than half a sample covers nothing there. The
    ink ends at its outline's control box, curves' off-curve points included,
    however its end is shaped.
    """
    # The last sample whose centre lies inside the ink.
    last = ceil(right * CLEARTYPE_SAMPLES - Fraction(1, 2)) - 1
    return last // CLEARTYPE_SAMPLES + 1


def cleartype_start(left) -> int:
    """The first pixel that ClearType samples cover of ink starting ``left`` pixels from the origin; see ``cleartype_end``."""
    # The first sample whose centre lies inside the ink.
    first = floor(left * CLEARTYPE_SAMPLES - Fraction(1, 2)) + 1
    return first // CLEARTYPE_SAMPLES


class GlyphCache(dict):
    """Least-recently-used glyph masks for one realized font, bounded in bytes.

    Evicted glyphs are re-rendered identically on demand. The most recent
    glyph is always retained, even when it alone exceeds the budget.
    """

    def __init__(self, glyphs=(), *, limit=GLYPH_CACHE_BYTES):
        super().__init__()
        self.limit = limit
        self.size = 0
        for index, glyph in dict(glyphs).items():
            self.store(index, glyph)

    def lookup(self, index):
        glyph = super().pop(index, None)
        if glyph is not None:
            super().__setitem__(index, glyph)
        return glyph

    def store(self, index, glyph):
        previous = super().pop(index, None)
        if previous is not None:
            self.size -= previous.cost
        super().__setitem__(index, glyph)
        self.size += glyph.cost
        while self.size > self.limit and len(self) > 1:
            self.size -= super().pop(next(iter(self))).cost


def implied_codepages(cmap):
    """OS/2 code page bits for a face whose table predates them: as in Windows, the letters it maps imply them."""
    implied = {
        1: (0x148, 0x10C),
        2: (0x451, 0x42F),
        3: (0x3CB, 0x3A9),
        4: (0x130,),
        5: (0x5D0,),
        7: (0x173,),
        30: (0x2592,),
    }
    return 1 | sum(1 << bit for bit, letters in implied.items() if any(cmap.get(letter) for letter in letters))


@dataclass
class RasterFont:
    """Glyph generation is independent of GDI alignment and DC state."""

    font: ft.Face
    ascent: int
    descent: int
    hinted: bool = True
    design_advances: dict[int, int] = field(default_factory=dict)
    advance_scale: float = 1
    quality: int = 3
    break_character: int = 32
    cmap: dict[int, int] = field(default_factory=dict)
    symbol: bool = False
    missing_glyph: str = "notdef"
    em_width: float = 0
    escapement: int = 0
    synthetic_bold: bool = False
    synthetic_italic: bool = False
    decorations: tuple[tuple[int, int], ...] = ()
    background_cell: tuple[int, int] = (0, 0)
    # The ascent and descent TA_TOP and TA_BOTTOM move a quarter-turned run
    # by; None where they are the cell's.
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
    # A font too large for glyph bitmaps draws each glyph from this
    # transformed font's outlines instead.
    outlines: object = None
    # Upright glyphs keep only the columns from the origin of the font-wide bitmap that head's box sizes: the first
    # and the one past the last, and how far beyond them a glyph may reach before it is dropped instead.
    ink_window: tuple[int, int, int] | None = None
    # The transformed font whose outlines text adds to a path.
    path_outlines: object = None
    # Glyphs with more points or contours than maxp allows; see ``FontFace``.
    overflowing: frozenset = frozenset()
    # Where the components of composite glyphs go, for a TrueType face that has any.
    composites: object = None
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
        codepoint = ord(character)
        index = self.cmap.get(codepoint, 0)
        if not index and self.symbol and 0xF000 <= codepoint <= 0xF0FF:
            index = self.cmap.get(codepoint - 0xF000, 0)
        if not index and self.missing_glyph == "error":
            raise UnsupportedOperation(f"Missing glyph for U+{ord(character):04X}")
        return self.glyph_index(index, max_pixels)

    def glyph_index(self, index, max_pixels):
        """Realize a physical glyph without character mapping or font linking."""
        try:
            with self._lock:
                return self._glyph_index(index, max_pixels)
        except ft.FT_Exception as error:
            # Windows draws no text with a glyph whose outline it cannot read.
            raise UnrealizedFont(f"Glyph {index} has no outline: {error}") from error

    def _glyph_index(self, index, max_pixels):
        if not 0 <= index < self.font.num_glyphs:
            index = 0
        if index in self.overflowing:
            raise UnrealizedFont(f"Glyph {index} has more points or contours than maxp allows")
        glyph = self._glyphs.lookup(index)
        if glyph is None and self.outlines is not None:
            glyph = replace(self._outline(index, max_pixels), path_source=self.path_outlines)
            self._glyphs.store(index, glyph)
        if glyph is None:
            # Honour TrueType instructions without inventing auto-hints for
            # unhinted glyphs. Keep bitmap strikes outside this outline slice.
            target = {3: ft.FT_LOAD_TARGET_MONO, 4: ft.FT_LOAD_TARGET_NORMAL}.get(self.quality, ft.FT_LOAD_TARGET_LCD)
            flags = target | ft.FT_LOAD_NO_AUTOHINT | ft.FT_LOAD_NO_BITMAP
            if self.escapement % 900:
                flags |= ft.FT_LOAD_NO_HINTING
            masks = self.scan_masks
            if self.escapement % 900:
                advance = self.design_advances[index] * Fraction(self.advance_scale)
            elif self.hinted:
                # Text keeps its width however it is smoothed. If instructions
                # decide on that, they do so without smoothing. Only with
                # CLEARTYPE_NATURAL_QUALITY they always decide, and by its own rules.
                advance = None if self.quality == 6 else self._settled_advance(index)
                if advance is None or self.plain_masks is not None:
                    measured = target if self.quality == 6 else ft.FT_LOAD_TARGET_MONO
                    load_glyph(self.font, index, measured | ft.FT_LOAD_NO_AUTOHINT | ft.FT_LOAD_NO_BITMAP)
                    instructed = (self.font.glyph.advance.x + 32) // 64
                    if self.plain_masks is not None and not self._instructed(index, instructed):
                        instructed = rounded(self.design_advances[index] * self.advance_fixed)
                        masks = self.plain_masks
                    advance = instructed if advance is None else advance
            else:
                advance = rounded(self.design_advances[index] * self.advance_fixed)
            glyph = self._strike_glyph(index, advance, max_pixels)
            if glyph is not None:
                self._glyphs.store(index, glyph)
        if glyph is None:
            # Not cached, and not in a strike: drawn from the outline, with the flags, masks and advance above.
            sampled_end = None
            if self.quality not in (3, 4) and not self.escapement % 3600 and not self.synthetic_bold:
                # Instructions that turn themselves off leave the plain outline.
                sampled_end = self._sampled_end(index, self.hinted and (masks is None or masks is not self.plain_masks))
            smear = None
            if (
                self.quality not in (3, 4)
                and not self.escapement
                and not (self.synthetic_bold and self.synthetic_italic)
                and self.pixels_per_em
                and not self.hinted
            ):
                # ClearType samples the driver's own 26.6 points, not FreeType's, which can lie a unit away; simulated
                # italic is the driver's shear. Simulated bold smears the samples, not the outline (see
                # ``smoothing``), and scales the outline as for any bold: above 50 pixels per em, a little smaller.
                from .text_transform import _strength, sampled_bold, scaled_contours  # noqa: PLC0415 - as _scan_masks

                units = self.font.units_per_EM
                scale = scaler(
                    (Fraction(self.advance_fixed), 0, 0, -Fraction(self.pixels_per_em, units)),
                    units,
                    oblique=bool(self.synthetic_italic),
                    embolden=bool(self.synthetic_bold),
                )
                if scale is not None:
                    load_glyph(self.font, index, ft.FT_LOAD_NO_SCALE | ft.FT_LOAD_NO_BITMAP)
                    bold = sampled_bold(_strength(self.pixels_per_em)) if self.synthetic_bold else (0, 0)
                    offsets = None
                    if self.composites is not None:
                        offsets = self.composites.contour_offsets(
                            index,
                            scaled_offsets(scale.scale, grids=offset_grids(cleartype=True, slanted=scale.slanted)),
                        )
                    smear = scaled_contours(self.font.glyph.outline, scale, offsets), bold
            load_glyph(self.font, index, flags)
            slot = self.font.glyph
            self._place_components(index, hinted=not flags & ft.FT_LOAD_NO_HINTING)
            # The pixels that the glyph touches before bold is simulated.
            slope = 0.34 * self.synthetic_italic
            xs = [x + slope * y for x, y in slot.outline.points] or [0]
            plain_start, plain_end = floor(min(xs) / 64), ceil(max(xs) / 64)
            if self.synthetic_bold and self.quality not in (3, 4):
                # With ClearType, those that its samples cover.
                plain_end = cleartype_end(Fraction(max(xs)) / 64)
            if self.synthetic_bold:
                ft.FT_Outline_EmboldenXY(byref(slot.outline._FT_Outline), 64, 0)
                advance += bool(advance)  # An advance that rounds to nothing stays so.
            if self.synthetic_italic:
                # Measured native outline shear, distinct from FreeType's
                # default oblique angle. Real-font masks remain approximate.
                shear = ft.Matrix(65536, rounded(0.34 * 65536), 0, 65536)
                ft.FT_Outline_Transform(byref(slot.outline._FT_Outline), byref(shear))
            ink_bounds = slot.get_glyph().get_cbox(ft.FT_GLYPH_BBOX_SUBPIXELS)
            if self.escapement:
                sine, cosine = glyph_rotation(self.escapement)
                matrix = ft.Matrix(
                    rounded(cosine * 65536),
                    rounded(-sine * 65536),
                    rounded(sine * 65536),
                    rounded(cosine * 65536),
                )
                ft.FT_Outline_Transform(byref(slot.outline._FT_Outline), byref(matrix))
            bounds = slot.get_glyph().get_cbox(ft.FT_GLYPH_BBOX_PIXELS)
            padding = 0 if self.quality in (3, 4) else 2  # LCD filtering can extend the mask horizontally.
            if (max(1, bounds.xMax - bounds.xMin) + padding) * max(1, bounds.yMax - bounds.yMin) > max_pixels:
                raise ResourceLimitError("Glyph pixel limit exceeded")
            channels = 1 if self.quality in (3, 4) else 3
            smoothing = None
            if self.quality == 3 or self.escapement:
                slot.render(
                    {3: ft.FT_RENDER_MODE_MONO, 4: ft.FT_RENDER_MODE_NORMAL}.get(self.quality, ft.FT_RENDER_MODE_LCD)
                )
                bitmap = slot.bitmap
                expected_mode = {3: ft.FT_PIXEL_MODE_MONO, 4: ft.FT_PIXEL_MODE_GRAY}.get(
                    self.quality, ft.FT_PIXEL_MODE_LCD
                )
                if bitmap.pixel_mode != expected_mode:
                    # Outlines alone are loaded, and render in the mode asked for.
                    raise RuntimeError(f"FreeType rendered pixel mode {bitmap.pixel_mode}, not {expected_mode}")
                pixels = _unpack_bitmap(bitmap, mono=self.quality == 3)
                size, bearing = (bitmap.width // channels, bitmap.rows), (slot.bitmap_left, -slot.bitmap_top)
            else:
                # Upright smoothed ink is sampled as GDI samples it.
                from .text_transform import device_contours, smoothed_mask  # noqa: PLC0415 - as _scan_masks

                dropout = (self.pixels_per_em or self.font.size.y_ppem) <= 32
                contours, bold = smear or (device_contours(slot.outline), (0, 0))
                size, bearing, pixels, smoothing = smoothed_mask(
                    contours,
                    self.quality,
                    closed=True,
                    dropout=dropout,
                    rows=self.cleartype_rows,
                    bold=bold,
                    # ClearType's columns are cut before they are filtered.
                    window=self.ink_window if channels == 3 else None,
                )
            ink_span = rounded(Fraction(ink_bounds.xMin, 64)), rounded(Fraction(ink_bounds.xMax, 64))
            # Unhinted oblique realization encloses ink in whole pixels;
            # decoration placement retains its separate nearest-pixel span.
            background_ink_span = (
                (ink_bounds.xMin // 64, ceil(Fraction(ink_bounds.xMax, 64))) if self.escapement % 900 else ink_span
            )
            if self.blank:
                size, bearing, pixels = (0, 0), (0, 0), b""
            elif masks is not None and self.quality == 3:
                styled = masks.glyph(index, max_pixels)
                size, bearing, pixels = styled.size, styled.bearing, styled.pixels
            if not self.escapement:
                ppem = self.pixels_per_em or self.font.size.y_ppem
                size, bearing, pixels = _within_cell(size, bearing, pixels, channels, self.ascent, self.descent, ppem)
            window = self.ink_window if channels == 1 and pixels else None
            if window is not None:
                size, bearing, pixels = _windowed(size, bearing, pixels, *window)
            glyph = Glyph(
                size,
                bearing,
                pixels,
                advance,
                index,
                channels,
                source=masks if self.quality == 3 else None,
                ink_span=ink_span,
                background_ink_span=background_ink_span,
                # GDI's monochrome bitmap starts at the first pixel centre
                # that the ink strictly covers, FreeType's may start earlier.
                # With ClearType it starts at the first pixel that samples of the plain ink cover.
                first_column=(ink_bounds.xMin + 32) // 64
                if self.quality == 3
                else cleartype_start(Fraction(min(xs)) / 64)
                if channels == 3
                else bearing[0],
                # Simulated bold has room for a pixel more than the pixels that the plain glyph covers.
                last_column=max(plain_start, 0) + plain_end - plain_start + 1
                if self.synthetic_bold
                else bearing[0] + size[0] - 1
                if sampled_end is None
                else sampled_end,
                path_source=self.path_outlines,
                smoothing=smoothing,
            )
            if window is not None:
                # What the bitmap leaves out is no ink to the background either.
                start, end, _ = window
                glyph = replace(
                    glyph,
                    ink_span=_within(glyph.ink_span, start, end),
                    background_ink_span=_within(glyph.background_ink_span, start, end),
                    first_column=min(max(glyph.first_column, start), end - 1),
                    last_column=max(min(glyph.last_column, end - 1), start),
                )
            self._glyphs.store(index, glyph)
        if glyph.outline is None and glyph.size[0] * glyph.size[1] > max_pixels:
            raise ResourceLimitError("Glyph pixel limit exceeded")
        if abs(glyph.advance) > LONGEST_ADVANCE:
            # Past it the run's background is one pixel wide, and covers none of the ink that it covers
            # otherwise; the ink is drawn.
            return replace(glyph, advance=1, background_ink_span=(0, 0), overflow=0, covered=False)
        return glyph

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
            advance + bool(self.synthetic_bold and advance),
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
        flags = ft.FT_LOAD_TARGET_MONO | ft.FT_LOAD_NO_AUTOHINT | ft.FT_LOAD_NO_BITMAP
        load_glyph(self.font, index, flags if hinted else flags | ft.FT_LOAD_NO_HINTING)
        self._place_components(index, hinted=hinted)
        outline = self.font.glyph.outline
        if not outline.points:
            return 0
        if self.synthetic_italic:
            shear = ft.Matrix(65536, rounded(0.34 * 65536), 0, 65536)
            ft.FT_Outline_Transform(byref(outline._FT_Outline), byref(shear))
        return cleartype_end(Fraction(self.font.glyph.get_glyph().get_cbox(ft.FT_GLYPH_BBOX_SUBPIXELS).xMax, 64))

    def _place_components(self, index, *, hinted) -> None:
        """Move the components of the composite glyph just loaded to where GDI's scaler puts them."""
        if self.composites is None:
            return
        size = self.font.size
        grids = offset_grids(cleartype=self.quality not in (3, 4), slanted=bool(self.synthetic_italic))
        offsets = sized_offsets(size.x_scale, size.y_scale, hinted=hinted, grids=grids)
        shifts = self.composites.contour_shifts(index, offsets)
        if shifts is not None:
            shift_outline(self.font.glyph.outline, shifts)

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
        return rounded(self.design_advances[index] * self.advance_fixed)

    def _instructed(self, index, advance) -> bool:
        """Whether instructions have moved anything in the glyph that was loaded last, with this advance."""
        if advance != floor(self.design_advances[index] * self.plain_scale[0] / 64 + 0.5):
            return True
        points = list(self.font.glyph.outline.points)
        self.font.load_glyph(index, ft.FT_LOAD_NO_SCALE | ft.FT_LOAD_NO_BITMAP)
        return any(
            abs(value - units * scale) > 1.5  # Points are in 1/64 pixel, and round more than once.
            for point, design in zip(points, self.font.glyph.outline.points, strict=True)
            for value, units, scale in zip(point, design, self.plain_scale, strict=True)
        )

    def _outline(self, index, max_pixels):
        glyph = self.outlines.glyph(index, max_pixels)
        advance = self.design_advances[index] * (
            Fraction(self.advance_scale) if self.escapement % 900 else self.advance_fixed
        )
        advance = advance if self.escapement % 900 else rounded(advance)
        start, end = (Fraction(self.advance_scale) * value for value in self.outlines.ink_spans.get(index, (0, 0)))
        ink_span = rounded(start), rounded(end)
        return replace(
            glyph,
            advance=advance + bool(self.synthetic_bold and advance),
            ink_span=ink_span,
            background_ink_span=(floor(start), ceil(end)) if self.escapement % 900 else ink_span,
            # Through a plain scale, the column where the driver's black box starts.
            first_column=floor(start + Fraction(1, 2))
            if self.escapement or self.synthetic_bold or self.synthetic_italic
            else self.outlines.black_box_left(index),
            source=self.outlines,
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


def _within_cell(size, bearing, pixels, channels, ascent, descent, ppem):
    """An upright glyph's mask without its rows above the cell's ascent or from its descent down, as the font
    driver cuts them: unless more rows than ``ppem``, or 10, lie beyond either, when it keeps them all."""
    (width, height), (left, top) = size, bearing
    above, below = max(-ascent - top, 0), max(top + height - descent, 0)
    limit = max(10, ppem)
    if not (above or below) or above > limit or below > limit:
        return size, bearing, pixels
    height = max(height - above - below, 0)
    stride = width * channels
    if not height:
        return (0, 0), (0, 0), b""
    return (width, height), (left, top + above), pixels[above * stride : (above + height) * stride]


def _within(span, start, end):
    return min(max(span[0], start), end), max(min(span[1], end), start)


def _unpack_bitmap(bitmap, *, mono):
    """Copy a rendered FreeType bitmap to one byte per sample, row-major.

    Monochrome bits become 0 or 255. Read the raw buffer once rather than
    through freetype-py's per-byte ``buffer`` list.
    """
    width, rows, pitch = bitmap.width, bitmap.rows, bitmap.pitch
    if not width or not rows:
        return b""
    if pitch <= 0:
        # FreeType renders outlines downwards.
        raise RuntimeError(f"FreeType rendered a bitmap with pitch {pitch}")
    data = string_at(bitmap._FT_Bitmap.buffer, rows * pitch)
    if mono:
        return Image.frombytes("1", (width, rows), data, "raw", "1", pitch).convert("L").tobytes()
    if pitch == width:
        return data
    return b"".join(data[row : row + width] for row in range(0, rows * pitch, pitch))


def simulates_bold(weight, requested, *, outline=True) -> bool:
    """Whether GDI emboldens a face of this weight for a request. It leaves an outline face alone that is bold."""
    return requested - weight > 150 and not (outline and weight >= 700)


def weight_cost(weight, requested, *, outline=True) -> int:
    """How far GDI's mapper takes a face to be from a requested weight. Simulated bold makes up for 120."""
    return abs(requested - weight) - 120 * simulates_bold(weight, requested, outline=outline)


def mapper_weight_cost(weight, requested, *, outline=True) -> int:
    """The mapper's penalty for a face's weight: 73/256 of ``weight_cost``, rounded down."""
    return weight_cost(weight, requested, outline=outline) * 73 >> 8


def whole_em(size, units_per_em) -> int:
    """The scaler's whole-pixel em: the pixels per notional unit held in
    16.16, times the em square, rounded."""
    per_unit = Fraction(floor(Fraction(size) * 65536 / units_per_em + Fraction(1, 2)), 65536)
    return floor(per_unit * units_per_em + Fraction(1, 2))


def driver_matrix(matrix, units_per_em) -> tuple[tuple, Fraction, bool]:
    """The notional-to-device matrix GDI's font driver realizes for a requested one.

    Returns the matrix, how far it is enlarged and whether the font's glyphs
    are blank. The driver realizes no em shorter than 2 pixels: where the
    vertical scale rounds below that, it enlarges the whole matrix to it, so
    that text squashed flat grows wider in proportion. Glyphs whose em is
    then at most half a pixel wide are blank.
    """
    a, b, c, d = (fix(value) for value in matrix)

    def em(x, y):
        """The 16.16 pixels per em along a matrix column."""
        return hypotenuse(x, y) * units_per_em

    height, enlargement = em(b, d), Fraction(1)
    if not height:
        return matrix, enlargement, True  # Nothing is left to enlarge.
    if (height + 0x8000) >> 16 < 2:
        if b or c:
            enlargement = Fraction(_signed_round(Fraction(2 << 32, height)), 65536)
            a, b, c, d = (_signed_round(value * enlargement) for value in (a, b, c, d))
        else:
            # A scale keeps the exact ratio of its axes.
            vertical = _signed_round(Fraction(2 << 16, units_per_em))
            enlargement = Fraction(vertical, abs(d))
            a, d = _signed_round(a * enlargement), vertical if d > 0 else -vertical
        matrix = tuple(Fraction(value, 65536) for value in (a, b, c, d))
    return matrix, enlargement, em(a, c) <= 0x8000


def _signed_round(value: Fraction) -> int:
    """To the nearest integer, halves away from zero."""
    magnitude = floor(abs(value) + Fraction(1, 2))
    return magnitude if value >= 0 else -magnitude


def default_em_height(m21, m22) -> Fraction:
    """The logical em of a zero font height: the device's 16 pixel default
    through the world y axis (whose device image is (m21, m22)), rounded to
    whole logical units with GDI's single-precision arithmetic."""
    a, b = float32(16 * m21), float32(16 * m22)
    length = efloat_sqrt(float32(float32(a * a) + float32(b * b)))
    if not length:
        return Fraction(24)
    value = float32(float32(1 / length) * 256)
    return Fraction(rounded(abs(value)) or 24)


# The characters a face's cmap must map for GDI to place runs without
# advances by whole device advances: '"', 'M', 'd' and 'r'.
WHOLE_ADVANCE_CHARACTERS = (0x22, 0x4D, 0x64, 0x72)


@dataclass(frozen=True)
class ScaledWidths:
    """What a font says about whole pixels: those of its em, and those of its advances without its instructions."""

    # Whether the em is always to be rounded, by the flags of ``head``.
    whole_pixels: bool

    # Whether instructions may change advances, by the same flags.
    instructed: bool
    # ``LTSH``: the pixels per em from which a glyph's advance is the scaled one all the same.
    linear_from: dict[int, int]
    # ``hdmx``: the pixels per em, and the pixels of each glyph there.
    device: dict[int, dict[int, int]]

    @classmethod
    def read(cls, font: NumberedFont) -> "ScaledWidths":
        linear = dict(font["LTSH"].yPels) if "LTSH" in font else {}
        device = {}
        if "hdmx" in font:
            device = {pixels: dict(widths.items()) for pixels, widths in font["hdmx"].hdmx.items()}
        flags = font["head"].flags
        return cls(bool(flags & 8), bool(flags & 0x14), linear, device)


@dataclass(frozen=True)
class DesignMetrics:
    """The metrics of a face as DirectWrite reports them, in font units."""

    ascent: int
    descent: int
    line_gap: int
    # Positions are those above the baseline.
    underline: tuple[int, int]
    strikeout: tuple[int, int]
    monospaced: bool

    @classmethod
    def read(cls, font: NumberedFont) -> "DesignMetrics":
        os2, hhea = font["OS/2"], font["hhea"]
        (position, thickness), pitch = post_header(font)
        ascent, descent, gap = hhea.ascent, abs(hhea.descent), max(hhea.lineGap, 0)
        if os2.fsSelection & 0x80:  # USE_TYPO_METRICS
            ascent, descent, gap = max(os2.sTypoAscender, 0), max(-os2.sTypoDescender, 0), os2.sTypoLineGap
        elif os2.usWinAscent or os2.usWinDescent:
            spacing, ascent, descent = ascent + descent + gap, os2.usWinAscent, abs(os2.usWinDescent)
            gap = max(spacing - ascent - descent, 0)
        thickness = thickness or (font["head"].unitsPerEm + 7) // 14
        panose = os2.panose
        fixed = {0: 9, 2: 9, 4: 9, 3: 3, 5: 3}.get(panose.bFamilyType) == panose.bProportion
        return cls(
            ascent,
            descent,
            gap,
            (position, thickness),
            (os2.yStrikeoutPosition, os2.yStrikeoutSize if os2.yStrikeoutSize > 0 else thickness),
            fixed or bool(pitch),
        )


@dataclass(frozen=True)
class UprightMetrics:
    """What DirectWrite knows of the glyphs that stay upright in vertical text, in font units."""

    # Above and below the baseline, for a font without vertical metrics of its own.
    ascent: int
    descent: int
    # Heights of cells and what is free above the ink in them.
    cells: dict[int, tuple[int, int]]
    # The glyphs of other forms for vertical text.
    variants: dict[int, int]

    @classmethod
    def read(cls, font: NumberedFont) -> "UprightMetrics":
        os2, cells = font["OS/2"], {}
        ascent, descent = os2.sTypoAscender, os2.sTypoDescender
        if ascent < 0:
            ascent, descent = os2.usWinAscent, os2.usWinDescent
        if "vmtx" in font and "vhea" in font:
            metrics = font["vmtx"].metrics
            cells = {at: tuple(metrics[name]) for at, name in enumerate(font.getGlyphOrder()) if name in metrics}
        return cls(ascent, abs(descent), cells, cls._variants(font))

    @staticmethod
    def _variants(font: NumberedFont) -> dict[int, int]:
        """Those that single substitutions of ``vert`` give, in the default language if the font has one."""
        table = font["GSUB"].table if "GSUB" in font else None
        if table is None or not (table.ScriptList and table.FeatureList and table.LookupList):
            return {}
        features = range(len(table.FeatureList.FeatureRecord))
        for record in table.ScriptList.ScriptRecord:
            if record.ScriptTag == "DFLT" and record.Script.DefaultLangSys is not None:
                features = sorted(record.Script.DefaultLangSys.FeatureIndex)
                break
        result, seen = {}, set()
        for index in features:
            feature = table.FeatureList.FeatureRecord[index]
            if feature.FeatureTag != "vert":
                continue
            for number in feature.Feature.LookupListIndex:
                if number in seen:
                    continue
                seen.add(number)
                for subtable in table.LookupList.Lookup[number].SubTable:
                    subtable = getattr(subtable, "ExtSubTable", subtable)
                    if subtable.LookupType == 1:
                        pairs = subtable.mapping.items()
                        result.update((font.getGlyphID(old), font.getGlyphID(new)) for old, new in pairs)
        return result


class FontFace:
    """A pinned font face with its Windows metrics, not Pillow's metrics.

    TrueType, CFF and CFF2 outlines are accepted; FreeType rasterizes CFF
    glyphs, and a variable font draws its default instance.

    Windows loads no font without outlines, without an em or without a
    Windows cell (OS/2 usWinAscent and usWinDescent both zero, whatever the
    hhea table says); such data raises ``FormatError``, and the face is
    missing as it is on Windows. Where OS/2 xAvgCharWidth is 0, Windows takes
    half the width of head's font-wide box, rounded down, as the average
    width. Where that is negative, Windows ignores a requested width. Where
    it is 0, GM_COMPATIBLE ignores one too, but GM_ADVANCED draws no text at
    all with one.

    Windows draws no text at all, not even its opaque cell, with a TrueType
    face whose font-wide box has no width (head xMax not past xMin; its
    height does not matter); see ``draws_text``. Text with a glyph that has
    more points or contours than maxp allows draws nothing; text without
    one draws.
    """

    def __init__(self, data: bytes, *, index=0):
        self.data = bytes(data)
        self.index = index
        with NumberedFont(BytesIO(self.data), fontNumber=index) as font:
            # Variable fonts draw their default instance; CFF and CFF2 outlines
            # are rasterized by FreeType like TrueType ones.
            outlines = next((tag for tag in ("glyf", "CFF ", "CFF2") if tag in font), None)
            if outlines is None:
                raise FormatError("Windows loads no font without TrueType or CFF outlines")
            self.family = font["name"].getBestFamilyName()
            self.weight = font["OS/2"].usWeightClass
            self.italic = bool(font["OS/2"].fsSelection & 1)
            self.units_per_em = font["head"].unitsPerEm
            self.truetype = outlines == "glyf"
            self.outline_cell = font["head"].yMax, -font["head"].yMin
            self.bounds = tuple(getattr(font["head"], name) for name in ("xMin", "yMin", "xMax", "yMax"))
            self.ascent = font["OS/2"].usWinAscent
            self.descent = font["OS/2"].usWinDescent
            if self.units_per_em <= 0:
                raise FormatError("Windows loads no font without an em")
            if not self.ascent + self.descent:
                raise FormatError("Windows loads no font without a cell")
            self.average_width = font["OS/2"].xAvgCharWidth or (self.bounds[2] - self.bounds[0]) // 2
            self.underline_metrics, _ = post_header(font)
            self.strikeout_metrics = font["OS/2"].yStrikeoutPosition, font["OS/2"].yStrikeoutSize
            first = font["OS/2"].usFirstCharIndex
            self.break_character = first + 2 if first <= 1 else 32
            self.design_advances = {i: advance for i, (advance, _) in font["hmtx"].metrics.items()}
            # Glyphs with more points or contours than maxp allows; text with one draws nothing.
            self.overflowing = frozenset()
            self.composites = None
            if outlines == "glyf":
                boxes = TrueTypeBoxes(font)
                self.hinted = "fpgm" in font or boxes.instructed()
                self.composites = boxes.composites()
                maxp = font["maxp"]
                if maxp.tableVersion >= 0x10000:
                    self.overflowing = boxes.exceeding(maxp.maxPoints, maxp.maxContours)
            else:
                boxes = OutlineBoxes(self.data, index)
                # FreeType's own CFF engine draws horizontal glyphs at every quality.
                self.hinted = True
            # Black boxes along the baseline: the left side bearing to it plus the box width.
            # Black boxes across it: the box bottom and top.
            self.ink_spans, self.ink_heights = Extents(boxes, 0), Extents(boxes, 1)
            symbol_map = next(
                (table.cmap for table in font["cmap"].tables if table.platformID == 3 and table.platEncID == 0), None
            )
            self.symbol = symbol_map is not None
            if self.symbol:
                self.break_character |= 0xF000
            mapping = symbol_map if self.symbol else font.getBestCmap() or {}
            self.cmap = dict(mapping)
            if font["OS/2"].version:
                self.codepages = font["OS/2"].ulCodePageRange1 | font["OS/2"].ulCodePageRange2 << 32
            else:
                self.codepages = implied_codepages(self.cmap)
            self.outline_table = outlines
            self.device_metrics = {}
            self.rounds_scales = "VDMX" in font
            self.strike_sizes = strike_sizes(font.getTableData("EBLC")) if "EBLC" in font else {}
            self.strike_ems = strike_ems(font.getTableData("EBLC")) if "EBLC" in font else frozenset()
            self.lent_sizes = lent_sizes(font.getTableData("EBSC")) if "EBSC" in font and self.strike_sizes else {}
            if "VDMX" in font:
                table = font["VDMX"]
                # RasterContext has square device pixels. These ratios describe
                # the device, not the logical mapping or requested font width.
                for ratio in table.ratRanges:
                    aspect = ratio["xRatio"], ratio["yStartRatio"], ratio["yEndRatio"]
                    if ratio["bCharSet"] == 1 and (
                        aspect == (0, 0, 0) or aspect[0] == 1 and aspect[1] <= 1 <= aspect[2]
                    ):
                        self.device_metrics = dict(sorted(table.groups[ratio["groupIndex"]].items()))
                        break
        self._sizes = {}
        self._lock = Lock()

    @property
    def draws_text(self):
        """Whether Windows draws any text with the face; see ``FontFace``."""
        return not self.truetype or self.bounds[2] > self.bounds[0]

    def check_outline(self, index):
        """Raise ``UnrealizedFont`` for a glyph with more points or contours than maxp allows; see ``FontFace``."""
        if index in self.overflowing:
            raise UnrealizedFont(f"Glyph {index} has more points or contours than maxp allows")

    def __getstate__(self):
        # Realized sizes hold FreeType handles; they are rebuilt on demand.
        return {key: value for key, value in vars(self).items() if key not in ("_sizes", "_lock")}

    @property
    def arabic_shaper(self):
        """The face's OpenType Arabic shaping, read on first use; None without an ``arab`` GSUB script."""
        if not hasattr(self, "_arabic_shaper"):
            from .shaping import ArabicShaper

            self._arabic_shaper = ArabicShaper.from_bytes(self.data, self.index)
        return self._arabic_shaper

    @property
    def layout_scripts(self):
        """The OpenType scripts the face's GSUB and GPOS tables cover, read on first use."""
        if not hasattr(self, "_layout_scripts"):
            with NumberedFont(BytesIO(self.data), fontNumber=self.index, lazy=True) as font:
                self._layout_scripts = script_tags(font, "GSUB") | script_tags(font, "GPOS")
        return self._layout_scripts

    @property
    def grayscale_ranges(self) -> dict[int, int]:
        """The ``gasp`` flags up to each size in pixels per em, read on first use; empty without the table."""
        if not hasattr(self, "_grayscale_ranges"):
            with NumberedFont(BytesIO(self.data), fontNumber=self.index, lazy=True) as font:
                self._grayscale_ranges = dict(font["gasp"].gaspRange) if "gasp" in font else {}
                self._gasp_version = font["gasp"].version if "gasp" in font else None
        return self._grayscale_ranges

    @property
    def gasp_version(self) -> int | None:
        """The ``gasp`` table's version, read with its flags; None without the table."""
        self.grayscale_ranges  # noqa: B018 - reads both
        return self._gasp_version

    @property
    def whole_advances(self) -> bool:
        """Whether GDI places a run without advances by whole device advances from the precise reference point.

        It does when the cmap maps each of WHOLE_ADVANCE_CHARACTERS, a symbol
        face's through its 0xF000 page too, and otherwise places each glyph
        through the logical units its device offset rounds to.
        """
        return all(
            code in self.cmap or (self.symbol and code | 0xF000 in self.cmap) for code in WHOLE_ADVANCE_CHARACTERS
        )

    def smoothed_in_gray(self, pixels: int) -> bool:
        """Whether ANTIALIASED_QUALITY smooths the face at a size in pixels per em. Without a say it does not at 9 to 17."""
        ranges = self.grayscale_ranges
        if not ranges:
            return not 9 <= pixels <= 17
        return next((bool(flags & 2) for limit, flags in sorted(ranges.items()) if pixels <= limit), False)

    def cleartype_rows(self, pixels: int, *, square: bool) -> int:
        """How many rows of samples a pixel GDI takes of ClearType ink at an em of ``pixels``: 5, smoothing it
        vertically, or 1 (see ``smoothing``).

        It takes one where the face has a strike of any depth at a square em,
        and where its gasp table does not ask for symmetric smoothing at the
        size; without a gasp table of version 1 or more, five everywhere else.
        At 20 pixels or fewer the driver also keeps whole rows for a face of
        bitmaps alone (EBLC without glyf), whose ink never comes from outlines
        here; the table slots it checks beside that are never filled.
        """
        if square and (pixels, pixels) in self.strike_ems:
            return 1
        ranges = self.grayscale_ranges
        if not ranges or not self.gasp_version:
            return CLEARTYPE_ROWS
        symmetric = next(
            (flags & GASP_SYMMETRIC_SMOOTHING for limit, flags in sorted(ranges.items()) if pixels <= limit), 0
        )
        return CLEARTYPE_ROWS if symmetric else 1

    @property
    def scaled_widths(self) -> "ScaledWidths":
        """What the font says about its advances in whole pixels, read on first use."""
        if not hasattr(self, "_scaled_widths"):
            with NumberedFont(BytesIO(self.data), fontNumber=self.index, lazy=True) as font:
                self._scaled_widths = ScaledWidths.read(font)
        return self._scaled_widths

    def answered(self, *, stretched: bool) -> bytes | None:
        """The face with Windows' answers about the rasterizer, or None if it does not ask.

        Glyphs are stretched if their scales across and down differ.
        """
        if not hasattr(self, "_answered"):
            self._answered = {}
        if stretched not in self._answered:
            try:
                data = answering(self.data, self.index, stretched=stretched) if self.hinted else None
            except (TTLibError, KeyError, ValueError):
                data = None
            self._answered[stretched] = data
        return self._answered[stretched]

    @property
    def design_metrics(self) -> "DesignMetrics":
        """DirectWrite's metrics, read on first use. ``ascent`` and ``descent`` are GDI's."""
        if not hasattr(self, "_design_metrics"):
            with NumberedFont(BytesIO(self.data), fontNumber=self.index, lazy=True) as font:
                self._design_metrics = DesignMetrics.read(font)
        return self._design_metrics

    @property
    def upright_metrics(self) -> UprightMetrics:
        """DirectWrite's metrics for upright glyphs in vertical text, read on first use."""
        if not hasattr(self, "_upright_metrics"):
            with NumberedFont(BytesIO(self.data), fontNumber=self.index, lazy=True) as font:
                self._upright_metrics = UprightMetrics.read(font)
        return self._upright_metrics

    def __setstate__(self, state):
        vars(self).update(state)
        self._sizes = {}
        self._lock = Lock()

    @classmethod
    def from_path(cls, path, *, index=0):
        return cls(Path(path).read_bytes(), index=index)

    @classmethod
    def bundled_wingdings(cls):
        """Load the prebuilt Unicode Wingdings fallback; selection stays explicit."""
        return cls(files("pillow_wmf").joinpath("fonts", "PillowWMFWingdingsFallback.ttf").read_bytes())

    @classmethod
    def bundled_symbol(cls):
        """Wine's unmodified Symbol face, retaining its legacy symbol cmap."""
        face = cls(files("pillow_wmf").joinpath("fonts", "symbol", "symbol.ttf").read_bytes())
        face.cmap = {0xF000 | byte: face.cmap[0xF000 | byte] for byte in WINDOWS_SYMBOL_BYTES}
        return face

    @classmethod
    def bundled_sans(cls):
        """The unmodified Liberation Sans, metric-compatible with Arial."""
        return cls(files("pillow_wmf").joinpath("fonts", "liberation", "LiberationSans-Regular.ttf").read_bytes())

    def realize(self, request, scale, *, missing_glyph="notdef", advanced=False, aspect=1):
        """Classic compatible-mode realization; natural width follows height.

        In GM_ADVANCED the world transform stretches the glyphs: a natural
        width follows the horizontal scale and the height the vertical one,
        the width also multiplied by ``aspect`` (a metafile text record's
        font transform).
        """
        sx, sy = scale
        height = abs(request.height) * sy if request.height else default_em_height(0, sy) * abs(sy)
        device_scale = 1
        if request.height > 0:
            # Cell-to-em conversion retains a fractional size for metrics;
            # the outline grid is realized separately at integer ppem.
            fitted = self._em_for_cell(height)
            if fitted is not None:
                device_scale = Fraction(fitted * (self.ascent + self.descent), self.units_per_em) / height
                height = fitted
            else:
                height *= Fraction(self.units_per_em, self.ascent + self.descent)
                height = Fraction(int(height * 65536), 65536)
        if self.average_width <= 0 or not advanced and self.ignores_width(request, scale):
            request = replace(request, width=0)
        width = (
            abs(request.width) * sx * Fraction(self.units_per_em, self.average_width) * device_scale
            if request.width
            else None
        )
        if advanced and not request.width and (abs(sx) != abs(sy) or aspect != 1):
            width = height * Fraction(abs(sx)) / Fraction(abs(sy)) * Fraction(aspect)
        return self.at_size(
            height,
            width=width,
            quality=request.quality,
            missing_glyph=missing_glyph,
            escapement=request.escapement,
            synthetic_bold=simulates_bold(self.weight, request.weight),
            synthetic_italic=bool(request.italic) and not self.italic,
            underline=bool(request.underline),
            strikeout=bool(request.strikeout),
        )

    def ignores_width(self, request, scale) -> bool:
        """Whether GM_COMPATIBLE drops the requested width and lets it follow the height.

        It does where the average character, as wide as the height makes it,
        rounds to no device pixels, or is 256 times narrower than requested, or more.
        Both graphics modes drop it where the average width is not positive; see ``FontFace``.
        """
        sx, sy = scale
        height = abs(request.height or default_em_height(0, sy))
        units = self.ascent + self.descent if request.height > 0 else self.units_per_em
        natural = rounded(Fraction(height) * abs(Fraction(sy)) * self.average_width / units)
        return natural < 1 or natural <= rounded(abs(Fraction(sx) * request.width)) // 256

    def _scan_masks(self, size, width, quality, escapement, bold, italic, *, stretched=False):
        if escapement or (not stretched and (quality != 3 or self.hinted)):
            return None
        from .text_transform import TransformedFont  # noqa: PLC0415 - text_transform builds on this module

        return TransformedFont(
            self.data,
            self.index,
            # An isotropic scale realizes both axes at the whole-pixel em.
            (
                Fraction(width)
                * (whole_em(size, self.units_per_em) / Fraction(size) if width == size else 1)
                / self.units_per_em,
                0,
                0,
                -Fraction(whole_em(size, self.units_per_em)) / self.units_per_em,
            ),
            self.units_per_em,
            self.ascent,
            self.descent,
            self.design_advances,
            quality=3,
            oblique=italic,
            embolden=bold,
            composites=self.composites,
        )

    def _outlines(self, size, width, quality, escapement, bold, italic, blank, *, forced=False):
        """The font as filled outlines, at sizes where GDI makes no glyph bitmaps, or ``forced``; otherwise None.

        Upright ClearType in simulated bold and italic comes from it too, as bitmaps: the driver slants the outline
        through its matrix, as it turns one, and smears the samples as upright (see ``sampled_bold``)."""
        from .text_transform import TransformedFont, device_box, fills_outlines  # noqa: PLC0415 - as _scan_masks

        sine, cosine = glyph_rotation(escapement)
        across, down = Fraction(width) / self.units_per_em, Fraction(size) / self.units_per_em
        matrix = (across, 0, 0, -down)
        if escapement:
            sine, cosine = Fraction(sine), Fraction(cosine)
            matrix = (cosine * across, -sine * down, -sine * across, -cosine * down)
        outlined = forced or fills_outlines(device_box(self.bounds, matrix), quality)
        if not outlined and not (bold and italic and quality not in (3, 4) and not escapement and not self.hinted):
            return None
        return TransformedFont(
            self.data,
            self.index,
            matrix,
            self.units_per_em,
            self.ascent,
            self.descent,
            self.design_advances,
            quality=quality,
            ink_spans=self.ink_spans,
            oblique=italic,
            embolden=bold,
            blank=blank,
            bounds=self.bounds,
            outlined=outlined,
            composites=self.composites,
            cleartype_rows=self.cleartype_rows(
                whole_em(size, self.units_per_em),
                square=whole_em(width, self.units_per_em) == whole_em(size, self.units_per_em),
            ),
        )

    def _path_outlines(self, size, width, escapement, bold, italic, blank, outlines):
        """The font whose outlines text adds to a path: the same scaler as its glyphs'."""
        if outlines is not None:
            return outlines
        from .text_transform import TransformedFont  # noqa: PLC0415 - as _scan_masks

        whole = whole_em(size, self.units_per_em)
        across = Fraction(width) * (whole / Fraction(size) if width == size else 1) / self.units_per_em
        down = Fraction(whole or size) / self.units_per_em
        matrix = (across, 0, 0, -down)
        if escapement:
            sine, cosine = (Fraction(value) for value in glyph_rotation(escapement))
            across, down = Fraction(width) / self.units_per_em, Fraction(size) / self.units_per_em
            matrix = (cosine * across, -sine * down, -sine * across, -cosine * down)
        return TransformedFont(
            self.data,
            self.index,
            matrix,
            self.units_per_em,
            self.ascent,
            self.descent,
            self.design_advances,
            oblique=italic,
            embolden=bold,
            blank=blank,
            composites=self.composites,
        )

    def strike(self, matrix, *, quality, italic, bold=False) -> Strike | None:
        """The strike drawn through ``matrix``, a notional-to-device matrix as ``TransformedFont`` has it, where it
        turns glyphs by quarter turns at most without reflecting them, and text is NONANTIALIASED without simulated
        italic; see ``strikes``. Otherwise, or without one, None.

        The em is in whole pixels each way: a font scaled a little unequally,
        as a metafile's text records may scale it, still draws the strike of
        the em both round to. Simulated ``bold`` looks the strike up at the em
        it leaves (see ``strikes``).
        """
        if not self.strike_sizes or quality != 3 or italic:
            return None
        a, b, c, d = (Fraction(value) for value in matrix)
        if (a or d) and (b or c) or a * d - b * c >= 0:
            return None
        units = self.units_per_em
        across, down = whole_em(abs(a or c) * units, units), whole_em(abs(b or d) * units, units)
        reach = (1, 0)
        if bold:
            if (ems := strike_em(matrix, units, embolden=True)) is None:
                return None
            across, down = ems
            reach = bold_reach(matrix, units)
        source = (across, down) if (across, down) in self.strike_sizes else self.lent_sizes.get((across, down))
        if source not in self.strike_sizes:
            return None
        scale = (Fraction(across, source[0]), Fraction(down, source[1]))
        unit = tuple((value > 0) - (value < 0) for value in (a, b, c, d))
        vertical = self._per_unit(down)
        cell = self.device_metrics.get(down, (rounded(self.ascent * vertical), -rounded(self.descent * vertical)))
        return Strike(
            self.data,
            self.index,
            self.strike_sizes[source],
            scale=scale,
            unit=unit,
            cell=(cell[0], -cell[1]),
            reach=reach,
        )

    def _per_unit(self, pixels) -> Fraction:
        """Pixels per design unit as the font driver holds them, in 16.16."""
        return Fraction(round(Fraction(pixels) * 65536 / self.units_per_em), 65536)

    def _scales(self, size, width) -> tuple[Fraction, Fraction]:
        """Pixels per design unit across and down, for an em of ``width`` by ``size`` pixels.

        For a font with a VDMX table the driver makes the em a whole number of
        pixels high and keeps the proportions. But scales so close that the
        average character is as wide with either become equal.
        """
        down = self._per_unit(size)
        across = down if width is None else self._per_unit(width)
        if not self.rounds_scales:
            return across, down
        whole = self._per_unit(whole_em(size, self.units_per_em))
        if across == down or not whole or not rounded((across - whole) * self.average_width):
            return whole, whole
        return Fraction(round(across * whole / down * 65536), 65536), whole

    def _em_for_cell(self, height):
        """Use the first exact VDMX cell, or the entry before an overshoot.

        Device heights can repeat or even decrease as hinting changes. Search
        in ppem order, rather than sorting by cell height or interpolating.
        Outside the table's coverage, retain ordinary outline scaling.
        """
        previous = None
        for em, (ascent, bottom) in self.device_metrics.items():
            cell = ascent - bottom
            if cell == height:
                return em
            if cell > height:
                return previous
            previous = em
        return None

    def at_size(
        self,
        size,
        *,
        width=None,
        quality=3,
        missing_glyph="notdef",
        escapement=0,
        synthetic_bold=False,
        synthetic_italic=False,
        underline=False,
        strikeout=False,
    ):
        # Draft/proof affect legacy bitmap strike selection. For the static
        # TrueType outlines supported here, they share default smoothing.
        # Keep the requested value in the realized font and its cache key.
        if quality not in range(256):
            raise ValueError("Font quality is a byte")
        if quality > 6:
            quality = 0  # Undefined qualities render as DEFAULT_QUALITY.
        if missing_glyph not in ("error", "notdef"):
            raise ValueError("Missing-glyph policy must be 'error' or 'notdef'")
        if size <= 0:
            raise ValueError("Font pixel size must be positive")
        across = size if width is None else width
        (across, _, _, down), enlargement, blank = driver_matrix(
            (Fraction(across) / self.units_per_em, 0, 0, -Fraction(size) / self.units_per_em), self.units_per_em
        )
        if enlargement != 1:
            size, width = -down * self.units_per_em, None if width is None else across * self.units_per_em
        if quality == 4 and not self.smoothed_in_gray(whole_em(size, self.units_per_em)):
            quality = 3
        across, down = self._scales(size, width)
        stretched = across != down
        mask_width = across * self.units_per_em if stretched else whole_em(size, self.units_per_em)
        width = size if width is None else width
        escapement %= 3600
        key = (
            size,
            width,
            mask_width,
            quality,
            missing_glyph,
            escapement,
            synthetic_bold,
            synthetic_italic,
            underline,
            strikeout,
        )
        with self._lock:
            if key in self._sizes:
                # Least recently used: a hit moves the size to the end of eviction.
                self._sizes[key] = self._sizes.pop(key)
            else:
                # Bound the cache independently of the number of WMF font objects.
                if len(self._sizes) >= 32:
                    self._sizes.pop(next(iter(self._sizes)))
                outlines = self._outlines(size, width, quality, escapement, synthetic_bold, synthetic_italic, blank)
                if outlines is None and max(mask_width, whole_em(size, self.units_per_em)) > MOST_PIXELS_PER_EM:
                    # Bitmaps at an em FreeType holds no size for: Windows drew a face whose box has no height
                    # there as it drew one whose box holds its glyphs, which fills their outlines.
                    outlines = self._outlines(
                        size, width, quality, escapement, synthetic_bold, synthetic_italic, blank, forced=True
                    )
                try:
                    answered = self.answered(stretched=stretched)
                    with _FREETYPE:
                        font = (
                            _Face.outlines(self.data, index=self.index)
                            if answered is None
                            else _Face.outlines(answered)
                        )
                    # Glyph IDs come from the selected cmap; FreeType only rasterizes.
                    if outlines is None:
                        font.set_char_size(
                            max(1, int(mask_width * 64)), max(1, whole_em(size, self.units_per_em) * 64), 72, 72
                        )
                except ft.FT_Exception as error:
                    raise UnsupportedOperation(
                        f"Cannot realize font {self.family!r} at {size} pixels: {error}"
                    ) from error

                # The scaler holds the vertical pixels per design unit in 16.16.
                vertical = Fraction(round(Fraction(size) * 65536 / self.units_per_em), 65536)

                def metric(units):
                    return rounded(units * vertical)

                ascent, bottom = self.device_metrics.get(
                    whole_em(size, self.units_per_em), (metric(self.ascent), -metric(self.descent))
                )
                background_cell = ascent, -bottom
                if escapement % 1800:
                    # General transforms bound the font's ink with an em/64
                    # safety margin. Quarter turns retain the Windows cell;
                    # oblique transforms use the font-wide outline bounding box.
                    cell = self.outline_cell if escapement % 900 else (self.ascent, self.descent)
                    margin = self.units_per_em // 64
                    background_cell = tuple(
                        ceil(Fraction(fixed(float32((units + margin) * float32(size / self.units_per_em))), 16))
                        for units in cell
                    )
                alignment_cell = None
                if escapement % 1800 == 900:
                    # A quarter turn is a general transform to the driver: it
                    # widens the cell by 1/64 em each way, rounded out to pixels.
                    scale = float32(float32(float(size) / self.units_per_em) * 16)
                    alignment_cell = tuple(
                        (int(float32(float32(units + (self.units_per_em >> 6)) * scale) + 0.5) + 15) >> 4
                        for units in (self.ascent, self.descent)
                    )
                ink_window = None
                if not escapement and not synthetic_italic and self.truetype:
                    # The driver sizes the bitmap from head's box in 28.4 pixels, with two columns more on the left
                    # and one on the right; a glyph reaching more than a quarter of it, or 10 pixels, past is lost.
                    left, right = (
                        rounded(Fraction(units * mask_width * 16, self.units_per_em)) for units in self.bounds[::2]
                    )
                    start, end = (left >> 4) - 2, ((right + 15) >> 4) + 1
                    span = (
                        end
                        - start
                        + ((max(0, 2 * whole_em(size, self.units_per_em) - 1) // 100 + 1) if synthetic_bold else 0)
                    )
                    ink_window = start, end, max(10, ((span + 7) & ~7) >> 2)
                self._sizes[key] = RasterFont(
                    font,
                    ascent,
                    -bottom,
                    self.hinted,
                    self.design_advances,
                    float32(width / self.units_per_em),
                    quality,
                    self.break_character,
                    self.cmap,
                    self.symbol,
                    missing_glyph,
                    em_width=width,
                    advance_fixed=across,
                    scaled_widths=self.scaled_widths if self.hinted and self.outline_table == "glyf" else None,
                    square_em=0 if stretched else whole_em(size, self.units_per_em),
                    pixels_per_em=whole_em(size, self.units_per_em),
                    # A font scaled a little unequally, as a metafile's text may be, has the strike's em too.
                    cleartype_rows=self.cleartype_rows(
                        whole_em(size, self.units_per_em),
                        square=whole_em(mask_width, self.units_per_em) == whole_em(size, self.units_per_em),
                    ),
                    escapement=escapement,
                    background_cell=background_cell,
                    alignment_cell=alignment_cell,
                    synthetic_bold=synthetic_bold,
                    synthetic_italic=synthetic_italic,
                    scan_masks=self._scan_masks(size, width, quality, escapement, synthetic_bold, synthetic_italic),
                    plain_masks=self._scan_masks(
                        size, width, quality, escapement, synthetic_bold, synthetic_italic, stretched=True
                    )
                    if stretched and answered is not None
                    else None,
                    plain_scale=tuple(
                        64 * float(pixels) / self.units_per_em
                        for pixels in (
                            font.size.x_ppem if stretched and self.scaled_widths.whole_pixels else mask_width,
                            whole_em(size, self.units_per_em),
                        )
                    ),
                    blank=blank,
                    composites=self.composites,
                    strike=None
                    if escapement or outlines is not None
                    else self.strike(
                        (Fraction(width) / self.units_per_em, 0, 0, -Fraction(size) / self.units_per_em),
                        quality=quality,
                        italic=synthetic_italic,
                        bold=synthetic_bold,
                    ),
                    outlines=outlines,
                    ink_window=ink_window,
                    overflowing=self.overflowing,
                    path_outlines=self._path_outlines(
                        size, width, escapement, synthetic_bold, synthetic_italic, blank, outlines
                    ),
                    decorations=tuple(
                        (
                            rounded(position * size / self.units_per_em),
                            # Axis-aligned rules have a one-pixel minimum. An
                            # oblique rule is a filled contour: a thickness that
                            # realizes to zero remains degenerate and paints nothing.
                            max(int(escapement % 900 == 0), rounded(thickness * size / self.units_per_em)),
                        )
                        for enabled, (position, thickness) in (
                            (underline, self.underline_metrics),
                            (strikeout, self.strikeout_metrics),
                        )
                        if enabled
                    ),
                )
            return self._sizes[key]
