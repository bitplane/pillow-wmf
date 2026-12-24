"""The clusters of Khmer as the shaping library's engine for it makes them, for GDI and GDI+ alike.

A character joins the cluster before it as long as the table of states below
allows it. Signs without a letter to stand on have a dotted circle, U+25CC. A
vowel sign that stands before the letter goes there, also as the first part of
one that stands around it, and so does the form of ro below a letter.
"""

from .characters import CIRCLE, GRAPHEME_JOINER, VARIATION_SELECTORS, ZWJ, ZWNJ
from .indic import kinds_of, walked

# Consonants C, other letters V, vowel signs before the consonant l, above t, below b and after it r, signs above m, x and k,
# after v and any others o, and the coeng H, which puts the next letter below the one before.
_KINDS = {
    0x1700 + place: kind
    for place, kind in kinds_of(
        "C80-a2 Va3-b5 rb6 tb7-ba bbb-bd tbe rbf-c0 lc1-c3 rc4-c5 mc6 vc7-c8 xc9-ca ocb kcc ocd-d1 Hd2 odd"
    ).items()
}
# The grapheme joiner joins nothing here.
_KINDS[ord(GRAPHEME_JOINER)] = "."
_KINDS |= {ord(ZWNJ): "j", ord(ZWJ): "J", **dict.fromkeys(map(ord, VARIATION_SELECTORS), "~")}
_SIGNS = frozenset("Hltbrkxomv")
# The states of a cluster: which kinds of characters may follow, and the state that each leads to, None for the same.
# J is the joiner, j the non-joiner and * anything else, as ``walked`` takes them.
_KEPT = {"J": None, "j": None}
_BROKEN = {"J": "end", "j": "end"}
_MARKS = {"H": "last coeng", "m": "mark", "o": "mark", "v": "end", **_KEPT}
_AFTER = {"t": "above", "b": "vowel", "l": "vowel", "r": "vowel", **_MARKS}
_STATES = {
    "consonant": {**_AFTER, "x": "shifted", "k": "robat", "H": "coeng"},
    "letter": {**_AFTER, "x": "shifted", "H": "coeng"},
    "robat": {**_AFTER, "H": "coeng"},
    # A cluster has no more than two letters below its own, and one more after the signs.
    "coeng": {"C": "stacked", "V": "stacked", **_BROKEN},
    "stacked": {**_AFTER, "x": "shifted", "H": "second coeng"},
    "second coeng": {"C": "twice stacked", "V": "twice stacked", **_BROKEN},
    "twice stacked": {**{kind: state for kind, state in _AFTER.items() if kind != "H"}, "x": "shifted"},
    "shifted": {**_AFTER, "H": "second coeng"},
    "above": {**_MARKS, "r": "end"},
    "vowel": _MARKS,
    "mark": {**_MARKS, "r": "vowel"},
    "last coeng": {"C": "last", "V": "last", **_BROKEN},
    "last": {"v": "end", **_KEPT},
    "stray": {"*": "end"},
    "end": _KEPT,
}
_STARTS = {"C": "consonant", "V": "letter", "H": "stray"}
_E, _RO, _COENG = "\u17c1", "\u179a", "\u17d2"
# The vowel signs with a part before the letter.
_SPLIT = frozenset("\u17be\u17bf\u17c0\u17c4\u17c5")


def clusters(text):
    """The characters in the order that they are shaped in: each with the place in the text that it comes from, whether
    it begins a cluster, and a feature that it has besides those for all."""
    kinds, found = [_KINDS.get(ord(character), "") for character in text], []
    for at, (before, _) in enumerate(walked(kinds, _STATES, _STARTS)):
        character, kind = text[at], kinds[at]
        if before is None:
            # A vowel sign that goes to the front of the cluster in the end, and the rest of it.
            first, rest = [], [(CIRCLE, at, None)] if kind in _SIGNS else []
            found.append((first, rest))
            split = below = False
        if character in _SPLIT and not split and before not in ("stray", "above"):
            rest.insert(0, (_E, at, None))
        split = split or kind == "l" or character in _SPLIT
        (first if kind == "l" and before != "stray" else rest).append((character, at, "cfar" if below else None))
        if character == _RO and not below and len(rest) > 1 and rest[-2][0] == _COENG:
            # The form of ro below stands before the letter.
            rest[:] = [*rest[-2:], *rest[:-2]]
            below = True
    for first, rest in found:
        for number, (character, source, feature) in enumerate(first + rest):
            yield character, source, not number, feature
