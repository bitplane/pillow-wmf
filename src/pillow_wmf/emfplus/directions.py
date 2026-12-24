"""The direction of each character of EMF+ text, by GDI+'s own bidirectional analysis.

GDI+ goes through the text character by character, as the Unicode algorithm did
before version 6.3: with a stack for embeddings, and with a state machine that
resolves weak and neutral characters at once. This is not the analysis of GDI's
text in ``pillow_wmf.bidi``, which follows Uniscribe, and neither can stand in
for the other. Uniscribe works on tokens, and has other levels for

* brackets, which it pairs. Here they are neutral like other punctuation, so that
  in "a(b)" before Hebrew, read from right to left, the second one is Hebrew's;
* numbers before the first letter of text that is read from left to right. They
  are left to right letters here, and numbers among right to left ones there;
* a combining mark after a blank, and zero-width spaces and other formatting
  characters, which take their level from what is beside them here;
* characters that begin and end embeddings.

``KINDS`` are GDI+'s own classes. They are older than those of current
versions of Unicode: there are no isolates, many characters that had none yet
count as left to right, and U+00A0 is a separator of numbers.
"""

import re
from bisect import bisect_right
from enum import IntEnum

from ..bidi_mirrors import MIRRORS as _MIRRORS
from . import east_asia
from .scripts import (
    ARABIC_DIGITS,
    ARABIC_LETTERS,
    DIGITS,
    HEBREW_LETTERS,
    HIDDEN,
    JOINERS,
    MARKS,
    PLUS_MINUS,
    SCRIPT_MARKS,
    SEPARATORS,
    TERMINATORS,
    UNIVERSAL_MARKS,
)

# The pairs of characters whose glyphs change places in text from right to left. Those of Uniscribe
# are exact mirror images; DirectWrite, which shapes for GDI+, also takes what Unicode calls the best fit.
_BEST_FIT = """221F-2BFE 2220-29A3 2221-299B 2222-29A0 2224-2AEE 2245-224C 22B8-27DC 27CB-27CD 29A4-29A5 29A8-29A9
29AA-29AB 29AC-29AD 29AE-29AF 29E8-29E9 2A7B-2A7C 2A85-2A86 2A87-2A88 2A89-2A8A 2A8D-2A8E 2A8F-2A90 2A9D-2A9E
2A9F-2AA0 2AB1-2AB2 2AB5-2AB6 2AB7-2AB8 2AB9-2ABA 2AC7-2AC8 2AC9-2ACA 2ACB-2ACC 2E55-2E56 2E57-2E58 2E59-2E5A
2E5B-2E5C"""
MIRRORS = dict(_MIRRORS)
for _pair in _BEST_FIT.split():
    _low, _high = (chr(int(code, 16)) for code in _pair.split("-"))
    MIRRORS[_low], MIRRORS[_high] = _high, _low


class Kind(IntEnum):
    """What the analysis knows of a character."""

    LEFT = 0
    RIGHT = 1
    ARABIC_DIGIT = 2
    DIGIT = 3
    ARABIC = 4
    SIGN = 5
    SEPARATOR = 6
    TERMINATOR = 7
    MARK = 8
    INVISIBLE = 9
    NEUTRAL = 10  # What becomes of all that have no say.
    PARAGRAPH = 11
    EMBED_LEFT = 12
    OVERRIDE_LEFT = 13
    EMBED_RIGHT = 14
    OVERRIDE_RIGHT = 15
    POP = 16
    TAB = 17
    SPACE = 18
    OTHER = 19


