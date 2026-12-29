"""Glyph masks and strokes, and the base and glyph cache of the realized fonts that draw them."""

from dataclasses import dataclass, field, replace
from fractions import Fraction
from itertools import pairwise
from math import ceil, floor

from .binary import ResourceLimitError
from .smoothing import CLEARTYPE_SAMPLES


class PendingMask:
    """The size, bearing and pixels of a glyph, drawn when they are first asked for: much text is only measured.

    They are at most ``most`` pixels, and drawing them takes ``held`` bytes until then.
    """

    def __init__(self, draw, most, held=0):
        self._draw, self._drawn, self.most, self.held = draw, None, most, held

    def drawn(self):
        # Two threads can draw it at once, and make the same.
        if (draw := self._draw) is not None:
            self._drawn = draw()
            self._draw = None
        return self._drawn


_MASK = "size", "bearing", "pixels"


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
    # Where the driver's bitmap ends, past the last pixel column its outline's points reach, without ClearType; 0 where
    # that is no further than the ink.
    reach: int = 0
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
    # The pixels that a linked font's glyph was moved down by, to where the font's cell begins.
    dropped: int = 0
    # The pixels that a linked font's cell reaches above and below the font's own.
    growth: tuple[int, int] = (0, 0)

    @classmethod
    def pending(cls, mask: PendingMask, **fields):
        """A glyph with a mask that isn't drawn yet."""
        glyph = cls((0, 0), (0, 0), b"", **fields)
        for name in _MASK:
            del glyph.__dict__[name]
        glyph.__dict__["_mask"] = mask
        return glyph

    def __getattr__(self, name):
        mask = self.__dict__.get("_mask")
        if name not in _MASK or mask is None:
            raise AttributeError(name)
        self.__dict__.update(zip(_MASK, mask.drawn(), strict=True))
        return self.__dict__[name]

    def changed(self, **changes):
        """As ``dataclasses.replace``, but a mask that isn't drawn yet stays so."""
        if "size" in self.__dict__:
            return replace(self, **changes)
        glyph = object.__new__(type(self))
        glyph.__dict__.update(self.__dict__ | changes)
        return glyph

    def lowered(self, down):
        """The glyph moved down by whole pixels."""
        if not down:
            return self
        left, top = self.bearing
        outline = self.outline and tuple([(x, y + 16 * down) for x, y in polygon] for polygon in self.outline)
        return replace(self, bearing=(left, top + down), outline=outline, dropped=self.dropped + down)

    def fits(self, max_pixels) -> bool:
        """Whether the mask has at most so many pixels."""
        mask = self.__dict__.get("_mask")
        if self.outline is not None or mask is not None and mask.most <= max_pixels:
            return True
        return self.size[0] * self.size[1] <= max_pixels

    @property
    def cost(self) -> int:
        """Roughly the bytes held for drawing."""
        mask = self.__dict__.get("_mask")
        if mask is not None:
            return mask.most * self.channels + mask.held
        return len(self.pixels) + 64 * sum(map(len, self.outline or ()))

    def reflected(self, across, down):
        """The glyph reflected about its origin along either axis.

        The scan rules are not symmetric, so a glyph they drew is drawn anew.
        """
        path_source = self.path_source and self.path_source.reflected(across, down)
        if self.source is not None:
            drawn = self.source.reflected(across, down).glyph(self.index, 4 * self.size[0] * self.size[1] + 1024)
            glyph = replace(
                self,
                size=drawn.size,
                bearing=drawn.bearing,
                pixels=drawn.pixels,
                outline=drawn.outline,
                source=None,
                path_source=path_source,
                dropped=0,
            )
            return glyph.lowered(-self.dropped if down else self.dropped)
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
        dropped = -self.dropped if down else self.dropped
        changes = {"bearing": (left, top), "outline": outline, "path_source": path_source, "dropped": dropped}
        return replace(self, pixels=b"".join(rows), **changes)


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


class RealizedFont:
    """A face at a size: an outline ``RasterFont``, or a raster or vector strike. Layout asks all of them for these,
    which only some have."""

    # The ascent and descent that place the baseline, where they are not the cell's.
    alignment_cell = None
    # A vector font's opaque cell above and below the baseline; None uses its metrics.
    opaque_cell = None
    # A vector font's design-to-device matrix, where its glyphs turn or shear.
    matrix = None
    # A GM_ADVANCED vector run's logical-to-device matrix, and its world-to-device ``(m11, m12, m21, m22)``.
    placement = transform = None
    # Whether glyphs advance by fractional 28.4 widths: a turned vector run.
    fractional_advances = False
    # Whether an opaque run reaches past its end by its glyphs' ink overflow: simulated bold vector text.
    bold_overflow = False
    # A strike's simulated bold; an outline font's is ``RasterFont.synthetic_bold``.
    bold = False
    # The transformed font that draws the glyphs of an outline font too large for bitmaps.
    outlines = None

    def breaks(self, character):
        """Whether justification widens a character."""
        return ord(character) == self.break_character

    @property
    def background_cell(self):
        """The ascent and descent of the opaque background of each glyph that is lifted by itself."""
        return self.opaque_cell or (self.ascent, self.descent)


GLYPH_CACHE_BYTES = 4 << 20


def cleartype_end(right, samples=CLEARTYPE_SAMPLES) -> int:
    """The pixel after the last that ClearType samples cover of ink ending ``right`` pixels from the origin.

    GDI samples ClearType ink CLEARTYPE_SAMPLES times a pixel across, at the
    samples' centres (see ``smoothing``), so ink that passes a pixel's edge by less than half a sample covers nothing there. The
    ink ends at its outline's control box, curves' off-curve points included,
    however its end is shaped. Down the page GDI takes another number of ``samples``.
    """
    # The last sample whose centre lies inside the ink.
    last = ceil(right * samples - Fraction(1, 2)) - 1
    return last // samples + 1


def cleartype_start(left, samples=CLEARTYPE_SAMPLES) -> int:
    """The first pixel that ClearType samples cover of ink starting ``left`` pixels from the origin; see ``cleartype_end``."""
    # The first sample whose centre lies inside the ink.
    first = floor(left * samples - Fraction(1, 2)) + 1
    return first // samples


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


def pixel_mask(pixels, index, max_pixels) -> Glyph:
    """The unsmoothed glyph that covers a set of pixels, (x, y) from its origin, without an advance."""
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
