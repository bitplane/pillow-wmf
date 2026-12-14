"""Ligatures, kerning and other OpenType features of the text that GDI+ lays out in a block.

Such text goes through DirectWrite, without a language or a choice of features,
and from there to the same shaping library as GDI's. These scripts need nothing
but its generic engine: that applies ``SUBSTITUTIONS`` in one pass over the
glyphs of a run, and ``POSITIONS`` later, for each part of the run that is on a
line and at each size by itself. The features are those of the default language
of the run's script, or else of ``latn`` or ``DFLT``. A ``kern`` table outside
GPOS has no effect. Arabic has the engine that it has in GDI, see
``pillow_wmf.shaping``, and its features come from ``arab`` or ``DFLT`` only.

Hebrew has an engine that hides joiners and direction marks by their glyphs, if
the font has a GSUB table. Where it lacks any of these four characters, theirs is
the glyph for everything that is missing. So this is hidden, too, and no other
font is asked for such a character.

Runs are in the order of the text, also those that are read from right to left.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from io import BytesIO
from itertools import chain

from ..font import FontFace
from ..font_tables import NumberedFont
from ..gdi import UnsupportedOperation
from ..opentype import MARK, Entry
from ..positioning import ArabicPositioner, Positions
from ..shaping import STAGES, ArabicShaper, joining_forms
from ..substitution import Substitutions
from .line_breaking import ARABIC, HEBREW

# The scripts of ``line_breaking`` and what fonts call them. Characters without a script of their own are Latin.
TAGS = {1: "latn", 3: "grek", 4: "cyrl", 5: "armn", 6: "hebr", 24: "geor", 28: "ogam", 29: "runr", 32: "brai"}
EVERY = frozenset(("any",))
FORMATTING = "\u200c\u200d\u200e\u200f"


class _Substitutions(Substitutions):
    FEATURES = frozenset(("locl", "ccmp", "rlig", "rclt", "calt", "liga", "clig", "rvrn"))


class _Positions(Positions):
    FEATURES = frozenset(("kern", "mark", "mkmk", "dist"))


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
    # The places of glyphs that became blanks without a width.
    hidden: frozenset[int] = frozenset()

    def positioned(self, start: int, end: int, advances: Sequence[int], size: int):
        """Advances and offsets to the right and up of some of the glyphs, at a number of units to the em."""
        hidden = [at - start for at in self.hidden if start <= at < end]
        advances = list(advances)
        for at in hidden:
            advances[at] = 0
        advances, offsets = self.shaper.positioned(self.entries[start:end], advances, size)
        for at in hidden:
            advances[at] = 0
        return advances, offsets

    def positioned_backward(self, start: int, end: int, advances: Sequence[int], size: int):
        """The same with offsets to the left, for text from right to left.

        What draws such glyphs puts them an advance before their right ends, but takes the one without kerning.
        DirectWrite has the difference in the offsets.
        """
        moved, offsets = self.positioned(start, end, advances, size)
        found = [
            (after - before - right, up) for before, after, (right, up) in zip(advances, moved, offsets, strict=True)
        ]
        return moved, found


@dataclass
class ScriptShaper:
    """The tables of a face for one script."""

    substitutions: _Substitutions | ArabicShaper | None
    positions: _Positions | ArabicPositioner | None
    _covered: dict[tuple[str, int], frozenset[int]] = field(default_factory=dict, repr=False)

    @classmethod
    def create(cls, face: FontFace, script: int) -> "ScriptShaper | None":
        """None for a face without any features for the script."""
        scripts = TAGS.get(script, "DFLT"), "latn", "DFLT"
        layouts = _Substitutions, _Positions
        if script == ARABIC:
            scripts, layouts = ("arab", "DFLT"), (_ArabicSubstitutions, ArabicPositioner)
        if face.layout_scripts.isdisjoint(scripts):
            return None
        with NumberedFont(BytesIO(face.data), fontNumber=face.index, lazy=True) as font:
            found = [layout(font, scripts) if layout.supports(font, scripts) else None for layout in layouts]
        found = [layout if layout and layout.enabled() else None for layout in found]
        return cls(*found) if any(found) else None

    def _touching(self, layout, glyphs: set[int]) -> bool:
        return any(not self._coverage(layout, index).isdisjoint(glyphs) for index in layout.enabled())

    def _coverage(self, layout, index: int) -> frozenset[int]:
        """The glyphs that a lookup can begin with."""
        key = layout.TAG, index
        if key not in self._covered:
            lookup = layout.lookups[index]
            self._covered[key] = frozenset().union(*(_first_glyphs(table) for table in lookup.subtables))
        return self._covered[key]

    def shape(self, glyphs: Sequence[int], text: str = "") -> ShapedRun:
        """The glyphs for those of single characters. ``text`` is needed for Arabic."""
        layout = self.substitutions or self.positions
        arabic = isinstance(self.substitutions, ArabicShaper)
        if arabic:
            buffer = self.substitutions.substituted(text, glyphs, joining_forms(text))
        else:
            buffer = [Entry(glyph, at, EVERY, layout.glyph_class(glyph), (at,)) for at, glyph in enumerate(glyphs)]
        if self.substitutions and not arabic:
            present = set(glyphs)
            for index in sorted(self.substitutions.enabled()):
                if not self._coverage(self.substitutions, index).isdisjoint(present):
                    self.substitutions.apply(buffer, index, EVERY)
                    present = {entry.glyph for entry in buffer}
        if layout.classes and any(entry.mark_class == MARK for entry in buffer):
            raise UnsupportedOperation("combining marks are not yet supported")
        clusters, current = [0] * len(glyphs), 0
        starts = {member: at for at, entry in enumerate(buffer) for member in entry.members}
        for at in range(len(glyphs)):
            current = clusters[at] = max(current, starts.get(at, current))
        result = ShapedRun([entry.glyph for entry in buffer], clusters)
        if self.positions and self._touching(self.positions, set(result.glyphs)):
            # Where a font moves nothing in the whole run, it does not in a part of it.
            advances, offsets = self.positioned(buffer, [0] * len(buffer), self.positions.units_per_em)
            # A cursive join can take away an advance.
            if arabic or any(advances) or any(map(any, offsets)):
                result.entries, result.shaper = buffer, self
        return result

    def positioned(self, entries: list[Entry], advances: Sequence[int], size: int):
        present = {entry.glyph for entry in entries}
        lookups = [
            index for index in self.positions.enabled() if not self._coverage(self.positions, index).isdisjoint(present)
        ]
        return self.positions.position(entries, advances, (size, size), lookups)


def _first_glyphs(table) -> frozenset[int]:
    if isinstance(table, dict):
        return frozenset(table)
    # A pair table begins with a flag, contexts with their kind, and the others with what they cover.
    return frozenset(table[1] if isinstance(table[0], bool | str) else table[0])


class Shaping:
    """The shapers for the faces of one picture."""

    def __init__(self):
        self._shapers: dict[tuple[int, int, int], ScriptShaper | None] = {}
        self._formatting: dict[tuple[int, int], frozenset[int]] = {}

    def shape(self, face: FontFace, glyphs: Sequence[int], script: int, text: str = "") -> ShapedRun:
        """The glyphs of a run for those of its single characters."""
        key = id(face.data), face.index, script
        if key not in self._shapers:
            self._shapers[key] = ScriptShaper.create(face, script)
        shaper = self._shapers[key]
        if script == ARABIC and not (shaper and shaper.substitutions) and any(joining_forms(text)):
            # The shaping library looks for the characters of Arabic presentation forms then.
            raise UnsupportedOperation("Arabic is not yet supported in fonts without OpenType forms")
        run = shaper.shape(glyphs, text) if shaper else ShapedRun(list(glyphs), list(range(len(glyphs))))
        if script == HEBREW:
            self._hide(run, face)
        return run

    def _hide(self, run: ShapedRun, face: FontFace) -> None:
        """What the engine for Hebrew hides. Without a GSUB table, or alef and bet, it is another one that does not."""
        key = id(face.data), face.index
        if key not in self._formatting:
            with NumberedFont(BytesIO(face.data), fontNumber=face.index, lazy=True) as font:
                found = "GSUB" in font and 0x5D0 in face.cmap and 0x5D1 in face.cmap
            self._formatting[key] = frozenset(face.cmap.get(ord(c), 0) for c in FORMATTING) if found else frozenset()
        formatting = self._formatting[key]
        run.hidden = frozenset(at for at, glyph in enumerate(run.glyphs) if glyph in formatting)
        for at in run.hidden:
            run.glyphs[at] = face.cmap.get(0x20, 0)
            if run.entries is not None:
                run.entries[at].glyph = run.glyphs[at]
