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

Windows has one font for each script (``_FACES``). It draws with it what an
item has and the text's own font lacks, and the whole item if that font has no
layout for the script (``lacks_layout``) or not all ten of its digits
(``_ALL_TEN``). It scales that font so that neither its ascent nor its descent
falls short of the text's: the same ratio that brings either to the text's, the
smaller one, at least three quarters, and only when it differs from one by more
than about a fortieth. ``FontChoice`` finds the font: one of the caller's, or an
installed one that stands in for it. Without either, the text's own font draws
the item as well as it can, with a report.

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
from fractions import Fraction
from functools import cached_property, lru_cache
from itertools import accumulate, groupby, pairwise
from operator import add, itemgetter, sub
from typing import NamedTuple

from .bidi import VARIATIONS, combining, level_runs, mirrored, zero_width
from .budget import charge_bitmap_work
from .character_scripts import (
    ARABIC,
    ARABIC_DIGITS,
    BY_ROW,
    COMMON,
    CONTROL,
    DIGITS_APART,
    EMOJI,
    EMOJI_SIGNS,
    FAR_IDEOGRAPH,
    HANGUL,
    IDEOGRAPHIC,
    INDIAN,
    KANA,
    KHMER,
    MANDAIC,
    MYANMAR,
    NEUTRAL,
    NUMBER,
    OWN_DIGITS,
    SARA_AM,
    SARA_AM_SCRIPTS,
    SHARED_SIGNS,
    SIGN,
    SINHALA,
    SPACES,
    SYRIAC,
    UNIVERSAL,
    WESTERN,
    characters_in,
    is_number,
    is_presentation_form,
    script_beside,
    script_of,
)
from .characters import JOINERS, VARIATION_SELECTORS, WORD_JOINER, ZERO_WIDTH_SPACE
from .constants import ETO_OPAQUE, GM_ADVANCED, TA_BASELINE
from .face_metrics import character_glyph
from .joining import joining_type
from .mapping import rounded
from .numeric import float32, mul_div
from .objects import GlyphIndices, UnicodeText
from .opentype import MARK
from .shaping import attaches, circled, clusters, joining_forms, marked_letters, syriac_forms, uncircled
from .text import LANGUAGE_PACK_FACE, SYMBOL_FACE, SYMBOLIC
from .text_encoding import C1_CONTROLS, blank_control, is_control, lacked_controls, private_use
from .text_layout import TextAlignment, TextLayout, carried_space
from .uniscribe import BLANK, CHARACTER, Item, Kashida, glyph_output, insert_kashidas, space_item

