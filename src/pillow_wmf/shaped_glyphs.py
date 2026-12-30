"""Ligatures, marks, kerning and other OpenType features of a run of text, by the engine for its script.

The text that GDI+ lays out in a block goes through DirectWrite, without a
language or a choice of features, and GDI's through Uniscribe. Both come to the
same shaping library. Most scripts need nothing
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
hidden, too, and no other font is asked for such a character. The engines for
Khmer and Myanmar hide them in the same way.

Runs are in the order of the text, also those that are read from right to left.
"""

import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import cached_property, partial
from itertools import chain, pairwise
from typing import NamedTuple

from . import hangul, indic, khmer
from .bidi import ZERO_WIDTH
from .characters import CIRCLE, FORMATTING, JOINERS, ZWJ, is_mark
from .font import FontFace
from .marks import composed, ordered_points, pointed
from .opentype import MARK, Entry
from .positioning import ArabicPositioner, Positions
from .scripts import (
    ARABIC,
    ARMENIAN,
    BENGALI,
    BOPOMOFO,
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
    HAN,
    HANGUL,
    HEBREW,
    HIRAGANA,
    IDEOGRAPH,
    KANA,
    KANNADA,
    KATAKANA,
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
    YI,
)
from .shaping import (
    ArabicShaper,
    attaches,
    circled,
    clusters,
    joining_forms,
    marked_letters,
    ordered_text,
    syriac_forms,
    uncircled,
)
from .substitution import Substitutions

JAMO = hangul.FEATURES[1:]
POSITIONAL = ("isol", "init", "medi", "fina")
# Features that reach only the entries that have them.
SELECTIVE = frozenset((*JAMO, *POSITIONAL, "cfar"))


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
    # The stages of substitution: in each cluster by itself before its signs move and after that, then over the run.
    early: tuple[tuple[str, ...], ...]
    within: tuple[tuple[str, ...], ...]
    across: tuple[tuple[str, ...], ...]
    # Vowel signs that go before the letter, and others that go there after them.
    pre_base: str = ""
    moved: tuple[str, ...] = ()
    # What goes after the letter that follows it, and the feature that has to make one glyph of it for this, if any.
    reph: str = ""
    reph_feature: str = ""
    # A sign that nothing moves across, unless the font has joined it with something.
    halt: str = ""
    # Vowel signs that come apart, and the signs after which a letter belongs to the cluster before it.
    split: dict[str, str] = field(default_factory=dict)
    joiners: tuple[str, ...] = ()
    # Signs that begin a cluster of their own right after any of some texts, or after any of some characters in it.
    never_at: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    never_after: Mapping[str, str] = field(default_factory=dict)
    # Tables that a font must all have for the script to be shaped, even if they are for others only.
    needs: frozenset[str] = frozenset()
    # Whether formatting characters are hidden by their glyphs, as in Hebrew: what the font lacks then is, too.
    hides_glyphs: bool = False

    @property
    def stages(self) -> tuple[tuple[str, ...], ...]:
        return self.early + self.within + self.across


