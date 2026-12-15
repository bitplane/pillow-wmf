"""Ligatures, marks, kerning and other OpenType features of the text that GDI+ lays out in a block.

Such text goes through DirectWrite, without a language or a choice of features,
and from there to the same shaping library as GDI's. Most scripts need nothing
but its generic engine: that composes letters with marks (``marks``), applies
``_Substitutions`` in one pass over the glyphs of a run, and ``_Positions`` later, for
each part of the run that is on a line and at each size by itself. The features
are those of the default language of the run's script, or else of ``latn`` or
``DFLT``. A ``kern`` table outside GPOS has no effect. Arabic has the engine that it has
in GDI, see ``pillow_wmf.shaping``, and its features come from ``arab`` or ``DFLT`` only.
There a mark that begins a run stands on a dotted circle.

A combining mark belongs to the character before it, whatever the font says. It
has no width where the font's GDEF table calls its glyph a mark. Joiners and
other formatting characters become blanks without a width in the end, after the
font's features have seen their glyphs.

Hebrew has an engine that sorts points, and hides joiners and direction marks by
their glyphs, if the font has a GSUB table. Where it lacks any of these four
characters, theirs is the glyph for everything that is missing. So this is
hidden, too, and no other font is asked for such a character.

Runs are in the order of the text, also those that are read from right to left.
"""

import unicodedata
from bisect import bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from io import BytesIO
from itertools import chain, pairwise

from ..font import FontFace
from ..font_tables import NumberedFont
from ..opentype import MARK, Entry
from ..positioning import ArabicPositioner, Positions
from ..shaping import STAGES, ArabicShaper, attaches, joining_forms, ordered_text, syriac_forms
from ..substitution import Substitutions
from . import hangul, indic
from .east_asia import BOPOMOFO, HAN, HANGUL, HIRAGANA, IDEOGRAPH, KANA, KATAKANA, YI
from .line_breaking import ARABIC, HEBREW, INDIC, SYRIAC, THAANA, THAI, paired
from .marks import CIRCLE, composed, ordered_points, pointed

# The scripts of ``line_breaking`` and what fonts call them. Characters without a script of their own are Latin.
TAGS = {
    1: "latn",
    3: "grek",
    4: "cyrl",
    5: "armn",
    6: "hebr",
    9: "thaa",
    THAI: "thai",
    24: "geor",
    25: "ethi",
    26: "cher",
    27: "cans",
    28: "ogam",
    29: "runr",
    32: "brai",
}
JAMO = hangul.FEATURES[1:]
TAGS |= {HANGUL: "hang", BOPOMOFO: "bopo", HAN: "hani", IDEOGRAPH: "hani", YI: "yi  "} | dict.fromkeys(
    (KANA, HIRAGANA, KATAKANA), "kana"
)
POSITIONAL = ("isol", "init", "medi", "fina")
# Features that reach only the entries that have them.
SELECTIVE = frozenset((*JAMO, *POSITIONAL))


def _decomposed(characters: str) -> dict[str, str]:
    result = {}
    for character in characters:
        parts = "".join(chr(int(code, 16)) for code in unicodedata.decomposition(character).split())
        result[character] = "".join(result.get(part, part) for part in parts)
    return result


@dataclass(frozen=True)
class _Engine:
    """What an engine of the shaping library for clusters of letters and signs does in a script."""

    tag: str
    # The stages of substitution: in each cluster, by the joining of letters, and over the run.
    stages: tuple[tuple[str, ...], ...]
    # Vowel signs that go before the letter, and others that go there after them.
    pre_base: str = ""
    moved: tuple[str, ...] = ()
    # Vowel signs that come apart, and the signs after which a letter belongs to the cluster before it.
    split: dict[str, str] = field(default_factory=dict)
    joiners: str = ""
    # Vowel signs of which a cluster has one only, and what moves after the letter that follows it.
    vowels: str = ""
    kinzi: str = ""