# What it takes to lay out an item besides its characters, in units of ``charge_bitmap_work``. A byte
# of a file allows more, so that no file is refused for the text it holds.
ITEM_WORK = 60_000
BASELINE = TextAlignment(vertical=TA_BASELINE)
FALLBACK_FACE = LANGUAGE_PACK_FACE
# The ascent and descent of that font and the width of its missing glyph, in ems.
_FALLBACK_METRICS = Fraction(1888, 2048), Fraction(430, 2048), Fraction(580, 2048)
ARABIC_CHARSET = 178
# The fonts that Windows has for scripts, their digits and signs. It draws the others in ``FALLBACK_FACE``.
_FACES = {
    script.replace("_", " "): family
    for family, scripts in {
        "Ebrima": "ADLAM BAMUM ETHIOPIC NKO OSMANYA TIFINAGH VAI",
        "Gadugi": "CANADIAN CHEROKEE OSAGE",
        "Javanese Text": "JAVANESE",
        "Leelawadee UI": "BUGINESE KHMER LAO THAI",
        "Malgun Gothic": "HANGUL",
        "Microsoft Himalaya": "TIBETAN",
        "Microsoft New Tai Lue": "NEW",
        "Microsoft PhagsPa": "PHAGS-PA",
        "Microsoft Tai Le": "TAI_LE",
        "Microsoft Yi Baiti": "YI",
        "Mongolian Baiti": "MONGOLIAN",
        "Mv Boli": "THAANA",
        "Myanmar Text": "MYANMAR",
        "Nirmala UI": " ".join((*INDIAN, "SINHALA CHAKMA MEETEI_MAYEK OL SORA")),
        "Segoe UI": "ARMENIAN GEORGIAN HEBREW LISU",
        "Segoe UI Emoji": "emoji",
        "Segoe UI Historic": "BRAHMI COPTIC EGYPTIAN GLAGOLITIC GOTHIC IMPERIAL INSCRIPTIONAL_PAHLAVI "
        "INSCRIPTIONAL_PARTHIAN KHAROSHTHI MEROITIC_CURSIVE OGHAM OLD_ITALIC OLD_SOUTH OLD_TURKIC RUNIC SYRIAC",
        SYMBOL_FACE: "sign BRAILLE DESERET MATHEMATICAL",
    }.items()
    for script in scripts.split()
}
# Those for ideographs beyond U+FFFF, by the plane.
_FAR_FACES = {2: "SimSun-ExtB", 3: "SimSun-ExtG"}
# The signs that Windows draws in its own fonts for them even where a font has them, unless that has western letters.
# Others beside them, such as the arrow up and down, stay with the font.
_TAKEN_SIGNS = EMOJI_SIGNS | characters_in(
    "2015 2020-2021 203B 2044 207A-207B 208A-208B 2121 2190-2193 21D2 21D4 2200 2207 2212 221E 2225 2227-222A "
    "2234-2235 2261 22A5 2312 2329-232A 2460-2487 24EA-2503 250C 250F-2510 2513-2514 2517-2518 251B-251D 2520 "
    "2523-2525 2528 252B-252C 252F-2530 2533-2534 2537-2538 253B-253C 253F 2542 254B 25A0-25A1 25B2-25B3 25BC-25BD "
    "25C6-25C7 25CB 25CE-25CF 25EF 25FD-25FE 2605-260D 260F-2610 2612-2613 2619-261B 261F 2621 2624-2625 2627-2629 "
    "262B-262D 2630-2637 263D-263F 2641 2643-2647 2654-265E 266A 266D 266F 268A-268F 26C9-26CC 26D2 26D5-26D7 "
    "26DA-26DB 26DD-26DE 26E3 26E8 26EB-26EF 26F6 26FB-26FC 2701 2703-2704 2706-2707 270E 2710-2711 2713 2715 "
    "2717-271C 271E-2720 2722-2727 2729-2732 2735-2743 2745-2746 2748-274B 274D 274F-2752 2756 2758-275A 2761 "
    "2765-2767 2776-2794 2798-27A0 27A2-27AF 27B1-27BE 2B1C 2B50 2B55-2B59 1F000-1F0BE 1F0C1-1F0CE 1F0D0-1F0DF "
    "1F100-1F10A 1F110-1F12E 1F130-1F169 1F172-1F17D 1F180-1F18D 1F18F-1F190 1F200 1F203-1F219 1F21B-1F22E "
    "1F230-1F231 1F23B-1F24F 1F252-1F2FF 1F322-1F323 1F394-1F395 1F398 1F39C-1F39D 1F3F1-1F3F2 1F3F6 1F53E-1F548 "
    "1F54F 1F568-1F56E 1F571-1F572 1F57B-1F586 1F588-1F589 1F58E-1F58F 1F591-1F594 1F597-1F5A3 1F5A6-1F5A7 "
    "1F5A9-1F5B0 1F5B3-1F5BB 1F5BD-1F5C1 1F5C5-1F5D0 1F5D4-1F5DB 1F5DF-1F5E0 1F5E2 1F5E4-1F5E7 1F5E9-1F5EE "
    "1F5F0-1F5F2 1F5F4-1F5F9 1F6C6-1F6CA 1F6D3-1F6D4 1F6D8-1F6DB 1F6E6-1F6E8 1F6EA 1F6ED-1F6EF 1F6F1-1F6F2 "
    "1F6FD-1F7DF 1F7EC-1F7EF 1F7F1-1F8B1 1F900-1F90B 1F93B 1F946 1FA00-1FA6F"
)
SIGNS_TAKEN = "signs without western letters"
_WITH_EMOJI = frozenset(("segoe ui emoji", "segoe ui symbol"))
# The categories of arrows and symbols. Those before the arrows go as letters do.
_SIGNS = frozenset(("So", "Sm"))
_FIRST_SIGN = "\u2190"
# The spaces of a width of their own that stay with a font without them.
_FIRST_SIGN = "\u2190"
_WIDE_SPACES = frozenset(map(chr, range(0x2000, 0x200B)))
_ORDINARY_DIGITS = range(ord("0"), ord("9") + 1)
# The letters of Syriac that Uniscribe doesn't join, to each other or to those beside them.
_UNJOINED = dict.fromkeys(range(0x860, 0x870), "\u0621")
# The letters that a font needs both of, or Windows draws a script in another, unless it has substitutions for Thai.
_BOTH_LETTERS = {"THAI": (0xE01, 0xE02), "HEBREW": (0x5D0, 0x5D1)}
# The scripts that any layout in a font is enough for, even one that does nothing.
_ANY_LAYOUT = frozenset(("SINHALA", "TIBETAN", "MONGOLIAN", "PHAGS-PA"))
# The digits that Windows takes from another font unless a font has all ten, by the first of them. It takes only those
# that are missing for Sinhala, Tibetan, Myanmar, N'Ko and Balinese.
_ALL_TEN = {zero: script for script, zero in DIGITS_APART.items()} | {
    zero: script + OWN_DIGITS
    for script, zero in (
        *zip(INDIAN, range(0x966, 0xDE6, 0x80), strict=True),
        ("THAI", 0xE50),
        ("LAO", 0xED0),
        (KHMER, 0x17E0),
    )
}
# Hangul with a mark of others, which Windows does not shape, but draws as it does kana, where a font lacks some of it.
ACCENTED_HANGUL = "accented Hangul"
# Where a mark after a letter doesn't make an item one that needs layout.
_WITH_LOOSE_MARKS = frozenset((WESTERN, "CJK", FAR_IDEOGRAPH, KANA, "BOPOMOFO", IDEOGRAPHIC, ACCENTED_HANGUL))
_EASTERN = _WITH_LOOSE_MARKS - {WESTERN}
# The marks for voice and for tone of East Asia, which have no width whatever the font says.
_EASTERN_MARKS = frozenset("\u302a\u302b\u302c\u302d\u302e\u302f\u3099\u309a")
_TONES_OF_HANGUL = "\u302e\u302f"
# Digits and punctuation, which join the items beside them.
_WEAK = NEUTRAL, NUMBER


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
    """The script of each character by itself, but for signs of several scripts that of the letters before them."""
    scripts, latest = [], ""
    for character in whole_characters(characters):
        shared = ord(character) in SHARED_SIGNS
        script = script_beside(ord(character), latest) if shared else script_of(character)
        latest = latest if script in (SPACES, *_WEAK) else script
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
        if (
            script in ARABIC_DIGITS
            or character > "\uffff"
            or is_presentation_form(character)
            or (engine and engine.joins)
        ):
            return True
        if script == COMMON or (script == NUMBER and lacking(character, script, face)):
            return True
        if character in _EASTERN_MARKS and (face.turned is not None or not face.cmap.get(ord(character))):
            return True
        if not face.outline and (zero_width(character) or character == WORD_JOINER):
            return True
        if engine:
            if _is_mark(character) or character in SARA_AM:
                return True
            others.add(script)
    if others and not VARIATION_SELECTORS.isdisjoint(characters):
        return True
    ruled = face.outline and any(ENGINES[script].tag in face.substituted_scripts for script in others & SARA_AM_SCRIPTS)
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
        ENGINES[script].syllables and script != HANGUL and not lacks_layout(script, face) for script in others
    )
    if spaced and (any(map(_is_jamo, characters)) or laid_out):
        return True
    # Beside Thai the letters of Hebrew lie at the near ends of their advances.
    ordered = others & SARA_AM_SCRIPTS or any(_replaces(engine, face) for engine in (ENGINES["HEBREW"], WESTERN_ENGINE))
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
    if script == CONTROL or script in ARABIC_DIGITS:
        return None
    engine = PLAIN_ENGINES.get(script, WESTERN_ENGINE)
    marked = any(zero_width(one) or (_is_mark(one) and script not in _WITH_LOOSE_MARKS) for one in text[1:])
    used = engine.tag in face.substituted_scripts or marked or script in (SIGN, EMOJI)
    return engine if used and engine.shaper(face) else None