# The characters of each kind, as sets in regular expressions. All others are ``LEFT``.
KINDS = {
    Kind.RIGHT: HEBREW_LETTERS + "\u200f",
    Kind.ARABIC_DIGIT: ARABIC_DIGITS,
    Kind.DIGIT: DIGITS + "\u2071-\u2073",
    # With the Arabic Supplement and Thaana, which do not make GDI+ look for directions.
    Kind.ARABIC: ARABIC_LETTERS + "\u0750-\u07a5\u07b1-\u07bf",
    Kind.SIGN: PLUS_MINUS + "\uff0f",
    Kind.SEPARATOR: SEPARATORS + "/",
    Kind.TERMINATOR: TERMINATORS + "\u09f2\u09f3\u0e3f\u17db\u20b2-\u20cf",
    Kind.MARK: MARKS + "\u0363-\u036f" + SCRIPT_MARKS + UNIVERSAL_MARKS + east_asia.MARKS,
    Kind.INVISIBLE: JOINERS
    + "\u0000-\u0008\u000e-\u001b\u007f-\u0084\u0086-\u009f\u070f\u180b-\u180f\u206a-\u206f\ufdd0-\ufdef\ufff9-\ufffb\ufffe-\uffff",
    Kind.PARAGRAPH: "\u000a\u000d\u001c-\u001e\u0085\u2029",
    Kind.EMBED_LEFT: "\u202a",
    Kind.OVERRIDE_LEFT: "\u202d",
    Kind.EMBED_RIGHT: "\u202b",
    Kind.OVERRIDE_RIGHT: "\u202e",
    Kind.POP: "\u202c",
    Kind.TAB: "\u0009\u000b\u001f",
    Kind.SPACE: "\u000c\u0020\u1680\u2000-\u200a\u2028\u202f\u3000",
    Kind.OTHER: (
        "\u0021-\u0022\u0026-\u002a\u003b-\u0040\u005b-\u0060\u007b-\u007e\u00a1\u00a6-\u00a9\u00ab-\u00af\u00b4"
        "\u00b6-\u00b8\u00bb-\u00bf\u00d7\u00f7\u02b9-\u02ba\u02c2-\u02cf\u02d2-\u02df\u02e5-\u02ed\u0370-\u0379"
        "\u037b-\u0385\u0387\u058a\u060d\u06e9\u0f3a-\u0f3d\u169b-\u169c\u1800-\u180a\u1fbd\u1fbf-\u1fc1\u1fcd-\u1fcf"
        "\u1fdd-\u1fdf\u1fed-\u1ff1\u1ffd-\u1fff\u2010-\u2027\u2035-\u2069\u207c-\u207e\u208c-\u209f\u2100-\u2101"
        "\u2103-\u2106\u2108-\u2109\u2114\u2116-\u2118\u211e-\u2123\u2125\u2127\u2129\u2132\u213a\u2153-\u215f"
        "\u2190-\u2211\u2214-\u2335\u237b-\u2394\u2396-\u245f\u24eb-\u2aff\u2e80-\u2fff\u3001-\u3004\u3008-\u3020"
        "\u3030\u3036-\u3037\u303b-\u303f\u309b-\u309c\u30fb\ua490-\ua4ff\ufd3e-\ufd3f\ufe30-\ufe4f\ufe51"
        "\ufe53-\ufe54\ufe56-\ufe5e\ufe60-\ufe61\ufe64-\ufe68\ufe6b-\ufe6f\uff01-\uff02\uff06-\uff0a\uff1b-\uff20"
        "\uff3b-\uff40\uff5b-\uff5e\uff61-\uff65\uffe2-\uffe4\uffe8-\uffee\ufff0-\ufff8\ufffc-\ufffd"
    ),
}


def _edges():
    spans = sorted(
        (ord(first), ord(last or first) + 1, kind)
        for kind, characters in KINDS.items()
        for first, last in re.findall(r"\\?(.)(?:-(.))?", characters, re.DOTALL)
    )
    starts, kinds = [0], [Kind.LEFT]
    for start, end, kind in spans:
        if starts[-1] == start:
            kinds[-1] = kind
        else:
            starts.append(start)
            kinds.append(kind)
        starts.append(end)
        kinds.append(Kind.LEFT)
    return starts, kinds


_STARTS, _KINDS = _edges()


def kind_of(character: str) -> Kind:
    return _KINDS[bisect_right(_STARTS, ord(character)) - 1]