_USE_STAGES = (
    ("locl", "ccmp", "nukt", "akhn", "rphf", "pref", "rkrf", "half", "abvf", "blwf", "vatu", "cjct", "pstf"),
    POSITIONAL,
    ("pres", "abvs", "blws", "psts", "haln", "rlig", "rclt", "calt"),
)
_SPLIT_STAGES = (
    ("locl", "ccmp", "rphf", "pref", "blwf", "abvf", "pstf", "cfar"),
    ("pres", "abvs", "blws", "psts", "clig", "rlig", "rclt", "calt"),
)
# The scripts of GDI+ that the shaping library shapes in clusters: Sinhala, Tibetan and Mongolian with its universal
# engine, and Khmer and Myanmar with engines of their own.
SINHALA, MYANMAR, TIBETAN, KHMER, MONGOLIAN = 19, 23, 22, 30, 31
ENGINES = {
    SINHALA: _Engine(
        "sinh", _USE_STAGES, "\u0dd9\u0ddb", split=_decomposed("\u0dda\u0ddc\u0ddd\u0dde"), joiners="\u0dca"
    ),
    TIBETAN: _Engine("tibt", _USE_STAGES, split=_decomposed("\u0f73\u0f75\u0f81"), joiners="\u0f84"),
    MONGOLIAN: _Engine("mong", _USE_STAGES),
    KHMER: _Engine(
        "khmr",
        _SPLIT_STAGES,
        "\u17c1\u17c2\u17c3",
        ("\u17d2\u179a",),
        {vowel: "\u17c1" + vowel for vowel in "\u17be\u17bf\u17c0\u17c4\u17c5"},
        "\u17d2",
        "\u17b6\u17b7\u17b8\u17b9\u17ba\u17bb\u17bc\u17bd\u17be\u17bf\u17c0\u17c1\u17c2\u17c3\u17c4\u17c5",
    ),
    MYANMAR: _Engine("mym2", _SPLIT_STAGES, "\u1031\u1084", ("\u103c",), joiners="\u1039", kinzi="\u1004\u103a\u1039"),
}
TAGS |= {script: engine.tag for script, engine in ENGINES.items()}
EVERY = frozenset(("any",))
# Sara am of Thai, its nikhahit and sara aa, and the marks above that the nikhahit goes before. That of Lao stays.
SARA_AM = {"\u0e33": ("\u0e4d", "\u0e32")}
ABOVE = frozenset("\u0e31\u0e34\u0e35\u0e36\u0e37\u0e47\u0e48\u0e49\u0e4a\u0e4b\u0e4c\u0e4d\u0e4e")
FORMATTING = "\u200c\u200d\u200e\u200f"
# What has no width in any engine but that of Hebrew.
NARROW = frozenset(FORMATTING + "\u200b\ufeff\u061c\u180b\u180c\u180d\u180e\u034f")
# What the engines of Arabic and Syriac draw without a width, whatever the font says: the Syriac abbreviation mark.
UNADVANCED = frozenset("\u070f")


class _Substitutions(Substitutions):
    FEATURES = frozenset(("locl", "ccmp", "rlig", "rclt", "calt", "liga", "clig", "rvrn"))


class _Positions(Positions):
    FEATURES = frozenset(("kern", "mark", "mkmk", "dist"))


# The basic features of Indic scripts, each for its own glyphs and one after the other, and those for all after.
OLDER_LAYOUTS = {
    "dev2": "deva",
    "bng2": "beng",
    "gur2": "guru",
    "gjr2": "gujr",
    "ory2": "orya",
    "tml2": "taml",
    "tel2": "telu",
    "knd2": "knda",
    "mlm2": "mlym",
}
INDIC_STAGES = ("nukt", "akhn", "rphf", "rkrf", "pref", "blwf", "abvf", "half", "pstf", "vatu", "cjct")
INDIC_PRESENTATION = ("init", "pres", "abvs", "blws", "psts", "haln", "calt", "clig", "liga", "rlig", "locl", "ccmp")


class _IndicSubstitutions(Substitutions):
    FEATURES = frozenset(INDIC_STAGES + INDIC_PRESENTATION)


class _IndicPositions(Positions):
    FEATURES = frozenset(("kern", "dist", "abvm", "blwm", "mark", "mkmk"))


class _UprightSubstitutions(Substitutions):
    """In a font with GDEF, ``vert`` is applied only beside another feature of the script's language system."""

    FEATURES = frozenset(("vert", "locl", "ccmp", "rlig", "rvrn"))

    def __init__(self, font, scripts=None):
        super().__init__(font, scripts)
        if "GDEF" in font and set(self.features) == {"vert"}:
            del self.features["vert"]


class _UprightPositions(Positions):
    FEATURES = frozenset(("vert", "mark", "mkmk", "dist", "vkrn", "vpal"))
    UPRIGHT = True


class _HangulSubstitutions(Substitutions):
    FEATURES, LANGUAGE = frozenset(("locl", "rclt", "ccmp", *JAMO)), "KOR "


class _UprightHangulSubstitutions(_UprightSubstitutions):
    FEATURES, LANGUAGE = frozenset(("vert", "locl", "ccmp", *JAMO)), "KOR "


class _UprightHangulPositions(Positions):
    FEATURES, LANGUAGE = frozenset(("vert", "vkrn", "vpal")), "KOR "
    UPRIGHT = True


class _UniversalSubstitutions(Substitutions):
    FEATURES = frozenset(chain(*_USE_STAGES, *_SPLIT_STAGES))


