"""Where GDI+ breaks a paragraph that it lays out itself.

GDI+ gives each character one of 23 classes, and a table says whether a line can
end between two of them, with or without blanks in between. It fills a line up
to the first character that crosses the right margin and looks back from there.
Without a place to break, the line ends before that character.

A character is one UTF-16 code unit here. Some have another class in fonts with
a code page of East Asia. Combining marks, and scripts other than Arabic
that need an engine of their own, are not supported. Dashes and
some spaces have rules of their own, as ``DASHES``, ``UNBROKEN`` and ``WIDE``
say. Where a line would end inside a word of Thai or Lao (``by_dictionary``),
it can end after any word that ICU's dictionaries find, though Uniscribe's may
find others. The widths are whole numbers in any unit. Where they depend on
the characters around, as with kerning, GDI+ measures a little more than what
fits, and what it measures is what counts.
"""

import re
from bisect import bisect_right
from collections.abc import Callable, Container, Iterable, Iterator, Sequence
from dataclasses import dataclass
from functools import cached_property, lru_cache
from itertools import accumulate

from . import east_asia
from .dictionary_breaks import word_breaks

# In the tables regular expressions stand for sets of characters.
# Those that need no engine for their script, also on a single line.
SIMPLE = re.compile(
    "[\u000c\u0020-~\u00a0-\u00ac\u00ae-\u02e4\u02ea-\u02ff\u0363-\u0482\u048a-\u058f\u10a0-\u10ff\u1680-\u16ff"
    "\u1e00-\u200a\u2010-\u2028\u202f-\u2069\u2070-\u20a9\u20ab-\u20cf\u2100-\u24e9\u24eb-\u2aff\ufb00-\ufb1c"
    "\uff10-\uff19\ufff0-\ufff8\ufffc\ufffd]*"
)
# Letters, digits and signs that are read from right to left.
_HEBREW = "\u05be\u05c0\u05c3\u05c5-\u05ff\ufb1d\ufb1f-\ufb28\ufb2a-\ufb4f"
_ARABIC = "\u0600-\u060b\u060e\u060f\u0616-\u064a\u0659-\u0669\u066b-\u066f\u0671-\u06d5\u06dd\u06e5\u06e6\u06ee-\u06ff"
# These are Latin to GDI+, which only draws them.
_ARABIC_FORMS = "\ufb50-\ufd3d\ufd40-\ufdcf\ufdf0-\ufdff\ufe70-\ufefe"
_SYRIAC = "\u0700-\u070e\u0710\u0712-\u072f\u074b-\u074f"
# GDI+ has no script of its own for N'Ko, whose letters are Latin to it and go from left to right.
_NKO = "\u07c0-\u07fa"
# Thaana's letters, and its vowel signs.
_THAANA, _THAANA_MARKS = "\u0780-\u07a5\u07b1-\u07bf", "\u07a6-\u07b0"
# GDI+ looks for the directions of text only with these, or from the right. It does not with Thaana.
RIGHT_TO_LEFT = re.compile(f"[{_HEBREW}{_ARABIC}{_ARABIC_FORMS}{_SYRIAC}]")
# Letters, digits and signs of Thai and Lao, and their vowels and tone marks above and below.
_THAI, _THAI_MARKS = "\u0e00-\u0e30\u0e32\u0e33\u0e3f-\u0e46\u0e4f-\u0e7f", "\u0e31\u0e34-\u0e3e\u0e47-\u0e4e"
_LAO = "\u0e80-\u0eb0\u0eb2\u0eb3\u0ebd-\u0ec7\u0ed0-\u0eff"
_LAO_MARKS = "\u0eb1\u0eb4-\u0ebc\u0ec8-\u0ecf"
# Letters and signs of Devanagari, Bengali, Tamil and Malayalam, and their vowel signs, virama and other marks.
_DEVANAGARI = (
    "\u0904-\u0939\u093d\u0950\u0958-\u0961\u0964-\u097f\u0980\u0984-\u09bb\u09bd\u09ce-\u09d0\u09d8-\u09e1"
    "\u09e4-\u09ff\u0b80\u0b84-\u0bbb\u0bbd\u0bce-\u0bd0\u0bd8-\u0be1\u0be4-\u0bff\u0d00\u0d04-\u0d3b\u0d3d"
    "\u0d4e-\u0d50\u0d58-\u0d61\u0d64-\u0d7f"
)
_DEVANAGARI_MARKS = (
    "\u0900-\u0903\u093a-\u093c\u093e-\u094f\u0951-\u0957\u0962\u0963\u0981-\u0983\u09bc\u09be-\u09cd\u09d1-\u09d7"
    "\u09e2\u09e3\u0b81-\u0b83\u0bbc\u0bbe-\u0bcd\u0bd1-\u0bd7\u0be2\u0be3\u0d01-\u0d03\u0d3c\u0d3e-\u0d4d"
    "\u0d51-\u0d57\u0d62\u0d63"
)
# The same for Gurmukhi, Gujarati, Oriya, Telugu and Kannada.
_MORE_INDIC = (
    "\u0a00\u0a04-\u0a3b\u0a3d\u0a4e-\u0a50\u0a58-\u0a61\u0a64-\u0a6f\u0a72-\u0a7f"
    "\u0a80\u0a84-\u0abb\u0abd\u0ace-\u0ad0\u0ad8-\u0ae1\u0ae4-\u0aef\u0af0-\u0aff"
    "\u0b00\u0b04-\u0b3b\u0b3d\u0b4e-\u0b50\u0b58-\u0b61\u0b64-\u0b6f\u0b70-\u0b7f"
    "\u0c00\u0c04-\u0c3b\u0c3d\u0c4e-\u0c50\u0c58-\u0c61\u0c64-\u0c6f\u0c70-\u0c7f"
    "\u0c80\u0c84-\u0cbb\u0cbd\u0cce-\u0cd0\u0cd8-\u0ce1\u0ce4-\u0cef\u0cf0-\u0cff"
)
_MORE_INDIC_MARKS = (
    "\u0a01-\u0a03\u0a3c\u0a3e-\u0a4d\u0a51-\u0a57\u0a62\u0a63"
    "\u0a81-\u0a83\u0abc\u0abe-\u0acd\u0ad1-\u0ad7\u0ae2\u0ae3"
    "\u0b01-\u0b03\u0b3c\u0b3e-\u0b4d\u0b51-\u0b57\u0b62\u0b63"
    "\u0c01-\u0c03\u0c3c\u0c3e-\u0c4d\u0c51-\u0c57\u0c62\u0c63"
    "\u0c81-\u0c83\u0cbc\u0cbe-\u0ccd\u0cd1-\u0cd7\u0ce2\u0ce3"
    "\u0a70\u0a71"
)
# Marks of any script, and those that begin a run where the text before is of another one than theirs.
_MARKS = "\u0300-\u0362\u20d0-\u20ff\ufe20-\ufe2f"
_OWN_MARKS = (
    "\u0483-\u0489\u0590-\u05bd\u05bf\u05c1\u05c2\u05c4\ufb1e"
    "\u0610-\u0615\u064b-\u0658\u0670\u06d6-\u06dc\u06de-\u06e4\u06e7\u06e8\u06ea-\u06ed\u0711\u0730-\u074a"
    f"{_THAI_MARKS}{_LAO_MARKS}"
    f"{_DEVANAGARI_MARKS}{_MORE_INDIC_MARKS}{_THAANA_MARKS}"
)
# Formatting characters with a run of their own, and those that join the one before them.
_FORMATTING, _JOINERS = "\u200e\u200f\u202a-\u202e\u206a-\u206f", "\u200b-\u200d\ufeff"
# Sinhala, Tibetan, Mongolian, Khmer and Myanmar, whose engines shape clusters, and their marks and signs.
_UNIVERSAL = "\u0d80-\u0dff\u0f00-\u0fff\u1000-\u109f\u1780-\u17ff\u1800-\u18af"
_UNIVERSAL_MARKS = "\u102c-\u103f\u1056-\u1059\u17b4-\u17d3\u0dca\u0dcf-\u0ddf\u0df2\u0df3\u0f0c\u0f18\u0f19\u0f35\u0f37\u0f39\u0f3e\u0f3f\u0f71-\u0fbd\u0fc0-\u0fc3\u0fc6\u18a9"
# Blocks that GDI+ has no classes for. It takes their characters for Latin letters, and DirectWrite shapes them so.
_UNKNOWN = (
    "\u07c0-\u08ff\u1380-\u139f\u1700-\u177f\u18b0-\u1dff\u2b00-\u2e7f\u31c0-\u31ef\ua500-\uabff\ufe00-\ufe1f"
    "\uff00\uff5f\uff60\uffdd-\uffdf\uffe7\uffef"
)
# The halves of characters beyond U+FFFF, which strings have as code units of UTF-16, as GDI+ does.
SURROGATES, LOW_SURROGATES = "\ud800-\udfff", "\udc00-\udfff"
# The same without form feeds and spaces for ideographs, but with these, and with text from right to left.
# The Arabic letters from U+0750 on go from left to right, as GDI+ is older than they are.
SUPPORTED = re.compile(
    "[\u0001-\u0008\u000b\u000c\u000e-\u001f\u0020-~\u007f-\u009f\u00ad\u2028\u2029\u00a0-\u00ac\u00ae-\u02e4\u02ea-\u02ff\u0363-\u0482\u048a-\u058f\u10a0-\u10ff\u1680-\u16ff"
    "\u1e00-\u200a\u2010-\u2027\u202f-\u2069\u2070-\u20cf\u2100-\u24e9\u24eb-\u2aff\ufb00-\ufb1c\ufb29"
    f"\uff10-\uff19\ufff0-\ufff8\ufffc\ufffd{_HEBREW}{_ARABIC}{_ARABIC_FORMS}"
    f"\u060c\u060d\u066a\u06e9\ufd3e\ufd3f\u0750-\u077f{_SYRIAC}\u070f{_NKO}{_MARKS}{_OWN_MARKS}{_FORMATTING}{_JOINERS}{_UNKNOWN}{_UNIVERSAL}{_THAI}{_LAO}{_DEVANAGARI}{_MORE_INDIC}\u1200-\u137f\u13a0-\u13ff\u1400-\u167f{_THAANA}{_THAANA_MARKS}"
    f"{''.join(east_asia.SCRIPTS.values())}\ue000-\uf8ff\ufff9-\ufffb\u0000\ufdd0-\ufdef\ufffe\u02e5-\u02e9\u24ea{SURROGATES}]*"
)
# A line can always end after these, never beside those, and the last ones are blanks for the end of a line.
DASHES, UNBROKEN, WIDE = "\u2013\u2014", "\u00a0\u2011\ufeff", "\u2002\u2003\u2009\u3000"
# Each of them, or several of the same, is shaped and placed by itself.
SPECIAL = re.compile("|".join(f"{character}+" for character in DASHES + UNBROKEN + WIDE) + "|[\u200c\u200d]")
BLANKS = " " + WIDE
# GDI+'s numbers for scripts, and two of runs that are not its own.
LATIN, HEBREW, ARABIC, SYRIAC, CONTROL, BRACKETS, NUMBER = 1, 6, 7, 8, 44, 65, 66
DEVANAGARI, BENGALI, GURMUKHI, GUJARATI, ORIYA, TAMIL, TELUGU, KANNADA, MALAYALAM = range(10, 19)
THAI, LAO = 20, 21
ETHIOPIC, CHEROKEE, CANADIAN = 25, 26, 27
THAANA = 9
INDIC = dict(
    zip(
        range(DEVANAGARI, MALAYALAM + 1),
        ("dev2", "bng2", "gur2", "gjr2", "ory2", "tml2", "tel2", "knd2", "mlm2"),
        strict=True,
    )
)
PRIVATE = 42  # Characters for private use.
SURROGATE = 43  # Either half of a character beyond U+FFFF, whatever its script. It has no OpenType script.
SCRIPTS = {
    script: re.compile(f"[{characters}]")
    for script, characters in {
        3: "\u0370-\u0390\u03a2\u03aa-\u03b0\u03c2\u03ca-\u03ff\u1f00-\u1fff",
        4: "\u0400\u0402-\u040f\u0450\u0452-\u052f",
        5: "\u0530-\u0588\u058a-\u058f\ufb13-\ufb1c",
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
        24: "\u10a0-\u10ff",
        28: "\u1681-\u169f",
        29: "\u16a0-\u16ff",
        32: "\u2800-\u28ff",
        PRIVATE: "\ue000-\uf8ff",
        SURROGATE: SURROGATES,
        19: "\u0d80-\u0dff",
        23: "\u1000-\u109f",
        30: "\u1780-\u17da\u17dc-\u17ff",
        22: "\u0f00-\u0f39\u0f3e-\u0fff",
        31: "\u1810-\u18af",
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
    for characters in (_MARKS, _OWN_MARKS + east_asia.MARKS, "\t\r\n" + _FORMATTING, _JOINERS + "\uffff")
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
_DIGITS = "0-9\u00b2\u00b3\u00b9\u06f0-\u06f9\u2070\u2074-\u2079\u2080-\u2089\u2460-\u249b\u24ea\uff10-\uff19"
_SIGNS = (
    "#-%+\\-\u00a2-\u00a5\u00b0\u00b1\u066a\u2030-\u2034\u207a\u207b\u208a\u208b\u20a0-\u20b1\u212e\u2212\u2213\ufb29"
    "\ufe5f\ufe62\ufe63\ufe69\ufe6a\uff03-\uff05\uff0b\uff0d\uffe0\uffe1\uffe5\uffe6"
)
_SIGN = re.compile(f"[{_SIGNS}]")
_SEPARATORS = ",.:\u00a0\u060c\ufe50\ufe52\ufe55\uff0c\uff0e\uff1a"
NUMBERS = re.compile(f"[{_SIGNS}]*[{_DIGITS}](?:[{_DIGITS}{_SIGNS}]|[{_SEPARATORS}](?=[{_DIGITS}]))*")
ANY, OPENING, ORDINARY, BLANK = 0, 1, 11, 21  # ``ANY`` is the class of everything where lines can end at any character.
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
        20: LOW_SURROGATES + "\u0300-\u035f\u0363-\u036f\u20d0-\u20ff\ufe20-\ufe2f" + _OWN_MARKS + _UNIVERSAL_MARKS,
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
HIDDEN = "\uffff"  # What GDI+ puts in the place of a hotkey's ampersand. It has no width.


def directly(before: int, after: int) -> bool:
    """Whether a line can end between two classes that follow each other."""
    return PAIRS[before][after] in "04"


def across(before: int, after: int) -> bool:
    """Whether a line can end between two classes with blanks between them."""
    return PAIRS[before][after] != "1"


def code_units(text: str) -> str:
    """The text with each character beyond U+FFFF as its two surrogates, which GDI+ counts as two characters."""
    if not text or max(text) <= "\uffff":
        return text
    return "".join(map(chr, memoryview(text.encode("utf-16-le", "surrogatepass")).cast("H")))


def paired(text: str, at: int) -> str:
    """The character beyond U+FFFF whose surrogates begin at ``at``, or nothing."""
    if "\ud800" <= text[at] <= "\udbff" and at + 1 < len(text) and "\udc00" <= text[at + 1] <= "\udfff":
        return chr(0x10000 + (ord(text[at]) - 0xD800 << 10) + ord(text[at + 1]) - 0xDC00)
    return ""


@lru_cache(4096)
def script(character: str) -> tuple[int, bool]:
    """The number GDI+ has for a character's script, and whether the character stays in runs of other scripts."""
    number = next((number for number, characters in SCRIPTS.items() if characters.match(character)), LATIN)
    return number, bool(NEUTRAL.match(character))


@lru_cache(4096)
def line_class(character: str, wide: bool = False) -> int:
    """The class of a character, which is another one for some with ``wide``, in fonts of East Asia."""
    if wide:
        for number, characters in _WIDE_CLASSES.items():
            if characters.match(character):
                return number
    return next((number for number, characters in CLASSES.items() if characters.match(character)), ORDINARY)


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
            start += bool(PAIRED.match(text[start - 1]) or (last == start - 1 and text[last] in _SEPARATORS))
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
            if current != number:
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


# Consonants of Thai and Lao. GDI+ breaks words of them with Uniscribe's dictionary, and ``Paragraphs`` with ICU's.
_SYLLABLES = re.compile("[\u0e01-\u0e2e\u0e81-\u0eae\u0edc-\u0edf]")


def by_dictionary(text: str, end: int) -> bool:
    """Whether a dictionary could have broken a line that ends at ``end`` in another place.

    That is so inside a word of Thai or Lao, and before one of more than one
    consonant, which it could have split to fill the line.
    """
    after = end
    while after < len(text) and text[after] == " ":
        after += 1
    word_end = text.find(" ", after)
    following = text[after : len(text) if word_end < 0 else word_end]
    if end and text[end - 1] != " " and end < len(text) and text[end] != " ":
        start = text.rfind(" ", 0, end) + 1
        return bool(_SYLLABLES.search(text, start, after + len(following)))
    return len(_SYLLABLES.findall(following)) > 1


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
