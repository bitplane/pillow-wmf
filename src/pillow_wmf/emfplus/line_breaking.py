"""Where GDI+ breaks a paragraph that it lays out itself.

GDI+ gives each character one of 23 classes, and a table says whether a line can
end between two of them, with or without blanks in between. It fills a line up
to the first character that crosses the right margin and looks back from there.
Without a place to break, the line ends before that character.

A character is one UTF-16 code unit here. Some have another class in fonts with
a code page of East Asia. Dashes and some spaces have rules of their own, as
``DASHES``, ``UNBROKEN`` and ``WIDE`` say. Where a line would end inside a word
of Thai or Lao, it can end after any word that ICU's dictionaries find, though
Uniscribe's may find others. The widths are whole numbers in any unit. Where they depend on
the characters around, as with kerning, GDI+ measures a little more than what
fits, and what it measures is what counts.
"""

import re
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Container, Iterable, Sequence
from dataclasses import dataclass
from functools import cached_property, lru_cache
from itertools import accumulate

from . import east_asia
from .dictionary_breaks import word_breaks
from .scripts import BLANKS, DASHES, HIDDEN, LOW_SURROGATES, OWN_MARKS, UNBROKEN

ANY, OPENING, ORDINARY, BLANK = 0, 1, 11, 21  # ``ANY`` is the class of everything where lines can end at any character.
# The marks and signs of Sinhala, Tibetan, Mongolian, Khmer and Myanmar, whose engines shape clusters.
_UNIVERSAL_MARKS = "\u102c-\u103f\u1056-\u1059\u17b4-\u17d3\u0dca\u0dcf-\u0ddf\u0df2\u0df3\u0f0c\u0f18\u0f19\u0f35\u0f37\u0f39\u0f3e\u0f3f\u0f71-\u0fbd\u0fc0-\u0fc3\u0fc6\u18a9"
CLASSES = {
    number: re.compile(f"[{characters}{east_asia.CLASSES.get(number, '')}]")
    for number, characters in {
        1: "(\\[{\u2045",
        2: ")\\]}\u2046",
        3: "\u2027\u203c\u2044",
        4: "!?",
        5: "\u2014\u2024-\u2026",
        6: "$\\\\\u09f2\u09f3\u17db\u00a3\u00a5\u20a1\u20a2\u20a4\u20a9-\u20ab\u2116",
        7: "%\u00a2\u00b0\u2030-\u2037\u20a7\u2103\u2109\u2126",
        8: "\uff10-\uff19\ue000-\uf8ff",
        9: "0-9\u09e6-\u09ef\u0a66-\u0a6f\u0ae6-\u0aef\u0b66-\u0b6f\u0c66-\u0c6f\u0ce6-\u0cef\u0be6-\u0bef\u0d66-\u0d6f\u0f20-\u0f33\u1040-\u1049\u17e0-\u17e9\u1810-\u1819\u0660-\u0669\u066b\u066c\u06f0-\u06f9",
        10: "\u000c\u00ad\u2028\u2029\\-\u2000-\u2006\u2008-\u200b\u2010\u2012\u2013",
        12: "\u00a0\u0360-\u0362\u2007\u202f\ufeff",
        13: "/",
        14: "\"'\u00ab\u00bb\u2018-\u201f\u2039\u203a",
        15: ",.:;\u0589\u2022",
        20: LOW_SURROGATES + "\u0300-\u035f\u0363-\u036f\u20d0-\u20ff\ufe20-\ufe2f" + OWN_MARKS + _UNIVERSAL_MARKS,
        11: "",
        16: "",
        BLANK: " ",
        22: "\u1361-\u1368",
    }.items()
    if characters or number in east_asia.CLASSES
}
_WIDE_CLASSES = {number: re.compile(f"[{characters}]") for number, characters in east_asia.WIDE.items()}
# For a class and, as the index, the one after it: 0 or 4 allows a break, 2 and 3 only at blanks, and 1 none at all.
PAIRS = (
    "00000000000000000000010",
    "01111111111111111111211",
    "00111002000021210000211",
    "00121202400421214000211",
    "00121000000021210000211",
    "00121200000021210000211",
    "02121020220321212200211",
    "00121000000021210000211",
    "00121202400421214000211",
    "00121202030321210000211",
    "00121000000021210000211",
    "00121222430321214000211",
    "02121222222221212222211",
    "00121202020321210000211",
    "01121223222221212222211",
    "00121022020321220000211",
    "00121202400421214000211",
    "00121202000021214222211",
    "00121202000021210022211",
    "00121200000022210222211",
    "00121222430321214000111",
    "00121000000021210000211",
    "00121022020021220000212",
)
# For blanks at the begin of a line, and for text before a tab.
NEVER_FIRST, ALWAYS_LAST = (2, 3, 4), (8, 13)
INCH = 1440  # The resolution that GDI+ gives to Line Services, in units of its own.