def lacking(character, script, face):
    """What a face lacks, for which Windows draws a character that it has in another, None if nothing."""
    if script == ARABIC and ENGINES[ARABIC].shaper(face) is None:
        return "no Arabic layout"
    if script in ARABIC_DIGITS:
        whole = all(face.cmap.get(ord(digit)) for digit in ARABIC_DIGITS[script]) if face.outline else True
        return None if whole else f"not all {script} digits"
    if not face.outline:
        return None
    if script == NUMBER and WESTERN_ENGINE.tag in face.substituted_scripts:
        return None if all(map(face.cmap.get, _ORDINARY_DIGITS)) else "not all ordinary digits"
    if (zero := ord(character) - unicodedata.digit(character, 0)) in _ALL_TEN:
        whole = all(map(face.cmap.get, range(zero, zero + 10)))
        return None if whole else f"not all {_ALL_TEN[zero].title()}"
    # The digits of Myanmar need no layout, and those of Sinhala do, though they are items apart from the letters.
    if script == SINHALA + OWN_DIGITS:
        script = SINHALA
    if script in ENGINES and (script != MYANMAR or not character.isdecimal()) and lacks_layout(script, face):
        return f"no {script.title()} layout"
    return SIGNS_TAKEN if _takes_sign(character, face) else None


