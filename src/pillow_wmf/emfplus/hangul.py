"""The clusters of Hangul as the shaping library's engine for it makes them.

The engine composes nothing: a syllable and each modern jamo is a glyph of its
own, from the font. A run of jamo with an old one among them, leading, vowel
and perhaps trailing jamo, is one cluster instead. The font's features
``ljmo``, ``vjmo`` and ``tjmo`` then apply to its three parts. A combining mark
that nothing carries stands on a dotted circle, U+25CC. A dash or another
character of ``BASES`` carries the marks after it, and what follows them begins
a cluster of its own. Hangul's tone marks never come here: ``DrawString`` keeps
them in runs of their own, so the engine's rules for them are left out and raise
``UnsupportedOperation``.

A state machine reads one character after another. ``TABLE`` has the
transitions as data: for each state and class of character the next state, the
action, and whether the character is taken or read again in the next state.
"""

from enum import IntEnum

from ..gdi import UnsupportedOperation
from .marks import CIRCLE


class Kind(IntEnum):
    """The classes of characters."""

    SYLLABLE = 0  # U+AC00 to U+D7A3
    OTHER = 1
    LEADING = 2  # Modern jamo: U+1100 to U+1112, U+1161 to U+1175, U+11A8 to U+11C2.
    VOWEL = 3
    TRAILING = 4
    OLD_LEADING = 5  # The others, also the fillers and Jamo Extended-A and -B.
    OLD_VOWEL = 6
    OLD_TRAILING = 7
    TONE = 8  # U+302E and U+302F
    MARK = 9  # Combining diacritical marks, their supplement and the variation selectors
    BASE = 10  # What carries marks: hyphens, dashes, bullets, the multiplication sign, U+00A0 and circles
    END = 11


class State(IntEnum):
    START = 0
    LEADING = 1  # After a modern leading jamo.
    LEADING_VOWEL = 2  # After a modern leading jamo and vowel.
    OLD_LEADING = 3  # After an old leading jamo.
    OLD_VOWEL = 4  # After a leading jamo and a vowel, one of them old.
    SYLLABLE = 5  # After a syllable, or a run of jamo that a trailing one ends.
    BASE = 6  # After a base and perhaps marks on it.


class Action(IntEnum):
    SEPARATE = 0  # What waits, and the character if taken, become clusters of their own.
    ALONE = 1  # The character is a cluster of its own.
    CIRCLED = 2  # The character stands on a dotted circle.
    BASE_BEGINS = 3  # A base begins, if none has.
    BASE_ENDS = 4  # The base with the marks taken after it is a cluster.
    JAMO_END = 5  # What waits is a cluster: a syllable, or jamo with their features.
    WAIT = 6  # The character waits.
    NOTHING = 7


S, A = State, Action
TAKE, AGAIN = True, False
# By state, then by class in the order of ``Kind``.
TABLE = {
    S.START: (
        (S.SYLLABLE, A.WAIT, TAKE),
        (S.START, A.ALONE, TAKE),
        (S.LEADING, A.WAIT, TAKE),
        (S.START, A.SEPARATE, TAKE),  # A vowel or trailing jamo by itself.
        (S.START, A.SEPARATE, TAKE),
        (S.OLD_LEADING, A.WAIT, TAKE),
        (S.START, A.SEPARATE, TAKE),
        (S.START, A.SEPARATE, TAKE),
        (S.START, A.CIRCLED, TAKE),  # A tone mark has its circle after it.
        (S.START, A.CIRCLED, TAKE),  # A mark has it before it.
        (S.BASE, A.BASE_BEGINS, TAKE),
        (S.START, A.NOTHING, TAKE),
    ),
    S.LEADING: (
        *((S.START, A.SEPARATE, AGAIN),) * 3,
        (S.LEADING_VOWEL, A.WAIT, TAKE),
        (S.START, A.SEPARATE, TAKE),
        (S.START, A.SEPARATE, AGAIN),
        (S.OLD_VOWEL, A.WAIT, TAKE),
        (S.START, A.SEPARATE, TAKE),
        *((S.START, A.SEPARATE, AGAIN),) * 3,
        (S.START, A.SEPARATE, TAKE),
    ),
    S.LEADING_VOWEL: (
        *((S.START, A.SEPARATE, AGAIN),) * 4,
        (S.START, A.SEPARATE, TAKE),  # Modern jamo, also three, are glyphs of their own.
        *((S.START, A.SEPARATE, AGAIN),) * 2,
        (S.SYLLABLE, A.WAIT, TAKE),  # An old trailing jamo makes a cluster of them.
        *((S.START, A.SEPARATE, AGAIN),) * 3,
        (S.START, A.SEPARATE, TAKE),
    ),
    S.OLD_LEADING: (
        *((S.START, A.SEPARATE, AGAIN),) * 3,
        (S.OLD_VOWEL, A.WAIT, TAKE),
        (S.START, A.SEPARATE, TAKE),
        (S.START, A.SEPARATE, AGAIN),
        (S.OLD_VOWEL, A.WAIT, TAKE),
        (S.START, A.SEPARATE, TAKE),
        *((S.START, A.SEPARATE, AGAIN),) * 3,
        (S.START, A.SEPARATE, TAKE),
    ),
    S.OLD_VOWEL: (
        *((S.START, A.JAMO_END, AGAIN),) * 4,
        (S.SYLLABLE, A.WAIT, TAKE),
        *((S.START, A.JAMO_END, AGAIN),) * 2,
        (S.SYLLABLE, A.WAIT, TAKE),
        (S.START, A.JAMO_END, TAKE),  # A tone mark goes before the cluster.
        *((S.START, A.JAMO_END, AGAIN),) * 2,
        (S.START, A.JAMO_END, TAKE),
    ),
    S.SYLLABLE: (
        *((S.START, A.JAMO_END, AGAIN),) * 8,
        (S.START, A.JAMO_END, TAKE),
        *((S.START, A.JAMO_END, AGAIN),) * 2,
        (S.START, A.JAMO_END, TAKE),
    ),
    S.BASE: (
        *((S.START, A.BASE_ENDS, AGAIN),) * 8,
        (S.START, A.BASE_ENDS, TAKE),
        (S.BASE, A.BASE_BEGINS, TAKE),  # A mark on the base.
        (S.START, A.BASE_ENDS, AGAIN),
        (S.START, A.BASE_ENDS, TAKE),
    ),
}
FEATURES = (None, "ljmo", "vjmo", "tjmo")


