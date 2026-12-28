"""Runs in scripts that need shaping, laid out as Uniscribe's ScriptString functions do for the language pack.

GDI hands the language pack the whole run. It breaks the run into items by
bidirectional level (``bidi``) and script (``itemize``), with control
characters and characters the face cannot draw in items of their own. Each
item is shaped and placed whole:

* an item of a script in ``ENGINES`` through the face's OpenType layout
  (``shaping``, ``gdi_engines``), its glyphs advancing by their cached widths;
  Arabic punctuation read left to right is shaped reversed;
* any other item read right to left, digits of the Arabic scripts, marks on
  other letters and, in a face with an OpenType ``latn`` script, every item by
  cached widths too, mapped along the run to whole device pixels and back.
  Arabic presentation forms are such items, drawn as they stand;
* any other item read left to right by GDI's own extents, break extra included; its
  width is the extent GDI gives the whole text, which a transform can make
  differ from the last partial one.

A cached width is the sum of a glyph's single-precision ABC widths in
logical units, truncated. Marks, joiners and other formatting characters
have none, though explicit advances space them. Uniscribe keeps a
font's widths for as long as the process lives and for every DC where its
text metrics and the page extents agree, so a file that draws one size of a
font under several world transforms takes there the widths of whichever came
first, perhaps in another file. So it does with the scale of the places that
the font's rules give, by the size in pixels. Here each transform has its own.

An item the face cannot draw falls back to Microsoft Sans Serif, scaled so
that neither its ascent nor its descent falls short of the face's: the same
ratio that brings either to the face's, the smaller one, at least three
quarters, and only when it differs from one by more than about a fortieth.
A face without OpenType Arabic layout, or without all ten digits of an
Arabic script, cannot draw its items. Nor can one with rules for Latin and
without all ten ordinary digits draw an item of those. One without what a
script takes (``lacks_layout``), or without all ten of a script's digits
(``_ALL_TEN``), draws its own here and reports that Windows takes another of
its fonts. Symbols and characters beyond U+FFFF that the face lacks are drawn
with the font that Windows has for them.

Explicit advances fit each item to its characters' (``uniscribe``). A run that
takes one call of GDI is drawn under the run's own alignment. Otherwise the
language pack draws a space as wide as the run where the background is opaque,
then each item transparently. It measures the run's end vector as the current
position that space leaves from the logical origin, rounded to logical units,
and draws each item left aligned from the run's start by MulDiv(offset, end,
width), where offset is the advance of the items before it and width the run's.
Neighbouring items drawn by glyph index that are not Arabic, nor control
characters the face lacks, go to GDI in one call if they are read in the order
in which they stand (``_calls``). There one decides for others whether a glyph
lies at the start of its cell or, read right to left, at the end
(``_join_generic``). Right alignment starts the run its end before the
reference point and centring half of it, truncated.

Every glyph goes to GDI by index with explicit steps, so any transform the
text of an ordinary run follows serves here too.
"""

import math
import unicodedata
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import replace
from enum import Enum
from fractions import Fraction
from functools import cache, cached_property, lru_cache
from itertools import accumulate, groupby, pairwise
from operator import add, itemgetter, sub
from typing import NamedTuple

from .bidi import VARIATIONS, combining, level_runs, mirrored, zero_width
from .bidi_classes import KINDS, LATIN, Shape, Trait, kind_of
from .bitmap_font import is_control
from .budget import charge_bitmap_work
from .characters import CIRCLE, GRAPHEME_JOINER, JOINERS, VARIATION_SELECTORS, WORD_JOINER, ZERO_WIDTH_SPACE
from .constants import ETO_OPAQUE, GM_ADVANCED, TA_BASELINE
from .joining import joining_type
from .mapping import rounded
from .numeric import float32, mul_div
from .objects import GlyphIndices, UnicodeText
from .opentype import MARK
from .shaping import attaches, circled, clusters, joining_forms, marked_letters, syriac_forms, uncircled
from .text import LANGUAGE_PACK_FACE, SYMBOL_FACE, SYMBOLIC
from .text_encoding import blank_control, private_use
from .text_layout import TextAlignment, TextLayout, carried_space
from .uniscribe import BLANK, CHARACTER, Item, Kashida, glyph_output, insert_kashidas, space_item