def lacks_layout(script, face):
    """Whether Windows doesn't draw the letters of a script in a face, for want of what it needs for them."""
    engine = ENGINES.get(script)
    if script in _BOTH_LETTERS:
        ruled = script == "THAI" and engine.tag in face.substituted_scripts
        return not ruled and not all(map(face.cmap.get, _BOTH_LETTERS[script]))
    if script in _ANY_LAYOUT:
        return engine.tag not in face.layout_scripts
    if script == "THAANA":
        return engine.tag not in face.substituted_scripts or engine.tag not in face.positioned_scripts
    if script in INDIAN:
        from .gdi_indic import has_forms

        return engine.shaper(face) is None or not has_forms(face, engine.tag)
    return bool(engine) and engine.needs_layout and engine.shaper(face) is None


def _takes_sign(character, face):
    """Whether Windows takes a sign from its own fonts for them though ``face`` has it.

    It leaves those fonts alone, and any with western letters, which it tells by the letter b. A font of whole pixel
    advances, which has four others, keeps its hyphens, dashes and letterlike signs.
    """
    if face.family.casefold() in _WITH_EMOJI or not face.cmap.get(ord(character)) or face.cmap.get(ord("b")):
        return False
    return character in _TAKEN_SIGNS or (
        ord(character) in SYMBOLIC and not face.whole_advances and not zero_width(character)
    )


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


