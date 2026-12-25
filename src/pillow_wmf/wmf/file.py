"""WMF file framing and preserving/canonical serialization."""

import heapq
import struct
from array import array
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from functools import reduce
from operator import xor
from typing import Self

from ..binary import DamagedEndError, FormatError, Limits, Reader, check_size, invalid_size, pack
from ..stored_records import StoredRecords
from . import bitmaps, fixed, variable  # noqa: F401 -- They register the records that a file may have.
from .constants import RecordType
from .fixed import Eof
from .records import RECORD_CLASSES as RECORD_CLASSES
from .records import Record, UnknownRecord, decode_record

ENVELOPE = struct.Struct("<IH")  # The size in words, and the function.
CREATION_TYPES = frozenset(
    {
        RecordType.CREATEPENINDIRECT,
        RecordType.CREATEBRUSHINDIRECT,
        RecordType.CREATEFONTINDIRECT,
        RecordType.CREATEPALETTE,
        RecordType.CREATEREGION,
        RecordType.CREATEPATTERNBRUSH,
        RecordType.DIBCREATEPATTERNBRUSH,
    }
)


@dataclass(frozen=True)
class Header:
    type: int = 1
    header_size: int = 9
    version: int = 0x0300
    size: int = 12
    object_count: int = 0
    max_record: int = 3
    members: int = 0

    @classmethod
    def read(cls, reader: Reader) -> "Header":
        """Read and validate the 18-byte header that precedes the records."""
        header = cls(*reader.unpack("HHHIHIH"))
        if header.type not in (0, 1, 2) or header.version not in (0x0100, 0x0300) or header.header_size != 9:
            raise FormatError("Unsupported WMF header type, version or size")
        if header.type == 0 and not header._consistent():
            raise FormatError("The sizes in a WMF header of type 0 do not fit together")
        return header

    def _consistent(self) -> bool:
        """Whether the sizes, which nothing else needs, are those of a WMF.

        Type 0 is that of a metafile in memory in Windows 3.1. Too little of
        such a header is fixed to tell it from other formats by that alone.
        """
        return 3 <= self.max_record <= self.size - self.header_size and self.members == 0

    def to_bytes(self) -> bytes:
        return pack(
            "HHHIHIH",
            self.type,
            self.header_size,
            self.version,
            self.size,
            self.object_count,
            self.max_record,
            self.members,
        )


@dataclass(frozen=True)
class PlaceableHeader:
    left: int
    top: int
    right: int
    bottom: int
    inch: int = 1440
    handle: int = 0
    reserved: int = 0
    checksum: int | None = None

    def _summed(self) -> tuple[bytes, int]:
        """The bytes before the checksum, and the checksum they should have."""
        prefix = pack(
            "IH4hHI", 0x9AC6CDD7, self.handle, self.left, self.top, self.right, self.bottom, self.inch, self.reserved
        )
        return prefix, reduce(xor, Reader(prefix).unpack("10H"), 0)

    @property
    def checksum_valid(self) -> bool:
        """Whether the checksum fits the rest. None does, as writing works it out."""
        return self.checksum is None or self.checksum == self._summed()[1]

    def to_bytes(self, *, canonical: bool = False) -> bytes:
        prefix, checksum = self._summed()
        return prefix + pack("H", checksum if canonical or self.checksum is None else self.checksum)

    @classmethod
    def read(cls, reader: Reader, validate_checksum: bool) -> Self:
        raw = reader.take(22)
        key, handle, left, top, right, bottom, inch, reserved, checksum = Reader(raw).unpack("IH4hHIH")
        if key != 0x9AC6CDD7:
            raise FormatError("Invalid placeable header")
        header = cls(left, top, right, bottom, inch, handle, reserved, checksum)
        if validate_checksum and not header.checksum_valid:
            raise FormatError("Invalid placeable checksum")
        return header


def object_capacity(records: Iterable[Record | UnknownRecord]) -> int:
    free = []
    live = set()
    capacity = 0
    for record in records:
        if isinstance(record, UnknownRecord):
            continue
        if record.kind in CREATION_TYPES:
            if free:
                index = heapq.heappop(free)
            else:
                index = capacity
                capacity += 1
            live.add(index)
        elif record.kind == RecordType.DELETEOBJECT and record.object_index in live:
            live.remove(record.object_index)
            heapq.heappush(free, record.object_index)
    return capacity


def record_at(data: bytes, offset: int) -> Record | UnknownRecord:
    size, function = ENVELOPE.unpack_from(data, offset)
    return decode_record(function, data[offset + ENVELOPE.size : offset + 2 * size])


def _reaches_an_end(data: bytes, offset: int) -> bool:
    """Whether Windows finds an end from this record on: it takes one of any size, and small steps on the way."""
    while len(data) - offset >= ENVELOPE.size:
        size, function = ENVELOPE.unpack_from(data, offset)
        if not size or function == RecordType.EOF:
            return True
        if size * 2 > len(data) - offset:
            return False
        offset += size * 2
    return False


