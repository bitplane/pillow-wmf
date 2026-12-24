"""The scripts of characters as GDI+ knows them, and the runs that it cuts a text into.

A character is one UTF-16 code unit here.
"""

import re
from collections.abc import Iterator, Sequence
from functools import lru_cache

from ..characters import NO_BREAK_SPACE
from ..scripts import (
    ARABIC,
    ARMENIAN,
    BENGALI,
    BRAILLE,
    CANADIAN,
    CHEROKEE,
    CYRILLIC,
    DEVANAGARI,
    ETHIOPIC,
    GEORGIAN,
    GREEK,
    GUJARATI,
    GURMUKHI,
    HEBREW,
    KANNADA,
    KHMER,
    LAO,
    LATIN,
    MALAYALAM,
    MONGOLIAN,
    MYANMAR,
    OGHAM,
    ORIYA,
    RUNIC,
    SINHALA,
    SYRIAC,
    TAMIL,
    TELUGU,
    THAANA,
    THAI,
    TIBETAN,
)
from . import east_asia

# In the tables regular expressions stand for sets of characters.
# Those that need no engine for their script, also on a single line.
SIMPLE = re.compile(
    "[\u000c\u0020-~\u00a0-\u00ac\u00ae-\u02e4\u02ea-\u02ff\u0363-\u0482\u048a-\u058f\u10a0-\u10ff\u1680-\u16ff"
    "\u1e00-\u200a\u2010-\u2028\u202f-\u2069\u2070-\u20a9\u20ab-\u20cf\u2100-\u24e9\u24eb-\u2aff\ufb00-\ufb1c"
    "\uff10-\uff19\ufff0-\ufff8\ufffc\ufffd]*"
)
# Letters and signs that are read from right to left.
HEBREW_LETTERS = "\u05be\u05c0\u05c3\u05c5-\u05ff\ufb1d\ufb1f-\ufb28\ufb2a-\ufb4f"
_ARABIC = "\u0600-\u060b\u060e\u060f\u0616-\u064a\u0659-\u065f\u066d-\u066f\u0671-\u06d5\u06dd\u06e5\u06e6\u06ee\u06ef\u06fa-\u06ff"
# These are Latin to GDI+, which only draws them.
_ARABIC_FORMS = "\ufb50-\ufd3d\ufd40-\ufdcf\ufdf0-\ufdff\ufe70-\ufefe"
_SYRIAC = "\u0700-\u070e\u0710\u0712-\u072f\u074b-\u074f"
ARABIC_LETTERS = _ARABIC + _ARABIC_FORMS + _SYRIAC
ARABIC_DIGITS, _PERSIAN_DIGITS = "\u0660-\u0669\u066b\u066c", "\u06f0-\u06f9"
# Thaana's vowel signs.
_THAANA_MARKS = "\u07a6-\u07b0"
# GDI+ looks for the directions of text only with these, or from the right. It does not with Thaana.
RIGHT_TO_LEFT = re.compile(f"[{HEBREW_LETTERS}{ARABIC_LETTERS}{ARABIC_DIGITS}{_PERSIAN_DIGITS}]")
# The vowels and tone marks above and below of Thai and Lao.
_THAI_MARKS = "\u0e31\u0e34-\u0e3e\u0e47-\u0e4e"
_LAO_MARKS = "\u0eb1\u0eb4-\u0ebc\u0ec8-\u0ecf"
# The vowel signs, viramas and other marks of Devanagari, Bengali, Tamil and Malayalam.
_DEVANAGARI_MARKS = (
    "\u0901-\u0903\u093c\u093e-\u094d\u0951-\u0957\u0962\u0963\u0981-\u0983\u09bc\u09be-\u09cd\u09d1-\u09d7"
    "\u09e2\u09e3\u0b81-\u0b83\u0bbc\u0bbe-\u0bcd\u0bd1-\u0bd7\u0be2\u0be3\u0d01-\u0d03\u0d3c\u0d3e-\u0d4d"
    "\u0d51-\u0d57\u0d62\u0d63"
)
# The same for Gurmukhi, Gujarati, Oriya, Telugu and Kannada.
_MORE_INDIC_MARKS = (
    "\u0a01-\u0a03\u0a3c\u0a3e-\u0a4d\u0a51-\u0a57\u0a62\u0a63"
    "\u0a81-\u0a83\u0abc\u0abe-\u0acd\u0ad1-\u0ad7\u0ae2\u0ae3"
    "\u0b01-\u0b03\u0b3c\u0b3e-\u0b4d\u0b51-\u0b57\u0b62\u0b63"
    "\u0c01-\u0c03\u0c3c\u0c3e-\u0c4d\u0c51-\u0c57\u0c62\u0c63"
    "\u0c81-\u0c83\u0cbc\u0cbe-\u0ccd\u0cd1-\u0cd7\u0ce2\u0ce3"
    "\u0a70\u0a71"
)
# Marks that Devanagari got later. The directions of text have them as letters from left to right.
_LATER_MARKS = "\u0900\u093a\u093b\u094e\u094f"
# The marks and signs of Sinhala, Tibetan, Mongolian, Khmer and Myanmar, whose engines shape clusters. The runs of
# scripts do not count them as marks.
UNIVERSAL_MARKS = (
    "\u102c-\u103f\u1056-\u1059\u17b4-\u17d3\u0dca\u0dcf-\u0ddf\u0df2\u0df3\u0f0c\u0f18\u0f19\u0f35\u0f37\u0f39\u0f3e\u0f3f"
    "\u0f71-\u0fbd\u0fc0-\u0fc3\u0fc6\u18a9"
)
# Marks of any script, and those that begin a run where the text before is of another one than theirs.
MARKS = "\u0300-\u0362\u20d0-\u20ff\ufe20-\ufe2f"
SCRIPT_MARKS = (
    "\u0483-\u0489\u0590-\u05bd\u05bf\u05c1\u05c2\u05c4\ufb1e"
    "\u0610-\u0615\u064b-\u0658\u0670\u06d6-\u06dc\u06de-\u06e4\u06e7\u06e8\u06ea-\u06ed\u0711\u0730-\u074a"
    f"{_THAI_MARKS}{_LAO_MARKS}"
    f"{_DEVANAGARI_MARKS}{_MORE_INDIC_MARKS}{_THAANA_MARKS}"
)
OWN_MARKS = SCRIPT_MARKS + _LATER_MARKS
# Formatting characters with a run of their own, and those that join the one before them.
_FORMATTING, JOINERS = "\u200e\u200f\u202a-\u202e\u206a-\u206f", "\u200b-\u200d\ufeff"
# The halves of characters beyond U+FFFF, which strings have as code units of UTF-16, as GDI+ does.
SURROGATES, LOW_SURROGATES = "\ud800-\udfff", "\udc00-\udfff"
# A line can always end after these, never beside those, and the last ones are blanks for the end of a line.
DASHES, UNBROKEN, WIDE = "\u2013\u2014", f"{NO_BREAK_SPACE}\u2011\ufeff", "\u2002\u2003\u2009\u3000"
# Each of them, or several of the same, is shaped and placed by itself.
SPECIAL = re.compile("|".join(f"{character}+" for character in DASHES + UNBROKEN + WIDE) + "|[\u200c\u200d]")
BLANKS = " " + WIDE
CONTROL = 44
BRACKETS, NUMBER = 65, 66  # Runs that are not of GDI+'s own numbers.
PRIVATE = 42  # Characters for private use.
SURROGATE = 43  # Either half of a character beyond U+FFFF, whatever its script. It has no OpenType script.
SCRIPTS = {
    script: re.compile(f"[{characters}]")
    for script, characters in {
        GREEK: "\u0370-\u0390\u03a2\u03aa-\u03b0\u03c2\u03ca-\u03ff\u1f00-\u1fff",
        CYRILLIC: "\u0400\u0402-\u040f\u0450\u0452-\u052f",
        ARMENIAN: "\u0530-\u0588\u058a-\u058f\ufb13-\ufb1c",
        HEBREW: "\u0590-\u05f4\u20aa\ufb1d-\ufb4f",
        ARABIC: "\u0600-\u06ff\u0750-\u077f\ufd3e\ufd3f\u24ea",
        SYRIAC: "\u0700-\u074f",
        THAI: "\u0e01-\u0e7f",
        LAO: "\u0e80-\u0eff",
        DEVANAGARI: "\u0900-\u097f",
        BENGALI: "\u0980-\u09f1\u09f4-\u09ff",
        GURMUKHI: "\u0a00-\u0a7f",
        ETHIOPIC: "\u1200-\u137f",
        THAANA: "\u0780-\u07bf",
        CHEROKEE: "\u13a0-\u13ff",
        CANADIAN: "\u1400-\u167f",
        GUJARATI: "\u0a80-\u0aff",
        ORIYA: "\u0b00-\u0b7f",
        TAMIL: "\u0b80-\u0bff",
        TELUGU: "\u0c00-\u0c7f",
        KANNADA: "\u0c80-\u0cff",
        MALAYALAM: "\u0d00-\u0d7f",
        GEORGIAN: "\u10a0-\u10ff",
        OGHAM: "\u1681-\u169f",
        RUNIC: "\u16a0-\u16ff",
        BRAILLE: "\u2800-\u28ff",
        PRIVATE: "\ue000-\uf8ff",
        SURROGATE: SURROGATES,
        SINHALA: "\u0d80-\u0dff",
        MYANMAR: "\u1000-\u109f",
        KHMER: "\u1780-\u17da\u17dc-\u17ff",
        TIBETAN: "\u0f00-\u0f39\u0f3e-\u0fff",
        MONGOLIAN: "\u1810-\u18af",
        CONTROL: "\t\u000b\r\n\u001c-\u001f\u0085\u180b-\u180f\u200b-\u200f\u2029-\u202e\u206a-\u206f\ufeff\uffff",
        **east_asia.SCRIPTS,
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
    "\u2663-\u2665\u2667-\u266a\u266c\u266d\u266f\u273d\u2800-\u28ff\u09f2\u09f3\u0f3a-\u0f3d\u17db\u1800-\u180a\u060c\u060d\u066a\u06e9\u20aa\ufb29\ufd3e\ufd3f"
    f"{east_asia.NEUTRAL}]"
)
_STAYING, _OWN, _ENDING, _JOINING = (
    re.compile(f"[{characters}]")
    for characters in (MARKS, OWN_MARKS + east_asia.MARKS, "\t\r\n" + _FORMATTING, JOINERS + "\uffff")
)
# Characters that are runs of their own where they are read from right to left, as they change sides there.
PAIRED = re.compile(
    "[()<>\\[\\]{}\u00ab\u00bb\u2039\u203a\u2045\u2046\u207d\u207e\u208d\u208e\u2201-\u2204\u2208-\u220d\u2211\u2215\u2216"
    "\u221a-\u221d\u221f-\u2222\u2224\u2226\u222b-\u2233\u2239\u223b-\u224c\u2252-\u2255\u225f\u2260\u2262\u2264-\u226b"
    "\u226e-\u228c\u228f-\u2292\u2298\u22a2\u22a3\u22a6-\u22b8\u22be\u22bf\u22c9-\u22cd\u22d0\u22d1\u22d6-\u22ed\u22f0\u22f1"
    "\u2308-\u230b\u2320\u2321\u2329\u232a\u3008-\u3011\u3014-\u301b]+"
)
# Digits with signs beside them, and separators between two of them. They are runs of their own where the format
# asks for the digits of another script.
DIGITS = f"0-9\u00b2\u00b3\u00b9{_PERSIAN_DIGITS}\u2070\u2074-\u2079\u2080-\u2089\u2460-\u249b\u24ea\uff10-\uff19"
PLUS_MINUS = "+\\-"
TERMINATORS = (
    "#-%\u00a2-\u00a5\u00b0\u00b1\u066a\u2030-\u2034\u207a\u207b\u208a\u208b\u20a0-\u20b1\u212e\u2212\u2213\ufb29"
    "\ufe5f\ufe62\ufe63\ufe69\ufe6a\uff03-\uff05\uff0b\uff0d\uffe0\uffe1\uffe5\uffe6"
)
_SIGNS = PLUS_MINUS + TERMINATORS
_SIGN = re.compile(f"[{_SIGNS}]")
SEPARATORS = ",.:\u00a0\u060c\ufe50\ufe52\ufe55\uff0c\uff0e\uff1a"
NUMBERS = re.compile(f"[{_SIGNS}]*[{DIGITS}](?:[{DIGITS}{_SIGNS}]|[{SEPARATORS}](?=[{DIGITS}]))*")
HIDDEN = "\uffff"  # What GDI+ puts in the place of a hotkey's ampersand. It has no width.


def code_units(text: str) -> str:
    """The text with each character beyond U+FFFF as its two surrogates, which GDI+ counts as two characters."""
    if not text or max(text) <= "\uffff":
        return text
    return "".join(map(chr, memoryview(text.encode("utf-16-le", "surrogatepass")).cast("H")))


@lru_cache(4096)
def script(character: str) -> tuple[int, bool]:
    """The number GDI+ has for a character's script, and whether the character stays in runs of other scripts."""
    number = next((number for number, characters in SCRIPTS.items() if characters.match(character)), LATIN)
    return number, bool(NEUTRAL.match(character))


def runs(
    text: str, levels: Sequence[int] | None = None, *, numbers: bool = False, vertical: bool = False
) -> Iterator[tuple[int, int, int]]:
    """The runs of one script and level: start, end and script. Tabs and line ends are runs of their own.

    With ``numbers`` they are, too, and in ``vertical`` text what stays upright.
    """
    edges, own = set(), {}
    if levels is not None:
        edges = {at for at in range(1, len(text)) if levels[at] != levels[at - 1]}
        for found in PAIRED.finditer(text):
            own.update((at, BRACKETS) for at in range(*found.span()) if levels[at] & 1)
    if vertical:
        edges.update(edge for found in east_asia.UPRIGHT.finditer(text) for edge in found.span())
        turned = east_asia.UPRIGHT.sub(lambda found: " " * len(found[0]), text)
    for start, end in _numbers(turned if vertical else text) if numbers else ():
        own.update((at, NUMBER) for at in range(start, end))
        edges.update((start, end))
    edges |= {at + step for at in own for step in (0, 1) if own.get(at + step) != own.get(at + step - 1)}
    edges = sorted(edges | {len(text)})
    number = 0
    for start, end, current in _scripts(text):
        while start < end:
            while edges[number] <= start:
                number += 1
            edge = min(end, edges[number])
            yield start, edge, own.get(start, current)
            start = edge


def _numbers(text: str) -> Iterator[tuple[int, int]]:
    """Where numbers begin and end with the signs beside them."""
    last = -1
    for found in NUMBERS.finditer(text):
        start, end = found.span()
        if start and _SIGN.match(text, start):
            # GDI+ loses one sign after a bracket, or after a separator that has ended a number.
            start += bool(PAIRED.match(text[start - 1]) or (last == start - 1 and text[last] in SEPARATORS))
        yield start, end
        last = end


def _scripts(text: str) -> Iterator[tuple[int, int, int]]:
    """Without marks and formatting characters a run ends only where a letter is of another script."""
    start, current = 0, LATIN
    marked = False  # GDI+ looks at more from the first mark, formatting character or line end on.
    neutral = joiner = -2
    for at, character in enumerate(text):
        number, stays = script(character)
        begin = None
        ending, joining = bool(_ENDING.match(character)), bool(_JOINING.match(character))
        marking, own = bool(_STAYING.match(character)), bool(_OWN.match(character))
        if not marked and (ending or joining or marking or own):
            marked = True
            if at == 0:
                current = number
            elif _neutral(text[at - 1]):
                neutral = at - 1
        if current == CONTROL and number != CONTROL:
            begin = at
        elif marking or joining:
            joiner = at if joining else joiner
        elif own:
            # Syriac takes the vowel marks of Arabic.
            if current != number and (current, number) != (SYRIAC, ARABIC):
                # With a joiner the mark takes a sign, such as a space, into its run.
                begin = neutral if joiner == at - 1 and neutral == at - 2 else at
        elif ending:
            if current != CONTROL:
                begin = at
        elif stays:
            neutral = at if _neutral(character) else neutral
        elif current != number:
            begin = at
        if begin is not None:
            if begin > start:
                yield start, begin, current
            start, current = max(begin, start), number
    if start < len(text):
        yield start, len(text), current


def _neutral(character: str) -> bool:
    return bool(NEUTRAL.match(character)) and character not in "0123456789"
