"""Where the TrueType scaler places the components of composite glyphs.

A composite glyph places each of its components by an offset, or by matching a
point of the component to one of the glyph. FreeType adds an offset in the
units it loads the glyph in, and rounds it to whole pixels only for hinted
glyphs: see ``freetype_face.load_placed``. GDI's scaler scales the offset to
the grid that instructions see and, where the component asks for it with
ROUND_XY_TO_GRID, rounds it to whole pixels there, with or without
instructions. A matched point moves its component as far as the point it is
matched to moved.

A glyph's origin is where its side bearing says that its outline begins, or
the origin of the part that it borrows its metrics from. FreeType moves the
finished glyph there. GDI rounds the origin as it does an offset, each part's
by itself, and moves the part along. It applies the scale of a part together
with the size, where FreeType rounds in between.

In smoothed text, letters' own instructions work from offsets that are rounded,
to sixteenths of a pixel in ClearType, which FreeType has no way to do. So the
font is copied with each such part in a glyph of its own, whose instructions
round where it lies: see ``holding``.

``Composites`` reads the components and says where FreeType and GDI put each
contour of a glyph that FreeType assembled.
"""

import struct
from collections.abc import Callable
from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import islice
from math import floor, isqrt

from .font_scaler import fix_div, fix_mul

ARGS_ARE_WORDS, ARGS_ARE_XY, ROUND_XY = 0x1, 0x2, 0x4
SCALE, MORE, TWO_SCALES, MATRIX = 0x8, 0x20, 0x40, 0x80
INSTRUCTIONS, METRICS = 0x100, 0x200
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


@dataclass(frozen=True)
class _Part:
    """A simple glyph as a part of another."""

    glyph: int
    contours: int
    points: int
    offset: Offset = (0, 0, 0, 0)
    # The 16.16 scales that its points go through one after another, each (xx, yx, xy, yy).
    transforms: tuple[tuple[int, int, int, int], ...] = ()
    # Whether a matched point places it, or a part that it is in.
    matched: bool = False

    def transformed(self, transform) -> "_Part":
        transforms = (*self.transforms, transform)
        return replace(self, offset=_transformed(self.offset, transform), transforms=transforms)

    def moved(self, offset: Offset, matched=False) -> "_Part":
        offset = tuple(a + b for a, b in zip(self.offset, offset, strict=True))
        return replace(self, offset=offset, matched=self.matched or matched)

    def exact(self, x, y) -> tuple[Fraction, Fraction]:
        """Where a point goes that nothing rounds."""
        for xx, yx, xy, yy in self.transforms:
            x, y = Fraction(xx * x + xy * y) / 0x10000, Fraction(yx * x + yy * y) / 0x10000
        return x, y

    @property
    def mirrored(self) -> bool:
        """Whether a part's scale mirrors it across."""
        return self.exact(1, 0)[0] < 0

    def mirrored_place(self, x: int, y: int) -> int:
        """Where GDI has a point of a mirrored part across text that is turned or not smoothed, from where the size
        alone puts it: it rounds that first, and then down after the part's scale. Windows was asked at 16, 20 and
        27 pixels per em. Text of other sizes that is upright and smoothed is rounded once there, too."""
        return floor(self.exact(x, y)[0])

    def rounded(self, x: int, y: int) -> tuple[int, int]:
        """Where FreeType puts a point, which it rounds after each scale."""
        for xx, yx, xy, yy in self.transforms:
            x, y = fix_mul(x, xx) + fix_mul(y, xy), fix_mul(x, yx) + fix_mul(y, yy)
        return x, y


def _hypotenuse(a, b) -> int:
    return isqrt(a * a + b * b)


def _components(data: bytes) -> tuple[tuple[Component, ...], int]:
    """The components of a composite glyph's data, and where they end; none for a simple glyph or damaged data."""
    components, starts = component_places(data)
    return components, starts[-1]


def component_places(data: bytes) -> tuple[tuple[Component, ...], tuple[int, ...]]:
    """The components of a composite glyph's data as for ``_components``, and where each begins and the last ends."""
    if len(data) < 10 or struct.unpack_from(">h", data)[0] >= 0:
        return (), (0,)
    components, starts, at, flags = [], [], 10, MORE
    try:
        while flags & MORE:
            starts.append(at)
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
        return (), (0,)
    return tuple(components), (*starts, at)