# What it takes to lay out an item besides its characters, in units of ``charge_bitmap_work``. A byte
# of a file allows more, so that no file is refused for the text it holds.
ITEM_WORK = 60_000
BASELINE = TextAlignment(vertical=TA_BASELINE)
FALLBACK_FACE = LANGUAGE_PACK_FACE
HANGUL_FACE = "Malgun Gothic"  # What Windows draws Hangul with in a font without it.
ARABIC_CHARSET = 178
# The fonts that Windows draws symbols and characters beyond U+FFFF with in one without them: the first that has it.
_BEYOND = (
    "Segoe UI Emoji",
    "Segoe UI Historic",
    "Segoe UI Symbol",
    "Ebrima",
    "Gadugi",
    "Nirmala UI",
    "SimSun-ExtB",
    "SimSun-ExtG",
)
# The signs that Windows draws in its own fonts for them even where a font has them, unless that has western letters.
# Others beside them, such as the arrow up and down, stay with the font.
_TAKEN_RANGES = (
    "2015 2020-2021 203B 2044 207A-207B 208A-208B 2121 2139 2190-2193 21D2 21D4 2200 2207 2212 221E 2225 2227-222A "
    "2234-2235 2261 22A5 2312 231A-231B 2328-232A 23CF 23E9-23F3 23F8-23FA 2460-2487 24EA-2503 250C 250F-2510 "
    "2513-2514 2517-2518 251B-251D 2520 2523-2525 2528 252B-252C 252F-2530 2533-2534 2537-2538 253B-253C 253F 2542 "
    "254B 25A0-25A1 25B2-25B3 25BC-25BD 25C6-25C7 25CB 25CE-25CF 25EF 25FD-25FE 2600-2615 2618-261B 261D 261F-263A "
    "263D-2660 2663 2665-2666 2668 266A 266D 266F 267B 267E-267F 268A-268F 2692-2697 2699 269B-269C 26A0-26A1 26A7 "
    "26AA-26AB 26B0-26B1 26BD-26BE 26C4-26C5 26C8-26CC 26CE-26CF 26D1-26D7 26DA-26DB 26DD-26DE 26E3 26E8-26FD "
    "2701-275A 2761 2763-2767 2776-27BF 2B1B-2B1C 2B50 2B55-2B59 1F000-1F0BE 1F0C1-1F0DF 1F100-1F10A 1F110-1F12E "
    "1F130-1F169 1F170-1F19A 1F1E6-1F64F 1F680-1F8B1 1F900-1FA7A 1FA80-1FA88 1FA90-1FABD 1FABF-1FAC5 1FACE-1FADB "
    "1FAE0-1FAE8 1FAF0-1FAF8"
)
_TAKEN_SIGNS = frozenset(
    chr(code)
    for first, _, last in (part.partition("-") for part in _TAKEN_RANGES.split())
    for code in range(int(first, 16), int(last or first, 16) + 1)
)
_WITH_EMOJI = frozenset(("segoe ui emoji", "segoe ui symbol"))
# The categories of arrows and symbols. Those before the arrows go as letters do.
_SIGNS = frozenset(("So", "Sm"))
_FIRST_SIGN = "\u2190"
# The spaces of a width of their own that stay with a font without them.
_WIDE_SPACES = frozenset(map(chr, range(0x2000, 0x200B)))
_ORDINARY_DIGITS = range(ord("0"), ord("9") + 1)
# The letters that a font needs both of, or Windows draws a script in another, unless it has substitutions for Thai.
_BOTH_LETTERS = {"THAI": (0xE01, 0xE02), "HEBREW": (0x5D0, 0x5D1)}
# The scripts that any layout in a font is enough for, even one that does nothing.
_ANY_LAYOUT = frozenset(("SINHALA", "TIBETAN", "MONGOLIAN", "PHAGS-PA"))
# The scripts items are told apart by; others go by their Unicode names.
ARABIC, SYRIAC, NUMBER, NEUTRAL, COMMON = "ARABIC", "SYRIAC", "number", "neutral", "common"
# Punctuation, signs and Latin letters of the width of an ideograph, which are items apart from the letters beside them.
EASTERN_SIGN = "eastern sign"
# Signs of no script, and small and wide digits: items apart from any letters.
SIGN, RAISED = "sign", "raised DIGITS"
KANA = "KANA"
# Old scripts, music, numerals and ideographs beyond the first 65,536 characters. Windows has one class for all of them,
# and the ideographs are apart here for the font that it takes where one lacks them.
ANCIENT, FAR_IDEOGRAPH = "ancient", "CJK beyond"
PLACEHOLDER = "dotted circle"
SUPPLEMENT = "Syriac supplement"
CONTROL, WESTERN = "control", "LATIN"
HANGUL, SINHALA, KHMER, MYANMAR, MANDAIC = "HANGUL", "SINHALA", "KHMER", "MYANMAR", "MANDAIC"
SARA_AM = "\u0e33\u0eb3"  # Of Thai and Lao.
_SARA_AM = frozenset(("THAI", "LAO"))  # The scripts that have it.
_DIGITS = {
    name: "".join(map(chr, range(zero, zero + 10))) for name, zero in (("arabic-indic", 0x660), ("extended", 0x6F0))
}
# The scripts of India, by their Unicode names, and what the newest layout of each is called.
_INDIAN = {
    "DEVANAGARI": "dev2",
    "BENGALI": "bng2",
    "GURMUKHI": "gur2",
    "GUJARATI": "gjr2",
    "ORIYA": "ory2",
    "TAMIL": "tml2",
    "TELUGU": "tel2",
    "KANNADA": "knd2",
    "MALAYALAM": "mlm2",
}
_OWN_DIGITS = " DIGITS"
# The blocks of characters that are all of one script, but for the digits of Khmer and a sign that goes with them.
_BLOCKS = {
    KHMER: ((0x1780, 0x17DE), (0x17F0, 0x17FA), (0x19E0, 0x1A00)),
    MYANMAR: ((0x1000, 0x10A0), (0xA9E0, 0xA9FF), (0xAA60, 0xAA80)),
}
# Those beyond the first 65,536 characters whose names don't say what they are items of.
_FAR_BLOCKS = (
    (0x10000, 0x1018B, ANCIENT),
    (0x10190, 0x101A0, ANCIENT),
    (0x101D0, 0x102E0, ANCIENT),
    (0x102E1, 0x10300, RAISED),
    (0x10380, 0x103E0, ANCIENT),
    (0x10450, 0x10480, ANCIENT),
    (0x10800, 0x10840, ANCIENT),
    (0x10900, 0x10940, ANCIENT),
    (0x10B00, 0x10B40, "AVESTAN"),
    (0x12000, 0x12550, ANCIENT),
    (0x16800, 0x16A40, ANCIENT),
    (0x16F00, 0x16FA0, ANCIENT),
    (0x16FE2, 0x16FE4, "CJK"),
    (0x1D000, 0x1D1DE, ANCIENT),
    (0x1D200, 0x1D250, ANCIENT),
    (0x1D300, 0x1D372, ANCIENT),
    (0x1D800, 0x1DAB0, "SIGNWRITING"),
    (0x1EC70, 0x1EF00, ARABIC),
    (0x20000, 0x32400, FAR_IDEOGRAPH),
)
# Signs that count as western: the hyphen that doesn't break, small letters, currencies, fractions, and newer ones.
_WESTERN_RANGES = (
    (0x2011, 0x2012),
    (0x2090, 0x20AA),
    (0x20AC, 0x20D0),
    (0x2150, 0x2190),
    (0x1F0E0, 0x1F100),
    (0x1F19B, 0x1F1AE),
    (0x1F650, 0x1F680),
)
# The first words of names that take a second to say which script it is.
_SHARED_WORDS = frozenset(("OLD", "INSCRIPTIONAL", "MEROITIC"))
# The only scripts beyond the first 65,536 characters whose digits are apart from the letters.
_FAR_DIGITS_APART = frozenset(("OSMANYA", "AHOM"))
# The scripts that ``gdi_universal`` shapes: what fonts call each, and its blocks.
_UNIVERSAL = {
    "NKO": ("nko ", (0x7C0, 0x800)),
    MANDAIC: ("mand", (0x840, 0x860)),
    "TIBETAN": ("tibt", (0xF00, 0x1000)),
    "TAGALOG": ("tglg", (0x1700, 0x1720)),
    "HANUNOO": ("hano", (0x1720, 0x1740)),
    "BUHID": ("buhd", (0x1740, 0x1760)),
    "TAGBANWA": ("tagb", (0x1760, 0x1780)),
    "MONGOLIAN": ("mong", (0x1800, 0x18B0), (0x11660, 0x11680)),
    "LIMBU": ("limb", (0x1900, 0x1950)),
    "TAI LE": ("tale", (0x1950, 0x1980)),
    "BUGINESE": ("bugi", (0x1A00, 0x1A20)),
    "TAI THAM": ("lana", (0x1A20, 0x1AB0)),
    "BALINESE": ("bali", (0x1B00, 0x1B80)),
    "SUNDANESE": ("sund", (0x1B80, 0x1BC0), (0x1CC0, 0x1CD0)),
    "BATAK": ("batk", (0x1BC0, 0x1C00)),
    "LEPCHA": ("lepc", (0x1C00, 0x1C50)),
    "TIFINAGH": ("tfng", (0x2D30, 0x2D80)),
    "SYLOTI NAGRI": ("sylo", (0xA800, 0xA830)),
    "PHAGS-PA": ("phag", (0xA840, 0xA880)),
    "SAURASHTRA": ("saur", (0xA880, 0xA8E0)),
    "KAYAH LI": ("kali", (0xA900, 0xA930)),
    "REJANG": ("rjng", (0xA930, 0xA960)),
    "JAVANESE": ("java", (0xA980, 0xA9E0)),
    "CHAM": ("cham", (0xAA00, 0xAA60)),
    "TAI VIET": ("tavt", (0xAA80, 0xAAE0)),
    "MEETEI MAYEK": ("mtei", (0xAAE0, 0xAB00), (0xABC0, 0xAC00)),
    "KHAROSHTHI": ("khar", (0x10A00, 0x10A60)),
    "BRAHMI": ("brah", (0x11000, 0x11080)),
    "CHAKMA": ("cakm", (0x11100, 0x11150)),
    "GRANTHA": ("gran", (0x11300, 0x11380)),
    "NEWA": ("newa", (0x11400, 0x11480)),
    "ADLAM": ("adlm", (0x1E900, 0x1E960)),
}
# The script of the sixteen characters that begin with the same digits.
_BY_ROW = {
    row: name
    for name, (_, *blocks) in _UNIVERSAL.items()
    for start, end in blocks
    for row in range(start >> 4, end >> 4)
}
# Those whose digits are apart from the letters, and characters of two blocks that count as western.
_DIGITS_APART = {
    script + _OWN_DIGITS: zero
    for script, zero in (
        ("MONGOLIAN", 0x1810),
        ("LIMBU", 0x1946),
        ("SUNDANESE", 0x1BB0),
        ("LEPCHA", 0x1C40),
        ("SAURASHTRA", 0xA8D0),
        ("KAYAH LI", 0xA900),
    )
}
# The digits that Windows takes from another font unless a font has all ten, by the first of them. It takes only those
# that are missing for Sinhala, Tibetan, Myanmar, N'Ko and Balinese.
_ALL_TEN = {zero: script for script, zero in _DIGITS_APART.items()} | {
    zero: script + _OWN_DIGITS
    for script, zero in (
        *zip(_INDIAN, range(0x966, 0xDE6, 0x80), strict=True),
        ("THAI", 0xE50),
        ("LAO", 0xED0),
        (KHMER, 0x17E0),
    )
}
_WESTERN_SIGNS = "\ua92e\ua9cf"
# Soft hyphens and isolates, which are signs of Latin too.
_WESTERN_FORMATS = "\xad\u2066\u2067\u2068\u2069"
# Money of Bengal, Gujarat, Thailand, Israel and Vietnam, whose signs are apart from all others.
_APART_SIGNS = "\u09fb\u0af1\u0e3f\u20aa\u20ab"
_KHMER_DIGITS = "\u17d3\u17e0\u17e1\u17e2\u17e3\u17e4\u17e5\u17e6\u17e7\u17e8\u17e9"
IDEOGRAPHIC = "IDEOGRAPHIC"
# Hangul with a mark of others, which Windows does not shape, but draws as it does kana, where a font lacks some of it.
ACCENTED_HANGUL = "accented Hangul"
# Where a mark after a letter doesn't make an item one that needs layout.
_WITH_LOOSE_MARKS = frozenset((WESTERN, "CJK", FAR_IDEOGRAPH, KANA, "BOPOMOFO", IDEOGRAPHIC, ACCENTED_HANGUL))
_EASTERN = _WITH_LOOSE_MARKS - {WESTERN}
# The marks for voice and for tone of East Asia, which have no width whatever the font says.
_EASTERN_MARKS = frozenset("\u302a\u302b\u302c\u302d\u302e\u302f\u3099\u309a")
_TONES_OF_HANGUL = "\u302e\u302f"
_WITH_FEW_MARKS = frozenset((WESTERN, "CYRILLIC", KANA, IDEOGRAPHIC))
# The scripts of which a letter with a mark makes an item of its own, shaped as if it were Latin.
_MARKED_APART = frozenset(("GREEK", "CYRILLIC", "ARMENIAN", "GEORGIAN"))
_WITH_VARIATIONS = frozenset((SINHALA, KHMER, MYANMAR, HANGUL, PLACEHOLDER, SIGN, *_UNIVERSAL))
_WITH_DANDAS = frozenset((*_INDIAN, "LIMBU", "SYLOTI NAGRI", "MEETEI MAYEK", "GRANTHA"))
_DANDAS, _CARRIERS = "\u0964\u0965", " " + CIRCLE
_CARRIED = VARIATION_SELECTORS.union(JOINERS)


def _script_of_mark(character):
    """The script of a combining mark that no script has for itself: most go with letters of all scripts."""
    if character in "\u3099\u309a":
        return KANA
    if character == "\ufe2e":
        return "CYRILLIC"
    kind = KINDS[kind_of(ord(character))]
    return COMMON if kind.shape == Shape.MARK and kind.direction == "ON" else WESTERN


def _presentation_form(character):
    return 0xFB50 <= ord(character) < 0xFE00 or 0xFE70 <= ord(character) < 0xFEFF


def _supplement(character):
    return "\u0860" <= character < "\u0870"


@lru_cache(4096)
def _script(character):
    """The script Uniscribe itemizes a character by. The digits of India and of Khmer are apart from the letters."""
    code, category = ord(character), unicodedata.category(character)
    for name, digits in _DIGITS.items():
        if character in digits:
            return name
    if code >= 0x10000:
        for start, end, name in _FAR_BLOCKS:
            if start <= code < end:
                return name
    if unicodedata.bidirectional(character) == "AN" and not 0x10D30 <= code < 0x10D40:
        return "arabic-indic"
    if 0x700 <= code < 0x750:
        return SYRIAC
    if 0x600 <= code < 0x780 or 0x870 <= code < 0x900:
        return ARABIC
    if _supplement(character):
        # Uniscribe doesn't join these letters of Syriac, to each other or to those beside them.
        return SUPPLEMENT
    if _presentation_form(character):
        # Uniscribe draws these as they stand, like western letters. Only the signs among them are of the script.
        return WESTERN if category[0] == "L" or category == "Sc" else ARABIC
    if character == CIRCLE:
        return PLACEHOLDER
    if character in _KHMER_DIGITS:
        return KHMER + _OWN_DIGITS
    for name, blocks in _BLOCKS.items():
        if any(start <= code < end for start, end in blocks):
            return name
    if script := _BY_ROW.get(code >> 4):
        if character in _WESTERN_SIGNS:
            return WESTERN
        digits = script + _OWN_DIGITS
        return digits if category == "Nd" and digits in _DIGITS_APART else script
    if category == "Cc":
        return CONTROL
    if _is_eastern_sign(code, category):
        return EASTERN_SIGN
    if "0" <= character <= "9":
        return NUMBER
    if category[0] in "LNPS" and code > 0xA0:
        return _script_by_name(character, code, category)
    if category[0] == "M":
        name = _named_script(unicodedata.name(character, "LATIN"))
        return name if name != "COMBINING" else _script_of_mark(character)
    return WESTERN if "A" <= character <= "Z" or "a" <= character <= "z" or character in _WESTERN_FORMATS else NEUTRAL


def _script_by_name(character, code, category):
    """The script of a letter, sign or digit beyond ASCII. Signs of no script are one of their own, or are Latin."""
    kind, *letter = unicodedata.decomposition(character).split()[:2] or ("",)
    raised = kind in ("<super>", "<sub>")
    if category in ("Nd", "No") and (raised or kind == "<wide>"):
        return RAISED
    if code < 0x2B0 and category[0] != "L" or code < 0xC0 or 0x2B0 <= code < 0x370 and not raised:
        return WESTERN
    if character in _APART_SIGNS:
        return unicodedata.name(character)
    if 0x2800 <= code < 0x2900:
        return "BRAILLE"
    if 0x2010 <= code < 0x2B5A or 0x1F000 <= code < 0x1FB00:
        return WESTERN if any(start <= code < end for start, end in _WESTERN_RANGES) else SIGN
    if category == "Lm" and raised:
        return _script(chr(int(letter[0], 16)))
    if 0x370 <= code < 0x400 and kind and kind[0] != "<" and int(kind, 16) < 0x370:
        # The question mark and the raised dot of Greek, which stand for signs of all scripts.
        return WESTERN
    name = unicodedata.name(character, "")
    script = _named_script(name)
    if "KATAKANA" in name or " KANA " in name or script in ("HIRAGANA", "HENTAIGANA") or 0x3300 <= code < 0x3358:
        return KANA
    if "HANGUL" in name or "KOREAN" in name:
        return HANGUL
    if script == "HANGZHOU" or 0x2E80 <= code < 0x2FE0 or code in (0x3005, 0x3007, 0x303B):
        return "CJK"
    if category[0] == "L" and script != "MODIFIER":
        return script or ("TANGUT" if 0x17000 <= code < 0x19000 else WESTERN)
    if category == "Nd" and (code < 0x10000 and script != SINHALA or script in _FAR_DIGITS_APART):
        return script + _OWN_DIGITS
    return script if script in _named_scripts() else WESTERN


