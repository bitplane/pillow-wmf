"""Writes EMF files with EMF+ records, grouped into comments as GDI+ records them."""

from collections.abc import Hashable

from ..emf import Metafile
from ..emf.records import Record as EmfRecord
from ..emf.records import UnknownRecord as UnknownEmfRecord
from ..emf.variable import Comment
from ..mapping import REFERENCE_DEVICE, ReferenceDevice
from .constants import VERSION_1_1, RecordType
from .fixed import EndOfFile, GetDC
from .objects import GraphicsObject, UnknownObject
from .records import Record, UnknownRecord, record_type
from .stream import Payload
from .system import MAX_RECORD_SIZE, Header, Object

# The records that draw. In a dual file, the GDI records with the same drawing follow each.
DRAWING = frozenset(range(RecordType.CLEAR, RecordType.DRAWSTRING + 1)) | {RecordType.DRAWDRIVERSTRING}


class Writer:
    """Builds an ``emf.Metafile`` from EMF+ records and, for a ``dual`` file, the GDI records beside them.

    The header and the end-of-file record get comments of their own. The
    records between them share a comment until one does not fit, a GetDC, the
    end of the file or, in a dual file, the next drawing record, which is the
    last of its comment. ``dpi`` is the resolution of the device that the file
    is recorded for, which physical units of the drawing refer to. The unit of
    a page is a pixel if that device is a ``display``, else 1/100 inch.

    GDI+ also records a GDI operation without effect before the end of the
    file, to make GDI find the bounds of the drawing. This writer leaves it
    out; give ``metafile`` the bounds.
    """

    def __init__(
        self,
        *,
        dual: bool = False,
        dpi: tuple[int, int] = (96, 96),
        display: bool = True,
        version: int = VERSION_1_1,
    ) -> None:
        self.dual = dual
        self._records = [self._encode(Header(version, int(display), *dpi, dual=dual))]
        self._pending: list[Record | UnknownRecord] = []
        self.origin: Hashable = None  # What the records that are added come from, if a caller wants to know it later.
        self.origins: list[tuple] = [()]  # Those of each EMF record so far. A comment can have several.
        self._pending_origins: dict = {}
        self._size = 0
        self.written = 0  # Bytes of all EMF+ records after the header

    def _encode(self, *records):
        return Comment(Payload(records).to_bytes())

    def _flush(self):
        if self._pending:
            self._records.append(self._encode(*self._pending))
            self.origins.append(tuple(self._pending_origins))
            self._pending, self._pending_origins, self._size = [], {}, 0

    def add(self, *records: Record | UnknownRecord) -> None:
        """Append EMF+ records. An object too large for one record is split."""
        for record in records:
            whole = isinstance(record, Object) and not record.continued
            for part in record.split() if whole else (record,):
                self._append(part)

    def _append(self, record):
        size = len(record.to_bytes())
        if size > MAX_RECORD_SIZE:
            raise ValueError("Only objects can be split, and this record exceeds the largest that GDI+ writes")
        if size > MAX_RECORD_SIZE - self._size:
            self._flush()
        self._pending.append(record)
        self._pending_origins[self.origin] = None
        self._size += size
        self.written += size
        kind = record_type(record)
        if self._size == MAX_RECORD_SIZE or kind == RecordType.GETDC or (self.dual and kind in DRAWING):
            self._flush()

    @property
    def empty(self) -> bool:
        """Whether there is nothing after the header."""
        return not self.written and len(self._records) == 1

    def define(self, object_id: int, value: GraphicsObject | UnknownObject) -> int:
        """Append an object and return its identifier, for the records that use it."""
        self.add(Object.create(object_id, value))
        return object_id

    def gdi(self, *records: EmfRecord | UnknownEmfRecord) -> None:
        """Append EMF records: the fallback of the drawing before them in a dual file."""
        self._flush()
        self.gdi_before(*records)

    def gdi_before(self, *records: EmfRecord | UnknownEmfRecord) -> None:
        """Append EMF records that GDI+ writes before the comment that is still open."""
        self._records.extend(records)
        self.origins.extend([(self.origin,)] * len(records))

    def get_dc(self, *records: EmfRecord | UnknownEmfRecord) -> None:
        """Append EMF records that GDI+ plays too, in a dual file or any other."""
        self.add(GetDC())
        self.gdi(*records)

    def records(
        self, closing: tuple[EmfRecord | UnknownEmfRecord, ...] = ()
    ) -> tuple[EmfRecord | UnknownEmfRecord, ...]:
        """The EMF records so far, completed, with those of ``closing`` before the end-of-file record of EMF+."""
        self._flush()
        return *self._records, *closing, self._encode(EndOfFile())

    def metafile(
        self,
        *,
        bounds: tuple[int, int, int, int],
        frame: tuple[int, int, int, int],
        device: ReferenceDevice = REFERENCE_DEVICE,
        description: str | None = None,
    ) -> Metafile:
        """The file so far, completed. Its parameters are those of ``emf.Metafile.build``."""
        return Metafile.build(self.records(), bounds=bounds, frame=frame, device=device, description=description)
