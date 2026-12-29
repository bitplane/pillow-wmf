"""TrueType instructions as Windows runs them for ClearType text, which FreeType does otherwise.

Windows moves points across by sixteenths of a pixel there. In text that keeps the widths of text without smoothing,
it then fits each glyph to that width: it runs the glyph a first time without smoothing to learn the width, and the
second run notes which points instructions place by which others. From that it spreads the difference over the
glyph so that stems keep their weight; see ``_Links``.

``FontPrograms.fitted`` gives a glyph's points after that. A font whose programs fail has none: Windows draws its
outlines as they are.
"""

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import accumulate, pairwise
from math import floor, hypot
from threading import Lock

from .components import (
    ARGS_ARE_XY,
    DEPTH,
    METRICS,
    ROUND_XY,
    SCALED_OFFSET,
    SIXTEENTHS,
    WHOLE,
    component_places,
    glyph_program,
    to_grid,
)
from .font_scaler import axis_scale, divide, fine_scales, fix_div, fix_mul
from .numeric import int32
from .scan_control import UNASKED

# A 2.14 vector's whole.
ONE = 0x4000
ACROSS, UP = (ONE, 0), (0, ONE)
# What marks a point that instructions moved across or up.
MOVED_ACROSS, MOVED_UP = 1, 2
# How deep functions call others, and how many instructions and points a glyph may take before it counts as one
# whose programs fail.
MOST_CALLS, MOST_STEPS = 64, 1 << 20
# How many parts a glyph may have. A few that nest each other twice at every depth would take hours.
MOST_PARTS = 1 << 12
# How many points one after another Windows follows to see which others place one.
MOST_LINKS = 50
VERSION = 42
# Two of the functions that Windows knows by their code, which move points only as deltas do.
KNOWN = bytes.fromhex("4b53234b515a58381b212159"), bytes.fromhex("4b5458381b212159")


class ProgramError(Exception):
    """Instructions that Windows' interpreter stops at."""


# What Python raises where they take what isn't there: from the stack, a zone, the functions.
FAILURES = ProgramError, IndexError, KeyError, ZeroDivisionError, RecursionError


@dataclass(frozen=True)
class Kind:
    """What instructions can learn of the glyphs they fit."""

    cleartype: bool = True
    # Whether text has the widths of text without smoothing.
    compatible: bool = False
    # Whether the parts of its pixels lie up the glyph.
    vertical: bool = False
    # Whether it is smoothed along them and across them.
    symmetric: bool = False
    # Whether it is smoothed in levels of gray.
    gray: bool = False
    rotated: bool = False
    stretched: bool = False

    @property
    def unsmoothed(self) -> "Kind":
        return Kind(cleartype=False, rotated=self.rotated, stretched=self.stretched)

    def step(self) -> int:
        """What a glyph's origin and its width are rounded to."""
        return SIXTEENTHS if self.cleartype and not self.vertical else WHOLE


@dataclass
class Fitted:
    """A glyph's points in 26.6 pixels, y up, from its origin."""

    points: list[tuple[int, int]]
    on: list[int]
    ends: list[int]
    # Before it is rounded.
    advance: int
    # What programs asked of the scan; see ``dropout_control``.
    asked: int | tuple = UNASKED

    def contours(self) -> list[list[tuple[int, int, int]]]:
        """Its contours of (x, y, on-curve) points."""
        points = [(x, y, on) for (x, y), on in zip(self.points, self.on, strict=True)]
        return [points[start:end] for start, end in pairwise((0, *(end + 1 for end in self.ends)))]


@dataclass
class Outline:
    """A glyph's points in font units, without the two of its origin and its width."""

    x: list[int]
    y: list[int]
    on: list[int]
    ends: list[int]


def simple_outline(data: bytes) -> Outline:
    """The outline in the data of a glyph without parts."""
    contours = int.from_bytes(data[:2], signed=True) if len(data) >= 10 else 0
    if contours <= 0:
        return Outline([], [], [], [])
    ends = [int.from_bytes(data[at : at + 2]) for at in range(10, 10 + 2 * contours, 2)]
    if any(end <= start for start, end in pairwise(ends)):
        raise ProgramError("Contours that end before they start")
    _, at = glyph_program(data)
    count, flags = ends[-1] + 1, []
    while len(flags) < count:
        flag = data[at]
        repeats = data[at + 1] if flag & 8 else 0
        at += 2 if flag & 8 else 1
        flags += [flag] * (repeats + 1)
    axes = []
    for short, same in ((2, 16), (4, 32)):
        moves = []
        for flag in flags[:count]:
            if flag & short:
                moves.append(data[at] if flag & same else -data[at])
                at += 1
            elif flag & same:
                moves.append(0)
            else:
                moves.append(int.from_bytes(data[at : at + 2], signed=True))
                at += 2
        axes.append(list(accumulate(moves)))
    return Outline(*axes, [flag & 1 for flag in flags[:count]], ends)


class Zone:
    """Points that instructions see: in font units, scaled, and where they are now. Four more than an outline has come
    last: its origin, the end of its width, and two that only vertical text has a use for."""

    def __init__(self, units, scaled, on=(), ends=()):
        (self.ux, self.uy), (self.ox, self.oy) = units, scaled
        self.x, self.y = list(self.ox), list(self.oy)
        self.moved = [0] * len(self.x)
        self.on, self.ends = list(on), list(ends)
        # Whether distances between its first places are those of its scaled points.
        self.assembled = False

    def copy(self) -> "Zone":
        zone = Zone((self.ux, self.uy), (list(self.ox), list(self.oy)))
        zone.x, zone.y, zone.moved = list(self.x), list(self.y), list(self.moved)
        return zone


# The handlers of opcodes, with what the opcode itself tells them.
_HANDLERS: dict[int, tuple[Callable, object]] = {}
NPUSHB, NPUSHW, PUSHB, PUSHW = 0x40, 0x41, 0xB0, 0xB8
FDEF, ENDF, IDEF, IF, ELSE, EIF = 0x2C, 0x2D, 0x89, 0x58, 0x1B, 0x59


def _handles(first, values=(None,)):
    """Register a method for opcodes from ``first`` on, one for each of the ``values`` that it takes."""

    def register(method):
        for opcode, value in enumerate(values, first):
            _HANDLERS[opcode] = method, value
        return method

    return register


def _instruction_end(code, at) -> int:
    opcode = code[at]
    if opcode in (NPUSHB, NPUSHW):
        return at + 2 + code[at + 1] * (1 + (opcode == NPUSHW))
    if PUSHB <= opcode < PUSHW:
        return at + 2 + opcode - PUSHB
    if PUSHW <= opcode < 0xC0:
        return at + 3 + 2 * (opcode - PUSHW)
    return at + 1


class Program:
    """Instructions that are ready to run: the handler of each and the value it takes, by number."""

    def __init__(self, code: bytes):
        self.code = code
        self.handlers, self.values = [], []
        # The number of the instruction at an offset, and the other way round.
        self.numbers, self.offsets = {}, []
        at = 0
        while at < len(code):
            opcode = code[at]
            self.numbers[at] = len(self.offsets)
            self.offsets.append(at)
            try:
                end = _instruction_end(code, at)
            except IndexError:
                end = len(code) + 1
            if end > len(code):
                handler, value = _Run.fails, None
            elif opcode in (NPUSHB, NPUSHW) or PUSHB <= opcode < 0xC0:
                start = at + 1 + (opcode < PUSHB)
                handler, value = _Run.push, list(code[start:end])
                if opcode == NPUSHW or opcode >= PUSHW:
                    value = [int.from_bytes(code[i : i + 2], signed=True) for i in range(start, end, 2)]
            else:
                handler, value = _HANDLERS.get(opcode, (_Run.defined, opcode))
            self.handlers.append(handler)
            self.values.append(value)
            at = end
        self._matched()
        # The end is one more instruction, which returns.
        self.numbers[len(code)] = len(self.handlers)
        self.offsets.append(len(code))
        self.handlers.append(None)
        self.values.append(None)

    def _matched(self):
        """Find where each IF, ELSE and definition goes on. One without an end fails."""
        code, waiting = self.code, []
        for number, at in enumerate(self.offsets):
            opcode = code[at]
            if opcode in (IF, FDEF, IDEF):
                waiting.append(number)
            elif opcode == ELSE and waiting and code[self.offsets[waiting[-1]]] == IF:
                self.values[waiting[-1]] = number + 1
                waiting[-1] = number
            elif opcode == EIF and waiting and code[self.offsets[waiting[-1]]] in (IF, ELSE):
                self.values[waiting.pop()] = number + 1
            elif opcode == ENDF:
                # Conditions that a function leaves open end with it.
                while waiting and code[self.offsets[waiting[-1]]] in (IF, ELSE):
                    self.handlers[waiting.pop()] = _Run.fails
                if waiting:
                    first = waiting.pop()
                    known = code[self.offsets[first] : at]
                    self.values[first] = number + 1, any(each in known for each in KNOWN)
        for number in waiting:
            self.handlers[number] = _Run.fails


