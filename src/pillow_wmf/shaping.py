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
from io import BytesIO
from itertools import groupby, takewhile

from .bidi import zero_width
from .font_tables import NumberedFont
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


_JOINER = "\u034f"
# Combining marks that modify their letter, by UTR #53.
_MODIFIERS = frozenset(map(chr, (0x654, 0x655, 0x658, 0x6DC, 0x6E3, 0x6E7, 0x6E8, 0x8CA, 0x8CB, 0x8CD, 0x8CE, 0x8CF)))
_MODIFIERS |= frozenset("\u08d3\u08f3")
# The generic marks Uniscribe's Arabic engine knows, from their use in Syriac.
_TRANSPARENT = frozenset("\u0303\u0304\u0307\u0308\u030a\u0323\u0324\u0325\u032d\u032e\u0330\u0331\u034f")
_SHADDA, _BELOW, _ABOVE = 33, 220, 230


@dataclass(slots=True)
class ShapedGlyph:
    """A glyph of a shaped run: its index, the logical index of the first character it draws, and whether it advances.

    ``members`` are the characters it draws, none for the later glyphs of a
    multiple substitution; ``mark_class`` is its GDEF class; ``kind`` its
    justification class.
    """

    glyph: int
    cluster: int
    features: frozenset = frozenset()
    advances: bool = True
    members: tuple = ()
    mark_class: int = 0
    kind: int = 0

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
            after = next((other for other in types[index + 1 :] if other != "T"), None)
            before = previous in ("D", "L", "C") and kind in ("D", "R")
            ahead = after in ("D", "R", "C") and kind in ("D", "L")
            forms[index] = "medi" if before and ahead else "fina" if before else "init" if ahead else "isol"
        previous = kind
    return forms


ALAPH = "\u0710"
# Unicode's joining group of Dalath and Rish.
DALATH_RISH = frozenset("\u0715\u0716\u072a\u072f")


def syriac_forms(text):
    """``joining_forms`` as DirectWrite takes it for Syriac.

    No letter takes its isolated form. Alaph, which joins only the letter
    before it, takes forms of its own: med2 where it joins that letter and
    another letter follows, fin3 at the end of a word after Dalath or Rish,
    which do not join it, and fin2 at the end of a word after another letter
    that does not join it.
    """
    forms = joining_forms(text)
    letters = [index for index, character in enumerate(text) if _joining(character) != "T"]
    for place, index in enumerate(letters):
        after = letters[place + 1] if place + 1 < len(letters) else None
        followed = after is not None and _joining(text[after]) != "U"
        if text[index] == ALAPH and forms[index] == "fina":
            forms[index] = "med2" if followed else "fina"
        elif text[index] == ALAPH and forms[index] == "isol":
            before = letters[place - 1] if place else None
            previous = text[before] if before is not None and _joining(text[before]) != "U" else None
            forms[index] = None if previous is None or followed else "fin3" if previous in DALATH_RISH else "fin2"
        elif forms[index] == "isol":
            forms[index] = None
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
    for marked, group in groupby(text, key=lambda c: c != _JOINER and bool(unicodedata.combining(c))):
        characters = list(group)
        result += _ordered_marks(characters) if marked else characters
    return "".join(result)


def _coverage(table):
    return {} if table is None else {name: index for index, name in enumerate(table.glyphs)}


def clusters(text, shaped):
    """The glyph each character's cluster starts at; a combining character joins the cluster before it."""
    starts = [0] * len(text)
    for index, glyph in enumerate(shaped):
        for member in glyph.members:
            starts[member] = index
    for index, character in enumerate(text):
        if index and attaches(character):
            starts[index] = starts[index - 1]
    return starts


class ArabicShaper(Substitutions):
    """The face's Arabic substitutions.

    ``positioner`` is the face's GPOS positioning of Arabic, if any;
    ``extenders`` are the kashida glyphs its JSTF table names for Arabic.
    """

    positioner = None
    extenders = ()

    @classmethod
    def from_bytes(cls, data, index=0):
        """The face's Arabic shaper, or None when its GSUB table has no ``arab`` script."""
        with NumberedFont(BytesIO(data), fontNumber=index, lazy=True) as font:
            if not cls.supports(font):
                return None
            shaper = cls(font)
            if ArabicPositioner.supports(font):
                shaper.positioner = ArabicPositioner(font)
            if "JSTF" in font:
                for record in font["JSTF"].table.JstfScriptRecord:
                    if record.JstfScriptTag == "arab" and record.JstfScript.ExtenderGlyph is not None:
                        names = record.JstfScript.ExtenderGlyph.ExtenderGlyph
                        shaper.extenders = tuple(names[:10])
            return shaper

    def shape(self, text, cmap, blank):
        """The glyphs of one run of logical ``text`` in logical order."""
        text = ordered_text(text)
        forms = joining_forms(text)
        glyphs = [blank if zero_width(character) else cmap.get(ord(character), 0) for character in text]
        return [
            ShapedGlyph(
                entry.glyph,
                entry.cluster,
                entry.features,
                entry.mark_class != MARK and not zero_width(text[entry.cluster]),
                entry.members,
                entry.mark_class,
                self._kind(entry, text, forms),
            )
            for entry in self.substituted(text, glyphs, forms)
        ]

    def substituted(self, text, glyphs, forms, *, deleting=True):
        """What becomes of the glyphs of single characters, which take the given forms.

        Without ``deleting`` a substitution by no glyphs leaves the glyph.
        """
        self.keeping = not deleting
        try:
            return self._substituted(text, glyphs, forms)
        finally:
            self.keeping = False

    def _substituted(self, text, glyphs, forms):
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
