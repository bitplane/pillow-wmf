"""``DrawString``: text that GDI+ lays out itself, in a rectangle and with a string format.

GDI+ has two ways of doing so. A single line that fits and needs no shaping
goes through a short one, ``string_layout.Line``, which places glyphs in pixels. All other
text goes through ``_Block``, which breaks lines and places glyphs in units of
1/2048 em, and comes to pixels only at the end. Both make a line as long as the
font's unrounded advances say, also where each glyph has whole pixels, but
they do not distribute the difference in the same way.

Positions, lines and the choice of glyphs follow GDI+ exactly, with ligatures and
kerning in a block. Parts of a line that run the other way are placed as a whole
first, and then what is in them (``_Part``). Lines that end inside Thai or Lao words
are the exception: ICU's dictionary chooses those words, and
``TextEngine.approximate`` says so.
"""

from bisect import bisect_left
from collections.abc import Callable, Container, Iterator, Sequence
from copy import copy as copied
from dataclasses import dataclass, replace
from functools import cached_property
from itertools import accumulate, pairwise
from math import isfinite

from ..budget import charge_bitmap_work
from ..font import FontFace
from ..numeric import trunc_div
from ..scripts import ARABIC, DEVANAGARI, SYRIAC, THAANA
from . import aliased, string_layout
from .antialias import EIGHT_BY_FOUR
from .areas import Area
from .constants import FontStyle, StringAlignment, StringTrimming, UnitType
from .constants import StringFormatFlag as Flag
from .drawing import DrawString
from .fallback import Fallback
from .glyphs import Smoothing, design_advance
from .line_breaking import Line
from .objects import Font, StringFormat
from .outline import polyline, transformed_box
from .penstyle import PenStyle
from .scripts import CONTROL, code_units
from .shaped_lines import Placed, ShapedLines
from .single import PointF, RectF, add, divide, f32, floor_int, root, rounded, sub
from .sized_face import IDEAL, Glyphs, PlacedText, SizedFace, cells_of_one, fixed
from .string_layout import PLAIN, Drawn, Rule
from .text_engine import TextEngine, TextMode, font_scale, resolve
from .text_layers import Layer

THAI_AND_LAO = "Thai or Lao text wrapped between words that ICU's dictionary finds, not Windows'"
REACH = 2.0**30  # GDI+ does not draw in a rectangle that reaches further than this many pixels.
# The work of laying out a string, each of its characters, and each of those that get a place.
STRING_WORK, CHARACTER_WORK, RUN_WORK, PLACED_WORK = 30_000, 400, 3000, 1500


@dataclass
class _Part:
    """The characters of one level on a line with all higher ones between them, and where they begin."""

    begin: int  # As a distance in the order of the text.
    origin: int
    backward: bool
    # How far the characters are from their room, which lines along them fill.
    aside: int = 0

    def place(self, position: int) -> int:
        """Where something with a distance is across."""
        return self.origin + (self.begin - position if self.backward else position - self.begin)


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
    # Which of upright glyphs share a cell, and marks that GPOS attaches.
    cells: Sequence[range] = ()
    attached: Container[int] = ()


