"""Where the TrueType scaler places the components of composite glyphs.

A composite glyph places each of its components by an offset, or by matching a
point of the component to one of the glyph. GDI's scaler scales the offset to
the grid that instructions see and, where the component asks for it with
ROUND_XY_TO_GRID, rounds it to whole pixels there, with or without
instructions. A matched point moves its component as far as the point it is
matched to moved.

FreeType adds an offset in the units it loads the glyph in. Whether it rounds
that of a hinted component, across the em or down it, depends on its version,
on the smoothing and on what the font's programs switch, so the outlines that
it loads have to tell.

``Composites`` reads the components and says where FreeType and GDI put each
contour of a glyph that FreeType assembled.
"""

import struct
from collections.abc import Callable
from dataclasses import dataclass
from math import isqrt

from .font_scaler import fix_div, fix_mul

ARGS_ARE_WORDS, ARGS_ARE_XY, ROUND_XY = 0x1, 0x2, 0x4
SCALE, MORE, TWO_SCALES, MATRIX = 0x8, 0x20, 0x40, 0x80
INSTRUCTIONS, OWN_METRICS, SCALED_OFFSET = 0x100, 0x200, 0x800
# Deeper composites than FreeType loads.
DEPTH = 32

type Shift = tuple[int, int]
# Where FreeType put something and where GDI puts it instead: (across, down) each.
type Offset = tuple[int, int, int, int]
# From a component, the glyph it is part of and how many points this has before it.
type Offsets = Callable[["Component", int, int], Offset]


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

    def __init__(self, glyph: Callable[[int], bytes], bearing: Callable[[int], int], count: int, whole_em: int | None):
        # The units per em of a font that has its instructions see whole pixels per em, or None.
        self._glyph, self._bearing, self._count, self._whole_em = glyph, bearing, count, whole_em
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

    def scales(self, size, *, hinted: bool) -> tuple[int, int]:
        """The 16.16 scales that FreeType loads a glyph with at a size, which gives those without hinting."""
        if hinted and self._whole_em:
            return fix_div(size.x_ppem << 6, self._whole_em), fix_div(size.y_ppem << 6, self._whole_em)
        return size.x_scale, size.y_scale

    def origin(self, index: int, scale: int, *, fitted: bool) -> int:
        """Where across the scaled glyph FreeType puts its origin, in 26.6: a left side bearing before its box.

        Loading the glyph moves its points by that. ``fitted`` is for instructions that see the origin on a whole
        pixel and may move it, as they do not in smoothed text.
        """
        data, components = self._glyph(index), self.components(index)
        contours, left = struct.unpack_from(">2h", data) if len(data) >= 10 else (0, 0)
        origin = fix_mul(left - self._bearing(index), scale)
        for component in components:
            if component.flags & OWN_METRICS:
                origin = self.origin(component.glyph, scale, fitted=fitted)
        instructed = components[-1].flags & INSTRUCTIONS if components else contours
        return to_grid(origin) if fitted and instructed else origin

    def contour_offsets(self, index: int, offset: Offsets) -> tuple[Offset, ...] | None:
        """For each contour of a glyph that FreeType assembled, the offset it applied and where GDI puts the contour
        instead; None for a simple glyph.

        ``offset`` gives both, (applied across, applied down, GDI's across,
        GDI's down), for a component placed by an offset.
        """
        if not self.components(index):
            return None
        segments = self._segments(index, offset, 0)
        if segments is None:
            return None
        return tuple(placed for contours, _, placed in segments for _ in range(contours))

    def contour_shifts(self, index: int, offset: Offsets) -> tuple[Shift, ...] | None:
        """How far to move each contour of a glyph that FreeType assembled; None for a glyph none of whose moves."""
        offsets = self.contour_offsets(index, offset)
        if offsets is None:
            return None
        shifts = tuple((x - ax, y - ay) for ax, ay, x, y in offsets)
        return shifts if any(shift != (0, 0) for shift in shifts) else None

    def _segments(self, index, offset, depth):
        """Runs of (contours, points, offsets) in the order FreeType assembles them; None where it would fail."""
        components = self.components(index)
        if not components:
            contours, points = self.size(index)
            return [(contours, points, (0, 0, 0, 0))]
        if depth >= DEPTH:
            return None
        segments, start = [], 0
        for component in components:
            child = self._segments(component.glyph, offset, depth + 1)
            if child is None:
                return None
            if component.transform is not None:
                child = [(c, p, _transformed(placed, component.transform)) for c, p, placed in child]
            if component.flags & ARGS_ARE_XY:
                moved = offset(component, index, start)
            else:
                # The component moves with the point of the glyph that its point is matched to.
                ours, theirs = component.arguments
                parent, own = _point_offsets(segments, ours), _point_offsets(child, theirs)
                if parent is None or own is None:
                    return None
                moved = tuple(mine - its for mine, its in zip(parent, own, strict=True))
            segments += [(c, p, tuple(a + b for a, b in zip(placed, moved, strict=True))) for c, p, placed in child]
            start += sum(points for _, points, _ in child)
        return segments