def holding(composites: "Composites", glyphs: list[bytes]) -> tuple[dict[int, bytes], list[bytes], list[tuple]]:
    """A font's composite glyphs with each part whose offset is to be rounded in a glyph of its own, which holds it.

    The composites that change, by their index; the new glyphs up to their programs, which come after the font's own
    glyphs; and for each of these the offset in font units, and how many contours and points it has. FreeType rounds
    none of these offsets, and the programs can.
    """
    changed, holders, held = {}, [], []
    for index, data in enumerate(glyphs):
        components, starts = component_places(data)
        parts = []
        for component, start, end in zip(components, starts, starts[1:], strict=False):
            part, flags = data[start:end], component.flags
            offset = component.offset()
            if flags & ARGS_ARE_XY and flags & ROUND_XY and any(offset):
                number = len(glyphs) + len(holders)
                kept = flags & ~(MORE | ROUND_XY) | INSTRUCTIONS
                holders.append(data[:10] + struct.pack(">H", kept) + part[2:])
                held.append((offset, *composites.size(component.glyph)))
                part = struct.pack(">HHxx", flags & (MORE | INSTRUCTIONS | METRICS) | ARGS_ARE_XY, number & 0xFFFF)
            parts.append(part)
        if any(part != data[start:end] for part, start, end in zip(parts, starts, starts[1:], strict=False)):
            changed[index] = data[:10] + b"".join(parts) + data[starts[-1] :]
    if len(glyphs) + len(holders) > 0xFFFF:
        return {}, [], []
    return changed, holders, held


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

    def __init__(self, glyph: Callable[[int], bytes], count: int, bearing: Callable[[int], int] | None = None):
        # Without ``bearing``, the left side bearings, all glyphs begin at them.
        self._glyph, self.count, self._bearing = glyph, count, bearing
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

    def _lenders(self, index: int) -> list[int]:
        """A glyph, the part that it borrows its metrics from, the part that this one does, and so on."""
        lenders = [index]
        while len(lenders) <= DEPTH:
            borrowed = [part.glyph for part in self.components(lenders[-1]) if part.flags & METRICS]
            if not borrowed:
                break
            lenders.append(borrowed[-1])
        return lenders

    def lenders(self) -> tuple[set[int], set[int]]:
        """The glyphs that others have their metrics from, and the other parts of those."""
        lenders, others = set(), set()
        for index in range(self.count):
            parts = self.components(index)
            if any(part.flags & METRICS for part in parts):
                for part in parts:
                    (lenders if part.flags & METRICS else others).add(part.glyph)
        return lenders, others

    def instructed_origin(self, index: int) -> bool:
        """Whether instructions run with a glyph's origin, which FreeType then rounds to a whole pixel."""
        return any(
            start < end
            for start, end in (glyph_program(self._glyph(i)) for i in self._lenders(index) if 0 <= i < self.count)
        )

    def origin(self, index: int) -> int:
        """Where a glyph's origin is across its outline, in font units."""
        index = self._lenders(index)[-1]
        data = self._glyph(index) if self._bearing is not None and 0 <= index < self.count else b""
        return struct.unpack_from(">h", data, 2)[0] - self._bearing(index) if len(data) >= 10 else 0

    def scaled(self, index: int, contours: Callable[[int], list]) -> dict[int, tuple[_Part, list]]:
        """The parts of a glyph that have a scale, by the number of each contour in the glyph, and the contour's
        points before it, in font units. ``contours`` gives the contours of a simple glyph from its origin.

        Parts that a matched point places are left out: FreeType matches it after it has rounded.
        """
        if not any(component.transform for component in self.components(index)) and not self._nests(index):
            return {}
        found, start = {}, 0
        for part in self._segments(index, lambda _: (0, 0, 0, 0), 0, {}) or ():
            if part.transforms and not part.matched:
                origin = self.origin(part.glyph)
                for number, contour in enumerate(islice(contours(part.glyph), part.contours), start):
                    found[number] = part, [(x + origin, y) for x, y in contour]
            start += part.contours
        return found

    def _nests(self, index: int) -> bool:
        return any(self.components(component.glyph) for component in self.components(index))

    def contour_offsets(
        self, index: int, offset: Callable[[Component], Offset], *, origins: bool = True
    ) -> tuple[Offset, ...] | None:
        """For each contour of a glyph that FreeType assembled, the offset it applied and where GDI puts the contour
        instead; None for a simple glyph.

        ``offset`` gives both, (applied across, applied down, GDI's across,
        GDI's down), for a component placed by an offset. Without ``origins`` the glyph and its parts stay where
        their outlines have them.
        """
        if not self.components(index):
            return None
        parts = self._segments(index, offset, 0, {}, origins=origins)
        if parts is None:
            return None
        if origins and (origin := self.origin(index)):
            applied, placed, _ = offset.origin(origin)
            parts = [part.moved((-applied, 0, -placed, 0)) for part in parts]
        return tuple(part.offset for part in parts for _ in range(part.contours))

    def contour_shifts(
        self, index: int, offset: Callable[[Component], Offset], *, origins: bool = True
    ) -> tuple[Shift, ...] | None:
        """How far to move each contour of a glyph that FreeType assembled; None for a glyph none of whose moves."""
        offsets = self.contour_offsets(index, offset, origins=origins)
        if offsets is None:
            return None
        shifts = tuple((x - ax, y - ay) for ax, ay, x, y in offsets)
        return shifts if any(shift != (0, 0) for shift in shifts) else None

    def _segments(self, index, offset, depth, known, *, origins=False):
        """The parts in the order FreeType assembles them; None where it would fail.

        ``known`` has the runs found so far by glyph and depth: a few glyphs that nest each other twice at every depth
        would take hours one by one.
        """
        if (index, depth) not in known:
            known[index, depth] = self._assembled(index, offset, depth, known, origins=origins)
        return known[index, depth]

    def _assembled(self, index, offset, depth, known, *, origins):
        components = self.components(index)
        if not components:
            contours, points = self.size(index)
            if not contours:
                return []
            shift = 0
            if origins and (origin := self.origin(index)):
                *_, shift = offset.origin(origin)
            return [_Part(index, contours, points, (0, 0, shift, 0))]
        if depth >= DEPTH:
            return None
        segments = []
        for component in components:
            child = self._segments(component.glyph, offset, depth + 1, known, origins=origins)
            if child is None:
                return None
            if component.transform is not None:
                child = [part.transformed(component.transform) for part in child]
            if component.flags & ARGS_ARE_XY:
                moved = offset(component)
            else:
                # The component moves with the point of the glyph that its point is matched to.
                ours, theirs = component.arguments
                parent, own = _point_offsets(segments, ours), _point_offsets(child, theirs)
                if parent is None or own is None:
                    return None
                moved = tuple(mine - its for mine, its in zip(parent, own, strict=True))
            segments += [part.moved(moved, not component.flags & ARGS_ARE_XY) for part in child]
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
    for part in segments:
        if point < part.points:
            return part.offset
        point -= part.points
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