def _named_script(name):
    """The words of a character's name that say which script it is of."""
    first, _, others = name.partition(" ")
    return f"{first} {others.partition(' ')[0]}" if first in _SHARED_WORDS else first


@cache
def _named_scripts():
    """What the names of letters begin with, which is a script outside the blocks of symbols."""
    blocks = range(0x370, 0x2000, 8), range(0x2C00, 0x3000, 8), range(0xA000, 0xAC00, 8), range(0x10000, 0x1F000, 8)
    names = (
        unicodedata.name(character, "") for block in blocks for character in map(chr, block) if character.isalpha()
    )
    return frozenset(map(_named_script, names)) - {"MODIFIER"}


def _is_eastern_sign(code, category):
    """Whether a character is a sign, or a Latin letter, as wide as an ideograph and of no script of East Asia."""
    if not 0x2FF0 <= code < 0x10000 or 0x3300 <= code < 0x3358 or 0xA000 <= code < 0xA4D0:
        return False
    # The hexagrams are wide since Unicode 16, and not yet in the tables of Python 3.12 and 3.13.
    wide = 0x4DC0 <= code < 0x4E00 or unicodedata.east_asian_width(chr(code)) in "FHW"
    if category in ("Lo", "Nd", "Nl") or not wide:
        return False
    name = unicodedata.name(chr(code), "")
    return (
        name.startswith("FULLWIDTH ")
        or category[0] in "NPSZ"
        and not any(script in name for script in ("KATAKANA", "HANGUL", "KOREAN"))
    )


def whole_characters(characters):
    """The characters of a text, each surrogate of one beyond U+FFFF as the whole character."""
    result = list(characters)
    if max(result, default="") < "\ud800":
        return result
    for index, (high, low) in enumerate(pairwise(result)):
        if "\ud800" <= high < "\udc00" <= low < "\ue000":
            result[index : index + 2] = [chr(0x10000 + (ord(high) - 0xD800 << 10) + ord(low) - 0xDC00)] * 2
    return result


def _scripts_along(characters):
    """The scripts of a text's characters. A danda is of the script of India before it, else Devanagari.

    A variation selector after a syllable is of the script of that, and a space or a dotted circle of the script of the
    sign that it carries, for Thai and Lao also over joiners. A circle that carries nothing is a sign like others. A
    grapheme joiner is of the script of India before it, whatever joiners stand between them.
    """
    characters = whole_characters(characters)
    scripts, latest, before = [], None, None
    for place, (character, following) in enumerate(zip(characters, (*characters[1:], ""), strict=True)):
        if character in _CARRIERS and following in JOINERS:
            places = range(place + 1, len(characters))
            beyond = next((characters[at] for at in places if characters[at] not in JOINERS), "")
            following = beyond if beyond and _script(beyond) in _SARA_AM else following
        carries = character in _CARRIERS and following and _is_mark(following)
        script = _script(following if carries else character)
        if carries and not (script in ENGINES and (ENGINES[script].syllables or script in _SARA_AM)):
            script = KANA if script == KANA and character == CIRCLE else _script(character)
        elif character == CIRCLE and not (following in _CARRIED or following and _is_any_mark(following)):
            script = SIGN
        if character in _DANDAS:
            script = latest if latest in _WITH_DANDAS else "DEVANAGARI"
        if (
            character in VARIATION_SELECTORS
            and scripts
            and (scripts[-1] in _WITH_VARIATIONS or scripts[-1] in PLAIN_ENGINES)
        ):
            script = scripts[-1]
        if character == GRAPHEME_JOINER and scripts and scripts[-1] in _UNIVERSAL:
            script = scripts[-1]
        if character == GRAPHEME_JOINER and before in _INDIAN:
            script = before
        if script not in (NEUTRAL, NUMBER):
            latest = script
        if character not in JOINERS:
            before = script
        scripts.append(script)
    return scripts


def has_complex(characters, face, spaced=False):
    """Whether a run is laid out here: one with letters that join, with marks, or that the layout of ``face`` changes.

    So is one with a character beyond U+FFFF, which is one glyph and may come from another font, and all Hangul in an
    outline face, by widths that no justification changes.

    Letters of the other scripts in ``ENGINES`` are drawn like any others without these. But explicit advances
    (``spaced``) don't part the letters of scripts with syllables in a face that Windows draws them with, and those of
    Thai fit them in a way of their own where the face has layout.
    """
    others, along = set(), _scripts_along(characters)
    for character, script in zip(whole_characters(characters), along, strict=True):
        engine = ENGINES.get(script)
        if script == HANGUL and face.outline:
            return True
        if script in _DIGITS or character > "\uffff" or _presentation_form(character) or (engine and engine.joins):
            return True
        if script == COMMON or (script == NUMBER and _lacks_ordinary_digits(face)):
            return True
        if character in _EASTERN_MARKS and (face.turned is not None or not face.cmap.get(ord(character))):
            return True
        if not face.outline and (zero_width(character) or character == WORD_JOINER):
            return True
        if engine:
            if _is_mark(character) or character in SARA_AM:
                return True
            others.add(script)
    ruled = face.outline and any(ENGINES[script].tag in face.substituted_scripts for script in others & _SARA_AM)
    if ZERO_WIDTH_SPACE in characters and (ruled or "THAI" in others):
        return True
    joined = any(joiner in characters for joiner in JOINERS)
    if ruled and (spaced or joined) or spaced and joined and "THAI" in others:
        # The last letter keeps its width in a narrower advance, and a joiner without rules has its own.
        return True
    syllables = [ENGINES[script] for script in others if ENGINES[script].syllables]
    if syllables and joined:
        return True
    plain = {_plain_engine(script, face, characters) for script in {*along} - ENGINES.keys()} if face.outline else ()
    if any(engine and engine.changes(face, characters) for engine in plain):
        return True
    laid_out = any(engine.shaper(face) for engine in syllables) or any(
        ENGINES[script].syllables and script != HANGUL and lacks_layout(script, face) is None for script in others
    )
    if spaced and (any(map(_is_jamo, characters)) or laid_out):
        return True
    # Beside Thai the letters of Hebrew lie at the near ends of their advances.
    ordered = others & _SARA_AM or any(_replaces(engine, face) for engine in (ENGINES["HEBREW"], WESTERN_ENGINE))
    if spaced and "HEBREW" in others and ordered:
        return True
    return any(ENGINES[script].changes(face, characters) for script in others)


def _replaces(engine, face):
    """Whether a face has substitutions for a script, and its engine uses the layout."""
    return engine.tag in face.substituted_scripts and engine.shaper(face) is not None


def _plain_engine(script, face, text):
    """What lays out an item of letters, digits or signs that need no layout, or None in a face without any for them.

    A layout without substitutions still places marks after a letter, but not in items of Latin or East Asia, and
    kerns signs of no script.
    """
    if script == CONTROL or script in _DIGITS:
        return None
    engine = PLAIN_ENGINES.get(script, WESTERN_ENGINE)
    marked = any(zero_width(one) or (_is_mark(one) and script not in _WITH_LOOSE_MARKS) for one in text[1:])
    used = engine.tag in face.substituted_scripts or marked or script == SIGN
    return engine if used and engine.shaper(face) else None


def lacking(characters, face):
    """What a face lacks, for which Windows takes letters or digits of a text from another, though it has them."""
    if not face.outline:
        return []
    along = zip(whole_characters(characters), _scripts_along(characters), strict=True)
    own = [(character, script) for character, script in along if ord(character) in face.cmap]
    # The digits of Myanmar need no layout, and those of Sinhala do, though they are items apart from the letters.
    scripts = dict.fromkeys(
        SINHALA if "\u0de6" <= character <= "\u0def" else script
        for character, script in own
        if script != MYANMAR or not character.isdecimal()
    )
    lacks = [lacks_layout(script, face) for script in scripts] + [
        _lacking_digits(character, face) for character, _ in own
    ]
    return [*dict.fromkeys(filter(None, lacks))]


def lacks_layout(script, face):
    """What a face lacks for Windows to draw the letters of a script in it, None if nothing."""
    engine = ENGINES.get(script)
    if script in _BOTH_LETTERS:
        ruled = script == "THAI" and engine.tag in face.substituted_scripts
        enough = ruled or all(map(face.cmap.get, _BOTH_LETTERS[script]))
    elif script in _ANY_LAYOUT:
        enough = engine.tag in face.layout_scripts
    elif script == "THAANA":
        enough = engine.tag in face.substituted_scripts and engine.tag in face.positioned_scripts
    elif script in _INDIAN:
        from .gdi_indic import has_forms

        enough = engine.shaper(face) is not None and has_forms(face, engine.tag)
    else:
        enough = not engine or engine.without != Without.OWN or engine.shaper(face) is not None
    return None if enough else f"no {script.title()} layout"


def _lacks_ordinary_digits(face):
    """Whether Windows takes items of ordinary digits from another font, as in one with rules for Latin without all."""
    return (
        face.outline
        and not all(map(face.cmap.get, _ORDINARY_DIGITS))
        and WESTERN_ENGINE.tag in face.substituted_scripts
    )


def _is_sign(character):
    return character >= _FIRST_SIGN and unicodedata.category(character) in _SIGNS


def takes_signs(characters, request, face, fonts):
    """Whether one of the fonts that Windows has for symbols is there and draws one of a text, not ``face``."""
    if not face.outline:
        return False
    families = {ord(one): _BEYOND[:3] for one in filter(_is_sign, characters) if ord(one) not in face.cmap}
    kept = {ord(one): taken for one in whole_characters(characters) if (taken := _sign_faces(one, face))}
    families |= kept
    found = {}
    for family in {family for some in families.values() for family in some}:
        found[family] = fonts.installed_face(family, replace(request, charset=1))
    if any(not any(found[family] for family in some) for some in kept.values()):
        fonts.report_unshaped(request, face, "signs without western letters")
    return any(found[family] and sign in found[family].cmap for sign, some in families.items() for family in some)


def _lacks(character, face):
    """Whether Windows looks for a character of no complex script in another font as ``face`` lacks it.

    One for private use, or a space of a width of its own, stays with the font.
    """
    return not (
        face.cmap.get(ord(character))
        or is_control(character)
        or private_use(ord(character))
        or character in _WIDE_SPACES
        or (joining_type(character) == "T" and character != "\xad")
        or zero_width(character)
        or character in VARIATIONS
    )