@dataclass(frozen=True)
class Metafile:
    """Headers and records; ``byte_count`` is how many bytes they were read from, or were built to take.

    The ``records`` of a file are ``StoredRecords``, which read each when it is
    used, and those of a metafile that was built are a tuple. ``stopped_at`` is
    the byte offset of an invalid record that ends them in place of an EOF, if
    any; ``trailing`` starts with that one.
    """

    header: Header
    records: Sequence[Record | UnknownRecord]
    placeable: PlaceableHeader | None = None
    trailing: bytes = b""
    byte_count: int = field(default=0, compare=False, repr=False)
    stopped_at: int | None = None

    @classmethod
    def build(
        cls,
        records: Iterable[Record | UnknownRecord],
        *,
        placeable: PlaceableHeader | None = None,
        version: int = 0x0300,
    ) -> "Metafile":
        """Build a new stream, inserting EOF and calculating header accounting.

        Direct records may intentionally contain semantically invalid handle
        references for test fixtures. Use Recorder for checked handle lifetimes.
        """
        if version not in (0x0100, 0x0300):
            raise ValueError("Unsupported WMF version")
        records = tuple(records)
        if not records or not isinstance(records[-1], Eof):
            records += (Eof(),)
        result = cls(Header(version=version), records, placeable)
        header = result._canonical_header()
        return replace(result, header=header, byte_count=2 * header.size)

    def _encoded_records(self, canonical: bool) -> Iterator[bytes]:
        records = self.records
        if self.stopped_at is not None and canonical:
            records = (*records, Eof())
        ends = bool(records) and isinstance(records[-1], Eof)
        if not ends and self.stopped_at is None:
            raise ValueError("WMF must end with EOF")
        last = len(records) - 1
        for index, record in enumerate(records):
            if index < last and isinstance(record, Eof):
                raise ValueError("EOF must be the last record")
            yield record.to_bytes(canonical=canonical)

    def _canonical_header(self, encoded: tuple[bytes, ...] | None = None) -> Header:
        encoded = tuple(self._encoded_records(True)) if encoded is None else encoded
        return replace(
            self.header,
            header_size=9,
            size=9 + sum(len(r) // 2 for r in encoded),
            max_record=max(len(r) // 2 for r in encoded),
            object_count=object_capacity(self.records),
        )

    def to_bytes(self, *, canonical: bool = False) -> bytes:
        """Preserve metadata by default; canonical=True recomputes file sizes.

        Trailing file bytes are retained but excluded from canonical stream size.
        Records that end at an invalid one get an EOF in the canonical form.
        Reserved/padding bytes in records remain explicit data in either mode.
        """
        encoded = tuple(self._encoded_records(canonical))
        header = self._canonical_header(encoded) if canonical else self.header
        prefix = self.placeable.to_bytes(canonical=canonical) if self.placeable else b""
        return prefix + header.to_bytes() + b"".join(encoded) + self.trailing

    @classmethod
    def from_bytes(
        cls,
        data: bytes,
        *,
        limits: Limits | None = None,
        validate_checksum: bool = False,
        stop_at_invalid_size: bool = False,
    ) -> "Metafile":
        """Read a file; the size of every record must be right.

        With ``stop_at_invalid_size`` a record without a size, or of less than
        its header, ends the records, and ``stopped_at`` names it. That is for
        what ``SetMetaFileBitsEx`` takes: it still refuses a file that is cut.
        """
        limits = limits if limits is not None else Limits()
        if not isinstance(data, bytes):
            raise TypeError("Input must be immutable bytes")
        check_size(data, limits)
        reader = Reader(data)
        placeable = PlaceableHeader.read(reader, validate_checksum) if data[:4] == b"\xd7\xcd\xc6\x9a" else None
        header = Header.read(reader)
        # Native playback walks records to EOF using the supplied buffer, not
        # mtSize. Preserve that advisory value for round trips, but never use
        # it for allocation or to override actual record and buffer bounds.
        offset, end = reader.position, len(data)
        offsets = array("Q")
        records = StoredRecords(data, offsets, record_at)
        while offset < end:
            if end - offset < ENVELOPE.size:
                raise DamagedEndError(f"Truncated record header at byte {offset}: the file is truncated", offset)
            size, function = ENVELOPE.unpack_from(data, offset)
            if size < 3 or size * 2 > end - offset:
                if stop_at_invalid_size and _reaches_an_end(data, offset):
                    return cls(header, records, placeable, data[offset:], limits.stored(offset), offset)
                raise DamagedEndError(invalid_size(offset, size * 2, end - offset), offset)
            offsets.append(offset)
            offset += size * 2
            if function == RecordType.EOF:
                return cls(header, records, placeable, data[offset:], limits.stored(offset))
        raise DamagedEndError("Missing EOF record: the file is truncated", offset)