_USE_STAGES = {
    "early": (
        ("locl", "ccmp", "nukt", "akhn", "rphf", "pref", "rkrf", "half", "abvf", "blwf", "vatu", "cjct", "pstf"),
    ),
    "within": (),
    "across": (POSITIONAL, ("pres", "abvs", "blws", "psts", "haln", "rlig", "rclt", "calt", "liga", "clig")),
}
_SINHALA_SIGNS = (
    "\u0dca\u0dcf\u0dd0\u0dd1\u0dd2\u0dd3\u0dd4\u0dd6\u0dd8\u0dd9\u0dda\u0ddb\u0ddc\u0ddd\u0dde\u0ddf\u0df2\u0df3"
)
# Myanmar's medials in their order, and what comes after them, but for the vowel sign aa that medial ha may follow.
_MEDIALS, _AA = "\u103b\u103c\u103d\u103e", "\u102b\u102c"
_AFTER_MEDIALS = "\u102d\u102e\u102f\u1030\u1031\u1032\u1033\u1034\u1035\u1036\u1037\u1038"
# The layout tables beside GSUB. The engines of India need one of them, and that of Khmer both.
_BESIDE = frozenset(("GDEF", "GPOS"))
# The scripts that the shaping library shapes in clusters: Sinhala, Tibetan and Mongolian with its universal engine,
# and Khmer and Myanmar with engines of their own.
ENGINES = {
    SINHALA: _Engine(
        "sinh",
        **_USE_STAGES,
        pre_base="\u0dd9\u0ddb",
        reph="\u0dbb\u0dca\u200d",
        reph_feature="rphf",
        halt="\u0dca",
        split=_decomposed("\u0dda\u0ddc\u0ddd\u0dde"),
        joiners=("\u0dca", "\u0dca\u200d"),
        never_at=dict.fromkeys(_SINHALA_SIGNS, ("\u0dca", "\u0dca\u200c", "\u0dca\u200d")),
    ),
    TIBETAN: _Engine("tibt", **_USE_STAGES, split=_decomposed("\u0f73\u0f75\u0f81")),
    MONGOLIAN: _Engine("mong", **_USE_STAGES),
    KHMER: _Engine(
        "khmr",
        early=(),
        within=(),
        across=(
            ("locl", "ccmp", "pref", "blwf", "abvf", "pstf", "cfar"),
            ("pres", "abvs", "blws", "psts", "clig", "rclt"),
        ),
        needs=_BESIDE,
        hides_glyphs=True,
    ),
    MYANMAR: _Engine(
        "mym2",
        early=(),
        within=(("locl", "ccmp", "rphf", "pref", "blwf", "abvf", "pstf"),),
        across=(("pres", "abvs", "blws", "psts", "clig", "rlig", "rclt", "calt", "liga"),),
        pre_base="\u1031\u1084",
        moved=("\u103c",),
        reph="\u1004\u103a\u1039",
        joiners=("\u1039",),
        never_at={"\u103e": ("\u103a",)},
        never_after={
            medial: _MEDIALS[at:] + _AFTER_MEDIALS + ("" if medial == "\u103e" else _AA)
            for at, medial in enumerate(_MEDIALS)
        },
        hides_glyphs=True,
    ),
}
EVERY = frozenset(("any",))
# Sara am of Thai, its nikhahit and sara aa, and the marks above that the nikhahit goes before. That of Lao stays.
SARA_AM, NIKHAHIT, SARA_AA = "\u0e33\u0e4d\u0e32"
ABOVE = frozenset("\u0e31\u0e34\u0e35\u0e36\u0e37\u0e47\u0e48\u0e49\u0e4a\u0e4b\u0e4c\u0e4d\u0e4e")
# Those of Lao, and the marks below a letter, the virama and what these can follow.
_LAO_AM, _LAO_NIKHAHIT, _LAO_AA = "\u0eb3\u0ecd\u0eb2"
_LAO_BELOW, _LAO_VIRAMA = "\u0eb8\u0eb9\u0ebc", "\u0eba"
_LAO_NEXT = {None: (), 0: (1, 2, 3), 1: (1, 2, 3), 2: (1, 3), 3: (3,)}  # The kinds of marks that can follow one.
_LAO_LETTERS = frozenset((*map(chr, (*range(0xE81, 0xEAF), 0xEBD, *range(0xEDC, 0xEE0))), CIRCLE, "\u00a0", "-"))
# What the engines of Arabic and Syriac draw without a width, whatever the font says: the Syriac abbreviation mark.
UNADVANCED = frozenset("\u070f")


class _Substitutions(Substitutions):
    FEATURES = frozenset(("locl", "ccmp", "rlig", "rclt", "calt", "liga", "clig", "rvrn"))


class _Positions(Positions):
    FEATURES = frozenset(("kern", "mark", "mkmk", "dist"))


class _IndicSubstitutions(Substitutions):
    FEATURES = frozenset(indic.BASIC + indic.PRESENTATION)


class _IndicPositions(Positions):
    FEATURES = frozenset(("kern", "dist", "abvm", "blwm", "mark", "mkmk"))
    WIDE_MARKS = True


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
    FEATURES = frozenset(chain(*(stage for engine in ENGINES.values() for stage in engine.stages)))


class _ItemSubstitutions(_UniversalSubstitutions):
    """What GDI's engine for Myanmar applies, and the one that shapes most other scripts."""

    FEATURES = _UniversalSubstitutions.FEATURES | {"rvrn"}


class _UniversalPositions(Positions):
    FEATURES = frozenset(("kern", "mark", "mkmk", "dist", "abvm", "blwm"))


@dataclass(frozen=True)
class _Script:
    """What the layout of a script is read with."""

    tags: tuple[str, ...]  # What fonts call the script, or what serves for it. The first one that a font has counts.
    layouts: tuple[type[Substitutions], type[Positions] | None] = _Substitutions, _Positions
    # The same for characters that are not turned in vertical text, where they are treated in another way.
    upright: tuple[type[Substitutions], type[Positions]] | None = _UprightSubstitutions, _UprightPositions


