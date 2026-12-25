"""The records of a WMF made of an EMF without those that make no difference, which would make it larger."""

import heapq
from dataclasses import dataclass, replace
from itertools import groupby

from ..emf.dib import DIB_PAL_COLORS
from . import bitmaps, fixed, variable

SETTINGS = (
    fixed.SetBkColor,
    fixed.SetBkMode,
    fixed.SetPolyFillMode,
    fixed.SetROP2,
    fixed.SetStretchBltMode,
    fixed.SetTextAlign,
    fixed.SetTextColor,
)
CLIPS = fixed.SelectClipRegion, fixed.IntersectClipRect, fixed.ExcludeClipRect
OBJECTS = {
    fixed.CreateBrushIndirect: "brush",
    variable.DibCreatePatternBrush: "brush",
    variable.CreatePatternBrush: "brush",
    fixed.CreatePenIndirect: "pen",
    variable.CreateFontIndirect: "font",
    variable.CreateRegion: "region",
    variable.CreatePalette: "palette",
}
USERS = {  # The fields that name an object, but for that of SelectObject.
    fixed.SelectPalette: ("palette",),
    fixed.FillRegion: ("region", "brush"),
    fixed.FrameRegion: ("region", "brush"),
    fixed.PaintRegion: ("region",),
    fixed.InvertRegion: ("region",),
}
PALETTE_CHANGES = variable.AnimatePalette, variable.SetPalEntries, fixed.ResizePalette
TRANSFERS = bitmaps.DibBitBlt, bitmaps.DibStretchBlt, bitmaps.StretchDib
R2_NOT, R2_XORPEN = 6, 7
R2_COPYPEN = 13
SRCAND, SRCPAINT = 0x008800C6, 0x00EE0086
NO_CLIP = fixed.SelectClipRegion(0)
QUIET = fixed.MoveTo, fixed.RealizePalette, fixed.SelectPalette  # They go by none of the settings.
KEPT = 16  # Deleted objects that can be used again.


def spared(records):
    """The records without settings, clips and objects that nothing is drawn with, or that the WMF has already."""
    records = list(records)
    writer = _Sparing()
    # LibreOffice loses drawings where one of these begins or ends after a clip or RestoreDC, so they stay in place.
    writer.exact_operations = any(type(each) is fixed.SetROP2 and each.mode in (R2_NOT, R2_XORPEN) for each in records)
    for clips, group in groupby(records, lambda record: type(record) in CLIPS):
        if clips:
            writer.clip(tuple(group))
        else:
            for record in group:
                writer.add(record)
    return writer.records


@dataclass(eq=False)
class _Object:
    key: object
    record: object
    users: int = 0  # How many slots of the records that come have it.
    slot: int | None = None  # The one that it has in the WMF, from when something is drawn with it.

    @property
    def kind(self):
        return OBJECTS[type(self.record)]


def _by_palette(record):
    """Whether its colours are indices, which LibreOffice looks up once, when it makes the pen or brush."""
    return getattr(record, "color", 0) >> 24 == 1 or getattr(record, "color_usage", 0) == DIB_PAL_COLORS


class _Free:
    """The free slots, of which an object gets the lowest."""

    def __init__(self):
        self.slots, self.count = [], 0

    def take(self):
        if self.slots:
            return heapq.heappop(self.slots)
        self.count += 1
        return self.count - 1

    def give(self, slot):
        heapq.heappush(self.slots, slot)