# Glyphs of a font at many sizes share them.
_program = lru_cache(maxsize=4096)(Program)


@dataclass
class GraphicsState:
    """What the control value program leaves for glyphs to start with."""

    least: int = 64
    cut_in: int = 68
    single_cut_in: int = 0
    single_width: int = 0
    flips: bool = True
    delta_base: int = 9
    delta_shift: int = 3
    # The numbers of SCANTYPE and SCANCTRL; see ``dropout_control``.
    asked: int = UNASKED


class _Size:
    """A font's programs at a size, for one kind of glyphs."""

    def __init__(self, font: "FontPrograms", ems: tuple[int, int], kind: Kind):
        self.font, self.ems, self.kind = font, ems, kind
        larger, units = max(ems), font.units_per_em
        self.scales = tuple(axis_scale(em, units) for em in ems)
        self.scale = axis_scale(larger, units)
        self.pixels_per_em = larger + 0x8000 >> 16
        self.equal = ems[0] == ems[1]
        self.ratios = tuple(fix_div(em, larger) for em in ems)
        self.functions, self.definitions = {}, {}
        self.controls = [self.scale(value) for value in font.controls]
        # Fonts ask for a few more than they have.
        self.controls += [0] * (256 - len(self.controls))
        self.storage = [0] * font.storage
        blank = [[0] * font.twilight for _ in range(2)]
        self.twilight = Zone(blank, blank)
        # By INSTCTRL: whether glyphs have no instructions, start anew, and take ClearType as it is.
        self.off = self.anew = self.native = False
        for code in (font.font_program, font.control_program):
            state = GraphicsState()
            run = _Run(self, self.twilight, state, self.storage, self.controls)
            run.start(code)
        self.state = GraphicsState() if self.anew else state
        # The last glyph, which text asks for again for its width and its end.
        self._last = None, None
        self._parts = 0

    def glyph(self, index: int, grids: tuple[int, int], ratio: int = 0x10000) -> Fitted:
        """A glyph, fitted to a ``ratio`` in 16.16 between two widths, with the offsets of its parts rounded to
        ``grids`` across and up."""
        if not component_places(self.font.glyph(index))[0]:
            grids = None  # It has no parts.
        key = index, grids, ratio
        if self._last[0] != key:
            self._last = key, self._fitted(*key)
        return self._last[1]

    def _fitted(self, index, grids, ratio) -> Fitted:
        # The programs of its parts share what they store, and other glyphs don't see it.
        shared = self.twilight.copy(), list(self.storage), list(self.controls)
        self._parts = 0
        part = self._part(index, ratio, grids, shared, 0)
        zone, (origin, end) = part.zone, part.metrics
        across = -to_grid(origin, SIXTEENTHS if self.kind.cleartype else WHOLE)
        count = len(zone.on)
        points = [(x + across, y) for x, y in zip(zone.x[:count], zone.y, strict=False)]
        return Fitted(points, zone.on, zone.ends, end - origin, part.asked)

    def _part(self, index, ratio, grids, shared, depth, matrix=None) -> "_Part":
        """A glyph as itself or as a part of another, whose ``matrix`` is its own scale with those of the glyphs that
        it is a part of."""
        self._parts += 1
        if depth > DEPTH or self._parts > MOST_PARTS:
            raise ProgramError("Parts of parts without end")
        data = self.font.glyph(index)
        components = component_places(data)[0]
        # A part that is mirrored alone counts as one without a scale.
        ems, scales = self.ems, self.scales
        if matrix is not None:
            xx, yx, xy, yy = matrix
            ems = [fix_mul(em, max(map(abs, axis))) for em, axis in zip(ems, ((xx, yx), (xy, yy)), strict=True)]
            if 0 in ems:
                raise ProgramError("A part without a size")
            scales = [axis_scale(em, self.font.units_per_em) for em in ems]
        asked = self.state.asked
        if components:
            outline, scaled, lent, of_parts = self._assembled(
                components, ems, scales, ratio, grids, shared, depth, matrix
            )
        else:
            outline, lent = simple_outline(data), None
            scaled = [list(map(scale, axis)) for scale, axis in zip(scales, (outline.x, outline.y), strict=True)]
        left = int.from_bytes(data[2:4], signed=True) if len(data) >= 10 else 0
        width = self.font.advance(index)
        origin = left - self.font.bearing(index)
        units = [*outline.x, origin, origin + width, 0, 0], [*outline.y, 0, 0, 0, 0]
        start = scales[0](origin)
        end = scales[0](origin + width)
        if not self.off:
            # The grid has the glyph's origin on it: the outline moves along, but not that of parts put together.
            shift = to_grid(start, self.kind.step()) - start
            start, end = start + shift, end + shift
            if shift and not components:
                scaled[0] = [x + shift for x in scaled[0]]
        zone = Zone(units, ([*scaled[0], start, end, 0, 0], [*scaled[1], 0, 0, 0, 0]), outline.on, outline.ends)
        zone.assembled = bool(components) or matrix is not None
        count = len(outline.on)
        if not self.off:
            zone.x[count + 1] = start + to_grid(scales[0](width), self.kind.step())
            first, last = glyph_program(data)
            if first < last:
                run = _Run(self, zone, replace(self.state), *shared[1:], twilight=shared[0], ratio=ratio)
                run.composite = bool(components)
                run.start(data[first:last])
                run.finish()
                asked = run.state.asked
        if components and asked == self.state.asked:
            asked = of_parts  # The glyph's own program left it alone.
        metrics = (zone.x[count], zone.x[count + 1]) if lent is None else lent
        return _Part(zone, metrics, ems, asked)

    def _assembled(self, components, ems, scales, ratio, grids, shared, depth, matrix):
        """The parts of a glyph put together: their outline in font units, its scaled points, the origin and the end of
        the width that one of them lends the glyph, and what they ask of the scan."""
        whole, x, y, lent, asked = Outline([], [], [], []), [], [], None, []
        for component in components:
            own, combined = component.transform, matrix
            if own is not None and (own[1] or own[2] or not abs(own[0]) == abs(own[3]) == 0x10000):
                combined = own if matrix is None else _product(own, matrix)
            part = self._part(component.glyph, ratio, grids, shared, depth + 1, combined)
            zone, count = part.zone, len(part.zone.on)
            xs, ys, metrics = zone.x[:count], zone.y[:count], part.metrics
            if own is not None:
                sizes = None if combined is matrix else (part.ems, ems)
                xs, ys = self._transformed(xs, ys, own, sizes)
                metrics, _ = self._transformed(metrics, (0, 0), own, sizes)
            if component.flags & ARGS_ARE_XY:
                offset = [scale(value) for scale, value in zip(scales, component.arguments, strict=True)]
                if own is not None and component.flags & SCALED_OFFSET:
                    xx, yx, xy, yy = own
                    offset = [
                        fix_mul(value, max(map(abs, axis)))
                        for value, axis in zip(offset, ((xx, yx), (xy, yy)), strict=True)
                    ]
                if component.flags & ROUND_XY:
                    offset = map(to_grid, offset, grids)
                dx, dy = offset
            else:
                ours, theirs = component.arguments
                dx, dy = x[ours] - xs[theirs], y[ours] - ys[theirs]
            if component.flags & METRICS:
                lent = metrics
            whole.ends += [end + len(x) for end in zone.ends]
            whole.x += zone.ux[:count]
            whole.y += zone.uy[:count]
            whole.on += zone.on
            asked.append(part.asked)
            x += [value + dx for value in xs]
            y += [value + dy for value in ys]
        return whole, [x, y], lent, tuple(asked)

    def _transformed(self, xs, ys, matrix, sizes):
        """Points through a part's scale. Between two ``sizes``, those that it was fitted at and is wanted at, they go
        through it in 64ths of font units."""
        xx, yx, xy, yy = matrix
        if sizes is not None:
            own, wanted = (
                [fine_scales(em, self.font.units_per_em, nearest=self.kind.gray) for em in ems] for ems in sizes
            )
            xs, ys = (list(map(back, axis)) for (back, _), axis in zip(own, (xs, ys), strict=True))
        points = list(zip(xs, ys, strict=True))
        moved = (
            [fix_mul(x, xx) + fix_mul(y, xy) for x, y in points],
            [fix_mul(x, yx) + fix_mul(y, yy) for x, y in points],
        )
        if sizes is not None:
            moved = (list(map(scale, axis)) for (_, scale), axis in zip(wanted, moved, strict=True))
        return moved


