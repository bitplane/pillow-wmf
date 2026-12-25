"""Object identifiers of a dual file, in which GDI+ stores more objects than in the same file without GDI records."""

from collections import OrderedDict
from collections.abc import Hashable
from dataclasses import replace

from .dual_refusals import NoRecords
from .objects import GraphicsObject
from .records import Record
from .system import Object
from .validation import OBJECT_SLOTS

REFERENCES = "image", "attributes", "brush", "pen", "path", "region", "font", "format"


def references(record: Record) -> dict[str, int]:
    """The fields of a record that name objects, without those that name none or a default one."""
    names = {name: getattr(record, name, None) for name in REFERENCES}
    if getattr(record, "color_brush", False):
        del names["brush"]
    return {name: index for name, index in names.items() if isinstance(index, int) and index < OBJECT_SLOTS}


class ObjectPlaces:
    """Gives the objects of a file new identifiers once there are others between them.

    GDI+ puts an object that is new to it in the slot that it has not used
    for longest, and stores it again if it needs it after that.
    """

    def __init__(self) -> None:
        self._slots: OrderedDict[int, Hashable] = OrderedDict.fromkeys(range(OBJECT_SLOTS))
        self._places: dict[int, int] = {}
        self._records: dict[int, list[Object]] = {}
        self._moved = False
        self._changed: set[int] = set()

    def _take(self, owner: Hashable, slot: int | None = None) -> int:
        slot = next(iter(self._slots)) if slot is None else slot
        self._slots[slot] = owner
        self._slots.move_to_end(slot)
        return slot

    def _holds(self, index: int) -> bool:
        return index in self._places and self._slots[self._places[index]] == index

    def store(self, record: Object, *, more: bool) -> Object:
        """The record of an object of the file, or of one ``more`` part of the last one."""
        index = record.object_id
        if index >= OBJECT_SLOTS:
            return record
        if more and index in self._records:
            self._records[index].append(record)
        else:
            self._records[index] = [record]
            self._places[index] = self._take(index, None if self._moved else index)
            self._changed.discard(index)
        return self._at(record, self._places[index])

    @staticmethod
    def _at(record: Object, slot: int) -> Object:
        return record if record.object_id == slot else replace(record, object_id=slot)

    def use(self, record: Record) -> tuple[Record, ...]:
        """A record with the new identifiers, after the objects that have to be stored again for it."""
        named, again, changed = references(record), [], {}
        if self._moved and not self._records.keys() >= set(named.values()):
            raise NoRecords("an object that the file lacks")
        for name, index in named.items():
            if index not in self._records:
                continue
            if self._holds(index):
                self._slots.move_to_end(self._places[index])
            else:
                self._places[index] = self._take(index)
                self._changed.add(index)
            if index in self._changed:
                self._changed.discard(index)
                again += [self._at(part, self._places[index]) for part in self._records[index]]
            if self._places[index] != index:
                changed[name] = self._places[index]
        return *again, replace(record, **changed) if changed else record

    def touch(self, index: int) -> None:
        """Have an object stored again for its next use, as GDI+ takes it for one that has changed."""
        self._changed.add(index)

    def add(self, value: GraphicsObject, *, once: bool = False, owner: str = "") -> tuple[int, tuple[Object, ...]]:
        """The slot of an object that the file did not have, and its record unless it is stored ``once`` and there.

        One with an ``owner`` takes the slot of the last one with it, as GDI+ has both at the same address.
        """
        key = owner or value.to_bytes()
        held = next((slot for slot, other in self._slots.items() if other == key), None) if once or owner else None
        self._moved = True
        slot = self._take(key, held)
        return slot, () if once and held is not None else (Object.create(slot, value),)
