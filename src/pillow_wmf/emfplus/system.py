"""Header, private data, object, effect and terminal-server records. MS-EMFPLUS 2.3.2, 2.3.3, 2.3.5 and 2.3.8."""

from dataclasses import KW_ONLY, dataclass
from typing import ClassVar
from uuid import UUID

from ..binary import FormatError, Limits, Reader, pack
from .constants import VERSION_1_1, ObjectType, RecordType
from .effects import Effect, read_effect
from .encodings import ClipRects, check_count
from .objects import GraphicsObject, UnknownObject, decode_object, interpret_object
from .records import ENVELOPE_SIZE, OBJECT_ID, Bits, Record, register

# The largest record GDI+ writes, and the object data it puts in one part of a
# split object. With the identifier, a comment then holds at most 0xFE00 bytes.
MAX_RECORD_SIZE = 0xFDFC
MAX_PART_SIZE = MAX_RECORD_SIZE - ENVELOPE_SIZE - 4


@register
@dataclass(frozen=True)
class Header(Record):
    """EmfPlusHeader, the first record of the first comment.

    ``dual`` files also draw their whole picture with EMF records. Bit 0 of
    ``device_flags`` says that the reference device was a display.
    """

    kind: ClassVar[RecordType] = RecordType.HEADER
    flag_fields: ClassVar[dict[str, Bits]] = {"dual": Bits(0)}
    version: int = VERSION_1_1
    device_flags: int = 1
    dpi_x: int = 96
    dpi_y: int = 96
    _: KW_ONLY
    dual: bool = False

    def payload(self) -> bytes:
        return pack("IIii", self.version, self.device_flags, self.dpi_x, self.dpi_y)

    @classmethod
    def read(cls, flags: int, reader: Reader, limits: Limits):
        return cls(*reader.unpack("IIii"), **cls.split_flags(flags), trailing=reader.rest())


@register
@dataclass(frozen=True)
class Comment(Record):
    """EmfPlusComment: private data, padded to a DWORD.

    GDI+ writes the number of padding bytes into the flags, which the
    specification calls arbitrary. ``padding_size`` is those two bits.
    """

    kind: ClassVar[RecordType] = RecordType.COMMENT
    flag_fields: ClassVar[dict[str, Bits]] = {"padding_size": Bits(0, 2)}
    data: bytes
    _: KW_ONLY
    padding_size: int = 0

    @classmethod
    def create(cls, private: bytes) -> "Comment":
        size = -len(private) % 4
        return cls(private + bytes(size), padding_size=size)

    @property
    def private(self) -> bytes:
        """The data without the padding that the flags declare."""
        return self.data[: max(len(self.data) - self.padding_size, 0)]

    def payload(self) -> bytes:
        return self.data

    @classmethod
    def read(cls, flags: int, reader: Reader, limits: Limits):
        return cls(reader.rest(), **cls.split_flags(flags))


@register
@dataclass(frozen=True)
class MultiFormatStart(Record):
    """The graphics versions of the sections that follow, none of which GDI+ then plays.

    The specification reserves this record and the two related ones. GDI+
    reads them but never writes them.
    """

    kind: ClassVar[RecordType] = RecordType.MULTIFORMATSTART
    versions: tuple[int, ...]

    def payload(self) -> bytes:
        return pack(f"{len(self.versions) + 1}I", len(self.versions), *self.versions)

    @classmethod
    def read(cls, flags: int, reader: Reader, limits: Limits):
        count = check_count(reader.unpack("I")[0], reader, 4, limits, "version")
        return cls(reader.unpack(f"{count}I"), **cls.split_flags(flags), trailing=reader.rest())


@register
@dataclass(frozen=True)
class Object(Record):
    """EmfPlusObject: an object's data, or one part of it.

    With ``continued`` set, the record holds a part and starts with the size
    of the whole object. ``stream.ObjectAssembler`` joins the parts.
    """

    kind: ClassVar[RecordType] = RecordType.OBJECT
    flag_fields: ClassVar[dict[str, Bits]] = {
        "object_id": OBJECT_ID,
        "object_type": Bits(8, 7),
        "continued": Bits(15),
    }
    data: bytes
    total_size: int | None = None
    _: KW_ONLY
    object_id: int
    object_type: int
    continued: bool = False

    @classmethod
    def create(cls, object_id: int, value: GraphicsObject | UnknownObject) -> "Object":
        """The whole object in one record. ``split`` it if a comment cannot hold that."""
        kind = value.type if isinstance(value, UnknownObject) else value.object_type
        return cls(value.to_bytes(), object_id=object_id, object_type=int(kind))

    def split(self, part_size: int = MAX_PART_SIZE) -> tuple["Object", ...]:
        """This whole object as one record if it fits GDI+'s largest, else in parts as GDI+ writes them.

        GDI+ sets the continuation flag on the last part too, which the
        specification rules out. Its reader goes by the total size.
        """
        if self.continued:
            raise ValueError("The object is already a part")
        if part_size <= 0:
            raise ValueError("Part size must be positive")
        if len(self.data) <= part_size + 4:
            return (self,)
        return tuple(
            Object(
                self.data[start : start + part_size],
                len(self.data),
                object_id=self.object_id,
                object_type=self.object_type,
                continued=True,
            )
            for start in range(0, len(self.data), part_size)
        )

    def decode(self, limits: Limits | None = None) -> GraphicsObject | UnknownObject:
        """The typed object, or an opaque one if its fields cannot reproduce the data."""
        self._require_whole()
        return decode_object(self.object_type, self.data, limits or Limits())

    def interpret(self, limits: Limits | None = None) -> GraphicsObject | None:
        """The typed object as GDI+ reads it, or None if the data has no such reading."""
        self._require_whole()
        return interpret_object(self.object_type, self.data, limits or Limits())

    def _require_whole(self):
        if self.continued:
            raise ValueError("A part of an object must be assembled first")

    def payload(self) -> bytes:
        if self.continued != (self.total_size is not None):
            raise ValueError("Exactly the parts of an object have a total size")
        return self.data if self.total_size is None else pack("I", self.total_size) + self.data

    @classmethod
    def read(cls, flags: int, reader: Reader, limits: Limits):
        bits = cls.split_flags(flags)
        total_size = reader.unpack("I")[0] if bits["continued"] else None
        return cls(reader.rest(), total_size, **bits)

    @property
    def type_name(self) -> str:
        try:
            return ObjectType(self.object_type).name
        except ValueError:
            return f"Object type {self.object_type}"


