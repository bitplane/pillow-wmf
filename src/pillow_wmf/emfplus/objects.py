"""EMF+ graphics objects and the registry that decodes them. MS-EMFPLUS 2.2.1.

Every object starts with a graphics version; brushes, images and line caps
then have a type that selects one of several classes. Objects that contain
others keep them typed, and all keep bytes after their last field in
``trailing``. Data that has no typed reading, or that the typed fields cannot
reproduce, is an ``UnknownObject``.
"""

from dataclasses import dataclass
from typing import Any, ClassVar

from .._values import freeze_fields
from ..binary import FormatError, Reader, ResourceLimitError, pack
from ..budget import hold_memory
from ..limits import PEN_NUMBER_BYTES
from ..numeric import float32
from .constants import VERSION_1_1, ObjectType
from .encodings import check_count, pack_padding, pack_text, read_padding, read_text

OBJECT_CLASSES: dict[tuple[ObjectType, int | None], type["GraphicsObject"]] = {}
TYPED_OBJECTS = frozenset({ObjectType.BRUSH, ObjectType.IMAGE, ObjectType.CUSTOM_LINE_CAP})


def register[Class: type[GraphicsObject]](cls: Class) -> Class:
    key = cls.object_type, cls.variant
    if key in OBJECT_CLASSES:
        raise RuntimeError(f"Duplicate EMF+ object registration: {key}")
    if (cls.object_type in TYPED_OBJECTS) != (cls.variant is not None):
        raise RuntimeError(f"{cls.__name__} has the wrong kind of registration")
    OBJECT_CLASSES[key] = cls
    return cls


@dataclass(frozen=True, kw_only=True)
class GraphicsObject:
    trailing: bytes = b""
    version: int = VERSION_1_1
    object_type: ClassVar[ObjectType]
    variant: ClassVar[int | None] = None

    def __post_init__(self) -> None:
        freeze_fields(self)

    def payload(self) -> bytes:
        """The data after the version and type."""
        raise NotImplementedError

    def to_bytes(self) -> bytes:
        prefix = pack("I", self.version) if self.variant is None else pack("II", self.version, self.variant)
        return prefix + self.payload() + self.trailing

    @classmethod
    def read_payload(cls, reader: Reader) -> dict[str, Any]:
        """Constructor arguments from the data after the version and type."""
        raise NotImplementedError


@dataclass(frozen=True)
class UnknownObject:
    type: int
    data: bytes

    def __post_init__(self) -> None:
        freeze_fields(self)

    def to_bytes(self) -> bytes:
        return self.data


def read_object(object_type: int, data: bytes) -> GraphicsObject:
    """The typed object, which takes all of ``data``, or FormatError."""
    reader = Reader(data)
    version = reader.unpack("I")[0]
    variant = reader.unpack("I")[0] if object_type in TYPED_OBJECTS else None
    cls = OBJECT_CLASSES.get((object_type, variant))
    if cls is None:
        raise FormatError(f"Unknown object type {object_type} ({variant})")
    values = cls.read_payload(reader)
    return cls(**values, version=version, trailing=reader.rest())


def interpret_object(object_type: int, data: bytes) -> GraphicsObject | None:
    """The typed fields playback reads, even if they cannot reproduce the bytes; None without any."""
    try:
        return read_object(object_type, data)
    except ResourceLimitError:
        raise
    except FormatError:
        return None


def decode_object(object_type: int, data: bytes) -> GraphicsObject | UnknownObject:
    value = interpret_object(object_type, data)
    try:
        exact = value is not None and value.to_bytes() == data
    except ValueError:
        exact = False
    return value if exact else UnknownObject(object_type, data)


def read_sized_object(object_type: int, reader: Reader) -> GraphicsObject:
    """An object within another, preceded by its size in bytes."""
    size = reader.unpack("I")[0]
    return read_object(object_type, reader.take(size))


def pack_sized_object(value: GraphicsObject) -> bytes:
    data = value.to_bytes()
    return pack("I", len(data)) + data


def read_floats(reader: Reader, what: str) -> tuple[float, ...]:
    count = check_count(reader.unpack("I")[0], reader, 4, what)
    hold_memory(PEN_NUMBER_BYTES * count)
    return reader.unpack(f"{count}f")


