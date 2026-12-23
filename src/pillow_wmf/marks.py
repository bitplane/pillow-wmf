"""Combining marks before DirectWrite's shaping library applies a font's features to them.

In scripts without an engine of their own a letter with marks becomes one
character first, if Unicode has one for all of them, with up to three marks, and
the font has a glyph for it (``composed``). This is Unicode's composition, but
only of letters and only for the older combining diacritical marks.

The engine for Hebrew does not compose. It sorts the points and accents of a letter
(``ordered_points``) and looks for those that cannot be there, as a dagesh on a
final letter's ligature or a third vowel. These, and points without a letter,
get a dotted circle of their own to stand on.
"""

import unicodedata
from dataclasses import dataclass, field

CIRCLE = "◌"
_MARKS = frozenset(map(chr, (*range(0x300, 0x340), 0x342, 0x343, *range(0x345, 0x34F), 0x360, 0x361, 0x362)))
_PAIRS = {
    (chr(int(base, 16)), chr(int(mark, 16))): chr(code)
    for code in range(0xC0, 0x2000)
    for base, _, mark in (unicodedata.decomposition(chr(code)).partition(" "),)
    if mark and base[0] != "<" and chr(int(mark, 16)) in _MARKS
    if unicodedata.category(chr(int(base, 16)))[0] == "L"
}
# Where the second mark would come first in a sorted sequence. Only these are in the library's table.
_PAIRS |= {
    (base, mark): unicodedata.normalize("NFC", base + mark)
    for bases, marks in (
        ("ÂÊÔâêôĂă", "̣"),
        ("Ĕĕ", "̧"),
        ("Ōō", "̨"),
        ("ᾳῃῳ", "̀́͂"),
    )
    for base in bases
    for mark in marks
}
_BASES = frozenset(base for base, _ in _PAIRS)
# Two more that no pair has, as they decompose to others.
_MARKS |= {"̀", "́", "̈́"}


def composed(text: str, at: int) -> tuple[int, str]:
    """How many characters one stands for that has the marks after a letter, and this one. 0 without any."""
    found = text[at]
    if found not in _BASES:
        return 0, found
    for count in range(1, 4):
        following = text[at + count : at + count + 1]
        if following not in _MARKS or not following:
            return (count, found) if count > 1 else (0, found)
        found = _PAIRS.get((found, following))
        if found is None:
            return 0, text[at]
    return 4, found


# Hebrew


def _characters(ranges: str) -> str:
    return "".join(
        chr(code)
        for first, _, last in (part.partition("-") for part in ranges.split())
        for code in range(int(first, 16), int(last or first, 16) + 1)
    )


