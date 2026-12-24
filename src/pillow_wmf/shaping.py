"""Arabic shaping as Uniscribe applies it for the language pack.

Uniscribe shapes Arabic only from a face whose GSUB table has an ``arab``
script; GDI draws Arabic from another face otherwise. Within a run of one
bidirectional level, in logical order, each character takes its cmap glyph
and the joiners and other zero-width characters the font's blank glyph. The Unicode joining
analysis then gives each joining letter its isolated, initial, medial or
final form feature. ZWJ and the tatweel join; ZWNJ, non-joining characters
and run ends break joining; marks of the Arabic and Syriac blocks and a few
generic ones (``attaches``) are passed over.

The script's default language system supplies the lookups. Features apply in
stages, each finished before the next begins: ccmp and locl; the joining
forms together; then rlig, rclt, calt, liga and mset together. The language
system's required feature joins every stage. Within a stage, lookups apply in
lookup list order, each to the glyphs whose features enable it, skipping the
glyph classes its flags ignore. Single, multiple, alternate (the first
alternate), ligature, contextual, chaining and reverse chaining
substitutions are supported, directly or through extension subtables.

A glyph the GDEF table classes as a mark has no advance, nor has a joiner's
blank glyph. Without a GDEF glyph class definition, a glyph mapped from a
nonspacing mark counts as a mark.

The combining marks after a letter first take the order of Unicode's Arabic
mark transient reordering (UTR #53): shadda, then the other marks by
combining class, with the hamzas and other modifier marks that begin the
marks below the letter, then those above it, moved to the front. A combining
grapheme joiner keeps the marks on its two sides apart.

Such a mark belongs to the cluster of the letter before it. Each
cluster's first glyph carries its character's justification class
(``uniscribe.justification_class``); other glyphs do not stretch.
"""

import unicodedata
from dataclasses import dataclass
from itertools import chain, groupby, takewhile

from .bidi import zero_width
from .characters import CIRCLE, GRAPHEME_JOINER, is_mark
from .joining import joining_type
from .opentype import MARK, Entry
from .positioning import ArabicPositioner
from .substitution import Substitutions
from .uniscribe import SEEN, justification_class

STAGES = (
    ("ccmp", "locl"),
    ("isol", "fina", "fin2", "fin3", "medi", "med2", "init"),
    ("rlig", "rclt", "calt", "liga", "mset"),
)
_GLOBAL = frozenset(("ccmp", "locl", "rlig", "rclt", "calt", "liga", "mset"))


# Combining marks that modify their letter, by UTR #53.
_MODIFIERS = frozenset(map(chr, (0x654, 0x655, 0x658, 0x6DC, 0x6E3, 0x6E7, 0x6E8, 0x8CA, 0x8CB, 0x8CD, 0x8CE, 0x8CF)))
_MODIFIERS |= frozenset("\u08d3\u08f3")
# The generic marks Uniscribe's Arabic engine knows, from their use in Syriac.
_TRANSPARENT = frozenset("\u0303\u0304\u0307\u0308\u030a\u0323\u0324\u0325\u032d\u032e\u0330\u0331\u034f")
_SHADDA, _BELOW, _ABOVE = 33, 220, 230


@dataclass(slots=True)
class ShapedGlyph(Entry):
    """A glyph of a shaped run: also whether it advances, its justification class and how far its engine moves it."""

    advances: bool = True
    kind: int = 0
    right: int = 0

    @property
    def mark(self):
        return self.mark_class == MARK


def attaches(character):
    """Whether a character is a mark that joins the cluster before it and lets letters join across it.

    Of the characters outside the Arabic and Syriac blocks Uniscribe counts
    only these few: other combining marks and the zero-width spaces break
    joining.
    """
    if joining_type(character) != "T":
        return False
    return 0x600 <= ord(character) < 0x780 or 0x870 <= ord(character) < 0x900 or character in _TRANSPARENT


def _joining(character):
    kind = joining_type(character)
    return "U" if kind == "T" and not attaches(character) else kind


def joining_forms(text):
    """Each character's form feature from its neighbours' joining types, or None where it takes none."""
    types = [_joining(character) for character in text]
    forms = [None] * len(text)
    previous = None
    for index, kind in enumerate(types):
        if kind == "T":
            continue
        if kind in ("D", "R", "L"):
            after = next((types[at] for at in range(index + 1, len(types)) if types[at] != "T"), None)
            before = previous in ("D", "L", "C") and kind in ("D", "R")
            ahead = after in ("D", "R", "C") and kind in ("D", "L")
            forms[index] = "medi" if before and ahead else "fina" if before else "init" if ahead else "isol"
        previous = kind
    return forms


ALAPH = "\u0710"
# Unicode's joining group of Dalath and Rish.
DALATH_RISH = frozenset("\u0715\u0716\u072a\u072f")


def syriac_forms(text):
    """``joining_forms`` as Uniscribe and DirectWrite take it for Syriac.

    No letter takes its isolated form. Alaph, which joins only the letter
    before it, takes forms of its own: med2 where it joins that letter and
    another letter follows, fin3 at the end of a word after Dalath or Rish,
    which do not join it, and fin2 at the end of a word after another letter
    that does not join it. An Alaph after nothing but others has neither.
    """
    forms = joining_forms(text)
    letters = [index for index, character in enumerate(text) if _joining(character) != "T"]
    # Whether the word has only had Alaphs so far.
    alaphs = True
    for place, index in enumerate(letters):
        after = letters[place + 1] if place + 1 < len(letters) else None
        followed = after is not None and _joining(text[after]) != "U"
        if text[index] == ALAPH and forms[index] == "fina":
            forms[index] = "med2" if followed else "fina"
        elif text[index] == ALAPH and forms[index] == "isol":
            unformed = alaphs or followed
            forms[index] = None if unformed else "fin3" if text[letters[place - 1]] in DALATH_RISH else "fin2"
        elif forms[index] == "isol":
            forms[index] = None
        alaphs = _joining(text[index]) == "U" or alaphs and text[index] == ALAPH
    return forms


