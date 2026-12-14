"""Whether shaping would change glyphs that GDI+ lays out in a block.

Such text goes through DirectWrite, which applies these features of a font
without being asked. A font that uses none of them on a text gives the same
glyphs and advances as the ``cmap`` and ``hmtx`` tables. What it does where a
font has a ligature or kerning, and how it rounds that, is up to Windows'
shaping engine.
"""

from collections.abc import Iterator, Sequence
from io import BytesIO

from fontTools.ttLib import TTFont

from ..font import FontFace

FEATURES = {
    "GSUB": ("rlig", "locl", "ccmp", "calt", "liga", "clig", "rvrn"),
    "GPOS": ("kern", "mark", "mkmk", "dist"),
}
LIGATURE, PAIR, EXTENSIONS = ("GSUB", 4), ("GPOS", 2), {("GSUB", 7), ("GPOS", 9)}
# The scripts of ``line_breaking`` and what fonts call them.
TAGS = {1: "latn", 3: "grek", 4: "cyrl", 5: "armn", 24: "geor", 28: "ogam", 29: "runr", 32: "brai"}


class Features:
    """The lookups that a face has for one script, by glyph index."""

    def __init__(self, face: FontFace, script: int):
        # Glyphs that some lookup changes in some place, and pairs that certainly make a difference.
        self.alone: set[int] = set()
        self.ligatures: dict[int, list[tuple[int, ...]]] = {}
        self.pairs: list = []
        with TTFont(BytesIO(face.data), fontNumber=face.index, lazy=True) as font:
            for tag in FEATURES:
                if tag in font:
                    for kind, table in _subtables(font[tag].table, tag, TAGS.get(script, "DFLT")):
                        self._add(font, tag, kind, table)

    def _add(self, font: TTFont, tag: str, kind: int, table) -> None:
        index = font.getGlyphID
        if (tag, kind) == LIGATURE:
            for first, ligatures in table.ligatures.items():
                parts = [tuple(index(name) for name in ligature.Component) for ligature in ligatures]
                self.ligatures.setdefault(index(first), []).extend(parts)
        elif (tag, kind) == PAIR:
            names = font.getGlyphOrder()
            covered = {index(name) for name in table.Coverage.glyphs}
            if table.Format == 1:
                pairs = {
                    (index(first), index(record.SecondGlyph))
                    for first, values in zip(table.Coverage.glyphs, table.PairSet, strict=True)
                    for record in values.PairValueRecord
                    if _moves(record.Value1) or _moves(record.Value2)
                }
                self.pairs.append((covered, lambda first, second: (first, second) in pairs))
                return
            before, after = table.ClassDef1.classDefs, table.ClassDef2.classDefs

            def kerned(first: int, second: int) -> bool:
                record = table.Class1Record[before.get(names[first], 0)].Class2Record[after.get(names[second], 0)]
                return _moves(record.Value1) or _moves(record.Value2)

            self.pairs.append((covered, kerned))
        else:
            for coverage in _first_glyphs(table):
                self.alone.update(index(name) for name in coverage.glyphs)

    def change(self, glyphs: Sequence[int]) -> bool:
        """Whether any lookup can apply to a run of glyphs."""
        if not self.alone.isdisjoint(glyphs):
            return True
        for at, first in enumerate(glyphs):
            for parts in self.ligatures.get(first, ()):
                if tuple(glyphs[at + 1 : at + 1 + len(parts)]) == parts:
                    return True
            if at + 1 < len(glyphs):
                # Only the first subtable that covers the glyph counts, unless it has nothing to say about the pair.
                second = glyphs[at + 1]
                if any(first in covered and kerned(first, second) for covered, kerned in self.pairs):
                    return True
        return False


def _subtables(table, tag: str, script: str) -> Iterator[tuple[int, object]]:
    if table.ScriptList is None or table.FeatureList is None or table.LookupList is None:
        return
    scripts = {record.ScriptTag: record.Script for record in table.ScriptList.ScriptRecord}
    chosen = scripts.get(script) or scripts.get("DFLT") or scripts.get("latn")
    language = chosen and chosen.DefaultLangSys
    if not language:
        return
    records = table.FeatureList.FeatureRecord
    wanted = [records[index] for index in language.FeatureIndex if records[index].FeatureTag in FEATURES[tag]]
    required = getattr(language, "ReqFeatureIndex", 0xFFFF)
    if required != 0xFFFF:
        wanted.append(records[required])
    for index in {index for record in wanted for index in record.Feature.LookupListIndex}:
        lookup = table.LookupList.Lookup[index]
        for subtable in lookup.SubTable:
            kind = lookup.LookupType
            if (tag, kind) in EXTENSIONS:
                kind, subtable = subtable.ExtensionLookupType, subtable.ExtSubTable
            yield kind, subtable


def _first_glyphs(table) -> list:
    """Coverages of the glyphs that a lookup can begin with or attach. Simple substitutions have them as a mapping."""
    for name in ("mapping", "alternates"):
        if (mapping := getattr(table, name, None)) is not None:
            return [_Glyphs(mapping)]
    for name in ("Coverage", "MarkCoverage", "Mark1Coverage", "InputCoverage"):
        if (coverage := getattr(table, name, None)) is not None:
            return coverage[:1] if isinstance(coverage, list) else [coverage]
    return []


class _Glyphs:
    def __init__(self, glyphs):
        self.glyphs = tuple(glyphs)


def _moves(value) -> bool:
    return value is not None and any(vars(value).values())


class Shaping:
    """What ``Features`` finds in the faces of one picture."""

    def __init__(self):
        self._features: dict[tuple[int, int, int], Features] = {}

    def changes(self, face: FontFace, glyphs: Sequence[int], script: int) -> bool:
        """Whether a run of glyphs may come out of shaping as anything else."""
        if not face.layout_scripts:
            return False
        key = id(face.data), face.index, script
        if key not in self._features:
            self._features[key] = Features(face, script)
        return self._features[key].change(glyphs)
