"""The glyphs of a PostScript Type 1 font as those of an OpenType one, which has another language for them.

What the program of a glyph calculates, as those of several masters do, is worked out here once. The stems that hold
for a part of an outline stay with it.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field

from fontTools.encodings.StandardEncoding import StandardEncoding
from fontTools.misc.psCharStrings import T2CharString
from fontTools.misc.roundTools import otRound

from .binary import FormatError
from .budget import WorkClock

# In units of about 10 nanoseconds, as a ``WorkClock`` counts: each number or operator, and each part of an outline.
STEP_WORK, PART_WORK = 60, 1500
CALLS = 16  # As many as FreeType allows within each other; the format asks for 10.
STACK = 256
POINTS = 0x7FFF  # As many as FreeType takes for a glyph.
# The most stems that a glyph may have, and how many are given at a time: there is a limit to the numbers for one
# operator, and the width may be among them.
STEMS, AT_ONCE = 96, 20
# How far a number of an OpenType glyph reaches.
REACH = 0x7FFF
HSTEM, VSTEM, VMOVE, LINE, HLINE, VLINE, CURVE, CLOSE, CALL, RETURN, ESCAPE = 1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12
WIDTH, END, OLD_MOVE, MOVE, HMOVE, VHCURVE, HVCURVE = 13, 14, 15, 21, 22, 30, 31
DOT, VSTEM3, HSTEM3, ACCENTED, WIDTHS, DIVIDE, CALL_OTHER, POP, SET_POINT = 0, 1, 2, 6, 7, 12, 16, 17, 33
# The procedures that every font has under the same numbers. The first four are described with the format, those that
# mix masters in "Type 1 Font Format Supplement"; the others calculate with numbers that are kept for the glyph.
FLEX_END, FLEX_BEGIN, FLEX_POINT, NEW_STEMS, COUNTERS, LAST_COUNTERS = 0, 1, 2, 3, 12, 13
MIXED = {14: 1, 15: 2, 16: 3, 17: 4, 18: 6}
KEEP_WEIGHTS, ADD, SUBTRACT, MULTIPLY, QUOTIENT, KEEP, KEPT, CHOOSE = 19, 20, 21, 22, 23, 24, 25, 27

Point = tuple[float, float]
Stem = tuple[float, float]


@dataclass
class Type1Glyph:
    width: float = 0
    # What it is drawn with, each part with the stems that hold for it: one point to go to, or a line's, or a curve's.
    parts: list[tuple[str, tuple[Point, ...], tuple[frozenset, frozenset]]] = field(default_factory=list)
    # After how many of the parts an outline is closed. To fill it that makes no difference, as it does to stroke it.
    closed: set[int] = field(default_factory=set)
    # Three stems with equal counters between them, lying and standing.
    level_groups: list[tuple[Stem, ...]] = field(default_factory=list)
    upright_groups: list[tuple[Stem, ...]] = field(default_factory=list)
    # Where an accent goes, and the codes of the letter and of the accent.
    accent: tuple[float, float, int, int] | None = None

    @property
    def box(self) -> tuple[float, float, float, float] | None:
        """What bounds all of its points."""
        points = [point for _, points, _ in self.parts for point in points]
        if not points:
            return None
        across, up = zip(*points, strict=True)
        return min(across), min(up), max(across), max(up)

    def placed(self, matrix: Sequence[float]) -> "Type1Glyph":
        """The glyph with its points moved by a matrix. Stems stay where they lie or stand still."""
        a, b, c, d, right, up = matrix

        def moved(stems, still, scale, by):
            if still or scale <= 0:
                return frozenset()
            return frozenset((low * scale + by, high * scale + by) for low, high in stems)

        def groups(found, still, scale, by):
            return [group for group in (tuple(sorted(moved(group, still, scale, by))) for group in found) if group]

        held = {}
        parts = []
        for kind, points, stems in self.parts:
            if stems not in held:
                held[stems] = moved(stems[0], b, d, up), moved(stems[1], c, a, right)
            points = tuple((a * x + c * y + right, b * x + d * y + up) for x, y in points)
            parts.append((kind, points, held[stems]))
        accent = self.accent
        if accent:
            x, y, *codes = accent
            accent = a * x + c * y, b * x + d * y, *codes
        level, upright = groups(self.level_groups, b, d, up), groups(self.upright_groups, c, a, right)
        return Type1Glyph(self.width * a, parts, self.closed, level, upright, accent)

    def charstring(self) -> T2CharString:
        """The glyph in the language of OpenType's PostScript outlines."""
        program = [otRound(self.width)]
        used = list(dict.fromkeys(stems for _, _, stems in self.parts))
        level, upright = (sorted(frozenset().union(*(stems[way] for stems in used))) for way in (0, 1))
        level, upright = level[:STEMS], upright[: max(STEMS - len(level), 0)]
        groups = (
            *((group, ()) for group in dict.fromkeys(self.level_groups) if set(group) <= set(level)),
            *(((), group) for group in dict.fromkeys(self.upright_groups) if set(group) <= set(upright)),
        )
        masked = "hm" if len(used) > 1 or groups else ""
        for stems, operator in (level, "hstem"), (upright, "vstem"):
            for at in range(0, len(stems), AT_ONCE):
                end = 0
                for low, high in stems[at : at + AT_ONCE]:
                    program += _steps((end, 0), (low, 0))[:1] + _steps((low, 0), (high, 0))[:1]
                    end = high
                program.append(operator + masked)
        masked = masked and (level or upright)

        def mask(named):
            bits = "".join(
                "01"[stem in own] for stems, own in zip((level, upright), named, strict=True) for stem in stems
            )
            size = -(-len(bits) // 8)
            return int(bits.ljust(8 * size, "0"), 2).to_bytes(size)

        for group in groups:
            program += ["cntrmask", mask(group)]
        held, here = None, (0, 0)
        for kind, points, stems in self.parts:
            if masked and stems != held:
                held = stems
                program += ["hintmask", mask(stems)]
            for point in points:
                program += _steps(here, point)
                here = point
            program.append(kind)
        if self.accent:
            program += [*_steps((0, 0), self.accent[:2]), *self.accent[2:]]
        return T2CharString(program=[*program, "endchar"])


def _steps(start: Point, end: Point) -> list[float]:
    """The way from a point to another in the 65536ths that there are, so that they do not add up to another way."""
    steps = [(round(b * 65536) - round(a * 65536)) / 65536 for a, b in zip(start, end, strict=True)]
    if max(map(abs, steps)) > REACH:
        raise FormatError("Its glyphs are too large")
    return [int(step) if step.is_integer() else step for step in steps]


class Type1Outlines:
    """Works out the glyphs of a font, with the weights of its masters if it has several."""

    def __init__(self, subroutines: dict[int, bytes], weights: Sequence[float], clock: WorkClock):
        self._subroutines, self._weights, self._clock = subroutines, weights, clock

    def glyph(self, code: bytes) -> Type1Glyph:
        try:
            return _Run(self._subroutines, self._weights, self._clock).run(code)
        except (IndexError, ValueError, TypeError, ZeroDivisionError, OverflowError) as error:
            raise FormatError(f"Its glyphs are damaged: {error}") from error


class _Run:
    """One glyph being worked out."""

    def __init__(self, subroutines, weights, clock):
        self._subroutines, self._weights, self._clock = subroutines, weights, clock
        self._glyph = Type1Glyph()
        self._stack: list[float] = []
        self._results: list[float] = []  # What a procedure leaves for the glyph to take, the first at the end.
        self._kept: dict[int, float] = {}
        self._start = self._here = self._from = (0, 0)
        self._stems = frozenset(), frozenset()
        self._drawing = False
        self._flex: list[Point] | None = None

    def run(self, code: bytes) -> Type1Glyph:
        calls, at, stack = [], 0, self._stack
        while True:
            self._clock.spend(STEP_WORK)
            if at >= len(code):
                if not calls:
                    return self._glyph
                code, at = calls.pop()
                continue
            byte = code[at]
            at += 1
            if byte >= 32:
                if byte < 247:
                    stack.append(byte - 139)
                elif byte < 251:
                    stack.append((byte - 247) * 256 + code[at] + 108)
                    at += 1
                elif byte < 255:
                    stack.append(-(byte - 251) * 256 - code[at] - 108)
                    at += 1
                else:
                    stack.append(int.from_bytes(code[at : at + 4], signed=True))
                    at += 4
                    if at > len(code):
                        raise FormatError("Its glyphs are damaged")
                if len(stack) > STACK:
                    raise FormatError("Its glyphs are damaged")
            elif byte == CALL:
                number = stack.pop()
                if number not in self._subroutines or len(calls) == CALLS:
                    raise FormatError("Its glyphs are damaged")
                calls.append((code, at))
                code, at = self._subroutines[number], 0
            elif byte == RETURN:
                code, at = calls.pop()
            elif byte == END:
                return self._glyph
            elif byte == ESCAPE:
                at += 1
                if code[at - 1] == ACCENTED:
                    bearing, right, up, letter, accent = stack[-5:]
                    right += self._start[0] - bearing
                    if not all(StandardEncoding[int(place)] != ".notdef" for place in (letter, accent)):
                        raise FormatError("Its glyphs are damaged")
                    self._glyph.accent = right, up, int(letter), int(accent)
                    return self._glyph
                self._escaped(code[at - 1])
            else:
                self._drawn(byte)
                stack.clear()

    def _drawn(self, operator: int) -> None:
        """An operator that takes all numbers there are."""
        stack = self._stack
        if operator == WIDTH:
            self._begin(stack[0], 0, stack[1])
        elif operator in (HSTEM, VSTEM):
            self._stem(operator == VSTEM, *stack[:2])
        elif operator == CLOSE:
            if self._drawing:
                self._glyph.closed.add(len(self._glyph.parts))
            self._drawing = False
        elif operator == MOVE:
            self._move(*stack[-2:])
        elif operator == HMOVE:
            self._move(stack[-1], 0)
        elif operator == VMOVE:
            self._move(0, stack[-1])
        elif operator == LINE:
            self._draw("rlineto", stack[0], stack[1])
        elif operator == HLINE:
            self._draw("rlineto", stack[0], 0)
        elif operator == VLINE:
            self._draw("rlineto", 0, stack[0])
        elif operator == CURVE:
            self._draw("rrcurveto", *stack[:6])
        elif operator == VHCURVE:
            self._draw("rrcurveto", 0, *stack[:4], 0)
        elif operator == HVCURVE:
            self._draw("rrcurveto", stack[0], 0, stack[1], stack[2], 0, stack[3])
        elif operator != OLD_MOVE:  # A move of fonts before the format was published, which no font needs.
            raise FormatError("Its glyphs are damaged")

    def _escaped(self, operator: int) -> None:
        stack = self._stack
        if operator == DIVIDE:
            divisor = stack.pop()
            stack.append(stack.pop() / divisor)
            return
        if operator == POP:
            stack.append(self._results.pop())
            return
        if operator == CALL_OTHER:
            procedure, count = stack.pop(), stack.pop()
            if not 0 <= count <= len(stack):
                raise FormatError("Its glyphs are damaged")
            numbers = stack[len(stack) - count :]
            del stack[len(stack) - count :]
            self._results = self._called(procedure, numbers)[::-1]
            return
        if operator == WIDTHS:
            self._begin(*stack[:3])
        elif operator in (HSTEM3, VSTEM3):
            upright = operator == VSTEM3
            group = tuple(self._stem(upright, *stack[place : place + 2]) for place in (0, 2, 4))
            (self._glyph.upright_groups if upright else self._glyph.level_groups).append(tuple(sorted(group)))
        elif operator not in (DOT, SET_POINT):  # The point is where the numbers before it have led.
            raise FormatError("Its glyphs are damaged")
        stack.clear()

    def _begin(self, right, up, width) -> None:
        self._start = self._here = right, up
        self._glyph.width = width

    def _stem(self, upright: bool, start, size) -> Stem:
        start += self._start[0 if upright else 1]
        stem = start, start + size
        level, standing = self._stems
        if len(level) + len(standing) == STEMS:
            raise FormatError("Its glyphs have too many stems")
        self._stems = (level, standing | {stem}) if upright else (level | {stem}, standing)
        return stem

    def _move(self, right, up) -> None:
        self._here = self._here[0] + right, self._here[1] + up
        if self._flex is None:
            self._drawing = False

    def _draw(self, kind: str, *numbers) -> None:
        points, (x, y) = [], self._here
        for right, up in zip(numbers[::2], numbers[1::2], strict=True):
            x, y = x + right, y + up
            points.append((x, y))
        self._add(kind, points)

    def _add(self, kind: str, points) -> None:
        self._clock.spend(PART_WORK)
        parts = self._glyph.parts
        if len(parts) > POINTS:
            raise FormatError("Its glyphs have too many points")
        if not self._drawing:
            parts.append(("rmoveto", (self._here,), self._stems))
            self._drawing = True
        parts.append((kind, tuple(points), self._stems))
        self._here = points[-1]

    def _called(self, procedure, numbers: list[float]) -> list[float]:
        """What a procedure of the font leaves of the numbers that it is given."""
        if procedure == FLEX_BEGIN:
            self._flex, self._from = [], self._here
        elif procedure == FLEX_POINT and self._flex is not None:
            self._flex.append(self._here)
        elif procedure == FLEX_END:
            # The first is for the rasterizer to tell how flat the curves are, and none of them.
            points, self._flex = self._flex[1:], None
            if len(points) != 6:
                raise FormatError("Its glyphs are damaged")
            self._here = self._from
            self._add("rrcurveto", points[:3])
            self._add("rrcurveto", points[3:])
            return numbers[1:]
        elif procedure == NEW_STEMS:
            self._stems = frozenset(), frozenset()
            return numbers
        elif procedure in MIXED:
            count, others = MIXED[procedure], len(self._weights) - 1
            if others < 1 or len(numbers) != count * (others + 1):
                raise FormatError("Its glyphs are damaged")
            return [
                numbers[place]
                + sum(
                    weight * numbers[count + others * place + master] for master, weight in enumerate(self._weights[1:])
                )
                for place in range(count)
            ]
        elif procedure == KEEP_WEIGHTS:
            self._kept |= {int(numbers[0]) + place: weight for place, weight in enumerate(self._weights)}
        elif procedure == KEEP:
            self._kept[int(numbers[1])] = numbers[0]
        elif procedure == KEPT:
            return [self._kept.get(int(numbers[0]), 0)]
        elif procedure == CHOOSE:
            first, second, one, other = numbers
            return [first if one <= other else second]
        elif procedure in (ADD, SUBTRACT, MULTIPLY, QUOTIENT):
            one, other = map(float, numbers)  # Whole numbers would grow without an end.
            if procedure == QUOTIENT:
                return [one / other]
            return [one + other if procedure == ADD else one - other if procedure == SUBTRACT else one * other]
        elif procedure not in (COUNTERS, LAST_COUNTERS):
            return numbers
        return []
