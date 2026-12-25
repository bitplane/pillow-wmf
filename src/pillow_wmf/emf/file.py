"""EMF file framing and preserving/canonical serialization."""

import struct
from array import array
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import Self

from ..binary import DamagedEndError, FormatError, Limits, Reader, check_size, invalid_size, pack
from ..mapping import REFERENCE_DEVICE, ReferenceDevice
from ..playback import Omissions
from ..signatures import EMF_SIGNATURE
from ..signatures import is_emf as accepts  # noqa: F401
from ..stored_records import StoredRecords
from . import bitmaps, fixed, system, text, variable  # noqa: F401 -- They register the records that a file may have.
from .constants import CREATION_TYPES, RecordType
from .records import ENVELOPE_SIZE, Record, UnknownRecord, decode_record, envelope, record_type
from .records import RECORD_CLASSES as RECORD_CLASSES
from .variable import Eof

HEADER_LAYOUT = "4i4iIIIIHHIII2i2i"
HEADER_SIZE = 8 + struct.calcsize("<" + HEADER_LAYOUT)  # 88: the base Header object
ENVELOPE = struct.Struct("<II")  # The type and the size.
EXTENSION1_SIZE = HEADER_SIZE + 12  # cbPixelFormat, offPixelFormat, bOpenGL
EXTENSION2_SIZE = EXTENSION1_SIZE + 8  # MicrometersX, MicrometersY
VERSION = 0x00010000
NO_BOUNDS = (0, 0, -1, -1)


@dataclass(frozen=True)
class Header:
    """EMR_HEADER, MS-EMF 2.3.4.2.

    ``extra`` holds every byte after the base header: the optional extension
    fields, the description and the pixel format descriptor, addressed by the
    offsets the record itself declares.
    """

    bounds: tuple[int, int, int, int]
    frame: tuple[int, int, int, int]
    signature: int = EMF_SIGNATURE
    version: int = VERSION
    size: int = HEADER_SIZE
    record_count: int = 1
    handle_count: int = 1
    reserved: int = 0
    description_length: int = 0
    description_offset: int = 0
    palette_count: int = 0
    device: tuple[int, int] = REFERENCE_DEVICE.pixels
    millimetres: tuple[int, int] = REFERENCE_DEVICE.millimetres
    extra: bytes = b""

    @classmethod
    def create(
        cls,
        bounds: tuple[int, int, int, int],
        frame: tuple[int, int, int, int],
        *,
        device: ReferenceDevice = REFERENCE_DEVICE,
        description: str | None = None,
    ) -> Self:
        """A header with both extensions and an optional UTF-16LE description.

        A description conventionally names the application and the picture,
        each terminated by NUL, with a final extra NUL.
        """
        micrometres = device.micrometres or tuple(1000 * value for value in device.millimetres)
        extra = pack("III2i", 0, 0, 0, *micrometres)
        length = offset = 0
        if description:
            encoded = description.encode("utf-16-le")
            length, offset = len(encoded) // 2, EXTENSION2_SIZE
            extra += encoded + bytes(-len(encoded) % 4)
        return cls(
            tuple(bounds),
            tuple(frame),
            description_length=length,
            description_offset=offset,
            device=device.pixels,
            millimetres=device.millimetres,
            extra=extra,
        )

    @property
    def record_size(self) -> int:
        return HEADER_SIZE + len(self.extra)

    @property
    def empty(self) -> bool:
        """Whether Windows wrote this for a picture in which nothing was drawn, and which had no frame of its own.

        The bounds of such a picture, and so its frame, are then a pixel less than nothing. PlayEnhMetaFile draws
        nothing and says that it failed, as it does for any reversed frame.
        """
        if self.bounds != NO_BOUNDS or any(value <= 0 for value in (*self.device, *self.millimetres)):
            return False
        left, top, right, bottom = self.frame
        sizes = (left - right, top - bottom)
        # As far as whole units can tell: a pixel is not many of them, and may be less than one.
        return any(size > 0 for size in sizes) and all(
            abs(size * pixels - millimetres * 100) < pixels
            for size, pixels, millimetres in zip(sizes, self.device, self.millimetres, strict=True)
        )

    def _clear_of(self, end: int) -> bool:
        # An extension exists only when the record is long enough and no
        # variable-length field starts inside it.
        return self.record_size >= end and (self.description_length == 0 or self.description_offset >= end)

    @property
    def pixel_format_size(self) -> int | None:
        return struct.unpack_from("<I", self.extra)[0] if self._clear_of(EXTENSION1_SIZE) else None

    @property
    def pixel_format_offset(self) -> int | None:
        return struct.unpack_from("<I", self.extra, 4)[0] if self._clear_of(EXTENSION1_SIZE) else None

    @property
    def opengl(self) -> int | None:
        return struct.unpack_from("<I", self.extra, 8)[0] if self._clear_of(EXTENSION1_SIZE) else None

    @property
    def micrometres(self) -> tuple[int, int] | None:
        if not self._clear_of(EXTENSION2_SIZE) or (
            self.pixel_format_size and self.pixel_format_offset < EXTENSION2_SIZE
        ):
            return None
        return struct.unpack_from("<2i", self.extra, 12)

    def _span(self, offset: int, size: int) -> bytes | None:
        start = offset - HEADER_SIZE
        if start < 0 or size > len(self.extra) - start:
            return None
        return self.extra[start : start + size]

    @property
    def description(self) -> str | None:
        """The description text, or None when absent or outside the record."""
        if not self.description_length:
            return None
        data = self._span(self.description_offset, 2 * self.description_length)
        return None if data is None else data.decode("utf-16-le", "replace")

    @property
    def names(self) -> tuple[str, str] | None:
        """The application and the title in the description, either of which may be empty, or None without both."""
        application, title, *_ = (self.description or "").split("\0") + [""]
        return (application, title) if application or title else None

    @property
    def pixel_format(self) -> bytes | None:
        """The raw PixelFormatDescriptor, or None when absent or outside the record."""
        if not self.pixel_format_size:
            return None
        return self._span(self.pixel_format_offset, self.pixel_format_size)

    def to_bytes(self) -> bytes:
        fields = pack(
            HEADER_LAYOUT,
            *self.bounds,
            *self.frame,
            self.signature,
            self.version,
            self.size,
            self.record_count,
            self.handle_count,
            self.reserved,
            self.description_length,
            self.description_offset,
            self.palette_count,
            *self.device,
            *self.millimetres,
        )
        return envelope(RecordType.HEADER, fields + self.extra)

    @classmethod
    def base(cls, data: bytes) -> tuple["Header", int]:
        """The fields that every header has, from its first 88 bytes, and the size of its record."""
        if len(data) < HEADER_SIZE:
            raise FormatError("Truncated EMF header record")
        kind, size, *values = struct.unpack_from("<II" + HEADER_LAYOUT, data)
        if kind != RecordType.HEADER or size < HEADER_SIZE or size % 4:
            raise FormatError("Invalid EMF header record")
        header = cls(
            tuple(values[0:4]),
            tuple(values[4:8]),
            *values[8:17],
            device=tuple(values[17:19]),
            millimetres=tuple(values[19:21]),
        )
        if header.signature != EMF_SIGNATURE:
            raise FormatError("Invalid EMF signature")
        return header, size

    @classmethod
    def read(cls, reader: Reader) -> "Header":
        header, size = cls.base(reader.take(HEADER_SIZE))
        return replace(header, extra=reader.take(size - HEADER_SIZE))


