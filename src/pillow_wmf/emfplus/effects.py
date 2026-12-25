"""Image effect parameters carried by SerializableObject records. MS-EMFPLUS 2.2.3.

GDI+ takes a parameter block only at its exact size, except that red-eye
areas may be followed by more bytes.
"""

from dataclasses import dataclass, make_dataclass
from typing import TYPE_CHECKING, ClassVar, Self
from uuid import UUID

from .._values import freeze_fields
from ..binary import FormatError, Reader, pack
from . import constants
from .encodings import check_count
from .records import Field, annotation, pack_fields, parse_fields, read_fields

EFFECT_CLASSES: dict[UUID, type["Effect"]] = {}


def register[Class: type[Effect]](cls: Class) -> Class:
    if cls.guid in EFFECT_CLASSES:
        raise RuntimeError(f"Duplicate EMF+ effect registration: {cls.guid}")
    EFFECT_CLASSES[cls.guid] = cls
    return cls


@dataclass(frozen=True)
class Effect:
    guid: ClassVar[UUID]
    fields: ClassVar[tuple[Field, ...]]

    def __post_init__(self) -> None:
        freeze_fields(self)

    def to_bytes(self) -> bytes:
        return pack_fields(self, self.fields)

    @classmethod
    def read(cls, reader: Reader) -> Self:
        return cls(**read_fields(reader, cls.fields))


# (class name, identifier, parameters). The colour matrix has its five rows in
# order, the last of them the translation.
TABLE = (
    ("Blur", constants.BLUR_EFFECT, "radius:f expand_edge:i"),
    ("Sharpen", constants.SHARPEN_EFFECT, "radius:f amount:f"),
    ("ColorMatrix", constants.COLOR_MATRIX_EFFECT, "matrix:25f"),
    ("BrightnessContrast", constants.BRIGHTNESS_CONTRAST_EFFECT, "brightness:i contrast:i"),
    ("HueSaturationLightness", constants.HUE_SATURATION_LIGHTNESS_EFFECT, "hue:i saturation:i lightness:i"),
    ("Levels", constants.LEVELS_EFFECT, "highlight:i midtone:i shadow:i"),
    ("Tint", constants.TINT_EFFECT, "hue:i amount:i"),
    ("ColorBalance", constants.COLOR_BALANCE_EFFECT, "cyan_red:i magenta_green:i yellow_blue:i"),
    ("ColorCurve", constants.COLOR_CURVE_EFFECT, "adjustment:I channel:I intensity:i"),
)

for _name, _guid, _spec in TABLE:
    _fields = parse_fields(_spec)
    globals()[_name] = register(
        make_dataclass(
            _name,
            [(item.name, annotation(item)) for item in _fields],
            bases=(Effect,),
            frozen=True,
            namespace={"guid": _guid, "fields": _fields},
            module=__name__,
        )
    )


# As type checkers see what is made above. ``test_public_types`` compares the two.
if TYPE_CHECKING:

    @dataclass(frozen=True)
    class Blur(Effect):
        radius: float
        expand_edge: int

    @dataclass(frozen=True)
    class Sharpen(Effect):
        radius: float
        amount: float

    @dataclass(frozen=True)
    class ColorMatrix(Effect):
        matrix: tuple

    @dataclass(frozen=True)
    class BrightnessContrast(Effect):
        brightness: int
        contrast: int

    @dataclass(frozen=True)
    class HueSaturationLightness(Effect):
        hue: int
        saturation: int
        lightness: int

    @dataclass(frozen=True)
    class Levels(Effect):
        highlight: int
        midtone: int
        shadow: int

    @dataclass(frozen=True)
    class Tint(Effect):
        hue: int
        amount: int

    @dataclass(frozen=True)
    class ColorBalance(Effect):
        cyan_red: int
        magenta_green: int
        yellow_blue: int

    @dataclass(frozen=True)
    class ColorCurve(Effect):
        adjustment: int
        channel: int
        intensity: int


@register
@dataclass(frozen=True)
class ColorLookupTable(Effect):
    """A 256-byte table for each channel."""

    guid: ClassVar[UUID] = constants.COLOR_LOOKUP_TABLE_EFFECT
    blue: bytes
    green: bytes
    red: bytes
    alpha: bytes

    def to_bytes(self) -> bytes:
        tables = self.blue, self.green, self.red, self.alpha
        if any(len(table) != 256 for table in tables):
            raise ValueError("Colour lookup tables need 256 bytes each")
        return b"".join(tables)

    @classmethod
    def read(cls, reader: Reader) -> Self:
        return cls(*(reader.take(256) for _ in range(4)))


@register
@dataclass(frozen=True)
class RedEyeCorrection(Effect):
    """Areas as (left, top, right, bottom)."""

    guid: ClassVar[UUID] = constants.RED_EYE_CORRECTION_EFFECT
    areas: tuple[tuple[int, int, int, int], ...]
    trailing: bytes = b""

    def to_bytes(self) -> bytes:
        return pack("I", len(self.areas)) + b"".join(pack("4i", *area) for area in self.areas) + self.trailing

    @classmethod
    def read(cls, reader: Reader) -> Self:
        count = check_count(reader.unpack("I")[0], reader, 16, "area")
        return cls(tuple(reader.unpack("4i") for _ in range(count)), reader.rest())


def read_effect(guid: UUID, data: bytes) -> Effect:
    cls = EFFECT_CLASSES.get(guid)
    if cls is None:
        raise FormatError(f"Unknown effect {guid}")
    reader = Reader(data)
    effect = cls.read(reader)
    if reader.remaining:
        raise FormatError(f"Invalid {cls.__name__} parameter size")
    return effect


__all__ = [row[0] for row in TABLE] + [
    "EFFECT_CLASSES",
    "ColorLookupTable",
    "Effect",
    "RedEyeCorrection",
    "read_effect",
]