@register
@dataclass(frozen=True)
class SerializableObject(Record):
    """EmfPlusSerializableObject: the effect for the next DrawImagePoints.

    ``buffer_size`` is the declared size where the record holds fewer bytes,
    which GDI+ accepts; None means the size of ``data``.
    """

    kind: ClassVar[RecordType] = RecordType.SERIALIZABLEOBJECT
    guid: UUID
    data: bytes
    buffer_size: int | None = None

    @classmethod
    def create(cls, effect: Effect) -> "SerializableObject":
        return cls(effect.guid, effect.to_bytes())

    def effect(self, limits: Limits | None = None) -> Effect | None:
        """The typed effect, or None if the identifier or the size of its parameters is unknown.

        For a known identifier with bad parameters GDI+ still applies the
        effect, with its default parameters.
        """
        try:
            return read_effect(self.guid, self.data, limits or Limits())
        except FormatError:
            return None

    def payload(self) -> bytes:
        size = len(self.data) if self.buffer_size is None else self.buffer_size
        return self.guid.bytes_le + pack("I", size) + self.data

    @classmethod
    def read(cls, flags: int, reader: Reader, limits: Limits):
        guid = UUID(bytes_le=reader.take(16))
        size = reader.unpack("I")[0]
        data = reader.take(min(size, reader.remaining))
        declared = None if size == len(data) else size
        return cls(guid, data, declared, **cls.split_flags(flags), trailing=reader.rest())


PALETTE_MAP_SIZE = 256


@register
@dataclass(frozen=True)
class SetTSGraphics(Record):
    """EmfPlusSetTSGraphics: the whole graphics state of a terminal-server session.

    GDI+ starts the data with a DWORD of flags, and an optional palette is a
    256-byte translation table. The specification puts those flags in the
    record's and has an EmfPlusPalette instead. ``state_flags`` is the DWORD
    without bit 0, which ``palette`` implies; bit 1 means VGA colours only.
    """

    kind: ClassVar[RecordType] = RecordType.SETTSGRAPHICS
    smoothing_mode: int
    text_rendering_hint: int
    compositing_mode: int
    compositing_quality: int
    origin: tuple[int, int]
    text_contrast: int
    filter_type: int
    pixel_offset_mode: int
    matrix: tuple[float, float, float, float, float, float]
    palette: bytes | None = None
    state_flags: int = 0

    def payload(self) -> bytes:
        if self.state_flags & 1:
            raise ValueError("Bit 0 of the state flags follows from the palette")
        if self.palette is not None and len(self.palette) != PALETTE_MAP_SIZE:
            raise ValueError("The palette map must have 256 bytes")
        return pack(
            "I4B2hH2B6f",
            self.state_flags | (self.palette is not None),
            self.smoothing_mode,
            self.text_rendering_hint,
            self.compositing_mode,
            self.compositing_quality,
            *self.origin,
            self.text_contrast,
            self.filter_type,
            self.pixel_offset_mode,
            *self.matrix,
        ) + (self.palette or b"")

    @classmethod
    def read(cls, flags: int, reader: Reader, limits: Limits):
        state, *modes, x, y, contrast, filter_type, offset = reader.unpack("I4B2hH2B")
        matrix = reader.unpack("6f")
        palette = reader.take(PALETTE_MAP_SIZE) if state & 1 else None
        return cls(
            *modes,
            (x, y),
            contrast,
            filter_type,
            offset,
            matrix,
            palette,
            state & ~1,
            **cls.split_flags(flags),
            trailing=reader.rest(),
        )


@register
@dataclass(frozen=True)
class SetTSClip(Record):
    """EmfPlusSetTSClip: clip rectangles, whose count and encoding fill the whole flags word."""

    kind: ClassVar[RecordType] = RecordType.SETTSCLIP
    rects: ClipRects

    def encoding_flags(self) -> tuple[int, int]:
        return Bits(0, 15).insert(self.rects.count) | Bits(15).insert(self.rects.compressed), 0xFFFF

    def payload(self) -> bytes:
        return self.rects.data

    @classmethod
    def read(cls, flags: int, reader: Reader, limits: Limits):
        return cls(ClipRects.read(reader, flags & 0x7FFF, bool(flags >> 15), limits), trailing=reader.rest())