def lacks_letters(characters, face):
    """Whether the language pack looks through a text for what an outline ``face`` lacks, and there is something.

    It leaves the text of a font whose advances are whole pixels to GDI, which draws the font's glyph 0, but not one
    with a sign such as an arrow. In a font that substitutes Latin glyphs it also draws the wide spaces that the font
    lacks, as the ordinary one.
    """
    if not face.outline or face.symbol:
        return False
    if face.turned is not None:
        return any(_script(one) == HANGUL and _lacks(one, face) for one in whole_characters(characters))
    if (
        face.whole_advances
        and _TAKEN_SIGNS.isdisjoint(whole_characters(characters))
        and not any(_script(one) in _EASTERN and _lacks(one, face) for one in whole_characters(characters))
    ):
        return False
    spaces = _WIDE_SPACES if WESTERN_ENGINE.tag in face.substituted_scripts else ()
    return any(
        _lacks(one, face) or (one in spaces and not face.cmap.get(ord(one))) for one in whole_characters(characters)
    )


def takes_letters(characters, request, face, fonts):
    """Whether a text ``lacks_letters`` of which some come from another font, and not from a link of ``face``."""
    jamo = [ord(one) for one in characters if _is_jamo(one) and not face.cmap.get(ord(one))] if face.outline else ()
    if jamo and (
        fonts.installed_face(HANGUL_FACE, request) or fonts.covering_face(request, *jamo, tag=ENGINES[HANGUL].tag)
    ):
        return True  # They make syllables only together.
    if not lacks_letters(characters, face):
        return False
    lacked = {one for one in whole_characters(characters) if _lacks(one, face)}
    return not lacked or any(
        fonts.letter_fallback(request, face, ord(one), family)
        for one in lacked
        for family in ((HANGUL_FACE, FALLBACK_FACE) if _script(one) == HANGUL else (FALLBACK_FACE,))
    )


def _sign_faces(character, face):
    """The fonts that Windows takes a sign from even though ``face`` has it, the first of them that has it too.

    It leaves its own two fonts for symbols alone, and those with western letters, which it tells by the letter b.
    A font of whole pixel advances, which has four others, keeps its hyphens, dashes and letterlike signs as well.
    """
    code = ord(character)
    if not face.outline or face.family.casefold() in _WITH_EMOJI:
        return ()
    if not face.cmap.get(code) or face.cmap.get(ord("b")):
        return ()
    if character in _TAKEN_SIGNS:
        return _BEYOND[0], SYMBOL_FACE
    return (SYMBOL_FACE,) if code in SYMBOLIC and not face.whole_advances and not zero_width(character) else ()


def leaves_signs(characters, face):
    """Whether the language pack looks through a text for the signs that Windows does not draw in an outline ``face``."""
    return face.outline and any(_sign_faces(one, face) for one in whole_characters(characters))


def _lacking_digits(character, face):
    zero = ord(character) - unicodedata.digit(character, 0)
    if zero not in _ALL_TEN or all(face.cmap.get(digit) for digit in range(zero, zero + 10)):
        return None
    return f"not all {_ALL_TEN[zero].title()}"


def _is_jamo(character):
    """Whether it is a part of a syllable of Hangul, which may join others."""
    code = ord(character)
    return 0x1100 <= code < 0x1200 or 0xA960 <= code < 0xA980 or 0xD7B0 <= code < 0xD800


def _is_mark(character):
    """Whether a character is a mark, but not one around its letter as ``characters.is_mark`` has it."""
    return unicodedata.category(character) in ("Mn", "Mc")


def _is_any_mark(character):
    return unicodedata.category(character) in ("Mn", "Mc", "Me")


def _is_foreign_mark(character):
    """Whether a character of an item of Hangul is a mark that is not of Hangul."""
    return _is_mark(character) and character not in _TONES_OF_HANGUL and character not in VARIATIONS


def _cluster_script(characters, cluster):
    """The script of a cluster: that of a character of the kind it counts as, or what the kind itself tells."""
    direction, shape, _, traits = KINDS[cluster.kind]
    if shape == Shape.MARK and direction == "ON":
        return COMMON
    if cluster.kind == LATIN:
        return WESTERN
    for index in cluster.indices:
        if kind_of(ord(characters[index])) == cluster.kind:
            return _script(characters[index])
    if traits & Trait.NUMERIC:
        return "arabic-indic" if direction == "AN" else "extended" if traits & Trait.COMPLEX else NUMBER
    if direction not in ("L", "R", "AL"):
        return NEUTRAL
    marks = [characters[index] for index in cluster.indices if unicodedata.combining(characters[index])]
    return _script(marks[0]) if marks else NEUTRAL


def _split_forms(characters, cluster):
    """A cluster divided between presentation forms, letters and those of Syriac's supplement, which the analysis of
    direction does not tell apart."""
    start, forms = cluster.indices.start, None
    for index in cluster.indices:
        form = "form" if _presentation_form(characters[index]) else _supplement(characters[index])
        if forms is not None and form != forms and joining_type(characters[index]) != "T":
            yield cluster._replace(indices=range(start, index))
            start = index
        elif forms is not None and form != forms:
            continue
        forms = form
    yield cluster._replace(indices=range(start, cluster.indices.stop))


def itemize(characters, clusters):
    """The items of one level's clusters, in logical order: each its script and its characters' indices.

    Spaces, punctuation and European digits join the item before them, or
    failing one the item after, except that no digits join those of another
    script. Between two scripts they divide after the last space, if
    anything follows it.
    """
    parts = (part for whole in clusters for part in _split_forms(characters, whole))
    return _join_items(characters, ((_cluster_script(characters, part), part.indices) for part in parts))


def itemize_letters(characters, indices):
    """The items of a left-to-right level, as ``itemize``'s, which tells its letters' scripts apart too.

    Joiners that a text starts with are like western letters where a space follows them.
    """
    letters, scripts = [], _scripts_along(characters[index] for index in indices)
    lead = next((place for place, index in enumerate(indices) if characters[index] not in JOINERS), 0)
    if lead and indices[0] == 0 and characters[indices[lead]] == " ":
        scripts[:lead] = [WESTERN] * lead
    for index, script in zip(indices, scripts, strict=True):
        apart = script in ENGINES and (
            ENGINES[script].syllables or (script in _SARA_AM and letters and letters[-1][0] != script)
        )
        if letters and script == COMMON:
            _take_letters(characters, letters)
            letters[-1][1].append(index)
        elif letters and unicodedata.combining(characters[index]) and not (apart or script in _WITH_FEW_MARKS):
            letters[-1][1].append(index)
        else:
            letters.append((script, [index]))
    return _join_items(characters, letters)


def _take_letters(characters, letters):
    """Give what stands directly before a mark to an item of marks: letters of one script, digits or signs.

    With a space before it a mark is like a letter of Latin, which those behind it don't reach beyond.
    """
    owner, members = letters[-1]
    if characters[members[0]].isspace():
        letters[-1] = (WESTERN, members)
        return
    if owner not in (WESTERN, NUMBER, NEUTRAL, *_MARKED_APART):
        return
    for place in range(len(letters) - 1, -1, -1):
        script, members = letters[place]
        spaced = characters[members[0]].isspace()
        if script != owner or (spaced and script == NEUTRAL):
            break
        letters[place] = (COMMON, members)
        if spaced:
            break


def is_one_item(characters) -> bool:
    """Whether GDI measures a text in one piece: it is one item at most."""
    return not characters or len(itemize_letters(characters, range(len(characters)))) == 1


def _join_items(characters, scripts):
    """Items out of pieces of text, each its script and its characters' indices; see ``itemize``."""
    tokens = []
    for script, indices in scripts:
        if tokens and tokens[-1][0] == script:
            tokens[-1][1].extend(indices)
        else:
            tokens.append((script, list(indices)))
    _divide_digits(characters, tokens)
    items = []
    for position, (script, members) in enumerate(tokens):
        after = tokens[position + 1][0] if position + 1 < len(tokens) else None
        if items:
            before, owner = items[-1]
            if (before, script) == (HANGUL, NEUTRAL):
                # Hangul keeps the spaces beside it, but no other sign.
                kept = next((n for n, index in enumerate(members) if not characters[index].isspace()), len(members))
                owner += members[:kept]
                if members[kept:]:
                    items.append((script, members[kept:]))
                continue
            signs = (before, script) == (NEUTRAL, HANGUL) and not all(characters[index].isspace() for index in owner)
            joined = None if signs else _joined(before, script)
            if joined is not None:
                if (
                    script == NEUTRAL
                    and before != NEUTRAL
                    and after not in (None, before, HANGUL)
                    and _joined(before, after) is None
                    and _joined(script, after)
                    and not characters[members[-1]].isspace()
                ):
                    # Punctuation after the last space belongs to what follows.
                    spaces = [place for place, index in enumerate(members) if characters[index].isspace()]
                    if spaces:
                        owner += members[: spaces[-1] + 1]
                        items.append((script, members[spaces[-1] + 1 :]))
                        continue
                owner += members
                items[-1] = (joined, owner)
                continue
        items.append((script, list(members)))
    return items


def _divide_digits(characters, tokens):
    """Give digits between two scripts, with the signs beside them, to these: the first has all up to the last space."""
    weak, strong = (NEUTRAL, NUMBER), None
    for place, (script, members) in enumerate(tokens):
        if script in weak:
            continue
        between = tokens[strong + 1 : place] if strong is not None else ()
        if any(one == NUMBER for one, _ in between):
            before, owner = tokens[strong]
            if before != script and _joined(before, NUMBER) and _joined(NUMBER, script):
                indices = [index for _, part in between for index in part]
                kept = max((at + 1 for at, index in enumerate(indices) if characters[index].isspace()), default=None)
                if kept is not None:
                    owner += indices[:kept]
                    members[:0] = indices[kept:]
                    for _, part in between:
                        part.clear()
        strong = place
    tokens[:] = [token for token in tokens if token[1]]


def _joined(before, after):
    """The script of two adjoining items that make one, or None where they stay apart."""
    if before == after:
        return None if before == CONTROL else before
    if CONTROL in (before, after):
        return None
    weak = (NEUTRAL, NUMBER)
    if NUMBER in (before, after) and any(
        one in _DIGITS or one == HANGUL or one.endswith(_OWN_DIGITS) for one in (before, after)
    ):
        return None
    if before in weak:
        return after if before == NEUTRAL or after not in weak else before
    return before if after in weak else None


def whole_cell(ascent, descent):
    """An ascent and descent in logical units as TEXTMETRIC reports them, the descent as what the height leaves."""
    top, height = (math.floor(value + Fraction(1, 2)) for value in (ascent, ascent + descent))
    return top, height - top


