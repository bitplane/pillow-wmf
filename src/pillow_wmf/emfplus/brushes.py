"""Brushes. MS-EMFPLUS 2.2.1.1.

Optional fields are None where the data leaves them out; the flags that say so
follow from them. ``reserved_flags`` keeps the flags a brush does not use.
"""

from collections.abc import Callable
from dataclasses import KW_ONLY, dataclass
from typing import Any, ClassVar

from .._values import freeze_fields
from ..binary import Reader, pack
from .constants import BrushFlag, BrushType, ObjectType
from .encodings import PointEncoding, Points, check_count
from .images import Bitmap, MetafileImage
from .objects import GraphicsObject, pack_sized_object, read_object, read_sized_object, register
from .paths import Path

Matrix = tuple[float, float, float, float, float, float]


class Brush(GraphicsObject):
    object_type: ClassVar[ObjectType] = ObjectType.BRUSH


@dataclass(frozen=True)
class BlendColors:
    """EmfPlusBlendColors, 2.2.2.4: ARGB colours at positions from 0 to 1."""

    positions: tuple[float, ...]
    colors: tuple[int, ...]

    def __post_init__(self) -> None:
        freeze_fields(self)

    def to_bytes(self) -> bytes:
        if len(self.colors) != len(self.positions):
            raise ValueError("A blend needs one colour per position")
        count = len(self.positions)
        return pack(f"I{count}f{count}I", count, *self.positions, *self.colors)

    @classmethod
    def read(cls, reader: Reader) -> "BlendColors":
        count = check_count(reader.unpack("I")[0], reader, 8, "blend colour")
        return cls(reader.unpack(f"{count}f"), reader.unpack(f"{count}I"))


@dataclass(frozen=True)
class BlendFactors:
    """EmfPlusBlendFactors, 2.2.2.5: proportions at positions from 0 to 1."""

    positions: tuple[float, ...]
    factors: tuple[float, ...]

    def __post_init__(self) -> None:
        freeze_fields(self)

    def to_bytes(self) -> bytes:
        if len(self.factors) != len(self.positions):
            raise ValueError("A blend needs one factor per position")
        count = len(self.positions)
        return pack(f"I{2 * count}f", count, *self.positions, *self.factors)

    @classmethod
    def read(cls, reader: Reader) -> "BlendFactors":
        count = check_count(reader.unpack("I")[0], reader, 8, "blend factor")
        return cls(reader.unpack(f"{count}f"), reader.unpack(f"{count}f"))


def combine_flags(reserved: int, known: BrushFlag, **present: bool) -> int:
    """The flags word from the reserved bits and the named flags that are set."""
    if reserved & known:
        raise ValueError("Reserved flags overlap the brush's own")
    for name, value in present.items():
        if value:
            reserved |= BrushFlag[name]
    return int(reserved)


def pack_matrix(matrix: Matrix | None) -> bytes:
    return b"" if matrix is None else pack("6f", *matrix)


def read_when[Value](flags: int, flag: BrushFlag, read: Callable[..., Value], *args: object) -> Value | None:
    return read(*args) if flags & flag else None


@register
@dataclass(frozen=True)
class SolidBrush(Brush):
    variant: ClassVar[int] = BrushType.SOLID_COLOR
    color: int

    def payload(self) -> bytes:
        return pack("I", self.color)

    @classmethod
    def read_payload(cls, reader: Reader) -> dict[str, Any]:
        return {"color": reader.unpack("I")[0]}


@register
@dataclass(frozen=True)
class HatchBrush(Brush):
    variant: ClassVar[int] = BrushType.HATCH_FILL
    style: int
    foreground: int
    background: int

    def payload(self) -> bytes:
        return pack("III", self.style, self.foreground, self.background)

    @classmethod
    def read_payload(cls, reader: Reader) -> dict[str, Any]:
        return dict(zip(("style", "foreground", "background"), reader.unpack("III"), strict=True))


