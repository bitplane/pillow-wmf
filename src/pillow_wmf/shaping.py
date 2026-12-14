"""Arabic shaping as Uniscribe applies it for the language pack.

Uniscribe shapes Arabic only from a face whose GSUB table has an ``arab``
script; GDI draws Arabic from another face otherwise. Within a run of one
bidirectional level, in logical order, each character takes its cmap glyph
and the joiners ZWJ and ZWNJ the font's blank glyph. The Unicode joining
analysis then gives each joining letter its isolated, initial, medial or
final form feature. ZWJ and the tatweel join; ZWNJ, non-joining characters
and run ends break joining; transparent marks are passed over.

The script's default language system supplies the lookups. Features apply in
stages, each finished before the next begins: ccmp; isol; fina; medi; init;
rlig; then calt, liga and mset together. Within a stage, lookups apply in
lookup list order, each to the glyphs whose features enable it, skipping the
glyph classes its flags ignore. Single, multiple, alternate (the first
alternate), ligature, contextual, chaining and reverse chaining
substitutions are supported, directly or through extension subtables.

A glyph the GDEF table classes as a mark has no advance, nor has a joiner's
blank glyph. Without a GDEF glyph class definition, a glyph mapped from a
nonspacing mark counts as a mark.
"""

from dataclasses import dataclass
from io import BytesIO

from .joining import joining_type

STAGES = (("ccmp",), ("isol",), ("fina",), ("medi",), ("init",), ("rlig",), ("calt", "liga", "mset"))
_GLOBAL = frozenset(("ccmp", "rlig", "calt", "liga", "mset"))
JOINERS = frozenset("‌‍")
BASE, LIGATURE, MARK = 1, 2, 3


@dataclass(slots=True)
class ShapedGlyph:
    """A glyph of a shaped run: its index, the logical index of the first character it draws, and whether it advances."""

    glyph: int
    cluster: int
    features: frozenset = frozenset()
    advances: bool = True


@dataclass(frozen=True, slots=True)
class _Lookup:
    kind: int
    flag: int
    mark_set: frozenset | None
    subtables: tuple


def joining_forms(text):
    """Each character's form feature from its neighbours' joining types, or None where it takes none."""
    types = [joining_type(character) for character in text]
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


def _coverage(table):
    return {} if table is None else {name: index for index, name in enumerate(table.glyphs)}


def _class_definition(table):
    return {} if table is None else dict(table.classDefs)


