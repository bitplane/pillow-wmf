"""Where the TrueType scaler places the components of composite glyphs.

A composite glyph places each of its components by an offset, or by matching a
point of the component to one of the glyph. FreeType adds an offset in the
units it loads the glyph in, and rounds it to whole pixels only for hinted
glyphs, and then only down the em. GDI's scaler scales the offset to the grid
that instructions see and, where the component asks for it with
ROUND_XY_TO_GRID, rounds it to whole pixels there, with or without
instructions. A matched point moves its component as far as the point it is
matched to moved.

``Composites`` reads the components; ``contour_shifts`` says how far each
contour of a glyph that FreeType assembled lies from where GDI puts it.
"""

import struct
from collections.abc import Callable
from dataclasses import dataclass

from .font_scaler import _fix_mul

ARGS_ARE_WORDS, ARGS_ARE_XY, ROUND_XY = 0x1, 0x2, 0x4
SCALE, MORE, TWO_SCALES, MATRIX = 0x8, 0x20, 0x40, 0x80
SCALED_OFFSET = 0x800
# Deeper composites than FreeType loads.
DEPTH = 32

type Shift = tuple[int, int]


@dataclass(frozen=True)
class Component:
    glyph: int
    flags: int
    # An offset in font units, or the glyph's point and the component's point that are matched.
    arguments: tuple[int, int]
    # The 2 by 2 transform in 16.16, (xx, yx, xy, yy) in the order of the file; None without one.
    transform: tuple[int, int, int, int] | None

    def offset(self) -> tuple[int, int]:
        """The offset in font units as FreeType applies it: scaled by the transform's axes if the component says so."""
        x, y = self.arguments
        if self.transform is not None and self.flags & SCALED_OFFSET:
            xx, yx, xy, yy = self.transform
            x, y = _fix_mul(x, _hypotenuse(xx, xy)), _fix_mul(y, _hypotenuse(yy, yx))
        return x, y


def _hypotenuse(a, b) -> int:
    from math import isqrt  # noqa: PLC0415 - only scaled offsets need it

    return isqrt(a * a + b * b)


def _components(data: bytes) -> tuple[Component, ...]:
    """The components of a composite glyph's data; none for a simple glyph or damaged data."""
    if len(data) < 10 or struct.unpack_from(">h", data)[0] >= 0:
        return ()
    components, at, flags = [], 10, MORE
    try:
        while flags & MORE:
            flags, glyph = struct.unpack_from(">HH", data, at)
            at += 4
            xy = flags & ARGS_ARE_XY
            if flags & ARGS_ARE_WORDS:
                arguments = struct.unpack_from(">hh" if xy else ">HH", data, at)
                at += 4
            else:
                arguments = struct.unpack_from(">bb" if xy else ">BB", data, at)
                at += 2
            transform = None
            if flags & SCALE:
                (scale,) = struct.unpack_from(">h", data, at)
                transform, at = (scale * 4, 0, 0, scale * 4), at + 2
            elif flags & TWO_SCALES:
                across, down = struct.unpack_from(">hh", data, at)
                transform, at = (across * 4, 0, 0, down * 4), at + 4
            elif flags & MATRIX:
                transform, at = tuple(value * 4 for value in struct.unpack_from(">4h", data, at)), at + 8
            components.append(Component(glyph, flags, arguments, transform))
    except struct.error:
        return ()
    return tuple(components)


