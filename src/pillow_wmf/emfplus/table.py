"""The objects that a file defines, as its drawing records look them up."""

from ..binary import Limits
from ..budget import GeometryBudget
from .brushes import Brush, SolidBrush
from .objects import GraphicsObject
from .records import Record, UnknownRecord
from .stream import ObjectAssembler
from .system import Object
from .validation import DEFAULT_OBJECT, NO_OBJECT, accepted, object_accepted


class ObjectTable:
    """64 slots, and a default object for each type.

    An object is read when a record first uses it. A refused one empties its
    slot, as GDI+ does when it plays the object's record.
    """

    def __init__(self, limits: Limits, budget: GeometryBudget):
        self._budget = budget
        self._assembler = ObjectAssembler(limits)
        self._slots: dict[int, Object | GraphicsObject | None] = {}
        self._defaults: dict[int, Object | GraphicsObject | None] = {}

    @property
    def pending(self) -> bool:
        """Whether the last object still lacks parts."""
        return self._assembler.pending

    def add(self, record: Record | UnknownRecord) -> None:
        """Take one object record, or a part of a split object."""
        whole = self._assembler.add(record)
        if not isinstance(whole, Object) or not accepted(whole):
            return
        if whole.object_id == DEFAULT_OBJECT:
            self._defaults[whole.object_type] = whole
        else:
            self._slots[whole.object_id] = whole

    def _read(self, table: dict, key: int) -> GraphicsObject | None:
        value = table.get(key)
        if isinstance(value, Object):
            with self._budget.activate():
                value = value.interpret()
            table[key] = value = value if object_accepted(value) else None
        return value

    def get[T: GraphicsObject](self, index: int, kind: type[T]) -> T | None:
        """The object of a type that an index in a record stands for, or None if there is none."""
        if index == NO_OBJECT:
            return None
        value = self._read(self._slots, index)
        return value if isinstance(value, kind) else self._read(self._defaults, kind.object_type)

    def brush(self, record: Record) -> Brush | None:
        """The brush of a drawing record, which may have a colour in its place."""
        return SolidBrush(record.brush) if getattr(record, "color_brush", False) else self.get(record.brush, Brush)