class _UniversalPositions(Positions):
    FEATURES = frozenset(("kern", "mark", "mkmk", "dist", "abvm", "blwm"))


class _ArabicSubstitutions(ArabicShaper):
    FEATURES = frozenset(chain(*STAGES))


@dataclass
class ShapedRun:
    """The glyphs of a run. Each character belongs to the glyph that its cluster begins with."""

    glyphs: list[int]
    clusters: list[int]
    # What positioning needs to know, or None where it changes nothing.
    entries: list[Entry] | None = None
    shaper: "ScriptShaper | None" = None
    # Whether the run is read from right to left.
    backward: bool = False
    # The places of glyphs without a width, and those among them that are marks.
    narrow: frozenset[int] = frozenset()
    marks: frozenset[int] = frozenset()
    # Whether the glyphs were shaped and are positioned turned around, as the engine of Arabic does for its letters
    # from left to right with marks.
    turned: bool = False
    # The glyphs that DirectWrite has clusters start at, or None for the first glyph of each cluster.
    starts: frozenset[int] | None = None

    def head(self, characters: int, glyphs: int) -> "ShapedRun":
        """The first characters, with the glyphs they have in the whole run."""
        within = lambda places: frozenset(at for at in places if at < glyphs)  # noqa: E731
        entries = None if self.entries is None else self.entries[:glyphs]
        return ShapedRun(
            self.glyphs[:glyphs],
            self.clusters[:characters],
            entries,
            self.shaper,
            self.backward,
            within(self.narrow),
            within(self.marks),
            self.turned,
            None if self.starts is None else within(self.starts),
        )

    def taken(self) -> "ShapedRun":
        """The glyphs that GDI+ takes of the run: as far as the start of its last character's cluster, and those after
        that start no cluster. Where a cluster does not start at its first glyph, the rest of it is left out.
        """
        if not self.clusters:
            return self
        starts = frozenset(self.clusters) if self.starts is None else self.starts
        kept = self.clusters[-1] + 1
        while kept < len(self.glyphs) and kept not in starts:
            kept += 1
        return self if kept == len(self.glyphs) else self.head(len(self.clusters), kept)

    def positioned(self, start: int, end: int, advances: Sequence[int], size: int, found: dict | None = None):
        """Advances and offsets along the text and up of some of the glyphs, at a number of units to the em.

        What draws glyphs from right to left puts them an advance before their right ends, but takes the font's one
        for this. DirectWrite has the difference from it in the offsets.
        """
        before, narrow = list(advances), [at - start for at in self.narrow if start <= at < end]
        advances = list(before)
        for at in narrow:
            advances[at] = 0
        offsets = [(0, 0)] * len(advances)
        if self.shaper is not None and self.shaper.positions and self.turned:
            # Positioned turned around as text from right to left, where a mark goes an advance further than its
            # letter, and turned back: the mark comes first, where its letter is.
            entries = self.entries[start:end][::-1]
            moved, offsets = self.shaper.positioned(entries, advances[::-1], size, backward=True)
            advances, offsets = moved[::-1], offsets[::-1]
        elif self.shaper is not None and self.shaper.positions:
            advances, offsets = self.shaper.positioned(
                self.entries[start:end], advances, size, backward=self.backward, found=found
            )
        for at in narrow:
            advances[at] = 0
        if self.backward:
            if self.shaper is not None and getattr(self.shaper.positions, "UPRIGHT", False):
                # Upright glyphs are each drawn the height of their own cells before the ends of their places, marks
                # too, which the offsets keep.
                for at in narrow:
                    before[at] = 0
            moved = zip(before, advances, offsets, strict=True)
            offsets = [(after - font - right, up) for font, after, (right, up) in moved]
        return advances, offsets