class ArabicShaper:
    """The ``arab`` GSUB lookups and GDEF classes of a face, by glyph index.

    ``positioned`` tells whether the face's GPOS table positions Arabic too.
    """

    positioned = False

    def __init__(self, font):
        order = font.getGlyphOrder()
        self._ids = {name: index for index, name in enumerate(order)}
        gdef = font["GDEF"].table if "GDEF" in font else None
        classes = getattr(gdef, "GlyphClassDef", None)
        self.classes = None if classes is None else self._ids_of(classes.classDefs)
        attach = getattr(gdef, "MarkAttachClassDef", None)
        self.attach = {} if attach is None else self._ids_of(attach.classDefs)
        sets = getattr(gdef, "MarkGlyphSetsDef", None)
        self.mark_sets = (
            []
            if sets is None
            else [frozenset(self._ids[name] for name in coverage.glyphs) for coverage in sets.Coverage]
        )
        gsub = font["GSUB"].table
        script = next(record.Script for record in gsub.ScriptList.ScriptRecord if record.ScriptTag == "arab")
        language = script.DefaultLangSys
        indices = [] if language is None else list(language.FeatureIndex)
        required = getattr(language, "ReqFeatureIndex", 0xFFFF)
        records = gsub.FeatureList.FeatureRecord
        self.features = {}
        for index in indices:
            self.features.setdefault(records[index].FeatureTag, set()).update(records[index].Feature.LookupListIndex)
        self.required = set() if required == 0xFFFF else set(records[required].Feature.LookupListIndex)
        self.lookups = [self._lookup(lookup) for lookup in gsub.LookupList.Lookup]

    @classmethod
    def from_bytes(cls, data, index=0):
        """The face's Arabic shaper, or None when its GSUB table has no ``arab`` script."""
        from fontTools.ttLib import TTFont

        with TTFont(BytesIO(data), fontNumber=index, lazy=True) as font:
            if "GSUB" not in font or not any(
                record.ScriptTag == "arab" for record in font["GSUB"].table.ScriptList.ScriptRecord
            ):
                return None
            shaper = cls(font)
            shaper.positioned = "GPOS" in font and any(
                record.ScriptTag == "arab" for record in font["GPOS"].table.ScriptList.ScriptRecord
            )
            return shaper

    def _ids_of(self, mapping):
        return {self._ids[name]: value for name, value in mapping.items() if name in self._ids}

    def _glyph(self, name):
        return self._ids[name]

    def _lookup(self, lookup):
        flag = lookup.LookupFlag
        mark_set = self.mark_sets[lookup.MarkFilteringSet] if flag & 0x10 else None
        kind = lookup.LookupType
        subtables = []
        for table in lookup.SubTable:
            if kind == 7:
                kind, table = table.ExtensionLookupType, table.ExtSubTable
            subtables.append(self._subtable(kind, table))
        return _Lookup(kind, flag, mark_set, tuple(subtables))

    def _subtable(self, kind, table):
        ids = self._glyph
        if kind == 1:
            return {ids(a): ids(b) for a, b in table.mapping.items()}
        if kind == 2:
            return {ids(a): tuple(ids(b) for b in seq) for a, seq in table.mapping.items()}
        if kind == 3:
            return {ids(a): ids(alternates[0]) for a, alternates in table.alternates.items() if alternates}
        if kind == 4:
            return {
                ids(first): tuple(
                    (tuple(ids(c) for c in ligature.Component), ids(ligature.LigGlyph)) for ligature in ligatures
                )
                for first, ligatures in table.ligatures.items()
            }
        if kind in (5, 6):
            return self._context(kind == 6, table)
        if kind == 8:
            return (
                {ids(name): index for index, name in enumerate(table.Coverage.glyphs)},
                tuple(frozenset(map(ids, c.glyphs)) for c in table.BacktrackCoverage),
                tuple(frozenset(map(ids, c.glyphs)) for c in table.LookAheadCoverage),
                tuple(map(ids, table.Substitute)),
            )
        raise ValueError(f"GSUB lookup type {kind}")

    def _context(self, chained, table):
        """A contextual subtable as matchers of (backtrack, input after the first, lookahead) and its rules."""
        ids = self._glyph
        fmt = table.Format
        prefix = "Chain" if chained else ""

        def records(rule):
            return tuple((r.SequenceIndex, r.LookupListIndex) for r in rule.SubstLookupRecord)

        if fmt == 1:
            coverage = {ids(name): index for index, name in enumerate(table.Coverage.glyphs)}
            sets = getattr(table, f"{prefix}SubRuleSet")
            rules = []
            for rule_set in sets:
                group = []
                for rule in getattr(rule_set, f"{prefix}SubRule") if rule_set else ():
                    back = tuple(map(ids, rule.Backtrack)) if chained else ()
                    ahead = tuple(map(ids, rule.LookAhead)) if chained else ()
                    group.append((back, tuple(map(ids, rule.Input)), ahead, records(rule)))
                rules.append(tuple(group))
            return ("glyphs", coverage, None, tuple(rules))
        if fmt == 2:
            coverage = {ids(name): 0 for name in table.Coverage.glyphs}
            if chained:
                definitions = tuple(
                    self._ids_of(_class_definition(getattr(table, name)))
                    for name in ("BacktrackClassDef", "InputClassDef", "LookAheadClassDef")
                )
            else:
                definitions = (self._ids_of(_class_definition(table.ClassDef)),) * 3
            sets = getattr(table, f"{prefix}SubClassSet")
            rules = []
            for rule_set in sets:
                group = []
                for rule in getattr(rule_set, f"{prefix}SubClassRule") if rule_set else ():
                    back = tuple(rule.Backtrack) if chained else ()
                    ahead = tuple(rule.LookAhead) if chained else ()
                    inputs = tuple(rule.Input) if chained else tuple(rule.Class)
                    group.append((back, inputs, ahead, records(rule)))
                rules.append(tuple(group))
            return ("classes", coverage, definitions, tuple(rules))

        def coverages(tables):
            return tuple(frozenset(map(ids, c.glyphs)) for c in tables)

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
        import unicodedata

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

    def shape(self, text, cmap, blank):
        """The glyphs of one run of logical ``text`` in logical order."""
        forms = joining_forms(text)
        buffer = []
        for index, character in enumerate(text):
            glyph = blank if character in JOINERS else cmap.get(ord(character), 0)
            features = _GLOBAL | ({forms[index]} if forms[index] else set())
            entry = _Entry(glyph, index, frozenset(features), self.glyph_class(glyph, character))
            buffer.append(entry)
        for stage in STAGES:
            enabled = {}
            for tag in stage:
                for lookup in self.features.get(tag, ()):
                    enabled.setdefault(lookup, set()).add(tag)
            if stage == STAGES[0]:
                for lookup in self.required:
                    enabled.setdefault(lookup, set()).update(_GLOBAL | {"isol", "fina", "medi", "init"})
            for lookup in sorted(enabled):
                self._apply_lookup(buffer, lookup, frozenset(enabled[lookup]))
        return [
            ShapedGlyph(
                entry.glyph,
                entry.cluster,
                entry.features,
                entry.mark_class != MARK and text[entry.cluster] not in JOINERS,
            )
            for entry in buffer
        ]

    def _apply_lookup(self, buffer, index, features):
        lookup = self.lookups[index]
        if lookup.kind == 8:
            for position in range(len(buffer) - 1, -1, -1):
                entry = buffer[position]
                if features & entry.features and not self._ignored(entry, lookup):
                    self._reverse(buffer, position, lookup)
            return
        position = 0
        while position < len(buffer):
            entry = buffer[position]
            following = None
            if features & entry.features and not self._ignored(entry, lookup):
                following = self._apply_at(buffer, position, lookup, features)
            position = following if following is not None else position + 1

    def _set(self, buffer, position, glyph):
        entry = buffer[position]
        entry.glyph = glyph
        entry.mark_class = self.glyph_class(glyph)

    def _apply_at(self, buffer, position, lookup, features):
        """Apply the first subtable of ``lookup`` that matches at ``position``; the position after, or None."""
        glyph = buffer[position].glyph
        for table in lookup.subtables:
            if lookup.kind in (1, 3):
                if glyph in table:
                    self._set(buffer, position, table[glyph])
                    return position + 1
            elif lookup.kind == 2:
                if glyph in table:
                    sequence = table[glyph]
                    entry = buffer[position]
                    if not sequence:
                        del buffer[position]
                        return position
                    copies = [_Entry(g, entry.cluster, entry.features, self.glyph_class(g)) for g in sequence[1:]]
                    self._set(buffer, position, sequence[0])
                    buffer[position + 1 : position + 1] = copies
                    return position + len(sequence)
            elif lookup.kind == 4:
                for components, ligature in table.get(glyph, ()):
                    matched = self._match(buffer, position, lookup, features, [c.__eq__ for c in components])
                    if matched is not None:
                        entry = buffer[position]
                        self._set(buffer, position, ligature)
                        entry.cluster = min(buffer[i].cluster for i in (position, *matched))
                        for other in reversed(matched):
                            del buffer[other]
                        return position + 1
            elif lookup.kind in (5, 6):
                following = self._context(buffer, position, lookup, features, table)
                if following is not None:
                    return following
        return None

    def _match(self, buffer, position, lookup, features, tests):
        """The positions after ``position`` matching ``tests`` in turn, passing over ignored glyphs, or None."""
        matched, current = [], position
        for test in tests:
            current = self._step(buffer, current, lookup, 1)
            if current is None or not test(buffer[current].glyph):
                return None
            if features is not None and not features & buffer[current].features:
                return None
            matched.append(current)
        return matched

    def _step(self, buffer, position, lookup, direction):
        position += direction
        while 0 <= position < len(buffer):
            if not self._ignored(buffer[position], lookup):
                return position
            position += direction
        return None

    def _context(self, buffer, position, lookup, features, table):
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
        for back, inputs, ahead, records in candidates:
            matched = self._match(buffer, position, lookup, features, [tests[1](value) for value in inputs])
            if matched is None:
                continue
            current, fits = position, True
            for value in back:
                current = self._step(buffer, current, lookup, -1)
                if current is None or not tests[0](value)(buffer[current].glyph):
                    fits = False
                    break
            current = matched[-1] if matched else position
            for value in ahead if fits else ():
                current = self._step(buffer, current, lookup, 1)
                if current is None or not tests[2](value)(buffer[current].glyph):
                    fits = False
                    break
            if not fits:
                continue
            positions = [position, *matched]
            end = positions[-1] + 1
            for sequence, nested in records:
                if sequence >= len(positions):
                    continue
                before = len(buffer)
                at = positions[sequence]
                inner = self.lookups[nested]
                if inner.kind == 8:
                    self._reverse(buffer, at, inner)
                else:
                    self._apply_at(buffer, at, inner, None)
                delta = len(buffer) - before
                if delta:
                    end += delta
                    positions = positions[: sequence + 1] + [p + delta for p in positions[sequence + 1 :]]
            return max(end, position + 1)
        return None

    def _reverse(self, buffer, position, lookup):
        for coverage, back, ahead, substitutes in lookup.subtables:
            glyph = buffer[position].glyph
            if glyph not in coverage:
                continue
            current, fits = position, True
            for covered in back:
                current = self._step(buffer, current, lookup, -1)
                if current is None or buffer[current].glyph not in covered:
                    fits = False
                    break
            current = position
            for covered in ahead if fits else ():
                current = self._step(buffer, current, lookup, 1)
                if current is None or buffer[current].glyph not in covered:
                    fits = False
                    break
            if fits:
                self._set(buffer, position, substitutes[coverage[glyph]])
                return


def _class_test(definition):
    """A matcher of glyphs in a class of ``definition``, by class value."""
    return lambda value: lambda glyph: definition.get(glyph, 0) == value


@dataclass(slots=True)
class _Entry:
    glyph: int
    cluster: int
    features: frozenset
    mark_class: int