@register
@dataclass(frozen=True)
class TextureBrush(Brush):
    """EmfPlusTextureBrushData, 2.2.2.45. The image takes all the data after the matrix.

    GDI+ plays a texture only with a bitmap.
    """

    variant: ClassVar[int] = BrushType.TEXTURE_FILL
    FLAGS: ClassVar[BrushFlag] = BrushFlag.TRANSFORM | BrushFlag.GAMMA_CORRECTED | BrushFlag.DO_NOT_TRANSFORM
    wrap_mode: int
    image: Bitmap | MetafileImage | None
    transform: Matrix | None = None
    _: KW_ONLY
    gamma_corrected: bool = False
    do_not_transform: bool = False
    reserved_flags: int = 0

    def payload(self) -> bytes:
        flags = combine_flags(
            self.reserved_flags,
            self.FLAGS,
            TRANSFORM=self.transform is not None,
            GAMMA_CORRECTED=self.gamma_corrected,
            DO_NOT_TRANSFORM=self.do_not_transform,
        )
        image = b"" if self.image is None else self.image.to_bytes()
        return pack("Ii", flags, self.wrap_mode) + pack_matrix(self.transform) + image

    @classmethod
    def read_payload(cls, reader: Reader) -> dict[str, Any]:
        flags, wrap_mode = reader.unpack("Ii")
        transform = read_when(flags, BrushFlag.TRANSFORM, reader.unpack, "6f")
        return {
            "wrap_mode": wrap_mode,
            "image": read_object(ObjectType.IMAGE, reader.rest()) if reader.remaining else None,
            "transform": transform,
            "gamma_corrected": bool(flags & BrushFlag.GAMMA_CORRECTED),
            "do_not_transform": bool(flags & BrushFlag.DO_NOT_TRANSFORM),
            "reserved_flags": flags & ~int(cls.FLAGS),
        }


@register
@dataclass(frozen=True)
class LinearGradientBrush(Brush):
    """EmfPlusLinearGradientBrushData, 2.2.2.24.

    ``colors`` are the start and end colours and two reserved ones, which GDI+
    reads as the other corners of the rectangle and writes as copies. The
    blends may all be present and follow in the order of the fields.
    """

    variant: ClassVar[int] = BrushType.LINEAR_GRADIENT
    FLAGS: ClassVar[BrushFlag] = (
        BrushFlag.TRANSFORM
        | BrushFlag.PRESET_COLORS
        | BrushFlag.BLEND_FACTORS_H
        | BrushFlag.BLEND_FACTORS_V
        | BrushFlag.GAMMA_CORRECTED
    )
    wrap_mode: int
    rect: tuple[float, float, float, float]
    colors: tuple[int, int, int, int]
    transform: Matrix | None = None
    preset_colors: BlendColors | None = None
    horizontal_blend: BlendFactors | None = None
    vertical_blend: BlendFactors | None = None
    _: KW_ONLY
    gamma_corrected: bool = False
    reserved_flags: int = 0

    @classmethod
    def create(
        cls, rect: tuple[float, float, float, float], start: int, end: int, *, wrap_mode: int = 0, **options: Any
    ) -> "LinearGradientBrush":
        return cls(wrap_mode, rect, (start, end, start, end), **options)

    def payload(self) -> bytes:
        flags = combine_flags(
            self.reserved_flags,
            self.FLAGS,
            TRANSFORM=self.transform is not None,
            PRESET_COLORS=self.preset_colors is not None,
            BLEND_FACTORS_H=self.horizontal_blend is not None,
            BLEND_FACTORS_V=self.vertical_blend is not None,
            GAMMA_CORRECTED=self.gamma_corrected,
        )
        blends = self.preset_colors, self.horizontal_blend, self.vertical_blend
        return (
            pack("Ii4f4I", flags, self.wrap_mode, *self.rect, *self.colors)
            + pack_matrix(self.transform)
            + b"".join(blend.to_bytes() for blend in blends if blend is not None)
        )

    @classmethod
    def read_payload(cls, reader: Reader) -> dict[str, Any]:
        flags, wrap_mode = reader.unpack("Ii")
        return {
            "wrap_mode": wrap_mode,
            "rect": reader.unpack("4f"),
            "colors": reader.unpack("4I"),
            "transform": read_when(flags, BrushFlag.TRANSFORM, reader.unpack, "6f"),
            "preset_colors": read_when(flags, BrushFlag.PRESET_COLORS, BlendColors.read, reader),
            "horizontal_blend": read_when(flags, BrushFlag.BLEND_FACTORS_H, BlendFactors.read, reader),
            "vertical_blend": read_when(flags, BrushFlag.BLEND_FACTORS_V, BlendFactors.read, reader),
            "gamma_corrected": bool(flags & BrushFlag.GAMMA_CORRECTED),
            "reserved_flags": flags & ~int(cls.FLAGS),
        }


