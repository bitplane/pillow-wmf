"""EMF+ comments, and objects split over several records.

The data of an EMF comment with the EMF+ identifier holds whole records. They
continue the stream of the comments before it, so one ``ObjectAssembler``
follows all the comments of a metafile.
"""

import struct
from array import array
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from .._values import freeze_fields
from ..binary import FormatError, Limits, ResourceLimitError
from ..stored_records import StoredRecords
from .constants import RecordType
from .records import ENVELOPE_SIZE, Record, UnknownRecord, decode_record, record_type
from .system import Object

if TYPE_CHECKING:
    from ..emf.file import Metafile

IDENTIFIER = b"EMF+"
ENVELOPE = struct.Struct("<HHII")  # The type, the flags, the size and that of the data.


def record_at(data: bytes, offset: int) -> Record | UnknownRecord:
    kind, flags, size, _ = ENVELOPE.unpack_from(data, offset)
    return decode_record(kind, flags, data[offset + ENVELOPE_SIZE : offset + size])


@dataclass(frozen=True)
class Payload:
    """The records of one EMF+ comment.

    ``trailing`` holds what follows the last whole record: fewer than the 12
    bytes of an envelope, or everything from an envelope whose sizes are
    wrong. See ``valid``. The ``records`` of a comment that was read are
    ``StoredRecords``, which read each when it is used.
    """

    records: Sequence[Record | UnknownRecord]
    trailing: bytes = b""

    def __post_init__(self) -> None:
        freeze_fields(self)

    @property
    def valid(self) -> bool:
        """Whether GDI+ reads on after this comment.

        It ignores fewer than 12 trailing bytes. At an envelope with wrong
        sizes it ends the playback of the whole metafile.
        """
        return len(self.trailing) < ENVELOPE_SIZE

    def to_bytes(self) -> bytes:
        """The comment data, with the identifier, for ``emf.variable.Comment``."""
        return IDENTIFIER + b"".join(record.to_bytes() for record in self.records) + self.trailing

    @classmethod
    def from_bytes(cls, data: bytes, *, limits: Limits | None = None) -> "Payload":
        """Read comment data. A record's size must be its data size plus 12, but need not be aligned."""
        limits = limits if limits is not None else Limits()
        if data[: len(IDENTIFIER)] != IDENTIFIER:
            raise FormatError("Missing EMF+ identifier")
        if len(data) > limits.max_bytes:
            raise ResourceLimitError("EMF+ comment byte limit exceeded")
        data = bytes(data)  # The records are read later, so nothing may change it.
        offset, end = len(IDENTIFIER), len(data)
        offsets = array("Q")
        while end - offset >= ENVELOPE_SIZE:
            _, _, size, data_size = ENVELOPE.unpack_from(data, offset)
            if size < ENVELOPE_SIZE or size > end - offset or data_size != size - ENVELOPE_SIZE:
                break
            offsets.append(offset)
            offset += size
        return cls(StoredRecords(data, offsets, record_at), data[offset:])


def payloads(metafile: "Metafile", limits: Limits | None = None) -> Iterator[tuple[int, Payload]]:
    """The EMF+ comments of an ``emf.Metafile``, with the index of each in its records."""
    for index, record in enumerate(metafile.records):
        if getattr(record, "emf_plus", False):
            yield index, Payload.from_bytes(record.data, limits=limits)


class ObjectAssembler:
    """Joins the parts of split objects as GDI+ does, over any number of comments.

    Feed it every record in order and use what ``add`` returns. Other records
    between two parts play as usual and do not disturb the object.
    """

    def __init__(self, limits: Limits | None = None) -> None:
        self.limits = limits if limits is not None else Limits()
        self._reset()

    def _reset(self) -> None:
        self._parts: list[bytes] = []
        self._first: Object | None = None
        self._missing = 0

    @property
    def pending(self) -> bool:
        """Whether an object still lacks data."""
        return self._first is not None

    def add(self, record: Record | UnknownRecord) -> Record | UnknownRecord | None:
        """``record`` itself if it stands alone, an ``Object`` once its last part arrives, else None.

        The size in the first part decides when an object is complete; the
        continuation flag of the last part does not matter, and bytes beyond
        the size are lost. A record of another object, or a part that claims
        to be no larger than its object, is lost together with the parts
        before it.
        """
        if record_type(record) != RecordType.OBJECT:
            return record
        if not isinstance(record, Object):
            # A part too short for its size. GDI+ passes over one without any data.
            if record.data:
                self._reset()
            return None
        if not record.continued and (self._first is None or not record.data):
            return record
        if record.continued and len(record.data) >= record.total_size:
            self._reset()
            return None
        if self._first is None:
            self._first, self._missing = record, record.total_size
        elif (record.object_id, record.object_type) != (self._first.object_id, self._first.object_type):
            self._reset()
            return None
        part = record.data[: self._missing]
        size = self._first.total_size - self._missing + len(part)
        if size > self.limits.max_bytes:
            raise ResourceLimitError("Object byte limit exceeded")
        self._parts.append(part)
        self._missing -= len(part)
        if self._missing:
            return None
        whole = replace(self._first, data=b"".join(self._parts), total_size=None, continued=False)
        self._reset()
        return whole


def assemble(
    records: Iterable[Record | UnknownRecord], limits: Limits | None = None
) -> Iterator[Record | UnknownRecord]:
    """The records with every split object whole, in the place of its last part."""
    assembler = ObjectAssembler(limits)
    for record in records:
        if (whole := assembler.add(record)) is not None:
            yield whole