def directly(before: int, after: int) -> bool:
    """Whether a line can end between two classes that follow each other."""
    return PAIRS[before][after] in "04"


def across(before: int, after: int) -> bool:
    """Whether a line can end between two classes with blanks between them."""
    return PAIRS[before][after] != "1"


@lru_cache(4096)
def line_class(character: str, wide: bool = False) -> int:
    """The class of a character, which is another one for some with ``wide``, in fonts of East Asia."""
    if wide:
        for number, characters in _WIDE_CLASSES.items():
            if characters.match(character):
                return number
    return next((number for number, characters in CLASSES.items() if characters.match(character)), ORDINARY)


# Consonants of Thai and Lao. GDI+ breaks words of them with Uniscribe's dictionary, and ``Paragraphs`` with ICU's.
_SYLLABLES = re.compile("[\u0e01-\u0e2e\u0e81-\u0eae\u0edc-\u0edf]")


@dataclass(frozen=True)
class Tabs:
    """Tab stops as distances from the begin of a line, and what repeats after the last one."""

    stops: tuple[int, ...] = ()
    distance: int = 0

    def after(self, position: int) -> tuple[int, bool]:
        """The next stop, and whether it is one of ``stops``."""
        found = bisect_right(self._furthest, position)
        if found < len(self.stops):
            return self.stops[found], True
        distance = self.distance or 1
        position += distance
        return position - position % distance, False

    @cached_property
    def _furthest(self) -> list[int]:
        """The furthest of the stops up to each. One that is further than those before it is itself the furthest."""
        return list(accumulate(self.stops, max))


@dataclass(frozen=True)
class Line:
    """Characters ``start`` to ``end``, with a line end as the last one if there is any."""

    start: int
    end: int
    # Where each character begins, and where the last one ends. Those of one glyph begin with the first one.
    positions: Sequence[int]
    # Without and with the blanks at its end.
    length: int
    full: int
    # Whether it ends where the paragraph does, and not at a break.
    complete: bool
    # How far the characters have been measured.
    measured: int
    # Where those begin that have lost their width.
    narrowed: int


class _Levels:
    """The directions of a text as parts in parts.

    The characters of each higher level are an object in the text around them,
    with a line of its own that runs the other way. Such an object lies inside
    as many others as its level is above that of the text around it.
    """

    def __init__(self, text: str, levels: Sequence[int] | None, base: int):
        self.base = base
        if levels is None:
            levels = [base]
        self.starts = [at for at in range(len(levels)) if not at or levels[at] != levels[at - 1]]
        self.heights = [levels[at] for at in self.starts]
        self.starts.append(len(text))
        # For each run of one level the next one before and after it that is lower.
        self._before = self._lower(range(len(self.heights)), -1)
        self._after = self._lower(reversed(range(len(self.heights))), len(self.heights))

    def _lower(self, order: Iterable[int], none: int) -> list[int]:
        result, open_ = [none] * len(self.heights), []
        for number in order:
            while open_ and self.heights[open_[-1]] >= self.heights[number]:
                open_.pop()
            result[number] = open_[-1] if open_ else none
            open_.append(number)
        return result

    def run(self, at: int) -> int:
        """The number of the run that a character is in."""
        return bisect_right(self.starts, at, 0, len(self.heights)) - 1

    def part(self, at: int, level: int) -> tuple[int, int, bool]:
        """What a character is in seen from a level: an object, or the text around objects."""
        before = after = self.run(at)
        if self.heights[before] <= level:
            return self.starts[before], self.starts[before + 1], False
        while before >= 0 and self.heights[before] > level:
            before = self._before[before]
        while after < len(self.heights) and self.heights[after] > level:
            after = self._after[after]
        return self.starts[before + 1], self.starts[after], True


