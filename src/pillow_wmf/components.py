"""Where the TrueType scaler places the components of composite glyphs.

A composite glyph places each of its components by an offset, or by matching a
point of the component to one of the glyph. FreeType adds an offset in the
units it loads the glyph in, and rounds it to whole pixels only for hinted
glyphs: see ``freetype_face.load_placed``. GDI's scaler scales the offset to
the grid that instructions see and, where the component asks for it with
ROUND_XY_TO_GRID, rounds it to whole pixels there, with or without
instructions. A matched point moves its component as far as the point it is
matched to moved.

``Composites`` reads the components and says where FreeType and GDI put each
contour of a glyph that FreeType assembled.
"""

import struct
from collections.abc import Callable
from dataclasses import dataclass
from math import isqrt

from .font_scaler import fix_mul

ARGS_ARE_WORDS, ARGS_ARE_XY, ROUND_XY = 0x1, 0x2, 0x4
SCALE, MORE, TWO_SCALES, MATRIX = 0x8, 0x20, 0x40, 0x80
INSTRUCTIONS = 0x100
SCALED_OFFSET = 0x800
# Deeper composites than FreeType loads.
DEPTH = 32

type Shift = tuple[int, int]
# Where FreeType put something and where GDI puts it instead: (across, down) each.
type Offset = tuple[int, int, int, int]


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
            x, y = fix_mul(x, _hypotenuse(xx, xy)), fix_mul(y, _hypotenuse(yy, yx))
        return x, y


def _hypotenuse(a, b) -> int:
    return isqrt(a * a + b * b)


def _components(data: bytes) -> tuple[tuple[Component, ...], int]:
    """The components of a composite glyph's data, and where they end; none for a simple glyph or damaged data."""
    if len(data) < 10 or struct.unpack_from(">h", data)[0] >= 0:
        return (), 0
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
        return (), 0
    return tuple(components), at


def glyph_program(data: bytes) -> tuple[int, int]:
    """Where the program in a glyph's data starts and ends. The two are the same if it has none."""
    contours = struct.unpack_from(">h", data)[0] if len(data) >= 10 else 0
    at = 10 + 2 * contours
    if contours < 0:
        components, at = _components(data)
        if not components or not components[-1].flags & INSTRUCTIONS:
            return 0, 0
    if not contours or at + 2 > len(data):
        return 0, 0
    return at + 2, min(at + 2 + struct.unpack_from(">H", data, at)[0], len(data))


class Composites:
    """The components of a font's composite glyphs, and the contours and points of each glyph, read on demand."""

    def __init__(self, glyph: Callable[[int], bytes], count: int):
        self._glyph, self.count = glyph, count
        self._components: dict[int, tuple[Component, ...]] = {}
        self._sizes: dict[int, tuple[int, int]] = {}

    def __getstate__(self):
        return vars(self) | {"_components": {}, "_sizes": {}}

    def components(self, index: int) -> tuple[Component, ...]:
        if index not in self._components:
            data = self._glyph(index) if 0 <= index < self.count else b""
            self._components[index], _ = _components(data)
        return self._components[index]

    def size(self, index: int, depth: int = 0) -> tuple[int, int]:
        """The contours and points that FreeType assembles for a glyph."""
        if index not in self._sizes:
            components = self.components(index)
            if components:
                sizes = [self.size(component.glyph, depth + 1) for component in components] if depth < DEPTH else []
                size = sum(contours for contours, _ in sizes), sum(points for _, points in sizes)
            else:
                data = self._glyph(index) if 0 <= index < self.count else b""
                contours = struct.unpack_from(">h", data)[0] if len(data) >= 10 else 0
                if contours > 0 and len(data) >= 10 + 2 * contours:
                    size = contours, struct.unpack_from(">H", data, 8 + 2 * contours)[0] + 1
                else:
                    size = 0, 0
            self._sizes[index] = size
        return self._sizes[index]

    def contour_offsets(self, index: int, offset: Callable[[Component], Offset]) -> tuple[Offset, ...] | None:
        """For each contour of a glyph that FreeType assembled, the offset it applied and where GDI puts the contour
        instead; None for a simple glyph.

        ``offset`` gives both, (applied across, applied down, GDI's across,
        GDI's down), for a component placed by an offset.
        """
        if not self.components(index):
            return None
        segments = self._segments(index, offset, 0, {})
        if segments is None:
            return None
        return tuple(placed for contours, _, placed in segments for _ in range(contours))

    def contour_shifts(self, index: int, offset: Callable[[Component], Offset]) -> tuple[Shift, ...] | None:
        """How far to move each contour of a glyph that FreeType assembled; None for a glyph none of whose moves."""
        offsets = self.contour_offsets(index, offset)
        if offsets is None:
            return None
        shifts = tuple((x - ax, y - ay) for ax, ay, x, y in offsets)
        return shifts if any(shift != (0, 0) for shift in shifts) else None

    def _segments(self, index, offset, depth, known):
        """Runs of (contours, points, offsets) in the order FreeType assembles them; None where it would fail.

        ``known`` has the runs found so far by glyph and depth: a few glyphs that nest each other twice at every depth
        would take hours one by one.
        """
        if (index, depth) not in known:
            known[index, depth] = self._assembled(index, offset, depth, known)
        return known[index, depth]

    def _assembled(self, index, offset, depth, known):
        components = self.components(index)
        if not components:
            contours, points = self.size(index)
            return [(contours, points, (0, 0, 0, 0))] if contours else []
        if depth >= DEPTH:
            return None
        segments = []
        for component in components:
            child = self._segments(component.glyph, offset, depth + 1, known)
            if child is None:
                return None
            if component.transform is not None:
                child = [(c, p, _transformed(placed, component.transform)) for c, p, placed in child]
            if component.flags & ARGS_ARE_XY:
                moved = offset(component)
            else:
                # The component moves with the point of the glyph that its point is matched to.
                ours, theirs = component.arguments
                parent, own = _point_offsets(segments, ours), _point_offsets(child, theirs)
                if parent is None or own is None:
                    return None
                moved = tuple(mine - its for mine, its in zip(parent, own, strict=True))
            segments += [(c, p, tuple(a + b for a, b in zip(placed, moved, strict=True))) for c, p, placed in child]
        return segments