# The older layout of an Indic script serves where a font lacks the newer one.
INDIC = {
    DEVANAGARI: ("dev2", "deva"),
    BENGALI: ("bng2", "beng"),
    GURMUKHI: ("gur2", "guru"),
    GUJARATI: ("gjr2", "gujr"),
    ORIYA: ("ory2", "orya"),
    TAMIL: ("tml2", "taml"),
    TELUGU: ("tel2", "telu"),
    KANNADA: ("knd2", "knda"),
    MALAYALAM: ("mlm2", "mlym"),
}
LAYOUTS = {
    script: _Script((tag, "latn", "DFLT"))
    for script, tag in {
        LATIN: "latn",
        GREEK: "grek",
        CYRILLIC: "cyrl",
        ARMENIAN: "armn",
        HEBREW: "hebr",
        THAANA: "thaa",
        THAI: "thai",
        GEORGIAN: "geor",
        ETHIOPIC: "ethi",
        CHEROKEE: "cher",
        CANADIAN: "cans",
        OGHAM: "ogam",
        RUNIC: "runr",
        BRAILLE: "brai",
        BOPOMOFO: "bopo",
        HAN: "hani",
        IDEOGRAPH: "hani",
        KANA: "kana",
        HIRAGANA: "kana",
        KATAKANA: "kana",
        YI: "yi  ",
    }.items()
}
LAYOUTS |= {
    LAO: _Script(("lao ", "latn", "DFLT")),
    ARABIC: _Script(("arab", "DFLT"), (ArabicShaper, ArabicPositioner), None),
    SYRIAC: _Script(("syrc", "DFLT"), (ArabicShaper, ArabicPositioner), None),
    HANGUL: _Script(
        ("hang", "DFLT"), (_HangulSubstitutions, None), (_UprightHangulSubstitutions, _UprightHangulPositions)
    ),
}
LAYOUTS |= {
    script: _Script((engine.tag, "latn", "DFLT"), (_UniversalSubstitutions, _UniversalPositions), None)
    for script, engine in ENGINES.items()
}
LAYOUTS |= {script: _Script(tags, (_IndicSubstitutions, _IndicPositions), None) for script, tags in INDIC.items()}
OTHERS = _Script(("DFLT", "latn"))  # Scripts without an entry.
# For GDI, the scripts whose characters keep their order, and by the newest name of some others their names and tables.
_IN_ORDER = {"armn", "bopo", "cans", "cher", "cyrl", "ethi", "geor", "grek", "hani", "hebr", "kana"}
_IN_ORDER |= {"lao ", "latn", "lisu", "ogam", "runr", "talu", "thaa", "thai", "yi  "}
_ITEMS = {tags[0]: (tags, LAYOUTS[script].layouts) for script, tags in INDIC.items()}
_ITEMS |= {
    "sinh": (("sinh",), LAYOUTS[SINHALA].layouts),
    "khmr": (("khmr",), LAYOUTS[KHMER].layouts),
    "mym2": (("mym2", "mymr"), (_ItemSubstitutions, _UniversalPositions)),
    "hang": (("hang",), (_HangulSubstitutions, None)),
}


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
    # The characters from which on the rest of the text has the same glyphs as if it were shaped by itself, with the
    # places of these glyphs. Empty where the font's features or an engine could make them depend on what is before.
    restarts: Mapping[int, int] = field(default_factory=dict)

    @cached_property
    def _last_narrow(self) -> int:
        return max(self.narrow, default=-1)

    def head(self, characters: int, glyphs: int, start: int = 0) -> "ShapedRun":
        """Some characters and the glyphs they have in the run up to a place, or in what is left of it from one of
        ``restarts`` on."""
        first = self.restarts.get(start, 0)
        within = lambda places: frozenset(at - first for at in range(first, glyphs) if at in places)  # noqa: E731
        # What is left has them only if it has any glyph without a width itself.
        entries = None if self.entries is None or first > max(self._last_narrow, 0) else self.entries[first:glyphs]
        return ShapedRun(
            self.glyphs[first:glyphs],
            # Marks that begin the rest have lost the letter before them.
            [max(cluster - first, 0) for cluster in self.clusters[start : start + characters]],
            entries,
            self.shaper,
            self.backward,
            within(self.narrow),
            within(self.marks),
            self.turned,
            None if self.starts is None else within(self.starts),
        )

    def positioned(self, start: int, end: int, advances: Sequence[int], size: int, found: dict | None = None):
        """Advances and offsets along the text and up of some of the glyphs, at a number of units to the em.

        What draws glyphs from right to left puts them an advance before their right ends, but takes the font's one
        for this. DirectWrite has the difference from it in the offsets.
        """
        before, narrow = list(advances), [at - start for at in range(start, end) if at in self.narrow]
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
            if self.shaper is not None and self.shaper.positions.UPRIGHT:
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
    has_forms: bool | None = None  # As ``gdi_indic.has_forms`` found.

    @classmethod
    def create(cls, face: FontFace, script: int, *, upright: bool = False) -> "ScriptShaper | None":
        """None for a face without any features for the script."""
        layout = LAYOUTS.get(script, OTHERS)
        # Without substitutions for Lao its positions do not count either.
        tags = layout.tags[1:] if script == LAO and "lao " not in face.substituted_scripts else layout.tags
        return cls.read(face, tags, upright and layout.upright or layout.layouts)

    @classmethod
    def for_item(cls, face: FontFace, tag: str) -> "ScriptShaper | None":
        """As ``create``, for text of GDI in the script that fonts call ``tag``, or some also by an older name.

        The engines for syllables, but for that of Sinhala, shape nothing in a font without substitutions for the
        script, those of India nothing in one without another layout table, and that of Khmer nothing in one that
        lacks either of these.
        """
        if tag in _IN_ORDER:
            return cls.read(face, (tag,))
        tags, layouts = _ITEMS.get(tag, ((tag,), (_ItemSubstitutions, _UniversalPositions)))
        shaper = cls.read(face, tags, layouts, idle=tag in ("tml2", "mlm2"))
        if shaper is None or tag == "sinh":
            return shaper
        if shaper.substitutions is None:
            return None
        if tag == "khmr":
            with face.tables() as font:
                return shaper if ENGINES[KHMER].needs.issubset(font.keys()) else None
        if tags in INDIC.values():
            with face.tables() as font:
                return None if _BESIDE.isdisjoint(font.keys()) else shaper
        # The older layout of Myanmar places nothing.
        return replace(shaper, positions=None) if shaper.substitutions.script == "mymr" else shaper

    @classmethod
    def read(
        cls, face: FontFace, tags: tuple[str, ...], layouts=(_Substitutions, _Positions), *, idle: bool = False
    ) -> "ScriptShaper | None":
        """As ``create``, for what fonts may call the script and the tables to read, of which ``idle`` keeps those that
        have the script but no rules for it."""
        if face.layout_scripts.isdisjoint(tags):
            return None
        with face.tables() as font:
            found = [layout(font, tags) if layout and layout.supports(font, tags) else None for layout in layouts]
        substitutions, positions = (layout if layout and (idle or layout.enabled()) else None for layout in found)
        return cls(substitutions, positions) if substitutions or positions else None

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

    def substitute(self, buffer: list[Entry], features: Sequence[str] | None = None) -> bool:
        """Apply the lookups in their order, of all features or of some. Those of the features for jamo and of the
        forms of joined letters reach only the entries that have them. Returns whether any was tried."""
        applied = False
        layout, present = self.substitutions, {entry.glyph for entry in buffer}
        wanted = layout.FEATURES if features is None else frozenset(features)
        for index in sorted(layout.enabled(wanted) if features is not None else layout.enabled()):
            if not self._coverage(layout, index).isdisjoint(present):
                tags = {tag for tag in SELECTIVE & wanted if index in layout.features.get(tag, ())}
                common = index in layout.required or any(
                    index in layout.features.get(tag, ()) for tag in wanted - SELECTIVE
                )
                layout.apply(buffer, index, EVERY | tags if common else frozenset(tags))
                present, applied = {entry.glyph for entry in buffer}, True
        return applied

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
    tables: frozenset[str]

    @classmethod
    def create(cls, face: FontFace) -> "_Face":
        with face.tables() as font:
            table = getattr(font["GDEF"].table, "GlyphClassDef", None) if "GDEF" in font else None
            classes = None
            if table is not None:
                classes = {font.getGlyphID(name): kind for name, kind in table.classDefs.items()}
            hidden = None
            if "GSUB" in font and 0x5D0 in face.cmap and 0x5D1 in face.cmap:
                hidden = frozenset(face.cmap.get(ord(character), 0) for character in FORMATTING)
            tables = frozenset(font.keys())
        return cls(classes, hidden, tables)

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
        return self._shaped(text, script, cmap, shaper, known, backward=backward, upright=upright)

    @staticmethod
    def _shaped(text, script, cmap, shaper, known, *, backward, upright) -> ShapedRun:
        if script in (ARABIC, SYRIAC):
            forms = syriac_forms if script == SYRIAC else joining_forms
            return _arabic(text, cmap, shaper, backward=backward, forms=forms)
        if script in INDIC and (shaper is None or shaper.substitutions is None or known.tables.isdisjoint(_BESIDE)):
            # Without substitutions for the script, or in a font with no other layout table, the engines of India do
            # nothing of their own: each character has its glyph, in the order of the text, no mark gets a dotted
            # circle, and the font's positions for the script are not applied either.
            return _generic(text, cmap, None, known, backward=backward)
        if script in INDIC:
            return _indic(text, cmap, shaper, known, INDIC[script][0], backward=backward)
        run_of = partial(_from_shown, cmap=cmap, shaper=shaper, known=known, backward=backward)
        if script == HEBREW and known.hidden is not None:
            return run_of(_hebrew(text), hidden=known.hidden)
        if script == THAANA and shaper is not None and shaper.substitutions:
            return run_of(_thaana(text), hidden=frozenset(cmap(FORMATTING)))
        if script == THAI and shaper is not None:
            return run_of(thai(text))
        if script == LAO and shaper is not None and shaper.substitutions and shaper.substitutions.script == "lao ":
            return run_of(_lao(text, circled=cmap(CIRCLE)[0] != 0))
        if script == HANGUL:
            return run_of(_of_clusters(hangul.clusters(text)), hidden=frozenset())
        if script in ENGINES and not upright and shaper is not None:
            engine = ENGINES[script]
            if not engine.needs <= known.tables:
                return _generic(text, cmap, None, known, backward=backward)
            hidden = frozenset(cmap(FORMATTING)) if engine.hides_glyphs else None
            shown = _of_clusters(khmer.clusters(text)) if script == KHMER else _clustered(text, engine)
            return run_of(shown, engine=engine, hidden=hidden)
        return _generic(text, cmap, shaper, known, backward=backward)