class _Block(ShapedLines):
    """Lines of text in units of 1/2048 em."""

    def _whole_lines(self) -> tuple[list[Placed], int]:
        lines, total = self._lines()
        if self.trimming == StringTrimming.ELLIPSIS_PATH and self._shorten(lines):
            lines, total = self._lines()
        return lines, total

    def _height(self, total: int) -> tuple[float, int]:
        """The height of so many units of lines in world units, and the units that they leave free."""
        height = divide(float(total), self.scale)
        if self.format is None or self.format.leading_margin:
            height = add(f32(self.size * 0.125), height)
        return height, rounded(f32(self.down * self.scale)) - rounded(f32(self.scale * height))

    def measure(self) -> RectF | None:
        """The box around the lines in world units."""
        if not self.across >= 0 or not self.characters or self.shaped.broken:
            return None
        lines, total = self._whole_lines()
        if not lines:
            return None
        height, free = self._height(total)
        down = 0
        match self.format.line_alignment if self.format is not None else StringAlignment.NEAR:
            case StringAlignment.CENTER:
                down = trunc_div(free, 2)
            case StringAlignment.FAR:
                down = free
        begin = min(placed.left for placed in lines) - self.leading
        end = max(placed.left + placed.length for placed in lines) + self.trailing
        along = divide(float(begin), self.scale), divide(float(end - begin), self.scale)
        across = divide(float(down), self.scale), height
        x, y = self.rect[:2]
        if self.vertical:
            along, across = across, along
        return add(x, along[0]), add(y, across[0]), along[1], across[1]

    def draw(self) -> list[Drawn]:
        """What is drawn in turn."""
        shaped = self.shaped
        if not self.across >= 0 or not self.characters or shaped.broken:
            return []
        # GDI+ gives up where it reaches a run that is too long for its tables.
        too_long = min((run.start for run in shaped.runs if (run.end - run.start) * 3 // 2 + 16 > 0xFFFF), default=None)
        lines, total = self._whole_lines()
        if not lines or (too_long is not None and lines[-1].line.end > too_long):
            return []
        self.guessed = any(placed.guessed for placed in lines)
        for font in (self.font, *self.substitutes.values()):
            if not font.realize(upright=bool(shaped.cells)):
                return []
        _, free = self._height(total)
        room, top, down = rounded(f32(self.down * self.scale)), 0, 0
        match self.format.line_alignment if self.format is not None else StringAlignment.NEAR:
            case StringAlignment.CENTER:
                down, top = trunc_div(free, 2), trunc_div(-free, 2)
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

    def _drawn(self, placed: Placed, y: int) -> Iterator[Drawn]:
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
        # The lines along runs, each with its face, are drawn in their places once all of the line is known.
        drawn: list[Drawn | tuple[SizedFace, int, int, int]] = []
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
                    drawn += self._decorated(run.font, placed, part, y + shifted, start, end)
                if all(at in shaped.empty for at in range(shaped.clusters[start], shaped.before(end))):
                    continue
            # GDI+ cuts at the number of the character in the text, though it counts those of the run.
            cuts = {at for at in range(start + 1, end - start) if at in self.seams} if self.seams else ()
            cuts = sorted({shaped.clusters[start + at] - shaped.clusters[start] for at in cuts} - {0})
            keys = [
                tuple(index - shaped.clusters[start] for index in (shaped.clusters[at + 1], shaped.before(at + 2)))
                for at in self.hotkeys[bisect_left(self.hotkeys, start - 1) : bisect_left(self.hotkeys, end - 1)]
            ]
            first, glyphs = line.positions[start - line.start], self._ideal(start, measured, end)
            if line.narrowed < end:
                glyphs = self._narrowed(glyphs, shaped.clusters[max(line.narrowed, start)] - shaped.clusters[start])
            glyph_run, moved, short, shift = self._glyph_run(run.font, placed, part, first, y, glyphs, cuts, keys)
            clusters = [index - shaped.clusters[start] for index in shaped.clusters[start:end]]
            _name(glyph_run, self.characters[start:end], clusters)
            shifted = shifted or shift
            drawn += glyph_run
            if styles:
                drawn += self._decorated(run.font, placed, part, y + shifted, start, end, moved, short)
        yield from self._ruled_line(drawn, styles)
        if placed.ellipsis is not None:
            glyphs, advances = self.ellipsis
            keys = [(at + 1, at + 2) for at in self.hotkeys if at + 1 < len(glyphs)]
            dots = Glyphs(glyphs, advances)
            glyph_run = self._glyph_run(self.font, placed, main, placed.ellipsis, y, dots, [], keys)[0]
            _name(glyph_run, "\u2026" if len(glyphs) == 1 else "." * len(glyphs), range(len(glyphs)))
            yield from glyph_run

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
            unit = 1 if around.backward else -1
            origin = around.place(begin) + (-length if around.backward else length) + unit
            parts.append(_Part(begin, origin, not around.backward, around.aside + unit))
        return parts[-1]

    @staticmethod
    def _narrowed(run: Glyphs, first: int) -> Glyphs:
        """Blanks that have lost their width."""
        return replace(run, advances=[*run.advances[:first], *[0] * (len(run.advances) - first)])

    def _decorated(
        self,
        font: SizedFace,
        placed: Placed,
        part: _Part,
        y: int,
        start: int,
        end: int,
        moved: int = 0,
        short: int = 0,
    ) -> list[tuple[SizedFace, int, int, int]]:
        """Where lines go along the characters between two places, though not along the blanks at the end of the line.

        That is the face, the begin, the baseline and the length, if there is any.
        """
        first, last = (placed.line.positions[at - placed.line.start] for at in (start, end))
        length = min(last, placed.line.length) - first
        if length <= 0:
            return []
        begin, length = part.place(first) - part.aside, length + short
        return [(font, begin - length if part.backward else begin + moved, y, length - moved)]

    def _ruled_line(self, drawn: list, styles: int) -> Iterator[Drawn]:
        """The glyphs and lines of a line. Each run has its own strikeout, in its face.

        Line Services joins the underlines of a line: its place and thickness are the means of those of the runs'
        faces, weighed by the lengths of the runs.
        """
        spans = [item for item in drawn if isinstance(item, tuple) and item[3] >= 1]
        underline = None
        if styles & FontStyle.UNDERLINE and spans:
            total = sum(length for *_, length in spans)
            sums = [sum(font.underline[at] * length for font, *_, length in spans) for at in (0, 1)]
            underline = tuple(floor_int(add(divide(float(value), float(total)), 0.5)) for value in sums)
        for item in drawn:
            if isinstance(item, tuple):
                font, along, y, length = item
                yield from self._styled(font, along, y, length, styles, underline)
            else:
                yield item

    def _world(self, along: int, y: int) -> PointF:
        x, y = (y, along) if self.vertical else (along, y)
        return add(divide(float(x), self.scale), self.rect[0]), add(divide(float(y), self.scale), self.rect[1])

    def _styled(
        self, font: SizedFace, along: int, y: int, length: int, styles: int, underline: tuple[int, int] | None
    ) -> Iterator[Rule]:
        """The lines of a run. ``underline`` is the place and thickness of the line's."""
        if length < 1:
            return
        unit = font.unit
        distance = divide(float(length), self.scale)
        over, struck = font.metrics.strikeout
        for style, offset, thickness in (
            (FontStyle.STRIKEOUT, -rounded(f32(over * unit)), rounded(f32(struck * unit))),
            (FontStyle.UNDERLINE, *(underline or font.underline)),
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
        font: SizedFace,
        placed: Placed,
        part: _Part,
        first: int,
        y: int,
        run: Glyphs,
        cuts: list[int],
        keys: list[tuple[int, int]],
    ) -> tuple[list[Drawn], int, int, int]:
        """Glyphs in a row, with lines under those in ``keys``.

        Returns them with how far their begin and end moved, and how far the baseline moved down.
        """
        charge_bitmap_work(RUN_WORK + PLACED_WORK * len(run.glyphs))
        along, glyphs, advances, offsets = part.place(first), run.glyphs, run.advances, run.offsets
        text = font.upright if run.upright else font.text
        realization = text.realization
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
        span = _Span(glyphs, list(advances), leading, trailing, run.marks, upright=run.upright, cells=run.cells)
        span.attached = run.attached
        adjusted = False
        as_path = realization.source is None
        arabic = run.script in (ARABIC, SYRIAC)
        # Arabic and the scripts of India have whole pixels whatever the hint.
        in_pixels = arabic or run.script in (DEVANAGARI, THAANA)
        wanted = not font.metrics.monospaced and (font.grid_fitted or leading < 0 or trailing < 0)
        wanted = wanted and run.script != CONTROL
        if not as_path and (wanted or in_pixels):
            adjusted = True
            if font.grid_fitted or in_pixels:
                span.advances, offsets = font.fitted(run)
            for start, end in pairwise([0, *cuts, len(glyphs)]):
                self._adjust(
                    font,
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
        if realization.compatible and not as_path and any(len(cell) > 1 for cell in run.cells):
            offsets = font.side_by_side(run, offsets)
        if not (offsets and any(map(any, offsets))):
            offsets = None
        track = None
        if backward:
            if offsets:  # The left end of the text is where it would be without them.
                track = self._backward(font, points, glyphs, None, as_path=as_path, upright=run.upright)
            points = self._backward(font, points, glyphs, offsets, as_path=as_path, upright=run.upright)
        elif offsets:
            points = [self._shifted(point, offset) for point, offset in zip(points, offsets, strict=True)]
        if not as_path:
            points = self.matrix.transform(points)
            track = track and self.matrix.transform(track)
        track = track or points
        if run.upright:
            points = font.hung(run, points, as_path=as_path)
        shown = [at for at in range(len(glyphs)) if at not in hidden]
        placed = text.placed(tuple(glyphs[at] for at in shown), [points[at] for at in shown])
        placed.backward, placed.track, placed.every, placed.shown = backward, track, glyphs, shown
        placed.moved = {at for at, offset in enumerate(offsets or ()) if any(offset)}
        drawn: list[Drawn] = [placed]
        rules, places = [], list(accumulate(span.advances, initial=0)) if keys else []
        for at, stop in keys:
            before, width = places[at], places[stop] - places[at]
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
            rules.append(self.rule(font, font.metrics.underline, tuple(begin), end, vertical=self.vertical))
        # A path waits until after its lines.
        drawn = [*rules, *drawn] if as_path else [*drawn, *rules]
        return drawn, span.moved if begins else 0, span.short if ends else 0, shifted

    def _backward(
        self,
        font: SizedFace,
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
            unit, factor = divide(font.em, float(font.units)), font.tracking
            width = lambda index: design_advance(font.face, index, embolden=font.text.wider)  # noqa: E731
        else:
            matrix = font.text.turned
            unit, factor = self.per_pixel, matrix.x_scale
            width = font.realized_advance
        if upright:
            cells = font.upright.cells(
                compatible=font.text.realization.compatible and not as_path, natural=font.natural
            )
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

    def _shifted(self, point: PointF, offset: tuple[int, int]) -> PointF:
        """A place in world units that is moved along the text and up."""
        along, up = (divide(float(value), self.scale) for value in offset)
        x, y = point
        return (add(up, x), add(along, y)) if self.vertical else (add(along, x), sub(y, up))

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

    def _adjust(
        self,
        font: SizedFace,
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
        blank, glyphs, widths = font.blank, span.glyphs, span.advances
        is_blank = lambda at: glyphs[at] == blank and widths[at] != 0  # noqa: E731
        width = f32(f32(design_advance(font.face, blank, embolden=font.text.wider) * font.size) * self.scale)
        width = rounded(divide(width, float(font.units)))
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
            if span.upright:
                # A blank at the end can be a part of a cell.
                cells = [range(max(cell.start, begin), min(cell.stop, stop)) for cell in span.cells]
                cells = [cell for cell in cells if cell]
            else:
                cells = cells_of_one(places)
            options = {"backward": part.backward, "upright": span.upright, "attached": span.attached}
            before, after = font.bearings(glyphs, cells, **options)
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
            half = trunc_div(missing, 2)
            span.moved += half
            widths[stop - 1] += missing - half
            if last:
                span.short = half - missing
            return
        em = rounded(font.em)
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
                half = trunc_div(missing, 2)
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
        least = rounded(divide(font.em, 6.0))
        if arabic and missing > 0 and not spaces:
            # Letters that join would come apart.
            half = missing // 2
            span.moved += half
            held += missing - half
        elif spaces and (
            max(least * spaces, blank_ideal // 2) - blank_ideal <= missing <= blank_ideal or arabic and missing > 0
        ):
            space = trunc_div(spaces // 2 + missing + blank_now, spaces)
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
            space = trunc_div(ideal * 2, spaces) if missing >= 0 else least
            missing += now - spaces * space
        groups = sum(one and not before for before, one in zip([False, *blanks], blanks, strict=False))
        letters = [at not in span.marks for at in places]
        gaps = sum(letters) - sum(one and letter for one, letter in zip(blanks, letters, strict=True)) - groups - 1
        per_pixel = self._per_pixel(span.upright)
        pixel = rounded(per_pixel)
        each, wider = 0, 0
        if gaps < 1:
            if spaces:
                space += trunc_div(spaces // 2 + missing, spaces)
        elif pixel < 1:
            each = trunc_div(missing, gaps)
        else:
            each = trunc_div(trunc_div(missing, pixel), gaps)
            missing += trunc_div(pixel, -2) - pixel * each * gaps
            wider = trunc_div(missing, pixel)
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


def _name(drawn: Sequence[Drawn], characters: str, clusters: Sequence[int]) -> None:
    """Note which characters glyphs are for."""
    for item in drawn:
        if isinstance(item, PlacedText):
            item.characters, item.clusters = characters, clusters


# Painting


def string_layers(
    engine: TextEngine,
    record: DrawString,
    format: StringFormat | None,
    font: Font,
    stage: aliased.Stage,
    mode: TextMode = TextMode(),  # noqa: B008 - it cannot change
    *,
    page: float = 1.0,
    copy: bool = False,
    clipped: Callable[[RectF], Area],
) -> list[Layer]:
    """What a record paints, or ``UnsupportedOperation`` for text that cannot be drawn.

    The arguments are those of ``driver_string_layers``. ``clipped`` gives the
    clip reduced to a rectangle in world units.
    """
    if copy and mode.smoothing is Smoothing.CLEAR_TYPE:
        return []  # GDI+ refuses the record, whatever the font.
    text, drawn, clip = placed_string(engine, record, format, font, stage, mode, page)
    if not drawn:
        return []
    if clip is not None:
        stage = replace(stage, area=clipped(clip))
        if stage.clip[0] >= stage.clip[2] or stage.clip[1] >= stage.clip[3]:
            return []
    layers = []
    grid = EIGHT_BY_FOUR if _smooth_rules(text, mode) else None
    for item in drawn:
        # A brush is prepared for each shape, before any of them is painted.
        own = replace(stage, grid=grid, ink=copied(stage.ink))
        if isinstance(item, PlacedText):
            item.stage = own
            layers += engine.draw(item, item.realization, mode.contrast, copy=copy)
        else:
            pen = PenStyle(item.width, UnitType.PIXEL)
            layers.append(Layer(aliased.stroke_shape(polyline((item.start, item.end)), pen, own), own.ink, grid))
    return layers


def _placed(engine: TextEngine, face: FontFace, format: StringFormat | None, font: Font, stage, page: float):
    vertical = bool(format is not None and format.flags & Flag.DIRECTION_VERTICAL)
    return PlacedText(font, face, (), stage, font_scale(font.unit, stage.dpi, page), engine.fonts, vertical=vertical)


def _parts(engine: TextEngine, record: DrawString, format: StringFormat | None, font: Font, text, mode: TextMode):
    """What lays out the text of a record."""
    charge_bitmap_work(STRING_WORK + CHARACTER_WORK * len(record.text))
    sized = SizedFace(engine, text, mode, (format or PLAIN).tracking)
    return code_units(record.text), record.layout, format, font.style, sized


def placed_string(
    engine: TextEngine,
    record: DrawString,
    format: StringFormat | None,
    font: Font,
    stage: aliased.Stage,
    mode: TextMode,
    page: float,
    simple: bool = True,
) -> tuple[PlacedText | None, Sequence[Drawn], RectF | None]:
    """The font of a string, its glyphs and lines in their places, and the rectangle that clips them if any does.

    GDI+ lays a ``simple`` line out without kerning, but not while it records.
    """
    nothing = None, (), None
    left, top, right, bottom = stage.clip
    if left >= right or top >= bottom or not record.text:
        return nothing
    if format is not None and not (format.tracking >= 0 and isfinite(format.tracking)):
        format = None  # GDI+ does not make an object of such a format.
    x, y, width, height = record.layout
    flags = format.flags if format is not None else 0
    clips = bool(width and height and not flags & Flag.NO_CLIP)
    if clips and not (width > 0 and height > 0 and _reaches(record.layout, stage)):
        return nothing
    request, face = resolve(engine.fonts, font)
    text = _placed(engine, face, format, font, stage, page)
    if not text.size > 0 or not isfinite(text.size) or stage.matrix.inverse() is None:
        return nothing
    parts = _parts(engine, record, format, font, text, mode)
    layout = string_layout.Line(*parts)
    result = layout.draw() if simple else None
    if result is not None:
        drawn, clip = result
    else:
        layout = _Block(*parts, shaping=engine.shaping, stand_ins=Fallback(engine.fonts, face, request))
        drawn, clip = layout.draw(), clips
        for other in layout.substitutes.values():
            engine.fonts.report_fallback(request, other.face)
    if not drawn:
        return nothing
    if layout.guessed:
        engine.approximate(THAI_AND_LAO)
    if any(isinstance(item, PlacedText) and item.face is face and 0 in item.glyphs for item in drawn):
        engine.fonts.report_missing(request, face)
    return text, drawn, layout.rect if clip else None


def string_box(
    engine: TextEngine,
    record: DrawString,
    format: StringFormat | None,
    font: Font,
    stage: aliased.Stage,
    mode: TextMode,
    *,
    page: float = 1.0,
) -> RectF | None:
    """What GDI+ measures of a record in world units, with the margins beside its lines. None without a line."""
    request, face = resolve(engine.fonts, font)
    parts = _parts(engine, record, format, font, _placed(engine, face, format, font, stage, page), mode)
    return _Block(*parts, shaping=engine.shaping, stand_ins=Fallback(engine.fonts, face, request)).measure()


def _reaches(rect: tuple[float, float, float, float], stage: aliased.Stage) -> bool:
    """Whether any of a rectangle can be seen. GDI+ rounds it to pixels, and adds one."""
    x, y, width, height = rect
    x, y, width, height = transformed_box(x, y, add(x, width), add(y, height), stage.matrix)
    if not (-REACH <= x <= REACH and -REACH <= y <= REACH and width <= REACH and height <= REACH):
        return False
    box = floor_int(x), floor_int(y), 1 - floor_int(-add(width, x)), 1 - floor_int(-add(height, y))
    return stage.area.overlaps(box)


def _smooth_rules(text: PlacedText, mode: TextMode) -> bool:
    """Whether lines are anti-aliased, as the glyphs may be."""
    as_path = text.realization.source is None
    if mode.smoothing is not Smoothing.GRAY or text.realization.smoothing is not Smoothing.GRAY:
        return False
    if not mode.fitted or as_path:
        return True
    matrix = text.turned
    values = [fixed(value) for value in (matrix.m11, matrix.m12, matrix.m21, matrix.m22)]
    return bool((values[1] or values[2]) and (values[0] or values[3]))