class FontChoice:
    """The fonts for the characters of a text that Windows doesn't draw in the text's own.

    Windows has one for each script. Where that isn't there, another that has the letters stands in for it.
    """

    def __init__(self, fonts, request, face, characters, cmap):
        self.fonts, self.request, self.face = fonts, request, face
        self.cmap = cmap
        self.whole = whole_characters(characters)
        self.scripts = _scripts_along(characters)
        self._found = {}

    def other(self, character, script, moved=False):
        """The family and face that draw a character of an item of a script, None where the text's own does.

        One that is ``moved`` goes to another with a mark on it, though the text's own has it.
        """
        key = character, script, moved
        if key not in self._found:
            self._found[key] = self._find(*key)
        return self._found[key]

    def _find(self, character, script, moved):
        fonts, request, code, engine = self.fonts, self.request, ord(character), ENGINES.get(script)
        has, lack = not moved and self.cmap.get(code), lacking(character, script, self.face)
        if has and not lack:
            return None
        family = self._family(character, script)
        if lack == SIGNS_TAKEN:
            face = fonts.installed_face(family, replace(request, charset=1))
            if face is None:
                fonts.report_unshaped(request, self.face, lack)
            return (family, face) if face and face.cmap.get(code) else None
        if not lack and not engine and self.face.outline and character < "\U00010000":
            if fonts.filling_face(request, self.face, code):
                return None
            return fonts.lent_face(request, family, (code,)) or fonts.stand_in_face(request, (code,))
        beside = {
            ord(one)
            for one, own in zip(self.whole, self.scripts, strict=True)
            if own == script and self._family(one, own) == family and not _is_any_mark(one)
        }

        def lays_out(face):
            return not lacking(character, script, face) and (engine is None or engine.shaper(face) is not None)

        filling = None if has else fonts.filling_face(request, self.face, code)
        if filling and lays_out(filling):
            return filling.family, filling
        for able in (lays_out,) if has else (lays_out, None):
            for codes in (beside or (code,), (code,)):
                found = fonts.lent_face(request, family, codes, able, kept=bool(has))
                if found := found or fonts.stand_in_face(request, codes, able):
                    return found
        if has:
            fonts.report_unshaped(request, self.face, lack)
        else:
            fonts.report_missing(request, self.face)
        return None

    @staticmethod
    def _family(character, script):
        if script == FAR_IDEOGRAPH:
            return _FAR_FACES.get(ord(character) >> 16, FALLBACK_FACE)
        return _FACES.get(script.removesuffix(OWN_DIGITS), FALLBACK_FACE)

    def takes_another(self):
        """Whether the language pack looks through the text for what an outline font lacks, and some comes from another.

        It leaves the text of a font whose advances are whole pixels to GDI, which draws the font's glyph 0, but not one
        with a sign such as an arrow. In a font that substitutes Latin glyphs it also draws the wide spaces that the
        font lacks, as the ordinary one.
        """
        face = self.face
        if not face.symbol and lacked_controls(self.whole, face.cmap):
            return True
        along = dict.fromkeys(zip(self.whole, self.scripts, strict=True))
        lacked = [(one, script) for one, script in along if _lacks(one, face)]
        left = face.symbol or face.turned is not None
        if face.whole_advances and _TAKEN_SIGNS.isdisjoint(self.whole):
            left |= not any(script in _EASTERN for _, script in lacked)
        spaces = _WIDE_SPACES if WESTERN_ENGINE.tag in face.substituted_scripts else ()
        if not left and not lacked and any(one in spaces and not face.cmap.get(ord(one)) for one, _ in along):
            return True
        if left:
            lacked = [
                (one, script)
                for one, script in lacked
                if script in (HANGUL, EMOJI) or (script == SIGN and one >= _FIRST_SIGN)
            ]
        for one, script in lacked:
            if self.fonts.filling_face(self.request, face, ord(one)):
                continue
            # GDI finds what needs no layout by itself where Windows' own font for it isn't there.
            simple = script not in ENGINES
            if simple and self.fonts.lent_face(self.request, self._family(one, script), (ord(one),)):
                return True
            if not simple and self.other(one, script):
                return True
        return any(self.other(one, script) for one, script in along if script != NUMBER and face.cmap.get(ord(one)))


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


def itemize(characters, clusters):
    """The items of one level's clusters, in logical order: each its script and its characters' indices.

    Spaces join the item before them, and so do punctuation and European digits, or failing one the item after. Between
    two scripts these divide after the last space, if anything follows it. Hangul takes spaces alone, and digits don't
    join those of another script.
    """
    items = []
    for indices, script in clusters:
        before, owner = items[-1] if items else (CONTROL, None)
        joins = script in (before, SPACES) or (before == SPACES and not is_number(script))
        if joins and CONTROL not in (before, script):
            owner.extend(indices)
            items[-1] = before if script == SPACES else script, owner
        else:
            items.append((script, [*indices]))
    return _with_neutrals(characters, items)


def _with_neutrals(characters, items):
    """Give punctuation and digits to the items beside them; see ``itemize``."""
    joined, place = items[:1], 1
    while place < len(items):
        script, members = items[place]
        place += 1
        if script in _WEAK:
            while place < len(items) and items[place][0] in _WEAK:
                script, members = _stronger(script, items[place][0]), members + items[place][1]
                place += 1
            after = items[place][0] if place < len(items) else None
            before, owner = joined[-1]
            if after and _join(before, script) and _join(script, after) and not _join(before, after):
                spaces = [at for at, index in enumerate(owner[-1:] + members) if _divides(characters[index])]
                kept = spaces[-1] if spaces else len(members)
                items[place] = after, members[kept:] + items[place][1]
                members = members[:kept]
                if not members:
                    continue
        before, owner = joined[-1]
        if _join(before, script):
            joined[-1] = _stronger(before, script), owner + members
        else:
            joined.append((script, members))
    return joined


def _divides(character):
    """Whether two items may divide after a character between them."""
    return character == ZERO_WIDTH_SPACE or script_of(character) == SPACES


def _join(before, after):
    """Whether two adjoining items make one."""
    if before == after:
        return before != CONTROL
    if NUMBER in (before, after) and is_number(before) and is_number(after):
        return False
    return any(one in _WEAK for one in (before, after)) and not {HANGUL, CONTROL} & {before, after}


