"""What OpenType substitution and positioning share: a script's features, lookups and contextual rules."""

from __future__ import annotations

import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, replace
from math import inf
from threading import local

from .font_tables import damaged_table

BASE, LIGATURE, MARK = 1, 2, 3
# How deep contextual lookups may call others. Fonts do so three deep; one that calls itself could go on forever.
MOST_NESTED = 64
# How many lookups one match may lead to. Lookups that each call the next one twice would else double at every depth.
MOST_APPLIED = 1024


@dataclass(frozen=True, slots=True)
class _Lookup:
    kind: int
    flag: int
    mark_set: frozenset | None
    subtables: tuple


@dataclass(slots=True)
class Entry:
    """A glyph being laid out: its features, its GDEF class and the characters it draws."""

    glyph: int
    cluster: int
    features: frozenset
    mark_class: int
    members: tuple
    # What the engine for the scripts of India takes it for in its syllable. A glyph that a feature adds has none.
    role: str | None = None

    def renumbered(self, place: Callable[[int], int]) -> Entry:
        """The same with other numbers for its characters."""
        return replace(self, cluster=place(self.cluster), members=tuple(map(place, self.members)))


def script_tags(font, tag):
    """The scripts one of a font's OpenType layout tables covers, none without the table."""
    scripts = getattr(font[tag].table, "ScriptList", None) if tag in font else None
    return frozenset() if scripts is None else frozenset(record.ScriptTag for record in scripts.ScriptRecord)


def check_places(places, items):
    """Raise ``IndexError`` unless there is an item for each of the places that a table gives glyphs."""
    if max(places, default=-1) >= len(items):
        raise IndexError("A layout table refers to more than it has")


def _class_definition(table):
    return {} if table is None else dict(table.classDefs)


def _class_test(definition):
    """A matcher of glyphs in a class of ``definition``, by class value."""
    return lambda value: lambda glyph: definition.get(glyph, 0) == value


class _Progress(local):
    """How many lookups the match at hand has led to, and where the glyphs of the rule that calls one end.

    Each thread has its own, as they share the fonts.
    """

    applied, end = 0, inf