def _ordered_marks(marks):
    """A sequence of combining marks in the order they are shaped."""
    front, rest = {_BELOW: [], _ABOVE: []}, []
    for kind, group in groupby(
        sorted(marks, key=lambda mark: (unicodedata.combining(mark) != _SHADDA, unicodedata.combining(mark))),
        key=unicodedata.combining,
    ):
        group = list(group)
        if kind in front:
            front[kind] = list(takewhile(_MODIFIERS.__contains__, group))
            group = group[len(front[kind]) :]
        rest += group
    return [*front[_BELOW], *front[_ABOVE], *rest]


def ordered_text(text):
    """``text`` with the combining marks after each letter in the order they are shaped."""
    result = []
    for marked, group in groupby(text, key=lambda c: c != GRAPHEME_JOINER and bool(unicodedata.combining(c))):
        characters = list(group)
        result += _ordered_marks(characters) if marked else characters
    return "".join(result)


def circled(text):
    """``text`` with a dotted circle under each mark that begins it. Syriac's abbreviation mark needs none."""
    marks = list(takewhile(lambda c: attaches(c) and is_mark(c), text))
    return "".join(CIRCLE + mark for mark in marks) + text[len(marks) :]


def uncircled(starts, shown, text):
    """Of the clusters of ``shown``, a ``circled`` text, those of the text's own characters."""
    circles = (len(shown) - len(text)) * 2
    return [*starts[1:circles:2], *starts[circles:]]


def marked_letters(text):
    """The places of each letter of ``text`` with those of the marks after it."""
    groups = []
    for index, character in enumerate(text):
        if groups and attaches(character):
            groups[-1].append(index)
        else:
            groups.append([index])
    return groups


def clusters(shaped, attached):
    """The glyph each character's cluster starts at. ``attached`` tells which characters belong to the one before."""
    starts = {member: at for at, glyph in enumerate(shaped) for member in glyph.members}
    result, base, last, mark = [], 0, 0, -1
    for at, joined in enumerate(attached):
        last = max(last, starts.get(at, last))
        if joined:
            mark = last
        elif last != mark:
            base = last
        result.append(base)
    return result


def divide_ligatures(entries):
    """Give the characters of a ligature that a later rule makes several glyphs of to one of these each."""
    for at, entry in enumerate(entries):
        for copy in entries[at + 1 :] if len(entry.members) > 1 else ():
            if copy.members or len(entry.members) < 2:
                break
            entry.members, copy.members = entry.members[:1], entry.members[1:]
            entry, copy.cluster = copy, copy.members[0]


class ArabicShaper(Substitutions):
    """The face's Arabic substitutions.

    ``positioner`` is the face's GPOS positioning of Arabic, if any;
    ``extenders`` are the kashida glyphs its JSTF table names for Arabic.
    """

    FEATURES = frozenset(chain(*STAGES))
    positioner = None
    extenders = ()

    @classmethod
    def read(cls, font, script):
        """The face's shaper of a joined script, by its OpenType tag, or None when its GSUB table lacks that."""
        if not cls.supports(font, (script,)):
            return None
        shaper = cls(font, (script,))
        if ArabicPositioner.supports(font, (script,)):
            shaper.positioner = ArabicPositioner(font, (script,))
        if "JSTF" in font:
            for record in font["JSTF"].table.JstfScriptRecord:
                if record.JstfScriptTag == script and record.JstfScript.ExtenderGlyph is not None:
                    names = record.JstfScript.ExtenderGlyph.ExtenderGlyph
                    shaper.extenders = tuple(filter(shaper._has, names[:10]))
        return shaper

    def shape(self, text, cmap, blank, forms=joining_forms):
        """The glyphs of one run of logical ``text`` in logical order. ``forms`` gives each character's form feature."""
        text = ordered_text(text)
        forms = forms(text)
        glyphs = [blank if zero_width(character) else cmap.get(ord(character), 0) for character in text]
        entries = self.substituted(text, glyphs, forms)
        divide_ligatures(entries)
        return [
            ShapedGlyph(
                entry.glyph,
                entry.cluster,
                entry.features,
                entry.mark_class,
                entry.members,
                advances=entry.mark_class != MARK and not zero_width(text[entry.cluster]),
                kind=self._kind(entry, text, forms),
            )
            for entry in entries
        ]

    def substituted(self, text, glyphs, forms):
        """What becomes of the glyphs of single characters, which take the given forms."""
        buffer = []
        for index, (character, glyph, form) in enumerate(zip(text, glyphs, forms, strict=True)):
            features = _GLOBAL | ({form} if form else set())
            buffer.append(Entry(glyph, index, frozenset(features), self.glyph_class(glyph, character), (index,)))
        for stage in STAGES:
            enabled = {}
            for tag in stage:
                for lookup in self.features.get(tag, ()):
                    enabled.setdefault(lookup, set()).add(tag)
            for lookup in self.required:
                enabled.setdefault(lookup, set()).update(_GLOBAL)
            for lookup in sorted(enabled):
                self.apply(buffer, lookup, frozenset(enabled[lookup]))
        return buffer

    @staticmethod
    def _kind(entry, text, forms):
        """The justification class of a glyph; only a cluster's first stretches."""
        if not entry.members or (entry.cluster and attaches(text[entry.cluster])):
            return 0
        kind = justification_class(text[entry.cluster], forms[entry.cluster])
        return 0 if kind == SEEN and len(entry.members) > 1 else kind