LEFT, RIGHT, ARABIC_DIGIT, DIGIT, ARABIC, SIGN, SEPARATOR = range(7)
INVISIBLE, NEUTRAL = Kind.INVISIBLE, Kind.NEUTRAL
DEEPEST = 61  # The levels that embeddings can reach.
BETWEEN = -1  # What ends a paragraph has the level of the text, whatever is around it.
# What the state machine does, and where it goes, by its state and the kind of the next character. The states are
# those after a left, Arabic or right letter, Arabic digit and digit, a terminator, a separator after each kind of
# digit, and any neutral.
ACTIONS = (
    (0, 0, 0, 16, 0, 4, 4, 5, 21, 20, 23),
    (0, 0, 0, 17, 0, 4, 4, 5, 21, 20, 23),
    (0, 0, 0, 0, 0, 4, 4, 5, 21, 20, 23),
    (0, 0, 0, 15, 0, 9, 5, 5, 21, 20, 23),
    (0, 0, 0, 15, 0, 5, 5, 12, 21, 20, 23),
    (1, 1, 1, 18, 1, 6, 6, 10, 22, 20, 24),
    (2, 2, 14, 2, 2, 7, 7, 11, 7, 20, 23),
    (2, 2, 2, 14, 2, 7, 7, 11, 7, 20, 23),
    (3, 3, 3, 19, 3, 8, 8, 13, 22, 20, 24),
)
STATES = (
    (0, 2, 3, 4, 1, 8, 8, 5, 0, 0, 8),
    (0, 2, 3, 3, 1, 8, 8, 5, 1, 1, 8),
    (0, 2, 3, 4, 1, 8, 8, 5, 2, 2, 8),
    (0, 2, 3, 4, 1, 8, 6, 5, 3, 3, 8),
    (0, 2, 3, 4, 1, 7, 7, 4, 4, 4, 8),
    (0, 2, 3, 4, 1, 8, 8, 5, 5, 5, 8),
    (0, 2, 3, 4, 1, 8, 8, 5, 8, 6, 8),
    (0, 2, 3, 4, 1, 8, 8, 5, 8, 7, 8),
    (0, 2, 3, 4, 1, 8, 8, 5, 8, 8, 8),
)
FIRST_STATE = {LEFT: 0, RIGHT: 2, ARABIC_DIGIT: 3, DIGIT: 4, ARABIC: 1}
# How far a left or right letter, an Arabic digit and a digit are above an even and an odd level.
RAISES = ((0, 1, 2, 2), (1, 0, 1, 1))


def levels(text: str, *, right_to_left: bool = False) -> list[int]:
    """The level of each character: odd ones run from right to left, and higher ones lie within lower ones."""
    base = int(right_to_left)
    if not text:
        return []
    original = [kind_of(character) for character in text]
    kinds, result, limits = _embedded(text, original, base)
    # Each stretch of one level is resolved by itself, between the directions beside it.
    begin, last = 0, len(text) - 1
    before = None
    for number, limit in enumerate([*limits, None]):
        end = last + 1 if limit is None else limit + (result[limit] != BETWEEN)
        level = result[begin] if begin <= last else base
        start = max(level, base if before is None else before) & 1
        if limit is None or result[limit] == BETWEEN:
            following, before = base, None
        else:
            # Past embeddings that begin or end right here.
            beyond = number + 1
            while (
                beyond < len(limits) and limits[beyond] - limits[beyond - 1] == 1 and kinds[limits[beyond]] == INVISIBLE
            ):
                beyond += 1
            following, before = result[min(limits[beyond - 1] + 1, last)], level
        if begin < end:
            stretch = kinds[begin:end]
            _resolve(stretch, start, max(level, following) & 1, level)
            _raise(stretch, original[begin:end], result, begin)
        begin = limit + 1 if limit is not None else end
    return [base if level == BETWEEN else level for level in result]