@dataclass
class ScriptShaper:
    """The tables of a face for one script."""

    substitutions: _Substitutions | ArabicShaper | None
    positions: _Positions | ArabicPositioner | None
    _covered: dict[tuple[str, int], frozenset[int]] = field(default_factory=dict, repr=False)

    @classmethod
    def create(cls, face: FontFace, script: int, *, upright: bool = False) -> "ScriptShaper | None":
        """None for a face without any features for the script."""
        scripts = TAGS.get(script, "DFLT"), "latn", "DFLT"
        layouts = (_UprightSubstitutions, _UprightPositions) if upright else (_Substitutions, _Positions)
        if script == HANGUL:
            scripts = "hang", "DFLT"
            layouts = (_UprightHangulSubstitutions, _UprightHangulPositions) if upright else (_HangulSubstitutions,)
        if script in (ARABIC, SYRIAC):
            tag = "arab" if script == ARABIC else "syrc"
            scripts, layouts = (tag, "DFLT"), (_ArabicSubstitutions, ArabicPositioner)
        if script in ENGINES:
            layouts = _UniversalSubstitutions, _UniversalPositions
        if script in INDIC:
            # The older layout of a script serves where the font lacks the newer one.
            scripts, layouts = (INDIC[script], OLDER_LAYOUTS[INDIC[script]]), (_IndicSubstitutions, _IndicPositions)
        if face.layout_scripts.isdisjoint(scripts):
            return None
        with NumberedFont(BytesIO(face.data), fontNumber=face.index, lazy=True) as font:
            found = [layout(font, scripts) if layout.supports(font, scripts) else None for layout in layouts]
            found += [None] * (2 - len(found))
        found = [layout if layout and layout.enabled() else None for layout in found]
        return cls(*found) if any(found) else None

    def touches(self, glyphs: set[int]) -> bool:
        """Whether positioning can begin with any of some glyphs."""
        layout = self.positions
        return bool(layout) and any(not self._coverage(layout, at).isdisjoint(glyphs) for at in layout.enabled())

    def _coverage(self, layout, index: int) -> frozenset[int]:
        """The glyphs that a lookup can begin with."""
        key = layout.TAG, index
        if key not in self._covered:
            lookup = layout.lookups[index]
            self._covered[key] = frozenset().union(*(_first_glyphs(table) for table in lookup.subtables))
        return self._covered[key]

    def substitute(self, buffer: list[Entry], features: Sequence[str] | None = None) -> None:
        """Apply the lookups in their order, of all features or of some. Those of the features for jamo and of the
        forms of joined letters reach only the entries that have them."""
        layout, present = self.substitutions, {entry.glyph for entry in buffer}
        wanted = layout.FEATURES if features is None else frozenset(features)
        for index in sorted(layout.enabled(wanted) if features is not None else layout.enabled()):
            if not self._coverage(layout, index).isdisjoint(present):
                tags = {tag for tag in SELECTIVE & wanted if index in layout.features.get(tag, ())}
                common = index in layout.required or any(
                    index in layout.features.get(tag, ()) for tag in wanted - SELECTIVE
                )
                layout.apply(buffer, index, EVERY | tags if common else frozenset(tags))
                present = {entry.glyph for entry in buffer}

    def positioned(self, entries: list[Entry], advances: Sequence[int], size: int, *, backward: bool, found=None):
        present = {entry.glyph for entry in entries}
        lookups = [
            index for index in self.positions.enabled() if not self._coverage(self.positions, index).isdisjoint(present)
        ]
        return self.positions.position(entries, advances, (size, size), lookups, backward=backward, found=found)


def _first_glyphs(table) -> frozenset[int]:
    if isinstance(table, dict):
        return frozenset(table)
    # A pair table begins with a flag, contexts with their kind, and the others with what they cover.
    return frozenset(table[1] if isinstance(table[0], bool | str) else table[0])


@dataclass
class _Face:
    """What shaping knows of a face without any script."""

    # The GDEF classes of glyphs, or None without any.
    classes: dict[int, int] | None
    # The glyphs that the engine for Hebrew hides, or None for a face that it does not shape.
    hidden: frozenset[int] | None

    @classmethod
    def create(cls, face: FontFace) -> "_Face":
        with NumberedFont(BytesIO(face.data), fontNumber=face.index, lazy=True) as font:
            table = getattr(font["GDEF"].table, "GlyphClassDef", None) if "GDEF" in font else None
            classes = None
            if table is not None:
                classes = {font.getGlyphID(name): kind for name, kind in table.classDefs.items()}
            hidden = None
            if "GSUB" in font and 0x5D0 in face.cmap and 0x5D1 in face.cmap:
                hidden = frozenset(face.cmap.get(ord(character), 0) for character in FORMATTING)
        return cls(classes, hidden)

    def kind(self, glyph: int) -> int:
        return self.classes.get(glyph, 0) if self.classes else 0