def pack_floats(values: tuple[float, ...]) -> bytes:
    return pack(f"I{len(values)}f", len(values), *values)


@register
@dataclass(frozen=True)
class Font(GraphicsObject):
    """EmfPlusFont, 2.2.1.3. ``style`` is ``FontStyle`` flags and ``unit`` a ``UnitType``."""

    object_type: ClassVar[ObjectType] = ObjectType.FONT
    em_size: float
    unit: int
    style: int
    family: str
    reserved: int = 0
    padding: bytes | None = None

    def payload(self) -> bytes:
        family = pack_text(self.family)
        fields = pack("fIiII", self.em_size, self.unit, self.style, self.reserved, len(family) // 2)
        return fields + family + pack_padding(len(family), self.padding)

    @classmethod
    def read_payload(cls, reader: Reader) -> dict[str, Any]:
        em_size, unit, style, reserved, length = reader.unpack("fIiII")
        family = read_text(reader, length)
        return {
            "em_size": em_size,
            "unit": unit,
            "style": style,
            "family": family,
            "reserved": reserved,
            "padding": read_padding(reader, 2 * length),
        }


@register
@dataclass(frozen=True, kw_only=True)
class StringFormat(GraphicsObject):
    """EmfPlusStringFormat, 2.2.1.9, with the defaults of a new GDI+ format.

    GDI+ uses only the low words of the two languages and leaves the high
    words undefined when it writes them.
    """

    object_type: ClassVar[ObjectType] = ObjectType.STRING_FORMAT
    LAYOUT: ClassVar[str] = "6Ifi3fI"
    flags: int = 0
    language: int = 0
    alignment: int = 0
    line_alignment: int = 0
    digit_substitution: int = 0
    digit_language: int = 0
    first_tab_offset: float = 0.0
    hotkey_prefix: int = 0
    leading_margin: float = float32(1 / 6)
    trailing_margin: float = float32(1 / 6)
    tracking: float = float32(1.03)
    trimming: int = 1
    tab_stops: tuple[float, ...] = ()
    ranges: tuple[tuple[int, int], ...] = ()

    def payload(self) -> bytes:
        return (
            pack(
                self.LAYOUT,
                self.flags,
                self.language,
                self.alignment,
                self.line_alignment,
                self.digit_substitution,
                self.digit_language,
                self.first_tab_offset,
                self.hotkey_prefix,
                self.leading_margin,
                self.trailing_margin,
                self.tracking,
                self.trimming,
            )
            + pack("II", len(self.tab_stops), len(self.ranges))
            + pack(f"{len(self.tab_stops)}f", *self.tab_stops)
            + b"".join(pack("2i", *item) for item in self.ranges)
        )

    @classmethod
    def read_payload(cls, reader: Reader) -> dict[str, Any]:
        names = (
            "flags",
            "language",
            "alignment",
            "line_alignment",
            "digit_substitution",
            "digit_language",
            "first_tab_offset",
            "hotkey_prefix",
            "leading_margin",
            "trailing_margin",
            "tracking",
            "trimming",
        )
        values = dict(zip(names, reader.unpack(cls.LAYOUT), strict=True))
        tabs, ranges = reader.unpack("II")
        check_count(tabs, reader, 4, "tab stop")
        values["tab_stops"] = reader.unpack(f"{tabs}f")
        check_count(ranges, reader, 8, "character range")
        values["ranges"] = tuple(reader.unpack("2i") for _ in range(ranges))
        return values


@register
@dataclass(frozen=True)
class ImageAttributes(GraphicsObject):
    """EmfPlusImageAttributes, 2.2.1.5."""

    object_type: ClassVar[ObjectType] = ObjectType.IMAGE_ATTRIBUTES
    wrap_mode: int
    clamp_color: int = 0
    object_clamp: int = 0
    reserved: tuple[int, int] = (0, 0)

    def payload(self) -> bytes:
        before, after = self.reserved
        return pack("IIIiI", before, self.wrap_mode, self.clamp_color, self.object_clamp, after)

    @classmethod
    def read_payload(cls, reader: Reader) -> dict[str, Any]:
        before, wrap_mode, clamp_color, object_clamp, after = reader.unpack("IIIiI")
        return {
            "wrap_mode": wrap_mode,
            "clamp_color": clamp_color,
            "object_clamp": object_clamp,
            "reserved": (before, after),
        }
