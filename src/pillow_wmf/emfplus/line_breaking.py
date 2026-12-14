"""Where GDI+ breaks a paragraph that it lays out itself.

GDI+ gives each character one of 23 classes, and a table says whether a line can
end between two of them, with or without blanks in between. It fills a line up
to the first character that crosses the right margin and looks back from there.
Without a place to break, the line ends before that character.

A character is one UTF-16 code unit here. The classes are those for fonts
without a code page of East Asia. Only characters that GDI+ lays out one by one
are supported: no combining marks, and no scripts that need shaping. Dashes and
some spaces have rules of their own, as ``DASHES``, ``UNBROKEN`` and ``WIDE``
say. The widths are whole numbers in any unit. Where they depend on the
characters around, as with kerning, GDI+ measures a little more than what fits,
and what it measures is what counts.
"""

import re
from bisect import bisect_right
from collections.abc import Callable, Container, Iterator, Sequence
from dataclasses import dataclass
from functools import lru_cache
from itertools import accumulate

# In the tables regular expressions stand for sets of characters.
# Those that need no engine for their script, also on a single line.
SIMPLE = re.compile(
    "[\u000c\u0020-~\u00a0-\u00ac\u00ae-\u02e4\u02ea-\u02ff\u0363-\u0482\u048a-\u058f\u10a0-\u10ff\u1680-\u16ff"
    "\u1e00-\u200a\u2010-\u2028\u202f-\u2069\u2070-\u20a9\u20ab-\u20cf\u2100-\u24e9\u24eb-\u2aff\ufb00-\ufb1c"
    "\uff10-\uff19\ufff0-\ufff8\ufffc\ufffd]*"
)
# The same without form feeds and spaces for ideographs.
SUPPORTED = re.compile(
    "[\u0020-~\u00a0-\u00ac\u00ae-\u02e4\u02ea-\u02ff\u0363-\u0482\u048a-\u058f\u10a0-\u10ff\u1680-\u16ff"
    "\u1e00-\u200a\u2010-\u2027\u202f-\u2069\u2070-\u20a9\u20ab-\u20cf\u2100-\u24e9\u24eb-\u2aff\ufb00-\ufb1c"
    "\uff10-\uff19\ufff0-\ufff8\ufffc\ufffd]*"
)
# A line can always end after these, never beside those, and the last ones are blanks for the end of a line.
DASHES, UNBROKEN, WIDE = "\u2013\u2014", "\u00a0\u2011", "\u2002\u2003\u2009"
# Each of them, or several of the same, is shaped and placed by itself.
SPECIAL = re.compile("|".join(f"{character}+" for character in DASHES + UNBROKEN + WIDE))
BLANKS = " " + WIDE
LATIN, CONTROL = 1, 44
SCRIPTS = {
    script: re.compile(f"[{characters}]")
    for script, characters in {
        3: "\u0370-\u0390\u03a2\u03aa-\u03b0\u03c2\u03ca-\u03ff\u1f00-\u1fff",
        4: "\u0400\u0402-\u040f\u0450\u0452-\u0482\u048a-\u052f",
        5: "\u0530-\u0588\u058a-\u058f\ufb13-\ufb1c",
        24: "\u10a0-\u10ff",
        28: "\u1681-\u169f",
        29: "\u16a0-\u16ff",
        32: "\u2800-\u28ff",
        CONTROL: "\t\r\n",
    }.items()
}
# Characters that stay in the run of any script.
NEUTRAL = re.compile(
    "[\u0020-@\\[-`{-~\u00a0-\u00a5\u00a7\u00a8\u00ab\u00af-\u00b1\u00b4\u00b6-\u00b8\u00bb-\u00bf\u00d7\u00f7\u02b9\u02ba"
    "\u02c2-\u02cf\u02d2-\u02df\u02ea-\u02ed\u1680\u169b\u169c\u1fbd\u1fbf-\u1fc1\u1fcd-\u1fcf\u1fdd-\u1fdf\u1fed-\u1ff1"
    "\u1ffd-\u2006\u2008-\u200a\u2010-\u2016\u2018-\u2022\u2024-\u2028\u202f-\u2037\u2039-\u203c\u2044-\u2046"
    "\u207a-\u207e\u208a-\u20a9\u20ac-\u20cf\u2103\u2105\u2109\u2116\u2121\u2122\u212e\u2153\u2154\u215b-\u215e"
    "\u2190-\u2199\u21b8\u21b9\u21d2\u21d4\u21e7\u2200\u2202\u2203\u2207\u2208\u220b\u220f\u2211-\u2213\u2215\u221a"
    "\u221d-\u2220\u2223\u2225\u2227-\u222c\u222e\u2234-\u2237\u223c\u223d\u2248\u224c\u2252\u2260\u2261\u2264-\u2267"
    "\u226a\u226b\u226e\u226f\u2282\u2283\u2286\u2287\u2295\u2299\u22a5\u22bf\u2312\u2500-\u254b\u2550-\u2574"
    "\u2581-\u258f\u2592-\u2595\u25a0\u25a1\u25a3-\u25a9\u25b2\u25b3\u25b6\u25b7\u25bc\u25bd\u25c0\u25c1\u25c6-\u25c8"
    "\u25cb\u25ce-\u25d1\u25e2-\u25e5\u25ef\u2605\u2606\u2609\u260e\u260f\u261c\u261e\u2640\u2642\u2660\u2661"
    "\u2663-\u2665\u2667-\u266a\u266c\u266d\u266f\u273d\u2800-\u28ff]"
)
ANY, OPENING, ORDINARY, BLANK = 0, 1, 11, 21  # ``ANY`` is the class of everything where lines can end at any character.
CLASSES = {
    number: re.compile(f"[{characters}]")
    for number, characters in {
        1: "(\\[{\u2045",
        2: ")\\]}\u2046",
        3: "\u2027\u203c\u2044",
        4: "!?",
        5: "\u2014\u2024-\u2026",
        6: "$\\\\\u00a3\u00a5\u20a1\u20a2\u20a4\u20a9\u20ab\u2116",
        7: "%\u00a2\u00b0\u2030-\u2037\u20a7\u2103\u2109\u2126",
        8: "\uff10-\uff19",
        9: "0-9",
        10: "\\-\u2000-\u2006\u2008-\u200a\u2010\u2012\u2013",
        12: "\u00a0\u2007\u202f",
        13: "/",
        14: "\"'\u00ab\u00bb\u2018-\u201f\u2039\u203a",
        15: ",.:;\u0589\u2022",
        20: "\u0363-\u036f",
        BLANK: " ",
    }.items()
}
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
HIDDEN = "\uffff"  # What GDI+ puts in the place of a hotkey's ampersand. It has no width.