def paired(text: str, at: int) -> str:
    """The character beyond U+FFFF whose surrogates begin at ``at``, or nothing."""
    if "\ud800" <= text[at] <= "\udbff" and at + 1 < len(text) and "\udc00" <= text[at + 1] <= "\udfff":
        return chr(0x10000 + (ord(text[at]) - 0xD800 << 10) + ord(text[at + 1]) - 0xDC00)
    return ""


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
    substituted = shaper is not None and shaper.substitutions and shaper.substitute(buffer)
    blanks = [at for at, entry in enumerate(buffer) if len(entry.members) == 1 and text[entry.members[0]] in ZERO_WIDTH]
    run = _finished(buffer, attached, blanks, cmap, shaper, known.kind, backward=backward)
    if not substituted and run.shaper is None:
        run.restarts = {entry.members[0]: at for at, entry in enumerate(buffer)}
    return run


def _attached(text: str, at: int) -> bool:
    """Whether a character belongs to the one before: a joiner, a mark, and the second surrogate of a pair."""
    character = text[at]
    if "\udc00" <= character <= "\udfff" and at and paired(text, at - 1):
        return True
    character = paired(text, at) or character
    return character == ZWJ or is_mark(character)


class Shown(NamedTuple):
    """A character that an engine shapes: one of the text, a part of one, or a dotted circle."""

    character: str
    source: int  # The character of the text that it comes from.
    joined: bool = False  # Whether it belongs to the one before.
    feature: str | None = None  # One that it has besides those for all.
    blank: bool = False  # Whether a blank stands for it, which is still a mark to those after it.