def _stronger(before, after):
    """The script of an item made of two."""
    return after if before == NEUTRAL or (before == NUMBER and after not in _WEAK) else before


def text_items(characters, reversed_reading=False):
    """The items of a text, the levels from left to right: each its script, its characters' indices and whether it is
    read from the right."""
    return [
        (*item, backward)
        for backward, clusters in level_runs(characters, reversed_reading)
        for item in itemize(characters, clusters)
    ]


@lru_cache(256)
def is_one_item(characters) -> bool:
    """Whether GDI measures a text in one piece: it is one item at most."""
    printed = characters.isascii() and characters.isprintable()
    return printed or len(text_items(characters)) == 1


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
    return _joined_glyphs(strike, shaper, text, backward, lambda text: syriac_forms(text.translate(_UNJOINED)))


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


class _Engine(NamedTuple):
    """What shapes the items of a script."""

    # What fonts call the script.
    tag: str
    # Gives the glyphs of an item and where each character's cluster starts, from its strike, the face's shaper for
    # the tag, the text and whether it reads right to left.
    glyphs: Callable
    # Whether Windows takes the letters from another face where one has no layout for the script.
    needs_layout: bool = False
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


def _syllables(tag, needs_layout=False):
    """The engine of a script whose letters and signs make syllables, which ``gdi_indic`` finds by its tag."""

    def glyphs(strike, shaper, text, backward):
        from . import gdi_indic

        return gdi_indic.glyphs(strike, shaper, text, tag, backward)

    return _Engine(tag, glyphs, needs_layout, syllables=True)