def directly(before: int, after: int) -> bool:
    """Whether a line can end between two classes that follow each other."""
    return PAIRS[before][after] in "04"


def across(before: int, after: int) -> bool:
    """Whether a line can end between two classes with blanks between them."""
    return PAIRS[before][after] != "1"


@lru_cache(4096)
def script(character: str) -> tuple[int, bool]:
    """The number GDI+ has for a character's script, and whether the character stays in runs of other scripts."""
    number = next((number for number, characters in SCRIPTS.items() if characters.match(character)), LATIN)
    return number, bool(NEUTRAL.match(character)) or character == HIDDEN


@lru_cache(4096)
def line_class(character: str) -> int:
    return next((number for number, characters in CLASSES.items() if characters.match(character)), ORDINARY)


def runs(text: str) -> Iterator[tuple[int, int, int]]:
    """The runs of one script: start, end and script. Tabs and line ends are runs of their own."""
    start, current = 0, LATIN
    for at, character in enumerate(text):
        number, stays = script(character)
        if number == current or (stays and current != CONTROL) or character == HIDDEN:
            continue
        if at > start:
            yield start, at, current
        start, current = at, number
    if start < len(text):
        yield start, len(text), current


@dataclass(frozen=True)
class Tabs:
    """Tab stops as distances from the begin of a line, and what repeats after the last one."""

    stops: tuple[int, ...] = ()
    distance: int = 0

    def after(self, position: int) -> tuple[int, bool]:
        """The next stop, and whether it is one of ``stops``."""
        stop = next((stop for stop in self.stops if position < stop), None)
        if stop is not None:
            return stop, True
        distance = self.distance or 1
        position += distance
        return position - position % distance, False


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