class Shaping:
    """The shapers for the faces of one picture."""

    def __init__(self):
        self._shapers: dict[tuple[int, int, int, bool], ScriptShaper | None] = {}
        self._faces: dict[tuple[int, int], _Face] = {}

    def shape(
        self,
        face: FontFace,
        text: str,
        script: int,
        cmap: Callable[[str], list[int]],
        *,
        backward: bool = False,
        upright: bool = False,
    ) -> ShapedRun:
        """The glyphs of a run. ``cmap`` gives those of single characters.

        ``upright`` is for characters that are not turned in vertical text.
        """
        key = id(face.data), face.index
        if key not in self._faces:
            self._faces[key] = _Face.create(face)
        if (*key, script, upright) not in self._shapers:
            self._shapers[*key, script, upright] = ScriptShaper.create(face, script, upright=upright)
        known, shaper = self._faces[key], self._shapers[*key, script, upright]
        return self._shaped(text, script, cmap, shaper, known, backward=backward, upright=upright).taken()

    @staticmethod
    def _shaped(text, script, cmap, shaper, known, *, backward, upright) -> ShapedRun:
        if script in (ARABIC, SYRIAC):
            forms = syriac_forms if script == SYRIAC else joining_forms
            return _arabic(text, cmap, shaper, backward=backward, forms=forms)
        if script in INDIC and (shaper is None or shaper.substitutions is None):
            # Without substitutions for the script the engines of India do nothing of their own: each character has
            # its glyph, in the order of the text, no mark gets a dotted circle, and the font's positions for the
            # script are not applied either.
            return _generic(text, cmap, None, known, backward=backward)
        if script in INDIC:
            return _indic(text, cmap, shaper, known, indic.SCRIPTS[INDIC[script]], backward=backward)
        if script == HEBREW and known.hidden is not None:
            return _hebrew(text, cmap, shaper, known, backward=backward)
        if script == THAANA and shaper is not None and shaper.substitutions:
            return _thaana(text, cmap, shaper, known, backward=backward)
        if script == THAI and shaper is not None:
            return _thai(text, cmap, shaper, known, backward=backward)
        if script == HANGUL:
            return _hangul(text, cmap, shaper, known, backward=backward, upright=upright)
        if script in ENGINES and not upright and shaper is not None:
            return _clustered(text, ENGINES[script], cmap, shaper, known, backward=backward)
        return _generic(text, cmap, shaper, known, backward=backward)


def _generic(text: str, cmap, shaper: ScriptShaper | None, known: _Face, *, backward: bool) -> ShapedRun:
    glyphs, buffer, at = cmap(text), [], 0
    while at < len(text):
        # The surrogates of a character beyond U+FFFF are one glyph, which is glyph 0 if the font lacks it.
        if whole := paired(text, at):
            count, glyph = 2, cmap(whole)[0]
        else:
            count, character = composed(text, at)
            glyph = cmap(character)[0] if count else 0
            if not glyph:
                count, glyph = 1, glyphs[at]
        buffer.append(Entry(glyph, at, EVERY, known.kind(glyph), tuple(range(at, at + count))))
        at += count
    attached = [_attached(text, at) for at in range(len(text))]
    if shaper is not None and shaper.substitutions:
        shaper.substitute(buffer)
    blanks = [at for at, entry in enumerate(buffer) if len(entry.members) == 1 and text[entry.members[0]] in NARROW]
    return _finished(buffer, attached, blanks, cmap, shaper, known.kind, backward=backward)


def _attached(text: str, at: int) -> bool:
    """Whether a character belongs to the one before: a joiner, a mark, and the second surrogate of a pair."""
    character = text[at]
    if "\udc00" <= character <= "\udfff" and at and paired(text, at - 1):
        return True
    character = paired(text, at) or character
    return character == "\u200d" or unicodedata.category(character)[0] == "M"


def _hangul(text: str, cmap, shaper: ScriptShaper | None, known: _Face, *, backward: bool, upright: bool):
    """Clusters and dotted circles of the engine for Hangul, which composes nothing. Its features for jamo apply
    only to the jamo that it gives them to."""
    shaped = hangul.clusters(text)
    shown = [character for character, _, _ in shaped]
    buffer = [
        Entry(glyph, at, EVERY if feature is None else EVERY | {feature}, known.kind(glyph), (at,))
        for at, (glyph, (_, feature, _)) in enumerate(zip(cmap("".join(shown)), shaped, strict=True))
    ]
    if shaper is not None and shaper.substitutions:
        shaper.substitute(buffer)
    attached = [not begins for _, _, begins in shaped]
    run = _finished(buffer, attached, [], cmap, shaper, known.kind, backward=backward)
    return _without_circles(run, shown, text)