def kind(character: str) -> Kind:
    """The class of a character."""
    code = ord(character)
    if 0x1100 <= code < 0x1113:
        return Kind.LEADING
    if 0x1113 <= code < 0x1160 or 0xA960 <= code < 0xA97D:
        return Kind.OLD_LEADING
    if 0x1161 <= code < 0x1176:
        return Kind.VOWEL
    if 0x1176 <= code < 0x11A8 or 0xD7B0 <= code < 0xD7C7 or code == 0x1160:
        return Kind.OLD_VOWEL
    if 0x11A8 <= code < 0x11C3:
        return Kind.TRAILING
    if 0x11C3 <= code < 0x1200 or 0xD7CB <= code < 0xD7FC:
        return Kind.OLD_TRAILING
    if 0xAC00 <= code < 0xD7A4:
        return Kind.SYLLABLE
    if code in (0x2D, 0x2022, 0xD7, 0xA0, 0x25CC) or 0x2012 <= code < 0x2016 or 0x25FB <= code < 0x25FF:
        return Kind.BASE
    if code in (0x302E, 0x302F):
        return Kind.TONE
    if 0x300 <= code < 0x370 or 0x1DC0 <= code < 0x1E00 or 0xFE00 <= code < 0xFE10:
        return Kind.MARK
    return Kind.OTHER


def clusters(text: str) -> list[tuple[str, str | None, bool]]:
    """What the engine shapes: each character, with a dotted circle where one is added, its feature, and whether
    it begins a cluster."""
    result, state, taken, waiting, base = [], State.START, 0, 0, None
    while True:
        found = Kind.END if taken == len(text) else kind(text[taken])
        state, action, takes = TABLE[state][found]
        takes = takes and found != Kind.END
        taken += takes
        if action == Action.SEPARATE:
            count = waiting + takes
            result += [(text[at], None, True) for at in range(taken - count, taken)]
            waiting = 0
        elif action == Action.ALONE:
            result.append((text[taken - 1], None, True))
        elif action == Action.CIRCLED:
            if found == Kind.TONE:
                raise UnsupportedOperation("tone marks of Hangul are not yet supported")
            result += [(CIRCLE, None, True), (text[taken - 1], None, False)]
        elif action == Action.BASE_BEGINS:
            base = taken - 1 if base is None else base
        elif action == Action.BASE_ENDS:
            if found == Kind.TONE:
                raise UnsupportedOperation("tone marks of Hangul are not yet supported")
            result += [(text[at], None, at == base) for at in range(base, taken)]
            base = None
        elif action == Action.JAMO_END:
            if found == Kind.TONE:
                raise UnsupportedOperation("tone marks of Hangul are not yet supported")
            first = taken - waiting - takes
            if waiting == 1:
                result.append((text[first], None, True))
            else:
                result += [(text[first + at], FEATURES[at + 1], at == 0) for at in range(waiting)]
            waiting = 0
        elif action == Action.WAIT:
            waiting += 1
        if found == Kind.END:
            return result