class Paragraphs:
    """A text with the width of each character but its tabs, whose lines can be asked for one after the other.

    ``measure`` gives the widths of the characters between two places where
    they are not just ``widths``. A character in ``joined`` shares a glyph with
    the one before it, and the last one of them has the width.
    """

    def __init__(
        self,
        text: str,
        widths: Sequence[int],
        tabs: Tabs = Tabs(),  # noqa: B008 - it cannot change
        measure: Callable[[int, int], Sequence[int]] | None = None,
        joined: Container[int] = (),
    ):
        self.text, self.widths, self.tabs, self.measure, self.joined = text, widths, tabs, measure, joined
        self.blanks = [blank for blank in BLANKS if blank in text]
        self._found: dict[str, tuple[int, int]] = {}

    def _class(self, at: int, *, anywhere: bool) -> int:
        """The class of a character, or that of the next one for a hidden one."""
        text = self.text
        if anywhere:
            return BLANK if text[at] == " " else ANY
        while text[at] == HIDDEN and at + 1 < len(text):
            at += 1
        return line_class(text[at])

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
            position += self.widths[place]
            if position > limit and self.text[place] not in BLANKS:
                return place + 1
        return end

    def line(self, start: int, margin: int, *, anywhere: bool = False) -> Line:
        """The line that begins at a character. With ``anywhere`` it can end at any other."""
        text = self.text
        last = self._next("\n", start)
        positions = [0]
        at, through, more, measured = start, False, 1, start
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
            else:
                begin, origin = at, positions[-1]
                while at < end and positions[-1] <= margin:
                    # First a thirty-second more than the margin, and then twice as much each time.
                    beyond = margin + max(margin >> 5, 1) * more if margin > 0 else INCH * (7 * more - 6)
                    at = self._reach(begin, end, beyond - origin)
                    del positions[begin - start + 1 :]
                    positions += list(accumulate(self.measure(begin, at), initial=positions.pop()))
                    more *= 2 if at < end and positions[-1] <= margin else 1
            measured = at
            if at == end < last and positions[-1] <= margin:
                position, user = self.tabs.after(positions[-1])
                if user and positions[-1] < margin <= position:
                    margin, through = position, True  # A stop at or beyond the margin moves it for this line.
                positions.append(position)
                at += 1
        if positions[-1] > margin:
            crossing = start + bisect_right(positions, margin) - 1
            while crossing > start and crossing in self.joined:
                crossing -= 1
            end = self._break(start, crossing, last, anywhere=anywhere, through=through)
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
        length = positions[len(text[start:visible].rstrip(BLANKS))]
        # A line end is one unit wide.
        return Line(start, end, positions, length, positions[-1] + complete, complete, max(measured, visible))

    def _break(self, start: int, crossing: int, last: int, *, anywhere: bool, through: bool) -> int | None:
        """The end of a line whose margin runs through a character, or None if only blanks follow it.

        ``through`` tells that a tab stop has moved the margin. Such a tab stays with the text before it.
        """
        text = self.text
        classified = lambda at: self._class(at, anywhere=anywhere)  # noqa: E731
        forced = max(crossing, start + 1)
        while forced in self.joined:
            forced += 1

        def allowed(before: int) -> bool:
            """Whether a line can end right after a character."""
            if text[before] in DASHES:
                return True
            if before + 1 in self.joined or text[before] in UNBROKEN or text[before + 1] in UNBROKEN:
                return False
            return directly(classified(before), classified(before + 1))

        at, end = crossing, last
        if text[at] in DASHES + UNBROKEN:
            at -= 1  # GDI+ does not look at what is right before one of them.
            if at < start or text[at] == "\t":
                return forced
        while text[at] != "\t":
            first = text.rfind("\t", start, at) + 1 or start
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
                if after == last:
                    return None
                # What is before the blanks counts only if it has no say of its own.
                kind = None if at < first or text[at] in DASHES else classified(at)
                if (at >= first and text[at] in UNBROKEN) or text[after] in UNBROKEN:
                    fits = False
                elif text[after] == "\t":
                    fits = kind != OPENING
                elif kind is None:
                    fits = classified(after) not in NEVER_FIRST
                else:
                    fits = across(kind, classified(after))
                if fits:
                    return after
            at = first - 1
            if at < start:
                return forced
            if not through:
                break
            # On to the text before the tab, if there is any.
            while at > start and text[at] == "\t":
                at -= 1
            if text[at] == "\t":
                return forced
            end = at + 1
            at, _ = self._around(end, text.rfind("\t", start, end) + 1 or start, end)
            if at < start or text[at] == "\t" or text[at] in DASHES:
                return end
            kind = classified(at)
            if text[at] not in UNBROKEN and (kind in ALWAYS_LAST or kind != OPENING and at < end - 1):
                return end
        # A line can end before a tab that does not begin it.
        return at if at > start else forced

    def _around(self, blank: int, first: int, end: int) -> tuple[int, int]:
        """The characters before and after some blanks, or just beyond the limits without any."""
        text = self.text
        before, after = blank, blank
        while before >= first and (before == end or text[before] in BLANKS):
            before -= 1
        while after < end and text[after] in BLANKS:
            after += 1
        return before, after