def _from_shown(
    shown: Iterable[Shown],
    cmap,
    shaper: ScriptShaper | None,
    known: _Face,
    *,
    backward: bool,
    engine: _Engine | None = None,
    hidden: frozenset[int] | None = None,
) -> ShapedRun:
    """The run of the characters that a script's engine makes of a text, which are all that differs between most engines.

    The font's features apply in the stages of an ``engine`` for clusters, or else all at once. ``hidden`` are the
    glyphs that become blanks, or None for those of formatting characters. Each character of the text has the cluster
    of the last one from it.
    """
    shown = list(shown)
    buffer = [
        Entry(glyph, at, EVERY | {item.feature} if item.feature else EVERY, known.kind(glyph), (at,))
        for at, (glyph, item) in enumerate(zip(cmap("".join(item.character for item in shown)), shown, strict=True))
    ]
    substitute = (
        shaper.substitute if shaper is not None and shaper.substitutions else lambda buffer, features=None: False
    )
    if engine is None:
        substituted = substitute(buffer)
    else:
        buffer, shown, substituted = in_clusters(buffer, shown, engine, substitute)
    if hidden is None:
        blanks = [at for at, entry in enumerate(buffer) if shown[entry.cluster].character in ZERO_WIDTH]
    else:
        blanks = [at for at, entry in enumerate(buffer) if entry.glyph in hidden]
    unadvanced = frozenset(at for at, entry in enumerate(buffer) if shown[entry.cluster].blank)
    for at in unadvanced:
        buffer[at].glyph = cmap(" ")[0]
    joined = [item.joined for item in shown]
    run = _finished(buffer, joined, blanks, cmap, shaper, known.kind, backward=backward, unadvanced=unadvanced)
    if engine is not None:
        # A letter that a rule joins to a sign of the cluster before still begins its own, at the glyph of both.
        starts = {member: at for at, entry in enumerate(buffer) for member in entry.members}
        run.clusters = [
            start if item.joined else starts.get(at, start)
            for at, (item, start) in enumerate(zip(shown, run.clusters, strict=True))
        ]
    last = {item.source: at for at, item in enumerate(shown)}
    run.clusters = [run.clusters[last[at]] for at in range(len(last))]
    if not substituted and run.shaper is None and len(shown) == len(last):
        # Within a cluster the engine would find other clusters, or put a dotted circle before a mark.
        run.restarts = {at: at for at, item in enumerate(shown) if not item.joined}
    return run


def _of_clusters(clusters: Iterable[tuple[str, int, bool, str | None]]) -> Iterator[Shown]:
    """What the engine for Khmer or Hangul has made of a text. A feature that it gives to some characters, such as those
    for jamo, applies only to them."""
    for character, source, begins, feature in clusters:
        yield Shown(character, source, not begins, feature)


def _clustered(text: str, engine: _Engine) -> Iterator[Shown]:
    """Clusters of a letter and what belongs to it, vowel signs split, a dotted circle where the letter is missing,
    also after a reph, and forms of joined letters."""
    forms = joining_forms(text)
    for start, end in pairwise([*_clusters(text, engine), len(text)]):
        if circle := _belongs(text[start]):
            yield Shown(CIRCLE, start)
        # A reph that a feature makes is not known yet, and no different from other letters.
        known = engine.reph and not engine.reph_feature and text.startswith(engine.reph, start, end)
        for at in range(start, end):
            if known and at == start + len(engine.reph) and is_mark(text[at]):
                yield Shown(CIRCLE, at, True)
            for part in engine.split.get(text[at], text[at]):
                yield Shown(part, at, circle or at > start, forms[at] if part == text[at] else None)


