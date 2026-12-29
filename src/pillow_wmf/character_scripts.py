"""The scripts that Uniscribe tells characters apart by.

They are close to those of Unicode, whose names of the characters give most of them. Signs, digits and marks go by rules
of their own.
"""

import unicodedata
from functools import cache, lru_cache

from .bidi_classes import KINDS, LATIN, Shape, Trait, kind_of

# The scripts items are told apart by; others go by their Unicode names. Letters with a mark of no script are common.
ARABIC, SYRIAC, NUMBER, NEUTRAL, COMMON = "ARABIC", "SYRIAC", "number", "neutral", "common"
SPACES = "spaces"  # Spaces, which any item before them takes along.
# Punctuation, signs and Latin letters of the width of an ideograph, which are items apart from the letters beside them.
EASTERN_SIGN = "eastern sign"
# Signs of no script, and small and wide digits: items apart from any letters.
SIGN, RAISED = "sign", "raised DIGITS"
KANA = "KANA"
# Old scripts, music, numerals and ideographs beyond the first 65,536 characters. Windows has one class for all of them,
# and the ideographs are apart here for the font that it takes where one lacks them.
ANCIENT, FAR_IDEOGRAPH = "ancient", "CJK beyond"
# What stands for no character, and those of private use.
UNASSIGNED, PRIVATE = "unassigned", "private use"
CONTROL, SELECTOR, WESTERN = "control", "variation selector", "LATIN"
HANGUL, SINHALA, KHMER, MYANMAR, MANDAIC = "HANGUL", "SINHALA", "KHMER", "MYANMAR", "MANDAIC"
SARA_AM = "\u0e33\u0eb3"  # Of Thai and Lao.
SARA_AM_SCRIPTS = frozenset(("THAI", "LAO"))  # The scripts that have it.
ARABIC_DIGITS = {
    name: "".join(map(chr, range(zero, zero + 10))) for name, zero in (("arabic-indic", 0x660), ("extended", 0x6F0))
}
# The scripts of India, by their Unicode names, and what the newest layout of each is called.
INDIAN = {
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
OWN_DIGITS = " DIGITS"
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
    (0x2427, 0x242A),
    (0x269E, 0x26A0),
    (0x2700, 0x2701),
    (0x27CB, 0x27CC),
    (0x27CD, 0x27CE),
    (0x2B4D, 0x2B50),
    (0x1F0BF, 0x1F0C0),
    (0x1F0E0, 0x1F100),
    (0x1F10B, 0x1F110),
    (0x1F12F, 0x1F130),
    (0x1F16A, 0x1F170),
    (0x1F19B, 0x1F1AE),
    (0x1F650, 0x1F680),
)
# What the names of letters that several scripts share begin with.
_SHARED = frozenset(("MODIFIER", "VEDIC"))
# The first words of names that take a second to say which script it is.
_SHARED_WORDS = frozenset(("OLD", "INSCRIPTIONAL", "MEROITIC"))
# The only scripts beyond the first 65,536 characters whose digits are apart from the letters.
_FAR_DIGITS_APART = frozenset(("OSMANYA", "AHOM"))
# The scripts that ``gdi_universal`` shapes: what fonts call each, and its blocks.
UNIVERSAL = {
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
BY_ROW = {
    row: name
    for name, (_, *blocks) in UNIVERSAL.items()
    for start, end in blocks
    for row in range(start >> 4, end >> 4)
}
# Those whose digits are apart from the letters.
DIGITS_APART = {
    script + OWN_DIGITS: zero
    for script, zero in (
        ("MONGOLIAN", 0x1810),
        ("LIMBU", 0x1946),
        ("SUNDANESE", 0x1BB0),
        ("LEPCHA", 0x1C40),
        ("SAURASHTRA", 0xA8D0),
        ("KAYAH LI", 0xA900),
    )
}
# Signs in blocks of others that Windows has among the old scripts.
_ANCIENT_SIGNS = "\ua92e\ua9cf"
# Soft hyphens, isolates and the anchors of annotations, which are signs of Latin too.
_WESTERN_FORMATS = "\xad\u2066\u2067\u2068\u2069\ufff9\ufffa\ufffb"
# Money of Bengal, Gujarat, Thailand, Israel and Vietnam, whose signs are apart from all others.
_APART_SIGNS = "\u09fb\u0af1\u0e3f\u20aa\u20ab"
_KHMER_DIGITS = "\u17d3\u17e0\u17e1\u17e2\u17e3\u17e4\u17e5\u17e6\u17e7\u17e8\u17e9"
IDEOGRAPHIC = "IDEOGRAPHIC"
# Signs of one script that others have too, and which. The dandas and stress signs of Devanagari are of all India.
SHARED_SIGNS = {
    **dict.fromkeys(
        (0x951, 0x952, 0x964, 0x965),
        {*INDIAN, "LIMBU", "SYLOTI NAGRI", "MEETEI MAYEK", "GRANTHA", "TAKRI", "MAHAJANI", "KHUDAWADI", "TIRHUTA"},
    ),
    **dict.fromkeys((*range(0x1802, 0x1806), 0x1808, 0x1809), {"PHAGS-PA"}),
}


def is_number(script):
    """Whether a script is one of digits, which don't join those of another."""
    return script == NUMBER or script in ARABIC_DIGITS or script.endswith(OWN_DIGITS)


def is_presentation_form(character):
    return 0xFB50 <= ord(character) < 0xFE00 or 0xFE70 <= ord(character) < 0xFEFF


@lru_cache(4096)
def script_of(character):
    """The script Uniscribe itemizes a character by. The digits of India and of Khmer are apart from the letters."""
    code, category = ord(character), unicodedata.category(character)
    _, shape, base, traits = KINDS[kind_of(code)]
    if traits & Trait.CONTROL:
        return CONTROL
    if traits & Trait.SELECTOR:
        return SELECTOR
    if shape == Shape.SPACE and code not in (0xA0, 0x3000):
        return SPACES
    if shape == Shape.MARK and base == LATIN:
        return COMMON
    if code >= 0x10000:
        for start, end, name in _FAR_BLOCKS:
            if start <= code < end:
                return name
    if category in ("Cn", "Co", "Cs"):
        return ANCIENT if code >= 0x10000 else PRIVATE if category == "Co" else UNASSIGNED
    for name, digits in ARABIC_DIGITS.items():
        if character in digits:
            return name
    if unicodedata.bidirectional(character) == "AN" and not 0x10D30 <= code < 0x10D40:
        return "arabic-indic"
    if 0x700 <= code < 0x750 or 0x860 <= code < 0x870:
        return SYRIAC
    if 0x600 <= code < 0x780 or 0x870 <= code < 0x900:
        return ARABIC
    if is_presentation_form(character):
        # Uniscribe draws these as they stand, like western letters. Only the signs among them are of the script.
        return WESTERN if category[0] == "L" or category == "Sc" else ARABIC
    if character in _KHMER_DIGITS:
        return KHMER + OWN_DIGITS
    for name, blocks in _BLOCKS.items():
        if any(start <= code < end for start, end in blocks):
            return name
    if script := BY_ROW.get(code >> 4):
        if character in _ANCIENT_SIGNS:
            return ANCIENT
        digits = script + OWN_DIGITS
        return digits if category == "Nd" and digits in DIGITS_APART else script
    if _is_eastern_sign(code, category):
        return EASTERN_SIGN
    if "0" <= character <= "9":
        return NUMBER
    if category[0] in "LNPS" and code > 0xA0:
        return _script_by_name(character, code, category)
    if category[0] == "M":
        name = unicodedata.name(character, "").removeprefix("COMBINING ")
        script = _named_script(name)
        if script == "KATAKANA-HIRAGANA":
            return KANA
        return script if script == IDEOGRAPHIC or script in _named_scripts() else WESTERN
    return WESTERN if "A" <= character <= "Z" or "a" <= character <= "z" or character in _WESTERN_FORMATS else NEUTRAL


def script_beside(code, before):
    """The script of one of ``SHARED_SIGNS`` after letters or digits of the script ``before``."""
    owner = before.removesuffix(OWN_DIGITS)
    return owner if owner in SHARED_SIGNS[code] else script_of(chr(code))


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
        return script_of(chr(int(letter[0], 16)))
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
    if category[0] == "L" and script not in _SHARED:
        return script or ("TANGUT" if 0x17000 <= code < 0x19000 else WESTERN)
    if category == "Nd" and (code < 0x10000 and script != SINHALA or script in _FAR_DIGITS_APART):
        return script + OWN_DIGITS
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
    return frozenset(map(_named_script, names)) - _SHARED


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
