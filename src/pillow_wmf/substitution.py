"""Glyph substitution by a face's GSUB table, as Windows' shaping library applies it.

Single, multiple, alternate (the first alternate), ligature, contextual,
chaining and reverse chaining substitutions are supported, directly or through
extension subtables. A lookup goes through the glyphs from the first to the
last, a reverse one the other way, and skips the glyph classes its flags ignore.
"""

from .opentype import Entry, OpenTypeLayout


class Substitutions(OpenTypeLayout):
    """The GSUB lookups of a face for a script."""

    TAG, EXTENSION, RULE, RECORD = "GSUB", 7, "Sub", "SubstLookupRecord"
    # Whether a multiple substitution by no glyphs leaves the glyph instead of deleting it.
    keeping = False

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
            return self._context_table(kind == 6, table)
        if kind == 8:
            return (
                {ids(name): index for index, name in enumerate(table.Coverage.glyphs)},
                tuple(frozenset(map(ids, c.glyphs)) for c in table.BacktrackCoverage),
                tuple(frozenset(map(ids, c.glyphs)) for c in table.LookAheadCoverage),
                tuple(map(ids, table.Substitute)),
            )
        raise ValueError(f"GSUB lookup type {kind}")

    def apply(self, buffer, index, features):
        """Apply a lookup to all entries of ``buffer`` that have one of ``features``, in place."""
        lookup = self.lookups[index]
        if lookup.kind == 8:
            for position in range(len(buffer) - 1, -1, -1):
                entry = buffer[position]
                if features & entry.features and not self._ignored(entry, lookup):
                    self._apply_at(buffer, position, lookup, features)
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
        if lookup.kind == 8:
            self._reverse(buffer, position, lookup)
            return None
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
                        if self.keeping:
                            return position + 1
                        del buffer[position]
                        return position
                    copies = [Entry(g, entry.cluster, entry.features, self.glyph_class(g), ()) for g in sequence[1:]]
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
                        entry.members = tuple(sorted(m for i in (position, *matched) for m in buffer[i].members))
                        for other in reversed(matched):
                            del buffer[other]
                        return position + 1
            elif lookup.kind in (5, 6):
                following = self._apply_context(buffer, position, lookup, features, table)
                if following is not None:
                    return following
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
