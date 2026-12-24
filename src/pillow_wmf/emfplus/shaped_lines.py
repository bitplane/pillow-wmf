"""The characters of a block of text as glyphs, and the lines that they are broken into."""

from bisect import bisect_left, bisect_right
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from functools import cached_property
from itertools import accumulate, pairwise
from operator import attrgetter

from ..budget import charge_bitmap_work, charge_painting
from ..characters import NO_BREAK_SPACE
from ..font import FontFace
from ..numeric import float32, trunc_div
from ..scripts import ARABIC, HEBREW
from ..shaped_glyphs import ShapedRun, Shaping
from .constants import HotkeyPrefix, StringAlignment, StringTrimming
from .constants import StringFormatFlag as Flag
from .directions import MIRRORS, levels
from .east_asia import UPRIGHT
from .fallback import Fallback
from .glyphs import design_advance
from .line_breaking import Line, Paragraphs, Tabs
from .objects import StringFormat
from .scripts import CONTROL, HIDDEN, NUMBER, RIGHT_TO_LEFT, SPECIAL, runs
from .single import add, divide, f32, rounded, sub
from .sized_face import Glyphs, SizedFace, from_bases
from .string_layout import PLAIN, Layout, substitutes_digits
from .taken_glyphs import before_missing, lacks, taken

ENDLESS = 0x1000000  # The width of a line without a limit.
ELLIPSIS, DOTS = "\u2026", "..."
# The characters whose widths others have where Line Services places them by themselves.
PLAINER = {NO_BREAK_SPACE: " ", "\u2011": "-"}
EAST_ASIA = 0x1F << 17  # The code pages of a font that give characters other classes for line breaking.
RESHAPED_WORK = 500  # Of each character whenever it is shaped again, after what the font lacks.
KERNED_WORK = 300  # Of each glyph whenever the font positions it. A line can be measured many times over.
PIECE_WORK, LINE_WORK = 2000, 3000  # Of a piece of a run in one face, and of a line, however short they are.
ARABIC_DIGITS = frozenset((0x01, 0x20, 0x5F, 0x60, 0x63))


@dataclass(frozen=True)
class _Run:
    """Characters of one script and direction, or tabs and line ends."""

    start: int
    end: int
    script: int
    level: int
    # Whether the glyphs are not turned, in vertical text.
    upright: bool
    # The font, or the face that stands in for it where it lacks the characters.
    font: SizedFace


@dataclass
class Placed:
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
    # Glyphs that are not turned, in vertical text: those of a cluster by its last one.
    cells: dict[int, range]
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