class _Sparing:
    def __init__(self):
        self.records = []
        self.exact_operations = False
        # ImageMagick refuses a file that takes a clip away, so that is only done where there is one.
        self.shown, self.wanted, self.saved = {"clip": ()}, {"clip": ()}, []
        self.given, self.places = {}, _Free()  # The objects by the slots of the records that come.
        self.made, self.free = {}, _Free()  # The objects by what makes them, and the slots of the WMF.
        self.unused = {}  # Deleted ones that the WMF still has, the oldest first.

    def clip(self, records):
        whole = max((at for at, record in enumerate(records) if record == NO_CLIP), default=None)
        self.wanted["clip"] = self.wanted["clip"] + records if whole is None else records[whole + 1 :]

    def add(self, record):
        kind = type(record)
        if kind in SETTINGS:
            self.wanted[kind] = record
            if kind is fixed.SetROP2 and self.exact_operations:
                self.shown[kind] = record
                self.records.append(record)
        elif kind in OBJECTS:
            self._create(record)
        elif kind is fixed.SelectObject:
            chosen = self.given[record.object_index]
            self.wanted[chosen.kind] = chosen
        elif kind is fixed.DeleteObject:
            self._delete(record.object_index)
        elif kind is fixed.SaveDC:
            self.saved.append((dict(self.shown), dict(self.wanted)))
            self.records.append(record)
        elif kind is fixed.RestoreDC:
            self._restore(record)
        else:
            if kind not in QUIET:
                self._show()
            if kind in TRANSFERS and self._after_mask(record):
                self.records.append(self.shown.get(fixed.SetROP2, fixed.SetROP2(R2_COPYPEN)))
            slots = {name: self._slot(self.given[getattr(record, name)]) for name in USERS.get(kind, ())}
            self.records.append(replace(record, **slots) if slots else record)
            if kind is fixed.SelectPalette:
                self.shown["palette"] = self.wanted["palette"] = self.given[record.palette]
            elif kind in PALETTE_CHANGES:
                self.shown["palette"] = self.wanted["palette"] = object()

    def _after_mask(self, record):
        """Whether it is a third picture after a mask and its colours, which LibreOffice takes for a pair only alone."""
        pair = self.records[-2:]
        places = {(each.x, each.y, each.width, each.height) for each in (*pair, record) if type(each) in TRANSFERS}
        return len(places) == 1 and {getattr(each, "rop", None) for each in pair} == {SRCAND, SRCPAINT}

    def _restore(self, record):
        self.shown, self.wanted = self.saved[record.saved_dc]
        del self.saved[record.saved_dc :]
        if record.saved_dc == -1 and type(self.records[-1]) is fixed.SaveDC:
            self.records.pop()
        else:
            self.records.append(record)

    def _show(self):
        for kind, value in self.wanted.items():
            shown = self.shown.get(kind)
            if shown == value:
                continue
            if kind == "clip":
                same = len(shown)
                self.records += value[same:] if value[:same] == shown else (NO_CLIP, *value)
            elif isinstance(value, _Object):
                self.records.append(fixed.SelectObject(self._slot(value)))
            else:
                self.records.append(value)
            self.shown[kind] = value

    def _create(self, record):
        if type(record) is variable.CreatePalette:
            key = object()  # It can change.
        else:
            key = type(record), record.to_bytes(), self.wanted.get("palette") if _by_palette(record) else None
        made = self.made.setdefault(key, _Object(key, record))
        made.users += 1
        self.unused.pop(key, None)
        self.given[self.places.take()] = made

    def _slot(self, chosen):
        if chosen.slot is None:
            slot = self.free.take()
            self.records.append(chosen.record)
            chosen.slot = slot
        return chosen.slot

    def _delete(self, place):
        gone = self.given.pop(place)
        self.places.give(place)
        gone.users -= 1
        if gone.users:
            return
        self.unused[gone.key] = gone
        states = [state for pair in ((self.shown, self.wanted), *self.saved) for state in pair]
        selected = {id(value) for state in states for value in state.values()}
        spare = [each for each in self.unused.values() if id(each) not in selected]
        for each in spare[: max(0, len(self.unused) - KEPT)]:
            del self.unused[each.key], self.made[each.key]
            if each.slot is not None:
                self.records.append(fixed.DeleteObject(each.slot))
                self.free.give(each.slot)
