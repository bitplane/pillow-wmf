"""Glyph positioning by a face's GPOS table, as Windows' shaping library applies it.

The features of a script, for Arabic curs, kern, mark, mkmk and dist, and the
language system's required one, apply together in lookup list order to the
glyphs of a run in logical order. Values and anchors are whole device pixels at
the realized em, a half rounded up; a device table adds its correction at that
size.

A cursive join, in text that runs right to left, moves a glyph's advance so that its
entry anchor meets the exit anchor of the one before, and levels the two:
the later glyph follows the earlier, or under the RightToLeft flag the
earlier follows the later along with every glyph already joined to it. A
mark takes no advance and lies from its base by their anchors, which depends
on the direction, as glyphs are placed from the one before.

GDI+ positions upright glyphs in vertical text as they stand: a value's
placement moves a glyph down the column and across it, and its advances change
nothing. A mark's place lies from its base's by their anchors, so that from
left to right it lies from the base's origin, and from right to left, where
each glyph is drawn the height of its own cell before the end of its place,
from the end of the base's place. A cursive join levels the moving glyph down
the column by the anchors' heights, and the earlier glyph, or from right to
left the later one, takes their distance across as its width.
"""

from bisect import bisect_right
from contextlib import suppress
from functools import cached_property

from fontTools.varLib.varStore import VarStoreInstancer

from .mapping import rounded
from .opentype import MARK, OpenTypeLayout, check_places

# The format of a device table that tells where in GDEF the changes of a variable font are.
VARIATION_INDEX = 0x8000