class ShapedLines(Layout):
    """The characters of a block as glyphs, and the lines that these make, in units of 1/2048 em."""

    def __init__(self, *args, shaping: Shaping, stand_ins: Fallback):
        super().__init__(*args)
        # What chooses a face for characters that the font lacks.
        self.stand_ins = stand_ins
        flags, format = self.flags, self.format or PLAIN
        self.vertical = bool(flags & Flag.DIRECTION_VERTICAL)
        # In vertical text the flag tells only where the first line is.
        self.leftward = bool(flags & Flag.DIRECTION_RIGHT_TO_LEFT)
        self.backward = self.leftward and not self.vertical
        self.scale = self.font.scale
        _, _, width, height = self.rect
        self.across, self.down = (height, width) if self.vertical else (width, height)
        self.leading, self.trailing = (
            rounded(f32(self.font.em * margin)) for margin in (format.leading_margin, format.trailing_margin)
        )
        metrics = self.font.metrics
        self.ascent, self.descent, self.spacing = (
            rounded(f32(value * self.font.unit))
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
        self.shaping = shaping
        # What an ellipsis has taken the place of: where it begins and ends.
        self.hidden: dict[int, int] = {}
        self._analyse(text)

    def _analyse(self, text: str) -> None:
        self.characters = text
        found = levels(text, right_to_left=self.backward) if self.backward or RIGHT_TO_LEFT.search(text) else None
        shown = text
        if found and not self.font.face.symbol:
            shown = "".join(MIRRORS.get(c, c) if level & 1 else c for c, level in zip(text, found, strict=True))
        numbers = substitutes_digits(self.format, text)
        whole = [
            _Run(*run, found[run[0]] if found else 0, self.vertical and bool(UPRIGHT.match(text[run[0]])), self.font)
            for run in runs(text, found, numbers=numbers, vertical=self.vertical)
        ]
        # The faces that stand in for the font, by their identity.
        self.substitutes: dict[int, SizedFace] = {}
        self.shaped = shaped = self._shape(whole, shown)
        # Where text is shaped in parts, which the begins of lines add to, and the soft hyphens that end a line.
        self.parts, self.shown = list(shaped.edges), set()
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
            wide=bool(self.font.face.codepages & EAST_ASIA),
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
            for start, end, font, shaped in self._fallen_back(run, "".join(characters[at] for at in shown)):
                # Hidden ampersands belong to the next character.
                first = shown[start] if start else run.start
                last = shown[end] if end < len(shown) else run.end
                pieces.append((replace(run, start=first, end=last, font=font), shaped))
        glyphs: list[int] = []
        clusters: list[int] = []
        joined, empty, marks = set(), set(), set()
        cells, kerned, soft = {}, {}, {}
        for run, shaped in pieces:
            base, places = len(glyphs), range(run.start, run.end)
            if shaped is None:
                clusters += range(base, base + len(places))
                for at, glyph in zip(places, self.font.cmap(text[run.start : run.end]), strict=True):
                    # Other formatting characters are drawn if the font has them.
                    if text[at] in "\t\n\r" + HIDDEN + self.invisible or not glyph:
                        empty.add(len(glyphs))
                        glyph = self.font.blank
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
                    glyphs.append(run.font.blank)
            if run.upright:
                # The glyphs of a cluster stand at its place, and only the last one advances, by the tallest cell of
                # them, marks too. Those that GPOS attaches keep their places from their bases.
                for begin, end in pairwise(sorted({*clusters[run.start :], len(glyphs)})):
                    cells[end - 1] = range(begin, end)
                    if end - begin > 1:
                        empty.update(range(begin, end - 1))
                        empty.discard(end - 1)
            joined.update(at for at in places[1:] if clusters[at] == clusters[at - 1])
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
                glyphs[index] = self.font.blank
                empty.add(index)
        edges.update(*self.hidden.items())
        result = _Shaped(
            runs=[run for run, _ in pieces],
            glyphs=glyphs,
            clusters=clusters,
            joined=joined,
            empty=empty,
            marks=marks,
            cells=cells,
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

    def _fallen_back(self, run: _Run, visible: str) -> Iterator[tuple[int, int, SizedFace, ShapedRun]]:
        """The pieces of a run that one face draws: where they begin and end, their face, and glyphs.

        GDI+ shapes what is left of the run with the font. The characters before the first glyph that it lacks keep
        their glyphs. Those that it lacks from there on go to one face of the fallback, as far as it stays the same.
        """
        script = run.script
        if script == NUMBER and self.format.digit_language & 0x3FF in ARABIC_DIGITS:
            script = ARABIC
        shape = lambda font, text: taken(  # noqa: E731
            self.shaping.shape(font.face, text, script, font.cmap, backward=bool(run.level & 1), upright=run.upright)
        )
        if not visible:
            # Hidden ampersands alone.
            yield 0, 0, self.font, shape(self.font, visible)
        if script == HEBREW and NO_BREAK_SPACE in visible and not self.font.cmap(NO_BREAK_SPACE)[0]:
            # In Hebrew no other font is asked for it.
            visible = visible.replace(NO_BREAK_SPACE, " ")
        whole, begin, at = None, 0, 0
        while at < len(visible):
            if whole is None or at - begin not in whole.restarts:
                if at:
                    # The text has been charged for once, but not for shaping what is left of it again and again.
                    charge_bitmap_work(RESHAPED_WORK * (len(visible) - at))
                begin = at
                whole = shape(self.font, visible[at:])
            charge_bitmap_work(PIECE_WORK)
            start = at - begin
            kept = before_missing(whole, start) if self.fallback else None
            if kept is None:
                yield at, len(visible), self.font, whole.head(len(visible) - at, len(whole.glyphs), start)
                return
            if kept.clusters:
                yield at, at + len(kept.clusters), self.font, kept
                at += len(kept.clusters)
                continue
            face, end = self.stand_ins.face_for(ord(visible[at]), script), at + 1
            while (
                end < len(visible)
                and lacks(whole, end - begin, start)
                and self.stand_ins.face_for(ord(visible[end]), script) is face
            ):
                end += 1
            font, piece = self.font if face is None else self._substitute(face), visible[at:end]
            if face is None:
                # Windows always has a font with a no-break space. Without one the font's own space is nearest.
                piece = piece.replace(NO_BREAK_SPACE, " ")
            yield at, end, font, shape(font, piece)
            at = end

    def _substitute(self, face: FontFace) -> SizedFace:
        if id(face) not in self.substitutes:
            self.substitutes[id(face)] = self.font.substitute(face)
        return self.substitutes[id(face)]

    @cached_property
    def invisible(self) -> str:
        """Formatting characters that are not drawn even if the font has them, unless the format asks for this."""
        return "" if self.flags & Flag.DISPLAY_FORMAT_CONTROL else "\u200b\u200c\u200d\u200e\u200f\ufeff"

    def _character_widths(self) -> list[int]:
        """Without kerning. The last character of those that share a glyph has its width."""
        shaped, result = self.shaped, []
        clusters, glyphs, joined = shaped.clusters, shaped.glyphs, shaped.joined
        for run in shaped.runs:
            for at in range(run.start, run.end):
                first, end = clusters[at], clusters[at + 1] if at + 1 < len(clusters) else len(glyphs)
                if at + 1 in joined:
                    result.append(0)
                    continue
                # The glyphs of all that share the first one.
                shown = [index for index in range(first, end) if index not in shaped.empty]
                result.append(sum(self._advance(run.font, index) for index in shown))
            if run.script == CONTROL or run.upright:
                continue
            for found in SPECIAL.finditer(self.characters, run.start, run.end):
                if found.start() not in joined and self._by_itself(run, found[0]):
                    for at in range(*found.span()):
                        if result[at] or found[0][0] == NO_BREAK_SPACE:
                            result[at] = self._special_width(run, self.characters[at], glyphs[clusters[at]])
        for run in shaped.runs:
            if run.script == CONTROL:
                result[run.start : run.end] = self._control_widths(
                    range(clusters[run.start], clusters[run.end - 1] + 1)
                )
        return result

    def _advance(self, font: SizedFace, at: int) -> int:
        """The width of a glyph, or of the tallest in the upright cell that it ends."""
        glyphs, cell = self.shaped.glyphs, self.shaped.cells.get(at)
        if cell is None:
            return font.ideal_width(glyphs[at])
        return max(font.ideal_width(glyphs[member], upright=True) for member in cell)

    def _by_itself(self, run: _Run, special: str) -> bool:
        """Whether special characters have another width than their glyphs."""
        return run.script == ARABIC or self.vertical or special[0] in PLAINER

    def _special_width(self, run: _Run, character: str, glyph: int) -> int:
        """The width of a special character. Line Services places it by itself, with the width that GDI+ gives it as a
        character: in vertical text the height of an upright one, and for a no-break space, even one that the engine for
        Hebrew hides, or a no-break hyphen that of a space or a hyphen."""
        if character in PLAINER:
            glyph = run.font.cmap(PLAINER[character])[0]
        return run.font.nominal_width(glyph, run.script, upright=self.vertical)

    def _control_widths(self, places: range) -> list[int]:
        """Those of formatting characters. Simulated bold does not count."""
        unit = divide(self.font.em, float(self.font.units))
        width = lambda glyph: f32(f32(self.font.face.design_advances.get(glyph, 0) * unit) * self.font.tracking)  # noqa: E731
        return [0 if at in self.shaped.empty else rounded(width(self.shaped.glyphs[at])) for at in places]

    def _nominal_widths(self) -> list[int]:
        """The widths of characters by themselves."""
        result = []
        for run in self.shaped.runs:
            glyphs = run.font.cmap(self.characters[run.start : run.end])
            result += [run.font.nominal_width(glyph, run.script) for glyph in glyphs]
        return result

    def _pieces(self, start: int, end: int) -> Iterator[tuple[int, int]]:
        """What is shaped by itself of the characters between two places."""
        number = bisect_right(self.parts, start)
        while start < end:
            edge = min(self.parts[number], end)
            yield start, edge
            start, number = edge, number + 1

    def _ideal(self, start: int, end: int, stop: int | None = None) -> Glyphs:
        """The glyphs of characters that are shaped together, of which those up to ``stop`` are drawn."""
        result = self._shaped_ideal(start, end, stop)
        run = self.shaped.run_at(start)
        text = self.characters[start:end]
        special = SPECIAL.fullmatch(text) and start not in self.shaped.joined
        if special and not run.upright and run.script != CONTROL and self._by_itself(run, text):
            advances = [
                0 if at in result.empty and text[0] != NO_BREAK_SPACE else self._special_width(run, text[0], glyph)
                for at, glyph in enumerate(result.glyphs)
            ]
            result = replace(result, advances=advances)
        if "\0" in self.characters[start:end]:
            # Fitted to the grid, U+0000 has the advance of glyph 0, though its own glyph is drawn.
            first = self.shaped.clusters[start]
            nulls = {self.shaped.clusters[at] - first for at in range(start, end) if self.characters[at] == "\0"}
            result = replace(result, defaulted=frozenset(nulls))
        return result

    def _shaped_ideal(self, start: int, end: int, stop: int | None = None) -> Glyphs:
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
        font = run.font
        if run.script == CONTROL:
            return Glyphs(glyphs[:count], self._control_widths(range(first, first + count)), script=CONTROL)
        cells = []
        if run.upright:
            ends = (whole.cells.get(at) for at in range(first, first + count))
            cells = [range(cell.start - first, cell.stop - first) for cell in ends if cell]
        if run.start not in whole.kerned:
            advances = [0 if at in empty else self._advance(font, first + at) for at in range(count)]
            return Glyphs(glyphs[:count], advances, empty=empty, script=run.script, upright=run.upright, cells=cells)
        charge_bitmap_work(KERNED_WORK * (last - first))
        base, shaped = whole.kerned[run.start]
        first, last = first - base, min(last - base, len(shaped.glyphs))
        widths = [
            font.design_width(index, bold=font.thickened_design, upright=run.upright)
            for index in shaped.glyphs[first:last]
        ]
        found: dict = {}
        widths, offsets = shaped.positioned(first, last, widths, font.units, found)
        attached = {mark: at for mark, at in found.get("attached", {}).items() if mark < count and at < count}
        advances = [font.ideal_units(width, upright=run.upright) for width in widths] + [0] * (
            len(glyphs) - len(widths)
        )
        for at in hyphens:
            if at in empty:
                advances[at] = 0
        kept = list(advances)
        for cell in cells:
            if len(cell) > 1:
                *others, at = cell
                for other in others:
                    advances[other] = 0
                advances[at] = self._advance(font, base + first + at)
        unit = font.ideal_unit
        offsets = [tuple(rounded(float32(value * unit)) for value in offset) for offset in offsets]
        offsets += [(0, 0)] * (len(glyphs) - len(widths))
        offsets = from_bases(offsets, kept, attached, cells)
        last = min(last, first + count)
        place = lambda advances, size: shaped.positioned(first, last, advances[: last - first], size)  # noqa: E731
        cursive = {at: width for at, width in found.get("widths", {}).items() if at < count}
        return Glyphs(
            glyphs[:count],
            advances[:count],
            offsets[:count],
            place,
            empty,
            marks,
            run.script,
            run.upright,
            cells,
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
                if at + 1 < stop and at + 1 in shaped.joined:
                    result.append(0)
                    continue
                result.append(total[shaped.before(at + 1) - first] - total[shaped.clusters[at] - first])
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

    def _lines(self) -> tuple[list[Placed], int]:
        """The lines, and their height. The last one can end early if there is no room for more."""
        height, at, total = f32(self.scale * self.down), 0, 0
        wraps = not self.flags & Flag.NO_WRAP
        share = 0.0
        if height > 0:
            # How much of the last line has to fit.
            share = 1.0 if self.flags & Flag.LINE_LIMIT else 0.25 if self.trimming else 0.0
        text, lines = self.characters, []
        while at < len(text):
            charge_bitmap_work(LINE_WORK)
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

    def _line(self, start: int, trimming: int, *, last: bool = False) -> Placed:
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
                left = trunc_div(left, 2)
        pieces = list(self._pieces(line.start, line.measured))
        return Placed(line, left + self.leading, length, pieces, trimmed, ellipsis, guessed)

    def _broken(self, start: int, margin: int, *, anywhere: bool) -> tuple[Line, bool]:
        """A line, and whether ICU's dictionary has chosen where it ends, as it would end inside Thai or Lao words."""
        line = self.paragraphs.line(start, margin, anywhere=anywhere)
        guessed = not line.complete and self.paragraphs.by_dictionary(line.end)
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
        width = self.font.ideal_width(self.font.cmap("\x01")[0], upright=False)
        if line.length + width > margin:
            return line
        self.shown.add(at)
        # Line Services places the hyphen by itself.
        if self.parts[place := bisect_left(self.parts, at)] != at:
            self.parts.insert(place, at)
        positions = [*line.positions[:-1], line.positions[-1] + width]
        return replace(line, positions=positions, length=line.length + width, full=line.full + width)

    def _shorten(self, lines: list[Placed]) -> bool:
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
                size, limit = places[found], trunc_div(free, 2)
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
        """The next place on a line, from one on, that is not between characters of one glyph.

        The ends of the line are places too, also where the line was broken between such characters.
        """
        while 0 < at < line.end - line.start and line.start + at in self.shaped.joined:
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
        glyphs = self.font.cmap(ELLIPSIS)
        if not glyphs[0]:
            glyphs = self.font.cmap(DOTS)
        unit = divide(self.font.em, float(self.font.units))
        return glyphs, [
            rounded(f32(design_advance(self.font.face, index, embolden=self.font.text.wider) * unit))
            for index in glyphs
        ]
