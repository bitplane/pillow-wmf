"""A face's outlines through a matrix, as GDI and GDI+ both scale and scan them."""

from dataclasses import dataclass, field
from fractions import Fraction
from threading import Lock

import freetype as ft

from .binary import ResourceLimitError
from .components import UNROUNDED, offset_grids, scaled_offsets
from .embolden import embolden
from .freetype_face import FREETYPE, Face, UnrealizedFont, draws_stubs
from .glyph import Glyph
from .outline_scan import (
    flatten,
    offset_contours,
    raw_contours,
    scan_outline,
    sign,
    spread,
)


@dataclass
class OutlineFont:
    """A face's outlines through a matrix from notional units to the device, and the scan of them.

    ``matrix`` is (a, b, c, d): a notional point (u, v), y up, lands at
    device (a u + b v, c u + d v), y down, in pixels. GDI and GDI+ differ in
    how they scale the outline and embolden it, which subclasses answer.
    """

    data: bytes
    index: int
    matrix: tuple
    units_per_em: int
    # Simulated styles: italic shears the notional outline, bold widens the ink.
    oblique: bool = field(default=False, kw_only=True)
    embolden: bool = field(default=False, kw_only=True)
    # Where the components of composite glyphs go, for a TrueType face that has any.
    composites: object = field(default=None, kw_only=True)
    _lock: Lock = field(default_factory=Lock, repr=False, compare=False, kw_only=True)
    _face: object = field(default=None, repr=False, kw_only=True)

    # What GDI and GDI+ answer differently

    def _scaler(self):
        """The ``font_scaler`` for the outline's points; None where there is nothing to draw."""
        raise NotImplementedError

    def _smeared(self) -> bool:
        """Whether simulated bold widens the finished bitmap instead of the outline."""
        raise NotImplementedError

    def _strength(self) -> int:
        """The whole pixels simulated bold adds vertically; it adds one more horizontally."""
        raise NotImplementedError

    def _grid_fitted(self) -> bool:
        """Whether simulated bold puts the odd pixel of its strength on the right and top."""
        raise NotImplementedError

    def _cleartype(self) -> bool:
        """Whether the glyphs are smoothed with ClearType."""
        raise NotImplementedError

    def _cropped(self, pixels):
        """The pixels of a scanned glyph that are kept: all of them."""
        return pixels

    # Outlines

    def _ft_face(self):
        if self._face is None:
            with FREETYPE:
                self._face = Face.outlines(self.data, index=self.index)
        return self._face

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
        raw = raw_contours(outline, 64 if arcs else 8)
        stage = offset_contours(raw, scale, self._component_offsets(index, scale))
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
        flat = map(flatten, mapped)
        return index, [contour for contour in flat if contour is not None], closed

    def _component_offsets(self, index, scale):
        """For each contour of a composite glyph, its component's offset in font units and as the scaler places it;
        None for a simple glyph."""
        if self.composites is None:
            return None
        # Outlines in font units have no grid.
        grids = (UNROUNDED, UNROUNDED)
        if scale.fitted:
            grids = offset_grids(scale.turn, cleartype=self._cleartype())
        return self.composites.contour_offsets(index, scaled_offsets(scale.scale, grids=grids))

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
        pixels = scan_outline(
            contours, closed=closed, dropout=scale.pixels_per_em <= 32, stubs=draws_stubs(self.data, self.index)
        )
        if self._smeared():
            strength = self._strength()
            pixels = spread(pixels, (sign(wa), sign(wc)), strength + 1)
            pixels = spread(pixels, (sign(wb), sign(wd)), strength)
        return self._mask(self._cropped(pixels), index, max_pixels)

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
