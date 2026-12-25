"""What both ways of laying out a string begin with, and the short way: a single line that is placed in pixels."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import cached_property, reduce
from itertools import accumulate, pairwise

from ..numeric import trunc_div
from .constants import DigitSubstitution, FontStyle, HotkeyPrefix, StringAlignment
from .constants import StringFormatFlag as Flag
from .glyphs import design_advance
from .objects import StringFormat
from .scripts import SIMPLE
from .single import Matrix, PointF, add, divide, f32, floor_int, root, rounded, sub
from .sized_face import WHOLE, PlacedText, SizedFace, cells_of_one

PLAIN = StringFormat()
# Primary languages whose digits replace those of the text under two kinds of substitution.
OTHER_DIGITS = frozenset(
    (0x01, 0x1E, 0x20, 0x29, 0x39, *range(0x45, 0x52), 0x54, *range(0x57, 0x5A), *range(0x5F, 0x64))
)


def substitutes_digits(format: StringFormat | None, characters: str) -> bool:
    """Whether the format asks for other digits. The user's own choice is that of an English Windows.

    GDI+ only tells DirectWrite of another script for the numbers, and this
    leaves their digits as they are.
    """
    if format is None or format.digit_substitution not in (DigitSubstitution.NATIONAL, DigitSubstitution.TRADITIONAL):
        return False
    return format.digit_language & 0x3FF in OTHER_DIGITS and any(c in "0123456789" for c in characters)


@dataclass(frozen=True)
class Rule:
    """A line under or through text, from point to point in world units. ``width`` is in pixels."""

    start: PointF
    end: PointF
    width: float


type Drawn = PlacedText | Rule


@dataclass
class Layout:
    """What both ways of laying out text begin with."""

    # Whether a dictionary that is not Windows' has broken a line inside Thai or Lao words.
    guessed = False

    characters: str
    rect: tuple[float, float, float, float]
    format: StringFormat | None
    style: int
    font: SizedFace

    def __post_init__(self):
        self.flags = self.format.flags if self.format is not None else 0
        self.matrix: Matrix = self.font.text.stage.matrix
        self.size = self.font.size

    @property
    def fallback(self) -> bool:
        """Whether GDI+ looks for another font for characters that this one lacks."""
        return not self.flags & Flag.NO_FONT_FALLBACK and not self.font.face.symbol

    def pen_width(self, width: float) -> float:
        """A width in world units as whole pixels, at least one."""
        matrix = self.matrix
        across, down = f32(matrix.m11 * width), f32(matrix.m12 * width)
        if not matrix.kind:
            across, down = width, 0.0
        return max(float(rounded(root(add(f32(down * down), f32(across * across))))), 1.0)

    def rule(
        self, font: SizedFace, line: tuple[int, int], start: PointF, end: float, *, vertical: bool = False
    ) -> Rule:
        """A line under or through text, whose position and thickness the font has in its units.

        The text begins on the baseline at ``start`` and reaches to ``end``, in world units.
        """
        position, thickness = line
        unit = divide(font.size, float(font.units))
        width, offset = self.pen_width(f32(thickness * unit)), f32(position * unit)
        x, y = start
        if vertical:
            x = add(offset, x)
            return Rule((x, y), (x, end), width)
        y = sub(y, offset)
        return Rule((x, y), (end, y), width)


@dataclass
class Line(Layout):
    """A single line. ``None`` in place of a result sends the text to ``strings._Block``."""

    def draw(self) -> tuple[list[Drawn], bool] | None:
        """What is drawn in turn, and whether it is clipped by the rectangle."""
        format = self.format or PLAIN
        if not self._prepare(format):
            return None
        if not self.glyphs:
            return [], False
        if not self.font.realize():
            return [], False
        if self.font.text.realization.source is None:
            return None
        self.slack = self._slack(format.alignment, self.leading, self.trailing)
        if not self.flags & Flag.NO_FIT_BLACK_BOX and not self._fit(format.alignment):
            return None
        clipped = self._clipped()
        if self.font.grid_fitted and not self.font.metrics.monospaced:
            drawn = self._fitted(format)
        else:
            drawn = self._nominal(format)
        return drawn, clipped

    def _prepare(self, format: StringFormat) -> bool:
        matrix, flags, characters = self.matrix, self.flags, self.characters
        if not matrix.m11 > 0 or matrix.m12 or matrix.m21 or not matrix.m22:
            return False
        if flags & 0x40000003 or format.ranges:
            return False
        if SIMPLE.fullmatch(characters) is None or substitutes_digits(format, characters):
            # Digits that the format would substitute make a block of a line.
            return False
        self.leading, self.trailing = f32(self.size * format.leading_margin), f32(self.size * format.trailing_margin)
        limit = self.rect[2] if not flags & Flag.NO_WRAP or format.trimming else 0.0
        unit = divide(self.size, float(self.font.units))
        self.scale = rounded(f32(f32(unit * matrix.m11) * WHOLE))
        if self.scale > WHOLE:
            return False
        metrics = self.font.metrics
        self.height = divide(f32((metrics.ascent + metrics.descent) * self.size), float(self.font.units))
        if self.leading:
            self.height = add(f32(self.size * 0.125), self.height)
        self.hotkey = None
        self.letters = characters
        glyphs = self.font.cmap(characters)
        if format.hotkey_prefix and not self._remove_hotkeys(glyphs):
            return False
        if self.fallback and 0 in glyphs:
            return False
        self.advances = [design_advance(self.font.face, index, embolden=self.font.text.wider) for index in glyphs]
        if format.tracking != 1:
            self.advances = [rounded(f32(width * format.tracking)) for width in self.advances]
        in_world = lambda width: divide(f32(width * self.size), float(self.font.units))  # noqa: E731
        self.width = in_world(f32(sum(self.advances)))
        if limit > 0 and limit < add(add(self.width, self.leading), self.trailing):
            return False
        if not flags & Flag.MEASURE_TRAILING_SPACES:
            while glyphs and glyphs[-1] == self.font.blank:
                glyphs.pop()
                self.width = sub(self.width, in_world(float(self.advances.pop())))
        self.glyphs = glyphs
        self.shift = 0.0
        return True

    def _remove_hotkeys(self, glyphs: list[int]) -> bool:
        """Without an ampersand. GDI+ looks for one only, and for a second one right after it."""
        characters = self.characters
        at = characters.find("&")
        if at < 0:
            return True
        if at == len(characters) - 1:
            glyphs.pop()
            self.letters = characters[:at]
            return True
        if characters[at + 1] != "&":
            self.hotkey = at
        if characters.find("&", at + 2) >= 0:
            return False
        del glyphs[at]
        self.letters = characters[:at] + characters[at + 1 :]
        return True

    def _slack(self, alignment: int, leading: float, trailing: float) -> int:
        """How many pixels a line can be too long."""
        across = self.matrix.m11
        match alignment:
            case StringAlignment.NEAR:
                return floor_int(f32(trailing * across))
            case StringAlignment.CENTER:
                less = min(leading, trailing)
                return floor_int(f32(add(less, less) * across))
            case StringAlignment.FAR:
                return floor_int(f32(leading * across))
        return 0

    def _fit(self, alignment: int) -> bool:
        """Whether the ink stays within the margins. What it leaves of them can be used by a long line."""
        before, after = self.font.bearings(self.glyphs, cells_of_one(range(len(self.glyphs))))
        leading, trailing = (f32(self.matrix.m11 * margin) for margin in (self.leading, self.trailing))
        if f32(leading * 16.0) < -before or f32(trailing * 16.0) < -after:
            return False
        leading, trailing = floor_int(leading) + (before >> 4), floor_int(trailing) + (after >> 4)
        match alignment:
            case StringAlignment.NEAR:
                self.slack = trailing
            case StringAlignment.CENTER:
                self.slack = 2 * min(leading, trailing)
            case StringAlignment.FAR:
                self.slack = leading
        return True

    @cached_property
    def corner(self) -> PointF:
        """Of the text with its margins, in world units."""
        x, y, width, height = self.rect
        format = self.format or PLAIN
        full = add(add(self.width, self.leading), self.trailing)
        match format.alignment:
            case StringAlignment.CENTER:
                x = add(f32(sub(width, full) * 0.5), x)
            case StringAlignment.FAR:
                x = add(sub(width, full), x)
        match format.line_alignment:
            case StringAlignment.CENTER:
                y = add(f32(sub(height, self.height) * 0.5), y)
            case StringAlignment.FAR:
                y = add(sub(height, self.height), y)
        return x, y

    def _clipped(self) -> bool:
        x, y, width, height = self.rect
        if self.flags & Flag.NO_CLIP or not (width > 0 or height > 0):
            return False
        left, top = self.corner
        if width <= 0:
            x, width = left, add(add(self.width, self.leading), self.trailing)
        if height <= 0:
            y, height = top, self.height
        self.rect = x, y, width, height
        right = add(add(add(self.width, left), self.leading), self.trailing)
        return bool(
            self.flags & Flag.NO_FIT_BLACK_BOX
            or left < x
            or add(x, width) < right
            or top < y
            or add(y, height) < add(top, self.height)
        )

    def _baseline(self) -> PointF:
        """Where the text begins, in pixels."""
        x, y = self.corner
        x = add(add(self.shift, self.leading), x)
        y = sub(y, divide(float(self.font.cell()[self.matrix.m22 <= 0]), self.matrix.m22))
        return self.matrix.mapper()(x, y)

    def _styled(self, format: StringFormat, points: Sequence[PointF], widths: Sequence[float], first: int):
        """Lines along the whole text, and under the character after an ampersand."""
        styles = self.style & (FontStyle.UNDERLINE | FontStyle.STRIKEOUT)
        if styles:
            yield from self._ruled(points[0], reduce(add, widths, 0.0), styles)
        hotkey = -1 if self.hotkey is None else self.hotkey - first
        if not styles & FontStyle.UNDERLINE and 0 <= hotkey < len(widths) and format.hotkey_prefix == HotkeyPrefix.SHOW:
            yield from self._ruled(points[hotkey], widths[hotkey], FontStyle.UNDERLINE)

    def _ruled(self, start: PointF, length: float, styles: int) -> Iterator[Rule]:
        back = self.matrix.inverse()
        if back is None:
            return
        mapped = back.mapper()
        start, (end, _) = mapped(*start), mapped(add(start[0], length), start[1])
        # Through the length, which is rounded.
        end = add(start[0], sub(end, start[0]))
        metrics = self.font.metrics
        for style, line in ((FontStyle.UNDERLINE, metrics.underline), (FontStyle.STRIKEOUT, metrics.strikeout)):
            if styles & style:
                yield self.rule(self.font, line, start, end)

    def _placed(self, glyphs: tuple[int, ...], points: Sequence[PointF], first: int) -> Drawn:
        placed = self.font.text.placed(glyphs, points)
        placed.characters, placed.clusters = self.letters[first : first + len(glyphs)], range(len(glyphs))
        placed.every, placed.shown, placed.track = glyphs, range(len(glyphs)), points
        return placed

    def _nominal(self, format: StringFormat) -> list[Drawn]:
        """Glyphs at unrounded advances."""
        x, y = self._baseline()
        widths = [f32(f32(width * self.scale) * 2.0**-16) for width in self.advances]
        points = [(x, y) for x in accumulate(widths[:-1], add, initial=x)]
        return [self._placed(tuple(self.glyphs), points, 0), *self._styled(format, points, widths, 0)]

    def _fitted(self, format: StringFormat) -> list[Drawn]:
        """Glyphs at whole pixels."""
        matrix = self.font.text.turned
        advance = self.font.text.drawn_advance(self.font.text.em_linear(matrix), natural=self.font.natural)
        scale = matrix.x_scale
        pixels = {index: rounded(f32(advance(index) * scale)) for index in set(self.glyphs)}
        first, offset, widths = self._adjusted([pixels[index] for index in self.glyphs])
        x, y = self._baseline()
        x = add(f32(offset * 0.0625), float(rounded(x)))
        points = [(x, y) for x in accumulate(map(float, widths[:-1]), add, initial=x)]
        glyphs = tuple(self.glyphs[first : first + len(widths)])
        if not glyphs:
            return []
        return [self._placed(glyphs, points, first), *self._styled(format, points, list(map(float, widths)), first)]

    def _adjusted(self, pixels: list[int]) -> tuple[int, int, list[int]]:
        """Advances that sum up to the unrounded length, or nearly.

        Returns the number of blanks at the begin, which are left out as those
        at the end are, their width in 1/16 pixels, and the advances of the others.
        """
        glyphs, ideal, blank, scale = self.glyphs, self.advances, self.font.blank, self.scale
        first, end = 0, len(glyphs)
        while first < end and glyphs[first] == blank:
            first += 1
        while end > first and glyphs[end - 1] == blank:
            end -= 1
        offset = scale * ideal[0] * first // 0x1000
        glyphs, ideal, pixels = glyphs[first:end], ideal[first:end], pixels[first:end]
        blanks = [index == blank for index in glyphs]
        spaces, count = sum(blanks), len(glyphs)
        in_blanks = [sum(width for width, one in zip(all_, blanks, strict=True) if one) for all_ in (ideal, pixels)]
        total, actual = sum(ideal), 16 * sum(pixels)
        missing = trunc_div(total * scale // 0x1000 - actual + 8, 16)
        # The room beside the text takes the difference first.
        moved = max(missing, -self.slack) if missing < 0 else min(missing, self.font.units * scale >> 16)
        if moved:
            match self.format.alignment if self.format is not None else 0:
                case StringAlignment.CENTER:
                    self.shift = add(divide(float(moved), f32(2 * self.matrix.m11)), self.shift)
                case StringAlignment.FAR:
                    self.shift = add(divide(float(moved), self.matrix.m11), self.shift)
        missing -= moved
        if not missing or count < 2:
            return first, offset, pixels
        room = trunc_div(in_blanks[0] * scale + 0x8000, WHOLE)
        least = trunc_div(self.font.units * scale + 0x50000, 0x60000)
        if spaces and max(least * spaces, trunc_div(room, 2)) - room <= missing <= room:
            # Blanks become wider or narrower, down to a half.
            width = trunc_div((16 * in_blanks[1] + missing * 16) * 16, spaces)
            edges = accumulate(
                (width if one else 256 * pixel for one, pixel in zip(blanks, pixels, strict=True)), initial=0
            )
            return first, offset, [after - before for before, after in pairwise(edge + 128 >> 8 for edge in edges)]
        # Then blanks stay at a limit, and the rest goes between letters.
        space = 0
        if spaces:
            space = trunc_div(2 * room, spaces) if missing >= 0 else least
            missing += in_blanks[1] - space * spaces
        groups = sum(one and not before for before, one in zip([False, *blanks], blanks, strict=False))
        gaps = count - spaces - groups - 1
        each = extra = start = 0
        if gaps < 1:
            if spaces:
                space += trunc_div(missing, spaces)
        else:
            each = trunc_div(missing, gaps)
            rest = missing - each * gaps
            if rest:
                extra = 1 if rest > 0 else -1
                start = gaps - abs(rest)
        widths, gap = [], 0
        for at, (one, pixel) in enumerate(zip(blanks, pixels, strict=True)):
            if one:
                widths.append(space)
            elif at + 1 < count and not blanks[at + 1]:
                widths.append(pixel + each + (extra if gap >= start else 0))
                gap += 1
            else:
                widths.append(pixel)
        return first, offset, widths