class Positions(OpenTypeLayout):
    """The GPOS lookups of a face for a script."""

    TAG, EXTENSION, RULE, RECORD = "GPOS", 9, "Pos", "PosLookupRecord"
    # Whether the glyphs stand upright in vertical text.
    UPRIGHT = False
    # Whether marks keep their advances, unless whoever asks says so.
    WIDE_MARKS = False

    def __init__(self, font, scripts=None):
        store = getattr(font["GDEF"].table, "VarStore", None) if "GDEF" in font else None
        axes = font["fvar"].axes if "fvar" in font else ()
        # What a variable font adds to values at the design that its data has.
        self._deltas = VarStoreInstancer(store, axes, {}) if store else None
        super().__init__(font, scripts)
        del self._deltas
        self.units_per_em = font["head"].unitsPerEm

    def _subtable(self, kind, table):
        if kind in (7, 8):
            return self._context_table(kind == 8, table)
        if kind == 1:
            values = table.Value if table.Format == 2 else [table.Value] * len(table.Coverage.glyphs)
            return {glyph: self._value(value) for glyph, value in zip(table.Coverage.glyphs, values, strict=False)}
        if kind == 2:
            return self._pairs(table)
        if kind == 3:
            return {
                glyph: (self._point(record.EntryAnchor), self._point(record.ExitAnchor))
                for glyph, record in zip(table.Coverage.glyphs, table.EntryExitRecord, strict=False)
            }
        if kind not in (4, 5, 6):
            raise ValueError(f"GPOS lookup type {kind}")
        if kind == 4:
            marks, mark_array = table.MarkCoverage, table.MarkArray
            bases = [record.BaseAnchor for record in table.BaseArray.BaseRecord]
            targets = table.BaseCoverage
        elif kind == 5:
            marks, mark_array = table.MarkCoverage, table.MarkArray
            bases = [
                [component.LigatureAnchor for component in attach.ComponentRecord]
                for attach in table.LigatureArray.LigatureAttach
            ]
            targets = table.LigatureCoverage
        else:
            marks, mark_array = table.Mark1Coverage, table.Mark1Array
            bases = [record.Mark2Anchor for record in table.Mark2Array.Mark2Record]
            targets = table.Mark2Coverage
        nested = kind == 5
        return (
            {
                glyph: (record.Class, self._point(record.MarkAnchor))
                for glyph, record in zip(marks.glyphs, mark_array.MarkRecord, strict=False)
            },
            {
                glyph: [list(map(self._point, part)) for part in anchors] if nested else list(map(self._point, anchors))
                for glyph, anchors in zip(targets.glyphs, bases, strict=False)
            },
        )

    def _value(self, record):
        """A value record's placement right and up and its advance, as ``_corrected`` gives them."""
        if record is None:
            return None
        return tuple(
            self._corrected(getattr(record, name, 0) or 0, getattr(record, device, None))
            for name, device in (
                ("XPlacement", "XPlaDevice"),
                ("YPlacement", "YPlaDevice"),
                ("XAdvance", "XAdvDevice"),
            )
        )

    def _point(self, anchor):
        if anchor is None:
            return None
        values = (
            self._corrected(anchor.XCoordinate, getattr(anchor, "XDeviceTable", None)),
            self._corrected(anchor.YCoordinate, getattr(anchor, "YDeviceTable", None)),
        )
        # Windows takes what the design adds here for pixels, whatever the size, and puts marks far from their letters.
        # We differ on purpose and scale it like the rest, so that marks are where the font wants them.
        return tuple((units + varied, device, 0) for units, device, varied in values)

    def _corrected(self, value, table):
        """A value, its device table, and what the design of the face adds to it: pixels are rounded for each."""
        varied = 0
        if table is not None and table.DeltaFormat == VARIATION_INDEX and self._deltas is not None:
            with suppress(IndexError):  # For a place that the font does not have.
                varied = rounded(self._deltas[table.StartSize << 16 | table.EndSize])
        return value, _device(table), varied

    def _pairs(self, table):
        covered = table.Coverage.glyphs
        both = bool(table.ValueFormat2)
        if table.Format == 1:
            return (
                both,
                {
                    first: {
                        record.SecondGlyph: (self._value(record.Value1), self._value(record.Value2))
                        for record in pairs.PairValueRecord
                    }
                    for first, pairs in zip(covered, table.PairSet, strict=False)
                },
                None,
            )
        firsts = dict(table.ClassDef1.classDefs)
        seconds = dict(table.ClassDef2.classDefs)
        rows = [
            [(self._value(record.Value1), self._value(record.Value2)) for record in row.Class2Record]
            for row in table.Class1Record
        ]
        # What has no second class is of class 0.
        last = max(seconds.values(), default=0)
        for row in rows:
            check_places([last], row)
        return both, {first: rows[firsts.get(first, 0)] for first in covered}, seconds

    def position(self, entries, advances, size, lookups=None, *, backward=True, wide_marks=False, found=None):
        """The advances and (right, up) offsets of shaped glyphs, in pixels.

        ``advances`` are the glyphs' whole-pixel ones in logical order and
        ``size`` the em's width and height in pixels. ``lookups`` are the
        enabled ones that can have an effect, if this is known. ``backward``
        is for text that runs right to left. Marks lose their advances unless
        ``wide_marks`` says that they keep them. Upright glyphs put their marks'
        bases under "attached" and the widths that cursive joins give them, in
        font units, under "widths" of ``found``.
        """
        run = (_UprightRun if self.UPRIGHT else _Run)(
            entries, advances, size, self.units_per_em, backward=backward, wide_marks=wide_marks or self.WIDE_MARKS
        )
        for index in sorted(self.enabled() if lookups is None else lookups):
            lookup, position = self.lookups[index], 0
            while position < len(entries):
                following = None
                if not self._ignored(entries[position], lookup):
                    following = self._apply_at(run, position, lookup, None)
                position = following if following is not None else position + 1
        if found is not None and isinstance(run, _UprightRun):
            found.update(attached=run.attached, widths=run.widths)
        return run.settled()

    def _apply_at(self, run, position, lookup, features, depth=0):
        """Apply the first subtable of ``lookup`` that positions the glyph; the position after, or None."""
        apply = {1: self._single, 2: self._pair, 3: self._cursive, 4: self._mark, 5: self._mark, 6: self._mark}.get(
            lookup.kind
        )
        for table in lookup.subtables:
            if apply is None:
                following = self._apply_context(run, position, lookup, None, table, depth)
            else:
                following = apply(run, position, lookup, table)
            if following is not None:
                return following
        return None

    def _single(self, run, position, lookup, table):
        if run[position].glyph not in table:
            return None
        run.adjust(position, table[run[position].glyph])
        return position + 1

    def _pair(self, run, position, lookup, table):
        both, pairs, seconds = table
        second = self._following(run, position, lookup)
        if run[position].glyph not in pairs or second is None:
            return None
        values, glyph = pairs[run[position].glyph], run[second].glyph
        if seconds is None:
            if glyph not in values:
                return None
            values = values[glyph]
        else:
            values = values[seconds.get(glyph, 0)]
        run.adjust(position, values[0])
        run.adjust(second, values[1])
        return second + 1 if both else position + 1

    def _cursive(self, run, position, lookup, table):
        if run[position].glyph not in table:
            return None
        follows = lookup.flag & 1
        other = self._following(run, position, lookup) if follows else self._step(run, position, lookup, -1)
        if other is None or run[other].glyph not in table:
            return None
        earlier, later = (position, other) if follows else (other, position)
        leaving, entering = table[run[earlier].glyph][1], table[run[later].glyph][0]
        if leaving is None or entering is None:
            return None
        run.join(earlier, later, leaving, entering, position)
        return position + 1

    def _mark(self, run, position, lookup, table):
        marks, bases = table
        if run[position].mark_class != MARK or run[position].glyph not in marks:
            return None
        base, component = run.base(position)
        if lookup.kind == 6:
            other = self._step(run, position, lookup, -1)
            if other is None or run[other].mark_class != MARK or run.base(other) != (base, component):
                return None
            base = other
        if base is None or run[base].glyph not in bases:
            return None
        group, anchor = marks[run[position].glyph]
        anchors = bases[run[base].glyph]
        if lookup.kind == 5:
            if component >= len(anchors):
                return None
            anchors = anchors[component]
        if group >= len(anchors) or anchors[group] is None or anchor is None:
            return None
        run.attach(position, base, anchors[group], anchor)
        return position + 1