def _clustered(
    text: str, engine: _Engine, cmap, shaper: ScriptShaper | None, known: _Face, *, backward: bool
) -> ShapedRun:
    """Clusters of a letter and what belongs to it, vowel signs split and moved before the letter, a dotted circle
    where the letter is missing, forms of joined letters, and features in stages."""
    starts = _clusters(text, engine)
    forms, shown, owners = joining_forms(text), [], []
    for start, end in pairwise([*starts, len(text)]):
        items = [(CIRCLE, start)] if _belongs(text[start]) else []
        items += [(part, at) for at in range(start, end) for part in engine.split.get(text[at], text[at])]
        items = _reordered(items, engine)
        shown += [character for character, _ in items]
        owners += [at for _, at in items]
    buffer = []
    for at, (glyph, owner) in enumerate(zip(cmap("".join(shown)), owners, strict=True)):
        form = forms[owner] if shown[at] == text[owner] else None
        buffer.append(Entry(glyph, at, EVERY | {form} if form else EVERY, known.kind(glyph), (at,)))
    if shaper is not None and shaper.substitutions:
        for stage in engine.stages:
            shaper.substitute(buffer, stage)
    blanks = [at for at, entry in enumerate(buffer) if shown[entry.cluster] in NARROW]
    # Entries count the characters that are shown, and a cluster begins with its first glyph, wherever they went.
    run = _finished(buffer, [False] * len(shown), blanks, cmap, shaper, known.kind, backward=backward)
    number = [bisect_right(starts, at) - 1 for at in range(len(text))]
    first: dict[int, int] = {}
    for at, entry in enumerate(buffer):
        for member in entry.members:
            first.setdefault(number[owners[member]], at)
    run.clusters = [first[number[at]] for at in range(len(text))]
    return run


def _reordered(items: list[tuple[str, int]], engine: _Engine) -> list[tuple[str, int]]:
    """Kinzi after the letter, then pre-base vowel signs and what else goes before the letter at the begin."""
    shown = "".join(character for character, _ in items)
    count = len(engine.kinzi)
    if engine.kinzi and shown.startswith(engine.kinzi) and len(items) > count:
        items = [items[count], *items[:count], *items[count + 1 :]]
        shown = "".join(character for character, _ in items)
    rank = [2] * len(items)
    for sequence in engine.moved:
        at = shown.find(sequence)
        if at > 0:
            rank[at : at + len(sequence)] = [1] * len(sequence)
    for at, character in enumerate(shown):
        if character in engine.pre_base:
            rank[at] = 0
    return [item for _, _, item in sorted(zip(rank, range(len(items)), items, strict=True))]


def _belongs(character: str) -> bool:
    """Whether a character belongs to the letter before it."""
    return unicodedata.category(character)[0] == "M" or character in "\u200c\u200d"


def _clusters(text: str, engine: _Engine) -> list[int]:
    """Where clusters begin. Marks need a letter, a letter after a joining sign belongs to the one before it, and a
    second vowel sign begins a cluster of its own where the engine allows only one."""
    starts, base, vowel = [], False, False
    for at, character in enumerate(text):
        joined = base and (
            _belongs(character)
            and not (vowel and character in engine.vowels)
            or text[at - 1] in engine.joiners
            and unicodedata.category(character) == "Lo"
        )
        if joined:
            vowel = vowel or character in engine.vowels
        else:
            starts.append(at)
            # A cluster without its letter has a dotted circle for one.
            base = unicodedata.category(character)[0] in "LNM" or character in "\u00a0\u200c\u200d" + CIRCLE
            vowel = character in engine.vowels
    return starts


def _thai(text: str, cmap, shaper: ScriptShaper, known: _Face, *, backward: bool) -> ShapedRun:
    """Sara am comes apart into nikhahit and sara aa, and the nikhahit goes before the marks above.

    This engine shapes Thai only in a font that has OpenType layout for it. A
    mark that begins a run stands on a dotted circle. Marks find their base in
    the characters as the engine has reordered them.
    """
    shown: list[str] = []
    sources: list[int] = []  # The character of the text that each one of ``shown`` comes from.
    for at, character in enumerate(text):
        if at == 0 and unicodedata.category(character)[0] == "M":
            shown.append(CIRCLE)
            sources.append(at)
        if character not in SARA_AM:
            shown.append(character)
            sources.append(at)
            continue
        nikhahit, aa = SARA_AM[character]
        place = len(shown)
        while place and shown[place - 1] in ABOVE:
            place -= 1
        shown.insert(place, nikhahit)
        sources.insert(place, at)
        shown.append(aa)
        sources.append(at)
    buffer = [Entry(glyph, at, EVERY, known.kind(glyph), (at,)) for at, glyph in enumerate(cmap("".join(shown)))]
    if shaper.substitutions:
        shaper.substitute(buffer)
    attached = [character != CIRCLE and unicodedata.category(character)[0] == "M" for character in shown]
    blanks = [at for at, entry in enumerate(buffer) if shown[entry.members[0]] in NARROW]
    run = _finished(buffer, attached, blanks, cmap, shaper, known.kind, backward=backward)
    # Each character of the text has the cluster of the last one that it became.
    last = {source: index for index, source in enumerate(sources)}
    run.clusters = [run.clusters[last[at]] for at in range(len(text))]
    return run


