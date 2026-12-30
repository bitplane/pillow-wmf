"""Control characters that an outline font lacks, which Windows takes from its own fonts.

The same as ``missing_accent_cases`` in every name that ``probe-windows-missing-accents.py`` uses, but without a
stand-in: the font for what others lack has none of these characters, and one that had them would be used otherwise.
The fonts differ in what makes Windows look for another: the characters of ``WHOLE_GLYPHS`` and rules for Latin. One
has some control characters itself, and others are asked for in other sizes.
"""

from functools import cache

import missing_accent_cases as accents
from kerning_font import WHOLE_GLYPHS, font_bytes

NAME, WINDOWS = "Pillow WMF Code", accents.WINDOWS
CONTROLS = "".join(map(chr, (*range(0x20), *range(0x7F, 0xA0))))
OWN = {"own": (0x03, 700, (60, 0, 640, 300)), "seventeen": (0x11, 760, (60, 0, 700, 300))}
OUTLINES = {
    "Bare": ({}, ""),
    "Whole": (WHOLE_GLYPHS, ""),
    "Latin": (accents.JOINED, accents.RULES),
    "Whole Latin": (WHOLE_GLYPHS | accents.JOINED, accents.RULES),
    "Whole Own": (WHOLE_GLYPHS | OWN, ""),
}
SIZES = {f"Whole {size}": size for size in (9, 11, 14, 17, 21, 26, 33, 47, 61)}


@cache
def fonts():
    """The family and bytes of each font."""
    letters = {name: accents.LETTERS[name] for name in (".notdef", "space", "A", "B", "ie")}
    options = {"unicode": 0b11 | 1 << 9 | 1 << 31, "pages": accents.LATIN | accents.CYRILLIC}
    outlines = OUTLINES | dict.fromkeys(SIZES, OUTLINES["Whole"])
    return {
        f"{NAME} {name}": font_bytes(f"{NAME} {name}", letters | more, rules, **options)
        for name, (more, rules) in outlines.items()
    }


def stand_ins():
    return {}


TURNS = accents.TURNS
MORE_TURNS = "level advanced", "font 30", "font 90", "world 30", "world 90", "world 180", "down", "across"
BREAKS = (2, 10)
EACH = {f"{ord(one):02x} between": (f"BA{one}AB", ()) for one in CONTROLS}
FORMS = {
    f"{ord(character):02x} {name}": value
    for character in "\x01\x07\t\x0c\x1c\x7f\x81"
    for name, value in {
        "alone": (character, ()),
        "last": (f"BA{character}", ()),
        "first": (f"{character}BA", ()),
        "given": (f"BA{character}AB", (22, 24, 19, 21, 23)),
        "justified": (f"BA {character}A B", (), BREAKS),
        "extra": (f"BA{character}AB", (), (0, 0), 3),
    }.items()
} | {
    "two": ("B\x01\x02A", ()),
    "own": ("B\x03A", ()),
    "own seventeen": ("B\x11A", ()),
    "own and lacked": ("B\x03\x01A", ()),
    "lacked and own": ("B\x01\x03A", ()),
    "own and delete": ("B\x03\x7fA", ()),
    "own and high": ("B\x03\x81A", ()),
    "own between": ("B\x02\x03\x02A", ()),
    "with delete": ("B\x01\x7fA", ()),
    "delete first": ("B\x7f\x01A", ()),
    "delete and high": ("B\x7f\x81A", ()),
    "with high": ("B\x01\x81A", ()),
    "high first": ("B\x81\x01A", ()),
    "high within": ("B\x01\x81\x02A", ()),
    "high alone": ("B\x81\x82A", ()),
    "with tab": ("B\x01\t\x02A", ()),
    "with separator": ("B\x01\x1c\x02A", ()),
    "with feed": ("B\x01\x0c\x02A", ()),
    "two feeds": ("B\x0c\x0cA", ()),
    "apart": ("B\x01A\x07B", ()),
    "spaced": ("B \x01 A", ()),
    "cyrillic": ("B\x01\u0438", ()),
    "plain": ("BABA", ()),
    "plain extra": ("BABA", (), (0, 0), 3),
}
TEXTS = EACH | FORMS
KANA = {}


def height(family):
    return -SIZES.get(family.removeprefix(f"{NAME} "), 40)


def cases():
    """Each font, whether it is asked for with an @ for vertical text, turn, text and alignment."""
    sized = "01 between", "07 between", "7f between", "0c between", "two", "with delete"
    result = []
    for name in OUTLINES:
        family = f"{NAME} {name}"
        texts = TEXTS if name in ("Bare", "Whole") else FORMS
        result += [(family, False, "level", text, 24 | way) for way in (0, 256) for text in texts]
        result += [(family, False, turn, text, 24) for turn in MORE_TURNS for text in FORMS]
    turns = "level", "font 30", "font 90", "down"
    for at, name in enumerate(SIZES):
        # Windows keeps the widths that it has measured, so each of the two that need no other font comes first in turn.
        texts = *("plain", "plain extra")[:: -1 if at % 2 else 1], *sized
        result += [(f"{NAME} {name}", False, turn, text, 24) for turn in turns for text in texts]
    return result