def object_capacity(records) -> int:
    """Handle-table size: one past the highest slot any record creates.

    Slot 0 is reserved for the metafile itself, so the minimum is 1.
    """
    capacity = 1
    for record in records:
        if record_type(record) not in CREATION_TYPES:
            continue
        if isinstance(record, UnknownRecord):
            if len(record.data) < 4:
                continue
            index = struct.unpack_from("<I", record.data)[0]
        else:
            index = record.object_index
        capacity = max(capacity, index + 1)
    return capacity


def palette_count(eof: Record | UnknownRecord) -> int:
    if isinstance(eof, UnknownRecord):
        return struct.unpack_from("<I", eof.data)[0] if len(eof.data) >= 4 else 0
    return len(eof.entries)


def record_at(data: bytes, offset: int) -> Record | UnknownRecord:
    kind, size = ENVELOPE.unpack_from(data, offset)
    return decode_record(kind, data[offset + ENVELOPE_SIZE : offset + size])


@dataclass(frozen=True)
class Metafile:
    """A header and its records; ``stopped_at`` is the byte offset of an
    invalid record size where a playback read ended, without EOF.

    ``byte_count`` is how many bytes they were read from, or were built to take.
    The ``records`` of a file are ``StoredRecords``, which read each when it is
    used, and those of a metafile that was built are a tuple.
    """

    header: Header
    records: Sequence[Record | UnknownRecord]
    trailing: bytes = b""
    stopped_at: int | None = None
    byte_count: int = field(default=0, compare=False, repr=False)

    def report_stop(self, omissions: Omissions, index: int) -> None:
        """Say why playback ends at ``stopped_at``, if it does.

        What is ahead is all that Windows draws of a whole file too, so that is
        only refused for one that is cut off: the record goes past the end, or
        the file has fewer bytes than its header says.
        """
        if self.stopped_at is None:
            return
        left = len(self.trailing)
        _, size = ENVELOPE.unpack_from(self.trailing)
        cut = size > left or self.header.size > self.stopped_at + left
        tell = omissions.omit if cut else omissions.note
        tell(index, 0, f"{invalid_size(self.stopped_at, size, left, cut=cut)}; playback stops")

    def records_unless(self, skipped: Callable[[int], bool]) -> Iterator[Record | UnknownRecord | None]:
        """The records in turn, with None for one of a type that is ``skipped`` by then: those of a file are not read."""
        if isinstance(self.records, StoredRecords):
            return self.records.unless(lambda data, offset: skipped(ENVELOPE.unpack_from(data, offset)[0]))
        return (None if skipped(record_type(record)) else record for record in self.records)

    @classmethod
    def build(
        cls,
        records: Iterable[Record | UnknownRecord],
        *,
        bounds: tuple[int, int, int, int] = (0, 0, -1, -1),
        frame: tuple[int, int, int, int] = (0, 0, -1, -1),
        device: ReferenceDevice = REFERENCE_DEVICE,
        description: str | None = None,
    ) -> "Metafile":
        """Build a new stream, appending EOF and calculating header accounting.

        ``bounds`` is the inclusive device-pixel bounding box and ``frame``
        the picture frame in 0.01 mm. Neither is derived from the records.
        """
        records = tuple(records)
        if not records or record_type(records[-1]) != RecordType.EOF:
            records += (Eof(),)
        header = Header.create(bounds, frame, device=device, description=description)
        result = cls(header, records)
        header = result._canonical_header()
        return replace(result, header=header, byte_count=header.size)

    def _encoded_records(self, canonical: bool) -> Iterator[bytes]:
        if not self.records or record_type(self.records[-1]) != RecordType.EOF:
            raise ValueError("EMF must end with EOF")
        last = len(self.records) - 1
        for index, record in enumerate(self.records):
            if index < last and record_type(record) in (RecordType.EOF, RecordType.HEADER):
                raise ValueError("EOF must be the last record and HEADER the first")
            yield record.to_bytes(canonical=canonical)

    def _canonical_header(self, encoded: Iterable[bytes] | None = None) -> Header:
        # One record at a time, as many of them can share the bytes of one region.
        encoded = self._encoded_records(True) if encoded is None else encoded
        return replace(
            self.header,
            size=self.header.record_size + sum(len(record) for record in encoded),
            record_count=1 + len(self.records),
            handle_count=object_capacity(self.records),
            palette_count=palette_count(self.records[-1]),
        )

    def to_bytes(self, *, canonical: bool = False) -> bytes:
        """Preserve metadata by default; canonical=True recomputes accounting.

        Canonical output rewrites the header's byte, record, handle and
        palette counts and the EOF size copy. Trailing file bytes are retained
        but excluded from the canonical byte count.
        """
        encoded = tuple(self._encoded_records(canonical))
        header = self._canonical_header(encoded) if canonical else self.header
        return header.to_bytes() + b"".join(encoded) + self.trailing

    @classmethod
    def from_bytes(cls, data: bytes, *, limits: Limits | None = None, stop_at_invalid_size: bool = False) -> "Metafile":
        """Read a stream; the size of every record must be right.

        With ``stop_at_invalid_size``, as native playback does, an invalid
        record size ends the records instead, and ``stopped_at`` names it.
        Such a metafile plays but does not encode.
        """
        limits = limits if limits is not None else Limits()
        if not isinstance(data, bytes):
            raise TypeError("Input must be immutable bytes")
        check_size(data, limits)
        reader = Reader(data)
        header = Header.read(reader)
        # Like WMF, records are walked to EOF within the supplied buffer. The
        # header's byte and record counts are preserved, never trusted.
        offset, end = reader.position, len(data)
        offsets = array("Q")
        records = StoredRecords(data, offsets, record_at)
        while offset < end:
            if end - offset < ENVELOPE_SIZE:
                raise DamagedEndError(f"Truncated record header at byte {offset}: the file is truncated", offset)
            kind, size = ENVELOPE.unpack_from(data, offset)
            if size < ENVELOPE_SIZE or size % 4 or size > end - offset:
                if stop_at_invalid_size:
                    return cls(header, records, data[offset:], stopped_at=offset, byte_count=limits.stored(offset))
                raise DamagedEndError(invalid_size(offset, size, end - offset), offset)
            offsets.append(offset)
            offset += size
            if kind == RecordType.EOF:
                return cls(header, records, data[offset:], byte_count=limits.stored(offset))
        raise DamagedEndError("Missing EOF record: the file is truncated", offset)