def _embedded(text: str, original: list[Kind], base: int) -> tuple[list[int], list[int], list[int]]:
    """Kinds without the characters for embeddings, the levels of these, and where they change."""
    kinds, result, limits = list(map(int, original)), [0] * len(text), []
    stack, overridden = [base], set()  # The levels around the current one, which is the last.
    direction, too_deep, controls, previous = None, 0, 0, base
    last = len(text) - 1

    def limit(at: int) -> None:
        if at != last:
            limits.append(at)

    for at, kind in enumerate(original):
        if text[at] == HIDDEN and at:
            kinds[at], result[at] = kinds[at - 1], result[at - 1]
            continue
        level = stack[-1]
        result[at] = level
        match kind:
            case Kind.PARAGRAPH:
                kinds[at], result[at] = NEUTRAL, BETWEEN
                limit(at)
                stack, overridden, direction, too_deep, controls = [base], set(), None, 0, 0
                if at and original[at - 1] == Kind.INVISIBLE:
                    result[at - 1] = BETWEEN
            case Kind.TAB | Kind.SPACE | Kind.OTHER:
                kinds[at], controls = NEUTRAL, 0
                if at and kinds[at - 1] == INVISIBLE:
                    result[at - 1] = max(result[at - 1], level)
            case Kind.EMBED_LEFT | Kind.OVERRIDE_LEFT | Kind.EMBED_RIGHT | Kind.OVERRIDE_RIGHT:
                kinds[at], result[at] = INVISIBLE, previous
                odd = kind in (Kind.EMBED_RIGHT, Kind.OVERRIDE_RIGHT)
                overrides = kind in (Kind.OVERRIDE_LEFT, Kind.OVERRIDE_RIGHT)
                deeper = level + 1 if (level + 1) % 2 == odd else level + 2
                if deeper > DEEPEST:
                    too_deep += 1
                else:
                    stack.append(deeper)
                    limit(at)
                    controls += 1
                    if overrides:
                        overridden.add(deeper)
                        direction = int(odd)
                if not overrides:
                    direction = None
            case Kind.POP:
                kinds[at], result[at] = INVISIBLE, previous
                if too_deep:
                    too_deep -= 1
                elif len(stack) > 1:
                    stack.pop()
                    direction = stack[-1] % 2 if stack[-1] in overridden else None
                    if controls:
                        # An embedding with nothing in it.
                        limits.pop()
                        controls -= 1
                    else:
                        limit(at)
            case _:
                controls = 0
                if direction is not None:
                    kinds[at] = direction
                if at and kinds[at - 1] == INVISIBLE:
                    result[at - 1] = max(result[at - 1], level)
        previous = result[at]
    return kinds, result, limits