@dataclass(frozen=True)
class Placing:
    """Where FreeType and GDI put a component, as ``contour_offsets`` takes them.

    ``scale`` gives where a point is for FreeType and for GDI, which round it to the steps ``applied`` and ``grids``.
    """

    scale: Callable[[int, int], tuple[tuple[int, int], tuple[int, int]]]
    applied: tuple[int, int]
    grids: tuple[int, int]
    # The step that FreeType rounds a glyph's origin to.
    origins: int = UNROUNDED
    # What instructions take an offset for that they round: they move the part as far as that changes this.
    taken: Callable[[int, int], tuple[int, int]] | None = None

    def __call__(self, component: Component) -> Offset:
        offset = component.offset()
        applied, placed = self.scale(*offset)
        if component.flags & ROUND_XY:
            taken = applied if self.taken is None else self.taken(*offset)
            applied = (at + to_grid(x, step) - x for at, x, step in zip(applied, taken, self.applied, strict=True))
            placed = map(to_grid, placed, self.grids)
        return *applied, *placed

    def origin(self, origin: int) -> tuple[int, int, int]:
        """Where a glyph's origin is for FreeType and for GDI, and how far GDI rounds it."""
        (applied, _), (placed, _) = self.scale(origin, 0)
        # ClearType's steps are sixteenths for it in turned text, too.
        rounded = to_grid(placed, min(self.grids))
        return to_grid(applied, self.origins), rounded, rounded - placed


def sized_offsets(
    x_scale: int,
    y_scale: int,
    *,
    applied: tuple[int, int],
    grids: tuple[int, int] = (WHOLE, WHOLE),
    origins: int = UNROUNDED,
    ppem: tuple[int, int] | None = None,
) -> Placing:
    """Where FreeType and GDI put a component, in 26.6, for a glyph that FreeType loads at a size of 16.16 scales.

    ``applied`` are the steps that FreeType rounded it to across the em and
    down it, and ``grids`` GDI's, as for ``scaled_offsets``. ``origins`` is the
    step that FreeType rounded the glyph's origin to. With ``ppem``, the whole
    pixels per em across and down, instructions rounded the offset: FreeType
    scales their control values by the larger scale and the ratio of these.
    """

    def scaled(x, y):
        place = fix_mul(x, x_scale), fix_mul(y, y_scale)
        return place, place

    if ppem is None or x_scale == y_scale:
        return Placing(scaled, applied, grids, origins)
    larger = x_scale if ppem[0] >= ppem[1] else y_scale
    ratios = [fix_div(size, max(ppem)) for size in ppem]

    def taken(x, y):
        return fix_mul(fix_mul(x, larger), ratios[0]), fix_mul(fix_mul(y, larger), ratios[1])

    return Placing(scaled, applied, grids, origins, taken)


def scaled_offsets(scale: Callable[[int, int], tuple[int, int]], *, grids: tuple[int, int] = (WHOLE, WHOLE)) -> Placing:
    """Where FreeType puts a component, in font units, and GDI, in 26.6, for a glyph that FreeType loads in font units
    and that ``scale`` scales to the grid. ``grids`` are the steps it rounds offsets to along each axis."""
    return Placing(lambda x, y: ((x, y), scale(x, y)), (UNROUNDED, UNROUNDED), grids)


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