def _indic(text: str, cmap, shaper: ScriptShaper, known: _Face, script: indic.Script, *, backward: bool) -> ShapedRun:
    """A syllable is one cluster. Positions find a mark's base in the order of the glyphs, as they are reordered."""
    buffer, clusters, blanks = indic.shaped(text, cmap, shaper, known.kind, script)
    marks = frozenset(at for at, entry in enumerate(buffer) if entry.mark_class == MARK) - set(blanks)
    if blanks:
        blank = cmap(" ")[0]
        for at in blanks:
            buffer[at].glyph, buffer[at].mark_class = blank, known.kind(blank)
    run = ShapedRun([entry.glyph for entry in buffer], clusters, backward=backward)
    run.narrow, run.marks = marks | frozenset(blanks), marks
    if shaper.positions is not None and shaper.touches(set(run.glyphs)):
        run.entries, run.shaper = buffer, shaper
    if run.narrow and run.entries is None:
        run.entries = buffer
    return run


def _hebrew(text: str, cmap, shaper: ScriptShaper | None, known: _Face, *, backward: bool) -> ShapedRun:
    text = ordered_points(text)
    attached, shown = [], []
    for character, joined in zip(text, pointed(text), strict=True):
        if joined is None:
            attached.append(False)
            shown.append(CIRCLE)
        attached.append(joined is not False)
        shown.append(character)
    buffer = [Entry(glyph, at, EVERY, known.kind(glyph), (at,)) for at, glyph in enumerate(cmap("".join(shown)))]
    if shaper is not None and shaper.substitutions:
        shaper.substitute(buffer)
    blanks = [at for at, entry in enumerate(buffer) if entry.glyph in known.hidden]
    run = _finished(buffer, attached, blanks, cmap, shaper, known.kind, backward=backward)
    return _without_circles(run, shown, text)


def _thaana(text: str, cmap, shaper: ScriptShaper, known: _Face, *, backward: bool) -> ShapedRun:
    """The engine for Hebrew shapes Thaana too. A vowel sign belongs to the letter before it, or stands on a dotted
    circle, and the glyphs that it hides are those of formatting characters, glyph 0 too where the font lacks them."""
    attached, shown = [], []
    for at, character in enumerate(text):
        if "\u07a6" <= character <= "\u07b0":
            letter = at > 0 and ("\u0780" <= text[at - 1] <= "\u07a5" or text[at - 1] == "\u07b1")
            if not letter:
                attached.append(False)
                shown.append(CIRCLE)
            attached.append(True)
        else:
            attached.append(False)
        shown.append(character)
    buffer = [Entry(glyph, at, EVERY, known.kind(glyph), (at,)) for at, glyph in enumerate(cmap("".join(shown)))]
    shaper.substitute(buffer)
    hidden = frozenset(cmap(FORMATTING))
    blanks = [at for at, entry in enumerate(buffer) if entry.glyph in hidden]
    run = _finished(buffer, attached, blanks, cmap, shaper, known.kind, backward=backward)
    return _without_circles(run, shown, text)


def _without_circles(run: ShapedRun, shown: Sequence[str], text: str) -> ShapedRun:
    """The clusters of the text's own characters. A mark has that of the circle before it."""
    if len(shown) > len(text):
        result, at = [], 0
        for character in text:
            at += shown[at] == CIRCLE != character
            result.append(run.clusters[at])
            at += 1
        run.clusters = result
    return run


def _arabic(text: str, cmap, shaper: ScriptShaper | None, *, backward: bool, forms=joining_forms) -> ShapedRun:
    if not (shaper and shaper.substitutions):
        # Without OpenType forms the letters keep their own glyphs, whatever presentation forms the font has, and
        # marks stand where they are.
        return _finished(
            [Entry(glyph, at, EVERY, 0, (at,)) for at, glyph in enumerate(cmap(text))],
            [attaches(character) for character in text],
            [at for at, character in enumerate(text) if character in NARROW],
            cmap,
            shaper,
            lambda glyph: 0,
            backward=backward,
        )
    leading = next((at for at, character in enumerate(text) if not attaches(character)), len(text))
    text = ordered_text(text)
    shown = "".join(CIRCLE + mark for mark in text[:leading]) + text[leading:]
    layout, reading = shaper.substitutions, shown
    if not backward and any(forms(text)):
        # Letters that go from left to right are taken for text that someone has turned around already.
        if any(map(attaches, text)):
            return _without_circles(_turned(shown, cmap, shaper, forms), shown, text)
        reading = shown[::-1]
    # GDI+ deletes no glyph of the letters that it reads from left to right.
    buffer = layout.substituted(reading, cmap(reading), forms(reading), deleting=reading is shown)
    if reading is not shown:
        last = len(shown) - 1
        buffer = [
            Entry(
                entry.glyph,
                last - entry.cluster,
                entry.features,
                entry.mark_class,
                tuple(last - at for at in entry.members),
            )
            for entry in reversed(buffer)
        ]
    blanks = [at for at, entry in enumerate(buffer) if shown[entry.cluster] in NARROW]
    unadvanced = frozenset(at for at, entry in enumerate(buffer) if shown[entry.cluster] in UNADVANCED)
    attached = [attaches(character) for character in shown]
    kind = lambda glyph: layout.glyph_class(glyph, " ")  # noqa: E731
    run = _finished(buffer, attached, blanks, cmap, shaper, kind, backward=backward, always=True, unadvanced=unadvanced)
    if layout.classes is None:
        run.marks = frozenset()  # They have no width, but GDI+ takes them for letters.
    # Positioned turned around too, as the engine shaped them.
    run.turned = reading is not shown
    return _without_circles(run, shown, text)


