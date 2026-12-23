"""``DrawString``: text that GDI+ lays out itself, in a rectangle and with a string format.

GDI+ has two ways of doing so. A single line that fits and needs no shaping
goes through a short one, ``_Line``, which places glyphs in pixels. All other
text goes through ``_Block``, which breaks lines and places glyphs in units of
1/2048 em, and comes to pixels only at the end. Both make a line as long as the
font's unrounded advances say, also where each glyph has whole pixels, but
they do not distribute the difference in the same way.

Positions, lines and the choice of glyphs follow GDI+ exactly, with ligatures and
kerning in a block. Parts of a line that run the other way are placed as a whole
first, and then what is in them (``_Part``). Text whose layout GDI+ is not known to
match raises ``UnsupportedOperation``, but for lines that end inside Thai or Lao
words: ICU's dictionary chooses those words, and ``TextEngine.approximate`` says so.
"""

from bisect import bisect_left, bisect_right
from collections.abc import Callable, Container, Iterable, Iterator, Mapping, Sequence
from copy import copy as copied
from dataclasses import dataclass, field, replace
from functools import cached_property, lru_cache, reduce
from itertools import accumulate, pairwise
from math import floor, isfinite
from operator import attrgetter

from ..budget import charge_bitmap_work, charge_painting
from ..font import FontFace
from ..font_scaler import OBLIQUE
from ..gdi import UnsupportedOperation
from ..numeric import float32
from . import aliased
from .antialias import EIGHT_BY_FOUR
from .brushes import SolidBrush
from .constants import DigitSubstitution, FontStyle, HotkeyPrefix, StringAlignment, StringTrimming, UnitType
from .constants import StringFormatFlag as Flag
from .directions import MIRRORS, levels
from .drawing import DrawString
from .east_asia import UPRIGHT
from .fallback import Fallback
from .glyphs import (
    CompatibleMeasures,
    Linear,
    Realization,
    Smoothing,
    bold_width,
    compatible_advances,
    design_advance,
    font_box,
    sideways,
    upright_cell,
)
from .inks import Ink
from .line_breaking import Line, Paragraphs, Tabs, by_dictionary
from .objects import Font, StringFormat
from .outline import polyline, transformed_box
from .pens import Pen
from .penstyle import PenStyle
from .scripts import (
    ARABIC,
    CONTROL,
    DEVANAGARI,
    HIDDEN,
    LATIN,
    NUMBER,
    RIGHT_TO_LEFT,
    SIMPLE,
    SPECIAL,
    SYRIAC,
    THAANA,
    code_units,
    runs,
)
from .shaped_glyphs import ShapedRun, Shaping
from .single import Matrix, PointF, add, divide, f32, floor_int, root, rounded, sub, truncate_int
from .text_engine import Text, TextEngine, TextMode, font_scale, resolve
from .text_layers import Layer

PLAIN = StringFormat()
IDEAL = 2048.0  # Units of a block to an em.
ENDLESS = 0x1000000  # The width of a line without a limit.
ELLIPSIS, DOTS = "\u2026", "..."
THAI_AND_LAO = "Thai or Lao text wrapped between words that ICU's dictionary finds, not Windows'"
WHOLE = 0x10000
EAST_ASIA = 0x1F << 17  # The code pages of a font that give characters other classes for line breaking.
REACH = 2.0**30  # GDI+ does not draw in a rectangle that reaches further than this many pixels.
# The work of laying out a string, each of its characters, and each of those that get a place.
STRING_WORK, CHARACTER_WORK, PLACED_WORK = 30_000, 400, 1500
RESHAPED_WORK = 100  # And of each character whenever it is shaped again, after what the font lacks.
# Primary languages whose digits replace those of the text under two kinds of substitution.
OTHER_DIGITS = frozenset(
    (0x01, 0x1E, 0x20, 0x29, 0x39, *range(0x45, 0x52), 0x54, *range(0x57, 0x5A), *range(0x5F, 0x64))
)

ARABIC_DIGITS = frozenset((0x01, 0x20, 0x5F, 0x60, 0x63))


def _fallback_factor(original: FontFace, face: FontFace) -> float:
    """How much larger GDI+ makes a face that stands in for another one."""
    metrics, own = face.design_metrics, original.design_metrics
    units, theirs = float32(face.units_per_em), float32(original.units_per_em)
    above, below = float32(metrics.ascent / units), float32(metrics.descent / units)
    if not (above > 0 and below > 0):
        return 1.0
    ratio = float32(float32(float32(own.descent / theirs) + float32(own.ascent / theirs)) / float32(below + above))
    return 1.0 if ratio <= 1 else float32(1.1) if ratio >= 1.1 else ratio


