"""The object table of a file while it is written: which slot an object takes, and in what form."""

from collections import OrderedDict
from dataclasses import fields, replace

from ..emf.file import Metafile
from ..gdi import UnsupportedOperation
from .constants import DashCap, LineCap, LineJoin, LineStyle, MetafileType, PenAlignment
from .encodings import PathTypes, Points
from .fixed import GetDC
from .images import Bitmap, MetafileImage
from .objects import Font, GraphicsObject
from .paths import Path
from .pens import Pen
from .regions import RegionNode
from .stream import payloads
from .system import Header
from .validation import OBJECT_SLOTS

EMF_PLUS = MetafileType.EMF_PLUS_ONLY, MetafileType.EMF_PLUS_DUAL

# What GDI+ leaves out of a pen: the state in which it creates one. It always writes the dash offset.
USUAL_PEN = {
    "transform": (1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
    "start_cap": LineCap.FLAT,
    "end_cap": LineCap.FLAT,
    "join": LineJoin.MITER,
    "miter_limit": 10.0,
    "line_style": LineStyle.SOLID,
    "dash_cap": DashCap.FLAT,
    "alignment": PenAlignment.CENTER,
}


class ObjectTable:
    """The slots, from that which GDI+ takes for the next new object to the one used last.

    All types share the slots. An object is stored once, until its slot is
    taken. GDI+ knows objects by where they are in memory. ``by_value`` also
    takes one that equals another for the same.
    """

    def __init__(self, *, by_value: bool):
        self._by_value = by_value
        self._slots: OrderedDict[int, GraphicsObject | None] = OrderedDict.fromkeys(range(OBJECT_SLOTS))
        self._found: dict[object, int] = {}
        self._outdated: set[int] = set()

    def _keys(self, value: GraphicsObject) -> tuple:
        return (id(value), (type(value), value)) if self._by_value else (id(value),)

    def _find(self, value: GraphicsObject) -> int | None:
        return next((self._found[key] for key in self._keys(value) if key in self._found), None)

    def __contains__(self, value: GraphicsObject) -> bool:
        slot = self._find(value)
        return slot is not None and slot not in self._outdated

    def use(self, value: GraphicsObject) -> tuple[int, bool]:
        """The slot of an object, and whether it has to be stored there now."""
        slot = self._find(value)
        new = slot is None or slot in self._outdated
        if slot is None:
            slot = next(iter(self._slots))
            self._put(slot, value)
        self._outdated.discard(slot)
        self._slots.move_to_end(slot)
        return slot, new

    def _put(self, slot: int, value: GraphicsObject) -> None:
        if (before := self._slots[slot]) is not None:
            for key in self._keys(before):
                self._found.pop(key, None)
        self._slots[slot] = value  # Which keeps the object, so that no other one gets its identity.
        self._found |= dict.fromkeys(self._keys(value), slot)

    def replace(self, old: GraphicsObject, new: GraphicsObject) -> None:
        """Let an object take the slot of another one, if that has any."""
        slot = self._find(old)
        if slot is None:
            return
        other = self._find(new)
        if other not in (None, slot):
            return  # It has a slot of its own already.
        self._put(slot, new)
        self._outdated.add(slot)


def written(value: GraphicsObject, version: int, *, as_windows: bool) -> GraphicsObject:
    """An object in the form for a file of this version, with all that it contains."""
    return _Form(version, as_windows).of(value)


class _Form:
    def __init__(self, version: int, as_windows: bool):
        self.version, self.as_windows = version, as_windows

    def of(self, value):
        if isinstance(value, tuple) and value and isinstance(value[0], RegionNode):
            return self._same(value, tuple(self._changed(node) for node in value))
        if not isinstance(value, GraphicsObject):
            return value
        value = self._changed(value)
        if value.version != self.version:
            value = replace(value, version=self.version)
        return self._of_windows(value) if self.as_windows else value

    @staticmethod
    def _same(before: tuple, after: tuple) -> tuple:
        return before if all(one is other for one, other in zip(before, after, strict=True)) else after

    def _changed(self, value):
        """With the objects in its fields in their form."""
        before = {field.name: getattr(value, field.name) for field in fields(value)}
        after = {name: self.of(item) for name, item in before.items()}
        changed = {name: item for name, item in after.items() if item is not before[name]}
        return replace(value, **changed) if changed else value

    @staticmethod
    def _of_windows(value: GraphicsObject) -> GraphicsObject:
        if isinstance(value, Bitmap) and not value.compressed:
            raise UnsupportedOperation(
                "Windows writes the pixels of a bitmap as a PNG file of its own encoder; "
                "give the file with Bitmap.from_file"
            )
        if isinstance(value, MetafileImage) and value.metafile_type in EMF_PLUS:
            return _of_emf_plus_only(value)
        if isinstance(value, Pen):
            usual = {name: None for name, state in USUAL_PEN.items() if getattr(value, name) == state}
            return replace(value, **usual, dash_offset=value.dash_offset or 0.0)
        if isinstance(value, Font):
            return replace(value, family=value.family.upper())
        if isinstance(value, Path):
            points = short_or_float(value.points.coordinates)
            return replace(value, points=points, types=PathTypes.plain(value.types.values))
        return value


def _of_emf_plus_only(image: MetafileImage) -> MetafileImage:
    """A dual file in an image loses the records of GDI."""
    file = Metafile.from_bytes(image.data)
    comments = dict(payloads(file))
    records = [record for payload in comments.values() for record in payload.records]
    if not any(isinstance(record, Header) and record.dual for record in records):
        return image
    if any(isinstance(record, GetDC) for record in records):
        raise UnsupportedOperation(
            "It is not known what Windows keeps of a dual metafile as an image if a program drew with GDI in it"
        )
    kept = (*(file.records[index] for index in comments), file.records[-1])
    size = len(file.header.to_bytes()) + sum(len(record.to_bytes()) for record in kept)
    header = replace(file.header, size=size, record_count=1 + len(kept))
    return replace(image, metafile_type=MetafileType.EMF_PLUS_ONLY, data=Metafile(header, kept).to_bytes())


def short_or_float(points) -> Points:
    """In 16-bit integers if that loses nothing. GDI+ never writes relative points."""
    if points and all(-0x8000 <= value < 0x8000 and value == int(value) for point in points for value in point):
        return Points.integers((int(x), int(y)) for x, y in points)
    return Points.floats(points)