@dataclass(frozen=True)
class _Search:
    """A look for the end of a line."""

    start: int
    last: int
    # The class of a character.
    classified: Callable[[int], int]
    # Whether a tab stop has moved the margin. Such a tab stays with the text before it.
    through: bool
    # Where a dictionary ends words of Thai and Lao. A line can end there as well.
    words: Container[int] = frozenset()


class Paragraphs:
    """A text with the width of each character but its tabs, whose lines can be asked for one after the other.

    ``measure`` gives the widths of the characters between two places where
    they are not just ``widths``. A character in ``joined`` shares a glyph with
    the one before it, and the last one of them has the width. ``levels`` are
    those of the bidirectional analysis if there was one, and ``base`` is that
    of the paragraphs. Positions are distances in the order of the text,
    whatever its direction. ``nominal`` are the widths by which GDI+ chooses how
    many characters it has measured at once, if they are others. ``wide`` is for
    fonts with a code page of East Asia.
    """

    def __init__(
        self,
        text: str,
        widths: Sequence[int],
        tabs: Tabs = Tabs(),  # noqa: B008 - it cannot change
        measure: Callable[[int, int], Sequence[int]] | None = None,
        joined: Container[int] = (),
        levels: Sequence[int] | None = None,
        base: int = 0,
        nominal: Sequence[int] | None = None,
        *,
        wide: bool = False,
    ):
        self.text, self.widths, self.tabs, self.measure, self.joined = text, widths, tabs, measure, joined
        self.levels = _Levels(text, levels, base)
        self.nominal, self.wide = nominal or widths, wide
        self.blanks = [blank for blank in BLANKS if blank in text]
        self._found: dict[str, tuple[int, int]] = {}

    def _class(self, at: int, *, anywhere: bool) -> int:
        """The class of a character, or that of the next one for a hidden one."""
        text = self.text
        if anywhere:
            return BLANK if text[at] == " " else ANY
        while text[at] == HIDDEN and at + 1 < len(text):
            at += 1
        return line_class(text[at], self.wide)

    def _next(self, character: str, start: int) -> int:
        """The next place of a character that lines are cut at, or the end of the text."""
        since, at = self._found.get(character, (0, -1))
        if not since <= start <= at:
            at = self.text.find(character, start)
            at = len(self.text) if at < 0 else at
            self._found[character] = start, at
        return at

    def _last_blank(self, first: int, end: int) -> int:
        return max((self.text.rfind(blank, first, end) for blank in self.blanks), default=-1)

    def _reach(self, at: int, end: int, limit: int) -> int:
        """How far GDI+ measures: to the first character beyond a limit, though not to a blank."""
        position = 0
        for place in range(at, end):
            position += self.nominal[place]
            if position > limit and self.text[place] not in BLANKS:
                return place + 1
        return end

    @cached_property
    def words(self) -> frozenset[int]:
        """Where ICU's dictionaries end words of Thai and Lao, which is not always where Uniscribe's do."""
        return frozenset(word_breaks(self.text))

    @cached_property
    def _syllables(self) -> list[int]:
        """The places of the consonants of Thai and Lao."""
        return [found.start() for found in _SYLLABLES.finditer(self.text)]

    def by_dictionary(self, end: int) -> bool:
        """Whether a dictionary could have broken a line that ends at ``end`` in another place.

        That is so inside a word of Thai or Lao, and before one of more than one
        consonant, which it could have split to fill the line.
        """
        text, syllables = self.text, self._syllables
        if not syllables:
            return False
        after = end
        while after < len(text) and text[after] == " ":
            after += 1
        word_end = text.find(" ", after)
        before_end = bisect_left(syllables, len(text) if word_end < 0 else word_end)
        if end and text[end - 1] != " " and end < len(text) and text[end] != " ":
            return before_end > bisect_left(syllables, text.rfind(" ", 0, end) + 1)
        return before_end - bisect_left(syllables, after) > 1

    def line(self, start: int, margin: int, *, anywhere: bool = False, dictionary: bool = False) -> Line:
        """The line that begins at a character. With ``anywhere`` it can end at any other.

        With ``dictionary`` it can also end after a word of Thai or Lao, as ``words`` has them.
        """
        text = self.text
        last = self._next("\n", start)
        positions = [0]
        at, through, more, measured = start, False, 1, start
        # Where the objects around a character begin.
        origins = [0]
        while at < last and positions[-1] <= margin:
            end = min(self._next("\t", at), last)
            if self.measure is None:
                # In pieces, as a line may be short and the text long.
                piece = at
                while piece < end and positions[-1] <= margin:
                    step = min(piece + 256, end)
                    positions += list(accumulate(self.widths[piece:step], initial=positions.pop()))
                    piece = step
                at = piece
            elif at < end:
                run = self.levels.run(at)
                end = min(end, self.levels.starts[run + 1])
                depth = max(self.levels.heights[run] - self.levels.base, 0)
                del origins[depth + 1 :]
                origins += [positions[-1]] * (depth + 1 - len(origins))
                room = margin - origins[-1]
                begin, origin = at, positions[-1]
                while at < end and positions[-1] <= margin:
                    # First a thirty-second more than the margin, and then twice as much each time.
                    beyond = origins[-1] + (room + max(room >> 5, 1) * more if room > 0 else INCH * (7 * more - 6))
                    at = self._reach(begin, end, beyond - origin)
                    del positions[begin - start + 1 :]
                    positions += list(accumulate(self.measure(begin, at), initial=positions.pop()))
                    more *= 2 if at < end and positions[-1] <= margin else 1
            measured = at
            if at == end < last and text[at] == "\t" and positions[-1] <= margin:
                position, user = self.tabs.after(positions[-1])
                if user and positions[-1] < margin <= position:
                    margin, through = position, True  # A stop at or beyond the margin moves it for this line.
                positions.append(position)
                at += 1
        if positions[-1] > margin:
            crossing = start + bisect_right(positions, margin) - 1
            while crossing > start and crossing in self.joined:
                crossing -= 1
            classified = lambda at: self._class(at, anywhere=anywhere)  # noqa: E731
            words = self.words if dictionary else frozenset()
            end = self._break(_Search(start, last, classified, through, words), crossing)
        else:
            end = None
        complete = end is None
        if complete:
            end = min(last + 1, len(text))
        visible = last if complete else end
        positions = positions[: visible - start + 1]
        while len(positions) <= visible - start:
            # Blanks beyond the margin that end a paragraph.
            positions.append(positions[-1] + self.widths[start + len(positions) - 1])
        shown, inside = self._without_blanks(start, visible)
        length = positions[shown - start]
        if inside:
            # They would be at the begin of the line, and have no width.
            positions[shown - start :] = [length] * (visible - shown + 1)
        # A line end is one unit wide.
        full = positions[-1] + complete
        return Line(start, end, positions, length, full, complete, max(measured, visible), shown if inside else visible)

    def _without_blanks(self, start: int, end: int) -> tuple[int, bool]:
        """Where the blanks at the end of a line begin, and whether they are in text of the other direction.

        Only blanks of the paragraph's own direction count, unless the whole
        line is a part of what has another one.
        """
        if end == start:
            return end, False
        level, inside = self.levels.base, False
        while True:
            first, after, nested = self.levels.part(end - 1, level)
            if not nested:
                first = max(first, start)
                return first + len(self.text[first:end].rstrip(BLANKS)), inside
            if first > start or after == end:
                return end, inside
            level, inside = level + 1, True

    def _break(self, search: _Search, crossing: int) -> int | None:
        """The end of a line whose margin runs through a character, or None if only blanks follow it."""
        base = self.levels.base
        found = self._back(search, search.start, search.last, crossing, base)
        if found is not None and found > search.start:
            return None if found == search.last else found
        # Without any place the line ends before the character, or before the object with it that does not begin the line.
        level = base
        while True:
            first, _, nested = self.levels.part(crossing, level)
            if not nested:
                break
            if first > search.start:
                return first
            level += 1
        forced = max(crossing, search.start + 1)
        while forced in self.joined:
            forced += 1
        return forced

    def _back(self, search: _Search, first: int, end: int, at: int, level: int) -> int | None:
        """The last place for the end of a line before a character, in the text of a level and objects in it."""
        text = self.text
        # How easily a line can end behind what is looked at: 0 unless that forbids it, 1 only if it wants that,
        # and 2 never. At first the place is inside.
        condition = None
        while True:
            begin, stop, nested = self.levels.part(at, level)
            if nested:
                begin, stop = max(begin, first), min(stop, end)
                if condition == 0:
                    return stop
                inner, must = at, condition == 2
                while inner >= begin:
                    found = self._back(search, begin, stop, inner, level + 1)
                    if found is None:
                        break
                    if found < stop or not must:
                        return found
                    inner, must = inner - 1, False
                condition = 1
            elif text[at] == "\t":
                if not search.through:
                    return at
                begin, condition = at, 1
            else:
                begin = max(begin, first, text.rfind("\t", max(begin, first), at) + 1)
                stop = min(stop, end, self._next("\t", at))
                found = self._in_text(search, begin, stop, at, condition)
                if found is not None:
                    return found
                condition = self._before(search, begin)
            if begin == first:
                return None
            at = begin - 1

    @staticmethod
    def _follows(kind: int) -> int:
        """The condition for the end of a line after a class."""
        return 2 if kind == OPENING else 0 if kind in ALWAYS_LAST else 1

    def _before(self, search: _Search, at: int) -> int:
        """The condition for the end of a line before the first character of a text."""
        if self.text[at] in BLANKS + UNBROKEN:
            return 2
        kind = search.classified(at)
        return 2 if kind in NEVER_FIRST else 0 if kind in ALWAYS_LAST else 1

    def _in_text(self, search: _Search, first: int, end: int, at: int, condition: int | None) -> int | None:
        """The last place for the end of a line before a character, or behind all the text under a condition."""
        text, classified = self.text, search.classified

        def allowed(before: int) -> bool:
            """Whether a line can end right after a character."""
            if text[before] in DASHES:
                return True
            if before + 1 in self.joined or text[before] in UNBROKEN or text[before + 1] in UNBROKEN:
                return False
            if before + 1 in search.words:
                return True
            return directly(classified(before), classified(before + 1))

        if condition is not None:
            if text[at] in DASHES:
                return end
            at, _ = self._around(end, first, end)
            if at < first or text[at] in DASHES:
                follows = 0
            else:
                follows = 2 if text[at] in UNBROKEN else self._follows(classified(at))
            if follows == 1 and at < end - 1:
                follows = 0
            if not follows and condition < 2 or follows == 1 and not condition:
                return end
        elif text[at] in DASHES + UNBROKEN:
            at -= 1  # GDI+ does not look at what is right before one of them.
        while at >= first:
            # Back to the last blank first, then before that.
            blank = self._last_blank(first, at + 1)
            behind = at if text[at] in DASHES + UNBROKEN else at - 1
            for before in range(behind, max(blank, first - 1), -1):
                if allowed(before):
                    return before + 1
            if blank < 0:
                break
            at, after = self._around(blank, first, end)
            if after == search.last:
                return after
            # What is before the blanks counts only if it has no say of its own.
            kind = None if at < first or text[at] in DASHES else classified(at)
            if (at >= first and text[at] in UNBROKEN) or (after < end and text[after] in UNBROKEN):
                fits = False
            elif after == end:
                fits = kind != OPENING
            elif kind is None:
                fits = classified(after) not in NEVER_FIRST
            else:
                fits = across(kind, classified(after))
            if fits:
                return after
        return None

    def _around(self, blank: int, first: int, end: int) -> tuple[int, int]:
        """The characters before and after some blanks, or just beyond the limits without any."""
        text = self.text
        before, after = blank, blank
        while before >= first and (before == end or text[before] in BLANKS):
            before -= 1
        while after < end and text[after] in BLANKS:
            after += 1
        return before, after