def _resolve(kinds: list[int], start: int, end: int, level: int) -> None:
    """Make letters and digits of weak and neutral characters, between the directions at both ends."""
    # Where separators or terminators that are not settled begin, and where other neutrals do.
    weak = neutral = None
    strong, last, state = start, start, FIRST_STATE[start]
    # Whether an Arabic digit has followed a left letter, which makes it one of the right for what is neutral.
    crossed = False

    def settle(first: int | None, stop: int, after: int) -> None:
        """Neutrals between two kinds take their direction if they agree, or that of the level."""
        before = ARABIC_DIGIT if crossed else strong
        one, other = (RIGHT if kind in (ARABIC_DIGIT, DIGIT, ARABIC) else kind for kind in (before, after))
        kinds[first:stop] = [one if one == other else level & 1] * (stop - first)

    def change(first: int | None, stop: int, kind: int) -> None:
        kinds[first:stop] = [kind] * (stop - first)

    def digit(at: int, kind: int) -> int:
        """A digit after an Arabic letter is an Arabic one, and after a left one a left letter."""
        if strong == ARABIC:
            kinds[at] = kind = ARABIC_DIGIT
        elif strong == LEFT:
            kinds[at] = LEFT
        return kind

    def letter(kind: int) -> None:
        nonlocal strong, crossed
        if kind != ARABIC_DIGIT or strong == RIGHT:
            strong = kind
        crossed = kind == ARABIC_DIGIT and strong == LEFT

    for at, kind in enumerate(kinds):
        # Kinds can have changed under way, as those after a terminator.
        kind = moved = kinds[at]
        action = ACTIONS[state][kind]
        if action in (0, 1, 2, 3) and kind == ARABIC:
            kinds[at] = RIGHT
        match action:
            case 0 | 1 | 3:
                first = neutral if action == 0 or (action == 1 and weak is None) else weak
                if first is not None:
                    settle(first, at, kinds[at])
                    weak = neutral = None
                letter(kind)
                last = kind
            case 2:
                between = kinds[neutral:at]
                if strong == ARABIC and kind in (ARABIC_DIGIT, DIGIT) and _joins(between):
                    kinds[at] = ARABIC_DIGIT
                    change(neutral, at, ARABIC_DIGIT)
                else:
                    if strong == ARABIC and kind in (ARABIC_DIGIT, DIGIT):
                        kinds[at] = ARABIC_DIGIT
                    elif strong == LEFT and kind == DIGIT:
                        kinds[at] = LEFT
                    settle(neutral, at, kinds[at])
                weak = neutral = None
                last = kind
                if kind == DIGIT and strong in (LEFT, ARABIC):
                    crossed = False
                else:
                    letter(kind)
                if kinds[at] == ARABIC_DIGIT:
                    moved = ARABIC_DIGIT
            case 4 | 23:
                weak, neutral, last = at if neutral is None else neutral, None, kind
            case 5 | 13:
                neutral, last = at if neutral is None else neutral, kind
            case 6:
                weak, neutral, last = neutral if weak is None else weak, None, NEUTRAL
            case 7:
                weak, neutral, last = neutral, None, NEUTRAL
            case 8:
                neutral = None
            case 9:
                weak, neutral, last = at if neutral is None else neutral, None, NEUTRAL
            case 11:
                weak, neutral, last = neutral, at, kind
            case 12:
                neutral = at if neutral is None else neutral
                if strong != ARABIC:
                    kinds[at] = LEFT if strong == LEFT else DIGIT
                    change(neutral, at, kinds[at])
                    neutral = None
                last = DIGIT
                if at + 1 < len(kinds) and kinds[at + 1] in (SIGN, SEPARATOR):
                    kinds[at + 1] = NEUTRAL
            case 14:
                if strong == ARABIC or crossed:
                    kinds[at] = ARABIC_DIGIT
                elif strong == LEFT:
                    kinds[at] = LEFT
                else:
                    strong = kind
                change(neutral, at, kinds[at])
                neutral, last = None, kind
            case 15:
                last = moved = digit(at, kind)
                if neutral is not None:
                    settle(neutral, at, kinds[at])
                    weak = neutral = None
                crossed = last == ARABIC_DIGIT and strong == LEFT
            case 16:
                if strong == LEFT:
                    kinds[at] = LEFT
                if neutral is not None:
                    settle(neutral, at, kinds[at])
                    weak = neutral = None
                last = kind
            case 17:
                kinds[at] = last = ARABIC_DIGIT
                if neutral is not None:
                    settle(neutral, at, ARABIC_DIGIT)
                    weak = neutral = None
            case 18:
                last = moved = digit(at, kind)
                if strong == ARABIC:
                    settle(neutral if weak is None else weak, at, ARABIC_DIGIT)
                else:
                    change(neutral, at, LEFT if strong == LEFT else DIGIT)
                    if weak is not None:
                        settle(weak, neutral, kinds[at])
                    if strong == LEFT:
                        crossed = False
                weak = neutral = None
            case 19:
                last = moved = digit(at, kind)
                settle(weak, at, kinds[at])
                weak, neutral, crossed = None, None, False
            case 20:
                neutral = at if neutral is None else neutral
            case 21:
                if strong == ARABIC:
                    mark = last if neutral is not None else ARABIC_DIGIT if last in (ARABIC_DIGIT, DIGIT) else RIGHT
                elif crossed or last == ARABIC_DIGIT:
                    mark = ARABIC_DIGIT
                else:
                    mark = DIGIT if last == DIGIT and strong != LEFT else strong
                kinds[at] = mark
                if neutral is not None and strong != ARABIC:
                    change(neutral, at, mark)
                    neutral = None
            case 22:
                kinds[at] = last
            case 24:
                weak, neutral, last = neutral if weak is None and neutral is not None else weak, None, kind
        state = STATES[state][moved]
    pending = [place for place in (weak, neutral) if place is not None]
    if pending:
        settle(min(pending), len(kinds), end)


def _joins(kinds: list[int]) -> bool:
    """Whether there is just one separator, with nothing but invisible characters around it."""
    return kinds.count(SEPARATOR) == 1 and all(kind in (SEPARATOR, INVISIBLE) for kind in kinds)


def _raise(kinds: list[int], original: list[Kind], result: list[int], begin: int) -> None:
    """Lift letters and digits above their level, though not blanks before a tab or at the end of a paragraph."""
    behind = False
    for at in range(len(kinds) - 1, -1, -1):
        behind = original[at] in (Kind.TAB, Kind.PARAGRAPH) or (behind and original[at] == Kind.SPACE)
        if not behind and kinds[at] <= DIGIT and result[begin + at] != BETWEEN:
            result[begin + at] += RAISES[result[begin + at] & 1][kinds[at]]