def _quotient(value: int, by: int) -> int:
    """A quotient without its fraction, as the processor has it."""
    return -(-value // by) if (value < 0) != (by < 0) else value // by


def _fixed(value: float) -> int:
    """16.16, with halves away from zero."""
    result = floor(abs(value) * WHOLE + 0.5)
    return -result if value < 0 else result


def _fixed_product(first: int, second: int) -> int:
    product = first * second
    return -(-product + 0x8000 >> 16) if product < 0 else product + 0x8000 >> 16


@dataclass(frozen=True)
class Rule:
    """A line under or through text, from point to point in world units. ``width`` is in pixels."""

    start: PointF
    end: PointF
    width: float


class PlacedText(Text):
    """Glyphs with their places in pixels, or in world units if they are to become a path."""

    points: Sequence[PointF] = ()
    # That of upright glyphs, if not that of the layout.
    realization: Realization | None = None

    def __init__(self, *args, vertical: bool = False):
        super().__init__(*args)
        self.vertical = vertical

    def placed(self, glyphs: Sequence[int], points: Sequence[PointF]) -> "PlacedText":
        result = PlacedText.__new__(PlacedText)
        vars(result).update(vars(self), glyphs=glyphs, points=points)
        return result

    def substitute(self, face: FontFace, original: FontFace) -> "PlacedText":
        """The font in a face that stands in for the original one, at a size that gives it a cell as high, or
        up to a tenth larger."""
        result = PlacedText(self.font, face, (), self.stage, self.scale, vertical=self.vertical)
        size = f32(self.size * _fallback_factor(original, face))
        result.size, result.unit = size, divide(size, float(face.units_per_em)) if size > 0 else 0.0
        return result

    def standing(self) -> "PlacedText":
        """The font for glyphs that stay upright in vertical text."""
        result = self.placed((), ())
        result.upright = True
        return result

    def origins(self, realization: Realization) -> Sequence[PointF]:
        return self.points

    world_origins = origins


type Drawn = PlacedText | Rule


@dataclass
class _Layout:
    """What both ways of laying out text begin with."""

    # Whether a dictionary that is not Windows' has broken a line inside Thai or Lao words.
    guessed = False

    characters: str
    rect: tuple[float, float, float, float]
    format: StringFormat | None
    style: int
    text: PlacedText  # The font at its size, without any glyphs.
    mode: TextMode
    realize: Callable[[Text], Realization | None]
    cmap: Callable[[str], list[int]]

    def __post_init__(self):
        self.flags = self.format.flags if self.format is not None else 0
        self.face: FontFace = self.text.face
        self.metrics = self.face.design_metrics
        self.units = self.face.units_per_em
        self.matrix: Matrix = self.text.stage.matrix
        self.size = self.text.size
        self._measured: dict[bool, Callable[[int], tuple[int, int, int]]] = {}
        self._pixels: dict[bool, tuple[Callable[[int], int], float, float]] = {}

    @cached_property
    def blank(self) -> int:
        """The glyph of a space."""
        return self.cmap(" ")[0]

    @property
    def grid_fitted(self) -> bool:
        return self.mode.fitted

    @property
    def natural(self) -> bool:
        return self.mode.smoothing is Smoothing.CLEAR_TYPE

    @property
    def fallback(self) -> bool:
        """Whether GDI+ looks for another font for characters that this one lacks."""
        return not self.flags & Flag.NO_FONT_FALLBACK and not self.face.symbol

    def pen_width(self, width: float) -> float:
        """A width in world units as whole pixels, at least one."""
        matrix = self.matrix
        across, down = f32(matrix.m11 * width), f32(matrix.m12 * width)
        if not matrix.kind:
            across, down = width, 0.0
        return max(float(rounded(root(add(f32(down * down), f32(across * across))))), 1.0)

    def bearings(
        self,
        glyphs: Sequence[int],
        realization: Realization,
        *,
        backward: bool = False,
        upright: bool = False,
        stacked: Container[int] = (),
        attached: Container[int] = (),
    ) -> tuple[int, int]:
        """What all ink leaves free at the begin and the end of a text, or less than nothing, in 1/16 pixels.

        ``backward`` is for text whose begin is on the right. Upright glyphs in vertical text have the measures of
        horizontal ones, though of a font that DirectWrite takes for turned.
        """
        text = self.upright if upright else self.text
        matrix = text.turned
        scale = matrix.x_scale
        limit = self.cell_height(text) * 32
        if realization.compatible:
            measures = self._compatible_measures(upright)
        else:
            measures = self._design_measures()
        known: dict[int, tuple[int, int, int]] = {}
        cells = text.cells(compatible=realization.compatible) if upright and attached else None

        def heights(index: int) -> int:
            """The height of an upright glyph's cell in 1/16 pixels."""
            return truncate_int(f32(f32(cells(index)[1] * scale) * 16.0))

        def sixteenths(index: int) -> tuple[int, int, int]:
            if index not in known:
                left, width, right = measures(index)
                known[index] = (
                    -truncate_int(f32(f32(left * scale) * -16.0)),
                    truncate_int(f32(f32(width * scale) * 16.0)),
                    -truncate_int(f32(f32(right * scale) * -16.0)),
                )
            return known[index]

        # The glyphs of an upright cluster share its place, as long as the longest of them. Each is measured as if it
        # ended where the place ends, and a mark that GPOS attaches the height of its own cell before that.
        clusters: list[list[int]] = []
        for at in range(len(glyphs)):
            if not clusters or at - 1 not in stacked:
                clusters.append([])
            clusters[-1].append(at)

        def least(order: Iterable[list[int]], side: int, *, ending: bool) -> int:
            result, position = limit, 0
            for members in order:
                if position >= limit:
                    break
                longest = max(sixteenths(glyphs[at])[1] for at in members)
                for at in members:
                    measure = sixteenths(glyphs[at])
                    early = heights(glyphs[at]) if at in attached else 0
                    result = min(result, position + measure[side] + (early if ending else longest - measure[1]))
                position += longest
            return result

        before, after = (2, 0) if backward else (0, 2)
        return least(clusters, before, ending=False), least(reversed(clusters), after, ending=True)

    def _design_measures(self) -> Callable[[int], tuple[int, int, int]]:
        face, bold = self.face, self.text.bold

        def measures(index: int) -> tuple[int, int, int]:
            width = design_advance(self.face, index, embolden=bold)
            if index not in face.ink_spans:
                return 0, width, width
            (left, right), (bottom, top) = face.ink_spans[index], face.ink_heights[index]
            after = face.design_advances.get(index, 0) - right
            if bold:
                # Simulated bold leaves the bearings as they are, but makes glyphs higher.
                wider = bold_width(face)
                top, after = top + wider, after - (0 if width else wider)
            if self.text.italic:
                left, after = left + (bottom * OBLIQUE >> 16), after - (top * OBLIQUE >> 16)
            return left, width, after

        return measures

    def _compatible_measures(self, upright: bool) -> Callable[[int], tuple[int, int, int]]:
        """The same of glyphs that are drawn with whole pixels."""
        if upright in self._measured:
            return self._measured[upright]
        units, linear = self.units, self.text.em_linear(self.text.turned)
        found = CompatibleMeasures.create(
            self.face, self.size, sideways(linear) if upright else linear, embolden=self.text.bold, natural=self.natural
        )
        if found is None:
            return self._design_measures()

        def measures(index: int) -> tuple[int, int, int]:
            width, (left, right) = found.advance(index), found.ink(index)
            return tuple(units * value + 0x8000 >> 16 for value in (left, width, width - right))

        self._measured[upright] = lru_cache(None)(measures)
        return self._measured[upright]

    def compatible_advance(self, linear: Linear) -> Callable[[int], int]:
        """Advances of whole pixels as font units."""
        return compatible_advances(self.face, self.size, linear, embolden=self.text.bold, natural=self.natural)

    def cell_height(self, text: Text | None = None) -> int:
        matrix = (text or self.text).turned
        if matrix.m12 or matrix.m21:
            linear = matrix.m11, matrix.m12, matrix.m21, matrix.m22
            return (font_box(self.face, linear, oblique=self.text.italic) or (0, 0))[1]
        top, bottom = self.cell()
        return bottom - top

    def cell(self) -> tuple[int, int]:
        """The rows of pixels above and below the baseline that the font needs, for upright text."""
        down = _fixed(self.text.baseline.m22)
        top, bottom = _fixed_product(down, -self.metrics.ascent), _fixed_product(down, self.metrics.descent)
        if down < 1:
            return bottom, top  # Upside down.
        if self.grid_fitted:
            # The font can have measured what its instructions do.
            entry = self.face.device_metrics.get(_fixed_product(down, self.units))
            if entry is not None:
                top, bottom = min(top, -entry[0]), max(bottom, -entry[1])
        return top, bottom

    def rules(self, start: PointF, length: float, styles: int) -> Iterator[Rule]:
        """Lines under and through upright text that begins on the baseline at ``start``, in world units."""
        unit = divide(self.size, float(self.units))
        x, y = start
        for style, (position, thickness) in (
            (FontStyle.UNDERLINE, self.metrics.underline),
            (FontStyle.STRIKEOUT, self.metrics.strikeout),
        ):
            if not styles & style:
                continue
            width, offset = self.pen_width(f32(thickness * unit)), f32(position * unit)
            down = sub(y, offset)
            yield Rule((x, down), (add(x, length), down), width)


# One line


@dataclass
class _Line(_Layout):
    """A single line. ``None`` in place of a result sends the text to ``_Block``."""

    def draw(self) -> tuple[list[Drawn], bool] | None:
        """What is drawn in turn, and whether it is clipped by the rectangle."""
        format = self.format or PLAIN
        if not self._prepare(format):
            return None
        if not self.glyphs:
            return [], False
        self.realization = realization = self.realize(self.text)
        if realization is None:
            return [], False
        if realization.source is None:
            return None
        self.slack = self._slack(format.alignment, self.leading, self.trailing)
        if not self.flags & Flag.NO_FIT_BLACK_BOX and not self._fit(format.alignment, realization):
            return None
        clipped = self._clipped()
        if self.grid_fitted and not self.metrics.monospaced:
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
        if SIMPLE.fullmatch(characters) is None or _substitutes_digits(format, characters):
            # Digits that the format would substitute make a block of a line.
            return False
        self.leading, self.trailing = f32(self.size * format.leading_margin), f32(self.size * format.trailing_margin)
        limit = self.rect[2] if not flags & Flag.NO_WRAP or format.trimming else 0.0
        unit = divide(self.size, float(self.units))
        self.scale = rounded(f32(f32(unit * matrix.m11) * WHOLE))
        if self.scale > WHOLE:
            return False
        metrics = self.metrics
        self.height = divide(f32((metrics.ascent + metrics.descent) * self.size), float(self.units))
        if self.leading:
            self.height = add(f32(self.size * 0.125), self.height)
        self.hotkey = None
        glyphs = self.cmap(characters)
        if format.hotkey_prefix and not self._remove_hotkeys(glyphs):
            return False
        if self.fallback and 0 in glyphs:
            return False
        self.advances = [design_advance(self.face, index, embolden=self.text.bold) for index in glyphs]
        if format.tracking != 1:
            self.advances = [rounded(f32(width * format.tracking)) for width in self.advances]
        in_world = lambda width: divide(f32(width * self.size), float(self.units))  # noqa: E731
        self.width = in_world(f32(sum(self.advances)))
        if limit > 0 and limit < add(add(self.width, self.leading), self.trailing):
            return False
        if not flags & Flag.MEASURE_TRAILING_SPACES:
            while glyphs and glyphs[-1] == self.blank:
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
            return True
        if characters[at + 1] != "&":
            self.hotkey = at
        if characters.find("&", at + 2) >= 0:
            return False
        del glyphs[at]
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

    def _fit(self, alignment: int, realization: Realization) -> bool:
        """Whether the ink stays within the margins. What it leaves of them can be used by a long line."""
        before, after = self.bearings(self.glyphs, realization)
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
        y = sub(y, divide(float(self.cell()[self.matrix.m22 <= 0]), self.matrix.m22))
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
        yield from self.rules(start, sub(end, start[0]), styles)

    def _nominal(self, format: StringFormat) -> list[Drawn]:
        """Glyphs at unrounded advances."""
        x, y = self._baseline()
        widths = [f32(f32(width * self.scale) * 2.0**-16) for width in self.advances]
        points = [(x, y) for x in accumulate(widths[:-1], add, initial=x)]
        return [self.text.placed(tuple(self.glyphs), points), *self._styled(format, points, widths, 0)]

    def _fitted(self, format: StringFormat) -> list[Drawn]:
        """Glyphs at whole pixels."""
        matrix = self.text.turned
        advance = self.compatible_advance(self.text.em_linear(matrix))
        scale = matrix.x_scale
        pixels = {index: rounded(f32(advance(index) * scale)) for index in set(self.glyphs)}
        first, offset, widths = self._adjusted([pixels[index] for index in self.glyphs])
        x, y = self._baseline()
        x = add(f32(offset * 0.0625), float(rounded(x)))
        points = [(x, y) for x in accumulate(map(float, widths[:-1]), add, initial=x)]
        glyphs = tuple(self.glyphs[first : first + len(widths)])
        if not glyphs:
            return []
        return [self.text.placed(glyphs, points), *self._styled(format, points, list(map(float, widths)), first)]

    def _adjusted(self, pixels: list[int]) -> tuple[int, int, list[int]]:
        """Advances that sum up to the unrounded length, or nearly.

        Returns the number of blanks at the begin, which are left out as those
        at the end are, their width in 1/16 pixels, and the advances of the others.
        """
        glyphs, ideal, blank, scale = self.glyphs, self.advances, self.blank, self.scale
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
        missing = _quotient(total * scale // 0x1000 - actual + 8, 16)
        # The room beside the text takes the difference first.
        moved = max(missing, -self.slack) if missing < 0 else min(missing, self.units * scale >> 16)
        if moved:
            match self.format.alignment if self.format is not None else 0:
                case StringAlignment.CENTER:
                    self.shift = add(divide(float(moved), f32(2 * self.matrix.m11)), self.shift)
                case StringAlignment.FAR:
                    self.shift = add(divide(float(moved), self.matrix.m11), self.shift)
        missing -= moved
        if not missing or count < 2:
            return first, offset, pixels
        room = _quotient(in_blanks[0] * scale + 0x8000, WHOLE)
        least = _quotient(self.units * scale + 0x50000, 0x60000)
        if spaces and max(least * spaces, _quotient(room, 2)) - room <= missing <= room:
            # Blanks become wider or narrower, down to a half.
            width = _quotient((16 * in_blanks[1] + missing * 16) * 16, spaces)
            edges = accumulate(
                (width if one else 256 * pixel for one, pixel in zip(blanks, pixels, strict=True)), initial=0
            )
            return first, offset, [after - before for before, after in pairwise(edge + 128 >> 8 for edge in edges)]
        # Then blanks stay at a limit, and the rest goes between letters.
        space = 0
        if spaces:
            space = _quotient(2 * room, spaces) if missing >= 0 else least
            missing += in_blanks[1] - space * spaces
        groups = sum(one and not before for before, one in zip([False, *blanks], blanks, strict=False))
        gaps = count - spaces - groups - 1
        each = extra = start = 0
        if gaps < 1:
            if spaces:
                space += _quotient(missing, spaces)
        else:
            each = _quotient(missing, gaps)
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


# Several lines


@dataclass(frozen=True)
class _Run:
    """Characters of one script and direction, or tabs and line ends."""

    start: int
    end: int
    script: int
    level: int = 0
    # Whether the glyphs are not turned, in vertical text.
    upright: bool = False
    # The face of characters that the font lacks, if another one has them.
    face: FontFace | None = None


@dataclass
class _Placed:
    """A line of a block: where its text begins across, and how long it is with its ellipsis."""

    line: Line
    left: int
    length: int
    # What is shaped by itself, also beyond the end of the line as far as it has been measured.
    pieces: list[tuple[int, int]]
    trimmed: bool = False
    # Where an ellipsis begins, from the begin of the text.
    ellipsis: int | None = None
    # Whether ICU's dictionary has chosen where it ends, which Windows' may not have.
    guessed: bool = False


@dataclass
class _Part:
    """The characters of one level on a line with all higher ones between them, and where they begin."""

    begin: int  # As a distance in the order of the text.
    origin: int
    backward: bool

    def place(self, position: int) -> int:
        """Where something with a distance is across."""
        return self.origin + (self.begin - position if self.backward else position - self.begin)


@dataclass(frozen=True)
class _Glyphs:
    """Glyphs in a row that are placed together, in units of the block."""

    glyphs: Sequence[int]
    advances: Sequence[int]
    # How far they are from their places in the direction of the text and upwards, if this is known for any.
    offsets: Sequence[tuple[int, int]] | None = None
    # What gives the same for whole pixels of a number to the em, from the advances without kerning.
    positioned: Callable[[Sequence[int], int], tuple[Sequence[int], Sequence[tuple[int, int]]]] | None = None
    # Glyphs without a width.
    empty: Container[int] = ()
    # Glyphs of combining marks, which are no letters for the length of a line.
    marks: Container[int] = ()
    script: int = LATIN
    # Whether the glyphs are not turned, in vertical text.
    upright: bool = False
    # Upright glyphs that the next one shares a cluster with.
    stacked: Container[int] = ()
    # Upright marks with the bases from whose origins GPOS places them, and widths in font units that cursive joins
    # give upright glyphs.
    attached: Mapping[int, int] = field(default_factory=dict)
    widths: Mapping[int, int] = field(default_factory=dict)
    # Glyphs whose advance in whole pixels is that of glyph 0.
    defaulted: Container[int] = ()


@dataclass
class _Span:
    """A run on a line while its glyphs are being placed, in units of the block."""

    glyphs: Sequence[int]
    advances: list[int]
    # What is left of the margins beside it, and how far its begin and end have moved.
    leading: int
    trailing: int
    marks: Container[int] = ()
    moved: int = 0
    short: int = 0
    upright: bool = False
    # Upright glyphs that stand in the place of the cluster that the next one ends, and marks that GPOS attaches.
    stacked: Container[int] = ()
    attached: Container[int] = ()


@dataclass(frozen=True)
class _Shaped:
    """The glyphs of all characters of a block, and what is known of them. Glyphs are counted from the first one."""

    runs: list[_Run]
    glyphs: list[int]
    # The first glyph of each character, and the characters that share the glyph of the one before.
    clusters: list[int]
    joined: set[int]
    # Glyphs without a width, and those of combining marks.
    empty: set[int]
    marks: set[int]
    # Glyphs that are not turned, in vertical text, and those among them that share a cluster with the next.
    uprights: set[int]
    stacked: set[int]
    # The last glyph of such a cluster, which advances by the tallest cell of all its glyphs, and these.
    carried: dict[int, list[int]]
    # The runs that GPOS or kerning moves glyphs of, by their begins: their first glyph and what moves them.
    kerned: dict[int, tuple[int, ShapedRun]]
    # Soft hyphens, by the place of their glyph: which character it is, and the glyph that it has at the end of a line.
    soft: dict[int, tuple[int, int]]
    # Where GDI+ shapes a text in parts: between runs and beside special characters.
    edges: list[int]
    # Whether a mark is on such an edge.
    broken: bool

    def run_at(self, at: int) -> _Run:
        """The run that a character is in."""
        return self.runs[bisect_right(self.runs, at, key=attrgetter("start")) - 1]

    def before(self, at: int) -> int:
        """The glyphs up to a character and all that share the glyph before it."""
        while at in self.joined:
            at += 1
        return self.clusters[at] if at < len(self.clusters) else len(self.glyphs)


class _Block(_Layout):
    """Lines of text in units of 1/2048 em."""

    def __init__(self, *args, shaping: Shaping, stand_ins: Fallback | None = None, cmaps=None):
        super().__init__(*args)
        # What stands in for characters that the face lacks, and the glyphs of single characters in a face.
        self.stand_ins, self.cmaps = stand_ins, cmaps
        flags, format = self.flags, self.format or PLAIN
        self.vertical = bool(flags & Flag.DIRECTION_VERTICAL)
        # In vertical text the flag tells only where the first line is.
        self.leftward = bool(flags & Flag.DIRECTION_RIGHT_TO_LEFT)
        self.backward = self.leftward and not self.vertical
        self.scale = divide(IDEAL, self.size)
        _, _, width, height = self.rect
        self.across, self.down = (height, width) if self.vertical else (width, height)
        em = f32(self.size * self.scale)
        self.leading, self.trailing = (
            rounded(f32(em * margin)) for margin in (format.leading_margin, format.trailing_margin)
        )
        self.unit = f32(divide(self.size, float(self.units)) * self.scale)
        metrics = self.metrics
        self.ascent, self.descent, self.spacing = (
            rounded(f32(value * self.unit))
            for value in (metrics.ascent, metrics.descent, metrics.ascent + metrics.descent + metrics.line_gap)
        )
        self.trimming = format.trimming
        self._read(format, shaping)

    # Characters

    def _read(self, format: StringFormat, shaping: Shaping) -> None:
        text = self.characters
        seams = self._seams(format.ranges, len(text))
        if "\r" in text:
            # A line feed ends a line, with or without a carriage return.
            seams = {at - text.count("\r\n", 0, at) for at in seams}
            text = text.replace("\r\n", "\n")
        self.seams = seams
        self.hotkeys: list[int] = []
        self.hotkey_prefix = format.hotkey_prefix
        # U+FFFF in the text itself, which GDI+ also puts in the place of a hotkey's ampersand. It has a glyph.
        self.literal = frozenset(at for at, character in enumerate(text) if character == HIDDEN)
        if format.hotkey_prefix:
            text = self._hide(text, format.hotkey_prefix)
        charge_painting(len(text))
        self.tracking, self.shaping = format.tracking, shaping
        # What an ellipsis has taken the place of: where it begins and ends.
        self.hidden: dict[int, int] = {}
        self._analyse(text)

    def _analyse(self, text: str) -> None:
        self.characters = text
        found = levels(text, right_to_left=self.backward) if self.backward or RIGHT_TO_LEFT.search(text) else None
        shown = text
        if found and not self.face.symbol:
            shown = "".join(MIRRORS.get(c, c) if level & 1 else c for c, level in zip(text, found, strict=True))
        numbers = _substitutes_digits(self.format, text)
        whole = [
            _Run(*run, found[run[0]] if found else 0, self.vertical and bool(UPRIGHT.match(text[run[0]])))
            for run in runs(text, found, numbers=numbers, vertical=self.vertical)
        ]
        self.shaped = shaped = self._shape(whole, shown)
        # Where text is shaped in parts, which the begins of lines add to, and the soft hyphens that end a line.
        self.parts, self.shown = list(shaped.edges), set()
        self.known, self.blocks = {}, {}
        self.widths, kerned = self._character_widths(), bool(shaped.kerned)
        self.paragraphs = Paragraphs(
            text,
            self.widths,
            self._tabs(),
            self._measure if kerned else None,
            frozenset(shaped.joined),
            found,
            int(self.backward),
            self._nominal_widths() if kerned else None,
            wide=bool(self.face.codepages & EAST_ASIA),
        )

    def _shape(self, whole: list[_Run], characters: str) -> _Shaped:
        """The glyphs of runs, each of which can become several with a face of their own.

        ``characters`` is the text with mirror images.
        """
        text = self.characters
        pieces = []
        for run in whole:
            if run.script == CONTROL:
                pieces.append((run, None))
                continue
            shown = self._visible(run)
            for start, end, (face, shaped) in self._fallen_back(run, "".join(characters[at] for at in shown)):
                # Hidden ampersands belong to the next character.
                first = shown[start] if start else run.start
                last = shown[end] if end < len(shown) else run.end
                pieces.append((replace(run, start=first, end=last, face=face), shaped))
        glyphs: list[int] = []
        clusters: list[int] = []
        joined, empty, marks, uprights, stacked = set(), set(), set(), set(), set()
        carried, kerned, soft = {}, {}, {}
        for run, shaped in pieces:
            base, places = len(glyphs), range(run.start, run.end)
            if shaped is None:
                clusters += range(base, base + len(places))
                for at, glyph in zip(places, self.cmap(text[run.start : run.end]), strict=True):
                    # Other formatting characters are drawn if the font has them.
                    if text[at] in "\t\n\r" + HIDDEN + self.invisible or not glyph:
                        empty.add(len(glyphs))
                        glyph = self.blank
                    glyphs.append(glyph)
                continue
            shown = self._visible(run)
            glyphs += shaped.glyphs
            empty.update(base + at for at in shaped.narrow)
            marks.update(base + at for at in shaped.marks)
            if shaped.entries is not None:
                kerned[run.start] = base, shaped
            # A hidden ampersand belongs to the next character, or has a glyph of its own if there is none.
            following = 0
            for at in places:
                if following < len(shown):
                    clusters.append(base + shaped.clusters[following])
                    following += shown[following] == at
                else:
                    clusters.append(len(glyphs))
                    empty.add(len(glyphs))
                    glyphs.append(self.cmaps(run.face)(" ")[0] if run.face else self.blank)
            if run.upright:
                uprights.update(range(base, len(glyphs)))
                # The glyphs of a cluster stand at its place, and only the last one advances, by the tallest cell of
                # them, marks too. Those that GPOS attaches keep their places from their bases.
                for begin, end in pairwise(sorted({*shaped.clusters, len(shaped.glyphs)})):
                    letters = list(range(base + begin, base + end))
                    stacked.update(letters[:-1])
                    if len(letters) > 1:
                        carried[letters[-1]] = letters
            joined.update(at for at in places[1:] if clusters[at] == clusters[at - 1])
        empty |= stacked
        edges = {edge for run, _ in pieces for edge in (run.start, run.end)}
        for found in SPECIAL.finditer(text):
            # One that belongs to the character before it is nothing special.
            if found.start() not in joined:
                edges.update(found.span())
        # A glyph cannot belong to two runs of Line Services: with a mark on one of these GDI+ draws nothing.
        broken = not edges.isdisjoint(joined)
        # A soft hyphen has neither width nor ink, unless a line ends after it.
        for at, character in enumerate(text):
            if character == "\u00ad" and at not in joined and at + 1 not in joined:
                index = clusters[at]
                soft[index] = at, glyphs[index]
                glyphs[index] = self.blank
                empty.add(index)
        edges.update(*self.hidden.items())
        result = _Shaped(
            runs=[run for run, _ in pieces],
            glyphs=glyphs,
            clusters=clusters,
            joined=joined,
            empty=empty,
            marks=marks,
            uprights=uprights,
            stacked=stacked,
            carried=carried,
            kerned=kerned,
            soft=soft,
            edges=sorted(edges),
            broken=broken,
        )
        for start, end in self.hidden.items():
            empty.update(range(clusters[start], result.before(end)))
        return result

    def _visible(self, run: _Run) -> list[int]:
        """The places of a run's characters without hidden ampersands."""
        return [at for at in range(run.start, run.end) if self.characters[at] != HIDDEN or at in self.literal]

    def _fallen_back(self, run: _Run, visible: str) -> Iterator[tuple[int, int, tuple]]:
        """The pieces of a run that one face draws: where they begin and end, their face if another one, and glyphs.

        GDI+ shapes what is left of the run with the font. The characters before the first glyph that it lacks keep
        their glyphs. Those that it lacks from there on go to one face of the fallback, as far as it stays the same.
        """
        script = run.script
        if script == NUMBER and self.format.digit_language & 0x3FF in ARABIC_DIGITS:
            script = ARABIC
        options = {"backward": bool(run.level & 1), "upright": run.upright}
        if not visible:
            # Hidden ampersands alone.
            yield 0, 0, (None, self.shaping.shape(self.face, visible, script, self.cmap, **options))
        falls = self.fallback and self.stand_ins is not None
        whole, begin, at = None, 0, 0
        while at < len(visible):
            if whole is None or at - begin not in whole.restarts:
                if at:
                    # The text has been charged for once, but not for shaping what is left of it again and again.
                    charge_bitmap_work(RESHAPED_WORK * (len(visible) - at))
                begin = at
                try:
                    whole = self.shaping.shape(self.face, visible[at:], script, self.cmap, **options)
                except UnsupportedOperation:
                    # Shaping that needs the font's own tables gives glyph 0 for what it lacks.
                    if not falls or self.cmap(visible[at])[0]:
                        raise
                    whole = None
            start = at - begin
            if whole is not None:
                kept = whole.before_missing(start) if falls else None
                if kept is None:
                    yield at, len(visible), (None, whole.head(len(visible) - at, len(whole.glyphs), start))
                    return
                if kept.clusters:
                    yield at, at + len(kept.clusters), (None, kept)
                    at += len(kept.clusters)
                    continue
            face, end = self.stand_ins.face_for(ord(visible[at]), script), at + 1
            while (
                end < len(visible)
                and (not self.cmap(visible[end])[0] if whole is None else whole.lacks(end - begin, start))
                and self.stand_ins.face_for(ord(visible[end]), script) is face
            ):
                end += 1
            cmap = self.cmap if face is None else self.cmaps(face)
            yield at, end, (face, self.shaping.shape(face or self.face, visible[at:end], script, cmap, **options))
            at = end

    def _block_of(self, run: _Run) -> "_Block":
        """The layout of a run in its own face: this one, or one that shares all but the font."""
        if run.face is None:
            return self
        if id(run.face) not in self.blocks:
            self.blocks[id(run.face)] = _Substitute(self, run.face)
        return self.blocks[id(run.face)]

    @cached_property
    def invisible(self) -> str:
        """Formatting characters that are not drawn even if the font has them, unless the format asks for this."""
        return "" if self.flags & Flag.DISPLAY_FORMAT_CONTROL else "\u200b\u200c\u200d\u200e\u200f\ufeff"

    def _character_widths(self) -> list[int]:
        """Without kerning. The last character of those that share a glyph has its width."""
        shaped, result = self.shaped, []
        clusters, glyphs, joined = shaped.clusters, shaped.glyphs, shaped.joined
        for run in shaped.runs:
            width = self._block_of(run)._ideal_width
            for at in range(run.start, run.end):
                first, end = clusters[at], clusters[at + 1] if at + 1 < len(clusters) else len(glyphs)
                if at + 1 in joined:
                    result.append(0)
                    continue
                # The glyphs of all that share the first one.
                shown = [index for index in range(first, end) if index not in shaped.empty or index in shaped.carried]
                result.append(sum(self._carrying(index, width) for index in shown))
            if run.script == ARABIC:
                for found in SPECIAL.finditer(self.characters, run.start, run.end):
                    if found.start() not in joined:
                        for at in range(*found.span()):
                            if result[at]:
                                result[at] = self._nominal_width(self._block_of(run), glyphs[clusters[at]], ARABIC)
        for run in shaped.runs:
            if run.script == CONTROL:
                result[run.start : run.end] = self._control_widths(
                    range(clusters[run.start], clusters[run.end - 1] + 1)
                )
        return result

    def _carrying(self, index: int, width: Callable[..., int]) -> int:
        """The width of a glyph, or of the tallest cell of the upright cluster that it ends."""
        shaped = self.shaped
        upright = index in shaped.uprights
        return max(width(shaped.glyphs[member], upright=upright) for member in shaped.carried.get(index, (index,)))

    def _control_widths(self, places: range) -> list[int]:
        """Those of formatting characters. Simulated bold does not count."""
        unit = divide(f32(self.size * self.scale), float(self.units))
        width = lambda glyph: f32(f32(self.face.design_advances.get(glyph, 0) * unit) * self.tracking)  # noqa: E731
        return [0 if at in self.shaped.empty else rounded(width(self.shaped.glyphs[at])) for at in places]

    def _nominal_widths(self) -> list[int]:
        """The widths of characters by themselves."""
        result = []
        for run in self.shaped.runs:
            block = self._block_of(run)
            glyphs = block.cmap(self.characters[run.start : run.end])
            result += [self._nominal_width(block, glyph, run.script) for glyph in glyphs]
        return result

    def _nominal_width(self, block: "_Block", glyph: int, script: int) -> int:
        """The width of a character by itself. GDI+ takes Arabic ones for narrower, as they join."""
        factor = f32(f32(divide(block.size, float(block.units)) * self.scale) * self.tracking)
        if script == ARABIC:
            factor *= 0.4
        return rounded(f32(block.face.design_advances.get(glyph, 0) * factor))

    def _pieces(self, start: int, end: int) -> Iterator[tuple[int, int]]:
        """What is shaped by itself of the characters between two places."""
        number = bisect_right(self.parts, start)
        while start < end:
            edge = min(self.parts[number], end)
            yield start, edge
            start, number = edge, number + 1

    def _ideal(self, start: int, end: int, stop: int | None = None) -> _Glyphs:
        """The glyphs of characters that are shaped together, of which those up to ``stop`` are drawn."""
        result = self._shaped_ideal(start, end, stop)
        run = self.shaped.run_at(start)
        if run.script == ARABIC and start not in self.shaped.joined and SPECIAL.fullmatch(self.characters[start:end]):
            # Line Services places a special character by itself, with the width that GDI+ gives it as a character.
            block = self._block_of(run)
            advances = [
                0 if at in result.empty else self._nominal_width(block, glyph, run.script)
                for at, glyph in enumerate(result.glyphs)
            ]
            result = replace(result, advances=advances)
        if "\0" in self.characters[start:end]:
            # Fitted to the grid, U+0000 has the advance of glyph 0, though its own glyph is drawn.
            first = self.shaped.clusters[start]
            nulls = {self.shaped.clusters[at] - first for at in range(start, end) if self.characters[at] == "\0"}
            result = replace(result, defaulted=frozenset(nulls))
        return result

    def _shaped_ideal(self, start: int, end: int, stop: int | None = None) -> _Glyphs:
        whole = self.shaped
        first, last = whole.clusters[start], whole.before(end)
        count = last - first if stop is None else whole.before(stop) - first
        glyphs, empty, marks = whole.glyphs[first:last], range(0), range(0)
        if whole.empty:
            empty = {at for at in range(last - first) if first + at in whole.empty}
        hyphens = {index - first: whole.soft[index] for index in range(first, last) if index in whole.soft}
        for at, (place, glyph) in hyphens.items():
            if place in self.shown:
                glyphs[at] = glyph
                empty.discard(at)
        if whole.marks:
            marks = {at for at in range(last - first) if first + at in whole.marks}
        run = whole.run_at(start)
        if (block := self._block_of(run)) is not self:
            return block._shaped_ideal(start, end, stop)
        if run.script == CONTROL:
            return _Glyphs(glyphs[:count], self._control_widths(range(first, first + count)), script=CONTROL)
        if run.start not in whole.kerned:
            carried = whole.carried
            advances = [
                0 if at in empty and first + at not in carried else self._carrying(first + at, self._ideal_width)
                for at in range(count)
            ]
            stacked = {at for at in range(count) if first + at in whole.stacked}
            return _Glyphs(
                glyphs[:count], advances, empty=empty, script=run.script, upright=run.upright, stacked=stacked
            )
        base, shaped = whole.kerned[run.start]
        first, last = first - base, min(last - base, len(shaped.glyphs))
        # GDI+ measures a font without its simulated bold, unless that has as many units as a block.
        bold = self.text.bold and self.units == IDEAL
        widths = [self._design_width(index, bold=bold, upright=run.upright) for index in shaped.glyphs[first:last]]
        found: dict = {}
        widths, offsets = shaped.positioned(first, last, widths, self.units, found)
        attached = {mark: at for mark, at in found.get("attached", {}).items() if mark < count and at < count}
        advances = [self._ideal_units(width, upright=run.upright) for width in widths] + [0] * (
            len(glyphs) - len(widths)
        )
        for at in hyphens:
            if at in empty:
                advances[at] = 0
        standing, kept = {at for at in range(len(advances)) if base + first + at in whole.stacked}, list(advances)
        # The glyphs of an upright cluster but its last stand in its place.
        for at in range(len(advances)):
            if at in standing:
                advances[at] = 0
            elif base + first + at in whole.carried:
                advances[at] = self._carrying(base + first + at, self._ideal_width)
        unit = self._ideal_unit
        offsets = [tuple(rounded(float32(value * unit)) for value in offset) for offset in offsets]
        offsets += [(0, 0)] * (len(glyphs) - len(widths))
        offsets = _from_stacked(offsets, kept, attached, standing)
        last = min(last, first + count)
        place = lambda advances, size: shaped.positioned(first, last, advances[: last - first], size)  # noqa: E731
        # The glyphs of the block are counted from the run's first one here.
        stacked = {at for at in range(count) if base + first + at in whole.stacked}
        cursive = {at: width for at, width in found.get("widths", {}).items() if at < count}
        return _Glyphs(
            glyphs[:count],
            advances[:count],
            offsets[:count],
            place,
            empty,
            marks,
            run.script,
            run.upright,
            stacked,
            attached,
            cursive,
        )

    def _measure(self, start: int, end: int) -> list[int]:
        """The widths of characters with kerning, as ``_character_widths`` has them without."""
        shaped = self.shaped
        result = []
        for begin, stop in self._pieces(start, end):
            first, advances = shaped.clusters[begin], self._ideal(begin, stop).advances
            total = list(accumulate(advances, initial=0))
            for at in range(begin, stop):
                shared = at + 1 < stop and at + 1 in shaped.joined
                until = shaped.before(at + 1) - first
                result.append(0 if shared else total[until] - total[shaped.clusters[at] - first])
        return result

    @staticmethod
    def _seams(ranges: Sequence[tuple[int, int]], length: int) -> set[int]:
        """Where the measurable ranges that contain a character change. Glyphs are placed separately between them."""
        masks = [0] * (length + 1) if ranges else []
        charge_painting(len(ranges) * length)
        for number, (start, count) in enumerate(ranges):
            start, count = (start + count, -count) if count < 0 else (start, count)
            if start < 0 or start + count > length:
                return set()
            for at in range(start, start + count):
                masks[at] |= 1 << number % 32
        return {at for at in range(1, length) if masks and masks[at] != masks[at - 1]}

    def _hide(self, text: str, prefix: int) -> str:
        """Without its ampersands, though they keep a place, and one after another stays."""
        characters, at = list(text), 0
        while (at := text.find("&", at)) >= 0:
            characters[at] = HIDDEN
            if prefix == HotkeyPrefix.SHOW and at + 1 < len(text) and text[at + 1] != "&":
                self.hotkeys.append(at)
            at += 2
        return "".join(characters)

    @cached_property
    def _ideal_unit(self) -> float:
        return float32(f32(self.units * divide(f32(self.size * self.scale), float(self.units))) / self.units)

    def _design_width(self, index: int, *, bold: bool, upright: bool) -> int:
        """An advance in units of the font, with the simulated bold of upright glyphs in any case."""
        if upright:
            return upright_cell(self.face, index, embolden=self.text.bold)[0]
        return design_advance(self.face, index, embolden=bold)

    def _ideal_units(self, width: int, *, upright: bool = False) -> int:
        """An advance in units of the font as one in those of the block, with the tracking."""
        value = rounded(f32(float32(width * self._ideal_unit) * self.tracking))
        # GDI+ itself makes the glyphs of simulated bold wider, by the same number whatever the size, unless
        # the font has as many units as a block.
        bold = self.text.bold and self.units != IDEAL and not upright
        wider = (2 * self.units - 1) // 100 if bold else 0
        return value + wider if value else 0

    def _ideal_width(self, index: int, *, upright: bool = False) -> int:
        if (index, upright) not in self.known:
            width = self._design_width(index, bold=self.text.bold and self.units == IDEAL, upright=upright)
            self.known[index, upright] = self._ideal_units(width, upright=upright)
        return self.known[index, upright]

    def _tabs(self) -> Tabs:
        if self.format is None:
            return Tabs((), rounded(f32(f32(self.size * 4) * self.scale)))
        stops, position = [], self.format.first_tab_offset
        for distance in self.format.tab_stops:
            position = add(position, distance)
            stops.append(rounded(f32(position * self.scale)))
        last = self.format.tab_stops[-1] if stops else position
        return Tabs(tuple(stops), rounded(f32(last * self.scale)))

    # Lines

    def _lines(self) -> tuple[list[_Placed], int]:
        """The lines, and their height. The last one can end early if there is no room for more."""
        height, at, total = f32(self.scale * self.down), 0, 0
        wraps = not self.flags & Flag.NO_WRAP
        share = 0.0
        if height > 0:
            # How much of the last line has to fit.
            share = 1.0 if self.flags & Flag.LINE_LIMIT else 0.25 if self.trimming else 0.0
        text, lines = self.characters, []
        while at < len(text):
            placed = self._line(at, 0 if wraps else self.trimming)
            if share > 0 and sub(height, float(total)) < f32(self.spacing * share):
                if wraps and self.trimming not in (StringTrimming.NONE, StringTrimming.WORD) and lines:
                    lines[-1] = self._line(lines[-1].line.start, self.trimming, last=True)
                break
            total += self.spacing
            lines.append(placed)
            at = placed.line.end
            if placed.trimmed and text[at - 1] != "\n":
                at = text.find("\n", at) + 1 or len(text)
        return lines, total

    def _line(self, start: int, trimming: int, *, last: bool = False) -> _Placed:
        """The line that begins at a character. ``last`` is for one that gets an ellipsis even if it ends at a break."""
        if self.parts[at := bisect_left(self.parts, start)] != start:
            self.parts.insert(at, start)
        width = rounded(f32(self.across * self.scale))
        if width < 1 or trimming == StringTrimming.ELLIPSIS_PATH or (self.flags & Flag.NO_WRAP and not trimming):
            margin = ENDLESS
        else:
            margin = max(width - self.leading - self.trailing, 0)
        trailing = bool(self.flags & Flag.MEASURE_TRAILING_SPACES)
        anywhere = trimming in (StringTrimming.CHARACTER, StringTrimming.ELLIPSIS_CHARACTER)
        line, guessed = self._broken(start, margin, anywhere=anywhere)
        trimmed, ellipsis = False, None
        if trimming not in (StringTrimming.NONE, StringTrimming.ELLIPSIS_PATH) and not (line.complete and not last):
            _, advances = self.ellipsis
            if trimming in (StringTrimming.ELLIPSIS_CHARACTER, StringTrimming.ELLIPSIS_WORD):
                trimmed = True
                if margin // 2 >= sum(advances):
                    line, guessed = self._broken(start, margin - sum(advances), anywhere=anywhere)
                    ellipsis = line.length
            else:
                trimmed = not line.complete
        length = line.full if trailing and not trimmed else line.length
        if ellipsis is not None:
            length += sum(advances)
        left = 0
        alignment = self._alignment(swapped=self.backward)
        if alignment:
            left = max(width, 0) - (self.trailing + length + self.leading)
            if alignment == StringAlignment.CENTER:
                left = _quotient(left, 2)
        pieces = list(self._pieces(line.start, line.measured))
        return _Placed(line, left + self.leading, length, pieces, trimmed, ellipsis, guessed)

    def _broken(self, start: int, margin: int, *, anywhere: bool) -> tuple[Line, bool]:
        """A line, and whether ICU's dictionary has chosen where it ends, as it would end inside Thai or Lao words."""
        line = self.paragraphs.line(start, margin, anywhere=anywhere)
        guessed = not line.complete and by_dictionary(self.paragraphs.text, line.end)
        if guessed:
            line = self.paragraphs.line(start, margin, anywhere=anywhere, dictionary=True)
        return self._hyphenated(line, margin), guessed

    def _hyphenated(self, line: Line, margin: int) -> Line:
        """A line that ends after a soft hyphen, which then has its glyph.

        Line Services measures the hyphen as the font's glyph for U+0001, glyph 0 in most fonts, and ends the line
        there without it if that does not fit. The glyph is drawn by its own width, but the line is as long as this.
        """
        at = line.end - 1
        index = self.shaped.clusters[at] if line.end > line.start and not line.complete else None
        if index not in self.shaped.soft:
            return line
        width = self._ideal_width(self.cmap("\x01")[0], upright=False)
        if line.length + width > margin:
            return line
        self.shown.add(at)
        # Line Services places the hyphen by itself.
        if self.parts[place := bisect_left(self.parts, at)] != at:
            self.parts.insert(place, at)
        positions = [*line.positions[:-1], line.positions[-1] + width]
        return replace(line, positions=positions, length=line.length + width, full=line.full + width)

    def _shorten(self, lines: list[_Placed]) -> bool:
        """Put an ellipsis into lines that are too long, before the last backslash if there is one and it fits."""
        room = rounded(f32(self.across * self.scale))
        if room < 1:
            return False
        room -= self.leading + self.trailing
        glyphs, advances = self.ellipsis
        mark = ELLIPSIS if len(glyphs) == 1 else DOTS
        free = room - sum(advances)
        result = self.characters
        for placed in lines:
            if free <= 0 or placed.length <= room:
                continue
            # GDI+ measures in logical order, as each subline of another direction counts from its own begin.
            line, places = placed.line, [*placed.line.positions[:-1], placed.length]
            count = line.end - line.start - (result[line.end - 1] == "\n")
            found = max(self.characters.rfind("\\", line.start, line.start + count) - line.start, 0)
            size, taken = places[found], 0
            limit = size - placed.length + free
            if limit < 1:
                # In the middle then, with as much before it as after it.
                found = self._boundary(line, count // 2, 1)
                size, limit = places[found], _quotient(free, 2)
                after = placed.length - size
                while found < count and (limit < after or taken < len(mark)):
                    following = self._boundary(line, found + 1, 1)
                    taken, found = taken + following - found, following
                    after = placed.length - places[found]
                limit = free - limit
            first, least = found - taken, taken + len(mark)
            while first > 0 and (limit < size or found - first < least):
                first = self._boundary(line, first - 1, -1)
                # Asked for the character after the end of a subline of another direction, Line Services
                # answers with the last character in it, which goes as well.
                if first > 0 and self._level(line.start + first - 1) > self._level(line.start + first):
                    first = self._boundary(line, first - 1, -1)
                size = places[first]
            while first > 0 and self.hotkey_prefix and self.characters[line.start + first - 1] == HIDDEN:
                first -= 1
            if found - first < len(mark):
                continue
            begin, end = line.start + first, line.start + found
            result = result[:begin] + "." * (end - begin - len(mark)) + mark + result[end:]
            if end - begin > len(mark):
                self.hidden[begin] = end - len(mark)
        changed = result != self.characters
        if changed:
            self._analyse(result)
        return changed

    def _level(self, at: int) -> int:
        """The embedding level of a character."""
        return self.shaped.run_at(at).level

    def _boundary(self, line: Line, at: int, step: int) -> int:
        """The next place on a line, from one on, that is not between characters of one glyph."""
        while line.start + at in self.shaped.joined:
            at += step
        return at

    def _alignment(self, *, swapped: bool) -> int:
        """Which side of a line is fixed, counted from the other one for text that begins there."""
        alignment = self.format.alignment if self.format is not None else StringAlignment.NEAR
        if swapped and alignment != StringAlignment.CENTER:
            return StringAlignment.NEAR if alignment else StringAlignment.FAR
        return alignment

    @cached_property
    def ellipsis(self) -> tuple[list[int], list[int]]:
        """Its glyphs and their advances."""
        glyphs = self.cmap(ELLIPSIS)
        if not glyphs[0]:
            glyphs = self.cmap(DOTS)
        unit = divide(f32(self.size * self.scale), float(self.units))
        return glyphs, [
            rounded(f32(design_advance(self.face, index, embolden=self.text.bold) * unit)) for index in glyphs
        ]

    # Drawing

    def draw(self) -> list[Drawn]:
        """What is drawn in turn."""
        shaped = self.shaped
        if not self.across >= 0 or not self.characters or shaped.broken:
            return []
        # GDI+ gives up where it reaches a run that is too long for its tables.
        too_long = min((run.start for run in shaped.runs if (run.end - run.start) * 3 // 2 + 16 > 0xFFFF), default=None)
        lines, total = self._lines()
        if self.trimming == StringTrimming.ELLIPSIS_PATH and self._shorten(lines):
            lines, total = self._lines()
        if not lines or (too_long is not None and lines[-1].line.end > too_long):
            return []
        self.guessed = any(placed.guessed for placed in lines)
        for block in (self, *self.blocks.values()):
            block.realization = block.text.realization = self.realize(block.text)
            if block.realization is None:
                return []
            if shaped.uprights:
                block.upright = block.text.standing()
                block.upright.realization = self.realize(block.upright)
                if block.upright.realization is None:
                    return []
        height = divide(float(total), self.scale)
        if self.format is None or self.format.leading_margin:
            height = add(f32(self.size * 0.125), height)
        free = rounded(f32(self.down * self.scale)) - rounded(f32(self.scale * height))
        room, top, down = rounded(f32(self.down * self.scale)), 0, 0
        match self.format.line_alignment if self.format is not None else StringAlignment.NEAR:
            case StringAlignment.CENTER:
                down, top = _quotient(free, 2), _quotient(-free, 2)
            case StringAlignment.FAR:
                down, top = free, -free
        if room <= 0:
            room, top = room - free, 0
        overflows = bool(self.flags & Flag.NO_CLIP)
        unlimited = overflows and not self.flags & Flag.LINE_LIMIT
        result = []
        for number, placed in enumerate(lines):
            y = number * self.spacing
            if not (y <= room + top or unlimited):
                break
            if overflows or top <= self.ascent + self.descent + y:
                result += self._drawn(placed, y + down)
        return result

    def _drawn(self, placed: _Placed, y: int) -> Iterator[Drawn]:
        """The runs of one line, whose top is at ``y``."""
        shaped = self.shaped
        if not self.vertical or self.leftward:
            y += self.ascent
        else:
            y += self.descent
            if self.format is None or self.format.leading_margin:
                y += int(IDEAL) // 8
        if self.vertical and self.leftward:
            y = rounded(f32(self.down * self.scale)) - y
        line, styles = placed.line, self.style & (FontStyle.UNDERLINE | FontStyle.STRIKEOUT)
        shifted = 0
        main = _Part(0, placed.left + (placed.length if self.backward else 0), self.backward)
        parts = [main]
        # The lines along runs, each with its block, are drawn in their places once all of the line is known.
        drawn: list[Drawn | tuple[_Block, int, int, int]] = []
        for start, measured in placed.pieces:
            end = min(measured, line.end)
            if start >= end:
                break
            if start in self.hidden:
                continue
            run = shaped.run_at(start)
            part = self._part(line, start, run.level, parts)
            if run.script == CONTROL:
                if self.characters[start] == "\t" and styles:
                    drawn += self._decorated(placed, part, y + shifted, start, end)
                if all(at in shaped.empty for at in range(shaped.clusters[start], shaped.before(end))):
                    continue
            # GDI+ cuts at the number of the character in the text, though it counts those of the run.
            cuts = {at for at in range(start + 1, end - start) if at in self.seams} if self.seams else ()
            cuts = sorted({shaped.clusters[start + at] - shaped.clusters[start] for at in cuts} - {0})
            keys = [
                tuple(index - shaped.clusters[start] for index in (shaped.clusters[at + 1], shaped.before(at + 2)))
                for at in self.hotkeys
                if start <= at + 1 < end
            ]
            first, glyphs = line.positions[start - line.start], self._ideal(start, measured, end)
            if line.narrowed < end:
                glyphs = self._narrowed(glyphs, shaped.clusters[max(line.narrowed, start)] - shaped.clusters[start])
            block = self._block_of(run)
            glyph_run, moved, short, shift = block._glyph_run(placed, part, first, y, glyphs, cuts, keys)
            shifted = shifted or shift
            drawn += glyph_run
            if styles:
                drawn += block._decorated(placed, part, y + shifted, start, end, moved, short)
        yield from self._ruled_line(drawn, styles)
        if placed.ellipsis is not None:
            glyphs, advances = self.ellipsis
            keys = [(at + 1, at + 2) for at in self.hotkeys if at + 1 < len(glyphs)]
            yield from self._glyph_run(placed, main, placed.ellipsis, y, _Glyphs(glyphs, advances), [], keys)[0]

    def _part(self, line: Line, at: int, level: int, parts: list[_Part]) -> _Part:
        """What the characters of a run on a line are in. ``parts`` are those around the run before."""
        depth = level - int(self.backward)
        begin = line.positions[at - line.start]
        del parts[max(depth, 0) + 1 :]
        while len(parts) <= depth:
            _, stop, _ = self.paragraphs.levels.part(at, level - depth + len(parts) - 1)
            length = line.positions[min(stop, line.end) - line.start] - begin
            around = parts[-1]
            # What is inside begins at the last unit of its room, and not beside it.
            origin = around.place(begin) + (1 - length if around.backward else length - 1)
            parts.append(_Part(begin, origin, not around.backward))
        return parts[-1]

    @staticmethod
    def _narrowed(run: _Glyphs, first: int) -> _Glyphs:
        """Blanks that have lost their width."""
        return replace(run, advances=[*run.advances[:first], *[0] * (len(run.advances) - first)])

    def _decorated(
        self, placed: _Placed, part: _Part, y: int, start: int, end: int, moved: int = 0, short: int = 0
    ) -> list[tuple["_Block", int, int, int]]:
        """Where lines go along the characters between two places, though not along the blanks at the end of the line.

        That is this block, the begin, the baseline and the length, if there is any.
        """
        first, last = (placed.line.positions[at - placed.line.start] for at in (start, end))
        length = min(last, placed.line.length) - first
        if length <= 0:
            return []
        begin, length = part.place(first) + moved, length + short
        return [(self, begin - moved - length if part.backward else begin, y, length - moved)]

    def _ruled_line(self, drawn: list, styles: int) -> Iterator[Drawn]:
        """The glyphs and lines of a line. Each run has its own strikeout, in its face.

        Line Services joins the underlines of a line: its place and thickness are the means of those of the runs'
        faces, weighed by the lengths of the runs.
        """
        spans = [item for item in drawn if isinstance(item, tuple) and item[3] >= 1]
        underline = None
        if styles & FontStyle.UNDERLINE and spans:
            total = sum(length for *_, length in spans)
            sums = [sum(block._underline[at] * length for block, *_, length in spans) for at in (0, 1)]
            underline = tuple(floor_int(add(divide(float(value), float(total)), 0.5)) for value in sums)
        for item in drawn:
            if isinstance(item, tuple):
                block, along, y, length = item
                yield from block._styled(along, y, length, styles, underline)
            else:
                yield item

    @cached_property
    def _underline(self) -> tuple[int, int]:
        """The place below the baseline and the thickness of the face's underline, in units of the block."""
        under, thickness = self.metrics.underline
        return rounded(f32(-under * self.unit)), rounded(f32(thickness * self.unit))

    def _world(self, along: int, y: int) -> PointF:
        x, y = (y, along) if self.vertical else (along, y)
        return add(divide(float(x), self.scale), self.rect[0]), add(divide(float(y), self.scale), self.rect[1])

    def _styled(
        self, along: int, y: int, length: int, styles: int, underline: tuple[int, int] | None = None
    ) -> Iterator[Rule]:
        """The lines of a run. ``underline`` replaces the place and thickness of the face's own."""
        if length < 1:
            return
        unit = self.unit
        distance = divide(float(length), self.scale)
        over, struck = self.metrics.strikeout
        for style, offset, thickness in (
            (FontStyle.STRIKEOUT, -rounded(f32(over * unit)), rounded(f32(struck * unit))),
            (FontStyle.UNDERLINE, *(underline or self._underline)),
        ):
            if not styles & style or (style == FontStyle.STRIKEOUT and not self._crosses(-offset, thickness)):
                continue
            width = self.pen_width(divide(float(thickness), self.scale))
            start = self._world(along, y - offset if self.vertical else y + offset)
            end = (start[0], add(start[1], distance)) if self.vertical else (add(start[0], distance), start[1])
            yield Rule(start, end, width)

    def _crosses(self, position: int, thickness: int) -> bool:
        """Whether a line through the text stays between its ascent and descent. Others are not drawn."""
        return 1 - self.descent <= position and thickness > 0 and position + thickness <= self.ascent

    def _glyph_run(
        self,
        placed: _Placed,
        part: _Part,
        first: int,
        y: int,
        run: _Glyphs,
        cuts: list[int],
        keys: list[tuple[int, int]],
    ) -> tuple[list[Drawn], int, int, int]:
        """Glyphs in a row, with lines under those in ``keys``.

        Returns them with how far their begin and end moved, and how far the baseline moved down.
        """
        charge_bitmap_work(PLACED_WORK * len(run.glyphs))
        along, glyphs, advances, offsets = part.place(first), run.glyphs, run.advances, run.offsets
        text = self.upright if run.upright else self.text
        realization = text.realization or self.realization
        backward, whole = part.backward, sum(advances)
        near, far, left, right = self.leading, self.trailing, along, placed.left + placed.length
        if not self.vertical:
            # The parts inside others begin a unit too early.
            if backward:
                near, far, left = far, near, along - whole + (not self.backward)
            else:
                left -= self.backward
        begins, ends = left <= placed.left, right <= left + whole
        if backward and not self.vertical:
            begins, ends = ends, begins
        leading, trailing = near if begins else 0, far if ends else 0
        # From right to left GDI+ draws no mark that GPOS leaves unattached to an upright glyph, though its cell
        # still counts in the cluster's.
        hidden = {at for at in run.marks if at not in run.attached} if run.upright and backward else set()
        span = _Span(glyphs, list(advances), leading, trailing, run.marks, upright=run.upright, stacked=run.stacked)
        span.attached = run.attached
        adjusted = False
        as_path = realization.source is None
        arabic = run.script in (ARABIC, SYRIAC)
        # Arabic and the scripts of India have whole pixels whatever the hint.
        in_pixels = arabic or run.script in (DEVANAGARI, THAANA)
        wanted = not self.metrics.monospaced and (self.grid_fitted or leading < 0 or trailing < 0)
        wanted = wanted and run.script != CONTROL
        if not as_path and (wanted or in_pixels):
            adjusted = True
            if self.grid_fitted or in_pixels:
                span.advances, offsets = self._fitted(run)
            for start, end in pairwise([0, *cuts, len(glyphs)]):
                self._adjust(
                    span,
                    advances,
                    start,
                    end,
                    first=begins and not start,
                    last=ends and end == len(glyphs),
                    part=part,
                    arabic=arabic,
                )
        world = origin = self._world(along, y)
        shifted = 0
        if not as_path:
            origin = self._cell(world, -span.moved if backward else span.moved, whole=adjusted)
            if not self.vertical:
                y1, y2 = (rounded(f32(sub(value, self.rect[1]) * self.scale)) for value in (world[1], origin[1]))
                shifted = y2 - y1
        # A path counts backwards with a negative scale, which rounds the other way.
        scale, follow = (-self.scale, add) if backward and as_path else (self.scale, sub if backward else add)
        steps = [divide(float(width), scale) for width in span.advances]
        x, y_ = origin
        if self.vertical:
            points = [(x, down) for down in accumulate(steps[:-1], follow, initial=y_)]
        else:
            points = [(across, y_) for across in accumulate(steps[:-1], follow, initial=x)]
        spread = run.upright and bool(run.stacked) and realization.compatible and not as_path
        if spread:
            offsets = self._side_by_side(run, offsets)
        if not (offsets and any(map(any, offsets))):
            offsets = None
        if backward:
            points = self._backward(points, glyphs, offsets, as_path=as_path, upright=run.upright)
        elif offsets:
            points = [self._shifted(point, offset) for point, offset in zip(points, offsets, strict=True)]
        if not as_path:
            points = self.matrix.transform(points)
        if run.upright:
            points = self._hung(
                points,
                glyphs,
                realization,
                as_path=as_path,
                stacked=run.stacked,
                side_by_side=spread,
                marks=run.marks,
                attached=run.attached,
                widths=run.widths,
            )
        shown = [at for at in range(len(glyphs)) if at not in hidden]
        drawn: list[Drawn] = [text.placed(tuple(glyphs[at] for at in shown), [points[at] for at in shown])]
        rules = []
        for at, stop in keys:
            before, width = sum(span.advances[:at]), sum(span.advances[at:stop])
            if stop == len(glyphs) and ends:
                width += span.short
            start, end = (divide(float(value), self.scale) for value in (before, before + width))
            axis = int(self.vertical)
            begin = list(origin)
            if backward:
                start, end = sub(origin[axis], end), sub(origin[axis], start)
            else:
                start, end = add(start, origin[axis]), add(end, origin[axis])
            begin[axis] = start
            rules += self._between(tuple(begin), end)
        # A path waits until after its lines.
        drawn = [*rules, *drawn] if as_path else [*drawn, *rules]
        return drawn, span.moved if begins else 0, span.short if ends else 0, shifted

    def _backward(
        self,
        points: list[PointF],
        glyphs: Sequence[int],
        offsets: Sequence[tuple[int, int]] | None,
        *,
        as_path: bool,
        upright: bool = False,
    ) -> list[PointF]:
        """The left ends of glyphs for their right ones, which are an advance away as the font has it at the size.

        That of ``upright`` glyphs is the height of their cells. Glyphs that are paths have it with the tracking.
        """
        if as_path:
            unit, factor = divide(f32(self.size * self.scale), float(self.units)), self.tracking
            width = lambda index: design_advance(self.face, index, embolden=self.text.bold)  # noqa: E731
        else:
            matrix = self.text.turned
            unit, factor = self.per_pixel, matrix.x_scale
            width = self._realized_advance
        if upright:
            cells = self.upright.cells(compatible=self.realization.compatible and not as_path, natural=self.natural)
            width = lambda index: cells(index)[1]  # noqa: E731
        widths = {index: rounded(f32(f32(width(index) * unit) * factor)) for index in set(glyphs)}
        axis, result = int(self.vertical), []
        for index, point, (along, up) in zip(glyphs, points, offsets or [(0, 0)] * len(glyphs), strict=True):
            place = list(point)
            if as_path:
                moved = (divide(float(value), -self.scale) for value in (along, widths[index]))
                place[axis] = add(place[axis], add(*moved))
            else:
                for value in (widths[index], along):
                    place[axis] = sub(place[axis], divide(float(value), self.scale))
            up = divide(float(up), self.scale)
            place[1 - axis] = add(up, place[0]) if self.vertical else sub(place[1], up)
            result.append(tuple(place))
        return result

    def _side_by_side(self, run: _Glyphs, offsets: Sequence[tuple[int, int]] | None) -> list[tuple[int, int]]:
        """The offsets of upright glyphs fitted to the grid, with the glyphs of a cluster side by side across the column.

        GDI+ has them from DirectWrite, which turns a cluster of sideways glyphs in whole pixels: the middle of each
        glyph is half its own width, rounded down, after its pen, and the pens begin half the cluster's advances,
        rounded down, before the middle of the column. A simulated italic moves each glyph down the column by its
        middle's lean, in whole pixels. Each glyph then hangs by its own width.
        """
        cells = self.upright.cells(compatible=True, natural=self.natural)
        _, factor, back = self._pixel_advance(True)
        pixels = (lambda units: floor(float32(units * factor) + 0.5)) if factor != 1 else (lambda units: units)
        glyphs, stacked, widths = run.glyphs, run.stacked, run.widths
        result = list(offsets) if offsets else [(0, 0)] * len(glyphs)
        in_block = lambda value: rounded(f32(float32(value * back) * self.scale))  # noqa: E731
        lean = OBLIQUE if self.upright.italic else 0
        at = 0
        while at < len(glyphs):
            end = at
            while end in stacked:
                end += 1
            places = range(at, end + 1)
            if end > at:
                advances = [
                    0 if place in run.marks else pixels(widths.get(place, cells(glyphs[place])[0])) for place in places
                ]
                pen = 1 - sum(advances) >> 1
                for place, advance in zip(places, advances, strict=True):
                    if place in run.attached:
                        continue  # It keeps its place by the anchors.
                    middle = (pixels(cells(glyphs[place])[0]) >> 1) + pen
                    along, up = result[place]
                    result[place] = along + in_block(lean * middle + 0x8000 >> 16), up + in_block(middle)
                    pen += advance
            at = end + 1
        return result

    def _hung(
        self,
        points: list[PointF],
        glyphs: Sequence[int],
        realization: Realization,
        *,
        as_path: bool,
        stacked: Container[int] = (),
        side_by_side: bool = False,
        marks: Container[int] = (),
        attached: Mapping[int, int] | None = None,
        widths: Mapping[int, int] | None = None,
    ):
        """The origins of upright glyphs, which hang from the line in their cells.

        The glyphs of a cluster stand side by side as in horizontal text, and the cluster in the middle of its cell.
        If they are ``side_by_side`` already, each glyph hangs by its own width. ``widths`` replace those of some
        glyphs, and ``attached`` marks keep their places from their bases' origins.
        """
        widths = widths or {}
        text = self.upright
        cells = text.cells(compatible=realization.compatible and not as_path, natural=self.natural)
        design = text.cells(compatible=False)
        matrix, from_ink = text.baseline, text.slants_from_ink(realization)
        if as_path:
            # Glyphs that are paths have widths in the font's own direction with the tracking, as advances have.
            unit = divide(self.size, float(self.units))
            matrix = Matrix(f32(unit * self.tracking), 0.0, 0.0, unit)
        result, at = [], 0
        while at < len(glyphs):
            end = at
            while end in stacked:
                end += 1
            places = range(at, end + 1)
            if side_by_side and end > at:
                hangs = [cells(glyphs[place])[0] for place in places]
            else:
                # A cluster of several glyphs stands in its cell by the font's own widths, whatever the hint.
                measure = cells if end == at else design
                sizes = [0 if place in marks else widths.get(place, measure(glyphs[place])[0]) for place in places]
                if end == at and at not in widths and at not in marks and not as_path:
                    sizes = [text.alone(glyphs[at], sizes[0], realization)]
                # Centring a cluster narrower by twice the pen moves the glyph along by the pen.
                hangs = [sum(sizes) - 2 * pen for pen in accumulate(sizes[:-1], initial=0)]
            for place, hang in zip(places, hangs, strict=True):
                # A mark hangs as the first glyph of its cluster.
                _, height, top = cells(glyphs[at if place in marks else place])
                across, down = text.hung(glyphs[place], (hang, height, top), matrix, from_ink=from_ink)
                x, y = points[place]
                result.append((add(x, across), add(y, down)))
            at = end + 1
        for mark, at in (attached or {}).items():
            # The mark's offset from its place already holds its way from its base's.
            (x, y), (left, top) = result[at], points[at]
            result[mark] = add(x, sub(points[mark][0], left)), add(y, sub(points[mark][1], top))
        return result

    @cached_property
    def _realized_advance(self) -> Callable[[int], int]:
        """Advances in font units of the font as it is drawn."""
        if self.realization.compatible:
            return self.compatible_advance(self.text.em_linear(self.text.turned))
        return lambda index: design_advance(self.face, index, embolden=self.text.bold)

    def _shifted(self, point: PointF, offset: tuple[int, int]) -> PointF:
        """A place in world units that is moved along the text and up."""
        along, up = (divide(float(value), self.scale) for value in offset)
        x, y = point
        return (add(up, x), add(along, y)) if self.vertical else (add(along, x), sub(y, up))

    def _between(self, start: PointF, end: float) -> Iterator[Rule]:
        """The line under a hotkey."""
        unit = divide(self.size, float(self.units))
        position, thickness = self.metrics.underline
        width, offset = self.pen_width(f32(thickness * unit)), f32(position * unit)
        if self.vertical:
            x = add(offset, start[0])
            yield Rule((x, start[1]), (x, end), width)
        else:
            y = sub(start[1], offset)
            yield Rule((start[0], y), (end, y), width)

    def _cell(self, origin: PointF, moved: int, *, whole: bool) -> PointF:
        """The begin of a run, at whole pixels from the origin of the transform if ``whole``."""
        x, y = origin
        if moved:
            distance = divide(float(moved), self.scale)
            x, y = (x, add(distance, y)) if self.vertical else (add(distance, x), y)
        if whole and self.matrix.simple:
            m11, m22 = self.matrix.m11, self.matrix.m22
            x = divide(float(rounded(f32(m11 * x))), m11) if m11 else x
            y = divide(float(rounded(f32(m22 * y))), m22) if m22 else y
        return x, y

    def _pixel_advance(self, upright: bool) -> tuple[Callable[[int], int], float, float]:
        """Advances in font units, the pixels to such a unit, and back to world units."""
        if upright not in self._pixels:
            self._pixels[upright] = self._pixel_measures(upright)
        return self._pixels[upright]

    def _pixel_measures(self, upright: bool) -> tuple[Callable[[int], int], float, float]:
        matrix, small = self.matrix, 2.0**-16
        m11, m12, m21, m22 = (abs(value) for value in (matrix.m11, matrix.m12, matrix.m21, matrix.m22))
        factor = 1.0
        if m12 < small and m21 < small:
            sides = m11, m22
        elif m11 < small and m22 < small:
            sides = m12, m21
        else:
            sides = 0.0, 1.0
        if abs(float32(sides[0] - sides[1])) < small:
            factor = float32(float32(self.size * sides[0]) / self.units)
        whole = float32(factor * self.units)
        linear = matrix.m11, matrix.m12, matrix.m21, matrix.m22
        advance = self.compatible_advance(linear)
        if upright:
            found = CompatibleMeasures.create(
                self.face, self.size, sideways(linear), embolden=self.text.bold, natural=self.natural
            )
            # Glyphs of PostScript outlines keep the cells of their design.
            if found is None or not self.face.truetype:
                advance = lambda index: upright_cell(self.face, index, embolden=self.text.bold)[0]  # noqa: E731
            else:
                advance = lambda index: self.units * found.cell(index)[0] + 0x8000 >> 16  # noqa: E731
        return (
            advance,
            factor,
            float32(self.size / whole) if whole else 0.0,
        )

    def _fitted(self, run: _Glyphs) -> tuple[list[int], list[tuple[int, int]] | None]:
        """Advances and offsets of whole pixels, in units of the block."""
        advance, factor, back = self._pixel_advance(run.upright)
        pixels = {index: advance(index) for index in {*run.glyphs, *([0] if run.defaulted else [])}}
        if factor != 1:
            pixels = {index: floor(float32(units * factor) + 0.5) for index, units in pixels.items()}
        in_block = lambda value: rounded(f32(float32(value * back) * self.scale))  # noqa: E731
        advances = [pixels[0 if at in run.defaulted else index] for at, index in enumerate(run.glyphs)]
        offsets = None
        if run.positioned is not None:
            moved, offsets = run.positioned(advances, floor(float32(factor * self.units) + 0.5))
            advances[: len(moved)] = moved
            offsets = _from_stacked(offsets, advances, run.attached, run.stacked)
            offsets = [tuple(map(in_block, offset)) for offset in offsets]
            offsets += [(0, 0)] * (len(advances) - len(offsets))
        # The last glyph of an upright cluster advances by the tallest cell of all its glyphs.
        carried = set()
        for at in range(len(advances)) if run.upright else ():
            if at not in run.stacked and at - 1 in run.stacked:
                begin = at
                while begin - 1 in run.stacked:
                    begin -= 1
                advances[at] = max(pixels[run.glyphs[member]] for member in range(begin, at + 1))
                carried.add(at)
        return [
            0 if at in run.empty and at not in carried else in_block(value) for at, value in enumerate(advances)
        ], offsets

    def _adjust(
        self,
        span: _Span,
        advances: list[int],
        start: int,
        end: int,
        *,
        first: bool,
        last: bool,
        part: _Part,
        arabic: bool,
    ) -> None:
        """Make advances sum up to the unrounded ones, or nearly, for the glyphs from ``start`` to ``end``."""
        blank, glyphs, widths = self.blank, span.glyphs, span.advances
        is_blank = lambda at: glyphs[at] == blank and widths[at] != 0  # noqa: E731
        width = f32(f32(design_advance(self.face, blank, embolden=self.text.bold) * self.size) * self.scale)
        width = rounded(divide(width, float(self.units)))
        begin, stop = start, end
        while begin < stop and is_blank(begin):
            widths[begin] = width
            begin += 1
        while stop > begin and is_blank(stop - 1):
            stop -= 1
            widths[stop] = width
        count = stop - begin
        if count < 2:
            if count:
                widths[begin] = advances[begin]
            if last:
                span.short = 0
            return
        span.leading += width * (begin - start)
        places = range(begin, stop)
        blanks = [is_blank(at) for at in places]
        spaces = sum(blanks)
        blank_ideal, blank_now = (
            sum(values[at] for at, one in zip(places, blanks, strict=True) if one) for values in (advances, widths)
        )
        missing = sum(advances[at] for at in places) - sum(widths[at] for at in places)
        alignment = self._alignment(swapped=part.backward != self.backward)
        if (first or last) and not self.flags & Flag.NO_FIT_BLACK_BOX:
            realization = self.upright.realization if span.upright else self.realization
            glyphs_here = [glyphs[at] for at in places]
            stacked = [at - begin for at in places if at in span.stacked]
            attached = [at - begin for at in places if at in span.attached]
            options = {"backward": part.backward, "upright": span.upright, "stacked": stacked, "attached": attached}
            before, after = self.bearings(glyphs_here, realization, **options)
            per_pixel = self._per_pixel(span.upright)
            if first:
                free = rounded(f32(f32(before * per_pixel) * 0.0625))
                if free < 0:
                    span.leading += free
                    if span.leading < 0:
                        missing += span.leading
                        span.moved -= span.leading
                        span.leading = 0
                elif free > 0 > missing and alignment != StringAlignment.NEAR:
                    missing += free
                    span.moved -= free
            if last:
                free = rounded(f32(f32(after * per_pixel) * 0.0625))
                if free < 0:
                    span.trailing += free
                    if span.trailing < 0:
                        missing += span.trailing
                        span.trailing = 0
                elif free > 0 > missing and alignment != StringAlignment.FAR:
                    missing += free
        if not missing:
            if last:
                span.short = 0
            return
        letters = sum(not one and at not in span.marks for at, one in zip(places, blanks, strict=True))
        if spaces + letters < 2:
            # A letter with its marks stays together in the middle.
            half = _quotient(missing, 2)
            span.moved += half
            widths[stop - 1] += missing - half
            if last:
                span.short = half - missing
            return
        em = rounded(f32(self.size * self.scale))
        # The room beside the text takes the difference first.
        held = 0
        if alignment == StringAlignment.NEAR and last:
            if missing < -span.trailing:
                held = -span.trailing
                missing += span.trailing
            elif missing < em:
                widths[stop - 1] += missing
                span.short = -missing
                return
            else:
                held = em
                missing -= em
        elif alignment == StringAlignment.CENTER and first and last:
            room = min(span.leading, span.trailing)
            if -2 * room <= missing:
                half = _quotient(missing, 2)
                span.moved += half
                widths[stop - 1] += missing - half
                span.short = -(missing - half)
                return
            missing -= 2 * room
            # GDI+ moves the text to the right here, though it is too long.
            span.moved += room
            held = room
        elif alignment == StringAlignment.FAR and first:
            if missing < -span.leading:
                span.moved -= span.leading
                missing += span.leading
            elif missing < em:
                span.moved += missing
                if last:
                    span.short = 0
                return
            else:
                span.moved += em
                missing -= em
        least = rounded(divide(f32(self.size * self.scale), 6.0))
        if arabic and missing > 0 and not spaces:
            # Letters that join would come apart.
            half = missing // 2
            span.moved += half
            held += missing - half
        elif spaces and (
            max(least * spaces, blank_ideal // 2) - blank_ideal <= missing <= blank_ideal or arabic and missing > 0
        ):
            space = _quotient(spaces // 2 + missing + blank_now, spaces)
            for at, one in zip(places, blanks, strict=True):
                if one:
                    widths[at] = space
        else:
            self._spread(span, places, blanks, missing, least, blank_ideal, blank_now)
        widths[stop - 1] += held
        if last:
            span.short = -held

    @cached_property
    def per_pixel(self) -> float:
        """Units of the block to a pixel."""
        return self._per_pixel(False)

    def _per_pixel(self, upright: bool) -> float:
        """The same, which GDI+ measures across for upright glyphs, whatever the direction of the text."""
        matrix = self.matrix
        x, y = (matrix.m21, matrix.m22) if self.vertical and not upright else (matrix.m11, matrix.m12)
        length = root(add(f32(y * y), f32(x * x)))
        return divide(self.scale, length) if length > 0 else 0.0

    def _spread(self, span: _Span, places: range, blanks: list[bool], missing, least, ideal, now) -> None:
        """Put blanks at their limit, and the rest between letters in whole pixels."""
        spaces, widths = sum(blanks), span.advances
        space = 0
        if spaces:
            space = _quotient(ideal * 2, spaces) if missing >= 0 else least
            missing += now - spaces * space
        groups = sum(one and not before for before, one in zip([False, *blanks], blanks, strict=False))
        letters = [at not in span.marks for at in places]
        gaps = sum(letters) - sum(one and letter for one, letter in zip(blanks, letters, strict=True)) - groups - 1
        per_pixel = self._per_pixel(span.upright)
        pixel = rounded(per_pixel)
        each, wider = 0, 0
        if gaps < 1:
            if spaces:
                space += _quotient(spaces // 2 + missing, spaces)
        elif pixel < 1:
            each = _quotient(missing, gaps)
        else:
            each = _quotient(_quotient(missing, pixel), gaps)
            missing += _quotient(pixel, -2) - pixel * each * gaps
            wider = _quotient(missing, pixel)
            if wider < 0:
                each = rounded(f32((each - 1) * per_pixel))
                wider += gaps
            else:
                each = rounded(f32(each * per_pixel))
        for number, (at, one) in enumerate(zip(places, blanks, strict=True)):
            if one:
                widths[at] = space
            elif number + 1 < len(blanks) and letters[number + 1] and not blanks[number + 1]:
                widths[at] += each + (pixel if wider > 0 else 0)
                wider -= 1


class _Substitute(_Block):
    """A block as it lays out the characters of a face that stands in for its font."""

    def __init__(self, block: _Block, face: FontFace):
        text = block.text.substitute(face, block.face)
        _Layout.__init__(
            self,
            block.characters,
            block.rect,
            block.format,
            block.style,
            text,
            block.mode,
            block.realize,
            block.cmaps(face),
        )
        self.unit = f32(divide(self.size, float(self.units)) * block.scale)
        self.known = {}
        # All else is the block's: the direction, the units, the lines around the glyphs, and the glyphs themselves.
        self.vertical, self.backward = block.vertical, block.backward
        self.scale, self.tracking = block.scale, block.tracking
        self.leading, self.trailing = block.leading, block.trailing
        self.ascent, self.descent = block.ascent, block.descent
        self.shaped, self.shown, self.blocks = block.shaped, block.shown, block.blocks


# Painting


def string_layers(
    engine: TextEngine,
    record: DrawString,
    format: StringFormat | None,
    font: Font,
    color: int,
    stage: aliased.Stage,
    mode: TextMode = TextMode(),  # noqa: B008 - it cannot change
    *,
    page: float = 1.0,
    copy: bool = False,
    ink: Ink | None = None,
    clipped: Callable[[tuple[float, float, float, float]], aliased.Stage],
) -> list[Layer]:
    """What a record paints, or ``UnsupportedOperation`` for text that cannot be drawn.

    The arguments are those of ``driver_string_layers``. ``clipped`` gives the
    stage with the clip reduced to a rectangle in world units.
    """
    if copy and mode.smoothing is Smoothing.CLEAR_TYPE:
        return []  # GDI+ refuses the record, whatever the font.
    left, top, right, bottom = stage.clip
    if left >= right or top >= bottom or not record.text:
        return []
    if format is not None and not (format.tracking >= 0 and isfinite(format.tracking)):
        format = None  # GDI+ does not make an object of such a format.
    x, y, width, height = record.layout
    flags = format.flags if format is not None else 0
    clips = bool(width and height and not flags & Flag.NO_CLIP)
    if clips and not (width > 0 and height > 0 and _reaches(record.layout, stage)):
        return []
    request, face = resolve(engine.fonts, font)
    vertical = bool(flags & Flag.DIRECTION_VERTICAL)
    text = PlacedText(font, face, (), stage, font_scale(font.unit, stage.dpi, page), vertical=vertical)
    if not text.size > 0 or not isfinite(text.size) or stage.matrix.inverse() is None:
        return []
    cmap = lambda characters: list(engine.character_glyphs(face, characters))  # noqa: E731
    parts = (
        code_units(record.text),
        record.layout,
        format,
        font.style,
        text,
        mode,
        lambda text: engine.realize(text, mode),
        cmap,
    )
    charge_bitmap_work(STRING_WORK + CHARACTER_WORK * len(record.text))
    layout = _Line(*parts)
    result = layout.draw()
    if result is not None:
        drawn, clip = result
    else:
        options = {
            "shaping": engine.shaping,
            "stand_ins": Fallback(engine.fonts, face, request),
            "cmaps": lambda face: lambda characters: list(engine.character_glyphs(face, characters)),
        }
        layout = _Block(*parts, **options)
        drawn, clip = layout.draw(), clips
        for block in layout.blocks.values():
            engine.fonts.report_fallback(request, block.face)
    if not drawn:
        return []
    if layout.guessed:
        engine.approximate(THAI_AND_LAO)
    if any(isinstance(item, PlacedText) and item.face is face and 0 in item.glyphs for item in drawn):
        engine.fonts.report_missing(request, face)
    if clip:
        stage = clipped(layout.rect)
        if stage.clip[0] >= stage.clip[2] or stage.clip[1] >= stage.clip[3]:
            return []
    layers = []
    grid = EIGHT_BY_FOUR if _smooth_rules(layout, mode) else None
    for item in drawn:
        own = copied(ink)  # A brush is prepared for each shape, before any of them is painted.
        if isinstance(item, PlacedText):
            item.stage = stage
            layers += engine.draw(
                item, item.realization or layout.realization, color, mode.contrast, copy=copy, ink=own
            )
        else:
            pen = PenStyle.of(Pen(item.width, SolidBrush(color), UnitType.PIXEL))
            line, ruled = polyline((item.start, item.end)), replace(stage, grid=grid, ink=own)
            runs = aliased.stroke_shape(line, pen, ruled, opaque=color >> 24 == 255)
            layers.append(Layer(runs, color, grid, ink=own))
    return layers


def _reaches(rect: tuple[float, float, float, float], stage: aliased.Stage) -> bool:
    """Whether any of a rectangle can be seen. GDI+ rounds it to pixels, and adds one."""
    x, y, width, height = rect
    x, y, width, height = transformed_box(x, y, add(x, width), add(y, height), stage.matrix)
    if not (-REACH <= x <= REACH and -REACH <= y <= REACH and width <= REACH and height <= REACH):
        return False
    box = floor_int(x), floor_int(y), 1 - floor_int(-add(width, x)), 1 - floor_int(-add(height, y))
    return stage.area.overlaps(box)


def _substitutes_digits(format: StringFormat | None, characters: str) -> bool:
    """Whether the format asks for other digits. The user's own choice is that of an English Windows.

    GDI+ only tells DirectWrite of another script for the numbers, and this
    leaves their digits as they are.
    """
    if format is None or format.digit_substitution not in (DigitSubstitution.NATIONAL, DigitSubstitution.TRADITIONAL):
        return False
    return format.digit_language & 0x3FF in OTHER_DIGITS and any(c in "0123456789" for c in characters)


def _smooth_rules(layout: _Layout, mode: TextMode) -> bool:
    """Whether lines are anti-aliased, as the glyphs may be."""
    as_path = layout.realization.source is None
    if mode.smoothing is not Smoothing.GRAY or layout.realization.smoothing is not Smoothing.GRAY:
        return False
    if not mode.fitted or as_path:
        return True
    matrix = layout.text.turned
    values = [_fixed(value) for value in (matrix.m11, matrix.m12, matrix.m21, matrix.m22)]
    return bool((values[1] or values[2]) and (values[0] or values[3]))


def _from_stacked(offsets: list, advances: Sequence[int], attached: Mapping[int, int], stacked: Container[int]) -> list:
    """The offsets of marks that GPOS attaches to an upright glyph standing in its cluster's place.

    GPOS places them from the base with its own advance, which the layout gives to the cluster's last glyph instead,
    so they keep that advance in their offsets.
    """
    result = list(offsets)
    for mark, base in attached.items():
        if base in stacked and mark < len(result):
            along, up = result[mark]
            result[mark] = along + sum(advances[base:mark]), up
    return result