# What a character is for the rules about points. ``NONE`` cannot have any.
OTHER, NONE, SIGN, LETTER, LIGATURE, WITH_RAFE, SHIN = range(7)
SHIN_DOT, DAGESH, RAFE, HATAF, HOLAM, VOWEL, ACCENT, DOT, MASORA, DIAERESIS, JOINER = range(10, 21)
_KINDS = {
    character: kind
    for kind, ranges in {
        SIGN: "05be 05c0 05c3 05f3-05f4 fb29",
        LETTER: "05c6 05d0-05e8 05ea 05ef fb1d fb20-fb28 fb2a-fb2b fb2e-fb2f fb4b fb4f",
        LIGATURE: "05f0-05f2 fb1f fb2c-fb2d fb30-fb36 fb38-fb3c fb3e fb40-fb41 fb43-fb44 fb46-fb4a",
        WITH_RAFE: "fb4c-fb4e",
        SHIN: "05e9",
        SHIN_DOT: "05c1-05c2",
        DAGESH: "05bc",
        RAFE: "05bf fb1e",
        HATAF: "05b1-05b3",
        HOLAM: "05b9-05ba",
        VOWEL: "05b0 05b4-05b8 05bb 05c7",
        ACCENT: "0591-05ae 05bd",
        DOT: "05c4-05c5 0323",
        MASORA: "05af",
        DIAERESIS: "0307-0308",
        JOINER: "200c-200d",
    }.items()
    for character in _characters(ranges)
}
_LETTERS = {LETTER, LIGATURE, WITH_RAFE}
# What can have a mark, apart from shin, which can have all.
_HOSTS = {
    SHIN_DOT: set(),
    DAGESH: {LETTER, WITH_RAFE},
    RAFE: {LETTER, LIGATURE},
    MASORA: _LETTERS | {SIGN},
    JOINER: {OTHER, SIGN, HOLAM, JOINER} | _LETTERS,
}
# The points that a letter of its own has in it.
_INHERENT = {
    "יִ": "ִ",
    "ײַ": "ַ",
    "אַ": "ַ",
    "אָ": "ָ",
    "וֹ": "ֹ",
}
_ORDER = {
    character: order
    for order, ranges in enumerate(
        (
            "05c1-05c2",
            "05bc 05bf fb1e",
            "05b9-05ba",
            "0591 0596 059b 05a2-05a7 05aa 05b0-05b8 05bb 05bd 05c5 05c7 0323",
            "059a 05ad",
            "0592-0595 0597-0599 059c-05a1 05a8-05a9 05ab-05ac 05c4",
            "05ae",
            "05af",
            "0307-0308",
        )
    )
    for character in _characters(ranges)
}


@dataclass
class _Points:
    """What a letter has already."""

    host: int
    found: dict[int, list[str]] = field(default_factory=dict)

    @classmethod
    def of(cls, character: str) -> "_Points":
        result = cls(_KINDS.get(character, OTHER))
        for mark in _INHERENT.get(character, ""):
            result.take(mark)
        return result

    def take(self, mark: str) -> bool:
        """Whether there can be one more mark, which is there from now on."""
        kind = _KINDS[mark]
        if self.host != SHIN and self.host not in _HOSTS.get(kind, _LETTERS):
            return False
        if kind == JOINER:
            return True
        if kind == DIAERESIS:
            first = not self.found
            self.found[kind], self.host = [mark], NONE
            return first
        # A hataf takes the place of two vowels. Accents and dots are compared with the first one only.
        slot, most = {HATAF: (VOWEL, 2), VOWEL: (VOWEL, 2), ACCENT: (ACCENT, 2), DOT: (DOT, 2)}.get(kind, (kind, 1))
        there = self.found.setdefault(slot, [])
        if len(there) >= most or (there and (kind == HATAF or mark in there[:1])):
            return False
        there += [mark] * (2 if kind == HATAF else 1)
        return True


def is_point(character: str) -> bool:
    return _KINDS.get(character, OTHER) >= SHIN_DOT


def ordered_points(text: str) -> str:
    """Hebrew text with the marks of each letter in the order in which they are shaped."""
    result, at = list(text), 0
    while at < len(text):
        points, end = _Points.of(text[at]), at + 1
        while end < len(text) and text[end] in _ORDER and points.take(text[end]):
            end += 1
        result[at + 1 : end] = sorted(result[at + 1 : end], key=_ORDER.__getitem__)
        at = end
        while at < len(text) and text[at] in _ORDER:
            at += 1  # What follows a mark that cannot be there stays as it is.
    return "".join(result)


def pointed(text: str) -> list[bool | None]:
    """For each character of ordered Hebrew whether it belongs to the one before. None asks for a dotted circle."""
    result, points = [], None
    for character in text:
        if not is_point(character):
            points = _Points.of(character)
            result.append(False)
        elif points is None:
            # The library does not look at a holam or a joiner that begins a run.
            alone = _KINDS[character] in (HOLAM, JOINER)
            points = _Points(_KINDS[character] if alone else NONE)
            result.append(False if alone else None)
        elif points.take(character):
            result.append(True)
        else:
            points = _Points(NONE)
            result.append(None)
    return result
