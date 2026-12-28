"""A face's outlines through a matrix, as GDI and GDI+ both scale and scan them."""

from dataclasses import dataclass, field
from fractions import Fraction
from threading import RLock

import freetype as ft

from .binary import ResourceLimitError
from .components import UNROUNDED, offset_grids, scaled_offsets
from .embolden import embolden, turned_contours
from .freetype_face import FREETYPE, Face, UnrealizedFont, design_contours, dropout_control
from .glyph import Glyph, pixel_mask
from .numeric import half_away
from .outline_scan import (
    offset_contours,
    scan_contours,
    scan_outline,
    sign,
    spread,
)
from .postscript_scan import ScanRules


def _mirror(stage, parts, scale, offsets) -> None:
    """Put the points of mirrored parts where ``mirrored_place`` has them."""
    for number, (part, points) in parts.items():
        if part.mirrored:
            left = offsets[number][2]
            places = (part.mirrored_place(*scale.scale(*point)) + left for point in points)
            stage[number] = [(x, y, on) for x, (_, y, on) in zip(places, stage[number], strict=True)]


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
    # Whether the outlines are PostScript ones, whose contours are anticlockwise outside.
    postscript: bool = field(default=False, kw_only=True)
    # The glyphs that lie on their side, for a vertical face; see ``vertical_face``.
    turned: object = field(default=None, kw_only=True)
    # One FreeType face has one glyph slot: it is loaded and read under the lock, which a caller may hold already.
    # Copies made with dataclasses.replace share the face and the lock.
    _lock: RLock = field(default_factory=RLock, repr=False, compare=False, kw_only=True)
    _face: object = field(default=None, repr=False, kw_only=True)

    # The lines that a cubic arc becomes for the scan.
    pieces = 8

    # What GDI and GDI+ answer differently

    def _scaler(self):
        """The ``font_scaler`` for the outline's points; None where there is nothing to draw."""
        raise NotImplementedError

    def _offset_grids(self, turn) -> tuple[int, int]:
        """What the offsets of a glyph's parts are rounded to."""
        return offset_grids(turn, cleartype=self._cleartype())

    def _glyph_scaler(self, index):
        """The scaler for the points of one glyph."""
        scale = self._scaler()
        return scale.sideways() if scale is not None and self._sideways(index) else scale

    def _sideways(self, index) -> bool:
        return self.turned is not None and index in self.turned

    def _glyph_matrix(self, index):
        """The matrix that one glyph's own axes go through."""
        return self.turned.matrix(self.matrix) if self._sideways(index) else self.matrix

    def _dropout_control(self, index) -> dict[str, bool]:
        """What the font's programs ask for one glyph; PostScript outlines always have dropout control."""
        if self.postscript:
            return {"postscript": self._scan_rules(index), "touched": self._touched()}
        a, b, c, d = self._glyph_matrix(index)
        scale = self._glyph_scaler(index)
        # A simulated italic counts as both.
        rotated = self.oblique or bool((a or d) and (b or c))
        return dropout_control(
            self.data,
            self.index,
            index,
            scale.pixels_across,
            scale.pixels_per_em,
            rotated=rotated,
            stretched=self.oblique or not (a == -d > 0 and not b and not c),
            sized=self._grid_fitted(),
        )

    def _scan_rules(self, index) -> ScanRules:
        """How a glyph with PostScript outlines is scanned."""
        raise NotImplementedError

    def _touched(self) -> bool:
        """Whether glyphs cover all that their outlines touch."""
        return False

    def _shift(self, index) -> tuple:
        """Where the outline of a glyph on its side starts from the origin, in device pixels."""
        raise NotImplementedError

    def _smeared(self) -> bool:
        """Whether simulated bold widens the finished bitmap instead of the outline."""
        raise NotImplementedError

    def _strength(self) -> int:
        """The whole pixels simulated bold adds vertically; it adds one more horizontally."""
        raise NotImplementedError

    def _grid_fitted(self) -> bool:
        """Whether instructions see the size on the device. Simulated bold then puts the odd pixel of its strength on the
        right and top."""
        raise NotImplementedError

    def _cleartype(self) -> bool:
        """Whether the glyphs are smoothed with ClearType."""
        raise NotImplementedError

    def _bolder(self, contours):
        """An outline in simulated bold, between the two steps of its scaling.

        The strength is 20 per mille of the em on both axes: the horizontal one keeps a minimum pixel, the vertical
        one does not.
        """
        strength = self._strength()
        turned = turned_contours(contours)
        return embolden(contours, strength + 1, max(0, strength), grid_fitted=self._grid_fitted(), turned=turned)

    def _smears(self, index) -> list:
        """The ways that simulated bold smears a finished bitmap, as (x, y) signs, each with its pixels."""
        if not self._smeared():
            return []
        a, b, c, d = map(sign, self._glyph_matrix(index))
        strength = self._strength()
        return [(way, pixels) for way, pixels in (((a, c), strength + 1), ((b, d), strength)) if pixels > 0]

    def _finished(self, pixels, index):
        """The pixels a scanned glyph is drawn with, more of them where simulated bold widens the bitmap."""
        for way, distance in self._smears(index):
            pixels = spread(pixels, way, distance)
        return pixels

    def _instructed(self, index, scale, contours):
        """An outline as the font's instructions fit it, between the two steps of its scaling."""
        return contours

    def _turned_origin(self, index, scale) -> int:
        """Where a glyph's origin is across its scaled outline, if they are turned before the glyph moves there."""
        return 0

    # Outlines

    def _ft_face(self):
        if self._face is None:
            with FREETYPE:
                self._face = Face.outlines(self.data, index=self.index)
        return self._face

    def _loaded_outline(self, index):
        """The glyph drawn, and its outline in font units, which the face holds until it loads another."""
        face = self._ft_face()
        # The copy of a font that ClearType uses may have more glyphs than the font.
        if not 0 <= index < (self.composites.count if self.composites else face.num_glyphs):
            index = 0
        try:
            face.load_glyph(index, ft.FT_LOAD_NO_SCALE | ft.FT_LOAD_NO_BITMAP)
        except ft.FT_Exception as error:
            raise UnrealizedFont(f"Glyph {index} has no outline: {error}") from error
        return index, face.glyph.outline

    def _device_contours(self, index, *, arcs=False, bold=None):
        """The glyph drawn, its contours of (point, on-curve) pairs in 26.6 device units, and whether they keep
        the font's orientation. With ``arcs`` they are to be filled as an outline, not scanned. ``bold`` says whether
        simulated bold moves the points, which it does unless it widens the bitmap.
        """
        with self._lock:
            index, outline = self._loaded_outline(index)
            scale = self._glyph_scaler(index)
            if scale is None or not outline.n_contours:
                return index, [], True
            offsets = self._component_offsets(index, scale)
            raw, parts = design_contours(self._ft_face(), index, self.composites, offsets, 64 if arcs else self.pieces)
        stage = offset_contours(raw, scale, offsets)
        if scale.fitted and not arcs:
            _mirror(stage, parts, scale, offsets)
        if not arcs:
            stage = self._instructed(index, scale, stage)
        if bold is None:
            # A glyph filled as an outline has no bitmap to embolden.
            bold = self.embolden and (arcs or not self._smeared())
        if bold:
            stage = self._bolder(stage)
        if origin := self._turned_origin(index, scale):
            left, top = scale.place(origin, 0)
            mapped = [[scale.place(x + origin, y) + (on,) for x, y, on in contour] for contour in stage]
            mapped = [[((x - left, y - top), on) for x, y, on in contour] for contour in mapped]
        else:
            mapped = [[(scale.place(x, y), on) for x, y, on in contour] for contour in stage]
        if self._sideways(index):
            right, down = (half_away(64 * Fraction(pixels)) for pixels in self._shift(index))
            mapped = [[((x + right, y + down), on) for (x, y), on in contour] for contour in mapped]
        return index, mapped, self._closed()

    def _closed(self) -> bool:
        """Whether outlines keep the font's orientation on the device, which a mirroring matrix reverses."""
        a, b, c, d = (Fraction(value) for value in self.matrix)
        return a * d - b * c < 0

    def _scan_contours(self, index, rows=None, *, gray=False):
        """What ``_device_contours`` gives, with the contours as ``scan_contours`` has them."""
        index, contours, closed = self._device_contours(index)
        return index, scan_contours(contours, rows, gray=gray), closed

    def _component_offsets(self, index, scale):
        """For each contour of a composite glyph, its component's offset in font units and as the scaler places it;
        None for a simple glyph."""
        if self.composites is None:
            return None
        # Outlines in font units have no grid.
        grids = (UNROUNDED, UNROUNDED)
        if scale.fitted:
            grids = self._offset_grids(scale.turn)
        return self.composites.contour_offsets(index, scaled_offsets(scale.scale, grids=grids))

    def _scan(self, index, max_pixels):
        """A monochrome mask by the native TrueType scan rules; see ``scan_outline``."""
        index, contours, closed = self._scan_contours(index)
        if not contours:
            return Glyph((0, 0), (0, 0), b"", 0, index, 1)
        xs, ys = ([point[axis] for contour in contours for point in contour] for axis in (0, 1))
        if (max(xs) - min(xs)) * (max(ys) - min(ys)) > max_pixels << 12:
            # The scan holds every pixel the glyph covers.
            raise ResourceLimitError("Glyph pixel limit exceeded")
        scale = self._glyph_scaler(index)
        if scale.diagonal and not self.postscript:
            contours = contours.moved(1)
        control = self._dropout_control(index)
        room = tuple(map(sum, zip(*(step for step, _ in self._smears(index)), strict=True))) or (0, 0)
        pixels = scan_outline(contours, closed=closed, oriented=not self.postscript, room=room, **control)
        return pixel_mask(self._finished(pixels, index), index, max_pixels)