# The scripts whose items are shaped; those of others take the glyph of each character.
ENGINES = {
    ARABIC: _Engine("arab", _joined_glyphs, True, joins=True),
    SYRIAC: _Engine("syrc", _syriac_glyphs, True, joins=True),
    "HEBREW": _Engine("hebr", _apart("hebrew")),
    "THAANA": _Engine("thaa", _apart("thaana"), True),
    "THAI": _Engine("thai", _apart("thai")),
    "LAO": _Engine("lao ", _apart("lao")),
    **{script: _syllables(tag, True) for script, tag in (*INDIAN.items(), (SINHALA, "sinh"), (KHMER, "khmr"))},
    MYANMAR: _syllables("mym2"),
    HANGUL: _syllables("hang"),
    **{
        script: _syllables(tag, script in ("MONGOLIAN", "PHAGS-PA", "TIBETAN"))
        for script, (tag, *_) in UNIVERSAL.items()
    },
}
# What a face's layout does for letters that stand as they are without one, by the script of an item. Windows doesn't
# apply what a face has for Coptic, Vai, Gothic or Deseret: they get its rules for Latin, like all others.
PLAIN_ENGINES = {
    script: _Engine(tag, _apart("latin"), wide_marks=False)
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
WESTERN_ENGINE = _Engine("latn", _apart("latin"), wide_marks=False)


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
        self.choice = FontChoice(context.fonts, request, run.face, characters, self.strike.cmap)
        self._others = {}
        runs = level_runs(characters, reversed_reading)
        self.items = [item for backward, clusters in runs for item in self._items(backward, clusters)]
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
        universal = any(ord(character) >> 4 in BY_ROW for character in self.whole)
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

    def _items(self, backward, clusters):
        """The items of one level, in visual order."""
        items = []
        for script, members in itemize(self.characters, clusters):
            if script == CONTROL:
                items += self._control_items(backward, members)
            elif script == HANGUL and any(_is_foreign_mark(self.whole[index]) for index in members):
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
                along, mark = pieces[-1][1], self._other(self.whole[index], script)
                if along and lacked and (letter := self._other(self.whole[along[0]], script, moved=True)):
                    pieces[-1] = letter, along
                if along and mark and mark is not pieces[-1][0]:
                    pieces.append((mark, [index]))
                    continue
            if pieces and missing in (None, pieces[-1][0]):
                pieces[-1][1].append(index)
            else:
                pieces.append((missing or False, [index]))
        return [
            self._shape_controls(backward, indices)
            if missing == CONTROL
            else self._shape(backward, script, missing, indices)
            for missing, indices in pieces
        ]

    def _missing(self, script, index):
        """Whether the fallback face draws a character, or the strike of another that does.

        None where it goes with the one before it.
        """
        character = self.whole[index]
        if character > "\uffff" and self.characters[index] >= "\udc00":
            return None
        if lacking(character, script, self.strike.face):
            return self._other(character, script)
        if self.strike.face.outline and lacked_controls(character, self.strike.cmap):
            return CONTROL  # A form feed, which is text otherwise.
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
        return self._other(character, script) if lacked or not letter else False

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
        elif character in VARIATION_SELECTORS:
            return False
        other = self._other(character, script)
        return other if other and (engine is None or other.cmap.get(ord(character))) else False

    def _shape(self, backward, script, missing, indices):
        text = "".join(self.characters[index] for index in indices)
        strike, engine = missing or self.strike, ENGINES.get(script)
        if engine and engine.syllables and not missing and strike.face.outline:
            letters = [ord(one) for one in whole_characters(text) if not (_is_any_mark(one) or zero_width(one))]
            if letters and not any(map(strike.cmap.get, letters)):
                engine = None  # The engine would hide letters that no font has.
        shaper = engine and engine.shaper(strike.face)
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
        enough = engine and (not engine.needs_layout or script in _ANY_LAYOUT and not lacks_layout(script, strike.face))
        if shaper or enough:
            item = self._shape_with(engine, shaper, strike, text, indices, backward)
            item.ruled = ruled or script in SARA_AM_SCRIPTS
            return item
        if script == CONTROL:
            alone = not all(strike.cmap.get(ord(character)) for character in text)
            if strike.face.outline or backward or not alone or all(map(zero_width, text)):
                return self._shape_plain(strike, text, indices, backward, control=True, alone=alone)
        elif (
            backward
            or script in (COMMON, *ARABIC_DIGITS)
            or (
                "latn" in strike.face.substituted_scripts
                and not any(_lacks(one, strike.face) for one in whole_characters(text))
                and not (script in _EASTERN and any(map(_is_mark, text)))
            )
            or (script not in ENGINES or script in UNIVERSAL)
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
        """An item that a script's engine shapes, by cached widths and the face's GPOS table.

        The selector of a variation that the face lacks goes with the character before it, and leaves no trace.
        """
        kept = [
            at for at, one in enumerate(text) if not at or one not in VARIATION_SELECTORS or strike.cmap.get(ord(one))
        ]
        shaped, starts = engine.glyphs(strike, shaper, "".join(text[at] for at in kept), backward)
        if len(kept) < len(text):
            starts = [starts[bisect_right(kept, at) - 1] for at in range(len(text))]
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

    def _control_items(self, backward, indices):
        """The items that control characters make: those that the run's face lacks come from another font."""
        if not self.strike.face.outline:
            return [self._shape(backward, CONTROL, False, indices)]
        cmap, pieces = self.strike.cmap, []
        for index in indices:
            character = self.characters[index]
            # One without a width goes along with those beside it.
            lacked = None if blank_control(character, cmap) else bool(lacked_controls(character, cmap))
            if pieces and (None in (lacked, pieces[-1][0]) or lacked == pieces[-1][0]):
                pieces[-1] = pieces[-1][0] or lacked, [*pieces[-1][1], index]
            else:
                pieces.append((lacked, [index]))
        return [
            self._shape_controls(backward, piece) if lacked else self._shape(backward, CONTROL, False, piece)
            for lacked, piece in pieces
        ]

    def _shape_controls(self, backward, indices):
        """Control characters that the run's face lacks, from the font for what others lack.

        That has the missing glyph for U+007F, but takes the others from the first link of it, as they are not in it
        either. The link has signs half an em wide for them, and an empty one of an em for U+0001. Without these fonts
        the characters are blank.
        """
        text = "".join(self.characters[index] for index in indices)
        own, fonts = self.strike, self.context.fonts
        face = fonts.control_face(own.request, own.face)
        lacked = lacked_controls(text, face.cmap) if face else text
        known = set(lacked) <= {"\x7f", *C1_CONTROLS}
        if face and known:
            return self._shape_plain(
                self._lent(FALLBACK_FACE, face, 0), text, indices, backward, control=True, alone=True
            )
        if face:
            whole = self._lent(FALLBACK_FACE, face, 0, whole=True)
            links = fonts.fallback_faces(whole.request, face, lacked)
            if all(any(one.cmap.get(ord(character)) for one in (face, *links)) for character in lacked):
                return self._shape_raw(whole, text, indices)
        character_glyph(own.face, lacked[0], fonts.missing_glyph)  # An error if the caller asked for that.
        fonts.report_missing(own.request, own.face)
        item = self._shape_plain(own, " " * len(text), indices, backward, alone=True)
        item.advances = self._control_widths(text[::-1] if backward else text, known)
        item.width = sum(item.advances)
        return item

    def _control_widths(self, text, scaled):
        """The widths of control characters in Windows' own fonts for them, where these are not there."""
        own, metrics, escapement = self.strike, _FALLBACK_METRICS, self.strike.request.escapement
        level = not (self.context.mapping.rotated or escapement % 3600) and own.scale[1] > 0
        em = Fraction(sum(own.cell)) / sum(metrics[:2])
        if scaled:
            size = abs(own.face.em_height(own.request.height)) or em
            if level:
                cell = [math.ceil(size * metric) for metric in metrics[:2]]  # As its hints and tables have it.
            elif self.context.runs_sideways(escapement):
                # Like the cell of any font that is turned by a quarter; see ``FontFace``.
                sixteenths = (rounded(16 * size * (metric + Fraction(1, 64))) for metric in metrics[:2])
                cell = [math.ceil(Fraction(one, 16)) for one in sixteenths]
            else:
                cell = [rounded(size * metric) for metric in metrics[:2]]
            em = int(size * fallback_ratio(own.cell, cell) / 1024)
            return [0 if blank_control(one, own.cmap) else rounded(em * metrics[2]) for one in text]
        full = int(em) if level else rounded(em)  # Hinting makes some a pixel wider or narrower in level text.
        half = rounded(Fraction(full, 2))
        # The first of those fonts draws the last of these, which GDI looks for in no other.
        last = len(text.rstrip(C1_CONTROLS))
        return [full if one == "\x01" else half for one in text[:last]] + [rounded(em * metrics[2])] * (
            len(text) - last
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
            apart = script_of(cluster[0]) in (*_EASTERN, HANGUL) and len(whole) == len(cluster)
            for at, character in enumerate(cluster):
                starts.append(len(letters) + (at if apart and "\u0300" <= character <= "\u036f" else 0))
            letters += whole
        kinds = {script_of(one) for one in letters if not _is_any_mark(one)}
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

    def _other(self, character, script, moved=False):
        """The strike of the face that draws a character in place of the run's own, False where that does.

        One that lacks the character too is as high as the run's whole cell, and GDI takes the character from a link.
        """
        found = self.choice.other(character, script, moved)
        if found is None:
            return False
        family, face = found
        charset = ARABIC_CHARSET if script == ARABIC else 0 if family == FALLBACK_FACE else 1
        whole = script in _EASTERN or (script not in ENGINES and not face.cmap.get(ord(character)))
        strike = self._lent(family, face, charset, whole)
        if whole and not face.cmap.get(ord(character)) and not _EASTERN_MARKS.isdisjoint(self.whole):
            for link in self.context.fonts.fallback_faces(strike.request, face, {character}):
                if link.outline and link.cmap.get(ord(character)):
                    if (key := (link.family, link, whole)) not in self._others:
                        request = replace(self.context.link_request(strike.request, face, link), face_name=link.family)
                        self._others[key] = Strike(self.context, request, link, True, strike)
                    return self._others[key]
        return strike

    def _lent(self, family, face, charset, whole=False):
        """The strike of a face in place of the run's own, scaled to it or as high as its ``whole`` cell."""
        if (key := (family, face, whole)) not in self._others:
            own = self.strike
            request = replace(own.request, face_name=family, charset=charset, underline=False, strikeout=False)
            if whole:
                self._others[key] = Strike(self.context, replace(request, height=sum(own.cell), width=0), face, True)
            else:
                self._others[key] = self._scaled(request, face)
        return self._others[key]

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
                found = self.context.fonts.lent_face(self.strike.request, FALLBACK_FACE, (ord(" "),))
                blank = self._lent(*found, 0) if found else strike
                space = context.plain_text(point, UnicodeText(" "), blank, alignment, (0,))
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
        # Windows looks before the first item in memory to tell this, so it takes a text such as two signs of
        # two kinds for one of several calls, which can move its end by a pixel. We do not copy that.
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
