"""The GDI records that a program writes itself between the drawings of a dual file."""

from collections.abc import Callable
from dataclasses import replace

from ..constants import STOCK_OBJECT
from ..emf import RecordType as EmfRecordType
from ..emf.calls import calls_of
from ..emf.recorder import Recorder
from ..emf.records import Record as EmfRecord
from ..emf.records import UnknownRecord as EmfUnknownRecord
from ..emf.records import record_type as emf_record_type
from ..emf.variable import ExtSelectClipRgn
from ..gdi import Handle
from .dual_canvas import Canvas, follow
from .dual_meta_regions import MetaRegions
from .dual_refusals import NoRecords


class Program:
    """Copies the GDI records of a program, whose objects share the handle table with those of the fallback."""

    def __init__(self, fallback: Canvas, regions: MetaRegions | None = None):
        """``regions`` leaves the SetMetaRgn out, if there are any."""
        self.fallback, self.gdi, self.regions = fallback, fallback.gdi, regions
        self.objects: dict[int, tuple[int, Handle | None]] = {}
        self.creations: dict[Handle, EmfRecord] = {}
        self.saved: list[tuple[Handle, Handle]] = []

    def copy(self, index: int, record: EmfRecord | EmfUnknownRecord) -> list[EmfRecord | EmfUnknownRecord]:
        """The records for one of the program."""
        if self.regions is None:
            return [self._copied(record)]
        stays, regions = self.regions.after(index, record)
        clips = [ExtSelectClipRgn(mode, region.data) for mode, region in regions]
        return [self._copied(each) for each in ([record] if stays else []) + clips]

    def _copied(self, record):
        kind = emf_record_type(record)
        if isinstance(record, EmfUnknownRecord):
            return record
        self.fallback.left = self.fallback.left.after(kind, record)
        if self.fallback.as_windows:
            follow(self.fallback.gdi, record)
        if kind == EmfRecordType.SAVEDC:
            self.saved.append((self.fallback.pen, self.fallback.brush))
        elif kind == EmfRecordType.RESTOREDC:
            self._restore(record.saved_dc)
        elif kind == EmfRecordType.SELECTOBJECT:
            self._select(record.object_index)
        elif kind in CREATIONS:
            self.objects[record.object_index] = slot, handle = self._new(CREATIONS[kind])
            self.creations[handle] = record
        slot, handle = self.objects.get(getattr(record, "object_index", None), (None, None))
        if kind in (EmfRecordType.DELETEOBJECT, EmfRecordType.DELETECOLORSPACE) and handle is not None:
            del self.objects[record.object_index]
            self.gdi.delete_object(handle)
            self._replace(handle)
        if slot is not None:
            record = replace(record, object_index=slot)
        if getattr(record, "brush", None) in self.objects:
            record = replace(record, brush=self.objects[record.brush][0])
        return record

    def _new(self, create: Callable[[Recorder], Handle]) -> tuple[int, Handle]:
        """An object that stands for the program's, and its slot, which it gets when it is selected first."""
        handle = create(self.gdi)
        before = len(self.gdi.records)
        self.gdi.select_object(handle)
        slot = self.gdi.records[before].object_index
        self.gdi.select_object(self.fallback.pen)
        self.gdi.select_object(self.fallback.brush)
        return slot, handle

    def _replace(self, deleted: Handle) -> None:
        """An object that is deleted while it is selected stays so, and is created again when it is put back."""
        creation = self.creations.pop(deleted)
        used = self.fallback.pen, self.fallback.brush, *(handle for pair in self.saved for handle in pair)
        if deleted not in used:
            return
        try:
            ((name, arguments),) = calls_of(creation, self.gdi.limits.max_bitmap_pixels)
        except ValueError:
            raise NoRecords("a damaged object that is deleted while it is selected") from None
        again = getattr(self.gdi, name)(**arguments)
        self.creations[again] = creation
        pen, brush, *saved = (again if handle == deleted else handle for handle in used)
        self.fallback.pen, self.fallback.brush = pen, brush
        self.saved = list(zip(saved[::2], saved[1::2], strict=True))

    def _select(self, index: int) -> None:
        if index & STOCK_OBJECT:
            handle = self.fallback.stock(index & ~STOCK_OBJECT)
        elif (handle := self.objects.get(index, (0, None))[1]) is None:
            return
        self.gdi.select_object(handle)
        creation = self.creations.get(handle)
        if handle.kind == "pen":
            self.fallback.pen = handle
        elif handle.kind == "brush" and (creation is None or emf_record_type(creation) in BRUSHES):
            self.fallback.brush = handle

    def _restore(self, level: int) -> None:
        level = len(self.saved) + level if level < 0 else level - 1
        if 0 <= level < len(self.saved):
            self.fallback.pen, self.fallback.brush = self.saved[level]
            del self.saved[level:]
            self.gdi.select_object(self.fallback.pen)
            self.gdi.select_object(self.fallback.brush)


def _any_pen(gdi: Recorder) -> Handle:
    return gdi.create_pen(0, 1, 0)


def _any_brush(gdi: Recorder) -> Handle:
    return gdi.create_brush(0, 0, 0)


BRUSHES = (EmfRecordType.CREATEBRUSHINDIRECT, EmfRecordType.CREATEMONOBRUSH, EmfRecordType.CREATEDIBPATTERNBRUSHPT)
# All slots are alike, so a brush stands for the objects that a drawing of the fallback does not put back.
CREATIONS = {kind: _any_brush for kind in EmfRecordType if "CREATE" in kind.name} | {
    EmfRecordType.CREATEPEN: _any_pen,
    EmfRecordType.EXTCREATEPEN: _any_pen,
}