class OpenTypeLayout:
    """The lookups of one OpenType layout table for a script, and the GDEF classes of a face, by glyph index.

    ``SCRIPTS`` are the tags to look for, of which the first one in the font
    counts. Only the lookups of ``FEATURES``, or of all features, are read. The script's
    language system for ``LANGUAGE`` counts if it has one, and else its default.
    """

    TAG, EXTENSION = "", 0
    SCRIPTS, FEATURES, LANGUAGE = ("arab",), None, None
    _progress = _Progress()
    # How fontTools names the table's contextual rules and their lookup records.
    RULE, RECORD = "", ""

    def __init__(self, font, scripts=None):
        self._family = font.family
        self._count = font.getGlyphCount()
        gdef = font["GDEF"].table if "GDEF" in font else None
        classes = getattr(gdef, "GlyphClassDef", None)
        self.classes = None if classes is None else dict(classes.classDefs)
        attach = getattr(gdef, "MarkAttachClassDef", None)
        self.attach = {} if attach is None else dict(attach.classDefs)
        sets = getattr(gdef, "MarkGlyphSetsDef", None)
        self.mark_sets = [] if sets is None else [frozenset(coverage.glyphs) for coverage in sets.Coverage]
        table = font[self.TAG].table
        found = {record.ScriptTag: record.Script for record in reversed(table.ScriptList.ScriptRecord)}
        self.script = next(tag for tag in scripts or self.SCRIPTS if tag in found)
        script = found[self.script]
        languages = {record.LangSysTag: record.LangSys for record in script.LangSysRecord or ()}
        language = languages.get(self.LANGUAGE, script.DefaultLangSys)
        indices = [] if language is None else list(language.FeatureIndex)
        required = getattr(language, "ReqFeatureIndex", 0xFFFF)
        records = table.FeatureList.FeatureRecord
        self.features = {}
        for index in indices:
            self.features.setdefault(records[index].FeatureTag, set()).update(records[index].Feature.LookupListIndex)
        self.required = set() if required == 0xFFFF else set(records[required].Feature.LookupListIndex)
        lookups = table.LookupList.Lookup if table.LookupList is not None else []
        self._nested = self.required.union(*self.features.values()) if self.FEATURES is None else self.enabled()
        self.lookups = {}
        while self._nested:
            index = self._nested.pop()
            if index not in self.lookups:
                self.lookups[index] = self._lookup(lookups[index])

    def enabled(self, tags=None):
        """The lookups of some features, or of all in ``FEATURES``, with those of the required one."""
        return self.required.union(*(self.features.get(tag, ()) for tag in tags or self.FEATURES))

    @classmethod
    def supports(cls, font, scripts=None):
        """Whether the face's table has one of the scripts."""
        return not script_tags(font, cls.TAG).isdisjoint(scripts or cls.SCRIPTS)

    def _has(self, *glyphs):
        """Whether the font has some glyphs.

        One that was cut down without its layout tables names glyphs that it
        lost. Those match nothing in a text, and a substitution by one is left
        out, as tools that cut down a font's tables too leave it out.
        """
        return max(glyphs, default=0) < self._count

    def _lookup(self, lookup):
        flag = lookup.LookupFlag
        mark_set = self.mark_sets[lookup.MarkFilteringSet] if flag & 0x10 else None
        kind = lookup.LookupType
        tables = lookup.SubTable
        if kind == self.EXTENSION:
            kinds = {table.ExtensionLookupType for table in tables}
            if len(kinds) > 1:
                raise ValueError("A lookup's subtables are of different types")
            kind, tables = max(kinds, default=kind), [table.ExtSubTable for table in tables]
        subtables = [self._subtable(kind, table) for table in tables]
        return _Lookup(kind, flag, mark_set, tuple(subtables))

    def _context_table(self, chained, table):
        """A contextual subtable as matchers of (backtrack, input after the first, lookahead) and its rules."""
        fmt = table.Format
        prefix = "Chain" if chained else ""

        def records(rule):
            found = tuple((r.SequenceIndex, r.LookupListIndex) for r in getattr(rule, self.RECORD))
            self._nested.update(index for _, index in found)
            return found

        if fmt == 1:
            coverage = {glyph: index for index, glyph in enumerate(table.Coverage.glyphs)}
            sets = getattr(table, f"{prefix}{self.RULE}RuleSet")
            rules = []
            for rule_set in sets:
                group = []
                for rule in getattr(rule_set, f"{prefix}{self.RULE}Rule") if rule_set else ():
                    back = tuple(rule.Backtrack) if chained else ()
                    ahead = tuple(rule.LookAhead) if chained else ()
                    group.append((back, tuple(rule.Input), ahead, records(rule)))
                rules.append(tuple(group))
            check_places(coverage.values(), rules)
            return ("glyphs", coverage, None, tuple(rules))
        if fmt == 2:
            coverage = dict.fromkeys(table.Coverage.glyphs, 0)
            if chained:
                definitions = tuple(
                    _class_definition(getattr(table, name))
                    for name in ("BacktrackClassDef", "InputClassDef", "LookAheadClassDef")
                )
            else:
                definitions = (_class_definition(table.ClassDef),) * 3
            sets = getattr(table, f"{prefix}{self.RULE}ClassSet")
            rules = []
            for rule_set in sets:
                group = []
                for rule in getattr(rule_set, f"{prefix}{self.RULE}ClassRule") if rule_set else ():
                    back = tuple(rule.Backtrack) if chained else ()
                    ahead = tuple(rule.LookAhead) if chained else ()
                    inputs = tuple(rule.Input) if chained else tuple(rule.Class)
                    group.append((back, inputs, ahead, records(rule)))
                rules.append(tuple(group))
            return ("classes", coverage, definitions, tuple(rules))

        def coverages(tables):
            return tuple(frozenset(c.glyphs) for c in tables)

        if chained:
            back, inputs, ahead = (
                coverages(table.BacktrackCoverage),
                coverages(table.InputCoverage),
                coverages(table.LookAheadCoverage),
            )
        else:
            back, inputs, ahead = (), coverages(table.Coverage), ()
        return ("coverage", inputs[0], None, ((back, inputs[1:], ahead, records(table)),))

    def glyph_class(self, glyph, character=None):
        if self.classes is not None:
            return self.classes.get(glyph, 0)
        return MARK if character is not None and unicodedata.category(character) == "Mn" else BASE

    def _ignored(self, entry, lookup):
        kind = entry.mark_class
        flag = lookup.flag
        if kind == BASE:
            return bool(flag & 2)
        if kind == LIGATURE:
            return bool(flag & 4)
        if kind == MARK:
            if flag & 8:
                return True
            if lookup.mark_set is not None and entry.glyph not in lookup.mark_set:
                return True
            if flag & 0xFF00 and self.attach.get(entry.glyph, 0) != flag >> 8:
                return True
        return False

    def _match(self, buffer, position, lookup, features, tests):
        """The positions after ``position`` matching ``tests`` in turn, passing over ignored glyphs, or None."""
        matched, current = [], position
        for test in tests:
            current = self._following(buffer, current, lookup)
            if current is None or not test(buffer[current].glyph):
                return None
            if features is not None and not features & buffer[current].features:
                return None
            matched.append(current)
        return matched

    def _following(self, buffer, position, lookup):
        """The next glyph that a rule may take, or None.

        A rule that another one calls for takes none behind those of that one. It may look at them, and at any before.
        """
        position = self._step(buffer, position, lookup, 1)
        return None if position is None or position >= self._progress.end else position

    def _step(self, buffer, position, lookup, direction):
        position += direction
        while 0 <= position < len(buffer):
            if not self._ignored(buffer[position], lookup):
                return position
            position += direction
        return None

    def _beside(self, buffer, position, lookup, step, tests):
        """Whether the glyphs before (``step`` -1) or after a position pass the tests, from the nearest one on."""
        for test in tests:
            position = self._step(buffer, position, lookup, step)
            if position is None or not test(buffer[position].glyph):
                return False
        return True

    def _apply_context(self, buffer, position, lookup, features, table, depth):
        kind, coverage, definitions, rule_sets = table
        glyph = buffer[position].glyph
        if glyph not in coverage:
            return None
        if kind == "glyphs":
            candidates, tests = rule_sets[coverage[glyph]], (lambda value: value.__eq__,) * 3
        elif kind == "classes":
            first = definitions[1].get(glyph, 0)
            candidates = rule_sets[first] if first < len(rule_sets) else ()
            tests = tuple(_class_test(definition) for definition in definitions)
        else:
            candidates, tests = rule_sets, (lambda value: value.__contains__,) * 3
        if not depth:
            self._progress.applied, self._progress.end = 0, inf
        for back, inputs, ahead, records in candidates:
            matched = self._match(buffer, position, lookup, features, map(tests[1], inputs))
            if matched is None:
                continue
            positions = [position, *matched]
            if not self._beside(buffer, position, lookup, -1, map(tests[0], back)):
                continue
            if not self._beside(buffer, positions[-1], lookup, 1, map(tests[2], ahead)):
                continue
            end = positions[-1] + 1
            for sequence, nested in records:
                if sequence >= len(positions):
                    continue
                before = len(buffer)
                at = positions[sequence]
                if not 0 <= at < before:  # An earlier one took away what was there.
                    continue
                self._progress.applied += 1
                if depth == MOST_NESTED or self._progress.applied > MOST_APPLIED:
                    raise damaged_table(self._family, self.TAG)
                outer, self._progress.end = self._progress.end, end
                try:
                    self._apply_at(buffer, at, self.lookups[nested], None, depth + 1)
                finally:
                    self._progress.end = outer
                delta = len(buffer) - before
                if delta:
                    end += delta
                    positions = positions[: sequence + 1] + [p + delta for p in positions[sequence + 1 :]]
            return max(end, position + 1)
        return None