class Strike:
    """A face realized for the run: cached glyph widths and whole-pixel metrics."""

    def __init__(self, context, request, face, nearest=False, linked=None):
        self.context, self.request, self.face = context, request, face
        self.linked = linked  # The strike that this one is a link of, whose cell it has.
        self.nearest = nearest  # Whether widths off the axes are rounded, not cut off.
        self._widths = {}

    @cached_property
    def _vector(self):
        """The transform GM_ADVANCED lays a vector face out through, if any, and whether it keeps the font's aspect."""
        return self.context.vector_transform() if self.face.vector else (None, False)

    @cached_property
    def scale(self):
        """The device pixels to a logical unit on each axis of the realized font, which is in logical units if turned."""
        return (
            (Fraction(1), Fraction(1)) if self._vector[0] else tuple(map(Fraction, self.context.mapping.linear_scale))
        )

    @cached_property
    def font(self):
        sx, sy = self.scale
        transform, compatible = self._vector
        vector = self.face.vector
        return self.context.fonts.layout_font(
            self.request,
            self.face,
            (abs(sx), abs(sy)),
            characters="",
            advanced=transform or (self.context.mapping.graphics_mode == GM_ADVANCED and not vector),
            aspect=self.context.font_aspect(self.request, self.face),
            compatible=compatible,
        )

    @cached_property
    def cmap(self):
        if self.face.outline:
            spaces = _WIDE_SPACES if WESTERN_ENGINE.tag in self.face.substituted_scripts else ()
            blank = self.face.cmap.get(32, 0)
            lacked = {code: blank for code in map(ord, spaces) if not self.face.cmap.get(code)}
            return self.face.cmap | lacked if lacked else self.face.cmap
        # A raster or vector face maps characters once realized, and the index of a glyph is its byte code.
        primary = self.font.primary
        # The font's default character counts as missing, though the font draws it, unless it is a space.
        return {ord(character): code for character, code in primary.found_codes().items()}

    @cached_property
    def blank(self):
        return self.cmap.get(32, 0)

    def width(self, glyph):
        """A glyph's cached logical width."""
        if glyph not in self._widths:
            if self.context.general_text(self.request):
                layout = self.context.unjustified().plain_text((0, 0), GlyphIndices((glyph,)), self, BASELINE)
                width = (layout.widths or layout.extents)[0]
                if self.face.outline and not self.context.mapping.rotated and self.request.orientation % 1800 == 0:
                    # Along the page it is converted as below, one of whole pixels if the line runs along it too.
                    width *= abs(self.scale[0])
                    width = rounded(width) if self.request.escapement == self.request.orientation else width
                    width = float(width) * self.context.pixel_units(self.request)
                # Windows' pictures show glyphs on their sides rounded here, whatever the smoothing.
                nearest = self.nearest or self.face.turned is not None
                self._widths[glyph] = rounded(width) if nearest else math.trunc(float32(width))
            elif not self.face.outline:
                # It has no ABC widths.
                advance = self.font.glyph_index(glyph, self.context.max_bitmap_pixels).advance
                self._widths[glyph] = rounded(advance / abs(self.scale[0]))
            else:
                # The ABC widths convert from 28.4 pixels one by one.
                mask = self.font.glyph_index(glyph, self.context.max_bitmap_pixels)
                scale = self.context.pixel_units(self.request) / 16
                start = mask.bearing[0] if mask.size[0] else 0
                end = start + mask.size[0]
                a, b, c = (float32(float(span) * 16 * scale) for span in (start, end - start, mask.advance - end))
                width = float32(float32(b + a) + c)
                self._widths[glyph] = rounded(width) if self.nearest else math.trunc(width)
        return self._widths[glyph]

    def spaces_mark(self, glyph):
        """Whether a generic combining mark's glyph keeps its width, not being a mark in the face's GDEF table."""
        shaper = self.face.shaper("arab")
        return shaper is None or shaper.classes is None or shaper.glyph_class(glyph) != MARK

    def pixels(self, widths):
        """Cached widths as whole device pixels, rounded along the run."""
        window, viewport = self.context.mapping.extents
        return self._along(widths, viewport[0], window[0])

    def units(self, pixels):
        """Device pixels back in logical units, rounded along the run."""
        window, viewport = self.context.mapping.extents
        return self._along(pixels, window[0], viewport[0])

    @cached_property
    def em(self):
        """The em in pixels that GPOS values scale to, from the logical TEXTMETRIC height and widths."""
        context, font, request = self.context, self.font.primary, self.request
        sy = abs(Fraction(context.mapping.linear_scale[1]))
        pixels, em = font.ascent + font.descent, font.pixels_per_em
        if self.face.outline and request.height:
            em = self.face.em_height(request.height, sy)  # Between two whole ones, unlike the glyphs'.
        height, leading = (rounded(value / sy) for value in (pixels, pixels - em))
        window, viewport = context.mapping.extents
        if context.general_text(request) and request.height:
            # A turned or sheared cell's leading leaves the em as requested.
            units = self.face.cell_height
            size = -request.height if request.height < 0 else Fraction(request.height * self.face.units_per_em, units)
            angle, across = math.radians(request.orientation / 10), context.mapping.linear_scale[0]
            if context.font_xform is not None and across:
                # A record's font turns in pixels, and its height is measured across its baseline.
                size *= Fraction(math.hypot(math.sin(angle) * sy / across, math.cos(angle)))
            height, leading = rounded(size), 0
        vertical = abs(mul_div(viewport[1], height - leading, window[1]))
        if not request.width:
            return vertical, vertical
        natural = self.context.fonts.layout_font(replace(request, width=0), self.face, (sy, sy), characters="").primary
        average = self.face.average_width
        wide, plain = (rounded(average * strike.advance_fixed / sy) for strike in (font, natural))
        return abs(mul_div(wide, vertical, plain)) if plain else vertical, vertical

    def positioned(self, positioner, shaped, widths, **options):
        """The logical advances and offsets a GPOS table of the face gives shaped glyphs of cached ``widths``."""
        advances, offsets = positioner.position(shaped, self.pixels(widths), self.em, **options)
        for index, glyph in enumerate(shaped):
            if not glyph.advances:
                advances[index] = 0
        window, viewport = self.context.mapping.extents
        scaled = [
            tuple(
                value if abs(size) == abs(scale) else mul_div(abs(size), value, abs(scale))
                for value, size, scale in zip(offset, window, viewport, strict=True)
            )
            for offset in offsets
        ]
        return self.units(advances), scaled

    @staticmethod
    def _along(widths, numerator, denominator):
        numerator, denominator = abs(numerator), abs(denominator)
        if numerator == denominator:
            return list(widths)
        result, total, placed = [], 0, 0
        for width in widths:
            total += width
            end = mul_div(numerator, total, denominator)
            result.append(end - placed)
            placed = end
        return result

    def kashida(self, shaper):
        glyphs = shaper.extenders or tuple(filter(None, (self.cmap.get(0x640, 0),)))
        if not glyphs:
            return Kashida()
        return Kashida(glyphs[0], min(map(self.width, glyphs)), self.pixels([self.width(glyphs[0])])[0])

    @cached_property
    def cell(self):
        """The logical ascent and descent TEXTMETRIC reports, the descent as what its height leaves."""
        if self.linked:
            return self.linked.cell
        spans = None
        if self.request.escapement % 3600 or self.context.general_text(self.request):
            spans = self.context.plain_text((0, 0), GlyphIndices((self.blank,)), self, BASELINE).cell
        if spans is None:
            return self.logical_cell(self.font.ascent, self.font.descent)
        return whole_cell(*spans)

    def logical_cell(self, ascent, descent):
        """A cell in pixels as TEXTMETRIC reports it, in logical units."""
        inverse = float32(1 / float32(16 * float(abs(self.scale[1]))))
        return whole_cell(*(16 * value * inverse for value in (ascent, descent)))


def _joined_glyphs(strike, shaper, text, backward, forms=joining_forms):
    """The glyphs of joining letters and the one each character's cluster starts at, both in logical order.

    Marks that begin an item stand on dotted circles.
    """
    shown = circled(text)
    shaped, starts = _letters_joined(strike, shaper, shown, backward, forms)
    return shaped, uncircled(starts, shown, text)


def _syriac_glyphs(strike, shaper, text, backward):
    return _joined_glyphs(strike, shaper, text, backward, syriac_forms)


def _letters_joined(strike, shaper, text, backward, forms):
    if backward:
        shaped = shaper.shape(text, strike.cmap, strike.blank, forms)
        return shaped, clusters(shaped, map(attaches, text))
    # Uniscribe shapes such an item, of punctuation, as if it read the other way, marks after their letters, and
    # reverses the glyphs: a mark then comes before what it sits on. It looks for the joiners that take a blank
    # glyph without undoing the reversal, so a joiner also blanks the character as far from the item's other end.
    order = [index for group in reversed(marked_letters(text)) for index in group]
    source = "".join(text[index] for index in order)
    shaped = shaper.shape(source, strike.cmap, strike.blank, forms)
    last = len(text) - 1
    for glyph in shaped:
        if zero_width(source[last - glyph.cluster]):
            glyph.glyph, glyph.advances = strike.blank, False
    heads = clusters(shaped, map(attaches, source))
    # A cluster's glyphs end where those of the next one begin.
    begins = [*sorted(heads), len(shaped)]
    ends = [begins[bisect_right(begins, head, hi=len(heads))] for head in heads]
    starts = [0] * len(text)
    for position, index in enumerate(order):
        starts[index] = len(shaped) - ends[position]
    shaped.reverse()
    for glyph in shaped:
        glyph.cluster = last - glyph.cluster
        glyph.members = tuple(last - member for member in reversed(glyph.members))
    return shaped, starts


def _apart(name):
    """The engine of that name in ``gdi_engines``, which few files need, as a glyph function."""

    def glyphs(strike, shaper, text, backward):
        from . import gdi_engines

        return getattr(gdi_engines, name)(strike, shaper, text)

    return glyphs


class Without(Enum):
    """What draws the letters of a script in a face that has no layout for it."""

    FALLBACK = "the fallback face"
    OWN = "the face's own glyphs, where Windows takes another face"
    ENGINE = "the engine, from the face's own glyphs"


class _Engine(NamedTuple):
    """What shapes the items of a script."""

    # What fonts call the script.
    tag: str
    # Gives the glyphs of an item and where each character's cluster starts, from its strike, the face's shaper for
    # the tag, the text and whether it reads right to left.
    glyphs: Callable
    without: Without
    # Whether the letters join, so that kashidas can widen them.
    joins: bool = False
    # Whether the letters and signs make syllables, which ``gdi_indic`` shapes.
    syllables: bool = False
    # Whether marks keep the widths that the face gives them, for those after them to be placed by.
    wide_marks: bool = True

    def shaper(self, face):
        """The face's layout for the script, None without any."""
        return face.shaper(self.tag) if self.joins else face.script_shaper(self.tag)

    def changes(self, face, characters):
        """Whether the face's layout for a script whose letters do not join does anything with the characters."""
        if (shaper := self.shaper(face)) is None:
            return False
        if self.syllables:
            from .gdi_indic import changes

            return changes(face, shaper, characters, self.tag)
        from .gdi_engines import changes

        return changes(face, shaper, characters)


def _syllables(tag, without):
    """The engine of a script whose letters and signs make syllables, which ``gdi_indic`` finds by its tag."""

    def glyphs(strike, shaper, text, backward):
        from . import gdi_indic

        return gdi_indic.glyphs(strike, shaper, text, tag, backward)

    return _Engine(tag, glyphs, without, syllables=True)