def in_clusters(
    buffer: list[Entry], shown: list[Shown], engine: _Engine, substitute: Callable[..., bool]
) -> tuple[list[Entry], list[Shown], bool]:
    """The glyphs and characters of a run after what an engine does in each cluster and over all of them, and whether
    any lookup was tried. The characters move with their glyphs, as positions find a mark's letter by their order."""
    substituted, result, order = False, [], []
    starts = [at for at, item in enumerate(shown) if not item.joined]
    for start, end in pairwise([*starts, len(shown)]):
        cluster = buffer[start:end]
        rephs = _rephs(cluster, shown, engine, substitute)
        for stage in engine.early:
            substituted |= substitute(cluster, stage)
        ranks = _ranks(cluster, shown, engine, rephs)
        rank_of = {member: rank for entry, rank in zip(cluster, ranks, strict=True) for member in entry.members}
        order += sorted(range(start, end), key=rank_of.__getitem__)
        cluster = [entry for _, entry in sorted(zip(ranks, cluster, strict=True), key=lambda item: item[0])]
        for stage in engine.within:
            substituted |= substitute(cluster, stage)
        result += cluster
    if order != list(range(len(shown))):
        place = {number: at for at, number in enumerate(order)}
        result = [entry.renumbered(place.__getitem__) for entry in result]
        joined = [item.joined for item in shown]
        shown = [shown[number]._replace(joined=joined[at]) for at, number in enumerate(order)]
    for stage in engine.across:
        substituted |= substitute(result, stage)
    return result, shown, substituted


def _rephs(
    cluster: list[Entry], shown: list[Shown], engine: _Engine, substitute: Callable[..., bool]
) -> tuple[int, ...]:
    """The glyphs that the feature for a reph makes of one, as other features can join its characters, too."""
    at = "".join(shown[entry.cluster].character for entry in cluster).find(engine.reph) if engine.reph_feature else -1
    if at < 0:
        return ()
    made = [replace(entry) for entry in cluster[at : at + len(engine.reph)]]
    substitute(made, (engine.reph_feature,))
    return tuple(entry.glyph for entry in made)


def _ranks(cluster: list[Entry], shown: list[Shown], engine: _Engine, rephs: tuple[int, ...]) -> list[tuple[int, int]]:
    """What sorts the glyphs of a cluster: vowel signs before the letter and what else goes there, letters, a reph
    after those that nothing separates from it, and the rest. This begins anew after a halt that the font left alone.
    """
    texts = ["".join(shown[member].character for member in entry.members) for entry in cluster]
    ranks, start = [], 0
    while start < len(texts):
        end = next((at + 1 for at in range(start, len(texts)) if texts[at] == engine.halt), len(texts))
        end += texts[end : end + 1] == [ZWJ]
        reph = _spelled(texts[start:end], engine.reph)
        if engine.reph_feature and (reph != 1 or (cluster[start].glyph,) != rephs):
            reph = 0
        ranks += [(start, rank) for rank in _ranks_of(texts[start:end], engine, reph)]
        start = end
    return ranks


def _ranks_of(texts: list[str], engine: _Engine, reph: int) -> list[int]:
    """The ranks where nothing separates glyphs, the first ones of which are a reph."""
    ranks = [2] * len(texts)
    if reph:
        is_sign = lambda text: all(map(is_mark, text))  # noqa: E731
        after = next((at for at in range(reph, len(texts)) if is_sign(texts[at])), len(texts))
        ranks = [3] * reph + [2] * (after - reph) + [4] * (len(texts) - after)
    for sequence in engine.moved:
        for at in range(1, len(texts)):
            if count := _spelled(texts, sequence, at):
                ranks[at : at + count] = [1] * count
                break
    for at, text in enumerate(texts):
        if not text:
            ranks[at] = ranks[at - 1] if at else 0  # A glyph that the font has added to the one before.
        elif text[0] in engine.pre_base:
            ranks[at] = 0
    return ranks


def _spelled(texts: list[str], sequence: str, start: int = 0) -> int:
    """How many of the glyphs from ``start`` on have the characters of a sequence, 0 if they have others."""
    found = ""
    for at in range(start, len(texts)):
        found += texts[at]
        if found == sequence:
            return at + 1 - start
        if not sequence.startswith(found):
            break
    return 0


def _belongs(character: str) -> bool:
    """Whether a character belongs to the letter before it."""
    return is_mark(character) or character in JOINERS


def _clusters(text: str, engine: _Engine) -> list[int]:
    """Where clusters begin. Marks need a letter, a letter after a joining sign belongs to the one before it, and a
    sign that the engine does not allow after what is there begins a cluster of its own."""
    starts, base = [], False
    for at, character in enumerate(text):
        others = engine.never_after.get(character)
        if not base or not (
            _belongs(character)
            and not text.endswith(engine.never_at.get(character, ()), 0, at)
            and (others is None or set(others).isdisjoint(text[starts[-1] : at]))
            or text.endswith(engine.joiners, 0, at)
            and unicodedata.category(character) == "Lo"
        ):
            starts.append(at)
            # A cluster without its letter has a dotted circle for one.
            base = unicodedata.category(character)[0] in "LNM" or character in ("\u00a0", *JOINERS, CIRCLE)
    return starts


