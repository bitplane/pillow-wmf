"""Glyph substitution by a face's GSUB table, as Windows' shaping library applies it.

Single, multiple, alternate (the first alternate), ligature, contextual,
chaining and reverse chaining substitutions are supported, directly or through
extension subtables. A lookup goes through the glyphs from the first to the
last, a reverse one the other way, and skips the glyph classes its flags ignore.
"""

from .budget import charge_geometry_points
from .font_tables import damaged_table
from .limits import ADDED_GLYPH_WORK
from .opentype import Entry, OpenTypeLayout, check_places

# The most glyphs that a font may make of a text, sixteen for each character of the longest.
MOST_GLYPHS = 1 << 20


class Substitutions(OpenTypeLayout):
    """The GSUB lookups of a face for a script."""

    TAG, EXTENSION, RULE, RECORD = "GSUB", 7, "Sub", "SubstLookupRecord"

    def _subtable(self, kind, table):
        if kind == 1:
            return {a: b for a, b in table.mapping.items() if self._has(b)}
        if kind == 2:
            return {a: tuple(seq) for a, seq in table.mapping.items() if self._has(*seq)}
        if kind == 3:
            found = {a: next(filter(self._has, alternates), None) for a, alternates in table.alternates.items()}
            return {a: b for a, b in found.items() if b is not None}
        if kind == 4:
            return {
                first: tuple(
                    (tuple(ligature.Component), ligature.LigGlyph)
                    for ligature in ligatures
                    if self._has(ligature.LigGlyph)
                )
                for first, ligatures in table.ligatures.items()
            }
        if kind in (5, 6):
            return self._context_table(kind == 6, table)
        if kind == 8:
            check_places(range(len(table.Coverage.glyphs)), table.Substitute)
            return (
                {a: b for a, b in zip(table.Coverage.glyphs, table.Substitute, strict=False) if self._has(b)},
                tuple(frozenset(c.glyphs) for c in table.BacktrackCoverage),
                tuple(frozenset(c.glyphs) for c in table.LookAheadCoverage),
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

    def _apply_at(self, buffer, position, lookup, features, depth=0):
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
                    if not sequence:  # Deletes the glyph by the specification, but Windows leaves it.
                        return position + 1
                    # A few lookups that each double the glyphs would else fill the memory.
                    if len(buffer) + len(sequence) > MOST_GLYPHS:
                        raise damaged_table(self._family, self.TAG)
                    charge_geometry_points(ADDED_GLYPH_WORK * (len(sequence) - 1))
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
                following = self._apply_context(buffer, position, lookup, features, table, depth)
                if following is not None:
                    return following
        return None

    def _reverse(self, buffer, position, lookup):
        for substitutes, back, ahead in lookup.subtables:
            glyph = buffer[position].glyph
            if glyph not in substitutes:
                continue
            before, after = ([covered.__contains__ for covered in side] for side in (back, ahead))
            if self._beside(buffer, position, lookup, -1, before) and self._beside(buffer, position, lookup, 1, after):
                self._set(buffer, position, substitutes[glyph])
                return