class ArabicPositioner(Positions):
    """The face's Arabic GPOS lookups."""

    FEATURES = frozenset(("curs", "kern", "mark", "mkmk", "dist"))


# From how many advances on a sum is worth a tree.
_MANY = 64


class _Advances(list):
    """Advances that change while sums of many of them in a row are wanted, as for each of the marks of one letter."""

    # A Fenwick tree of them, from the first long sum on.
    _tree = None

    def add(self, position, value):
        self[position] += value
        if self._tree is not None:
            at = position + 1
            while at <= len(self):
                self._tree[at] += value
                at += at & -at

    def between(self, start, end):
        """The sum from one place up to another."""
        if end - start < _MANY:
            return sum(self[start:end])
        if self._tree is None:
            self._tree = [0, *self]
            for at in range(1, len(self) + 1):
                after = at + (at & -at)
                if after <= len(self):
                    self._tree[after] += self._tree[at]
        return self._until(end) - self._until(start)

    def _until(self, end):
        total = 0
        while end:
            total += self._tree[end]
            end &= end - 1
        return total


class _Run(list):
    """Glyphs being positioned, with their pixel advances and placements."""

    # The axis of the placements that a cursive join levels.
    LEVEL = 1

    def __init__(self, entries, advances, size, units_per_em, *, backward=True, wide_marks=False):
        super().__init__(entries)
        self.wide_marks = wide_marks
        self.advances = _Advances(
            0 if entry.mark_class == MARK and not wide_marks else width
            for entry, width in zip(entries, advances, strict=True)
        )
        self.places = [[0, 0] for _ in entries]
        self.size, self.units_per_em, self.backward = size, units_per_em, backward
        # The earlier glyph that is joined to each one. When that one moves, so does the whole chain of those before
        # it: ``shifts`` has how far a glyph must still move along with its chain, ``unlevelled`` the last such glyph.
        self.joined, self.shifts, self.unlevelled = {}, {}, -1
        self.owners = {member: index for index, entry in enumerate(entries) for member in entry.members}

    def _pixels(self, value, axis):
        units, device, varied = value
        size = self.size[axis]
        pixels = self._scaled(units, size) + _correction(device, size)
        return pixels + self._scaled(varied, size) if varied else pixels

    def _scaled(self, units, size):
        em = self.units_per_em
        product = units * size + (em // 2 if units >= 0 else 1 - em // 2)
        return product // em if product >= 0 else -(-product // em)

    def _anchor(self, anchor):
        return tuple(self._pixels(value, axis) for axis, value in enumerate(anchor))

    def base(self, position):
        """The glyph a mark sits on, and which of its components: the last letter before the mark."""
        place = bisect_right(self._letters, self[position].cluster)
        if not place:
            return None, 0
        character = self._letters[place - 1]
        index = self.owners[character]
        return index, self[index].members.index(character)

    @cached_property
    def _letters(self):
        """The characters whose glyphs are no marks, in order."""
        return sorted(character for character, index in self.owners.items() if self[index].mark_class != MARK)

    def adjust(self, position, value):
        if value is not None:
            right, up, advance = value
            self.places[position][0] += self._pixels(right, 0)
            self.places[position][1] += self._pixels(up, 1)
            self.advances.add(position, self._pixels(advance, 0))

    def join(self, earlier, later, leaving, entering, moving):
        """Meet the later glyph's entry with the earlier one's exit; ``moving`` levels with the other."""
        self._level(earlier)
        leaving, entering = self._anchor(leaving), self._anchor(entering)
        still = later if moving == earlier else earlier
        between = self.advances.between(earlier + 1, later)
        width = entering[0] - leaving[0] + (self.places[still][0] if still == later else -self.places[still][0])
        # The glyph that is further left makes room for the other.
        changing, width = (later, width) if self.backward else (earlier, -width)
        self.advances.add(changing, width - between - self.advances[changing])
        level = leaving[1] - entering[1]
        self._join(earlier, later, moving, self.places[still][1] + (level if moving == later else -level))

    def _join(self, earlier, later, moving, level):
        """Move one of two glyphs to a level and join the earlier one to the later."""
        shift = level - self.places[moving][self.LEVEL]
        self.places[moving][self.LEVEL] = level
        if moving == earlier and shift and moving in self.joined:
            # Glyphs already joined to the moving one keep to it, but not yet: the next join may move them all again.
            follower = self.joined[moving]
            self.shifts[follower] = self.shifts.get(follower, 0) + shift
            self.unlevelled = max(self.unlevelled, follower)
        self.joined[later] = earlier

    def _level(self, first):
        """Move all glyphs that still have to, if any of them comes at ``first`` or later."""
        if first > self.unlevelled:
            return
        for position in range(self.unlevelled, -1, -1):
            if shift := self.shifts.pop(position, 0):
                self.places[position][self.LEVEL] += shift
                if (follower := self.joined.get(position)) is not None:
                    self.shifts[follower] = self.shifts.get(follower, 0) + shift
        self.unlevelled = -1

    def attach(self, mark, base, target, anchor):
        self._level(min(mark, base))
        target, anchor = self._anchor(target), self._anchor(anchor)
        between = self.advances.between(base + 1, mark)
        right, up = self.places[base]
        # From right to left the mark is an advance further, otherwise the base and all in between are behind it.
        moved = self.advances[mark] + between if self.backward else -self.advances[base] - between
        self.places[mark] = [moved - anchor[0] + right + target[0], up + target[1] - anchor[1]]

    def settled(self):
        """The advances and offsets, marks left without an advance unless they keep theirs."""
        self._level(0)
        reach = 0
        for index, entry in enumerate(self):
            if entry.mark_class != MARK or self.wide_marks:
                reach = 0
                continue
            if self.backward:
                reach += self.advances[index]
                self.places[index][0] -= reach
            else:
                self.places[index][0] += reach
                reach += self.advances[index]
            self.advances[index] = 0
        return list(self.advances), [tuple(place) for place in self.places]


class _UprightRun(_Run):
    """Upright glyphs in vertical text, whose offsets are down the column and across it."""

    LEVEL = 0

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        # Marks with the bases from whose origins they lie, and the widths of glyphs that cursive joins change.
        self.attached, self.widths = {}, {}

    def adjust(self, position, value):
        if value is not None:
            right, up, _ = value
            self.places[position][0] -= self._pixels(up, 1)
            self.places[position][1] += self._pixels(right, 0)

    def join(self, earlier, later, leaving, entering, moving):
        self._level(earlier)
        level = self._pixels(leaving[1], 1) - self._pixels(entering[1], 1)
        still = later if moving == earlier else earlier
        self._join(earlier, later, moving, self.places[still][0] + (level if moving == earlier else -level))
        if self.backward:
            self.widths[later] = entering[0][0] - leaving[0][0]
        else:
            self.widths[earlier] = leaving[0][0] - entering[0][0]

    def attach(self, mark, base, target, anchor):
        self._level(min(mark, base))
        target, anchor = self._anchor(target), self._anchor(anchor)
        moved = self.advances.between(base, mark)
        along, across = self.places[base]
        self.places[mark] = [
            along + (moved if self.backward else -moved) - target[1] + anchor[1],
            across + target[0] - anchor[0],
        ]
        self.attached[mark] = base


def _device(table):
    """A device table's smallest em in pixels and its corrections from there on; variation indices have none."""
    if table is None or table.DeltaFormat not in (1, 2, 3):
        return None
    return table.StartSize, tuple(table.DeltaValue)


def _correction(device, size):
    """A device table's pixel correction at an em of ``size`` pixels."""
    if device is None or not 0 <= size - device[0] < len(device[1]):
        return 0
    return device[1][size - device[0]]