# The scripts whose items are shaped; those of others take the glyph of each character.
ENGINES = {
    ARABIC: _Engine("arab", _joined_glyphs, Without.FALLBACK, joins=True),
    SYRIAC: _Engine("syrc", _syriac_glyphs, Without.OWN, joins=True),
    "HEBREW": _Engine("hebr", _apart("hebrew"), Without.ENGINE),
    "THAANA": _Engine("thaa", _apart("thaana"), Without.OWN),
    "THAI": _Engine("thai", _apart("thai"), Without.ENGINE),
    "LAO": _Engine("lao ", _apart("lao"), Without.ENGINE),
    **{script: _syllables(tag, Without.OWN) for script, tag in (*_INDIAN.items(), (SINHALA, "sinh"), (KHMER, "khmr"))},
    MYANMAR: _syllables("mym2", Without.ENGINE),
    HANGUL: _syllables("hang", Without.ENGINE),
    **{
        script: _syllables(tag, Without.OWN if script in ("MONGOLIAN", "PHAGS-PA", "TIBETAN") else Without.ENGINE)
        for script, (tag, *_) in _UNIVERSAL.items()
    },
}
# What a face's layout does for letters that stand as they are without one, by the script of an item. Windows doesn't
# apply what a face has for Coptic, Vai, Gothic or Deseret: they get its rules for Latin, like all others.
PLAIN_ENGINES = {
    script: _Engine(tag, _apart("latin"), Without.ENGINE, wide_marks=False)
    for script, tag in {
        "GREEK": "grek",
        "CYRILLIC": "cyrl",
        "ARMENIAN": "armn",
        "GEORGIAN": "geor",
        "CJK": "hani",
        FAR_IDEOGRAPH: "hani",
        KANA: "kana",
        "BOPOMOFO": "bopo",
        "ETHIOPIC": "ethi",
        "CHEROKEE": "cher",
        "CANADIAN": "cans",
        "OGHAM": "ogam",
        "RUNIC": "runr",
        "YI": "yi  ",
        "LISU": "lisu",
        "NEW": "talu",
    }.items()
}
WESTERN_ENGINE = _Engine("latn", _apart("latin"), Without.ENGINE, wide_marks=False)


def fallback_ratio(cell, fallback):
    """The size over a font's, in 1024ths, that Uniscribe gives another that stands in for it, from the cells of both."""
    (ascent, descent), (own_ascent, own_descent) = cell, fallback
    if own_ascent <= 0 or own_descent <= 0:
        return 1024
    up, down = ascent * 1024 // own_ascent, descent * 1024 // own_descent
    if up != down:
        # The cells may trade one unit between ascent and descent.
        step = 1 if up < down else -1
        up = (ascent + step) * 1024 // own_ascent
        down = (descent - step) * 1024 // own_descent
    ratio = min(up, down)
    if 1000 <= ratio <= 1048:
        return 1024
    return max(ratio, 768)