def _turned(text: str, cmap, shaper: ScriptShaper, forms) -> ShapedRun:
    """Arabic letters with marks that GDI+ reads from left to right.

    The engine turns the text around, each letter with the marks after it, shapes and positions it so, and turns the
    glyphs back. Each cluster then begins with its marks, and its letter is the glyph that DirectWrite has its cluster
    start at, so GDI+ leaves out the letter of a last cluster with marks.
    """
    groups: list[list[int]] = []
    for at, character in enumerate(text):
        if attaches(character):
            groups[-1].append(at)
        else:
            groups.append([at])
    order = [at for group in reversed(groups) for at in group]
    reading = "".join(text[at] for at in order)
    layout = shaper.substitutions
    buffer = [
        Entry(
            entry.glyph,
            order[entry.cluster],
            entry.features,
            entry.mark_class,
            tuple(order[at] for at in entry.members),
        )
        for entry in reversed(layout.substituted(reading, cmap(reading), forms(reading), deleting=False))
    ]
    blanks = [at for at, entry in enumerate(buffer) if text[entry.cluster] in NARROW]
    unadvanced = frozenset(at for at, entry in enumerate(buffer) if text[entry.cluster] in UNADVANCED)
    attached = [attaches(character) for character in text]
    kind = lambda glyph: layout.glyph_class(glyph, " ")  # noqa: E731
    run = _finished(buffer, attached, blanks, cmap, shaper, kind, backward=False, always=True, unadvanced=unadvanced)
    if layout.classes is None:
        run.marks = frozenset()
    group_of = {at: number for number, group in enumerate(groups) for at in group}
    first: dict[int, int] = {}
    for at, entry in enumerate(buffer):
        for member in entry.members:
            first.setdefault(group_of[member], at)
    run.clusters, run.turned = [first[group_of[at]] for at in range(len(text))], True
    if run.entries is not None:
        # Positioning finds the letter of a mark among the glyphs before it in the text turned around.
        place = {at: number for number, at in enumerate(order)}
        run.entries = [
            Entry(
                entry.glyph,
                place[entry.cluster],
                entry.features,
                entry.mark_class,
                tuple(map(place.get, entry.members)),
            )
            for entry in run.entries
        ]
    run.starts = frozenset(at for at, entry in enumerate(buffer) if not attached[entry.cluster])
    return run


def _finished(
    buffer: list[Entry],
    attached: Sequence[bool],
    blanks: Sequence[int],
    cmap: Callable[[str], list[int]],
    shaper: ScriptShaper | None,
    kind: Callable[[int], int],
    *,
    backward: bool,
    always: bool = False,
    unadvanced: frozenset[int] = frozenset(),
) -> ShapedRun:
    """The run of shaped glyphs. ``attached`` tells which characters belong to the one before."""
    marks = frozenset(at for at, entry in enumerate(buffer) if entry.mark_class == MARK) - set(blanks)
    if blanks:
        blank = cmap(" ")[0]
        for at in blanks:
            buffer[at].glyph, buffer[at].mark_class = blank, kind(blank)
    starts = {member: at for at, entry in enumerate(buffer) for member in entry.members}
    clusters, base, last, mark = [], 0, 0, -1
    for at, joined in enumerate(attached):
        last = max(last, starts.get(at, last))
        if joined:
            mark = last
        elif last != mark:
            base = last
        clusters.append(base)
    result = ShapedRun([entry.glyph for entry in buffer], clusters, backward=backward)
    result.narrow, result.marks = marks | frozenset(blanks) | unadvanced, marks
    if shaper is not None and shaper.touches(set(result.glyphs)):
        # Where a font moves nothing in the whole run, it does not in a part of it. A cursive join can take away
        # an advance.
        zeros = [0] * len(buffer)
        advances, offsets = shaper.positioned(buffer, zeros, shaper.positions.units_per_em, backward=backward)
        if always or any(advances) or any(map(any, offsets)):
            result.entries, result.shaper = buffer, shaper
    if result.narrow and result.entries is None:
        result.entries = buffer
    return result
