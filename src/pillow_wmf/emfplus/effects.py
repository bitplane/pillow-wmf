"""Image effect parameters carried by SerializableObject records. MS-EMFPLUS 2.2.3.

GDI+ takes a parameter block only at its exact size, except that red-eye
areas may be followed by more bytes.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import ClassVar, Self, dataclass_transform
from uuid import UUID

from .._values import freeze_fields
from ..binary import FormatError, Reader, pack
from . import constants
from .encodings import check_count
from .records import Field, layout_fields, pack_fields, read_fields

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


@dataclass_transform(frozen_default=True)
def fixed_effect[Class: type[Effect]](guid: UUID, layout: str) -> Callable[[Class], Class]:
    """Declare and register an effect whose parameters have the ``layout``, in their order."""

    def declare(cls: Class) -> Class:
        cls.guid = guid
        cls = dataclass(frozen=True)(cls)
        cls.fields = layout_fields(cls, layout, {})
        return register(cls)

    return declare


@fixed_effect(constants.BLUR_EFFECT, "f i")
class Blur(Effect):
    radius: float
    expand_edge: int


@fixed_effect(constants.SHARPEN_EFFECT, "f f")
class Sharpen(Effect):
    radius: float
    amount: float


@fixed_effect(constants.COLOR_MATRIX_EFFECT, "25f")
class ColorMatrix(Effect):
    """The matrix has its five rows in order, the last of them the translation."""

    matrix: tuple[float, ...]


@fixed_effect(constants.BRIGHTNESS_CONTRAST_EFFECT, "i i")
class BrightnessContrast(Effect):
    brightness: int
    contrast: int


@fixed_effect(constants.HUE_SATURATION_LIGHTNESS_EFFECT, "i i i")
class HueSaturationLightness(Effect):
    hue: int
    saturation: int
    lightness: int


@fixed_effect(constants.LEVELS_EFFECT, "i i i")
class Levels(Effect):
    highlight: int
    midtone: int
    shadow: int


@fixed_effect(constants.TINT_EFFECT, "i i")
class Tint(Effect):
    hue: int
    amount: int


@fixed_effect(constants.COLOR_BALANCE_EFFECT, "i i i")
class ColorBalance(Effect):
    cyan_red: int
    magenta_green: int
    yellow_blue: int


@fixed_effect(constants.COLOR_CURVE_EFFECT, "I I i")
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