class ComplexRun:
    """One ExtTextOut call that ``has_complex`` picks; ``context`` is the ``TextPreparation`` laying it out."""

    def __init__(self, context, run, reversed_reading):
        request, characters = run.request, run.characters
        self.context = context
        self.characters = characters
        self.whole = whole_characters(characters)
        self.origin = run.origin
        self.alignment = run.alignment
        self.opaque = bool(run.options & ETO_OPAQUE)
        self.explicit = list(run.advances)
        self.strike = Strike(context, request, run.face)
        self._fallback, self._letters, self._others = None, {}, {}
        runs = level_runs(characters, reversed_reading)
        self.items = [item for backward, clusters, control in runs for item in self._items(backward, clusters, control)]
        if self.explicit:
            for item in self.items:
                space_item(item, [self.explicit[index] for index in item.characters])
                if item.rigid:
                    # Its glyphs keep their own widths, but what follows stands where given ones would leave it.
                    item.reach, item.justified = sum(item.justified), None
        self.total = sum(item.width for item in self.items)
        self._join_generic()

    def _join_generic(self):
        """Let digits, spaces and punctuation lie in their cells as the first of those side by side does.

        Whether glyphs lie at the far ends of their cells follows from an
        item's reading, but items without letters take it from the first in
        logical order, where none falls back or is drawn as characters.

        Beside scripts of ``gdi_universal`` those with letters take it too: from
        an item on their right if that is read from the right or lies at the
        far ends. One that is right of the item before it lies at the near ends.
        So do letters beside an item of others for which the face has rules.
        """
        order = sorted(range(len(self.items)), key=lambda place: self.items[place].characters[0])
        universal = any(ord(character) >> 4 in _BY_ROW for character in self.whole)
        before, after_letters = None, False
        for place in order:
            item = self.items[place]
            letters = any(unicodedata.bidirectional(self.characters[index]) in ("L", "R") for index in item.characters)
            earlier = None if before is None else self.items[before]
            if self._apart(item):
                before = None
                continue
            beside = universal or item.ruled or (earlier is not None and earlier.ruled)
            if earlier and (beside or not (letters or after_letters)):
                if beside and place == before + 1:
                    item.trailing = False
                elif abs(before - place) == 1 and (not beside or earlier.backward or earlier.trailing):
                    item.trailing = earlier.trailing
            before, after_letters = place, letters

    def _items(self, backward, clusters, control):
        """The items of one level, in visual order."""
        if control:
            indices = [index for cluster in clusters for index in cluster.indices]
            return [self._shape(backward, CONTROL, False, indices)]
        items = []
        for script, members in self._scripts(backward, clusters):
            if script == HANGUL and any(_is_foreign_mark(self.whole[index]) for index in members):
                for _, word in groupby(members, key=lambda index: self.whole[index].isspace()):
                    word = list(word)
                    items += self._pieces(backward, self._script_of_hangul(word), word)
            else:
                items += self._pieces(backward, script, members)
        return items[::-1] if backward else items

    def _script_of_hangul(self, word):
        """What a word of Hangul counts as: one with a mark of others, of which the face lacks something, isn't shaped."""
        characters = [self.whole[index] for index in word]
        whole = all(self.strike.cmap.get(ord(one)) for one in characters)
        return HANGUL if whole or not any(map(_is_foreign_mark, characters)) else ACCENTED_HANGUL

    def _pieces(self, backward, script, members):
        """The items that letters of one script make, by the fonts that draw them."""
        pieces = []
        for index in members:
            missing = self._missing(script, index)
            lacked = missing is None and not (pieces and pieces[-1][0]) and self._lacked_mark(script, index)
            if lacked and script not in (KANA, HANGUL) and self.whole[index] in _EASTERN_MARKS:
                missing = lacked  # Only a kana and a syllable of Hangul go along.
            elif lacked:
                # The letter that a mark is on goes to the other face with it.
                owner = pieces.pop()[1] if pieces else []
                start = max((at for at, one in enumerate(owner) if not _is_mark(self.whole[one])), default=0)
                if start:
                    pieces.append((False, owner[:start]))
                if start or not pieces:
                    pieces.append((lacked, []))
                pieces[-1][1].extend(owner[start:])
            if script in _EASTERN and pieces and pieces[-1][0] and _is_any_mark(self.whole[index]):
                # GDI draws these, and takes each character from the font or from a link of it.
                along, mark = pieces[-1][1], self._letter(self.whole[index], True)
                if along and lacked and (letter := self._letter(self.whole[along[0]], True)):
                    pieces[-1] = letter, along
                if along and mark and mark is not pieces[-1][0]:
                    pieces.append((mark, [index]))
                    continue
            if pieces and missing in (None, pieces[-1][0]):
                pieces[-1][1].append(index)
            else:
                pieces.append((missing or False, [index]))
        return [self._shape(backward, script, *piece) for piece in pieces]

    def _scripts(self, backward, clusters):
        """The items of one level; see ``itemize``. The letters of some scripts are of the same kind as western ones."""
        indices = [index for cluster in clusters for index in cluster.indices]
        scripts = {*_scripts_along(self.characters[index] for index in indices)}
        syllables = any(ENGINES[script].syllables for script in scripts & ENGINES.keys())
        if syllables or (not backward and scripts & {COMMON, SIGN, IDEOGRAPHIC, *_SARA_AM, *PLAIN_ENGINES}):
            return itemize_letters(self.characters, indices)
        return itemize(self.characters, clusters)

    def _missing(self, script, index):
        """Whether the fallback face draws a character, or the strike of another that does.

        None where it goes with the one before it.
        """
        character = self.whole[index]
        if character > "\uffff" and self.characters[index] >= "\udc00":
            return None
        if script in _DIGITS:
            return not all(self.strike.cmap.get(ord(digit)) for digit in _DIGITS[script])
        if script == NUMBER and self._digits:
            return self._digits
        if self.strike.face.turned and script in _EASTERN:
            return None if character in _EASTERN_MARKS else False
        if character == WORD_JOINER and not self.strike.face.outline:
            return None
        letter = script not in ENGINES and character < "\U00010000" and self.strike.face.outline
        lacked = letter and _lacks(character, self.strike.face)
        joins = joining_type(character) == "T" and character != "\xad"
        if not lacked and (joins or zero_width(character) or character in VARIATIONS):
            return None
        if script in ENGINES and ENGINES[script].syllables and _is_mark(character):
            return None
        beyond = character > "\uffff" or _is_sign(character) or _sign_faces(character, self.strike.face)
        if beyond and (other := self._other(character)):
            return other
        if letter:
            return (lacked and self._letter(character, self._eastern(script, index))) or False
        if script == HANGUL and not self.strike.cmap.get(ord(character)):
            return self._hangul or True
        return not self.strike.cmap.get(ord(character)) and (character < "\U00010000" or script in ENGINES)

    def _eastern(self, script, index):
        """Whether ``_letter`` takes a character that the run's face lacks as eastern text: not a mark after Hangul."""
        if self.whole[index] in _EASTERN_MARKS and index and _script(self.whole[index - 1]) == HANGUL:
            return False
        return script in _EASTERN or self.whole[index] in _EASTERN_MARKS

    @cached_property
    def _hangul(self):
        """The strike of the face that draws items of Hangul of which the run's own lacks something, None without any."""
        fonts, own = self.context.fonts, self.strike
        request = replace(own.request, charset=1, underline=False, strikeout=False)
        face = fonts.installed_face(HANGUL_FACE, request)
        if face is None:
            letters = {ord(one) for one in self.whole if _script(one) == HANGUL}
            if self.fallback and all(map(self.fallback.cmap.get, letters)):
                return self.fallback
            # Old letters make syllables only by a font's rules.
            tags = ENGINES[HANGUL].tag, None
            face = next(filter(None, (fonts.covering_face(request, *letters, tag=tag) for tag in tags)), None)
            if face is None:
                return self.fallback
            fonts.report_fallback(own.request, face)
        return self._scaled(replace(request, face_name=face.family), face)

    @cached_property
    def _digits(self):
        """The strike of the face that draws items of ordinary digits, None where the run's own does."""
        fonts, own = self.context.fonts, self.strike
        if not _lacks_ordinary_digits(own.face):
            return None
        request = replace(own.request, charset=1, underline=False, strikeout=False)
        face = fonts.installed_face(FALLBACK_FACE, request)
        if face is None:
            lacked = next(digit for digit in _ORDINARY_DIGITS if not own.cmap.get(digit))
            if face := fonts.covering_face(request, lacked):
                fonts.report_fallback(own.request, face)
        if face is None or not all(map(face.cmap.get, _ORDINARY_DIGITS)):
            fonts.report_unshaped(own.request, own.face, "not all ordinary digits")
            return None
        return self._scaled(replace(request, face_name=face.family), face)

    def _lacked_mark(self, script, index):
        """What draws a mark that the run's face lacks, as ``_missing`` has it, or False where that face does.

        It is the fallback face for a script whose letters do not join, if that has the mark, and for an accent the one
        that draws a letter which an outline face lacks. In vertical text one on a space or a kana stays with it.
        """
        engine, character = ENGINES.get(script), self.whole[index]
        if (engine and engine.joins) or not _is_any_mark(character) or self.strike.cmap.get(ord(character)):
            return False
        if engine is None:
            letter = next((one for one in reversed(self.whole[:index]) if not _is_mark(one)), None)
            if self.strike.face.turned and (letter == " " or script in _EASTERN):
                return False
            return self._letter(character, self._eastern(script, index)) or False
        if script == HANGUL:
            strike = self._hangul
            return strike if strike and strike.cmap.get(ord(character)) else False
        return self.fallback is not None and bool(self.fallback.cmap.get(ord(character)))

    def _shape(self, backward, script, missing, indices):
        text = "".join(self.characters[index] for index in indices)
        strike = self.strike
        engine = ENGINES.get(script)
        shaper = engine and engine.shaper(strike.face)
        if engine and shaper is None and not missing:
            missing = engine.without == Without.FALLBACK
        for lack in () if missing else lacking(text, strike.face):
            self.context.fonts.report_unshaped(strike.request, strike.face, lack)
        if missing:
            fallback = self.fallback if missing is True else missing
            strike = fallback or strike
            shaper = engine and fallback and engine.shaper(fallback.face)
        if backward and script == HANGUL:
            backward = False  # Its engine shows the item from left to right all the same.
        elif script == MANDAIC:
            backward = True  # Signs without a letter are of no direction, but its engine shows them from right to left.
        if backward:
            text = "".join(map(mirrored, text))
        accented = (
            any(_is_any_mark(one) and one not in VARIATIONS for one in text) and max(whole_characters(text)) <= "\uffff"
        )
        weightless = any(
            one in _EASTERN_MARKS and (strike.face.turned is not None or not strike.cmap.get(ord(one))) for one in text
        )
        if engine is None and accented and (strike is not self.strike or weightless):
            return self._shape_accented(strike, text, indices, backward)
        ruled = False
        if engine is None and strike.face.outline:
            engine = _plain_engine(script, strike.face, text)
            shaper = engine and engine.shaper(strike.face)
            ruled = shaper is not None
            if engine is None and max(whole_characters(text)) > "\uffff":
                engine = WESTERN_ENGINE
        enough = engine and (
            engine.without == Without.ENGINE or script in _ANY_LAYOUT and not lacks_layout(script, strike.face)
        )
        if shaper or enough:
            item = self._shape_with(engine, shaper, strike, text, indices, backward)
            item.ruled = ruled or script in _SARA_AM
            return item
        if script == CONTROL:
            alone = not all(strike.cmap.get(ord(character)) for character in text)
            if backward or not alone or all(map(zero_width, text)):
                return self._shape_plain(strike, text, indices, backward, control=True, alone=alone)
        elif (
            backward
            or script in (COMMON, *_DIGITS)
            or (
                "latn" in strike.face.substituted_scripts
                and not any(_lacks(one, strike.face) for one in whole_characters(text))
                and not (script in _EASTERN and any(map(_is_mark, text)))
            )
            or (script not in ENGINES or script in _UNIVERSAL)
            and any(
                zero_width(character) or (_is_mark(character) and script not in _WITH_LOOSE_MARKS) for character in text
            )
        ):
            item = self._shape_plain(strike, text, indices, backward)
            if not (backward or strike.face.outline) and any(map(zero_width, text)):
                # GDI measures such an item as it does other text, without the characters that have no width.
                shown = [index for index, one in enumerate(text) if not zero_width(one)]
                if shown:
                    whole = self._shape_raw(strike, "".join(text[index] for index in shown), shown)
                    item.advances = [0] * len(text)
                    for index, width in zip(shown, whole.advances, strict=True):
                        item.advances[index] = width
                    item.width = sum(item.advances)
            item.ruled = script == COMMON
            return item
        return self._shape_raw(strike, text, indices)

    @staticmethod
    def _shape_with(engine, shaper, strike, text, indices, backward):
        """An item that a script's engine shapes, by cached widths and the face's GPOS table."""
        shaped, starts = engine.glyphs(strike, shaper, text, backward)
        glyphs = [glyph.glyph for glyph in shaped]
        widths, offsets = [strike.width(glyph) for glyph in glyphs], None
        if shaper and engine.joins and shaper.positioner:
            # Letters that join are placed as if they read right to left whichever way they do.
            advances, offsets = strike.positioned(shaper.positioner, shaped, widths)
        elif shaper and not engine.joins and shaper.positions:
            # Marks of Sinhala and Khmer lie from their letters as if they were read left to right.
            behind = backward and engine.tag not in ("sinh", "khmr")
            advances, offsets = strike.positioned(
                shaper.positions, shaped, widths, backward=behind, wide_marks=engine.wide_marks
            )
        else:
            advances = [width if glyph.advances else 0 for glyph, width in zip(shaped, widths, strict=True)]
            if any(glyph.right for glyph in shaped):
                offsets = [(glyph.right, 0) for glyph in shaped]
        kinds = [glyph.kind for glyph in shaped]
        marks = [glyph.mark for glyph in shaped]
        openings = []
        if engine.syllables or engine.tag in ("thai", "lao "):
            for at, glyph in enumerate(shaped):
                # What a rule makes of one glyph has the flags of that one.
                if not glyph.members and at and (at - 1 in starts or openings[-1:] == [at - 1]):
                    openings.append(at)
        if backward:
            last = len(shaped) - 1
            openings = [last - at for at in openings]
            starts = [last - start for start in starts]
            for column in (glyphs, advances, kinds, marks, offsets or []):
                column.reverse()
        return Item(
            backward,
            indices,
            glyphs,
            advances,
            kinds,
            marks,
            starts,
            offsets=offsets,
            arabic=engine.joins,
            strike=strike,
            kashida=strike.kashida(shaper) if engine.joins else Kashida(),
            width=sum(advances),
            openings=openings,
            rigid=engine.tag == "hang" and strike.face.turned is not None,
        )

    def _shape_plain(self, strike, text, indices, backward, control=False, alone=False):
        """An item whose characters take their nominal glyphs and cached widths; formatting ones are blank.

        A generic combining mark belongs to the cluster of the character
        before it, and has a width unless the face's GDEF table makes it a
        mark; an Arabic one stands alone without a width.
        """
        blanks = [zero_width(c) or (control and blank_control(c, strike.cmap)) for c in text]
        glyphs = [strike.blank if blank else strike.cmap.get(ord(c), 0) for c, blank in zip(text, blanks, strict=True)]
        marks = [unicodedata.category(character) == "Mn" for character in text]
        widths = strike.units(strike.pixels([strike.width(glyph) for glyph in glyphs]))
        for index, character in enumerate(text):
            if (
                blanks[index]
                or character in _EASTERN_MARKS
                or (marks[index] and not (combining(character) and strike.spaces_mark(glyphs[index])))
            ):
                widths[index] = 0
        # A joiner passes its explicit advance on; a control character keeps it.
        kinds = [0 if mark or (blank and not control) else CHARACTER for mark, blank in zip(marks, blanks, strict=True)]
        if combining(text[0]):
            kinds[0] = CHARACTER  # It has no letter whose advance it could share.
        starts = list(range(len(text)))
        for index, character in enumerate(text):
            if index and combining(character):
                starts[index] = starts[index - 1]
        if backward:
            starts = [len(text) - 1 - start for start in starts]
            for column in (glyphs, widths, kinds, marks):
                column.reverse()
        return Item(
            backward,
            indices,
            glyphs,
            widths,
            kinds,
            marks,
            starts,
            strike=strike,
            width=sum(widths),
            alone=alone,
        )

    def _shape_accented(self, strike, text, indices, backward):
        """Letters with marks in another face than the run's, which draws a letter and its only accent as one glyph.

        A mark of East Asia stays apart, also in the run's own face.
        """
        letters, starts = [], []
        firsts = [at for at, character in enumerate(text) if not at or not _is_any_mark(character)]
        for first, end in pairwise((*firsts, len(text))):
            cluster = text[first:end]
            whole = (
                unicodedata.normalize("NFC", cluster)
                if len(cluster) == 2 and cluster[1] not in _EASTERN_MARKS
                else cluster
            )
            whole = whole if len(whole) == 1 and strike.cmap.get(ord(whole)) else cluster
            # Such a mark is in the cluster of a letter of Latin, but not in that of one of East Asia.
            apart = _script(cluster[0]) in (*_EASTERN, HANGUL) and len(whole) == len(cluster)
            for at, character in enumerate(cluster):
                starts.append(len(letters) + (at if apart and "\u0300" <= character <= "\u036f" else 0))
            letters += whole
        kinds = {_script(one) for one in letters if not _is_any_mark(one)}
        if kinds and kinds <= {*_EASTERN, HANGUL} and not (backward or _EASTERN_MARKS.intersection(text)):
            item = self._shape_raw(strike, "".join(letters), indices)  # GDI takes these as they stand.
        else:
            item = self._shape_plain(strike, "".join(letters), indices, backward)
        item.clusters = [len(letters) - 1 - start for start in starts] if backward else starts
        return item

    def _shape_raw(self, strike, text, indices):
        """An item read left to right, which GDI measures and draws as characters."""
        layout = self.context.plain_text((0, 0), UnicodeText(text), strike, BASELINE)
        extents = layout.extents
        level = not strike.request.escapement and not strike.request.orientation and not self.context.mapping.rotated
        if layout.widths and level and abs(strike.scale[0]) == 1:
            # On a page that is upside down the glyphs have whole widths too, which GDI measures the item by.
            font = self.context.unjustified().plain_text((0, 0), UnicodeText(text), strike, BASELINE).extents
            whole = accumulate(map(rounded, layout.widths))
            extents = tuple(
                at + with_breaks - without for at, with_breaks, without in zip(whole, extents, font, strict=True)
            )
        widths = [after - before for before, after in zip((0, *extents), extents, strict=False)]
        count = len(text)
        clusters = []
        for index, character in enumerate(text):
            clusters.append(clusters[-1] if index and character in _EASTERN_MARKS else index)
        return Item(
            False,
            indices,
            [strike.cmap.get(ord(character), 0) for character in text],
            widths,
            [BLANK if character == " " else CHARACTER for character in text],
            [False] * count,
            clusters,
            text=text,
            strike=strike,
            width=extents[-1] if layout.size is None else layout.size[0],
        )

    @property
    def fallback(self):
        """The strike of the face Uniscribe falls back to, scaled to the run's; None where there is none."""
        if self._fallback is None:
            request = self.strike.request
            # Letters without an engine come from this face also where it has no Arabic.
            charset = 0 if ENGINES.keys().isdisjoint(_scripts_along(self.characters)) else ARABIC_CHARSET
            request = replace(request, face_name=FALLBACK_FACE, charset=charset, underline=False, strikeout=False)
            face = self.context.fonts.arabic_fallback(request, self.characters, self.strike.face)
            self._fallback = () if face is None else self._scaled(request, face)
        return self._fallback or None

    def _letter(self, character, eastern=False):
        """The strike of the face that draws a letter or a sign that the run's own lacks, None where that draws it.

        For ``eastern`` text its whole cell is as high as the run's, and it is the face linked to it that has the letter.
        """
        own, code = self.strike, ord(character)
        found = self.context.fonts.letter_fallback(own.request, own.face, code)
        if found is None:
            return None
        family, face = found
        key = family, eastern
        if key not in self._letters:
            charset = 0 if family == FALLBACK_FACE else 1
            request = replace(own.request, face_name=family, charset=charset, underline=False, strikeout=False)
            if eastern:
                self._letters[key] = Strike(self.context, replace(request, height=sum(own.cell), width=0), face, True)
            else:
                self._letters[key] = self._scaled(request, face)
        strike = self._letters[key]
        if face.cmap.get(code):
            return strike
        for link in self._links(strike, character) if eastern or character in _EASTERN_MARKS else ():
            if link.outline and link.cmap.get(code):
                if _EASTERN_MARKS.isdisjoint(self.whole):
                    return strike  # GDI finds a linked letter by itself.
                key = link.family, eastern
                if key not in self._letters:
                    request = replace(self.context.link_request(strike.request, face), face_name=link.family)
                    self._letters[key] = Strike(self.context, request, link, True, strike)
                return self._letters[key]
        return self._other(character) or strike

    def _links(self, strike, character):
        return self.context.fonts.fallback_faces(strike.request, strike.face, {character})

    def _other(self, character):
        """The strike of the face that draws a symbol or a character beyond U+FFFF; None where the run's own does."""
        if character not in self._others:
            self._others[character] = self._found(character)
        return self._others[character]

    def _found(self, character):
        fonts, own, code = self.context.fonts, self.strike, ord(character)
        has = own.cmap.get(code)
        request = replace(own.request, charset=1, underline=False, strikeout=False)
        families, installed = _sign_faces(character, own.face) if has else _BEYOND, False
        for family in families:
            face = fonts.installed_face(family, request)
            installed = installed or bool(face)
            if face and face.cmap.get(code):
                return self._scaled(replace(request, face_name=family), face)
        if has:
            if families and not installed:
                fonts.report_unshaped(own.request, own.face, "signs without western letters")
            return None
        face = fonts.covering_face(request, code)
        if face is None:
            fonts.report_missing(own.request, own.face)
            return None
        fonts.report_fallback(own.request, face)
        return self._scaled(replace(request, face_name=face.family), face)

    def _scaled(self, request, face):
        """The strike of a face that Uniscribe falls back to, scaled to the run's."""
        strike = Strike(self.context, request, face)
        ratio = fallback_ratio(self.strike.cell, strike.cell)
        if ratio == 1024:
            return strike
        # A stock font's logical size may be a fraction of a unit.
        height, width = (
            int(size * ratio / 1024) if size.denominator == 1 else size * ratio / 1024
            for size in (request.height, request.width)
        )
        return Strike(self.context, replace(request, height=height, width=width), face)

    def _apart(self, item):
        """Whether an item goes to GDI in a call of its own."""
        return item.arabic or item.alone or item.rigid or item.text is not None or item.strike is not self.strike

    def _calls(self):
        """The items in visual order, those that GDI draws in one call together: neighbours that are read in that order."""
        calls = []
        for before, item in zip((None, *self.items), self.items, strict=False):
            if before is None or self._apart(before) or self._apart(item) or item.characters[0] < before.characters[0]:
                calls.append([])
            calls[-1].append(item)
        return calls

    def _draw(self, context, items, point, alignment):
        """Lay out the items of one call at a logical point, as ``context`` draws it."""
        item, strike = items[0], items[0].strike
        if item.alone and not strike.face.outline and all(zero_width(self.characters[one]) for one in item.characters):
            # The space of such a font can have ink. Only a turned one is drawn, and only where nothing else is.
            turned = context.mapping.rotated or strike.request.escapement or strike.request.orientation
            if len(self.items) > 1:
                return TextLayout()
            if not turned:
                space = context.plain_text(point, UnicodeText(" "), self.fallback or strike, alignment, (0,))
                return replace(space, glyphs=())
        if item.text is not None:
            return context.plain_text(point, UnicodeText(item.text), strike, alignment, item.drawn)
        glyphs, advances, offsets = [], [], []
        for parts in map(self._placed, items):
            for whole, part in zip((glyphs, advances, offsets), parts, strict=True):
                whole += part
        glyphs, steps, rises = glyph_output(glyphs, advances, advances, offsets, False, strike.blank)
        return self._glyphs(context, point, glyphs, steps, rises, strike, alignment)

    @staticmethod
    def _placed(item):
        """The glyphs of an item, their cells and how far each stands from the start of its own."""
        offsets = item.offsets or [(0, 0)] * len(item.glyphs)
        if item.arabic and item.justified is not None:
            # Kashidas fill the space before the glyphs, which stay at the start of their cells.
            return insert_kashidas(item, item.strike.blank)
        if item.trailing:
            offsets = [
                (across + cell - width, up)
                for (across, up), width, cell in zip(offsets, item.advances, item.drawn, strict=True)
            ]
        return item.glyphs, item.drawn, offsets

    def _glyphs(self, context, point, glyphs, steps, rises, strike, alignment):
        request, layouts = strike.request, []
        if (request.underline or request.strikeout) and request.escapement == request.orientation:
            # A space as wide as the glyphs carries the rules and the background.
            layouts.append(context.plain_text(point, UnicodeText(" "), strike, alignment, (sum(steps),)))
            plain = replace(request, underline=False, strikeout=False)
            strike = Strike(context, plain, strike.face)
        layouts.append(context.plain_text(point, GlyphIndices(tuple(glyphs)), strike, alignment, steps, rises))
        return _merged(layouts)

    def _end(self):
        """The run's end vector in whole logical units: where a space of its width leaves the current position."""
        layout = self.context.plain_text(
            (0, 0), UnicodeText(" "), self.strike, TextAlignment(updates=True), (self.total,)
        )
        end = self.context.measured_end(layout.fixed_position)
        return (self.total, 0) if end == (0, 0) else end

    def layout(self):
        """The run's glyphs, background, rules and the current position it leaves."""
        context, calls = self.context, self._calls()
        charge_bitmap_work(ITEM_WORK * len(self.items))
        base = self.strike.cell[0]
        if len(calls) == 1 and calls[0][0].strike.cell[0] == base:
            layout = self._draw(context, calls[0], self.origin, self.alignment)
            return layout if self.alignment.updates else replace(layout, position=None, fixed_position=None)
        layouts = []
        request = self.strike.request
        fallen = any(item.strike is not self.strike for item in self.items)
        transparent = not (context.state.opaque_background or self.opaque)
        if not transparent or (fallen and (request.underline or request.strikeout)):
            widths = [width for item in self.items for width in item.advances]
            steps = [step for item in self.items for step in item.drawn]
            x, width = carried_space(self.origin[0], self.total, widths, steps)
            space = context.plain_text((x, self.origin[1]), UnicodeText(" "), self.strike, self.alignment, (width,))
            # Without a space, a raster or vector font would draw its default character.
            layouts.append(space if self.strike.face.outline or self.strike.blank else replace(space, glyphs=()))
        placed, mirrored = self.alignment.of_parts, context.mapping.rtl
        end = self._end() if self.total else (0, 0)
        start = tuple(map(sub, self.origin, placed.back(end)))
        position = None
        if placed.updates:
            # Drawing leaves the current position in logical units.
            position = end if self.alignment.half_centered else tuple(map(add, self.origin, placed.onward(end)))
        alignment = TextAlignment(vertical=self.alignment.vertical).mirrored(mirrored)
        if mirrored:
            # On a mirrored DC each item is right aligned from the run's end.
            start, end = (start[0] + end[0], start[1] + end[1]), (-end[0], -end[1])
        offset, over, drawn = 0, context.transparent(), []
        for group in calls:
            item = group[0]
            x, y = start
            if self.total:
                x += mul_div(offset, end[0], self.total)
                y += mul_div(offset, end[1], self.total)
                drop = base - item.strike.cell[0]
                drop -= (drop > 0) - (drop < 0)
                if drop and self.total > 0:
                    # A fallback item shifts by what its ascent still lacks, less a unit.
                    window, viewport = context.mapping.extents
                    if (window[1] < 0) != (viewport[1] < 0):
                        drop = -drop
                    y += mul_div(drop, -end[0] if mirrored else end[0], self.total)
                    x += mul_div(drop, -end[1], self.total)
            drawn.append((item.characters[0], self._draw(over, group, (x, y), alignment)))
            offset += sum(sum(item.drawn) if item.reach is None else item.reach for item in group)
        # Windows draws them in the order they are read, which a path shows.
        layouts += [layout for _, layout in sorted(drawn, key=itemgetter(0))]
        return replace(_merged(layouts), position=position, fixed_position=None)

    def measure(self):
        """What a recording DC derives: the run's partial extents, its bounds and the current position.

        Such a DC draws only the font's blank glyph, the run's width its
        advance, under the run's own alignment.
        """
        layout = self.context.plain_text(
            self.origin, GlyphIndices((self.strike.blank,)), self.strike, self.alignment, (self.total,)
        )
        extents, total = [], 0
        for width in self._logical_widths():
            total += width
            extents.append(total)
        if not self.alignment.updates:
            layout = replace(layout, position=None, fixed_position=None)
        return replace(layout, extents=tuple(extents))

    def _logical_widths(self):
        """Each character's share of its cluster's advance, the remainder going to the cluster's last characters."""
        widths = [0] * len(self.characters)
        for item in self.items:
            step, count = (-1 if item.backward else 1), len(item.glyphs)
            heads = {*item.clusters, *item.openings}
            if item.arabic and not item.backward:
                # A mark's letter follows it here, and starts a cluster no character has.
                heads |= {glyph for glyph, mark in enumerate(item.marks) if not mark}
            position = 0
            while position < len(item.characters):
                head = item.clusters[position]
                end = position
                while end < len(item.characters) and item.clusters[end] == head:
                    end += 1
                width, glyph = item.drawn[head], head + step
                while 0 <= glyph < count and glyph not in heads:
                    width += item.drawn[glyph]
                    glyph += step
                for index in range(position, end):
                    share = int(width / (end - index))
                    widths[item.characters[index]] = share
                    width -= share
                position = end
        return widths


def _merged(layouts):
    """Layouts drawn one after another as one: at most the first has a background."""
    return TextLayout(
        tuple(glyph for layout in layouts for glyph in layout.glyphs),
        layouts[0].background,
        layouts[-1].position,
        tuple(rule for layout in layouts for rule in layout.decorations),
        layouts[-1].fixed_position,
        parts=tuple(count for layout in layouts for count in layout.parts or (len(layout.glyphs),))
        if len(layouts) > 1
        else layouts[0].parts,
    )