def thai(text: str) -> list[Shown]:
    """Sara am comes apart into nikhahit and sara aa, and the nikhahit goes before the marks above.

    This engine shapes Thai only in a font that has OpenType layout for it. A
    mark that begins a run stands on a dotted circle. Marks find their base in
    the characters as the engine has reordered them.
    """
    shown = [(CIRCLE, 0)] if text and is_mark(text[0]) else []
    for at, character in enumerate(text):
        if character == SARA_AM:
            place = len(shown)
            while place and shown[place - 1][0] in ABOVE:
                place -= 1
            shown.insert(place, (NIKHAHIT, at))
            character = SARA_AA
        shown.append((character, at))
    return [Shown(character, at, is_mark(character)) for character, at in shown]


def _lao(text: str, *, circled: bool = True) -> list[Shown]:
    """Clusters of a letter, the marks below it, a virama and the marks above, in which a sara am comes apart as in
    Thai. A mark that has no letter, or comes after one of a later kind, stands on a dotted circle if the font has it.

    A text that starts with a character of no script, such as a digit, has blanks for the nikhahits of its sara ams.
    """
    blank = not "\u0e80" <= text[:1] <= "\u0eff"
    shown: list[Shown] = []
    last = None  # The kind of the last mark in a cluster, 0 after its letter, or None where no mark can follow.
    for at, character in enumerate(text):
        if character in JOINERS and shown:
            shown.append(Shown(character, at, True))
            continue
        if not is_mark(character) and character != _LAO_AM:
            shown.append(Shown(character, at))
            last = 0 if character in _LAO_LETTERS else None
            continue
        kind = _lao_kind(character)
        if kind == 2 and last is None and shown and unicodedata.category(shown[-1].character) in ("Lo", "Cf"):
            shown.append(Shown(character, at, True))
            continue
        if alone := kind not in _LAO_NEXT[last]:
            if circled:
                shown.append(Shown(CIRCLE, at))
            last = 0
        place = len(shown)
        if character == _LAO_AM:
            while place and ((mark := shown[place - 1].character) in JOINERS or is_mark(mark) and _lao_kind(mark) == 3):
                place -= 1
            shown.insert(place, Shown(_LAO_NIKHAHIT, at, True, blank=blank))
            shown.append(Shown(_LAO_AA, at, True))
            last = None
        else:
            # A mark below goes before a virama, but nothing else changes places.
            shown.insert(place - (last > kind), Shown(character, at, True))
            last = None if alone else max(last, kind)
    return shown


def _lao_kind(mark: str) -> int:
    return 1 if mark in _LAO_BELOW else 2 if mark == _LAO_VIRAMA else 3


def _indic(text: str, cmap, shaper: ScriptShaper, known: _Face, tag: str, *, backward: bool) -> ShapedRun:
    """A syllable is one cluster. Marks keep the width that the font gives them."""
    buffer, shown, clusters = indic.shaped(text, cmap, shaper.substitutions, tag)
    blanks = [at for at, one in enumerate(buffer) if len(one.members) == 1 and shown[one.members[0]] in indic.BLANK]
    run = _run(buffer, clusters, blanks, cmap, shaper, known.kind, backward=backward, always=True)
    run.narrow = frozenset(blanks)
    return run


def _hebrew(text: str) -> Iterator[Shown]:
    text = ordered_points(text)
    for at, (character, joined) in enumerate(zip(text, pointed(text), strict=True)):
        if joined is None:
            yield Shown(CIRCLE, at)
        yield Shown(character, at, joined is not False)


def _thaana(text: str) -> Iterator[Shown]:
    """The engine for Hebrew shapes Thaana too. A vowel sign belongs to the letter before it, or stands on a dotted
    circle, and the glyphs that it hides are those of formatting characters, glyph 0 too where the font lacks them."""
    for at, character in enumerate(text):
        sign = "\u07a6" <= character <= "\u07b0"
        if sign and not (at and ("\u0780" <= text[at - 1] <= "\u07a5" or text[at - 1] == "\u07b1")):
            yield Shown(CIRCLE, at)
        yield Shown(character, at, sign)


def _arabic(text: str, cmap, shaper: ScriptShaper | None, *, backward: bool, forms=joining_forms) -> ShapedRun:
    if not (shaper and shaper.substitutions):
        # Without OpenType forms the letters keep their own glyphs, whatever presentation forms the font has, and
        # marks stand where they are.
        run = _finished(
            [Entry(glyph, at, EVERY, 0, (at,)) for at, glyph in enumerate(cmap(text))],
            [attaches(character) for character in text],
            [at for at, character in enumerate(text) if character in ZERO_WIDTH],
            cmap,
            shaper,
            lambda glyph: 0,
            backward=backward,
        )
        if run.shaper is None:
            run.restarts = {at: at for at in range(len(text))}
        return run
    text = ordered_text(text)
    reading = shown = circled(text)
    if not backward and any(forms(text)):
        # Letters that go from left to right are taken for text that someone has turned around already.
        if any(map(attaches, text)):
            run = _turned(shown, cmap, shaper, forms)
            run.clusters = uncircled(run.clusters, shown, text)
            return run
        reading = shown[::-1]
    buffer = shaper.substitutions.substituted(reading, cmap(reading), forms(reading))
    if reading is not shown:
        last = len(shown) - 1
        buffer = [entry.renumbered(lambda at: last - at) for entry in reversed(buffer)]
    run = _joined(buffer, shown, cmap, shaper, backward=backward)
    if reading is not shown:
        # Positioned turned around too, as the engine shaped them.
        run.clusters, run.turned = _first_glyphs_of(buffer, range(len(shown))), True
    run.clusters = uncircled(run.clusters, shown, text)
    return run