@dataclass
class _Part:
    zone: Zone
    # The origin and the end of the width, as instructions left them.
    metrics: tuple[int, int]
    # Its size, which a scale changes.
    ems: tuple[int, int]
    asked: int | tuple


def _product(first, second) -> tuple[int, int, int, int]:
    """Two scales in 16.16, (xx, yx, xy, yy), one after the other."""
    ax, ay, bx, by = first
    xx, yx, xy, yy = second
    return (
        fix_mul(ax, xx) + fix_mul(ay, xy),
        fix_mul(ax, yx) + fix_mul(ay, yy),
        fix_mul(bx, xx) + fix_mul(by, xy),
        fix_mul(bx, yx) + fix_mul(by, yy),
    )


class _Links:
    """Which points instructions have placed by which others, in a glyph that is fitted to another width.

    A point follows its parent, or lies between two. Two points on the sides of a stem are partners, which move
    together so that the stem keeps its weight.
    """

    def __init__(self, zone: Zone, ratio: int):
        self.zone, self.ratio = zone, ratio
        self.parents: dict[int, tuple[int, int | None]] = {}
        self.partners: dict[int, int] = {}
        self.conflicts = False
        # How far each point has moved in the end; None until then.
        self.shifts: dict[int, int] | None = None
        self._turned: dict[int, bool] = {}

    def _depends(self, point, other) -> bool:
        """Whether a point is placed by another, if through more of them."""
        placing = {point}
        for _ in range(MOST_LINKS):
            placing = {parent for each in placing for parent in self.parents.get(each, ()) if parent is not None}
            if other in placing or not placing:
                return bool(placing)
        return True

    def link(self, parent, point, stem=False):
        """A point is placed by another; ``stem`` where the two are the sides of one."""
        if parent == point:
            return
        if self._depends(parent, point):
            self.conflicts = True
        elif point not in self.parents:
            # Of points above each other, the one that the others were placed by.
            across, over = self.zone.ux, self.parents.get(parent, (None,))[0]
            while over is not None and across[parent] == across[over]:
                parent, over = over, self.parents.get(over, (None,))[0]
            self.parents[point] = parent, None
        if stem and parent not in self.partners and self.partners.get(point) != parent:
            over = self.parents.get(parent, (None,))[0]
            if over is not None and self.partners.get(over) == parent:
                self.conflicts = True
            else:
                self.partners[parent] = point

    def between(self, first, point, second):
        """A point is placed between two others."""
        if len({first, point, second}) < 3:
            return
        if self._depends(first, point) or self._depends(second, point):
            self.conflicts = True
        elif point not in self.parents:
            self.parents[point] = first, second

    def is_stem(self, first, second, given: bool) -> bool:
        """Whether two points are the sides of a stem: ``given`` what the instruction says, unless they are neighbours."""
        ends, x, y = self.zone.ends, self.zone.ux, self.zone.uy
        contours = [next((i for i, end in enumerate(ends) if point <= end), None) for point in (first, second)]
        if None in contours:
            return False
        contour = contours[0]
        if contour != contours[1]:
            return given
        start, end = ends[contour - 1] + 1 if contour else 0, ends[contour]

        def around(point):
            return end if point == start else point - 1, start if point == end else point + 1

        if second not in around(first):
            return given

        def turns(point):
            before, after = around(point)
            return (x[point] - x[before]) * (y[after] - y[point]) < (y[point] - y[before]) * (x[after] - x[point])

        turn = turns(first)
        if turn != turns(second) or abs(x[second] - x[first]) * 2 < abs(y[second] - y[first]):
            return False
        return turn != self._misoriented(contour)

    def _misoriented(self, contour) -> bool:
        """Whether a contour runs the wrong way round for the ones that it lies in."""
        if contour not in self._turned:
            ends, x, y = self.zone.ends, self.zone.ux, self.zone.uy

            def sides(number):
                points = range(ends[number - 1] + 1 if number else 0, ends[number] + 1)
                return [(x[a], y[a], x[b], y[b]) for a, b in zip(points, [*points[1:], points[0]], strict=True)]

            own = sides(contour)
            area = sum(ax * by - bx * ay for ax, ay, bx, by in own)
            # From a little above and left of its leftmost point.
            left, low = min((ax, ay) for ax, ay, _, _ in own)
            left, low = left - 0.25, low + 0.1
            inside = False
            for number in range(len(ends)):
                for ax, ay, bx, by in sides(number) if number != contour else ():
                    if (ay > low) != (by > low) and ax + (low - ay) * (bx - ax) / (by - ay) < left:
                        inside = not inside
            self._turned[contour] = (area > 0) != inside
        return self._turned[contour]

    def _scaled(self, place, halves=1) -> int:
        """How far a point at a ``place``, counted in ``halves`` if two, moves with the width alone."""
        moved = place * (2 // halves) * (self.ratio - 0x10000)
        moved += 0x10000 if moved >= 0 else -0x10000
        return moved >> 17 if moved >= 0 else -(-moved >> 17)

    def settle(self):
        """Move the points, each after the ones that it is placed by."""
        zone, self.shifts = self.zone, {}
        x, first, shifts, settled = zone.x, zone.ox, self.shifts, set()
        count = len(zone.on)

        def shift(point):
            """How far a point moves that is placed by others that have been."""
            if count <= point <= count + 1:
                return self._scaled(x[point])
            if point not in self.parents:
                return self._scaled(x[point]) if self.conflicts else 0
            a, b = self.parents[point]
            if b is None:
                return shifts[a]
            one, other = shifts[a], shifts[b]
            if one == other:
                return one
            if first[a] == first[b]:
                return _truncated(one + other, 2)
            if first[b] < first[a]:
                a, b, one, other = b, a, other, one
            here = first[point]
            return _truncated((first[b] - here) * one + (here - first[a]) * other, first[b] - first[a])

        for each in range(count + 4):
            waiting = [each]
            while waiting:
                point = waiting[-1]
                if point in settled:
                    waiting.pop()
                    continue
                ahead = [a for a in self.parents.get(point, ()) if a is not None and a not in settled]
                if ahead:
                    waiting += ahead
                    continue
                waiting.pop()
                moved = shift(point)
                settled.add(point)
                parent, second = self.parents.get(point, (None, None))
                partner = self.partners.get(point)
                if partner is None or partner in settled:
                    if self.conflicts and second is None and (parent is None or first[point] != first[parent]):
                        moved = self._scaled(x[point])
                    if parent is not None:
                        x[point] += moved
                else:
                    if parent is None or second is None:
                        moved = self._scaled(x[partner] + x[point], 2)
                    x[point] += moved
                    x[partner] += moved
                    settled.add(partner)
                    shifts[partner] = moved
                shifts[point] = moved


def _truncated(value, divisor) -> int:
    quotient = abs(value) // abs(divisor)
    return quotient if (value < 0) == (divisor < 0) else -quotient


# Rounding down to whole pixels, as ``_Run.rounding`` has it.
ROUND_DOWN = 64 * 256, 0, 0


def _times(first, second) -> int:
    """The product of two 26.6 values."""
    product = first * second
    small = max(abs(first), abs(second)) < 0xB505  # Halves go up while the product fits.
    return int32(product + 32 >> 6 if small else divide(product, 64))


def _along(value, distance) -> int:
    """A distance by a 2.14 value."""
    return (value * distance >> 13) + 1 >> 1


class _Run:
    """One run of a program: its stack, and the state that its instructions work with."""

    def __init__(self, size: _Size, zone, state, storage, controls, *, twilight=None, ratio=None):
        self.size, self.kind = size, size.kind
        self.glyph, self.twilight = zone, zone if twilight is None else twilight
        self.state, self.storage, self.controls = state, storage, controls
        # Whether it is a glyph's own program, and that of parts put together.
        self.fits, self.composite = ratio is not None, False
        compatible = self.fits and self.kind.cleartype and self.kind.compatible
        self.links = _Links(zone, ratio) if compatible else None
        self.stack: list[int] = []
        self.references, self.zones = [0, 0, 0], [zone] * 3
        self.count, self.line = 1, None
        self.interpolated = 0
        # The period in 256ths, phase and threshold that distances are rounded by, or None.
        self.rounding, self.fine_rounding = None, None
        # Whether the projection was set by a line or numbers alone: ``ROUND_DOWN`` is to whole pixels then.
        self.slanted = False
        self.known, self.depth, self.steps = False, 0, 0
        self.projection = self.first_projection = self.freedom = ACROSS
        self._aim()
        self._round_by(64, 0, 32)

    def start(self, code: bytes):
        if code:
            self._execute(_program(code), 0)

    def finish(self):
        if self.links is not None and self.links.shifts is None:
            self.links.settle()

    def _execute(self, program, at):
        handlers, values = program.handlers, program.values
        above, self.program = getattr(self, "program", None), program
        self.depth += 1
        if self.depth > MOST_CALLS:
            raise ProgramError("Functions that call each other without end")
        while (handler := handlers[at]) is not None:
            self.at = at
            following = handler(self, values[at])
            at = at + 1 if following is None else following
        self.depth -= 1
        self.program = above

    def _charge(self, steps):
        self.steps += steps
        if self.steps > MOST_STEPS:
            raise ProgramError("Instructions without end")

    # What instructions take

    def _point(self, zone) -> int:
        point = self.stack.pop()
        if not 0 <= point < len(zone.x):
            raise ProgramError("No such point")
        return point

    def _points(self, zone):
        count, self.count = self.count, 1
        return [self._point(zone) for _ in range(count)]

    def _reference(self, number, zone) -> int:
        point = self.references[number]
        if not 0 <= point < len(zone.x):
            raise ProgramError("No such point")
        return point

    def _entry(self, values) -> int:
        entry = self.stack.pop()
        if not 0 <= entry < len(values):
            raise ProgramError("No such value")
        return entry

    # Vectors, distances and rounding

    def _aim(self):
        """Settle what follows from the vectors."""
        (px, py), (fx, fy) = self.projection, self.freedom
        self.dot = (fx * px + 0x2000 >> 14) + (fy * py + 0x2000 >> 14)
        if abs(self.dot) < 0x400:
            self.dot = -ONE if self.dot < 0 else ONE
        # Whether distances are finer than whole pixels.
        self.fine = self.kind.cleartype and self.projection != (ACROSS if self.kind.vertical else UP)
        self.sixteenths = self.fine and (self.fits or self.size.native)

    @staticmethod
    def _measure(vector, dx, dy) -> int:
        if vector == ACROSS:
            return dx
        if vector == UP:
            return dy
        return _along(vector[0], dx) + _along(vector[1], dy)

    def _distance(self, zone, point, other, reference) -> int:
        """How far a point is from a reference now."""
        return self._measure(self.projection, zone.x[point] - other.x[reference], zone.y[point] - other.y[reference])

    def _first_distance(self, zone, point, other, reference) -> int:
        """How far it was once it was scaled."""
        return self._measure(
            self.first_projection, zone.ox[point] - other.ox[reference], zone.oy[point] - other.oy[reference]
        )

    def _design_distance(self, zone, point, other, reference) -> int:
        """How far it was, scaled at once from font units where it has any."""
        if zone is self.twilight or other is self.twilight or zone.assembled:
            return self._first_distance(zone, point, other, reference)
        dx, dy = zone.ux[point] - other.ux[reference], zone.uy[point] - other.uy[reference]
        if self.size.equal:
            return self.size.scale(self._measure(self.first_projection, dx, dy))
        across, up = self.size.scales
        return self._measure(self.first_projection, across(dx), up(dy))

    def _part_of(self, along, distance) -> int:
        """A distance along the projection by the freedom vector's part ``along`` an axis."""
        if along == self.dot:
            return distance
        return _along(along, distance) if self.dot == ONE else divide(along * distance, self.dot)

    def _move(self, zone, point, distance):
        across, up = self.freedom
        if across:
            if self.dot in (ONE, across):
                zone.x[point] += self._part_of(across, distance)
            else:
                # Windows rounds this up where it is negative, unlike the way up.
                zone.x[point] += _truncated(across * distance + abs(self.dot) // 2, self.dot)
            zone.moved[point] |= MOVED_ACROSS
        if up:
            zone.y[point] += self._part_of(up, distance)
            zone.moved[point] |= MOVED_UP

    def _place(self, point, x, y):
        """Give a twilight point its first place."""
        zone = self.twilight
        zone.ox[point] = zone.x[point] = x
        zone.oy[point] = zone.y[point] = y

    def _round_by(self, period, phase, threshold, *, fine=True):
        self.rounding = self.fine_rounding = period * 256, phase, threshold
        if fine:
            self.fine_rounding = period * 16, phase >> 4, threshold >> 4

    def _rounded(self, distance) -> int:
        fine = self.sixteenths
        if fine and self.slanted and self.rounding == ROUND_DOWN and not self.size.native:
            fine = False
        rounding = self.fine_rounding if fine else self.rounding
        if rounding is None:
            return distance
        period, phase, threshold = rounding
        size = -distance if distance < 0 else distance
        size = ((size - phase + threshold << 8) // period * period >> 8) + phase
        if size < 0 and distance:
            size = phase
        return -size if distance < 0 else size

    def _single(self, distance) -> int:
        """A distance, or the single width if it is near that."""
        state = self.state
        if state.single_cut_in:
            width = fix_mul(state.single_width, self._ratio())
            if abs(abs(distance) - width) < state.single_cut_in:
                return -width if distance < 0 else width
        return distance

    def _ratio(self) -> int:
        """The scale along the projection as a share of the larger one."""
        across, up = self.size.ratios
        x, y = self.projection
        if across == up or not y:
            return across
        if not x:
            return up
        squares = (
            fix_mul((part * part + 0x2000 >> 14) << 2, fix_mul(ratio, ratio)) for part, ratio in ((x, across), (y, up))
        )
        return min(round((sum(squares) * 0x10000) ** 0.5), 0x10000)

    def _control(self, entry) -> int:
        if not 0 <= entry < len(self.controls):
            raise ProgramError("No such control value")
        return fix_mul(self.controls[entry], self._ratio())

    def _pixels_per_em(self) -> int:
        return fix_mul(self.size.pixels_per_em, self._ratio())

    def _noted(self, zone) -> bool:
        """Whether what places a point has to be known."""
        return self.links is not None and zone is self.glyph and self.fine

    def _note(self, reference, point, *, stem=False):
        """A point is placed by a reference, or between the points of the line that the projection has its angle from."""
        if self.line is not None:
            first, second = self.line
            x = self.glyph.ux
            if min(x[first], x[second]) <= x[point] <= max(x[first], x[second]):
                self.links.between(first, point, second)
                return
        self.links.link(reference, point, stem)

    # The stack and the flow

    def fails(self, _):
        raise ProgramError("An instruction without its end")

    def push(self, values):
        self.stack += values
        if len(self.stack) > self.size.font.most_on_stack:
            raise ProgramError("More on the stack than the font asks room for")

    @_handles(0x20)
    def dup(self, _):
        self.push([self.stack[-1]])

    @_handles(0x21)
    def pop(self, _):
        self.stack.pop()

    # DEBUG aside, those that pop a value which means nothing.
    for _opcode in (0x7E, 0x7F):
        _handles(_opcode)(pop)
    del _opcode

    @_handles(0x22)
    def clear(self, _):
        self.stack.clear()

    @_handles(0x23)
    def swap(self, _):
        stack = self.stack
        stack[-1], stack[-2] = stack[-2], stack[-1]

    @_handles(0x24)
    def depth_of_stack(self, _):
        self.push([len(self.stack)])

    def _above(self) -> int:
        above = self.stack.pop()
        if above <= 0:
            raise ProgramError("No such value on the stack")
        return -above

    @_handles(0x25)
    def cindex(self, _):
        self.stack.append(self.stack[self._above()])

    @_handles(0x26)
    def mindex(self, _):
        self.stack.append(self.stack.pop(self._above()))

    @_handles(0x8A)
    def roll(self, _):
        self.stack.append(self.stack.pop(-3))

    @_handles(FDEF)
    @_handles(IDEF)
    def define(self, value):
        if self.fits:
            raise ProgramError("A definition in a glyph")
        following, known = value
        opcode = self.program.code[self.program.offsets[self.at]]
        number, font = self.stack.pop(), self.size.font
        if opcode == FDEF:
            definitions, fits = self.size.functions, 0 <= number < font.functions
        else:
            definitions = self.size.definitions
            fits = number in definitions or len(definitions) < font.definitions
        if not fits:
            raise ProgramError("More definitions than the font asks room for")
        definitions[number] = self.program, self.at + 1, following - self.at, known
        return following

    @_handles(ENDF)
    def end(self, _):
        # Past the last instruction, which returns.
        return len(self.program.handlers) - 1

    def _call(self, definition, times=1):
        program, at, length, known = definition
        before, self.known = self.known, known
        for _ in range(times):
            self._charge(length)
            self._execute(program, at)
        self.known = before

    @_handles(0x2B)
    def call(self, _):
        self._call(self.size.functions[self.stack.pop()])

    @_handles(0x2A)
    def loop_call(self, _):
        definition = self.size.functions[self.stack.pop()]
        self._call(definition, self.stack.pop())

    def defined(self, opcode):
        """An opcode that only the font gives a meaning."""
        self._call(self.size.definitions[opcode])

    @_handles(IF)
    def when(self, otherwise):
        return None if self.stack.pop() else otherwise

    @_handles(ELSE)
    def otherwise(self, end):
        return end

    @_handles(EIF)
    @_handles(0x6C, range(4))  # NROUND, whose engine compensation is nothing.
    def nothing(self, _):
        pass

    def _jump(self, offset):
        program = self.program
        number = program.numbers[program.offsets[self.at] + offset]
        self._charge(max(self.at - number, 0))
        if number == self.at:
            raise ProgramError("A jump to itself")
        return number

    @_handles(0x1C)
    def jump(self, _):
        return self._jump(self.stack.pop())

    @_handles(0x78, (True, False))
    def jump_when(self, wanted):
        condition, offset = self.stack.pop(), self.stack.pop()
        return self._jump(offset) if bool(condition) == wanted else None

    # Numbers

    @_handles(0x50, ("__lt__", "__le__", "__gt__", "__ge__", "__eq__", "__ne__"))
    def compare(self, how):
        second, first = self.stack.pop(), self.stack.pop()
        self.stack.append(int(getattr(first, how)(second)))

    @_handles(0x56, (True, False))
    def odd(self, wanted):
        self.stack.append(int((self._rounded(self.stack.pop()) & 127 == 64) == wanted))

    @_handles(0x5A)
    def both(self, _):
        second, first = self.stack.pop(), self.stack.pop()
        self.stack.append(int(bool(first and second)))

    @_handles(0x5B)
    def either(self, _):
        second, first = self.stack.pop(), self.stack.pop()
        self.stack.append(int(bool(first or second)))

    @_handles(0x5C)
    def invert(self, _):
        self.stack.append(int(not self.stack.pop()))

    @_handles(0x60)
    def add(self, _):
        second, first = self.stack.pop(), self.stack.pop()
        self.stack.append(int32(first + second))

    @_handles(0x61)
    def subtract(self, _):
        second, first = self.stack.pop(), self.stack.pop()
        self.stack.append(int32(first - second))

    @_handles(0x62)
    def divide(self, _):
        second, first = self.stack.pop(), self.stack.pop()
        self.stack.append(int32(_truncated(first * 64, second)))

    @_handles(0x63)
    def multiply(self, _):
        second, first = self.stack.pop(), self.stack.pop()
        self.stack.append(_times(first, second))

    @_handles(0x64)
    def absolute(self, _):
        self.stack.append(abs(self.stack.pop()))

    @_handles(0x65)
    def negate(self, _):
        self.stack.append(-self.stack.pop())

    @_handles(0x66)
    def floor(self, _):
        self.stack.append(self.stack.pop() & -64)

    @_handles(0x67)
    def ceiling(self, _):
        self.stack.append(self.stack.pop() + 63 & -64)

    @_handles(0x68, range(4))
    def round(self, _):
        self.stack.append(self._rounded(self.stack.pop()))

    @_handles(0x8B, (max, min))
    def choose(self, which):
        second, first = self.stack.pop(), self.stack.pop()
        self.stack.append(which(first, second))

    # The state

    @_handles(0x00, ((UP, 3), (ACROSS, 3), (UP, 1), (ACROSS, 1), (UP, 2), (ACROSS, 2)))
    def axis(self, value):
        vector, which = value
        if which & 1:
            self.projection = self.first_projection = vector
            self.line, self.slanted = None, False
        if which & 2:
            self.freedom = vector
        self._aim()

    @staticmethod
    def _unit(dx, dy, *, turned=False):
        """A 2.14 vector of length 1, ``turned`` a quarter anticlockwise."""
        length = hypot(dx, dy)
        if not length:
            return ACROSS
        x, y = (floor(part / length * ONE + 0.5) for part in (dx, dy))
        return (-y, x) if turned else (x, y)

    def _line(self):
        zone, other = self.zones[2], self.zones[1]
        first = self._point(zone)
        return zone, first, other, self._point(other)

    @_handles(0x06, ((False, True), (True, True), (False, False), (True, False)))
    def to_line(self, value):
        turned, projects = value
        zone, first, other, second = self._line()
        vector = self._unit(other.x[second] - zone.x[first], other.y[second] - zone.y[first], turned=turned)
        if projects:
            self.projection = self.first_projection = vector
            self.line, self.slanted = (first, second) if zone is other is self.glyph else None, True
        else:
            self.freedom = vector
        self._aim()

    @_handles(0x86, (False, True))
    def to_both_lines(self, turned):
        zone, first, other, second = self._line()
        self.first_projection = self._unit(
            other.ox[second] - zone.ox[first], other.oy[second] - zone.oy[first], turned=turned
        )
        self.projection = self._unit(other.x[second] - zone.x[first], other.y[second] - zone.y[first], turned=turned)
        self.line, self.slanted = (first, second) if zone is other is self.glyph else None, False
        self._aim()

    @_handles(0x0A, (True, False))
    def from_stack(self, projects):
        y, x = self.stack.pop(), self.stack.pop()
        vector = self._unit(x, y)
        if projects:
            self.projection = self.first_projection = vector
            self.line, self.slanted = None, True
        else:
            self.freedom = vector
        self._aim()

    @_handles(0x0C, ("projection", "freedom"))
    def vector(self, name):
        self.push(getattr(self, name))

    @_handles(0x0E)
    def freedom_to_projection(self, _):
        self.freedom = self.projection
        self._aim()
        # Exactly, though the product of the rounded parts may be a little off.
        self.dot = ONE

    @_handles(0x10, range(3))
    def set_reference(self, number):
        self.references[number] = self.stack.pop()

    @_handles(0x13, ((0,), (1,), (2,), (0, 1, 2)))
    def set_zone(self, numbers):
        zone = self.stack.pop()
        if zone not in (0, 1):
            raise ProgramError("No such zone")
        for number in numbers:
            self.zones[number] = self.glyph if zone else self.twilight

    @_handles(0x17)
    def set_loop(self, _):
        self.count = self.stack.pop()
        if self.count < 0:
            raise ProgramError("A loop of less than nothing")

    @_handles(0x18, ((64, 0, 32), (64, 32, 32)))
    @_handles(0x3D, ((32, 0, 16),))
    @_handles(0x7C, ((64, 0, 63), (64, 0, 0)))
    def set_rounding(self, rounding):
        self._round_by(*rounding)

    @_handles(0x7A)
    def round_off(self, _):
        self.rounding = self.fine_rounding = None

    # The grids of SROUND and S45ROUND in 256ths, by the first two bits of what they take.
    @_handles(0x76, ((0x2000, 0x4000, 0x8000), (0x16A3, 0x2D47, 0x5A8E)))
    def super_round(self, periods):
        asked = self.stack.pop()
        period = periods[(asked & 0xC0) >> 6]
        whole = period + 0x80 >> 8
        phase = whole * (asked >> 4 & 3) + 2 >> 2
        threshold = (whole * ((asked & 15) - 4) + 4 >> 3) if asked & 15 else whole - 1
        self.rounding = self.fine_rounding = period, phase, threshold

    @_handles(0x1A)
    def set_least(self, _):
        self.state.least = self.stack.pop()

    @_handles(0x1D)
    def set_cut_in(self, _):
        self.state.cut_in = self.stack.pop()

    @_handles(0x1E)
    def set_single_cut_in(self, _):
        self.state.single_cut_in = self.stack.pop()

    @_handles(0x1F)
    def set_single_width(self, _):
        self.state.single_width = self.size.scale(self.stack.pop())

    @_handles(0x4D, (True, False))
    def set_flips(self, flips):
        self.state.flips = flips

    @_handles(0x5E)
    def set_delta_base(self, _):
        self.state.delta_base = self.stack.pop()

    @_handles(0x5F)
    def set_delta_shift(self, _):
        shift = self.stack.pop()
        if not 0 <= shift <= 6:
            raise ProgramError("No such delta shift")
        self.state.delta_shift = shift

    @_handles(0x8E)
    def control_instructions(self, _):
        which, value = self.stack.pop(), self.stack.pop()
        if not self.fits:
            # Only the control value program decides on it.
            if which == 1:
                self.size.off = bool(value & 1)
            elif which == 2:
                self.size.anew = bool(value & 2)
            elif which == 3:
                self.size.native = bool(value & 4)
                self._aim()

    @_handles(0x85)
    def ask_for_dropout_control(self, _):
        # A negative number also sets all the bits of SCANTYPE's.
        self.state.asked = self.state.asked & -0x10000 | self.stack.pop()

    @_handles(0x8D)
    def set_scan_type(self, _):
        self.state.asked = self.stack.pop() << 16 | self.state.asked & 0xFFFF

    @_handles(0x4B, (1, 64))
    def size_of_em(self, units):
        self.push([self._pixels_per_em() * units])

    @_handles(0x88)
    def info(self, _):
        asked, kind = self.stack.pop(), self.kind
        # The shares of ClearType besides these are never said of text.
        given = {
            1: kind.rotated,
            2: kind.stretched,
            3: True,
            4: True,
            5: kind.gray,
            6: kind.cleartype,
            7: kind.cleartype and kind.compatible,
            8: kind.cleartype and kind.vertical,
            11: kind.cleartype and kind.symmetric,
        }
        answer = sum(0x80 << bit for bit, yes in given.items() if yes and asked >> bit & 1)
        self.stack.append(answer | (VERSION if asked & 1 else 0))

    @_handles(0x91)
    def variation(self, _):
        if not self.size.font.coordinates:
            self.defined(0x91)
        else:
            self.push(self.size.font.coordinates)

    # Values

    @_handles(0x42)
    def write_storage(self, _):
        value = self.stack.pop()
        self.storage[self._entry(self.storage)] = value

    @_handles(0x43)
    def read_storage(self, _):
        self.stack.append(self.storage[self._entry(self.storage)])

    @_handles(0x44)
    def write_control(self, _):
        value = self.stack.pop()
        self._keep_control(self._entry(self.controls), value)

    def _keep_control(self, entry, value):
        ratio = self._ratio()
        self.controls[entry] = value if ratio == 0x10000 else fix_div(value, ratio)

    @_handles(0x70)
    def write_control_units(self, _):
        value = self.stack.pop()
        self.controls[self._entry(self.controls)] = self.size.scale(value)

    @_handles(0x45)
    def read_control(self, _):
        self.stack.append(self._control(self.stack.pop()))

    @_handles(0x73, range(0, 48, 16))
    def delta_controls(self, base):
        for entry, distance in self._deltas(base):
            self._keep_control(entry, self._control(entry) + distance)

    def _deltas(self, base):
        """What a delta instruction moves at this size: (number, distance) each."""
        state, pixels = self.state, self._pixels_per_em() - self.state.delta_base - base
        found = []
        for _ in range(self.stack.pop()):
            number, asked = self.stack.pop(), self.stack.pop()
            if asked >> 4 == pixels:
                steps = (asked & 15) - 8
                found.append((number, (steps + (steps >= 0)) * 64 >> state.delta_shift))
        return found

    # Points

    @_handles(0x46, (False, True))
    def coordinate(self, first):
        zone = self.zones[2]
        point = self._point(zone)
        if first:
            self.stack.append(self._measure(self.first_projection, zone.ox[point], zone.oy[point]))
        else:
            self.stack.append(self._measure(self.projection, zone.x[point], zone.y[point]))

    @_handles(0x48)
    def set_coordinate(self, _):
        zone, place = self.zones[2], self.stack.pop()
        point = self._point(zone)
        self._move(zone, point, place - self._measure(self.projection, zone.x[point], zone.y[point]))
        if zone is self.twilight:
            zone.ox[point], zone.oy[point] = zone.x[point], zone.y[point]

    @_handles(0x49, (False, True))
    def measure(self, first):
        zone, other = self.zones[0], self.zones[1]
        reference = self._point(other)
        point = self._point(zone)
        self.stack.append((self._design_distance if first else self._distance)(zone, point, other, reference))

    @_handles(0x0F)
    def intersect(self, _):
        zone_b, zone_a, zone = self.zones
        b1, b0 = self._point(zone_b), self._point(zone_b)
        a1, a0 = self._point(zone_a), self._point(zone_a)
        point = self._point(zone)
        ax, ay, bx, by = zone_a.x[a0], zone_a.y[a0], zone_b.x[b0], zone_b.y[b0]
        adx, ady = zone_a.x[a1] - ax, zone_a.y[a1] - ay
        bdx, bdy = zone_b.x[b1] - bx, zone_b.y[b1] - by
        if self.links is not None and zone is self.glyph:
            # The line that is more upright.
            upright = abs(_times(adx, bdy)) < abs(_times(ady, bdx))
            first, second = (a0, a1) if upright else (b0, b1)
            self.links.between(first, point, second)
        zone.moved[point] |= MOVED_ACROSS | MOVED_UP
        # The place is rounded along the first line, a.
        if not bdy and not adx:
            x, y = ax, by
        elif not bdx and not ady:
            x, y = bx, ay
        else:
            if not bdy:
                share, whole = ay - by, -ady
            elif not bdx:
                share, whole = ax - bx, -adx
            elif abs(bdx) < abs(bdy):
                share = bx - ax + divide((ay - by) * bdx, bdy)
                whole = adx - divide(ady * bdx, bdy)
            else:
                share = ay - by - divide((ax - bx) * bdy, bdx)
                whole = divide(adx * bdy, bdx) - ady
            if whole:
                x, y = ax + divide(adx * share, whole), ay + divide(ady * share, whole)
            else:
                x = (adx >> 1) + bx + (bdx >> 1) + ax >> 1
                y = (ady >> 1) + by + (bdy >> 1) + ay >> 1
        zone.x[point], zone.y[point] = int32(x), int32(y)

    @_handles(0x27)
    def align_points(self, _):
        zone, other = self.zones[1], self.zones[0]
        first = self._point(zone)
        second = self._point(other)
        half = _truncated(self._distance(other, second, zone, first), 2)
        self._move(zone, first, half)
        self._move(other, second, -half)

    @_handles(0x29)
    def untouch(self, _):
        zone, (across, up) = self.zones[0], self.freedom
        zone.moved[self._point(zone)] &= ~(MOVED_ACROSS * bool(across) | MOVED_UP * bool(up))

    @_handles(0x2E, (False, True))
    def touch(self, rounds):
        zone = self.zones[0]
        point = self._point(zone)
        place = self._measure(self.projection, zone.x[point], zone.y[point])
        self._move(zone, point, self._rounded(place) - place if rounds else 0)
        self.references[:2] = point, point

    @_handles(0x3E, (False, True))
    def place_by_control(self, rounds):
        zone, wanted = self.zones[0], self._control(self.stack.pop())
        point = self._point(zone)
        if zone is self.twilight:
            self._place(point, _along(self.projection[0], wanted), _along(self.projection[1], wanted))
        place = self._measure(self.projection, zone.x[point], zone.y[point])
        if rounds:
            wanted = self._rounded(place if abs(wanted - place) > self.state.cut_in else wanted)
        self._move(zone, point, wanted - place)
        self.references[:2] = point, point

    @_handles(0x3A, (False, True))
    def place_by_distance(self, sets):
        zone, other, wanted = self.zones[1], self.zones[0], self.stack.pop()
        point, reference = self._point(zone), self._reference(0, other)
        if self._noted(zone):
            self.links.link(reference, point, self.links.is_stem(reference, point, True))
        if zone is self.twilight:
            across, up = (_along(part, wanted) for part in self.projection)
            self._place(point, other.ox[reference] + across, other.oy[reference] + up)
        if self.fine and not self.size.native:
            before = self._first_distance(zone, point, other, reference)
            if before and abs(wanted - before) * 16 > self.state.cut_in:
                wanted = before
        self._move(zone, point, wanted - self._distance(zone, point, other, reference))
        self.references[1:] = self.references[0], point
        if sets:
            self.references[0] = point

    @_handles(0x3C)
    def align_to_reference(self, _):
        zone, other = self.zones[1], self.zones[0]
        reference = self._reference(0, other)
        for point in self._points(zone):
            if self._noted(zone):
                self._note(reference, point)
            self._move(zone, point, -self._distance(zone, point, other, reference))

    @_handles(0xC0, range(32))
    def place_by_design(self, how):
        zone, other = self.zones[1], self.zones[0]
        point, reference = self._point(zone), self._reference(0, other)
        if self._noted(zone):
            self._note(reference, point)
        wanted = before = self._single(self._design_distance(zone, point, other, reference))
        if how & 4:
            wanted = self._rounded(wanted)
        self._place_from(zone, point, other, reference, wanted, before, how)

    @_handles(0xE0, range(32))
    def place_by_control_distance(self, how):
        zone, other, entry = self.zones[1], self.zones[0], self.stack.pop()
        point, reference = self._point(zone), self._reference(0, other)
        # An entry of -1 stands for none.
        wanted = self._single(self._control(entry) if entry != -1 else 0)
        if self._noted(zone):
            self.links.link(reference, point, self.links.is_stem(reference, point, how & 3 == 1))
        if zone is self.twilight:
            across, up = (_along(part, wanted) for part in self.projection)
            self._place(point, other.ox[reference] + across, other.oy[reference] + up)
        before = self._first_distance(zone, point, other, reference)
        if self.state.flips and (before ^ wanted) < 0:
            wanted = -wanted
        # ClearType tells the two apart sixteen times as well, also where it doesn't round.
        tells = how & 4 or self.fine and not self.size.native
        if tells and abs(wanted - before) * (16 if self.fine else 1) > self.state.cut_in:
            wanted = before
        if how & 4:
            wanted = self._rounded(wanted)
        self._place_from(zone, point, other, reference, wanted, before, how)

    def _place_from(self, zone, point, other, reference, wanted, before, how):
        """Place a point at a distance from a reference, and at least the smallest one if it says so."""
        if how & 8:
            least = _truncated(self.state.least, 2) if self.fine else self.state.least
            wanted = min(wanted, -least) if before < 0 else max(wanted, least)
        self._move(zone, point, wanted - self._distance(zone, point, other, reference))
        self.references[1:] = self.references[0], point
        if how & 16:
            self.references[0] = point

    @_handles(0x39)
    def interpolate(self, _):
        first, second, zone = self.zones
        a, b = self._reference(1, first), self._reference(2, second)
        plain = self.twilight in self.zones or self.glyph.assembled
        names = ("ox", "oy") if plain else ("ux", "uy")
        (ax, ay), (bx, by), (xs, ys) = ([getattr(each, name) for name in names] for each in (first, second, zone))
        ax, ay = ax[a], ay[a]
        design = self._measure(self.first_projection, bx[b] - ax, by[b] - ay)
        now = self._distance(second, b, first, a)
        for point in self._points(zone):
            if self._noted(zone):
                self.links.between(a, point, b)
            wanted = self._measure(self.first_projection, xs[point] - ax, ys[point] - ay)
            if design:
                wanted = int32(divide(wanted * now, design))
            elif not plain:
                wanted = self.size.scale(wanted)
            self._move(zone, point, wanted - self._distance(zone, point, first, a))

    def _reference_moved(self, first):
        """The reference that instructions shift points by, with how far that has moved across and up."""
        zone = self.zones[0 if first else 1]
        point = self._reference(1 if first else 2, zone)
        distance = self._measure(self.projection, zone.x[point] - zone.ox[point], zone.y[point] - zone.oy[point])
        return zone, point, *(self._part_of(part, distance) if part else 0 for part in self.freedom)

    def _shift(self, zone, point, dx, dy, *, touches=True):
        across, up = self.freedom
        if across:
            zone.x[point] += dx
            zone.moved[point] |= MOVED_ACROSS * touches
        if up:
            zone.y[point] += dy
            zone.moved[point] |= MOVED_UP * touches

    @_handles(0x32, (False, True))
    def shift_points(self, first):
        _, reference, dx, dy = self._reference_moved(first)
        zone = self.zones[2]
        for point in self._points(zone):
            if self._noted(zone):
                self.links.link(reference, point)
            self._shift(zone, point, dx, dy)

    @_handles(0x34, (False, True))
    def shift_contour(self, first):
        contour = self.stack.pop()
        source, reference, dx, dy = self._reference_moved(first)
        zone = self.zones[2]
        if zone is self.twilight or not 0 <= contour < len(zone.ends):
            raise ProgramError("No such contour")
        if self.links is not None and self.links.shifts is None and source is self.glyph:
            self.finish()
            dx += self.links.shifts[reference]
        points = range(zone.ends[contour - 1] + 1 if contour else 0, zone.ends[contour] + 1)
        self._shift_all(zone, points, source, reference, dx, dy, touches=True)

    @_handles(0x36, (False, True))
    def shift_zone(self, first):
        zone = {0: self.twilight, 1: self.glyph}[self.stack.pop()]
        source, reference, dx, dy = self._reference_moved(first)
        points = range(len(zone.x) if zone is self.twilight else len(zone.on))
        self._shift_all(zone, points, source, reference, dx, dy, touches=False)

    def _shift_all(self, zone, points, source, reference, dx, dy, *, touches):
        self._charge(len(points))
        for point in points:
            if zone is not source or point != reference:
                self._shift(zone, point, dx, dy, touches=touches)

    def _may_move(self, zone, point) -> bool:
        """Whether instructions that move points at one size do so: in ClearType only up, and only points that were
        moved before, unless they fit parts to each other or the font takes ClearType as it is."""
        if not self.kind.cleartype or self.size.native:
            return True
        upward, mark = (ACROSS, MOVED_ACROSS) if self.kind.vertical else (UP, MOVED_UP)
        return self.projection == upward and (
            self.composite or bool(zone.moved[point] & mark and not self.interpolated & mark)
        )

    @_handles(0x5D, (0,))
    @_handles(0x71, (16, 32))
    def delta_points(self, base):
        zone = self.zones[0]
        for point, distance in self._deltas(base):
            if not 0 <= point < len(zone.x):
                raise ProgramError("No such point")
            if self._may_move(zone, point):
                self._move(zone, point, distance)

    @_handles(0x38)
    def shift_by_pixels(self, _):
        zone, distance = self.zones[2], self.stack.pop()
        dx, dy = (_along(part, distance) for part in self.freedom)
        for point in self._points(zone):
            if not self.known or self._may_move(zone, point):
                self._shift(zone, point, dx, dy)

    @_handles(0x80)
    def flip_points(self, _):
        for point in self._points(self.glyph):
            self.glyph.on[point] ^= 1

    @_handles(0x81, (1, 0))
    def flip_range(self, on):
        last, first = self._point(self.glyph), self._point(self.glyph)
        self._charge(max(last - first, 0))
        for point in range(first, last + 1):
            self.glyph.on[point] = on

    @_handles(0x30, (MOVED_UP, MOVED_ACROSS))
    def interpolate_untouched(self, mark):
        zone = self.glyph
        across = mark == MOVED_ACROSS
        if across:
            self.finish()
        self.interpolated |= mark
        self._charge(len(zone.on))
        now, first, design = (zone.x, zone.ox, zone.ux) if across else (zone.y, zone.oy, zone.uy)
        if zone.assembled:
            design = first
        start = 0
        for end in zone.ends:
            moved = [point for point in range(start, end + 1) if zone.moved[point] & mark]
            for a, b in zip(moved, [*moved[1:], *moved[:1]], strict=True):
                points = range(a + 1, b) if a < b else [*range(a + 1, end + 1), *range(start, b)]
                if points:
                    _interpolated(points, a, b, now, first, design)
            start = end + 1


def _interpolated(points, a, b, now, first, design):
    """Place the points between two that instructions have moved."""
    low, high = (a, b) if design[a] < design[b] else (b, a)
    origin, place, span = design[low], now[low], design[high] - design[low]
    lowest, highest = first[low], first[high]
    before, after = place - lowest, now[high] - highest
    stretched = now[high] - place
    half = span >> 1
    share = fix_div(stretched, span) if span >= 0x8000 or stretched >= 0x8000 else None
    for point in points:
        at = first[point]
        if not span or at <= lowest and at < highest:
            now[point] = at + before
        elif at >= highest:
            now[point] = at + after
        elif share is not None:
            now[point] = fix_mul(design[point] - origin, share) + place
        else:
            now[point] = _truncated((design[point] - origin) * stretched + half, span) + place


class FontPrograms:
    """The programs of a TrueType font, and its glyphs as they fit them."""

    # The sizes that it keeps, which take their programs some time.
    KEPT = 16

    def __init__(
        self,
        glyph: Callable[[int], bytes],
        count: int,
        metrics,
        units_per_em: int,
        *,
        font_program: bytes = b"",
        control_program: bytes = b"",
        controls=(),
        storage: int = 0,
        twilight: int = 0,
        stack: int = 0xFFFF,
        functions: int = 0xFFFF,
        definitions: int = 0xFFFF,
        coordinates: tuple[int, ...] = (),
    ):
        """``glyph`` gives the data of each of ``count`` glyphs, and ``metrics`` are their widths and left side
        bearings. ``storage`` to ``definitions`` are the room that the font asks for, and programs that need more fail.
        ``coordinates`` are the place of a variable font's style, in 2.14."""
        self._glyph, self.count, self._metrics = glyph, count, metrics
        self.units_per_em = units_per_em
        self.font_program, self.control_program = font_program, control_program
        self.controls, self.storage, self.twilight = tuple(controls), storage, twilight
        self.most_on_stack, self.functions, self.definitions = max(stack, 1), functions, definitions
        self.coordinates = coordinates
        self._sizes: OrderedDict = OrderedDict()
        self._lock = Lock()

    def __getstate__(self):
        return vars(self) | {"_sizes": OrderedDict(), "_lock": None}

    def __setstate__(self, state):
        vars(self).update(state, _lock=Lock())

    def glyph(self, index: int) -> bytes:
        return self._glyph(index) if 0 <= index < self.count else b""

    def advance(self, index: int) -> int:
        return self._metrics[index][0] if index < len(self._metrics) else 0

    def bearing(self, index: int) -> int:
        return self._metrics[index][1] if index < len(self._metrics) else 0

    def _size(self, ems, kind) -> _Size | None:
        """The programs at a size, None where they fail."""
        key = ems, kind
        if key not in self._sizes:
            try:
                size = _Size(self, ems, kind)
            except FAILURES:
                size = None
            self._sizes[key] = size
            if len(self._sizes) > self.KEPT:
                self._sizes.popitem(last=False)
        self._sizes.move_to_end(key)
        return self._sizes[key]

    def fitted(self, index: int, ems: tuple[int, int], kind: Kind, grids, *, bold: bool = False) -> Fitted | None:
        """A glyph at a size in 16.16 pixels per em across and up, or None where programs fail.

        ``grids`` are what ``offset_grids`` gives. ``bold`` letters are made so after their instructions.
        """
        with self._lock:
            size = self._size(ems, kind)
            if size is None:
                return None
            try:
                return size.glyph(
                    index, grids, self._fit(index, ems, kind, grids, bold) if kind.compatible else 0x10000
                )
            except FAILURES:
                return None

    def asked(self, index: int | None, ems: tuple[int, int], kind: Kind, grids, *, bold: bool = False) -> int | tuple:
        """What programs ask of the scan of a glyph that they fit; see ``dropout_control``.

        The control value program decides alone for None, and where the glyph's own fails.
        """
        fitted = None if index is None else self.fitted(index, ems, kind, grids, bold=bold)
        if fitted is not None:
            return fitted.asked
        with self._lock:
            size = self._size(ems, kind)
        return UNASKED if size is None else size.state.asked

    def _fit(self, index, ems, kind, grids, bold) -> int:
        """The width of a glyph without smoothing, as a share in 16.16 of its width in the font."""
        unsmoothed = self._size(ems, kind.unsmoothed)
        if unsmoothed is None:
            return 0x10000
        advance, width = unsmoothed.glyph(index, grids).advance, self.advance(index)
        if bold:
            advance += 64 * bool(advance)
            width += (2 * self.units_per_em - 1) // 100
        scaled = unsmoothed.scales[0](width)
        return abs(divide(advance << 16, scaled)) if advance and scaled else 0x10000
