"""Record envelopes and the explicit typed-record registry.

Records without native effect stay opaque. Others retain their original function
word and any uninterpreted trailing bytes independently of their decoded fields.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import ClassVar, Self, dataclass_transform

from .._layouts import checked_names, code_type, layout_codes
from .._values import freeze_fields
from .binary import FormatError, Reader, pack
from .constants import RecordType

RECORD_CLASSES: dict[RecordType, type["Record"]] = {}
RECORD_TYPES_BY_LOW_BYTE = {int(kind) & 0xFF: kind for kind in RecordType}
EXACT_FUNCTIONS = frozenset({RecordType.EOF, RecordType.POLYGON, RecordType.POLYLINE})
# Native playback selects these only by their documented word; any other word
# with the same low byte plays as the paired record.
INEXACT_KINDS = {
    RecordType.BITBLT: RecordType.STRETCHBLT,
    RecordType.DIBBITBLT: RecordType.DIBSTRETCHBLT,
    RecordType.SETPALENTRIES: RecordType.ANIMATEPALETTE,
}


def dispatched_kind(function: int) -> RecordType | None:
    """The record type native playback plays for a function word, or None."""
    kind = RECORD_TYPES_BY_LOW_BYTE.get(function & 0xFF)
    if kind is None or function == kind:
        return kind
    return None if kind in EXACT_FUNCTIONS else INEXACT_KINDS.get(kind, kind)


def register[Class: type[Record]](cls: Class) -> Class:
    if cls.kind in RECORD_CLASSES:
        raise RuntimeError(f"Duplicate WMF record registration: {cls.kind}")
    RECORD_CLASSES[cls.kind] = cls
    return cls


@dataclass(frozen=True, kw_only=True)
class Record:
    wire_function: int | None = None
    trailing: bytes = b""
    kind: ClassVar[RecordType]

    def __post_init__(self) -> None:
        freeze_fields(self)

    def payload(self) -> bytes:
        raise NotImplementedError

    def function(self, canonical: bool = False) -> int:
        if not canonical and self.wire_function is not None:
            if dispatched_kind(self.wire_function) != self.kind:
                raise ValueError("Function word does not match the record type")
            return self.wire_function
        return int(self.kind)

    def to_bytes(self, *, canonical: bool = False) -> bytes:
        payload = self.payload() + self.trailing
        if len(payload) % 2:
            raise ValueError("Record payload must be word-aligned")
        return pack("IH", 3 + len(payload) // 2, self.function(canonical)) + payload


class FixedRecord(Record):
    wire_layout: ClassVar[str]
    fields: ClassVar[tuple[str, ...]]

    def payload(self) -> bytes:
        return pack(self.wire_layout, *(getattr(self, name) for name in self.fields))

    @classmethod
    def read(cls, reader: Reader, function: int) -> Self:
        values = reader.unpack(cls.wire_layout)
        return cls(**dict(zip(cls.fields, values, strict=True)), wire_function=function, trailing=reader.rest())


@dataclass_transform(frozen_default=True)
def fixed_record[Class: type[FixedRecord]](kind: RecordType, layout: str = "") -> Callable[[Class], Class]:
    """Declare and register a record of the struct ``layout`` that its fields have, in their order."""

    def declare(cls: Class) -> Class:
        cls.kind, cls.wire_layout = kind, layout
        cls = dataclass(frozen=True)(cls)
        cls.fields = checked_names(cls, map(code_type, layout_codes(layout)), {})
        return register(cls)

    return declare


@dataclass(frozen=True)
class UnknownRecord:
    """A record without native effect: an unknown function or a payload playback refuses."""

    function: int
    data: bytes

    def __post_init__(self) -> None:
        freeze_fields(self)

    def to_bytes(self, *, canonical: bool = False) -> bytes:
        if len(self.data) % 2:
            raise ValueError("Unknown record payload must be word-aligned")
        return pack("IH", 3 + len(self.data) // 2, self.function) + self.data


def decode_record(function: int, payload: bytes) -> Record | UnknownRecord:
    """Decode a payload as native playback reads it.

    Playback skips a record whose counts or fixed fields do not fit its size,
    so such a record stays opaque rather than failing the file.
    """
    kind = dispatched_kind(function)
    if kind is None:
        return UnknownRecord(function, payload)
    try:
        return RECORD_CLASSES[kind].read(Reader(payload), function)
    except FormatError:
        return UnknownRecord(function, payload)