def _first_glyphs_of(buffer: list[Entry], group: Sequence[int]) -> list[int]:
    """For each character of a text its cluster, which is the first glyph of any character in its group."""
    first: dict[int, int] = {}
    for at, entry in enumerate(buffer):
        for member in entry.members or (entry.cluster,):  # Glyphs that a rule added have no characters of their own.
            first.setdefault(group[member], at)
    return [first[number] for number in group]


def _joined(buffer: list[Entry], shown: str, cmap, shaper: ScriptShaper, *, backward: bool) -> ShapedRun:
    """The run of glyphs that the engine for Arabic has shaped."""
    layout = shaper.substitutions
    blanks = [at for at, entry in enumerate(buffer) if shown[entry.cluster] in ZERO_WIDTH]
    # The abbreviation mark that begins a text from left to right is a run of its own, and keeps its width there.
    alone = UNADVANCED.issuperset(shown)
    unadvanced = frozenset(at for at, entry in enumerate(buffer) if not alone and shown[entry.cluster] in UNADVANCED)
    attached = [attaches(character) for character in shown]
    kind = lambda glyph: layout.glyph_class(glyph, " ")  # noqa: E731
    run = _finished(buffer, attached, blanks, cmap, shaper, kind, backward=backward, always=True, unadvanced=unadvanced)
    if layout.classes is None:
        run.marks = frozenset()  # They have no width, but DirectWrite takes them for letters.
    return run


def _turned(text: str, cmap, shaper: ScriptShaper, forms) -> ShapedRun:
    """Arabic letters with marks that are read from left to right.

    The engine turns the text around, each letter with the marks after it, shapes and positions it so, and turns the
    glyphs back. Each cluster then begins with its marks, and its letter is the glyph that DirectWrite has its cluster
    start at, which ``starts`` tells.
    """
    groups = marked_letters(text)
    order = [at for group in reversed(groups) for at in group]
    reading = "".join(text[at] for at in order)
    shaped = shaper.substitutions.substituted(reading, cmap(reading), forms(reading))
    buffer = [entry.renumbered(order.__getitem__) for entry in reversed(shaped)]
    run = _joined(buffer, text, cmap, shaper, backward=False)
    group_of = {at: number for number, group in enumerate(groups) for at in group}
    run.clusters, run.turned = _first_glyphs_of(buffer, [group_of[at] for at in range(len(text))]), True
    if run.entries is not None:
        # Positioning finds the letter of a mark among the glyphs before it in the text turned around.
        place = {at: number for number, at in enumerate(order)}
        run.entries = [entry.renumbered(place.get) for entry in run.entries]
    run.starts = frozenset(at for at, entry in enumerate(buffer) if not attaches(text[entry.cluster]))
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
    return _run(
        buffer,
        clusters(buffer, attached),
        blanks,
        cmap,
        shaper,
        kind,
        backward=backward,
        always=always,
        unadvanced=unadvanced,
    )


def _run(
    buffer: list[Entry],
    clusters: list[int],
    blanks: Sequence[int],
    cmap: Callable[[str], list[int]],
    shaper: ScriptShaper | None,
    kind: Callable[[int], int],
    *,
    backward: bool,
    always: bool,
    unadvanced: frozenset[int] = frozenset(),
) -> ShapedRun:
    """The run of shaped glyphs with its clusters. ``blanks`` are the places of glyphs that become spaces.

    With ``always`` positions are kept that move nothing.
    """
    marks = frozenset(at for at, entry in enumerate(buffer) if entry.mark_class == MARK) - set(blanks)
    if blanks:
        blank = cmap(" ")[0]
        for at in blanks:
            buffer[at].glyph, buffer[at].mark_class = blank, kind(blank)
    result = ShapedRun([entry.glyph for entry in buffer], clusters, backward=backward)
    result.narrow, result.marks = marks | frozenset(blanks) | unadvanced, marks
    if shaper is not None and shaper.touches(set(result.glyphs)) and (always or _moves(buffer, shaper, backward)):
        result.entries, result.shaper = buffer, shaper
    if result.narrow and result.entries is None:
        result.entries = buffer
    return result


def _moves(buffer: list[Entry], shaper: ScriptShaper, backward: bool) -> bool:
    """Whether a font moves any glyph of a run, as otherwise it does not in a part of it either.

    A cursive join can take away an advance.
    """
    advances, offsets = shaper.positioned(buffer, [0] * len(buffer), shaper.positions.units_per_em, backward=backward)
    return any(advances) or any(map(any, offsets))
