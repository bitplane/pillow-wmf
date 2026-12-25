"""EMF+ record envelopes, flags and the explicit typed-record registry.

Every record is a 16-bit type, 16 bits of flags, a 32-bit byte size that
includes this 12-byte envelope, a 32-bit data size and the data. The flags
hold part of a record's fields, so a typed record names the bits it knows and
keeps the others as ``reserved_flags``. As in the EMF codec, bytes after the
decoded fields stay in ``trailing``, and a record of an unknown type, or whose
fields do not fit or cannot reproduce its bytes, stays an ``UnknownRecord``.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, ClassVar, NamedTuple, Self, dataclass_transform

from .._layouts import checked_names, code_type
from .._values import freeze_fields
from ..binary import FormatError, Reader, ResourceLimitError, pack
from .constants import RecordType

RECORD_CLASSES: dict[RecordType, type["Record"]] = {}
ENVELOPE_SIZE = 12


class Bits(NamedTuple):
    """The position of a field in a record's flags. One-bit fields are booleans."""

    shift: int
    width: int = 1

    @property
    def mask(self) -> int:
        return (1 << self.width) - 1 << self.shift

    def extract(self, flags: int) -> int | bool:
        value = (flags & self.mask) >> self.shift
        return bool(value) if self.width == 1 else value

    def insert(self, value: int) -> int:
        if not 0 <= value < 1 << self.width:
            raise ValueError(f"{value!r} does not fit in {self.width} flag bits")
        return int(value) << self.shift


OBJECT_ID = Bits(0, 8)
MODE = Bits(0, 8)
BIT13 = Bits(13)  # Closed lines, winding fill, appended transform, image effect or device path.
COMPRESSED = Bits(14)
COLOR_BRUSH = Bits(15)


def register[Class: type[Record]](cls: Class) -> Class:
    if cls.kind in RECORD_CLASSES:
        raise RuntimeError(f"Duplicate EMF+ record registration: {cls.kind}")
    RECORD_CLASSES[cls.kind] = cls
    return cls


def envelope(kind: int, flags: int, data: bytes) -> bytes:
    return pack("HHII", kind, flags, ENVELOPE_SIZE + len(data), len(data)) + data


@dataclass(frozen=True, kw_only=True)
class Record:
    trailing: bytes = b""
    reserved_flags: int = 0
    kind: ClassVar[RecordType]
    flag_fields: ClassVar[dict[str, Bits]] = {}

    def __post_init__(self) -> None:
        freeze_fields(self)

    def payload(self) -> bytes:
        raise NotImplementedError

    def encoding_flags(self) -> tuple[int, int]:
        """Flags that follow from how a field is stored, and the mask of the bits they determine."""
        return 0, 0

    @property
    def flags(self) -> int:
        """The whole flags word."""
        flags, known = self.encoding_flags()
        for name, bits in self.flag_fields.items():
            flags |= bits.insert(getattr(self, name))
            known |= bits.mask
        if self.reserved_flags & known:
            raise ValueError("Reserved flags overlap the record's own")
        return flags | self.reserved_flags

    @classmethod
    def split_flags(cls, flags: int, encoded: int = 0) -> dict[str, int]:
        """Constructor arguments from the flags, less the ``encoded`` bits another field implies."""
        values = {name: bits.extract(flags) for name, bits in cls.flag_fields.items()}
        for bits in cls.flag_fields.values():
            encoded |= bits.mask
        return values | {"reserved_flags": flags & ~encoded}

    def body(self) -> bytes:
        return self.payload() + self.trailing

    def to_bytes(self) -> bytes:
        return envelope(int(self.kind), self.flags, self.body())

    @classmethod
    def read(cls, flags: int, reader: Reader) -> Self:
        raise NotImplementedError


class Field(NamedTuple):
    """A named wire field; a layout of several values makes a tuple."""

    name: str
    layout: str

    @property
    def size(self) -> int:
        return int(self.layout[:-1] or 1)


def annotation(item: Field) -> object:
    kind = code_type(item.layout[-1])
    if item.size == 1:
        return kind
    return tuple[(kind,) * item.size] if item.size <= 6 else tuple[kind, ...]


def layout_fields(cls: type, layout: str, rest: dict[str, object]) -> tuple[Field, ...]:
    """The wire fields of a class: the first that it declares, one for each item of a layout such as ``"I 4f"``.
    After them come the fields of ``rest``.
    """
    layouts = [Field("", item) for item in layout.split()]
    names = checked_names(cls, map(annotation, layouts), rest)
    return tuple(item._replace(name=name) for name, item in zip(names, layouts, strict=True))


def read_fields(reader: Reader, fields: tuple[Field, ...]) -> dict[str, Any]:
    values = {}
    for item in fields:
        found = reader.unpack(item.layout)
        values[item.name] = found if item.size > 1 else found[0]
    return values


def pack_fields(instance, fields: tuple[Field, ...]) -> bytes:
    parts = []
    for item in fields:
        value = getattr(instance, item.name)
        parts.append(pack(item.layout, *value) if item.size > 1 else pack(item.layout, value))
    return b"".join(parts)


class FixedRecord(Record):
    """Fixed fields at the start of the data."""

    fields: ClassVar[tuple[Field, ...]]
    variable_fields: ClassVar[dict[str, object]] = {}

    def payload(self) -> bytes:
        return pack_fields(self, self.fields)

    @classmethod
    def read(cls, flags: int, reader: Reader) -> Self:
        return cls(**read_fields(reader, cls.fields), **cls.split_flags(flags), trailing=reader.rest())


@dataclass_transform(frozen_default=True)
def fixed_record[Class: type[FixedRecord]](
    kind: RecordType, layout: str = "", /, **flags: Bits
) -> Callable[[Class], Class]:
    """Declare and register a record of the ``layout`` that its data fields have, in their order.

    After them come any fields of its base's variable part, and then those that are stored in the flags,
    the base's first. These are keywords; single bits are booleans.
    """

    def declare(cls: Class) -> Class:
        cls.kind, cls.flag_fields = kind, cls.flag_fields | flags
        cls = dataclass(frozen=True)(cls)
        stored = {name: bool if bits.width == 1 else int for name, bits in cls.flag_fields.items()}
        cls.fields = layout_fields(cls, layout, cls.variable_fields | stored)
        return register(cls)

    return declare


@dataclass(frozen=True)
class UnknownRecord:
    type: int
    flags: int = 0
    data: bytes = b""

    def __post_init__(self) -> None:
        freeze_fields(self)

    def to_bytes(self) -> bytes:
        return envelope(self.type, self.flags, self.data)


def interpret_record(kind: int, flags: int, data: bytes) -> Record | None:
    """The typed fields playback reads, even if they cannot reproduce the bytes; None without any."""
    cls = RECORD_CLASSES.get(kind)
    if cls is None:
        return None
    try:
        return cls.read(flags, Reader(data))
    except ResourceLimitError:
        raise
    except FormatError:
        return None


def decode_record(kind: int, flags: int, data: bytes) -> Record | UnknownRecord:
    record = interpret_record(kind, flags, data)
    if record is None:
        return UnknownRecord(kind, flags, data)
    # Fields that do not encode identically, such as a signalling NaN that some
    # Python versions make quiet, leave the record opaque.
    try:
        exact = record.flags == flags and record.body() == data
    except ValueError:
        exact = False
    return record if exact else UnknownRecord(kind, flags, data)


def record_type(record: Record | UnknownRecord) -> int:
    return record.type if isinstance(record, UnknownRecord) else int(record.kind)