class Composites:
    """The components of a font's composite glyphs, and the contours and points of each glyph, read on demand."""

    def __init__(self, glyph: Callable[[int], bytes], count: int):
        self._glyph, self._count = glyph, count
        self._components: dict[int, tuple[Component, ...]] = {}
        self._sizes: dict[int, tuple[int, int]] = {}

    def __getstate__(self):
        return vars(self) | {"_components": {}, "_sizes": {}}

    def components(self, index: int) -> tuple[Component, ...]:
        if index not in self._components:
            data = self._glyph(index) if 0 <= index < self._count else b""
            self._components[index] = _components(data)
        return self._components[index]

    def size(self, index: int, depth: int = 0) -> tuple[int, int]:
        """The contours and points that FreeType assembles for a glyph."""
        if index not in self._sizes:
            components = self.components(index)
            if components:
                sizes = [self.size(component.glyph, depth + 1) for component in components] if depth < DEPTH else []
                size = sum(contours for contours, _ in sizes), sum(points for _, points in sizes)
            else:
                data = self._glyph(index) if 0 <= index < self._count else b""
                contours = struct.unpack_from(">h", data)[0] if len(data) >= 10 else 0
                if contours > 0 and len(data) >= 10 + 2 * contours:
                    size = contours, struct.unpack_from(">H", data, 8 + 2 * contours)[0] + 1
                else:
                    size = 0, 0
            self._sizes[index] = size
        return self._sizes[index]

    def contour_shifts(self, index: int, offset: Callable[[Component], Shift]) -> tuple[Shift, ...] | None:
        """How far to move each contour of a glyph that FreeType assembled; None for a glyph none of whose moves.

        ``offset`` gives, for a component placed by an offset, how far GDI puts
        it from where FreeType does, in the units of the outline.
        """
        if not self.components(index):
            return None
        segments = self._segments(index, offset, 0)
        if segments is None or not any(shift != (0, 0) for _, _, shift in segments):
            return None
        return tuple(shift for contours, _, shift in segments for _ in range(contours))

    def _segments(self, index, offset, depth):
        """Runs of (contours, points, shift) in the order FreeType assembles them; None where it would fail."""
        components = self.components(index)
        if not components:
            contours, points = self.size(index)
            return [(contours, points, (0, 0))]
        if depth >= DEPTH:
            return None
        segments = []
        for component in components:
            child = self._segments(component.glyph, offset, depth + 1)
            if child is None:
                return None
            if component.transform is not None:
                xx, yx, xy, yy = component.transform
                child = [
                    (c, p, (_fix_mul(x, xx) + _fix_mul(y, xy), _fix_mul(x, yx) + _fix_mul(y, yy)))
                    for c, p, (x, y) in child
                ]
            if component.flags & ARGS_ARE_XY:
                dx, dy = offset(component)
            else:
                # The component moves with the point of the glyph that its point is matched to.
                ours, theirs = component.arguments
                parent, own = _point_shift(segments, ours), _point_shift(child, theirs)
                if parent is None or own is None:
                    return None
                dx, dy = parent[0] - own[0], parent[1] - own[1]
            segments += [(c, p, (x + dx, y + dy)) for c, p, (x, y) in child]
        return segments


def _point_shift(segments, point) -> Shift | None:
    for _, points, shift in segments:
        if point < points:
            return shift
        point -= points
    return None


def to_grid(value: int) -> int:
    """A 26.6 value rounded to whole pixels, halves upwards."""
    return (value + 32) & ~63


def sized_offsets(x_scale: int, y_scale: int, *, hinted: bool) -> Callable[[Component], Shift]:
    """GDI's place less FreeType's, in 26.6, for components that FreeType loads at a size of 16.16 scales.

    Hinted, FreeType rounds the offset down the em to whole pixels, not across it.
    """

    def offset(component: Component) -> Shift:
        if not component.flags & ROUND_XY:
            return 0, 0
        x, y = component.offset()
        x, y = _fix_mul(x, x_scale), _fix_mul(y, y_scale)
        return to_grid(x) - x, 0 if hinted else to_grid(y) - y

    return offset


def scaled_offsets(across: Callable[[int], int], up: Callable[[int], int]) -> Callable[[Component], Shift]:
    """GDI's place less FreeType's, in 26.6, for components that FreeType loads in font units and that are scaled
    by ``across`` and ``up`` to the grid."""

    def offset(component: Component) -> Shift:
        if not component.flags & ROUND_XY:
            return 0, 0
        x, y = component.offset()
        x, y = across(x), up(y)
        return to_grid(x) - x, to_grid(y) - y

    return offset


def shift_outline(outline, shifts: tuple[Shift, ...]) -> None:
    """Move the points of each contour of a FreeType outline, in place."""
    raw, start = outline._FT_Outline, 0
    points = raw.points
    for end, (dx, dy) in zip(raw.contours[: raw.n_contours], shifts, strict=False):
        if dx or dy:
            for at in range(start, end + 1):
                points[at].x += dx
                points[at].y += dy
        start = end + 1