def _transformed(offsets: Offset, transform) -> Offset:
    xx, yx, xy, yy = transform
    ax, ay, x, y = offsets
    return (
        fix_mul(ax, xx) + fix_mul(ay, xy),
        fix_mul(ax, yx) + fix_mul(ay, yy),
        fix_mul(x, xx) + fix_mul(y, xy),
        fix_mul(x, yx) + fix_mul(y, yy),
    )


def _point_offsets(segments, point) -> Offset | None:
    for _, points, offsets in segments:
        if point < points:
            return offsets
        point -= points
    return None


# The steps that a 26.6 offset may be rounded to.
WHOLE, SIXTEENTHS, UNROUNDED = 64, 4, 1


def offset_grids(turn: tuple = (1, 0, 0, 1), *, cleartype: bool) -> tuple[int, int]:
    """What the grid rounds an offset to, across the em and down it.

    ClearType's sixteenths lie along the rows of the device: across an upright
    em, down one that ``turn``, its matrix, lays on its side, and both ways in
    any other.
    """
    if not cleartype:
        return WHOLE, WHOLE
    xx, xy, yx, yy = turn
    if not (xy or yx):
        return SIXTEENTHS, WHOLE
    return (SIXTEENTHS if xx or yy else WHOLE), SIXTEENTHS


def to_grid(value: int, step: int = WHOLE) -> int:
    """A 26.6 value rounded to a multiple of ``step``, halves upwards."""
    return (value + step // 2) & -step


def sized_offsets(
    x_scale: int, y_scale: int, *, applied: tuple[int, int], grids: tuple[int, int] = (WHOLE, WHOLE)
) -> Callable[[Component], Offset]:
    """Where FreeType and GDI put a component, in 26.6, for a glyph that FreeType loads at a size of 16.16 scales.

    ``applied`` are the steps that FreeType rounded it to across the em and
    down it, and ``grids`` GDI's, as for ``scaled_offsets``.
    """

    def offset(component: Component) -> Offset:
        x, y = component.offset()
        x, y = fix_mul(x, x_scale), fix_mul(y, y_scale)
        if not component.flags & ROUND_XY:
            return x, y, x, y
        return *map(to_grid, (x, y), applied), *map(to_grid, (x, y), grids)

    return offset


def scaled_offsets(
    scale: Callable[[int, int], tuple[int, int]], *, grids: tuple[int, int] = (WHOLE, WHOLE)
) -> Callable[[Component], Offset]:
    """Where FreeType puts a component, in font units, and GDI, in 26.6, for a glyph that FreeType loads in font units
    and that ``scale`` scales to the grid. ``grids`` are the steps it rounds offsets to along each axis."""

    def offset(component: Component) -> Offset:
        x, y = component.offset()
        placed = scale(x, y)
        if component.flags & ROUND_XY:
            placed = tuple(to_grid(value, step) for value, step in zip(placed, grids, strict=True))
        return x, y, *placed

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