@register
@dataclass(frozen=True)
class PathGradientBrush(Brush):
    """EmfPlusPathGradientBrushData, 2.2.2.29.

    The boundary is a path or the float points of a closed curve.
    ``focus_count`` precedes the focus scales; GDI+ writes 2 and ignores it.
    """

    variant: ClassVar[int] = BrushType.PATH_GRADIENT
    FLAGS: ClassVar[BrushFlag] = (
        BrushFlag.PATH
        | BrushFlag.TRANSFORM
        | BrushFlag.PRESET_COLORS
        | BrushFlag.BLEND_FACTORS_H
        | BrushFlag.FOCUS_SCALES
        | BrushFlag.GAMMA_CORRECTED
    )
    wrap_mode: int
    center_color: int
    center: tuple[float, float]
    surround_colors: tuple[int, ...]
    boundary: Path | Points
    transform: Matrix | None = None
    preset_colors: BlendColors | None = None
    blend: BlendFactors | None = None
    focus_scales: tuple[float, float] | None = None
    _: KW_ONLY
    focus_count: int = 2
    gamma_corrected: bool = False
    reserved_flags: int = 0

    def payload(self) -> bytes:
        flags = combine_flags(
            self.reserved_flags,
            self.FLAGS,
            PATH=isinstance(self.boundary, Path),
            TRANSFORM=self.transform is not None,
            PRESET_COLORS=self.preset_colors is not None,
            BLEND_FACTORS_H=self.blend is not None,
            FOCUS_SCALES=self.focus_scales is not None,
            GAMMA_CORRECTED=self.gamma_corrected,
        )
        if isinstance(self.boundary, Path):
            boundary = pack_sized_object(self.boundary)
        elif self.boundary.encoding is PointEncoding.FLOAT:
            boundary = pack("I", self.boundary.count) + self.boundary.data
        else:
            raise ValueError("Boundary points must be floats")
        colors = self.surround_colors
        data = pack("IiI2f", flags, self.wrap_mode, self.center_color, *self.center)
        data += pack(f"I{len(colors)}I", len(colors), *colors) + boundary + pack_matrix(self.transform)
        data += b"".join(blend.to_bytes() for blend in (self.preset_colors, self.blend) if blend is not None)
        if self.focus_scales is not None:
            data += pack("I2f", self.focus_count, *self.focus_scales)
        return data

    @classmethod
    def read_payload(cls, reader: Reader) -> dict[str, Any]:
        flags, wrap_mode, center_color, *center = reader.unpack("IiI2f")
        count = check_count(reader.unpack("I")[0], reader, 4, "surround colour")
        colors = reader.unpack(f"{count}I")
        if flags & BrushFlag.PATH:
            boundary = read_sized_object(ObjectType.PATH, reader)
        else:
            boundary = Points.read(reader, reader.unpack("I")[0], 0)
        values = {
            "wrap_mode": wrap_mode,
            "center_color": center_color,
            "center": tuple(center),
            "surround_colors": colors,
            "boundary": boundary,
            "transform": read_when(flags, BrushFlag.TRANSFORM, reader.unpack, "6f"),
            "preset_colors": read_when(flags, BrushFlag.PRESET_COLORS, BlendColors.read, reader),
            "blend": read_when(flags, BrushFlag.BLEND_FACTORS_H, BlendFactors.read, reader),
            "gamma_corrected": bool(flags & BrushFlag.GAMMA_CORRECTED),
            "reserved_flags": flags & ~int(cls.FLAGS),
        }
        if flags & BrushFlag.FOCUS_SCALES:
            values["focus_count"], *scales = reader.unpack("I2f")
            values["focus_scales"] = tuple(scales)
        return values