def _mapped(point: tuple[int, int], transform) -> tuple[int, int]:
    (x, y), (xx, yx, xy, yy) = point, transform
    return fix_mul(x, xx) + fix_mul(y, xy), fix_mul(x, yx) + fix_mul(y, yy)


def _transformed(offsets: Offset, transform) -> Offset:
    return *_mapped(offsets[:2], transform), *_mapped(offsets[2:], transform)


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


def _applied(moves: set[int], exact: int, whole: int, *, nearest: bool) -> int | None:
    """Which of an offset and the same in whole pixels moved some points, apart from whole pixels that instructions
    added; None if neither did, unless the ``nearest`` will do."""

    def gap(offset):
        return max((abs(to_grid(move - offset) - (move - offset)) for move in moves), default=0)

    if not nearest and min(gap(exact), gap(whole)) > 1:  # Scaling a component rounds once more.
        return None
    return exact if gap(exact) < gap(whole) else whole


def placed_offsets(
    composites: Composites,
    points: Callable[[int], list[tuple[int, int]]],
    scales: tuple[int, int],
    *,
    grids: tuple[int, int] = (WHOLE, WHOLE),
    fitted: bool = True,
    smoothed: bool = False,
) -> Offsets:
    """Where FreeType and GDI put a component, in 26.6, for a glyph that FreeType loads at a size of 16.16 scales.

    ``points`` are those that FreeType leaves of a glyph loaded by itself. A component's lie in the composite glyph as
    they do in its own, but for the offset and the glyphs' origins. The composite glyph's instructions may have moved
    them since: a component as far from whole pixels as its offset was not rounded before, and one that is neither
    there nor on whole pixels is where the instructions want it. In ``smoothed`` glyphs they move none across, and
    offsets down the em are taken for rounded. ``fitted`` is the kind of origin to try first (see
    ``Composites.origin``), and ``grids`` are GDI's steps, as for ``scaled_offsets``.
    """

    def offset(component: Component, glyph: int, start: int) -> Offset:
        exact = tuple(map(fix_mul, component.offset(), scales))
        whole = tuple(map(to_grid, exact))
        if not component.flags & ROUND_XY or exact == whole:
            return *exact, *exact
        placed = tuple(map(to_grid, exact, grids))
        own, applied = points(component.glyph), (None, whole[1] if smoothed else None)
        there = points(glyph)[start : start + len(own)]
        for fits in (fitted, not fitted):
            origin, its = (composites.origin(index, scales[0], fitted=fits) for index in (glyph, component.glyph))
            loose = [(x + its, y) for x, y in own]
            if component.transform is not None:
                loose = [_mapped(point, component.transform) for point in loose]
            across = {x + origin - from_x for (x, _), (from_x, _) in zip(there, loose, strict=False)}
            down = {y - from_y for (_, y), (_, from_y) in zip(there, loose, strict=False)}
            found = (_applied(*moved, nearest=smoothed) for moved in zip((across, down), exact, whole, strict=True))
            applied = tuple(new if old is None else old for old, new in zip(applied, found, strict=True))
            if None not in applied:
                break
        return *(at if old is None else old for old, at in zip(applied, placed, strict=True)), *placed

    return offset


def scaled_offsets(scale: Callable[[int, int], tuple[int, int]], *, grids: tuple[int, int] = (WHOLE, WHOLE)) -> Offsets:
    """Where FreeType puts a component, in font units, and GDI, in 26.6, for a glyph that FreeType loads in font units
    and that ``scale`` scales to the grid. ``grids`` are the steps it rounds offsets to along each axis."""

    def offset(component: Component, *_) -> Offset:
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
